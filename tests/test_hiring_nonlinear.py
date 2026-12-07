# -*- coding: utf-8 -*-
"""«Нелинейные вакансии» (владелец 07.12.2026): чистые правила hiring/nonlinear.py — без базы.

Строка выгрузки сверяется с единственной строкой файла владельца «Recruitment report.xlsx»: те же 31 колонка, те же
значения у того же примера (Senior / Lead специалист по ИБ, открыта 30.10.2026, 35 → 15 → 15 → 3 → 1 → 1, принят
Иванов Иван с hh, вышел 23.11.2026).
"""

from datetime import date, datetime

import pytest

from hiring import access, hh
from hiring import nonlinear as nl
from hiring.nonlinear import NlError

NOW = datetime(2026, 12, 7, 12, 0)
TODAY = NOW.date()


def candidate(**fields):
    base = {'id': 7, 'stage': nl.NEW, 'rejected_at': None, 'offer_answer': None, 'probation_result': None}
    base.update(fields)
    return base


# ─── Вакансия: форма ─────────────────────────────────────────────────────────

def test_vacancy_form_requires_title_kind_headcount_dates_and_plan():
    with pytest.raises(NlError) as error:
        nl.clean_vacancy({})
    assert error.value.fields == {'title': 'Заполните'}
    fields = nl.clean_vacancy({'title': '  Юрист  ', 'kind': 'new', 'headcount': '2', 'opened_at': '2026-12-01',
                               'plan_days': '30'})
    assert fields['title'] == 'Юрист' and fields['headcount'] == 2 and fields['opened_at'] == date(2026, 12, 1)
    assert fields['probation_months'] == nl.DEFAULT_PROBATION_MONTHS
    with pytest.raises(NlError) as error:
        nl.clean_vacancy({'title': 'Юрист', 'kind': 'new', 'headcount': 0, 'opened_at': '2026-12-01', 'plan_days': 30})
    assert 'headcount' in error.value.fields
    with pytest.raises(NlError) as error:
        nl.clean_vacancy({'title': 'Юрист', 'kind': 'contract', 'headcount': 1, 'opened_at': '2026-12-01', 'plan_days': 30})
    assert 'kind' in error.value.fields
    with pytest.raises(NlError):
        nl.clean_vacancy({'title': 'Юрист', 'kind': 'new', 'headcount': 1, 'opened_at': '2026-12-01', 'plan_days': 0})
    # Правка — только присланные поля; дату открытия стереть нельзя.
    assert nl.clean_vacancy({'city': 'Астана'}, partial=True) == {'city': 'Астана'}
    with pytest.raises(NlError):
        nl.clean_vacancy({'opened_at': ''}, partial=True)


def test_vacancy_texts_keep_paragraphs_and_links_are_http_only():
    fields = nl.clean_vacancy({'description': 'Строка 1\r\n\r\n\r\n\r\nСтрока 2  ', 'posting_url': 'hh.kz/vacancy/1'},
                              partial=True)
    assert fields['description'] == 'Строка 1\n\nСтрока 2'
    assert fields['posting_url'] == 'https://hh.kz/vacancy/1'
    for bad in ('javascript:alert(1)', 'file:///etc/passwd', 'ftp://x.kz/a', 'https://a b.kz'):
        with pytest.raises(NlError):
            nl.clean_url(bad)


def test_replacement_fields_only_for_replacement():
    fields = nl.replacement_fields_off({'title': 'X', 'replaced_name': 'Петров', 'left_at': date(2026, 11, 1)})
    assert all(fields[key] is None for key in nl.REPLACEMENT_FIELDS) and fields['title'] == 'X'


# ─── Вакансия: числа отчёта ──────────────────────────────────────────────────

