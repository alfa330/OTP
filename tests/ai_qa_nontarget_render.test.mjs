/*
 * Вкладка «Маркетинг» (IC-365) отрисовывается настоящими компонентами через react-dom/server —
 * тем же приёмом, что ai_qa_panels_render.test.mjs: ошибка области видимости проходит сборку и
 * падает только при отрисовке. Данные — форма ответов ручек /api/ai-qa/nontarget/*.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { mkdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { buildSync } = require('esbuild');

async function load(relative) {
    const dir = join(process.cwd(), 'node_modules', '.cache', 'otp-tests');
    mkdirSync(dir, { recursive: true });
    const outfile = join(dir, `${relative.replace(/[\\/]/g, '_')}.mjs`);
    buildSync({
        entryPoints: [fileURLToPath(new URL(`../src/components/${relative}`, import.meta.url))],
        bundle: true, format: 'esm', platform: 'node', target: 'node18', outfile,
        packages: 'external', loader: { '.js': 'jsx', '.jsx': 'jsx', '.css': 'empty' },
        logLevel: 'silent',
    });
    return (await import(`file://${outfile.replace(/\\/g, '/')}`)).default;
}

const NtDayScreen = await load('call_qa/nontarget/NtDayScreen.jsx');
const NtWeek = await load('call_qa/nontarget/NtWeek.jsx');
const NtLeadCard = await load('call_qa/nontarget/NtLeadCard.jsx');
const NonTargetView = await load('call_qa/nontarget/NonTargetView.jsx');
const NtSettings = await load('call_qa/nontarget/NtSettings.jsx');

const render = (Component, props) => renderToStaticMarkup(React.createElement(Component, props));
const VERDICTS = { wrong_nontarget: 1, no_contact: 1, wrong_reason: 0, sla_violation: 2, confirmed: 3, no_data: 1 };
const STATS = {
    total: 9, done: 8, pending: 1, closed_total: 30, share: 0.3, by_verdict: VERDICTS,
    violations: [{ code: 'first_touch', label: 'первое касание позже нормы', count: 2 }],
    managers: [{ name: 'Тестова Айгерим', total: 5, red: 1, yellow: 2, orange: 0 }],
    actual_reasons: [{ reason: 'Нецелевой: Пассажир', count: 4 }],
    syntony_reasons: [], channels: [{ value: 'phone', count: 6, base: 20, share: 0.3 }],
    sources: [], campaigns: [{ value: 'promo_almaty', count: 3, base: 9, share: 0.33 }], parks: [],
    red: 2, returned: 1, returned_registered: 0, disputed: 0, no_reaction: 1, marked: 2, agreement: 0.5,
};
const ROW = {
    lead_id: 'aaaaaaaa-0000-4000-8000-000000000001', closed_at: '2026-12-13T10:40:00', park_name: 'Парк Тест',
    city: 'Алматы', channel: 'phone', assigned_name: 'Тестова Айгерим', reason: 'Нецелевой: Пассажир',
    actual_reason: 'Нецелевой: Нет авто', verdict: 'wrong_nontarget', state: 'done', violations: ['не предложена альтернатива'],
    reaction: null, human_verdict: 'wrong_nontarget', duplicates: 1,
};

test('экран дня: плитки, разбивки и строки заявок', () => {
    const html = render(NtDayScreen, {
        day: '2026-12-13', data: { stats: STATS, items: [ROW, { ...ROW, lead_id: 'b2', state: 'waiting', verdict: null }],
                                   summary: { sent_at: '2026-12-14T10:00:12' }, rights: { manage: true } },
        onClose() {}, onOpenDay() {}, onOpenLead() {}, onRetry() {}, rights: { manage: true }, reactUntil: '14:00',
        onSendSummary() {}, sending: false,
    });
    assert.match(html, /Вернуть в работу/);
    assert.match(html, /30% из 30 закрытых/);
    assert.match(html, /Парк Тест, Алматы/);
    assert.match(html, /ждём запись звонка/);
    assert.match(html, /ещё 1 заявка номера/);
    assert.match(html, /Отправить ещё раз/);
});

test('неделя: график, таблицы и эффект', () => {
    const days = ['2026-12-07', '2026-12-08', '2026-12-09', '2026-12-10', '2026-12-11', '2026-12-12', '2026-12-13']
        .map((day, i) => ({ day, verdicts: i === 6 ? VERDICTS : { ...VERDICTS, confirmed: 0 }, total: i === 6 ? 8 : 5, closed_total: 30 }));
    const html = render(NtWeek, {
        range: { from: '2026-12-07', to: '2026-12-13' }, data: { stats: { ...STATS, days } },
        onPrev() {}, onNext() {}, canNext: false, onRetry() {}, onOpenDay() {},
    });
    assert.match(html, /7–13 декабря/);
    assert.match(html, /Дошли до регистрации/);
    assert.match(html, /promo_almaty/);
    assert.match(html, /role="img"|aria-label=/);
});

test('карточка заявки: лента, вердикт, чек-лист, реакция и разметка', () => {
    const lead = {
        ...ROW, report_day: '2026-12-13', created_at: '2026-12-13T10:10:00', direction_label: 'Такси',
        phone_display: '+7 7** *** 00 11', phone_found: true, phone_source: 'call',
        verdict_label: 'Ошибочно нецелевой', summary: 'Клиент с правами и машиной закрыт пассажиром', action: 'Вернуть в работу',
        checklist: [{ code: 'first_touch', n: 1, label: 'Скорость первого касания', status: 'met', evidence: 'через 0 мин' },
                    { code: 'alternative', n: 5, label: 'Предложена альтернатива', status: 'violated', evidence: 'не предложили' }],
        facts: { calls: 2, messages: 1, attempts: 1, first_touch: '2026-12-13T10:10:05', first_touch_minutes: 0 },
        timeline: [
            { kind: 'call', id: 'L1', n: 1, at: '2026-12-13T10:10:05', direction: 'in', talk_seconds: 95, result: 'Разговор',
              operator: 'Тестова А.', state: 'done', audio_url: 'https://x/a.wav',
              transcript: [{ role: 'client', start_ms: 0, text: 'Алло' }, { role: 'manager', start_ms: 1000, text: 'Здравствуйте' }] },
            { kind: 'message', id: 'm1', at: '2026-12-13T10:20:00', who: 'client', content: 'audio', voice_text: 'я пассажир' },
            { kind: 'call', id: 'L2', n: 2, at: '2026-12-13T10:30:00', direction: 'out', talk_seconds: 0, result: 'Не ответил', state: 'missed' },
        ],
        duplicates_list: [{ lead_id: 'x', closed_at: '2026-12-13T09:00:00', reason: 'Нецелевой: Пассажир' }],
    };
    const html = render(NtLeadCard, {
        apiBaseUrl: 'http://stub', headers: () => ({}), leadId: ROW.lead_id, onClose() {}, showToast() {},
        initialData: { lead, rights: { manage: true, review: true, react: true } },
    });
    assert.match(html, /Ошибочно нецелевой/);
    assert.match(html, /Менеджер/);
    assert.match(html, /«я пассажир»/);
    assert.match(html, /Вернули в работу/);
    assert.match(html, /Разметка РОП/);
    assert.match(html, /Ещё заявки этого номера/);
    assert.doesNotMatch(html, /7015550011/);
});

test('корень вкладки и настройки рисуются до ответа сервера', () => {
    const html = render(NonTargetView, { apiBaseUrl: 'http://stub', withAccessTokenHeader: () => ({}), showToast() {},
                                         user: { id: 5 }, initial: null, onCardChange() {} });
    assert.match(html, /Загружаю дни разбора/);
    assert.equal(render(NtSettings, { open: false, onClose() {}, apiBaseUrl: 'http://stub', headers: () => ({}) }), '');
});
