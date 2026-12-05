# -*- coding: utf-8 -*-
"""Выгрузки «Активации водителей» в Excel (владелец, 30.11.2026: «нету выгрузки в excel, тоже нужно добавить» — на вопрос
«какая» — «обе»): детализация звонков за период и водители базы месяца (dial_list/activation_export.py). Без базы:
строки, книги, итоги операторов, ручка. Настоящий SQL и запрос журнала — test_dial_list_activation_postgres.py
(test_activation_exports_calls_with_three_tabs_and_drivers_of_the_base). Люди и номера выдуманы."""
import io
import os
import sys
import unittest
from datetime import date, datetime, timedelta, timezone

from openpyxl import load_workbook

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dial_list import activation_export as AE  # noqa: E402
from dial_list import routes as dial_routes  # noqa: E402
from dial_list import service as S  # noqa: E402

GROUPS = [{"key": "trips", "name": "Поездки", "required": True},
          {"key": "provider", "name": "Провайдер ЭДО", "required": True},
          {"key": "promo", "name": "Акции", "required": True}]
T0 = datetime(2026, 11, 30, 6, 0, tzinfo=timezone.utc)          # 11:00 по Алматы
ID1 = '0f1e2d3c4b5a69788796a5b4c3d2e1f0'
IIN = '950101300120'


def row(**over):
    """Строка CALLS_SQL: разговор 40 с, итоги трёх вкладок, успешки нет."""
    base = dict(requested_at=T0, operator_id=530, operator_name='Ашимова Айгерим', internal_number='0911',
                state='finished', disposition='ANSWER', billsec=40, cancelled=False, auto_hangup='',
                talk_detected=True, ring_timeout_at=None, api_error='', auto=True, full_name='Тестов Тест',
                phone_norm='77001110001', driver_id=ID1, iin=IIN, park_name='Jana (Алматы)', outcome_name='Отказ',
                subtype_name='Дорого', due_kind='', due_at=None, comment='=перезвонить', is_success=False,
                is_sapar=False, extra={'provider': ['Подумает', 'Через неделю'], 'promo': ['Рассказали', None],
                                       'old_tab': ['Удалённая вкладка', None]},
                lead_id='11111111-1111-1111-1111-111111111111')
    base.update(over)
    return tuple(base.values())


def call(**over):
    return AE.call_from_row(row(**over), GROUPS)


class CallRowTests(unittest.TestCase):
    def test_answered_call_with_three_tabs(self):
        c = call()
        self.assertEqual((c['result'], c['talk_sec'], c['talked'], c['mode']), ('answered', 40, True, 'автообзвон'))
        self.assertEqual(c['tabs'], {'tab:trips': 'Отказ · Дорого', 'tab:provider': 'Подумает · Через неделю',
                                     'tab:promo': 'Рассказали'})
        self.assertEqual(c['at'], datetime(2026, 11, 30, 11, 0))
        self.assertEqual(c['phone'], S.mask_phone('77001110001'))
        self.assertNotIn('77001110001', c['phone'])
        self.assertEqual((c['driver_id'], c['iin'], c['park'], c['note']), (ID1, IIN, 'Jana (Алматы)', ''))

    def test_main_tab_only_from_the_attempt_and_unknown_tabs_dropped(self):
        c = call(extra={'trips': ['Чужой главный', None], 'promo': ['Рассказали', None]})
        self.assertEqual(c['tabs'], {'tab:trips': 'Отказ · Дорого', 'tab:promo': 'Рассказали'})
        # Вкладок у отдела нет — одна колонка «Итог оператора».
        plain = AE.call_from_row(row(extra=None), [])
        self.assertEqual(plain['tabs'], {'tab:': 'Отказ · Дорого'})
        self.assertEqual([k for k, _t, _w in AE.tab_columns([])], ['tab:'])

    def test_short_talk_no_answer_and_due(self):
        self.assertEqual(call(billsec=7)['note'], AE.SHORT_TALK_NOTE)
        self.assertFalse(call(billsec=7)['talked'])
        missed = call(disposition='NOANSWER', billsec=0, outcome_name=None, subtype_name=None, extra=None,
                      ring_timeout_at=T0, auto=False)
        self.assertEqual((missed['result'], missed['mode'], missed['talk_sec']), ('no_answer', 'вручную', 0))
        self.assertEqual(missed['tabs'], {'tab:trips': ''})
        self.assertIn('водитель не взял трубку', missed['note'])
        due = call(due_kind=S.DUE_CALLBACK, due_at=T0 + timedelta(days=1))
        self.assertEqual(due['due_at'], datetime(2026, 12, 1, 11, 0))
        # Срок без вида итога (итог сменили на итог без даты) не показываем.
        self.assertIsNone(call(due_kind='', due_at=T0)['due_at'])
        cancelled = call(cancelled=True)
        self.assertEqual((cancelled['result'], cancelled['note']), ('cancelled', 'попытка не засчитана'))


