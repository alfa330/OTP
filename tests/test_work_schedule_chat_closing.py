"""«Закрытие чатов» дольше 10 минут — на подтверждение СВ (решение владельца 30.11.2026).

Правило: интервал «Закрытия чатов» до 10 минут включительно идёт в часы сразу, дольше —
весь, только после «Подтвердить» супервайзера; с 01.12.2026; биллинг чата не трогается.
Логика — work_schedules/chat_closing.py, проводка — пересчёт часов (db/group_late.py),
флаги дня (db/schedules.py), ручка решения (bot_schedule2.py) и окно дня (src/App.jsx).
"""

import ast
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from work_schedules import chat_closing as cc  # noqa: E402


def dt(text):
    return datetime.fromisoformat(text)


def review(start, end, decision, decided_at='2026-12-02T12:00:00', rid=1, **extra):
    return dict({'id': rid, 'start_at': dt(start), 'end_at': dt(end), 'decision': decision,
                 'decided_at': dt(decided_at)}, **extra)


# ── Правило ───────────────────────────────────────────────────────────────────────────────

def test_ten_minutes_exactly_go_to_hours_and_longer_needs_review():
    assert not cc.is_long(dt('2026-12-01T10:00:00'), dt('2026-12-01T10:10:00'))
    assert cc.is_long(dt('2026-12-01T10:00:00'), dt('2026-12-01T10:10:01'))
    assert cc.THRESHOLD_SECONDS == 600


def test_rule_starts_on_first_of_december():
    assert cc.REVIEW_START_DATE == date(2026, 12, 1)
    assert not cc.applies_on(date(2026, 11, 30))
    assert cc.applies_on(date(2026, 12, 1))
    assert not cc.applies_on(None)


def test_closing_keys_are_syntony_busy_and_chat2desk_holiday():
    assert cc.is_closing_key('закрытие чатов')
    assert cc.is_closing_key(' Закрытие   ЧАТОВ ')
    assert cc.is_closing_key('holiday')
    assert not cc.is_closing_key('онлайн')
    assert not cc.is_closing_key('занят')  # «занят» телефонии — разговор, не закрытие чатов


def test_status_through_midnight_is_one_interval():
    segments = [(dt('2026-12-01T23:55:00'), dt('2026-12-02T00:00:00')),
                (dt('2026-12-02T00:00:00'), dt('2026-12-02T00:08:00'))]
    assert cc.long_intervals(segments) == [(dt('2026-12-01T23:55:00'), dt('2026-12-02T00:08:00'))]


def test_pieces_with_a_sub_second_gap_join_but_a_real_status_between_splits():
    joined = [(dt('2026-12-01T10:00:00'), dt('2026-12-01T10:06:00')),
              (dt('2026-12-01T10:06:01.500000'), dt('2026-12-01T10:12:00'))]
    assert cc.long_intervals(joined) == [(dt('2026-12-01T10:00:00'), dt('2026-12-01T10:12:00'))]
    split = [(dt('2026-12-01T10:00:00'), dt('2026-12-01T10:06:00')),
             (dt('2026-12-01T10:06:03'), dt('2026-12-01T10:12:00'))]
    assert cc.long_intervals(split) == []


def test_unsorted_and_overlapping_pieces_merge():
    segments = [(dt('2026-12-01T10:05:00'), dt('2026-12-01T10:20:00')),
                (dt('2026-12-01T10:00:00'), dt('2026-12-01T10:07:00')),
                (dt('2026-12-01T10:30:00'), dt('2026-12-01T10:30:00'))]
    assert cc.merge_closing(segments) == [(dt('2026-12-01T10:00:00'), dt('2026-12-01T10:20:00'))]


def test_day_chunk_rounds_like_status_segments_of_the_day():
    start, end = dt('2026-12-01T23:55:00.400000'), dt('2026-12-02T00:08:00.200000')
    assert cc.day_chunk(start, end, date(2026, 12, 1)) == (86100, 86400)
    assert cc.day_chunk(start, end, date(2026, 12, 2)) == (0, 481)
    assert cc.day_chunk(start, end, date(2026, 12, 3)) is None


# ── Решение СВ ────────────────────────────────────────────────────────────────────────────

def test_interval_without_decision_waits():
    status, chosen = cc.decision_for(dt('2026-12-01T10:00:00'), dt('2026-12-01T10:25:00'), [])
    assert (status, chosen) == (cc.PENDING, None)


def test_decision_covering_the_interval_applies_with_resync_tolerance():
    reviews = [review('2026-12-01T10:00:30', '2026-12-01T10:24:30', cc.CONFIRMED)]
    status, _ = cc.decision_for(dt('2026-12-01T10:00:00'), dt('2026-12-01T10:25:00'), reviews)
    assert status == cc.CONFIRMED


