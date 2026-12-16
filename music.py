"""Free background music for reels, and the beat analysis the reel is cut to.

Only CC0, public-domain and CC BY tracks are used (credited in the caption), and only from hosts
that allow direct downloads to identified clients: Freesound (HQ MP3 previews) and Wikimedia
Commons. Jamendo refuses automated downloads, so it is not used. Instrumental tracks with energy and
a clear beat are preferred: analyse() finds the beat of the chosen track (tempo, beat positions, the
strongest stretch) with FFmpeg and plain Python, design.py cuts the reel to that grid, and mix() starts
the track on the chosen beat. Without a usable track the reel gets the built-in pulse bed (synth()).
"""
from __future__ import annotations
import logging, math, os, re, tempfile, time
from pathlib import Path
from urllib.parse import urlparse
import requests
import credits

LOG = logging.getLogger('beyond-known')
SEARCH = 'https://api.openverse.org/v1/audio/'
LICENSES = {'cc0': 'CC0', 'pdm': 'Public domain', 'by': 'CC BY'}
HOSTS = ('cdn.freesound.org', 'upload.wikimedia.org')
UA = {'User-Agent': 'BeyondKnownEditorial/1.0 (+https://t.me/thebeyondknown; one background track per day)'}
MAX_BYTES = 15 * 1024 * 1024
# Speech, singing and sound effects make a poor reading bed.
AVOID = re.compile(r'\b(vocals?|voice|singing|sung|lyrics|rap|speech|spoken|podcast|narration|talk|scream|laugh|applause|crowd|siren|alarm|explosion)\b', re.I)
DRIVE = {'upbeat', 'energetic', 'driving', 'beat', 'drums', 'percussion', 'pulse', 'rhythmic', 'groove', 'action', 'epic', 'electronic', 'synthwave', 'techno', 'edm', 'trailer'}
DULL = {'ambient', 'calm', 'relaxing', 'meditation', 'sleep', 'drone', 'slow', 'peaceful', 'lullaby', 'soothing', 'atmosphere', 'background'}
MOODS = {  # niche -> default searches when the AI gives no mood
    'Space': ['epic cinematic music', 'space cinematic'], 'Cybersecurity': ['dark electronic music', 'suspense synth'],
    'AI': ['futuristic electronic music', 'driving electronic'], 'Technology': ['upbeat electronic', 'electronic beat'],
    'Physics': ['mysterious electronic beat', 'cinematic pulse'], 'Math': ['curious electronic beat', 'mystery pulse'],
    'Biology': ['adventurous percussion', 'uplifting cinematic'], 'Earth & Climate': ['dramatic cinematic', 'intense orchestral'],
    'Health & Mind': ['hopeful uplifting instrumental', 'inspiring piano beat'],
}


def _env(name, default=''): return (os.getenv(name) or default).strip()
def enabled(reviewing=False):
    """MUSIC=auto (default): music only when a human reviews each draft. true/false force it."""
    v = _env('MUSIC', 'auto').lower()
    return reviewing if v == 'auto' else v not in ('0', 'false', 'no', 'off')


def words(text): return set(re.findall(r'[a-z]{3,}', (text or '').lower()))
def describe(r): return ' '.join([r.get('title') or ''] + [t.get('name', '') for t in (r.get('tags') or []) if isinstance(t, dict)] + [str(g) for g in (r.get('genres') or [])])


def credit(r):
    lic = LICENSES.get(r.get('license', ''), 'CC')
    ver = re.sub(r'[^0-9.]', '', str(r.get('license_version') or ''))[:5]
    ver = f" {ver}" if ver and r.get('license') == 'by' else ''
    creator = credits.text(r.get('creator'), 60)
    who = f" by {creator}" if creator else ''
    title = credits.text(r.get('title'), 80) or 'Track'
    return f'"{title}"{who}, {lic}{ver}'



def search(query, page_size=20):
    r = requests.get(SEARCH, params={'q': query, 'license': ','.join(LICENSES), 'mature': 'false', 'page_size': page_size,
                                     'source': 'freesound,wikimedia_audio'}, headers=UA, timeout=15)
    r.raise_for_status()
    return r.json().get('results', [])


