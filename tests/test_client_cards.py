# -*- coding: utf-8 -*-
"""«Карточка клиента» (задача #335): правила, права, тексты и клиент TEZ APP — без базы.

Запросы и сценарии на настоящем Postgres проверяет tests/test_client_cards_postgres.py.
Здесь — то, что должно быть верно при любом запросе: ключ номера, разбор ссылки на аккаунт
Тез, состояние карточки, выбор причин, алерты без спама, кто что видит, что уходит в
Telegram, разбор ответов TEZ APP — и что раздел подключён к порталу и телефону.
"""

import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from client_cards import access, files, records, rules, telegram, tez, transport

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 11, 12, 10, 0, 0)


# ─── Номер телефона ──────────────────────────────────────────────────────────

@pytest.mark.parametrize('raw, key', [
    ('77012345678', '77012345678'), ('+7 701 234-56-78', '77012345678'), ('8 (701) 234 56 78', '77012345678'),
    ('7012345678', '77012345678'), ('sip:87012345678@pbx', '77012345678'),
    ('+998 90 123 45 67', '998901234567'), ('00998901234567', '998901234567'),
    ('89161234567', '79161234567'),
])
def test_phone_key_is_one_for_every_spelling(raw, key):
    assert rules.phone_key(raw) == key


@pytest.mark.parametrize('raw', [None, '', '105', '8501', 'anonymous', '1' * 16])
def test_internal_and_garbage_numbers_have_no_card(raw):
    assert rules.phone_key(raw) is None


def test_format_phone():
    assert rules.format_phone('77012345678') == '+7 701 234-56-78'
    assert rules.format_phone('998901234567') == '+998901234567'
    assert rules.format_phone(None) == ''


# ─── Ссылка на аккаунт Тез ───────────────────────────────────────────────────

@pytest.mark.parametrize('link, expected', [
    # Новая админка — примеры владельца 18.12.2026.
    ('https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A70001&view=overview', ('driver', 70001)),
    ('https://tez-admin.tezapp.org/#/passengers?detail=passenger%3A300001&view=overview', ('client', 300001)),
    # Как их копируют на самом деле: без https, с другой вкладкой, двоеточием как есть, параметры в другом порядке.
    ('tez-admin.tezapp.org/#/show-driver?detail=driver%3A70002&view=overview', ('driver', 70002)),
    ('https://tez-admin.tezapp.org/#/passengers?detail=passenger:300002&view=orders', ('client', 300002)),
    ('https://tez-admin.tezapp.org/#/show-driver?view=overview&detail=driver%3A70003', ('driver', 70003)),
    ('  HTTPS://TEZ-ADMIN.TEZAPP.ORG/#/passengers?detail=PASSENGER%3A300003  ', ('client', 300003)),
    # Прежняя админка (владелец, 12.11.2026): такие ссылки остались в переписке.
    ('https://admin.tezapp.org/admin/drivers/12345', ('driver', 12345)),
    ('https://admin.tezapp.org/admin/clients/67890', ('client', 67890)),
    # Как их копируют из строки браузера на самом деле.
    ('admin.tezapp.org/admin/drivers/12345', ('driver', 12345)),
    ('  https://admin.tezapp.org/admin/drivers/12345/  ', ('driver', 12345)),
    ('https://admin.tezapp.org/admin/clients/67890/edit?tab=orders#history', ('client', 67890)),
    ('HTTP://ADMIN.TEZAPP.ORG/admin/drivers/5', ('driver', 5)),
])
def test_account_link_is_parsed(link, expected):
    assert rules.parse_account_link(link) == expected


@pytest.mark.parametrize('link', [
    '', '   ', '12345', 'drivers/12345', 'https://admin.tezapp.org/admin/drivers',
    'https://admin.tezapp.org/admin/drivers/abc', 'https://admin.tezapp.org/admin/drivers/0',
    'https://admin.tezapp.org/admin/orders/12345', 'https://admin.tezapp.org/drivers/12345',
    'https://evil.example/admin/drivers/12345', 'https://admin.tezapp.org.evil.example/admin/drivers/1',
    'https://admin.tezapp.org/admin/drivers/1 и ещё текст', 'ftp://admin.tezapp.org/admin/drivers/1',
    'https://admin.tezapp.org/admin/drivers/' + '9' * 13,
    # Новая админка: не аккаунт, чужой раздел, ID ноль, не число, слишком длинный, чужой сайт.
    'https://tez-admin.tezapp.org/', 'https://tez-admin.tezapp.org/#/show-driver',
    'https://tez-admin.tezapp.org/#/show-driver?view=overview', 'https://tez-admin.tezapp.org/#/orders?detail=order%3A5',
    'https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A0',
    'https://tez-admin.tezapp.org/#/show-driver?detail=driver%3Aabc',
    'https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A' + '9' * 13,
    'https://evil.example/#/show-driver?detail=driver%3A1',
    'https://tez-admin.tezapp.org.evil.example/#/show-driver?detail=driver%3A1',
])
def test_foreign_links_are_rejected(link):
    with pytest.raises(rules.LinkError):
        rules.parse_account_link(link)


def test_account_url_round_trip():
    for kind, tez_id in (('driver', 12345), ('client', 67890)):
        assert rules.parse_account_link(rules.account_url(kind, tez_id)) == (kind, tez_id)
    # Ровно как в примерах владельца (18.12.2026).
    assert rules.account_url('driver', 70001) == \
        'https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A70001&view=overview'
    assert rules.account_url('client', 300001) == \
        'https://tez-admin.tezapp.org/#/passengers?detail=passenger%3A300001&view=overview'
    assert rules.account_url('robot', 1) is None and rules.account_url('driver', None) is None


def test_admin_base_never_points_to_the_old_admin():
    # Пусто или прежняя админка в TEZ_ADMIN_URL — ссылки всё равно в новую: прежняя их не откроет.
    for value in (None, '', '  ', 'https://admin.tezapp.org', 'http://admin.tezapp.org/', 'admin.tezapp.org'):
        assert rules.admin_base(value) == 'https://tez-admin.tezapp.org'
    assert rules.admin_base('https://stage-admin.tezapp.org/') == 'https://stage-admin.tezapp.org'
    assert rules.admin_base('stage-admin.tezapp.org') == 'https://stage-admin.tezapp.org'
    assert rules.account_url('driver', 7, 'https://admin.tezapp.org/') == rules.account_url('driver', 7)
    assert rules.account_url('client', 8, 'https://stage-admin.tezapp.org/') == \
        'https://stage-admin.tezapp.org/#/passengers?detail=passenger%3A8&view=overview'


# ─── Состояние карточки ──────────────────────────────────────────────────────

def _card(**fields):
    card = {'status': rules.STATUS_OPEN, 'created_at': NOW, 'answered_at': None, 'ended_at': None,
            'wrapup_sec': 60, 'account_id': None, 'topics': [], 'comment': None}
    card.update(fields)
    return card


def test_card_state_follows_its_timestamps():
    assert rules.card_state(_card(), NOW) == rules.STATE_RINGING
    assert rules.card_state(_card(answered_at=NOW), NOW + timedelta(minutes=5)) == rules.STATE_TALKING
    ended = _card(answered_at=NOW, ended_at=NOW + timedelta(minutes=5))
    assert rules.card_state(ended, NOW + timedelta(minutes=5, seconds=59)) == rules.STATE_WRAPUP
    assert rules.card_state(ended, NOW + timedelta(minutes=6)) == rules.STATE_OVERDUE
    assert rules.card_state(_card(ended_at=NOW, wrapup_sec=0, answered_at=NOW), NOW) == rules.STATE_OVERDUE
    assert rules.card_state(_card(status=rules.STATUS_DONE, ended_at=NOW), NOW) == rules.STATE_DONE
    assert rules.card_state(_card(status=rules.STATUS_VOID), NOW) == rules.STATE_VOID
    # Телефон не донёс конец звонка — карточка не числится «в разговоре» вечно.
    assert rules.card_state(_card(answered_at=NOW), NOW + timedelta(hours=5)) == rules.STATE_OVERDUE
    assert set(rules.STATE_LABELS) == {rules.STATE_RINGING, rules.STATE_TALKING, rules.STATE_WRAPUP,
                                       rules.STATE_OVERDUE, rules.STATE_DONE, rules.STATE_VOID,
                                       rules.STATE_CHAT}


def test_chat_card_has_no_call_states():
    """Обращение по переписке «Чатов Тез» (18.12.2026): ни гудков, ни постобработки, ни «не заполнена»
    по часам звонка — «Переписка», пока оператор не сохранит."""
    chat = _card(direction=rules.DIRECTION_CHAT, answered_at=NOW)
    assert rules.card_state(chat, NOW + timedelta(hours=30)) == rules.STATE_CHAT
    assert rules.STATE_LABELS[rules.STATE_CHAT] == 'Переписка'
    assert rules.card_state(dict(chat, status=rules.STATUS_DONE), NOW) == rules.STATE_DONE
    assert rules.card_state(dict(chat, status=rules.STATUS_VOID), NOW) == rules.STATE_VOID
    assert rules.DIRECTION_LABELS[rules.DIRECTION_CHAT] == 'Чат'
    # Не третье значение фильтра «Входящие / Исходящие»: клиент написал сам — обращение входящее.
    assert rules.DIRECTION_CHAT not in rules.DIRECTIONS and rules.DIRECTION_CHAT not in rules.CALL_DIRECTIONS
    assert rules.normalize_direction('chat') is None
    assert rules.inbound_directions(rules.DIRECTION_IN) == (rules.DIRECTION_IN, rules.DIRECTION_CHAT)
    assert rules.inbound_directions(rules.DIRECTION_OUT) == (rules.DIRECTION_OUT,)
    assert [rules.request_direction(value) for value in ('in', 'out', 'chat', None)] == ['in', 'out', 'in', 'in']
    assert rules.chat_key_prefix('tez:ca-72861-caWhatsApp:77005550101') == 'chat:tez:ca-72861-caWhatsApp:77005550101:'
    assert rules.chat_key_prefix('  ') is None


def test_void_only_when_nothing_was_said_or_written():
    assert rules.void_on_end(_card())
    assert rules.void_on_end(_card(account_id=7))            # аккаунт выбрали ещё на гудках
    assert not rules.void_on_end(_card(answered_at=NOW))      # разговор был
    assert not rules.void_on_end(_card(comment='перезвонить'))
    assert not rules.void_on_end(_card(topics=[{'category_id': 1}]))


def test_completion_needs_account_then_topic():
    assert 'аккаунт' in rules.completion_error(_card())
    assert 'причину' in rules.completion_error(_card(account_id=7))
    assert rules.completion_error(_card(account_id=7, topics=[{'category_id': 1}])) is None


def test_no_account_mark_stands_for_the_account_but_not_for_the_topic():
    """«Аккаунта нет» (владелец, 12.11.2026): звонивший не зарегистрирован в Тез."""
    marked = _card(account_kind=rules.KIND_NONE)
    assert rules.has_no_account(marked)
    # Без отметки и без аккаунта карточку не сохранить — и текст говорит, как выйти.
    assert rules.NO_ACCOUNT_LABEL in rules.completion_error(_card())
    assert rules.completion_error(marked) == 'Выберите причину обращения'
    assert rules.completion_error(_card(account_kind=rules.KIND_NONE, topics=[{'category_id': 1}])) is None
    # Аккаунт выбран — отметки нет, что бы ни лежало в виде.
    assert not rules.has_no_account(_card(account_id=7, account_kind=rules.KIND_NONE))
    assert not rules.has_no_account(_card(account_kind=rules.KIND_DRIVER))
    assert not rules.has_no_account(_card())
    # Это вид карточки, а не аккаунта: по ссылке и из TEZ APP такой вид не приходит.
    assert rules.KIND_NONE not in rules.KINDS and rules.KIND_NONE not in rules.KIND_LABELS
    # Отметка — не запись оператора: недозвон с отметкой всё равно «не состоялся».
    assert rules.void_on_end(marked)


def test_summary_rows_short_and_clear():
    """«Сводка» (владелец, 18.12.2026: «сделай его читабельным, коротко и понятно»): короткие подписи без букв
    и формул, звонки — подстроками под «Звонков», время — коротко; по веткам делятся только строки, что
    считаются по заполненным карточкам; у блока чатов нет звонков, срока и времени на карточку."""
    from client_cards import report
    totals = {'calls': 10, 'done': 8, 'pending': 2, 'incoming': 7, 'outgoing': 3, 'drivers': 5, 'clients': 2,
              'no_account': 1, 'people': 9, 'avg_wrapup_sec': 41.0, 'late': 2}
    requests = {'total': 3, 'active': 1, 'avg_first_reply_sec': 600}
    rows = report.summary_rows({'totals': totals, 'requests': requests})
    by = {label.strip('\u2003'): (value, number_format, key) for label, value, number_format, key in rows}
    assert list(by) == ['Звонков', 'входящих звонков', 'исходящих звонков', 'Заполнено карточек', 'Не заполнено',
                        'Доля заполненных', 'Без аккаунта в Тез', 'Разных людей', 'Сохранено позже срока',
                        'Доля позже срока', 'Время на карточку, в среднем', 'Запросов в отделы', 'из них без решения',
                        'Первый ответ отдела, в среднем']
    # Подстроки — с отступом в тексте: отступ ячейки просмотр файлов не рисует.
    assert [label for label, *_rest in rows if label.startswith(report.SUB)] == [
        report.SUB + 'входящих звонков', report.SUB + 'исходящих звонков', report.SUB + 'из них без решения']
    assert by['Звонков'][0] == by['входящих звонков'][0] + by['исходящих звонков'][0] == 10
    assert by['Заполнено карточек'][0] + by['Не заполнено'][0] == by['Звонков'][0]
    assert by['Доля заполненных'][:2] == (0.8, report.PERCENT) and by['Без аккаунта в Тез'][0] == 1
    assert by['Время на карточку, в среднем'][0] == '41 с' and by['Первый ответ отдела, в среднем'][0] == '10 мин'
    assert [label for label, (_value, _format, key) in by.items() if key] == [
        'Заполнено карточек', 'Разных людей', 'Сохранено позже срока', 'Доля позже срока',
        'Время на карточку, в среднем', 'Запросов в отделы', 'из них без решения', 'Первый ответ отдела, в среднем']
    with_chats = [label.strip('\u2003') for label, *_rest in report.summary_rows(
        {'totals': dict(totals, calls=12, chats=2), 'requests': requests})]
    assert with_chats[:4] == ['Обращений', 'входящих звонков', 'исходящих звонков', 'из чатов']
    chat_block = [label.strip('\u2003') for label, *_rest in report.summary_rows(
        {'totals': dict(totals, chats=2), 'requests': requests}, rules.CHANNEL_CHAT)]
    assert chat_block[0] == 'Обращений' and not {'входящих звонков', 'Сохранено позже срока',
                                                 'Время на карточку, в среднем'} & set(chat_block)
    assert [report._duration(value) for value in (None, 45, 127, 600, 754, 3600, 8100, 22512)] == [
        '—', '45 с', '2 мин 7 с', '10 мин', '12 мин', '1 ч', '2 ч 15 мин', '6 ч 15 мин']

TREE = {
    1: {'parent_id': None, 'is_active': True, 'has_children': True},
    2: {'parent_id': 1, 'is_active': True, 'has_children': False},
    3: {'parent_id': 1, 'is_active': False, 'has_children': False},
    4: {'parent_id': None, 'is_active': True, 'has_children': False},
    5: {'parent_id': None, 'is_active': False, 'has_children': False},
}


def test_topics_are_checked_against_the_tree():
    assert rules.normalize_topics([{'category_id': 1, 'subcategory_id': 2}, {'category_id': '4'},
                                   {'category_id': 4, 'subcategory_id': None},
                                   {'category_id': 1, 'subcategory_id': '2'}], TREE) == [(1, 2), (4, None)]
    assert rules.normalize_topics(None, TREE) == []
    for bad in ([{'category_id': 1}],                       # у категории есть подтемы
                [{'category_id': 1, 'subcategory_id': 3}],  # подтема скрыта
                [{'category_id': 4, 'subcategory_id': 2}],  # подтема чужой категории
                [{'category_id': 2}],                       # подтема вместо категории
                [{'category_id': 5}],                       # категория скрыта
                [{'category_id': 99}], [{'category_id': 'x'}], ['Заказы'], [{}]):
        with pytest.raises(ValueError):
            rules.normalize_topics(bad, TREE)
    many = {index: {'parent_id': None, 'is_active': True, 'has_children': False} for index in range(1, 9)}
    with pytest.raises(ValueError):
        rules.normalize_topics([{'category_id': index} for index in range(1, rules.TOPICS_LIMIT + 2)], many)


