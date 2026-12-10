# -*- coding: utf-8 -*-
"""План прослушки в журнале оценок: минимум 10 звонков в отделе продаж (IC-363).

Ешан Алмас, 08.12.2026: «если оператор работал в текущем месяце (выходил на смены, часы
считались) минимально 10 зв ставилось»; владелец: «если по формуле выходит больше, то ставить
больше». Формула прежняя — засчитанные часы ÷ норма полной ставки × база по стажу (20 / 10 / 5),
вверх до целого; у отдела продаж (код op) итог — не меньше 10. Границы правила:
  * только отдел продаж — СЗоВ, Тез КЦ и сотрудник без отдела считаются как раньше;
  * только тот, кто в месяце работал: без засчитанных часов плана нет (0), как и раньше;
  * только с декабря 2026 — прошлые месяцы журнала не пересчитываются.

Расчёт — настоящими миксинами базы (без подключения: метод чистый). Что SQL источника
приносит код отдела и что итог доходит до журнала, «Аналитики» и выгрузки, проверяет
tests/test_call_evaluation_plan_min_postgres.py.
"""
import time
import unittest
from datetime import date

time.tzset = getattr(time, 'tzset', lambda: None)  # db/core.py зовёт его при импорте; на Windows его нет

from db.calls import CallsMixin  # noqa: E402
from db.core import CALL_EVALUATION_MIN_CALLS_BY_DEPARTMENT, CALL_EVALUATION_MIN_CALLS_FROM_MONTH  # noqa: E402
from db.schedules import SchedulesMixin  # noqa: E402
from db.work_hours import WorkHoursMixin  # noqa: E402

VETERAN = date(2025, 1, 1)      # стаж 6+ месяцев — база 5
MIDDLE = date(2026, 8, 1)       # 4 месяца к концу декабря — база 10
NEWCOMER = date(2026, 11, 20)   # 1 месяц к концу декабря — база 20
FULL_DECEMBER = 176.0           # норма полной ставки декабря: 22 дня × 8 ч


class _PlanDb(CallsMixin, WorkHoursMixin, SchedulesMixin):
    """Ровно те миксины, из которых собран расчёт плана в Database."""


def _plan(department_code='op', month='2026-12', hire=VETERAN, regular=0.0, training=0.0,
          technical=0.0, offline=0.0):
    return _PlanDb()._build_operator_call_evaluation_target(
        operator_id=7, target_month=month, hire_date_value=hire, regular_hours=regular,
        training_hours=training, technical_issue_hours=technical, offline_activity_hours=offline,
        department_code=department_code)


