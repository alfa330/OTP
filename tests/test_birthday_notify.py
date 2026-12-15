# -*- coding: utf-8 -*-
"""Отбивка о днях рождения (IC-2) без базы и сети: даты, видимость по границе «Учета сотрудников», письма, ответ
Telegram, заход расписания на подменах и проводка в bot_schedule2 и списке «Сотрудники» («Учет сотрудников»).

SQL на настоящем Postgres — tests/test_birthday_notify_postgres.py. Люди выдуманы."""

import ast
import builtins
import contextlib
import copy
import os
from datetime import date
from types import SimpleNamespace

import pytest

from birthday_notify import queries, rules, service

from tests.source_cache import function_node, read, tree

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOT_PATH = os.path.join(ROOT, 'bot_schedule2.py')


def _row(user_id, employee_id, name, group='Группа Регионы', city='Алматы', group_id=37, department=909,
         groups_total=1, chat_id=None, role='admin'):
    return {'user_id': user_id, 'role': role, 'chat_id': chat_id or user_id * 1000, 'groups_total': groups_total,
            'group_id': group_id, 'group_name': group, 'group_department_id': department,
            'employee_id': employee_id, 'employee_name': name, 'city': city}


# ── Даты ────────────────────────────────────────────────────────────────────────────────────────────────────


def test_today_is_the_birthday_month_and_day():
    assert rules.birthday_dates(date(2026, 12, 14)) == ['12-14']
    assert rules.birthday_dates(date(2027, 1, 5)) == ['01-05']


def test_february_29_is_celebrated_on_the_28th_only_in_a_common_year():
    assert rules.birthday_dates(date(2027, 2, 28)) == ['02-28', '02-29']
    assert rules.birthday_dates(date(2028, 2, 28)) == ['02-28']
    assert rules.birthday_dates(date(2028, 2, 29)) == ['02-29']
    assert rules.birthday_dates(date(2027, 3, 1)) == ['03-01']


# ── Видимость: кто видит всех — любые группы, остальные — свой отдел ───────────────────────────────────────────


def test_global_admin_sees_every_group_others_only_their_department():
    rows = [
        _row(1, 10, 'Аманов Арман', department=909),
        _row(1, 11, 'Беков Бек', department=5, group='Основа', group_id=5),
        _row(2, 10, 'Аманов Арман', department=909),
        _row(2, 11, 'Беков Бек', department=5, group='Основа', group_id=5),
        _row(3, 12, 'Ветрова Вера', department=None, group='Без отдела', group_id=9),
    ]
    asked = []

    def scope_of(user_id, role):
        asked.append(user_id)
        return {1: (True, None), 2: (False, 909), 3: (False, None)}[user_id]

    kept = rules.visible(rows, scope_of)
    assert [(row['user_id'], row['employee_id']) for row in kept] == [(1, 10), (1, 11), (2, 10)]
    # Правило спрашивается один раз на подписчика, а не на каждую строку.
    assert asked == [1, 2, 3]


def test_group_without_department_is_only_for_global_admins():
    rows = [_row(2, 12, 'Ветрова Вера', department=None)]
    assert rules.visible(rows, lambda *_: (False, 909)) == []
    assert rules.visible(rows, lambda *_: (True, None)) == rows


# ── Письма ──────────────────────────────────────────────────────────────────────────────────────────────────


def test_one_letter_per_person_names_sorted_city_after_dash():
    rows = [_row(1, 11, 'Беков Бек', city='Шымкент'), _row(1, 10, 'Аманов Арман', city=None),
            _row(2, 10, 'Аманов Арман', city=None)]
    letters = rules.letters(rows)
    assert [letter['user_id'] for letter in letters] == [1, 2]
    assert letters[0]['employee_ids'] == [10, 11]
    assert letters[0]['chat_id'] == 1000
    assert letters[0]['text'] == '🎂 <b>Сегодня день рождения</b>\nАманов Арман\nБеков Бек — Шымкент'


def test_group_is_named_only_when_more_than_one_group_is_chosen():
    one = rules.letters([_row(1, 10, 'Аманов Арман', groups_total=1)])[0]['text']
    many = rules.letters([_row(1, 10, 'Аманов Арман', groups_total=2)])[0]['text']
    assert one.endswith('Аманов Арман — Алматы')
    assert many.endswith('Аманов Арман — Группа Регионы, Алматы')


def test_person_in_two_chosen_groups_is_listed_once_under_the_first_group_by_name():
    rows = [_row(1, 10, 'Аманов Арман', group='Регионы Юг', group_id=38, groups_total=2),
            _row(1, 10, 'Аманов Арман', group='Регионы Север', group_id=37, groups_total=2)]
    letter = rules.letters(rows)[0]
    assert letter['employee_ids'] == [10]
    assert letter['text'].count('Аманов Арман') == 1
    assert 'Регионы Север' in letter['text'] and 'Регионы Юг' not in letter['text']


