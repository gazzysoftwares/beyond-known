"""Beyond Known visual system: carousel slides, a share/save end slide and the kinetic reel.

Written for how Instagram is actually consumed:
- The cover is a thumbnail first. One huge hook, key words on a lime marker, nothing else competing.
- Inner slides read in 3 seconds: a big step number, one highlighted heading, one short paragraph.
- The last carousel slide asks for the two actions that spread a post: send and save.
- Reels: the hook is readable on frame 1 (no title card, no fade from black). Text then lands beat
  by beat over a slowly moving image, with story-style progress segments so the viewer knows it is
  short. 10-16 seconds in total, so people finish it and it replays.
Every text element stays inside Instagram's safe zones (the interface covers the reel's top,
bottom and right edge). Fonts are bundled (fonts/, SIL Open Font License) so the cloud runner
renders exactly what was designed; system fonts are only a fallback.
"""
from __future__ import annotations
import functools, os, re, shutil, subprocess
from pathlib import Path
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent
FONTS = ROOT / 'fonts'
BG = (11, 13, 16); IVORY = (244, 245, 240); LIME = (212, 250, 69); MUTED = (168, 173, 180)
SOFT = (226, 228, 222); LINE = (58, 64, 72)
W = 1080; H_POST = 1350; H_REEL = 1920; M = 76  # canvas width/heights and side margin

FACES = {  # bundled font first, then common system fallbacks
    'black': ['Inter-Black.ttf', 'DejaVuSans-Bold.ttf', 'arialbd.ttf'],
    'heavy': ['Inter-ExtraBold.ttf', 'DejaVuSans-Bold.ttf', 'arialbd.ttf'],
    'semi': ['Inter-SemiBold.ttf', 'DejaVuSans-Bold.ttf', 'arialbd.ttf'],
    'body': ['Inter-Medium.ttf', 'DejaVuSans.ttf', 'arial.ttf'],
    'mono': ['JetBrainsMono-Bold.ttf', 'DejaVuSansMono-Bold.ttf', 'consolab.ttf', 'DejaVuSansMono.ttf', 'consola.ttf'],
}


def _env(name, default=''): return (os.getenv(name) or default).strip()
def handle(): return _env('INSTAGRAM_HANDLE', '@the.beyond.known')


WATERMARK_ALPHA = 90  # out of 255: the handle reads on a screenshot but never competes with the story


def watermark(im, xy, size, anchor):
    """Draw the handle faintly. Works on RGB slides by compositing a transparent layer."""
    if im.mode == 'RGBA':
        ImageDraw.Draw(im).text(xy, handle(), font=font(size, 'mono'), fill=(244, 245, 240, WATERMARK_ALPHA), anchor=anchor); return im
    layer = Image.new('RGBA', im.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).text(xy, handle(), font=font(size, 'mono'), fill=(244, 245, 240, WATERMARK_ALPHA), anchor=anchor)
    im.paste(layer, (0, 0), layer)
    return im


@functools.lru_cache(maxsize=256)
def font(size, face='body'):
    for name in FACES[face]:
        for path in (FONTS / name, Path(name)):
            try: return ImageFont.truetype(str(path), size)
            except OSError: continue
    raise RuntimeError('No usable font: the fonts/ folder is missing and no system fallback was found')


def plain(text): return re.sub(r'\*\*(.+?)\*\*', r'\1', str(text or '')).replace('**', '')


def tokens(text):
    """'An **AI** hacked it' -> [('An', False), ('AI', True), ('hacked', False), ('it', False)]."""
    out = []
    for part in re.split(r'(\*\*.+?\*\*)', str(text or '')):
        hl = part.startswith('**') and part.endswith('**') and len(part) > 4
        part = part.strip('*') if hl else part.replace('**', '')
        if not hl and out and part[:1] and not part[:1].isspace():  # "**size**." keeps its full stop on the same line
            glue = re.match(r'[^\s]+', part).group(0); out[-1] = (out[-1][0] + glue, out[-1][1]); part = part[len(glue):]
        for w in part.split():
            out.append((w, hl))
    return out


def _pad(f): return max(4, round(f.size * 0.10))


def _wlen(d, w, f, boxed): return d.textlength(w, font=f) + (2 * _pad(f) if boxed else 0)


