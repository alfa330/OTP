// Вкладка «Заявки» воронки найма (HR-процесс, очередь 1): подписи, поля и помощники — requestsMeta.js.
// Правила — на сервере (hr_process/rules.py); здесь — что экран показывает то же самое заранее и что тело запроса
// не теряет данные формы.
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    CLOSURE_VARIANTS, EMPTY_FORM, PORTRAIT_FIELDS, applyPosition, changedFieldsText, dayText, employeeSearchReady, eventNote,
    CHECKLIST_EVENTS, EXECUTOR_KINDS, INITIATORS, SUBTASK_KINDS, contractOptions, executorText, filledPortraitCount, fteText,
    formFromCard, hireOffsetText, moneyInput, offsetText, parseOffset, subtaskMeta,
    monthName, money, portraitFields, portraitGroups, positionsFor, rangeText, requestBody, statusText, tabOfField, tabsWithProblems,
    trackSteps,
} from '../src/components/hiring/requestsMeta.js';
import { hiringTabs } from '../src/components/hiring/hiringMeta.js';

test('portrait fields follow staff type like hr_process/rules.py', () => {
    assert.deepEqual(portraitFields('linear').map((f) => f.key),
        ['experience', 'skills_hard', 'skills_soft', 'languages', 'schedule_requirements', 'special', 'stop_factors']);
    const nonlinear = portraitFields('nonlinear');
    assert.deepEqual(nonlinear.filter((f) => f.required.includes('nonlinear')).map((f) => f.key),
        ['goal', 'experience', 'skills_hard', 'skills_soft', 'stop_factors']);
    assert.equal(PORTRAIT_FIELDS.length, 13);
    // Тип ещё не выбран — показываем линейный набор (самый частый, массовый найм).
    assert.deepEqual(portraitFields(null), portraitFields('linear'));
});

test('changing the position replaces everything the previous one filled in', () => {
    const first = applyPosition({ ...EMPTY_FORM, city: 'Алматы' }, {
        staff_type: 'nonlinear', salary: 900000, motivation: 'Бонус', probation: true, probation_days: 90,
        portrait: { goal: 'Платежи' }, selection: { test_task: true },
    });
    assert.equal(first.salary, '900000');
    const next = applyPosition(first, {
        staff_type: 'linear', salary: 300000, schedule: '', probation: false, portrait: { experience: 'полгода' },
    });
    assert.equal(next.staff_type, 'linear');
    assert.equal(next.salary, '300000');
    assert.equal(next.motivation, '');                    // у новой должности мотивации нет — поле пустеет
    assert.equal(next.probation, false);
    assert.equal(next.probation_days, '');
    assert.deepEqual(next.portrait, { experience: 'полгода' });
    assert.deepEqual(next.selection, {});
    assert.equal(next.city, 'Алматы');                    // поля вне должности не трогаются
    assert.equal(applyPosition(first, null), first);
});

test('money input keeps digits and thousand spaces only', () => {
    assert.equal(moneyInput('300,000'), '300000');
    assert.equal(moneyInput('280 000 тг'), '280 000 ');
    assert.equal(moneyInput('1.5'), '15');
});

test('request body: numbers, nulls and conditional fields', () => {
    const body = requestBody({
        ...EMPTY_FORM, department_id: '367', vacancy_id: '5', company_id: '1', fte_count: '3', salary: '300 000',
        salary_min: '', probation: false, probation_days: '30', individual_conditions: true,
        portrait: { experience: 'полгода', goal: '   ' }, selection: { training: true, training_days: '', test_task: false },
    });
    assert.equal(body.department_id, 367);
    assert.equal(body.vacancy_id, 5);
    assert.equal(body.fte_count, 3);
    assert.equal(body.salary, 300000);
    assert.equal(body.salary_min, null);
    assert.equal(body.probation_days, null);          // ИС «Нет» — срок не отправляем
    assert.deepEqual(body.portrait, { experience: 'полгода' });
    assert.deepEqual(body.selection, { training: true, test_task: false });
    assert.equal(requestBody({ ...EMPTY_FORM, individual_conditions: true, salary: '' }).salary, null);
});

