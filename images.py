"""Free, openly licensed images for the cover slide (Openverse API, no key, no cost).

Only licences that allow modification and commercial use without share-alike are accepted:
public domain mark, CC0 and CC BY. ND (text overlay/cropping makes a derivative), NC and SA are
excluded. Every failure returns None so the slide falls back to the built-in abstract artwork.
Openverse anonymous limits (measured from its response headers): 100 requests/minute, 1,000/day.
"""
from __future__ import annotations
import io, logging, os, re, time
from urllib.parse import urlparse
import requests
import credits
from PIL import Image

LOG = logging.getLogger('beyond-known')
SEARCH = 'https://api.openverse.org/v1/images/'
LICENSES = {'cc0': 'CC0', 'pdm': 'Public domain', 'by': 'CC BY'}
MAX_BYTES = 12 * 1024 * 1024
MAX_PIXELS = 40_000_000
# Wikimedia and others throttle anonymous bots: identify the client and a public contact page.
UA = {'User-Agent': 'BeyondKnownEditorial/1.0 (+https://t.me/thebeyondknown; one cover photo per day)'}
# Results whose title/tags suggest people, faces or brands are skipped: a wrong person or a company
# logo next to a breach story is a real risk (human review is the final check).
AVOID = re.compile(r'\b(portrait|selfie|face|man|woman|girl|boy|people|person|ceo|logo|brand|trademark|headshot)\b', re.I)


def _env(name, default=''): return (os.getenv(name) or default).strip()
def enabled(reviewing=False):
    """IMAGES=auto (default): photos only when a human reviews each draft. true/false force it."""
    v = _env('IMAGES', 'auto').lower()
    return reviewing if v == 'auto' else v not in ('0', 'false', 'no', 'off')


def credit(r):
    lic = LICENSES.get(r.get('license', ''), 'CC')
    ver = re.sub(r'[^0-9.]', '', str(r.get('license_version') or ''))[:5]
    ver = f" {ver}" if ver and r.get('license') == 'by' else ''
    creator = credits.text(r.get('creator'), 60)
    who = f" by {creator}" if creator else ''
    title = credits.text(r.get('title'), 80) or 'Image'
    return f'"{title}"{who}, {lic}{ver}'



def plain(text):
    """Drop emoji and other symbols the slide fonts can't draw."""
    return re.sub(r'\s+', ' ', re.sub(r"[^\w\s.,:;'\"()&/!?+\-–—@#]", '', text)).strip()


def search(query, page_size=12):
    r = requests.get(SEARCH, params={'q': query, 'license': ','.join(LICENSES), 'mature': 'false', 'page_size': page_size,
                                     'aspect_ratio': 'tall,square,wide', 'size': 'large,medium'}, headers=UA, timeout=15)
    r.raise_for_status()
    return r.json().get('results', [])


def download(url):
    if urlparse(url).scheme != 'https': raise ValueError('image URL is not https')
    for attempt in range(2):  # one polite retry when the host says "too many requests" / "busy"
        r = requests.get(url, headers=UA, timeout=20, stream=True)
        if r.status_code not in (429, 503) or attempt: break
        try: wait = min(10, float(r.headers.get('retry-after') or 4))
        except ValueError: wait = 4
        r.close(); time.sleep(wait)
    with r:
        r.raise_for_status()
        if not r.headers.get('content-type', '').lower().startswith(('image/jpeg', 'image/png', 'image/webp')): raise ValueError('not a JPEG/PNG/WebP image')
        data = bytearray()
        for chunk in r.iter_content(65536):
            data += chunk
            if len(data) > MAX_BYTES: raise ValueError('image too large')
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    im = Image.open(io.BytesIO(bytes(data)))
    im.verify()  # structural check on untrusted bytes
    im = Image.open(io.BytesIO(bytes(data)))
    if im.width < 800 or im.height < 600: raise ValueError('image too small')
    return im.convert('RGB')


STOP = set('the and for with from that this into over under about after image photo picture stock free view close'.split())
def words(text):
    return {w for w in re.findall(r'[a-z][a-z0-9]{2,}', (text or '').lower()) if w not in STOP}


def describe(r):
    return ' '.join([r.get('title') or ''] + [t.get('name', '') for t in (r.get('tags') or []) if isinstance(t, dict)])


def meta(r, how):
    return {'query': r.get('_query', ''), 'url': r['url'], 'landing': credits.link(r.get('foreign_landing_url'), credits.LANDING_HOSTS), 'title': credits.text(r.get('title'), 80),
            'creator': credits.text(r.get('creator'), 60), 'license': r.get('license'), 'license_version': r.get('license_version') or '',
            'license_url': credits.link(r.get('license_url'), credits.LICENSE_HOSTS), 'source': r.get('source') or '', 'credit': credit(r), 'chosen_by': how}


