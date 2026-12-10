# -*- coding: utf-8 -*-
"""Раздел «Провайдер ЭДО»: права, разбор файла, обход кабинета и сборка выгрузки.

Пакет fleet_edm импортируется напрямую: в нём нет ни Flask-контекста, ни пула к
боевой БД (в отличие от bot_schedule2.py). Сеть не трогаем — вместо кабинета
Fleet подставляется FakeClient, который ведёт себя ровно так, как измерено на
живом кабинете 20.08.2026:

* список контрагентов ПАРКО-ЗАВИСИМ — чужой парк отдаёт пустоту, а не ошибку;
* провайдера в полях списка нет, он выводится из того, ПО КАКОМУ фильтру строка
  нашлась;
* спросить можно про тысячи ID за раз, отдаются только совпавшие;
* архив — отдельный сегмент, по умолчанию список его не отдаёт;
* часть действующих профилей список молча не возвращает — их добирают карточкой.
"""
import sys
import threading
import unittest
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

from openpyxl import Workbook, load_workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fleet_edm import access, accounts, engine, report  # noqa: E402
from fleet_edm import client as client_module  # noqa: E402
from fleet_edm.client import (CARD_RECOVERY_AFTER, MAX_BATCH,  # noqa: E402
                               THROTTLE_RECOVERY_AFTER, THROTTLE_WAIT_MAX,
                               FleetAccessDenied, FleetClient, FleetError,
                               FleetSessionExpired, FleetThrottled, Pacer)
from fleet_edm.routes import _safe_name  # noqa: E402

PARK_A = 'a' * 32
PARK_B = 'b' * 32

PROVIDERS = [
    {'id': 'paperdo', 'name': 'Бумажный документооборот'},
    {'id': '2KZSP', 'name': 'Sapar'},
    {'id': '2KZVZ', 'name': 'Vezunchik.Pro'},
]


def _driver_id(seed):
    return '{:032x}'.format(seed)


class FakeClient:
    """Кабинет Fleet на столе: знает, кто в каком парке, у кого какой провайдер и
    кто лежит в архиве. Считает запросы — на них опираются проверки экономии."""

    def __init__(self, drivers, parks=(PARK_A, PARK_B), hidden_from_list=(),
                 missing_everywhere=(), concurrency=4, provider_filter_broken=False):
        # drivers: {id: {'park': ..., 'provider': 'paperdo', 'archive': bool, ...}}
        self.drivers = drivers
        self._parks = list(parks)
        self.hidden_from_list = set(hidden_from_list)
        self.missing_everywhere = set(missing_everywhere)
        self.concurrency = concurrency
        # Кабинет 28.10.2026: фильтр по провайдеру не находит почти никого, а
        # список без фильтра и карточка отвечают как прежде.
        self.provider_filter_broken = provider_filter_broken
        self.requests_count = 0
        self.list_calls = []
        self.card_calls = []
        self._lock = threading.Lock()

    def parks(self, park_id=None):
        with self._lock:
            self.requests_count += 1
        return [{'id': park, 'name': 'Парк ' + park[:2], 'city': 'Алматы'}
                for park in self._parks]

    def profile(self, park_id=None):
        # Второй шаг выбора учётки (accounts.choose): пускает ли кабинет дальше списка.
        with self._lock:
            self.requests_count += 1
        return {'user': {'login': 'fake@'}}

    def edm_providers(self, park_id):
        with self._lock:
            self.requests_count += 1
        return list(PROVIDERS)

    def contractors_all(self, park_id, *, contractor_ids=None, edm_provider=None,
                        archive=False, projection=None, max_pages=400):
        ids = list(contractor_ids or [])
        with self._lock:
            self.requests_count += 1
            self.list_calls.append({'park': park_id, 'provider': edm_provider,
                                    'archive': archive, 'ids': ids})
        out = []
        for cid in ids:
            driver = self.drivers.get(cid)
            if not driver or cid in self.hidden_from_list:
                continue
            if driver['park'] != park_id:
                continue                                  # чужой парк — пустота
            if bool(driver.get('archive')) != bool(archive):
                continue                                  # архив отдельным проходом
            kind = driver.get('employment_type', 'individual_entrepreneur')
            if edm_provider:
                # У сотрудника парка провайдера нет вовсе — фильтр его не находит
                # (проверено карточками на живом кабинете 24.08.2026).
                if kind == 'park_employee' or driver.get('provider') != edm_provider:
                    continue
                if self.provider_filter_broken:
                    continue
            out.append({
                'id': cid,
                'full_name': driver.get('full_name', 'Водитель ' + cid[:4]),
                'phone': driver.get('phone', '+77000000000'),
                'work_status': driver.get('work_status', 'working'),
                'employment_type': kind,
            })
        return out

    def driver_card(self, park_id, driver_id):
        with self._lock:
            self.requests_count += 1
            self.card_calls.append((park_id, driver_id))
        driver = self.drivers.get(driver_id)
        if not driver or driver_id in self.missing_everywhere:
            return None
        if driver['park'] != park_id:
            return None                                   # карточка привязана к парку
        kind = driver.get('employment_type', 'individual_entrepreneur')
        # У сотрудника парка поле ЭДО в карточке пусто — это не пропуск, а «поле
        # не про него» (проверено на живом кабинете 24.08.2026).
        if kind == 'park_employee':
            name = ''
        else:
            name = {'paperdo': 'Бумажный документооборот', '2KZSP': 'Sapar',
                    '2KZVZ': 'Vezunchik.Pro'}[driver['provider']]
        card = {
            'edm_provider': name,
            'full_name': driver.get('full_name', 'Водитель ' + driver_id[:4]),
            'phone': driver.get('phone', '+77000000000'),
            'work_status': driver.get('work_status', 'working'),
            'employment_type': kind,
        }
        # Дата смены провайдера (IC-371) — только у тех, кому кабинет её ставит.
        if driver.get('changed_at') is not None:
            card['edm_provider_changed_at'] = driver['changed_at']
        return card


def _xlsx(rows, headers=('Название парка', 'ID парка', 'Contractor ID', 'ФИО', 'телефон')):
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(list(headers))
    for row in rows:
        sheet.append(list(row))
    stream = BytesIO()
    workbook.save(stream)
    return stream.getvalue()


# ── права ────────────────────────────────────────────────────────────────────

class AccessTest(unittest.TestCase):
    def test_global_admin_sees_section(self):
        user = {'role': 'admin', 'department_code': 'szov', 'is_department_head': False}
        self.assertTrue(access.can_view_section(user))
        self.assertTrue(access.can_run_job(user))
        self.assertTrue(access.can_manage_session(user))

    def test_szov_head_sees_section_but_not_session(self):
        head = {'role': 'admin', 'is_department_head': True, 'headed_department_code': 'szov'}
        self.assertTrue(access.can_view_section(head))
        self.assertTrue(access.can_run_job(head))
        # Куки кабинета — доступ ко всем 86 диспетчерским; их меняют только админы.
        self.assertFalse(access.can_manage_session(head))

    def test_head_of_other_department_is_not_admin(self):
        head = {'role': 'admin', 'is_department_head': True, 'headed_department_code': 'op'}
        self.assertFalse(access.can_view_section(head))

    def test_supervisor_and_operator_are_out(self):
        # Раздел отдаёт файл с ФИО и телефонами тысяч водителей — СВ его не видит,
        # хотя табло СЗоВ ему открыто.
        self.assertFalse(access.can_view_section({'role': 'sv', 'department_code': 'szov'}))
        self.assertFalse(access.can_view_section({'role': 'operator', 'department_code': 'szov'}))

    def test_super_admin_always_in(self):
        self.assertTrue(access.can_manage_session({'role': 'super_admin'}))


# ── разбор входного файла ────────────────────────────────────────────────────

class ParseInputTest(unittest.TestCase):
    def test_reads_park_and_driver_columns(self):
        content = _xlsx([
            ('Парк А', PARK_A, _driver_id(1), 'Иванов Иван', '77010000001'),
            ('Парк А', PARK_A, _driver_id(2), 'Петров Пётр', '77010000002'),
        ])
        rows, meta = engine.parse_input(content, 'список.xlsx')
        self.assertEqual(meta['rows_total'], 2)
        self.assertTrue(meta['has_park_column'])
        self.assertEqual(rows[0]['contractor_id'], _driver_id(1))
        self.assertEqual(rows[0]['park_id'], PARK_A)

    def test_file_with_only_ids(self):
        """ТЗ #176 просит именно такой файл — одна колонка с ID."""
        content = _xlsx([(_driver_id(3),), (_driver_id(4),)], headers=('ID водителя',))
        rows, meta = engine.parse_input(content, 'ids.xlsx')
        self.assertEqual(meta['rows_total'], 2)
        self.assertFalse(meta['has_park_column'])
        self.assertEqual(rows[1]['park_id'], '')

    def test_header_below_title_row(self):
        workbook = Workbook()
        sheet = workbook.active
        sheet.append(['Выгрузка из кабинета', None])
        sheet.append(['Contractor ID', 'ID парка'])
        sheet.append([_driver_id(5), PARK_B])
        stream = BytesIO()
        workbook.save(stream)
        rows, meta = engine.parse_input(stream.getvalue(), 'report.xlsx')
        self.assertEqual(meta['rows_total'], 1)
        self.assertEqual(rows[0]['park_id'], PARK_B)

    def test_bad_id_is_marked_not_dropped(self):
        content = _xlsx([('Парк', PARK_A, 'не-идентификатор', '', '')])
        rows, meta = engine.parse_input(content, 'x.xlsx')
        self.assertEqual(meta['rows_bad_id'], 1)
        self.assertIn('error', rows[0])

    def test_csv_is_accepted(self):
        text = 'Contractor ID;ID парка\n{};{}\n'.format(_driver_id(6), PARK_A)
        rows, meta = engine.parse_input(text.encode('utf-8'), 'ids.csv')
        self.assertEqual(meta['rows_total'], 1)
        self.assertEqual(rows[0]['contractor_id'], _driver_id(6))

    def test_file_without_id_column_is_rejected_with_words(self):
        content = _xlsx([('Парк', 'Алматы')], headers=('Название парка', 'Город'))
        with self.assertRaises(engine.InputError) as error:
            engine.parse_input(content, 'x.xlsx')
        self.assertIn('ID водителя', str(error.exception))


# ── обход ────────────────────────────────────────────────────────────────────

def _park_rows(drivers):
    return [{'contractor_id': cid, 'park_id': info['park']} for cid, info in drivers.items()]


class ResolveTest(unittest.TestCase):
    def test_provider_comes_from_filter_intersection(self):
        drivers = {
            _driver_id(1): {'park': PARK_A, 'provider': 'paperdo'},
            _driver_id(2): {'park': PARK_A, 'provider': '2KZSP'},
        }
        result = engine.resolve(_park_rows(drivers), FakeClient(drivers), control_sample=0)
        self.assertEqual(result['results'][_driver_id(1)]['provider_name'],
                         'Бумажный документооборот')
        self.assertEqual(result['results'][_driver_id(2)]['provider_name'], 'Sapar')
        # Поля ТЗ приходят тем же запросом, отдельных походов за ними нет.
        self.assertTrue(result['results'][_driver_id(1)]['full_name'])
        self.assertTrue(result['results'][_driver_id(1)]['phone'])

    def test_archive_segment_is_not_lost(self):
        """Без второго прохода по архиву в августе терялось 14 444 строки из 147 238."""
        drivers = {
            _driver_id(1): {'park': PARK_A, 'provider': 'paperdo'},
            _driver_id(2): {'park': PARK_A, 'provider': '2KZSP', 'archive': True},
            _driver_id(3): {'park': PARK_A, 'provider': 'paperdo'},
        }
        # Ответ самого фильтра (без проверки карточкой) — тест про сегмент архива.
        result = engine.resolve(_park_rows(drivers), FakeClient(drivers), control_sample=0,
                                verify_providers=())
        self.assertEqual(result['results'][_driver_id(2)]['provider_name'], 'Sapar')
        self.assertEqual(result['results'][_driver_id(2)]['source'], 'архив')

    def test_rows_hidden_from_list_are_taken_from_card(self):
        """Фильтр списка молча не отдаёт часть действующих профилей (0,05–0,2%)."""
        hidden = _driver_id(2)
        drivers = {
            _driver_id(1): {'park': PARK_A, 'provider': 'paperdo'},
            hidden: {'park': PARK_A, 'provider': '2KZVZ'},
        }
        # Четыре водителя, чтобы парк не ушёл в «мелкие» и провайдер спрашивался списком.
        drivers[_driver_id(3)] = {'park': PARK_A, 'provider': 'paperdo'}
        drivers[_driver_id(4)] = {'park': PARK_A, 'provider': 'paperdo'}
        client = FakeClient(drivers, hidden_from_list=[hidden])
        result = engine.resolve(_park_rows(drivers), client, control_sample=0)
        entry = result['results'][hidden]
        self.assertEqual(entry['provider_name'], 'Vezunchik.Pro')
        self.assertEqual(entry['source'], 'карточка')
        self.assertEqual(result['stats']['from_card'], 1)

    def test_park_is_probed_when_missing(self):
        drivers = {_driver_id(7): {'park': PARK_B, 'provider': '2KZSP'}}
        rows = [{'contractor_id': _driver_id(7), 'park_id': ''}]
        client = FakeClient(drivers)
        result = engine.resolve(rows, client, control_sample=0)
        self.assertEqual(result['results'][_driver_id(7)]['park_id'], PARK_B)
        self.assertEqual(result['results'][_driver_id(7)]['provider_name'], 'Sapar')
        self.assertGreater(result['park_probe_requests'], 0)

    def test_park_probe_asks_whole_list_at_once(self):
        """Главная экономия: диспетчерской отдают ВЕСЬ список сразу, а не сотнями.

        Пустой парк стоит один запрос независимо от того, 10 в файле строк или
        10 000 — иначе перебор 86 диспетчерских упирался бы в тысячи запросов.
        """
        drivers = {_driver_id(i): {'park': PARK_B, 'provider': 'paperdo'}
                   for i in range(1, 251)}
        rows = [{'contractor_id': cid, 'park_id': ''} for cid in drivers]
        client = FakeClient(drivers)
        engine.resolve(rows, client, control_sample=0)
        probe_calls = [call for call in client.list_calls if call['provider'] is None]
        self.assertTrue(probe_calls)
        self.assertEqual(max(len(call['ids']) for call in probe_calls), 250)
        # Два круга (обычный + архив) на два парка — а не 250/100 запросов на каждый.
        self.assertLessEqual(len(probe_calls), 4)

    def test_next_provider_round_asks_only_the_remainder(self):
        """После раунда найденные уходят из очереди — следующий провайдер
        спрашивается уже про остаток, иначе раунды стоили бы одинаково."""
        drivers = {_driver_id(i): {'park': PARK_A, 'provider': 'paperdo'} for i in range(1, 9)}
        drivers[_driver_id(9)] = {'park': PARK_A, 'provider': '2KZSP'}
        client = FakeClient(drivers)
        engine.resolve(_park_rows(drivers), client, control_sample=0)
        by_provider = {}
        for call in client.list_calls:
            if call['provider'] and not call['archive']:
                by_provider.setdefault(call['provider'], len(call['ids']))
        self.assertEqual(by_provider['paperdo'], 9)
        self.assertEqual(by_provider['2KZSP'], 1)

    def test_tiny_park_is_resolved_by_cards(self):
        """В парке один-два водителя — карточка дешевле семи проходов по провайдерам."""
        drivers = {_driver_id(1): {'park': PARK_A, 'provider': 'paperdo'}}
        client = FakeClient(drivers)
        result = engine.resolve(_park_rows(drivers), client, control_sample=0)
        self.assertEqual(result['results'][_driver_id(1)]['source'], 'карточка')
        self.assertFalse([call for call in client.list_calls if call['provider']])

    def test_missing_driver_is_reported_not_invented(self):
        ghost = _driver_id(9)
        drivers = {ghost: {'park': PARK_A, 'provider': 'paperdo'}}
        for index in range(10, 14):
            drivers[_driver_id(index)] = {'park': PARK_A, 'provider': 'paperdo'}
        rows = [{'contractor_id': ghost, 'park_id': PARK_A}]
        client = FakeClient(drivers, hidden_from_list=[ghost], missing_everywhere=[ghost])
        result = engine.resolve(rows, client, control_sample=0)
        self.assertNotIn(ghost, result['results'])
        self.assertEqual(result['stats']['not_found'], 1)

    def test_control_sample_catches_mismatch(self):
        # Подтверждение «бумажных» выключено намеренно: проверяем именно
        # контрольную сверку, а с включённым подтверждением расхождение до неё
        # уже не доживёт (см. VerifyByCardTest).
        drivers = {_driver_id(i): {'park': PARK_A, 'provider': '2KZVZ'} for i in range(1, 6)}

        class LyingClient(FakeClient):
            def driver_card(self, park_id, driver_id):
                card = super().driver_card(park_id, driver_id)
                if card:
                    card['edm_provider'] = 'Sapar'      # карточка говорит другое
                return card

        result = engine.resolve(_park_rows(drivers), LyingClient(drivers),
                                control_sample=5, verify_providers=())
        self.assertEqual(result['check']['checked'], 5)
        self.assertEqual(result['check']['matched'], 0)
        self.assertEqual(len(result['check']['mismatched']), 5)
        self.assertEqual(result['check']['mismatches'], 5)
        self.assertEqual(result['check']['pairs'],
                         [{'list': 'Vezunchik.Pro', 'card': 'Sapar', 'count': 5}])
        # 30.11.2026: расхождение не только считается — строка исправляется по
        # карточке, со своим ярлыком и объяснением в комментарии.
        for entry in result['results'].values():
            self.assertEqual(entry['provider_name'], 'Sapar')
            self.assertEqual(entry['provider_id'], '2KZSP')
            self.assertEqual(entry['was_provider_name'], 'Vezunchik.Pro')
            self.assertEqual(entry['source'], engine.SOURCE_CONTROL_FIXED)
            self.assertIn('Контрольная сверка', entry['comment'])

    def test_blank_card_is_not_a_mismatch_in_control(self):
        """Карточка с пустым полем ЭДО там, где фильтр назвал провайдера, — «поле не
        про него», а не расхождение: строку не трогаем и в сверку не считаем."""
        drivers = {_driver_id(i): {'park': PARK_A, 'provider': '2KZSP'} for i in range(1, 6)}
        blank = _driver_id(3)

        class BlankOne(FakeClient):
            def driver_card(self, park_id, driver_id):
                card = super().driver_card(park_id, driver_id)
                if card and driver_id == blank:
                    card['edm_provider'] = ''
                return card

        result = engine.resolve(_park_rows(drivers), BlankOne(drivers), control_sample=5,
                                verify_providers=())
        self.assertEqual((result['check']['checked'], result['check']['mismatches']), (4, 0))
        self.assertEqual(result['results'][blank]['provider_name'], 'Sapar')
        self.assertNotEqual(result['results'][blank].get('source'), engine.SOURCE_CONTROL_FIXED)

    def test_default_control_sample_is_a_thousand(self):
        """Владелец 30.11.2026: «надо сделать 1000 контрольных случайных проверок
        прямого запроса» — по умолчанию, а не только в тестах."""
        import inspect
        self.assertEqual(engine.CONTROL_SAMPLE, 1000)
        self.assertEqual(inspect.signature(engine.resolve).parameters['control_sample'].default,
                         1000)

    def test_control_sample_is_drawn_only_from_filter_answers(self):
        """Строки, которые уже ответила карточка (подтверждённые «Бумажные»), в
        контрольную выборку не идут — их проверять второй раз незачем; подтверждённая
        контролем строка помечена в комментарии файла."""
        drivers = {_driver_id(i): {'park': PARK_A,
                                   'provider': 'paperdo' if i <= 6 else '2KZSP'}
                   for i in range(1, 13)}
        client = FakeClient(drivers, concurrency=1)
        result = engine.resolve(_park_rows(drivers), client, control_sample=100,
                                verify_providers=('paperdo',))
        controlled = {cid for cid, entry in result['results'].items() if entry.get('control')}
        self.assertEqual(controlled, {_driver_id(i) for i in range(7, 13)})
        self.assertEqual(result['check']['checked'], 6)
        self.assertEqual(result['check']['population'], 6)
        for cid in controlled:
            self.assertEqual(result['results'][cid]['comment'],
                             'Контрольная сверка: карточка подтвердила')


