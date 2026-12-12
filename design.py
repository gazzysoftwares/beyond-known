"""Beyond Known visual system: carousel slides, a share/save end slide and the kinetic reel.

Designed like an editorial studio's explainer, for how Instagram is actually consumed:
- The cover is a thumbnail first. One huge condensed-caps hook, key words on a lime marker, over a
  graded photo; nothing else competes.
- Inner slides are designed pages, not text on a blur: the story's photo returns as a different crop
  on every slide (a colour panel, a full-bleed duotone), a heading with a number becomes a giant stat
  lock-up, and every page shares one grid: label row, heading, rule, body, progress footer.
- The last carousel slide asks for the two actions that spread a post: send and save.
- Reels: the hook is readable on frame 1 (no title card, no fade from black). Every cut and every
  text hit is placed on the soundtrack's beat grid (see music.analyse); text slams in within a few
  frames, the background whips to a new crop on each cut and pulses with the beat. 10-16 seconds.
Every text element stays inside Instagram's safe zones (the interface covers the reel's top,
bottom and right edge). Fonts are bundled (fonts/, SIL Open Font License) so the cloud runner
renders exactly what was designed; system fonts are only a fallback.
"""
from __future__ import annotations
import functools, math, os, re, shutil, subprocess
from pathlib import Path
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parent
FONTS = ROOT / 'fonts'
BG = (11, 13, 16); IVORY = (244, 245, 240); LIME = (212, 250, 69); MUTED = (168, 173, 180)
SOFT = (226, 228, 222); LINE = (58, 64, 72)
W = 1080; H_POST = 1350; H_REEL = 1920; M = 76  # canvas width/heights and side margin

