# -*- coding: utf-8 -*-
"""«Чаты Syntony» (IC-358): SQL вкладок, списка, уведомлений и «я в Syntony» на настоящем Postgres.

Главное — SQL вкладок (queries.TAB_SQL) отбирает ровно те чаты, что rules.chat_tabs: правило
одно, и разъехаться ему нельзя. Таблицы — схема syntony_chats, как на проде.

    SYNTONY_CHATS_TEST_PORT=55433 PGPASSWORD=… python -m pytest tests/test_syntony_inbox_postgres.py
"""

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from syntony_chats import rules as chat_rules, store  # noqa: E402
from syntony_inbox import queries, rules  # noqa: E402
from test_szov_chat_syntony_postgres import (  # noqa: E402,F401
    OP_CHANNEL, PORT, SZOV_CHANNEL, api_conversation, api_message, db)

pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (SYNTONY_CHATS_TEST_PORT)')

NOW = datetime(2026, 12, 4, 13, 0, tzinfo=timezone.utc)      # 18:00 по Алматы
SINCE, DAY_START = rules.window_bounds(NOW)


def iso(minutes_ago):
    return (NOW - timedelta(minutes=minutes_ago)).strftime('%Y-%m-%dT%H:%M:%SZ')


# (id, статус, кто ведёт, id сотрудника, передача, последнее сообщение мин назад, водитель мин назад, закрыт мин назад)
CASES = [
    ('ai-1', 'active', 'ai', None, None, 5, 5, None),
    ('none-1', 'active', None, None, None, 30, 40, None),
    ('open-1', 'active', None, None, {'requestedAt': iso(3), 'resolvedAt': None, 'reason': 'complaint',
                                      'summary': 'Жалоба на штраф'}, 3, 4, None),
    ('ret-1', 'active', 'ai', None, {'requestedAt': iso(200), 'resolvedAt': iso(190)}, 10, 12, None),
    ('mine-1', 'active', 'user', 'u-me', {'requestedAt': iso(100), 'resolvedAt': iso(95)}, 20, 30, None),
    ('mine-wait', 'active', 'user', 'u-me', None, 7, 7, None),
    ('col-1', 'active', 'user', 'u-2', None, 15, 25, None),
    ('col-wait', 'active', 'user', 'u-2', None, 2, 2, None),
    ('old-ai', 'active', 'ai', None, None, 60 * 30, 60 * 30, None),          # молчит больше суток
    ('closed-today', 'closed', 'user', 'u-2', None, 50, 60, 40),
    ('closed-yesterday', 'closed', 'ai', None, None, 60 * 20, 60 * 20, 60 * 19),  # вчера по Алматы
]


def _seed(db):
    with db._get_cursor() as cur:
        for cid, status, kind, user, handoff, last, inbound, closed in CASES:
            conversation = api_conversation(cid, iso(last + 60), phone='7701000%04d' % len(cid))
            conversation.update({
                'status': status, 'handoff': handoff,
                'assignedTo': ({'kind': 'user', 'user': {'id': user, 'fullName': 'Сотрудник ' + user}}
                               if kind == 'user' else ({'kind': 'ai'} if kind == 'ai' else None)),
                'lastMessageAt': iso(last), 'lastInboundAt': iso(inbound),
                'closedAt': iso(closed) if closed is not None else None,
                'closedReason': 'resolved' if closed is not None else None,
            })
            conversation['contact']['name'] = 'Водитель ' + cid
            store.upsert_conversation(cur, chat_rules.conversation_row(conversation, NOW))
            store.upsert_message(cur, chat_rules.message_row(
                api_message('m-in-' + cid, cid, iso(inbound)), NOW, chat_rules.VIA_API))
            if last != inbound:
                store.upsert_message(cur, chat_rules.message_row(
                    api_message('m-out-' + cid, cid, iso(last), direction='outbound',
                                sender='ai' if kind != 'user' else 'human',
                                author=('Сотрудник ' + user) if kind == 'user' else None),
                    NOW, chat_rules.VIA_API))
        # Ошибка доставки в col-1.
        failed = api_message('m-fail', 'col-1', iso(14), direction='outbound', sender='human',
                             author='Сотрудник u-2', status='failed')
        row = chat_rules.message_row(failed, NOW, chat_rules.VIA_API)
        row.update(chat_rules.status_fields('failed', NOW - timedelta(minutes=14),
                                            {'code': '131047', 'message': 'Re-engagement message'}))
        store.upsert_message(cur, row)


