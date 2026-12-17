# -*- coding: utf-8 -*-
"""«Нелинейные вакансии» (владелец 07.12.2026) на настоящем Postgres: сервис и ручки.

    HIRING_TEST_PORT=55432 python -m pytest tests/test_hiring_nonlinear_postgres.py

Чистые правила — tests/test_hiring_nonlinear.py. Здесь — то, что держит база и проводка:

  * доступ: HRD (глава HR) и суперадмин — сами, остальным открывают они; рекрутер и руководитель рекрутинга по
    выдаче — нет; человек только с этим доступом попадает в раздел, но не в другие ручки воронки;
  * вакансия, резюме вручную (ссылка или файл обязательны, повтор телефона в вакансии — 409), путь кандидата
    кнопками, отказ и возврат, итог ИС, закрытие только кнопкой — и статистика отчёта по отметкам шагов;
  * закрепление за вакансией hh: отслеживание включается, отклики моста идут в вакансию, а не в пул, прежние — со
    дня открытия (просьба мосту backfill), снятие связи выключает вакансию hh; одна вакансия hh — одной нелинейной;
  * выгрузки xlsx: колонки отчёта рекрутера, лист кандидатов.

Только 127.0.0.1, своя схема со случайным именем, в конце она удаляется. Люди выдуманы.
"""

import io
from datetime import date, datetime, timedelta

import pytest

from hiring import nl_queries, nonlinear as nl, queries
from hiring.nonlinear import NlError
from hiring.service import HiringService
from tests.test_hiring_postgres import PORT, Clock, db  # noqa: F401 — фикстура db: схема раздела на своём Postgres
from tests.test_hiring_routes_postgres import as_user, client  # noqa: F401 — фикстура client: Flask с Blueprint раздела

pytestmark = pytest.mark.skipif(not PORT, reason='needs local PostgreSQL (HIRING_TEST_PORT)')

SUPER, HR_HEAD, LEAD_GRANT, REC1, STRANGER = 1, 2, 3, 10, 40
NOW = datetime(2026, 12, 7, 12, 0)
HH_LAWYER, HH_SMM = '501', '502'


class FakeStorage:
    def __init__(self):
        self.blobs = {}

    def available(self):
        return True

    def upload(self, path, data, ctype):
        self.blobs[path] = (data, ctype)

    def download(self, path):
        return self.blobs[path][0]

    def delete(self, path):
        self.blobs.pop(path, None)


@pytest.fixture
def nlw(db):  # noqa: F811
    clock = Clock(NOW)
    storage = FakeStorage()
    service = HiringService(cursor_factory=db._get_cursor, now=clock, storage=storage, web_app_base_url='https://portal.test')
    with db._get_cursor() as cur:
        queries.upsert_person(cur, LEAD_GRANT, 'lead', SUPER, NOW)
        queries.upsert_person(cur, REC1, 'staff', SUPER, NOW)
        # Каталог моста: две вакансии кабинета hh; юрист выключен в «Интеграциях».
        queries.hh_save_report(cur, NOW, state='ok', error=None, ok=True, received=0, report={
            'bridge': {'session': 'ok', 'seen_at': NOW.isoformat()}, 'account': {},
            'vacancies': [{'id': HH_LAWYER, 'name': 'Юрист', 'area': 'Алматы', 'responses': 12},
                          {'id': HH_SMM, 'name': 'SMM-менеджер', 'area': 'Алматы', 'responses': 40}]})
        row = queries.hh_lock_integration(cur, NOW)
        vacancies = dict((row.get('settings') or {}).get('vacancies') or {})
        vacancies[HH_LAWYER] = {'on': False}
        queries.hh_save_settings(cur, NOW, vacancies)
    return {'db': db, 'service': service, 'nl': service.nonlinear, 'clock': clock, 'storage': storage}


def ctx(w, user_id):
    return w['service'].context(user_id)


def vacancy_body(**extra):
    body = {'title': 'Юрист компании', 'kind': 'new', 'headcount': 1, 'opened_at': '2026-11-20', 'plan_days': 30,
            'department_id': 367, 'city': 'Алматы', 'category': 'specialist', 'recruiter_id': HR_HEAD,
            'description': 'Договоры и споры', 'portrait': 'Юрист с опытом от 3 лет', 'requirements': 'Высшее юридическое'}
    body.update(extra)
    return body


