# -*- coding: utf-8 -*-
"""Справочник акций настоящим SQL: режимы парков, сроки, города, роуты, ручка, событие.

Запуск — как у tests/test_knowledge_catalog_postgres.py (та же схема и те же заглушки):

    KNOWLEDGE_CATALOG_TEST_PORT=55437 python -m pytest tests/test_knowledge_promotions_postgres.py

Что сторожится:
* «все, кроме» раскрывается по ДЕЙСТВУЮЩИМ паркам: новый парк попадает сам, архивный — нет;
* состояние считается по датам, а не правкой; последний день включён целиком;
* чужое пространство не видно ни в списке, ни по номеру, ни через парк или город;
* создание и правка проходят одну проверку; пустая правка — отказ, а не пустая версия;
* ручка и событие отдают одно и то же, без архива и без заметки оператору; подписка без
  списка событий акций не получает.
"""

import json

import pytest

from knowledge_api import catalog, promotions
from knowledge_api.routes import build_knowledge_blueprint
from partner_keys import keys as partner_keys
from tests.test_knowledge_catalog_postgres import (  # noqa: F401 — db: общая заготовка
    PORT, PORTAL, SPACE, _events, _key, _q, db)
from wiki import parks as wiki_parks
from wiki import park_cards, queries
from wiki.routes import build_wiki_blueprint

pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (KNOWLEDGE_CATALOG_TEST_PORT)')

URL = '/api/wiki/promotions'


@pytest.fixture
def parks(db):  # noqa: F811
    """Пять парков (один в архиве), второе пространство со своим парком, два города."""
    _q(db, "INSERT INTO users (id, name, role, department_id) VALUES (7, 'Редактор', 'sv', 1)")
    _q(db, "INSERT INTO wiki_spaces (id, code, name) VALUES (2, 'tez', 'Тез')")
    # Пространство без отделов открыто всем — соседнее отдаём ОП, а ключ у СЗоВ.
    _q(db, 'INSERT INTO wiki_space_departments (space_id, department_id) VALUES (2, 2)')
    for park_id, slug, name, status, space in (
            (1, 'itaxi', 'iTaxi', 'active', SPACE), (5, 'global', 'Global', 'active', SPACE),
            (13, '2dongelek', '2dongelek', 'active', SPACE), (14, 'tenge-taksi', 'Тенге Такси', 'active', SPACE),
            (15, 'staryy', 'Старый парк', 'archived', SPACE), (30, 'tez', 'Тез', 'active', 2)):
        _q(db, 'INSERT INTO wiki_taxi_parks (id, slug, name, status, space_id, position) '
               'VALUES (%s, %s, %s, %s, %s, %s)', (park_id, slug, name, status, space, park_id))
    _q(db, "INSERT INTO wiki_cities (id, space_id, name) VALUES (901, %s, 'Тестбург'), (902, 2, 'Чужбург')",
       (SPACE,))
    return db


def _fields(**extra):
    fields = {'title': 'Быстрый старт', 'condition': 'Первые 20 поездок за 3 дня', 'reward_amount': 5000,
              'parks_mode': 'except', 'starts_at': '2026-08-01 00:00:00'}
    fields.update(extra)
    return fields


def _create(db, *, park_ids=(), city_ids=(), space_id=SPACE, **fields):  # noqa: F811
    with db._get_cursor() as cur:
        return wiki_parks.create_promotion(cur, fields=_fields(**fields), park_ids=park_ids,
                                           city_ids=city_ids, created_by=7, space_id=space_id)


def _list(db, **kwargs):  # noqa: F811
    with db._get_cursor() as cur:
        return wiki_parks.list_promotions(cur, space_id=kwargs.pop('space_id', SPACE), **kwargs)


# ── Справочник ──────────────────────────────────────────────────────────────

