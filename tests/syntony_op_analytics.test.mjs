// «Аналитика» в «Чатах Syntony» (IC-3, 02.12.2026): логика экрана — src/components/syntony/opAnalytics.js,
// круг — canAccessOpChatAnalyticsForUser в src/App.jsx, кнопка — SyntonyView.jsx.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
    AI_SHARE_PARTS, ALL_GROUP, PERIOD_PRESETS, activePreset, aiReplyPercent, aiShareParts, chatsLabel, csvFileName,
    csvRows, csvText, formatActivity, formatCount, formatDay, formatDuration, formatHours, formatRate, formatShare,
    groupsOf, nextSort, presetRange, visibleRows,
} from '../src/components/syntony/opAnalytics.js';
import {
    headedDepartmentId, isDepartmentHead, isSupervisorRole, normalizeRole,
} from '../src/utils/roles.js';

const TODAY = new Date(2026, 11, 2, 15, 30);

test('пресеты периода — как в «Чатах ОП»: обе границы включены, «Всё» — без границ', () => {
    assert.deepEqual(PERIOD_PRESETS.map((item) => item.label), ['7 дней', '30 дней', 'Всё']);
    assert.deepEqual(presetRange(7, TODAY), { from: '2026-11-26', to: '2026-12-02' });
    assert.deepEqual(presetRange(30, TODAY), { from: '2026-11-03', to: '2026-12-02' });
    assert.deepEqual(presetRange(null, TODAY), { from: '', to: '' });
    assert.equal(activePreset('2026-11-26', '2026-12-02', TODAY)?.key, '7');
    assert.equal(activePreset('', '', TODAY)?.key, 'all');
    assert.equal(activePreset('2026-11-20', '2026-12-02', TODAY), null);
});

test('время ответа, часы и чаты в час — как их читают люди', () => {
    assert.equal(formatDuration(null), '—');
    assert.equal(formatDuration(45.4), '45 с');
    assert.equal(formatDuration(330), '5 м 30 с');
    assert.equal(formatDuration(8100), '2 ч 15 м');
    // Часы — как в «Учёте часов»: до сотых, без лишних нулей; нет часов — прочерк, а не ноль.
    assert.equal(formatHours(152.25), '152,25');
    assert.equal(formatHours(8), '8');
    assert.equal(formatHours(0), '0');
    assert.equal(formatHours(null), '—');
    assert.equal(formatRate(3.4567), '3,5');
    assert.equal(formatRate(2), '2,0');
    assert.equal(formatRate(null), '—');
    assert.equal(formatDay('2026-11-17'), '17.11.2026');
    assert.equal(formatActivity('', TODAY), '');
    assert.equal(formatActivity('2026-11-30T10:00:00+05:00', TODAY), '30.11');
});

const ITEMS = [
    { key: 'u:1', name: 'Сейтова Дана', group: 'verifier', dialogs: 40, messages: 90, workedHours: 10, chatsPerHour: 4,
        avgResponseSecs: 60, lastMessageAt: '2026-12-02T10:00:00+05:00' },
    { key: 'u:2', name: 'Ахметов Ерлан', group: 'potok', dialogs: 12, messages: 20, workedHours: 0, chatsPerHour: null,
        avgResponseSecs: null, lastMessageAt: '2026-12-01T10:00:00+05:00' },
    { key: 'a:x', name: 'Чужой Автор', group: 'unlinked', dialogs: 3, messages: 3, workedHours: null, chatsPerHour: null,
        avgResponseSecs: 30, lastMessageAt: '2026-12-02T11:00:00+05:00' },
];

test('отбор и сортировка: пустые значения всегда внизу', () => {
    const byRate = visibleRows(ITEMS, { sort: { key: 'chatsPerHour', dir: 'desc' } }).map((row) => row.key);
    assert.deepEqual(byRate, ['u:1', 'u:2', 'a:x']);
    const byRateAsc = visibleRows(ITEMS, { sort: { key: 'chatsPerHour', dir: 'asc' } }).map((row) => row.key);
    assert.equal(byRateAsc[0], 'u:1');
    assert.deepEqual(visibleRows(ITEMS, { sort: { key: 'avgResponseSecs', dir: 'asc' } }).map((row) => row.key),
        ['a:x', 'u:1', 'u:2']);
    assert.deepEqual(visibleRows(ITEMS, { group: 'potok' }).map((row) => row.key), ['u:2']);
    assert.deepEqual(visibleRows(ITEMS, { query: 'дана' }).map((row) => row.key), ['u:1']);
    assert.deepEqual(visibleRows(ITEMS, { sort: { key: 'name', dir: 'asc' } }).map((row) => row.key),
        ['u:2', 'u:1', 'a:x']);
    assert.deepEqual(nextSort({ key: 'dialogs', dir: 'desc' }, 'dialogs'), { key: 'dialogs', dir: 'asc' });
    assert.deepEqual(nextSort({ key: 'dialogs', dir: 'desc' }, 'name'), { key: 'name', dir: 'asc' });
    assert.deepEqual(nextSort({ key: 'name', dir: 'asc' }, 'workedHours'), { key: 'workedHours', dir: 'desc' });
});

