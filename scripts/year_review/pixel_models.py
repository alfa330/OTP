"""«Итоги года»: пиксельные модели историй (вместо 3D из Blender, 14.12.2026 — «давай без 3д с пиксельными моделями,
чтобы всё сохранилось в стиле брендбука»).

Каждая модель собирается из фигур (круги, дуги, прямоугольники, линии) на маленькой сетке. Порядок частей — от
дальней к ближней: у каждой части сначала контур фирменным синим на пиксель вокруг (он же отделяет её от частей
позади), потом заливка, потом светлый край сверху и, у белых, бледно-голубая тень снизу. Цвета — только из палитры
брендбука. Портал рисует результат SVG-путями по цветам (pixelGrid.js → PixelArt.jsx), поэтому края остаются
пиксельными на любом размере.

    python3 scripts/year_review/pixel_models.py            # пишет src/components/year_review/pixelArtData.js
    python3 scripts/year_review/pixel_models.py --preview out.png   # превью на синем, оранжевом и голубом (нужен Pillow)
"""
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'src' / 'components' / 'year_review' / 'pixelArtData.js'

# Палитра брендбука: основной синий и оранжевый, дополнительные оттенки, белый.
PALETTE = {
    'K': '#0C3BA3',  # контур — фирменный синий
    'b': '#426DCC',
    'l': '#82A6F6',
    'p': '#C1D3FA',
    'f': '#D9E2F7',
    'w': '#FFFFFF',
    'O': '#FF8C19',
    'o': '#FEB076',
    'q': '#FFCFAE',
    'Y': '#FFB700',
    'y': '#FFE299',
    's': '#1D81C4',
    'S': '#6AB6E9',
}
# Светлый край сверху и тень снизу по заливке; у белого вместо блика — бледно-голубая тень.
LIGHT = {'O': 'o', 'Y': 'y', 'b': 'l', 'l': 'p', 's': 'S', 'o': 'q'}
SHADE = {'w': 'p', 'q': 'o', 'p': 'l', 'y': 'Y'}


# ---- фигуры: множества клеток (x, y); точка клетки — её центр (x + 0.5, y + 0.5) ----

def cells(width, height, inside):
    return {(x, y) for y in range(height) for x in range(width) if inside(x + 0.5, y + 0.5)}


def circle(cx, cy, r, size):
    return cells(size, size, lambda x, y: (x - cx) ** 2 + (y - cy) ** 2 <= r * r)


def ellipse(cx, cy, rx, ry, size):
    return cells(size, size, lambda x, y: ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1)


def rect(x0, y0, x1, y1):
    return {(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)}


def rounded(x0, y0, x1, y1, r, size):
    def inside(x, y):
        if not (x0 <= x <= x1 + 1 and y0 <= y <= y1 + 1):
            return False
        cx = min(max(x, x0 + r), x1 + 1 - r)
        cy = min(max(y, y0 + r), y1 + 1 - r)
        return (x - cx) ** 2 + (y - cy) ** 2 <= r * r
    return cells(size, size, inside)


def arc(cx, cy, r_out, r_in, a0, a1, size):
    """Дуга кольца от угла a0 до a1 (градусы, 0 — вправо, 90 — вверх)."""
    def inside(x, y):
        d2 = (x - cx) ** 2 + (y - cy) ** 2
        if not (r_in * r_in <= d2 <= r_out * r_out):
            return False
        if a1 - a0 >= 360:
            return True
        angle = math.degrees(math.atan2(cy - y, x - cx)) % 360
        lo, hi = a0 % 360, a1 % 360
        return lo <= angle <= hi if lo <= hi else angle >= lo or angle <= hi
    return cells(size, size, inside)


def sector(cx, cy, r, a0, a1, size):
    return arc(cx, cy, r, 0, a0, a1, size)


def polygon(points, size):
    def inside(x, y):
        hit = False
        for (x1, y1), (x2, y2) in zip(points, points[1:] + points[:1]):
            if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
                hit = not hit
        return hit
    return cells(size, size, inside)


def line(points, width, size):
    """Ломаная толщиной width."""
    def near(x, y):
        for (x1, y1), (x2, y2) in zip(points, points[1:]):
            dx, dy = x2 - x1, y2 - y1
            t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy or 1)))
            if (x - x1 - t * dx) ** 2 + (y - y1 - t * dy) ** 2 <= (width / 2) ** 2:
                return True
        return False
    return cells(size, size, near)


