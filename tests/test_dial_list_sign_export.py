# -*- coding: utf-8 -*-
"""«Детальный отчёт по подписанию» в Excel из «Аналитики» удалённого КЦ (владелец, 11.12.2026: «под аналитикой
подписания нужно добавить скачивание детального отчёта по подписанию»; dial_list/sign_export.py). Без базы: строка
водителя (статус как строки блока «Документы», документы Sapar, успешка, последний звонок), книга (листы, колонки,
итоги, колонка «В отчёте по городам», уголок «Число сохранено как текст»), ручка (файл, пусто, чужие, не тот раздел).
Настоящий SQL — test_dial_list_sign_export_postgres.py. Люди и номера выдуманы."""
import io
import os
import sys
import unittest
from datetime import date, datetime, timedelta, timezone

from openpyxl import load_workbook

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dial_list import routes as dial_routes  # noqa: E402
from dial_list import service as S  # noqa: E402
from dial_list import sign_export as SE  # noqa: E402
from dial_list import signing  # noqa: E402

T0 = datetime(2026, 12, 5, 6, 0, tzinfo=timezone.utc)          # 11:00 по Алматы
IIN = '950101300120'
ID1 = '0f1e2d3c4b5a69788796a5b4c3d2e1f0'
DOCS_SIGNED = [{"id": 11, "status": "Подписано", "group": "signed"},
               {"id": 12, "status": "Подписано", "group": "signed"},
               {"id": 13, "status": "НаПодписанииУЯндекса", "group": "processing"}]


def row(**over):
    """Строка запроса sign_export.export_sql: подписал после звонка оператора, документы у Яндекса досписываются."""
    base = dict(lead_id='11111111-1111-1111-1111-111111111111', full_name='Тестов Тест', iin=IIN, driver_ids=ID1,
                phone_norm='77055550001', city='Алматы', sign_status='processing', sign_docs=DOCS_SIGNED,
                sign_checked_at=T0 + timedelta(minutes=20), signed_at=T0, success_attempt_id='a-1',
                success_operator_name='Ашимова Айгерим', success_resolved_at=T0, created_at=T0 - timedelta(days=4),
                calls=3, talks=1, last_call_at=T0 - timedelta(minutes=5), last_state='finished', last_disposition='ANSWER',
                last_billsec=40, last_auto_hangup='', last_talk_detected=True, last_cancelled=False,
                last_operator='Ашимова Айгерим', outcome_name='Согласен', subtype_name='Подпишет сегодня',
                comment='=перезвонить', stage='signed', first_file='Список Sapar.xlsx', note='', in_roster=True)
    base.update(over)
    return tuple(base.values())


def unsigned(**over):
    values = dict(sign_status='unsigned', signed_at=None, success_attempt_id=None, success_operator_name=None,
                  success_resolved_at=None, stage='waiting',
                  sign_docs=[{"status": "Подписано"}, {"status": "НаПодписанииУВодителя"}])
    values.update(over)
    return row(**values)


def driver(r=None, **kw):
    return SE.driver_from_row(r or row(), **kw)