def _rows(stream, title):
    stream.seek(0)
    sheet = load_workbook(stream)[title]
    values = [[cell.value for cell in r] for r in sheet.iter_rows()]
    return values[0], [dict(zip(values[0], v)) for v in values[1:]]


class CallsBookTests(unittest.TestCase):
    def _book(self, calls, patch=None):
        return AE.build_calls_workbook(iter(calls), groups=GROUPS, department='Активация водителей',
                                       day_from=date(2026, 11, 1), day_to=date(2026, 11, 30),
                                       generated_by='Руководитель СЗоВ', text_warning_patch=patch)

    def test_sheets_columns_and_cells(self):
        stream, written = self._book([call(), call(is_success=True, is_sapar=True, due_kind=S.DUE_ONLINE,
                                                   due_at=T0 + timedelta(days=2))])
        self.assertEqual(written, 2)
        self.assertEqual(load_workbook(stream).sheetnames, ['Звонки', 'Операторы', 'Контекст'])
        head, rows = _rows(stream, 'Звонки')
        self.assertEqual(head[11:14], ['Итог «Поездки»', 'Итог «Провайдер ЭДО»', 'Итог «Акции»'])
        first, second = rows
        self.assertEqual((first['Линия'], first['ID водителя'], first['ИИН']), ('0911', ID1, IIN))
        # Комментарий с «=» — строкой, не формулой.
        self.assertEqual(first['Комментарий оператора'], '=перезвонить')
        self.assertEqual(first['Разговор'], timedelta(seconds=40))
        self.assertEqual((first['Успешка за поездки'], second['Успешка за поездки'], second['Успешка за Sapar']),
                         (None, 'да', 'да'))
        self.assertEqual(second['Срок'], datetime(2026, 12, 2, 11, 0))
        self.assertEqual(first['Результат'], 'Дозвонились')

    def test_operators_follow_the_analytics_rules(self):
        lead_a, lead_b, lead_c = '1' * 32, '2' * 32, '3' * 32
        calls = [
            call(lead_id=lead_a, due_kind=S.DUE_ONLINE, due_at=T0, is_success=True),
            call(lead_id=lead_a, billsec=5),                                   # тот же водитель, короткий
            call(lead_id=lead_b, disposition='NOANSWER', billsec=0, auto=False),
            call(lead_id=lead_b, cancelled=True),                              # отменён — не звонок
            call(operator_id=531, operator_name='Второй оператор', lead_id=lead_a, due_kind=S.DUE_CALLBACK,
                 due_at=T0, is_sapar=True),
            call(operator_id=531, operator_name='Второй оператор', lead_id=lead_c, state='failed',
                 disposition='', billsec=0, api_error='Binotel: error 105'),
        ]
        stream, written = self._book(calls)
        self.assertEqual(written, 6)
        head, rows = _rows(stream, 'Операторы')
        by = {r['Оператор']: r for r in rows}
        first = by['Ашимова Айгерим']
        self.assertEqual([first[h] for h in head[1:5]], [3, 2, 2, 1])   # звонков, авто, водителей, поговорили
        self.assertEqual([first[h] for h in head[6:13]], [1, 0, 1, 0, 1.0, 1, 0])
        second = by['Второй оператор']
        self.assertEqual([second[h] for h in head[1:5]], [2, 2, 2, 1])
        self.assertEqual([second[h] for h in head[6:13]], [0, 1, 0, 1, 0.0, 0, 1])
        total = by['Итого']
        # Водители — разные по всему файлу: у первого a и b, у второго a и c — три водителя, поговорили с одним (a).
        self.assertEqual([total[h] for h in head[1:5]], [5, 4, 3, 1])
        self.assertEqual([total[h] for h in head[6:13]], [1, 1, 1, 1, 1.0, 1, 1])
        self.assertEqual(rows[-1]['Оператор'], 'Итого')

    def test_text_columns_and_context(self):
        seen = {}

        def patch(stream, sqref, sheet_path):
            seen.update(sqref=sqref, sheet_path=sheet_path)
            return stream

        stream, _written = self._book([call(), call()], patch=patch)
        # Линия (C), ID (F), ИИН (G) — текстом, уголок гасится у строк 2…3.
        self.assertEqual(seen, {'sqref': 'C2:C3 F2:F3 G2:G3', 'sheet_path': 'xl/worksheets/sheet1.xml'})
        _head, rows = _rows(stream, 'Контекст')
        text = ' '.join(str(v) for r in rows for v in r.values() if v is not None)
        self.assertIn('«Поездки», «Провайдер ЭДО», «Акции»', text)
        self.assertIn('01.11.2026 — 30.11.2026', text)
        self.assertIn('Руководитель СЗоВ', text)

        def broken(stream, sqref, sheet_path):
            raise RuntimeError('сломался')

        stream, written = self._book([call()], patch=broken)
        self.assertEqual(written, 1)
        self.assertEqual(load_workbook(stream).sheetnames, ['Звонки', 'Операторы', 'Контекст'])

    def test_no_full_phone_anywhere(self):
        stream, _written = self._book([call(), call(phone_norm='77009998877')])
        stream.seek(0)
        book = load_workbook(stream)
        text = ' '.join(str(c.value) for sh in book.worksheets for r in sh.iter_rows() for c in r if c.value is not None)
        for phone in ('77001110001', '77009998877', '7001110001', '9998877'):
            self.assertNotIn(phone, text)


