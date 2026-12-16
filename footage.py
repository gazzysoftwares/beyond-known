"""Free stock footage for the reel's moving background.

Pixabay Videos (PIXABAY_API_KEY, the key the photo search already uses; Pixabay Content License: free
use and edits, no credit required, credited anyway) and, only when PEXELS_API_KEY is set, Pexels (Pexels
License, same terms; its API asks for a credit). Clips are searched with the draft's image searches,
filtered (portrait or croppable to 9:16, at least 1080 px on the short side when there is one, 3 s or
longer with short clips preferred, no people, faces, logos, brands or watermarks by their tags), judged
by the AI on a thumbnail when one is configured, then downloaded (never hotlinked) to a temporary folder
with a size cap, an https host allowlist and timeouts. They are used only inside the edited reel, never
passed on as files. Any failure means no clips: the reel falls back to the still photo.
"""
from __future__ import annotations
import logging, os, re, subprocess
from pathlib import Path
from urllib.parse import urlparse
import requests
import credits, images

LOG = logging.getLogger('beyond-known')
PIXABAY_VIDEOS = 'https://pixabay.com/api/videos/'
PEXELS_VIDEOS = 'https://api.pexels.com/v1/videos/search'
HOSTS = ('pixabay.com', 'pexels.com')  # these and their subdomains (cdn.pixabay.com, videos.pexels.com); redirects are checked too
LICENSES = {'pixabay': 'Pixabay Content License', 'pexels': 'Pexels License'}
MAX_BYTES = 45 * 1024 * 1024   # per clip
MAX_TOTAL = 110 * 1024 * 1024  # per reel
MIN_SECONDS, BEST_SECONDS, MAX_CLIP_SECONDS = 3, 15, 60
MIN_SIDE = 1080
MAX_CLIPS = 4
MAX_SHOTS = 6      # under a narration: one clip per spoken sentence at most
UA = {'User-Agent': 'BeyondKnownEditorial/1.0 (+https://t.me/thebeyondknown; a few background clips per day)'}
# On top of the photo rules (people, faces, logos, brands): footage that carries someone's mark or words.
AVOID = re.compile(r'\b(watermark\w*|logo\w*|brand\w*|trademark\w*|text|title|titles|intro|outro|subscribe|countdown|caption\w*|subtitle\w*|lower third|advert\w*|commercial|'
                   r'news|interview|presenter|reporter|crowd|audience|family|child\w*|kid|kids|baby|men|women|couple|hands?|smil\w*|tiktok|youtube|instagram|facebook|netflix)\b', re.I)


def _env(name, default=''): return (os.getenv(name) or default).strip()
def enabled(reviewing=False):
    """REEL_VIDEO=auto (default): stock footage only when a human reviews each draft and a key is set.
    true/false force it (it still needs PIXABAY_API_KEY or PEXELS_API_KEY)."""
    v = _env('REEL_VIDEO', 'auto').lower()
    on = reviewing if v == 'auto' else v not in ('0', 'false', 'no', 'off')
    return on and bool(_env('PIXABAY_API_KEY') or _env('PEXELS_API_KEY'))


def allowed(url):
    u = urlparse(str(url or '')); h = (u.hostname or '').lower()
    return u.scheme == 'https' and not u.username and u.port in (None, 443) and any(h == x or h.endswith('.' + x) for x in HOSTS)


def _fit(files):
    """The rendition to download: the smallest that still fills a 1080 x 1920 frame after a 9:16 crop, else the
    largest there is; never one over the size cap. `files` are {'url', 'width', 'height', 'size'}."""
    ok = [f for f in files if allowed(f.get('url')) and (f.get('width') or 0) > 0 and (f.get('height') or 0) > 0 and (f.get('size') or 0) <= MAX_BYTES]
    cover = lambda f: min(f['width'] / 1080, f['height'] / 1920)  # 1 = fills the frame without upscaling
    sharp = sorted((f for f in ok if cover(f) >= 1), key=lambda f: f['width'] * f['height'])
    return sharp[0] if sharp else max(ok, key=cover, default=None)


def pixabay_videos(query, page_size=20):
    key = _env('PIXABAY_API_KEY')
    if not key: return []
    r = requests.get(PIXABAY_VIDEOS, params={'key': key, 'q': query[:100], 'video_type': 'film', 'safesearch': 'true', 'per_page': page_size, 'order': 'popular'}, headers=UA, timeout=15)
    r.raise_for_status()
    out = []
    for it in r.json().get('hits', []):
        files = [dict(f, name=n) for n, f in (it.get('videos') or {}).items() if isinstance(f, dict)]
        f = _fit(files)
        if not f: continue
        out.append({'url': f['url'], 'width': f['width'], 'height': f['height'], 'size': f.get('size') or 0, 'seconds': it.get('duration') or 0,
                    'thumbnail': f.get('thumbnail') or '', 'title': str(it.get('tags') or '').replace(',', ' '), 'creator': it.get('user') or '',
                    'foreign_landing_url': it.get('pageURL') or '', 'source': 'pixabay', 'license': 'pixabay',
                    'tags': [{'name': t.strip()} for t in str(it.get('tags') or '').split(',') if t.strip()][:12]})
    return out