class DriverRowTests(unittest.TestCase):
    def test_signed_after_the_call(self):
        d = driver()
        self.assertEqual((d['card'], d['status']), (signing.SIGNED, 'Подписал'))
        self.assertEqual(d['documents'], '3 документа: подписан ×2 · на подписании у Яндекса')
        self.assertEqual((d['signed_at'], d['success']), (datetime(2026, 12, 5, 11, 0), 'Ашимова Айгерим'))
        self.assertEqual((d['calls'], d['talks'], d['last_result'], d['last_operator']),
                         (3, 1, 'Дозвонились', 'Ашимова Айгерим'))
        self.assertEqual((d['outcome'], d['comment'], d['stage']),
                         ('Согласен · Подпишет сегодня', '=перезвонить', 'Подписал документы'))
        self.assertEqual((d['iin'], d['driver_ids'], d['city'], d['file']), (IIN, ID1, 'Алматы', 'Список Sapar.xlsx'))
        # Номер — только хвост, как в журнале.
        self.assertEqual(d['phone'], S.mask_phone('77055550001'))
        self.assertNotIn('77055550001', d['phone'])
        self.assertTrue(d['in_report'])

    def test_card_rows_group_like_the_documents_block(self):
        cases = [
            (dict(), signing.SIGNED, 'Подписал'),
            (dict(sign_status='processing', signed_at=None), signing.PROCESSING, 'На проверке у Яндекса'),
            (dict(sign_status='unsigned', signed_at=None), signing.UNSIGNED, 'Не подписал'),
            # Не сформированы и отклонены — блок считает их «Не подписали».
            (dict(sign_status='not_formed', signed_at=None), signing.UNSIGNED, 'Не подписал'),
            (dict(sign_status='rejected', signed_at=None), signing.UNSIGNED, 'Не подписал'),
            (dict(sign_status='expired', signed_at=None), signing.EXPIRED, 'Срок подписания истёк'),
            (dict(sign_status='no_docs', signed_at=None, sign_docs=[]), signing.NO_DOCS, 'Документы не поступили'),
            (dict(sign_status='', signed_at=None, sign_docs=[]), signing.NOT_CHECKED, 'Ещё не проверяли'),
            (dict(iin='', sign_status='', signed_at=None, sign_docs=[]), signing.NO_IIN, 'Нет ИИН'),
            # Подписал — главнее статуса Sapar (и ИИН здесь уже не важен).
            (dict(sign_status='expired'), signing.SIGNED, 'Подписал'),
        ]
        for over, key, label in cases:
            with self.subTest(over=over):
                d = driver(row(**over))
                self.assertEqual((d['card'], d['status']), (key, label))
        self.assertEqual({k for k, _label in SE.CARD_ROWS},
                         {signing.SIGNED, signing.PROCESSING, signing.UNSIGNED, signing.EXPIRED, signing.NO_DOCS,
                          signing.NOT_CHECKED, signing.NO_IIN})

    def test_documents_text(self):
        self.assertEqual(SE.documents_text([]), '')
        self.assertEqual(SE.documents_text(None), '')
        self.assertEqual(SE.documents_text('[{"status": "СрокПодписанияИстек"}]'), '1 документ: срок подписания истёк')
        self.assertEqual(SE.documents_text('не json'), '')
        five = [{"status": "Подписано"}] * 4 + [{"status": "НеСформировано"}, "мусор"]
        self.assertEqual(SE.documents_text(five), '5 документов: подписан ×4 · не сформирован')
        eleven = [{"status": "Подписано"}] * 11
        self.assertEqual(SE.documents_text(eleven), '11 документов: подписан ×11')
        twenty_two = [{"status": "Подписано"}] * 22
        self.assertEqual(SE.documents_text(twenty_two), '22 документа: подписан ×22')

    def test_who_gets_the_signing(self):
        self.assertEqual(driver(unsigned())['success'], '')
        # Без разговора от 10 с: после загрузки базы / до неё; подписал во время звонка — ждём его конца.
        self_after = row(success_attempt_id=None, success_operator_name='Был бы', created_at=T0 - timedelta(days=1))
        self.assertEqual(driver(self_after)['success'], SE.SELF_AFTER_UPLOAD)
        self_before = row(success_attempt_id=None, created_at=T0 + timedelta(hours=1))
        self.assertEqual(driver(self_before)['success'], SE.SELF_BEFORE_UPLOAD)
        pending = row(success_attempt_id=None, success_resolved_at=None)
        self.assertEqual(driver(pending)['success'], SE.PENDING_CALL)
        # Успешка без имени оператора (уволен и стёрт) — не пусто.
        self.assertEqual(driver(row(success_operator_name=None))['success'], 'оператор')
        self.assertTrue(SE.SELF_AFTER_UPLOAD.startswith('сам') and SE.SELF_BEFORE_UPLOAD.startswith('сам'))

    def test_last_call_never_called_and_checked(self):
        fresh = driver(unsigned(calls=0, talks=0, last_call_at=None, last_state=None, last_disposition=None,
                                last_billsec=None, last_operator='Кто-то', outcome_name=None, subtype_name=None,
                                comment='', stage='queue'))
        self.assertEqual((fresh['last_call_at'], fresh['last_result'], fresh['last_operator'], fresh['outcome']),
                         (None, '', '', ''))
        self.assertEqual((fresh['stage'], fresh['status']), ('В очереди', 'Не подписал'))
        missed = driver(unsigned(last_disposition='NOANSWER', last_billsec=0))
        self.assertEqual(missed['last_result'], 'Не поднял трубку')
        cancelled = driver(unsigned(last_cancelled=True))
        self.assertEqual(cancelled['last_result'], 'Отменён до ответа')
        # «Проверено» — точное время из памяти круга проверки; без ИИН проверки нет.
        seen = []

        def seen_at(lead_id, stored):
            seen.append((lead_id, stored))
            return T0 + timedelta(hours=2)

        d = driver(unsigned(), seen_at=seen_at)
        self.assertEqual(d['checked_at'], datetime(2026, 12, 5, 13, 0))
        self.assertEqual(seen, [('11111111-1111-1111-1111-111111111111', T0 + timedelta(minutes=20))])
        self.assertIsNone(driver(unsigned(iin=''), seen_at=seen_at)['checked_at'])
        self.assertEqual(driver(unsigned())['checked_at'], datetime(2026, 12, 5, 11, 20))

    def test_stage_labels_and_roster(self):
        self.assertEqual(driver(unsigned(stage='exhausted'))['stage'], 'Не дозвонились')
        self.assertEqual(driver(unsigned(stage='parked'))['stage'], 'База на паузе')
        # Этап со сроком — у удалённого КЦ его нет, но и тогда словами, а не кодом.
        self.assertEqual(driver(unsigned(stage='callback'))['stage'], 'Перезвон назначен')
        self.assertEqual(driver(unsigned(stage='signed'))['stage'], 'Подписал документы')
        # Без списка месяца картинка «по городам» — вся база: «в отчёте» каждый.
        self.assertTrue(driver(row(in_roster=False), has_list=False)['in_report'])
        self.assertFalse(driver(row(in_roster=False), has_list=True)['in_report'])
        # Водитель списка без номера — «нет номера», как в журнале.
        self.assertEqual(driver(row(phone_norm=S.report_only_phone(IIN)))['phone'], 'нет номера')


