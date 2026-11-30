# -*- coding: utf-8 -*-
"""Ночные смены «Основы ОП» в аукционе смен (владелец 30.11.2026).

«так же нужно сделать правило по выбору смен, ночные смены которые 20*08 и 21*09 нужно
сделать чтобы их нельзя было взять по частям, только полная смена определенным людям, в
настройках аукциона сделать такую возможность, остальные смены можно брать частями во
время аукциона».

Что из этого следует и что здесь проверяется:
- остальные смены «Основы» берутся частью прямо в ходе аукциона, как в чате, но в день
  по-прежнему одна (несколько смен в день владелец не просил);
- ночи «20*08» и «21*09» — только целиком, а при «Только выбранные» — только людям из
  списка в настройках аукциона;
- правило действует везде, где оператор берёт смену сам: в аукционе, в доборе после
  него и в «своём графике»; назначение руководителем идёт мимо — он и решает, кому ночь;
- линия и чат СЗоВ, ТП и ОП линии Тез КЦ правила не получили.
"""
import ast
import re
import unittest
from datetime import time as dt_time
from pathlib import Path

from tests import source_cache

ROOT = Path(__file__).resolve().parents[1]
DATABASE_SOURCE = source_cache.database_flat_path().read_text(encoding="utf-8-sig")
DATABASE_MODULE = source_cache.parse(DATABASE_SOURCE)
ROUTES_SOURCE = source_cache.monolith_flat_path().read_text(encoding="utf-8-sig")
SCHEMA_SOURCE = (ROOT / "db" / "schema.py").read_text(encoding="utf-8")
VIEW_SOURCE = (ROOT / "src" / "components" / "resources" / "ShiftAuctionView.jsx").read_text(encoding="utf-8")

_REGISTRY_CONSTANTS = (
    "SHIFT_AUCTION_MODE_LINE",
    "SHIFT_AUCTION_MODE_CHAT",
    "SHIFT_AUCTION_MODE_TEZ_TP",
    "SHIFT_AUCTION_MODE_TEZ_OP",
    "SHIFT_AUCTION_MODE_OP_OSNOVA",
    "SHIFT_AUCTION_MODES",
    "SHIFT_AUCTION_NIGHT_SHIFTS",
    "SHIFT_AUCTION_PARTIAL_CLAIM_MODES",
    "SHIFT_AUCTION_NIGHT_ACCESS_MODES",
    "SHIFT_AUCTION_SETTINGS_ROW_ID",
)
_NIGHT_METHODS = (
    "_shift_auction_hhmm",
    "_is_shift_auction_night",
    "_is_shift_auction_whole_night",
    "_get_shift_auction_night_access_tx",
    "_require_shift_auction_night_access_tx",
)


def _database_class():
    return next(
        node for node in DATABASE_MODULE.body
        if isinstance(node, ast.ClassDef) and node.name == "Database"
    )


def _method_source(name):
    node = next(
        node for node in _database_class().body
        if isinstance(node, ast.FunctionDef) and node.name == name
    )
    return ast.get_source_segment(DATABASE_SOURCE, node)


def _night_sandbox():
    """Настоящие методы Database и справочник прогонов — без подъёма database.py
    (в конце модуля создаётся Database(): схема и пул коннектов)."""
    namespace = {"re": re}
    for node in DATABASE_MODULE.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id in _REGISTRY_CONSTANTS
                for target in node.targets):
            exec(ast.get_source_segment(DATABASE_SOURCE, node), namespace)
    missing = [name for name in _REGISTRY_CONSTANTS if name not in namespace]
    assert not missing, f"в исходнике нет констант: {missing}"
    for node in DATABASE_MODULE.body:
        if isinstance(node, ast.FunctionDef) and node.name in (
                "_normalize_shift_auction_scope_value", "normalize_shift_auction_mode",
                "shift_auction_settings_row_id", "shift_auction_night_shifts"):
            exec(ast.get_source_segment(DATABASE_SOURCE, node), namespace)
    cls = _database_class()
    consts = [
        node for node in cls.body
        if isinstance(node, ast.Assign) and any(
            getattr(target, "id", "").startswith("SHIFT_AUCTION_NIGHT") for target in node.targets)
    ]
    methods = [node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name in _NIGHT_METHODS]
    absent = set(_NIGHT_METHODS) - {node.name for node in methods}
    assert not absent, f"в Database нет методов: {absent}"
    module = ast.Module(
        body=[ast.ClassDef(name="D", bases=[], keywords=[], body=consts + methods, decorator_list=[])],
        type_ignores=[],
    )
    ast.fix_missing_locations(module)
    exec(compile(module, "<night-access>", "exec"), namespace)
    return namespace