def _lines(d, toks, f, width, box=False):
    space = d.textlength(' ', font=f); lines = [[]]; cur = 0.0
    for w, hl in toks:
        wl = _wlen(d, w, f, box and hl)
        if wl > width: raise ValueError('word too wide')
        if lines[-1] and cur + space + wl > width: lines.append([]); cur = 0.0
        cur += (space if lines[-1] else 0) + wl; lines[-1].append((w, hl))
    return [l for l in lines if l]


def rich(im, text, x, y, width, max_h, face, max_size, min_size, color=IVORY, hl=LIME, style='color',
         leading=1.1, align='left', shadow=False, draw=True, words=None):
    """Draw wrapped text whose **marked** words are highlighted, at the largest size that fits.
    style 'color' paints marked words lime; 'box' puts them on a lime marker in dark ink.
    `words` limits drawing to the first N words (the reel's word-by-word reveal; the layout
    still uses the whole text, so nothing jumps as words appear). Returns (bottom y, size)."""
    d = ImageDraw.Draw(im); toks = tokens(text)
    for size in range(max_size, min_size - 1, -2):
        f = font(size, face)
        try: lines = _lines(d, toks, f, width, style == 'box')
        except ValueError: continue
        lh = round(size * leading); total = lh * len(lines)
        if total > max_h: continue
        if draw: _paint(im, lines, f, x, y, width, lh, color, hl, style, align, shadow, words)
        return y + total, size
    raise ValueError('Text overflow: shorten editorial copy')


