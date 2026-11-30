"""MCP-сервер «Видеоролики iCORE» (stdio): инструменты для Claude.

    login / logout / account      вход в портал своей учёткой (кодом, без пароля в чате), выход, лимиты
    voices / voice_sample         голоса озвучки и проба голоса
    settings                      голос, скорость, манера, формат, папка — по умолчанию для новых роликов
    video_plan                    сцены ролика (бесплатно): проверка, подсказки по тексту, оценка стоимости
    video_make                    озвучка (платно, лимит $1 в день) → кадры → mp4 → лист проверки
    video_frames / video_get / video_list   кадры готового файла, сцены ролика, список роликов
"""
import base64
import functools
import json
import os
import webbrowser

import anyio

try:                                                   # mcp 2.x
    from mcp.server.mcpserver import Context, Image, MCPServer as _Server
except ImportError:                                    # mcp 1.x
    from mcp.server.fastmcp import Context, FastMCP as _Server, Image

from . import __version__, audio, ff, project as proj, review, store
from .portal import Portal, PortalError, SIGNED_OUT

INSTRUCTIONS = """\
«Видеоролики iCORE» — обучающие ролики с озвучкой для сотрудников. Голос синтезируется через портал iCORE под
учёткой пользователя (вход — инструмент login, пароль в чат НЕ спрашивать никогда); доступ к озвучке выдаёт
суперадмин портала, лимит — $1 в день на человека, его держит сервер. Монтаж — на этом компьютере.

Порядок работы:
1. Понять заказ: о чём ролик и для кого, формат (16:9 — компьютер; 9:16 — телефон), материалы (снимки экрана,
   PDF со слайдами, текст). Спрашивать только то, чего нельзя понять из материалов, — одним вопросом.
2. account — вошёл ли пользователь; если нет — login: первый вызов открывает портал и возвращает код — покажите его
   человеку, он сверяет код и жмёт «Разрешить»; когда скажет, что нажал, — login ещё раз, он завершит вход.
3. video_plan — сцены. Одна сцена = одна реплика = одно действие на экране, 1–2 предложения, до ~25 слов.
   Картинка: свой снимок (image, рамка окна macOS по умолчанию), страница PDF (pdf) или слайд (slide: title,
   subtitle, bullets, kicker). Без visual — картинка предыдущей сцены. highlight — кольцо вокруг элемента с
   нужного слова (at), одно за раз; zoom — приближение к участку. Прямоугольники — доли 0…1 или пиксели снимка.
   Перед планом снимков посмотреть их и прикинуть координаты элементов.
4. video_make — озвучка и сборка. Затем посмотреть лист кадров из ответа (и video_frames по сомнительным местам)
   и только потом сдавать: путь к файлу, длительность, сколько стоил голос, какие реплики послушать (⚠).

Как писать реплики под голос (поле speech, если произношение отличается от текста на экране):
- числа — словами и в нужном падеже («тридцать один день»), цифры голос читает сам и путает падеж;
- названия и латиница — кириллицей со знаком ударения U+0301 после ударной гласной: «Ай-ко́р», «Телегра́м»;
  «Айкор» первым словом фразы звучит неверно — через дефис и не первым словом;
- без тире посреди фразы (долгая пауза, фраза звучит оборванной) — запятая, двоеточие или два предложения;
- аббревиатуры, которые можно не произносить, не произносить; не слушается ударение — перефразировать.
Текст должен быть правдой: каждое «нажмите», «увидите» — по материалам пользователя, без догадок.
Люди в кадре — только с согласия; ФИО, телефоны, ИИН на снимках попросить закрыть до сборки.
Голос по умолчанию — Charon на скорости 1,25×; другой — только по просьбе (voices, voice_sample, settings).
Платное — только озвучка новых реплик (обычно $0,002–0,005 за реплику); повторная сборка из кэша бесплатна.
"""

mcp = _Server('icore-video', instructions=INSTRUCTIONS)
portal = Portal()