def pexels_videos(query, page_size=20):
    key = _env('PEXELS_API_KEY')
    if not key: return []
    r = requests.get(PEXELS_VIDEOS, params={'query': query[:100], 'per_page': page_size, 'orientation': 'portrait'}, headers={**UA, 'Authorization': key}, timeout=15)
    r.raise_for_status()
    out = []
    for it in r.json().get('videos', []):
        f = _fit([{'url': x.get('link'), 'width': x.get('width'), 'height': x.get('height'), 'size': 0} for x in it.get('video_files') or [] if isinstance(x, dict) and x.get('file_type') == 'video/mp4'])
        if not f: continue
        page = it.get('url') or ''
        title = re.sub(r'[-_]+', ' ', page.rstrip('/').rsplit('/', 1)[-1]); title = re.sub(r'\s*\d+$', '', title)  # Pexels has no tags: the page slug describes the clip
        out.append({'url': f['url'], 'width': f['width'], 'height': f['height'], 'size': 0, 'seconds': it.get('duration') or 0, 'thumbnail': it.get('image') or '',
                    'title': title, 'creator': (it.get('user') or {}).get('name') or '', 'foreign_landing_url': page, 'source': 'pexels', 'license': 'pexels', 'tags': []})
    return out


def credit(r): return f"{credits.text(r.get('creator'), 60) or 'Creator'} on {'Pexels' if r.get('source') == 'pexels' else 'Pixabay'}"
def meta(r, how):
    return {'credit': credit(r), 'creator': credits.text(r.get('creator'), 60), 'title': credits.text(r.get('title'), 80), 'source': r.get('source') or '', 'license': r.get('license') or '',
            'landing': credits.link(r.get('foreign_landing_url'), credits.LANDING_HOSTS), 'query': r.get('_query', ''), 'chosen_by': how, 'seconds': r.get('seconds') or 0}


def candidates(queries, topic, keep=8, limit=4, each=None):
    """Search each query (the first `limit`), drop what a reel cannot use and rank the rest: story match
    first, then portrait shape, sharpness and a short clip (less to download, made to loop). With `each`,
    no search contributes more than that many clips, so one well-stocked search cannot crowd out the rest."""
    want = images.words(topic + ' ' + ' '.join(queries)); seen, out = set(), []
    for q in [q for q in queries if q][:limit]:
        results = []
        for name, fn in (('Pixabay', pixabay_videos), ('Pexels', pexels_videos)):
            try: results += fn(q[:80])
            except Exception as e: LOG.warning('%s video search unavailable for %r (%s)', name, q, type(e).__name__)
        if results and not any(allowed(r.get('url')) for r in results): LOG.info('Video search %r: %s results, none on an allowed download host', q, len(results))
        for r in results:
            url = r.get('url') or ''; text = images.describe(r); secs = r.get('seconds') or 0
            if url in seen or not allowed(url) or r.get('license') not in LICENSES or images.AVOID.search(text) or AVOID.search(text): continue
            if not MIN_SECONDS <= secs <= MAX_CLIP_SECONDS or min(r['width'] / 1080, r['height'] / 1920) < 0.5: continue  # under 540 px of usable width: too soft even behind text
            seen.add(url)
            overlap = len(want & images.words(text)); cover = min(r['width'] / 1080, r['height'] / 1920)
            score = 3 * overlap + 2 * (r['height'] > r['width']) + (2 if cover >= 1 else cover) + (secs <= BEST_SECONDS)
            out.append(dict(r, _query=q, _overlap=overlap, _score=score))
    out.sort(key=lambda r: -r['_score'])
    if each:
        seen = {}; out = [r for r in out if seen.setdefault(r['_query'], []).append(r) or len(seen[r['_query']]) <= each]
    return out[:keep]


def download(url, path, budget=MAX_BYTES):
    """One clip to `path`: https and an expected host before and after redirects, an MP4 by its header and its
    first bytes, never more than `budget` bytes."""
    if not allowed(url): raise ValueError('video host not allowed')
    with requests.get(url, headers=UA, timeout=(10, 30), stream=True) as r:
        r.raise_for_status()
        if not allowed(r.url) or any(not allowed(h.url) for h in r.history): raise ValueError('video redirected to another host')
        if not r.headers.get('content-type', '').lower().startswith(('video/mp4', 'application/octet-stream', 'binary/octet-stream')): raise ValueError('not an MP4 file')
        if int(r.headers.get('content-length') or 0) > budget: raise ValueError('video too large')
        size = 0
        with open(path, 'wb') as f:
            for chunk in r.iter_content(1 << 18):
                if not size and b'ftyp' not in chunk[:16]: raise ValueError('not an MP4 file')
                size += len(chunk)
                if size > budget: raise ValueError('video too large')
                f.write(chunk)
    return size


