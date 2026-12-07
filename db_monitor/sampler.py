# -*- coding: utf-8 -*-
"""Сборщик раздела «База данных»: снимок раз в минуту, своим потоком в роли worker.

Свой поток, а не задача общего пула бота (4 нити): шаг короткий (десятки миллисекунд), но идёт каждую минуту и
не должен ни ждать отбивок и прогонов, ни занимать их место. Поток один на прод — планировщик и сторожа живут
только в роли worker (bot_schedule2.ROLE_RUNS_BOT), поэтому базу отсчёта (прошлый снимок pg_stat_statements) и
недописанное окно сборщик держит в памяти: после перезапуска первая минута только задаёт базу отсчёта, а
недописанное окно (до 10 минут разреза по запросам) теряется — общие ряды при этом не рвутся, их счётчики
накопительные.

Окружение:
    DB_MONITOR                 0 — сборщик выключен (раздел покажет, когда был последний снимок)
    DB_MONITOR_INTERVAL_SEC    шаг снимка (60, 15…600)
    DB_MONITOR_SAMPLES_DAYS    сколько суток хранить снимки (45, 2…400)
    DB_MONITOR_QUERY_DAYS      сколько суток хранить разрез по запросам (8 — период «Неделя» целиком, 1…90)
    DB_MONITOR_TOP_TIME        сколько верхних запросов окна по времени хранить (100, 10…500)
    DB_MONITOR_TOP_CALLS       … и по числу вызовов (50, 0…500)

Верх окна (замер прода 07.12.2026, 13:00): за 10 минут вызывается ~1050 разных запросов, 95 % времени дают верхние
87, 99 % — 258; 95 % вызовов — верхние 310. 100 по времени и 50 по вызовам — ~97 % времени и ~85 % вызовов
поимённо, остальное — строкой «прочие»; это ~130 строк на окно, ~19 тыс. в сутки, ~25 МБ за 8 суток с индексами.
"""
import logging
import os
import threading
import time

from . import collect, rates, schema, store

log = logging.getLogger(__name__)

SIZE_EVERY_SEC = 600
PRUNE_EVERY_SEC = 3600
SOURCE_RETRY_SEC = 3600
ERROR_LOG_EVERY_SEC = 900
STATEMENT_TIMEOUT = '20s'


def _env_int(name, default, minimum, maximum):
    try:
        value = int(str(os.getenv(name, '')).strip() or default)
    except (TypeError, ValueError):
        value = default
    return max(minimum, min(maximum, value))


def enabled():
    return str(os.getenv('DB_MONITOR', '')).strip().lower() not in ('0', 'false', 'no', 'off', 'нет')


def samples_days():
    return _env_int('DB_MONITOR_SAMPLES_DAYS', 45, 2, 400)


def query_days():
    return _env_int('DB_MONITOR_QUERY_DAYS', 8, 1, 90)


