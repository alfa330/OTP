# -*- coding: utf-8 -*-
"""Часы верификаторов ОП по статусам Syntony (syntony_chats/verifier_hours.py, 09.12.2026).

Владелец 09.12.2026: «сделать чтобы у верификаторов подтягивались часы из синтони по их статусам в
учете часов и графике работы»; с 08.12, в часы — только «Онлайн». Владелец 17.12.2026: «сделай так,
чтобы часы считались только по смене статуса в синтони, архивные чаты не нужны» — сутки без статусов
Syntony пустые, кнопка смены в часы не идёт (с 08.12, прошлые пересчитать). Правила — без базы;
запись, пересборка и пересчёт часов на настоящем Postgres —
tests/test_syntony_verifier_hours_postgres.py. Люди и времена выдуманы.
"""

import ast
import contextlib
import re
import sys
import textwrap
from datetime import date, datetime, time as dt_time, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from syntony_chats import statuses, szov, verifier_hours  # noqa: E402

import source_cache  # noqa: E402

UTC = timezone.utc
ALMATY = szov.LOCAL_TZ
DAY = date(2026, 12, 8)


def local(day, hour, minute=0, second=0):
    return datetime.combine(day, dt_time(hour, minute, second), tzinfo=ALMATY)


def wall(day, hour, minute=0, second=0):
    return datetime.combine(day, dt_time(hour, minute, second))


def midnight(day):
    return datetime.combine(day + timedelta(days=1), dt_time(0))


def interval(number, key, started, ended=None, *, partner=('501',), name='Асель Сейткали', label=None,
             park='Центр регистрации'):
    return statuses.Interval(id='st-%04d' % number, operator_id='syn-%s' % partner[0] if partner else 'syn',
                             operator_name=name, partner_ids=tuple(partner), park_name=park, key=key,
                             label=label or statuses.STATUS_LABELS.get(key, key),
                             started_at=started, ended_at=ended)


NAMES = {501: 'Сейткали Асель Маратқызы', 502: 'Омаров Данияр Ерланұлы'}


def name_matcher(names):
    """Как _op_chat_syntony_matcher: ФИО Syntony → id, только среди верификаторов."""
    table = {'Омаров Данияр': 502}

    def resolve(author):
        found = table.get(author)
        return found if found in names else None
    return resolve


class FakeCursor:
    def __init__(self, marks):
        self.marks = marks
        self.result = []

    def execute(self, sql, params=None):
        if 'syntony_chat_sync_marks' in sql:
            self.result = [(name, mark, updated) for name, (mark, updated) in self.marks.items()]
        else:
            raise AssertionError('неожиданный запрос: %s' % sql[:80])

    def fetchall(self):
        return list(self.result)


# ── Ключи и разметка суток ─────────────────────────────────────────────────────

def test_owner_rule_only_online_is_work():
    """Решение владельца 09.12.2026: в часы — только «Онлайн»; перерыв, тренинг и тех. причина —
    словами кнопки смены; «Занят» и «Офлайн работа» видны, в часы не идут."""
    from db import core
    keys = {key: verifier_hours.status_key(interval(1, key, local(DAY, 9)))
            for key in ('available', 'break', 'training', 'technical', 'busy', 'offline_work')}
    assert keys == {'available': 'онлайн', 'break': 'перерыв', 'training': 'тренинг',
                    'technical': 'тех причина', 'busy': 'занят в syntony',
                    'offline_work': 'офлайн работа'}
    work = core.SCHEDULE_AUTO_WORK_STATUS_KEYS
    assert 'онлайн' in work
    for key in ('занят в syntony', 'офлайн работа', verifier_hours.GAP_KEY, 'тех причина',
                'перерыв', 'тренинг'):
        assert key not in work, key
    assert 'занят в syntony' not in core.SCHEDULE_AUTO_TALK_STATUS_KEYS
    assert 'перерыв' in core.SCHEDULE_AUTO_BREAK_STATUS_KEYS
    assert core.SCHEDULE_AUTO_TRAINING_STATUS_KEY == 'тренинг'
    assert core.SCHEDULE_STATUS_KEY_LABELS['занят в syntony'] == 'Занят'
    assert core.SCHEDULE_STATUS_KEY_LABELS[verifier_hours.GAP_KEY] == 'Не в сети'
    # Незнакомый ключ — подписью Syntony: виден, в часы не идёт.
    odd = interval(2, 'lunch', local(DAY, 9), label='Обед')
    assert verifier_hours.status_key(odd) == 'обед'


