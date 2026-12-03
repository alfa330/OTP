# -*- coding: utf-8 -*-
"""SLA заявки в IT (IC-4, ТЗ §4) без базы: it_tickets/sla.stage_states — тот же счёт, что у доски
(src/components/tasks/helpdeskSla.js, tests/helpdesk_sla.test.mjs — те же числа). По нему же
сторож уведомлений решает «75 % срока» и «просрочено».
"""
from datetime import datetime

from it_tickets import sla


def at(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute)


HIGH = {'level': 'High', 'opened_at': at(3, 10), 'response_due': at(3, 10, 15), 'restore_due': at(3, 12),
        'solve_due': at(3, 18), 'taken_at': None, 'restored_at': None, 'resolved_at': None, 'paused_at': None}


def states(row, now):
    return [(s['key'], s['state'], s['left']) for s in sla.stage_states(row, now)]


def test_running_warn_overdue_match_the_board():
    assert states(HIGH, at(3, 10, 5)) == [('response', 'running', 10), ('restore', 'running', 115),
                                          ('solve', 'running', 475)]
    assert states(HIGH, at(3, 10, 9))[0] == ('response', 'running', 6), '40 % — ещё не жёлтый'
    assert states(HIGH, at(3, 10, 12))[0] == ('response', 'warn', 3)
    assert states(HIGH, at(3, 10, 20))[0] == ('response', 'overdue', -5)


def test_done_late_and_restore_counted_by_solving():
    taken = dict(HIGH, taken_at=at(3, 10, 30))
    assert states(taken, at(3, 11))[0] == ('response', 'late', None)
    solved = dict(taken, resolved_at=at(3, 11, 30))
    assert [s for _, s, _ in states(solved, at(3, 12))] == ['late', 'done', 'done']
    assert sla.current_stage(sla.stage_states(solved, at(3, 12))) is None


def test_pause_freezes_the_clock():
    paused = dict(HIGH, taken_at=at(3, 10, 5), paused_at=at(3, 11))
    result = sla.stage_states(paused, at(3, 17))
    assert [(s['state'], s['left']) for s in result] == [('done', None), ('paused', 60), ('paused', 420)]
    assert sla.current_stage(result)['key'] == 'restore'


def test_medium_has_no_restore_and_counts_work_hours():
    medium = sla.plan_row('Medium', at(3, 20), at(4, 10), at(4, 12), at(4, 20))
    assert medium['restore_due'] is None, 'у Medium срока восстановления нет'
    row = dict(HIGH, **medium)
    assert [s['key'] for s in sla.stage_states(row, at(3, 20, 30))] == ['response', 'solve']
    assert sla.stage_states(row, at(3, 20, 30))[0]['left'] == 90, '20:30–21:00 и 9:00–10:00'


def test_pause_reasons_and_update_rhythm_from_the_tz():
    assert set(sla.PAUSE_REASONS) == {'user', 'supplier', 'approval'}
    assert sla.UPDATE_EVERY_MINUTES == {'Disaster': 30, 'High': 60}
