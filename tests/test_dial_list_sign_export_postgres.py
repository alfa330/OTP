# -*- coding: utf-8 -*-
"""Необязательная проверка настоящим SQL: DIAL_LIST_TEST_PORT — порт локального Postgres.

«Детальный отчёт по подписанию» (владелец, 11.12.2026; dial_list/sign_export.py) на настоящей схеме раздела
(dial_list.schema): запрос журнала руководителя на базе месяца + звонки, итоги и документы водителя. Главное, что
проверяется, — файл говорит то же, что экран: число водителей каждого статуса равно строке блока «Документы»
(analytics.department_analytics на тех же данных), успешки и «сами» — плитке «Успешки», лист «По городам» — картинке в
Telegram (sign_report). И то, чего строковые тесты не видят: база месяца (исключённый не из списка — мимо, тестовые
номера, чужой месяц и отдел — мимо), последний ВЫБРАННЫЙ итог не стирается недозвоном, отменённый звонок — не звонок,
короткий разговор и сообщение сети — не разговор, порядок по городу и ФИО.

Ни боевых учёток, ни импорта приложения: только 127.0.0.1, своя схема со случайным именем, в конце она удаляется:

    DIAL_LIST_TEST_PORT=55441 python -m pytest tests/test_dial_list_sign_export_postgres.py

Люди, номера и ИИН выдуманы.
"""
import contextlib
import json
import os
import sys
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest
from openpyxl import load_workbook

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dial_list import analytics as dial_analytics  # noqa: E402
from dial_list import schema as dial_schema  # noqa: E402
from dial_list import service as dial_service  # noqa: E402
from dial_list import sign_export as SE  # noqa: E402
from dial_list import sign_report  # noqa: E402

PORT = os.environ.get('DIAL_LIST_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (DIAL_LIST_TEST_PORT)')

RCC, TEZ = 1954, 560
OWN, SECOND = 520, 521
ALMATY = timezone(timedelta(hours=5))
DEC, NOV = date(2026, 12, 1), date(2026, 11, 1)

BASE_DDL = '''
    CREATE TABLE departments (id integer PRIMARY KEY, name text NOT NULL, code text,
                              is_active boolean DEFAULT TRUE);
    CREATE TABLE test_phone_numbers (phone_key varchar(10) UNIQUE);
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, login text, role text,
                        status text NOT NULL DEFAULT 'working', department_id integer,
                        sip_number text);
    CREATE TABLE sip_department_config (department_id integer PRIMARY KEY, provider text,
                                        sip_server text, ring_timeout_rings smallint);
    INSERT INTO departments (id, name, code) VALUES (560, 'Тез КЦ', 'tez'), (1954, 'Удаленный КЦ', 'remote_cc');
    INSERT INTO users (id, name, login, role, department_id, sip_number) VALUES
        (520, 'Своева Сауле', 'saule', 'operator', 1954, '902'),
        (521, 'Вторая Вера', 'vera', 'operator', 1954, '903');
    INSERT INTO test_phone_numbers (phone_key) VALUES ('7019999999');
'''


class _Db:
    """_get_cursor на своей схеме: отдельное соединение, фиксация в конце блока."""

    def __init__(self, schema):
        self.schema = schema

    def connect(self):
        import psycopg2
        conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres',
                                connect_timeout=3)
        with conn.cursor() as cur:
            cur.execute('SET search_path TO ' + self.schema)
            cur.execute("SET statement_timeout TO '20s'")
        conn.commit()
        return conn

    @contextlib.contextmanager
    def _get_cursor(self):
        conn = self.connect()
        cur = conn.cursor()
        try:
            yield cur
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()
            conn.close()


@pytest.fixture
def db():
    schema = 't_dial_sign_export_' + uuid.uuid4().hex
    base = _Db(schema)
    admin = base.connect()
    admin.autocommit = True
    with admin.cursor() as cur:
        cur.execute('CREATE SCHEMA ' + schema)
        cur.execute('SET search_path TO ' + schema)
        cur.execute(BASE_DDL)
        dial_schema.init_dial_list_schema(cur)
        cur.execute("INSERT INTO dial_list_department_settings (department_id, enabled, profile, active_period) "
                    "VALUES (1954, TRUE, 'remote_cc', DATE '2026-12-01'), (560, TRUE, 'tez', DATE '2026-12-01')")
    try:
        yield base
    finally:
        with admin.cursor() as cur:
            cur.execute('DROP SCHEMA ' + schema + ' CASCADE')
        admin.close()


