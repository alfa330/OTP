"""Картинка сцены на кадре: слайд, снимок экрана в окне macOS, страница PDF — в стиле портала iCORE.

Стиль — из скилла video (assets/scene/base.css): мягкий фон экрана входа портала (голубой → сиреневый),
шрифт Apple (на Windows — Segoe UI), заголовок #0f172a, подзаголовок #475569, акцент индиго #4f46e5,
кольцо подсветки синее #2563eb с мягким ореолом. Цвет только со смыслом, без украшений.

Каждая картинка — холст во весь кадр плюс «окно содержимого»: где на холсте лежит исходная картинка и
какого она размера. По нему прямоугольники подсветки и приближения, заданные в пикселях исходного
снимка или долями (0…1), переводятся в координаты кадра.
"""
import functools
import os
import platform

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

INK = (15, 23, 42)
SUB = (71, 85, 105)
BODY = (30, 41, 59)
ACCENT = (79, 70, 229)
PLATE = (67, 56, 202)
BLUE = (37, 99, 235)
WINDOW_BAR = (245, 245, 247)
DOTS = ((255, 95, 87), (254, 188, 46), (40, 200, 64))
IMAGE_TYPES = ('.png', '.jpg', '.jpeg', '.webp', '.bmp', '.gif', '.tif', '.tiff')


class VisualError(ValueError):
    pass


# ── шрифты ───────────────────────────────────────────────────────────────────
_MAC_SF = '/System/Library/Fonts/SFNS.ttf'
_WIN_FONTS = os.path.join(os.environ.get('WINDIR', r'C:\Windows'), 'Fonts')
_WIN_BY_WEIGHT = ((900, 'seguibl.ttf'), (700, 'segoeuib.ttf'), (600, 'seguisb.ttf'), (400, 'segoeui.ttf'))
_LINUX = {400: ('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',),
          700: ('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf',)}


@functools.lru_cache(maxsize=64)
def font(weight, size):
    size = max(8, int(round(size)))
    if platform.system() == 'Darwin' and os.path.exists(_MAC_SF):
        try:
            face = ImageFont.truetype(_MAC_SF, size)
            axes = face.get_variation_axes()
            values = []
            for axis in axes:
                name = axis['name'].decode() if isinstance(axis['name'], bytes) else str(axis['name'])
                if name == 'Weight':
                    values.append(max(axis['minimum'], min(axis['maximum'], weight)))
                elif name == 'Optical Size':
                    values.append(max(axis['minimum'], min(axis['maximum'], size * 0.75)))
                else:
                    values.append(axis['default'])
            face.set_variation_by_axes(values)
            return face
        except Exception:  # noqa: BLE001 — старый FreeType без вариаций: обычные файлы ниже
            pass
    if os.name == 'nt':
        for min_weight, name in _WIN_BY_WEIGHT:
            path = os.path.join(_WIN_FONTS, name)
            if weight >= min_weight and os.path.exists(path):
                return ImageFont.truetype(path, size)
    candidates = []
    if platform.system() == 'Darwin':
        candidates += ['/System/Library/Fonts/Supplemental/Arial Bold.ttf' if weight >= 600 else
                       '/System/Library/Fonts/Supplemental/Arial.ttf']
    candidates += list(_LINUX[700] if weight >= 600 else _LINUX[400])
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)


def wrap(text, face, width):
    """Перенос по словам под ширину (абзацы — по переводу строки)."""
    lines = []
    for paragraph in str(text or '').split('\n'):
        words = paragraph.split()
        if not words:
            lines.append('')
            continue
        line = words[0]
        for word in words[1:]:
            probe = f'{line} {word}'
            if face.getlength(probe) <= width:
                line = probe
            else:
                lines.append(line)
                line = word
        lines.append(line)
    return lines


def fit_font(text, weight, size, width, max_lines, min_size):
    """Самый крупный кегль не больше size, при котором текст влезает в max_lines строк."""
    size = float(size)
    while True:
        face = font(weight, size)
        lines = wrap(text, face, width)
        if len(lines) <= max_lines or size <= min_size:
            return face, lines
        size *= 0.92


