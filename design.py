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
- Narrated reels (voice.py supplies the voice and the time of every word): the narrator says the hook
  on frame 1 while it stands whole on screen, then concise editorial beats land as complete phrases
  at the narration's sentence turns. They add a visual takeaway instead of transcribing every spoken
  word; the picture still cuts on the music's beat, over 2-4 stock clips when footage was found.
  15-25 seconds.
Every text element stays inside Instagram's safe zones (the interface covers the reel's top,
bottom and right edge). Fonts are bundled (fonts/, SIL Open Font License) so the cloud runner
renders exactly what was designed; system fonts are only a fallback.
"""
from __future__ import annotations
import functools, logging, math, os, re, shutil, subprocess
from pathlib import Path
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parent
LOG = logging.getLogger('beyond-known')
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

# Phone safe zones for ONE master that plays as an Instagram Reel and as a YouTube Short. Meta's guidance:
# keep the top ~14% and bottom ~35% clear and the right edge free for the like/comment/share column.
# Google's own overlay for vertical video on YouTube (1080 x 1920: 288 px at the top, 672 at the bottom,
# 48 on the left, 192 on the right; https://services.google.com/fh/files/misc/universalsafezones-youtube.pdf)
# is tighter at the top and on the right, so text obeys both: x 76-888, y 290-1200. Only the thin progress
# bar sits above it (decoration: nothing is lost when a player covers it). The profile grid also shows
# only the middle 3:4 of a reel (y 240-1680), so the hook sits well inside that too.
REEL_TOP = 290        # Instagram's top bar ends at 250, YouTube's safe area starts at 288
REEL_TEXT_W = 812     # text ends at x=888: clear of Instagram's action column (x ~950+) and of the Shorts buttons (x 888+)
REEL_TEXT_TOP = REEL_TOP + 220
REEL_SAFE_BOTTOM = 1200  # caption, username and buttons cover the screen below this (Shorts: below 1248)
REEL_MID = 860        # beats centre here: the eye's resting point on a phone
FPS = 30
BEAT = 0.5            # seconds per musical beat when no track was analysed (120 BPM, the built-in bed's tempo)
END_CARD = 2.2        # seconds (rounded up to whole beats): time for payoff, follow prompt and a clean hold
MAX_SECONDS = 16.0
END_TEXT = 'The story goes **further.**'
REEL_FUNNEL_TEXT = 'DAILY BRIEF + EVERY SOURCE ON TELEGRAM'  # the reel also plays outside Instagram: no "link in bio" in its frames


def end_line():
    """The end card's follow button. The same video is posted as a Reel and as a Short, so it names no
    platform and no handle that exists on only one of them (REEL_END_LINE changes it)."""
    return (_env('REEL_END_LINE') or "Follow for what's beyond")[:34].upper()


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


def end_follow_delay_beats(end):
    """Reveal the follow button after the closing thought, with at least two beats to read it."""
    return min(2, max(1, end['beats'] - 2))


def plan(p):
    """The reel cut to the music: one entry per on-screen beat (the last is the end card) with its start
    and length in musical beats and in frames. Every entry starts exactly on a beat of the track and lasts
    a whole number of beats, so every cut lands on the music; frames come from the beat count, not from
    summed durations, so nothing drifts. A narrated reel is planned around its voice instead (_voiced_plan)."""
    if narration(p): return _voiced_plan(p)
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


# ---------------------------------------------------------------- narrated reel: the voice drives the timeline

CAPTION_LEAD = 0.05   # a caption word lands this long before the engine's word time: measured, the engine's times trail the audible onset by 30-70 ms, and a caption that is early reads as in sync while a late one never does
PAGE_WORDS = 4        # caption words on screen at once: big enough to read at a glance, short enough to follow the voice
PAGE_CHARS = 24
CUT_MIN, CUT_MAX = 1.1, 2.6  # seconds between background cuts under a voice: something changes every 1.5-3 s, never frantic, never static
STAT_MAX = 2          # stat cards per reel: a number set huge when it is spoken; more than two and none of them counts
ACTIVE_HOLD = 0.18    # the last word of a caption page stays lit this long after it has been said


SHORTS_MAX = 59.0     # the same file is a YouTube Short: always under 60 s, whatever REEL_MAX_SECONDS says


def max_seconds():
    """Longest reel a narration may make (REEL_MAX_SECONDS, default 30, never over SHORTS_MAX; music-only reels keep MAX_SECONDS)."""
    try: return float(min(SHORTS_MAX, max(MAX_SECONDS, float(_env('REEL_MAX_SECONDS', '30')))))
    except ValueError: return 30.0


def narration(p):
    """The reel's voice timing (p['reel_voice'], written by main after voice.synth), or None when there is no
    usable one: {'seconds', 'words': [[word, start, end, highlighted], ...]} with times in seconds from frame 1."""
    v = p.get('reel_voice') if isinstance(p, dict) else None
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)
    if not isinstance(v, dict) or not num(v.get('seconds')) or not isinstance(v.get('words'), list): return None
    w = v['words']
    if len(w) < 8 or not 3 <= v['seconds'] <= max_seconds() - END_CARD: return None
    if any(not (isinstance(x, (list, tuple)) and len(x) >= 4 and isinstance(x[0], str) and x[0].strip() and num(x[1]) and num(x[2]) and 0 <= x[1] <= x[2] <= v['seconds'] + 0.1) for x in w): return None
    if any(b[1] < a[1] for a, b in zip(w, w[1:])): return None
    return v


def _ends(word, marks='.!?'): return word.rstrip('"\')’”')[-1:] in marks


def _stat_words(words, first):
    """Which spoken words open a stat card: a number (not a year, not part of a name like 'Artemis 3') that
    is followed by what it counts in the same clause. The writer's highlighted numbers come first, then any
    figure of two digits or more; at most STAT_MAX, at least 3 s apart, never in the hook's sentence."""
    found = []
    for i in range(first, len(words) - 1):
        w = words[i][0]
        if not _is_number(w) or _ends(w, '.!?,;:'): continue
        named = re.fullmatch(r'\d{1,2}', w) and i > first and words[i - 1][0][:1].isupper() and not _ends(words[i - 1][0], '.!?') and words[i - 1][0].lower() not in OPENERS
        big = len(re.sub(r'\D', '', w)) >= 2 or words[i + 1][0].lower().rstrip('.,;:!?') in SCALE_WORDS
        if not named and (words[i][3] or big): found.append(i)
    out = []
    for i in sorted(found, key=lambda i: (not words[i][3], i)):
        if len(out) < STAT_MAX and all(abs(words[i][1] - words[j][1]) >= 3 for j in out): out.append(i)
    return set(out)


