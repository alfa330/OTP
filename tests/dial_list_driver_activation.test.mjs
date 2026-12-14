// «Активация водителей» (26.11.2026): чистая логика раздела — подписи поездок и провайдера, этапы журнала,
// итог загрузки, пределы цели. Сервер шлёт подписи готовыми; здесь — что сайт делает без них и с ними.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { mkdirSync, readFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

import {
    ACTIVATION_STAGES, activationGoalFilterName, activationStageLabel, activationStages, activationUploadSummary,
    checkWarning, providerLabel, providerShort,
    providerTone, reachedGoalLabel, saparText, tripsLabel, tripsLeft, tripsProgress, tripsWord, validateTripsGoal,
} from '../src/components/dial_list/driverActivation.js';
import { isAutodialProfile, normalizeProfile } from '../src/components/dial_list/tezAutodial.js';

test('профиль activation узнаётся и считается движком автообзвона', () => {
    assert.equal(normalizeProfile('activation'), 'activation');
    assert.equal(normalizeProfile(' TEZ '), 'tez');
    assert.equal(normalizeProfile('что-то'), 'remote_cc');
    assert.equal(isAutodialProfile('activation'), true);
    assert.equal(isAutodialProfile('tez'), true);
    assert.equal(isAutodialProfile('remote_cc'), false);
});

test('поездки: подпись сервера главнее, без неё — те же правила', () => {
    assert.equal(tripsLabel({ trips_label: '34 из 50 поездок', trips_total: 1 }), '34 из 50 поездок');
    assert.equal(tripsLabel({ trips_total: 34, trips_goal: 50 }), '34 из 50 поездок');
    assert.equal(tripsLabel({ trips_total: 3, trips_goal: 21 }), '3 из 21 поездки');
    assert.equal(tripsLabel({ trips_total: null, trips_goal: 50 }), 'Поездки не проверены');
    assert.equal(tripsLabel({ trips_total: 51, trips_goal: 50, reached_at: '2026-11-26T10:00:00Z' }), 'Добрал 51 поездку');
    assert.equal(tripsLabel({ trips_total: 52, trips_goal: 50 }), 'Добрал 52 поездки');
    assert.deepEqual([1, 2, 5, 11, 21, 104].map(tripsWord), ['поездка', 'поездки', 'поездок', 'поездок', 'поездка', 'поездки']);
    assert.equal(tripsLeft({ trips_total: 34, trips_goal: 50 }), 16);
    assert.equal(tripsLeft({ trips_total: 34, trips_goal: 50, reached_at: 'x' }), null);
    assert.equal(tripsProgress({ trips_total: 25, trips_goal: 50 }), 50);
    assert.equal(tripsProgress({ trips_total: 80, trips_goal: 50 }), 100);
    assert.equal(tripsProgress({ trips_total: null }), null);
});

test('провайдер: короткое имя, «нет», «не знаем» и тон', () => {
    assert.equal(providerShort('Бумажный  документооборот'), 'Бумажный');
    assert.equal(providerLabel({ provider: 'Бумажный документооборот', provider_source: 'file' }), 'ЭДО: Бумажный');
    assert.equal(providerLabel({ provider: '', provider_source: 'none' }), 'ЭДО: нет');
    assert.equal(providerLabel({ provider: '', provider_source: '' }), 'ЭДО: не знаем');
    assert.equal(providerTone({ on_sapar: true, provider: 'Sapar' }), 'green');
    assert.equal(providerTone({ provider: 'Payda' }), 'amber');
    assert.equal(providerTone({ provider: '' }), 'slate');
});

test('переход на Sapar словами', () => {
    assert.equal(saparText({ sapar: null }), '');
    assert.equal(saparText({ sapar: { resolved: false } }), 'Перешёл на Sapar · ждём конца звонка');
    assert.equal(saparText({ sapar: { resolved: true, success: null } }), 'Перешёл на Sapar сам, без разговора');
    assert.equal(saparText({ sapar: { resolved: true, success: { operator: { name: 'Айгерим' } } } }),
        'Перевод на Sapar · успешка Айгерим');
});