def test_days_in_work_ratio_and_overdue_like_the_file():
    vacancy = {'status': nl.IN_WORK, 'opened_at': date(2026, 10, 30), 'plan_days': 30, 'closed_at': None}
    assert nl.days_in_work(vacancy, TODAY) == 38
    # Как в файле: =P2/Q2 — плановые дни ÷ дни в работе.
    assert nl.plan_ratio(30, 38) == round(30 / 38, 4)
    assert nl.plan_ratio(30, 0) is None
    assert nl.is_overdue(vacancy, TODAY)
    # Закрытая считается до дня закрытия и просроченной не бывает.
    closed = dict(vacancy, status=nl.CLOSED, closed_at=date(2026, 11, 15))
    assert nl.days_in_work(closed, TODAY) == 16 and not nl.is_overdue(closed, TODAY)
    assert nl.close_month(date(2026, 11, 15)) == 'ноябрь'
    # Отложенная — тоже не «просрочена»: её не ведут.
    assert not nl.is_overdue(dict(vacancy, status=nl.PAUSED), TODAY)
    # Граница: ровно плановый день — ещё в срок, следующий — сверх срока.
    on_plan = dict(vacancy, opened_at=date(2026, 11, 7))
    assert nl.days_in_work(on_plan, TODAY) == 30 and not nl.is_overdue(on_plan, TODAY)
    assert nl.is_overdue(dict(vacancy, opened_at=date(2026, 11, 6)), TODAY)


def test_days_absent_only_for_replacement_until_new_start_or_today():
    vacancy = {'kind': nl.KIND_REPLACEMENT, 'left_at': date(2026, 11, 1)}
    assert nl.days_absent(vacancy, [], TODAY) == 36
    assert nl.days_absent(vacancy, [{'start_date': date(2026, 11, 23)}], TODAY) == 22
    assert nl.days_absent({'kind': nl.KIND_NEW, 'left_at': date(2026, 11, 1)}, [], TODAY) is None
    assert nl.days_absent(dict(vacancy, left_at=date(2026, 12, 20)), [], TODAY) == 0


def test_probation_end_keeps_the_day_or_takes_month_end():
    assert nl.probation_end(date(2026, 11, 23), 3) == date(2027, 2, 23)
    assert nl.probation_end(date(2026, 11, 30), 3) == date(2027, 2, 28)
    assert nl.probation_end(date(2027, 11, 30), 3) == date(2028, 2, 29)
    assert nl.probation_end(date(2026, 11, 23), 0) is None


# ─── Кандидат: шаги ──────────────────────────────────────────────────────────

def test_steps_go_one_by_one_with_owner_button_words():
    assert nl.ADVANCE_LABELS[nl.NEW] == 'Был телефонный разговор'
    row = candidate()
    marks = []
    for target in (nl.PHONE, nl.HR, nl.RECOMMENDED, nl.OFFER):
        assert 'advance' in nl.actions(row)
        changes, kind, body = nl.advance_changes(row, NOW)
        assert changes['stage'] == target and changes[nl.STAGE_MARKS[target]] == NOW and kind == 'stage'
        marks.append(nl.STAGE_MARKS[target])
        row = dict(row, **changes)
    # На предложении — сначала ответ: принял или отказался; без ответа дальше не пускает (и с датой выхода).
    assert nl.actions(row)[:2] == ['offer_accepted', 'offer_declined']
    with pytest.raises(NlError) as error:
        nl.advance_changes(row, NOW, start_date=date(2026, 12, 7))
    assert error.value.code == 'HIRING_NL_NEED_ANSWER'
    changes, _kind, body = nl.offer_answer_changes(row, nl.OFFER_ACCEPTED, NOW)
    assert body == 'Принял предложение'
    row = dict(row, **changes)
    assert nl.actions(row)[0] == 'advance'
    with pytest.raises(NlError) as error:
        nl.advance_changes(row, NOW)
    assert 'start_date' in error.value.fields
    changes, _kind, body = nl.advance_changes(row, NOW, start_date=date(2026, 11, 23), probation_months=3)
    assert changes['stage'] == nl.HIRED and changes['start_date'] == date(2026, 11, 23)
    assert changes['probation_end'] == date(2027, 2, 23) and body == 'Вышел на работу 23.11.2026'
    row = dict(row, **changes)
    # После выхода — итог ИС, отказа уже нет.
    assert nl.actions(row) == ['probation_passed', 'probation_failed', 'back']
    changes, _kind, _body = nl.probation_changes(row, nl.PROBATION_PASSED, NOW)
    assert nl.actions(dict(row, **changes)) == ['probation_reset', 'back']