def test_the_mode_unfolds_over_living_parks(parks):
    everyone = _create(parks, title='Для всех', parks_mode='all')
    but = _create(parks, title='Кроме', parks_mode='except', park_ids=[13, 14])
    only = _create(parks, title='Только', parks_mode='only', park_ids=[5, 15])
    found = {item['id']: item for item in _list(parks)}
    assert found[everyone]['park_ids'] == [1, 5, 13, 14]
    assert (found[but]['park_ids'], found[but]['picked_park_ids']) == ([1, 5], [13, 14])
    # Архивный парк выбран, но акция к нему уже не относится.
    assert (found[only]['park_ids'], found[only]['picked_park_ids']) == ([5], [5, 15])
    # Новый парк сам попадает под «все» и «все, кроме».
    _q(parks, "INSERT INTO wiki_taxi_parks (id, slug, name, space_id, position) VALUES (20, 'n', 'Новый', %s, 20)",
       (SPACE,))
    found = {item['id']: item for item in _list(parks)}
    assert (found[everyone]['park_ids'][-1], found[but]['park_ids']) == (20, [1, 5, 20])


def test_dates_decide_the_state_and_the_last_day_counts(parks):
    _q(parks, "SET TIME ZONE 'UTC'")
    ids = {
        'running': _create(parks, title='Сегодня последний день',
                           ends_at=_q(parks, "SELECT to_char(CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty', "
                                             "'YYYY-MM-DD') || ' 23:59:59'")[0][0]),
        'planned': _create(parks, title='Потом', starts_at='2099-01-01 00:00:00'),
        'finished': _create(parks, title='Была', ends_at='2026-01-01 23:59:59', starts_at=None),
        'archived': _create(parks, title='Убрана', status='archived'),
    }
    assert [(item['state'], item['id']) for item in _list(parks)] == [
        ('running', ids['running']), ('planned', ids['planned'])]
    assert [(item['state'], item['is_running']) for item in _list(parks, include_archived=True)] == [
        ('running', True), ('planned', False), ('finished', False), ('archived', False)]
    # По номеру — в любом состоянии: правит её тот, кто уже видит архив.
    assert _list(parks, promotion_id=ids['finished'])[0]['state'] == 'finished'


def test_the_neighbour_space_is_closed_from_every_side(parks):
    ours = _create(parks, title='Наша', parks_mode='only', park_ids=[5, 30], city_ids=[901, 902])
    theirs = _create(parks, title='Чужая', parks_mode='all', space_id=2)
    found = _list(parks)
    assert [item['id'] for item in found] == [ours]
    assert (found[0]['picked_park_ids'], found[0]['cities'], found[0]['city_ids']) == ([5], ['Тестбург'], [901])
    # Чужой парк и чужой город не записались вовсе, а не просто не показаны.
    assert _q(parks, 'SELECT park_id FROM wiki_promotion_taxi_parks WHERE promotion_id = %s', (ours,)) == [(5,)]
    assert _q(parks, 'SELECT city_id FROM wiki_promotion_cities WHERE promotion_id = %s', (ours,)) == [(901,)]
    assert _list(parks, promotion_id=theirs) == []
    assert _list(parks, space_id=2)[0]['park_ids'] == [30]


def test_park_pages_count_and_show_only_what_runs_there(parks):
    _create(parks, title='Кроме', park_ids=[13, 14])
    _create(parks, title='Была', park_ids=[13], ends_at='2026-01-01 23:59:59', starts_at=None)
    with parks._get_cursor() as cur:
        counts = {park['slug']: park['promotions_count'] for park in wiki_parks.list_parks(cur, space_id=SPACE)}
        page = wiki_parks.get_park(cur, 'global', space_id=SPACE)
        excluded = wiki_parks.get_park(cur, '2dongelek', space_id=SPACE)
        details = park_cards.load_details(cur, [5], space_id=SPACE)
        bare = park_cards.load_details(cur, [5], space_id=SPACE, promotions=False)
    assert counts == {'itaxi': 1, 'global': 1, '2dongelek': 0, 'tenge-taksi': 0}
    assert [item['summary'] for item in page['promotions']] == ['Первые 20 поездок за 3 дня — 5 000 ₸']
    assert excluded['promotions'] == []
    assert ([item['title'] for item in details['promotions']], bare['promotions']) == (['Кроме'], [])
    text = park_cards.card_text({'id': 5, 'name': 'Global'}, promotions=details['promotions'])
    assert 'Акция парка Global «Кроме», с 01.08.2026: Первые 20 поездок за 3 дня — 5 000 ₸.' in text


