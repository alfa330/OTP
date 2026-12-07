// «Нелинейные вакансии» (владелец 07.12.2026): логика экрана — nonlinearMeta.js и порядок вкладок раздела.
import test from 'node:test';
import assert from 'node:assert/strict';

import { hiringTabs } from '../src/components/hiring/hiringMeta.js';
import {
    NL_RESUME_PARAM, NL_VACANCY_PARAM, actionLabel, awaitsDecision, candidateBody, candidateState, deadline, funnelSummary,
    hhOptions, idFromSearch, linkLabel, menuActions, percentText, probationEnd, reachedStage, resumeFileOk, resumeLink,
    rowButtons, safeHref, statusTone, tileCount, vacancyBody, vacancyDraft, vacancyLink,
} from '../src/components/hiring/nonlinearMeta.js';

const ddmm = (iso) => String(iso).slice(0, 10).split('-').reverse().slice(0, 2).join('.');

test('вкладка — только тем, кому её открыли; без ролей воронки — одна она', () => {
    assert.deepEqual(hiringTabs({ nonlinear: true }), ['nonlinear']);
    assert.deepEqual(hiringTabs({ nonlinear: true, requests: true }), ['requests', 'nonlinear']);
    assert.deepEqual(hiringTabs({ recruiter: true, lead: true, manage: true, nonlinear: true }),
        ['desk', 'board', 'nonlinear', 'chats', 'base', 'reports', 'settings']);
    // Рекрутер без выдачи вкладку не видит; сервер без вкладки (caps.nonlinear нет) — прежний набор.
    assert.deepEqual(hiringTabs({ recruiter: true, take: true }), ['desk', 'board', 'chats', 'base', 'reports']);
    assert.deepEqual(hiringTabs({ requests: true }), ['requests']);
});

test('ссылки iCORE на вакансию и резюме разбираются обратно', () => {
    const link = vacancyLink('https://icorehub.kz/', 12);
    assert.equal(link, `https://icorehub.kz/?view=hiring&${NL_VACANCY_PARAM}=12`);
    assert.equal(idFromSearch(new URL(link).search, NL_VACANCY_PARAM), 12);
    assert.equal(idFromSearch(new URL(resumeLink('https://icorehub.kz', 7)).search, NL_RESUME_PARAM), 7);
    assert.equal(idFromSearch('?nl_vacancy=abc', NL_VACANCY_PARAM), null);
    assert.equal(idFromSearch('?nl_vacancy=1e3', NL_VACANCY_PARAM), null);
    assert.equal(safeHref('javascript:alert(1)'), null);
    assert.equal(safeHref(' https://hh.kz/resume/a '), 'https://hh.kz/resume/a');
});

test('строка вакансии: сводка воронки, срок, цвет статуса', () => {
    const funnel = [['new', 35], ['phone', 15], ['hr', 15], ['recommended', 3], ['offer', 1], ['hired', 1]]
        .map(([code, count]) => ({ code, count }));
    assert.equal(funnelSummary(funnel), '35 резюме · 1 вышел');
    assert.equal(funnelSummary(funnel.map((row) => ({ ...row, count: row.code === 'hired' ? 0 : row.count }))), '35 резюме · 1 предложение');
    assert.equal(funnelSummary([{ code: 'new', count: 4 }, { code: 'phone', count: 2 }]), '4 резюме · 2 звонка');
    assert.equal(funnelSummary([]), '0 резюме');
    assert.deepEqual(deadline({ plan_days: 30, numbers: { days_in_work: 38, overdue: true } }), { text: '38 из 30 дн.', over: true });
    assert.equal(percentText(30 / 38), '79 %');
    assert.equal(percentText(null), '—');
    assert.equal(statusTone({ status: 'closed', numbers: { accepted: [] } }), 'slate');
    assert.equal(statusTone({ status: 'closed', numbers: { accepted: [{ id: 1 }] } }), 'green');
    assert.equal(statusTone({ status: 'paused' }), 'amber');
    assert.equal(tileCount({ all: 5, in_work: 3 }, ''), 5);
    assert.equal(tileCount({ all: 5, in_work: 3 }, 'in_work'), 3);
});

test('кнопки кандидата: главное — в строке, отказ и шаг назад — в меню', () => {
    const fresh = { actions: ['advance', 'reject'], next_label: 'Был телефонный разговор' };
    assert.deepEqual(rowButtons(fresh), ['advance']);
    assert.deepEqual(menuActions(fresh), ['reject']);
    assert.equal(actionLabel(fresh, 'advance'), 'Был телефонный разговор');
    const offer = { actions: ['offer_accepted', 'offer_declined', 'back', 'reject'] };
    assert.deepEqual(rowButtons(offer), ['offer_accepted', 'offer_declined']);
    assert.deepEqual(menuActions(offer), ['back', 'reject']);
    const hired = { actions: ['probation_passed', 'probation_failed', 'back'] };
    assert.deepEqual(rowButtons(hired), ['probation_passed', 'probation_failed']);
    // «Вернуть в работу» — только в меню: два десятка одинаковых кнопок у отказов — шум.
    assert.deepEqual(rowButtons({ actions: ['restore'] }), []);
    assert.deepEqual(menuActions({ actions: ['restore'] }), ['restore']);
});

