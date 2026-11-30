"""Проект ролика: сцены, оценка стоимости, озвучка через портал и сборка.

Сцена — одна реплика (одно действие на экране, 1–2 предложения) и картинка к ней:

    {"id": "a1", "chapter": "Вход", "text": "Откройте портал и введите логин.",
     "speech": "Откройте портал Ай-ко́р и введите логин.",      # как произносить (необязательно)
     "voice": "Kore",                                          # другой голос только для этой реплики
     "visual": {"type": "image", "path": "~/Desktop/login.png", "frame": "window", "window_title": "iCORE"},
     "highlight": [{"rect": [0.31, 0.42, 0.38, 0.07], "at": "логин"}],   # кольцо с этого слова
     "zoom": {"rect": [0.25, 0.30, 0.5, 0.4], "at": "введите"},           # приближение
     "gap": 0.6, "hold": 0.4}
    {"id": "p1", "silent": 2.0, "visual": {"type": "slide", "title": "Готово"}}

Картинка без visual — та же, что у предыдущей сцены (несколько реплик над одним экраном). Прямоугольники —
в пикселях исходной картинки или долями 0…1.
"""
import base64
import json
import os
import re
import threading
import time

import numpy as np

from . import audio, ff, render, review, store, visuals
from .portal import PortalError

MAX_TEXT = 600
ID_RE = re.compile(r'^[A-Za-z0-9_\-]{1,32}$')
EST_AUDIO_PER_TOK = 20.0 / 1e6       # тариф TTS у Google (как считает сервер портала)
EST_TEXT_PER_TOK = 1.0 / 1e6
TOK_PER_S = 25
_locks = {}
_locks_guard = threading.Lock()


class ProjectError(ValueError):
    pass


def _lock(slug):
    with _locks_guard:
        return _locks.setdefault(slug, threading.Lock())


def project_dir(slug, *parts):
    return store.path('projects', slug, *parts)


def load(slug):
    data = store.read_json(project_dir(str(slug or ''), 'project.json'))
    if not data:
        raise ProjectError(f'нет ролика «{slug}» — список: video_list')
    return data


def save(project):
    project['updated'] = time.strftime('%Y-%m-%d %H:%M:%S')
    store.write_json(project_dir(project['slug'], 'project.json'), project)


def list_projects():
    root = store.path('projects')
    out = []
    if not os.path.isdir(root):
        return out
    for slug in sorted(os.listdir(root)):
        data = store.read_json(os.path.join(root, slug, 'project.json'))
        if data:
            out.append(data)
    out.sort(key=lambda p: p.get('updated') or '', reverse=True)
    return out


# ── сцены ────────────────────────────────────────────────────────────────────
def _rect(value, where):
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ProjectError(f'{where}: прямоугольник — [x, y, ширина, высота]')
    try:
        rect = [float(v) for v in value]
    except (TypeError, ValueError) as exc:
        raise ProjectError(f'{where}: прямоугольник — четыре числа') from exc
    if rect[2] <= 0 or rect[3] <= 0:
        raise ProjectError(f'{where}: ширина и высота больше нуля')
    return rect