def test_the_schema_can_be_applied_twice(parks):
    from wiki import schema as wiki_schema
    kept = _create(parks, title='Осталась', parks_mode='all')
    with parks._get_cursor() as cur:
        wiki_schema.init_wiki_schema(cur)
    assert [item['id'] for item in _list(parks)] == [kept]


# ── Роуты портала ───────────────────────────────────────────────────────────

@pytest.fixture
def portal(parks, monkeypatch):
    from flask import Flask

    from wiki import access as wiki_access
    monkeypatch.setattr(queries, 'spaces_for_user', lambda _c, _ctx, **_k: [SPACE])
    monkeypatch.setattr(wiki_access, 'has_write_capability', lambda capabilities: True)
    monkeypatch.setattr(queries, 'load_access_context', lambda _c, _uid: {
        'user_id': 7, 'otp_role': 'sv', 'department_id': 1, 'direction_id': None, 'job_title': None,
        'wiki_enabled': True, 'headed_department_ids': [], 'group_ids': [], 'wiki_roles': [],
        'access_mode': 'auto', 'has_guest_access': False})
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(build_wiki_blueprint(
        db=parks, require_api_key=lambda f: f, build_cors_preflight_response=lambda: ('', 204),
        resolve_requester=lambda: (7, None, None),
        sensitive_access_granted=lambda _user_id, cursor=None: True, client_ip=lambda: '127.0.0.1'))
    return app.test_client()


FORM = {'title': 'Быстрый старт', 'condition': 'Первые 20 поездок за 3 дня', 'reward_amount': '5 000',
        'reward_text': '', 'parks_mode': 'except', 'picked_park_ids': [13, 14], 'city_ids': [],
        'audience': ['new'], 'profiles': [], 'starts_at': '2026-08-01', 'ends_at': '',
        'how_to_join': 'Подключает оператор', 'operator_notes': 'CRM → Акции'}


def test_create_edit_archive_and_return(portal, parks):
    created = portal.post(URL, json=FORM)
    assert created.status_code == 201, created.get_json()
    promo_id = created.get_json()['id']
    listed = portal.get(URL).get_json()
    item = listed['items'][0]
    assert (item['id'], item['reward_amount'], item['reward_text'], item['park_ids'], item['state']) == (
        promo_id, 5000, None, [1, 5], 'running')
    assert (item['updated_by_name'], listed['can_manage']) == ('Редактор', True)
    assert [entry['value'] for entry in listed['vocabulary']['audience']] == ['new', 'returning', 'active']
    # Правка одних городов — тоже правка: дата и автор обновляются.
    _q(parks, "UPDATE wiki_promotions SET updated_at = '2026-01-01', updated_by = NULL, created_by = NULL")
    assert portal.patch('%s/%s' % (URL, promo_id), json={'city_ids': [901]}).status_code == 200
    item = portal.get(URL).get_json()['items'][0]
    assert (item['cities'], item['updated_by_name'], item['condition']) == (
        ['Тестбург'], 'Редактор', FORM['condition'])
    assert not item['updated_at'].startswith('Thu, 01 Jan 2026')
    assert portal.delete('%s/%s' % (URL, promo_id)).get_json() == {'status': 'archived'}
    assert portal.get(URL).get_json()['items'][0]['state'] == 'archived'
    assert portal.patch('%s/%s' % (URL, promo_id), json={'status': 'active'}).status_code == 200
    actions = [row[0] for row in _q(parks, "SELECT action FROM wiki_audit_log WHERE entity_type = 'promotion' ORDER BY id")]
    assert actions == ['promotion.create', 'promotion.update', 'promotion.archive', 'promotion.update']


