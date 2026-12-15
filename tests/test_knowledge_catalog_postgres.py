# -*- coding: utf-8 -*-
"""Список статей ручки знаний настоящим SQL: периметр, архив, места, сверка, ручки.

KNOWLEDGE_CATALOG_TEST_PORT — порт локального Postgres (своя схема со случайным
именем, в конце удаляется; ни боевых учёток, ни импорта приложения). Схемы — те же,
что на проде: wiki/schema.py и partner_keys/schema.py целиком, поверх четырёх
таблиц-заглушек. Запуск:

    KNOWLEDGE_CATALOG_TEST_PORT=55437 python -m pytest tests/test_knowledge_catalog_postgres.py

Что сторожится:
* в списке ровно опубликованные статьи периметра оператора отдела ключа (те же,
  что у поиска) без архива: снятые («В архиве», «Устарела»), архивные по тумблеру
  и по ярлыку в названии, черновик, строгая, с рубильником ai_opt_out (и под
  закрытым разделом), статья чужого отдела — нет (владелец 16.12.2026: «чтобы в
  ручке не было архивных»);
* места статьи — только в разделах, открытых оператору, путь от верхнего раздела;
  статья без разделов (классификатор, выданный ролям) — в списке без мест;
* версия не зависит от времени сборки и меняется от правки строки;
* сверка: без подписки — ничего; первое событие после подписки — весь список, все
  в added; без изменений — тишина; правка, архив, закрытие доступа, новая статья —
  событие с перечнем; отозванный ключ — ничего; забытое — снова весь список; две
  сверки одного ключа разом не идут (замок ключа);
* ручки на живой схеме: подписка сразу ставит в очередь весь список, список с ETag и 304;
* текст статьи: у опубликованных из списка — те же поля и text без архивных
  разделов, у снятых, архивных, закрытых и чужих — 404; правка текста меняет и
  метку, и список.

Статьи и отделы выдуманы.
"""

import contextlib
import gzip
import json
import os
import uuid

import pytest

from knowledge_api import catalog
from partner_keys import keys as partner_keys
from partner_keys import schema as partner_schema
from wiki import schema as wiki_schema

PORT = os.environ.get('KNOWLEDGE_CATALOG_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (KNOWLEDGE_CATALOG_TEST_PORT)')

SZOV, OP = 1, 2
SPACE = 1            # пространство заводит сама схема вики (igroup)
CLASSIFIER = 1       # и статью «Классификатор авто» без разделов, выданную ролям
PORTAL = 'https://icorehub.kz'
UPDATED = '2026-12-01 10:00:00'

STUBS = '''
    CREATE TABLE departments (id integer PRIMARY KEY, name text NOT NULL, code text,
                              is_active boolean DEFAULT TRUE);
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, role text, department_id integer,
                        status text DEFAULT 'working');
    CREATE TABLE user_sessions (session_id uuid PRIMARY KEY);
    CREATE TABLE lms_courses (id integer PRIMARY KEY);
'''

# id, родитель, название, slug, рубильник ai_opt_out
SECTIONS = [
    (10, None, 'Общий отдел', 'common', False),
    (11, 10, 'Общий сотрудник', 'common-staff', False),
    (12, 11, 'Старая вики', 'old-wiki', True),
    (20, None, 'Коммерческий отдел', 'commercial', False),
    (21, 20, 'СЗоВ', 'szov', False),
    (22, 21, 'Оператор', 'szov-operator', False),
    (23, 20, 'ОП', 'op', False),
]
# раздел → отделы, которым он открыт на чтение (с подразделами)
RULES = [(11, SZOV), (11, OP), (22, SZOV), (23, OP)]