def _visual(spec, where):
    if not isinstance(spec, dict):
        raise ProjectError(f'{where}: visual — объект {{"type": "slide" | "image" | "pdf", …}}')
    kind = str(spec.get('type') or 'slide')
    out = {'type': kind}
    if kind == 'slide':
        for key in ('title', 'subtitle', 'kicker', 'plate'):
            if spec.get(key):
                out[key] = str(spec[key]).strip()[:300]
        bullets = spec.get('bullets') or []
        if isinstance(bullets, str):
            bullets = [bullets]
        out['bullets'] = [str(b).strip()[:300] for b in bullets if str(b).strip()][:8]
        if not (out.get('title') or out['bullets'] or out.get('subtitle')):
            raise ProjectError(f'{where}: у слайда нужен title, subtitle или bullets')
    elif kind in ('image', 'pdf'):
        path = os.path.abspath(os.path.expanduser(str(spec.get('path') or '')))
        if not os.path.isfile(path):
            raise ProjectError(f'{where}: нет файла {path}')
        out['path'] = path
        if kind == 'image' and not path.lower().endswith(visuals.IMAGE_TYPES):
            raise ProjectError(f'{where}: {os.path.basename(path)} — не картинка (PNG, JPG, WebP)')
        if kind == 'pdf':
            out['page'] = int(spec.get('page') or 1)
        frame = spec.get('frame')
        if frame:
            if frame not in ('window', 'plain', 'full', 'slide'):
                raise ProjectError(f'{where}: frame — window, plain, full или slide')
            out['frame'] = frame
        if spec.get('window_title'):
            out['window_title'] = str(spec['window_title'])[:80]
    else:
        raise ProjectError(f'{where}: неизвестный вид картинки «{kind}» — slide, image или pdf')
    return out


def _seconds(value, where, low, high):
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ProjectError(f'{where}: число секунд') from exc
    if not low <= number <= high:
        raise ProjectError(f'{where}: от {low} до {high} с')
    return number


def normalize_scenes(raw):
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError as exc:
            raise ProjectError('scenes — список сцен (JSON)') from exc
    if not isinstance(raw, list) or not raw:
        raise ProjectError('scenes — непустой список сцен')
    if len(raw) > 200:
        raise ProjectError('больше 200 сцен — разбейте ролик на несколько')
    scenes, seen = [], set()
    for n, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise ProjectError(f'сцена {n}: объект с полями text, visual …')
        scene_id = str(item.get('id') or f's{n}')
        if not ID_RE.match(scene_id) or scene_id in seen:
            raise ProjectError(f'сцена {n}: id «{scene_id}» — латиница, цифры, «-», «_», без повторов')
        seen.add(scene_id)
        where = f'сцена {scene_id}'
        scene = {'id': scene_id}
        if item.get('silent') is not None:
            scene['silent'] = _seconds(item['silent'], f'{where}: silent', 0.2, 30)
            if item.get('text'):
                scene['text'] = str(item['text']).strip()[:MAX_TEXT]
        else:
            text = str(item.get('text') or '').strip()
            if not text:
                raise ProjectError(f'{where}: нужен text (что говорит диктор) или silent (пауза без голоса)')
            if len(text) > MAX_TEXT or len(str(item.get('speech') or '')) > MAX_TEXT:
                raise ProjectError(f'{where}: реплика длиннее {MAX_TEXT} знаков — разбейте её')
            scene['text'] = text
            if item.get('speech'):
                scene['speech'] = str(item['speech']).strip()
            if item.get('voice'):
                scene['voice'] = str(item['voice']).strip()
            if item.get('take'):
                scene['take'] = int(item['take'])
        if item.get('chapter'):
            scene['chapter'] = str(item['chapter']).strip()[:80]
        if item.get('visual') is not None:
            scene['visual'] = _visual(item['visual'], where)
        marks = item.get('highlight') or []
        if isinstance(marks, dict):
            marks = [marks]
        scene['highlight'] = []
        for mark in marks:
            if not isinstance(mark, dict):
                raise ProjectError(f'{where}: highlight — {{"rect": [x, y, w, h], "at": "слово"}}')
            entry = {'rect': _rect(mark.get('rect'), f'{where}: highlight')}
            for key in ('at', 'until'):
                if mark.get(key):
                    entry[key] = str(mark[key]).strip()
            scene['highlight'].append(entry)
        if item.get('zoom') is not None:
            zoom = item['zoom']
            if isinstance(zoom, dict):
                scene['zoom'] = {'rect': _rect(zoom.get('rect'), f'{where}: zoom')}
                if zoom.get('at'):
                    scene['zoom']['at'] = str(zoom['at']).strip()
            else:
                scene['zoom'] = {'rect': _rect(zoom, f'{where}: zoom')}
        for key, high in (('gap', 10), ('hold', 10)):
            if item.get(key) is not None:
                scene[key] = _seconds(item[key], f'{where}: {key}', 0, high)
        scenes.append(scene)
    if not any(not s.get('silent') for s in scenes):
        raise ProjectError('в ролике нет ни одной реплики')
    return scenes