class _Cursor:
    """Курсор настроек прогона: одна строка (только выбранные?, список id)."""

    def __init__(self, row):
        self.row = row
        self.queries = []

    def execute(self, sql, params=None):
        self.queries.append((sql, params))

    def fetchone(self):
        return self.row


class WholeNightDefinitionTests(unittest.TestCase):
    def setUp(self):
        self.ns = _night_sandbox()
        self.D = self.ns["D"]

    def test_osnova_nights_are_20_08_and_21_09(self):
        whole = self.D._is_shift_auction_whole_night
        self.assertTrue(whole("20:00", "08:00", "op_osnova"))
        self.assertTrue(whole("21:00", "09:00", "op_osnova"))
        # Время из базы приходит объектом time — правило то же.
        self.assertTrue(whole(dt_time(21, 0), dt_time(9, 0), "op_osnova"))
        for start, end in (("11:00", "20:00"), ("20:00", "02:00"), ("14:00", "20:00"), ("21:00", "08:00")):
            self.assertFalse(whole(start, end, "op_osnova"), f"{start}–{end}")

    def test_other_runs_keep_their_nights_partial_rules_untouched(self):
        whole = self.D._is_shift_auction_whole_night
        for mode in ("line", "chat", "tez_tp", "tez_op"):
            self.assertFalse(whole("20:00", "08:00", mode), mode)
            self.assertFalse(whole("21:00", "09:00", mode), mode)
        self.assertEqual(self.ns["SHIFT_AUCTION_NIGHT_ACCESS_MODES"], ("op_osnova",))
        # Частью в ходе аукциона — чат и «Основа ОП»; линия и Тез КЦ — целиком.
        self.assertEqual(self.ns["SHIFT_AUCTION_PARTIAL_CLAIM_MODES"], ("chat", "op_osnova"))


class NightAccessTests(unittest.TestCase):
    def setUp(self):
        self.D = _night_sandbox()["D"]

    def test_selected_only_lets_in_only_the_chosen_people(self):
        cursor = _Cursor((True, [5, 7]))
        self.D()._require_shift_auction_night_access_tx(cursor, 5, "op_osnova")
        self.D()._require_shift_auction_night_access_tx(cursor, "7", "op_osnova")
        with self.assertRaisesRegex(ValueError, "NIGHT_SHIFT_NOT_ALLOWED"):
            self.D()._require_shift_auction_night_access_tx(cursor, 6, "op_osnova")
        # Читается строка настроек именно «Основы ОП» (5), а не линии.
        self.assertEqual(cursor.queries[0][1], (5,))
        self.assertIn("night_shifts_selected_only", cursor.queries[0][0])

    def test_all_participants_mode_lets_everybody_in(self):
        for row in ((False, [5]), (False, []), None):
            self.D()._require_shift_auction_night_access_tx(_Cursor(row), 6, "op_osnova")

    def test_empty_list_in_selected_mode_closes_the_night(self):
        with self.assertRaisesRegex(ValueError, "NIGHT_SHIFT_NOT_ALLOWED"):
            self.D()._require_shift_auction_night_access_tx(_Cursor((True, [])), 5, "op_osnova")

    def test_other_runs_never_read_the_setting(self):
        for mode in ("line", "chat", "tez_tp", "tez_op"):
            cursor = _Cursor((True, []))
            self.assertEqual(self.D()._get_shift_auction_night_access_tx(cursor, mode), (False, []))
            self.D()._require_shift_auction_night_access_tx(cursor, 6, mode)
            self.assertEqual(cursor.queries, [], mode)


