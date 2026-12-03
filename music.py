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
    'Space': ['space ambient music', 'cinematic ambient'], 'Cybersecurity': ['dark electronic music', 'suspense ambient'],
    'AI': ['electronic ambient music', 'futuristic music'], 'Technology': ['electronic ambient music', 'upbeat electronic'],
    'Physics': ['minimal piano', 'ambient music'], 'Math': ['minimal piano', 'ambient music'],
    'Biology': ['nature ambient music', 'calm piano'], 'Earth & Climate': ['nature ambient music', 'calm cinematic'],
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


def choose(moods, category, seconds, folder):
    """Return (local audio path, metadata) or None. Tries the best few matches."""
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


def mix(video, audio, seconds, out):
    """Lay the track under the reel: looped/trimmed to length, gentle fade in and out, AAC audio."""
    import subprocess
    fade_out = max(0.0, seconds - 2.5)
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', str(video), '-stream_loop', '-1', '-i', str(audio),
                    '-filter_complex', f'[1:a]loudnorm=I=-18:TP=-2:LRA=11,afade=t=in:st=0:d=1.5,afade=t=out:st={fade_out:.2f}:d=2.5[a]',  # every track at a consistent, comfortable loudness
                    '-map', '0:v', '-map', '[a]', '-t', f'{seconds:.2f}', '-c:v', 'copy', '-c:a', 'aac', '-b:a', '128k', '-ar', '44100', '-ac', '2',  # Instagram: max 48 kHz, stereo
                   
                    '-movflags', '+faststart', str(out)], check=True)
    return out
