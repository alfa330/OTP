# -*- coding: utf-8 -*-
"""Чистая логика сборщика: приросты счётчиков запросов, десятиминутные окна, отбор верхних записей.

Без базы и без часов — всё, что влияет на цифры раздела, проверяется здесь (tests/test_db_monitor.py).

Запись pg_stat_statements — накопительные счётчики одного запроса одной роли с момента stats_since. Прирост за
минуту — разность двух снимков, но счётчики обнуляются: на проде вся статистика сбрасывается каждые 3–5 часов
(в 03:00, 06:30, 11:00… — делает это не портал), а отдельная запись может пропасть и вернуться. Правило:

    запись была и в прошлом снимке с тем же stats_since — прирост = разность;
    stats_since позже прошлого снимка — запись (пере)создана за эту минуту, всё её содержимое и есть прирост;
    stats_since сменился — запись сбросили и она снова считает с нуля: прирост = текущее значение;
    записи не было, а stats_since раньше прошлого снимка — базы отсчёта нет (пропуск, бывает только у
        первого снимка после старта или у записи, которую раньше не было видно).

Без колонки stats_since (Postgres до 17) обнуление узнаётся по pg_stat_statements_info.stats_reset: сменилось —
прирост каждой записи равен её текущему значению. Потеря при обнулении — вызовы между прошлым снимком и сбросом,
то есть не больше минуты на сброс.
"""
import re
from datetime import timedelta

# Поля прироста по запросу — в этом порядке и в снимке (плюс stats_since последним), и в окне, и в таблице.
FIELDS = ('calls', 'exec_ms', 'rows', 'shared_read', 'shared_hit', 'temp_written')
WIDTH = len(FIELDS)

WINDOW_MINUTES = 10

# Периоды раздела: длина и шаг точки графика. Шаг выбран так, чтобы точек было 60–180: меньше — график
# ступенчатый, больше — линия превращается в шум, и пики шириной в минуту всё равно не видны глазом.
PERIODS = {
    '1h': (3600, 60),
    '6h': (6 * 3600, 300),
    '24h': (24 * 3600, 900),
    '7d': (7 * 86400, 3600),
    '30d': (30 * 86400, 4 * 3600),
}
DEFAULT_PERIOD = '24h'
# Разрез по запросам хранится 8 суток (sampler.query_days) — длиннее периода «Неделя» он не нужен.
QUERY_PERIODS = ('1h', '6h', '24h', '7d')


def period_of(value, allowed=None):
    """Код периода из запроса; чужое значение — период по умолчанию, а не 400: адрес раздела живёт в закладках."""
    value = str(value or '').strip()
    allowed = allowed or PERIODS
    return value if value in allowed else (DEFAULT_PERIOD if DEFAULT_PERIOD in allowed else next(iter(allowed)))


def statement_deltas(prev, cur, prev_at, reset_changed=False):
    """Приросты записей pg_stat_statements между двумя снимками.

    prev, cur — {ключ: (calls, exec_ms, rows, shared_read, shared_hit, temp_written, stats_since)};
    prev_at — время прошлого снимка по часам базы (stats_since сравнивается с ним);
    reset_changed — сменился pg_stat_statements_info.stats_reset (нужен, только если stats_since нет).
    Возвращает {ключ: кортеж приростов FIELDS} только для записей, которые за интервал вызывались."""
    out = {}
    for key, now in cur.items():
        since = now[WIDTH]
        before = prev.get(key)
        if since is not None and prev_at is not None and since > prev_at:
            delta = now[:WIDTH]
        elif before is not None and since is not None and since != before[WIDTH]:
            delta = now[:WIDTH]
        elif before is not None and not (since is None and reset_changed):
            if now[0] < before[0]:
                # Тот же stats_since, а вызовов меньше — сбросили запись по ключу (pg_stat_statements_reset с
                # queryid): её текущее значение и есть прирост после сброса.
                delta = now[:WIDTH]
            else:
                delta = tuple(max(0, n - b) for n, b in zip(now[:WIDTH], before[:WIDTH]))
        elif since is None and reset_changed:
            delta = now[:WIDTH]
        else:
            continue
        if delta[0] > 0:
            out[key] = delta
    return out


def covered_seconds(prev_at, cur_at, prev_reset, cur_reset):
    """Сколько секунд интервала описывают приросты запросов.

    Обычно — весь интервал. Если между снимками сбросили всю статистику (stats_reset сменился и попал в
    интервал), приросты — только вызовы после сброса, и делить их на всю минуту значило бы нарисовать провал
    нагрузки там, где его не было (стенд 07.12.2026: сброс в 13:46:41 — 1087 вызовов за 20 с, а на минуту
    вышло бы 18 в секунду вместо 54). Тогда — секунды от сброса до снимка."""
    seconds = (cur_at - prev_at).total_seconds()
    if cur_reset is not None and cur_reset != prev_reset and prev_at < cur_reset <= cur_at:
        return min(seconds, max(1.0, (cur_at - cur_reset).total_seconds()))
    return seconds


def totals(deltas):
    """Сумма приростов по всем записям — запросы базы за интервал."""
    acc = [0] * WIDTH
    for values in deltas.values():
        for index, value in enumerate(values):
            acc[index] += value
    return tuple(acc)