# Дерево из просьбы владельца (13.11.2026): основная причина → подтема 1-го уровня →
# подтема 2-го уровня. 10 «Запрос» → 11 «Проблема с заказом» → 111, 112; 10 → 12; 20 «Жалоба».
def _deep(**changes):
    tree = {
        10: {'parent_id': None, 'is_active': True, 'has_children': True, 'title': 'Запрос'},
        11: {'parent_id': 10, 'is_active': True, 'has_children': True, 'title': 'Проблема с заказом'},
        111: {'parent_id': 11, 'is_active': True, 'has_children': False, 'title': 'Не может завершить заказ'},
        112: {'parent_id': 11, 'is_active': True, 'has_children': False, 'title': 'Не может отменить заказ'},
        12: {'parent_id': 10, 'is_active': True, 'has_children': False, 'title': 'Вопрос по оплате'},
        20: {'parent_id': None, 'is_active': True, 'has_children': False, 'title': 'Жалоба'},
    }
    for node_id, fields in changes.items():
        tree[int(node_id[1:])].update(fields)
    return tree


def test_tree_paths_and_branches():
    tree = _deep()
    assert rules.category_path(tree, 111) == [10, 11, 111] and rules.category_path(tree, 20) == [20]
    assert rules.category_path(tree, 999) is None
    # Оборванная цепочка и петля — не путь: такую причину выбрать нельзя.
    assert rules.category_path({1: {'parent_id': 2}}, 1) is None
    assert rules.category_path({1: {'parent_id': 2}, 2: {'parent_id': 1}}, 1) is None
    assert rules.category_titles(tree, 111) == ['Запрос', 'Проблема с заказом', 'Не может завершить заказ']
    assert rules.category_titles(tree, 999) == ['Причина 999']
    children = rules.category_children(tree)
    assert sorted(children[None]) == [10, 20] and sorted(children[11]) == [111, 112]
    assert rules.category_subtree(tree, 10) == {10, 11, 111, 112, 12}
    assert rules.category_subtree(tree, 11, children) == {11, 111, 112} and rules.category_subtree(tree, 20) == {20}


def test_topic_is_the_deepest_level_of_its_branch():
    tree = _deep()
    assert rules.normalize_topics([{'category_id': 10, 'subcategory_id': 111}, {'category_id': 10, 'subcategory_id': 12},
                                   {'category_id': 20}], tree) == [(10, 111), (10, 12), (20, None)]
    for bad in ([{'category_id': 10}],                         # у основной причины есть подтемы
                [{'category_id': 10, 'subcategory_id': 11}],   # у подтемы есть свои подтемы
                [{'category_id': 20, 'subcategory_id': 111}],  # подтема из чужой ветки
                [{'category_id': 11, 'subcategory_id': 111}],  # ветка названа не с основной причины
                [{'category_id': 10, 'subcategory_id': 10}]):  # основная причина вместо подтемы
        with pytest.raises(ValueError):
            rules.normalize_topics(bad, tree)
    # Скрыта середина ветки — её подтемы тоже не выбрать.
    with pytest.raises(ValueError):
        rules.normalize_topics([{'category_id': 10, 'subcategory_id': 111}], _deep(n11={'is_active': False}))
    # У причины скрыты все подтемы (has_children считает видимые) — выбирают её саму.
    assert rules.normalize_topics([{'category_id': 10, 'subcategory_id': 11}],
                                  _deep(n11={'has_children': False})) == [(10, 11)]


def test_people_roll_up_the_branch_once():
    tree = _deep()
    people = rules.rollup_people([(111, 'a1'), (112, 'a1'), (112, 'p7'), (12, 'a2'), (20, 'a1')], tree)
    # Человек с двумя подтемами одной ветки считается у причины над ними один раз.
    assert {node: len(group) for node, group in people.items()} == {111: 1, 112: 2, 11: 2, 12: 1, 10: 3, 20: 1}
    assert rules.rollup_people([], tree) == {}
    # Причины нет в справочнике — считается сама по себе, ничего не роняя.
    assert rules.rollup_people([(999, 'a1')], tree) == {999: {'a1'}}


def test_topic_path_text_fits_the_column():
    assert rules.topic_path_text(['Запрос', 'Проблема с заказом', 'Не может завершить заказ']) == \
        'Запрос → Проблема с заказом → Не может завершить заказ'
    assert rules.topic_path_text(['Выплаты']) == 'Выплаты' and rules.topic_path_text([]) == ''
    # Не влезает — уходят верхние уровни: самое точное название в конце пути.
    long = ['А' * 160, 'Б' * 160, 'В' * 160]
    text = rules.topic_path_text(long)
    assert len(text) <= rules.REQUEST_TOPIC_LIMIT and text == '… → ' + 'Б' * 160 + ' → ' + 'В' * 160
    assert rules.topic_path_text(['Г' * 500], limit=40) == 'Г' * 40


def test_drivers_clients_and_third_parties_have_their_own_reasons():
    """Владелец, 13.11.2026: у водителя и клиента — собственная ветка причин, и следом:
    «в ветку Клиент, Водитель нужно добавить 3 лицо»."""
    tree = {
        1: {'parent_id': None, 'is_active': True, 'has_children': True, 'audience': 'driver'},
        2: {'parent_id': 1, 'is_active': True, 'has_children': False, 'audience': 'driver'},
        3: {'parent_id': None, 'is_active': True, 'has_children': False, 'audience': 'client'},
        4: {'parent_id': None, 'is_active': True, 'has_children': False, 'audience': 'third'},
    }
    driver, client, third = [{'category_id': 1, 'subcategory_id': 2}], [{'category_id': 3}], [{'category_id': 4}]
    for_driver, for_client = rules.account_audiences(rules.KIND_DRIVER), rules.account_audiences(rules.KIND_CLIENT)
    assert for_driver == (rules.KIND_DRIVER, rules.AUDIENCE_THIRD) and for_client == (rules.KIND_CLIENT, rules.AUDIENCE_THIRD)
    assert rules.account_audiences(rules.KIND_NONE) is None and rules.account_audiences(None) is None
    assert rules.normalize_topics(driver, tree, audiences=for_driver) == [(1, 2)]
    assert rules.normalize_topics(client, tree, audiences=for_client) == [(3, None)]
    with pytest.raises(ValueError) as error:
        rules.normalize_topics(client, tree, audiences=for_driver)
    assert str(error.value) == 'В карточке выбран водитель — причина из ветки «Клиент» сюда не подходит'
    with pytest.raises(ValueError) as error:
        rules.normalize_topics(driver + client, tree, audiences=for_client)
    assert 'выбран клиент' in str(error.value) and '«Водитель»' in str(error.value)
    # Третье лицо звонит и по чужому аккаунту — его причины подходят карточке с любым аккаунтом.
    assert rules.normalize_topics(driver + third, tree, audiences=for_driver) == [(1, 2), (4, None)]
    assert rules.normalize_topics(third, tree, audiences=for_client) == [(4, None)]
    # Аккаунта нет — кто звонит, называет оператор: подходит любая ветка.
    assert rules.normalize_topics(driver + client + third, tree) == [(1, 2), (3, None), (4, None)]

    # Какие ветки подходят карточке — по выбранному аккаунту; без аккаунта — любые.
    assert rules.card_audiences({'account_id': 7, 'account_kind': 'driver'}) == for_driver
    assert rules.card_audiences({'account_id': 8, 'account_kind': 'client'}) == for_client
    assert rules.card_audiences({'account_id': None, 'account_kind': rules.KIND_NONE}) is None
    assert rules.card_audiences({'account_id': None, 'account_kind': None}) is None and rules.card_audiences({}) is None

    # Аккаунт сменили — остаются причины его ветки и «Третьего лица».
    picked = [{'category_id': 1, 'subcategory_id': 2}, {'category_id': 3, 'subcategory_id': None},
              {'category_id': 4, 'subcategory_id': None}, {'category_id': 99, 'subcategory_id': None}]
    assert rules.topics_of_audiences(picked, tree, for_driver) == [(1, 2), (4, None)]
    assert rules.topics_of_audiences(picked, tree, for_client) == [(3, None), (4, None)]
    assert rules.topics_of_audiences(None, tree, for_client) == []

    assert [rules.normalize_audience(value) for value in ('driver', 'client', 'third')] == list(rules.AUDIENCES)
    assert rules.normalize_audience(None) == rules.KIND_DRIVER and rules.normalize_audience('') == rules.KIND_DRIVER
    for bad in ('none', 'partner', 5):
        with pytest.raises(ValueError):
            rules.normalize_audience(bad)
    assert rules.AUDIENCES == (rules.KIND_DRIVER, rules.KIND_CLIENT, rules.AUDIENCE_THIRD)
    assert [rules.AUDIENCE_LABELS[value] for value in rules.AUDIENCES] == ['Водитель', 'Клиент', 'Третье лицо']


def test_report_reasons_sheet_rows():
    from client_cards import report
    leaf = lambda title, count, **extra: dict({'title': title, 'count': count, 'own': count, 'children': []}, **extra)
    # В отчёте ветки идут вперемешку (по числу карточек) — на листе сначала водители, потом
    # клиенты, потом третьи лица.
    tree = [leaf('Нашёл чужую вещь', 2, audience='third'), leaf('Поездка', 12, audience='client'),
            {'title': 'Запрос', 'audience': 'driver', 'count': 9, 'own': 0, 'children': [
                {'title': 'Проблема с заказом', 'count': 7, 'own': 2,
                 'children': [leaf('Не может завершить заказ', 4), leaf('Не может отменить заказ', 1)]},
                leaf('Вопрос по оплате', 3)]},
            leaf('Жалоба', 1, audience='driver')]
    assert report.reason_rows(tree) == [
        ('Водитель', ['Запрос'], report.ALL_SUBTOPICS, 9),
        ('Водитель', ['Запрос', 'Проблема с заказом'], report.ALL_SUBTOPICS, 7),
        ('Водитель', ['Запрос', 'Проблема с заказом', 'Не может завершить заказ'], None, 4),
        ('Водитель', ['Запрос', 'Проблема с заказом', 'Не может отменить заказ'], None, 1),
        ('Водитель', ['Запрос', 'Проблема с заказом'], report.NO_SUBTOPIC, 2),
        ('Водитель', ['Запрос', 'Вопрос по оплате'], None, 3),
        ('Водитель', ['Жалоба'], None, 1),
        ('Клиент', ['Поездка'], None, 12),
        ('Третье лицо', ['Нашёл чужую вещь'], None, 2)]
    assert report.reason_rows([]) == []
    assert [report.reason_level_title(level) for level in (1, 2, 3)] == [
        'Основная причина', 'Подтема 1-го уровня', 'Подтема 2-го уровня']


# ─── «Темы по городам» и «Список обращений» выгрузки отчёта (18.12.2026) ─────

def _pivot_index():
    """Справочник как у Тез КЦ: у водителя «Консультация» и «Запрос в другие отделы → L2 (ООЗ) → …»,
    «Другое» — в двух ветках; у клиента своя «Консультация»."""
    nodes = {
        1: (None, 'Консультация', 'driver'), 2: (1, 'По приложению', 'driver'), 3: (1, 'По заказу', 'driver'),
        10: (None, 'Запрос в другие отделы', 'driver'), 11: (10, 'L2 (ООЗ)', 'driver'),
        12: (11, 'Акции и цели', 'driver'), 13: (12, 'Заказы не засчитываются в цели', 'driver'),
        14: (12, 'Другое', 'driver'), 15: (11, 'Финансовые запросы', 'driver'), 16: (15, 'Другое', 'driver'),
        20: (None, 'Жалоба', 'driver'),
        30: (None, 'Консультация', 'client'), 31: (30, 'По регистрации', 'client'),
    }
    return {node_id: {'parent_id': parent, 'title': title, 'audience': audience, 'is_active': True}
            for node_id, (parent, title, audience) in nodes.items()}


def test_city_pivot_main_themes_by_city():
    """Блок 1 владельца: основные темы × города по убыванию; обращение с двумя подтемами одной темы —
    в её строке один раз, с двумя темами — в строках обеих, а в итоге города — один раз."""
    index = _pivot_index()
    rows = [
        (2, 101, 'Кызылорда'), (3, 101, 'Кызылорда'),           # две подтемы «Консультации» — одно обращение
        (2, 102, 'Кызылорда'), (2, 103, 'Туркестан'),
        (13, 104, 'Кызылорда'), (20, 104, 'Кызылорда'),          # две основные темы
        (13, 105, 'Туркестан'), (13, 106, ''), (20, 107, rules.NO_ACCOUNT_LABEL),
        (31, 201, 'Арысь'),
        (999, 301, 'Кызылорда'), (None, 302, 'Кызылорда'),      # причины уже нет в справочнике
    ]
    blocks, unknown = rules.city_pivot(rows, index, roots=True)
    assert unknown == 2 and set(blocks) == {'driver', 'client'}
    driver = blocks['driver']
    # Города — по убыванию обращений, «Город не указан» и «Аккаунта нет» — после городов.
    assert driver['cities'] == ['Кызылорда', 'Туркестан', '', rules.NO_ACCOUNT_LABEL]
    assert [(row['title'], row['total'], row['cities']) for row in driver['rows']] == [
        ('Запрос в другие отделы', 3, {'Кызылорда': 1, 'Туркестан': 1, '': 1}),
        ('Консультация', 3, {'Кызылорда': 2, 'Туркестан': 1}),
        ('Жалоба', 2, {'Кызылорда': 1, rules.NO_ACCOUNT_LABEL: 1})]
    assert driver['totals'] == {'Кызылорда': 3, 'Туркестан': 2, '': 1, rules.NO_ACCOUNT_LABEL: 1}
    assert driver['total'] == 7
    assert blocks['client'] == {'cities': ['Арысь'], 'rows': [
        {'id': 30, 'title': 'Консультация', 'cities': {'Арысь': 1}, 'total': 1}], 'totals': {'Арысь': 1}, 'total': 1}
    assert rules.city_pivot([], index, roots=True) == ({}, 0)


def test_city_pivot_request_topics():
    """Блок 2 владельца: тематика запросов — сама выбранная причина; одинаковое название в двух ветках —
    с родителем, чтобы строки не путались."""
    index = _pivot_index()
    rows = [(13, 1, 'Кызылорда'), (13, 2, 'Кызылорда'), (13, 3, 'Туркестан'), (14, 4, 'Кызылорда'),
            (16, 5, 'Туркестан'), (11, 6, 'Кентау')]
    blocks, unknown = rules.city_pivot(rows, index, roots=False)
    assert unknown == 0 and list(blocks) == ['driver']
    assert blocks['driver']['cities'] == ['Кызылорда', 'Туркестан', 'Кентау']
    assert [(row['title'], row['total']) for row in blocks['driver']['rows']] == [
        ('Заказы не засчитываются в цели', 3), ('L2 (ООЗ)', 1), ('Акции и цели → Другое', 1),
        ('Финансовые запросы → Другое', 1)]
    # Запрос — одна причина: сумма строк равна итогу.
    assert sum(row['total'] for row in blocks['driver']['rows']) == blocks['driver']['total'] == 6


def test_scale_color_like_excel_three_color_scale():
    from client_cards import report
    assert report.scale_color(1, 1, 5, 9) == report.SCALE_LOW
    assert report.scale_color(9, 1, 5, 9) == report.SCALE_HIGH
    assert report.scale_color(5, 1, 5, 9) == report.SCALE_MID
    assert report.scale_color(3, 1, 5, 9) == 'B1D580'  # половина пути от зелёного к жёлтому
    assert report.scale_color(7, 1, 5, 9) == 'FCAA78'  # половина пути от жёлтого к красному
    assert report.scale_color(3, 3, 3, 3) is None and report.scale_color(None, 1, 2, 3) is None
    assert report.scale_color(1, 1, 1, 4) == report.SCALE_LOW


def _report_data(done=5):
    totals = {'calls': done + 1, 'done': done, 'pending': 1, 'incoming': done, 'outgoing': 1, 'drivers': done,
              'clients': 0, 'no_account': 0, 'people': done, 'late': 0, 'avg_wrapup_sec': 30, 'chats': 0}
    return {'totals': totals, 'categories': [], 'cities': [], 'days': [], 'operators': [],
            'requests': {'total': 0, 'active': 0, 'avg_first_reply_sec': None}}


