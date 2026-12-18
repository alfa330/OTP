// Карточка звонка, 18.12.2026: выбор причины без «всего сразу» (reasonTree) и запрос прямо в карточке
// без отдельного окна (cardRequestDraft).
import assert from 'node:assert/strict';
import test from 'node:test';

import {
    leavesOf, levelAt, livePath, markMatches, nodesAlong, searchLeaves,
} from '../src/components/client_cards/reasonTree.js';
import { draftBlocks, mainButtonLabel, requestFields, requestedTopicKeys } from '../src/components/client_cards/cardRequestDraft.js';

const TREE = [
    { id: 1, title: 'Консультация', children: [{ id: 11, title: 'Адрес офиса', children: [] }] },
    { id: 2, title: 'Запрос', children: [
        { id: 21, title: 'L2 (ООЗ)', children: [
            { id: 211, title: 'Изменение статуса заказа', children: [
                { id: 2111, title: 'Завершение заказа', children: [] },
                { id: 2112, title: 'Отмена заказа', children: [] },
            ] },
        ] },
        { id: 22, title: 'Фин. отдел', children: [{ id: 221, title: 'Возврат комиссии', children: [] }] },
    ] },
    { id: 3, title: 'Предложение по улучшению', children: [] },
];

test('дерево причин: уровень на экране, путь и листья', () => {
    assert.deepEqual(levelAt(TREE, []).map((node) => node.id), [1, 2, 3]);
    assert.deepEqual(levelAt(TREE, [2, 21]).map((node) => node.id), [211]);
    assert.deepEqual(nodesAlong(TREE, [2, 21, 999]).map((node) => node.id), [2, 21]);
    // Ветку скрыли, пока оператор в ней, — путь обрывается на том, что осталось.
    assert.deepEqual(livePath(TREE, [2, 77, 211]), [2]);
    assert.deepEqual(leavesOf(TREE).map((item) => item.label), [
        'Консультация → Адрес офиса', 'Запрос → L2 (ООЗ) → Изменение статуса заказа → Завершение заказа',
        'Запрос → L2 (ООЗ) → Изменение статуса заказа → Отмена заказа', 'Запрос → Фин. отдел → Возврат комиссии',
        'Предложение по улучшению',
    ]);
});

test('поиск по всем уровням: слова где угодно в ветке, сначала — в названии самой причины', () => {
    assert.deepEqual(searchLeaves(TREE, 'заверш').map((item) => item.branch.at(-1).id), [2111]);
    // «заказ» есть в названии обеих причин ветки — по алфавиту; ветка «Изменение статуса заказа» не в счёт.
    assert.deepEqual(searchLeaves(TREE, 'заказ').map((item) => item.branch.at(-1).id), [2111, 2112]);
    // Слово только в ветке — тоже находится, но ниже совпавших названием.
    assert.deepEqual(searchLeaves(TREE, 'ооз').map((item) => item.branch.at(-1).id), [2111, 2112]);
    assert.deepEqual(searchLeaves(TREE, 'фин возврат').map((item) => item.branch.at(-1).id), [221]);
    assert.deepEqual(searchLeaves(TREE, '   '), []);
    assert.deepEqual(markMatches('Завершение заказа', 'заверш'), [{ text: 'Заверш', hit: true }, { text: 'ение заказа', hit: false }]);
    assert.deepEqual(markMatches('Ёлка', 'елк'), [{ text: 'Ёлк', hit: true }, { text: 'а', hit: false }]);
});

const DESTINATIONS = [
    { id: 7, title: 'L2 (ООЗ)', is_active: true, category_ids: [21], types: [
        { id: 70, title: 'Изменение статуса заказа', is_active: true, category_ids: [211], fields: [], order_required: true },
    ] },
    { id: 8, title: 'Фин. отдел', is_active: true, category_ids: [22], types: [] },
];
const PICKED = { category_id: 2, subcategory_id: 2111, title: 'Запрос', path: ['Запрос', 'L2 (ООЗ)', 'Изменение статуса заказа', 'Завершение заказа'] };
const ADVICE = { category_id: 1, subcategory_id: 11, title: 'Консультация', path: ['Консультация', 'Адрес офиса'] };

test('запрос в карточке: блок по причине, которую решает другой отдел; повторно — нет', () => {
    const blocks = draftBlocks({ topics: [ADVICE, PICKED], categories: TREE, destinations: DESTINATIONS });
    assert.equal(blocks.length, 1);
    assert.deepEqual([blocks[0].key, blocks[0].destinationId, blocks[0].typeId, blocks[0].routedBy],
        ['2:2111', 7, 70, 'Изменение статуса заказа']);
    // По этой причине запрос из карточки уже ушёл — второй не предлагается.
    const sent = [{ id: 5, topic_category_id: 2, topic_subcategory_id: 2111 }];
    assert.deepEqual([...requestedTopicKeys(sent)], ['2:2111']);
    assert.equal(draftBlocks({ topics: [PICKED], categories: TREE, destinations: DESTINATIONS, requests: sent }).length, 0);
    // Оператор убрал предложенный — его нет; добавил свой — свой с отделом по умолчанию.
    assert.equal(draftBlocks({ topics: [PICKED], categories: TREE, destinations: DESTINATIONS, dismissed: ['2:2111'] }).length, 0);
    const manual = draftBlocks({ topics: [], categories: TREE, destinations: DESTINATIONS, manual: ['manual:1'], defaultDestinationId: 8 });
    assert.deepEqual([manual[0].key, manual[0].destinationId, manual[0].topic], ['manual:1', 8, null]);
    // Правки оператора живут по ключу блока.
    const edited = draftBlocks({ topics: [PICKED], categories: TREE, destinations: DESTINATIONS,
        edits: { '2:2111': { destinationId: 8, typeId: null, orderNumber: '42' } } });
    assert.deepEqual([edited[0].destinationId, edited[0].typeId, edited[0].orderNumber], [8, null, '42']);
});

test('запрос в карточке: что уходит серверу и подпись главной кнопки', () => {
    const [block] = draftBlocks({ topics: [PICKED], categories: TREE, destinations: DESTINATIONS,
        edits: { '2:2111': { orderNumber: ' 4815 ', values: { f1: 'серая' } } } });
    const type = DESTINATIONS[0].types[0];
    assert.deepEqual(requestFields(block, { cardId: 3, comment: '  Кнопка серая  ', type }), {
        card_id: 3, destination_id: 7, type_id: 70, body: 'Кнопка серая', order_number: '4815',
        fields: '{"f1":"серая"}', topic: '{"category_id":2,"subcategory_id":2111}',
    });
    assert.equal(requestFields({ ...block, topic: null }, { cardId: 3, comment: 'x', type: null }).fields, '');
    assert.equal(mainButtonLabel([block], { status: 'open' }), 'Отправить и сохранить');
    assert.equal(mainButtonLabel([], { status: 'open' }), 'Сохранить карточку');
    assert.equal(mainButtonLabel([], { status: 'done' }), 'Сохранить изменения');
});
