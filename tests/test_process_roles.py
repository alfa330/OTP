"""Роли процесса (deploy/yandex): api, realtime, worker — проверки по тексту, без импорта монолита.

Главное, что здесь охраняется: SSE-потоки живут в контейнере realtime, и Caddy обязан знать
каждый их путь. Новая ручка с text/event-stream без строки в матчере @realtime тихо осядет
в api и начнёт держать его нити — ровно то, от чего разнос делался."""
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MONOLITH = (ROOT / 'bot_schedule2.py').read_text(encoding='utf-8')  # роли и бюджет нитей живут в самом монолите
# Лимиты стримов: кто-то задан в монолите и передан строителю пакета, кто-то — внутри самого пакета.
BACKEND = {'bot_schedule2.py': MONOLITH,
           **{path.relative_to(ROOT).as_posix(): path.read_text(encoding='utf-8') for path in ROOT.glob('*/routes.py')}}
CADDYFILE = (ROOT / 'deploy' / 'yandex' / 'Caddyfile').read_text(encoding='utf-8')
COMPOSE = (ROOT / 'deploy' / 'yandex' / 'docker-compose.yml').read_text(encoding='utf-8')

# Путь каждого долгоживущего потока → файл, где он отдаётся.
STREAM_PATHS = {
    '/api/notifications/stream': 'notifications/routes.py',
    '/api/wazzup/pilot/stream': 'wazzup/pilot.py',
    '/api/op_wallboard/live': 'op_wallboard/routes.py',
    '/api/pbx/stream': 'pbx/routes.py',
    '/api/pbx/agent/stream': 'pbx/routes.py',
    '/api/shift_auction/test_events': 'shift_auction/routes.py',
    '/api/hiring/wa/stream': 'hiring/routes.py',
    '/api/hiring/hh/base/stream': 'hiring/routes.py',
    '/api/thermoboxes/stream': 'thermoboxes/routes.py',
}
# Стрим на секунды (озвучка тренажёра), остаётся в api — см. Caddyfile.
SHORT_STREAM_FILES = {'voice_trainer/routes.py'}
# Поток на чужом пути: канал iCORE Phone отдаётся на пути колокольчика с ?client=icore-phone —
# на проде в realtime ведут только пять точных путей, своего у телефона нет. Разводит их
# notifications/routes.py, маршрут в realtime у них общий.
SHARED_PATH_STREAM_FILES = {'phone_control/routes.py': '/api/notifications/stream'}
SKIP_DIRS = {'.git', '.claude', 'node_modules', 'outputs', 'tests', 'scripts', '__pycache__',
             'asr_test', 'microsip_dnd_shield', 'oktell_recall_guard', 'cdr_bridge', 'dist'}


def _files_with_event_stream():
    found = set()
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            if not name.endswith('.py'):
                continue
            path = Path(dirpath) / name
            if 'text/event-stream' in path.read_text(encoding='utf-8', errors='ignore'):
                found.add(path.relative_to(ROOT).as_posix())
    return found


def _realtime_matcher_paths():
    match = re.search(r'^\s*@realtime path (.+)$', CADDYFILE, re.M)
    assert match, 'в Caddyfile нет матчера @realtime'
    return set(match.group(1).split())


def test_roles_declared_with_exact_set():
    assert "OTP_ROLE = (os.getenv('OTP_ROLE') or 'all').strip().lower()" in MONOLITH
    assert "if OTP_ROLE not in ('all', 'api', 'realtime', 'worker'):" in MONOLITH
    assert "ROLE_SERVES_HTTP = OTP_ROLE != 'worker'" in MONOLITH
    assert "ROLE_RUNS_BOT = OTP_ROLE in ('all', 'worker')" in MONOLITH


def test_main_branches_by_role():
    main_block = MONOLITH[MONOLITH.index("if __name__ == '__main__':"):]
    assert 'if not ROLE_RUNS_BOT:' in main_block
    assert '_start_bot_sender_loop()' in main_block
    assert 'if ROLE_SERVES_HTTP:' in main_block
    # Без polling цикл для отправки обязан быть запомнен там же, где его запоминает on_startup.
    assert "_SZOV_BOT_LOOP['loop'] = loop" in MONOLITH[MONOLITH.index('def _start_bot_sender_loop'):]


def test_stream_limits_capped_by_thread_budget():
    assert "WAITRESS_THREADS = _env_int('WAITRESS_THREADS', 96, minimum=32, maximum=4000)" in MONOLITH
    assert 'threads=WAITRESS_THREADS,' in MONOLITH
    assert 'connection_limit=WAITRESS_CONN_LIMIT,' in MONOLITH
    for name in ('SHIFT_AUCTION_STREAM_LIMIT', 'WAZZUP_PILOT_STREAM_LIMIT', 'PBX_STREAM_LIMIT',
                 'OP_WALLBOARD_LIVE_STREAM_LIMIT', 'BELL_STREAM_LIMIT', 'HIRING_WA_STREAM_LIMIT',
                 'HIRING_HH_STREAM_LIMIT', 'THERMOBOX_STREAM_LIMIT'):
        pattern = rf"_env_int\('{name}', \d+, minimum=\d+, maximum=WAITRESS_THREADS\)"
        hits = [file for file, text in BACKEND.items() if re.search(pattern, text)]
        assert len(hits) == 1, f'{name}: нужен потолок WAITRESS_THREADS ровно в одном файле, найдено {hits}'