def test_back_clears_the_last_mark_and_offer_answer_first():
    row = candidate(stage=nl.OFFER, phone_at=NOW, hr_at=NOW, recommended_at=NOW, offer_at=NOW,
                    offer_answer=nl.OFFER_ACCEPTED, offer_answer_at=NOW)
    changes, _kind, _body = nl.back_changes(row, NOW)
    assert changes == {'offer_answer': None, 'offer_answer_at': None, 'updated_at': NOW}
    row = dict(row, **changes)
    changes, _kind, body = nl.back_changes(row, NOW)
    assert changes['stage'] == nl.RECOMMENDED and changes['offer_at'] is None and 'Рекомендован' in body
    with pytest.raises(NlError):
        nl.back_changes(candidate(), NOW)
    hired = candidate(stage=nl.HIRED, start_date=date(2026, 11, 23), probation_end=date(2027, 2, 23))
    changes, _kind, _body = nl.back_changes(hired, NOW)
    assert changes['stage'] == nl.OFFER and changes['start_date'] is None and changes['probation_end'] is None


def test_reject_needs_side_and_reason_other_needs_words_restore_returns():
    row = candidate(stage=nl.HR, phone_at=NOW, hr_at=NOW)
    with pytest.raises(NlError):
        nl.reject_changes(row, None, 'experience', None, NOW)
    with pytest.raises(NlError):
        nl.reject_changes(row, nl.SIDE_OURS, 'declined_offer', None, NOW)    # причина чужой стороны
    with pytest.raises(NlError) as error:
        nl.reject_changes(row, nl.SIDE_OURS, 'other', '  ', NOW)
    assert 'note' in error.value.fields
    changes, kind, body = nl.reject_changes(row, nl.SIDE_OURS, 'experience', None, NOW)
    assert changes['reject_stage'] == nl.HR and kind == 'reject' and body == 'Мы отказали: Не подходит по опыту'
    rejected = dict(row, **changes)
    # Отказ не стирает шагов: кандидат остаётся в числе прошедших собеседование.
    assert rejected['hr_at'] == NOW
    assert nl.actions(rejected) == ['restore'] and nl.reject_label(rejected) == 'Мы отказали · Не подходит по опыту'
    with pytest.raises(NlError):
        nl.advance_changes(rejected, NOW)
    changes, _kind, _body = nl.restore_changes(rejected, NOW)
    assert changes['rejected_at'] is None and dict(rejected, **changes)['stage'] == nl.HR


def test_declined_offer_is_candidate_refusal_at_offer():
    row = candidate(stage=nl.OFFER, offer_at=NOW)
    changes, _kind, body = nl.offer_answer_changes(row, nl.OFFER_DECLINED, NOW)
    assert changes['reject_side'] == nl.SIDE_CANDIDATE and changes['reject_stage'] == nl.OFFER
    assert body == 'Отказался от предложения'
    # Вернули в работу — ответ снят, снова ждём ответа.
    restored = dict(row, **changes)
    changes, _kind, _body = nl.restore_changes(restored, NOW)
    assert changes['offer_answer'] is None


# ─── Кандидат: форма ─────────────────────────────────────────────────────────

def test_candidate_form_source_required_other_needs_words():
    with pytest.raises(NlError) as error:
        nl.clean_candidate({'full_name': 'Иван'})
    assert 'source' in error.value.fields
    with pytest.raises(NlError) as error:
        nl.clean_candidate({'full_name': 'Иван', 'source': 'other'})
    assert 'source_note' in error.value.fields
    fields = nl.clean_candidate({'full_name': 'Иван', 'source': 'linkedin', 'source_note': 'лишнее', 'phone': '8 (701) 234-56-78',
                                 'email': 'Ivan@Mail.KZ', 'resume_url': 'https://linkedin.com/in/ivan', 'received_at': '2026-12-01'})
    assert fields['source_note'] is None and fields['phone_key'] == '7012345678' and fields['email'] == 'ivan@mail.kz'
    assert fields['received_at'] == datetime(2026, 12, 1, 12, 0)
    for phone in ('12-34', 'abc'):
        with pytest.raises(NlError):
            nl.clean_candidate({'full_name': 'Иван', 'source': 'site', 'phone': phone})
    with pytest.raises(NlError):
        nl.clean_candidate({'full_name': 'Иван', 'source': 'site', 'email': 'ivan@'})


