"""«Перерывы в точное время» в настройке перерывов (04.12.2026).

Владелец: «нужно чтобы можно было вручную устанавливать время перерыва и сохранить данное
правило» — у ночника, например, перерывы в 23:00, 02:00 и 05:00. Правило направления:
сменам, чьё начало попало в окно (с 20:00 до 22:00), перерывы ставятся ровно в заданное
время, их не двигают ни равномерность, ни коллеги, а правила по длительности и «время
перерыва» к таким сменам не применяются.

Расстановка перерывов живёт в трёх местах (сервер, импорт Excel, планировщик в App.jsx) —
здесь первые два; третье стережёт tests/work_schedule_break_time_rules.test.mjs на тех же
примерах.
"""
import json
import math
import random
import unittest
from datetime import datetime

from tests.test_work_schedule_break_rules import (
    BOT_PATH,
    BREAK_RULE_CONSTANTS,
    DATABASE_PATH,
    ROOT,
    _BreakRuleDummy,
    _FakeBreakSettingsCursor,
    _FakeRulesReadCursor,
    _function_source,
    _make_break_adjust_dummy,
    _make_break_settings_dummy,
)


H = 60
DAY = 24 * H
# Ночь: смены, которые начинаются с 20:00 до 22:00, — перерывы 23:00–23:15, 02:00–02:30, 05:00–05:15.
NIGHT_RULE = {
    "shiftStartFromMinutes": 20 * H,
    "shiftStartToMinutes": 22 * H,
    "breaks": [
        {"startMinutes": 2 * H, "endMinutes": 2 * H + 30},
        {"startMinutes": 5 * H, "endMinutes": 5 * H + 15},
        {"startMinutes": 23 * H, "endMinutes": 23 * H + 15},
    ],
}
# Ночь 20:00–08:00 на шкале смены: 02:00 и 05:00 — уже следующие сутки.
NIGHT_BREAKS = [
    {"start": 23 * H, "end": 23 * H + 15},
    {"start": DAY + 2 * H, "end": DAY + 2 * H + 30},
    {"start": DAY + 5 * H, "end": DAY + 5 * H + 15},
]

# Те же примеры проверяет tests/work_schedule_break_time_rules.test.mjs на App.jsx:
# (начало смены, конец смены в минутах шкалы, правила) -> перерывы или None.
SHARED_CASES = [
    ("ночь 20–08", 20 * H, DAY + 8 * H, [NIGHT_RULE], NIGHT_BREAKS),
    ("ночь 21–09 в том же окне", 21 * H, DAY + 9 * H, [NIGHT_RULE], NIGHT_BREAKS),
    ("начало ровно на границе окна", 22 * H, DAY + 8 * H, [NIGHT_RULE], NIGHT_BREAKS),
    ("половина ночи 20–02: только свои перерывы", 20 * H, DAY + 2 * H, [NIGHT_RULE], NIGHT_BREAKS[:1]),
    ("смена в окне без единого своего перерыва", 21 * H, 22 * H + 30, [NIGHT_RULE], []),
    ("дневная смена мимо окна", 8 * H, 20 * H, [NIGHT_RULE], None),
    ("правил нет", 20 * H, DAY + 8 * H, [], None),
    (
        "окно через полночь и перерыв через полночь",
        30,
        9 * H,
        [{
            "shiftStartFromMinutes": 23 * H,
            "shiftStartToMinutes": 1 * H,
            "breaks": [{"startMinutes": 3 * H, "endMinutes": 3 * H + 20}],
        }],
        [{"start": 3 * H, "end": 3 * H + 20}],
    ),
    (
        "перерыв 23:50–00:10 у ночи",
        20 * H,
        DAY + 8 * H,
        [{
            "shiftStartFromMinutes": 20 * H,
            "shiftStartToMinutes": 20 * H,
            "breaks": [{"startMinutes": 23 * H + 50, "endMinutes": DAY + 10}],
        }],
        [{"start": 23 * H + 50, "end": DAY + 10}],
    ),
]


def _bind(dummy, path, names, namespace):
    for name in names:
        exec(_function_source(path, name, class_name="Database"), namespace)
        setattr(dummy, name, namespace[name].__get__(dummy, type(dummy)))
    return dummy


