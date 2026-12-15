# -*- coding: utf-8 -*-
"""Таксопарк и ID водителя в телефоне удалённого КЦ (владелец, 15.12.2026: «надо сделать отображение айди водителя и
таксопарк») — без базы: разбор файла, блок driver телефону, строки пачки и ручки.

Люди, номера, ИИН и ID выдуманы."""
import io
import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dial_list import driver_info  # noqa: E402
from dial_list import routes as dial_routes  # noqa: E402
from dial_list import service as dial_service  # noqa: E402

VALID = '900101300007'
LOST_ZERO = '050312500771'
A, B, C = 'a' * 32, 'b' * 32, 'c' * 32


def _csv(*lines):
    return '\n'.join(lines).encode('utf-8')


def _parse(raw, ext='.csv', **kwargs):
    return driver_info.parse(raw, ext, dial_service.clean_iin, **kwargs)


class ParseTest(unittest.TestCase):
    def test_park_and_id_by_iin(self):
        raw = _csv('ИИН;Таксопарк;ID водителя', f'{VALID};  Jana   (Алматы) ;{A.upper()}', f'{LOST_ZERO};;{B}')
        self.assertEqual(_parse(raw), {VALID: ('Jana (Алматы)', A), LOST_ZERO: ('', B)})

    def test_park_name_column_beats_the_legal_entity(self):
        # Выгрузка услуг Sapar: «Таксопарк» — ТОО, название парка — в своей колонке, какой бы по счёту она ни шла.
        raw = _csv('Таксопарк;ИИН;Yandex Driver Id;ID водителя;Название парка',
                   f'ТОО «Пример»;{VALID};{B};{A};iTaxi (Шымкент)')
        self.assertEqual(_parse(raw), {VALID: ('iTaxi (Шымкент)', A)})

    def test_most_frequent_pair_is_taken_whole(self):
        # Строка — акт: у водителя два парка, ID берётся от того же парка, где актов больше.
        raw = _csv('ИИН;Название парка;ID водителя', f'{VALID};iTaxi (Астана);{A}', f'{VALID};Jana (Алматы);{B}',
                   f'{VALID};Jana (Алматы);{B}')
        self.assertEqual(_parse(raw), {VALID: ('Jana (Алматы)', B)})

    def test_xlsx_numeric_iin_and_garbage(self):
        from openpyxl import Workbook
        wb = Workbook()
        wb.active.append(['ИИН', 'Название парка', 'ID водителя'])
        wb.active.append([int(LOST_ZERO), 'Tenge (Астана)', 'не ID'])
        wb.active.append(['900101300008', 'Jana (Алматы)', A])      # контрольная цифра не сходится
        wb.active.append([VALID, None, None])                       # показать нечего
        buf = io.BytesIO()
        wb.save(buf)
        self.assertEqual(_parse(buf.getvalue(), '.xlsx'), {LOST_ZERO: ('Tenge (Астана)', '')})

    def test_refusals(self):
        with self.assertRaises(ValueError) as no_iin:
            _parse(_csv('Таксопарк;ID водителя', f'Jana;{A}'))
        self.assertIn('ИИН', str(no_iin.exception))
        with self.assertRaises(ValueError) as nothing:
            _parse(_csv('ИИН;Город', f'{VALID};Тараз'))
        self.assertIn('Таксопарк', str(nothing.exception))
        with self.assertRaises(ValueError) as many:
            _parse(_csv('ИИН;Таксопарк', f'{VALID};Jana', f'{LOST_ZERO};Jana'), max_rows=1)
        self.assertIn('больше 1 строк', str(many.exception))

    def test_ordinary_base_file_has_nothing(self):
        raw = _csv('ФИО;Телефон;ИИН;Город', f'Иванов Иван;77015550101;{VALID};Тараз')
        self.assertEqual(_parse(raw, required=False), {})
        # Выгрузка услуг: «ID услуги» и «ID парка» — не ID водителя.
        raw = _csv('ИИН;ID услуги;ID парка', f'{VALID};{A};{B}')
        self.assertEqual(_parse(raw, required=False), {})