class ClaimPathsTests(unittest.TestCase):
    """Правило стоит на каждом пути, где оператор берёт смену сам."""

    def test_auction_claim_checks_people_and_refuses_a_part_of_the_night(self):
        source = _method_source("claim_shift_auction_test_lot")
        self.assertIn("wants_partial and mode not in SHIFT_AUCTION_PARTIAL_CLAIM_MODES", source)
        self.assertIn("whole_night = self._is_shift_auction_whole_night(lot[2], lot[3], mode)", source)
        self.assertIn("self._require_shift_auction_night_access_tx(cursor, operator_id, mode)", source)
        self.assertIn("if is_partial_claim and whole_night:", source)
        # Людей сверяем до разбора кусков, а запрет части — после того, как ясно, часть ли это.
        self.assertLess(source.index("self._require_shift_auction_night_access_tx"),
                        source.index("claim_range = self._normalize_post_auction_claim_range"))
        self.assertGreater(source.index("if is_partial_claim and whole_night:"),
                           source.index("claim_range = self._normalize_post_auction_claim_range"))
        # День по-прежнему один: «Основа ОП» не попала в прогоны с несколькими сменами в день.
        self.assertIn("allows_extra_shifts_per_day = is_topup_mode or mode in SHIFT_AUCTION_SEVERAL_SHIFTS_PER_DAY_MODES", source)

    def test_click_on_a_started_shift_takes_the_rest_without_a_crash(self):
        """Остаток частично разобранной смены сервер подставляет сам: _minutes_to_time уже
        отдаёт «ЧЧ:ММ», и .strftime поверх строки ронял этот путь в 500 (стенд, 30.11.2026)."""
        source = _method_source("claim_shift_auction_test_lot")
        block = source[source.index("if existing_segments and not wants_partial:"):]
        block = block[:block.index("wants_partial = True")]
        self.assertIn("claim_start_time = _minutes_to_time(free_gaps[0][0] % (24 * 60))", block)
        self.assertNotRegex(block, r"_minutes_to_time\([^\n]*\)\.strftime")
        namespace = {}
        node = next(item for item in DATABASE_MODULE.body
                    if isinstance(item, ast.FunctionDef) and item.name == "_minutes_to_time")
        exec(ast.get_source_segment(DATABASE_SOURCE, node), namespace)
        self.assertEqual(namespace["_minutes_to_time"](18 * 60), "18:00")
        self.assertEqual(namespace["_minutes_to_time"](24 * 60 + 60), "01:00")

    def test_post_auction_claims_take_the_night_whole_and_only_by_the_chosen(self):
        for name in ("post_auction_claim_lot", "post_auction_claim_saved_shift"):
            source = _method_source(name)
            self.assertIn("if self._is_shift_auction_whole_night(start_time, end_time, mode):", source, name)
            block = source[source.index("if self._is_shift_auction_whole_night(start_time, end_time, mode):"):]
            block = block[:block.index("claim_day_shift")]
            self.assertIn("self._require_shift_auction_night_access_tx(cursor, operator_id, mode)", block, name)
            self.assertIn('if claim_range["is_partial"]:', block, name)
            self.assertIn('raise ValueError("PARTIAL_SHIFT_NOT_ALLOWED")', block, name)

    def test_self_schedule_night_needs_the_permission(self):
        source = _method_source("self_schedule_shift_auction_shift")
        self.assertIn("if self._is_shift_auction_whole_night(start_obj, end_obj, mode):", source)
        self.assertIn("self._require_shift_auction_night_access_tx(cursor, operator_id, mode)", source)

    def test_manager_assignment_is_not_limited(self):
        """Кому ночь, решает руководитель: его назначение правило не проверяет."""
        self.assertNotIn("_require_shift_auction_night_access_tx", _method_source("admin_claim_shift_for_operator"))

    def test_refusal_reads_as_a_sentence(self):
        self.assertIn(
            '"NIGHT_SHIFT_NOT_ALLOWED": ("Ночные смены берут только сотрудники, выбранные в настройках аукциона", 403)',
            ROUTES_SOURCE,
        )