def _server():
    namespace = {"math": math, "json": json}
    dummy = _BreakRuleDummy()
    return _bind(dummy, DATABASE_PATH, (
        "_normalize_break_time_rules",
        "_break_time_rules_payload",
        "_break_time_rule_for_shift",
        "_time_rule_breaks_for_segment",
        "_fixed_break_for_segment",
        "_pick_break_durations_for_shift",
        "_place_break_durations_centered_minutes",
        "_compute_auto_shift_breaks_minutes",
    ), namespace)


def _import_engine():
    namespace = {
        "math": math,
        "datetime": datetime,
        "timedelta": __import__("datetime").timedelta,
        **BREAK_RULE_CONSTANTS,
    }
    for name in (
        "_operator_info_is_chat_manager",
        "_ws_time_to_minutes",
        "_ws_normalize_direction_key",
        "_ws_is_chat_manager_direction",
        "_ws_normalize_break_durations",
        "_ws_pick_break_durations_for_shift",
        "_ws_place_break_durations_centered",
        "_ws_fixed_break_for_segment",
        "_ws_time_rule_breaks_for_segment",
        "_ws_compute_breaks_for_shift_minutes",
        "_ws_parse_date_str",
        "_ws_date_str",
        "_ws_add_days_str",
        "_ws_cross_operator_gap_for_direction",
        "_ws_break_overlap_allowed",
        "_ws_fixed_break_for_direction",
        "_ws_time_rules_for_direction",
        "_ws_build_occupied_intervals_for_date",
        "_ws_break_layout_spacing",
        "_ws_break_start_bounds_for_index",
        "_ws_break_total_overlap_minutes",
        "_ws_breaks_fit_as_placed",
        "_ws_break_allowed_pair_overlap_minutes",
        "_ws_break_pair_overlap_excess_minutes",
        "_ws_break_concurrency_penalty_minutes",
        "_ws_break_cross_gap_deficit_minutes",
        "_ws_even_break_starts",
        "_ws_break_position_cost",
        "_ws_plan_break_positions",
        "_ws_find_best_break_start",
        "_ws_adjust_breaks_for_operator_on_date",
    ):
        exec(_function_source(BOT_PATH, name), namespace)
    return namespace


def _concurrency_at(minute, people_breaks):
    return sum(1 for breaks in people_breaks for b in breaks if b["start"] <= minute < b["end"])