def star(cx, cy, r_out, r_in, size):
    points = []
    for i in range(10):
        angle = math.radians(90 + i * 36)
        r = r_out if i % 2 == 0 else r_in
        points.append((cx + r * math.cos(angle), cy - r * math.sin(angle)))
    return polygon(points, size)


def mirror(shape, size):
    return {(size - 1 - x, y) for x, y in shape}


def around(shape):
    """Клетки на пиксель вокруг фигуры (по сторонам, не по диагонали) — контур."""
    ring = set()
    for x, y in shape:
        for nx, ny in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if (nx, ny) not in shape:
                ring.add((nx, ny))
    return ring


# ---- сборка ----

class Art:
    def __init__(self, size, height=None):
        self.w = size
        self.h = height or size
        self.px = {}

    def part(self, shape, fill, outline=True, light=True, shade=True, light_from=None):
        """Часть модели: контур вокруг (поверх того, что позади), заливка, светлый край сверху, тень снизу."""
        shape = {(x, y) for x, y in shape if 0 <= x < self.w and 0 <= y < self.h}
        if outline:
            for cell in around(shape):
                if 0 <= cell[0] < self.w and 0 <= cell[1] < self.h:
                    self.px[cell] = 'K'
        for cell in shape:
            self.px[cell] = fill
        top = light_from if light_from is not None else shape
        if light and fill in LIGHT:
            for x, y in shape:
                if (x, y - 1) not in top:
                    self.px[(x, y)] = LIGHT[fill]
        if shade and fill in SHADE:
            for x, y in shape:
                if (x, y + 1) not in shape:
                    self.px[(x, y)] = SHADE[fill]
        return self

    def paint(self, shape, color):
        """Деталь без контура и бликов (точки, стрелки, блики вручную)."""
        for cell in shape:
            if 0 <= cell[0] < self.w and 0 <= cell[1] < self.h:
                self.px[cell] = color
        return self

    def rows(self):
        return [''.join(self.px.get((x, y), '.') for x in range(self.w)) for y in range(self.h)]


def headset():
    s = 32
    art = Art(s)
    band = arc(16, 17.5, 12.6, 9.6, 0, 180, s)
    art.part(band, 'O')
    art.part(line([(6.0, 24.0), (7.4, 28.4), (12.6, 29.6)], 1.4, s), 'b', light=False)
    art.part(circle(14.8, 29.5, 1.9, s), 'O')
    cup = rounded(3, 14, 9, 26, 3, s)
    art.part(cup, 'w').part(mirror(cup, s), 'w')
    pad = rect(9, 15, 10, 25)
    art.part(pad, 'b', light=False).part(mirror(pad, s), 'b', light=False)
    return art


def handset():
    """Трубка как на значке телефона: ручка дугой к левому верху, чашки на концах загнуты внутрь, провод витками."""
    s = 32
    art = Art(s)
    coil = [(13.0 + i * 1.6, 29.6 if i % 2 == 0 else 26.6) for i in range(11)]
    art.part(line(coil, 1.3, s), 'b', light=False)
    handle = arc(25.5, 25.5, 17.2, 12.4, 96, 174, s)
    ear = rounded(19, 5, 30, 15, 3.6, s)
    mouth = rounded(5, 19, 15, 30, 3.6, s)
    art.part(handle | ear | mouth, 'b')
    art.paint(rect(22, 7, 27, 7) | rect(7, 22, 7, 27), 'l')
    return art


def trophy():
    s = 32
    art = Art(s)
    handle = arc(7.5, 11.5, 5.2, 2.8, 90, 270, s)
    art.part(handle, 'Y').part(mirror(handle, s), 'Y')
    cup = rounded(7, 3, 24, 6, 1.5, s) | (ellipse(16, 6, 9.2, 12.2, s) - rect(0, 0, s, 5))
    art.part(cup, 'Y')
    art.part(rect(14, 18, 17, 21), 'Y', light=False)
    art.part(rounded(10, 22, 21, 23, 1, s), 'Y')
    art.part(rounded(8, 24, 23, 28, 1.5, s), 'w')
    art.paint(rect(13, 26, 18, 26), 'l')
    art.part(star(16, 11.6, 5.4, 2.3, s), 'w', shade=False)
    art.paint(rect(9, 7, 9, 12) | rect(10, 13, 10, 14), 'y')
    return art


