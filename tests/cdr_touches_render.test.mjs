/*
 * Непустые «Касания» должны рендериться после загрузки CDR и передавать PBX
 * до кнопки перезвона. SSR не запускает эффекты, поэтому при сборке подставляем
 * только начальные ответы CDR/PBX; компоненты и usePbxLive остаются настоящими.
 * Запуск: node --test tests/cdr_touches_render.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const esbuild = require('esbuild');
const ROOT = fileURLToPath(new URL('../', import.meta.url));
const SEED = 'const [data, setData] = useState(null);';
const touch = {
    linkedid: 'regression-call', phone: '7011234567', line_number: '7271234567',
    started_at: '2026-10-22T10:00:00', operator: 'Тестовый оператор', ext: '6101',
    call_type: 'Исходящий', result: 'Разговор', talk_seconds: 42,
};
const fixture = { touches: { touches: [touch], total: 1 }, live: null };

const result = await esbuild.build({
    stdin: {
        contents: `
            import React from 'react';
            import { renderToStaticMarkup } from 'react-dom/server';
            import TouchesView, { ReportsModal, TouchesTable } from './src/components/cdr/TouchesView.jsx';
            export const renderView = (props) => renderToStaticMarkup(React.createElement(TouchesView, props));
            export const renderTable = (props) => renderToStaticMarkup(React.createElement(TouchesTable, props));
            export const renderReports = (props) => renderToStaticMarkup(React.createElement(ReportsModal, props));
        `,
        resolveDir: ROOT, loader: 'jsx',
    },
    bundle: true, write: false, format: 'cjs', platform: 'node', target: 'node18',
    jsx: 'transform', loader: { '.jsx': 'jsx', '.js': 'jsx' },
    external: ['react', 'react-dom', 'lucide-react'], logLevel: 'silent',
    plugins: [{
        name: 'seed-touches-responses',
        setup(build) {
            build.onResolve({ filter: /^axios$/ }, () => ({ path: 'axios', namespace: 'stub' }));
            build.onLoad({ filter: /.*/, namespace: 'stub' }, () => ({
                contents: 'export default { get() { throw new Error("Unexpected network request"); } };',
            }));
            build.onLoad({ filter: /(?:TouchesView|LivePanel)\.jsx$/ }, ({ path }) => {
                const source = readFileSync(path, 'utf8');
                const isView = path.endsWith('TouchesView.jsx');
                assert.ok(source.includes(SEED), 'изменилось начальное состояние data — обновите подмену');
                return {
                    contents: source.replace(SEED,
                        `const [data, setData] = useState(__TOUCHES_TEST__.${isView ? 'touches' : 'live'});`)
                        // Вспомогательную таблицу открываем только в тестовой сборке.
                        + (isView ? '\nexport { TouchesTable };' : ''),
                    loader: 'jsx',
                };
            });
        },
    }],
});
const module = { exports: {} };
new Function('module', 'exports', 'require', '__TOUCHES_TEST__', result.outputFiles[0].text)
    (module, module.exports, require, fixture);
const { renderView, renderTable, renderReports } = module.exports;

function tableMarkup(html) {
    const table = html.match(/<table\b[\s\S]*?<\/table>/)?.[0];
    assert.ok(table, 'отрисована таблица, а не начальный экран загрузки');
    assert.match(table, /<tbody[\s\S]*Тестовый оператор/);
    assert.match(table, /\+7 701 123 45 67/);
    return table;
}

for (const [name, live, canCall] of [
    ['с правом звонить', { me: { can_call: true, ext: '6101' }, calls: [], lines: [] }, true],
    ['без права звонить', { me: { can_call: false }, calls: [], lines: [] }, false],
    ['до ответа PBX', null, false],
]) {
    test(`TouchesView: непустая таблица ${name}`, () => {
        fixture.live = live;
        const table = tableMarkup(renderView({ apiBaseUrl: 'http://api.test' }));
        assert.equal(table.includes('aria-label="Позвонить"'), canCall);
    });
}

