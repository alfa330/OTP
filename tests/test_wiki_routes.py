# -*- coding: utf-8 -*-
"""Гейтинг прав на уровне HTTP раздела «Вики».

Проверяем не SQL, а то, что декоратор wiki_route действительно закрывает
эндпоинты: оператор не должен уметь ни создать раздел, ни выдать себе правило,
ни прочитать журнал. В оригинальной вике управление правилами не имело CRUD
вообще — единственным писателем был сид, поэтому проверять там было нечего;
у нас эндпоинты есть, и их гейтинг надо фиксировать тестом.

Отдельно проверяется граница главы отдела: админ с возглавляемым отделом НЕ
является глобальным админом (штатное правило портала), и структуру чужого
отдела править не может.
"""

import datetime
import sys
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:
    from flask import Flask
except ImportError:  # pragma: no cover
    Flask = None

from wiki import articles as wiki_articles  # noqa: E402
from wiki import queries, structure  # noqa: E402
from wiki.routes import build_wiki_blueprint  # noqa: E402


def make_context(role, *, wiki_roles=(), headed=(), department_id=None, mode='auto'):
    return {
        'user_id': 42,
        'otp_role': role,
        'department_id': department_id,
        'direction_id': None,
        'headed_department_ids': list(headed),
        'group_ids': [],
        'wiki_roles': list(wiki_roles),
        'access_mode': mode,
    }


ADMIN_ROLE = {'id': 5, 'code': 'wiki_admin', 'can_read': True, 'can_create': True,
              'can_edit': True, 'can_delete': True, 'can_publish': True,
              'can_approve': True, 'can_manage_users': True,
              'can_manage_structure': True, 'can_manage_access': True}


class _RouteHarness:
    """Поднимает блюпринт вики на подменённом курсоре. Общий для наборов ниже.

    Вынесен из WikiRouteGuardTest намеренно: наследование от чужого TestCase
    тянет за собой и все его тесты, и они начинают исполняться дважды.
    """

    def build(self, context, granted=None, spaces=(11,), manage_sections=()):
        """granted — права, УЖЕ выписанные человеку правилами (см.
        queries.granted_rule_rights). Заглушка обязательна: курсор здесь один на
        все запросы и отвечает всем одними и теми же строками, а расчёт
        способностей ходит в базу первым — без подмены он разобрал бы чужую
        выдачу как свою и сдвинул нумерацию execute().

        spaces — пространства, доступные человеку. Тоже заглушкой, и по той же
        причине: справочники парков и офисов начинаются с request_space, а
        настоящий spaces_for_user на этом курсоре вернул бы пустой список — и
        каждый роут отвечал бы 403 «нет пространства» ДО гейта прав, то есть
        наборы ниже проверяли бы не то, что написано в их названиях. Пустой
        кортеж передают там, где проверяют как раз саму границу.

        manage_sections — разделы, внутри которых человеку выдано право строить
        дерево (тумблер правила «Может заводить подразделы», см.
        queries.manage_section_ids). По умолчанию пусто: подавляющее
        большинство наборов проверяет как раз отказ. Заглушка обязательна по
        той же причине, что и у granted, — настоящий запрос на MagicMock-курсоре
        сдвинул бы нумерацию execute() у всех, кто её считает."""
        cursor = MagicMock()
        cursor.fetchone.return_value = None
        cursor.fetchall.return_value = []
        cursor.rowcount = 0

        db = MagicMock()

        @contextmanager
        def _get_cursor():
            yield cursor

        db._get_cursor = _get_cursor

        self._orig_load = queries.load_access_context
        queries.load_access_context = lambda _cursor, _uid: dict(context)
        self.addCleanup(setattr, queries, 'load_access_context', self._orig_load)

        self._orig_granted = queries.granted_rule_rights
        queries.granted_rule_rights = lambda _c, _s, _u: (dict(granted or {}), [])
        self.addCleanup(setattr, queries, 'granted_rule_rights', self._orig_granted)

        self._orig_manage = queries.manage_section_ids
        queries.manage_section_ids = lambda _c, _ctx, _s: frozenset(manage_sections)
        self.addCleanup(setattr, queries, 'manage_section_ids', self._orig_manage)

        self._orig_spaces = queries.spaces_for_user
        # **_k — под include_guest: справочники спрашивают пространства без
        # гостевой прибавки, и заглушка обязана принять этот аргумент.
        queries.spaces_for_user = lambda _c, _ctx, **_k: list(spaces)
        self.addCleanup(setattr, queries, 'spaces_for_user', self._orig_spaces)

        app = Flask(__name__)
        app.register_blueprint(build_wiki_blueprint(
            db=db,
            require_api_key=lambda f: f,
            build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (context['user_id'], None, None),
            # Гейт QR-подтверждения здесь всегда открыт: эти наборы
            # проверяют права раздела, а сам гейт — test_sensitive_section_qr_gate.
            sensitive_access_granted=lambda _user_id, cursor=None: True,
            client_ip=lambda: '127.0.0.1',
        ))
        app.config['TESTING'] = True
        return app.test_client(), cursor


@unittest.skipIf(Flask is None, 'flask не установлен')
class WikiRouteGuardTest(_RouteHarness, unittest.TestCase):
    # ── Оператор не должен уметь ничего из управления ────────────────────
    def test_operator_cannot_manage_structure(self):
        client, _ = self.build(make_context('operator'))
        for method, url in (('post', '/api/wiki/spaces'),
                            ('post', '/api/wiki/sections'),
                            ('patch', '/api/wiki/spaces/1'),
                            ('delete', '/api/wiki/sections/1')):
            response = getattr(client, method)(url, json={'name': 'x', 'space_id': 1})
            self.assertEqual(response.status_code, 403, '%s %s' % (method, url))
            self.assertEqual(response.get_json().get('code'), 'WIKI_FORBIDDEN')

    def test_operator_cannot_touch_access_rules(self):
        client, _ = self.build(make_context('operator'))
        for method, url in (('get', '/api/wiki/access/section-rules'),
                            ('post', '/api/wiki/access/section-rules'),
                            ('delete', '/api/wiki/access/section-rules/1'),
                            ('get', '/api/wiki/access/subjects'),
                            ('get', '/api/wiki/access/effective'),
                            ('get', '/api/wiki/audit')):
            response = getattr(client, method)(url, json={})
            self.assertEqual(response.status_code, 403, '%s %s' % (method, url))

    def test_operator_can_read_own_perimeter(self):
        client, _ = self.build(make_context('operator'))
        for url in ('/api/wiki/ping', '/api/wiki/me', '/api/wiki/structure'):
            self.assertEqual(client.get(url).status_code, 200, url)

    # ── Супервайзер: правит, но не раздаёт права ─────────────────────────
    def test_supervisor_cannot_manage_access(self):
        client, _ = self.build(make_context('sv'))
        self.assertEqual(client.post('/api/wiki/spaces', json={'name': 'x'}).status_code, 403)
        # А журнал супервайзеру ОТКРЫТ — решение владельца 25.08.2026 («с
        # должности СВ и выше»). До него эта же строка проверяла обратное:
        # дверь открывала способность can_manage_access. Вся лестница —
        # в AuditLadderTest ниже.
        self.assertEqual(client.get('/api/wiki/audit').status_code, 200)

    # ── Администратор вики ───────────────────────────────────────────────
    def test_wiki_admin_passes_guards(self):
        client, cursor = self.build(make_context('admin', wiki_roles=[ADMIN_ROLE]))
        self.assertEqual(client.get('/api/wiki/access/subjects').status_code, 200)
        self.assertEqual(client.get('/api/wiki/audit').status_code, 200)
        # без user_id эндпоинт объяснения прав обязан ругаться, а не падать
        self.assertEqual(client.get('/api/wiki/access/effective').status_code, 400)

    def test_create_space_requires_name(self):
        client, _ = self.build(make_context('admin', wiki_roles=[ADMIN_ROLE]))
        response = client.post('/api/wiki/spaces', json={})
        self.assertEqual(response.status_code, 400)

    # ── Руководитель не трогает структуру ────────────────────────────────
    def test_head_cannot_touch_structure_even_in_own_department(self):
        """«Не может добавлять разделы и подразделы, не может их удалять либо править».

        Решение владельца 21.08.2026. Раньше глава отдела заводил пространства
        и разделы у себя (гейт был на границе отдела); теперь дерево целиком за
        директором, а руководителю остаётся выдача доступа.
        """
        client, _ = self.build(make_context('admin', headed=[7], department_id=7))
        for method, url in (('post', '/api/wiki/spaces'),
                            ('post', '/api/wiki/sections'),
                            ('patch', '/api/wiki/spaces/1'),
                            ('patch', '/api/wiki/sections/1'),
                            ('delete', '/api/wiki/sections/1')):
            response = getattr(client, method)(
                url, json={'name': 'Своё', 'space_id': 1, 'department_id': 7})
            self.assertEqual(response.status_code, 403, '%s %s' % (method, url))
            self.assertEqual(response.get_json().get('required'), 'can_manage_structure')

    def test_head_keeps_access_granting(self):
        """Отобрана структура, но не выдача доступа: вкладка ему нужна ради неё."""
        client, _ = self.build(make_context('admin', headed=[7], department_id=7))
        self.assertEqual(client.get('/api/wiki/access/people').status_code, 200)
        self.assertEqual(client.get('/api/wiki/access/subjects').status_code, 200)

    # ── Preflight ────────────────────────────────────────────────────────
    def test_options_never_requires_permissions(self):
        client, _ = self.build(make_context('operator'))
        for url in ('/api/wiki/audit', '/api/wiki/spaces', '/api/wiki/access/section-rules'):
            self.assertEqual(client.options(url).status_code, 204, url)


