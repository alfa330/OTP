# -*- coding: utf-8 -*-
"""Раздел «Настройки SIP»: персональные аккаунты операторов, два провайдера.

Правила, которые здесь закреплены:
  * SIP-номер нормализуется (пробелы/скобки из копипаста режем, кириллицу не пускаем);
  * один номер на двоих запрещён — иначе звонки привязываются не к тому оператору,
    но уникален он в пределах домена: на разных АТС одинаковые номера — норма;
  * значения по умолчанию берутся ТОЛЬКО у отдела. Общий ярус sip_config из
    резолвера снят: одна унификация на все отделы уводила отдел без своих
    настроек на чужую АТС, и именно так Тез уехал не туда;
  * провайдер — свойство отдела. «asterisk» — локальная АТС (логин = номер,
    пароль «база + номер», есть автодозвон и FOP2); «binotel» — облако, где
    сервер, логин и пароль у каждого свои, а автодозвона и FOP2 нет вовсе;
  * строка персональных настроек не остаётся пустышкой, а история пишется
    только когда что-то действительно поменялось; пароль кабинета Binotel в
    историю не попадает никогда — только факт замены;
  * доступ к разделу — тот же гейт, что был у панели (админ / глава отдела / СВ ОП),
    со скоупом по отделу.
"""

import ast
import json
import logging
import re
import textwrap
import unittest
from functools import lru_cache
from pathlib import Path
from typing import Optional
from unittest import mock

from tests import source_cache


ROOT = Path(__file__).resolve().parents[1]
DATABASE_PATH = source_cache.database_flat_path()
BOT_PATH = source_cache.monolith_flat_path()
SIP_ROUTES_PATH = ROOT / "sip_config" / "routes.py"
APP_PATH = ROOT / "src" / "App.jsx"
VIEW_PATH = ROOT / "src" / "components" / "sip" / "SipSettingsView.jsx"

DATABASE_SOURCE = DATABASE_PATH.read_text(encoding="utf-8-sig")
DATABASE_MODULE = source_cache.parse(DATABASE_SOURCE)
DATABASE_CLASS = next(
    node for node in DATABASE_MODULE.body
    if isinstance(node, ast.ClassDef) and node.name == "Database"
)


def _read(path):
    return path.read_text(encoding="utf-8-sig")


@lru_cache(maxsize=None)
def _source_of(node, source):
    """Исходник узла без декораторов.

    Кэш обязателен, а не приятен: `ast.get_source_segment` каждый раз режет
    `database.py` (2,5 МБ, 57 тыс. строк) на строки — 0,28 с на вызов. При
    ~17 вызовах в `_database_namespace` и вызове из каждого setUp набор шёл
    4,5 минуты; с кэшем те же 17 разборов случаются один раз за процесс.
    Функция чистая (узлы дерева никто не меняет, см. tests/source_cache.py),
    поэтому мемоизация ничего не искажает.
    """
    text = textwrap.dedent(ast.get_source_segment(source, node))
    # Декораторы (@staticmethod) мешают вызывать метод как обычную функцию.
    return "\n".join(line for line in text.splitlines() if not line.startswith("@"))


def _select_columns(select_sql, from_clause="FROM users"):
    """Колонки SELECT'а по порядку — позиционный маппер читает row строго по нему.

    Резать по запятым «в лоб» нельзя: внутри COALESCE(...) их полно. Считаем
    глубину скобок и режем только на верхнем уровне, а строки-комментарии
    выбрасываем — колонками они не являются. from_clause — где список колонок
    кончается: у списка отделов это FROM departments (FROM users там есть
    только ниже, в подзапросах).
    """
    head = select_sql.split(from_clause, 1)[0]
    head = "\n".join(
        line for line in head.splitlines() if not line.strip().startswith("--")
    ).strip()
    if head.upper().startswith("SELECT"):
        head = head[len("SELECT"):]
    columns, depth, current = [], 0, ""
    for ch in head:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            columns.append(" ".join(current.split()))
            current = ""
            continue
        current += ch
    if current.strip():
        columns.append(" ".join(current.split()))
    return columns


def _max_row_index(method_name, row_name="row"):
    """Наибольший row[N], который читает позиционный маппер Database.

    row_name — имя строки в маппере: get_sip_department_configs зовёт её r.
    """
    node = next(
        n for n in DATABASE_CLASS.body
        if isinstance(n, ast.FunctionDef) and n.name == method_name
    )
    return max(
        n.slice.value for n in ast.walk(node)
        if isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name)
        and n.value.id == row_name and isinstance(n.slice, ast.Constant)
    )


def _fake_execute_values(cursor, sql, argslist, template=None):
    cursor.calls.append((" ".join(str(sql).split()), list(argslist), template))


def _database_namespace(method_names):
    """Исполняет методы Database без импорта модуля (он поднимает пул к БД)."""
    # Optional нужен настоящий: аннотация `-> Optional[dict]` вычисляется прямо
    # при exec'е, и заглушка None падала бы на `None[dict]`.
    # logging — для веток сбоя: чтение яруса автосброса отдела линии пишет в лог,
    # а не роняет регистрацию.
    ns = {"json": json, "re": re, "Optional": Optional, "logging": logging,
          "execute_values": _fake_execute_values}
    for node in DATABASE_MODULE.body:
        # BINOTEL_ — не прихоть: BINOTEL_CABINET_URL_DEFAULT нужен
        # get_binotel_account, и без него метод падал бы на NameError.
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id.startswith(("SIP_", "BINOTEL_"))
            for t in node.targets
        ):
            exec(_source_of(node, DATABASE_SOURCE), ns)
        if isinstance(node, ast.FunctionDef) and node.name in (
            "normalize_sip_identifier", "build_sip_password", "parse_sip_flag",
            "normalize_sip_provider", "parse_sip_delay",
            # Трёхпозиционный автоприём: «как у отдела» третьим состоянием.
            "is_sip_inherit", "parse_sip_flag_tri", "parse_sip_delay_tri",
            "resolve_sip_auto_answer", "resolve_sip_auto_answer_delay",
            # Автосброс исходящего без ответа: ярус только отдела.
            "parse_sip_ring_timeout_rings", "resolve_sip_ring_timeout_rings",
            "sip_ring_timeout_seconds",
            # «Офлайн» за простой «Исхода» у отдела продаж Тез: тоже ярус только отдела.
            "parse_sip_idle_offline_enabled", "parse_sip_idle_offline_sec", "resolve_sip_idle_offline",
            # Вход в FOP2 по умолчанию — по группе (только «Основа», 07.12.2026).
            "sip_fop2_default", "sip_fop2_default_sql",
        ):
            exec(_source_of(node, DATABASE_SOURCE), ns)
    for node in DATABASE_CLASS.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id.startswith("_SIP_") for t in node.targets
        ):
            exec(_source_of(node, DATABASE_SOURCE), ns)
        if isinstance(node, ast.FunctionDef) and node.name in method_names:
            exec(_source_of(node, DATABASE_SOURCE), ns)
    return ns


def _no_common_tier(*_args, **_kwargs):
    """Заглушка get_sip_config: обращение к общему ярусу — это регрессия.

    Ярус «Общие: для отделов без своих настроек» снят продуктовым решением, и
    молчаливое чтение sip_config снова подставило бы отделу без настроек чужую
    АТС. Пусть такой вызов падает громко, а не выдаёт правдоподобный ответ.
    """
    raise AssertionError("общий ярус sip_config снят — читать его больше нельзя")


class _FakeCursor:
    def __init__(self, rows=None):
        self.calls = []
        self._rows = rows or []

    def execute(self, sql, params=None):
        self.calls.append((" ".join(str(sql).split()), params))

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class _RawSqlCursor(_FakeCursor):
    """Курсор, который помнит SQL дословно — с переводами строк и комментариями.

    _FakeCursor сжимает пробелы в одну строку, и тогда «-- …» уже не отрезать
    построчно: запятые из комментариев _select_columns принял бы за колонки.
    """

    def __init__(self, rows=None):
        super().__init__(rows)
        self.raw_sql = []

    def execute(self, sql, params=None):
        self.raw_sql.append(str(sql))
        super().execute(sql, params)


class _StubDb:
    """Достаточный кусок Database, чтобы гонять методы без базы."""

    def __init__(self, ns, cursor=None):
        self._ns = ns
        self.cursor = cursor or _FakeCursor()
        for name, value in ns.items():
            if name.startswith("_SIP_"):
                setattr(self, name, value)

    def _get_cursor(self):
        return self.cursor

    def _mask_sip_secret(self, value):
        return self._ns["_mask_sip_secret"](value)

    def _sip_operator_row(self, row):
        return self._ns["_sip_operator_row"](row)

    def find_dial_list_line_holder(self, **_kwargs):
        """Привязок к линиям раздела «Удаленный КЦ» у этих тестов нет; сама проверка —
        в SaveUserSipSettingsSeatedLineTests."""
        return None

    def _sip_department_ring_timeout_rings(self, department_id):
        """Ярус автосброса отдела линии: настоящий метод, если тест его исполнил,
        иначе «не задано» — сама проверка в RingTimeoutReachesThePhoneTests."""
        method = self._ns.get("_sip_department_ring_timeout_rings")
        return method(self, department_id) if method else None

    def call(self, name, *args, **kwargs):
        return self._ns[name](self, *args, **kwargs)


OPERATOR_STATE = {
    "id": 41, "name": "Иван", "role": "operator", "status": "working",
    "department_id": 367, "department_name": "Отдел продаж", "supervisor_id": 9,
    "group_name": "Группа 1",
    "sip_number": "1024", "sip_password": "", "sip_domain": "",
    "autodial_number": "", "autodial_password": "", "autodial_domain": "",
    "updated_at": None, "updated_by_name": None,
    "department_sip_server": "", "department_base_password": "", "department_autodial_code": "",
    "department_autodial_server": "", "department_autodial_base_password": "",
    # Вход в FOP2 включён у всех, кому его отдельно не выключали.
    "fop2_enabled": True,
    # Автопринятие трёхпозиционное: None = «как у отдела». Асимметрия с соседним
    # флагом намеренная и держит половину проверок ниже: строку в
    # user_sip_settings у FOP2 оправдывает выключение, у автопринятия — САМ ФАКТ
    # персонального значения, каким бы оно ни было.
    "auto_answer": None,
    "auto_answer_delay": None,
    # Ярус отдела для того же автопринятия (None = отдел его не задавал).
    "department_auto_answer": None,
    "department_auto_answer_delay": None,
    "department_binotel_cabinet_url": "",
    # Провайдер отдела: локальная АТС по умолчанию, Binotel — только у Тез КЦ.
    "department_provider": "asterisk",
    "sip_login": "",
    "binotel_cabinet_login": "", "binotel_employee_id": "", "binotel_cabinet_url": "",
    "direction_id": None, "direction_name": "",
    "has_binotel_cabinet_password": False,
    # Учётка кабинета Oktell — у отделов локальной АТС. Пароль наружу не
    # отдаётся никогда, поэтому в строке сотрудника только логин и признак.
    "oktell_cabinet_login": "", "has_oktell_cabinet_password": False,
    # Автосброс исходящего — ярус только отдела (None = не задано, действуют 5 гудков).
    "department_ring_timeout_rings": None,
}


class NormalizeSipIdentifierTests(unittest.TestCase):
    def setUp(self):
        self.normalize = _database_namespace(set())["normalize_sip_identifier"]

    def test_empty_values_become_empty_string(self):
        self.assertEqual("", self.normalize(None))
        self.assertEqual("", self.normalize("   "))

    def test_copy_paste_noise_is_cleaned(self):
        self.assertEqual("1024", self.normalize(" 10 24 "))
        self.assertEqual("+7700123", self.normalize("+7 (700) 123"))

    def test_service_codes_are_allowed(self):
        self.assertEqual("*55", self.normalize("*55", field="Код автодозвона"))
        self.assertEqual("#1_a.b-c", self.normalize("#1_a.b-c"))

    def test_cyrillic_and_too_long_are_rejected(self):
        with self.assertRaises(ValueError):
            self.normalize("номер")
        with self.assertRaises(ValueError):
            self.normalize("1" * 65)

    def test_error_names_the_field(self):
        with self.assertRaises(ValueError) as ctx:
            self.normalize("да", field="Код автодозвона")
        self.assertIn("Код автодозвона", str(ctx.exception))


class BuildSipPasswordTests(unittest.TestCase):
    """База пароля — шаблон: «Secret{номер}!» → «Secret1024!»."""

    def setUp(self):
        self.build = _database_namespace(set())["build_sip_password"]

    def test_plain_base_is_still_a_prefix(self):
        self.assertEqual("pwd1024", self.build("pwd", "1024"))

    def test_placeholder_allows_a_suffix(self):
        self.assertEqual("Secret1024!", self.build("Secret{номер}!", "1024"))
        self.assertEqual("Secret3001!", self.build("Secret{SIP номер}!", " 3001 "))

    def test_placeholder_can_stand_anywhere(self):
        self.assertEqual("1024-pbx", self.build("{номер}-pbx", "1024"))
        self.assertEqual("a1024b1024c", self.build("a{n}b{n}c", "1024"))

    def test_empty_parts_give_empty_password(self):
        self.assertEqual("", self.build("", "1024"))
        self.assertEqual("", self.build("pwd", ""))


class SaveUserSipSettingsTests(unittest.TestCase):
    def setUp(self):
        self.ns = _database_namespace({
            "save_user_sip_settings", "_mask_sip_secret", "_sip_operator_row",
            "normalize_sip_domain",
        })
        self.db = _StubDb(self.ns)
        self.db.normalize_sip_domain = self.ns["normalize_sip_domain"]
        self.current = dict(OPERATOR_STATE)
        self.owners = {}
        self.checked = []
        self.db.get_sip_operator = lambda user_id: dict(self.current)
        # Домен и база пароля берутся у отдела; общий ярус читать больше нечем.
        self.db.get_sip_config = _no_common_tier
        self.login_owner = None
        self.checked_logins = []

        def _find(entries, exclude_user_ids=None):
            self.checked = list(entries)
            self.excluded = exclude_user_ids
            return self.owners
        self.db.find_sip_number_owners = _find

        def _find_login(sip_login, exclude_user_ids=None):
            self.checked_logins.append((sip_login, exclude_user_ids))
            return self.login_owner
        self.db.find_sip_login_owner = _find_login

    def _save(self, payload):
        return self.ns["save_user_sip_settings"](self.db, 41, payload, changed_by=7)

    def _sql(self):
        return [sql for sql, _ in self.db.cursor.calls]

    def test_duplicate_number_is_refused_with_owner_and_domain(self):
        # Домен теперь берётся у отдела: без него пара «номер + домен» вообще
        # не проверяется (см. test_a_pair_without_a_domain_is_not_checked).
        self.current["department_sip_server"] = "sip.local"
        self.owners = {("1088", "sip.local"): {"user_id": 5, "name": "Пётр", "kind": "main"}}
        with self.assertRaises(ValueError) as ctx:
            self._save({"sip_number": "1088"})
        self.assertIn("Пётр", str(ctx.exception))
        self.assertIn("sip.local", str(ctx.exception))
        self.assertEqual([("1088", "sip.local")], self.checked)   # регистр снят
        self.assertEqual([], self.db.cursor.calls)

    def test_a_pair_without_a_domain_is_not_checked(self):
        """Отдел без настроек даёт пустой домен — сверять такую пару нельзя.

        Раньше пустоту закрывал общий ярус. Теперь его нет, и если считать
        пару «1088@» настоящей, все ненастроенные отделы схлопнутся в один
        домен и начнут отбирать номера друг у друга на ровном месте.
        """
        self.assertEqual("", self.current["department_sip_server"])
        self._save({"sip_number": "1088"})
        self.assertEqual([], self.checked)
        # Сохранение при этом проходит: номер в users всё равно меняется.
        self.assertTrue(any("UPDATE users SET sip_number" in s for s in self._sql()))

    def test_same_number_on_another_domain_is_rechecked(self):
        """Номер тот же, а домен новый — на новой АТС он может быть занят."""
        self._save({"sip_domain": "PBX.Other"})
        self.assertEqual([("1024", "pbx.other")], self.checked)

    def test_department_domain_is_the_default_for_its_operators(self):
        """У отдела своя АТС — «пустой» домен сотрудника означает именно её.

        И это теперь единственный источник по умолчанию: общего яруса,
        который подставлялся следующим, больше нет.
        """
        self.current["department_sip_server"] = "PBX.Sales"
        self._save({"sip_number": "1088"})
        self.assertEqual([("1088", "pbx.sales")], self.checked)
        self.assertEqual([41], self.excluded)   # себя из проверки исключаем

    def test_autodial_has_its_own_default_domain(self):
        """У автодозвона отдельная АТС — «пустой» домен второго номера = она."""
        self.current["department_sip_server"] = "pbx.sales"
        self.current["department_autodial_server"] = "dialer.sales"
        self._save({"autodial_number": "3001"})
        self.assertEqual([("3001", "dialer.sales")], self.checked)

    def test_autodial_falls_back_to_the_main_domain(self):
        self.current["department_sip_server"] = "pbx.sales"
        self._save({"autodial_number": "3001"})
        self.assertEqual([("3001", "pbx.sales")], self.checked)

    def test_same_number_on_both_accounts_is_fine_across_pbx(self):
        """Основной и автодозвон могут совпасть, если АТС разные."""
        self.current["department_autodial_server"] = "dialer.sales"
        self._save({"autodial_number": "1024"})
        self.assertTrue(any("INSERT INTO user_sip_settings" in s for s in self._sql()))

    def test_moving_to_another_domain_does_not_flag_the_old_pair(self):
        self.current.update({"sip_domain": "pbx.other"})
        self._save({"sip_password": "x"})
        self.assertEqual([], self.checked)   # пара не менялась — проверять нечего

    def test_autodial_may_repeat_the_main_number_on_another_domain(self):
        with self.assertRaises(ValueError):
            self._save({"autodial_number": "1024"})
        self._save({"autodial_number": "1024", "autodial_domain": "pbx.other"})
        self.assertTrue(any("INSERT INTO user_sip_settings" in s for s in self._sql()))

    def test_unchanged_payload_writes_nothing(self):
        result = self._save(dict(self.current))
        self.assertEqual([], self.db.cursor.calls)
        self.assertEqual(self.current["sip_number"], result["sip_number"])

    def test_number_change_updates_users_profile_and_history(self):
        self._save({"sip_number": "1088"})
        sql = self._sql()
        self.assertTrue(any("UPDATE users SET sip_number" in s for s in sql))
        self.assertTrue(any("UPDATE operator_profiles SET sip_number" in s for s in sql))
        self.assertTrue(any("INSERT INTO user_history" in s for s in sql))

    def test_personal_params_are_upserted_and_number_kept_in_users(self):
        self._save({"sip_password": "s3cret", "autodial_number": "2024"})
        sql = self._sql()
        upsert = next(s for s in sql if "INSERT INTO user_sip_settings" in s)
        self.assertIn("ON CONFLICT (user_id) DO UPDATE SET", upsert)
        self.assertFalse(any("DELETE FROM user_sip_settings" in s for s in sql))
        # Основной номер не переезжает в user_sip_settings — он остаётся в users.
        self.assertNotIn("sip_number", upsert.split("VALUES", 1)[0])

    def test_disabling_fop2_alone_keeps_the_row(self):
        """Выключенный FOP2 — сам по себе повод хранить строку.

        Строка user_sip_settings удаляется, когда персональных настроек не осталось.
        Если не считать выключенный флаг настройкой, запись с одним лишь
        fop2_enabled=FALSE будет тут же удалена, и сотрудник молча вернётся
        в очереди Asterisk.
        """
        self._save({"fop2_enabled": False})
        calls = self.db.cursor.calls
        self.assertFalse(any("DELETE FROM user_sip_settings" in s for s, _ in calls))
        sql, params = next(
            (s, p) for s, p in calls if "INSERT INTO user_sip_settings" in s
        )
        self.assertIn("fop2_enabled", sql)
        # Порядок параметров upsert: user_id, пароль, домен, SIP-логин, номер
        # автодозвона, его пароль и домен, флаг FOP2, автор правки. Логин
        # Binotel встал третьим, поэтому флаг переехал с 6-й позиции на 7-ю.
        self.assertIs(False, params[7])

    def test_only_fop2_change_is_not_treated_as_no_op(self):
        """PUT, где поменялся только флаг, обязан дойти до базы.

        Сохранение выходит раньше времени, если считает, что ничего не изменилось.
        """
        self._save({"fop2_enabled": False})
        self.assertNotEqual([], self.db.cursor.calls)

    def test_turning_fop2_back_on_releases_the_row(self):
        """Флаг вернули в норму, других персональных настроек нет — строка не нужна."""
        self.current["fop2_enabled"] = False
        self._save({"fop2_enabled": True})
        self.assertTrue(any("DELETE FROM user_sip_settings" in s for s in self._sql()))

    # ── Вход в FOP2 по группе (07.12.2026) ──────────────────────────────
    # «FOP2 только у «Основы»»: без своего значения у сотрудника FOP2 включён лишь в
    # «Основе». Строку user_sip_settings держит FOP2, ОТЛИЧНЫЙ от правила группы.

    def _potok(self):
        """Сотрудник «Потока» без своего значения: по правилу группы FOP2 выключен."""
        self.current.update(group_model="op_potok", fop2_default=False, fop2_by_group=True,
                            fop2_enabled=False)

    def test_potok_saved_with_fop2_off_stays_by_group(self):
        """Выключенный FOP2 у «Потока» совпадает с правилом — строка не нужна (иначе
        «выключено» закрепилось бы навсегда и не включилось бы при переводе в «Основу»)."""
        self._potok()
        self.current["fop2_enabled"] = True     # было явное «включено» — его снимают
        self._save({"fop2_enabled": False})
        self.assertTrue(any("DELETE FROM user_sip_settings" in s for s in self._sql()))
        self.assertFalse(any("INSERT INTO user_sip_settings" in s for s in self._sql()))

    def test_potok_with_fop2_turned_on_keeps_the_row(self):
        """Включить FOP2 «Потоку» руками — своё значение против правила группы: строка держится
        (так у верификатора 6661, который берёт входящие)."""
        self._potok()
        self._save({"fop2_enabled": True})
        sql, params = next((s, p) for s, p in self.db.cursor.calls if "INSERT INTO user_sip_settings" in s)
        self.assertIs(True, params[7])
        self.assertFalse(any("DELETE FROM user_sip_settings" in s for s in self._sql()))

    def test_osnova_keeps_the_old_rule(self):
        """У «Основы» правило прежнее: выключенный FOP2 держит строку, включённый — нет."""
        self.current.update(group_model="op_osnova", fop2_default=True, fop2_by_group=True)
        self._save({"fop2_enabled": False})
        self.assertTrue(any("INSERT INTO user_sip_settings" in s for s in self._sql()))

    def test_the_row_maps_the_group_rule(self):
        """Маппер строки: модель группы, правило по умолчанию и «своего значения нет»."""
        row = [None] * 41
        row[39], row[40] = "OP_POTOK", True
        mapped = self.ns["_sip_operator_row"](row)
        self.assertEqual("op_potok", mapped["group_model"])
        self.assertIs(False, mapped["fop2_default"])
        self.assertIs(True, mapped["fop2_by_group"])
        row[39], row[40] = "op_osnova", False
        mapped = self.ns["_sip_operator_row"](row)
        self.assertIs(True, mapped["fop2_default"])
        self.assertIs(False, mapped["fop2_by_group"])
        row[39] = None
        self.assertIs(False, self.ns["_sip_operator_row"](row)["fop2_default"],
                      "без группы FOP2 по умолчанию выключен: телефон стартует в «Исходе»")

    def test_fop2_flag_is_written_to_history(self):
        """Флаг меняет маршрутизацию звонков — в истории он должен быть виден."""
        self._save({"fop2_enabled": False})
        sql, params = next(
            (s, p) for s, p in self.db.cursor.calls if "INSERT INTO sip_config_history" in s
        )
        snapshot = json.loads(params[2])
        self.assertIs(False, snapshot["fop2_enabled"])

    # ── Автопринятие звонка ──────────────────────────────────────────────
    # Дефолт у него ОБРАТНЫЙ фопешному (выключено), поэтому четвёрка проверок
    # ниже зеркалит четвёрку про FOP2 с перевёрнутыми условиями. Скопировать
    # условие «строку держит выключенный флаг» сюда как есть — значит удалить
    # строку всем, кто автопринятие включил, и молча вернуть их к дефолту.

    def test_enabling_the_auto_answer_alone_keeps_the_row(self):
        """Включённое автопринятие — само по себе повод хранить строку.

        У FOP2 строку оправдывает выключение (дефолт колонки TRUE), здесь —
        включение (дефолт FALSE). Иначе запись с одним лишь auto_answer=TRUE
        ушла бы в DELETE, и оператор снова получал бы обычные звонки.
        """
        self._save({"auto_answer": True})
        calls = self.db.cursor.calls
        self.assertFalse(any("DELETE FROM user_sip_settings" in s for s, _ in calls))
        sql, params = next(
            (s, p) for s, p in calls if "INSERT INTO user_sip_settings" in s
        )
        self.assertIn("auto_answer", sql)
        # Автопринятие и задержка встали сразу за флагом FOP2 (params[7]) и до
        # changed_by — так все прежние позиционные проверки остались валидными.
        self.assertIs(True, params[8])
        # Задержку не прислали — она остаётся унаследованной (NULL), а не
        # материализуется числом: иначе оператор навсегда отвязался бы от
        # общей задержки отдела, просто потому что ему включили автоприём.
        self.assertIsNone(params[9])

    def test_only_the_auto_answer_change_is_not_treated_as_no_op(self):
        """PUT, где поменялось только автопринятие, обязан дойти до базы."""
        self._save({"auto_answer": True})
        self.assertNotEqual([], self.db.cursor.calls)

    def test_turning_the_auto_answer_off_keeps_the_row(self):
        """Личное «выключено» — это настройка, и она обязана пережить чистку.

        С появлением общего автоприёма отдела выключенный флаг перестал быть
        «состоянием по умолчанию»: у отдела может стоять «включено», и удаление
        строки вернуло бы человеку ровно то, от чего его отключили. Требование
        владельца прямое: своё у оператора сохраняется.
        """
        self.current["auto_answer"] = True
        self._save({"auto_answer": False})
        calls = self.db.cursor.calls
        self.assertFalse(any("DELETE FROM user_sip_settings" in s for s, _ in calls))
        _, params = next(
            (s, p) for s, p in calls if "INSERT INTO user_sip_settings" in s
        )
        self.assertIs(False, params[8])

    def test_returning_the_auto_answer_to_the_department_releases_the_row(self):
        """А вот «как у отдела» персональных значений не оставляет — строка уходит."""
        self.current["auto_answer"] = True
        self._save({"auto_answer": "inherit", "auto_answer_delay": "inherit"})
        self.assertTrue(any("DELETE FROM user_sip_settings" in s for s in self._sql()))

    def test_a_personal_delay_keeps_the_row_even_with_the_flag_off(self):
        """Выключили автопринятие — персональная задержка не должна пропасть.

        Строку держит сам факт персонального значения, а не его истинность:
        иначе временное выключение стирало бы настроенные секунды, и при
        повторном включении оператор получал бы задержку отдела.
        """
        self.current["auto_answer"] = True
        self.current["auto_answer_delay"] = 5
        self._save({"auto_answer": False})
        calls = self.db.cursor.calls
        self.assertFalse(any("DELETE FROM user_sip_settings" in s for s, _ in calls))
        _, params = next(
            (s, p) for s, p in calls if "INSERT INTO user_sip_settings" in s
        )
        self.assertIs(False, params[8])
        self.assertEqual(5, params[9])

    def test_the_delay_from_the_form_arrives_as_a_number(self):
        """Форма присылает строку, в SMALLINT-колонку обязано уехать число.

        Через _field() задержку гонять нельзя: сравнение '5' != 5 в блоке
        «что-то поменялось» давало бы «поменялось» всегда, а в снимке истории
        появилась бы строка вместо числа.
        """
        self._save({"auto_answer": True, "auto_answer_delay": " 5 "})
        _, params = next(
            (s, p) for s, p in self.db.cursor.calls if "INSERT INTO user_sip_settings" in s
        )
        self.assertEqual(5, params[9])
        self.assertIsInstance(params[9], int)

    def test_an_absurd_delay_is_clamped_instead_of_refused(self):
        """Опечатка в секундах не должна давать «минуту окна без кнопок».

        Верх зажимаем потолком, низ — нулём (ноль легален: «отвечать сразу»).
        """
        self._save({"auto_answer": True, "auto_answer_delay": 9999})
        _, params = next(
            (s, p) for s, p in self.db.cursor.calls if "INSERT INTO user_sip_settings" in s
        )
        self.assertEqual(self.ns["SIP_AUTO_ANSWER_DELAY_MAX"], params[9])

    def test_the_auto_answer_is_written_to_history(self):
        """Настройка меняет поведение телефона на глазах у клиента.

        «Кто включил» спрашивают первым делом, поэтому и флаг, и секунды идут
        в снимок как есть — и секунды именно числом (историю читают json'ом).
        """
        self._save({"auto_answer": True, "auto_answer_delay": "3"})
        _, params = next(
            (s, p) for s, p in self.db.cursor.calls if "INSERT INTO sip_config_history" in s
        )
        snapshot = json.loads(params[2])
        self.assertIs(True, snapshot["auto_answer"])
        self.assertEqual(3, snapshot["auto_answer_delay"])

    def test_new_columns_are_appended_and_never_wedged_into_the_middle(self):
        """_sip_operator_row читает row по индексам — порядок колонок и есть контракт.

        Провайдер, SIP-логин и учётка кабинета Binotel добавлялись уже после
        fop2_enabled. Вставка любой из них в середину SELECT сдвинула бы всё,
        что ниже, и раздел начал бы показывать чужие значения — например,
        подставил бы имя редактора в поле домена.
        """
        columns = _select_columns(self.ns["_SIP_OPERATOR_SELECT"])
        # Столько колонок, сколько индексов читает маппер: лишняя (или забытая)
        # колонка — это и есть сдвиг.
        self.assertEqual(_max_row_index("_sip_operator_row") + 1, len(columns))
        # Прежний «последний» флаг стоит там, где его ждёт row[21], а хвост
        # занят полями Binotel — в том порядке, в каком их дописывали.
        self.assertTrue(columns[21].endswith("AS fop2_enabled"), columns[21])
        self.assertTrue(columns[22].endswith("AS department_provider"), columns[22])
        self.assertTrue(columns[23].endswith("AS sip_login"), columns[23])
        # Автопринятие дописано перед признаком пароля кабинета: тот обязан
        # остаться последним (это же требует комментарий в самом SQL).
        self.assertTrue(columns[27].endswith("AS auto_answer"), columns[27])
        self.assertTrue(columns[28].endswith("AS auto_answer_delay"), columns[28])
        # Ярус отдела и направление — следующая партия, и снова ПЕРЕД хвостом.
        self.assertTrue(columns[29].endswith("AS department_auto_answer"), columns[29])
        self.assertTrue(
            columns[30].endswith("AS department_auto_answer_delay"), columns[30])
        self.assertTrue(columns[32].endswith("AS direction_id"), columns[32])
        self.assertTrue(columns[33].endswith("AS direction_name"), columns[33])
        # Признак пароля Binotel когда-то был последним; учётка Oktell дописана
        # ПОСЛЕ него, а не на его место — именно так и положено расти этому
        # SELECT'у. Проверяем обоих: уедет любой — маппер начнёт читать соседа.
        self.assertTrue(
            columns[34].endswith("AS has_binotel_cabinet_password"), columns[34])
        self.assertTrue(columns[35].endswith("AS oktell_cabinet_login"), columns[35])
        self.assertTrue(
            columns[36].endswith("AS has_oktell_cabinet_password"), columns[36])
        # Код отдела дописан следующим: по нему карточка узнаёт отдел, чья
        # телефония — кабинет Oktell.
        self.assertTrue(columns[37].endswith("AS department_code"), columns[37])
        # Ярус автосброса исходящего (11.10.2026) — за кодом отдела.
        self.assertTrue(
            columns[38].endswith("AS department_ring_timeout_rings"), columns[38])
        # Модель группы и «FOP2 по группе» (07.12.2026) — новый хвост.
        self.assertTrue(columns[39].endswith("AS group_model"), columns[39])
        self.assertTrue(columns[-1].endswith("AS fop2_by_group"), columns[-1])

    def test_fop2_default_sql_matches_the_python_rule(self):
        """Своего значения нет — вход в FOP2 по группе (только «Основа», 07.12.2026).

        Правило записано дважды: выражением в SELECT (оно решает, что получит телефон) и
        в db.core.sip_fop2_default (по нему сохранение решает, держать ли строку). Разойдутся —
        сохранение начнёт стирать или навечно закреплять чужое значение."""
        sql = " ".join(self.ns["_SIP_OPERATOR_SELECT"].split())
        self.assertIn("COALESCE(s.fop2_enabled, %s) AS fop2_enabled"
                      % self.ns["sip_fop2_default_sql"]('grp.group_model'), sql)
        self.assertNotIn("COALESCE(s.fop2_enabled, TRUE)", sql)
        self.assertIn("g.calculation_model_code AS group_model", sql)

    def test_the_auto_answer_columns_are_read_raw_and_not_collapsed(self):
        """COALESCE(s.auto_answer, FALSE) схлопнул бы «как у отдела» с «выключено».

        Третье состояние обязано доехать до Python: именно оно отличает
        «человек выключил себе» от «человек ничего не настраивал».
        """
        sql = " ".join(self.ns["_SIP_OPERATOR_SELECT"].split())
        self.assertIn("s.auto_answer AS auto_answer", sql)
        self.assertIn("s.auto_answer_delay AS auto_answer_delay", sql)
        self.assertNotIn("COALESCE(s.auto_answer, FALSE)", sql)
        self.assertNotIn("COALESCE(s.auto_answer_delay", sql)

    def test_the_ring_timeout_tier_is_read_raw_and_not_collapsed(self):
        """COALESCE(dc.ring_timeout_rings, 0) молча выключил бы автосброс всем.

        NULL здесь — «отдел не задавал», и действуют пять гудков: сброс включён
        у всех по умолчанию (решение владельца), 0 — «не сбрасывать». Схлопни
        одно в другое — и каждый отдел, где поле не трогали, остался бы без
        сброса. Тесты резолвера этого не заметят: они кормят его готовой строкой.
        """
        sql = " ".join(self.ns["_SIP_OPERATOR_SELECT"].split())
        self.assertIn("dc.ring_timeout_rings AS department_ring_timeout_rings", sql)
        self.assertNotIn("COALESCE(dc.ring_timeout_rings", sql)

    def test_the_direction_join_never_drops_anyone(self):
        """Направление подтягиваем ТОЛЬКО левым join'ом.

        В разделе живут и стажёры, а направления у них нет вовсе: INNER JOIN
        вычеркнул бы их из списка вместе с их номерами — и выглядело бы это
        как потерянные настройки, а не как отсутствующее направление.
        """
        sql = " ".join(self.ns["_SIP_OPERATOR_SELECT"].split())
        self.assertIn("LEFT JOIN directions dir ON dir.id = u.direction_id", sql)
        self.assertNotIn("JOIN directions dir ON dir.id = u.direction_id",
                         sql.replace("LEFT JOIN directions", "X"))
        # Источник — сам сотрудник, а не его группа: у группы направление бывает
        # архивной версией того же самого, и фильтр по ней терял бы людей.
        self.assertIn("u.direction_id AS direction_id", sql)

    def test_the_cabinet_password_never_leaves_the_database(self):
        """Панель получает только признак «пароль задан».

        Список операторов видит каждый глава отдела и СВ ОП; сам пароль от
        кабинета Binotel — это доступ к настройкам телефонии всей компании,
        и в выборку раздела он попадать не должен ни в каком виде. Пароль
        кабинета Oktell — ровно та же история: им клиент входит в АТС за
        оператора, и в списке из полутора сотен строк ему делать нечего.

        Место признака в SELECT здесь не проверяем — за порядок колонок
        отвечает test_new_columns_are_appended_and_never_wedged_into_the_middle;
        два теста с одним утверждением разъезжаются при первой же правке.
        """
        select = self.ns["_SIP_OPERATOR_SELECT"]
        columns = _select_columns(select)
        for secret in ("b.cabinet_password", "ok.cabinet_password"):
            self.assertTrue(all(secret not in c
                                for c in columns if "IS NOT NULL" not in c), columns)
            self.assertTrue(any("(NULLIF(%s, '') IS NOT NULL)" % secret in c
                                for c in columns), columns)

    def test_sip_login_is_forced_empty_on_a_local_pbx(self):
        """У локальной АТС логин и есть номер — отдельное поле там только мусор.

        Отдел могли перевести на Binotel и обратно. Оставшийся от той жизни
        логин увёл бы телефон регистрироваться чужой учёткой провайдера, а не
        своим внутренним номером.
        """
        self.current["sip_login"] = "sip-fixture-912"
        self._save({"sip_login": "sip-fixture-912", "sip_password": "own"})
        _, params = next(
            (s, p) for s, p in self.db.cursor.calls if "INSERT INTO user_sip_settings" in s)
        self.assertEqual("", params[3])
        # Раз логина нет, то и на занятость его проверять незачем.
        self.assertEqual([], self.checked_logins)

    def test_cabinet_fields_are_ignored_but_not_wiped_on_a_local_pbx(self):
        """Поля кабинета в «Таксопарках» не показываются — и не должны стираться.

        Форма отдаёт их пустыми просто потому, что их там нет. Если принять эту
        пустоту за «очистить», перевод отдела на Binotel и обратно молча снёс бы
        всем учётки кабинета вместе с возможностью менять статус.
        """
        self.current["binotel_cabinet_login"] = "op@tez.kz"
        self._save({"binotel_cabinet_login": "", "binotel_employee_id": "",
                    "sip_password": "own"})
        self.assertFalse(any("INSERT INTO binotel_user_accounts" in s for s in self._sql()))
        _, params = next(
            (s, p) for s, p in self.db.cursor.calls if "INSERT INTO sip_config_history" in s)
        self.assertEqual("op@tez.kz", json.loads(params[2])["binotel_cabinet_login"])

    def test_clearing_every_override_removes_the_row(self):
        self.current.update({"sip_password": "s3cret", "autodial_number": "2024"})
        self._save({"sip_password": "", "autodial_number": ""})
        self.assertTrue(any("DELETE FROM user_sip_settings" in s for s in self._sql()))

    def test_history_row_is_scoped_to_the_operator_and_masks_password(self):
        self._save({"sip_password": "supersecret"})
        sql, params = next(
            (s, p) for s, p in self.db.cursor.calls if "INSERT INTO sip_config_history" in s
        )
        self.assertIn("target_user_id", sql)
        self.assertEqual(7, params[0])
        self.assertEqual(41, params[1])
        snapshot = json.loads(params[2])
        self.assertNotIn("supersecret", params[2])
        self.assertTrue(snapshot["sip_password"].endswith("et"))
        # Провайдер отдела виден в истории: по ней разбирают, почему у
        # сотрудника «пропал» автодозвон после перевода отдела на Binotel.
        self.assertEqual("asterisk", snapshot["provider"])


