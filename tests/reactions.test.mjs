// Реакции «как в Telegram» на доске почёта (владелец 14.12.2026) и «собирание»
// номинаций: правила без браузера. Список реакций сверяет с сервером
// tests/test_honor_board.py (honor_board/reactions.py).
import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';

import {
    QUICK_COUNT, QUICK_REACTIONS, REACTIONS, STATIC_ONLY, applyReaction, formatCount, isAnimated, isReaction,
    myReaction, pickerSizing, quickReactions, reactionAnimation, reactionImage,
} from '../src/components/reactions/reactionCatalog.js';
import {
    collectedHint, lastWin, monthsPhrase, ordinalFeminine,
} from '../src/components/events/honorBoardMeta.js';

const publicFile = (path) => new URL(`../public/${path.replace(/^\//, '')}`, import.meta.url);

test('набор реакций: 72 стандартные Telegram без 🖕, у каждой есть картинка, у анимированных — анимация', () => {
    assert.equal(REACTIONS.length, 72);
    assert.equal(new Set(REACTIONS.map((item) => item.code)).size, REACTIONS.length);
    assert.ok(!REACTIONS.some((item) => item.emoji === '🖕' || item.code === '1f595'));
    for (const item of REACTIONS) {
        assert.ok(item.label, item.code);
        // Код — кодовые точки эмодзи через «_», как у Noto.
        const fromEmoji = [...item.emoji].map((char) => char.codePointAt(0).toString(16)).join('_');
        assert.equal(item.code, fromEmoji, item.emoji);
        assert.ok(existsSync(publicFile(reactionImage(item.code))), `нет картинки ${item.code}`);
        assert.equal(existsSync(publicFile(reactionAnimation(item.code))), isAnimated(item.code), `анимация ${item.code}`);
    }
    assert.ok(STATIC_ONLY.every(isReaction));
    assert.ok(existsSync(publicFile('reactions/LICENSE.txt')));
    // Анимации без выражений After Effects: облегчённый плеер их не исполняет.
    const dove = readFileSync(publicFile(reactionAnimation('1f54a_fe0f')), 'utf8');
    assert.ok(!dove.includes('"x":"'), 'у 🕊️ остались выражения');
});

test('быстрый ряд — семь реакций: свои недавние первыми, не больше трёх', () => {
    assert.deepEqual(quickReactions([]), QUICK_REACTIONS);
    assert.equal(QUICK_REACTIONS.length, QUICK_COUNT);
    assert.deepEqual(quickReactions(['1f921', '1f525', '1f47e', '1f984']),
        ['1f921', '1f525', '1f47e', '1f44f', '2764_fe0f', '1f3c6', '1f389']);
    assert.deepEqual(quickReactions(['нет-такой', '1f921']).slice(0, 2), ['1f921', '1f44f']);
});

test('своя реакция: та же — снять, другая — заменить, новая — в конец ряда', () => {
    const start = [
        { reaction: '1f44f', count: 2, mine: false },
        { reaction: '2764_fe0f', count: 1, mine: true },
    ];
    assert.equal(myReaction(start), '2764_fe0f');
    // Нажал свою — снял: кнопка с нулём уходит.
    assert.deepEqual(applyReaction(start, '2764_fe0f'), {
        sent: null, reactions: [{ reaction: '1f44f', count: 2, mine: false }],
    });
    // Нажал чужую — стала своей, прежняя своя ушла.
    assert.deepEqual(applyReaction(start, '1f44f'), {
        sent: '1f44f', reactions: [{ reaction: '1f44f', count: 3, mine: true }],
    });
    // Новая — в конец ряда, как упорядочивает сервер.
    assert.deepEqual(applyReaction(start, '1f525').reactions, [
        { reaction: '1f44f', count: 2, mine: false }, { reaction: '1f525', count: 1, mine: true },
    ]);
    assert.deepEqual(applyReaction([], '1f44d'), { sent: '1f44d', reactions: [{ reaction: '1f44d', count: 1, mine: true }] });
    assert.deepEqual(applyReaction(undefined, '1f44d').reactions, [{ reaction: '1f44d', count: 1, mine: true }]);
});

test('счётчик — как у Telegram, по-русски', () => {
    assert.equal(formatCount(0), '0');
    assert.equal(formatCount(999), '999');
    assert.equal(formatCount(1000), '1 тыс.');
    assert.equal(formatCount(1250), '1,2 тыс.');
    assert.equal(formatCount('12'), '12');
});

test('«уже вторая номинация» и месяцы по-русски', () => {
    assert.equal(ordinalFeminine(1), 'первая');
    assert.equal(ordinalFeminine(2), 'вторая');
    assert.equal(ordinalFeminine(4), 'четвёртая');
    assert.equal(ordinalFeminine(15), '15-я');
    assert.equal(monthsPhrase(['2026-10']), 'октябрь 2026');
    assert.equal(monthsPhrase(['2026-08', '2026-10']), 'август и октябрь 2026');
    assert.equal(monthsPhrase(['2025-12', '2026-08', '2026-09', '2026-10']), 'декабрь 2025, август, сентябрь и октябрь 2026');
    assert.equal(monthsPhrase(['мусор', null]), '');
    assert.equal(collectedHint({ count: 1, periods: ['2026-10'] }, 'Гуру продаж'), null);
    assert.equal(collectedHint(null, 'Гуру продаж'), null);
    assert.deepEqual(collectedHint({ count: 2, periods: ['2026-08', '2026-10'] }, 'Гуру продаж'), {
        count: 2, title: 'Уже вторая номинация «Гуру продаж»', months: 'Август и октябрь 2026',
    });
    assert.deepEqual(lastWin({ wins: [{ period: '2026-08', department: 'op' }, { period: '2026-10', department: 'szov' }] }),
        { period: '2026-10', department: 'szov' });
    assert.equal(lastWin({}), null);
});

test('панель реакций на телефоне целиком в экране: ряд из семи со стрелкой и сетка', () => {
    // Владелец 14.12.2026: «нужно сделать и адаптив для телефона» — ряд уезжал за правый край.
    for (const width of [320, 360, 375, 390, 414, 768, 1680]) {
        const { cell, columns, more } = pickerSizing(width, QUICK_COUNT);
        const room = width - 16;
        assert.ok(QUICK_COUNT * cell + 12 + more + 2 <= room, `быстрый ряд на ${width}`);
        assert.ok(columns * cell + 16 <= room, `сетка на ${width}`);
        assert.ok(cell >= 32 && cell <= 40 && columns >= 6 && columns <= 8, `пределы на ${width}`);
    }
    assert.deepEqual(pickerSizing(1680), { cell: 40, columns: 8, emoji: 30, more: 36 });
    assert.deepEqual(pickerSizing(320), { cell: 36, columns: 8, emoji: 27, more: 32 });
});
