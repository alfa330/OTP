import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFileSync, mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { pathToFileURL } from 'node:url';

const require = createRequire(import.meta.url);
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { build } = require('esbuild');
const cache = join(process.cwd(), 'node_modules/.cache/otp-tests');
mkdirSync(cache, { recursive: true });
const view = readFileSync('src/components/wazzup/WazzupChatsView.jsx', 'utf8');
// Пузырь — от своего объявления до следующего компонента файла (SegButton): плашка даты,
// что стояла между ними, переехала в ThreadScrollDate.jsx.
const bubbleStart = view.indexOf('const MessageBubble =');
const bubbleEnd = view.indexOf('const SegButton =', bubbleStart);
assert.ok(bubbleStart >= 0 && bubbleEnd > bubbleStart, 'MessageBubble не найден в WazzupChatsView.jsx');
const bubbleSource = view.slice(bubbleStart, bubbleEnd);
const outfile = join(cache, 'wazzup-message-bubble.mjs');
await build({ stdin: { contents: `
    import React from 'react';
    import { Headset, Ban, Clock3, Reply } from 'lucide-react';
    import MessageDeliveryStatus from './MessageDeliveryStatus';
    import ChatMessageText from './ChatMessageText';
    const MEDIA_LABELS={image:'Фото'};
    const MediaContent=()=>null;
    const lateDeliveryNote=()=>null;
    const fmtTime=()=> '12:34';
    ${bubbleSource}
    export default MessageBubble;
`, resolveDir: join(process.cwd(), 'src/components/wazzup'), loader: 'jsx' },
    outfile, bundle: true, platform: 'node', format: 'esm', external: ['react', 'lucide-react'] });
const { default: Bubble } = await import(pathToFileURL(outfile));
const find = (node, predicate) => {
    if (!node || typeof node !== 'object') return null;
    if (predicate(node)) return node;
    for (const child of React.Children.toArray(node.props?.children)) {
        const match = find(child, predicate); if (match) return match;
    }
    return null;
};
const msg = { messageId: 'synthetic', dt: '2026-10-08T12:34:00Z', type: 'text', text: 'Тест' };

test('checking disables duplicate clicks and candidates open an archive message without confirming the attempt', () => {
    const jumps = [];
    const pending = { ...msg, isEcho: true, clientMessageId: 'mine', status: 'unknown',
        local: { state: 'unknown', checkInFlight: true, error: 'Не подтверждено',
            candidates: [{ messageId: 'other', dt: msg.dt, status: 'read' }] } };
    const tree = Bubble.type({ msg: pending, onQuote: (id) => jumps.push(id) });
    const check = find(tree, (node) => node.type === 'button' && node.props.disabled === true);
    assert.ok(check);
    assert.equal(check.props.children, 'Проверяем…');
    const candidate = find(tree, (node) => node.type === 'button'
        && React.Children.toArray(node.props.children).includes('Посмотреть совпадение '));
    candidate.props.onClick();
    assert.deepEqual(jumps, ['other']);
    const markup = renderToStaticMarkup(React.createElement(Bubble, { msg: pending }));
    assert.match(markup, /Не подтверждено/);
    assert.match(markup, /прочитано/);
});

