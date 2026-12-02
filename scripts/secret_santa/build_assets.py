"""Выгрузка Blender -> сайт: модель и картинки «Тайного Санты».

    python3 scripts/secret_santa/build_assets.py <папка с выгрузкой> [корень репозитория]

GLB конверта ложится в public/models/secret-santa/ (его грузит santaScene.js тем
же путём, что машину тренажёра вики — от BASE_URL), картинки — WebP в
src/components/secret_santa/assets/: оформление раздела (ёлки, табличка,
подарки, олень, остролист, шапка) и заглушки 3D для компьютеров без WebGL —
конверт и разноцветный хоровод.
Картинки режутся по альфе. Берётся только то, что есть в папке: перерендер
одной модели не требует остальных.

Две доработки поверх рендера — то, чего Cycles сам не даёт:
  * свечение огоньков и звезды ёлки (яркое размывается и ложится поверх);
  * надпись на табличке «Давай подарим настроение!» — почерком Bradley Hand
    (системный шрифт macOS с кириллицей), по углам доски из sign.json, с той же
    перспективой, что у доски.
"""
import json
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

SRC = Path(sys.argv[1])
ROOT = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(__file__).resolve().parents[2]
MODELS = ROOT / 'public' / 'models' / 'secret-santa'
ASSETS = ROOT / 'src' / 'components' / 'secret_santa' / 'assets'
TMP = SRC / '_webp_tmp'
SIGN_FONT = '/System/Library/Fonts/Supplemental/Bradley Hand Bold.ttf'
SIGN_TEXT = ['Давай', 'подарим', 'настроение!']

# Имя картинки → ширина на сайте в CSS-пикселях ×2 (экраны с плотностью 2).
PICTURES = {
    'envelope': 640,
    'hat': 200,              # шапка Санты на заголовке
    'bigtree': 760,          # пышная ёлка справа
    'fir': 260,              # ёлочки на холмах фона
    'sign': 520,             # табличка «Давай подарим настроение!»
    'presents-left': 360,    # подарки у нижних углов карточки и на снегу
    'presents-right': 360,
    'reindeer': 260,         # олень — аватар получателя без фото
    'holly': 200,            # остролист на углу карточки письма
    'fawn': 460,             # оленёнок с условиями участия (230 CSS px)
    'fawn-blink': 460,       # он же с закрытыми глазами — кадр моргания
    # Хоровод рандомайзера без WebGL (santa_models.py LETTER_COLORS): конверт до 160 CSS px.
    **{f'envelope-{key}': 360 for key in ('red', 'green', 'blue', 'purple', 'orange', 'pink')},
}


def crop(im, pad=6):
    left, top, right, bottom = im.getbbox()
    return im.crop((max(0, left - pad), max(0, top - pad), min(im.width, right + pad), min(im.height, bottom + pad)))


def webp(im, name, quality=86):
    TMP.mkdir(parents=True, exist_ok=True)
    ASSETS.mkdir(parents=True, exist_ok=True)
    png = TMP / f'{name}.png'
    im.save(png)
    out = ASSETS / f'{name}.webp'
    subprocess.run(['cwebp', '-quiet', '-q', str(quality), '-alpha_q', '100', '-m', '6', '-sharp_yuv',
                    '-exact', str(png), '-o', str(out)], check=True)
    print(out.relative_to(ROOT), im.size, out.stat().st_size, 'bytes')


def glow(im, threshold=225, radius=10, strength=1.0):
    """Свечение ярких точек (огоньки, звезда): маска яркого, размытие, «экран» сверху."""
    rgb = im.convert('RGB')
    gray = rgb.convert('L')
    mask = gray.point(lambda v: 255 if v >= threshold else 0)
    mask = ImageChops.multiply(mask, im.getchannel('A'))
    halo = Image.new('RGBA', im.size, (255, 214, 140, 0))
    soft = mask.filter(ImageFilter.GaussianBlur(radius)).point(lambda v: min(255, int(v * 2.2 * strength)))
    halo.putalpha(soft)
    out = im.copy()
    out.alpha_composite(halo)
    return out


def heart_points(cx, cy, size, steps=120):
    """Контур сердечка (классическая кривая), size — полуширина в пикселях."""
    import math
    points = []
    for i in range(steps):
        t = 2 * math.pi * i / steps
        x = 16 * math.sin(t) ** 3
        y = 13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t)
        points.append((cx + x * size / 16, cy - y * size / 16))
    return points