def test_names_are_escaped_for_telegram_html():
    text = rules.letters([_row(1, 10, 'Ким <b>Ли</b> & Ко', city='Алматы <ул>')])[0]['text']
    assert 'Ким &lt;b&gt;Ли&lt;/b&gt; &amp; Ко — Алматы &lt;ул&gt;' in text


def test_long_list_is_cut_with_a_count_of_the_rest():
    people = [{'name': 'Сотрудник %02d' % n, 'group_name': '', 'city': ''} for n in range(45)]
    text = rules.letter_html(people, show_groups=False)
    assert text.count('Сотрудник') == rules.MAX_PEOPLE_IN_LETTER
    assert text.endswith('и ещё 5')
    assert len(text) < 4096


# ── Ответ Telegram ──────────────────────────────────────────────────────────────────────────────────────────


def test_telegram_answer_decides_sent_dropped_or_retry():
    assert rules.outcome(200) == rules.SENT
    assert rules.outcome(400) == rules.DROPPED
    assert rules.outcome(403) == rules.DROPPED
    for code in (429, 500, 502, None):
        assert rules.outcome(code) == rules.RETRY


def test_chat_member_answer_says_member_not_member_or_unknown():
    def answer(code, result=None):
        return SimpleNamespace(status_code=code, json=lambda: {'ok': code == 200, 'result': result})
    for status in ('creator', 'administrator', 'member'):
        assert rules.member_state(answer(200, {'status': status})) is True
    for status in ('left', 'kicked', ''):
        assert rules.member_state(answer(200, {'status': status})) is False
    assert rules.member_state(answer(200, {'status': 'restricted', 'is_member': True})) is True
    assert rules.member_state(answer(200, {'status': 'restricted', 'is_member': False})) is False
    # Чата или человека Telegram не знает, бота выгнали — не состоит; сеть, 429, сбой — не узнали.
    assert rules.member_state(answer(400)) is False and rules.member_state(answer(403)) is False
    for code in (429, 500, None):
        assert rules.member_state(answer(code)) is None
    broken = SimpleNamespace(status_code=200, json=lambda: (_ for _ in ()).throw(ValueError('not json')))
    assert rules.member_state(broken) is None


def test_supergroup_migration_is_read_only_from_a_400_with_the_new_id():
    moved = _response(400, 'Bad Request: group chat was upgraded to a supergroup chat',
                      parameters={'migrate_to_chat_id': -1001234})
    assert rules.migrated_chat_id(moved) == -1001234
    assert rules.migrated_chat_id(_response(400, 'Bad Request: chat not found')) is None
    assert rules.migrated_chat_id(_response(200)) is None
    assert rules.migrated_chat_id(_response(400, parameters={'migrate_to_chat_id': 'x'})) is None


def test_telegram_error_text_comes_from_description_or_code():
    ok = SimpleNamespace(status_code=400, json=lambda: {'ok': False, 'description': 'Bad Request: chat not found'})
    broken = SimpleNamespace(status_code=403, json=lambda: (_ for _ in ()).throw(ValueError('not json')))
    assert rules.telegram_error(ok) == 'Bad Request: chat not found'
    assert rules.telegram_error(broken) == 'HTTP 403'


# ── Заход расписания на подменах ────────────────────────────────────────────────────────────────────────────


class _FakeDb:
    def __init__(self):
        self.cursors = 0

    @contextlib.contextmanager
    def _get_cursor(self):
        self.cursors += 1
        yield SimpleNamespace(execute=lambda *args, **kwargs: None, rowcount=0)


@pytest.fixture
def fake_queries(monkeypatch):
    state = {'subscribed': True, 'rows': [], 'chat_rows': [], 'marks': [], 'chat_marks': [], 'moves': [],
             'cleanups': []}
    monkeypatch.setattr(queries, 'has_subscriptions', lambda cursor: state['subscribed'])
    monkeypatch.setattr(queries, 'pending', lambda cursor, day, dates: list(state['rows']))
    monkeypatch.setattr(queries, 'pending_chats', lambda cursor, day, dates: list(state['chat_rows']))
    monkeypatch.setattr(queries, 'mark', lambda cursor, user_id, employee_ids, day, chat_id, state_, error=None:
                        state['marks'].append((user_id, tuple(employee_ids), day, chat_id, state_, error)))
    monkeypatch.setattr(queries, 'mark_chat', lambda cursor, chat_id, employee_ids, day, state_, error=None:
                        state['chat_marks'].append((chat_id, tuple(employee_ids), day, state_, error)))
    monkeypatch.setattr(queries, 'move_chat', lambda cursor, old, new: state['moves'].append((old, new)))
    monkeypatch.setattr(queries, 'cleanup', lambda cursor, today: state['cleanups'].append(today))
    monkeypatch.setattr(service, '_cleaned_on', {'day': None})
    return state


