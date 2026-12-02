"""«Тайный Санта»: 3D-модели раздела (src/components/secret_santa).

Строит в Blender фоном, без окна, конверт — задняя стенка, «карман», письмо и
клапан на своей оси с золотой печатью и веточкой остролиста; на лицевой стороне
— марка и строки адреса (их видно, когда конверт переворачивается в полёте).
Выгружает его в GLB для three.js (письмо с пожеланием и хоровод рандомайзера —
это он же, перекрашенный) и рендерит картинки (PNG с прозрачным фоном, Cycles;
на Mac — Metal): конверт и разноцветный хоровод для компьютеров без WebGL и
оформление раздела по эскизу владельца (24.11.2026) — олень (аватар получателя
без фото), большая ёлка с огоньками, снежная ёлочка для холмов, табличка
(надпись кладёт build_assets.py), подарки, остролист, шапка для заголовка;
оленёнок, который приносит условия участия (02.12.2026), — два кадра для
моргания. Санту с эскиза владелец убрал:

    B=/Applications/Blender.app/Contents/MacOS/Blender
    $B -b --factory-startup -P scripts/secret_santa/santa_models.py -- <папка> [envelope letters hat …]
    python3 scripts/secret_santa/build_assets.py <папка>

build_assets.py кладёт GLB в public/models/secret-santa/, а картинки — WebP в
src/components/secret_santa/assets/.

Оси Blender: X вправо, Z вверх, зритель со стороны −Y. GLB выгружается в Y-вверх
(three.js): (x, y, z) Blender → (x, z, −y), зритель там со стороны +Z.

Имена узлов — договор с santaScene.js (tests/test_secret_santa.py сверяет):
Envelope, EnvelopeBack, EnvelopePocket, Letter, FlapPivot, EnvelopeFlap, Seal,
Holly, Stamp; материал корпуса — EnvelopeRed (его сцена перекрашивает).

Стиль — мягкие мультяшные формы, как у тыквы и котика портала: красный конверт
с золотом и остролистом.
"""
import math
import os
import sys

import bmesh
import bpy
from mathutils import Matrix, Vector

ARGV = sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else []
OUTDIR = os.path.abspath(ARGV[0] if ARGV else '/tmp/secret-santa')
ONLY = set(ARGV[1:])
SAMPLES = int(os.environ.get('SANTA_SAMPLES', '128'))

# Цвета конвертов хоровода рандомайзера — те же, что LETTER_COLORS в
# src/components/secret_santa/santaModel.js (tests/test_secret_santa.py сверяет).
LETTER_COLORS = (
    ('red', '#cc2136'),
    ('green', '#16804f'),
    ('blue', '#2459c2'),
    ('purple', '#7a44c6'),
    ('orange', '#e57a1c'),
    ('pink', '#d93a78'),
)
SIZE = int(os.environ.get('SANTA_SIZE', '900'))


# ─────────────────────────────────────────────────────────────── сцена

def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    try:
        scene.render.engine = 'CYCLES'
    except TypeError as exc:
        print('engine error', exc)
    try:
        prefs = bpy.context.preferences.addons['cycles'].preferences
        prefs.compute_device_type = 'METAL'
        prefs.get_devices()
        for dev in prefs.devices:
            dev.use = dev.type == 'METAL'
        scene.cycles.device = 'GPU'
    except Exception as exc:  # noqa: BLE001 — без GPU рендерим процессором
        print('gpu error', exc)
    scene.cycles.samples = SAMPLES
    scene.cycles.use_denoising = True
    scene.render.film_transparent = True
    scene.render.resolution_x = SIZE
    scene.render.resolution_y = SIZE
    scene.render.resolution_percentage = 100
    for vt in ('Standard', 'AgX'):
        try:
            scene.view_settings.view_transform = vt
            break
        except TypeError:
            continue
    scene.view_settings.exposure = -0.35
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGBA'
    world = bpy.data.worlds.new('World')
    scene.world = world
    world.use_nodes = True
    bg = next(n for n in world.node_tree.nodes if n.type == 'BACKGROUND')
    bg.inputs['Color'].default_value = (0.78, 0.80, 0.86, 1.0)
    bg.inputs['Strength'].default_value = 0.45
    return scene


def srgb(hex_color):
    """#rrggbb → линейный RGB: цвета BSDF и glTF — линейные."""
    value = hex_color.lstrip('#')
    out = []
    for i in (0, 2, 4):
        c = int(value[i:i + 2], 16) / 255.0
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return tuple(out)