def add(w, vacancy_id, user=HR_HEAD, **extra):
    body = {'full_name': 'Кандидат Тестов', 'source': 'linkedin', 'phone': '+7 701 000 00 01',
            'resume_url': 'https://linkedin.com/in/test'}
    body.update(extra)
    return w['nl'].add_candidate(ctx(w, user), vacancy_id, body)


def step(w, candidate_id, action, user=HR_HEAD, **extra):
    return w['nl'].step(ctx(w, user), candidate_id, action, dict(extra, action=action))


def hh_payload(*items):
    return {'version': 'hh/1.10.0', 'session': 'ok', 'items': list(items), 'account': {},
            'vacancies': [{'id': HH_LAWYER, 'name': 'Юрист', 'area': 'Алматы', 'responses': 12},
                          {'id': HH_SMM, 'name': 'SMM-менеджер', 'area': 'Алматы', 'responses': 40}]}


def hh_item(topic, phone, vacancy=HH_LAWYER, at='2026-12-01T10:00:00+03:00', **extra):
    item = {'topic_id': str(topic), 'vacancy_id': vacancy, 'vacancy_name': 'Юрист', 'responded_at': at,
            'last_name': 'Откликов', 'first_name': 'Отклик', 'middle_name': '', 'phone': phone, 'city': 'Алматы',
            'resume_hash': 'b' * 38, 'resume': {'title': 'Юрист', 'about': 'Пять лет практики'}, 'letter': 'Здравствуйте!'}
    item.update(extra)
    return item


# ─── Доступ ──────────────────────────────────────────────────────────────────

def test_access_hrd_and_super_grant_others(nlw):
    svc = nlw['nl']
    assert svc.list(ctx(nlw, SUPER), {})['items'] == []
    assert svc.list(ctx(nlw, HR_HEAD), {})['items'] == []
    # Рекрутер и руководитель рекрутинга по выдаче вкладку сами не получают.
    for user in (REC1, LEAD_GRANT, STRANGER):
        with pytest.raises(NlError) as error:
            svc.list(ctx(nlw, user), {})
        assert error.value.status == 403
    with pytest.raises(NlError):
        svc.grant(ctx(nlw, REC1), STRANGER)
    with pytest.raises(NlError) as error:
        svc.grant(ctx(nlw, HR_HEAD), 51)                  # уволенному — нельзя
    assert error.value.status == 404
    people = svc.grant(ctx(nlw, HR_HEAD), STRANGER)['items']
    assert [row['user_id'] for row in people] == [STRANGER] and people[0]['granted_by_name'] == 'Глава HR'
    assert ctx(nlw, STRANGER)['nl_granted'] is True
    assert svc.list(ctx(nlw, STRANGER), {})['counts']['all'] == 0
    # Открытый человек сам открывать не может; HRD закрывает.
    with pytest.raises(NlError):
        svc.access_list(ctx(nlw, STRANGER))
    assert svc.revoke(ctx(nlw, SUPER), STRANGER)['items'] == []
    with pytest.raises(NlError):
        svc.list(ctx(nlw, STRANGER), {})
    meta = svc.meta(ctx(nlw, HR_HEAD))
    assert meta['can_grant'] and meta['plan_days'] == 30
    assert {row['id'] for row in meta['hh_vacancies']} == {HH_LAWYER, HH_SMM}


# ─── Вакансия и путь кандидата ───────────────────────────────────────────────