def resolved_visuals(project):
    """Картинка каждой сцены: своя, предыдущей или заставка с названием ролика."""
    out, current = [], None
    for scene in project['scenes']:
        if scene.get('visual'):
            current = scene['visual']
        elif current is None:
            current = {'type': 'slide', 'title': project['title'], 'bullets': []}
        out.append(current)
    return out


# ── стоимость ────────────────────────────────────────────────────────────────
def _style_key(settings):
    return str(settings.get('style') or 'lesson')


def line_specs(project, model):
    """(сцена, что произносить, голос, ключ кэша) по каждой реплике."""
    settings = project['settings']
    out = []
    for scene in project['scenes']:
        if scene.get('silent'):
            continue
        speech = scene.get('speech') or scene['text']
        voice = scene.get('voice') or settings['voice']
        key = audio.cache_key(model, voice, _style_key(settings), speech, scene.get('take') or 1)
        out.append((scene, speech, voice, key))
    return out


def _cached(key):
    pcm = store.path('cache', 'voice', key + '.pcm')
    meta = store.path('cache', 'voice', key + '.json')
    return (pcm, meta) if os.path.exists(pcm) and os.path.exists(meta) else None


def estimate(project, model):
    """Сколько реплик ещё не озвучено и сколько это стоит: ожидаемо и в худшем случае (как считает сервер)."""
    style = _style_key(project['settings'])
    style_len = 260 if style in ('lesson', 'promo') else len(style)
    todo, expected, worst, seconds = 0, 0.0, 0.0, 0.0
    for _scene, speech, _voice, key in line_specs(project, model):
        syl = audio.syllables(speech)
        length = len(audio.plain(speech))
        speak = max(syl / 4.0, length / 14.0) + 1.5
        seconds += syl / 4.8 / float(project['settings'].get('speed') or 1.25) + 0.5
        if _cached(key):
            continue
        todo += 1
        prompt_tokens = (style_len + length + 70) // 2 + 50
        expected += syl / 5.5 * TOK_PER_S * EST_AUDIO_PER_TOK + prompt_tokens * EST_TEXT_PER_TOK
        worst += speak * TOK_PER_S * 4 * EST_AUDIO_PER_TOK + prompt_tokens * EST_TEXT_PER_TOK
    for scene in project['scenes']:
        seconds += float(scene.get('silent') or 0) + float(scene.get('gap') or render.GAP)
    return {'new_lines': todo, 'expected_usd': round(expected, 4), 'worst_usd': round(worst, 4),
            'approx_seconds': round(seconds + render.TAIL, 1)}


# ── создание и правка ────────────────────────────────────────────────────────
def plan(title, scenes, slug=None, overrides=None):
    title = str(title or '').strip()[:120]
    if not title and not slug:
        raise ProjectError('нужно название ролика (title)')
    scenes = normalize_scenes(scenes)
    if slug:
        project = load(slug)
        if title:
            project['title'] = title
    else:
        base = store.slugify(title)
        slug, k = base, 2
        while os.path.exists(project_dir(slug, 'project.json')):
            slug, k = f'{base}-{k}', k + 1
        project = {'slug': slug, 'title': title, 'created': time.strftime('%Y-%m-%d %H:%M:%S'),
                   'settings': dict(store.settings()), 'video_id': None, 'outputs': []}
    for key, value in (overrides or {}).items():
        if value is not None:
            project['settings'][key] = value
    project['scenes'] = scenes
    save(project)
    return project