test('группы: «Все» с итогом сервера и группы как пришли', () => {
    const groups = groupsOf({ summary: { chats: 55 }, groups: [{ key: 'verifier', label: 'Верификаторы', chats: 40 }] });
    assert.deepEqual(groups.map((item) => [item.key, item.chats]), [[ALL_GROUP, 55], ['verifier', 40]]);
    assert.deepEqual(groupsOf(null).map((item) => item.key), [ALL_GROUP]);
});

test('выгрузка: прежние колонки «Чатов ОП» и две новые, Excel-формат', () => {
    const rows = csvRows([{ ...ITEMS[0], groupLabel: 'Верификаторы', authorName: 'Дана Сейтова', linked: true,
        answeredChats: 12, medianResponseSecs: 50.4, workedHours: 10.5, chatsPerHour: 3.8095 }]);
    assert.deepEqual(rows[0].slice(-3), ['Отработанные часы', 'Чаты/час', 'Последняя активность']);
    assert.equal(rows[0].length, rows[1].length);
    const value = (name) => rows[1][rows[0].indexOf(name)];
    assert.equal(value('Отработанные часы'), '10,50');
    assert.equal(value('Чаты/час'), '3,81');
    assert.equal(value('Медиана, сек'), 50);
    assert.equal(value('Найден среди операторов ОП'), 'да');
    const text = csvText([['a;b', 'c"d'], ['x', '']]);
    assert.equal(text, '\uFEFF"a;b";"c""d"\r\nx;');
    assert.equal(csvFileName('all', '2026-11-03', '2026-12-02'), 'syntony_op_analytics_all_2026-11-03_2026-12-02.csv');
    assert.equal(csvFileName('potok', '', ''), 'syntony_op_analytics_potok_all_now.csv');
});

// ── Круг: как у «Аналитики» «Чатов ОП» ───────────────────────────────────────────────────────

const app = readFileSync(new URL('../src/App.jsx', import.meta.url), 'utf8');

const declarationOf = (name) => {
    const at = app.indexOf(`const ${name} `);
    assert.ok(at >= 0, `объявление ${name} не найдено — проверь тест`);
    let depth = 0;
    for (let i = at; i < app.length; i += 1) {
        const ch = app[i];
        if (ch === '(' || ch === '[' || ch === '{') depth += 1;
        else if (ch === ')' || ch === ']' || ch === '}') depth -= 1;
        else if (ch === ';' && depth === 0) return app.slice(at, i + 1);
    }
    throw new Error(`не нашёл конец объявления ${name}`);
};

const NAMES = [
    'AI_QA_OP_DEPARTMENT_ID', 'AI_QA_SUBJECT_DEPARTMENT_CODES', 'AI_QA_OBSERVER_DEPARTMENT_CODES',
    'VERIFIER_CHATS_HEAD_DEPARTMENT_CODES', 'AI_QA_HEAD_DEPARTMENT_CODES', 'VERIFIER_CHATS_EXTRA_ACCESS_USER_IDS',
    'normalizeDepartmentCode', 'isOpSalesSupervisorForAiQa', 'aiQaHeadDepartmentCodesOf',
    'MARKETING_OBSERVER_DEPARTMENT_CODE', 'isMarketingObserver', 'isWazzupChatOperator', 'isWazzupChatPotok',
    'isWazzupChatCrm', 'canAccessVerifierChatsForUser', 'canAccessOpChatAnalyticsForUser',
];

const predicates = () => new Function('deps', `
    const { headedDepartmentId, isDepartmentHead, isSupervisorRole, normalizeRole } = deps;
    ${NAMES.map(declarationOf).join('\n')}
    return { canAccessVerifierChatsForUser, canAccessOpChatAnalyticsForUser };
`)({ headedDepartmentId, isDepartmentHead, isSupervisorRole, normalizeRole });