def _response(code, description=None, **extra):
    return SimpleNamespace(status_code=code, json=lambda: dict({'ok': code == 200, 'description': description}, **extra))


def _chat_row(chat_id, user_id, employee_id, name, group='Группа Регионы', group_id=37, department=909,
              groups_total=1, city='Алматы', role='admin'):
    return {'chat_id': chat_id, 'user_id': user_id, 'role': role, 'groups_total': groups_total,
            'group_id': group_id, 'group_name': group, 'group_department_id': department,
            'employee_id': employee_id, 'employee_name': name, 'city': city}


def test_nobody_subscribed_means_no_query_and_no_telegram(fake_queries):
    fake_queries['subscribed'] = False
    fake_queries['rows'] = [_row(1, 10, 'Аманов Арман')]
    sent = []
    stats = service.send_due(_FakeDb(), date(2026, 12, 14), lambda *_: (True, None),
                             lambda chat_id, text: sent.append(chat_id) or _response(200))
    assert stats == {'sent': 0, 'dropped': 0, 'retry': 0}
    assert sent == [] and fake_queries['marks'] == []


def test_sent_and_dropped_are_marked_retry_stops_the_round(fake_queries):
    today = date(2026, 12, 14)
    fake_queries['rows'] = [_row(1, 10, 'Аманов Арман'), _row(2, 10, 'Аманов Арман'), _row(3, 10, 'Аманов Арман'),
                            _row(4, 10, 'Аманов Арман')]
    answers = {1000: _response(200), 2000: _response(400, 'Bad Request: chat not found'), 3000: _response(429)}
    sent = []

    def send(chat_id, text):
        sent.append(chat_id)
        return answers[chat_id]

    stats = service.send_due(_FakeDb(), today, lambda *_: (True, None), send)
    assert stats == {'sent': 1, 'dropped': 1, 'retry': 1}
    # 429 — конец захода: четвёртому письмо уйдёт следующим заходом, отметки о нём нет.
    assert sent == [1000, 2000, 3000]
    assert fake_queries['marks'] == [
        (1, (10,), today, 1000, 'sent', None),
        (2, (10,), today, 2000, 'dropped', 'Bad Request: chat not found'),
    ]


def test_network_error_is_retried_next_round_without_a_mark(fake_queries):
    fake_queries['rows'] = [_row(1, 10, 'Аманов Арман')]

    def send(chat_id, text):
        raise ConnectionError('timeout')

    stats = service.send_due(_FakeDb(), date(2026, 12, 14), lambda *_: (True, None), send)
    assert stats == {'sent': 0, 'dropped': 0, 'retry': 1}
    assert fake_queries['marks'] == []


def test_rows_outside_the_scope_are_not_sent(fake_queries):
    fake_queries['rows'] = [_row(2, 11, 'Беков Бек', department=5)]
    sent = []
    stats = service.send_due(_FakeDb(), date(2026, 12, 14), lambda *_: (False, 909),
                             lambda chat_id, text: sent.append(chat_id) or _response(200))
    assert stats == {'sent': 0, 'dropped': 0, 'retry': 0} and sent == []


def test_group_chats_get_one_letter_each_after_the_personal_ones(fake_queries):
    today = date(2026, 12, 14)
    fake_queries['rows'] = [_row(1, 10, 'Аманов Арман')]
    # Группу -100 выбрали двое — именинник в письме один раз; у -200 в неё уходят две группы портала — подписаны.
    fake_queries['chat_rows'] = [
        _chat_row(-100, 1, 10, 'Аманов Арман'), _chat_row(-100, 2, 10, 'Аманов Арман'),
        _chat_row(-200, 1, 10, 'Аманов Арман', groups_total=2), _chat_row(-200, 1, 11, 'Беков Бек', group='Основа',
                                                                         group_id=5, groups_total=2, city=None),
    ]
    sent = []
    stats = service.send_due(_FakeDb(), today, lambda *_: (True, None),
                             lambda chat_id, text: sent.append((chat_id, text)) or _response(200))
    assert stats == {'sent': 3, 'dropped': 0, 'retry': 0}
    assert [chat_id for chat_id, _ in sent] == [1000, -200, -100]
    texts = dict(sent)
    assert texts[-100] == '🎂 <b>Сегодня день рождения</b>\nАманов Арман — Алматы'
    assert texts[-200] == '🎂 <b>Сегодня день рождения</b>\nАманов Арман — Группа Регионы, Алматы\nБеков Бек — Основа'
    assert fake_queries['chat_marks'] == [(-200, (10, 11), today, 'sent', None), (-100, (10,), today, 'sent', None)]