test('решение, которого ждут, видно в строке всегда; обычный шаг — по наведению', () => {
    assert.equal(awaitsDecision({ stage: 'offer' }, '2026-12-07'), true);
    assert.equal(awaitsDecision({ stage: 'offer', offer_answer: 'accepted' }, '2026-12-07'), false);
    assert.equal(awaitsDecision({ stage: 'offer', rejected_at: 'x' }, '2026-12-07'), false);
    assert.equal(awaitsDecision({ stage: 'hired', probation_end: '2026-12-07' }, '2026-12-07'), true);
    assert.equal(awaitsDecision({ stage: 'hired', probation_end: '2027-02-23' }, '2026-12-07'), false);
    assert.equal(awaitsDecision({ stage: 'hired', probation_end: '2026-12-01', probation_result: 'passed' }, '2026-12-07'), false);
    assert.equal(awaitsDecision({ stage: 'hr' }, '2026-12-07'), false);
    assert.equal(linkLabel('https://www.linkedin.com/in/ivan?trk=x'), 'linkedin.com/in/ivan');
    assert.equal(linkLabel(`https://drive.test/${'a'.repeat(80)}`).length, 48);
});

test('где кандидат сейчас — словом', () => {
    assert.deepEqual(candidateState({ rejected_at: 'x', reject_label: 'Мы отказали · Не подходит по опыту' }, ddmm),
        { text: 'Мы отказали · Не подходит по опыту', tone: 'rose' });
    assert.equal(candidateState({ stage: 'offer' }, ddmm).text, 'Ждём ответа на предложение');
    assert.equal(candidateState({ stage: 'offer', offer_answer: 'accepted' }, ddmm).tone, 'green');
    assert.equal(candidateState({ stage: 'hired', start_date: '2026-11-23', probation_end: '2027-02-23' }, ddmm).text,
        'Вышел 23.11 · ИС до 23.02');
    assert.equal(candidateState({ stage: 'new', stage_label: 'Резюме получено' }, ddmm).tone, 'blue');
    assert.equal(candidateState({ stage: 'new', stage_label: 'Резюме получено', seen_at: 'x' }, ddmm).tone, 'slate');
    assert.equal(reachedStage({ hr_at: 'x' }, 'hr'), true);
    assert.equal(reachedStage({ hr_at: null }, 'hr'), false);
    assert.equal(reachedStage({}, ''), true);
});

test('конец испытательного срока — как на сервере', () => {
    assert.equal(probationEnd('2026-11-23', 3), '2027-02-23');
    assert.equal(probationEnd('2026-11-30', 3), '2027-02-28');
    assert.equal(probationEnd('2027-11-30', 3), '2028-02-29');
    assert.equal(probationEnd('2026-12-31', 2), '2027-02-28');
    assert.equal(probationEnd('', 3), '');
    assert.equal(probationEnd('2026-11-23', 0), '');
});

test('форма вакансии: пустое — null, поля замены — только у замены', () => {
    const draft = { ...vacancyDraft(null, { plan_days: 45, probation_months: 3, companies: [{ id: 4, name: 'Igroup' }] }, '2026-12-07'),
        title: ' Юрист ', replaced_name: 'Петров', left_at: '2026-11-01' };
    assert.equal(draft.company_id, '4');
    assert.equal(draft.plan_days, '45');
    const body = vacancyBody(draft);
    assert.equal(body.title, 'Юрист');
    assert.equal(body.city, null);
    assert.equal(body.opened_at, '2026-12-07');
    assert.equal('replaced_name' in body, false);
    const replacement = vacancyBody({ ...draft, kind: 'replacement', replaced_user_id: 51 });
    assert.equal(replacement.replaced_user_id, 51);
    assert.equal(replacement.replaced_name, null);       // выбран сотрудник — ФИО словами не уходит
    assert.equal(replacement.left_at, '2026-11-01');
    assert.equal(vacancyBody({ ...draft, ceo_approved: 'no' }).ceo_approved, false);
    assert.equal(vacancyBody({ ...draft, ceo_approved: '' }).ceo_approved, null);
});

test('вакансии hh: закреплённая за другой — недоступна', () => {
    const options = hhOptions([{ id: '501', name: 'Юрист', area: 'Алматы', responses: 12, linked: { id: 2, title: 'Юрист компании' } },
        { id: '502', name: 'SMM', linked: null }], 9);
    assert.equal(options[0].disabled, true);
    assert.equal(options[0].meta, 'уже у «Юрист компании»');
    assert.equal(options[1].disabled, false);
    assert.equal(hhOptions([{ id: '501', name: 'Юрист', linked: { id: 9, title: 'Своя' } }], 9)[0].disabled, false);
});

test('форма резюме: источник «Другое» — со своим словом; у отклика hh источник и ссылка не уходят', () => {
    const body = candidateBody({ full_name: ' Иван ', source: 'other', source_note: 'Ярмарка', resume_url: '', phone: '' });
    assert.deepEqual([body.full_name, body.source, body.source_note, body.resume_url, body.phone], ['Иван', 'other', 'Ярмарка', null, null]);
    assert.equal(candidateBody({ full_name: 'И', source: 'linkedin', source_note: 'x' }).source_note, null);
    const hh = candidateBody({ full_name: 'И', source: 'hh', resume_url: 'https://hh.kz/resume/a' }, { fromHh: true });
    assert.equal('source' in hh, false);
    assert.equal('resume_url' in hh, false);
    assert.equal(resumeFileOk({ name: 'cv.PDF', size: 10 }, 100), '');
    assert.match(resumeFileOk({ name: 'cv.exe', size: 10 }, 100), /PDF/);
    assert.match(resumeFileOk({ name: 'cv.pdf', size: 200 }, 100), /больше/);
});