def raw(**over):
    """Строка журнала по именам (service._JOURNAL_COLUMNS) — то, что читает выгрузка базы."""
    base = {name: None for name in S.DialListService._JOURNAL_COLUMN_NAMES}
    base.update(id='11111111-1111-1111-1111-111111111111', full_name='Тестов Тест', driver_id=ID1, iin=IIN,
                phone_norm='77001110001', park_name='Jana (Алматы)', city='Алматы', first_file='Новички.xlsx',
                stage='followup', trips_total=34, signed_at=None, edm_provider='Бумажный документооборот',
                edm_source='card', sapar_at=None, last_call_at=T0, last_call_state='finished',
                last_disposition='ANSWER', last_billsec=40, last_auto_hangup='', last_talk_detected=True,
                last_cancelled=False, last_call_operator_name='Ашимова Айгерим', due_kind='online',
                owner_call_at=T0 + timedelta(days=1), owner_operator_name='Ашимова Айгерим',
                promised_online_at=T0 + timedelta(hours=23), success_attempt_id=None,
                success_operator_name='Был бы', sapar_attempt_id=None, sapar_operator_name='Был бы',
                open_operator_name='')
    base.update(over)
    return base


EXTRAS = {"calls": 3, "talks": 1, "tabs": {'tab:trips': 'Обещал выйти', 'tab:promo': 'Рассказали'},
          "comment": 'Выйдет завтра'}