class SaveUserSipSettingsBinotelTests(unittest.TestCase):
    """Карточка сотрудника в отделе на Binotel: другой набор полей.

    Провайдер сохранение берёт САМО, из отдела сотрудника, — payload'у тут не
    верят. Иначе форма «Таксопарков», случайно открытая на тезовце, вернула бы
    ему автодозвон и вход в FOP2, которых у провайдера нет.
    """

    def setUp(self):
        self.ns = _database_namespace({
            "save_user_sip_settings", "_mask_sip_secret", "_sip_operator_row",
            "normalize_sip_domain",
        })
        self.db = _StubDb(self.ns)
        self.db.normalize_sip_domain = self.ns["normalize_sip_domain"]
        self.current = dict(OPERATOR_STATE)
        self.current.update({
            "department_provider": "binotel",
            "department_name": "Тез КЦ",
            "sip_number": "6715",
            # Устоявшееся состояние тезовца: FOP2 у него уже выключен.
            "fop2_enabled": False,
        })
        self.db.get_sip_operator = lambda user_id: dict(self.current)
        self.db.get_sip_config = _no_common_tier
        self.db.find_sip_number_owners = lambda entries, exclude_user_ids=None: {}
        self.login_owner = None
        self.checked_logins = []

        def _find_login(sip_login, exclude_user_ids=None):
            self.checked_logins.append((sip_login, exclude_user_ids))
            return self.login_owner
        self.db.find_sip_login_owner = _find_login

    def _save(self, payload):
        return self.ns["save_user_sip_settings"](self.db, 41, payload, changed_by=7)

    def _call(self, marker):
        return next((c for c in self.db.cursor.calls if marker in c[0]), None)

    def test_the_login_is_stored_verbatim(self):
        """Логин провайдера через normalize_sip_identifier не гоняем.

        Тот режет «@» и «:» и рубит строку на 64 символах — а здесь это
        выданная Binotel непрозрачная строка: «почищенный» логин становится
        просто чужим, и регистрация не проходит.
        """
        self._save({"sip_login": "sip-fixture-912@sip52:5060", "sip_password": "V3ry"})
        sql, params = self._call("INSERT INTO user_sip_settings")
        self.assertIn("sip_login", sql.split("VALUES", 1)[0])
        self.assertEqual("sip-fixture-912@sip52:5060", params[3])

    def test_autodial_is_wiped_and_fop2_forced_off(self):
        """Отдел могли перевести на Binotel с локальной АТС.

        Остатки прошлой жизни — второй номер и включённый FOP2 — телефон
        честно попробует поднять: аккаунт в никуда плюс вечный спиннер входа
        в FOP2. Гасим их на записи, а не надеемся на форму.
        """
        self.current.update({
            "autodial_number": "3001", "autodial_password": "own",
            "autodial_domain": "dialer.sales", "fop2_enabled": True,
        })
        self._save({"sip_login": "sip-fixture-912", "autodial_number": "3001",
                    "autodial_password": "own", "fop2_enabled": True})
        _, params = self._call("INSERT INTO user_sip_settings")
        self.assertEqual(("", "", ""), (params[4], params[5], params[6]))
        self.assertIs(False, params[7])

    def test_the_auto_answer_is_not_wiped_for_binotel(self):
        """А вот автопринятие у Binotel гасить НЕЛЬЗЯ, в отличие от соседей выше.

        Автодозвон и FOP2 — механика локальной АТС, и у Тез их нет физически.
        Автопринятие же живёт целиком в телефоне (окно входящего и таймер
        ответа), АТС о нём не знает — значит оно и в Тез КЦ обязано работать.
        Поэтому разбор стоит ВНЕ ветки провайдера; правка «по аналогии» с
        соседним тестом выключила бы настройку всему отделу.
        """
        self._save({"sip_login": "sip-fixture-912", "auto_answer": True,
                    "auto_answer_delay": "3"})
        _, params = self._call("INSERT INTO user_sip_settings")
        self.assertIs(True, params[8])
        self.assertEqual(3, params[9])

    def test_a_login_taken_by_someone_else_is_refused(self):
        """Логин уникален глобально: двое с одним отбирают регистрацию друг у друга."""
        self.login_owner = {"user_id": 9, "name": "Чужой"}
        with self.assertRaises(ValueError) as ctx:
            self._save({"sip_login": "sip-fixture-912"})
        self.assertIn("Чужой", str(ctx.exception))
        self.assertIn("sip-fixture-912", str(ctx.exception))
        self.assertEqual([], self.db.cursor.calls)

    def test_an_unchanged_login_is_not_rechecked(self):
        """Иначе сотрудник спотыкался бы о собственный логин при любой правке."""
        self.current["sip_login"] = "sip-fixture-912"
        self._save({"binotel_employee_id": "480431", "binotel_cabinet_login": "op@tez.kz"})
        self.assertEqual([], self.checked_logins)

    # ── Учётка веб-кабинета ──────────────────────────────────────────────────

    def test_an_empty_cabinet_password_does_not_erase_the_stored_one(self):
        """Пустой пароль = «не менять» — ровно так ведёт себя и сам кабинет.

        Глава отдела правит employeeID, пароль не вводит (его и не показывают).
        Прими эту пустоту за значение — и телефон потеряет доступ в кабинет,
        то есть перестанет переключать статусы.
        """
        self.current.update({"binotel_cabinet_login": "op@tez.kz",
                             "has_binotel_cabinet_password": True})
        self._save({"binotel_employee_id": "480431", "binotel_cabinet_password": ""})
        sql, params = self._call("INSERT INTO binotel_user_accounts")
        self.assertIn("cabinet_password = COALESCE( NULLIF(EXCLUDED.cabinet_password, ''), "
                      "binotel_user_accounts.cabinet_password)", sql)
        self.assertEqual("", params[2])   # пустую строку съест NULLIF на стороне БД

    def test_an_empty_cabinet_password_alone_is_not_a_change(self):
        """«Сохранить», ничего не тронув, не должно писать в базу вообще.

        Если считать пустой пароль изменением, каждое открытие карточки
        плодило бы строку в истории и переставляло updated_at/updated_by.
        """
        self.current["binotel_cabinet_login"] = "op@tez.kz"
        self._save({"binotel_cabinet_password": "   "})
        self.assertEqual([], self.db.cursor.calls)

    def test_a_new_cabinet_password_is_written(self):
        self._save({"binotel_cabinet_login": "op@tez.kz",
                    "binotel_cabinet_password": "supersecret"})
        _, params = self._call("INSERT INTO binotel_user_accounts")
        self.assertEqual("supersecret", params[2])

    def test_the_cabinet_password_never_reaches_the_history(self):
        """Вкладку «История» видит вся панель, а это доступ в кабинет провайдера.

        Маскировать его, как SIP-пароль, мало: даже «su…et» — подсказка.
        В историю уходит только факт замены.
        """
        self._save({"binotel_cabinet_login": "op@tez.kz",
                    "binotel_cabinet_password": "supersecret"})
        _, params = self._call("INSERT INTO sip_config_history")
        self.assertNotIn("supersecret", params[2])
        snapshot = json.loads(params[2])
        self.assertNotIn("binotel_cabinet_password", snapshot)
        self.assertIs(True, snapshot["binotel_cabinet_password_set"])
        # Логин и employeeID секретами не считаются — по ним и разбирают инциденты.
        self.assertEqual("op@tez.kz", snapshot["binotel_cabinet_login"])
        self.assertEqual("binotel", snapshot["provider"])

    def test_the_history_marks_a_save_without_a_new_password(self):
        """Обратный случай того же флага: пароль не трогали — и это видно."""
        self.current["binotel_cabinet_login"] = "op@tez.kz"
        self._save({"binotel_employee_id": "480431"})
        _, params = self._call("INSERT INTO sip_config_history")
        self.assertIs(False, json.loads(params[2])["binotel_cabinet_password_set"])


def _osnova(rows):
    """Строки массовой выборки — сотрудники «Основы»: модель группы последней колонкой.
    Вход в FOP2 по умолчанию у них включён (db.core.sip_fop2_default, 07.12.2026), и прежние
    проверки про «выключенный FOP2 держит строку» остаются про то же самое."""
    return [tuple(row) + ('op_osnova',) for row in rows]


