// «Кому звонить сейчас» (владелец, 10.12.2026: «Надо в отображении визуально отображать такие моменты. Исправь во всех
// разделах которые занимаются обзвоном этот момент»): чистая логика экрана (src/components/dial_list/queueState.js) и
// проводка — карточка и точки у файла в «Базе водителей» (общая панель Удаленного КЦ, Тез КЦ и Обзвона СЗоК), строка
// шапки раздела и вкладка «Операторы».
//
// Запуск: node --test tests/dial_list_queue_state.test.mjs

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import {
    QUEUE_PARTS, fromText, queueEmptyText, queueHeadline, queueHint, queueOf, queueParts, queueReason,
    queueSubtitleNote,
} from '../src/components/dial_list/queueState.js';

const read = (path) => readFileSync(new URL(`../${path}`, import.meta.url), 'utf8');

// Вечер 10.12.2026, как в жалобе: ноябрьская база Тез КЦ ждёт третьего звонка.
const NOW = new Date(2026, 11, 10, 19, 21);
const at = (h, m, day = 10) => new Date(2026, 11, day, h, m).toISOString();
const TEZ_EVENING = {
    now: 0, in_lists: 18, waiting: 461, callbacks: 7, checking: 0, paused: 0,
    waiting_from: at(19, 35), callbacks_from: at(14, 7, 12),
};

test('queue сервера: числа без мусора, время датами, всего — сумма частей; нет queue — null', () => {
    const q = queueOf({ ...TEZ_EVENING, paused: -3, checking: 'x' });
    assert.deepEqual(QUEUE_PARTS.map((p) => q[p.key]), [0, 18, 461, 7, 0, 0]);
    assert.equal(q.total, 486);
    assert.ok(q.waiting_from instanceof Date && q.callbacks_from instanceof Date);
    for (const missing of [undefined, null, 'queue', 5]) assert.equal(queueOf(missing), null);
    assert.equal(queueOf({}).total, 0);
});

test('время «с какого момента»: сегодня, завтра, другой день; прошло или нет — пусто', () => {
    assert.equal(fromText(at(19, 35), NOW), 'с 19:35');
    assert.equal(fromText(at(9, 5, 11), NOW), 'завтра с 09:05');
    assert.equal(fromText(at(14, 7, 12), NOW), 'с 12.12, 14:07');
    assert.equal(fromText(at(19, 0), NOW), '');
    assert.equal(fromText(null, NOW), '');
    assert.equal(fromText('битое', NOW), '');
});

test('части полосы: только непустые, в порядке, доли от всех в обзвоне, время у ожидания и перезвона', () => {
    const parts = queueParts(TEZ_EVENING, NOW);
    assert.deepEqual(parts.map((p) => [p.key, p.label, p.count, p.when]), [
        ['in_lists', 'У операторов', 18, ''],
        ['waiting', 'Ждут повтора', 461, 'с 19:35'],
        ['callbacks', 'Перезвон назначен', 7, 'с 12.12, 14:07'],
    ]);
    assert.ok(Math.abs(parts.reduce((s, p) => s + p.share, 0) - 1) < 1e-9);
    assert.deepEqual(queueParts(null, NOW), []);
    assert.deepEqual(queueParts({ now: 0 }, NOW), []);
    // Цвета: «Можно звонить» и «У операторов» не синие — рядом синяя полоса обработанных у файла.
    const color = Object.fromEntries(QUEUE_PARTS.map((p) => [p.key, p.dot]));
    assert.ok(!/blue/.test(color.now) && !/blue/.test(color.in_lists));
    assert.equal(color.waiting, 'bg-amber-400');
    assert.equal(color.paused, 'bg-white ring-1 ring-inset ring-slate-400');
});

test('заголовок: есть кому — сколько; некому — почему и когда первые; пусто — нужен новый список', () => {
    assert.deepEqual(queueHeadline({ ...TEZ_EVENING, now: 5 }, NOW), { tone: 'blue', title: 'Можно звонить сейчас: 5', note: '' });
    const empty = queueHeadline(TEZ_EVENING, NOW);
    assert.equal(empty.tone, 'amber');
    assert.equal(empty.title, 'Сейчас звонить некому');
    assert.equal(empty.note, '461 водитель ждёт повторного звонка — первые с 19:35; 7 — перезвон назначен на время, '
        + 'ближайший с 12.12, 14:07; 18 — в списках у операторов');
    assert.equal(queueHeadline({}, NOW).tone, 'slate');
    assert.equal(queueHeadline(null, NOW), null);
    // Причина: проверка ЭДО и пауза файлов — своими словами.
    assert.equal(queueReason({ checking: 15, paused: 414 }, NOW),
        '15 — без проверки ЭДО: карточка Fleet ещё не показала провайдера; 414 — в файлах на паузе: отметьте их «в работу» '
        + 'или снимите отметки');
    assert.equal(queueReason({ now: 1, waiting: 9 }, NOW), '');
});

test('шапка раздела и пустая вкладка «Операторы»: почему звонить некому; есть кому или старый сервер — молчат', () => {
    assert.equal(queueSubtitleNote({ queue: TEZ_EVENING }, NOW), 'ждут повтора 461 с 19:35');
    assert.equal(queueSubtitleNote({ queue: { in_lists: 4 } }, NOW), 'все оставшиеся у операторов (4)');
    assert.equal(queueSubtitleNote({ queue: { ...TEZ_EVENING, now: 2 } }, NOW), '');
    assert.equal(queueSubtitleNote({}, NOW), '');
    assert.equal(queueEmptyText({ queue: { waiting: 2, waiting_from: at(20, 0) } }, NOW),
        'Сейчас звонить некому: 2 водителя ждут повторного звонка — первые с 20:00.');
    assert.equal(queueEmptyText({ queue: { now: 3 } }, NOW), '');
    assert.equal(queueEmptyText(null, NOW), '');
    assert.match(queueHint(true), /раньше срока/);
    assert.doesNotMatch(queueHint(false), /раньше срока/);
});

test('проводка: карточка и точки у файла в общей панели базы, шапка и «Операторы» во всех разделах обзвона', () => {
    const panel = read('src/components/sip/DialListSettings.jsx');
    assert.match(panel, /import \{ queueHeadline, queueHint, queueOf, queueParts \} from '\.\.\/dial_list\/queueState';/);
    assert.match(panel, /\{isActive && <QueueCard queue=\{summary\?\.queue\} activation=\{isActivation\} \/>\}/);
    assert.match(panel, /const rest = pr\.open > 0 \? queueParts\(batch\.queue\) : \[\];/);
    assert.match(panel, /\{rest\.length > 0 && <QueueLegend parts=\{rest\} compact \/>\}/);
    assert.match(panel, /Кому звонить сейчас/);
    const view = read('src/components/dial_list/DialListView.jsx');
    assert.match(view, /import \{ queueEmptyText, queueSubtitleNote \} from '\.\/queueState';/);
    assert.match(view, /доступно \$\{dept\.summary\.pool_available\}\$\{queueNote \? ` \(\$\{queueNote\}\)` : ''\}/);
    assert.match(view, /\? \(queueEmptyText\(dept\.summary\) \|\| \(focusWaitingText\(dept\.summary\)/);
    // Одна панель на все три раздела: Удаленный КЦ, Тез КЦ и Обзвон СЗоК идут через DialListView → DialListLeadsPanel.
    assert.match(view, /<DialListLeadsPanel/);
    const app = read('src/App.jsx');
    assert.equal((app.match(/<DialListView\b/g) || []).length, 3);
});