# id, slug, название, статус, выпускалась ли, разделы, поля сверх
ARTICLES = [
    (101, 'smz', 'Информация по СМЗ', 'published', True, [11], {}),
    (102, 'akcii', 'Все акции', 'published', True, [22, 23], {}),
    (103, 'op-script', 'Скрипт ОП', 'published', True, [23], {}),
    (104, 'ofisy', 'Адреса офисов', 'archived', True, [11], {}),
    (105, 'reglament', 'Регламент смены', 'expired', True, [22], {}),
    (106, 'mezhgorod', 'Тариф «Межгород»', 'archived', False, [11], {}),
    (107, 'chernovik', 'Черновик', 'draft', False, [11], {}),
    (108, 'people-only', 'Только людям', 'published', True, [11], {'ai_opt_out': True}),
    (109, 'strict', 'Строгая', 'published', True, [11], {'strict_mode': True}),
    (110, 'arch-akcii', 'Архивные акции TEZ', 'published', True, [11], {}),
    (111, 'rozygryshi', 'Прошлые розыгрыши', 'published', True, [11], {'historical': True}),
    (112, 'old', 'Старая статья', 'published', True, [12], {}),
    (113, 'closed-archived', 'Закрытая в архиве', 'archived', True, [11], {'ai_opt_out': True}),
]
SZOV_LIST = [CLASSIFIER, 101, 102]
OP_LIST = [CLASSIFIER, 101, 102, 103]
# В архиве, «Устарела», архивная по ярлыку в названии и по тумблеру редактора.
ARCHIVE = [104, 105, 110, 111]


class _Db:
    def __init__(self, schema):
        self.schema = schema

    def connect(self):
        import psycopg2
        conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres',
                                connect_timeout=3)
        with conn.cursor() as cur:
            cur.execute('SET search_path TO ' + self.schema + ', public')
            cur.execute("SET statement_timeout TO '20s'")
        conn.commit()
        return conn

    @contextlib.contextmanager
    def _get_cursor(self):
        conn = self.connect()
        cur = conn.cursor()
        try:
            yield cur
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()
            conn.close()


def _seed(cur):
    cur.execute("INSERT INTO departments (id, name, code) VALUES (1, 'СЗоВ', 'szov'), (2, 'ОП', 'op')")
    cur.execute('INSERT INTO wiki_space_departments (space_id, department_id) VALUES (%s, 1), (%s, 2)',
                (SPACE, SPACE))
    for section_id, parent, name, slug, opt_out in SECTIONS:
        cur.execute('INSERT INTO wiki_sections (id, space_id, parent_section_id, name, slug, ai_opt_out) '
                    'VALUES (%s, %s, %s, %s, %s, %s)', (section_id, SPACE, parent, name, slug, opt_out))
    for section_id, department in RULES:
        cur.execute("INSERT INTO wiki_section_access_rules (section_id, subject_type, subject_id, can_read) "
                    "VALUES (%s, 'department', %s, TRUE)", (section_id, department))
    for article_id, slug, title, status, released, sections, extra in ARTICLES:
        _article(cur, article_id, slug, title, status, released, sections, **extra)


def _article(cur, article_id, slug, title, status, released, sections, **extra):
    fields = {'id': article_id, 'slug': slug, 'title': title, 'status': status,
              'published_at': '2026-11-01 09:00:00' if released else None, 'updated_at': UPDATED}
    fields.update(extra)
    names = sorted(fields)
    cur.execute('INSERT INTO wiki_articles (%s) VALUES (%s)' % (', '.join(names), ', '.join(['%s'] * len(names))),
                [fields[name] for name in names])
    for section_id in sections:
        cur.execute('INSERT INTO wiki_article_sections (article_id, section_id) VALUES (%s, %s)',
                    (article_id, section_id))


@pytest.fixture
def db(monkeypatch):
    # Проверка ключа смотрит таблицы в public (partner_keys.schema), а тест — в своей схеме.
    monkeypatch.setattr(partner_schema, 'schema_is_ready', lambda cursor: True)
    schema = 't_kb_catalog_' + uuid.uuid4().hex
    base = _Db(schema)
    admin = base.connect()
    # Одной транзакцией, как на старте пода: схема вики ставит свои савпоинты.
    with admin.cursor() as cur:
        cur.execute('CREATE SCHEMA ' + schema)
        cur.execute('SET search_path TO ' + schema + ', public')
        cur.execute(STUBS)
        wiki_schema.init_wiki_schema(cur)
        partner_schema.init_partner_keys_schema(cur)
        # Схема ключей идемпотентна: второй прогон (старт следующего пода) ничего не ломает.
        partner_schema.init_partner_keys_schema(cur)
        _seed(cur)
    admin.commit()
    try:
        yield base
    finally:
        admin.rollback()
        with admin.cursor() as cur:
            cur.execute('DROP SCHEMA ' + schema + ' CASCADE')
        admin.commit()
        admin.close()