class BulkUpdateSipOverridesTests(unittest.TestCase):
    """Массовое изменение пароля/домена и входа в FOP2 (Ctrl-выбор в списке)."""

    def setUp(self):
        self.ns = _database_namespace({
            "bulk_update_user_sip_overrides", "_mask_sip_secret", "normalize_sip_domain",
        })
        # (id, name, sip_password, sip_domain, autodial_number, autodial_password,
        #  autodial_domain, sip_number, department_sip_server, department_autodial_server,
        #  fop2_enabled, sip_login, auto_answer, auto_answer_delay)
        # sip_login массовая правка не меняет, но обязана дотащить до апсерта —
        # иначе чистка пароля посчитает строку пустой и удалит учётку Binotel.
        # Автопринятие и его задержка — по той же причине в конце строки; None
        # у обоих значит «как у отдела», а не «выключено».
        rows = [
            (1, 'Иван', '', '', '2024', '', '', '1024', '', '', True, '', None, None),        # автодозвон есть, персональных нет
            (2, 'Пётр', 'own', 'pbx.old', '', '', '', '1088', '', '', True, '', None, None),  # были персональные значения
            (3, 'Мария', '', 'pbx.new', '', '', '', '1099', '', '', True, '', None, None),    # уже с нужным доменом — не трогаем
        ]
        self.db = _StubDb(self.ns, _FakeCursor(_osnova(rows)))
        self.db.normalize_sip_domain = self.ns["normalize_sip_domain"]
        # Общего яруса нет: домен по умолчанию берётся только у отдела.
        self.db.get_sip_config = _no_common_tier
        self.db.get_sip_operators_by_ids = lambda ids: [{"id": i} for i in ids]
        self.owners = {}
        self.checked = []

        def _find(entries, exclude_user_ids=None):
            self.checked = list(entries)
            self.excluded = exclude_user_ids
            return self.owners
        self.db.find_sip_number_owners = _find

    def _bulk(self, payload, ids=(1, 2, 3)):
        return self.ns["bulk_update_user_sip_overrides"](self.db, list(ids), payload, changed_by=7)

    def _batched(self, marker):
        return next((c for c in self.db.cursor.calls if marker in c[0]), None)

    def test_empty_selection_or_fields_are_refused(self):
        with self.assertRaises(ValueError):
            self._bulk({"sip_domain": "pbx.new"}, ids=())
        with self.assertRaises(ValueError):
            self._bulk({"sip_number": "1024"})

    def test_only_listed_fields_change_and_numbers_survive(self):
        self._bulk({"sip_domain": "pbx.new"})
        _, values, _ = self._batched("INSERT INTO user_sip_settings")
        by_id = {row[0]: row for row in values}
        # Домен применён обоим, у кого он отличался; сотрудник 3 уже такой — пропущен.
        self.assertEqual({1, 2}, set(by_id))
        self.assertEqual("pbx.new", by_id[1][2])
        # Кортеж апсерта: id, пароль, домен, SIP-логин, номер автодозвона, его
        # пароль и домен, флаг FOP2, автор. Логин встал третьим, поэтому всё
        # начиная с автодозвона сдвинулось на одну позицию вправо.
        self.assertEqual("2024", by_id[1][4])   # номер автодозвона не тронут
        self.assertEqual("own", by_id[2][1])    # персональный пароль не тронут

    def test_domain_change_rechecks_numbers_on_the_new_pbx(self):
        """Переезд на другой домен может столкнуть номера с уже занятыми там."""
        self._bulk({"sip_domain": "pbx.new"})
        self.assertIn(("1024", "pbx.new"), self.checked)
        # Автодозвон не переезжает, а своей АТС у отдела нет — домен пустой.
        # Раньше сюда подставлялся общий sip_server; яруса больше нет, и такую
        # пару SQL занятости просто не сверяет (WHERE w.dom <> '').
        self.assertIn(("2024", ""), self.checked)
        self.assertEqual([1, 2, 3], self.excluded)           # своих из проверки исключаем

    def test_conflict_on_the_target_domain_blocks_the_whole_batch(self):
        self.owners = {("1024", "pbx.new"): {"user_id": 9, "name": "Чужой", "kind": "main"}}
        with self.assertRaises(ValueError) as ctx:
            self._bulk({"sip_domain": "pbx.new"})
        self.assertIn("Чужой", str(ctx.exception))
        self.assertIn("pbx.new", str(ctx.exception))
        self.assertEqual([], [c for c in self.db.cursor.calls if "INSERT" in c[0]])

    def test_department_domain_is_the_default_in_bulk_too(self):
        """Сотрудник отдела с своей АТС считается на её домене, а не на общем."""
        rows = [(1, 'Иван', '', '', '', '', '', '1024', 'pbx.sales', '', True, '', False, 2)]
        self.db = _StubDb(self.ns, _FakeCursor(_osnova(rows)))
        self.db.normalize_sip_domain = self.ns["normalize_sip_domain"]
        self.db.get_sip_config = _no_common_tier
        self.db.get_sip_operators_by_ids = lambda ids: []
        self.db.find_sip_number_owners = lambda entries, exclude_user_ids=None: (
            self.checked.extend(entries) or {})
        self.checked = []
        self._bulk({"sip_password": "x"}, ids=(1,))
        self.assertEqual([("1024", "pbx.sales")], self.checked)

    def test_two_selected_landing_on_one_number_and_domain_are_refused(self):
        rows = [
            (1, 'Иван', '', '', '', '', '', '1024', '', '', True, '', False, 2),
            (2, 'Пётр', '', 'pbx.old', '', '', '', '1024', '', '', True, '', False, 2),   # тот же номер, но другая АТС
        ]
        self.db = _StubDb(self.ns, _FakeCursor(_osnova(rows)))
        self.db.normalize_sip_domain = self.ns["normalize_sip_domain"]
        self.db.get_sip_config = _no_common_tier
        self.db.find_sip_number_owners = lambda entries, exclude_user_ids=None: {}
        with self.assertRaises(ValueError) as ctx:
            self._bulk({"sip_domain": "pbx.new"}, ids=(1, 2))
        self.assertIn("достанется двоим", str(ctx.exception))
        self.assertIn("Иван", str(ctx.exception))
        self.assertIn("Пётр", str(ctx.exception))

    def test_moving_onto_a_selected_neighbours_number_is_refused(self):
        """Дыра в защите от дублей: find_sip_number_owners исключает всю выборку,
        поэтому переезжающий вставал ровно на номер того выбранного, кто с места
        не двинулся, — молча и с 200 в ответ. Стоящие занимают свои пары."""
        rows = [
            (1, 'Иван', '', 'pbx.new', '', '', '', '1024', '', '', True, '', False, 2),   # уже там — не двинется
            (2, 'Пётр', '', 'pbx.old', '', '', '', '1024', '', '', True, '', False, 2),   # переезжает на pbx.new
        ]
        self.db = _StubDb(self.ns, _FakeCursor(_osnova(rows)))
        self.db.normalize_sip_domain = self.ns["normalize_sip_domain"]
        self.db.get_sip_config = _no_common_tier
        self.db.get_sip_operators_by_ids = lambda ids: [{"id": i} for i in ids]
        self.db.find_sip_number_owners = lambda entries, exclude_user_ids=None: {}
        with self.assertRaises(ValueError) as ctx:
            self._bulk({"sip_domain": "pbx.new"}, ids=(1, 2))
        self.assertIn("достанется двоим", str(ctx.exception))
        self.assertIn("Иван", str(ctx.exception))
        self.assertEqual([], [c for c in self.db.cursor.calls if "INSERT" in c[0]])

    def test_two_standing_on_one_pair_do_not_block_each_other(self):
        """Задвоенная пара сама по себе пачку не валит: если оба выбранных с места
        не двигаются, спорить не о чем — было так и осталось."""
        rows = [
            (1, 'Иван', '', '', '', '', '', '1024', '', '', True, '', False, 2),
            (2, 'Пётр', '', '', '', '', '', '1024', '', '', True, '', False, 2),
        ]
        self.db = _StubDb(self.ns, _FakeCursor(_osnova(rows)))
        self.db.normalize_sip_domain = self.ns["normalize_sip_domain"]
        self.db.get_sip_config = _no_common_tier
        self.db.get_sip_operators_by_ids = lambda ids: [{"id": i} for i in ids]
        self.db.find_sip_number_owners = lambda entries, exclude_user_ids=None: {}
        self._bulk({"fop2_enabled": False}, ids=(1, 2))
        _, values, _ = self._batched("INSERT INTO user_sip_settings")
        self.assertEqual({1, 2}, {row[0] for row in values})

    def test_everything_runs_in_batches_not_per_user(self):
        self._bulk({"sip_domain": "pbx.new"})
        inserts = [c for c in self.db.cursor.calls if "INSERT INTO user_sip_settings" in c[0]]
        history = [c for c in self.db.cursor.calls if "INSERT INTO sip_config_history" in c[0]]
        self.assertEqual(1, len(inserts))
        self.assertEqual(1, len(history))
        self.assertEqual(2, len(history[0][1]))

    def test_clearing_the_last_override_removes_the_row(self):
        self._bulk({"sip_password": "", "sip_domain": ""}, ids=(2,))
        deletes = [c for c in self.db.cursor.calls if "DELETE FROM user_sip_settings" in c[0]]
        self.assertEqual(1, len(deletes))
        self.assertEqual(([2],), deletes[0][1])

    def test_row_with_a_number_is_kept_even_with_empty_overrides(self):
        # У сотрудника 1 есть номер автодозвона — строку удалять нельзя.
        self._bulk({"sip_password": "", "sip_domain": ""}, ids=(1,))
        self.assertIsNone(self._batched("DELETE FROM user_sip_settings"))
        self.assertIsNone(self._batched("INSERT INTO user_sip_settings"))

    def test_history_is_scoped_per_operator_and_masks_the_password(self):
        self._bulk({"sip_password": "supersecret"}, ids=(1,))
        _, values, template = self._batched("INSERT INTO sip_config_history")
        changed_by, target_user_id, snapshot = values[0]
        self.assertEqual((7, 1), (changed_by, target_user_id))
        self.assertNotIn("supersecret", snapshot)
        self.assertTrue(json.loads(snapshot)["bulk"])
        self.assertIn("%s::jsonb", template)


    # ── Вход в FOP2 мультивыбором ────────────────────────────────────────────
    # Ради этого раздел и получил массовую правку: выключать FOP2 приходилось
    # заходя в карточку каждого сотрудника по отдельности.

    def _potok_row(self, fop2, sip_password=''):
        """Подменяет выборку на одного сотрудника «Потока» (модель группы op_potok)."""
        rows = [(2, 'Пётр', sip_password, '', '', '', '', '1088', '', '', fop2, '', None, None, 'op_potok')]
        self.db = _StubDb(self.ns, _FakeCursor(rows))
        self.db.normalize_sip_domain = self.ns["normalize_sip_domain"]
        self.db.get_sip_config = _no_common_tier
        self.db.get_sip_operators_by_ids = lambda ids: [{"id": i} for i in ids]
        self.db.find_sip_number_owners = lambda entries, exclude_user_ids=None: {}

    def test_bulk_fop2_off_for_potok_releases_the_row(self):
        """Массово выключить FOP2 «Потоку» — значение правила группы: строка не нужна."""
        self._potok_row(True)
        self._bulk({"fop2_enabled": False}, ids=(2,))
        self.assertIsNotNone(self._batched("DELETE FROM user_sip_settings"))
        self.assertIsNone(self._batched("INSERT INTO user_sip_settings"))

    def test_bulk_fop2_on_for_potok_keeps_the_row(self):
        """Массово включить FOP2 «Потоку» — своё значение против правила: строка держится."""
        self._potok_row(False)
        self._bulk({"fop2_enabled": True}, ids=(2,))
        self.assertIsNotNone(self._batched("INSERT INTO user_sip_settings"))
        self.assertIsNone(self._batched("DELETE FROM user_sip_settings"))

    def test_bulk_select_reads_the_group_rule(self):
        """Выборка массовой правки берёт FOP2 по тому же правилу группы, что и раздел."""
        self._potok_row(False)
        self._bulk({"fop2_enabled": True}, ids=(2,))
        select = next(sql for sql, *_ in self.db.cursor.calls if "FROM users u" in sql)
        self.assertIn("COALESCE(s.fop2_enabled, %s)" % self.ns["sip_fop2_default_sql"]('grp.group_model'),
                      select)
        self.assertNotIn("COALESCE(s.fop2_enabled, TRUE)", select)

    def _only_fop2_off(self, sip_password='', sip_domain=''):
        """Подменяет выборку на одного Петра с выключенным FOP2."""
        rows = [(2, 'Пётр', sip_password, sip_domain, '', '', '', '1088', '', '', False, '', None, None)]
        self.db = _StubDb(self.ns, _FakeCursor(_osnova(rows)))
        self.db.normalize_sip_domain = self.ns["normalize_sip_domain"]
        self.db.get_sip_config = _no_common_tier
        self.db.get_sip_operators_by_ids = lambda ids: [{"id": i} for i in ids]
        self.db.find_sip_number_owners = lambda entries, exclude_user_ids=None: {}

    def test_the_flag_alone_is_a_valid_bulk_change(self):
        """Один только выключатель — уже повод для записи, а не «нет полей»."""
        self._bulk({"fop2_enabled": False})
        _, values, _ = self._batched("INSERT INTO user_sip_settings")
        self.assertEqual({1, 2, 3}, {row[0] for row in values})
        self.assertEqual([False, False, False], [row[7] for row in values])
        # Пароль и домен у каждого остались своими: их в payload'е не было.
        by_id = {row[0]: row for row in values}
        self.assertEqual("own", by_id[2][1])
        self.assertEqual("pbx.old", by_id[2][2])

    def test_flag_only_change_does_not_recheck_the_numbers(self):
        """Номера не двигаются, значит и сверять занятость нечего: иначе давно
        задвоенная в данных пара завалила бы всю пачку чужим номером."""
        self._bulk({"fop2_enabled": False})
        self.assertEqual([], self.checked)

    def test_conflicting_numbers_do_not_block_turning_fop2_off(self):
        """Два выбранных с одним номером на одной АТС — не повод отказать в
        выключении FOP2: пара как была задвоена, так и останется."""
        rows = [
            (1, 'Иван', '', '', '', '', '', '1024', '', '', True, '', False, 2),
            (2, 'Пётр', '', '', '', '', '', '1024', '', '', True, '', False, 2),
        ]
        self.db = _StubDb(self.ns, _FakeCursor(_osnova(rows)))
        self.db.normalize_sip_domain = self.ns["normalize_sip_domain"]
        self.db.get_sip_config = _no_common_tier
        self.db.get_sip_operators_by_ids = lambda ids: [{"id": i} for i in ids]
        self.db.find_sip_number_owners = lambda entries, exclude_user_ids=None: {}
        self._bulk({"fop2_enabled": False}, ids=(1, 2))
        _, values, _ = self._batched("INSERT INTO user_sip_settings")
        self.assertEqual({1, 2}, {row[0] for row in values})

    def test_a_string_from_the_form_turns_the_flag_off(self):
        """JSON присылает bool, multipart — '0': str(False) сошла бы за истину."""
        self._bulk({"fop2_enabled": "0"}, ids=(1,))
        _, values, _ = self._batched("INSERT INTO user_sip_settings")
        self.assertIs(False, values[0][7])

    def test_an_unchanged_flag_writes_nothing(self):
        """FOP2 у всех и так включён — повторное «включить» ничего не пишет."""
        self._bulk({"fop2_enabled": True})
        self.assertIsNone(self._batched("INSERT INTO user_sip_settings"))
        self.assertIsNone(self._batched("DELETE FROM user_sip_settings"))
        self.assertIsNone(self._batched("INSERT INTO sip_config_history"))

    def test_clearing_overrides_keeps_the_row_of_someone_without_fop2(self):
        """Тот самый молчаливый откат: чистка пароля удаляла строку целиком, и
        сотрудник, снятый с очередей, возвращался в них сам собой."""
        self._only_fop2_off(sip_password='own', sip_domain='pbx.old')
        self._bulk({"sip_password": "", "sip_domain": ""}, ids=(2,))
        self.assertIsNone(self._batched("DELETE FROM user_sip_settings"))
        _, values, _ = self._batched("INSERT INTO user_sip_settings")
        self.assertIs(False, values[0][7])

    def test_turning_the_flag_back_on_releases_the_row(self):
        """Выключатель был единственным персональным значением — пустышку не храним."""
        self._only_fop2_off()
        self._bulk({"fop2_enabled": True}, ids=(2,))
        deletes = [c for c in self.db.cursor.calls if "DELETE FROM user_sip_settings" in c[0]]
        self.assertEqual(1, len(deletes))
        self.assertEqual(([2],), deletes[0][1])

    def test_the_flag_is_written_to_history(self):
        """Флаг решает, доходят ли до сотрудника звонки из очередей, — в истории
        обязано быть видно, кто и когда его снял, даже в массовой правке."""
        self._bulk({"fop2_enabled": False}, ids=(1,))
        _, values, _ = self._batched("INSERT INTO sip_config_history")
        snapshot = json.loads(values[0][2])
        self.assertIs(False, snapshot["fop2_enabled"])
        self.assertTrue(snapshot["bulk"])

    def test_the_upsert_carries_the_flag_column(self):
        """Колонка обязана быть и в списке INSERT, и в DO UPDATE: без второго
        массовая правка пароля возвращала бы FOP2 всем, кому его выключали."""
        self._bulk({"fop2_enabled": False}, ids=(1,))
        sql, values, template = self._batched("INSERT INTO user_sip_settings")
        # Подстрока с соседями, а не одинокий «fop2_enabled»: она заодно ловит
        # порядок колонок в INSERT. Между флагом и updated_by с тех пор въехало
        # автопринятие — если оно пропадёт, ассёрт упадёт вместе с ним.
        self.assertIn("fop2_enabled, auto_answer, auto_answer_delay, "
                      "updated_by, updated_at", sql)
        self.assertIn("fop2_enabled = EXCLUDED.fop2_enabled", sql)
        # Плейсхолдеров ровно столько же, сколько полей в кортеже.
        self.assertEqual(len(values[0]), template.count("%s"))

    def test_the_upsert_carries_the_login_column_too(self):
        """SIP-логин обязан быть и в INSERT, и в DO UPDATE.

        Массовая правка его не меняет, но перезаписывает строку целиком: без
        колонки в INSERT логин ушёл бы в NULL, а без DO UPDATE — потерялся при
        любом апсерте. И то и другое отбирает у оператора Тез регистрацию.
        """
        self._bulk({"fop2_enabled": False}, ids=(1,))
        sql, values, _ = self._batched("INSERT INTO user_sip_settings")
        self.assertIn("sip_login", sql.split("VALUES", 1)[0])
        self.assertIn("sip_login = EXCLUDED.sip_login", sql)

    def test_the_login_of_a_binotel_operator_survives_a_password_cleanup(self):
        """Тот же молчаливый откат, что был у FOP2, но дороже.

        Чистка пароля/домена считает строку пустой и отправляет её в DELETE.
        Если логин Binotel не учитывать, оператор Тез потеряет учётку у
        провайдера — и телефон перестанет регистрироваться вообще.
        """
        rows = [(2, 'Пётр', 'own', 'pbx.old', '', '', '', '6715', '', '', True, 'sip-fixture-912', False, 2)]
        self.db = _StubDb(self.ns, _FakeCursor(_osnova(rows)))
        self.db.normalize_sip_domain = self.ns["normalize_sip_domain"]
        self.db.get_sip_config = _no_common_tier
        self.db.get_sip_operators_by_ids = lambda ids: [{"id": i} for i in ids]
        self.db.find_sip_number_owners = lambda entries, exclude_user_ids=None: {}
        self._bulk({"sip_password": "", "sip_domain": ""}, ids=(2,))
        self.assertIsNone(self._batched("DELETE FROM user_sip_settings"))
        _, values, _ = self._batched("INSERT INTO user_sip_settings")
        self.assertEqual("sip-fixture-912", values[0][3])

    # ── Автопринятие мультивыбором ───────────────────────────────────────────
    # Включают его обычно всей линии сразу, поэтому массовая правка нужна ему не
    # меньше, чем FOP2. Условия зеркальны фопешным: там строку держит снятый
    # флаг, здесь — поднятый, а задержку — отличие от дефолта.

    def _with_auto_answer_on(self, sip_password='', sip_domain='', delay=2):
        """Подменяет выборку на одного Петра с включённым автопринятием."""
        rows = [(2, 'Пётр', sip_password, sip_domain, '', '', '', '1088', '', '',
                 True, '', True, delay)]
        self.db = _StubDb(self.ns, _FakeCursor(_osnova(rows)))
        self.db.normalize_sip_domain = self.ns["normalize_sip_domain"]
        self.db.get_sip_config = _no_common_tier
        self.db.get_sip_operators_by_ids = lambda ids: [{"id": i} for i in ids]
        self.db.find_sip_number_owners = lambda entries, exclude_user_ids=None: {}

    def test_the_auto_answer_is_switched_for_the_whole_selection(self):
        """Флаг уходит всем выбранным, остальные их поля остаются своими."""
        self._bulk({"auto_answer": True})
        _, values, _ = self._batched("INSERT INTO user_sip_settings")
        self.assertEqual({1, 2, 3}, {row[0] for row in values})
        self.assertEqual([True, True, True], [row[8] for row in values])
        by_id = {row[0]: row for row in values}
        self.assertEqual("own", by_id[2][1])

    def test_an_auto_answer_only_change_does_not_recheck_the_numbers(self):
        """Автопринятие номеров не касается — сверять занятость нечего.

        Стоило бы положить ключ в _SIP_OVERRIDE_FIELDS, и невинное включение
        начало бы валиться с «номер уже занят» на давно задвоенной паре.
        """
        self._bulk({"auto_answer": True})
        self.assertEqual([], self.checked)

    def test_a_delay_only_change_does_not_recheck_the_numbers(self):
        """То же и для числа: это не переезд на другую АТС."""
        self._bulk({"auto_answer_delay": "5"})
        self.assertEqual([], self.checked)

    def test_a_delay_from_the_form_arrives_as_a_number_in_bulk_too(self):
        """Модалка присылает строку — в колонку обязано уехать число."""
        self._bulk({"auto_answer_delay": " 5 "}, ids=(1,))
        _, values, _ = self._batched("INSERT INTO user_sip_settings")
        self.assertEqual(5, values[0][9])
        self.assertIsInstance(values[0][9], int)

    def test_an_unchanged_auto_answer_writes_nothing(self):
        """Повторное «выключить» тем, у кого уже стоит своё «выключено», — no-op."""
        self._with_auto_answer_on()
        self.db.cursor._rows = _osnova([(2, 'Пётр', '', '', '', '', '', '1088', '', '',
                                         True, '', False, None)])
        self._bulk({"auto_answer": False}, ids=(2,))
        self.assertIsNone(self._batched("INSERT INTO user_sip_settings"))
        self.assertIsNone(self._batched("DELETE FROM user_sip_settings"))
        self.assertIsNone(self._batched("INSERT INTO sip_config_history"))

    def test_switching_off_someone_who_inherits_is_a_real_change(self):
        """А вот «выключить» наследующему — изменение, и оно обязано записаться.

        До появления яруса отдела «нет строки» и значило «выключено», и такая
        правка была пустышкой. Теперь у отдела может стоять «включено», и личное
        «выключено» — единственный способ человека от него отцепить.
        """
        self._bulk({"auto_answer": False})
        _, values, _ = self._batched("INSERT INTO user_sip_settings")
        self.assertEqual([False, False, False], [v[8] for v in values])

    def test_clearing_overrides_keeps_the_row_of_someone_with_auto_answer(self):
        """Чистка пароля не должна выключать автопринятие тем, кому его включили."""
        self._with_auto_answer_on(sip_password='own', sip_domain='pbx.old')
        self._bulk({"sip_password": "", "sip_domain": ""}, ids=(2,))
        self.assertIsNone(self._batched("DELETE FROM user_sip_settings"))
        _, values, _ = self._batched("INSERT INTO user_sip_settings")
        self.assertIs(True, values[0][8])

    def test_a_personal_delay_survives_a_password_cleanup(self):
        """И настроенные секунды тоже: строку держит отличие от дефолта."""
        self._with_auto_answer_on(sip_password='own', delay=5)
        self._bulk({"sip_password": ""}, ids=(2,))
        self.assertIsNone(self._batched("DELETE FROM user_sip_settings"))
        _, values, _ = self._batched("INSERT INTO user_sip_settings")
        self.assertEqual(5, values[0][9])

    def test_turning_the_auto_answer_back_off_keeps_the_row(self):
        """Личное «выключено» — тоже настройка: строку она держит, как и «включено»."""
        self._with_auto_answer_on()
        self._bulk({"auto_answer": False}, ids=(2,))
        self.assertIsNone(self._batched("DELETE FROM user_sip_settings"))
        _, values, _ = self._batched("INSERT INTO user_sip_settings")
        self.assertIs(False, values[0][8])

    def test_returning_the_auto_answer_to_the_department_releases_the_row(self):
        """«Как у отдела» персональных значений не оставляет — строка уходит."""
        self._with_auto_answer_on()
        self._bulk({"auto_answer": "inherit", "auto_answer_delay": "inherit"}, ids=(2,))
        deletes = [c for c in self.db.cursor.calls if "DELETE FROM user_sip_settings" in c[0]]
        self.assertEqual(1, len(deletes))
        self.assertEqual(([2],), deletes[0][1])

    def test_the_auto_answer_is_written_to_history(self):
        """Кто включил автопринятие — видно и после массовой правки."""
        self._bulk({"auto_answer": True, "auto_answer_delay": "3"}, ids=(1,))
        _, values, _ = self._batched("INSERT INTO sip_config_history")
        snapshot = json.loads(values[0][2])
        self.assertIs(True, snapshot["auto_answer"])
        self.assertEqual(3, snapshot["auto_answer_delay"])
        self.assertTrue(snapshot["bulk"])

    def test_the_upsert_carries_the_auto_answer_columns(self):
        """Обе колонки — и в INSERT, и в DO UPDATE.

        Массовая правка перезаписывает строку целиком: без колонки в INSERT
        задержка уедет в дефолт, а без «= EXCLUDED.» потеряется при любом
        апсерте пароля — то есть автопринятие само собой выключится.
        """
        self._bulk({"auto_answer": True}, ids=(1,))
        sql, values, template = self._batched("INSERT INTO user_sip_settings")
        head = sql.split("VALUES", 1)[0]
        self.assertIn("auto_answer", head)
        self.assertIn("auto_answer_delay", head)
        self.assertIn("auto_answer = EXCLUDED.auto_answer", sql)
        self.assertIn("auto_answer_delay = EXCLUDED.auto_answer_delay", sql)
        # Арность кортежа и шаблона обязаны сходиться: psycopg2 узнал бы об
        # этом только на проде, юнит-тест с фейковым курсором — нет.
        self.assertEqual(len(values[0]), template.count("%s"))

    def test_an_untouched_delay_reaches_the_upsert_from_the_current_state(self):
        """Ключа в payload'е нет — значение обязано доехать из current.

        Тот же урок, что с sip_login: строка перезаписывается целиком, и
        «не меняем» превратилось бы в «сбросить к дефолту».
        """
        self._with_auto_answer_on(sip_password='own', delay=7)
        self._bulk({"sip_domain": "pbx.new"}, ids=(2,))
        _, values, _ = self._batched("INSERT INTO user_sip_settings")
        self.assertIs(True, values[0][8])
        self.assertEqual(7, values[0][9])


class ParseSipFlagTests(unittest.TestCase):
    """Разбор булева поля из payload'а — общий у карточки и массовой правки."""

    def setUp(self):
        self.parse = _database_namespace(set())["parse_sip_flag"]

    def test_absent_value_keeps_the_default(self):
        self.assertIs(True, self.parse(None, True))
        self.assertIs(False, self.parse(None, False))

    def test_bool_passes_through(self):
        self.assertIs(False, self.parse(False))
        self.assertIs(True, self.parse(True))

    def test_form_strings_are_understood(self):
        for value in ('0', 'false', 'FALSE', 'no', 'off', '', '  '):
            self.assertIs(False, self.parse(value), value)
        for value in ('1', 'true', 'on', 'yes'):
            self.assertIs(True, self.parse(value), value)


class ParseSipDelayTests(unittest.TestCase):
    """Разбор задержки автопринятия — число, а не флаг.

    Отдельная функция нужна именно из-за пустоты: parse_sip_flag считает ''
    выключением, а здесь '' — это «поле не заполнили, оставить как было», тогда
    как '0' — осмысленное «отвечать сразу, без окна».
    """

    def setUp(self):
        ns = _database_namespace(set())
        self.parse = ns["parse_sip_delay"]
        self.default = ns["SIP_AUTO_ANSWER_DELAY_DEFAULT"]
        self.maximum = ns["SIP_AUTO_ANSWER_DELAY_MAX"]

    def test_absent_value_keeps_the_default(self):
        self.assertEqual(self.default, self.parse(None))
        self.assertEqual(7, self.parse(None, 7))

    def test_an_empty_field_is_not_zero(self):
        """Пустое поле формы — «не заполнили», а не «отвечать мгновенно»."""
        self.assertEqual(5, self.parse('', 5))
        self.assertEqual(5, self.parse('   ', 5))

    def test_zero_is_a_legal_value(self):
        """Ноль документирован: телефон отвечает сразу, окна нет вовсе."""
        self.assertEqual(0, self.parse('0', 5))
        self.assertEqual(0, self.parse(0, 5))

    def test_a_form_string_becomes_an_int(self):
        """В SMALLINT-колонку и в снимок истории обязано уехать число."""
        value = self.parse(' 5 ')
        self.assertEqual(5, value)
        self.assertIsInstance(value, int)

    def test_the_range_is_clamped_on_both_ends(self):
        self.assertEqual(0, self.parse('-3'))
        self.assertEqual(self.maximum, self.parse('9999'))

    def test_garbage_keeps_the_previous_value(self):
        """Сорванная валидация на фронте — не повод выставить оператору ноль."""
        self.assertEqual(5, self.parse('ерунда', 5))
        self.assertEqual(5, self.parse([], 5))

    def test_a_float_is_truncated(self):
        self.assertEqual(5, self.parse(5.7))

    def test_a_bool_is_not_a_number_of_seconds(self):
        """isinstance(True, int) истинно — без явной проверки true стало бы «1 с»."""
        self.assertEqual(self.default, self.parse(True))
        self.assertEqual(self.default, self.parse(False))


class FindSipNumberOwnersTests(unittest.TestCase):
    """SQL занятости: сравниваем пару «номер + домен».

    Пустой домен больше НЕ значит «общий»: общего яруса нет, и у отдела без
    своих настроек домен просто неизвестен. Такие пары из сравнения выпадают.
    """

    def setUp(self):
        self.ns = _database_namespace({"find_sip_number_owners", "normalize_sip_domain"})
        self.db = _StubDb(self.ns, _FakeCursor([]))
        self.db.normalize_sip_domain = self.ns["normalize_sip_domain"]

    def _call(self, entries, exclude=None):
        self.ns["find_sip_number_owners"](self.db, entries, exclude_user_ids=exclude)
        return self.db.cursor.calls[0]

    def test_nothing_to_check_makes_no_query(self):
        self.assertEqual({}, self.ns["find_sip_number_owners"](self.db, [('', 'x')]))
        self.assertEqual([], self.db.cursor.calls)

    def test_pairs_are_matched_on_number_and_domain(self):
        sql, params = self._call([('1024', 'PBX.Other'), ('2024', '')], exclude=[41])
        self.assertIn("JOIN taken t ON t.num = w.num AND t.dom = w.dom", sql)
        self.assertEqual(['1024', '2024'], params[0])
        self.assertEqual(['pbx.other', ''], params[1])   # регистр снят
        # Между доменами и exclude приехали статусы уволенных: номер ушедшего
        # сотрудника не считается занятым, иначе его не выдать новому.
        self.assertEqual(['fired', 'dismissal'], params[2])
        self.assertEqual(['fired', 'dismissal'], params[3])
        self.assertEqual([41], params[4])

    def test_a_fired_employee_no_longer_holds_a_number(self):
        """Уволенный не должен занимать добавочный.

        В Тез КЦ на ушедших висели 902, 908, 910, 911, 914, 922, 924, 925, 926,
        927, и живому сотруднику нельзя было выдать освободившийся номер: раздел
        уволенных не показывает, а проверка занятости их учитывала — конфликт
        приходил из-за человека, которого в списке нет.
        """
        sql, params = self._call([('924', 'sip52.binotel.com')])
        self.assertEqual(2, sql.count("LOWER(COALESCE(u.status, '')) <> ALL(%s)"))
        self.assertEqual(['fired', 'dismissal'], params[2])

    def test_domain_resolves_personal_then_department(self):
        """Цепочка укоротилась до двух звеньев: персональное → отдела.

        Раньше третьим шёл общий sip_config, и он же закрывал пустоту. Теперь
        общего яруса нет: sip_config в запросе не упоминается вовсе, а отдел
        без настроек честно даёт пустой домен.
        """
        sql, _ = self._call([('1024', '')])
        self.assertNotIn("sip_config", sql)   # sip_department_config — другая таблица
        self.assertIn("LEFT JOIN sip_department_config dc ON dc.department_id = u.department_id", sql)
        self.assertIn(
            "COALESCE( NULLIF(LOWER(TRIM(COALESCE(s.sip_domain, ''))), ''), "
            "NULLIF(LOWER(TRIM(COALESCE(dc.sip_server, ''))), ''), '') AS dom",
            sql,
        )

    def test_a_pair_without_a_domain_never_matches(self):
        """Пустой домен из сравнения выброшен — и это главное следствие правки.

        Без общего яруса у всех ненастроенных отделов домен пустой. Считай
        такую пару настоящей — и «1024@» одного таксопарка столкнётся с «1024@»
        другого: раздел начнёт отказывать в сохранении на ровном месте.
        """
        sql, _ = self._call([('1024', '')])
        self.assertIn("WHERE w.dom <> ''", sql)

    def test_autodial_domain_has_its_own_chain(self):
        """Автодозвон часто на отдельной АТС: свой домен отдела → домен основного."""
        sql, _ = self._call([('3001', '')])
        self.assertIn(
            "COALESCE( NULLIF(LOWER(TRIM(COALESCE(s.autodial_domain, ''))), ''), "
            "NULLIF(LOWER(TRIM(COALESCE(dc.autodial_server, ''))), ''), "
            "NULLIF(LOWER(TRIM(COALESCE(dc.sip_server, ''))), ''), '')",
            sql,
        )

    def test_both_accounts_are_scanned(self):
        sql, _ = self._call([('1024', '')])
        self.assertIn("'main'::text AS kind", sql)
        self.assertIn("'autodial'::text", sql)


