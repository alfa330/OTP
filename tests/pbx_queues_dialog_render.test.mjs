/*
 * Окно «Очереди станции» (src/components/cdr/QueuesDialog.jsx) на данных 06.12.2026: удалённый номер
 * 6764 стоит в очередях, а живой оператор — рядом. SSR не запускает эффекты, поэтому начальный ответ
 * /api/pbx/queues подставляется при сборке; компонент остаётся настоящим.
 * Запуск: node --test tests/pbx_queues_dialog_render.test.mjs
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

const member = (queue, label, ext, over = {}) => ({
    queue, label, interface: `Local/${ext}@from-queue/n`, ext, name: ext, membership: 'dynamic', status: 1,
    paused: false, paused_reason: '', calls_taken: 4, last_call_at: null, in_call: false, on_station: true,
    first_seen_at: null, operator: 'Оператор Один', direction: 'Основа', phone_online: true, missing: false, ...over,
});
const dead = (queue, label) => member(queue, label, '6764', {
    name: 'Uchebnyi Operator', operator: 'Неизвестный номер 6764', direction: '', status: 4, on_station: false,
    phone_online: false, missing: true,
});

const RESPONSE = {
    connector: { connected: true, online: true },
    guard: { mode: 'auto', chosen: 'auto', env: null, chosen_by: null, chosen_at: null,
             reported_at: '2026-12-07T04:01:00+00:00', error: null, directory: 419, directory_error: null },
    queues: [
        { queue: '3001', label: 'iTaxi', strategy: 'leastrecent', waiting: 1, members: 2, missing: 1, online: 1, paused: 0 },
        { queue: '3010', label: 'Центр регистрации', strategy: 'leastrecent', waiting: 2, members: 2, missing: 1, online: 1, paused: 0 },
    ],
    members: [dead('3001', 'iTaxi'), member('3001', 'iTaxi', '6739'),
              dead('3010', 'Центр регистрации'), member('3010', 'Центр регистрации', '6739')],
    log: [{ id: 1, at: '2026-12-07T09:01:00', action: 'removed', queue: '3010', label: 'Центр регистрации',
            interface: 'Local/6764@from-queue/n', ext: '6764', name: 'Uchebnyi Operator', membership: 'dynamic',
            message: 'номера 6764 нет на станции — убран из очереди', operator: 'Неизвестный номер 6764', by: null }],
    me: { can_manage_queues: true, can_set_queue_guard: true },
    now: '2026-12-07T09:05:00',
};

async function build(response) {
    const result = await esbuild.build({
        stdin: {
            contents: `
                import React from 'react';
                import { renderToStaticMarkup } from 'react-dom/server';
                import QueuesDialog from './src/components/cdr/QueuesDialog.jsx';
                export const render = (props) => renderToStaticMarkup(React.createElement(QueuesDialog, props));
            `,
            resolveDir: ROOT, loader: 'jsx',
        },
        bundle: true, write: false, format: 'cjs', platform: 'node', target: 'node18',
        jsx: 'transform', loader: { '.jsx': 'jsx', '.js': 'jsx' },
        external: ['react', 'react-dom', 'lucide-react'], logLevel: 'silent',
        plugins: [{
            name: 'seed-queues-response',
            setup(b) {
                b.onResolve({ filter: /^axios$/ }, () => ({ path: 'axios', namespace: 'stub' }));
                b.onLoad({ filter: /.*/, namespace: 'stub' }, () => ({
                    contents: 'export default { get() { throw new Error("Unexpected network request"); } };',
                }));
                b.onLoad({ filter: /QueuesDialog\.jsx$/ }, ({ path }) => {
                    const source = readFileSync(path, 'utf8');
                    assert.ok(source.includes(SEED), 'изменилось начальное состояние data — обновите подмену');
                    return { contents: source.replace(SEED, `const [data, setData] = useState(${JSON.stringify(response)});`),
                             loader: 'jsx' };
                });
            },
        }],
    });
    const module = { exports: {} };
    new Function('module', 'exports', 'require', result.outputFiles[0].text)(module, module.exports, require);
    return module.exports.render;
}

const props = { open: true, onClose: () => {}, apiBaseUrl: '', headers: () => ({}), showToast: () => {} };