def test_interval_that_grew_after_the_decision_waits_again():
    reviews = [review('2026-12-01T10:00:00', '2026-12-01T10:15:00', cc.CONFIRMED)]
    status, _ = cc.decision_for(dt('2026-12-01T10:00:00'), dt('2026-12-01T10:40:00'), reviews)
    assert status == cc.PENDING


def test_latest_decision_wins():
    reviews = [
        review('2026-12-01T10:00:00', '2026-12-01T10:25:00', cc.CONFIRMED, '2026-12-02T09:00:00', 1),
        review('2026-12-01T09:59:00', '2026-12-01T10:25:00', cc.REJECTED, '2026-12-02T09:05:00', 2),
    ]
    status, chosen = cc.decision_for(dt('2026-12-01T10:00:00'), dt('2026-12-01T10:25:00'), reviews)
    assert (status, chosen['id']) == (cc.REJECTED, 2)


def test_unknown_decision_value_is_ignored():
    reviews = [review('2026-12-01T10:00:00', '2026-12-01T10:25:00', 'pending')]
    assert cc.decision_for(dt('2026-12-01T10:00:00'), dt('2026-12-01T10:25:00'), reviews)[0] == cc.PENDING


def test_day_flag_like_training():
    assert cc.day_status([]) is None
    assert cc.day_status([cc.CONFIRMED, cc.PENDING]) == cc.PENDING
    assert cc.day_status([cc.CONFIRMED, cc.REJECTED]) == cc.CONFIRMED
    assert cc.day_status([cc.REJECTED, cc.REJECTED]) == cc.REJECTED


def test_shown_interval_is_found_among_current_ones_by_overlap():
    items = [{'start': dt('2026-12-01T08:00:00'), 'end': dt('2026-12-01T08:30:00')},
             {'start': dt('2026-12-01T10:00:00'), 'end': dt('2026-12-01T10:40:00')}]
    assert cc.pick_run(items, dt('2026-12-01T10:00:00'), dt('2026-12-01T10:15:00')) is items[1]
    assert cc.pick_run(items, dt('2026-12-01T12:00:00'), dt('2026-12-01T12:15:00')) is None


def test_decision_bounds_keep_the_earliest_start_and_never_extend_past_what_was_shown():
    run = {'start': dt('2026-12-01T10:00:00'), 'end': dt('2026-12-01T10:40:00')}
    # Статус ещё шёл, когда СВ нажал: решение — на показанные 15 минут, выросший ждёт снова.
    start, end = cc.review_bounds(run, dt('2026-12-01T10:00:00'), dt('2026-12-01T10:15:00'))
    assert (start, end) == (dt('2026-12-01T10:00:00'), dt('2026-12-01T10:15:00'))
    assert cc.decision_for(run['start'], run['end'], [
        {'id': 1, 'start_at': start, 'end_at': end, 'decision': cc.CONFIRMED,
         'decided_at': dt('2026-12-01T10:16:00')}])[0] == cc.PENDING
    # Экран показал забытый статус, обрезанный полуночью окна: решение накрывает и полный.
    forgotten = {'start': dt('2026-11-30T21:00:00'), 'end': dt('2026-12-02T07:00:00')}
    start, end = cc.review_bounds(forgotten, dt('2026-12-01T00:00:00'), dt('2026-12-02T07:00:00'))
    assert cc.decision_for(forgotten['start'], forgotten['end'], [
        {'id': 1, 'start_at': start, 'end_at': end, 'decision': cc.REJECTED,
         'decided_at': dt('2026-12-02T09:00:00')}])[0] == cc.REJECTED
    assert cc.decision_for(dt('2026-12-01T00:00:00'), dt('2026-12-02T07:00:00'), [
        {'id': 1, 'start_at': start, 'end_at': end, 'decision': cc.REJECTED,
         'decided_at': dt('2026-12-02T09:00:00')}])[0] == cc.REJECTED


def test_actions_and_moments_from_the_screen():
    assert cc.ACTION_DECISIONS['confirm'] == cc.CONFIRMED
    assert cc.ACTION_DECISIONS['reject'] == cc.REJECTED
    assert cc.ACTION_DECISIONS['reset'] is None
    assert cc.parse_moment('2026-12-01T10:00:00') == dt('2026-12-01T10:00:00')
    assert cc.parse_moment('2026-12-01T10:00:00+05:00') == dt('2026-12-01T10:00:00')
    assert cc.parse_moment('') is None
    assert cc.parse_moment('вчера') is None


