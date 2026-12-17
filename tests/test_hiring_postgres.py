# -*- coding: utf-8 -*-
"""«Воронка найма» (#404) на настоящем Postgres: HIRING_TEST_PORT — порт кластера.

Чистые правила проверяет tests/test_hiring.py. Здесь — процесс на схеме раздела:

  * приём из всех источников через одну точку: дубли по телефону (ТЗ 5.3) — повторный отклик,
    телефон сотрудника, повторное обращение после завершённой карточки;
  * «Взять в работу» закрепляет за одним рекрутером, второй получает «Уже в работе» (ТЗ 7.1);
  * касания ставят подстатус сами, три недозвона подряд — подсказка (ТЗ 4.2, 5.4);
  * переходы по правилам ТЗ 4.2 со всеми следствиями: группа, обучение, линия, смены из статусов,
    «Отработал 7 дней» и «Отработал 10 дней» — сами по сменам (SZOV-10), мотивация (ТЗ 7.2);
  * отказ и отсев с причинами, повторная активация руководителем;
  * возврат в пул без касаний месяц, напоминания о дате контакта, уведомления колокола;
  * загрузка базы файлом, вебхук площадок, отклики OLX из журнала робота;
  * дашборд по когорте, список за цифрой, выгрузка.

Только 127.0.0.1, своя схема со случайным именем, в конце она удаляется. Люди выдуманы.

    HIRING_TEST_PORT=55432 python -m pytest tests/test_hiring_postgres.py
"""

import contextlib
import json
import os
import threading
import time
import uuid
from collections import Counter
from datetime import date, datetime, timedelta

import pytest

from hiring import access, hh, hh_base, notices, queries, reports, rules, schema, wa_live, wa_media
from hiring.service import HiringError, HiringService

PORT = os.environ.get('HIRING_TEST_PORT')
pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (HIRING_TEST_PORT)')

SUPER, HR_HEAD, LEAD_GRANT, REC1, REC2, REMOTE, TRAINER, OP_HEAD, STRANGER, EMPLOYEE = 1, 2, 3, 10, 11, 12, 20, 30, 40, 50
NOW = datetime(2026, 10, 15, 12, 0)

BASE_DDL = '''
    CREATE TABLE departments (id integer PRIMARY KEY, code text UNIQUE, name text NOT NULL,
                              head_user_id integer, is_active boolean NOT NULL DEFAULT TRUE);
    CREATE TABLE users (id integer PRIMARY KEY, name text NOT NULL, role text NOT NULL,
                        status text NOT NULL DEFAULT 'working', department_id integer, phone text, telegram_id bigint);
    -- Часы дня по статусам работы («Учет часов», daily_hours) — по ним считаются смены на линии.
    CREATE TABLE daily_hours (id serial PRIMARY KEY, operator_id integer NOT NULL, day date NOT NULL,
                              work_time double precision NOT NULL DEFAULT 0, auto_aggregated boolean NOT NULL DEFAULT TRUE,
                              UNIQUE (operator_id, day));
    -- Членство в линии Binotel «Удаленного КЦ» (dial_list_line_members) — по нему звонок находит рекрутера.
    CREATE TABLE dial_list_line_members (id bigserial PRIMARY KEY, user_id integer NOT NULL, department_id integer NOT NULL,
                                         internal_number varchar(64) NOT NULL, assigned_at timestamptz NOT NULL DEFAULT now(),
                                         released_at timestamptz);
    INSERT INTO departments (id, code, name, head_user_id) VALUES
        (1499, 'hr', 'HR', 2), (367, 'op', 'Отдел продаж', 30), (1, 'szov', 'СЗоВ', NULL);
    INSERT INTO users (id, name, role, status, department_id, phone, telegram_id) VALUES
        (1, 'Супер Админов', 'super_admin', 'working', 1, NULL, NULL),
        (2, 'Глава HR', 'admin', 'working', 1499, NULL, NULL),
        (3, 'Выданный Руководитель', 'operator', 'working', 1, NULL, NULL),
        (10, 'Первый Рекрутер', 'operator', 'working', 1, NULL, 1010),
        (11, 'Второй Рекрутер', 'operator', 'working', 1, NULL, NULL),
        (12, 'Удалённый Рекрутер', 'operator', 'working', 1, NULL, NULL),
        (20, 'Тренер Групп', 'trainer', 'working', 367, NULL, NULL),
        (30, 'Глава Продаж', 'admin', 'working', 367, NULL, 3030),
        (40, 'Чужой Оператор', 'operator', 'working', 1, NULL, NULL),
        (50, 'Действующий Сотрудник', 'operator', 'working', 367, '+7 (777) 999 88 77', NULL),
        (51, 'Бывший Сотрудник', 'operator', 'fired', 367, '8 777 111 22 33', NULL);
'''


class _Db:
    def __init__(self, name):
        self.name = name

    def connect(self):
        import psycopg2
        conn = psycopg2.connect(host='127.0.0.1', port=int(PORT), user=os.environ.get('HIRING_TEST_USER', 'postgres'),
                                dbname='postgres', connect_timeout=3)
        with conn.cursor() as cur:
            cur.execute('SET search_path TO ' + self.name)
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
    name = 't_hiring_' + uuid.uuid4().hex
    base = _Db(name)
    admin = base.connect()
    try:
        with admin.cursor() as cur:
            cur.execute('CREATE SCHEMA ' + name)
            cur.execute('SET search_path TO ' + name)
            cur.execute(BASE_DDL)
            schema.init_hiring_schema(cur)
            schema.init_hiring_schema(cur)   # рестарт прода: идемпотентно, без второго набора справочников
        admin.commit()
    except Exception:
        admin.rollback()
        admin.close()
        raise
    try:
        yield base
    finally:
        with admin.cursor() as cur:
            cur.execute('DROP SCHEMA %s CASCADE' % name)
        admin.commit()
        admin.close()


class Clock:
    def __init__(self, moment):
        self.now = moment

    def __call__(self):
        return self.now


@pytest.fixture
def world(db):
    clock = Clock(NOW)
    sent = []
    service = HiringService(cursor_factory=db._get_cursor, now=clock,
                            # Подпись прода: _send_telegram_text_message(chat_id, text, parse_mode='HTML', reply_markup=None).
                            send_telegram=lambda chat_id, text, parse_mode='HTML', reply_markup=None:
                            (sent.append((chat_id, text, reply_markup)) or _Ok()) if parse_mode == 'HTML' else None,
                            web_app_base_url='https://portal.test')
    with db._get_cursor() as cur:
        queries.upsert_person(cur, LEAD_GRANT, 'lead', SUPER, NOW)
        queries.upsert_person(cur, REC1, 'staff', SUPER, NOW)
        queries.upsert_person(cur, REC2, 'staff', SUPER, NOW)
        queries.upsert_person(cur, REMOTE, 'remote', SUPER, NOW)
        vacancy_id = queries.create_vacancy(cur, 'Оператор продаж', 367, True, SUPER, NOW)
        group_id = queries.create_group(cur, 'Группа 1', NOW.date() + timedelta(days=5), TRAINER, 367, vacancy_id, SUPER, NOW)
        sources = {row['code']: row for row in queries.list_sources(cur)}
    return {'db': db, 'service': service, 'clock': clock, 'sent': sent, 'vacancy_id': vacancy_id, 'group_id': group_id,
            'sources': sources}


class _Ok:
    status_code = 200


def ctx_of(world, user_id):
    return world['service'].context(user_id)


def add_response(world, user_id, phone, **extra):
    payload = {'phone': phone, 'source_id': world['sources']['manual']['id'], 'full_name': extra.pop('full_name', 'Кандидат'),
               'vacancy_id': world['vacancy_id']}
    payload.update(extra)
    return world['service'].add_response(ctx_of(world, user_id), payload)


def take_and_touch(world, user_id, phone, **extra):
    outcome, card = add_response(world, user_id, phone, **extra)
    assert outcome == 'created'
    service = world['service']
    card = service.take(ctx_of(world, user_id), card['id'])
    service.touch(ctx_of(world, user_id), card['id'], {'kind': 'call', 'result': 'dial', 'body': 'договорились'})
    return card


def interview_online(world, user_id, card_id, when=None, result='Подходит, приглашаем на обучение'):
    """Собеседование онлайн с итогом (схема владельца 04.12.2026) — после него карточку можно приглашать на обучение."""
    service, me = world['service'], ctx_of(world, user_id)
    service.move(me, card_id, 'online_interview', {'online_at': when} if when else {})
    return service.interview_result(me, card_id, {'result': result})


def ready_for_training(world, user_id, phone, **extra):
    """Кандидат прошёл собеседование онлайн, итог записан — осталось пригласить в группу."""
    card = take_and_touch(world, user_id, phone, **extra)
    return interview_online(world, user_id, card['id'])


def trainee(group_id, full_name='Ахметова Асель Сериковна', birth_date='2001-03-12'):
    """Тело перевода на обучение: ФИО и дата рождения стажёра, затем группа (владелец 04.12.2026)."""
    return {'group_id': group_id, 'full_name': full_name, 'birth_date': birth_date}


def to_training(world, user_id, card_id, group_id=None):
    """Из «В работе» со связью до группы: собеседование онлайн, итог, «Приглашен на обучение»."""
    interview_online(world, user_id, card_id)
    return world['service'].move(ctx_of(world, user_id), card_id, 'invited_training', trainee(group_id or world['group_id']))


# ─── Схема и справочники ───────────────────────────────────────────────────────

def test_seed_and_context(world):
    with world['db']._get_cursor() as cur:
        reasons = queries.list_reasons(cur)
        # 30 причин воронки и 11 «Не подходит» для «Базы hh» (с кодами; второй старт их не удваивает).
        assert len(reasons) == 41
        assert {r['kind'] for r in reasons} == set(rules.REASON_KINDS)
        assert [r['code'] for r in reasons if r['kind'] == rules.REASON_HH_BASE] == [
            code for code, _label in hh_base.FEEDBACK_REASONS]
        assert [r['name'] for r in reasons if r['kind'] == rules.REASON_HH_BASE and r['requires_comment']] == ['Другое']
        sources = queries.list_sources(cur)
        codes = [s['code'] for s in sources]
        assert codes[:4] == ['hh', 'kaspi', 'olx', 'target']
        # Номер WhatsApp найма появился после выкладки: долит в заполненный справочник один раз,
        # последним из откликов (схема разворачивается дважды — рестарт прода).
        assert codes.count('whatsapp') == 1
        # «QR-анкета» (IC-373) долита так же, ещё позже.
        assert codes.count('qr_form') == 1
        assert [s['code'] for s in sources if s['kind'] == 'responses'][-2:] == ['whatsapp', 'qr_form']
        assert {row['code'] for row in queries.list_integrations(cur)} == {'hh', 'olx', 'webhook', 'whatsapp'}
    ctx = ctx_of(world, HR_HEAD)
    assert ctx['headed_codes'] == ['hr'] and ctx['grant'] is None
    assert ctx_of(world, TRAINER)['trainer_group_ids'] == [world['group_id']]
    assert ctx_of(world, OP_HEAD)['vacancy_department_ids'] == [367]
    assert ctx_of(world, 999) is None


# ─── Приём и дубли (ТЗ 5.3) ────────────────────────────────────────────────────

def test_intake_dedupe_rules(world):
    service = world['service']
    outcome, card = add_response(world, REC1, '8 705 555 22 33', full_name='Иванов')
    assert outcome == 'created' and card['stage'] == 'responses' and card['phone'] == '+77055552233'
    outcome, same = add_response(world, REC2, '+7 705 555-22-33')
    assert outcome == 'repeat' and same['id'] == card['id']
    with world['db']._get_cursor() as cur:
        touches = queries.card_touches(cur, card['id'])
        assert [t['kind'] for t in touches] == ['repeat_response']
        assert queries.list_cards(cur, {'lead': True}, SUPER, {})[0] == 1
    with pytest.raises(HiringError) as caught:
        add_response(world, REC1, '7 777 999 88 77')
    assert caught.value.code == 'HIRING_EMPLOYEE_PHONE'
    outcome, former = add_response(world, REC1, '8 777 111 22 33')
    assert outcome == 'created'
    with world['db']._get_cursor() as cur:
        assert queries.card_touches(cur, former['id'])[0]['result'] == 'former_employee'
        assert queries.bell(cur, REC2, 10)[0] == 2   # два новых отклика в пуле — обоим рекрутерам
    with pytest.raises(HiringError) as caught:
        add_response(world, REC1, '123')
    assert caught.value.code == 'HIRING_BAD_PHONE'
    with pytest.raises(HiringError) as caught:
        service.add_response(ctx_of(world, REC1), {'phone': '8 705 000 00 01'})
    assert caught.value.code == 'HIRING_NEED_SOURCE'
    with pytest.raises(HiringError) as caught:
        add_response(world, STRANGER, '8 705 000 00 02')
    assert caught.value.code == 'HIRING_FORBIDDEN'


# ─── Закрепление (ТЗ 7.1) ──────────────────────────────────────────────────────

def test_take_is_exclusive_and_visibility(world):
    service = world['service']
    _outcome, card = add_response(world, REC1, '8 705 222 33 44')
    taken = service.take(ctx_of(world, REC1), card['id'])
    assert taken['stage'] == 'in_work' and taken['recruiter_id'] == REC1 and taken['candidate_no'] == 1
    with pytest.raises(HiringError) as caught:
        service.take(ctx_of(world, REC2), card['id'])
    assert caught.value.code == 'HIRING_ALREADY_TAKEN' and caught.value.status == 409
    assert service.visible(ctx_of(world, REC1), taken)
    assert not service.visible(ctx_of(world, REC2), taken)
    assert service.visible(ctx_of(world, LEAD_GRANT), taken)
    assert service.visible(ctx_of(world, OP_HEAD), taken)          # отдел вакансии — его
    # Тренер читает всю воронку (владелец 19.11.2026), но вести чужую карточку — без группы — не может.
    assert service.visible(ctx_of(world, TRAINER), taken) and not service.involved(ctx_of(world, TRAINER), taken)
    with pytest.raises(HiringError) as caught:
        service.touch(ctx_of(world, REC2), card['id'], {'kind': 'comment', 'body': 'чужое'})
    assert caught.value.code == 'HIRING_NOT_FOUND'
    # «В работе» через move — по этапу карточки: из пула это то же атомарное взятие, флаг из тела не обходит его.
    _outcome, other = add_response(world, REC1, '8 705 222 33 45')
    via_move = service.move(ctx_of(world, REC2), other['id'], 'in_work', {'reactivate': True, 'recruiter_id': REC1})
    assert via_move['recruiter_id'] == REC2 and via_move['candidate_no'] and via_move['taken_at']
    with pytest.raises(HiringError) as caught:
        service.move(ctx_of(world, REC1), other['id'], 'in_work', {'reactivate': True})
    # Чужая закреплённая карточка для другого рекрутера не существует вовсе — ни взять, ни перевести.
    assert caught.value.code == 'HIRING_NOT_FOUND'
    # Удалённый рекрутер ищет по цифрам телефона только среди своих карточек — иначе поиск по карточке
    # пула (телефон скрыт) выдавал бы «нашлось / не нашлось» о скрытом номере.
    add_response(world, REC1, '8 705 222 33 46')
    with world['db']._get_cursor() as cur:
        caps_remote = {'recruiter': True, 'remote': True}
        total, _rows = queries.list_cards(cur, caps_remote, REMOTE, {'query': '2223346', 'phone_scope_user_id': REMOTE})
        assert total == 0
        total, _rows = queries.list_cards(cur, caps_remote, REMOTE, {'query': '2223346'})
        assert total == 1   # без границы (штатный рекрутер) карточка в пуле нашлась бы
    # Снятая выдача снимает и права владельца на свои карточки, даже если человек остался в разделе тренером.
    with world['db']._get_cursor() as cur:
        queries.create_group(cur, 'Группа Б', NOW.date(), REC1, 367, world['vacancy_id'], SUPER, NOW)
        queries.deactivate_person(cur, REC1, NOW)
    former = ctx_of(world, REC1)
    assert former['grant'] is None and former['trainer_group_ids']
    assert not service.visible(former, taken)
    with pytest.raises(HiringError) as caught:
        service.touch(former, taken['id'], {'kind': 'call', 'result': 'dial'})
    assert caught.value.code == 'HIRING_NOT_FOUND'
    with world['db']._get_cursor() as cur:
        # Доска второго рекрутера: его карточка (взятая через move) и пул; чужая закреплённая — нет.
        columns, counts, _by_source = queries.board(cur, {'recruiter': True}, REC2, {})
        assert counts == {'in_work': 1, 'responses': 1} and columns['in_work'][0]['id'] == other['id']
        columns, counts, _by_source = queries.board(cur, {'recruiter': True}, REC1, {})
        assert counts == {'in_work': 1, 'responses': 1} and columns['in_work'][0]['id'] == card['id']
        assert queries.card_assignments(cur, card['id'])[0]['reason'] == 'take'


def test_remote_recruiter_phone_rules(world):
    from hiring import access
    _outcome, card = add_response(world, REC1, '8 705 333 44 55')
    remote = ctx_of(world, REMOTE)
    assert not access.sees_phone(remote, card)
    taken = world['service'].take(remote, card['id'])
    assert access.sees_phone(remote, taken)


# ─── Касания и подстатусы (ТЗ 4.2, 5.4) ────────────────────────────────────────

def test_touches_set_substage_and_suggest_refusal(world):
    service = world['service']
    _outcome, card = add_response(world, REC1, '8 705 444 55 66')
    me = ctx_of(world, REC1)
    with pytest.raises(HiringError) as caught:
        service.touch(me, card['id'], {'kind': 'call', 'result': 'dial'})
    assert caught.value.code == 'HIRING_NOT_TAKEN'
    service.take(me, card['id'])
    for _ in range(3):
        card = service.touch(me, card['id'], {'kind': 'call', 'result': 'no_answer'})
    assert card['substage'] == 'no_answer' and card['no_answer_streak'] == 3
    # Наше сообщение — ещё не ответ (владелец 09.11.2026: «Недозвон / не ответил» — не ответил ни на звонок, ни на
    # WhatsApp): «Написать в WhatsApp» статус не снимает, снимает только ответ кандидата.
    card = service.touch(me, card['id'], {'kind': 'whatsapp'})
    assert card['substage'] == 'no_answer' and card['no_answer_streak'] == 3
    # «Дозвон» рукой рекрутера (кнопка цепочки, схема 04.12.2026) — дозвонились мимо портала: серия недозвонов
    # сбрасывается, отметка — строкой ленты, звонком в отчётах она не считается.
    card = service.set_substage(me, card['id'], 'dial')
    assert card['substage'] == 'dial' and card['no_answer_streak'] == 0
    with world['db']._get_cursor() as cur:
        mark = queries.card_touches(cur, card['id'])[-1]
        assert (mark['kind'], mark['result'], mark['body'], mark['author_id']) == ('system', 'mark_dial', 'Отмечено: Дозвон', REC1)
    assert service.set_substage(me, card['id'], 'dial')['substage'] == 'dial'       # тот же статус — без второй строки
    with world['db']._get_cursor() as cur:
        assert [t['result'] for t in queries.card_touches(cur, card['id'])].count('mark_dial') == 1
    card = service.touch(me, card['id'], {'kind': 'whatsapp'})
    assert card['substage'] == 'whatsapp' and card['no_answer_streak'] == 0
    card = service.touch(me, card['id'], {'kind': 'call', 'result': 'dial', 'next_contact_at': '2026-10-16T10:00'})
    assert card['substage'] == 'dial' and card['no_answer_streak'] == 0
    assert card['next_contact_at'] == datetime(2026, 10, 16, 10, 0)
    # Звонок без исхода — ждёт телефонию (владелец 30.10.2026): подстатус и серия не меняются.
    card = service.touch(me, card['id'], {'kind': 'call'})
    assert card['substage'] == 'dial' and card['no_answer_streak'] == 0
    with pytest.raises(HiringError):
        service.touch(me, card['id'], {'kind': 'call', 'result': 'maybe'})
    with pytest.raises(HiringError):
        service.touch(me, card['id'], {'kind': 'comment', 'body': '  '})
    card = service.set_substage(me, card['id'], 'no_answer')
    assert card['substage'] == 'no_answer' and card['no_answer_streak'] == 1
    card = service.set_substage(me, card['id'], 'whatsapp')
    assert card['substage'] == 'whatsapp' and card['no_answer_streak'] == 0
    with world['db']._get_cursor() as cur:
        assert [t['result'] for t in queries.card_touches(cur, card['id'])][-2:] == ['mark_no_answer', 'mark_whatsapp']
    with pytest.raises(HiringError):
        service.set_substage(me, card['id'], 'came')
    # Чужой рекрутер статус не ставит; у завершённой карточки его не меняют.
    with pytest.raises(HiringError) as caught:
        service.set_substage(ctx_of(world, REC2), card['id'], 'dial')
    assert caught.value.code == 'HIRING_NOT_FOUND'


# ─── Переходы (ТЗ 4.2) и мотивация (ТЗ 7.2) ────────────────────────────────────

def test_full_path_to_hired(world):
    service, clock = world['service'], world['clock']
    me, trainer, head, lead = ctx_of(world, REC1), ctx_of(world, TRAINER), ctx_of(world, OP_HEAD), ctx_of(world, LEAD_GRANT)
    _outcome, card = add_response(world, REC1, '8 705 555 66 77', full_name='Асель')
    card = service.take(me, card['id'])
    # Схема владельца 04.12.2026: дальше «В работе» — только после «Дозвона» или «Переписки в WhatsApp».
    for target, payload in (('invited_office', {'office_visit_at': '2026-10-16T10:00'}), ('online_interview', {})):
        with pytest.raises(HiringError) as caught:
            service.move(me, card['id'], target, payload)
        assert caught.value.code == 'HIRING_NO_CONTACT' and caught.value.status == 409
    card = service.touch(me, card['id'], {'kind': 'call', 'result': 'no_answer'})
    with pytest.raises(HiringError) as caught:
        service.move(me, card['id'], 'invited_office', {'office_visit_at': '2026-10-16T10:00'})
    assert caught.value.code == 'HIRING_NO_CONTACT'           # «Недозвон / не ответил» ждёт ответа кандидата
    service.touch(me, card['id'], {'kind': 'call', 'result': 'dial'})
    # Прямого пути из «В работе» в группу в схеме нет: сначала собеседование — в офисе или онлайн.
    with pytest.raises(HiringError) as caught:
        service.move(me, card['id'], 'invited_training', trainee(world['group_id']))
    assert caught.value.code == 'HIRING_BAD_TRANSITION'
    with pytest.raises(HiringError) as caught:
        service.move(me, card['id'], 'invited_office', {})
    assert caught.value.code == 'HIRING_NEED_OFFICE_DATE'
    card = service.move(me, card['id'], 'invited_office', {'office_visit_at': '2026-10-16T10:00'})
    assert card['stage'] == 'invited_office' and card['substage'] == 'expected'
    with pytest.raises(HiringError) as caught:
        service.move(me, card['id'], 'invited_training', trainee(world['group_id']))
    assert caught.value.code == 'HIRING_NOT_CAME'
    with pytest.raises(HiringError) as caught:
        service.interview_result(me, card['id'], {'result': 'Хороший кандидат'})
    assert caught.value.code == 'HIRING_NOT_CAME'              # итог — после «Пришел»
    # «Пришел» отмечен на следующий день после визита: собеседование засчитано днём визита и закреплённому рекрутеру.
    clock.now = datetime(2026, 10, 17, 9, 30)
    card = service.set_substage(me, card['id'], 'came')
    assert card['substage'] == 'came' and card['interview_at'] == datetime(2026, 10, 16, 10, 0) and card['interview_result'] is None
    with world['db']._get_cursor() as cur:
        interviews = queries.card_interviews(cur, card['id'])
        assert [(i['kind'], i['held_at'], i['planned_at'], i['recruiter_id'], i['result']) for i in interviews] == [
            ('office', datetime(2026, 10, 16, 10, 0), datetime(2026, 10, 16, 10, 0), REC1, None)]
        assert interviews[0]['id'] == card['interview_id']
        assert queries.card_touches(cur, card['id'])[-1]['result'] == 'came'
    # «Пришел» → «Написать итог» → «Приглашен на обучение»: без итога в группу не пригласить.
    with pytest.raises(HiringError) as caught:
        service.move(me, card['id'], 'invited_training', trainee(world['group_id']))
    assert caught.value.code == 'HIRING_NEED_RESULT'
    with pytest.raises(HiringError) as caught:
        service.interview_result(me, card['id'], {'result': '   '})
    assert caught.value.code == 'HIRING_NEED_RESULT'
    with pytest.raises(HiringError) as caught:
        service.interview_result(ctx_of(world, TRAINER), card['id'], {'result': 'Тренер итог не пишет'})
    assert caught.value.code == 'HIRING_FORBIDDEN'
    # Пришедшего в «Не отвечает звонок/чат» не отправить и визит ему не перенести — собеседование уже состоялось.
    with pytest.raises(HiringError) as caught:
        service.move(me, card['id'], 'no_response', {})
    assert caught.value.code == 'HIRING_ALREADY_CAME'
    with pytest.raises(HiringError) as caught:
        service.reschedule(me, card['id'], {'when': '2026-10-20T10:00', 'reason': 'plans'})
    assert caught.value.code == 'HIRING_ALREADY_HELD'
    card = service.interview_result(me, card['id'], {'result': 'Грамотная речь, готова к сменам'})
    assert card['interview_result'] == 'Грамотная речь, готова к сменам' and card['substage'] == 'came'
    card = service.interview_result(me, card['id'], {'result': 'Грамотная речь, готова к сменам 2/2'})    # итог можно поправить
    with world['db']._get_cursor() as cur:
        interviews = queries.card_interviews(cur, card['id'])
        assert len(interviews) == 1 and interviews[0]['result'] == 'Грамотная речь, готова к сменам 2/2'
        assert interviews[0]['result_at'] == clock.now
        feed = [t for t in queries.card_touches(cur, card['id']) if t['result'] == 'interview_result']
        assert [t['body'] for t in feed] == ['Итог собеседования: Грамотная речь, готова к сменам',
                                             'Итог собеседования: Грамотная речь, готова к сменам 2/2']
    clock.now = NOW
    card = service.move(me, card['id'], 'invited_training', trainee(world['group_id']))
    assert card['stage'] == 'invited_training' and card['group_id'] == world['group_id']
    assert card['interview_result'] == 'Грамотная речь, готова к сменам 2/2'      # итог остаётся в карточке
    assert service.visible(trainer, card)
    with pytest.raises(HiringError) as caught:
        service.move(ctx_of(world, REC2), card['id'], 'on_training', {})
    assert caught.value.code == 'HIRING_NOT_FOUND'
    card = service.move(trainer, card['id'], 'on_training', {})
    assert card['stage'] == 'on_training' and card['training_started_at'] == NOW.date() + timedelta(days=5)
    card = service.move(trainer, card['id'], 'on_line', {'line_started_at': '2026-10-25'})
    assert card['stage'] == 'on_line' and card['line_started_at'] == datetime(2026, 10, 25).date()
    with world['db']._get_cursor() as cur:
        assert queries.get_motivation(cur, card['id'])['status'] == 'pending'
        total, rows = queries.bell(cur, OP_HEAD, 10)
        assert total == 1 and rows[0]['kind'] == notices.KIND_ON_LINE
    # Смены — из статусов работы сотрудника (владелец 30.10.2026), руками не ведутся: пока учётки с
    # телефоном кандидата в «Учете сотрудников» нет — смен нет.
    assert service.sync_shifts() == {'cards': 1, 'matched': 0, 'shifts': 0, 'hired': 0, 'hired_10': 0}
    with world['db']._get_cursor() as cur:
        cur.execute("INSERT INTO users (id, name, role, status, department_id, phone) VALUES (77, 'Новый Оператор', 'operator', 'working', 367, %s)",
                    ('8 (%s) %s-%s-%s' % (card['phone'][2:5], card['phone'][5:8], card['phone'][8:10], card['phone'][10:]),))
        for day in range(25, 31):
            cur.execute("INSERT INTO daily_hours (operator_id, day, work_time) VALUES (77, %s, 7.5)", (datetime(2026, 10, day).date(),))
        cur.execute("INSERT INTO daily_hours (operator_id, day, work_time) VALUES (77, '2026-10-31', 0.75)")   # меньше часа — не смена
        cur.execute("INSERT INTO daily_hours (operator_id, day, work_time) VALUES (77, '2026-10-20', 8)")      # до выхода на линию
    clock.now = datetime(2026, 11, 3, 12, 0)
    assert service.sync_shifts() == {'cards': 1, 'matched': 1, 'shifts': 6, 'hired': 0, 'hired_10': 0}
    with world['db']._get_cursor() as cur:
        fresh = queries.get_card(cur, card['id'])
        assert fresh['shifts_done'] == 6 and fresh['employee_user_id'] == 77 and fresh['employee_name'] == 'Новый Оператор'
        assert fresh['stage'] == 'on_line' and not fresh['is_closed']
        shifts = queries.card_shifts(cur, card['id'])
        assert [str(s['shift_date']) for s in shifts] == ['2026-10-%02d' % d for d in range(25, 31)]
        assert shifts[0]['source'] == 'auto' and float(shifts[0]['work_hours']) == 7.5
    # «Отработал 7 дней» руками не ставит никто — ни руководитель отдела, ни руководитель рекрутинга (SZOV-10:
    # «проверку смен надо сделать автоматической»).
    for who in (head, lead, ctx_of(world, SUPER)):
        with pytest.raises(HiringError) as caught:
            service.move(who, card['id'], 'hired', {})
        assert caught.value.code == 'HIRING_HIRED_AUTO' and caught.value.status == 409
    # Седьмой день с часом работы — седьмая смена: найм закрывается сам, мотивация засчитывается рекрутеру.
    with world['db']._get_cursor() as cur:
        cur.execute("INSERT INTO daily_hours (operator_id, day, work_time) VALUES (77, '2026-11-01', 1.0)")
    clock.now = datetime(2026, 11, 3, 12, 42)
    assert service.sync_shifts() == {'cards': 1, 'matched': 1, 'shifts': 7, 'hired': 1, 'hired_10': 0}
    with world['db']._get_cursor() as cur:
        card = queries.get_card(cur, card['id'])
        assert card['stage'] == 'hired' and card['is_closed'] and card['hired_by'] is None
        assert card['hired_at'] == clock.now and card['closed_at'] == clock.now and card['hired10_at'] is None
        assert card['shifts_done'] == 7
        motivation = queries.get_motivation(cur, card['id'])
        assert motivation['status'] == 'counted' and motivation['recruiter_id'] == REC1
        assert motivation['confirmed_at'] == clock.now and motivation['confirmed_by'] is None
        assert queries.bell(cur, REC1, 10)[1][0]['kind'] == notices.KIND_MOTIVATION
        history = queries.card_stages(cur, card['id'])
        assert [row['stage'] for row in history] == ['responses', 'in_work', 'invited_office', 'invited_training',
                                                     'on_training', 'on_line', 'hired']
        assert history[-1]['by_user_id'] is None and history[-1]['by_user_name'] == 'Система'
        facts = queries.plan_facts(cur, datetime(2026, 11, 1), datetime(2026, 12, 1))
        assert facts == [{'vacancy_id': world['vacancy_id'], 'department_id': 367, 'recruiter_id': REC1}]
        # Руководителю отдела подтверждать нечего: его колокол — только «вышел на линию», без «подтвердите».
        _total, rows = queries.bell(cur, OP_HEAD, 10)
        assert [row['kind'] for row in rows] == [notices.KIND_ON_LINE]
        assert 'подтвердите' not in (rows[0]['body'] or '').lower()
    # Повторный прогон ничего не удваивает; до десятой смены «7 дней» считаются дальше.
    assert service.sync_shifts() == {'cards': 1, 'matched': 1, 'shifts': 7, 'hired': 0, 'hired_10': 0}
    # Восьмая и девятая смены: рекрутеру по-прежнему 7, тренеру 10 не засчитаны — и ничего не отклонено.
    with world['db']._get_cursor() as cur:
        cur.execute("INSERT INTO daily_hours (operator_id, day, work_time) VALUES (77, '2026-11-02', 4), (77, '2026-11-03', 2)")
    clock.now = datetime(2026, 11, 4, 9, 12)
    assert service.sync_shifts() == {'cards': 1, 'matched': 1, 'shifts': 9, 'hired': 0, 'hired_10': 0}
    with world['db']._get_cursor() as cur:
        card = queries.get_card(cur, card['id'])
        assert card['stage'] == 'hired' and card['shifts_done'] == 9 and card['hired10_at'] is None
        assert card['hired_at'] == datetime(2026, 11, 3, 12, 42)
        assert queries.get_motivation(cur, card['id'])['status'] == 'counted'
        assert queries.bell(cur, TRAINER, 10)[0] == 0
    # Десятая — «Отработал 10 дней»: засчитано тренеру группы, карточка остаётся и в «Отработал 7 дней».
    with world['db']._get_cursor() as cur:
        cur.execute("INSERT INTO daily_hours (operator_id, day, work_time) VALUES (77, '2026-11-04', 1.5)")
    clock.now = datetime(2026, 11, 5, 9, 12)
    assert service.sync_shifts() == {'cards': 1, 'matched': 1, 'shifts': 10, 'hired': 0, 'hired_10': 1}
    with world['db']._get_cursor() as cur:
        card = queries.get_card(cur, card['id'])
        assert card['stage'] == 'hired' and card['is_closed'] and card['hired10_at'] == clock.now and card['shifts_done'] == 10
        assert card['trainer_id'] == TRAINER and card['trainer_name'] == 'Тренер Групп'
        assert [row['stage'] for row in queries.card_stages(cur, card['id'])][-2:] == ['hired', 'hired_10']
        total, rows = queries.bell(cur, TRAINER, 10)
        assert total == 1 and rows[0]['kind'] == notices.KIND_MOTIVATION and rows[0]['card_id'] == card['id']
        assert rows[0]['title'].startswith('Отработал 10 дней')
        assert queries.get_motivation(cur, card['id'])['recruiter_id'] == REC1     # рекрутеру его «7 дней» остаются
        # Доска: один кандидат — в обеих колонках («отображается одновременно в категориях»).
        columns, counts, _by_source = queries.board(cur, {'lead': True}, SUPER, {})
        assert counts['hired'] == 1 and counts['hired_10'] == 1
        assert [c['id'] for c in columns['hired']] == [card['id']] == [c['id'] for c in columns['hired_10']]
        assert columns['hired_10'][0]['stage'] == 'hired'
        # Отборы доски действуют и на колонку категории.
        columns, counts, _by_source = queries.board(cur, {'lead': True}, SUPER, {'recruiter_id': REC2})
        assert 'hired_10' not in counts and columns['hired_10'] == []
    # Обе категории засчитаны — карточка больше не пересчитывается, повторов нет.
    with world['db']._get_cursor() as cur:
        cur.execute("INSERT INTO daily_hours (operator_id, day, work_time) VALUES (77, '2026-11-05', 8)")
    clock.now = datetime(2026, 11, 6, 9, 12)
    assert service.sync_shifts() == {'cards': 0, 'matched': 0, 'shifts': 0, 'hired': 0, 'hired_10': 0}
    with world['db']._get_cursor() as cur:
        assert queries.get_card(cur, card['id'])['hired10_at'] == datetime(2026, 11, 5, 9, 12)
        assert queries.bell(cur, TRAINER, 10)[0] == 1
    paid = service.set_motivation(lead, card['id'], 'paid')
    assert paid['status'] == 'paid'
    with pytest.raises(HiringError):
        service.set_motivation(me, card['id'], 'paid')


def _to_line(world, phone, line_day='2026-10-25'):
    """Кандидат на линии, его учётка сотрудника с тем же телефоном — смены считаются из её статусов."""
    service = world['service']
    card = take_and_touch(world, REC1, phone)
    to_training(world, REC1, card['id'])
    service.move(ctx_of(world, TRAINER), card['id'], 'on_training', {})
    card = service.move(ctx_of(world, REC1), card['id'], 'on_line', {'line_started_at': line_day})
    employee_id = 700 + card['id']
    with world['db']._get_cursor() as cur:
        cur.execute("INSERT INTO users (id, name, role, status, department_id, phone) VALUES (%s, 'Сотрудник', 'operator', 'working', 367, %s)",
                    (employee_id, card['phone']))
    return card, employee_id


def _work(world, employee_id, first_day, days, hours=8):
    with world['db']._get_cursor() as cur:
        for offset in range(days):
            cur.execute("INSERT INTO daily_hours (operator_id, day, work_time) VALUES (%s, %s, %s)",
                        (employee_id, first_day + timedelta(days=offset), hours))


def test_ten_shifts_at_once_credit_both_categories_in_one_pass(world):
    """Статусы дошли разом (например, учётку нашли поздно): шесть смен → десять за один пересчёт — «Отработал 7 дней» и
    «Отработал 10 дней» засчитываются одним проходом, с одной отметкой времени (SZOV-10: «единый процесс»)."""
    service, clock = world['service'], world['clock']
    card, employee_id = _to_line(world, '8 705 901 00 01')
    _work(world, employee_id, datetime(2026, 10, 25).date(), 6)
    clock.now = datetime(2026, 11, 1, 12, 12)
    assert service.sync_shifts()['shifts'] == 6
    _work(world, employee_id, datetime(2026, 10, 31).date(), 4)
    clock.now = datetime(2026, 11, 3, 12, 12)
    assert service.sync_shifts() == {'cards': 1, 'matched': 1, 'shifts': 10, 'hired': 1, 'hired_10': 1}
    with world['db']._get_cursor() as cur:
        fresh = queries.get_card(cur, card['id'])
        assert fresh['stage'] == 'hired' and fresh['hired_at'] == fresh['hired10_at'] == clock.now
        assert [row['stage'] for row in queries.card_stages(cur, card['id'])][-2:] == ['hired', 'hired_10']
        assert queries.get_motivation(cur, card['id'])['status'] == 'counted'
        assert queries.bell(cur, REC1, 10)[1][0]['title'].startswith('Мотивация засчитана')
        assert queries.bell(cur, TRAINER, 10)[1][0]['title'].startswith('Отработал 10 дней')
        # Дашборд когорты: кандидат и в «7 днях», и в «10 днях»; дата этапа «Отработал 10 дней» отбирает его.
        filters = reports.parse_filters({'month': '2026-10'})
        data = reports.dashboard(cur, filters)
        funnel = {row['stage']: row['count'] for row in data['funnel']}
        assert funnel['hired'] == 1 and funnel['hired_10'] == 1
        assert {row['key']: row['value'] for row in data['totals'] if row['label'] == 'Отработали 10 дней'} == {'total:hired_10': 1}
        assert reports.card_ids_for(cur, filters, 'total:hired_10') == [card['id']]
        assert data['by_recruiter'][0]['stages']['hired_10']['count'] == 1
        staged = reports.parse_filters({'month': '2026-10', 'stage': 'hired_10', 'stage_from': '2026-11-03', 'stage_to': '2026-11-03'})
        assert reports.dashboard(cur, staged)['cohort_size'] == 1
        assert reports.export_dashboard(data, 'Воронка')[:2] == b'PK'


def test_shift_credits_stay_and_fired_employee_drops_out_of_counting(world):
    """Засчитанное не снимается, если статусы потом пересчитали в меньшее число; уволенный сотрудник с «7 днями» больше
    не пересчитывается — до десяти он не дойдёт, тренеру 10 не засчитаны; восемь смен — рекрутеру 7 (SZOV-10)."""
    service, clock = world['service'], world['clock']
    card, employee_id = _to_line(world, '8 705 902 00 02')
    _work(world, employee_id, datetime(2026, 10, 25).date(), 8)
    clock.now = datetime(2026, 11, 3, 12, 12)
    assert service.sync_shifts() == {'cards': 1, 'matched': 1, 'shifts': 8, 'hired': 1, 'hired_10': 0}
    with world['db']._get_cursor() as cur:
        cur.execute("DELETE FROM daily_hours WHERE operator_id = %s AND day >= '2026-10-31'", (employee_id,))
    clock.now = datetime(2026, 11, 3, 12, 42)
    assert service.sync_shifts() == {'cards': 1, 'matched': 1, 'shifts': 6, 'hired': 0, 'hired_10': 0}
    with world['db']._get_cursor() as cur:
        fresh = queries.get_card(cur, card['id'])
        assert fresh['stage'] == 'hired' and fresh['shifts_done'] == 6 and fresh['hired_at'] == datetime(2026, 11, 3, 12, 12)
        assert queries.get_motivation(cur, card['id'])['status'] == 'counted'
        cur.execute("UPDATE users SET status = 'fired' WHERE id = %s", (employee_id,))
    _work(world, employee_id, datetime(2026, 11, 1).date(), 5)
    clock.now = datetime(2026, 11, 7, 12, 12)
    assert service.sync_shifts() == {'cards': 0, 'matched': 0, 'shifts': 0, 'hired': 0, 'hired_10': 0}
    with world['db']._get_cursor() as cur:
        fresh = queries.get_card(cur, card['id'])
        assert fresh['hired10_at'] is None and fresh['shifts_done'] == 6
        assert queries.bell(cur, TRAINER, 10)[0] == 0


def test_line_start_with_ready_statuses_hires_in_the_same_move(world):
    """Выход на линию отмечен задним числом, а статусы за семь смен уже есть: переход сразу засчитывает «Отработал 7
    дней» — тем же действием, без ожидания джобы."""
    service, clock = world['service'], world['clock']
    card = take_and_touch(world, REC1, '8 705 903 00 03')
    to_training(world, REC1, card['id'])
    service.move(ctx_of(world, TRAINER), card['id'], 'on_training', {})
    with world['db']._get_cursor() as cur:
        cur.execute("INSERT INTO users (id, name, role, status, department_id, phone) VALUES (903, 'Сотрудник', 'operator', 'working', 367, %s)",
                    (card['phone'],))
    _work(world, 903, datetime(2026, 10, 1).date(), 7)
    clock.now = datetime(2026, 10, 20, 10, 0)
    moved = service.move(ctx_of(world, TRAINER), card['id'], 'on_line', {'line_started_at': '2026-10-01'})
    assert moved['stage'] == 'hired' and moved['is_closed'] and moved['shifts_done'] == 7 and moved['hired10_at'] is None
    with world['db']._get_cursor() as cur:
        assert [row['stage'] for row in queries.card_stages(cur, card['id'])][-2:] == ['on_line', 'hired']
        assert queries.get_motivation(cur, card['id'])['status'] == 'counted'


def test_refusal_and_reactivation(world):
    service = world['service']
    me, lead = ctx_of(world, REC1), ctx_of(world, LEAD_GRANT)
    card = take_and_touch(world, REC1, '8 705 666 77 88')
    with world['db']._get_cursor() as cur:
        other = queries.reason_by_name(cur, 'refusal_candidate', 'Другое')
        no_contact = queries.reason_by_name(cur, 'refusal_candidate', rules.REASON_NO_CONTACT)
        ours = queries.reason_by_name(cur, 'refusal_ours', 'Языковой барьер')
    with pytest.raises(HiringError) as caught:
        service.move(me, card['id'], 'refused', {'initiator': 'candidate', 'reason_id': ours['id']})
    assert caught.value.code == 'HIRING_BAD_REASON'
    with pytest.raises(HiringError) as caught:
        service.move(me, card['id'], 'refused', {'initiator': 'candidate', 'reason_id': other['id']})
    assert caught.value.code == 'HIRING_NEED_COMMENT'
    card = service.move(me, card['id'], 'refused', {'initiator': 'candidate', 'reason_id': no_contact['id']})
    assert card['is_closed'] and card['substage'] == 'candidate' and card['close_reason_text'] == rules.REASON_NO_CONTACT
    assert card['close_initiator'] == 'candidate'
    # Закрытая карточка: касание только комментарием, звонок — нет.
    with pytest.raises(HiringError) as caught:
        service.touch(me, card['id'], {'kind': 'call', 'result': 'dial'})
    assert caught.value.code == 'HIRING_CLOSED'
    service.touch(me, card['id'], {'kind': 'comment', 'body': 'позже'})
    # Тот же телефон снова — новая карточка с пометкой «повторное обращение».
    outcome, fresh = add_response(world, REC1, '8 705 666 77 88')
    assert outcome == 'created' and fresh['repeat_of_card_id'] == card['id']
    # Повторная активация старой невозможна, пока открыта новая, — ключ дубля.
    with pytest.raises(HiringError) as caught:
        service.move(lead, card['id'], 'in_work', {'reactivate': True, 'recruiter_id': REC2})
    assert caught.value.code == 'HIRING_PHONE_OPEN'
    with pytest.raises(HiringError) as caught:
        service.move(me, card['id'], 'in_work', {'reactivate': True})
    assert caught.value.code == 'HIRING_FORBIDDEN'
    # Закрыли новую — старую можно вернуть в работу за другим рекрутером (но только за рекрутером).
    service.take(me, fresh['id'])
    service.touch(me, fresh['id'], {'kind': 'comment', 'body': 'x'})
    service.move(me, fresh['id'], 'refused', {'initiator': 'ours', 'reason_id': ours['id']})
    with pytest.raises(HiringError) as caught:
        service.move(lead, card['id'], 'in_work', {'reactivate': True, 'recruiter_id': TRAINER})
    assert caught.value.code == 'HIRING_BAD_RECRUITER'
    card = service.move(lead, card['id'], 'in_work', {'reactivate': True, 'recruiter_id': REC2})
    assert card['stage'] == 'in_work' and not card['is_closed'] and card['recruiter_id'] == REC2 and card['reactivations'] == 1
    assert card['close_reason_text'] is None
    with world['db']._get_cursor() as cur:
        assert queries.card_assignments(cur, card['id'])[-1]['reason'] == 'reactivate'


def test_drop_on_line_cancels_motivation(world):
    service = world['service']
    me, trainer, head = ctx_of(world, REC1), ctx_of(world, TRAINER), ctx_of(world, OP_HEAD)
    card = take_and_touch(world, REC1, '8 705 777 88 99')
    card = to_training(world, REC1, card['id'])
    card = service.move(trainer, card['id'], 'on_training', {'training_started_at': '2026-10-20'})
    with world['db']._get_cursor() as cur:
        drop_we = queries.reason_by_name(cur, 'drop_we', 'Пропуски обучения')
        drop_self = queries.reason_by_name(cur, 'drop_self', 'Нашел другую работу')
    with pytest.raises(HiringError) as caught:
        service.move(trainer, card['id'], 'dropped', {'initiator': 'we', 'reason_id': drop_we['id']})
    assert caught.value.code == 'HIRING_NEED_DAY'
    card = service.move(me, card['id'], 'on_line', {'line_started_at': '2026-10-25'})
    # Переназначение на линии переносит ожидающее начисление к новому рекрутеру (ТЗ 7.2).
    card = service.reassign(ctx_of(world, LEAD_GRANT), card['id'], REC2, 'передача на линии')
    with world['db']._get_cursor() as cur:
        pending = queries.get_motivation(cur, card['id'])
        assert pending['status'] == 'pending' and pending['recruiter_id'] == REC2
    with pytest.raises(HiringError) as caught:
        service.move(trainer, card['id'], 'dropped', {'initiator': 'self', 'reason_id': drop_self['id'], 'day': 2})
    assert caught.value.code == 'HIRING_FORBIDDEN'
    card = service.move(head, card['id'], 'dropped', {'initiator': 'self', 'reason_id': drop_self['id'], 'day': 2})
    assert card['is_closed'] and card['close_stage'] == 'line' and card['close_day'] == 2
    with world['db']._get_cursor() as cur:
        assert queries.get_motivation(cur, card['id'])['status'] == 'cancelled'


# ─── Группы на обучение: тренер и вместимость (владелец 18.11.2026) ────────────

NEW_TRAINER = 21


def _add_trainer(world, user_id=NEW_TRAINER):
    with world['db']._get_cursor() as cur:
        cur.execute("INSERT INTO users (id, name, role, status, department_id) VALUES (%s, 'Новый Тренер', 'trainer', 'working', 1)",
                    (user_id,))


def _invite(world, user_id, phone, group_id):
    card = ready_for_training(world, user_id, phone)
    return world['service'].move(ctx_of(world, user_id), card['id'], 'invited_training', trainee(group_id))


def _group(world, group_id):
    with world['db']._get_cursor() as cur:
        return next(row for row in queries.list_groups(cur) if row['id'] == group_id)


def test_trainer_runs_own_groups_with_capacity(world):
    from hiring import access
    service = world['service']
    _add_trainer(world)
    newbie = ctx_of(world, NEW_TRAINER)
    # Роль «тренер» открывает раздел и без группы; своих кандидатов пока нет — доска пустая.
    assert newbie['trainer_group_ids'] == [] and access.can_open_section(newbie)
    with world['db']._get_cursor() as cur:
        assert queries.board(cur, access.capabilities(newbie), NEW_TRAINER, {})[1] == {}
    # Группу тренер заводит на себя: вместимость обязательна, другого тренера и отдел не назначает.
    payload = {'name': 'Группа 19.10', 'start_date': '2026-10-19', 'capacity': 2, 'vacancy_id': world['vacancy_id']}
    for bad, code in (({'capacity': None}, 'HIRING_BAD_CAPACITY'), ({'capacity': 0}, 'HIRING_BAD_CAPACITY'),
                      ({'capacity': 501}, 'HIRING_BAD_CAPACITY'), ({'capacity': '2,5'}, 'HIRING_BAD_CAPACITY'),
                      ({'name': '  '}, 'HIRING_BAD_GROUP'), ({'start_date': ''}, 'HIRING_BAD_GROUP'),
                      ({'start_date': 'завтра'}, 'HIRING_BAD_DATE'), ({'trainer_id': TRAINER}, 'HIRING_FORBIDDEN'),
                      ({'department_id': 367}, 'HIRING_FORBIDDEN'), ({'vacancy_id': 9999}, 'HIRING_NOT_FOUND'),
                      ({'vacancy_id': None}, 'HIRING_NEED_VACANCY')):
        with pytest.raises(HiringError) as caught:
            service.create_group(newbie, dict(payload, **bad))
        assert caught.value.code == code, bad
    with pytest.raises(HiringError) as caught:
        service.create_group(ctx_of(world, REC1), payload)
    assert caught.value.code == 'HIRING_FORBIDDEN'
    mine = service.create_group(newbie, dict(payload, trainer_id=NEW_TRAINER))   # указать себя — можно
    assert [(g['name'], g['trainer_id'], g['capacity'], g['seats_taken'], g['seats_free'], g['department_id']) for g in mine] \
        == [('Группа 19.10', NEW_TRAINER, 2, 0, 2, None)]
    group_id = mine[0]['id']
    # Тренер видит свои группы, руководитель — все, рекрутер выбирает из действующих: ближний старт сверху.
    assert [g['id'] for g in service.groups(newbie)] == [group_id]
    assert {g['id'] for g in service.groups(ctx_of(world, LEAD_GRANT))} == {group_id, world['group_id']}
    assert [g['id'] for g in service.groups(ctx_of(world, REC1), pick=True)] == [group_id, world['group_id']]
    # Чужую группу тренер не правит.
    with pytest.raises(HiringError) as caught:
        service.edit_group(newbie, world['group_id'], {'capacity': 5})
    assert caught.value.code == 'HIRING_FORBIDDEN'

    first = _invite(world, REC1, '8 705 600 00 01', group_id)
    second = _invite(world, REC2, '8 705 600 00 02', group_id)
    newbie = ctx_of(world, NEW_TRAINER)
    assert newbie['trainer_group_ids'] == [group_id] and service.visible(newbie, first) and service.visible(newbie, second)
    assert (_group(world, group_id)['seats_taken'], _group(world, group_id)['seats_free']) == (2, 0)
    # Полная группа третьего не принимает — ни от рекрутера, ни от руководителя.
    third = ready_for_training(world, REC1, '8 705 600 00 03')
    for who in (REC1, LEAD_GRANT):
        with pytest.raises(HiringError) as caught:
            service.move(ctx_of(world, who), third['id'], 'invited_training', trainee(group_id))
        assert caught.value.code == 'HIRING_GROUP_FULL' and caught.value.status == 409
        assert '«Группа 19.10»' in caught.value.message and '2 из 2' in caught.value.message
    with world['db']._get_cursor() as cur:
        assert queries.get_card(cur, third['id'])['stage'] == 'online_interview'
    # Вместимость не меньше занятых мест; расширили — третий проходит.
    with pytest.raises(HiringError) as caught:
        service.edit_group(newbie, group_id, {'capacity': 1})
    assert caught.value.code == 'HIRING_CAPACITY_BELOW_TAKEN' and caught.value.status == 409
    assert _group(world, group_id)['capacity'] == 2
    service.edit_group(newbie, group_id, {'capacity': 2})                     # ровно по занятым — можно
    service.edit_group(newbie, group_id, {'capacity': 3, 'name': 'Группа 19.10 · вечер'})
    assert service.move(ctx_of(world, REC1), third['id'], 'invited_training', trainee(group_id))['group_id'] == group_id
    # Вышедший на обучение место держит, отказ до обучения место освобождает.
    service.move(newbie, first['id'], 'on_training', {})
    with world['db']._get_cursor() as cur:
        no_show = queries.reason_by_name(cur, 'refusal_candidate', rules.REASON_NO_SHOW_TRAINING)
    service.move(ctx_of(world, REC2), second['id'], 'refused', {'initiator': 'candidate', 'reason_id': no_show['id']})
    row = _group(world, group_id)
    assert (row['name'], row['capacity'], row['seats_taken'], row['seats_free']) == ('Группа 19.10 · вечер', 3, 2, 1)
    # Освободившееся место получает следующий кандидат — приглашение считает места так же, без отказавшихся.
    assert _invite(world, REC2, '8 705 600 00 06', group_id)['group_id'] == group_id
    with world['db']._get_cursor() as cur:
        assert queries.group_seats_taken(cur, group_id) == 3
    # Завершённую группу рекрутер не выбирает, и пригласить в неё нельзя; тот же тренер возвращает её.
    with pytest.raises(HiringError) as caught:
        service.edit_group(newbie, group_id, {'status': 'archived'})
    assert caught.value.code == 'HIRING_BAD_GROUP'
    service.edit_group(newbie, group_id, {'status': 'done'})
    assert group_id not in [g['id'] for g in service.groups(ctx_of(world, REC1), pick=True)]
    fourth = ready_for_training(world, REC2, '8 705 600 00 04')
    with pytest.raises(HiringError) as caught:
        service.move(ctx_of(world, REC2), fourth['id'], 'invited_training', trainee(group_id))
    assert caught.value.code == 'HIRING_BAD_GROUP'
    assert [g['status'] for g in service.edit_group(newbie, group_id, {'status': 'active'})] == ['active']
    # Руководитель правит любую группу и назначает её другому тренеру; группа без вместимости (до 18.11) — без предела.
    lead = ctx_of(world, LEAD_GRANT)
    service.edit_group(lead, group_id, {'trainer_id': TRAINER})
    assert _group(world, group_id)['trainer_id'] == TRAINER
    with pytest.raises(HiringError) as caught:
        service.edit_group(ctx_of(world, NEW_TRAINER), group_id, {'capacity': 9})
    assert caught.value.code == 'HIRING_FORBIDDEN'
    with pytest.raises(HiringError) as caught:
        service.edit_group(lead, group_id, {'trainer_id': 9999})
    assert caught.value.code == 'HIRING_NOT_FOUND'
    legacy = _group(world, world['group_id'])
    assert legacy['capacity'] is None and legacy['seats_free'] is None
    assert _invite(world, REC2, '8 705 600 00 05', world['group_id'])['group_id'] == world['group_id']


def test_last_seat_goes_to_one_of_two_recruiters(world):
    """Два рекрутера приглашают в группу с последним местом одновременно — проходит один: место считается
    под блокировкой строки группы. Строку держит третье соединение, пока оба приглашения не встанут за ней."""
    service = world['service']
    groups = service.create_group(ctx_of(world, LEAD_GRANT), {'name': 'Одно место', 'start_date': '2026-10-21', 'capacity': 1,
                                                              'trainer_id': TRAINER})
    group_id = next(g['id'] for g in groups if g['name'] == 'Одно место')
    cards = {REC1: ready_for_training(world, REC1, '8 705 700 00 01'), REC2: ready_for_training(world, REC2, '8 705 700 00 02')}
    results = {}

    def invite(user_id):
        try:
            results[user_id] = service.move(ctx_of(world, user_id), cards[user_id]['id'], 'invited_training', trainee(group_id))['stage']
        except HiringError as exc:
            results[user_id] = exc.code

    holder = world['db'].connect()
    threads = [threading.Thread(target=invite, args=(user_id,)) for user_id in (REC1, REC2)]
    try:
        with holder.cursor() as cur:
            cur.execute('SELECT id FROM hiring_groups WHERE id = %s FOR UPDATE', (group_id,))
        for thread in threads:
            thread.start()
        deadline = time.monotonic() + 15
        while True:
            with world['db']._get_cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
                            " AND query ILIKE %s", ('%hiring_groups%FOR UPDATE%',))
                if cur.fetchone()[0] == 2:
                    break
            assert time.monotonic() < deadline, 'приглашения не встали в очередь за строкой группы'
            time.sleep(0.05)
    finally:
        holder.rollback()
        holder.close()
        for thread in threads:
            thread.join(20)
    assert sorted(results.values()) == ['HIRING_GROUP_FULL', 'invited_training']
    assert _group(world, group_id)['seats_taken'] == 1


def test_capacity_cut_waits_for_invite_in_flight(world):
    """Вместимость урезают, пока приглашение в ту же группу ещё не закоммичено: правка ждёт строку группы и видит
    второе занятое место — иначе вместимость встала бы меньше занятых (тест из разбора 18.11.2026)."""
    service = world['service']
    groups = service.create_group(ctx_of(world, LEAD_GRANT), {'name': 'Два места', 'start_date': '2026-10-22', 'capacity': 2,
                                                              'trainer_id': TRAINER})
    group_id = next(g['id'] for g in groups if g['name'] == 'Два места')
    _invite(world, REC1, '8 705 710 00 01', group_id)
    second = take_and_touch(world, REC2, '8 705 710 00 02')
    result = {}

    def cut():
        try:
            service.edit_group(ctx_of(world, LEAD_GRANT), group_id, {'capacity': 1})
            result['edit'] = 'ok'
        except HiringError as exc:
            result['edit'] = exc.code

    holder = world['db'].connect()
    thread = threading.Thread(target=cut)
    try:
        with holder.cursor() as cur:   # «приглашение в полёте»: строка группы под замком, второй кандидат уже в группе
            cur.execute('SELECT id FROM hiring_groups WHERE id = %s FOR UPDATE', (group_id,))
            cur.execute("UPDATE hiring_cards SET stage = 'invited_training', group_id = %s WHERE id = %s", (group_id, second['id']))
        thread.start()
        deadline = time.monotonic() + 15
        while True:
            with world['db']._get_cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
                            " AND query ILIKE %s", ('%hiring_groups%FOR UPDATE%',))
                if cur.fetchone()[0] >= 1:
                    break
            assert time.monotonic() < deadline, 'правка вместимости не встала за строкой группы'
            time.sleep(0.05)
        holder.commit()
    finally:
        holder.close()
        thread.join(20)
    row = _group(world, group_id)
    assert result['edit'] == 'HIRING_CAPACITY_BELOW_TAKEN' and (row['capacity'], row['seats_taken']) == (2, 2), (result, row)


def test_trainer_keeps_finished_group_while_training_goes_on(world):
    """Тренер завершил группу, а кандидаты ещё учатся: он их видит и отмечает выход на линию и отсев. Кончилось
    обучение (все на линии или отпали) — группа уходит с его доски, раздел держит роль (разбор 18.11.2026)."""
    from hiring import access
    service, group_id = world['service'], world['group_id']
    learning = _invite(world, REC1, '8 705 720 00 01', group_id)
    waiting = _invite(world, REC2, '8 705 720 00 02', group_id)
    learning = service.move(ctx_of(world, TRAINER), learning['id'], 'on_training', {})
    service.edit_group(ctx_of(world, TRAINER), group_id, {'status': 'done'})
    trainer = ctx_of(world, TRAINER)
    assert trainer['trainer_group_ids'] == [group_id]
    assert service.visible(trainer, learning) and service.visible(trainer, waiting)
    with world['db']._get_cursor() as cur:
        assert queries.board(cur, access.capabilities(trainer), TRAINER, {})[1] == {'invited_training': 1, 'on_training': 1}
    learning = service.move(trainer, learning['id'], 'on_line', {'line_started_at': '2026-10-25'})
    with world['db']._get_cursor() as cur:
        no_show = queries.reason_by_name(cur, 'refusal_candidate', rules.REASON_NO_SHOW_TRAINING)
    service.move(ctx_of(world, REC2), waiting['id'], 'refused', {'initiator': 'candidate', 'reason_id': no_show['id']})
    trainer = ctx_of(world, TRAINER)
    assert trainer['trainer_group_ids'] == [] and access.can_open_section(trainer)
    # Карточку он по-прежнему читает (вся воронка — тренеру, 19.11.2026), но уже не ведёт.
    assert service.visible(trainer, learning) and not service.involved(trainer, learning)


def test_group_cards_back_with_recruiters_are_not_trainers_to_run(world):
    """Отказ из «Приглашен на обучение», потом повторная активация: карточка в «В работе» помнит группу, но вести её
    тренер группы уже не может — это снова работа рекрутера. Тренер по роли её читает (вся воронка ему открыта для
    чтения), назначенный тренер без роли — не видит вовсе, и в пуле (автовозврат группу не снимает, там телефон) тоже."""
    from hiring import access
    service = world['service']
    items = service.create_group(ctx_of(world, LEAD_GRANT), {'name': 'Группа Н', 'start_date': '2026-10-24', 'capacity': 5,
                                                             'trainer_id': STRANGER})
    group_id = next(g['id'] for g in items if g['name'] == 'Группа Н')
    card = _invite(world, REC1, '8 705 730 00 01', group_id)
    appointed = ctx_of(world, STRANGER)
    assert service.visible(appointed, card) and service.involved(appointed, card)
    with world['db']._get_cursor() as cur:
        reason = queries.reason_by_name(cur, 'refusal_candidate', rules.REASON_NO_SHOW_TRAINING)
    service.move(ctx_of(world, REC1), card['id'], 'refused', {'initiator': 'candidate', 'reason_id': reason['id']})
    card = service.move(ctx_of(world, LEAD_GRANT), card['id'], 'in_work', {'recruiter_id': REC1})
    assert card['stage'] == 'in_work' and card['group_id'] == group_id
    appointed = ctx_of(world, STRANGER)
    assert not service.visible(appointed, card)
    with pytest.raises(HiringError) as caught:
        service.touch(appointed, card['id'], {'kind': 'comment', 'body': 'проверка'})
    assert caught.value.code == 'HIRING_NOT_FOUND'
    trainer = ctx_of(world, TRAINER)
    assert service.visible(trainer, card) and not service.involved(trainer, card)
    with world['db']._get_cursor() as cur:
        assert queries.board(cur, access.capabilities(appointed), STRANGER, {})[1] == {}
        cur.execute("UPDATE hiring_cards SET stage = 'responses', recruiter_id = NULL WHERE id = %s", (card['id'],))
        assert queries.board(cur, access.capabilities(appointed), STRANGER, {})[1] == {}
        assert queries.list_cards(cur, access.capabilities(appointed), STRANGER, {})[0] == 0
    assert not service.visible(appointed, dict(card, stage='responses', recruiter_id=None))


def test_trainer_reads_whole_funnel_but_acts_only_in_own_groups(world):
    """Владелец 19.11.2026: «открыть всех рекрутов для чтения для тренера». Тренер видит все карточки — пул, работу
    рекрутеров, чужие группы, завершённые, с телефоном и перепиской, — но ничего в них не меняет. В своей группе
    действует, как раньше."""
    from hiring import access
    service = world['service']
    _outcome, pooled = add_response(world, REC1, '8 705 740 00 01', full_name='В пуле')
    working = take_and_touch(world, REC2, '8 705 740 00 02')
    foreign = service.create_group(ctx_of(world, LEAD_GRANT), {'name': 'Чужая', 'start_date': '2026-10-26', 'capacity': 5,
                                                               'trainer_id': STRANGER})
    foreign_id = next(g['id'] for g in foreign if g['name'] == 'Чужая')
    other = _invite(world, REC1, '8 705 740 00 03', foreign_id)
    own = _invite(world, REC2, '8 705 740 00 04', world['group_id'])
    trainer = ctx_of(world, TRAINER)
    caps = access.capabilities(trainer)
    assert caps['read_all'] and not caps['lead']
    with world['db']._get_cursor() as cur:
        assert queries.board(cur, caps, TRAINER, {})[1] == {'responses': 1, 'in_work': 1, 'invited_training': 2}
        total, rows = queries.list_cards(cur, caps, TRAINER, {'query': '7057400001'})
        assert total == 1 and rows[0]['phone'] == '+77057400001'   # в пуле — с телефоном
    for card in (pooled, working, other):
        assert service.visible(trainer, card) and not service.involved(trainer, card)
    assert service.involved(trainer, own)
    # Читать — да, действовать — нет: ни комментария, ни перехода, ни взятия, ни правки.
    for action in (lambda: service.touch(trainer, working['id'], {'kind': 'comment', 'body': 'x'}),
                   lambda: service.touch(trainer, pooled['id'], {'kind': 'comment', 'body': 'x'}),
                   lambda: service.move(trainer, other['id'], 'on_training', {}),
                   lambda: service.move(trainer, working['id'], 'refused', {'initiator': 'ours', 'reason_id': 1}),
                   lambda: service.take(trainer, pooled['id']),
                   lambda: service.edit_card(trainer, working['id'], {'city': 'Астана'}),
                   lambda: service.set_substage(trainer, working['id'], 'dial')):
        with pytest.raises(HiringError) as caught:
            action()
        assert caught.value.code == 'HIRING_FORBIDDEN', caught.value.code
    # В своей группе — как раньше: комментарий и выход на обучение.
    service.touch(trainer, own['id'], {'kind': 'comment', 'body': 'пришёл на инструктаж'})
    assert service.move(trainer, own['id'], 'on_training', {})['stage'] == 'on_training'
    with world['db']._get_cursor() as cur:
        assert queries.get_card(cur, working['id'])['city'] != 'Астана'
        assert queries.get_card(cur, other['id'])['stage'] == 'invited_training'


def test_appointed_trainer_runs_own_group_but_creates_none(world):
    """Тренер группы без роли «тренер» (руководитель назначил удалённого рекрутера): свою группу правит, новых не
    заводит — иначе продлевал бы себе раздел сам; чужую группу не трогает (разбор 18.11.2026)."""
    from hiring import access
    service = world['service']
    items = service.create_group(ctx_of(world, LEAD_GRANT), {'name': 'Группа Р', 'start_date': '2026-10-25', 'capacity': 4,
                                                             'trainer_id': REMOTE})
    group_id = next(g['id'] for g in items if g['name'] == 'Группа Р')
    appointed = ctx_of(world, REMOTE)
    caps = access.capabilities(appointed)
    assert caps['groups'] and caps['trainer'] and not caps['create_groups']
    with pytest.raises(HiringError) as caught:
        service.create_group(appointed, {'name': 'Своя', 'start_date': '2026-10-26', 'capacity': 3, 'vacancy_id': world['vacancy_id']})
    assert caught.value.code == 'HIRING_FORBIDDEN'
    assert [(g['id'], g['capacity']) for g in service.edit_group(appointed, group_id, {'capacity': 6})] == [(group_id, 6)]
    with pytest.raises(HiringError) as caught:
        service.edit_group(appointed, world['group_id'], {'capacity': 6})
    assert caught.value.code == 'HIRING_FORBIDDEN'


def test_pick_puts_running_groups_below_upcoming(world):
    """Выбор при приглашении: сначала предстоящие (ближний старт сверху, сегодняшний — тоже предстоящий), начавшиеся —
    ниже, свежие сверху: иначе первой строкой стояла бы группа, которая учится вторую неделю (разбор 18.11.2026)."""
    service = world['service']
    lead = ctx_of(world, LEAD_GRANT)
    for name, start in (('Идёт', '2026-10-01'), ('Скоро', '2026-10-17'), ('Шла', '2026-10-08'), ('Сегодня', '2026-10-15')):
        service.create_group(lead, {'name': name, 'start_date': start, 'capacity': 10, 'trainer_id': TRAINER})
    assert [g['name'] for g in service.groups(ctx_of(world, REC1), pick=True)] == ['Сегодня', 'Скоро', 'Группа 1', 'Шла', 'Идёт']
    # Список тренера и руководителя — по-прежнему свежие сверху.
    assert [g['name'] for g in service.groups(lead)][:2] == ['Группа 1', 'Скоро']


# ─── Руководитель: переназначение, отключение ──────────────────────────────────

def test_reassign_release_and_deactivate(world):
    service = world['service']
    lead = ctx_of(world, LEAD_GRANT)
    card = take_and_touch(world, REC1, '8 705 123 00 01')
    with pytest.raises(HiringError) as caught:
        service.reassign(ctx_of(world, REC1), card['id'], REC2, 'хочу')
    assert caught.value.code == 'HIRING_FORBIDDEN'
    with pytest.raises(HiringError) as caught:
        service.reassign(lead, card['id'], REC2, '')
    assert caught.value.code == 'HIRING_NEED_COMMENT'
    card = service.reassign(lead, card['id'], REC2, 'перераспределение')
    assert card['recruiter_id'] == REC2
    with world['db']._get_cursor() as cur:
        assert queries.bell(cur, REC1, 10)[1][0]['kind'] == notices.KIND_REASSIGNED
        assert queries.bell(cur, REC2, 10)[1][0]['title'].startswith('Вам передана')
    card = service.reassign(lead, card['id'], None, 'в пул')
    assert card['stage'] == 'responses' and card['recruiter_id'] is None
    with pytest.raises(HiringError) as caught:
        service.reassign(lead, card['id'], STRANGER, 'не рекрутер')
    assert caught.value.code == 'HIRING_BAD_RECRUITER'
    other = take_and_touch(world, REC2, '8 705 123 00 02')
    returned = service.deactivate_person(lead, REC2)
    assert returned == 1
    with world['db']._get_cursor() as cur:
        assert queries.get_card(cur, other['id'])['stage'] == 'responses'
        assert queries.card_assignments(cur, other['id'])[-1]['reason'] == 'recruiter_off'
    assert not service.context(REC2)['grant']


def test_pool_return_says_why_and_whose(world):
    """Владелец 09.12.2026: карточки, вернувшиеся в пул при отключении рекрутера, рекрутеры приняли за новые отклики со
    старой датой. Карточка пула, вернувшаяся от рекрутера, несёт pool_return: почему (отключение рекрутера, руководитель
    вручную, «без касаний» по сроку) и у кого была — у последнего, а не у первого. Свежий отклик и снова взятая карточка —
    без пометки. Доска — одним запросом на порцию, карточка — той же функцией."""
    service, clock = world['service'], world['clock']
    lead = ctx_of(world, LEAD_GRANT)
    _outcome, fresh = add_response(world, REC1, '8 705 555 24 01')
    idle = take_and_touch(world, REC2, '8 705 555 24 02')
    clock.now = NOW + timedelta(days=31)
    assert service.auto_return() == 1
    released = take_and_touch(world, REC1, '8 705 555 24 03')
    service.reassign(lead, released['id'], REC2, 'перераспределение')
    service.reassign(lead, released['id'], None, 'кандидат просил позже')
    retaken = take_and_touch(world, REC1, '8 705 555 24 04')
    service.reassign(lead, retaken['id'], None, 'в пул')
    service.take(ctx_of(world, REC2), retaken['id'])
    clock.now = NOW + timedelta(days=32, hours=3)
    left = take_and_touch(world, REC1, '8 705 555 24 05')
    assert service.deactivate_person(lead, REC1) == 1

    with world['db']._get_cursor() as cur:
        columns, _counts, _by_source = queries.board(cur, {'lead': True}, LEAD_GRANT, {})
        single = queries.attach_pool_returns(cur, [queries.get_card(cur, left['id'])])[0]
    marks = {card['id']: card['pool_return'] for card in columns['responses']}
    assert set(marks) == {fresh['id'], idle['id'], released['id'], left['id']}
    assert marks[fresh['id']] is None
    assert marks[idle['id']] == {'reason': 'auto_timeout', 'at': NOW + timedelta(days=31), 'by_name': 'Система',
                                 'comment': 'Без касаний %s дней' % rules.IDLE_RETURN_DAYS, 'recruiter_name': 'Второй Рекрутер'}
    assert marks[released['id']] == {'reason': 'release', 'at': NOW + timedelta(days=31), 'by_name': 'Выданный Руководитель',
                                     'comment': 'кандидат просил позже', 'recruiter_name': 'Второй Рекрутер'}
    assert marks[left['id']] == {'reason': 'recruiter_off', 'at': NOW + timedelta(days=32, hours=3),
                                 'by_name': 'Выданный Руководитель', 'comment': None, 'recruiter_name': 'Первый Рекрутер'}
    assert single['pool_return'] == marks[left['id']]
    # Взятая снова — в работе, пометки нет и ключа тоже: доска не спрашивает возврат у карточек вне пула.
    again = next(card for card in columns['in_work'] if card['id'] == retaken['id'])
    assert 'pool_return' not in again
    with world['db']._get_cursor() as cur:
        assert queries.pool_returns(cur, []) == {}
        assert set(queries.pool_returns(cur, [retaken['id'], fresh['id'], left['id']])) == {left['id']}


# ─── Планировщик (ТЗ 7.1, 8.3) ────────────────────────────────────────────────

def test_auto_return_and_next_contact_notifications(world):
    service, clock, sent = world['service'], world['clock'], world['sent']
    me = ctx_of(world, REC1)
    idle = take_and_touch(world, REC1, '8 705 321 00 01')
    fresh = take_and_touch(world, REC1, '8 705 321 00 02')
    clock.now = NOW + timedelta(days=20)
    service.touch(me, fresh['id'], {'kind': 'comment', 'body': 'живая', 'next_contact_at': (NOW + timedelta(days=21)).isoformat()})
    clock.now = NOW + timedelta(days=31)
    assert service.auto_return() == 1
    with world['db']._get_cursor() as cur:
        card = queries.get_card(cur, idle['id'])
        assert card['stage'] == 'responses' and card['recruiter_id'] is None
        assert queries.card_assignments(cur, idle['id'])[-1]['reason'] == 'auto_timeout'
        kinds = {row['kind'] for row in queries.bell(cur, REC1, 20)[1]}
        assert notices.KIND_RETURNED in kinds
        assert notices.KIND_RETURNED in {row['kind'] for row in queries.bell(cur, HR_HEAD, 20)[1]}
        # Супер-админу без выдачи «Вернулась в пул» не приходит (владелец 20.11.2026).
        cur.execute("SELECT user_id FROM hiring_notifications WHERE kind = %s ORDER BY user_id", (notices.KIND_RETURNED,))
        assert [row[0] for row in cur.fetchall()] == [HR_HEAD, LEAD_GRANT, REC1]
        assert queries.get_card(cur, fresh['id'])['stage'] == 'in_work'
    assert len(sent) == 1 and sent[0][0] == 1010 and 'вернулась в пул' in sent[0][1]
    assert sent[0][2]['inline_keyboard'][0][0]['url'] == 'https://portal.test/?view=hiring&card=%s' % idle['id']
    # Дата следующего контакта наступила — одно уведомление, повторный прогон молчит.
    assert service.notify_next_contacts() == 1
    assert service.notify_next_contacts() == 0
    with world['db']._get_cursor() as cur:
        rows = [row for row in queries.bell(cur, REC1, 20)[1] if row['kind'] == notices.KIND_NEXT_CONTACT]
        assert len(rows) == 1 and rows[0]['tone'] == 'warning'
        # Открыл карточку — уведомления по ней погашены.
        queries.mark_card_seen(cur, REC1, fresh['id'], clock.now)
        assert not [row for row in queries.bell(cur, REC1, 20)[1] if row['card_id'] == fresh['id']]
    clock.now = NOW + timedelta(days=40)
    assert service.overdue_digest() == 1
    assert 'просроченные задачи' in sent[-1][1]


# ─── «Не отвечает звонок/чат» (владелец 20.11.2026) ──────────────────────────────

def _taken(world, user_id, phone):
    outcome, card = add_response(world, user_id, phone)
    assert outcome == 'created'
    return world['service'].take(ctx_of(world, user_id), card['id'])


def _stage(world, card_id):
    with world['db']._get_cursor() as cur:
        card = queries.get_card(cur, card_id)
    return card['stage'], card['substage'], card['recruiter_id']


def test_silent_candidates_go_to_no_response_after_48_hours(world):
    """«Те, кто в работе, не отвечают ни на звонок, ни на ватсап… уходят в «Не отвечает звонок/чат»»: срок — 48 часов с
    первой попытки связаться (схема владельца 04.12.2026: «После 48 часов переходит на не ответивших»; до этого 72;
    «с первой попытки» — его же решение 20.11.2026). Не связывались, дозвонились, кандидат ответил после попытки —
    карточка остаётся «В работе»; ответ после новой попытки снова запускает срок. Отметка «Недозвон / не ответил» рукой
    рекрутера — такая же попытка, «Дозвон» рукой — такой же ответ."""
    service, clock = world['service'], world['clock']
    assert rules.NO_RESPONSE_HOURS == 48
    H = rules.NO_RESPONSE_HOURS
    me = ctx_of(world, REC1)
    marked = _taken(world, REC1, '+77055558908')            # «Недозвон / не ответил» кнопкой: звонили мимо портала
    marked_back = _taken(world, REC1, '+77055558909')       # недозвон, потом «Дозвон» кнопкой — ответил
    service.set_substage(me, marked['id'], 'no_answer')
    service.touch(me, marked_back['id'], {'kind': 'call', 'result': 'no_answer'})
    called = _taken(world, REC1, '+77055558901')            # звонок без ответа
    written = _taken(world, REC1, '+77055558902')           # наше сообщение в WhatsApp без ответа
    untouched = _taken(world, REC1, '+77055558903')         # с ним не связывались
    reached = _taken(world, REC1, '+77055558904')           # дозвонились
    answered = _taken(world, REC1, '+77055558905')          # не дозвонились, но он написал в WhatsApp
    invited = take_and_touch(world, REC1, '+77055558906')   # дальше «В работе» — не трогаем
    reapplied = _taken(world, REC1, '+77055558907')         # не дозвонились, но он откликнулся снова
    service.touch(me, called['id'], {'kind': 'call', 'result': 'no_answer'})
    service.touch(me, written['id'], {'kind': 'whatsapp'})
    service.touch(me, reached['id'], {'kind': 'call', 'result': 'dial'})
    service.touch(me, answered['id'], {'kind': 'call', 'result': 'no_answer'})
    service.touch(me, reapplied['id'], {'kind': 'call', 'result': 'no_answer'})
    # Чат «ответившего» открыт из карточки — его ответ виден только перепиской, без касания «повторный отклик».
    _chat_poll(service)
    assert service.wa_open_card_chat(me, answered['id'])['key'] == '+77055558905'
    service.move(me, invited['id'], 'invited_office', {'office_visit_at': (NOW + timedelta(days=1)).isoformat()})
    clock.now = NOW + timedelta(hours=10)
    service.wa_events({'events': [wa_event('nr1', phone='77055558905', ts=WA_TS + 10 * 3600, text='Перезвоните вечером')]})
    with world['db']._get_cursor() as cur:
        assert not [t for t in queries.card_touches(cur, answered['id']) if t['kind'] == 'repeat_response']
    assert add_response(world, REC2, '+77055558907')[0] == 'repeat'
    assert service.set_substage(me, marked_back['id'], 'dial')['substage'] == 'dial'
    clock.now = NOW + timedelta(hours=H - 1, minutes=59)
    assert service.archive_silent() == 0
    clock.now = NOW + timedelta(hours=H)
    assert service.archive_silent() == 3
    assert _stage(world, called['id']) == ('no_response', None, REC1)
    assert _stage(world, written['id']) == ('no_response', None, REC1)
    assert _stage(world, marked['id']) == ('no_response', None, REC1)
    for card in (untouched, reached, answered, reapplied, marked_back):
        assert _stage(world, card['id'])[0] == 'in_work'
    assert _stage(world, invited['id'])[0] == 'invited_office'
    assert service.archive_silent() == 0                     # повторный прогон ничего не трогает
    with world['db']._get_cursor() as cur:
        stages = queries.card_stages(cur, called['id'])
        touches = queries.card_touches(cur, called['id'])
        desk = [card['id'] for card in queries.cards_of_recruiter_open(cur, REC1)]
    assert (stages[-1]['stage'], stages[-1]['by_user_name']) == ('no_response', 'Система')
    assert touches[-1]['kind'] == 'system' and touches[-1]['result'] == 'no_response'
    assert touches[-1]['body'] == 'Не отвечает на звонки и WhatsApp 48 часов — в «Не отвечает звонок/чат»'
    assert called['id'] in desk                              # за рекрутером, хоть и в архиве
    # Тот, кто ответил, молчит после нашей новой попытки — срок от неё.
    clock.now = NOW + timedelta(hours=80)
    service.touch(me, answered['id'], {'kind': 'whatsapp'})
    clock.now = NOW + timedelta(hours=80 + H - 1, minutes=59)
    assert service.archive_silent() == 0
    clock.now = NOW + timedelta(hours=80 + H)
    assert service.archive_silent() == 1 and _stage(world, answered['id'])[0] == 'no_response'
    # Архив — не «В работе»: ни задач на сегодня, ни возврата в пул через месяц без касаний.
    clock.now = NOW + timedelta(days=40)
    # Без касаний месяц в пул уходят «не связывались», «дозвонились» (звонком и отметкой), «откликнулся снова» и
    # «приглашён в офис» — архив остаётся.
    assert service.auto_return() == 5
    assert _stage(world, called['id'])[0] == 'no_response'


def _mark_thinking_in_work(world, card_id, at, author=REC1):
    """«Думает» «В работе», как его отмечали 05–07.12.2026, до переноса кнопки за собеседование: подстатус и строка ленты
    mark_thinking. Новой такой отметки сервер не ставит — в тесте её кладут в базу, как она лежит у прежних карточек."""
    with world['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_cards SET substage = 'thinking', no_answer_streak = 0, last_touch_at = %s WHERE id = %s",
                    (at, card_id))
        queries.add_touch(cur, card_id, rules.TOUCH_SYSTEM, 'mark_thinking', 'Отмечено: Думает', author, 'Первый Рекрутер', at,
                          meta={'substage': 'thinking'})


def test_thinking_comes_after_the_interview(world):
    """Владелец 07.12.2026: «Кнопку думает нужно поставить после собеседования, потому что оператор обдумывает решение
    после собеса». «В работе» отметки «Думает» больше нет; после собеседования — в офисе после «Пришел», онлайн после
    проведённого — и записанного итога рекрутер отмечает «Думает» (строка ленты). Решил — на обучение прямо из «Думает»;
    отказ — как всегда; снятая отметка возвращает «Пришел» / «Проведено», собеседование остаётся в счёте. Сколько думают —
    плитка «Отчётов»."""
    service, clock = world['service'], world['clock']
    me, lead, trainer, other = ctx_of(world, REC1), ctx_of(world, LEAD_GRANT), ctx_of(world, TRAINER), ctx_of(world, REC2)
    # «В работе» «Думает» не ставится — ни рекрутером, ни руководителем.
    fresh = take_and_touch(world, REC1, '8 705 840 00 01')
    for ctx in (me, lead):
        with pytest.raises(HiringError) as caught:
            service.set_substage(ctx, fresh['id'], 'thinking')
        assert caught.value.code == 'HIRING_BAD_SUBSTAGE'
    # Офис: до «Пришел» и до итога — рано.
    card = service.move(me, fresh['id'], 'invited_office', {'office_visit_at': '2026-10-16T10:00'})
    with pytest.raises(HiringError) as caught:
        service.set_substage(me, card['id'], 'thinking')
    assert (caught.value.code, caught.value.message) == ('HIRING_THINKING_EARLY', 'Сначала отметьте «Пришел»')
    clock.now = datetime(2026, 10, 16, 10, 20)
    card = service.set_substage(me, card['id'], 'came')
    with pytest.raises(HiringError) as caught:
        service.set_substage(me, card['id'], 'thinking')
    assert (caught.value.code, caught.value.message) == ('HIRING_THINKING_EARLY', 'Сначала запишите итог собеседования')
    service.interview_result(me, card['id'], {'result': 'Подходит, хочет подумать до завтра'})
    # Отмечают закреплённый рекрутер и руководитель; тренер и чужой рекрутер — нет.
    for ctx, code in ((trainer, 'HIRING_FORBIDDEN'), (other, 'HIRING_NOT_FOUND')):
        with pytest.raises(HiringError) as caught:
            service.set_substage(ctx, card['id'], 'thinking')
        assert caught.value.code == code
    clock.now = datetime(2026, 10, 16, 11, 0)
    card = service.set_substage(me, card['id'], 'thinking')
    assert (card['stage'], card['substage'], card['last_touch_at']) == ('invited_office', 'thinking', clock.now)
    assert card['interview_at'] == datetime(2026, 10, 16, 10, 0) and card['interview_result'] == 'Подходит, хочет подумать до завтра'
    with world['db']._get_cursor() as cur:
        mark = queries.card_touches(cur, card['id'])[-1]
        assert (mark['kind'], mark['result'], mark['body'], mark['author_id']) == (
            'system', 'thinking', 'Кандидат думает после собеседования', REC1)
        assert len(queries.card_interviews(cur, card['id'])) == 1
    assert service.set_substage(me, card['id'], 'thinking')['substage'] == 'thinking'      # второе нажатие — ничего
    # Думающий уже был на собеседовании: «Не пришел» и перенос визита закрыты; «Пришел» не снять, пока стоит «Думает».
    with pytest.raises(HiringError) as caught:
        service.move(me, card['id'], 'no_response', {})
    assert caught.value.code == 'HIRING_ALREADY_CAME'
    with pytest.raises(HiringError) as caught:
        service.reschedule(me, card['id'], {'when': '2026-10-20T10:00', 'reason': 'plans'})
    assert caught.value.code == 'HIRING_ALREADY_HELD'
    for substage in ('expected', 'no_show', None):
        with pytest.raises(HiringError) as caught:
            service.set_substage(me, card['id'], substage)
        assert caught.value.code == 'HIRING_BAD_SUBSTAGE', substage
    # Итог правят и у думающего — отметка остаётся.
    card = service.interview_result(me, card['id'], {'result': 'Подходит, решит до пятницы'})
    assert (card['substage'], card['interview_result']) == ('thinking', 'Подходит, решит до пятницы')
    # Сколько думают — плитка «Отчётов».
    with world['db']._get_cursor() as cur:
        filters = reports.parse_filters({'month': '2026-10'})
        tiles = {tile['key']: tile for tile in reports.dashboard(cur, filters)['totals']}
        assert tiles['total:thinking']['label'] == 'Думает' and tiles['total:thinking']['value'] == 1
        assert 'прошёл собеседование' in tiles['total:thinking']['hint']
        assert reports.card_ids_for(cur, filters, 'total:thinking') == [card['id']]
        labels = [tile['label'] for tile in reports.dashboard(cur, filters)['totals']]
        assert labels[labels.index('Недозвон / не ответил') + 1] == 'Думает'
    # Снять по ошибке — обратно «Пришел»: собеседование и итог остаются, второй строки собеседования нет.
    card = service.set_substage(me, card['id'], 'came')
    assert (card['substage'], card['interview_result']) == ('came', 'Подходит, решит до пятницы') and card['interview_id']
    with world['db']._get_cursor() as cur:
        assert len(queries.card_interviews(cur, card['id'])) == 1
        assert [t['result'] for t in queries.card_touches(cur, card['id'])][-3:] == ['thinking', 'interview_result', 'thinking_undone']
        assert queries.card_touches(cur, card['id'])[-1]['body'] == 'Отметка «Думает» снята'
    # Решил — на обучение прямо из «Думает».
    service.set_substage(lead, card['id'], 'thinking')
    moved = service.move(me, card['id'], 'invited_training', trainee(world['group_id']))
    assert (moved['stage'], moved['substage']) == ('invited_training', None)
    with world['db']._get_cursor() as cur:
        assert queries.card_stages(cur, card['id'])[-1]['stage'] == 'invited_training'
    # Онлайн: «Думает» — после итога; итог у думающего не сбрасывает отметку в «Проведено»; отказ — из «Думает».
    online = take_and_touch(world, REC1, '8 705 840 00 02')
    online = service.move(me, online['id'], 'online_interview', {'online_at': '2026-10-17T15:00'})
    with pytest.raises(HiringError) as caught:
        service.set_substage(me, online['id'], 'thinking')
    assert (caught.value.code, caught.value.message) == ('HIRING_THINKING_EARLY', 'Сначала запишите итог собеседования онлайн')
    with pytest.raises(HiringError) as caught:
        service.set_substage(me, online['id'], 'done')                         # «Проведено» ставит только итог
    assert caught.value.code == 'HIRING_BAD_SUBSTAGE'
    clock.now = datetime(2026, 10, 17, 15, 40)
    online = service.interview_result(me, online['id'], {'result': 'Сомневается из-за графика'})
    assert online['substage'] == 'done'
    online = service.set_substage(me, online['id'], 'thinking')
    assert online['substage'] == 'thinking'
    online = service.interview_result(me, online['id'], {'result': 'Сомневается из-за графика 2/2'})
    assert online['substage'] == 'thinking'
    with pytest.raises(HiringError) as caught:
        service.set_substage(me, online['id'], 'expected')
    assert caught.value.code == 'HIRING_BAD_SUBSTAGE'
    assert service.set_substage(me, online['id'], 'done')['substage'] == 'done'
    service.set_substage(me, online['id'], 'thinking')
    with world['db']._get_cursor() as cur:
        doubts = queries.reason_by_name(cur, 'refusal_candidate', 'Другое')
    refused = service.move(me, online['id'], 'refused', {'initiator': 'candidate', 'reason_id': doubts['id'], 'comment': 'Выбрал другую работу'})
    assert (refused['stage'], refused['is_closed']) == ('refused', True)
    # Закрытой карточке «Думает» не ставят.
    with pytest.raises(HiringError) as caught:
        service.set_substage(me, online['id'], 'thinking')
    assert caught.value.code in ('HIRING_BAD_SUBSTAGE', 'HIRING_CLOSED')


def test_thinking_marked_in_work_before_the_move_stays_until_the_candidate_decides(world):
    """«Думает» «В работе» (05–07.12.2026, до переноса кнопки за собеседование) у карточек, отмеченных тогда: наше сообщение
    и звонок, где кандидат ответил, отметку не снимают, недозвон — снимает. Отметка — ответ кандидата: срок молчания с неё
    считается заново, а наша новая попытка без ответа — как у всех, 48 часов до «Не отвечает звонок/чат». Решил —
    приглашают прямо из «Думает». В плитку «Думает» (после собеседования) такие карточки не идут."""
    service, clock = world['service'], world['clock']
    H = rules.NO_RESPONSE_HOURS
    me = ctx_of(world, REC1)
    card = _taken(world, REC1, '+77055558931')
    service.touch(me, card['id'], {'kind': 'call', 'result': 'no_answer'})
    clock.now = NOW + timedelta(hours=1)
    _mark_thinking_in_work(world, card['id'], clock.now)
    with world['db']._get_cursor() as cur:
        card = queries.get_card(cur, card['id'])
        assert card['substage'] == 'thinking' and card['no_answer_streak'] == 0
        filters = reports.parse_filters({'month': '2026-10'})
        tiles = {tile['key']: tile for tile in reports.dashboard(cur, filters)['totals']}
        assert tiles['total:thinking']['value'] == 0
    # Отметка после недозвона — ответ: срок молчания с недозвона не идёт.
    clock.now = NOW + timedelta(hours=H + 1)
    assert service.archive_silent() == 0 and _stage(world, card['id'])[:2] == ('in_work', 'thinking')
    assert service.touch(me, card['id'], {'kind': 'call', 'result': 'dial'})['substage'] == 'thinking'
    clock.now = NOW + timedelta(hours=H + 2)
    assert service.touch(me, card['id'], {'kind': 'whatsapp'})['substage'] == 'thinking'
    # Наше сообщение без ответа 48 часов — кандидат молчит, как и у всех.
    clock.now = NOW + timedelta(hours=2 * H + 2) - timedelta(minutes=1)
    assert service.archive_silent() == 0
    clock.now = NOW + timedelta(hours=2 * H + 2)
    assert service.archive_silent() == 1 and _stage(world, card['id'])[0] == 'no_response'
    clock.now = NOW
    # Недозвон снимает «Думает»; кандидат решил — приглашают сразу из «Думает».
    other = _taken(world, REC1, '+77055558932')
    _mark_thinking_in_work(world, other['id'], clock.now)
    other = service.touch(me, other['id'], {'kind': 'call', 'result': 'no_answer'})
    assert (other['substage'], other['no_answer_streak']) == ('no_answer', 1)
    _mark_thinking_in_work(world, other['id'], clock.now)
    moved = service.move(me, other['id'], 'invited_office', {'office_visit_at': (NOW + timedelta(days=1)).isoformat()})
    assert (moved['stage'], moved['substage']) == ('invited_office', 'expected')
    # Другой статус связи рукой снимает прежнюю отметку, а вернуть «Думает» «В работе» уже нельзя.
    third = _taken(world, REC1, '+77055558933')
    _mark_thinking_in_work(world, third['id'], clock.now)
    assert service.set_substage(me, third['id'], 'dial')['substage'] == 'dial'
    with pytest.raises(HiringError) as caught:
        service.set_substage(me, third['id'], 'thinking')
    assert caught.value.code == 'HIRING_BAD_SUBSTAGE'


def test_no_response_card_comes_back_when_candidate_answers(world):
    """Из «Не отвечает звонок/чат» карточка возвращается «В работу» к тому же рекрутеру сама — кандидат написал в
    WhatsApp, дозвонились, повторный отклик — или руками закреплённого рекрутера; тогда 72 часа считаются заново.
    Отказ — руками, с причиной. Руководитель может вернуть её в пул; рекрутер уходит — его архив уходит в пул."""
    service, clock = world['service'], world['clock']
    me, lead, other = ctx_of(world, REC1), ctx_of(world, LEAD_GRANT), ctx_of(world, REC2)
    cards = [_taken(world, REC1, '+7705555891%d' % index) for index in range(7)]
    for card in cards:
        service.touch(me, card['id'], {'kind': 'call', 'result': 'no_answer'})
    _chat_poll(service)
    service.wa_open_card_chat(me, cards[0]['id'])           # чат открыт из карточки — привязан к ней
    clock.now = NOW + timedelta(hours=73)
    assert service.archive_silent() == 7
    by_whatsapp, by_call, by_repeat, by_hand, refused, released, by_first_message = cards
    # Написал в WhatsApp: в привязанный чат и первым сообщением на номер найма.
    service.wa_events({'events': [wa_event('back1', phone='77055558910', ts=WA_TS + 74 * 3600, text='Извините, был занят'),
                                  wa_event('back2', phone='77055558916', ts=WA_TS + 74 * 3600, text='Здравствуйте')]})
    assert _stage(world, by_whatsapp['id']) == ('in_work', 'whatsapp', REC1)
    assert _stage(world, by_first_message['id']) == ('in_work', 'whatsapp', REC1)
    with world['db']._get_cursor() as cur:
        touches = queries.card_touches(cur, by_whatsapp['id'])
        assert touches[-1]['result'] == 'back_to_work' and 'WhatsApp' in touches[-1]['body']
        assert not [t for t in touches if t['kind'] == 'repeat_response']
        assert 'WhatsApp' in queries.card_touches(cur, by_first_message['id'])[-1]['body']
    # Дозвонились из архива; недозвон — остаётся там.
    service.touch(me, by_call['id'], {'kind': 'call', 'result': 'no_answer'})
    assert _stage(world, by_call['id'])[0] == 'no_response'
    service.touch(me, by_call['id'], {'kind': 'call', 'result': 'dial'})
    assert _stage(world, by_call['id']) == ('in_work', 'dial', REC1)
    # Откликнулся снова.
    assert add_response(world, REC2, '+77055558912')[0] == 'repeat'
    assert _stage(world, by_repeat['id']) == ('in_work', None, REC1)
    # Вернуть руками может только закреплённый рекрутер или руководитель; 72 часа — заново, с возврата.
    with pytest.raises(HiringError):
        service.move(other, by_hand['id'], 'in_work', {})
    assert service.move(me, by_hand['id'], 'in_work', {})['stage'] == 'in_work'
    assert service.archive_silent() == 0
    service.touch(me, by_hand['id'], {'kind': 'call', 'result': 'no_answer'})
    clock.now = NOW + timedelta(hours=73 + 72)
    assert service.archive_silent() == 1 and _stage(world, by_hand['id'])[0] == 'no_response'
    # Отказ из архива — с причиной.
    with world['db']._get_cursor() as cur:
        no_contact = queries.reason_by_name(cur, 'refusal_candidate', rules.REASON_NO_CONTACT)
    closed = service.move(me, refused['id'], 'refused', {'initiator': 'candidate', 'reason_id': no_contact['id']})
    assert closed['stage'] == 'refused' and closed['is_closed']
    # Руководитель возвращает в пул; уходящий рекрутер отдаёт пулу и архив.
    assert service.reassign(lead, released['id'], None, 'другому рекрутеру')['stage'] == 'responses'
    assert service.deactivate_person(lead, REC1) >= 1
    assert _stage(world, by_hand['id']) == ('responses', None, None)


def test_no_response_rechecks_rule_under_card_lock(world, monkeypatch):
    """Ответ кандидата, пришедший между выборкой молчащих и блокировкой карточки, её оставляет «В работе»: правило
    перепроверяется под блокировкой."""
    service, clock = world['service'], world['clock']
    me = ctx_of(world, REC1)
    card = _taken(world, REC1, '+77055558930')
    service.touch(me, card['id'], {'kind': 'call', 'result': 'no_answer'})
    clock.now = NOW + timedelta(hours=73)
    real = queries.silent_cards

    def answered_meanwhile(cursor, deadline, card_id=None):
        return [] if card_id else real(cursor, deadline)

    monkeypatch.setattr(queries, 'silent_cards', answered_meanwhile)
    assert service.archive_silent() == 0 and _stage(world, card['id'])[0] == 'in_work'


def test_board_and_report_show_no_response(world):
    """Архив — последняя колонка доски; в «Отчётах» — плитка «Не отвечает звонок/чат» по когорте."""
    service, clock = world['service'], world['clock']
    me = ctx_of(world, REC1)
    card = _taken(world, REC1, '+77055558920')
    service.touch(me, card['id'], {'kind': 'whatsapp'})
    clock.now = NOW + timedelta(hours=72)
    assert service.archive_silent() == 1
    caps = access.capabilities(ctx_of(world, LEAD_GRANT))
    with world['db']._get_cursor() as cur:
        columns, counts, _by_source = queries.board(cur, caps, LEAD_GRANT, {})
        data = reports.dashboard(cur, reports.parse_filters({'month': NOW.strftime('%Y-%m')}), with_ids=True)
    assert counts.get('no_response') == 1 and [c['id'] for c in columns['no_response']] == [card['id']]
    assert rules.STAGE_CODES[-1] == 'no_response'
    tiles = [tile for tile in data['totals'] if tile['key'] == 'total:no_response']
    assert [(tile['label'], tile['value']) for tile in tiles] == [('Не отвечает звонок/чат', 1)]


# ─── Источники: файл, вебхук, OLX (ТЗ 5) ──────────────────────────────────────

def test_upload_contacts(world):
    service = world['service']
    lead = ctx_of(world, LEAD_GRANT)
    add_response(world, REC1, '8 705 000 00 01')      # открытая карточка — строка станет повторным откликом
    raw = ('ФИО;Телефон;Город\nА;8 705 000 00 01;Алматы\nБ;8 705 000 00 02;Астана\nВ;8 705 000 00 02;Астана\n'
           'Г;+7 777 999 88 77;Алматы\nД;нет;\n').encode('utf-8')
    with pytest.raises(HiringError) as caught:
        service.upload_contacts(ctx_of(world, REC1), raw, 'база.csv', world['sources']['base_bought']['id'])
    assert caught.value.code == 'HIRING_FORBIDDEN'
    with pytest.raises(HiringError) as caught:
        service.upload_contacts(lead, raw, 'база.csv', world['sources']['manual']['id'])
    assert caught.value.code == 'HIRING_NEED_SOURCE'
    batch = service.upload_contacts(lead, raw, 'база.csv', world['sources']['base_bought']['id'])
    assert (batch['total_rows'], batch['loaded'], batch['duplicates'], batch['errors']) == (5, 1, 1, 3)
    assert [row['error'] for row in batch['error_rows']] == ['Повтор номера в файле', 'Телефон действующего сотрудника', 'Пустой или неразборный номер']
    with world['db']._get_cursor() as cur:
        total, rows = queries.list_cards(cur, {'lead': True}, SUPER, {'stage': 'contacts'})
        assert total == 1 and rows[0]['phone'] == '+77050000002' and rows[0]['batch_id'] == batch['id']
        assert rows[0]['source_name'] == 'Купленная база'


def test_external_intake(world):
    service = world['service']
    results = service.external_intake([
        {'phone': '8 705 800 00 01', 'name': 'Таргет Один', 'city': 'Алматы', 'campaign': 'осень', 'ref': 'https://fb.com/lead/1'},
        {'phone': '8 705 800 00 01'},
        {'phone': 'мусор'},
        {'phone': '+7 777 999 88 77'},
    ], source_code='target', actor_label='Партнёр: тест')
    assert [row['status'] for row in results] == ['created', 'repeat', 'invalid', 'employee']
    with world['db']._get_cursor() as cur:
        card = queries.get_card(cur, results[0]['card_id'])
        assert card['source_code'] == 'target' and card['campaign'] == 'осень' and card['full_name'] == 'Таргет Один'
        assert queries.get_integration(cur, 'webhook')['received_total'] == 2
    with pytest.raises(HiringError):
        service.external_intake([{'phone': '8 705 800 00 09'}], source_code='nope', actor_label='x')


def test_olx_feed(world):
    service = world['service']
    with world['db']._get_cursor() as cur:
        cur.execute("""
            CREATE TABLE olx_journal (id bigserial PRIMARY KEY, cabinet_code text, thread_id text, message_at timestamp,
                                      phone_normalized text, result text, created_at timestamp);
            CREATE TABLE olx_threads (cabinet_code text, thread_id text, interlocutor_name text, advert_title text);
            INSERT INTO olx_journal (cabinet_code, thread_id, message_at, phone_normalized, result, created_at)
                 VALUES ('itaxi', 't-old', '2026-10-01 10:00', '+77055550001', 'lead_created', '2026-10-01 10:00');
        """)
    # Кабинеты «для найма» не выбраны: опрос только ставит закладку на конец журнала и ничего не берёт —
    # кабинеты лидов (таксопарки) к рекрутерам не попадают (владелец 30.10.2026).
    assert service.pull_olx() == 0
    with world['db']._get_cursor() as cur:
        state = queries.get_integration(cur, 'olx')
        assert state['cursor'] == {'journal_id': 1} and state['state'] == 'not_configured'
        assert 'не выбраны' in state['last_error']
        cur.execute("""
            INSERT INTO olx_threads VALUES ('itaxi', 't-new', 'Ерлан', 'Водитель в iTaxi');
            INSERT INTO olx_journal (cabinet_code, thread_id, message_at, phone_normalized, result, created_at) VALUES
                ('itaxi', 't-new', '2026-10-15 11:00', '+77055550002', 'lead_created', '2026-10-15 11:00'),
                ('itaxi', 't-skip', '2026-10-15 11:05', NULL, 'canned_reply', '2026-10-15 11:05'),
                ('jana', 't-dup', '2026-10-15 11:10', '+77055550002', 'duplicate', '2026-10-15 11:10'),
                ('jana', 't-other', '2026-10-15 11:20', '+77055550003', 'lead_created', '2026-10-15 11:20');
        """)
    assert service.pull_olx() == 0            # по-прежнему пусто: закладка уехала на конец журнала
    with world['db']._get_cursor() as cur:
        assert queries.get_integration(cur, 'olx')['cursor'] == {'journal_id': 5}
        assert queries.list_cards(cur, {'lead': True}, SUPER, {'source_id': world['sources']['olx']['id']})[0] == 0
        # Руководитель выбрал кабинет «для найма» — берутся только его чаты, появившиеся после закладки.
        queries.set_integration_settings(cur, 'olx', {'cabinets': ['itaxi']}, NOW)
        cur.execute("""
            INSERT INTO olx_threads VALUES ('itaxi', 't-hire', 'Асель', 'Оператор колл-центра');
            INSERT INTO olx_journal (cabinet_code, thread_id, message_at, phone_normalized, result, created_at) VALUES
                ('itaxi', 't-hire', '2026-10-16 09:00', '+77055550004', 'lead_created', '2026-10-16 09:00'),
                ('jana', 't-park', '2026-10-16 09:05', '+77055550005', 'lead_created', '2026-10-16 09:05'),
                ('itaxi', 't-hire', '2026-10-16 09:30', '+77055550004', 'duplicate', '2026-10-16 09:30');
        """)
    assert service.pull_olx() == 2
    with world['db']._get_cursor() as cur:
        total, rows = queries.list_cards(cur, {'lead': True}, SUPER, {'source_id': world['sources']['olx']['id']})
        assert total == 1
        card = rows[0]
        assert card['full_name'] == 'Асель' and card['vacancy_text'] == 'Оператор колл-центра'
        assert card['platform_ref'] == 'olx:itaxi:t-hire' and card['received_at'] == datetime(2026, 10, 16, 9, 0)
        assert [t['kind'] for t in queries.card_touches(cur, card['id'])] == ['repeat_response']
        assert queries.get_integration(cur, 'olx')['cursor'] == {'journal_id': 8}
        assert queries.open_card_by_phone(cur, '+77055550005') is None   # кабинет лидов — мимо воронки


# ─── Мост hh.kz (hiring/hh.py, владелец 23.11.2026) ────────────────────────────

HH_NOW = datetime(2026, 11, 23, 13, 0)
HH_OPERATOR, HH_SUPERVISOR, HH_MARKETER = '139079696', '139445254', '139508734'


def hh_item(topic, phone, vacancy=HH_OPERATOR, at='2026-11-23T10:30:00.37+03:00', **extra):
    item = {'topic_id': str(topic), 'vacancy_id': vacancy, 'vacancy_name': 'Оператор call-центра', 'responded_at': at,
            'last_name': 'Кандидатов', 'first_name': 'Кандидат', 'middle_name': '', 'phone': phone, 'city': 'Алматы',
            'resume_hash': 'a' * 38}
    item.update(extra)
    return item


def hh_push(world, items=(), **extra):
    payload = {'version': 'hh/1.0.0', 'session': 'ok', 'items': list(items),
               'account': {'manager': 'Руслан Тестов', 'employer': 'Ресурс Плюс KZ', 'employer_id': '10106941'},
               'vacancies': [{'id': HH_OPERATOR, 'name': 'Оператор call-центра', 'area': 'Алматы', 'responses': 152},
                             {'id': HH_MARKETER, 'name': 'Младший маркетолог', 'area': 'Алматы', 'responses': 250}]}
    payload.update(extra)
    return world['service'].hh_agent_push(payload)


def hh_track(world, *vacancies):
    """Вакансии hh, которые руководитель включил и связал с вакансией iCORE (владелец 17.12.2026: сами новые не идут), — с
    общей отсечки моста, остальные настройки — как были."""
    with world['db']._get_cursor() as cur:
        stored = queries.get_integration(cur, 'hh')['settings']['vacancies']
        queries.hh_save_settings(cur, world['clock'].now, dict(stored, **{
            key: {'on': True, 'vacancy_id': world['vacancy_id']} for key in vacancies}))


def hh_alerts(world):
    with world['db']._get_cursor() as cur:
        cur.execute("SELECT user_id, title, body FROM hiring_notifications WHERE kind = 'hh' AND read_at IS NULL "
                    "ORDER BY user_id")
        return cur.fetchall()


def test_hh_seed_keeps_owner_decisions(world):
    """Решения владельца 23.11.2026 («только новые с этой минуты», «все, кроме маркетолога») ложатся в настройки один
    раз: правку руководителя рестарт прода назад не возвращает."""
    with world['db']._get_cursor() as cur:
        row = queries.get_integration(cur, 'hh')
        assert row['settings'] == {'since': '2026-11-23T12:08:00', 'vacancies': {HH_MARKETER: {'on': False}}}
        assert row['state'] == 'not_configured' and row['last_error'] is None
        queries.hh_save_settings(cur, NOW, {HH_MARKETER: {'on': True}})
        schema.init_hiring_schema(cur)
        assert queries.get_integration(cur, 'hh')['settings']['vacancies'] == {HH_MARKETER: {'on': True}}
    # Мост ещё ни разу не приходил — сторожу тревожить не о чем.
    assert world['service'].hh_watchdog() is None


def test_hh_bridge_intake(world):
    world['clock'].now = HH_NOW
    hh_track(world, HH_OPERATOR, HH_SUPERVISOR)
    reply = hh_push(world, [
        hh_item(1, '+7 (701) 555-00-01'),                                                   # новый отклик
        hh_item(2, '+7 (701) 555-00-01', vacancy=HH_SUPERVISOR, vacancy_name='Супервайзер КЦ'),  # он же на вторую вакансию
        hh_item(3, '+7 (701) 555-00-03', vacancy=HH_MARKETER),                              # маркетолог выключен
        hh_item(4, '+7 (701) 555-00-04', at='2026-11-23T10:07:59+03:00'),                   # до отсечки 12:08 Алматы
        hh_item(5, '+998 90 123 45 67'),                                                    # номер не казахстанский
        hh_item(6, '+7 777 999 88 77'),                                                     # телефон сотрудника
        {'topic_id': '7', 'vacancy_id': HH_OPERATOR},                                       # без времени — не разобрать
    ])
    assert [r['outcome'] for r in reply['results']] == [
        'created', 'repeat', 'vacancy_off', 'before_since', 'no_phone', 'employee', 'invalid']
    # carried — вакансии, чьи отклики мост уже приносил (с любым исходом): мост hh/1.8.0 догоняет их пропущенное.
    # backfill — закреплённые за «Нелинейными вакансиями» вакансии hh (здесь их нет): мост hh/1.10.0 дочитывает их отклики.
    # auto_off / auto_on — где автоотклики не переносятся и где переносятся: «Переносить» никто не выбирал, поэтому
    # не переносятся нигде — ни у вакансии настроек, ни у тех, что мост видит в кабинете (владелец 11.12.2026).
    # on — чьи отклики нужны (мост hh/1.12.0 читает только их), off — остальные, для прежнего моста.
    assert reply['settings'] == {'since': '2026-11-23T12:08:00+05:00', 'on': sorted([HH_OPERATOR, HH_SUPERVISOR]),
                                 'off': [HH_MARKETER], 'since_by_vacancy': {},
                                 'auto_off': sorted([HH_OPERATOR, HH_SUPERVISOR, HH_MARKETER]), 'auto_on': [],
                                 'carried': sorted([HH_OPERATOR, HH_SUPERVISOR, HH_MARKETER]), 'backfill': {}}
    assert 120 <= reply['next_poll_sec'] <= 300               # днём — случайно, 2–5 минут
    with world['db']._get_cursor() as cur:
        card = queries.open_card_by_phone(cur, '+77015550001')
        assert (card['source_code'], card['stage'], card['kind']) == ('hh', 'responses', 'response')
        assert card['full_name'] == 'Кандидатов Кандидат' and card['city'] == 'Алматы'
        assert card['vacancy_text'] == 'Оператор call-центра' and card['vacancy_id'] == world['vacancy_id']
        assert card['received_at'] == datetime(2026, 11, 23, 12, 30, 0, 370000)
        assert card['platform_ref'] == 'https://hh.kz/resume/%s?vacancyId=%s&t=1' % ('a' * 38, HH_OPERATOR)
        assert [t['kind'] for t in queries.card_touches(cur, card['id'])] == ['repeat_response']
        for phone in ('+77015550003', '+77015550004'):
            assert queries.open_card_by_phone(cur, phone) is None
        row = queries.get_integration(cur, 'hh')
        assert row['state'] == 'ok' and row['last_error'] is None and row['received_total'] == 2
        assert row['last_ok_at'] == HH_NOW and row['cursor']['bridge']['session'] == 'ok'
        assert row['cursor']['bridge']['expect_sec'] == reply['next_poll_sec']     # сторож ждёт названную паузу
        assert row['cursor']['account']['employer'] == 'Ресурс Плюс KZ'
        assert [v['id'] for v in row['cursor']['vacancies']] == [HH_OPERATOR, HH_MARKETER]
        cur.execute("SELECT topic_id, outcome, card_id IS NOT NULL FROM hiring_hh_topics ORDER BY topic_id")
        assert cur.fetchall() == [(1, 'created', True), (2, 'repeat', True), (3, 'vacancy_off', False),
                                  (4, 'before_since', False), (5, 'no_phone', False), (6, 'employee', False)]
        # Новый отклик — в колокол всем рекрутерам (ТЗ 8.3), как с любой площадки.
        cur.execute("SELECT user_id FROM hiring_notifications WHERE kind = 'new_response' AND card_id = %s ORDER BY user_id",
                    (card['id'],))
        assert [row[0] for row in cur.fetchall()] == [REC1, REC2, REMOTE]
    # Тот же доклад ещё раз (мост перезапустился, ответ портала потерялся) — второй карточки и счёта нет; каталог
    # вакансий без перечитывания (vacancies: null) — прежний.
    again = hh_push(world, [hh_item(1, '+7 (701) 555-00-01'), hh_item(3, '+7 (701) 555-00-03', vacancy=HH_MARKETER)],
                    vacancies=None, account=None)
    assert [r['outcome'] for r in again['results']] == ['known', 'known']
    with world['db']._get_cursor() as cur:
        row = queries.get_integration(cur, 'hh')
        assert row['received_total'] == 2 and len(row['cursor']['vacancies']) == 2
        assert row['cursor']['account']['manager'] == 'Руслан Тестов'
    with pytest.raises(HiringError):
        hh_push(world, [hh_item(100 + n, '+7 701 555 10 %02d' % n) for n in range(101)])


def test_hh_auto_response_flag_and_vacancy_switch(world):
    """Владелец 07.12.2026: «интеграция передавала признак Автоотклик» — тег hh у отклика доходит до карточки (доска и
    карточка отдают его полем hh_auto_response); повторный автоотклик открытую карточку не помечает; мусор в теге — не
    автоотклик. «Выключить получение авто откликов в настройках вакансии» — выбор у вакансии, а владелец 11.12.2026: «Надо
    сделать так что бы у новых вакансий были отключены автоотклики дефолтно» — пока «Переносить» не выбрано, автоотклик —
    исход auto_off: карточки и повторного отклика нет, тег у темы остаётся, резюме и письмо не хранятся; обычные отклики
    той же вакансии идут, как прежде. Мост узнаёт из ответа, где автоотклики не переносятся (auto_off — и вакансии
    кабинета без выбора) и где переносятся (auto_on)."""
    world['clock'].now = HH_NOW
    service = world['service']
    icore = world['vacancy_id']
    # Оператора и супервайзера только что включили, про автоотклики ничего не выбрали: автоотклики не переносятся.
    hh_track(world, HH_OPERATOR, HH_SUPERVISOR)
    reply = hh_push(world, [hh_item(31, '+7 701 555 03 31', auto_response='AUTO_RESPONSE', letter='Хочу к вам',
                                    resume={'title': 'Оператор'}),
                            hh_item(32, '+7 701 555 03 32', auto_response='AUTO_RESPONSE_HH_PRO'),
                            hh_item(33, '+7 701 555 03 33'),
                            hh_item(34, '+7 701 555 03 34', auto_response='AWAITING_REPLY'),
                            hh_item(35, '+7 701 555 03 33', vacancy=HH_SUPERVISOR, auto_response='AUTO_RESPONSE')])
    assert [r['outcome'] for r in reply['results']] == ['auto_off', 'auto_off', 'created', 'created', 'auto_off']
    assert (reply['settings']['auto_off'], reply['settings']['auto_on']) == (sorted([HH_OPERATOR, HH_SUPERVISOR, HH_MARKETER]), [])
    with world['db']._get_cursor() as cur:
        assert [queries.open_card_by_phone(cur, phone) for phone in ('+77015550331', '+77015550332')] == [None, None]
        plain, other = (queries.open_card_by_phone(cur, phone) for phone in ('+77015550333', '+77015550334'))
        assert (plain['hh_auto_response'], other['hh_auto_response']) == (None, None)    # «AWAITING_REPLY» — не автоотклик
        assert queries.card_touches(cur, plain['id']) == []                            # автоотклик 35 — не повторный отклик
        cur.execute("SELECT topic_id, outcome, card_id, auto_response, letter IS NULL AND resume IS NULL FROM hiring_hh_topics "
                    "WHERE topic_id BETWEEN 31 AND 35 ORDER BY topic_id")
        assert cur.fetchall() == [
            (31, 'auto_off', None, 'AUTO_RESPONSE', True), (32, 'auto_off', None, 'AUTO_RESPONSE_HH_PRO', True),
            (33, 'created', plain['id'], None, True), (34, 'created', other['id'], None, True),
            (35, 'auto_off', None, 'AUTO_RESPONSE', True)]
        view = hh.view(queries.get_integration(cur, 'hh'), world['clock'].now)
    assert [(v['id'], v['auto_responses']) for v in view['vacancies']] == [(HH_OPERATOR, False), (HH_MARKETER, False)]
    # Руководитель выбрал у оператора «Переносить»: автоотклики оператора — в воронку с плашкой, супервайзера — нет.
    service.hh_settings({HH_OPERATOR: {'on': True, 'vacancy_id': world['vacancy_id'], 'auto_responses': True},
                         HH_SUPERVISOR: {'on': True, 'vacancy_id': icore}})
    reply = hh_push(world, [hh_item(36, '+7 701 555 03 36', auto_response='AUTO_RESPONSE'),
                            hh_item(37, '+7 701 555 03 33', auto_response='AUTO_RESPONSE_HH_PRO'),
                            hh_item(38, '+7 701 555 03 38', vacancy=HH_SUPERVISOR, auto_response='AUTO_RESPONSE')])
    assert [r['outcome'] for r in reply['results']] == ['created', 'repeat', 'auto_off']
    assert (reply['settings']['auto_off'], reply['settings']['auto_on']) == (sorted([HH_SUPERVISOR, HH_MARKETER]), [HH_OPERATOR])
    with world['db']._get_cursor() as cur:
        auto = queries.open_card_by_phone(cur, '+77015550336')
        assert (auto['hh_auto_response'], auto['vacancy_id']) == ('AUTO_RESPONSE', world['vacancy_id'])
        assert queries.open_card_by_phone(cur, '+77015550333')['hh_auto_response'] is None    # повтором не помечается
        assert [t['kind'] for t in queries.card_touches(cur, plain['id'])] == ['repeat_response']
        assert queries.open_card_by_phone(cur, '+77015550338') is None
        assert queries.get_integration(cur, 'hh')['settings']['vacancies'][HH_OPERATOR] == {
            'on': True, 'vacancy_id': world['vacancy_id'], 'auto_responses': True}
        # Доска и список отдают признак той же карточке; взятая в работу его не теряет.
        columns, _counts, _by_source = queries.board(cur, {'lead': True}, LEAD_GRANT, {})
        flags = {card['id']: card['hh_auto_response'] for card in columns['responses']}
        assert (flags[auto['id']], flags[plain['id']]) == ('AUTO_RESPONSE', None)
    service.take(ctx_of(world, REC1), auto['id'])
    with world['db']._get_cursor() as cur:
        assert queries.get_card(cur, auto['id'])['hh_auto_response'] == 'AUTO_RESPONSE'
        touches_before = len(queries.card_touches(cur, auto['id']))
    # Правка, которая об автооткликах молчит (страница, открытая до выкладки 11.12.2026), выбор «Переносить» не стирает.
    service.hh_settings({HH_OPERATOR: {'on': True, 'vacancy_id': icore}})
    reply = hh_push(world, [hh_item(39, '+7 701 555 03 39', auto_response='AUTO_RESPONSE')])
    assert [r['outcome'] for r in reply['results']] == ['created'] and reply['settings']['auto_on'] == [HH_OPERATOR]
    # «Не переносить»: тумблер отслеживания и связь с вакансией iCORE на месте; повторный автоотклик открытую карточку
    # не трогает; обычный отклик — как прежде.
    service.hh_settings({HH_OPERATOR: {'on': True, 'vacancy_id': world['vacancy_id'], 'auto_responses': False}})
    reply = hh_push(world, [hh_item(40, '+7 701 555 03 40', auto_response='AUTO_RESPONSE'),
                            hh_item(41, '+7 701 555 03 36', auto_response='AUTO_RESPONSE_HH_PRO'),
                            hh_item(42, '+7 701 555 03 42')])
    assert [r['outcome'] for r in reply['results']] == ['auto_off', 'auto_off', 'created']
    assert (reply['settings']['auto_off'], reply['settings']['auto_on']) == (sorted([HH_OPERATOR, HH_MARKETER]), [])
    with world['db']._get_cursor() as cur:
        assert queries.open_card_by_phone(cur, '+77015550340') is None
        assert queries.open_card_by_phone(cur, '+77015550342')['vacancy_id'] == world['vacancy_id']
        assert len(queries.card_touches(cur, auto['id'])) == touches_before                     # без «повторного отклика»
        cur.execute("SELECT topic_id, card_id, auto_response, letter, resume FROM hiring_hh_topics WHERE topic_id IN (40, 41) ORDER BY 1")
        assert cur.fetchall() == [(40, None, 'AUTO_RESPONSE', None, None), (41, None, 'AUTO_RESPONSE_HH_PRO', None, None)]
        row = queries.get_integration(cur, 'hh')
        assert row['settings']['vacancies'][HH_OPERATOR] == {'on': True, 'vacancy_id': world['vacancy_id'], 'auto_responses': False}
        view = hh.view(row, world['clock'].now)
    assert [(v['id'], v['auto_responses']) for v in view['vacancies']] == [(HH_OPERATOR, False), (HH_MARKETER, False)]
    # «Переносить» снова — автоотклики оператора опять заводят карточки.
    service.hh_settings({HH_OPERATOR: {'on': True, 'vacancy_id': world['vacancy_id'], 'auto_responses': True}})
    reply = hh_push(world, [hh_item(43, '+7 701 555 03 43', auto_response='AUTO_RESPONSE')])
    assert [r['outcome'] for r in reply['results']] == ['created'] and reply['settings']['auto_on'] == [HH_OPERATOR]


def test_hh_resume_and_letter_reach_the_card(world):
    """Резюме и письмо отклика (владелец 23.11.2026: «все резюме и письмо человека который обратился отобразились сразу
    в карточке») — у карточки; отклик мимо воронки их не хранит; повторный отклик того же человека добавляет своё письмо
    к той же карточке, новые — сверху."""
    world['clock'].now = HH_NOW
    resume = {'title': 'Оператор call-центра', 'experience_total': {'years': 2, 'months': 3},
              'experience': [{'company': 'ТОО Ромашка', 'position': 'Оператор', 'start': '2021-01-01'}],
              'email': 'candidate@example.com'}
    hh_track(world, HH_OPERATOR, HH_SUPERVISOR)
    hh_push(world, [hh_item(21, '+7 701 555 02 21', resume=resume, letter='Хочу у вас работать'),
                    hh_item(22, '+7 701 555 02 22', vacancy=HH_MARKETER, resume=resume, letter='Маркетолог')])
    reply = hh_push(world, [hh_item(23, '+7 701 555 02 21', vacancy=HH_SUPERVISOR, vacancy_name='Супервайзер КЦ',
                                    at='2026-11-23T10:45:00+03:00', letter='И на супервайзера')])
    assert reply['results'][0]['outcome'] == 'repeat'
    with world['db']._get_cursor() as cur:
        card = queries.open_card_by_phone(cur, '+77015550221')
        responses = queries.hh_card_responses(cur, card['id'])
        cur.execute("SELECT topic_id, letter IS NOT NULL, resume IS NOT NULL FROM hiring_hh_topics "
                    "WHERE topic_id IN (21, 22, 23) ORDER BY topic_id")
        stored = cur.fetchall()
    assert [(r['topic_id'], r['vacancy_name'], r['letter']) for r in responses] == [
        ('23', 'Супервайзер КЦ', 'И на супервайзера'), ('21', 'Оператор call-центра', 'Хочу у вас работать')]
    assert responses[0]['resume'] is None and responses[1]['resume']['title'] == 'Оператор call-центра'
    assert responses[1]['resume']['experience'][0]['company'] == 'ТОО Ромашка'
    assert responses[1]['resume']['experience_total'] == {'years': 2, 'months': 3}
    assert 'email' not in responses[1]['resume']
    assert responses[1]['resume_url'].startswith('https://hh.kz/resume/')
    assert stored == [(21, True, True), (22, False, False), (23, True, False)]   # маркетолог выключен — ничего не хранится


def test_hh_vacancy_settings(world):
    """Руководитель ставит вакансии hh вакансию iCORE или выключает её: отклики выключенной мимо воронки, а мост
    узнаёт об этом из ответа и перестаёт её читать."""
    world['clock'].now = HH_NOW
    service = world['service']
    hh_push(world)
    service.hh_settings({HH_OPERATOR: {'on': True, 'vacancy_id': world['vacancy_id']}, HH_MARKETER: {'on': False}})
    hh_push(world, [hh_item(11, '+7 701 555 01 11', at='2026-11-23T11:05:00+03:00')])       # 13:05 — после включения в 13:00
    with world['db']._get_cursor() as cur:
        assert queries.open_card_by_phone(cur, '+77015550111')['vacancy_id'] == world['vacancy_id']
    with pytest.raises(HiringError):
        service.hh_settings({HH_OPERATOR: {'on': True, 'vacancy_id': 999999}})
    with pytest.raises(HiringError):
        service.hh_settings(['не словарь'])
    service.hh_settings({HH_OPERATOR: {'on': False}, HH_MARKETER: {'on': False}})
    reply = hh_push(world, [hh_item(12, '+7 701 555 01 12')])
    assert reply['results'][0]['outcome'] == 'vacancy_off'
    assert reply['settings']['off'] == [HH_OPERATOR, HH_MARKETER]
    assert reply['settings']['since_by_vacancy'] == {}
    with world['db']._get_cursor() as cur:
        assert queries.get_integration(cur, 'hh')['settings']['since'] == '2026-11-23T12:08:00'
    # Вакансии снова включили в 15:00 — их отклики с минуты включения: прежние в воронку не идут (владелец 23.11.2026:
    # «только новые с этой минуты», и для вакансии, которую начали отслеживать позже). Мост узнаёт её момент.
    world['clock'].now = datetime(2026, 11, 23, 15, 0)
    service.hh_settings({HH_OPERATOR: {'on': True, 'vacancy_id': world['vacancy_id']},
                         HH_MARKETER: {'on': True, 'vacancy_id': world['vacancy_id']}})
    world['clock'].now = datetime(2026, 11, 23, 16, 0)
    reply = hh_push(world, [hh_item(13, '+7 701 555 01 13', vacancy=HH_MARKETER, at='2026-11-23T11:30:00+03:00'),   # 13:30
                            hh_item(14, '+7 701 555 01 14', vacancy=HH_MARKETER, at='2026-11-23T13:30:00+03:00')])  # 15:30
    assert [r['outcome'] for r in reply['results']] == ['before_since', 'created']
    assert reply['settings']['off'] == []
    assert reply['settings']['since_by_vacancy'] == {HH_OPERATOR: '2026-11-23T15:00:00+05:00',
                                                     HH_MARKETER: '2026-11-23T15:00:00+05:00'}
    # Правка уже идущей (сменили вакансию iCORE) момент не сдвигает; «Интеграции» показывают его у вакансии.
    world['clock'].now = datetime(2026, 11, 23, 17, 0)
    with world['db']._get_cursor() as cur:
        other = queries.create_vacancy(cur, 'Менеджер', 1, False, SUPER, world['clock'].now)
    service.hh_settings({HH_OPERATOR: {'on': True, 'vacancy_id': world['vacancy_id']}, HH_MARKETER: {'on': True, 'vacancy_id': other}})
    with world['db']._get_cursor() as cur:
        row = queries.get_integration(cur, 'hh')
        assert row['settings']['vacancies'][HH_MARKETER] == {'on': True, 'vacancy_id': other, 'since': '2026-11-23T15:00:00'}
        view = hh.view(row, world['clock'].now)
    assert {v['id']: v['tracked_since'] for v in view['vacancies']} == {HH_OPERATOR: '2026-11-23T15:00',
                                                                        HH_MARKETER: '2026-11-23T15:00'}


def hh_rows(world):
    """Вакансии «Интеграций», как их видит руководитель: {номер hh: строка}."""
    with world['db']._get_cursor() as cur:
        view = hh.view(queries.get_integration(cur, 'hh'), world['clock'].now, nl_links=world['service'].nonlinear.hh_links(cur),
                       pool=queries.hh_pool_counts(cur))
    return {row['id']: row for row in view['vacancies']}


def test_hh_new_vacancy_waits_until_enabled_and_linked(world):
    """Владелец 17.12.2026: «новые вакансии не попадали в воронку автоматически а только после включения и выбора
    вакансии». Новая вакансия hh видна в «Интеграциях», а отклики её карточек не заводят; включили без вакансии iCORE —
    ждёт выбора, не идут; выбрали — идут с этой минуты и с этой вакансией."""
    world['clock'].now = HH_NOW
    service, icore = world['service'], world['vacancy_id']
    reply = hh_push(world, [hh_item(51, '+7 701 555 05 51')])
    assert [r['outcome'] for r in reply['results']] == ['vacancy_off']
    assert (reply['settings']['on'], reply['settings']['off']) == ([], sorted([HH_OPERATOR, HH_MARKETER]))
    row = hh_rows(world)[HH_OPERATOR]
    assert (row['on'], row['active'], row['configured'], row['responses']) == (False, False, False, 152)
    # Включили, вакансию не выбрали.
    service.hh_settings({HH_OPERATOR: {'on': True}, HH_MARKETER: {'on': False}})
    reply = hh_push(world, [hh_item(52, '+7 701 555 05 52')])
    assert [r['outcome'] for r in reply['results']] == ['vacancy_off'] and reply['settings']['on'] == []
    row = hh_rows(world)[HH_OPERATOR]
    assert (row['on'], row['active'], row['configured'], row['previous']) == (True, False, True, None)
    # Выбрали — с этой минуты: отклик до неё остаётся на hh, после — карточка с вакансией iCORE.
    world['clock'].now = datetime(2026, 11, 23, 15, 0)
    service.hh_settings({HH_OPERATOR: {'on': True, 'vacancy_id': icore}, HH_MARKETER: {'on': False}})
    world['clock'].now = datetime(2026, 11, 23, 16, 0)
    reply = hh_push(world, [hh_item(53, '+7 701 555 05 53', at='2026-11-23T12:30:00+03:00'),      # 14:30 — до включения
                            hh_item(54, '+7 701 555 05 54', at='2026-11-23T13:30:00+03:00')])     # 15:30
    assert [r['outcome'] for r in reply['results']] == ['before_since', 'created']
    assert (reply['settings']['on'], reply['settings']['off']) == ([HH_OPERATOR], [HH_MARKETER])
    assert reply['settings']['since_by_vacancy'] == {HH_OPERATOR: '2026-11-23T15:00:00+05:00'}
    with world['db']._get_cursor() as cur:
        assert queries.open_card_by_phone(cur, '+77015550554')['vacancy_id'] == icore
        cur.execute("SELECT COUNT(*) FROM hiring_cards")
        assert cur.fetchone()[0] == 1
    assert hh_rows(world)[HH_OPERATOR]['active'] is True


def test_hh_previous_responses_by_button(world):
    """«Перенести прежние» у включённой вакансии: портал просит мост дочитать отклики до включения (14 дней), принимает
    их карточками, а по докладу моста гасит «переносим». Просит только руководитель и один раз."""
    service, icore = world['service'], world['vacancy_id']
    lead = ctx_of(world, LEAD_GRANT)
    world['clock'].now = datetime(2026, 12, 17, 15, 0)
    hh_push(world)
    with pytest.raises(HiringError) as caught:                       # ещё выключена
        service.hh_previous(lead, HH_OPERATOR)
    assert caught.value.code == 'HIRING_HH_NO_PREVIOUS' and caught.value.status == 409
    service.hh_settings({HH_OPERATOR: {'on': True, 'vacancy_id': icore}})
    assert hh_rows(world)[HH_OPERATOR]['previous'] == 'offer'
    with pytest.raises(HiringError) as caught:
        service.hh_previous(ctx_of(world, REC1), HH_OPERATOR)
    assert caught.value.status == 403
    with pytest.raises(HiringError):
        service.hh_previous(lead, 'x')
    service.hh_previous(lead, HH_OPERATOR)
    assert hh_rows(world)[HH_OPERATOR]['previous'] == 'asked'
    with pytest.raises(HiringError):
        service.hh_previous(lead, HH_OPERATOR)
    reply = hh_push(world)
    assert reply['settings']['backfill'] == {HH_OPERATOR: '2026-12-03T15:00:00+05:00'}
    assert reply['settings']['since_by_vacancy'] == {HH_OPERATOR: '2026-12-03T15:00:00+05:00'}
    reply = hh_push(world, [hh_item(61, '+7 701 555 06 61', at='2026-12-10T10:00:00+03:00'),      # до включения — теперь карточка
                            hh_item(62, '+7 701 555 06 62', at='2026-12-03T10:00:00+03:00')],     # 03.12 12:00 — старше 14 дней
                    backfilled={HH_OPERATOR: '2026-12-03T10:00:00+00:00'})
    assert [r['outcome'] for r in reply['results']] == ['created', 'before_since']
    assert hh_rows(world)[HH_OPERATOR]['previous'] == 'done'
    with world['db']._get_cursor() as cur:
        stored = queries.get_integration(cur, 'hh')['settings']
    assert stored['vacancies'][HH_OPERATOR] == {'on': True, 'vacancy_id': icore, 'since': '2026-12-03T15:00:00',
                                                'previous_from': '2026-12-03T15:00:00', 'previous_done': True}
    assert stored['since'] == '2026-11-23T12:08:00'


def test_hh_clear_pool_removes_untouched_cards_of_a_switched_off_vacancy(world):
    """Владелец 17.12.2026: «то что по водителю и маркетинг менеджеру упало в воронку надо убрать». «Убрать» у
    выключенной вакансии hh: её нетронутые карточки уходят из «Откликов» вместе с уведомлениями, копия — в резерве, тот
    же отклик второй раз карточку не заведёт. Остаются: взятая в работу, побывавшая у рекрутера, с откликом на другую
    вакансию и чужие. Вакансия ещё идёт — отказ; убирает только руководитель."""
    world['clock'].now = HH_NOW
    service, icore = world['service'], world['vacancy_id']
    lead = ctx_of(world, LEAD_GRANT)
    hh_track(world, HH_OPERATOR, HH_SUPERVISOR)
    hh_push(world, vacancies=[{'id': HH_OPERATOR, 'name': 'Водитель в семью'}, {'id': HH_SUPERVISOR, 'name': 'Супервайзер КЦ'}], items=[
        hh_item(71, '+7 701 555 07 71', letter='Хочу', resume={'title': 'Водитель'}), hh_item(72, '+7 701 555 07 72'),
        hh_item(73, '+7 701 555 07 73'),                                                     # возьмут в работу
        hh_item(74, '+7 701 555 07 74'),                                                     # взяли и вернули в пул
        hh_item(75, '+7 701 555 07 75'), hh_item(76, '+7 701 555 07 75', vacancy=HH_SUPERVISOR),    # откликался и на супервайзера
        hh_item(77, '+7 701 555 07 77', vacancy=HH_SUPERVISOR),                                # карточка другой вакансии
        hh_item(78, '+7 701 555 07 78'), hh_item(79, '+7 701 555 07 78')])                      # откликнулся дважды на эту же
    with world['db']._get_cursor() as cur:
        cards = {phone: queries.open_card_by_phone(cur, '+770155507' + phone)['id'] for phone in ('71', '72', '73', '74', '75', '77', '78')}
    service.take(ctx_of(world, REC1), cards['73'])
    service.take(ctx_of(world, REC1), cards['74'])
    service.reassign(lead, cards['74'], None, 'вернули')
    _outcome, by_hand = add_response(world, REC1, '+7 701 555 07 80')
    with pytest.raises(HiringError) as caught:                                              # ещё идёт
        service.hh_clear_pool(lead, HH_OPERATOR)
    assert caught.value.code == 'HIRING_HH_STILL_ON' and caught.value.status == 409
    service.hh_settings({HH_OPERATOR: {'on': False, 'vacancy_id': icore}, HH_SUPERVISOR: {'on': True, 'vacancy_id': icore}})
    with pytest.raises(HiringError) as caught:
        service.hh_clear_pool(ctx_of(world, REC1), HH_OPERATOR)
    assert caught.value.status == 403
    # На кнопке — ровно столько, сколько она уберёт.
    assert {key: row['pool'] for key, row in hh_rows(world).items()} == {HH_OPERATOR: 3, HH_SUPERVISOR: 1}
    gone = [cards['71'], cards['72'], cards['78']]
    with world['db']._get_cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM hiring_notifications WHERE card_id = ANY(%s)", (gone,))
        assert cur.fetchone()[0] > 0
    assert service.hh_clear_pool(lead, HH_OPERATOR) == {'removed': 3, 'kept': 2}
    with world['db']._get_cursor() as cur:
        cur.execute("SELECT id FROM hiring_cards ORDER BY id")
        assert [row[0] for row in cur.fetchall()] == sorted([cards['73'], cards['74'], cards['75'], cards['77'], by_hand['id']])
        for table in ('hiring_card_stages', 'hiring_touches', 'hiring_notifications', 'hiring_hh_topics'):
            cur.execute('SELECT COUNT(*) FROM %s WHERE card_id = ANY(%%s)' % table, (gone,))
            assert cur.fetchone()[0] == 0, table
        cur.execute("SELECT topic_id, outcome, letter, resume, resume_hash, vacancy_name FROM hiring_hh_topics "
                    "WHERE topic_id IN (71, 72, 78, 79) ORDER BY 1")
        assert cur.fetchall() == [(topic, 'deleted', None, None, None, None) for topic in (71, 72, 78, 79)]
        # Резерв: карточка целиком, её вход в «Отклики», уведомления и тема с письмом — вернуть можно всё.
        cur.execute("SELECT table_name, COUNT(*) FROM hiring_purge_backup WHERE card_id = %s GROUP BY 1", (cards['71'],))
        saved = dict(cur.fetchall())
        assert saved.pop('hiring_notifications') == 3 and saved == {'hiring_cards': 1, 'hiring_card_stages': 1, 'hiring_hh_topics': 1}
        cur.execute("SELECT row_data->>'phone', reason FROM hiring_purge_backup WHERE table_name = 'hiring_cards' AND card_id = %s",
                    (cards['71'],))
        assert cur.fetchone() == ('+77015550771', 'hh %s: убрано из «Откликов» — Выданный Руководитель (id 3)' % HH_OPERATOR)
        cur.execute("SELECT row_data->>'letter' FROM hiring_purge_backup WHERE table_name = 'hiring_hh_topics' AND card_id = %s",
                    (cards['71'],))
        assert cur.fetchone() == ('Хочу',)
    assert {key: row['pool'] for key, row in hh_rows(world).items()} == {HH_OPERATOR: 0, HH_SUPERVISOR: 1}
    assert service.hh_clear_pool(lead, HH_OPERATOR) == {'removed': 0, 'kept': 2}          # второй раз — нечего
    # Мост принёс ту же тему снова (сбросил память) — карточки нет; человек откликнулся на идущую вакансию — есть.
    reply = hh_push(world, [hh_item(71, '+7 701 555 07 71'), hh_item(81, '+7 701 555 07 71', vacancy=HH_SUPERVISOR)], vacancies=None)
    assert [r['outcome'] for r in reply['results']] == ['known', 'created']


def test_hh_bridge_alerts(world):
    """Беда моста — одна тревога руководителям рекрутинга на случай; короткий сбой — тишина; прошла — гаснет."""
    world['clock'].now = HH_NOW
    service = world['service']
    hh_push(world)
    hh_push(world, session='login_required', detail='редирект на вход', vacancies=None)
    with world['db']._get_cursor() as cur:
        row = queries.get_integration(cur, 'hh')
        assert row['state'] == 'error' and 'потерял вход' in row['last_error'] and 'редирект на вход' in row['last_error']
        assert row['last_ok_at'] == HH_NOW
    assert hh_alerts(world) == []                               # десяти минут ещё нет
    world['clock'].now = HH_NOW + timedelta(minutes=11)
    hh_push(world, session='login_required', vacancies=None)
    hh_push(world, session='login_required', vacancies=None)
    alerts = hh_alerts(world)
    assert [user for user, _title, _body in alerts] == [HR_HEAD, LEAD_GRANT]   # одна на человека, не на каждый доклад
    assert alerts[0][1] == 'HeadHunter: новые отклики не приходят'
    # Без входа мост отступает на полчаса и говорит об этом: сторож не добавляет к тревоге «не на связи».
    hh_push(world, session='login_required', vacancies=None, pause_sec=1800)
    world['clock'].now += timedelta(minutes=40)
    assert service.hh_watchdog() is None and len(hh_alerts(world)) == 2
    hh_push(world)                                              # вход вернулся
    assert hh_alerts(world) == []
    # Мост hh/1.8.0: вход жив, а учётке не видно ни одной из открытых вакансий компании (так было 02–04.12.2026) — своя
    # причина в «Интеграциях» с пояснением моста и та же одна тревога через 10 минут; число открытых — во «входе».
    hh_push(world, account={'manager': 'Руслан Тестов', 'employer': 'Ресурс Плюс KZ', 'employer_id': '10106941',
                            'open_vacancies': 8})
    with world['db']._get_cursor() as cur:
        assert queries.get_integration(cur, 'hh')['cursor']['account']['open_vacancies'] == 8
    detail = 'учётке «Руслан Тестов» на hh не видно ни одной из 8 открытых вакансий компании'
    hh_push(world, session='no_access', detail=detail, vacancies=None, account=None, pause_sec=900)
    with world['db']._get_cursor() as cur:
        row = queries.get_integration(cur, 'hh')
        assert row['state'] == 'error'
        assert row['last_error'] == 'Мосту не видно вакансий компании на hh.kz — новые отклики не приходят (%s)' % detail
        assert row['cursor']['account']['open_vacancies'] == 8          # доклад без входа — прежний вход
    assert hh_alerts(world) == []
    world['clock'].now += timedelta(minutes=11)
    hh_push(world, session='no_access', detail=detail, vacancies=None, account=None, pause_sec=1800)
    alerts = hh_alerts(world)
    assert [user for user, _title, _body in alerts] == [HR_HEAD, LEAD_GRANT]
    assert 'не видно вакансий компании' in alerts[0][2]
    hh_push(world)                                              # доступ дали
    assert hh_alerts(world) == []
    # Мост замолчал: сторож через 20 минут — «не на связи» и тревога; повтор сторожа — та же тревога.
    world['clock'].now += timedelta(minutes=15)
    assert service.hh_watchdog() is None
    world['clock'].now += timedelta(minutes=10)
    key = service.hh_watchdog()
    assert key.startswith('hh:silent:') and service.hh_watchdog() == key
    assert len(hh_alerts(world)) == 2
    with world['db']._get_cursor() as cur:
        row = queries.get_integration(cur, 'hh')
        assert row['state'] == 'error' and 'не выходит на связь' in row['last_error']
    hh_push(world)
    assert hh_alerts(world) == []
    with world['db']._get_cursor() as cur:
        assert queries.get_integration(cur, 'hh')['state'] == 'ok'
    # Ночью пауза — от 45 минут до 2 часов (владелец 23.11.2026): «не на связи» — только после полутора пауз и пяти минут.
    night = datetime(2026, 11, 24, 2, 0)
    world['clock'].now = night
    wait = hh_push(world)['next_poll_sec']
    assert 2700 <= wait <= 7200
    world['clock'].now = night + timedelta(seconds=wait * 3 // 2 + 299)
    assert service.hh_watchdog() is None and hh_alerts(world) == []
    world['clock'].now += timedelta(seconds=2)
    assert service.hh_watchdog().startswith('hh:silent:')


# ─── Дашборд (ТЗ 8.1) и рабочий стол (ТЗ 3) ───────────────────────────────────

def test_dashboard_cohort_and_click_through(world):
    service = world['service']
    me, trainer, head = ctx_of(world, REC1), ctx_of(world, TRAINER), ctx_of(world, OP_HEAD)
    hired = take_and_touch(world, REC1, '8 705 100 00 01', source_id=world['sources']['hh']['id'])
    to_training(world, REC1, hired['id'])            # собеседование онлайн с итогом и приглашение в группу
    service.move(trainer, hired['id'], 'on_training', {})
    service.move(me, hired['id'], 'on_line', {'line_started_at': '2026-10-20'})
    world['clock'].now = datetime(2026, 11, 2, 12, 0)
    with world['db']._get_cursor() as cur:
        cur.execute("INSERT INTO users (id, name, role, status, department_id, phone) VALUES (78, 'Нанятый Оператор', 'operator', 'working', 367, %s)",
                    (hired['phone'],))
        for day in range(20, 27):
            cur.execute("INSERT INTO daily_hours (operator_id, day, work_time) VALUES (78, %s, 8)", (datetime(2026, 10, day).date(),))
    # Седьмая смена — «Отработал 7 дней» сам, без подтверждения (SZOV-10).
    assert service.sync_shifts() == {'cards': 1, 'matched': 1, 'shifts': 7, 'hired': 1, 'hired_10': 0}
    world['clock'].now = NOW
    refused = take_and_touch(world, REC2, '8 705 100 00 02')
    with world['db']._get_cursor() as cur:
        reason = queries.reason_by_name(cur, 'refusal_ours', 'Языковой барьер')
    service.move(ctx_of(world, REC2), refused['id'], 'refused', {'initiator': 'ours', 'reason_id': reason['id']})
    _outcome, pool = add_response(world, REC1, '8 705 100 00 03')      # в пуле: поступил, но не взят
    world['clock'].now = datetime(2026, 9, 10, 12, 0)
    take_and_touch(world, REC1, '8 705 100 00 04')                       # сентябрьская когорта
    world['clock'].now = NOW
    with world['db']._get_cursor() as cur:
        queries.create_plan(cur, datetime(2026, 10, 1).date(), world['vacancy_id'], 367, None, 3, None, None, SUPER, NOW)
        filters = reports.parse_filters({'month': '2026-10'})
        data = reports.dashboard(cur, filters, with_ids=True)
        assert data['cohort_size'] == 2
        counts = {row['stage']: row['count'] for row in data['funnel']}
        assert counts == {'in_work': 2, 'dialed': 2, 'invited_office': 0, 'online_interview': 1, 'invited_training': 1,
                          'on_training': 1, 'on_line': 1, 'hired': 1, 'hired_10': 0}
        # Два пути после дозвона (схема 04.12.2026): офис и онлайн считаются от дозвона, обучение — от прошедших любой.
        rates = {row['stage']: row['from_previous'] for row in data['funnel']}
        assert (rates['invited_office'], rates['online_interview'], rates['invited_training']) == (0.0, 50.0, 100.0)
        # «Провели собеседований» у рекрутера — карточки его когорты с состоявшимся собеседованием (офис или онлайн).
        by_rec = {row['id']: row for row in data['by_recruiter']}
        assert by_rec[REC1]['interviews']['count'] == 1 and by_rec[REC2]['interviews']['count'] == 0
        assert data['ids'][by_rec[REC1]['interviews']['key']] == [hired['id']]
        assert [row['through'] for row in data['funnel']][:2] == [100.0, 100.0]
        assert [row['through'] for row in data['funnel']][-2:] == [50.0, 0.0]
        assert [row['label'] for row in data['funnel']][-2:] == ['Отработал 7 дней', 'Отработал 10 дней']
        totals = {tile['label']: tile for tile in data['totals']}
        assert totals['Поступило']['value'] == 3
        # План месяца закрывают наймы, подтверждённые в этом месяце (plan_facts): седьмая смена
        # подтверждена 2 ноября — в октябре закрыто 0 FTE, в ноябре 1.
        assert totals['Закрыто FTE плана']['value'] == 0 and totals['Закрыто FTE плана']['plan'] == 3.0
        november = reports.dashboard(cur, reports.parse_filters({'month': '2026-11'}))
        assert {tile['label']: tile['value'] for tile in november['totals']}['Закрыто FTE плана'] == 1
        assert totals['Засчитано мотивации']['value'] == 1
        assert totals['Отработали 10 дней']['value'] == 0 and totals['Отработали 7 дней']['value'] == 1
        assert data['losses']['refused']['count'] == 1 and data['losses']['refused']['by_initiator']['ours']['count'] == 1
        assert data['losses']['refused']['reasons'][0]['reason'] == 'Языковой барьер'
        recruiters = {row['label']: row for row in data['by_recruiter']}
        assert recruiters['Первый Рекрутер']['stages']['hired']['count'] == 1
        assert recruiters['Второй Рекрутер']['refused']['count'] == 1
        assert recruiters['Первый Рекрутер']['motivation']['count'] == 1
        sources = {row['label']: row for row in data['by_source']}
        assert sources['HeadHunter']['taken'] == 1 and sources['Вручную']['taken'] == 1
        assert reports.card_ids_for(cur, filters, 'total:hired') == [hired['id']]
        assert set(reports.card_ids_for(cur, filters, 'received')) == {hired['id'], refused['id'], pool['id']}
        assert reports.card_ids_for(cur, filters, 'rec:%s:refused' % REC2) == [refused['id']]
        spans = {row['label']: row for row in data['time_on_stages']}
        assert spans['От выхода на линию до 7 смен']['count'] == 1
        # Фильтр «дата этапа»: выход на линию в октябре — только нанятый.
        narrowed = reports.parse_filters({'month': '2026-10', 'stage': 'on_line', 'stage_from': '2026-10-01', 'stage_to': '2026-10-31'})
        assert reports.dashboard(cur, narrowed)['cohort_size'] == 1
        # Рекрутеру — только по себе.
        own = reports.parse_filters({'month': '2026-10'}, forced_recruiter_id=REC2)
        assert reports.dashboard(cur, own)['cohort_size'] == 1
        # Выгрузка — настоящий xlsx.
        content = reports.export_dashboard(data, 'Воронка найма')
        assert content[:2] == b'PK'
        motivation = reports.motivation_report(cur, reports.parse_filters({'month': '2026-11'}))
        assert motivation[0]['recruiter_name'] == 'Первый Рекрутер' and motivation[0]['counted'] == 1
        assert reports.export_motivation(motivation, '2026-11')[:2] == b'PK'
        # Рабочий стол: воронка рекрутера за месяц и задачи на сегодня.
        funnel = queries.stage_counts_for_recruiter(cur, REC1, datetime(2026, 10, 1), datetime(2026, 11, 1))
        assert funnel['in_work'] == 1 and funnel['hired'] == 1 and funnel['dialed'] == 1
        everyone = queries.stage_counts_for_recruiter(cur, None, datetime(2026, 10, 1), datetime(2026, 11, 1))
        assert everyone['in_work'] == 2
    today_card = take_and_touch(world, REC1, '8 705 100 00 05')
    service.touch(me, today_card['id'], {'kind': 'comment', 'body': 'x', 'next_contact_at': NOW.isoformat()})
    with world['db']._get_cursor() as cur:
        tasks = queries.desk_tasks(cur, REC1, datetime(2026, 10, 15), datetime(2026, 10, 16))
        assert [card['id'] for card in tasks] == [today_card['id']]


def test_dashboard_counts_no_answer_status(world):
    """Владелец 09.11.2026: в «Отчётах» — число «Недозвон / не ответил» (кандидат не ответил ни на звонок, ни на
    сообщение в WhatsApp): кто из взятых в работу за период сейчас в этом статусе; клик — список карточек."""
    from io import BytesIO
    from openpyxl import load_workbook
    service = world['service']
    me, other = ctx_of(world, REC1), ctx_of(world, REC2)

    def taken(user, phone):
        _outcome, card = add_response(world, REC1, phone)
        return service.take(user, card['id'])

    by_call = taken(me, '8 705 200 00 01')                       # не взял трубку — статус ставит сам звонок
    service.touch(me, by_call['id'], {'kind': 'call', 'result': 'no_answer'})
    by_hand = taken(other, '8 705 200 00 02')                    # не ответил в WhatsApp — рекрутер ставит руками
    service.touch(other, by_hand['id'], {'kind': 'whatsapp'})
    service.set_substage(other, by_hand['id'], 'no_answer')
    reached = taken(me, '8 705 200 00 03')                       # потом дозвонились — уже не «не ответил»
    service.touch(me, reached['id'], {'kind': 'call', 'result': 'no_answer'})
    service.touch(me, reached['id'], {'kind': 'call', 'result': 'dial'})
    closed = taken(me, '8 705 200 00 04')                        # закрыт отказом — он в «Потерях»
    service.touch(me, closed['id'], {'kind': 'call', 'result': 'no_answer'})
    with world['db']._get_cursor() as cur:
        no_contact = queries.reason_by_name(cur, 'refusal_candidate', rules.REASON_NO_CONTACT)
    service.move(me, closed['id'], 'refused', {'initiator': 'candidate', 'reason_id': no_contact['id']})
    add_response(world, REC1, '8 705 200 00 05')                 # в пуле — не взят в работу
    world['clock'].now = datetime(2026, 9, 10, 12, 0)            # сентябрьская когорта
    september = taken(me, '8 705 200 00 06')
    service.touch(me, september['id'], {'kind': 'call', 'result': 'no_answer'})
    world['clock'].now = NOW

    with world['db']._get_cursor() as cur:
        filters = reports.parse_filters({'month': '2026-10'})
        data = reports.dashboard(cur, filters)
        labels = [tile['label'] for tile in data['totals']]
        assert labels[labels.index('Взято в работу') + 1] == 'Недозвон / не ответил'
        tile = data['totals'][labels.index('Недозвон / не ответил')]
        assert tile['value'] == 2 and tile['key'] == 'total:no_answer' and 'WhatsApp' in tile['hint']
        assert reports.card_ids_for(cur, filters, 'total:no_answer') == sorted([by_call['id'], by_hand['id']])
        own = reports.dashboard(cur, reports.parse_filters({'month': '2026-10'}, forced_recruiter_id=REC2))
        assert {t['label']: t['value'] for t in own['totals']}['Недозвон / не ответил'] == 1
        assert {t['label']: t['value'] for t in reports.dashboard(cur, reports.parse_filters({'month': '2026-09'}))['totals']}[
            'Недозвон / не ответил'] == 1
        sheet = load_workbook(BytesIO(reports.export_dashboard(data, 'Воронка найма')))['Итоги']
        assert ['Недозвон / не ответил', 2] in [[row[0], row[1]] for row in sheet.iter_rows(values_only=True)]
    # Подпись статуса в карточке — та же; исход самого звонка остаётся «Недозвон».
    assert rules.SUBSTAGE_LABELS['in_work']['no_answer'] == 'Недозвон / не ответил'
    assert dict(rules.CALL_RESULTS)['no_answer'] == 'Недозвон'


def test_dashboard_dial_counts_the_dial_mark(world):
    """Жалоба рекрутера 11.12.2026: вчера не дозвонилась, сегодня дозвонилась и отметила в карточке «Дозвон» — «в отчёте
    кол-во не меняется». «Дозвон» дашборда и «Моей воронки» — звонок с разговором или отметка «Дозвон» (кнопка статуса
    связи, схема 04.12.2026: дозвонились мимо линии); «Переписка в WhatsApp» и «Недозвон / не ответил» — не дозвон."""
    service = world['service']
    me = ctx_of(world, REC1)

    def taken(phone):
        _outcome, card = add_response(world, REC1, phone)
        return service.take(me, card['id'])

    by_line = taken('8 705 555 31 01')                            # дозвон с линии — как раньше
    service.touch(me, by_line['id'], {'kind': 'call', 'result': 'dial'})
    by_mark = taken('8 705 555 31 02')                            # с линии не взял — дозвонились с другого телефона
    service.touch(me, by_mark['id'], {'kind': 'call', 'result': 'no_answer'})
    assert service.set_substage(me, by_mark['id'], 'dial')['substage'] == 'dial'
    chat = taken('8 705 555 31 03')                               # только переписка — не дозвон
    service.set_substage(me, chat['id'], 'whatsapp')
    silent = taken('8 705 555 31 04')                             # «Недозвон» руками — не дозвон
    service.set_substage(me, silent['id'], 'no_answer')
    with world['db']._get_cursor() as cur:
        filters = reports.parse_filters({'month': '2026-10'})
        data = reports.dashboard(cur, filters, with_ids=True)
        counts = {row['stage']: row['count'] for row in data['funnel']}
        assert (counts['in_work'], counts['dialed']) == (4, 2)
        assert reports.card_ids_for(cur, filters, 'total:dialed') == sorted([by_line['id'], by_mark['id']])
        assert {row['id']: row for row in data['by_recruiter']}[REC1]['stages']['dialed']['count'] == 2
        # «Моя воронка» на рабочем столе — та же цифра.
        funnel = queries.stage_counts_for_recruiter(cur, REC1, datetime(2026, 10, 1), datetime(2026, 11, 1))
        assert (funnel['in_work'], funnel['dialed']) == (4, 2)
    # Дозвон и звонком, и отметкой — одна карточка, а не две.
    service.touch(me, by_mark['id'], {'kind': 'call', 'result': 'dial'})
    with world['db']._get_cursor() as cur:
        data = reports.dashboard(cur, reports.parse_filters({'month': '2026-10'}))
        assert {row['stage']: row['count'] for row in data['funnel']}['dialed'] == 2
        assert queries.stage_counts_for_recruiter(cur, REC1, datetime(2026, 10, 1), datetime(2026, 11, 1))['dialed'] == 2


# ─── Источники с цветом — каналы слиты с ними (владелец 20.11.2026) ────────────

def test_source_colors_and_card_source(world):
    """Владелец 20.11.2026: «понятие Канал надо убрать и всё запихать в источник… добавить возможность выбрать цвет
    прямо в источниках». Цвет — у источника (стартовые — его слова о каналах 09.11.2026: Таргет синий, hh красный,
    Каспи розовый), справочник ведёт руководитель; источник карточки меняет закреплённый рекрутер или руководитель —
    только на включённый источник того же вида."""
    service = world['service']
    lead, me, other = ctx_of(world, LEAD_GRANT), ctx_of(world, REC1), ctx_of(world, REC2)
    sources = world['sources']
    assert {code: sources[code]['color'] for code in ('target', 'hh', 'kaspi', 'whatsapp', 'manual')} == {
        'target': 'blue', 'hh': 'red', 'kaspi': 'pink', 'whatsapp': None, 'manual': None}

    # Справочник ведёт руководитель: имя без лишних пробелов, вид, цвет из палитры, без дублей по регистру в своём виде.
    with pytest.raises(HiringError) as caught:
        service.add_source(me, {'name': 'Instagram', 'kind': 'responses', 'color': 'violet'})
    assert caught.value.status == 403
    for bad in ({'name': '  ', 'kind': 'responses'}, {'name': 'X', 'kind': 'nope'},
                {'name': 'X', 'kind': 'responses', 'color': '#00ff00'}, {'name': 'x' * 121, 'kind': 'responses'}):
        with pytest.raises(HiringError) as caught:
            service.add_source(lead, bad)
        assert caught.value.code == 'HIRING_BAD_SOURCE'
    with pytest.raises(HiringError) as caught:
        service.add_source(lead, {'name': 'таргет', 'kind': 'responses', 'color': 'green'})
    assert caught.value.code == 'HIRING_DUPLICATE' and caught.value.status == 409
    items = service.add_source(lead, {'name': '  Instagram   реклама ', 'kind': 'responses', 'color': 'violet'})
    insta = next(s for s in items if s['name'] == 'Instagram реклама')
    assert (insta['kind'], insta['color'], insta['is_active']) == ('responses', 'violet', True)
    assert insta['code'].startswith('custom_') and insta['platform'] is None
    # Без цвета — серый (NULL); то же имя в базах контактов — другой вид, не дубль.
    items = service.add_source(lead, {'name': 'Instagram реклама', 'kind': 'contacts'})
    assert [s['color'] for s in items if s['name'] == 'Instagram реклама' and s['kind'] == 'contacts'] == [None]
    items = service.edit_source(lead, insta['id'], {'name': 'Instagram', 'color': 'orange'})
    assert [(s['name'], s['color']) for s in items if s['id'] == insta['id']] == [('Instagram', 'orange')]
    with pytest.raises(HiringError) as caught:
        service.edit_source(lead, insta['id'], {'name': 'headhunter'})
    assert caught.value.code == 'HIRING_DUPLICATE'
    with pytest.raises(HiringError) as caught:
        service.edit_source(lead, insta['id'], {'color': 'black'})
    assert caught.value.code == 'HIRING_BAD_SOURCE'
    assert [s['color'] for s in service.edit_source(lead, insta['id'], {'color': ''}) if s['id'] == insta['id']] == [None]
    service.edit_source(lead, insta['id'], {'color': 'orange'})
    with pytest.raises(HiringError) as caught:
        service.edit_source(lead, 999999, {'color': 'red'})
    assert caught.value.status == 404
    with pytest.raises(HiringError) as caught:
        service.edit_source(me, insta['id'], {'is_active': False})
    assert caught.value.status == 403
    # Только цвет: окно источника шлёт имя вместе с цветом — своё же имя дублем не считается.
    items = service.edit_source(lead, sources['target']['id'], {'name': 'Таргет', 'color': 'green'})
    assert [s['color'] for s in items if s['id'] == sources['target']['id']] == ['green']
    service.edit_source(lead, sources['target']['id'], {'color': 'blue'})
    # Код источника (для вебхука площадок) — один на справочник: занятый — 409, а не падение.
    with pytest.raises(HiringError) as caught:
        service.add_source(lead, {'name': 'Партнёрский вебхук', 'kind': 'responses', 'code': 'kaspi'})
    assert caught.value.code == 'HIRING_DUPLICATE' and caught.value.status == 409

    # Источник карточки меняет закреплённый рекрутер или руководитель; карточка отдаёт имя и цвет источника.
    _outcome, card = add_response(world, REC1, '8 705 300 00 01')
    assert (card['source_name'], card['source_color']) == ('Вручную', None)
    with pytest.raises(HiringError) as caught:            # в пуле карточку правит только руководитель
        service.edit_card(me, card['id'], {'source_id': sources['target']['id']})
    assert caught.value.status == 403
    assert service.edit_card(lead, card['id'], {'source_id': sources['target']['id']})['source_name'] == 'Таргет'
    card = service.take(me, card['id'])
    assert (card['source_id'], card['source_name'], card['source_color']) == (sources['target']['id'], 'Таргет', 'blue')
    card = service.edit_card(me, card['id'], {'source_id': str(sources['hh']['id'])})
    assert (card['source_name'], card['source_color']) == ('HeadHunter', 'red')
    with pytest.raises(HiringError) as caught:
        service.edit_card(other, card['id'], {'source_id': sources['target']['id']})
    assert caught.value.code == 'HIRING_NOT_FOUND'
    # Источник обязателен и того же вида: снять нельзя, отклику базу контактов — нельзя.
    for bad in ('abc', 999999, True, None, '', sources['base_bought']['id']):
        with pytest.raises(HiringError) as caught:
            service.edit_card(me, card['id'], {'source_id': bad})
        assert caught.value.code == 'HIRING_BAD_SOURCE'
    assert service.edit_card(me, card['id'], {'city': 'Алматы'})['source_name'] == 'HeadHunter'   # без source_id не трогается
    # Источник — разрез отчёта: смена видна в ленте карточки — кто и с какого на какой (разбор 20.11.2026).
    with world['db']._get_cursor() as cur:
        changes = [t for t in queries.card_touches(cur, card['id']) if t['result'] == 'source_changed']
    assert [(t['kind'], t['body'], t['author_id']) for t in changes] == [
        ('system', 'Источник: Вручную → Таргет', LEAD_GRANT), ('system', 'Источник: Таргет → HeadHunter', REC1)]
    # У завершённой карточки источник правит только руководитель.
    closed = take_and_touch(world, REC1, '8 705 300 00 03')
    with world['db']._get_cursor() as cur:
        reason = queries.reason_by_name(cur, rules.REASON_REFUSAL_OURS, 'Языковой барьер')
    service.move(me, closed['id'], 'refused', {'initiator': 'ours', 'reason_id': reason['id']})
    with pytest.raises(HiringError) as caught:
        service.edit_card(me, closed['id'], {'source_id': sources['target']['id']})
    assert caught.value.status == 403
    assert service.edit_card(lead, closed['id'], {'source_id': sources['target']['id']})['source_name'] == 'Таргет'
    # Контакту из базы — только база: другую базу можно, «Таргет» — нет.
    _outcome, contact = add_response(world, REC1, '8 705 300 00 04')
    with world['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_cards SET kind = 'contact', stage = 'contacts', source_id = %s WHERE id = %s",
                    (sources['base_bought']['id'], contact['id']))
    assert service.edit_card(lead, contact['id'], {'source_id': sources['base_partners']['id']})['source_name'] == 'База партнеров'
    with pytest.raises(HiringError) as caught:
        service.edit_card(lead, contact['id'], {'source_id': sources['target']['id']})
    assert caught.value.code == 'HIRING_BAD_SOURCE'

    # Выключенный источник новым не ставится, а у карточки, где стоит, остаётся — и с новым цветом.
    card = service.edit_card(me, card['id'], {'source_id': insta['id']})
    service.edit_source(lead, insta['id'], {'is_active': False, 'color': 'teal'})
    with world['db']._get_cursor() as cur:
        kept = queries.get_card(cur, card['id'])
        assert (kept['source_name'], kept['source_color']) == ('Instagram', 'teal')
        assert 'Instagram' not in [s['name'] for s in queries.list_sources(cur, active_only=True)]
    assert service.edit_card(me, card['id'], {'source_id': insta['id'], 'city': 'Астана'})['source_id'] == insta['id']
    _outcome, fresh = add_response(world, REC1, '8 705 300 00 02')
    fresh = service.take(me, fresh['id'])
    with pytest.raises(HiringError) as caught:
        service.edit_card(me, fresh['id'], {'source_id': insta['id']})
    assert caught.value.code == 'HIRING_BAD_SOURCE'
    # Имя выключенного источника включает его заново, а не заводит второй.
    items = service.add_source(lead, {'name': 'INSTAGRAM', 'kind': 'responses', 'color': 'pink'})
    assert [(s['name'], s['color'], s['is_active']) for s in items if s['id'] == insta['id']] == [('INSTAGRAM', 'pink', True)]
    assert sum(1 for s in items if s['name'].lower() == 'instagram' and s['kind'] == 'responses') == 1
    # Включение заново без цвета цвет не стирает.
    service.edit_source(lead, insta['id'], {'is_active': False})
    items = service.add_source(lead, {'name': 'instagram', 'kind': 'responses'})
    assert [(s['name'], s['color'], s['is_active']) for s in items if s['id'] == insta['id']] == [('instagram', 'pink', True)]

    # Доска и рабочий стол отдают источник с цветом вместе с карточкой.
    service.edit_card(me, fresh['id'], {'source_id': sources['target']['id'], 'next_contact_at': NOW.isoformat()})
    with world['db']._get_cursor() as cur:
        columns, counts, _by_source = queries.board(cur, {'lead': True}, LEAD_GRANT, {})
        assert counts['in_work'] == 2
        assert [(c['source_name'], c['source_color']) for c in columns['in_work'] if c['id'] == fresh['id']] == [('Таргет', 'blue')]
        tasks = queries.desk_tasks(cur, REC1, datetime(2026, 10, 15), datetime(2026, 10, 16))
        assert [(c['id'], c['source_name'], c['source_color']) for c in tasks] == [(fresh['id'], 'Таргет', 'blue')]


TARGET_AD = {'title': 'Напишите нам!', 'body': 'Требуются операторы', 'source_id': '120250535993810050',
             'source_app': 'instagram', 'conversion_source': 'FB_Ads', 'entry_point': 'ctwa_ad', 'ctwa_clid': 'x'}


def test_target_source_is_set_automatically(world):
    """Владелец 09.11.2026: «Те что пришли с таргета нужно автоматом отмечать как Таргет»; с 20.11.2026 это источник, а не
    метка: отклик WhatsApp по рекламе приходит «Таргетом», без рекламы — «WhatsApp». Повторный отклик с «Таргета» делает
    «Таргетом» карточку, пришедшую в WhatsApp без рекламы или заведённую руками («Вручную» — способ ввода, а не канал),
    а источник площадки, «Приведи друга» и выбор рекрутера не трогает. Переименованный «Таргет» ставится по-прежнему
    (по коду), выключенный — нет: отклик остаётся «WhatsApp»."""
    service = world['service']
    lead, me = ctx_of(world, LEAD_GRANT), ctx_of(world, REC1)
    sources = world['sources']

    def source_of(phone):
        with world['db']._get_cursor() as cur:
            return queries.open_card_by_phone(cur, phone)['source_name']

    # WhatsApp: по объявлению — «Таргет»; по ссылке на номер (так пишут с hh, сайта) и без рекламы — «WhatsApp».
    service.wa_events({'events': [wa_event('g1', phone='77055553001', ad=TARGET_AD),
                                  wa_event('g2', phone='77055553002', ad={'entry_point': 'phone_number_hyperlink'}),
                                  wa_event('g3', phone='77055553003')]})
    assert [source_of('+7705555300%d' % n) for n in (1, 2, 3)] == ['Таргет', 'WhatsApp', 'WhatsApp']
    # Вебхук партнёра с источником «Таргет» — «Таргет»; Kaspi — Kaspi.
    results = service.external_intake([{'phone': '8 705 555 30 04', 'name': 'Из рекламы'}], source_code='target',
                                      actor_label='Партнёр: тест')
    assert results[0]['status'] == 'created' and source_of('+77055553004') == 'Таргет'
    service.external_intake([{'phone': '8 705 555 30 05'}], source_code='kaspi', actor_label='Партнёр: тест')
    assert source_of('+77055553005') == 'Kaspi'

    # Повторный отклик с «Таргета»: «WhatsApp» и «Вручную» становятся «Таргетом»; выбор рекрутера и «Приведи друга» —
    # остаются.
    service.wa_events({'events': [wa_event('g7', phone='77055553007')]})
    _outcome, chosen = add_response(world, REC1, '8 705 555 30 08')
    service.take(me, chosen['id'])
    service.edit_card(me, chosen['id'], {'source_id': sources['hh']['id']})
    _outcome, manual = add_response(world, REC1, '8 705 555 30 11')
    _outcome, friend = add_response(world, REC1, '8 705 555 30 14', source_id=sources['referral']['id'])
    with world['db']._get_cursor() as cur:
        cur.execute("SELECT updated_at FROM hiring_cards WHERE phone = '+77055553007'")
        before = cur.fetchone()[0]
    world['clock'].now = NOW + timedelta(minutes=5)
    assert [r['status'] for r in service.external_intake([{'phone': '8 705 555 30 07'}], source_code='target',
                                                         actor_label='Партнёр: тест')] == ['repeat']
    assert service.wa_events({'events': [wa_event('g8', phone='77055553008', ad=TARGET_AD),
                                         wa_event('g11', phone='77055553011', ad=TARGET_AD),
                                         wa_event('g14', phone='77055553014', ad=TARGET_AD)]})['outcomes'] == {'repeat': 3}
    assert [source_of(phone) for phone in ('+77055553007', '+77055553008', '+77055553011', '+77055553014')] == [
        'Таргет', 'HeadHunter', 'Таргет', 'Приведи друга']
    with world['db']._get_cursor() as cur:
        cur.execute("SELECT updated_at FROM hiring_cards WHERE phone = '+77055553007'")
        assert cur.fetchone()[0] > before                           # повторный отклик поднимает карточку, как и раньше
    # Повторный отклик без рекламы источник не меняет.
    _outcome, plain = add_response(world, REC1, '8 705 555 30 12', source_id=sources['whatsapp']['id'])
    service.external_intake([{'phone': '8 705 555 30 12'}], source_code='kaspi', actor_label='Партнёр: тест')
    assert source_of('+77055553012') == 'WhatsApp'

    # Переименование «Таргета» автоисточник не ломает (по коду); выключенный «Таргет» сам не ставится.
    service.edit_source(lead, sources['target']['id'], {'name': 'Реклама'})
    service.wa_events({'events': [wa_event('g9', phone='77055553009', ad=TARGET_AD)]})
    assert source_of('+77055553009') == 'Реклама'
    service.edit_source(lead, sources['target']['id'], {'is_active': False})
    service.wa_events({'events': [wa_event('g10', phone='77055553010', ad=TARGET_AD)]})
    assert source_of('+77055553010') == 'WhatsApp'
    # Выключенный «WhatsApp» по-прежнему останавливает приём: переписка пишется, карточки нет — и по рекламе тоже.
    service.edit_source(lead, sources['target']['id'], {'is_active': True})
    service.edit_source(lead, sources['whatsapp']['id'], {'is_active': False})
    assert service.wa_events({'events': [wa_event('g13', phone='77055553013', ad=TARGET_AD)]})['outcomes'] == {'stored': 1}
    with world['db']._get_cursor() as cur:
        assert queries.open_card_by_phone(cur, '+77055553013') is None


def test_target_upgrade_survives_intake_race(world, monkeypatch):
    """Повторный отклик с «Таргета», проигравший гонку вставки (две записи одного телефона разом: первый поиск открытой
    карточки ещё пуст, вставка ловит уникальный индекс), тоже делает «WhatsApp» «Таргетом» — ветка UniqueViolation."""
    service = world['service']
    service.wa_events({'events': [wa_event('r1', phone='77055553101')]})
    real = queries.open_card_by_phone
    calls = []

    def first_lookup_misses(cur, phone, lock=False):
        calls.append(phone)
        return None if len(calls) == 1 else real(cur, phone, lock=lock)

    monkeypatch.setattr(queries, 'open_card_by_phone', first_lookup_misses)
    results = service.external_intake([{'phone': '8 705 555 31 01'}], source_code='target', actor_label='Партнёр: тест')
    monkeypatch.undo()
    assert results[0]['status'] == 'repeat' and len(calls) == 2
    with world['db']._get_cursor() as cur:
        assert queries.open_card_by_phone(cur, '+77055553101')['source_name'] == 'Таргет'


def _channel(cur, name, color, code=None, is_active=True, position=0):
    """Канал так, как он лежит на проде до слияния (выкладки 40037a92 и 0c53eaa0)."""
    cur.execute("""
        INSERT INTO hiring_channels (code, name, color, is_active, position, created_at, updated_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id
    """, (code, name, color, is_active, position, NOW, NOW))
    return cur.fetchone()[0]


def test_channels_merge_into_sources(world):
    """Владелец 20.11.2026: «каналы надо убрать/объединить с тем, что есть в источниках». Старт с этой правкой сливает
    каналы прода в источники: стартовые — по коду (target, hh, kaspi), свои — по имени, иначе новым источником; цвет
    канала — цветом источника, если своего у источника нет; карточка с меткой получает источником канал, метка
    снимается, updated_at не трогается. Повторный старт ничего не двигает, кроме меток, которые за время выкладки
    поставил старый экземпляр."""
    service = world['service']
    sources = world['sources']
    with world['db']._get_cursor() as cur:
        # До слияния у источников цвета не было (колонки не было) — как на проде; Kaspi руководитель уже покрасил сам.
        cur.execute("UPDATE hiring_sources SET color = NULL")
        cur.execute("UPDATE hiring_sources SET color = 'violet' WHERE code = 'kaspi'")
        target = _channel(cur, 'Таргет', 'blue', 'target', position=0)
        hh = _channel(cur, 'hh', 'red', 'hh', position=1)
        kaspi = _channel(cur, 'Каспи', 'pink', 'kaspi', position=2)
        olx = _channel(cur, 'olx', 'green', position=3)                       # свой канал с именем источника
        insta = _channel(cur, 'Instagram', 'orange', position=4)              # свой канал без пары
        old = _channel(cur, 'Старый', 'gray', is_active=False, position=5)    # выключенный свой

    phones = {}

    def card_with(phone, source_code, channel_id):
        _outcome, card = add_response(world, REC1, phone)
        with world['db']._get_cursor() as cur:
            cur.execute("UPDATE hiring_cards SET source_id = %s, channel_id = %s WHERE id = %s",
                        (sources[source_code]['id'], channel_id, card['id']))
        phones[phone] = card['id']
        return card['id']

    card_with('8 705 600 00 01', 'whatsapp', target)      # WhatsApp по рекламе с меткой «Таргет»
    card_with('8 705 600 00 02', 'hh', hh)                # hh с меткой hh — источник тот же
    card_with('8 705 600 00 03', 'manual', kaspi)
    card_with('8 705 600 00 04', 'whatsapp', olx)
    card_with('8 705 600 00 05', 'whatsapp', insta)
    card_with('8 705 600 00 06', 'whatsapp', old)
    card_with('8 705 600 00 07', 'whatsapp', None)        # без метки — не трогается
    service.take(ctx_of(world, REC1), phones['8 705 600 00 01'])

    def snapshot(cur):
        cur.execute("""
            SELECT c.phone, s.name, s.code, c.channel_id, c.updated_at FROM hiring_cards c
              JOIN hiring_sources s ON s.id = c.source_id WHERE c.phone LIKE '+7705600000%' ORDER BY c.phone
        """)
        return cur.fetchall()

    with world['db']._get_cursor() as cur:
        updated_before = {row[0]: row[4] for row in snapshot(cur)}
        schema.init_hiring_schema(cur)
        rows = snapshot(cur)
        assert [(phone[-1], name, channel) for phone, name, _code, channel, _at in rows] == [
            ('1', 'Таргет', None), ('2', 'HeadHunter', None), ('3', 'Kaspi', None), ('4', 'OLX', None),
            ('5', 'Instagram', None), ('6', 'Старый', None), ('7', 'WhatsApp', None)]
        assert {row[0]: row[4] for row in rows} == updated_before                  # доска не перемешивается
        colors = {row['name']: row['color'] for row in queries.list_sources(cur)}
        assert (colors['Таргет'], colors['HeadHunter'], colors['Kaspi'], colors['OLX']) == ('blue', 'red', 'violet', 'green')
        assert (colors['Instagram'], colors['Старый'], colors['WhatsApp']) == ('orange', 'gray', None)
        made = {row['name']: row for row in queries.list_sources(cur) if row['code'].startswith('channel_')}
        assert set(made) == {'Instagram', 'Старый'}
        assert (made['Instagram']['kind'], made['Instagram']['is_active'], made['Старый']['is_active']) == ('responses', True, False)
        cur.execute("SELECT id, source_id FROM hiring_channels ORDER BY id")
        assert dict(cur.fetchall()) == {target: sources['target']['id'], hh: sources['hh']['id'], kaspi: sources['kaspi']['id'],
                                        olx: sources['olx']['id'], insta: made['Instagram']['id'], old: made['Старый']['id']}
        # Повторный старт ничего не двигает и источников не плодит.
        cur.execute("SELECT COUNT(*) FROM hiring_sources")
        total = cur.fetchone()[0]
        schema.init_hiring_schema(cur)
        cur.execute("SELECT COUNT(*) FROM hiring_sources")
        assert cur.fetchone()[0] == total and snapshot(cur) == rows
        # Руководитель перекрасил «Таргет», а старый экземпляр во время выкладки успел пометить карточку каналом:
        # следующий старт доносит метку в источник и цвет руководителя не трогает.
        cur.execute("UPDATE hiring_sources SET color = 'teal' WHERE code = 'target'")
        cur.execute("UPDATE hiring_cards SET channel_id = %s WHERE phone = '+77056000007'", (target,))
        schema.init_hiring_schema(cur)
        assert [(name, channel) for phone, name, _code, channel, _at in snapshot(cur) if phone.endswith('7')] == [('Таргет', None)]
        assert queries.source_by_code(cur, 'target')['color'] == 'teal'
        # Снятый руководителем цвет следующий старт не возвращает: слитый канал больше не трогается.
        cur.execute("UPDATE hiring_sources SET color = NULL WHERE code = 'hh'")
        schema.init_hiring_schema(cur)
        assert queries.source_by_code(cur, 'hh')['color'] is None
    # Карточка с источником из канала — обычная карточка: доска отдаёт её имя и цвет, «Отклики» делятся по источникам.
    with world['db']._get_cursor() as cur:
        columns, _counts, by_source = queries.board(cur, {'lead': True}, LEAD_GRANT, {})
        assert [(c['source_name'], c['source_color']) for c in columns['in_work']] == [('Таргет', 'teal')]
        assert by_source == {sources['hh']['id']: 1, sources['kaspi']['id']: 1, sources['olx']['id']: 1,
                             made['Instagram']['id']: 1, made['Старый']['id']: 1, sources['target']['id']: 1}


def test_board_responses_by_source_and_period(world):
    """Владелец 20.11.2026: «столбец Отклики разделить на каналы с названием и кол-вом»; 24.11.2026: «сделать пикер периода
    общим на все столбцы» (до этого период был только у «Откликов»); 26.11.2026: у взятых — день взятия в работу. Доска
    считает отклики по источникам, период («по» не включительно) режет все колонки, порция — на источник, а «Показать
    ещё» (expand) отдаёт источник целиком."""
    service = world['service']
    sources = world['sources']
    me = ctx_of(world, REC1)

    def response(phone, source_code, received):
        _outcome, card = add_response(world, REC1, phone, source_id=sources[source_code]['id'])
        with world['db']._get_cursor() as cur:
            cur.execute("UPDATE hiring_cards SET received_at = %s WHERE id = %s", (received, card['id']))
        return card['id']

    t1 = response('8 705 700 00 01', 'target', datetime(2026, 10, 10, 9, 0))
    t2 = response('8 705 700 00 02', 'target', datetime(2026, 10, 12, 23, 59))
    t3 = response('8 705 700 00 03', 'target', datetime(2026, 10, 14, 8, 0))
    w1 = response('8 705 700 00 04', 'whatsapp', datetime(2026, 10, 11, 10, 0))
    h1 = response('8 705 700 00 05', 'hh', datetime(2026, 10, 1, 10, 0))
    # В работе — отклики давнего числа (разных источников), взятые 11.10 и 15.10, и контакт из базы.
    taken = response('8 705 700 00 06', 'hh', datetime(2026, 9, 1, 10, 0))
    taken2 = response('8 705 700 00 07', 'target', datetime(2026, 9, 2, 10, 0))
    world['clock'].now = datetime(2026, 10, 11, 15, 0)
    service.take(me, taken)
    world['clock'].now = NOW
    service.take(me, taken2)
    contact = response('8 705 700 00 08', 'manual', datetime(2026, 9, 3, 10, 0))
    with world['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_cards SET kind = 'contact', stage = 'contacts', source_id = %s WHERE id = %s",
                    (sources['base_bought']['id'], contact))
    lead_caps = {'lead': True}
    with world['db']._get_cursor() as cur:
        columns, counts, by_source = queries.board(cur, lead_caps, LEAD_GRANT, {})
        assert counts == {'responses': 5, 'in_work': 2, 'contacts': 1}
        assert by_source == {sources['target']['id']: 3, sources['whatsapp']['id']: 1, sources['hh']['id']: 1}
        # Карточки «Откликов» — свежие сверху, и внутри источника тоже.
        assert [c['id'] for c in columns['responses']] == [t3, t2, w1, t1, h1]

        # Период 10.10–12.10 включительно (ручка присылает «по» = 13.10 00:00) — на все колонки. «Отклики» и «Контакты» — по
        # дню поступления, взятые — по дню взятия в работу (владелец 26.11.2026: «день принятия в работу корректно
        # засчитывался»): сентябрьский отклик, взятый 11.10, в период входит, взятый 15.10 — нет, контакт (3.09) — нет.
        columns, counts, by_source = queries.board(cur, lead_caps, LEAD_GRANT,
                                                   {'from': datetime(2026, 10, 10), 'to': datetime(2026, 10, 13)})
        assert counts == {'responses': 3, 'in_work': 1}
        assert by_source == {sources['target']['id']: 2, sources['whatsapp']['id']: 1}
        assert [c['id'] for c in columns['responses']] == [t2, w1, t1] and [c['id'] for c in columns['in_work']] == [taken]
        assert columns['contacts'] == []
        # «По» в запросе — не включительно: отклик ровно на границе в период не входит (день целиком прибавляет ручка).
        _columns, counts, _by_source = queries.board(cur, lead_caps, LEAD_GRANT,
                                                     {'from': datetime(2026, 10, 10), 'to': datetime(2026, 10, 12, 23, 59)})
        assert counts == {'responses': 2, 'in_work': 1}
        # Одна граница — тоже период: с 12.10 — свежие отклики и взятый 15.10; ранняя «по» захватывает сентябрьский
        # контакт, но не октябрьские взятия.
        _columns, counts, _by_source = queries.board(cur, lead_caps, LEAD_GRANT, {'from': datetime(2026, 10, 12)})
        assert counts == {'responses': 2, 'in_work': 1}
        _columns, counts, _by_source = queries.board(cur, lead_caps, LEAD_GRANT, {'to': datetime(2026, 10, 2)})
        assert counts == {'responses': 1, 'contacts': 1}
        # Период вместе с отбором по источнику режут обе: из «Таргета» с 15.10 — только taken2, взятый в работу 15.10.
        _columns, counts, by_source = queries.board(cur, lead_caps, LEAD_GRANT,
                                                    {'source_id': sources['target']['id'], 'from': datetime(2026, 10, 15)})
        assert counts == {'in_work': 1} and by_source == {}

        # Переключатель у дат (владелец 07.12.2026): «по отклику» режет и взятые по дню поступления. 10.10–12.10 — отклики
        # те же, а сентябрьский отклик, взятый 11.10, уже не в периоде (откликнулся 1.09); до 2.10 — оба сентябрьских взятых
        # и контакт снова в нём; с 15.10 у «Таргета» — никого (taken2 откликнулся 2.09, хоть и взят 15.10).
        received = rules.PERIOD_BY_RECEIVED
        columns, counts, by_source = queries.board(cur, lead_caps, LEAD_GRANT, {
            'from': datetime(2026, 10, 10), 'to': datetime(2026, 10, 13), 'period_by': received})
        assert counts == {'responses': 3} and columns['in_work'] == []
        assert by_source == {sources['target']['id']: 2, sources['whatsapp']['id']: 1}
        assert [c['id'] for c in columns['responses']] == [t2, w1, t1]
        _columns, counts, _by_source = queries.board(cur, lead_caps, LEAD_GRANT, {'to': datetime(2026, 10, 2), 'period_by': received})
        assert counts == {'responses': 1, 'in_work': 2, 'contacts': 1}
        _columns, counts, by_source = queries.board(cur, lead_caps, LEAD_GRANT, {
            'source_id': sources['target']['id'], 'from': datetime(2026, 10, 15), 'period_by': received})
        assert counts == {} and by_source == {}
        # «По взятию» названо прямо или не названо вовсе — одно и то же; без дат основа ничего не режет.
        _columns, counts, _by_source = queries.board(cur, lead_caps, LEAD_GRANT, {
            'from': datetime(2026, 10, 10), 'to': datetime(2026, 10, 13), 'period_by': rules.PERIOD_BY_TAKEN})
        assert counts == {'responses': 3, 'in_work': 1}
        _columns, counts, _by_source = queries.board(cur, lead_caps, LEAD_GRANT, {'period_by': received})
        assert counts == {'responses': 5, 'in_work': 2, 'contacts': 1}

        # Порция — на источник: по две карточки, «Показать ещё» у «Таргета» отдаёт его целиком.
        columns, counts, by_source = queries.board(cur, lead_caps, LEAD_GRANT, {}, per_column=2)
        assert [c['id'] for c in columns['responses']] == [t3, t2, w1, h1] and counts['responses'] == 5
        columns, _counts, _by_source = queries.board(cur, lead_caps, LEAD_GRANT, {}, per_column=2,
                                                     expand_sources=[sources['target']['id']])
        assert [c['id'] for c in columns['responses']] == [t3, t2, w1, t1, h1]
        # Порция на источник и expand — только «Откликам»: «В работе» (два источника) режется порцией колонки.
        columns, _counts, _by_source = queries.board(cur, lead_caps, LEAD_GRANT, {}, per_column=1,
                                                     expand_sources=[sources['hh']['id']])
        assert [c['id'] for c in columns['responses']] == [t3, w1, h1] and len(columns['in_work']) == 1
        # Рекрутер видит пул по источникам так же (scope — пул и свои).
        _columns, counts, by_source = queries.board(cur, {'recruiter': True}, REC2, {})
        assert counts == {'responses': 5, 'contacts': 1} and sum(by_source.values()) == 5

        # Группы свёрнуты, пока их не раскрыли (решение владельца 20.11.2026): карточки — только раскрытым, числа — всем.
        columns, counts, by_source = queries.board(cur, lead_caps, LEAD_GRANT, {}, responses_open=([sources['target']['id']], False))
        assert [c['id'] for c in columns['responses']] == [t3, t2, t1] and counts['responses'] == 5
        assert by_source[sources['hh']['id']] == 1 and len(columns['in_work']) == 2 and len(columns['contacts']) == 1
        columns, counts, by_source = queries.board(cur, lead_caps, LEAD_GRANT, {}, responses_open=([], False))
        assert columns['responses'] == [] and counts['responses'] == 5 and sum(by_source.values()) == 5
        # Раскрытая группа с «Показать ещё» — целиком; свёрнутая с expand карточек всё равно не получает.
        columns, _counts, _by_source = queries.board(cur, lead_caps, LEAD_GRANT, {}, per_column=1,
                                                     expand_sources=[sources['target']['id'], sources['hh']['id']],
                                                     responses_open=([sources['target']['id']], False))
        assert [c['id'] for c in columns['responses']] == [t3, t2, t1]
        # Группа без источника раскрывается своим признаком.
        cur.execute("UPDATE hiring_cards SET source_id = NULL WHERE id = %s", (w1,))
        columns, _counts, by_source = queries.board(cur, lead_caps, LEAD_GRANT, {}, responses_open=([], True))
        assert [c['id'] for c in columns['responses']] == [w1] and by_source[None] == 1


def test_board_invited_by_day(world):
    """Владелец 24.11.2026: «в поле приглашен в офис надо добавить разбивку по датам приглашения начиная от сегодня, чтобы
    можно было, как в откликах, раскрыть и посмотреть людей, которые приглашены к этому дню», «приглашен на обучение тоже
    можно поделить по датам». День — дата визита или старт группы; числа дней — с отборами доски; карточки — только
    раскрытым дням, порция — на день, «Показать ещё» отдаёт день целиком; в офисе карточки дня — по времени визита."""
    service = world['service']
    me = ctx_of(world, REC1)

    def office(phone, visit, **extra):
        card = take_and_touch(world, REC1, phone, **extra)
        return service.move(me, card['id'], 'invited_office', {'office_visit_at': visit})['id']

    late = office('8 705 800 00 01', '2026-10-15T16:00')
    early = office('8 705 800 00 02', '2026-10-15T09:30')
    tomorrow = office('8 705 800 00 03', '2026-10-16T11:00')
    yesterday = office('8 705 800 00 04', '2026-10-14T10:00')
    astana = office('8 705 800 00 05', '2026-10-01T10:00', city='Астана')
    with world['db']._get_cursor() as cur:
        started = queries.create_group(cur, 'Группа идёт', date(2026, 10, 12), TRAINER, 367, world['vacancy_id'], SUPER, NOW)
    upcoming = _invite(world, REC1, '8 705 800 00 06', world['group_id'])['id']         # старт 20.10
    running = _invite(world, REC1, '8 705 800 00 07', started)['id']
    # «Собеседование онлайн» (схема 04.12.2026) — так же по дням своего времени; без времени — группой без даты.
    online_late = service.move(me, take_and_touch(world, REC1, '8 705 800 00 08')['id'], 'online_interview',
                               {'online_at': '2026-10-17T15:00'})['id']
    online_early = service.move(me, take_and_touch(world, REC1, '8 705 800 00 09')['id'], 'online_interview',
                                {'online_at': '2026-10-17T11:00'})['id']
    online_untimed = service.move(me, take_and_touch(world, REC1, '8 705 800 00 10')['id'], 'online_interview', {})['id']
    lead = {'lead': True}

    def day(number):
        return date(2026, 10, number)

    with world['db']._get_cursor() as cur:
        days = queries.board_days(cur, lead, LEAD_GRANT, {})
        assert days == {'invited_office': {day(15): 2, day(16): 1, day(14): 1, day(1): 1},
                        'online_interview': {day(17): 2, None: 1},
                        'invited_training': {day(20): 1, day(12): 1}}
        # Без раскрытых дней (старая страница во время выкладки) — карточки всем дням; в офисе — по времени визита.
        columns, counts, _by_source = queries.board(cur, lead, LEAD_GRANT, {})
        assert [c['id'] for c in columns['invited_office']] == [astana, yesterday, early, late, tomorrow]
        assert {c['id'] for c in columns['invited_training']} == {upcoming, running}
        assert counts['invited_office'] == 5 and counts['invited_training'] == 2 and counts['online_interview'] == 3
        # Онлайн — по времени собеседования внутри дня; без времени — в конце.
        assert [c['id'] for c in columns['online_interview']] == [online_early, online_late, online_untimed]
        assert all('board_day' not in c for c in columns['invited_office'])
        # День каждой карточки по rules.board_day — тот же, что посчитала база.
        for stage in rules.DATED_STAGES:
            assert Counter(rules.board_day(c) for c in columns[stage]) == Counter(days[stage])

        # Раскрыт один день «в офис»: только его карточки, по времени; другие дни и обучение — одни числа.
        columns, counts, _by_source = queries.board(cur, lead, LEAD_GRANT, {}, days_open={'invited_office': ([day(15)], False)})
        assert [c['id'] for c in columns['invited_office']] == [early, late] and columns['invited_training'] == []
        assert counts['invited_office'] == 5 and counts['invited_training'] == 2
        columns, _counts, _by_source = queries.board(cur, lead, LEAD_GRANT, {}, days_open={})
        assert columns['invited_office'] == [] and columns['invited_training'] == [] and columns['online_interview'] == []
        columns, _counts, _by_source = queries.board(cur, lead, LEAD_GRANT, {}, days_open={'online_interview': ([day(17)], False)})
        assert [c['id'] for c in columns['online_interview']] == [online_early, online_late] and columns['invited_office'] == []
        columns, _counts, _by_source = queries.board(cur, lead, LEAD_GRANT, {}, days_open={'online_interview': ([], True)})
        assert [c['id'] for c in columns['online_interview']] == [online_untimed]
        columns, _counts, _by_source = queries.board(cur, lead, LEAD_GRANT, {},
                                                     days_open={'invited_training': ([day(12), day(20)], False)})
        assert {c['id'] for c in columns['invited_training']} == {upcoming, running} and columns['invited_office'] == []

        # Порция — на день: по одной карточке на день, «Показать ещё» у 15.10 отдаёт его целиком.
        columns, _counts, _by_source = queries.board(cur, lead, LEAD_GRANT, {}, per_column=1)
        assert [c['id'] for c in columns['invited_office']] == [astana, yesterday, early, tomorrow]
        columns, _counts, _by_source = queries.board(cur, lead, LEAD_GRANT, {}, per_column=1,
                                                     days_open={'invited_office': ([day(15)], False)},
                                                     expand_days={'invited_office': [day(15)]})
        assert [c['id'] for c in columns['invited_office']] == [early, late]

        # Отборы доски режут и числа дней; рекрутер видит дни своих карточек, чужой рекрутер — ни одного.
        assert queries.board_days(cur, lead, LEAD_GRANT, {'city': 'Астана'}) == {'invited_office': {day(1): 1},
                                                                                'online_interview': {}, 'invited_training': {}}
        assert sum(queries.board_days(cur, {'recruiter': True}, REC1, {})['invited_office'].values()) == 5
        assert queries.board_days(cur, {'recruiter': True}, REC2, {}) == {'invited_office': {}, 'online_interview': {},
                                                                          'invited_training': {}}
        # Период по дате отклика — общий на все колонки (владелец 24.11.2026) — режет и числа дней (отклики пришли 15.10).
        assert queries.board_days(cur, lead, LEAD_GRANT, {'to': datetime(2026, 10, 15)}) == {
            'invited_office': {}, 'online_interview': {}, 'invited_training': {}}
        assert sum(queries.board_days(cur, lead, LEAD_GRANT, {'from': datetime(2026, 10, 15)})['invited_office'].values()) == 5

        # Визит без даты (старые данные) — своя группа, раскрывается своим признаком.
        cur.execute("UPDATE hiring_cards SET office_visit_at = NULL WHERE id = %s", (astana,))
        assert queries.board_days(cur, lead, LEAD_GRANT, {})['invited_office'][None] == 1
        columns, _counts, _by_source = queries.board(cur, lead, LEAD_GRANT, {}, days_open={'invited_office': ([], True)})
        assert [c['id'] for c in columns['invited_office']] == [astana]


def test_reschedule_office_visit_and_training_with_a_reason(world):
    """Владелец 24.11.2026: «в колонках Приглашен в офис и Приглашен в обучение возможность менять дату приглашения с
    указанием причины в категориях — форс-мажор, поменялись планы, учёба, другое с комментом»; HR-6: «кандидат перенёс
    обучение — просто изменить дату в карточке, без нового приглашения». Визит — новые дата и время, подстатус снова
    «Ожидается»; обучение — своя дата кандидата, группа та же, доска раскладывает по новому дню; прежняя дата и причина —
    строкой в ленте. Переносит закреплённый рекрутер или руководитель; причина обязательна, у «Другое» — и комментарий."""
    service = world['service']
    me, other, lead, trainer = ctx_of(world, REC1), ctx_of(world, REC2), ctx_of(world, LEAD_GRANT), ctx_of(world, TRAINER)
    card = take_and_touch(world, REC1, '8 705 810 00 01')
    card = service.move(me, card['id'], 'invited_office', {'office_visit_at': '2026-10-16T10:00'})
    card = service.set_substage(me, card['id'], 'no_show')
    for payload, code in (({'when': '2026-10-18T14:00'}, 'HIRING_NEED_RESCHEDULE_REASON'),
                          ({'when': '2026-10-18T14:00', 'reason': 'weather'}, 'HIRING_NEED_RESCHEDULE_REASON'),
                          ({'when': '2026-10-18T14:00', 'reason': 'other'}, 'HIRING_NEED_COMMENT'),
                          ({'when': '2026-10-18T14:00', 'reason': 'other', 'comment': '   '}, 'HIRING_NEED_COMMENT'),
                          ({'reason': 'plans'}, 'HIRING_NEED_OFFICE_DATE'),
                          ({'when': '2026-10-16T10:00', 'reason': 'plans'}, 'HIRING_SAME_DATE')):
        with pytest.raises(HiringError) as caught:
            service.reschedule(me, card['id'], payload)
        assert caught.value.code == code, payload
    with pytest.raises(HiringError) as caught:                       # чужой рекрутер карточку не видит
        service.reschedule(other, card['id'], {'when': '2026-10-18T14:00', 'reason': 'plans'})
    assert caught.value.code == 'HIRING_NOT_FOUND'
    moved = service.reschedule(me, card['id'], {'when': '2026-10-18T14:00', 'reason': 'plans', 'comment': 'Попросил перенести'})
    assert (moved['office_visit_at'], moved['substage'], moved['stage']) == (datetime(2026, 10, 18, 14, 0), 'expected', 'invited_office')
    assert moved['last_touch_at'] == card['last_touch_at']           # перенос — не касание: срок без касаний не трогает
    with world['db']._get_cursor() as cur:
        touch = queries.card_touches(cur, card['id'])[-1]
    assert (touch['kind'], touch['result'], touch['author_id']) == ('system', 'rescheduled', REC1)
    assert touch['body'] == 'Визит перенесён: 16.10 10:00 → 18.10 14:00 · Поменялись планы\nПопросил перенести'
    assert touch['meta'] == {'stage': 'invited_office', 'from': '2026-10-16T10:00:00', 'to': '2026-10-18T14:00:00',
                             'reason': 'plans', 'comment': 'Попросил перенести'}
    assert service.reschedule(lead, card['id'], {'when': '2026-10-20T09:00', 'reason': 'other', 'comment': 'Болеет'})[
        'office_visit_at'] == datetime(2026, 10, 20, 9, 0)
    # Дату визита правкой карточки больше не поменять — только переносом; та же дата в правке «Пришел» не сбрасывает.
    service.set_substage(me, card['id'], 'came')
    with pytest.raises(HiringError) as caught:
        service.edit_card(me, card['id'], {'office_visit_at': '2026-10-21T09:00'})
    assert caught.value.code == 'HIRING_USE_RESCHEDULE'
    same = service.edit_card(me, card['id'], {'office_visit_at': '2026-10-20T09:00', 'city': 'Шымкент'})
    assert (same['substage'], same['city'], same['office_visit_at']) == ('came', 'Шымкент', datetime(2026, 10, 20, 9, 0))

    # «Пришел» отмечен — собеседование состоялось: переносить визит уже нечего.
    with pytest.raises(HiringError) as caught:
        service.reschedule(me, card['id'], {'when': '2026-10-22T09:00', 'reason': 'plans'})
    assert caught.value.code == 'HIRING_ALREADY_HELD' and caught.value.status == 409
    service.interview_result(me, card['id'], {'result': 'Подходит'})

    # Обучение: своя дата кандидата, группа и место те же; доска — по новому дню; «Вышел на обучение» по умолчанию — она.
    card = service.move(me, card['id'], 'invited_training', trainee(world['group_id']))      # группа стартует 20.10
    assert card['training_date'] is None
    for payload, code in (({'when': '2026-10-20', 'reason': 'study'}, 'HIRING_SAME_DATE'),
                          ({'reason': 'study'}, 'HIRING_NEED_TRAINING_DATE')):
        with pytest.raises(HiringError) as caught:
            service.reschedule(me, card['id'], payload)
        assert caught.value.code == code, payload
    card = service.reschedule(me, card['id'], {'when': '2026-10-22', 'reason': 'study'})
    assert (card['training_date'], card['group_id'], card['stage']) == (date(2026, 10, 22), world['group_id'], 'invited_training')
    with world['db']._get_cursor() as cur:
        assert queries.card_touches(cur, card['id'])[-1]['body'] == 'Обучение перенесено: 20.10 → 22.10 · Учёба'
        assert queries.board_days(cur, {'lead': True}, LEAD_GRANT, {})['invited_training'] == {date(2026, 10, 22): 1}
        columns, _counts, _by_source = queries.board(cur, {'lead': True}, LEAD_GRANT, {},
                                                     days_open={'invited_training': ([date(2026, 10, 22)], False)})
        assert [c['id'] for c in columns['invited_training']] == [card['id']]
    card = service.reschedule(me, card['id'], {'when': '2026-10-23', 'reason': 'force_majeure'})
    with world['db']._get_cursor() as cur:
        assert queries.card_touches(cur, card['id'])[-1]['body'] == 'Обучение перенесено: 22.10 → 23.10 · Форс-мажор'
    # Вернули на старт группы — снова «как у группы» (разбор 24.11.2026): сдвинул тренер старт — кандидат едет с группой.
    card = service.reschedule(me, card['id'], {'when': '2026-10-20', 'reason': 'plans'})
    assert card['training_date'] is None
    with world['db']._get_cursor() as cur:
        assert queries.card_touches(cur, card['id'])[-1]['body'] == 'Обучение перенесено: 23.10 → 20.10 · Поменялись планы'
        queries.update_group(cur, world['group_id'], NOW, start_date=date(2026, 10, 21))
        assert queries.board_days(cur, {'lead': True}, LEAD_GRANT, {})['invited_training'] == {date(2026, 10, 21): 1}
    with pytest.raises(HiringError) as caught:                       # тренер группы дату не переносит — он отмечает выход
        service.reschedule(trainer, card['id'], {'when': '2026-10-24', 'reason': 'plans'})
    assert caught.value.code == 'HIRING_FORBIDDEN'
    card = service.reschedule(me, card['id'], {'when': '2026-10-23', 'reason': 'study'})
    assert service.move(trainer, card['id'], 'on_training', {})['training_started_at'] == date(2026, 10, 23)
    with pytest.raises(HiringError) as caught:                       # вышел на обучение — переносить нечего
        service.reschedule(me, card['id'], {'when': '2026-10-25', 'reason': 'plans'})
    assert caught.value.code == 'HIRING_NOT_RESCHEDULABLE'

    # Возврат в пул снимает и группу, и свою дату обучения: новое приглашение начнётся со старта новой группы.
    again = take_and_touch(world, REC1, '8 705 810 00 02')
    again = to_training(world, REC1, again['id'])
    assert service.reschedule(me, again['id'], {'when': '2026-10-24', 'reason': 'plans'})['training_date'] == date(2026, 10, 24)
    released = service.reassign(lead, again['id'], None, 'Кандидат передумал, вернём в пул')
    assert (released['stage'], released['group_id'], released['training_date']) == ('responses', None, None)


def test_reschedule_training_into_another_group(world):
    """Владелец 05.12.2026: «кандидат был записан на обучение в ОАК на 11:00, но не смог подойти… попросил перенести
    обучение на 7-е число к 15:00. При переносе кандидата хотелось бы иметь возможность открыть доступные группы и
    самостоятельно выбрать нужную дату, время и направление». Перенос в другую группу — и в тот же день: карточка переходит
    в неё со старта группы (или со своей даты), если там есть место; закрытую или полную группу не выбрать; строка ленты
    называет обе группы. Отметки журнала едут вместе со стажёром в новую группу (владелец 07.12.2026: «перевести его со
    всеми отметками»), а перевезённый «Не был» кандидата на рабочем столе рекрутера больше не держит."""
    service, clock = world['service'], world['clock']
    me, trainer = ctx_of(world, REC1), ctx_of(world, TRAINER)
    first = world['group_id']                                         # «Группа 1», старт 20.10
    with world['db']._get_cursor() as cur:
        late = queries.create_group(cur, 'ОАК 15:00', date(2026, 10, 20), TRAINER, 367, world['vacancy_id'], SUPER, NOW, capacity=5)
        later = queries.create_group(cur, 'ОАК 11:00', date(2026, 10, 22), TRAINER, 367, world['vacancy_id'], SUPER, NOW, capacity=5)
        full = queries.create_group(cur, 'Полная', date(2026, 10, 22), TRAINER, 367, world['vacancy_id'], SUPER, NOW, capacity=1)
        closed = queries.create_group(cur, 'Закрытая', date(2026, 10, 22), TRAINER, 367, world['vacancy_id'], SUPER, NOW, capacity=5)
        queries.update_group(cur, closed, NOW, status='done')
    service.move(me, ready_for_training(world, REC1, '8 705 811 00 09')['id'], 'invited_training', trainee(full, 'Беков Бауыржан'))
    card = to_training(world, REC1, take_and_touch(world, REC1, '8 705 811 00 01')['id'])
    assert (card['group_id'], card['training_date']) == (first, None)
    # Тренер «Группы 1» отметил «Не был» в день старта — кандидат на рабочем столе рекрутера.
    clock.now = datetime(2026, 10, 20, 12, 0)
    service.mark_attendance(trainer, first, {'card_id': card['id'], 'day': '2026-10-20', 'present': False})
    with world['db']._get_cursor() as cur:
        assert [row['id'] for row in queries.training_absent_cards(cur, REC1)] == [card['id']]

    # Закрытую и полную группу не выбрать; своя группа и та же дата — не перенос.
    for payload, code in (({'group_id': closed, 'reason': 'plans'}, 'HIRING_BAD_GROUP'),
                          ({'group_id': full, 'reason': 'plans'}, 'HIRING_GROUP_FULL'),
                          ({'group_id': first, 'when': '2026-10-20', 'reason': 'plans'}, 'HIRING_SAME_DATE'),
                          ({'group_id': later}, 'HIRING_NEED_RESCHEDULE_REASON')):
        with pytest.raises(HiringError) as caught:
            service.reschedule(me, card['id'], payload)
        assert caught.value.code == code, payload
    with pytest.raises(HiringError) as caught:
        service.reschedule(me, card['id'], {'group_id': first, 'when': '2026-10-20', 'reason': 'plans'})
    assert caught.value.message == 'Это та же группа и дата — выберите другую'

    # В тот же день, но к 15:00 — другая группа: дата — её старт.
    card = service.reschedule(me, card['id'], {'group_id': late, 'reason': 'plans', 'comment': 'Не успевает к 11'})
    assert (card['group_id'], card['group_name'], card['training_date'], card['stage']) == (late, 'ОАК 15:00', None, 'invited_training')
    with world['db']._get_cursor() as cur:
        touch = queries.card_touches(cur, card['id'])[-1]
        assert touch['body'] == 'Обучение перенесено: 20.10, «Группа 1» → 20.10, «ОАК 15:00» · Поменялись планы\nНе успевает к 11'
        assert (touch['meta']['group_from'], touch['meta']['group_to'], touch['meta']['marks']) == (first, late, 1)
        # «Не был» прежней группы рекрутера больше не тревожит.
        assert queries.training_absent_cards(cur, REC1) == []
    # Отметки — вместе со стажёром: в журнале прежней группы его больше нет, в журнале новой — обычная строка со своей
    # отметкой «Не был».
    assert card['id'] not in {row['card_id'] for row in service.group_journal(trainer, first)['rows']}
    with pytest.raises(HiringError) as caught:
        service.mark_attendance(trainer, first, {'card_id': card['id'], 'day': '2026-10-20', 'present': True})
    assert caught.value.code == 'HIRING_NOT_FOUND'
    rows = {row['card_id']: row for row in service.group_journal(trainer, late)['rows']}
    assert (rows[card['id']]['markable'], rows[card['id']]['moved_to'], rows[card['id']]['marks']) == (
        True, None, {'2026-10-20': False})
    # Пришёл к 15:00 — «Был» в новой группе: перевезённая отметка заменена своей, кандидат вышел на обучение.
    journal = service.mark_attendance(trainer, late, {'card_id': card['id'], 'day': '2026-10-20', 'present': True})
    assert next(row for row in journal['rows'] if row['card_id'] == card['id'])['marks'] == {'2026-10-20': True}
    with world['db']._get_cursor() as cur:
        assert queries.get_card(cur, card['id'])['stage'] == 'on_training'
        cur.execute("SELECT group_id, moved_from FROM hiring_attendance WHERE card_id = %s", (card['id'],))
        assert cur.fetchall() == [(late, None)]
    clock.now = NOW

    # Другая группа со своей датой — дата кандидата; места считаются по новой группе.
    other = to_training(world, REC1, take_and_touch(world, REC1, '8 705 811 00 02')['id'])
    other = service.reschedule(me, other['id'], {'group_id': later, 'when': '2026-10-23', 'reason': 'study'})
    assert (other['group_id'], other['training_date']) == (later, date(2026, 10, 23))
    with world['db']._get_cursor() as cur:
        assert queries.card_touches(cur, other['id'])[-1]['body'] == 'Обучение перенесено: 20.10, «Группа 1» → 23.10, «ОАК 11:00» · Учёба'
        seats = {group['id']: group['seats_taken'] for group in queries.list_groups(cur, active_only=True)}
    assert (seats[first], seats[later], seats[late]) == (0, 1, 1)
    # Без группы в запросе (страница до выкладки) — как раньше: только дата в своей группе.
    other = service.reschedule(me, other['id'], {'when': '2026-10-24', 'reason': 'plans'})
    assert (other['group_id'], other['training_date']) == (later, date(2026, 10, 24))


def test_transfer_trainee_between_groups_from_the_journal(world):
    """Владелец 07.12.2026: «в самих группах добавить возможность удобно переводить стажеров между группами если вдруг они
    решили поменять группу»; «перевести его со всеми отметками». Из журнала своей группы тренер отдаёт стажёра в другую
    группу или забирает к себе из чужой; отметки едут с ним; место проверяется, как при приглашении; причина не нужна.
    Тренер другой группы переводит, только если одна из двух групп — его; рекрутер журнала не открывает. День до старта
    новой группы есть в её журнале только из-за перевезённых отметок — в нём меняют лишь их, остальных не отмечают, и
    «Все были» никого не трогает."""
    service, clock = world['service'], world['clock']
    _add_trainer(world)
    trainer, other_trainer, lead, rec = (ctx_of(world, TRAINER), ctx_of(world, NEW_TRAINER), ctx_of(world, LEAD_GRANT),
                                         ctx_of(world, REC1))
    first = world['group_id']                                          # «Группа 1», старт 20.10, тренер TRAINER
    with world['db']._get_cursor() as cur:
        evening = queries.create_group(cur, 'Вечер', date(2026, 10, 22), TRAINER, 367, world['vacancy_id'], SUPER, NOW, capacity=5)
        full = queries.create_group(cur, 'Полная', date(2026, 10, 22), TRAINER, 367, world['vacancy_id'], SUPER, NOW, capacity=1)
        alien = queries.create_group(cur, 'Чужая', date(2026, 10, 22), NEW_TRAINER, 367, world['vacancy_id'], SUPER, NOW, capacity=5)
    other_trainer = ctx_of(world, NEW_TRAINER)
    x = _invite(world, REC1, '8 705 850 10 01', first)
    y = _invite(world, REC1, '8 705 850 10 02', evening)
    _invite(world, REC1, '8 705 850 10 03', full)                     # последнее место «Полной» занято
    # В «Группе 1» у стажёра два дня: 20.10 был (вышел на обучение), 21.10 не был.
    clock.now = datetime(2026, 10, 21, 12, 0)
    service.add_group_day(trainer, first, {'day': '2026-10-21'})
    service.mark_attendance(trainer, first, {'card_id': x['id'], 'day': '2026-10-20', 'present': True})
    service.mark_attendance(trainer, first, {'card_id': x['id'], 'day': '2026-10-21', 'present': False})

    # Отдать в «Вечер» из журнала своей группы: отметки едут с ним, в прежнем журнале его больше нет.
    journal = service.transfer_trainee(trainer, first, {'card_id': x['id'], 'to_group_id': evening})
    assert x['id'] not in {row['card_id'] for row in journal['rows']} and journal['transfer'] is True
    with world['db']._get_cursor() as cur:
        moved = queries.get_card(cur, x['id'])
        touch = queries.card_touches(cur, x['id'])[-1]
    assert (moved['group_id'], moved['stage'], moved['training_started_at'], moved['training_date']) == (
        evening, 'on_training', date(2026, 10, 20), None)
    assert (touch['kind'], touch['result'], touch['author_id']) == ('system', 'group_moved', TRAINER)
    assert touch['body'] == 'Переведён в группу «Вечер» из «Группа 1» — с отметками журнала: 2'
    assert (touch['meta']['group_from'], touch['meta']['group_to'], touch['meta']['marks']) == (first, evening, 2)
    night = service.group_journal(trainer, evening)
    rows = {row['card_id']: row for row in night['rows']}
    assert rows[x['id']]['marks'] == {'2026-10-20': True, '2026-10-21': False} and rows[x['id']]['markable']
    assert [item['day'] for item in night['days']] == [date(2026, 10, 20), date(2026, 10, 21), date(2026, 10, 22)]
    assert (_group(world, first)['seats_taken'], _group(world, evening)['seats_taken']) == (0, 2)

    # День до старта «Вечера»: перевезённую отметку менять можно, новых не ставят, «Все были» никого не трогает.
    clock.now = datetime(2026, 10, 22, 12, 0)
    with pytest.raises(HiringError) as caught:
        service.mark_attendance(trainer, evening, {'card_id': y['id'], 'day': '2026-10-21', 'present': True})
    assert (caught.value.code, caught.value.status) == ('HIRING_DAY_BEFORE_START', 409)
    service.mark_attendance(trainer, evening, {'card_id': x['id'], 'day': '2026-10-21', 'present': True})
    night = service.mark_attendance(trainer, evening, {'day': '2026-10-21', 'all': True})
    rows = {row['card_id']: row for row in night['rows']}
    assert (rows[x['id']]['marks']['2026-10-21'], rows[y['id']]['marks']) == (True, {})
    # В свой день — как всегда: «Все были» отмечает и стажёра, приглашённого прямо в «Вечер».
    night = service.mark_attendance(trainer, evening, {'day': '2026-10-22', 'all': True})
    assert {row['card_id']: row['marks'].get('2026-10-22') for row in night['rows']} == {x['id']: True, y['id']: True}

    # Нельзя: в полную группу, в ту же, выбывшего; чужой тренер — только со своей группой; рекрутер журнала не ведёт.
    with pytest.raises(HiringError) as caught:
        service.transfer_trainee(trainer, evening, {'card_id': x['id'], 'to_group_id': full})
    assert caught.value.code == 'HIRING_GROUP_FULL'
    with pytest.raises(HiringError) as caught:
        service.transfer_trainee(trainer, evening, {'card_id': x['id']})
    assert caught.value.code == 'HIRING_SAME_GROUP'
    with pytest.raises(HiringError) as caught:
        service.transfer_trainee(other_trainer, alien, {'card_id': y['id'], 'to_group_id': first})
    assert caught.value.code == 'HIRING_FORBIDDEN'
    for ctx in (other_trainer, rec):
        with pytest.raises(HiringError) as caught:
            service.transfer_trainee(ctx, evening, {'card_id': x['id'], 'to_group_id': alien})
        assert caught.value.code == 'HIRING_FORBIDDEN'
    with world['db']._get_cursor() as cur:
        reason = queries.reason_by_name(cur, 'refusal_candidate', 'Другое')
    gone = _invite(world, REC1, '8 705 850 10 04', evening)
    service.move(rec, gone['id'], 'refused', {'initiator': 'candidate', 'reason_id': reason['id'], 'comment': 'передумал'})
    with pytest.raises(HiringError) as caught:
        service.transfer_trainee(trainer, evening, {'card_id': gone['id'], 'to_group_id': first})
    assert caught.value.code == 'HIRING_NOT_TRANSFERABLE'

    # Забрать к себе из чужой группы: тренер «Чужой» забирает стажёра из «Вечера» — без to_group_id, в эту.
    journal = service.transfer_trainee(other_trainer, alien, {'card_id': x['id']})
    rows = {row['card_id']: row for row in journal['rows']}
    assert rows[x['id']]['marks'] == {'2026-10-20': True, '2026-10-21': True, '2026-10-22': True}
    assert x['id'] not in {row['card_id'] for row in service.group_journal(trainer, evening)['rows']}
    with world['db']._get_cursor() as cur:
        cur.execute("SELECT day, group_id, moved_from FROM hiring_attendance WHERE card_id = %s ORDER BY day", (x['id'],))
        # Где отметку поставили, помнится: 20.10 — в «Группе 1», остальные — в «Вечере».
        assert cur.fetchall() == [(date(2026, 10, 20), alien, first), (date(2026, 10, 21), alien, evening),
                                  (date(2026, 10, 22), alien, evening)]
    # Руководитель переводит откуда угодно — из журнала любой группы, где стажёр сейчас или куда переводят.
    journal = service.transfer_trainee(lead, first, {'card_id': x['id']})
    assert x['id'] in {row['card_id'] for row in journal['rows']}
    clock.now = NOW


def test_trainer_marks_attestation_in_the_journal(world):
    """Владелец 10.12.2026 (к отчёту по источникам): «Надо добавить возможность отметить сдал не сдал (с возможностью в
    дальнейшем поменять)». Отметку в журнале группы ставят её тренер и руководитель — стажёру этой группы, который вышел на
    обучение; приглашённому, но не пришедшему — нет. Поменять и снять можно в любой момент, и после выхода на линию, и после
    отсева. Каждая смена — строка ленты «Аттестация: …», та же отметка ничего не пишет. Карточку отметка не переводит."""
    service, clock = world['service'], world['clock']
    _add_trainer(world)
    trainer, lead, rec, stranger = (ctx_of(world, TRAINER), ctx_of(world, LEAD_GRANT), ctx_of(world, REC1),
                                    ctx_of(world, NEW_TRAINER))
    group = world['group_id']                                           # «Группа 1», старт 20.10, тренер TRAINER
    a = _invite(world, REC1, '8 705 880 30 01', group)
    b = _invite(world, REC1, '8 705 880 30 02', group)
    clock.now = datetime(2026, 10, 20, 12, 0)
    service.mark_attendance(trainer, group, {'card_id': a['id'], 'day': '2026-10-20', 'present': True})
    journal = service.group_journal(trainer, group)
    rows = {row['card_id']: row for row in journal['rows']}
    assert journal['attestation'] is True and journal['account_delete'] is True
    assert (rows[a['id']]['attestation'], rows[a['id']]['attestable']) == (None, True)
    # Кто не пришёл на обучение — аттестации у него не было.
    assert rows[b['id']]['attestable'] is False
    with pytest.raises(HiringError) as caught:
        service.set_attestation(trainer, group, {'card_id': b['id'], 'result': 'passed'})
    assert (caught.value.code, caught.value.status) == ('HIRING_ATTESTATION_EARLY', 409)

    # «Сдал», потом «Не сдал», потом снять: строки ленты с прежним значением, автор — тот, кто отметил.
    journal = service.set_attestation(trainer, group, {'card_id': a['id'], 'result': 'passed'})
    assert {row['card_id']: row['attestation'] for row in journal['rows']}[a['id']] == 'passed'
    with world['db']._get_cursor() as cur:
        card = queries.get_card(cur, a['id'])
        touch = queries.card_touches(cur, a['id'])[-1]
        cur.execute("SELECT attestation_by FROM hiring_cards WHERE id = %s", (a['id'],))
        by = cur.fetchone()[0]
    assert (card['attestation'], card['attestation_at'], by, card['stage']) == ('passed', clock.now, TRAINER, 'on_training')
    assert (touch['kind'], touch['result'], touch['author_id'], touch['body']) == ('system', 'attestation', TRAINER, 'Аттестация: сдал')
    assert (touch['meta']['from'], touch['meta']['to'], touch['meta']['group_id']) == (None, 'passed', group)
    # Та же отметка ещё раз — ни строки, ни новой даты.
    clock.now = datetime(2026, 10, 20, 13, 0)
    service.set_attestation(trainer, group, {'card_id': a['id'], 'result': 'passed'})
    with world['db']._get_cursor() as cur:
        assert queries.card_touches(cur, a['id'])[-1]['id'] == touch['id']
        assert queries.get_card(cur, a['id'])['attestation_at'] == datetime(2026, 10, 20, 12, 0)
    service.set_attestation(lead, group, {'card_id': a['id'], 'result': 'failed'})
    journal = service.set_attestation(trainer, group, {'card_id': a['id'], 'result': None})
    assert {row['card_id']: row['attestation'] for row in journal['rows']}[a['id']] is None
    with world['db']._get_cursor() as cur:
        bodies = [t['body'] for t in queries.card_touches(cur, a['id']) if t['result'] == 'attestation']
        cur.execute("SELECT attestation, attestation_at, attestation_by FROM hiring_cards WHERE id = %s", (a['id'],))
        assert cur.fetchone() == (None, None, None)
    assert bodies == ['Аттестация: сдал', 'Аттестация: не сдал (было: сдал)', 'Отметка аттестации снята (было: не сдал)']

    # Рекрутер журнала не ведёт, тренер чужой группы — тоже; чужая группа и неверное значение — отказ.
    for ctx in (rec, stranger):
        with pytest.raises(HiringError) as caught:
            service.set_attestation(ctx, group, {'card_id': a['id'], 'result': 'passed'})
        assert caught.value.code == 'HIRING_FORBIDDEN'
    with world['db']._get_cursor() as cur:
        other = queries.create_group(cur, 'Вечер', date(2026, 10, 22), TRAINER, 367, world['vacancy_id'], SUPER, NOW, capacity=5)
    with pytest.raises(HiringError) as caught:
        service.set_attestation(trainer, other, {'card_id': a['id'], 'result': 'passed'})
    assert (caught.value.code, caught.value.status) == ('HIRING_NOT_FOUND', 404)
    with pytest.raises(HiringError) as caught:
        service.set_attestation(trainer, group, {'card_id': a['id'], 'result': 'yes'})
    assert caught.value.code == 'HIRING_BAD_ATTESTATION'

    # После отсева отметку по-прежнему можно поменять: «не сдал» и отсев — частый случай.
    with world['db']._get_cursor() as cur:
        reason = queries.reason_by_name(cur, 'drop_we', 'Не сдал аттестацию')
    service.move(trainer, a['id'], 'dropped', {'initiator': 'we', 'reason_id': reason['id'], 'day': 3})
    journal = service.set_attestation(trainer, group, {'card_id': a['id'], 'result': 'failed'})
    row = {row['card_id']: row for row in journal['rows']}[a['id']]
    assert (row['attestation'], row['attestable'], row['markable']) == ('failed', True, False)
    clock.now = NOW


def test_trainer_renames_trainee_of_own_group(world):
    """Владелец 07.12.2026: «у Тренера должна быть возможность поменять фио стажера (поскольку до обновления все стажеры
    записались как кандидат просто)»; IC-341: «Предоставить тренеру доступ к редактированию информации (Фамилия Имя)».
    ФИО стажёра меняют тренер его группы, закреплённый рекрутер и руководитель; тренер другой группы и чужой рекрутер —
    нет; кандидату до обучения — нет (это правка карточки рекрутера); ФИО — фамилия и имя; строка ленты «ФИО: … → …»;
    то же ФИО — ничего не пишет."""
    service = world['service']
    _add_trainer(world)
    trainer, stranger, lead, rec, other = (ctx_of(world, TRAINER), ctx_of(world, NEW_TRAINER), ctx_of(world, LEAD_GRANT),
                                           ctx_of(world, REC1), ctx_of(world, REC2))
    card = _invite(world, REC1, '8 705 870 20 01', world['group_id'])
    with world['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_cards SET full_name = 'Кандидат' WHERE id = %s", (card['id'],))   # как записывали до 04.12
    renamed = service.rename_trainee(trainer, card['id'], {'full_name': '  Жумабаева   Камила '})
    assert renamed['full_name'] == 'Жумабаева Камила'
    with world['db']._get_cursor() as cur:
        touch = queries.card_touches(cur, card['id'])[-1]
    assert (touch['kind'], touch['result'], touch['author_id']) == ('system', 'renamed', TRAINER)
    assert touch['body'] == 'ФИО: «Кандидат» → «Жумабаева Камила»'
    assert (touch['meta']['from'], touch['meta']['to']) == ('Кандидат', 'Жумабаева Камила')
    # То же ФИО — ничего не меняется и не пишется.
    service.rename_trainee(trainer, card['id'], {'full_name': 'Жумабаева  Камила'})
    with world['db']._get_cursor() as cur:
        assert queries.card_touches(cur, card['id'])[-1]['id'] == touch['id']
    # Рекрутер карточки и руководитель — тоже; ФИО — фамилия и имя.
    assert service.rename_trainee(rec, card['id'], {'full_name': 'Жумабаева Камила Ериковна'})['full_name'] == 'Жумабаева Камила Ериковна'
    assert service.rename_trainee(lead, card['id'], {'full_name': 'Жумабаева Камила'})['full_name'] == 'Жумабаева Камила'
    with pytest.raises(HiringError) as caught:
        service.rename_trainee(trainer, card['id'], {'full_name': 'Камила'})
    assert caught.value.code == 'HIRING_NEED_TRAINEE_NAME'
    # Тренер другой группы и чужой рекрутер — нет.
    for ctx, code in ((stranger, 'HIRING_FORBIDDEN'), (other, 'HIRING_NOT_FOUND')):
        with pytest.raises(HiringError) as caught:
            service.rename_trainee(ctx, card['id'], {'full_name': 'Иванова Анна'})
        assert caught.value.code == code
    # Кандидат до обучения — не стажёр: его ФИО правит рекрутер в карточке.
    early = take_and_touch(world, REC1, '8 705 870 20 02')
    with pytest.raises(HiringError) as caught:
        service.rename_trainee(rec, early['id'], {'full_name': 'Иванова Анна'})
    assert caught.value.code == 'HIRING_NOT_TRAINEE'


def test_journal_search_finds_trainees_in_other_groups(world):
    """Владелец 07.12.2026: «если стажера поиск нашел в другой группе то будет кнопка перевести его в эту что бы перевести
    его со всеми отметками». Поиск из журнала находит приглашённых и учащихся других групп по ФИО, телефону и № кандидата —
    с их группой, тренером и отметками; своих, выбывших и вышедших на линию не находит; от двух знаков, не больше 20
    человек. «Перевести сюда» — тот же перевод: забрать в эту группу со всеми отметками."""
    service, clock = world['service'], world['clock']
    trainer, rec = ctx_of(world, TRAINER), ctx_of(world, REC1)
    first = world['group_id']
    with world['db']._get_cursor() as cur:
        evening = queries.create_group(cur, 'Вечер', date(2026, 10, 22), TRAINER, 367, world['vacancy_id'], SUPER, NOW, capacity=40)
    mine = _invite(world, REC1, '8 705 555 10 01', first)
    asel = service.move(rec, ready_for_training(world, REC1, '8 705 555 10 02')['id'], 'invited_training',
                        trainee(evening, 'Ахметова Асель Сериковна'))
    service.edit_card(rec, mine['id'], {'full_name': 'Ахметова Айгерим'})
    clock.now = datetime(2026, 10, 22, 12, 0)
    service.mark_attendance(trainer, evening, {'card_id': asel['id'], 'day': '2026-10-22', 'present': True})
    found = service.journal_search(trainer, first, 'ахметова')
    assert [item['card_id'] for item in found['items']] == [asel['id']] and found['more'] is False
    item = found['items'][0]
    assert (item['group_id'], item['group_name'], item['trainer_name'], item['stage']) == (evening, 'Вечер', 'Тренер Групп', 'on_training')
    assert (item['marks_total'], item['marks_present'], item['phone'], item['phone_pretty']) == (1, 1, '+77055551002', '+7 705 555 10 02')
    assert [i['card_id'] for i in service.journal_search(trainer, first, '8 705 555 10 0')['items']] == [asel['id']]
    assert [i['card_id'] for i in service.journal_search(trainer, first, str(asel['candidate_no']))['items']] == [asel['id']]
    assert service.journal_search(trainer, first, 'а') == {'items': [], 'more': False}       # одна буква — мало
    # Свою группу экран ищет сам: из журнала «Вечера» Асель не «в другой группе», зато Айгерим — да.
    assert [i['card_id'] for i in service.journal_search(trainer, evening, 'ахметова')['items']] == [mine['id']]
    # Журнал ищут его ведущие: рекрутер — нет.
    with pytest.raises(HiringError) as caught:
        service.journal_search(rec, first, 'ахметова')
    assert caught.value.code == 'HIRING_FORBIDDEN'
    # Не больше 20 — и «нашлось больше».
    for index in range(21):
        card = ready_for_training(world, REC1, '8 705 861 %02d %02d' % (index // 100, index % 100))
        service.move(rec, card['id'], 'invited_training', trainee(evening, 'Тестова Стажёрка %d' % index))
    many = service.journal_search(trainer, first, 'тестова')
    assert len(many['items']) == 20 and many['more'] is True
    # «Перевести сюда»: забрать Асель в «Группу 1» — со всеми отметками; поиск её больше «в другой группе» не находит.
    journal = service.transfer_trainee(trainer, first, {'card_id': asel['id']})
    rows = {row['card_id']: row for row in journal['rows']}
    assert rows[asel['id']]['marks'] == {'2026-10-22': True}
    assert asel['id'] not in [i['card_id'] for i in service.journal_search(trainer, first, 'ахметова')['items']]
    # Выбывших не находит.
    with world['db']._get_cursor() as cur:
        reason = queries.reason_by_name(cur, 'refusal_candidate', 'Другое')
    service.move(rec, mine['id'], 'refused', {'initiator': 'candidate', 'reason_id': reason['id'], 'comment': 'передумала'})
    assert service.journal_search(trainer, evening, 'айгерим')['items'] == []
    clock.now = NOW


# ─── Стажёр: ФИО и дата рождения при переводе на обучение (владелец 04.12.2026) ───

def test_training_move_records_trainee_name_and_birth_date(world):
    """«В момент перевода карточки сразу указать ФИО стажера и дату рождения только после чего выбирается группа»:
    перевод без ФИО отказывает раньше группы, с ним — пишет ФИО и дату в карточку. Дата рождения с 07.12.2026
    необязательна (владелец: «нужно убрать или сделать не обязательной»): без неё перевод проходит, вписанная проверяется,
    а дату, уже записанную в карточке, пустое поле окна не стирает. У стажёра ФИО и дату можно исправить, но не стереть."""
    service = world['service']
    me = ctx_of(world, REC1)
    group_id = world['group_id']
    card = ready_for_training(world, REC1, '8 705 830 00 01', full_name='Асель')
    for payload, code in (({'group_id': group_id}, 'HIRING_NEED_TRAINEE_NAME'),
                          ({'group_id': group_id, 'full_name': 'Асель', 'birth_date': '2001-03-12'}, 'HIRING_NEED_TRAINEE_NAME'),
                          ({'group_id': group_id, 'full_name': 'Ахметова Асель', 'birth_date': '2020-01-01'}, 'HIRING_BAD_BIRTH_DATE'),
                          ({'group_id': group_id, 'full_name': 'Ахметова Асель', 'birth_date': '12.03.2001'}, 'HIRING_BAD_BIRTH_DATE'),
                          ({'full_name': 'Ахметова Асель', 'birth_date': '2001-03-12'}, 'HIRING_NEED_GROUP')):
        with pytest.raises(HiringError) as caught:
            service.move(me, card['id'], 'invited_training', payload)
        assert caught.value.code == code and caught.value.status == 409, payload
    with world['db']._get_cursor() as cur:
        untouched = queries.get_card(cur, card['id'])
    assert (untouched['stage'], untouched['full_name'], untouched['birth_date']) == ('online_interview', 'Асель', None)
    # Без даты рождения — проходит: пустое поле и отсутствие поля одинаковы.
    for phone, payload in (('8 705 830 00 04', {'group_id': group_id, 'full_name': 'Сейтова Дана', 'birth_date': ''}),
                           ('8 705 830 00 05', {'group_id': group_id, 'full_name': 'Сейтова Дина'})):
        dateless = ready_for_training(world, REC1, phone, full_name='Ник')
        dateless = service.move(me, dateless['id'], 'invited_training', payload)
        assert (dateless['stage'], dateless['full_name'], dateless['birth_date']) == (
            'invited_training', payload['full_name'], None), payload
    # Дата, вписанная в карточку до перевода, пустым полем окна не стирается.
    known = ready_for_training(world, REC1, '8 705 830 00 06')
    service.edit_card(me, known['id'], {'birth_date': '2000-05-05'})
    known = service.move(me, known['id'], 'invited_training', {'group_id': group_id, 'full_name': 'Омарова Жанна', 'birth_date': None})
    assert (known['stage'], known['birth_date']) == ('invited_training', date(2000, 5, 5))
    # Стажёру без даты её можно вписать потом в «Изменить карточку».
    assert service.edit_card(me, dateless['id'], {'birth_date': '2003-08-01'})['birth_date'] == date(2003, 8, 1)
    moved = service.move(me, card['id'], 'invited_training', trainee(group_id, '  Ахметова   Асель Сериковна ', '2001-03-12'))
    assert (moved['stage'], moved['full_name'], moved['birth_date']) == (
        'invited_training', 'Ахметова Асель Сериковна', date(2001, 3, 12))
    # Правка: ФИО и дату стажёра исправляют; стереть дату или урезать ФИО до ника — нельзя.
    fixed = service.edit_card(me, card['id'], {'birth_date': '1999-07-15', 'full_name': 'Ахметова Асель'})
    assert (fixed['birth_date'], fixed['full_name']) == (date(1999, 7, 15), 'Ахметова Асель')
    for payload, code in (({'birth_date': None}, 'HIRING_BAD_BIRTH_DATE'), ({'birth_date': ''}, 'HIRING_BAD_BIRTH_DATE'),
                          ({'birth_date': 'вчера'}, 'HIRING_BAD_BIRTH_DATE'), ({'birth_date': '2020-01-01'}, 'HIRING_BAD_BIRTH_DATE'),
                          ({'full_name': 'Асель'}, 'HIRING_NEED_TRAINEE_NAME')):
        with pytest.raises(HiringError) as caught:
            service.edit_card(me, card['id'], payload)
        assert caught.value.code == code, payload
    # Карточка, приглашённая на обучение ДО этого правила (имя-ник, даты рождения нет): окно правки шлёт все поля
    # разом — правка города проходит, старое имя и пустая дата ей не мешают. Вписали дату — стереть её уже нельзя,
    # сменить имя можно только на полное.
    old = ready_for_training(world, REC1, '8 705 830 00 03', full_name='Ник')
    old = service.move(me, old['id'], 'invited_training', trainee(group_id))
    with world['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_cards SET full_name = 'Ник', birth_date = NULL WHERE id = %s", (old['id'],))
    edited = service.edit_card(me, old['id'], {'full_name': 'Ник', 'birth_date': None, 'city': 'Астана', 'comment': 'перезвонить'})
    assert (edited['full_name'], edited['birth_date'], edited['city'], edited['stage']) == ('Ник', None, 'Астана', 'invited_training')
    with pytest.raises(HiringError) as caught:
        service.edit_card(me, old['id'], {'full_name': 'Никнейм', 'birth_date': None})
    assert caught.value.code == 'HIRING_NEED_TRAINEE_NAME'
    edited = service.edit_card(me, old['id'], {'full_name': ' Ник ', 'birth_date': '2002-05-06'})
    assert (edited['full_name'], edited['birth_date']) == ('Ник', date(2002, 5, 6))
    with pytest.raises(HiringError) as caught:
        service.edit_card(me, old['id'], {'full_name': 'Ник', 'birth_date': None})
    assert caught.value.code == 'HIRING_BAD_BIRTH_DATE' and 'не стереть' in caught.value.message
    # До обучения дата рождения необязательна: её можно записать заранее и стереть, имя — любым.
    early = take_and_touch(world, REC1, '8 705 830 00 02', full_name='Ранняя')
    assert service.edit_card(me, early['id'], {'birth_date': '2000-01-31'})['birth_date'] == date(2000, 1, 31)
    assert service.edit_card(me, early['id'], {'birth_date': None})['birth_date'] is None
    assert service.edit_card(me, early['id'], {'full_name': 'Ник'})['full_name'] == 'Ник'
    with pytest.raises(HiringError) as caught:
        service.edit_card(me, early['id'], {'birth_date': '2020-01-01'})
    assert caught.value.code == 'HIRING_BAD_BIRTH_DATE'


# ─── Журнал группы: дни обучения и присутствие (владелец 04.12.2026) ───

def test_group_journal_rows_carry_phones_for_search(world):
    """Поиск в журнале по телефону (владелец 07.12.2026: «добавить возможность Поиска в плашке отметок по номеру
    телефона, по фио и т.д»): в строке стажёра — телефон, WhatsApp и номер для глаза; тренеру группы и руководителю их
    видно и в карточке. Отметка отдаёт журнал с теми же полями."""
    service, clock = world['service'], world['clock']
    trainer, lead = ctx_of(world, TRAINER), ctx_of(world, LEAD_GRANT)
    group_id = world['group_id']
    seated = to_training(world, REC1, take_and_touch(world, REC1, '8 705 840 10 01', whatsapp='8 701 840 10 02')['id'])
    for ctx in (trainer, lead):
        row = next(item for item in service.group_journal(ctx, group_id)['rows'] if item['card_id'] == seated['id'])
        assert (row['phone'], row['whatsapp'], row['phone_pretty']) == ('+77058401001', '+77018401002', '+7 705 840 10 01')
    clock.now = datetime(2026, 10, 20, 12, 0)
    marked = service.mark_attendance(trainer, group_id, {'card_id': seated['id'], 'day': '2026-10-20', 'present': True})
    row = next(item for item in marked['rows'] if item['card_id'] == seated['id'])
    assert row['phone'] == '+77058401001' and row['marks'] == {'2026-10-20': True}


def test_group_journal_days(world):
    """«Тренер своей группе отмечает дни обучения (каждой группе)»: старт группы — день обучения всегда, остальные дни
    тренер добавляет и убирает; журнал ведут тренер группы и руководитель рекрутинга."""
    service = world['service']
    trainer, lead, rec = ctx_of(world, TRAINER), ctx_of(world, LEAD_GRANT), ctx_of(world, REC1)
    group_id = world['group_id']
    start = date(2026, 10, 20)
    journal = service.group_journal(trainer, group_id)
    assert [(item['day'], item['start']) for item in journal['days']] == [(start, True)] and journal['rows'] == []
    assert journal['today'] == date(2026, 10, 15) and journal['group']['name'] == 'Группа 1'
    service.add_group_day(trainer, group_id, {'day': '2026-10-22'})
    journal = service.add_group_day(lead, group_id, {'day': '2026-10-21'})
    assert [item['day'] for item in journal['days']] == [start, date(2026, 10, 21), date(2026, 10, 22)]
    for payload, text in (({'day': '2026-10-21'}, 'уже есть'), ({'day': '2026-10-19'}, 'раньше старта'),
                          ({'day': '2027-10-21'}, 'слишком далеко'), ({}, 'Укажите день')):
        with pytest.raises(HiringError) as caught:
            service.add_group_day(trainer, group_id, payload)
        assert caught.value.code == 'HIRING_BAD_DAY' and text in caught.value.message, payload
    # Рекрутер журнал не ведёт и не открывает.
    for call in (lambda: service.group_journal(rec, group_id),
                 lambda: service.add_group_day(rec, group_id, {'day': '2026-10-23'}),
                 lambda: service.remove_group_day(rec, group_id, '2026-10-21'),
                 lambda: service.mark_attendance(rec, group_id, {'card_id': 1, 'day': '2026-10-20', 'present': True})):
        with pytest.raises(HiringError) as caught:
            call()
        assert caught.value.code == 'HIRING_FORBIDDEN'
    with pytest.raises(HiringError) as caught:
        service.group_journal(trainer, 999999)
    assert caught.value.code == 'HIRING_NOT_FOUND'
    # Убрать: добавленный день — да, старт — нет (его меняют в настройках группы).
    journal = service.remove_group_day(trainer, group_id, '2026-10-22')
    assert [item['day'] for item in journal['days']] == [start, date(2026, 10, 21)]
    with pytest.raises(HiringError) as caught:
        service.remove_group_day(trainer, group_id, '2026-10-20')
    assert caught.value.code == 'HIRING_DAY_IS_START'
    # Старт перенесли позже — добавленный день раньше нового старта (без отметок) из журнала уходит.
    service.edit_group(lead, group_id, {'start_date': '2026-10-22'})
    assert [item['day'] for item in service.group_journal(trainer, group_id)['days']] == [date(2026, 10, 22)]
    # Дней не больше rules.GROUP_DAYS_MAX.
    assert rules.group_day_problem(date(2026, 11, 1), date(2026, 10, 22),
                                   [date(2026, 10, 22)] * rules.GROUP_DAYS_MAX) == 'В группе уже 60 дней обучения — больше не добавить'


def test_group_journal_attendance_moves_the_card(world):
    """«Когда эти стажеры приходят он должен у себя отмечать присутсвие»: первый «Был» — это и есть выход на обучение
    (карточку руками не переводят); ошибочную отметку снимают без следов — карточка снова «Приглашен на обучение», и в
    истории этапов ничего не остаётся; «Не был» ничего не рассылает — рекрутер видит такого кандидата на рабочем столе."""
    service, clock = world['service'], world['clock']
    trainer, rec = ctx_of(world, TRAINER), ctx_of(world, REC1)
    group_id = world['group_id']

    def invited(phone, name):
        card = ready_for_training(world, REC1, phone)
        return service.move(rec, card['id'], 'invited_training', trainee(group_id, name))['id']

    def state(card_id):
        with world['db']._get_cursor() as cur:
            card = queries.get_card(cur, card_id)
            return card['stage'], card['training_started_at'], [row['stage'] for row in queries.card_stages(cur, card_id)]

    def marks(journal):
        return {row['full_name']: row['marks'] for row in journal['rows']}

    def absent_on_desk():
        with world['db']._get_cursor() as cur:
            return [card['id'] for card in queries.training_absent_cards(cur, REC1)]

    def traces(card_id):
        """Что отметки оставили в карточке и у рекрутера: системные касания и уведомления."""
        with world['db']._get_cursor() as cur:
            touches = [touch['result'] for touch in queries.card_touches(cur, card_id) if touch['kind'] == rules.TOUCH_SYSTEM]
            _total, bell = queries.bell(cur, REC1, 100)
        return touches, [row['kind'] for row in bell if row['card_id'] == card_id]

    asel, baur = invited('8 705 840 00 01', 'Ахметова Асель'), invited('8 705 840 00 02', 'Беков Бауыржан')
    quiet = {card_id: traces(card_id) for card_id in (asel, baur)}
    service.add_group_day(trainer, group_id, {'day': '2026-10-21'})
    service.add_group_day(trainer, group_id, {'day': '2026-10-22'})
    mark = lambda card_id, day, present: service.mark_attendance(trainer, group_id, {'card_id': card_id, 'day': day, 'present': present})
    # Наперёд отметку не поставить — ни до старта, ни завтрашним днём; нет такого дня или стажёра — тоже отказ.
    with pytest.raises(HiringError) as caught:
        mark(asel, '2026-10-20', True)
    assert caught.value.code == 'HIRING_DAY_AHEAD'
    clock.now = datetime(2026, 10, 20, 9, 30)
    for args, code in (((asel, '2026-10-21', True), 'HIRING_DAY_AHEAD'), ((asel, '2026-10-19', True), 'HIRING_BAD_DAY'),
                       ((asel, '2026-10-20', 'да'), 'HIRING_BAD_MARK'), ((999999, '2026-10-20', True), 'HIRING_NOT_FOUND')):
        with pytest.raises(HiringError) as caught:
            mark(*args)
        assert caught.value.code == code, args
    stage, started, history_before = state(asel)
    assert stage == 'invited_training'
    # Первый «Был» — карточка сама «Вышел на обучение» с этого дня, в истории — кто отметил.
    journal = mark(asel, '2026-10-20', True)
    assert marks(journal) == {'Ахметова Асель': {'2026-10-20': True}, 'Беков Бауыржан': {}}
    assert [(item['present'], item['absent']) for item in journal['days']] == [(1, 0), (0, 0), (0, 0)]
    stage, started, history = state(asel)
    assert (stage, started, history) == ('on_training', date(2026, 10, 20), history_before + ['on_training'])
    with world['db']._get_cursor() as cur:
        assert queries.card_stages(cur, asel)[-1]['by_user_id'] == TRAINER
        assert queries.get_card(cur, asel)['training_by_journal'] is True
    assert mark(asel, '2026-10-20', True) == journal and state(asel)[2] == history        # повтор ничего не меняет
    # Ошиблись стажёром: отметку сняли — карточка снова «Приглашен на обучение», в истории этапов нет ни выхода, ни возврата.
    mark(asel, '2026-10-20', None)
    assert state(asel) == ('invited_training', None, history_before)
    with world['db']._get_cursor() as cur:
        assert queries.get_card(cur, asel)['training_by_journal'] is False
    mark(asel, '2026-10-20', True)
    # «Не был» у приглашённого: карточка остаётся приглашённой и встаёт рекрутеру на рабочий стол; ни касаний, ни
    # уведомлений отметки не оставляют — сколько бы раз их ни переставляли.
    mark(baur, '2026-10-20', False)
    mark(baur, '2026-10-20', None)
    assert absent_on_desk() == []
    journal = mark(baur, '2026-10-20', False)
    assert marks(journal)['Беков Бауыржан'] == {'2026-10-20': False} and state(baur)[0] == 'invited_training'
    assert absent_on_desk() == [baur]
    assert {card_id: traces(card_id) for card_id in (asel, baur)} == quiet
    # Обучение перенесли на более поздний день — прежний «Не был» уже не «не пришёл».
    service.reschedule(rec, baur, {'when': '2026-10-21', 'reason': 'plans'})
    assert absent_on_desk() == []
    # Пришёл на второй день — выход на обучение со второго дня.
    clock.now = datetime(2026, 10, 21, 9, 30)
    mark(baur, '2026-10-21', True)
    assert state(baur)[:2] == ('on_training', date(2026, 10, 21)) and absent_on_desk() == []
    # Сняли «Был» с первого дня, а стажёр был и в другой день — первым днём обучения становится тот.
    mark(asel, '2026-10-21', True)
    mark(asel, '2026-10-20', False)
    assert state(asel)[:2] == ('on_training', date(2026, 10, 21))
    # Отметка задним числом раньше первого дня — первый день обучения сдвигается на неё.
    mark(asel, '2026-10-20', True)
    assert state(asel)[:2] == ('on_training', date(2026, 10, 20))
    # «Все были»: «Был» получают только те, у кого день не отмечен; стоящие отметки не меняются.
    third = invited('8 705 840 00 03', 'Валиева Дина')
    mark(baur, '2026-10-21', False)
    assert state(baur)[:2] == ('invited_training', None)                # единственный «Был» сняли — журнал вернул карточку
    journal = service.mark_attendance(trainer, group_id, {'day': '2026-10-21', 'all': True})
    assert marks(journal) == {'Ахметова Асель': {'2026-10-20': True, '2026-10-21': True},
                              'Беков Бауыржан': {'2026-10-20': False, '2026-10-21': False},
                              'Валиева Дина': {'2026-10-21': True}}
    assert state(third)[:2] == ('on_training', date(2026, 10, 21)) and state(baur)[0] == 'invited_training'
    with pytest.raises(HiringError) as caught:
        service.mark_attendance(trainer, group_id, {'day': '2026-10-22', 'all': True})
    assert caught.value.code == 'HIRING_DAY_AHEAD'
    # День с отметками убирают только с подтверждением — вместе с отметками и их следствиями.
    with pytest.raises(HiringError) as caught:
        service.remove_group_day(trainer, group_id, '2026-10-21')
    assert caught.value.code == 'HIRING_DAY_HAS_MARKS' and caught.value.message == 'За этот день стоят отметки: 3'
    journal = service.remove_group_day(trainer, group_id, '2026-10-21', force=True)
    assert [item['day'] for item in journal['days']] == [date(2026, 10, 20), date(2026, 10, 22)]
    assert marks(journal) == {'Ахметова Асель': {'2026-10-20': True}, 'Беков Бауыржан': {'2026-10-20': False}, 'Валиева Дина': {}}
    assert state(asel)[:2] == ('on_training', date(2026, 10, 20))
    assert state(third)[:2] == ('invited_training', None)               # её единственный «Был» ушёл вместе с днём
    # Выход на обучение, отмеченный кнопкой в карточке, журнал назад не возвращает: «Не был» в первый день — просто отметка.
    service.move(trainer, third, 'on_training', {'training_started_at': '2026-10-20'})
    mark(third, '2026-10-20', True)
    mark(third, '2026-10-20', False)
    stage, started, history = state(third)
    assert (stage, started, history[-1]) == ('on_training', date(2026, 10, 20), 'on_training')
    # Выбывший: строка остаётся в журнале с отметками, менять их уже нельзя.
    with world['db']._get_cursor() as cur:
        reason = next(row['id'] for row in queries.list_reasons(cur) if row['kind'] == 'drop_self')
    service.move(trainer, asel, 'dropped', {'initiator': 'self', 'reason_id': reason, 'day': 1})
    journal = service.group_journal(trainer, group_id)
    assert [(row['full_name'], row['markable'], row['is_closed']) for row in journal['rows']] == [
        ('Беков Бауыржан', True, False), ('Валиева Дина', True, False), ('Ахметова Асель', False, True)]
    with pytest.raises(HiringError) as caught:
        mark(asel, '2026-10-20', False)
    assert caught.value.code == 'HIRING_ATTENDANCE_CLOSED'
    # Карточка показывает отметки стажёра по дням; отметки так и не оставили ни касаний, ни уведомлений.
    with world['db']._get_cursor() as cur:
        assert queries.card_attendance(cur, baur) == [(date(2026, 10, 20), False)]
    # (у Бауыржана к прежнему добавился только мой перенос обучения — отметки тут ни при чём)
    assert traces(baur) == (quiet[baur][0] + ['rescheduled'], quiet[baur][1]) and traces(asel) == quiet[asel]


# ─── Цепочка кнопок: собеседование онлайн, «Не пришел», напоминание (схема владельца 04.12.2026) ───

def test_online_interview_time_result_and_reminder(world):
    """«Собеседование онлайн» — второй путь после дозвона: время можно указать сразу или позже; в назначенное время
    закреплённому рекрутеру приходит колокол — один на время, перенесли — напомнит к новому; итог отмечает
    собеседование проведённым и открывает приглашение на обучение; после итога время уже не переносят."""
    service, clock = world['service'], world['clock']
    me, lead = ctx_of(world, REC1), ctx_of(world, LEAD_GRANT)
    card = take_and_touch(world, REC1, '8 705 820 00 01', full_name='Онлайн')
    card = service.move(me, card['id'], 'online_interview', {})                 # время — позже
    assert (card['stage'], card['substage'], card['online_at']) == ('online_interview', 'expected', None)
    assert service.notify_online_due() == 0
    # Назначить время — без причины; сменить назначенное — перенос с причиной, как у визита.
    card = service.reschedule(me, card['id'], {'when': '2026-10-15T15:00'})
    assert card['online_at'] == datetime(2026, 10, 15, 15, 0)
    with world['db']._get_cursor() as cur:
        touch = queries.card_touches(cur, card['id'])[-1]
    assert touch['body'] == 'Собеседование онлайн назначено: 15.10 15:00' and touch['meta']['reason'] is None
    for payload, code in (({'when': '2026-10-15T16:00'}, 'HIRING_NEED_RESCHEDULE_REASON'),
                          ({'reason': 'plans'}, 'HIRING_NEED_ONLINE_TIME'),
                          ({'when': '2026-10-15T15:00', 'reason': 'plans'}, 'HIRING_SAME_DATE')):
        with pytest.raises(HiringError) as caught:
            service.reschedule(me, card['id'], payload)
        assert caught.value.code == code, payload
    card = service.reschedule(me, card['id'], {'when': '2026-10-15T16:00', 'reason': 'plans'})
    with world['db']._get_cursor() as cur:
        assert queries.card_touches(cur, card['id'])[-1]['body'] == \
            'Собеседование онлайн перенесено: 15.10 15:00 → 15.10 16:00 · Поменялись планы'
    # Напоминание — в назначенное время и один раз.
    clock.now = datetime(2026, 10, 15, 15, 59)
    assert service.notify_online_due() == 0
    clock.now = datetime(2026, 10, 15, 16, 0)
    assert service.notify_online_due() == 1 and service.notify_online_due() == 0
    with world['db']._get_cursor() as cur:
        _total, rows = queries.bell(cur, REC1, 20)
        bell = [row for row in rows if row['kind'] == notices.KIND_ONLINE]
    assert [(row['title'], row['body'], row['card_id']) for row in bell] == [
        ('Собеседование онлайн: №%s · Онлайн' % card['candidate_no'], 'Начало в 16:00', card['id'])]
    # Перенесли — напомнит к новому времени.
    card = service.reschedule(me, card['id'], {'when': '2026-10-15T18:30', 'reason': 'force_majeure'})
    clock.now = datetime(2026, 10, 15, 18, 31)
    assert service.notify_online_due() == 1
    # Без итога — в группу нельзя; итог отмечает собеседование проведённым — в назначенное время, оно уже прошло.
    with pytest.raises(HiringError) as caught:
        service.move(me, card['id'], 'invited_training', trainee(world['group_id']))
    assert caught.value.code == 'HIRING_NEED_RESULT' and 'онлайн' in caught.value.message
    clock.now = datetime(2026, 10, 15, 19, 10)
    card = service.interview_result(me, card['id'], {'result': 'Уверенно прошла, берём'})
    assert (card['substage'], card['interview_result'], card['interview_at']) == (
        'done', 'Уверенно прошла, берём', datetime(2026, 10, 15, 18, 30))
    with world['db']._get_cursor() as cur:
        interviews = queries.card_interviews(cur, card['id'])
        assert [(i['kind'], i['held_at'], i['recruiter_id'], i['result']) for i in interviews] == [
            ('online', datetime(2026, 10, 15, 18, 30), REC1, 'Уверенно прошла, берём')]
        assert queries.card_touches(cur, card['id'])[-1]['body'] == 'Итог собеседования онлайн: Уверенно прошла, берём'
        # Состоявшееся собеседование строк истории этапов не прибавляет: по ним отчёт считает «Отработано».
        assert [row['stage'] for row in queries.card_stages(cur, card['id'])] == ['responses', 'in_work', 'online_interview']
    with pytest.raises(HiringError) as caught:
        service.reschedule(me, card['id'], {'when': '2026-10-16T10:00', 'reason': 'plans'})
    assert caught.value.code == 'HIRING_ALREADY_HELD'
    assert service.notify_online_due() == 0                                     # проведённое не напоминает
    card = service.move(me, card['id'], 'invited_training', trainee(world['group_id']))
    assert card['stage'] == 'invited_training' and card['interview_result'] == 'Уверенно прошла, берём'

    # Время сразу при переводе. Провели раньше назначенного — засчитано моментом итога; итог записал руководитель —
    # собеседование засчитано закреплённому рекрутеру.
    clock.now = NOW
    early = take_and_touch(world, REC1, '8 705 820 00 02')
    early = service.move(me, early['id'], 'online_interview', {'online_at': '2026-10-16T12:00'})
    assert early['online_at'] == datetime(2026, 10, 16, 12, 0)
    early = service.interview_result(lead, early['id'], {'result': 'Провели раньше'})
    assert early['interview_at'] == NOW
    with world['db']._get_cursor() as cur:
        row = queries.card_interviews(cur, early['id'])[0]
    assert (row['recruiter_id'], row['by_user_name'], row['planned_at']) == (REC1, 'Выданный Руководитель', datetime(2026, 10, 16, 12, 0))
    # «Отказ» — с этого этапа тоже, до итога и после него.
    with world['db']._get_cursor() as cur:
        reason = queries.reason_by_name(cur, 'refusal_ours', 'Языковой барьер')
    for with_result in (False, True):
        gone = take_and_touch(world, REC1, '8 705 820 00 1%d' % with_result)
        service.move(me, gone['id'], 'online_interview', {})
        if with_result:
            service.interview_result(me, gone['id'], {'result': 'Не подходит'})
        closed = service.move(me, gone['id'], 'refused', {'initiator': 'ours', 'reason_id': reason['id']})
        assert closed['stage'] == 'refused' and closed['is_closed']
        with pytest.raises(HiringError) as caught:                              # у завершённой итог не пишут
            service.interview_result(me, gone['id'], {'result': 'Задним числом'})
        assert caught.value.code == 'HIRING_CLOSED'
    # Давно прошедшее время (портал стоял) — о нём уже не напоминаем; недавнее — напоминаем. Чужой рекрутер и тренер
    # время не назначают.
    stale = service.move(me, take_and_touch(world, REC1, '8 705 820 00 05')['id'], 'online_interview',
                         {'online_at': (NOW - timedelta(hours=7)).isoformat()})
    recent = service.move(me, take_and_touch(world, REC1, '8 705 820 00 06')['id'], 'online_interview',
                          {'online_at': (NOW - timedelta(minutes=30)).isoformat()})
    assert service.notify_online_due() == 1
    with world['db']._get_cursor() as cur:
        cur.execute("SELECT id FROM hiring_cards WHERE online_notified IS NOT NULL AND id = ANY(%s)", ([stale['id'], recent['id']],))
        assert [row[0] for row in cur.fetchall()] == [recent['id']]
    with pytest.raises(HiringError) as caught:
        service.reschedule(ctx_of(world, REC2), stale['id'], {'when': '2026-10-16T10:00', 'reason': 'plans'})
    assert caught.value.code == 'HIRING_NOT_FOUND'
    with pytest.raises(HiringError) as caught:
        service.reschedule(ctx_of(world, TRAINER), stale['id'], {'when': '2026-10-16T10:00', 'reason': 'plans'})
    assert caught.value.code == 'HIRING_FORBIDDEN'
    # Возврат в пул снимает назначенное время: новый рекрутер начнёт сначала.
    released = service.reassign(lead, stale['id'], None, 'другому рекрутеру')
    assert (released['stage'], released['online_at'], released['interview_result']) == ('responses', None, None)


def test_office_no_show_goes_to_no_response_until_activity(world):
    """«Не пришел» (схема владельца 04.12.2026: «Переходит в последнюю колонку не ответивших до момента активности»):
    из «Приглашен в офис» — в «Не отвечает звонок/чат», карточка остаётся за рекрутером; активность кандидата
    возвращает её «В работу». «Пришел», поставленный по ошибке, снимается — собеседование из счёта уходит."""
    service, clock = world['service'], world['clock']
    me = ctx_of(world, REC1)
    card = take_and_touch(world, REC1, '8 705 830 00 01')
    with pytest.raises(HiringError) as caught:                                  # из «В работе» туда уводит только сторож
        service.move(me, card['id'], 'no_response', {})
    assert caught.value.code == 'HIRING_BAD_TRANSITION'
    card = service.move(me, card['id'], 'invited_office', {'office_visit_at': '2026-10-16T10:00'})
    with pytest.raises(HiringError) as caught:
        service.move(ctx_of(world, REC2), card['id'], 'no_response', {})
    assert caught.value.code == 'HIRING_NOT_FOUND'
    with pytest.raises(HiringError) as caught:
        service.move(ctx_of(world, TRAINER), card['id'], 'no_response', {})
    assert caught.value.code == 'HIRING_FORBIDDEN'
    clock.now = datetime(2026, 10, 16, 12, 0)
    card = service.move(me, card['id'], 'no_response', {})
    assert (card['stage'], card['substage'], card['recruiter_id'], card['is_closed']) == ('no_response', None, REC1, False)
    with world['db']._get_cursor() as cur:
        touch = queries.card_touches(cur, card['id'])[-1]
        stages = queries.card_stages(cur, card['id'])
        assert queries.card_interviews(cur, card['id']) == []                   # собеседования не было
    assert (touch['kind'], touch['result'], touch['author_id']) == ('system', 'no_show', REC1)
    assert touch['body'] == 'Не пришёл в офис 16.10 10:00 — в «Не отвечает звонок/чат»'
    assert (stages[-1]['stage'], stages[-1]['by_user_id']) == ('no_response', REC1)
    # Активность кандидата — дозвонились: снова «В работе» у того же рекрутера, можно приглашать заново.
    card = service.touch(me, card['id'], {'kind': 'call', 'result': 'dial'})
    assert (card['stage'], card['substage'], card['recruiter_id']) == ('in_work', 'dial', REC1)
    card = service.move(me, card['id'], 'invited_office', {'office_visit_at': '2026-10-18T10:00'})
    # «Пришел» по ошибке: отметку снимают — собеседования нет, «Не пришел» снова доступен.
    clock.now = datetime(2026, 10, 18, 10, 5)
    card = service.set_substage(me, card['id'], 'came')
    assert card['interview_at'] == datetime(2026, 10, 18, 10, 0) and card['interview_id']
    card = service.set_substage(me, card['id'], 'expected')
    assert (card['substage'], card['interview_id'], card['interview_at'], card['interview_result']) == ('expected', None, None, None)
    with world['db']._get_cursor() as cur:
        assert queries.card_interviews(cur, card['id']) == []
        assert [t['result'] for t in queries.card_touches(cur, card['id'])][-2:] == ['came', 'came_undone']
    card = service.move(me, card['id'], 'no_response', {})
    assert card['stage'] == 'no_response'
    # Из архива — отказ с причиной или снова в работу руками, как у молчащих.
    assert service.move(me, card['id'], 'in_work', {})['stage'] == 'in_work'


# ─── Звонки из телефонии Binotel (владелец 30.10.2026) ────────────────────────

def _webhook(general_call_id, phone, *, disposition='ANSWER', billsec=120, call_type='1', line='8501', start=1792000000):
    return {'callDetails[generalCallID]': str(general_call_id), 'callDetails[callType]': call_type,
            'callDetails[internalNumber]': line, 'callDetails[externalNumber]': phone,
            'callDetails[disposition]': disposition, 'callDetails[billsec]': str(billsec), 'callDetails[waitsec]': '7',
            'callDetails[startTime]': str(start), 'callDetails[recordingStatus]': '1'}


class _FakeBinotelClient:
    def __init__(self, history):
        self.history = history
        self.record_requests = []

    def list_calls_by_internal_number(self, internal_number, start_ts, stop_ts, max_wait=None):
        return [row for row in self.history if row['internal_number'] == internal_number]

    def get_call_record_url(self, general_call_id, max_wait=None):
        self.record_requests.append(general_call_id)
        return 'https://records.test/%s.mp3' % general_call_id


class _FakeDialList:
    def __init__(self, client):
        self.client = client
        self.settings = {}

    def client_for_department(self, department_id):
        return self.client

    def user_setting(self, user_id):
        return self.settings.get(int(user_id))

    def save_user_setting(self, user_id, enabled, changed_by=None):
        self.settings[int(user_id)] = enabled


def test_binotel_calls_land_in_cards(world):
    """Звонок с линии рекрутера — касание в карточке с исходом, длительностью и записью; ручная отметка
    рядом по времени дописывается, а не дублируется; входящий — тоже; чужая линия и чужой номер — мимо."""
    service, clock = world['service'], world['clock']
    me = ctx_of(world, REC1)
    card = take_and_touch(world, REC1, '8 705 500 00 01')
    ext = '8' + card['phone'][2:]        # как Binotel пишет externalNumber: 8 + десять цифр
    with world['db']._get_cursor() as cur:
        cur.execute("INSERT INTO dial_list_line_members (user_id, department_id, internal_number) VALUES (%s, 367, '8501')", (REC1,))
    # Телефония: разговор 2 минуты — касание «дозвон», подстатус «Дозвон», запись доступна.
    assert service.on_binotel_call(_webhook('c-1', ext), matched=False)
    with world['db']._get_cursor() as cur:
        rows = queries.card_calls(cur, card['id'])
        assert len(rows) == 1 and rows[0]['result'] == 'answered' and rows[0]['billsec'] == 120
        assert rows[0]['recording'] == 'available' and rows[0]['direction'] == 'out' and rows[0]['recruiter_id'] == REC1
        touches = queries.card_touches(cur, card['id'])
        last = touches[-1]
        assert last['kind'] == 'call' and last['result'] == 'dial' and last['duration_sec'] == 120
        assert last['body'].startswith('Исходящий звонок · Дозвонились · 2:00') and last['call_id'] == rows[0]['id']
        fresh = queries.get_card(cur, card['id'])
        assert fresh['substage'] == 'dial' and fresh['no_answer_streak'] == 0
    # Тот же звонок второй раз (история после вебхука) — без дубля.
    assert service.on_binotel_call(_webhook('c-1', ext), matched=False)
    with world['db']._get_cursor() as cur:
        assert len(queries.card_calls(cur, card['id'])) == 1
        assert sum(1 for t in queries.card_touches(cur, card['id']) if t['kind'] == 'call') == 2   # первый — из take_and_touch
    # Звонок обзвона (matched) и звонок ещё идёт — не наши.
    assert service.on_binotel_call(_webhook('c-2', ext), matched=True) is None
    assert service.on_binotel_call(_webhook('c-3', ext, disposition='ONLINE'), matched=False) is None
    # Ручная отметка «недозвон» сразу после «Позвонить», потом вебхук того же звонка — одна строка.
    clock.now = NOW + timedelta(hours=1)
    manual = service.touch(me, card['id'], {'kind': 'call', 'result': 'no_answer', 'body': 'не берёт'})
    started = int((clock.now - timedelta(minutes=2)).replace(tzinfo=rules.ALMATY).timestamp())
    assert service.on_binotel_call(_webhook('c-4', ext, disposition='NOANSWER', billsec=0, start=started), matched=False)
    with world['db']._get_cursor() as cur:
        touches = [t for t in queries.card_touches(cur, card['id']) if t['kind'] == 'call']
        assert len(touches) == 3
        merged = touches[-1]
        assert merged['call_id'] and merged['result'] == 'no_answer' and 'не берёт' in merged['body']
        assert merged['body'].startswith('Исходящий звонок · Не поднял трубку')
        assert queries.get_card(cur, card['id'])['no_answer_streak'] == 1    # ручная отметка уже посчитала
    # Входящий от кандидата на линию рекрутера — тоже в карточку.
    assert service.on_binotel_call(_webhook('c-5', ext, call_type='0', billsec=30, start=1792052000), matched=False)
    with world['db']._get_cursor() as cur:
        incoming = [row for row in queries.card_calls(cur, card['id']) if row['direction'] == 'in']
        assert len(incoming) == 1 and incoming[0]['result'] == 'answered'
    # Чужая линия и неизвестный номер — мимо.
    assert service.on_binotel_call(_webhook('c-6', ext, line='8502'), matched=False) is None
    assert service.on_binotel_call(_webhook('c-7', '87055559999'), matched=False) is None
    # Добор истории по линии рекрутера — те же правила, новые звонки появляются, старые не дублируются.
    client = _FakeBinotelClient([
        {'general_call_id': 'c-1', 'call_type': 1, 'internal_number': '8501', 'external_number': ext,
         'disposition': 'ANSWER', 'billsec': 120, 'waitsec': 7, 'start_time': 1792000000},
        {'general_call_id': 'c-8', 'call_type': 1, 'internal_number': '8501', 'external_number': ext,
         'disposition': 'BUSY', 'billsec': 0, 'waitsec': 3, 'start_time': 1792053000},
        {'general_call_id': 'c-9', 'call_type': 1, 'internal_number': '8599', 'external_number': ext,
         'disposition': 'ANSWER', 'billsec': 50, 'waitsec': 3, 'start_time': 1792053000},
    ])
    fake_lines = _FakeDialList(client)
    service._dial_list = lambda: fake_lines
    assert service.sync_call_history() == 1
    assert fake_lines.settings == {REC1: False}      # посаженному раньше рекрутеру обзвон выключен (обычная учётка)
    with world['db']._get_cursor() as cur:
        rows = queries.card_calls(cur, card['id'])
        assert [row['general_call_id'] for row in rows] == ['c-1', 'c-4', 'c-5', 'c-8']
        assert rows[-1]['result'] == 'busy' and rows[-1]['source'] == 'history'
        state = queries.get_integration(cur, 'binotel')
        assert state['state'] == 'ok' and state['cursor'].get('synced_at')
    # Запись разговора — тому, кто видит карточку; для недозвона записи нет.
    answered = next(row for row in rows if row['general_call_id'] == 'c-1')
    link = service.recording_url(me, answered['id'])
    assert link['url'] == 'https://records.test/c-1.mp3' and link['billsec'] == 120 and client.record_requests == ['c-1']
    busy = next(row for row in rows if row['general_call_id'] == 'c-8')
    with pytest.raises(HiringError) as caught:
        service.recording_url(me, busy['id'])
    assert caught.value.code == 'HIRING_NO_RECORDING'
    with pytest.raises(HiringError) as caught:
        service.recording_url(ctx_of(world, REC2), answered['id'])
    assert caught.value.code == 'HIRING_NOT_FOUND'


def test_pending_call_waits_for_telephony(world):
    """«Позвонить» без исхода (владелец 30.10.2026: исход подтягивается сам, рекрутер дописывает
    недостающее): касание ждёт телефонию, вебхук дописывает исход, подстатус и серию недозвонов;
    без телефонии исход ставят руками; исход из телефонии руками не переписать."""
    service, clock = world['service'], world['clock']
    me = ctx_of(world, REC1)
    card = take_and_touch(world, REC1, '8 705 500 00 02')
    with world['db']._get_cursor() as cur:
        cur.execute("INSERT INTO dial_list_line_members (user_id, department_id, internal_number) VALUES (%s, 367, '8503')", (REC1,))
    clock.now = NOW + timedelta(hours=2)
    # «Позвонить» нажал руководитель из своей учётки, звонок уйдёт с линии рекрутера — слияние всё равно в это касание.
    before = service.touch(ctx_of(world, HR_HEAD), card['id'], {'kind': 'call'})
    assert before['substage'] == 'dial' and before['no_answer_streak'] == 0      # исхода ещё нет — ничего не решено
    with world['db']._get_cursor() as cur:
        pending = queries.card_touches(cur, card['id'])[-1]
        assert pending['kind'] == 'call' and pending['result'] is None and pending['call_id'] is None
    # Пока телефония молчит, рекрутер дописывает комментарий и следующий контакт.
    edited = service.edit_touch(me, card['id'], pending['id'], {'body': 'перезвонить вечером', 'next_contact_at': '2026-10-16T18:00'})
    assert edited['next_contact_at'] == datetime(2026, 10, 16, 18, 0)
    # Телефония: не поднял трубку — исход в то же касание, подстатус и серия как у ручной отметки.
    started = int((clock.now + timedelta(seconds=20)).replace(tzinfo=rules.ALMATY).timestamp())
    assert service.on_binotel_call(_webhook('p-1', '8' + card['phone'][2:], disposition='NOANSWER', billsec=0, line='8503', start=started), matched=False)
    with world['db']._get_cursor() as cur:
        filled = next(t for t in queries.card_touches(cur, card['id']) if t['id'] == pending['id'])
        assert filled['result'] == 'no_answer' and filled['call_id'] and 'перезвонить вечером' in filled['body']
        fresh = queries.get_card(cur, card['id'])
        assert fresh['substage'] == 'no_answer' and fresh['no_answer_streak'] == 1
    with pytest.raises(HiringError) as caught:
        service.edit_touch(me, card['id'], pending['id'], {'result': 'dial'})
    assert caught.value.code == 'HIRING_TOUCH_FROM_PBX'
    # Звонок мимо телефонии: исход ставят руками — подстатус и серия считаются.
    clock.now = NOW + timedelta(hours=3)
    service.touch(me, card['id'], {'kind': 'call'})
    with world['db']._get_cursor() as cur:
        manual = queries.card_touches(cur, card['id'])[-1]
    after = service.edit_touch(me, card['id'], manual['id'], {'result': 'no_answer'})
    assert after['substage'] == 'no_answer' and after['no_answer_streak'] == 2
    after = service.edit_touch(me, card['id'], manual['id'], {'result': 'dial'})
    assert after['substage'] == 'dial' and after['no_answer_streak'] == 0
    with pytest.raises(HiringError) as caught:
        service.edit_touch(me, card['id'], manual['id'], {'result': 'maybe'})
    assert caught.value.code == 'HIRING_BAD_CALL_RESULT'
    with pytest.raises(HiringError) as caught:
        service.edit_touch(ctx_of(world, REC2), card['id'], manual['id'], {'body': 'чужое'})
    assert caught.value.code == 'HIRING_NOT_FOUND'
    # Ожидание, мимо которого телефония уже завела свою запись (как было до правки слияния): джоба
    # переносит звонок в ожидание и убирает лишнюю запись; комментарий ожидания остаётся.
    clock.now = NOW + timedelta(hours=4)
    orphan = service.touch(me, card['id'], {'kind': 'call', 'body': 'ждал исход'})
    with world['db']._get_cursor() as cur:
        orphan_id = queries.card_touches(cur, card['id'])[-1]['id']
        stray_at = clock.now + timedelta(minutes=1)
        stray_call = {'general_call_id': 'p-9', 'internal_number': '8503', 'external_phone': card['phone'], 'direction': 'out',
                      'disposition': 'ANSWER', 'billsec': 50, 'waitsec': 3, 'started_at': stray_at}
        stray_call_id = queries.insert_call(cur, stray_call, card['id'], REC1, 367, 'answered', 'available', 'webhook', stray_at)
        stray_touch = queries.add_touch(cur, card['id'], 'call', 'dial', 'Исходящий звонок · Дозвонились · 0:50', REC1, 'Первый Рекрутер',
                                        stray_at, duration_sec=50, meta={'general_call_id': 'p-9'})
        queries.link_call_touch(cur, stray_call_id, stray_touch)
    clock.now = NOW + timedelta(hours=4, minutes=10)
    assert service.adopt_orphan_pending_calls() == 1
    with world['db']._get_cursor() as cur:
        touches = queries.card_touches(cur, card['id'])
        assert all(t['id'] != stray_touch for t in touches)
        adopted = next(t for t in touches if t['id'] == orphan_id)
        assert adopted['result'] == 'dial' and adopted['call_id'] == stray_call_id and adopted['duration_sec'] == 50
        assert adopted['body'] == 'Исходящий звонок · Дозвонились · 0:50\nждал исход' and adopted['meta'] == {'general_call_id': 'p-9'}
        assert queries.get_call(cur, stray_call_id)['touch_id'] == orphan_id
    assert service.adopt_orphan_pending_calls() == 0
    assert orphan['substage'] == 'dial'


# ─── Номер WhatsApp найма (сервис на шлюзе, hiring/whatsapp.py) ───────────────

WA_TS = 1792047600          # 2026-10-15 12:00 по Алматы — как NOW


def wa_event(message_id, phone='77055552233', **extra):
    base = {'type': 'message', 'id': message_id, 'chat': '%s@s.whatsapp.net' % phone, 'phone': phone,
            'from_me': False, 'ts': WA_TS, 'push_name': 'Айгерим', 'kind': 'text', 'text': 'Здравствуйте'}
    base.update(extra)
    return base


def test_whatsapp_first_message_becomes_response(world):
    service = world['service']
    ad = {'title': 'Напишите нам!', 'body': 'Требуются операторы', 'source_id': '120208', 'source_app': 'instagram',
          'ctwa_clid': 'abc'}
    result = service.wa_events({'events': [wa_event('m1', text='Хочу работать', ad=ad)]})
    assert result == {'accepted': 1, 'outcomes': {'created': 1}}
    with world['db']._get_cursor() as cur:
        card = queries.open_card_by_phone(cur, '+77055552233')
        assert card['stage'] == 'responses' and card['full_name'] == 'Айгерим' and card['received_at'] == NOW
        assert card['campaign'] == 'Instagram · объявление 120208 · Требуются операторы'
        assert card['comment'] == 'WhatsApp: «Хочу работать»'
        # Ссылка на площадку — без телефона: её видят и удалённые рекрутеры, которым телефон пула скрыт.
        assert card['platform_ref'] == 'wa:m1'
        # Сообщение по рекламе — источник «Таргет» (владелец 20.11.2026: каналы слиты с источниками).
        assert queries.get_source(cur, card['source_id'])['code'] == 'target'
        chat = queries.wa_get_chat(cur, '+77055552233')
        assert chat['card_id'] == card['id'] and chat['messages'] == 1
        cur.execute("SELECT user_id FROM hiring_notifications WHERE kind = 'new_response' AND card_id = %s ORDER BY user_id",
                    (card['id'],))
        assert [row[0] for row in cur.fetchall()] == [REC1, REC2, REMOTE]
        assert queries.get_integration(cur, 'whatsapp')['received_total'] == 1
    # Дальше чат открытой карточки — только переписка: ни отклика, ни уведомлений. Ответ с телефона
    # (from_me) имя кандидата не перетирает; пока не выбран «Отвечает с телефона», в работу не берёт.
    # Повтор доставки — тот же «m1» — не дублируется.
    again = service.wa_events({'events': [wa_event('m2', text='Есть вакансия?'),
                                          wa_event('m3', from_me=True, push_name='Найм', text='Да, есть', ts=WA_TS + 120),
                                          wa_event('m1', text='Хочу работать')]})
    assert again['outcomes'] == {'stored': 2, 'duplicate': 1}
    with world['db']._get_cursor() as cur:
        assert queries.card_touches(cur, card['id']) == []
        cur.execute("SELECT COUNT(*) FROM hiring_notifications WHERE card_id = %s", (card['id'],))
        assert cur.fetchone()[0] == 3
        chat = queries.wa_get_chat(cur, '+77055552233')
        assert chat['messages'] == 3 and chat['push_name'] == 'Айгерим'
        assert queries.get_integration(cur, 'whatsapp')['received_total'] == 1
    thread = service.card_whatsapp(ctx_of(world, HR_HEAD), card['id'])
    assert [m['wa_id'] for m in thread['messages']] == ['m1', 'm2', 'm3']
    assert [m['from_me'] for m in thread['messages']] == [False, False, True]
    assert thread['messages'][0]['ad']['ctwa_clid'] == 'abc'
    assert thread['messages'][0]['ad_label'] == 'Instagram · объявление 120208 · Требуются операторы'
    assert 'ad_label' not in thread['messages'][1]


def test_whatsapp_phone_reply_takes_card_into_work(world):
    """Владелец 09.11.2026: отклики WhatsApp висели в «Откликах», хотя рекрутер уже переписывался с
    телефона. Первый ответ с телефона берёт карточку в работу к выбранному «Отвечает с телефона»,
    каждый день переписки — касание WhatsApp; автоответ WhatsApp Business не считается."""
    service = world['service']
    lead = ctx_of(world, HR_HEAD)
    service.wa_events({'events': [wa_event('a1', text='Здравствуйте, по вакансии')]})
    # Автоответ (через 5 с после кандидата) и ответ человека, пока отвечающий не выбран, — карточка в пуле.
    assert service.wa_events({'events': [wa_event('a2', from_me=True, ts=WA_TS + 5, text='Спасибо! Ответим скоро')]}) \
        == {'accepted': 1, 'outcomes': {'auto_reply': 1}}
    assert service.wa_events({'events': [wa_event('a3', from_me=True, ts=WA_TS + 300, text='Добрый день! Удобно созвониться?')]}) \
        == {'accepted': 1, 'outcomes': {'stored': 1}}
    with world['db']._get_cursor() as cur:
        card = queries.open_card_by_phone(cur, '+77055552233')
    assert card['stage'] == 'responses' and card['recruiter_id'] is None
    # Отвечающего выбирает руководитель — рекрутер и посторонний не могут, чужого выбрать нельзя.
    with pytest.raises(HiringError) as forbidden:
        service.wa_settings(ctx_of(world, REC1), {'phone_recruiter_id': REC1})
    assert forbidden.value.status == 403
    with pytest.raises(HiringError) as stranger:
        service.wa_settings(lead, {'phone_recruiter_id': STRANGER})
    assert stranger.value.code == 'HIRING_BAD_RECRUITER'
    options = {row['id'] for row in service.wa_status(lead)['recruiter_options']}
    assert {REC1, REC2, REMOTE, LEAD_GRANT, HR_HEAD} <= options and STRANGER not in options and SUPER not in options
    # Выбор применяется к уже идущей переписке: карточка уходит в работу со временем первого ответа
    # человека (a3), автоответ a2 пропущен.
    shown = service.wa_settings(lead, {'phone_recruiter_id': str(REC1)})
    assert shown['applied'] == 1 and shown['phone_recruiter_id'] == REC1
    reply_at = NOW + timedelta(minutes=5)
    with world['db']._get_cursor() as cur:
        card = queries.get_card(cur, card['id'])
        assert (card['stage'], card['substage'], card['recruiter_id']) == ('in_work', 'whatsapp', REC1)
        assert card['taken_at'] == reply_at and card['last_touch_at'] == reply_at and card['candidate_no']
        touches = queries.card_touches(cur, card['id'])
        assert [(t['kind'], t['author_id'], t['at'], t['meta']['source'], t['meta']['wa_id']) for t in touches] \
            == [('whatsapp', REC1, reply_at, 'wa_phone', 'a3')]
        assert touches[0]['body'] == 'Ответ с телефона найма: «Добрый день! Удобно созвониться?»'
        assistant = queries.card_assignments(cur, card['id'])
        assert [(a['recruiter_id'], a['reason'], a['comment']) for a in assistant] == [(REC1, 'take', 'Ответ с телефона найма')]
        assert [s['stage'] for s in queries.card_stages(cur, card['id'])] == ['responses', 'in_work']
    # Повторный выбор того же — ничего не задваивает.
    assert service.wa_settings(lead, {'phone_recruiter_id': REC1})['applied'] == 0
    # Ещё ответ в тот же день — касания нет (одно в день); на следующий день — новое.
    assert service.wa_events({'events': [wa_event('a4', from_me=True, ts=WA_TS + 3600, text='Жду звонка')]})['outcomes'] == {'stored': 1}
    assert service.wa_events({'events': [wa_event('a5', from_me=True, ts=WA_TS + 86400, text='Вы придёте?')]})['outcomes'] == {'touched': 1}
    with world['db']._get_cursor() as cur:
        assert [t['meta']['wa_id'] for t in queries.card_touches(cur, card['id'])] == ['a3', 'a5']
        assert queries.get_card(cur, card['id'])['last_touch_at'] == NOW + timedelta(days=1)
    # Новый чат при выбранном отвечающем — первый ответ берёт в работу сразу.
    service.wa_events({'events': [wa_event('b1', phone='77055554455', text='Добрый вечер')]})
    assert service.wa_events({'events': [wa_event('b2', phone='77055554455', from_me=True, ts=WA_TS + 60, text='Здравствуйте!')]}) \
        == {'accepted': 1, 'outcomes': {'taken': 1}}
    # Карточку другого рекрутера ответ с телефона не перебирает — касание пишется за закреплённым.
    outcome, other = add_response(world, REC2, '8 705 555 66 77', full_name='Сидоров')
    other = service.take(ctx_of(world, REC2), other['id'])
    service.wa_events({'events': [wa_event('c1', phone='77055556677', ts=WA_TS + 7200)]})
    assert service.wa_events({'events': [wa_event('c2', phone='77055556677', from_me=True, ts=WA_TS + 7400)]})['outcomes'] \
        == {'touched': 1}
    with world['db']._get_cursor() as cur:
        card = queries.get_card(cur, other['id'])
        assert card['recruiter_id'] == REC2
        assert [(t['kind'], t['author_id']) for t in queries.card_touches(cur, other['id']) if t['kind'] == 'whatsapp'] \
            == [('whatsapp', REC2)]
        # Завершённая карточка не трогается.
        cur.execute("UPDATE hiring_cards SET is_closed = TRUE, closed_at = %s WHERE id = %s", (NOW, other['id']))
    assert service.wa_events({'events': [wa_event('c3', phone='77055556677', from_me=True, ts=WA_TS + 90000)]})['outcomes'] \
        == {'stored': 1}
    # Напоминание с телефона ушло раньше, чем человек написал (переписка до подключения номера), —
    # карточка берётся в работу первым ответом ПОСЛЕ отклика, а не задним числом раньше него.
    service.wa_settings(lead, {'phone_recruiter_id': None})
    service.wa_events({'events': [wa_event('e1', phone='77055559900', from_me=True, ts=WA_TS - 3600, text='Напоминаю про обучение')]})
    service.wa_events({'events': [wa_event('e2', phone='77055559900', text='Да, приду')]})
    service.wa_events({'events': [wa_event('e3', phone='77055559900', from_me=True, ts=WA_TS + 600, text='Ждём')]})
    assert service.wa_settings(lead, {'phone_recruiter_id': REC1})['applied'] == 1
    with world['db']._get_cursor() as cur:
        late = queries.open_card_by_phone(cur, '+77055559900')
        assert late['taken_at'] == NOW + timedelta(minutes=10)
        assert [t['meta']['wa_id'] for t in queries.card_touches(cur, late['id']) if t['kind'] == 'whatsapp'] == ['e3']
    # Сняли отвечающего — новые ответы карточки из пула не берут.
    service.wa_settings(lead, {'phone_recruiter_id': None})
    service.wa_events({'events': [wa_event('d1', phone='77055557788')]})
    assert service.wa_events({'events': [wa_event('d2', phone='77055557788', from_me=True, ts=WA_TS + 60)]})['outcomes'] \
        == {'stored': 1}


def test_whatsapp_our_message_lets_card_leave_in_work(world):
    """Владелец 09.11.2026: переписку WhatsApp мы видим сами — если с нашей стороны есть хотя бы одно
    сообщение человеку, переход из «В работе» не требует «Позвонить» или «Написать в WhatsApp».
    Автоответ WhatsApp Business, удалённое у всех и переписка до отклика — не в счёт; после повторной
    активации — только новое сообщение, как и остальные касания."""
    service, clock = world['service'], world['clock']
    me, lead = ctx_of(world, REC1), ctx_of(world, LEAD_GRANT)
    office = {'office_visit_at': '2026-10-16T10:00'}
    # Карточка не из WhatsApp, чат рекрутер начинает сам: чат к карточке не привязан, касаний не пишет.
    service.wa_events({'events': [wa_event('s0', phone='77055551899', from_me=True, ts=WA_TS - 3600, text='Помните нас?')]})
    _outcome, card = add_response(world, REC1, '8 705 555 18 99')
    card = service.take(me, card['id'])
    with pytest.raises(HiringError) as caught:          # сообщение раньше отклика — не связь по этой карточке
        service.move(me, card['id'], 'invited_office', office)
    assert caught.value.code == 'HIRING_NO_CONTACT'
    service.wa_events({'events': [wa_event('s1', phone='77055551899', from_me=True, ts=WA_TS + 600, text='Здравствуйте! По вакансии')]})
    card = service.move(me, card['id'], 'invited_office', office)
    assert card['stage'] == 'invited_office'
    with world['db']._get_cursor() as cur:
        assert [t['kind'] for t in queries.card_touches(cur, card['id'])] == []

    # Отклик WhatsApp: рекрутер ответил с телефона, пока карточка ждала в пуле («Отвечает с телефона» не
    # выбран), в работу взял позже — ответ всё равно засчитан. У соседа был только автоответ — нет.
    service.wa_events({'events': [wa_event('t1', phone='77055551011', text='Хочу работать'),
                                  wa_event('t2', phone='77055551011', from_me=True, ts=WA_TS + 5, text='Спасибо за обращение!'),
                                  wa_event('t3', phone='77055551011', from_me=True, ts=WA_TS + 300, text='Добрый день! Удобно созвониться?'),
                                  wa_event('u1', phone='77055551022', text='Хочу работать'),
                                  wa_event('u2', phone='77055551022', from_me=True, ts=WA_TS + 5, text='Спасибо за обращение!')]})
    clock.now = NOW + timedelta(hours=1)
    with world['db']._get_cursor() as cur:
        answered = queries.open_card_by_phone(cur, '+77055551011')
        silent = queries.open_card_by_phone(cur, '+77055551022')
    service.take(me, answered['id'])
    service.take(me, silent['id'])
    with world['db']._get_cursor() as cur:
        assert queries.card_touches(cur, answered['id']) == []
    assert service.move(me, answered['id'], 'invited_office', office)['stage'] == 'invited_office'
    with pytest.raises(HiringError) as caught:
        service.move(me, silent['id'], 'invited_office', office)
    assert caught.value.code == 'HIRING_NO_CONTACT'
    # Сообщение, удалённое у всех, — как не отправленное.
    _outcome, gone = add_response(world, REC1, '8 705 555 10 44')
    service.take(me, gone['id'])
    service.wa_events({'events': [wa_event('w1', phone='77055551044', from_me=True, ts=WA_TS + 7200, text='Ошиблась чатом'),
                                  wa_event('w2', phone='77055551044', from_me=True, ts=WA_TS + 7210, revoke_of='w1')]})
    with pytest.raises(HiringError) as caught:
        service.move(me, gone['id'], 'invited_office', office)
    assert caught.value.code == 'HIRING_NO_CONTACT'

    # Повторная активация: прежняя переписка не в счёт, нужна новая связь.
    with world['db']._get_cursor() as cur:
        no_contact = queries.reason_by_name(cur, 'refusal_candidate', rules.REASON_NO_CONTACT)
    _outcome, back = add_response(world, REC1, '8 705 555 10 33')
    service.wa_events({'events': [wa_event('v1', phone='77055551033', from_me=True, ts=WA_TS + 3700, text='Здравствуйте!')]})
    service.take(me, back['id'])
    service.move(me, back['id'], 'refused', {'initiator': 'candidate', 'reason_id': no_contact['id']})
    clock.now = NOW + timedelta(days=1)
    back = service.move(lead, back['id'], 'in_work', {'reactivate': True, 'recruiter_id': REC1})
    with pytest.raises(HiringError) as caught:
        service.move(me, back['id'], 'invited_office', office)
    assert caught.value.code == 'HIRING_NO_CONTACT'
    service.wa_events({'events': [wa_event('v2', phone='77055551033', from_me=True, ts=WA_TS + 86400 + 600, text='Вы ещё ищете работу?')]})
    assert service.move(me, back['id'], 'invited_office', office)['stage'] == 'invited_office'
    # Отказ — без обязательной связи (владелец 24.11.2026), причина и инициатор обязательны: взял и сразу отказал.
    _outcome, quick = add_response(world, REC1, '8 705 555 10 34')
    service.take(me, quick['id'])
    with pytest.raises(HiringError) as caught:
        service.move(me, quick['id'], 'refused', {'initiator': 'candidate'})
    assert caught.value.code == 'HIRING_NEED_REASON'
    refused = service.move(me, quick['id'], 'refused', {'initiator': 'candidate', 'reason_id': no_contact['id']})
    assert refused['stage'] == 'refused' and refused['close_reason_id'] == no_contact['id']


def test_whatsapp_reply_clears_no_answer_and_pool_return_needs_new_contact(world):
    """Владелец 09.11.2026: «Недозвон / не ответил» — кандидат не ответил ни на звонок, ни на сообщение в WhatsApp.
    Ответ кандидата в WhatsApp статус снимает (и в плитке «Отчётов» его больше нет), наше сообщение — нет. После
    возврата в пул переписка прошлого закрепления новому рекрутеру связью не засчитывается; второй номер WhatsApp
    карточки — засчитывается."""
    service, clock = world['service'], world['clock']
    me, other, lead = ctx_of(world, REC1), ctx_of(world, REC2), ctx_of(world, LEAD_GRANT)
    office = {'office_visit_at': '2026-10-20T10:00'}
    filters = reports.parse_filters({'month': '2026-10'})

    # Карточка не из WhatsApp: недозвон, потом кандидат пишет на номер найма (чат ещё не привязан — путь повторного отклика).
    _outcome, card = add_response(world, REC1, '8 705 555 20 01')
    service.take(me, card['id'])
    clock.now = NOW + timedelta(minutes=5)
    card = service.touch(me, card['id'], {'kind': 'call', 'result': 'no_answer'})
    assert (card['substage'], card['no_answer_streak']) == ('no_answer', 1)
    # Сообщение, написанное ДО нашего звонка (шлюз дослал после простоя), — не ответ на звонок.
    service.wa_events({'events': [wa_event('n1', phone='77055552001', ts=WA_TS + 60, text='Позвоните мне')]})
    with world['db']._get_cursor() as cur:
        assert queries.get_card(cur, card['id'])['substage'] == 'no_answer'
        assert reports.card_ids_for(cur, filters, 'total:no_answer') == [card['id']]
    service.wa_events({'events': [wa_event('n2', phone='77055552001', ts=WA_TS + 600, text='Я на работе, пишите сюда')]})
    with world['db']._get_cursor() as cur:
        fresh = queries.get_card(cur, card['id'])
        assert (fresh['substage'], fresh['no_answer_streak']) == ('whatsapp', 0)
        assert reports.card_ids_for(cur, filters, 'total:no_answer') == []
    # Снова недозвон, и мы пишем сами с телефона найма — статус остаётся, пока кандидат молчит.
    clock.now = NOW + timedelta(minutes=20)
    service.touch(me, card['id'], {'kind': 'call', 'result': 'no_answer'})
    service.wa_events({'events': [wa_event('n3', phone='77055552001', from_me=True, ts=WA_TS + 1800, text='Перезвоните, пожалуйста')]})
    with world['db']._get_cursor() as cur:
        assert queries.get_card(cur, card['id'])['substage'] == 'no_answer'
        assert reports.card_ids_for(cur, filters, 'total:no_answer') == [card['id']]

    # Возврат в пул: переписка прошлого закрепления новому рекрутеру не засчитывается — как и чужие звонки.
    _outcome, back = add_response(world, REC1, '8 705 555 20 02')
    service.take(me, back['id'])
    service.wa_events({'events': [wa_event('p1', phone='77055552002', from_me=True, ts=WA_TS + 3600, text='Здравствуйте!')]})
    clock.now = NOW + timedelta(days=2)
    service.reassign(lead, back['id'], None, 'Рекрутер в отпуске')
    service.take(other, back['id'])
    with pytest.raises(HiringError) as caught:
        service.move(other, back['id'], 'invited_office', office)
    assert caught.value.code == 'HIRING_NO_CONTACT'
    service.wa_events({'events': [wa_event('p2', phone='77055552002', from_me=True, ts=WA_TS + 2 * 86400 + 600,
                                           text='Добрый день! Вы ещё ищете работу?')]})
    assert service.move(other, back['id'], 'invited_office', office)['stage'] == 'invited_office'

    # Второй номер WhatsApp карточки: наше сообщение только в его чате — тоже связь.
    _outcome, twin = add_response(world, REC1, '8 705 555 20 03')
    service.take(me, twin['id'])
    service.edit_card(me, twin['id'], {'whatsapp': '8 705 555 20 04'})
    with pytest.raises(HiringError) as caught:
        service.move(me, twin['id'], 'invited_office', office)
    assert caught.value.code == 'HIRING_NO_CONTACT'
    service.wa_events({'events': [wa_event('t1', phone='77055552004', from_me=True, ts=WA_TS + 2 * 86400 + 900, text='Пишу сюда, как просили')]})
    assert service.move(me, twin['id'], 'invited_office', office)['stage'] == 'invited_office'


class FakeStorage:
    def __init__(self):
        self.files, self.deleted, self.signed = {}, [], []

    def available(self):
        return True

    def upload(self, path, data, ctype):
        self.files[path] = (data, ctype)

    def download(self, path):
        return self.files[path][0]

    def delete(self, path):
        self.deleted.append(path)
        self.files.pop(path, None)

    def sign(self, path, ctype, disposition):
        self.signed.append((path, ctype, disposition))
        return 'https://storage.test/' + path


class VoiceRetry(Exception):
    kind = 'retry'


def media_world(world, results):
    """Сервис с бакетом и распознаванием-подделками; фоновая работа — сразу, в том же потоке."""
    storage, heard = FakeStorage(), []

    def transcriber(raw, ctype):
        heard.append((raw, ctype))
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    service = HiringService(cursor_factory=world['db']._get_cursor, now=world['clock'], storage=storage,
                            transcriber=transcriber, spawn=lambda target, *args: target(*args))
    return service, storage, heard


def test_whatsapp_media_files_and_transcripts(world):
    """Владелец 09.11.2026: файлы и голосовые кандидатов видны в карточке. Шлюз качает файл следом за
    сообщением: в бакет, голосовое — в расшифровку; удалённое у всех — стирается и из бакета."""
    ready = {'status': 'ready', 'text': 'Здравствуйте, я по вакансии', 'language': 'ru', 'model': 'gemini-3.8-flash',
             'cost': 0.0012, 'usage': {'big': 'blob'}, 'error': None}
    service, storage, heard = media_world(world, [ready])
    voice = {'mime': 'audio/ogg; codecs=opus', 'size': 4096, 'seconds': 7, 'fetch': True}
    service.wa_events({'events': [wa_event('v1', kind='voice', text='', media=voice)]})
    with world['db']._get_cursor() as cur:
        card = queries.open_card_by_phone(cur, '+77055552233')
    lead = ctx_of(world, HR_HEAD)
    assert service.card_whatsapp(lead, card['id'])['messages'][0]['media']['state'] == 'loading'
    # Файл пришёл: лёг в бакет, голосовое расшифровано (поток — сразу), в ленте — ссылка и текст.
    assert service.wa_media('v1', b'OggS-voice') == {'stored': True}
    (path, (data, ctype)), = storage.files.items()
    assert path.startswith('hiring/whatsapp/2026/10/') and path.endswith('.ogg') and data == b'OggS-voice' and ctype == 'audio/ogg'
    assert heard == [(b'OggS-voice', 'audio/ogg')]
    media = service.card_whatsapp(lead, card['id'])['messages'][0]['media']
    assert media['state'] == 'stored' and media['url'] == 'https://storage.test/' + path and media['inline'] is True
    assert media['transcript'] == {'status': 'ready', 'text': 'Здравствуйте, я по вакансии'} and 'object' not in media
    with world['db']._get_cursor() as cur:
        stored = queries.wa_messages_by_id(cur, 'v1')[0]['media']
    assert stored['transcript']['model'] == 'gemini-3.8-flash' and 'usage' not in stored['transcript']
    # Повтор файла — второй копии нет; чужой id, пустой и слишком большой файл — отказ.
    assert service.wa_media('v1', b'OggS-voice') == {'stored': False, 'reason': 'already'} and len(storage.files) == 1
    for wa_id, data, status in (('nope', b'x', 404), ('../x', b'x', 400), ('v1', b'', 400),
                                ('v1', b'x' * (wa_media.MAX_BYTES + 1), 413)):
        with pytest.raises(HiringError) as refused:
            service.wa_media(wa_id, data)
        assert refused.value.status == status
    with pytest.raises(HiringError) as no_storage:
        world['service'].wa_media('v1', b'x')
    assert no_storage.value.status == 503
    # Документ — скачиванием со своим именем; файл, которого у WhatsApp нет, — «не сохранился».
    service.wa_events({'events': [
        wa_event('d1', kind='document', text='резюме', ts=WA_TS + 60,
                 media={'mime': 'application/pdf', 'size': 2048, 'file_name': 'Резюме.pdf', 'fetch': True}),
        wa_event('p1', kind='image', text='', ts=WA_TS + 120, media={'mime': 'image/jpeg', 'size': 900, 'fetch': True}),
        wa_event('big', kind='video', text='', ts=WA_TS + 180, media={'mime': 'video/mp4', 'size': wa_media.MAX_BYTES + 5}),
        wa_event('old', kind='image', text='', ts=WA_TS + 240, media={'mime': 'image/jpeg', 'size': 900}),
    ]})
    assert service.wa_media('d1', b'%PDF-1.7') == {'stored': True}
    assert service.wa_events({'events': [{'type': 'media_failed', 'id': 'p1', 'reason': 'gone'}]})['outcomes'] == {'media_failed': 1}
    thread = {m['wa_id']: m['media'] for m in service.card_whatsapp(lead, card['id'])['messages']}
    assert thread['d1']['state'] == 'stored' and thread['d1']['file_name'] == 'Резюме.pdf' and thread['d1']['inline'] is False
    assert any(sign[1] == 'application/pdf' and sign[2].startswith('attachment; filename="') for sign in storage.signed)
    assert thread['p1'] == {'mime': 'image/jpeg', 'size': 900, 'state': 'failed', 'reason': 'файла у WhatsApp уже нет'}
    # Старое сообщение без метки шлюза — его файл шлюз попросит у телефона заново: тоже «загружается…».
    assert thread['big']['state'] == 'too_large' and thread['old']['state'] == 'loading'
    # Кандидат удалил голосовое у всех — исчезает и из бакета; файл, пришедший после удаления, не кладётся.
    assert service.wa_events({'events': [wa_event('v2', revoke_of='v1')]})['outcomes'] == {'revoked': 1}
    assert storage.deleted == [path] and path not in storage.files
    assert service.wa_media('v1', b'OggS-voice') == {'stored': False, 'reason': 'skipped'}


def test_whatsapp_transcript_retries_then_gives_up(world):
    service, storage, heard = media_world(world, [VoiceRetry('Vertex не ответил за 50 с'), VoiceRetry('ещё раз'),
                                                  VoiceRetry('и ещё')])
    clock = world['clock']
    service.wa_events({'events': [wa_event('w1', kind='voice', text='', media={'mime': 'audio/ogg', 'size': 10, 'fetch': True})]})
    assert service.wa_media('w1', b'OggS') == {'stored': True}
    with world['db']._get_cursor() as cur:
        transcript = queries.wa_messages_by_id(cur, 'w1')[0]['media']['transcript']
    assert transcript['status'] == 'pending' and transcript['attempts'] == 1 and 'не ответил' in transcript['error']
    # Сторож раз в минуту берёт голосовые, чья пауза прошла; после трёх попыток — «failed», без повторов.
    service.wa_watchdog()
    assert len(heard) == 1
    clock.now = NOW + timedelta(minutes=3)
    service.wa_watchdog()
    clock.now = NOW + timedelta(minutes=6)
    service.wa_watchdog()
    with world['db']._get_cursor() as cur:
        transcript = queries.wa_messages_by_id(cur, 'w1')[0]['media']['transcript']
    assert len(heard) == 3 and transcript['status'] == 'failed' and transcript['attempts'] == 3
    clock.now = NOW + timedelta(minutes=30)
    service.wa_watchdog()
    assert len(heard) == 3


def test_whatsapp_old_files_requested_from_phone(world, monkeypatch):
    """Владелец 10.11.2026: «фото отображается просто как фото, и непонятно, как его посмотреть». Файлы
    сообщений до 09.11.2026 шлюз не качал: портал отдаёт их шлюзу в ответе на опрос, шлюз просит телефон
    прислать сообщение заново, файл приходит обычным путём. Три просьбы без ответа — «не сохранился»."""
    service, storage, _heard = media_world(world, [])
    clock = world['clock']
    lid = '205981234567890'
    in_lid = {'chat': lid + '@lid', 'lid': lid}
    # Файл «загружается» дольше суток — очередь шлюза потерялась: его тоже просим у телефона.
    service.wa_events({'events': [wa_event('stale', kind='image', text='', media={'mime': 'image/jpeg', 'size': 50, 'fetch': True},
                                           **in_lid)]})
    clock.now = NOW + timedelta(hours=25)
    ts = WA_TS + 25 * 3600
    service.wa_events({'events': [
        wa_event('old1', kind='image', text='Я увидел вакансию', ts=ts - 300, media={'mime': 'image/jpeg', 'size': 900}, **in_lid),
        wa_event('old2', kind='voice', text='', ts=ts - 200, from_me=True, media={'mime': 'audio/ogg', 'size': 900}, **in_lid),
        wa_event('fresh', kind='image', text='', ts=ts - 100, media={'mime': 'image/jpeg', 'size': 900, 'fetch': True}, **in_lid),
        wa_event('huge', kind='video', text='', ts=ts - 90, media={'mime': 'video/mp4', 'size': wa_media.MAX_BYTES + 1}, **in_lid),
        wa_event('gone', kind='image', text='', ts=ts - 80, media={'mime': 'image/jpeg', 'size': 900}, **in_lid),
        wa_event('note', text='Ещё актуально?', ts=ts - 70, **in_lid),
        wa_event('pin', kind='sticker', text='', ts=ts - 60, **in_lid),
    ]})
    service.wa_events({'events': [wa_event('gone-x', revoke_of='gone', ts=ts - 50, **in_lid)]})
    with world['db']._get_cursor() as cur:
        card = queries.open_card_by_phone(cur, '+77055552233')
    lead = ctx_of(world, HR_HEAD)

    def thread():
        return {m['wa_id']: m.get('media') for m in service.card_whatsapp(lead, card['id'])['messages']}

    def poll(**extra):
        return service.wa_poll(dict({'state': 'connected', 'detail': {'paired': True}, 'features': ['resend']}, **extra))

    # Старый сервис (без features) и сервис не на связи просьб не получают — попытки не тратятся.
    assert 'resend' not in poll(features=None)
    assert 'resend' not in poll(state='connecting')
    # Сначала свежие, по две за опрос; своё сообщение — с from_me (ключ запроса — «отправлено мной»).
    # Первые просьбы — прислать само сообщение заново (проверено на проде 10.11.2026), без истории.
    assert poll()['resend'] == [{'id': 'old2', 'chat': lid + '@lid', 'from_me': True},
                                {'id': 'old1', 'chat': lid + '@lid', 'from_me': False}]
    assert poll()['resend'] == [{'id': 'stale', 'chat': lid + '@lid', 'from_me': False}]
    assert 'resend' not in poll()                                    # пауза до следующей просьбы
    assert thread()['old1'] == {'mime': 'image/jpeg', 'size': 900, 'state': 'loading'}
    # Телефон прислал old1 заново: событие — дубль (второй строки нет), файл — обычным путём.
    again = wa_event('old1', kind='image', text='Я увидел вакансию', ts=ts - 300,
                     media={'mime': 'image/jpeg', 'size': 900, 'fetch': True}, **in_lid)
    assert service.wa_events({'events': [again]})['outcomes'] == {'duplicate': 1}
    assert service.wa_media('old1', b'\xff\xd8jpeg') == {'stored': True} and len(storage.files) == 1
    # Через полчаса без ответа — вторая просьба; с третьей — история чата до следующего сообщения того же
    # чата (запасной путь); последняя — другим видом чата (номером).
    clock.now += timedelta(minutes=31)
    assert poll()['resend'] == [{'id': 'old2', 'chat': lid + '@lid', 'from_me': True},
                                {'id': 'stale', 'chat': lid + '@lid', 'from_me': False}]
    clock.now += timedelta(minutes=31)
    assert poll()['resend'] == [
        {'id': 'old2', 'chat': lid + '@lid', 'from_me': True, 'anchor': {'id': 'fresh', 'from_me': False, 'ts': ts - 100}},
        {'id': 'stale', 'chat': lid + '@lid', 'from_me': False, 'anchor': {'id': 'old1', 'from_me': False, 'ts': ts - 300}}]
    clock.now += timedelta(minutes=31)
    assert [(item['id'], item['chat'], 'anchor' in item) for item in poll()['resend']] == [
        ('old2', '77055552233@s.whatsapp.net', True), ('stale', '77055552233@s.whatsapp.net', True)]
    # Четыре просьбы без ответа — «не сохранился (телефон не прислал файл)», больше не просим.
    clock.now += timedelta(minutes=31)
    assert 'resend' not in poll()
    files = thread()
    assert files['old1']['state'] == 'stored' and files['old1']['url'].startswith('https://storage.test/hiring/whatsapp/')
    assert files['old2'] == {'mime': 'audio/ogg', 'size': 900, 'state': 'failed', 'reason': 'телефон не прислал файл'}
    assert files['stale']['state'] == 'failed' and files['fresh']['state'] == 'loading'
    assert files['huge']['state'] == 'too_large' and files['pin'] == {'state': 'none'}
    # Сбой выборки не роняет опрос: состояние и команды сервиса важнее докачки файлов.
    monkeypatch.setattr(queries, 'wa_media_resend_due', lambda *args: (_ for _ in ()).throw(RuntimeError('сбой')))
    assert poll() == {'command': None, 'next_poll_sec': 10}


def test_whatsapp_repeat_closed_and_employee(world):
    service = world['service']
    outcome, card = add_response(world, REC1, '8 705 555 33 44', full_name='Петров')
    card = service.take(ctx_of(world, REC1), card['id'])
    # Открытая карточка с тем же телефоном из другого источника — повторный отклик один раз на чат.
    assert service.wa_events({'events': [wa_event('r1', phone='77055553344')]})['outcomes'] == {'repeat': 1}
    assert service.wa_events({'events': [wa_event('r2', phone='77055553344')]})['outcomes'] == {'stored': 1}
    with world['db']._get_cursor() as cur:
        repeats = [t for t in queries.card_touches(cur, card['id']) if t['kind'] == rules.TOUCH_REPEAT]
        assert len(repeats) == 1 and 'WhatsApp' in repeats[0]['body']
        cur.execute("SELECT COUNT(*) FROM hiring_notifications WHERE kind = 'repeat_response' AND user_id = %s", (REC1,))
        assert cur.fetchone()[0] == 1
        assert queries.wa_get_chat(cur, '+77055553344')['card_id'] == card['id']
        # Карточку закрыли (отказ). Кандидат пишет снова в течение 72 часов — новой карточки «повторно» нет (владелец
        # 23.11.2026: «чтобы не было повтора… только если кандидат обратно напишет через 72 ч»): сообщение — в чате
        # закрытой карточки и ждёт ответа.
        cur.execute("UPDATE hiring_cards SET stage = 'refused', is_closed = TRUE, closed_at = %s WHERE id = %s", (NOW, card['id']))
    assert service.wa_events({'events': [wa_event('r3', phone='77055553344', ts=WA_TS + 120)]})['outcomes'] == {'closed_recent': 1}
    assert service.wa_events({'events': [wa_event('r4', phone='77055553344', ts=WA_TS + 72 * 3600 - 1)]})['outcomes'] == {'closed_recent': 1}
    with world['db']._get_cursor() as cur:
        assert queries.open_card_by_phone(cur, '+77055553344') is None
        chat = queries.wa_get_chat(cur, '+77055553344')
        assert chat['card_id'] == card['id'] and chat['waiting'] == 4      # r1–r4: ответа ещё не было
        cur.execute("SELECT COUNT(*) FROM hiring_cards WHERE phone = '+77055553344'")
        assert cur.fetchone()[0] == 1
    # Через 72 часа после закрытия и позже — новая карточка с пометкой «повторное», чат переходит к ней.
    assert service.wa_events({'events': [wa_event('r5', phone='77055553344', ts=WA_TS + 72 * 3600)]})['outcomes'] == {'created': 1}
    with world['db']._get_cursor() as cur:
        fresh = queries.open_card_by_phone(cur, '+77055553344')
        assert fresh['repeat_of_card_id'] == card['id'] and queries.wa_get_chat(cur, '+77055553344')['card_id'] == fresh['id']
    # Телефон действующего сотрудника — не отклик; переписка всё равно хранится.
    assert service.wa_events({'events': [wa_event('e1', phone='77779998877')]})['outcomes'] == {'employee': 1}
    with world['db']._get_cursor() as cur:
        assert queries.open_card_by_phone(cur, '+77779998877') is None
        assert queries.wa_get_chat(cur, '+77779998877')['card_id'] is None


def test_whatsapp_within_72h_of_closing_no_repeat_card(world):
    """Карточка пришла не из WhatsApp (руками, hh) и закрыта отказом; кандидат впервые пишет на номер найма через час —
    чат привязывается к закрытой карточке, новой нет. Открытая карточка номера с другой площадки — сообщение идёт в неё
    повторным откликом, как раньше. Повторный отклик с площадки (не WhatsApp) после отказа правило не трогает."""
    service = world['service']
    me = ctx_of(world, REC1)
    card = take_and_touch(world, REC1, '8 705 555 71 72', full_name='Сидоров')
    with world['db']._get_cursor() as cur:
        reason = queries.reason_by_name(cur, 'refusal_candidate', 'Нашел другую работу')
    service.move(me, card['id'], 'refused', {'initiator': 'candidate', 'reason_id': reason['id']})
    hour_later = WA_TS + 3600
    assert service.wa_events({'events': [wa_event('s1', phone='77055557172', ts=hour_later, text='Почему отказ?')]})['outcomes'] \
        == {'closed_recent': 1}
    with world['db']._get_cursor() as cur:
        chat = queries.wa_get_chat(cur, '+77055557172')
        assert chat['card_id'] == card['id'] and chat['waiting'] == 1 and queries.open_card_by_phone(cur, '+77055557172') is None
    listed = service.wa_chats(me, {'stages': 'refused'})
    assert [item['card_id'] for item in listed['items']] == [card['id']] and listed['items'][0]['waiting'] == 1
    # Тот же номер снова пришёл откликом руками — открытая карточка «повторно» (площадки правило не трогает),
    # и сообщение WhatsApp теперь идёт в неё, а не в закрытую.
    outcome, fresh = add_response(world, REC1, '8 705 555 71 72')
    assert outcome == 'created' and fresh['repeat_of_card_id'] == card['id']
    assert service.wa_events({'events': [wa_event('s2', phone='77055557172', ts=hour_later + 60)]})['outcomes'] == {'repeat': 1}
    with world['db']._get_cursor() as cur:
        assert queries.wa_get_chat(cur, '+77055557172')['card_id'] == fresh['id']


def test_whatsapp_hidden_and_foreign_numbers(world):
    service = world['service']
    lid = '205981234567890'
    hidden = wa_event('h1', phone='', chat=lid + '@lid', lid=lid, text='Добрый день')
    foreign = wa_event('f1', phone='998901234567')
    assert service.wa_events({'events': [hidden, foreign]})['outcomes'] == {'stored': 2}
    with world['db']._get_cursor() as cur:
        assert queries.wa_unmatched(cur) == {'foreign': 1, 'hidden': 1}
        assert queries.wa_get_chat(cur, 'lid:' + lid)['card_id'] is None
    # Номер стал известен (сервис прислал и LID, и номер) — чат доклеивается вместе с перепиской и
    # становится откликом.
    known = wa_event('h2', phone='77055556677', chat=lid + '@lid', lid=lid, text='Я по вакансии')
    assert service.wa_events({'events': [known]})['outcomes'] == {'created': 1}
    with world['db']._get_cursor() as cur:
        assert queries.wa_get_chat(cur, 'lid:' + lid) is None
        chat = queries.wa_get_chat(cur, '+77055556677')
        assert chat['messages'] == 2 and chat['lid'] == lid and chat['card_id']
        assert [m['wa_id'] for m in queries.wa_messages(cur, ['+77055556677'])] == ['h1', 'h2']
        assert queries.wa_unmatched(cur) == {'foreign': 1, 'hidden': 0}
    # Источник «WhatsApp» выключен руководителем — переписка хранится, откликов нет.
    with world['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_sources SET is_active = FALSE WHERE code = 'whatsapp'")
    assert service.wa_events({'events': [wa_event('o1', phone='77055558899')]})['outcomes'] == {'stored': 1}


def test_whatsapp_edit_revoke_and_access(world):
    service = world['service']
    service.wa_events({'events': [wa_event('x1', text='Черновик')]})
    edited = service.wa_events({'events': [wa_event('x2', edit_of='x1', text='Исправил')]})
    revoked = service.wa_events({'events': [wa_event('x3', revoke_of='x1')]})
    assert edited['outcomes'] == {'edited': 1} and revoked['outcomes'] == {'revoked': 1}
    with world['db']._get_cursor() as cur:
        card = queries.open_card_by_phone(cur, '+77055552233')
    message = service.card_whatsapp(ctx_of(world, REC1), card['id'])['messages'][0]
    assert message['body'] is None and message['deleted_at'] and message['edited_at']
    # Удалённому рекрутеру переписка карточки пула закрыта, как и телефон; чужому — карточки нет.
    with pytest.raises(HiringError) as hidden:
        service.card_whatsapp(ctx_of(world, REMOTE), card['id'])
    assert hidden.value.status == 403 and hidden.value.code == 'HIRING_PHONE_HIDDEN'
    with pytest.raises(HiringError) as stranger:
        service.card_whatsapp(ctx_of(world, STRANGER), card['id'])
    assert stranger.value.status == 404


def _unread_alerts(world):
    with world['db']._get_cursor() as cur:
        cur.execute("SELECT user_id, title FROM hiring_notifications WHERE kind = 'whatsapp' AND read_at IS NULL "
                    "ORDER BY user_id, id")
        return [tuple(row) for row in cur.fetchall()]


def test_whatsapp_poll_commands_alerts_and_watchdog(world):
    service, clock = world['service'], world['clock']
    lead = ctx_of(world, HR_HEAD)
    with world['db']._get_cursor() as cur:
        cur.execute("UPDATE users SET telegram_id = 2020 WHERE id = %s", (HR_HEAD,))
    # Сервис ещё ни разу не выходил на связь — команду ставить некуда.
    with pytest.raises(HiringError) as early:
        service.wa_command(lead, 'pair')
    assert early.value.status == 409
    assert service.wa_poll({'state': 'unpaired', 'detail': {'version': 'wa-bridge 1.0.0'}}) == {'command': None, 'next_poll_sec': 10}
    with pytest.raises(HiringError) as recruiter:
        service.wa_command(ctx_of(world, REC1), 'pair')
    assert recruiter.value.status == 403
    assert service.wa_command(lead, 'pair')['pending'] == 'pair'
    command = service.wa_poll({'state': 'unpaired', 'detail': {}})['command']
    assert command['action'] == 'pair'
    # Пока сервис не подтвердил номером команды — она держится (потерянный ответ не теряет «Подключить»).
    assert service.wa_poll({'state': 'pairing', 'detail': {'qr': '2@one'}}) == {'command': command, 'next_poll_sec': 2}
    shown = service.wa_status(lead)
    assert shown['state'] == 'pairing' and shown['qr'] == '2@one' and shown['actions']['pair'] is False
    assert service.wa_poll({'state': 'pairing', 'detail': {'qr': '2@one'}, 'ack': command['id']})['command'] is None
    assert service.wa_status(lead)['pending'] is None
    service.wa_poll({'state': 'connected', 'detail': {'paired': True, 'number': '77001112233',
                                                       'connected_since': '2026-10-15T12:00:00'}})
    # Остановка — тревога руководителям рекрутинга один раз, сколько бы опросов ни пришло; Telegram — у кого он есть.
    # Супер-админу без выдачи — нет (владелец 20.11.2026: «у всех суперадминов какие-то уведомления… не исчезают»).
    parked = {'state': 'parked', 'detail': {'paired': True, 'park': {'reason': 'temp_ban', 'code': 101,
                                                                      'since': '2026-10-15T12:01:00', 'until': '2026-10-16T12:01:00'}}}
    service.wa_poll(parked)
    service.wa_poll(parked)
    with world['db']._get_cursor() as cur:
        cur.execute("SELECT user_id, body, tone FROM hiring_notifications WHERE kind = 'whatsapp' ORDER BY user_id")
        rows = cur.fetchall()
    assert [row[0] for row in rows] == [HR_HEAD, LEAD_GRANT]
    assert all('временно ограничил' in row[1] and row[2] == 'warning' for row in rows)
    assert [chat_id for chat_id, _text, _markup in world['sent']] == [2020]
    assert service.wa_status(lead)['reason'].startswith('WhatsApp временно ограничил номер')
    # «Возобновить» — человек; после подключения — «снова подключён» без Telegram.
    service.wa_command(lead, 'resume')
    resume = service.wa_poll(parked)['command']
    assert resume['action'] == 'resume'
    service.wa_poll({'state': 'connected', 'ack': resume['id'],
                     'detail': {'paired': True, 'connected_since': '2026-10-15T13:00:00',
                                'phone_seen_at': (NOW - timedelta(days=13)).isoformat()}})
    # В колоколе — одна тревога о нынешнем состоянии: «снова подключён» гасит «остановлен».
    assert _unread_alerts(world) == [(HR_HEAD, 'WhatsApp найма снова подключён'), (LEAD_GRANT, 'WhatsApp найма снова подключён')]
    assert len(world['sent']) == 1
    # Сторож: телефон 13 дней не в сети — тревога раз в сутки.
    assert service.wa_watchdog() == 'wa:phone:2026-10-15'
    service.wa_watchdog()
    assert len(world['sent']) == 2
    assert {title for _user, title in _unread_alerts(world)} == {'WhatsApp найма: телефон давно не в сети'}
    # Сервис замолчал дольше трёх минут — «не на связи», тревога один раз.
    clock.now = NOW + timedelta(minutes=5)
    assert service.wa_watchdog().startswith('wa:offline:')
    assert service.wa_watchdog() is None
    assert service.wa_status(lead)['state'] == 'offline' and len(world['sent']) == 3
    assert {title for _user, title in _unread_alerts(world)} == {'WhatsApp найма: сервис на шлюзе не на связи'}
    with pytest.raises(HiringError):
        service.wa_command(lead, 'logout')


def test_whatsapp_alerts_go_out_when_trouble_is_over(world):
    """Тревоги номера не висят вечно (владелец 20.11.2026: «уведомления… которые не исчезают»): после новой привязки по
    QR (без «снова подключён») сторож гасит «остановлен», телефон снова в сети — «давно не в сети», «снова подключён» —
    через сутки, супер-админу без выдачи — всё, что успело прийти; супер-админ с выдачей «lead» тревоги получает."""
    service = world['service']
    with world['db']._get_cursor() as cur:
        assert sorted(queries.alert_user_ids(cur)) == [HR_HEAD, LEAD_GRANT]
    service.wa_poll({'state': 'connected', 'detail': {'paired': True}})
    service.wa_poll({'state': 'parked', 'detail': {'paired': True, 'park': {'reason': 'logged_out',
                                                                             'since': '2026-10-15T12:00:00'}}})
    assert _unread_alerts(world) == [(HR_HEAD, 'WhatsApp найма: сервис остановлен'),
                                     (LEAD_GRANT, 'WhatsApp найма: сервис остановлен')]
    # Новая привязка: «остановлен» → привязка по QR → на связи. «Снова подключён» так не приходит — гасит сторож.
    service.wa_poll({'state': 'pairing', 'detail': {'qr': '2@fresh'}})
    service.wa_poll({'state': 'connected', 'detail': {'paired': True, 'phone_seen_at': NOW.isoformat()}})
    # Строка из прошлого: тревога, пришедшая супер-админу до правила, — сторож гасит и её.
    with world['db']._get_cursor() as cur:
        queries.push_notification(cur, [SUPER], 'whatsapp', 'WhatsApp найма снова подключён', 'старая', None, NOW,
                                  dedupe_key='wa:back:old')
    assert [user for user, _title in _unread_alerts(world)] == [SUPER, HR_HEAD, LEAD_GRANT]
    assert service.wa_watchdog() is None
    assert _unread_alerts(world) == []
    # Телефон давно не в сети — тревога; телефон вышел в WhatsApp — гаснет.
    service.wa_poll({'state': 'connected', 'detail': {'paired': True, 'phone_seen_at': (NOW - timedelta(days=13)).isoformat()}})
    assert service.wa_watchdog() == 'wa:phone:2026-10-15'
    assert len(_unread_alerts(world)) == 2
    service.wa_poll({'state': 'connected', 'detail': {'paired': True, 'phone_seen_at': NOW.isoformat()}})
    service.wa_watchdog()
    assert _unread_alerts(world) == []
    # «Снова подключён» — висит сутки, потом гаснет сам.
    service.wa_poll({'state': 'parked', 'detail': {'paired': True, 'park': {'reason': 'refused', 'since': '2026-10-15T12:05:00'}}})
    service.wa_poll({'state': 'connected', 'detail': {'paired': True, 'phone_seen_at': NOW.isoformat(),
                                                       'connected_since': '2026-10-15T12:06:00'}})
    service.wa_watchdog()
    assert {title for _user, title in _unread_alerts(world)} == {'WhatsApp найма снова подключён'}
    with world['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_notifications SET created_at = created_at - interval '25 hours' WHERE dedupe_key LIKE %s",
                    ('wa:back:%',))
    service.wa_watchdog()
    assert _unread_alerts(world) == []
    # Супер-админ с выдачей «lead» — руководитель рекрутинга: тревоги ему приходят.
    with world['db']._get_cursor() as cur:
        queries.upsert_person(cur, SUPER, 'lead', SUPER, NOW)
        assert SUPER in queries.alert_user_ids(cur)


# ─── Окно «Чаты»: переписка из портала (владелец 19.11.2026, hiring/wa_chat.py) ─────────────────────────────

def _chat_poll(service, features=('resend', 'send')):
    return service.wa_poll({'state': 'connected', 'detail': {'paired': True}, 'features': list(features)})


def _thread(world, user_id, key, **params):
    return world['service'].wa_thread(ctx_of(world, user_id), key, params)


def test_chat_window_waiting_counter_and_take_before_reply(world):
    """Кандидат написал — чат «ждёт ответа» сверху списка. Ответить из окна можно только в свою карточку: отклик из
    пула сначала «Взять в работу». Автоответ WhatsApp Business ожидание не гасит, ответ рекрутера — гасит;
    «Ответ не нужен» гасит до следующего сообщения кандидата."""
    service = world['service']
    me, other = ctx_of(world, REC1), ctx_of(world, REC2)
    _chat_poll(service)
    service.wa_events({'events': [wa_event('q1', phone='77055558801', text='Есть работа?'),
                                  wa_event('q2', phone='77055558802', ts=WA_TS + 60, text='Здравствуйте')]})
    service.wa_events({'events': [wa_event('q3', phone='77055558801', ts=WA_TS + 30, text='Можно онлайн?')]})
    listed = service.wa_chats(me, {})
    # Среди ждущих — свежее сообщение выше (владелец 20.11.2026), а не дольше ждущий: 8802 написал в +60 с, 8801 — в +30 с.
    assert [item['key'] for item in listed['items']] == ['+77055558802', '+77055558801']
    first = next(item for item in listed['items'] if item['key'] == '+77055558801')
    assert (first['waiting'], first['stage'], first['stage_label'], first['title']) == (2, 'responses', 'Отклики', 'Айгерим')
    assert first['last']['text'] == 'Можно онлайн?'
    assert listed['totals'] == {'total': 2, 'waiting_chats': 2, 'waiting_messages': 3}
    thread = _thread(world, REC1, '+77055558801')
    assert thread['block'] == 'take' and thread['can_handle']
    assert [m['text'] for m in thread['messages']] == ['Есть работа?', 'Можно онлайн?']
    with pytest.raises(HiringError) as refused:
        service.wa_send(me, '+77055558801', {'text': 'Здравствуйте!'})
    assert refused.value.code == 'HIRING_WA_SEND_BLOCKED' and refused.value.status == 409
    card_id = thread['card']['id']
    service.take(me, card_id)
    assert _thread(world, REC1, '+77055558801')['block'] is None
    # Взятую карточку второй рекрутер больше не видит — и чат тоже.
    assert [item['key'] for item in service.wa_chats(other, {})['items']] == ['+77055558802']
    with pytest.raises(HiringError):
        service.wa_thread(other, '+77055558801', {})
    # Автоответ с телефона (через 5 с) — не ответ, рекрутер через 10 минут — ответ.
    service.wa_events({'events': [wa_event('q4', phone='77055558801', from_me=True, ts=WA_TS + 35, text='Спасибо, ответим')]})
    assert service.wa_chats(me, {'mode': 'mine'})['items'][0]['waiting'] == 2
    service.wa_events({'events': [wa_event('q5', phone='77055558801', from_me=True, ts=WA_TS + 600, text='Да, можно')]})
    row = service.wa_chats(me, {'mode': 'mine'})['items'][0]
    assert row['waiting'] == 0 and row['last']['from_me']
    # Кандидат пишет снова — ждёт; «Ответ не нужен» — не ждёт; новое сообщение — снова ждёт.
    service.wa_events({'events': [wa_event('q6', phone='77055558801', ts=WA_TS + 900, text='Спасибо!')]})
    assert service.wa_chat_summary(me)['waiting_chats'] == 2
    assert service.wa_handled(me, '+77055558801') == {'waiting': 0}
    assert [i['key'] for i in service.wa_chats(me, {'waiting': '1'})['items']] == ['+77055558802']
    # Ждущий ответа — выше не ждущего, даже если у того сообщение свежее.
    assert [i['key'] for i in service.wa_chats(me, {})['items']] == ['+77055558802', '+77055558801']
    service.wa_events({'events': [wa_event('q7', phone='77055558801', ts=WA_TS + 1200, text='А адрес?')]})
    assert service.wa_chats(me, {'mode': 'mine'})['items'][0]['waiting'] == 1
    # Поиск: по имени и по хвосту номера.
    assert [i['key'] for i in service.wa_chats(me, {'q': '8802'})['items']] == ['+77055558802']
    assert len(service.wa_chats(me, {'q': 'айгерим'})['items']) == 2
    # Отбор по статусам кандидата (23.11.2026): один или несколько сразу; «Ждут ответа» — в пределах отбора.
    in_work = service.wa_chats(me, {'stages': 'in_work'})
    assert [i['key'] for i in in_work['items']] == ['+77055558801']
    assert in_work['totals'] == {'total': 1, 'waiting_chats': 1, 'waiting_messages': 1}
    assert [i['key'] for i in service.wa_chats(me, {'stages': 'responses,in_work'})['items']] == ['+77055558801', '+77055558802']
    assert service.wa_chats(me, {'stages': 'hired'})['items'] == []
    assert service.wa_chats(me, {'stages': 'responses', 'mode': 'mine'})['items'] == []      # отборы складываются
    # Незнакомый код отбрасывается; ничего годного — отбора нет.
    assert len(service.wa_chats(me, {'stages': "responses' OR '1'='1"})['items']) == 2
    assert [i['key'] for i in service.wa_chats(me, {'stages': 'nope,responses'})['items']] == ['+77055558802']
    assert len(service.wa_chats(me, {'stages': 'nope'})['items']) == 2
    # Счётчик вкладки (сводка) отбора не знает — он по всем чатам.
    assert service.wa_chat_summary(me)['waiting_chats'] == 2


def test_chat_reply_goes_through_bridge_queue(world):
    """Ответ из окна → очередь → шлюз забирает в ответе на опрос → событие sent: сообщение в переписке с автором,
    касание WhatsApp от автора, чат не ждёт. Отметки доставки — только вперёд. Ошибка шлюза — «Не отправлено» с
    «Повторить»; пролежавшее в очереди дольше 30 минут не уходит."""
    service, clock = world['service'], world['clock']
    me, lead = ctx_of(world, REC1), ctx_of(world, LEAD_GRANT)
    service.wa_events({'events': [wa_event('r1', phone='77055558811', text='Хочу на собеседование')]})
    card_id = _thread(world, REC1, '+77055558811')['card']['id']
    service.take(me, card_id)
    # Старый сервис на шлюзе (без send) — ответ из портала не принимается: он бы молча не ушёл.
    _chat_poll(service, features=('resend',))
    assert _thread(world, REC1, '+77055558811')['block'] == 'bridge'
    with pytest.raises(HiringError) as old_bridge:
        service.wa_send(me, '+77055558811', {'text': 'Здравствуйте!'})
    assert old_bridge.value.status == 409 and 'шлюзе' in old_bridge.value.message
    _chat_poll(service)
    assert _thread(world, REC1, '+77055558811')['block'] is None
    first = service.wa_send(me, '+77055558811', {'text': '  Здравствуйте!\r\nЗавтра в 14:00 удобно?  ',
                                                 'client_id': 'cli-0001', 'quote_id': 'r1'})['item']
    again = service.wa_send(me, '+77055558811', {'text': 'Здравствуйте!', 'client_id': 'cli-0001'})['item']
    assert first['outbox_id'] == again['outbox_id'] and first['text'] == 'Здравствуйте!\nЗавтра в 14:00 удобно?'
    assert first['status'] == 'queued' and first['author'] == 'Первый Рекрутер'
    reply = _chat_poll(service)
    assert reply['next_poll_sec'] == 2
    assert reply['send'] == [{'id': first['outbox_id'], 'chat': '77055558811@s.whatsapp.net', 'kind': 'text',
                              'text': 'Здравствуйте!\nЗавтра в 14:00 удобно?', 'expires_in': 1800,
                              'quote': {'id': 'r1', 'from_me': False, 'text': 'Хочу на собеседование'}}]
    assert 'send' not in _chat_poll(service)          # взятое шлюзом сразу второй раз не отдаётся
    thread = _thread(world, REC1, '+77055558811')
    assert [p['status'] for p in thread['pending']] == ['handed']
    assert thread['quotes']['r1']['text'] == 'Хочу на собеседование'
    clock.now = NOW + timedelta(minutes=1)
    result = service.wa_events({'events': [
        {'type': 'sent', 'outbox': first['outbox_id'], 'id': '3EB0AA11', 'ts': WA_TS + 60},
        {'type': 'receipt', 'ids': ['3EB0AA11'], 'status': 'delivered', 'ts': WA_TS + 61}]})
    assert result['outcomes'] == {'sent': 1, 'receipt': 1}
    duplicate = service.wa_events({'events': [{'type': 'sent', 'outbox': first['outbox_id'], 'id': '3EB0AA11',
                                               'ts': WA_TS + 60}]})
    assert duplicate['outcomes'] == {'sent_duplicate': 1}
    service.wa_events({'events': [{'type': 'receipt', 'ids': ['3EB0AA11'], 'status': 'read', 'ts': WA_TS + 90}]})
    service.wa_events({'events': [{'type': 'receipt', 'ids': ['3EB0AA11'], 'status': 'delivered', 'ts': WA_TS + 95}]})
    thread = _thread(world, REC1, '+77055558811')
    ours = thread['messages'][-1]
    assert (ours['wa_id'], ours['from_me'], ours['author'], ours['status'], ours['quote_id']) == \
        ('3EB0AA11', True, 'Первый Рекрутер', 'read', 'r1')
    assert thread['pending'] == [] and thread['chat']['waiting'] == 0
    with world['db']._get_cursor() as cur:
        touches = [t for t in queries.card_touches(cur, card_id) if t['kind'] == 'whatsapp']
        card = queries.get_card(cur, card_id)
    assert [(t['author_id'], t['meta']['source'], t['body']) for t in touches] == \
        [(REC1, 'wa_portal', 'Ответ в чате: «Здравствуйте! Завтра в 14:00 удобно?»')]
    assert card['substage'] == 'whatsapp' and card['last_touch_at'] == NOW + timedelta(minutes=1)
    # Ошибка шлюза — «Не отправлено», «Повторить» — снова в очередь, чужое сообщение повторить нельзя.
    second = service.wa_send(me, '+77055558811', {'text': 'Адрес: Нурлы Тау'})['item']
    assert _chat_poll(service)['send'][0]['id'] == second['outbox_id']
    service.wa_events({'events': [{'type': 'send_failed', 'outbox': second['outbox_id'], 'reason': 'rejected',
                                   'error': 'server returned error 463'}]})
    failed = _thread(world, REC1, '+77055558811')['pending'][0]
    assert failed['status'] == 'failed' and failed['error'] == 'WhatsApp не принял сообщение' and failed['mine']
    assert _thread(world, LEAD_GRANT, '+77055558811')['pending'][0]['mine']          # руководителю — можно
    with pytest.raises(HiringError):
        service.wa_outbox_retry(ctx_of(world, REC2), second['outbox_id'])
    # Отказ сообщил шлюз — он этот номер закрыл: «Повторить» — новой строкой, старая скрыта.
    retried = service.wa_outbox_retry(me, second['outbox_id'])['item']
    assert retried['status'] == 'queued' and retried['outbox_id'] != second['outbox_id']
    assert [p['outbox_id'] for p in _thread(world, REC1, '+77055558811')['pending']] == [retried['outbox_id']]
    # Шлюз не на связи: через 30 минут очередь не уходит, а становится «Не отправлено».
    clock.now = NOW + timedelta(minutes=45)
    assert 'send' not in _chat_poll(service)
    expired = _thread(world, REC1, '+77055558811')['pending'][0]
    assert expired['status'] == 'failed' and 'дольше 30 минут' in expired['error']
    assert service.wa_outbox_discard(me, retried['outbox_id']) == {'deleted': True}
    assert _thread(world, REC1, '+77055558811')['pending'] == []
    # Руководитель рекрутинга пишет в любую карточку; ответ в тот же день касания не добавляет.
    third = service.wa_send(lead, '+77055558811', {'text': 'Ждём вас'})['item']
    _chat_poll(service)
    service.wa_events({'events': [{'type': 'sent', 'outbox': third['outbox_id'], 'id': '3EB0AA33', 'ts': WA_TS + 2800}]})
    with world['db']._get_cursor() as cur:
        assert len([t for t in queries.card_touches(cur, card_id) if t['kind'] == 'whatsapp']) == 1
    assert _thread(world, LEAD_GRANT, '+77055558811')['messages'][-1]['author'] == 'Выданный Руководитель'


def test_chat_bridge_that_never_answers_is_unconfirmed(world):
    """Шлюз трижды взял сообщение и не ответил (потерянные ответы опроса) — «не подтверждено», без новой выдачи:
    сообщение могло и уйти, повторяет человек. Ответ шлюза, пришедший позже, всё равно засчитывается."""
    service, clock = world['service'], world['clock']
    me = ctx_of(world, REC1)
    _chat_poll(service)
    service.wa_events({'events': [wa_event('u1', phone='77055558822')]})
    service.take(me, _thread(world, REC1, '+77055558822')['card']['id'])
    item = service.wa_send(me, '+77055558822', {'text': 'Здравствуйте'})['item']
    for minutes in (0, 3, 6):
        clock.now = NOW + timedelta(minutes=minutes)
        assert [i['id'] for i in _chat_poll(service)['send']] == [item['outbox_id']]
    clock.now = NOW + timedelta(minutes=9)
    assert 'send' not in _chat_poll(service)
    pending = _thread(world, REC1, '+77055558822')['pending'][0]
    assert pending['status'] == 'failed' and 'не подтвердил' in pending['error']
    # «Не подтверждено» повторяется тем же номером: если шлюз его держит, второй раз не отправит.
    assert service.wa_outbox_retry(me, item['outbox_id'])['item']['outbox_id'] == item['outbox_id']
    service.wa_outbox_discard(me, item['outbox_id'])
    # Ответ шлюза пришёл позже «Убрать» — сообщение всё равно ложится в переписку.
    service.wa_events({'events': [{'type': 'sent', 'outbox': item['outbox_id'], 'id': '3EB0BB01', 'ts': WA_TS + 30}]})
    thread = _thread(world, REC1, '+77055558822')
    assert thread['pending'] == [] and thread['messages'][-1]['wa_id'] == '3EB0BB01'


def test_chat_handed_message_expires_when_bridge_goes_quiet(world):
    """Шлюз взял сообщение и пропал со связи: позже срока (30 минут) он его не отправит сам, а портал с запасом
    переводит его в «Не отправлено» — «Убрать» и «Повторить» становятся доступны."""
    service, clock = world['service'], world['clock']
    me = ctx_of(world, REC1)
    _chat_poll(service)
    service.wa_events({'events': [wa_event('h1', phone='77055558866')]})
    service.take(me, _thread(world, REC1, '+77055558866')['card']['id'])
    item = service.wa_send(me, '+77055558866', {'text': 'Сегодня в 14:00?'})['item']
    assert _chat_poll(service)['send'][0]['expires_in'] == 1800
    clock.now = NOW + timedelta(minutes=20)
    service.wa_poll({'state': 'connecting', 'detail': {'paired': True}, 'features': ['resend', 'send']})
    assert _thread(world, REC1, '+77055558866')['pending'][0]['status'] == 'handed'
    clock.now = NOW + timedelta(minutes=34)
    service.wa_poll({'state': 'connecting', 'detail': {'paired': True}, 'features': ['resend', 'send']})
    stale = _thread(world, REC1, '+77055558866')['pending'][0]
    assert stale['status'] == 'failed' and 'дольше 30 минут' in stale['error']
    assert service.wa_outbox_discard(me, item['outbox_id']) == {'deleted': True}


def test_chat_remote_recruiter_sees_pool_chat_after_take_only(world):
    """Удалённый рекрутер видит отклик из пула в списке без телефона и текста; переписка — после «Взять в работу»."""
    service = world['service']
    remote = ctx_of(world, REMOTE)
    _chat_poll(service)
    service.wa_events({'events': [wa_event('x1', phone='77055558833', text='Мой номер 87055558833', push_name='.')]})
    row = service.wa_chats(remote, {})['items'][0]
    # Номер не уходит ни полем, ни ключом чата, ни заголовком, ни превью.
    assert row['phone'] is None and row['phone_pretty'] is None and row['last']['text'] == 'Сообщение'
    assert row['key'] == 'card:%d' % row['card_id'] and row['title'].startswith('Кандидат')
    assert '8833' not in str(row)
    # Поиск по цифрам номера — только в своих карточках: не оракул скрытого номера.
    assert service.wa_chats(remote, {'q': '558833'})['items'] == []
    assert service.wa_chats(ctx_of(world, REC1), {'q': '558833'})['items'][0]['key'] == '+77055558833'
    thread = service.wa_thread(remote, row['key'], {})
    assert thread['hidden'] and thread['messages'] == [] and thread['block'] == 'take' and not thread['can_handle']
    assert thread['chat']['key'] == row['key'] and '8833' not in thread['chat']['title']
    with pytest.raises(HiringError):
        service.wa_handled(remote, row['key'])
    service.take(remote, thread['card']['id'])
    thread = service.wa_thread(remote, row['key'], {})
    assert not thread['hidden'] and thread['messages'][0]['text'] == 'Мой номер 87055558833' and thread['block'] is None
    assert service.wa_chats(remote, {'q': '558833'})['items'][0]['card_id'] == row['card_id']


def test_card_whatsapp_opens_chat_and_writes_first(world):
    """«WhatsApp» в карточке — чат в окне «Чаты» (владелец 20.11.2026). Переписки нет — пустой чат: кандидату можно
    написать первым; в списке он появляется, когда сообщение ушло. Чат номера без карточки и чат завершённой карточки
    переходят к открытой; чат другой открытой карточки — нет. Пока WhatsApp запретил номеру писать первым незнакомым —
    первым не написать, а в чат, куда кандидат писал сам, — можно."""
    service, clock = world['service'], world['clock']
    me, remote = ctx_of(world, REC1), ctx_of(world, REMOTE)
    _chat_poll(service)
    card = take_and_touch(world, REC1, '+77055558850', full_name='Асель Первая')
    opened = service.wa_open_card_chat(me, card['id'])
    assert opened == {'key': '+77055558850', 'created': True}
    assert service.wa_open_card_chat(me, card['id']) == {'key': '+77055558850', 'created': False}
    with world['db']._get_cursor() as cur:
        chat = queries.wa_get_chat(cur, '+77055558850')
    assert (chat['jid'], chat['phone'], chat['card_id'], chat['messages'], chat['last_inbound_at']) == \
        ('77055558850@s.whatsapp.net', '+77055558850', card['id'], 0, None)
    # Пустой чат в списке не висит; лента — «напишите первым», писать можно.
    assert service.wa_chats(me, {})['items'] == []
    thread = _thread(world, REC1, '+77055558850')
    assert (thread['messages'], thread['block'], thread['first_contact'], thread['can_handle']) == ([], None, True, False)
    first = service.wa_send(me, '+77055558850', {'text': 'Здравствуйте! Вы оставляли отклик'})['item']
    assert _chat_poll(service)['send'][0] == {'id': first['outbox_id'], 'chat': '77055558850@s.whatsapp.net',
                                              'kind': 'text', 'text': 'Здравствуйте! Вы оставляли отклик',
                                              'expires_in': 1800}
    clock.now = NOW + timedelta(minutes=1)
    service.wa_events({'events': [{'type': 'sent', 'outbox': first['outbox_id'], 'id': '3EB0BB01', 'ts': WA_TS + 60}]})
    listed = service.wa_chats(me, {})['items']
    assert [(i['key'], i['waiting'], i['title'], i['last']['from_me']) for i in listed] == \
        [('+77055558850', 0, 'Асель Первая', True)]
    # Ответ кандидата ложится в тот же чат и ту же карточку — нового отклика нет.
    service.wa_events({'events': [wa_event('f1', phone='77055558850', ts=WA_TS + 120, text='Да, интересно')]})
    thread = _thread(world, REC1, '+77055558850')
    assert [m['text'] for m in thread['messages']] == ['Здравствуйте! Вы оставляли отклик', 'Да, интересно']
    assert thread['card']['id'] == card['id'] and not thread['first_contact']
    with world['db']._get_cursor() as cur:
        assert queries.open_card_by_phone(cur, '+77055558850')['id'] == card['id']

    # Номер писал, пока источник «WhatsApp» был выключен: чат без карточки переходит к карточке номера.
    with world['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_sources SET is_active = FALSE WHERE code = 'whatsapp'")
    service.wa_events({'events': [wa_event('f2', phone='77055558851', text='Добрый день')]})
    with world['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_sources SET is_active = TRUE WHERE code = 'whatsapp'")
        assert queries.wa_get_chat(cur, '+77055558851')['card_id'] is None
    loose = take_and_touch(world, REC1, '+77055558851')
    assert service.wa_open_card_chat(me, loose['id']) == {'key': '+77055558851', 'created': False}
    assert [m['text'] for m in _thread(world, REC1, '+77055558851')['messages']] == ['Добрый день']

    # Чат завершённой карточки — к новой открытой карточке того же номера.
    old = take_and_touch(world, REC1, '+77055558852')
    service.wa_open_card_chat(me, old['id'])
    with world['db']._get_cursor() as cur:
        no_contact = queries.reason_by_name(cur, 'refusal_candidate', rules.REASON_NO_CONTACT)
    service.move(me, old['id'], 'refused', {'initiator': 'candidate', 'reason_id': no_contact['id']})
    renewed = take_and_touch(world, REC1, '+77055558852')
    assert renewed['id'] != old['id']
    assert service.wa_open_card_chat(me, renewed['id']) == {'key': '+77055558852', 'created': False}
    with world['db']._get_cursor() as cur:
        assert queries.wa_get_chat(cur, '+77055558852')['card_id'] == renewed['id']

    # WhatsApp карточки — номер, по которому идёт переписка другой открытой карточки: не перехватывается.
    taken = take_and_touch(world, REC1, '+77055558853')
    service.edit_card(me, taken['id'], {'whatsapp': '+77055558850'})
    with pytest.raises(HiringError) as foreign:
        service.wa_open_card_chat(me, taken['id'])
    assert foreign.value.code == 'HIRING_WA_OTHER_CARD' and foreign.value.status == 409

    # Удалённому рекрутеру отклик из пула — без телефона и без чата.
    _outcome, pooled = add_response(world, REC1, '+77055558854')
    with pytest.raises(HiringError) as hidden:
        service.wa_open_card_chat(remote, pooled['id'])
    assert hidden.value.status == 403

    # Запрет WhatsApp писать первым: в пустой чат — нельзя, в чат, где кандидат писал, — можно; срок прошёл — можно.
    fresh = take_and_touch(world, REC1, '+77055558855')
    service.wa_open_card_chat(me, fresh['id'])
    service.wa_poll({'state': 'connected', 'features': ['resend', 'send'],
                     'detail': {'paired': True, 'timelock': {'active': True, 'until': '2026-10-15T18:30:00'}}})
    thread = _thread(world, REC1, '+77055558855')
    assert thread['block'] == 'first_lock' and '18:30' in thread['block_text']
    with pytest.raises(HiringError) as locked:
        service.wa_send(me, '+77055558855', {'text': 'Здравствуйте!'})
    assert locked.value.status == 409 and 'первым' in locked.value.message
    assert _thread(world, REC1, '+77055558850')['block'] is None
    clock.now = datetime(2026, 10, 15, 18, 31)
    assert _thread(world, REC1, '+77055558855')['block'] is None


def _listen(db):
    conn = db.connect()
    conn.set_session(autocommit=True)
    with conn.cursor() as cur:
        cur.execute('LISTEN ' + wa_live.CHANNEL)
    return conn


def _pokes(conn):
    """Тычки, пришедшие слушателю: NOTIFY доставляется при коммите — даём ему долететь."""
    time.sleep(0.3)
    conn.poll()
    got = [json.loads(note.payload) for note in conn.notifies]
    conn.notifies.clear()
    return got


def test_chat_live_pokes_on_commit(world):
    """Окно «Чаты» в реальном времени (wa_live.py, владелец 20.11.2026): сообщение кандидата, ответ из портала, его
    отправка шлюзом, отметка доставки, «Ответ не нужен» — тычок с номером карточки чата при коммите. Пустой пересчёт
    «ждут ответа» и откат транзакции тычка не дают."""
    service = world['service']
    me = ctx_of(world, REC1)
    _chat_poll(service)
    listener = _listen(world['db'])
    try:
        _pokes(listener)
        service.wa_events({'events': [wa_event('lv1', phone='77055558870', text='Здравствуйте')]})
        card_id = _thread(world, REC1, '+77055558870')['card']['id']
        assert {'c': card_id} in _pokes(listener)
        service.take(me, card_id)
        sent = service.wa_send(me, '+77055558870', {'text': 'Добрый день!'})['item']
        assert _pokes(listener) == [{'c': card_id}]                    # очередь отправки
        _chat_poll(service)
        assert _pokes(listener) == [{'c': card_id}]                    # шлюз взял
        service.wa_events({'events': [{'type': 'sent', 'outbox': sent['outbox_id'], 'id': '3EB0CC01', 'ts': WA_TS + 60}]})
        assert _pokes(listener) == [{'c': card_id}]                    # повторы одной транзакции слиты в один
        service.wa_events({'events': [{'type': 'receipt', 'ids': ['3EB0CC01'], 'status': 'read', 'ts': WA_TS + 61}]})
        assert _pokes(listener) == [{'c': card_id}]
        service.wa_events({'events': [wa_event('lv2', phone='77055558870', ts=WA_TS + 120, text='Спасибо')]})
        _pokes(listener)
        service.wa_handled(me, '+77055558870')
        assert _pokes(listener) == [{'c': card_id}]
        # Сторож пересчитал «ждут ответа» в то же число — тычка нет; откат — тоже нет.
        with world['db']._get_cursor() as cur:
            queries.wa_recount_waiting(cur, '+77055558870')
        assert _pokes(listener) == []
        with pytest.raises(RuntimeError):
            with world['db']._get_cursor() as cur:
                queries.wa_mark_outbound(cur, '+77055558870', NOW + timedelta(hours=1))
                raise RuntimeError('откат')
        assert _pokes(listener) == []
        # Чат без карточки (иностранный номер) — тычок с нулём: окно перечитает чаты без карточки.
        service.wa_events({'events': [wa_event('lv3', phone='4915112345678', text='Hallo')]})
        assert {'c': 0} in _pokes(listener)
    finally:
        listener.close()


def test_chat_live_listener_relays_pokes(world):
    """Слушатель процесса (wa_live._run_listener): после подключения — «перечитать всё», дальше — тычки базы в кольцо."""
    hub = wa_live.Hub()
    base = wa_live.Hub()
    threading.Thread(target=wa_live._run_listener, args=(world['db'].connect, hub, base), daemon=True).start()
    deadline = time.monotonic() + 5
    while hub.current_seq() < 1 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert hub.wait(0, 0) == (None, 1)
    with world['db']._get_cursor() as cur:
        cur.execute("SELECT pg_notify(%s, %s), pg_notify(%s, %s), pg_notify(%s, 'мусор')",
                    (wa_live.CHANNEL, '{"c":41}', wa_live.CHANNEL, '{"c":0}', wa_live.CHANNEL))
    cards, _seq = hub.wait(1, 5)
    deadline = time.monotonic() + 5
    while cards != {41, 0} and time.monotonic() < deadline:
        more, _seq = hub.wait(1, 0.2)
        cards = more if more is not None else cards
    assert cards == {41, 0}
    # Тот же слушатель (то же соединение) — и канал «Базы hh», в своё кольцо.
    assert base.wait(0, 0)[0] is None
    with world['db']._get_cursor() as cur:
        cur.execute("SELECT pg_notify(%s, %s)", (wa_live.BASE_CHANNEL, '{"v":"139079696"}'))
    vacancies, _seq = base.wait(1, 5)
    assert vacancies == {'139079696'}


def test_chat_templates_are_shared_and_edited_by_recruiters(world):
    service = world['service']
    me, lead, trainer = ctx_of(world, REC1), ctx_of(world, LEAD_GRANT), ctx_of(world, TRAINER)
    with pytest.raises(HiringError):
        service.wa_template_save(me, None, {'title': '  ', 'body': 'Текст'})
    items = service.wa_template_save(me, None, {'title': 'Приглашение', 'body': 'Ждём вас в офисе\r\n📍 Нурлы Тау  '})['items']
    assert [(t['title'], t['body'], t['created_by_name']) for t in items] == \
        [('Приглашение', 'Ждём вас в офисе\n📍 Нурлы Тау', 'Первый Рекрутер')]
    template_id = items[0]['id']
    service.wa_template_save(lead, template_id, {'title': 'Приглашение в офис', 'body': 'Ждём вас'})
    assert [t['title'] for t in service.wa_templates_list(ctx_of(world, REC2))['items']] == ['Приглашение в офис']
    with pytest.raises(HiringError):
        service.wa_template_save(trainer, None, {'title': 'Тренер', 'body': 'Текст'})
    assert service.wa_template_delete(me, template_id)['items'] == []


def test_chat_waiting_backfill_on_schema_upgrade(world):
    """Чаты до этой правки (waiting NULL) досчитываются при старте: сообщения кандидата после нашего последнего
    ответа; автоответ (быстрее 15 с) ответом не считается."""
    service = world['service']
    service.wa_events({'events': [wa_event('y1', phone='77055558844', text='Привет'),
                                  wa_event('y2', phone='77055558844', from_me=True, ts=WA_TS + 5, text='Автоответ'),
                                  wa_event('y3', phone='77055558844', ts=WA_TS + 100, text='Вы тут?'),
                                  wa_event('z1', phone='77055558855', text='Здравствуйте'),
                                  wa_event('z2', phone='77055558855', from_me=True, ts=WA_TS + 300, text='Добрый день')]})
    with world['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_wa_chats SET waiting = NULL, waiting_since = NULL, last_outbound_at = NULL")
        schema.init_hiring_schema(cur)
        cur.execute("SELECT key, waiting, waiting_since, last_outbound_at FROM hiring_wa_chats ORDER BY key")
        rows = cur.fetchall()
    assert rows == [('+77055558844', 2, NOW, None), ('+77055558855', 0, None, NOW + timedelta(minutes=5))]


# ─── Поиск по базе резюме hh.kz (владелец 25.11.2026, hiring/hh_base.py) ────────

BASE_NOW = datetime(2026, 11, 25, 11, 0)
PORTRAIT = 'Оператор входящей линии: грамотная русская речь, казахский желателен, опыт с клиентами, сменный график'


def base_hash(n):
    return '%038x' % (0xb0000 + n)


def base_found(n, **extra):
    item = {'hash': base_hash(n), 'resume_id': str(900000 + n), 'title': 'Оператор call-центра', 'age': 20 + n,
            'gender': 'female', 'area': 'Алматы', 'salary': {'amount': 250000, 'currency': 'KZT'},
            'experience_months': 14, 'experience': [{'company': 'ТОО Ромашка', 'position': 'Оператор',
                                                     'start': '2024-01-01', 'end': None}],
            'skills': ['Работа с клиентами'], 'job_status': 'active_search', 'online': False,
            'last_activity_at': '2026-11-25T09:00:00+03:00', 'updated_at': '2026-11-24T20:00:00+00:00', 'access': 'closed',
            'topic': None, 'email': 'тайком@почта.kz', 'phone': '+77010000000'}
    item.update(extra)
    return item


class _Scorer:
    """ИИ-двойник: 90 по краткой карточке, 75 по полному резюме; запоминает, что ему показали (и уточнения рекрутеров —
    в lessons_seen). scores — балл резюме по его id строки, если тесту нужен свой."""

    def __init__(self):
        self.calls = []
        self.lessons_seen = []
        self.fail = False
        self.scores = {}

    def __call__(self, vacancy, portrait, candidates, lessons=None):
        self.calls.append((vacancy, portrait, candidates))
        self.lessons_seen.append(list(lessons or []))
        if self.fail:
            from hiring import hh_ai
            raise hh_ai.HhAiError('ИИ сейчас недоступен')
        return ({key: {'score': self.scores.get(key, 90 if 'краткая карточка' in text else 75), 'verdict': 'Подходит по опыту',
                       'pros': ['опыт с клиентами'], 'cons': []} for key, text in candidates},
                {'model': 'gemini-test', 'ms': 5, 'tokens_in': 100, 'tokens_out': 20})


@pytest.fixture
def base(world):
    """Мир с поиском по базе: фоновая работа — сразу (балл ставит двойник ИИ), каталог кабинета от моста."""
    scorer = _Scorer()
    world['clock'].now = BASE_NOW
    service = HiringService(cursor_factory=world['db']._get_cursor, now=world['clock'],
                            web_app_base_url='https://portal.test', spawn=lambda fn, *args: fn(*args), hh_scorer=scorer)
    world['service'] = service
    world['scorer'] = scorer
    hh_push(world, vacancies=[{'id': HH_OPERATOR, 'name': 'Оператор call-центра', 'area': 'Алматы', 'area_id': 160},
                              {'id': HH_SUPERVISOR, 'name': 'Супервайзер КЦ', 'area': 'Талдыкорган', 'area_id': 188}])
    with world['db']._get_cursor() as cur:
        world['sources'] = {row['code']: row for row in queries.list_sources(cur)}
    return world


def base_tasks(world, done=(), take=True):
    return world['service'].hh_agent_tasks({'done': list(done), 'wait': 0, 'take': take}, sleep=lambda _s: None)


def enable_search(world, vacancy=HH_OPERATOR, keywords=('оператор call-центра', 'оператор колл-центра'), portrait=PORTRAIT):
    return world['service'].hh_search_save(ctx_of(world, LEAD_GRANT), vacancy,
                                           {'enabled': True, 'portrait': portrait, 'keywords': list(keywords)})


def search_and_find(world, items, total=6472):
    tasks = base_tasks(world)['tasks']
    search = [task for task in tasks if task['kind'] == 'search']
    assert len(search) == 1
    base_tasks(world, [{'id': search[0]['id'], 'ok': True, 'kind': 'search', 'total': total, 'pages': 1, 'items': items}])
    return search[0]


def base_rows(world, vacancy=HH_OPERATOR):
    return world['service'].hh_base_list(ctx_of(world, REC1), vacancy)['items']


def _listen_base(db):
    conn = db.connect()
    conn.set_session(autocommit=True)
    with conn.cursor() as cur:
        cur.execute('LISTEN ' + wa_live.BASE_CHANNEL)
    return conn


def test_hh_base_live_pokes_on_commit(base):
    """«База hh» в реальном времени (владелец 26.11.2026: «пару рекрутеров могут брать в работу то что другой уже взял»):
    поиск включили и он пошёл, резюме нашлись, балл, «Взять в работу», «Не подходит» — тычок с номером вакансии hh при
    коммите. Сорок найденных резюме — не сорок тычков; отметки «взят на оценку» и «снова в выдаче», задания моста по
    резюме и откат транзакции тычка не дают; в тычке — только номер вакансии."""
    listener = _listen_base(base['db'])
    try:
        _pokes(listener)
        enable_search(base)
        pokes = _pokes(listener)
        assert pokes and all(poke == {'v': HH_OPERATOR} for poke in pokes)
        search_and_find(base, [base_found(n) for n in range(1, 41)])
        pokes = _pokes(listener)
        assert pokes and all(poke == {'v': HH_OPERATOR} for poke in pokes) and len(pokes) <= 10, pokes
        rows = base_rows(base)
        with base['db']._get_cursor() as cur:
            cur.execute("UPDATE hiring_hh_resumes SET scoring_at = %s, seen_at = %s WHERE id = %s",
                        (BASE_NOW, BASE_NOW + timedelta(minutes=1), rows[0]['id']))
        assert _pokes(listener) == []
        base['service'].hh_base_take(ctx_of(base, REC1), rows[0]['id'])
        assert _pokes(listener) == [{'v': HH_OPERATOR}]
        base['service'].hh_base_status(ctx_of(base, REC2), rows[1]['id'], 'rejected')
        assert _pokes(listener) == [{'v': HH_OPERATOR}]
        with base['db']._get_cursor() as cur:
            queries.hh_task_add(cur, 'resume', 'view', BASE_NOW, priority=2, resume_hash=rows[2]['hash'])
        assert _pokes(listener) == []
        with pytest.raises(RuntimeError):
            with base['db']._get_cursor() as cur:
                queries.hh_resume_note(cur, rows[3]['id'], 'черновик')
                raise RuntimeError('откат')
        assert _pokes(listener) == []
    finally:
        listener.close()


def test_hh_base_names_on_cards(base):
    """Подпись карточки — имя кандидата, а не должность (владелец 26.11.2026). hh показывает его только у резюме с
    контактами без списания: такое приходит с именем прямо из поиска; найденным без имени (мост до hh/1.4.2) мост
    дочитывает страницу резюме фоновым заданием name; закрытым — нет; hh имени так и не показал — неделю не трогаем."""
    enable_search(base)
    named = base_found(1, access='free', name={'last_name': 'Стендова', 'first_name': 'Айгерим', 'middle_name': None})
    search_and_find(base, [named, base_found(2), base_found(3, access='free'), base_found(4, access='free')])
    assert {row['hash']: row['name'] for row in base_rows(base)} == {
        base_hash(1): 'Стендова Айгерим', base_hash(2): None, base_hash(3): None, base_hash(4): None}
    with base['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_hh_resumes SET score = 40")      # не сильные — фоновых чтений для балла нет
    base['clock'].now = BASE_NOW + timedelta(minutes=2)
    tasks = [t for t in base_tasks(base)['tasks'] if t['kind'] == 'resume']
    assert [(t['hash'], t['reason']) for t in tasks] == [(base_hash(3), 'name')]       # фоновое — по одному за заход
    # Сдав результат, мост тем же запросом забирает следующее фоновое — резюме 4.
    tasks = [t for t in base_tasks(base, [{'id': tasks[0]['id'], 'ok': True, 'kind': 'resume', 'reason': 'name',
                                            'access': 'free', 'resume': {'title': 'Оператор'},
                                            'name': {'last_name': 'Иванова', 'first_name': 'Анна'}}])['tasks']
             if t['kind'] == 'resume']
    assert [(t['hash'], t['reason']) for t in tasks] == [(base_hash(4), 'name')]
    base_tasks(base, [{'id': tasks[0]['id'], 'ok': True, 'kind': 'resume', 'reason': 'name', 'access': 'free',
                       'resume': {'title': 'Оператор'}}])                                  # hh имени не показал
    assert {row['hash']: row['name'] for row in base_rows(base)} == {
        base_hash(1): 'Стендова Айгерим', base_hash(2): None, base_hash(3): 'Иванова Анна', base_hash(4): None}
    base['clock'].now = BASE_NOW + timedelta(minutes=4)
    assert [t for t in base_tasks(base)['tasks'] if t['kind'] == 'resume'] == []          # закрытым и прочитанным — нет
    # Повторный поиск с тем же резюме без имени (прежний мост) имени не стирает.
    with base['db']._get_cursor() as cur:
        queries.hh_resume_save_found(cur, HH_OPERATOR, hh_base.clean_found(base_found(1, access='free')), BASE_NOW)
    assert {row['hash']: row['name'] for row in base_rows(base)}[base_hash(1)] == 'Стендова Айгерим'


def test_hh_base_taken_show_funnel_stage_newest_taken_first(base):
    """«Взятые» (владелец 26.11.2026): «Новые» — по времени взятия в работу, последний взятый сверху (а не по номеру
    строки); у карточки — этап воронки и подстатус кандидата."""
    enable_search(base)
    search_and_find(base, [base_found(1, access='opened'), base_found(2, access='opened')])
    service = base['service']
    ids = {row['hash']: row['id'] for row in base_rows(base)}
    for minute, n in ((1, 2), (2, 1)):                       # сначала взяли второе резюме, потом первое
        base['clock'].now = BASE_NOW + timedelta(minutes=minute)
        service.hh_base_take(ctx_of(base, REC1), ids[base_hash(n)])
        task = next(t for t in base_tasks(base)['tasks'] if t['kind'] == 'resume' and t['hash'] == base_hash(n))
        assert task['reason'] == 'contacts'
        base_tasks(base, [{'id': task['id'], 'ok': True, 'resume': {'title': 'Оператор'}, 'access': 'free',
                           'contacts': {'last_name': 'Иванова', 'first_name': 'Анна', 'phones': ['7 707 123 45 6%d' % n]}}],
                   take=False)
    newest = service.hh_base_list(ctx_of(base, REC1), HH_OPERATOR, view='taken', order='fresh')['items']
    assert [row['hash'] for row in newest] == [base_hash(1), base_hash(2)]
    by_score = service.hh_base_list(ctx_of(base, REC1), HH_OPERATOR, view='taken', order='score')['items']
    assert [row['hash'] for row in by_score] == [base_hash(2), base_hash(1)]          # баллы равны — по номеру строки
    with base['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_cards SET substage = 'dial' WHERE id = %s", (newest[0]['card_id'],))
    newest = service.hh_base_list(ctx_of(base, REC1), HH_OPERATOR, view='taken', order='fresh')['items']
    assert (newest[0]['known']['stage'], newest[0]['known']['substage']) == ('in_work', 'dial')
    assert (newest[1]['known']['stage'], newest[1]['known']['substage']) == ('in_work', None)


def test_hh_base_taken_by_another_disappears_and_reject_while_taking(base):
    """Владелец 26.11.2026: «если какую то карточку в разделе взял в работу другой рекрутер у другого эта карточка
    исчезала» — «берут» и «взятых» рекрутер видит только своих (и в счётчиках), руководитель — всех; «Не подходит» — и у
    того, кого берёшь сам: ожидание контактов снимается."""
    enable_search(base)
    search_and_find(base, [base_found(1), base_found(2), base_found(3, access='opened')])
    service = base['service']
    ids = {row['hash']: row['id'] for row in base_rows(base)}

    def listed(user, view='new'):
        return sorted(row['hash'] for row in service.hh_base_list(ctx_of(base, user), HH_OPERATOR, view=view)['items'])

    def counts(user):
        overview = service.hh_base_overview(ctx_of(base, user))
        return next(v['counts'] for v in overview['vacancies'] if v['hh_vacancy_id'] == HH_OPERATOR)

    service.hh_base_take(ctx_of(base, REC1), ids[base_hash(1)])                      # закрытые — ждём контакты
    assert listed(REC1) == [base_hash(1), base_hash(2), base_hash(3)]
    assert listed(REC2) == [base_hash(2), base_hash(3)]                              # у второго — исчез
    assert listed(LEAD_GRANT) == [base_hash(1), base_hash(2), base_hash(3)]
    assert (counts(REC1)['taking'], counts(REC2)['taking'], counts(LEAD_GRANT)['taking']) == (1, 0, 1)
    # Взятого (контакты уже открыты в кабинете моста — карточка сразу) второй не видит и во «Взятых».
    service.hh_base_take(ctx_of(base, REC2), ids[base_hash(3)])
    task = next(t for t in base_tasks(base)['tasks'] if t['kind'] == 'resume' and t['hash'] == base_hash(3))
    base_tasks(base, [{'id': task['id'], 'ok': True, 'resume': {'title': 'Оператор'}, 'access': 'free',
                       'contacts': {'last_name': 'Иванова', 'first_name': 'Анна', 'phones': ['7 707 123 45 63']}}], take=False)
    assert listed(REC2, 'taken') == [base_hash(3)] and listed(REC1, 'taken') == []
    assert listed(LEAD_GRANT, 'taken') == [base_hash(3)]
    assert (counts(REC1)['taken'], counts(REC2)['taken'], counts(LEAD_GRANT)['taken']) == (0, 1, 1)
    # «Не подходит» у своего «берут»: чужому нельзя, своему — можно, ожидание контактов закрыто.
    with pytest.raises(HiringError) as caught:
        service.hh_base_status(ctx_of(base, REC2), ids[base_hash(1)], 'rejected')
    assert caught.value.status == 403
    item = service.hh_base_status(ctx_of(base, REC1), ids[base_hash(1)], 'rejected')
    assert item['status'] == 'rejected'
    with base['db']._get_cursor() as cur:
        assert queries.hh_task_open(cur, 'resume', resume_hash=base_hash(1)) is None
    assert listed(REC2, 'rejected') == [base_hash(1)]                                 # «Не подошли» — общие


def test_hh_base_photos_from_search_and_resume_page(base):
    """Фото кандидата (владелец 26.11.2026: «чтобы подтянулась и аватарка»): портал просит мост приносить фото (photos в
    заданиях), хранит превью из выдачи и со страницы резюме — одно на резюме, во всех вакансиях; у кандидата — признак
    «фото есть», картинку отдаёт сам и только тем, кому открыта «База hh»; не картинку под видом фото не сохраняет."""
    import base64
    jpeg = b'\xff\xd8\xff\xe0' + b'\x07' * 40
    enable_search(base)
    tasks = base_tasks(base)['tasks']
    search = next(task for task in tasks if task['kind'] == 'search')
    assert search['photos'] is True
    photo = {'type': 'image/jpeg', 'data': base64.b64encode(jpeg).decode('ascii')}
    fake = {'type': 'image/jpeg', 'data': base64.b64encode(b'<script>alert(1)</script>').decode('ascii')}
    base_tasks(base, [{'id': search['id'], 'ok': True, 'total': 3,
                       'items': [base_found(1, photo=photo), base_found(2, photo=fake), base_found(3)]}])
    flags = {row['hash']: row['photo'] for row in base_rows(base)}
    assert flags == {base_hash(1): True, base_hash(2): False, base_hash(3): False}
    service = base['service']
    content_type, data, _at = service.hh_base_photo(ctx_of(base, REC1), base_hash(1))
    assert (content_type, data) == ('image/jpeg', jpeg)
    with pytest.raises(HiringError) as caught:
        service.hh_base_photo(ctx_of(base, REC1), base_hash(3))
    assert caught.value.status == 404
    with pytest.raises(HiringError) as caught:
        service.hh_base_photo(ctx_of(base, STRANGER), base_hash(1))
    assert caught.value.status == 403
    # Фото со страницы резюме (найдено до hh/1.5) — когда рекрутер открыл окно.
    row_id = next(row['id'] for row in base_rows(base) if row['hash'] == base_hash(3))
    service.hh_base_get(ctx_of(base, REC1), row_id, refresh=True)
    task = next(t for t in base_tasks(base)['tasks'] if t['kind'] == 'resume')
    assert (task['reason'], task['photos']) == ('view', True)
    base_tasks(base, [{'id': task['id'], 'ok': True, 'reason': 'view', 'resume': {'title': 'Оператор'}, 'access': 'closed',
                       'photo': photo}])
    assert service.hh_base_get(ctx_of(base, REC1), row_id)['photo'] is True


def test_hh_base_phone_from_hh_by_hand(base):
    """Владелец 26.11.2026: «в хед хантере указан один номер а в карточки передается другой номер». Открытый рекрутером
    под своей учёткой hh номер мост не видит (урезанный показ — phones_hidden): заметка «ещё не открыты», а не «нет
    казахстанского»; рекрутер вставляет номер сам — карточка «В работе» с ним. У взятого раньше с номером, собранным из
    урезанного показа, — номер в карточке заменяется, с записью в ленте; чужой номер открытой карточки — нельзя."""
    enable_search(base)
    search_and_find(base, [base_found(1, access='free'), base_found(2, access='free')])
    service = base['service']
    ids = {row['hash']: row['id'] for row in base_rows(base)}
    service.hh_base_take(ctx_of(base, REC1), ids[base_hash(1)])
    # «Без списания» — тоже не сразу: номер на hh урезан, пока не нажали «Показать телефон».
    assert [t for t in base_tasks(base)['tasks'] if t['kind'] == 'resume'] == []
    base['clock'].now = BASE_NOW + timedelta(seconds=21)
    task = next(t for t in base_tasks(base)['tasks'] if t['kind'] == 'resume')
    base_tasks(base, [{'id': task['id'], 'ok': True, 'reason': 'contacts', 'resume': {'title': 'Оператор'}, 'access': 'free',
                       'contacts': {'last_name': 'Иванова', 'first_name': 'Анна', 'phones': [], 'phones_hidden': True}}],
               take=False)
    item = service.hh_base_get(ctx_of(base, REC1), ids[base_hash(1)])
    assert (item['status'], item['contacts_note'], item['name']) == ('taking', 'Контакты на hh ещё не открыты', 'Иванова Анна')
    with pytest.raises(HiringError) as caught:
        service.hh_base_set_phone(ctx_of(base, REC1), ids[base_hash(1)], {'phone': '123'})
    assert caught.value.code == 'HIRING_BAD_PHONE'
    with pytest.raises(HiringError) as caught:
        service.hh_base_set_phone(ctx_of(base, REC2), ids[base_hash(1)], {'phone': '+7 707 123 45 61'})
    assert caught.value.status == 403
    item = service.hh_base_set_phone(ctx_of(base, REC1), ids[base_hash(1)], {'phone': '8 (707) 123-45-61'})
    assert (item['status'], item['take_outcome']) == ('taken', 'created')
    with base['db']._get_cursor() as cur:
        card = queries.get_card(cur, item['card_id'])
        assert (card['phone'], card['full_name'], card['stage'], card['recruiter_id']) == (
            '+77071234561', 'Иванова Анна', 'in_work', REC1)
        assert queries.hh_task_open(cur, 'resume', resume_hash=base_hash(1)) is None
    # Взятый 26.11 с номером из урезанного показа «+7 776 622-» → «+7 776 7776622»: в «Базе hh» — признак, номер с hh
    # заменяет его в карточке.
    service.hh_base_take(ctx_of(base, REC1), ids[base_hash(2)])
    glued = service.hh_base_set_phone(ctx_of(base, REC1), ids[base_hash(2)], {'phone': '+7 776 777 66 22'})
    assert glued['card_phone_suspect'] is True and 'phone' not in glued['known']
    with pytest.raises(HiringError) as caught:
        service.hh_base_set_phone(ctx_of(base, REC1), ids[base_hash(2)], {'phone': '+77071234561'})
    assert caught.value.code == 'HIRING_PHONE_TAKEN' and caught.value.status == 409
    fixed = service.hh_base_set_phone(ctx_of(base, REC1), ids[base_hash(2)], {'phone': '+7 776 622 33 44'})
    assert fixed['card_phone_suspect'] is False
    with base['db']._get_cursor() as cur:
        card = queries.get_card(cur, fixed['card_id'])
        assert card['phone'] == '+77766223344'
        touches = [t for t in queries.card_touches(cur, card['id']) if t['result'] == 'hh_base_phone']
        assert len(touches) == 1 and 'был +7 776 777 66 22, стал +7 776 622 33 44' in touches[0]['body']


def test_hh_base_take_locks_every_row_of_the_resume(base):
    """Один кандидат найден поиском двух вакансий: второй рекрутер, нажавший «Взять» в другой вакансии, получает
    «уже берёт» — строки резюме под замком разом."""
    enable_search(base)
    enable_search(base, vacancy=HH_SUPERVISOR)
    tasks = [task for task in base_tasks(base)['tasks'] if task['kind'] == 'search']
    base_tasks(base, [{'id': task['id'], 'ok': True, 'total': 1, 'items': [base_found(1)]} for task in tasks])
    operator = base_rows(base)[0]['id']
    supervisor = base_rows(base, vacancy=HH_SUPERVISOR)[0]['id']
    base['service'].hh_base_take(ctx_of(base, REC1), operator)
    with pytest.raises(HiringError) as caught:
        base['service'].hh_base_take(ctx_of(base, REC2), supervisor)
    assert caught.value.status == 409 and 'Первый Рекрутер' in caught.value.message


def test_hh_base_search_settings_and_first_search(base):
    """Поиск включает руководитель: портрет и ключевые слова обязательны; первый поиск — сразу, за 30 дней по
    релевантности, в регионе вакансии; рекрутер настраивать не может и портрета не видит."""
    service = base['service']
    with pytest.raises(HiringError) as caught:
        service.hh_search_save(ctx_of(base, REC1), HH_OPERATOR, {'enabled': True, 'portrait': PORTRAIT, 'keywords': ['x']})
    assert caught.value.status == 403
    with pytest.raises(HiringError) as caught:
        service.hh_search_save(ctx_of(base, LEAD_GRANT), HH_OPERATOR, {'enabled': True, 'portrait': PORTRAIT, 'keywords': []})
    assert 'ключевое слово' in caught.value.message
    with pytest.raises(HiringError) as caught:
        service.hh_search_save(ctx_of(base, LEAD_GRANT), '999', {'enabled': False, 'keywords': ['x']})
    assert caught.value.status == 404
    overview = enable_search(base, keywords=['оператор call-центра', '"оператор колл-центра"', 'Оператор call-центра'])
    operator = next(v for v in overview['vacancies'] if v['hh_vacancy_id'] == HH_OPERATOR)
    assert (operator['enabled'], operator['keywords'], operator['portrait']) == (
        True, ['оператор call-центра', 'оператор колл-центра'], PORTRAIT)
    assert operator['running'] is True                           # первый поиск поставлен сразу
    tasks = base_tasks(base)['tasks']
    assert len(tasks) == 1 and tasks[0]['kind'] == 'search' and tasks[0]['vacancy_id'] == HH_OPERATOR
    assert tasks[0]['params']['text'] == '"оператор call-центра" OR "оператор колл-центра"'
    assert (tasks[0]['params']['area'], tasks[0]['params']['search_period'], tasks[0]['params']['order_by']) == (
        '160', '30', 'relevance')
    assert tasks[0]['pages'] == 5 and tasks[0]['stop_before'] is None
    assert tasks[0]['params']['pos'] == 'position'                # ищем в названии резюме, не по всему тексту
    assert base_tasks(base)['tasks'] == []                       # отданное задание второй раз не уходит
    view = service.hh_base_overview(ctx_of(base, REC1))
    assert [v['hh_vacancy_id'] for v in view['vacancies']] == [HH_OPERATOR] and view['vacancies'][0]['portrait'] is None
    assert view['can_manage'] is False and view['bridge']['ready'] is False      # мост ещё hh/1.0.0


def test_hh_base_search_results_scored_and_listed(base):
    """Найденное — в базу, новые считаются; балл ставит ИИ по портрету, в запрос не уходят ни почта, ни телефон;
    следующий поиск — свежие за 3 дня до уже виденных; повтор того же резюме — не новый; вечером автопоиска нет."""
    enable_search(base)
    search = search_and_find(base, [base_found(1), base_found(2, access='free'), {'hash': 'не-хеш'}])
    rows = base_rows(base)
    assert sorted((r['hash'], r['score'], r['score_basis'], r['access']) for r in rows) == [
        (base_hash(1), 90, 'snippet', 'closed'), (base_hash(2), 90, 'snippet', 'free')]
    assert rows[0]['verdict'] == 'Подходит по опыту' and rows[0]['experience_text'] == '1 год 2 мес.'
    vacancy, portrait, candidates = base['scorer'].calls[0]
    assert (vacancy, portrait) == ('Оператор call-центра', PORTRAIT)
    text = '\n'.join(text for _key, text in candidates)
    assert 'Оператор call-центра' in text and 'краткая карточка' in text
    assert 'почта' not in text and '+7701' not in text
    with base['db']._get_cursor() as cur:
        search_row = queries.hh_search_get(cur, HH_OPERATOR)
        cur.execute("SELECT outcome FROM hiring_hh_tasks WHERE id = %s", (int(search['id']),))
        assert cur.fetchone()[0] == 'ok'
    assert (search_row['last_total'], search_row['last_found'], search_row['last_new'], search_row['runs']) == (6472, 2, 2, 1)
    base['clock'].now = BASE_NOW + timedelta(hours=3)
    tasks = [task for task in base_tasks(base)['tasks'] if task['kind'] == 'search']
    assert tasks[0]['params']['order_by'] == 'publication_time' and tasks[0]['params']['search_period'] == '3'
    assert tasks[0]['stop_before'] == '2026-11-24T11:00:00+05:00' and tasks[0]['pages'] == 3
    base_tasks(base, [{'id': tasks[0]['id'], 'ok': True, 'total': 6480, 'items': [base_found(1), base_found(3)]}])
    with base['db']._get_cursor() as cur:
        assert queries.hh_search_get(cur, HH_OPERATOR)['last_new'] == 1
    assert len(base_rows(base)) == 3
    base['clock'].now = datetime(2026, 11, 25, 20, 30)
    assert [task for task in base_tasks(base)['tasks'] if task['kind'] == 'search'] == []


def test_hh_base_view_refreshes_resume_and_rescores(base):
    """Рекрутер открыл резюме — мост перечитывает его на hh (владелец: «обновление резюмешки в момент просмотра»):
    полное резюме во все строки этого резюме, балл ставится заново по полному; повторное открытие в ближайшие
    10 минут hh не дёргает; контакты при просмотре не берутся."""
    enable_search(base)
    search_and_find(base, [base_found(1)])
    row_id = base_rows(base)[0]['id']
    item = base['service'].hh_base_get(ctx_of(base, REC1), row_id, refresh=True)
    assert item['refreshing'] is True and item['has_full'] is False and item['resume']['title'] == 'Оператор call-центра'
    tasks = [task for task in base_tasks(base)['tasks'] if task['kind'] == 'resume']
    assert tasks == [{'id': tasks[0]['id'], 'kind': 'resume', 'hash': base_hash(1), 'reason': 'view', 'photos': True}]
    full = {'title': 'Оператор call-центра', 'languages': [{'title': 'Казахский', 'degree': 'b2'}],
            'experience': [{'company': 'ТОО Ромашка', 'position': 'Оператор', 'description': 'Входящие звонки'}],
            'email': 'скрыто@hh.kz'}
    base_tasks(base, [{'id': tasks[0]['id'], 'ok': True, 'kind': 'resume', 'resume': full, 'access': 'closed',
                       'contacts': {'phones': ['+77010000001']}}])
    item = base['service'].hh_base_get(ctx_of(base, REC1), row_id, refresh=True)
    assert item['has_full'] is True and item['refreshing'] is False
    assert item['resume']['languages'] == [{'title': 'Казахский', 'level': 'B2 — средне-продвинутый'}]
    assert 'email' not in item['resume']
    assert (item['score'], item['score_basis']) == (75, 'full')              # балл заново — по полному резюме
    assert 'Казахский' in base['scorer'].calls[-1][2][0][1]
    assert [t for t in base_tasks(base)['tasks'] if t['kind'] == 'resume'] == []    # свежее — hh не трогаем
    with base['db']._get_cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM hiring_hh_resumes WHERE status <> 'new' OR card_id IS NOT NULL")
        assert cur.fetchone()[0] == 0


def test_hh_base_take_waits_for_contacts_then_card_in_work(base):
    """«Взять в работу»: пока рекрутер не открыл контакты на hh — заметка и следующая проверка через минуту; контакты
    пришли — карточка с источником «База HeadHunter» сразу «В работе» у нажавшего, второй рекрутер взять его не может,
    в колоколе — уведомление, у карточки — резюме из базы."""
    enable_search(base)
    search_and_find(base, [base_found(1)])
    row_id = base_rows(base)[0]['id']
    service = base['service']
    with pytest.raises(HiringError):
        service.hh_base_take(ctx_of(base, TRAINER), row_id)
    item = service.hh_base_take(ctx_of(base, REC1), row_id)
    assert item['status'] == 'taking' and item['status_by_name'] == 'Первый Рекрутер'
    with pytest.raises(HiringError) as caught:
        service.hh_base_take(ctx_of(base, REC2), row_id)
    assert 'Первый Рекрутер' in caught.value.message
    # Контакты закрыты — рекрутер открывает их на hh сам: сразу мост резюме не читает, первая проверка — через 20 с
    # (или когда рекрутер вернётся во вкладку iCORE — «Проверить»).
    assert [t for t in base_tasks(base)['tasks'] if t['kind'] == 'resume'] == []
    base['clock'].now = BASE_NOW + timedelta(seconds=21)
    task = next(t for t in base_tasks(base)['tasks'] if t['kind'] == 'resume')
    assert task['reason'] == 'contacts'
    base_tasks(base, [{'id': task['id'], 'ok': True, 'resume': {'title': 'Оператор'}, 'access': 'closed', 'contacts': None}])
    item = service.hh_base_get(ctx_of(base, REC1), row_id)
    assert item['status'] == 'taking' and item['contacts_note'] == 'Контакты на hh ещё не открыты'
    assert [t for t in base_tasks(base)['tasks'] if t['kind'] == 'resume'] == []      # следующая проверка — через минуту
    base['clock'].now = BASE_NOW + timedelta(seconds=61)
    task = next(t for t in base_tasks(base)['tasks'] if t['kind'] == 'resume')
    assert task['reason'] == 'contacts'
    base_tasks(base, [{'id': task['id'], 'ok': True, 'resume': {'title': 'Оператор'}, 'access': 'opened',
                       'contacts': {'last_name': 'Иванова', 'first_name': 'Анна', 'middle_name': None,
                                    'phones': ['7 (707) 123-45-67'], 'email': 'anna@example.kz'}}])
    item = service.hh_base_get(ctx_of(base, REC1), row_id)
    assert (item['status'], item['take_outcome']) == ('taken', 'created') and item['card_id']
    with base['db']._get_cursor() as cur:
        card = queries.get_card(cur, item['card_id'])
        assert (card['source_code'], card['kind'], card['stage'], card['recruiter_id']) == ('hh_base', 'contact', 'in_work', REC1)
        assert (card['full_name'], card['phone'], card['city']) == ('Иванова Анна', '+77071234567', 'Алматы')
        assert card['platform_ref'] == 'https://hh.kz/resume/%s' % base_hash(1)
        assert card['vacancy_text'] == 'Оператор call-центра' and card['comment'] == 'Почта с hh: anna@example.kz'
        assert [t['result'] for t in queries.card_touches(cur, card['id'])] == ['hh_base']
        assert [s['stage'] for s in queries.card_stages(cur, card['id'])] == ['contacts', 'in_work']
        entries = hh_base.card_entries(queries.hh_card_base_resumes(cur, card['id']))
        # Полное резюме пришло, пока ждали контакты, — балл уже по нему.
        assert entries[0]['resume']['title'] == 'Оператор' and entries[0]['source'] == 'base' and entries[0]['score'] == 75
        cur.execute("SELECT title FROM hiring_notifications WHERE user_id = %s AND kind = 'hh_base'", (REC1,))
        assert cur.fetchall() == [('Контакты из базы hh: №%s · Иванова Анна' % card['candidate_no'],)]
    assert base_rows(base) == []
    taken = service.hh_base_list(ctx_of(base, REC1), HH_OPERATOR, view='taken')['items']
    assert taken[0]['known']['card_id'] == item['card_id'] and taken[0]['known']['recruiter_name'] == 'Первый Рекрутер'
    assert taken[0]['name'] == 'Иванова Анна'          # имя из контактов — подпись карточки «Базы hh»


def test_hh_base_take_known_candidates(base):
    """Кандидат уже откликался и стал карточкой — «Взять в работу» отказывает (платить за контакты незачем);
    телефон из базы совпал с открытой карточкой — повторное обращение в ней, новой нет."""
    world = base
    world['clock'].now = HH_NOW
    hh_track(world, HH_OPERATOR)
    hh_push(world, [hh_item(31, '+7 701 555 03 31', resume_hash=base_hash(1))])
    world['clock'].now = BASE_NOW
    enable_search(world)
    search_and_find(world, [base_found(1), base_found(2)])
    rows = {row['hash']: row for row in base_rows(world)}
    assert rows[base_hash(1)]['known']['how'] == 'response' and rows[base_hash(2)]['known'] is None
    with pytest.raises(HiringError) as caught:
        world['service'].hh_base_take(ctx_of(world, REC1), rows[base_hash(1)]['id'])
    assert caught.value.code == 'HIRING_HH_IN_FUNNEL'
    world['service'].hh_base_take(ctx_of(world, REC2), rows[base_hash(2)]['id'])
    world['service'].hh_base_check(ctx_of(world, REC2), rows[base_hash(2)]['id'])      # вернулся во вкладку iCORE
    task = next(t for t in base_tasks(world)['tasks'] if t['kind'] == 'resume' and t['hash'] == base_hash(2))
    base_tasks(world, [{'id': task['id'], 'ok': True, 'access': 'free',
                        'contacts': {'first_name': 'Анна', 'phones': ['+7 701 555 03 31']}}])
    item = world['service'].hh_base_get(ctx_of(world, REC2), rows[base_hash(2)]['id'])
    assert (item['status'], item['take_outcome']) == ('taken', 'repeat')
    assert item['contacts_note'].startswith('Кандидат уже в воронке: карточка №')
    with world['db']._get_cursor() as cur:
        card = queries.open_card_by_phone(cur, '+77015550331')
        assert card['source_code'] == 'hh' and card['id'] == item['card_id']        # карточка отклика, новой нет
        cur.execute("SELECT COUNT(*) FROM hiring_cards")
        assert cur.fetchone()[0] == 1


def test_hh_base_tasks_trouble_gone_reject_and_failures(base):
    """Вход в hh потерян — задание ждёт 15 минут и уходит снова; резюме удалено — заметка; «Не подходит» и вернуть;
    ИИ лежит — попытка засчитана, после трёх — без балла с причиной; файл под «Базой HeadHunter» не загрузить."""
    world = base
    enable_search(world)
    search = next(t for t in base_tasks(world)['tasks'] if t['kind'] == 'search')
    base_tasks(world, [{'id': search['id'], 'ok': False, 'trouble': 'login_required', 'error': 'hh отправил на вход'}])
    assert base_tasks(world)['tasks'] == []
    world['clock'].now = BASE_NOW + timedelta(minutes=5)
    assert base_tasks(world)['tasks'] == []                    # вход потерян — не через 2 минуты, как сбой, а через 15
    world['clock'].now = BASE_NOW + timedelta(minutes=16)
    retry = base_tasks(world)['tasks']
    assert [t['id'] for t in retry] == [search['id']]
    world['scorer'].fail = True
    base_tasks(world, [{'id': search['id'], 'ok': True, 'total': 1, 'items': [base_found(1)]}])
    row = base_rows(world)[0]
    assert row['score'] is None and row['scoring'] is True
    for _ in range(2):
        world['service'].hh_base_score_pending()
    row = base_rows(world)[0]
    assert row['scoring'] is False and row['score_error'] == 'ИИ сейчас недоступен'
    world['service'].hh_base_get(ctx_of(world, REC1), row['id'], refresh=True)
    task = next(t for t in base_tasks(world)['tasks'] if t['kind'] == 'resume')
    base_tasks(world, [{'id': task['id'], 'ok': False, 'gone': True, 'error': 'hh ответил 404'}])
    assert world['service'].hh_base_get(ctx_of(world, REC1), row['id'])['contacts_note'] == 'Резюме скрыто или удалено на hh'
    item = world['service'].hh_base_status(ctx_of(world, REC1), row['id'], 'rejected')
    assert item['status'] == 'rejected' and base_rows(world) == []
    assert world['service'].hh_base_list(ctx_of(world, REC1), HH_OPERATOR, view='rejected')['total'] == 1
    world['service'].hh_base_status(ctx_of(world, REC2), row['id'], 'new')
    assert len(base_rows(world)) == 1
    with pytest.raises(HiringError) as caught:
        world['service'].upload_contacts(ctx_of(world, LEAD_GRANT), b'phone\n87011234567\n', 'base.csv',
                                         world['sources']['hh_base']['id'])
    assert 'заполняется сам' in caught.value.message


def test_hh_base_run_now_and_new_source(base):
    """«Искать сейчас» — и рекрутер; не чаще раза в 10 минут; у выключенного поиска — отказ. Источник «База HeadHunter»
    — контакты, долит в справочник один раз."""
    world = base
    source = world['sources']['hh_base']
    assert (source['name'], source['kind'], source['platform'], source['color']) == ('База HeadHunter', 'contacts', 'hh', 'orange')
    with pytest.raises(HiringError) as caught:
        world['service'].hh_search_run_now(ctx_of(world, REC1), HH_OPERATOR)
    assert caught.value.code == 'HIRING_HH_SEARCH_OFF'
    enable_search(world)
    search_and_find(world, [base_found(1)])
    with pytest.raises(HiringError) as caught:
        world['service'].hh_search_run_now(ctx_of(world, REC1), HH_OPERATOR)
    assert caught.value.code == 'HIRING_HH_SEARCH_SOON'
    world['clock'].now = BASE_NOW + timedelta(minutes=11)
    overview = world['service'].hh_search_run_now(ctx_of(world, REC1), HH_OPERATOR)
    assert overview['vacancies'][0]['running'] is True
    task = next(t for t in base_tasks(world)['tasks'] if t['kind'] == 'search')
    assert task['params']['order_by'] == 'publication_time'


def test_hh_base_background_reads_are_paced(base):
    """Полные резюме сильных кандидатов мост дочитывает сам, но не залпом: планировщик — раз в минуту и не больше трёх
    за проход, мосту — по одному за заход; «Взять в работу» по резюме, которое мост как раз читает для балла, уходит
    заново со своим сроком (контакты закрыты — через 20 с), а запоздалый результат чтения для балла задание не
    закрывает."""
    world = base
    enable_search(world)
    search_and_find(world, [base_found(n) for n in range(1, 9)])          # 8 сильных по краткой карточке
    assert [t for t in base_tasks(world)['tasks'] if t['kind'] == 'resume'] == []      # в ту же минуту — ничего
    world['clock'].now = BASE_NOW + timedelta(minutes=1)
    rounds = [[t for t in base_tasks(world)['tasks'] if t['kind'] == 'resume'] for _ in range(4)]
    assert [len(found) for found in rounds] == [1, 1, 1, 0]                 # три за минуту, по одному за заход
    background = [task for found in rounds for task in found]
    assert {t['reason'] for t in background} == {'score'}
    world['clock'].now = BASE_NOW + timedelta(minutes=2)
    # Рекрутер берёт кандидата, чьё резюме мост сейчас читает для балла.
    reading = background[0]
    row = next(r for r in base_rows(world) if r['hash'] == reading['hash'])
    world['service'].hh_base_take(ctx_of(world, REC1), row['id'])
    assert [t for t in base_tasks(world)['tasks'] if t['hash'] == reading['hash']] == []   # закрытые — не сразу
    # Запоздалый результат чтения для балла: резюме берём, задание не закрываем.
    base_tasks(world, [{'id': reading['id'], 'ok': True, 'reason': 'score', 'resume': {'title': 'Оператор'},
                        'access': 'closed'}])
    world['clock'].now = BASE_NOW + timedelta(minutes=2, seconds=21)
    again = [t for t in base_tasks(world)['tasks'] if t['hash'] == reading['hash']]
    assert [(t['id'], t['reason']) for t in again] == [(reading['id'], 'contacts')]
    with world['db']._get_cursor() as cur:
        cur.execute("SELECT done_at IS NULL FROM hiring_hh_tasks WHERE id = %s", (int(reading['id']),))
        assert cur.fetchone()[0] is True
        assert queries.hh_resume_get(cur, row['id'])['resume'] == hh.clean_resume({'title': 'Оператор'})


def test_hh_base_scoring_claims_rows_across_processes(base):
    """В облаке на /api отвечают несколько копий портала, и каждая после приёма резюме запускает оценку: строки, взятые
    на оценку одной копией, другая не берёт (одно резюме — один запрос к ИИ), брошенные — через 5 минут снова; ИИ
    упал посреди прогона — непройденные пачки возвращаются в очередь без попытки."""
    world = base
    world['scorer'].fail = True
    enable_search(world)
    search_and_find(world, [base_found(n) for n in range(1, 19)])          # 18 резюме — три пачки по 8
    with world['db']._get_cursor() as cur:
        cur.execute("SELECT score_tries, COUNT(*) FROM hiring_hh_resumes GROUP BY score_tries ORDER BY 1")
        tries = cur.fetchall()
        cur.execute("SELECT COUNT(*) FROM hiring_hh_resumes WHERE scoring_at IS NOT NULL")
        claimed = cur.fetchone()[0]
    assert tries == [(0, 10), (1, 8)] and claimed == 0      # упала первая пачка; две другие — назад в очередь, без попытки
    with world['db']._get_cursor() as cur:
        first = queries.hh_resumes_claim_for_score(cur, 50, BASE_NOW, BASE_NOW - timedelta(minutes=5))
    with world['db']._get_cursor() as cur:
        second = queries.hh_resumes_claim_for_score(cur, 50, BASE_NOW, BASE_NOW - timedelta(minutes=5))
    assert len(first) == 18 and second == []                 # другая копия портала их не возьмёт
    assert {row['portrait'] for row in first} == {PORTRAIT}
    later = BASE_NOW + timedelta(minutes=6)
    with world['db']._get_cursor() as cur:
        again = queries.hh_resumes_claim_for_score(cur, 50, later, later - timedelta(minutes=5))
    assert len(again) == 18                                   # брошенные — снова в очереди
    world['scorer'].fail = False
    world['clock'].now = later + timedelta(minutes=6)
    assert world['service'].hh_base_score_pending() == 18
    with world['db']._get_cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM hiring_hh_resumes WHERE score IS NOT NULL AND scoring_at IS NULL")
        assert cur.fetchone()[0] == 18


# ─── Оценка рекрутера и дообучение балла (задача IC-5, 01.12.2026) ───────────────

def rate(world, user, row_id, rating, reasons=(), comment=None):
    return world['service'].hh_base_rate(ctx_of(world, user), row_id,
                                         {'rating': rating, 'reasons': list(reasons), 'comment': comment})


def base_row(world, row_id):
    with world['db']._get_cursor() as cur:
        return queries.hh_resume_get(cur, row_id)


def base_ids(world, count):
    """id строк резюме 1…count по номеру резюме (base_found(n))."""
    with world['db']._get_cursor() as cur:
        cur.execute("SELECT resume_hash, id FROM hiring_hh_resumes WHERE hh_vacancy_id = %s", (int(HH_OPERATOR),))
        by_hash = dict(cur.fetchall())
    return [by_hash[base_hash(n)] for n in range(1, count + 1)]


def test_hh_base_rating_like_dislike_with_reason(base):
    """Задача IC-5: «Подходит» и «Не подходит» — с обязательной причиной (из списка или своими словами, «Другое» — только
    словами); «Не подходит» уводит в «Не подошли», пустая оценка возвращает в список; дописанная причина не сдвигает
    момент и балл оценки; «Взять в работу» — само «Подходит», отмена взятия его снимает, а свой «Подходит», поставленный
    раньше, остаётся; у взятого — только «Подходит» с комментарием; вкладка до IC-5 ставит «Не подходит» без причины;
    чужого «берут» не оценить; фраза ИИ «почему такой балл» (verdict) — на месте."""
    enable_search(base)
    search_and_find(base, [base_found(n) for n in range(1, 7)])
    one, two, three, four, five, six = base_ids(base, 6)
    service = base['service']
    overview = service.hh_base_overview(ctx_of(base, REC1))
    assert [item['code'] for item in overview['feedback']['reasons']][-1] == 'other'
    assert (overview['feedback']['selected_min'], overview['feedback']['target']) == (70, 95)
    for payload in ({'rating': 'unfit'}, {'rating': 'unfit', 'reasons': ['other']}, {'rating': 'nope'},
                    {'rating': 'unfit', 'comment': 'нет'}):
        with pytest.raises(HiringError) as caught:
            service.hh_base_rate(ctx_of(base, REC1), one, payload)
        assert caught.value.code == 'HIRING_HH_BAD_FEEDBACK' and caught.value.status == 400
    with pytest.raises(HiringError) as caught:
        rate(base, STRANGER, one, 'fit')
    assert caught.value.status == 403
    base['clock'].now = BASE_NOW + timedelta(minutes=5)
    item = rate(base, REC1, one, 'unfit', ['other_field', 'bogus'], 'Только склад, с клиентами не работал')
    assert (item['status'], item['rating'], item['rating_reasons'], item['rating_comment'], item['rating_source'],
            item['rating_by_name'], item['verdict']) == (
        'rejected', 'unfit', ['other_field'], 'Только склад, с клиентами не работал', 'reject', 'Первый Рекрутер',
        'Подходит по опыту')
    # Дописали причину позже — оценка та же: момент и балл оценки прежние, кто правил — последний.
    base['clock'].now = BASE_NOW + timedelta(hours=2)
    rate(base, REC2, one, 'unfit', ['other_field', 'salary'])
    row = base_row(base, one)
    assert (row['rating_at'], row['rating_score'], row['rating_basis'], row['rating_reasons'], row['rating_by_name'],
            row['rating_comment']) == (BASE_NOW + timedelta(minutes=5), 90, 'snippet', ['other_field', 'salary'],
                                       'Второй Рекрутер', None)
    rejected = service.hh_base_list(ctx_of(base, REC1), HH_OPERATOR, view='rejected')['items']
    assert [(r['hash'], r['rating_reasons']) for r in rejected] == [(base_hash(1), ['other_field', 'salary'])]
    # «Подходит» — кандидат остаётся в «Новых»; пустой оценкой — снимается.
    item = rate(base, REC1, two, 'fit', comment='Хорошая речь')
    assert (item['status'], item['rating'], item['rating_source'], item['rating_comment']) == (
        'new', 'fit', 'like', 'Хорошая речь')
    assert rate(base, REC1, two, None)['rating'] is None
    # Пустая оценка у отклонённого — назад в список, без оценки.
    item = rate(base, REC1, one, None)
    assert (item['status'], item['rating'], item['rating_reasons'], item['rating_at']) == ('new', None, [], None)
    # «Подходит» отклонённому — тоже назад в список.
    rate(base, REC1, six, 'unfit', ['salary'])
    item = rate(base, REC1, six, 'fit')
    assert (item['status'], item['rating'], item['rating_reasons']) == ('new', 'fit', [])
    # «Взять в работу» — «Подходит» само.
    item = service.hh_base_take(ctx_of(base, REC1), three)
    assert (item['rating'], item['rating_source']) == ('fit', 'take')
    with pytest.raises(HiringError) as caught:
        rate(base, REC2, three, 'unfit', ['salary'])                   # чужого «берут» — нельзя
    assert caught.value.status == 403
    with pytest.raises(HiringError) as caught:
        rate(base, REC1, three, None)                                   # снять — только «Отменить»
    assert caught.value.status == 409
    item = rate(base, REC1, three, 'fit', comment='Звонила — понравилась')
    assert (item['rating_source'], item['rating_comment']) == ('take', 'Звонила — понравилась')
    item = service.hh_base_status(ctx_of(base, REC1), three, 'new')     # «Отменить» — «Подходит» от взятия уходит
    assert (item['status'], item['rating']) == ('new', None)
    rate(base, REC1, four, 'fit', comment='Беру')
    item = service.hh_base_take(ctx_of(base, REC1), four)
    assert (item['rating'], item['rating_source'], item['rating_comment']) == ('fit', 'like', 'Беру')
    assert service.hh_base_status(ctx_of(base, REC1), four, 'new')['rating'] == 'fit'   # свой «Подходит» — остаётся
    # «Не подходит» у своего «берут» — ожидание контактов снимается.
    service.hh_base_take(ctx_of(base, REC1), four)
    item = rate(base, REC1, four, 'unfit', ['schedule'])
    assert (item['status'], item['rating'], item['rating_source']) == ('rejected', 'unfit', 'reject')
    with base['db']._get_cursor() as cur:
        assert queries.hh_task_open(cur, 'resume', resume_hash=base_hash(4)) is None
    # Вкладка до IC-5: «Не подходит» без причины.
    item = service.hh_base_status(ctx_of(base, REC2), five, 'rejected')
    assert (item['status'], item['rating'], item['rating_source'], item['rating_reasons']) == (
        'rejected', 'unfit', 'quick', [])
    # Взятому (карточка в воронке) — только «Подходит».
    with base['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_hh_resumes SET status = 'taken', status_by = %s WHERE id = %s", (REC1, three))
    with pytest.raises(HiringError) as caught:
        rate(base, REC1, three, 'unfit', ['salary'])
    assert caught.value.status == 409
    assert rate(base, REC1, three, 'fit', comment='В воронке')['rating'] == 'fit'


class _Learner:
    """ИИ-двойник дообучения: отдаёт заданные уточнения как есть (чистит их сервер) и запоминает, что ему показали."""

    def __init__(self, lessons):
        self.lessons = lessons
        self.calls = []
        self.fail = False

    def __call__(self, vacancy, portrait, examples, current, blocked, labels=None):
        self.calls.append({'vacancy': vacancy, 'portrait': portrait, 'examples': examples, 'current': current,
                           'blocked': blocked, 'labels': labels})
        if self.fail:
            from hiring import hh_ai
            raise hh_ai.HhAiError('ИИ сейчас недоступен')
        return (list(self.lessons), 'Добавлено правило про склад',
                {'model': 'gemini-test', 'ms': 7, 'tokens_in': 900, 'tokens_out': 80})


STORE = 'Опыт только на складе, без работы с клиентами — не подходит'
PHONE_SALES = 'Опыт продаж по телефону — подходит'


def test_hh_base_learning_from_ratings_rescores_top(base):
    """Задача IC-5: «На основании обратной связи автоматически корректировать критерии отбора… учитывая только
    профессиональные требования». Сторож: решения до IC-5 — оценками (взяли — «Подходит», «Не подходит» без причины —
    legacy); набралось LEARN_MIN — ИИ учится на них (в примерах ни возраста, ни пола), правило о личном не проходит;
    уточнения идут в запрос балла, верх «Новых» оценивается заново (старый балл виден до нового). Дальше — не чаще
    LEARN_GAP и только с новыми оценками; руководитель убирает уточнение — ИИ его больше не вернёт; ИИ не ответил —
    ошибка видна, повтор не раньше LEARN_GAP; рекрутеру «Обновить сейчас» и правка уточнений недоступны."""
    learner = _Learner([{'kind': 'unfit', 'text': STORE, 'support': 6},
                        {'kind': 'unfit', 'text': 'Кандидаты старше 45 лет не подходят', 'support': 9},
                        {'kind': 'fit', 'text': PHONE_SALES, 'support': 3}])
    service = base['service']
    service._hh_learner = learner
    enable_search(base)
    search_and_find(base, [base_found(n) for n in range(1, 41)])
    ids = base_ids(base, 40)
    with base['db']._get_cursor() as cur:
        # Решения до IC-5: 12 «Не подходит» без причины, 5 взяты в работу; у новых — баллы от 88 вниз по 2.
        cur.execute("UPDATE hiring_hh_resumes SET status = 'rejected', status_by = %s, status_by_name = 'Первый Рекрутер', "
                    "status_at = %s WHERE id = ANY(%s)", (REC1, BASE_NOW + timedelta(minutes=30), ids[:12]))
        cur.execute("UPDATE hiring_hh_resumes SET status = 'taken', status_by = %s, status_at = %s WHERE id = ANY(%s)",
                    (REC2, BASE_NOW + timedelta(minutes=40), ids[12:17]))
        for offset, row_id in enumerate(ids[17:]):
            cur.execute("UPDATE hiring_hh_resumes SET score = %s WHERE id = %s", (88 - 2 * offset, row_id))
    calls_before = len(base['scorer'].calls)
    base['clock'].now = BASE_NOW + timedelta(hours=1)
    service.hh_base_sweep()
    with base['db']._get_cursor() as cur:
        cur.execute("SELECT rating, rating_source, COUNT(*), MIN(rating_score) FROM hiring_hh_resumes "
                    "WHERE rating IS NOT NULL GROUP BY 1, 2 ORDER BY 1")
        assert cur.fetchall() == [('fit', 'take', 5, 90), ('unfit', 'legacy', 12, 90)]
    assert len(learner.calls) == 1
    call = learner.calls[0]
    assert (call['vacancy'], call['portrait'], call['current'], call['blocked']) == ('Оператор call-центра', PORTRAIT, [], [])
    assert len(call['examples']) == 17
    texts = [hh_base.example_text(number, row) for number, row in enumerate(call['examples'], start=1)]
    assert all('О кандидате: Алматы' in text and 'лет' not in text and 'женщина' not in text for text in texts)
    assert sum('(причина не указана)' in text for text in texts) == 12
    with base['db']._get_cursor() as cur:
        search = queries.hh_search_get(cur, HH_OPERATOR)
        cur.execute("SELECT version, kind, jsonb_array_length(lessons) FROM hiring_hh_lessons_log")
        assert cur.fetchall() == [(1, 'auto', 2)]
    assert [item['text'] for item in search['lessons']] == [STORE, PHONE_SALES]       # о возрасте — не прошло
    assert (search['lessons_version'], search['lessons_at'], search['learning_at']) == (1, base['clock'].now, None)
    assert (search['lessons_meta']['rated'], search['lessons_meta']['fit'], search['lessons_meta']['note']) == (
        17, 5, 'Добавлено правило про склад')
    # Верх «Новых» (балл от 50, не оценённые) — заново, с уточнениями; ниже 50 — не трогаем.
    rescored = base['scorer'].calls[calls_before:]
    assert sum(len(candidates) for _v, _p, candidates in rescored) == 20          # 88, 86 … 50 — двадцать строк из 23
    assert base['scorer'].lessons_seen[-1] == search['lessons']
    with base['db']._get_cursor() as cur:
        cur.execute("SELECT COUNT(*) FILTER (WHERE score_data->>'again' = 'true' AND score_data->>'lv' = '1'), "
                    "COUNT(*) FILTER (WHERE rescore), COUNT(*) FILTER (WHERE score < 50) "
                    "FROM hiring_hh_resumes WHERE status = 'new'")
        assert cur.fetchone() == (20, 0, 3)
    # Сразу ещё раз — новых оценок нет: не учится.
    service.hh_base_sweep()
    assert len(learner.calls) == 1
    # Руководитель убирает уточнение: рекрутеру нельзя; убранное ИИ больше не вернёт.
    with pytest.raises(HiringError) as caught:
        service.hh_lessons_remove(ctx_of(base, REC1), HH_OPERATOR, {'text': STORE})
    assert caught.value.status == 403
    stats = service.hh_lessons_remove(ctx_of(base, LEAD_GRANT), HH_OPERATOR, {'text': STORE})
    assert ([item['text'] for item in stats['lessons']], stats['lessons_version']) == ([PHONE_SALES], 2)
    assert stats['history'][0]['kind'] == 'edit' and stats['history'][0]['removed'] == STORE
    with pytest.raises(HiringError) as caught:
        service.hh_lessons_remove(ctx_of(base, LEAD_GRANT), HH_OPERATOR, {'text': STORE})
    assert caught.value.status == 404
    # Новые оценки: учится не раньше LEARN_GAP; ИИ снова предлагает убранное — не проходит, список прежний — версия та же.
    base['clock'].now += timedelta(minutes=5)
    for row_id in ids[17:37]:
        rate(base, REC1, row_id, 'unfit', ['other_field'])
    base['clock'].now += timedelta(minutes=30)
    service.hh_base_sweep()
    assert len(learner.calls) == 1
    base['clock'].now += hh_base.LEARN_GAP
    service.hh_base_sweep()
    assert len(learner.calls) == 2 and learner.calls[1]['blocked'][0]['text'] == STORE
    assert [item['text'] for item in learner.calls[1]['current']] == [PHONE_SALES]
    with base['db']._get_cursor() as cur:
        search = queries.hh_search_get(cur, HH_OPERATOR)
        cur.execute("SELECT COUNT(*) FROM hiring_hh_lessons_log")
        assert cur.fetchone()[0] == 2
    assert ([item['text'] for item in search['lessons']], search['lessons_version'], search['lessons_at']) == (
        [PHONE_SALES], 2, base['clock'].now)
    # ИИ не ответил: ошибка видна в статистике, сторож не повторяет раньше LEARN_GAP; «Обновить сейчас» — руководителю.
    learner.fail = True
    with base['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_hh_resumes SET rating_at = %s WHERE rating IS NOT NULL",
                    (base['clock'].now + timedelta(minutes=1),))
    base['clock'].now += hh_base.LEARN_GAP + timedelta(minutes=5)
    service.hh_base_sweep()
    assert len(learner.calls) == 3
    stats = service.hh_base_stats(ctx_of(base, REC1), HH_OPERATOR)
    assert stats['learn_error'] == 'ИИ сейчас недоступен' and stats['learning'] is False
    base['clock'].now += timedelta(minutes=10)
    service.hh_base_sweep()
    assert len(learner.calls) == 3
    with pytest.raises(HiringError) as caught:
        service.hh_base_learn_now(ctx_of(base, REC1), HH_OPERATOR)
    assert caught.value.status == 403
    with pytest.raises(HiringError) as caught:
        service.hh_base_learn_now(ctx_of(base, LEAD_GRANT), HH_OPERATOR)
    assert caught.value.code == 'HIRING_HH_AI' and caught.value.status == 502 and len(learner.calls) == 4
    learner.fail = False
    with base['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_hh_searches SET learning_at = %s", (base['clock'].now,))     # учит другая копия
    with pytest.raises(HiringError) as caught:
        service.hh_base_learn_now(ctx_of(base, LEAD_GRANT), HH_OPERATOR)
    assert caught.value.code == 'HIRING_HH_LEARNING' and len(learner.calls) == 4
    with base['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_hh_searches SET learning_at = NULL")
    stats = service.hh_base_learn_now(ctx_of(base, LEAD_GRANT), HH_OPERATOR, 7)
    assert (stats['learn_error'], stats['days'], len(learner.calls)) == (None, 7, 5)


def test_hh_base_stats_relevance_reasons(base):
    """Статистика вакансии (задача IC-5) по резюме, найденным за период: найдено, отобрано ботом (балл от 70), оценено,
    подошли / не подошли, релевантность = подошли ÷ оценено среди отобранных, ход по дням поиска; ниже 70 — оценено и
    «Подходит» (бот недооценил); причины «Не подходит», отказы только словами и без причины; рекрутер видит, чужой — нет."""
    enable_search(base)
    search_and_find(base, [base_found(n) for n in range(1, 13)])
    ids = base_ids(base, 12)
    scores = [90, 90, 90, 90, 40, 40, 80, 80, 80, 80, 30, 30]
    with base['db']._get_cursor() as cur:
        for row_id, score in zip(ids, scores):
            cur.execute("UPDATE hiring_hh_resumes SET score = %s WHERE id = %s", (score, row_id))
        cur.execute("UPDATE hiring_hh_resumes SET found_at = %s WHERE id = ANY(%s)", (datetime(2026, 11, 26, 10, 0), ids[6:]))
        cur.execute("UPDATE hiring_hh_resumes SET status = 'rejected', status_by = %s, status_at = %s WHERE id = %s",
                    (REC1, BASE_NOW, ids[5]))
        queries.hh_feedback_backfill(cur)                                              # до IC-5 — без причины
    service = base['service']
    rate(base, REC1, ids[0], 'fit')
    service.hh_base_take(ctx_of(base, REC2), ids[1])
    rate(base, REC1, ids[2], 'unfit', ['salary'])
    rate(base, REC1, ids[3], 'unfit', ['salary', 'location'])
    rate(base, REC1, ids[4], 'fit', comment='Балл низкий, а кандидат хороший')
    rate(base, REC2, ids[6], 'fit')
    rate(base, REC2, ids[7], 'unfit', comment='Ищет только ночные смены')
    rate(base, REC2, ids[10], 'unfit', ['other'], 'Нет своего ноутбука')
    base['clock'].now = datetime(2026, 11, 26, 12, 0)
    stats = service.hh_base_stats(ctx_of(base, REC1), HH_OPERATOR, 7)
    assert (stats['found'], stats['selected'], stats['rated'], stats['fit'], stats['unfit'], stats['relevance']) == (
        12, 8, 6, 3, 3, 50.0)
    assert (stats['low_rated'], stats['low_fit'], stats['threshold'], stats['target']) == (3, 1, 70, 95)
    assert [(item['code'], item['count'], item['selected']) for item in stats['reasons']] == [
        ('salary', 2, 2), ('location', 1, 1), ('other', 1, 0)]
    assert stats['reasons'][0]['label'] == 'Ожидания по зарплате выше'
    assert (stats['worded'], stats['unexplained'], stats['can_manage'], stats['rated_total']) == (1, 1, False, 9)
    assert stats['step'] == 'day' and [bucket['day'] for bucket in stats['series']] == [date(2026, 11, 25), date(2026, 11, 26)]
    by_day = {bucket['day']: bucket for bucket in stats['series']}
    assert (by_day[date(2026, 11, 25)]['rated'], by_day[date(2026, 11, 25)]['fit'],
            by_day[date(2026, 11, 25)]['relevance']) == (4, 2, 50.0)
    assert (by_day[date(2026, 11, 26)]['selected'], by_day[date(2026, 11, 26)]['rated'],
            by_day[date(2026, 11, 26)]['relevance']) == (4, 2, 50.0)
    everything = service.hh_base_stats(ctx_of(base, LEAD_GRANT), HH_OPERATOR, 0)
    assert [bucket['day'] for bucket in everything['series']] == [date(2026, 11, 25), date(2026, 11, 26)]
    assert everything['can_manage'] is True and everything['lessons'] == [] and everything['learn_min'] == hh_base.LEARN_MIN
    assert service.hh_base_stats(ctx_of(base, REC1), HH_OPERATOR, 99)['days'] == 30       # неизвестный период — 30 дней
    with pytest.raises(HiringError) as caught:
        service.hh_base_stats(ctx_of(base, STRANGER), HH_OPERATOR)
    assert caught.value.status == 403


def test_hh_base_reasons_from_settings(base):
    """Владелец 02.12.2026: «Сделай настройки, после этого бот будет их подхватывать?» — причины «Не подходит» живут в
    «Настройки → Причины»: окно оценки показывает включённые (выключенная остаётся подписью старых оценок),
    переименованная причина подписывает и старые оценки — в статистике и в том, что читает бот; новая причина получает
    постоянный код; «только своими словами» — не только у «Другое»; чужой код в оценку не попадает."""
    learner = _Learner([{'kind': 'unfit', 'text': STORE, 'support': 3}])
    service = base['service']
    service._hh_learner = learner
    enable_search(base)
    search_and_find(base, [base_found(n) for n in range(1, 4)])
    one, two, three = base_ids(base, 3)
    with base['db']._get_cursor() as cur:
        salary = queries.reason_by_name(cur, rules.REASON_HH_BASE, 'Ожидания по зарплате выше')
        phone = queries.get_reason(cur, queries.create_reason(cur, rules.REASON_HH_BASE, 'Нет продаж по телефону', True,
                                                               BASE_NOW))
        queries.update_reason(cur, salary['id'], name='Хочет больше 300 000 ₸')
        location = queries.reason_by_name(cur, rules.REASON_HH_BASE, 'Не тот город или район')
        queries.update_reason(cur, location['id'], is_active=False)
    assert phone['code'] == 'r%d' % phone['id']
    feedback = service.hh_base_overview(ctx_of(base, REC1))['feedback']
    by_code = {item['code']: item for item in feedback['reasons']}
    assert by_code['salary']['label'] == 'Хочет больше 300 000 ₸'
    assert by_code[phone['code']] == {'code': phone['code'], 'label': 'Нет продаж по телефону', 'requires_comment': True,
                                      'active': True, 'personal': False, 'own': False, 'hidden': False}
    assert by_code['location']['active'] is False and feedback['other'] == 'other'
    assert [item['code'] for item in feedback['reasons']][-2:] == [phone['code'], 'other']     # «Другое» — последним
    # Новая причина «только своими словами» — без слов не сохранится; чужой код молча выпадает.
    with pytest.raises(HiringError) as caught:
        rate(base, REC1, one, 'unfit', [phone['code']])
    assert 'Нет продаж по телефону' in caught.value.message
    item = rate(base, REC1, one, 'unfit', [phone['code'], 'salary', 'nope'], 'Только склад и курьер')
    assert item['rating_reasons'] == ['salary', phone['code']]                                 # порядок справочника
    rate(base, REC1, two, 'unfit', ['location'])               # выключенную, уже стоявшую в окне, принять можно
    rate(base, REC1, three, 'fit')
    stats = service.hh_base_stats(ctx_of(base, LEAD_GRANT), HH_OPERATOR, 0)
    assert {item['code']: item['label'] for item in stats['reasons']} == {
        'salary': 'Хочет больше 300 000 ₸', phone['code']: 'Нет продаж по телефону', 'location': 'Не тот город или район'}
    # Бот читает причины по-новому: названия из справочника, переименованная — новым названием.
    with base['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_hh_resumes SET rating_score = 90")
    assert service.hh_base_learn(HH_OPERATOR, kind='manual')['ok'] is True
    labels = learner.calls[-1]['labels']
    assert (labels['salary'], labels[phone['code']]) == ('Хочет больше 300 000 ₸', 'Нет продаж по телефону')
    words = [hh_base.example_text(1, row, labels) for row in learner.calls[-1]['examples'] if row['rating'] == 'unfit']
    assert any('не подходит: Хочет больше 300 000 ₸, Нет продаж по телефону; рекрутер: «Только склад и курьер»' in text
               for text in words)


# ─── Фильтры поиска как на hh и отсев «Новых» (владелец 02.12.2026) ─────────────

# Снимок поиска владельца на hh 02.12.2026: «Алматы · Активно ищет работу · Тип занятости 2 · На месте работодателя ·
# Общий опыт 3 · До 500 000 ₸ · От 16 до 26 лет · Указан пол».
OWNER_FILTERS = {'job_search_status': ['active_search'], 'employment_form': ['FULL', 'PART_TIME'],
                 'work_format': ['ON_SITE'], 'experience': ['noExperience', 'between1And3', 'between3And6'],
                 'salary': {'to': 500000}, 'age': {'from': 16, 'to': 26, 'only_with': True}, 'gender': {'only_with': True}}
BASE_VACANCIES = [{'id': HH_OPERATOR, 'name': 'Оператор call-центра', 'area': 'Алматы', 'area_id': 160},
                  {'id': HH_SUPERVISOR, 'name': 'Супервайзер КЦ', 'area': 'Талдыкорган', 'area_id': 188}]


def screened_rows(world):
    with world['db']._get_cursor() as cur:
        cur.execute("SELECT resume_hash, screened, screen_note FROM hiring_hh_resumes WHERE screened IS NOT NULL "
                    "ORDER BY resume_hash")
        return {row[0]: (row[1], row[2]) for row in cur.fetchall()}


def test_hh_base_filters_go_to_hh_and_ai_scores_only_their_cards(base):
    """Владелец 02.12.2026: «добавить возможность поиска по фильтрам как в их поиске…»; уточнения: «Фильтровать могут
    рекрутеры и мне нужно что бы фильтровались не карточки у нас а фильтр применялся к hh и они могли воспользоваться их
    поиском прямо у нас»; «для вакансии можно было выставить конкретные фильтры из head hunter а ии давала скоринг уже по
    карточкам которые вышли с этого фильтра». Фильтры ставит и рекрутер (отсев ботом включает руководитель); они уходят в
    поиск на hh: прежнему мосту — одиночными значениями, мосту hh/1.7 — как страница поиска hh. «Новые» у вакансии с
    фильтрами — только карточки, которые вернул поиск с ними, и балл ИИ — только им; найденное раньше остаётся в базе.
    Поиск, ушедший мосту до смены фильтров, «первым» не считается и карточек «из фильтра» не даёт. Фильтры сняли — «Новые»
    как раньше, все."""
    service = base['service']
    lead, rec = ctx_of(base, LEAD_GRANT), ctx_of(base, REC1)
    enable_search(base)
    search_and_find(base, [base_found(n) for n in range(1, 11)])                  # 21–30 лет, без фильтров

    def new_hashes(ctx=rec):
        return {item['hash'] for item in service.hh_base_list(ctx, HH_OPERATOR)['items']}

    def operator(overview):
        return next(item for item in overview['vacancies'] if item['hh_vacancy_id'] == HH_OPERATOR)

    def id_of(n):
        with base['db']._get_cursor() as cur:
            cur.execute("SELECT id FROM hiring_hh_resumes WHERE resume_hash = %s", (base_hash(n),))
            return cur.fetchone()[0]

    for bad_ctx, body, status, vacancy in ((ctx_of(base, STRANGER), {'filters': {'age': {'to': 26}}}, 403, HH_OPERATOR),
                                           (rec, {'filters': {'age': {'from': 30, 'to': 20}}}, 400, HH_OPERATOR),
                                           (rec, {'filters': {}}, 409, HH_SUPERVISOR)):
        with pytest.raises(HiringError) as caught:
            service.hh_search_filters(bad_ctx, vacancy, body)
        assert caught.value.status == status
    with base['db']._get_cursor() as cur:
        assert queries.hh_search_get(cur, HH_OPERATOR)['filters'] == {}           # отказ ничего не записал
    # Рекрутер ставит фильтры; «бот отсеивает сам» он не выключит — это у руководителя.
    overview = service.hh_search_filters(rec, HH_OPERATOR, {'filters': OWNER_FILTERS, 'auto_screen': False})
    vacancy = operator(overview)
    assert vacancy['filters'] == hh_base.clean_filters(OWNER_FILTERS) and vacancy['auto_screen'] is True
    # Найденные без фильтров — не «из этого фильтра»: в «Новых» их нет, пока hh не вернёт карточки с фильтрами.
    assert (vacancy['counts']['new'], vacancy['counts']['screened'], new_hashes()) == (0, 0, set())
    assert overview['screening']['multi'] is False                                # мост в отчёте — hh/1.0.0
    assert [group['key'] for group in overview['screening']['groups']] == [key for key, _t, _o in hh_base.FILTER_GROUPS]
    assert HH_SUPERVISOR not in {item['hh_vacancy_id'] for item in overview['vacancies']}   # без поиска рекрутер не видит
    other = next(item for item in service.hh_base_overview(lead)['vacancies'] if item['hh_vacancy_id'] == HH_SUPERVISOR)
    assert (other['has_search'], other['filters']) == (False, {})
    # Поиск снова «первый» и с фильтрами; прежний мост получает только одиночные значения (список сломал бы поиск).
    with base['db']._get_cursor() as cur:
        assert queries.hh_search_get(cur, HH_OPERATOR)['last_run_at'] is None
    tasks = [task for task in base_tasks(base)['tasks'] if task['kind'] == 'search']
    params = tasks[0]['params']
    assert (params['search_period'], params['order_by'], params['job_search_status'], params['age_from'],
            params['age_to'], params['salary_to']) == ('30', 'relevance', 'active_search', '16', '26', '500000')
    assert not {'employment_form', 'work_format', 'experience', 'label', 'gender'} & set(params)
    # Мост обновился (hh/1.7.0), а фильтры сменились, пока прежний поиск у моста: он доработает со старыми — найденное
    # принято в базу, но «первым» не считается, карточек «из фильтра» не даёт и балла ИИ им нет; тем же заходом мост
    # получает новый первый поиск, уже как страница поиска hh.
    hh_push(base, version='hh/1.7.0', vacancies=BASE_VACANCIES)
    base['clock'].now += timedelta(minutes=1)
    newer = dict(OWNER_FILTERS, age={'from': 16, 'to': 25, 'only_with': True})
    overview = service.hh_search_filters(rec, HH_OPERATOR, {'filters': newer})
    assert overview['screening']['multi'] is True
    calls_before = len(base['scorer'].calls)
    answer = base_tasks(base, [{'id': tasks[0]['id'], 'ok': True, 'kind': 'search', 'total': 900, 'pages': 1,
                                'items': [base_found(n) for n in range(11, 15)]}])
    assert base['scorer'].calls[calls_before:] == []                               # не из этого фильтра — без балла
    with base['db']._get_cursor() as cur:
        search = queries.hh_search_get(cur, HH_OPERATOR)
        cur.execute("SELECT COUNT(*) FROM hiring_hh_resumes WHERE score IS NULL")
        assert cur.fetchone()[0] == 4
    second = [task for task in answer['tasks'] if task['kind'] == 'search']
    assert (search['last_run_at'], search['runs'], len(second), new_hashes()) == (None, 1, 1, set())
    params = second[0]['params']
    assert (params['search_period'], params['employment_form'], params['experience'], params['label'], params['age_to']) == (
        '30', ['FULL', 'PART_TIME'], ['noExperience', 'between1And3', 'between3And6'],
        ['only_with_age', 'only_with_gender'], '25')
    # Поиск с фильтрами вернул 5, 3, 16, 1 — это и есть «Новые», и балл ИИ ставится им (16-й — новый, без балла).
    base['clock'].now += timedelta(minutes=1)
    calls_before = len(base['scorer'].calls)
    base_tasks(base, [{'id': second[0]['id'], 'ok': True, 'kind': 'search', 'total': 412, 'pages': 1,
                       'items': [base_found(n) for n in (5, 3, 16, 1)]}])
    scored = {int(key) for _v, _p, candidates in base['scorer'].calls[calls_before:] for key, _text in candidates}
    assert scored == {id_of(16)}
    assert new_hashes() == {base_hash(n) for n in (5, 3, 16, 1)}
    vacancy = operator(service.hh_base_overview(rec))
    assert (vacancy['counts']['new'], vacancy['last_total']) == (4, 412)
    # Следующий поиск (автопоиск через 3 часа) — его карточки тоже «из этого фильтра».
    base['clock'].now += hh_base.SEARCH_EVERY
    third = [task for task in base_tasks(base)['tasks'] if task['kind'] == 'search']
    assert third and third[0]['params']['order_by'] == 'publication_time'
    base_tasks(base, [{'id': third[0]['id'], 'ok': True, 'kind': 'search', 'total': 415, 'pages': 1,
                       'items': [base_found(n) for n in (17, 3)]}])
    assert new_hashes() == {base_hash(n) for n in (5, 3, 16, 1, 17)}
    # Чужих «берут» рекрутер не видит, руководитель — видит; число на сегменте — то же, что в списке.
    service.hh_base_take(ctx_of(base, REC2), id_of(5))
    assert base_hash(5) not in new_hashes() and base_hash(5) in new_hashes(lead)
    counts = operator(service.hh_base_overview(rec))['counts']
    assert (counts['new'] + counts['taking'], len(new_hashes())) == (4, 4)
    # Сменились ключевые слова — тоже новый поиск: прежние карточки уже не «из этого фильтра».
    enable_search(base, keywords=('оператор контакт-центра',))
    assert new_hashes() == set() and new_hashes(lead) == {base_hash(5)}                  # «берут» — остаётся у взявшего
    # Фильтры сняли — «Новые» как раньше: все найденные (кроме чужого «берут»), и балл ставится тем, кому его не было.
    calls_before = len(base['scorer'].calls)
    overview = service.hh_search_filters(rec, HH_OPERATOR, {'filters': {}})
    assert (operator(overview)['filters'], len(new_hashes())) == ({}, 15)
    scored = {int(key) for _v, _p, candidates in base['scorer'].calls[calls_before:] for key, _text in candidates}
    assert scored == {id_of(n) for n in range(11, 15)}


def test_hh_base_background_work_only_for_cards_from_the_filter(base):
    """У вакансии с фильтрами фоновая работа — только по карточкам, которые вернул поиск с ними: мост не дочитывает
    полные резюме и имена найденных раньше, верх «Новых» для оценки заново — тоже из фильтра. Без фильтров — как раньше."""
    service = base['service']
    enable_search(base)
    search_and_find(base, [base_found(n, access='free') for n in range(1, 5)])
    ids = base_ids(base, 4)
    with base['db']._get_cursor() as cur:
        cur.execute("DELETE FROM hiring_hh_tasks WHERE kind = 'resume'")

    def background():
        with base['db']._get_cursor() as cur:
            strong = {row['resume_hash'] for row in queries.hh_resumes_strong_without_full(cur, 70, 10)}
            unnamed = {row['resume_hash'] for row in queries.hh_resumes_unnamed_open(cur, 10, BASE_NOW)}
            cur.execute("UPDATE hiring_hh_resumes SET rescore = FALSE")
            marked = queries.hh_resumes_mark_rescore(cur, HH_OPERATOR, 50, 60)
        return strong, unnamed, marked

    everyone = {base_hash(n) for n in range(1, 5)}
    assert background() == (everyone, everyone, 4)
    service.hh_search_filters(ctx_of(base, REC1), HH_OPERATOR, {'filters': {'age': {'to': 30}}})
    assert background() == (set(), set(), 0)                  # найдены без фильтров — не из этого фильтра
    with base['db']._get_cursor() as cur:
        epoch = queries.hh_search_get(cur, HH_OPERATOR)['filter_epoch']
        queries.hh_resumes_mark_hits(cur, ids[:2], epoch)
    assert background() == ({base_hash(1), base_hash(2)}, {base_hash(1), base_hash(2)}, 2)


def test_hh_base_floor_learned_from_ratings(base):
    """Бот сам выводит закономерность из оценок (владелец 02.12.2026): балл, ниже которого среди прошедших фильтры почти
    никто не подошёл, — порог отсева; «Новые» ниже порога — в «Отсеяно» с причиной. Оценок мало — порога нет; руководитель
    выключил «бот отсеивает сам» — отсеянные по порогу вернулись; статистика показывает отсев, порог и на чём он выведен.
    Без фильтров порога нет вовсе: в оценках смешаны отказы «по возрасту», и порог по ним прятал бы хороших (разбор
    02.12: на проде без фильтров порог 50 убрал бы 359 «Новых» из 373)."""
    service = base['service']
    lead, rec = ctx_of(base, LEAD_GRANT), ctx_of(base, REC1)
    every_age = {'age': {'to': 75}}                                   # его проходят все 50 (21–70 лет)
    enable_search(base)
    service.hh_search_filters(lead, HH_OPERATOR, {'filters': every_age})
    search_and_find(base, [base_found(n) for n in range(1, 51)])
    ids = base_ids(base, 50)

    def rated(row_ids, rating, score):
        status = 'rejected' if rating == 'unfit' else 'taken'
        with base['db']._get_cursor() as cur:
            cur.execute("UPDATE hiring_hh_resumes SET status = %s, rating = %s, rating_score = %s, rating_at = %s, "
                        "rating_source = 'legacy' WHERE id = ANY(%s)", (status, rating, score, BASE_NOW, row_ids))

    rated(ids[:34], 'unfit', 12)
    rated(ids[34:39], 'fit', 85)
    with base['db']._get_cursor() as cur:
        for offset, row_id in enumerate(ids[39:]):             # «Новые»: 11 строк, баллы 20, 25 … 70
            cur.execute("UPDATE hiring_hh_resumes SET score = %s WHERE id = %s", (20 + 5 * offset, row_id))
    service.hh_base_screen()
    stats = service.hh_base_stats(rec, HH_OPERATOR, 0)
    assert stats['screening']['floor'] is None and screened_rows(base) == {}      # 34 оценки ниже — граница 10,2 %
    assert stats['screening']['calibration']['probe'] == {'step': 30, 'below': 34, 'fit': 0}
    rated(ids[39:40], 'unfit', 12)                                                # тридцать пятая (это была «Новая» с 20)
    service.hh_base_screen()
    screening = service.hh_base_stats(rec, HH_OPERATOR, 0)['screening']
    assert (screening['floor'], screening['calibration']['below'], screening['calibration']['fit'], screening['auto'],
            screening['floor_count'], screening['kept'], screening['min_below'], screening['has_filters']) == (
        50, 35, 0, True, 5, 0, 35, True)
    assert screened_rows(base) == {base_hash(41 + n): ('floor', 'балл %d — ниже порога 50' % (25 + 5 * n))
                                   for n in range(5)}
    assert screening['floor'] == 50 and service.hh_base_stats(rec, HH_OPERATOR, 0)['screening']['floor'] == 50
    overview = service.hh_base_overview(rec)
    vacancy = next(item for item in overview['vacancies'] if item['hh_vacancy_id'] == HH_OPERATOR)
    assert (vacancy['counts']['new'], vacancy['counts']['screened'], vacancy['screen_floor']) == (5, 5, 50)
    floor_list = service.hh_base_list(rec, HH_OPERATOR, view='screened')
    assert [item['score'] for item in floor_list['items']] == [45, 40, 35, 30, 25]   # по баллу, как «Новые»
    # Руководитель выключил «бот отсеивает сам» — по порогу никого не отсеивает; включил — порог снова действует. Фильтры
    # те же — поиск заново не идёт.
    overview = service.hh_search_filters(lead, HH_OPERATOR, {'filters': every_age, 'auto_screen': False})
    vacancy = next(item for item in overview['vacancies'] if item['hh_vacancy_id'] == HH_OPERATOR)
    assert (vacancy['auto_screen'], vacancy['screen_floor'], vacancy['counts']['screened']) == (False, None, 0)
    assert overview['saved'] == {'changed': False, 'restart': False}
    overview = service.hh_search_filters(lead, HH_OPERATOR, {'filters': every_age, 'auto_screen': True})
    vacancy = next(item for item in overview['vacancies'] if item['hh_vacancy_id'] == HH_OPERATOR)
    assert (vacancy['screen_floor'], vacancy['counts']['screened']) == (50, 5)
    # Новый балл ниже порога — отсев сразу после балла, не дожидаясь сторожа.
    with base['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_hh_resumes SET score = NULL, score_tries = 0 WHERE id = %s", (ids[-1],))
    base['scorer'].scores[str(ids[-1])] = 10
    service.hh_base_score_pending()
    assert screened_rows(base)[base_hash(50)] == ('floor', 'балл 10 — ниже порога 50')
    # Порог — только по прошедшим фильтры: отказы кандидатов вне фильтра (возраст) его не дают — из 35 отказов с
    # баллом 12 в пределах «до 30 лет» только 10, и порога нет.
    overview = service.hh_search_filters(lead, HH_OPERATOR, {'filters': {'age': {'to': 30}}})
    vacancy = next(item for item in overview['vacancies'] if item['hh_vacancy_id'] == HH_OPERATOR)
    assert vacancy['screen_floor'] is None and overview['saved'] == {'changed': True, 'restart': True}
    stats = service.hh_base_stats(rec, HH_OPERATOR, 0)
    assert (stats['screening']['calibration']['rated'], stats['screening']['calibration']['below']) == (10, 0)
    # Без фильтров порога нет, даже когда по всем оценкам он вышел бы (те же 35 отказов с баллом 12): отсеянные —
    # снова в «Новых», а «Статистика» говорит, что порог появится с фильтрами.
    service.hh_search_filters(lead, HH_OPERATOR, {'filters': every_age})
    service.hh_base_screen()
    assert screened_rows(base) != {}
    service.hh_search_filters(lead, HH_OPERATOR, {'filters': {}})
    service.hh_base_screen()
    screening = service.hh_base_stats(rec, HH_OPERATOR, 0)['screening']
    assert (screened_rows(base), screening['floor'], screening['calibration'], screening['has_filters']) == (
        {}, None, None, False)


def test_hh_base_learning_skips_ratings_explained_by_filters(base):
    """Отказ, который объясняет фильтр руководителя (возраст вне диапазона), — не профессиональная закономерность: в
    примеры дообучения идут только резюме, прошедшие фильтры; смена фильтров — бот учится заново."""
    learner = _Learner([{'kind': 'unfit', 'text': STORE, 'support': 3}])
    service = base['service']
    service._hh_learner = learner
    lead = ctx_of(base, LEAD_GRANT)
    enable_search(base)
    search_and_find(base, [base_found(n) for n in range(1, 31)])                  # 21–50 лет
    ids = base_ids(base, 30)
    with base['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_hh_resumes SET status = 'rejected', rating = 'unfit', rating_source = 'legacy', "
                    "rating_score = 80, rating_at = %s WHERE id = ANY(%s)", (BASE_NOW, ids[20:] + ids[10:18]))
        cur.execute("UPDATE hiring_hh_resumes SET status = 'taken', rating = 'fit', rating_source = 'take', "
                    "rating_score = 80, rating_at = %s WHERE id = ANY(%s)", (BASE_NOW, ids[:10]))
    assert service.hh_base_learn(HH_OPERATOR, kind='manual')['ok'] is True
    assert len(learner.calls[-1]['examples']) == 28
    service.hh_search_filters(lead, HH_OPERATOR, {'filters': {'age': {'from': 18, 'to': 40}}})
    assert len(learner.calls) == 2                                          # фильтры сменились — учится заново
    ages = sorted(row['snippet']['age'] for row in learner.calls[-1]['examples'])
    assert ages == list(range(21, 39))                                      # 41–50 лет — не в примерах
    service.hh_search_filters(lead, HH_OPERATOR, {'filters': {'age': {'from': 18, 'to': 40}}})
    assert len(learner.calls) == 2                                          # те же фильтры — не учится
    # Под узкий фильтр подходят 5 оценённых — по пяти примерам бот уточнения не переписывает, а «Статистика» говорит,
    # чего он ждёт (прежние уточнения остаются).
    lessons = service.hh_base_stats(lead, HH_OPERATOR, 0)['lessons']
    service.hh_search_filters(lead, HH_OPERATOR, {'filters': {'age': {'from': 18, 'to': 25}}})
    stats = service.hh_base_stats(lead, HH_OPERATOR, 0)
    assert (len(learner.calls), stats['lessons'], stats['learning']) == (2, lessons, False)
    assert stats['learn_error'] == ('Оценённых кандидатов, подходящих под фильтры поиска, пока 5 — бот начнёт уточнять '
                                    'отбор, когда их будет хотя бы 15')


def test_hh_base_screened_candidate_taken_from_screened_and_filters_changed_before_dispatch(base):
    """Взять кандидата прямо из «Отсеяно» (окно резюме): он в «Новых» как «берут» у взявшего, а не пропадает из всех
    списков; отказ из «Отсеяно» — в «Не подошли». Фильтры сменились, пока поиск ещё не ушёл мосту, — он снимается, и
    мост получает поиск уже с новыми фильтрами."""
    service = base['service']
    rec = ctx_of(base, REC1)
    enable_search(base)
    search_and_find(base, [base_found(n) for n in range(1, 9)])                   # 21–28 лет
    service.hh_search_filters(rec, HH_OPERATOR, {'filters': {'age': {'from': 16, 'to': 25}}})
    # Ещё не отданный мосту поиск со старыми фильтрами снимается — мост получит поиск с новыми.
    service.hh_search_filters(rec, HH_OPERATOR, {'filters': {'age': {'from': 16, 'to': 24}}})
    with base['db']._get_cursor() as cur:
        cur.execute("SELECT outcome, error FROM hiring_hh_tasks WHERE kind = 'search' AND done_at IS NOT NULL "
                    "ORDER BY id DESC LIMIT 1")
        assert cur.fetchone() == ('cancelled', 'фильтры поиска сменились')
    search = [task for task in base_tasks(base)['tasks'] if task['kind'] == 'search']
    assert len(search) == 1 and search[0]['params']['age_to'] == '24'
    # Без фильтров «Новые» и «Отсеяно» — из всех найденных; четверо — в «Отсеяно» (так их оставил бот, когда фильтры
    # были: без фильтров порога нет, и следующий проход сторожа их вернёт).
    service.hh_search_filters(rec, HH_OPERATOR, {'filters': {}})
    with base['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_hh_resumes SET screened = 'floor', screen_note = 'балл 20 — ниже порога 30', "
                    "screened_at = %s WHERE id = ANY(%s)", (BASE_NOW, base_ids(base, 8)[4:],))
    screened = {item['hash']: item['id'] for item in service.hh_base_list(rec, HH_OPERATOR, view='screened')['items']}
    assert set(screened) == {base_hash(n) for n in range(5, 9)}
    taken = service.hh_base_take(rec, screened[base_hash(5)])
    assert (taken['status'], taken['screened']) == ('taking', None)
    assert base_hash(5) in {item['hash'] for item in service.hh_base_list(rec, HH_OPERATOR)['items']}
    assert base_hash(5) not in {item['hash'] for item in service.hh_base_list(rec, HH_OPERATOR, view='screened')['items']}
    # «Вернуть в список»: у вернувшегося нет балла (hh обновил резюме) — балл ставится сразу, а не сторожем.
    with base['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_hh_resumes SET score = NULL, score_tries = 0 WHERE id = %s", (screened[base_hash(7)],))
    calls_before = len(base['scorer'].calls)
    kept = service.hh_base_keep(rec, screened[base_hash(7)])
    assert (kept['status'], kept['screened']) == ('new', None)
    assert {int(key) for _v, _p, candidates in base['scorer'].calls[calls_before:] for key, _t in candidates} == {
        screened[base_hash(7)]}
    service.hh_base_screen()
    assert base_hash(5) in {item['hash'] for item in service.hh_base_list(rec, HH_OPERATOR)['items']}
    rejected = rate(base, REC1, screened[base_hash(6)], 'unfit', ['other_field'])
    assert (rejected['status'], rejected['screened']) == ('rejected', None)
    assert base_hash(6) in {item['hash'] for item in service.hh_base_list(rec, HH_OPERATOR, view='rejected')['items']}
    # «Вернули в список» в «Статистике» — только отсеянные, кого рекрутер вернул или взял прямо из «Отсеяно» (бот
    # ошибся): №5 взят (он и «подошёл»), №7 возвращён. «Подходит» и его снятие у никогда не отсеянного №1 — не возврат.
    one = base_ids(base, 8)[0]
    rate(base, REC1, one, 'fit')
    rate(base, REC1, one, None)
    screening = service.hh_base_stats(rec, HH_OPERATOR, 0)['screening']
    assert (screening['kept'], screening['kept_fit']) == (2, 1)


def test_hh_base_screen_apply_never_touches_rows_taken_meanwhile(base):
    """Отсев пишется только строкам, которые всё ещё «Новые», не оценены и не возвращены рекрутером: пока бот считал,
    кандидата могли взять, оценить или вернуть — его строку отсев не трогает (в облаке несколько копий портала); то же
    самое второй раз не пишется (лишний тычок живого канала)."""
    service = base['service']
    enable_search(base)
    search_and_find(base, [base_found(n) for n in range(1, 5)])
    one, two, three, four = base_ids(base, 4)
    with base['db']._get_cursor() as cur:
        assert {row['id'] for row in queries.hh_screen_rows(cur, HH_OPERATOR)} == {one, two, three, four}
    service.hh_base_take(ctx_of(base, REC1), one)
    rate(base, REC1, two, 'fit')
    with base['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_hh_resumes SET screen_keep = TRUE WHERE id = %s", (three,))
        changed = queries.hh_screen_apply(cur, [(row_id, 'floor', 'проверка') for row_id in (one, two, three, four)],
                                          BASE_NOW)
        assert changed == 1
        cur.execute("SELECT id FROM hiring_hh_resumes WHERE screened IS NOT NULL")
        assert [row[0] for row in cur.fetchall()] == [four]
        assert queries.hh_screen_apply(cur, [(four, 'floor', 'проверка')], BASE_NOW) == 0
    # Строку держит другая транзакция (приём выдачи моста) — отсев её пропускает сразу, не ждёт (держа другие строки,
    # ждать нельзя — дедлок); отпустила — следующий проход её отсеивает.
    holder = base['db'].connect()
    try:
        with holder.cursor() as held:
            held.execute("UPDATE hiring_hh_resumes SET seen_at = %s WHERE id = %s", (BASE_NOW, four))
        with base['db']._get_cursor() as cur:
            cur.execute("SET LOCAL lock_timeout = '2s'")
            assert queries.hh_screen_apply(cur, [(four, None, None)], BASE_NOW) == 0
    finally:
        holder.commit()
        holder.close()
    with base['db']._get_cursor() as cur:
        assert queries.hh_screen_apply(cur, [(four, None, None)], BASE_NOW) == 1


def test_hh_base_vacancy_reasons(base):
    """Владелец 03.12.2026: «Почему в причине не подходит нельзя указать каждой вакансии свои? Потому что сейчас это
    делается через настройки что не удобно, так же там нельзя задать свои про возраст но это важная часть + можно ли
    выбрать сразу несколько видов не подходит?». Руководитель добавляет причину вакансии прямо из «Базы hh» (рекрутер —
    нет), она только у этой вакансии и первой в списке; о возрасте — можно, с пометкой personal; повтор — нельзя; общую
    можно скрыть у вакансии и вернуть; убранная своя подписывает старые оценки и возвращается тем же кодом; в оценке —
    несколько причин сразу, только этой вакансии; «Статистика» подписывает своими названиями."""
    service = base['service']
    lead, rec = ctx_of(base, LEAD_GRANT), ctx_of(base, REC1)
    enable_search(base)
    search_and_find(base, [base_found(n) for n in range(1, 6)])
    enable_search(base, vacancy=HH_SUPERVISOR, keywords=('супервайзер',))
    one, two, three, four, five = base_ids(base, 5)

    def reasons(overview, vacancy=HH_OPERATOR):
        return next(item for item in overview['vacancies'] if item['hh_vacancy_id'] == vacancy)['reasons']

    with pytest.raises(HiringError) as caught:
        service.hh_reason_add(rec, HH_OPERATOR, {'label': 'Старше 26 лет'})
    assert caught.value.status == 403
    overview = service.hh_reason_add(lead, HH_OPERATOR, {'label': '  Старше   26 лет '})
    assert overview['code'] == 'v1' and overview['feedback']['vacancy_reasons'] is True
    first = reasons(overview)[0]
    assert (first['code'], first['label'], first['own'], first['personal'], first['active']) == (
        'v1', 'Старше 26 лет', True, True, True)
    assert reasons(overview)[-1]['code'] == 'other'
    assert 'v1' not in {item['code'] for item in reasons(overview, HH_SUPERVISOR)}            # у другой вакансии нет
    assert 'v1' not in {item['code'] for item in overview['feedback']['reasons']}             # и в общем списке
    for label, status in (('старше 26 ЛЕТ', 400), ('Ожидания по зарплате выше', 400), ('x', 400)):
        with pytest.raises(HiringError) as caught:
            service.hh_reason_add(lead, HH_OPERATOR, {'label': label})
        assert caught.value.status == status, label
    overview = service.hh_reason_add(lead, HH_OPERATOR, {'label': 'Не говорит по-казахски'})
    assert [item['code'] for item in reasons(overview) if item['own']] == ['v1', 'v2']
    # Общую — скрыть у этой вакансии и вернуть (общий список не меняется); добавление того же названия её показывает.
    overview = service.hh_reason_edit(lead, HH_OPERATOR, 'salary', {'hidden': True})
    assert next(item for item in reasons(overview) if item['code'] == 'salary')['hidden'] is True
    assert next(item for item in reasons(overview, HH_SUPERVISOR) if item['code'] == 'salary')['hidden'] is False
    overview = service.hh_reason_add(lead, HH_OPERATOR, {'label': 'ожидания по зарплате выше'})
    assert overview['code'] == 'salary' and next(item for item in reasons(overview)
                                                 if item['code'] == 'salary')['hidden'] is False
    # Несколько причин сразу — в порядке списка вакансии; своя причина другой вакансии — неизвестна.
    item = rate(base, REC1, one, 'unfit', ['salary', 'v1', 'v2'])
    assert item['rating_reasons'] == ['v1', 'v2', 'salary']
    with base['db']._get_cursor() as cur:
        cur.execute("INSERT INTO hiring_hh_resumes (hh_vacancy_id, resume_hash, snippet, found_at, seen_at) "
                    "VALUES (%s, %s, '{}'::jsonb, %s, %s) RETURNING id", (int(HH_SUPERVISOR), base_hash(90), BASE_NOW, BASE_NOW))
        supervisor_row = cur.fetchone()[0]
    with pytest.raises(HiringError) as caught:
        rate(base, REC1, supervisor_row, 'unfit', ['v1'])
    assert caught.value.code == 'HIRING_HH_BAD_FEEDBACK'
    # Переименовать — старые оценки подписаны по-новому; убрать — в списке, но не действует; вернуть — тот же код.
    service.hh_reason_edit(lead, HH_OPERATOR, 'v1', {'label': 'Старше 25 лет'})
    stats = service.hh_base_stats(lead, HH_OPERATOR, 0)
    assert {item['code']: (item['label'], item['personal']) for item in stats['reasons']} == {
        'v1': ('Старше 25 лет', True), 'v2': ('Не говорит по-казахски', False), 'salary': ('Ожидания по зарплате выше', False)}
    with pytest.raises(HiringError) as caught:
        service.hh_reason_edit(lead, HH_OPERATOR, 'v1', {'label': 'не говорит по-казахски'})
    assert caught.value.status == 400
    overview = service.hh_reason_edit(lead, HH_OPERATOR, 'v1', {'active': False})
    assert next(item for item in reasons(overview) if item['code'] == 'v1')['active'] is False
    assert rate(base, REC1, one, 'unfit', ['v1', 'v2'])['rating_reasons'] == ['v1', 'v2']      # снять со старой можно
    assert service.hh_reason_add(lead, HH_OPERATOR, {'label': 'Старше 25 лет'})['code'] == 'v1'
    for bad_code, status in (('nope', 404),):
        with pytest.raises(HiringError) as caught:
            service.hh_reason_edit(lead, HH_OPERATOR, bad_code, {'hidden': True})
        assert caught.value.status == status
    with pytest.raises(HiringError) as caught:
        service.hh_reason_add(lead, '555', {'label': 'Нет поиска'})
    assert caught.value.status == 409


def test_hh_base_learning_skips_personal_only_refusals(base):
    """Причины о возрасте можно ставить (владелец 03.12.2026), но бот учится только профессиональному (задача IC-5):
    отказ только «Старше 26 лет» в примеры не идёт, у отказа «Старше 26 лет» + «Нет нужного опыта» ИИ видит только опыт;
    таких отказов так много, что профессиональных меньше LEARN_MIN, — бот не учится и пишет почему."""
    learner = _Learner([{'kind': 'unfit', 'text': STORE, 'support': 3}])
    service = base['service']
    service._hh_learner = learner
    lead = ctx_of(base, LEAD_GRANT)
    enable_search(base)
    search_and_find(base, [base_found(n) for n in range(1, 31)])
    ids = base_ids(base, 30)
    service.hh_reason_add(lead, HH_OPERATOR, {'label': 'Старше 26 лет'})
    with base['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_hh_resumes SET status = 'rejected', rating = 'unfit', rating_source = 'reject', "
                    "rating_reasons = '[\"v1\"]'::jsonb, rating_score = 80, rating_at = %s WHERE id = ANY(%s)",
                    (BASE_NOW, ids[:10]))
        cur.execute("UPDATE hiring_hh_resumes SET status = 'rejected', rating = 'unfit', rating_source = 'reject', "
                    "rating_reasons = '[\"v1\", \"no_experience\"]'::jsonb, rating_score = 80, rating_at = %s "
                    "WHERE id = ANY(%s)", (BASE_NOW, ids[10:15]))
        cur.execute("UPDATE hiring_hh_resumes SET status = 'taken', rating = 'fit', rating_source = 'take', "
                    "rating_score = 80, rating_at = %s WHERE id = ANY(%s)", (BASE_NOW, ids[15:20]))
    result = service.hh_base_learn(HH_OPERATOR, kind='manual')
    assert result['ok'] is False and learner.calls == []
    assert 'без отказа только по личной причине (возраст, пол) пока 10' in result['error']
    with base['db']._get_cursor() as cur:
        cur.execute("UPDATE hiring_hh_resumes SET status = 'taken', rating = 'fit', rating_source = 'take', "
                    "rating_score = 80, rating_at = %s WHERE id = ANY(%s)", (BASE_NOW, ids[20:30]))
    assert service.hh_base_learn(HH_OPERATOR, kind='manual')['ok'] is True
    examples = learner.calls[-1]['examples']
    assert len(examples) == 20 and not any(row['id'] in ids[:10] for row in examples)
    assert {tuple(row['rating_reasons']) for row in examples if row['rating'] == 'unfit'} == {('no_experience',)}
    labels = learner.calls[-1]['labels']
    assert all('Старше' not in hh_base.example_text(1, row, labels) for row in examples)


def test_hh_base_filters_set_before_epochs_get_a_fresh_search(base):
    """Фильтры, поставленные прежней версией (fa289a07 на проде 02.12.2026 — без номера фильтров): после выкладки «Новые»
    не пустуют до автопоиска через 3 часа — у вакансии номер 1 и поиск снова «первый», с этими фильтрами; его карточки —
    «Новые». Повторный старт ничего не меняет."""
    enable_search(base)
    search_and_find(base, [base_found(n) for n in range(1, 5)])
    with base['db']._get_cursor() as cur:
        # Прежняя версия: номера фильтров нет ни у вакансии, ни у найденных.
        cur.execute("UPDATE hiring_hh_searches SET filters = %s::jsonb, filter_epoch = 0, last_run_at = %s",
                    (json.dumps({'age': {'from': 16, 'to': 26, 'only_with': False}}), BASE_NOW))
        cur.execute("UPDATE hiring_hh_resumes SET hit_epoch = NULL")
    assert base_rows(base) == []                                   # карточек «из этого фильтра» нет — «Новые» пусты
    with base['db']._get_cursor() as cur:
        schema.init_hiring_schema(cur)
        search = queries.hh_search_get(cur, HH_OPERATOR)
        assert (search['filter_epoch'], search['last_run_at']) == (1, None)
        schema.init_hiring_schema(cur)
        assert queries.hh_search_get(cur, HH_OPERATOR)['filter_epoch'] == 1
    base['clock'].now = BASE_NOW + timedelta(minutes=2)
    tasks = [task for task in base_tasks(base)['tasks'] if task['kind'] == 'search']
    assert len(tasks) == 1 and tasks[0]['params']['age_to'] == '26'
    base_tasks(base, [{'id': tasks[0]['id'], 'ok': True, 'kind': 'search', 'total': 2, 'pages': 1,
                       'items': [base_found(n) for n in (1, 2)]}])
    assert {item['hash'] for item in base_rows(base)} == {base_hash(1), base_hash(2)}