def sign_with_text(im, quad):
    """Надпись на доске: рисуем ровно на прямоугольнике, потом кладём его
    перспективой в четырёхугольник доски из рендера (углы — по часовой
    от верхнего левого)."""
    width, height = 1400, 640
    layer = Image.new('RGBA', (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    font = ImageFont.truetype(SIGN_FONT, 182)
    shadow = (52, 26, 10, 160)
    ink = (255, 246, 226, 255)
    line_h = 198
    top = (height - line_h * len(SIGN_TEXT)) / 2 - 22
    heart_at = None
    for i, text in enumerate(SIGN_TEXT):
        w = draw.textlength(text, font=font)
        x = (width - w) / 2 + (i - 1) * 34 - (40 if i == len(SIGN_TEXT) - 1 else 0)
        y = top + i * line_h
        draw.text((x + 4, y + 6), text, font=font, fill=shadow)
        draw.text((x, y), text, font=font, fill=ink)
        heart_at = (x + w + 78, y + line_h * 0.56)
    # Сердечко после текста — как на эскизе владельца.
    hx, hy = heart_at
    draw.polygon(heart_points(hx + 4, hy + 6, 52), fill=shadow)
    draw.polygon(heart_points(hx, hy, 52), fill=(222, 44, 60, 255))
    (x0, y0), (x1, y1), (x2, y2), (x3, y3) = quad

    def lerp(a, b, t):
        return a + (b - a) * t
    inset = 0.05  # поля от края доски, по диагоналям
    tl = (lerp(x0, x2, inset), lerp(y0, y2, inset))
    tr = (lerp(x1, x3, inset), lerp(y1, y3, inset))
    br = (lerp(x2, x0, inset), lerp(y2, y0, inset))
    bl = (lerp(x3, x1, inset), lerp(y3, y1, inset))
    coeffs = _perspective_coeffs([tl, tr, br, bl], [(0, 0), (width, 0), (width, height), (0, height)])
    warped = layer.transform(im.size, Image.PERSPECTIVE, coeffs, Image.BICUBIC)
    out = im.copy()
    out.alpha_composite(warped)
    return out


def _perspective_coeffs(target, source):
    """Коэффициенты PIL PERSPECTIVE: точка кадра (target) → точка слоя (source)."""
    import numpy
    rows = []
    for (x, y), (u, v) in zip(target, source):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y])
    a = numpy.array(rows, dtype=float)
    b = numpy.array([c for _, uv in zip(target, source) for c in uv], dtype=float)
    return numpy.linalg.solve(a, b).tolist()


def main():
    MODELS.mkdir(parents=True, exist_ok=True)
    if (SRC / 'santa-envelope.glb').exists():
        target = MODELS / 'santa-envelope.glb'
        shutil.copyfile(SRC / 'santa-envelope.glb', target)
        print(target.relative_to(ROOT), target.stat().st_size, 'bytes')
    # Оленёнок: оба кадра режутся ОДНОЙ рамкой (по открытым глазам) — моргание
    # не сдвигает картинку; где край письма — печатается для santa.css.
    fawn_box = None
    if (SRC / 'fawn.png').exists():
        left, top, right, bottom = Image.open(SRC / 'fawn.png').getchannel('A').getbbox()
        fawn_box = (max(0, left - 6), max(0, top - 6), right + 6, bottom + 6)
        if (SRC / 'fawn.json').exists():
            edge_y = json.loads((SRC / 'fawn.json').read_text())['edge'][1][1]
            print('fawn: край письма на %.4f ширины картинки от её верха' % ((edge_y - fawn_box[1]) / (fawn_box[2] - fawn_box[0])))
    for name, width in PICTURES.items():
        path = SRC / f'{name}.png'
        if not path.exists():
            continue
        im = Image.open(path).convert('RGBA')
        if name == 'bigtree':
            im = glow(im, threshold=230, radius=9)
        if name == 'sign' and (SRC / 'sign.json').exists():
            im = sign_with_text(im, json.loads((SRC / 'sign.json').read_text())['corners'])
        im = im.crop(fawn_box) if name in ('fawn', 'fawn-blink') and fawn_box else crop(im)
        if im.width > width:
            im = im.resize((width, round(im.height * width / im.width)), Image.LANCZOS)
        webp(im, name)
    shutil.rmtree(TMP, ignore_errors=True)


main()