def test_group_chat_rows_follow_the_scope_of_whoever_chose_the_chat(fake_queries):
    fake_queries['chat_rows'] = [_chat_row(-100, 2, 11, 'Беков Бек', department=5),
                                 _chat_row(-100, 2, 10, 'Аманов Арман', department=909)]
    sent = []
    service.send_due(_FakeDb(), date(2026, 12, 14), lambda *_: (False, 909),
                     lambda chat_id, text: sent.append(text) or _response(200))
    assert sent == ['🎂 <b>Сегодня день рождения</b>\nАманов Арман — Алматы']


def test_scope_is_asked_once_per_person_for_personal_and_group_letters(fake_queries):
    fake_queries['rows'] = [_row(1, 10, 'Аманов Арман')]
    fake_queries['chat_rows'] = [_chat_row(-100, 1, 10, 'Аманов Арман')]
    asked = []
    service.send_due(_FakeDb(), date(2026, 12, 14), lambda user_id, role: asked.append(user_id) or (True, None),
                     lambda *_: _response(200))
    assert asked == [1]


def test_retry_on_a_personal_letter_leaves_group_chats_for_the_next_round(fake_queries):
    fake_queries['rows'] = [_row(1, 10, 'Аманов Арман')]
    fake_queries['chat_rows'] = [_chat_row(-100, 1, 10, 'Аманов Арман')]
    sent = []
    stats = service.send_due(_FakeDb(), date(2026, 12, 14), lambda *_: (True, None),
                             lambda chat_id, text: sent.append(chat_id) or _response(502))
    assert stats == {'sent': 0, 'dropped': 0, 'retry': 1}
    assert sent == [1000] and fake_queries['chat_marks'] == []


def test_refused_group_chat_is_marked_and_the_round_goes_on(fake_queries):
    today = date(2026, 12, 14)
    fake_queries['chat_rows'] = [_chat_row(-200, 1, 10, 'Аманов Арман'), _chat_row(-100, 1, 10, 'Аманов Арман')]
    answers = {-200: _response(403, 'Forbidden: bot was kicked from the group chat'), -100: _response(200)}
    stats = service.send_due(_FakeDb(), today, lambda *_: (True, None), lambda chat_id, text: answers[chat_id])
    assert stats == {'sent': 1, 'dropped': 1, 'retry': 0}
    assert fake_queries['chat_marks'] == [(-200, (10,), today, 'dropped', 'Forbidden: bot was kicked from the group chat'),
                                          (-100, (10,), today, 'sent', None)]


def test_group_that_became_a_supergroup_moves_the_choice_and_is_sent_next_round(fake_queries):
    fake_queries['chat_rows'] = [_chat_row(-200, 1, 10, 'Аманов Арман'), _chat_row(-100, 1, 10, 'Аманов Арман')]
    answers = {-200: _response(400, 'Bad Request: group chat was upgraded to a supergroup chat',
                               parameters={'migrate_to_chat_id': -1009990001}),
               -100: _response(200)}
    stats = service.send_due(_FakeDb(), date(2026, 12, 14), lambda *_: (True, None),
                             lambda chat_id, text: answers[chat_id])
    assert stats == {'sent': 1, 'dropped': 0, 'retry': 1}
    assert fake_queries['moves'] == [(-200, -1009990001)]
    # Переехавшей группе отметки нет — письмо уйдёт на новый id следующим заходом.
    assert [mark[0] for mark in fake_queries['chat_marks']] == [-100]


def test_log_is_cleaned_once_a_day(fake_queries):
    db = _FakeDb()
    for _ in range(3):
        service.send_due(db, date(2026, 12, 14), lambda *_: (True, None), lambda *_: _response(200))
    service.send_due(db, date(2026, 12, 15), lambda *_: (True, None), lambda *_: _response(200))
    assert fake_queries['cleanups'] == [date(2026, 12, 14), date(2026, 12, 15)]


# ── Настройки «Уведомлений» на подменах ─────────────────────────────────────────────────────────────────────


