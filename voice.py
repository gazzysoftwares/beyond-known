"""AI narration for reels: the fact-checked `voiceover` script read aloud, with the time of every word.

Engines; when every one in the chain fails the reel is made as before, with music only:
- kokoro (the default, VOICEOVER=auto): Kokoro-82M through kokoro-onnx on the runner's CPU (model and code
  Apache 2.0, no key, no quota, nothing that could ever be billed). It is read the way a narrator reads
  (prosody()): sentence by sentence, each at its own pace and pitch, the hook fast, real pauses between
  sentences and a longer one before the last, highlighted phrases a little slower. The model reports each
  phoneme's length, so word times come from the engine itself, and the same text always gives the same
  audio: one narrator, every day.
- gemini (only with VOICEOVER=gemini; Kokoro stays behind it as the fallback): Gemini TTS through
  GEMINI_API_KEY, the expressive voice: one prebuilt voice (the account's narrator), a one-line style
  direction and inline pause and emphasis marks (gemini_script()). Google lists it as free of charge on the
  free tier, but a key whose project has billing switched on is charged for it and its free daily limit is
  not published, so it is never called unless the owner asks for it. A quota error (429), a timeout, a
  refusal or a reply without audio all mean the next engine.
Word times for audio that comes without them (Gemini) are found by forced alignment (align()): a small
local Whisper model (faster-whisper tiny.en, int8, CPU; MIT) is given the audio and the known script and
places every word (measured against Kokoro's exact times on six scripts: median 38 ms off, 90% within
130 ms). Audio that does not say the script is refused. Without the aligner the times are estimated from
syllables and pauses, and captions land a phrase at a time.
Speech starts on the reel's first frame (leading silence is cut) and the audio is rejected when its length
is implausible for its word count. A synthetic voice is always disclosed (see main.credit_lines).
"""
from __future__ import annotations
import base64, difflib, hashlib, logging, os, re, subprocess, wave
from pathlib import Path
import requests

LOG = logging.getLogger('beyond-known')
OFF = ('0', 'false', 'no', 'off', 'none')
RATE = 24000
MIN_WORDS, MAX_WORDS = 40, 70          # the script's length: 15-25 s at a narrator's pace
MAX_SENTENCES = 7                      # the writer is asked for 5-7 (one stock-footage search each)
PACE = (1.9, 4.2)                      # plausible words per second of finished narration (150-180 wpm is 2.5-3)
ONSET_MAX = 0.3                        # speech must be heard within this many seconds of frame 1
CREDIT = 'AI-generated narration'
# Kokoro v1.0 (fp32: the int8 file is smaller but slower on x86 and audibly rougher), pinned by SHA-256.
KOKORO_BASE = 'https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/'
KOKORO_FILES = {'kokoro-v1.0.onnx': ('beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a', 340_000_000),
                'voices-v1.0.bin': ('bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d', 30_000_000)}
# Gemini TTS (https://aistudio.google.com/docs/speech-generation): the newest models, both listed "Free of charge"
# on the free tier (https://aistudio.google.com/docs/pricing). The lite model has its own quota, so it is the second try.
GEMINI_TTS = ['gemini-3.8-flash-tts', 'gemini-3.8-flash-lite-tts']
GEMINI_URL = 'https://generativelanguage.googleapis.com/v1beta/interactions'
GEMINI_VOICE = 'Puck'  # "Upbeat" in the docs' voice list: the account's narrator (VOICE_GEMINI_NAME changes it)
# One compact turn-level direction (emotion, prosody, pace), as the docs ask: no long "director's notes", no age, gender or accent.
GEMINI_STYLE = ('an energetic, curious science storyteller talking to one friend: warm and conversational, pitch rising on the surprising words, '
                'a fast punchy first sentence, a brisk pace with natural short pauses between sentences, a beat of suspense before the last sentence, a confident warm close')
# The aligner: faster-whisper tiny.en (CTranslate2, MIT), pinned by revision and SHA-256 like the voice model.
WHISPER_BASE = 'https://huggingface.co/Systran/faster-whisper-tiny.en/resolve/0d3d19a32d3338f10357c0889762bd8d64bbdeba/'
WHISPER_FILES = {'model.bin': ('1a5afae06a4db91c975c9a9d78be5cc110ee4ea022ad57d55492e4550e936b2a', 80_000_000),
                 'config.json': ('14b1b421a90349bc551b881461426b561a874049cb9e4c4864f2ca384f6a7cc5', 100_000),
                 'tokenizer.json': ('929c5252409436dce1b38a75d1abbcb5e132d170d8e324e4e04ed915fa2d22df', 5_000_000),
                 'vocabulary.txt': ('ff77588746d3a2595d32ab5b69ffd7b95ce2441ac57533cb66fc3eb575a115cf', 2_000_000)}