@unittest.skipIf(Flask is None, 'flask не установлен')
class ArticleCreateStatusTest(_RouteHarness, unittest.TestCase):
    """Создание статьи с публикацией. Раньше статус молча терялся.

    create_article всегда пишет 'draft', а кнопка «Опубликовать» в редакторе
    присылает status='published' — статья оставалась черновиком, но интерфейс
    рапортовал «Статья опубликована». Ложный успех хуже отказа: человек уходит
    уверенным, что дело сделано, и узнаёт правду случайно, как и вышло у
    владельца со статьёй «Реестр акций».
    """

    def _client(self, *, can_publish):
        from unittest.mock import patch

        from wiki import articles as wiki_articles
        from wiki import edit as wiki_edit
        from wiki import queries as wiki_queries

        client, _cursor = self.build(make_context('admin', wiki_roles=[ADMIN_ROLE]))
        self.updates = []

        patches = [
            patch.object(wiki_edit, 'slug_is_free', return_value=True),
            # Запасной раздел: тесты класса про СТАТУС, и разделов в теле запроса
            # нет. С 25.08.2026 статью без единого целевого раздела заводить
            # нельзя вовсе (WIKI_NO_TARGET_SECTION), поэтому запасной обязан
            # находиться — и это должен быть раздел из allowed_section_ids ниже,
            # иначе сработает уже проверка прав на раздел.
            patch.object(wiki_edit, 'default_section_id', return_value=1),
            patch.object(wiki_edit, 'create_article', return_value=777),
            patch.object(wiki_edit, 'update_article',
                         side_effect=lambda _c, aid, fields, **kw:
                             self.updates.append((aid, dict(fields))) or True),
            patch.object(wiki_articles, 'visible_article_ids', return_value={777}),
            patch.object(wiki_articles, 'get_article',
                         return_value={'id': 777, 'slug': 'reestr', 'title': 'Реестр',
                                       'visibility_mode': 'inherit', 'strict_mode': False,
                                       'author_id': 42, 'owner_user_id': None,
                                       'section_ids': []}),
            patch.object(wiki_articles, 'article_rules_for_user', return_value={}),
            patch.object(wiki_articles, 'effective_permissions',
                         return_value={'can_edit': True, 'can_publish': can_publish}),
            patch.object(wiki_queries, 'allowed_section_ids', return_value={1}),
            patch.object(wiki_queries, 'section_rules_for_user', return_value={}),
            patch.object(wiki_queries, 'log_action', return_value=None),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        return client

    def test_published_request_actually_publishes(self):
        client = self._client(can_publish=True)
        response = client.post('/api/wiki/articles',
                               json={'title': 'Реестр акций', 'status': 'published'})
        self.assertEqual(201, response.status_code)
        self.assertEqual('published', response.get_json()['status'])
        self.assertEqual([(777, {'status': 'published'})], self.updates)

    def test_without_publish_right_stays_draft_and_says_so(self):
        """Отказ должен быть ВИДЕН: статус в ответе, а не тихий черновик."""
        client = self._client(can_publish=False)
        response = client.post('/api/wiki/articles',
                               json={'title': 'Реестр акций', 'status': 'published'})
        self.assertEqual(201, response.status_code)
        self.assertEqual('draft', response.get_json()['status'])
        self.assertEqual([], self.updates)

    def test_saving_refreshes_the_assistant_index(self):
        """Публикация обязана обновлять индекс помощника — иначе он статьи не видит.

        Именно на этом споткнулся владелец: статья «Реестр акций таксопарка
        iGroup» была опубликована и входила в периметр помощника, но кусков у неё
        было ноль — индекс наполнялся только вручную, и со стороны это выглядело
        как «ИИ игнорирует статью».
        """
        from unittest.mock import patch

        from wiki.ai import embed as ai_embed
        from wiki.ai import index as ai_index

        client = self._client(can_publish=True)
        with patch.object(ai_index, 'reindex_article',
                          return_value={'action': 'indexed', 'chunks': 7}) as reindex,              patch.object(ai_embed, 'embed_missing',
                          return_value={'embedded': 7}) as embed:
            response = client.post('/api/wiki/articles',
                                   json={'title': 'Реестр акций', 'status': 'published'})
        self.assertEqual(1, reindex.call_count)
        self.assertEqual(1, embed.call_count)
        self.assertEqual('indexed', response.get_json()['ai_index']['action'])

    def test_index_failure_does_not_lose_the_article(self):
        """Недоступный эмбеддер не должен стоить человеку правки."""
        from unittest.mock import patch

        from wiki.ai import index as ai_index

        client = self._client(can_publish=True)
        with patch.object(ai_index, 'reindex_article',
                          side_effect=RuntimeError('эмбеддер недоступен')):
            response = client.post('/api/wiki/articles',
                                   json={'title': 'Реестр акций', 'status': 'published'})
        self.assertEqual(201, response.status_code)
        self.assertEqual('published', response.get_json()['status'])
        self.assertEqual('failed', response.get_json()['ai_index']['action'])

    def test_draft_creation_does_not_touch_status(self):
        client = self._client(can_publish=True)
        response = client.post('/api/wiki/articles', json={'title': 'Реестр акций'})
        self.assertEqual('draft', response.get_json()['status'])
        self.assertEqual([], self.updates)


class SlugTest(unittest.TestCase):
    def test_cyrillic_is_transliterated(self):
        from wiki.routes_structure import _slugify
        self.assertEqual(_slugify('Общий отдел'), 'obschiy-otdel')
        self.assertEqual(_slugify('Аренда транспорта'), 'arenda-transporta')

    def test_never_empty(self):
        from wiki.routes_structure import _slugify
        self.assertTrue(_slugify('!!!'))
        self.assertTrue(_slugify(''))

    def test_no_leading_or_trailing_dashes(self):
        from wiki.routes_structure import _slugify
        slug = _slugify('  — Тест — ')
        self.assertFalse(slug.startswith('-'))
        self.assertFalse(slug.endswith('-'))


class RulePermissionNormalisationTest(unittest.TestCase):
    """Право записи без чтения бессмысленно — правило должно само это чинить."""

    @unittest.skipIf(Flask is None, 'flask не установлен')
    def test_write_permission_implies_read(self):
        captured = {}

        def fake_upsert(cursor, **kwargs):
            captured.update(kwargs)
            return 1

        original = structure.upsert_section_rule
        structure.upsert_section_rule = fake_upsert
        self.addCleanup(setattr, structure, 'upsert_section_rule', original)

        original_exists = structure.section_exists
        structure.section_exists = lambda cursor, sid: 1
        self.addCleanup(setattr, structure, 'section_exists', original_exists)

        guard = WikiRouteGuardTest('test_options_never_requires_permissions')
        guard.addCleanup = self.addCleanup
        client, _ = guard.build(make_context('admin', wiki_roles=[ADMIN_ROLE]))

        response = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'otp_role', 'subject_role': 'operator',
            'can_read': False, 'can_edit': True,
        })
        self.assertEqual(response.status_code, 201)
        self.assertTrue(captured['permissions']['can_read'],
                        'правка без чтения — противоречие, can_read должен включиться сам')


