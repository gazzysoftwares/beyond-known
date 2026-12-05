"""Free background music for reels (Openverse audio search, no key, no cost).

Only CC0, public-domain and CC BY tracks are used (credited in the caption), and only from hosts
that allow direct downloads to identified clients: Freesound (HQ MP3 previews) and Wikimedia
Commons. Jamendo refuses automated downloads, so it is not used. Instrumental tracks are preferred
so the music never competes with reading the slides. Any failure means a silent reel, as before.
"""
from __future__ import annotations
import logging, os, re, tempfile, time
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
MOODS = {  # niche -> default searches when the AI gives no mood
    'Space': ['epic cinematic music', 'space cinematic'], 'Cybersecurity': ['dark electronic music', 'suspense synth'],
    'AI': ['futuristic electronic music', 'driving electronic'], 'Technology': ['upbeat electronic', 'electronic beat'],
    'Physics': ['mysterious electronic', 'cinematic'], 'Math': ['curious electronic', 'mystery'],
    'Biology': ['adventurous percussion', 'uplifting cinematic'], 'Earth & Climate': ['dramatic cinematic', 'intense orchestral'],
    'Health & Mind': ['calm piano', 'relaxing ambient music'],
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
            score = 3 * len(want & text) + 2 * bool({'music', 'ambient', 'instrumental', 'soundtrack', 'piano', 'cinematic'} & text) + (dur >= seconds) + 0.5 * (r.get('license') in ('cc0', 'pdm'))  # no attribution needed
            out.append(dict(r, _query=q, _score=score))
    out.sort(key=lambda r: -r['_score'])
    return out


def download(url, folder):
    if urlparse(url).scheme != 'https' or urlparse(url).hostname not in HOSTS: raise ValueError('music host not allowed')
    for attempt in range(2):
        r = requests.get(url, headers=UA, timeout=30, stream=True)
        if r.status_code not in (429, 503) or attempt: break
        r.close(); time.sleep(4)
    with r:
        r.raise_for_status()
        if not r.headers.get('content-type', '').lower().startswith(('audio/', 'application/ogg', 'video/ogg')): raise ValueError('not an audio file')
        path = Path(folder) / ('music' + (Path(urlparse(url).path).suffix or '.mp3'))
        size = 0
        with path.open('wb') as f:
            for chunk in r.iter_content(65536):
                size += len(chunk)
                if size > MAX_BYTES: raise ValueError('music file too large')
                f.write(chunk)
    return path


LIBRARY_FILE = Path(__file__).with_name('music_library.json')
CATEGORY_TAGS = {  # reels are short and fast: each niche leans to music with drive
    'Space': ['space', 'epic', 'cinematic', 'grand', 'wonder'], 'Cybersecurity': ['dark', 'tense', 'cyber', 'driving', 'suspense'],
    'AI': ['ai', 'electronic', 'futuristic', 'driving', 'tech'], 'Technology': ['tech', 'electronic', 'upbeat', 'modern', 'driving'],
    'Physics': ['physics', 'mysterious', 'wonder', 'curious', 'cinematic'], 'Math': ['math', 'curious', 'thoughtful', 'mystery'],
    'Biology': ['biology', 'discovery', 'nature', 'adventurous', 'uplifting'], 'Earth & Climate': ['climate', 'dramatic', 'serious', 'intense'],
    'Health & Mind': ['mind', 'health', 'calm', 'reflective', 'hopeful'],
}
CALM_OK = {'Health & Mind'}  # the only niche where a slow track is the better fit


def library():
    import json
    try: return json.loads(LIBRARY_FILE.read_text(encoding='utf-8'))
    except Exception as e:
        LOG.warning('Music library unavailable (%s)', type(e).__name__); return []


def pick_from_library(moods, category, recent=()):
    """Best curated track for the story: mood words from the AI plus the niche's typical moods;
    tracks used recently are skipped so the channel doesn't repeat itself."""
    want = words(' '.join(moods or [])) | set(CATEGORY_TAGS.get(category, ['calm', 'ambient']))
    scored = []
    for t in library():
        if t.get('id') in recent or t.get('license') not in LICENSES: continue
        tags = set(t.get('moods') or [])
        fit = 3 * len(want & tags) + len(set(CATEGORY_TAGS.get(category, [])) & tags)
        energy = t.get('energy', 2)
        bonus = 0 if category in CALM_OK else 2 * (energy - 2)  # a 12-second reel needs momentum
        scored.append((fit + bonus if fit else 0, energy, t))
    scored.sort(key=lambda x: (-x[0], -x[1]))
    return [t for score, _, t in scored if score > 0][:3]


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
    moods = [re.sub(r'[^\w\s-]', '', m)[:40] for m in (moods or []) if isinstance(m, str) and m.strip()][:2] + MOODS.get(category, ['ambient music'])
    pool = [c for c in candidates(moods, seconds) if c['_score'] >= 2][:3]
    if not pool:  # widen the search before giving up: any calm instrumental bed beats silence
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


BROAD = ['ambient music', 'calm instrumental music', 'cinematic ambient']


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


def synth(path, seconds):
    """An original, licence-free ambient pad (generated here, so no credit or copyright question): a soft
    A-major chord with slow tremolo, low-passed, used when no suitable track can be found."""
    import subprocess
    tones = '+'.join(f'0.18*sin(2*PI*{f}*t)' for f in (110, 164.81, 220, 277.18, 329.63))
    expr = f'({tones})*(0.75+0.25*sin(2*PI*0.08*t))'
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i',
                    f'aevalsrc={expr}|{expr}:s=44100:d={seconds:.2f}', '-af', 'lowpass=f=1800,volume=0.7',
                    '-c:a', 'libmp3lame', '-b:a', '128k', str(path)], check=True)
    return path


def mix(video, audio, seconds, out, start=0.0):
    """Lay the track under the reel from `start` seconds: looped/trimmed to length, loudness-normalised,
    near-instant fade in (the reel opens on the music, at Instagram's -14 LUFS) and a short fade out
    that fits a 10-16 s reel, AAC 44.1 kHz stereo."""
    import subprocess
    fade = min(1.2, seconds / 6); fade_out = max(0.0, seconds - fade)
    seek = ['-ss', f'{start:.1f}'] if start else []
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', str(video), *seek, '-stream_loop', '-1', '-i', str(audio),
                    '-filter_complex', f'[1:a]loudnorm=I=-14:TP=-1.5:LRA=11,afade=t=in:st=0:d=0.15,afade=t=out:st={fade_out:.2f}:d={fade:.2f}[a]',
                    '-map', '0:v', '-map', '[a]', '-t', f'{seconds:.2f}', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '128k',
                    '-ar', '44100', '-ac', '2',  # Instagram: max 48 kHz, stereo
                    '-movflags', '+faststart', str(out)], check=True)
    return out