def _fmt_usd(value):
    return f'${float(value or 0):.4f}'


def _lines_word(n):
    last, tens = n % 10, n % 100
    if last == 1 and tens != 11:
        return f'{n} новая реплика'
    if 2 <= last <= 4 and not 12 <= tens <= 14:
        return f'{n} новые реплики'
    return f'{n} новых реплик'


def _guard(fn):
    """Ошибки — понятным текстом для Claude, без трассировки."""
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except PortalError as exc:
            if exc.code == SIGNED_OUT:
                return str(exc)
            return f'Портал: {exc}' + (f' (код {exc.code})' if exc.code else '')
        except (proj.ProjectError, ValueError) as exc:
            return f'Не получилось: {exc}'
    return wrapper


async def _progress(ctx, done, total, message=None):
    if ctx is None:
        return
    try:
        await ctx.report_progress(done, total, message)
    except TypeError:
        await ctx.report_progress(done, total)
    except Exception:  # noqa: BLE001 — клиент без прогресса: работаем молча
        pass


def _thread_progress(ctx):
    def report(done, total, message=None):
        try:
            anyio.from_thread.run(_progress, ctx, done, total, message)
        except Exception:  # noqa: BLE001
            pass
    return report


# ── вход ─────────────────────────────────────────────────────────────────────
@mcp.tool(structured_output=False)
@_guard
async def login() -> str:
    """Вход в портал iCORE своей учёткой — нужен один раз на компьютере, чтобы озвучивать ролики.

    В два шага. Первый вызов открывает в браузере страницу портала и СРАЗУ возвращает код — покажите его человеку:
    он сверяет код на странице и нажимает «Разрешить» (в портале он уже вошёл обычным входом). Когда человек скажет,
    что нажал, вызовите login ещё раз — он дождётся подтверждения (до ~45 с) и завершит вход. Код живёт 10 минут.
    Пароль не нужен и в чат не вводится."""
    if portal.creds() and not portal.pending_login():
        try:
            cfg = await anyio.to_thread.run_sync(portal.config)
            return f'Вы уже вошли: {cfg["user"].get("name") or "учётка портала"}. Выйти — logout.'
        except PortalError as exc:
            if exc.code != SIGNED_OUT:
                raise
    pending = portal.pending_login()
    if not pending:
        # Шаг 1: код — сразу человеку, без ожидания. Окно портала просит сверить его с кодом в Claude, и пока
        # инструмент ждал подтверждения, сверять было не с чем (код приходил только после 45 с ожидания).
        pending = await anyio.to_thread.run_sync(portal.start_login)
        link = pending['verification_uri_complete']
        try:
            opened = webbrowser.open(link)
        except Exception:  # noqa: BLE001
            opened = False
        return (f'{"Открыл портал в браузере" if opened else "Откройте ссылку"}: {link}\n'
                f'Код: {pending["user_code"]} — сверьте его на странице и нажмите «Разрешить». '
                'Потом скажите мне, и я завершу вход.')
    # Шаг 2: ждём «Разрешить».
    status = await anyio.to_thread.run_sync(portal.poll_login, 45.0)
    if status == 'ok':
        cfg = await anyio.to_thread.run_sync(portal.config)
        return (f'Вход выполнен: {cfg["user"].get("name")}. Лимит озвучки — ${cfg["daily_limit_usd"]:.2f} в день; '
                f'сегодня потрачено {_fmt_usd(cfg["spent_today_usd"])}.')
    if status == 'denied':
        if portal.denied_reason:
            return f'Вход не выполнен: {portal.denied_reason}. Когда доступ выдадут — вызовите login ещё раз.'
        return 'Вход отклонён в портале. Если это ошибка — вызовите login ещё раз.'
    if status == 'expired':
        return 'Код входа устарел — вызовите login ещё раз.'
    return (f'Подтверждения пока нет. Код: {pending["user_code"]}, страница: {pending["verification_uri_complete"]} — '
            'нажмите «Разрешить», затем вызовите login ещё раз.')