def lint_report(project):
    out = []
    for scene in project['scenes']:
        if scene.get('silent'):
            continue
        for warning in audio.lint(scene.get('speech') or scene['text']):
            out.append(f'{scene["id"]}: {warning}')
    return out


# ── сборка ───────────────────────────────────────────────────────────────────
def _synth_line(portal, project, scene, speech, voice, key, config, log):
    """Озвучить реплику через портал (с одной бесплатной проверкой и одним автоповтором) и положить в кэш."""
    reasons = []
    for attempt in (1, 2):
        try:
            result = portal.synthesize(project['video_id'], speech, voice, project['settings']['style'], scene['id'],
                                       on_wait=lambda code, wait: log(f'{scene["id"]}: сервер занят, жду {int(wait)} с'))
            pcm = base64.b64decode(result['audio'])
            rate, finish = int(result.get('rate') or 24000), result.get('finish_reason')
        except PortalError as exc:
            if exc.code == 'NO_AUDIO' and attempt == 1:
                reasons.append('синтез без звука')
                _ledger(project, scene, exc.body, ok=False)
                continue
            raise
        _ledger(project, scene, result, ok=True)
        ok, why, info = audio.check_take(pcm, rate, speech, voice, finish)
        if ok:
            folder = store.path('cache', 'voice')
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, key + '.pcm'), 'wb') as fh:
                fh.write(pcm)
            meta = {k: v for k, v in result.items() if k != 'audio'}
            store.write_json(os.path.join(folder, key + '.json'),
                             {'speech': speech, 'voice': voice, 'style': project['settings']['style'], 'rate': rate,
                              'model': config.get('model'), 'server': meta, 'check': info,
                              'created': time.strftime('%Y-%m-%d %H:%M:%S')})
            return result
        reasons.append(why)
        log(f'{scene["id"]}: дубль {attempt} не годится — {why}' + (' — повтор' if attempt == 1 else ''))
    raise ProjectError(f'{scene["id"]}: два дубля подряд не годятся ({"; ".join(reasons)}). Остановлено, чтобы не '
                       'тратить дальше: перефразируйте реплику или попробуйте позже (retake).')


def _ledger(project, scene, info, ok):
    info = info or {}
    record = {'ts': time.strftime('%Y-%m-%d %H:%M:%S'), 'project': project['slug'], 'scene': scene['id'], 'ok': ok,
              'request_id': info.get('request_id'), 'cost_usd': info.get('cost_usd'),
              'audio_tokens': info.get('audio_tokens'), 'text_tokens': info.get('text_tokens'),
              'voice': info.get('voice'), 'model_version': info.get('model_version'),
              'response_id': info.get('response_id'), 'finish_reason': info.get('finish_reason')}
    store.append_jsonl(project_dir(project['slug'], 'ledger.jsonl'), record)
    store.append_jsonl(store.path('ledger.jsonl'), record)


def _clip(project, scene, speech, key, tempo):
    """Обработанная реплика проекта (кэш по ключу синтеза и темпу)."""
    folder = project_dir(project['slug'], 'voice')
    os.makedirs(folder, exist_ok=True)
    index_path = os.path.join(folder, 'clips.json')
    index = store.read_json(index_path, {}) or {}
    known = index.get(scene['id'])
    f32 = os.path.join(folder, scene['id'] + '.f32')
    if known and known.get('key') == key and known.get('tempo') == tempo and os.path.exists(f32):
        return known
    pcm_path, meta_path = _cached(key)
    meta = store.read_json(meta_path, {})
    with open(pcm_path, 'rb') as fh:
        raw = fh.read()
    x, natural_s = audio.process(raw, int(meta.get('rate') or 24000), tempo)
    x.astype('<f4').tofile(f32)
    wav = os.path.join(folder, scene['id'] + '.wav')
    audio.write_wav(wav, x)
    syl = audio.syllables(speech)
    rate_nat = syl / natural_s if natural_s else 0
    flags = []
    if len(audio.plain(speech).split()) >= 5 and not (audio.NORMAL_RATE[0] <= rate_nat <= audio.NORMAL_RATE[1]):
        flags.append(f'темп синтеза {rate_nat:.1f} слог/с — послушать')
    clip = {'key': key, 'tempo': tempo, 'f32': f32, 'wav': wav, 'duration': round(len(x) / audio.SR, 3),
            'words': audio.word_times(speech, x), 'flags': flags,
            'peak_db': round(float(20 * np.log10(float(np.abs(x).max()) + 1e-12)), 1) if len(x) else None}
    index[scene['id']] = clip
    store.write_json(index_path, index)
    return clip