test('этапы журнала — как у Тез, цель «Добрали поездки»', () => {
    const signed = ACTIVATION_STAGES.find((s) => s.value === 'signed');
    assert.equal(signed.label, 'Добрали поездки');
    assert.equal(activationStageLabel({ stage: 'signed' }), 'Добрал поездки');
    assert.equal(activationStageLabel({ stage: 'followup' }), 'Обещал ездить');
    assert.equal(activationStageLabel({ stage: 'queue' }), 'В очереди');
});

/* Владелец 06.12.2026: «почему в провайдере ЭДО исключены водители добравшие поездки?… Или это просто название не
   то»: у обзвона с проверкой «провайдер» этапы журнала — словами провайдера, а не поездок. */
test('этапы журнала у обзвона «провайдер» — его словами; у поездок — как было', () => {
    const provider = { check_kind: 'provider', target_provider: 'Sapar' };
    const stages = activationStages(provider);
    assert.equal(stages.find((s) => s.value === 'signed').label, 'Перешли на Sapar');
    assert.equal(stages.find((s) => s.value === 'followup').label, 'Обещали перейти');
    assert.deepEqual(stages.map((s) => s.value), ACTIVATION_STAGES.map((s) => s.value));
    assert.equal(activationStages(null), ACTIVATION_STAGES);
    assert.equal(activationStages({ check_kind: 'trips' }), ACTIVATION_STAGES);
    assert.equal(activationStages({ check_kind: 'provider', target_provider: ' Payda ' })
        .find((s) => s.value === 'signed').label, 'Перешли на Payda');
    // Подпись строки — по блоку activation самой строки.
    assert.equal(activationStageLabel({ stage: 'signed', activation: provider }), 'Перешёл на Sapar');
    assert.equal(activationStageLabel({ stage: 'followup', activation: provider }), 'Обещал перейти');
    assert.equal(activationStageLabel({ stage: 'signed', activation: { check_kind: 'trips' } }), 'Добрал поездки');
    assert.equal(activationGoalFilterName(provider), 'Перешли на Sapar');
    assert.equal(activationGoalFilterName(null), 'Добрали поездки');
    const view = readFileSync(new URL('../src/components/dial_list/DialListView.jsx', import.meta.url), 'utf8');
    assert.match(view, /<DialListJournal[\s\S]*?check=\{activation \? selected : null\}/);
    const journal = readFileSync(new URL('../src/components/dial_list/DialListJournal.jsx', import.meta.url), 'utf8');
    assert.match(journal, /stages=\{activation \? activationStages\(check\) : tez \? TEZ_STAGES : STAGES\}/);
    assert.match(journal, /name: activation \? activationGoalFilterName\(check\) :/);
});

test('итог загрузки и пределы цели', () => {
    assert.equal(activationUploadSummary({ rows_new: 3, rows_duplicate: 1, rows_goal_reached: 2, trips_goal: 50,
        rows_bad_id: 1, bad_id_rows: [5] }, 'Ноябрь 2026'),
    'Ноябрь 2026: новых 3, повторов 1, уже добрали цель (50) — не загружены: 2, без ID водителя 1 (строка 5)');
    // Файл с несколькими листами (разбор 27.11): строка — с именем листа, как её отдал сервер.
    assert.equal(activationUploadSummary({ rows_new: 1, rows_bad_id: 2, bad_id_rows: ['«Более 50»: 3', '«Более 50»: 7'] }),
        'новых 1, без ID водителя 2 (строки «Более 50»: 3, «Более 50»: 7)');
    assert.equal(validateTripsGoal('50'), '');
    assert.match(validateTripsGoal('0'), /от 1 до 1000/);
    assert.match(validateTripsGoal('1001'), /от 1 до 1000/);
    assert.equal(validateTripsGoal('1000'), '');
    assert.match(validateTripsGoal('abc'), /целое число/);
});

