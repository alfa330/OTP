import re
import unittest
from pathlib import Path
from tests import source_cache


ROOT = Path(__file__).resolve().parents[1]
DATABASE_PATH = source_cache.database_flat_path()
APP_PATH = ROOT / "src" / "App.jsx"
DEPARTMENT_VIEWS_PATH = ROOT / "src" / "utils" / "departmentViews.js"
MONITORING_SCALE_PATH = ROOT / "src" / "components" / "monitoring" / "MonitoringScaleView.jsx"

OP_SALES_MODEL_CODES = ("op_verificator", "op_yandex_reg", "op_osnova", "op_potok")


def _read(path):
    return path.read_text(encoding="utf-8-sig")


class OpSalesModelRegistryTests(unittest.TestCase):
    """Реестр моделей направлений ОП в database.py (исходные ассерты, без БД)."""

    def setUp(self):
        self.src = _read(DATABASE_PATH)

    def test_constants_and_allowed(self):
        self.assertIn("CALCULATION_MODEL_OP_VERIFICATOR = 'op_verificator'", self.src)
        self.assertIn("CALCULATION_MODEL_OP_YANDEX_REG = 'op_yandex_reg'", self.src)
        self.assertIn("CALCULATION_MODEL_OP_OSNOVA = 'op_osnova'", self.src)
        self.assertIn("CALCULATION_MODEL_OP_POTOK = 'op_potok'", self.src)
        self.assertIn("CALCULATION_MODEL_OP_SALES_CODES = {", self.src)
        # Коды ОП входят в ALLOWED через объединение — литерал TEZ-хвоста не трогаем.
        self.assertIn("} | CALCULATION_MODEL_OP_SALES_CODES", self.src)

    def test_catalog_includes_op_sales_models(self):
        for const in (
            "CALCULATION_MODEL_OP_VERIFICATOR",
            "CALCULATION_MODEL_OP_YANDEX_REG",
            "CALCULATION_MODEL_OP_OSNOVA",
            "CALCULATION_MODEL_OP_POTOK",
        ):
            self.assertIn(f"dict(CALCULATION_MODEL_DESCRIPTIONS[{const}])", self.src)

    def _list_keys(self, name):
        start = self.src.index(name + " = _CALC_METRICS_HEAD + [")
        block = self.src[start:self.src.index("] + _CALC_METRICS_TAIL", start)]
        return re.findall(r"_calc_metric\('([^']+)'", block), block

    def test_call_groups_get_the_operator_set_and_verifiers_chats(self):
        # Владелец 15.12.2026: «в учете часов ОП именно по их группам сделать такие же статы по
        # типу на скриншоте» — «Работа / Показатели / Активности / Деньги» операторов.
        calls, block = self._list_keys("_CALC_METRICS_OP_CALLS")
        self.assertEqual(calls, ["calls", "efficiency"])
        self.assertIn("'daily_hours.calls'", block)
        chats, block = self._list_keys("_CALC_METRICS_OP_CHATS")
        self.assertEqual(chats, ["chats"])
        self.assertIn("'daily_hours.extra_metrics.chats'", block)
        # Голова и хвост — общие: часы и перерыв, тренинги, тех. причины, офлайн, без телефона,
        # бонусы и штрафы.
        head = self.src[self.src.index("_CALC_METRICS_HEAD = ["):]
        head = head[:head.index("]")]
        self.assertEqual(re.findall(r"_calc_metric\('([^']+)'", head), ["work_time", "break_time"])
        tail = self.src[self.src.index("_CALC_METRICS_TAIL = ["):]
        tail = tail[:tail.index("\n]")]
        self.assertEqual(re.findall(r"_calc_metric\('([^']+)'", tail),
                         ["trainings", "technical_issues", "offline_activity", "no_phone", "bonuses", "fines"])
        self.assertIn("CALCULATION_MODEL_OP_VERIFICATOR: list(_CALC_METRICS_OP_CHATS)", self.src)
        for const in (
            "CALCULATION_MODEL_OP_YANDEX_REG",
            "CALCULATION_MODEL_OP_OSNOVA",
            "CALCULATION_MODEL_OP_POTOK",
        ):
            self.assertIn(f"{const}: list(_CALC_METRICS_OP_CALLS)", self.src)
        self.assertNotIn("_CALC_METRICS_OP_SALES", self.src)