class DriverRowTests(unittest.TestCase):
    def test_driver_from_the_journal_row(self):
        d = AE.driver_from_raw(raw(), EXTRAS, GROUPS)
        self.assertEqual((d['stage'], d['provider'], d['trips'], d['last_result']),
                         ('Обещал ездить — дожать', 'Бумажный', 34, 'Дозвонились'))
        self.assertEqual((d['due_kind'], d['due_owner'], d['due_at']),
                         ('дожать', 'Ашимова Айгерим', datetime(2026, 12, 1, 11, 0)))
        # Успешек нет — имён нет, даже если в строке осталось чьё-то имя.
        self.assertEqual((d['success_operator'], d['sapar_operator']), ('', ''))
        self.assertEqual((d['calls'], d['talks'], d['comment']), (3, 1, 'Выйдет завтра'))
        self.assertNotIn('77001110001', d['phone'])

    def test_goal_sapar_no_due_and_never_called(self):
        d = AE.driver_from_raw(raw(stage='signed', signed_at=T0, sapar_at=T0, success_attempt_id='a',
                                   success_operator_name='Ашимова Айгерим', sapar_attempt_id='a',
                                   sapar_operator_name='Второй оператор', due_kind='', edm_provider='Sapar'),
                               EXTRAS, GROUPS)
        self.assertEqual((d['stage'], d['reached_at'], d['provider']),
                         ('Добрал поездки', datetime(2026, 11, 30, 11, 0), 'Sapar'))
        self.assertEqual((d['success_operator'], d['sapar_operator']), ('Ашимова Айгерим', 'Второй оператор'))
        self.assertEqual((d['due_at'], d['due_kind'], d['due_owner']), (None, '', ''))
        fresh = AE.driver_from_raw(raw(stage='queue', last_call_at=None, edm_provider='', edm_source='none',
                                       last_call_operator_name=None), None, GROUPS)
        self.assertEqual((fresh['stage'], fresh['last_result'], fresh['provider'], fresh['calls'], fresh['tabs']),
                         ('В очереди', '', 'нет', 0, {}))

    def test_base_book(self):
        seen = {}

        def patch(stream, sqref, sheet_path):
            seen['sqref'] = sqref
            return stream

        drivers = [AE.driver_from_raw(raw(), EXTRAS, GROUPS), AE.driver_from_raw(raw(stage='queue'), None, GROUPS)]
        stream, written = AE.build_base_workbook(iter(drivers), groups=GROUPS, department='Активация водителей',
                                                 period=date(2026, 11, 1), goal=50, generated_by='Руководитель',
                                                 text_warning_patch=patch)
        self.assertEqual(written, 2)
        self.assertEqual(load_workbook(stream).sheetnames, ['Водители', 'Контекст'])
        head, rows = _rows(stream, 'Водители')
        self.assertIn('Итог «Провайдер ЭДО»', head)
        first = rows[0]
        self.assertEqual((first['Итог «Поездки»'], first['Итог «Провайдер ЭДО»'], first['Итог «Акции»']),
                         ('Обещал выйти', None, 'Рассказали'))
        self.assertEqual((first['Звонков'], first['Поездок'], first['Что по сроку']), (3, 34, 'дожать'))
        self.assertEqual(seen['sqref'], 'B2:B3 C2:C3')
        _head, ctx = _rows(stream, 'Контекст')
        text = ' '.join(str(v) for r in ctx for v in r.values() if v is not None)
        self.assertIn('Ноябрь 2026', text)
        self.assertIn('Цель по поездкам', text)

    def test_provider_campaign_titles_name_the_switch_not_trips(self):
        """Обзвон «провайдер» (05.12.2026): главная успешка — переход на целевого провайдера; у «поездок» — как было."""
        from dial_list import activation as A
        check = A.CheckSpec('provider', 50, 'Sapar')
        drivers = [AE.driver_from_raw(raw(), EXTRAS, GROUPS)]
        stream, _ = AE.build_base_workbook(iter(drivers), groups=GROUPS, department='Провайдер', period=date(2026, 12, 1),
                                           goal=50, check=check)
        head, _rows_ = _rows(stream, 'Водители')
        self.assertIn('Перешёл на Sapar', head)
        self.assertIn('Успешка за переход на Sapar', head)
        self.assertNotIn('Успешка за поездки', head)
        self.assertNotIn('Добрал цель', head)
        _head, ctx = _rows(stream, 'Контекст')
        text = ' '.join(str(v) for r in ctx for v in r.values() if v is not None)
        self.assertIn('Провайдер ЭДО · Sapar', text)
        self.assertNotIn('Цель по поездкам', text)
        calls_stream, _ = AE.build_calls_workbook(iter([call()]), groups=GROUPS, department='Провайдер',
                                                  day_from=date(2026, 12, 1), day_to=date(2026, 12, 5), check=check)
        calls_head, _ = _rows(calls_stream, 'Звонки')
        self.assertIn('Успешка за переход на Sapar', calls_head)
        # «Поездки» — подписи прежние.
        trips_stream, _ = AE.build_calls_workbook(iter([call()]), groups=GROUPS, department='Активация',
                                                  day_from=date(2026, 12, 1), day_to=date(2026, 12, 5),
                                                  check=A.CheckSpec('trips', 50, 'Sapar'))
        self.assertIn('Успешка за поездки', _rows(trips_stream, 'Звонки')[0])

    def test_file_names(self):
        self.assertEqual(AE.base_filename(date(2026, 11, 1)), 'Активация — водители базы Ноябрь 2026.xlsx')
        self.assertEqual(AE.calls_filename(date(2026, 11, 1), date(2026, 11, 30)),
                         'Активация — детализация звонков 01.11.2026 — 30.11.2026.xlsx')
        self.assertEqual([AE.month_label(date(2026, m, 1)) for m in (1, 12)], ['Январь 2026', 'Декабрь 2026'])

    def test_sql_skips_test_numbers_and_reads_tabs(self):
        from test_numbers import keys as test_keys
        self.assertIn(test_keys.DIAL_LIST_LEAD_NOT_TEST_SQL, AE.CALLS_SQL)
        self.assertIn('dial_list_attempt_outcomes', AE.CALLS_SQL)
        self.assertIn('l.success_attempt_id = t.id', AE.CALLS_SQL)
        self.assertIn('l.sapar_attempt_id = t.id', AE.CALLS_SQL)
        export = __import__('inspect').getsource(S.DialListService.activation_base_export)
        self.assertIn('test_keys.DIAL_LIST_LEAD_NOT_TEST_SQL', export)
        self.assertIn('month_base.in_month_base_sql("l")', export)