def test_vacancy_candidates_steps_and_report_numbers(nlw):
    svc = nlw['nl']
    hr = ctx(nlw, HR_HEAD)
    created = svc.create(hr, vacancy_body(replaced_name='Петров', left_at='2026-11-01'))
    vacancy = created['vacancy']
    vacancy_id = vacancy['id']
    # У новой вакансии полей замены нет.
    assert vacancy['replaced_name'] is None and vacancy['left_at'] is None
    assert vacancy['status'] == nl.IN_WORK and vacancy['recruiter_name'] == 'Глава HR'
    assert vacancy['numbers']['days_in_work'] == 17 and vacancy['numbers']['plan_ratio'] == round(30 / 17, 4)

    # Резюме: ссылка или файл обязательны; тот же телефон в вакансии — 409.
    with pytest.raises(NlError) as error:
        add(nlw, vacancy_id, resume_url='')
    assert error.value.code == 'HIRING_NL_NEED_RESUME'
    first = add(nlw, vacancy_id)
    with pytest.raises(NlError) as error:
        add(nlw, vacancy_id, full_name='Двойник', phone='8 (701) 000-00-01')
    assert error.value.status == 409
    second = add(nlw, vacancy_id, full_name='Второй', phone='+7 701 000 00 02', source='referral')
    third = add(nlw, vacancy_id, full_name='Третий', phone='+7 701 000 00 03', source='other', source_note='Ярмарка вакансий')
    assert third['source_label'] == 'Ярмарка вакансий' and first['next_label'] == 'Был телефонный разговор'

    # Первый — до выхода на работу; второй — отказ после собеседования; третий — только звонок.
    for _ in range(4):
        step(nlw, first['id'], 'advance')
    offer = step(nlw, first['id'], 'offer_accepted')
    assert offer['actions'][0] == 'advance' and offer['next_label'] == 'Вышел на работу'
    with pytest.raises(NlError):
        step(nlw, first['id'], 'advance')                   # без даты выхода
    hired = step(nlw, first['id'], 'advance', start_date='2026-12-07')
    assert hired['stage'] == nl.HIRED and hired['probation_end'] == date(2027, 3, 7)
    step(nlw, second['id'], 'advance')
    step(nlw, second['id'], 'advance')
    rejected = step(nlw, second['id'], 'reject', side='ours', reason='interview')
    assert rejected['actions'] == ['restore'] and rejected['reject_label'] == 'Мы отказали · Не прошёл собеседование'
    step(nlw, third['id'], 'advance')
    with pytest.raises(NlError) as error:
        step(nlw, third['id'], 'probation_passed')          # не вышел — итога ИС нет
    assert error.value.code == 'HIRING_NL_STALE'

    page = svc.get(hr, vacancy_id)
    numbers = page['vacancy']['numbers']
    # Отчёт по отметкам шагов: отказ после собеседования второго не убирает его из прошедших собеседование.
    assert [row['count'] for row in numbers['funnel']] == [3, 3, 2, 1, 1, 1]
    assert [person['full_name'] for person in numbers['accepted']] == ['Кандидат Тестов']
    assert numbers['accepted'][0]['source'] == 'LinkedIn'
    # Отказ — внизу списка.
    assert page['candidates'][-1]['id'] == second['id']
    assert [event['kind'] for event in page['events']][-1] == 'created'

    # Шаг назад снимает отметку, «Вернуть в работу» — отказ.
    back = step(nlw, third['id'], 'back')
    assert back['stage'] == nl.NEW and back['phone_at'] is None
    restored = step(nlw, second['id'], 'restore')
    assert restored['stage'] == nl.HR and restored['rejected_at'] is None
    step(nlw, first['id'], 'probation_passed')
    assert svc.get(hr, vacancy_id)['vacancy']['numbers']['funnel'][1]['count'] == 2


def test_close_only_by_button_with_date_and_reopen(nlw):
    svc = nlw['nl']
    hr = ctx(nlw, HR_HEAD)
    vacancy_id = svc.create(hr, vacancy_body())['vacancy']['id']
    with pytest.raises(NlError):
        svc.set_status(hr, vacancy_id, 'close', {'closed_at': '2026-11-01'})      # раньше открытия
    with pytest.raises(NlError):
        svc.set_status(hr, vacancy_id, 'close', {'closed_at': '2026-12-20'})      # ещё не наступило
    closed = svc.set_status(hr, vacancy_id, 'close', {'closed_at': '2026-12-05', 'comment': 'Нашли кандидата'})['vacancy']
    assert closed['status'] == nl.CLOSED and closed['closed_at'] == date(2026, 12, 5)
    assert closed['numbers']['days_in_work'] == 15 and closed['numbers']['close_month'] == 'декабрь'
    with pytest.raises(NlError) as error:
        svc.set_status(hr, vacancy_id, 'pause')
    assert error.value.status == 409
    listing = svc.list(hr, {'group': 'closed'})
    assert [item['id'] for item in listing['items']] == [vacancy_id] and listing['counts']['closed'] == 1
    reopened = svc.set_status(hr, vacancy_id, 'reopen')['vacancy']
    assert reopened['status'] == nl.IN_WORK and reopened['closed_at'] is None
    assert svc.list(hr, {'group': 'overdue'})['items'] == []
    # Граница плитки «Сверх срока»: открыта 20.11, план 30 дней — 20.12 ещё в срок, 21.12 — сверх.
    nlw['clock'].now = datetime(2026, 12, 20, 12, 0)
    assert svc.list(hr, {'group': 'overdue'})['counts']['overdue'] == 0
    nlw['clock'].now = datetime(2026, 12, 21, 12, 0)
    assert [item['id'] for item in svc.list(hr, {'group': 'overdue'})['items']] == [vacancy_id]


