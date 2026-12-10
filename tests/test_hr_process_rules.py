# -*- coding: utf-8 -*-
"""HR-процесс, очередь 1: чистые правила и права (hr_process/rules.py, access.py) — без базы.

Весь серверный путь на настоящем Postgres — tests/test_hr_process_postgres.py.
"""

from datetime import date, datetime
from decimal import Decimal

import pytest

from hr_process import access, rules
from hr_process.rules import HrpError


def _complete_linear(**extra):
    request = {
        'staff_type': 'linear', 'company_id': 1, 'department_id': 2, 'vacancy_id': 3, 'manager_id': 4, 'city': 'Алматы',
        'fte_count': 1, 'desired_start': date(2026, 12, 20), 'contract_type': 'gph', 'salary': Decimal('300000'),
        'schedule': '2/2', 'work_format': 'remote', 'probation': False, 'portrait': {'experience': 'любой'},
        'selection': {},
    }
    request.update(extra)
    return request


# ─── SLA и план (ФТ-5) ───────────────────────────────────────────────────────

def test_sla_is_calendar_days_from_creation_by_staff_type():
    assert rules.sla_days_for('linear') == 14 and rules.sla_days_for('nonlinear') == 30
    assert rules.sla_days_for('nonlinear', {'nonlinear': 21}) == 21
    assert rules.sla_days_for('linear', {'linear': 0}) == 14          # пустая настройка — значение ТЗ
    close = rules.plan_close_date(date(2026, 12, 20), 14)
    assert close == date(2027, 1, 3) and rules.plan_month(close) == date(2027, 1, 1)
    assert rules.next_month(date(2026, 12, 9)) == date(2027, 1, 1)
    assert rules.clean_month('2026-02') == date(2026, 2, 1)


# ─── Маршрут согласования (ФТ-3, ФТ-37, ФТ-41, ФТ-29) ────────────────────────

@pytest.mark.parametrize('request_fields, steps', [
    ({'reason': 'growth', 'staff_type': 'linear'}, ('department',)),
    ({'reason': 'growth', 'staff_type': 'linear', 'individual_conditions': True}, ('department', 'individual')),
    ({'reason': 'growth', 'staff_type': 'nonlinear'}, ('monitoring', 'department')),
    ({'reason': 'growth', 'staff_type': 'nonlinear', 'individual_conditions': True},
     ('monitoring', 'department', 'individual')),
    ({'reason': 'replacement', 'same_conditions': True, 'individual_conditions': True}, ()),
    ({'reason': 'replacement', 'same_conditions': False, 'individual_conditions': True}, ('individual',)),
    ({'reason': 'replacement', 'same_conditions': False}, ()),
])
def test_approval_steps(request_fields, steps):
    assert rules.approval_steps(request_fields) == steps


def test_next_step_skips_repeat_by_same_person():
    request = {'reason': 'growth', 'staff_type': 'nonlinear', 'individual_conditions': True}
    assert rules.next_step(request, None) == 'monitoring'
    assert rules.next_step(request, 'monitoring', approvers={'department': 242, 'individual': 214}) == 'department'
    assert rules.next_step(request, 'department', approvers={'department': 242, 'individual': 214}) == 'individual'
    assert rules.next_step(request, 'department', approvers={'department': 214, 'individual': 214}) is None
    assert rules.next_step(request, 'individual', approvers={'department': 242, 'individual': 214}) is None


def test_track_marks_stop_where_request_was_rejected():
    request = {'reason': 'growth', 'staff_type': 'linear', 'status': 'cancelled', 'cancelled_from': 'department'}
    assert [(step['code'], step['state']) for step in rules.track(request)] == [
        ('draft', 'done'), ('department', 'stopped'), ('approved', 'todo'), ('in_work', 'todo'), ('closed', 'todo')]
    request = {'reason': 'growth', 'staff_type': 'nonlinear', 'status': 'approval', 'approval_step': 'department'}
    assert [step['state'] for step in rules.track(request)] == ['done', 'done', 'current', 'todo', 'todo', 'todo']
    closed = {'reason': 'growth', 'staff_type': 'linear', 'status': 'closed'}
    assert {step['state'] for step in rules.track(closed)} == {'done'}


# ─── Условная обязательность (ТЗ 3.3, ФТ-38) ─────────────────────────────────

def test_complete_linear_request_has_no_problems():
    assert rules.submit_problems(_complete_linear()) == {}


@pytest.mark.parametrize('change, field', [
    ({'salary': None}, 'salary'),
    ({'work_format': 'office'}, 'work_address'),
    ({'probation': None}, 'probation'),
    ({'probation': True}, 'probation_days'),
    ({'selection': {'training': True}}, 'selection.training_days'),
    ({'selection': {'attestation': True}}, 'selection.attestation_pass'),
    ({'selection': {'test_task': True}}, 'selection.test_task_details'),
    ({'portrait': {}}, 'portrait'),
    ({'city': ' '}, 'city'),
    ({'fte_count': 0}, 'fte_count'),
])
def test_conditional_required_fields(change, field):
    assert field in rules.submit_problems(_complete_linear(**change))