def test_report_city_themes_sheet_like_owner_pivot():
    """Лист «Темы по городам · линия» — 1 в 1 как сводная владельца «Типы обращений (водители) за 01.12.2026»:
    жёлтый заголовок блока на всю ширину, голубая шапка и «Общий итог», числа по центру, сетка; «Тематика запросов»
    — сразу под «Основными темами», в цветах шкалы Excel; пояснений текстом нет; канал без обращений — без листа."""
    from openpyxl import load_workbook
    from client_cards import report
    index = _pivot_index()
    themes, _ = rules.city_pivot([(2, 1, 'Кызылорда'), (2, 2, 'Кызылорда'), (13, 3, 'Туркестан'),
                                  (20, 3, 'Туркестан'), (31, 9, 'Арысь')], index, roots=True)
    topics, _ = rules.city_pivot([(13, 1, 'Кызылорда'), (13, 2, 'Кызылорда'), (13, 3, 'Кызылорда'),
                                  (13, 4, 'Туркестан'), (16, 5, 'Туркестан'), (16, 6, rules.NO_ACCOUNT_LABEL)],
                                 index, roots=False)
    pivots = {rules.CHANNEL_LINE: {'themes': themes, 'topics': topics, 'themes_unknown': 0, 'topics_unknown': 2},
              rules.CHANNEL_CHAT: {'themes': {}, 'topics': {}, 'themes_unknown': 0, 'topics_unknown': 0}}
    day = datetime(2026, 12, 1).date()
    book = load_workbook(report.build_workbook(_report_data(), department_name='Тез КЦ', date_from=day, date_to=day,
                                               pivots=pivots, card_list=([], {}, {}, False)))
    line_sheet = 'Темы по городам · линия'
    assert book.sheetnames == [report.SHEET_SUMMARY, report.SHEET_RAW, line_sheet, report.SHEET_REASONS,
                               report.SHEET_CITIES, report.SHEET_DAYS, report.SHEET_OPERATORS, report.SHEET_LIST,
                               report.SHEET_NOTES]
    sheet = book[line_sheet]
    rows = [[cell for cell in row if cell is not None] for row in sheet.iter_rows(values_only=True)]
    assert rows[:11] == [
        ['Основные темы (водители) за 01.12.2026'],
        ['Кызылорда', 'Туркестан', 'Итог'],
        ['Консультация', 2, 2], ['Жалоба', 1, 1], ['Запрос в другие отделы', 1, 1], ['Общий итог', 2, 1, 3],
        # «Тематика запросов» — сразу под «Основными темами», без пустой строки.
        ['Тематика запросов (водители)'],
        ['Кызылорда', 'Туркестан', 'Аккаунта нет', 'Итог'],
        ['Заказы не засчитываются в цели', 3, 1, 4], ['Другое', 1, 1, 2], ['Общий итог', 3, 2, 1, 6]]
    # Ветки — подряд, без пустых строк («убери пробелы между таблицами»).
    assert rows[11] == ['Основные темы (клиенты) за 01.12.2026']
    # Пояснений текстом нет — ни про двойной счёт, ни про причины вне справочника.
    assert not [row for row in rows if row and isinstance(row[0], str) and ('строки обеих' in row[0] or 'Без причины' in row[0])]
    # Вид — как у владельца: заголовок жёлтый на всю ширину блока, шапка и итог — голубые, числа по центру, сетка.
    assert 'A1:D1' in [str(item) for item in sheet.merged_cells.ranges]
    assert sheet['A1'].fill.fgColor.rgb == '00FFFF00' and sheet['A1'].font.bold
    assert sheet['B2'].fill.fgColor.rgb == '00DCE6F1' and sheet['A6'].fill.fgColor.rgb == '00DCE6F1'
    assert sheet['B3'].alignment.horizontal == 'center' and sheet['A3'].alignment.horizontal == 'left'
    assert sheet['C4'].border.left.style == 'thin' and sheet['A2'].value is None
    # Тематика — в цветах шкалы: наибольшее — красный, наименьшее — зелёный; «Итог» не красится.
    assert [sheet.cell(row=9, column=column).fill.fgColor.rgb for column in (2, 3)] == [
        '00' + report.SCALE_HIGH, '00' + report.SCALE_LOW]
    assert sheet.cell(row=9, column=5).fill.fgColor.rgb in ('00000000', None)
    # Без pivots и card_list книга прежняя: старые выгрузки и тесты не меняются.
    plain = load_workbook(report.build_workbook(_report_data(), department_name='Тез КЦ', date_from=day, date_to=day))
    assert not [name for name in plain.sheetnames if name.startswith(report.SHEET_CITY_THEMES)]
    assert report.SHEET_LIST not in plain.sheetnames and report.SHEET_RAW not in plain.sheetnames

def test_channels_from_address():
    assert [rules.normalize_channel(value) for value in ('line', 'CHAT', ' chat ', 'in', '', None)] == [
        'line', 'chat', 'chat', None, None, None]
    assert rules.channel_directions(rules.CHANNEL_LINE) == (rules.DIRECTION_IN, rules.DIRECTION_OUT)
    assert rules.channel_directions(rules.CHANNEL_CHAT) == (rules.DIRECTION_CHAT,)
    assert [rules.AUDIENCE_GROUP_LABELS[key] for key in rules.AUDIENCES] == ['Водители', 'Клиенты', 'Третьи лица']


def _audiences(*rows):
    keys = ('done', 'people', 'late', 'avg_wrapup_sec', 'requests', 'requests_active', 'avg_first_reply_sec')
    return [dict(zip(keys, row), audience=audience) for audience, row in zip(rules.AUDIENCES, rows)]


def test_report_summary_split_by_audience_and_channel():
    """«Сводка» (владелец, 18.12.2026: «читабельным, коротко и понятно, цветокоррекцию исправить») — блоками, как
    его сводные: «Всего · Водители · Клиенты · Третьи лица» у строк заполненных карточек, у остальных — прочерк;
    ниже — такие же блоки линии и чатов, когда за период были оба канала; столбца «Как считается» нет."""
    from openpyxl import load_workbook
    from client_cards import report
    data = _report_data(done=5)
    data['totals'].update(calls=7, done=5, pending=2, chats=2, incoming=4, outgoing=1)
    data['audiences'] = _audiences((4, 3, 1, 90, 2, 1, 600), (1, 1, 0, 30, 0, 0, None), (0, 0, 0, None, 0, 0, None))
    line = _report_data(done=4)
    line['totals'].update(calls=5, done=4, pending=1, chats=0, incoming=4, outgoing=1, late=1)
    line['audiences'] = _audiences((3, 2, 1, 90, 2, 1, 600), (1, 1, 0, 30, 0, 0, None), (0, 0, 0, None, 0, 0, None))
    chat = _report_data(done=1)
    chat['totals'].update(calls=2, done=1, pending=1, chats=2, incoming=0, outgoing=0)
    chat['audiences'] = _audiences((1, 1, 0, None, 0, 0, None), (0, 0, 0, None, 0, 0, None), (0, 0, 0, None, 0, 0, None))
    day = datetime(2026, 12, 1).date()
    book = load_workbook(report.build_workbook(data, department_name='Тез КЦ', date_from=day, date_to=day,
                                               channels={rules.CHANNEL_LINE: line, rules.CHANNEL_CHAT: chat}))
    sheet = book[report.SHEET_SUMMARY]
    rows = [list(row) for row in sheet.iter_rows(values_only=True)]
    assert rows[0][0] == 'Линия и чаты — Тез КЦ за 01.12.2026'
    assert rows[1] == [None, 'Всего', 'Водители', 'Клиенты', 'Третьи лица']
    by = {(row[0] or '').strip('\u2003'): row[1:] for row in rows[2:20] if row[0]}
    assert by['Обращений'][0] == 7 and by['из чатов'][0] == 2
    assert by['Заполнено карточек'] == [5, 4, 1, 0] and by['Не заполнено'] == [2, '—', '—', '—']
    assert by['Разных людей'][1:] == [3, 1, 0] and by['Доля позже срока'][1:] == [0.25, 0.0, '—']
    assert by['Время на карточку, в среднем'][1:] == ['1 мин 30 с', '30 с', '—']
    assert by['Первый ответ отдела, в среднем'][1:] == ['10 мин', '—', '—']
    titles = [row[0] for row in rows]
    line_at, chat_at = titles.index('Линия — звонки'), titles.index('Чаты — переписки')
    # Блоки — подряд, без пустых строк («убери пробелы между таблицами»).
    assert rows[line_at - 1][0] == 'Первый ответ отдела, в среднем' and rows[line_at + 1] == rows[1]
    assert rows[line_at + 2][:2] == ['Звонков', 5] and rows[chat_at + 2][:2] == ['Обращений', 2]
    chat_labels = [(row[0] or '').strip('\u2003') for row in rows[chat_at:]]
    assert 'Заполнено карточек' in chat_labels and not {'входящих звонков', 'Сохранено позже срока'} & set(chat_labels)
    # Вид — как у владельца: жёлтый заголовок, голубая шапка, сетка, числа по центру; пояснений текстом нет.
    assert sheet['A1'].fill.fgColor.rgb == '00FFFF00' and sheet['B2'].fill.fgColor.rgb == '00DCE6F1'
    assert sheet['B3'].alignment.horizontal == 'center' and sheet['C3'].border.top.style == 'thin'
    assert sheet.max_column == 5

    # Один канал за период — один блок: блоки каналов повторили бы его.
    data['totals'].update(chats=0)
    chat['totals'].update(calls=0, done=0, pending=0, chats=0)
    book = load_workbook(report.build_workbook(data, department_name='Тез КЦ', date_from=day, date_to=day,
                                               channels={rules.CHANNEL_LINE: line, rules.CHANNEL_CHAT: chat}))
    titles = [row[0] for row in book[report.SHEET_SUMMARY].iter_rows(values_only=True)]
    assert titles[0] == 'Сводка — Тез КЦ за 01.12.2026' and 'Линия — звонки' not in titles


def test_all_exports_in_owner_colours():
    """«Сделай такую цветокоррекцию во всех досках» (владелец, 18.12.2026): на всех листах всех выгрузок вкладки
    «Отчёт» шапка — голубая DCE6F1 с чёрным жирным текстом, прежней тёмной шапки 1F2937 нет нигде."""
    from openpyxl import load_workbook
    from client_cards import exports, report
    day = datetime(2026, 12, 1).date()
    index = _pivot_index()
    themes, _ = rules.city_pivot([(2, 1, 'Кызылорда')], index, roots=True)
    topics, _ = rules.city_pivot([(13, 1, 'Кызылорда')], index, roots=False)
    data = _report_data()
    data['days'] = [{'date': day, 'calls': 6, 'done': 5}]
    data['operators'] = [{'id': 1, 'name': 'Анна', 'calls': 6, 'done': 5, 'pending': 1, 'late': 0, 'avg_wrapup_sec': 40}]
    data['cities'] = [{'city': 'Кызылорда', 'count': 5}]
    city_table = {'cities': [{'city': 'Кызылорда', 'count': 1}], 'total': 1, 'unknown': 0,
                  'tree': [{'id': 1, 'title': 'Консультация', 'audience': 'driver', 'total': 1, 'cities': {'Кызылорда': 1},
                            'children': []}]}
    books = [
        load_workbook(report.build_workbook(data, department_name='Тез КЦ', date_from=day, date_to=day,
                                            pivots={rules.CHANNEL_LINE: {'themes': themes, 'topics': topics}},
                                            card_list=([], {}, {}, False), reason_phones={})),
        load_workbook(exports.build_registry_workbook([])),
        load_workbook(exports.build_cities_workbook({'cards': city_table, 'requests': city_table}, department_name='Тез КЦ',
                                                    date_from=day, date_to=day)),
        load_workbook(exports.build_corrections_workbook({'operators': [], 'items': [], 'pairs': []},
                                                         department_name='Тез КЦ', date_from=day, date_to=day)),
    ]
    for book in books:
        for sheet in book.worksheets:
            fills = {cell.fill.fgColor.rgb for cells in sheet.iter_rows() for cell in cells
                     if cell.fill is not None and cell.fill.fill_type == 'solid'}
            assert '001F2937' not in fills, sheet.title
            heads = [cell for cells in sheet.iter_rows() for cell in cells
                     if cell.fill is not None and cell.fill.fill_type == 'solid' and cell.fill.fgColor.rgb == '00DCE6F1'
                     and cell.value]
            if sheet.title != report.SHEET_NOTES:
                assert heads and all(cell.font.bold for cell in heads), sheet.title

def test_raw_summary_rows_one_per_reason():
    """«Голая сводка» (владелец, 18.12.2026: «номер телефона, кто обращается, основная причина и т. д., по каждому
    пройтись»): строка на обращение и причину, уровни причины — по колонкам; незаполненная карточка — одной строкой
    без причины, даже если оператор уже что-то отметил; переписка — канал «Чат», входящая."""
    from client_cards import report
    moment = datetime(2026, 12, 18, 9, 41, 27)
    cards = [
        {'created_at': moment, 'phone': '77012345678', 'direction': 'in', 'status': 'done', 'account_id': 5,
         'account_kind': 'driver', 'city': 'Кызылорда', 'operator_name': 'Анна',
         'topics': [{'category_id': 10, 'path': ['Запрос в другие отделы', 'L2 (ООЗ)', 'Акции и цели']},
                    {'category_id': 20, 'path': ['Жалоба']}]},
        {'created_at': moment, 'phone': '77015550000', 'direction': 'chat', 'status': 'done', 'account_id': None,
         'account_kind': 'none', 'city': None, 'operator_name': 'Борис',
         'topics': [{'category_id': 30, 'path': ['Консультация', 'По регистрации']}]},
        {'created_at': moment, 'phone': '77019990011', 'direction': 'out', 'status': 'open', 'account_id': None,
         'account_kind': 'client', 'city': None, 'operator_name': 'Борис',
         'topics': [{'category_id': 30, 'path': ['Консультация']}]},
    ]
    rows = report.raw_rows(cards, {5: {'tez_id': 70001}}, {10: 'driver', 20: 'driver', 30: 'client'})
    assert [(row['values'], row['path']) for row in rows] == [
        (['+7 701 234-56-78', 'Водитель'], ['Запрос в другие отделы', 'L2 (ООЗ)', 'Акции и цели']),
        (['+7 701 234-56-78', 'Водитель'], ['Жалоба']),
        (['+7 701 555-00-00', 'Клиент'], ['Консультация', 'По регистрации']),
        (['+7 701 999-00-11', 'Клиент'], [report.LIST_NOT_DONE])]
    assert rows[0]['tail'][:3] == ['Кызылорда', 'Линия', 'Входящий'] and rows[0]['tail'][5:] == [70001, 'Анна']
    assert rows[2]['tail'][1:3] == ['Чат', 'Входящий'] and rows[2]['tail'][5] == rules.NO_ACCOUNT_LABEL
    assert rows[3]['done'] is False and rows[3]['tail'][2] == 'Исходящий'
    assert rows[0]['tail'][3] == moment.date() and rows[0]['tail'][4].strftime('%H:%M') == '09:41'
    from openpyxl import load_workbook
    day = moment.date()
    book = load_workbook(report.build_workbook(_report_data(), department_name='Тез КЦ', date_from=day, date_to=day,
                                               card_list=(cards, {5: {'tez_id': 70001}},
                                                          {10: 'driver', 20: 'driver', 30: 'client'}, False)))
    assert book.sheetnames[:2] == [report.SHEET_SUMMARY, report.SHEET_RAW]
    sheet = book[report.SHEET_RAW]
    assert [cell.value for cell in sheet[1]] == [
        'Номер телефона', 'Кто обращается', 'Основная причина', 'Подтема 1-го уровня', 'Подтема 2-го уровня',
        'Город', 'Канал', 'Направление', 'Дата', 'Время', 'ID водителя / клиента', 'Оператор']
    assert [cell.value for cell in sheet[2]][:5] == ['+7 701 234-56-78', 'Водитель', 'Запрос в другие отделы', 'L2 (ООЗ)',
                                                     'Акции и цели']
    assert sheet['I2'].number_format == 'dd.mm.yyyy' and sheet['J2'].number_format == 'hh:mm'
    assert sheet['A1'].fill.fgColor.rgb == '00DCE6F1' and sheet.auto_filter.ref == 'A1:L5' and sheet.max_row == 5