def test_file_types_by_extension():
    assert nl.file_kind('CV Иванов.PDF') == 'application/pdf'
    assert nl.file_kind('cv.docx').startswith('application/vnd.openxmlformats')
    assert nl.file_kind('cv.exe') is None and nl.file_kind('cv') is None
    assert nl.safe_file_name('a/b\\c:d.pdf') == 'a_b_c_d.pdf'


# ─── Выгрузка: колонки файла ─────────────────────────────────────────────────

FILE_HEADERS = [
    'Наименование компании', 'Город', 'Департамент', 'Категория', 'Наименование вакансии',
    'Тип вакансии (новая, замена, перевод)', 'Кол-во вакансий', 'Статус (в работе, закрыта, отложена)',
    'ФИО линейного руководителя', 'ФИО заменяемого', 'Причина ухода сотрудника', 'Кол-во дней отсутствия сотрудника',
    'Утверждена ген. директором', 'Дата открытия вакансии', 'Ответственный за вакансию', 'Плановое кол-во дней',
    'Кол-во дней в работе', '% выполнения установленных сроков', 'Кол-во полученных резюме',
    'Кол-во телеф. собеседований', 'Кол-во канд-тов, прошедших собес-ние с HR', 'Рекомендованы рук-лю',
    'Предложение о работе', 'Выход на работу', 'ФИО принятого на работу', 'Дата закрытия', 'Месяц закрытия',
    'Источник закрытия вакансии', 'Испыт срок', 'Итог по испыт сроку', 'Дата выхода факт',
]


def test_export_columns_are_the_file_columns_in_order():
    assert [column[0] for column in nl.EXPORT_COLUMNS] == FILE_HEADERS
    # Заливка заголовков — как в файле: синие вносят руками, зелёные — остальное.
    assert nl.EXPORT_COLUMNS[0][2] == '002060' and nl.EXPORT_COLUMNS[1][2] == '00B050'
    assert {nl.EXPORT_COLUMNS[index][0] for index in nl.EXPORT_DATE_COLUMNS} == {
        'Дата открытия вакансии', 'Дата закрытия', 'Испыт срок', 'Дата выхода факт'}


def test_export_row_reproduces_the_owner_file_example():
    vacancy = {'company_name': 'Igroup', 'city': 'Алматы', 'department_name': 'IT', 'category': 'middle',
               'title': 'Senior / Lead специалист по информационной безопасности (IT Security)', 'kind': nl.KIND_NEW,
               'headcount': 1, 'status': nl.CLOSED, 'manager_name': None, 'ceo_approved': None,
               'opened_at': date(2026, 10, 30), 'recruiter_name': 'Рекрутерова Анна', 'plan_days': 30,
               'closed_at': date(2026, 11, 15)}
    counts = {nl.NEW: 35, nl.PHONE: 15, nl.HR: 15, nl.RECOMMENDED: 3, nl.OFFER: 1, nl.HIRED: 1}
    accepted = [{'full_name': 'Иванов Иван', 'source': 'hh', 'source_note': None, 'start_date': date(2026, 11, 23),
                 'probation_end': date(2027, 2, 23), 'probation_result': None}]
    row = nl.export_row(vacancy, counts, accepted, TODAY)
    assert len(row) == len(FILE_HEADERS)
    values = dict(zip(FILE_HEADERS, row))
    assert values['Наименование компании'] == 'Igroup' and values['Категория'] == 'менеджер среднего звена'
    assert values['Тип вакансии (новая, замена, перевод)'] == 'новая'
    assert values['Статус (в работе, закрыта, отложена)'] == 'закрыта'
    assert values['ФИО заменяемого'] is None and values['Кол-во дней отсутствия сотрудника'] is None
    assert values['Дата открытия вакансии'] == date(2026, 10, 30)
    assert values['Кол-во дней в работе'] == 16 and values['% выполнения установленных сроков'] == round(30 / 16, 4)
    assert [values[name] for name in FILE_HEADERS[18:24]] == [35, 15, 15, 3, 1, 1]
    assert values['ФИО принятого на работу'] == 'Иванов Иван'
    assert values['Дата закрытия'] == date(2026, 11, 15) and values['Месяц закрытия'] == 'ноябрь'
    assert values['Источник закрытия вакансии'] == 'hh.kz'
    assert values['Испыт срок'] == date(2027, 2, 23) and values['Итог по испыт сроку'] == 'на рассмотрении'
    assert values['Дата выхода факт'] == date(2026, 11, 23)