def test_operator_profile_counts_online_but_not_busy():
    """Профиль модели верификатора — операторский (db/salary.py): «онлайн» в работе и в «опоздании»,
    свой «занят» Syntony — нигде; тренинг и тех. причина оправдывают опоздание."""
    from test_wazzup_workspace import _hours_profile
    rules = _hours_profile()
    profile = rules._status_profile_for_calculation_model('op_verificator')
    assert 'онлайн' in profile['work'] and 'онлайн' in profile['late_start']
    for bucket in ('work', 'talk', 'break', 'training', 'late_start'):
        assert 'занят в syntony' not in profile[bucket], bucket
        assert verifier_hours.GAP_KEY not in profile[bucket], bucket
    assert rules._schedule_auto_is_tech_reason_status_key('тех причина')
    assert rules._schedule_auto_is_late_excused_status_key('тренинг')


def test_day_pieces_cover_the_whole_day_with_not_in_network_gaps():
    items = [interval(1, 'available', local(DAY, 9, 10), local(DAY, 12)),
             interval(2, 'break', local(DAY, 12), local(DAY, 12, 30)),
             interval(3, 'available', local(DAY, 12, 30), local(DAY, 17)),
             interval(4, 'busy', local(DAY, 17), local(DAY, 17, 30)),
             interval(5, 'available', local(DAY, 18), local(DAY, 18, 20))]
    assert verifier_hours.day_pieces(items, DAY) == [
        (wall(DAY, 0), wall(DAY, 9, 10), 'не в сети'),
        (wall(DAY, 9, 10), wall(DAY, 12), 'онлайн'),
        (wall(DAY, 12), wall(DAY, 12, 30), 'перерыв'),
        (wall(DAY, 12, 30), wall(DAY, 17), 'онлайн'),
        (wall(DAY, 17), wall(DAY, 17, 30), 'занят в syntony'),
        (wall(DAY, 17, 30), wall(DAY, 18), 'не в сети'),
        (wall(DAY, 18), wall(DAY, 18, 20), 'онлайн'),
        (wall(DAY, 18, 20), midnight(DAY), 'не в сети'),
    ]


def test_day_pieces_night_shift_and_open_interval_reach_midnight():
    # Ночь: «Онлайн» с вечера накануне до утра и снова вечером — открытый интервал тянется до
    # полуночи, сутки начинаются статусом, а не промежутком.
    items = [interval(1, 'available', local(DAY - timedelta(days=1), 22, 55), local(DAY, 9, 14)),
             interval(2, 'available', local(DAY, 20, 51), None)]
    assert verifier_hours.day_pieces(items, DAY) == [
        (wall(DAY, 0), wall(DAY, 9, 14), 'онлайн'),
        (wall(DAY, 9, 14), wall(DAY, 20, 51), 'не в сети'),
        (wall(DAY, 20, 51), midnight(DAY), 'онлайн'),
    ]


def test_day_pieces_two_parks_take_the_working_status_and_skip_subsecond_gaps():
    items = [interval(1, 'break', local(DAY, 10), local(DAY, 11), park='Парк 1'),
             interval(2, 'available', local(DAY, 10, 30), local(DAY, 12), park='Парк 2'),
             interval(3, 'available', datetime(2026, 12, 8, 12, 0, 0, 400000, tzinfo=ALMATY),
                      local(DAY, 13), park='Парк 2')]
    pieces = verifier_hours.day_pieces(items, DAY)
    assert pieces[1:3] == [(wall(DAY, 10), wall(DAY, 10, 30), 'перерыв'),
                           (wall(DAY, 10, 30), wall(DAY, 12), 'онлайн')]
    # Разрыв меньше секунды отрезком не пишется (duration_sec > 0) — дыра остаётся без отрезка.
    assert pieces[3] == (datetime(2026, 12, 8, 12, 0, 0, 400000), wall(DAY, 13), 'онлайн')
    assert all(right - left >= timedelta(seconds=1) for left, right, _key in pieces)