def spheres():
    s = 24
    art = Art(s)
    art.part(circle(17.0, 6.6, 5.0, s), 'l')
    art.part(circle(17.6, 17.6, 4.2, s), 'w')
    art.part(circle(8.6, 13.4, 7.0, s), 'O')
    art.paint(rect(5, 9, 6, 10) | rect(4, 11, 4, 11), 'q')
    art.paint(rect(15, 4, 15, 4) | rect(14, 5, 14, 5), 'w')
    return art


def chat():
    s = 32
    art = Art(s)
    back = rounded(11, 3, 29, 15, 3.5, s) | polygon([(22.5, 15.5), (28.5, 15.5), (28.8, 20.5)], s)
    art.part(back, 'b')
    art.paint(rect(15, 7, 25, 8) | rect(15, 11, 21, 11), 'l')
    front = rounded(2, 11, 20, 24, 4, s) | polygon([(4.5, 23.5), (11.5, 23.5), (3.5, 29.5)], s)
    art.part(front, 'w')
    for x in (6, 10, 14):
        art.paint(rect(x, 17, x + 1, 18), 'O')
    return art


def team():
    s = 32
    art = Art(s)
    side_body = ellipse(7.0, 31.0, 6.4, 9.0, s) - rect(0, 30, s, s)
    side_head = circle(7.0, 16.6, 3.9, s)
    for shape in (side_body, side_head):
        art.part(shape, 'w').part(mirror(shape, s), 'w')
    art.part(ellipse(16, 31.5, 9.0, 12.4, s) - rect(0, 30, s, s), 'O')
    art.part(circle(16, 12.2, 5.1, s), 'o', light=False)
    return art


def stopwatch():
    s = 32
    art = Art(s)
    art.part(rect(14, 2, 17, 3), 'O')
    art.part(rect(15, 4, 16, 5), 'b', light=False)
    art.part(polygon([(23.4, 4.6), (27.4, 8.6), (25.8, 10.2), (21.8, 6.2)], s), 'O')
    art.part(circle(16, 18.5, 12.6, s), 'O')
    face = circle(16, 18.5, 9.6, s)
    art.part(face, 'w', shade=False)
    art.paint(sector(16, 18.5, 8.2, 0, 90, s) & face, 'q')
    for cell in ((15, 10), (16, 10), (15, 26), (16, 26), (8, 18), (8, 19), (23, 18), (23, 19)):
        art.paint({cell}, 'K')
    art.paint(line([(16, 18.5), (21.6, 13.4)], 1.3, s), 'K')
    art.paint(circle(16, 18.5, 1.6, s), 'O')
    return art


def disc(color):
    """Круг паттерна для цифры года: оранжевый или белый, без контура — как круги брендбука."""
    s = 20
    art = Art(s)
    body = circle(10, 10, 9.7, s)
    art.paint(body, color)
    if color == 'O':
        art.paint(arc(10, 10, 8.6, 6.6, 110, 160, s), 'o')
    else:
        art.paint(arc(10, 10, 9.7, 8.4, 225, 330, s), 'f')
    return art


# Цифры года 8×12 — толщина штриха два пикселя, у любого года свои круги.
DIGITS = {
    '0': ['..####..', '.######.', '##....##', '##....##', '##....##', '##....##', '##....##', '##....##', '##....##', '##....##', '.######.', '..####..'],
    '1': ['...##...', '..###...', '.####...', '...##...', '...##...', '...##...', '...##...', '...##...', '...##...', '...##...', '.######.', '.######.'],
    '2': ['..####..', '.######.', '##....##', '......##', '.....##.', '....###.', '...###..', '..###...', '.###....', '###.....', '########', '########'],
    '3': ['.######.', '########', '......##', '......##', '...####.', '...####.', '......##', '......##', '......##', '##....##', '########', '.######.'],
    '4': ['.....##.', '....###.', '...####.', '..##.##.', '.##..##.', '##...##.', '########', '########', '.....##.', '.....##.', '.....##.', '.....##.'],
    '5': ['########', '########', '##......', '##......', '#######.', '########', '......##', '......##', '......##', '##....##', '########', '.######.'],
    '6': ['..#####.', '.######.', '##......', '##......', '#######.', '########', '##....##', '##....##', '##....##', '##....##', '.######.', '..####..'],
    '7': ['########', '########', '......##', '.....##.', '....##..', '....##..', '...##...', '...##...', '..##....', '..##....', '..##....', '..##....'],
    '8': ['..####..', '.######.', '##....##', '##....##', '.######.', '.######.', '##....##', '##....##', '##....##', '##....##', '.######.', '..####..'],
    '9': ['..####..', '.######.', '##....##', '##....##', '##....##', '##....##', '########', '.#######', '......##', '......##', '.######.', '.#####..'],
}