def test_caddy_routes_every_stream_to_realtime():
    paths = _realtime_matcher_paths()
    missing = set(STREAM_PATHS) - paths
    assert not missing, f'в Caddyfile не хватает путей стримов: {sorted(missing)}'
    assert 'reverse_proxy @realtime realtime:8080' in CADDYFILE
    assert 'reverse_proxy api:8080' in CADDYFILE


def test_every_event_stream_file_is_accounted_for():
    """Новый файл с SSE — либо путь в STREAM_PATHS и в Caddyfile, либо осознанно короткий стрим."""
    files = _files_with_event_stream()
    known = set(STREAM_PATHS.values()) | SHORT_STREAM_FILES | set(SHARED_PATH_STREAM_FILES)
    unknown = files - known
    assert not unknown, (f'новые SSE-ручки без маршрута в realtime: {sorted(unknown)} — '
                         f'добавь путь в STREAM_PATHS и в @realtime Caddyfile')
    gone = known - files
    assert not gone, f'файлы со стримами переехали, обнови STREAM_PATHS: {sorted(gone)}'


def test_shared_path_streams_ride_a_routed_path():
    """Поток на чужом пути: путь — среди уведённых в realtime, а хозяин пути его разводит."""
    phone = (ROOT / 'phone_control' / 'routes.py').read_text(encoding='utf-8')
    bell = (ROOT / 'notifications' / 'routes.py').read_text(encoding='utf-8')
    for file, path in SHARED_PATH_STREAM_FILES.items():
        assert path in STREAM_PATHS and path in _realtime_matcher_paths(), (file, path)
    assert "STREAM_PATH = '/api/notifications/stream?client=' + STREAM_CLIENT" in phone
    assert "STREAM_CLIENT = 'icore-phone'" in phone
    assert "if phone_stream is not None and request.args.get('client') == 'icore-phone':" in bell
    # Телефон — поток колокольчика по маршруту, но со своими местами: свой предел и свой потолок нитей.
    assert "phone_stream=_phone_control_stream" in MONOLITH
    assert re.search(r"_env_int\('ICORE_PHONE_STREAM_LIMIT', \d+, minimum=\d+, maximum=max\(10, WAITRESS_THREADS // 3\)\)",
                     MONOLITH)


def test_compose_runs_three_roles_of_one_image():
    for role in ('api', 'realtime', 'worker'):
        assert f'OTP_ROLE: {role}' in COMPOSE, role
    # Сумма лимитов потоков realtime меньше его нитей: остаток на подключение и короткие ответы.
    realtime = COMPOSE[COMPOSE.index('  realtime:'):COMPOSE.index('  worker:')]
    threads = int(re.search(r'WAITRESS_THREADS: "(\d+)"', realtime).group(1))
    limits = [int(value) for value in re.findall(r'_STREAM_LIMIT: "(\d+)"', realtime)]
    assert len(limits) == 8 and sum(limits) < threads, (threads, limits)
    assert int(re.search(r'WAITRESS_CONN_LIMIT: "(\d+)"', realtime).group(1)) > threads


# Потоки, что стартуют при импорте монолита: в роли realtime их нет (ROLE_RUNS_BACKGROUND).
IMPORT_TIME_WORKERS = ('wazzup_syntony.start_worker(db)', 'partner_webhooks.start_worker(db)',
                       'wazzup_voice.start_worker(db)', 'wazzup_driver_cards_sync.start_worker(db)',
                       'syntony_chats_sync.start_worker(db)', 'syntony_autogrant.start_worker(db)')


def test_background_workers_skip_realtime_role():
    """Поды realtime держат только SSE; у забора и сторожа Syntony нет координации между
    процессами, и каждая реплика realtime умножала бы запросы к Syntony."""
    assert "ROLE_RUNS_BACKGROUND = OTP_ROLE != 'realtime'" in MONOLITH
    lines = MONOLITH.splitlines()
    for call in IMPORT_TIME_WORKERS:
        hits = [i for i, line in enumerate(lines) if call in line and not line.lstrip().startswith('#')]
        assert hits, call
        for i in hits:
            guarded = 'ROLE_RUNS_BACKGROUND' in lines[i] or lines[i - 1].strip() == 'if ROLE_RUNS_BACKGROUND:'
            assert guarded, f'{call} (строка {i + 1}) стартует и в роли realtime'
    # Подхват брошенных выгрузок «Провайдера ЭДО» — нить внутри строителя раздела.
    assert 'run_sweeper=ROLE_RUNS_BACKGROUND' in MONOLITH
    fleet = (ROOT / 'fleet_edm' / 'routes.py').read_text(encoding='utf-8')
    assert 'if run_sweeper:' in fleet and 'run_sweeper=True' in fleet