test('удалённый номер — тревога сверху с очередями и кнопкой «Убрать из всех очередей»', async () => {
    const html = (await build(RESPONSE))(props);
    assert.ok(html.includes('SIP 6764'), 'номер назван с подписью SIP');
    assert.ok(html.includes('номера нет на АТС, а очереди звонят ему'));
    assert.ok(html.includes('в 2 очередях: iTaxi, Центр регистрации'));
    assert.ok(html.includes('Убрать из всех очередей'));
    assert.ok(html.includes('Uchebnyi Operator'), 'незнакомый справочнику — именем станции');
});

test('сторож: режим словами, переключатель для глобального админа, время состава по Алматы', async () => {
    const html = (await build(RESPONSE))(props);
    assert.ok(html.includes('убирает лишние номера и ставит паузу по iCORE'));
    assert.ok(html.includes('Убирать сам') && html.includes('Только сообщать') && html.includes('Выключен'));
    assert.ok(html.includes('Состав на 09:01'));
    assert.ok(html.includes('номеров на станции 419'));
});

test('журнал сторожа и состав по номерам', async () => {
    const html = (await build(RESPONSE))(props);
    assert.ok(html.includes('Убран сторожем'));
    assert.ok(html.includes('6764 · Uchebnyi Operator'));
    assert.ok(html.includes('Оператор Один'));
    assert.ok(html.includes('номеров 2 · очередей 2'));
});

test('без прав — ни кнопок уборки, ни переключателя режима', async () => {
    const html = (await build({ ...RESPONSE, me: { can_manage_queues: false, can_set_queue_guard: false } }))(props);
    assert.ok(!html.includes('Убрать из всех очередей'));
    assert.ok(!html.includes('Только сообщать'), 'переключателя нет — подпись режима есть только в подсказке');
    assert.ok(html.includes('убирает лишние номера и ставит паузу по iCORE'));
});

test('старый коннектор и сбой справочника — сказано словами', async () => {
    const html = (await build({ ...RESPONSE, members: [], queues: [], log: [],
                                guard: { ...RESPONSE.guard, reported_at: null, directory_error: 'база станции: timeout' } }))(props);
    assert.ok(html.includes('нужен коннектор 2.1'));
    assert.ok(html.includes('сторож ничего не убирает: база станции: timeout'));
    assert.ok(html.includes('Сторож ещё ничего не делал'));
});

/* Кнопка «Очереди» в панели «Сейчас на линии» — только у сервера, который прислал queues_screen:
   фронт уходит в прод пушем раньше бэкенда, и у старого сервера кнопка открыла бы ошибку. */
async function buildPanel() {
    const result = await esbuild.build({
        stdin: {
            contents: `
                import React from 'react';
                import { renderToStaticMarkup } from 'react-dom/server';
                import LivePanel from './src/components/cdr/LivePanel.jsx';
                export const render = (props) => renderToStaticMarkup(React.createElement(LivePanel, props));
            `,
            resolveDir: ROOT, loader: 'jsx',
        },
        bundle: true, write: false, format: 'cjs', platform: 'node', target: 'node18',
        jsx: 'transform', loader: { '.jsx': 'jsx', '.js': 'jsx' },
        external: ['react', 'react-dom', 'lucide-react'], logLevel: 'silent',
        plugins: [{
            name: 'no-network',
            setup(b) {
                b.onResolve({ filter: /^axios$/ }, () => ({ path: 'axios', namespace: 'stub' }));
                b.onLoad({ filter: /.*/, namespace: 'stub' }, () => ({
                    contents: 'export default { get() { throw new Error("Unexpected network request"); } };',
                }));
            },
        }],
    });
    const module = { exports: {} };
    new Function('module', 'exports', 'require', result.outputFiles[0].text)(module, module.exports, require);
    return module.exports.render;
}

const panelProps = (data) => ({
    pbx: {
        data, closed: false, calls: [], connector: { connected: true, ami_connected: true, online: true },
        me: { can_call: false }, dialog: null, setDialog: () => {}, lines: [], lastPrefix: '',
        api: { apiBaseUrl: '', headers: () => ({}), showToast: () => {} },
    },
});

test('кнопка «Очереди» — только когда сервер сказал, что экран у него есть', async () => {
    const render = await buildPanel();
    assert.ok(render(panelProps({ calls: [], queues_screen: true })).includes('Очереди'));
    assert.ok(!render(panelProps({ calls: [] })).includes('Очереди'), 'старый сервер — кнопки нет');
});