def test_settings_hide_chosen_groups_that_left_the_scope(monkeypatch):
    monkeypatch.setattr(queries, 'groups_in_scope', lambda cursor, department_id=None, all_departments=False: [
        {'id': 37, 'name': 'Группа Регионы', 'department_id': 909, 'department_name': 'Фронт офисы'}])
    monkeypatch.setattr(queries, 'chosen_group_ids', lambda cursor, user_id: [5, 37])
    monkeypatch.setattr(queries, 'personal_enabled', lambda cursor, user_id: False)
    monkeypatch.setattr(queries, 'chosen_chats', lambda cursor, user_id: [
        {'chat_id': -100, 'title': 'Фронт офис чат', 'bot_in_chat': True, 'error': None}])
    monkeypatch.setattr(queries, 'telegram_state', lambda cursor, user_id: (True, None))
    result = service.settings(_FakeDb(), 532, 'admin', lambda *_: (False, 909))
    assert result['chosen'] == [37]
    assert result['personal'] is False and [chat['chat_id'] for chat in result['chosen_chats']] == [-100]
    assert result['telegram_linked'] is True and result['telegram_error'] is None


def test_enabling_a_foreign_group_is_refused_disabling_is_always_allowed(monkeypatch):
    calls = []
    monkeypatch.setattr(queries, 'groups_in_scope', lambda cursor, department_id=None, all_departments=False: [
        {'id': 37, 'name': 'Группа Регионы', 'department_id': 909, 'department_name': 'Фронт офисы'}])
    monkeypatch.setattr(queries, 'set_group', lambda cursor, user_id, group_id, enabled: calls.append((group_id, enabled)))
    monkeypatch.setattr(service, 'settings', lambda db, user_id, role, scope_of: {'ok': True})
    scope = lambda *_: (False, 909)  # noqa: E731
    with pytest.raises(service.BirthdayNotifyError) as refused:
        service.set_group(_FakeDb(), 532, 'admin', scope, {'group_id': 5, 'enabled': True})
    assert refused.value.status == 403
    assert service.set_group(_FakeDb(), 532, 'admin', scope, {'group_id': 5, 'enabled': False}) == {'ok': True}
    assert service.set_group(_FakeDb(), 532, 'admin', scope, {'group_id': '37', 'enabled': True}) == {'ok': True}
    assert calls == [(5, False), (37, True)]
    for bad in ({}, {'group_id': 37}, {'group_id': 37, 'enabled': 'yes'}, {'group_id': True, 'enabled': True}, None):
        with pytest.raises(service.BirthdayNotifyError) as error:
            service.set_group(_FakeDb(), 532, 'admin', scope, bad)
        assert error.value.status == 400


@pytest.fixture
def fake_settings(monkeypatch):
    """Настройки человека в памяти: что выбрано, что в реестре бота, кто в каких группах Telegram."""
    state = {'chosen': [37, 6], 'personal': True, 'chats': {-100: 'Фронт офис чат'}, 'telegram_id': 1532,
             'registry': {-100: 'Фронт офис чат', -200: 'Регионы чат', -300: 'Чужой чат'}, 'writes': []}
    groups = [{'id': 37, 'name': 'Группа Регионы', 'department_id': 909, 'department_name': 'Фронт офисы'},
              {'id': 38, 'name': 'Регионы Юг', 'department_id': 909, 'department_name': 'Фронт офисы'}]
    monkeypatch.setattr(queries, 'groups_in_scope', lambda cursor, department_id=None, all_departments=False: groups)
    monkeypatch.setattr(queries, 'chosen_group_ids', lambda cursor, user_id: list(state['chosen']))
    monkeypatch.setattr(queries, 'chosen_chats', lambda cursor, user_id: [
        {'chat_id': chat_id, 'title': title, 'bot_in_chat': chat_id in state['registry'], 'error': None}
        for chat_id, title in state['chats'].items()])
    monkeypatch.setattr(queries, 'bot_group_chats', lambda cursor: [
        {'chat_id': chat_id, 'title': title} for chat_id, title in state['registry'].items()])
    monkeypatch.setattr(queries, 'telegram_id', lambda cursor, user_id: state['telegram_id'])

    def set_groups(cursor, user_id, group_ids, visible_ids):
        state['writes'].append(('groups', sorted(group_ids), sorted(visible_ids)))

    def set_chats(cursor, user_id, chats):
        state['writes'].append(('chats', [(chat['chat_id'], chat['title']) for chat in chats]))

    monkeypatch.setattr(queries, 'set_groups', set_groups)
    monkeypatch.setattr(queries, 'set_chats', set_chats)
    monkeypatch.setattr(queries, 'set_personal', lambda cursor, user_id, personal:
                        state['writes'].append(('personal', personal)))
    monkeypatch.setattr(service, 'settings', lambda db, user_id, role, scope_of: {'ok': True})
    monkeypatch.setattr(service, '_member_cache', {})
    return state


def _member(statuses, asked=None):
    def chat_member(chat_id, telegram_id):
        if asked is not None:
            asked.append((chat_id, telegram_id))
        status = statuses.get(chat_id)
        if isinstance(status, Exception):
            raise status
        if isinstance(status, int):
            return SimpleNamespace(status_code=status, json=lambda: {'ok': False})
        return SimpleNamespace(status_code=200, json=lambda: {'ok': True, 'result': {'status': status or 'left'}})
    return chat_member