class BreakTimeRulesPlacementTests(unittest.TestCase):
    def test_shared_cases_on_server_and_import(self):
        server = _server()
        engine = _import_engine()
        for label, start, end, rules, expected in SHARED_CASES:
            with self.subTest(label):
                self.assertEqual(server._time_rule_breaks_for_segment(start, end, rules), expected)
                self.assertEqual(engine["_ws_time_rule_breaks_for_segment"](start, end, rules), expected)

    def test_server_and_import_agree_on_random_shifts(self):
        server = _server()
        engine = _import_engine()
        rng = random.Random(20261204)
        for _ in range(400):
            rules = []
            for _rule in range(rng.randint(1, 3)):
                low = rng.randrange(0, DAY, 5)
                high = rng.randrange(0, DAY, 5)
                breaks = []
                for _b in range(rng.randint(1, 4)):
                    b_start = rng.randrange(0, DAY, 5)
                    breaks.append({"startMinutes": b_start, "endMinutes": b_start + rng.choice((10, 15, 30, 60))})
                rules.append({"shiftStartFromMinutes": low, "shiftStartToMinutes": high, "breaks": breaks})
            seg_start = rng.randrange(0, DAY, 5)
            seg_end = seg_start + rng.randrange(60, DAY + 1, 5)
            self.assertEqual(
                server._time_rule_breaks_for_segment(seg_start, seg_end, rules),
                engine["_ws_time_rule_breaks_for_segment"](seg_start, seg_end, rules),
            )

    def test_time_rule_wins_over_fixed_break_and_duration_rules(self):
        server = _server()
        engine = _import_engine()
        lunch = {"start": 13 * H, "end": 14 * H}
        night_lunch = {"start": 1 * H, "end": 2 * H}
        hourly = [{"minMinutes": 300, "maxMinutes": 780, "breakDurations": [60]}]
        for compute in (
            lambda *a, **k: server._compute_auto_shift_breaks_minutes(*a, **k),
            lambda *a, **k: engine["_ws_compute_breaks_for_shift_minutes"](
                a[0], a[1], a[2], {"основа": a[3]} if a[3] else None, **k
            ),
        ):
            # Ночь получает перерывы правила, а не «время перерыва» 01:00–02:00 и не часовой по длительности.
            self.assertEqual(
                compute(20 * H, DAY + 8 * H, "Основа", hourly, fixed_break=night_lunch, time_rules=[NIGHT_RULE]),
                NIGHT_BREAKS,
            )
            # Дневная смена мимо окна — как без правила: время перерыва, иначе по длительности.
            self.assertEqual(
                compute(9 * H, 18 * H, "Основа", hourly, fixed_break=lunch, time_rules=[NIGHT_RULE]),
                [lunch],
            )
            self.assertEqual(
                compute(9 * H, 18 * H, "Основа", hourly, time_rules=[NIGHT_RULE]),
                compute(9 * H, 18 * H, "Основа", hourly),
            )

    def test_validation_of_rules_from_the_window(self):
        server = _server()
        self.assertEqual(server._normalize_break_time_rules(None), [])
        self.assertEqual(server._normalize_break_time_rules([]), [])
        normalized = server._normalize_break_time_rules([dict(NIGHT_RULE)])
        self.assertEqual([b["startMinutes"] for b in normalized[0]["breaks"]], [120, 300, 1380])
        # Окно через полночь и перерыв через полночь — можно.
        server._normalize_break_time_rules([{
            "shiftStartFromMinutes": 23 * H, "shiftStartToMinutes": 1 * H,
            "breaks": [{"startMinutes": 23 * H + 50, "endMinutes": DAY + 10}],
        }])
        broken = {
            "без перерывов": [{"shiftStartFromMinutes": 1200, "shiftStartToMinutes": 1320, "breaks": []}],
            "окно вне суток": [{"shiftStartFromMinutes": 1200, "shiftStartToMinutes": 1440, "breaks": [
                {"startMinutes": 1380, "endMinutes": 1395}]}],
            "перерыв длиннее 4 часов": [{"shiftStartFromMinutes": 1200, "shiftStartToMinutes": 1320, "breaks": [
                {"startMinutes": 1380, "endMinutes": 1380 + 241}]}],
            "конец раньше начала": [{"shiftStartFromMinutes": 1200, "shiftStartToMinutes": 1320, "breaks": [
                {"startMinutes": 1380, "endMinutes": 1370}]}],
            "перерывы правила пересекаются": [{"shiftStartFromMinutes": 1200, "shiftStartToMinutes": 1320, "breaks": [
                {"startMinutes": 1380, "endMinutes": 1410}, {"startMinutes": 1400, "endMinutes": 1415}]}],
            "через полночь наезжает на первый": [{"shiftStartFromMinutes": 1200, "shiftStartToMinutes": 1320, "breaks": [
                {"startMinutes": 10, "endMinutes": 25}, {"startMinutes": 1430, "endMinutes": 1460}]}],
            "окна правил пересекаются": [
                {"shiftStartFromMinutes": 1200, "shiftStartToMinutes": 1320, "breaks": [{"startMinutes": 1380, "endMinutes": 1395}]},
                {"shiftStartFromMinutes": 1320, "shiftStartToMinutes": 1380, "breaks": [{"startMinutes": 60, "endMinutes": 75}]},
            ],
            "окно через полночь накрывает другое": [
                {"shiftStartFromMinutes": 1380, "shiftStartToMinutes": 60, "breaks": [{"startMinutes": 180, "endMinutes": 195}]},
                {"shiftStartFromMinutes": 30, "shiftStartToMinutes": 45, "breaks": [{"startMinutes": 240, "endMinutes": 255}]},
            ],
            "не список": {"shiftStartFromMinutes": 1200},
        }
        for label, payload in broken.items():
            with self.subTest(label), self.assertRaises(ValueError):
                server._normalize_break_time_rules(payload)
        # Сохранённое битое при чтении отбрасывается, а не роняет раздел.
        self.assertEqual(
            server._break_time_rules_payload([{"shiftStartFromMinutes": "ночь"}, dict(NIGHT_RULE)]),
            server._normalize_break_time_rules([dict(NIGHT_RULE)]),
        )
        self.assertEqual(server._break_time_rules_payload("не json"), [])