ALIGN_MIN = 0.5    # the aligner's confidence that the audio says the script (measured: about 0.9 for the right script, 0.1 for another): under this the audio is refused


def _env(name, default=''): return (os.getenv(name) or default).strip()
def mode():
    """VOICEOVER = auto (default: the local engine, when it is installed) | kokoro (the same) | gemini (Gemini
    TTS first, the local engine behind it) | off."""
    v = _env('VOICEOVER', 'auto').lower()
    return 'off' if v in OFF else v if v in ('kokoro', 'gemini') else 'auto'


def engines():
    m = mode()
    if m == 'off': return []
    return ['gemini', 'kokoro'] if m == 'gemini' else ['kokoro']  # no hosted call unless it is asked for: nothing here can be billed by default


def plain(text): return re.sub(r'\s+', ' ', str(text or '').replace('**', '')).strip()
def tokens(text):
    """Caption words of a script, [(word with its punctuation, highlighted)]: '**2,000 controllers** hit' ->
    [('2,000', True), ('controllers', True), ('hit', False)]."""
    out = []
    for part in re.split(r'(\*\*.+?\*\*)', str(text or '')):
        hl = part.startswith('**') and part.endswith('**') and len(part) > 4
        part = part.strip('*') if hl else part.replace('**', '')
        if not hl and out and part[:1] and not part[:1].isspace():  # "**size**." keeps its full stop
            glue = re.match(r'\S+', part).group(0); out[-1] = (out[-1][0] + glue, out[-1][1]); part = part[len(glue):]
        out += [(w, hl) for w in part.split()]
    return out


def word_count(text): return len(tokens(text))
def syllables(word):
    """Rough spoken length of a caption word: vowel groups; digits and capitals are read out one by one."""
    w = re.sub(r"[^\w']", '', word)
    if not w: return 1
    n = sum(2 if c in '07' else 1 for c in w if c.isdigit()) + (len(re.sub(r'\D', '', w)) > 3)
    letters = re.sub(r'\d', '', w)
    if letters.isupper() and 1 < len(letters) <= 5: return max(1, n + len(letters))  # "NASA" is cheap, "DNA" is not: err long
    low = letters.lower()
    n += len(re.findall(r'[aeiouy]+', low)) - (low.endswith('e') and not low.endswith(('le', 'ee')) and len(re.findall(r'[aeiouy]+', low)) > 1)
    return max(1, n)


def spread(toks, t0, t1):
    """Word times inside one stretch of continuous speech, by syllable count: [(start, end)]."""
    w = [syllables(x) + 0.6 + (0.8 if x.rstrip('"\')')[-1:] in '.,;:!?' else 0) for x in toks]
    total = sum(w) or 1.0; out = []; t = t0
    for x in w:
        d = (t1 - t0) * x / total; out.append((round(t, 3), round(t + d, 3))); t += d
    return out


def estimate(toks, seconds, pauses=()):
    """Word times for audio that came without them: syllable-weighted, then pinned to the pauses found in
    the audio (`pauses`: [(start, end)] of silences). The longest pauses are matched, in order, to the
    sentence and clause ends of the text, so every phrase starts exactly where the voice does."""
    words = [w for w, _ in toks] if toks and isinstance(toks[0], tuple) else list(toks)
    if not words: return []
    base = spread(words, 0.0, seconds)
    breaks = [i for i, w in enumerate(words[:-1]) if w.rstrip('"\')')[-1:] in '.!?;:,']
    strong = [i for i in breaks if words[i].rstrip('"\')')[-1:] in '.!?']
    found = sorted((p for p in pauses if p[1] - p[0] >= 0.12 and 0.2 < p[0] and p[1] < seconds - 0.1), key=lambda p: p[0] - p[1])
    use = strong if len(found) < len(breaks) else breaks
    found = sorted(found[:len(use)])
    if len(found) < len(use):  # fewer pauses than sentence ends: pin each pause to the sentence end the estimate puts nearest
        use = sorted({min(use, key=lambda i: abs(base[i][1] - p[0])) for p in found}); found = found[:len(use)]
    out, a, t = [], 0, 0.0
    for i, (p0, p1) in zip(use, found):
        if i + 1 <= a or p0 <= t: continue
        out += spread(words[a:i + 1], t, p0); a, t = i + 1, p1
    return out + spread(words[a:], t, seconds)