# ── фон ──────────────────────────────────────────────────────────────────────
@functools.lru_cache(maxsize=4)
def background(width, height):
    """Фон экрана входа портала: диагональ #e8efff → #eef0fb → #f4eefc и два мягких пятна."""
    u = min(width, height) / 1080.0
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float32)
    t = np.clip((xs / max(width - 1, 1) + ys / max(height - 1, 1)) / 2.0, 0, 1)[..., None]
    c0, c1, c2 = (np.array(c, np.float32) for c in ((232, 239, 255), (238, 240, 251), (244, 238, 252)))
    img = np.where(t < 0.55, c0 + (c1 - c0) * (t / 0.55), c1 + (c2 - c1) * ((t - 0.55) / 0.45))
    for cx, cy, rx, ry, color, reach in ((0.12, 0.08, 1200, 900, (227, 235, 255), 0.60),
                                         (0.92, 0.94, 1100, 900, (241, 230, 255), 0.62)):
        d = np.sqrt(((xs - cx * width) / (rx * u)) ** 2 + ((ys - cy * height) / (ry * u)) ** 2)
        a = np.clip(1 - d / reach, 0, 1)
        a = (a * a * (3 - 2 * a))[..., None]          # плавный край пятна, без видимой границы
        img = img * (1 - a) + np.array(color, np.float32) * a
    # Перепад цвета на весь кадр — пара единиц: без лёгкого шума 8 бит и сжатие видео дают полосы-кольца.
    img += np.random.default_rng(7).uniform(-0.7, 0.7, img.shape).astype(np.float32)
    return Image.fromarray(np.clip(np.rint(img), 0, 255).astype(np.uint8), 'RGB')


# ── холст сцены ──────────────────────────────────────────────────────────────
class Visual:
    """Холст во весь кадр и где на нём исходная картинка: box (x, y, w, h) и размер исходника."""

    def __init__(self, image, box, source_size, kind):
        self.image = image
        self.box = box
        self.source_size = source_size
        self.kind = kind

    def to_canvas(self, rect):
        """[x, y, w, h] в пикселях исходника или долях (все ≤ 1) → прямоугольник на холсте."""
        if not isinstance(rect, (list, tuple)) or len(rect) != 4:
            raise VisualError('прямоугольник — [x, y, ширина, высота]')
        x, y, w, h = (float(v) for v in rect)
        sw, sh = self.source_size
        if max(abs(x), abs(y), abs(w), abs(h)) <= 1.0:
            x, y, w, h = x * sw, y * sh, w * sw, h * sh
        bx, by, bw, bh = self.box
        k = bw / sw
        return (bx + x * k, by + y * k, w * k, h * k)


def _rounded_mask(size, radius, scale=4):
    w, h = size
    big = Image.new('L', (w * scale, h * scale), 0)
    ImageDraw.Draw(big).rounded_rectangle((0, 0, w * scale - 1, h * scale - 1), radius=radius * scale, fill=255)
    return big.resize((w, h), Image.LANCZOS)


def _shadow(canvas, box, radius, u, strength=0.30, blur=34, dy=26):
    x, y, w, h = (int(round(v)) for v in box)
    pad = int(blur * u * 3)
    layer = Image.new('L', (w + pad * 2, h + pad * 2), 0)
    ImageDraw.Draw(layer).rounded_rectangle((pad, pad, pad + w, pad + h), radius=radius, fill=int(255 * strength))
    layer = layer.filter(ImageFilter.GaussianBlur(blur * u))
    dark = Image.new('RGB', layer.size, (30, 41, 80))
    canvas.paste(dark, (x - pad, y - pad + int(dy * u)), layer)


def load_image(path):
    path = os.path.expanduser(str(path or ''))
    if not os.path.isfile(path):
        raise VisualError(f'нет файла {path}')
    if not path.lower().endswith(IMAGE_TYPES):
        raise VisualError(f'не картинка: {path} (PNG, JPG, WebP)')
    with Image.open(path) as img:
        img.load()
        if img.mode in ('RGBA', 'LA', 'P'):
            rgba = img.convert('RGBA')
            flat = Image.new('RGB', rgba.size, (255, 255, 255))
            flat.paste(rgba, mask=rgba.split()[-1])
            return flat
        return img.convert('RGB')