test('цель «Добрали N поездок» склоняется по числу (разбор 27.11: «Добрали 21 поездок»)', () => {
    assert.equal(reachedGoalLabel(50), 'Добрали 50 поездок');
    assert.equal(reachedGoalLabel(21), 'Добрали 21 поездку');
    assert.equal(reachedGoalLabel(3), 'Добрали 3 поездки');
    assert.equal(reachedGoalLabel(11), 'Добрали 11 поездок');
    assert.equal(reachedGoalLabel(undefined), 'Добрали 50 поездок');
});

test('предупреждение о проверках', () => {
    assert.equal(checkWarning({ activation_check: { configured: true, fleet_configured: true } }), '');
    assert.match(checkWarning({ activation_check: { configured: false } }), /CRM/);
    assert.match(checkWarning({ activation_check: { configured: true, fleet_configured: false } }), /Fleet/);
    assert.equal(checkWarning({ activation_check: { configured: true, fleet_configured: true, fleet_error: 'протухла' } }),
        'Кабинет Fleet: протухла');
});

test('вкладки итогов (27.11.2026): итоги вкладок — в карточке водителя и отдельными карточками аналитики', () => {
    const read = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');
    const journal = read('../src/components/dial_list/DialListJournal.jsx');
    // Итог главной вкладки и итоги остальных — подписью вкладки, с типом.
    assert.match(journal, /Array\.isArray\(attempt\.group_outcomes\)/);
    assert.match(journal, /\{g\.group_name\}/);
    assert.match(journal, /subtype: g\.subtype \? \{ name: g\.subtype \} : null/);
    const analytics = read('../src/components/dial_list/TezAutodialAnalytics.jsx');
    assert.match(analytics, /data\.outcome_groups\.map\(\(g\) => <GroupOutcomesCard key=\{g\.key\} group=\{g\} \/>\)/);
    assert.match(analytics, /activation && Array\.isArray\(data\?\.outcome_groups\)/);
});

/* Плитка «Обработано» (владелец 30.11.2026: «в воронке отображалось не „обработано“, а более нормальное название»):
   у «Активации» — «Обзвон закончен», у Тез — как было. Настоящий компонент через react-dom/server (как
   dial_list_outcome_format): сборка esbuild, React, иконки и графики — внешние. */
const requireCjs = createRequire(import.meta.url);
const React = requireCjs('react');
const { renderToStaticMarkup } = requireCjs('react-dom/server');

async function loadAnalyticsModule() {
    const { buildSync } = requireCjs('esbuild');
    const dir = join(process.cwd(), 'node_modules', '.cache', 'otp-tests');
    mkdirSync(dir, { recursive: true });
    const file = join(dir, 'TezAutodialAnalytics.mjs');
    buildSync({
        entryPoints: [fileURLToPath(new URL('../src/components/dial_list/TezAutodialAnalytics.jsx', import.meta.url))],
        bundle: true,
        format: 'esm',
        platform: 'node',
        target: 'node18',
        outfile: file,
        loader: { '.js': 'jsx', '.jsx': 'jsx' },
        jsx: 'transform',
        external: ['react', 'react-dom', 'react-dom/*', 'lucide-react', 'recharts'],
        logLevel: 'silent',
    });
    return import(pathToFileURL(file).href);
}

