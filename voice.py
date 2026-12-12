"""AI narration for reels: the fact-checked `voiceover` script read aloud, with the time of every word.

Engines; when every one in the chain fails the reel is made as before, with music only:
- kokoro (the default, VOICEOVER=auto): Kokoro-82M through kokoro-onnx on the runner's CPU (model and code
  Apache 2.0, no key, no quota, nothing that could ever be billed). The model reports each phoneme's
  length, so word times come from the engine itself, and the same text always gives the same audio: one
  narrator, every day.
- gemini (only with VOICEOVER=gemini; Kokoro stays behind it as the fallback): Gemini TTS through
  GEMINI_API_KEY. Google lists it as free of charge on the free tier, but a key whose project has billing
  switched on is charged for it, its free daily limit is not published, and it returns audio only, so word
  times are estimated from syllables and pinned to the pauses found in the audio: good to the phrase,
  less exact inside one. It is therefore never called unless the owner asks for it.
Speech starts on the reel's first frame (leading silence is cut) and the audio is rejected when its length
is implausible for its word count. A synthetic voice is always disclosed (see main.credit_lines).
"""
from __future__ import annotations
import base64, hashlib, logging, os, re, subprocess, wave
from pathlib import Path
import requests

LOG = logging.getLogger('beyond-known')
OFF = ('0', 'false', 'no', 'off', 'none')
RATE = 24000
MIN_WORDS, MAX_WORDS = 40, 70          # the script's length: 15-25 s at a narrator's pace
PACE = (1.9, 4.2)                      # plausible words per second of finished narration (150-180 wpm is 2.5-3)
ONSET_MAX = 0.3                        # speech must be heard within this many seconds of frame 1
CREDIT = 'AI-generated narration'
# Kokoro v1.0 (fp32: the int8 file is smaller but slower on x86 and audibly rougher), pinned by SHA-256.
KOKORO_BASE = 'https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.1/'
KOKORO_FILES = {'kokoro-v1.0.onnx': ('beb0d1848dee9a49da392cc3df26958d46cfa35d321edf434f52949153f0df3a', 340_000_000),
                'voices-v1.0.bin': ('bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d', 30_000_000)}
GEMINI_TTS = ['gemini-3.8-flash-tts', 'gemini-3.8-flash-lite-tts']
GEMINI_STYLE = 'energetic science news narrator: confident, clear, brisk pace, no pauses for effect'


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


def fetch_model(folder=None):
    """The pinned Kokoro files, downloaded once (the workflow caches the folder) and verified by SHA-256:
    a file that does not match is deleted, never loaded."""
    folder = Path(folder or model_dir()); folder.mkdir(parents=True, exist_ok=True)
    for name, (digest, cap) in KOKORO_FILES.items():
        path = folder / name
        if path.exists() and path.stat().st_size > 1000: continue  # verified when it was written
        tmp = path.with_suffix('.part'); size = 0
        try:
            with requests.get(KOKORO_BASE + name, timeout=(15, 120), stream=True) as r:
                r.raise_for_status()
                with tmp.open('wb') as f:
                    for chunk in r.iter_content(1 << 20):
                        size += len(chunk)
                        if size > cap: raise ValueError('voice model larger than expected')
                        f.write(chunk)
            if sha256(tmp) != digest: raise ValueError(f'{name}: checksum mismatch')
            tmp.replace(path)
        finally: tmp.unlink(missing_ok=True)
    return folder