@unittest.skipIf(Flask is None, 'flask не установлен')
class SectionDepartmentBranchTest(_RouteHarness, unittest.TestCase):
    """Отдел ветки у раздела: «ОП» и «СЗоВ» помечаются отделом, а не должностью.

    Поле уже было и было снято (b264a080) — теперь оно вернулось как переключатель
    в форме раздела: доступ внутри ветки считается по ЭТОМУ отделу, иначе правило
    на роль 'sv' пробило бы границу и супервайзер продаж увидел бы ОТП.

    Проверяем не UI, а контракт: department_id доезжает до SQL, section_kind
    выводится из него (вторым полем не приходит) и повтор отдела у соседа
    отвечает внятной ошибкой, а не 500 от уникального индекса.
    """

    def _admin(self):
        return self.build(make_context('admin', wiki_roles=[ADMIN_ROLE]))

    def test_create_section_stores_department_and_kind(self):
        captured = {}

        def fake_create(cursor, **kwargs):
            captured.update(kwargs)
            return 77

        self.addCleanup(setattr, structure, 'create_section', structure.create_section)
        structure.create_section = fake_create
        self.addCleanup(setattr, structure, 'free_section_slug', structure.free_section_slug)
        structure.free_section_slug = lambda cursor, space_id, base, exclude_id=None: base
        self.addCleanup(setattr, structure, 'department_branch_taken',
                        structure.department_branch_taken)
        structure.department_branch_taken = lambda cursor, **kwargs: None

        client, cursor = self._admin()
        # Роут читает у пространства СТАТУС: в архивное пространство раздел
        # не заводится. Отдел пространства к правам на раздел отношения
        # больше не имеет — границу держит список wiki_space_departments.
        cursor.fetchone.return_value = ('active',)
        response = client.post('/api/wiki/sections',
                               json={'name': 'ОП', 'space_id': 1, 'department_id': 367})

        self.assertEqual(response.status_code, 201)
        self.assertEqual(captured['department_id'], 367)

    def test_section_kind_follows_department(self):
        """Вид раздела выводится из отдела, а не задаётся вторым полем.

        Два независимых поля разъезжаются: «ветка без отдела» проскочила бы мимо
        уникального индекса uq_wiki_section_department и перестала быть веткой.
        """
        self.assertEqual(structure.section_kind_of(367), 'department')
        self.assertEqual(structure.section_kind_of(None), 'common')
        self.assertEqual(structure.section_kind_of(0), 'common')

    def test_duplicate_department_branch_answers_clearly(self):
        """Повтор отдела у соседа — 400 с именем занявшей ветки, а не 500.

        На (space_id, parent, department_id) висит частичный UNIQUE. Без явной
        проверки человек видел бы «Внутреннюю ошибку раздела Вики» — ровно та
        история, что была со слагом раздела (2817ebcc).
        """
        self.addCleanup(setattr, structure, 'department_branch_taken',
                        structure.department_branch_taken)
        structure.department_branch_taken = lambda cursor, **kwargs: 'ОП'

        client, cursor = self._admin()
        cursor.fetchone.return_value = ('active',)
        response = client.post('/api/wiki/sections',
                               json={'name': 'Продажи', 'space_id': 1, 'department_id': 367})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.get_json().get('code'), 'WIKI_DEPARTMENT_BRANCH_TAKEN')
        self.assertIn('ОП', response.get_json().get('error', ''))

    def test_patch_clears_department_when_null(self):
        """Пустой отдел снимает пометку ветки, а не молча ничего не делает.

        Форма шлёт ключ всегда, в том числе пустым: без этого раздел, у которого
        отдел сняли, остался бы веткой навсегда.
        """
        captured = {}

        self.addCleanup(setattr, structure, 'update_section', structure.update_section)
        structure.update_section = lambda cursor, sid, fields: (captured.update(fields), True)[1]
        self.addCleanup(setattr, structure, 'department_branch_taken',
                        structure.department_branch_taken)
        structure.department_branch_taken = lambda cursor, **kwargs: None

        client, cursor = self._admin()
        # SELECT в начале обработчика: имя, отдел пространства, space_id,
        # родитель, отдел самого раздела, публичность, статус, владелец,
        # рубильник помощника и «публиковать только в подразделы». Публичность,
        # статус, владельца и рубильник читает граница держателя ветки
        # (routes_structure): он правит название и отдел, но не публичность,
        # архив, владельца и рубильник.
        cursor.fetchone.return_value = ('Оператор', None, 1, 5, None,
                                        'restricted', 'active', None, False, False)
        response = client.patch('/api/wiki/sections/9', json={'department_id': None})

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(captured['department_id'])
        self.assertEqual(captured['section_kind'], 'common')

    def test_subjects_catalog_open_to_the_one_who_grants(self):
        """Справочник нужен форме правила, а её открывает раздающий доступ.

        Способностей can_manage_* у руководителя больше нет вовсе, и пока гейт
        стоял только на них, списки в форме приезжали пустыми.
        """
        client, _ = self.build(make_context('admin', headed=[7], department_id=7))
        self.assertEqual(client.get('/api/wiki/access/subjects').status_code, 200)
        # Гейт правил он проходит по лестнице, спотыкается уже о пустое тело —
        # 400, а не 403. Раньше здесь стоял 403: до появления лестницы правила
        # раздавал только носитель мастер-ключа.
        self.assertEqual(
            client.post('/api/wiki/access/section-rules', json={}).status_code, 400)


# Боевое дерево «Таксопарков» на 25.08.2026, сверху вниз. Ровно на нём и
# сломалась картинка: у супервайзера СЗоВ из ответа выпал «Руководитель группы»
# посередине ветки, клиент поднял осиротевшего «Супервайзера» в корень
# пространства, и оргструктуры на экране не осталось.
_TREE_ROWS = (
    (32, None, 'Коммерческий отдел', None),
    (1, 32, 'Коммерческий директор', None),
    (19, 1, 'СЗоВ', 1),
    (2, 19, 'Руководитель группы', None),
    (3, 2, 'Супервайзер', None),
    (4, 3, 'Оператор', None),
)


def _section_row(ident, parent, name, department_id):
    """Строка в том же виде, в каком её отдаёт structure.list_sections."""
    return {
        'id': ident, 'space_id': 11, 'parent_section_id': parent, 'name': name,
        'slug': str(ident), 'description': None, 'icon': None,
        'visibility_scope': 'rules', 'owner_user_id': None, 'owner_name': None,
        'status': 'active', 'position': ident, 'department_id': department_id,
        'department_name': 'СЗоВ' if department_id else None,
        'section_kind': 'department' if department_id else 'common',
        'articles_count': 0, 'rules_count': 1,
    }