def test_accepted_who_did_not_show_up_is_not_the_hire(nlw):
    """Принял предложение, но не вышел (отказ кандидата «Не вышел на работу») — это не «ФИО принятого» и не источник
    закрытия: ни в статистике, ни в выгрузке."""
    svc = nlw['nl']
    hr = ctx(nlw, HR_HEAD)
    vacancy_id = svc.create(hr, vacancy_body())['vacancy']['id']
    row = add(nlw, vacancy_id)
    for _ in range(4):
        step(nlw, row['id'], 'advance')
    step(nlw, row['id'], 'offer_accepted')
    assert [p['full_name'] for p in svc.get(hr, vacancy_id)['vacancy']['numbers']['accepted']] == ['Кандидат Тестов']
    step(nlw, row['id'], 'reject', side='candidate', reason='no_show')
    numbers = svc.get(hr, vacancy_id)['vacancy']['numbers']
    assert numbers['accepted'] == [] and numbers['funnel'][4]['count'] == 1       # предложение было — в счёт
    from openpyxl import load_workbook
    values = [cell.value for cell in load_workbook(io.BytesIO(svc.export_all(hr, {})))['Вакансии'][2]]
    assert values[24] is None and values[27] is None                            # ФИО принятого, источник закрытия


def test_replacement_fields_and_people_for_pickers(nlw):
    svc = nlw['nl']
    hr = ctx(nlw, HR_HEAD)
    page = svc.create(hr, vacancy_body(kind='replacement', replaced_user_id=51, leave_reason='own', left_at='2026-11-10',
                                       ceo_approved=True, manager_id=30))
    vacancy = page['vacancy']
    assert vacancy['replaced_label'] == 'Бывший Сотрудник' and vacancy['manager_name'] == 'Глава Продаж'
    assert vacancy['leave_text'] == 'По собственному желанию' and vacancy['numbers']['days_absent'] == 27
    with pytest.raises(NlError):
        svc.update(hr, vacancy['id'], {'manager_id': 9999})
    edited = svc.update(hr, vacancy['id'], {'kind': 'new'})['vacancy']
    assert edited['replaced_user_id'] is None and edited['left_at'] is None
    people = svc.people(hr)
    assert any(row['id'] == SUPER for row in people)


# ─── Файл резюме ─────────────────────────────────────────────────────────────

def test_resume_file_upload_download_and_remove(nlw):
    svc = nlw['nl']
    hr = ctx(nlw, HR_HEAD)
    vacancy_id = svc.create(hr, vacancy_body())['vacancy']['id']
    with pytest.raises(NlError) as error:
        svc.add_candidate(hr, vacancy_id, {'full_name': 'С файлом', 'source': 'telegram'}, (b'MZ', 'cv.exe'))
    assert error.value.code == 'HIRING_NL_FILE_TYPE'
    row = svc.add_candidate(hr, vacancy_id, {'full_name': 'С файлом', 'source': 'telegram'}, (b'%PDF-1.4 cv', 'CV.pdf'))
    assert row['file'] == {'name': 'CV.pdf', 'size': 11, 'type': 'application/pdf'} and 'file_path' not in row
    content, name, ctype = svc.file(hr, row['id'])
    assert content == b'%PDF-1.4 cv' and name == 'CV.pdf' and ctype == 'application/pdf'
    # Без файла у резюме не останется ни ссылки, ни файла — не даём.
    with pytest.raises(NlError):
        svc.remove_file(hr, row['id'])
    svc.update_candidate(hr, row['id'], {'resume_url': 'https://drive.test/cv'})
    replaced = svc.attach_file(hr, row['id'], (b'new', 'cv2.docx'))
    assert replaced['file']['name'] == 'cv2.docx' and len(nlw['storage'].blobs) == 1
    assert svc.remove_file(hr, row['id'])['file'] is None and nlw['storage'].blobs == {}


# ─── hh.kz ───────────────────────────────────────────────────────────────────

def bridge_tasks(service, done=None):
    """Длинный опрос моста без ожидания: отдать результаты и забрать задания."""
    payload = {'wait': 0}
    if done is not None:
        payload.update({'done': done, 'take': False})
    return service.hh_agent_tasks(payload, sleep=lambda _s: None)