def pages(p):
    """The narrated reel's captions: [{'text', 'k', 'start', 'sentence', 'stat', 'hits': [(seconds, first word,
    end word)], 'ends': [seconds]}]. Page 1 is the cover's hook, whole on frame 1 while the narrator says the
    opening sentence. After it the script lands as it is spoken: a page holds one phrase of up to PAGE_WORDS
    words (never across a sentence end, a comma or a pause), each word lands at its own time and a
    highlighted phrase as one hit (the whole page as one hit when the word times are only estimated).
    'ends' is when each hit has been said. A page with 'stat' > 0 is a stat card: its first `stat` words are
    a number, set huge, and the rest is what it counts."""
    words = narration(p)['words']
    # Word times that were estimated (an engine that returns audio only, and no aligner) are right at the start of a phrase and
    # only roughly inside it (measured: median 0.1 s off, up to 0.4 s), so such a page lands whole, as one hit.
    loose = narration(p).get('timing') == 'estimated'
    first = next((i + 1 for i, w in enumerate(words) if _ends(w[0])), min(len(words), 9))
    if first > 14 or first >= len(words): first = min(len(words) - 1, 9)
    hook = hook_text(p)
    out = [{'text': hook, 'k': 0, 'start': 0.0, 'sentence': True, 'stat': 0, 'hits': [(0.0, 0, len(tokens(hook)))], 'ends': [words[first - 1][2]]}]
    stats = _stat_words(words, first)
    cur = []; fresh = True; stat = 0
    def flush():
        nonlocal cur, fresh, stat
        if not cur: return
        show = [re.sub(r'[.,;:]+$', '', w[0]) or w[0] for w in cur]  # captions carry no commas or full stops
        hits = []; ends = []
        for i, w in enumerate(cur):
            if i and (loose or (i != stat and ((w[3] and cur[i - 1][3]) or i < stat))): hits[-1] = (hits[-1][0], hits[-1][1], i + 1); ends[-1] = w[2]
            else: hits.append((max(0.0, w[1] - CAPTION_LEAD), i, i + 1)); ends.append(w[2])
        out.append({'text': ' '.join(f'**{t}**' if w[3] else t for t, w in zip(show, cur)), 'k': 1, 'start': hits[0][0], 'sentence': fresh, 'stat': stat, 'hits': hits, 'ends': ends})
        fresh = _ends(cur[-1][0]); cur = []; stat = 0
    for i, w in enumerate(words[first:], first):
        if i in stats:  # a number opens its own page: the figure, then what it counts
            flush(); stat = 2 if words[i + 1][0].lower().rstrip('.,;:!?') in SCALE_WORDS and not _ends(words[i + 1][0], '.!?,;:') and i + 2 < len(words) else 1
        elif cur:
            run = w[3] and cur[-1][3]  # a highlighted phrase stays on one page
            size = len(cur) >= PAGE_WORDS + (1 if _ends(w[0], '.!?,;:') else 0) or sum(len(x[0]) + 1 for x in cur) + len(w[0]) > PAGE_CHARS + (4 if run else 0) + (8 if _ends(w[0], '.!?,;:') else 0)  # a phrase's last word is not left alone on a page
            if (size and not (run and not stat)) or len(cur) >= PAGE_WORDS + 2 or (stat and len(cur) > stat and (len(cur) >= stat + 3 or (cur[0][3] and not w[3]))) or w[1] - cur[-1][2] > 0.3: flush()
        cur.append(w)
        if _ends(w[0], '.!?,;:'): flush()
    flush()
    return out