@unittest.skipIf(Flask is None, 'flask не установлен')
class StructureTreeShapeTest(_RouteHarness, unittest.TestCase):
    """Дерево обязано оставаться деревом, что бы человек ни видел.

    Проверяется форма ОТВЕТА, а не картинка: клиент поднимает раздел, чей
    родитель не приехал, в корень пространства (structureTree.js), поэтому
    пропуск в середине ветки — это не «одной строкой меньше», а неверная
    оргструктура на экране.
    """

    def _stub_tree(self, *, allowed=(), role_levels=None, extra=()):
        rows = [_section_row(*row) for row in _TREE_ROWS]
        rows.extend(extra)
        # Чем ответили на include_archived — под набор про видимость архива:
        # заглушка обязана уметь и отдать архивные строки, и не отдать их.
        self.archived_asked = []

        def _list_sections(cursor, **kw):
            self.archived_asked.append(bool(kw.get('include_archived')))
            return [dict(r) for r in rows
                    if kw.get('include_archived') or r['status'] == 'active']

        for name, value in (
            ('list_sections', _list_sections),
            ('list_spaces', lambda cursor, **kw: [{'id': 11, 'name': 'Таксопарки'}]),
            ('public_departments_by_section', lambda cursor, ids: {}),
            ('article_counts_by_section', lambda cursor, ids: {}),
            ('section_role_levels', lambda cursor: dict(role_levels or {})),
        ):
            self.addCleanup(setattr, structure, name, getattr(structure, name))
            setattr(structure, name, value)

        self.addCleanup(setattr, queries, 'allowed_section_ids', queries.allowed_section_ids)
        queries.allowed_section_ids = lambda cursor, ctx, subjects, **kw: set(allowed)
        self.addCleanup(setattr, queries, 'section_rules_for_user',
                        queries.section_rules_for_user)
        queries.section_rules_for_user = lambda *a, **kw: {}
        self.addCleanup(setattr, wiki_articles, 'visible_article_ids',
                        wiki_articles.visible_article_ids)
        wiki_articles.visible_article_ids = lambda *a, **kw: set()

    def _sections(self, response):
        self.assertEqual(response.status_code, 200)
        return {s['id']: s for s in response.get_json()['sections']}

    def test_supervisor_keeps_the_whole_chain_to_the_space(self):
        """Ветка «СЗоВ → Руководитель → Супервайзер → Оператор» приезжает целиком.

        Читает супервайзер два нижних раздела, настраивает три — а видит всю
        цепочку, потому что иначе она оторвётся от пространства.
        """
        self._stub_tree(allowed=(3, 4), role_levels={2: 40, 3: 30, 4: 20})
        client, _ = self.build(make_context('sv', department_id=1))
        sections = self._sections(client.get('/api/wiki/structure'))

        self.assertEqual(set(sections), {32, 1, 19, 2, 3, 4})
        for ident, section in sections.items():
            parent = section['parent_section_id']
            self.assertTrue(parent is None or parent in sections,
                            'раздел %s повис без родителя' % ident)

    def test_sections_above_arrive_as_context_only(self):
        """Предок приезжает БЕЗ прав: имя и место в дереве, больше ничего."""
        self._stub_tree(allowed=(3, 4), role_levels={2: 40, 3: 30, 4: 20})
        client, _ = self.build(make_context('sv', department_id=1))
        sections = self._sections(client.get('/api/wiki/structure'))

        for ident in (32, 1, 2):
            section = sections[ident]
            self.assertTrue(section['context_only'], ident)
            self.assertFalse(section['accessible'], ident)
            self.assertFalse(section['can_grant_access'], ident)
            self.assertFalse(any(section['permissions'].values()), ident)

        # Раздел руководителя — та самая строка, ради которой всё затевалось:
        # виден как часть структуры, но выдать в нём доступ нельзя.
        self.assertFalse(sections[2]['can_grant_access'])

    def test_own_branch_stays_actionable(self):
        """Свои разделы контекстом не становятся — иначе лечение хуже болезни.

        «СЗоВ» человек не читает (правил на чтение ему не выписывали), но
        настраивает: порога у ветки отдела нет, и строка обязана остаться живой.
        """
        self._stub_tree(allowed=(3, 4), role_levels={2: 40, 3: 30, 4: 20})
        client, _ = self.build(make_context('sv', department_id=1))
        sections = self._sections(client.get('/api/wiki/structure'))

        for ident in (19, 3, 4):
            self.assertFalse(sections[ident]['context_only'], ident)
            self.assertTrue(sections[ident]['can_grant_access'], ident)

    def test_order_survives_the_added_ancestors(self):
        """Предки встают на свои места, а не в хвост списка.

        Соседи по ветке рисуются в том порядке, в каком приехали: предок,
        приклеенный последним, оказался бы в дереве ниже собственных детей.
        """
        self._stub_tree(allowed=(4,), role_levels={2: 40, 3: 30, 4: 20})
        client, _ = self.build(make_context('sv', department_id=1))
        order = [s['id'] for s in client.get('/api/wiki/structure').get_json()['sections']]
        self.assertEqual(order, [32, 1, 19, 2, 3, 4])

    def test_director_sees_the_same_tree_without_context_rows(self):
        """У кого границ нет, у того и строк «выше по структуре» не бывает."""
        self._stub_tree(allowed=(1, 2, 3, 4, 19, 32), role_levels={2: 40, 3: 30, 4: 20})
        client, _ = self.build(make_context('super_admin', department_id=1))
        sections = self._sections(client.get('/api/wiki/structure'))
        self.assertEqual(set(sections), {32, 1, 19, 2, 3, 4})
        self.assertFalse(any(s['context_only'] for s in sections.values()))

    # ── Архивные разделы в ответе ────────────────────────────────────────
    #
    # Решение владельца 07.09.2026: держатель ветки убирает свои подразделы в
    # архив. Без этих строк архив был бы односторонней дверью — раздел уходит,
    # а вернуть его неоткуда: кнопка «Вернуть» живёт только на архивной строке
    # ответа. Границу держит can_archive_section, он же и режет чужое.
    _ARCHIVED_MINE = 5     # под «Супервайзером» (3) — внутри выданной ветки
    _ARCHIVED_ALIEN = 6    # под «Коммерческим отделом» (32) — вне её

    def _stub_archive(self, **kwargs):
        mine = _section_row(self._ARCHIVED_MINE, 3, 'Стажёр', None)
        alien = _section_row(self._ARCHIVED_ALIEN, 32, 'Старая вики', None)
        mine['status'] = alien['status'] = 'archived'
        self._stub_tree(extra=(mine, alien), **kwargs)

    def test_branch_holder_sees_his_own_archived_subsection(self):
        """Он его туда и убрал — значит обязан видеть, что убрал."""
        self._stub_archive(allowed=())
        client, _ = self.build(make_context('admin', department_id=1),
                               manage_sections=(3,))
        sections = self._sections(client.get('/api/wiki/structure'))

        self.assertEqual(self.archived_asked, [True],
                         'архивные разделы у держателя ветки не запрошены')
        self.assertIn(self._ARCHIVED_MINE, sections)
        self.assertTrue(sections[self._ARCHIVED_MINE]['can_archive_section'])
        # Заводить подразделы В АРХИВЕ нельзя: признак считается по самому
        # разделу, а архивный из manage выпал.
        self.assertFalse(sections[self._ARCHIVED_MINE]['can_add_subsection'])

    def test_branch_holder_does_not_see_a_foreign_archived_section(self):
        """Иначе на чужой строке встала бы кнопка «Вернуть» с ответом 403."""
        self._stub_archive(allowed=())
        client, _ = self.build(make_context('admin', department_id=1),
                               manage_sections=(3,))
        sections = self._sections(client.get('/api/wiki/structure'))
        self.assertNotIn(self._ARCHIVED_ALIEN, sections)

    def test_archive_stays_shut_without_a_branch(self):
        """Кому дерево строить негде, тому и архивных строк не полагается."""
        self._stub_archive(allowed=(3, 4), role_levels={2: 40, 3: 30, 4: 20})
        client, _ = self.build(make_context('sv', department_id=1))
        sections = self._sections(client.get('/api/wiki/structure'))

        self.assertEqual(self.archived_asked, [False])
        self.assertNotIn(self._ARCHIVED_MINE, sections)
        self.assertNotIn(self._ARCHIVED_ALIEN, sections)

    def test_the_anchor_itself_is_not_archivable(self):
        """Ветку человеку открыл вышестоящий — стереть свою границу нельзя."""
        self._stub_archive(allowed=())
        client, _ = self.build(make_context('admin', department_id=1),
                               manage_sections=(3,))
        sections = self._sections(client.get('/api/wiki/structure'))
        self.assertFalse(sections[3]['can_archive_section'])
        self.assertTrue(sections[4]['can_archive_section'])


