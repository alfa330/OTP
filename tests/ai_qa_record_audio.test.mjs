/*
 * Запись звонка в карточке ИИ-оценки и в заявке «Маркетинга» (src/components/call_qa/RecordAudio.jsx).
 *
 * 15.12.2026, отдел продаж прислал снимок карточки: запись не загрузилась, а на плеере «0:00 / 1:16»
 * и ни слова почему. Ошибку плеер обязан назвать и дать повторить с той же секунды.
 *
 * Состояние плеера живёт внутри компонента, поэтому вместо React — его малая замена: хуки по порядку
 * вызова и дерево элементов объектами. Карточки рядом отрисовываются настоящим React.
 * Запуск: node --test tests/ai_qa_record_audio.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const esbuild = require('esbuild');
const ROOT = fileURLToPath(new URL('../', import.meta.url));
const source = (path) => readFileSync(new URL(`../src/${path}`, import.meta.url), 'utf8');

const bundle = esbuild.buildSync({
    entryPoints: [`${ROOT}src/components/call_qa/RecordAudio.jsx`],
    bundle: true, write: false, format: 'cjs', platform: 'node', target: 'node18',
    jsx: 'transform', external: ['react', 'lucide-react'], logLevel: 'silent',
}).outputFiles[0].text;

/** Компонент на малой замене React: render(props) рисует заново, состояние между рисовками живёт. */
function mount() {
    const slots = [];
    let at = 0;
    const react = {
        Fragment: 'fragment',
        createElement: (type, props, ...children) => ({ type, props: props || {}, children: children.flat().filter(Boolean) }),
        useRef(initial) { const i = at++; slots[i] ??= { current: initial }; return slots[i]; },
        useState(initial) { const i = at++; slots[i] ??= { value: initial }; return [slots[i].value, (next) => { slots[i].value = next; }]; },
        useEffect(run, deps) {
            const i = at++;
            if (!slots[i] || deps.some((dep, n) => dep !== slots[i][n])) { slots[i] = deps; run(); }
        },
    };
    const module = { exports: {} };
    new Function('module', 'exports', 'require', bundle)(module, module.exports, (name) => (
        name === 'react' ? { __esModule: true, default: react, ...react } : { RotateCcw: 'icon' }));
    const find = (node, type) => (node?.type === type ? node : (node?.children || []).map((c) => find(c, type)).find(Boolean));
    const textOf = (node) => (typeof node === 'string' ? node : (node?.children || []).map(textOf).join(''));
    return (props) => {
        at = 0;
        const tree = module.exports.default(props);
        return { audio: find(tree, 'audio'), button: find(tree, 'button'), text: textOf(tree).replace(/\s+/g, ' ').trim() };
    };
}

const element = (patch = {}) => ({
    currentTime: 0, calls: [],
    load() { this.calls.push('load'); this.currentTime = 0; },
    play() { this.calls.push('play'); return Promise.resolve(); },
    ...patch,
});

test('пока всё в порядке — только плеер, и сам он ничего не качает', () => {
    const view = mount()({ src: 'https://api.test/a/record.wav', label: 'Запись звонка 7', className: 'h-10' });
    assert.equal(view.text, '');
    assert.equal(view.button, undefined);
    const { props } = view.audio;
    assert.deepEqual([props.src, props.controls, props.preload, props['aria-label'], props.className],
        ['https://api.test/a/record.wav', true, 'none', 'Запись звонка 7', 'h-10']);
});

test('запись не загрузилась — об этом написано, «Повторить» продолжает с той же секунды', () => {
    const render = mount();
    const audioRef = { current: element({ currentTime: 41.5 }) };
    const props = { src: 'https://api.test/a/record.wav', label: 'Запись', audioRef };
    let view = render(props);
    assert.equal(view.audio.props.ref, audioRef, 'плеер нужен карточке: нажатие на реплику перематывает запись');

    view.audio.props.onError();
    view = render(props);
    assert.equal(view.text, 'Запись не загрузилась. Повторить');

    view.button.props.onClick();
    view = render(props);
    assert.equal(view.text, '', 'пока грузится заново, об ошибке не говорим');
    assert.deepEqual(audioRef.current.calls, ['load', 'play']);
    assert.equal(audioRef.current.currentTime, 0);
    view.audio.props.onLoadedMetadata();
    assert.equal(audioRef.current.currentTime, 41.5);

    // Дальше слушают как обычно: перемотка в начало и новая загрузка прежнюю секунду не возвращают.
    audioRef.current.currentTime = 3;
    view.audio.props.onLoadedMetadata();
    assert.equal(audioRef.current.currentTime, 3);

    view.audio.props.onError();
    assert.equal(render(props).text, 'Запись не загрузилась. Повторить', 'снова не вышло — снова сказано');
});

test('«Повторить» не падает, когда браузер отказался играть', async () => {
    const render = mount();
    const audioRef = { current: element({ play: () => Promise.reject(new Error('NotSupportedError')) }) };
    const props = { src: 'https://api.test/a/record.wav', audioRef };
    render(props).audio.props.onError();
    render(props).button.props.onClick();
    await new Promise((done) => { setTimeout(done, 5); });
    audioRef.current.play = () => undefined;        // старый Safari обещания не возвращает
    render(props).audio.props.onError();
    render(props).button.props.onClick();
});

test('другой звонок — чужая ошибка и чужая секунда не остаются', () => {
    const render = mount();
    const audioRef = { current: element({ currentTime: 20 }) };
    render({ src: 'a', audioRef }).audio.props.onError();
    render({ src: 'a', audioRef }).button.props.onClick();
    render({ src: 'a', audioRef }).audio.props.onError();
    render({ src: 'b', audioRef });
    const view = render({ src: 'b', audioRef });
    assert.equal(view.text, '');
    audioRef.current.currentTime = 0;
    view.audio.props.onLoadedMetadata();
    assert.equal(audioRef.current.currentTime, 0);
});

test('ни одна карточка с нашей записью не оставляет плеер без слов об ошибке', () => {
    for (const path of ['components/call_qa/CallReviewCard.jsx', 'components/call_qa/nontarget/NtLeadCard.jsx']) {
        const text = source(path);
        assert.match(text, /<RecordAudio [^>]*src=\{(call|item)\.audio_url\}/, path);
        assert.doesNotMatch(text, /<audio[^>]*audio_url/, path);
    }
    const journal = source('call_evaluation/main.jsx');
    assert.doesNotMatch(journal, /<audio[^>]*>\s*<source/, 'ошибку <source> браузер на <audio> не поднимает');
    for (const url of ['callEntry.audio_url', 'calibrationCall.audio_url', 'v.audio_url']) {
        const found = journal.split('\n').filter((line) => line.includes(`src={${url}}`));
        assert.equal(found.length, 1, url);
        assert.ok(found[0].includes('<EvaluationAudio') && found[0].includes(`refresh={() => ${url}}`), url);
    }
});