def _python_tabs(me_ids):
    out = {tab: set() for tab in rules.CHAT_TABS}
    for cid, status, kind, user, handoff, last, inbound, closed in CASES:
        last_at = NOW - timedelta(minutes=last)
        closed_at = NOW - timedelta(minutes=closed) if closed is not None else None
        if status == 'active' and last_at < SINCE:
            continue
        if status == 'closed' and (closed_at is None or closed_at < DAY_START):
            continue
        for tab in rules.chat_tabs({'status': status, 'assigned_kind': kind, 'assigned_user_id': user,
                                    'handoff': handoff, 'last_message_at': last_at,
                                    'last_inbound_at': NOW - timedelta(minutes=inbound),
                                    'closed_at': closed_at}, me_ids):
            out[tab].add(cid)
    return out


def test_sql_tabs_match_python_rules(db):
    _seed(db)
    me = ['u-me']
    expected = _python_tabs(me)
    with db._get_cursor() as cur:
        counts = queries.tab_counts(cur, since=SINCE, day_start=DAY_START, me_ids=me)
        assert counts == {tab: len(ids) for tab, ids in expected.items()}
        for tab in rules.CHAT_TABS:
            rows, truncated = queries.list_chats(cur, tab, since=SINCE, day_start=DAY_START, me_ids=me)
            assert {row['id'] for row in rows} == expected[tab], tab
            assert truncated is False
    assert expected[rules.TAB_AI] == {'ai-1', 'none-1'}
    assert expected[rules.TAB_WAITING] == {'open-1', 'mine-wait', 'col-wait'}
    assert expected[rules.TAB_RETURNED] == {'ret-1'}
    assert expected[rules.TAB_MINE] == {'mine-1', 'mine-wait'}
    assert expected[rules.TAB_CLOSED] == {'closed-today'}


def test_list_order_preview_unanswered_filters_and_search(db):
    _seed(db)
    with db._get_cursor() as cur:
        rows, _ = queries.list_chats(cur, rules.TAB_OPERATOR, since=SINCE, day_start=DAY_START, me_ids=[])
        assert [row['id'] for row in rows] == ['col-wait', 'mine-wait', 'col-1', 'mine-1']
        by_id = {row['id']: row for row in rows}
        # Водитель написал последним и ему ещё не ответили.
        assert by_id['col-wait']['unanswered'] == 1 and by_id['mine-1']['unanswered'] == 0
        assert by_id['mine-1']['last_direction'] == 'outbound'
        rows, _ = queries.list_chats(cur, rules.TAB_OPERATOR, since=SINCE, day_start=DAY_START,
                                     me_ids=[], operator='u-2')
        assert {row['id'] for row in rows} == {'col-wait', 'col-1'}
        counts = queries.tab_counts(cur, since=SINCE, day_start=DAY_START, me_ids=[], operator='u-2')
        assert counts[rules.TAB_OPERATOR] == 2 and counts[rules.TAB_AI] == 0
        rows, _ = queries.list_chats(cur, rules.TAB_AI, since=SINCE, day_start=DAY_START, me_ids=[],
                                     search='none-1')
        assert [row['id'] for row in rows] == ['none-1']
        rows, _ = queries.list_chats(cur, rules.TAB_AI, since=SINCE, day_start=DAY_START, me_ids=[],
                                     search='100%')
        assert rows == []
        rows, truncated = queries.list_chats(cur, rules.TAB_AI, since=SINCE, day_start=DAY_START,
                                             me_ids=[], limit=1)
        assert len(rows) == 1 and truncated is True
        options = queries.filter_options(cur, since=SINCE, day_start=DAY_START)
        assert [item['id'] for item in options['operators']] == ['u-me', 'u-2'] or \
            {item['id'] for item in options['operators']} == {'u-me', 'u-2'}
        assert options['parks'][0]['name'] == 'Ноль такси'


def test_notifications_and_thread_and_media(db):
    _seed(db)
    with db._get_cursor() as cur:
        items = queries.notifications(cur, since=SINCE)
        kinds = [(item['kind'], item['conversation_id']) for item in items]
        assert kinds == [('handoff', 'open-1'), ('error', 'col-1'), ('handoff', 'mine-1'),
                         ('handoff', 'ret-1')]
        assert items[0]['summary'] == 'Жалоба на штраф' and items[0]['taken'] is False
        assert 'шаблон' in items[1]['reason']
        card = queries.conversation(cur, 'mine-1')
        assert card['assigned_user_id'] == 'u-me'
        rows, truncated = queries.thread_rows(cur, 'col-1')
        assert [row[0] for row in rows] == ['m-in-col-1', 'm-out-col-1', 'm-fail'] and not truncated
        assert rows[2][12] == '131047'
        assert queries.media_allowed(cur, 'm-fail') is False       # вложения у сообщения нет