class RealPatchTests(unittest.TestCase):
    """Настоящий помощник монолита гасит уголок «Число сохранено как текст» у ID, ИИН и линии — и книга открывается."""

    def test_real_patch_lands_in_both_books(self):
        import ast
        from zipfile import ZIP_DEFLATED, ZipFile
        from tests import source_cache
        node = next(n for n in source_cache.tree(source_cache.monolith_flat_path()).body
                    if isinstance(n, ast.FunctionDef) and n.name == '_excel_suppress_number_as_text_warning')
        namespace = {}
        exec(compile(ast.Module(body=[node], type_ignores=[]), 'bot', 'exec'),
             {'BytesIO': io.BytesIO, 'ZipFile': ZipFile, 'ZIP_DEFLATED': ZIP_DEFLATED}, namespace)
        patch = namespace['_excel_suppress_number_as_text_warning']
        stream, _ = AE.build_calls_workbook(iter([call()]), groups=GROUPS, department='Активация водителей',
                                           day_from=date(2026, 11, 30), day_to=date(2026, 11, 30),
                                           text_warning_patch=patch)
        xml = ZipFile(stream).read('xl/worksheets/sheet1.xml').decode('utf-8')
        self.assertIn('<ignoredError sqref="C2:C2 F2:F2 G2:G2" numberStoredAsText="1"/>', xml)
        stream.seek(0)
        self.assertEqual(load_workbook(stream).sheetnames[0], 'Звонки')
        stream, _ = AE.build_base_workbook(iter([AE.driver_from_raw(raw(), EXTRAS, GROUPS)]), groups=GROUPS,
                                           department='Активация водителей', period=date(2026, 11, 1), goal=50,
                                           text_warning_patch=patch)
        xml = ZipFile(stream).read('xl/worksheets/sheet1.xml').decode('utf-8')
        self.assertIn('<ignoredError sqref="B2:B2 C2:C2" numberStoredAsText="1"/>', xml)
        stream.seek(0)
        self.assertEqual(load_workbook(stream).sheetnames[0], 'Водители')