class BlockTest(unittest.TestCase):
    def test_label_park_first_then_id(self):
        block = driver_info.driver_block('Jana (Алматы)', A, None, 'Алматы')
        self.assertEqual(block, {"label": f'Парк: Jana (Алматы) · ID: {A}', "park": 'Jana (Алматы)', "driver_id": A,
                                 "city": 'Алматы', "profile_url": '', "registered": None, "registration_label": ''})

    def test_only_what_is_known(self):
        self.assertEqual(driver_info.driver_block('Jana (Алматы)', '', '')["label"], 'Парк: Jana (Алматы)')
        self.assertEqual(driver_info.driver_block('', A, '')["label"], f'ID: {A}')
        for nothing in ((None, None, None), ('', '', ''), ('  ', '123', ''), ('', 'client:456', None)):
            self.assertIsNone(driver_info.driver_block(*nothing), nothing)

    def test_id_from_the_file_beats_sapar(self):
        # У водителя несколько аккаунтов: показываем тот, что от показанного парка; файла не было — первый из Sapar.
        self.assertEqual(driver_info.shown_id(C, f'{A}, {B}'), C)
        self.assertEqual(driver_info.shown_id('', f'{A}, {B}'), A)
        self.assertEqual(driver_info.shown_id('', None), '')


class _Cursor:
    """Ответ по первой подстроке SQL; выполненное — в executed."""

    def __init__(self, rows):
        self.rows, self.executed = rows, []

    def execute(self, sql, params=None):
        self.executed.append((sql, params))

    def fetchall(self):
        return list(self.rows)


class PortionRowTest(unittest.TestCase):
    BASE = ('asg-1', 1, 'Иванов Иван', 'issued', '', 0, None, None, None, None, None, None, None, None, None, None,
            'lead-1', None, None, None, None, None, None)

    def _items(self, row, **kwargs):
        cur = _Cursor([row])
        return dial_service.DialListService(db=None)._portion_items(cur, 'portion-1', **kwargs), cur.executed[0][0]

    def test_remote_cc_row_carries_park_and_id_after_all_old_columns(self):
        (item,), sql = self._items(self.BASE + ('Jana (Алматы)', A, B, 'Алматы'), remote_driver=True)
        self.assertEqual((item["driver"]["label"], item["driver"]["park"], item["driver"]["driver_id"]),
                         (f'Парк: Jana (Алматы) · ID: {A}', 'Jana (Алматы)', A))
        self.assertNotIn('phone', item)                          # номер удалённому КЦ по-прежнему не уходит
        select = ' '.join(sql[:sql.index('FROM dial_list_assignments a')].split())
        self.assertTrue(select.endswith('t.api_error, l.park_name, l.driver_id, l.yandex_driver_ids, l.city'), select)
        self.assertNotIn('phone_norm', sql)

    def test_nothing_known_keeps_the_row_as_it_was(self):
        (item,), _sql = self._items(self.BASE + ('', '', None, 'Алматы'), remote_driver=True)
        self.assertNotIn('driver', item)

    def test_other_modes_do_not_ask_for_it(self):
        (item,), sql = self._items(self.BASE)
        self.assertNotIn('driver', item)
        self.assertNotIn('park_name', sql)
        # Тез: у него свой блок driver (TEZ APP), чужие колонки к его строке не дописываются.
        (item,), sql = self._items(self.BASE + (False, '', None, None, None, None, None, '', '', None, None), tez=True,
                                   remote_driver=True)
        self.assertNotIn('park', item["driver"])
        self.assertNotIn('yandex_driver_ids', sql)