def test_interval_payload_for_the_day_window():
    item = {'start': dt('2026-12-01T10:00:00.700000'), 'end': dt('2026-12-01T10:25:00'),
            'status': cc.CONFIRMED,
            'review': {'decided_by': 55, 'decided_by_name': 'СВ', 'decided_at': dt('2026-12-01T12:00:00.5')}}
    assert cc.interval_payload(item, 1200.4) == {
        'start': '2026-12-01T10:00:00', 'end': '2026-12-01T10:25:00', 'seconds': 1499,
        'shift_seconds': 1200, 'status': cc.CONFIRMED, 'decided_by': 55, 'decided_by_name': 'СВ',
        'decided_at': '2026-12-01T12:00:00'}


class _Cursor:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((' '.join(sql.split()), params))

    def fetchall(self):
        return self.results.pop(0) if self.results else []


def test_long_intervals_with_decisions_reads_closing_pieces_and_reviews():
    cursor = _Cursor([
        [(7, dt('2026-12-01T09:00:00'), dt('2026-12-01T09:08:00')),
         (7, dt('2026-12-01T23:50:00'), dt('2026-12-02T00:00:00')),
         (7, dt('2026-12-02T00:00:00'), dt('2026-12-02T00:20:00'))],
        [(3, 7, dt('2026-12-01T23:50:00'), dt('2026-12-02T00:20:00'), 'confirmed', 55, 'СВ',
          dt('2026-12-02T09:00:00'))],
    ])
    out = cc.long_intervals_with_decisions(cursor, [7, 8], date(2026, 11, 30), date(2026, 12, 3))
    assert list(out) == [7]
    assert len(out[7]) == 1
    assert (out[7][0]['start'], out[7][0]['end'], out[7][0]['status']) == (
        dt('2026-12-01T23:50:00'), dt('2026-12-02T00:20:00'), cc.CONFIRMED)
    segments_sql, segments_params = cursor.calls[0]
    assert 'status_date >= %s' in segments_sql and 'lower(btrim(status_key)) = ANY(%s)' in segments_sql
    assert segments_params[1:] == (date(2026, 11, 30), date(2026, 12, 3), ['holiday', 'закрытие чатов'])
    reviews_sql, reviews_params = cursor.calls[1]
    assert 'FROM chat_closing_reviews' in reviews_sql
    assert reviews_params == ([7], dt('2026-12-04T00:00:00'), dt('2026-11-30T00:00:00'))


def test_no_closing_pieces_means_no_review_query():
    cursor = _Cursor([[]])
    assert cc.long_intervals_with_decisions(cursor, [7], date(2026, 12, 1), date(2026, 12, 2)) == {}
    assert len(cursor.calls) == 1


def test_save_decision_replaces_earlier_decisions_and_reset_only_deletes():
    cursor = _Cursor([])
    cc.save_decision(cursor, operator_id=7, start=dt('2026-12-01T10:00:00'),
                     end=dt('2026-12-01T10:25:00'), decision=cc.CONFIRMED, decided_by=55)
    assert cursor.calls[0][0].startswith('DELETE FROM chat_closing_reviews')
    assert cursor.calls[1][0].startswith('INSERT INTO chat_closing_reviews')
    assert "AT TIME ZONE 'Asia/Almaty'" in cursor.calls[1][0]
    reset = _Cursor([])
    cc.save_decision(reset, operator_id=7, start=dt('2026-12-01T10:00:00'),
                     end=dt('2026-12-01T10:25:00'), decision=None, decided_by=55)
    assert len(reset.calls) == 1 and reset.calls[0][0].startswith('DELETE FROM chat_closing_reviews')


# ── Проводка ──────────────────────────────────────────────────────────────────────────────

def _method_source(path, name):
    tree = ast.parse((ROOT / path).read_text(encoding='utf-8'))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return ast.get_source_segment((ROOT / path).read_text(encoding='utf-8'), node)
    raise AssertionError(f'{name} not found in {path}')


def test_hours_count_only_paid_closing_but_lateness_counts_presence():
    body = _method_source('db/group_late.py', '_recalculate_auto_daily_hours_tx')
    assert 'chat_closing.long_intervals_with_decisions(' in body
    assert 'timedelta(days=chat_closing.LOOKBACK_DAYS)' in body
    assert "status_profile.get('code') == CALCULATION_MODEL_CHAT_MANAGER" in body
    assert 'chat_closing.applies_on(day_value)' in body
    assert 'work_seconds = self._schedule_auto_overlap_minutes(day_shift_intervals, day_work_status_paid)' in body
    # Опоздание, ранний уход и переработка — по присутствию (day_work_status), как раньше.
    assert '(day_work_status or []) + shifted_next_day_work_status' in body
    assert 'self._schedule_auto_total_minutes(day_work_status) - work_inside_shift_day' in body
    assert "if closing_item['status'] != chat_closing.CONFIRMED:" in body