def _sheet(stream, title):
    stream.seek(0)
    sheet = load_workbook(stream)[title]
    values = [[cell.value for cell in r] for r in sheet.iter_rows()]
    return values[0], [dict(zip(values[0], v)) for v in values[1:]]


CITIES = {"cities": [{"city": "Алматы", "known": True, "total": 3, "signed": 2, "unsigned": 1},
                     {"city": "Город не указан", "known": False, "total": 1, "signed": 0, "unsigned": 1}],
          "totals": {"total": 4, "signed": 2, "unsigned": 2}}


class BookTests(unittest.TestCase):
    def _book(self, drivers, patch=None, has_list=True, outside=0, cities=CITIES):
        return SE.build_workbook(iter(drivers), cities=cities, department='Удаленный КЦ', period=date(2026, 12, 1),
                                 has_list=has_list, outside=outside, generated_by='Руководителева Раиса',
                                 generated_at=datetime(2026, 12, 11, 15, 30), text_warning_patch=patch)

    def drivers(self):
        return [driver(), driver(unsigned(full_name='Петров Пётр', phone_norm='77055559877')),
                driver(row(sign_status='expired', signed_at=None, success_attempt_id=None, sign_docs=[])),
                driver(unsigned(iin='', sign_status='', sign_docs=[], phone_norm='77055554433'))]

    def test_sheets_columns_and_cells(self):
        stream, written = self._book(self.drivers())
        self.assertEqual(written, 4)
        self.assertEqual(load_workbook(stream).sheetnames, ['Водители', 'По городам', 'Контекст'])
        head, rows = _sheet(stream, 'Водители')
        self.assertEqual(head, [title for _k, title, _w in SE.COLUMNS])
        self.assertNotIn('В отчёте по городам', head)
        first = rows[0]
        self.assertEqual((first['ИИН'], first['ID водителя'], first['Статус'], first['Успешка']),
                         (IIN, ID1, 'Подписал', 'Ашимова Айгерим'))
        self.assertEqual((first['Подписал'], first['Звонков'], first['Разговоров от 10 с']),
                         (datetime(2026, 12, 5, 11, 0), 3, 1))
        # Комментарий с «=» — строкой, не формулой.
        self.assertEqual(first['Комментарий оператора'], '=перезвонить')
        self.assertEqual([r['Статус'] for r in rows], ['Подписал', 'Не подписал', 'Срок подписания истёк', 'Нет ИИН'])

    def test_cities_sheet_is_the_telegram_picture(self):
        stream, _written = self._book(self.drivers())
        head, rows = _sheet(stream, 'По городам')
        self.assertEqual(head, ['Город', 'Всего', 'Подписали', 'Не подписали', 'Доля подписавших',
                                'Доля не подписавших'])
        self.assertEqual([r['Город'] for r in rows], ['Алматы', 'Город не указан', 'ИТОГО'])
        almaty, unknown, total = rows
        self.assertEqual((almaty['Всего'], almaty['Подписали'], almaty['Не подписали']), (3, 2, 1))
        self.assertAlmostEqual(almaty['Доля подписавших'], 2 / 3)
        self.assertEqual((unknown['Доля подписавших'], unknown['Доля не подписавших']), (0, 1))
        self.assertEqual((total['Всего'], total['Подписали'], total['Не подписали'], total['Доля подписавших']),
                         (4, 2, 2, 0.5))
        # Пустая картинка — только шапка, без «ИТОГО».
        stream, _ = self._book(self.drivers(), cities={"cities": [], "totals": {"total": 0, "signed": 0,
                                                                                "unsigned": 0}})
        self.assertEqual(_sheet(stream, 'По городам')[1], [])

    def test_context_counts_like_the_block_and_reading_notes(self):
        stream, _written = self._book(self.drivers())
        stream.seek(0)
        ctx = [[c.value for c in r] for r in load_workbook(stream)['Контекст'].iter_rows()]
        labels = {r[0]: (r[1] if len(r) > 1 else None) for r in ctx if r and r[0]}
        self.assertEqual((labels['Месяц базы'], labels['Документы за'], labels['Водителей']),
                         ('Декабрь 2026', 'Ноябрь 2026', 4))
        self.assertEqual((labels['Собрал'], labels['Собрано']), ('Руководителева Раиса', '11.12.2026 15:30 (Алматы)'))
        # Итоги — строки блока «Документы»: с водителями и всегда «Подписали»; пустых нет.
        self.assertEqual((labels['Подписали'], labels['Не подписали'], labels['Срок подписания истёк'],
                          labels['Нет ИИН']), (1, 1, 1, 1))
        self.assertNotIn('Ещё не проверяли', labels)
        self.assertNotIn('В отчёте по городам', labels)
        self.assertIn('водители списка месяца', labels['По городам'])
        text = ' '.join(str(v) for r in ctx for v in r if v is not None)
        self.assertIn(SE.SELF_BEFORE_UPLOAD, text)
        self.assertIn('Реестра тестовых номеров', text)
        nobody = self._book([])
        self.assertEqual(nobody[1], 0)
        # «Подписали» — и при нуле, как в блоке.
        stream, _ = self._book([driver(unsigned())])
        stream.seek(0)
        ctx = {r[0].value: r[1].value for r in load_workbook(stream)['Контекст'].iter_rows()
               if len(r) > 1 and r[0].value}
        self.assertEqual((ctx['Подписали'], ctx['Не подписали']), (0, 1))
        self.assertNotIn('Другой статус Sapar', ctx)
        # Статус, которого блок не знает, не теряется: в строке — как есть, в итогах — своей строкой.
        odd = driver(unsigned(sign_status='online'))
        self.assertEqual((odd['card'], odd['status']), ('online', 'online'))
        stream, _ = self._book([odd, driver(unsigned())])
        stream.seek(0)
        ctx = {r[0].value: r[1].value for r in load_workbook(stream)['Контекст'].iter_rows()
               if len(r) > 1 and r[0].value}
        self.assertEqual((ctx['Другой статус Sapar'], ctx['Не подписали']), (1, 1))

    def test_roster_column_only_when_someone_is_outside(self):
        outsider = driver(unsigned(full_name='Не из списка', in_roster=False), has_list=True)
        stream, _written = self._book([driver(has_list=True), outsider], outside=1)
        head, rows = _sheet(stream, 'Водители')
        self.assertEqual(head[-1], 'В отчёте по городам')
        self.assertEqual([r['В отчёте по городам'] for r in rows], ['да', 'нет'])
        stream.seek(0)
        ctx = {r[0].value: r[1].value for r in load_workbook(stream)['Контекст'].iter_rows()
               if len(r) > 1 and r[0].value}
        self.assertIn('(1)', ctx['В отчёте по городам'])
        # Без списка месяца колонки нет, даже если «вне списка» насчитали.
        stream, _ = self._book([driver()], has_list=False, outside=5)
        self.assertNotIn('В отчёте по городам', _sheet(stream, 'Водители')[0])

    def test_text_warning_patch_ranges_and_failure(self):
        seen = {}

        def patch(stream, sqref, sheet_path):
            seen.update(sqref=sqref, sheet_path=sheet_path)
            return stream

        self._book(self.drivers(), patch=patch)
        # ИИН (B) и ID (C) — текстом: уголок гасится у строк 2…5 листа «Водители».
        self.assertEqual(seen, {'sqref': 'B2:B5 C2:C5', 'sheet_path': 'xl/worksheets/sheet1.xml'})

        def broken(stream, sqref, sheet_path):
            raise RuntimeError('сломался')

        stream, written = self._book(self.drivers(), patch=broken)
        self.assertEqual(written, 4)
        self.assertEqual(load_workbook(stream).sheetnames[0], 'Водители')

    def test_streaming_patch_of_the_route_lands_and_book_opens(self):
        from zipfile import ZipFile
        stream, _ = self._book(self.drivers(), patch=dial_routes.stream_text_warning)
        xml = ZipFile(stream).read('xl/worksheets/sheet1.xml').decode('utf-8')
        self.assertIn('<ignoredError sqref="B2:B5 C2:C5" numberStoredAsText="1"/>', xml)
        stream.seek(0)
        self.assertEqual(load_workbook(stream).sheetnames, ['Водители', 'По городам', 'Контекст'])

    def test_no_full_phone_anywhere(self):
        stream, _written = self._book(self.drivers())
        stream.seek(0)
        book = load_workbook(stream)
        text = ' '.join(str(c.value) for sh in book.worksheets for r in sh.iter_rows() for c in r if c.value is not None)
        for phone in ('77055550001', '77055559877', '77055554433', '7055550001', '5559877'):
            self.assertNotIn(phone, text)

    def test_file_name_and_months(self):
        self.assertEqual(SE.report_filename(date(2026, 12, 1)), 'Детальный отчёт по подписанию Декабрь 2026.xlsx')
        self.assertEqual(SE.doc_month(date(2026, 1, 1)), date(2025, 12, 1))
        self.assertEqual(SE.month_label(date(2027, 1, 1)), 'Январь 2027')