class VerifyByCardTest(unittest.TestCase):
    """Подтверждение «Бумажного документооборота» карточками.

    Дефект, ради которого проход появился (измерено 01.09.2026): фильтр списка
    кабинета относит водителя к «Бумажному документообороту», а карточка того же
    кабинета говорит «Sapar». Список отстаёт, и наш обход честно повторял за ним.
    """

    class LyingClient(FakeClient):
        """Список говорит «бумажный», карточка — «Sapar». Ровно живой случай."""

        def driver_card(self, park_id, driver_id):
            card = super().driver_card(park_id, driver_id)
            if card:
                card['edm_provider'] = 'Sapar'
            return card

    def _drivers(self, count=4, provider='paperdo'):
        return {_driver_id(i): {'park': PARK_A, 'provider': provider}
                for i in range(1, count + 1)}

    def test_card_overrides_stale_list_value(self):
        drivers = self._drivers()
        result = engine.resolve(_park_rows(drivers), self.LyingClient(drivers),
                                control_sample=0)
        self.assertEqual(result['verify']['checked'], 4)
        self.assertEqual(len(result['verify']['fixed']), 4)
        for entry in result['results'].values():
            self.assertEqual(entry['provider_name'], 'Sapar')
            # Ярлык отдельный от 'карточка': там «список не отдал строку», а
            # здесь «отдал, но соврал». В отчёте это разные фразы.
            self.assertEqual(entry['source'], engine.SOURCE_CORRECTED)
            self.assertIn('отставал', entry['comment'])

    def test_verify_survives_the_control_check(self):
        """Итог подтверждения обязан дожить до отчёта, а не быть затёрт по дороге.

        Так и вышло на проде: шаг 4½ клал словарь в `verify`, а контрольная сверка
        объявляла `def verify(contractor_id)` — и наружу уезжала функция. Отчёт
        падал на `verify.get('checked')` уже ПОСЛЕ получаса сверки, на сборке файла.
        Ловится только на смеси провайдеров: когда все строки «бумажные», выборка
        контрольной сверки пуста, её `def` не выполняется и подмены не происходит.
        """
        drivers = {_driver_id(i): {'park': PARK_A,
                                   'provider': 'paperdo' if i <= 5 else '2KZVZ'}
                   for i in range(1, 9)}
        rows = _park_rows(drivers)
        # Только «Бумажный» карточкой: нужна смесь — часть строк остаётся ответом
        # фильтра и попадает в контрольную сверку.
        result = engine.resolve(rows, FakeClient(drivers), control_sample=3,
                                verify_providers=('paperdo',))
        self.assertIsInstance(result['verify'], dict)
        self.assertEqual(result['verify']['checked'], 5)
        # И файл обязан собраться — именно здесь падало.
        report.build_workbook(rows, result, source_name='проверка.xlsx')

    def test_confirmed_rows_get_their_own_source(self):
        # Карточка подтвердила список — строка тоже помечается, иначе перезапуск
        # спросит её заново, а контрольная сверка потратит на неё запросы.
        drivers = self._drivers()
        result = engine.resolve(_park_rows(drivers), FakeClient(drivers),
                                control_sample=0)
        self.assertEqual(result['verify']['checked'], 4)
        self.assertEqual(result['verify']['fixed'], [])
        for entry in result['results'].values():
            self.assertEqual(entry['provider_name'], 'Бумажный документооборот')
            self.assertEqual(entry['source'], engine.SOURCE_VERIFIED)

    class _Cache:
        """Кеш карточек как в базе (IC-371): put — (ID, парк, провайдер, дата смены),
        get — {ID: {'provider_name', 'provider_changed_at'}}."""

        def __init__(self):
            self.store = {}

        def get(self, ids):
            return {cid: dict(self.store[cid]) for cid in ids if cid in self.store}

        def put(self, entries):
            for cid, _park, name, changed_at in entries:
                self.store[cid] = {'provider_name': name, 'provider_changed_at': changed_at}

    def test_cache_confirms_without_asking_again(self):
        # Повтор того же дня: карточку спросили утром, она совпала со списком — днём
        # второй прогон её не спрашивает.
        drivers = self._drivers()
        rows = _park_rows(drivers)
        cache = self._Cache()
        first = engine.resolve(rows, FakeClient(drivers), control_sample=0, card_cache=cache)
        self.assertEqual((first['verify']['checked'], first['verify']['from_cache']), (4, 0))
        self.assertEqual(len(cache.store), 4)

        client = FakeClient(drivers)
        second = engine.resolve(rows, client, control_sample=0, card_cache=cache)
        self.assertEqual(second['verify']['asked'], 0)
        self.assertEqual(second['verify']['checked'], 4)
        self.assertEqual(second['verify']['from_cache'], 4)
        self.assertEqual(client.card_calls, [])

    def test_prior_row_checked_by_card_loses_its_no_card_comment(self):
        """Строка из прежней выгрузки (контрольная точка старого прогона) в режиме
        «каждая строка» идёт в карточку, и комментарий «карточку заново не спрашивали»
        после подтверждения уже неправда."""
        cid = _driver_id(7)
        results = {cid: {'contractor_id': cid, 'park_id': PARK_A, 'provider_id': '2KZSP',
                         'provider_name': 'Sapar', 'source': engine.SOURCE_PRIOR,
                         'comment': 'Провайдер по данным кабинета от 25.09.2026: … карточку '
                                    'заново не спрашивали'}}
        client = FakeClient({cid: {'park': PARK_A, 'provider': '2KZSP'}})
        outcome = engine._verify_by_card(client, results, PROVIDERS, ('2KZSP',),
                                         engine.Progress(None), every=True)
        self.assertEqual(client.card_calls, [(PARK_A, cid)])
        self.assertEqual(results[cid]['source'], engine.SOURCE_VERIFIED)
        self.assertEqual(results[cid]['comment'], 'Подтверждено карточкой')
        self.assertEqual(outcome['checked'], 1)
        quiet = {cid: dict(results[cid], source=engine.SOURCE_PRIOR)}
        engine._verify_by_card(FakeClient({}), quiet, PROVIDERS, ('2KZSP',), engine.Progress(None))
        self.assertEqual(quiet[cid]['source'], engine.SOURCE_PRIOR)   # не «каждая строка» — не трогаем

    def test_card_cache_lives_one_day(self):
        from fleet_edm import queries
        self.assertEqual(queries.CARD_CACHE_DAYS, 1)

    def test_cache_never_overrides_todays_list(self):
        """30.11.2026: прежняя карточка «Бумажный», а сегодня список уже Sapar (так ~21
        тыс. водителей за 27–30.11). Кеш, расходящийся с сегодняшним списком, только
        повод спросить карточку заново — а не переписать сегодняшний ответ вчерашним."""
        drivers = self._drivers()
        rows = _park_rows(drivers)
        cache = self._Cache()
        engine.resolve(rows, self.LyingClient(drivers), control_sample=0, card_cache=cache)
        self.assertEqual({item['provider_name'] for item in cache.store.values()}, {'Sapar'})

        client = FakeClient(drivers)                  # сегодня карточка снова «Бумажный»
        second = engine.resolve(rows, client, control_sample=0, card_cache=cache)
        self.assertEqual(second['verify']['from_cache'], 0)
        self.assertEqual(len(client.card_calls), 4)
        for entry in second['results'].values():
            self.assertEqual(entry['provider_name'], 'Бумажный документооборот')

    def test_paper_only_mode_leaves_other_providers_to_the_filter(self):
        # Явный режим «только Бумажный» (до 30.11.2026 он был единственным):
        # остальные корзины карточкой не спрашиваются.
        drivers = self._drivers(provider='2KZVZ')
        client = self.LyingClient(drivers)
        result = engine.resolve(_park_rows(drivers), client, control_sample=0,
                                verify_providers=('paperdo',))
        self.assertEqual(result['verify']['checked'], 0)
        self.assertEqual(result['verify']['requests'], 0)
        for entry in result['results'].values():
            self.assertEqual(entry['source'], 'список')

    def test_default_checks_every_row_by_card(self):
        """Владелец 30.11.2026: «Каждую строку, и Sapar тоже». Фильтр «Бухта» отдал 94
        строки, и все 94 на деле Sapar/Vezunchik.Pro — по умолчанию карточкой
        проверяется каждая строка любого провайдера."""
        self.assertEqual(engine.VERIFY_BY_CARD, engine.VERIFY_ALL)
        drivers = self._drivers(provider='2KZVZ')
        client = self.LyingClient(drivers)            # список Vezunchik.Pro, карточка Sapar
        notes = []
        result = engine.resolve(_park_rows(drivers), client, control_sample=0,
                                progress=lambda **payload: notes.append(payload.get('note') or ''))
        self.assertTrue(any(note.startswith('Проверяем карточкой каждую строку: 4 из 4')
                            for note in notes), notes)
        self.assertEqual(len(client.card_calls), 4)
        self.assertTrue(result['verify']['every'])
        self.assertEqual(result['verify']['checked'], 4)
        self.assertEqual(result['verify']['pairs'],
                         [{'list': 'Vezunchik.Pro', 'card': 'Sapar', 'count': 4}])
        for entry in result['results'].values():
            self.assertEqual(entry['provider_name'], 'Sapar')
            self.assertEqual(entry['source'], engine.SOURCE_CORRECTED)

    def test_silent_card_keeps_list_value_and_no_mark(self):
        # Молчащая карточка — это «мы не спросили», а не «провайдера нет».
        # Значение списка остаётся, отметку не ставим: следующая попытка вернётся.
        # Четыре, а не два: парк меньше CARDS_CHEAPER_BELOW ушёл бы в добор
        # карточками ещё до подтверждения, и тест проверял бы не то.
        drivers = self._drivers(count=4)

        class SilentClient(FakeClient):
            def driver_card(self, park_id, driver_id):
                raise FleetError('кабинет молчит')

        result = engine.resolve(_park_rows(drivers), SilentClient(drivers),
                                control_sample=0)
        self.assertEqual(result['verify']['checked'], 0)
        self.assertEqual(result['verify']['silent'], 4)
        for entry in result['results'].values():
            self.assertEqual(entry['provider_name'], 'Бумажный документооборот')
            self.assertNotIn('card_checked', entry)

    def test_refused_card_stops_the_pass_instead_of_asking_everyone(self):
        """27.11.2026, выгрузка №65: одна карточка из 28 363 упала посреди шторма
        отказов, и пул ещё 16 часов спрашивал оставшиеся 27 тысяч впустую —
        ответы никто не принимал, а пульс выгрузки шёл. Ошибка обязана уйти
        наружу сразу: спрошено не больше, чем летело в потоках."""
        import time
        drivers = self._drivers(count=400)

        class RefusesOnce(FakeClient):
            asked = 0

            def driver_card(self, park_id, driver_id):
                with self._lock:               # номер вызова — сразу, а не после сна
                    self.asked += 1
                    number = self.asked
                time.sleep(0.002)      # как запрос: потоки не обгоняют главный на сотни карточек
                if number == 5:
                    raise FleetThrottled('кабинет отказывает 15 мин подряд')
                return super().driver_card(park_id, driver_id)

        client = RefusesOnce(drivers)
        with self.assertRaises(FleetThrottled):
            engine.resolve(_park_rows(drivers), client, control_sample=0)
        # До правки — все 400: пул дожимал очередь, выбрасывая ответы.
        self.assertLess(len(client.card_calls), 40)

    def test_resume_does_not_re_ask_confirmed_rows(self):
        # Проход длинный, а деплой разрешения не спрашивает: подтверждённые
        # строки приезжают из контрольной точки с отметкой и второй раз не
        # спрашиваются.
        drivers = self._drivers(count=3)
        rows = _park_rows(drivers)
        first = engine.resolve(rows, self.LyingClient(drivers), control_sample=0)
        resume = {'results': {cid: dict(entry)
                              for cid, entry in first['results'].items()}}
        client = self.LyingClient(drivers)
        second = engine.resolve(rows, client, control_sample=0, resume=resume)
        # Спросили ноль — а вот «проверено» описывает ФАЙЛ, и после перезапуска
        # обязано остаться прежним, иначе отчёт занизит работу до последнего
        # захода (на проде вышло «478» вместо 1228).
        self.assertEqual(second['verify']['asked'], 0)
        self.assertEqual(second['verify']['checked'], 3)
        self.assertEqual(len(second['verify']['fixed']), 3)
        self.assertEqual(second['verify']['requests'], 0)


class ParkEmployeeTest(unittest.TestCase):
    """Сотрудник парка: провайдера ЭДО у него не бывает, и это ОТВЕТ, а не пропуск.

    Проверено на живом кабинете 24.08.2026 — у сотрудников парка edm_provider
    пуст, и ни один из 12 фильтров провайдера их не находит. На файле прогона №10
    таких было 955 из 15 738: каждый стоил 12 бесплодных раундов и запрос карточки.
    """

    def test_park_employee_needs_no_provider_rounds_or_card(self):
        # Один сотрудник парка среди ИП, но парк большой (>=3) — идёт списком.
        drivers = {
            _driver_id(1): {'park': PARK_A, 'provider': 'paperdo'},
            _driver_id(2): {'park': PARK_A, 'provider': 'paperdo'},
            _driver_id(3): {'park': PARK_A, 'provider': '2KZSP'},
            _driver_id(9): {'park': PARK_A, 'employment_type': 'park_employee',
                            'provider': 'paperdo'},   # provider в данных, но не отдаётся
        }
        rows = [{'contractor_id': cid, 'park_id': ''} for cid in drivers]  # нет ID парка
        client = FakeClient(drivers)
        # Режим «только Бумажный»: тест про то, что перебор снимает сотрудника сам.
        result = engine.resolve(rows, client, control_sample=0, verify_providers=('paperdo',))

        entry = result['results'][_driver_id(9)]
        self.assertEqual(entry['provider_name'], '')
        self.assertEqual(entry['source'], engine.SOURCE_NO_PROVIDER)
        self.assertEqual(result['stats'].get('no_provider_by_kind'), 1)
        # Сотрудника парка не искали карточкой — его сняли ещё на переборе.
        self.assertNotIn(_driver_id(9), [cid for _park, cid in client.card_calls])

    def test_park_employee_with_park_id_is_classified_not_carded(self):
        """ID парка в файле есть, перебора нет — тип занятости берём разбором остатка,
        а не карточкой на каждого. Иначе 955 сотрудников = 955 карточек."""
        drivers = {}
        for index in range(1, 26):
            drivers[_driver_id(index)] = {'park': PARK_A, 'employment_type': 'park_employee',
                                          'provider': 'paperdo'}
        drivers[_driver_id(99)] = {'park': PARK_A, 'provider': '2KZSP'}
        client = FakeClient(drivers)
        result = engine.resolve(_park_rows(drivers), client, control_sample=0,
                                verify_providers=('paperdo',))

        self.assertEqual(result['stats'].get('no_provider_by_kind'), 25)
        # Ни одного сотрудника парка не спрашивали карточкой.
        self.assertEqual(client.card_calls, [])
        self.assertGreater(result['stats'].get('classified', 0), 0)
        # ИП всё равно определился провайдером.
        self.assertEqual(result['results'][_driver_id(99)]['provider_name'], 'Sapar')

    def test_every_row_mode_checks_park_employees_too(self):
        """«Каждую строку»: и сотрудника парка — его «провайдера не бывает» выведено из
        типа занятости, а не из карточки. Пустая карточка подтверждает (и отмечена —
        после перезапуска не спрашивается), провайдер в карточке — исправляет строку."""
        # 25 сотрудников — столько, чтобы их тип занятости дал разбор списка (как в
        # боевом файле), а не добор карточкой поштучно.
        drivers = {_driver_id(i): {'park': PARK_A, 'employment_type': 'park_employee',
                                   'provider': 'paperdo'} for i in range(1, 26)}
        drivers[_driver_id(99)] = {'park': PARK_A, 'provider': '2KZSP'}
        with_provider = _driver_id(25)

        class OneHasProvider(FakeClient):
            def driver_card(self, park_id, driver_id):
                card = super().driver_card(park_id, driver_id)
                if card is not None and driver_id == with_provider:
                    card['edm_provider'] = 'Sapar'
                return card

        client = OneHasProvider(drivers)
        result = engine.resolve(_park_rows(drivers), client, control_sample=0)
        self.assertEqual(sorted(cid for _park, cid in client.card_calls), sorted(drivers))
        for index in range(1, 25):
            entry = result['results'][_driver_id(index)]
            self.assertEqual(entry['source'], engine.SOURCE_NO_PROVIDER)
            self.assertTrue(entry['card_blank'])
        fixed = result['results'][with_provider]
        self.assertEqual((fixed['provider_name'], fixed['source']), ('Sapar', engine.SOURCE_CORRECTED))
        self.assertIn('сотрудник парка', fixed['comment'])
        self.assertEqual(result['verify']['blank'], 24)
        self.assertEqual(result['results'][_driver_id(99)]['source'], engine.SOURCE_VERIFIED)

        # Перезапуск с контрольной точки: ни одну строку второй раз не спрашивают —
        # и сотрудников с пустой карточкой тоже (они остаются «сотрудник парка»).
        resume = {'results': {cid: dict(entry) for cid, entry in result['results'].items()},
                  'parks': {}, 'stages': {}}
        again = OneHasProvider(drivers)
        engine.resolve(_park_rows(drivers), again, control_sample=0, resume=resume)
        self.assertEqual(again.card_calls, [])

    def test_park_employee_is_checked_every_run(self):
        """Ярлык «провайдера не бывает» — наше утверждение о чужой системе, и
        контрольная сверка обязана трогать его каждым прогоном."""
        drivers = {_driver_id(i): {'park': PARK_A, 'employment_type': 'park_employee',
                                   'provider': 'paperdo'} for i in range(1, 6)}
        drivers[_driver_id(50)] = {'park': PARK_A, 'provider': 'paperdo'}
        rows = [{'contractor_id': cid, 'park_id': ''} for cid in drivers]
        client = FakeClient(drivers)
        result = engine.resolve(rows, client, control_sample=25)
        # Карточки сверки должны включать сотрудников парка (у честного клиента
        # карточка тоже отдаёт пусто — значит совпадает с нашим ярлыком).
        checked_ids = {cid for _park, cid in client.card_calls}
        employees = {_driver_id(i) for i in range(1, 6)}
        self.assertTrue(employees & checked_ids)
        self.assertEqual(result['check']['mismatched'], [])
        self.assertGreater(result['check']['checked'], 0)