const OP = 367;
const PEOPLE = [
    // [кто, пользователь, аналитика] — тот же круг, что пускает _verifier_chats_guard
    ['супер-админ', { id: 1, role: 'super_admin' }, true],
    ['глобальный админ', { id: 2, role: 'admin' }, true],
    ['админ, назначенный главой ТЭЗ', { id: 3, role: 'admin', headed_department_id: 560, headed_department_codes: ['tez'] }, false],
    ['глава СЗоВ', { id: 4, role: 'admin', headed_department_id: 501, headed_department_codes: ['szov'] }, true],
    ['глава маркетинга', { id: 5, role: 'sv', headed_department_id: 888, headed_department_code: 'marketing' }, true],
    ['глава отдела продаж (по id отдела)', { id: 6, role: 'admin', headed_department_id: OP }, true],
    ['СВ отдела продаж', { id: 7, role: 'sv', department_id: OP }, true],
    ['СВ СЗоВ', { id: 14, role: 'sv', department_code: 'szov' }, false],
    ['СВ чужого отдела', { id: 8, role: 'sv', department_id: 900 }, false],
    ['тренер', { id: 9, role: 'trainer' }, false],
    ['оператор отдела продаж', { id: 16, role: 'operator', department_code: 'op' }, false],
    // Режимы обработки «Чатов ОП» аналитики не дают: там её тоже нет.
    ['верификатор', { id: 17, role: 'operator', department_code: 'op', wazzup_chat_operator: true }, false],
    ['оператор «Потока»', { id: 20, role: 'operator', department_code: 'op', wazzup_chat_potok: true }, false],
    ['бухгалтер в окне CRM', { id: 22, role: 'accounting_manager', wazzup_chat_crm: true }, false],
    ['поимённый доступ к чатам', { id: 183, role: 'operator' }, true],
    ['поимённый доступ только к ИИ-оценке', { id: 169, role: 'operator' }, false],
    ['рядовой маркетолог', { id: 12, role: 'marketing_manager', department_code: 'marketing' }, false],
    ['никто', null, false],
];

test('«Кто отвечал клиентам» (IC-374): доли целыми процентами ровно на 100, «беда» — только когда есть', () => {
    assert.deepEqual(AI_SHARE_PARTS.map((part) => part.key),
        ['aiOnly', 'aiAndHuman', 'humanOnly', 'handoffUnanswered', 'unanswered']);
    // Замер 13.12.2026 на номерах верификаторов: 212 + 237 + 70 + 2 + 0 из 521.
    const parts = aiShareParts({ chats: 521, aiOnly: 212, aiAndHuman: 237, humanOnly: 70, handoffUnanswered: 2,
        unanswered: 0 });
    assert.deepEqual(parts.map((part) => [part.key, part.count, part.percent]), [
        ['aiOnly', 212, 41], ['aiAndHuman', 237, 46], ['humanOnly', 70, 13], ['handoffUnanswered', 2, 0],
    ]);
    // Наибольший остаток: 40,7 + 45,5 + 13,4 + 0,4 округлением дали бы 41 + 45 + 13 + 0 = 99, а здесь — ровно
    // 100 (лишний процент — у 45,5); два чата — не «0 %», а «<1 %».
    assert.equal(parts.reduce((sum, part) => sum + part.percent, 0), 100);
    assert.equal(formatShare(parts[3]), '<1 %');
    assert.equal(formatShare(parts[0]), '41 %');
    // Три трети: остаток уходит первой части по порядку полосы.
    const thirds = aiShareParts({ chats: 3, aiOnly: 1, aiAndHuman: 1, humanOnly: 1 });
    assert.deepEqual(thirds.map((part) => part.percent), [34, 33, 33]);
    // Основные три — всегда, даже пустые; без чатов — нули, а не NaN.
    const empty = aiShareParts({ chats: 0 });
    assert.deepEqual(empty.map((part) => [part.key, part.count, part.percent]),
        [['aiOnly', 0, 0], ['aiAndHuman', 0, 0], ['humanOnly', 0, 0]]);
    assert.deepEqual(aiShareParts(undefined).map((part) => part.percent), [0, 0, 0]);
    assert.equal(formatShare(empty[0]), '0 %');
    const unanswered = aiShareParts({ chats: 4, aiOnly: 3, unanswered: 1 });
    assert.deepEqual(unanswered.map((part) => part.key), ['aiOnly', 'aiAndHuman', 'humanOnly', 'unanswered']);
    assert.ok(unanswered.find((part) => part.key === 'unanswered').problem);
});