class OpSalesHoursTabsTests(unittest.TestCase):
    """Учёт часов: вкладки реестровых моделей строятся из calculation_model_metrics."""

    def setUp(self):
        self.src = _read(APP_PATH)

    def test_legacy_model_codes_set(self):
        self.assertIn(
            "const LEGACY_TAB_MODEL_CODES = new Set(['', 'operator', 'chat_manager', 'tez_line', 'tez_op']);",
            self.src,
        )

    def test_view_tabs_built_from_registry(self):
        start = self.src.index("const VIEW_TABS = useMemo(")
        block = self.src[start:start + 1500]
        self.assertIn("!LEGACY_TAB_MODEL_CODES.has(activeCalcModelCode)", block)
        self.assertIn("calcModelMetrics?.[activeCalcModelCode]", block)
        # Состав и порядок — реестра; подпись — общей вкладки, а чатам верификаторов — реестра
        # (в TABS их нет, фильтр по TABS их терял).
        self.assertIn("const tabByKey = new Map(TABS.map((t) => [t.key, t]));", block)
        self.assertIn("tabByKey.get(m.key) || { key: m.key, label: m.label || m.key, unit: m.unit || '' }", block)
        # Зависимости мемо включают модель и реестр.
        deps = self.src[start:self.src.index("]);", start) + 3]
        self.assertIn("activeCalcModelCode, calcModelMetrics]", deps)

    def test_op_groups_have_no_oktell_sync(self):
        # Звонки ОП — из «Касаний», чаты верификаторов — из Syntony: синхронизация с Oktell у ОП
        # ничего бы не подтянула.
        self.assertIn("const isOpSalesScreen = OP_SALARY_CALCULATOR_MODELS.has(activeCalcModelCode);", self.src)
        self.assertIn("{!isChatModel && !isTezOpContext && !isOpSalesScreen && groupHasCalls && (", self.src)

    def test_selected_tab_falls_back_to_work_time(self):
        # Пропавшая после смены модели вкладка откатывается на work_time.
        self.assertIn("VIEW_TABS.some((t) => t.key === selectedTab)", self.src)
        self.assertIn("setSelectedTab('work_time')", self.src)


class OpSalesSupervisorHoursAccessTests(unittest.TestCase):
    """«Учет часов» (sv_hours) открыт супервайзерам отдела продаж."""

    def test_sales_supervisor_allowlist_has_sv_hours(self):
        src = _read(DEPARTMENT_VIEWS_PATH)
        start = src.index("const SALES_SUPERVISOR_VIEWS = [")
        block = src[start:src.index("];", start)]
        self.assertIn("'sv_hours'", block)
        # sv_hours идёт после четвёртой позиции: SALES_HEAD_VIEWS строится из
        # slice(0, 4) + monitoring_scale + slice(4) — ранняя вставка сломала бы head-набор.
        head = re.findall(r"'([a-z_]+)'", block)
        self.assertGreaterEqual(head.index("sv_hours"), 4)


class OpSalesOperatorHoursAccessTests(unittest.TestCase):
    """«Мои часы» (hours) открыт операторам и стажёрам отдела продаж."""

    def setUp(self):
        src = _read(DEPARTMENT_VIEWS_PATH)
        start = src.index("const SALES_OPERATOR_VIEWS = [")
        self.views = re.findall(r"'([a-z_]+)'", src[start:src.index("];", start)])
        self.src = src

    def test_operator_allowlist_has_hours(self):
        self.assertIn("hours", self.views)

    def test_salary_stays_first(self):
        # firstAllowedView берёт allow[0]: раздел по умолчанию не должен съехать.
        self.assertEqual(self.views[0], "salary")

    def test_operator_and_trainee_share_the_list(self):
        block = self.src[self.src.index("    op: {"):self.src.index("    front_office: {")]
        self.assertIn("operator: SALES_OPERATOR_VIEWS,", block)
        self.assertIn("trainee: SALES_OPERATOR_VIEWS,", block)