class SilentParkTest(unittest.TestCase):
    """Диспетчерская, которая не ответила, — это НЕ «здесь никого нет».

    24.08.2026 на проде это стоило 1 250 ложных «не найден ни в одной
    диспетчерской»: кабинет придушил запрос по парку Jana Taxi, код поймал
    FleetError и пошёл дальше, а все 1 250 человек (из них 1 106 работающих ИП с
    провайдером) уехали в отчёт заказчицы как ненайденные. Список отдавал их за
    14 запросов.
    """

    def setUp(self):
        # Пауза между заходами настоящая (8 и 16 секунд) — в тестах ждать нечего.
        self._pause = engine.FAILED_PARK_PAUSE
        engine.FAILED_PARK_PAUSE = 0

    def tearDown(self):
        engine.FAILED_PARK_PAUSE = self._pause

    class _MutePark(FakeClient):
        """Кабинет, который по одному парку отвечает отказом ровно N первых раз."""

        def __init__(self, drivers, mute_park, times=99, **kw):
            super().__init__(drivers, **kw)
            self.mute_park = mute_park
            self.times = times
            self.refusals = 0

        def contractors_all(self, park_id, **kw):
            if park_id == self.mute_park and self.refusals < self.times:
                self.refusals += 1
                raise FleetError('429 Too Many Requests')
            return super().contractors_all(park_id, **kw)

    def test_silent_park_never_becomes_not_found(self):
        drivers = {_driver_id(i): {'park': PARK_B, 'provider': 'paperdo'}
                   for i in range(1, 6)}
        rows = [{'contractor_id': cid, 'park_id': ''} for cid in drivers]
        client = self._MutePark(drivers, mute_park=PARK_B)
        with self.assertRaises(FleetError):
            engine.resolve(rows, client, control_sample=0)
        # И ни одной строки не объявили ненайденной по дороге.
        self.assertGreaterEqual(client.refusals, engine.FAILED_PARK_RETRIES)

    def test_park_answering_on_retry_is_not_lost(self):
        drivers = {_driver_id(i): {'park': PARK_B, 'provider': 'paperdo'}
                   for i in range(1, 6)}
        rows = [{'contractor_id': cid, 'park_id': ''} for cid in drivers]
        client = self._MutePark(drivers, mute_park=PARK_B, times=1)
        result = engine.resolve(rows, client, control_sample=0)
        self.assertEqual(len(result['results']), 5)
        self.assertEqual(result['results'][_driver_id(1)]['provider_name'],
                         'Бумажный документооборот')

    def test_silent_card_is_not_absence(self):
        """Молчащая карточка не означает «такого водителя нет» — но и не роняет прогон.

        Раньше отказ карточки прерывал обход целиком: контрольная точка есть,
        подхват продолжит. На проде 01.09.2026 (выгрузка №33) это обернулось живым
        клинчем: у строки БЕЗ парка перебор идёт по всем 86 диспетчерским, под
        нагрузкой хоть одна молчит всегда, и «продолжим позже» не наступало
        никогда — шесть подхватов подряд умерли на одном и том же водителе.
        Теперь у такой строки свой ответ, и он по-прежнему НЕ «не найден».
        """
        drivers = {_driver_id(1): {'park': PARK_A, 'provider': 'paperdo'}}

        class MuteCard(FakeClient):
            def driver_card(self, park_id, driver_id):
                raise FleetError('429 Too Many Requests')

        rows = [{'contractor_id': _driver_id(1), 'park_id': PARK_A}]
        result = engine.resolve(rows, MuteCard(drivers), control_sample=0)
        entry = result['results'][_driver_id(1)]
        self.assertEqual(entry['source'], engine.SOURCE_UNVERIFIED)
        self.assertEqual(entry['provider_name'], '')
        self.assertEqual(result['stats'].get('unverified'), 1)
        # Главное: в «не найден» такая строка не попадает.
        self.assertEqual(result['stats'].get('not_found', 0), 0)

    def test_known_park_row_does_not_scan_other_parks(self):
        """Строку с известным парком нельзя искать во всех диспетчерских.

        Так встала живая выгрузка №36 (25 126 строк, 01.09.2026): 46 неразобранных
        строк уложились в порог MAX_CARD_SCANS, перебор включился для КАЖДОЙ, и
        раздел замер на 6 % — до 46 × 86 карточек при кабинете, отвечающем 429
        почти на каждую. Парк у этих строк известен, искать человека в чужих
        диспетчерских незачем.
        """
        ghost = _driver_id(9)
        drivers = {_driver_id(i): {'park': PARK_A, 'provider': 'paperdo'}
                   for i in range(1, 5)}
        drivers[ghost] = {'park': PARK_A, 'provider': 'paperdo'}
        rows = _park_rows(drivers)
        client = FakeClient(drivers, hidden_from_list=[ghost],
                            missing_everywhere=[ghost])
        engine.resolve(rows, client, control_sample=0)
        scanned = {park for park, cid in client.card_calls if cid == ghost}
        self.assertEqual(scanned, {PARK_A})
        self.assertNotIn(PARK_B, scanned)

    def test_unverified_row_says_so_in_the_file(self):
        """В файле «не смогли спросить» обязано читаться иначе, чем «нет в кабинете»."""
        drivers = {_driver_id(1): {'park': PARK_A, 'provider': 'paperdo'}}

        class MuteCard(FakeClient):
            def driver_card(self, park_id, driver_id):
                raise FleetError('429 Too Many Requests')

        rows = [{'contractor_id': _driver_id(1), 'park_id': PARK_A}]
        result = engine.resolve(rows, MuteCard(drivers), control_sample=0)
        table = report._rows_for_sheet(rows, result['results'], {})
        self.assertIn('Не смогли проверить', table[0]['comment'])
        self.assertNotIn('не найден', table[0]['comment'].lower())


PARK_C = 'c' * 32


class NoAccessParkTest(unittest.TestCase):
    """Диспетчерская без доступа — это ответ, а не повод зациклить выгрузку.

    02.10.2026, выгрузка №44 (219 617 строк): четыре строки из парка, которого нет
    в списке учётки кабинета. Кабинет отвечал 403 `access_denied`, обход считал
    это молчанием, трижды переспрашивал и прерывался «продолжим позже» — и так 35
    подхватов подряд, ни одного файла. Отказ в правах переспрашивать бесполезно.
    """

    def setUp(self):
        self._pause = engine.FAILED_PARK_PAUSE
        engine.FAILED_PARK_PAUSE = 0

    def tearDown(self):
        engine.FAILED_PARK_PAUSE = self._pause

    class _ClosedParks(FakeClient):
        """Кабинет, где у учётки нет прав на часть диспетчерских: каждый запрос к
        ним — 403, как на живом кабинете (список парков учётки их при этом может и
        содержать — роль без права на список водителей)."""

        def __init__(self, drivers, closed=(), **kw):
            super().__init__(drivers, **kw)
            self.closed = set(closed)
            self.provider_parks = []

        def _refuse(self, park_id):
            if park_id in self.closed:
                raise FleetAccessDenied(
                    "Кабинет отказал (403): нет прав на этот запрос или неверный "
                    "парк. Ответ: {'code': 'access_denied'}")

        def edm_providers(self, park_id):
            self.provider_parks.append(park_id)
            self._refuse(park_id)
            return super().edm_providers(park_id)

        def contractors_all(self, park_id, **kw):
            if park_id in self.closed:
                with self._lock:
                    self.requests_count += 1
                    self.list_calls.append({'park': park_id,
                                            'provider': kw.get('edm_provider'),
                                            'archive': kw.get('archive'), 'ids': []})
            self._refuse(park_id)
            return super().contractors_all(park_id, **kw)

        def driver_card(self, park_id, driver_id):
            if park_id in self.closed:
                with self._lock:
                    self.requests_count += 1
                    self.card_calls.append((park_id, driver_id))
            self._refuse(park_id)
            return super().driver_card(park_id, driver_id)

    @staticmethod
    def _drivers(closed_count=4, closed_park=PARK_C):
        drivers = {_driver_id(i): {'park': PARK_A, 'provider': 'paperdo'}
                   for i in range(1, 6)}
        drivers.update({_driver_id(100 + i): {'park': closed_park, 'provider': '2KZSP'}
                        for i in range(closed_count)})
        return drivers

    def _closed_ids(self, drivers, park=PARK_C):
        return [cid for cid, info in drivers.items() if info['park'] == park]

    def test_park_outside_account_is_answered_without_a_request(self):
        """Ровно случай №44: парка нет в списке учётки — спрашивать его не нужно вовсе."""
        drivers = self._drivers()
        client = self._ClosedParks(drivers, closed={PARK_C})      # в parks() его нет
        result = engine.resolve(_park_rows(drivers), client, control_sample=0)

        for cid in self._closed_ids(drivers):
            entry = result['results'][cid]
            self.assertEqual(entry['source'], engine.SOURCE_NO_ACCESS)
            self.assertEqual(entry['provider_name'], '')
            self.assertEqual(entry['park_id'], PARK_C)
        # Ни одного запроса в закрытую диспетчерскую — ни списком, ни карточкой.
        self.assertEqual([c for c in client.list_calls if c['park'] == PARK_C], [])
        self.assertEqual([c for c in client.card_calls if c[0] == PARK_C], [])
        self.assertEqual(result['stats'].get('no_access'), 4)
        self.assertEqual(result['no_access_parks'], [PARK_C])
        # Остальной файл собран как обычно.
        self.assertEqual(result['results'][_driver_id(1)]['provider_name'],
                         'Бумажный документооборот')
        self.assertEqual(result['stats'].get('not_found', 0), 0)

    def test_first_row_from_closed_park_does_not_break_the_provider_list(self):
        """Справочник провайдеров берётся у доступной диспетчерской, а не у парка
        первой строки: тот может оказаться закрытым, и 403 уронил бы весь прогон."""
        drivers = self._drivers()
        rows = _park_rows(drivers)
        rows.sort(key=lambda row: row['park_id'] != PARK_C)        # закрытые — сверху
        self.assertEqual(rows[0]['park_id'], PARK_C)
        client = self._ClosedParks(drivers, closed={PARK_C})
        result = engine.resolve(rows, client, control_sample=0)
        self.assertEqual(client.provider_parks, [PARK_A])
        self.assertEqual(result['stats'].get('no_access'), 4)

    def test_listed_closed_park_in_first_row_does_not_loop(self):
        """Находка разбора: парк В СПИСКЕ учётки, но без прав, и стоит первым в
        файле. Его 403 на справочнике провайдеров раньше вылетал из обхода целиком
        — подхват повторял бы его до «слишком много перезапусков», как №44."""
        drivers = self._drivers(closed_park=PARK_B)
        rows = _park_rows(drivers)
        rows.sort(key=lambda row: row['park_id'] != PARK_B)        # закрытые — сверху
        client = self._ClosedParks(drivers, closed={PARK_B})
        result = engine.resolve(rows, client, control_sample=0)
        self.assertEqual(client.provider_parks, [PARK_B, PARK_A])
        for cid in self._closed_ids(drivers, PARK_B):
            self.assertEqual(result['results'][cid]['source'], engine.SOURCE_NO_ACCESS)
        self.assertEqual(result['results'][_driver_id(1)]['provider_name'],
                         'Бумажный документооборот')

    def test_closed_first_park_of_account_without_park_column(self):
        """То же без колонки «ID парка»: справочник раньше спрашивался у parks()[0]."""
        drivers = self._drivers(closed_count=2, closed_park=PARK_B)
        rows = [{'contractor_id': cid, 'park_id': ''} for cid in drivers]
        client = self._ClosedParks(drivers, closed={PARK_B}, parks=(PARK_B, PARK_A))
        result = engine.resolve(rows, client, control_sample=0)
        self.assertEqual(client.provider_parks, [PARK_B, PARK_A])
        self.assertEqual(result['results'][_driver_id(1)]['provider_name'],
                         'Бумажный документооборот')
        self.assertEqual(result['no_access_parks'], [PARK_B])

    def test_no_park_answering_the_directory_is_final(self):
        """Справочник не отдала ни одна диспетчерская учётки — это не «продолжим
        позже»: отказ в правах, и routes закрывает выгрузку сразу (код no_access)."""
        drivers = self._drivers(closed_park=PARK_B)
        client = self._ClosedParks(drivers, closed={PARK_A, PARK_B})
        with self.assertRaises(FleetAccessDenied):
            engine.resolve(_park_rows(drivers), client, control_sample=0)
        self.assertEqual(sorted(client.provider_parks), [PARK_A, PARK_B])

    def test_no_access_counts_rows_not_ids(self):
        """Один ID дважды — две строки: число на экране обязано сойтись с файлом."""
        drivers = self._drivers()
        rows = _park_rows(drivers)
        rows.append(dict(next(row for row in rows if row['park_id'] == PARK_C)))
        result = engine.resolve(rows, self._ClosedParks(drivers, closed={PARK_C}),
                                control_sample=0)
        self.assertEqual(result['stats'].get('no_access'), 5)
        summary = load_workbook(report.build_workbook(rows, result))['Свод по провайдерам']
        counts = {row[0]: row[1] for row in summary.iter_rows(min_row=2, values_only=True)}
        self.assertEqual(counts.get(report.NO_ACCESS), 5)

    def test_unverified_is_counted_after_resume(self):
        """Находка разбора (была и до правки): «не проверено» из контрольной точки не
        считалось, и после подхвата отчёт молча терял «НЕ СМОГЛИ ПРОВЕРИТЬ»."""
        drivers = {_driver_id(1): {'park': PARK_A, 'provider': 'paperdo'}}
        rows = _park_rows(drivers)
        resume = {'results': {_driver_id(1): engine._entry_unverified(_driver_id(1), PARK_A)}}
        result = engine.resolve(rows, FakeClient(drivers), control_sample=0, resume=resume)
        self.assertEqual(result['stats'].get('unverified'), 1)

    def test_orphan_scan_skips_park_closed_on_card_step(self):
        """Находка разбора: парк отдаёт список, но карточки закрыты. Строка мелкого
        парка закрывает его на шаге карточек, и «ничья» строка после этого не должна
        спрашивать его снова и становиться «не проверено, повторите позже»."""
        tiny = _driver_id(50)
        ghost = _driver_id(77)                                   # такого нет нигде
        drivers = {_driver_id(i): {'park': PARK_A, 'provider': 'paperdo'}
                   for i in range(1, 6)}
        drivers[tiny] = {'park': PARK_B, 'provider': 'paperdo'}

        class CardsClosed(FakeClient):
            def driver_card(self, park_id, driver_id):
                if park_id == PARK_B:
                    with self._lock:
                        self.card_calls.append((park_id, driver_id))
                    raise FleetAccessDenied("Кабинет отказал (403): {'code': 'no_permissions'}")
                return super().driver_card(park_id, driver_id)

        rows = _park_rows(drivers) + [{'contractor_id': ghost, 'park_id': ''}]
        client = CardsClosed(drivers, hidden_from_list=[tiny])
        result = engine.resolve(rows, client, control_sample=0)
        self.assertEqual(result['results'][tiny]['source'], engine.SOURCE_NO_ACCESS)
        self.assertNotIn(ghost, result['results'])               # «не найден», а не «не проверено»
        self.assertEqual(result['stats'].get('unverified', 0), 0)
        self.assertEqual([c for c in client.card_calls if c[1] == ghost and c[0] == PARK_B], [])

    def test_listed_park_refusing_is_asked_once_and_not_retried(self):
        """Парк в списке учётки, но роль без права на список водителей: один отказ,
        без повторов и без прерывания обхода — его строки «нет доступа»."""
        drivers = self._drivers(closed_park=PARK_B)
        client = self._ClosedParks(drivers, closed={PARK_B})        # PARK_B в parks()
        result = engine.resolve(_park_rows(drivers), client, control_sample=0)

        refused = [c for c in client.list_calls if c['park'] == PARK_B]
        self.assertEqual(len(refused), 1)
        for cid in self._closed_ids(drivers, PARK_B):
            self.assertEqual(result['results'][cid]['source'], engine.SOURCE_NO_ACCESS)
        # Ни карточкой, ни разбором остатка закрытый парк больше не спрашивали.
        self.assertEqual([c for c in client.card_calls if c[0] == PARK_B], [])
        self.assertEqual(result['stats'].get('no_access'), 4)
        self.assertEqual(result['no_access_parks'], [PARK_B])

    def test_transient_refusal_still_interrupts(self):
        """Граница правки: молчание (429, сеть) — по-прежнему «продолжим позже»,
        а не «нет доступа». Путать их нельзя — см. SilentParkTest."""
        drivers = self._drivers(closed_park=PARK_B)

        class Muted(FakeClient):
            def contractors_all(self, park_id, **kw):
                if park_id == PARK_B:
                    raise FleetError('429 Too Many Requests')
                return super().contractors_all(park_id, **kw)

        with self.assertRaises(FleetError) as caught:
            engine.resolve(_park_rows(drivers), Muted(drivers), control_sample=0)
        self.assertNotIsInstance(caught.exception, FleetAccessDenied)

    def test_probe_skips_closed_park_and_report_says_where_we_looked(self):
        """В файле нет ID парка: закрытый парк перебор пропускает (без повторов и в
        архиве тоже), а «не найден» в отчёте честно звучит «в доступных»."""
        drivers = self._drivers(closed_count=2, closed_park=PARK_B)
        rows = [{'contractor_id': cid, 'park_id': ''} for cid in drivers]
        client = self._ClosedParks(drivers, closed={PARK_B})
        result = engine.resolve(rows, client, control_sample=0)

        self.assertEqual(len([c for c in client.list_calls if c['park'] == PARK_B]), 1)
        self.assertEqual([c for c in client.card_calls if c[0] == PARK_B], [])
        self.assertEqual(result['no_access_parks'], [PARK_B])
        self.assertEqual(result['results'][_driver_id(1)]['provider_name'],
                         'Бумажный документооборот')
        table = report._rows_for_sheet(rows, result['results'], {},
                                       no_access_parks=result['no_access_parks'])
        missing = [row for row in table
                   if row['contractor_id'] in self._closed_ids(drivers, PARK_B)]
        self.assertTrue(missing)
        for row in missing:
            self.assertEqual(row['provider_name'], report.NOT_FOUND)
            self.assertIn('доступной', row['comment'])

    def test_tiny_closed_park_card_says_no_access_not_unverified(self):
        """Один-два водителя парка идут сразу в карточки. 403 на карточке — тоже
        «нет доступа», а не «не смогли проверить, повторите позже»."""
        drivers = self._drivers(closed_count=1, closed_park=PARK_B)
        client = self._ClosedParks(drivers, closed={PARK_B})
        result = engine.resolve(_park_rows(drivers), client, control_sample=0)
        cid = self._closed_ids(drivers, PARK_B)[0]
        self.assertEqual(result['results'][cid]['source'], engine.SOURCE_NO_ACCESS)
        self.assertEqual(result['stats'].get('unverified', 0), 0)
        self.assertEqual(result['no_access_parks'], [PARK_B])

    def test_park_list_case_does_not_close_parks(self):
        """Сравнение без регистра: промах здесь объявил бы закрытыми ВСЕ строки."""
        drivers = self._drivers(closed_count=0)

        class UpperParks(FakeClient):
            def parks(self, park_id=None):
                return [dict(park, id=park['id'].upper())
                        for park in super().parks(park_id)]

        result = engine.resolve(_park_rows(drivers), UpperParks(drivers), control_sample=0)
        self.assertEqual(result['stats'].get('no_access', 0), 0)
        self.assertEqual(result['results'][_driver_id(1)]['provider_name'],
                         'Бумажный документооборот')

    def test_resumed_run_with_closed_park_finishes(self):
        """Подхват после перезапуска: закрытый парк в новом процессе снова один раз
        отказывает — и выгрузка доезжает до конца, а не уходит в новый круг."""
        drivers = self._drivers(closed_park=PARK_B)
        drivers[_driver_id(90)] = {'park': PARK_A, 'provider': '2KZVZ'}
        rows = _park_rows(drivers)
        sink = ResumeTest._CheckpointSink()

        class Dying(self._ClosedParks):
            def contractors_all(self, park_id, *, edm_provider=None, **kw):
                if edm_provider == '2KZVZ':
                    raise FleetSessionExpired('обрыв посреди обхода')
                return super().contractors_all(park_id, edm_provider=edm_provider, **kw)

        with self.assertRaises(FleetSessionExpired):
            engine.resolve(rows, Dying(drivers, closed={PARK_B}), control_sample=0,
                           checkpoint=sink.save)
        client = self._ClosedParks(drivers, closed={PARK_B})
        result = engine.resolve(rows, client, control_sample=0, resume=sink.resume())
        self.assertEqual(result['results'][_driver_id(90)]['provider_name'], 'Vezunchik.Pro')
        for cid in self._closed_ids(drivers, PARK_B):
            self.assertEqual(result['results'][cid]['source'], engine.SOURCE_NO_ACCESS)
        self.assertLessEqual(len([c for c in client.list_calls if c['park'] == PARK_B]), 1)

    def test_probe_denial_survives_restart(self):
        """Перебор после перезапуска не повторяется (probe_done) — значит и знание о
        закрытом парке обязано пережить перезапуск: иначе новая попытка спросит его
        карточками, а оговорка «в доступных» пропадёт из отчёта."""
        drivers = self._drivers(closed_count=2, closed_park=PARK_B)
        drivers[_driver_id(90)] = {'park': PARK_A, 'provider': '2KZVZ'}
        rows = [{'contractor_id': cid, 'park_id': ''} for cid in drivers]
        sink = ResumeTest._CheckpointSink()

        class Dying(self._ClosedParks):
            def contractors_all(self, park_id, *, edm_provider=None, **kw):
                if edm_provider == '2KZVZ':
                    raise FleetSessionExpired('обрыв посреди обхода')
                return super().contractors_all(park_id, edm_provider=edm_provider, **kw)

        with self.assertRaises(FleetSessionExpired):
            engine.resolve(rows, Dying(drivers, closed={PARK_B}), control_sample=0,
                           checkpoint=sink.save)
        self.assertTrue(sink.stages.get('probe_done'))
        self.assertEqual(sink.stages.get('denied_parks'), [PARK_B])

        client = self._ClosedParks(drivers, closed={PARK_B})
        result = engine.resolve(rows, client, control_sample=0, resume=sink.resume())
        self.assertEqual([c for c in client.list_calls if c['park'] == PARK_B], [])
        self.assertEqual([c for c in client.card_calls if c[0] == PARK_B], [])
        self.assertEqual(result['no_access_parks'], [PARK_B])
        self.assertEqual(result['results'][_driver_id(90)]['provider_name'], 'Vezunchik.Pro')

    def test_no_access_rows_are_labelled_in_the_file(self):
        drivers = self._drivers()
        rows = _park_rows(drivers)
        result = engine.resolve(rows, self._ClosedParks(drivers, closed={PARK_C}),
                                control_sample=0)
        workbook = load_workbook(report.build_workbook(rows, result, source_name='вход.xlsx'))

        sheet = workbook['Водители']
        headers = [cell.value for cell in sheet[1]]
        by_id = {}
        for values in sheet.iter_rows(min_row=2, values_only=True):
            by_id[values[headers.index('ID водителя')]] = dict(zip(headers, values))
        closed_row = by_id[self._closed_ids(drivers)[0]]
        self.assertEqual(closed_row['Провайдер ЭДО'], report.NO_ACCESS)
        self.assertFalse(closed_row['Источник'])
        self.assertIn('Нет доступа', closed_row['Комментарий'])

        summary = {row[0]: row[1] for row in
                   workbook['Свод по провайдерам'].iter_rows(min_row=2, values_only=True)}
        self.assertEqual(summary.get(report.NO_ACCESS), 4)
        self.assertIn(report.NO_ACCESS,
                      [cell.value for cell in workbook['Провайдеры по паркам'][1]])

        context = {row[0]: row[1] for row in
                   workbook['Контекст'].iter_rows(values_only=True) if row[0]}
        self.assertTrue(context['Провайдер определён'].startswith('5 '))
        self.assertIn('НЕТ ДОСТУПА К ДИСПЕТЧЕРСКИМ', context)
        self.assertIn(PARK_C, context['Диспетчерские без доступа'])

    def test_ordinary_file_gets_no_extra_column(self):
        """Колонка «нет доступа» появляется только там, где такие строки есть."""
        drivers = self._drivers(closed_count=0)
        rows = _park_rows(drivers)
        result = engine.resolve(rows, FakeClient(drivers), control_sample=0)
        workbook = load_workbook(report.build_workbook(rows, result))
        self.assertNotIn(report.NO_ACCESS,
                         [cell.value for cell in workbook['Провайдеры по паркам'][1]])
        context = '\n'.join(str(row[0]) for row in
                            workbook['Контекст'].iter_rows(values_only=True) if row[0])
        self.assertNotIn('НЕТ ДОСТУПА', context)