def test_hh_link_counts_previous_and_brings_them_only_after_confirmation(nlw):
    """Закрепили за вакансией hh: её новые отклики — в вакансию, а прежние (со дня открытия) — только после подтверждения
    с их числом (владелец 07.12.2026: «выходило подтверждение с кол-вом предыдущих откликов до подключения что бы можно
    было только после подтверждения получить предыдущие»)."""
    svc, service = nlw['nl'], nlw['service']
    hr = ctx(nlw, HR_HEAD)
    page = svc.create(hr, vacancy_body(hh_vacancy_id=HH_LAWYER))
    vacancy = page['vacancy']
    assert vacancy['hh_vacancy_id'] == HH_LAWYER and vacancy['hh_url'] == 'https://hh.kz/vacancy/501'
    assert vacancy['hh_backlog'] == {'state': 'counting', 'count': None, 'since': datetime(2026, 11, 20), 'error': None}
    with nlw['db']._get_cursor() as cur:
        rule = queries.get_integration(cur, 'hh')['settings']['vacancies'][HH_LAWYER]
    # Была выключена — включена с этой минуты: обычный опрос моста несёт только новые.
    assert rule['on'] is True and rule['since'] == NOW.isoformat(timespec='seconds')
    # Вторая вакансия за ту же вакансию hh — нельзя; невидимую мосту — нельзя.
    with pytest.raises(NlError) as error:
        svc.create(hr, vacancy_body(title='Второй юрист', hh_vacancy_id=HH_LAWYER))
    assert error.value.status == 409
    with pytest.raises(NlError):
        svc.create(hr, vacancy_body(title='Чужая', hh_vacancy_id='777'))
    with pytest.raises(NlError) as error:
        svc.backlog_action(hr, vacancy['id'], 'import')              # мост ещё не посчитал
    assert error.value.code == 'HIRING_NL_BACKLOG_PENDING'

    # Мост забирает задание счёта и отвечает числом.
    tasks = [task for task in bridge_tasks(service)['tasks'] if task['kind'] == 'count']
    assert [(task['vacancy_id'], task['since']) for task in tasks] == [(HH_LAWYER, '2026-11-20T00:00:00+05:00')]
    assert bridge_tasks(service, done=[{'id': tasks[0]['id'], 'ok': True, 'kind': 'count', 'count': 3}])['accepted'] == [tasks[0]['id']]
    backlog = svc.get(hr, vacancy['id'])['vacancy']['hh_backlog']
    assert (backlog['state'], backlog['count']) == ('ready', 3)

    # До подтверждения: мосту не говорим дочитать; пришедший до закрепления (страховка) не принимается, новый — да.
    # SMM-менеджера включили для общего пула: сама новая вакансия hh не идёт никуда (владелец 17.12.2026).
    with nlw['db']._get_cursor() as cur:
        stored = queries.get_integration(cur, 'hh')['settings']['vacancies']
        icore = queries.create_vacancy(cur, 'SMM', 367, False, SUPER, NOW)
        queries.hh_save_settings(cur, NOW, dict(stored, **{HH_SMM: {'on': True, 'vacancy_id': icore}}))
    reply = service.hh_agent_push(hh_payload(
        hh_item(9001, '+7 (701) 111-22-33', at='2026-12-07T10:30:00+03:00'),        # после закрепления — в вакансию
        hh_item(9002, '+7 (701) 111-22-55', at='2026-12-01T10:00:00+03:00'),        # до закрепления — без подтверждения нет
        hh_item(9005, '+7 (701) 555-00-01', vacancy=HH_SMM, vacancy_name='SMM-менеджер'),  # не закреплена — в пул
    ))
    assert [row['outcome'] for row in reply['results']] == ['nl_created', 'before_since', 'created']
    assert reply['settings']['backfill'] == {} and HH_LAWYER not in reply['settings']['off']
    assert reply['settings']['on'] == [HH_LAWYER, HH_SMM]          # закреплённая нужна мосту и без вакансии iCORE

    # «Перенести» — мосту дочитать с того момента, с которого считали.
    backlog = svc.backlog_action(hr, vacancy['id'], 'import')['vacancy']['hh_backlog']
    assert backlog['state'] == 'importing'
    with pytest.raises(NlError):
        svc.backlog_action(hr, vacancy['id'], 'skip')                 # решение уже принято
    reply = service.hh_agent_push(dict(hh_payload(
        hh_item(9101, '+7 (701) 111-22-66', at='2026-12-01T10:00:00+03:00'),        # прежний — в вакансию
        hh_item(9102, '+7 701 111 22 66', at='2026-12-02T09:00:00+03:00'),          # тот же телефон — повтор
        hh_item(9103, '+7 (701) 111-22-44', at='2026-11-19T10:00:00+03:00'),        # до дня открытия 20.11 — нет
        hh_item(9104, '+7 777 999 88 77', at='2026-11-20T08:00:00+03:00'),          # сотрудник — не помеха (перевод)
    ), backfilled={HH_LAWYER: '2026-11-19T19:00:00+00:00'}))
    assert [row['outcome'] for row in reply['results']] == ['nl_created', 'nl_repeat', 'before_since', 'nl_created']
    assert reply['settings']['backfill'] == {HH_LAWYER: '2026-11-20T00:00:00+05:00'}
    assert svc.get(hr, vacancy['id'])['vacancy']['hh_backlog']['state'] == 'imported'

    page = svc.get(hr, vacancy['id'])
    assert len(page['candidates']) == 3 and page['vacancy']['numbers']['unseen'] == 3
    first = next(row for row in page['candidates'] if row['hh_topic_id'] == 9101)
    assert first['source'] == nl.SOURCE_HH and first['full_name'] == 'Откликов Отклик'
    assert first['resume_url'].startswith('https://hh.kz/resume/') and first['received_at'] == datetime(2026, 12, 1, 12, 0)
    full = svc.candidate(hr, first['id'])
    assert full['hh'][0]['letter'] == 'Здравствуйте!' and full['hh'][0]['resume']['title'] == 'Юрист'
    assert {event['kind'] for event in full['history']} == {'received', 'repeat'}
    assert svc.get(hr, vacancy['id'])['vacancy']['numbers']['unseen'] == 2       # открыли — «новое» погасло
    with nlw['db']._get_cursor() as cur:
        cur.execute("SELECT topic_id, outcome, nl_candidate_id, letter IS NOT NULL FROM hiring_hh_topics "
                    "WHERE topic_id IN (9002, 9101, 9102, 9103) ORDER BY topic_id")
        topics = cur.fetchall()
        cur.execute("SELECT COUNT(*) FROM hiring_cards")
        cards = cur.fetchone()[0]
    assert topics == [(9002, 'before_since', None, False), (9101, 'nl_created', first['id'], True),
                      (9102, 'nl_repeat', first['id'], True), (9103, 'before_since', None, False)]
    assert cards == 1
    # Источник отклика hh не меняется руками.
    with pytest.raises(NlError):
        svc.update_candidate(hr, first['id'], {'source': 'linkedin'})

    # Снять связь — вакансия hh выключается (иначе её отклики пошли бы в общий пул), вопрос о прежних — тоже.
    page = svc.update(hr, vacancy['id'], {'hh_vacancy_id': None})
    assert page['vacancy']['hh_backlog'] is None
    with nlw['db']._get_cursor() as cur:
        rule = queries.get_integration(cur, 'hh')['settings']['vacancies'][HH_LAWYER]
        assert nl_queries.hh_links(cur) == {}
    assert rule == {'on': False}
    assert service.hh_agent_push(hh_payload())['settings']['backfill'] == {}


