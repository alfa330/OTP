# -*- coding: utf-8 -*-
"""Ответы раздела из строк базы: ряды графиков, «сейчас», верх запросов, сеансы, таблицы. Без базы и Flask.

Время наружу — миллисекунды эпохи: экран показывает их по Алматы сам, и TIMESTAMPTZ не превращается по дороге в
«время UTC строкой» (ловушка, уже стоившая разборов). Скорости — в штуках в секунду, размеры — в байтах; «нет
данных» — null, а не ноль: на графике это разрыв, в плитке «—».
"""
import re
from datetime import datetime, timedelta, timezone

from . import rates

ALMATY = timezone(timedelta(hours=5))
ORIGIN = datetime(2000, 1, 3, tzinfo=ALMATY)       # то же начало сетки, что store.ORIGIN
STALE_AFTER_SECONDS = 180
APP_PREFIX = 'icore-'
_ODYSSEY_SUFFIX = re.compile(r'\s+-\s+(\d{1,3}(?:\.\d{1,3}){3}|[0-9a-f:]+):\d+$', re.I)


def ms(moment):
    return None if moment is None else int(moment.timestamp() * 1000)


def _num(value, digits=None):
    if value is None:
        return None
    value = float(value)
    return round(value, digits) if digits is not None else value


def _int(value):
    return None if value is None else int(value)