class SegmentTest(unittest.TestCase):
    """Архив спрашиваем там, где архивные есть.

    Перебор парков говорит не только парк, но и сегмент — тем же ответом. Значит
    шесть архивных раундов по диспетчерской без архивных водителей — это шесть
    заведомо пустых запросов. А вот когда сегмент неизвестен (ID парка пришёл в
    файле, перебора не было), спрашивать надо оба: в августе без второго прохода
    терялось 14 444 строки из 147 238.
    """

    def test_archive_is_not_asked_when_probe_saw_nobody_there(self):
        drivers = {_driver_id(i): {'park': PARK_A, 'provider': 'paperdo'}
                   for i in range(1, 6)}
        rows = [{'contractor_id': cid, 'park_id': ''} for cid in drivers]
        client = FakeClient(drivers)
        engine.resolve(rows, client, control_sample=0)
        archive_provider_calls = [call for call in client.list_calls
                                  if call['archive'] and call['provider']]
        self.assertEqual(archive_provider_calls, [])

    def test_archived_driver_is_still_found_after_probe(self):
        drivers = {_driver_id(1): {'park': PARK_A, 'provider': 'paperdo'},
                   _driver_id(2): {'park': PARK_A, 'provider': '2KZSP', 'archive': True},
                   _driver_id(3): {'park': PARK_A, 'provider': 'paperdo'}}
        rows = [{'contractor_id': cid, 'park_id': ''} for cid in drivers]
        # Ответ самого фильтра — тест про сегмент, а не про проверку карточкой.
        result = engine.resolve(rows, FakeClient(drivers), control_sample=0, verify_providers=())
        self.assertEqual(result['results'][_driver_id(2)]['provider_name'], 'Sapar')
        self.assertEqual(result['results'][_driver_id(2)]['source'], 'архив')

    def test_unknown_segment_is_asked_in_both(self):
        """ID парка в файле есть — сегмент неизвестен, архив обязан спрашиваться."""
        drivers = {_driver_id(1): {'park': PARK_A, 'provider': 'paperdo'},
                   _driver_id(2): {'park': PARK_A, 'provider': '2KZSP', 'archive': True},
                   _driver_id(3): {'park': PARK_A, 'provider': 'paperdo'}}
        client = FakeClient(drivers)
        result = engine.resolve(_park_rows(drivers), client, control_sample=0)
        self.assertEqual(result['results'][_driver_id(2)]['provider_name'], 'Sapar')
        self.assertTrue([call for call in client.list_calls
                         if call['archive'] and call['provider']])


class ResumeTest(unittest.TestCase):
    """Продолжение прерванной выгрузки — то, из-за чего сорвались оба прогона 21.08.

    Прерывание изображаем исключением из клиента посреди раундов, затем передаём
    накопленную контрольную точку во второй вызов resolve — как это сделает
    подхват после перезапуска процесса.
    """

    class _CheckpointSink:
        """То, что в бою делают queries.save_checkpoint/load_checkpoint, но в
        памяти: копит строки и этапы, отдаёт их обратно как resume."""

        def __init__(self):
            self.results = {}
            self.parks = {}
            self.stages = {}

        def save(self, rows=(), stages=None):
            import copy
            for cid, park, payload in rows or ():
                if park:
                    self.parks[cid] = park
                if payload:
                    # Копией, как пишет база (JSON в момент записи): ссылка на ту
                    # же строку тихо «сохраняла» и то, что обход дописал в неё
                    # потом, без записи, — и тест такое не ловил.
                    self.results[cid] = copy.deepcopy(payload)
            if stages is not None:
                self.stages = dict(stages)

        def resume(self):
            return {'results': dict(self.results), 'parks': dict(self.parks),
                    'stages': dict(self.stages)}

    def test_interrupted_run_resumes_without_redoing_rounds(self):
        drivers = {_driver_id(i): {'park': PARK_A, 'provider': 'paperdo'}
                   for i in range(1, 21)}
        drivers[_driver_id(90)] = {'park': PARK_A, 'provider': '2KZVZ'}
        rows = _park_rows(drivers)
        sink = self._CheckpointSink()

        # Первый прогон: клиент падает после того, как «Бумажный» уже прошёл.
        class DyingClient(FakeClient):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                self.paperdo_seen = False

            def contractors_all(self, park_id, *, edm_provider=None, **kw):
                if edm_provider == '2KZVZ':
                    # Сессия «протухла» ровно на раунде Vezunchik — до него
                    # «Бумажный» успел записаться в контрольную точку.
                    raise FleetSessionExpired('обрыв посреди обхода')
                return super().contractors_all(park_id, edm_provider=edm_provider, **kw)

        with self.assertRaises(FleetSessionExpired):
            engine.resolve(rows, DyingClient(drivers), control_sample=0,
                           checkpoint=sink.save)
        # Контрольная точка успела снять «Бумажный».
        self.assertGreaterEqual(len(sink.results), 20)
        self.assertIn('paperdo|0', sink.stages.get('rounds', []))

        # Второй прогон на свежем клиенте продолжает с контрольной точки.
        client2 = FakeClient(drivers)
        result = engine.resolve(rows, client2, control_sample=0, resume=sink.resume())
        self.assertEqual(len(result['results']), 21)
        self.assertEqual(result['results'][_driver_id(90)]['provider_name'],
                         'Vezunchik.Pro')

        # Раунд «Бумажного» второй раз не запрашивался — его сняла контрольная точка.
        paperdo_calls = [c for c in client2.list_calls if c['provider'] == 'paperdo']
        self.assertEqual(paperdo_calls, [])

    def test_control_check_survives_restart_without_asking_again(self):
        """1 000 карточек контроля одной учёткой — ~45 минут, а деплой разрешения не
        спрашивает: проверенное уезжает в контрольную точку, и следующая попытка
        добирает выборку до размера, не спрашивая уже проверенных."""
        drivers = {_driver_id(i): {'park': PARK_A, 'provider': '2KZSP'} for i in range(1, 41)}
        rows = _park_rows(drivers)
        sink = self._CheckpointSink()

        class DiesInControl(FakeClient):
            def driver_card(self, park_id, driver_id):
                if len(self.card_calls) >= 12:
                    raise FleetSessionExpired('обрыв посреди контрольной сверки')
                return super().driver_card(park_id, driver_id)

        # Без проверки карточкой — иначе все карточки уйдут на неё, а не на контроль.
        with self.assertRaises(FleetSessionExpired):
            engine.resolve(rows, DiesInControl(drivers, concurrency=1), control_sample=30,
                           checkpoint=sink.save, verify_providers=())
        controlled = {cid for cid, entry in sink.results.items() if entry.get('control')}
        self.assertEqual(len(controlled), 12)

        client = FakeClient(drivers, concurrency=1)
        result = engine.resolve(rows, client, control_sample=30, resume=sink.resume(),
                                verify_providers=())
        asked = {cid for _park, cid in client.card_calls}
        self.assertEqual(len(client.card_calls), 18)
        self.assertFalse(asked & controlled)
        self.assertEqual((result['check']['checked'], result['check']['matched']), (30, 30))
        self.assertEqual(result['check']['population'], 40)

    def test_stopper_halts_the_walk(self):
        """Стоп-кран: если карточку подхватил другой процесс, обход обязан встать
        сам, а не жечь второй темп запросов к чужому кабинету."""
        drivers = {_driver_id(i): {'park': PARK_A, 'provider': 'paperdo'}
                   for i in range(1, 40)}
        with self.assertRaises(engine.Cancelled):
            engine.resolve(_park_rows(drivers), FakeClient(drivers), control_sample=0,
                           should_stop=lambda: True)


class NeedsClassificationTest(unittest.TestCase):
    def test_classify_only_pays_off_above_two_per_park(self):
        park = PARK_A
        few = [(park, _driver_id(i)) for i in range(3)]           # 3 строки, 1 парк
        many = [(park, _driver_id(i)) for i in range(30)]          # 30 строк, 1 парк
        self.assertFalse(engine._needs_classification(few))        # ниже пола
        self.assertTrue(engine._needs_classification(many))

    def test_orphans_without_park_are_not_classified(self):
        no_park = [('', _driver_id(i)) for i in range(30)]
        self.assertFalse(engine._needs_classification(no_park))


class CardPoolAccountsTest(unittest.TestCase):
    """Пул учёток для карточек (27.11.2026: сколько угодно дополнительных)."""

    class _Card:
        """Учётка: отвечает на карточку, помнит, о чём спрашивали; парки из denied
        отвечают 403 (учётку не добавили в эту диспетчерскую)."""

        def __init__(self, denied=(), error=None):
            self.denied = set(denied)
            self.error = error
            self.calls = []
            self.concurrency = 2

        def driver_card(self, park_id, driver_id):
            self.calls.append((park_id, driver_id))
            if self.error is not None:
                raise self.error
            if park_id in self.denied:
                raise FleetAccessDenied('403')
            return {'edm_provider': 'Sapar'}

    def test_cards_spread_over_every_account(self):
        clients = [self._Card() for _ in range(4)]
        pool = engine.CardPool(clients)
        for i in range(40):
            pool.driver_card(PARK_A, _driver_id(i))
        self.assertEqual([len(client.calls) for client in clients], [10, 10, 10, 10])

    def test_helper_without_rights_in_a_park_is_asked_there_once(self):
        main, helper = self._Card(), self._Card(denied={PARK_B})
        pool = engine.CardPool([main, helper])
        for i in range(10):
            self.assertEqual(pool.driver_card(PARK_B, _driver_id(i))['edm_provider'], 'Sapar')
        self.assertEqual(len([call for call in helper.calls if call[0] == PARK_B]), 1)
        self.assertEqual(len(main.calls), 10)
        # В другой диспетчерской помощница работает как прежде.
        for i in range(10):
            pool.driver_card(PARK_A, _driver_id(100 + i))
        self.assertGreater(len([call for call in helper.calls if call[0] == PARK_A]), 0)

    def test_expired_helper_is_retired_and_reported_once(self):
        retired = []
        main, helper = self._Card(), self._Card(error=FleetSessionExpired(EXPIRED_401))
        pool = engine.CardPool([main, helper],
                               on_retire=lambda client, error: retired.append((client, error)))
        for i in range(6):
            pool.driver_card(PARK_A, _driver_id(i))
        self.assertEqual(len(helper.calls), 1)
        self.assertEqual(len(retired), 1)
        self.assertIs(retired[0][0], helper)
        self.assertIsInstance(retired[0][1], FleetSessionExpired)

    def test_account_connected_mid_run_joins_the_cards(self):
        """27.11.2026: учётку подключили, пока выгрузка шла одной, — она встаёт в
        карточки сразу, а не со следующей попытки. Отданную второй раз не берут."""
        main, newcomer = self._Card(), self._Card()
        offered = []

        def more():
            offered.append(1)
            return [newcomer]                     # пул сам отсеет уже взятую

        pool = engine.CardPool([main], more=more, top_up_every=0)
        for i in range(20):
            pool.driver_card(PARK_A, _driver_id(i))
        self.assertEqual((len(main.calls), len(newcomer.calls)), (10, 10))
        self.assertGreater(len(offered), 1)
        self.assertEqual(pool.concurrency, 4)     # две учётки, а не три копии
        self.assertEqual(pool.requests_count, 0)  # у подставных учёток счётчика нет

    def test_top_up_is_rare_and_its_failure_is_harmless(self):
        main = self._Card()
        calls = []

        def broken():
            calls.append(1)
            raise RuntimeError('база моргнула')

        rare = engine.CardPool([main], more=broken, top_up_every=3600)
        for i in range(5):
            rare.driver_card(PARK_A, _driver_id(i))
        self.assertEqual(calls, [])               # час не прошёл — базу не спрашивали
        pool = engine.CardPool([main], more=broken, top_up_every=0)
        with self.assertLogs(level='ERROR'):
            for i in range(3):
                self.assertEqual(pool.driver_card(PARK_A, _driver_id(i))['edm_provider'],
                                 'Sapar')
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(main.calls), 8)

    def test_candidate_names_of_accounts(self):
        self.assertEqual(accounts.candidate_name({'kind': 'mailings', 'account': 'ooz@'}),
                         accounts.MAILINGS)
        self.assertEqual(accounts.candidate_name({}), accounts.MAILINGS)
        name = accounts.candidate_name({'kind': 'extra', 'account': 'x@'})
        self.assertTrue(accounts.is_extra(name))
        self.assertEqual(accounts.extra_account(name), 'x@')
        self.assertFalse(accounts.is_extra(accounts.OWN))
        self.assertEqual(accounts.extra_account(accounts.MAILINGS), '')


class RunParallelTest(unittest.TestCase):
    """engine._run_parallel — общий для раундов и карточек способ раскладки."""

    class _Threads:
        def __init__(self, concurrency):
            self.concurrency = concurrency

    def test_tasks_go_to_the_pool_in_chunks(self):
        """С 30.11.2026 карточкой — каждая строка: 249 тыс. задач разом — 249 тыс. Future
        в памяти пода. В пуле одновременно не больше PARALLEL_CHUNK, отчёт — о каждой."""
        import time
        from concurrent.futures import ThreadPoolExecutor
        from unittest import mock

        class Counting(ThreadPoolExecutor):
            outstanding, peak = 0, 0
            lock = threading.Lock()

            def submit(self, fn, *args, **kwargs):
                with Counting.lock:
                    Counting.outstanding += 1
                    Counting.peak = max(Counting.peak, Counting.outstanding)
                future = super().submit(fn, *args, **kwargs)
                future.add_done_callback(Counting.done)
                return future

            @staticmethod
            def done(_future):
                with Counting.lock:
                    Counting.outstanding -= 1

        def slow(task):
            time.sleep(0.01)
            return task * 2

        seen = []
        with mock.patch.object(engine, 'PARALLEL_CHUNK', 3), \
                mock.patch.object(engine, 'ThreadPoolExecutor', Counting):
            out = engine._run_parallel(self._Threads(2), list(range(10)), slow,
                                       on_result=lambda outcome, done, total: seen.append((done, total)))
        self.assertEqual(sorted(out), [task * 2 for task in range(10)])
        self.assertEqual(seen, [(done, 10) for done in range(1, 11)])
        self.assertLessEqual(Counting.peak, 3)

    def test_failed_task_cancels_the_rest(self):
        import time
        calls, seen = [], []
        lock = threading.Lock()

        def worker(task):
            with lock:
                calls.append(task)
            time.sleep(0.002)          # как запрос: потоки не обгоняют главный на сотни задач
            if task == 50:
                raise RuntimeError('одна задача упала')
            return task

        with self.assertRaises(RuntimeError):
            engine._run_parallel(self._Threads(4), list(range(2000)), worker,
                                 on_result=lambda outcome, done, total: seen.append(outcome))
        # Раньше выход из пула ждал все 2000 — ответы при этом выбрасывались.
        self.assertLess(len(calls), 200)
        self.assertNotIn(50, seen)

    def test_single_thread_runs_every_task(self):
        """Один поток — все задачи по очереди. До 27.11.2026 выполнялась только
        первая, а остальные молча терялись — вызывающий читал это как «в этих
        диспетчерских никого нет»."""
        seen = []
        result = engine._run_parallel(self._Threads(1), [1, 2, 3], lambda task: task * 10,
                                      on_result=lambda outcome, done, total:
                                      seen.append((outcome, done, total)))
        self.assertEqual(result, [10, 20, 30])
        self.assertEqual(seen, [(10, 1, 3), (20, 2, 3), (30, 3, 3)])


class ParallelismTest(unittest.TestCase):
    def test_one_park_is_sliced_so_threads_are_not_idle(self):
        """Файл из одной диспетчерской: без нарезки шесть потоков ждали бы один."""
        tasks = engine._split_tasks({PARK_A: [_driver_id(i) for i in range(4000)]},
                                    concurrency=6)
        self.assertGreater(len(tasks), 1)
        self.assertEqual(sum(len(ids) for _park, ids in tasks), 4000)

    def test_many_parks_are_not_sliced(self):
        pending = {'{:032x}'.format(index): [_driver_id(index)] for index in range(10)}
        tasks = engine._split_tasks(pending, concurrency=6)
        self.assertEqual(len(tasks), 10)

    def test_empty_parks_produce_no_tasks(self):
        self.assertEqual(engine._split_tasks({PARK_A: []}, concurrency=6), [])


class ThrottleTest(unittest.TestCase):
    """Просьба кабинета «помедленнее» — это ОДИН эпизод, а не отдельный ответ."""

    def _client(self):
        return FleetClient({'Session_id': 'x'}, 'UA', concurrency=6)

    def test_echo_refusals_do_not_multiply_the_pause(self):
        # При шести потоках отказ прилетает всем запросам, уже летящим по проводу.
        # Если наращивать паузу на каждый, она растёт в полтора раза шесть раз
        # подряд — так на проде и вышло 20 секунд простоя вместо секунды.
        client = self._client()
        first = client._note_throttled()
        echoes = [client._note_throttled() for _ in range(5)]
        self.assertEqual(first, 1.0)
        self.assertTrue(all(value <= first for value in echoes))
        self.assertEqual(client.concurrency, 5)     # поток убавили ровно один раз

    def test_threads_return_only_after_a_quiet_stretch(self):
        """Поток возвращается не сразу, но и не «никогда».

        Порог опущен с двухсот до сорока 01.09.2026: на длинном проходе
        карточками кабинет отбивал каждый второй запрос, двухсот чистых ответов
        ПОДРЯД не набиралось ни разу, и пул навсегда оседал на полу в два потока —
        20 карточек в минуту вместо возможных пятидесяти.
        """
        client = self._client()
        client._note_throttled()
        self.assertEqual(client.concurrency, 5)
        for _ in range(THROTTLE_RECOVERY_AFTER - 1):
            client._note_success()
        self.assertEqual(client.concurrency, 5)
        client._note_success()
        self.assertEqual(client.concurrency, 6)

    def test_growth_stops_at_the_measured_ceiling(self):
        client = FleetClient({'Session_id': 'x'}, 'UA', concurrency=6)
        for _ in range(1000):
            client._note_success()
        self.assertEqual(client.concurrency, 6)