def test_no_status_in_the_day_means_the_day_is_not_syntonys():
    yesterday = DAY - timedelta(days=1)
    assert verifier_hours.day_pieces([interval(1, 'available', local(yesterday, 9), local(yesterday, 18))],
                                     DAY) == []


def test_targets_match_by_our_id_then_by_name_among_verifiers_only():
    intervals = [interval(1, 'available', local(DAY, 9), local(DAY, 10)),                        # 501 по id
                 interval(2, 'available', local(DAY, 21), None, partner=(), name='Омаров Данияр'),  # 502 по ФИО
                 interval(3, 'available', local(DAY, 9), local(DAY, 18), partner=('777',),
                          name='Петров Пётр')]                                                  # чатник
    targets = verifier_hours.day_targets(intervals, NAMES, name_matcher, DAY)
    assert set(targets) == {501, 502}
    assert targets[502][0] == (wall(DAY, 0), wall(DAY, 21), 'не в сети')
    # Без состава суток — никого.
    assert verifier_hours.day_targets(intervals, {}, name_matcher, DAY) == {}


def test_import_rows_events_only_for_statuses_and_anchor_after_last_status():
    pieces = [(wall(DAY, 0), wall(DAY, 9), 'не в сети'), (wall(DAY, 9), wall(DAY, 17), 'онлайн'),
              (wall(DAY, 17), midnight(DAY), 'не в сети')]
    night = [(wall(DAY, 0), wall(DAY, 9), 'онлайн'), (wall(DAY, 9), wall(DAY, 21), 'не в сети'),
             (wall(DAY, 21), midnight(DAY), 'онлайн')]
    events, segments = verifier_hours.import_rows(DAY, {501: pieces, 502: night})
    assert [(s['operator_id'], s['start_at'], s['end_at'], s['status_key']) for s in segments] == [
        (501, wall(DAY, 0), wall(DAY, 9), 'не в сети'), (501, wall(DAY, 9), wall(DAY, 17), 'онлайн'),
        (501, wall(DAY, 17), midnight(DAY), 'не в сети'),
        (502, wall(DAY, 0), wall(DAY, 9), 'онлайн'), (502, wall(DAY, 9), wall(DAY, 21), 'не в сети'),
        (502, wall(DAY, 21), midnight(DAY), 'онлайн')]
    assert all(s['duration_sec'] == int((s['end_at'] - s['start_at']).total_seconds()) for s in segments)
    # События — начала статусов; опора «не в сети» (не готовое событие) — там, где кончился
    # последний статус, если до полуночи; у ночной смены статус тянется за полночь — опоры нет.
    assert [(e['operator_id'], e['event_at'], e['status_key'], e.get('is_authoritative'))
            for e in events] == [
        (501, wall(DAY, 9), 'онлайн', None), (501, wall(DAY, 17), 'не в сети', False),
        (502, wall(DAY, 0), 'онлайн', None), (502, wall(DAY, 21), 'онлайн', None)]


def test_open_day_pieces_stop_at_the_mark_and_open_status_reaches_it():
    """Незакрытые сутки (владелец 17.12.2026: «чтобы прогресс подтягивался не в конце смены»): куски —
    до отметки сторожа, открытый статус тянется до неё, промежутки — тоже только до неё."""
    items = [interval(1, 'available', local(DAY, 9), local(DAY, 12)),
             interval(2, 'break', local(DAY, 12), local(DAY, 12, 30)),
             interval(3, 'available', local(DAY, 12, 40), None)]
    assert verifier_hours.day_pieces(items, DAY, until=local(DAY, 15, 57)) == [
        (wall(DAY, 0), wall(DAY, 9), 'не в сети'),
        (wall(DAY, 9), wall(DAY, 12), 'онлайн'),
        (wall(DAY, 12), wall(DAY, 12, 30), 'перерыв'),
        (wall(DAY, 12, 30), wall(DAY, 12, 40), 'не в сети'),
        (wall(DAY, 12, 40), wall(DAY, 15, 57), 'онлайн'),
    ]
    # Статус кончился до отметки — после него «не в сети» до отметки, не до полуночи.
    assert verifier_hours.day_pieces(items[:1], DAY, until=local(DAY, 15))[-1] == \
        (wall(DAY, 12), wall(DAY, 15), 'не в сети')
    # Статусов до отметки ещё нет — сутки не по Syntony.
    assert verifier_hours.day_pieces(items, DAY, until=local(DAY, 8)) == []