test('card to form keeps numbers as text for inputs and copies nested objects', () => {
    const card = { id: 7, salary: 300000, probation_days: 30, portrait: { experience: 'x' }, selection: { training: true }, observer_ids: [2] };
    const form = formFromCard(card);
    assert.equal(form.salary, '300000');
    assert.equal(form.probation_days, '30');
    form.portrait.experience = 'y';
    assert.equal(card.portrait.experience, 'x');
});

test('problems map to form tabs', () => {
    assert.equal(tabOfField('portrait.goal'), 'portrait');
    assert.equal(tabOfField('portrait'), 'portrait');
    assert.equal(tabOfField('selection.training_days'), 'selection');
    assert.equal(tabOfField('work_address'), 'conditions');
    assert.equal(tabOfField('city'), 'vacancy');
    assert.deepEqual([...tabsWithProblems({ city: 'x', salary: 'y', 'selection.training_days': 'z' })].sort(),
        ['conditions', 'selection', 'vacancy']);
});

test('positions of a department are its own and the shared ones', () => {
    const positions = [{ id: 1, department_id: 367 }, { id: 2, department_id: 1933 }, { id: 3, department_id: null }];
    assert.deepEqual(positionsFor(positions, 367).map((p) => p.id), [1, 3]);
    assert.deepEqual(positionsFor(positions, null).map((p) => p.id), [1, 2, 3]);
});

test('status, track and formatting', () => {
    assert.equal(statusText({ status: 'approval', approval_step: 'monitoring' }), 'Мониторинг ЗП');
    assert.equal(statusText({ status: 'in_work' }), 'В работе');
    // Полоса шагов «Основных средств» подписывает свои коды («closed» → «Закрыт»): у заявки — свои ключи.
    assert.deepEqual(trackSteps([{ code: 'closed', label: 'Закрыта', state: 'todo' }]),
        [{ code: 'hrp-closed', label: 'Закрыта', state: 'todo' }]);
    assert.equal(money(300000), `${(300000).toLocaleString('ru-RU').replace(/,/g, ' ')} ₸`);
    assert.equal(rangeText(null, ''), '');
    assert.match(rangeText(600000, null), /^от /);
    assert.equal(fteText(2), '2');
    assert.equal(fteText('1.5'), '1,5');
    assert.equal(monthName('2026-12-01'), 'декабрь 2026');
    assert.equal(dayText('2026-12-17'), '17.12.2026');
    assert.equal(changedFieldsText({ changes: [{ field: 'salary' }, { field: 'portrait' }] }), 'Оклад, Портрет');
});

test('portrait templates: grouped by department, shared positions last, search by position or department', () => {
    const items = [
        { id: 1, name: 'Курьер', department_id: null, portrait: {} },
        { id: 2, name: 'Оператор', department_id: 5, department_name: 'СЗоВ', portrait: { experience: 'x', special: '  ' } },
        { id: 3, name: 'Менеджер', department_id: 4, department_name: 'Отдел продаж', portrait: {} },
    ];
    assert.deepEqual(portraitGroups(items).map((group) => group.title), ['Отдел продаж', 'СЗоВ', 'Общие должности']);
    assert.deepEqual(portraitGroups(items, 'сзов').map((group) => group.items.map((item) => item.id)), [[2]]);
    assert.deepEqual(portraitGroups(items, 'КУРЬ')[0].items.map((item) => item.id), [1]);
    assert.deepEqual(portraitGroups(items, 'нет такой'), []);
    // Пробелы — не заполненное поле: «Пустой» в списке, пока портрет не написан.
    assert.equal(filledPortraitCount(items[1].portrait), 1);
    assert.equal(filledPortraitCount(null), 0);
});

test('journal notes: who took over the salary monitoring and since when approval waits', () => {
    assert.equal(eventNote({ kind: 'monitoring_assigned', payload: { from_name: 'Кадровик К.', to_name: 'Глава К.' } }), 'Кадровик К. → Глава К.');
    assert.equal(eventNote({ kind: 'monitoring_assigned', payload: { to_name: 'Глава К.' } }), 'Глава К.');
    assert.equal(eventNote({ kind: 'approval_overdue', payload: { since: '2026-12-01T12:00:00' } }), 'Ждёт решения с 01.12.2026');
    assert.equal(eventNote({ kind: 'request_saved', payload: { changes: [] } }), '');
    assert.equal(eventNote(null), '');
});