class _FakeClock:
    """Часы для client.py: sleep двигает стрелки, а не ждёт."""

    def __init__(self, now=1000.0):
        self.now = float(now)

    def time(self):
        return self.now

    def sleep(self, seconds):
        self.now += max(0.0, float(seconds))


class RetryPauseTest(unittest.TestCase):
    """Паузы между попытками: нарастают, но после последней — ни одной.

    Повтора после неё не будет, а сон перед исключением только держал
    вызывающего: 02.12.2026 в «Рассылках» это девять лишних секунд на каждый
    сорвавшийся вызов, пока запрос занимал место в общем пределе."""

    class _Down:
        def __init__(self, failure):
            self.failure = failure
            self.calls = 0
            self.cookies = type('J', (), {'update': lambda self, value: None})()

        def request(self, method, url, headers=None, data=None, timeout=None):
            self.calls += 1
            if isinstance(self.failure, BaseException):
                raise self.failure
            return self.failure

    class _Status:
        def __init__(self, status):
            self.status_code = status
            self.content = b'{}'
            self.headers = {'content-type': 'application/json'}

        def json(self):
            return {}

    def setUp(self):
        self.clock = _FakeClock()
        self._real_time = client_module.time
        client_module.time = self.clock
        self.pauses = []
        real_sleep = self.clock.sleep

        def sleep(seconds):
            self.pauses.append(seconds)
            real_sleep(seconds)

        self.clock.sleep = sleep

    def tearDown(self):
        client_module.time = self._real_time

    def test_network_failure_pauses_grow_and_stop_before_the_error(self):
        import requests
        session = self._Down(requests.ConnectionError('нет сети'))
        client = FleetClient({'Session_id': 'x'}, 'UA', session=session)
        with self.assertLogs(level='WARNING'):
            with self.assertRaises(FleetError):
                client.parks()
        self.assertEqual(session.calls, 7)
        # Обход выгрузки — прежние три секунды на попытку, но без сна после седьмой.
        self.assertEqual(self.pauses, [3.0, 6.0, 9.0, 10.0, 10.0, 10.0])

    def test_server_error_pauses_stop_before_the_error_too(self):
        session = self._Down(self._Status(502))
        client = FleetClient({'Session_id': 'x'}, 'UA', session=session)
        with self.assertRaises(FleetError):
            client._request('GET', '/api/x', park_id=PARK_A, attempts=3)
        self.assertEqual(session.calls, 3)
        self.assertEqual(self.pauses, [2.0, 4.0])

    def test_mailings_client_waits_a_second_per_attempt(self):
        # Повисшее соединение «Рассылок» уже прождало пять секунд — долгая пауза
        # сверху только держит место в общем пределе запросов.
        import requests

        from driver_mailings.client import MailingsClient
        session = self._Down(requests.ConnectionError('нет сети'))
        client = MailingsClient({'Session_id': 'x'}, 'UA', session=session)
        with self.assertLogs(level='WARNING'):
            with self.assertRaises(FleetError):
                client.recipients_count(PARK_A, {})
        self.assertEqual(session.calls, 3)
        self.assertEqual(self.pauses, [1.0, 2.0])


class RefusalPatienceTest(unittest.TestCase):
    """429 не тратит попыток: запрос ждёт и уходит снова, предел — по часам.

    До 28.10.2026 у карточки было четыре попытки, и на выгрузке №52 четыре
    попытки регулярно приходились на четыре отказа подряд — 913 из первых 2 300
    строк уехали в «не проверено» при живом кабинете.
    """

    class _Response:
        def __init__(self, status):
            self.status_code = status
            self.content = b'{}'
            self.headers = {'content-type': 'application/json'}

        def json(self):
            if self.status_code == 429:
                return {'code': 'no_access', 'message': 'No access'}
            return {'driver': {'driver_profile': {'edm_provider': 'Sapar'}}}

    class _Session:
        def __init__(self, statuses):
            self.statuses = list(statuses)
            self.calls = 0
            self.cookies = type('J', (), {'update': lambda self, value: None})()

        def request(self, method, url, headers=None, data=None, timeout=None):
            self.calls += 1
            status = self.statuses.pop(0) if self.statuses else 200
            return RefusalPatienceTest._Response(status)

    def setUp(self):
        self.clock = _FakeClock()
        self._real_time = client_module.time
        client_module.time = self.clock

    def tearDown(self):
        client_module.time = self._real_time

    def test_refusals_do_not_consume_attempts(self):
        session = self._Session([429] * 6 + [200])
        client = FleetClient({'Session_id': 'x'}, 'UA', session=session)
        profile = client.driver_card(PARK_A, _driver_id(1))   # у карточки 4 попытки
        self.assertEqual(profile['edm_provider'], 'Sapar')
        self.assertEqual(session.calls, 7)

    def test_endless_refusals_interrupt_the_walk_not_the_row(self):
        session = self._Session([429] * 100000)
        client = FleetClient({'Session_id': 'x'}, 'UA', session=session)
        with self.assertRaises(FleetThrottled):
            client.driver_card(PARK_A, _driver_id(1))
        self.assertGreaterEqual(self.clock.now - 1000.0, THROTTLE_WAIT_MAX)
        # Следующий запрос не ждёт свои пятнадцать минут — выходит на первом же
        # отказе: кабинет закрылся для всех строк сразу.
        before = session.calls
        with self.assertRaises(FleetThrottled):
            client.driver_card(PARK_A, _driver_id(2))
        self.assertEqual(session.calls, before + 1)

    class _Page(_Response):
        """Страница вместо JSON: адрес после переадресаций и тело HTML."""

        def __init__(self, url, status=200):
            super().__init__(status)
            self.url = url
            self.content = b'<html>...</html>'
            self.headers = {'content-type': 'text/html; charset=utf-8'}

        def json(self):
            raise ValueError('not json')

    class _Scripted:
        """Транспорт по сценарию: ответы готовыми объектами, по порядку."""

        def __init__(self, responses):
            self.responses = list(responses)
            self.calls = 0
            self.cookies = type('J', (), {'update': lambda self, value: None})()

        def request(self, method, url, headers=None, data=None, timeout=None):
            self.calls += 1
            return self.responses.pop(0)

    def test_antirobot_page_is_a_pause_not_an_expired_login(self):
        """Проверка «я не робот» Яндекса (антиробот уводит на /showcaptcha) — это
        «подожди», как 429. Раньше она читалась «сессия протухла»: выгрузку на
        запасной учётке закрывали ошибкой «нужен новый вход» при живом входе."""
        session = self._Scripted([
            self._Page('https://fleet.yandex.kz/showcaptcha?cc=1&retpath=x'),
            self._Response(200),
        ])
        client = FleetClient({'Session_id': 'x'}, 'UA', session=session)
        profile = client.driver_card(PARK_A, _driver_id(1))
        self.assertEqual(profile['edm_provider'], 'Sapar')
        self.assertEqual(session.calls, 2)

    def test_login_page_is_still_an_expired_login_and_says_where(self):
        session = self._Scripted([self._Page('https://passport.yandex.kz/auth?retpath=secret')])
        client = FleetClient({'Session_id': 'x'}, 'UA', session=session)
        with self.assertRaises(FleetSessionExpired) as caught:
            client.driver_card(PARK_A, _driver_id(1))
        self.assertIn('passport.yandex.kz/auth', str(caught.exception))
        self.assertNotIn('secret', str(caught.exception))   # строка запроса — не в текст

    def test_card_of_unknown_shape_is_a_card_error_not_a_crash(self):
        """Не-объект в ответе — FleetError («эту карточку не спросили»): исключение
        не из FleetError проходы карточек не ловят, и оно роняло весь проход."""

        class Shaped(RefusalPatienceTest._Response):
            def __init__(self, payload):
                super().__init__(200)
                self.payload = payload

            def json(self):
                return self.payload

        for payload in ([], {'driver': []}, {'driver': {'driver_profile': 'x'}}):
            session = self._Scripted([Shaped(payload)])
            client = FleetClient({'Session_id': 'x'}, 'UA', session=session)
            with self.assertRaises(FleetError) as caught:
                client.driver_card(PARK_A, _driver_id(1))
            self.assertNotIsInstance(caught.exception, FleetSessionExpired)
        # Нет водителя в ответе — по-прежнему «в этом парке его нет».
        session = self._Scripted([Shaped({'driver': {}})])
        client = FleetClient({'Session_id': 'x'}, 'UA', session=session)
        self.assertIsNone(client.driver_card(PARK_A, _driver_id(1)))

    def test_cards_keep_the_measured_pace(self):
        session = self._Session([])
        client = FleetClient({'Session_id': 'x'}, 'UA', session=session)
        client.driver_card(PARK_A, _driver_id(1))
        started = self.clock.now
        client.driver_card(PARK_A, _driver_id(2))
        self.assertGreaterEqual(self.clock.now - started,
                                client_module.CARD_INTERVAL_START - 1e-6)
        # Список шага не знает — идёт без задержки.
        started = self.clock.now
        client.parks()
        self.assertEqual(self.clock.now, started)


class PacerTest(unittest.TestCase):
    def setUp(self):
        self.clock = _FakeClock()
        self._real_time = client_module.time
        client_module.time = self.clock

    def tearDown(self):
        client_module.time = self._real_time

    def test_starts_are_spaced_by_the_interval(self):
        pacer = Pacer(interval=2.0, floor=1.0, ceiling=4.0)
        pacer.wait()
        first = self.clock.now
        pacer.wait()
        self.assertAlmostEqual(self.clock.now - first, 2.0)

    def test_refusal_slows_and_a_quiet_stretch_recovers_to_the_floor(self):
        pacer = Pacer(interval=2.0, floor=2.0, ceiling=4.0)
        pacer.slower()
        self.assertAlmostEqual(pacer.interval, 2.6)
        for _ in range(CARD_RECOVERY_AFTER - 1):
            pacer.faster()
        self.assertAlmostEqual(pacer.interval, 2.6)        # ещё рано
        pacer.faster()
        self.assertLess(pacer.interval, 2.6)
        for _ in range(CARD_RECOVERY_AFTER * 20):
            pacer.faster()
        self.assertAlmostEqual(pacer.interval, 2.0)        # не ниже пола
        for _ in range(50):
            pacer.slower()
        self.assertAlmostEqual(pacer.interval, 4.0)        # не выше потолка


class CardPoolTest(unittest.TestCase):
    """Две учётки — вдвое больше карточек в минуту; помощница на подхвате."""

    def _drivers(self):
        return {_driver_id(i): {'park': PARK_A, 'provider': '2KZSP'} for i in range(1, 5)}

    def test_cards_are_shared_between_accounts(self):
        drivers = self._drivers()
        main, helper = FakeClient(drivers), FakeClient(drivers)
        pool = engine.CardPool([main, helper])
        for i in range(1, 5):
            self.assertEqual(pool.driver_card(PARK_A, _driver_id(i))['edm_provider'], 'Sapar')
        self.assertEqual(len(main.card_calls), 2)
        self.assertEqual(len(helper.card_calls), 2)
        self.assertEqual(pool.requests_count, 4)
        self.assertEqual(pool.concurrency, 8)

    def test_expired_helper_retires_and_main_answers(self):
        drivers = self._drivers()

        class Dead(FakeClient):
            def driver_card(self, park_id, driver_id):
                self.card_calls.append((park_id, driver_id))
                raise FleetSessionExpired('401')

        main, helper = FakeClient(drivers), Dead(drivers)
        pool = engine.CardPool([main, helper])
        for i in range(1, 5):
            self.assertIsNotNone(pool.driver_card(PARK_A, _driver_id(i)))
        self.assertEqual(len(main.card_calls), 4)
        self.assertEqual(len(helper.card_calls), 1)        # выбыла после первого отказа
        self.assertEqual(pool.concurrency, 4)

    def test_helper_without_access_to_the_park_defers_to_main(self):
        drivers = self._drivers()

        class NoAccess(FakeClient):
            def driver_card(self, park_id, driver_id):
                self.card_calls.append((park_id, driver_id))
                raise FleetAccessDenied('403')

        main, helper = FakeClient(drivers), NoAccess(drivers)
        pool = engine.CardPool([main, helper])
        for i in range(1, 5):
            self.assertIsNotNone(pool.driver_card(PARK_A, _driver_id(i)))
        self.assertEqual(len(main.card_calls), 4)
        # Не выбыла, просто не её парк — и с 27.11.2026 в этом парке её больше не
        # спрашивают: раньше каждая вторая карточка тратила её запрос на 403.
        self.assertEqual(len(helper.card_calls), 1)
        self.assertEqual(pool.concurrency, 4 + helper.concurrency)   # не выбыла

    def test_main_expiry_is_final(self):
        drivers = self._drivers()

        class Dead(FakeClient):
            def driver_card(self, park_id, driver_id):
                raise FleetSessionExpired('401')

        pool = engine.CardPool([Dead(drivers), FakeClient(drivers)])
        with self.assertRaises(FleetSessionExpired):
            for i in range(1, 5):
                pool.driver_card(PARK_A, _driver_id(i))


class PriorKnownTest(unittest.TestCase):
    """Фильтр списка сломан (28.10.2026): настоящий провайдер из прежних выгрузок
    заменяет карточку, «бумажный» — нет (см. engine.SOURCE_PRIOR). С 30.11.2026 это
    только режим «проверять карточкой не всех» (verify_providers явно); по умолчанию
    карточкой проверяется каждая строка, и прежние выгрузки её не заменяют."""

    VERIFY = ('paperdo',)

    class _Cache:
        def __init__(self, known):
            self.known = known
            self.put_rows = []

        def get(self, contractor_ids):
            return {}

        def get_known(self, contractor_ids):
            wanted = set(contractor_ids)
            return {cid: dict(item) for cid, item in self.known.items() if cid in wanted}

        def put(self, rows):
            self.put_rows.extend(rows)

    def _setup(self):
        drivers = {_driver_id(i): {'park': PARK_A, 'provider': '2KZSP' if i % 2 else 'paperdo'}
                   for i in range(1, 25)}
        known_at = datetime(2026, 9, 25, 12, 0, tzinfo=timezone.utc)
        sapar, paper = _driver_id(1), _driver_id(2)
        cache = self._Cache({
            sapar: {'provider_name': 'Sapar', 'park_id': PARK_A, 'checked_at': known_at},
            paper: {'provider_name': 'Бумажный документооборот', 'park_id': PARK_A,
                    'checked_at': known_at},
        })
        client = FakeClient(drivers, provider_filter_broken=True)
        rows = _park_rows(drivers)
        resolution = engine.resolve(rows, client, control_sample=0, card_cache=cache,
                                    verify_providers=self.VERIFY)
        return rows, client, cache, resolution, sapar, paper

    def test_every_row_mode_does_not_take_prior_exports_on_trust(self):
        """По умолчанию (каждая строка карточкой) прежняя выгрузка карточку не
        заменяет: «настоящий провайдер не меняется» опровергли сами данные 30.11."""
        self.VERIFY = engine.VERIFY_ALL
        _rows, client, _cache, resolution, sapar, _paper = self._setup()
        self.assertIn(sapar, {cid for _park, cid in client.card_calls})
        self.assertNotEqual(resolution['results'][sapar]['source'], engine.SOURCE_PRIOR)
        self.assertNotIn('from_prior', resolution['stats'])

    def test_known_real_provider_skips_the_card(self):
        _rows, client, cache, resolution, sapar, paper = self._setup()
        carded = {cid for _park, cid in client.card_calls}
        self.assertNotIn(sapar, carded)
        self.assertIn(paper, carded)                       # «бумажный» мог смениться
        self.assertEqual(len(carded), 23)
        entry = resolution['results'][sapar]
        self.assertEqual(entry['provider_name'], 'Sapar')
        self.assertEqual(entry['source'], engine.SOURCE_PRIOR)
        self.assertIn('25.09.2026', entry['comment'])
        self.assertTrue(entry['full_name'])                # ФИО сегодняшнее, из списка
        self.assertEqual(resolution['stats']['from_prior'], 1)
        self.assertEqual(resolution['results'][paper]['source'], 'карточка')

    def test_card_answers_feed_the_cache(self):
        _rows, _client, cache, _resolution, sapar, paper = self._setup()
        cached = {row[0] for row in cache.put_rows}
        self.assertIn(paper, cached)
        self.assertNotIn(sapar, cached)                    # его не спрашивали
        self.assertEqual(len(cached), 23)

    def test_file_says_where_the_value_came_from(self):
        rows, _client, _cache, resolution, sapar, _paper = self._setup()
        stream = report.build_workbook(rows, resolution, source_name='вход.xlsx')
        workbook = load_workbook(stream)
        context = '\n'.join(str(cell.value or '') for row in workbook['Контекст'].iter_rows()
                            for cell in row)
        self.assertIn('Взято из прежних выгрузок', context)
        sheet = workbook['Водители']
        headers = [cell.value for cell in sheet[1]]
        id_column = headers.index('ID водителя')
        source_column = headers.index('Источник')
        sources = {row[id_column]: row[source_column] for row in sheet.iter_rows(min_row=2, values_only=True)}
        self.assertEqual(sources[sapar], engine.SOURCE_PRIOR)

    def test_without_prior_knowledge_everything_goes_to_cards(self):
        drivers = {_driver_id(i): {'park': PARK_A, 'provider': '2KZSP'} for i in range(1, 25)}
        client = FakeClient(drivers, provider_filter_broken=True)
        resolution = engine.resolve(_park_rows(drivers), client, control_sample=0,
                                    card_cache=self._Cache({}))
        self.assertEqual(len(client.card_calls), 24)
        self.assertNotIn('from_prior', resolution['stats'])
        self.assertTrue(all(entry['provider_name'] == 'Sapar'
                            for entry in resolution['results'].values()))


class ClientPagingTest(unittest.TestCase):
    """Курсорная постраничность — на подменённом транспорте, без сети."""

    class _Response:
        def __init__(self, payload):
            self.status_code = 200
            self._payload = payload

        def json(self):
            return self._payload

    class _Session:
        def __init__(self, pages):
            self.pages = list(pages)
            self.bodies = []
            self.cookies = type('J', (), {'update': lambda self, value: None})()

        def request(self, method, url, headers=None, data=None, timeout=None):
            self.bodies.append(data)
            return ClientPagingTest._Response(self.pages.pop(0))

    def test_pages_until_cursor_runs_out(self):
        pages = [
            {'contractors': [{'id': _driver_id(i)} for i in range(100)], 'cursor': 'c1'},
            {'contractors': [{'id': _driver_id(i)} for i in range(100, 130)], 'cursor': None},
        ]
        session = self._Session(pages)
        client = FleetClient({'Session_id': 'x'}, 'UA', session=session)
        found = client.contractors_all(PARK_A, contractor_ids=[_driver_id(i) for i in range(500)])
        self.assertEqual(len(found), 130)
        self.assertEqual(len(session.bodies), 2)
        self.assertIn('c1', session.bodies[1])
        # Размер страницы остаётся сотней — это ограничение ответа, не запроса.
        self.assertIn('"limit": {}'.format(MAX_BATCH), session.bodies[0])

    def test_whole_list_goes_in_one_request(self):
        session = self._Session([{'contractors': [], 'cursor': None}])
        client = FleetClient({'Session_id': 'x'}, 'UA', session=session)
        client.contractors_all(PARK_A, contractor_ids=[_driver_id(i) for i in range(5000)])
        self.assertEqual(len(session.bodies), 1)
        self.assertIn(_driver_id(4999), session.bodies[0])