def test_open_day_status_open_at_the_mark_gets_no_anchor():
    """Человек ещё в статусе — опоры «не в сети» нет: пересборка тянет статус дальше, как нажатие
    кнопки раньше. Статус кончился до отметки — опора на его конце."""
    until = local(DAY, 15, 57)
    online = [(wall(DAY, 0), wall(DAY, 9), 'не в сети'), (wall(DAY, 9), wall(DAY, 15, 57), 'онлайн')]
    left = [(wall(DAY, 0), wall(DAY, 9), 'не в сети'), (wall(DAY, 9), wall(DAY, 14), 'онлайн'),
            (wall(DAY, 14), wall(DAY, 15, 57), 'не в сети')]
    events, segments = verifier_hours.import_rows(DAY, {501: online, 502: left}, until)
    assert [(e['operator_id'], e['event_at'], e['status_key']) for e in events] == [
        (501, wall(DAY, 9), 'онлайн'),
        (502, wall(DAY, 9), 'онлайн'), (502, wall(DAY, 14), 'не в сети')]
    assert segments[-1]['end_at'] == wall(DAY, 15, 57)


def test_open_day_only_replaces_and_compares_written_pieces():
    target = {501: [(wall(DAY, 0), wall(DAY, 9), 'не в сети'), (wall(DAY, 9), wall(DAY, 15), 'онлайн')]}
    until = local(DAY, 15)
    # Кнопка сегодня у 502 и прежние отрезки Syntony у 503 — незакрытые сутки не обнуляют.
    actual = {502: [(wall(DAY, 9), wall(DAY, 15), 'готов')], 503: [(wall(DAY, 9), wall(DAY, 12), 'онлайн')]}
    assert verifier_hours.day_changes(target, actual, DAY, until) == ([501], [])
    assert verifier_hours.day_changes(target, {501: target[501]}, DAY, until) == ([], [])


def test_live_days_are_today_and_yesterday_until_closed_up_to_the_collector_mark():
    state = {'since': (datetime(2026, 12, 8, 10, 57, tzinfo=UTC), None),         # 08.12 15:57 Алматы
             'from': datetime(2026, 11, 19, 5, 35, tzinfo=UTC)}
    now = datetime(2026, 12, 8, 11, 0, tzinfo=UTC)                               # 08.12 16:00
    assert verifier_hours.live_days(state, first_day=DAY, now=now) == [(DAY, local(DAY, 15, 57))]
    # Отметка свежее «сейчас» — граница «сейчас».
    fresh = dict(state, since=(datetime(2026, 12, 8, 11, 5, tzinfo=UTC), None))
    assert verifier_hours.live_days(fresh, first_day=DAY, now=now) == [(DAY, local(DAY, 16))]
    # 09.12 00:10: вчерашние сутки ещё не закрыты (отсрочка 30 мин) — обе, вчера целиком до полуночи.
    late = {'since': (datetime(2026, 12, 8, 19, 12, tzinfo=UTC), None), 'from': state['from']}
    night = datetime(2026, 12, 8, 19, 10, tzinfo=UTC)
    nxt = DAY + timedelta(days=1)
    assert verifier_hours.live_days(late, first_day=DAY, now=night) == [
        (DAY, local(nxt, 0)), (nxt, local(nxt, 0, 10))]
    # После отсрочки вчерашние — закрытые (closed_days), незакрытые — только сегодня.
    after = datetime(2026, 12, 8, 19, 40, tzinfo=UTC)
    late_after = dict(late, since=(datetime(2026, 12, 8, 19, 38, tzinfo=UTC), None))
    assert verifier_hours.live_days(late_after, first_day=DAY, now=after) == [(nxt, local(nxt, 0, 38))]
    # До дня перехода и без первого забора — ничего.
    assert verifier_hours.live_days(state, first_day=nxt, now=now) == []
    assert verifier_hours.live_days(dict(state, since=None), first_day=DAY, now=now) == []