def test_reason_phones_text():
    """Номера строки «Причин» (владелец, 18.12.2026: «в листе причины нет номеров»): через запятую, повтор —
    «×2», больше предела — «… и ещё N»."""
    from client_cards import report
    assert report.phones_text(['77012345678', '77019990011', '77012345678']) == '+7 701 234-56-78 ×2, +7 701 999-00-11'
    assert report.phones_text([]) == ''
    many = report.phones_text(['7701%07d' % index for index in range(report.PHONES_LIMIT + 5)])
    assert many.endswith(' … и ещё 5') and many.count('+7') == report.PHONES_LIMIT

def test_report_card_list_rows_have_phone():
    """«Список обращений»: номер телефона у каждого обращения, несколько причин — с новой строки,
    незаполненная карточка и обращение без аккаунта подписаны."""
    from client_cards import report
    moment = datetime(2026, 12, 18, 9, 41, 27)
    cards = [
        {'id': 1, 'created_at': moment, 'phone': '77012345678', 'direction': 'in', 'source': 'card',
         'status': 'done', 'account_id': 5, 'account_kind': 'driver', 'city': 'Кызылорда', 'comment': 'Цель не засчитали',
         'operator_name': 'Анна Оператор',
         'topics': [{'category_id': 10, 'title': 'Запрос в другие отделы', 'sub_title': 'L2 (ООЗ) → Акции и цели'},
                    {'category_id': 20, 'title': 'Жалоба', 'sub_title': None}]},
        {'id': 2, 'created_at': moment, 'phone': '77019990011', 'direction': 'out', 'source': 'card',
         'status': 'done', 'account_id': None, 'account_kind': 'none', 'city': None, 'comment': '',
         'operator_name': 'Борис', 'topics': [{'category_id': 30, 'title': 'Консультация', 'sub_title': 'По регистрации'}]},
        {'id': 3, 'created_at': moment, 'phone': '77015550000', 'direction': 'chat', 'source': 'tez_chat',
         'status': 'open', 'account_id': None, 'account_kind': None, 'city': None, 'comment': '', 'operator_name': 'Борис',
         'topics': []},
    ]
    names = {5: {'tez_id': 70001, 'full_name': 'Иван Водитель', 'kind': 'driver'}}
    audiences = {10: 'driver', 20: 'driver', 30: 'client'}
    rows = report.card_list_rows(cards, names, audiences)
    assert rows[0]['values'][2:] == ['+7 701 234-56-78', 'Входящий', 'Водитель', 70001, 'Иван Водитель', 'Кызылорда',
                                     'Запрос в другие отделы\nЖалоба', 'L2 (ООЗ) → Акции и цели\n—',
                                     'Цель не засчитали', 'Анна Оператор']
    assert rows[0]['values'][0] == moment.date() and rows[0]['values'][1].strftime('%H:%M:%S') == '09:41:00'
    assert rows[1]['values'][2:9] == ['+7 701 999-00-11', 'Исходящий', 'Клиент', rules.NO_ACCOUNT_LABEL, '', '',
                                      'Консультация']
    assert rows[2]['done'] is False and rows[2]['values'][3] == rules.source_label('tez_chat')
    assert rows[2]['values'][8:10] == [report.LIST_NOT_DONE, '']


# ─── Запись разговора ────────────────────────────────────────────────────────

def test_record_exists_only_after_a_finished_talk():
    moment = datetime(2026, 11, 12, 10, 0)
    later = moment + timedelta(minutes=5)
    assert rules.record_problem({'status': 'open', 'created_at': moment}, later) == 'Разговора не было — записи нет'
    assert rules.record_problem({'status': 'void', 'created_at': moment, 'answered_at': moment, 'ended_at': moment},
                                later) == 'Разговора не было — записи нет'
    talking = {'status': 'open', 'created_at': moment, 'answered_at': moment}
    assert rules.record_problem(talking, later) == 'Запись появится, когда звонок закончится'
    for status in ('open', 'done'):
        assert rules.record_problem({'status': status, 'created_at': moment, 'answered_at': moment,
                                     'ended_at': later}, later) is None
    # Телефон не донёс конец звонка: дольше предела разговор идти не может — запись можно искать.
    limit = moment + timedelta(hours=rules.CALL_MAX_HOURS)
    assert rules.call_end(talking, limit) is None and rules.record_problem(talking, limit) is not None
    assert rules.call_end(talking, limit + timedelta(seconds=1)) == limit
    assert rules.record_problem(talking, limit + timedelta(seconds=1)) is None
    assert rules.call_end(dict(talking, ended_at=later), later) == later


def _pbx_call(call_id, number, start, waitsec=10, billsec=120):
    return {'general_call_id': call_id, 'external_number': number, 'start_time': start, 'waitsec': waitsec,
            'billsec': billsec}


def test_card_is_matched_to_the_pbx_call_by_number_and_answer_time():
    # 12.11.2026 10:00:00 по Алматы (UTC+5) — в секундах, которыми считает АТС.
    answered = records.to_unix(datetime(2026, 11, 12, 10, 0, 0))
    assert answered == 1794459600
    find = lambda calls, phone='77012345678': (records.match_call(calls, phone=phone, answered_ts=answered) or {}).get(
        'general_call_id')
    # Ответ у АТС — начало звонка плюс ожидание; код страны АТС и портал пишут по-разному.
    assert find([_pbx_call('a', '87012345678', answered - 40, waitsec=38)]) == 'a'
    assert find([_pbx_call('a', '+7 (701) 234-56-78', answered - 5, waitsec=4)]) == 'a'
    assert find([_pbx_call('a', '7012345678', answered - 5, waitsec=4)]) == 'a'
    # Чужой номер, звонок без разговора, звонок без номера у АТС — не наш.
    assert find([_pbx_call('a', '77019999999', answered - 5)]) is None
    assert find([_pbx_call('a', '77012345678', answered - 5, billsec=0)]) is None
    assert find([_pbx_call('', '77012345678', answered - 5)]) is None
    # Тот же человек звонил оператору дважды за час — берётся разговор, ответ которого ближе.
    earlier = _pbx_call('early', '77012345678', answered - 1800, waitsec=5)
    ours = _pbx_call('ours', '77012345678', answered - 20, waitsec=15)
    later = _pbx_call('late', '77012345678', answered + 200, waitsec=10)
    assert find([earlier, ours, later]) == 'ours' and find([later, earlier]) == 'late'
    # Дальше допуска — уже другой разговор.
    assert find([_pbx_call('far', '77012345678', answered + records.MATCH_WINDOW_SEC + 1, waitsec=0)]) is None
    assert find([_pbx_call('edge', '77012345678', answered - records.MATCH_WINDOW_SEC, waitsec=0)]) == 'edge'
    # Неполный номер и пустой список.
    assert find([_pbx_call('a', '77012345678', answered)], phone='12345') is None
    assert find([]) is None and find(None) is None


class _FakePbxClient:
    def __init__(self, calls=(), link='https://pbx.example/rec.mp3', error=None):
        self.calls, self.link, self.error, self.asked = list(calls), link, error, []

    def list_calls_by_internal_number(self, sip, start_ts, stop_ts, max_wait=None):
        self.asked.append(('list', sip, start_ts, stop_ts, max_wait))
        if self.error:
            raise self.error
        return self.calls

    def get_call_record_url(self, call_id, max_wait=None):
        self.asked.append(('url', call_id, max_wait))
        if self.error:
            raise self.error
        return self.link


def test_binotel_source_finds_the_call_and_gives_the_link():
    from binotel.client import RateLimited
    started, answered, ended = (datetime(2026, 11, 12, 9, 58), datetime(2026, 11, 12, 10, 0),
                                datetime(2026, 11, 12, 10, 4))
    client = _FakePbxClient([_pbx_call(777, '87012345678', records.to_unix(answered) - 30, waitsec=28)])
    source = records.BinotelRecords(lambda: client)
    asked = dict(sip='930', phone='77012345678', started_at=started, answered_at=answered, ended_at=ended)
    assert source.find(**asked) == '777'
    # Окно запроса шире карточки: входящий у АТС начинается раньше — пока стоит в очереди.
    kind, sip, start_ts, stop_ts, max_wait = client.asked[0]
    assert (kind, sip, max_wait) == ('list', '930', records.LOOKUP_MAX_WAIT_SEC)
    assert start_ts == records.to_unix(started) - records.LOOKUP_BEFORE_SEC
    assert stop_ts == records.to_unix(ended) + records.LOOKUP_AFTER_SEC
    assert source.url('777') == 'https://pbx.example/rec.mp3' and client.asked[1] == ('url', '777', records.URL_MAX_WAIT_SEC)
    # АТС звонка не знает; запись ещё не выложена.
    assert records.BinotelRecords(lambda: _FakePbxClient()).find(**asked) is None
    assert records.BinotelRecords(lambda: _FakePbxClient(link=None)).url('777') is None

    # Очередь к АТС занята, АТС не ответила, ключей кабинета нет — понятная ошибка, а не падение.
    for error, code, status in ((RateLimited('too frequent'), 'RECORD_BUSY', 503),
                                (RuntimeError('boom'), 'RECORD_UNAVAILABLE', 502)):
        broken = records.BinotelRecords(lambda error=error: _FakePbxClient(error=error))
        for action in (lambda: broken.find(**asked), lambda: broken.url('777')):
            with pytest.raises(records.RecordError) as caught:
                action()
            assert (caught.value.code, caught.value.status) == (code, status)
    with pytest.raises(records.RecordError) as caught:
        records.BinotelRecords(lambda: None).url('777')
    assert (caught.value.code, caught.value.status) == ('RECORD_UNAVAILABLE', 503)
    # Записи подключены отделу с кодом tez (Binotel его кабинета).
    assert list(records.default_sources()) == ['tez']


# ─── Настройки ───────────────────────────────────────────────────────────────

def test_settings_are_clamped():
    assert rules.normalize_alerts(None) == rules.ALERT_DEFAULTS
    assert rules.normalize_alerts({'enabled': False, 'window_min': 5, 'min_count': 0, 'factor': 99,
                                   'cooldown_min': 'x', 'daily_limit': 100}) == {
        'enabled': False, 'window_min': 15, 'min_count': 2, 'factor': 10.0, 'cooldown_min': 120,
        'daily_limit': 24}
    assert rules.normalize_alerts({'factor': float('nan')})['factor'] == 2.0
    assert rules.normalize_wrapup(None) == rules.WRAPUP_DEFAULT_SEC
    assert rules.normalize_wrapup(0) == 0 and rules.normalize_wrapup(-5) == 0
    assert rules.normalize_wrapup(10 ** 6) == rules.WRAPUP_MAX_SEC and rules.normalize_wrapup('90') == 90


# ─── Алерты ──────────────────────────────────────────────────────────────────

SETTINGS = rules.normalize_alerts(None)


def _decide(count, baseline=0, last=None, sent_today=0, now=NOW, settings=SETTINGS):
    return rules.alert_decision(count=count, baseline=baseline, last=last, sent_today=sent_today,
                                now=now, settings=settings)


def test_threshold_needs_both_floor_and_growth():
    assert rules.alert_threshold(0, SETTINGS) == 5       # обычного нет — только нижняя планка
    assert rules.alert_threshold(1, SETTINGS) == 5
    assert rules.alert_threshold(3, SETTINGS) == 6       # вдвое больше обычного
    assert rules.alert_threshold(6.2, SETTINGS) == 13
    assert _decide(4) is None and _decide(5) == {'kind': rules.ALERT_NEW, 'threshold': 5}
    assert _decide(11, baseline=6) is None and _decide(12, baseline=6)['kind'] == rules.ALERT_NEW


def test_alert_is_not_repeated_without_a_reason():
    last = {'at': NOW - timedelta(minutes=10), 'count': 5}
    assert _decide(5, last=last) is None and _decide(7, last=last) is None
    # Стало заметно больше, но прошло мало времени — молчим; прошло полчаса — пишем.
    assert _decide(9, last=last) is None
    half_hour = {'at': NOW - timedelta(minutes=30), 'count': 5}
    assert _decide(7, last=half_hour) is None
    assert _decide(8, last=half_hour) == {'kind': rules.ALERT_GROWING, 'threshold': 5}
    # Большую волну «плюс три» не раскачивает: нужно в полтора раза.
    big = {'at': NOW - timedelta(minutes=40), 'count': 20}
    assert _decide(25, last=big) is None and _decide(30, last=big)['kind'] == rules.ALERT_GROWING
    # Пауза вышла, а рост держится — напоминание; после двух пауз тишины — новая волна.
    assert _decide(6, last={'at': NOW - timedelta(minutes=121), 'count': 5})['kind'] == rules.ALERT_STILL
    assert _decide(6, last={'at': NOW - timedelta(minutes=250), 'count': 5})['kind'] == rules.ALERT_NEW
    # Ниже порога — тишина всегда; дневной предел; выключено.
    assert _decide(4, last={'at': NOW - timedelta(days=1), 'count': 9}) is None
    assert _decide(50, sent_today=4) is None and _decide(50, sent_today=3) is not None
    assert _decide(50, settings=dict(SETTINGS, enabled=False)) is None


def _node(node_id, parent_id, count, baseline=0, last=None, sent_today=0):
    return {'id': node_id, 'parent_id': parent_id, 'count': count, 'baseline': baseline, 'last': last,
            'sent_today': sent_today}


def test_one_wave_is_one_line_in_one_message():
    # Волна по подтеме поднимает и категорию — в сообщение идёт подтема.
    picked = rules.pick_alerts([_node(1, None, 6), _node(11, 1, 6)], now=NOW, settings=SETTINGS)
    assert [(item['id'], item['kind']) for item in picked] == [(11, rules.ALERT_NEW)]
    # Рост размазан по подтемам: ни одна порога не взяла, категория взяла.
    picked = rules.pick_alerts([_node(1, None, 6), _node(11, 1, 3), _node(12, 1, 3)], now=NOW, settings=SETTINGS)
    assert [item['id'] for item in picked] == [1]
    # По подтеме идёт пауза — категория молчит тоже: это всё та же волна.
    recent = {'at': NOW - timedelta(minutes=20), 'count': 5}
    assert rules.pick_alerts([_node(1, None, 7), _node(11, 1, 6, last=recent)], now=NOW, settings=SETTINGS) == []
    # Две разные причины — обе в одном заходе, подтемы первыми.
    picked = rules.pick_alerts([_node(2, None, 9), _node(1, None, 6), _node(11, 1, 6)], now=NOW, settings=SETTINGS)
    assert [item['id'] for item in picked] == [11, 2]
    assert rules.pick_alerts([], now=NOW, settings=SETTINGS) == []


def test_wave_is_reported_at_its_deepest_level():
    """Дерево причин любой глубины: о волне пишем один раз — о самом глубоком её уровне."""
    def node(node_id, ancestors, count, **extra):
        return dict(_node(node_id, ancestors[0] if ancestors else None, count, **extra), ancestors=ancestors)

    # Волна по подтеме 2-го уровня поднимает и подтему над ней, и основную причину.
    picked = rules.pick_alerts([node(10, [], 6), node(11, [10], 6), node(111, [11, 10], 6)], now=NOW, settings=SETTINGS)
    assert [item['id'] for item in picked] == [111]
    # Рост размазан по подтемам 2-го уровня — пишем о причине над ними, но не об основной.
    picked = rules.pick_alerts([node(10, [], 6), node(11, [10], 6), node(111, [11, 10], 3), node(112, [11, 10], 3)],
                               now=NOW, settings=SETTINGS)
    assert [item['id'] for item in picked] == [11]
    # Рост размазан по двум веткам — только основная причина.
    picked = rules.pick_alerts([node(10, [], 6), node(11, [10], 3), node(111, [11, 10], 3), node(12, [10], 3)],
                               now=NOW, settings=SETTINGS)
    assert [item['id'] for item in picked] == [10]
    # По подтеме 2-го уровня идёт пауза — молчит вся цепочка над ней.
    recent = {'at': NOW - timedelta(minutes=20), 'count': 5}
    assert rules.pick_alerts([node(10, [], 7), node(11, [10], 7), node(111, [11, 10], 6, last=recent)],
                             now=NOW, settings=SETTINGS) == []
    # Соседняя ветка от этой паузы не зависит; самые глубокие — первыми.
    picked = rules.pick_alerts([node(20, [], 9), node(10, [], 7), node(11, [10], 7),
                                node(111, [11, 10], 6, last=recent), node(21, [20], 9)], now=NOW, settings=SETTINGS)
    assert [item['id'] for item in picked] == [21]


