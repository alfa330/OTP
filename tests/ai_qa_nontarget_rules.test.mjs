// Вкладка «Маркетинг» (IC-365): правила фронта и ссылки на разбор.
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    addDays, barSegments, fmtClock, fmtDuration, fmtMinutes, matchesFilter, reactionOverdue, reasonShort, redCount,
    URGENT_VERDICTS, VERDICT_ORDER, weekOf, weekTitle,
} from '../src/components/call_qa/nontarget/ntRules.js';
import { buildNtLink, readNtLink, stripAiQaParams } from '../src/components/call_qa/evalLink.js';

test('оба красных — один сегмент полосы, порядок — приоритет', () => {
    const parts = barSegments({ wrong_nontarget: 2, no_contact: 1, confirmed: 5 });
    assert.deepEqual(parts.map((p) => [p.key, p.count]),
        [['red', 3], ['orange', 0], ['yellow', 0], ['green', 5], ['gray', 0]]);
    assert.equal(redCount({ wrong_nontarget: 2, no_contact: 1 }), 3);
    assert.deepEqual(URGENT_VERDICTS, ['wrong_nontarget', 'no_contact']);
    assert.equal(VERDICT_ORDER.length, 6);
});

test('неделя — с понедельника по воскресенье', () => {
    assert.deepEqual(weekOf('2026-12-13'), { from: '2026-12-07', to: '2026-12-13' });
    assert.deepEqual(weekOf('2026-12-14'), { from: '2026-12-14', to: '2026-12-20' });
    assert.deepEqual(weekOf('2027-01-01'), { from: '2026-12-28', to: '2027-01-03' });
    assert.equal(weekTitle({ from: '2026-12-07', to: '2026-12-13' }), '7–13 декабря');
    assert.equal(weekTitle({ from: '2026-12-28', to: '2027-01-03' }), '28 декабря – 3 января');
    assert.equal(addDays('2026-12-31', 1), '2027-01-01');
});

test('фильтр списка дня', () => {
    const red = { verdict: 'no_contact', state: 'done' };
    const pending = { verdict: null, state: 'waiting' };
    assert.ok(matchesFilter(red, 'red'));
    assert.ok(!matchesFilter(red, 'confirmed'));
    assert.ok(matchesFilter(pending, 'pending'));
    assert.ok(matchesFilter(pending, 'all'));
});

test('реакция просрочена только у 🔴 без реакции после срока следующего дня', () => {
    const row = { verdict: 'wrong_nontarget', reaction: null };
    assert.ok(!reactionOverdue(row, '2099-12-13', '14:00', new Date(2099, 11, 14, 13, 59)));
    assert.ok(reactionOverdue(row, '2099-12-13', '14:00', new Date(2099, 11, 14, 14, 1)));
    assert.ok(!reactionOverdue({ ...row, reaction: 'returned' }, '2099-12-13', '14:00', new Date(2099, 11, 15)));
    assert.ok(!reactionOverdue({ verdict: 'confirmed' }, '2099-12-13', '14:00', new Date(2099, 11, 15)));
});

test('форматы', () => {
    assert.equal(fmtDuration(95), '1 мин 35 с');
    assert.equal(fmtDuration(8), '8 с');
    assert.equal(fmtMinutes(125), '2 ч 5 мин');
    assert.equal(fmtMinutes(null), '—');
    assert.equal(fmtClock(61000), '01:01');
    assert.equal(reasonShort('Нецелевой: Нет авто'), 'Нет авто');
    assert.equal(reasonShort('Не прошёл барьер 4 звонков'), 'Не прошёл барьер 4 звонков');
});

test('ссылка на разбор: читается, собирается и снимается при уходе из раздела', () => {
    const lead = 'aaaaaaaa-0000-4000-8000-000000000001';
    assert.deepEqual(readNtLink(`?view=ai_qa&nt=${lead}`), { lead, day: null });
    assert.deepEqual(readNtLink('?view=ai_qa&nt_day=2026-12-13'), { lead: null, day: '2026-12-13' });
    assert.equal(readNtLink(`?view=tasks&nt=${lead}`), null);
    assert.equal(readNtLink('?view=ai_qa&nt=<script>'), null);
    const link = buildNtLink(lead, 'https://icorehub.kz/?view=tasks&task_id=5#x');
    assert.equal(link, `https://icorehub.kz/?view=ai_qa&nt=${lead}`);
    const url = new URL(`https://icorehub.kz/?view=ai_qa&nt=${lead}&nt_day=2026-12-13&eval=call-5`);
    assert.equal(stripAiQaParams(url).search, '?view=ai_qa');
});