def pdf_page(path, page, width, height):
    """Страница PDF (с 1) картинкой под размер кадра."""
    path = os.path.expanduser(str(path or ''))
    if not os.path.isfile(path):
        raise VisualError(f'нет файла {path}')
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(path)
    try:
        if not 1 <= int(page) <= len(doc):
            raise VisualError(f'в {os.path.basename(path)} страниц {len(doc)}, а нужна {page}')
        pg = doc[int(page) - 1]
        pw, ph = pg.get_size()
        scale = min(width / pw, height / ph) * 1.0
        return pg.render(scale=max(scale, 0.5)).to_pil().convert('RGB')
    finally:
        doc.close()


def place_image(source, size, frame='window', title=''):
    """Картинка на холсте: в окне macOS (по умолчанию), просто по центру (plain) или во весь кадр (full)."""
    width, height = size
    u = min(width, height) / 1080.0
    canvas = background(width, height).copy()
    sw, sh = source.size
    if frame == 'full':
        k = max(width / sw, height / sh)
        scaled = source.resize((max(1, round(sw * k)), max(1, round(sh * k))), Image.LANCZOS)
        ox, oy = (scaled.width - width) // 2, (scaled.height - height) // 2
        canvas.paste(scaled.crop((ox, oy, ox + width, oy + height)), (0, 0))
        return Visual(canvas, (-ox, -oy, scaled.width, scaled.height), (sw, sh), 'image')
    if frame == 'plain':
        k = min(width * 0.94 / sw, height * 0.92 / sh)
        w, h = round(sw * k), round(sh * k)
        x, y = (width - w) // 2, (height - h) // 2
        radius = int(12 * u)
        _shadow(canvas, (x, y, w, h), radius, u, strength=0.22, blur=26, dy=18)
        canvas.paste(source.resize((w, h), Image.LANCZOS), (x, y), _rounded_mask((w, h), radius))
        return Visual(canvas, (x, y, w, h), (sw, sh), 'image')
    if frame == 'slide':
        k = min(width / sw, height / sh)
        w, h = round(sw * k), round(sh * k)
        x, y = (width - w) // 2, (height - h) // 2
        canvas.paste(source.resize((w, h), Image.LANCZOS), (x, y))
        return Visual(canvas, (x, y, w, h), (sw, sh), 'image')
    if frame != 'window':
        raise VisualError('frame — window, plain, full или slide')
    bar = int(round(40 * u))
    k = min(width * 0.90 / sw, (height * 0.88 - bar) / sh)
    w, h = round(sw * k), round(sh * k)
    x, y = (width - w) // 2, (height - h - bar) // 2
    radius = int(round(14 * u))
    _shadow(canvas, (x, y, w, h + bar), radius, u)
    window = Image.new('RGB', (w, h + bar), (255, 255, 255))
    draw = ImageDraw.Draw(window)
    draw.rectangle((0, 0, w, bar), fill=WINDOW_BAR)
    draw.line((0, bar - 1, w, bar - 1), fill=(226, 229, 235), width=max(1, int(u)))
    dot = int(round(12 * u))
    for i, color in enumerate(DOTS):
        cx = int(round(16 * u)) + i * int(round(20 * u))
        cy = (bar - dot) // 2
        draw.ellipse((cx, cy, cx + dot, cy + dot), fill=color)
    if title:
        face = font(500, 15 * u)
        text = title if face.getlength(title) < w * 0.6 else title[:60] + '…'
        draw.text((w / 2, bar / 2), text, font=face, fill=(107, 114, 128), anchor='mm')
    window.paste(source.resize((w, h), Image.LANCZOS), (0, bar))
    canvas.paste(window, (x, y), _rounded_mask(window.size, radius))
    return Visual(canvas, (x, y + bar, w, h), (sw, sh), 'image')


