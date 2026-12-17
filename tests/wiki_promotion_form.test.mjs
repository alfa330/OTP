import assert from 'node:assert/strict';
import test from 'node:test';

import {
    draftFromPromotion, emptyPromotion, parksPhrase, periodPhrase, promotionDraftIssue,
    promotionPayload, promotionTabs, promotionsOf, rewardPhrase, toggled, whomPhrase, withSpaces,
} from '../src/components/wiki/promotionForm.js';

/* Форма акции: что уезжает на сервер, почему «Сохранить» погашена и какими словами
 * запись стоит в списке. Акции и парки выдуманы. */

const NAMES = { 1: 'iTaxi', 5: 'Global', 13: 'Eki Dongelek', 14: 'Tenge', 20: 'Новый' };
const VOCABULARY = {
    audience: [{ value: 'new', label: 'Новые' }, { value: 'returning', label: 'Отток' }],
    profiles: [{ value: 'courier_foot', label: 'Пешие курьеры' }, { value: 'courier_moto', label: 'Мото-курьеры' }],
};
const PROMO = {
    id: 3, title: 'Быстрый старт', condition: '20 поездок за 3 дня', reward_amount: 5000, reward_text: null,
    how_to_join: null, description: null, parks_mode: 'except', picked_park_ids: [13, 14], city_ids: [7],
    audience: ['new'], profiles: [], valid_from: '2026-08-01', valid_to: null, combinable_group: null,
    driver_text_ru: null, driver_text_kk: null, operator_notes: 'CRM', state: 'running',
};

test('запись → черновик → тело запроса: ничего не теряется и не выдумывается', () => {
    const payload = promotionPayload(draftFromPromotion(PROMO));
    assert.deepEqual(payload, {
        title: 'Быстрый старт', condition: '20 поездок за 3 дня', reward_amount: 5000, reward_text: null,
        how_to_join: null, description: null, parks_mode: 'except', picked_park_ids: [13, 14], city_ids: [7],
        audience: ['new'], profiles: [], starts_at: '2026-08-01', ends_at: null, combinable_group: null,
        driver_text_ru: null, driver_text_kk: null, operator_notes: 'CRM',
    });
    // Черновик — копия: правка формы не меняет строку списка под ней.
    const draft = draftFromPromotion(PROMO);
    draft.picked_park_ids.push(1);
    assert.deepEqual(PROMO.picked_park_ids, [13, 14]);
});

test('«Все» уезжает без списка парков, даже если раньше их выбирали', () => {
    const payload = promotionPayload({ ...draftFromPromotion(PROMO), parks_mode: 'all' });
    assert.deepEqual([payload.parks_mode, payload.picked_park_ids], ['all', []]);
});

test('чего не хватает — по одному и словами формы', () => {
    const draft = { ...emptyPromotion() };
    assert.equal(promotionDraftIssue(null), null);
    assert.equal(promotionDraftIssue(draft), 'Укажите название');
    draft.title = 'Акция';
    assert.equal(promotionDraftIssue(draft), 'Напишите, что сделать водителю');
    draft.condition = '10 поездок';
    assert.equal(promotionDraftIssue(draft), 'Укажите награду');
    draft.reward_amount = '0';
    assert.equal(promotionDraftIssue(draft), null);        // ноль — тоже сумма
    draft.parks_mode = 'only';
    assert.equal(promotionDraftIssue(draft), 'Выберите парки');
    draft.picked_park_ids = [1];
    draft.valid_from = '2026-12-30';
    draft.valid_to = '2026-12-01';
    assert.equal(promotionDraftIssue(draft), 'Окончание раньше начала');
    draft.valid_to = '2026-12-30';
    assert.equal(promotionDraftIssue(draft), null);        // акция на один день
});

test('сумма, срок и парки читаются одной строкой', () => {
    assert.equal(withSpaces('1000000'), '1\u00a0000\u00a0000');
    assert.equal(withSpaces('5 тыс'), '5');
    assert.equal(rewardPhrase(PROMO), '5\u00a0000\u00a0₸');
    assert.equal(rewardPhrase({ reward_amount: 5000, reward_text: 'тому, кто привёл' }), '5\u00a0000\u00a0₸ тому, кто привёл');
    assert.equal(periodPhrase(PROMO), 'с 01.08.26');
    assert.equal(periodPhrase({ valid_from: '2026-11-26', valid_to: '2026-12-30' }), '26.11.26 – 30.12.26');
    assert.equal(periodPhrase({ valid_to: '2026-12-30' }), 'по 30.12.26');
    assert.equal(periodPhrase({}), null);
    assert.equal(parksPhrase(PROMO, NAMES), 'Все, кроме Eki Dongelek, Tenge');
    assert.equal(parksPhrase({ parks_mode: 'all', picked_park_ids: [] }, NAMES), 'Все парки');
    assert.equal(parksPhrase({ parks_mode: 'only', picked_park_ids: [1] }, NAMES), 'Только iTaxi');
    assert.equal(parksPhrase({ parks_mode: 'only', picked_park_ids: [1, 5, 13, 14] }, NAMES), 'Только 4 парков');
    assert.equal(parksPhrase({ parks_mode: 'only', picked_park_ids: [99] }, NAMES), 'Парки в архиве');
    assert.equal(whomPhrase({ audience: ['new'], profiles: ['courier_foot', 'courier_moto'] }, VOCABULARY),
                 'Новые · Пешие курьеры, Мото-курьеры');
    assert.equal(whomPhrase({ audience: ['new'] }, null), '');
});

test('вкладки: архив видит только тот, кто правит, и в нём же закончившиеся', () => {
    const items = [PROMO, { ...PROMO, id: 4, title: 'Позже', state: 'planned' },
        { ...PROMO, id: 5, title: 'Была', state: 'finished' }, { ...PROMO, id: 6, title: 'Убрана', state: 'archived' }];
    assert.deepEqual(promotionTabs(items, true).map((tab) => [tab.value, tab.count]),
                     [['running', 1], ['planned', 1], ['past', 2]]);
    assert.deepEqual(promotionTabs(items, false).map((tab) => tab.value), ['running', 'planned']);
    assert.deepEqual(promotionsOf(items, 'past').map((item) => item.id), [5, 6]);
    assert.deepEqual(promotionsOf(items, 'past', ' была ').map((item) => item.id), [5]);
    assert.deepEqual(promotionsOf(items, 'running', '20 ПОЕЗДОК').map((item) => item.id), [3]);
    assert.deepEqual(toggled(['new'], 'new'), []);
    assert.deepEqual(toggled(['new'], 'returning'), ['new', 'returning']);
});