test('closing an FTE without a new candidate: variants, search threshold and journal note', () => {
    // Тот же список, что hr_process/rules.py CLOSURE_LABELS.
    assert.deepEqual(CLOSURE_VARIANTS.map((item) => item.value), ['internal', 'former']);
    assert.equal(employeeSearchReady('и'), false);
    assert.equal(employeeSearchReady(' и в '), true);
    assert.equal(employeeSearchReady('Ив'), true);
    assert.equal(eventNote({ kind: 'internal_closed', payload: { employee_name: 'Иванова А.', variant: 'former' } }),
        'Иванова А. · бывший сотрудник');
    assert.equal(eventNote({ kind: 'internal_undone', payload: { employee_name: 'Иванова А.', variant: 'internal' } }),
        'Иванова А. · внутренний ресурс');
});

test('monthly task subtasks: kinds like hr_process/rules.py and one line under the title', () => {
    assert.deepEqual(SUBTASK_KINDS.map((item) => item.value), ['search', 'interview', 'offer', 'other']);
    assert.equal(SUBTASK_KINDS[0].label, 'Поиск кандидатов');
    assert.equal(subtaskMeta({ status: 'open', assignee_name: 'Жумабаева А.', due_date: '2026-12-17' }), 'Жумабаева А. · до 17.12');
    assert.equal(subtaskMeta({ status: 'done', done_by_name: 'Ким В.' }), 'Выполнено · Ким В.');
    assert.equal(subtaskMeta({ status: 'cancelled' }), 'Отменена');
    assert.equal(subtaskMeta(null), '');
});

test('HR directories: lists like hr_process/rules.py, offsets in words, active contract types only', () => {
    assert.deepEqual(CHECKLIST_EVENTS.map((item) => item.value), ['hire', 'dismissal', 'change']);
    assert.deepEqual(EXECUTOR_KINDS.map((item) => item.value), ['department', 'manager', 'contract_owner', 'hr']);
    assert.deepEqual(INITIATORS.map((item) => item.value), ['employee', 'company']);
    assert.equal(offsetText(-2), 'за 2 дн. до');
    assert.equal(offsetText('0'), 'в день события');
    assert.equal(offsetText(1), 'через 1 дн. после');
    assert.equal(hireOffsetText(-1), 'за 1 дн. до выхода');
    assert.equal(hireOffsetText(0), 'в день выхода');
    // Срок в днях из поля: типографский минус и обычный, пусто — ноль; иное — null (ошибка у поля, не тихий ноль).
    assert.equal(parseOffset('−2'), -2);
    assert.equal(parseOffset(' -1 '), -1);
    assert.equal(parseOffset('3'), 3);
    assert.equal(parseOffset(''), 0);
    assert.equal(parseOffset('-'), 0);
    assert.equal(parseOffset(undefined), 0);
    assert.equal(parseOffset(5), 5);
    assert.equal(parseOffset('+2'), 2);
    for (const bad of ['2.5', '1-', '--1', 'abc', '1000', '+-1']) assert.equal(parseOffset(bad), null, bad);
    assert.equal(executorText({ executor: 'department', department_name: 'IT' }), 'IT');
    assert.equal(executorText({ executor: 'department', executor_label: 'Бухгалтерия' }), 'Бухгалтерия');
    assert.equal(executorText({ executor: 'manager' }), 'Руководитель сотрудника');
    const types = [{ code: 'of', short: 'ТД', is_active: true }, { code: 'gph', short: 'ГПХ', is_active: false }];
    assert.deepEqual(contractOptions(types).map((item) => item.value), ['of']);
    // Выключенный тип у старой карточки не пропадает из выбора.
    assert.deepEqual(contractOptions(types, 'gph').map((item) => item.value), ['of', 'gph']);
});

test('requests tab sits before the board, and request-only people see just it', () => {
    assert.deepEqual(hiringTabs({ lead: true, manage: true, requests: true }),
        ['requests', 'board', 'chats', 'base', 'reports', 'settings']);
    assert.deepEqual(hiringTabs({ recruiter: true, requests: true }), ['desk', 'requests', 'board', 'chats', 'base', 'reports']);
    assert.deepEqual(hiringTabs({ requests: true }), ['requests']);
    assert.deepEqual(hiringTabs({ requests: true, dept_head: true }), ['requests', 'board', 'reports']);
    assert.deepEqual(hiringTabs(), ['board']);
});