@mcp.tool(structured_output=False)
@_guard
async def logout() -> str:
    """Выйти из портала на этом компьютере: сессия MCP гасится на сервере, сохранённый вход стирается."""
    was = await anyio.to_thread.run_sync(portal.logout)
    return 'Вы вышли: сессия на портале закрыта.' if was else 'Вход и так не был выполнен.'


@mcp.tool(structured_output=False)
@_guard
async def account() -> str:
    """Кто вошёл, потолки и расход озвучки за день, настройки по умолчанию и готовность монтажа."""
    lines = [f'MCP «Видеоролики iCORE» {__version__}, портал {portal.api}.']
    if portal.creds():
        cfg = await anyio.to_thread.run_sync(portal.config)
        lines.append(f'Вход: {cfg["user"].get("name")}. Лимит озвучки ${cfg["daily_limit_usd"]:.2f} в день; сегодня '
                     f'потрачено {_fmt_usd(cfg["spent_today_usd"])}, осталось {_fmt_usd(cfg["remaining_today_usd"])}.')
        if not cfg.get('ready'):
            lines.append('Озвучка на сервере портала не настроена.')
    else:
        lines.append('Вход не выполнен — login.')
    s = store.settings()
    lines.append(f'По умолчанию: голос {s["voice"]}, скорость {s["speed"]}×, манера {s["style"]}, формат {s["format"]}, '
                 f'подписи {"вкл." if s["captions"] else "выкл."}, папка {store.output_dir(s)}.')
    try:
        ff.ffmpeg()
        lines.append('Монтаж готов (ffmpeg на месте).')
    except RuntimeError as exc:
        lines.append(f'Монтаж НЕ готов: {exc}.')
    return '\n'.join(lines)


# ── голоса и настройки ───────────────────────────────────────────────────────
@mcp.tool(structured_output=False)
@_guard
async def voices() -> str:
    """Голоса озвучки (пол и характер) и голос по умолчанию."""
    cfg = await anyio.to_thread.run_sync(portal.config)
    current = store.settings()['voice']
    rows = [f'- {v["name"]} — {"мужской" if v["gender"] == "male" else "женский"}, {v["note"]}'
            + (' (по умолчанию в портале)' if v.get('default') else '') + (' ← сейчас' if v['name'] == current else '')
            for v in cfg['voices']]
    return ('Голоса:\n' + '\n'.join(rows) + '\nСменить по умолчанию — settings(voice=…); голос одной реплики — поле '
            'voice у сцены (диалог). Послушать — voice_sample (≈$0,003).')


@mcp.tool(structured_output=False)
@_guard
async def voice_sample(voice: str, text: str = '') -> str:
    """Проба голоса: короткая фраза этим голосом в WAV-файл, чтобы человек послушал (≈$0,003; повтор — бесплатно).

    voice — имя из voices; text — своя фраза (по умолчанию — типичная реплика видеоинструкции)."""
    phrase = (text or 'Откройте раздел «Задачи» и нажмите кнопку «Создать задачу» в правом верхнем углу.').strip()
    s = store.settings()

    def work():
        cfg = portal.config()
        names = {v['name'].lower(): v['name'] for v in cfg['voices']}
        name = names.get(voice.strip().lower())
        if not name:
            raise proj.ProjectError(f'голоса «{voice}» нет — список: voices')
        key = audio.cache_key(cfg['model'], name, s['style'], phrase)
        out = store.path('samples', f'{name}-{key}.wav')
        if os.path.exists(out):
            return out, 0.0
        sample_id = store.read_json(store.path('samples.json'), {}).get('video_id')
        if sample_id:
            try:
                portal.video(sample_id)
            except PortalError as exc:
                if exc.status != 404:
                    raise
                sample_id = None
        if not sample_id:
            sample_id = portal.create_video('Пробы голосов')['id']
            store.write_json(store.path('samples.json'), {'video_id': sample_id})
        result = portal.synthesize(sample_id, phrase, name, s['style'], 'sample')
        x, _natural = audio.process(base64.b64decode(result['audio']), int(result['rate']), float(s['speed']))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        audio.write_wav(out, x)
        return out, float(result.get('cost_usd') or 0)

    path, cost = await anyio.to_thread.run_sync(work)
    return f'Проба готова: {path} (скорость {s["speed"]}×, стоила {_fmt_usd(cost)}). Откройте файл и послушайте.'