class Sampler:
    def __init__(self, db, *, interval_seconds=60, top_by_time=100, top_by_calls=50, keep_samples_days=45,
                 keep_query_days=8, monotonic=time.monotonic):
        self.db = db
        self.interval = interval_seconds
        self.top_by_time = top_by_time
        self.top_by_calls = top_by_calls
        self.keep_samples_days = keep_samples_days
        self.keep_query_days = keep_query_days
        self._monotonic = monotonic
        self._source = None          # collect.Source; False — расширения нет (проверить снова через час)
        self._source_retry_at = 0.0
        self._prev = None            # (снято_в, обнуление, снимок) — база отсчёта приростов
        self._window = None          # rates.Window — недописанное окно
        self._texted = set()         # ключи, чей текст уже сохранён или спрошен в этом процессе
        self._size_due = 0.0
        self._prune_due = 0.0
        self._error_logged_at = None
        self._stop = threading.Event()

    # ── поток ────────────────────────────────────────────────────────────────────────────────────────────

    def run(self):
        log.info('База данных (раздел): сборщик запущен, снимок раз в %d с', self.interval)
        while not self._stop.is_set():
            self.step()
            # Ровная сетка снимков (+1 с от начала минуты): соседние снимки — ровно через шаг, а точки графика
            # ложатся в свои минуты, сколько бы ни длился сам шаг.
            self._stop.wait(self.interval - time.time() % self.interval + 1.0)

    def stop(self):
        self._stop.set()

    def step(self):
        """Шаг с перехватом: сбой одной минуты не останавливает поток, в журнал — не чаще раза в 15 минут."""
        try:
            return self.tick()
        except Exception:
            now = self._monotonic()
            if self._error_logged_at is None or now - self._error_logged_at >= ERROR_LOG_EVERY_SEC:
                self._error_logged_at = now
                log.exception('База данных (раздел): снимок не записан')
            return None

    # ── шаг ──────────────────────────────────────────────────────────────────────────────────────────────

    def tick(self):
        if not schema.ensure_schema(self.db):
            return None
        now = self._monotonic()
        with self.db._get_cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout = %s", (STATEMENT_TIMEOUT,))
            sample = collect.database_counters(cursor)
            sample.update(collect.activity(cursor))
            at = sample.pop('at')
            if now >= self._size_due:
                sample['db_size_bytes'] = collect.database_size(cursor)
            taken = self._statements(cursor)
            deltas = interval = prev_at = None
            texted = set()
            if taken is not None:
                at = taken[0]
                if self._prev is not None:
                    prev_at, prev_reset, prev_snapshot = self._prev
                    interval = (taken[0] - prev_at).total_seconds()
                    deltas = rates.statement_deltas(prev_snapshot, taken[2], prev_at,
                                                    reset_changed=taken[1] != prev_reset)
                    calls, exec_ms, rows = rates.totals(deltas)[:3]
                    sample.update(q_seconds=rates.covered_seconds(prev_at, taken[0], prev_reset, taken[1]),
                                  q_calls=calls, q_exec_ms=exec_ms, q_rows=rows)
                    texted = self._save_texts(cursor, deltas)
            sample['sampled_at'] = at
            store.insert_sample(cursor, sample)
        # Дальше — только после коммита снимка: упади запись, база отсчёта и окно остались бы прежними, и
        # следующая минута честно посчитала бы прирост за обе.
        if 'db_size_bytes' in sample:
            self._size_due = now + SIZE_EVERY_SEC
        self._prev = None if taken is None else taken
        self._texted.update(texted)
        ready = self._advance_window(deltas, interval, prev_at, at) if deltas is not None else None
        if ready:
            self._flush(ready)
        if now >= self._prune_due:
            self._prune_due = now + PRUNE_EVERY_SEC
            self._prune()
        return sample

    def _statements(self, cursor):
        """Снимок pg_stat_statements под SAVEPOINT: расширения нет или оно не загружено — шаг идёт без разреза
        по запросам, а проверка повторяется через час (вдруг включили)."""
        now = self._monotonic()
        if self._source is False and now < self._source_retry_at:
            return None
        cursor.execute('SAVEPOINT db_monitor_statements')
        try:
            if not self._source:
                self._source = collect.statements_source(cursor) or False
            taken = collect.statements_snapshot(cursor, self._source) if self._source else None
            cursor.execute('RELEASE SAVEPOINT db_monitor_statements')
        except Exception as error:
            cursor.execute('ROLLBACK TO SAVEPOINT db_monitor_statements')
            log.warning('База данных (раздел): pg_stat_statements недоступна (%s) — разрез по запросам выключен на час',
                        str(error).splitlines()[0][:200] if str(error) else type(error).__name__)
            self._source = False
            taken = None
        if self._source is False:
            self._source_retry_at = now + SOURCE_RETRY_SEC
            self._prev = None
        return taken

    def _save_texts(self, cursor, deltas):
        """Текст нового запроса — сразу, как сборщик его увидел: сейчас запись в pg_stat_statements точно есть.

        К записи окна (до 10 минут спустя) статистику могли сбросить — на проде её сбрасывают каждые 3–5 часов, и
        редкий тяжёлый запрос, вызванный до сброса, оставался в окне без текста (стенд 07.12.2026: 8 из 135).
        Каждый ключ спрашивается один раз за жизнь процесса; известные базе — без чтения файла текстов. Возвращает
        ключи, которые больше спрашивать не нужно (учитываются после коммита снимка)."""
        keys = [key for key in deltas if key not in self._texted]
        if not keys or not self._source:
            return set()
        known = store.known_queries(cursor, keys)
        want = [key for key in keys if not known.get(key, (None, False))[1]]
        if want:
            cursor.execute('SAVEPOINT db_monitor_texts')
            try:
                texts = collect.statement_texts(cursor, self._source, want)
                found = {key: value for key, value in texts.items() if value[1]}
                if found:
                    store.add_queries(cursor, found)
                cursor.execute('RELEASE SAVEPOINT db_monitor_texts')
            except Exception:
                cursor.execute('ROLLBACK TO SAVEPOINT db_monitor_texts')
                log.warning('База данных (раздел): тексты новых запросов не сохранены — спрошу при записи окна')
                return {key for key in keys if key not in want}
        return set(keys)

    def _advance_window(self, deltas, seconds, prev_at, at):
        """Прирост минуты — в окно по середине интервала. Окно сменилось — прежнее отдаётся на запись.
        Интервал длиннее пяти минут (сборщик стоял) в окно не идёт — как и в рядах (store.MAX_STEP_SECONDS)."""
        if not rates.clamp_gap(seconds, store.MAX_STEP_SECONDS):
            ready, self._window = self._window, None
            return ready
        start = rates.interval_window(prev_at, at)
        ready = None
        if self._window is not None and self._window.start != start:
            ready, self._window = self._window, None
        if self._window is None:
            self._window = rates.Window(start)
        self._window.add(deltas, seconds)
        return ready

    def _flush(self, window):
        """Окно — в базу: верхние запросы по времени и вызовам, остальное суммой; новым запросам — текст."""
        if not window:
            return
        rows, rest = rates.split_top(window.items, self.top_by_time, self.top_by_calls)
        keys = [key for key, _ in rows]
        try:
            with self.db._get_cursor() as cursor:
                cursor.execute("SET LOCAL statement_timeout = %s", (STATEMENT_TIMEOUT,))
                known = store.known_queries(cursor, keys)
                missing = [key for key in keys if key not in known or not known[key][1]]
                texts = {}
                if missing and self._source:
                    cursor.execute('SAVEPOINT db_monitor_texts')
                    try:
                        texts = collect.statement_texts(cursor, self._source, missing)
                        cursor.execute('RELEASE SAVEPOINT db_monitor_texts')
                    except Exception:
                        cursor.execute('ROLLBACK TO SAVEPOINT db_monitor_texts')
                        log.warning('База данных (раздел): тексты запросов не прочитаны — запишу без них')
                refs = {key: value[0] for key, value in known.items()}
                refs.update(store.add_queries(cursor, {key: texts.get(key, (None, None)) for key in missing}))
                store.touch_queries(cursor, [refs[key] for key in keys if key in known])
                store.insert_window(cursor, window.start, [(refs[key], values) for key, values in rows], rest)
        except Exception:
            log.exception('База данных (раздел): окно %s не записано', window.start)

    def _prune(self):
        try:
            with self.db._get_cursor() as cursor:
                cursor.execute("SET LOCAL statement_timeout = '60s'")
                removed = store.prune(cursor, self.keep_samples_days, self.keep_query_days)
            if any(removed.values()):
                log.info('База данных (раздел): убрано старое — %s', removed)
        except Exception:
            log.exception('База данных (раздел): уборка старых снимков не удалась')


def build_sampler(db):
    return Sampler(
        db,
        interval_seconds=_env_int('DB_MONITOR_INTERVAL_SEC', 60, 15, 600),
        top_by_time=_env_int('DB_MONITOR_TOP_TIME', 100, 10, 500),
        top_by_calls=_env_int('DB_MONITOR_TOP_CALLS', 50, 0, 500),
        keep_samples_days=samples_days(),
        keep_query_days=query_days(),
    )


def start(db):
    """Поток сборщика. False — выключен окружением."""
    if not enabled():
        log.info('База данных (раздел): сборщик выключен переменной DB_MONITOR')
        return False
    sampler = build_sampler(db)
    threading.Thread(target=sampler.run, name='db-monitor', daemon=True).start()
    return True