class SqlTests(unittest.TestCase):
    """Запрос — журнал руководителя на базе месяца (тест на смысл — test_dial_list_sign_export_postgres.py)."""

    def test_scope_is_the_month_base_without_test_numbers(self):
        from test_numbers import keys as test_keys
        from dial_list import month_base
        self.assertIn(test_keys.DIAL_LIST_LEAD_NOT_TEST_SQL, SE.SCOPE_SQL)
        self.assertIn(month_base.in_month_base_sql('l'), SE.SCOPE_SQL)
        sql = SE.export_sql(S.DialListService._JOURNAL_BASE_SQL)
        self.assertNotIn('{scope}', sql)
        self.assertIn(SE.SCOPE_SQL, sql)
        self.assertIn(S.dialog_talk_sql('t'), sql)
        self.assertIn('dial_list_report_roster', sql)
        # Колонок в SELECT ровно столько, сколько разбирает driver_from_row.
        self.assertEqual(len(row()), 31)


# ── ручка ───────────────────────────────────────────────────────────────────
RCC, TEZ, SZOV = 1954, 560, 1


class _Svc:
    def __init__(self, written=2, refuse=None):
        self.seen = []
        self.written = written
        self.refuse = refuse

    def manager_scope(self, is_admin, heads, login=None, supervisor_department_code=None):
        if is_admin or SZOV in heads:
            return None
        return [d for d in heads if d in (RCC, TEZ)]

    def report_groups(self, heads):
        return []

    def sign_export(self, department_id, period=None, generated_by='', text_warning_patch=None):
        self.seen.append((department_id, period, generated_by, text_warning_patch))
        if self.refuse:
            raise S.DialListError(self.refuse, 409)
        period = period or date(2026, 12, 1)
        if not self.written:
            return None, 0, period
        stream, written = SE.build_workbook(iter([driver()] * self.written), cities=CITIES, department='Удаленный КЦ',
                                            period=period)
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
    app = flask.Flask(f'dial_list_sign_export_{role}_{"_".join(map(str, heads))}')
    app.register_blueprint(bp)
    return app.test_client()