test('«Кто отвечал клиентам»: доля ответов ИИ и подписи чисел', () => {
    assert.equal(aiReplyPercent({ aiReplies: 2672, humanReplies: 1342 }), 67);
    assert.equal(aiReplyPercent({ aiReplies: 0, humanReplies: 5 }), 0);
    assert.equal(aiReplyPercent({ aiReplies: 0, humanReplies: 0 }), null);
    assert.equal(aiReplyPercent(undefined), null);
    assert.equal(chatsLabel(1), '1 чат');
    assert.equal(chatsLabel(2), '2 чата');
    assert.equal(chatsLabel(5), '5 чатов');
    assert.equal(chatsLabel(11), '11 чатов');
    assert.equal(chatsLabel(21), '21 чат');
    assert.equal(chatsLabel(112), '112 чатов');
    assert.match(chatsLabel(1234), /^1\s234 чата$/u);
    assert.equal(chatsLabel(0), '0 чатов');
    assert.match(formatCount(15000), /^15\s000$/u);
});

test('аналитика «Чатов Syntony» открыта тому же кругу, что «Аналитика» «Чатов ОП»', () => {
    const { canAccessVerifierChatsForUser, canAccessOpChatAnalyticsForUser } = predicates();
    for (const [who, user, expected] of PEOPLE) {
        assert.equal(canAccessOpChatAnalyticsForUser(user), expected, who);
        // Шире раздела «Чаты ОП» круг не бывает: аналитика там — внутри раздела.
        if (expected) assert.equal(canAccessVerifierChatsForUser(user), true, `раздел «Чаты ОП»: ${who}`);
    }
});

test('«Чаты Syntony» видит и круг аналитики, «Заявки» — только список доступа', () => {
    // С 08.12.2026 у разделов свои флаги: оператору СЗоВ — ни «Чатов», ни «Заявок», чат-менеджеру — без «Заявок».
    assert.match(app, /const canAccessSyntonyChats = canAccessSyntonySection && user\?\.syntony_chats_access !== false;/);
    assert.match(app, /const canAccessSyntonyLeads = canAccessSyntonySection && user\?\.syntony_leads_access !== false;/);
    assert.match(app, /const canOpenSyntonyChats = canAccessSyntonyChats \|\| canAccessSyntonyOpAnalytics;/);
    // С 07.12.2026 у пункта есть подменю «ОП / СЗоВ» (два направления своего экрана) — <li> с ref.
    assert.match(app, /\{canOpenSyntonyChats && \(\s*<li[^>]*>[\s\S]{0,700}'syntony_chats'\)/);
    assert.match(app, /\{canAccessSyntonyLeads && \(\s*<li>\s*<button[\s\S]{0,200}'syntony_leads'\)/);
    assert.match(app, /\(view === 'syntony_chats' && !canOpenSyntonyChats\)\s*\|\| \(view === 'syntony_leads' && !canAccessSyntonyLeads\)/);
    assert.match(app, /canWindow=\{syntonyWindowReady\}\s*canAnalytics=\{canAccessSyntonyOpAnalytics\}/);
});

test('кнопка «Аналитика» — слева от «Доступа», только у «Чатов Syntony»', () => {
    const view = readFileSync(new URL('../src/components/syntony/SyntonyView.jsx', import.meta.url), 'utf8');
    const analytics = view.indexOf('<BarChart3 size={14} aria-hidden="true" />');
    const access = view.indexOf('<Users size={14} aria-hidden="true" /> Доступ');
    assert.ok(analytics > 0 && access > analytics, 'кнопка «Аналитика» должна стоять перед «Доступом»');
    assert.match(view, /const ANALYTICS_SECTION = 'syntony_chats';/);
    assert.match(view, /analyticsAllowed=\{canAnalytics && key === ANALYTICS_SECTION\}/);
    // Код показателей грузится отдельно: оператору окна он не нужен.
    assert.match(view, /lazyWithRetry\(\(\) => import\('\.\/SyntonyOpAnalytics'\)\)/);
    const screen = readFileSync(new URL('../src/components/syntony/SyntonyOpAnalytics.jsx', import.meta.url), 'utf8');
    assert.match(screen, /\/api\/syntony\/op_analytics/);
});
