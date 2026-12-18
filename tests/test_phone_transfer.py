# -*- coding: utf-8 -*-
"""Перевод звонка на коллегу (#365, #469 п. 9): кому можно перевести и в каком порядке (phone_transfer/), ручка
/api/operator/transfer_targets в монолите. Отбор по АТС — на настоящем PostgreSQL (DIAL_LIST_TEST_PORT), остальное —
без базы."""
import ast
import os
import sys
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from phone_transfer import build_targets, list_colleagues  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PORT = os.environ.get('DIAL_LIST_TEST_PORT')


class BuildTargetsTests(unittest.TestCase):
    def test_free_first_then_busy_away_offline_unknown(self):
        colleagues = [(1, 'Яковлева Яна', '705', 'Тез КЦ', 560), (2, 'Ахметов Арман', '701', 'Тез КЦ', 560),
                      (3, 'Борисова Белла', '702', 'Тез КЦ', 560), (4, 'Галиев Гани', '703', 'Тез КЦ', 560),
                      (5, 'Дюсенова Дана', '704', 'Тез КЦ', 560), (6, 'Ершов Ерлан', '706', 'Тез КЦ', 560)]
        live = {1: {'status_key': 'готов', 'seconds': 125}, 2: {'status_key': 'занят', 'seconds': 40},
                3: {'status_key': 'перерыв', 'seconds': 600}, 4: {'status_key': 'выключен', 'seconds': 9000},
                6: {'status_key': 'готов', 'seconds': 5}}
        rows = build_targets(colleagues, live, {1: 'ТП', 2: 'ОП', 6: 'ТП'})
        self.assertEqual([(r['name'], r['state']) for r in rows], [
            ('Ершов Ерлан', 'free'), ('Яковлева Яна', 'free'), ('Ахметов Арман', 'busy'),
            ('Борисова Белла', 'away'), ('Галиев Гани', 'offline'), ('Дюсенова Дана', 'unknown')])
        first = rows[0]
        self.assertEqual((first['number'], first['group'], first['state_label'], first['state_seconds'],
                          first['department']), ('706', 'ТП', 'Свободен', 5, 'Тез КЦ'))
        # Нет события — «нет данных», а не «не в сети»; направления нет — пусто.
        self.assertEqual((rows[-1]['state_label'], rows[-1]['state_seconds'], rows[-1]['group']),
                         ('Нет данных', None, ''))
        # Незнакомый ключ статуса — тоже «нет данных», без падения.
        odd = build_targets([(9, 'Икс', '709', '', None)], {9: {'status_key': 'что-то новое'}})
        self.assertEqual(odd[0]['state'], 'unknown')
        # Станция ОП и СЗоВ (владелец 18.12.2026: «снизу отображать только активных операторов»): только свободные —
        # перевод на занятого, на перерыве или в «Исходе» телефон отклоняет, и клиент пропадает.
        free = build_targets(colleagues, live, only_free=True)
        self.assertEqual([r['name'] for r in free], ['Ершов Ерлан', 'Яковлева Яна'])

    def test_endpoint_wiring_uses_the_line_of_the_phone(self):
        """Ручка берёт АТС линии телефона (сидящий на линии другого отдела — её), всё, что она зовёт, есть в монолите."""
        src = open(os.path.join(ROOT, 'bot_schedule2.py'), encoding='utf-8').read()
        start = src.index("def operator_transfer_targets_endpoint():")
        body = src[start:src.index('\n\n\n', start)]
        self.assertIn('account = _dial_list_line_account(requester_id) or db.get_user_sip_account(requester_id)', body)
        self.assertIn('db.get_operator_live_statuses(', body)
        self.assertIn("@app.route('/api/operator/transfer_targets', methods=['GET', 'OPTIONS'])", src)
        defined = {node.name for node in ast.parse(src).body if isinstance(node, ast.FunctionDef)}
        for name in ('_dial_list_line_account', '_phone_transfer_directions', '_tez_wallboard_people',
                     '_get_authenticated_requester', '_build_cors_preflight_response'):
            self.assertIn(name, defined, name)


@unittest.skipUnless(PORT, 'needs local PostgreSQL (DIAL_LIST_TEST_PORT)')
class ListColleaguesPostgresTests(unittest.TestCase):
    def setUp(self):
        import psycopg2
        self.schema = 't_transfer_' + uuid.uuid4().hex
        self.conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user='postgres', dbname='postgres')
        self.conn.autocommit = True
        self.cur = self.conn.cursor()
        self.cur.execute('CREATE SCHEMA ' + self.schema)
        self.cur.execute('SET search_path TO ' + self.schema)
        self.cur.execute('''
            CREATE TABLE departments (id integer PRIMARY KEY, name text NOT NULL);
            CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, status text, department_id integer,
                                sip_number text);
            CREATE TABLE sip_department_config (department_id integer PRIMARY KEY, provider text, sip_server text);
            CREATE TABLE user_sip_settings (user_id integer PRIMARY KEY, sip_domain text NOT NULL DEFAULT '');
            INSERT INTO departments VALUES (560, 'Тез КЦ'), (1954, 'Удаленный КЦ'), (35, 'Отдел продаж');
            INSERT INTO sip_department_config VALUES (560, 'binotel', 'sip52.binotel.com'),
                                                     (1954, 'binotel', 'sip53.binotel.com'),
                                                     (35, NULL, '192.168.88.251');
            INSERT INTO users VALUES
                (1, 'Я сам', 'working', 560, '601'),
                (2, 'Ахметов Арман', 'working', 560, '602'),
                (3, 'Борисова Белла', 'fired', 560, '603'),
                (4, 'Галиев Гани', 'working', 560, ''),
                (5, 'Дюсенова Дана', 'working', 1954, '901'),
                (6, 'Ершов Ерлан', 'working', 35, '6701'),
                (7, 'Жумабаев Жан', 'working', 35, '6702'),
                (8, 'Зейнова Зарина', 'working', 1954, '902');
            -- Личный домен сотрудника перебивает сервер отдела: эта — на АТС Тез.
            INSERT INTO user_sip_settings VALUES (8, 'SIP52.binotel.com');
        ''')

    def tearDown(self):
        self.cur.execute('DROP SCHEMA ' + self.schema + ' CASCADE')
        self.conn.close()

    def names(self, me, provider, server):
        return [row[1] for row in list_colleagues(self.cur, me, provider, server)]

    def test_same_pbx_only(self):
        # Тез КЦ: свои с номером, без уволенных и без себя; с личным доменом той же АТС — тоже.
        self.assertEqual(self.names(1, 'binotel', 'sip52.binotel.com'), ['Ахметов Арман', 'Зейнова Зарина'])
        # Другая компания Binotel — другой список; своя АТС ОП (провайдер по умолчанию — asterisk).
        self.assertEqual(self.names(1, 'binotel', 'sip53.binotel.com'), ['Дюсенова Дана'])
        self.assertEqual(self.names(6, 'asterisk', '192.168.88.251'), ['Жумабаев Жан'])
        # Тот же хост, но другой провайдер — не та АТС; пустой сервер — никого.
        self.assertEqual(self.names(6, 'binotel', '192.168.88.251'), [])
        self.assertEqual(self.names(1, 'binotel', ''), [])
        row = list_colleagues(self.cur, 1, 'binotel', 'sip52.binotel.com')[0]
        self.assertEqual(row, (2, 'Ахметов Арман', '602', 'Тез КЦ', 560))


if __name__ == '__main__':
    unittest.main()