def make(portal, slug, retake=None, progress=None, log=None):
    """Озвучить недостающее (платно, под потолком ролика) → кадры → mp4 → лист проверки. Повторный вызов
    берёт готовое из кэша: оборванная сборка продолжается с места обрыва бесплатно."""
    log = log or (lambda message: None)
    progress = progress or (lambda done, total, message=None: None)
    with _lock(slug):
        project = load(slug)
        if retake:
            wanted = set(retake)
            known = {s['id'] for s in project['scenes']}
            missing = sorted(wanted - known)
            if missing:
                raise ProjectError('нет сцен: ' + ', '.join(missing))
            for scene in project['scenes']:
                if scene['id'] in wanted and not scene.get('silent'):
                    scene['take'] = int(scene.get('take') or 1) + 1
            save(project)
        config = portal.config()
        if not config.get('ready'):
            raise ProjectError('озвучка на сервере портала не настроена — напишите администратору портала')
        names = {v['name'].lower(): v['name'] for v in config.get('voices') or []}
        settings = project['settings']
        voice = names.get(str(settings.get('voice') or '').lower())
        if not voice:
            raise ProjectError(f'голоса «{settings.get("voice")}» нет — список: voices')
        settings['voice'] = voice
        for scene in project['scenes']:
            if scene.get('voice'):
                if scene['voice'].lower() not in names:
                    raise ProjectError(f'сцена {scene["id"]}: голоса «{scene["voice"]}» нет — список: voices')
                scene['voice'] = names[scene['voice'].lower()]
        model = config.get('model') or 'gemini-tts'
        specs = line_specs(project, model)
        pending = [spec for spec in specs if not _cached(spec[3])]
        spent_now = 0.0
        if pending:
            video = None
            if project.get('video_id'):
                try:
                    video = portal.video(project['video_id'])
                except PortalError as exc:
                    if exc.status != 404:
                        raise
            if not video:
                video = portal.create_video(project['title'])
                project['video_id'] = video['id']
                save(project)
            steps = len(pending) + 2
            for n, (scene, speech, voice, key) in enumerate(pending, 1):
                progress(n - 1, steps, f'озвучка {n}/{len(pending)}: {scene["id"]}')
                try:
                    result = _synth_line(portal, project, scene, speech, voice, key, config, log)
                except PortalError as exc:
                    if exc.code == 'DAILY_LIMIT':
                        today = exc.body.get('today') or {}
                        raise ProjectError(
                            f'дневной лимит озвучки ${float(today.get("limit_usd") or 1):.2f} исчерпан: сегодня '
                            f'потрачено ${float(today.get("spent_usd") or 0):.4f}, а реплика {scene["id"]} в худшем '
                            f'случае стоит ${float(exc.body.get("worst_usd") or 0):.4f}. Озвучено {n - 1} из '
                            f'{len(pending)}, готовое сохранено — продолжить можно завтра (лимит обновится в полночь '
                            'по Алматы): тот же video_make доозвучит остальное.') from exc
                    raise ProjectError(f'{scene["id"]}: {exc}') from exc
                spent_now += float(result.get('cost_usd') or 0)
        else:
            steps = 2
        progress(steps - 2, steps, 'обработка звука')
        tempo = float(settings.get('speed') or 1.25)
        clips = {}
        flags, lints = [], lint_report(project)
        for scene, speech, _voice, key in specs:
            clip = _clip(project, scene, speech, key, tempo)
            clips[scene['id']] = clip
            for flag in clip['flags']:
                flags.append(f'{scene["id"]}: {flag}')
        timeline = render.build_timeline(project['scenes'], clips)
        size = store.FORMATS.get(settings.get('format') or '16:9', store.FORMATS['16:9'])
        resolved = resolved_visuals(project)
        built = {}

        def visual_of(i):
            spec = resolved[i]
            key = json.dumps(spec, ensure_ascii=False, sort_keys=True)
            if key not in built:
                built[key] = visuals.build(spec, size, project['title'])
            return key, built[key]

        plan_ = render.Plan(project['scenes'], timeline, visual_of, size, captions=bool(settings.get('captions')))
        build_dir = project_dir(slug, 'build')
        os.makedirs(build_dir, exist_ok=True)
        video_path = os.path.join(build_dir, 'video.mp4')
        progress(steps - 1, steps, 'съёмка кадров')
        render.render_video(plan_, video_path,
                            progress=lambda done, total: progress(steps - 1 + done / max(total, 1) * 0.9, steps,
                                                                  'съёмка кадров'))
        voice_path = render.master(render.mix_voice(timeline), build_dir)
        voices_used = sorted({spec[2] for spec in specs})
        comment = f'Озвучка — {", ".join(voices_used)}, {str(tempo).replace(".", ",")}×.'
        marker = os.path.join(build_dir, 'last_output.txt')
        safe = re.sub(r'[\\/:*?"<>|\n\r\t]+', ' ', project['title']).strip() or slug
        out_dir = store.output_dir(settings)
        previous = ''
        if os.path.exists(marker):
            with open(marker, encoding='utf-8') as fh:
                previous = fh.read().strip()
        if (previous and os.path.dirname(previous) == out_dir
                and os.path.splitext(os.path.basename(previous))[0].startswith(safe)):
            target = previous                   # своя прошлая сборка этого ролика — заменить, а не плодить копии
        else:
            target = render.unique_path(os.path.join(out_dir, safe + '.mp4'), marker)
        first = timeline['items'][0]
        render.assemble(video_path, voice_path, timeline, project['title'], comment, target, build_dir,
                        cover_at=(first['s'] + first['e']) / 2)
        with open(marker, 'w', encoding='utf-8') as fh:
            fh.write(target)
        duration = ff.duration(target)
        lufs, peak = ff.loudness(target)
        sheet = review.sheet(target, timeline, project_dir(slug, 'review', 'sheet.png'),
                             landscape=size[0] >= size[1])
        state = portal.video(project['video_id']) if project.get('video_id') else None
        today = (portal.config() if pending else config)
        project['outputs'] = [target] + [p for p in project.get('outputs', []) if p != target][:4]
        project['last'] = {'output': target, 'duration': round(duration, 2), 'made': time.strftime('%Y-%m-%d %H:%M:%S')}
        save(project)
        store.write_json(project_dir(slug, 'build', 'timeline.json'),
                         {**timeline, 'items': [{k: v for k, v in item.items() if k != 'words'}
                                                for item in timeline['items']]})
        progress(steps, steps, 'готово')
        return {'output': target, 'duration': duration, 'chapters': len(timeline['chapters']),
                'lines': len(specs), 'new_lines': len(pending), 'spent_now_usd': round(spent_now, 4),
                'video': state, 'today': {'spent_usd': today.get('spent_today_usd'),
                                          'limit_usd': today.get('daily_limit_usd')},
                'flags': flags, 'lint': lints, 'sheet': sheet, 'lufs': lufs, 'peak': peak,
                'timeline': timeline}
