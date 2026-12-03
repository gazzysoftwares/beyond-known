"""Sanitising third-party attribution before it reaches a public caption or slide.

Creator names, titles and links come from Openverse (i.e. from whoever uploaded the work). Unchecked,
they could inject @mentions, #hashtags or spam links into our posts. Names keep only plain text;
links are kept only when they are https URLs on hosts we expect.
"""
from __future__ import annotations
import re
from urllib.parse import urlparse

LICENSE_HOSTS = {'creativecommons.org'}
LANDING_HOSTS = {'freesound.org', 'commons.wikimedia.org', 'flickr.com', 'rawpixel.com', 'nasa.gov', 'images.nasa.gov',
                 'wikimedia.org', 'europeana.eu', 'si.edu', 'metmuseum.org', 'nypl.org', 'smithsonianmag.com', 'stocksnap.io'}
URL = re.compile(r'(https?://\S+|www\.\S+|\b\S+\.(com|org|net|io|ly|me|co)\b\S*)', re.I)


def text(value, limit=80):
    """Plain words only: no URLs, no @mentions, no #hashtags, no emoji/symbols."""
    v = URL.sub(' ', str(value or ''))
    v = re.sub(r"[^\w\s.,:;'\"()&/!?+\-–—]", ' ', v)  # drops @ and # (and emoji)
    v = re.sub(r'\s+', ' ', v).strip(' .,;:-')
    return v[:limit].strip()


def link(url, hosts):
    """The URL if it is https on an expected host (or a subdomain of one), else ''."""
    try: u = urlparse(str(url or ''))
    except ValueError: return ''
    host = (u.hostname or '').lower()
    ok = u.scheme == 'https' and any(host == h or host.endswith('.' + h) for h in hosts)
    return u.geturl() if ok and len(u.geturl()) <= 300 else ''