def candidates(moods, seconds):
    """Rank tracks by mood match; long enough to cover the reel is a bonus (shorter ones are looped)."""
    want = words(' '.join(moods)) - {'music'}
    seen, out = set(), []
    for q in [m for m in moods if m][:3]:
        try: results = search(q)
        except Exception as e:
            LOG.warning('Music search unavailable for %r (%s)', q, type(e).__name__); continue
        for r in results:
            url, dur = r.get('url') or '', (r.get('duration') or 0) / 1000
            if url in seen or urlparse(url).scheme != 'https' or urlparse(url).hostname not in HOSTS: continue
            if r.get('license') not in LICENSES or AVOID.search(describe(r)) or not 15 <= dur <= 900: continue
            seen.add(url)
            text = words(describe(r))
            score = (3 * len(want & text) + 2 * bool({'music', 'instrumental', 'soundtrack', 'cinematic', 'electronic', 'beat', 'loop'} & text) + (dur >= seconds)
                     + 0.5 * (r.get('license') in ('cc0', 'pdm')) + len(DRIVE & text) - 2 * len(DULL & text))  # cc0/pdm: no attribution needed
            out.append(dict(r, _query=q, _score=score))
    out.sort(key=lambda r: -r['_score'])
    return out


def download(url, folder):
    if urlparse(url).scheme != 'https' or urlparse(url).hostname not in HOSTS: raise ValueError('music host not allowed')
    Path(folder).mkdir(parents=True, exist_ok=True)
    path = Path(folder) / ('music' + (Path(urlparse(url).path).suffix or '.mp3'))
    for attempt in range(2):
        r = requests.get(url, headers=UA, timeout=30, stream=True)
        if r.status_code not in (429, 503) or attempt: break
        r.close(); time.sleep(4)
    writing = False
    try:
        with r:
            urls = [item.url for item in r.history] + [r.url]
            if any(urlparse(u).scheme != 'https' or urlparse(u).hostname not in HOSTS for u in urls):
                raise ValueError('music redirect host not allowed')
            r.raise_for_status()
            if not r.headers.get('content-type', '').lower().startswith(('audio/', 'application/ogg', 'video/ogg')): raise ValueError('not an audio file')
            size = 0
            with path.open('wb') as f:
                writing = True
                for chunk in r.iter_content(65536):
                    size += len(chunk)
                    if size > MAX_BYTES: raise ValueError('music file too large')
                    f.write(chunk)
    except Exception:
        if writing: path.unlink(missing_ok=True)
        raise
    return path


LIBRARY_FILE = Path(__file__).with_name('music_library.json')
CATEGORY_TAGS = {  # reels are short and fast: each niche leans to music with drive
    'Space': ['space', 'epic', 'cinematic', 'grand', 'wonder', 'discovery', 'futuristic'], 'Cybersecurity': ['dark', 'tense', 'cyber', 'driving', 'suspense'],
    'AI': ['ai', 'electronic', 'futuristic', 'driving', 'tech'], 'Technology': ['tech', 'electronic', 'upbeat', 'modern', 'driving'],
    'Physics': ['physics', 'mysterious', 'wonder', 'curious', 'cinematic', 'discovery'], 'Math': ['math', 'curious', 'thoughtful', 'mystery', 'electronic'],
    'Biology': ['biology', 'discovery', 'nature', 'adventurous', 'uplifting'], 'Earth & Climate': ['climate', 'dramatic', 'serious', 'intense', 'driving'],
    'Health & Mind': ['mind', 'health', 'hopeful', 'uplifting', 'inspiring', 'reflective'],
}
CALM_OK = {'Health & Mind'}  # the only niche where a gentle track may be the better fit (a sleepy one never is)
SLEEPY = 1  # library energy level that is never laid under a reel outside CALM_OK


def library():
    import json
    try: return json.loads(LIBRARY_FILE.read_text(encoding='utf-8'))
    except Exception as e:
        LOG.warning('Music library unavailable (%s)', type(e).__name__); return []