@unittest.skipIf(Flask is None, 'flask не установлен')
class GrantLadderRouteTest(_RouteHarness, unittest.TestCase):
    """Лестница выдачи на уровне HTTP.

    Чистая логика проверена в test_wiki_access; здесь важно другое — что гейт
    реально стоит на эндпоинте. Фронт гасит недоступные строки, но запрос можно
    послать и мимо него, а «зернистость», которую держит только интерфейс, —
    это отсутствие зернистости.
    """

    def _stub_section(self, department_id=1, role_level=None):
        """Раздел существует, лежит в ветке отдела и стоит на такой-то ступени.

        role_level=None — у раздела нет ни одного правила с порогом должности,
        то есть высоты на лестнице он не имеет: так выглядит ветка отдела и
        витрина верхнего уровня, и закрыты они только границей отдела.
        """
        self.addCleanup(setattr, structure, 'section_exists', structure.section_exists)
        structure.section_exists = lambda cursor, sid: 1
        self.addCleanup(setattr, structure, 'section_branch_department',
                        structure.section_branch_department)
        structure.section_branch_department = lambda cursor, sid: department_id
        self.addCleanup(setattr, structure, 'section_role_levels',
                        structure.section_role_levels)
        structure.section_role_levels = lambda cursor: (
            {} if role_level is None else {1: role_level})

    def test_operator_and_trainer_cannot_grant(self):
        for role in ('operator', 'trainer'):
            client, _ = self.build(make_context(role, department_id=1))
            r = client.post('/api/wiki/access/section-rules', json={
                'section_id': 1, 'subject_type': 'department', 'subject_id': 1})
            self.assertEqual(r.status_code, 403, role)
            self.assertEqual(r.get_json().get('code'), 'WIKI_FORBIDDEN')
            # И списка сотрудников им тоже не полагается.
            self.assertEqual(client.get('/api/wiki/access/people').status_code, 403, role)

    def test_supervisor_grants_operator_but_not_supervisor(self):
        self._stub_section(department_id=1)
        captured = {}
        self.addCleanup(setattr, structure, 'upsert_section_rule', structure.upsert_section_rule)
        structure.upsert_section_rule = lambda cursor, **kw: (captured.update(kw), 7)[1]

        client, _ = self.build(make_context('sv', department_id=1))
        ok = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'department', 'subject_id': 1,
            'can_read': True})
        self.assertEqual(ok.status_code, 201)
        self.assertIsNone(captured['min_role_level'])

        denied = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'department', 'subject_id': 1,
            'min_role_level': 30, 'can_read': True})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.get_json().get('code'), 'WIKI_GRANT_CEILING')

    def test_cannot_grant_a_right_you_lack_yourself(self):
        """Выписать можно только то, что умеешь сам.

        До 21.08.2026 эта граница держалась случайно: право сверх способностей
        раздающего всё равно гасло у адресата. Теперь выписанное право работает,
        и «супервайзер выдал оператору удаление, которого у самого супервайзера
        нет» стало бы настоящей выдачей — мимо лестницы GRANT_CEILING.
        """
        self._stub_section(department_id=1)
        client, _ = self.build(make_context('sv', department_id=1))
        r = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'department', 'subject_id': 1,
            'can_read': True, 'can_delete': True})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json().get('code'), 'WIKI_GRANT_BEYOND_SELF')
        self.assertIn('can_delete', r.get_json().get('required'))

    def test_grant_of_own_rights_still_passes(self):
        """Обратная половина: то, что у раздающего есть, он выписывает свободно."""
        self._stub_section(department_id=1)
        self.addCleanup(setattr, structure, 'upsert_section_rule', structure.upsert_section_rule)
        structure.upsert_section_rule = lambda cursor, **kw: 7

        client, _ = self.build(make_context('sv', department_id=1))
        r = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'department', 'subject_id': 1,
            'can_read': True, 'can_edit': True, 'can_publish': True})
        self.assertEqual(r.status_code, 201, r.get_json())

    def test_supervisor_cannot_write_personal_rule_on_himself(self):
        """Дыра, ради которой проверяется роль адресата, а не только порог.

        Порог у правила на человека пуст, поэтому одна лишь проверка порога
        пропустила бы «СВ выписывает правило на себя» — выдачу себе полного
        доступа к разделу своего же отдела.
        """
        self._stub_section(department_id=1)
        client, cursor = self.build(make_context('sv', department_id=1))
        cursor.fetchone.return_value = ('sv', 1)      # роль и отдел адресата
        r = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'user', 'subject_id': 42,
            'can_read': True, 'can_delete': True})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json().get('code'), 'WIKI_GRANT_CEILING')

    def test_supervisor_stopped_at_foreign_department(self):
        """Граница отдела: СЗоВ не настраивает ветки продаж."""
        self._stub_section(department_id=367)        # раздел в чужом отделе
        client, _ = self.build(make_context('sv', department_id=1))
        r = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'department', 'subject_id': 1,
            'can_read': True})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json().get('code'), 'WIKI_DEPARTMENT_SCOPE')

    def test_head_grants_his_own_level_inside_his_department(self):
        """Руководитель СЗоВ выписывает правило «не ниже руководителя» у себя.

        Это та самая жалоба: строка «Руководитель группы» была заперта, и глава
        отдела не мог настроить собственную ветку до конца. Отдел при этом
        по-прежнему сверяется — см. соседний тест.
        """
        self._stub_section(department_id=1)
        captured = {}
        self.addCleanup(setattr, structure, 'upsert_section_rule', structure.upsert_section_rule)
        structure.upsert_section_rule = lambda cursor, **kw: (captured.update(kw), 8)[1]

        client, _ = self.build(make_context('admin', department_id=1, headed=(1,)))
        r = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'department', 'subject_id': 1,
            'min_role_level': 40, 'can_read': True})
        self.assertEqual(r.status_code, 201)
        self.assertEqual(captured['min_role_level'], 40)

    def test_head_grants_a_colleague_in_his_department(self):
        """«Выдавать конкретным людям своего отдела» — это весь отдел.

        Раньше коллега-руководитель отсекался по потолку (403 GRANT_CEILING),
        хотя сидит в том же отделе; теперь его отсекает только чужой отдел.
        """
        self._stub_section(department_id=1)
        self.addCleanup(setattr, structure, 'upsert_section_rule', structure.upsert_section_rule)
        structure.upsert_section_rule = lambda cursor, **kw: 11

        client, cursor = self.build(make_context('admin', department_id=1, headed=(1,)))
        cursor.fetchone.return_value = ('admin', 1)   # роль и отдел адресата
        ok = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'user', 'subject_id': 77, 'can_read': True})
        self.assertEqual(ok.status_code, 201)

        cursor.fetchone.return_value = ('admin', 367)  # тот же ранг, чужой отдел
        denied = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'user', 'subject_id': 78, 'can_read': True})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.get_json().get('code'), 'WIKI_DEPARTMENT_SCOPE')

    def test_head_stopped_at_foreign_department(self):
        """Потолок вырос, граница отдела осталась: ОП чужому руководителю не отдаём."""
        self._stub_section(department_id=367)
        client, _ = self.build(make_context('admin', department_id=1, headed=(1,)))
        r = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'department', 'subject_id': 367,
            'min_role_level': 40, 'can_read': True})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json().get('code'), 'WIKI_DEPARTMENT_SCOPE')

    def test_head_cannot_grant_at_director_level(self):
        """Свой уровень — да, директорский — нет."""
        self._stub_section(department_id=1)
        client, _ = self.build(make_context('admin', department_id=1, headed=(1,)))
        r = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'department', 'subject_id': 1,
            'min_role_level': 50, 'can_read': True})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json().get('code'), 'WIKI_GRANT_CEILING')

    def test_director_has_no_department_border(self):
        self._stub_section(department_id=367)
        self.addCleanup(setattr, structure, 'upsert_section_rule', structure.upsert_section_rule)
        structure.upsert_section_rule = lambda cursor, **kw: 9
        client, _ = self.build(make_context('super_admin', department_id=1))
        r = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'department', 'subject_id': 367,
            'min_role_level': 40, 'can_read': True})
        self.assertEqual(r.status_code, 201)

    # ── Граница отдела для АДРЕСАТА правила ─────────────────────────────
    #
    # Раздел проверялся, адресат — нет: на СВОЁМ разделе супервайзер выписывал
    # правило кому угодно. Ниже три двери, которые были открыты.

    def _capture_upsert(self):
        captured = {}
        self.addCleanup(setattr, structure, 'upsert_section_rule',
                        structure.upsert_section_rule)
        structure.upsert_section_rule = lambda cursor, **kw: (captured.update(kw), 12)[1]
        return captured

    def test_supervisor_cannot_open_his_section_to_a_foreign_department(self):
        """Свой раздел — чужому отделу. Порог пуст, потолок такое пропускал."""
        self._stub_section(department_id=1)
        client, _ = self.build(make_context('sv', department_id=1))
        r = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'department', 'subject_id': 367,
            'can_read': True})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json().get('code'), 'WIKI_DEPARTMENT_SCOPE')

    def test_supervisor_cannot_write_a_company_wide_role_rule(self):
        """Правило на должность отдела не знает: оно открывает раздел ВСЕМ.

        Именно этот субъект форма предлагала супервайзеру наравне с остальными,
        так что дойти до «раздел СЗоВ виден всей компании» можно было в два
        нажатия и без всякого умысла.
        """
        self._stub_section(department_id=1)
        client, _ = self.build(make_context('sv', department_id=1))
        for subject in ({'subject_type': 'otp_role', 'subject_role': 'operator'},
                        {'subject_type': 'wiki_role', 'subject_id': 2}):
            r = client.post('/api/wiki/access/section-rules', json=dict(
                subject, section_id=1, can_read=True))
            self.assertEqual(r.status_code, 403, subject)
            self.assertEqual(r.get_json().get('code'), 'WIKI_DEPARTMENT_SCOPE', subject)

    def test_supervisor_grants_his_own_group_but_not_a_foreign_one(self):
        """Группа и направление сверяются по СВОЕМУ department_id."""
        self._stub_section(department_id=1)
        captured = self._capture_upsert()
        client, cursor = self.build(make_context('sv', department_id=1))

        cursor.fetchone.return_value = (1,)          # группа своего отдела
        ok = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'group', 'subject_id': 10,
            'can_read': True})
        self.assertEqual(ok.status_code, 201)
        self.assertEqual(captured['subject_id'], 10)

        cursor.fetchone.return_value = (367,)        # группа отдела продаж
        denied = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'group', 'subject_id': 13,
            'can_read': True})
        self.assertEqual(denied.status_code, 403)
        self.assertEqual(denied.get_json().get('code'), 'WIKI_DEPARTMENT_SCOPE')

    # ── Высота раздела: «свой и ниже, но никак не выше» ─────────────────
    #
    # Жалоба владельца 25.08.2026: супервайзер раздавал чтение В РАЗДЕЛЕ
    # РУКОВОДИТЕЛЯ. Двух прежних границ на это не хватало: раздел руководителя
    # лежит в ветке того же отдела (дерево вики повторяет оргструктуру), а
    # правило без порога весит как оператор и проходит потолок насквозь.

    def test_supervisor_cannot_touch_the_head_section(self):
        """Раздел уровня 40 супервайзеру не открыть НИКАКИМ правилом.

        Проверяются оба пути — и самое широкое правило (на отдел, без порога:
        именно оно и пробивало обе прежние границы), и точечное, на человека.
        """
        self._stub_section(department_id=1, role_level=40)
        client, cursor = self.build(make_context('sv', department_id=1))

        wide = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'department', 'subject_id': 1,
            'can_read': True})
        self.assertEqual(wide.status_code, 403)
        self.assertEqual(wide.get_json().get('code'), 'WIKI_SECTION_ABOVE_GRANTOR')

        cursor.fetchone.return_value = ('operator', 1)   # роль и отдел адресата
        personal = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'user', 'subject_id': 77,
            'can_read': True})
        self.assertEqual(personal.status_code, 403)
        self.assertEqual(personal.get_json().get('code'), 'WIKI_SECTION_ABOVE_GRANTOR')

    def test_supervisor_does_not_even_see_the_head_section_rules(self):
        """Список правил закрыт тем же гейтом: подсматривать чужую ветку незачем."""
        self._stub_section(department_id=1, role_level=40)
        client, _ = self.build(make_context('sv', department_id=1))
        r = client.get('/api/wiki/access/section-rules?section_id=1')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json().get('code'), 'WIKI_SECTION_ABOVE_GRANTOR')

    def test_supervisor_cannot_strip_a_rule_from_the_head_section(self):
        """Снятие правила — такое же вмешательство, как выдача, и та же граница.

        Без неё запрет разворачивался наизнанку: выдать доступ в разделе
        руководителя супервайзер бы не смог, а отобрать выданный — вполне.
        """
        self._stub_section(department_id=1, role_level=40)
        client, cursor = self.build(make_context('sv', department_id=1))
        # Строка правила: section_id, min_role_level, субъект, права.
        cursor.fetchone.return_value = (1, 40, 'department', 1, None,
                                        True, False, False, False, False, False)
        r = client.delete('/api/wiki/access/section-rules/5')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json().get('code'), 'WIKI_SECTION_ABOVE_GRANTOR')

    def test_supervisor_keeps_his_own_section_and_the_one_below(self):
        """«Свой и ниже» — не «строго ниже»: свой раздел он настраивает сам."""
        self._capture_upsert()
        for level in (30, 20, None):
            self._stub_section(department_id=1, role_level=level)
            client, _ = self.build(make_context('sv', department_id=1))
            r = client.post('/api/wiki/access/section-rules', json={
                'section_id': 1, 'subject_type': 'department', 'subject_id': 1,
                'can_read': True})
            self.assertEqual(r.status_code, 201, 'ступень %s' % level)

    def test_head_reaches_his_own_section_but_not_the_director_one(self):
        """Та же ситуация с руководителем группы — на ступень выше."""
        self._capture_upsert()
        self._stub_section(department_id=1, role_level=40)
        client, _ = self.build(make_context('admin', department_id=1, headed=(1,)))
        own = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'department', 'subject_id': 1,
            'min_role_level': 40, 'can_read': True})
        self.assertEqual(own.status_code, 201)

        self._stub_section(department_id=1, role_level=50)
        client, _ = self.build(make_context('admin', department_id=1, headed=(1,)))
        above = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'department', 'subject_id': 1,
            'can_read': True})
        self.assertEqual(above.status_code, 403)
        self.assertEqual(above.get_json().get('code'), 'WIKI_SECTION_ABOVE_GRANTOR')

    def test_director_stands_above_every_section(self):
        """У мастер-ключа сняты все три границы — иначе чинить нечем и некому."""
        self._capture_upsert()
        self._stub_section(department_id=1, role_level=50)
        client, _ = self.build(make_context('super_admin', department_id=1))
        r = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'department', 'subject_id': 1,
            'min_role_level': 50, 'can_read': True})
        self.assertEqual(r.status_code, 201)

    def test_director_still_writes_company_wide_rules(self):
        """У директора границы нет — правило на должность остаётся его инструментом."""
        self._stub_section(department_id=1)
        self._capture_upsert()
        client, _ = self.build(make_context('super_admin', department_id=1))
        r = client.post('/api/wiki/access/section-rules', json={
            'section_id': 1, 'subject_type': 'otp_role', 'subject_role': 'operator',
            'can_read': True})
        self.assertEqual(r.status_code, 201)

    def test_form_learns_the_border_from_the_server(self):
        """Границу считает сервер и присылает её форме — оба списка от неё.

        Второй расчёт на клиенте разошёлся бы с первым, и расходится он всегда
        в сторону «показали строку, а сервер ответил 403».
        """
        self.addCleanup(setattr, structure, 'list_section_rules',
                        structure.list_section_rules)
        structure.list_section_rules = lambda cursor, section_id=None: []
        self._stub_section(department_id=1)

        client, _ = self.build(make_context('sv', department_id=1))
        body = client.get('/api/wiki/access/section-rules?section_id=1').get_json()
        self.assertEqual(body['grant_departments'], [1])
        self.assertEqual(body['grant_ceiling'], 10)

        client, _ = self.build(make_context('super_admin', department_id=1))
        director = client.get('/api/wiki/access/section-rules?section_id=1').get_json()
        self.assertIsNone(director['grant_departments'])

    def test_subject_catalog_is_narrowed_to_the_department(self):
        """Справочник субъектов сужается тем же отделом, что и проверка."""
        seen = {}
        self.addCleanup(setattr, structure, 'subject_catalog', structure.subject_catalog)
        structure.subject_catalog = lambda cursor, department_ids=None, \
            space_department_ids=None: (
            seen.update({'departments': department_ids,
                         'space_departments': space_department_ids}),
            {'department': [], 'direction': [], 'group': [], 'wiki_role': []})[1]

        client, _ = self.build(make_context('sv', department_id=1))
        body = client.get('/api/wiki/access/subjects').get_json()
        self.assertEqual(seen['departments'], [1])
        # Вторая граница — пространства — приходит ОТДЕЛЬНЫМ аргументом, а не
        # подмешивается в первый: иначе роли вики и должности пропали бы у
        # супер-админа, открывшего форму в конкретном пространстве.
        self.assertIsNotNone(seen['space_departments'])
        # Роль в системе супервайзеру не предлагается вовсе: она действует по
        # всей компании, и сервер такое правило отвергает.
        self.assertEqual(body['otp_role'], [])
        self.assertEqual(body['grant_departments'], [1])

        client, _ = self.build(make_context('super_admin', department_id=1))
        director = client.get('/api/wiki/access/subjects').get_json()
        self.assertIsNone(seen['departments'])
        self.assertTrue(director['otp_role'])

    def test_delete_checks_ladder_too(self):
        """Снять чужое правило — такое же вмешательство, как его выписать.

        Без этой проверки супервайзер отобрал бы доступ у руководителя своего
        отдела: удаление гейтилось только мастер-ключом, которого у него нет,
        а после открытия эндпоинта он попал бы туда беспрепятственно.
        """
        self.addCleanup(setattr, structure, 'section_branch_department',
                        structure.section_branch_department)
        structure.section_branch_department = lambda cursor, sid: 1
        client, cursor = self.build(make_context('sv', department_id=1))
        # Раздел, потолок должности, субъект и шесть прав: обработчик забирает
        # правило целиком, чтобы записать в журнал, У КОГО отобрали доступ.
        cursor.fetchone.return_value = (1, 40, 'department', 1, None,
                                        True, False, False, False, False, False)
        r = client.delete('/api/wiki/access/section-rules/5')
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json().get('code'), 'WIKI_GRANT_CEILING')