def _q(db, sql, params=None):
    with db._get_cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall() if cur.description else None


def _key(db, *, department=SZOV, scopes=('knowledge',), subscribe=False):
    secret = partner_keys.generate()
    with db._get_cursor() as cur:
        cur.execute("""
            INSERT INTO partner_keys (name, key_hash, key_mark, scopes, otp_role, department_id)
            VALUES ('Syntony', %s, %s, %s, 'operator', %s) RETURNING id""",
                    (partner_keys.digest(secret), partner_keys.mark(secret), list(scopes), department))
        key_id = cur.fetchone()[0]
    if subscribe:
        _subscribe(db, key_id)
    key = {'id': key_id, 'name': 'Syntony', 'mark': partner_keys.mark(secret), 'otp_role': 'operator',
           'department_id': department}
    return key, secret


def _subscribe(db, key_id):
    _q(db, """INSERT INTO partner_webhooks (key_id, scope, url, secret, events)
              VALUES (%s, 'knowledge', 'https://api.syntony.example/icore/articles',
                      'secret-0123456789abcdef', '{}')""", (key_id,))


def _build(db, key):
    with db._get_cursor() as cur:
        return catalog.build(cur, key=key, portal_url=PORTAL)


def _events(db):
    rows = _q(db, 'SELECT o.event, o.payload FROM partner_webhook_outbox o ORDER BY o.id')
    return [(event, payload if isinstance(payload, dict) else json.loads(payload)) for event, payload in rows]


def _by_id(document):
    return {entry['id']: entry for entry in document['articles']}


# ── Что в списке ────────────────────────────────────────────────────────────────

def test_the_list_is_the_operator_perimeter_without_archive(db):
    key, _secret = _key(db)
    document = _build(db, key)
    assert [entry['id'] for entry in document['articles']] == SZOV_LIST
    assert document['count'] == len(SZOV_LIST)
    articles = _by_id(document)
    assert articles[101]['url'] == 'https://icorehub.kz/?view=wiki&article=smz'
    assert {(entry['status'], entry['historical']) for entry in articles.values()} == {
        ('published', False)}
    assert all(entry['parks'] is None for entry in articles.values())
    assert articles[101]['updated_at'] == '2026-12-01T10:00:00+05:00'


def test_places_are_only_where_the_operator_sees_them(db):
    key, _secret = _key(db)
    articles = _by_id(_build(db, key))
    assert articles[102]['sections'] == [
        {'id': 22, 'section': 'Коммерческий отдел', 'subsection': 'Оператор',
         'path': ['Коммерческий отдел', 'СЗоВ', 'Оператор']}]
    assert articles[101]['sections'] == [
        {'id': 11, 'section': 'Общий отдел', 'subsection': 'Общий сотрудник',
         'path': ['Общий отдел', 'Общий сотрудник']}]
    # Классификатор выдан ролям правилом на статью — в списке, но без мест.
    assert articles[CLASSIFIER]['sections'] == []
    assert articles[CLASSIFIER]['status'] == 'published'


def test_another_department_gets_its_own_list(db):
    key, _secret = _key(db, department=OP)
    articles = _by_id(_build(db, key))
    assert sorted(articles) == OP_LIST
    assert articles[102]['sections'] == [
        {'id': 23, 'section': 'Коммерческий отдел', 'subsection': 'ОП', 'path': ['Коммерческий отдел', 'ОП']}]


def test_archive_is_neither_listed_nor_readable(db):
    """Снятые, архивные по ярлыку («Архивные акции TEZ») и по тумблеру — ни в
    списке, ни текстом."""
    key, _secret = _key(db)
    articles = _by_id(_build(db, key))
    assert not set(ARCHIVE) & set(articles)
    for article_id in ARCHIVE:
        assert _read(db, key, article_id) is None, article_id


