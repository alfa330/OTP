"""Раскладка по времени, кадры и сборка mp4.

Раскладка — как в скилле video (vidkit/timeline.py): пауза ПЕРЕД репликой (gap; у первой — lead, у первой
в новой главе — chapter_gap), запас ПОСЛЕ (hold), хвост в конце. Сцена без голоса — silent (секунды).

Кадр — функция времени: какая картинка (смена — наплывом 0,35 с в паузе перед репликой), где камера
(приближение к участку — плавно, 0,8 с), какие кольца подсветки горят (с нужного слова до конца реплики
или до другого слова), подпись (если включена). Одинаковые подряд кадры не перерисовываются. Кадры идут
в ffmpeg (x264), звук — отдельно: реплики на своих местах, громкость −16 LUFS, истинный пик ≤ −1,5 dBTP
(ровное усиление и мягкий ограничитель — как в скилле: динамический loudnorm «дышит» между репликами).
Главы и обложка — в том же проходе, что и звук.
"""
import json
import math
import os

import numpy as np
from PIL import Image

from . import audio, ff, visuals

FPS = 30
LEAD, GAP, CHAPTER_GAP, TAIL = 0.6, 0.45, 0.9, 1.6
XFADE = 0.35
CAMERA_MOVE = 0.8
RING_IN, RING_OUT = 0.18, 0.25
RING_PAD = 10          # отступ кольца от элемента, px кадра 1080p
SR = audio.SR


def build_timeline(scenes, clips):
    """scenes — сцены проекта, clips — {id: {'duration', 'words', 'f32'}} → раскладка."""
    t = 0.0
    items, chapters, prev_chapter = [], [], None
    for i, scene in enumerate(scenes):
        chapter = scene.get('chapter') or prev_chapter or ''
        new_chapter = chapter != prev_chapter
        gap = scene.get('gap')
        if gap is None:
            gap = LEAD if i == 0 else (CHAPTER_GAP if new_chapter else GAP)
        gap = max(0.0, float(gap))
        t += gap
        if scene.get('silent'):
            d, words, f32 = float(scene['silent']), [], None
        else:
            clip = clips[scene['id']]
            d, words, f32 = float(clip['duration']), clip['words'], clip['f32']
        item = {'id': scene['id'], 'i': i, 'gap': gap, 's': round(t, 3), 'd': round(d, 3), 'e': round(t + d, 3),
                'words': words, 'f32': f32, 'text': scene.get('text') or '', 'chapter': chapter,
                'silent': bool(scene.get('silent'))}
        if new_chapter and chapter:
            chapters.append({'title': chapter, 's': 0.0 if i == 0 else round(max(0.0, t - min(0.6, gap)), 3)})
        t = item['e'] + max(0.0, float(scene.get('hold') or 0))
        item['end'] = round(t, 3)
        items.append(item)
        prev_chapter = chapter
    total = round(t + TAIL, 3)
    return {'items': items, 'chapters': chapters, 'total': total}