class FindSipLoginOwnerTests(unittest.TestCase):
    """SIP-логин Binotel уникален ГЛОБАЛЬНО — в отличие от внутреннего номера.

    Номер живёт в пределах домена: на разных АТС одинаковые номера — норма.
    А логин это учётка на стороне провайдера, домена у неё нет вовсе; двое с
    одним логином отбирают регистрацию друг у друга, и звонки достаются тому,
    кто зарегистрировался последним. Отследить такое по жалобам почти нельзя,
    поэтому проверка обязана стоять на сохранении.
    """

    def setUp(self):
        self.ns = _database_namespace({"find_sip_login_owner"})

    def _call(self, rows, login="sip-fixture-912", exclude=None):
        db = _StubDb(self.ns, _FakeCursor(rows))
        owner = self.ns["find_sip_login_owner"](db, login, exclude_user_ids=exclude)
        return owner, db.cursor.calls

    def test_a_taken_login_names_its_owner(self):
        owner, calls = self._call([(5, "Пётр")], exclude=[41])
        self.assertEqual({"user_id": 5, "name": "Пётр"}, owner)
        sql, params = calls[0]
        # Регистр не спасает: «68M77PNW» — тот же логин у провайдера.
        self.assertIn("LOWER(TRIM(s.sip_login)) = LOWER(%s)", sql)
        # Домена в условии нет намеренно, см. docstring класса.
        self.assertNotIn("sip_domain", sql)
        self.assertEqual(("sip-fixture-912", [41]), params)

    def test_the_operator_himself_is_excluded(self):
        """Иначе сотрудник спотыкался бы о собственный логин.

        Сохранение карточки перепроверяет логин при каждой правке соседних
        полей; без исключения себя оператор с уже занесённым логином не смог бы
        поменять ни employeeID, ни пароль.
        """
        owner, calls = self._call([], exclude=[41])
        self.assertIsNone(owner)
        sql, params = calls[0]
        self.assertIn("u.id <> ALL(%s)", sql)
        self.assertEqual([41], params[1])

    def test_a_free_login_gives_none(self):
        self.assertIsNone(self._call([])[0])

    def test_an_empty_login_makes_no_query(self):
        """Пустое поле — это «логина ещё нет», а не «найди всех с пустым».

        Без этой отсечки первый же сохранённый пустой логин объявил бы себя
        владельцем, и завести логин не смог бы больше никто.
        """
        owner, calls = self._call([(5, "Пётр")], login="   ")
        self.assertIsNone(owner)
        self.assertEqual([], calls)


class DepartmentSipConfigTests(unittest.TestCase):
    """Настройки SIP по отделам: у каждой АТС свой набор номеров и свой провайдер.

    Провайдер — свойство отдела, а не сотрудника: раздел делится на «Таксопарки»
    (asterisk) и «Tez» (binotel), и от этой колонки зависит, какие поля у
    сотрудника вообще имеют смысл.
    """

    def setUp(self):
        self.ns = _database_namespace({
            "get_sip_department_configs", "update_sip_department_config", "_mask_sip_secret",
        })
        self.db = _StubDb(self.ns, _FakeCursor([]))
        self.state = {
            "department_id": 12, "department_name": "СЗоВ", "department_code": "szov",
            "sip_server": "", "base_password": "", "autodial_code": "", "autodial_server": "",
            "autodial_base_password": "",
            # Локальная АТС по умолчанию: Binotel только у Тез КЦ.
            "provider": "asterisk",
            "configured": False, "updated_at": None, "updated_by_name": None,
            "operators_count": 7,
            # Ярус отдела для автопринятия: None = отдел его не задавал. Это НЕ
            # «выключено» — общий автоприём просто не используется.
            "auto_answer": None, "auto_answer_delay": None,
            "binotel_cabinet_url": "",
            "own_auto_answer_count": 0,
            # Автосброс исходящего: None = не задано, действуют 5 гудков.
            "ring_timeout_rings": None,
        }
        self.db.get_sip_department_configs = lambda ids=None: [dict(self.state)]

    def _sql(self):
        return [sql for sql, _ in self.db.cursor.calls]

    def test_listing_marks_departments_without_their_own_settings(self):
        # Колонки: id, имя, код, сервер, база пароля, код автодозвона, его
        # сервер и база, ПРОВАЙДЕР, configured, updated_at, автор, счётчик,
        # автоприём отдела, его задержка, адрес кабинета, сколько человек с
        # личной настройкой, гудки автосброса. provider встал перед configured —
        # все флаги за ним сдвинулись; ярусы автоприёма и автосброса дописаны в хвост.
        db = _StubDb(self.ns, _FakeCursor([
            (12, 'СЗоВ', 'szov', '', '', '', '', '', 'asterisk', False, None, None, 7,
             None, None, '', 0, None, None, None),
            (367, 'Отдел продаж', 'op', 'pbx.sales', 'sales', '*77', 'dialer.sales',
             'Secret{номер}!', 'asterisk', True, None, 'Админ', 3, None, None, '', 0, None, None, None),
            (900, 'Тез КЦ', 'tez', '', '', '', '', '', 'binotel', True, None, 'Админ', 5,
             True, 3, 'https://my.binotel.kz', 2, 0, True, 240),
        ]))
        rows = self.ns["get_sip_department_configs"](db)
        self.assertEqual([False, True, True], [r["configured"] for r in rows])
        # «Офлайн» за простой «Исхода» (17.11.2026) — сырыми: None у не задававших (выключено).
        self.assertEqual([None, None, True], [r["idle_offline_enabled"] for r in rows])
        self.assertEqual([None, None, 240], [r["idle_offline_sec"] for r in rows])
        self.assertEqual([7, 3, 5], [r["operators_count"] for r in rows])
        # Ярус автопринятия доезжает трёхпозиционным: None у тех, кто его не
        # задавал, — схлопывать его с «выключено» нельзя.
        self.assertEqual([None, None, True], [r["auto_answer"] for r in rows])
        self.assertEqual([None, None, 3], [r["auto_answer_delay"] for r in rows])
        self.assertEqual([0, 0, 2], [r["own_auto_answer_count"] for r in rows])
        # Провайдер доезжает до раздела: по нему он и делится на два.
        self.assertEqual(['asterisk', 'asterisk', 'binotel'], [r["provider"] for r in rows])
        sql, params = db.cursor.calls[0]
        self.assertIn("LEFT JOIN sip_department_config c ON c.department_id = d.id", sql)
        self.assertIn("(c.department_id IS NOT NULL) AS configured", sql)
        # Отделы без своей строки — тоже asterisk, а не пустая строка: иначе
        # раздел не смог бы решить, в какую половину их показать.
        self.assertIn("COALESCE(c.provider, 'asterisk') AS provider", sql)
        self.assertEqual(["operator", "trainee"], params[0])   # считаем только тех, у кого телефон

    def test_listing_columns_line_up_with_the_positional_mapper(self):
        """get_sip_department_configs читает строку по индексам r[N] — порядок
        колонок здесь такой же контракт, как у _SIP_OPERATOR_SELECT.

        Фикстуры выше — готовые кортежи, сдвига они не увидят. А колонка,
        вставленная в середину, сдвинула бы всё за ней: карточка отдела
        показала бы задержку автоприёма числом гудков, счётчик людей — адресом
        кабинета и так далее.
        """
        cursor = _RawSqlCursor()
        self.ns["get_sip_department_configs"](_StubDb(self.ns, cursor))
        columns = _select_columns(cursor.raw_sql[0], "FROM departments")
        # Столько колонок, сколько индексов читает маппер: лишняя (или забытая)
        # колонка — это и есть сдвиг.
        self.assertEqual(_max_row_index("get_sip_department_configs", "r") + 1, len(columns))
        # Гудки автосброса (11.10.2026) и «Офлайн» за простой «Исхода» (17.11.2026) дописаны в
        # хвост, а не в середину.
        self.assertEqual(["c.ring_timeout_rings", "c.idle_offline_enabled", "c.idle_offline_sec"],
                         columns[-3:])

    def test_saving_upserts_and_validates_the_autodial_code(self):
        self.ns["update_sip_department_config"](self.db, 12, {"sip_server": "pbx.sales", "autodial_code": "*7 7"}, user_id=5)
        upsert = next(s for s in self._sql() if "INSERT INTO sip_department_config" in s)
        self.assertIn("ON CONFLICT (department_id) DO UPDATE SET", upsert)
        _, params = next((s, p) for s, p in self.db.cursor.calls if "INSERT INTO sip_department_config" in s)
        self.assertEqual("*77", params[3])    # пробел из копипаста вычищен
        with self.assertRaises(ValueError):
            self.ns["update_sip_department_config"](self.db, 12, {"autodial_code": "код"}, user_id=5)

    def test_clearing_every_field_drops_the_row_of_a_local_pbx_department(self):
        """У asterisk-отдела пустая строка ничего не значит — её убираем.

        Раньше это называлось «вернуть общие настройки»; общего яруса больше
        нет, и теперь пустая строка означает ровно «отдел не настроен».
        Хранить её незачем: она же и портила бы счётчик configured.
        """
        self.state.update({"sip_server": "pbx.sales", "configured": True})
        self.ns["update_sip_department_config"](
            self.db, 12,
            {"sip_server": "", "base_password": "", "autodial_code": "", "autodial_server": "",
             "autodial_base_password": ""},
            user_id=5)
        self.assertTrue(any("DELETE FROM sip_department_config" in s for s in self._sql()))

    def test_a_binotel_department_keeps_its_row_even_with_every_field_empty(self):
        """У Binotel полей отдела нет вообще: сервер, логин и пароль персональные.

        Строка такого отдела «пустая» по определению, и если удалять её по
        старому правилу, отдел потеряет сам признак провайдера — Тез молча
        уедет обратно на механику локальной АТС с паролем «база + номер».
        """
        self.state.update({"provider": "binotel", "sip_server": "pbx.old", "configured": True})
        self.ns["update_sip_department_config"](
            self.db, 12,
            {"sip_server": "", "base_password": "", "autodial_code": "", "autodial_server": "",
             "autodial_base_password": ""},
            user_id=5)
        self.assertFalse(any("DELETE FROM sip_department_config" in s for s in self._sql()))
        _, params = next((s, p) for s, p in self.db.cursor.calls
                         if "INSERT INTO sip_department_config" in s)
        self.assertEqual("binotel", params[6])

    def test_switching_a_department_to_binotel_is_stored_and_logged(self):
        """Перевод отдела — событие уровня «у всех поменялась телефония»."""
        self.ns["update_sip_department_config"](self.db, 12, {"provider": "binotel"}, user_id=5)
        _, params = next((s, p) for s, p in self.db.cursor.calls
                         if "INSERT INTO sip_department_config" in s)
        self.assertEqual("binotel", params[6])
        _, hist = next((s, p) for s, p in self.db.cursor.calls
                       if "INSERT INTO sip_config_history" in s)
        self.assertEqual("binotel", json.loads(hist[2])["provider"])

    def test_an_unknown_provider_is_refused_instead_of_silently_defaulting(self):
        """Опечатка в payload'е не должна тихо превращаться в «asterisk».

        Съеденный «binotell» отдал бы тезовцам пароль «база + номер» локальной
        АТС и сломал бы регистрацию всему отделу — молча и с 200 в ответ.
        """
        with self.assertRaises(ValueError):
            self.ns["update_sip_department_config"](self.db, 12, {"provider": "oktell"}, user_id=5)
        self.assertEqual([], self.db.cursor.calls)

    def test_the_provider_survives_an_ordinary_field_edit(self):
        """Правка сервера у binotel-отдела не должна ронять его обратно.

        provider приезжает из payload'а не всегда (форма «Таксопарков» его не
        шлёт вовсе), поэтому «не передали» обязано значить «оставить как есть».
        """
        self.state.update({"provider": "binotel", "configured": True})
        self.ns["update_sip_department_config"](self.db, 12, {"sip_server": "pbx.tez"}, user_id=5)
        _, params = next((s, p) for s, p in self.db.cursor.calls
                         if "INSERT INTO sip_department_config" in s)
        self.assertEqual("binotel", params[6])

    def test_autodial_server_and_base_are_stored_separately(self):
        self.ns["update_sip_department_config"](self.db, 12, {
            "sip_server": "pbx.sales", "autodial_server": "dialer.sales",
            "autodial_base_password": "Secret{номер}!",
        }, user_id=5)
        _, params = next((s, p) for s, p in self.db.cursor.calls if "INSERT INTO sip_department_config" in s)
        self.assertEqual("pbx.sales", params[1])
        self.assertEqual("dialer.sales", params[4])
        self.assertEqual("Secret{номер}!", params[5])

    def test_only_the_autodial_server_is_enough_to_configure_a_department(self):
        self.ns["update_sip_department_config"](self.db, 12, {"autodial_server": "dialer.sales"}, user_id=5)
        self.assertTrue(any("INSERT INTO sip_department_config" in s for s in self._sql()))
        self.assertFalse(any("DELETE FROM sip_department_config" in s for s in self._sql()))

    def test_history_row_is_scoped_to_the_department_and_masks_the_password(self):
        self.ns["update_sip_department_config"](self.db, 12, {"base_password": "supersecret"}, user_id=5)
        sql, params = next((s, p) for s, p in self.db.cursor.calls if "INSERT INTO sip_config_history" in s)
        self.assertIn("department_id", sql)
        self.assertEqual((5, 12), (params[0], params[1]))
        self.assertNotIn("supersecret", params[2])

    def test_unknown_department_is_refused(self):
        self.db.get_sip_department_configs = lambda ids=None: []
        with self.assertRaises(ValueError):
            self.ns["update_sip_department_config"](self.db, 999, {"sip_server": "x"}, user_id=5)


class UserSipAccountTests(unittest.TestCase):
    """Что уезжает в iCORE Phone у локальной АТС: цепочка «персональное → отдела».

    Общего яруса в резолвере больше нет. Он существовал как «настройки для всех
    отделов сразу», и ровно он подставлял отделу без своих настроек чужую АТС —
    сотрудник получал правдоподобные данные регистрации и не регистрировался.
    Теперь источник по умолчанию ровно один: настройки его отдела.
    """

    def setUp(self):
        self.ns = _database_namespace({"get_user_sip_account"})
        self.db = _StubDb(self.ns)
        self.row = dict(OPERATOR_STATE)
        # Отдел на локальной АТС: сервер, база пароля и код автодозвона — его.
        self.row.update({
            "department_sip_server": "sip.local",
            "department_base_password": "pwd",
            "department_autodial_code": "*55",
        })
        # Читать общий ярус резолверу больше нечем — и не нужно.
        self.db.get_sip_config = _no_common_tier
        self.db.get_sip_operator = lambda user_id: dict(self.row)

    def _account(self):
        return self.ns["get_user_sip_account"](self.db, 41)

    def test_defaults_come_from_the_department_settings(self):
        """Персональных полей нет — всё собирается из настроек отдела.

        Рядом с плоскими полями телефон получает явные domain/auth_id/number:
        у локальной АТС логин и есть номер, но один и тот же код телефона
        применяется к обоим провайдерам.
        """
        main = self._account()["main"]
        self.assertEqual({"username": "1024", "password": "pwd1024",
                          "server": "sip.local", "transport": "UDP",
                          "domain": "sip.local", "auth_id": "1024",
                          "number": "1024"}, main)

    def test_personal_password_and_domain_win(self):
        self.row.update({"sip_password": "own", "sip_domain": "pbx.other"})
        main = self._account()["main"]
        self.assertEqual("own", main["password"])
        self.assertEqual("pbx.other", main["server"])

    def test_autodial_is_absent_without_a_number(self):
        account = self._account()
        self.assertIsNone(account["autodial"])
        self.assertEqual("*55", account["autodial_code"])   # код отдела, не общий

    def test_autodial_account_is_built_like_the_main_one(self):
        self.row["autodial_number"] = "2024"
        autodial = self._account()["autodial"]
        self.assertEqual("2024", autodial["username"])
        self.assertEqual("pwd2024", autodial["password"])
        self.assertEqual("sip.local", autodial["server"])

    def test_missing_number_gives_no_account_at_all(self):
        self.row["sip_number"] = ""
        self.assertIsNone(self._account()["main"])

    def test_department_settings_feed_the_whole_account(self):
        """Все четыре значения по умолчанию у отдела свои — и они же итоговые."""
        self.row.update({
            "department_sip_server": "pbx.sales",
            "department_base_password": "sales",
            "department_autodial_code": "*77",
            "autodial_number": "2024",
        })
        account = self._account()
        self.assertEqual("pbx.sales", account["main"]["server"])
        self.assertEqual("sales1024", account["main"]["password"])
        self.assertEqual("pbx.sales", account["autodial"]["server"])
        self.assertEqual("*77", account["autodial_code"])

    def test_autodial_goes_to_its_own_pbx_when_set(self):
        self.row.update({
            "department_sip_server": "pbx.sales",
            "department_autodial_server": "dialer.sales",
            "autodial_number": "3001",
        })
        account = self._account()
        self.assertEqual("pbx.sales", account["main"]["server"])
        self.assertEqual("dialer.sales", account["autodial"]["server"])

    def test_a_department_without_settings_has_nothing_to_register_with(self):
        """Отдел ничего не задал — подставлять больше нечего, и это правильно.

        Раньше пустоту закрывал общий ярус, и телефон уходил регистрироваться
        на чужую АТС: вместо честной ошибки «отдел не настроен» оператор
        получал бесконечный «Регистрация…». Пусть лучше сервер и пароль будут
        пустыми — эндпоинт на них отвечает 409 с внятным текстом.
        """
        self.row.update({
            "department_sip_server": "", "department_base_password": "",
            "department_autodial_server": "", "autodial_number": "3001",
        })
        account = self._account()
        self.assertEqual("", account["main"]["server"])
        self.assertEqual("", account["main"]["password"])
        self.assertEqual("", account["autodial"]["server"])

    def test_autodial_has_its_own_password_base(self):
        """У аккаунта автодозвона свой пароль: «Secret{номер}!»."""
        self.row.update({
            "autodial_number": "3001",
            "department_autodial_base_password": "Secret{номер}!",
        })
        account = self._account()
        self.assertEqual("Secret3001!", account["autodial"]["password"])
        self.assertEqual("pwd1024", account["main"]["password"])   # основной по своей базе

    def test_autodial_password_falls_back_to_the_main_base(self):
        self.row["autodial_number"] = "3001"
        self.assertEqual("pwd3001", self._account()["autodial"]["password"])

    def test_personal_autodial_password_wins_over_the_base(self):
        self.row.update({
            "autodial_number": "3001", "autodial_password": "own",
            "department_autodial_base_password": "Secret{номер}!",
        })
        self.assertEqual("own", self._account()["autodial"]["password"])

    def test_personal_values_win_over_the_department_ones(self):
        self.row.update({
            "department_sip_server": "pbx.sales", "department_base_password": "sales",
            "sip_domain": "pbx.own", "sip_password": "own",
        })
        main = self._account()["main"]
        self.assertEqual("pbx.own", main["server"])
        self.assertEqual("own", main["password"])

    def test_the_auto_answer_travels_to_the_phone(self):
        """Настройку применяет сам телефон — значит она обязана до него доехать.

        У get_user_sip_account два независимых return'а (по провайдеру), и
        забыть поле в одном из них легко: тогда у половины отделов включённый
        в панели флаг просто ничего не делал бы.
        """
        self.row.update({"auto_answer": True, "auto_answer_delay": 3})
        account = self._account()
        self.assertIs(True, account["auto_answer"])
        self.assertEqual(3, account["auto_answer_delay"])

    def test_the_auto_answer_defaults_to_off(self):
        """Строки в user_sip_settings у большинства нет — и это «выключено»."""
        account = self._account()
        self.assertIs(False, account["auto_answer"])
        self.assertEqual(2, account["auto_answer_delay"])

    def test_the_answer_carries_no_common_config_block(self):
        """Ключ «config» убран из ответа вместе с общим ярусом.

        Телефон брал из него сервер, когда у отдела ничего не задано. Пока ключ
        существует, та ветка в телефоне может ожить — и снова увести отдел без
        настроек на чужую АТС.
        """
        account = self._account()
        self.assertNotIn("config", account)
        self.assertEqual("asterisk", account["provider"])
        self.assertIsNone(account["binotel"])


class UserSipAccountBinotelTests(unittest.TestCase):
    """Тез КЦ на Binotel: наследовать нечего, всё выдано провайдером персонально.

    Проверено живьём: регистрация идёт по чистому UDP/5060 с realm «Binotel»,
    логин («extHash») с внутренним номером не совпадает, а SIP-пароля в API
    кабинета нет вовсе — его вводят руками.
    """

    def setUp(self):
        self.ns = _database_namespace({"get_user_sip_account"})
        self.db = _StubDb(self.ns)
        self.row = dict(OPERATOR_STATE)
        self.row.update({
            "department_provider": "binotel",
            "department_name": "Тез КЦ",
            "sip_login": "sip-fixture-912",
            "sip_password": "V3ryS3cret",
            "sip_domain": "sip52.binotel.com",
            "sip_number": "6715",
        })
        self.cabinet = {
            "cabinet_url": "https://my.binotel.kz",
            "cabinet_login": "op@tez.kz", "cabinet_password": "cab",
            "employee_id": "480431",
            "status_url": "https://my.binotel.kz/f/pbx/#/settings/users/manage-users/480431",
        }
        self.db.get_sip_config = _no_common_tier
        self.db.get_sip_operator = lambda user_id: dict(self.row)
        self.db.get_binotel_account = lambda user_id: dict(self.cabinet)

    def _account(self):
        return self.ns["get_user_sip_account"](self.db, 41)

    def test_registration_goes_by_the_provider_login_not_the_number(self):
        """Логин Binotel («sip-fixture-912») с внутренним номером не совпадает.

        Подставь телефон в username номер — и регистрации не будет вовсе:
        такой учётки у провайдера просто нет.
        """
        main = self._account()["main"]
        self.assertEqual("sip-fixture-912", main["username"])
        self.assertEqual("sip-fixture-912", main["auth_id"])
        self.assertEqual("sip52.binotel.com", main["server"])
        self.assertEqual("sip52.binotel.com", main["domain"])
        # Пароль только персональный: «база + номер» здесь смысла не имеет.
        self.assertEqual("V3ryS3cret", main["password"])
        self.assertEqual("UDP", main["transport"])   # чистый UDP/5060, TLS не нужен

    def test_the_internal_number_is_kept_for_display_and_call_matching(self):
        """Номер из users остаётся в ответе, хоть в регистрации и не участвует:
        по нему телефон показывает «кто я» и матчит входящие звонки."""
        self.assertEqual("6715", self._account()["main"]["number"])

    def test_there_is_no_autodial_and_no_fop2_at_all(self):
        """Автодозвон и FOP2 — механика локальной АТС, в Binotel их нет.

        Оставь их включёнными — и телефон поднимет второй аккаунт в никуда, а
        потом уйдёт вечно крутить спиннер входа в FOP2, которого не существует.
        """
        account = self._account()
        self.assertIsNone(account["autodial"])
        self.assertEqual("", account["autodial_code"])
        self.assertIs(False, account["fop2_enabled"])

    def test_the_auto_answer_survives_where_autodial_and_fop2_do_not(self):
        """Автопринятие — единственное из трёх, что у Binotel остаётся.

        Оно ничего не спрашивает у АТС: окно входящего и таймер ответа целиком
        в телефоне. Продуктовое решение — Тезу настройка нужна так же, как
        таксопаркам, поэтому гасить её вместе с соседями нельзя.
        """
        self.row.update({"auto_answer": True, "auto_answer_delay": 3})
        account = self._account()
        self.assertIs(True, account["auto_answer"])
        self.assertEqual(3, account["auto_answer_delay"])

    def test_the_cabinet_block_travels_with_the_account(self):
        """Статус в Binotel телефон меняет через веб-кабинет, а не через SIP,
        поэтому учётку кабинета он получает вместе с данными регистрации."""
        account = self._account()
        self.assertEqual("binotel", account["provider"])
        self.assertEqual(self.cabinet, account["binotel"])

    def test_incomplete_credentials_give_no_account(self):
        """Пока не заполнены все три поля, «аккаунт» собирать нечего.

        SIP-пароля в API кабинета нет — его вводит руками глава отдела, и до
        этого момента честнее отдать None, чем полуготовую регистрацию.
        """
        for field in ("sip_password", "sip_login", "sip_domain"):
            row = dict(self.row)
            row[field] = ""
            self.db.get_sip_operator = lambda user_id, r=row: dict(r)
            self.assertIsNone(self._account()["main"], field)

    def test_the_answer_carries_no_common_config_block(self):
        self.assertNotIn("config", self._account())


class UserSipAccountOnAnotherDepartmentLineTests(unittest.TestCase):
    """Сотрудник другого отдела на линии удалённого КЦ (запрос владельца 07.10.2026).

    Раздел «Удаленный КЦ» сажает на линию Binotel сотрудника любого отдела. Его
    собственные SIP-настройки при этом не меняются — привязка приходит отдельно
    (line_member), и резолвер собирает регистрацию ПО НЕЙ: телефон работает на
    линии, а не на телефонии его отдела. Снимут с линии — привязки нет, и ответ
    снова собирается из его же настроек.
    """

    MEMBER = {
        "user_id": 41, "department_id": 1954, "internal_number": "905",
        "sip_login": "sip-fixture-905", "sip_password": "L1nePassw0rd",
        "provider": "binotel", "sip_server": "sip53.binotel.com",
        "auto_answer": None, "auto_answer_delay": None,
    }

    def setUp(self):
        self.ns = _database_namespace({"get_user_sip_account"})
        self.db = _StubDb(self.ns)
        self.row = dict(OPERATOR_STATE)
        # Отдел продаж: своя локальная АТС, номер 1024, автодозвон и FOP2.
        self.row.update({
            "department_sip_server": "192.168.88.251",
            "department_base_password": "Secret",
            "department_autodial_code": "*55",
            "autodial_number": "2024",
            "sip_domain": "pbx.personal",
        })
        self.db.get_sip_config = _no_common_tier
        self.db.get_sip_operator = lambda user_id: dict(self.row)
        self.cabinet_reads = []
        self.db.get_binotel_account = lambda user_id: self.cabinet_reads.append(user_id) or {
            "cabinet_login": "op@tez.kz"}

    def _account(self, member="default"):
        member = dict(self.MEMBER) if member == "default" else member
        return self.ns["get_user_sip_account"](self.db, 41, line_member=member)

    def test_the_phone_registers_on_the_line_not_on_the_own_department_pbx(self):
        account = self._account()
        self.assertEqual("binotel", account["provider"])
        self.assertEqual({
            "username": "sip-fixture-905", "password": "L1nePassw0rd",
            "server": "sip53.binotel.com", "transport": "UDP",
            "domain": "sip53.binotel.com", "auth_id": "sip-fixture-905",
            "number": "905",
        }, account["main"])

    def test_own_department_telephony_is_not_applied_while_on_the_line(self):
        """Ни номера 1024, ни персонального домена, ни автодозвона, ни FOP2 его отдела."""
        account = self._account()
        self.assertNotIn("1024", str(account))
        self.assertNotIn("pbx.personal", str(account))
        self.assertNotIn("192.168.88.251", str(account))
        self.assertIsNone(account["autodial"])
        self.assertEqual("", account["autodial_code"])
        self.assertIs(False, account["fop2_enabled"])

    def test_the_cabinet_of_the_own_department_does_not_travel(self):
        """Учётка кабинета Binotel у человека — от кабинета ЕГО отдела (Тез КЦ):
        телефон менял бы по ней статус не в той компании. И читать её незачем."""
        self.assertIsNone(self._account()["binotel"])
        self.assertEqual([], self.cabinet_reads)

    def test_auto_answer_is_personal_then_the_line_department_tier(self):
        """Личная настройка — это поведение телефона человека, она сильнее; ярус же
        берётся у отдела ЛИНИИ, а не у его собственного отдела."""
        self.row.update({"department_auto_answer": True, "department_auto_answer_delay": 9})
        account = self._account()      # у отдела линии яруса нет, у своего отдела — есть
        self.assertIs(False, account["auto_answer"])
        self.assertEqual(self.ns["SIP_AUTO_ANSWER_DELAY_DEFAULT"], account["auto_answer_delay"])
        account = self._account(dict(self.MEMBER, auto_answer=True, auto_answer_delay=4))
        self.assertIs(True, account["auto_answer"])
        self.assertEqual(4, account["auto_answer_delay"])
        self.row.update({"auto_answer": False, "auto_answer_delay": 1})
        account = self._account(dict(self.MEMBER, auto_answer=True, auto_answer_delay=4))
        self.assertIs(False, account["auto_answer"])
        self.assertEqual(1, account["auto_answer_delay"])

    def test_without_the_binding_the_answer_is_built_from_own_settings(self):
        """Привязки нет (не сидит или сняли) — всё как у любого сотрудника его отдела."""
        for member in (None, {}):
            account = self._account(member)
            self.assertEqual("asterisk", account["provider"], member)
            self.assertEqual("1024", account["main"]["number"])
            self.assertEqual("pbx.personal", account["main"]["server"])
            self.assertEqual("2024", account["autodial"]["number"])
        self.assertEqual(self.ns["get_user_sip_account"](self.db, 41), self._account(None))

    def test_a_line_of_a_department_that_left_binotel_is_ignored(self):
        """Отдел линии увели с Binotel — линии как учётки больше нет: человек остаётся
        на своей телефонии, а не получает регистрацию «в никуда»."""
        account = self._account(dict(self.MEMBER, provider="asterisk"))
        self.assertEqual("asterisk", account["provider"])
        self.assertEqual("1024", account["main"]["number"])

    def test_incomplete_line_credentials_give_no_account(self):
        for field in ("sip_login", "sip_password", "sip_server"):
            account = self._account(dict(self.MEMBER, **{field: ""}))
            self.assertEqual("binotel", account["provider"], field)
            self.assertIsNone(account["main"], field)