def test_version_is_the_content_not_the_moment(db):
    key, _secret = _key(db)
    first = _build(db, key)
    second = _build(db, key)
    assert first['version'] == second['version']
    assert second['generated_at'] > first['generated_at']
    _q(db, "UPDATE wiki_articles SET title = 'Информация по СМЗ (2026)' WHERE id = 101")
    assert _build(db, key)['version'] != first['version']


# ── Сверка и событие ─────────────────────────────────────────────────────────────

def test_without_a_subscription_nothing_is_sent(db):
    _key(db)
    assert catalog.watch(db, portal_url=PORTAL) == 0
    assert _events(db) == []
    assert _q(db, 'SELECT count(*) FROM partner_feed_state') == [(0,)]


def test_the_list_follows_every_change_and_stays_quiet_otherwise(db):
    key, _secret = _key(db, subscribe=True)

    assert catalog.watch(db, portal_url=PORTAL) == 1
    events = _events(db)
    assert [event for event, _payload in events] == ['articles.changed']
    first = events[0][1]
    assert [entry['id'] for entry in first['articles']] == SZOV_LIST
    assert first['changes'] == {'added': SZOV_LIST, 'updated': [], 'removed': []}
    assert _q(db, 'SELECT key_id, feed, version FROM partner_feed_state') == [
        (key['id'], 'knowledge.articles', first['version'])]

    # Ничего не менялось — ни события, ни новой строки очереди.
    assert catalog.watch(db, portal_url=PORTAL) == 0
    assert len(_events(db)) == 1

    _q(db, "UPDATE wiki_articles SET title = 'Информация по СМЗ (2026)' WHERE id = 101")
    assert catalog.watch(db, portal_url=PORTAL) == 1
    assert _events(db)[-1][1]['changes'] == {'added': [], 'updated': [101], 'removed': []}

    # Убрали в архив — из списка пропала, у партнёра она в removed.
    _q(db, "UPDATE wiki_articles SET status = 'archived' WHERE id = 102")
    assert catalog.watch(db, portal_url=PORTAL) == 1
    payload = _events(db)[-1][1]
    assert payload['changes'] == {'added': [], 'updated': [], 'removed': [102]}
    assert 102 not in _by_id(payload)

    # Статью унесли в раздел другого отдела — у оператора её больше нет.
    _q(db, 'DELETE FROM wiki_article_sections WHERE article_id = 101')
    _q(db, 'INSERT INTO wiki_article_sections (article_id, section_id) VALUES (101, 23)')
    assert catalog.watch(db, portal_url=PORTAL) == 1
    assert _events(db)[-1][1]['changes'] == {'added': [], 'updated': [], 'removed': [101]}

    with db._get_cursor() as cur:
        _article(cur, 114, 'novaya', 'Новая инструкция', 'published', True, [22])
    assert catalog.watch(db, portal_url=PORTAL) == 1
    payload = _events(db)[-1][1]
    assert payload['changes'] == {'added': [114], 'updated': [], 'removed': []}
    assert payload['count'] == 2                     # классификатор и новая

    # Тумблер «Сведения уже не действуют» — статья уходит из ручки.
    _q(db, 'UPDATE wiki_articles SET historical = TRUE WHERE id = 114')
    assert catalog.watch(db, portal_url=PORTAL) == 1
    assert _events(db)[-1][1]['changes'] == {'added': [], 'updated': [], 'removed': [114]}

    _q(db, "UPDATE partner_keys SET revoked_at = now() WHERE id = %s", (key['id'],))
    _q(db, "UPDATE wiki_articles SET title = 'Скрипт ОП 2026' WHERE id = 103")
    assert catalog.watch(db, portal_url=PORTAL) == 0
    assert len(_events(db)) == 6


def test_a_key_without_the_door_or_with_the_subscription_off_gets_nothing(db):
    key, _secret = _key(db, scopes=('sign_links',))
    _subscribe(db, key['id'])
    other, _secret = _key(db, subscribe=True)
    _q(db, 'UPDATE partner_webhooks SET enabled = FALSE WHERE key_id = %s', (other['id'],))
    assert catalog.watch(db, portal_url=PORTAL) == 0
    assert _events(db) == []