def test_refresh_moves_today_up_to_the_mark_and_is_quiet_while_it_stands(monkeypatch):
    marks = {statuses.MARK_STATUSES: (datetime(2026, 12, 8, 10, 57, tzinfo=UTC), None),      # 15:57
             statuses.MARK_STATUSES_FROM: (datetime(2026, 11, 19, 5, 35, tzinfo=UTC), None)}
    windows = {DAY: [interval(1, 'available', local(DAY, 9), None)]}                          # 501 в сети
    monkeypatch.setattr(statuses, 'load_window',
                        lambda cursor, start, end: windows.get(start.astimezone(ALMATY).date(), []))
    written = {502: []}
    monkeypatch.setattr(verifier_hours, '_day_written',
                        lambda cursor, day, roster: {k: v for k, v in written.items() if k in roster and v})
    db = RecordingDb(marks, None, actual={})

    def roster_by_day(cursor, day_from, day_to):
        return NAMES, {DAY: {501, 502}}

    now = datetime(2026, 12, 8, 11, 0, tzinfo=UTC)
    result = verifier_hours.refresh(db, roster_by_day=roster_by_day, name_matcher=name_matcher, first_day=DAY,
                                    now=now)
    assert result == [{'day': DAY.isoformat(), 'replaced': 1, 'cleared': 0, 'live': True}]
    (saved,) = db.saved
    pieces = [(item['start_at'], item['end_at'], item['status_key']) for item in saved['segments']]
    assert pieces == [(wall(DAY, 0), wall(DAY, 9), 'не в сети'), (wall(DAY, 9), wall(DAY, 15, 57), 'онлайн')]
    assert [(e['event_at'], e['status_key']) for e in saved['events']] == [(wall(DAY, 9), 'онлайн')]
    assert saved['clear_operator_days'] == []
    assert saved['summary']['meta']['until'] == local(DAY, 15, 57).astimezone(UTC).isoformat()
    # Отметка стоит — тишина.
    written[501] = pieces
    assert verifier_hours.refresh(db, roster_by_day=roster_by_day, name_matcher=name_matcher, first_day=DAY,
                                  now=now) == []


def test_gap_pieces_are_the_whole_day_not_in_network():
    assert verifier_hours.gap_pieces(DAY) == [(wall(DAY, 0), midnight(DAY), 'не в сети')]


def test_day_changes_replace_by_syntony_and_clear_every_other_source():
    """Владелец 17.12.2026: «часы считались только по смене статуса в синтони, архивные чаты не нужны»."""
    target = {501: [(wall(DAY, 0), midnight(DAY), 'онлайн')],
              502: [(wall(DAY, 0), wall(DAY, 9), 'не в сети'), (wall(DAY, 9), midnight(DAY), 'онлайн')]}
    actual = {501: [(wall(DAY, 0), midnight(DAY), 'онлайн')],          # уже как в Syntony
              502: [(wall(DAY, 9), wall(DAY, 18), 'готов')],            # кнопка смены, а статусы есть
              503: [(wall(DAY, 0), midnight(DAY), 'онлайн')],          # Syntony писала, теперь пусто
              504: [(wall(DAY, 9), wall(DAY, 18), 'готов')],            # только кнопка смены
              505: [(wall(DAY, 21), midnight(DAY), 'занят')],           # выгрузка Oktell
              506: verifier_hours.gap_pieces(DAY),                      # уже обнулены
              507: []}
    replace, clear = verifier_hours.day_changes(target, actual, DAY)
    assert replace == [502]
    assert clear == [503, 504, 505]
    # Всё на месте — тишина: обнулённые и пустые сутки повторно не пишутся.
    settled = {501: target[501], 502: target[502], 503: verifier_hours.gap_pieces(DAY)}
    assert verifier_hours.day_changes(target, settled, DAY) == ([], [])
    # Никого со статусами — обнуляются все, у кого что-то лежит.
    assert verifier_hours.day_changes({}, {504: actual[504]}, DAY) == ([], [504])