# ─── Права ───────────────────────────────────────────────────────────────────

TEZ, OP = 560, 367


def _ctx(user_id, role, department_id, *, headed=(), groups=(), status='working', departments=None):
    return {'user_id': user_id, 'name': 'Имя %s' % user_id, 'role': role, 'status': status,
            'department_id': department_id, 'headed_ids': list(headed), 'group_ids': list(groups),
            'departments': ({TEZ: {'enabled': True, 'group_ids': [34], 'code': 'tez'}}
                            if departments is None else departments)}


def test_who_runs_the_section_and_who_gets_the_card():
    operator = _ctx(30, 'operator', TEZ, groups=[34])
    seller = _ctx(40, 'operator', TEZ, groups=[35])
    head = _ctx(300, 'admin', TEZ, headed=[TEZ])
    supervisor = _ctx(3, 'sv', TEZ)
    super_admin = _ctx(1, 'super_admin', None)
    plain_admin = _ctx(2, 'admin', None)
    foreign_head = _ctx(9, 'admin', OP, headed=[OP])
    assert access.phone_card_enabled(operator) and not access.phone_card_enabled(seller)
    assert access.can_open_section(operator) and not access.can_open_section(seller)
    assert access.managed_department_ids(operator) == [] and access.section_department_ids(operator) == [TEZ]
    for manager in (head, supervisor, super_admin, plain_admin):
        assert access.managed_department_ids(manager) == [TEZ] and access.can_open_section(manager)
    # Назначение главой заменяет роль: админ-глава — не администратор компании.
    assert not access.is_global_admin(head) and access.is_global_admin(plain_admin)
    assert access.managed_department_ids(foreign_head) == [] and not access.can_open_section(foreign_head)
    # Руководитель проверяет карточку на себе, не числясь в группе линии; чужой админ — нет.
    assert access.phone_card_enabled(head) and access.phone_card_enabled(supervisor)
    assert not access.phone_card_enabled(super_admin)
    fired = _ctx(31, 'operator', TEZ, groups=[34], status='fired')
    assert not access.can_open_section(fired) and not access.phone_card_enabled(fired)


def test_chat_card_is_also_for_super_admins_and_the_head():
    """Карточка «Чатов Тез» — карточка отдела переписки (Тез КЦ), а не отдела, где человек числится
    (владелец, 18.12.2026: «открыть доступ к карточкам для суперадминов и Главы отдела»)."""
    operator = _ctx(30, 'operator', TEZ, groups=[34])
    seller = _ctx(40, 'operator', TEZ, groups=[35])
    head = _ctx(300, 'admin', TEZ, headed=[TEZ])
    head_elsewhere = _ctx(301, 'admin', OP, headed=[TEZ])
    supervisor = _ctx(3, 'sv', TEZ)
    super_admin = _ctx(1, 'super_admin', 7)
    plain_admin = _ctx(2, 'admin', 7)
    foreign_head = _ctx(9, 'admin', OP, headed=[OP])
    assert access.chat_department_id(super_admin) == TEZ
    for allowed in (operator, head, head_elsewhere, supervisor, super_admin):
        assert access.chat_card_enabled(allowed, TEZ), allowed['user_id']
    # Телефон супер-админу карточку по-прежнему не открывает: линии у него нет.
    assert not access.phone_card_enabled(super_admin)
    for refused in (seller, plain_admin, foreign_head, _ctx(1, 'super_admin', 7, status='fired')):
        assert not access.chat_card_enabled(refused, TEZ), refused['user_id']
    # Отдел не выдан разделу или карточка ему выключена — никому, супер-админу тоже.
    assert access.chat_department_id(_ctx(1, 'super_admin', 7, departments={})) is None
    assert not access.chat_card_enabled(super_admin, None)
    off = {TEZ: {'enabled': False, 'group_ids': [34], 'code': 'tez'}}
    assert not access.chat_card_enabled(_ctx(1, 'super_admin', 7, departments=off), TEZ)
    assert not access.chat_card_enabled(_ctx(300, 'admin', TEZ, headed=[TEZ], departments=off), TEZ)


def test_groups_empty_means_the_whole_department_and_disabled_means_nobody():
    whole = {TEZ: {'enabled': True, 'group_ids': []}}
    assert access.phone_card_enabled(_ctx(40, 'operator', TEZ, groups=[35], departments=whole))
    off = {TEZ: {'enabled': False, 'group_ids': []}}
    operator = _ctx(30, 'operator', TEZ, groups=[34], departments=off)
    assert not access.phone_card_enabled(operator) and not access.can_open_section(operator)
    # Руководителю раздел открыт и выключенным — ему заводить причины до включения.
    assert access.can_open_section(_ctx(300, 'admin', TEZ, headed=[TEZ], departments=off))
    assert not access.can_open_section(_ctx(30, 'operator', TEZ, departments={}))
    assert access.managed_department_ids(_ctx(1, 'super_admin', None, departments={})) == []


def test_cards_and_requests_visibility():
    anna = _ctx(30, 'operator', TEZ, groups=[34])
    boris = _ctx(31, 'operator', TEZ, groups=[34])
    head = _ctx(300, 'admin', TEZ, headed=[TEZ])
    outsider = _ctx(50, 'operator', OP, departments={TEZ: {'enabled': True, 'group_ids': []},
                                                     OP: {'enabled': True, 'group_ids': []}})
    card = {'operator_id': 30, 'department_id': TEZ}
    assert access.can_edit_card(anna, card) and access.can_edit_card(head, card)
    assert access.can_view_card(boris, card) and not access.can_edit_card(boris, card)
    assert not access.can_view_card(outsider, card)
    request = {'created_by': 30, 'department_id': TEZ, 'stage': 'new'}
    assert access.can_view_request(anna, request) and access.can_act_on_request(head, request)
    assert not access.can_view_request(outsider, request)
    # IC-370, п. 10: клиента ведёт вся линия — открытый запрос коллеги по тому же человеку оператор
    # видит и дополняет; закрытый — только видит. Оператор без карточки (продажи) — нет.
    assert access.can_view_request(boris, request) and access.can_act_on_request(boris, request)
    closed = dict(request, stage='resolved')
    assert access.can_view_request(boris, closed) and not access.can_act_on_request(boris, closed)
    seller = _ctx(40, 'operator', TEZ, groups=[35])
    assert not access.can_view_request(seller, request)
    # По доске запрос двигает руководитель; автор-оператор следит за стадией, но не переносит.
    assert access.can_move_request(head, request) and not access.can_move_request(anna, request)
    assert not access.can_move_request(boris, request)
    manual = {'origin': 'manual', 'created_by': 30}
    assert access.can_unlink(anna, manual, TEZ) and access.can_unlink(head, manual, TEZ)
    assert not access.can_unlink(boris, manual, TEZ)
    assert not access.can_unlink(head, {'origin': 'tez', 'created_by': 30}, TEZ)
    assert access.capabilities(head) == {'manage': True, 'managed_department_ids': [TEZ],
                                         'settings_department_ids': [TEZ], 'category_department_ids': [TEZ],
                                         'board_department_ids': [],
                                         'card': True, 'card_department_id': TEZ, 'global_admin': False,
                                         'queue_ids': [], 'lead_queue_ids': []}


OOZ = 2008  # отдел обработки запросов


def test_board_worker_runs_the_tez_board_and_nothing_else():
    """Владелец, 19.11.2026: главе отдела обработки запросов открыть раздел — доску «Запросы»
    Тез КЦ. Выдано учётке поимённо: тот же профиль с другим id закрыт."""
    assert access.BOARD_USER_IDS == {'tez': (476, 523, 619, 620)}
    boarder = _ctx(476, 'admin', OOZ, headed=[OOZ])
    stranger = _ctx(477, 'admin', OOZ, headed=[OOZ])
    request = {'created_by': 30, 'department_id': TEZ}
    assert access.board_department_ids(boarder) == [TEZ] and access.can_open_section(boarder)
    assert access.section_department_ids(boarder) == [TEZ]
    assert access.works_board(boarder, TEZ) and access.can_view_request(boarder, request)
    assert access.can_act_on_request(boarder, request) and access.can_move_request(boarder, request)
    # Остальное в разделе — не его: настройки, отчёт, все обращения, карточка в телефоне.
    assert not access.can_manage(boarder, TEZ) and not access.sees_all(boarder, TEZ)
    assert not access.has_journal(boarder, TEZ) and not access.phone_card_enabled(boarder)
    assert not access.can_view_card(boarder, {'operator_id': 30, 'department_id': TEZ})
    assert access.capabilities(boarder)['board_department_ids'] == [TEZ]
    assert not access.can_open_section(stranger) and not access.can_view_request(stranger, request)
    # Уволен — закрыто; доски отдела, которому раздел не выдан, нет.
    assert not access.can_open_section(_ctx(476, 'admin', OOZ, status='fired'))
    assert access.board_department_ids(_ctx(476, 'admin', OOZ, departments={})) == []
    assert not access.works_board(boarder, None)
    # Код отдела — не id: у копии базы id другой, допуск тот же.
    other_copy = _ctx(476, 'admin', OOZ, departments={999: {'enabled': False, 'group_ids': [], 'code': 'TEZ'}})
    assert access.board_department_ids(other_copy) == [999]


def test_ooz_operators_run_the_tez_board_like_their_head():
    """Владелец, 17.12.2026: трём сотрудникам ООЗ открыть «Запросы КЦ». Они рядовые операторы
    отдела без карточки в телефоне, и доска Тез КЦ у них такая же, как у главы ООЗ. Коллега из
    той же группы ООЗ без своего id раздел не получает."""
    request = {'created_by': 30, 'department_id': TEZ}
    for user_id in (523, 619, 620):
        worker = _ctx(user_id, 'operator', OOZ, groups=[40])
        assert access.can_open_section(worker) and access.board_department_ids(worker) == [TEZ]
        assert access.section_department_ids(worker) == [TEZ]
        assert access.can_view_request(worker, request) and access.can_act_on_request(worker, request)
        assert access.can_move_request(worker, request)
        assert not access.can_manage(worker, TEZ) and not access.has_journal(worker, TEZ)
        assert not access.phone_card_enabled(worker) and not access.is_global_admin(worker)
        assert not access.can_view_card(worker, {'operator_id': 30, 'department_id': TEZ})
        # Причины отдела ООЗ правит вся (владелец, 17.12.2026) — и рядовые.
        assert access.capabilities(worker) == {'manage': False, 'managed_department_ids': [],
                                               'settings_department_ids': [], 'category_department_ids': [TEZ],
                                               'board_department_ids': [TEZ], 'card': False,
                                               'card_department_id': None, 'global_admin': False,
                                               'queue_ids': [], 'lead_queue_ids': []}
        assert not access.can_open_section(_ctx(user_id, 'operator', OOZ, groups=[40], status='fired'))
    colleague = _ctx(524, 'operator', OOZ, groups=[40])
    assert not access.can_open_section(colleague) and not access.can_view_request(colleague, request)


def test_settings_editor_edits_the_tez_settings_but_is_not_a_manager(monkeypatch):
    """Владелец, 17.12.2026: главе ООЗ — правка всей вкладки «Настройки» Тез КЦ (карточка в
    телефоне, причины, адресаты, алерты). «Отчёт» и «Обращения» отдела это право не открывает.
    Выдано учётке: тот же профиль с другим id и сотрудники ООЗ настроек не правят."""
    assert access.SETTINGS_USER_IDS == {'tez': (476,)}
    dana = _ctx(476, 'admin', OOZ, headed=[OOZ])
    assert access.settings_department_ids(dana) == [TEZ] and access.can_edit_settings(dana, TEZ)
    assert access.can_open_section(dana) and access.section_department_ids(dana) == [TEZ]
    assert not access.can_manage(dana, TEZ) and not access.sees_all(dana, TEZ)
    assert not access.has_journal(dana, TEZ) and access.managed_department_ids(dana) == []
    assert access.capabilities(dana)['settings_department_ids'] == [TEZ]
    assert not access.can_edit_settings(dana, None) and not access.can_edit_settings(dana, OP)
    # Руководителю отдела настройки — по должности, без списка.
    head = _ctx(300, 'admin', TEZ, headed=[TEZ])
    assert access.can_edit_settings(head, TEZ) and access.settings_department_ids(head) == [TEZ]
    for other in (_ctx(477, 'admin', OOZ, headed=[OOZ]), _ctx(523, 'operator', OOZ, groups=[40]),
                  _ctx(30, 'operator', TEZ, groups=[34])):
        assert not access.can_edit_settings(other, TEZ) and access.settings_department_ids(other) == []
    assert access.settings_department_ids(_ctx(476, 'admin', OOZ, status='fired')) == []
    other_copy = _ctx(476, 'admin', OOZ, headed=[OOZ],
                      departments={999: {'enabled': False, 'group_ids': [], 'code': 'TEZ'}})
    assert access.settings_department_ids(other_copy) == [999] and not access.can_manage(other_copy, 999)
    # Одни настройки, без доски, тоже открывают раздел: его настраивают и до включения.
    monkeypatch.setattr(access, 'BOARD_USER_IDS', {})
    only_settings = _ctx(476, 'admin', OOZ, headed=[OOZ],
                         departments={TEZ: {'enabled': False, 'group_ids': [], 'code': 'tez'}})
    assert access.board_department_ids(only_settings) == [] and not access.works_board(only_settings, TEZ)
    assert access.can_open_section(only_settings) and access.section_department_ids(only_settings) == [TEZ]


def test_journal_tab_is_for_managers_and_card_operators():
    anna = _ctx(30, 'operator', TEZ, groups=[34])
    head = _ctx(300, 'admin', TEZ, headed=[TEZ])
    seller = _ctx(40, 'operator', TEZ, groups=[35])
    assert access.has_journal(anna, TEZ) and access.has_journal(head, TEZ)
    assert not access.has_journal(seller, TEZ) and not access.has_journal(anna, OP)


# ─── Telegram ────────────────────────────────────────────────────────────────

def test_request_message_names_the_person_and_keeps_the_tail():
    text = telegram.build_request_message(
        request_id=15, destination_title='Финансы', body='Не пришла <выплата> за 10.11',
        account={'kind': 'driver', 'tez_id': 12345, 'full_name': 'Иванов  Иван', 'city': 'Алматы'},
        phone='77012345678', topic_title='Выплаты → Не пришла выплата', author_name='Анна Оператор',
        mentions=[{'username': '@fin_lead'}, {'username': 'fin_lead'}])
    lines = text.split('\n')
    assert lines[0] == '📨 <b>Выплаты → Не пришла выплата</b>'
    assert 'Запрос №15</a> · Финансы' in lines[1] and 'view=client_cards&amp;cc_request=15' in lines[1]
    assert ('<b>Водитель:</b> Иванов Иван · <a href="https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A12345'
            '&amp;view=overview">ID 12345</a> · Алматы') in text
    assert '<b>Телефон:</b> +7 701 234-56-78' in text
    assert 'Не пришла &lt;выплата&gt; за 10.11' in text
    assert lines[-2] == '🙍 <b>Оператор:</b> Анна Оператор'
    assert lines[-1] == '👥 <b>Ответственные:</b> @fin_lead'
    # Строки-инструкции «ответьте на это сообщение» нет — как у «Обращений».
    assert 'ответьте' not in text.lower()
    # Длинный текст режется, а оператор и теги остаются.
    long = telegram.build_request_message(request_id=1, destination_title='Отдел', body='я' * 5000,
                                          author_name='Анна', mentions=[{'username': 'lead'}])
    assert len(long) <= telegram.MESSAGE_LIMIT and long.endswith('@lead') and 'Анна' in long
    bare = telegram.build_request_message(request_id=2, destination_title='Отдел', body='Текст')
    assert bare.startswith('📨 ') and 'Запрос №2' in bare and 'Оператор' not in bare


def test_reply_and_status_texts():
    reply = telegram.build_reply_message(request_id=15, author_name='Анна', body='Уточнение <1>')
    assert reply.startswith('💬 <b>Уточнение по запросу №15</b>') and 'Уточнение &lt;1&gt;' in reply
    assert telegram.build_stage_notice(request_id=15, stage='resolved', actor_name='Анна') == \
        '✅ Запрос №15 — Решён (Анна)'
    assert telegram.build_stage_notice(request_id=15, stage='failed') == '⛔ Запрос №15 — Отменён'
    assert telegram.build_stage_notice(request_id=15, stage='resolved', actor_name='<b>') == \
        '✅ Запрос №15 — Решён (&lt;b&gt;)'


