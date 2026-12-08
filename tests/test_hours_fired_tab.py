"""Вкладки «Активные»/«Уволенные» в разделе «Учет часов».

Владелец (2026-08-11): уволенный оператор должен попадать во вкладку «Уволенные».
До этого действовало правило коммита 51731fdc («оператор отображается в активных
даже если он уволен если у него есть хоть какие то показатели»), из-за которого
уволенная в июне операторка оставалась «активной» в августе — импорт задним числом
записал ей два дня со звонками. Новое правило: уволенный остаётся в «Активных»
только если увольнение пришлось на просматриваемый месяц или позже.
"""

import re
import unittest
from pathlib import Path
from tests import source_cache


ROOT = Path(__file__).resolve().parents[1]
APP_PATH = ROOT / "src" / "App.jsx"
DB_PATH = source_cache.database_flat_path()


class HoursFiredTabFrontendTests(unittest.TestCase):
    """Source-level contract для фронта раздела часов."""

    @classmethod
    def setUpClass(cls):
        cls.src = APP_PATH.read_text(encoding="utf-8-sig")
        start = cls.src.index("const { filteredOperators, activeCount, transferredCount, firedCount } = useMemo(")
        end = cls.src.index("// Group operators by direction", start)
        cls.memo = cls.src[start:end]

    def test_fired_tab_is_decided_by_dismissal_month_not_by_metrics(self):
        self.assertIn("const firedMonth = getDismissalMonth(op);", self.memo)
        self.assertIn("firedMonth >= month", self.memo)
        # Показатели остаются только фолбэком, когда даты увольнения нет.
        self.assertIn("firedMonth === null", self.memo)
        self.assertIn("? hasAnyHoursIndicators(op)", self.memo)

    def test_dismissed_on_first_day_of_month_leaves_active_tab(self):
        # Владелец 03.12: в ноябре у чат-менеджеров висел уволенный с 01.11 —
        # норма 126, часов нет. Уволенный с 1-го числа в месяце не работал.
        self.assertIn(
            "&& (!isDismissedByMonthStart(op, month) || hasAnyHoursIndicators(op));",
            self.memo,
        )
        start = self.src.index("const isDismissedByMonthStart = (op, monthKey) => {")
        helper = self.src[start:self.src.index("};", start)]
        self.assertIn("String(op?.dismissal_date || '').trim().slice(0, 10)", helper)
        self.assertIn("raw <= `${monthKey}-01`", helper)

    def test_memo_recomputes_when_month_changes(self):
        deps = self.memo[self.memo.rindex("}, ["):]
        self.assertIn("month]", deps)

    def test_dismissal_month_helper_reads_backend_field(self):
        start = self.src.index("const getDismissalMonth = (op) =>")
        end = self.src.index("const formatDismissalDate", start)
        helper = self.src[start:end]
        self.assertIn("op?.dismissal_date", helper)
        self.assertIn("slice(0, 7)", helper)

    def test_fallback_helper_is_preserved_for_old_payloads(self):
        # Якорь, на который опираются другие тесты, и сам фолбэк должны остаться.
        self.assertIn("const hasAnyHoursIndicators = (op) =>", self.src)

    def test_row_shows_dismissed_badge(self):
        anchor = self.src.index('<span className="truncate">{op.name}</span>')
        block = self.src[anchor:anchor + 900]
        self.assertIn("isFiredLikeOperator(op)", block)
        self.assertIn("Уволен", block)
        self.assertIn("Уволен(а) с ${formatDismissalDate(op)}", block)


