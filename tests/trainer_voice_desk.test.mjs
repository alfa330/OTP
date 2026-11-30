import assert from 'node:assert/strict';
import test from 'node:test';
import { mkdirSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { buildSync } from 'esbuild';

/* Смена в среде Windows раздела «Тренажёр»: сценарий смены и выбор водителя. */

const loadDesk = async () => {
    const dir = fileURLToPath(new URL('../node_modules/.cache/voice-desk-test/', import.meta.url));
    mkdirSync(dir, { recursive: true });
    const outfile = join(dir, `desk-${process.pid}.mjs`);
    buildSync({
        stdin: {
            contents: "export { DESK_SCENARIO, pickDriver, launchFailure, newSeed, seedFor, TEST_SEED, saveCrmWork } from './VoiceDesk.jsx';",
            resolveDir: fileURLToPath(new URL('../src/components/trainer/', import.meta.url)),
            loader: 'jsx',
        },
        bundle: true, format: 'esm', platform: 'node', target: 'node18', outfile,
        packages: 'external', loader: { '.js': 'jsx', '.jsx': 'jsx', '.css': 'empty' },
        define: { 'import.meta.env': '{}' },
        logLevel: 'silent',
    });
    return import(pathToFileURL(outfile));
};

const desk = await loadDesk();

test('смена открывается сразу рабочим столом и не уходит с него на карточку итога', () => {
    const steps = desk.DESK_SCENARIO.steps;
    assert.equal(steps[0].screen, 'desk', 'первым шагом — вступительная карточка, а не рабочий стол');
    assert.ok(steps.every((step) => step.screen === 'desk'), 'после попытки рабочий стол сменяется карточкой');
    assert.equal(desk.DESK_SCENARIO.mode, 'call');
    assert.equal(desk.DESK_SCENARIO.stage, 'desktop');
    assert.equal(steps[0].action, 'finish_attempt');
});

test('случайный водитель — не тот же, что звонил только что', () => {
    const scenarios = [{ key: 'a' }, { key: 'b' }, { key: 'c' }];
    for (let i = 0; i < 30; i += 1) {
        const picked = desk.pickDriver(scenarios, 'b', () => i / 30);
        assert.notEqual(picked, 'b');
        assert.ok(['a', 'c'].includes(picked));
    }
    assert.equal(desk.pickDriver([{ key: 'only' }], 'only'), 'only', 'один водитель — звонит он');
    assert.equal(desk.pickDriver([], null), null);
});

test('дело водителя не пришло: без смены — окно с «Повторить» тем же выбором, во время смены — уведомление', () => {
    const first = desk.launchFailure(false, 'random', new Error('HTTP 404'));
    assert.deepEqual(Object.keys(first), ['failed'], 'первый звонок не открылся — а окна нет, экран пуст');
    assert.equal(first.failed.choice, 'random', '«Повторить» должен звать того же водителя (или снова случайного)');
    assert.match(first.failed.text, /HTTP 404/);

    const during = desk.launchFailure(true, 'cancel_calm', new Error('сеть'));
    assert.deepEqual(Object.keys(during), ['problem'], 'идущая смена закрылась бы окном ошибки');
    assert.match(during.problem, /Не удалось открыть дело водителя: сеть/);
});

test('у каждого звонка свой аккаунт водителя: seed — целое 2…2³¹−1, 1 — тестовый профиль', () => {
    assert.equal(desk.newSeed(() => 0), 2, 'случайный звонок получил seed тестового профиля');
    assert.equal(desk.newSeed(() => 0.999999999999), 2147483646);
    const seen = new Set(Array.from({ length: 200 }, () => desk.newSeed()));
    assert.ok(seen.size > 190, 'seed повторяются');
    for (const seed of seen) assert.ok(Number.isInteger(seed) && seed >= 2 && seed <= 2147483647);
    assert.equal(desk.TEST_SEED, 1);
    assert.equal(desk.seedFor('test'), 1);
    assert.ok(desk.seedFor('random') >= 2);
});

test('«Работа в CRM» уходит в журнал сессии звонка: те же пункты, что в окне разбора', async () => {
    const sent = [];
    const api = async (path, init) => { sent.push({ path, init }); return { ok: true, done: 1, total: 2 }; };
    const items = [
        { title: 'Нашёл водителя в «Учетных записях водителей»', ok: true, detail: 'поиск «77775551234»' },
        { title: 'Открыл карточку водителя', ok: false, detail: '' },
        { title: 'Категория', ok: null, detail: 'Водитель › Обычный водитель › Выплаты' },
    ];
    await desk.saveCrmWork(api, 77, items);
    assert.equal(sent.length, 1);
    assert.equal(sent[0].path, '/sessions/77/crm');
    assert.equal(sent[0].init.method, 'POST');
    assert.deepEqual(JSON.parse(sent[0].init.body).items, [
        { title: 'Нашёл водителя в «Учетных записях водителей»', ok: true, detail: 'поиск «77775551234»' },
        { title: 'Открыл карточку водителя', ok: false, detail: '' },
        { title: 'Категория', ok: null, detail: 'Водитель › Обычный водитель › Выплаты' },
    ]);
    // Трубку так и не сняли — сессии нет, сохранять не к чему; пунктов нет — тоже.
    assert.equal(desk.saveCrmWork(api, null, items), null);
    assert.equal(desk.saveCrmWork(api, 77, []), null);
    assert.equal(sent.length, 1);
});