const { TezAnalyticsBody, activationWords, monthCallRange, monthJournalPreset } = await loadAnalyticsModule();
const DASHBOARD = {
    period_label: 'Ноябрь 2026',
    totals: { leads: 1587, processed: 388, remaining: 1199, answered: 773, talked: 736, agreements: 435,
        went_online: 89, successes: 37, attempts: 2203, auto_attempts: 544 },
    rates: { agreement: 59.1, conversion: 5 },
};
const tileLabels = (html) => [...html.matchAll(/uppercase tracking-wide text-slate-500[^"]*">([^<]+)</g)].map((m) => m[1]);

test('плитка «Обработано» у «Активации» — «Обзвон закончен», у Тез — прежняя', () => {
    const activationHtml = renderToStaticMarkup(React.createElement(TezAnalyticsBody,
        { data: { ...DASHBOARD, profile: 'activation', trips_goal: 50 } }));
    const activationTiles = tileLabels(activationHtml);
    assert.deepEqual(activationTiles.slice(0, 3), ['Объём', 'Обзвон закончен', 'Осталось']);
    assert.doesNotMatch(activationHtml, /Обработано/);
    assert.match(activationHtml, /Как считается «Обзвон закончен»/);
    // Подсказка «i» всплывает по нажатию — в статичной разметке её нет; текст — из слов профиля.
    assert.equal(activationWords(50).processed, 'Обзвон закончен');
    assert.match(activationWords(50).processedHelp, /^Водители, по которым обзвон закончен: добрали поездки/);
    // Число и доля базы — те же, поменялось только название.
    assert.match(activationHtml, />388<\/div>/);
    assert.match(activationHtml, />24% базы</);

    const tezTiles = tileLabels(renderToStaticMarkup(React.createElement(TezAnalyticsBody,
        { data: { ...DASHBOARD, profile: 'tez' } })));
    assert.deepEqual(tezTiles.slice(0, 3), ['Объём', 'Обработано', 'Осталось']);
});

test('плитка «Обзвон закончен»: пояснение «i» — из слов профиля, целиком', () => {
    const src = readFileSync(new URL('../src/components/dial_list/TezAutodialAnalytics.jsx', import.meta.url), 'utf8');
    assert.match(src, /label=\{words\.processed\}\s+value=\{num\(t\.processed\)\}\s+hint=\{`[^`]*`\}\s+help=\{words\.processedHelp\}/);
    assert.equal(activationWords(50).processedHelp,
        'Водители, по которым обзвон закончен: добрали поездки, дозвонились без перезвона, кончились попытки или руководитель исключил.');
});

/* Тез КЦ (владелец, 12.12.2026: «вообще нужно убрать закрепление базы за какой либо месяц»): «Аналитика» за
   календарный месяц, и строка ведёт в журнал ровно к тем же водителям — успешки «вышли в этом месяце», итоги и
   оператор — «Дата звонка» месяца (текущий — по сегодня). */
test('Тез: переход из «Аналитики» за месяц в журнал несёт месяц', () => {
    const today = new Date(2026, 11, 14);
    assert.deepEqual(monthJournalPreset({ sign: 'success' }, '2026-12-01', today), { sign: 'success', onlineMonth: '2026-12-01' });
    assert.deepEqual(monthJournalPreset({ outcomeId: 'o1' }, '2026-11-01', today),
        { outcomeId: 'o1', range: { from: '2026-11-01', to: '2026-11-30' } });
    assert.deepEqual(monthJournalPreset({ operatorId: '530' }, '2026-12-01', today),
        { operatorId: '530', range: { from: '2026-12-01', to: '2026-12-14' } });
    assert.deepEqual(monthCallRange('2026-02-01', today), { from: '2026-02-01', to: '2026-02-28' });
    // Без месяца (сервер ещё не считает по месяцам) — отбор как был.
    assert.deepEqual(monthJournalPreset({ sign: 'success' }, '', today), { sign: 'success' });
});

test('Тез: «Объём» за месяц — база на конец месяца, а не «база месяца»', () => {
    const html = renderToStaticMarkup(React.createElement(TezAnalyticsBody,
        { data: { ...DASHBOARD, profile: 'tez', by_month: true, period_label: 'Декабрь 2026' } }));
    assert.deepEqual(tileLabels(html).slice(0, 3), ['Объём', 'Обработано', 'Осталось']);
    assert.match(html, /Декабрь 2026/);
    const src = readFileSync(new URL('../src/components/dial_list/TezAutodialAnalytics.jsx', import.meta.url), 'utf8');
    assert.match(src, /Водители в базе на конец месяца/);
    assert.doesNotMatch(src, /в месяце базы\) после/);
});