def candidates(queries, topic, keep=8):
    """Search each query, drop unsafe/unusable results, and rank the rest by how well their title and
    tags match the story (plus a small bonus for a shape that fills a 4:5 cover)."""
    want = words(topic + ' ' + ' '.join(queries))
    seen, out = set(), []
    for q in [q for q in queries if q][:3]:
        try: results = search(q[:80], page_size=20)
        except Exception as e:
            LOG.warning('Image search unavailable for %r (%s)', q, type(e).__name__); continue
        for r in results:
            url = r.get('url') or ''
            if url in seen or urlparse(url).scheme != 'https' or r.get('license') not in LICENSES or AVOID.search(describe(r)): continue
            seen.add(url)
            w, h = r.get('width') or 0, r.get('height') or 0
            if w and h and (w < 800 or h < 600): continue
            overlap = len(want & words(describe(r)))
            shape = 1 if w and h and 0.6 <= h / w <= 1.4 else 0
            out.append(dict(r, _query=q, _overlap=overlap, _score=3 * overlap + shape))
    out.sort(key=lambda r: -r['_score'])
    return out[:keep]


def thumbnail_b64(r, size=384):
    """Small JPEG of a candidate, base64, for the AI to look at (or None)."""
    import base64
    url = r.get('thumbnail') or r.get('url') or ''
    if urlparse(url).scheme != 'https': return None
    try:
        with requests.get(url, headers=UA, timeout=12, stream=True) as resp:
            resp.raise_for_status()
            data = bytearray()
            for chunk in resp.iter_content(65536):
                data += chunk
                if len(data) > 3 * 1024 * 1024: return None
        Image.MAX_IMAGE_PIXELS = MAX_PIXELS
        im = Image.open(io.BytesIO(bytes(data))).convert('RGB'); im.thumbnail((size, size))
        buf = io.BytesIO(); im.save(buf, 'JPEG', quality=80)
        return base64.b64encode(buf.getvalue()).decode()
    except Exception: return None


def choose(queries, topic, judge=None):
    """Return (PIL image, metadata) or None. `judge(candidates)` (the AI) returns the index of the best
    candidate or -1 when none fits; without a verdict only clear keyword matches are used. Any
    failure means no photo: the cover falls back to the built-in artwork."""
    if isinstance(queries, str): queries = [queries]
    queries = [plain(q)[:60] for q in queries if isinstance(q, str) and q.strip()]
    if not queries: return None
    cands = candidates(queries, topic)
    if not cands:
        LOG.info('No openly licensed image candidates for %s; using the built-in artwork', queries); return None
    how, order = 'keywords', [c for c in cands if c['_overlap'] >= 2]
    if judge:
        try:
            pick = judge(cands[:6])
            if pick == -1:
                LOG.info('AI found no fitting photo among %s candidates; using the built-in artwork', len(cands[:6])); return None
            if isinstance(pick, int) and 0 <= pick < len(cands[:6]): how, order = 'ai', [cands[pick]]
        except Exception as e: LOG.warning('Photo judging unavailable (%s); using keyword ranking', type(e).__name__)
    for r in order[:3]:
        try: im = download(r['url'])
        except Exception as e:
            LOG.info('Skipped image %s (%s)', urlparse(r.get('url', '')).hostname, e); continue
        m = meta(r, how)
        LOG.info('Cover image (%s, query %r): %s', how, m['query'], m['credit'])
        return im, m
    LOG.info('No photo matched the story well enough; using the built-in artwork'); return None


GEN_MODELS = ['gemini-3.1-flash-image', 'gemini-3.1-flash-lite-image', 'gemini-2.5-flash-image']
GEN_RULES = ('Editorial illustration for a science news post. No text, letters, numbers, logos, watermarks, brand names, '
             'flags or real identifiable people. Vivid, cinematic lighting, rich detail, strong single focal point, '
             'dark moody background that suits white headline text, portrait 4:5 composition.')


def generate(prompt, key, models=None, timeout=90):
    """An original AI illustration of the story (Gemini image model, free-tier API key). Returns
    (PIL image, model name) or raises. Never photorealistic depictions of real people or events."""
    import base64
    last = 'no image model available'
    for model in (models or GEN_MODELS):
        try:
            r = requests.post(f'https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent',
                              headers={'x-goog-api-key': key},
                              json={'contents': [{'parts': [{'text': f'{prompt}\n\n{GEN_RULES}'}]}],
                                    'generationConfig': {'responseModalities': ['IMAGE'], 'imageConfig': {'aspectRatio': '4:5'}}},
                              timeout=timeout)
        except requests.RequestException as e:
            last = f'{model}: {type(e).__name__}'; continue
        if not r.ok:
            last = f'{model}: HTTP {r.status_code} {r.text[:120]}'; continue
        try:
            parts = r.json()['candidates'][0]['content']['parts']
            data = next(p['inlineData']['data'] for p in parts if p.get('inlineData', {}).get('data'))
        except (KeyError, IndexError, StopIteration, ValueError):
            last = f'{model}: no image in reply'; continue
        Image.MAX_IMAGE_PIXELS = MAX_PIXELS
        raw = base64.b64decode(data)
        im = Image.open(io.BytesIO(raw)); im.verify()
        return Image.open(io.BytesIO(raw)).convert('RGB'), model
    raise RuntimeError(last)


def find(query):
    """Single-query search without AI judging (kept for compatibility)."""
    return choose([query], query) if query and query.strip() else None