def pick_from_library(moods, category, recent=()):
    """Best curated tracks for the story: mood words from the AI plus the niche's typical moods, then
    ranked for what a short reel needs. A clear beat to cut to comes first (`pulse`, measured per track
    with analyse(): any fitting track at or above MIN_PULSE beats every one below it), then mood fit, energy and pulse together. Sleepy tracks are left out; tracks used recently are
    skipped so the channel doesn't repeat itself."""
    want = words(' '.join(moods or [])) | set(CATEGORY_TAGS.get(category, ['upbeat', 'electronic', 'driving']))
    calm = category in CALM_OK
    scored = []
    for t in library():
        if t.get('id') in recent or t.get('license') not in LICENSES: continue
        energy, pulse = t.get('energy', 2), float(t.get('pulse') or 0)
        if energy <= SLEEPY and not calm: continue
        tags = set(t.get('moods') or [])
        fit = 3 * len(want & tags) + len(set(CATEGORY_TAGS.get(category, [])) & tags)
        if not fit: continue
        drive = (0 if calm else 2 * (energy - 2)) + 8 * pulse + (2 if pulse >= MIN_PULSE else 0)  # a 12-second reel needs momentum
        scored.append((pulse >= MIN_PULSE, fit + drive, pulse, energy, t))
    scored.sort(key=lambda x: (-x[0], -x[1], -x[2], -x[3]))
    return [t for *_, t in scored][:4]


def choose(moods, category, seconds, folder, recent=()):
    """Return (local audio path, metadata) or None: a curated track first, then an open search."""
    for t in pick_from_library(moods, category, recent):
        try: path = download(t['url'], folder)
        except Exception as e:
            LOG.info('Skipped library track %s (%s)', t.get('id'), e); continue
        meta = {'id': t['id'], 'title': credits.text(t['title'], 80), 'creator': credits.text(t['artist'], 60), 'license': t['license'],
                'license_version': t.get('license_version', ''), 'license_url': credits.link(t.get('license_url'), credits.LICENSE_HOSTS),
                'landing': credits.link(t.get('landing'), credits.LANDING_HOSTS), 'source': 'library', 'query': ' '.join(moods or [category]),
                'credit': credit({'title': t['title'], 'creator': t['artist'], 'license': t['license'], 'license_version': t.get('license_version', '')})}
        LOG.info('Music (curated, for %r): %s', meta['query'], meta['credit'])
        return path, meta
    return search_choose(moods, category, seconds, folder)


def search_choose(moods, category, seconds, folder):
    """Open search (Freesound/Wikimedia) when the library has nothing suitable."""
    moods = [re.sub(r'[^\w\s-]', '', m)[:40] for m in (moods or []) if isinstance(m, str) and m.strip()][:2] + MOODS.get(category, ['upbeat electronic'])
    pool = [c for c in candidates(moods, seconds) if c['_score'] >= 2][:3]
    if not pool:  # widen the search before giving up
        pool = [c for c in candidates(BROAD, seconds) if c['_score'] >= 2][:3]
    for r in pool:
        try: path = download(r['url'], folder)
        except Exception as e:
            LOG.info('Skipped music %s (%s)', urlparse(r.get('url', '')).hostname, e); continue
        meta = {'title': credits.text(r.get('title'), 80), 'creator': credits.text(r.get('creator'), 60), 'license': r.get('license'), 'license_version': r.get('license_version') or '',
                'license_url': credits.link(r.get('license_url'), credits.LICENSE_HOSTS), 'landing': credits.link(r.get('foreign_landing_url'), credits.LANDING_HOSTS), 'source': r.get('source') or '',
                'query': r['_query'], 'credit': credit(r)}
        LOG.info('Music (query %r): %s', meta['query'], meta['credit'])
        return path, meta
    LOG.info('No suitable openly licensed music found'); return None


BROAD = ['upbeat electronic music', 'driving cinematic music', 'electronic beat instrumental']


def best_start(path, seconds):
    """Where the reel's stretch of the track should begin: the most energetic window of `seconds`
    (by EBU R128 momentary loudness), so reels open on the strong part, not a quiet intro."""
    import math, subprocess
    out = subprocess.run(['ffmpeg', '-hide_banner', '-nostats', '-i', str(path), '-af', 'ebur128', '-f', 'null', '-'],
                         capture_output=True, text=True, timeout=120).stderr
    pts = [(float(t), float(m)) for t, m in re.findall(r't:\s*([\d.]+)\s+TARGET:.*?M:\s*(-?[\d.]+|-inf)', out) if m != '-inf']
    if not pts or pts[-1][0] <= seconds + 3: return 0.0
    step = max(1, round(seconds / 0.1))  # samples are 100 ms apart
    power = [10 ** (m / 10) for _, m in pts]
    best, best_i, window = -1.0, 0, sum(power[:step])
    last_start = pts[-1][0] - seconds - 2  # leave room for the fade-out inside the track
    for i in range(0, len(power) - step):
        if pts[i][0] > last_start: break
        if window > best: best, best_i = window, i
        window += power[i + step] - power[i]
    return round(max(0.0, pts[best_i][0] - 0.4), 1)  # M is a 400 ms window ending at t