def test_upsert_writes_closing_columns_and_template_matches_the_row():
    body = _method_source('db/group_late.py', '_recalculate_auto_daily_hours_tx')
    insert = body.split('INSERT INTO daily_hours (', 1)[1].split(')', 1)[0]
    columns = [c.strip() for c in insert.split(',') if c.strip()]
    for column in ('chat_closing_minutes', 'chat_closing_seconds', 'chat_closing_status',
                   'chat_closing_intervals'):
        assert column in columns
        assert f'{column} = EXCLUDED.{column}' in body
    template = body.split('template="""(', 1)[1].split(')"""', 1)[0]
    placeholders = template.count('%s')
    constants = template.count('TRUE') + template.count('CURRENT_TIMESTAMP')
    assert placeholders + constants == len(columns)
    row = body.split('upsert_rows.append((', 1)[1].split('\n            ))', 1)[0]
    assert len([line for line in row.splitlines() if line.strip()]) == placeholders


def test_day_flags_carry_closing_minutes_status_and_intervals():
    body = _method_source('db/schedules.py', '_load_auto_schedule_flags_for_operators')
    for key in ("'chatClosingMinutes'", "'chatClosingSeconds'", "'chatClosingStatus'",
                "'chatClosingIntervals'"):
        assert key in body
    assert 'OR chat_closing_status IS NOT NULL' in body
    assert 'chat_closing_status_norm == SCHEDULE_AUTO_FLAG_PENDING' in body


def test_decision_route_uses_flag_permissions():
    source = (ROOT / 'bot_schedule2.py').read_text(encoding='utf-8')
    assert "@app.route('/api/work_schedules/chat_closing/decide', methods=['POST'])" in source
    body = _method_source('bot_schedule2.py', 'decide_work_schedule_chat_closing')
    assert '_resolve_management_requester()' in body
    assert 'allow_employee_accounting=False' in body
    assert 'db.decide_chat_closing_intervals(' in body


def test_decision_method_recalculates_hours_in_the_same_transaction():
    body = _method_source('db/schedules.py', 'decide_chat_closing_intervals')
    assert 'chat_closing.pick_run(' in body and 'chat_closing.review_bounds(' in body
    assert 'self._recalculate_auto_daily_hours_tx(' in body
    assert body.index('chat_closing.save_decision(') < body.index('self._recalculate_auto_daily_hours_tx(')
    assert 'CALCULATION_MODEL_CHAT_MANAGER' in body


def test_schema_has_reviews_table_and_day_columns():
    source = (ROOT / 'db' / 'schema.py').read_text(encoding='utf-8')
    assert 'CREATE TABLE IF NOT EXISTS chat_closing_reviews' in source
    assert 'UNIQUE (operator_id, start_at)' in source
    for column in ('chat_closing_minutes', 'chat_closing_seconds', 'chat_closing_status',
                   'chat_closing_intervals'):
        assert f'ADD COLUMN IF NOT EXISTS {column}' in source


def test_billing_keeps_counting_closing_as_is():
    """Решение владельца 30.11.2026: биллинг чата правило подтверждения не знает."""
    billing = (ROOT / 'syntony_chats' / 'billing.py').read_text(encoding='utf-8')
    assert 'chat_closing' not in billing
    assert 'chat_closing_reviews' not in (ROOT / 'syntony_chats' / 'statuses.py').read_text(encoding='utf-8')


def test_day_window_shows_closing_row_and_decides_by_intervals():
    app = (ROOT / 'src' / 'App.jsx').read_text(encoding='utf-8')
    assert "/api/work_schedules/chat_closing/decide" in app
    assert app.count("key: 'chat_closing'") == 2  # окно дня на компьютере и на телефоне
    assert "decidePlannerChatClosing('confirm', modalChatClosingPendingIntervals)" in app
    assert "decidePlannerChatClosing('reject', modalChatClosingPendingIntervals)" in app
    assert "decidePlannerChatClosing('reset', iv)" in app
    assert re.search(r"hasPending: [^\n]*pendingChatClosing", app)
    # «Ждёт» — минуты ожидающих интервалов, а не всего дня (после решения по одному из двух).
    assert "aggregatedFlagsForCell?.chatClosingPendingMinutes" in app
    assert ".filter(iv => String(iv?.status || 'pending') === 'pending')" in app
    assert 'Ждёт решения: ${Number(modalAggregatedFlags?.chatClosingPendingMinutes || 0)} мин' in app
    # Статус вырос, пока СВ решал: не тост об успехе, а предупреждение.
    assert 'payload?.result?.day_flags?.chatClosingIntervals' in app
    assert 'интервал вырос и снова ждёт решения' in app


def test_constants_stay_in_one_place():
    assert cc.COVER_TOLERANCE_SECONDS == 60
    assert cc.LOOKBACK_DAYS == 7
    assert cc.JOIN_GAP_SECONDS == 2
    assert timedelta(seconds=cc.THRESHOLD_SECONDS) == timedelta(minutes=10)