def map_groups(toks, counts, groups):
    """Engine timings to caption words. `groups` are the spoken words the engine timed [(start, end, text)],
    `counts` how many of them each caption word is read as ('2,000' is two, 'S7' is two). When the counts
    do not add up (the phonemiser joined or split something), each sentence is matched on its own and only
    the sentence that disagrees is spread by syllables. Returns [(start, end)] per caption word, or None."""
    if not groups or not toks: return None
    if sum(counts) == len(groups):
        out, g = [], 0
        for c in counts:
            c = max(1, c); out.append((groups[g][0], groups[min(len(groups), g + c) - 1][1])); g += c
        return out
    ends = lambda items, key: [i for i, x in enumerate(items) if key(x).rstrip('"\')')[-1:] in '.!?']
    te, ge = ends(toks, lambda x: x), ends(groups, lambda x: x[2])
    if not te or te[-1] != len(toks) - 1: te.append(len(toks) - 1)
    if not ge or ge[-1] != len(groups) - 1: ge.append(len(groups) - 1)
    if len(te) != len(ge): return [(round(a, 3), round(b, 3)) for a, b in spread(toks, groups[0][0], groups[-1][1])]
    out, a, g = [], 0, 0
    for t1, g1 in zip(te, ge):
        part = map_groups(toks[a:t1 + 1], counts[a:t1 + 1], groups[g:g1 + 1]) if sum(counts[a:t1 + 1]) == g1 + 1 - g else spread(toks[a:t1 + 1], groups[g][0], groups[g1][1])
        out += part; a, g = t1 + 1, g1 + 1
    return out


def model_dir(): return Path(_env('VOICE_MODEL_DIR') or Path.home() / '.cache' / 'beyond-known' / 'kokoro')
def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''): h.update(chunk)
    return h.hexdigest()


def fetch_files(base, files, folder):
    """Pinned model files, downloaded once (the workflow caches the folder) and verified by SHA-256: a file
    that does not match is deleted, never loaded."""
    folder = Path(folder); folder.mkdir(parents=True, exist_ok=True)
    for name, (digest, cap) in files.items():
        path = folder / name
        if path.exists() and path.stat().st_size > 1000: continue  # verified when it was written
        tmp = path.with_suffix(path.suffix + '.part'); size = 0
        try:
            with requests.get(base + name, timeout=(15, 120), stream=True) as r:
                r.raise_for_status()
                with tmp.open('wb') as f:
                    for chunk in r.iter_content(1 << 20):
                        size += len(chunk)
                        if size > cap: raise ValueError('model file larger than expected')
                        f.write(chunk)
            if sha256(tmp) != digest: raise ValueError(f'{name}: checksum mismatch')
            tmp.replace(path)
        finally: tmp.unlink(missing_ok=True)
    return folder


def fetch_model(folder=None): return fetch_files(KOKORO_BASE, KOKORO_FILES, folder or model_dir())
def align_dir(): return Path(_env('VOICE_ALIGN_DIR') or Path.home() / '.cache' / 'beyond-known' / 'whisper-tiny.en')


SPEED = 1.15                           # the narrator's base pace (VOICE_SPEED); every sentence moves around it
HOOK_SPEED, HOOK_PITCH = 1.08, 1.05    # the first sentence: faster and a little higher, the way a person opens with news
EMPHASIS = 0.95                        # a sentence that carries a highlighted phrase is read this much slower
LAST_SPEED, LAST_PITCH = 0.94, 1.03    # the last sentence (the reveal): slower, starting from a fresh, higher pitch
PAUSE, PAUSE_HOOK, PAUSE_REVEAL, PAUSE_QUESTION = 0.16, 0.2, 0.4, 0.28  # seconds of silence added after a sentence, after the hook, before the last sentence, after a question (the model leaves about 0.2 s of its own around each)
PITCHES = (0.965, 1.025, 0.955, 1.035) # the sentences in between take turns: nobody starts every sentence on the same note


def sentence_spans(toks):
    """[(first word, end word)] of each sentence of a script's caption words."""
    words = [t[0] if isinstance(t, tuple) else t for t in toks]; out, a = [], 0
    for i, w in enumerate(words):
        if w.rstrip('"\')’”')[-1:] in '.!?' or i == len(words) - 1: out.append((a, i + 1)); a = i + 1
    return out