@mcp.tool(structured_output=False)
@_guard
async def settings(voice: str = '', speed: float = 0, style: str = '', format: str = '', output_dir: str = '',
                   captions: bool | None = None) -> str:
    """Настройки по умолчанию для НОВЫХ роликов (у готового ролика — свои, их меняет video_plan).

    voice — имя из voices; speed — 0,8…1,6 (1,25 как плеер «1,25×», высота голоса та же); style — lesson (диктор
    видеоинструкции), promo (презентация) или своя строка-указание до 300 знаков; format — 16:9, 9:16, 1:1, 4:3;
    output_dir — папка готовых роликов (по умолчанию «Загрузки»); captions — подписи с текстом реплики внизу кадра.
    Без параметров — показать текущие."""
    updates = {}
    if voice:
        cfg = await anyio.to_thread.run_sync(portal.config)
        names = {v['name'].lower(): v['name'] for v in cfg['voices']}
        if voice.strip().lower() not in names:
            return f'Голоса «{voice}» нет — список: voices.'
        updates['voice'] = names[voice.strip().lower()]
    if speed:
        low, high = store.SPEED_RANGE
        if not low <= float(speed) <= high:
            return f'Скорость — от {low} до {high}.'
        updates['speed'] = round(float(speed), 3)
    if style:
        if len(style) > 300:
            return 'Своя манера — до 300 знаков.'
        updates['style'] = style.strip()
    if format:
        if format not in store.FORMATS:
            return 'Формат — ' + ', '.join(store.FORMATS) + '.'
        updates['format'] = format
    if output_dir:
        folder = os.path.abspath(os.path.expanduser(output_dir))
        os.makedirs(folder, exist_ok=True)
        updates['output_dir'] = folder
    if captions is not None:
        updates['captions'] = bool(captions)
    s = store.save_settings(updates) if updates else store.settings()
    return (f'{"Сохранено. " if updates else ""}Голос {s["voice"]}, скорость {s["speed"]}×, манера {s["style"]}, '
            f'формат {s["format"]}, подписи {"вкл." if s["captions"] else "выкл."}, папка {store.output_dir(s)}.')


