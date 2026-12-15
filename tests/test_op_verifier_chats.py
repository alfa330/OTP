# -*- coding: utf-8 -*-
"""«Чаты» «Учёта часов» верификаторов ОП — из Syntony (syntony_chats/verifier_chats.py, 15.12.2026).

Чат — «диалог» «Аналитики» «Чатов Syntony»: чат × сутки Алматы, где сотрудник писал клиенту (расчёт
op_analytics.compute — настоящий). В «Учёт часов» — только сутки, когда человек верификатор. Чтение
базы подменено: события и люди — готовые, без SQL. Люди выдуманы.
"""
from datetime import date, datetime, timedelta, timezone

from syntony_chats import op_analytics, verifier_chats

ALMATY = timezone(timedelta(hours=5))
D1 = date(2026, 12, 10)
D2 = date(2026, 12, 11)

PEOPLE = {
    30: {'name': 'Верификатор Первый', 'working': True, 'direction_id': 71, 'direction_name': 'Верификатор'},
    31: {'name': 'Верификатор Второй', 'working': True, 'direction_id': 71, 'direction_name': 'Верификатор'},
    5: {'name': 'Сотрудник Основы', 'working': True, 'direction_id': 73, 'direction_name': 'Основа ОП'},
}


def _at(day, hour, minute=0):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=ALMATY)


def _event(chat, at, kind, author=None, n=0):
    return op_analytics.Event(chat=('ch1', chat), at=at, kind=kind, author=author, conversation='conv-' + chat,
                              id='%s-%s-%s' % (chat, at.isoformat(), n))


EVENTS = [
    # Первый верификатор: чат X дважды за 10-е — один диалог, чат Y — второй; X 11-го — диалог 11-го.
    _event('X', _at(D1, 9), op_analytics.CLIENT),
    _event('X', _at(D1, 9, 5), op_analytics.HUMAN, 'Верификатор Первый', 1),
    _event('X', _at(D1, 15), op_analytics.HUMAN, 'Верификатор Первый', 2),
    _event('Y', _at(D1, 10), op_analytics.CLIENT),
    _event('Y', _at(D1, 10, 1), op_analytics.HUMAN, 'Верификатор Первый'),
    _event('X', _at(D2, 0, 30), op_analytics.HUMAN, 'Верификатор Первый', 3),
    # Ответ ИИ — ничей.
    _event('Q', _at(D1, 11), op_analytics.CLIENT),
    _event('Q', _at(D1, 11, 1), op_analytics.AI),
    # Сотрудник «Основы» в чате верификаторов — его ответ, не верификатора.
    _event('Z', _at(D1, 12), op_analytics.HUMAN, 'Сотрудник Основы'),
    # Второй верификатор — верификатор только с 11-го: ответ 10-го в его «Учёт часов» не идёт.
    _event('W', _at(D1, 13), op_analytics.HUMAN, 'Верификатор Второй'),
    _event('W', _at(D2, 13), op_analytics.HUMAN, 'Верификатор Второй'),
    # Автор, которого никто не знает, — ничей.
    _event('U', _at(D2, 14), op_analytics.HUMAN, 'Неизвестный Автор'),
]


def _matcher(names):
    by_name = {name: user_id for user_id, name in names.items()}
    return lambda author: by_name.get(author)


def _roster(_cursor, day_from, day_to):
    by_day = {D1: {30}, D2: {30, 31}}
    return ({30: 'Верификатор Первый', 31: 'Верификатор Второй'},
            {day: ids for day, ids in by_day.items() if day_from <= day <= day_to})


def _collect(monkeypatch, day_from=D1, day_to=D2, events=EVENTS):
    seen = {}

    def load_events(cursor, *, start, end, channels, is_test_sql=None):
        seen['window'] = (start, end, channels, is_test_sql)
        return [event for event in events if start <= event.at < end]

    def load_people(cursor, department_id):
        seen['department'] = department_id
        return PEOPLE

    monkeypatch.setattr(op_analytics, 'load_events', load_events)
    monkeypatch.setattr(op_analytics, 'load_people', load_people)
    rows, scope = verifier_chats.collect(
        object(), day_from=day_from, day_to=day_to, channels=frozenset({'ch1'}), department_id=367,
        matcher=_matcher, roster_by_day=_roster, is_test_sql='is-test')
    return rows, scope, seen


def test_dialogs_of_verifiers_by_day(monkeypatch):
    rows, scope, seen = _collect(monkeypatch)
    assert rows == [(30, D1, 2), (30, D2, 1), (31, D2, 1)]
    assert scope == [(30, D1), (30, D2), (31, D2)]
    # Окно — сутки Алматы целиком, номера и тестовые номера переданы как есть, люди — всего ОП.
    assert seen['window'] == (_at(D1, 0), _at(D2 + timedelta(days=1), 0), frozenset({'ch1'}), 'is-test')
    assert seen['department'] == 367


def test_no_verifiers_in_the_period_reads_nothing(monkeypatch):
    def roster(_cursor, _day_from, _day_to):
        return {}, {}

    monkeypatch.setattr(op_analytics, 'load_events', lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    assert verifier_chats.collect(object(), day_from=D1, day_to=D2, channels=frozenset({'ch1'}),
                                  department_id=367, matcher=_matcher, roster_by_day=roster) == ([], [])


def test_dialogs_by_day_skips_unmatched_authors():
    people = op_analytics.compute(EVENTS, op_analytics.make_resolver(PEOPLE, _matcher))
    counts = verifier_chats.dialogs_by_day(people)
    assert counts == {(30, D1): 2, (30, D2): 1, (31, D1): 1, (31, D2): 1, (5, D1): 1}


def test_window_follows_the_data_and_the_switch_day():
    # Сообщения в базе с 16.11 00:00 Алматы → первые полные сутки 16.11; переход ОП — 17.11.
    earliest = datetime(2026, 11, 15, 19, 0, tzinfo=timezone.utc)
    today = date(2026, 12, 15)
    assert verifier_chats.window(today, earliest=earliest, not_before=date(2026, 11, 17), full=True) == (
        date(2026, 11, 17), today)
    assert verifier_chats.window(today, earliest=earliest, not_before=date(2026, 11, 17), full=False) == (
        date(2026, 12, 14), today)
    assert verifier_chats.window(today, earliest=None, not_before=date(2026, 11, 17), full=True) is None