def grid(start, end, step_seconds):
    """Начала шагов периода на сетке от ORIGIN — те же, что даёт date_bin в базе."""
    step = timedelta(seconds=step_seconds)
    first = ORIGIN + ((start - ORIGIN) // step) * step
    out = []
    moment = first
    while moment <= end:
        out.append(moment)
        moment += step
    return out


def point(row, block_size):
    """Одна точка графиков из строки store.series. Скорости — на секунды с данными, а не на длину шага: шаг, где
    сборщик стоял половину времени, не показывает половинную нагрузку."""
    secs = float(row.get('secs') or 0)
    q_secs = float(row.get('q_secs') or 0)
    q_calls = row.get('q_calls')
    blks_read, blks_hit = row.get('blks_read'), row.get('blks_hit')
    reads = None if blks_read is None or blks_hit is None else float(blks_read) + float(blks_hit)
    return {
        't': ms(row['bucket']),
        'qps': _num(q_calls / q_secs, 2) if q_secs and q_calls is not None else None,
        'qps_peak': _num(row.get('q_peak'), 2),
        'avg_ms': _num(row['q_exec_ms'] / q_calls, 3) if q_calls else None,
        'tps': _num(row['xacts'] / secs, 2) if secs and row.get('xacts') is not None else None,
        'rollback_share': _num(rates.ratio(row.get('rollbacks'), row.get('xacts')), 4),
        'cache_hit': _num(rates.ratio(blks_hit, reads), 5) if reads else None,
        'read_bps': _num(float(blks_read) * block_size / secs, 1) if secs and blks_read is not None else None,
        'rows_read_s': _num(row['tup_read'] / secs, 1) if secs and row.get('tup_read') is not None else None,
        'rows_written_s': _num(row['tup_written'] / secs, 2) if secs and row.get('tup_written') is not None else None,
        'conn_app': _num(row.get('conn_app'), 1),
        'conn_app_max': _int(row.get('conn_app_max')),
        'conn_active': _num(row.get('conn_active'), 2),
        'conn_active_max': _int(row.get('conn_active_max')),
        'conn_idle': _num(row.get('conn_idle'), 1),
        'conn_idle_tx_max': _int(row.get('conn_idle_tx_max')),
        'conn_waiting_max': _int(row.get('conn_waiting_max')),
        'conn_total_max': _int(row.get('conn_total_max')),
        'longest_query_s': _num(row.get('longest_query_s'), 2),
        'longest_xact_s': _num(row.get('longest_xact_s'), 2),
        'deadlocks': _int(row.get('deadlocks')),
        'temp_bytes': _int(row.get('temp_bytes')),
        'db_size_bytes': _int(row.get('db_size_bytes')),
    }


EMPTY_POINT_KEYS = ('qps', 'qps_peak', 'avg_ms', 'tps', 'rollback_share', 'cache_hit', 'read_bps', 'rows_read_s',
                    'rows_written_s', 'conn_app', 'conn_app_max', 'conn_active', 'conn_active_max', 'conn_idle',
                    'conn_idle_tx_max', 'conn_waiting_max', 'conn_total_max', 'longest_query_s', 'longest_xact_s',
                    'deadlocks', 'temp_bytes', 'db_size_bytes')


def build_series(rows, start, end, step_seconds, block_size=8192):
    """Ряд на всю сетку периода: шаги без снимков — точками с null (разрыв линии, а не провал в ноль)."""
    by_bucket = {ms(row['bucket']): point(row, block_size) for row in rows}
    out = []
    for moment in grid(start, end, step_seconds):
        key = ms(moment)
        out.append(by_bucket.get(key) or dict({'t': key}, **{name: None for name in EMPTY_POINT_KEYS}))
    return out


def build_totals(rows, block_size=8192):
    """Итоги периода из тех же строк, что и график, — числа в плитках и на графике не расходятся."""
    def total(name):
        values = [float(row[name]) for row in rows if row.get(name) is not None]
        return sum(values) if values else None

    secs, q_secs, q_calls = total('secs'), total('q_secs'), total('q_calls')
    xacts, hit, read = total('xacts'), total('blks_hit'), total('blks_read')
    peaks = [float(row['q_peak']) for row in rows if row.get('q_peak') is not None]
    exec_ms = total('q_exec_ms')
    return {
        'queries': _int(q_calls),
        'queries_seconds': _num(q_secs, 0),
        'qps_avg': _num(q_calls / q_secs, 2) if q_secs and q_calls is not None else None,
        'qps_peak': _num(max(peaks), 2) if peaks else None,
        'avg_ms': _num(exec_ms / q_calls, 3) if q_calls and exec_ms is not None else None,
        'exec_seconds': _num(exec_ms / 1000.0, 1) if exec_ms is not None else None,
        'transactions': _int(xacts),
        'tps_avg': _num(xacts / secs, 2) if secs and xacts is not None else None,
        'rollbacks': _int(total('rollbacks')),
        'deadlocks': _int(total('deadlocks')),
        'temp_files': _int(total('temp_files')),
        'temp_bytes': _int(total('temp_bytes')),
        'cache_hit': _num(rates.ratio(hit, (hit or 0) + (read or 0)), 5) if hit is not None else None,
        'disk_read_bytes': _int(read * block_size) if read is not None else None,
        'rows_written': _int(total('tup_written')),
        'covered_seconds': _num(secs, 0),
        'longest_query_s': _num(max((float(r['longest_query_s']) for r in rows
                                     if r.get('longest_query_s') is not None), default=None), 2),
        'conn_app_max': _int(max((r['conn_app_max'] for r in rows if r.get('conn_app_max') is not None),
                                 default=None)),
        'conn_waiting_max': _int(max((r['conn_waiting_max'] for r in rows
                                      if r.get('conn_waiting_max') is not None), default=None)),
    }


def build_now(latest, now, interval_hint=60):
    """Плитки «сейчас» — из двух последних снимков: скорость за последнюю минуту, соединения на момент снимка.

    stale — сборщик молчит дольше трёх минут (выкладка, сбой, выключен): экран пишет «данные на HH:MM»."""
    if not latest:
        return {'at': None, 'stale': True}
    last = latest[0]
    out = {
        'at': ms(last['sampled_at']),
        'stale': (now - last['sampled_at']).total_seconds() > max(STALE_AFTER_SECONDS, 3 * interval_hint),
        'conn_total': _int(last.get('conn_total')),
        'conn_app': _int(last.get('conn_app')),
        'conn_active': _int(last.get('conn_active')),
        'conn_idle': _int(last.get('conn_idle')),
        'conn_idle_tx': _int(last.get('conn_idle_tx')),
        'conn_waiting': _int(last.get('conn_waiting')),
        'longest_query_s': _num(last.get('longest_query_s'), 2),
        'longest_xact_s': _num(last.get('longest_xact_s'), 2),
        'qps': None, 'avg_ms': None, 'tps': None,
    }
    seconds, calls = last.get('q_seconds'), last.get('q_calls')
    if rates.clamp_gap(seconds) and calls is not None:
        out['qps'] = _num(calls / seconds, 2)
        out['avg_ms'] = _num(last['q_exec_ms'] / calls, 3) if calls else None
    if len(latest) > 1:
        prev = latest[1]
        gap = (last['sampled_at'] - prev['sampled_at']).total_seconds()
        moved = (last['xact_commit'] + last['xact_rollback']) - (prev['xact_commit'] + prev['xact_rollback'])
        if rates.clamp_gap(gap) and last.get('stats_reset') == prev.get('stats_reset') and moved >= 0:
            out['tps'] = _num(moved / gap, 2)
    return out


# ── запросы ──────────────────────────────────────────────────────────────────────────────────────────────

def query_item(row, totals, block_size=8192):
    exec_ms, calls = float(row['exec_ms'] or 0), int(row['calls'] or 0)
    text = row.get('query')
    return {
        'ref': int(row['ref']),
        'preview': rates.preview(text) if text else None,
        'tables': rates.tables_in_query(text),
        'role': row.get('role'),
        'toplevel': bool(row.get('toplevel', True)),
        'calls': calls,
        'exec_ms': _num(exec_ms, 1),
        'mean_ms': _num(exec_ms / calls, 3) if calls else None,
        'rows': _int(row.get('row_count')),
        'read_bytes': _int((row.get('shared_read') or 0) * block_size),
        'hit_ratio': _num(rates.ratio(row.get('shared_hit'), (row.get('shared_hit') or 0) + (row.get('shared_read') or 0)), 5)
        if (row.get('shared_hit') or row.get('shared_read')) else None,
        'temp_bytes': _int((row.get('temp_written') or 0) * block_size),
        'share_time': _num(rates.ratio(exec_ms, float(totals.get('exec_ms') or 0)), 5),
        'share_calls': _num(rates.ratio(calls, float(totals.get('calls') or 0)), 5),
        'last_window': ms(row.get('last_window')),
    }


def build_queries(rows, totals, block_size=8192, with_other=True):
    """Список запросов и строка «прочие» — всё, что за период не попало в список: запросы ниже верха окна
    (сборщик хранит их одной суммой) и поимённые за пределами выдачи. Итог периода — знаменатель долей."""
    items = [query_item(row, totals, block_size) for row in rows]
    other = None
    if with_other:
        other_calls = max(0, int(totals.get('calls') or 0) - sum(item['calls'] for item in items))
        other_ms = max(0.0, float(totals.get('exec_ms') or 0) - sum(item['exec_ms'] or 0 for item in items))
        other = {
            'calls': other_calls,
            'exec_ms': _num(other_ms, 1),
            'share_time': _num(rates.ratio(other_ms, float(totals.get('exec_ms') or 0)), 5),
            'share_calls': _num(rates.ratio(other_calls, float(totals.get('calls') or 0)), 5),
        }
    summary = {
        'calls': int(totals.get('calls') or 0),
        'exec_ms': _num(totals.get('exec_ms') or 0, 1),
        'rows': int(totals.get('row_count') or 0),
        'read_bytes': int(totals.get('shared_read') or 0) * block_size,
        'windows': int(totals.get('windows') or 0),
        'first_window': ms(totals.get('first_window')),
        'last_window': ms(totals.get('last_window')),
    }
    return items, other, summary


def build_query_now(row, block_size=8192):
    """Счётчики записи «с начала учёта» из pg_stat_statements — для карточки запроса."""
    if not row:
        return None
    hit, read = row.get('shared_hit') or 0, row.get('shared_read') or 0
    return {
        'calls': _int(row.get('calls')),
        'mean_ms': _num(row.get('mean_ms'), 3),
        'min_ms': _num(row.get('min_ms'), 3),
        'max_ms': _num(row.get('max_ms'), 3),
        'stddev_ms': _num(row.get('stddev_ms'), 3),
        'total_ms': _num(row.get('total_ms'), 1),
        'rows': _int(row.get('rows')),
        'hit_ratio': _num(rates.ratio(hit, hit + read), 5) if (hit or read) else None,
        'read_bytes': _int(read * block_size),
        'temp_bytes': _int((row.get('temp_written') or 0) * block_size),
        'wal_bytes': _int(row.get('wal_bytes')),
        'since': ms(row.get('since')),
    }


def build_query_series(rows, start, end, step_seconds):
    by_bucket = {ms(row['bucket']): row for row in rows}
    out = []
    for moment in grid(start, end, step_seconds):
        row = by_bucket.get(ms(moment))
        calls = int(row['calls']) if row else None
        out.append({
            't': ms(moment),
            'calls': calls,
            'mean_ms': _num(float(row['exec_ms']) / calls, 3) if row and calls else None,
            'exec_ms': _num(row['exec_ms'], 1) if row else None,
        })
    return out


# ── сеансы ───────────────────────────────────────────────────────────────────────────────────────────────

def app_of(application_name):
    """Кто держит соединение: роль процесса портала и под — из application_name.

    Портал подписывает соединения «icore-<роль>-<под>» (db/core.py); пулер Odyssey дописывает « - адрес:порт»
    клиента. Соединения старого кода — «unknown - 10.21.0.18:…»: тогда видно только узел кластера."""
    raw = str(application_name or '').strip()
    match = _ODYSSEY_SUFFIX.search(raw)
    host = None
    if match:
        host = match.group(1)
        raw = raw[:match.start()].strip()
    if raw.startswith(APP_PREFIX):
        rest = raw[len(APP_PREFIX):]
        role, _, pod = rest.partition('-')
        return {'app': role or 'portal', 'pod': pod or None, 'host': host, 'label': raw}
    if not raw or raw == 'unknown':
        return {'app': None, 'pod': None, 'host': host, 'label': raw or None}
    return {'app': 'other', 'pod': None, 'host': host, 'label': raw}


def build_live(sessions, own_role, now):
    """Сеансы сейчас: счётчики, кто держит соединения (роль и под портала), занятые сеансы по длительности."""
    counts = {'total': len(sessions), 'app': 0, 'active': 0, 'idle': 0, 'idle_tx': 0, 'waiting': 0, 'other_roles': 0}
    others = {}
    holders = {}
    busy = []
    blocking = {}
    for item in sessions:
        for pid in item.get('blocked_by') or []:
            blocking[pid] = blocking.get(pid, 0) + 1
    for item in sessions:
        if item.get('role') != own_role:
            counts['other_roles'] += 1
            name = item.get('role') or (item.get('backend_type') or 'служебные')
            others[name] = others.get(name, 0) + 1
            continue
        counts['app'] += 1
        state = item.get('state') or ''
        if state == 'active':
            counts['active'] += 1
        elif state == 'idle':
            counts['idle'] += 1
        elif state.startswith('idle in transaction'):
            counts['idle_tx'] += 1
        if item.get('wait_type') == 'Lock':
            counts['waiting'] += 1
        who = app_of(item.get('application'))
        key = (who['app'] or '', who['pod'] or '', '' if who['pod'] else (who['host'] or ''))
        holder = holders.setdefault(key, {'app': who['app'], 'pod': who['pod'],
                                          'host': None if who['pod'] else who['host'],
                                          'total': 0, 'active': 0, 'idle_tx': 0})
        holder['total'] += 1
        if state == 'active':
            holder['active'] += 1
        elif state.startswith('idle in transaction'):
            holder['idle_tx'] += 1
        if state and state != 'idle':
            busy.append({
                'pid': item['pid'],
                'app': who['app'], 'pod': who['pod'],
                'state': state,
                'wait': ' · '.join(part for part in (item.get('wait_type'), item.get('wait_event')) if part) or None,
                'query_s': _num(item.get('query_s'), 2),
                'xact_s': _num(item.get('xact_s'), 2),
                'state_s': _num(item.get('state_s'), 2),
                'blocked_by': list(item.get('blocked_by') or []),
                'blocking': blocking.get(item['pid'], 0),
                'query': item.get('query'),
            })
    busy.sort(key=lambda row: -((row['xact_s'] if row['state'].startswith('idle in transaction')
                                 else row['query_s']) or 0))
    order = {'api': 0, 'realtime': 1, 'worker': 2, 'all': 3}
    apps = sorted(holders.values(), key=lambda h: (order.get(h['app'], 9), h['app'] or '', h['pod'] or '',
                                                   h['host'] or ''))
    return {
        'at': ms(now),
        'counts': counts,
        'holders': apps,
        'others': [{'role': name, 'count': count} for name, count in sorted(others.items(), key=lambda kv: -kv[1])],
        'sessions': busy,
    }


# ── таблицы ──────────────────────────────────────────────────────────────────────────────────────────────

def build_tables(rows):
    items = []
    totals = {'count': 0, 'total_bytes': 0, 'index_bytes': 0, 'live_rows': 0, 'dead_rows': 0}
    for row in rows:
        live, dead = int(row.get('live_rows') or 0), int(row.get('dead_rows') or 0)
        seq, idx = int(row.get('seq_scans') or 0), int(row.get('index_scans') or 0)
        items.append({
            'name': row['name'] if row.get('schema') in (None, 'public') else '%s.%s' % (row['schema'], row['name']),
            'total_bytes': int(row.get('total_bytes') or 0),
            'heap_bytes': int(row.get('heap_bytes') or 0),
            'index_bytes': int(row.get('index_bytes') or 0),
            'live_rows': live,
            'dead_rows': dead,
            'dead_share': _num(rates.ratio(dead, live + dead), 4) if (live + dead) else None,
            'modified_rows': _int(row.get('modified_rows')),
            'seq_scans': seq,
            'seq_rows': _int(row.get('seq_rows')),
            'index_scans': idx,
            'seq_share': _num(rates.ratio(seq, seq + idx), 4) if (seq + idx) else None,
            'written_rows': int(row.get('inserted') or 0) + int(row.get('updated') or 0) + int(row.get('deleted') or 0),
            'vacuumed_at': ms(row.get('vacuumed_at')),
            'analyzed_at': ms(row.get('analyzed_at')),
        })
        totals['count'] += 1
        totals['total_bytes'] += items[-1]['total_bytes']
        totals['index_bytes'] += items[-1]['index_bytes']
        totals['live_rows'] += live
        totals['dead_rows'] += dead
    items.sort(key=lambda item: (-item['total_bytes'], item['name']))
    return items, totals