def test_refusals_are_the_same_for_create_and_edit(portal, parks):
    promo_id = portal.post(URL, json=FORM).get_json()['id']
    address = '%s/%s' % (URL, promo_id)
    for change, word in (({'title': ''}, 'название'), ({'condition': ' '}, 'Условие'),
                         ({'reward_amount': None, 'reward_text': None}, 'награду'),
                         ({'picked_park_ids': []}, 'парки'), ({'ends_at': '2026-07-01'}, 'раньше')):
        fresh = portal.post(URL, json=dict(FORM, title=change.get('title', 'Другая'), **{
            key: value for key, value in change.items() if key != 'title'}))
        edited = portal.patch(address, json=change)
        for response in (fresh, edited):
            assert response.status_code == 400, (change, response.get_json())
            assert word in response.get_json()['error']
    assert 'уже есть' in portal.post(URL, json=dict(FORM, title='быстрый СТАРТ')).get_json()['error']
    assert portal.patch(address, json={'title': 'Быстрый старт'}).status_code == 200      # сама себе не мешает
    assert portal.patch(address, json={}).status_code == 400
    assert portal.patch(URL + '/99999', json={'title': 'Нет'}).status_code == 404
    theirs = _create(parks, title='Чужая', parks_mode='all', space_id=2)
    assert portal.patch('%s/%s' % (URL, theirs), json={'title': 'Моя'}).status_code == 404
    assert portal.delete('%s/%s' % (URL, theirs)).status_code == 404
    assert len(_list(parks, include_archived=True)) == 1
    # Название занято только среди живых: архивную можно завести заново.
    portal.delete(address)
    assert portal.post(URL, json=FORM).status_code == 201


# ── Ручка партнёра и событие ────────────────────────────────────────────────

def _partner(db):  # noqa: F811
    from flask import Flask
    app = Flask(__name__)
    app.config['TESTING'] = True
    app.register_blueprint(build_knowledge_blueprint(db=db, client_ip=lambda: '203.0.113.7', environ={},
                                                     portal_url=PORTAL))
    return app.test_client()


def _subscribe(db, key_id, events):  # noqa: F811
    _q(db, """INSERT INTO partner_webhooks (key_id, scope, url, secret, events)
              VALUES (%s, 'knowledge', 'https://api.syntony.example/icore', 'secret-0123456789abcdef', %s)""",
       (key_id, events))


def test_the_door_gives_the_park_its_promotions(parks):
    _create(parks, title='Кроме', park_ids=[13, 14], operator_notes='CRM → Акции', audience=['new'])
    _create(parks, title='Только Тестбург', parks_mode='all', city_ids=[901])
    _create(parks, title='Была', parks_mode='all', ends_at='2026-01-01 23:59:59', starts_at=None)
    _create(parks, title='Убрана', parks_mode='all', status='archived')
    _key_row, secret = _key(parks)
    client = _partner(parks)
    headers = {partner_keys.HEADER: secret}

    def names(query):
        payload = client.get('/api/knowledge/promotions' + query, headers=headers).get_json()
        return [item['name'] for item in payload['promotions']]

    assert names('?park_id=5') == ['Кроме', 'Только Тестбург']
    assert names('?park_id=13') == ['Только Тестбург']
    assert names('?park_id=5&city=тестбург') == ['Кроме', 'Только Тестбург']
    assert names('?park_id=5&city=Астана') == ['Кроме']
    assert names('') == ['Кроме', 'Только Тестбург']
    response = client.get('/api/knowledge/promotions?park_id=5', headers=headers)
    assert 'CRM' not in response.get_data(as_text=True)
    assert response.get_json()['promotions'][0]['parks_excluded'] == [13, 14]
    # Парк другого пространства для ключа не существует.
    assert client.get('/api/knowledge/promotions?park_id=30', headers=headers).status_code == 404