def test_hh_link_of_a_new_vacancy_starts_now(nlw):
    """Вакансия hh, которую в «Интеграциях» ещё не трогали, сама не включена (владелец 17.12.2026): закрепили — мост читает
    её с этой минуты, прежние отклики ждут «Перенести», а в общий пул не падает ничего."""
    svc, service = nlw['nl'], nlw['service']
    hr = ctx(nlw, HR_HEAD)
    reply = service.hh_agent_push(hh_payload(hh_item(9301, '+7 (701) 111-33-01', vacancy=HH_SMM)))
    assert [row['outcome'] for row in reply['results']] == ['vacancy_off'] and HH_SMM not in reply['settings']['on']
    svc.create(hr, vacancy_body(title='SMM', hh_vacancy_id=HH_SMM))
    with nlw['db']._get_cursor() as cur:
        rule = queries.get_integration(cur, 'hh')['settings']['vacancies'][HH_SMM]
    assert rule == {'on': True, 'since': NOW.isoformat(timespec='seconds')}
    reply = service.hh_agent_push(hh_payload(hh_item(9302, '+7 (701) 111-33-02', vacancy=HH_SMM, at='2026-12-07T10:30:00+03:00')))
    assert [row['outcome'] for row in reply['results']] == ['nl_created'] and HH_SMM in reply['settings']['on']
    assert reply['settings']['since_by_vacancy'][HH_SMM] == '2026-12-07T12:00:00+05:00'