test('TouchesView: файлы раздела — за одной кнопкой «Отчёты»', () => {
    fixture.live = null;
    const html = renderView({ apiBaseUrl: 'http://api.test' });
    assert.match(html, /<button[^>]*>(?:<svg[\s\S]*?<\/svg>)?Отчёты<\/button>/);
    // Прежней отдельной кнопки выгрузки нет: она стала первым отчётом в окне.
    assert.doesNotMatch(html, /Выгрузить в Excel/);
});

/* Окно «Отчёты»: два отчёта с описанием, у каждого своя «Скачать». */
const reportsMarkup = (props) => renderReports({
    open: true, onClose: () => {}, onDownload: () => {},
    range: { from: '2026-11-02', to: '2026-11-10' }, total: 1840, filtersCount: 0, downloading: '',
    ...props,
});
// Кнопка целиком, не захватывая соседние; «выключена» — атрибут, а не класс disabled:opacity-50.
const downloadButtons = (html) => html.match(/<button(?:(?!<button)[\s\S])*?(?:Скачать|Готовим…)<\/button>/g) || [];
const isOff = (button) => / disabled=""/.test(button);

test('ReportsModal: оба отчёта с описанием и периодом раздела', () => {
    const html = reportsMarkup();
    assert.match(html, /<h3[^>]*>Отчёты<\/h3>/);
    // Период не выбирается заново — назван тот, что стоит на экране раздела.
    assert.match(html, /Период: /);
    assert.match(html, />Касания<\/div>/);
    assert.match(html, />Отчёт по входу<\/div>/);
    assert.match(html, /без автообзвона/);
    const buttons = downloadButtons(html);
    assert.equal(buttons.length, 2);
    for (const button of buttons) assert.equal(isOff(button), false);
    // Подписей-оговорок нет, пока говорить не о чем.
    assert.doesNotMatch(html, /не действуют|ничего не попало/);
});

test('ReportsModal: пустую выгрузку не дать, а «Отчёт по входу» от фильтров не зависит', () => {
    const html = reportsMarkup({ total: 0, filtersCount: 2 });
    const [touchesButton, inboundButton] = downloadButtons(html);
    assert.equal(isOff(touchesButton), true);
    assert.equal(isOff(inboundButton), false);
    assert.match(html, /За этот период под фильтры ничего не попало\./);
    assert.match(html, /Фильтры раздела на этот отчёт не действуют\./);
});

test('ReportsModal: пока собирается один файл, второй не начать', () => {
    const [touchesButton, inboundButton] = downloadButtons(reportsMarkup({ downloading: 'inbound' }));
    assert.match(touchesButton, /Скачать/);
    assert.equal(isOff(touchesButton), true);
    assert.match(inboundButton, /Готовим…/);
    assert.equal(isOff(inboundButton), true);
});

test('TouchesTable: «в Syntony» — текстом без ссылки, «в amoCRM» — ссылкой на сделку', () => {
    const missed = { ...touch, call_type: 'Входящий (не приняли)', result: 'Занято', talk_seconds: 0 };
    const table = tableMarkup(renderTable({
        touches: [
            { ...missed, linkedid: 'syn', amo_state: 'sent', missed_crm: 'syntony', amo_url: '' },
            { ...missed, linkedid: 'amo', amo_state: 'sent', missed_crm: 'amo', amo_lead_id: 57009999,
              amo_url: 'https://example.amocrm.ru/leads/detail/57009999' },
        ],
        total: 2, page: 1, pageCount: 1, onPage: () => {},
    }));
    assert.match(table, />в Syntony</);
    // Пустая ссылка открыла бы портал во второй вкладке.
    assert.doesNotMatch(table, /<a[^>]*href=""/);
    assert.match(table, /<a[^>]*href="https:\/\/example\.amocrm\.ru\/leads\/detail\/57009999"/);
});