def display_pages(p):
    """Editorial supertitles for a narrated reel, timed to the story but not transcribed from it.

    Keep the hook on frame 1, then show each short, fact-checked reel beat as one complete thought.
    Distribute the remaining narration sentences across those beats so the words stay readable and
    the screen advances with the story. Older drafts without enough beats keep their transcript.
    """
    v = narration(p)
    if not v: return []
    copy = beats(p)
    if len(copy) < 2: return pages(p)
    words = v['words']
    sentences = []; start = 0
    for i, word in enumerate(words):
        if _ends(word[0]):
            sentences.append(words[start:i + 1]); start = i + 1
    if start < len(words): sentences.append(words[start:])
    rest = sentences[1:]
    count = len(copy) - 1
    if not rest or len(rest) < count: return pages(p)

    hook = hook_text(p)
    out = [{'text': hook, 'k': 0, 'start': 0.0, 'sentence': True, 'stat': 0,
            'hits': [(0.0, 0, len(tokens(hook)))], 'ends': [sentences[0][-1][2]]}]
    for j, text in enumerate(copy[1:]):
        a = (j * len(rest)) // count
        b = ((j + 1) * len(rest)) // count
        at = rest[a][0][1]
        out.append({'text': text, 'k': 1, 'start': max(0.0, at - CAPTION_LEAD),
                    'sentence': True, 'stat': 0,
                    'hits': [(max(0.0, at - CAPTION_LEAD), 0, len(tokens(text)))],
                    'ends': [rest[b - 1][-1][2]]})
    return out


def lit(p):
    """The active-word highlight of a narrated reel: [(first frame, end frame, page, first word, end word)],
    one entry per caption hit after the hook. A word lights up (lime) on the frame it is spoken and goes back
    to ivory when the next one lands, so exactly one stretch of a page is lit at a time; the last word of a
    page stays lit until it has been said (+ACTIVE_HOLD) or the next page takes over. With estimated word
    times nothing is lit: the page lands whole."""
    v = narration(p)
    if not v or v.get('timing') == 'estimated': return []
    pg = pages(p); out = []
    for n, g in enumerate(pg[1:], 1):
        f = [max(0, round(t * FPS)) for t, _, _ in g['hits']]
        nxt = max(0, round(pg[n + 1]['start'] * FPS)) if n + 1 < len(pg) else round((v['seconds'] + ACTIVE_HOLD) * FPS)
        for j, (t, a, b) in enumerate(g['hits']):
            off = f[j + 1] if j + 1 < len(f) else max(f[j] + len(SLAM), min(nxt, round((g['ends'][j] + ACTIVE_HOLD) * FPS)))
            out.append((f[j], max(f[j] + 1, off), n, a, b))
    return out


def _voiced_plan(p):
    """Background cuts of a narrated reel, in the same shape as plan(): the voice sets the length, the music
    sets the cuts. Each cut sits on the beat nearest a caption page's start (sentence starts first), CUT_MIN to
    CUT_MAX seconds apart; the end card starts on the first beat after the last word."""
    per = period(p); v = narration(p)
    lo = max(2, math.ceil(CUT_MIN / per - 0.01)); hi = max(lo + 1, int(CUT_MAX / per))
    end = max(lo, math.ceil((v['seconds'] + 0.1) / per - 0.05))
    marks = [0, end]
    for want in (True, False):
        for g in display_pages(p)[1:]:
            b = round((g['start'] + CAPTION_LEAD) / per)
            if g['sentence'] == want and all(abs(b - m) >= lo for m in marks): marks.append(b)
    marks.sort(); cuts = [0]
    for a, b in zip(marks, marks[1:]):  # a long phrase still gets a cut: split it evenly, on beats
        n = math.ceil((b - a) / hi)
        cuts += [a + round((b - a) * j / n) for j in range(1, n + 1)]
    tail = max(2, math.ceil(END_CARD / per - 0.2)); tail += tail % 2 if per < 0.45 else 0
    cuts.append(end + tail)
    out = []
    for a, b in zip(cuts, cuts[1:]):
        f0, f1 = round(a * per * FPS), round(b * per * FPS)
        out.append({'text': None, 'beat': a, 'beats': b - a, 'frame': f0, 'frames': f1 - f0, 'end': b == cuts[-1]})
    return out


def captions(p):
    """Caption timing of a narrated reel for checks and tests: [(seconds on screen, words shown)] per hit."""
    return [(round(max(0, round(t * FPS)) / FPS, 3), ' '.join(w for w, _ in tokens(g['text'])[a:b])) for g in pages(p) for t, a, b in g['hits']]


def _count_up(word, steps=7):
    """The figures a stat card runs through before it shows the spoken one: '2,000' -> ['286', '571', ...,
    '2,000']. Whole numbers of 10 or more only; the last entry is always the word itself."""
    m = re.fullmatch(r'(\D*)(\d[\d,]*)(\D*)', word)
    if not m or int(m.group(2).replace(',', '')) < 10: return [word]
    n = int(m.group(2).replace(',', '')); fmt = (lambda v: f'{v:,}') if ',' in m.group(2) else str
    return [m.group(1) + fmt(max(1, round(n * (1 - (1 - (j + 1) / steps) ** 2)))) + m.group(3) for j in range(steps - 1)] + [word]