test('outgoing delivery uses gray/blue double checks, accessible labels and no visible status text or dot', () => {
    for (const [status, label, color] of [['delivered', 'Доставлено', 'text-slate-500'], ['read', 'Прочитано', 'text-sky-500']]) {
        const markup = renderToStaticMarkup(React.createElement(Bubble, { msg: { ...msg, isEcho: true, status } }));
        assert.match(markup, /bg-\[#dcf8c6\]/);
        assert.match(markup, /lucide-check-check/);
        assert.ok(markup.includes(`aria-label="${label}"`) && markup.includes(color));
        assert.doesNotMatch(markup, new RegExp(`>${label}<`));
        assert.doesNotMatch(markup, />·|· /);
    }
    const incoming = renderToStaticMarkup(React.createElement(Bubble, { msg: { ...msg, status: 'read' } }));
    assert.doesNotMatch(incoming, /lucide-check-check/);
});

test('a message still in the queue or just accepted by Wazzup shows one gray check, not a clock', () => {
    for (const [status, label] of [['queued', 'Отправляется'], ['pending', 'Принято Wazzup'], ['sent', 'Отправлено']]) {
        const markup = renderToStaticMarkup(React.createElement(Bubble, { msg: { ...msg, isEcho: true, status } }));
        assert.match(markup, /lucide-check(?!-)/, status);
        assert.doesNotMatch(markup, /lucide-clock|lucide-check-check/, status);
        assert.ok(markup.includes(`aria-label="${label}"`) && markup.includes('text-slate-500'), status);
    }
});

test('a reply is chosen only with the button next to the message: double click does nothing', () => {
    const replies = [];
    const tree = Bubble.type({ msg, onReply: (item) => replies.push(item) });
    assert.equal(find(tree, (node) => node.props?.onDoubleClick), null);
    find(tree, (node) => node.props?.['aria-label'] === 'Ответить на сообщение').props.onClick();
    assert.deepEqual(replies, [msg]);
    const deleted = Bubble.type({ msg: { ...msg, isDeleted: true }, onReply: (item) => replies.push(item) });
    assert.equal(find(deleted, (node) => node.props?.['aria-label'] === 'Ответить на сообщение'), null);
});

test('continuing an operator group hides only the author label and aligns the reply button with the bubble', () => {
    const outgoing = { ...msg, isEcho: true, authorName: 'Ядигаров Руслан', status: 'read' };
    const first = renderToStaticMarkup(React.createElement(Bubble, { msg: outgoing, onReply() {} }));
    const continuation = renderToStaticMarkup(React.createElement(Bubble, { msg: outgoing, showAuthor: false, onReply() {} }));
    assert.match(first, /Ядигаров Руслан/);
    assert.doesNotMatch(continuation, /Ядигаров Руслан|mt-6/);
    assert.match(continuation, /Тест/);
    assert.match(continuation, /lucide-check-check/);
    assert.match(continuation, /Ответить на сообщение/);
});

const buttonsOf = (node, found = []) => {
    if (!node || typeof node !== 'object') return found;
    if (node.type === 'button') found.push(node);
    React.Children.toArray(node.props?.children).forEach((child) => buttonsOf(child, found));
    return found;
};
const label = (button) => React.Children.toArray(button.props.children).join('');

test('a failed or unconfirmed own message offers one fix and one way out under the bubble, wired to the right action', () => {
    const local = (state, editable) => ({ ...msg, messageId: 'local:x', clientMessageId: 'x', isEcho: true,
        status: state, local: { state, error: 'Причина от сервера', pinned: false, editable } });
    for (const [state, editable, expected] of [
        ['failed', true, { Повторить: 'retry', Изменить: 'edit' }],
        ['failed', false, { Повторить: 'retry', Убрать: 'discard' }],
        ['unknown', false, { Проверить: 'retry', Убрать: 'discard' }]]) {
        const calls = [];
        const tree = Bubble.type({ msg: local(state, editable), onRetry: (id) => calls.push(['retry', id]),
            onEdit: (id) => calls.push(['edit', id]), onDiscard: (id) => calls.push(['discard', id]) });
        const row = find(tree, (node) => node.props?.['data-testid'] === 'wazzup-send-problem');
        assert.ok(row, `${state}: a problem row`);
        assert.equal(row.props.role, 'alert');
        const buttons = buttonsOf(row);
        assert.deepEqual(buttons.map(label), Object.keys(expected));
        buttons.forEach((button) => button.props.onClick());
        assert.deepEqual(calls, Object.values(expected).map((action) => [action, 'x']));
        assert.match(renderToStaticMarkup(React.createElement(Bubble, { msg: local(state, editable) })), /Причина от сервера/);
    }
    for (const state of ['queued', 'sending', 'sent']) {
        const tree = Bubble.type({ msg: { ...local(state, false), status: 'queued' } });
        assert.equal(find(tree, (node) => node.props?.['data-testid'] === 'wazzup-send-problem'), null, `${state}: no row`);
    }
    const queued = renderToStaticMarkup(React.createElement(Bubble, { msg: { ...local('sending', false), status: 'queued' } }));
    assert.match(queued, /aria-label="Отправляется"/);
});

const imageOutput = join(cache, 'wazzup-stable-image.mjs');
await build({ entryPoints: ['src/components/wazzup/ChatMessageImage.jsx'], outfile: imageOutput,
    bundle: true, platform: 'node', format: 'esm', external: ['lucide-react'],
    plugins: [{ name: 'image-state', setup(builder) {
        builder.onResolve({ filter: /^react$/ }, () => ({ path: 'react', namespace: 'image-state' }));
        builder.onLoad({ filter: /.*/, namespace: 'image-state' }, () => ({ contents:
            `export const useState=()=>[globalThis.__imageStatus,(value)=>globalThis.__imageStatus=value];
             export default {createElement:(...args)=>globalThis.__imageReact.createElement(...args)};` }));
    } }] });
const { default: ImagePreview } = await import(pathToFileURL(imageOutput));

test('image load and failure retain the same reserved box and do not use natural-size flow', () => {
    globalThis.__imageReact = React;
    globalThis.__imageStatus = 'loading';
    try {
        const entry = ImagePreview({ src: 'https://example.invalid/synthetic.png', onOpen() {} });
        const render = () => entry.type(entry.props);
        const initial = render();
        const image = find(initial, (node) => node.type === 'img');
        assert.match(initial.props.className, /aspect-\[4\/3\]/);
        assert.match(image.props.className, /absolute/);
        image.props.onLoad();
        assert.equal(render().props.className, initial.props.className);
        image.props.onError();
        assert.equal(render().props.className, initial.props.className);
        assert.notEqual(ImagePreview({ src: 'new.png' }).key, entry.key);
    } finally { delete globalThis.__imageReact; delete globalThis.__imageStatus; }
});