class NightSettingsStorageTests(unittest.TestCase):
    def test_columns_are_created_with_safe_defaults(self):
        self.assertIn(
            "ALTER TABLE shift_auction_test_access ADD COLUMN IF NOT EXISTS night_shifts_selected_only BOOLEAN NOT NULL DEFAULT FALSE;",
            SCHEMA_SOURCE,
        )
        self.assertIn(
            "ALTER TABLE shift_auction_test_access ADD COLUMN IF NOT EXISTS night_shift_operator_ids INTEGER[] NOT NULL DEFAULT '{}';",
            SCHEMA_SOURCE,
        )

    def test_save_touches_the_setting_only_where_it_exists_and_only_when_sent(self):
        source = _method_source("update_shift_auction_test_access")
        self.assertIn("night_shifts_selected_only=None,", source)
        self.assertIn("night_shift_operator_ids=None,", source)
        self.assertIn("if mode in SHIFT_AUCTION_NIGHT_ACCESS_MODES:", source)
        # Чего не прислали — то не трогаем (COALESCE со старым значением).
        self.assertIn("SET night_shifts_selected_only = COALESCE(%s, night_shifts_selected_only),", source)
        self.assertIn("night_shift_operator_ids = COALESCE(%s::integer[], night_shift_operator_ids)", source)
        # Ночь открывают людям своего направления, уволенных отбрасывают — как участников.
        block = source[source.index("saved_night_ids = None"):source.index("should_refresh_lots = False")]
        self.assertIn("AND {scope_sql}", block)
        self.assertIn("NOT IN ('fired', 'dismissal')", block)

    def test_route_passes_the_fields_only_when_present(self):
        self.assertIn("if 'night_shifts_selected_only' in payload else None", ROUTES_SOURCE)
        self.assertIn("if 'night_shift_operator_ids' in payload else None", ROUTES_SOURCE)

    def test_operator_sees_own_permission_but_not_the_list(self):
        source = _method_source("get_shift_auction_test_snapshot")
        self.assertIn('"night_shift_operator_ids": night_operator_ids if include_admin_fields else [],', source)
        self.assertIn('"can_take_night_shifts": bool(', source)


class NightScreenWiringTests(unittest.TestCase):
    """Экран не предлагает то, что сервер отвергнет."""

    def test_rules_come_from_the_server_with_a_matching_fallback(self):
        self.assertIn("night_shift_access: isOpOsnova,", VIEW_SOURCE)
        self.assertIn("night_shift_access: Boolean(item?.night_shift_access),", VIEW_SOURCE)
        self.assertIn("const nightShiftAccess = Boolean(directionRules.night_shift_access);", VIEW_SOURCE)

    def test_night_has_no_part_picker_and_the_top_up_offers_it_whole(self):
        self.assertIn("if (isWholeNightLot(lot)) return;", VIEW_SOURCE)
        self.assertIn("isWholeNightLot(lot) ? keepWholeAuctionClaimOption(option) : option", VIEW_SOURCE)
        self.assertIn("const wholeOnly = Boolean(safeOption?.wholeOnly);", VIEW_SOURCE)

    def test_closed_night_is_grey_with_a_reason(self):
        self.assertIn("if (!canTakeNightShifts && isWholeNightLot(lot)) {", VIEW_SOURCE)
        self.assertIn("reasons.set(lotId, 'Ночные смены берут только выбранные сотрудники');", VIEW_SOURCE)
        # Причина стоит до ветки добора — ночь закрыта и после аукциона.
        region = VIEW_SOURCE[VIEW_SOURCE.index("const claimBlockReasonByLotId = useMemo"):]
        self.assertLess(region.index("if (!canTakeNightShifts && isWholeNightLot(lot)) {"),
                        region.index("if (postAuctionActive) {"))

    def test_settings_are_saved_with_the_form_only_for_this_run(self):
        self.assertIn(
            "? { night_shifts_selected_only: draftNightSelectedOnly, night_shift_operator_ids: Array.from(draftNightIds) }",
            VIEW_SOURCE,
        )
        self.assertIn("...(nightShiftAccess", VIEW_SOURCE)
        # Выбор из двух — сегментами с «i», и на компьютере, и на телефоне.
        self.assertEqual(VIEW_SOURCE.count("options={AUCTION_NIGHT_ACCESS_OPTIONS}"), 2)
        self.assertEqual(VIEW_SOURCE.count("<InfoHintLines lines={AUCTION_NIGHT_ACCESS_HINT_LINES} />"), 2)


if __name__ == "__main__":
    unittest.main()