class BreakTimeRulesLayoutTests(unittest.TestCase):
    DATE = "2026-12-10"

    def _adjust(self, dummy, breaks, start="20:00", end="08:00", **kwargs):
        return dummy._adjust_shift_breaks_against_occupied_tx(
            cursor=None,
            operator_id=1,
            shift_date=self.DATE,
            start_time=start,
            end_time=end,
            breaks=[dict(item) for item in breaks],
            cross_gap_minutes=0,
            **kwargs,
        )

    def test_server_keeps_exact_breaks_whatever_the_colleagues(self):
        # Двое коллег уже на перерыве ровно тогда же: без признака третьего раскладка уводит.
        crowd = [dict(b) for b in NIGHT_BREAKS for _ in range(2)]
        moved = self._adjust(_make_break_adjust_dummy(occupied=crowd), NIGHT_BREAKS, allow_overlap=False)
        self.assertNotEqual(moved, NIGHT_BREAKS)

        dummy = _make_break_adjust_dummy(occupied=crowd)

        def no_neighbors(*_args, **_kwargs):
            raise AssertionError("у перерывов в точное время коллег не читают")

        dummy._load_occupied_break_intervals_for_operator_date_tx = no_neighbors
        self.assertEqual(
            self._adjust(dummy, NIGHT_BREAKS, allow_overlap=False, exact_positions=True),
            NIGHT_BREAKS,
        )
        # Прошедший свой перерыв остаётся, точные встают рядом.
        frozen = [{"start": 21 * H, "end": 21 * H + 15}]
        self.assertEqual(
            self._adjust(dummy, NIGHT_BREAKS, allow_overlap=True, exact_positions=True, frozen_breaks=frozen),
            frozen + NIGHT_BREAKS,
        )

    def test_exact_breaks_that_do_not_fit_are_laid_out_as_before(self):
        dummy = _make_break_adjust_dummy()
        clash = [{"start": 23 * H, "end": 23 * H + 30}, {"start": 23 * H + 15, "end": 23 * H + 30}]
        self.assertEqual(
            self._adjust(dummy, clash, allow_overlap=False, exact_positions=True),
            self._adjust(dummy, clash, allow_overlap=False),
        )

    def _recalc(self, rows, now, snapshots=None, time_rules=(NIGHT_RULE,)):
        dummy = _make_break_adjust_dummy()
        namespace = {
            "math": math,
            "datetime": datetime,
            "SHIFT_BREAK_PLANNING_BUFFER_MINUTES": 15,
            **BREAK_RULE_CONSTANTS,
        }
        _bind(dummy, DATABASE_PATH, (
            "_plan_recalc_pass",
            "_fixed_break_for_segment",
            "_time_rule_breaks_for_segment",
            "_break_time_rule_for_shift",
            "_pick_break_durations_for_shift",
            "_normalize_direction_key",
            "_planned_occupied_for_shift",
        ), namespace)
        dummy._normalize_break_durations_list = lambda value: [int(x) for x in (value or []) if int(x) > 0]
        dummy._is_chat_manager_direction = lambda name: False

        day = datetime.strptime(self.DATE, "%Y-%m-%d").date()
        planned, frozen = {}, {}
        ordered = [(shift_id, op_id, day, start, end, "Основа") for shift_id, op_id, start, end in rows]
        for _pass in range(BREAK_RULE_CONSTANTS["SHIFT_BREAK_LAYOUT_PASSES"]):
            dummy._plan_recalc_pass(
                cursor=None,
                ordered_rows=ordered,
                planned_by_shift=planned,
                frozen_by_shift=frozen,
                shift_meta={row[0]: (row[1], day, "основа") for row in ordered},
                day_breaks_snapshots=snapshots or {},
                rules_for_direction=lambda name: [],
                cross_gap_for_direction=lambda name: 0,
                recalc_now=now,
                recalc_direction_keys={},
                overlap_allowed_for_direction=lambda name: False,
                fixed_break_for_direction=lambda name: None,
                time_rules_for_direction=lambda name: [dict(rule) for rule in time_rules],
            )
        return planned

    def test_recalc_puts_night_breaks_exactly_and_colleagues_around_them(self):
        planned = self._recalc(
            rows=[
                (1, 1, "20:00", "08:00"),
                (2, 2, "20:00", "08:00"),
                (3, 3, "21:00", "09:00"),
                # Вечер 18:00–01:30 правилу не подходит: его второй перерыв по длительности
                # пришёлся бы на 23:00, где уже трое ночников.
                (4, 4, "18:00", "01:30"),
            ],
            now=datetime(2026, 12, 4, 18, 0),
        )
        # Трое ночников на перерыве разом — так задано правилом, автоматика их не разводит.
        self.assertEqual(planned[1], NIGHT_BREAKS)
        self.assertEqual(planned[2], NIGHT_BREAKS)
        self.assertEqual(planned[3], NIGHT_BREAKS)
        evening = planned[4]
        self.assertEqual(len(evening), 2)
        for item in evening:
            self.assertEqual(
                _concurrency_at(item["start"], [planned[1], planned[2], planned[3]]), 0,
                f"вечерний перерыв {item} лёг на перерыв ночников",
            )

    def test_recalc_today_keeps_past_break_and_skips_its_slot(self):
        # Сейчас 00:30 следующих суток: 23:00–23:15 уже прошёл и стоит в графике.
        snapshot = {(1, self.DATE): [{"start": 23 * H, "end": 23 * H + 15}]}
        planned = self._recalc(
            rows=[(1, 1, "20:00", "08:00")],
            now=datetime(2026, 12, 11, 0, 30),
            snapshots=snapshot,
        )
        self.assertEqual(planned[1], NIGHT_BREAKS)
        # Прошедший перерыв стоял не в своё время — он остаётся, а правило добавляет свои.
        snapshot = {(1, self.DATE): [{"start": 22 * H, "end": 22 * H + 15}]}
        planned = self._recalc(
            rows=[(1, 1, "20:00", "08:00")],
            now=datetime(2026, 12, 11, 0, 30),
            snapshots=snapshot,
        )
        self.assertEqual(planned[1], [{"start": 22 * H, "end": 22 * H + 15}] + NIGHT_BREAKS)

    def test_import_keeps_exact_breaks_and_lays_the_rest_out(self):
        engine = _import_engine()
        time_rules_map = {"основа": [dict(NIGHT_RULE)]}

        def night(op_id):
            return {
                "id": op_id,
                "direction": "Основа",
                "shifts": {self.DATE: [{"start": "20:00", "end": "08:00", "breaks": [dict(b) for b in NIGHT_BREAKS]}]},
            }

        crowd = [night(op_id) for op_id in (10, 11, 12)]
        target = night(1)
        engine["_ws_adjust_breaks_for_operator_on_date"](
            op=target,
            date_str=self.DATE,
            all_operators=[target] + crowd,
            get_direction_scope_key=lambda value: f"dir:{str(value or '').strip().lower()}",
            break_rules_map=None,
            break_time_rules_map=time_rules_map,
        )
        self.assertEqual(target["shifts"][self.DATE][0]["breaks"], NIGHT_BREAKS)

        # Без правила те же перерывы при толпе коллег уезжают — признак работает именно от правила.
        moved = night(1)
        engine["_ws_adjust_breaks_for_operator_on_date"](
            op=moved,
            date_str=self.DATE,
            all_operators=[moved] + crowd,
            get_direction_scope_key=lambda value: f"dir:{str(value or '').strip().lower()}",
            break_rules_map=None,
        )
        self.assertNotEqual(moved["shifts"][self.DATE][0]["breaks"], NIGHT_BREAKS)

        # Пустую смену импорт заполняет перерывами правила.
        fresh = {"id": 2, "direction": "Основа", "shifts": {self.DATE: [{"start": "21:00", "end": "09:00"}]}}
        engine["_ws_adjust_breaks_for_operator_on_date"](
            op=fresh,
            date_str=self.DATE,
            all_operators=[fresh],
            get_direction_scope_key=lambda value: f"dir:{str(value or '').strip().lower()}",
            break_rules_map=None,
            break_time_rules_map=time_rules_map,
        )
        self.assertEqual(fresh["shifts"][self.DATE][0]["breaks"], NIGHT_BREAKS)