def _paint(im, lines, f, x, y, width, lh, color, hl, style, align, shadow, words):
    d = ImageDraw.Draw(im); space = d.textlength(' ', font=f)
    asc, desc = f.getmetrics(); pad = _pad(f); box = style == 'box'
    placed = []; n = 0
    for i, line in enumerate(lines):
        lw = sum(_wlen(d, w, f, box and m) for w, m in line) + space * (len(line) - 1)
        cx = x + (width - lw) / 2 if align == 'center' else x
        ty = y + i * lh
        for w, mark in line:
            if words is not None and n >= words: break
            boxed = box and mark
            placed.append((cx + (pad if boxed else 0), ty, w, mark)); cx += _wlen(d, w, f, boxed) + space; n += 1
    if shadow:  # soft drop shadow keeps text crisp over busy photos
        mask = Image.new('L', im.size, 0); md = ImageDraw.Draw(mask)
        for cx, ty, w, mark in placed:
            if not (mark and style == 'box'): md.text((cx + 2, ty + 4), w, font=f, fill=200)
        im.paste(Image.new('RGB', im.size, (0, 0, 0)), (0, 0), mask.filter(ImageFilter.GaussianBlur(max(3, f.size // 10))))
    if box:  # one marker per run of highlighted words on a line ("home addresses", not two boxes)
        runs = []
        for cx, ty, w, mark in placed:
            if not mark: continue
            x0, x1 = cx - pad, cx + d.textlength(w, font=f) + pad
            if runs and runs[-1][1] == ty and x0 - runs[-1][2] <= space + 2 * pad + 1: runs[-1][2] = x1
            else: runs.append([x0, ty, x1])
        for x0, ty, x1 in runs:
            top = ty + round(asc * 0.12) - pad // 2; bot = ty + asc + round(desc * 0.35) + pad // 2
            d.rounded_rectangle((x0, top, x1, bot), radius=max(4, pad), fill=hl)
    for cx, ty, w, mark in placed:
        d.text((cx, ty), w, font=f, fill=(BG if box else hl) if mark else color)


def _fit(photo, w, h):
    scale = max(w / photo.width, h / photo.height)
    im = photo.convert('RGB').resize((max(w, round(photo.width * scale)), max(h, round(photo.height * scale))), Image.LANCZOS)
    left, top = (im.width - w) // 2, (im.height - h) // 2
    return im.crop((left, top, left + w, top + h))


def _shade(w, h, stops):
    """Vertical darkness mask from (position 0..1, alpha 0..255) stops, linearly interpolated."""
    col = Image.new('L', (1, h))
    for yy in range(h):
        f = yy / max(1, h - 1)
        for (p0, a0), (p1, a1) in zip(stops, stops[1:]):
            if p0 <= f <= p1:
                col.putpixel((0, yy), int(a0 + (a1 - a0) * ((f - p0) / max(1e-6, p1 - p0)))); break
    return col.resize((w, h))


def hero(photo, w, h, stops=((0, 120), (0.16, 30), (0.42, 40), (0.7, 215), (1, 245))):
    """Photo filling the frame, vivid at the top, darkening to near black where the text sits."""
    im = ImageEnhance.Contrast(ImageEnhance.Color(_fit(photo, w, h)).enhance(1.12)).enhance(1.06)
    return Image.composite(Image.new('RGB', (w, h), BG), im, _shade(w, h, stops))


def backdrop(photo, w, h, strength=0.30):
    """Inner slides: the same photo, heavily blurred and darkened, so the carousel feels like one piece."""
    if photo is None: return art(w, h)
    im = ImageEnhance.Color(_fit(photo, w, h).filter(ImageFilter.GaussianBlur(30))).enhance(0.7)
    return Image.blend(Image.new('RGB', (w, h), BG), im, strength)


def art(w, h, seed=0):
    """Original abstract orbital artwork for posts without a photo (decorative, not evidence)."""
    im = Image.new('RGB', (w, h), BG); d = ImageDraw.Draw(im)
    cx, cy = int(w * 0.72), int(h * 0.30)
    for r in range(70, 520, 58): d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(40, 48, 42), width=2)
    d.arc((cx - 390, cy - 390, cx + 390, cy + 390), start=200 + seed * 23, end=320 + seed * 23, fill=LIME, width=6)
    d.ellipse((cx + 190, cy - 300, cx + 214, cy - 276), fill=LIME)
    return im


def chip(im, text, x, y, size=24):
    """Category label: dark text on a lime pill."""
    d = ImageDraw.Draw(im); f = font(size, 'mono'); t = text.upper()
    tw = d.textlength(t, font=f); px, py = round(size * 0.7), round(size * 0.45)
    d.rounded_rectangle((x, y, x + tw + 2 * px, y + size + 2 * py), radius=(size + 2 * py) // 2, fill=LIME)
    d.text((x + px, y + py - round(size * 0.1)), t, font=f, fill=BG)
    return x + tw + 2 * px


def dots(im, n, i, x, y):
    d = ImageDraw.Draw(im)
    for k in range(n):
        cx = x + k * 30
        if k == i: d.rounded_rectangle((cx - 7, y - 7, cx + 27, y + 7), radius=7, fill=LIME)
        elif k > i: d.ellipse((cx - 7, y - 7, cx + 7, y + 7), fill=LINE)
        else: d.ellipse((cx - 7, y - 7, cx + 7, y + 7), fill=(110, 116, 124))
        if k == i: x += 20  # the current dot is a wider pill


def fit_line(d, text, width, face, max_size, min_size):
    """One line that fits `width`: shrink to min_size, then cut with an ellipsis."""
    for size in range(max_size, min_size - 1, -1):
        f = font(size, face)
        if d.textlength(text, font=f) <= width: return f, text
    while text and d.textlength(text + '…', font=f) > width: text = text[:-1]
    return f, text.rstrip() + '…'


def credit_line(p):
    img = p.get('image') or {}
    if not img: return ''
    return 'AI illustration' if img.get('ai') else ('Image: ' + plain(img.get('credit', '')))[:90]


def hook_text(p):
    """The cover hook with highlights: the writer's own marks, else the words it highlighted on slide 1."""
    hook = str(p.get('hook') or '').strip() or str((p.get('slides') or [{}])[0].get('heading', ''))
    if '**' in hook: return hook
    marked = {w.lower().strip('.,:;!?') for w, hl in tokens((p.get('slides') or [{}])[0].get('heading', '')) if hl}
    out = [f'**{w}**' if w.lower().strip('.,:;!?') in marked else w for w, _ in tokens(hook)]
    if not any(o.startswith('**') for o in out):  # nothing to borrow: highlight the last two words, where the payoff usually sits
        out = [w for w, _ in tokens(hook)]
        if len(out) >= 3: out[-2:] = ['**' + ' '.join(out[-2:]) + '**']
    return ' '.join(out)


# ---------------------------------------------------------------- carousel (1080 x 1350)

def cover_slide(p, n, photo, path):
    w, h = W, H_POST
    im = hero(photo, w, h) if photo is not None else art(w, h)
    chip_end = chip(im, p.get('category', 'Science'), M, 72)
    s0 = (p.get('slides') or [{}])[0]
    hook = hook_text(p); body = plain(s0.get('body', ''))
    # Bottom-anchored block: measure, then place it so it ends just above the footer.
    hook_h = rich(im, hook, M, 0, w - 2 * M, 560, 'black', 118, 60, style='box', leading=1.06, draw=False)[0]
    body_h = rich(im, body, M, 0, w - 2 * M - 10, 190, 'body', 40, 28, leading=1.3, draw=False)[0] if body else 0
    top = h - 150 - body_h - (34 if body else 0) - hook_h
    y, _ = rich(im, hook, M, top, w - 2 * M, 560, 'black', 118, 60, style='box', leading=1.06, shadow=photo is not None)
    if body: rich(im, body, M, y + 34, w - 2 * M - 10, 190, 'body', 40, 28, color=SOFT, leading=1.3, shadow=photo is not None)
    d = ImageDraw.Draw(im)
    cr = credit_line(p)
    if cr:  # as large as the space beside the chip allows; long credits shrink, then end in "…"
        f, cr = fit_line(d, cr, w - M - chip_end - 40, 'mono', 22, 16)
        d.text((w - M, 84), cr, font=f, fill=MUTED, anchor='ra')
    watermark(im, (M, h - 78), 26, 'lm')
    f = font(24, 'mono'); t = 'SWIPE  →'; tw = d.textlength(t, font=f)
    d.rounded_rectangle((w - M - tw - 44, h - 104, w - M, h - 52), radius=26, outline=LIME, width=3)
    d.text((w - M - 22 - tw, h - 78), t, font=f, fill=LIME, anchor='lm')
    im.save(path, quality=94, subsampling=0)


def inner_slide(p, s, i, n, photo, path):
    w, h = W, H_POST
    im = backdrop(photo, w, h) if photo is not None else art(w, h, seed=i)
    d = ImageDraw.Draw(im)
    d.text((M, 70), f'{i + 1:02d}', font=font(120, 'black'), fill=LIME)
    d.text((w - M, 110), p.get('category', '').upper(), font=font(26, 'mono'), fill=MUTED, anchor='ra')
    # Heading + body as one block, centred in the space between the step number and the footer.
    head, body = s.get('heading', ''), plain(s.get('body', ''))
    hh = rich(im, head, M, 0, w - 2 * M, 430, 'heavy', 92, 50, leading=1.1, draw=False)[0]
    bh = rich(im, body, M, 0, w - 2 * M - 10, 420, 'body', 52, 30, leading=1.32, draw=False)[0]
    top = max(290, 290 + (h - 180 - 290 - (hh + 92 + bh)) // 2)
    y, _ = rich(im, head, M, top, w - 2 * M, 430, 'heavy', 92, 50, leading=1.1, shadow=photo is not None)
    d.rectangle((M, y + 40, M + 84, y + 49), fill=LIME)
    rich(im, body, M, y + 92, w - 2 * M - 10, 420, 'body', 52, 30, color=SOFT, leading=1.32, shadow=photo is not None)
    dots(im, n, i, M + 7, h - 80)
    watermark(im, (w - M, h - 80), 26, 'rm')
    im.save(path, quality=94, subsampling=0)


CTA_LINES = [  # rotated by story so the end slide doesn't feel canned
    'Know someone who needs to see this? **Send it** to them.',
    'Send this to the friend who **loves** this stuff.',
    'Worth knowing. **Send it** to someone curious.',
    'Save it. **Share it.** Stay ahead of the curve.',
]


def cta_text(p):
    return CTA_LINES[sum(map(ord, p.get('topic', ''))) % len(CTA_LINES)]


def _icon(d, kind, x, y, s=44):
    """Simple line icons drawn in code (no emoji font needed): send, save, follow."""
    c = LIME; wd = 4
    if kind == 'send':
        d.polygon([(x, y + s * 0.45), (x + s, y), (x + s * 0.62, y + s)], outline=c, width=wd)
        d.line((x + s * 0.38, y + s * 0.6, x + s, y), fill=c, width=wd)
    elif kind == 'save':
        d.line([(x + s * 0.15, y + s), (x + s * 0.15, y), (x + s * 0.85, y), (x + s * 0.85, y + s), (x + s * 0.5, y + s * 0.68), (x + s * 0.15, y + s)], fill=c, width=wd, joint='curve')
    else:
        d.ellipse((x, y, x + s, y + s), outline=c, width=wd)
        d.line((x + s / 2, y + s * 0.25, x + s / 2, y + s * 0.75), fill=c, width=wd)
        d.line((x + s * 0.25, y + s / 2, x + s * 0.75, y + s / 2), fill=c, width=wd)


def cta_slide(p, n, photo, path):
    w, h = W, H_POST
    im = backdrop(photo, w, h, 0.22) if photo is not None else art(w, h, seed=7)
    d = ImageDraw.Draw(im)
    d.text((M, 150), 'BEYOND KNOWN.', font=font(30, 'black'), fill=IVORY)
    y, _ = rich(im, cta_text(p), M, 300, w - 2 * M, 420, 'black', 92, 56, leading=1.08)
    y += 90
    rows = [('send', 'Send it to a friend'), ('save', 'Save it for later'), ('follow', f'Follow {handle()}')]
    for kind, label in rows:
        _icon(d, kind, M, y); d.text((M + 80, y + 22), label, font=font(42, 'semi'), fill=IVORY, anchor='lm'); y += 96
    d.text((M, y + 30), 'One verified story. Every day.', font=font(30, 'mono'), fill=MUTED)
    dots(im, n, n - 1, M + 7, h - 80)
    im.save(path, quality=94, subsampling=0)


def carousel(p, folder, photo=None):
    """Cover + inner slides + share/save end slide (the end slide is added here, not by the writer)."""
    folder.mkdir(parents=True, exist_ok=True)
    slides = p['slides']; n = len(slides) + 1; paths = []
    for i, s in enumerate(slides):
        path = folder / f'slide-{i + 1:02d}.jpg'
        cover_slide(p, n, photo, path) if i == 0 else inner_slide(p, s, i, n, photo, path)
        paths.append(path)
    path = folder / f'slide-{n:02d}.jpg'; cta_slide(p, n, photo, path); paths.append(path)
    return paths


# ---------------------------------------------------------------- reel (1080 x 1920, 30 fps)

# Phone safe zones (Meta's guidance: keep the top ~14% and bottom ~35% clear, and the right
# edge free for the like/comment/share column). The profile grid also shows only the middle
# 3:4 of a reel (y 240-1680), so the hook sits well inside that too.
REEL_TOP = 250        # Instagram's top bar ends here
REEL_TEXT_W = 860     # text ends at x=936, clear of the action column (x ~950+)
REEL_TEXT_TOP = REEL_TOP + 220
REEL_SAFE_BOTTOM = 1200  # caption, username and buttons cover the screen below this
REEL_MID = 860        # beats centre here: the eye's resting point on a phone
END_CARD = 1.4        # seconds


def beats(p):
    """The reel's on-screen script: the writer's beats, else the hook + slide headings."""
    b = [x for x in (p.get('reel_beats') or []) if isinstance(x, str) and plain(x).strip()]
    if len(b) < 3: b = [''] + [s.get('heading', '') for s in (p.get('slides') or [])[1:4]]
    return ([hook_text(p)] + b[1:])[:5]  # hook + up to 4 beats + end card stays under ~16 s  # beat 1 is always the cover's hook, so the reel and its thumbnail match


def beat_seconds(text, first=False):
    """Long enough to read at a glance (~3.5 words/s), short enough to keep momentum."""
    n = len(plain(text).split())
    return round(max(2.2, 0.9 + 0.33 * n) if first else min(3.2, max(1.7, 0.75 + 0.33 * n)), 2)


def timeline(p):
    out = [(t, beat_seconds(t, i == 0)) for i, t in enumerate(beats(p))]
    return out + [(None, END_CARD)]


def reel_seconds(p): return round(sum(s for _, s in timeline(p)), 2)


def _reel_layer(p, k, n, text, words=None):
    """Transparent text layer for beat k: progress segments, label, the beat, handle."""
    im = Image.new('RGBA', (W, H_REEL), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    seg_w = (W - 2 * M - (n - 1) * 10) / n
    for j in range(n):  # story-style progress: the viewer sees it is short
        x0 = M + j * (seg_w + 10)
        d.rounded_rectangle((x0, REEL_TOP - 40, x0 + seg_w, REEL_TOP - 32), radius=4, fill=LIME + (255,) if j <= k else (255, 255, 255, 90))
    chip(im, p.get('category', 'Science'), M, REEL_TOP + 10, size=26)
    if text is None:  # end card
        y, _ = rich(im, 'One verified story **every day.**', M, 640, REEL_TEXT_W, 360, 'black', 96, 60, style='box', leading=1.08, shadow=True)
        d.text((M, y + 60), 'Follow ' + handle(), font=font(46, 'semi'), fill=LIME)
    else:
        box_h = REEL_SAFE_BOTTOM - REEL_TEXT_TOP
        size_h = rich(im, text, M, 0, REEL_TEXT_W, box_h, 'black', 124 if k == 0 else 100, 58, style='box', leading=1.07, draw=False)[0]
        top = min(max(REEL_TEXT_TOP, REEL_MID - size_h // 2), REEL_SAFE_BOTTOM - size_h)
        rich(im, text, M, top, REEL_TEXT_W, box_h, 'black', 124 if k == 0 else 100, 58, style='box', leading=1.07, shadow=True, words=words)
    watermark(im, (W - M, REEL_TOP + 10 + 22), 26, 'rm')
    return im


def reel(p, folder, photo=None):
    """Render the reel: a slowly moving background plus a timed text layer (PNG sequence)."""
    if not shutil.which('ffmpeg'): raise RuntimeError('Install FFmpeg for Reels')
    folder.mkdir(parents=True, exist_ok=True)
    tl = timeline(p); total = reel_seconds(p); n = len(tl)
    # Background, 1.5x so the slow push-in stays sharp; darkened evenly so every beat reads.
    big = (round(W * 1.5), round(H_REEL * 1.5))
    bg = hero(photo, *big, stops=((0, 150), (0.25, 110), (0.6, 135), (1, 210))) if photo is not None else art(*big)
    bg_path = folder / 'reel-bg.jpg'; bg.save(bg_path, quality=92)
    frames, listing = [], []
    for k, (text, secs) in enumerate(tl):
        if text is None or k == 0:
            states = [(None, secs)]  # the hook is fully readable on frame 1; the end card lands at once
        else:  # words land one by one (fast), then the full beat holds
            nw = len(plain(text).split()); step = min(0.09, 0.5 / max(1, nw))
            states = [(m, step) for m in range(1, nw)] + [(None, round(secs - step * (nw - 1), 3))]
        for m, dur in states:
            f = folder / f'reel-text-{len(frames):03d}.png'
            _reel_layer(p, k, n, text, words=m).save(f); frames.append(f)
            listing.append(f"file '{f.name}'\nduration {dur:.3f}")
    listing.append(f"file '{frames[-1].name}'")  # concat demuxer: the last file is listed again
    lst = folder / 'reel-text.txt'; lst.write_text('\n'.join(listing) + '\n', encoding='utf-8')
    total_frames = round(total * 30)
    video = folder / 'reel.mp4'
    vf = (f"[0:v]scale={big[0]}:{big[1]},zoompan=z='1+0.09*on/{total_frames}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2'"
          f":d=1:s={W}x{H_REEL}:fps=30[bg];[1:v]fps=30,format=rgba[tx];[bg][tx]overlay=0:0:shortest=0,format=yuv420p[v]")
    subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-loop', '1', '-framerate', '30', '-i', str(bg_path),
                    '-f', 'concat', '-safe', '0', '-i', str(lst), '-filter_complex', vf, '-map', '[v]', '-t', f'{total:.2f}',
                    '-c:v', 'libx264', '-preset', 'fast', '-crf', '20', '-threads', '2', '-pix_fmt', 'yuv420p', '-an',
                    '-movflags', '+faststart', str(video)], check=True)
    for f in frames: f.unlink(missing_ok=True)
    lst.unlink(missing_ok=True); bg_path.unlink(missing_ok=True)
    return video