class HoursTransferredTabTests(unittest.TestCase):
    """Вкладка «Переведённые» (владелец, 27.10.2026): ушедшие из выбранной группы
    до конца месяца — отдельно от «Активных». Само правило «ушёл» проверяет
    tests/hours_group_leave.test.mjs на настоящем модуле; здесь — как раздел его
    применяет."""

    @classmethod
    def setUpClass(cls):
        cls.src = APP_PATH.read_text(encoding="utf-8-sig")
        start = cls.src.index("const { filteredOperators, activeCount, transferredCount, firedCount } = useMemo(")
        end = cls.src.index("// Group operators by direction", start)
        cls.memo = cls.src[start:end]

    def test_fired_rule_is_decided_before_the_transfer(self):
        """Уволенный раньше месяца остаётся в «Уволенных», даже если ушёл из группы."""
        self.assertLess(self.memo.index("firedList.push(op);"), self.memo.index("getHoursGroupLeave(op, rowsMonth)"))

    def test_transfer_is_read_in_the_group_and_department_modes(self):
        """Группа — по сегментам членства; отдел у главы без группы — по department_leave
        (ушедшие в другой отдел, владелец 08.12.2026). Список по СВ ушедших не знает."""
        self.assertIn(
            "(hoursGroupTransfersTracked ? getHoursGroupLeave(op, rowsMonth) : getHoursDepartmentLeave(op, rowsMonth))",
            self.memo)
        self.assertIn("!hoursTransfersTracked\n                ? null", self.memo)

        def rule(name):
            start = self.src.index(f"const {name} = ")
            return self.src[start:self.src.index(";", start)]

        group = rule("hoursGroupTransfersTracked")
        self.assertIn("Boolean(selectedGroupId)", group)
        self.assertIn("Boolean(loadedHoursScope.groupId)", group)
        department = rule("hoursDepartmentTransfersTracked")
        self.assertIn("isHoursDepartmentHead", department)
        self.assertIn("!selectedGroupId", department)
        self.assertIn("!loadedHoursScope.groupId", department)
        self.assertIn("Boolean(loadedHoursScope.month)", department)
        tracked = rule("hoursTransfersTracked")
        self.assertIn("hoursGroupTransfersTracked || hoursDepartmentTransfersTracked", tracked)
        self.assertIn("hoursPeopleKind === 'supervisors'", tracked)

    def test_transfer_is_judged_by_the_month_the_rows_were_loaded_for(self):
        """Пока грузится новый месяц, в таблице строки прошлого: сентябрьское членство
        «до 30-го» в октябре читалось бы как уход, и вся группа на миг становилась
        переведённой (разбор 27.10.2026, сеть с задержкой)."""
        self.assertIn("const rowsMonth = loadedHoursScope.month;", self.memo)
        self.assertIn("loadedHoursScope.month", self.memo[self.memo.rindex("}, ["):])
        fetch = self.src[self.src.index("async function fetchDailyHoursAndTrainings()"):]
        fetch = fetch[:fetch.index("\n        }\n")]
        self.assertIn("const requestScope = { month, groupId: String(selectedGroupId || '') };", fetch)
        # Строки и их месяц меняются одним тактом — и при успехе, и при сбое.
        self.assertEqual(fetch.count("setLoadedHoursScope(requestScope);"), 2)
        self.assertLess(fetch.index("setOperators(hoursResp.data.operators);"), fetch.index("setLoadedHoursScope(requestScope);"))

    def test_fired_operator_removed_without_new_group_is_not_transferred(self):
        """Уволенного в этом месяце вывели из группы — это увольнение, не перевод.
        Уволенный позже месяца (статус сегодняшний, записи в истории нет) в этом
        месяце ещё работал — его уход из группы остаётся переводом."""
        self.assertIn(
            "groupLeave && (groupLeave.movedToGroup || groupLeave.movedToDepartment || !firedThisMonth)", self.memo)
        self.assertIn("const firedThisMonth = isFiredLike && (firedMonth === null || firedMonth <= rowsMonth);", self.memo)

    def test_department_move_badge_names_the_new_department(self):
        """Значок у имени ушедшего в другой отдел — с подсказкой «Переведён(а) в «…» с …»
        и на телефоне той же строкой (formatHoursDepartmentLeave)."""
        self.assertIn("formatHoursDepartmentLeave(op, loadedHoursScope.month) && (", self.src)
        self.assertIn("title={formatHoursDepartmentLeave(op, loadedHoursScope.month)}", self.src)
        self.assertIn("departmentLeave: (op) => formatHoursDepartmentLeave(op, loadedHoursScope.month),", self.src)
        deps = self.memo[self.memo.rindex("}, ["):]
        self.assertIn("hoursGroupTransfersTracked", deps)

    def test_hidden_tab_falls_back_to_active(self):
        self.assertIn("operatorsViewTab === 'transferred' && !hoursTransfersTracked", self.src)
        self.assertIn("listByTab[shownOperatorsTab]", self.memo)
        deps = self.memo[self.memo.rindex("}, ["):]
        self.assertIn("shownOperatorsTab", deps)
        self.assertIn("hoursTransfersTracked", deps)

    def test_segmented_control_shows_three_tabs_in_the_group_mode(self):
        start = self.src.index('ariaLabel="Операторы"')
        control = self.src[start:start + 700]
        self.assertIn("value={shownOperatorsTab}", control)
        active = control.index("label: 'Активные'")
        transferred = control.index(
            "hoursTransfersTracked ? { value: 'transferred', label: 'Переведённые', count: transferredCount } : null")
        fired = control.index("label: 'Уволенные'")
        self.assertLess(active, transferred)
        self.assertLess(transferred, fired)