def _stat_text(im, g, words=None, color=IVORY, value=None):
    """Draw a stat card (see pages): the number in lime as large as the text column allows, what it counts
    under it in ivory capitals. `words` limits drawing to the words (a, b) of the page, as in rich();
    `value` replaces the figure while it counts up (same size and place as the final one)."""
    toks = tokens(g['text']); n = g['stat']
    num = toks[0][0] + ('%' if n > 1 and toks[1][0].lower() == 'percent' else ' ' + toks[1][0] if n > 1 else '')
    label = ' '.join(w for w, _ in toks[n:])
    ghost = Image.new('RGBA', (8, 8)); kw = dict(face='display', upper=True, shadow=True)
    size = rich(ghost, f'**{num}**', M, 0, REEL_TEXT_W, 400, max_size=340, min_size=110, draw=False, **kw)[1]
    f = font(size, 'display'); top, bot = _caps(f); num_h = bot - top; gap = round(size * 0.16)
    lab_h = rich(ghost, label, M, 0, REEL_TEXT_W, 300, max_size=104, min_size=56, leading=1.3, draw=False, **kw)[0]
    y = min(max(REEL_TEXT_TOP, REEL_MID - (num_h + gap + lab_h) // 2), REEL_SAFE_BOTTOM - 16 - (num_h + gap + lab_h))
    a, b = words if words else (0, len(toks))
    if a < n: rich(im, f'**{value or num}**', M, y, REEL_TEXT_W, 400, max_size=size, min_size=size, **kw)
    if b > n: rich(im, label, M, y + num_h + gap, REEL_TEXT_W, 300, max_size=104, min_size=56, leading=1.3, color=color, words=(max(0, a - n), b - n), **kw)
    return y + num_h + gap + lab_h


HOOK_SETTLE = (1.1, 1.05, 1.022, 1.008)   # a narrated reel opens harder: the hook lands from 10% over and is still within four frames
SCAN = 7                                  # frames the lime scan line takes to cross the hook: the pattern break of the first quarter second


def _voiced_frames(p):
    """The animated strip of a narrated reel: editorial copy changes at sentence turns, the hook slams
    in on frame 1, one progress bar runs the whole length, and the extended end card lands a clear follow prompt."""
    segs = plan(p); total = sum(s['frames'] for s in segs); end = segs[-1]; per = period(p); step = 0.5 if per >= 0.44 else 1.0
    def cut(draw):
        layer = Image.new('RGBA', (W, H_REEL), (0, 0, 0, 0)); draw(layer); box = layer.getbbox()
        return (layer.crop(box), box[0], box[1] - OV_TOP) if box else None
    def sprite(f0, until, rest, act=None, pop=SLAM, centred=False, anim=None):
        return {'f0': f0, 'until': max(until, f0 + len(pop)), 'rest': rest, 'act': act or rest, 'pop': pop, 'centred': centred, 'anim': anim or [], 'done': False}
    pg = display_pages(p); glow = {}; screens = []
    for n, g in enumerate(pg):
        f0 = max(0, round(g['start'] * FPS))
        if f0 >= end['frame']: break
        mine = []
        for t, a, b in g['hits']:
            at = max(f0, round(t * FPS)); on, off = glow.get((n, a), (at, at))
            if g['stat']:
                rest = cut(lambda im: _stat_text(im, g, (a, b))); act = cut(lambda im: _stat_text(im, g, (a, b), LIME))
                run = [cut(lambda im, v=v: _stat_text(im, g, (a, b), value=v)) for v in _count_up(tokens(g['text'])[0][0])[:-1]] if a == 0 else []
                if rest: mine.append(sprite(at, off, rest, act, pop=(1.0,) * len(run) + SLAM if run else SLAM, anim=run))
            else:
                rest = cut(lambda im: _reel_text(im, g['text'], g['k'], (a, b)))
                act = cut(lambda im: _reel_text(im, g['text'], g['k'], (a, b), LIME)) if off > at else None
                if rest: mine.append(sprite(at, off, rest, act, pop=HOOK_SETTLE if g['k'] == 0 else SLAM, centred=g['k'] == 0))
        screens.append((f0, mine))
    card = [sprite(round((end['beat'] + j * step) * per * FPS), 0, c) for j, (a, b) in enumerate(parts(END_TEXT, int(end['beats'] * 0.5 / step) + 1))
            for c in [cut(lambda im: _reel_text(im, None, 1, (a, b)))] if c]
    card.append(sprite(round((end['beat'] + end_follow_delay_beats(end)) * per * FPS), 0,
                       cut(lambda im: _follow(im, p)), pop=END_POP))
    screens.append((end['frame'], card))
    hud = _reel_hud(p, 0, 1, done=False).crop((0, OV_TOP, W, OV_TOP + OV_H)); x0, x1 = _segment(0, 1)
    i = -1; base = mine = None
    for g in range(total):
        while i + 1 < len(screens) and g >= screens[i + 1][0]:
            i += 1; base = hud.copy(); mine = screens[i][1]
        for sp in mine:  # what has been said becomes part of the still base, in its resting colour
            if not sp['done'] and g >= sp['until']: _stamp(base, *sp['rest']); sp['done'] = True
        im = base.copy()
        ImageDraw.Draw(im).rectangle((x0, REEL_TOP - 40 - OV_TOP, x0 + (x1 - x0) * (g + 1) / total, REEL_TOP - 33 - OV_TOP), fill=LIME + (255,))
        for sp in mine:
            age = g - sp['f0']
            if sp['done'] or age < 0: continue
            img, x, y = sp['anim'][age] if age < len(sp['anim']) else sp['act']
            z = sp['pop'][age] if age < len(sp['pop']) else 1.0
            if z == 1.0: _stamp(im, img, x, y)
            else: _pop(im, img, x, y, z, sp['centred'])
        if 0 < g <= SCAN:  # one lime line sweeps down the hook while it settles
            y = round((REEL_TEXT_TOP - OV_TOP - 30) + (REEL_SAFE_BOTTOM - REEL_TEXT_TOP + 30) * (g / SCAN) ** 0.8)
            ImageDraw.Draw(im, 'RGBA').rectangle((M, y, M + REEL_TEXT_W - 1, y + 5), fill=LIME + (round(230 * (1 - g / (SCAN + 1))),))
        yield im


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


FOLLOW_H = 160  # room the end card keeps under its tagline for the follow button and optional Telegram pointer
END_POP = (0.84, 0.96, 1.12, 1.0, 1.0, 1.0)  # CTA snaps in, overshoots, and settles over 0.2 s


def _block(text, k):
    """Type setting of beat k (None = the end card), and where its block sits: centred on REEL_MID, inside the safe zone."""
    end = text is None; below = FOLLOW_H if end else 0
    kw = dict(face='display', max_size=200 if k == 0 else 176, min_size=70, style='box', leading=1.36, upper=True)
    box_h = REEL_SAFE_BOTTOM - REEL_TEXT_TOP - 16 - below
    size_h = rich(Image.new('RGBA', (8, 8)), END_TEXT if end else text, M, 0, REEL_TEXT_W, box_h, draw=False, **kw)[0]
    top = min(max(REEL_TEXT_TOP, REEL_MID - (size_h + below) // 2), REEL_SAFE_BOTTOM - 16 - below - size_h)
    return kw, box_h, top


def _reel_text(im, text, k, words=None, color=IVORY):
    kw, box_h, top = _block(text, k)
    return rich(im, END_TEXT if text is None else text, M, top, REEL_TEXT_W, box_h, shadow=True, words=words, color=color, **kw)[0]


def _reel_hud(p, k, n, done=True):
    """Transparent layer with what stays on screen: story-style progress segments, category, handle."""
    im = Image.new('RGBA', (W, H_REEL), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    for j in range(n):  # the viewer sees it is short
        x0, x1 = _segment(j, n)
        d.rectangle((x0, REEL_TOP - 40, x1, REEL_TOP - 33), fill=LIME + (255,) if j < k or (j == k and done) else (255, 255, 255, 90))
    chip(im, p.get('category', 'Science'), M, REEL_TOP + 10, size=26)
    watermark(im, (M + REEL_TEXT_W, REEL_TOP + 10 + 22), 26, 'rm')  # inside the column both players leave free
    return im


def _segment(j, n):
    seg_w = (REEL_TEXT_W - (n - 1) * 10) / n; x0 = M + j * (seg_w + 10)
    return x0, x0 + seg_w


def _follow(im, p=None):
    """The end card's follow button under its closing line; when the draft has the Telegram
    funnel, one small line pointing to the daily brief and its sources. Neither names a platform: the reel is
    also a YouTube Short."""
    y = _reel_text(Image.new('RGBA', (W, H_REEL)), None, 1); d = ImageDraw.Draw(im)
    f, line = fit_line(d, end_line(), REEL_TEXT_W - 40, 'display', 44, 30)
    tw = d.textlength(line, font=f)
    bw = min(REEL_TEXT_W, round(tw + 40))
    by = y + 22
    d.rounded_rectangle((M, by, M + bw, by + 64), radius=16, fill=LIME + (255,))
    d.text((M + 20, by + 32), line, font=f, fill=BG + (255,), anchor='lm')
    if ((p or {}).get('funnel') or {}).get('telegram'):
        f, line = fit_line(d, REEL_FUNNEL_TEXT, REEL_TEXT_W, 'mono', 28, 20)
        d.text((M, y + 112), line, font=f, fill=IVORY + (255,))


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


POP_L, POP_R = 48, M + REEL_TEXT_W         # a pop stays inside the column both players leave free, even for its one big frame
POP_BOTTOM = REEL_SAFE_BOTTOM - OV_TOP    # (strip coordinates, like every y below)


def pop_box(sprite_w, sprite_h, x, y, z, centred, ink=None):
    """Where a word lands while it pops (scale z). A landing word grows from its LEFT edge, into the empty space
    where the next word will appear, so it never covers the word before it ("THESETTINGS" for a frame); the
    hook, already whole on screen, settles around its centre. The pop never leaves the safe column: a word
    that ends its line lands with less of it, and one at the bottom is pushed up, not down. `ink` is the box of
    the letters inside the sprite (the rest is soft shadow, which may cross). Returns (x, y, w, h)."""
    l, t, r, b = ink or (0, 0, sprite_w, sprite_h)
    if z > 1:
        if centred:
            c = x + sprite_w / 2
            most = min((c - POP_L) / max(1e-6, sprite_w / 2 - l), (POP_R - c) / max(1e-6, r - sprite_w / 2))
        else: most = (POP_R - x) / max(1e-6, r)
        z = max(1.0, min(z, most))
    w, h = max(1, round(sprite_w * z)), max(1, round(sprite_h * z))
    by = y - (h - sprite_h) / 2
    if z > 1: by -= max(0.0, by + b * z - max(POP_BOTTOM, y + b))
    return (x - (w - sprite_w) / 2 if centred else x), by, w, h


def _ink(sprite):
    """The box of a sprite's letters and markers, without the fading edge of its shadow."""
    return sprite.getchannel('A').point(lambda a: 255 if a > 200 else 0).getbbox()


def _pop(im, sprite, x, y, z, centred):
    bx, by, w, h = pop_box(sprite.width, sprite.height, x, y, z, centred, _ink(sprite) if z > 1 else None)
    _stamp(im, sprite if (w, h) == sprite.size else sprite.resize((w, h), Image.BICUBIC), bx, by)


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
    late = round((end['beat'] + end_follow_delay_beats(end)) * per * FPS)  # follow prompt lands after the closing thought
    out.append((late, len(segs) - 1, layer.crop(box), box[0], box[1] - OV_TOP))
    return out


def frames(p):
    """Yield the reel's animated strip, one RGBA image per frame (W x OV_H, starting OV_TOP down the screen)."""
    if narration(p):
        yield from _voiced_frames(p); return
    segs = plan(p); n = len(segs); sprites = _sprites(p)
    for k, s in enumerate(segs):
        base = _reel_hud(p, k, n, done=False).crop((0, OV_TOP, W, OV_TOP + OV_H))
        mine = [list(x) + [False] for x in sprites if x[1] == k]
        end_follow = s['frame'] + round(end_follow_delay_beats(segs[-1]) * period(p) * FPS) if k == n - 1 else -1
        x0, x1 = _segment(k, n)
        for f in range(s['frames']):
            g = s['frame'] + f
            for sp in mine:  # landed parts become part of the still base
                pop = SETTLE if k == 0 else END_POP if sp[0] >= end_follow else SLAM
                if not sp[5] and g - sp[0] >= len(pop): _stamp(base, sp[2], sp[3], sp[4]); sp[5] = True
            im = base.copy()
            ImageDraw.Draw(im).rectangle((x0, REEL_TOP - 40 - OV_TOP, x0 + (x1 - x0) * (f + 1) / s['frames'], REEL_TOP - 33 - OV_TOP), fill=LIME + (255,))
            for f0, _, sprite, x, y, landed in mine:
                age = g - f0
                if landed or age < 0: continue
                pop = SETTLE if k == 0 else END_POP if f0 >= end_follow else SLAM
                _pop(im, sprite, x, y, pop[age], k == 0)
            yield im


def _camera(p):
    """FFmpeg expressions for the moving background, cut to the same grid as the text: on every cut the
    picture whips to another part of the photo and punches in, then drifts; it breathes on every beat
    of the music and shakes once under the hook. Returns (zoom, pan -1..1, cut times in seconds)."""
    segs = plan(p); per = period(p); voiced = bool(narration(p))
    look = [0.0, -0.8, 0.75, -0.4, 0.85, 0.1, -0.7]
    zoom, pan = [], []
    prev = 0.0
    for k, s in enumerate(segs):
        t0 = s['frame'] / FPS; d = s['frames'] / FPS; u = f'(t-{t0:.4f})'
        loop = voiced and s.get('end')  # the end card looks where the reel opened, so a replay starts on a match cut
        z0, z1 = (1.06, 1.15) if k % 2 == 0 or loop else (1.19, 1.1)
        fx = look[0 if loop else k % len(look)]; drift = -0.14 if fx > 0 else 0.14
        kick = '0.16*exp(-13*' if voiced and k == 0 else '0.05*exp(-9*'  # a narrated reel opens on a snap zoom-out: motion inside the first 0.3 s
        zoom.append(f'{z0}+{(z1 - z0) / d:.5f}*{u}+{kick}{u})')
        pan.append(f'{fx}+{drift / d:.5f}*{u}' + (f'+{prev - fx:.4f}*exp(-20*{u})' if k else ''))
        prev = fx + drift
    def pick(exprs):
        out = exprs[-1]
        for k in range(len(segs) - 2, -1, -1): out = f"if(lt(t,{segs[k + 1]['frame'] / FPS - 0.001:.4f}),{exprs[k]},{out})"
        return out
    zoom = pick(zoom) + f'+0.014*exp(-9*mod(t,{per:.5f}))'
    if voiced:  # punch in on the key words, never past what the prepared picture can show
        zoom = f"min({ZOOM_MAX},{zoom}" + ''.join(f'+{PUNCH}*gte(t,{t:.3f})*exp(-7*(t-{t:.3f}))' for t in punches(p)) + ')'
    return zoom, pick(pan), [s['frame'] / FPS for s in segs[1:]]


PUNCH = 0.045  # how far the camera jumps in on a key word (4.5%), easing back over about a third of a second


def punches(p):
    """Seconds at which the camera punches in under a marked phrase in a narrated beat.
    Aim at the spoken highlighted words, move away from cuts, and keep punches 1.2 s apart."""
    if not narration(p): return []
    v=narration(p);spoken=v['words'];pg=display_pages(p);cuts=[s['frame']/FPS for s in plan(p)[1:]];out=[]
    norm=lambda word:re.sub(r'[^a-z0-9]','',word.casefold())
    for i,g in enumerate(pg[1:],1):
        toks = tokens(g['text'])
        target=[norm(w) for w,marked in toks if marked and norm(w)]
        if not target: continue
        start=g['start']+CAPTION_LEAD
        end=min(g['ends'][0],pg[i+1]['start']+CAPTION_LEAD if i+1<len(pg) else g['ends'][0])
        if end-start<0.9: continue
        focus=[]
        for j in range(len(spoken)-len(target)+1):
            run=spoken[j:j+len(target)]
            if [norm(w[0]) for w in run]==target and run[0][1]>=start-0.15 and run[-1][2]<=end+0.15:
                focus.append((run[0][1]+run[-1][2])/2)
        candidates=focus+[start+(end-start)*0.5,start+0.7,start+1.0]
        safe=[t for t in candidates if start+0.35<=t<=end-0.35 and all(abs(t-c)>=0.45 for c in cuts)
              and all(abs(t-x)>=1.2 for x in out)]
        if safe:
            t=max(safe,key=lambda x:min((abs(x-c) for c in cuts),default=float('inf')))
            out.append(round(t,3))
    return out


def sentence_starts(p):
    """Seconds at which each sentence of the narration starts (the first is 0.0)."""
    words = narration(p)['words']
    return [0.0] + [round(words[i + 1][1], 3) for i, w in enumerate(words[:-1]) if _ends(w[0])]


def sfx_cues(p):
    """Where the narrated reel's sound effects go, [(seconds, kind)] for sfx.build: an impact under the hook
    on the first frame, a whoosh on the cuts that open a sentence (not on the cuts inside one, and at least
    2 s apart), a riser through the pause into the last sentence, a whoosh onto the end card, and a soft hit
    when its follow button lands. Decision points only; the on-screen edit uses editorial beats rather than transcript stat cards."""
    if not narration(p): return []
    segs = plan(p); cuts = [s['frame'] / FPS for s in segs[1:-1]]; starts = sentence_starts(p); per = period(p)
    out = [(0.0, 'impact')]
    reveal = starts[-1] if len(starts) > 2 and starts[-1] > 3 else None
    if reveal is not None: out.append((reveal, 'riser'))
    for c in cuts:
        if not any(abs(c - t) <= per / 2 + 0.12 for t in starts[1:]): continue
        if reveal is not None and abs(c - reveal) < 1.0: continue  # the riser owns that moment
        if all(abs(c - t) >= (0.5 if k == 'hit' else 2.0) for t, k in out if k != 'riser'): out.append((round(c, 3), 'whoosh'))
    out.append((round(segs[-1]['frame'] / FPS, 3), 'whoosh'))
    end = segs[-1]
    out.append((round(end['frame'] / FPS + end_follow_delay_beats(end) * per, 3), 'hit'))
    return sorted(out)


ZOOM_MAX = 1.28  # the background is prepared this much larger than the frame, so zooming in never upscales
ZOOM_MIN = 1.04  # ...and the camera never pulls back further than this
FLASH = (0.2, 0.11, 0.05)  # white flash on a cut: opacity on the cut's frame and the two after it


BG_SCALE = 0.75   # stock footage is prepared at this share of the still background's size: it moves, sits half-sunk in obsidian behind the text, and the 2-vCPU runner renders it in time
REEL_MAXRATE = '6M'  # moving footage would otherwise balloon the file past what Telegram's review message accepts (50 MB)


def _bg_size():
    hs = 2 * round(H_REEL * ZOOM_MAX / 2); cw = 2 * math.ceil(W * ZOOM_MAX / ZOOM_MIN / 2)
    return cw, hs


MAX_SHOTS = 6  # stock clips in one reel: one per sentence of the narration at most


def shots(p, clips):
    """Which clip is behind each cut of the reel: a list of clip indexes, one per plan() entry. A clip found
    for a sentence of the narration (its 'shot': the sentence numbers it was searched for) plays while that
    sentence is spoken, so the picture follows the words; a sentence without its own clip takes the next
    clip in turn, as do reels without a voice or without such clips. The end card returns to the first shot."""
    segs = plan(p); n = len(clips)
    if not narration(p) or not any(c.get('shot') for c in clips): return [k % n for k in range(len(segs))]
    starts = sentence_starts(p); out = []; spare = 0
    for k, s in enumerate(segs):
        if s.get('end'): out.append(out[0] if out else 0); continue
        t = s['frame'] / FPS + 0.25; sent = max(i for i, x in enumerate(starts) if x <= t or i == 0)
        mine = [i for i, c in enumerate(clips) if sent in (c.get('shot') or [])]
        if not mine:
            mine = [spare % n]; spare += 1
            if out and mine[0] == out[-1] and n > 1: mine = [spare % n]; spare += 1
        out.append(mine[0])
    return out


def footage(p, clips, folder):
    """Pre-scale the stock clips ONCE into the reel's moving background: one silent video, cut on the reel's
    own cuts (plan), clip after clip in turn (each returns later in the reel from where it stopped), cover-cropped
    to 9:16, graded like the photos and sunk halfway into obsidian so every caption reads. `clips` is
    [{'path', 'seconds'}]. Returns the file, or None when FFmpeg cannot make it (the reel then uses the still)."""
    clips = [c for c in clips or [] if c.get('path') and Path(c['path']).exists() and float(c.get('seconds') or 0) >= 1][:MAX_SHOTS]
    if not clips or not shutil.which('ffmpeg'): return None
    cw, hs = _bg_size(); pw, ph = 2 * round(cw * BG_SCALE / 2), 2 * round(hs * BG_SCALE / 2)
    segs = plan(p); used = [0.0] * len(clips); args = []; chains = []; order = shots(p, clips); last = None
    for k, s in enumerate(segs):
        i = order[k]; d = s['frames'] / FPS; length = float(clips[i]['seconds'])
        if narration(p) and s.get('end'): used[i] = 0.0  # the end card sits on the reel's opening shot: a replay starts on a match cut
        elif i == last and used[i] + d + 1.0 <= length - 0.1: used[i] += 1.0  # the same clip across a cut: jump ahead, so the cut still shows
        if used[i] + d > length - 0.1: used[i] = 0.0  # the clip ran out: start it again
        last = i
        args += (['-stream_loop', '-1'] if d > length - 0.1 else []) + ['-ss', f'{used[i]:.3f}', '-t', f'{d + 0.5:.3f}', '-i', str(clips[i]['path'])]
        used[i] += d
        chains.append(f"[{k}:v]fps={FPS},scale={pw}:{ph}:force_original_aspect_ratio=increase:flags=bilinear,crop={pw}:{ph},setsar=1,format=yuv420p,"
                      f"tpad=stop=-1:stop_mode=clone,trim=end_frame={s['frames']},setpts=PTS-STARTPTS[s{k}]")
    # The house grade (design.grade) and the 50% blend with the background colour, in YUV so it costs almost nothing.
    look = 'eq=contrast=1.1:saturation=1.14,lutyuv=y=val*0.5+14:u=(val-128)*0.5+129:v=(val-128)*0.5+127'
    graph = ';'.join(chains) + ';' + ''.join(f'[s{k}]' for k in range(len(segs))) + f'concat=n={len(segs)}:v=1:a=0,{look}[v]'
    out = Path(folder) / 'reel-footage.mp4'
    try:
        subprocess.run(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', *args, '-filter_complex', graph, '-map', '[v]', '-frames:v', str(sum(s['frames'] for s in segs)),
                        '-c:v', 'libx264', '-preset', 'ultrafast', '-crf', '16', '-g', '15', '-threads', '2', '-pix_fmt', 'yuv420p', '-an', str(out)],
                       check=True, capture_output=True, timeout=240)
        return out
    except (subprocess.SubprocessError, OSError) as e:
        LOG.warning('Stock footage could not be prepared (%s); the reel uses the still photo', (getattr(e, 'stderr', b'') or b'').decode('utf-8', 'replace').strip()[-200:] or type(e).__name__)
        out.unlink(missing_ok=True); return None


def reel(p, folder, photo=None, moving=None):
    """Render the reel (silent; main lays the soundtrack under it): the moving background is computed by
    FFmpeg from one prepared image, the animated text strip is drawn here frame by frame and piped in.
    `moving` is footage()'s video: it replaces the still (cuts instead of whips, same punch, flash and shade)."""
    if not shutil.which('ffmpeg'): raise RuntimeError('Install FFmpeg for Reels')
    folder.mkdir(parents=True, exist_ok=True)
    if moving is not None:
        try: return _render(p, folder, photo, Path(moving))
        except RuntimeError as e: LOG.warning('Reel with stock footage failed (%s); rendering it over the still photo', str(e)[-200:])
    return _render(p, folder, photo, None)


def _render(p, folder, photo, moving):
    total = sum(s['frames'] for s in plan(p))
    # Background: graded, evenly darkened so every beat reads, wide enough to pan across a landscape photo.
    src = source(photo); cw, hs = _bg_size(); full = ZOOM_MAX
    if moving is None and narration(p):  # a narrated reel is twice as long: its still is prepared smaller too, so the 2-vCPU runner keeps its pace
        cw, hs, full = 2 * round(cw * BG_SCALE / 2), 2 * round(hs * BG_SCALE / 2), ZOOM_MAX * BG_SCALE
    ws = 2 * round(min(max(cw, src.width * hs / src.height), W * 2.6 * full / ZOOM_MAX) / 2)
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
             f"scale=w='2*trunc(iw*({zoom})/{full}/2)':h='2*trunc(ih*({zoom})/{full}/2)':eval=frame:flags=bilinear[pic];"
             f"color=c=black:s={W}x{H_REEL}:r={FPS},format=yuv420p[base];"
             f"[base][pic]overlay=x='max(W-w,min(0,(W-w)/2+{shake}))':y='max(H-h,min(0,(H-h)/2+{shake}))':eval=frame:shortest=1:format=yuv420[cam];"
             f"[cam]{flash}[lit];[1:v]format=yuva420p,{still}[shade];[lit][shade]overlay=0:0:format=yuv420[dim];"
             f"[dim][2:v]overlay=0:{OV_TOP}:eof_action=repeat:format=yuv420,format=yuv420p[v]")
    if moving is not None:  # the prepared footage is already cropped, graded and cut: it only needs the camera's punch
        graph = (f"[0:v]format=yuv420p,scale=w='2*trunc(iw*({zoom})/{ZOOM_MAX * BG_SCALE}/2)':h='2*trunc(ih*({zoom})/{ZOOM_MAX * BG_SCALE}/2)':eval=frame:flags=bilinear[pic];"
                 + graph.split('[pic];', 1)[1])
    video = folder / 'reel.mp4'; log = folder / 'reel-ffmpeg.log'
    with log.open('wb') as err:
        proc = subprocess.Popen(['ffmpeg', '-hide_banner', '-loglevel', 'error', '-y', '-i', bg_path.name if moving is None else str(moving.resolve()), '-i', shade_path.name,
                                 '-f', 'rawvideo', '-pix_fmt', 'rgba', '-s', f'{W}x{OV_H}', '-framerate', str(FPS), '-i', '-',
                                 '-filter_complex', graph, '-map', '[v]', '-frames:v', str(total),
                                 '-c:v', 'libx264', '-preset', 'superfast', '-crf', '19', *([] if moving is None else ['-maxrate', REEL_MAXRATE, '-bufsize', '12M']), '-threads', '2', '-pix_fmt', 'yuv420p', '-an',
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