def test_the_event_goes_only_to_those_who_named_it(parks):
    _create(parks, title='Первая', parks_mode='all')
    old, _secret = _key(parks)
    new, _secret = _key(parks)
    _subscribe(parks, old['id'], [])
    _subscribe(parks, new['id'], ['articles.changed', 'promotions.changed'])
    assert promotions.watch(parks, portal_url=PORTAL) == 1
    event, payload = _events(parks)[-1]
    assert (event, [item['name'] for item in payload['promotions']]) == ('promotions.changed', ['Первая'])
    assert payload['changes']['added'] == [payload['promotions'][0]['id']]
    assert promotions.watch(parks, portal_url=PORTAL) == 0          # без изменений — тишина
    second = _create(parks, title='Вторая', parks_mode='all')
    assert promotions.watch(parks, portal_url=PORTAL) == 1
    assert _events(parks)[-1][1]['changes'] == {'added': [second], 'updated': [], 'removed': []}
    # Акция закончилась — событие приходит без единой правки. Часы базы не подвинуть,
    # поэтому двигаем срок в обход формы.
    _q(parks, "UPDATE wiki_promotions SET ends_at = '2026-01-01' WHERE id = %s", (second,))
    assert promotions.watch(parks, portal_url=PORTAL) == 1
    assert _events(parks)[-1][1]['changes']['removed'] == [second]
    # Список статей живёт своей отметкой и акциям не мешает.
    assert catalog.watch(parks, portal_url=PORTAL) == 2
    feeds = _q(parks, 'SELECT feed FROM partner_feed_state WHERE key_id = %s ORDER BY feed', (new['id'],))
    assert [row[0] for row in feeds] == ['knowledge.articles', 'knowledge.promotions']


def test_the_search_brings_the_records_of_the_park(parks):
    from knowledge_api import search
    _create(parks, title='Быстрый старт', park_ids=[13, 14], audience=['new'])
    _create(parks, title='iPhone-марафон', parks_mode='only', park_ids=[1], reward_amount=None,
            reward_text='промокоды', condition='15 заказов — один купон')
    key, _secret = _key(parks)

    def ask(question, park_id):
        with parks._get_cursor() as cur:
            return search.run(cur, key=key, question=question, park_id=park_id, embed=lambda _q: None)

    result = ask('бонус за 20 поездок 5000 тысяч?', 1)
    found = [(item['kind'], item['heading']) for item in result['fragments'] if item['kind'] == 'promotion']
    assert found == [('promotion', 'Быстрый старт'), ('promotion', 'iPhone-марафон')]
    assert [item['heading'] for item in ask('какие акции?', 5)['fragments'] if item['kind'] == 'promotion'] == [
        'Быстрый старт']
    assert [item for item in ask('какие акции?', 14)['fragments'] if item['kind'] == 'promotion'] == []
    version = result['kb_version']
    assert version and version == ask('какие акции?', 5)['kb_version']
    _create(parks, title='Ещё одна', parks_mode='all')
    assert ask('какие акции?', 5)['kb_version'] != version


def test_a_private_article_is_closed_in_every_door(parks):
    """Пароль появился в открытой статье — её нет ни в списке, ни текстом, ни в поиске."""
    from knowledge_api import private, search
    private._known.clear()
    key, secret = _key(parks)
    client = _partner(parks)
    headers = {partner_keys.HEADER: secret}

    def listed():
        return [item['id'] for item in client.get('/api/knowledge/articles', headers=headers).get_json()['articles']]

    assert 101 in listed()
    _q(parks, "UPDATE wiki_articles SET content = '<p>Пароль: q7fd2kx9</p>', content_plain = 'Пароль: q7fd2kx9', "
              "updated_at = '2026-12-17 15:00:00' WHERE id = 101")
    assert 101 not in listed()
    assert client.get('/api/knowledge/articles/101', headers=headers).status_code == 404
    with parks._get_cursor() as cur:
        result = search.run(cur, key=key, question='Информация по СМЗ пароль', park_id=5, embed=lambda _q: None)
    assert 101 not in {item['article_id'] for item in result['fragments']}
    private._known.clear()


def test_the_journal_keeps_what_was_asked_and_how_many_given(parks):
    _create(parks, title='Кроме', park_ids=[13, 14])
    _key_row, secret = _key(parks)
    _partner(parks).get('/api/knowledge/promotions?park_id=5', headers={partner_keys.HEADER: secret})
    endpoint, outcome, summary, details = _q(
        parks, 'SELECT endpoint, outcome, summary, details FROM partner_key_calls ORDER BY id DESC LIMIT 1')[0]
    details = details if isinstance(details, dict) else json.loads(details)
    assert (endpoint, outcome, summary) == ('/api/knowledge/promotions', 'ok', 'акции парка «Global»: 1')
    assert (details['park_id'], details['count']) == (5, 1)
