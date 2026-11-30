"""Где что лежит у MCP и настройки по умолчанию.

~/.icore-video (или ICORE_VIDEO_HOME):
    credentials.json   сессия портала (только озвучка роликов), права 0600; пароля здесь нет и не бывает
    settings.json      голос, скорость, манера, формат, папка готовых роликов
    projects/<имя>/    ролики: project.json (сцены), voice/ (реплики), build/, review/
    cache/voice/       общий кэш синтеза: повтор той же реплики тем же голосом — бесплатно
    ledger.jsonl       журнал платных запросов (что вернул портал: цена, токены, id ответа)
"""
import json
import os
import re
import tempfile
import time

FORMATS = {'16:9': (1920, 1080), '9:16': (1080, 1920), '1:1': (1080, 1080), '4:3': (1440, 1080)}
SPEED_RANGE = (0.8, 1.6)
DEFAULT_SETTINGS = {
    'voice': 'Charon',     # голос роликов портала
    'speed': 1.25,         # как плеер «1,25×»: высота голоса та же
    'style': 'lesson',     # диктор обучающей видеоинструкции
    'format': '16:9',
    'output_dir': None,    # None — «Загрузки»
    'captions': False,     # подписи внизу кадра — по просьбе
}

_TRANSLIT = dict(zip('абвгдеёжзийклмнопрстуфхцчшщъыьэюяәғқңөұүһі',
                     ['a', 'b', 'v', 'g', 'd', 'e', 'e', 'zh', 'z', 'i', 'y', 'k', 'l', 'm', 'n', 'o', 'p', 'r', 's',
                      't', 'u', 'f', 'h', 'ts', 'ch', 'sh', 'sch', '', 'y', '', 'e', 'yu', 'ya', 'a', 'g', 'k', 'n',
                      'o', 'u', 'u', 'h', 'i']))


def home():
    base = os.environ.get('ICORE_VIDEO_HOME') or os.path.join(os.path.expanduser('~'), '.icore-video')
    os.makedirs(base, exist_ok=True)
    return base


def path(*parts):
    return os.path.join(home(), *parts)


def read_json(file_path, default=None):
    try:
        with open(file_path, encoding='utf-8') as fh:
            return json.load(fh)
    except (FileNotFoundError, ValueError):
        return default


def write_json(file_path, data, private=False):
    """Атомарно: сбой посреди записи не оставит полфайла (сессия и сцены переживут обрыв)."""
    folder = os.path.dirname(file_path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix='.tmp-', suffix='.json')
    try:
        if private:
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
        with os.fdopen(fd, 'w', encoding='utf-8') as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, file_path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def append_jsonl(file_path, record):
    os.makedirs(os.path.dirname(file_path), exist_ok=True)
    with open(file_path, 'a', encoding='utf-8') as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + '\n')


def slugify(title):
    """Имя папки ролика: латиница, цифры и дефисы (кириллица — транслитом)."""
    out = []
    for ch in str(title or '').lower():
        if ch in _TRANSLIT:
            out.append(_TRANSLIT[ch])
        elif ch.isascii() and ch.isalnum():
            out.append(ch)
        else:
            out.append('-')
    slug = re.sub(r'-+', '-', ''.join(out)).strip('-')[:48].strip('-')
    return slug or time.strftime('rolik-%Y%m%d-%H%M%S')


def downloads_dir():
    folder = os.path.join(os.path.expanduser('~'), 'Downloads')
    return folder if os.path.isdir(folder) else home()


def settings():
    saved = read_json(path('settings.json'), {}) or {}
    return {**DEFAULT_SETTINGS, **{k: v for k, v in saved.items() if k in DEFAULT_SETTINGS}}


def save_settings(updates):
    current = settings()
    current.update({k: v for k, v in updates.items() if k in DEFAULT_SETTINGS})
    write_json(path('settings.json'), current)
    return current


def output_dir(current=None):
    folder = (current or settings()).get('output_dir')
    folder = os.path.expanduser(folder) if folder else downloads_dir()
    os.makedirs(folder, exist_ok=True)
    return folder