def test_group_selector_saves_the_whole_choice_and_keeps_hidden_groups(fake_settings):
    scope = lambda *_: (False, 909)  # noqa: E731
    assert service.update(_FakeDb(), 532, 'admin', scope, {'group_ids': [38, '37', 38]}) == {'ok': True}
    # Видимые — 37 и 38; архивная 6 (выбрана раньше) в список не входит и не трогается.
    assert fake_settings['writes'] == [('groups', [37, 38], [37, 38])]
    # Прислали и скрытую выбранную — не отказ: её просто не трогаем.
    service.update(_FakeDb(), 532, 'admin', scope, {'group_ids': [6, 37]})
    with pytest.raises(service.BirthdayNotifyError) as refused:
        service.update(_FakeDb(), 532, 'admin', scope, {'group_ids': [37, 5]})
    assert refused.value.status == 403 and refused.value.code == 'BIRTHDAY_NOTIFY_GROUP_FORBIDDEN'


def test_personal_switch_and_bad_requests(fake_settings):
    scope = lambda *_: (False, 909)  # noqa: E731
    service.update(_FakeDb(), 532, 'admin', scope, {'personal': False})
    assert fake_settings['writes'] == [('personal', False)]
    for bad in ({}, {'personal': 'нет'}, {'group_ids': 37}, {'group_ids': [0]}, {'group_ids': [-5]},
                {'group_ids': ['x']}, {'chat_ids': [True]}, {'chat_ids': 'all'}, None):
        with pytest.raises(service.BirthdayNotifyError) as error:
            service.update(_FakeDb(), 532, 'admin', scope, bad)
        assert error.value.status == 400, bad


def test_old_single_group_toggle_still_works(fake_settings, monkeypatch):
    calls = []
    monkeypatch.setattr(queries, 'set_group', lambda cursor, user_id, group_id, enabled: calls.append((group_id, enabled)))
    service.update(_FakeDb(), 532, 'admin', lambda *_: (False, 909), {'group_id': 37, 'enabled': False})
    assert calls == [(37, False)]


def test_new_group_chat_needs_the_bot_and_the_person_in_it(fake_settings):
    scope = lambda *_: (False, 909)  # noqa: E731
    asked = []
    member = _member({-200: 'member', -300: 'left'}, asked)
    service.update(_FakeDb(), 532, 'admin', scope, {'chat_ids': [-100, -200]}, chat_member=member)
    # Уже выбранную -100 Telegram не спрашивают; новая -200 сохраняется с названием из реестра.
    assert asked == [(-200, 1532)]
    assert fake_settings['writes'] == [('chats', [(-100, 'Фронт офис чат'), (-200, 'Регионы чат')])]

    with pytest.raises(service.BirthdayNotifyError) as not_member:
        service.update(_FakeDb(), 532, 'admin', scope, {'chat_ids': [-300]}, chat_member=member)
    assert not_member.value.status == 403 and 'Вас нет в этой группе' in not_member.value.message
    with pytest.raises(service.BirthdayNotifyError) as no_bot:
        service.update(_FakeDb(), 532, 'admin', scope, {'chat_ids': [-400]}, chat_member=member)
    assert no_bot.value.status == 403 and 'Бота портала нет' in no_bot.value.message
    service._member_cache.clear()
    fake_settings['chats'] = {-100: 'Фронт офис чат'}
    with pytest.raises(service.BirthdayNotifyError) as offline:
        service.update(_FakeDb(), 532, 'admin', scope, {'chat_ids': [-200]},
                       chat_member=_member({-200: ConnectionError('timeout')}))
    assert offline.value.status == 503
    # Снять можно всегда — даже без Telegram и без бота в группе.
    fake_settings['telegram_id'] = None
    fake_settings['writes'].clear()
    service.update(_FakeDb(), 532, 'admin', scope, {'chat_ids': []}, chat_member=None)
    assert fake_settings['writes'] == [('chats', [])]
    with pytest.raises(service.BirthdayNotifyError) as unlinked:
        service.update(_FakeDb(), 532, 'admin', scope, {'chat_ids': [-200]}, chat_member=member)
    assert unlinked.value.status == 409


