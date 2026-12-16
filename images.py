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
LICENSES = {'cc0': 'CC0', 'pdm': 'Public domain', 'by': 'CC BY', 'unsplash': 'Unsplash License', 'pixabay': 'Pixabay Content License'}
OPEN_CC = ('cc0', 'pdm', 'by')  # the Creative Commons licences Openverse is asked for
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
    if r.get('source') == 'unsplash': return f"{credits.text(r.get('creator'), 60) or 'Photographer'} on Unsplash"
    if r.get('source') == 'pixabay': return f"{credits.text(r.get('creator'), 60) or 'Creator'} on Pixabay"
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
    r = requests.get(SEARCH, params={'q': query, 'license': ','.join(OPEN_CC), 'mature': 'false', 'page_size': page_size,
                                     'aspect_ratio': 'tall,square,wide', 'size': 'large,medium'}, headers=UA, timeout=15)
    r.raise_for_status()
    return r.json().get('results', [])


def sharp_enough(width, height):
    return width >= 1000 and height >= 900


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
    if not sharp_enough(*im.size): raise ValueError('image too small for a sharp 1080x1350 cover')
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


NASA_SEARCH = 'https://images-api.nasa.gov/search'
NASA_ONLY = re.compile(r'^(NASA|JPL|Caltech|GSFC|JSC|KSC|MSFC|ARC|Ames|Goddard|Johnson|Kennedy|Marshall|Langley|Glenn|Armstrong|/|,|-|\s)+$', re.I)


def nasa_search(query, page_size=15):
    """NASA Image and Video Library (no key). Only items credited to NASA alone (public domain) are
    kept; co-credited images (ESA, JAXA, universities with their own terms...) are skipped."""
    r = requests.get(NASA_SEARCH, params={'q': query, 'media_type': 'image', 'page_size': page_size}, headers=UA, timeout=15)
    r.raise_for_status()
    out = []
    for it in r.json().get('collection', {}).get('items', []):
        m = (it.get('data') or [{}])[0]
        credit_by = (m.get('photographer') or m.get('secondary_creator') or m.get('center') or 'NASA').strip()
        nasa_id = m.get('nasa_id') or ''
        if not re.fullmatch(r'[\w.-]+', nasa_id) or not NASA_ONLY.match(credit_by.replace('NASA', 'NASA ')): continue
        out.append({'url': f'https://images-assets.nasa.gov/image/{nasa_id}/{nasa_id}~large.jpg',
                    'alt_urls': [f'https://images-assets.nasa.gov/image/{nasa_id}/{nasa_id}~orig.jpg', f'https://images-assets.nasa.gov/image/{nasa_id}/{nasa_id}~medium.jpg'],
                    'thumbnail': f'https://images-assets.nasa.gov/image/{nasa_id}/{nasa_id}~thumb.jpg',
                    'title': m.get('title') or '', 'creator': credit_by, 'license': 'pdm', 'license_version': '',
                    'license_url': '', 'foreign_landing_url': f'https://images.nasa.gov/details/{nasa_id}', 'source': 'nasa',
                    'tags': [{'name': k} for k in (m.get('keywords') or [])[:12] if isinstance(k, str)]})
    return out


UNSPLASH_SEARCH = 'https://api.unsplash.com/search/photos'
PIXABAY_SEARCH = 'https://pixabay.com/api/'


def unsplash_search(query, page_size=15):
    """Unsplash (free key UNSPLASH_ACCESS_KEY; Unsplash License: free use and edits, photographer
    credited). Empty without a key."""
    key = _env('UNSPLASH_ACCESS_KEY')
    if not key: return []
    r = requests.get(UNSPLASH_SEARCH, params={'query': query, 'per_page': page_size, 'content_filter': 'high'},
                     headers={**UA, 'Authorization': 'Client-ID ' + key, 'Accept-Version': 'v1'}, timeout=15)
    r.raise_for_status()
    out = []
    for it in r.json().get('results', []):
        raw, page = (it.get('urls') or {}).get('raw') or '', (it.get('links') or {}).get('html') or ''
        if not raw.startswith('https://images.unsplash.com/'): continue
        out.append({'url': raw + ('&' if '?' in raw else '?') + 'w=2160&q=85&fm=jpg&fit=max',
                    'alt_urls': [(it.get('urls') or {}).get('full') or ''], 'thumbnail': (it.get('urls') or {}).get('small') or '',
                    'title': it.get('alt_description') or it.get('description') or '', 'creator': (it.get('user') or {}).get('name') or '',
                    'license': 'unsplash', 'license_version': '', 'license_url': '', 'foreign_landing_url': page, 'source': 'unsplash',
                    'width': it.get('width'), 'height': it.get('height'),
                    'track': (it.get('links') or {}).get('download_location') or '',  # Unsplash asks to report each download
                    'tags': [{'name': t.get('title', '')} for t in (it.get('tags') or []) if isinstance(t, dict)][:12]})
    return out