# ── ролики ───────────────────────────────────────────────────────────────────
@mcp.tool(structured_output=False)
@_guard
async def video_plan(scenes: list[dict], title: str = '', project: str = '', format: str = '', voice: str = '',
                     speed: float = 0, style: str = '', captions: bool | None = None) -> str:
    """Задать или заменить сцены ролика. Бесплатно: проверка, подсказки по тексту реплик и оценка стоимости.

    Новый ролик — title (и без project); правка готового — project (id из ответа или video_list) и полный новый
    список сцен. Неизменённые реплики при сборке возьмутся из кэша бесплатно.

    Сцена: {"id": "a1", "chapter": "Вход", "text": "Откройте портал и введите логин.",
    "speech": "Откройте портал Ай-ко́р и введите логин." (как произносить, если не как text),
    "voice": "Kore" (другой голос для этой реплики), "visual": {...}, "highlight": [{"rect": [x, y, w, h],
    "at": "слово", "until": "слово"}], "zoom": {"rect": [x, y, w, h], "at": "слово"}, "gap": 0.6 (пауза до),
    "hold": 0.5 (пауза после)}. Пауза без голоса: {"id": "p1", "silent": 2.0, "visual": {...}}.
    visual: {"type": "image", "path": "/полный/путь.png", "frame": "window" | "plain" | "full",
    "window_title": "iCORE"} — снимок экрана; {"type": "pdf", "path": "...", "page": 3} — страница PDF;
    {"type": "slide", "title": "...", "subtitle": "...", "bullets": ["..."], "kicker": "ШАГ 1"} — слайд.
    Прямоугольники — доли 0…1 от картинки или её пиксели. format/voice/speed/style/captions — для этого ролика."""
    overrides = {}
    if format:
        if format not in store.FORMATS:
            return 'Формат — ' + ', '.join(store.FORMATS) + '.'
        overrides['format'] = format
    if voice:
        overrides['voice'] = voice.strip()
    if speed:
        low, high = store.SPEED_RANGE
        if not low <= float(speed) <= high:
            return f'Скорость — от {low} до {high}.'
        overrides['speed'] = round(float(speed), 3)
    if style:
        overrides['style'] = style.strip()[:300]
    if captions is not None:
        overrides['captions'] = bool(captions)
    p = proj.plan(title, scenes, slug=project or None, overrides=overrides)
    cfg = None
    if portal.creds():
        try:
            cfg = await anyio.to_thread.run_sync(portal.config)
        except PortalError:
            cfg = None
    est = proj.estimate(p, (cfg or {}).get('model') or 'gemini-tts')
    spoken = sum(1 for s in p['scenes'] if not s.get('silent'))
    lines = [f'Ролик «{p["title"]}» (project: {p["slug"]}): сцен {len(p["scenes"])}, реплик {spoken}, '
             f'формат {p["settings"]["format"]}, голос {p["settings"]["voice"]} {p["settings"]["speed"]}×.',
             f'Примерная длина {int(est["approx_seconds"] // 60)}:{est["approx_seconds"] % 60:04.1f}. '
             + (f'К озвучке {_lines_word(est["new_lines"])}: ожидаемо ≈{_fmt_usd(est["expected_usd"])}, в худшем '
                f'случае {_fmt_usd(est["worst_usd"])}.' if est['new_lines'] else
                'Все реплики уже озвучены — сборка бесплатна.')]
    if cfg is None:
        lines.append('Вход не выполнен — перед сборкой нужен login.')
    elif est['new_lines']:
        left = float(cfg.get('remaining_today_usd') or 0)
        lines.append(f'Лимит озвучки ${float(cfg["daily_limit_usd"]):.2f} в день, сегодня осталось {_fmt_usd(left)}'
                     + ('.' if est['worst_usd'] <= left else
                        ' — в худшем случае может не хватить: остальное доозвучится завтра тем же video_make.'))
    warnings = proj.lint_report(p)
    if warnings:
        lines.append('Подсказки по тексту (решать вам, не запрет):\n' + '\n'.join(f'- {w}' for w in warnings))
    lines.append('Дальше — video_make.')
    return '\n'.join(lines)


