// «Сбросить список» во вкладке «Операторы» (владелец, 04.12.2026: «я подключил им декабрь, но список всё ещё
// ноябрьский отображается, надо добавить возможность сбросить операторам их текущий список»). Чистая логика экрана
// (src/components/dial_list/operatorLists.js) и проводка: ручки, кнопки у обеих строк оператора, только сегодня и с
// правом правки.
//
// Запуск: node --test tests/dial_list_operator_lists.test.mjs

import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import {
    heldSummary, resetAllConfirm, resetButtonTitle, resetOneConfirm, resetResultText, withHeldLists,
} from '../src/components/dial_list/operatorLists.js';

const read = (path) => readFileSync(new URL(`../${path}`, import.meta.url), 'utf8');

const HELD = {
    department_id: 1, in_hand: 26,
    operators: [
        { operator_id: 11, operator_name: 'Оператор Первый', in_hand: 15 },
        { operator_id: 12, operator_name: 'Оператор Второй', in_hand: 11 },
        { operator_id: 900, operator_name: 'Без списка', in_hand: 0 },
    ],
};

test('«на руках» — у строк сводки за сегодня; кто держит список, но не звонил, — строкой с нулями в конце', () => {
    const rows = [
        { operator_id: 12, operator_name: 'Оператор Второй', done: 9, attempts: 9 },
        { operator_id: 13, operator_name: 'Оператор Третий', done: 2, attempts: 5 },
    ];
    const merged = withHeldLists(rows, HELD, { today: true });
    assert.deepEqual(merged.map((r) => [r.operator_id, r.in_hand]), [[12, 11], [13, 0], [11, 15]]);
    // Добавленная строка — нулями по всем числам сводки (строки оператора их читают), без живого статуса.
    const added = merged[2];
    assert.equal(added.operator_name, 'Оператор Первый');
    for (const key of ['issued', 'done', 'attempts', 'answered', 'talk_sec', 'failed', 'cancelled', 'successes',
        'auto_attempts', 'agreements', 'callbacks', 'wrapup_expired', 'sapar_successes']) {
        assert.equal(added[key], 0, key);
    }
    assert.equal(added.live_status, undefined);
    // Прочие поля строки не теряются; исходный массив не меняется.
    assert.equal(merged[0].done, 9);
    assert.equal(rows[0].in_hand, undefined);
});

test('за прошлый день и без ответа ручки — строки как были', () => {
    const rows = [{ operator_id: 12, done: 1 }];
    assert.equal(withHeldLists(rows, HELD, { today: false }), rows);
    assert.equal(withHeldLists(rows, null, { today: true }), rows);
    assert.equal(withHeldLists(rows, { operators: 'нет' }, { today: true }), rows);
    assert.deepEqual(withHeldLists(null, null, { today: true }), []);
    // id числом и строкой — один оператор (ответы разных ручек).
    assert.deepEqual(withHeldLists([{ operator_id: '11' }], HELD, { today: true }).map((r) => r.operator_id),
        ['11', 12]);
});

test('итог «на руках»: сколько операторов и водителей; мусор — нулём', () => {
    assert.deepEqual(heldSummary(HELD), { operators: 2, drivers: 26 });
    assert.deepEqual(heldSummary(null), { operators: 0, drivers: 0 });
    assert.deepEqual(heldSummary({ operators: [{ in_hand: -3 }, { in_hand: 'x' }, { in_hand: 2.7 }] }),
        { operators: 1, drivers: 2 });
});

test('тексты: подтверждения со склонением, подсказка, итог тостом', () => {
    assert.equal(resetButtonTitle(1), 'На руках 1 водитель — сбросить список');
    assert.equal(resetButtonTitle(3), 'На руках 3 водителя — сбросить список');
    assert.match(resetOneConfirm({ operator_name: 'Оператор Первый', in_hand: 15 }),
        /^Сбросить список: Оператор Первый\? 15 водителей вернутся в общий список.*Идущий звонок не прервётся\.$/);
    assert.match(resetOneConfirm({ operator_id: 7, in_hand: 1 }), /^Сбросить список: #7\? 1 водитель вернётся/);
    assert.match(resetAllConfirm(HELD), /^Сбросить списки всем операторам\? 26 водителей у 2 операторов вернутся/);
    assert.match(resetAllConfirm({ operators: [{ operator_id: 1, in_hand: 21 }] }), / 21 водитель у 1 оператора вернётся /);
    assert.equal(resetResultText({ released_rows: 62, kept_rows: 0 }, { all: true }),
        'Списки сброшены: 62 водителя вернулись в общий список');
    assert.equal(resetResultText({ released_rows: 1, kept_rows: 1 }),
        'Список сброшен: 1 водитель вернулся в общий список; 1 — у оператора до конца идущего звонка');
    assert.equal(resetResultText({ released_rows: 0, kept_rows: 0 }), 'Сбрасывать нечего: список уже пуст');
    assert.equal(resetResultText({}, { all: true }), 'Сбрасывать нечего: списки уже пусты');
});

test('проводка: ручки, только сегодня и с правом правки, кнопки у обеих строк, тост успеха', () => {
    const view = read('src/components/dial_list/DialListView.jsx');
    const tez = read('src/components/dial_list/TezAutodialPanels.jsx');
    const button = read('src/components/dial_list/ResetListButton.jsx');
    assert.match(view, /const canReset = canEdit && isToday && !reportsOnly && !!departmentId;/);
    assert.match(view, /\/api\/dial_list\/departments\/\$\{departmentId\}\/operators\/lists`/);
    assert.match(view, /\/api\/dial_list\/departments\/\$\{departmentId\}\/operators\/lists\/reset`/);
    assert.match(view, /body: JSON\.stringify\(all \? \{ all: true \} : \{ user_ids: \[target\.operator_id\] \}\)/);
    assert.match(view, /window\.confirm\(all \? resetAllConfirm\(held\) : resetOneConfirm\(target\)\)/);
    assert.match(view, /showToast\?\.\(resetResultText\(data, \{ all \}\), 'success'\)/);
    assert.match(view, /withHeldLists\(sortedRows, held, \{ today: canReset \}\)/);
    assert.match(view, /onReset: canReset \? resetLists : null/);
    assert.match(view, /\{canReset && heldNow\.drivers > 0 && \(/);
    // Обе строки оператора — удалённого КЦ и автообзвона — рисуют кнопку только при водителях на руках.
    for (const src of [view, tez]) {
        assert.match(src, /\{onReset && row\.in_hand > 0 && \(\s*<ResetListButton count=\{row\.in_hand\}/);
    }
    assert.match(button, /title=\{resetButtonTitle\(count\)\}/);
    assert.match(button, /disabled=\{busy \|\| disabled\}/);
});