def prosody(text, speed=SPEED):
    """How the local narrator reads a script: one entry per sentence, {'text', 'words': (first, end), 'speed',
    'pitch', 'pause'} ('pause' = seconds of silence after it). A flat read is what makes a synthetic voice
    sound synthetic, so no two neighbouring sentences share pace and pitch: the hook is fast and high, short
    sentences are deliberate and long ones move, a highlighted phrase slows its sentence down, there is a
    real pause between sentences, a longer one before the last, and the last is slower. The average pace
    stays `speed`."""
    toks = tokens(text); spans = sentence_spans(toks); n = len(spans); out = []
    for i, (a, b) in enumerate(spans):
        words = [w for w, _ in toks[a:b]]; last = i == n - 1 and n > 1
        rate = min(1.07, max(0.93, 0.93 + 0.0175 * (len(words) - 4)))  # 4 words: 0.93, 8: 1.0, 12 or more: 1.07
        if any(hl for _, hl in toks[a:b]): rate *= EMPHASIS
        if i == 0: rate, pitch = HOOK_SPEED, HOOK_PITCH
        elif last: rate, pitch = min(rate, LAST_SPEED), LAST_PITCH
        else: pitch = PITCHES[(i - 1) % len(PITCHES)]
        if words[-1].rstrip('"\')’”').endswith('?'): pitch = max(pitch, 1.015)
        pause = 0.0 if i == n - 1 else PAUSE_REVEAL if i == n - 2 and n > 2 else PAUSE_HOOK if i == 0 else PAUSE_QUESTION if words[-1].rstrip('"\')’”').endswith('?') else PAUSE
        out.append({'text': ' '.join(words), 'words': (a, b), 'speed': rate, 'pitch': pitch, 'pause': pause})
    mean = sum(x['speed'] * (x['words'][1] - x['words'][0]) for x in out) / max(1, len(toks))
    for x in out: x['speed'] = round(min(1.5, max(0.7, speed * x['speed'] / mean)), 3)
    return out