SPARKLE = ['..w..', '..w..', 'ww.ww', '..w..', '..w..']


def build():
    models = {name: make() for name, make in (
        ('headset', headset), ('handset', handset), ('trophy', trophy), ('spheres', spheres),
        ('chat', chat), ('team', team), ('stopwatch', stopwatch),
    )}
    return {
        'palette': PALETTE,
        'models': {name: art.rows() for name, art in models.items()},
        'discs': {'orange': disc('O').rows(), 'white': disc('w').rows()},
        'digit': {'x': 6, 'y': 4, 'glyphs': DIGITS},
        'sparkle': SPARKLE,
    }


def dump(data):
    """Модуль JS, а не JSON: его одинаково берут сборка портала и node-тесты."""
    return ('// «Итоги года»: пиксельные модели. Сгенерировано scripts/year_review/pixel_models.py — руками не править.\n'
            'export default ' + json.dumps(data, ensure_ascii=False, indent=1) + ';\n')


def preview(data, path):
    from PIL import Image, ImageDraw

    scale, pad = 9, 24
    backgrounds = ['#0C3BA3', '#FF8C19', '#1D81C4']
    items = list(data['models'].items()) + [(f'disc-{k}', v) for k, v in data['discs'].items()]
    cell = 32 * scale + pad * 2
    image = Image.new('RGB', (cell * len(items), cell * len(backgrounds)), '#000000')
    draw = ImageDraw.Draw(image)
    for row, bg in enumerate(backgrounds):
        for col, (_, rows) in enumerate(items):
            x0, y0 = col * cell, row * cell
            draw.rectangle([x0, y0, x0 + cell - 2, y0 + cell - 2], fill=bg)
            for y, line_ in enumerate(rows):
                for x, key in enumerate(line_):
                    if key == '.':
                        continue
                    px, py = x0 + pad + x * scale, y0 + pad + y * scale
                    draw.rectangle([px, py, px + scale - 1, py + scale - 1], fill=data['palette'][key])
    # «2026» кругами: оранжевый, белый, белый, оранжевый — как в историях
    year_y = cell * len(backgrounds)
    strip = Image.new('RGB', (image.width, cell), '#0C3BA3')
    image2 = Image.new('RGB', (image.width, image.height + cell), '#000000')
    image2.paste(image, (0, 0))
    image2.paste(strip, (0, year_y))
    draw = ImageDraw.Draw(image2)
    for index, digit in enumerate('2026'):
        rows = compose_disc(data, digit, 'orange' if index in (0, 3) else 'white')
        x0 = pad + index * (20 * scale + 12)
        for y, line_ in enumerate(rows):
            for x, key in enumerate(line_):
                if key != '.':
                    px, py = x0 + x * scale, year_y + pad + y * scale
                    draw.rectangle([px, py, px + scale - 1, py + scale - 1], fill=data['palette'][key])
    image2.save(path)


def compose_disc(data, digit, variant):
    """Круг с цифрой — так же собирает его портал (discRows в pixelGrid.js)."""
    rows = [list(row) for row in data['discs'][variant]]
    ink = 'w' if variant == 'orange' else 'K'
    glyph = data['digit']['glyphs'][digit]
    for y, line_ in enumerate(glyph):
        for x, key in enumerate(line_):
            if key == '#':
                rows[data['digit']['y'] + y][data['digit']['x'] + x] = ink
    return [''.join(row) for row in rows]


def main(argv):
    data = build()
    if '--preview' in argv:
        preview(data, argv[argv.index('--preview') + 1])
        return
    OUTPUT.write_text(dump(data), encoding='utf-8')
    print(f'{OUTPUT.relative_to(ROOT)}: {len(data["models"])} моделей')


if __name__ == '__main__':
    main(sys.argv[1:])