def test_hh_backlog_skip_and_failed_count_recount(nlw):
    """«Не переносить» — мосту дочитывать не говорим; мост не смог посчитать — «Посчитать снова» даёт новое задание."""
    svc, service = nlw['nl'], nlw['service']
    hr = ctx(nlw, HR_HEAD)
    vacancy_id = svc.create(hr, vacancy_body(hh_vacancy_id=HH_LAWYER))['vacancy']['id']
    task = next(task for task in bridge_tasks(service)['tasks'] if task['kind'] == 'count')
    bridge_tasks(service, done=[{'id': task['id'], 'ok': True, 'kind': 'count', 'count': 0}])
    assert svc.get(hr, vacancy_id)['vacancy']['hh_backlog']['state'] == 'empty'     # нечего переносить — без вопроса
    svc.backlog_action(hr, vacancy_id, 'recount')
    for attempt in range(3):                                        # прежний мост: «неизвестное задание» трижды
        nlw['clock'].now = NOW + timedelta(minutes=5 * (attempt + 1))
        task = next(task for task in bridge_tasks(service)['tasks'] if task['kind'] == 'count')
        bridge_tasks(service, done=[{'id': task['id'], 'ok': False, 'error': 'неизвестное задание: count'}])
    backlog = svc.get(hr, vacancy_id)['vacancy']['hh_backlog']
    assert backlog['state'] == 'failed' and 'неизвестное задание' in backlog['error']
    svc.backlog_action(hr, vacancy_id, 'recount')
    assert svc.get(hr, vacancy_id)['vacancy']['hh_backlog']['state'] == 'counting'
    task = next(task for task in bridge_tasks(service)['tasks'] if task['kind'] == 'count')
    bridge_tasks(service, done=[{'id': task['id'], 'ok': True, 'kind': 'count', 'count': 4}])
    page = svc.backlog_action(hr, vacancy_id, 'skip')
    assert (page['vacancy']['hh_backlog']['state'], page['vacancy']['hh_backlog']['count']) == ('skipped', 4)
    assert service.hh_agent_push(hh_payload())['settings']['backfill'] == {}
    assert [event['body'] for event in page['events']][0] == 'Прежние отклики hh (4) — не переносить'


def test_relink_switches_both_hh_vacancies(nlw):
    """Сменить вакансию hh: прежняя выключается, новая включается — обе правки доходят (одна не затирает другую)."""
    svc = nlw['nl']
    hr = ctx(nlw, HR_HEAD)
    vacancy_id = svc.create(hr, vacancy_body(hh_vacancy_id=HH_LAWYER))['vacancy']['id']
    svc.update(hr, vacancy_id, {'hh_vacancy_id': HH_SMM})
    with nlw['db']._get_cursor() as cur:
        rules_by_id = queries.get_integration(cur, 'hh')['settings']['vacancies']
        links = nl_queries.hh_links(cur)
    assert rules_by_id[HH_LAWYER] == {'on': False} and rules_by_id[HH_SMM]['on'] is True
    assert list(links) == [HH_SMM]


# ─── Выгрузки ────────────────────────────────────────────────────────────────

def test_exports_have_file_columns_and_candidates(nlw):
    from openpyxl import load_workbook
    svc = nlw['nl']
    hr = ctx(nlw, HR_HEAD)
    vacancy_id = svc.create(hr, vacancy_body())['vacancy']['id']
    row = add(nlw, vacancy_id, phone='87011234567')
    step(nlw, row['id'], 'advance')
    book = load_workbook(io.BytesIO(svc.export_all(hr, {})))
    sheet = book['Вакансии']
    assert [cell.value for cell in sheet[1]] == [column[0] for column in nl.EXPORT_COLUMNS]
    values = [cell.value for cell in sheet[2]]
    assert values[4] == 'Юрист компании' and values[18:20] == [1, 1]
    assert sheet.cell(row=2, column=14).number_format == 'DD.MM.YYYY'
    content, title = svc.export_one(hr, vacancy_id)
    one = load_workbook(io.BytesIO(content))
    assert one.sheetnames == ['Вакансия', 'Кандидаты', 'Описание', 'О выгрузке'] and title == 'Юрист компании'
    people = one['Кандидаты']
    assert people.cell(row=2, column=1).value == 'Кандидат Тестов'
    assert people.cell(row=2, column=2).value == '+7 701 123 45 67'          # текстом — не «число как текст»
    assert people.cell(row=2, column=18).value == 'https://portal.test/?view=hiring&nl_resume=%d' % row['id']