class RoutesTest(unittest.TestCase):
    class Svc:
        def __init__(self, profile='remote_cc', broken=False):
            self.profile, self.broken, self.saved, self.sign_checks = profile, broken, [], []

        def manager_scope(self, admin, headed, **_who):
            return None if admin else set(headed)

        def department_profile(self, department_id):
            return self.profile

        def import_leads(self, department_id, uploaded_by, file_name, rows, period=None, require_iin=True):
            return {"rows_total": len(rows), "rows_new": len(rows), "rows_duplicate": 0, "period": '2026-12-01'}

        def save_driver_info(self, department_id, info, period=None):
            if self.broken:
                raise RuntimeError('база не ответила')
            self.saved.append((department_id, info, period))
            return {"drivers": len(info), "matched": len(info), "updated": len(info), "period": '2026-12-01'}

        def request_sign_check(self, reason):
            self.sign_checks.append(reason)

        def request_trip_check(self, reason):
            pass

    def _post(self, svc, path, raw, name='база.csv', **form):
        import flask
        bp = dial_routes.build_dial_list_blueprint(
            db=None, require_api_key=lambda fn: fn, build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (2, (2, 'Админова Анна', 'x', 'super_admin', None, None, None, 'anna'), None),
            is_admin_role=lambda role: True, headed_department_ids=lambda rid: [], service=svc)
        app = flask.Flask('dial_list_driver_info_test')
        app.register_blueprint(bp)
        resp = app.test_client().post(f'/api/dial_list/departments/1954/leads/{path}',
                                      data={'file': (io.BytesIO(raw), name), **form},
                                      content_type='multipart/form-data')
        return resp.status_code, resp.get_json()

    def test_list_by_iin(self):
        svc = self.Svc()
        status, body = self._post(svc, 'parks', _csv('ИИН;Название парка;ID водителя', f'{VALID};Jana (Алматы);{A}'),
                                  period='2026-12')
        self.assertEqual((status, body["updated"], body["status"]), (200, 1, 'success'))
        self.assertEqual(svc.saved, [(1954, {VALID: ('Jana (Алматы)', A)}, date(2026, 12, 1))])
        status, body = self._post(svc, 'parks', _csv('ИИН;Город', f'{VALID};Тараз'))
        self.assertEqual((status, body["error"]), (400, driver_info.NO_INFO_COLUMNS))
        status, body = self._post(svc, 'parks', b'x', name='список.pdf')
        self.assertEqual(status, 400)
        self.assertEqual(len(svc.saved), 1)

    def test_base_upload_takes_the_columns_when_they_are_there(self):
        svc = self.Svc()
        row = f'Иванов Иван;77015550101;{VALID};Jana (Алматы);{A}'
        status, body = self._post(svc, 'upload', _csv('ФИО;Телефон;ИИН;Таксопарк;ID водителя', row))
        self.assertEqual((status, body["driver_info"]["updated"]), (200, 1))
        self.assertEqual(svc.saved, [(1954, {VALID: ('Jana (Алматы)', A)}, date(2026, 12, 1))])
        # Обычный файл — ответ прежний, без нового ключа.
        status, body = self._post(svc, 'upload', _csv('ФИО;Телефон;ИИН', f'Иванов Иван;77015550101;{VALID}'))
        self.assertEqual(status, 200)
        self.assertNotIn("driver_info", body)
        self.assertEqual(len(svc.saved), 1)

    def test_failed_write_does_not_cancel_the_upload(self):
        svc = self.Svc(broken=True)
        row = f'Иванов Иван;77015550101;{VALID};Jana (Алматы)'
        with self.assertLogs('dial_list.routes', level='ERROR'):
            status, body = self._post(svc, 'upload', _csv('ФИО;Телефон;ИИН;Таксопарк', row))
        self.assertEqual((status, body["rows_new"]), (200, 1))
        self.assertIn('не записаны', body["driver_info"]["error"])
        self.assertEqual(svc.sign_checks, ['загрузка базы'])     # проверка подписания всё равно пошла

    def test_tez_base_is_not_touched(self):
        svc = self.Svc(profile='tez')
        status, body = self._post(svc, 'upload', _csv('ФИО;Телефон;ИИН;Таксопарк', f'Иванов;77015550101;{VALID};Jana'))
        self.assertEqual(status, 200)
        self.assertNotIn("driver_info", body)
        self.assertEqual(svc.saved, [])


if __name__ == '__main__':
    unittest.main()