def test_chat_list_is_only_groups_with_both_the_bot_and_the_person(fake_settings):
    asked = []
    member = _member({-100: 'administrator', -200: 'member', -300: 'left'}, asked)
    shown = service.available_chats(_FakeDb(), 532, member)
    assert shown == {'chats': [{'chat_id': -100, 'title': 'Фронт офис чат'}, {'chat_id': -200, 'title': 'Регионы чат'}],
                     'telegram_linked': True, 'incomplete': False}
    # Ответы помнятся две минуты: второй раз Telegram не спрашивают.
    service.available_chats(_FakeDb(), 532, member)
    assert len(asked) == 3
    fake_settings['telegram_id'] = None
    assert service.available_chats(_FakeDb(), 532, member) == {'chats': [], 'telegram_linked': False,
                                                               'incomplete': False}


def test_unknown_membership_is_not_remembered_and_marks_the_list_incomplete(fake_settings):
    flaky = _member({-100: 'member', -200: 429, -300: ConnectionError('timeout')})
    shown = service.available_chats(_FakeDb(), 532, flaky)
    assert [chat['chat_id'] for chat in shown['chats']] == [-100] and shown['incomplete'] is True
    asked = []
    service.available_chats(_FakeDb(), 532, _member({-200: 'member', -300: 'member'}, asked))
    assert sorted(asked) == [(-300, 1532), (-200, 1532)]
    assert service.member_states(None, [-500], 1532) == {-500: None}


def test_member_cache_expires(monkeypatch):
    monkeypatch.setattr(service, '_member_cache', {})
    clock = [1000.0]
    asked = []
    member = _member({-100: 'member'}, asked)
    assert service.member_states(member, [-100], 7, now=lambda: clock[0]) == {-100: True}
    clock[0] += service.MEMBER_CACHE_SECONDS - 1
    service.member_states(member, [-100], 7, now=lambda: clock[0])
    assert len(asked) == 1
    clock[0] += 2
    service.member_states(member, [-100], 7, now=lambda: clock[0])
    assert len(asked) == 2


# ── Проводка в монолите и в «Учете сотрудников» ───────────────────────────────────────────────────────────────


def _module_names(path):
    names = set()
    for node in tree(path).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            for target in targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add((alias.asname or alias.name).split('.')[0])
    return names