def test_forgotten_key_gets_the_whole_list_again(db):
    key, _secret = _key(db, subscribe=True)
    assert catalog.watch(db, portal_url=PORTAL) == 1
    with db._get_cursor() as cur:
        catalog.forget(cur, key['id'])
    assert catalog.watch(db, portal_url=PORTAL) == 1
    events = _events(db)
    assert len(events) == 2
    assert events[1][1]['changes'] == {'added': SZOV_LIST, 'updated': [], 'removed': []}
    assert events[1][1]['version'] == events[0][1]['version']


def test_two_syncs_of_one_key_do_not_run_together(db):
    import psycopg2
    key, _secret = _key(db, subscribe=True)
    holder = db.connect()
    waiter = db.connect()
    try:
        with holder.cursor() as cur:
            assert catalog.sync(cur, key, portal_url=PORTAL) == 1      # замок ключа держится до коммита
        with waiter.cursor() as cur:
            cur.execute("SET lock_timeout TO '300ms'")
            with pytest.raises(psycopg2.errors.LockNotAvailable):
                catalog.sync(cur, key, portal_url=PORTAL)
        waiter.rollback()
        holder.commit()
        with waiter.cursor() as cur:
            assert catalog.sync(cur, key, portal_url=PORTAL) == 0      # первый уже отправил этот список
        waiter.commit()
    finally:
        holder.close()
        waiter.close()
    assert len(_events(db)) == 1


# ── Текст статьи ─────────────────────────────────────────────────────────────────

def _read(db, key, article_id):
    with db._get_cursor() as cur:
        return catalog.read_article(cur, article_id, key=key, portal_url=PORTAL)


def test_every_published_article_of_the_list_gives_the_same_entry_with_its_text(db):
    key, _secret = _key(db)
    _q(db, """UPDATE wiki_articles SET summary = 'Что проверить.',
                     content = '<h1>Шаги</h1><ul data-variant="crosses"><li><p>Сообщать код</p></li></ul>
                                <p><a href="?view=wiki&amp;article=akcii">Акции</a></p>' WHERE id = 101""")
    # «Все акции»: действующая таблица под жирной подписью и архив под h4 в заметке.
    _q(db, """UPDATE wiki_articles SET content = '<h1>Розыгрыши</h1><p>Розыгрыш iPhone до конца года.</p>
                     <p><strong>Актуальные акции 2026</strong></p>
                     <table><tr><th>Название</th></tr><tr><td>Быстрый старт</td></tr></table>
                     <h1>Акции СМЗ</h1><div data-wiki-block="note"><h4>ВСЕ ПАРКИ АРХИВ</h4>
                     <p><strong>Техподдержка не предлагает</strong></p></div>
                     <table><tr><th>Название</th></tr><tr><td>Лимонопад</td></tr></table>' WHERE id = 102""")
    for entry in _build(db, key)['articles']:
        article = _read(db, key, entry['id'])
        text = article.pop('text')
        assert article == entry
        if entry['id'] == 101:
            assert text == ('Что проверить.\n\n# Шаги\n\n- ✕ Сообщать код\n\n'
                            '[Акции](https://icorehub.kz/?view=wiki&article=akcii)')
        if entry['id'] == 102:
            assert 'Быстрый старт' in text and 'Актуальные акции 2026' in text
            for archived in ('Лимонопад', 'АРХИВ', 'Акции СМЗ', 'Техподдержка'):
                assert archived not in text, archived


def test_closed_articles_do_not_exist_for_the_key(db):
    key, _secret = _key(db)
    # Чужой отдел, снятые, черновики, с рубильником, строгая, под закрытым разделом, несуществующая.
    for article_id in (103, 104, 105, 106, 107, 108, 109, 110, 111, 112, 113, 999999):
        assert _read(db, key, article_id) is None, article_id
    op_key, _secret = _key(db, department=OP)
    assert _read(db, op_key, 103)['title'] == 'Скрипт ОП'
    _q(db, 'DELETE FROM wiki_article_sections WHERE article_id = 101')
    assert _read(db, key, 101) is None


def test_an_article_withdrawn_between_the_two_reads_is_not_handed_over(db, monkeypatch):
    # Периметр посчитан, а статью в этот миг убрали в архив: текста уже нет.
    key, _secret = _key(db)
    monkeypatch.setattr(catalog.perimeter, 'scope', lambda cursor, ctx, space_id: {
        'article_ids': {101, 104}, 'section_ids': {11}})
    assert _read(db, key, 101)['id'] == 101
    assert _read(db, key, 104) is None