@mcp.tool(structured_output=False)
@_guard
async def video_make(project: str, retake: list[str] | None = None, ctx: Context = None) -> list:
    """Собрать ролик: озвучить новые реплики (платно, сервер не даст выйти за $1 на ролик), снять кадры, свести
    звук, сохранить mp4 и вернуть лист кадров из готового файла для проверки.

    retake — id сцен, которые переозвучить новым дублем (если голос ошибся в ударении или звучит не так).
    Повторный вызов продолжает с места обрыва: озвученное берётся из кэша бесплатно."""
    notes = []
    report = await anyio.to_thread.run_sync(
        functools.partial(proj.make, portal, project, retake=retake, progress=_thread_progress(ctx),
                          log=notes.append))
    dur = report['duration']
    state = report.get('video') or {}
    today = report.get('today') or {}
    lines = [f'Готово: {report["output"]}',
             f'{int(dur // 60)}:{dur % 60:04.1f}, реплик {report["lines"]} (новых {report["new_lines"]}), глав '
             f'{report["chapters"]}; громкость {report["lufs"]:.1f} LUFS.',
             f'Голос: в этот раз {_fmt_usd(report["spent_now_usd"])}'
             + (f', всего по ролику {_fmt_usd(state.get("spent_usd"))}' if state else '')
             + (f'; сегодня {_fmt_usd(today.get("spent_usd"))} из ${float(today.get("limit_usd") or 1):.2f} в день.'
                if today.get('limit_usd') else '.')]
    if report['flags']:
        lines.append('Послушать (⚠):\n' + '\n'.join(f'- {f}' for f in report['flags']))
    if notes:
        lines.append('По ходу:\n' + '\n'.join(f'- {n}' for n in notes))
    items = report['timeline']['items']
    marks = [f'{item["id"]} {int(item["s"] // 60)}:{item["s"] % 60:04.1f}' for item in items]
    lines.append('Где реплики: ' + ', '.join(marks))
    lines.append('Ниже — лист кадров из готового файла (середина каждой реплики). Проверьте, что на кадре то, о чём '
                 'говорит диктор, кольца на своих местах, нет пустых и обрезанных кадров; сомнительное — video_frames.')
    out = ['\n'.join(lines)]
    if report.get('sheet'):
        jpg = report['sheet'][:-4] + '.jpg'
        from PIL import Image as PILImage
        with PILImage.open(report['sheet']) as img:
            img.convert('RGB').save(jpg, quality=82)
        out.append(Image(path=jpg))
    return out


@mcp.tool(structured_output=False)
@_guard
async def video_frames(project: str, times: list[float]) -> list:
    """Кадры готового mp4 в указанные секунды (до 6) — проверить место ролика глазами."""
    p = proj.load(project)
    target = (p.get('last') or {}).get('output')
    if not target or not os.path.exists(target):
        return ['Готового файла нет — сначала video_make.']
    out = []
    folder = proj.project_dir(p['slug'], 'review')
    os.makedirs(folder, exist_ok=True)
    for t in list(times)[:6]:
        img = await anyio.to_thread.run_sync(review.grab, target, float(t), 960)
        if img is None:
            out.append(f'{t} с — кадра нет (дальше конца ролика?)')
            continue
        path = os.path.join(folder, f'frame-{float(t):08.2f}.jpg')
        img.save(path, quality=85)
        out.append(f'{float(t):.2f} с:')
        out.append(Image(path=path))
    return out


@mcp.tool(structured_output=False)
@_guard
async def video_get(project: str) -> str:
    """Сцены и настройки ролика — для новой редакции (поменять реплики, картинки, порядок)."""
    p = proj.load(project)
    return json.dumps({'project': p['slug'], 'title': p['title'], 'settings': p['settings'], 'scenes': p['scenes'],
                       'last': p.get('last')}, ensure_ascii=False, indent=1)


@mcp.tool(structured_output=False)
@_guard
async def video_list() -> str:
    """Ролики на этом компьютере: id (project), название, сцены, последний файл."""
    items = proj.list_projects()
    if not items:
        return 'Роликов пока нет — video_plan.'
    rows = []
    for p in items[:30]:
        last = p.get('last') or {}
        rows.append(f'- {p["slug"]}: «{p["title"]}», сцен {len(p.get("scenes") or [])}'
                    + (f', файл {last["output"]} ({last["duration"]} с)' if last.get('output') else ', ещё не собран')
                    + f', изменён {p.get("updated") or p.get("created")}')
    return '\n'.join(rows)


def main():
    import sys
    if '--check' in sys.argv[1:]:
        # Прогрев при установке: uvx уже скачал и собрал всё нужное; здесь — что монтаж на месте.
        print(f'icore-video-mcp {__version__}: портал {portal.api}, ffmpeg {ff.ffmpeg()}')
        return
    import logging
    # Каждый запрос httpx в журнал INFO — шум в логах клиента MCP; ошибки и так приходят ответами инструментов.
    logging.getLogger('httpx').setLevel(logging.WARNING)
    mcp.run()


if __name__ == '__main__':
    main()