def material(name, color, roughness=0.5, metallic=0.0, coat=0.0, sheen=0.0, emission=None,
             emission_strength=0.0):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    bsdf = next(n for n in mat.node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
    bsdf.inputs['Base Color'].default_value = (*srgb(color), 1.0)
    bsdf.inputs['Roughness'].default_value = roughness
    bsdf.inputs['Metallic'].default_value = metallic
    if coat:
        bsdf.inputs['Coat Weight'].default_value = coat
        bsdf.inputs['Coat Roughness'].default_value = 0.18
    if sheen:
        bsdf.inputs['Sheen Weight'].default_value = sheen
    if emission:
        bsdf.inputs['Emission Color'].default_value = (*srgb(emission), 1.0)
        bsdf.inputs['Emission Strength'].default_value = emission_strength
    mat.diffuse_color = (*srgb(color), 1.0)
    return mat


def link(obj, parent=None):
    bpy.context.scene.collection.objects.link(obj)
    if parent is not None:
        obj.parent = parent
    return obj


def empty(name, location=(0.0, 0.0, 0.0), parent=None):
    obj = bpy.data.objects.new(name, None)
    obj.empty_display_type = 'PLAIN_AXES'
    obj.location = location
    return link(obj, parent)


def mesh_object(name, bm, materials, parent=None, location=(0.0, 0.0, 0.0)):
    mesh = bpy.data.meshes.new(name)
    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()
    for mat in materials:
        mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    return link(obj, parent)


def append(bm, sub):
    """Слить sub в bm (bmesh.ops не объединяют разные bmesh)."""
    mesh = bpy.data.meshes.new('_tmp')
    sub.normal_update()
    sub.to_mesh(mesh)
    sub.free()
    bm.from_mesh(mesh)
    bpy.data.meshes.remove(mesh)


def paint(sub, index, smooth=None):
    for face in sub.faces:
        face.material_index = index
        if smooth is not None:
            face.smooth = smooth
    return sub


def sheet(outline, y, thickness, front_index, back_index, rim_index=None, round_vertex=None,
          round_offset=0.0):
    """Лист бумаги: контур (x, z) против часовой стрелки, как его видит
    зритель, на глубине y. Сторона к зрителю (−Y) получает front_index,
    обратная — back_index, торцы — rim_index (по умолчанию как лицо)."""
    sub = bmesh.new()
    verts = [sub.verts.new((x, y, z)) for x, z in outline]
    face = sub.faces.new(verts)
    sub.normal_update()
    if face.normal.y > 0:
        face.normal_flip()
    if round_vertex is not None and round_offset > 0:
        bmesh.ops.bevel(sub, geom=[verts[round_vertex]], offset=round_offset, segments=8,
                        profile=0.5, affect='VERTICES')
    bmesh.ops.solidify(sub, geom=list(sub.faces), thickness=thickness)
    bmesh.ops.recalc_face_normals(sub, faces=list(sub.faces))
    sub.normal_update()
    for f in sub.faces:
        f.smooth = False
        if f.normal.y < -0.5:
            f.material_index = front_index
        elif f.normal.y > 0.5:
            f.material_index = back_index
        else:
            f.material_index = front_index if rim_index is None else rim_index
    return sub


def cube(size, center=(0.0, 0.0, 0.0), bevel=0.0, segments=3, rotate=None):
    """Брусок со скруглёнными рёбрами; rotate — (угол, ось) вокруг центра."""
    sub = bmesh.new()
    bmesh.ops.create_cube(sub, size=1.0)
    bmesh.ops.scale(sub, vec=Vector(size), verts=sub.verts)
    if bevel > 0:
        bmesh.ops.bevel(sub, geom=list(sub.edges), offset=bevel, segments=segments, profile=0.5,
                        affect='EDGES')
    if rotate is not None:
        angle, axis = rotate
        bmesh.ops.rotate(sub, verts=sub.verts, cent=Vector((0, 0, 0)), matrix=Matrix.Rotation(angle, 3, axis))
    bmesh.ops.translate(sub, vec=Vector(center), verts=sub.verts)
    return sub


def tube(points, width, thickness, up, closed=True, twist_up=None):
    """Лента: сечение width × thickness вдоль ломаной; up — ось ширины."""
    sub = bmesh.new()
    count = len(points)
    rings = []
    for i, point in enumerate(points):
        prev_p = Vector(points[i - 1] if (closed or i > 0) else points[i])
        next_p = Vector(points[(i + 1) % count] if (closed or i < count - 1) else points[i])
        tangent = (next_p - prev_p).normalized()
        axis = Vector(twist_up(i) if twist_up else up).normalized()
        normal = tangent.cross(axis).normalized()
        axis = normal.cross(tangent).normalized()
        center = Vector(point)
        rings.append([
            sub.verts.new(center + normal * thickness / 2 + axis * width / 2),
            sub.verts.new(center - normal * thickness / 2 + axis * width / 2),
            sub.verts.new(center - normal * thickness / 2 - axis * width / 2),
            sub.verts.new(center + normal * thickness / 2 - axis * width / 2),
        ])
    spans = count if closed else count - 1
    for i in range(spans):
        a, b = rings[i], rings[(i + 1) % count]
        for k in range(4):
            sub.faces.new((a[k], a[(k + 1) % 4], b[(k + 1) % 4], b[k]))
    if not closed:
        sub.faces.new(rings[0])
        sub.faces.new(list(reversed(rings[-1])))
    bmesh.ops.recalc_face_normals(sub, faces=list(sub.faces))
    for face in sub.faces:
        face.smooth = True
    return sub


def ball(center, radius, segments=18, rings=12):
    sub = bmesh.new()
    bmesh.ops.create_uvsphere(sub, u_segments=segments, v_segments=rings, radius=radius)
    bmesh.ops.translate(sub, vec=Vector(center), verts=sub.verts)
    for face in sub.faces:
        face.smooth = True
    return sub


# ─────────────────────────────────────────────────────────────── конверт

ENV_W, ENV_H = 2.0, 1.3
FLAP_TIP_Z = ENV_H / 2 - 0.80      # остриё клапана — чуть ниже середины
PAPER = 0.006


def build_envelope(mats):
    root = empty('Envelope')
    half_w, half_h = ENV_W / 2, ENV_H / 2

    # Задняя стенка: изнутри (к зрителю) — подкладка, снаружи — кремовая
    # бумага лицевой стороны конверта.
    bm = bmesh.new()
    append(bm, sheet([(-half_w, -half_h), (half_w, -half_h), (half_w, half_h), (-half_w, half_h)],
                     y=0.026, thickness=PAPER, front_index=1, back_index=0, rim_index=0))
    mesh_object('EnvelopeBack', bm, [mats['env_red'], mats['env_liner']], root)

    # «Карман»: боковые клапаны и нижний — три листа поверх письма, каждый на
    # своей глубине (иначе грани мерцают друг сквозь друга).
    bm = bmesh.new()
    append(bm, sheet([(-half_w, -half_h), (0.06, -0.02), (-half_w, half_h)],
                     y=0.0, thickness=PAPER, front_index=0, back_index=0))
    append(bm, sheet([(half_w, -half_h), (half_w, half_h), (-0.06, -0.02)],
                     y=-0.010, thickness=PAPER, front_index=0, back_index=0))
    append(bm, sheet([(-half_w, -half_h), (half_w, -half_h), (0.0, 0.16)],
                     y=-0.020, thickness=PAPER, front_index=0, back_index=0))
    mesh_object('EnvelopePocket', bm, [mats['env_red']], root)

    # Письмо: внутри конверта; начало координат — у нижнего края, чтобы
    # выезжать вверх. Серые строки — «текст» письма.
    letter_w, letter_h = ENV_W - 0.16, ENV_H - 0.12
    bm = bmesh.new()
    append(bm, paint(cube((letter_w, 0.004, letter_h), (0.0, 0.0, letter_h / 2)), 0, smooth=False))
    for i, width in enumerate((0.95, 1.25, 1.1, 0.75)):
        x = -letter_w / 2 + 0.16 + width / 2
        append(bm, paint(cube((width, 0.002, 0.028), (x, -0.003, letter_h - 0.32 - i * 0.13)), 1, smooth=False))
    # Праздничная шапка письма: красная и зелёная полосы.
    append(bm, paint(cube((letter_w - 0.12, 0.002, 0.05), (0.0, -0.003, letter_h - 0.1)), 2, smooth=False))
    append(bm, paint(cube((letter_w - 0.12, 0.002, 0.022), (0.0, -0.003, letter_h - 0.155)), 3, smooth=False))
    mesh_object('Letter', bm, [mats['letter'], mats['ink'], mats['env_red'], mats['green_wrap']], root,
                location=(0.0, 0.014, -half_h + 0.05))

    # Клапан на своей оси — петля по верхнему краю.
    pivot = empty('FlapPivot', (0.0, -0.036, half_h), root)
    bm = bmesh.new()
    append(bm, sheet([(half_w, 0.0), (-half_w, 0.0), (0.0, FLAP_TIP_Z - half_h)],
                     y=0.0, thickness=PAPER, front_index=0, back_index=1, rim_index=0,
                     round_vertex=2, round_offset=0.16))
    mesh_object('EnvelopeFlap', bm, [mats['env_red'], mats['env_liner']], pivot)

    seal_z = FLAP_TIP_Z - half_h + 0.14
    build_holly(mats, pivot, (-0.16, -0.008, seal_z - 0.05))
    build_seal(mats, pivot, (0.0, -0.010, seal_z))
    build_stamp(mats, root)
    return root


def build_seal(mats, parent, center):
    """Сургучная печать: неровный край капли, бортик и снежинка оттиском."""
    bm = bmesh.new()
    radius, height = 0.17, 0.05
    steps = 72
    top, bottom = [], []
    for i in range(steps):
        t = 2 * math.pi * i / steps
        r = radius * (1 + 0.05 * math.sin(5 * t + 1.1) + 0.03 * math.sin(11 * t + 0.4)
                      + 0.02 * math.sin(17 * t + 2.0))
        x, z = r * math.cos(t), r * math.sin(t)
        bottom.append(bm.verts.new((x, 0.0, z)))
        top.append(bm.verts.new((x * 0.95, -height, z * 0.95)))
    bm.faces.new(list(reversed(bottom)))
    top_face = bm.faces.new(top)
    for i in range(steps):
        j = (i + 1) % steps
        bm.faces.new((bottom[i], bottom[j], top[j], top[i]))
    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    bmesh.ops.bevel(bm, geom=list(top_face.edges), offset=0.022, segments=4, profile=0.6,
                    affect='EDGES')
    for face in bm.faces:
        face.smooth = True
    rim = [(0.118 * math.cos(t), -height - 0.002, 0.118 * math.sin(t))
           for t in (2 * math.pi * i / 48 for i in range(48))]
    append(bm, tube(rim, width=0.012, thickness=0.016, up=(0, -1, 0)))
    hub = Vector((0.0, -height - 0.004, 0.0))
    for k in range(6):
        angle = k * math.pi / 3
        direction = Vector((math.cos(angle), 0.0, math.sin(angle)))
        append(bm, tube([tuple(hub), tuple(hub + direction * 0.088)], width=0.012, thickness=0.016,
                        up=(0, -1, 0), closed=False))
        for side in (-1, 1):
            branch = Vector((math.cos(angle + side * 0.75), 0.0, math.sin(angle + side * 0.75)))
            start = hub + direction * 0.052
            append(bm, tube([tuple(start), tuple(start + branch * 0.032)], width=0.009,
                            thickness=0.012, up=(0, -1, 0), closed=False))
    mesh_object('Seal', bm, [mats['env_gold']], parent, location=center)


def holly_leaf(length, width, angle, spikes=4):
    """Лист остролиста: зубчатый контур, средняя жилка чуть приподнята."""
    sub = bmesh.new()
    total = spikes * 2
    upper, lower = [], []
    for i in range(1, total):
        t = i / total
        w = width / 2 * math.sin(math.pi * t) ** 0.7 * (0.62 if i % 2 == 1 else 1.0)
        upper.append((t * length, w))
        lower.append((t * length, -w))
    outline = [(0.0, 0.0)] + upper + [(length, 0.0)] + list(reversed(lower))
    verts = [sub.verts.new((x, 0.0, z)) for x, z in outline]
    face = sub.faces.new(verts)
    sub.normal_update()
    if face.normal.y > 0:
        face.normal_flip()
    result = bmesh.ops.poke(sub, faces=[face])
    for v in result['verts']:
        v.co.y -= 0.014                    # жилка к зрителю — лист выпуклый
    bmesh.ops.solidify(sub, geom=list(sub.faces), thickness=0.006)
    bmesh.ops.recalc_face_normals(sub, faces=list(sub.faces))
    bmesh.ops.rotate(sub, verts=sub.verts, cent=Vector((0, 0, 0)), matrix=Matrix.Rotation(angle, 3, 'Y'))
    for f in sub.faces:
        f.smooth = True
    return sub


def build_holly(mats, parent, center):
    bm = bmesh.new()
    append(bm, paint(holly_leaf(0.30, 0.13, math.radians(160)), 0))
    append(bm, paint(holly_leaf(0.27, 0.12, math.radians(215)), 0))
    for dx, dz in ((0.0, 0.0), (0.048, 0.024), (0.022, -0.042)):
        append(bm, paint(ball((dx, -0.03, dz), 0.034), 1))
    mesh_object('Holly', bm, [mats['holly'], mats['berry']], parent, location=center)


def build_stamp(mats, parent):
    """Марка и строки адреса на лицевой стороне (видна при перевороте в полёте).

    Лицевая сторона смотрит в +Y; её «правый верхний» угол для того, кто на
    неё смотрит, — это −X в осях модели.
    """
    bm = bmesh.new()
    y = 0.036
    cx, cz = -ENV_W / 2 + 0.30, ENV_H / 2 - 0.30
    append(bm, paint(cube((0.32, 0.004, 0.38), (cx, y, cz)), 0, smooth=False))
    append(bm, paint(cube((0.25, 0.004, 0.31), (cx, y + 0.002, cz)), 1, smooth=False))
    for k in range(3):
        append(bm, paint(cube((0.15, 0.003, 0.016), (cx, y + 0.004, cz), rotate=(k * math.pi / 3, 'Y')),
                         0, smooth=False))
    for i, width in enumerate((0.9, 0.75, 0.6)):
        append(bm, paint(cube((width, 0.003, 0.03), (0.15, y, -0.10 - i * 0.13)), 2, smooth=False))
    mesh_object('Stamp', bm, [mats['letter'], mats['green_wrap'], mats['env_gold']], parent)


# ─────────────────────────────────────────────────────────────── подарок

BOX_W, BOX_H = 1.0, 0.8
LID_W, LID_H = 1.08, 0.22
RIBBON_W = 0.16
PAD = 0.012


def ribbon_loop(length, height, steps=40):
    points = []
    for i in range(steps):
        t = 2 * math.pi * i / steps
        u = length / 2 * (1 - math.cos(t))
        w = height / 2 * math.sin(t) * (0.55 + 0.45 * (1 - math.cos(t)) / 2)
        points.append((u, 0.0, w))
    return points


# ─────────────────────────────────────────────────────────────── ёлка и шапка (оформление раздела)

def jagged_cone(radius, height, segments=28, droop=0.06, spread=0.14, twist=0.0):
    """Ярус ёлки: конус с ветвистым нижним краем — зубцы чуть шире и ниже."""
    sub = bmesh.new()
    bmesh.ops.create_cone(sub, cap_ends=True, cap_tris=False, segments=segments, radius1=radius,
                          radius2=0.0, depth=height)
    bmesh.ops.translate(sub, vec=Vector((0, 0, height / 2)), verts=sub.verts)
    ring = [v for v in sub.verts if v.co.z < 1e-4]
    for v in ring:
        angle = math.atan2(v.co.y, v.co.x)
        k = (math.cos(angle * segments / 2) + 1) / 2
        v.co.x *= 1 + spread * k
        v.co.y *= 1 + spread * k
        v.co.z -= droop * k
    if twist:
        bmesh.ops.rotate(sub, verts=sub.verts, cent=Vector((0, 0, 0)), matrix=Matrix.Rotation(twist, 3, 'Z'))
    bmesh.ops.recalc_face_normals(sub, faces=list(sub.faces))
    for face in sub.faces:
        face.smooth = False
    return sub


def star_shape(outer, inner, depth):
    sub = bmesh.new()
    points = []
    for i in range(10):
        r = outer if i % 2 == 0 else inner
        a = math.pi / 2 + i * math.pi / 5
        points.append(sub.verts.new((r * math.cos(a), 0.0, r * math.sin(a))))
    face = sub.faces.new(points)
    sub.normal_update()
    if face.normal.y > 0:
        face.normal_flip()
    bmesh.ops.solidify(sub, geom=[face], thickness=depth)
    bmesh.ops.recalc_face_normals(sub, faces=list(sub.faces))
    return sub


def build_hat(mats):
    """Шапка Санты на заголовок раздела: бархатный колпак с загнутым концом,
    меховой отворот и помпон."""
    root = empty('Hat')
    bm = bmesh.new()
    height, radius, rings, segments = 1.25, 0.5, 14, 36
    cone = bmesh.new()
    bmesh.ops.create_cone(cone, cap_ends=False, segments=segments, radius1=radius, radius2=0.02, depth=height)
    bmesh.ops.translate(cone, vec=Vector((0, 0, height / 2)), verts=cone.verts)
    bmesh.ops.subdivide_edges(cone, edges=[e for e in cone.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 1e-4],
                              cuts=rings, use_grid_fill=False)
    pivot = 0.3
    tip = Vector((0.0, 0.0, height))
    for v in cone.verts:
        t = max(0.0, (v.co.z - pivot) / (height - pivot))
        angle = (t ** 1.7) * 1.45
        x, z = v.co.x, v.co.z - pivot
        v.co.x = x * math.cos(angle) + z * math.sin(angle)
        v.co.z = pivot - x * math.sin(angle) + z * math.cos(angle)
        if abs(t - 1.0) < 1e-6:
            tip = v.co.copy()
    bmesh.ops.recalc_face_normals(cone, faces=list(cone.faces))
    for face in cone.faces:
        face.smooth = True
    append(bm, paint(cone, 0))
    mesh_object('HatCone', bm, [mats['velvet']], root)

    fur = bmesh.new()
    major, minor, seg_u, seg_v = 0.5, 0.13, 72, 18
    grid = []
    for i in range(seg_u):
        u = 2 * math.pi * i / seg_u
        row = []
        for j in range(seg_v):
            v_ang = 2 * math.pi * j / seg_v
            fluff = 1 + 0.18 * math.sin(7 * u + 3 * v_ang) * math.sin(5 * v_ang + 2 * u)
            rr = minor * fluff
            row.append(fur.verts.new(((major + rr * math.cos(v_ang)) * math.cos(u),
                                      (major + rr * math.cos(v_ang)) * math.sin(u),
                                      0.04 + rr * math.sin(v_ang))))
        grid.append(row)
    for i in range(seg_u):
        for j in range(seg_v):
            face = fur.faces.new((grid[i][j], grid[(i + 1) % seg_u][j], grid[(i + 1) % seg_u][(j + 1) % seg_v],
                                  grid[i][(j + 1) % seg_v]))
            face.smooth = True
    bmesh.ops.recalc_face_normals(fur, faces=list(fur.faces))
    pom = bmesh.new()
    bmesh.ops.create_icosphere(pom, subdivisions=3, radius=0.15)
    for v in pom.verts:
        v.co *= 1 + 0.16 * math.sin(9 * v.co.x + 7 * v.co.y) * math.cos(8 * v.co.z)
    bmesh.ops.translate(pom, vec=tip + Vector((0.05, 0, -0.04)), verts=pom.verts)
    for face in pom.faces:
        face.smooth = True
    append(fur, pom)
    mesh_object('HatFur', fur, [mats['fur']], root)
    return root



# ─────────────────────────────────────────────────────────────── персонажи и декор (эскиз владельца 24.11)

def ellipsoid(center, radii, segments=28, rings=18):
    sub = bmesh.new()
    bmesh.ops.create_uvsphere(sub, u_segments=segments, v_segments=rings, radius=1.0)
    bmesh.ops.scale(sub, vec=Vector(radii), verts=sub.verts)
    bmesh.ops.translate(sub, vec=Vector(center), verts=sub.verts)
    for face in sub.faces:
        face.smooth = True
    return sub


def capsule(p0, p1, radius, segments=20):
    """Цилиндр со скруглёнными концами между двумя точками — руки, рога."""
    p0, p1 = Vector(p0), Vector(p1)
    axis = p1 - p0
    length = axis.length
    sub = bmesh.new()
    bmesh.ops.create_cone(sub, cap_ends=True, segments=segments, radius1=radius, radius2=radius, depth=length)
    rot = Vector((0, 0, 1)).rotation_difference(axis.normalized()).to_matrix()
    bmesh.ops.rotate(sub, verts=sub.verts, cent=Vector((0, 0, 0)), matrix=rot)
    bmesh.ops.translate(sub, vec=(p0 + p1) / 2, verts=sub.verts)
    append(sub, ball(tuple(p0), radius, segments=segments, rings=12))
    append(sub, ball(tuple(p1), radius, segments=segments, rings=12))
    for face in sub.faces:
        face.smooth = True
    return sub


def fluff(sub, amount=0.012, freq=23.0):
    """Мех и снег: лёгкая рябь вдоль нормалей."""
    sub.normal_update()
    for v in sub.verts:
        n = v.normal
        k = math.sin(freq * v.co.x + 1.3) * math.sin(freq * 1.17 * v.co.y + 0.7) * math.sin(freq * 0.91 * v.co.z + 2.1)
        v.co += n * amount * k
    return sub


def gift_box(mats, center, size, wrap, ribbon, rot_z=0.0, bow=True, height_ratio=0.85):
    """Подарок: коробка, крест ленты, бант. Возвращает bmesh с материалами wrap/ribbon."""
    sub = bmesh.new()
    w, h = size, size * height_ratio
    append(sub, paint(cube((w, w, h), (0, 0, h / 2), bevel=w * 0.04, segments=3), wrap, smooth=False))
    band = w * 0.16
    append(sub, paint(cube((band, w + 0.012, h + 0.012), (0, 0, h / 2), bevel=0.004, segments=1), ribbon, smooth=False))
    append(sub, paint(cube((w + 0.012, band, h + 0.012), (0, 0, h / 2), bevel=0.004, segments=1), ribbon, smooth=False))
    if bow:
        for side in (-1, 1):
            lift = Matrix.Rotation(math.radians(-38), 3, 'Y')
            turn = Matrix.Rotation(math.radians(90 + side * 90 + side * 14), 3, 'Z')
            pts = [tuple(turn @ (lift @ Vector((p[0] * w * 0.42, 0, p[2] * w * 0.42))) + Vector((0, 0, h + 0.01)))
                   for p in ribbon_loop(1.0, 0.7)]
            append(sub, paint(tube(pts, width=band * 0.85, thickness=w * 0.025,
                                   up=tuple(turn @ Vector((0, 1, 0)))), ribbon))
        append(sub, paint(ball((0, 0, h + w * 0.05), w * 0.075), ribbon))
    bmesh.ops.rotate(sub, verts=sub.verts, cent=Vector((0, 0, 0)), matrix=Matrix.Rotation(rot_z, 3, 'Z'))
    bmesh.ops.translate(sub, vec=Vector(center), verts=sub.verts)
    return sub


def build_reindeer(mats):
    """Олень для аватара получателя: голова, морда, красный нос-кнопка, рога."""
    root = empty('Reindeer')
    head = bmesh.new()
    append(head, paint(ellipsoid((0, 0, 0), (0.5, 0.44, 0.5)), 0))
    for side in (-1, 1):
        ear = ellipsoid((0, 0, 0), (0.2, 0.06, 0.1))
        bmesh.ops.rotate(ear, verts=ear.verts, cent=Vector((0, 0, 0)), matrix=Matrix.Rotation(side * -0.5, 3, 'Y'))
        bmesh.ops.translate(ear, vec=Vector((side * 0.5, 0.02, 0.26)), verts=ear.verts)
        append(head, paint(ear, 0))
        inner = ellipsoid((0, 0, 0), (0.12, 0.03, 0.055))
        bmesh.ops.rotate(inner, verts=inner.verts, cent=Vector((0, 0, 0)), matrix=Matrix.Rotation(side * -0.5, 3, 'Y'))
        bmesh.ops.translate(inner, vec=Vector((side * 0.52, -0.03, 0.26)), verts=inner.verts)
        append(head, paint(inner, 2))
    append(head, paint(ellipsoid((0, -0.33, -0.2), (0.33, 0.26, 0.25)), 1))
    for side in (-1, 1):
        append(head, paint(ellipsoid((side * 0.3, -0.33, -0.08), (0.09, 0.05, 0.065)), 2))
    for dx, dz, r in ((0, 0.47, 0.09), (0.08, 0.44, 0.07), (-0.08, 0.45, 0.07)):
        append(head, paint(ball((dx, -0.05, dz), r), 0))
    mesh_object('ReindeerHead', head, [mats['deer'], mats['muzzle'], mats['cheek']], root)

    eyes = bmesh.new()
    for side in (-1, 1):
        append(eyes, paint(ball((side * 0.17, -0.4, 0.1), 0.075), 0))
        append(eyes, paint(ball((side * 0.17 + 0.025, -0.465, 0.14), 0.022), 1))
    append(eyes, paint(ball((0, -0.58, -0.1), 0.12, segments=24, rings=16), 2))
    append(eyes, paint(ball((0.03, -0.68, -0.06), 0.03), 1))
    smile = [(x, -0.555, -0.3 - 0.035 * (1 - (x / 0.09) ** 2)) for x in (i * 0.018 - 0.09 for i in range(11))]
    append(eyes, paint(tube(smile, width=0.02, thickness=0.026, up=(0, -1, 0), closed=False), 3))
    mesh_object('ReindeerFace', eyes, [mats['eye'], mats['fur'], mats['red_nose'], mats['mouth']], root)

    antlers = bmesh.new()
    for side in (-1, 1):
        base = Vector((side * 0.2, 0.06, 0.42))
        mid = Vector((side * 0.34, 0.1, 0.78))
        tip = Vector((side * 0.5, 0.12, 1.02))
        append(antlers, capsule(base, mid, 0.045))
        append(antlers, capsule(mid, tip, 0.04))
        append(antlers, capsule(mid, mid + Vector((-side * 0.12, -0.02, 0.24)), 0.035))
        append(antlers, capsule(base + Vector((side * 0.06, 0.02, 0.18)), base + Vector((side * 0.28, 0.0, 0.3)), 0.032))
    mesh_object('ReindeerAntlers', antlers, [mats['antler']], root)
    return root


# Край письма для оленёнка: плоскость-маска (Holdout) перед шеей, её верх — край
# письма на сайте. Всё за ней ниже края в кадре прозрачно: шея «уходит за письмо»,
# а копытца — перед маской, они держат письмо за край.
FAWN_EDGE_Z = 0.0
FAWN_EDGE_Y = -0.32


def holdout_material():
    mat = bpy.data.materials.new('FawnEdgeHoldout')
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    for node in list(nodes):
        nodes.remove(node)
    out = nodes.new('ShaderNodeOutputMaterial')
    hold = nodes.new('ShaderNodeHoldout')
    mat.node_tree.links.new(hold.outputs[0], out.inputs['Surface'])
    return mat


def build_fawn(mats, blink=False):
    """Оленёнок с письмом (условия участия, владелец 02.12.2026): выглядывает из-за
    письма и держит его копытцами за верхний край. Голова — как у оленя аватара,
    но детская: маленькие рожки, большие уши, крупные глазки, тёмный носик; на шее —
    красный шарф. blink — глаза закрыты дугами (второй кадр для моргания)."""
    root = empty('Fawn')
    head = bmesh.new()
    append(head, paint(ellipsoid((0, 0, 0.9), (0.5, 0.44, 0.47)), 0))
    for dx, dz, r in ((0, 1.36, 0.09), (0.085, 1.33, 0.07), (-0.085, 1.33, 0.07)):
        append(head, paint(ball((dx, -0.05, dz), r), 0))
    for side in (-1, 1):
        ear = ellipsoid((0, 0, 0), (0.27, 0.07, 0.125))
        bmesh.ops.rotate(ear, verts=ear.verts, cent=Vector((0, 0, 0)), matrix=Matrix.Rotation(side * -0.38, 3, 'Y'))
        bmesh.ops.translate(ear, vec=Vector((side * 0.56, 0.06, 1.12)), verts=ear.verts)
        append(head, paint(ear, 0))
        inner = ellipsoid((0, 0, 0), (0.17, 0.035, 0.07))
        bmesh.ops.rotate(inner, verts=inner.verts, cent=Vector((0, 0, 0)), matrix=Matrix.Rotation(side * -0.38, 3, 'Y'))
        bmesh.ops.translate(inner, vec=Vector((side * 0.58, 0.0, 1.12)), verts=inner.verts)
        append(head, paint(inner, 2))
    append(head, paint(ellipsoid((0, -0.33, 0.71), (0.3, 0.24, 0.22)), 1))
    for side in (-1, 1):
        append(head, paint(ellipsoid((side * 0.3, -0.33, 0.84), (0.09, 0.05, 0.062)), 2))
    mesh_object('FawnHead', head, [mats['deer'], mats['muzzle'], mats['cheek']], root)

    face = bmesh.new()
    for side in (-1, 1):
        cx = side * 0.18
        if blink:
            arc = [(cx + x, -0.418, 1.0 - 0.032 * (1 - (x / 0.09) ** 2))
                   for x in (i * 0.018 - 0.09 for i in range(11))]
            append(face, paint(tube(arc, width=0.026, thickness=0.03, up=(0, -1, 0), closed=False), 0))
        else:
            append(face, paint(ball((cx, -0.38, 1.0), 0.097), 0))
            append(face, paint(ball((cx + 0.032, -0.468, 1.05), 0.031), 1))
            append(face, paint(ball((cx - 0.024, -0.474, 0.962), 0.014), 1))
    append(face, paint(ball((0, -0.555, 0.79), 0.088, segments=24, rings=16), 2))
    append(face, paint(ball((0.026, -0.632, 0.822), 0.022), 1))
    smile = [(x, -0.548, 0.62 - 0.03 * (1 - (x / 0.08) ** 2)) for x in (i * 0.016 - 0.08 for i in range(11))]
    append(face, paint(tube(smile, width=0.02, thickness=0.024, up=(0, -1, 0), closed=False), 3))
    mesh_object('FawnFace', face, [mats['eye'], mats['fur'], mats['fawn_nose'], mats['mouth']], root)

    body = bmesh.new()
    append(body, paint(capsule((0, 0.08, 0.62), (0, 0.14, -0.7), 0.27), 0))
    append(body, paint(ellipsoid((0, -0.17, 0.1), (0.16, 0.11, 0.28)), 1))
    # Передние ноги: из-за письма вверх, через край вперёд, копытца перед письмом.
    for side in (-1, 1):
        shoulder = Vector((side * 0.33, -0.06, -0.45))
        elbow = Vector((side * 0.4, -0.38, 0.2))
        wrist = Vector((side * 0.42, -0.52, -0.03))
        append(body, paint(capsule(shoulder, elbow, 0.085), 0))
        append(body, paint(capsule(elbow, wrist, 0.078), 0))
        append(body, paint(ellipsoid((side * 0.42, -0.55, -0.1), (0.1, 0.092, 0.08)), 2))
    mesh_object('FawnBody', body, [mats['deer'], mats['muzzle'], mats['hoof']], root)

    scarf = bmesh.new()
    ring = [(0.31 * math.cos(a), 0.11 + 0.3 * math.sin(a) - 0.02, 0.42 + 0.05 * math.sin(a))
            for a in (i * 2 * math.pi / 40 for i in range(40))]
    append(scarf, paint(tube(ring, width=0.17, thickness=0.075, up=(0, 0, 1)), 0))
    for dz in (-0.045, 0.045):
        stripe = [(0.318 * math.cos(a), 0.11 + 0.308 * math.sin(a) - 0.02, 0.42 + dz + 0.05 * math.sin(a))
                  for a in (i * 2 * math.pi / 40 for i in range(40))]
        append(scarf, paint(tube(stripe, width=0.022, thickness=0.08, up=(0, 0, 1)), 1))
    tail = [(0.2, -0.28, 0.4), (0.24, -0.33, 0.27), (0.27, -0.36, 0.14)]
    append(scarf, paint(tube(tail, width=0.13, thickness=0.06, up=(0, -1, 0), closed=False), 0))
    mesh_object('FawnScarf', scarf, [mats['velvet'], mats['fur']], root)

    # Рожки — маленькие, «бархатные»: детёныш того же оленя, что на аватаре.
    antlers = bmesh.new()
    for side in (-1, 1):
        base = Vector((side * 0.19, 0.04, 1.28))
        tip = Vector((side * 0.29, 0.08, 1.58))
        mid = base.lerp(tip, 0.55)
        append(antlers, capsule(base, tip, 0.042))
        append(antlers, capsule(mid, mid + Vector((-side * 0.09, -0.01, 0.12)), 0.032))
    mesh_object('FawnAntlers', antlers, [mats['antler']], root)

    edge = bmesh.new()
    append(edge, cube((4.0, 0.02, 3.0), (0, FAWN_EDGE_Y, FAWN_EDGE_Z - 1.5), bevel=0.0, segments=1))
    mesh_object('FawnEdgeMask', edge, [mats['holdout']], root)
    return root


def write_fawn_edge(cam, path):
    """Где на кадре край письма (верх маски) — по нему сайт ставит оленёнка."""
    import json
    from bpy_extras.object_utils import world_to_camera_view
    scene = bpy.context.scene
    points = []
    for x in (-0.6, 0.0, 0.6):
        v = world_to_camera_view(scene, cam, Vector((x, FAWN_EDGE_Y, FAWN_EDGE_Z)))
        points.append([v.x * scene.render.resolution_x, (1 - v.y) * scene.render.resolution_y])
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump({'edge': points, 'size': [scene.render.resolution_x, scene.render.resolution_y]}, fh)


def build_big_tree(mats):
    """Пышная ёлка для правой стороны: семь ярусов, снег, шары, огоньки,
    золотая мишура, звезда и подарки."""
    root = empty('BigTree')
    bm = bmesh.new()
    append(bm, paint(cube((0.3, 0.3, 0.5), (0.0, 0.0, 0.25), bevel=0.03, segments=2), 0, smooth=False))
    mesh_object('BigTrunk', bm, [mats['trunk']], root)
    tiers = []
    base = 0.32
    for i in range(8):
        radius = 1.4 - i * 0.155
        height = 0.92 - i * 0.05
        tiers.append((radius, height, base))
        base += height * 0.5
    needles = bmesh.new()
    snow = bmesh.new()
    for i, (radius, height, z0) in enumerate(tiers):
        sub = jagged_cone(radius, height, segments=44, droop=0.13, spread=0.13, twist=i * 0.41)
        bmesh.ops.translate(sub, vec=Vector((0, 0, z0)), verts=sub.verts)
        append(needles, paint(fluff(sub, 0.02, 11.0), 0))
        cap = jagged_cone(radius * 0.5, height * 0.34, segments=44, spread=0.2, droop=0.05, twist=i * 0.41 + 0.07)
        bmesh.ops.scale(cap, vec=Vector((1.1, 1.1, 1.0)), verts=cap.verts)
        bmesh.ops.translate(cap, vec=Vector((0, 0, z0 + height * 0.5 + 0.006)), verts=cap.verts)
        append(snow, paint(fluff(cap, 0.014, 17.0), 0))
    mesh_object('BigNeedles', needles, [mats['needles']], root)
    mesh_object('BigSnow', snow, [mats['snow']], root)

    def surface(z, angle, out=0.04):
        # Ярусы перекрываются по высоте: снаружи — самый широкий из тех, что
        # покрывают эту высоту (первый попавшийся прятал бы игрушки в хвою).
        widths = [t[0] * (1 - (z - t[2]) / t[1]) for t in tiers if t[2] <= z <= t[2] + t[1]]
        r = max(0.06, max(widths, default=0.06) * 1.06) + out
        return (r * math.cos(angle), r * math.sin(angle), z)

    toys = bmesh.new()
    count = 0
    for i, (radius, height, z0) in enumerate(tiers[:-1]):
        for j in range(8 - i // 2):
            angle = -math.pi / 2 + (j - 3.5) * 0.45 + i * 0.37
            z = z0 + height * (0.14 + 0.1 * (j % 2))
            append(toys, paint(ball(surface(z, angle, 0.08), 0.12 - 0.008 * i, segments=20, rings=14), (count % 3) + 1))
            count += 1
    lights = 170
    top = tiers[-1][2] + tiers[-1][1]
    for k in range(lights):
        t = k / lights
        z = 0.38 + t * (top - 0.5)
        append(toys, paint(ball(surface(z, t * math.pi * 11, 0.07), 0.046, segments=12, rings=8), 4))
    tinsel = [surface(0.5 + t / 200 * (top - 0.7), t / 200 * math.pi * 6.5 + 1.0, 0.03) for t in range(201)]
    append(toys, paint(tube(tinsel, width=0.035, thickness=0.02, up=(0, 0, 1), closed=False), 5))
    star = star_shape(0.34, 0.14, 0.09)
    bmesh.ops.translate(star, vec=Vector((0, -0.04, top + 0.18)), verts=star.verts)
    append(toys, paint(star, 6, smooth=False))
    mesh_object('BigToys', toys, [mats['needles'], mats['wax'], mats['ribbon'], mats['toy_blue'], mats['bulb'],
                                  mats['ribbon'], mats['star']], root)

    gifts = bmesh.new()
    for (x, y, size, wrap, ribbon, rz) in ((-0.95, -0.45, 0.5, 0, 1, 0.3), (0.85, -0.5, 0.44, 2, 1, -0.25),
                                           (0.05, -1.0, 0.36, 3, 1, 0.1), (-0.45, -1.05, 0.3, 2, 4, -0.4),
                                           (0.55, -1.05, 0.26, 0, 4, 0.5)):
        append(gifts, gift_box(mats, (x, y, 0), size, wrap, ribbon, rot_z=rz))
    mesh_object('BigPresents', gifts, [mats['wrap'], mats['ribbon'], mats['toy_blue'], mats['green_wrap'],
                                       mats['snow']], root)
    return root


def build_small_fir(mats):
    """Заснеженная ёлочка для холмов фона — без игрушек, много снега."""
    root = empty('Fir')
    needles = bmesh.new()
    snow = bmesh.new()
    base = 0.18
    for i in range(5):
        radius = 0.95 - i * 0.17
        height = 0.8 - i * 0.07
        sub = jagged_cone(radius, height, segments=30, droop=0.12, spread=0.14, twist=i * 0.5)
        bmesh.ops.translate(sub, vec=Vector((0, 0, base)), verts=sub.verts)
        append(needles, paint(fluff(sub, 0.02, 11.0), 0))
        # Снег лежит на верхней стороне яруса почти до края, зелёные зубцы лап
        # выглядывают из-под него — ёлочка заснежена, а не полосата.
        cap = jagged_cone(radius * 0.93, height * 0.66, segments=30, spread=0.16, droop=0.04, twist=i * 0.5 + 0.11)
        bmesh.ops.translate(cap, vec=Vector((0, 0, base + height * 0.08 + 0.006)), verts=cap.verts)
        append(snow, paint(fluff(cap, 0.014, 15.0), 0))
        base += height * 0.55
    mesh_object('FirNeedles', needles, [mats['needles']], root)
    mesh_object('FirSnow', snow, [mats['snow']], root)
    return root


def wood_material():
    mat = bpy.data.materials.new('Wood')
    mat.use_nodes = True
    nodes = mat.node_tree.nodes
    links = mat.node_tree.links
    bsdf = next(n for n in nodes if n.type == 'BSDF_PRINCIPLED')
    bsdf.inputs['Roughness'].default_value = 0.7
    # Волокна вдоль досок: полосы по высоте (Z), мелкие и неровные. Полосы по X
    # давали вертикальную «гофру», как у картона.
    coords = nodes.new('ShaderNodeTexCoord')
    wave = nodes.new('ShaderNodeTexWave')
    wave.bands_direction = 'Z'
    wave.inputs['Scale'].default_value = 9.0
    wave.inputs['Distortion'].default_value = 3.5
    wave.inputs['Detail'].default_value = 3.0
    wave.inputs['Detail Scale'].default_value = 1.6
    links.new(coords.outputs['Object'], wave.inputs['Vector'])
    ramp = nodes.new('ShaderNodeValToRGB')
    ramp.color_ramp.elements[0].color = (*srgb('#7a4622'), 1.0)
    ramp.color_ramp.elements[1].color = (*srgb('#a9713f'), 1.0)
    links.new(wave.outputs[0], ramp.inputs[0])
    links.new(ramp.outputs[0], bsdf.inputs['Base Color'])
    mat.diffuse_color = (*srgb('#8b5a2b'), 1.0)
    return mat


def build_sign(mats):
    """Деревянная табличка на столбике в сугробе (надпись кладёт build_assets.py)."""
    root = empty('Sign')
    wood = bmesh.new()
    # Три горизонтальные доски с узкими щелями, за ними планка (в щелях темно),
    # на концах досок — шляпки гвоздей.
    board = bmesh.new()
    for z in (0.274, 0.0, -0.274):
        append(board, paint(cube((1.7, 0.1, 0.262), (0, 0, z), bevel=0.035, segments=3), 0))
        for x in (-0.76, 0.76):
            append(board, paint(ball((x, -0.052, z), 0.022), 1))
    append(board, paint(cube((1.6, 0.04, 0.8), (0, 0.05, 0), bevel=0.01, segments=1), 0))
    bmesh.ops.rotate(board, verts=board.verts, cent=Vector((0, 0, 0)), matrix=Matrix.Rotation(math.radians(-7), 3, 'Y'))
    bmesh.ops.translate(board, vec=Vector((0, 0, 1.25)), verts=board.verts)
    append(wood, board)
    post = cube((0.17, 0.13, 1.25), (0.05, 0.08, 0.55), bevel=0.03, segments=2)
    append(wood, paint(post, 0))
    mesh_object('SignWood', wood, [mats['wood'], mats['eye']], root)
    snow = bmesh.new()
    top = ellipsoid((0.05, 0.0, 1.67), (0.82, 0.09, 0.07), segments=36, rings=12)
    bmesh.ops.rotate(top, verts=top.verts, cent=Vector((0.05, 0, 1.67)), matrix=Matrix.Rotation(math.radians(-7), 3, 'Y'))
    append(snow, fluff(top, 0.012, 19.0))
    append(snow, fluff(ellipsoid((0.05, 0.05, 0.02), (0.6, 0.45, 0.16)), 0.01, 12.0))
    mesh_object('SignSnow', snow, [mats['snow']], root)
    return root


def build_presents(mats, side):
    """Подарки по углам карточки: большой и маленький, с бантами."""
    root = empty('Presents%s' % side)
    sub = bmesh.new()
    if side == 'left':
        append(sub, gift_box(mats, (0.0, 0.0, 0.0), 0.7, 0, 1, rot_z=0.35))
        append(sub, gift_box(mats, (0.72, -0.25, 0.0), 0.42, 2, 1, rot_z=-0.3))
    else:
        append(sub, gift_box(mats, (0.0, 0.0, 0.0), 0.72, 2, 1, rot_z=-0.3))
        append(sub, gift_box(mats, (-0.72, -0.22, 0.0), 0.4, 0, 3, rot_z=0.4))
    mesh_object('Presents', sub, [mats['green_wrap'], mats['ribbon'], mats['wrap'], mats['red_ribbon']], root)
    return root


def build_holly_corner(mats):
    root = empty('HollyCorner')
    bm = bmesh.new()
    append(bm, paint(holly_leaf(0.42, 0.18, math.radians(150)), 0))
    append(bm, paint(holly_leaf(0.4, 0.17, math.radians(30)), 0))
    append(bm, paint(holly_leaf(0.34, 0.15, math.radians(95)), 0))
    for dx, dz in ((0.0, 0.0), (0.06, 0.035), (-0.05, 0.04)):
        append(bm, paint(ball((dx, -0.05, dz), 0.055), 1))
    mesh_object('HollyCorner', bm, [mats['holly'], mats['berry']], root)
    return root



# ─────────────────────────────────────────────────────────────── свет, камера, выгрузка

def lights(target=(0.0, 0.0, 0.0)):
    def area(name, location, energy, size, color=(1.0, 0.98, 0.95)):
        data = bpy.data.lights.new(name, 'AREA')
        data.energy = energy
        data.size = size
        data.color = color
        obj = bpy.data.objects.new(name, data)
        obj.location = location
        direction = Vector(target) - Vector(location)
        obj.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()
        bpy.context.scene.collection.objects.link(obj)
        return obj
    return [
        area('Key', (-4.2, -2.6, 3.6), 300, 3.0),
        area('Fill', (4.0, -3.4, 0.6), 80, 5.0, (0.92, 0.95, 1.0)),
        area('Rim', (0.5, 4.0, 3.0), 220, 3.0),
    ]


def camera(location, target, lens=70):
    data = bpy.data.cameras.new('Camera')
    data.lens = lens
    obj = bpy.data.objects.new('Camera', data)
    obj.location = location
    direction = Vector(target) - Vector(location)
    obj.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.scene.camera = obj
    return obj


def write_board_quad(cam, path):
    """Углы лицевой стороны доски таблички на кадре — по ним build_assets.py
    кладёт надпись (в пикселях кадра, от верхнего левого угла)."""
    import json
    from bpy_extras.object_utils import world_to_camera_view
    scene = bpy.context.scene
    rot = Matrix.Rotation(math.radians(-7), 3, 'Y')
    corners = []
    for x, z in ((-0.85, 0.41), (0.85, 0.41), (0.85, -0.41), (-0.85, -0.41)):
        p = rot @ Vector((x, -0.051, z)) + Vector((0, 0, 1.25))
        v = world_to_camera_view(scene, cam, p)
        corners.append([v.x * scene.render.resolution_x, (1 - v.y) * scene.render.resolution_y])
    with open(path, 'w', encoding='utf-8') as fh:
        json.dump({'corners': corners, 'size': [scene.render.resolution_x, scene.render.resolution_y]}, fh)


def render(path):
    bpy.context.scene.render.filepath = path
    bpy.ops.render.render(write_still=True)
    print('rendered', path)


def select_tree(root):
    for obj in bpy.context.scene.objects:
        obj.select_set(False)
    stack = [root]
    while stack:
        obj = stack.pop()
        obj.select_set(True)
        stack.extend(obj.children)
    bpy.context.view_layer.objects.active = root


def export_glb(root, path):
    select_tree(root)
    bpy.ops.export_scene.gltf(
        filepath=path, export_format='GLB', use_selection=True, export_yup=True,
        export_apply=True, export_materials='EXPORT', export_texcoords=False,
        export_normals=True, export_cameras=False, export_lights=False,
        export_animations=False, export_extras=False,
    )
    print('exported', path, os.path.getsize(path))


def materials():
    return {
        'letter': material('LetterPaper', '#fbfaf6', roughness=0.9),
        'ink': material('Ink', '#c3c9d4', roughness=0.8),
        'wax': material('Wax', '#a3162a', roughness=0.32, coat=0.35),
        'holly': material('Holly', '#1f6b3a', roughness=0.38, coat=0.25),
        'berry': material('Berry', '#cf1f24', roughness=0.25, coat=0.4),
        'wrap': material('Wrap', '#c6182f', roughness=0.48, sheen=0.2),
        'ribbon': material('Ribbon', '#dcae4a', roughness=0.3, metallic=0.75),
        'trunk': material('Trunk', '#6b4226', roughness=0.85),
        'needles': material('Needles', '#1e6b3c', roughness=0.62, sheen=0.25),
        'snow': material('Snow', '#f8fafc', roughness=0.7, sheen=0.3),
        'toy_blue': material('ToyBlue', '#2b59c3', roughness=0.22, metallic=0.55),
        'bulb': material('Bulb', '#ffe8a3', roughness=0.4, emission='#ffd27a', emission_strength=6.0),
        'star': material('Star', '#f5c542', roughness=0.25, metallic=0.6, emission='#ffcf4d', emission_strength=2.2),
        'velvet': material('Velvet', '#c1121f', roughness=0.55, sheen=0.7),
        'fur': material('Fur', '#fbfbf8', roughness=0.9, sheen=0.6),
        'cheek': material('Cheek', '#f29c9c', roughness=0.6),
        'eye': material('Eye', '#2d211c', roughness=0.25, coat=0.5),
        'mouth': material('Mouth', '#7a1f2b', roughness=0.5),
        'green_wrap': material('GreenWrap', '#1f8b4c', roughness=0.45, sheen=0.2),
        'red_ribbon': material('RedRibbon', '#d62839', roughness=0.35, sheen=0.3),
        'deer': material('Deer', '#8a5536', roughness=0.7, sheen=0.3),
        'muzzle': material('Muzzle', '#e1bf98', roughness=0.7, sheen=0.2),
        'red_nose': material('RedNose', '#e2152f', roughness=0.18, coat=0.8),
        'antler': material('Antler', '#caa279', roughness=0.6),
        'fawn_nose': material('FawnNose', '#3a2419', roughness=0.2, coat=0.8),
        'hoof': material('Hoof', '#4a3227', roughness=0.45, coat=0.2),
        'holdout': holdout_material(),
        'wood': wood_material(),
        # Бумага конверта матовая: с roughness 0.5 плоскость, повёрнутая к камере,
        # в WebGL отражала светлое окружение сцены целиком и розовела.
        'env_red': material('EnvelopeRed', '#cc2136', roughness=0.85, sheen=0.35),
        'env_liner': material('EnvelopeLiner', '#fff4de', roughness=0.8),
        'env_gold': material('EnvelopeGold', '#d9a640', roughness=0.28, metallic=0.85),
    }


def main():
    os.makedirs(OUTDIR, exist_ok=True)

    def want(key):
        return not ONLY or key in ONLY

    if want('envelope'):
        reset_scene()
        mats = materials()
        envelope = build_envelope(mats)
        export_glb(envelope, os.path.join(OUTDIR, 'santa-envelope.glb'))
        lights()
        camera((0.0, -7.2, 0.25), (0.0, 0.0, 0.0), lens=85)
        render(os.path.join(OUTDIR, 'envelope.png'))

    # Хоровод без WebGL: тот же конверт печатью к зрителю, по цвету на картинку.
    if want('letters'):
        for key, color in LETTER_COLORS:
            reset_scene()
            mats = materials()
            bsdf = next(n for n in mats['env_red'].node_tree.nodes if n.type == 'BSDF_PRINCIPLED')
            bsdf.inputs['Base Color'].default_value = (*srgb(color), 1.0)
            build_envelope(mats)
            lights()
            camera((0.0, -7.2, 0.25), (0.0, 0.0, 0.0), lens=85)
            render(os.path.join(OUTDIR, 'envelope-%s.png' % key))

    if want('hat'):
        reset_scene()
        build_hat(materials())
        lights((0.0, 0.0, 0.5))
        camera((1.6, -4.2, 1.6), (0.25, 0.0, 0.55), lens=60)
        render(os.path.join(OUTDIR, 'hat.png'))

    if want('reindeer'):
        reset_scene()
        build_reindeer(materials())
        lights((0.0, 0.0, 0.2))
        camera((0.0, -4.6, 0.55), (0.0, 0.0, 0.22), lens=60)
        render(os.path.join(OUTDIR, 'reindeer.png'))

    # Оленёнок с письмом условий: два кадра одной камерой (открытые и закрытые глаза).
    if want('fawn'):
        for blink in (False, True):
            reset_scene()
            build_fawn(materials(), blink=blink)
            lights((0.0, 0.0, 0.6))
            cam = camera((0.0, -6.4, 0.95), (0.0, 0.0, 0.58), lens=72)
            render(os.path.join(OUTDIR, 'fawn-blink.png' if blink else 'fawn.png'))
            if not blink:
                write_fawn_edge(cam, os.path.join(OUTDIR, 'fawn.json'))

    if want('bigtree'):
        scene = reset_scene()
        scene.render.resolution_x = int(SIZE * 0.82)
        scene.render.resolution_y = SIZE
        build_big_tree(materials())
        lights((0.0, 0.0, 1.6))
        camera((0.0, -10.4, 2.4), (0.0, 0.0, 1.7), lens=58)
        render(os.path.join(OUTDIR, 'bigtree.png'))

    if want('fir'):
        scene = reset_scene()
        scene.render.resolution_x = int(SIZE * 0.72)
        scene.render.resolution_y = SIZE
        build_small_fir(materials())
        lights((0.0, 0.0, 1.0))
        camera((0.0, -7.0, 2.9), (0.0, 0.0, 1.05), lens=58)
        render(os.path.join(OUTDIR, 'fir.png'))

    if want('sign'):
        reset_scene()
        build_sign(materials())
        lights((0.0, 0.0, 1.1))
        cam = camera((0.7, -5.2, 1.4), (0.05, 0.0, 1.0), lens=55)
        render(os.path.join(OUTDIR, 'sign.png'))
        write_board_quad(cam, os.path.join(OUTDIR, 'sign.json'))

    if want('presents'):
        for side in ('left', 'right'):
            reset_scene()
            build_presents(materials(), side)
            lights((0.0, 0.0, 0.3))
            camera((0.4 if side == 'left' else -0.4, -4.4, 1.6), (0.25 if side == 'left' else -0.25, 0.0, 0.32), lens=60)
            render(os.path.join(OUTDIR, 'presents-%s.png' % side))

    if want('holly'):
        reset_scene()
        build_holly_corner(materials())
        lights((0.0, 0.0, 0.0))
        camera((0.0, -3.0, 0.0), (0.0, 0.0, 0.0), lens=70)
        render(os.path.join(OUTDIR, 'holly.png'))


main()
