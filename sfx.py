"""Sound design for narrated reels: whooshes, impacts and a riser, made here from noise and sine waves.

Nothing is sampled or downloaded, so there is no licence, credit or copyright question, and the same cues
always give the same sound (the noise is seeded). Plain Python, no audio library. The effects are placed at
the reel's decision points only (design.sfx_cues: the first frame, the cuts that open a sentence, a stat
card, the pause before the last sentence, the end card); an effect on every cut would make none of them
count. music.mix_voice lays the file under the voice, well below it.
"""
from __future__ import annotations
import array, math, os, random, wave
from pathlib import Path

RATE = 44100
OFF = ('0', 'false', 'no', 'off', 'none')
# Peak level of each effect in the finished stem (1.0 = full scale). The voice is mixed at about -15 LUFS with
# peaks near 0.5: every effect stays under it, the low thump of an impact a little less so than a whoosh.
LEVEL = {'impact': 0.42, 'hit': 0.3, 'whoosh': 0.2, 'riser': 0.17}
# Seconds from the start of each sound to the moment it is "on" (the cut or the word): a whoosh peaks on the
# cut, a riser ends on it, an impact starts on it.
LEAD = {'impact': 0.0, 'hit': 0.0, 'whoosh': 0.17, 'riser': 0.9}


def enabled(): return (os.getenv('REEL_SFX') or 'on').strip().lower() not in OFF


def _noise(n, seed):
    r = random.Random(seed); return [r.uniform(-1.0, 1.0) for _ in range(n)]


def _band(src, freq, q=1.2):
    """A state-variable band-pass whose centre moves: freq(i) gives it for sample i."""
    low = band = 0.0; out = []
    for i, x in enumerate(src):
        f = 2 * math.sin(math.pi * min(0.24, freq(i) / RATE))
        low += f * band; high = x - low - band / q; band += f * high; out.append(band)
    return out


def _norm(x, peak):
    m = max((abs(v) for v in x), default=0.0) or 1.0
    return [v * peak / m for v in x]


def whoosh(seconds=0.34):
    """Air moving past: band-passed noise that sweeps up and back while it swells and dies; the peak is LEAD in."""
    n = int(seconds * RATE); top = LEAD['whoosh'] * RATE
    f = lambda i: 350 + 2900 * math.exp(-((i - top) / (0.36 * n)) ** 2)
    env = lambda i: math.exp(-((i - top) / (0.2 * n)) ** 2)
    return _norm([v * env(i) for i, v in enumerate(_band(_noise(n, 11), f, 1.4))], LEVEL['whoosh'])


def impact(seconds=0.55, kind='impact'):
    """A low thump with a short click on top: a sine falling from 95 to 40 Hz that dies away. 'hit' is the
    lighter, shorter one under a stat card."""
    light = kind == 'hit'; n = int((0.3 if light else seconds) * RATE); out = []; phase = 0.0
    click = _band(_noise(n, 5), lambda i: 1800, 0.8)
    for i in range(n):
        t = i / RATE; phase += 2 * math.pi * (40 + (70 if light else 55) * math.exp(-t / 0.045)) / RATE
        out.append(math.sin(phase) * math.exp(-t / (0.07 if light else 0.13)) * min(1.0, i / 40) + 0.5 * click[i] * math.exp(-t / 0.006))
    return _norm(out, LEVEL[kind])


def riser(seconds=LEAD['riser']):
    """Tension into a reveal: noise and a faint tone climbing for `seconds`, cut dead on the beat it leads to."""
    n = int(seconds * RATE); src = _band(_noise(n, 23), lambda i: 300 * (18 ** (i / n)), 2.2); out = []; phase = 0.0
    for i in range(n):
        u = i / n; phase += 2 * math.pi * (180 * (4 ** u)) / RATE
        out.append((src[i] + 0.25 * math.sin(phase)) * u * u * min(1.0, (n - i) / 300))
    return _norm(out, LEVEL['riser'])


MAKE = {'whoosh': whoosh, 'impact': impact, 'hit': lambda: impact(kind='hit'), 'riser': riser}


def place(cues, seconds):
    """Where each sound starts in the stem: [(first sample, kind)], dropping what would start before 0 or run
    past the end. A cue is (seconds, kind) and names the moment the sound is "on"."""
    out = []
    for t, kind in sorted(cues):
        if kind not in MAKE: continue
        start = round((t - LEAD[kind]) * RATE)
        if start < 0 or t > seconds: continue
        out.append((start, kind))
    return out


def build(cues, seconds, path):
    """Write the reel's effects stem: mono 16-bit WAV of `seconds`, silent but for the cues. Returns the path,
    or None when there is nothing to place."""
    spots = place(cues, seconds)
    if not spots: return None
    total = int(seconds * RATE); mix = array.array('f', bytes(4 * total)); made = {}
    for start, kind in spots:
        snd = made.get(kind) or made.setdefault(kind, MAKE[kind]())
        for i, v in enumerate(snd[:max(0, total - start)]): mix[start + i] += v
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(RATE)
        w.writeframes(array.array('h', [int(max(-1.0, min(1.0, v)) * 32767) for v in mix]).tobytes())
    return Path(path)