def _at(day, hh, mm=0, month=12):
    return datetime(2026, month, day, hh, mm, tzinfo=ALMATY)


class _Seed:
    def __init__(self, db):
        self.db = db
        self.n = 0

    def one(self, sql, params=None):
        with self.db._get_cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchone() if cur.description else None

    def lead(self, name, *, city='Алматы', period=DEC, department=RCC, iin=True, phone=None, status='new',
             sign_status='', signed_at=None, docs=(), created_at=None, note='', resolved=True):
        """Водитель базы месяца. signed_at — момент подписи (тогда решение по успешке уже принято, если resolved)."""
        self.n += 1
        phone = phone or '7701%07d' % self.n
        iin_value = ('99010130%04d' % self.n) if iin else ''
        docs_json = json.dumps([{"id": i, "status": s, "group": "", "signed_at": None} for i, s in enumerate(docs)])
        lead_id = self.one("""
            INSERT INTO dial_list_leads (department_id, phone_norm, full_name, iin, period, city, status, sign_status,
                                         sign_docs, signed_at, success_resolved_at, created_at, note, sign_checked_at)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s, COALESCE(%s, CURRENT_TIMESTAMP), %s, %s)
            RETURNING id
        """, (department, phone, name, iin_value, period, city, status, sign_status, docs_json, signed_at,
              signed_at if (signed_at is not None and resolved) else None, created_at, note,
              _at(10, 9) if iin and sign_status else None))[0]
        return str(lead_id), iin_value

    def roster(self, iin, city, period=DEC):
        self.one("INSERT INTO dial_list_report_roster (department_id, period, iin, city) VALUES (%s, %s, %s, %s)",
                 (RCC, period, iin, city))

    def outcome(self, name):
        return str(self.one("INSERT INTO dial_list_outcomes (department_id, name) VALUES (%s, %s) RETURNING id",
                            (RCC, name))[0])

    def call(self, lead_id, at, operator=OWN, disposition='ANSWER', billsec=0, outcome=None, comment='',
             cancelled=False, auto_hangup=''):
        portion = self.one("INSERT INTO dial_list_portions (operator_id, department_id, size) VALUES (%s, %s, 1) "
                           "RETURNING id", (operator, RCC))[0]
        assignment = self.one("INSERT INTO dial_list_assignments (portion_id, lead_id, operator_id, position, state) "
                              "VALUES (%s, %s, %s, 1, 'done') RETURNING id", (portion, lead_id, operator))[0]
        return str(self.one("""
            INSERT INTO dial_list_attempts (assignment_id, operator_id, internal_number, requested_at, state,
                                            disposition, billsec, outcome_id, operator_comment, cancelled, auto_hangup)
            VALUES (%s, %s, '902', %s, 'finished', %s, %s, %s, %s, %s, %s) RETURNING id
        """, (assignment, operator, at, disposition, billsec, outcome, comment, cancelled, auto_hangup))[0])

    def success(self, lead_id, attempt_id, operator=OWN):
        self.one("UPDATE dial_list_leads SET success_attempt_id = %s, success_operator_id = %s WHERE id = %s",
                 (attempt_id, operator, lead_id))


def _book(stream):
    wb = load_workbook(stream)
    out = {}
    for name in wb.sheetnames:
        values = [[c.value for c in r] for r in wb[name].iter_rows()]
        out[name] = values
    return out


def _drivers(book):
    head, *rows = book['Водители']
    return head, [dict(zip(head, r)) for r in rows]