def test_me_by_partner_id_then_by_name(db):
    _seed(db)
    with db._get_cursor() as cur:
        # По ФИО — и тот, кто ведёт чаты, и автор ответов (у api_message его id — «u-» + имя).
        assert queries.my_syntony_ids(cur, 7, 'Сотрудник U-2 Тестович', since=SINCE) == [
            'u-2', 'u-Сотрудник u-2']
        cur.execute("""INSERT INTO syntony_operator_statuses
                         (id, operator_id, operator_name, partner_user_ids, status_key, status_label,
                          started_at, ended_at)
                       VALUES ('s1', 'u-me', 'Сотрудник u-me', ARRAY['7'], 'break', 'Перерыв', %s, NULL),
                              ('s2', 'u-me', 'Сотрудник u-me', ARRAY['7'], 'available', 'Онлайн', %s, NULL)""",
                    (NOW - timedelta(minutes=30), NOW - timedelta(minutes=10)))
        assert queries.my_syntony_ids(cur, 7, 'Кто угодно', since=SINCE) == ['u-me']
        status = queries.my_status(cur, ['u-me'])
        assert status['key'] == 'available' and status['label'] == 'Онлайн'
        assert queries.my_status(cur, []) is None


def test_directions_split_the_network_by_szov_numbers(db):
    """ОП и чат-менеджеры СЗоВ (07.12.2026): отбор направления — номера СЗоВ или все остальные;
    вместе они дают всю сеть, без пересечений, во всех вкладках, фильтрах и уведомлениях."""
    _seed(db)
    with db._get_cursor() as cur:
        cur.execute("UPDATE syntony_chat_conversations SET channel_id = %s WHERE id IN ('ai-1', 'col-1', 'open-1')",
                    (OP_CHANNEL,))
        szov = rules.channel_scope('szov', {SZOV_CHANNEL})
        op = rules.channel_scope('op', {SZOV_CHANNEL})
        me = ['u-me']
        every = queries.tab_counts(cur, since=SINCE, day_start=DAY_START, me_ids=me)
        only_szov = queries.tab_counts(cur, since=SINCE, day_start=DAY_START, me_ids=me, scope=szov)
        only_op = queries.tab_counts(cur, since=SINCE, day_start=DAY_START, me_ids=me, scope=op)
        assert {tab: only_szov[tab] + only_op[tab] for tab in rules.CHAT_TABS} == every
        assert only_op[rules.TAB_AI] == 1 and only_op[rules.TAB_WAITING] == 1 and only_op[rules.TAB_COLLEAGUES] == 1
        for tab in rules.CHAT_TABS:
            rows_szov, _ = queries.list_chats(cur, tab, since=SINCE, day_start=DAY_START, me_ids=me, scope=szov)
            rows_op, _ = queries.list_chats(cur, tab, since=SINCE, day_start=DAY_START, me_ids=me, scope=op)
            assert not {row['id'] for row in rows_szov} & {row['id'] for row in rows_op}, tab
        rows, _ = queries.list_chats(cur, rules.TAB_AI, since=SINCE, day_start=DAY_START, me_ids=me, scope=szov)
        assert [row['id'] for row in rows] == ['none-1']
        notices_op = queries.notifications(cur, since=SINCE, scope=op)
        assert {item['conversation_id'] for item in notices_op} == {'open-1', 'col-1'}
        notices_szov = queries.notifications(cur, since=SINCE, scope=szov)
        assert {item['conversation_id'] for item in notices_szov} == {'mine-1', 'ret-1'}
        options = queries.filter_options(cur, since=SINCE, day_start=DAY_START, scope=op)
        assert [item['id'] for item in options['operators']] == ['u-2']
        assert options['operators'][0]['count'] == 1
        # Номер без канала в базе — не СЗоВ: он у ОП.
        cur.execute("UPDATE syntony_chat_conversations SET channel_id = NULL WHERE id = 'none-1'")
        rows, _ = queries.list_chats(cur, rules.TAB_AI, since=SINCE, day_start=DAY_START, me_ids=me, scope=op)
        assert {row['id'] for row in rows} == {'ai-1', 'none-1'}


def test_department_codes_are_own_and_headed(db):
    with db._get_cursor() as cur:
        cur.execute("CREATE TABLE departments (id INTEGER PRIMARY KEY, code TEXT, head_user_id INTEGER, is_active BOOLEAN)")
        cur.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, department_id INTEGER)")
        cur.execute("""INSERT INTO departments VALUES (1, 'SZOV', NULL, TRUE), (2, 'op', 7, TRUE),
                                                       (3, 'tez', 7, FALSE), (4, NULL, 8, TRUE)""")
        cur.execute("INSERT INTO users VALUES (7, 1), (8, 2), (9, NULL)")
        assert queries.department_codes(cur, 7) == ('op', 'szov')
        assert queries.department_codes(cur, 8) == ('op',)
        assert queries.department_codes(cur, 9) == ()
        assert rules.directions_for('supervisor', queries.department_codes(cur, 8)) == ('op',)