def test_an_edit_of_the_text_reaches_the_list_the_event_and_the_tag(db):
    from wiki import edit as wiki_edit
    key, _secret = _key(db, subscribe=True)
    assert catalog.watch(db, portal_url=PORTAL) == 1
    before = _read(db, key, 101)
    _q(db, "INSERT INTO users (id, name, role) VALUES (1, 'Редактор', 'admin')")
    with db._get_cursor() as cur:
        wiki_edit.update_article(cur, 101, {'content': '<p>Новый порядок</p>'}, editor_id=1,
                                 session_id=None, comment='правка')
    after = _read(db, key, 101)
    assert after['text'] == 'Новый порядок'
    assert after['updated_at'] > before['updated_at']
    assert catalog.version_of(after) != catalog.version_of(before)
    # Партнёр узнаёт о правке из события и забирает текст снова.
    assert catalog.watch(db, portal_url=PORTAL) == 1
    assert _events(db)[-1][1]['changes'] == {'added': [], 'updated': [101], 'removed': []}


# ── Ручки на живой схеме ─────────────────────────────────────────────────────────

def test_routes_subscribe_send_the_list_at_once_and_answer_304(db, monkeypatch):
    flask = pytest.importorskip('flask')
    from knowledge_api import routes
    from partner_keys import webhooks as partner_webhooks

    monkeypatch.setattr(partner_webhooks, 'wake', lambda: None)
    key, secret = _key(db)
    app = flask.Flask(__name__)
    # Как в монолите: сжатие ставится первым и отрабатывает последним; клиент просит gzip.
    from common import http_compression
    http_compression.install(app)
    app.register_blueprint(routes.build_knowledge_blueprint(db=db, client_ip=lambda: '203.0.113.7',
                                                            environ={}, portal_url=PORTAL))
    client = app.test_client()
    headers = {partner_keys.HEADER: secret, 'Accept-Encoding': 'gzip'}

    response = client.put('/api/knowledge/webhook', headers=headers,
                          json={'url': 'https://api.syntony.example/icore/articles'})
    assert response.status_code == 200
    assert response.get_json()['secret']
    events = _events(db)
    assert [event for event, _payload in events] == ['articles.changed']
    assert [entry['id'] for entry in events[0][1]['articles']] == SZOV_LIST
    # Сторож этот список второй раз не шлёт.
    assert catalog.watch(db, portal_url=PORTAL) == 0

    response = client.get('/api/knowledge/articles', headers=headers)
    assert response.status_code == 200
    assert response.headers['Content-Encoding'] == 'gzip'
    document = json.loads(gzip.decompress(response.get_data()))
    assert document['version'] == events[0][1]['version']
    assert response.headers['ETag'] == '"%s-gzip"' % document['version']

    response = client.get('/api/knowledge/articles',
                          headers=dict(headers, **{'If-None-Match': response.headers['ETag']}))
    assert response.status_code == 304
    assert response.get_data() == b''

    response = client.get('/api/knowledge/articles/101', headers={partner_keys.HEADER: secret})
    assert response.status_code == 200
    assert response.get_json() == dict(_by_id(document)[101], text='')
    assert client.get('/api/knowledge/articles/104', headers={partner_keys.HEADER: secret}).status_code == 404

    # Повторная подписка (новый адрес) — снова весь список, приёмник новый.
    response = client.put('/api/knowledge/webhook', headers=headers,
                          json={'url': 'https://api.syntony.example/icore/v2/articles'})
    assert response.status_code == 200
    assert len(_events(db)) == 2

    calls = _q(db, 'SELECT endpoint, outcome, http_status FROM partner_key_calls ORDER BY id')
    assert calls == [('/api/knowledge/webhook', 'ok', 200), ('/api/knowledge/articles', 'ok', 200),
                     ('/api/knowledge/articles', 'not_modified', 304), ('/api/knowledge/articles/101', 'ok', 200),
                     ('/api/knowledge/articles/104', 'bad_request', 404), ('/api/knowledge/webhook', 'ok', 200)]