_KOKORO = {}
def kokoro(text, out):
    """Kokoro on the CPU: (wav path, [(start, end)] per caption word, voice name)."""
    import numpy as np
    from kokoro_onnx import Kokoro
    logging.getLogger('phonemizer').setLevel(logging.ERROR)  # it warns on every number it expands
    folder = fetch_model()
    k = _KOKORO.get(str(folder)) or _KOKORO.setdefault(str(folder), Kokoro(str(folder / 'kokoro-v1.0.onnx'), str(folder / 'voices-v1.0.bin')))
    name = _env('VOICE_NAME', 'af_heart')
    try: speed = min(1.4, max(0.8, float(_env('VOICE_SPEED', '1.15'))))
    except ValueError: speed = 1.15
    samples, rate, timings = k.create_timed(plain(text), voice=name, speed=speed, lang='en-us', sentence_pause=0.16, clause_pause=0.06)
    groups, word, start, end = [], '', 0.0, 0.0
    for t in [*timings, None]:
        if t is not None and t.phoneme != ' ':
            start = t.start if not word else start; word, end = word + t.phoneme, t.end; continue
        if word: groups.append((float(start), float(end), word))
        word = ''
    toks = [w for w, _ in tokens(text)]
    counts = [max(1, len(k.tokenizer.phonemize(w).split())) if re.search(r'\w', w) else 0 for w in toks]
    times = map_groups(toks, counts, groups)
    if not times: raise ValueError('the engine reported no word times')
    with wave.open(str(out), 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate)
        w.writeframes((np.clip(samples, -1, 1) * 32767).astype('<i2').tobytes())
    return out, times, f'Kokoro {name}'


def gemini(text, out, timeout=90):
    """Gemini TTS (Interactions API, free tier): (wav path, None: no word times, voice name)."""
    key = _env('GEMINI_API_KEY')
    if not key: raise RuntimeError('GEMINI_API_KEY is not set')
    name = _env('GEMINI_VOICE', 'Puck'); last = 'no TTS model'
    if not re.fullmatch(r'[A-Za-z]{2,30}', name): raise ValueError('GEMINI_VOICE is not a voice name')
    models = [_env('GEMINI_TTS_MODEL')] if _env('GEMINI_TTS_MODEL') else GEMINI_TTS
    for model in models:
        if not re.fullmatch(r'[\w.-]+', model): raise ValueError('GEMINI_TTS_MODEL is not a model name')
        try:
            r = requests.post('https://generativelanguage.googleapis.com/v1beta/interactions', headers={'x-goog-api-key': key}, timeout=timeout,
                              json={'model': model, 'input': [{'type': 'user_input', 'content': [{'type': 'text', 'text': plain(text), 'annotations': [{'type': 'speech_metadata', 'style': GEMINI_STYLE}]}]}],
                                    'response_format': {'type': 'audio'}, 'generation_config': {'speech_config': [{'voice': name}]}})
        except requests.RequestException as e:
            last = f'{model}: {type(e).__name__}'; continue
        if not r.ok:
            last = f'{model}: HTTP {r.status_code}'; continue
        try:
            data = [c['data'] for s in r.json()['steps'] if s.get('type') == 'model_output' for c in s.get('content') or [] if c.get('type') == 'audio' and c.get('data')][-1]
            raw = base64.b64decode(data)
        except (KeyError, IndexError, TypeError, ValueError):
            last = f'{model}: no audio in reply'; continue
        if len(raw) > 20 * 1024 * 1024: raise ValueError('TTS audio too large')
        if raw[:4] == b'RIFF': Path(out).write_bytes(raw)
        else:  # headerless 16-bit PCM at 24 kHz
            with wave.open(str(out), 'wb') as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE); w.writeframes(raw)
        return out, None, f'Gemini {name}'
    raise RuntimeError(last)


ENGINES = {'kokoro': kokoro, 'gemini': gemini}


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
    end, highlighted]], 'engine', 'voice', 'timing': 'engine'|'estimated', 'onset'} or None; never raises."""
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
            if not times: times = estimate(toks, seconds, silences(out, least=0.12))
            if len(times) != len(toks): raise ValueError('word times do not match the script')
            words = [[w, a, max(a, b), hl] for (w, hl), (a, b) in zip(toks, times)]
            first = onset(out)
            if first > ONSET_MAX: raise ValueError(f'speech starts {first:.2f} s in')
            bad = check(words, seconds, limit)
            if bad: raise ValueError('; '.join(bad))
            LOG.info('Narration: %s, %.1f s, %s words (%.0f wpm), word times from the %s', label, seconds, len(words), 60 * len(words) / seconds, 'engine' if timing == 'engine' else 'pauses (estimated)')
            return {'path': out, 'seconds': round(seconds, 3), 'words': words, 'engine': name, 'voice': label, 'timing': timing, 'onset': first}
        except Exception as e:
            LOG.warning('Voice engine %s unavailable (%s: %s)', name, type(e).__name__, str(e)[:160])
        finally: raw.unlink(missing_ok=True)
    return None