BEAT_RATE = 200       # onset-envelope samples per second (5 ms steps; a video frame is 33 ms)
BEAT_DELAY = 0.012    # the envelope filters report a hit this much late (measured with a click track)
PERIODS = (0.36, 0.72)  # beat length searched, in seconds: 83-167 BPM (faster or slower tempi fold into it)
DEFAULT_PERIOD = 0.5  # 120 BPM: the built-in bed, and the grid when a track has no usable pulse
MIN_PULSE = 0.2       # below this the "beat" is guesswork: the track has no steady pulse to cut to


def onsets(path, limit=150.0):
    """Onset-strength curve of the first `limit` seconds, BEAT_RATE values per second, as (kick band,
    everything above it). FFmpeg does the signal work (band split, rectify, smooth, decimate), so no
    audio library is needed: a value is high where that band suddenly gets louder, i.e. on a hit."""
    import array, subprocess
    band = lambda f: f'{f},aeval=abs(val(0)):c=same,lowpass=f=30,aresample={BEAT_RATE},aformat=sample_fmts=flt:channel_layouts=mono'
    raw = subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-t', f'{limit:.1f}', '-i', str(path), '-filter_complex',
                          f"[0:a]aformat=channel_layouts=mono,aresample=8000,asplit[a][b];[a]{band('lowpass=f=160')}[lo];"
                          f"[b]{band('highpass=f=160')}[hi];[lo][hi]amerge=inputs=2[o]", '-map', '[o]', '-f', 'f32le', '-'],
                         capture_output=True, timeout=120, check=True).stdout
    env = array.array('f'); env.frombytes(raw[:len(raw) // 8 * 8])
    out = []
    for ch in (0, 1):
        e = [math.log1p(600 * max(0.0, v)) for v in env[ch::2]]
        o = [0.0, 0.0] + [max(0.0, e[i] - e[i - 2]) for i in range(2, len(e))]
        mean = sum(o) / max(1, len(o)) or 1.0
        out.append([v / mean for v in o])
    level = [a + b for a, b in zip(env[0::2], env[1::2])]
    return out[0], out[1], level


def _tempo(o):
    """Beat length in seconds from the curve's self-similarity (a steady pulse repeats every beat)."""
    lo, hi = round(PERIODS[0] * BEAT_RATE), round(PERIODS[1] * BEAT_RATE)
    n = len(o)
    def ac(lag):
        return sum(o[i] * o[i + lag] for i in range(0, n - lag, 2)) / max(1, (n - lag) // 2)
    best, best_lag = -1.0, round(DEFAULT_PERIOD * BEAT_RATE)
    for lag in range(lo, hi + 1):
        score = ac(lag) + 0.5 * ac(2 * lag)
        if score > best: best, best_lag = score, lag
    return best_lag / BEAT_RATE


def _comb(o, t0, t1, period):
    """Fit a steady beat grid to the curve between t0 and t1: (score, exact beat length, time of a beat)."""
    a, b = max(0, round(t0 * BEAT_RATE)), min(len(o), round(t1 * BEAT_RATE))
    sm = [0.0] * len(o)
    for i in range(max(2, a), min(len(o) - 2, b)):  # +-10 ms tolerance around each grid point
        sm[i] = o[i] + 0.6 * (o[i - 1] + o[i + 1]) + 0.2 * (o[i - 2] + o[i + 2])
    best = (-1.0, period, t0)
    for k in range(-40, 41):
        per = period * (1 + k * 0.001) * BEAT_RATE
        for ph in range(int(per) + 1):
            s, x = 0.0, a + ph
            while x < b - 1:
                s += sm[int(x + 0.5)]; x += per
            s /= max(1.0, (b - a) / per)
            if s > best[0]: best = (s, per / BEAT_RATE, (a + ph) / BEAT_RATE)
    return best


def _pulse(o, t0, t1, period, phase):
    """0..1: how much of the hits' strength sits on the beat grid and its half-beats (0 = no better than
    chance, i.e. no steady pulse; 1 = every hit is on it)."""
    a, b = max(0, round(t0 * BEAT_RATE)), min(len(o), round(t1 * BEAT_RATE))
    total = sum(o[a:b]) or 1.0
    tol = 0.03; on = 0.0; t = phase - period * int((phase - t0) / period)
    while t < t1:
        i0, i1 = max(a, round((t - tol) * BEAT_RATE)), min(b, round((t + tol) * BEAT_RATE) + 1)
        on += sum(o[i0:i1]); t += period / 2
    chance = min(0.9, 4 * tol / period)
    return round(max(0.0, min(1.0, (on / total - chance) / (1 - chance))), 3)


def analyse(path, seconds):
    """Find the beat of a track and the best stretch of `seconds` to use: {'start', 'period', 'bpm', 'pulse'}.
    start is the time of a strong beat opening the most energetic stretch (the reel's first frame lands on
    it), period the exact beat length there, pulse how clear the beat is (see MIN_PULSE)."""
    low, high, level = onsets(path)
    o = [a + b for a, b in zip(low, high)]
    length = len(o) / BEAT_RATE
    if length < 4: raise ValueError('track too short to analyse')
    own = _tempo(o)
    span = min(seconds + 1.0, length)
    # Loudest stretches first (0.5 s steps); a quiet intro or an outro is never the reel's bed.
    step = BEAT_RATE // 2; n = round(span * BEAT_RATE)
    prefix = [0.0]
    for v in level: prefix.append(prefix[-1] + v)
    starts = sorted(range(0, max(1, len(o) - n - BEAT_RATE), step), key=lambda i: prefix[min(len(o), i + n)] - prefix[i], reverse=True)
    picked = []
    for i in starts:
        if all(abs(i - j) >= 6 * BEAT_RATE for j in picked): picked.append(i)
        if len(picked) == 3: break
    loudest = (prefix[min(len(o), picked[0] + n)] - prefix[picked[0]]) or 1.0
    best = None
    for i in picked:
        t0 = i / BEAT_RATE; t1 = min(length, t0 + span)
        _, per, ph = _comb(o, t0, t1, own)
        pulse = _pulse(o, t0, t1, per, ph)
        score = pulse + 0.3 * (prefix[min(len(o), i + n)] - prefix[i]) / loudest
        if best is None or score > best[0]: best = (score, t0, t1, per, ph, pulse)
    _, t0, t1, per, ph, pulse = best
    # Open on the bar's strongest beat: of the first four beats, the one whose kicks (every 4th beat) are heaviest.
    def weight(k):
        s, t = 0.0, ph + k * per
        while t < t1:
            i = round(t * BEAT_RATE); s += max(low[max(0, i - 3):i + 4] or [0.0]); t += 4 * per
        return s
    k = max(range(4), key=weight)
    start = ph + k * per
    if start + seconds > length - 0.3 and start - 4 * per >= 0: start -= 4 * per
    return {'start': round(max(0.0, start - BEAT_DELAY), 3), 'period': round(per, 4), 'bpm': round(60 / per, 1), 'pulse': pulse}


def synth(path, seconds, period=DEFAULT_PERIOD):
    """An original, licence-free bed with a pulse (generated here, so no credit or copyright question): kick on
    every beat, off-beat hats, a moving bass, a plucked minor arpeggio and a pad that ducks to the kick.
    Its tempo is exact (120 BPM, a beat on the first sample), so a reel cut to DEFAULT_PERIOD lands on it."""
    import subprocess
    B = period
    kick = f'0.85*sin(2*PI*(46*mod(t,{B})+4.2*(1-exp(-30*mod(t,{B})))))*exp(-9*mod(t,{B}))'
    hats = f'0.10*(random(0)*2-1)*exp(-55*mod(t+{B / 2},{B}))+0.035*(random(1)*2-1)*exp(-90*mod(t,{B / 4}))'
    root = f'if(lt(mod(t,{16 * B}),{8 * B}),55,if(lt(mod(t,{16 * B}),{12 * B}),43.65,49))'  # A for two bars, then F and G: the bass line moves
    duck = f'min(1,4*mod(t,{B}))'
    bass = f'0.30*{duck}*(sin(2*PI*{root}*t)+0.35*sin(4*PI*{root}*t))'
    note = f'if(lt(mod(t,{2 * B}),{B / 2}),220,if(lt(mod(t,{2 * B}),{B}),261.63,if(lt(mod(t,{2 * B}),{1.5 * B}),329.63,440)))'
    arp = f'0.13*exp(-11*mod(t,{B / 2}))*(sin(2*PI*{note}*t)+0.4*sin(4*PI*{note}*t))'
    pad = f'0.05*{duck}*(sin(2*PI*220*t)+sin(2*PI*261.63*t)+sin(2*PI*329.63*t))'
    expr = '+'.join([kick, hats, bass, arp, pad])
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
                    f"aevalsrc='{expr}':s=44100:d={seconds + 0.5:.2f}", '-af', 'highpass=f=30,lowpass=f=9000,volume=0.8', '-ac', '2',
                    '-c:a', 'libmp3lame', '-b:a', '160k', str(path)], check=True)
    return path


def _loudness(audio, chain, seconds):
    """First loudnorm pass: measure the stretch that will be used, so the second pass can set one fixed
    gain (the track keeps its punch) instead of riding the volume. '' when the measurement fails."""
    import json, subprocess
    try:
        err = subprocess.run(['ffmpeg', '-hide_banner', '-nostats', '-stream_loop', '-1', '-i', str(audio), '-t', f'{seconds:.2f}', '-af',
                              chain + 'loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json', '-f', 'null', '-'], capture_output=True, text=True, timeout=120).stderr
        m = json.loads(err[err.rindex('{'):err.rindex('}') + 1])
        vals = {k: float(m[k]) for k in ('input_i', 'input_tp', 'input_lra', 'input_thresh', 'target_offset')}
        if not all(math.isfinite(v) for v in vals.values()): return ''
        return (':measured_I={input_i}:measured_TP={input_tp}:measured_LRA={input_lra}:measured_thresh={input_thresh}'
                ':offset={target_offset}:linear=true').format(**vals)
    except Exception: return ''


VOICE_LUFS = -15.0   # the narration's own level before the final pass: speech carries the mix
BED_DB = -8.0        # the music sits this far under its solo level for the whole of a narrated reel...
DUCK = 'threshold=0.05:ratio=3:attack=12:release=380:makeup=1'  # ...and a compressor keyed by the voice pushes it down further under every word; it swells back in the pauses and on the end card


def _measure(args, graph, label, seconds, target=-14.0):
    """loudnorm's first pass over the output `label` of a filter graph: the measured values as second-pass
    options ('' when the measurement fails, which leaves a single dynamic pass)."""
    import json, subprocess
    try:
        err = subprocess.run(['ffmpeg', '-hide_banner', '-nostats', *args, '-filter_complex', f'{graph};[{label}]loudnorm=I={target}:TP=-1.5:LRA=11:print_format=json[m]',
                              '-map', '[m]', '-t', f'{seconds:.2f}', '-f', 'null', '-'], capture_output=True, text=True, timeout=120).stderr
        m = json.loads(err[err.rindex('{'):err.rindex('}') + 1])
        vals = {k: float(m[k]) for k in ('input_i', 'input_tp', 'input_lra', 'input_thresh', 'target_offset')}
        if not all(math.isfinite(v) for v in vals.values()): return ''
        return (':measured_I={input_i}:measured_TP={input_tp}:measured_LRA={input_lra}:measured_thresh={input_thresh}'
                ':offset={target_offset}:linear=true').format(**vals)
    except Exception: return ''


LOOP_FADE = 0.35     # a narrated reel loops: its sound ends on a short fade, not a long goodbye


def mix_voice(video, audio, voice, seconds, out, start=0.0, tempo=1.0, sfx=None):
    """The narrated reel's sound: the voice from the first sample (the caption times count from there), the
    track under it from its chosen beat, held BED_DB down and ducked further by the voice itself (sidechain
    compression), the sound effects (`sfx`, sfx.build's file, already at their own low level and never ducked)
    on top of the bed, then the SUM brought to -14 LUFS in two passes, so the reel is as loud as any other
    and the voice stays clearly on top. Voice and music are levelled on their own first."""
    import subprocess
    fade = min(LOOP_FADE, seconds / 8); fade_out = max(0.0, seconds - fade)
    sfx = sfx if sfx and Path(sfx).exists() else None
    args = ['-i', str(voice), '-stream_loop', '-1', '-i', str(audio)] + (['-i', str(sfx)] if sfx else [])
    def graph_for(first):  # `first`: the index of the voice among the inputs (the video comes before it in the final command)
        v, m, x = (f'[{first + i}:a]' for i in range(3))
        v0 = f'{v}aformat=sample_fmts=fltp:channel_layouts=mono,aresample=44100,highpass=f=70,apad=whole_dur={seconds:.3f},atrim=end={seconds:.3f}'
        m0 = f'{m}atrim=start={start:.3f},asetpts=PTS-STARTPTS,' + (f'atempo={tempo:.5f},' if abs(tempo - 1) > 1e-4 else '') + f'atrim=end={seconds:.3f},aformat=channel_layouts=stereo,aresample=44100'
        fx = f';{x}aformat=sample_fmts=fltp:channel_layouts=stereo,aresample=44100,apad=whole_dur={seconds:.3f},atrim=end={seconds:.3f}[fx]' if sfx else ''
        return v0, m0, fx
    v0, m0, fx = graph_for(0)
    lv = _measure(args, v0 + '[v]', 'v', seconds, VOICE_LUFS); lm = _measure(args, m0 + '[b]', 'b', seconds)
    def full(first):
        v0, m0, fx = graph_for(first)
        return (f'{v0},loudnorm=I={VOICE_LUFS}:TP=-1.5:LRA=11{lv},aresample=44100,asplit[vk][vm];'
                f'{m0},loudnorm=I=-14:TP=-1.5:LRA=11{lm},aresample=44100,volume={BED_DB}dB[bed];'
                f'[bed][vk]sidechaincompress={DUCK}[duck];'
                f'[vm]aformat=channel_layouts=stereo[vs]{fx};[duck][vs]' + ('[fx]' if sfx else '') + f'amix=inputs={3 if sfx else 2}:normalize=0:duration=first[sum]')
    final = _measure(args, full(0), 'sum', seconds)
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', str(video), *args, '-filter_complex',
                    full(1) + f';[sum]loudnorm=I=-14:TP=-1.5:LRA=11{final},aresample=44100,afade=t=out:st={fade_out:.2f}:d={fade:.2f}[a]',
                    '-map', '0:v', '-map', '[a]', '-t', f'{seconds:.3f}', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '192k', '-ar', '44100', '-ac', '2',
                    '-movflags', '+faststart', str(out)], check=True)
    return out