class SaveUserSipSettingsSeatedLineTests(unittest.TestCase):
    """«Настройки SIP» не отдают линию, на которой сидит сотрудник другого отдела.

    Его привязка к линии лежит в dial_list_line_members, а не в SIP-настройках, и
    прежние проверки (номер в пределах домена, глобальный SIP-логин) такой занятости
    не видят. Без этой проверки своему сотруднику отдела записывалась учётка занятой
    линии — два телефона на одной учётке Binotel перебивали регистрацию друг другу
    (находка разбора 07.10.2026).
    """

    def setUp(self):
        self.ns = _database_namespace({
            "save_user_sip_settings", "_mask_sip_secret", "_sip_operator_row",
            "normalize_sip_domain", "find_dial_list_line_holder",
        })
        import logging
        self.ns["logging"] = logging
        self.db = _StubDb(self.ns)
        self.db.normalize_sip_domain = self.ns["normalize_sip_domain"]
        self.current = dict(OPERATOR_STATE)
        self.current.update({
            "department_id": 1954, "department_name": "Удаленный КЦ",
            "department_provider": "binotel", "department_sip_server": "SIP53.binotel.com",
            "sip_number": "", "sip_login": "", "fop2_enabled": False,
        })
        self.db.get_sip_operator = lambda user_id: dict(self.current)
        self.db.get_sip_config = _no_common_tier
        self.db.find_sip_number_owners = lambda entries, exclude_user_ids=None: {}
        self.db.find_sip_login_owner = lambda sip_login, exclude_user_ids=None: None
        self.holder = None
        self.asked = []

        def _holder(**kwargs):
            self.asked.append(kwargs)
            return self.holder
        self.db.find_dial_list_line_holder = _holder

    def _save(self, payload):
        return self.ns["save_user_sip_settings"](self.db, 41, payload, changed_by=7)

    def _written(self):
        return [sql for sql, _ in self.db.cursor.calls if sql.startswith(("UPDATE", "INSERT", "DELETE"))]

    def test_a_line_held_by_a_seated_employee_is_refused(self):
        self.holder = {"user_id": 77, "name": "Гостев Глеб", "internal_number": "903"}
        with self.assertRaises(ValueError) as raised:
            self._save({"sip_number": "903", "sip_login": "lg903", "sip_password": "pw903"})
        self.assertEqual("Линия 903 занята: на ней сидит Гостев Глеб", str(raised.exception))
        self.assertEqual([], self._written(), "занятая линия записана сотруднику")

    def test_the_check_gets_the_new_login_and_the_new_number_on_the_department_server(self):
        self._save({"sip_number": "903", "sip_login": "lg903", "sip_password": "pw903"})
        self.assertEqual([{"sip_login": "lg903", "number": "903", "domain": "sip53.binotel.com",
                           "exclude_user_ids": [41]}], self.asked)
        self.assertTrue(self._written())

    def test_only_what_changed_is_checked(self):
        """Сохранение карточки ради другого поля не должно спотыкаться о линию человека."""
        self.current.update({"sip_number": "903", "sip_login": "lg903", "sip_password": "pw903"})
        self._save({"auto_answer": True})
        self.assertEqual([], self.asked)
        # Сменился только логин — номер в проверку не идёт, и наоборот.
        self._save({"sip_login": "lg904"})
        self.assertEqual({"sip_login": "lg904", "number": "", "domain": "", "exclude_user_ids": [41]},
                         self.asked[-1])
        self._save({"sip_number": "904"})
        self.assertEqual({"sip_login": "", "number": "904", "domain": "sip53.binotel.com",
                          "exclude_user_ids": [41]}, self.asked[-1])

    def test_releasing_the_line_asks_nothing(self):
        self.current.update({"sip_number": "903", "sip_login": "lg903", "sip_password": "pw903"})
        self._save({"sip_number": "", "sip_login": "", "sip_password": ""})
        self.assertEqual([], self.asked)

    def test_the_local_pbx_department_is_not_concerned(self):
        """Привязки бывают только к линиям Binotel: у локальной АТС проверять нечего."""
        self.current.update({"department_provider": "asterisk", "department_sip_server": "sip.local"})
        self._save({"sip_number": "1024"})
        self.assertEqual([], self.asked)

    def _find(self, cursor, **kwargs):
        db = _StubDb(self.ns, cursor=cursor)
        return self.ns["find_dial_list_line_holder"](db, **kwargs)

    def test_the_holder_is_found_by_login_or_by_number_on_the_line_server(self):
        cursor = _FakeCursor(rows=[(77, "Гостев Глеб", " 903 ")])
        holder = self._find(cursor, sip_login=" LG903 ", number="903", domain=" SIP53.binotel.com ",
                            exclude_user_ids=[41, None])
        self.assertEqual({"user_id": 77, "name": "Гостев Глеб", "internal_number": "903"}, holder)
        sql, params = cursor.calls[0]
        self.assertIn("FROM dial_list_line_members m JOIN users u ON u.id = m.user_id "
                      "LEFT JOIN sip_department_config dc ON dc.department_id = m.department_id "
                      "WHERE m.released_at IS NULL "
                      "AND LOWER(COALESCE(u.status, '')) <> ALL(%s) "
                      "AND u.id <> ALL(%s) "
                      "AND ((%s <> '' AND LOWER(TRIM(m.sip_login)) = LOWER(%s)) "
                      "OR (%s <> '' AND TRIM(m.internal_number) = %s "
                      "AND LOWER(TRIM(COALESCE(dc.sip_server, ''))) = %s)) LIMIT 1", sql)
        self.assertEqual((["fired", "dismissal"], [41], "LG903", "LG903", "903", "903", "sip53.binotel.com"),
                         params)

    def test_a_number_without_a_server_is_not_a_line(self):
        """Один номер без сервера ни о чём не говорит: 903 есть и у другой компании Binotel."""
        cursor = _FakeCursor()
        self.assertIsNone(self._find(cursor, number="903"))
        self.assertIsNone(self._find(cursor))
        self.assertEqual([], cursor.calls, "в базу ходить незачем")
        self._find(cursor, sip_login="lg903", number="903")
        self.assertEqual("", cursor.calls[0][1][4], "номер без сервера в запрос ушёл как условие")

    def test_a_failure_of_the_neighbour_section_does_not_stop_the_save(self):
        """Таблицы раздела может не быть (схема не применилась): SIP-настройки от этого
        сохраняться не перестают."""
        class _Broken(_FakeCursor):
            def execute(self, sql, params=None):
                raise RuntimeError('relation "dial_list_line_members" does not exist')

        with self.assertLogs(level="ERROR"):
            self.assertIsNone(self._find(_Broken(), sip_login="lg903"))


class BinotelAccountTests(unittest.TestCase):
    """Учётка веб-кабинета: пароль отдаётся только самому оператору.

    Панель руководителя видит лишь признак «задан» (см. _SIP_OPERATOR_SELECT),
    а телефон получает пароль целиком — он сам поднимает сессию кабинета и
    переключает presenceState.
    """

    def setUp(self):
        self.ns = _database_namespace({"get_binotel_account"})

    def _call(self, rows):
        db = _StubDb(self.ns, _FakeCursor(rows))
        return self.ns["get_binotel_account"](db, 41), db.cursor.calls

    def test_password_and_status_link_are_built_for_the_phone(self):
        account, calls = self._call([("op@tez.kz", "cab", "480431", "", "")])
        self.assertEqual("cab", account["cabinet_password"])
        self.assertEqual("https://my.binotel.kz", account["cabinet_url"])   # дефолт кабинета
        self.assertTrue(account["status_url"].endswith("/manage-users/480431"),
                        account["status_url"])
        self.assertEqual((41,), calls[0][1])

    def test_an_explicit_cabinet_url_wins_over_the_default(self):
        account, _ = self._call([("op@tez.kz", "cab", "480431", "https://my.binotel.ua/", "")])
        self.assertEqual("https://my.binotel.ua/", account["cabinet_url"])
        # Хвост «/» из формы не должен превращаться в «//f/pbx».
        self.assertIn("https://my.binotel.ua/f/pbx", account["status_url"])

    def test_the_link_works_before_the_employee_id_is_known(self):
        """employeeID узнаётся только из самого кабинета, а ссылка нужна раньше:
        «me» кабинет разбирает сам, поэтому руководитель не заперт."""
        account, _ = self._call([("op@tez.kz", "cab", "", "", "")])
        self.assertTrue(account["status_url"].endswith("/manage-users/me"),
                        account["status_url"])

    def test_no_login_means_no_account(self):
        """Строка-заготовка (её мог создать сам апсерт) — это ещё не учётка."""
        self.assertIsNone(self._call([("", "", "", "")])[0])
        self.assertIsNone(self._call([])[0])


class SipOperatorsScopeTests(unittest.TestCase):
    def setUp(self):
        self.ns = _database_namespace({"get_sip_operators", "_sip_operator_row"})
        self.db = _StubDb(self.ns)

    def _query(self, **kwargs):
        self.ns["get_sip_operators"](self.db, **kwargs)
        return self.db.cursor.calls[0]

    def test_only_operators_and_active_by_default(self):
        sql, params = self._query()
        self.assertIn("u.role = ANY(%s)", sql)
        self.assertEqual(["operator", "trainee"], params[0])
        self.assertIn("LOWER(COALESCE(u.status, '')) <> ALL(%s)", sql)
        self.assertEqual(["fired", "dismissal"], params[1])

    def test_admin_scope_has_no_department_filter(self):
        sql, params = self._query(department_ids=None)
        self.assertNotIn("u.department_id = ANY(%s)", sql)
        self.assertEqual(2, len(params))

    def test_supervisor_also_sees_own_operators_outside_the_department(self):
        sql, params = self._query(department_ids=[367], supervisor_id=9)
        self.assertIn("(u.department_id = ANY(%s) OR u.supervisor_id = %s)", sql)
        self.assertEqual([367], params[2])
        self.assertEqual(9, params[3])

    def test_include_inactive_drops_the_status_filter(self):
        sql, params = self._query(include_inactive=True)
        self.assertNotIn("<> ALL(%s)", sql)
        self.assertEqual(1, len(params))

    def test_list_is_sorted_by_name(self):
        sql, _ = self._query()
        self.assertTrue(sql.rstrip().endswith("ORDER BY u.name"))


class SipEndpointTests(unittest.TestCase):
    """Гейт доступа и скоуп новых эндпоинтов раздела."""

    def setUp(self):
        self.source = _read(BOT_PATH)
        self.module = source_cache.parse(self.source)
        # Ручки раздела — в sip_config/routes.py (02.11.2026), вложены в строитель;
        # телефон iCORE и общие гейты — по-прежнему в монолите.
        self.routes_source = _read(SIP_ROUTES_PATH)
        self.routes_module = source_cache.parse(self.routes_source)

    def _function(self, name):
        for source, module in ((self.source, self.module), (self.routes_source, self.routes_module)):
            node = next(
                (n for n in ast.walk(module) if isinstance(n, ast.FunctionDef) and n.name == name),
                None,
            )
            if node is not None:
                # Вложенные в строитель функции выравниваем как верхнеуровневые.
                return textwrap.dedent("\n".join(source.splitlines()[node.lineno - 1:node.end_lineno]))
        raise LookupError(name)

    def test_routes_exist(self):
        self.assertIn("@bp.route('/sip_config/operators', methods=['GET', 'OPTIONS'])", self.routes_source)
        self.assertIn(
            "@bp.route('/sip_config/operators/<int:target_user_id>', methods=['PUT', 'OPTIONS'])",
            self.routes_source,
        )

    def test_phone_download_is_limited_to_sales_tez_and_admins(self):
        """Ограничение обязано жить на сервере, а не только в спрятанной кнопке.

        За подписанной ссылкой приходят и кнопка в iCORE, и автообновление самого
        телефона, поэтому проверка стоит именно здесь.
        """
        body = self._function('icore_phone_download_endpoint')
        self.assertIn('_can_download_icore_phone', body)
        self.assertIn('403', body)

        gate = self._function('_can_download_icore_phone')
        self.assertIn('_is_admin_role', gate)
        self.assertIn('ICORE_PHONE_DEPARTMENT_IDS', gate)
        # СЗоВ (1), отдел продаж (367) и Тез КЦ (560); расширяется добавлением id, а не
        # правкой условий — потому список и сверяется здесь литералом.
        self.assertIn('ICORE_PHONE_DEPARTMENT_IDS = (1, 367, 560)', self.source)

    def test_phone_department_ids_are_the_same_on_both_sides(self):
        """Список отделов продублирован на фронте, и разъехаться он не имеет права.

        Половинчатая правка даёт ровно два исхода: кнопки нет, хотя доступ есть,
        либо кнопка есть, а ручка отвечает 403 — и второй случай на проде даже
        не всплывает тостом. В поддержку оба приходят одинаково: «скачайте
        телефон — не скачивается».
        """
        back = re.search(r'ICORE_PHONE_DEPARTMENT_IDS = \(([^)]*)\)', self.source)
        front = re.search(
            r'ICORE_PHONE_DEPARTMENT_IDS = new Set\(\[([^\]]*)\]\)', _read(APP_PATH)
        )
        self.assertIsNotNone(back, 'константа отделов пропала из bot_schedule2.py')
        self.assertIsNotNone(front, 'константа отделов пропала из src/App.jsx')
        self.assertEqual(
            {int(x) for x in re.findall(r'\d+', back.group(1))},
            {int(x) for x in re.findall(r'\d+', front.group(1))},
        )

    def test_phone_version_manifest_stays_public(self):
        """Манифест версии закрывать нельзя: истёкшая сессия иначе запирает парк
        машин на старой версии — узнать о новой они не смогут."""
        idx = self.source.index("@app.route('/api/phone/version'")
        head = self.source[idx:self.source.index('def icore_phone_version_endpoint')]
        self.assertNotIn('@require_api_key', head)
        body = self._function('icore_phone_version_endpoint')
        self.assertIn("'no-store'", body)

    def test_both_endpoints_reuse_the_panel_gate(self):
        for name in ("sip_config_operators_endpoint", "sip_config_operator_update_endpoint"):
            body = self._function(name)
            self.assertIn("_can_manage_sip_config(requester_id, role)", body)
            self.assertIn("@require_api_key", self.routes_source.split(f"def {name}")[0].rsplit("@bp.route", 1)[1])

    def test_department_settings_route_is_scoped_to_own_departments(self):
        self.assertIn(
            "@bp.route('/sip_config/departments/<int:department_id>', methods=['PUT', 'OPTIONS'])",
            self.routes_source,
        )
        body = self._function("sip_config_department_endpoint")
        self.assertIn("_can_manage_sip_config(requester_id, role)", body)
        self.assertIn("_sip_department_scope(requester_id, role)", body)
        self.assertIn("Это не ваш отдел", body)

    def test_operators_payload_carries_department_settings(self):
        body = self._function("sip_config_operators_endpoint")
        self.assertIn("db.get_sip_department_configs(department_ids=department_ids)", body)

    def test_bulk_route_does_not_collide_with_the_single_one(self):
        self.assertIn("@bp.route('/sip_config/operators/bulk', methods=['PUT', 'OPTIONS'])", self.routes_source)
        # int-конвертер не матчит "bulk", поэтому маршруты не конфликтуют.
        self.assertIn("<int:target_user_id>", self.routes_source)

    def test_bulk_endpoint_checks_gate_scope_role_and_existence(self):
        body = self._function("sip_config_operators_bulk_endpoint")
        self.assertIn("_can_manage_sip_config(requester_id, role)", body)
        self.assertIn("_sip_department_scope(requester_id, role)", body)
        self.assertIn("_sip_target_in_scope(t, department_ids, supervisor_id)", body)
        self.assertIn("Часть сотрудников не найдена", body)
        self.assertIn("В выборке есть сотрудники не из вашего отдела", body)
        self.assertIn("операторам и стажёрам", body)

    def test_scope_check_helper_covers_department_and_own_operators(self):
        ns = {}
        exec(self._function("_sip_target_in_scope"), ns)
        check = ns["_sip_target_in_scope"]
        target = {"department_id": 12, "supervisor_id": 9}
        self.assertTrue(check(target, None, None))                    # админ — все
        self.assertTrue(check(target, [12], None))                    # свой отдел
        self.assertFalse(check(target, [367], None))                  # чужой отдел
        self.assertTrue(check(target, [367], 9))                      # свой оператор у СВ
        self.assertFalse(check(target, [367], 5))

    def test_update_endpoint_enforces_department_boundary(self):
        body = self._function("sip_config_operator_update_endpoint")
        self.assertIn("_sip_department_scope(requester_id, role)", body)
        self.assertIn("_sip_target_in_scope(target, department_ids, supervisor_id)", body)
        self.assertIn("Сотрудник не из вашего отдела", body)
        self.assertIn("403", body)

    def test_scope_helper_keeps_head_inside_the_department(self):
        ns = {}
        helper = self._function("_sip_department_scope")
        exec(helper, ns)
        ns["_is_admin_role"] = lambda role: role == "admin"
        ns["_headed_department_ids"] = lambda uid: frozenset({12}) if uid == 2 else frozenset()
        ns["_department_scope_id_for_requester"] = lambda uid: 367

        self.assertEqual((None, None), ns["_sip_department_scope"](1, "admin"))
        self.assertEqual(([12], None), ns["_sip_department_scope"](2, "admin"))
        self.assertEqual(([367], 3), ns["_sip_department_scope"](3, "sv"))

    def test_operator_endpoint_serves_autodial_and_the_shared_code(self):
        body = self._function("operator_sip_settings_endpoint")
        self.assertIn("db.get_user_sip_account(requester_id)", body)
        self.assertIn('"autodial": autodial', body)
        self.assertIn('"autodial_code"', body)
        # Плоские поля основного аккаунта остаются на месте — старый телефон не ломаем.
        self.assertIn("**main", body)

    def test_operator_endpoint_tells_the_phone_which_provider_it_is(self):
        """Провайдер решает всю механику телефона, поэтому едет в том же ответе.

        Без него телефон не знает, что у Binotel нет ни автодозвона, ни FOP2,
        а статус переключается запросом в веб-кабинет, а не по SIP.
        """
        body = self._function("operator_sip_settings_endpoint")
        self.assertIn('"provider": provider', body)
        # Учётка кабинета — только самому оператору: он сам поднимает сессию.
        self.assertIn('"binotel": account.get("binotel")', body)

    def test_operator_endpoint_carries_the_auto_answer_to_the_phone(self):
        """Ответ телефону собирается отдельным dict-литералом.

        get_user_sip_account уже отдаёт оба поля, но здесь они не «просочатся»
        сами: ручка перечисляет ключи руками, и незаписанное поле телефон
        просто не увидит — включённый в панели флаг ничего не сделает.
        """
        body = self._function("operator_sip_settings_endpoint")
        self.assertIn('"auto_answer": bool(account.get("auto_answer", False))', body)
        self.assertIn('"auto_answer_delay"', body)
        # Дефолт обязан быть выключенным: телефон применяет настройку сам, и
        # «включено по умолчанию» означало бы окно без «Отклонить» у всех.
        self.assertIn('account.get("auto_answer", False)', body)

    def test_the_409_names_the_field_the_operator_actually_has(self):
        """Текст «проверьте SIP-номер» тезовца отправляет чинить не то поле.

        У Binotel номер в регистрации не участвует вовсе — там пустыми бывают
        логин, пароль или сервер, и руководителю надо назвать именно их.
        """
        body = self._function("operator_sip_settings_endpoint")
        self.assertIn("SIP-логин, пароль или сервер Binotel", body)
        self.assertIn("SIP-номер не назначен", body)
        self.assertIn("provider == 'binotel'", body)