# ─── Доска «Запросы» ─────────────────────────────────────────────────────────

def test_board_columns_are_the_tz_statuses_in_order():
    """Стадии — колонки доски Битрикс24 (владелец, 19.11.2026), а подписи по умолчанию — основные
    статусы ТЗ IC-370 (владелец, 17.12.2026: «нужно сделать всё по ТЗ»). Промежуточные стадии
    Битрикс24 остались: отдел скрывает их у себя (по умолчанию скрыты) или возвращает."""
    assert [item['label'] for item in rules.request_stages()] == [
        'Новый', 'В работе', 'Требуется информация', 'Передано разработчикам',
        'Передано аналитикам', 'Передано в 2ГИС', 'Отменён', 'Решён']
    assert [item['value'] for item in rules.request_stages()] == list(rules.REQUEST_STAGES)
    # Код стадии влезает в столбец client_card_requests.stage VARCHAR(16).
    assert max(len(stage) for stage in rules.REQUEST_STAGES) <= 16
    assert rules.REQUEST_STAGES_CLOSED == ('failed', 'resolved')
    assert set(rules.REQUEST_STAGES_NOTIFY_AUTHOR) == {'needs_info', 'failed', 'resolved'}


def test_status_follows_the_stage():
    assert rules.request_status_for_stage('resolved') == rules.REQUEST_RESOLVED
    assert rules.request_status_for_stage('failed', answered=True) == rules.REQUEST_CANCELLED
    assert rules.request_status_for_stage('developers', answered=True) == rules.REQUEST_ANSWERED
    assert rules.request_status_for_stage('new') == rules.REQUEST_OPEN
    assert rules.closed_status_for_stage('in_work') is None
    assert rules.closed_status_for_stage('resolved') == rules.REQUEST_RESOLVED
    assert rules.stage_label('two_gis') == 'Передано в 2ГИС' and rules.stage_label(None) == ''


def test_alert_message_is_one_message_for_all_reasons():
    text = telegram.build_alert_message(department_name='Тез КЦ', window_min=60, items=[
        {'kind': rules.ALERT_NEW, 'title': 'Не приходят заказы', 'parent_title': 'Заказы', 'count': 12,
         'baseline': 3.2, 'cities': [{'city': 'Алматы', 'count': 8}, {'city': None, 'count': 4}], 'subtopics': []},
        {'kind': rules.ALERT_NEW, 'title': 'Выплаты', 'parent_title': None, 'count': 21, 'baseline': 0,
         'cities': [], 'subtopics': [{'title': 'Не пришла выплата', 'count': 15}]}])
    assert text.startswith('⚠️ <b>Рост обращений</b> · Тез КЦ')
    assert '<b>Заказы → Не приходят заказы</b>\n12 человек за последний час, обычно около 3' in text
    assert 'Города: Алматы — 8' in text and 'None' not in text
    assert '<b>Выплаты</b>\n21 человек за последний час, обычно таких обращений нет' in text
    assert 'Подтемы: Не пришла выплата — 15' in text
    assert 'view=client_cards&amp;cc_tab=report' in text
    growing = telegram.build_alert_message(department_name=None, window_min=90, items=[
        {'kind': rules.ALERT_GROWING, 'title': 'Причина', 'parent_title': None, 'count': 2, 'baseline': 1,
         'cities': [], 'subtopics': []}])
    assert growing.startswith('⚠️ <b>Обращений становится больше</b>')
    assert '2 человека за последние 90 мин, обычно около одного' in growing
    assert telegram._window_text(180) == 'за последние 3 ч'


# ─── Файлы и транспорт ───────────────────────────────────────────────────────

def test_file_kind_and_names():
    assert files.file_kind('Скрин.PNG', None) == files.KIND_PHOTO
    assert files.file_kind('запись', 'video/mp4') == files.KIND_VIDEO
    assert files.file_kind('экран.MOV', '') == files.KIND_VIDEO
    assert files.file_kind('акт.pdf', 'application/pdf') == files.KIND_DOCUMENT
    assert files.safe_name('C:\\Users\\op\\Скрин "экрана".png') == 'Скрин экрана.png'
    assert files.safe_name('../../etc/passwd') == 'passwd' and files.safe_name('') == 'file'
    assert files.is_stored('gs://bucket/path') and not files.is_stored('AgACAgIAAxkBAAI')


def test_telegram_error_carries_the_new_chat_id():
    error = transport._failure({'ok': False, 'description': 'Bad Request: group chat was upgraded',
                                'parameters': {'migrate_to_chat_id': -1003936452440}}, 400)
    assert str(error) == 'Bad Request: group chat was upgraded' and error.migrate_to == -1003936452440
    plain = transport._failure({'ok': False, 'description': 'Forbidden: bot was kicked'}, 403)
    assert plain.migrate_to is None and 'kicked' in plain
    assert transport._failure(None, 502) == 'HTTP 502'
    assert transport.result_file_id({'photo': [{'file_id': 'small'}, {'file_id': 'big'}]}) == 'big'
    assert transport.result_file_id({'video': {'file_id': 'v1'}}) == 'v1'
    assert transport.result_file_id({}) is None


# ─── TEZ APP ─────────────────────────────────────────────────────────────────

class _Response:
    def __init__(self, status_code, payload=None, text=''):
        self.status_code, self._payload, self.text = status_code, payload, text

    def json(self):
        if self._payload is None:
            raise ValueError('not json')
        return self._payload


class _Session:
    def __init__(self, *responses):
        self.responses, self.requests = list(responses), []

    def post(self, url, data=None, headers=None, timeout=None):
        self.requests.append({'url': url, 'data': data, 'headers': headers, 'timeout': timeout})
        reply = self.responses.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def _config(**extra):
    config = {'enabled': True, 'base_url': 'https://api.tezapp.org', 'path': '/accounts/lookup',
              'token': 'test-token', 'admin_url': 'https://tez-admin.tezapp.org'}
    config.update(extra)
    return config


ROW = {'type': 'driver', 'id': 12345, 'full_name': ' Иванов Иван ', 'phone': '+7 701 234 56 78', 'city': 'Алматы',
       'status': 'verified', 'status_text': 'Проверен', 'registered_at': '2026-11-05T09:03:11+00:00',
       'last_order_at': None, 'deleted_at': None, 'matched_by': 'phone',
       'car': 'Chevrolet Cobalt', 'empty': ''}
# Удалённый аккаунт и водитель, сменивший номер, — как их описал TEZ APP (TT-2989).
DELETED_ROW = {'type': 'driver', 'id': 11111, 'full_name': 'Иванов Иван', 'phone': '+77012345678', 'city': None,
               'status': 'deleted', 'status_text': 'Удалён', 'registered_at': '2025-01-10T10:00:00+05:00',
               'last_order_at': '2025-06-01T18:41:00.250000+05:00', 'deleted_at': '2026-10-01T12:00:00+05:00',
               'matched_by': 'phone'}
MOVED_ROW = {'type': 'driver', 'id': 22222, 'full_name': 'Петров Пётр', 'phone': '+77059998877', 'city': 'Астана',
             'status': 'blocked', 'status_text': 'Заблокирован', 'registered_at': None, 'last_order_at': None,
             'deleted_at': None, 'matched_by': 'previous_phone'}


def test_account_row_is_parsed_into_our_shape():
    account = tez.parse_account(ROW)
    assert (account['kind'], account['tez_id'], account['full_name'], account['phone'], account['city']) == (
        'driver', 12345, 'Иванов Иван', '77012345678', 'Алматы')
    # Время TEZ APP — в наше наивное время Алматы.
    assert account['registered_at'] == datetime(2026, 11, 5, 14, 3, 11) and account['last_order_at'] is None
    # Код статуса — для логики, подпись — оператору; оба хранятся своими полями, а не в details.
    assert (account['status'], account['status_text'], account['deleted_at'], account['matched_by']) == (
        'verified', 'Проверен', None, tez.MATCHED_PHONE)
    assert account['details'] == {'car': 'Chevrolet Cobalt'}
    assert tez.parse_account({'type': 'clients', 'id': '67890'})['kind'] == 'client'
    for bad in (None, {}, {'type': 'driver'}, {'type': 'park', 'id': 1}, {'type': 'driver', 'id': 'x'},
                {'type': 'driver', 'id': 0}):
        assert tez.parse_account(bad) is None


def test_deleted_and_moved_accounts_keep_what_tez_says():
    deleted = tez.parse_account(DELETED_ROW)
    assert (deleted['status'], deleted['deleted_at']) == ('deleted', datetime(2026, 10, 1, 12, 0))
    assert deleted['last_order_at'] == datetime(2025, 6, 1, 18, 41, 0, 250000) and deleted['details'] == {}
    # Сменил номер: в phone — нынешний номер из профиля, а не тот, по которому искали.
    moved = tez.parse_account(MOVED_ROW)
    assert (moved['phone'], moved['matched_by'], moved['status_text']) == (
        '77059998877', tez.MATCHED_PREVIOUS_PHONE, 'Заблокирован')
    # Незнакомое «почему в ответе» не выдумываем; пустая подпись — не строка из пробелов.
    odd = tez.parse_account(dict(ROW, matched_by='email', status_text='  '))
    assert odd['matched_by'] is None and odd['status_text'] is None


def test_account_status_label_and_tone():
    # Подпись — от TEZ APP; нет её — наша по коду; незнакомый код — как прислали.
    assert rules.account_status_label('verified', 'Проверен') == 'Проверен'
    assert rules.account_status_label('rejected_by_iin', None) == 'Отклонён по ИИН'
    assert rules.account_status_label('on_hold', '') == 'on_hold'
    assert rules.account_status_label(None, None) is None
    # Красным — работать в Тез не может; жёлтым — не полностью или ждёт; норма без тона.
    for status in ('deleted', 'blocked', 'rejected', 'rejected_by_iin'):
        assert rules.account_status_tone(status) == rules.TONE_RED
    for status in ('waiting_verification', 'new', 'incomplete_profile', 'profile_in_edit', 'car_photos_expired',
                   'active_limited'):
        assert rules.account_status_tone(status) == rules.TONE_AMBER
    for status in ('verified', 'active', 'on_hold', None):
        assert rules.account_status_tone(status) == rules.TONE_PLAIN
    # Каждый код из ответа TEZ APP назван по-русски.
    assert set(rules._ACCOUNT_STATUS_TONES) <= set(rules.ACCOUNT_STATUS_LABELS)
    assert len(rules.ACCOUNT_STATUS_LABELS) == 12


@pytest.mark.parametrize('key, mobile', [
    ('77012345678', True), ('77471234567', True), ('77781234567', True), ('77641234567', True),
    ('77272501234', False), ('77172123456', False), ('998901234567', False), ('7701234567', False), (None, False),
])
def test_kz_mobile_numbers(key, mobile):
    assert rules.is_kz_mobile(key) is mobile


def test_lookup_by_phone_and_by_id():
    session = _Session(_Response(200, {'accounts': [ROW, {'type': 'client', 'id': 67890}, {'junk': 1}]}),
                       _Response(200, {'accounts': [ROW]}), _Response(200, {'accounts': []}))
    client = tez.TezAccounts(_config(), session=session)
    found = client.by_phone('77012345678')
    assert found['ok'] and found['source'] == tez.SOURCE_ACCOUNTS and found['driver_hint'] is None
    assert [(a['kind'], a['tez_id']) for a in found['accounts']] == [('driver', 12345), ('client', 67890)]
    request = session.requests[0]
    assert request['url'] == 'https://api.tezapp.org/accounts/lookup'
    assert request['headers']['X-Integration-Token'] == 'test-token' and 'Mozilla' in request['headers']['User-Agent']
    assert request['data'] == b'{"phone": "+77012345678"}' and request['timeout'] == (tez.CONNECT_TIMEOUT, tez.READ_TIMEOUT)
    # Тот же номер за минуту второй раз не спрашиваем; забыли — спрашиваем.
    assert client.by_phone('77012345678') is found and len(session.requests) == 1
    assert client.by_id('driver', 12345)['account']['tez_id'] == 12345
    assert session.requests[1]['data'] == b'{"type": "driver", "id": 12345}'
    missing = client.by_id('client', 5)
    assert missing['ok'] is True and missing['account'] is None


def test_accounts_come_in_tez_order_with_previous_number():
    session = _Session(_Response(200, {'accounts': [ROW, DELETED_ROW, MOVED_ROW]}))
    found = tez.TezAccounts(_config(), session=session).by_phone('77012345678')
    assert [(a['tez_id'], a['status'], a['matched_by']) for a in found['accounts']] == [
        (12345, 'verified', 'phone'), (11111, 'deleted', 'phone'), (22222, 'blocked', 'previous_phone')]


def test_number_tez_does_not_search_is_no_accounts_not_a_failure(caplog):
    """400 на номер. Городской или зарубежный — по таким TEZ APP не ищет: аккаунтов нет, оператору
    не о чем сообщать. Мобильный TEZ APP принимать обязан: отказ — «не знаем», а не «нет»."""
    refusal = _Response(400, {'error': 'Неправильный формат данных', 'error_code': 30001})
    client = tez.TezAccounts(_config(), session=_Session(*([refusal] * 5)))
    with caplog.at_level('WARNING', logger='client_cards.tez'):
        landline = client.by_phone('77272501234')
    assert landline == {'source': tez.SOURCE_ACCOUNTS, 'ok': True, 'error': None, 'accounts': [],
                        'driver_hint': None}
    assert caplog.records == []
    # Ответ запомнен, как любой удачный: второй раз за минуту не спрашиваем.
    assert client.by_phone('77272501234') is landline and len(client._session.requests) == 1
    # Отказ по мобильному — расхождение с договором: сбой, а не «аккаунтов нет» (привязки номера
    # остаются), в журнал без самого номера, не запоминается — следующий звонок спросит заново.
    with caplog.at_level('WARNING', logger='client_cards.tez'):
        mobile = client.by_phone('77012345678')
    assert mobile == {'source': tez.SOURCE_ACCOUNTS, 'ok': False, 'error': tez.ERROR_REJECTED, 'accounts': [],
                      'driver_hint': None}
    assert len(caplog.records) == 1 and '…78' in caplog.text and '77012345678' not in caplog.text
    assert client.by_phone('77012345678')['ok'] is False and len(client._session.requests) == 3
    # По виду и ID отказ — ошибка: аккаунт закрепится как есть, без профиля; в журнал — как расхождение.
    caplog.clear()
    with caplog.at_level('WARNING', logger='client_cards.tez'):
        rejected = client.by_id('driver', 12345)
    assert rejected == {'source': tez.SOURCE_ACCOUNTS, 'ok': False, 'error': tez.ERROR_REJECTED, 'account': None}
    assert len(caplog.records) == 1 and 'driver 12345' in caplog.text


def test_lookup_is_on_until_switched_off(monkeypatch):
    monkeypatch.delenv('TEZ_ACCOUNTS_API_ENABLED', raising=False)
    monkeypatch.setenv('TEZ_DRIVERS_API_TOKEN', 'test-token')
    assert tez.get_config()['enabled'] is True
    assert tez.TezAccounts().source() == tez.SOURCE_ACCOUNTS
    for value in ('0', 'false', 'off', 'No'):
        monkeypatch.setenv('TEZ_ACCOUNTS_API_ENABLED', value)
        assert tez.get_config()['enabled'] is False
        assert tez.TezAccounts().source() == tez.SOURCE_FIRST_ORDERS
    monkeypatch.setenv('TEZ_ACCOUNTS_API_ENABLED', '1')
    assert tez.get_config()['enabled'] is True


@pytest.mark.parametrize('reply, error', [
    (_Response(500), 'TEZ APP ответил ошибкой 500'), (_Response(401, text='nope'), 'TEZ APP не принял ключ портала'),
    (_Response(200, {'drivers': []}), 'TEZ APP ответил не по договору'), (_Response(200), 'TEZ APP ответил не по договору'),
    (_Response(404), 'В TEZ APP нет метода поиска аккаунтов'),
])
def test_tez_failures_are_unknown_not_empty(reply, error):
    client = tez.TezAccounts(_config(), session=_Session(reply, reply))
    found = client.by_phone('77012345678')
    assert found['ok'] is False and found['error'] == error and found['accounts'] == []
    # Отказ не запоминается: следующий звонок спрашивает заново.
    assert client.by_phone('77012345678')['ok'] is False
    assert len(client._session.requests) == 2