def window_start(moment, minutes=WINDOW_MINUTES):
    """Начало окна, в которое попадает момент. Окна по 10 минут — от начала часа, в любом поясе с целым
    смещением они одни и те же."""
    return moment.replace(minute=moment.minute - moment.minute % minutes, second=0, microsecond=0)


def interval_window(prev_at, cur_at, minutes=WINDOW_MINUTES):
    """Окно интервала между снимками — по его середине: снимок в 10:10:00 описывает 10:09–10:10 и относится к
    окну 10:00, хотя сам уже в окне 10:10."""
    return window_start(prev_at + (cur_at - prev_at) / 2, minutes)


class Window:
    """Приросты запросов за одно десятиминутное окно — копятся в памяти сборщика каждую минуту."""

    def __init__(self, start):
        self.start = start
        self.items = {}
        self.seconds = 0.0

    def add(self, deltas, seconds):
        self.seconds += seconds
        for key, values in deltas.items():
            acc = self.items.get(key)
            if acc is None:
                self.items[key] = list(values)
            else:
                for index, value in enumerate(values):
                    acc[index] += value

    def __bool__(self):
        return bool(self.items)


def split_top(items, by_time, by_calls):
    """Верхние записи окна по суммарному времени и по числу вызовов; остальное — одной суммой.

    Хранить все записи окна дорого (на проде за 10 минут вызываются сотни разных запросов), а смотрят на верх:
    что съело время и что вызывается чаще всего. Сумма «прочих» хранится, поэтому доли в разделе считаются от
    настоящего итога, а не от суммы верхних. Порядок выдачи — по времени, затем по ключу (стабильно для тестов)."""
    keys = list(items)
    keep = set(sorted(keys, key=lambda k: (-items[k][1], str(k)))[:by_time])
    keep.update(sorted(keys, key=lambda k: (-items[k][0], str(k)))[:by_calls])
    rest = [0] * WIDTH
    for key in keys:
        if key not in keep:
            for index, value in enumerate(items[key]):
                rest[index] += value
    kept = sorted(keep, key=lambda k: (-items[k][1], str(k)))
    return [(key, tuple(items[key])) for key in kept], tuple(rest)


_SPACES = re.compile(r'\s+')
_COMMENT_LINE = re.compile(r'--[^\n]*')
_COMMENT_BLOCK = re.compile(r'/\*.*?\*/', re.S)
_TABLE = re.compile(r'\b(?:from|join|update|into)\s+(?:only\s+)?("?[a-z_][a-z0-9_$]*"?(?:\s*\.\s*"?[a-z_][a-z0-9_$]*"?)?)',
                    re.I)
# Имена CTE (WITH variants AS (…), q AS (…)) — не таблицы: «variants · q · wiki_ai_chunks» в подписи вместо
# «wiki_ai_chunks» (стенд 07.12.2026).
_CTE = re.compile(r'(?:\bwith\s+(?:recursive\s+)?|,\s*)("?[a-z_][a-z0-9_$]*"?)\s*(?:\([^()]*\)\s*)?as\s+'
                  r'(?:not\s+)?(?:materialized\s+)?\(', re.I)
_NOT_TABLES = {'select', 'lateral', 'unnest', 'generate_series', 'jsonb_array_elements', 'jsonb_each',
               'json_array_elements', 'jsonb_to_recordset', 'json_to_recordset', 'values', 'with', 'set'}


def preview(text, limit=220):
    """Текст запроса в одну строку для списка: без комментариев и лишних пробелов, с многоточием."""
    if not text:
        return ''
    flat = _SPACES.sub(' ', _COMMENT_BLOCK.sub(' ', _COMMENT_LINE.sub(' ', text))).strip()
    return flat if len(flat) <= limit else flat[:limit - 1].rstrip() + '…'


def tables_in_query(text, limit=3):
    """Таблицы, которые запрос читает или пишет, — по порядку появления, без системных и без повторов.

    Подпись «по какой таблице» у строки списка — короче и понятнее текста запроса: по имени таблицы видно и
    раздел портала. Разбор нарочно простой: FROM/JOIN/UPDATE/INTO и имя после них."""
    if not text:
        return []
    found = []
    clean = _COMMENT_BLOCK.sub(' ', _COMMENT_LINE.sub(' ', text))
    ctes = {match.group(1).replace('"', '').lower() for match in _CTE.finditer(clean)}
    for match in _TABLE.finditer(clean):
        name = match.group(1).replace('"', '').replace(' ', '')
        bare = name.split('.')[-1].lower()
        if (bare in _NOT_TABLES or bare in ctes or bare.startswith('pg_')
                or name.lower().startswith(('pg_catalog.', 'information_schema.'))):
            continue
        if bare not in found:
            found.append(bare)
        if len(found) >= limit:
            break
    return found


def ratio(part, whole):
    """Доля или None, если делить не на что: на экране это «—», а не ноль."""
    if part is None or not whole:
        return None
    return part / whole


def round_or_none(value, digits=2):
    return None if value is None else round(float(value), digits)


def clamp_gap(seconds, limit=300):
    """Интервал между снимками длиннее пяти минут (сборщик стоял — выкладка, сбой) в скорость не берётся: его
    прирост размазал бы паузу по одной точке графика всплеском."""
    return seconds is not None and 0 < seconds <= limit


def minutes_ago(moment, now):
    return (now - moment) / timedelta(minutes=1)