def repitch(samples, ratio):
    """Band-limited resampling (FFT): the sentence plays `ratio` times faster and higher. The engine is asked
    for a read that much slower first, so only the pitch moves; within 5% the voice keeps its own colour."""
    import numpy as np
    n = len(samples); m = max(1, round(n / ratio))
    if n < 64 or m == n: return samples
    spec = np.fft.rfft(samples); out = np.zeros(m // 2 + 1, dtype=spec.dtype); k = min(len(spec), len(out)); out[:k] = spec[:k]
    return (np.fft.irfft(out, m) * (m / n)).astype(np.float32)


_KOKORO = {}
def kokoro(text, out):
    """Kokoro on the CPU, sentence by sentence as prosody() plans it: (wav path, [(start, end)] per caption
    word, voice name). Every sentence is one call (the model keeps its own intonation inside it), so its pace
    is the model's own; word times come from the phoneme lengths the model reports, moved by the real number
    of samples before them."""
    import numpy as np
    from kokoro_onnx import Kokoro
    logging.getLogger('phonemizer').setLevel(logging.ERROR)  # it warns on every number it expands
    folder = fetch_model()
    k = _KOKORO.get(str(folder)) or _KOKORO.setdefault(str(folder), Kokoro(str(folder / 'kokoro-v1.0.onnx'), str(folder / 'voices-v1.0.bin')))
    name = _env('VOICE_NAME', 'af_heart')
    try: speed = min(1.4, max(0.8, float(_env('VOICE_SPEED', str(SPEED)))))
    except ValueError: speed = SPEED
    toks = [w for w, _ in tokens(text)]; flat = _env('VOICE_PROSODY', 'on').lower() in OFF
    plan = [{'text': plain(text), 'words': (0, len(toks)), 'speed': speed, 'pitch': 1.0, 'pause': 0.0}] if flat else prosody(text, speed)
    audio, times, rate, at = [], [], RATE, 0
    for part in plan:
        samples, rate, timings = k.create_timed(part['text'], voice=name, speed=part['speed'] / part['pitch'], lang='en-us', sentence_pause=0.16, clause_pause=0.07)
        groups, word, start, end = [], '', 0.0, 0.0
        for t in [*timings, None]:
            if t is not None and t.phoneme != ' ':
                start = t.start if not word else start; word, end = word + t.phoneme, t.end; continue
            if word: groups.append((float(start), float(end), word))
            word = ''
        mine = toks[slice(*part['words'])]
        counts = [max(1, len(k.tokenizer.phonemize(w).split())) if re.search(r'\w', w) else 0 for w in mine]
        got = map_groups(mine, counts, groups)
        if not got: raise ValueError('the engine reported no word times')
        samples = repitch(np.asarray(samples, dtype=np.float32), part['pitch'])
        fade = min(len(samples) // 2, rate // 200)  # 5 ms: a sentence never starts or stops on a click
        if fade: samples[:fade] *= np.linspace(0, 1, fade, dtype=np.float32); samples[-fade:] *= np.linspace(1, 0, fade, dtype=np.float32)
        times += [(at / rate + a / part['pitch'], at / rate + b / part['pitch']) for a, b in got]
        audio += [samples, np.zeros(round(part['pause'] * rate), dtype=np.float32)]; at += len(samples) + len(audio[-1])
    with wave.open(str(out), 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes((np.clip(np.concatenate(audio), -1, 1) * 32767).astype('<i2').tobytes())
    return out, times, f'Kokoro {name}'


def gemini_script(text):
    """The transcript sent to Gemini TTS: the script itself (never a stage direction) with the two marks the
    docs give for delivery: the key word of each highlighted phrase in CAPITALS (emphasis) and a <short pause>
    before the last sentence (the reveal). Short words and anything with a digit or a capital inside stay as
    written, so nothing is spelled out letter by letter."""
    toks = tokens(text); words = [w for w, _ in toks]; spans = sentence_spans(toks); i = 0
    while i < len(toks):
        j = i
        while j < len(toks) and toks[j][1]: j += 1
        if j > i:
            core = lambda w: re.sub(r"^\W+|\W+$", '', w)
            pick = max(range(i, j), key=lambda x: (len(core(words[x])) if re.fullmatch(r"[a-z][a-z'’-]*", core(words[x])) else 0, x))
            c = core(words[pick])
            if len(c) >= 4 and re.fullmatch(r"[a-z][a-z'’-]*", c): words[pick] = words[pick].replace(c, c.upper(), 1)
            i = j
        else: i += 1
    if len(spans) > 2: words[spans[-1][0]] = '<short pause> ' + words[spans[-1][0]]
    return ' '.join(words)


def gemini_voice():
    name = _env('VOICE_GEMINI_NAME') or _env('GEMINI_VOICE') or GEMINI_VOICE
    if not re.fullmatch(r'[A-Za-z]{2,30}', name): raise ValueError('VOICE_GEMINI_NAME is not a voice name')
    return name


def gemini_request(text, model, name):
    """The request body, field for field as in https://aistudio.google.com/docs/speech-generation (Interactions API, single speaker)."""
    return {'model': model,
            'input': [{'type': 'user_input', 'content': [{'type': 'text', 'text': gemini_script(text), 'annotations': [{'type': 'speech_metadata', 'style': _env('VOICE_GEMINI_STYLE') or GEMINI_STYLE}]}]}],
            'response_format': {'type': 'audio'}, 'generation_config': {'speech_config': [{'voice': name}]}}


def _reason(r, key):
    """The error status and message of a refused request, shortened, for the log; '' when there is none."""
    try: err = r.json().get('error') or {}
    except Exception: return ''
    if not isinstance(err, dict): return ''
    text = ' '.join(str(err.get(k) or '') for k in ('status', 'message')).replace(key, '[key]').strip()
    return ': ' + re.sub(r'\s+', ' ', text)[:110] if text else ''


def gemini(text, out, timeout=(10, 60)):
    """Gemini TTS: (wav path, None: it returns audio only, voice name). Each model is asked once, never
    retried: a quota error (429), any other refusal, a timeout or a reply without audio (a blocked script
    comes back like that) moves on to the next model, and after the last one to the next engine. The key
    travels in a header and is never logged."""
    key = _env('GEMINI_API_KEY')
    if not key: raise RuntimeError('GEMINI_API_KEY is not set')
    name = gemini_voice(); last = None
    models = [_env('GEMINI_TTS_MODEL')] if _env('GEMINI_TTS_MODEL') else GEMINI_TTS
    for model in models:
        if not re.fullmatch(r'[\w.-]+', model): raise ValueError('GEMINI_TTS_MODEL is not a model name')
        if last: LOG.warning('Gemini TTS %s; trying %s', last, model)  # every model's own reason is in the log, not only the last one's
        try: r = requests.post(GEMINI_URL, headers={'x-goog-api-key': key}, timeout=timeout, json=gemini_request(text, model, name))
        except requests.RequestException as e:
            last = f'{model}: {type(e).__name__}'; continue
        if not r.ok:  # the API's own reason goes to the log (never the key): a wrong field or model name must not hide behind the fallback
            last = f'{model}: HTTP {r.status_code}' + (' (quota used up)' if r.status_code == 429 else '') + _reason(r, key); continue
        try:
            data = [c['data'] for s in r.json()['steps'] if s.get('type') == 'model_output' for c in s.get('content') or [] if c.get('type') == 'audio' and c.get('data')][-1]
            raw = base64.b64decode(data)
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            last = f'{model}: no audio in the reply (blocked or empty)'; continue
        if len(raw) > 20 * 1024 * 1024: raise ValueError('TTS audio too large')
        if raw[:4] == b'RIFF': Path(out).write_bytes(raw)
        else:  # headerless 16-bit PCM at 24 kHz
            with wave.open(str(out), 'wb') as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE); w.writeframes(raw)
        return out, None, f'Gemini {name}'
    raise RuntimeError(last or 'no TTS model')


ENGINES = {'kokoro': kokoro, 'gemini': gemini}


# ---------------------------------------------------------------- forced alignment: word times for any audio

ONES = 'zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split()
TENS = 'twenty thirty forty fifty sixty seventy eighty ninety'.split()


def say(n):
    """A whole number below a million the way it is heard: 2000 -> ['two', 'thousand']."""
    if n < 20: return [ONES[n]]
    if n < 100: return [TENS[n // 10 - 2]] + ([ONES[n % 10]] if n % 10 else [])
    if n < 1000: return [ONES[n // 100], 'hundred'] + (say(n % 100) if n % 100 else [])
    return say(n // 1000) + ['thousand'] + (say(n % 1000) if n % 1000 else [])


def heard_as(word):
    """A caption word as the units a listener (and the aligner) may hear, lower case: 'controllers.' ->
    ['controllers'], '2,000' -> ['2000'], "it's" -> ['its'], 'S7' -> ['s7']."""
    w = re.sub(r"[^\w]", '', word.lower().replace('’', "'").replace("'", ''))
    return [w] if w else []


def _same(a, b):
    """Do a script word and a heard word mean the same sound? Equal, or the same number in digits and in words."""
    if a == b: return True
    for x, y in ((a, b), (b, a)):
        if x.isdigit() and len(x) < 7 and ''.join(say(int(x))) == y: return True
    return False


def match(toks, heard):
    """Map the words an aligner heard [(start, end, text)] to the script's caption words: ([(start, end)] per
    caption word, share of them heard in order). Words heard as written anchor the timeline; whatever lies
    between two anchors (a name the model respelled, a number it wrote out, a word it missed) shares the time
    between them, one to one when the counts agree, else by syllables."""
    words = [t[0] if isinstance(t, tuple) else t for t in toks]
    a = [(heard_as(w) or ['?'])[0] for w in words]
    spoken = [(s, e, x) for s, e, t in heard for x in heard_as(t)]
    b = [x for _, _, x in spoken]
    if not a or not b: return None, 0.0
    blocks = difflib.SequenceMatcher(None, a, b, autojunk=False).get_matching_blocks()
    out = [None] * len(a); hit = 0
    for i, j, n in blocks:
        for k in range(n): out[i + k] = (spoken[j + k][0], spoken[j + k][1]); hit += 1
    edges = [(-1, -1)] + [(i + k, j + k) for i, j, n in blocks for k in range(n)] + [(len(a), len(b))]
    total = max(e for _, e, _ in spoken)
    for (i0, j0), (i1, j1) in zip(edges, edges[1:]):
        if i1 - i0 <= 1: continue
        mine = list(range(i0 + 1, i1)); theirs = spoken[j0 + 1:j1]
        if theirs: t0, t1 = theirs[0][0], theirs[-1][1]
        else: t0, t1 = (spoken[j0][1] if j0 >= 0 else 0.0), (spoken[j1][0] if j1 < len(b) else total)
        if len(theirs) == len(mine):
            for i, (s, e, x) in zip(mine, theirs): out[i] = (s, e); hit += _same(a[i], x) or difflib.SequenceMatcher(None, a[i], x).ratio() >= 0.6
        else:
            if theirs and ''.join(a[i] for i in mine) == ''.join(x for _, _, x in theirs) or (len(mine) == 1 and theirs and _same(a[mine[0]], ''.join(x for _, _, x in theirs))): hit += len(mine)  # '2,000' heard as 'two thousand', 'TurnTag' as 'turn tag'
            for i, se in zip(mine, spread([words[i] for i in mine], t0, max(t0, t1))): out[i] = se
    fixed = []; t = 0.0
    for s, e in out:  # never backwards, never an empty word
        s = max(t, s); e = max(s + 0.02, e); fixed.append((round(s, 3), round(e, 3))); t = s
    return fixed, hit / len(a)


class Mismatch(ValueError):
    """The audio does not say the script it was made from."""


FORCE_MAX = 29.5   # seconds of audio the aligner takes in one pass (Whisper hears 30 s at a time); a narration is at most 27 s by default
_WHISPER = {}
def _aligner():
    from faster_whisper import WhisperModel
    folder = fetch_files(WHISPER_BASE, WHISPER_FILES, align_dir())
    return _WHISPER.get(str(folder)) or _WHISPER.setdefault(str(folder), WhisperModel(str(folder), device='cpu', compute_type='int8', cpu_threads=2, local_files_only=True))


def _pcm(path):
    """Mono 16 kHz samples through FFmpeg: no second audio decoder to install or to trust with a file."""
    import numpy as np
    raw = subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-i', str(path), '-map', '0:a:0', '-ac', '1', '-ar', '16000', '-f', 'f32le', '-'], capture_output=True, check=True, timeout=120).stdout
    return np.frombuffer(raw[:len(raw) // 4 * 4], dtype=np.float32)


def force(path, toks):
    """Forced alignment proper: the model is not asked what was said, it is told (the script, word by word)
    and asked when, from its attention between each word and the audio (the same dynamic time warping
    Whisper uses for its own word times). Returns ([(start, end)] per caption word, how sure the model is
    that the audio says these words, 0-1: about 0.9 for the right script, about 0.1 for another one)."""
    import numpy as np
    from faster_whisper.tokenizer import Tokenizer
    from faster_whisper.audio import pad_or_trim
    model = _aligner(); features = model.feature_extractor(_pcm(path)); frames = min(3000, features.shape[-1] - 1)
    tk = Tokenizer(model.hf_tokenizer, model.model.is_multilingual, task='transcribe', language='en')
    per = [tk.encode(' ' + (t[0] if isinstance(t, tuple) else t)) for t in toks]; flat = [x for w in per for x in w]
    r = model.model.align(model.encode(np.expand_dims(pad_or_trim(features), 0)), tk.sot_sequence, [flat], frames, median_filter_width=7)[0]
    text = np.array([a[0] for a in r.alignments]); when = np.array([a[1] for a in r.alignments])
    jump = when[np.pad(np.diff(text), (1, 0), constant_values=1).astype(bool)] / model.tokens_per_second
    edge = np.pad(np.cumsum([len(w) for w in per]), (1, 0))
    return [(float(jump[edge[i]]), float(jump[edge[i + 1]])) for i in range(len(per))], float(np.mean(r.text_token_probs))


def hear(path):
    """The words in an audio file with their times, [(start, end, text)], as the local Whisper model
    transcribes them: the way in for audio too long for force()."""
    segments, _ = _aligner().transcribe(_pcm(path), language='en', beam_size=1, temperature=0.0, word_timestamps=True, condition_on_previous_text=False, vad_filter=False)
    return [(float(w.start), float(w.end), w.word) for s in segments for w in (s.words or [])]


def pin(times, toks, quiet, seconds):
    """Tighten aligned word times with the pauses FFmpeg finds in the audio to the millisecond (`quiet`:
    [(start, end)]): a sentence starts where the longest pause before it ends (and the word before that pause
    ends where it begins), any other word that starts inside or just after a pause starts at its end. Times
    come back in order, inside the audio, never empty."""
    words = [t[0] if isinstance(t, tuple) else t for t in toks]; out = []
    for i, (s, e) in enumerate(times):
        if i and words[i - 1].rstrip('"\')’”')[-1:] in '.!?':
            near = [(a, b) for a, b in quiet if b - a >= 0.15 and s - 0.8 <= b <= s + 0.35 and a >= out[i - 1][0] + 0.05]
            if near:
                a, b = max(near, key=lambda q: q[1] - q[0]); out[i - 1] = (out[i - 1][0], max(out[i - 1][0] + 0.02, min(out[i - 1][1], a) if out[i - 1][1] > a else a))
                out.append((b, max(e, b + 0.02))); continue
        near = [b for a, b in quiet if a - 0.05 <= s <= b + 0.12]
        out.append((near[0], max(e, near[0] + 0.02)) if near else (s, e))
    fixed = []; t = 0.0
    for s, e in out:
        s = min(seconds, max(t, s)); e = min(seconds, max(s + 0.02, e)); fixed.append((round(s, 3), round(max(s, e), 3))); t = s
    return fixed


def align(path, toks):
    """Word times for finished audio and its known script: ([(start, end)] per caption word, confidence).
    Raises Mismatch when the audio does not say the script (under ALIGN_MIN), so a voice that read something
    else is never captioned, and anything else (ImportError, a failed download) when it cannot work here."""
    seconds = duration(path)
    if seconds <= FORCE_MAX: times, share = force(path, toks)
    else: times, share = match(toks, hear(path))
    if not times or share < ALIGN_MIN: raise Mismatch(f'the audio does not match the script (confidence {share:.2f})')
    return pin(times, toks, [(a, b) for a, b in silences(path, least=0.1) if b < seconds], seconds), share


def duration(path):
    out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(path)], capture_output=True, text=True, timeout=30).stdout
    return float(out.strip())


def silences(path, noise=-34, least=0.1):
    """[(start, end)] of the silent stretches in an audio file (FFmpeg silencedetect); an open one ends at the file's end."""
    err = subprocess.run(['ffmpeg', '-hide_banner', '-nostats', '-i', str(path), '-map', '0:a:0', '-af', f'silencedetect=noise={noise}dB:d={least}', '-f', 'null', '-'],
                         capture_output=True, text=True, timeout=120).stderr
    starts = [float(x) for x in re.findall(r'silence_start: (-?[\d.]+)', err)]; ends = [float(x) for x in re.findall(r'silence_end: (-?[\d.]+)', err)]
    return [(max(0.0, s), ends[i] if i < len(ends) else float('inf')) for i, s in enumerate(starts)]


def onset(path, noise=-34):
    """Seconds until the first sound of an audio file (or of a video's sound): 0.0 when it starts at once."""
    first = next(iter(silences(path, noise, 0.02)), None)
    return round(first[1], 3) if first and first[0] <= 0.005 else 0.0


def finish(raw, out, times, limit):
    """Cut the silence before the first word and after the last (speech starts on frame 1), speed the read
    up by at most 12% when it would overrun `limit` seconds, and write 44.1 kHz mono. Returns (seconds,
    word times moved the same way)."""
    quiet = silences(raw); total = duration(raw)
    head = quiet[0][1] if quiet and quiet[0][0] <= 0.005 and quiet[0][1] < total else 0.0
    tail = quiet[-1][0] if quiet and quiet[-1][1] >= total - 0.02 and quiet[-1][0] > head else total
    head = max(0.0, head - 0.01); tail = min(total, tail + 0.12)  # keep the first consonant's attack and the last word's decay
    tempo = min(1.12, max(1.0, (tail - head) / limit)) if limit else 1.0
    chain = f'atrim=start={head:.3f}:end={tail:.3f},asetpts=PTS-STARTPTS,' + (f'atempo={tempo:.4f},' if tempo > 1.001 else '') + 'aresample=44100'
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', str(raw), '-af', chain, '-ac', '1', '-c:a', 'pcm_s16le', str(out)], check=True, timeout=120)
    seconds = duration(out)
    if times: times = [(round(min(seconds, max(0.0, (a - head) / tempo)), 3), round(min(seconds, max(0.0, (b - head) / tempo)), 3)) for a, b in times]
    return seconds, times, head, tempo


def check(words, seconds, limit=None):
    """Reasons a narration cannot be used (empty list = fine): implausible length for its words, words out
    of order or outside the audio, or longer than the reel may be."""
    n = len(words); bad = []
    if n < 8 or seconds <= 0: return ['too short']
    if not PACE[0] <= n / seconds <= PACE[1]: bad.append(f'{n} words in {seconds:.1f} s is not a narrator\'s pace')
    if limit and seconds > limit: bad.append(f'{seconds:.1f} s is over the {limit:.0f} s limit')
    if any(not (0 <= w[1] <= w[2] <= seconds + 0.05) for w in words) or any(b[1] < a[1] - 0.001 for a, b in zip(words, words[1:])): bad.append('word times out of order')
    return bad


def synth(text, folder, limit=None, order=None, guard=None):
    """Narrate `text` with the first engine that works. Returns {'path', 'seconds', 'words': [[word, start,
    end, highlighted]], 'engine', 'voice', 'timing': 'engine'|'aligned'|'estimated', 'onset'} or None; never raises."""
    toks = tokens(text)
    if not toks: return None
    folder = Path(folder)
    for name in (engines() if order is None else order):
        raw, out = folder / f'voice-{name}-raw.wav', folder / 'voice.wav'
        try:
            if guard: guard(name)  # the caller's quota and deadline checks: raising skips this engine
            _, times, label = ENGINES[name](text, raw)
            seconds, times, _, _ = finish(raw, out, times, limit)
            timing = 'engine' if times else 'estimated'
            if not times:  # audio only: hear it and line it up with the script
                try:
                    times, share = align(out, toks); timing = 'aligned'
                except Mismatch: raise
                except Exception as e:  # no aligner on this machine, or it broke: the voice is kept and its captions land a phrase at a time
                    LOG.warning('Aligner unavailable (%s: %s); word times are estimated from the pauses', type(e).__name__, str(e)[:120])
                    times = estimate(toks, seconds, silences(out, least=0.12))
            if len(times) != len(toks): raise ValueError('word times do not match the script')
            words = [[w, a, max(a, b), hl] for (w, hl), (a, b) in zip(toks, times)]
            first = onset(out)
            if first > ONSET_MAX: raise ValueError(f'speech starts {first:.2f} s in')
            bad = check(words, seconds, limit)
            if bad: raise ValueError('; '.join(bad))
            LOG.info('Narration: %s, %.1f s, %s words (%.0f wpm), word times from the %s', label, seconds, len(words), 60 * len(words) / seconds, {'engine': 'engine', 'aligned': 'aligner'}.get(timing, 'pauses (estimated)'))
            return {'path': out, 'seconds': round(seconds, 3), 'words': words, 'engine': name, 'voice': label, 'timing': timing, 'onset': first}
        except Exception as e:
            LOG.warning('Voice engine %s unavailable (%s: %s)', name, type(e).__name__, str(e)[:160])
        finally: raw.unlink(missing_ok=True)
    return None