def mix(video, audio, seconds, out, start=0.0, tempo=1.0, voice=None, sfx=None):
    """Lay the track under the reel from exactly `start` seconds (sample-accurate, the same clock analyse()
    used, so the reel's first frame sits on the chosen beat): looped/trimmed to length, optionally nudged
    in tempo to match a reel that is already cut, loudness-normalised in two passes to Instagram's -14 LUFS,
    a 30 ms fade in (no click, the first beat keeps its attack) and a short fade out, AAC 44.1 kHz stereo.
    With `voice` (a narration file) the track is ducked under it instead, and `sfx` (the effects file) is
    laid on top: see mix_voice."""
    import subprocess
    if voice: return mix_voice(video, audio, voice, seconds, out, start, tempo, sfx)
    fade = min(1.0, seconds / 8); fade_out = max(0.0, seconds - fade)
    chain = f'atrim=start={start:.3f},asetpts=PTS-STARTPTS,' + (f'atempo={tempo:.5f},' if abs(tempo - 1) > 1e-4 else '')
    measured = _loudness(audio, chain, seconds)
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', str(video), '-stream_loop', '-1', '-i', str(audio),
                    '-filter_complex', f'[1:a]{chain}loudnorm=I=-14:TP=-1.5:LRA=11{measured},aresample=44100,afade=t=in:st=0:d=0.03,afade=t=out:st={fade_out:.2f}:d={fade:.2f}[a]',
                    '-map', '0:v', '-map', '[a]', '-t', f'{seconds:.3f}', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '160k',
                    '-ar', '44100', '-ac', '2',  # Instagram: max 48 kHz, stereo
                    '-movflags', '+faststart', str(out)], check=True)
    return out