def test_first_day_is_yesterday_of_the_request_and_env_overrides():
    assert verifier_hours.first_day({}) == date(2026, 12, 8)
    assert verifier_hours.first_day({'OP_VERIFIER_HOURS_SYNTONY_FROM': '2026-12-10'}) == date(2026, 12, 10)
    assert verifier_hours.first_day({'OP_VERIFIER_HOURS_SYNTONY_FROM': '10.12.2026'}) == date(2026, 12, 8)


def test_closed_days_start_at_first_day_and_need_full_coverage_and_grace():
    state = {'since': (datetime(2026, 12, 9, 19, 5, tzinfo=UTC), None),          # 10.12 00:05 Алматы
             'from': datetime(2026, 11, 19, 5, 35, tzinfo=UTC)}
    now = datetime(2026, 12, 9, 19, 40, tzinfo=UTC)                              # 10.12 00:40
    assert verifier_hours.closed_days(state, first_day=DAY, now=now) == [DAY, DAY + timedelta(days=1)]
    # Сутки 09.12 закрыты только через полчаса после полуночи.
    early = datetime(2026, 12, 9, 19, 20, tzinfo=UTC)
    assert verifier_hours.closed_days(state, first_day=DAY, now=early) == [DAY]
    # Сторож не дочитал статусы до конца суток — их не переносим.
    lagging = dict(state, since=(datetime(2026, 12, 9, 18, 0, tzinfo=UTC), None))
    assert verifier_hours.closed_days(lagging, first_day=DAY, now=now) == [DAY]
    # До дня перехода — ничего.
    assert verifier_hours.closed_days(state, first_day=date(2026, 12, 10), now=now) == []


class FakeDb:
    """Сторож статусов и состав верификаторов без базы: owned_days и refresh читают только их."""

    def __init__(self, state_marks, intervals):
        self.cursor = FakeCursor(state_marks)
        self.intervals = intervals
        self.saved = []

    @contextlib.contextmanager
    def _get_cursor(self):
        yield self.cursor


def test_owned_days_are_all_verifiers_since_first_day_with_or_without_statuses(monkeypatch):
    """С дня перехода выгрузка Oktell не пишет верификатора ни в какие сутки (владелец 17.12.2026):
    ни статусы Syntony, ни их покрытие сторожем для этого не нужны."""
    monkeypatch.setattr(statuses, 'load_window', lambda *args: (_ for _ in ()).throw(AssertionError('без статусов')))
    calls = []

    def roster_by_day(cursor, day_from, day_to):
        calls.append((day_from, day_to))
        return NAMES, {DAY: {501, 502}, DAY - timedelta(days=1): {501, 502}, DAY + timedelta(days=1): {501}}

    db = FakeDb({}, None)
    owned = verifier_hours.owned_days(db, [DAY - timedelta(days=1), DAY, DAY + timedelta(days=1),
                                           DAY + timedelta(days=2)],
                                      roster_by_day=roster_by_day, name_matcher=name_matcher, first_day=DAY)
    # 07.12 — до дня перехода; 10.12 — в составе никого.
    assert owned == {DAY: {501, 502}, DAY + timedelta(days=1): {501}}
    assert calls == [(DAY, DAY + timedelta(days=2))]
    assert verifier_hours.owned_days(db, [DAY - timedelta(days=1)], roster_by_day=roster_by_day,
                                     name_matcher=name_matcher, first_day=DAY) == {}


def test_live_events_stop_counting_from_first_day_only_when_syntony_statuses_flow():
    on = {'SYNTONY_CHATS_WEBHOOK_SECRET': 'secret'}
    assert verifier_hours.syntony_only_from(on) == date(2026, 12, 8)
    assert verifier_hours.syntony_only_from(dict(on, OP_VERIFIER_HOURS_SYNTONY_FROM='2026-12-10')) == \
        date(2026, 12, 10)
    # Статусы Syntony в базу не идут — прогон переноса не работает, часы по-прежнему из событий.
    assert verifier_hours.syntony_only_from({}) is None