def slide(size, title='', subtitle='', bullets=None, kicker='', plate=''):
    """Слайд-заставка: без пунктов — по центру (как заставки роликов портала), с пунктами — слева."""
    width, height = size
    u = min(width, height) / 1080.0
    canvas = background(width, height).copy()
    draw = ImageDraw.Draw(canvas)
    bullets = [str(b).strip() for b in (bullets or []) if str(b).strip()]
    portrait = height > width
    if not bullets:
        block_w = width * (0.84 if portrait else 0.80)
        parts = []
        if plate:
            parts.append(('plate', font(800, 40 * u), [plate]))
        if kicker:
            parts.append(('kicker', font(700, 22 * u), [kicker.upper()]))
        if title:
            face, lines = fit_font(title, 800, 74 * u, block_w, 4 if portrait else 3, 40 * u)
            parts.append(('title', face, lines))
        if subtitle:
            face, lines = fit_font(subtitle, 500, 32 * u, block_w, 5, 22 * u)
            parts.append(('sub', face, lines))
        gaps = {'plate': 34 * u, 'kicker': 24 * u, 'title': 24 * u, 'sub': 0}
        heights = []
        for kind, face, lines in parts:
            line_h = face.size * (1.08 if kind == 'title' else 1.38)
            heights.append(line_h * len(lines) + (20 * u if kind == 'plate' else 0))
        total = sum(heights) + sum(gaps[k] for k, _f, _l in parts[:-1])
        y = (height - total) / 2
        for (kind, face, lines), h in zip(parts, heights):
            if kind == 'plate':
                text_w = face.getlength(lines[0])
                pw, ph = text_w + 36 * u, face.size + 20 * u
                px = (width - pw) / 2
                draw.rounded_rectangle((px, y, px + pw, y + ph), radius=16 * u, fill=PLATE)
                draw.text((width / 2, y + ph / 2), lines[0], font=face, fill=(255, 255, 255), anchor='mm')
            else:
                color = {'kicker': ACCENT, 'title': INK, 'sub': SUB}[kind]
                line_h = face.size * (1.08 if kind == 'title' else 1.38)
                for i, line in enumerate(lines):
                    if kind == 'kicker':
                        _tracked(draw, width / 2, y + line_h * i + line_h / 2, line, face, color, 0.16)
                    else:
                        draw.text((width / 2, y + line_h * i + line_h / 2), line, font=face, fill=color, anchor='mm')
            y += h + gaps[kind]
        return Visual(canvas, (0, 0, width, height), (width, height), 'slide')

    left = width * (0.09 if portrait else 0.11)
    block_w = width - left * 2
    # Сначала меряем всё, потом ставим блок по центру высоты (чуть выше середины — как у заставок).
    head = []
    if kicker:
        face = font(700, 22 * u)
        head.append(('kicker', face, [kicker.upper()], face.size + 22 * u))
    if title:
        face, lines = fit_font(title, 800, 60 * u, block_w, 2, 36 * u)
        head.append(('title', face, lines, face.size * 1.12 * len(lines) + 18 * u))
    if subtitle:
        face, lines = fit_font(subtitle, 500, 30 * u, block_w, 3, 22 * u)
        head.append(('sub', face, lines, face.size * 1.38 * len(lines) + 12 * u))
    head_h = sum(item[3] for item in head) + (22 * u if head else 0)
    room = height * 0.80 - head_h
    size_b = 38 * u
    while True:
        face_b = font(500, size_b)
        wrapped = [wrap(item, face_b, block_w - 44 * u) for item in bullets]
        list_h = sum(len(w) * face_b.size * 1.32 + 22 * u for w in wrapped) - 22 * u
        if list_h <= room or size_b <= 24 * u:
            break
        size_b *= 0.92
    y = max(height * 0.08, (height - head_h - list_h) / 2 * 0.92)
    for kind, face, lines, block_h in head:
        if kind == 'kicker':
            _tracked(draw, left, y + face.size / 2, lines[0], face, ACCENT, 0.16, anchor='lm')
        else:
            step = face.size * (1.12 if kind == 'title' else 1.38)
            for i, line in enumerate(lines):
                draw.text((left, y + step * i), line, font=face, fill=INK if kind == 'title' else SUB)
        y += block_h
    if head:
        y += 22 * u
    for lines in wrapped:
        dot_r = face_b.size * 0.17
        cy = y + face_b.size * 0.66
        draw.ellipse((left + 4 * u, cy - dot_r, left + 4 * u + dot_r * 2, cy + dot_r), fill=BLUE)
        for line in lines:
            draw.text((left + 44 * u, y), line, font=face_b, fill=BODY)
            y += face_b.size * 1.32
        y += 22 * u
    return Visual(canvas, (0, 0, width, height), (width, height), 'slide')