class SipSectionFrontendTests(unittest.TestCase):
    def setUp(self):
        self.app = _read(APP_PATH)

    def test_modal_is_replaced_by_a_real_section(self):
        self.assertFalse((ROOT / "src" / "components" / "modals" / "SipSettingsModal.jsx").exists())
        self.assertNotIn("SipSettingsModal", self.app)
        self.assertIn(
            "const SipSettingsView = lazyWithRetry(() => import('./components/sip/SipSettingsView'));",
            self.app,
        )

    def test_sidebar_navigates_to_the_view_in_both_branches(self):
        """Пункт меню продублирован в свёрнутом и развёрнутом сайдбаре.

        Считаем «не меньше двух», а не «ровно два»: App.jsx правят постоянно, и
        точное число ловило бы не пропажу ветки, а любую соседнюю правку.
        """
        self.assertGreaterEqual(
            self.app.count("handleSidebarViewNavigation(e, 'sip_settings')"), 2)
        self.assertGreaterEqual(
            self.app.count("view === 'sip_settings' ? 'bg-blue-700' : ''"), 2)

    def test_section_renders_behind_the_access_flag(self):
        """Раздел один, и открыт он тому, кому доступен хотя бы один провайдер."""
        self.assertIn(
            'view === "sip_settings" && (canAccessSipSettingsFleet || canAccessSipSettingsTez)',
            self.app)
        # Отдельного вида под Tez больше нет: провайдер выбирается внутри раздела,
        # иначе админу пришлось бы прыгать по сайдбару, чтобы сравнить отделы.
        self.assertNotIn('sip_settings_tez', self.app)

    def test_department_allowlist_guard_lets_the_section_through(self):
        self.assertIn(
            "if (view === 'sip_settings'\n"
            "                    && (canAccessSipSettingsFleet || canAccessSipSettingsTez)) return;",
            self.app)

    def test_the_section_gets_only_the_providers_the_person_may_open(self):
        """Переключатель показывает не все разделы, а только доступные человеку.

        Список собирается в App.jsx и уходит пропом: глава отдела не должен даже
        видеть чужой раздел, а не только получать отказ при попытке открыть.
        """
        self.assertIn('const sipSettingsProviders = [', self.app)
        self.assertIn("...(canAccessSipSettingsFleet ? ['asterisk'] : []),", self.app)
        self.assertIn("...(canAccessSipSettingsTez ? ['binotel'] : []),", self.app)
        self.assertIn('allowedProviders={sipSettingsProviders}', self.app)

    def test_the_switch_is_rendered_only_when_there_is_a_choice(self):
        """Главе отдела переключать нечего — сегмент ему не показываем."""
        view = _read(VIEW_PATH)
        self.assertIn('const PROVIDER_SECTIONS = [', view)
        self.assertIn('allowedProviders.length > 1 && (', view)
        self.assertIn('switchProvider(s.id)', view)

    def test_switching_the_provider_drops_filters_and_selection(self):
        """Списки, фильтры и выделение относятся к покинутому разделу.

        Без сброса выделение из «Таксопарков» уехало бы в массовую правку по
        сотрудникам Тез, которых пользователь даже не видел.
        """
        view = _read(VIEW_PATH)
        switch = view.split('const switchProvider = (next) => {', 1)[1].split('};', 1)[0]
        for reset in ("setTab('operators')", "setSearch('')", "setDepartmentFilter('')",
                      "setDomainFilter('')", 'setSelected(new Set())', 'setEditing(null)'):
            self.assertIn(reset, switch)

    def test_view_is_built_from_shared_ios_primitives(self):
        view = _read(VIEW_PATH)
        self.assertIn("from '../ui/ios'", view)
        for token in ("iosCard", "iosInput", "IosModal", "APPLE_FONT"):
            self.assertIn(token, view)

    def test_view_loads_operators_and_departments_in_one_request(self):
        """Список сотрудников и настройки отделов приходят одним ответом.

        Точное число `await fetch(` здесь больше не считаем: раздел делится на
        «Таксопарки» и «Tez», общий ярус из него убирают — счётчик ловил бы не
        лишний запрос, а любую перестановку вкладок. Проверяем то, ради чего он
        и стоял: отдельного GET /api/sip_config нет, история грузится лениво,
        а ссылка на программу берётся свежей (она живёт час).
        """
        view = _read(VIEW_PATH)
        self.assertIn("/api/sip_config/operators", view)
        self.assertIn("setDepartments(Array.isArray(data.departments)", view)
        self.assertIn("/api/phone/version", view)
        self.assertIn("/api/phone/download", view)
        self.assertIn("if (tab === 'history' && !historyLoadedRef.current) fetchHistory();", view)

    def test_duplicates_and_conflicts_are_scoped_to_the_domain(self):
        view = _read(VIEW_PATH)
        self.assertIn("const numberKey = (number, domain) =>", view)
        self.assertIn("const effectiveDomain = (personal, common) =>", view)
        # Подсветка дублей и проверка конфликта считают пару, а не голый номер.
        duplicates = view.split("const duplicateKeys = useMemo(", 1)[1].split("}, [", 1)[0]
        self.assertIn("numberKey(number, domain)", duplicates)
        # Домен по умолчанию — отдела сотрудника, а не глобальный.
        self.assertIn("const common = commonFor(op);", duplicates)
        self.assertIn("effectiveDomain(op.sip_domain, common.server)", duplicates)
        conflicts = view.split("const conflicts = useMemo(", 1)[1].split("}, [", 1)[0]
        self.assertIn("numberKey(form.sip_number, effective.domain)", conflicts)
        self.assertIn("numberKey(form.autodial_number, effective.autodialDomain)", conflicts)
        self.assertNotIn("duplicateNumbers", view)

    def test_defaults_are_taken_from_the_department_first(self):
        """Значения по умолчанию у каждого сотрудника — его отдела.

        Проверяем ПЕРВОЕ звено цепочки, а не всю её целиком: общий ярус из
        commonFor убирают прямо сейчас, и ассёрт на хвост «|| settings.X»
        сломался бы от чужой правки, ничего полезного не поймав. А вот
        отдел обязан стоять первым в любом случае — иначе таксопарк со своей
        АТС снова получит чужой сервер.
        """
        view = _read(VIEW_PATH)
        common = view.split("const commonFor = useCallback(", 1)[1].split("}, [", 1)[0]
        self.assertRegex(common, r"const server = op\?\.department_sip_server\s*\|\|")
        self.assertRegex(common, r"const base = op\?\.department_base_password\s*\|\|")
        self.assertRegex(common, r"autodialServer: op\?\.department_autodial_server\s*\|\|")
        self.assertRegex(
            common, r"autodialBase: op\?\.department_autodial_base_password\s*\|\|")
        self.assertRegex(common, r"code: op\?\.department_autodial_code\s*\|\|")
        # У автодозвона своя АТС: домен считается по ней, а не по основной.
        self.assertIn("effectiveDomain(op.autodial_domain, common.autodialServer)", view)

    def test_departments_are_edited_one_by_one_and_show_who_is_configured(self):
        """Отделы редактируются по одному, и видно, у кого настройки заданы.

        Русские подписи («Настроен», «По умолчанию») здесь намеренно не
        проверяются: раздел как раз переименовывают под «Таксопарки»/«Tez»,
        и ассёрт на текст кнопки ловил бы редизайн, а не поломку.
        """
        view = _read(VIEW_PATH)
        self.assertIn("dept.configured", view)
        self.assertIn("departments.filter((d) => d.configured).length", view)
        self.assertIn("/api/sip_config/departments/${deptEditing.department_id}", view)

    def test_ctrl_and_shift_selection_drives_the_bulk_editor(self):
        view = _read(VIEW_PATH)
        self.assertIn("if (event.ctrlKey || event.metaKey)", view)   # ⌘ на маке
        self.assertIn("if (event.shiftKey)", view)                   # диапазон
        self.assertIn("/api/sip_config/operators/bulk", view)
        self.assertIn("Выбрано: {selected.size}", view)
        # Массово меняются пароль, домен и FOP2 — номера у каждого свои.
        bulk_fields = view.split("const BULK_FIELDS = [", 1)[1].split("];", 1)[0]
        self.assertIn("sip_domain", bulk_fields)
        self.assertIn("autodial_password", bulk_fields)
        self.assertNotIn("sip_number", bulk_fields)

    def test_fop2_is_switched_for_the_whole_selection(self):
        """Ради этого правка и делалась: раньше выключатель жил только в карточке,
        и снимать людей с очередей приходилось по одному."""
        view = _read(VIEW_PATH)
        bulk_fields = view.split("const BULK_FIELDS = [", 1)[1].split("];", 1)[0]
        self.assertIn("key: 'fop2_enabled'", bulk_fields)
        self.assertIn("flag: true", bulk_fields)
        # У флага своё «пусто»: пустая строка ушла бы на бэкенд как «включён».
        self.assertIn("value: f.flag ? false : ''", view)
        # INHERIT едет строкой: Boolean('inherit') дал бы «включить» и сделал
        # бы ровно обратное «Как у отдела».
        self.assertIn("? (value === INHERIT ? INHERIT : Boolean(value))", view)
        self.assertIn(": value.trim();", view)
        # Три положения одним переключателем, а не тумблер «менять это поле»:
        # зелёный тумблер рядом с «Вход в FOP2» читался бы как сам вход, и
        # выбранное «Не входит» ниже противоречило бы ему.
        choices = view.split("const BULK_FLAG_CHOICES = [", 1)[1].split("];", 1)[0]
        self.assertIn("on: false, value: false, label: 'Не менять'", choices)
        self.assertIn("on: true, value: true, label: 'Входит'", choices)
        self.assertIn("on: true, value: false, label: 'Не входит'", choices)
        self.assertIn("const bulkFlagPicked = (state, choice) =>", view)
        # «Не менять» — состояние по умолчанию: применить, не выбрав, нельзя.
        self.assertIn("(acc, f) => ({ ...acc, [f.key]: { on: false, value: f.flag ? false : '' } })", view)
        # Последствия те же, что в карточке, — предупреждение обязано быть и здесь.
        self.assertIn("перестанут вставать в очереди Asterisk", view)
        # Массовая правка номеров не касается: в истории не должно быть «номер снят».
        self.assertIn("(s.bulk ? null : 'номер снят')", view)

    def test_the_auto_answer_is_offered_in_both_provider_sections(self):
        """Настройка нужна и таксопаркам, и Тезу — она про телефон, не про АТС.

        Карточка сотрудника раздвоена по провайдеру, и поле, положенное в одну
        ветку, во второй просто не существует. Поэтому секция одна, а вставлена
        дважды: две копии разметки разъехались бы при первой же правке.
        """
        view = _read(VIEW_PATH)
        self.assertIn("const autoAnswerSection = (", view)
        self.assertEqual(2, view.count("{autoAnswerSection}"))
        self.assertEqual(2, view.count("...autoAnswerPayload(),"))
        # Дефолт — «как у отдела», и «ключа нет» в ответе сервера читается так
        # же: у fop2_enabled семантика обратная (!== false), скопировать её
        # нельзя, а ноль третьего состояния вернул бы затирание личных настроек.
        self.assertIn("auto_answer: INHERIT,", view)
        self.assertIn("auto_answer: modeFromValue(op?.auto_answer ?? null),", view)
        # Третье положение — отдельным словом, потому что пустотой его не
        # выразить: у флага '' уже значит «выключено».
        self.assertIn("const INHERIT = 'inherit';", view)
        self.assertIn("label: 'Как у отдела'", view)
        # Руководитель обязан понимать, что покупает: отклонить будет нельзя.
        self.assertIn("отклонить звонок не сможет", view)

    def test_the_auto_answer_has_its_own_bulk_labels_and_warning(self):
        """У второго флага в модалке не должно быть подписей первого.

        BULK_FLAG_CHOICES и амбер-плашка были общими и написаны под FOP2: без
        своих choices напротив автопринятия стояло бы «Входит/Не входит», а
        предупреждение рассказывало бы про очереди Asterisk. И опасное значение
        у полей разное: у FOP2 — выключение, у автопринятия — включение.
        """
        view = _read(VIEW_PATH)
        bulk_fields = view.split("const BULK_FIELDS = [", 1)[1].split("];", 1)[0]
        self.assertIn("key: 'auto_answer'", bulk_fields)
        self.assertIn("key: 'auto_answer_delay'", bulk_fields)
        self.assertIn("number: true", bulk_fields)
        self.assertIn("label: 'Включить'", bulk_fields)
        self.assertIn("warnOn: true", bulk_fields)
        self.assertIn("(field.choices || BULK_FLAG_CHOICES)", view)
        self.assertIn("state.on && state.value === Boolean(field.warnOn)", view)
        self.assertIn("field.warning", view)

    def test_the_list_and_the_history_show_who_has_the_auto_answer(self):
        """Кто принимает звонки автоматически — видно из списка и из истории."""
        view = _read(VIEW_PATH)
        # Эффективное значение — цепочка «персональное → отдела → выключено»,
        # та же, что у resolve_sip_auto_answer на бэкенде.
        self.assertIn("const autoAnswerOn = (op) => (op?.auto_answer != null", view)
        self.assertIn("? op.auto_answer === true", view)
        self.assertIn(": op?.department_auto_answer === true);", view)
        # А метим в списке СВОЮ настройку: общая стоит у всего отдела, и значок
        # на каждой строке был бы шумом.
        self.assertIn("autoAnswerOwn(op) && (", view)
        # Снимок истории — это состояние, а не дифф: помечаем только включённое,
        # иначе строка «автопринятие выключено» появилась бы у каждой правки.
        self.assertIn("s.auto_answer === true", view)


class AutoAnswerTierTests(unittest.TestCase):
    """Общий автоприём отдела и персональное «как у отдела» (задача #309).

    Ярус появился, потому что включать автопринятие каждому по одному в Тезе
    было нечем: массовая правка для Binotel запрещена целиком. Условие владельца
    жёсткое: у кого уже стоит своё — не трогать, общее действует только на тех,
    у кого своего нет.
    """

    def setUp(self):
        self.ns = _database_namespace(set())

    def test_the_inherit_token_is_its_own_word(self):
        """«Как у отдела» нельзя выразить ни пустотой, ни отсутствием ключа.

        None в payload'е уже занят под «поле не прислали», а пустая строка у
        флага значит «выключено» (SIP_FLAG_FALSE). Без отдельного слова снять
        персональную настройку было бы нечем — она стала бы неснимаемой.
        """
        self.assertTrue(self.ns["is_sip_inherit"]("inherit"))
        self.assertTrue(self.ns["is_sip_inherit"](" INHERIT "))
        self.assertFalse(self.ns["is_sip_inherit"](""))
        self.assertFalse(self.ns["is_sip_inherit"](None))
        self.assertFalse(self.ns["is_sip_inherit"](False))

    def test_the_three_state_flag_keeps_all_three_states_apart(self):
        tri = self.ns["parse_sip_flag_tri"]
        # Ключа нет — не меняем: возвращаем то, что было.
        self.assertIs(True, tri(None, True))
        self.assertIs(False, tri(None, False))
        self.assertIsNone(tri(None, None))
        # Токен — «наследовать», то есть NULL в базе.
        self.assertIsNone(tri("inherit", True))
        # Обычные значения разбираются как раньше.
        self.assertIs(True, tri(True, None))
        self.assertIs(False, tri(False, None))

    def test_the_three_state_delay_keeps_an_empty_field_meaning_no_change(self):
        """У числа пустота — по-прежнему «не заполнили», а не «наследовать».

        Иначе сорванная валидация на фронте молча снимала бы настроенные
        секунды: у parse_sip_delay это правило уже есть, и ломать его нельзя.
        """
        tri = self.ns["parse_sip_delay_tri"]
        self.assertEqual(5, tri("", 5))
        self.assertEqual(5, tri(None, 5))
        self.assertIsNone(tri("inherit", 5))
        self.assertEqual(3, tri("3", None))
        # bool не число: auto_answer_delay: true не должно стать «1 секунда».
        self.assertIsNone(tri(True, None))

    def test_the_personal_value_always_wins_over_the_department_one(self):
        """Ровно то, что просил владелец: своё у оператора общее не перебивает."""
        resolve = self.ns["resolve_sip_auto_answer"]
        # Личное «выключено» переживает общее «включено» — это и есть условие.
        self.assertIs(False, resolve(False, True))
        self.assertIs(True, resolve(True, False))
        # Своего нет — берём отдела.
        self.assertIs(True, resolve(None, True))
        self.assertIs(False, resolve(None, False))
        # Нет ни того, ни другого — выключено, как было до появления яруса.
        self.assertIs(False, resolve(None, None))

    def test_the_delay_is_inherited_independently_of_the_flag(self):
        """Включили лично, а окно оставили общим — обычный случай, и он обязан работать."""
        resolve = self.ns["resolve_sip_auto_answer_delay"]
        self.assertEqual(7, resolve(7, 3))
        self.assertEqual(3, resolve(None, 3))
        self.assertEqual(0, resolve(0, 3))     # ноль — осмысленное «отвечать сразу»
        self.assertEqual(self.ns["SIP_AUTO_ANSWER_DELAY_DEFAULT"], resolve(None, None))


class AutoAnswerReachesThePhoneTests(unittest.TestCase):
    """Ярус обязан доехать до самого телефона, а не только до панели."""

    def setUp(self):
        self.ns = _database_namespace({"get_user_sip_account"})

    def _account(self, **over):
        state = dict(OPERATOR_STATE)
        state.update(over)
        db = _StubDb(self.ns, _FakeCursor([]))
        db.get_sip_operator = lambda uid: state
        db.get_binotel_account = lambda uid: None
        return self.ns["get_user_sip_account"](db, 41)

    def test_the_department_setting_reaches_a_phone_without_personal_values(self):
        account = self._account(department_auto_answer=True, department_auto_answer_delay=3)
        self.assertIs(True, account["auto_answer"])
        self.assertEqual(3, account["auto_answer_delay"])

    def test_a_personal_switch_off_survives_the_department_switch_on(self):
        account = self._account(
            auto_answer=False, department_auto_answer=True, department_auto_answer_delay=3)
        self.assertIs(False, account["auto_answer"])

    def test_the_same_rule_applies_on_the_binotel_branch(self):
        """У функции два независимых return'а — правило обязано быть одно.

        Поле, посчитанное внутри ветки провайдера, стало бы двумя копиями:
        на этом уже обжигались, когда автопринятие забыли в одной из них.
        """
        account = self._account(
            department_provider='binotel', sip_login='sip-fixture-912',
            sip_password='secret', sip_domain='sip52.binotel.com',
            department_auto_answer=True, department_auto_answer_delay=3)
        self.assertEqual('binotel', account["provider"])
        self.assertIs(True, account["auto_answer"])
        self.assertEqual(3, account["auto_answer_delay"])

    def test_an_empty_personal_server_falls_back_to_the_department_one(self):
        """Новому тезовцу sip52.binotel.com вбивать не нужно — он общий.

        Это второй пункт задачи #309: при подключении сотрудника сервер и адрес
        кабинета подставляются сами.
        """
        account = self._account(
            department_provider='binotel', sip_login='sip-fixture-912',
            sip_password='secret', sip_domain='',
            department_sip_server='sip52.binotel.com')
        self.assertEqual('sip52.binotel.com', account["main"]["server"])
        self.assertEqual('sip52.binotel.com', account["main"]["domain"])

    def test_without_any_server_at_all_there_is_still_no_registration(self):
        """Ослабление не должно превратиться в молча неработающую регистрацию."""
        account = self._account(
            department_provider='binotel', sip_login='sip-fixture-912',
            sip_password='secret', sip_domain='', department_sip_server='')
        self.assertIsNone(account["main"])


class DepartmentAutoAnswerStorageTests(unittest.TestCase):
    """Хранение общего автоприёма в строке отдела."""

    def setUp(self):
        self.ns = _database_namespace({
            "get_sip_department_configs", "update_sip_department_config", "_mask_sip_secret",
        })
        self.db = _StubDb(self.ns, _FakeCursor([]))
        self.state = {
            "department_id": 560, "department_name": "Тез КЦ", "department_code": "tez",
            "sip_server": "sip52.binotel.com", "base_password": "", "autodial_code": "",
            "autodial_server": "", "autodial_base_password": "", "provider": "binotel",
            "configured": True, "updated_at": None, "updated_by_name": None,
            "operators_count": 19, "auto_answer": None, "auto_answer_delay": None,
            "binotel_cabinet_url": "", "own_auto_answer_count": 19,
            "ring_timeout_rings": None,
        }
        self.db.get_sip_department_configs = lambda ids=None: [dict(self.state)]

    def _params(self):
        return next(p for s, p in self.db.cursor.calls
                    if "INSERT INTO sip_department_config" in s)

    def test_the_tier_is_stored_with_the_department(self):
        self.ns["update_sip_department_config"](
            self.db, 560, {"auto_answer": True, "auto_answer_delay": "3"}, user_id=5)
        params = self._params()
        self.assertIn(True, params)
        self.assertIn(3, params)

    def test_the_tier_alone_is_enough_to_keep_the_row(self):
        """Отдел, у которого настроен ТОЛЬКО автоприём, не должен потерять строку.

        keep_row считался по текстовым полям, и у asterisk-отдела с одним лишь
        общим автоприёмом строка ушла бы в DELETE при следующей же правке.
        """
        self.state.update({"provider": "asterisk", "sip_server": "", "configured": True})
        self.ns["update_sip_department_config"](self.db, 560, {"auto_answer": False}, user_id=5)
        sql = [s for s, _ in self.db.cursor.calls]
        self.assertFalse(any("DELETE FROM sip_department_config" in s for s in sql))
        self.assertTrue(any("INSERT INTO sip_department_config" in s for s in sql))

    def test_returning_the_tier_to_unset_is_not_a_no_op(self):
        """«Не задано» — это изменение, а не «ничего не прислали»."""
        self.state.update({"auto_answer": True, "auto_answer_delay": 3})
        self.ns["update_sip_department_config"](
            self.db, 560, {"auto_answer": "inherit", "auto_answer_delay": "inherit"}, user_id=5)
        self.assertTrue(any("INSERT INTO sip_department_config" in s
                            for s, _ in self.db.cursor.calls))

    def test_the_tier_and_the_cabinet_url_are_written_to_history(self):
        """Общий автоприём задевает весь отдел разом — «кто включил» спросят первым."""
        self.ns["update_sip_department_config"](
            self.db, 560,
            {"auto_answer": True, "auto_answer_delay": "3",
             "binotel_cabinet_url": "https://my.binotel.kz"},
            user_id=5)
        _, params = next((s, p) for s, p in self.db.cursor.calls
                         if "INSERT INTO sip_config_history" in s)
        snapshot = json.loads(params[2])
        self.assertIs(True, snapshot["auto_answer"])
        self.assertEqual(3, snapshot["auto_answer_delay"])
        self.assertEqual("https://my.binotel.kz", snapshot["binotel_cabinet_url"])

    def test_the_listing_counts_who_has_a_personal_setting(self):
        """Панель обязана показать, на кого общая настройка НЕ подействует.

        Иначе «включил общий автоприём, а у половины отдела не сработало»
        читается как поломка, хотя это ровно обещанное поведение.
        """
        db = _StubDb(self.ns, _FakeCursor([
            (560, 'Тез КЦ', 'tez', 'sip52.binotel.com', '', '', '', '', 'binotel',
             True, None, 'Админ', 19, True, 3, 'https://my.binotel.kz', 19, None, None, None),
        ]))
        rows = self.ns["get_sip_department_configs"](db)
        self.assertEqual(19, rows[0]["own_auto_answer_count"])
        sql, _ = db.cursor.calls[0]
        self.assertIn("s.auto_answer IS NOT NULL OR s.auto_answer_delay IS NOT NULL", sql)


class AutoAnswerMigrationTests(unittest.TestCase):
    """Схема: снятие NOT NULL и разовая простановка значений по умолчанию."""

    def test_the_personal_columns_become_nullable_without_a_default(self):
        """Без NULL третье состояние хранить негде, а дефолт FALSE вернул бы
        «выключено» строке, созданной без этих полей."""
        for column in ("auto_answer", "auto_answer_delay"):
            self.assertIn(
                f"ALTER TABLE user_sip_settings ALTER COLUMN {column} DROP NOT NULL;",
                DATABASE_SOURCE)
            self.assertIn(
                f"ALTER TABLE user_sip_settings ALTER COLUMN {column} DROP DEFAULT;",
                DATABASE_SOURCE)

    def test_the_department_tier_has_no_default_at_all(self):
        """Отделы, которых настройка не касается (СЗоВ, фронт-офисы, отдел продаж),
        обязаны остаться ровно с прежним поведением: NULL = ярус не используется."""
        # Точка с запятой сразу за типом и есть доказательство: ни NOT NULL,
        # ни DEFAULT у яруса отдела нет. У персональных колонок они были и
        # снимаются отдельными ALTER'ами выше — там формулировка другая.
        self.assertIn("ADD COLUMN IF NOT EXISTS auto_answer BOOLEAN;", DATABASE_SOURCE)
        self.assertIn("ADD COLUMN IF NOT EXISTS auto_answer_delay SMALLINT;", DATABASE_SOURCE)

    def test_the_defaults_are_seeded_once_and_not_on_every_start(self):
        """Миграции гоняются при каждом запуске.

        Без защиты администратор, снявший общий автоприём, получал бы его обратно
        после ближайшего деплоя — молча. Признак «тут уже решали» берём из истории:
        снимок с этими ключами пишется при каждом сохранении отдела.
        """
        seed = DATABASE_SOURCE.split("SET auto_answer = TRUE, auto_answer_delay = 3", 1)[1]
        seed = seed.split('"""', 1)[0]
        self.assertIn("c.provider = 'binotel'", seed)
        self.assertIn("c.auto_answer IS NULL", seed)
        self.assertIn("NOT EXISTS", seed)
        self.assertIn("h.settings ? 'auto_answer'", seed)

    def test_the_seed_never_touches_people(self):
        """Простановка идёт ТОЛЬКО в строку отдела: у 19 тезовцев уже стоят свои
        значения, и условие владельца — их не трогать."""
        for statement in ("SET auto_answer = TRUE, auto_answer_delay = 3",
                          "SET binotel_cabinet_url = %s"):
            head = DATABASE_SOURCE.split(statement, 1)[0]
            self.assertTrue(head.rstrip().endswith("UPDATE sip_department_config c"),
                            head.rstrip()[-60:])


class DirectionFilterFrontendTests(unittest.TestCase):
    """Фильтр по направлениям: в Тезе отдел один, и делить список нечем."""

    def setUp(self):
        self.view = _read(VIEW_PATH)

    def test_the_filter_is_built_from_the_rows_themselves(self):
        """Опции собираем из выборки, а не из справочника направлений.

        /api/admin/directions отдаёт админу направления ВСЕХ отделов, и в
        фильтре раздела «Тез» появились бы СЗоВ и отдел продаж с нулём людей.
        Сбор из строк заодно бесплатно уважает область видимости запросившего.
        """
        self.assertIn("const directionOptions = useMemo(", self.view)
        self.assertIn("op.direction_id", self.view)
        self.assertNotIn("/api/admin/directions", self.view)

    def test_people_without_a_direction_get_their_own_bucket(self):
        """У стажёра направления нет, и без корзины он пропадал бы при любом выборе."""
        self.assertIn("const NO_DIRECTION = 'no-direction';", self.view)
        self.assertIn("label: 'Без направления'", self.view)

    def test_the_filter_is_keyed_by_id_and_labelled_by_name(self):
        """Имена направлений не уникальны — ни между отделами, ни между версиями."""
        self.assertIn("String(op.direction_id)", self.view)
        self.assertIn("op.direction_name", self.view)

    def test_switching_the_section_resets_the_direction(self):
        """Направления у разделов разные: уехавший фильтр даёт пустой экран,
        который читается как поломка загрузки, а не как выбранный фильтр."""
        switch = self.view.split("const switchProvider = (next) => {", 1)[1].split("};", 1)[0]
        self.assertIn("setDirectionFilter('')", switch)

    def test_the_empty_state_knows_about_the_new_filter(self):
        """«Ничего не найдено» против «Нет сотрудников» — разные сообщения."""
        self.assertIn("search || departmentFilter || directionFilter || domainFilter", self.view)


class BinotelCommonTabFrontendTests(unittest.TestCase):
    """Вкладка «Общие» у Тез: общий сервер, адрес кабинета и общий автоприём."""

    def setUp(self):
        self.view = _read(VIEW_PATH)

    def test_binotel_has_the_common_tab_now(self):
        tabs = self.view.split("const TABS_BY_PROVIDER = {", 1)[1].split("};", 1)[0]
        binotel = tabs.split("binotel: [", 1)[1]
        self.assertIn("id: 'common'", binotel)

    def test_the_common_tab_is_no_longer_gated_by_the_provider(self):
        self.assertNotIn("tab === 'common' && !isBinotel", self.view)

    def test_the_phone_installer_stays_out_of_the_tez_section(self):
        """Манифест версии для Binotel не грузится — открытая вкладка показала бы
        вечное «Дистрибутив ещё не опубликован», то есть ложь, а не ошибку."""
        self.assertIn("canDownloadPhone && !isBinotel", self.view)

    def test_the_department_card_offers_the_binotel_fields(self):
        self.assertIn("SIP-сервер по умолчанию", self.view)
        self.assertIn("Адрес кабинета по умолчанию", self.view)
        self.assertIn("binotel_cabinet_url: deptForm.binotel_cabinet_url.trim()", self.view)

    def test_the_reset_button_clears_the_new_fields_too(self):
        """«Вернуть общие» перечисляет поля строкой: забытое поле не сбросится,
        и отдел останется с половиной старых значений."""
        reset = self.view.split("const body = reset", 1)[1].split(": {", 1)[0]
        self.assertIn("binotel_cabinet_url: ''", reset)
        self.assertIn("auto_answer: INHERIT", reset)
        self.assertIn("auto_answer_delay: INHERIT", reset)

    def test_saving_a_department_refreshes_the_effective_values_of_its_operators(self):
        """Патч строк операторов уже подводил: превью врало до перезагрузки списка."""
        self.assertIn("department_auto_answer: saved.auto_answer,", self.view)
        self.assertIn("department_auto_answer_delay: saved.auto_answer_delay,", self.view)
        self.assertIn("department_binotel_cabinet_url: saved.binotel_cabinet_url,", self.view)

    def test_a_personal_delay_is_not_wiped_by_an_inherited_switch(self):
        """Секунды наследуются ОТДЕЛЬНО от выключателя, и это законное состояние:
        «включать решает отдел, а окно у этого человека своё».

        Пока поле пряталось при унаследованном выключателе, обычное открытие
        карточки и «Сохранить» стирало личные секунды молча — форма отправляла
        то, чего на экране не было.
        """
        self.assertIn(
            "const delayToPayload = (mode, raw) => (String(raw).trim() === ''", self.view)
        self.assertIn("{autoAnswerEffectiveOn && (", self.view)

    def test_the_panel_warns_that_personal_settings_are_not_overridden(self):
        """Главное обещание раздела должно быть написано словами, а не подразумеваться."""
        self.assertIn("own_auto_answer_count", self.view)
        self.assertIn("общая её не перебивает", self.view)


if __name__ == "__main__":
    unittest.main()