def test_export_row_replacement_and_open_vacancy():
    vacancy = {'kind': nl.KIND_REPLACEMENT, 'status': nl.IN_WORK, 'opened_at': date(2026, 11, 1), 'plan_days': 30,
               'replaced_label': 'Петров Пётр', 'leave_reason': 'own', 'leave_note': 'переезд', 'left_at': date(2026, 10, 31),
               'ceo_approved': True, 'closed_at': date(2026, 11, 20)}
    values = dict(zip(FILE_HEADERS, nl.export_row(vacancy, {}, [], TODAY)))
    assert values['ФИО заменяемого'] == 'Петров Пётр'
    assert values['Причина ухода сотрудника'] == 'По собственному желанию — переезд'
    assert values['Кол-во дней отсутствия сотрудника'] == 37
    assert values['Утверждена ген. директором'] == 'Да'
    # Открытая: дата закрытия (оставшаяся от прошлого закрытия) в выгрузку не идёт.
    assert values['Дата закрытия'] is None and values['Месяц закрытия'] is None
    assert values['Кол-во полученных резюме'] == 0 and values['ФИО принятого на работу'] is None


# ─── Права и hh ──────────────────────────────────────────────────────────────

def test_access_hrd_super_and_granted_only():
    super_admin = {'user_id': 1, 'role': 'super_admin'}
    hrd = {'user_id': 2, 'role': 'admin', 'headed_codes': ['hr']}
    hr_member = {'user_id': 3, 'role': 'operator', 'department_code': 'hr'}
    lead_grant = {'user_id': 4, 'role': 'operator', 'grant': 'lead'}
    granted = {'user_id': 5, 'role': 'operator', 'nl_granted': True}
    fired = {'user_id': 6, 'role': 'super_admin', 'status': 'fired'}
    assert access.can_nonlinear(super_admin) and access.can_grant_nonlinear(super_admin)
    assert access.can_nonlinear(hrd) and access.can_grant_nonlinear(hrd)
    # Руководитель рекрутинга по выдаче и сотрудник HR — не HRD: вкладку им открывает HRD.
    assert not access.can_nonlinear(hr_member) and not access.can_nonlinear(lead_grant)
    assert access.can_nonlinear(granted) and not access.can_grant_nonlinear(granted)
    assert not access.can_nonlinear(fired)
    caps = access.capabilities(granted)
    assert caps['nonlinear'] and not caps['nonlinear_grant'] and not caps['recruiter']


def test_hh_view_marks_linked_vacancy_and_outcomes():
    row = {'cursor': {'vacancies': [{'id': '501', 'name': 'Юрист'}, {'id': '502', 'name': 'Оператор'}]}, 'settings': {}}
    view = hh.view(row, NOW, nl_links={'501': {'id': 9, 'title': 'Юрист компании'}})
    linked = {item['id']: item['nl_vacancy'] for item in view['vacancies']}
    assert linked == {'501': {'id': 9, 'title': 'Юрист компании'}, '502': None}
    assert {'nl_created', 'nl_repeat'} <= set(hh.OUTCOMES)
    assert nl.hh_floor({'opened_at': date(2026, 10, 30)}) == datetime(2026, 10, 30)


def test_links():
    assert nl.vacancy_link('https://icorehub.kz/', 5) == 'https://icorehub.kz/?view=hiring&nl_vacancy=5'
    assert nl.resume_link('https://icorehub.kz', 7) == 'https://icorehub.kz/?view=hiring&nl_resume=7'
    assert nl.hh_vacancy_url('139350057') == 'https://hh.kz/vacancy/139350057'