test('TouchesTable: отсутствие pbx не мешает показать касания', () => {
    const table = tableMarkup(renderTable({
        touches: [touch], total: 1, page: 1, pageCount: 1, onPage: () => {},
    }));
    assert.doesNotMatch(table, /aria-label="Позвонить"/);
});

/* 15.12.2026, отдел продаж: «запись не открывается на сайте http://192.168.88.251/». Запись играет
   под своей строкой; у звонка без разговора слушать нечего — прочерк вместо кнопки. */
test('TouchesTable: запись открывается под своей строкой, а не ссылкой на АТС', () => {
    const rows = [
        { ...touch, linkedid: 'talk', has_recording: true, recording_url: 'http://192.168.88.251/recordings/a.wav' },
        { ...touch, linkedid: 'silent', has_recording: false, talk_seconds: 0, recording_url: 'http://192.168.88.251/recordings/b.wav' },
    ];
    const markup = (current) => renderTable({
        touches: rows, total: 2, page: 1, pageCount: 1, onPage: () => {},
        recording: { current, open() {}, close() {}, retry() {}, broken() {} },
    });
    const closed = markup(null);
    const table = tableMarkup(closed);
    assert.doesNotMatch(closed, /192\.168/, 'адреса АТС на экране нет');
    assert.equal((table.match(/aria-label="Слушать запись разговора"/g) || []).length, 1);
    assert.equal((table.match(/<td[^>]*><span class="text-slate-300">—<\/span><\/td><\/tr>/g) || []).length, 1,
        'у звонка без разговора в последней колонке прочерк, а не пустая клетка');
    assert.doesNotMatch(closed, /<audio/);
    const open = markup({ linkedid: 'talk', state: 'ready', url: 'https://storage.test/a.wav' });
    // Плеер — следующей строкой таблицы, на всю её ширину.
    assert.match(tableMarkup(open), /<\/tr><tr[^>]*><td colSpan="10"[^>]*>[\s\S]*?<audio[^>]*src="https:\/\/storage\.test\/a\.wav"/);
    /* Карточки телефона лежат на той же странице, их прячет CSS, — а спрятанный <audio autoPlay>
       звучит. Плеер обязан быть один, иначе запись играет дважды, с эхом. */
    assert.equal((open.match(/<audio/g) || []).length, 1);
});

/* Владелец 09.12.2026: «пропущенные без получателя». Под прочерком оператора — почему его нет,
   а не «номер не определён»: станция таким звонкам не звонила никому (cdr/no_operator.py).
   Карточка телефона повторяет ту же подпись. */
test('TouchesTable: у входящего без оператора — причина под прочерком, а не «номер не определён»', () => {
    const missed = {
        ...touch, operator: '', ext: '', call_type: 'Входящий (не приняли)', result: 'Сброс без разговора',
        talk_seconds: 0, no_operator_reason: 'Некого было звать — свободных операторов не было, ждал 58 с',
    };
    const before = {
        ...missed, linkedid: 'before-queue', call_type: 'Входящий (не дошёл до очереди)',
        result: 'Сброс до очереди', no_operator_reason: 'Положил трубку на приветствии, 9 с',
    };
    const html = renderTable({
        touches: [missed, before, { ...touch, linkedid: 'with-operator' }],
        total: 3, page: 1, pageCount: 1, onPage: () => {},
    });
    const table = html.match(/<table\b[\s\S]*?<\/table>/)?.[0] || '';
    assert.match(table, />некого было звать — свободных операторов не было, ждал 58 с</);
    assert.match(table, />положил трубку на приветствии, 9 с</);
    assert.match(table, /title="Некого было звать — свободных операторов не было, ждал 58 с"/);
    assert.doesNotMatch(table, /номер не определён/);
    // У строки с оператором подпись прежняя — внутренний номер.
    assert.match(table, />вн\. 6101</);
    // Карточки телефона — после таблицы: та же причина.
    const cards = html.slice(html.indexOf('</table>'));
    assert.match(cards, />некого было звать — свободных операторов не было, ждал 58 с</);
    assert.match(cards, />положил трубку на приветствии, 9 с</);
});