class NonJsonAnswerTest(unittest.TestCase):
    """Ответ без JSON — это ДВА разных случая, и путать их нельзя.

    Протухшая сессия отдаёт код 200 и HTML страницы входа. А неверно собранный
    запрос отвечает 400 с пустым телом (измерено на живом кабинете 01.09.2026:
    driver_ids вместо driver_id → 400, application/octet-stream, 0 байт).
    До этой правки оба случая говорили «сессия протухла, нужен новый вход», и
    человека отправляли логиниться заново из-за нашей же ошибки в запросе.
    """

    class _Response:
        def __init__(self, status_code, body=b''):
            self.status_code = status_code
            self.content = body
            self.text = body.decode('utf-8', 'replace')
            self.headers = {'content-type': 'application/octet-stream'}

        def json(self):
            raise ValueError('не JSON')

    class _Session:
        def __init__(self, response):
            self.response = response
            self.cookies = type('J', (), {'update': lambda self, value: None})()

        def request(self, method, url, headers=None, data=None, timeout=None):
            return self.response

    def _client(self, status_code, body=b''):
        session = self._Session(self._Response(status_code, body))
        return FleetClient({'Session_id': 'x'}, 'UA', session=session)

    def test_html_with_200_is_expired_session(self):
        client = self._client(200, b'<html><body>login</body></html>')
        with self.assertRaises(FleetSessionExpired):
            client.parks()

    def test_empty_400_is_our_broken_request(self):
        client = self._client(400)
        with self.assertRaises(FleetError) as caught:
            client.parks()
        self.assertNotIsInstance(caught.exception, FleetSessionExpired)
        self.assertIn('400', str(caught.exception))


class AccessDeniedAnswerTest(unittest.TestCase):
    """403 с JSON — отдельный тип ошибки: обход отличает «нет прав» от «молчит»."""

    class _Response:
        status_code = 403
        content = b'{"code": "access_denied", "message": "Access denied"}'
        headers = {'content-type': 'application/json'}

        def json(self):
            return {'code': 'access_denied', 'message': 'Access denied'}

    class _Session:
        cookies = type('J', (), {'update': lambda self, value: None})()

        def request(self, method, url, headers=None, data=None, timeout=None):
            return AccessDeniedAnswerTest._Response()

    def test_unconfirmed_phone_is_a_login_problem_not_a_closed_park(self):
        """27.11.2026, новая учётка без телефона: список диспетчерских — 200, всё
        остальное — 403 unauthorized_no_phone_confirmed. Это «нужен вход человеком»,
        а не «нет прав на парк»: иначе каждая диспетчерская ушла бы в «нет доступа»."""
        class Blocked(self._Response):
            content = b'{"code": "unauthorized_no_phone_confirmed", "message": "Unauthorized"}'

            def json(self):
                return {'code': 'unauthorized_no_phone_confirmed', 'message': 'Unauthorized'}

        class Session(self._Session):
            def request(self, method, url, headers=None, data=None, timeout=None):
                return Blocked()

        client = FleetClient({'Session_id': 'x'}, 'UA', session=Session())
        for call in (lambda: client.profile(PARK_C),
                     lambda: client.contractors(PARK_C, contractor_ids=[_driver_id(1)])):
            with self.assertRaises(FleetSessionExpired) as caught:
                call()
            self.assertIn('телефон', str(caught.exception))

    def test_json_403_is_access_denied(self):
        client = FleetClient({'Session_id': 'x'}, 'UA', session=self._Session())
        with self.assertRaises(FleetAccessDenied) as caught:
            client.contractors(PARK_C, contractor_ids=[_driver_id(1)])
        # Наследник FleetError с прежним текстом: «Рассылки» узнают свой 403 по
        # '403' in str(error), и для них ничего не изменилось.
        self.assertIsInstance(caught.exception, FleetError)
        self.assertNotIsInstance(caught.exception, FleetSessionExpired)
        self.assertIn('403', str(caught.exception))
        self.assertIn('access_denied', str(caught.exception))


# ── сборка файла ─────────────────────────────────────────────────────────────

class ReportTest(unittest.TestCase):
    def _build(self, **kwargs):
        drivers = {
            _driver_id(1): {'park': PARK_A, 'provider': 'paperdo', 'phone': '77010000001'},
            _driver_id(2): {'park': PARK_A, 'provider': '2KZSP', 'phone': '77010000002'},
            _driver_id(3): {'park': PARK_A, 'provider': 'paperdo', 'phone': '77010000003'},
            _driver_id(4): {'park': PARK_A, 'provider': 'paperdo', 'phone': '77010000004'},
        }
        rows = [{'contractor_id': cid, 'park_id': PARK_A,
                 'source_park_name': 'Парк А', 'row_number': index}
                for index, cid in enumerate(drivers, start=2)]
        resolution = engine.resolve(rows, FakeClient(drivers), control_sample=0)
        stream = report.build_workbook(rows, resolution, source_name='вход.xlsx', **kwargs)
        return rows, resolution, stream

    def test_sheets_and_columns(self):
        _rows, _resolution, stream = self._build()
        workbook = load_workbook(stream)
        self.assertEqual(workbook.sheetnames,
                         ['Контекст', 'Водители', 'Свод по провайдерам', 'Провайдеры по паркам'])
        sheet = workbook['Водители']
        headers = [cell.value for cell in sheet[1]]
        # Все поля из ТЗ #176 на месте.
        for title in ('Название парка', 'ID водителя', 'ФИО', 'Телефон', 'Провайдер ЭДО'):
            self.assertIn(title, headers)

    def test_phone_and_ids_stay_text(self):
        _rows, _resolution, stream = self._build()
        sheet = load_workbook(stream)['Водители']
        phone_column = [cell.value for cell in sheet[1]].index('Телефон') + 1
        cell = sheet.cell(row=2, column=phone_column)
        self.assertEqual(cell.number_format, '@')
        self.assertIsInstance(cell.value, str)

    def test_ignored_errors_patch_targets_drivers_sheet(self):
        """Зелёный уголок «Число сохранено как текст» гасится на листе «Водители»
        (второй в книге), а не на первом — иначе тег уедет в «Контекст»."""
        seen = {}

        def fake_patch(stream, sqref, sheet_path='xl/worksheets/sheet1.xml'):
            seen['sqref'] = sqref
            seen['sheet'] = sheet_path
            return stream

        self._build(text_warning_patch=fake_patch)
        self.assertEqual(seen['sheet'], 'xl/worksheets/sheet2.xml')
        self.assertTrue(seen['sqref'].startswith('B2:'))

    def test_streamed_ignored_errors_land_in_the_drivers_sheet(self):
        """Своя потоковая вставка (30.11.2026): тег встаёт в «Водители» после
        данных и перед </worksheet>, другие листы и части книги не тронуты, книга
        открывается, повторная вставка тега не дублирует."""
        import zipfile
        _rows, _resolution, plain = self._build()
        _rows, _resolution, stream = self._build(text_warning_patch=report.suppress_text_warning)
        book = zipfile.ZipFile(stream)
        sheet = book.read('xl/worksheets/sheet2.xml')
        self.assertEqual(sheet.count(b'<ignoredErrors>'), 1)
        self.assertRegex(sheet, rb'</sheetData>.*<ignoredErrors><ignoredError sqref="B2:E5" '
                                rb'numberStoredAsText="1"/></ignoredErrors></worksheet>$')
        before = zipfile.ZipFile(plain)
        # docProps/core.xml несёт время сохранения с точностью до секунды: две сборки подряд на медленном CI
        # попадают в разные секунды (CI 07.12.2026: 12:24:49 и 12:24:50) — время вычёркиваем, остальное сравниваем.
        import re
        saved_at = re.compile(rb'(<dcterms:(?:created|modified)[^>]*>)[^<]*(</dcterms:)')
        for name in before.namelist():
            if name != 'xl/worksheets/sheet2.xml':
                self.assertEqual(saved_at.sub(rb'\1\2', before.read(name)), saved_at.sub(rb'\1\2', book.read(name)), name)
        again = report.suppress_text_warning(stream, 'B2:E5', sheet_path='xl/worksheets/sheet2.xml')
        self.assertEqual(zipfile.ZipFile(again).read('xl/worksheets/sheet2.xml').count(
            b'<ignoredErrors>'), 1)
        self.assertEqual(load_workbook(again)['Водители'].max_row, 5)

    def test_streamed_insert_survives_chunk_boundaries_and_tail_nodes(self):
        """Маркер </sheetData> разрезан между кусками, а в хвосте стоит узел, который
        по схеме идёт ПОСЛЕ <ignoredErrors> (<drawing>) — тег встаёт перед ним."""
        import zipfile
        from unittest import mock
        body = (b'<worksheet><sheetData>' + b'<row r="1"/>' * 50 + b'</sheetData>'
                b'<pageMargins/><drawing r:id="x"/></worksheet>')
        source = BytesIO()
        with zipfile.ZipFile(source, 'w') as book:
            book.writestr('xl/worksheets/sheet2.xml', body)
            book.writestr('[Content_Types].xml', b'<Types/>')
        for size in (1, 5, 7, 13, 64):
            with mock.patch.object(report, '_CHUNK', size):
                patched = report.suppress_text_warning(BytesIO(source.getvalue()), 'B2:E9',
                                                       sheet_path='xl/worksheets/sheet2.xml')
            sheet = zipfile.ZipFile(patched).read('xl/worksheets/sheet2.xml')
            self.assertEqual(
                sheet, body.replace(b'<drawing', b'<ignoredErrors><ignoredError sqref="B2:E9" '
                                                 b'numberStoredAsText="1"/></ignoredErrors><drawing'),
                size)
            self.assertEqual(zipfile.ZipFile(patched).read('[Content_Types].xml'), b'<Types/>')

    def test_big_file_is_written_without_holding_every_cell(self):
        """28.11.2026: обычная книга openpyxl на 244 616 строк добавляла к памяти
        1,6 ГБ, и Kubernetes 40 раз убил процесс портала (OOMKilled). Потоковая
        сборка держит не ячейки, а строку за строкой: на 6 000 строк — единицы
        мегабайт, тогда как прежняя занимала десятки."""
        import tracemalloc
        rows, results = [], {}
        for index in range(6000):
            cid = _driver_id(10 ** 6 + index)
            rows.append({'contractor_id': cid, 'park_id': PARK_A, 'row_number': index + 2,
                         'source_park_name': 'Парк', 'source_full_name': 'Ф', 'source_phone': ''})
            results[cid] = {'contractor_id': cid, 'park_id': PARK_A, 'provider_id': '2KZSP',
                            'provider_name': 'Sapar', 'full_name': 'Фамилия Имя %d' % index,
                            'phone': '+7701%07d' % index, 'work_status': 'working',
                            'employment_type': 'individual_entrepreneur', 'source': 'list'}
        resolution = {'results': results, 'providers': PROVIDERS, 'park_names': {}}
        tracemalloc.start()
        try:
            stream = report.build_workbook(rows, resolution,
                                           text_warning_patch=report.suppress_text_warning)
            _current, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 12 * 2 ** 20, '{:.1f} МБ'.format(peak / 2 ** 20))
        self.assertEqual(load_workbook(stream, read_only=True)['Водители'].max_row or 6001, 6001)

    def test_control_lines_say_what_the_sample_means(self):
        """Итог контрольной сверки в «Контексте» — простыми словами: при нуле
        расхождений из 1 000 — верхняя граница доли ошибок фильтра; при расхождениях —
        предупреждение с оценкой на весь файл и парами «фильтр → карточка»."""
        def text(check):
            return '\n'.join('{} {}'.format(left, right) for left, right
                             in report._control_lines(check))

        clean = text({'sample': 1000, 'population': 247000, 'checked': 1000, 'matched': 1000,
                      'mismatches': 0, 'mismatched': [], 'pairs': []})
        self.assertIn('у 1000 случайных строк', clean)
        self.assertIn('меньше 0,3 %', clean)
        self.assertNotIn('ВНИМАНИЕ', clean)
        dirty = text({'sample': 1000, 'population': 200000, 'checked': 1000, 'matched': 996,
                      'mismatches': 4, 'mismatched': [{'contractor_id': 'x', 'list': 'Sapar',
                                                       'card': 'Бумажный документооборот'}] * 4,
                      'pairs': [{'list': 'Sapar', 'card': 'Бумажный документооборот',
                                 'count': 4}],
                      'not_found': 2, 'silent': 1})
        self.assertIn('4 (0,4 % от сверенных) — исправлены в файле по карточке', dirty)
        self.assertIn('ВНИМАНИЕ', dirty)
        self.assertIn('~800', dirty)
        self.assertIn('фильтр «Sapar», карточка «Бумажный документооборот» — 4 строк', dirty)
        self.assertIn('Без карточки в этом парке', dirty)
        self.assertIn('Карточка не ответила', dirty)

    def test_verify_lines_when_every_row_is_carded(self):
        """«Контекст» при проверке каждой строки говорит именно это, с числами «что ÷
        что» и тем, чем ошибался фильтр; контрольная сверка тогда «не понадобилась»."""
        text = '\n'.join('{} {}'.format(left, right) for left, right in report._verify_lines({
            'every': True, 'checked': 100, 'blank': 2, 'fixed_total': 5, 'from_cache': 3,
            'silent': 1, 'pairs': [{'list': 'Бухта', 'card': 'Sapar', 'count': 4}]}))
        self.assertIn('каждая строка — прямым запросом карточки', text)
        self.assertIn('102 строк: провайдер подтверждён у 95, исправлен у 5, в карточке пусто у 2',
                      text)
        self.assertIn('фильтр «Бухта», карточка «Sapar» — 4 строк', text)
        self.assertIn('Из карточек за сутки 3 строк', text)
        self.assertIn('НЕ ПРОВЕРЕНО КАРТОЧКОЙ 1 строк', text)
        paper = '\n'.join('{} {}'.format(l, r) for l, r in report._verify_lines({'checked': 10}))
        self.assertIn('Подтверждено карточками 10 строк со значением «Бумажный', paper)
        self.assertNotIn('каждая строка', paper)
        control = report._control_lines({'sample': 1000, 'population': 0, 'checked': 0}, every=True)
        self.assertEqual(len(control), 1)
        self.assertIn('не понадобилась', control[0][1])

    def test_job_list_drops_row_lists_from_stats(self):
        """Список выгрузок опрашивается каждые 5 секунд: перечни исправлений с ID в нём
        не едут (30.11.2026 обзор весил 3,5 МБ, 1,7 МБ — исправления №65)."""
        from fleet_edm import queries
        executed = []

        class Cursor:
            description = []

            def execute(self, sql, params=None):
                executed.append(sql)

            def fetchall(self):
                return []

        queries.list_jobs(Cursor())
        self.assertIn("(j.stats #- '{verify,fixed}' #- '{check,mismatched}') AS stats",
                      executed[0])
        self.assertNotIn('j.stats,', executed[0])

    def test_stored_verify_keeps_count_not_every_row(self):
        from fleet_edm.routes import _compact_verify
        fixed = [{'contractor_id': str(i), 'list': 'Бумажный документооборот', 'card': 'Sapar'}
                 for i in range(15694)]
        compact = _compact_verify({'checked': 37571, 'fixed': fixed, 'blank': 79})
        self.assertEqual(len(compact['fixed']), engine.CONTROL_LIST_LIMIT)
        self.assertEqual(compact['fixed_total'], 15694)
        self.assertEqual((compact['checked'], compact['blank']), (37571, 79))

    def test_context_sheet_states_the_date_and_caveats(self):
        _rows, _resolution, stream = self._build()
        sheet = load_workbook(stream)['Контекст']
        text = '\n'.join(str(cell.value or '') for row in sheet.iter_rows() for cell in row)
        self.assertIn('Дата и время сборки', text)
        self.assertIn('Бумажный документооборот', text)   # оговорка «это выбор, а не пропуск»


# ── какой учёткой идти (12.11.2026) ──────────────────────────────────────────
#
# Своя учётка раздела получала 401 с 03.11.2026, и раздел встал целиком —
# «Выгрузки временно недоступны», выгрузка на 228 строк упала на первом запросе,
# — хотя учётка «Рассылок» была жива и видела больше диспетчерских.

EXPIRED_401 = 'Кабинет Fleet не принял сессию (401). Нужен новый вход.'


class _ParksOnly:
    """Учётка для выбора: на список диспетчерских отвечает как задали и
    помнит, спрашивали ли её вообще."""

    def __init__(self, parks=(PARK_A,), error=None, profile_error=None):
        self._parks = list(parks)
        self.error = error
        self.profile_error = profile_error
        self.parks_calls = 0
        self.profile_parks = []

    def parks(self, park_id=None):
        self.parks_calls += 1
        if self.error is not None:
            raise self.error
        return [{'id': park, 'name': 'Парк ' + park[:2]} for park in self._parks]

    def profile(self, park_id=None):
        self.profile_parks.append(park_id)
        if self.profile_error is not None:
            raise self.profile_error
        return {'user': {'login': 'fake@'}}


def _cookie_row(name, account):
    return {'cookies': [{'name': 'Session_id', 'value': name}], 'user_agent': 'ua',
            'account': account}


def _choose(own, mailings, own_configured=True):
    clients = {'own': own, 'mailings': mailings}
    own_row = _cookie_row('own', 'edm@') if own_configured else {'cookies': []}
    return accounts.choose(
        [(accounts.OWN, own_row), (accounts.MAILINGS, _cookie_row('mailings', 'ooz@'))],
        lambda row: clients[row['cookies'][0]['value']])


class AccountChoiceTest(unittest.TestCase):
    def test_live_own_account_stays_main_and_mailings_only_helps(self):
        own, mailings = _ParksOnly((PARK_A, PARK_B)), _ParksOnly()
        selection = _choose(own, mailings)
        self.assertIs(selection.main, own)
        self.assertEqual(selection.name, accounts.OWN)
        self.assertEqual([park['id'] for park in selection.parks], [PARK_A, PARK_B])
        self.assertEqual(selection.helpers, [mailings])
        self.assertEqual(selection.helper_names, ['ooz@'])
        self.assertTrue(selection.spare)
        self.assertEqual(selection.failures, [])
        # Помощницу заранее не спрашиваем — карточки сами снимут её с прогона.
        self.assertEqual(mailings.parks_calls, 0)

    def test_expired_own_account_hands_the_run_to_mailings(self):
        own = _ParksOnly(error=FleetSessionExpired(EXPIRED_401))
        mailings = _ParksOnly((PARK_A, PARK_B))
        selection = _choose(own, mailings)
        self.assertIs(selection.main, mailings)
        self.assertEqual(selection.name, accounts.MAILINGS)
        self.assertEqual(selection.account, 'ooz@')
        self.assertEqual(len(selection.parks), 2)
        self.assertEqual(selection.helpers, [])
        self.assertFalse(selection.spare)
        self.assertTrue(selection.expired(accounts.OWN))
        self.assertFalse(selection.expired(accounts.MAILINGS))

    def test_unconfigured_own_account_is_skipped_without_a_request(self):
        mailings = _ParksOnly()
        selection = _choose(None, mailings, own_configured=False)
        self.assertIs(selection.main, mailings)
        self.assertEqual(selection.failures, [])
        self.assertFalse(selection.expired(accounts.OWN))

    def test_own_account_without_rights_is_skipped_but_not_called_expired(self):
        own = _ParksOnly(error=FleetAccessDenied('403'))
        mailings = _ParksOnly()
        selection = _choose(own, mailings)
        self.assertIs(selection.main, mailings)
        self.assertFalse(selection.expired(accounts.OWN))
        self.assertEqual([name for name, _error in selection.failures], [accounts.OWN])

    def test_account_with_no_parks_is_not_an_account(self):
        selection = _choose(_ParksOnly(parks=()), _ParksOnly())
        self.assertEqual(selection.name, accounts.MAILINGS)
        self.assertTrue(selection.expired(accounts.OWN))

    def test_nobody_alive_gives_no_main_and_errors_in_order(self):
        selection = _choose(_ParksOnly(error=FleetSessionExpired(EXPIRED_401)),
                            _ParksOnly(error=FleetSessionExpired('401 рассылок')))
        self.assertIsNone(selection.main)
        self.assertEqual([name for name, _error in selection.failures],
                         [accounts.OWN, accounts.MAILINGS])

    def test_network_blink_does_not_switch_accounts(self):
        """Моргнувший кабинет — не умерший вход: ошибка уходит наружу, и
        выгрузка встаёт на подхват той же учёткой, а не меняет её."""
        mailings = _ParksOnly()
        with self.assertRaises(FleetError):
            _choose(_ParksOnly(error=FleetError('HTTP 502')), mailings)
        self.assertEqual(mailings.parks_calls, 0)

    def test_phone_blocked_account_is_not_chosen_main(self):
        """01.12.2026: ooz@ не подтвердила телефон — список диспетчерских ей
        отвечает, профиль — нет. Основной её брать нельзя: первый же запрос обхода
        упадёт, подхват снова выберет её, и выгрузка встанет по кругу при живых
        дополнительных учётках. Берётся следующая, отказ — в failures."""
        blocked = FleetSessionExpired(
            'Кабинет не пускает учётку: у неё не подтверждён телефон.')
        own = _ParksOnly(error=FleetSessionExpired(EXPIRED_401))
        mailings = _ParksOnly((PARK_A, PARK_B), profile_error=blocked)
        extra = _ParksOnly((PARK_B,))
        clients = {'own': own, 'mailings': mailings, 'extra1': extra}
        selection = accounts.choose(
            [(accounts.OWN, _cookie_row('own', 'edm@')),
             (accounts.MAILINGS, _cookie_row('mailings', 'ooz@')),
             ('extra:bot_1@', _cookie_row('extra1', 'bot_1@'))],
            lambda row: clients[row['cookies'][0]['value']])
        self.assertIs(selection.main, extra)
        self.assertEqual(selection.name, 'extra:bot_1@')
        self.assertEqual([name for name, _error in selection.failures],
                         [accounts.OWN, accounts.MAILINGS])
        self.assertTrue(selection.expired(accounts.MAILINGS))
        # Профиль спрашивают в первой диспетчерской из списка этой же учётки.
        self.assertEqual(mailings.profile_parks, [PARK_A])
        self.assertEqual(extra.profile_parks, [PARK_B])

    def test_profile_refusal_without_block_keeps_the_account(self):
        """Нет прав на профиль в этой диспетчерской или моргнула сеть — вход не
        мёртв: список ответил, учётку не меняем."""
        for error in (FleetAccessDenied('403 access_denied'), FleetError('HTTP 502')):
            with self.subTest(error=str(error)):
                own = _ParksOnly(profile_error=error)
                selection = _choose(own, _ParksOnly())
                self.assertIs(selection.main, own)
                self.assertEqual(selection.failures, [])

    def test_resolve_takes_the_already_asked_parks(self):
        drivers = {_driver_id(1): {'park': PARK_A, 'provider': '2KZSP'}}

        class Counting(FakeClient):
            parks_calls = 0

            def parks(self, park_id=None):
                type(self).parks_calls += 1
                return super().parks(park_id)

        client = Counting(drivers)
        result = engine.resolve(_park_rows(drivers), client, control_sample=0,
                                parks=[{'id': PARK_A, 'name': 'Парк A'}])
        self.assertEqual(Counting.parks_calls, 0)
        self.assertEqual(result['results'][_driver_id(1)]['provider_name'], 'Sapar')