@unittest.skipIf(Flask is None, 'flask не установлен')
class AuditReadTest(_RouteHarness, unittest.TestCase):
    """Чтение журнала: то, из-за чего вкладка была нечитаемой.

    Проверяем не оформление, а контракт данных — время, названия объектов и
    честность фильтра. Каждая из трёх вещей однажды уже была сломана.
    """

    ROW = (305, 2, 'Ядигаров Руслан', 'rule.upsert', 'section', 31,
           'Оператор', None, True, 'Отдел продаж', None, None,
           {'subject_type': 'department'},
           datetime.datetime(2026, 8, 19, 17, 5, 4))

    def _client(self):
        client, cursor = self.build(make_context('admin', wiki_roles=[ADMIN_ROLE]))
        cursor.fetchall.return_value = [self.ROW]
        cursor.fetchone.return_value = (1,)
        return client, cursor

    def test_time_is_iso_string_not_gmt(self):
        """Время отдаём строкой ISO без зоны.

        В базе лежит местное алматинское время (schema._NOW), а datetime Flask
        сериализует как «… GMT» — браузер прибавлял к нему ещё пять часов, и
        журнал показывал события на пять часов вперёд.
        """
        client, _ = self._client()
        item = client.get('/api/wiki/audit').get_json()['items'][0]
        self.assertEqual('2026-08-19T17:05:04', item['created_at'])
        self.assertNotIn('GMT', item['created_at'])

    def test_row_carries_names_not_only_identifiers(self):
        """Название объекта и получателя права — в ответе.

        Без них строка журнала звучала как «выдано право субъекту 367 на
        раздел 31», то есть не сообщала ничего.
        """
        client, _ = self._client()
        item = client.get('/api/wiki/audit').get_json()['items'][0]
        self.assertEqual('Оператор', item['entity_name'])
        self.assertEqual('Отдел продаж', item['subject_name'])
        self.assertTrue(item['entity_alive'])

    # Первый execute — сама выборка; следом идут COUNT и раскладка по группам.
    @staticmethod
    def _list_query(cursor):
        return cursor.execute.call_args_list[0][0]

    def test_group_filter_selects_whole_group(self):
        client, cursor = self._client()
        client.get('/api/wiki/audit?group=access')
        self.assertIn(list(structure.AUDIT_GROUPS['access']), self._list_query(cursor)[1])

    def test_unknown_group_does_not_filter(self):
        """Опечатка в фильтре не должна выдавать пустой журнал за «событий нет»."""
        client, cursor = self._client()
        client.get('/api/wiki/audit?group=нет-такой')
        # Слово WHERE есть и внутри подзапросов, разворачивающих имя субъекта,
        # поэтому смотрим не на текст, а на параметры: кроме пространства и
        # окна их быть не должно. Пространство здесь всегда: журнал у каждой
        # вики свой, и это граница, а не фильтр (harness выдаёт одно — 11).
        self.assertEqual([11, 100, 0], self._list_query(cursor)[1])

    def test_journal_belongs_to_its_space(self):
        """У «Таксопарков» и «Теза» журнал свой, а не общий на двоих.

        Раньше вкладка показывала все записи разом: сотрудник одной вики видел,
        кто что правил в чужой. Граница держится сервером, а не фронтом, —
        параметр доезжает до самого запроса.
        """
        client, cursor = self._client()
        client.get('/api/wiki/audit?space_id=11')
        self.assertIn('a.space_id', self._list_query(cursor)[0])
        self.assertEqual(11, self._list_query(cursor)[1][0])

    def test_foreign_space_is_not_found(self):
        """Чужое пространство — 404, как у справочников.

        Не 403: «доступ запрещён» подтвердило бы, что такое пространство есть.
        """
        client, _ = self.build(make_context('admin', wiki_roles=[ADMIN_ROLE]),
                               spaces=(11,))
        r = client.get('/api/wiki/audit?space_id=12')
        self.assertEqual(404, r.status_code)
        self.assertEqual('WIKI_SPACE_NOT_FOUND', r.get_json().get('code'))

    def test_two_spaces_require_naming_one(self):
        """У кого пространств несколько — тот обязан назвать, чей журнал открыт.

        Молча выбрать первое значило бы показать журнал, которого не спрашивали.
        """
        client, cursor = self.build(make_context('admin', wiki_roles=[ADMIN_ROLE]),
                                    spaces=(11, 12))
        cursor.fetchall.return_value = [self.ROW]
        cursor.fetchone.return_value = (1,)
        self.assertEqual(400, client.get('/api/wiki/audit').status_code)
        self.assertEqual(200, client.get('/api/wiki/audit?space_id=12').status_code)

    def test_one_letter_search_is_ignored(self):
        """По одной букве ILIKE перебирает всю таблицу и возвращает почти всё."""
        client, cursor = self._client()
        client.get('/api/wiki/audit?q=a')
        self.assertNotIn('ILIKE', self._list_query(cursor)[0])
        cursor.execute.reset_mock()
        client.get('/api/wiki/audit?q=ab')
        self.assertIn('ILIKE', self._list_query(cursor)[0])

    def test_broken_date_does_not_reach_sql(self):
        client, cursor = self._client()
        r = client.get('/api/wiki/audit?from=не-дата&to=2026-13-40')
        self.assertEqual(200, r.status_code)
        self.assertNotIn('created_at >=', self._list_query(cursor)[0])

    def test_totals_only_on_first_page(self):
        """Считать COUNT на каждой догруженной странице незачем: фильтр тот же."""
        client, _ = self._client()
        first = client.get('/api/wiki/audit').get_json()
        self.assertIn('total', first)
        self.assertIn('counts', first)
        more = client.get('/api/wiki/audit?offset=50').get_json()
        self.assertNotIn('total', more)