class OktellCabinetStorageTests(unittest.TestCase):
    """Учётка кабинета Oktell в карточке «Таксопарков».

    Зачем она в базе: клиент Oktell раздаётся с нашего сайта и входит в АТС ЗА
    оператора — тот вводит только свою учётку iCORE. Значит пара «логин +
    пароль» живёт на сервере, оператор её не знает, и потерять её молча нельзя.
    """

    def setUp(self):
        self.ns = _database_namespace({
            "save_user_sip_settings", "_mask_sip_secret", "_sip_operator_row",
            "normalize_sip_domain",
        })
        self.db = _StubDb(self.ns)
        self.db.normalize_sip_domain = self.ns["normalize_sip_domain"]
        self.current = dict(OPERATOR_STATE)
        self.db.get_sip_operator = lambda user_id: dict(self.current)
        self.db.get_sip_config = _no_common_tier
        self.db.find_sip_number_owners = lambda entries, exclude_user_ids=None: {}
        self.db.find_sip_login_owner = lambda sip_login, exclude_user_ids=None: None

    def _save(self, payload):
        return self.ns["save_user_sip_settings"](self.db, 41, payload, changed_by=7)

    def _call(self, marker):
        return next((c for c in self.db.cursor.calls if marker in c[0]), None)

    def test_the_cabinet_is_written_with_both_halves(self):
        self._save({"oktell_cabinet_login": "6612", "oktell_cabinet_password": "secret"})
        call = self._call("INSERT INTO oktell_user_accounts")
        self.assertIsNotNone(call)
        self.assertEqual((41, "6612", "secret", 7), call[1])

    def test_an_empty_password_does_not_erase_the_stored_one(self):
        """Пустое поле значит «оставить прежний», а не «стереть».

        Иначе сохранение карточки ради SIP-номера выбивало бы оператора из АТС,
        и узнал бы он об этом на смене — пароля-то он не знает.
        """
        self.current["oktell_cabinet_login"] = "6612"
        self._save({"oktell_cabinet_login": "6613", "oktell_cabinet_password": ""})
        sql, params = self._call("INSERT INTO oktell_user_accounts")
        self.assertIn("COALESCE(", sql)
        self.assertIn("NULLIF(EXCLUDED.cabinet_password, '')", sql)
        self.assertIn("oktell_user_accounts.cabinet_password", sql)
        self.assertEqual("", params[2])

    def test_an_unchanged_cabinet_writes_nothing(self):
        """Тот же логин и пустой пароль — это не правка, и истории здесь взяться неоткуда."""
        self.current["oktell_cabinet_login"] = "6612"
        self._save({"oktell_cabinet_login": "6612", "oktell_cabinet_password": ""})
        self.assertIsNone(self._call("INSERT INTO oktell_user_accounts"))
        self.assertIsNone(self._call("INSERT INTO sip_config_history"))

    def test_a_new_password_alone_is_a_change(self):
        """Замена пароля при том же логине обязана дойти до базы."""
        self.current["oktell_cabinet_login"] = "6612"
        self._save({"oktell_cabinet_login": "6612", "oktell_cabinet_password": "new"})
        self.assertIsNotNone(self._call("INSERT INTO oktell_user_accounts"))

    def test_the_password_never_reaches_the_history(self):
        """В историю идёт факт замены, а не сам пароль: её читает весь раздел."""
        self._save({"oktell_cabinet_login": "6612", "oktell_cabinet_password": "secret"})
        _, params = self._call("INSERT INTO sip_config_history")
        snapshot = json.loads(params[2])
        self.assertEqual("6612", snapshot["oktell_cabinet_login"])
        self.assertTrue(snapshot["oktell_cabinet_password_set"])
        self.assertNotIn("secret", params[2])

    def test_the_cabinet_is_ignored_but_not_wiped_on_binotel(self):
        """У Теза кабинета Oktell нет — но и стирать его нельзя.

        Отдел могли перевести с одной АТС на другую и обратно; по возвращении
        учётка обязана остаться прежней, иначе её пришлось бы заводить заново
        всему отделу.
        """
        self.current.update({"department_provider": "binotel",
                             "oktell_cabinet_login": "6612"})
        self._save({"oktell_cabinet_login": "", "oktell_cabinet_password": "other"})
        self.assertIsNone(self._call("INSERT INTO oktell_user_accounts"))


class OktellAccountTests(unittest.TestCase):
    """get_oktell_account — то, что уезжает в клиент Oktell вместе с паролем."""

    def setUp(self):
        self.ns = _database_namespace({"get_oktell_account"})

    def _call(self, rows):
        db = _StubDb(self.ns, _FakeCursor(rows))
        return self.ns["get_oktell_account"](db, 41), db.cursor.calls

    def test_the_pair_is_returned_for_the_client(self):
        account, calls = self._call([("6612", "secret")])
        self.assertEqual({"cabinet_login": "6612", "cabinet_password": "secret"}, account)
        self.assertEqual((41,), calls[0][1])

    def test_no_login_means_no_account(self):
        """Строка-заготовка от апсерта — это ещё не выданная учётка."""
        self.assertIsNone(self._call([("", "secret")])[0])
        self.assertIsNone(self._call([])[0])


class OktellCabinetDeliveryTests(unittest.TestCase):
    """Кому и как достаётся учётка кабинета Oktell.

    Раньше её отдавала отдельная ручка портала — под отдельный клиент на
    Electron. Клиента больше нет: всё, что он делал, перенесено в «Ограничитель
    Перезвона», который у операторов уже стоит. Поэтому и пара от АТС уезжает
    туда же — агентским каналом, по личному токену сотрудника.
    """

    def setUp(self):
        self.source = _read(BOT_PATH)
        self.guard = (ROOT / "oktell_guard" / "routes.py").read_text(encoding="utf-8")

    def test_no_portal_route_hands_out_the_cabinet_password(self):
        """Ручка, отдающая пароль от АТС сессии портала, больше не нужна — а
        лишняя дверь к паролю это лишняя дверь."""
        self.assertNotIn("/api/operator/oktell_account", self.source)
        self.assertNotIn("operator_oktell_account_endpoint", self.source)

    def test_the_agent_gets_it_only_for_the_operator_who_logged_in(self):
        """Общий токен сборки не говорит, кто за машиной: по нему чужой пароль
        отдавать нельзя. Адресата называет вход по учётке iCORE (agent_owner)."""
        body = self.guard.split("def oktell_guard_agent_config", 1)[1].split("@agent_route", 1)[0]
        self.assertIn("agent_owner(cursor)", body)
        self.assertIn("db.get_oktell_account(owner['user_id'])", body)

    def test_an_account_without_a_password_is_not_sent(self):
        """Пустая пара выглядела бы как «логин без пароля», и агент пытался бы
        войти ею."""
        body = self.guard.split("def oktell_guard_agent_config", 1)[1].split("@agent_route", 1)[0]
        self.assertIn("if cabinet and cabinet.get('cabinet_password'):", body)

    def test_the_accessor_survived_the_removal(self):
        """Сама выборка учётки осталась общей: её зовёт агентский роут."""
        self.assertIn("def get_oktell_account", _read(DATABASE_PATH))


class SipDepartmentGateFrontendTests(unittest.TestCase):
    """«Таксопарки» не показывают людей, пока не выбран отдел."""

    def setUp(self):
        self.view = _read(VIEW_PATH)

    def test_the_gate_lives_only_in_the_local_pbx_section(self):
        """В «Тезе» отдел ровно один — там гейт был бы щелчком на пустом месте."""
        self.assertIn("const requiresDepartment = !isBinotel;", self.view)

    def test_there_is_no_all_departments_option_behind_the_gate(self):
        """«Все отделы» — это и есть та лента на полторы сотни человек."""
        self.assertIn("label: 'Выберите отдел'", self.view)
        self.assertIn("requiresDepartment\n                                    ? [{ value: '', label: 'Выберите отдел' }",
                      self.view)

    def test_the_empty_state_tells_what_to_do(self):
        """Пустой экран без объяснения читается как сломанная загрузка."""
        self.assertIn("requiresDepartment && !departmentFilter ?", self.view)
        self.assertIn("Выберите отдел", self.view)

    def test_a_single_department_is_chosen_for_the_viewer(self):
        """У главы отдела и СВ область видимости одна — выбор без выбора не нужен."""
        self.assertIn("if (departmentOptions.length === 1) setDepartmentFilter(", self.view)


class OktellCabinetFrontendTests(unittest.TestCase):
    """Блок «Кабинет Oktell» в карточке сотрудника «Таксопарков»."""

    def setUp(self):
        self.view = _read(VIEW_PATH)

    def test_the_block_is_hidden_behind_a_button(self):
        """Кабинет заведён не всем отделам локальной АТС: пустая пара на каждой
        карточке — шум, а шум владелец считает браком."""
        self.assertIn("setOktellOpen((v) => !v)", self.view)
        self.assertIn("Кабинет Oktell", self.view)

    def test_a_filled_cabinet_opens_itself(self):
        """Иначе заполненная учётка пряталась бы за кнопкой и читалась как пустая."""
        self.assertIn("setOktellOpen(Boolean(op?.oktell_cabinet_login || op?.has_oktell_cabinet_password))",
                      self.view)

    def test_the_password_is_write_only(self):
        """Пароль наружу не отдаётся — в карточке только признак и «Заменить»."""
        self.assertIn("editing?.has_oktell_cabinet_password && !replacingOktellPassword", self.view)
        self.assertIn("setReplacingOktellPassword(true)", self.view)
        self.assertIn("oktell_cabinet_password: '',", self.view)

    def test_the_pair_is_sent_only_by_the_local_pbx_form(self):
        """У Теза этих полей нет вовсе — отправлять их оттуда значит врать бэкенду."""
        payload = self.view.split("const operatorPayload = () => {", 1)[1]
        binotel = payload.split("if (isBinotel) {", 1)[1].split("        }\n        return {", 1)[0]
        local = payload.split("        }\n        return {", 1)[1]
        self.assertNotIn("oktell_cabinet_login", binotel)
        self.assertIn("oktell_cabinet_login: form.oktell_cabinet_login", local)


class OktellCabinetOnlyDepartmentTests(unittest.TestCase):
    """Отдел, чья телефония — только кабинет Oktell: таким был СЗоВ до переноса линии на
    FreePBX (12.2026). Сейчас таких отделов нет, и ветка спит до выключения Oktell.

    Оператор такого отдела работает в клиенте Oktell: по SIP он не
    регистрируется, автодозвона, очередей FOP2 и автопринятия у него нет вовсе,
    а от нас клиенту нужна одна пара «логин + пароль кабинета». Поэтому карточка
    сотрудника показывает только её — остальные поля были бы обещанием настроек,
    которых не существует (шум владелец считает браком).

    Внутренний номер при этом живёт: в Oktell это логин агента
    (oktell_guard/queries.py) и ключ привязки звонков в табло и оценках —
    карточка его не показывает, но и не трогает, правят его в «Учёте
    сотрудников».
    """

    def setUp(self):
        self.view = _read(VIEW_PATH)
        self.department_views = _read(ROOT / "src" / "utils" / "departmentViews.js")
        # Карточка «кабинетного» отдела: от своей ветки тернарника до ветки
        # «Таксопарков». Режем по исходнику, а не ищем строки по всему файлу:
        # соседние формы содержат ровно те поля, которых здесь быть не должно.
        self.card = self.view.split(") : editingOktellCabinet ? (", 1)[1].split(
            "                ) : (\n                    /* ─── Таксопарки", 1)[0]

    def test_the_department_list_lives_in_the_shared_module(self):
        """Признак — свойство отдела, а не деталь одного экрана: копия в разделе
        разъехалась бы с карточкой сотрудника при первой же правке."""
        # СЗоВ здесь больше нет: номер, вход в FOP2 и автоприём ему нужны, как отделу продаж.
        self.assertIn("const OKTELL_CABINET_DEPARTMENTS = new Set();",
                      self.department_views)
        self.assertIn("export const departmentCodeUsesOktellCabinet", self.department_views)
        self.assertIn("import { departmentCodeUsesOktellCabinet } from '../../utils/departmentViews';",
                      self.view)
        # Код отдела приезжает строкой сотрудника — имя для этого не годится.
        self.assertIn("departmentCodeUsesOktellCabinet(op?.department_code)", self.view)

    def test_the_card_holds_nothing_but_the_cabinet(self):
        """Ни номера, ни автодозвона, ни FOP2, ни автопринятия — их у отдела нет."""
        self.assertIn("Кабинет Oktell", self.card)
        self.assertIn("form.oktell_cabinet_login", self.card)
        self.assertIn("form.oktell_cabinet_password", self.card)
        for absent in ("form.sip_number", "form.sip_password", "form.sip_domain",
                       "autodial", "fop2_enabled", "autoAnswerSection",
                       "Данные для телефона", "setShowAdvanced"):
            self.assertNotIn(absent, self.card, absent)

    def test_the_password_stays_write_only_here_too(self):
        """Правило кабинета не зависит от формы: наружу пароль не отдают никогда."""
        self.assertIn("editing?.has_oktell_cabinet_password && !replacingOktellPassword", self.card)
        self.assertIn("setReplacingOktellPassword(true)", self.card)
        self.assertIn("'пусто — оставить прежний'", self.card)

    def test_only_the_cabinet_pair_is_sent(self):
        """Лишние поля бэкенд вычистил бы сам, но в истории это выглядит как
        правка, которой не было."""
        payload = self.view.split("const operatorPayload = () => {", 1)[1]
        branch = payload.split("if (editingOktellCabinet) {", 1)[1].split("        }", 1)[0]
        self.assertIn("oktell_cabinet_login: form.oktell_cabinet_login", branch)
        self.assertIn("oktell_cabinet_password: form.oktell_cabinet_password", branch)
        for absent in ("sip_number", "sip_domain", "fop2_enabled", "autoAnswerPayload"):
            self.assertNotIn(absent, branch, absent)

    def test_saving_is_never_blocked_by_a_number_nobody_sees(self):
        """Занятость номера — правило локальной АТС; здесь оно заперло бы учётку
        из-за поля, которого в карточке нет."""
        self.assertIn("const saveBlocked = editingOktellCabinet\n        ? false", self.view)

    def test_the_number_is_offered_by_a_button_and_not_filled_in_silently(self):
        """В Oktell логин кабинета обычно равен внутреннему номеру — но «обычно»
        не «всегда», и проставлять его за человека нельзя."""
        self.assertIn("oktell_cabinet_login: editingNumber", self.card)
        self.assertIn("const editingNumber = String(editing?.sip_number || '').trim();", self.view)

    def test_half_a_pair_is_called_out(self):
        """Логин без пароля выглядит заполненным, а клиент им не войдёт."""
        self.assertIn("editingCabinetReady", self.card)
        self.assertIn("клиент Oktell не сможет войти за оператора", self.card)

    def test_the_list_row_shows_the_cabinet_instead_of_the_number(self):
        """Логин кабинета и внутренний номер в Oktell совпадают: показать оба —
        это то же число дважды."""
        self.assertIn("const oktellCabinet = usesOktellCabinet(op);", self.view)
        self.assertIn("{oktellCabinet ? (", self.view)
        self.assertIn("кабинет не выдан", self.view)
        # Значок автопринятия общий для обоих разделов — но не для этого отдела.
        self.assertIn("{!oktellCabinet && autoAnswerOwn(op) && (", self.view)

    def test_the_header_counts_cabinets_not_numbers(self):
        self.assertIn("с кабинетом Oktell: ${stats.withOktellCabinet}", self.view)
        self.assertIn("withOktellCabinet: operators.filter(oktellCabinetReady).length", self.view)

    def test_bulk_editing_is_not_offered_to_such_a_department(self):
        """Массово здесь меняют пароль, домен, FOP2 и автоприём — механику АТС.
        Пара кабинета у каждого своя, одной на всех не бывает."""
        self.assertIn("canEdit && !isBinotel && !sectionOktellCabinet", self.view)
        self.assertIn("учётка кабинета Oktell у каждого своя — правится по одному", self.view)

    def test_the_operator_row_carries_the_department_code(self):
        """Без кода отдела в строке раздел не отличил бы СЗоВ от соседа по АТС."""
        select = _database_namespace({"_sip_operator_row"})["_SIP_OPERATOR_SELECT"]
        self.assertIn("COALESCE(dep.code, '') AS department_code", select)


class SzovSupervisorAccessTests(unittest.TestCase):
    """Раздел открыт супервайзерам СЗоВ (просьба владельца 21.09.2026).

    Телефонию отдела ведут они, а не только глава: номера и учётки кабинета
    Oktell заводят СВ. Данные при этом остаются своими — список, карточка отдела
    и «История» режутся по отделу запросившего, а подраздел «Тез» закрыт
    провайдером его же отдела.
    """

    def setUp(self):
        self.app = _read(APP_PATH)
        self.bot = _read(BOT_PATH)
        self.routes = _read(SIP_ROUTES_PATH)

    def _function(self, name):
        # Гейты — в монолите, ручки раздела — вложены в строитель sip_config/routes.py.
        for source in (self.bot, self.routes):
            module = source_cache.parse(source)
            node = next((n for n in ast.walk(module)
                         if isinstance(n, ast.FunctionDef) and n.name == name), None)
            if node is not None:
                return textwrap.dedent("\n".join(source.splitlines()[node.lineno - 1:node.end_lineno]))
        raise LookupError(name)

    def test_backend_lets_in_supervisors_of_both_local_pbx_departments(self):
        self.assertIn(
            "SIP_SETTINGS_SUPERVISOR_DEPARTMENT_CODES = frozenset({'szov', 'op'})",
            self.bot,
        )
        gate = self._function("_can_manage_sip_config")
        self.assertIn("SIP_SETTINGS_SUPERVISOR_DEPARTMENT_CODES", gate)
        # Отдел СВ сверяем по коду: id засеян миграцией и в разных окружениях
        # разный — тот же довод, что в oktell_guard.access.is_szov_supervisor.
        self.assertIn("_department_code_of_user(requester_id)", gate)
        self.assertNotIn("AI_QA_OP_DEPARTMENT_ID", gate)

    def test_frontend_predicate_is_its_own_and_not_the_ai_qa_one(self):
        self.assertIn("const isSipSettingsFleetSupervisor = (userLike) => {", self.app)
        self.assertIn("|| isSipSettingsFleetSupervisor(user);", self.app)
        # Расширять isOpSalesSupervisorForAiQa нельзя: на нём висят «ИИ-оценка»
        # и «Касания», и СВ СЗоВ молча получил бы два чужих раздела.
        predicate = self.app.split("const isOpSalesSupervisorForAiQa = (userLike) => (", 1)[1].split(");", 1)[0]
        self.assertNotIn("SIP_SETTINGS_ASTERISK_DEPARTMENT_CODES", predicate)
        self.assertIn("SIP_SETTINGS_ASTERISK_DEPARTMENT_CODES = new Set(['szov', 'op']);", self.app)

    def test_the_sidebar_map_keeps_the_item_when_szov_is_picked(self):
        """Карта разделов решает, виден ли пункт при выбранном отделе. Без 'szov'
        раздел пропадал бы у того, кому его только что открыли."""
        self.assertIn("sip_settings: ['szov', 'op', 'tez'],", self.app)

    def test_supervisor_sees_only_his_own_department(self):
        """«Доступ к разделу» и «доступ к данным» — разные вещи: список, отделы
        и история берут область видимости у _sip_department_scope."""
        scope = self._function("_sip_department_scope")
        self.assertIn("_department_scope_id_for_requester(requester_id)", scope)
        self.assertIn("return ([dept_id] if dept_id is not None else []), requester_id", scope)
        for name in ("sip_config_operators_endpoint", "sip_config_history_endpoint",
                     "sip_config_department_endpoint", "sip_config_operators_bulk_endpoint"):
            self.assertIn("_sip_department_scope(requester_id, role)", self._function(name), name)

    def test_the_tez_subsection_stays_closed_for_him(self):
        """Подраздел даёт не роль, а провайдер отдела: у СЗоВ он локальный."""
        allowed = self._function("_sip_section_allowed")
        self.assertIn("db.get_sip_department_configs(department_ids=department_ids)", allowed)
        self.assertIn("if not department_ids:\n        return False", allowed)
        self.assertIn("...(canAccessSipSettingsTez ? ['binotel'] : []),", self.app)

    def test_the_gate_runs_for_a_szov_supervisor(self):
        """Строки строками, а решает исполнение: собираем гейт на двойниках."""
        departments = {1: 'szov', 367: 'op', 560: 'tez', 909: 'front_office'}
        own = {31: 1, 32: 367, 33: 560, 34: 909}
        ns = {
            '_is_admin_role': lambda role: role in ('admin', 'super_admin'),
            '_is_super_admin_role': lambda role: role == 'super_admin',
            '_is_supervisor_role': lambda role: role == 'sv',
            '_headed_department_ids': lambda uid: frozenset(),
            '_headed_department_id': lambda uid: None,
            '_department_code_of_user': lambda uid: departments.get(own.get(uid), ''),
            'db': type('_Db', (), {'get_department_by_id': lambda self, did: None})(),
        }
        exec(self._function('_is_global_admin_requester'), ns)
        exec("SIP_SETTINGS_DEPARTMENT_CODES = frozenset({'szov', 'op', 'tez'})", ns)
        exec("SIP_SETTINGS_SUPERVISOR_DEPARTMENT_CODES = frozenset({'szov', 'op'})", ns)
        exec(self._function('_is_sip_settings_department_head'), ns)
        exec(self._function('_can_manage_sip_config'), ns)
        can = ns['_can_manage_sip_config']
        self.assertTrue(can(31, 'sv'), 'СВ СЗоВ')
        self.assertTrue(can(32, 'sv'), 'СВ отдела продаж — было и осталось')
        self.assertFalse(can(33, 'sv'), 'СВ Тез КЦ раздела не просил')
        self.assertFalse(can(34, 'sv'), 'СВ фронт-офисов — телефонии нет')
        self.assertFalse(can(31, 'operator'), 'рядовой сотрудник СЗоВ')


class _BrokenCursor(_FakeCursor):
    """Курсор, на котором любой запрос падает: «база недоступна»."""

    def execute(self, sql, params=None):
        raise RuntimeError("база недоступна")


class RingTimeoutParseTests(unittest.TestCase):
    """Автосброс исходящего без ответа (запрос владельца 11.10.2026): разбор и расчёт.

    Ярус один — отдел. NULL — «не задано», и действует умолчание: пять гудков,
    то есть сброс включён у всех сразу (решение владельца). 0 — не сбрасывать,
    явное число — от 0 до 20.
    """

    def setUp(self):
        self.ns = _database_namespace(set())

    def test_the_constants_are_the_agreed_ones(self):
        """Пять гудков по пять секунд — то, о чём договорились с телефоном."""
        self.assertEqual(5, self.ns["SIP_RING_TIMEOUT_RINGS_DEFAULT"])
        self.assertEqual(5, self.ns["SIP_RING_SECONDS_PER_RING"])
        self.assertEqual(20, self.ns["SIP_RING_TIMEOUT_RINGS_MAX"])

    def test_empty_null_and_inherit_mean_the_default(self):
        """Пустое поле здесь — «по умолчанию», а не «оставить как было».

        Так поле и подписано («Пусто — 5»), и иначе вернуть отдел к умолчанию
        было бы нечем.
        """
        parse = self.ns["parse_sip_ring_timeout_rings"]
        for value in (None, "", "   ", "inherit", " INHERIT "):
            self.assertIsNone(parse(value, 7), repr(value))

    def test_numbers_are_clamped_instead_of_refused(self):
        parse = self.ns["parse_sip_ring_timeout_rings"]
        self.assertEqual(7, parse("7", None))
        self.assertEqual(7, parse(7.9, None))
        # Ноль — осмысленное «не сбрасывать», а не пустота.
        self.assertEqual(0, parse(0, 5))
        self.assertEqual(0, parse("0", 5))
        self.assertEqual(0, parse("-3", 5))
        self.assertEqual(20, parse(99, None))

    def test_a_bool_or_garbage_keeps_the_previous_value(self):
        """Сорванная валидация на фронте не повод молча выключить сброс отделу.

        bool — тоже int: ring_timeout_rings: true не должно стать «1 гудок».
        """
        parse = self.ns["parse_sip_ring_timeout_rings"]
        self.assertEqual(7, parse(True, 7))
        self.assertIsNone(parse(False, None))
        self.assertEqual(7, parse("пять", 7))
        self.assertEqual(7, parse(float("nan"), 7))
        # Infinity json.loads пропускает — OverflowError не должен уронить ручку в 500.
        self.assertEqual(7, parse(float("inf"), 7))

    def test_the_effective_value_falls_back_to_five_rings(self):
        resolve = self.ns["resolve_sip_ring_timeout_rings"]
        self.assertEqual(5, resolve(None))
        self.assertEqual(0, resolve(0))
        self.assertEqual(7, resolve(7))
        # Ручная правка в базе не уедет в телефон за пределами диапазона.
        self.assertEqual(20, resolve(99))

    def test_the_phone_counts_seconds_from_the_first_ring(self):
        """Пять гудков — 22 с от первого 180/183: пятый отзвучал, шестой не начался."""
        seconds = self.ns["sip_ring_timeout_seconds"]
        self.assertEqual(22, seconds(5))
        self.assertEqual(2, seconds(1))
        self.assertEqual(97, seconds(20))
        self.assertEqual(0, seconds(0))
        self.assertEqual(0, seconds(None))


class RingTimeoutMigrationTests(unittest.TestCase):
    """Схема: колонка в строке отдела, без дефолта и без простановки значений."""

    def test_the_column_is_nullable_and_has_no_default(self):
        """NULL и есть «пять гудков»: проставлять отделам ничего не нужно."""
        statement = "ADD COLUMN IF NOT EXISTS ring_timeout_rings SMALLINT;"
        self.assertEqual(1, DATABASE_SOURCE.count(statement))
        head = DATABASE_SOURCE.split(statement, 1)[0]
        self.assertTrue(head.rstrip().endswith("ALTER TABLE sip_department_config"),
                        head.rstrip()[-60:])

    def test_nothing_is_backfilled(self):
        """Простановка, как у автоприёма, здесь лишняя: NULL уже и есть умолчание.

        Хуже того, она превратила бы «как по умолчанию» в явные «5» у каждого
        отдела — и смена умолчания до них больше не доехала бы.
        """
        self.assertNotIn("SET ring_timeout_rings", DATABASE_SOURCE)

    def test_it_sits_next_to_the_auto_answer_tier_of_the_department(self):
        tier = DATABASE_SOURCE.index("ADD COLUMN IF NOT EXISTS auto_answer_delay SMALLINT;")
        ring = DATABASE_SOURCE.index("ADD COLUMN IF NOT EXISTS ring_timeout_rings SMALLINT;")
        cabinet = DATABASE_SOURCE.index(
            "ADD COLUMN IF NOT EXISTS binotel_cabinet_url VARCHAR(255) NOT NULL DEFAULT '';")
        self.assertLess(tier, ring)
        self.assertLess(ring, cabinet)