def test_network_error_never_raises():
    import requests

    client = tez.TezAccounts(_config(), session=_Session(requests.ConnectionError('boom')))
    assert client.by_id('driver', 1) == {'source': tez.SOURCE_ACCOUNTS, 'ok': False,
                                         'error': 'TEZ APP не отвечает', 'account': None}
    # 404 у метода по договору не бывает («не нашли» — 200 с пустым списком): с телом JSON — тоже
    # сбой, а не «аккаунтов нет»; и ссылка по такому ответу не отклоняется как несуществующая.
    client = tez.TezAccounts(_config(), session=_Session(*([_Response(404, {'error': 'not found'})] * 2)))
    assert client.by_phone('77012345678') == {'source': tez.SOURCE_ACCOUNTS, 'ok': False,
                                              'error': 'TEZ APP ответил ошибкой 404', 'accounts': [],
                                              'driver_hint': None}
    assert client.by_id('driver', 5) == {'source': tez.SOURCE_ACCOUNTS, 'ok': False,
                                         'error': 'TEZ APP ответил ошибкой 404', 'account': None}


def test_odd_dates_and_rows_do_not_break_the_answer(monkeypatch):
    # Дата вне диапазона («нулевая» в +05:00 в Алматы не переводится), не дата, не строка — пусто.
    odd = tez.parse_account(dict(ROW, registered_at='0001-01-01T00:00:00+05:00', last_order_at='не дата',
                                 deleted_at=12345))
    assert (odd['registered_at'], odd['last_order_at'], odd['deleted_at']) == (None, None, None)
    # Строку, которую не разобрать совсем, пропускаем — остальные аккаунты ответа на месте.
    real = tez.parse_account

    def flaky(row):
        if row.get('id') == 1:
            raise RuntimeError('boom')
        return real(row)

    monkeypatch.setattr(tez, 'parse_account', flaky)
    session = _Session(_Response(200, {'accounts': [dict(ROW, id=1), ROW]}))
    found = tez.TezAccounts(_config(), session=session).by_phone('77012345678')
    assert found['ok'] and [account['tez_id'] for account in found['accounts']] == [12345]


def test_with_lookup_switched_off_only_driver_dates_are_asked():
    calls = []

    def first_orders(phone):
        calls.append(phone)
        return {'account_known': True, 'registered': '2026-11-05T14:03:11+05:00', 'last_order': None}

    session = _Session()
    client = tez.TezAccounts(_config(enabled=False), session=session, first_orders_fetch=first_orders)
    assert client.source() == tez.SOURCE_FIRST_ORDERS
    found = client.by_phone('77012345678')
    assert found['ok'] and found['accounts'] == [] and session.requests == []
    assert found['driver_hint'] == {'exists': True, 'registered_at': datetime(2026, 11, 5, 14, 3, 11),
                                    'last_order_at': None}
    # Проверить ссылку нечем — аккаунт закрепится как есть, без запроса в TEZ APP.
    assert client.by_id('driver', 12345) == {'source': tez.SOURCE_FIRST_ORDERS, 'ok': False, 'error': None,
                                             'account': None}
    assert calls == ['77012345678']
    no_account = tez.TezAccounts(_config(enabled=False), first_orders_fetch=lambda phone: {
        'account_known': True, 'registered': None, 'last_order': None})
    assert no_account.by_phone('77012345678')['driver_hint'] == {'exists': False}
    unknown = tez.TezAccounts(_config(enabled=False), first_orders_fetch=lambda phone: {'account_known': False})
    assert unknown.by_phone('77012345678')['driver_hint'] is None

    def broken(phone):
        raise RuntimeError('HTTP 503')

    failed = tez.TezAccounts(_config(enabled=False), first_orders_fetch=broken).by_phone('77012345678')
    assert failed['ok'] is False and failed['error'] == 'TEZ APP не отвечает'
    off = tez.TezAccounts(_config(token=None))
    assert off.source() == tez.SOURCE_OFF and off.by_phone('77012345678')['ok'] is False


# ─── Раздел подключён к порталу и телефону ───────────────────────────────────

def _read(path):
    return (ROOT / path).read_text(encoding='utf-8')


def test_schema_is_part_of_database_init():
    schema_py = _read('db/schema.py')
    assert 'self._init_client_cards_schema_tx(cursor)' in schema_py
    assert 'from client_cards.schema import init_client_cards_schema' in schema_py
    # Свой SAVEPOINT: сбой схемы раздела не роняет старт портала.
    body = schema_py[schema_py.index('def _init_client_cards_schema_tx'):]
    body = body[:body.index('\n    def ', 10)]
    assert 'SAVEPOINT client_cards_schema' in body and 'ROLLBACK TO SAVEPOINT client_cards_schema' in body


def test_section_is_wired_into_the_portal():
    source = _read('bot_schedule2.py')
    # Обработчик ответов из групп — третьим в цепочке, сразу за «Обращениями» и «Жалобами»,
    # до десятков обработчиков без фильтра по типу чата.
    crm = source.index('crm_bot.register(dp, db, crm_pool, types)')
    complaints = source.index('complaints_bot.register(dp, db, crm_pool, types)')
    cards = source.index("client_cards_bot.register(dp, lambda: _CLIENT_CARDS.get('service'), crm_pool, types)")
    first_plain_handler = source.index('@dp.message_handler', cards)
    assert crm < complaints < cards < first_plain_handler
    assert source.index('auth_maintenance_executor = ThreadPoolExecutor') > cards
    # Замок QR объявлен выше сборки Blueprint: он строится на уровне модуля.
    assert source.index('def _client_cards_qr_locked(') < source.index('build_client_cards_blueprint(')
    assert 'qr_locked=_client_cards_qr_locked' in source
    assert '"client_cards_access": client_cards_access' in source
    assert '"client_card": _client_cards_phone_settings(requester_id)' in source
    # Сбой раздела не оставляет оператора без регистрации на станции.
    block = source[source.index('def _client_cards_phone_settings('):]
    block = block[:block.index('\ndef ', 10)] if '\ndef ' in block[10:] else block
    assert block.count('{"enabled": False}') == 2


def test_only_tez_is_seeded_and_disabled():
    from client_cards import schema

    assert schema._SEED_DEPARTMENT_CODES == ('tez',)
    settings = next(statement for statement in schema._STATEMENTS if 'client_card_settings' in statement)
    assert re.search(r'enabled\s+BOOLEAN NOT NULL DEFAULT FALSE', settings)
    tables = [statement for statement in schema._STATEMENTS if schema._is_table(statement)]
    # 10 таблиц #335, 4 — IC-370: люди отделов-получателей, типы запросов, уведомления, их
    # копии в Telegram; 2 — 17.12.2026: участники запроса и исправления категорий; 3 — 18.12.2026,
    # запросы из чата Тез: связи аккаунтов Тез с учётками, отправленные партнёру события, номера
    # его сообщений.
    assert len(tables) == 19
    assert any('client_card_request_participants' in statement for statement in tables)
    assert any('client_card_category_corrections' in statement for statement in tables)
    for name in ('client_card_partner_links', 'client_card_partner_emitted', 'client_card_partner_posts'):
        assert any(name in statement for statement in tables), name
    # Причину с обращениями нельзя удалить — только скрыть.
    topics = next(statement for statement in tables if 'client_card_topics' in statement)
    assert topics.count('ON DELETE RESTRICT') == 2


# ─── Запросы между отделами (IC-370) ─────────────────────────────────────────

def test_members_one_role_per_person_and_known_roles():
    assert rules.normalize_members([{'user_id': 7}, {'user_id': '8', 'role': 'lead'}]) == [(7, 'executor'), (8, 'lead')]
    # Повтор с другой ролью — смена роли: берётся последняя.
    assert rules.normalize_members([{'user_id': 7, 'role': 'lead'}, {'user_id': 7}]) == [(7, 'executor')]
    for bad in ([{'user_id': 'x'}], [{'user_id': 0}], [{'user_id': 5, 'role': 'boss'}], [None]):
        with pytest.raises(ValueError):
            rules.normalize_members(bad)
    with pytest.raises(ValueError):
        rules.normalize_members([{'user_id': i} for i in range(1, rules.MEMBERS_LIMIT + 2)])


@pytest.mark.parametrize('raw, minutes', [(None, None), ('', None), (0, None), (-5, None), ('90', 90), (15.4, 15),
                                          ('2,5', 2), (10 ** 9, rules.SLA_MAX_MIN)])
def test_sla_minutes(raw, minutes):
    assert rules.normalize_sla_minutes(raw) == minutes


def test_sla_minutes_must_be_a_number():
    with pytest.raises(ValueError):
        rules.normalize_sla_minutes('час')


def test_type_sla_wins_over_department_sla():
    destination = {'accept_min': 15, 'resolve_min': 240}
    assert rules.effective_sla(destination) == (15, 240)
    assert rules.effective_sla(destination, {'accept_min': None, 'resolve_min': 60}) == (15, 60)
    assert rules.effective_sla(None, None) == (None, None)
    assert rules.due_at(NOW, 30) == NOW + timedelta(minutes=30) and rules.due_at(NOW, None) is None


def test_overdue_accept_then_resolve_and_pause():
    request = {'stage': 'new', 'accept_due_at': NOW, 'resolve_due_at': NOW + timedelta(hours=2)}
    assert rules.request_overdue(request, NOW) is None
    assert rules.request_overdue(request, NOW + timedelta(minutes=1)) == rules.OVERDUE_ACCEPT
    taken = dict(request, accepted_at=NOW + timedelta(minutes=5), stage='in_work')
    assert rules.request_overdue(taken, NOW + timedelta(hours=1)) is None
    assert rules.request_overdue(taken, NOW + timedelta(hours=3)) == rules.OVERDUE_RESOLVE
    # Срок на паузе («Требуется информация») не идёт; закрытый запрос не просрочен.
    paused = dict(taken, stage='needs_info', paused_at=NOW + timedelta(hours=1))
    assert rules.request_overdue(paused, NOW + timedelta(hours=3)) is None
    assert rules.request_overdue(dict(taken, stage='resolved'), NOW + timedelta(hours=3)) is None
    # Выход из паузы сдвигает срок решения на её длину.
    due = NOW + timedelta(hours=2)
    assert rules.resume_due(due, NOW + timedelta(hours=1), NOW + timedelta(hours=1, minutes=40)) \
        == due + timedelta(minutes=40)
    assert rules.resume_due(due, None, NOW) == due and rules.resume_due(None, NOW, NOW) is None


def test_type_fields_keep_keys_and_check_choices():
    fields = rules.normalize_type_fields([
        {'label': 'Сумма', 'kind': 'number', 'required': True},
        {'label': ' Способ ', 'kind': 'choice', 'options': ['Карта', 'Наличные', 'карта', '']},
        {'key': 'f7', 'label': 'Дата поездки', 'kind': 'date'},
    ])
    assert [(item['key'], item['label'], item['kind'], item['required']) for item in fields] == [
        ('f1', 'Сумма', 'number', True), ('f2', 'Способ', 'choice', False), ('f7', 'Дата поездки', 'date', False)]
    assert fields[1]['options'] == ['Карта', 'Наличные']
    # Переименование не меняет ключ — старые запросы связаны с полем по нему.
    again = rules.normalize_type_fields([dict(fields[0], label='Сумма возврата')])
    assert again[0]['key'] == 'f1'
    for bad in ([{'label': ''}], [{'label': 'А'}, {'label': 'а'}], [{'label': 'Х', 'kind': 'photo'}],
                [{'label': 'Выбор', 'kind': 'choice', 'options': ['один']}],
                [{'label': 'П%d' % i} for i in range(rules.TYPE_FIELDS_LIMIT + 1)]):
        with pytest.raises(ValueError):
            rules.normalize_type_fields(bad)


def test_field_values_snapshot_and_problems():
    definitions = rules.normalize_type_fields([
        {'label': 'Сумма', 'kind': 'number', 'required': True},
        {'label': 'Способ', 'kind': 'choice', 'options': ['Карта', 'Наличные']},
        {'label': 'Дата', 'kind': 'date'},
        {'label': 'Комментарий бухгалтеру'},
    ])
    snapshot, problems = rules.request_field_values(definitions, {
        'f1': '1 500,50', 'f2': 'карта', 'f3': '2026-12-01T00:00', 'f4': '  '})
    assert problems == {}
    assert [(item['label'], item['value']) for item in snapshot] == [
        ('Сумма', '1500.5'), ('Способ', 'Карта'), ('Дата', '2026-12-01')]
    _snapshot, problems = rules.request_field_values(definitions, {'f2': 'Чек', 'f3': 'вчера'})
    assert set(problems) == {'f1', 'f2', 'f3'} and 'Сумма' in problems['f1']
    assert rules.request_field_values(definitions, {'f1': 'много'})[1]['f1'] == 'В поле «Сумма» нужно число'
    assert rules.request_field_values(None, {'f1': 'x'}) == ([], {})


@pytest.mark.parametrize('raw, value', [(None, None), ('  ', None), (' 123 456 ', '123456'), ('TZ-7781', 'TZ-7781'),
                                        ('№1', None)])
def test_order_number(raw, value):
    if raw == '№1':
        with pytest.raises(ValueError):
            rules.clean_order_number(raw)
    else:
        assert rules.clean_order_number(raw) == value


def test_stage_labels_and_hidden_stages_are_configurable():
    labels = rules.normalize_stage_labels({'new': 'Новое обращение', 'resolved': ' Решено ', 'in_work': 'В работе',
                                           'bogus': 'X', 'failed': ''})
    # Совпадающее со стандартным и пустое — не хранится; чужие стадии отбрасываются.
    assert labels == {'new': 'Новое обращение', 'resolved': 'Решено'}
    assert rules.normalize_hidden_stages(['two_gis', 'new', 'developers']) == ['developers', 'two_gis']
    stages = rules.request_stages(labels, ['developers'])
    assert [item['label'] for item in stages][:2] == ['Новое обращение', 'В работе']
    assert [item['value'] for item in stages if item['hidden']] == ['developers']
    assert rules.stage_label('failed', labels) == 'Отменён' and rules.stage_label('new', labels) == 'Новое обращение'


def test_category_links_belong_to_the_department_tree():
    """«Ветки причин» отдела и типа (17.12.2026): только причины справочника этого отдела,
    без повторов, по порядку id; пусто — привязки нет."""
    index = {10: {'parent_id': None}, 11: {'parent_id': 10}, 12: {'parent_id': 11}}
    assert rules.normalize_category_ids([12, '10', 12], index) == [10, 12]
    assert rules.normalize_category_ids(None, index) == [] and rules.normalize_category_ids([], index) == []
    for raw in ([99], ['x'], 'not-a-list'):
        with pytest.raises(ValueError):
            rules.normalize_category_ids(raw, index)
    big = {key: {'parent_id': None} for key in range(1, 60)}
    with pytest.raises(ValueError):
        rules.normalize_category_ids(list(range(1, 60)), big)


def test_closing_needs_a_result():
    assert rules.resolution_problem('in_work', '') is None
    assert 'результат' in rules.resolution_problem('resolved', ' ок')
    assert 'причину' in rules.resolution_problem('failed', None)
    assert rules.resolution_problem('resolved', 'Вернули деньги') is None


def _queue_ctx(user_id, role, department_id, queues, *, headed=(), see_all=None):
    ctx = _ctx(user_id, role, department_id, headed=headed)
    if see_all is not None:
        ctx['departments'][TEZ]['see_all_roles'] = list(see_all)
    ctx['queues'] = queues
    return ctx