FACES = {  # bundled font first, then common system fallbacks
    'display': ['Anton-Regular.ttf', 'Inter-Black.ttf', 'DejaVuSansCondensed-Bold.ttf', 'DejaVuSans-Bold.ttf', 'arialbd.ttf'],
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


def _caps(f):
    """(top, bottom) of a capital letter below the text origin: markers and rules sit on real letter edges."""
    box = f.getbbox('H'); return box[1], box[3]


def _pad(f): return max(4, round(f.size * 0.10))


def _wlen(d, w, f, boxed): return d.textlength(w, font=f) + (2 * _pad(f) if boxed else 0)


def _lines(d, toks, f, width, box=False, split=False):
    space = d.textlength(' ', font=f); lines = [[]]; cur = 0.0
    for w, hl in toks:
        wl = _wlen(d, w, f, box and hl)
        if wl > width:
            if not split: raise ValueError('word too wide')
            while len(w) > 1 and _wlen(d, w + '…', f, box and hl) > width: w = w[:-1]  # last resort: cut an endless word
            w += '…'; wl = _wlen(d, w, f, box and hl)
        if lines[-1] and cur + space + wl > width: lines.append([]); cur = 0.0
        cur += (space if lines[-1] else 0) + wl; lines[-1].append((w, hl))
    return [l for l in lines if l]


def rich(im, text, x, y, width, max_h, face, max_size, min_size, color=IVORY, hl=LIME, style='color',
         leading=1.1, align='left', shadow=False, draw=True, words=None, upper=False):
    """Draw wrapped text whose **marked** words are highlighted, at the largest size that fits.
    style 'color' paints marked words lime; 'box' puts them on a lime marker in dark ink.
    `words` limits drawing to the first N words, or to the words (a, b) (the reel lands a beat in
    parts; the layout still uses the whole text, so nothing jumps as parts appear). `upper` sets
    the text in capitals (the display face is a caps face). Text that cannot fit even at min_size
    is cut with an ellipsis rather than failing: a clipped line must never cost the day's post.
    Returns (bottom y, size)."""
    d = ImageDraw.Draw(im); toks = [(w.upper(), m) for w, m in tokens(text)] if upper else tokens(text)
    box = style == 'box'
    def measure(f, n):
        """(line step, block height, offset of the text origin). Capitals are set by their real height:
        `leading` then counts cap heights, the block starts at the top of the first line's letters (or
        marker) and ends at the bottom of the last, so spacing around display type is optically exact."""
        if not upper: return round(f.size * leading), round(f.size * leading) * n, 0
        top, bot = _caps(f); pad = _pad(f) if box else 0
        step = round((bot - top) * leading)
        return step, step * (n - 1) + (bot - top) + 2 * pad, pad - top
    for size in range(max_size, min_size - 1, -2):
        f = font(size, face)
        try: lines = _lines(d, toks, f, width, box)
        except ValueError: continue
        lh, total, oy = measure(f, len(lines))
        if total > max_h: continue
        if draw: _paint(im, lines, f, x, y + oy, width, lh, color, hl, style, align, shadow, words)
        return y + total, size
    f = font(min_size, face)
    lines = _lines(d, toks, f, width, box, split=True)
    keep = max(1, int(max_h // measure(f, 1)[0]))
    if len(lines) > keep:
        lines = lines[:keep]; w, m = lines[-1][-1]; lines[-1][-1] = (w.rstrip('.,;:') + '…', m)
    lh, total, oy = measure(f, len(lines))
    if draw: _paint(im, lines, f, x, y + oy, width, lh, color, hl, style, align, shadow, words)
    return y + total, min_size


def _paint(im, lines, f, x, y, width, lh, color, hl, style, align, shadow, words):
    d = ImageDraw.Draw(im); space = d.textlength(' ', font=f)
    pad = _pad(f); box = style == 'box'; top, bot = _caps(f)
    first, last = (0, words) if isinstance(words, int) else words if words else (0, 10 ** 6)
    placed = []; n = 0
    for i, line in enumerate(lines):
        lw = sum(_wlen(d, w, f, box and m) for w, m in line) + space * (len(line) - 1)
        cx = x + (width - lw) / 2 if align == 'center' else x
        ty = y + i * lh
        for w, mark in line:
            boxed = box and mark
            if first <= n < last: placed.append((cx + (pad if boxed else 0), ty, w, mark))
            cx += _wlen(d, w, f, boxed) + space; n += 1
    rgba = im.mode == 'RGBA'
    if shadow and placed:  # soft drop shadow keeps text crisp over busy photos
        mask = Image.new('L', im.size, 0); md = ImageDraw.Draw(mask)
        for cx, ty, w, mark in placed:
            if not (mark and box): md.text((cx + 2, ty + 4), w, font=f, fill=215)
        mask = mask.filter(ImageFilter.GaussianBlur(max(3, f.size // 12)))
        if rgba: im.alpha_composite(Image.merge('RGBA', (*Image.new('RGB', im.size, (0, 0, 0)).split(), mask)))
        else: im.paste(Image.new('RGB', im.size, (0, 0, 0)), (0, 0), mask)
        d = ImageDraw.Draw(im)
    if box:  # one marker per run of highlighted words on a line ("home addresses", not two boxes)
        runs = []
        for cx, ty, w, mark in placed:
            if not mark: continue
            x0, x1 = cx - pad, cx + d.textlength(w, font=f) + pad
            if runs and runs[-1][1] == ty and x0 - runs[-1][2] <= space + 2 * pad + 1: runs[-1][2] = x1
            else: runs.append([x0, ty, x1])
        for x0, ty, x1 in runs:
            d.rectangle((x0, ty + top - pad, x1, ty + bot + pad), fill=hl + ((255,) if rgba else ()))
    for cx, ty, w, mark in placed:
        d.text((cx, ty), w, font=f, fill=(BG if box else hl) if mark else color)


# ---------------------------------------------------------------- photo treatments

def _fit(photo, w, h, focus=(0.5, 0.5), zoom=1.0):
    """Cover-crop the photo to w x h. `zoom` > 1 tightens the crop and `focus` (0..1, 0..1) moves it,
    so one photo gives every slide its own frame."""
    scale = max(w / photo.width, h / photo.height) * zoom
    im = photo.convert('RGB').resize((max(w, round(photo.width * scale)), max(h, round(photo.height * scale))), Image.LANCZOS)
    left, top = round((im.width - w) * focus[0]), round((im.height - h) * focus[1])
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


@functools.lru_cache(maxsize=8)
def _vignette(w, h, strength=150):
    """Darkness mask that is clear in the middle and deepens towards the corners."""
    small = Image.new('L', (64, 64)); px = small.load()
    for yy in range(64):
        for xx in range(64):
            r = math.hypot((xx - 31.5) / 31.5, (yy - 31.5) / 31.5) / 1.414
            px[xx, yy] = int(strength * max(0.0, (r - 0.45) / 0.55) ** 1.6)
    return small.resize((w, h), Image.BICUBIC)


@functools.lru_cache(maxsize=8)
def _noise(w, h, sigma=9):
    return Image.effect_noise((w, h), sigma).convert('RGB')


def grain(im, sigma=9):
    """Fine film grain: the difference between a flat digital gradient and a printed page."""
    return ImageChops.add(im, _noise(im.width, im.height, sigma), 1, -128)


def grade(im):
    """House colour grade: a little more colour and contrast, so photos from any source sit together."""
    return ImageEnhance.Contrast(ImageEnhance.Color(im).enhance(1.14)).enhance(1.1)


def duotone(im, tint=LIME, depth=0.34):
    """Monochrome version of the photo running from obsidian to a tinted light: one photo, a second look."""
    g = ImageOps.autocontrast(ImageOps.grayscale(im), cutoff=1)
    light = tuple(round(IVORY[i] * (1 - depth) + tint[i] * depth) for i in range(3))
    mid = tuple(round(BG[i] * 0.62 + light[i] * 0.3) for i in range(3))
    return ImageOps.colorize(g, black=BG, white=light, mid=mid)


def _dark(im, mask):
    """Sink the image into obsidian where the mask is bright."""
    return Image.composite(Image.new('RGB', im.size, BG), im, mask)


def hero(photo, w, h, text_top=0.6, focus=(0.5, 0.4), zoom=1.0):
    """Photo filling the frame, vivid at the top, sinking to near black from where the text starts
    (`text_top`, 0..1 down the frame), so a hook of any length sits on a dark ground."""
    t = min(0.8, max(0.2, text_top))
    stops = ((0, 165), (0.1, 50), (max(0.11, t - 0.14), 40), (t + 0.02, 185), (min(0.9, t + 0.22), 240), (1, 252))
    return _dark(_dark(grade(_fit(photo, w, h, focus, zoom)), _shade(w, h, stops)), _vignette(w, h, 110))


def art(w, h, seed=0):
    """Original abstract orbital artwork for posts without a photo (decorative, not evidence)."""
    im = Image.new('RGB', (w, h), BG); d = ImageDraw.Draw(im); u = w / 1080
    cx, cy = int(w * 0.70), int(h * 0.30)
    for k, r in enumerate(range(70, 760, 58)):
        r = int(r * u); d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=(64, 78, 52) if k % 3 == 0 else (46, 56, 44), width=max(2, int(2 * u)))
    r = int(390 * u)
    d.arc((cx - r, cy - r, cx + r, cy + r), start=200 + seed * 23, end=320 + seed * 23, fill=LIME, width=max(4, int(6 * u)))
    r = int(506 * u)
    d.arc((cx - r, cy - r, cx + r, cy + r), start=20 + seed * 31, end=64 + seed * 31, fill=(150, 176, 60), width=max(3, int(4 * u)))
    a = math.radians(320 + seed * 23); r = int(390 * u); dot = int(14 * u)
    px, py = cx + r * math.cos(a), cy + r * math.sin(a)
    d.ellipse((px - dot, py - dot, px + dot, py + dot), fill=LIME)
    return im


def source(photo):
    """What the pages are cut from: the story's photo, else the house artwork (so every layout still has an image)."""
    return photo if photo is not None else art(1620, 2025)


# ---------------------------------------------------------------- shared page furniture

def chip(im, text, x, y, size=24):
    """Category label: dark text on a lime tab."""
    d = ImageDraw.Draw(im); f = font(size, 'mono'); t = text.upper()
    tw = d.textlength(t, font=f); px, py = round(size * 0.62), round(size * 0.42)
    d.rectangle((x, y, x + tw + 2 * px, y + size + 2 * py), fill=LIME + ((255,) if im.mode == 'RGBA' else ()))
    d.text((x + px, y + py - round(size * 0.1)), t, font=f, fill=BG)
    return x + tw + 2 * px


def dots(im, n, i, x, y):
    """Progress: one bar per slide, the current one lime and wider."""
    d = ImageDraw.Draw(im)
    for k in range(n):
        wd = 46 if k == i else 22
        d.rectangle((x, y - 3, x + wd, y + 3), fill=LIME if k == i else (120, 126, 134) if k < i else LINE)
        x += wd + 8
    return x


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


NUMBER = re.compile(r'[$€£~≈<>]?\d[\d,.]*(?:%|[x×+]|bn|[MB]|°[CF]?)?')
OPENERS = {'only', 'just', 'about', 'over', 'nearly', 'almost', 'around', 'the', 'all', 'these', 'those', 'in', 'at', 'after', 'under', 'up', 'some', 'it', 'for', 'with',
           'now', 'and', 'but', 'by', 'on', 'of', 'to', 'from', 'within', 'every', 'each', 'another', 'its', 'their', 'our', 'your', 'a', 'an', 'when', 'while', 'then'}
SCALE_WORDS = {'thousand', 'million', 'billion', 'trillion', 'percent'}


def _is_number(word):
    w = word.rstrip('.,;:!?')
    return bool(NUMBER.fullmatch(w)) and not re.fullmatch(r'(19|20)\d\d', w)  # a year is a date, not a statistic


def hook_text(p):
    """The cover hook with highlights: the writer's own marks, else the words it highlighted on slide 1,
    else the hook's number, else its last two words (where the payoff usually sits)."""
    hook = str(p.get('hook') or '').strip() or str((p.get('slides') or [{}])[0].get('heading', ''))
    if '**' in hook: return hook
    marked = {w.lower().strip('.,:;!?') for w, hl in tokens((p.get('slides') or [{}])[0].get('heading', '')) if hl}
    out = [f'**{w}**' if w.lower().strip('.,:;!?') in marked else w for w, _ in tokens(hook)]
    if not any(o.startswith('**') for o in out):
        out = [w for w, _ in tokens(hook)]
        nums = [i for i, w in enumerate(out) if _is_number(w)]
        if nums and len(out) >= 3:  # "40% of ...": the figure and the word it counts
            i = nums[0]; j = min(len(out), i + 2); out[i:j] = ['**' + ' '.join(out[i:j]) + '**']
        elif len(out) >= 3: out[-2:] = ['**' + ' '.join(out[-2:]) + '**']
    return ' '.join(out)


def stat(heading):
    """Split a heading around its headline number: 'It hit **2,000 controllers** in 6 countries' ->
    ('It hit', '2,000', '**controllers** in 6 countries'). Only what the heading literally says is shown;
    None when there is no number worth a lock-up (years and names like 'S7' or 'GPT-5' are not statistics)."""
    toks = tokens(heading)
    idx = [i for i, (w, _) in enumerate(toks) if _is_number(w)]
    if not idx or len(toks) < 3: return None
    named = lambda k: (k > 0 and not toks[k][1] and re.fullmatch(r'\d{1,2}', toks[k][0].rstrip('.,;:!?')) and toks[k - 1][0][:1].isupper()
                       and toks[k - 1][0].lower() not in OPENERS)
    idx = [k for k in idx if not named(k)]  # 'Artemis 3', 'Windows 11': part of a name, not a count
    if not idx: return None
    i = next((k for k in idx if toks[k][1]), idx[0]); j = i + 1
    num = toks[i][0].rstrip('.,;:!?')
    if j < len(toks) and toks[j][0].lower().rstrip('.,;:!?') in SCALE_WORDS: num += ' ' + toks[j][0].rstrip('.,;:!?'); j += 1
    if len(num) > 12: return None
    join = lambda part: ' '.join(f'**{w}**' if m else w for w, m in part)
    return join(toks[:i]), num, join(toks[j:])


# ---------------------------------------------------------------- carousel (1080 x 1350)

FOCUS = [(0.5, 0.4), (0.12, 0.3), (0.88, 0.62), (0.3, 0.8), (0.7, 0.2), (0.5, 0.55)]  # where each slide looks in the photo
FOOT = 84  # footer centre line, measured from the bottom edge


def _label(im, p, i, n, y=70):
    """Top row shared by every inner page: page index, hairline, category."""
    d = ImageDraw.Draw(im); f = font(26, 'mono')
    a = f'{i + 1:02d}'; b = f' / {n:02d}'
    d.text((M, y), a, font=f, fill=LIME); x = M + d.textlength(a, font=f)
    d.text((x, y), b, font=f, fill=SOFT); x += d.textlength(b, font=f) + 24
    cat = str(p.get('category', '')).upper(); cw = d.textlength(cat, font=f)
    d.text((W - M, y), cat, font=f, fill=SOFT, anchor='ra')
    if W - M - cw - 24 > x: d.line((x, y + 16, W - M - cw - 24, y + 16), fill=(120, 126, 134), width=2)


def _footer(im, n, i):
    dots(im, n, i, M, H_POST - FOOT)
    watermark(im, (W - M, H_POST - FOOT), 26, 'rm')


def _numeral(im, text, right, bottom, size=330):
    """Huge outlined page number: an editorial device that gives the page depth without adding words."""
    layer = Image.new('RGBA', im.size, (0, 0, 0, 0)); d = ImageDraw.Draw(layer)
    d.text((right, bottom), text, font=font(size, 'display'), anchor='rs', fill=(0, 0, 0, 0), stroke_width=3, stroke_fill=LIME + (150,))
    im.paste(layer, (0, 0), layer)


HEAD = dict(face='display', min_size=60, leading=1.24, upper=True)


def _copy(im, head, body, top, bottom, head_max=124, shadow=False, anchor='center', draw=True):
    """Heading, rule and body as one block between `top` and `bottom` (the grid every page shares),
    centred or pushed to one end. Returns the block's (top, bottom)."""
    w = W - 2 * M; room = bottom - top; gap = 88
    for hm in range(head_max, 59, -4):  # shrink the heading until heading + body fit the room together
        hh = rich(im, head, M, 0, w, room * 0.66, max_size=hm, draw=False, **HEAD)[0]
        bh = rich(im, body, M, 0, w - 20, max(60, room - hh - gap), 'body', 46, 30, leading=1.36, draw=False)[0] if body else 0
        if hh + (gap + bh if body else 0) <= room: break
    block = hh + (gap + bh if body else 0)
    y0 = top + {'top': 0, 'bottom': max(0, room - block)}.get(anchor, max(0, (room - block) // 2))
    if not draw: return y0, y0 + block
    y = rich(im, head, M, y0, w, room * 0.66, max_size=hm, shadow=shadow, **HEAD)[0]
    if body:
        ImageDraw.Draw(im).rectangle((M, y + 36, M + 96, y + 44), fill=LIME)
        rich(im, body, M, y + gap - 10, w - 20, max(60, bottom - y - gap + 10), 'body', 46, 30, color=SOFT, leading=1.36, shadow=shadow)
    return y0, y0 + block


def cover_slide(p, n, photo, path):
    w, h = W, H_POST
    im = Image.new('RGB', (w, h), BG)
    s0 = (p.get('slides') or [{}])[0]
    hook = hook_text(p); body = plain(s0.get('body', ''))
    # Bottom-anchored block: measure, then place it so it ends just above the footer.
    box = dict(face='display', max_size=200, min_size=84, style='box', leading=1.36, upper=True)
    hook_h = rich(im, hook, M, 0, w - 2 * M, 760, draw=False, **box)[0]
    body_h = rich(im, body, M + 28, 0, w - 2 * M - 40, 190, 'body', 38, 28, leading=1.34, draw=False)[0] if body else 0
    top = h - 170 - body_h - (38 if body else 0) - hook_h
    im = grain(hero(source(photo), w, h, top / h), 7)
    chip_end = chip(im, p.get('category', 'Science'), M, 66)
    y, _ = rich(im, hook, M, top, w - 2 * M, 760, shadow=True, **box)
    d = ImageDraw.Draw(im)
    if body:
        d.rectangle((M, y + 46, M + 7, y + 34 + body_h), fill=LIME)  # deck rule
        rich(im, body, M + 28, y + 36, w - 2 * M - 40, 190, 'body', 38, 28, color=SOFT, leading=1.34, shadow=True)
        d = ImageDraw.Draw(im)
    cr = credit_line(p)
    if cr:  # as large as the space beside the chip allows; long credits shrink, then end in "…"
        f, cr = fit_line(d, cr, w - M - chip_end - 40, 'mono', 22, 16)
        d.text((w - M, 78), cr, font=f, fill=MUTED, anchor='ra')
    watermark(im, (M, h - FOOT), 26, 'lm')
    f = font(26, 'mono'); t = 'SWIPE →'; tw = d.textlength(t, font=f)
    d.rectangle((w - M - tw - 48, h - FOOT - 30, w - M, h - FOOT + 30), fill=LIME)
    d.text((w - M - 24 - tw, h - FOOT), t, font=f, fill=BG, anchor='lm')
    im.save(path, quality=94, subsampling=0)


def panel_slide(p, s, i, n, photo, path):
    """Photo panel across the top (this slide's own crop, in colour), the copy on obsidian below.
    The panel takes all the height the copy does not need."""
    w, h = W, H_POST; floor = h - FOOT - 64
    head, body = s.get('heading', ''), plain(s.get('body', ''))
    im = Image.new('RGB', (w, h), BG)
    y0, y1 = _copy(im, head, body, 480, floor, draw=False, anchor='top')
    ph = max(420, min(760, floor - (y1 - y0) - 76))
    pic = _dark(grade(_fit(source(photo), w, ph, FOCUS[i % len(FOCUS)], 1.2)), _shade(w, ph, ((0, 215), (0.12, 150), (0.3, 30), (0.66, 40), (1, 255))))
    im.paste(pic, (0, 0)); im = grain(im, 7)
    _numeral(im, f'{i + 1:02d}', w - M + 6, ph + 20)
    _label(im, p, i, n)
    _copy(im, head, body, ph + 76, floor)
    _footer(im, n, i)
    im.save(path, quality=94, subsampling=0)


def bleed_slide(p, s, i, n, photo, path):
    """Full-bleed duotone crop of the photo with the copy set low on it: the carousel's change of pace."""
    w, h = W, H_POST
    pic = duotone(_fit(source(photo), w, h, FOCUS[i % len(FOCUS)], 1.5))
    im = _dark(pic, _shade(w, h, ((0, 215), (0.07, 160), (0.18, 60), (0.36, 80), (0.6, 215), (1, 246))))
    im = grain(_dark(im, _vignette(w, h, 120)), 8)
    _label(im, p, i, n)
    y0, _ = _copy(im, s.get('heading', ''), plain(s.get('body', '')), 470, h - FOOT - 64, shadow=True, anchor='bottom')
    _numeral(im, f'{i + 1:02d}', w - M + 6, min(480, y0 - 40))
    _footer(im, n, i)
    im.save(path, quality=94, subsampling=0)


def stat_slide(p, s, i, n, photo, path, parts):
    """The heading's own number as a giant lock-up (nothing is added: line above, figure, line below)."""
    w, h = W, H_POST; pre, num, post = parts
    pic = duotone(_fit(source(photo), w, h, FOCUS[i % len(FOCUS)], 1.35), depth=0.25)
    im = grain(_dark(_dark(pic, _shade(w, h, ((0, 205), (0.35, 222), (1, 242)))), _vignette(w, h, 120)), 8)
    _label(im, p, i, n)
    d = ImageDraw.Draw(im); body = plain(s.get('body', '')); width = w - 2 * M
    nf, num = fit_line(d, num.upper(), width, 'display', 400, 150)
    ntop, nbot = _caps(nf); nh = nbot - ntop
    line = dict(face='display', max_size=88, min_size=54, leading=1.24, upper=True)
    pre_h = rich(im, pre, M, 0, width, 200, draw=False, **line)[0] if pre else 0
    post_h = rich(im, post, M, 0, width, 300, draw=False, **line)[0] if post else 0
    body_h = rich(im, body, M, 0, width - 20, 300, 'body', 44, 30, leading=1.36, draw=False)[0] if body else 0
    total = pre_h + (26 if pre else 0) + nh + (34 if post else 0) + post_h + (78 + body_h if body else 0)
    y = 150 + max(0, (h - FOOT - 64 - 150 - total) // 2)
    if pre: y = rich(im, pre, M, y, width, 200, shadow=True, **line)[0] + 26
    ImageDraw.Draw(im).text((M - 4, y - ntop), num, font=nf, fill=LIME); y += nh
    if post: y = rich(im, post, M, y + 34, width, 300, shadow=True, **line)[0]
    if body:
        ImageDraw.Draw(im).rectangle((M, y + 36, M + 96, y + 44), fill=LIME)
        rich(im, body, M, y + 78, width - 20, 300, 'body', 44, 30, color=SOFT, leading=1.36, shadow=True)
    _footer(im, n, i)
    im.save(path, quality=94, subsampling=0)


def inner_slide(p, s, i, n, photo, path):
    """One page of the story. A heading with a number gets the stat lock-up; otherwise pages alternate
    between the photo-panel and the full-bleed duotone layout, each with its own crop of the photo."""
    parts = stat(s.get('heading', ''))
    if parts: return stat_slide(p, s, i, n, photo, path, parts)
    return (panel_slide if i % 2 else bleed_slide)(p, s, i, n, photo, path)


FUNNEL_TEXT = 'DAILY BRIEF + EVERY SOURCE ON TELEGRAM · LINK IN BIO'

CTA_LINES = [  # rotated by story so the end slide doesn't feel canned
    'Know someone who needs to see this? **Send it** to them.',
    'Send this to the friend who **loves** this stuff.',
    'Worth knowing. **Send it** to someone curious.',
    'Save it. **Share it.** Stay ahead of the curve.',
]


def cta_text(p):
    return CTA_LINES[sum(map(ord, p.get('topic', ''))) % len(CTA_LINES)]


def _icon(d, kind, x, y, s=44, c=LIME):
    """Simple line icons drawn in code (no emoji font needed): send, save, follow."""
    wd = 4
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
    pic = duotone(_fit(source(photo), w, h, (0.5, 0.5), 1.1), depth=0.25)
    im = grain(_dark(_dark(pic, _shade(w, h, ((0, 215), (0.5, 228), (1, 246)))), _vignette(w, h, 120)), 8)
    d = ImageDraw.Draw(im)
    d.rectangle((M, 74, M + 18, 92), fill=LIME); d.text((M + 34, 83), 'BEYOND KNOWN', font=font(28, 'mono'), fill=IVORY, anchor='lm')
    d.text((w - M, 83), f'{n:02d} / {n:02d}', font=font(26, 'mono'), fill=SOFT, anchor='rm')
    y, _ = rich(im, cta_text(p), M, 200, w - 2 * M, 520, 'display', 140, 80, leading=1.24, upper=True, shadow=True)
    y += 64; d = ImageDraw.Draw(im)
    rows = [('send', 'Send it to a friend'), ('save', 'Save it for later'), ('follow', f'Follow {handle()}')]
    for k, (kind, label) in enumerate(rows):  # the first action is the one that spreads a post: it gets the solid button
        solid = k == 0
        d.rectangle((M, y, w - M, y + 104), fill=LIME if solid else None, outline=None if solid else (120, 126, 134), width=2)
        _icon(d, kind, M + 32, y + 30, c=BG if solid else LIME)
        f, label = fit_line(d, label, w - 2 * M - 150, 'semi', 40, 28)
        d.text((M + 108, y + 52), label, font=f, fill=BG if solid else IVORY, anchor='lm'); y += 124
    # The closing line points to the audience we own (the Telegram channel) when the draft has that funnel.
    funnel = (p.get('funnel') or {}).get('telegram')
    f, line = fit_line(d, FUNNEL_TEXT if funnel else 'ONE VERIFIED STORY. EVERY DAY.', w - 2 * M, 'mono', 26, 18)
    d.text((M, y + 26), line, font=f, fill=LIME if funnel else SOFT)
    dots(im, n, n - 1, M, h - FOOT)
    sponsor = (p.get('sponsor') or {}).get('name')
    if sponsor:  # small and honest: in the footer, never dressed up as part of the story
        f, line = fit_line(d, 'PRESENTED BY ' + str(sponsor).upper(), w - 2 * M - 260, 'mono', 24, 16)
        d.text((w - M, h - FOOT), line, font=f, fill=SOFT, anchor='rm')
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
FPS = 30
BEAT = 0.5            # seconds per musical beat when no track was analysed (120 BPM, the built-in bed's tempo)
END_CARD = 1.3        # seconds (rounded up to whole beats)
MAX_SECONDS = 16.0
END_TEXT = 'One verified story **every day.**'


def beats(p):
    """The reel's on-screen script: the writer's beats, else the hook + slide headings."""
    b = [x for x in (p.get('reel_beats') or []) if isinstance(x, str) and plain(x).strip()]
    if len(b) < 3: b = [''] + [s.get('heading', '') for s in (p.get('slides') or [])[1:4]]
    return ([hook_text(p)] + b[1:])[:5]  # beat 1 is always the cover's hook, so the reel and its thumbnail match; hook + up to 4 beats + end card stays under ~16 s


def beat_seconds(text, first=False):
    """Shortest time a beat needs on screen: readable at a glance (~3.5 words/s), never lingering."""
    n = len(plain(text).split())
    return round(max(1.9, 0.7 + 0.3 * n) if first else min(3.0, max(1.5, 0.55 + 0.27 * n)), 2)


def period(p):
    """Seconds per musical beat of the reel's soundtrack (main stores music.analyse's result in p['reel_sync'])."""
    per = (p.get('reel_sync') or {}).get('period')
    return float(per) if isinstance(per, (int, float)) and not isinstance(per, bool) and 0.3 <= per <= 0.8 else BEAT


def plan(p):
    """The reel cut to the music: one entry per on-screen beat (the last is the end card) with its start
    and length in musical beats and in frames. Every entry starts exactly on a beat of the track and lasts
    a whole number of beats, so every cut lands on the music; frames come from the beat count, not from
    summed durations, so nothing drifts."""
    per = period(p)
    def count(seconds):
        n = max(2, math.ceil(seconds / per - 0.2))
        return n + (n % 2 if per < 0.45 else 0)  # fast tracks: cut on every other beat, the strong ones
    items = [[t, count(beat_seconds(t, i == 0))] for i, t in enumerate(beats(p))] + [[None, count(END_CARD)]]
    while sum(c for _, c in items) * per > MAX_SECONDS:
        k = max(range(len(items)), key=lambda i: items[i][1])
        if items[k][1] <= 2: break
        items[k][1] -= 1
    out, b = [], 0
    for t, c in items:
        f0, f1 = round(b * per * FPS), round((b + c) * per * FPS)
        out.append({'text': t, 'beat': b, 'beats': c, 'frame': f0, 'frames': f1 - f0}); b += c
    return out


def timeline(p): return [(s['text'], s['frames'] / FPS) for s in plan(p)]
def reel_seconds(p): return round(sum(s['frames'] for s in plan(p)) / FPS, 3)


def parts(text, slots):
    """Split a beat's words into up to `slots` groups that land one after another, (first word, end)
    pairs. A highlighted phrase is never split: it lands as one hit."""
    toks = tokens(text); n = len(toks)
    m = max(1, min(slots, 4, math.ceil(n / 2)))
    edges = {0, n}
    for j in range(1, m):
        c = round(j * n / m)
        while 0 < c < n and toks[c][1] and toks[c - 1][1]: c -= 1
        edges.add(c)
    edges = sorted(edges)
    return list(zip(edges, edges[1:]))


def hits(p):
    """Frame number of everything that lands in the reel: [(frame, beat index, first word, end word)].
    The first part of each beat lands on the cut; the rest follow on the next half-beats (whole beats
    when the track is fast), all within the first half of the beat so the full line can be read."""
    per = period(p); step = 0.5 if per >= 0.44 else 1.0; out = []
    for k, s in enumerate(plan(p)):
        text = END_TEXT if s['text'] is None else s['text']
        if k == 0: out.append((0, 0, 0, len(tokens(text)))); continue  # the hook is complete on frame 1
        slots = int(s['beats'] * 0.5 / step) + 1
        for j, (a, b) in enumerate(parts(text, slots)):
            out.append((round((s['beat'] + j * step) * per * FPS), k, a, b))
    return out


FOLLOW_H = 150  # room the end card keeps under its tagline for the follow line and the Telegram pointer


def _block(text, k):
    """Type setting of beat k (None = the end card), and where its block sits: centred on REEL_MID, inside the safe zone."""
    end = text is None; below = FOLLOW_H if end else 0
    kw = dict(face='display', max_size=200 if k == 0 else 176, min_size=70, style='box', leading=1.36, upper=True)
    box_h = REEL_SAFE_BOTTOM - REEL_TEXT_TOP - 16 - below
    size_h = rich(Image.new('RGBA', (8, 8)), END_TEXT if end else text, M, 0, REEL_TEXT_W, box_h, draw=False, **kw)[0]
    top = min(max(REEL_TEXT_TOP, REEL_MID - (size_h + below) // 2), REEL_SAFE_BOTTOM - 16 - below - size_h)
    return kw, box_h, top


def _reel_text(im, text, k, words=None):
    kw, box_h, top = _block(text, k)
    return rich(im, END_TEXT if text is None else text, M, top, REEL_TEXT_W, box_h, shadow=True, words=words, **kw)[0]


def _reel_hud(p, k, n, done=True):
    """Transparent layer with what stays on screen: story-style progress segments, category, handle."""
    im = Image.new('RGBA', (W, H_REEL), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    for j in range(n):  # the viewer sees it is short
        x0, x1 = _segment(j, n)
        d.rectangle((x0, REEL_TOP - 40, x1, REEL_TOP - 33), fill=LIME + (255,) if j < k or (j == k and done) else (255, 255, 255, 90))
    chip(im, p.get('category', 'Science'), M, REEL_TOP + 10, size=26)
    watermark(im, (W - M, REEL_TOP + 10 + 22), 26, 'rm')
    return im


def _segment(j, n):
    seg_w = (W - 2 * M - (n - 1) * 10) / n; x0 = M + j * (seg_w + 10)
    return x0, x0 + seg_w


def _follow(im, p=None):
    """End card's second line: the follow prompt, under the tagline; then, when the draft has the Telegram
    funnel, one small line pointing to the daily brief and its sources."""
    y = _reel_text(Image.new('RGBA', (W, H_REEL)), None, 1); d = ImageDraw.Draw(im)
    d.text((M, y + 34), 'FOLLOW ' + handle().upper(), font=font(44, 'mono'), fill=LIME + (255,))
    if ((p or {}).get('funnel') or {}).get('telegram'):
        f, line = fit_line(d, FUNNEL_TEXT, REEL_TEXT_W, 'mono', 28, 20)
        d.text((M, y + 106), line, font=f, fill=IVORY + (255,))


def _reel_layer(p, k, n, text, words=None):
    """The whole transparent text layer for beat k as it looks once everything has landed
    (text None = the end card). The reel animates the same drawing part by part."""
    im = _reel_hud(p, k, n)
    if text is None:
        _reel_text(im, None, 1); _follow(im, p)
    else: _reel_text(im, text, k, words)
    return im


OV_TOP = REEL_TOP - 60                    # the animated strip piped to FFmpeg: everything that changes is inside it
OV_H = REEL_SAFE_BOTTOM + 60 - OV_TOP
SLAM = (1.14, 0.97, 1.015)                # a part lands big on the beat's frame, dips, then settles: 3 frames
SETTLE = (1.045, 1.02, 1.006)             # the hook is whole on frame 1 and only settles


def _stamp(im, sprite, x, y):
    """alpha_composite that tolerates a sprite hanging over the edge."""
    x, y = round(x), round(y)
    box = (max(0, -x), max(0, -y), min(sprite.width, im.width - x), min(sprite.height, im.height - y))
    if box[2] > box[0] and box[3] > box[1]: im.alpha_composite(sprite, (max(0, x), max(0, y)), box)


def _sprites(p):
    """Everything that lands, as (frame, beat, sprite, x, y in the strip): cut out once, animated per frame."""
    out = []
    for f, k, a, b in hits(p):
        layer = Image.new('RGBA', (W, H_REEL), (0, 0, 0, 0))
        text = beats(p)[k] if k < len(beats(p)) else None
        _reel_text(layer, text, k if text is not None else 1, (a, b))
        box = layer.getbbox()
        if box: out.append((f, k, layer.crop(box), box[0], box[1] - OV_TOP))
    segs = plan(p); end = segs[-1]; per = period(p)
    layer = Image.new('RGBA', (W, H_REEL), (0, 0, 0, 0)); _follow(layer, p); box = layer.getbbox()
    late = round((end['beat'] + (1 if end['beats'] > 2 else 0.5)) * per * FPS)  # the follow line answers one beat after the tagline
    out.append((late, len(segs) - 1, layer.crop(box), box[0], box[1] - OV_TOP))
    return out


def frames(p):
    """Yield the reel's animated strip, one RGBA image per frame (W x OV_H, starting OV_TOP down the screen)."""
    segs = plan(p); n = len(segs); sprites = _sprites(p)
    for k, s in enumerate(segs):
        base = _reel_hud(p, k, n, done=False).crop((0, OV_TOP, W, OV_TOP + OV_H))
        mine = [list(x) + [False] for x in sprites if x[1] == k]
        x0, x1 = _segment(k, n)
        for f in range(s['frames']):
            g = s['frame'] + f
            for sp in mine:  # landed parts become part of the still base
                if not sp[5] and g - sp[0] >= len(SLAM): _stamp(base, sp[2], sp[3], sp[4]); sp[5] = True
            im = base.copy()
            ImageDraw.Draw(im).rectangle((x0, REEL_TOP - 40 - OV_TOP, x0 + (x1 - x0) * (f + 1) / s['frames'], REEL_TOP - 33 - OV_TOP), fill=LIME + (255,))
            for f0, _, sprite, x, y, landed in mine:
                age = g - f0
                if landed or age < 0: continue
                z = (SETTLE if k == 0 else SLAM)[age]
                big = sprite.resize((max(1, round(sprite.width * z)), max(1, round(sprite.height * z))), Image.BICUBIC)
                _stamp(im, big, x - (big.width - sprite.width) / 2, y - (big.height - sprite.height) / 2)
            yield im


def _camera(p):
    """FFmpeg expressions for the moving background, cut to the same grid as the text: on every cut the
    picture whips to another part of the photo and punches in, then drifts; it breathes on every beat
    of the music and shakes once under the hook. Returns (zoom, pan -1..1, cut times in seconds)."""
    segs = plan(p); per = period(p)
    look = [0.0, -0.8, 0.75, -0.4, 0.85, 0.1, -0.7]
    zoom, pan = [], []
    prev = 0.0
    for k, s in enumerate(segs):
        t0 = s['frame'] / FPS; d = s['frames'] / FPS; u = f'(t-{t0:.4f})'
        z0, z1 = (1.06, 1.15) if k % 2 == 0 else (1.19, 1.1)
        fx = look[k % len(look)]; drift = -0.14 if fx > 0 else 0.14
        zoom.append(f'{z0}+{(z1 - z0) / d:.5f}*{u}+0.05*exp(-9*{u})')
        pan.append(f'{fx}+{drift / d:.5f}*{u}' + (f'+{prev - fx:.4f}*exp(-20*{u})' if k else ''))
        prev = fx + drift
    def pick(exprs):
        out = exprs[-1]
        for k in range(len(segs) - 2, -1, -1): out = f"if(lt(t,{segs[k + 1]['frame'] / FPS - 0.001:.4f}),{exprs[k]},{out})"
        return out
    return pick(zoom) + f'+0.014*exp(-9*mod(t,{per:.5f}))', pick(pan), [s['frame'] / FPS for s in segs[1:]]


ZOOM_MAX = 1.28  # the background is prepared this much larger than the frame, so zooming in never upscales
ZOOM_MIN = 1.04  # ...and the camera never pulls back further than this
FLASH = (0.2, 0.11, 0.05)  # white flash on a cut: opacity on the cut's frame and the two after it


def reel(p, folder, photo=None):
    """Render the reel (silent; main lays the soundtrack under it): the moving background is computed by
    FFmpeg from one prepared image, the animated text strip is drawn here frame by frame and piped in."""
    if not shutil.which('ffmpeg'): raise RuntimeError('Install FFmpeg for Reels')
    folder.mkdir(parents=True, exist_ok=True)
    total = sum(s['frames'] for s in plan(p))
    # Background: graded, evenly darkened so every beat reads, wide enough to pan across a landscape photo.
    src = source(photo); hs = 2 * round(H_REEL * ZOOM_MAX / 2); cw = 2 * math.ceil(W * ZOOM_MAX / ZOOM_MIN / 2)
    ws = 2 * round(min(max(cw, src.width * hs / src.height), W * 2.6) / 2)
    bg = Image.blend(Image.new('RGB', (ws, hs), BG), grade(_fit(src, ws, hs)), 0.5 if photo is not None else 1.0)
    bg_path = folder / 'reel-bg.jpg'; bg.save(bg_path, quality=90)
    shade = Image.new('RGBA', (W, H_REEL), BG + (0,))  # still vignette over the moving picture: top and bottom sink into obsidian
    shade.putalpha(ImageChops.lighter(_shade(W, H_REEL, ((0, 170), (0.16, 60), (0.3, 30), (0.62, 60), (0.8, 170), (1, 225))), _vignette(W, H_REEL, 120)))
    shade_path = folder / 'reel-shade.png'; shade.save(shade_path)
    zoom, pan, cuts = _camera(p)
    shake = '7*sin(55*t)*exp(-5*t)'
    still = f'loop=loop=-1:size=1:start=0,setpts=N/{FPS}/TB'  # decode each still once, then repeat it
    flash = ','.join("drawbox=x=0:y=0:w=iw:h=ih:t=fill:color=white@{}:enable='{}'".format(
        a, '+'.join(f'between(t,{c + j / FPS - 0.004:.4f},{c + j / FPS + 0.004:.4f})' for c in cuts)) for j, a in enumerate(FLASH))
    graph = (f"[0:v]format=yuv420p,{still},crop={cw}:{hs}:x='(iw-{cw})/2*(1+max(-1,min(1,{pan})))':y=0,"
             f"scale=w='2*trunc(iw*({zoom})/{ZOOM_MAX}/2)':h='2*trunc(ih*({zoom})/{ZOOM_MAX}/2)':eval=frame:flags=bilinear[pic];"
             f"color=c=black:s={W}x{H_REEL}:r={FPS},format=yuv420p[base];"
             f"[base][pic]overlay=x='max(W-w,min(0,(W-w)/2+{shake}))':y='max(H-h,min(0,(H-h)/2+{shake}))':eval=frame:shortest=1:format=yuv420[cam];"
             f"[cam]{flash}[lit];[1:v]format=yuva420p,{still}[shade];[lit][shade]overlay=0:0:format=yuv420[dim];"
             f"[dim][2:v]overlay=0:{OV_TOP}:eof_action=repeat:format=yuv420,format=yuv420p[v]")
    video = folder / 'reel.mp4'; log = folder / 'reel-ffmpeg.log'
    with log.open('wb') as err:
        proc = subprocess.Popen(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', bg_path.name, '-i', shade_path.name,
                                 '-f', 'rawvideo', '-pix_fmt', 'rgba', '-s', f'{W}x{OV_H}', '-framerate', str(FPS), '-i', '-',
                                 '-filter_complex', graph, '-map', '[v]', '-frames:v', str(total),
                                 '-c:v', 'libx264', '-preset', 'superfast', '-crf', '19', '-threads', '2', '-pix_fmt', 'yuv420p', '-an',
                                 '-movflags', '+faststart', video.name], stdin=subprocess.PIPE, stderr=err, cwd=str(folder))
        try:
            for im in frames(p): proc.stdin.write(im.tobytes())
            proc.stdin.close()
        except (BrokenPipeError, OSError): pass  # FFmpeg stopped early: its own message below says why
        code = proc.wait()
    message = log.read_text(encoding='utf-8', errors='replace')[-600:]
    for f in (bg_path, shade_path, log): f.unlink(missing_ok=True)
    if code or not video.exists(): raise RuntimeError('FFmpeg could not render the reel: ' + message.strip())
    return video