def pixabay_search(query, page_size=20):
    """Pixabay (free key PIXABAY_API_KEY; Pixabay Content License: free use and edits, no credit
    required, credited anyway). Images are downloaded, never hotlinked. Empty without a key."""
    key = _env('PIXABAY_API_KEY')
    if not key: return []
    r = requests.get(PIXABAY_SEARCH, params={'key': key, 'q': query[:100], 'image_type': 'photo', 'safesearch': 'true',
                                             'per_page': page_size, 'min_width': 1080, 'min_height': 1080,
                                             'order': 'popular'}, headers=UA, timeout=15)
    r.raise_for_status()
    out = []
    for it in r.json().get('hits', []):
        url = it.get('largeImageURL') or ''
        if not url.startswith('https://pixabay.com/'): continue
        # largeImageURL caps the long edge, including on tall portraits.
        w, h = it.get('imageWidth') or 0, it.get('imageHeight') or 0
        scale = 1280 / max(1280, w, h)
        w, h = round(w * scale), round(h * scale)
        if not sharp_enough(w, h): continue
        out.append({'url': url, 'thumbnail': it.get('webformatURL') or '', 'title': (it.get('tags') or '').replace(',', ' '),
                    'creator': it.get('user') or '', 'license': 'pixabay', 'license_version': '', 'license_url': '',
                    'foreign_landing_url': it.get('pageURL') or '', 'source': 'pixabay',
                    'width': w, 'height': h,
                    'tags': [{'name': t.strip()} for t in (it.get('tags') or '').split(',') if t.strip()][:12]})
    return out


def track_download(r):
    """Unsplash's API terms: report each photo that is actually used. Best effort."""
    if r.get('source') != 'unsplash' or not str(r.get('track', '')).startswith('https://api.unsplash.com/'): return
    try: requests.get(r['track'], headers={**UA, 'Authorization': 'Client-ID ' + _env('UNSPLASH_ACCESS_KEY')}, timeout=10)
    except requests.RequestException: pass


NASA_TOPICS = {'Space', 'Physics', 'Earth & Climate'}


def candidates(queries, topic, keep=8, category='', sources=None):
    """Search each query (NASA's public-domain library first for space/physics/Earth stories, then
    Openverse), drop unsafe/unusable results, and rank the rest by how well their title and tags match
    the story. Real NASA imagery gets a bonus: it is the actual subject, in high quality."""
    want = words(topic + ' ' + ' '.join(queries))
    seen, out = set(), []
    for q in [q for q in queries if q][:3]:
        results = []
        use = lambda src: not sources or src in sources
        if category in NASA_TOPICS and use('nasa'):
            try: results += nasa_search(q[:80])
            except Exception as e: LOG.warning('NASA image search unavailable for %r (%s)', q, type(e).__name__)
        # Studio-grade photography first (when keys are set), then the open-licence library.
        for name, fn in (('Unsplash', unsplash_search), ('Pixabay', pixabay_search)):
            if not use(name.lower()): continue
            try: results += fn(q[:80])
            except Exception as e: LOG.warning('%s image search unavailable for %r (%s)', name, q, type(e).__name__)
        try:
            if use('openverse'): results += search(q[:80], page_size=20)
        except Exception as e:
            LOG.warning('Image search unavailable for %r (%s)', q, type(e).__name__)
            if not results: continue
        for r in results:
            url = r.get('url') or ''
            # Filter by search provider above. Openverse preserves the upstream source (e.g. Flickr).
            if url in seen or urlparse(url).scheme != 'https' or r.get('license') not in LICENSES or AVOID.search(describe(r)): continue
            seen.add(url)
            w, h = r.get('width') or 0, r.get('height') or 0
            if w and h and not sharp_enough(w, h): continue
            overlap = len(want & words(describe(r)))
            shape = 1 if w and h and 0.6 <= h / w <= 1.4 else 0
            pro = {'nasa': 2, 'unsplash': 2, 'pixabay': 1}.get(r.get('source'), 0)  # curated, high-resolution photography
            out.append(dict(r, _query=q, _overlap=overlap, _score=3 * overlap + shape + pro))
    out.sort(key=lambda r: -r['_score'])
    return out[:keep]


def download_any(urls):
    """First size that downloads within limits (NASA offers large, original and medium)."""
    last = None
    for u in urls:
        try: return download(u)
        except Exception as e: last = e
    raise last or ValueError('no image URL')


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