class _Expired(FakeClient):
    """Своя учётка 12.11.2026: на любой запрос — 401."""

    def parks(self, park_id=None):
        raise FleetSessionExpired(EXPIRED_401)


class _DiesMidRun(FakeClient):
    """Вход жив на старте и умирает посреди обхода — с этого момента любой запрос,
    и список диспетчерских тоже, отвечает «нужен новый вход»."""

    dead = False

    def parks(self, park_id=None):
        if self.dead:
            raise FleetSessionExpired(EXPIRED_401)
        return super().parks(park_id)

    def contractors_all(self, *args, **kwargs):
        self.dead = True
        raise FleetSessionExpired(EXPIRED_401)


class _PageMidRun(FakeClient):
    """Посреди обхода кабинет один раз отдаёт страницу вместо данных, а вход жив:
    список диспетчерских отвечает как прежде (26.11.2026, шторм отказов)."""

    def contractors_all(self, *args, **kwargs):
        raise FleetSessionExpired('Кабинет Fleet ответил страницей входа вместо данных.')


class RunJobAccountTest(unittest.TestCase):
    """Выгрузка целиком — через ручки раздела, с подставными базой и кабинетом."""

    JOB_ID = 7

    def setUp(self):
        from contextlib import contextmanager
        from unittest import mock

        from flask import Flask

        from fleet_edm import queries as queries_module
        from fleet_edm import routes as routes_module

        self.drivers = {_driver_id(i): {'park': PARK_A, 'provider': '2KZSP'}
                        for i in range(1, 5)}
        self.source = _xlsx([('Парк', PARK_A, cid, 'ФИО', '+77000000000')
                             for cid in self.drivers])
        self.calls = {'finish': [], 'release': [], 'session_error': [], 'session_ok': 0,
                      'extra_marks': [], 'extra_saved': [], 'extra_deleted': []}
        self.own_row = {**_cookie_row('own', 'edm@'), 'parks_count': 86,
                        'last_error': None}
        self.mailings_row = _cookie_row('mailings', 'ooz@')
        # Помощницы по порядку (queries.load_helper_sessions) и строки
        # дополнительных учёток для экрана (queries.extra_status).
        self.helper_rows = [dict(self.mailings_row, kind='mailings')]
        self.extra_rows = []
        self.clients = {}

        class FakeDb:
            @contextmanager
            def _get_cursor(self):
                yield object()

        class Pool:
            def __init__(self):
                self.submitted = []

            def submit(self, fn, *args):
                self.submitted.append((fn, args))

        calls = self.calls
        own_row = self.own_row
        test = self

        def finish_job(cursor, job_id, **kwargs):
            calls['finish'].append(kwargs)

        def mark_session_ok(cursor):
            calls['session_ok'] += 1

        def mark_session_error(cursor, message):
            calls['session_error'].append(message)
            own_row['last_error'] = message

        def session_status(cursor):
            status = {key: value for key, value in own_row.items() if key != 'cookies'}
            status['configured'] = True
            return status

        patches = {
            'access_context': lambda cursor, user_id: {'id': 1, 'name': 'Админ',
                                                       'role': 'super_admin'},
            'orphan_jobs': lambda cursor, instance: {'resume': [self.JOB_ID], 'exhausted': []},
            'claim_job': lambda cursor, job_id, instance, note=None: 1,
            'session_status': session_status,
            'fallback_status': lambda cursor: {'configured': True, 'account': 'ooz@',
                                               'parks_count': 89, 'last_error': None},
            'list_jobs': lambda cursor, limit=50: [],
            'has_running_job': lambda cursor: self.JOB_ID,
            'job_file': lambda cursor, job_id, kind='result': {
                'file_name': 'id per.xlsx', 'content': self.source},
            'load_checkpoint': lambda cursor, job_id: {},
            'load_session': lambda cursor: dict(own_row),
            'load_helper_sessions': lambda cursor: [dict(row) for row in self.helper_rows],
            'extra_status': lambda cursor, with_cookies=False: [
                {key: value for key, value in row.items()
                 if with_cookies or key not in ('cookies', 'user_agent')}
                for row in self.extra_rows],
            'mark_extra_session': lambda cursor, account, error=None, parks_count=None:
                calls['extra_marks'].append((account, error)),
            'save_extra_session': lambda cursor, **kwargs: calls['extra_saved'].append(kwargs),
            'delete_extra_session': lambda cursor, account:
                calls['extra_deleted'].append(account) or account == 'extra1@',
            'update_progress': lambda cursor, job_id, **kwargs: None,
            'save_checkpoint': lambda cursor, job_id, **kwargs: None,
            'load_card_providers': lambda cursor, ids: {},
            'load_known_providers': lambda cursor, ids, max_age_days=None: {},
            'save_card_providers': lambda cursor, rows: None,
            'touch_job': lambda cursor, job_id, instance: {'mine': True, 'status': 'running'},
            'finish_job': finish_job,
            'release_job': lambda cursor, job_id, instance, note=None:
                calls['release'].append(note) or True,
            'mark_session_ok': mark_session_ok,
            'mark_session_error': mark_session_error,
            'drop_checkpoint': lambda cursor, job_id: None,
        }
        for name, fake in patches.items():
            patcher = mock.patch.object(queries_module, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        for name, value in (
                # Сторож брошенных выгрузок в тесте не нужен: выгрузку зовём сами.
                ('SWEEP_FIRST_DELAY', 10 ** 6),
                ('FleetClient', lambda cookies, user_agent=None:
                    test.clients[cookies[0]['value']])):
            patcher = mock.patch.object(routes_module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.pool = Pool()
        app = Flask(__name__)
        app.register_blueprint(routes_module.build_fleet_edm_blueprint(
            db=FakeDb(), require_api_key=lambda handler: handler,
            build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (1, None, None), pool=self.pool))
        self.http = app.test_client()

    def _overview_and_run(self):
        """Экран открывают — сторож находит выгрузку — она идёт в этом потоке."""
        response = self.http.get('/api/fleet_edm/overview')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.pool.submitted), 1)
        run_job, args = self.pool.submitted[0]
        run_job(*args)
        return response.get_json()

    def test_expired_own_account_builds_the_file_with_mailings(self):
        self.clients = {'own': _Expired(self.drivers), 'mailings': FakeClient(self.drivers)}
        self._overview_and_run()
        self.assertEqual(len(self.calls['finish']), 1)
        finished = self.calls['finish'][0]
        self.assertNotIn('error_code', finished)
        self.assertEqual(finished['rows_resolved'], 4)
        self.assertTrue(finished['file_bytes'])
        # Свой вход отмечен протухшим — экран админа это покажет, — и «жив» ему
        # никто не написал: файл собрала запасная.
        self.assertEqual(self.calls['session_error'], [EXPIRED_401])
        self.assertEqual(self.calls['session_ok'], 0)
        self.assertEqual(self.calls['release'], [])

    def test_live_own_account_is_confirmed_alive(self):
        self.clients = {'own': FakeClient(self.drivers), 'mailings': FakeClient(self.drivers)}
        self._overview_and_run()
        self.assertNotIn('error_code', self.calls['finish'][0])
        self.assertEqual(self.calls['session_ok'], 1)
        self.assertEqual(self.calls['session_error'], [])

    def test_own_account_dying_mid_run_goes_back_to_the_queue(self):
        """Умерла посреди обхода, а запасная есть — не «Ошибка», а подхват: он
        начнёт с выбора учётки и пойдёт запасной."""
        self.clients = {'own': _DiesMidRun(self.drivers), 'mailings': FakeClient(self.drivers)}
        self._overview_and_run()
        self.assertEqual(self.calls['finish'], [])
        self.assertEqual(len(self.calls['release']), 1)
        self.assertEqual(self.calls['session_error'], [EXPIRED_401])

    def test_page_mid_run_with_live_login_goes_back_to_the_queue(self):
        """Запасная учётка — единственная, и посреди обхода кабинет отдал страницу
        вместо данных. Список диспетчерских ей отвечает, значит вход жив: не
        «Ошибка · нужен новый вход», а подхват."""
        self.clients = {'own': _Expired(self.drivers), 'mailings': _PageMidRun(self.drivers)}
        self._overview_and_run()
        self.assertEqual(self.calls['finish'], [])
        self.assertEqual(len(self.calls['release']), 1)
        # Свою отметили протухшей ещё на выборе учётки — это правда; запасную
        # раздел протухшей не объявляет.
        self.assertEqual(self.calls['session_error'], [EXPIRED_401])

    def test_only_account_really_dying_mid_run_is_an_honest_error(self):
        self.clients = {'own': _Expired(self.drivers), 'mailings': _DiesMidRun(self.drivers)}
        self._overview_and_run()
        self.assertEqual([call.get('error_code') for call in self.calls['finish']],
                         ['session_expired'])
        self.assertEqual(self.calls['release'], [])

    def test_both_accounts_dead_is_still_an_honest_error(self):
        self.clients = {'own': _Expired(self.drivers), 'mailings': _Expired(self.drivers)}
        self._overview_and_run()
        self.assertEqual([call.get('error_code') for call in self.calls['finish']],
                         ['session_expired'])
        self.assertEqual(self.calls['release'], [])

    # ── дополнительные учётки (27.11.2026) ───────────────────────────────────

    def _extra(self, name, account):
        row = dict(_cookie_row(name, account), kind='extra')
        self.helper_rows.append(row)
        self.extra_rows.append({**row, 'parks_count': 89, 'last_error': None})
        return row

    def test_extra_accounts_share_the_cards(self):
        """Карточки делят все живые учётки: у каждой свой лимит ~22 в минуту."""
        self.drivers = {_driver_id(i): {'park': PARK_A, 'provider': 'paperdo'}
                        for i in range(1, 13)}
        self.source = _xlsx([('Парк', PARK_A, cid, 'ФИО', '+77000000000')
                             for cid in self.drivers])
        self._extra('extra1', 'extra1@')
        self._extra('extra2', 'extra2@')
        self.clients = {name: FakeClient(self.drivers)
                        for name in ('own', 'mailings', 'extra1', 'extra2')}
        self._overview_and_run()
        self.assertNotIn('error_code', self.calls['finish'][0])
        asked = {name: len(client.card_calls) for name, client in self.clients.items()}
        self.assertTrue(all(count > 0 for count in asked.values()), asked)
        self.assertEqual(sum(asked.values()), 12)        # каждая «бумажная» — один раз

    def test_extra_account_carries_the_run_when_others_are_dead(self):
        self.helper_rows = [dict(self.mailings_row, kind='mailings')]
        self._extra('extra1', 'extra1@')
        self.clients = {'own': _Expired(self.drivers), 'mailings': _Expired(self.drivers),
                        'extra1': FakeClient(self.drivers)}
        self._overview_and_run()
        self.assertEqual(len(self.calls['finish']), 1)
        self.assertNotIn('error_code', self.calls['finish'][0])
        self.assertEqual(self.calls['finish'][0]['rows_resolved'], 4)

    def test_dead_extra_account_is_marked_in_its_row(self):
        """Мёртвая на выборе учётки дополнительная — в её строку: до нового входа
        выгрузки ею не ходят, а админ видит, какую перезайти."""
        self._extra('extra1', 'extra1@')
        self.clients = {'own': _Expired(self.drivers), 'mailings': _Expired(self.drivers),
                        'extra1': _Expired(self.drivers)}
        self._overview_and_run()
        self.assertEqual([account for account, _error in self.calls['extra_marks']],
                         ['extra1@'])
        self.assertEqual([call.get('error_code') for call in self.calls['finish']],
                         ['session_expired'])

    def test_account_connected_mid_run_joins_the_running_export(self):
        """Учётку подключили, когда выгрузка уже шла (27.11.2026, №65): её карточки
        начинаются в этом же прогоне. Клиент на каждую учётку создаётся один раз —
        уже занятые (основная, помощницы) второй копией не встают."""
        from unittest import mock

        from fleet_edm import engine as engine_module
        from fleet_edm import routes as routes_module

        self.drivers = {_driver_id(i): {'park': PARK_A, 'provider': 'paperdo'}
                        for i in range(1, 25)}
        self.source = _xlsx([('Парк', PARK_A, cid, 'ФИО', '+77000000000')
                             for cid in self.drivers])
        cards_started = threading.Event()

        class Marking(FakeClient):
            def driver_card(self, park_id, driver_id):
                cards_started.set()
                return super().driver_card(park_id, driver_id)

        # Как у №65: своя мертва, выгрузка идёт одной учёткой «Рассылок» — без
        # помощниц, то есть и без пула, если его не завести заранее.
        self.clients = {'own': _Expired(self.drivers), 'mailings': Marking(self.drivers),
                        'extra1': FakeClient(self.drivers)}
        at_start = [dict(self.mailings_row, kind='mailings')]
        # Учётку подключают, когда карточки уже пошли.
        later = at_start + [dict(_cookie_row('extra1', 'extra1@'), kind='extra')]

        def load_helper_sessions(cursor):
            return [dict(row) for row in (later if cards_started.is_set() else at_start)]

        made = []

        def make_client(cookies, user_agent=None):
            made.append(cookies[0]['value'])
            return self.clients[cookies[0]['value']]

        from fleet_edm import queries as queries_module
        for target, name, value in (
                (queries_module, 'load_helper_sessions', load_helper_sessions),
                (routes_module, 'FleetClient', make_client),
                (engine_module, 'HELPERS_TOP_UP_SECONDS', 0)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self._overview_and_run()
        self.assertNotIn('error_code', self.calls['finish'][0])
        self.assertGreater(len(self.clients['extra1'].card_calls), 0)
        self.assertEqual(sorted(made), ['extra1', 'mailings', 'own'])
        asked = sum(len(client.card_calls) for client in self.clients.values())
        self.assertEqual(asked, 24)                      # каждая «бумажная» — один раз
        self.assertEqual(self.calls['finish'][0]['requests_count'],
                         sum(client.requests_count for client in self.clients.values()))

    def test_phone_blocked_only_account_mid_run_is_an_honest_error(self):
        """Учётку кабинет посреди обхода перестал пускать никуда, кроме списка
        диспетчерских (не подтверждён телефон). Список ей отвечает, но вход —
        мёртв: не подхват по кругу до «слишком много перезапусков», а честное
        «нужен вход»."""
        blocked = FleetSessionExpired('Кабинет не пускает учётку: у неё не подтверждён телефон.')

        class PhoneBlocked(FakeClient):
            def contractors_all(self, *args, **kwargs):
                raise blocked

            def profile(self, park_id=None):
                raise blocked

        self.clients = {'own': _Expired(self.drivers), 'mailings': PhoneBlocked(self.drivers)}
        self._overview_and_run()
        self.assertEqual([call.get('error_code') for call in self.calls['finish']],
                         ['session_expired'])
        self.assertEqual(self.calls['release'], [])

    def test_phone_blocked_mailings_gives_way_to_a_live_extra(self):
        """01.12.2026, №68 и №69: своя мертва, ooz@ не подтвердила телефон, пять
        дополнительных живы. Раньше выбор брал ooz@ (список ей отвечает), обход
        падал, подхват снова брал её — полчаса по кругу. Теперь файл собирает
        живая дополнительная с первой попытки, на подхват ничего не уходит."""
        blocked = FleetSessionExpired('Кабинет не пускает учётку: у неё не подтверждён телефон.')

        class PhoneBlocked(FakeClient):
            def contractors_all(self, *args, **kwargs):
                raise blocked

            def profile(self, park_id=None):
                raise blocked

        self._extra('extra1', 'bot_1@')
        mailings = PhoneBlocked(self.drivers)
        self.clients = {'own': _Expired(self.drivers), 'mailings': mailings,
                        'extra1': FakeClient(self.drivers)}
        self._overview_and_run()
        self.assertEqual(len(self.calls['finish']), 1)
        finished = self.calls['finish'][0]
        self.assertNotIn('error_code', finished)
        self.assertEqual(finished['rows_resolved'], 4)
        self.assertEqual(self.calls['release'], [])

    def test_helper_dying_mid_run_is_marked_and_the_run_goes_on(self):
        self.drivers = {_driver_id(i): {'park': PARK_A, 'provider': 'paperdo'}
                        for i in range(1, 13)}
        self.source = _xlsx([('Парк', PARK_A, cid, 'ФИО', '+77000000000')
                             for cid in self.drivers])
        self._extra('extra1', 'extra1@')

        class CardsExpire(FakeClient):
            def driver_card(self, park_id, driver_id):
                raise FleetSessionExpired(EXPIRED_401)

        self.clients = {'own': FakeClient(self.drivers), 'mailings': FakeClient(self.drivers),
                        'extra1': CardsExpire(self.drivers)}
        self._overview_and_run()
        self.assertNotIn('error_code', self.calls['finish'][0])
        self.assertEqual([account for account, _error in self.calls['extra_marks']],
                         ['extra1@'])

    def _post_account(self, account, cookie='new'):
        class Checkable(FakeClient):
            def check(self):
                return {'account': account, 'parks_count': 89}

        self.clients = {cookie: Checkable(self.drivers)}
        return self.http.post('/api/fleet_edm/accounts', json={
            'cookies': [{'name': 'Session_id', 'value': cookie}], 'user_agent': 'ua'})

    def test_account_is_added_by_its_login(self):
        response = self._post_account('extra9@')
        self.assertEqual(response.status_code, 200, response.get_json())
        self.assertEqual(response.get_json()['account'], 'extra9@')
        self.assertEqual([call['account'] for call in self.calls['extra_saved']], ['extra9@'])

    def test_same_account_twice_is_refused(self):
        """Одна учётка дважды — два темпа на один лимит, то есть отказы кабинета
        вместо ускорения."""
        for account in ('EDM@', 'ooz@'):            # своя (регистр не важен) и «Рассылок»
            response = self._post_account(account)
            self.assertEqual(response.status_code, 409, account)
            self.assertEqual(response.get_json()['code'], 'ACCOUNT_TAKEN')
        self.assertEqual(self.calls['extra_saved'], [])

    def test_account_removal(self):
        self.assertEqual(self.http.delete('/api/fleet_edm/accounts/extra1@').status_code, 200)
        self.assertEqual(self.http.delete('/api/fleet_edm/accounts/nobody@').status_code, 404)
        self.assertEqual(self.calls['extra_deleted'], ['extra1@', 'nobody@'])

    def test_link_check_checks_every_extra_account(self):
        class Checkable(FakeClient):
            def __init__(self, drivers, account, error=None):
                super().__init__(drivers)
                self.account, self.error = account, error

            def check(self):
                if self.error:
                    raise self.error
                return {'account': self.account, 'parks_count': 89}

        self._extra('extra1', 'extra1@')
        self._extra('extra2', 'extra2@')
        self.clients = {'own': Checkable(self.drivers, 'edm@'),
                        'extra1': Checkable(self.drivers, 'extra1@'),
                        'extra2': Checkable(self.drivers, 'extra2@',
                                            FleetSessionExpired(EXPIRED_401))}
        data = self.http.post('/api/fleet_edm/session/check').get_json()
        self.assertTrue(data['alive'])
        self.assertEqual(self.calls['extra_marks'],
                         [('extra1@', None), ('extra2@', EXPIRED_401)])

    def test_section_head_gets_the_count_but_not_the_logins(self):
        """Глава СЗоВ открывает раздел, но учётки кабинета — не его: логины и
        управление — только глобальным админам (access.can_manage_session)."""
        from unittest import mock

        from fleet_edm import queries as queries_module
        self._extra('extra1', 'extra1@')
        head = {'id': 3, 'name': 'Глава', 'role': 'admin', 'is_department_head': True,
                'headed_department_code': 'szov'}
        with mock.patch.object(queries_module, 'access_context', lambda cursor, user_id: head):
            data = self.http.get('/api/fleet_edm/overview').get_json()
            self.assertEqual(data['extra_accounts'], {'total': 1, 'alive': 1})
            self.assertIsNone(data['accounts'])
            self.assertEqual(self._post_account('extra9@').status_code, 403)
            self.assertEqual(self.http.delete('/api/fleet_edm/accounts/extra1@').status_code, 403)
            self.assertEqual(self.http.get('/api/fleet_edm/accounts').status_code, 403)
        self.assertEqual(self.calls['extra_saved'], [])
        self.assertEqual(self.calls['extra_deleted'], [])

    def test_overview_counts_extra_accounts_for_everyone(self):
        self._extra('extra1', 'extra1@')
        self.extra_rows.append({'account': 'dead@', 'parks_count': 89,
                                'last_error': EXPIRED_401})
        data = self.http.get('/api/fleet_edm/overview').get_json()
        self.assertEqual(data['extra_accounts'], {'total': 2, 'alive': 1})
        self.assertEqual([row['account'] for row in data['accounts']], ['extra1@', 'dead@'])
        self.assertNotIn('cookies', data['accounts'][0])

    # ── учётка «Рассылок» отвязана от выгрузок (решение владельца 02.12.2026) ──
    #
    # Это единственная учётка с правом рассылки во всех диспетчерских; под
    # выгрузками 01.12 через неё ушло ~14 тысяч запросов, а 30.11 Яндекс уже
    # требовал подтвердить её телефон. Строка «Рассылок» в базе при этом жива
    # (fallback_status в стенде отвечает «настроена») — раздел не должен её брать.

    def test_overview_no_longer_offers_the_mailings_account(self):
        self.own_row['last_error'] = EXPIRED_401
        data = self.http.get('/api/fleet_edm/overview').get_json()
        self.assertIsNone(data['fallback'])

    def test_upload_without_own_and_extra_accounts_is_refused(self):
        from unittest import mock

        from fleet_edm import queries as queries_module
        with mock.patch.object(queries_module, 'session_status',
                               lambda cursor: {'configured': False}):
            response = self.http.post('/api/fleet_edm/jobs', data={
                'file': (BytesIO(self.source), 'ids.xlsx')}, content_type='multipart/form-data')
        self.assertEqual(response.status_code, 503, response.get_json())
        self.assertEqual(response.get_json()['code'], 'SESSION_NOT_CONFIGURED')

    def test_link_check_does_not_ask_the_mailings_account(self):
        class Checkable(FakeClient):
            def __init__(self, drivers, account, error=None):
                super().__init__(drivers)
                self.account, self.error, self.checked = account, error, 0

            def check(self):
                self.checked += 1
                if self.error:
                    raise self.error
                return {'account': self.account, 'parks_count': 89}

        mailings = Checkable(self.drivers, 'ooz@')
        self.clients = {'own': Checkable(self.drivers, 'edm@', FleetSessionExpired(EXPIRED_401)),
                        'mailings': mailings}
        data = self.http.post('/api/fleet_edm/session/check').get_json()
        self.assertFalse(data['alive'])
        self.assertIsNone(data['fallback'])
        self.assertEqual(mailings.checked, 0)

    def test_mailings_account_cannot_come_back_as_an_extra_one(self):
        response = self._post_account('OOZ@')
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.get_json()['code'], 'ACCOUNT_TAKEN')
        self.assertIn('«Рассылки»', response.get_json()['error'])
        self.assertEqual(self.calls['extra_saved'], [])