@unittest.skipIf(Flask is None, 'flask не установлен')
class AuditLadderTest(_RouteHarness, unittest.TestCase):
    """Кому открыт журнал.

    Решение владельца 25.08.2026: «начиная с должности СВ и выше». До этого
    дверь открывала способность can_manage_access, то есть журнал видел
    администратор доступов и супер-админ с мастер-ключом, а супервайзер — нет.

    Право живёт в ДОЛЖНОСТИ, и проверяется здесь именно по ней: способностью
    оно не выражается, правилом раздела не поднимается (can_manage_access нет в
    PERMISSION_COLUMNS), а значит и подменить его выдачей прав нельзя.
    """

    def _audit(self, context):
        client, cursor = self.build(context)
        cursor.fetchall.return_value = []
        cursor.fetchone.return_value = (0,)
        return client.get('/api/wiki/audit')

    def test_supervisor_and_above_read_the_journal(self):
        # 'supervisor' здесь не для симметрии: в ROLE_LEVELS этой роли нет
        # (уровень 0), хотя в CHECK на users.role она есть. Носитель такого
        # написания обязан пройти — иначе «СВ и выше» зависит от того, каким
        # словом должность записали в базе.
        for role in ('sv', 'supervisor', 'admin', 'super_admin'):
            self.assertEqual(self._audit(make_context(role)).status_code, 200, role)

    def test_operator_and_trainer_are_refused(self):
        """Тренер — ниже супервайзера по лестнице, и журнал ему не открыт."""
        for role in ('operator', 'trainee', 'trainer', 'кладовщик'):
            response = self._audit(make_context(role))
            self.assertEqual(response.status_code, 403, role)
            # Стажёру журнал закрыт раньше: в вики у него только тренажёры (08.12.2026).
            expected = 'WIKI_TRAINERS_ONLY' if role == 'trainee' else 'WIKI_AUDIT_FORBIDDEN'
            self.assertEqual(response.get_json()['code'], expected, role)

    def test_wiki_access_admin_keeps_the_journal(self):
        """У администратора доступов журнал был и остаётся — при любой должности."""
        response = self._audit(make_context('operator', wiki_roles=[ADMIN_ROLE]))
        self.assertEqual(response.status_code, 200)

    def test_ping_carries_the_same_answer(self):
        """Фронт рисует вкладку по признаку из /ping, а не по своей лестнице.

        Разъедься эти две формулы — и вкладка появилась бы у того, кому роут
        отвечает 403 (ровно так уже расходился гейт «Аналитики»).
        """
        for role, expected in (('sv', True), ('trainer', False), ('admin', True)):
            client, cursor = self.build(make_context(role))
            cursor.fetchone.return_value = (0,)
            payload = client.get('/api/wiki/ping').get_json()
            self.assertEqual(payload['can_read_audit'], expected, role)