def test_job_uses_only_names_the_monolith_defines_and_the_employee_accounting_scope():
    """Вырезанная функция прячет NameError: сверяем имена задания с модулем и что правило — то же, что у ручек."""
    job = function_node(BOT_PATH, 'birthday_notify_job')
    used = {node.id for node in ast.walk(job) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
    local = {'birthday_notify_service', 'stats', 'user_id', 'role', 'chat_id', 'text'}
    missing = sorted(name for name in used - local - _module_names(BOT_PATH) if not hasattr(builtins, name))
    assert missing == []
    source = ast.unparse(job)
    assert '_birthday_notify_scope(user_id, role)' in source
    assert "_send_telegram_text_message(chat_id, text, parse_mode='HTML')" in source
    assert 'datetime.now(BIRTHDAY_NOTIFY_TZ).date()' in source


def test_monolith_registers_blueprint_pool_and_schedule():
    text = read(BOT_PATH)
    assert 'from birthday_notify.routes import build_birthday_notify_blueprint' in text
    assert "scope_of=lambda user_id, role: _birthday_notify_scope(user_id, role)," in text
    assert '_birthdays_viewer_scope(user_id, role)' not in ast.unparse(function_node(BOT_PATH, 'birthday_notify_job'))
    assert "_BIRTHDAY_NOTIFY_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix='birthday-notify')" in text
    assert "await loop.run_in_executor(_BIRTHDAY_NOTIFY_POOL, birthday_notify_job)" in text
    assert "CronTrigger(hour='9-20', minute='*/10', timezone=BIRTHDAY_NOTIFY_TZ)" in text
    assert "id='birthday_notify'" in text
    assert "BIRTHDAY_NOTIFY_TZ = ZoneInfo('Asia/Almaty')" in text
    # Группу Telegram выбирают, только если в ней есть и бот, и сам человек: Telegram спрашивает функция монолита.
    assert 'chat_member=_telegram_get_chat_member,' in text
    member = ast.unparse(function_node(BOT_PATH, '_telegram_get_chat_member'))
    assert '/getChatMember' in member and 'timeout=TELEGRAM_CHAT_MEMBER_TIMEOUT_SECONDS' in member
    assert 'TELEGRAM_CHAT_MEMBER_TIMEOUT_SECONDS = 6' in text
    used = {node.id for node in ast.walk(function_node(BOT_PATH, '_telegram_get_chat_member'))
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
    assert sorted(name for name in used - {'chat_id', 'user_id'} - _module_names(BOT_PATH)
                  if not hasattr(builtins, name)) == []
    schema = read(os.path.join(ROOT, 'db', 'schema.py'))
    assert 'self._init_birthday_notify_schema_tx(cursor)' in schema
    assert 'from birthday_notify.schema import init_birthday_notify_schema' in schema


def _scope_rule(full_employee_accounting, bell):
    """_birthday_notify_scope из монолита на подменах: кто в «Учете сотрудников» целиком и что отвечает колокол."""
    node = copy.deepcopy(function_node(BOT_PATH, '_birthday_notify_scope'))
    asked = []

    def bell_scope(user_id, role):
        asked.append((user_id, role))
        return bell(user_id, role)

    namespace = {'_has_full_employee_accounting': lambda user_id: user_id in full_employee_accounting,
                 '_birthdays_viewer_scope': bell_scope}
    exec(compile(ast.Module(body=[node], type_ignores=[]), BOT_PATH, 'exec'), namespace)
    return namespace['_birthday_notify_scope'], asked


def test_employee_accounting_in_full_picks_any_group_others_follow_the_bell_rule():
    """Отдел кадров и поимённый допуск видят в «Сотрудниках» всю компанию — и группы на выбор у них все; глава и
    прочие — по правилу колокола, свой отдел. Без первой ветки у кадровика была бы пустая панель."""
    scope, asked = _scope_rule({456, 467}, lambda user_id, role: (role == 'super_admin', None if role == 'super_admin'
                                                                   else 909))
    assert scope(456, 'hr_manager') == (True, None)
    assert scope(467, 'admin') == (True, None)
    assert asked == []
    assert scope(77, 'supervisor') == (False, 909)
    assert scope(1, 'super_admin') == (True, None)
    assert asked == [(77, 'supervisor'), (1, 'super_admin')]
    used = {node.id for node in ast.walk(function_node(BOT_PATH, '_birthday_notify_scope'))
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
    assert sorted(name for name in used - {'requester_id', 'role'} - _module_names(BOT_PATH)
                  if not hasattr(builtins, name)) == []


def test_employees_list_has_the_corner_button_and_the_panel_in_place_of_the_list():
    """Кнопка — в шапке списка «Сотрудники» на компьютере и на телефоне, панель — на месте списка; в «Группах» её
    больше нет (владелец 14.12.2026: «давай сделаем это в учете сотрудников»)."""
    app = read(os.path.join(ROOT, 'src', 'App.jsx'))
    assert "const BirthdayNotifyPanel = lazyWithRetry(() => import('./components/employees/BirthdayNotifyPanel'));" in app
    assert 'aria-pressed={employeesNotifyShown}' in app
    assert app.count('<BirthdayNotifyPanel') == 2  # компьютер и телефон
    assert 'onToggle: () => setEmployeesNotifyShown((shown) => !shown),' in app
    # Уход из раздела закрывает панель.
    assert """setEmployeesNotifyShown(false);
            }, [view]);""" in app
    # Отдел — фильтр списка: на панели его нет.
    assert '{canFilterByDepartment && (departments || []).length > 0 && !employeesNotifyShown && (' in app
    phone = read(os.path.join(ROOT, 'src', 'components', 'employees', 'EmployeesMobileView.jsx'))
    assert 'aria-pressed={Boolean(notify.shown)}' in phone
    assert '<div className="emp-m-notify">{notify.panel}</div>' in phone
    # Три круглые кнопки и «Выбрать» с крупным заголовком в строку не помещаются: кнопки сверху, заголовок под ними.
    assert "<div className={`emp-m-head${notify ? ' is-stacked' : ''}`}>" in phone
    css = read(os.path.join(ROOT, 'src', 'components', 'employees', 'employees-mobile.css'))
    assert 'body.mobile-shell .emp-m-head.is-stacked .emp-m-title {' in css
    groups = read(os.path.join(ROOT, 'src', 'components', 'groups', 'GroupsView.jsx'))
    assert 'BirthdayNotifyPanel' not in groups and 'notifyShown' not in groups
    panel = read(os.path.join(ROOT, 'src', 'components', 'employees', 'BirthdayNotifyPanel.jsx'))
    assert "api('/api/birthday_notify')" in panel
    assert "api('/api/birthday_notify', { method: 'PUT', body })" in panel
    assert "api('/api/birthday_notify/chats')" in panel
    # Группы — общим селектором с поиском (владелец 15.12.2026: «кастомный селектор с поиском»), не тумблерами.
    assert "import CustomSelect from '../ui/CustomSelect';" in panel
    assert panel.count('<CustomSelect') == 2 and panel.count('searchable') == 2 and panel.count('multiple') == 2
    assert 'ariaLabel="Чьи дни рождения"' in panel and 'ariaLabel="В группы Telegram"' in panel
    assert 'ariaLabel="Мне в личные сообщения"' in panel
    # «i» — общий InfoHint (портал), не IosHint: того режет карточка (владелец 03.11.2026).
    assert "import InfoHint from '../common/InfoHint';" in panel and 'IosHint' not in panel