def choose(queries, topic, judge=None, category='', sources=None):
    """Return (PIL image, metadata) or None. `judge(candidates)` (the AI) returns the index of the best
    candidate or -1 when none fits; without a verdict only clear keyword matches are used. Any
    failure returns control to the caller for the next cover option."""
    if isinstance(queries, str): queries = [queries]
    queries = [plain(q)[:60] for q in queries if isinstance(q, str) and q.strip()]
    if not queries: return None
    cands = candidates(queries, topic, category=category, sources=sources)
    if not cands:
        LOG.info('No openly licensed image candidates for %s', queries); return None
    how, order = 'keywords', [c for c in cands if c['_overlap'] >= 2]
    if judge:
        try:
            pick = judge(cands[:6])
            if pick == -1:
                LOG.info('AI found no fitting photo among %s candidates', len(cands[:6])); return None
            if isinstance(pick, int) and 0 <= pick < len(cands[:6]): how, order = 'ai', [cands[pick]]
        except Exception as e: LOG.warning('Photo judging unavailable (%s); using keyword ranking', type(e).__name__)
    for r in order[:3]:
        try: im = download_any([r['url']] + list(r.get('alt_urls') or []))
        except Exception as e:
            LOG.info('Skipped image %s (%s)', urlparse(r.get('url', '')).hostname, e); continue
        m = meta(r, how); track_download(r)
        LOG.info('Cover image (%s, query %r): %s', how, m['query'], m['credit'])
        return im, m
    LOG.info('No usable matching photo'); return None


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


CF_MODEL = 'flux-1-schnell'


def cf_configured():
    return bool(_env('CF_ACCOUNT_ID') and _env('CF_API_TOKEN'))


def generate_cf(prompt, timeout=90):
    """An original illustration of the story from FLUX on Cloudflare Workers AI (free plan: 10,000
    Neurons/day, about 100 per image; over the limit requests fail, they are never billed).
    Returns a PIL image or raises."""
    import base64
    acct, token = _env('CF_ACCOUNT_ID'), _env('CF_API_TOKEN')
    if not re.fullmatch(r'[0-9a-f]{32}', acct): raise RuntimeError('CF_ACCOUNT_ID is not a Cloudflare account id')
    model = _env('CF_IMAGE_MODEL', '@cf/black-forest-labs/' + CF_MODEL)
    if not re.fullmatch(r'@cf/[\w.-]+/[\w.-]+', model): raise RuntimeError('CF_IMAGE_MODEL is not a Workers AI model name')
    try:
        r = requests.post(f'https://api.cloudflare.com/client/v4/accounts/{acct}/ai/run/{model}',
                          headers={'Authorization': 'Bearer ' + token}, json={'prompt': f'{prompt}. {GEN_RULES}'[:2000], 'steps': 8},
                          timeout=timeout)
    except requests.RequestException as e:
        raise RuntimeError(f'Cloudflare image request failed ({type(e).__name__})') from None
    if not r.ok: raise RuntimeError(f'Cloudflare image HTTP {r.status_code}: {r.text[:160]}')
    try: data = base64.b64decode(r.json()['result']['image'])
    except (KeyError, TypeError, ValueError): raise RuntimeError('Cloudflare image: no image in reply') from None
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    im = Image.open(io.BytesIO(data)); im.verify()
    return Image.open(io.BytesIO(data)).convert('RGB')


def illustration(prompt):
    """(image, metadata) for an AI illustration, or None. Labelled as AI-generated wherever it is used."""
    if not prompt or not cf_configured(): return None
    try: im = generate_cf(prompt)
    except Exception as e:
        LOG.warning('AI illustration unavailable (%s)', e); return None
    LOG.info('Cover image: AI illustration (%s) for %r', CF_MODEL, prompt[:80])
    return im, {'ai': True, 'credit': 'AI-generated illustration', 'title': '', 'creator': '', 'license': '', 'license_version': '',
                'license_url': '', 'landing': '', 'source': 'cloudflare-workers-ai', 'query': prompt[:200], 'chosen_by': 'ai-illustration'}


def best_cover(queries, topic, judge=None, category='', prompt=''):
    """The cover image policy: a real NASA photo for space/physics/Earth stories when one fits; otherwise
    a studio-grade Unsplash/Pixabay photo the AI judge accepts (only when their keys are set); otherwise
    an original AI illustration of the story; otherwise the best openly licensed photo (Openverse).
    IMAGE_SOURCE = auto (default) | photos (never AI) | ai (illustration first)."""
    mode = _env('IMAGE_SOURCE', 'auto').lower()
    if mode == 'ai':
        return illustration(prompt) or choose(queries, topic, judge, category)
    if mode == 'photos':
        return choose(queries, topic, judge, category)
    if category in NASA_TOPICS:
        found = choose(queries, topic, judge, category, sources=('nasa',))
        if found: return found
    if _env('UNSPLASH_ACCESS_KEY') or _env('PIXABAY_API_KEY'):
        found = choose(queries, topic, judge, category, sources=('unsplash', 'pixabay'))
        if found: return found
    return illustration(prompt) or choose(queries, topic, judge, category, sources=('openverse',))


def find(query):
    """Single-query search without AI judging (kept for compatibility)."""
    return choose([query], query) if query and query.strip() else None