def test_file_tells_what_the_screen_tells(db):
    seed = _Seed(db)
    think = seed.outcome('Подумает')
    agreed = seed.outcome('Согласен')
    signed_docs = ('Подписано', 'Подписано')
    # 1. Подписал после разговора с оператором (успешка); документы у Яндекса досписываются.
    a, a_iin = seed.lead('Абаев Арман', city='Алматы', sign_status='processing', signed_at=_at(3, 12),
                         docs=('Подписано', 'НаПодписанииУЯндекса'), created_at=_at(1, 9))
    a_call = seed.call(a, _at(3, 11), billsec=95, outcome=agreed, comment='подпишет сейчас')
    seed.success(a, a_call)
    # 2. Подписал сам после загрузки: дозвона от 10 с не было (короткий разговор, сообщение сети, отмена).
    b, b_iin = seed.lead('Бекова Бота', city='Астана', sign_status='signed', signed_at=_at(4, 15), docs=signed_docs,
                         created_at=_at(1, 9))
    seed.call(b, _at(2, 10), billsec=6)                                       # короче 10 с
    seed.call(b, _at(2, 12), billsec=30, auto_hangup='announcement')          # «абонент недоступен»
    seed.call(b, _at(2, 13), disposition='NOANSWER', cancelled=True)          # отменён — не звонок
    # 3. Подписал ещё до загрузки базы; 4. подписал во время звонка — ждём его конца.
    c, c_iin = seed.lead('Ветров Вадим', city='Алматы', sign_status='signed', signed_at=_at(1, 8), docs=signed_docs,
                         created_at=_at(1, 9))
    d, d_iin = seed.lead('Гусева Гаухар', city='Шымкент', sign_status='signed', signed_at=_at(5, 10),
                         docs=signed_docs, created_at=_at(1, 9), resolved=False)
    # 5. «На проверке у Яндекса» без момента подписи — строка, которую проверка ещё не обновила.
    e, e_iin = seed.lead('Даулетов Даурен', city='Алматы', sign_status='processing', docs=('НаПодписанииУЯндекса',))
    # 6. Не подписал: выбранный итог и комментарий не стираются позже недозвоном.
    f, f_iin = seed.lead('Есенова Ерке', city='Астана', sign_status='unsigned',
                         docs=('Подписано', 'НаПодписанииУВодителя'))
    seed.call(f, _at(6, 10), billsec=40, outcome=think, comment='перезвонить вечером')
    seed.call(f, _at(7, 18), operator=SECOND, disposition='NOANSWER')
    # 7–10. Не сформированы (→ «Не подписал»), срок истёк, документы не поступили, ещё не проверяли.
    g, g_iin = seed.lead('Жумабаев Жандос', city='Астана', sign_status='not_formed', docs=('НеСформировано',))
    h, h_iin = seed.lead('Зейнуллина Зарина', city='Шымкент', sign_status='expired', docs=('СрокПодписанияИстек',))
    i, i_iin = seed.lead('Ибраев Ильяс', city='Алматы', sign_status='no_docs')
    j, j_iin = seed.lead('Касымова Камила', city='', sign_status='')
    # 11. Без ИИН; 12. исключён, но из списка — в базе («Исключён»); 13. не из списка, но в обзвоне — в базе, «нет».
    k, _ = seed.lead('Лаврова Лиза', city='Алматы', iin=False)
    m, m_iin = seed.lead('Маратов Марат', city='Шымкент', status='excluded', sign_status='unsigned',
                         docs=('НаПодписанииУВодителя',), note='передан на внешний обзвон')
    n, n_iin = seed.lead('Нуртаев Нурлан', city='Алматы', sign_status='unsigned', docs=('НаПодписанииУВодителя',))
    # Не в базе месяца: исключён и не из списка; тестовый номер; другой месяц; другой отдел.
    x, x_iin = seed.lead('Исключённый Чужой', status='excluded', sign_status='unsigned')
    seed.lead('Тестовый Номер', phone='77019999999', sign_status='unsigned')
    seed.lead('Ноябрьский Водитель', period=NOV, sign_status='signed', signed_at=_at(20, 10, month=11))
    seed.lead('Тезовский Водитель', department=TEZ, sign_status='unsigned')
    # Список месяца: все, кроме «не из списка» (n) и исключённого чужого (x); у водителя без ИИН строки списка нет.
    for iin_value, city in ((a_iin, 'Алматы'), (b_iin, 'Астана'), (c_iin, 'Алматы'), (d_iin, 'Шымкент'),
                            (e_iin, 'Алматы'), (f_iin, 'Астана'), (g_iin, 'Астана'), (h_iin, 'Шымкент'),
                            (i_iin, 'Алматы'), (j_iin, ''), (m_iin, 'Шымкент')):
        seed.roster(iin_value, city)

    svc = dial_service.DialListService(db)
    stream, written, period = svc.sign_export(RCC, generated_by='Руководителева Раиса')
    assert (written, period) == (13, DEC)
    book = _book(stream)
    assert list(book) == ['Водители', 'По городам', 'Контекст']
    head, rows = _drivers(book)
    by = {r['Водитель']: r for r in rows}
    assert set(by) == {'Абаев Арман', 'Бекова Бота', 'Ветров Вадим', 'Гусева Гаухар', 'Даулетов Даурен',
                       'Есенова Ерке', 'Жумабаев Жандос', 'Зейнуллина Зарина', 'Ибраев Ильяс', 'Касымова Камила',
                       'Лаврова Лиза', 'Маратов Марат', 'Нуртаев Нурлан'}

    # Порядок: город по алфавиту, внутри — ФИО; без города — в конце.
    assert [(r['Город'], r['Водитель']) for r in rows][:3] == [('Алматы', 'Абаев Арман'), ('Алматы', 'Ветров Вадим'),
                                                              ('Алматы', 'Даулетов Даурен')]
    assert rows[-1]['Водитель'] == 'Касымова Камила' and rows[-1]['Город'] is None

    # Статусы — как строки блока «Документы», на тех же данных.
    with db._get_cursor() as cur:
        card = dial_analytics.department_analytics(cur, RCC, DEC, configured=True)['totals']
        picture = sign_report.build(sign_report.collect(cur, RCC, DEC))
    counts = {}
    for r in rows:
        counts[r['Статус']] = counts.get(r['Статус'], 0) + 1
    assert card['leads'] == written
    assert counts == {'Подписал': card['signed'], 'На проверке у Яндекса': card['processing'],
                      'Не подписал': card['unsigned'], 'Срок подписания истёк': card['expired'],
                      'Документы не поступили': card['no_docs'], 'Ещё не проверяли': card['not_checked'],
                      'Нет ИИН': card['without_iin']}
    assert counts == {'Подписал': 4, 'На проверке у Яндекса': 1, 'Не подписал': 4, 'Срок подписания истёк': 1,
                      'Документы не поступили': 1, 'Ещё не проверяли': 1, 'Нет ИИН': 1}
    # Успешки и «сами» — как плитка «Успешки».
    success = [r for r in rows if r['Успешка'] and not r['Успешка'].startswith('сам') and r['Успешка'] != SE.PENDING_CALL]
    assert [r['Водитель'] for r in success] == ['Абаев Арман'] and card['successes'] == 1
    assert by['Абаев Арман']['Успешка'] == 'Своева Сауле'
    assert by['Бекова Бота']['Успешка'] == SE.SELF_AFTER_UPLOAD
    assert by['Ветров Вадим']['Успешка'] == SE.SELF_BEFORE_UPLOAD
    assert by['Гусева Гаухар']['Успешка'] == SE.PENDING_CALL
    assert (card['self_signed'], card['signed_before_upload'], card['pending_attribution']) == (2, 1, 1)
    assert by['Нуртаев Нурлан']['Успешка'] is None

    # Звонки: отменённый — не звонок; короткий и «абонент недоступен» — не разговор от 10 с.
    assert (by['Бекова Бота']['Звонков'], by['Бекова Бота']['Разговоров от 10 с']) == (2, 0)
    assert (by['Абаев Арман']['Звонков'], by['Абаев Арман']['Разговоров от 10 с']) == (1, 1)
    assert by['Ибраев Ильяс']['Звонков'] == 0 and by['Ибраев Ильяс']['Последний звонок'] is None
    # Последний звонок — недозвон второго оператора, а итог и комментарий — выбранные раньше.
    f_row = by['Есенова Ерке']
    assert (f_row['Кто звонил последним'], f_row['Результат последнего звонка']) == ('Вторая Вера', 'Не поднял трубку')
    assert (f_row['Итог оператора'], f_row['Комментарий оператора']) == ('Подумает', 'перезвонить вечером')
    assert f_row['Последний звонок'] == datetime(2026, 12, 7, 18, 0)
    assert f_row['Документы'] == '2 документа: подписан · ждёт подписи водителя'
    # Этап — как в журнале раздела на тех же данных, у каждого водителя.
    # Журнал показывает и тестовый номер — у «Аналитики» и выгрузок его нет.
    journal = {j['full_name']: j['stage_label'] for j in svc.leads_journal(RCC, period=DEC, limit=200)['items']}
    assert set(journal) - set(by) == {'Тестовый Номер'}
    assert {r['Водитель']: r['Этап обзвона'] for r in rows} == {name: journal[name] for name in by}
    # Подпись — время Алматы; документы словами Sapar.
    assert by['Абаев Арман']['Подписал'] == datetime(2026, 12, 3, 12, 0)
    assert by['Абаев Арман']['Документы'] == '2 документа: подписан · на подписании у Яндекса'
    assert by['Жумабаев Жандос']['Документы'] == '1 документ: не сформирован'
    assert (by['Маратов Марат']['Этап обзвона'], by['Маратов Марат']['Заметка']) == ('Исключён',
                                                                                    'передан на внешний обзвон')
    # ИИН — полностью, номер — маской.
    assert by['Абаев Арман']['ИИН'] == a_iin
    assert by['Лаврова Лиза']['ИИН'] is None and by['Лаврова Лиза']['Проверено в Sapar'] is None
    assert all('•' in r['Номер'] for r in rows)

    # Не из списка месяца — «нет», в картинку не входит; «По городам» — ровно картинка.
    assert head[-1] == 'В отчёте по городам'
    outside = sorted(r['Водитель'] for r in rows if r['В отчёте по городам'] == 'нет')
    assert outside == ['Лаврова Лиза', 'Нуртаев Нурлан']
    city_head, *city_rows = book['По городам']
    assert city_rows[-1][:4] == ['ИТОГО', picture['totals']['total'], picture['totals']['signed'],
                                 picture['totals']['unsigned']]
    assert [r[0] for r in city_rows[:-1]] == [c['city'] for c in picture['cities']]
    assert picture['totals']['total'] == written - len(outside)
    # Подписали на картинке — подписавшие и «на проверке у Яндекса».
    in_report = [r for r in rows if r['В отчёте по городам'] == 'да']
    assert picture['totals']['signed'] == sum(r['Статус'] in ('Подписал', 'На проверке у Яндекса') for r in in_report)

    context = {r[0]: r[1] for r in book['Контекст'] if r and r[0] and len(r) > 1}
    assert (context['Месяц базы'], context['Документы за'], context['Водителей']) == ('Декабрь 2026', 'Ноябрь 2026',
                                                                                       13)
    assert context['Подписали'] == 4 and context['Собрал'] == 'Руководителева Раиса'
    assert '(2)' in context['В отчёте по городам']