class BreakTimeRulesSettingsTests(unittest.TestCase):
    def test_save_keeps_rules_when_not_sent_and_clears_with_empty_list(self):
        cursor = _FakeBreakSettingsCursor()
        dummy = _make_break_settings_dummy(cursor)

        # Направлению хватает одних перерывов в точное время — строка настроек появляется.
        dummy.save_work_schedule_break_rules([
            {"direction": "Основа", "rules": [], "crossOperatorGapMinutes": 0, "allowOverlap": False,
             "timeRules": [dict(NIGHT_RULE)]},
        ])
        saved = cursor.settings["основа"]
        self.assertEqual(saved["gap"], 0)
        self.assertFalse(saved["allow"])
        self.assertEqual([b["startMinutes"] for b in saved["time_rules"][0]["breaks"]], [120, 300, 1380])

        # Старый клиент без ключа timeRules правила не стирает, даже меняя промежуток.
        dummy.save_work_schedule_break_rules([
            {"direction": "Основа", "rules": [], "crossOperatorGapMinutes": 10},
        ])
        self.assertEqual(cursor.settings["основа"]["gap"], 10)
        self.assertEqual(cursor.settings["основа"]["time_rules"], saved["time_rules"])

        # Галочка «Разрешить пересечение» на них не влияет.
        dummy.save_work_schedule_break_rules([
            {"direction": "Основа", "rules": [], "allowOverlap": True},
        ])
        self.assertEqual(cursor.settings["основа"]["time_rules"], saved["time_rules"])

        # Пустой список — правил больше нет; без галочки и промежутка строка не нужна.
        dummy.save_work_schedule_break_rules([
            {"direction": "Основа", "rules": [], "crossOperatorGapMinutes": 0, "allowOverlap": False,
             "timeRules": []},
        ])
        self.assertNotIn("основа", cursor.settings)

        with self.assertRaises(ValueError):
            dummy.save_work_schedule_break_rules([
                {"direction": "Основа", "rules": [], "timeRules": [{"shiftStartFromMinutes": 1200}]},
            ])

    def test_read_returns_time_rules_and_lists_direction_with_only_them(self):
        night = [dict(NIGHT_RULE)]
        cursor = _FakeRulesReadCursor([
            [],
            [
                ("Основа", 0, False, None, None, night),
                ("Чат", 0, False, None, None, []),
            ],
        ])
        dummy = _make_break_settings_dummy(cursor)
        rules = dummy.read_rules()
        self.assertEqual([item["direction"] for item in rules], ["Основа"])
        self.assertEqual(rules[0]["timeRules"], dummy._normalize_break_time_rules(night))
        self.assertIsNone(rules[0]["fixedBreak"])