# ── ручка ───────────────────────────────────────────────────────────────────
ACT, RCC, SZOV = 2100, 1954, 1


class _Svc:
    def __init__(self, written=2):
        self.seen = []
        self.written = written

    def manager_scope(self, is_admin, heads, login=None, supervisor_department_code=None):
        if is_admin or SZOV in heads:
            return None
        return [d for d in heads if d == ACT]

    def report_groups(self, heads):
        return []

    def activation_base_export(self, department_id, period=None, generated_by='', text_warning_patch=None):
        self.seen.append((department_id, period, generated_by, text_warning_patch))
        period = period or date(2026, 11, 1)
        if not self.written:
            return None, 0, period
        drivers = [AE.driver_from_raw(raw(), EXTRAS, GROUPS)] * self.written
        stream, written = AE.build_base_workbook(iter(drivers), groups=GROUPS, department='Активация водителей',
                                                 period=period, goal=50)
        return stream, written, period

    def __getattr__(self, name):
        def touched(*args, **kwargs):
            self.seen.append(('touched', name))
            return {}
        return touched


def _client(svc, role='admin', heads=(), warning=None):
    import flask
    requester = (5, 111, 'Руководителева Раиса', role, None, None, None, 'login5')
    bp = dial_routes.build_dial_list_blueprint(
        db=None, require_api_key=lambda fn: fn, build_cors_preflight_response=lambda: ('', 204),
        resolve_requester=lambda: (5, requester, None), is_admin_role=lambda r: r in ('admin', 'super_admin'),
        is_super_admin_role=lambda r: r == 'super_admin', headed_department_ids=lambda rid: list(heads),
        excel_text_warning=warning, service=svc)
    app = flask.Flask(f'dial_list_activation_export_{role}_{"_".join(map(str, heads))}')
    app.register_blueprint(bp)
    return app.test_client()


class RouteTests(unittest.TestCase):
    URL = f'/api/dial_list/departments/{ACT}/leads/export'

    def test_file_of_the_month_with_requester_and_helper(self):
        svc = _Svc()
        helper = object()
        resp = _client(svc, warning=helper).get(self.URL + '?period=2026-11')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.mimetype, dial_routes.XLSX_MIME)
        self.assertIn('attachment', resp.headers['Content-Disposition'])
        self.assertEqual(svc.seen, [(ACT, date(2026, 11, 1), 'Руководителева Раиса', helper)])
        self.assertEqual(load_workbook(io.BytesIO(resp.data)).sheetnames, ['Водители', 'Контекст'])
        # Без месяца — обзваниваемый (решает сервис).
        _client(svc).get(self.URL)
        self.assertIsNone(svc.seen[-1][1])

    def test_empty_base_bad_month_and_strangers(self):
        resp = _client(_Svc(written=0)).get(self.URL)
        self.assertEqual((resp.status_code, resp.get_json()), (404, {"error": AE.BASE_EMPTY,
                                                                     "code": "DIAL_LIST_BASE_EXPORT_EMPTY"}))
        svc = _Svc()
        self.assertEqual(_client(svc).get(self.URL + '?period=ноябрь').status_code, 400)
        for role, heads in (('operator', []), ('sv', [])):
            self.assertEqual(_client(svc, role=role, heads=heads).get(self.URL).status_code, 403)
        self.assertEqual(svc.seen, [])
        # Глава своего отдела — да.
        self.assertEqual(_client(svc, role='sv', heads=[ACT]).get(self.URL).status_code, 200)


if __name__ == '__main__':
    unittest.main()