def _tracked(draw, x, y, text, face, fill, tracking, anchor='mm'):
    """Текст с разрядкой (у надписи-рубрики .16em)."""
    gap = face.size * tracking
    widths = [face.getlength(ch) for ch in text]
    total = sum(widths) + gap * max(0, len(text) - 1)
    cx = x - total / 2 if anchor == 'mm' else x
    for ch, w in zip(text, widths):
        draw.text((cx, y), ch, font=face, fill=fill, anchor='lm')
        cx += w + gap


def build(spec, size, title_fallback=''):
    """Описание картинки сцены → Visual."""
    kind = str(spec.get('type') or 'slide')
    if kind == 'slide':
        return slide(size, title=spec.get('title') or ('' if spec.get('bullets') else title_fallback),
                     subtitle=spec.get('subtitle') or '', bullets=spec.get('bullets'),
                     kicker=spec.get('kicker') or '', plate=spec.get('plate') or '')
    if kind == 'image':
        return place_image(load_image(spec.get('path')), size, frame=spec.get('frame') or 'window',
                           title=spec.get('window_title') or '')
    if kind == 'pdf':
        width, height = size
        page = pdf_page(spec.get('path'), spec.get('page') or 1, width, height)
        return place_image(page, size, frame=spec.get('frame') or 'slide')
    raise VisualError(f'неизвестный вид картинки «{kind}» — slide, image или pdf')


# ── кольцо подсветки и подпись ───────────────────────────────────────────────
@functools.lru_cache(maxsize=256)
def ring_sprite(w, h, u100):
    """Кольцо «вот это» в стиле .fx-ring: синяя рамка 4u, мягкий ореол. Возвращает RGBA и отступ."""
    u = u100 / 100.0
    pad = int(round(34 * u))
    W, H = w + pad * 2, h + pad * 2
    scale = 3
    glow = Image.new('L', (W, H), 0)
    ImageDraw.Draw(glow).rounded_rectangle((pad, pad, pad + w, pad + h), radius=int(16 * u),
                                           outline=150, width=max(2, int(10 * u)))
    glow = glow.filter(ImageFilter.GaussianBlur(13 * u))
    big = Image.new('L', (W * scale, H * scale), 0)
    d = ImageDraw.Draw(big)
    r = 16 * u * scale
    d.rounded_rectangle((pad * scale - 6 * u * scale, pad * scale - 6 * u * scale,
                         (pad + w) * scale + 6 * u * scale, (pad + h) * scale + 6 * u * scale),
                        radius=r + 6 * u * scale, outline=41, width=int(6 * u * scale))
    d.rounded_rectangle((pad * scale, pad * scale, (pad + w) * scale, (pad + h) * scale), radius=r,
                        outline=255, width=max(scale, int(4 * u * scale)))
    sharp = big.resize((W, H), Image.LANCZOS)
    alpha = Image.fromarray(np.maximum(np.asarray(sharp), (np.asarray(glow) * 0.42).astype(np.uint8)))
    sprite = Image.new('RGBA', (W, H), BLUE + (0,))
    sprite.putalpha(alpha)
    return sprite, pad


def caption_sprite(text, width, u100):
    """Подпись внизу кадра — тёмная плашка .caption (только если включены подписи)."""
    u = u100 / 100.0
    face, lines = fit_font(text, 600, 30 * u, width * 0.80, 2, 22 * u)
    line_h = face.size * 1.3
    text_w = max(face.getlength(line) for line in lines)
    pw, ph = int(text_w + 60 * u), int(line_h * len(lines) + 32 * u)
    scale = 2
    mask = Image.new('L', (pw * scale, ph * scale), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, pw * scale - 1, ph * scale - 1), radius=20 * u * scale, fill=214)
    mask = mask.resize((pw, ph), Image.LANCZOS)
    sprite = Image.new('RGBA', (pw, ph), INK + (0,))
    sprite.putalpha(mask)
    draw = ImageDraw.Draw(sprite)
    for i, line in enumerate(lines):
        draw.text((pw / 2, 16 * u + line_h * i + line_h / 2), line, font=face, fill=(255, 255, 255, 255), anchor='mm')
    return sprite