class OpSalesSalaryCalculatorWiringTests(unittest.TestCase):
    """Калькуляторы всех четырёх направлений ОП: сами формулы проверяют
    tests/salary_{osnova,potok,verificator,yandex_reg}.test.mjs, здесь — что
    раздел до них вообще доходит."""

    def setUp(self):
        self.app = _read(APP_PATH)
        self.calculator = _read(ROOT / "src" / "components" / "salary" / "SalaryCalculatorOsnova.jsx")
        self.potok_calculator = _read(ROOT / "src" / "components" / "salary" / "SalaryCalculatorPotok.jsx")
        self.verificator_calculator = _read(ROOT / "src" / "components" / "salary" / "SalaryCalculatorVerificator.jsx")
        self.yandex_reg_calculator = _read(ROOT / "src" / "components" / "salary" / "SalaryCalculatorYandexReg.jsx")
        self.result_card = _read(ROOT / "src" / "components" / "salary" / "SalaryCalculationResult.jsx")

    def test_sales_department_has_a_calculator(self):
        # Каталог — единственный источник: из него выводятся и «готовые» отделы,
        # и допустимые значения вкладки. Без записи 'op' раздел подменяется
        # заглушкой SalaryComingSoon.
        start = self.app.index("const SALARY_CALCULATOR_CATALOG = [")
        catalog = self.app[start:self.app.index("\n];", start)]
        self.assertIn("code: 'op',", catalog)
        self.assertIn("key: 'op_osnova'", catalog)
        self.assertIn("key: 'op_potok'", catalog)
        self.assertIn(
            "const SALARY_CALCULATOR_READY_DEPARTMENT_CODES = new Set(SALARY_CALCULATOR_CATALOG.map((entry) => entry.code));",
            self.app,
        )

    def test_salary_view_loads_hours_for_own_model(self):
        # Модель оператора живёт в часах месяца. Раздел «Зарплата» их не запрашивал,
        # поэтому модель откатывалась в 'operator' и оператору ОП «Основа»
        # показывалась заглушка «калькулятор скоро» — в «Зарплату» он попадает
        # сразу при входе, минуя «Мои часы».
        self.assertIn("if (view === 'salary' && (isOpSalaryDept || isTezSalaryDept)) {", self.app)
        effect = self.app[self.app.index("if (view === 'salary' && (isOpSalaryDept || isTezSalaryDept)) {"):]
        self.assertIn("fetchHoursData();", effect[:400])
        # Флаги отдела обязаны быть в зависимостях: иначе эффект не перезапустится,
        # когда список отделов доедет и isOpSalaryDept станет true.
        deps = effect[:effect.index("useEffect(", 1)] if "useEffect(" in effect[1:] else effect[:3000]
        # Без закрывающей скобки: в конец массива дописывают и другие
        # зависимости (profileHidesOperatorBlocks). Важно, что флаги ЕСТЬ.
        self.assertIn("view, isOpSalaryDept, isTezSalaryDept", deps)

    def test_unknown_model_does_not_fall_back_to_the_stub(self):
        # Пока часы не загрузились, модель неизвестна — подменять раздел заглушкой
        # нельзя, иначе оператор видит «скоро» на каждом входе.
        self.assertIn("const isOwnCalculationModelKnown = Boolean(ownHoursRow);", self.app)
        gate = self.app[self.app.index("const showOpCalculator = isOpSalaryDept"):]
        gate = gate[:gate.index(";") + 1]
        self.assertIn("!isOwnCalculationModelKnown", gate)
        self.assertIn("isOwnOpModelSupported", gate)

    def test_own_hours_are_prefilled_without_visiting_hours_section(self):
        self.assertIn("const opAutoPrefillKeyRef = useRef('');", self.app)
        effect = self.app[self.app.index("const opAutoPrefillKeyRef = useRef('');"):]
        effect = effect[:effect.index("}, [view, showOpCalculator")]
        # Один раз на месяц — иначе перезапрос часов затирал бы введённое руками.
        self.assertIn("if (opAutoPrefillKeyRef.current === prefillKey) return;", effect)
        self.assertIn("setOpCalculatorPrefillNonce", effect)
        for field in ("hoursNorm:", "hoursWorked:", "quality:", "fines:", "bonuses:"):
            self.assertIn(field, effect)

    def test_only_supported_models_get_a_calculator(self):
        # Гейт остаётся: оператор с моделью вне набора (перевод в другой отдел
        # посреди месяца) видит заглушку, а не чужую формулу.
        self.assertIn("const showOpCalculator = isOpSalaryDept", self.app)
        self.assertIn("(isOpSalaryDept && !showOpCalculator)", self.app)

    def test_operator_sees_his_own_model_without_tabs(self):
        # Вкладку модели оператор не выбирает: в своей зарплате ошибиться нельзя.
        self.assertIn("const opSalaryModel = (isOwnSalaryOperator && isOwnOpModelSupported)", self.app)
        self.assertIn("? ownCalculationModelCode", self.app)
        self.assertIn(
            "&& !(activeSalaryDeptCode === 'op' && isOwnSalaryOperator && isOwnOpModelSupported);",
            self.app,
        )
        # Коды моделей переживают нормализацию сохранённой вкладки: набор типов
        # выводится из каталога, где обе модели ОП присутствуют.
        self.assertIn(
            "const SALARY_CALCULATOR_TYPES = new Set(\n    SALARY_CALCULATOR_CATALOG.flatMap((entry) => entry.models.map((model) => model.key))\n);",
            self.app,
        )

    def test_potok_calculator_is_wired(self):
        self.assertIn("import('./components/salary/SalaryCalculatorPotok')", self.app)
        self.assertIn("activeSalaryModel === 'op_potok' ? (", self.app)
        self.assertIn("salaryResult.model === 'op_potok'", self.result_card)
        self.assertIn("PotokCalculationResult", self.result_card)
        # Оба потока продаж, оклад на полную занятость и обе удерживаемые суммы должны вводиться.
        for state in ("setChurnSales", "setFocusSales", "setFullTimeOklad", "setFines", "setWithholding", "setIsNewbie"):
            self.assertIn(state, self.potok_calculator)

    def test_hours_section_knows_potok_model(self):
        self.assertIn("const isPotokModel = !hasMixedCalculationModels && calculationModelCode === 'op_potok';", self.app)
        self.assertIn("const isOpSalesModel = isOsnovaModel || isPotokModel || isVerificatorModel || isYandexRegModel;", self.app)
        self.assertIn("Открыть калькулятор «Поток»", self.app)
        # Превью считает оклад «Потока» от нормы 1 FTE своего месяца, как сам калькулятор
        # (IC-6): без неё 168-часовой месяц дал бы полной ставке 143 182 ₸ вместо 150 000.
        self.assertIn("normHoursFte: opFteNormHoursForMonth(selectedMonth),", self.app)
        self.assertNotIn("часы × 700 ₸", self.app)
        # Переход из часов работает для обеих моделей ОП одной веткой.
        handler = self.app[self.app.index("const openSalaryCalculatorWithHours = () => {"):]
        self.assertIn("if (isOpSalesModel) {", handler[:4000])

    def test_hours_button_opens_op_calculator_before_generic_branches(self):
        # Ветка моделей ОП обязана стоять раньше isTezModel и общей: иначе оператор
        # «Основы»/«Потока» молча уезжает в калькулятор СЗоВ.
        handler = self.app[self.app.index("const openSalaryCalculatorWithHours = () => {"):]
        handler = handler[:handler.index("const estimatedSalaryHint")] if "const estimatedSalaryHint" in handler else handler[:8000]
        osnova_at = handler.index("if (isOpSalesModel) {")
        self.assertLess(osnova_at, handler.index("if (isTezModel) {"))
        self.assertLess(osnova_at, handler.index("if (isChatModel) {"))
        self.assertIn("setOpCalculatorPrefillNonce", handler)

    def test_result_card_dispatches_osnova_model(self):
        self.assertIn("salaryResult.model === 'op_osnova'", self.result_card)
        self.assertIn("OsnovaCalculationResult", self.result_card)

    def test_calculator_is_lazy_and_month_aware(self):
        self.assertIn("import('./components/salary/SalaryCalculatorOsnova')", self.app)
        # Норма на 1 FTE зависит от месяца (176/168/160) — месяц обязан доезжать.
        self.assertIn("month={selectedMonth}", self.app)
        self.assertIn("opFteNormHoursForMonth(month)", self.calculator)

    def test_calculator_inputs_cover_every_formula_argument(self):
        for state in (
            "setHoursWorked", "setHoursNorm", "setDeals", "setPlanPerFte",
            "setNormHoursFte", "setNightShift", "setIsNewbie", "setQuality",
            "setFines", "setBonuses",
        ):
            self.assertIn(state, self.calculator)

    def test_verificator_calculator_is_wired(self):
        self.assertIn("import('./components/salary/SalaryCalculatorVerificator')", self.app)
        self.assertIn("activeSalaryModel === 'op_verificator' ? (", self.app)
        self.assertIn("salaryResult.model === 'op_verificator'", self.result_card)
        self.assertIn("VerificatorCalculationResult", self.result_card)
        # Продажи, качество, «чаты в час» (третья шкала баллов) и ОБЕ колонки
        # штрафов из файла заказчика.
        for state in (
            "setSales",
            "setQuality",
            "setChatsPerHour",
            "setPromoFines",
            "setFines",
            "setHourlyRate",
            "setIsNewbie",
            "setNightShift",
        ):
            self.assertIn(state, self.verificator_calculator)

    def test_yandex_reg_calculator_is_wired(self):
        self.assertIn("import('./components/salary/SalaryCalculatorYandexReg')", self.app)
        self.assertIn("activeSalaryModel === 'op_yandex_reg' ? (", self.app)
        self.assertIn("salaryResult.model === 'op_yandex_reg'", self.result_card)
        self.assertIn("YandexRegCalculationResult", self.result_card)
        # SALES-2: заявки и успешно закрытые — свои, те же успешки идут в бонус.
        for state in ("setRequests", "setSuccesses", "setTargetConversion", "setQuality", "setFines"):
            self.assertIn(state, self.yandex_reg_calculator)
        for state in ("setGroupRequests", "setGroupSuccesses", "setDeals"):
            self.assertNotIn(state, self.yandex_reg_calculator)

    def test_hours_section_knows_the_two_new_models(self):
        self.assertIn(
            "const isVerificatorModel = !hasMixedCalculationModels && calculationModelCode === 'op_verificator';",
            self.app,
        )
        self.assertIn(
            "const isYandexRegModel = !hasMixedCalculationModels && calculationModelCode === 'op_yandex_reg';",
            self.app,
        )
        # Кнопка перехода из часов работает по общей ветке ОП — модель обязана в неё попасть.
        self.assertIn(
            "const isOpSalesModel = isOsnovaModel || isPotokModel || isVerificatorModel || isYandexRegModel;",
            self.app,
        )
        self.assertIn("Открыть калькулятор «Верификатор»", self.app)
        self.assertIn("Открыть калькулятор «Яндекс Регистрация»", self.app)

    def test_all_four_sales_directions_have_a_calculator(self):
        # Заглушка «калькулятор скоро» больше не должна доставаться ни одному
        # направлению отдела продаж.
        self.assertIn(
            "const OP_SALARY_CALCULATOR_MODELS = new Set(['op_osnova', 'op_potok', 'op_verificator', 'op_yandex_reg']);",
            self.app,
        )
        start = self.app.index("const SALARY_CALCULATOR_CATALOG = [")
        catalog = self.app[start:self.app.index("\n];", start)]
        for key in ("op_osnova", "op_potok", "op_verificator", "op_yandex_reg"):
            self.assertIn(f"key: '{key}'", catalog)
        # Каждая модель ОП из реестра БЭКА умеет считать зарплату.
        self.assertEqual(
            set(OP_SALES_MODEL_CODES),
            {"op_osnova", "op_potok", "op_verificator", "op_yandex_reg"},
        )


class OpSalesDirectionsEditorTests(unittest.TestCase):
    """Редактор направлений (шкала мониторинга) знает коды моделей ОП —
    иначе normalizeCalculationModelCode сбрасывал бы их в operator при сохранении."""

    def test_monitoring_scale_has_op_sales_models(self):
        src = _read(MONITORING_SCALE_PATH)
        for code in OP_SALES_MODEL_CODES:
            self.assertIn(f"code: '{code}'", src)


if __name__ == "__main__":
    unittest.main()