class RecordingDb(FakeDb):
    """FakeDb + отрезки в базе и запись импорта — как их видит _status_day."""

    def __init__(self, state_marks, intervals, actual):
        super().__init__(state_marks, intervals)
        self.actual = actual

    def save_operator_status_import(self, **kwargs):
        self.saved.append(kwargs)


def test_refresh_writes_syntony_days_and_clears_days_of_other_sources(monkeypatch):
    marks = {statuses.MARK_STATUSES: (datetime(2026, 12, 8, 19, 5, tzinfo=UTC), None),      # 09.12 00:05
             statuses.MARK_STATUSES_FROM: (datetime(2026, 11, 19, 5, 35, tzinfo=UTC), None)}
    windows = {DAY: [interval(1, 'available', local(DAY, 9), local(DAY, 18))]}               # 501
    monkeypatch.setattr(statuses, 'load_window',
                        lambda cursor, start, end: windows.get(start.astimezone(ALMATY).date(), []))
    db = RecordingDb(marks, None, actual={
        502: [(wall(DAY, 9), wall(DAY, 18), 'готов')],        # кнопка смены «Архивных чатов»
        503: verifier_hours.gap_pieces(DAY)})                 # уже обнулены прошлым прогоном
    monkeypatch.setattr(verifier_hours.employees, '_day_actual',
                        lambda cursor, day, roster: ({k: v for k, v in db.actual.items() if k in roster}, set()))

    def roster_by_day(cursor, day_from, day_to):
        return {**NAMES, 503: 'Третьяков Тест'}, {DAY: {501, 502, 503}}

    result = verifier_hours.refresh(db, roster_by_day=roster_by_day, name_matcher=name_matcher, first_day=DAY,
                                    now=datetime(2026, 12, 8, 19, 40, tzinfo=UTC))
    assert result == [{'day': DAY.isoformat(), 'replaced': 1, 'cleared': 1}]
    (saved,) = db.saved
    by_person = {}
    for item in saved['segments']:
        by_person.setdefault(item['operator_id'], []).append((item['start_at'], item['end_at'], item['status_key']))
    assert by_person == {501: [(wall(DAY, 0), wall(DAY, 9), 'не в сети'), (wall(DAY, 9), wall(DAY, 18), 'онлайн'),
                               (wall(DAY, 18), midnight(DAY), 'не в сети')],
                         502: verifier_hours.gap_pieces(DAY)}
    # События — только у того, у кого статусы; у обнулённого прежние события выгрузки снимаются
    # списком суток, а события кнопки остаются (keep_live_events).
    assert {item['operator_id'] for item in saved['events']} == {501}
    assert saved['clear_operator_days'] == [(502, DAY)]
    assert saved['keep_live_events'] is True
    assert saved['summary']['meta']['segments_authoritative'] is True


def test_refresh_does_nothing_until_statuses_are_fetched():
    db = FakeDb({}, None)
    assert verifier_hours.refresh(db, roster_by_day=None, name_matcher=name_matcher, first_day=DAY,
                                  now=datetime(2026, 12, 9, 20, 0, tzinfo=UTC)) == []


# ── Проводка в монолите, «на смене» и подписи сайта ───────────────────────────

SOURCE = source_cache.monolith_flat_path().read_text(encoding='utf-8-sig')
TREE = source_cache.parse(SOURCE)
APP = (ROOT / 'src' / 'App.jsx').read_text(encoding='utf-8')


def _function(name):
    for node in TREE.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
            return ast.get_source_segment(SOURCE, node)
    raise AssertionError('нет функции %s' % name)


def test_job_runs_every_ten_minutes_with_verifier_roster_and_name_matcher():
    args = _function('_syntony_verifier_hours_args')
    assert 'load_chat_verifier_days' in args and "'name_matcher': _op_chat_syntony_matcher" in args
    assert 'syntony_verifier_hours.first_day()' in args
    job = _function('syntony_verifier_hours_job')
    assert 'syntony_verifier_hours.refresh(' in job and 'syntony_chats_szov.data_enabled()' in job
    assert "item.get('cleared', 0)" in job and "'restored'" not in job
    # Сегодняшний перенос идёт каждым прогоном — в лог не пишется.
    assert "if not item.get('live')" in job
    assert 'syntony_verifier_hours_job' in _function('run_syntony_verifier_hours_async')
    assert re.search(r"run_syntony_verifier_hours_async,\s*CronTrigger\(minute='5-59/10'", SOURCE)
    assert "id='syntony_verifier_hours'" in SOURCE