def test_recipient_department_people_see_and_take_only_their_requests():
    L2, FIN = 11, 12
    executor = _queue_ctx(70, 'operator', OP, {L2: {'department_id': TEZ, 'role': 'executor', 'title': 'L2'}})
    colleague = _queue_ctx(71, 'operator', OP, {L2: {'department_id': TEZ, 'role': 'executor', 'title': 'L2'}})
    lead = _queue_ctx(72, 'sv', OP, {L2: {'department_id': TEZ, 'role': 'lead', 'title': 'L2'}})
    finance = _queue_ctx(73, 'operator', OP, {FIN: {'department_id': TEZ, 'role': 'executor', 'title': 'Финансы'}})
    # Человек отдела-получателя входит в раздел, даже если сам он из другого отдела портала.
    assert access.can_open_section(executor) and access.section_department_ids(executor) == [TEZ]
    assert access.queue_role(executor, L2) == 'executor' and access.lead_queue_ids(lead) == [L2]
    request = {'created_by': 30, 'department_id': TEZ, 'destination_id': L2, 'stage': 'new', 'assignee_id': None}
    assert access.can_view_request(executor, request) and not access.can_view_request(finance, request)
    # Не принятый запрос: видят все люди отдела, ведёт — только принявший (и руководитель).
    assert access.can_take(executor, request) and access.can_take(lead, request)
    assert not access.can_act_on_request(executor, request) and access.can_act_on_request(lead, request)
    taken = dict(request, assignee_id=70, stage='in_work')
    assert not access.can_take(colleague, taken)
    assert access.can_act_on_request(executor, taken) and access.can_move_request(executor, taken)
    assert not access.can_act_on_request(colleague, taken) and not access.can_move_request(colleague, taken)
    assert access.can_assign(lead, taken) and access.can_assign(executor, taken) and not access.can_assign(colleague, taken)
    assert access.can_transfer(executor, taken) and not access.can_transfer(finance, taken)
    # Ответственный ведёт свой запрос, даже если его убрали из отдела.
    removed = _queue_ctx(70, 'operator', OP, {})
    assert access.can_view_request(removed, taken) and access.can_move_request(removed, taken)
    # Закрытый: вернуть в работу может только автор; передать и назначить — уже нельзя.
    closed = dict(taken, stage='resolved')
    anna = _ctx(30, 'operator', TEZ, groups=[34])
    assert access.can_reopen(anna, closed) and not access.can_reopen(executor, closed)
    assert not access.can_reopen(anna, taken) and not access.can_assign(lead, closed)
    assert access.can_see_analytics(lead, TEZ) and not access.can_see_analytics(executor, TEZ)


def test_who_sees_every_request_is_configured_by_role():
    head = _queue_ctx(300, 'admin', TEZ, {}, headed=[TEZ], see_all=['head'])
    supervisor = _queue_ctx(3, 'sv', TEZ, {}, see_all=['head'])
    boarder = _queue_ctx(476, 'admin', 2008, {}, see_all=[])
    boarder['departments'][TEZ]['code'] = 'tez'
    request = {'created_by': 30, 'department_id': TEZ, 'destination_id': None, 'stage': 'new'}
    assert access.works_board(head, TEZ) and access.can_view_request(head, request)
    # СВ без отметки «видят все» настраивает раздел, но чужих запросов в списке у него нет и статус
    # он не меняет; по ссылке открывает — как любой оператор линии (п. 10).
    assert access.can_manage(supervisor, TEZ) and not access.works_board(supervisor, TEZ)
    assert not access.can_move_request(supervisor, request) and access.can_view_request(supervisor, request)
    # Поимённо ведущий доску видит всё независимо от настройки ролей.
    assert access.works_board(boarder, TEZ)
    # По умолчанию (настройки нет) — оба, как до IC-370.
    assert access.works_board(_ctx(3, 'sv', TEZ), TEZ)


def test_notice_and_stage_texts_for_telegram():
    text = telegram.build_notice_message({'kind': rules.NOTICE_NEW, 'request_id': 15, 'destination_title': 'L2',
                                          'type_title': 'Возврат <денег>', 'body': 'Проверьте поездку'})
    assert '🆕 Новый запрос' in text and '№15' in text and 'Возврат &lt;денег&gt;' in text
    answer = telegram.build_notice_message({'kind': rules.TG_ANSWER, 'request_id': 15, 'stage': 'needs_info'},
                                           labels={'needs_info': 'Нужны данные'})
    assert 'Статус: Нужны данные' in answer
    group = telegram.build_request_message(
        request_id=15, destination_title='L2', body='Текст', type_title='Возврат', order_number='777',
        fields=[{'label': 'Сумма', 'value': '1500'}, {'label': 'Пусто', 'value': ''}])
    assert '<b>Тип:</b> Возврат' in group and '<b>Заказ:</b> 777' in group and '<b>Сумма:</b> 1500' in group
    assert 'Пусто' not in group
    assert telegram.build_stage_notice(request_id=15, stage='failed', label='Отменён', resolution='Дубль').endswith(
        'Отменён\nПричина: Дубль')


def test_line_operators_see_every_request_of_their_department():
    """Владелец, 17.12.2026: «чтобы оператор не видел только свои, а все заявки». Видеть — не
    вести: статус меняют те, кто ведёт запросы."""
    anna = _ctx(30, 'operator', TEZ, groups=[34])
    seller = _ctx(40, 'operator', TEZ, groups=[35])  # продажи — карточки в телефоне нет
    outsider = _ctx(50, 'operator', OP, departments={TEZ: {'enabled': True, 'group_ids': [34], 'code': 'tez'}})
    assert access.sees_department_requests(anna, TEZ) and not access.works_board(anna, TEZ)
    assert not access.sees_department_requests(seller, TEZ) and not access.sees_department_requests(outsider, TEZ)
    colleague = {'created_by': 31, 'department_id': TEZ, 'stage': 'in_work', 'assignee_id': None}
    assert access.can_view_request(anna, colleague) and not access.can_move_request(anna, colleague)



def test_direction_from_address_and_outgoing_mark_in_group():
    """«Запросы КЦ → Входящие / Исходящие» (владелец, 18.12.2026): направление из адреса; в группе отдела
    запросы обоих направлений вместе — у запроса исходящего звонка пометка."""
    assert [rules.normalize_direction(value) for value in ('in', ' OUT ', 'Out', '', None, 'both')] == [
        'in', 'out', 'out', None, None, None]
    text = telegram.build_request_message(request_id=15, destination_title='Финансы', body='Нет выплаты',
                                          topic_title='Выплаты', direction='out')
    assert text.split('\n')[1].endswith('Финансы · исходящий звонок')
    plain = telegram.build_request_message(request_id=15, destination_title='Финансы', body='Нет выплаты',
                                           topic_title='Выплаты', direction='in')
    assert plain.split('\n')[1].endswith('Финансы') and 'исходящий' not in plain


# ─── Отчёты 18.12.2026: реестр запросов, тематика по городам, ошибки в категориях ─

def test_registry_department_category_and_topic_come_from_the_reason_levels():
    """Владелец, 18.12.2026, отчёт для главы ООЗ: «категория, тематика», затем «отдел по ветке причины… в один
    столбец Финансовые запросы, рядом в другом столбце подтема». Дерево запросов Тез КЦ: основная причина →
    отдел → категория → подтема; отдел-получатель и тип запроса, если заведены, — главнее ветки."""
    path = 'Запрос в другие отделы → L2 (ООЗ) → Финансовые запросы → Вопросы по стоимости заказа'
    assert rules.registry_topic(rules.split_topic_path(path)) == (
        'L2 (ООЗ)', 'Финансовые запросы', 'Вопросы по стоимости заказа')
    # Категория без подтем, отдел без категорий, причина в один уровень — ничего не теряется и не повторяется.
    assert rules.registry_topic(['Запрос', 'Фин. отдел', 'Возврат комиссии']) == ('Фин. отдел', 'Возврат комиссии', '')
    assert rules.registry_topic(['Запрос', 'Супервайзеру']) == ('Супервайзеру', '', '')
    assert rules.registry_topic(['Жалоба']) == ('', '', 'Жалоба')
    assert rules.registry_topic([]) == ('', '', '')
    # Отдел-получатель и тип запроса — главнее ветки; уровень, совпавший с типом, в тематику не повторяется.
    assert rules.registry_topic(['Запрос', 'L2 (ООЗ)', 'Финансовые запросы', 'Разморозка'], 'Финансовые запросы', 'L2') == (
        'L2', 'Финансовые запросы', 'Разморозка')
    assert rules.registry_topic(['Запрос', 'Фин. отдел', 'Возврат комиссии'], 'Возвраты') == (
        'Фин. отдел', 'Возвраты', 'Возврат комиссии')
    # Путь, срезанный сверху, по уровням не разложить: тематика — последний уровень, категория — над ним.
    assert rules.split_topic_path('… → Финансовые запросы → Перенос денежных средств') == [
        'Финансовые запросы', 'Перенос денежных средств']
    assert rules.registry_topic(['Финансовые запросы', 'Перенос денежных средств'], truncated=True) == (
        '', 'Финансовые запросы', 'Перенос денежных средств')


def test_registry_row_has_date_and_time_apart():
    request = {'id': 93, 'topic_title': 'Запрос → L2 (ООЗ) → Изменение статуса заказа → Отмена заказа',
               'body': 'Клиент не вышел', 'stage': rules.STAGE_RESOLVED, 'city': '',
               'created_at': datetime(2026, 12, 18, 13, 26, 41), 'direction': rules.DIRECTION_OUT}
    row = rules.registry_row(request, {'kind': 'driver', 'tez_id': 70001, 'city': 'Алматы'},
                             {rules.STAGE_RESOLVED: 'Решён'})
    assert (row['kind_label'], row['tez_id'], row['department'], row['category'], row['topic']) == (
        'Водитель', 70001, 'L2 (ООЗ)', 'Изменение статуса заказа', 'Отмена заказа')
    assert (row['stage_label'], row['city'], row['date'].isoformat(), row['time'].isoformat()) == (
        'Решён', 'Алматы', '2026-12-18', '13:26:00')
    assert row['account_url'] == rules.account_url('driver', 70001)
    assert row['direction'] == rules.DIRECTION_OUT
    lonely = rules.registry_row(dict(request, topic_title=None, direction=None, created_at=None))
    assert (lonely['kind_label'], lonely['tez_id'], lonely['account_url'], lonely['department'], lonely['topic']) == (
        'Без аккаунта', None, None, '', '')
    # Закрыт: дата и время отдельно; у закрытого без ответственного — кто закрыл (запросы до 18.12.2026,
    # закрытые сразу из «Нового»).
    assert (row['closed_date'], row['closed_time'], row['assignee']) == (None, None, '')
    closed = rules.registry_row(dict(request, resolved_at=datetime(2026, 12, 18, 13, 40, 5), resolved_by_name='Дина',
                                     resolution='Отменили заказ'), {'kind': 'driver', 'tez_id': 70001})
    assert (closed['closed_date'].isoformat(), closed['closed_time'].isoformat(), closed['assignee']) == (
        '2026-12-18', '13:40:00', 'Дина')
    assert rules.registry_row(dict(request, assignee_name='Ерлан', resolved_by_name='Дина'))['assignee'] == 'Ерлан'
    # Открытый — без даты закрытия, даже если когда-то закрывали (resolved_at сбрасывается при возврате).
    reopened = rules.registry_row(dict(request, stage=rules.STAGE_IN_WORK, resolved_at=datetime(2026, 12, 18, 13, 0)))
    assert (reopened['closed_date'], reopened['assignee']) == (None, '')
    # Отдел-получатель — главнее ветки причины; срезанный сверху путь отдела не даёт.
    assert rules.registry_row(dict(request, destination_title='Финансы'))['department'] == 'Финансы'
    assert rules.registry_row(dict(request, topic_title='… → Изменение статуса заказа → Отмена заказа'))['department'] == ''
    assert (lonely['date'], lonely['time'], lonely['direction']) == (None, None, rules.DIRECTION_IN)


def test_report_views_by_role():
    """Руководителю — все отчёты; главе ООЗ (ведёт запросы, не руководит) — один реестр; остальным — вкладки нет."""
    assert rules.report_views(True, True) == ['cards', 'cities', 'registry', 'corrections']
    assert rules.report_views(True, False) == ['cards', 'cities', 'corrections']
    assert rules.report_views(False, True) == ['registry']
    assert rules.report_views(False, False) == []


def test_heat_level_follows_the_count_not_the_city_share():
    """Тон ячейки «Тематики по городам» — сколько обращений, от самого большого числа таблицы: один звонок из
    трёх в маленьком городе — самая светлая ступень, а не самая тёмная."""
    assert [rules.heat_level(count, 16) for count in (0, 1, 2, 4, 5, 9, 10, 16, 40)] == [0, 1, 2, 2, 3, 3, 4, 4, 4]
    assert rules.heat_level(1, 0) == 0 and rules.heat_level(None, 5) == 0
    assert rules.heat_level(1, 48) == 1


def test_topic_diff_keeps_only_what_differs():
    assert rules.topic_diff('Запрос → L2 (ООЗ) → Изменение статуса заказа → Завершение заказа',
                            'Запрос → L2 (ООЗ) → Изменение статуса заказа → Отмена заказа') == (
        ['Запрос', 'L2 (ООЗ)', 'Изменение статуса заказа'], ['Завершение заказа'], ['Отмена заказа'])
    assert rules.topic_diff('Запрос (требует решения) → Фин. отдел → Двойная оплата',
                            'Запрос (требует решения) → L2 (ООЗ) → Снятие блокировки') == (
        ['Запрос (требует решения)'], ['Фин. отдел', 'Двойная оплата'], ['L2 (ООЗ)', 'Снятие блокировки'])
    # Последний уровень в общее начало не уходит никогда, без причины — пусто.
    assert rules.topic_diff('А → Б', 'А → Б') == (['А'], ['Б'], ['Б'])
    assert rules.topic_diff('', 'Заказы → Отмена') == ([], [], ['Заказы', 'Отмена'])


def test_corrections_details_top_error_and_who_made_it():
    """Частая ошибка оператора — пара, которая у него повторялась чаще; при равенстве — сделанная последней."""
    items = [
        {'operator_id': 1, 'operator_name': 'Анна', 'from_title': 'А → Б', 'to_title': 'А → В'},
        {'operator_id': 2, 'operator_name': 'Борис', 'from_title': 'А → Б', 'to_title': 'А → В'},
        {'operator_id': 1, 'operator_name': 'Анна', 'from_title': 'А → Г', 'to_title': 'А → Д'},
        {'operator_id': 1, 'operator_name': 'Анна', 'from_title': 'А → Б', 'to_title': 'А → В'},
        {'operator_id': 2, 'operator_name': 'Борис', 'from_title': 'А → Г', 'to_title': 'А → Д'},
    ]
    top, who = rules.corrections_details(items)
    assert top[1] == {'from_title': 'А → Б', 'to_title': 'А → В', 'count': 2}
    assert top[2] == {'from_title': 'А → Б', 'to_title': 'А → В', 'count': 1}
    assert who[('А → Б', 'А → В')] == [{'operator_id': 1, 'name': 'Анна', 'count': 2},
                                       {'operator_id': 2, 'name': 'Борис', 'count': 1}]
    assert rules.corrections_details([]) == ({}, {})


# ─── Период списка «Запросы» с точным временем (18.12.2026) ─────────────────────

@pytest.mark.parametrize('raw, value', [
    ('09:00', (9, 0)), ('9:05', (9, 5)), ('23:59', (23, 59)), ('00:00', (0, 0)),
    ('', None), (None, None), ('24:00', None), ('12:60', None), ('9.30', None), ('0930', None), ('abc', None),
])
def test_parse_clock_takes_only_hh_mm(raw, value):
    parsed = rules.parse_clock(raw)
    assert (None if parsed is None else (parsed.hour, parsed.minute)) == value


def test_request_period_days_and_exact_time():
    day = datetime(2026, 12, 18).date()
    prev = datetime(2026, 12, 15).date()
    # Только дни: с полуночи первого по полночь после последнего.
    assert rules.request_period(prev, day) == (datetime(2026, 12, 15), datetime(2026, 12, 19))
    # Один день с 09:00 по 13:00: минута 13:00 входит.
    assert rules.request_period(day, day, rules.parse_clock('09:00'), rules.parse_clock('13:00')) == (
        datetime(2026, 12, 18, 9, 0), datetime(2026, 12, 18, 13, 1))
    # Время только у одной границы: другая — весь день.
    assert rules.request_period(prev, day, rules.parse_clock('18:30')) == (datetime(2026, 12, 15, 18, 30), datetime(2026, 12, 19))
    assert rules.request_period(prev, day, None, rules.parse_clock('08:00')) == (datetime(2026, 12, 15), datetime(2026, 12, 18, 8, 1))
    # Без дня время не действует.
    assert rules.request_period(None, None, rules.parse_clock('09:00'), rules.parse_clock('13:00')) == (None, None)
    assert rules.request_period(day, None, rules.parse_clock('09:00')) == (datetime(2026, 12, 18, 9, 0), None)
    # Перепутанное время того же дня — края меняются местами, минуты те же.
    assert rules.request_period(day, day, rules.parse_clock('13:00'), rules.parse_clock('09:00')) == (
        datetime(2026, 12, 18, 9, 0), datetime(2026, 12, 18, 13, 1))