def test_individual_conditions_lift_salary_requirement():
    assert 'salary' not in rules.submit_problems(_complete_linear(salary=None, individual_conditions=True))


def test_nonlinear_requires_portrait_and_interview_stages():
    problems = rules.submit_problems(_complete_linear(staff_type='nonlinear', portrait={}))
    assert {'portrait.goal', 'portrait.experience', 'portrait.skills_hard', 'portrait.skills_soft',
            'portrait.stop_factors', 'selection.interview_stages'} <= set(problems)
    assert 'portrait' not in problems


def test_form_cleaning_limits_and_types():
    form = rules.clean_request_form({'staff_type': 'linear', 'fte_count': '3', 'salary': '300 000,50',
                                     'desired_start': '20.12.2026', 'probation': '', 'observer_ids': [5, '5', 6],
                                     'portrait': {'experience': '  опыт  ', 'unknown': 'x'},
                                     'selection': {'training': 'true', 'training_days': '4'}})
    assert form['fte_count'] == 3 and form['salary'] == Decimal('300000.50')
    assert form['desired_start'] == date(2026, 12, 20) and form['probation'] is None
    assert form['observer_ids'] == [5, 6] and form['portrait'] == {'experience': 'опыт'}
    assert form['selection'] == {'training': True, 'training_days': 4}
    with pytest.raises(HrpError):
        rules.clean_request_form({'staff_type': 'other'})
    with pytest.raises(HrpError):
        rules.clean_request_form({'salary_min': 5, 'salary_max': 1})
    with pytest.raises(HrpError):
        rules.clean_request_form({'fte_count': 1000})


def test_monitoring_needs_range_and_compares_salary():
    with pytest.raises(HrpError) as error:
        rules.clean_monitoring({'monitoring_min': 1})
    assert 'monitoring_max' in error.value.fields
    request = {'monitoring_min': Decimal('600000'), 'monitoring_max': Decimal('900000')}
    assert rules.salary_vs_range(dict(request, salary=Decimal('500000'))) == 'below'
    assert rules.salary_vs_range(dict(request, salary_min=Decimal('650000'), salary_max=Decimal('950000'))) == 'above'
    assert rules.salary_vs_range(dict(request, salary=Decimal('700000'))) == 'inside'
    assert rules.salary_vs_range({'salary': 1}) is None


def test_position_defaults_fill_request():
    position = {'staff_type': 'linear', 'salary': Decimal('1'), 'probation': False, 'portrait': {'experience': 'x'},
                'motivation': '', 'selection': {}}
    defaults = rules.position_defaults(position)
    assert defaults == {'staff_type': 'linear', 'salary': Decimal('1'), 'probation': False,
                        'portrait': {'experience': 'x'}}


def test_monthly_numbers_structure():
    numbers = rules.monthly_numbers([{'kind': 'growth', 'fte': 2}, {'kind': 'carry', 'fte': Decimal('1')},
                                     {'kind': 'replacement', 'fte': 1}], fact=3)
    assert numbers == {'plan': 4, 'structure': {'growth': 2, 'replacement': 1, 'carry': 1}, 'fact': 3, 'remainder': 1}
    assert rules.monthly_overdue({'due_date': date(2026, 12, 1), 'status': 'open'}, date(2026, 12, 2))
    assert not rules.monthly_overdue({'due_date': date(2026, 12, 1), 'status': 'paused'}, date(2026, 12, 2))


# ─── Права ───────────────────────────────────────────────────────────────────

SUPER = {'user_id': 1, 'role': 'super_admin', 'status': 'working'}
HR = {'user_id': 3, 'role': 'hr_manager', 'status': 'working', 'department_code': 'hr'}
HEAD = {'user_id': 30, 'role': 'admin', 'status': 'working', 'headed_ids': [367], 'headed_codes': ['op']}
REC = {'user_id': 10, 'role': 'operator', 'status': 'working', 'grant': 'staff'}
FIRED_HR = dict(HR, status='fired')


@pytest.fixture
def no_pilot(monkeypatch):
    monkeypatch.setattr(access, 'PILOT', False)


def test_pilot_opens_requests_only_to_super_and_hr(monkeypatch):
    # Пилот снят 10.12.2026 (вкладка открыта главам отделов); вернуть его — HR_PROCESS_PILOT=on.
    assert access.PILOT is False
    monkeypatch.setattr(access, 'PILOT', True)
    assert access.can_see_requests(SUPER) and access.can_see_requests(HR)
    assert not access.can_see_requests(HEAD) and not access.can_see_requests(REC)
    assert not access.can_see_requests(FIRED_HR)