class BreakTimeRulesWiringTests(unittest.TestCase):
    def test_every_path_that_lays_breaks_out_uses_time_rules(self):
        save_source = _function_source(DATABASE_PATH, "_save_shift_tx", class_name="Database")
        self.assertIn("time_rules = overlap_settings['time_rules']", save_source)
        self.assertIn("self._time_rule_breaks_for_segment(new_start_min, new_end_min, time_rules)", save_source)
        self.assertIn("time_rules=time_rules", save_source)
        self.assertIn("or item in time_rule_placeable", save_source)
        self.assertIn("exact_positions=time_rule_breaks is not None", save_source)

        recalc_source = _function_source(DATABASE_PATH, "recalculate_work_schedule_breaks", class_name="Database")
        self.assertIn("time_rules_for_direction=_time_rules_for_direction", recalc_source)
        pass_source = _function_source(DATABASE_PATH, "_plan_recalc_pass", class_name="Database")
        self.assertIn("exact_positions=time_rule_breaks is not None", pass_source)
        replace_source = _function_source(
            DATABASE_PATH, "_resolve_breaks_for_day_replacement_tx", class_name="Database"
        )
        self.assertIn("time_rules=overlap_settings['time_rules']", replace_source)
        settings_source = _function_source(DATABASE_PATH, "_get_break_overlap_settings_tx", class_name="Database")
        self.assertIn("break_time_rules_json", settings_source)

        entries_source = _function_source(BOT_PATH, "_ws_compute_breaks_for_entries")
        self.assertIn("_ws_time_rule_breaks_for_segment(", entries_source)
        self.assertEqual(entries_source.count("break_time_rules_map=break_time_rules_map"), 2)
        import_source = _function_source(BOT_PATH, "import_work_schedules_excel")
        self.assertIn("db.get_work_schedule_break_time_rules_map()", import_source)
        self.assertIn("break_time_rules_map=break_time_rules_map", import_source)

        schema = (ROOT / "db" / "schema.py").read_text(encoding="utf-8-sig")
        self.assertIn("ADD COLUMN break_time_rules_json JSONB NOT NULL DEFAULT '[]'::jsonb", schema)

        app_source = (ROOT / "src" / "App.jsx").read_text(encoding="utf-8-sig")
        self.assertIn("Перерывы в точное время", app_source)
        self.assertIn("timeRules: parsedTimeRulesByDirection[directionName] || []", app_source)
        self.assertIn("plannerTimeRuleBreaksForSegment(startMin, endMin, breakRuleRanges?.timeRules)", app_source)
        self.assertIn("(keepPlacedHere || timeRuleHere) && breaksFitAsPlaced(", app_source)
        self.assertIn("bundleFor(key).timeRules = timeRules;", app_source)


if __name__ == "__main__":
    unittest.main()