class SalesMinimumTests(unittest.TestCase):
    def test_rule_is_sales_ten_from_december_2026(self):
        self.assertEqual(CALL_EVALUATION_MIN_CALLS_BY_DEPARTMENT, {'op': 10})
        self.assertEqual(CALL_EVALUATION_MIN_CALLS_FROM_MONTH, '2026-12')

    def test_worked_a_little_gets_ten_instead_of_the_formula(self):
        plan = _plan(regular=40.0)
        self.assertEqual(plan['required_calls_raw'], 1.14)
        self.assertEqual(plan['formula_required_calls'], 2)
        self.assertEqual(plan['min_required_calls'], 10)
        self.assertEqual(plan['required_calls'], 10)

    def test_full_month_veteran_gets_ten_not_five(self):
        # Ради этого и правило: у стажа 6+ формула не даёт больше 5 за полный месяц.
        plan = _plan(regular=FULL_DECEMBER)
        self.assertEqual((plan['formula_required_calls'], plan['required_calls']), (5, 10))

    def test_formula_above_ten_stays_the_formula(self):
        plan = _plan(hire=NEWCOMER, regular=FULL_DECEMBER)
        self.assertEqual((plan['base_call_target'], plan['formula_required_calls'], plan['required_calls']),
                         (20, 20, 20))
        # Половина месяца у новичка — 10, ровно минимум: итог тот же, граница не мешает.
        half = _plan(hire=NEWCOMER, regular=FULL_DECEMBER / 2)
        self.assertEqual((half['formula_required_calls'], half['required_calls']), (10, 10))
        # Переработка у стажа 3–5 мес.: формула 11 — больше минимума, остаётся 11.
        overtime = _plan(hire=MIDDLE, regular=190.0)
        self.assertEqual((overtime['formula_required_calls'], overtime['required_calls']), (11, 11))

    def test_one_hour_is_enough_to_have_worked(self):
        plan = _plan(regular=1.0)
        self.assertEqual((plan['formula_required_calls'], plan['required_calls']), (1, 10))

    def test_other_counted_hours_count_as_work_too(self):
        # «Часы считались» — засчитанные часы формулы: обучение в счёт часов, техпричины,
        # офлайн-активности. Тот, у кого в месяце только они, тоже работал.
        for kwargs in ({'training': 4.0}, {'technical': 2.0}, {'offline': 3.0}):
            with self.subTest(**kwargs):
                plan = _plan(**kwargs)
                self.assertGreater(plan['accounted_hours'], 0)
                self.assertEqual(plan['required_calls'], 10)

    def test_no_hours_no_plan(self):
        plan = _plan()
        self.assertEqual((plan['formula_required_calls'], plan['min_required_calls'], plan['required_calls']),
                         (0, 0, 0))

    def test_other_departments_keep_the_formula(self):
        for code in ('szov', 'tez', 'front_office', '', None):
            with self.subTest(department=code):
                plan = _plan(department_code=code, regular=40.0)
                self.assertEqual((plan['min_required_calls'], plan['required_calls']), (0, 2))

    def test_department_code_is_compared_without_case_and_spaces(self):
        self.assertEqual(_plan(department_code=' OP ', regular=40.0)['required_calls'], 10)

    def test_months_before_december_2026_are_not_recalculated(self):
        for month in ('2026-11', '2026-01', '2025-12'):
            with self.subTest(month=month):
                plan = _plan(month=month, regular=40.0)
                self.assertEqual((plan['min_required_calls'], plan['required_calls']),
                                 (0, plan['formula_required_calls']))
                self.assertLess(plan['required_calls'], 10)

    def test_later_months_keep_the_minimum(self):
        for month in ('2027-01', '2027-06', '2028-02'):
            with self.subTest(month=month):
                self.assertEqual(_plan(month=month, regular=8.0)['required_calls'], 10)

    def test_minimum_never_lowers_and_formula_fields_stay(self):
        # Прежние поля ответа на месте: экран подписывает расчёт по ним.
        plan = _plan(regular=40.0)
        for key in ('base_call_target', 'worked_hours_used', 'full_rate_norm_hours', 'required_calls_raw',
                    'tenure_bucket', 'accounted_hours'):
            self.assertIn(key, plan)
        self.assertEqual(plan['full_rate_norm_hours'], FULL_DECEMBER)
        for hours in (0.5, 8.0, 40.0, 88.0, 176.0, 250.0):
            for hire in (VETERAN, MIDDLE, NEWCOMER, None):
                plan = _plan(regular=hours, hire=hire)
                self.assertEqual(plan['required_calls'], max(plan['formula_required_calls'], 10))


class MinimumHelperTests(unittest.TestCase):
    def test_boundaries(self):
        helper = CallsMixin._call_evaluation_min_calls
        self.assertEqual(helper('op', date(2026, 12, 31), 0.01), 10)
        self.assertEqual(helper('op', date(2026, 12, 31), 0), 0)
        self.assertEqual(helper('op', date(2026, 12, 31), None), 0)
        self.assertEqual(helper('op', date(2026, 12, 31), -3), 0)
        self.assertEqual(helper('op', date(2026, 11, 30), 100), 0)
        self.assertEqual(helper('szov', date(2026, 12, 31), 100), 0)
        self.assertEqual(helper(None, date(2026, 12, 31), 100), 0)


if __name__ == '__main__':
    unittest.main()