# ─── Ручки ───────────────────────────────────────────────────────────────────

def test_routes_open_only_the_tab_for_granted_person(client):  # noqa: F811
    service = client.world['service']
    with client.world['db']._get_cursor() as cur:
        nl_queries.grant(cur, STRANGER, HR_HEAD, datetime(2026, 12, 7, 12, 0))
    boot = client.get('/api/hiring', headers=as_user(STRANGER))
    assert boot.status_code == 200 and boot.get_json()['capabilities']['nonlinear'] is True
    # К остальным ручкам воронки человек только с этим доступом не попадает.
    assert client.get('/api/hiring/board', headers=as_user(STRANGER)).status_code == 403
    assert client.get('/api/hiring/nl', headers=as_user(STRANGER)).status_code == 200
    # Рекрутер без доступа во вкладку не попадает.
    denied = client.get('/api/hiring/nl', headers=as_user(REC1))
    assert denied.status_code == 403 and denied.get_json()['code'] == 'HIRING_NL_FORBIDDEN'
    created = client.post('/api/hiring/nl/vacancies', json=vacancy_body(), headers=as_user(STRANGER))
    assert created.status_code == 201
    vacancy_id = created.get_json()['vacancy']['id']
    bad = client.post('/api/hiring/nl/vacancies', json={'title': ''}, headers=as_user(STRANGER))
    assert bad.status_code == 400 and bad.get_json()['fields'] == {'title': 'Заполните'}
    # Резюме с файлом — multipart; без хранилища у тестового сервиса — понятный отказ, а не 500.
    form = client.post('/api/hiring/nl/vacancies/%d/candidates' % vacancy_id, headers=as_user(STRANGER),
                       data={'payload': '{"full_name": "Файл", "source": "site"}', 'file': (io.BytesIO(b'%PDF'), 'cv.pdf')},
                       content_type='multipart/form-data')
    assert form.status_code == 503 and form.get_json()['code'] == 'HIRING_NL_NO_STORAGE'
    added = client.post('/api/hiring/nl/vacancies/%d/candidates' % vacancy_id, headers=as_user(STRANGER),
                        json={'full_name': 'Ссылка', 'source': 'site', 'resume_url': 'https://site.test/cv'})
    assert added.status_code == 201
    candidate_id = added.get_json()['id']
    moved = client.post('/api/hiring/nl/candidates/%d/step' % candidate_id, json={'action': 'advance'},
                        headers=as_user(STRANGER))
    assert moved.status_code == 200 and moved.get_json()['stage'] == 'phone'
    stale = client.post('/api/hiring/nl/candidates/%d/step' % candidate_id, json={'action': 'restore'},
                        headers=as_user(STRANGER))
    assert stale.status_code == 409
    export = client.get('/api/hiring/nl/vacancies/%d/export' % vacancy_id, headers=as_user(STRANGER))
    assert export.status_code == 200 and 'attachment' in export.headers['Content-Disposition']
    assert client.get('/api/hiring/nl/export', headers=as_user(STRANGER)).status_code == 200
    page = client.get('/api/hiring/nl/vacancies/%d' % vacancy_id, headers=as_user(STRANGER)).get_json()
    assert page['vacancy']['numbers']['funnel'][1]['count'] == 1
    # Открывать доступ — HRD и суперадмин.
    assert client.post('/api/hiring/nl/access', json={'user_id': REC1}, headers=as_user(STRANGER)).status_code == 403
    granted = client.post('/api/hiring/nl/access', json={'user_id': REC1}, headers=as_user(HR_HEAD))
    assert granted.status_code == 200 and {row['user_id'] for row in granted.get_json()['items']} == {REC1, STRANGER}
    assert client.delete('/api/hiring/nl/access/%d' % REC1, headers=as_user(SUPER)).status_code == 200
    # «Интеграции» подписывают закреплённую вакансию hh (у тестового моста вакансий нет — пустой список без падения).
    assert client.get('/api/hiring/integrations', headers=as_user(HR_HEAD)).status_code == 200
    assert service.nonlinear.hh_links is not None