def test_roles_after_pilot(no_pilot):
    draft = {'status': 'draft', 'reason': 'growth', 'created_by': 30, 'department_id': 367}
    assert access.can_create_for(HEAD, 367) and not access.can_create_for(HEAD, 1933)
    assert access.can_create_for(SUPER, 1933) and not access.can_create(HR)
    assert access.allowed_actions(HEAD, draft) == ['edit', 'submit', 'cancel']
    assert access.allowed_actions(REC, draft) == []
    approval = dict(draft, status='approval', approval_step='department')
    assert access.allowed_actions(HEAD, approval) == []
    assert access.allowed_actions(SUPER, approval, approver_id=1) == ['approve', 'return', 'reject', 'cancel']
    monitoring = dict(approval, approval_step='monitoring')
    assert access.allowed_actions(HR, monitoring) == ['monitoring', 'assign_monitoring', 'cancel']
    assert not access.can_view(REC, approval) and access.can_view(REC, dict(draft, status='approved'))
    assert access.creatable_department_ids(HEAD, [367, 1933]) == [367]
    assert access.creatable_department_ids(SUPER, [367, 1933]) == [367, 1933]


def test_monitoring_waits_for_responsible_hr_not_super_admin(no_pilot):
    monitoring = {'status': 'approval', 'approval_step': 'monitoring', 'reason': 'growth', 'monitoring_hr_id': 3}
    other_hr = dict(HR, user_id=4)
    assert access.waits_for(HR, monitoring)                       # ответственный HR
    assert not access.waits_for(other_hr, monitoring)             # другой кадровик может, но его не ждут
    assert access.allowed_actions(other_hr, monitoring) == ['monitoring', 'assign_monitoring', 'cancel']
    assert not access.waits_for(SUPER, monitoring)                # суперадмину — не в «Ждут вас»
    assert 'monitoring' in access.allowed_actions(SUPER, monitoring)
    unassigned = dict(monitoring, monitoring_hr_id=None)
    assert access.waits_for(other_hr, unassigned) and not access.waits_for(SUPER, unassigned)
    approval = dict(monitoring, approval_step='department')
    assert access.waits_for(SUPER, approval, approver_id=1) and not access.waits_for(SUPER, approval, approver_id=2)


def test_plan_moves(no_pilot):
    plan = {'status': 'open', 'recruiter_id': 10}
    assert access.can_move_plan(REC, plan, 'selection') and not access.can_move_plan(REC, plan, 'paused')
    assert access.can_move_plan(HR, plan, 'paused') and access.can_move_plan(HR, plan, 'cancelled')
    assert not access.can_move_plan(HR, dict(plan, status='offer'), 'paused')
    assert access.can_move_plan(HR, dict(plan, status='paused'), 'open')
    assert not access.can_move_plan(HEAD, plan, 'selection')


def test_returned_draft_waits_for_author_side_only(no_pilot):
    request = {'status': 'draft', 'created_by': 30, 'manager_id': 30, 'department_id': 367,
               'returned_at': datetime(2026, 12, 3, 10, 0)}
    assert access.waits_for(HEAD, request) and not access.waits_for(HR, request)
    assert not access.waits_for(HEAD, dict(request, returned_at=None))


def test_observers_and_participants_see_request(no_pilot):
    plain = {'user_id': 60, 'role': 'operator', 'status': 'working'}
    request = {'status': 'draft', 'created_by': 30, 'department_id': 367, 'observer_ids': [], 'participant_ids': []}
    assert not access.can_view(plain, request)
    assert access.can_view(plain, dict(request, observer_ids=[60]))
    assert access.can_view(plain, dict(request, participant_ids=[60]))
    assert access.can_view(plain, request, approver_ids=[60])
    # Уволенный не видит и свою заявку.
    assert not access.can_view(dict(plain, status='fired'), dict(request, participant_ids=[60]))


def test_fact_closes_requests_by_plan_date():
    assert rules.allocate_fact([(1, 1), (2, 2)], 2) == {1: 1, 2: 1}
    assert rules.allocate_fact([(1, 1), (2, 2)], 0) == {1: 0, 2: 0}
    assert rules.allocate_fact([(1, 1), (2, 2)], 5) == {1: 1, 2: 2}
    assert rules.allocate_fact([], 3) == {}


def test_event_labels_cover_kinds_written_by_service():
    import inspect
    from hr_process import service
    source = inspect.getsource(service)
    import re
    kinds = set(re.findall(r"add_event\(cursor, [^,]+, '([a-z_]+)'", source))
    kinds |= set(re.findall(r"'(monthly_created)' if created else '(monthly_added)'", source)[0]) if re.findall(
        r"'(monthly_created)' if created else '(monthly_added)'", source) else set()
    assert kinds and kinds <= set(rules.EVENT_LABELS), kinds - set(rules.EVENT_LABELS)


def test_now_is_naive_almaty():
    from hr_process import service
    moment = service._now_almaty()
    assert isinstance(moment, datetime) and moment.tzinfo is None