@unittest.skipIf(Flask is None, 'flask не установлен')
class DirectoryRouteTest(_RouteHarness, unittest.TestCase):
    """Гейт справочников на уровне HTTP.

    Чистое правило проверено в test_wiki_access; здесь важно, что оно реально
    стоит на КАЖДОЙ точке записи. Их семь (парк, акция, офис — создание,
    правка, архив, плюс разбор ссылки 2ГИС), и раньше половина гейтилась
    декоратором, половина проверкой внутри: пропустить одну легко.
    """

    WRITE_ROUTES = (
        ('post', '/api/wiki/parks'),
        ('patch', '/api/wiki/parks/1'),
        ('delete', '/api/wiki/parks/1'),
        ('post', '/api/wiki/promotions'),
        ('patch', '/api/wiki/promotions/1'),
        ('delete', '/api/wiki/promotions/1'),
        ('post', '/api/wiki/offices'),
        ('patch', '/api/wiki/offices/1'),
        ('delete', '/api/wiki/offices/1'),
        ('post', '/api/wiki/offices/resolve-map'),
    )

    def test_operator_is_refused_everywhere(self):
        client, _ = self.build(make_context('operator'))
        for method, url in self.WRITE_ROUTES:
            r = getattr(client, method)(url, json={'name': 'x'})
            self.assertEqual(r.status_code, 403, '%s %s' % (method, url))
            self.assertEqual(r.get_json().get('code'), 'WIKI_FORBIDDEN',
                             '%s %s' % (method, url))

    def test_supervisor_passes_the_gate_everywhere(self):
        """Супервайзер проходит гейт: дальше он спотыкается о данные, не о права.

        Проверяем именно «не 403»: за гейтом идут запросы к подменённому
        курсору, и осмысленного 2xx там не выйдет — важно, что отказ по правам
        больше не наступает.
        """
        client, _ = self.build(make_context('sv'))
        for method, url in self.WRITE_ROUTES:
            r = getattr(client, method)(url, json={'name': 'Парк'})
            self.assertNotEqual(r.status_code, 403, '%s %s' % (method, url))

    def test_trainer_passes_the_gate_too(self):
        client, _ = self.build(make_context('trainer'))
        r = client.post('/api/wiki/parks', json={'name': 'Парк'})
        self.assertNotEqual(r.status_code, 403)

    FULL_RULE = {'can_read': True, 'can_create': True, 'can_edit': True,
                 'can_delete': True, 'can_publish': True, 'can_approve': True}

    def test_granted_rule_opens_the_directories(self):
        """Право, выписанное ПРАВИЛОМ раздела, тоже открывает справочники.

        Решение владельца 19.08.2026 («правит всякий, у кого есть что-то сверх
        чтения») подтверждено 21.08.2026, когда способности стали суммой
        должности и выписанного правилами: источник права значения не имеет.

        Проверяем «не 403»: за гейтом идут запросы к подменённому курсору, и
        осмысленного 2xx там не выйдет — важно, что отказа по правам нет.
        """
        client, _ = self.build(make_context('operator'), granted=self.FULL_RULE)
        for method, url in self.WRITE_ROUTES:
            r = getattr(client, method)(url, json={'name': 'Парк'})
            self.assertNotEqual(r.status_code, 403, '%s %s' % (method, url))

    def test_reader_without_any_grant_is_still_out(self):
        """Порог не исчез: у кого нет ничего сверх чтения — тому по-прежнему нельзя."""
        client, _ = self.build(make_context('operator'),
                               granted={'can_read': True})
        for method, url in self.WRITE_ROUTES:
            r = getattr(client, method)(url, json={'name': 'x'})
            self.assertEqual(r.status_code, 403, '%s %s' % (method, url))

    def test_granted_rule_does_not_open_mandatory_reading(self):
        """Назначение обязательного чтения — про ЛЮДЕЙ, а не про раздел.

        Эндпоинт раскрывает department_id в весь состав отдела, поэтому он
        объявлен с capability_from_role=True (routes_ack).
        """
        client, _ = self.build(make_context('operator'), granted=self.FULL_RULE)
        r = client.post('/api/wiki/articles/7/ack/assign', json={'department_id': 1})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r.get_json().get('required'), 'can_publish')
        self.assertEqual(client.get('/api/wiki/articles/7/ack/report').status_code, 403)

    def test_can_manage_flag_follows_the_same_rule(self):
        """Флаг для интерфейса и гейт считаются одинаково.

        Разойдись они — супервайзер получил бы экран без кнопок «Изменить»
        (или наоборот, кнопки с отказом по нажатию).
        """
        for role, expected in (('sv', True), ('trainer', True), ('operator', False)):
            client, cursor = self.build(make_context(role))
            cursor.fetchall.return_value = []
            for url in ('/api/wiki/parks', '/api/wiki/offices'):
                body = client.get(url).get_json()
                self.assertEqual(body.get('can_manage'), expected,
                                 '%s %s' % (role, url))

    def test_can_manage_flag_sees_the_granted_right_too(self):
        """Кнопки «Изменить» обязаны появиться там же, где проходит гейт.

        Разойдись флаг с гейтом — оператор с правилом получил бы экран без
        кнопок при открытой двери (или наоборот, кнопки с отказом по нажатию).
        """
        client, cursor = self.build(make_context('operator'), granted=self.FULL_RULE)
        cursor.fetchall.return_value = []
        for url in ('/api/wiki/parks', '/api/wiki/offices'):
            self.assertTrue(client.get(url).get_json().get('can_manage'), url)

    def test_archive_tab_is_for_the_one_who_edits(self):
        """Вкладка «Архив» — тому, кто правит справочник, и больше никому.

        Читатель, попросивший «только архив», получает пустой список, а не живые
        офисы под видом архивных, и числа архивных ему тоже не приходит.
        """
        from unittest.mock import patch
        from wiki import offices as wiki_offices

        with patch.object(wiki_offices, 'list_offices', return_value=[]) as listed, \
                patch.object(wiki_offices, 'archived_count', return_value=4):
            client, cursor = self.build(make_context('operator'))
            cursor.fetchall.return_value = []
            body = client.get('/api/wiki/offices?archived=only').get_json()
            self.assertEqual(body['items'], [])
            self.assertNotIn('archived_count', body)
            listed.assert_not_called()

            client, cursor = self.build(make_context('sv'))
            cursor.fetchall.return_value = []
            body = client.get('/api/wiki/offices?archived=only').get_json()
            self.assertEqual(body['archived_count'], 4)
            kwargs = listed.call_args.kwargs
            self.assertTrue(kwargs['only_archived'])
            self.assertFalse(kwargs['include_archived'])

            # Обычный список — действующие, но число архивных на вкладку едет и тут.
            body = client.get('/api/wiki/offices').get_json()
            self.assertEqual(body['archived_count'], 4)
            self.assertFalse(listed.call_args.kwargs['only_archived'])

    def test_mixed_archive_list_is_for_the_one_who_edits_too(self):
        """archived=1 (вперемешку) клиент больше не шлёт, но это часть API — и
        читателю справочника он архивных офисов не открывает."""
        from unittest.mock import patch
        from wiki import offices as wiki_offices

        with patch.object(wiki_offices, 'list_offices', return_value=[]) as listed, \
                patch.object(wiki_offices, 'archived_count', return_value=0):
            client, cursor = self.build(make_context('operator'))
            cursor.fetchall.return_value = []
            client.get('/api/wiki/offices?archived=1')
            self.assertFalse(listed.call_args.kwargs['include_archived'])
            self.assertFalse(listed.call_args.kwargs['only_archived'])

            client, cursor = self.build(make_context('sv'))
            cursor.fetchall.return_value = []
            client.get('/api/wiki/offices?archived=1')
            self.assertTrue(listed.call_args.kwargs['include_archived'])

    def _office_actions(self, method, url, office_status, body=None):
        """Какие записи журнала оставил запрос к офису с данным статусом."""
        from unittest.mock import patch
        from wiki import offices as wiki_offices

        with patch.object(wiki_offices, 'get_office',
                          return_value={'id': 5, 'status': office_status}), \
                patch.object(wiki_offices, 'update_office', return_value=True) as updated, \
                patch.object(wiki_offices, 'set_office_parks'), \
                patch.object(queries, 'log_action') as logged:
            client, _cursor = self.build(make_context('sv'))
            response = getattr(client, method)(url, json=body or {})
            self.assertLess(response.status_code, 300, response.get_data(as_text=True))
            return [c.kwargs['action'] for c in logged.call_args_list], updated.call_count

    def test_archiving_goes_to_the_journal_once_as_archive(self):
        """«Кто и когда убрал» вкладка «Архив» берёт из последней office.archive.

        Значит: архивация правкой статуса тоже пишется как office.archive (иначе
        там осталась бы прошлая архивация с её датой и автором), а повторное
        «В архив» уже архивного офиса — второй руководитель в неосвежённой
        таблице — не пишет ничего и автора не подменяет.
        """
        actions, _ = self._office_actions('delete', '/api/wiki/offices/5', 'active')
        self.assertEqual(actions, ['office.archive'])

        actions, updates = self._office_actions('delete', '/api/wiki/offices/5', 'archived')
        self.assertEqual(actions, [])
        self.assertEqual(updates, 0)

        actions, _ = self._office_actions('patch', '/api/wiki/offices/5', 'active',
                                          {'status': 'archived'})
        self.assertEqual(actions, ['office.archive'])

        # Возврат и обычная правка — по-прежнему office.update.
        actions, _ = self._office_actions('patch', '/api/wiki/offices/5', 'archived',
                                          {'status': 'active'})
        self.assertEqual(actions, ['office.update'])
        actions, _ = self._office_actions('patch', '/api/wiki/offices/5', 'archived',
                                          {'status': 'archived', 'name': 'Сайран'})
        self.assertEqual(actions, ['office.update'])


if __name__ == '__main__':
    unittest.main()