def test_oktell_nightly_skips_verifier_days_written_by_syntony():
    sync = _function('sync_oktell_operator_statuses')
    assert 'syntony_owned = _syntony_verifier_owned_days(target_days)' in sync
    assert 'operator_day_filter=_oktell_operator_day' in sync
    assert 'operator_day_filter=is_operator_model_day' not in sync
    gate = sync[sync.index('def _oktell_operator_day('):sync.index('rows, pages =')]
    assert 'is_operator_model_day(operator_id, day_iso)' in gate
    assert 'not in syntony_owned.get(day_iso, ())' in gate
    owned = _function('_syntony_verifier_owned_days')
    assert 'syntony_verifier_hours.owned_days(db, days' in owned
    assert 'day.isoformat()' in owned and 'return {}' in owned


def test_oktell_gate_function_behaviour():
    """Вырезанный предикат выгрузки: день не операторской модели — нет; сутки Syntony — нет."""
    sync = _function('sync_oktell_operator_statuses')
    begin = sync.rindex('\n', 0, sync.index('def _oktell_operator_day(')) + 1
    block = textwrap.dedent(sync[begin:sync.index('rows, pages =')])
    namespace = {'is_operator_model_day': lambda operator_id, day_iso: operator_id != 9,
                 'syntony_owned': {'2026-12-08': {501}}}
    exec(compile(block, 'gate', 'exec'), namespace)
    gate = namespace['_oktell_operator_day']
    assert gate(501, '2026-12-07') is True
    assert gate(501, '2026-12-08') is False
    assert gate(502, '2026-12-08') is True
    assert gate(9, '2026-12-07') is False


def _database_class_literal(name):
    """Литерал атрибута класса Database — из исходника: импорт database.py подключается к базе, а в
    CI её нет (так этот тест падал 09.12.2026 на GitHub, локально база была)."""
    source = (ROOT / 'database.py').read_text(encoding='utf-8-sig')
    cls = next(node for node in source_cache.parse(source).body
               if isinstance(node, ast.ClassDef) and node.name == 'Database')
    for node in cls.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError('Database.%s не найден' % name)


def test_not_in_network_is_off_shift_on_server_and_site():
    assert 'не в сети' in _database_class_literal('_HOURLY_NOT_ON_SHIFT_STATUS_KEYS')
    block = re.search(r"PLANNER_IMPORTED_NOT_ON_SHIFT_STATUS_KEYS = new Set\(\[(.*?)\]\);", APP, re.S).group(1)
    assert "'не в сети'" in block


def test_site_labels_and_colors_for_verifier_syntony_keys():
    labels = APP[APP.index('const plannerStatusKeyLabelMap = {'):APP.index('const plannerStatusLabelFromKey')]
    assert "'занят в syntony': 'Занят'" in labels and "'онлайн': 'Онлайн'" in labels
    assert "'не в сети': 'Не в сети'" in labels
    # «Не в сети» — тем же серым, что «Выключен».
    colors = APP[APP.index("case 'выключен':"):]
    colors = colors[:colors.index('return byKey(')]
    assert "case 'не в сети':" in colors
    work = APP[APP.index('const PLANNER_IMPORTED_WORK_STATUS_KEYS'):APP.index('const PLANNER_IMPORTED_BREAK_STATUS_KEYS')]
    assert "'онлайн'" in work and 'занят в syntony' not in work
    legend = APP[APP.index('const PLANNER_STATUS_LEGEND_ORDER = ['):APP.index('const plannerStatusLegendRank')]
    assert legend.index("'готов'") < legend.index("'онлайн'") < legend.index("'перерыв'")
    assert legend.index("'выключен'") < legend.index("'не в сети'")