def _ease(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def _camera_rect(target, size, pad=0.08):
    """Участок кадра под приближение: с полями и в пропорциях кадра, в пределах холста."""
    width, height = size
    x, y, w, h = target
    w2, h2 = w * (1 + pad * 2), h * (1 + pad * 2)
    aspect = width / height
    if w2 / h2 < aspect:
        w2 = h2 * aspect
    else:
        h2 = w2 / aspect
    w2, h2 = min(w2, width), min(h2, height)
    cx, cy = x + w / 2, y + h / 2
    x0 = min(max(0.0, cx - w2 / 2), width - w2)
    y0 = min(max(0.0, cy - h2 / 2), height - h2)
    return (x0, y0, w2, h2)


class Plan:
    """Всё, что нужно кадру в момент t: картинки сцен, камера, кольца, подписи."""

    def __init__(self, scenes, timeline, visual_of, size, captions=False):
        self.size = size
        self.u = min(size) / 1080.0
        self.total = timeline['total']
        self.items = timeline['items']
        self.full = (0.0, 0.0, float(size[0]), float(size[1]))
        self.captions = captions
        self.visual_of = visual_of               # индекс сцены → (ключ картинки, Visual)
        self.segments = []                      # (начало показа, ключ картинки, индекс сцены)
        prev_key = None
        for item in self.items:
            key, _visual = visual_of(item['i'])
            if key != prev_key:
                start = 0.0 if not self.segments else item['s'] - item['gap']
                self.segments.append((start, key, item['i']))
                prev_key = key
        self.cameras = []                       # по сцене: (t0, t1, from_rect, to_rect)
        self.rings = []                         # (t_on, t_off, canvas rect, ключ картинки)
        self.caption_spans = []                 # (t_on, t_off, текст)
        camera = self.full
        prev_key = None
        for idx, item in enumerate(self.items):
            scene = scenes[item['i']]
            key, visual = visual_of(item['i'])
            start = item['s'] - item['gap']
            end = self.items[idx + 1]['s'] - self.items[idx + 1]['gap'] if idx + 1 < len(self.items) else self.total
            words = item['words']
            if key != prev_key:
                camera = self.full
            target = self.full
            move_at, on_word = item['s'] - min(item['gap'], 0.3), False
            zoom = scene.get('zoom')
            if zoom:
                rect = zoom.get('rect') if isinstance(zoom, dict) else zoom
                target = _camera_rect(visual.to_canvas(rect), size)
                if isinstance(zoom, dict) and zoom.get('at'):
                    found = audio.find_word(words, zoom['at'])
                    if found is not None:
                        move_at, on_word = item['s'] + found - 0.15, True
            if key != prev_key and not on_word:
                # Новая картинка приходит уже с нужной камерой (наплыв идёт в паузе до реплики).
                self.cameras.append((start, start, target, target))
            elif key != prev_key:
                # Приближение «на слове»: сначала весь экран, на слове — плавно к участку.
                self.cameras.append((start, start, self.full, self.full))
                self.cameras.append((move_at, move_at + CAMERA_MOVE, self.full, target))
            else:
                self.cameras.append((max(start, move_at), max(start, move_at) + CAMERA_MOVE, camera, target))
            camera = target
            for mark in scene.get('highlight') or []:
                t_on = item['s'] + 0.1
                if mark.get('at'):
                    found = audio.find_word(words, mark['at'])
                    if found is not None:
                        t_on = item['s'] + found - 0.05
                t_off = min(item['end'], end) - 0.05
                until = mark.get('until')
                if until and until != 'end':
                    found = audio.find_word(words, until, after=max(0.0, t_on - item['s']))
                    if found is not None:
                        t_off = item['s'] + found
                if t_off - t_on > 0.2:
                    self.rings.append((t_on, t_off, visual.to_canvas(mark['rect']), key))
            if captions and not item['silent'] and item['text']:
                self.caption_spans.append((item['s'] - 0.1, item['e'] + 0.15, item['text']))
            prev_key = key

    def segment_at(self, t):
        current = 0
        for i, (start, _key, _scene) in enumerate(self.segments):
            if start <= t + 1e-9:
                current = i
        return current

    def camera_at(self, t):
        """Камера в момент t: движения идут по порядку, последнее начавшееся решает."""
        rect = self.full
        for t0, t1, a, b in self.cameras:
            if t < t0:
                break
            if t >= t1 or t1 <= t0:
                rect = b
            else:
                k = _ease((t - t0) / (t1 - t0))
                rect = tuple(a[j] + (b[j] - a[j]) * k for j in range(4))
        return rect


def _view(image, cam, size):
    if abs(cam[0]) < 1e-3 and abs(cam[1]) < 1e-3 and abs(cam[2] - size[0]) < 1e-3 and abs(cam[3] - size[1]) < 1e-3:
        return image
    x, y, w, h = cam
    return image.transform(size, Image.EXTENT, (x, y, x + w, y + h), Image.BICUBIC)


def _to_view(rect, cam, size):
    x, y, w, h = rect
    cx, cy, cw, ch = cam
    kx, ky = size[0] / cw, size[1] / ch
    return ((x - cx) * kx, (y - cy) * ky, w * kx, h * ky)


class FrameMaker:
    def __init__(self, plan):
        self.plan = plan
        self._last_key = None
        self._last_bytes = None

    def _state(self, t):
        plan = self.plan
        seg = plan.segment_at(t)
        start, key, scene_index = plan.segments[seg]
        alpha, prev = 1.0, None
        if seg > 0 and t < start + XFADE:
            alpha = _ease((t - start) / XFADE)
            prev = seg - 1
        cam = plan.camera_at(t)
        prev_cam = plan.camera_at(start - 1e-3) if prev is not None else None
        rings = []
        for t_on, t_off, rect, owner_key in plan.rings:
            # Кольцо — только поверх своей картинки: на чужой оно стояло бы не там.
            if t_on - 0.01 <= t <= t_off + RING_OUT and owner_key == key:
                a = min(1.0, (t - t_on) / RING_IN) if t < t_on + RING_IN else 1.0
                if t > t_off:
                    a = min(a, 1.0 - (t - t_off) / RING_OUT)
                if a > 0.02:
                    rings.append((rect, round(a * 32) / 32))
        caption = None
        for t_on, t_off, text in plan.caption_spans:
            if t_on <= t <= t_off + 0.2:
                a = min(1.0, (t - t_on) / 0.2, 1.0 - max(0.0, t - t_off) / 0.2)
                if a > 0.02:
                    caption = (text, round(a * 16) / 16)
        cam_key = tuple(round(v * 4) / 4 for v in cam)
        prev_key = tuple(round(v * 4) / 4 for v in prev_cam) if prev_cam else None
        state = (seg, prev, round(alpha * 64) / 64, cam_key, prev_key,
                 tuple((tuple(round(v, 1) for v in r), a) for r, a in rings), caption)
        return state, cam, prev_cam

    def frame(self, t):
        state, cam, prev_cam = self._state(t)
        if state == self._last_key:
            return self._last_bytes
        plan = self.plan
        seg, prev, alpha, _ck, _pk, rings, caption = state
        size = plan.size
        _start, _key, scene_index = plan.segments[seg]
        img = _view(plan.visual_of(scene_index)[1].image, cam, size)
        if prev is not None and alpha < 1.0:
            prev_scene = plan.segments[prev][2]
            under = _view(plan.visual_of(prev_scene)[1].image, prev_cam, size)
            img = Image.blend(under, img, alpha)
        if rings or caption:
            img = img.copy()
            u100 = int(round(plan.u * 100))
            pad = RING_PAD * plan.u
            for rect, a in rings:
                x, y, w, h = _to_view(rect, cam, size)
                x, y, w, h = x - pad, y - pad, w + pad * 2, h + pad * 2
                sprite, off = visuals.ring_sprite(max(4, int(round(w))), max(4, int(round(h))), u100)
                if a < 1.0:
                    sprite = sprite.copy()
                    sprite.putalpha(sprite.getchannel('A').point(lambda v, a=a: int(v * a)))
                img.paste(sprite, (int(round(x)) - off, int(round(y)) - off), sprite)
            if caption:
                text, a = caption
                sprite = visuals.caption_sprite(text, size[0], u100)
                if a < 1.0:
                    sprite = sprite.copy()
                    sprite.putalpha(sprite.getchannel('A').point(lambda v, a=a: int(v * a)))
                img.paste(sprite, ((size[0] - sprite.width) // 2, size[1] - int(60 * plan.u) - sprite.height), sprite)
        data = img.convert('RGB').tobytes()
        self._last_key, self._last_bytes = state, data
        return data

    def image(self, t):
        width, height = self.plan.size
        return Image.frombytes('RGB', (width, height), self.frame(t))


def render_video(plan, out_path, progress=None):
    """Кадры → H.264 без звука."""
    width, height = plan.size
    frames = int(math.ceil(plan.total * FPS))
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    tmp = out_path + '.part.mp4'
    proc = ff.popen(['-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{width}x{height}', '-r', str(FPS), '-i', '-',
                     '-c:v', 'libx264', '-preset', 'medium', '-crf', '19', '-pix_fmt', 'yuv420p',
                     '-movflags', '+faststart', tmp])
    maker = FrameMaker(plan)
    try:
        for n in range(frames):
            proc.stdin.write(maker.frame(n / FPS))
            if progress and n % (FPS * 5) == 0:
                progress(n, frames)
        proc.stdin.close()
        err = proc.stderr.read().decode('utf-8', 'replace')
        if proc.wait() != 0:
            raise RuntimeError(f'ffmpeg не собрал видео: {err[-400:]}')
    except BaseException:
        proc.kill()
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    os.replace(tmp, out_path)
    return frames


def mix_voice(timeline):
    total = float(timeline['total'])
    mix = np.zeros(int(round(total * SR)) + SR)
    for item in timeline['items']:
        if item['silent'] or not item.get('f32'):
            continue
        x = np.fromfile(item['f32'], '<f4').astype(np.float64)
        i0 = int(round(item['s'] * SR))
        mix[i0:i0 + len(x)] += x[:max(0, len(mix) - i0)]
    return mix[:int(round(total * SR))]


def master(mix, build_dir, target=-16.0):
    raw = os.path.join(build_dir, 'voice_raw.f32')
    mix.astype('<f4').tofile(raw)
    raw_in = ['-f', 'f32le', '-ar', str(SR), '-ac', '1', '-i', raw]
    err = ff.stderr_of([*raw_in, '-af', 'loudnorm=I=-16:TP=-1.5:LRA=11:print_format=json', '-f', 'null', '-'])
    measured = json.loads(err[err.rindex('{'):err.rindex('}') + 1])
    gain_db = target - float(measured['input_i'])
    af = (f'volume={gain_db:.2f}dB,aresample=192000,alimiter=limit=0.80:attack=2:release=60:level=false,'
          f'aresample={SR}')
    out = os.path.join(build_dir, 'voice.wav')
    ff.run([*raw_in, '-af', af, '-ar', str(SR), '-c:a', 'pcm_f32le', out])
    os.remove(raw)
    return out


def unique_path(path, marker):
    """Не затирать чужой файл: свой прошлый вывод (по отметке) — можно, чужой — с суффиксом « (2)»."""
    if not os.path.exists(path):
        return path
    if os.path.exists(marker):
        with open(marker, encoding='utf-8') as fh:
            if fh.read().strip() == path:
                return path
    stem, ext = os.path.splitext(path)
    k = 2
    while os.path.exists(f'{stem} ({k}){ext}'):
        k += 1
    return f'{stem} ({k}){ext}'


def assemble(video_path, voice_path, timeline, title, comment, out_path, build_dir, cover_at=None):
    total = float(timeline['total'])
    cover = os.path.join(build_dir, 'cover.jpg')
    cover_at = min(max(0.0, float(cover_at if cover_at is not None else 1.0)), max(0.0, total - 0.1))
    ff.run(['-ss', f'{cover_at:.3f}', '-i', video_path, '-frames:v', '1', '-q:v', '2', cover])
    meta = [';FFMETADATA1', f'title={title}', 'artist=iCORE', f'comment={comment}']
    chapters = timeline.get('chapters') or []
    for i, ch in enumerate(chapters):
        start = int(ch['s'] * 1000)
        end = int((chapters[i + 1]['s'] if i + 1 < len(chapters) else total) * 1000)
        meta += ['[CHAPTER]', 'TIMEBASE=1/1000', f'START={start}', f'END={end}', f'title={ch["title"]}']
    meta_path = os.path.join(build_dir, 'chapters.ffmeta')
    with open(meta_path, 'w', encoding='utf-8') as fh:
        fh.write('\n'.join(line.replace('\n', ' ') for line in meta) + '\n')
    tmp = out_path + '.part.mp4'
    ff.run(['-i', video_path, '-i', voice_path, '-i', meta_path, '-i', cover,
            '-map', '0:v', '-map', '1:a', '-map', '3:v', '-map_metadata', '2', '-map_chapters', '2',
            '-c:v:0', 'copy', '-c:a', 'aac', '-b:a', '192k', '-ar', str(SR), '-c:v:1', 'copy',
            '-disposition:v:1', 'attached_pic', '-metadata:s:a:0', 'language=rus',
            '-movflags', '+faststart', tmp])
    os.replace(tmp, out_path)
    return out_path
