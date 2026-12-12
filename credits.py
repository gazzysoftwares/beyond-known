"""Sanitising third-party attribution before it reaches a public caption or slide.

Creator names, titles and links come from Openverse (i.e. from whoever uploaded the work). Unchecked,
they could inject @mentions, #hashtags or spam links into our posts. Names keep only plain text;
links are kept only when they are https URLs on hosts we expect.
"""
from __future__ import annotations
import re

LICENSE_HOSTS = {'creativecommons.org'}
LANDING_HOSTS = {'freesound.org', 'commons.wikimedia.org', 'flickr.com', 'rawpixel.com', 'nasa.gov', 'images.nasa.gov',
                 'wikimedia.org', 'europeana.eu', 'si.edu', 'metmuseum.org', 'nypl.org', 'smithsonianmag.com', 'stocksnap.io', 'unsplash.com', 'pixabay.com', 'pexels.com'}
URL = re.compile(r'(https?://\S+|www\.\S+|\b\S+\.(com|org|net|io|ly|me|co)\b\S*)', re.I)


def text(value, limit=80):
    """Plain words only: no URLs, no @mentions, no #hashtags, no emoji/symbols."""
    v = URL.sub(' ', str(value or ''))
    v = re.sub(r"[^\w\s.,:;'\"()&/!?+\-–—]", ' ', v)  # drops @ and # (and emoji)
    v = re.sub(r'\s+', ' ', v).strip(' .,;:-')
    return v[:limit].strip()


STRICT_URL = re.compile(r'https://([A-Za-z0-9.-]+)(/[A-Za-z0-9._~%/:-]*)?')  # ':' allowed in the path (Wikimedia 'File:' pages)


def link(url, hosts):
    """A clean https link on an expected host (or a subdomain of one), else ''. The whole string must
    match a strict pattern (no spaces, @, #, ?, backslashes, ports or non-ASCII), and the result is
    rebuilt from host and path only, so nothing after the address can reach a caption."""
    m = STRICT_URL.fullmatch(str(url or '').strip())
    if not m or len(m.group(0)) > 300: return ''
    host, path = m.group(1).lower(), m.group(2) or ''
    if '..' in host or not any(host == h or host.endswith('.' + h) for h in hosts): return ''
    return f'https://{host}{path}'