class RouteTests(unittest.TestCase):
    URL = f'/api/dial_list/departments/{RCC}/sign_report/export'

    def test_file_of_the_month_with_requester_and_streaming_patch(self):
        svc = _Svc()
        monolith_patch = object()
        resp = _client(svc, warning=monolith_patch).get(self.URL + '?period=2026-11')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.mimetype, dial_routes.XLSX_MIME)
        self.assertIn('attachment', resp.headers['Content-Disposition'])
        # Уголок гасится потоковой функцией, а не функцией монолита: база месяца — десятки тысяч строк.
        self.assertEqual(svc.seen, [(RCC, date(2026, 11, 1), 'Руководителева Раиса', dial_routes.stream_text_warning)])
        self.assertEqual(load_workbook(io.BytesIO(resp.data)).sheetnames, ['Водители', 'По городам', 'Контекст'])
        # Без месяца — обзваниваемый (решает сервис).
        _client(svc).get(self.URL)
        self.assertIsNone(svc.seen[-1][1])

    def test_empty_base_wrong_section_bad_month_and_strangers(self):
        resp = _client(_Svc(written=0)).get(self.URL)
        self.assertEqual((resp.status_code, resp.get_json()),
                         (404, {"error": SE.BASE_EMPTY, "code": "DIAL_LIST_SIGN_EXPORT_EMPTY"}))
        refused = _client(_Svc(refuse=SE.NOT_REMOTE_CC)).get(f'/api/dial_list/departments/{TEZ}/sign_report/export')
        self.assertEqual((refused.status_code, refused.get_json()['error']), (409, SE.NOT_REMOTE_CC))
        svc = _Svc()
        self.assertEqual(_client(svc).get(self.URL + '?period=декабрь').status_code, 400)
        for role, heads in (('operator', []), ('sv', []), ('sv', [TEZ])):
            self.assertEqual(_client(svc, role=role, heads=heads).get(self.URL).status_code, 403)
        self.assertEqual(svc.seen, [])
        # Глава своего отдела — да.
        self.assertEqual(_client(svc, role='sv', heads=[RCC]).get(self.URL).status_code, 200)

    def test_route_listed_in_the_module_header(self):
        self.assertIn('/api/dial_list/departments/<id>/sign_report/export', dial_routes.__doc__)


class ServiceGuardTests(unittest.TestCase):
    """У Тез и «Активации» подписания нет — выгрузка отказывает, не трогая базу."""

    def test_autodial_profiles_refuse(self):
        for profile in (S.PROFILE_TEZ, S.PROFILE_ACTIVATION):
            svc = S.DialListService.__new__(S.DialListService)
            svc.department_settings = lambda department_id, profile=profile: {"profile": profile}

            class _NoDb:
                def _get_cursor(self):
                    raise AssertionError('в базу ходить незачем')

            svc.db = _NoDb()
            with self.assertRaises(S.DialListError) as ctx:
                svc.sign_export(TEZ)
            self.assertEqual((ctx.exception.status, str(ctx.exception)), (409, SE.NOT_REMOTE_CC))


if __name__ == '__main__':
    unittest.main()
