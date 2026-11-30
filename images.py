"""Free, openly licensed images for the cover slide (Openverse API, no key, no cost).

Only licences that allow modification and commercial use without share-alike are accepted:
public domain mark, CC0 and CC BY. ND (text overlay/cropping makes a derivative), NC and SA are
excluded. Every failure returns None so the slide falls back to the built-in abstract artwork.
Openverse anonymous limits (measured from its response headers): 100 requests/minute, 1,000/day.
"""
from __future__ import annotations
import io, logging, os, re
from urllib.parse import urlparse
import requests
from PIL import Image

LOG = logging.getLogger('beyond-known')
SEARCH = 'https://api.openverse.org/v1/images/'
LICENSES = {'cc0': 'CC0', 'pdm': 'Public domain', 'by': 'CC BY'}
MAX_BYTES = 12 * 1024 * 1024
MAX_PIXELS = 40_000_000
UA = {'User-Agent': 'BeyondKnownEditorial/1.0'}
# Results whose title/tags suggest people, faces or brands are skipped: a wrong person or a company
# logo next to a breach story is a real risk (human review is the final check).
AVOID = re.compile(r'\b(portrait|selfie|face|man|woman|girl|boy|people|person|ceo|logo|brand|trademark|headshot)\b', re.I)


def _env(name, default=''): return (os.getenv(name) or default).strip()
def enabled(reviewing=False):
    """IMAGES=auto (default): photos only when a human reviews each draft. true/false force it."""
    v = _env('IMAGES', 'auto').lower()
    return reviewing if v == 'auto' else v not in ('0', 'false', 'no', 'off')


def credit(r):
    lic = LICENSES.get(r.get('license', ''), r.get('license', '').upper())
    version = f" {r['license_version']}" if r.get('license_version') and r.get('license') == 'by' else ''
    who = f" by {r['creator']}" if r.get('creator') else ''
    title = plain(r.get('title') or '')[:80] or 'Image'
    return plain(f'"{title}"{who}, {lic}{version}')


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
    with requests.get(url, headers=UA, timeout=20, stream=True) as r:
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


def find(query):
    """Return (PIL image, metadata) or None."""
    if not query or not query.strip(): return None
    try: results = search(query.strip()[:80])
    except Exception as e:
        LOG.warning('Image search unavailable (%s)', type(e).__name__); return None
    for r in results:
        text = ' '.join([r.get('title') or ''] + [t.get('name', '') for t in (r.get('tags') or []) if isinstance(t, dict)])
        if r.get('license') not in LICENSES or AVOID.search(text) or not r.get('url'): continue
        try: im = download(r['url'])
        except Exception as e:
            LOG.info('Skipped image %s (%s)', urlparse(r.get('url', '')).hostname, e); continue
        meta = {'query': query, 'url': r['url'], 'landing': r.get('foreign_landing_url') or '', 'title': r.get('title') or '',
                'creator': r.get('creator') or '', 'license': r.get('license'), 'license_version': r.get('license_version') or '',
                'license_url': r.get('license_url') or '', 'source': r.get('source') or '', 'credit': credit(r)}
        LOG.info('Cover image: %s', meta['credit'])
        return im, meta
    LOG.info('No suitable openly licensed image for %r; using the built-in artwork', query)
    return None