class HelperSessionsTest(unittest.TestCase):
    """queries.load_helper_sessions — кем выгрузки (и активация удалённого КЦ) ходят
    в кабинет кроме своей учётки: только дополнительными, без учётки «Рассылок»."""

    class _Cursor:
        def __init__(self, tables):
            self.tables = tables
            self.sql = []

        def execute(self, sql, params=None):
            self.sql.append(sql)

        def fetchone(self):
            return (self.tables,)

    def _load(self, cursor, extras):
        from unittest import mock

        from fleet_edm import queries as queries_module
        with mock.patch.object(queries_module, 'extra_sessions',
                               lambda cur, with_cookies=False: [dict(row) for row in extras]):
            return queries_module.load_helper_sessions(cursor)

    def test_only_live_extra_accounts_and_never_the_mailings_one(self):
        cursor = self._Cursor('fleet_edm_extra_sessions')
        rows = self._load(cursor, [
            {'account': 'bot_1@', 'cookies': [{'name': 'Session_id', 'value': '1'}]},
            {'account': 'bot_3@', 'cookies': [{'name': 'Session_id', 'value': '3'}],
             'last_error': EXPIRED_401},
            {'account': 'bot_9@', 'cookies': []},
        ])
        self.assertEqual([(row['account'], row['kind']) for row in rows], [('bot_1@', 'extra')])
        self.assertFalse(any('driver_mailing_session' in sql for sql in cursor.sql), cursor.sql)

    def test_without_the_extra_table_there_are_no_helpers(self):
        self.assertEqual(self._load(self._Cursor(None), [{'account': 'x', 'cookies': [1]}]), [])


# ── мелочи, на которых уже обжигались ────────────────────────────────────────

class HelpersTest(unittest.TestCase):
    def test_upload_name_keeps_cyrillic(self):
        # secure_filename съедает кириллицу целиком, и «Нет провайдера.xlsx»
        # превращается в «.xlsx» — в списке выгрузок такое имя бесполезно.
        self.assertEqual(_safe_name('Нет провайдера 18.08.xlsx'), 'Нет провайдера 18.08.xlsx')
        self.assertNotIn('/', _safe_name('../../etc/passwd.xlsx'))

    def test_provider_name_is_stripped(self):
        # Справочник кабинета отдаёт «Partners Pay\n» — без strip сверка с
        # карточкой даёт ложные расхождения.
        self.assertEqual(FleetClient.card_provider({'edm_provider': 'Partners Pay\n'}),
                         'Partners Pay')
        self.assertEqual(FleetClient.card_provider({}), '')

    def test_cookies_accepted_in_both_shapes(self):
        as_list = FleetClient._normalize_cookies([{'name': 'Session_id', 'value': 'x'}])
        as_dict = FleetClient._normalize_cookies({'Session_id': 'x'})
        self.assertEqual(as_list, as_dict)


# ── дата смены провайдера (IC-371) ───────────────────────────────────────────

class ProviderChangedAtTest(unittest.TestCase):
    """IC-371 (10.12.2026): кабинет завёл в карточке водителя дату выбора провайдера —
    driver_profile.edm_provider_changed_at, под провайдером он пишет «Выбран 5 декабря
    2026». Робот берёт её из каждой карточки, которую спрашивает, и кладёт в файл
    колонкой «Дата смены провайдера» сразу после «Провайдера ЭДО»."""

    def _drivers(self):
        return {
            _driver_id(1): {'park': PARK_A, 'provider': '2KZSP', 'changed_at': '2026-12-05'},
            # Кабинет читает поле Temporal.PlainDate.from — дата как записана, без пояса.
            _driver_id(2): {'park': PARK_A, 'provider': 'paperdo',
                            'changed_at': '2026-11-30T23:30:00-05:00'},
            _driver_id(3): {'park': PARK_A, 'provider': '2KZVZ'},          # даты в карточке нет
            _driver_id(4): {'park': PARK_A, 'provider': 'paperdo',
                            'employment_type': 'park_employee'},
        }

    def _sheet(self, rows, resolution):
        workbook = load_workbook(report.build_workbook(rows, resolution, source_name='вход.xlsx'))
        sheet = workbook['Водители']
        headers = [cell.value for cell in sheet[1]]
        id_column = headers.index('ID водителя') + 1
        date_column = headers.index('Дата смены провайдера') + 1
        cells = {sheet.cell(row=index, column=id_column).value:
                 sheet.cell(row=index, column=date_column)
                 for index in range(2, sheet.max_row + 1)}
        context = {row[0]: row[1] for row in workbook['Контекст'].iter_rows(values_only=True)}
        return headers, cells, context

    def test_card_date_is_read_as_the_cabinet_shows_it(self):
        day = FleetClient.card_provider_changed_at
        self.assertEqual(day({'edm_provider_changed_at': '2026-12-05'}), '2026-12-05')
        self.assertEqual(day({'edm_provider_changed_at': '2026-12-05T10:11:12+03:00'}), '2026-12-05')
        self.assertEqual(day({'edm_provider_changed_at': '2026-12-05T23:30:00-05:00'}), '2026-12-05')
        self.assertEqual(day({'edm_provider_changed_at': ' 2026-12-05 '}), '2026-12-05')
        # Нет даты или не дата — честная пустота, а не выдуманное число.
        for value in (None, '', 'вчера', '2026-02-31', '20261205', '2026-12-051', 20261205,
                      {'value': '2026-12-05'}):
            self.assertEqual(day({'edm_provider_changed_at': value}), '', value)
        self.assertEqual(day({}), '')
        self.assertEqual(day(None), '')

    def test_every_checked_row_carries_the_card_date_into_the_file(self):
        import json
        drivers = self._drivers()
        rows = _park_rows(drivers)
        result = engine.resolve(rows, FakeClient(drivers), control_sample=0)
        dates = {cid: entry.get('provider_changed_at') for cid, entry in result['results'].items()}
        self.assertEqual(dates, {_driver_id(1): '2026-12-05', _driver_id(2): '2026-11-30',
                                 _driver_id(3): '', _driver_id(4): ''})
        json.dumps(result['results'])         # строка уезжает в контрольную точку (JSONB)

        headers, cells, context = self._sheet(rows, result)
        self.assertEqual(headers[headers.index('Провайдер ЭДО') + 1], 'Дата смены провайдера')
        first = cells[_driver_id(1)]
        self.assertEqual(first.value, datetime(2026, 12, 5))      # настоящая дата, не текст
        self.assertEqual(first.number_format, 'dd.mm.yyyy')
        self.assertEqual(cells[_driver_id(2)].value, datetime(2026, 11, 30))
        self.assertIsNone(cells[_driver_id(3)].value)
        self.assertIsNone(cells[_driver_id(4)].value)
        self.assertEqual(context['Дата смены провайдера'], 'есть у 2 строк — из карточки водителя')
        self.assertIn('Дата смены провайдера — из карточки водителя.', context)

    def test_rows_added_by_card_lookup_carry_the_date(self):
        # Мелкий парк (меньше CARDS_CHEAPER_BELOW строк) спрашивается карточкой сразу.
        drivers = {_driver_id(9): {'park': PARK_B, 'provider': '2KZSP', 'changed_at': '2026-12-01'}}
        result = engine.resolve(_park_rows(drivers), FakeClient(drivers), control_sample=0)
        entry = result['results'][_driver_id(9)]
        self.assertEqual((entry['source'], entry['provider_changed_at']), ('карточка', '2026-12-01'))

    def test_control_check_rows_carry_the_date(self):
        # «Карточкой только Бумажный» — остальные строки остаются ответом фильтра и
        # получают дату из контрольной сверки.
        drivers = {_driver_id(i): {'park': PARK_A, 'provider': '2KZSP', 'changed_at': '2026-10-0%d' % i}
                   for i in range(1, 5)}
        result = engine.resolve(_park_rows(drivers), FakeClient(drivers), control_sample=10,
                                verify_providers=('paperdo',))
        self.assertEqual(result['check']['checked'], 4)
        for i in range(1, 5):
            self.assertEqual(result['results'][_driver_id(i)]['provider_changed_at'],
                             '2026-10-0%d' % i)

    def test_card_cache_keeps_the_date_for_rows_confirmed_without_a_card(self):
        # Только ИП: сотрудника парка обход добирает карточкой мимо суточного кеша —
        # так было и до IC-371, тест про кеш подтверждений.
        drivers = {cid: info for cid, info in self._drivers().items() if cid != _driver_id(4)}
        rows = _park_rows(drivers)
        cache = VerifyByCardTest._Cache()
        engine.resolve(rows, FakeClient(drivers), control_sample=0, card_cache=cache)
        self.assertEqual(cache.store[_driver_id(1)],
                         {'provider_name': 'Sapar', 'provider_changed_at': '2026-12-05'})
        self.assertEqual(cache.store[_driver_id(3)]['provider_changed_at'], '')

        client = FakeClient(drivers)
        second = engine.resolve(rows, client, control_sample=0, card_cache=cache)
        self.assertEqual(client.card_calls, [])
        self.assertEqual(second['verify']['from_cache'], 3)
        self.assertEqual(second['results'][_driver_id(1)]['provider_changed_at'], '2026-12-05')
        self.assertEqual(second['results'][_driver_id(2)]['provider_changed_at'], '2026-11-30')

    def test_prior_rows_take_the_date_from_the_same_card(self):
        drivers = {_driver_id(i): {'park': PARK_A, 'provider': '2KZSP'} for i in range(1, 25)}
        known = {_driver_id(1): {'provider_name': 'Sapar', 'park_id': PARK_A,
                                 'checked_at': datetime(2026, 12, 1, tzinfo=timezone.utc),
                                 'provider_changed_at': '2026-09-15'}}
        resolution = engine.resolve(_park_rows(drivers), FakeClient(drivers, provider_filter_broken=True),
                                    control_sample=0, card_cache=PriorKnownTest._Cache(known),
                                    verify_providers=('paperdo',))
        entry = resolution['results'][_driver_id(1)]
        self.assertEqual((entry['source'], entry['provider_changed_at']),
                         (engine.SOURCE_PRIOR, '2026-09-15'))

    def test_report_leaves_a_broken_date_empty(self):
        cid = _driver_id(5)
        rows = [{'contractor_id': cid, 'park_id': PARK_A}]
        resolution = {'results': {cid: {'contractor_id': cid, 'park_id': PARK_A, 'provider_id': '2KZSP',
                                        'provider_name': 'Sapar', 'provider_changed_at': 'вчера',
                                        'source': engine.SOURCE_VERIFIED}},
                      'providers': PROVIDERS, 'park_names': {}}
        _headers, cells, context = self._sheet(rows, resolution)
        self.assertIsNone(cells[cid].value)
        self.assertEqual(context['Дата смены провайдера'], 'есть у 0 строк — из карточки водителя')

    def test_rows_checked_before_the_date_are_named_not_hidden(self):
        """Выгрузка шла во время выкладки и продолжилась с контрольной точки: у строк,
        проверенных карточкой ДО IC-371, поля даты нет вовсе. Пустая ячейка у них — не «в
        карточке даты нет», и «Контекст» говорит это числом с подсказкой «Собрать заново»;
        строка, где дату спросили и её нет, в это число не входит."""
        old, asked, listed = _driver_id(6), _driver_id(7), _driver_id(8)
        rows = [{'contractor_id': cid, 'park_id': PARK_A} for cid in (old, asked, listed)]
        base = {'park_id': PARK_A, 'provider_id': '2KZSP', 'provider_name': 'Sapar'}
        resolution = {'results': {
            old: dict(base, contractor_id=old, source=engine.SOURCE_VERIFIED),
            asked: dict(base, contractor_id=asked, source=engine.SOURCE_VERIFIED, provider_changed_at=''),
            listed: dict(base, contractor_id=listed, source='список'),  # карточка молчала — своя строка
        }, 'providers': PROVIDERS, 'park_names': {}}
        _headers, _cells, context = self._sheet(rows, resolution)
        self.assertTrue(context['ДАТУ СМЕНЫ ПРОВАЙДЕРА НЕ СПРАШИВАЛИ'].startswith('1 строк:'))
        self.assertIn('«Собрать заново»', context['ДАТУ СМЕНЫ ПРОВАЙДЕРА НЕ СПРАШИВАЛИ'])

        resolution['results'][old]['provider_changed_at'] = '2026-12-02'
        _headers, _cells, context = self._sheet(rows, resolution)
        self.assertNotIn('ДАТУ СМЕНЫ ПРОВАЙДЕРА НЕ СПРАШИВАЛИ', context)


class CardCacheQueriesTest(unittest.TestCase):
    """Кеш карточек в базе (fleet_edm.queries) без базы: что пишется и что читается."""

    class _Cursor:
        def __init__(self, rows=()):
            self.rows = list(rows)
            self.sql = []

        def execute(self, sql, params=None):
            self.sql.append(sql)

        def fetchall(self):
            return list(self.rows)

    def test_save_marks_rows_whose_date_was_read(self):
        from unittest import mock
        from fleet_edm import queries
        seen = {}

        def fake_execute_values(cursor, sql, values, template=None, page_size=100):
            seen.update(sql=sql, values=values, template=template)

        with mock.patch.object(queries, 'execute_values', fake_execute_values):
            queries.save_card_providers(object(), [
                ('a' * 32, PARK_A, 'Sapar', '2026-12-05'),
                ('b' * 32, PARK_A, 'Sapar', ''),          # дату читали — в карточке её нет
                ('c' * 32, None, 'Sapar'),                # без даты — не подтверждение для файла
            ])
        self.assertEqual(seen['values'], [
            ('a' * 32, PARK_A, 'Sapar', '2026-12-05', True),
            ('b' * 32, PARK_A, 'Sapar', None, True),
            ('c' * 32, None, 'Sapar', None, False),
        ])
        self.assertIn('%s::date', seen['template'])
        self.assertIn('changed_at_read = EXCLUDED.changed_at_read', seen['sql'])

    def test_cache_gives_only_rows_with_the_date_read(self):
        from datetime import date
        from fleet_edm import queries
        cursor = self._Cursor([('a' * 32, 'Sapar', date(2026, 12, 5)), ('b' * 32, 'Sapar', None)])
        known = queries.load_card_providers(cursor, ['a' * 32, 'b' * 32])
        self.assertIn('AND changed_at_read', cursor.sql[0])
        self.assertEqual(known, {
            'a' * 32: {'provider_name': 'Sapar', 'provider_changed_at': '2026-12-05'},
            'b' * 32: {'provider_name': 'Sapar', 'provider_changed_at': ''},
        })

    def test_known_providers_bring_the_date_as_text(self):
        from datetime import date
        from fleet_edm import queries
        checked = datetime(2026, 12, 1, tzinfo=timezone.utc)
        cursor = self._Cursor([('a' * 32, 'Sapar', PARK_A, checked, date(2026, 9, 15))])
        known = queries.load_known_providers(cursor, ['a' * 32], max_age_days=35)
        self.assertEqual(known['a' * 32]['provider_changed_at'], '2026-09-15')
        self.assertEqual(known['a' * 32]['checked_at'], checked)


if __name__ == '__main__':
    unittest.main()
