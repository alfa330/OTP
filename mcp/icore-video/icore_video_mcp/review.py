"""Проверка готового файла: лист миниатюр из САМОГО mp4 (не из сцены) — по кадру на середину каждой реплики
и на каждый стык картинок, с временем и номером сцены. Смотрится глазами модели до сдачи ролика."""
import os
import subprocess

from PIL import Image, ImageDraw

from . import ff, visuals


def grab(video, t, width):
    """Кадр готового файла в момент t (с) шириной width."""
    raw = subprocess.run([ff.ffmpeg(), '-v', 'error', '-ss', f'{max(0.0, t):.3f}', '-i', video, '-frames:v', '1',
                          '-vf', f'scale={width}:-2', '-f', 'image2pipe', '-vcodec', 'png', '-'],
                         capture_output=True, creationflags=ff._CREATE_NO_WINDOW).stdout
    if not raw:
        return None
    from io import BytesIO
    return Image.open(BytesIO(raw)).convert('RGB')


def points(timeline, limit=24):
    """(время, подпись) — середины реплик и стыки картинок, не больше limit."""
    out = []
    for item in timeline['items']:
        out.append(((item['s'] + item['e']) / 2, item['id']))
    if len(out) > limit:
        step = len(out) / limit
        out = [out[int(i * step)] for i in range(limit)]
    return out


def sheet(video, timeline, out_path, landscape=True, limit=24):
    marks = points(timeline, limit)
    thumb_w = 384 if landscape else 216
    cols = 4 if landscape else 6
    thumbs = []
    for t, label in marks:
        img = grab(video, t, thumb_w)
        if img is not None:
            thumbs.append((img, f'{label} · {int(t // 60)}:{t % 60:04.1f}'))
    if not thumbs:
        return None
    th = thumbs[0][0].height
    pad, label_h = 10, 24
    rows = (len(thumbs) + cols - 1) // cols
    canvas = Image.new('RGB', (cols * (thumb_w + pad) + pad, rows * (th + label_h + pad) + pad), (241, 245, 249))
    draw = ImageDraw.Draw(canvas)
    face = visuals.font(600, 15)
    for k, (img, label) in enumerate(thumbs):
        x = pad + (k % cols) * (thumb_w + pad)
        y = pad + (k // cols) * (th + label_h + pad)
        canvas.paste(img, (x, y))
        draw.text((x + 2, y + th + 4), label, font=face, fill=(51, 65, 85))
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    canvas.save(out_path)
    return out_path