class DepartmentRingTimeoutStorageTests(unittest.TestCase):
    """Хранение автосброса в строке отдела: карточка «Настройки SIP», история."""

    def setUp(self):
        self.ns = _database_namespace({
            "get_sip_department_configs", "update_sip_department_config", "_mask_sip_secret",
        })
        self.db = _StubDb(self.ns, _FakeCursor([]))
        self.state = {
            "department_id": 367, "department_name": "Отдел продаж", "department_code": "op",
            "sip_server": "", "base_password": "", "autodial_code": "", "autodial_server": "",
            "autodial_base_password": "", "provider": "asterisk",
            "configured": False, "updated_at": None, "updated_by_name": None,
            "operators_count": 40, "auto_answer": None, "auto_answer_delay": None,
            "binotel_cabinet_url": "", "own_auto_answer_count": 0,
            "ring_timeout_rings": None,
        }
        self.db.get_sip_department_configs = lambda ids=None: [dict(self.state)]

    def _save(self, payload):
        return self.ns["update_sip_department_config"](self.db, 367, payload, user_id=5)

    def _upsert(self):
        return next((s, p) for s, p in self.db.cursor.calls
                    if "INSERT INTO sip_department_config" in s)

    def _snapshot(self):
        _, params = next((s, p) for s, p in self.db.cursor.calls
                         if "INSERT INTO sip_config_history" in s)
        return json.loads(params[2])

    def test_the_listing_keeps_unset_apart_from_zero(self):
        """NULL («по умолчанию», 5 гудков) и 0 («не сбрасывать») — противоположности.

        COALESCE схлопнул бы одно с другим, и карточка отдела показала бы
        выключенный сброс у тех, у кого он включён по умолчанию.
        """
        db = _StubDb(self.ns, _FakeCursor([
            (12, 'СЗоВ', 'szov', '', '', '', '', '', 'asterisk', False, None, None, 7,
             None, None, '', 0, None, None, None),
            (367, 'Отдел продаж', 'op', 'pbx.sales', '', '', '', '', 'asterisk', True, None,
             'Админ', 40, None, None, '', 0, 0, None, None),
            (560, 'Тез КЦ', 'tez', 'sip52.binotel.com', '', '', '', '', 'binotel', True, None,
             'Админ', 19, True, 3, '', 0, 7, False, None),
        ]))
        rows = self.ns["get_sip_department_configs"](db)
        self.assertEqual([None, 0, 7], [r["ring_timeout_rings"] for r in rows])
        sql, _ = db.cursor.calls[0]
        self.assertIn("c.ring_timeout_rings", sql)
        self.assertNotIn("COALESCE(c.ring_timeout_rings", sql)

    def test_the_value_is_clamped_and_stored_with_the_department(self):
        self._save({"sip_server": "pbx.sales", "ring_timeout_rings": "25"})
        sql, params = self._upsert()
        self.assertIn("ring_timeout_rings = EXCLUDED.ring_timeout_rings", sql)
        self.assertEqual(20, params[10])
        self.assertEqual(5, params[11])      # автор правки — за новой колонкой

    def test_an_empty_field_returns_the_department_to_the_default(self):
        self.state.update({"sip_server": "pbx.sales", "configured": True, "ring_timeout_rings": 7})
        self._save({"ring_timeout_rings": ""})
        _, params = self._upsert()
        self.assertIsNone(params[10])
        self.assertIsNone(self._snapshot()["ring_timeout_rings"])

    def test_an_explicit_null_is_the_default_too(self):
        self.state.update({"sip_server": "pbx.sales", "configured": True, "ring_timeout_rings": 7})
        self._save({"ring_timeout_rings": None})
        _, params = self._upsert()
        self.assertIsNone(params[10])

    def test_a_form_without_the_field_keeps_the_value(self):
        """Старая вкладка сайта поле не шлёт — и выключенный сброс не должен ожить.

        «Не прислали» здесь — отсутствие ключа: пустота у этого поля занята под
        «по умолчанию», и сохранение сервера из старой формы иначе молча
        вернуло бы отделу пять гудков.
        """
        self.state.update({"sip_server": "pbx.sales", "configured": True, "ring_timeout_rings": 0})
        self._save({"sip_server": "pbx.new"})
        _, params = self._upsert()
        self.assertEqual(0, params[10])

    def test_a_bool_does_not_touch_the_value(self):
        self.state.update({"sip_server": "pbx.sales", "configured": True, "ring_timeout_rings": 7})
        self._save({"sip_server": "pbx.new", "ring_timeout_rings": True})
        _, params = self._upsert()
        self.assertEqual(7, params[10])

    def test_zero_alone_keeps_the_row_of_a_local_pbx_department(self):
        """Выключенный сброс — настройка, а не пустая строка: строку удалять нельзя.

        keep_row считался по текстовым полям, и отдел на локальной АТС, у которого
        задан ТОЛЬКО ноль, потерял бы строку — а с ней и выключатель.
        """
        self._save({"ring_timeout_rings": 0})
        sql = [s for s, _ in self.db.cursor.calls]
        self.assertFalse(any("DELETE FROM sip_department_config" in s for s in sql))
        self.assertTrue(any("INSERT INTO sip_department_config" in s for s in sql))

    def test_an_unchanged_value_writes_nothing(self):
        self.state.update({"sip_server": "pbx.sales", "configured": True, "ring_timeout_rings": 7})
        result = self._save({"ring_timeout_rings": "7"})
        self.assertEqual([], self.db.cursor.calls)
        self.assertEqual(7, result["ring_timeout_rings"])

    def test_returning_to_the_default_is_not_a_no_op(self):
        self.state.update({"sip_server": "pbx.sales", "configured": True, "ring_timeout_rings": 0})
        self._save({"ring_timeout_rings": "inherit"})
        self.assertTrue(any("INSERT INTO sip_department_config" in s
                            for s, _ in self.db.cursor.calls))

    def test_the_value_is_written_to_history(self):
        """Выключенный у отдела сброс меняет звонки всем — «кто выключил» спросят первым."""
        self._save({"ring_timeout_rings": 0})
        self.assertEqual(0, self._snapshot()["ring_timeout_rings"])


class RingTimeoutReachesThePhoneTests(unittest.TestCase):
    """Эффективное значение доезжает до телефона в обоих ответах резолвера."""

    MEMBER = {
        "user_id": 41, "department_id": 1954, "internal_number": "905",
        "sip_login": "sip-fixture-905", "sip_password": "L1nePassw0rd",
        "provider": "binotel", "sip_server": "sip53.binotel.com",
        "auto_answer": None, "auto_answer_delay": None,
    }

    def setUp(self):
        self.ns = _database_namespace({"get_user_sip_account", "_sip_department_ring_timeout_rings"})

    def _account(self, line_member=None, cursor=None, **over):
        state = dict(OPERATOR_STATE)
        state.update(over)
        db = _StubDb(self.ns, cursor or _FakeCursor([]))
        db.get_sip_operator = lambda uid: state
        db.get_binotel_account = lambda uid: None
        return self.ns["get_user_sip_account"](db, 41, line_member=line_member), db

    def test_a_department_without_a_value_gets_five_rings(self):
        """Включено у всех сразу: отдел, который ничего не задавал, получает умолчание."""
        account, _ = self._account()
        self.assertEqual((5, 22), (account["ring_timeout_rings"], account["ring_timeout_sec"]))

    def test_zero_switches_the_reset_off(self):
        account, _ = self._account(department_ring_timeout_rings=0)
        self.assertEqual((0, 0), (account["ring_timeout_rings"], account["ring_timeout_sec"]))

    def test_both_provider_branches_carry_the_same_value(self):
        """У резолвера два независимых return'а — забыть поле в одном легко."""
        account, _ = self._account(department_ring_timeout_rings=7)
        self.assertEqual((7, 32), (account["ring_timeout_rings"], account["ring_timeout_sec"]))
        account, _ = self._account(
            department_provider='binotel', sip_login='sip-fixture-912',
            sip_password='secret', sip_domain='sip52.binotel.com',
            department_ring_timeout_rings=7)
        self.assertEqual('binotel', account["provider"])
        self.assertEqual((7, 32), (account["ring_timeout_rings"], account["ring_timeout_sec"]))

    def test_a_line_sitter_follows_the_line_department(self):
        """Сидящий на линии другого отдела звонит по правилам отдела ЛИНИИ.

        Своя строка у него от его отдела (тут ноль), а значение берётся у отдела
        линии — тем же отделом, на чьей учётке он регистрируется.
        """
        cursor = _FakeCursor([(3,)])
        account, db = self._account(line_member=dict(self.MEMBER), cursor=cursor,
                                    department_ring_timeout_rings=0)
        self.assertEqual("binotel", account["provider"])
        self.assertEqual((3, 12), (account["ring_timeout_rings"], account["ring_timeout_sec"]))
        sql, params = db.cursor.calls[0]
        # Курсор отвечает (3,) на любой запрос, так что какую колонку читают, видно
        # только по тексту: соседняя auto_answer_delay прошла бы и тут.
        self.assertIn(
            "SELECT ring_timeout_rings FROM sip_department_config WHERE department_id = %s", sql)
        self.assertEqual((1954,), params)

    def test_a_line_department_without_a_value_gets_the_default(self):
        account, _ = self._account(line_member=dict(self.MEMBER), cursor=_FakeCursor([(None,)]),
                                   department_ring_timeout_rings=0)
        self.assertEqual(5, account["ring_timeout_rings"])

    def test_a_value_carried_by_the_binding_is_used_without_a_query(self):
        member = dict(self.MEMBER, ring_timeout_rings=0)
        account, db = self._account(line_member=member)
        self.assertEqual((0, 0), (account["ring_timeout_rings"], account["ring_timeout_sec"]))
        self.assertEqual([], db.cursor.calls)

    def test_a_failed_lookup_never_costs_the_line_registration(self):
        """Сбой чтения — умолчание, а не исключение.

        _dial_list_line_account на исключении молча откатил бы человека на
        телефонию его собственного отдела — то есть увёл бы его с линии.
        """
        with self.assertLogs(level="ERROR") as logs:
            account, _ = self._account(line_member=dict(self.MEMBER), cursor=_BrokenCursor())
        # Молча глотать сбой тоже нельзя: в логе видно, у какого отдела не прочиталось.
        self.assertIn("1954", logs.output[0])
        self.assertEqual("binotel", account["provider"])
        self.assertIsNotNone(account["main"])
        self.assertEqual((5, 22), (account["ring_timeout_rings"], account["ring_timeout_sec"]))


class RingTimeoutEndpointTests(unittest.TestCase):
    """Ответ телефону собирается dict-литералом: новое поле само не «просочится»."""

    def _settings(self, account):
        node = source_cache.function_copy(BOT_PATH, "operator_sip_settings_endpoint")
        node.decorator_list = []
        module = ast.Module(body=[node], type_ignores=[])
        ast.fix_missing_locations(module)
        unknown = object()

        class _Db:
            @staticmethod
            def get_user_sip_account(user_id):
                return account

        namespace = {
            "request": mock.Mock(method="GET"),
            "jsonify": lambda value: value,
            "logging": logging,
            "db": _Db,
            "_get_authenticated_requester": lambda: (5, {}, None),
            "_dial_list_line_account": lambda user_id: None,
            "_dial_list_phone_settings": lambda user_id: {"enabled": False},
            "_dial_list_outgoing_routes": lambda user_id: None,
            "_dial_list_call_journal_phone_settings": lambda user_id: None,
            "_client_cards_phone_settings": lambda user_id: {"enabled": False},
            "_icore_phone_outbound_return": lambda user_id, provider: None,
            "_icore_phone_idle_offline": lambda user_id, provider: None,
            "SIP_AUTO_ANSWER_DELAY_DEFAULT": 2,
            "_ICORE_PHONE_PROFILE_UNKNOWN": unknown,
            "_icore_phone_status_profile": lambda user_id, provider: None,
            "_icore_phone_controls": lambda user_id: None,
            "_icore_phone_dial_lines": lambda user_id: None,
            "_icore_phone_sip_transport": lambda user_id, provider, main: main,
        }
        exec(compile(module, "<sip-settings-endpoint>", "exec"), namespace)
        body, code = namespace["operator_sip_settings_endpoint"]()
        self.assertEqual(200, code)
        return body["settings"]

    @staticmethod
    def _account(**over):
        account = {"provider": "asterisk",
                   "main": {"server": "pbx", "password": "p", "number": "1024"}}
        account.update(over)
        return account

    def test_the_effective_values_travel_to_the_phone(self):
        settings = self._settings(self._account(ring_timeout_rings=5, ring_timeout_sec=22))
        self.assertEqual((5, 22), (settings["ring_timeout_rings"], settings["ring_timeout_sec"]))

    def test_a_switched_off_reset_travels_as_zero(self):
        settings = self._settings(self._account(ring_timeout_rings=0, ring_timeout_sec=0))
        self.assertEqual((0, 0), (settings["ring_timeout_rings"], settings["ring_timeout_sec"]))

    def test_the_endpoint_invents_no_default_of_its_own(self):
        """Оба числа уже эффективные — их считает get_user_sip_account. Своё
        умолчание в ручке перебило бы настройку отдела; без ключей сброса нет."""
        settings = self._settings(self._account())
        self.assertEqual((0, 0), (settings["ring_timeout_rings"], settings["ring_timeout_sec"]))


class RingTimeoutFrontendTests(unittest.TestCase):
    """Поле «Сброс исходящего без ответа, гудков» в карточке отдела."""

    def setUp(self):
        self.view = _read(VIEW_PATH)

    def test_the_constants_match_the_backend(self):
        """Умолчание и потолок продублированы на фронте — разъехаться им нельзя."""
        ns = _database_namespace(set())
        for front, back in (("RING_TIMEOUT_RINGS_DEFAULT", "SIP_RING_TIMEOUT_RINGS_DEFAULT"),
                            ("RING_TIMEOUT_RINGS_MAX", "SIP_RING_TIMEOUT_RINGS_MAX"),
                            ("RING_SECONDS_PER_RING", "SIP_RING_SECONDS_PER_RING")):
            match = re.search(r"const %s = (\d+);" % front, self.view)
            self.assertIsNotNone(match, front)
            self.assertEqual(ns[back], int(match.group(1)), front)

    def test_the_field_lives_in_the_shared_part_of_the_department_card(self):
        """Одна секция на оба раздела: сбрасывает сам телефон, провайдер ни при чём."""
        self.assertEqual(1, self.view.count("Сброс исходящего без ответа, гудков"))
        card = self.view.split("{/* Настройки отдела */}", 1)[1].split("{/* Массовое изменение", 1)[0]
        # Общий автоприём стоит уже ПОСЛЕ развилки провайдера — значит, и поле за ним.
        self.assertLess(card.index("deptForm.provider === 'binotel' ? ("),
                        card.index("Общий автоприём звонка"))
        self.assertLess(card.index("Общий автоприём звонка"),
                        card.index("Сброс исходящего без ответа, гудков"))
        self.assertIn("placeholder={String(RING_TIMEOUT_RINGS_DEFAULT)}", card)
        self.assertIn("max={RING_TIMEOUT_RINGS_MAX}", card)
        self.assertIn("≈5 секунд на гудок. 0 — не сбрасывать. Пусто — {RING_TIMEOUT_RINGS_DEFAULT} (по умолчанию).",
                      card)

    def test_the_value_is_saved_and_reset_with_the_department(self):
        self.assertIn("ring_timeout_rings: ringTimeoutToPayload(deptForm.ring_timeout_rings),", self.view)
        reset = self.view.split("const body = reset", 1)[1].split(": {", 1)[0]
        self.assertIn("ring_timeout_rings: INHERIT", reset)
        # Пустое поле — «по умолчанию», а не «не менять»: иначе вернуть отдел к
        # умолчанию было бы нечем.
        self.assertIn(
            "const ringTimeoutToPayload = (raw) => (String(raw ?? '').trim() === '' ? INHERIT", self.view)
        self.assertIn("department_ring_timeout_rings: saved.ring_timeout_rings,", self.view)

    def test_the_default_is_named_and_never_reads_as_off(self):
        """Пустое поле с серой «5» легко принять за «выключено» — умолчание называем словами."""
        self.assertIn("`по умолчанию: ${RING_TIMEOUT_RINGS_DEFAULT}`", self.view)
        self.assertIn("ringTimeoutHint(deptForm.ring_timeout_rings)", self.view)
        # Список отделов (обе ветки провайдера) и история — одной подписью.
        self.assertEqual(2, self.view.count("ringTimeoutLabel(dept.ring_timeout_rings),"))
        self.assertIn("ringTimeoutLabel(s.ring_timeout_rings),", self.view)
        # И в «Данных для телефона» карточки сотрудника — в обоих разделах.
        self.assertEqual(2, self.view.count(
            "value={ringTimeoutEffective(editing?.department_ring_timeout_rings)}"))


class IdleOfflineParseTests(unittest.TestCase):
    """«Офлайн» за простой «Исхода» у отдела продаж Тез (владелец 17.11.2026: «добавь возможность эту
    настройку менять», «выключить сейчас»): разбор полей карточки отдела."""

    def setUp(self):
        self.ns = _database_namespace(set())

    def test_the_switch_takes_bools_words_and_inherit_and_refuses_garbage(self):
        parse = self.ns["parse_sip_idle_offline_enabled"]
        self.assertIs(True, parse(True))
        self.assertIs(False, parse(False))
        self.assertIs(True, parse("on"))
        self.assertIs(False, parse("0"))
        self.assertIsNone(parse("inherit"))
        # Поле не прислали — прежнее значение.
        self.assertIs(True, parse(None, default=True))
        # Мусор не превращается ни во «включено», ни в «выключено»: это оплата людей.
        for bad in ("может быть", "2", "", [], {}):
            with self.assertRaises(ValueError):
                parse(bad)

    def test_the_term_is_whole_seconds_between_a_minute_and_an_hour(self):
        parse = self.ns["parse_sip_idle_offline_sec"]
        self.assertEqual(180, parse(180))
        self.assertEqual(240, parse("240"))
        self.assertEqual(60, parse(60))
        self.assertEqual(3600, parse(3600))
        self.assertEqual(300, parse(300.0))
        # Пустое и «не задано» — срок по умолчанию; не прислали — прежний.
        self.assertIsNone(parse(""))
        self.assertIsNone(parse("inherit"))
        self.assertEqual(300, parse(None, default=300))
        # Вне границ, дробь, слова, bool, бесконечность — отказ, а не молча подрезанный срок.
        for bad in (59, 3601, 0, -60, 90.5, "3 мин", True, float("inf"), float("nan"), "Infinity"):
            with self.assertRaises(ValueError):
                parse(bad)

    def test_the_effective_rule_is_off_and_three_minutes_unless_set(self):
        resolve = self.ns["resolve_sip_idle_offline"]
        self.assertEqual({"enabled": False, "seconds": 180}, resolve(None, None))
        self.assertEqual({"enabled": False, "seconds": 240}, resolve(False, 240))
        self.assertEqual({"enabled": True, "seconds": 180}, resolve(True, None))
        # Вписанное в базу руками держим в пределах формы.
        self.assertEqual({"enabled": True, "seconds": 3600}, resolve(True, 99999))
        self.assertEqual({"enabled": True, "seconds": 60}, resolve(True, 5))
        # Включает только настоящий TRUE из колонки.
        self.assertFalse(resolve(1, 240)["enabled"])
        self.assertFalse(resolve("t", 240)["enabled"])


class IdleOfflineMigrationTests(unittest.TestCase):
    """Схема: две колонки в строке отдела, без дефолтов и без простановки — NULL и есть «выключено»."""

    def test_the_columns_are_nullable_and_sit_next_to_the_ring_timeout(self):
        for statement in ("ADD COLUMN IF NOT EXISTS idle_offline_enabled BOOLEAN;",
                          "ADD COLUMN IF NOT EXISTS idle_offline_sec INTEGER;"):
            self.assertEqual(1, DATABASE_SOURCE.count(statement), statement)
            head = DATABASE_SOURCE.split(statement, 1)[0]
            self.assertTrue(head.rstrip().endswith("ALTER TABLE sip_department_config"),
                            head.rstrip()[-60:])
        self.assertNotIn("SET idle_offline_enabled", DATABASE_SOURCE)
        self.assertNotIn("SET idle_offline_sec", DATABASE_SOURCE)
        ring = DATABASE_SOURCE.index("ADD COLUMN IF NOT EXISTS ring_timeout_rings SMALLINT;")
        self.assertLess(ring, DATABASE_SOURCE.index("ADD COLUMN IF NOT EXISTS idle_offline_enabled BOOLEAN;"))


class DepartmentIdleOfflineStorageTests(unittest.TestCase):
    """Хранение правила в строке отдела Тез КЦ: карточка «Настройки SIP», история."""

    def setUp(self):
        self.ns = _database_namespace({
            "get_sip_department_configs", "update_sip_department_config", "_mask_sip_secret",
        })
        self.db = _StubDb(self.ns, _FakeCursor([]))
        self.state = {
            "department_id": 560, "department_name": "Тез КЦ", "department_code": "tez",
            "sip_server": "sip52.binotel.com", "base_password": "", "autodial_code": "",
            "autodial_server": "", "autodial_base_password": "", "provider": "binotel",
            "configured": True, "updated_at": None, "updated_by_name": None,
            "operators_count": 25, "auto_answer": True, "auto_answer_delay": 3,
            "binotel_cabinet_url": "https://my.binotel.kz", "own_auto_answer_count": 0,
            "ring_timeout_rings": None,
            "idle_offline_enabled": None, "idle_offline_sec": None,
        }
        self.db.get_sip_department_configs = lambda ids=None: [dict(self.state)]

    def _save(self, payload):
        return self.ns["update_sip_department_config"](self.db, 560, payload, user_id=5)

    def _upsert(self):
        return next((s, p) for s, p in self.db.cursor.calls
                    if "INSERT INTO sip_department_config" in s)

    def _snapshot(self):
        _, params = next((s, p) for s, p in self.db.cursor.calls
                         if "INSERT INTO sip_config_history" in s)
        return json.loads(params[2])

    def test_switching_on_with_a_term_is_stored_and_logged(self):
        self._save({"idle_offline_enabled": True, "idle_offline_sec": 240})
        sql, params = self._upsert()
        self.assertIn("idle_offline_enabled = EXCLUDED.idle_offline_enabled", sql)
        self.assertIn("idle_offline_sec = EXCLUDED.idle_offline_sec", sql)
        self.assertEqual((True, 240), tuple(params[-2:]))
        # Кто и когда включил правило, уводящее людей в неоплачиваемое время, — видно в истории.
        snapshot = self._snapshot()
        self.assertIs(True, snapshot["idle_offline_enabled"])
        self.assertEqual(240, snapshot["idle_offline_sec"])

    def test_switching_off_keeps_the_term(self):
        """Выключатель и срок — разные поля: выключили и снова включили — срок тот же."""
        self.state.update({"idle_offline_enabled": True, "idle_offline_sec": 240})
        self._save({"idle_offline_enabled": False})
        _, params = self._upsert()
        self.assertEqual((False, 240), tuple(params[-2:]))

    def test_changing_only_the_term_is_saved(self):
        """Сменили одни минуты при включённом правиле — это правка, и она обязана записаться."""
        self.state.update({"idle_offline_enabled": True, "idle_offline_sec": 180})
        self._save({"idle_offline_enabled": True, "idle_offline_sec": 300})
        _, params = self._upsert()
        self.assertEqual((True, 300), tuple(params[-2:]))
        self.assertEqual(300, self._snapshot()["idle_offline_sec"])

    def test_fields_not_sent_keep_their_values(self):
        """Старая вкладка сайта полей не знает — её сохранение правило не трогает."""
        self.state.update({"idle_offline_enabled": True, "idle_offline_sec": 240})
        self._save({"sip_server": "sip53.binotel.com"})
        _, params = self._upsert()
        self.assertEqual((True, 240), tuple(params[-2:]))

    def test_inherit_clears_the_rule_back_to_unset(self):
        """«Вернуть общие»: не задано — выключено и 3 минуты."""
        self.state.update({"idle_offline_enabled": True, "idle_offline_sec": 240})
        self._save({"idle_offline_enabled": "inherit", "idle_offline_sec": "inherit"})
        _, params = self._upsert()
        self.assertEqual((None, None), tuple(params[-2:]))

    def test_garbage_is_refused_before_anything_is_written(self):
        for payload in ({"idle_offline_sec": 30}, {"idle_offline_sec": "три"},
                        {"idle_offline_enabled": "может быть"}):
            with self.assertRaises(ValueError):
                self._save(payload)
        self.assertFalse(any("INSERT INTO sip_department_config" in s for s, _ in self.db.cursor.calls))

    def test_saving_the_same_values_writes_nothing(self):
        self.state.update({"idle_offline_enabled": True, "idle_offline_sec": 240})
        self._save({"idle_offline_enabled": True, "idle_offline_sec": 240})
        self.assertEqual([], self.db.cursor.calls)

    def test_a_local_pbx_department_with_only_this_rule_keeps_its_row(self):
        """«Выключено» — значение, а не пустота: строка с ним не удаляется как пустая."""
        self.state.update({"department_id": 367, "department_code": "op", "provider": "asterisk",
                           "sip_server": "", "binotel_cabinet_url": "", "auto_answer": None,
                           "auto_answer_delay": None, "configured": False})
        self.ns["update_sip_department_config"](self.db, 367, {"idle_offline_enabled": False}, user_id=5)
        self.assertFalse(any("DELETE FROM sip_department_config" in s for s, _ in self.db.cursor.calls))
        _, params = self._upsert()
        self.assertEqual((False, None), tuple(params[-2:]))


class IdleOfflineRuleReadTests(unittest.TestCase):
    """get_sip_department_idle_offline — точечное чтение правила для ручки настроек телефона."""

    def setUp(self):
        self.ns = _database_namespace({"get_sip_department_idle_offline"})

    def _read(self, rows, department_id=560):
        db = _StubDb(self.ns, _FakeCursor(rows))
        return self.ns["get_sip_department_idle_offline"](db, department_id), db.cursor.calls

    def test_the_rule_comes_from_the_department_row(self):
        rule, calls = self._read([(True, 240)])
        self.assertEqual({"enabled": True, "seconds": 240}, rule)
        self.assertEqual(
            [("SELECT idle_offline_enabled, idle_offline_sec FROM sip_department_config WHERE department_id = %s",
              (560,))], calls)

    def test_nothing_set_means_off_and_three_minutes(self):
        self.assertEqual({"enabled": False, "seconds": 180}, self._read([])[0])
        self.assertEqual({"enabled": False, "seconds": 180}, self._read([(None, None)])[0])
        self.assertEqual({"enabled": False, "seconds": 240}, self._read([(False, 240)])[0])

    def test_no_department_reads_nothing(self):
        rule, calls = self._read([(True, 240)], department_id=None)
        self.assertEqual({"enabled": False, "seconds": 180}, rule)
        self.assertEqual([], calls)


class IdleOfflineFrontendTests(unittest.TestCase):
    """Блок «Простой в «Исходе» · отдел продаж» в карточке отдела Тез КЦ."""

    def setUp(self):
        self.view = _read(VIEW_PATH)
        self.helper = _read(ROOT / "src" / "components" / "sip" / "idleOfflineSetting.js")

    def test_the_limits_match_the_backend(self):
        """Минуты на фронте и секунды на сервере — одни границы; разъехаться им нельзя."""
        ns = _database_namespace(set())
        for front, back in (("IDLE_OFFLINE_MIN_DEFAULT", "SIP_IDLE_OFFLINE_SEC_DEFAULT"),
                            ("IDLE_OFFLINE_MIN_MIN", "SIP_IDLE_OFFLINE_SEC_MIN"),
                            ("IDLE_OFFLINE_MIN_MAX", "SIP_IDLE_OFFLINE_SEC_MAX")):
            match = re.search(r"export const %s = (\d+);" % front, self.helper)
            self.assertIsNotNone(match, front)
            self.assertEqual(ns[back], int(match.group(1)) * 60, front)

    def test_the_block_belongs_to_the_tez_department_only(self):
        """Правило получает отдел продаж Тез КЦ — и код отдела тот же, что у сервера."""
        code = re.search(r"export const IDLE_OFFLINE_DEPARTMENT_CODE = '([a-z_]+)';", self.helper)
        self.assertIsNotNone(code)
        self.assertIn("TEZ_WALLBOARD_DEPARTMENT_CODE = '%s'" % code.group(1), source_cache.read(BOT_PATH))
        card = self.view.split("{/* Настройки отдела */}", 1)[1].split("{/* Массовое изменение", 1)[0]
        self.assertIn("{hasIdleOfflineSetting(deptEditing) && (", card)
        self.assertLess(card.index("Сброс исходящего без ответа, гудков"),
                        card.index("Простой в «Исходе» · отдел продаж"))
        self.assertIn("max={IDLE_OFFLINE_MIN_MAX}", card)
        self.assertIn("placeholder={String(IDLE_OFFLINE_MIN_DEFAULT)}", card)

    def test_the_rule_is_saved_only_for_tez_and_cleared_by_the_reset(self):
        """Другим отделам поля не шлём (иначе «выключено» записалось бы им строкой), а «Вернуть
        общие» снимает правило вместе с остальными ярусами."""
        self.assertIn("...(hasIdleOfflineSetting(deptEditing) ? idleOfflinePayload(deptForm) : {}),", self.view)
        self.assertIn("...IDLE_OFFLINE_RESET,", self.view)
        self.assertIn("...idleOfflineFormFrom(dept),", self.view)
        self.assertIn("idleOfflineLabel(dept),", self.view)