class HoursFiredTabBackendTests(unittest.TestCase):
    """Контракт бэкенда: payload часов несёт дату увольнения."""

    @classmethod
    def setUpClass(cls):
        cls.src = DB_PATH.read_text(encoding="utf-8-sig")

    def test_dismissal_date_prefers_period_over_status_history(self):
        start = self.src.index("def _load_dismissal_dates_tx")
        end = self.src.index("def _dismissal_date_iso", start)
        helper = self.src[start:end]
        # Фактическая дата увольнения — из периода; user_history только фолбэк.
        self.assertIn("COALESCE(dp.start_date, dh.changed_at::date)", helper)
        self.assertIn("p.status_code = 'dismissal'", helper)
        self.assertIn("uh.field_changed = 'status'", helper)
        self.assertIn("IN ('fired', 'dismissal')", helper)
        sql = helper[helper.index("cursor.execute("):]
        self.assertLess(sql.index("operator_schedule_status_periods"), sql.index("user_history"))

    def test_both_hours_payload_builders_expose_dismissal_date(self):
        for builder, terminator in (
            ("def get_daily_hours_by_supervisor_month", "def get_daily_hours_for_all_month"),
            ("def get_daily_hours_for_all_month", "def aggregate_month_from_daily"),
        ):
            start = self.src.index(builder)
            end = self.src.index(terminator, start + len(builder))
            block = self.src[start:end]
            with self.subTest(builder=builder):
                self.assertIn("self._load_dismissal_dates_tx(cursor, op_ids)", block)
                self.assertIn(
                    '"dismissal_date": self._dismissal_date_iso(dismissal_dates, op_id),',
                    block,
                )

    def test_group_payload_marks_segments_of_the_viewed_group(self):
        """Вкладка «Переведённые» читает is_current как «сегмент выбранной группы»
        (src/components/hours/hoursGroupLeave.js) — в ответе «Учёта часов» с
        группой поле значит именно это, а не «открытое членство»."""
        start = self.src.index("def get_daily_hours_by_supervisor_month")
        block = self.src[start:self.src.index("def get_daily_hours_for_all_month", start)]
        self.assertIn('seg["is_current"] = int(seg.get("group_id") or 0) == int(group_id)', block)
        self.assertIn('"group_segments": segments_by_operator.get(op_id, []),', block)

    def test_dismissal_date_is_serialized_as_iso(self):
        start = self.src.index("def _dismissal_date_iso")
        end = self.src.index("def get_daily_hours_by_group_month", start)
        helper = self.src[start:end]
        self.assertIn("isoformat()", helper)


class DismissalTabRuleTests(unittest.TestCase):
    """Само правило, продублированное на Python: уволен раньше месяца — «Уволенные»."""

    @staticmethod
    def _keeps_active(dismissal_date, month, has_indicators):
        """Портированная логика useMemo (src/App.jsx) для проверки решений на данных прода."""
        raw = str(dismissal_date or "").strip()
        fired_month = raw[:7] if re.match(r"^\d{4}-\d{2}", raw) else None
        if fired_month is None:
            return bool(has_indicators)
        dismissed_by_month_start = (
            re.match(r"^\d{4}-\d{2}-\d{2}$", raw[:10]) is not None and raw[:10] <= f"{month}-01"
        )
        return fired_month >= month and (not dismissed_by_month_start or bool(has_indicators))

    def test_operator_dismissed_earlier_leaves_active_tab(self):
        # Асанова Айсулу (id 25): период увольнения с 2026-06-19, но импорт
        # записал ей звонки 3 и 4 августа — раньше это держало её в «Активных».
        self.assertFalse(self._keeps_active("2026-06-19", "2026-08", has_indicators=True))
        self.assertFalse(self._keeps_active("2026-06-19", "2026-07", has_indicators=True))

    def test_operator_dismissed_within_month_stays_active(self):
        # Реальные августовские увольнения: 348 (10.08), 389 (08.08), 346 (03.08).
        for dismissal_date in ("2026-08-10", "2026-08-08", "2026-08-03"):
            with self.subTest(dismissal_date=dismissal_date):
                self.assertTrue(self._keeps_active(dismissal_date, "2026-08", has_indicators=True))

    def test_month_of_dismissal_is_kept_even_without_any_metrics(self):
        # Увольнение в этом месяце — строка нужна, даже если показателей нет.
        self.assertTrue(self._keeps_active("2026-08-03", "2026-08", has_indicators=False))

    def test_future_months_keep_operator_active(self):
        # Смотрим июль у уволенного в августе — тогда он ещё работал.
        self.assertTrue(self._keeps_active("2026-08-10", "2026-07", has_indicators=False))

    def test_dismissed_on_first_day_without_hours_leaves_active_tab(self):
        # Б/С по 31.10, увольнение с 01.11 — в ноябре ни дня работы.
        self.assertFalse(self._keeps_active("2026-11-01", "2026-11", has_indicators=False))

    def test_dismissed_on_first_day_with_hours_stays_active(self):
        # Часы за месяц всё же есть — отработанное не теряем.
        self.assertTrue(self._keeps_active("2026-11-01", "2026-11", has_indicators=True))

    def test_dismissed_on_second_day_stays_active(self):
        # 1-го числа ещё работал — месяц его.
        self.assertTrue(self._keeps_active("2026-11-02", "2026-11", has_indicators=False))

    def test_month_before_first_day_dismissal_keeps_operator_active(self):
        # Октябрь у уволенного с 01.11 — тогда он ещё числился.
        self.assertTrue(self._keeps_active("2026-11-01", "2026-10", has_indicators=False))

    def test_missing_date_falls_back_to_previous_behaviour(self):
        self.assertTrue(self._keeps_active(None, "2026-08", has_indicators=True))
        self.assertFalse(self._keeps_active(None, "2026-08", has_indicators=False))
        self.assertTrue(self._keeps_active("", "2026-08", has_indicators=True))


if __name__ == "__main__":
    unittest.main()