class _Checker:
    """Проверка подписания с памятью круга: Sapar ответил о водителе позже, чем записано в строке."""

    def __init__(self):
        self.asked = []

    def seen_at(self, lead_id, stored=None):
        self.asked.append((lead_id, stored))
        return datetime(2026, 12, 11, 7, 0, tzinfo=timezone.utc)


def test_checked_at_comes_from_the_check_memory(db):
    seed = _Seed(db)
    lead_id, _iin = seed.lead('Декабрьский Водитель', sign_status='unsigned', docs=('НаПодписанииУВодителя',))
    checker = _Checker()
    stream, written, _period = dial_service.DialListService(db, sign_checker=checker).sign_export(RCC)
    _head, rows = _drivers(_book(stream))
    assert written == 1 and rows[0]['Проверено в Sapar'] == datetime(2026, 12, 11, 12, 0)
    assert checker.asked == [(lead_id, _at(10, 9))]


def test_other_month_empty_month_and_tez(db):
    seed = _Seed(db)
    seed.lead('Ноябрьский Водитель', period=NOV, sign_status='signed', signed_at=_at(20, 10, month=11),
              docs=('Подписано',))
    seed.lead('Декабрьский Водитель', sign_status='unsigned', docs=('НаПодписанииУВодителя',))
    svc = dial_service.DialListService(db)
    stream, written, period = svc.sign_export(RCC, NOV)
    assert (written, period) == (1, NOV)
    head, rows = _drivers(_book(stream))
    assert [r['Водитель'] for r in rows] == ['Ноябрьский Водитель']
    # Месяца без списка: картинка — вся база, колонки «В отчёте по городам» нет.
    assert 'В отчёте по городам' not in head
    assert svc.sign_export(RCC, date(2026, 1, 1)) == (None, 0, date(2026, 1, 1))
    with pytest.raises(dial_service.DialListError) as refused:
        svc.sign_export(TEZ)
    assert refused.value.status == 409