def probe(path):
    """(seconds, width, height) of a video file as FFmpeg sees it; raises when it has no usable picture."""
    out = subprocess.run(['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=width,height:format=duration', '-of', 'csv=p=0:s=,', str(path)],
                         capture_output=True, text=True, timeout=30).stdout.split()
    w, h = (int(x) for x in out[0].strip(',').split(',')[:2]); secs = float(out[1])
    if secs < 1 or w < 320 or h < 320: raise ValueError('unusable video')
    return secs, w, h


def by_shot(order, shots):
    """Put the clips in the order the narration needs them. `shots` is one search per spoken sentence; the best
    remaining clip that search found becomes that sentence's clip ('_shot': the numbers of the sentences that
    share the search). Sentences whose search found nothing get no clip of their own; the clips left over
    follow, in their old order, as spares."""
    asked = {}
    for i, q in enumerate(shots or []):
        if isinstance(q, str) and images.plain(q): asked.setdefault(images.plain(q)[:60], []).append(i)
    picked = []
    for q, sentences in asked.items():
        r = next((r for r in order if r.get('_query') == q and all(r['url'] != x['url'] for x in picked)), None)
        if r: picked.append(dict(r, _shot=sentences))
    return picked + [r for r in order if all(r['url'] != x['url'] for x in picked)]


def opening_order(order, hook, shots):
    """Choose the closest hook match among accepted clips, retaining later sentence cues."""
    terms = images.words(hook)
    if not terms or not order: return order
    def score(r):
        return len(terms & images.words(images.describe(r)))
    first = max(order, key=score)
    if not score(first): return order
    ranked = [first] + [r for r in order if r is not first]
    if not shots: return ranked
    result = []
    for i, r in enumerate(ranked):
        cues = ([0] if i == 0 else []) + [s for s in r.get('_shot', []) if s != 0]
        result.append(dict(r, _shot=cues))
    return result


def choose(queries, topic, folder, judge=None, count=3, shots=None, hook=''):
    """Up to `count` (2-4; up to MAX_SHOTS with `shots`) local clips for the reel: [{'path', 'seconds', **credit
    metadata}], or [] (the reel then uses the still photo). `judge(candidates)` (the AI, on thumbnails)
    returns the indexes of the clips that fit, best first, or [] when none does; without a verdict only clear
    keyword matches are used. One usable clip is not enough for a cut sequence, so fewer than two means none.
    `shots` (one search per sentence of the narration) makes the choice per sentence: see by_shot(); such a
    clip carries 'shot', the sentences it belongs to, and design.shots() plays it while they are spoken."""
    if isinstance(queries, str): queries = [queries]
    queries = [images.plain(q)[:60] for q in queries if isinstance(q, str) and q.strip()]
    if not queries: return []
    wide = bool(shots); look = 12 if wide else 6  # per sentence: the two best clips of each search, so every sentence has a candidate in front of the judge
    cands = candidates(queries, topic, look, MAX_SHOTS + 1, each=2) if wide else candidates(queries, topic)
    if len(cands) < 2:
        LOG.info('Fewer than two usable stock clips for %s (after the people/logo/size/length filters); the reel uses the still photo', queries); return []
    how, order = 'keywords', [c for c in cands if c['_overlap'] >= 2]
    if judge:
        try:
            picks = judge(cands[:look])
            if picks is not None:
                how, order = 'ai', [cands[i] for i in dict.fromkeys(picks) if isinstance(i, int) and 0 <= i < len(cands[:look])]
                if len(order) < 2:
                    LOG.info('AI found fewer than two fitting clips among %s; the reel uses the still photo', len(cands[:look])); return []
        except Exception as e: LOG.warning('Clip judging unavailable (%s); using keyword ranking', type(e).__name__)
    if wide: order = by_shot(order, shots)
    order = opening_order(order, hook, shots)
    folder = Path(folder); out = []; total = 0; count = max(2, min(MAX_SHOTS if wide else MAX_CLIPS, count))
    for r in order[:count + 2]:
        if len(out) >= count: break
        path = folder / f'clip-{len(out) + 1}.mp4'
        try:
            total += download(r['url'], path, min(MAX_BYTES, MAX_TOTAL - total)); secs, _, _ = probe(path)
        except Exception as e:
            LOG.info('Skipped clip from %s (%s)', urlparse(r.get('url', '')).hostname, str(e)[:120]); path.unlink(missing_ok=True); continue
        out.append(dict(meta(r, how), path=path, seconds=round(secs, 2), **({'shot': r['_shot']} if r.get('_shot') else {})))
    if len(out) < 2:
        for c in out: Path(c['path']).unlink(missing_ok=True)
        LOG.info('Fewer than two clips could be used; the reel uses the still photo'); return []
    LOG.info('Reel footage (%s): %s', how, '; '.join(f"{c['credit']} ({c['seconds']:.0f} s" + (f", sentence {'+'.join(str(i + 1) for i in c['shot'])}" if c.get('shot') else '') + ')' for c in out))
    return out
