import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

import {
  ACCOUNT_STATUS_CLASSES, AUDIENCES, NO_ACCOUNT_LABEL, accountDates, accountOriginHint, accountOtherPhone,
  accountRowLines, accountStatusText, accountTitle, almatyToday, audienceLabel, audienceOfTopics, autoAccountId,
  autoPickWaitsForTez, branchIds, cardAccountStatus, pickBeforeTez, tezNotice,
  callerOptions, canAddTopic, cardAccountText, cardAudience, countReasons,
  errorText, eventIsForCall, filterCategories, flattenReasons, fmtClock,
  fmtDate, fmtSeconds, fmtShare, fmtSize, fmtTime, fmtWhen, isTopicPicked, looksLikeAccountLink, parseCallMessage,
  periodPreset, pickedInBranch, quoteOf, reasonAudiences, reasonFilterOptions, reasonLevelTitle, reasonsOfAudience,
  reportReasonGroups, reportReasonRows, saveLabel, senderColor, toggleTopic,
  topicLabel, topicsOfAudience, topicsPayload,
  uploadsProblem, wrapupLeft,
  isMine, requestBadge, requestTitle,
  AUDIENCE_GROUP_LABELS, CHANNEL_FILTERS,
  EMPTY_REQUEST_FILTERS, KIND_FILTERS, REQUEST_SORTS, activeFilterCount, appendRows, applyRequest, matchesStage,
  mergeRows, pageCursor, requestListParams, requestPerson, shiftCounts, shortTopic, stageFilters, stageParams,
} from '../src/components/client_cards/cardRules.js';

/* «Карточка клиента» (задача #335): правила экранов — страницы карточки в iCORE Phone
   (src/client_card_embed) и раздела портала (src/components/client_cards). Серверные
   правила — tests/test_client_cards.py. */

const source = (path) => readFileSync(new URL(path, import.meta.url), 'utf8');

// ─── Время: всегда по Алматы, какой бы пояс ни стоял на компьютере ───────────

test('время звонка показывается по Алматы', () => {
  // 09:05 UTC = 14:05 в Алматы.
  assert.equal(fmtTime('2026-11-12T14:05:00+05:00'), '14:05');
  assert.equal(fmtTime('2026-11-12T09:05:00Z'), '14:05');
  assert.equal(fmtDate('2026-11-12T23:30:00+05:00'), '12.11.2026');
  // 20:30 UTC 11-го — это уже 12-е в Алматы.
  assert.equal(fmtDate('2026-11-11T20:30:00Z'), '12.11.2026');
  assert.equal(fmtTime(''), '');
  assert.equal(fmtDate('не дата'), '');
});

test('«когда» — коротко для сегодня и вчера, с датой для остального', () => {
  const now = new Date('2026-11-12T10:00:00+05:00');
  assert.equal(fmtWhen('2026-11-12T09:15:00+05:00', now), '09:15');
  assert.equal(fmtWhen('2026-11-11T22:40:00+05:00', now), 'вчера 22:40');
  assert.equal(fmtWhen('2026-11-03T08:00:00+05:00', now), '03.11 08:00');
  assert.equal(fmtWhen('2025-12-31T23:59:00+05:00', now), '31.12.2025 23:59');
  assert.equal(fmtWhen(null, now), '');
  assert.equal(almatyToday(new Date('2026-11-11T20:30:00Z')), '2026-11-12');
});

test('отсчёт, длительность, доля и размер файла', () => {
  assert.equal(fmtClock(0), '0:00');
  assert.equal(fmtClock(65.9), '1:05');
  assert.equal(fmtClock(3725), '1:02:05');
  assert.equal(fmtClock(-5), '0:00');
  assert.equal(fmtSeconds(null), '—');
  assert.equal(fmtSeconds(45.4), '45 с');
  assert.equal(fmtSeconds(65), '1 мин 05 с');
  assert.equal(fmtShare(3, 8), '37,5 %');
  assert.equal(fmtShare(0, 8), '0,0 %');
  assert.equal(fmtShare(3, 0), '—');
  assert.equal(fmtSize(900), '1 КБ');
  assert.equal(fmtSize(860 * 1024), '860 КБ');
  assert.equal(fmtSize(13 * 1024 * 1024), '13,0 МБ');
});

// ─── Причины ─────────────────────────────────────────────────────────────────

const ORDERS = { id: 1, title: 'Заказы', children: [{ id: 11, title: 'Не приходят заказы' }, { id: 12, title: 'Отмена заказа' }] };
const MONEY = { id: 2, title: 'Выплаты', children: [] };
// Дерево из просьбы владельца: основная причина → подтема 1-го уровня → подтема 2-го уровня.
const FINISH = { id: 311, title: 'Не может завершить заказ', children: [] };
const ABORT = { id: 312, title: 'Не может отменить заказ', children: [] };
const ORDER_PROBLEM = { id: 31, title: 'Проблема с заказом', children: [FINISH, ABORT] };
const PAY = { id: 32, title: 'Вопрос по оплате', children: [] };
const ASK = { id: 3, title: 'Запрос', children: [ORDER_PROBLEM, PAY] };

test('причина выбирается и снимается повторным нажатием', () => {
  let topics = toggleTopic([], [ORDERS, ORDERS.children[0]]);
  assert.deepEqual(topics, [{ category_id: 1, subcategory_id: 11, title: 'Заказы', sub_title: 'Не приходят заказы',
    path: ['Заказы', 'Не приходят заказы'] }]);
  assert.equal(topicLabel(topics[0]), 'Заказы → Не приходят заказы');
  topics = toggleTopic(topics, [MONEY]);
  assert.equal(topicLabel(topics[1]), 'Выплаты');
  assert.equal(isTopicPicked(topics, [ORDERS, ORDERS.children[0]]), true);
  assert.equal(isTopicPicked(topics, [ORDERS, ORDERS.children[1]]), false);
  assert.equal(isTopicPicked(topics, [MONEY]), true);
  assert.equal(pickedInBranch(topics, ORDERS), 1);
  assert.deepEqual(topicsPayload(topics), [
    { category_id: 1, subcategory_id: 11 }, { category_id: 2, subcategory_id: null }]);
  topics = toggleTopic(topics, [ORDERS, ORDERS.children[0]]);
  assert.deepEqual(topics.map(topicLabel), ['Выплаты']);
  // Исходный список не меняется — React сравнивает по ссылке.
  const frozen = Object.freeze([]);
  assert.notEqual(toggleTopic(frozen, [MONEY]), frozen);
});

test('причина третьего уровня: серверу — основная причина и выбранная подтема, на экране — весь путь', () => {
  let topics = toggleTopic([], [ASK, ORDER_PROBLEM, FINISH]);
  assert.deepEqual(topics, [{ category_id: 3, subcategory_id: 311, title: 'Запрос',
    sub_title: 'Проблема с заказом → Не может завершить заказ',
    path: ['Запрос', 'Проблема с заказом', 'Не может завершить заказ'] }]);
  assert.equal(topicLabel(topics[0]), 'Запрос → Проблема с заказом → Не может завершить заказ');
  assert.deepEqual(topicsPayload(topics), [{ category_id: 3, subcategory_id: 311 }]);
  topics = toggleTopic(topics, [ASK, PAY]);
  // Счётчик свёрнутой ветки — по всем её уровням.
  assert.equal(pickedInBranch(topics, ASK), 2);
  assert.equal(pickedInBranch(topics, ORDER_PROBLEM), 1);
  assert.equal(pickedInBranch(topics, ABORT), 0);
  assert.equal(isTopicPicked(topics, [ASK, ORDER_PROBLEM, FINISH]), true);
  assert.equal(isTopicPicked(topics, [ASK, ORDER_PROBLEM, ABORT]), false);
  assert.deepEqual(toggleTopic(topics, [ASK, ORDER_PROBLEM, FINISH]).map(topicLabel), ['Запрос → Вопрос по оплате']);
  assert.deepEqual(branchIds(ASK), [3, 31, 311, 312, 32]);
  // Причина без поля path читается по title и sub_title.
  assert.equal(topicLabel({ title: 'Запрос', sub_title: 'Проблема с заказом → Не может завершить заказ' }),
    'Запрос → Проблема с заказом → Не может завершить заказ');
  assert.equal(topicLabel(null), '');
});

test('сверх предела причина не добавляется, а снять выбранную можно', () => {
  const full = [1, 2].map((id) => ({ category_id: id, subcategory_id: null, title: `К${id}`, sub_title: null }));
  assert.equal(canAddTopic(full, 2), false);
  assert.equal(toggleTopic(full, [{ id: 3, title: 'К3' }], 2), full);
  assert.equal(toggleTopic(full, [{ id: 2, title: 'К2' }], 2).length, 1);
  assert.equal(canAddTopic([], 2), true);
});

test('поиск по причинам: причина со всей веткой или только подходящие подтемы — на любой глубине', () => {
  const all = [ORDERS, MONEY, ASK];
  assert.equal(filterCategories(all, ''), all);
  assert.deepEqual(filterCategories(all, 'ЗАКАЗЫ').map((item) => item.title), ['Заказы']);
  assert.equal(filterCategories(all, 'заказы')[0].children.length, 2);
  const byChild = filterCategories(all, 'отмена');
  assert.deepEqual(byChild.map((item) => [item.title, item.children.map((sub) => sub.title)]), [['Заказы', ['Отмена заказа']]]);
  // Нашлась подтема 2-го уровня — остаётся только её ветка: Запрос → Проблема с заказом → она.
  const deep = filterCategories(all, 'завершить');
  assert.deepEqual(deep.map((item) => item.title), ['Запрос']);
  assert.deepEqual(deep[0].children.map((item) => [item.title, item.children.map((leaf) => leaf.title)]),
    [['Проблема с заказом', ['Не может завершить заказ']]]);
  // Нашлась середина ветки — она со всеми своими подтемами.
  assert.equal(filterCategories(all, 'проблема')[0].children[0].children.length, 2);
  assert.deepEqual(filterCategories(all, 'такого нет'), []);
  assert.deepEqual(filterCategories(null, 'x'), []);
  assert.equal(countReasons(all), 9);
  assert.equal(countReasons(null), 0);
});

test('дерево причин списком для фильтра журнала — с полным путём', () => {
  assert.deepEqual(flattenReasons([ASK, MONEY]).map((item) => [item.id, item.label, item.depth]), [
    [3, 'Запрос', 1],
    [31, 'Запрос → Проблема с заказом', 2],
    [311, 'Запрос → Проблема с заказом → Не может завершить заказ', 3],
    [312, 'Запрос → Проблема с заказом → Не может отменить заказ', 3],
    [32, 'Запрос → Вопрос по оплате', 2],
    [2, 'Выплаты', 1]]);
  assert.deepEqual(flattenReasons(undefined), []);
  assert.deepEqual([1, 2, 3].map(reasonLevelTitle), ['Основная причина', 'Подтема 1-го уровня', 'Подтема 2-го уровня']);
});

// Владелец, 13.11.2026: «разделение по причинам обращений — Клиент/Водитель… собственную ветку
// для каждой», и следом: «в ветку Клиент, Водитель нужно добавить 3 лицо».
const TRIP = { id: 5, title: 'Поездка', audience: 'client', children: [{ id: 51, title: 'Забыл вещи', audience: 'client', children: [] }] };
const CLIENT_ORDERS = { id: 6, title: 'Заказы', audience: 'client', children: [] };
const DRIVER_ORDERS = { ...ORDERS, audience: 'driver' };
const FOUND = { id: 8, title: 'Нашёл чужую вещь', audience: 'third', children: [] };
// MONEY без признака — из ответа сервера, который веток ещё не знает: ветка водителей.
const BRANCHES = [DRIVER_ORDERS, TRIP, MONEY, CLIENT_ORDERS, FOUND];

test('у водителей, клиентов и третьих лиц свои ветки причин', () => {
  assert.deepEqual(AUDIENCES.map((item) => [item.value, item.label]),
    [['driver', 'Водитель'], ['client', 'Клиент'], ['third', 'Третье лицо']]);
  assert.deepEqual(AUDIENCES.map((item) => `${item.whose} / ${item.many}`),
    ['водителя / водителей', 'клиента / клиентов', 'третьего лица / третьих лиц']);
  assert.equal(audienceLabel('client'), 'Клиент');
  assert.equal(audienceLabel('third'), 'Третье лицо');
  assert.equal(audienceLabel('none'), '');
  assert.deepEqual(reasonsOfAudience(BRANCHES, 'driver').map((item) => item.title), ['Заказы', 'Выплаты']);
  assert.deepEqual(reasonsOfAudience(BRANCHES, 'client').map((item) => item.title), ['Поездка', 'Заказы']);
  assert.deepEqual(reasonsOfAudience(BRANCHES, 'third').map((item) => item.title), ['Нашёл чужую вещь']);
  assert.deepEqual(reasonsOfAudience(BRANCHES, ''), []);
  assert.deepEqual(reasonsOfAudience(null, 'driver'), []);
  assert.deepEqual(reasonAudiences(BRANCHES), ['driver', 'client', 'third']);
  assert.deepEqual(reasonAudiences([TRIP]), ['client']);
  assert.deepEqual(reasonAudiences([]), []);

  // Аккаунт сменили — причины чужой ветки уходят. Остаются своя ветка, «Третье лицо» (оно
  // звонит по любому аккаунту) и причина, которой в справочнике уже нет.
  const picked = [
    { category_id: 1, subcategory_id: 11 }, { category_id: 5, subcategory_id: 51 }, { category_id: 8, subcategory_id: null },
    { category_id: 77, subcategory_id: null }];
  assert.deepEqual(topicsOfAudience(picked, BRANCHES, 'client').map((item) => item.category_id), [5, 8, 77]);
  assert.deepEqual(topicsOfAudience(picked, BRANCHES, 'driver').map((item) => item.category_id), [1, 8, 77]);
  assert.deepEqual(topicsOfAudience(null, BRANCHES, 'driver'), []);
  assert.equal(audienceOfTopics([{ category_id: 5, subcategory_id: 51 }], BRANCHES), 'client');
  assert.equal(audienceOfTopics([{ category_id: 2, subcategory_id: null }], BRANCHES), 'driver');
  assert.equal(audienceOfTopics([{ category_id: 8 }], BRANCHES), 'third');
  assert.equal(audienceOfTopics([], BRANCHES), '');
  assert.equal(audienceOfTopics([{ category_id: 77 }], BRANCHES), '');

  // Фильтр журнала: названия в ветках повторяются («Заказы» есть в двух) — в подписи сказано, чья.
  assert.deepEqual(reasonFilterOptions(BRANCHES).map((item) => [item.id, item.label]), [
    [1, 'Водитель · Заказы'], [11, 'Водитель · Заказы → Не приходят заказы'], [12, 'Водитель · Заказы → Отмена заказа'],
    [2, 'Водитель · Выплаты'],
    [5, 'Клиент · Поездка'], [51, 'Клиент · Поездка → Забыл вещи'], [6, 'Клиент · Заказы'],
    [8, 'Третье лицо · Нашёл чужую вещь']]);
  // Причины только в одной ветке — подпись без приставки.
  assert.deepEqual(reasonFilterOptions([DRIVER_ORDERS]).map((item) => item.label),
    ['Заказы', 'Заказы → Не приходят заказы', 'Заказы → Отмена заказа']);
  assert.deepEqual(reasonFilterOptions(undefined), []);

  // Отчёт: ветки своими группами в постоянном порядке; ветки без обращений в отчёте нет.
  const report = [
    { id: 5, title: 'Поездка', audience: 'client', count: 9, own: 9, children: [] },
    { id: 8, title: 'Нашёл чужую вещь', audience: 'third', count: 5, own: 5, children: [] },
    { id: 1, title: 'Заказы', audience: 'driver', count: 4, own: 4, children: [] },
    { id: 6, title: 'Заказы', audience: 'client', count: 2, own: 2, children: [] }];
  assert.deepEqual(reportReasonGroups(report).map((group) => [group.label, group.categories.map((item) => item.id)]),
    [['Водитель', [1]], ['Клиент', [5, 6]], ['Третье лицо', [8]]]);
  assert.deepEqual(reportReasonGroups([report[0]]).map((group) => group.audience), ['client']);
  assert.deepEqual(reportReasonGroups(null), []);
});

test('кто звонит: ветка аккаунта, третье лицо по чужому аккаунту, выбор оператора без аккаунта', () => {
  const values = (options) => options.map((item) => item.value);
  // С аккаунтом — он сам или третье лицо; чужая ветка (клиент у водителя) не предлагается.
  assert.deepEqual(values(callerOptions(BRANCHES, 'driver')), ['driver', 'third']);
  assert.deepEqual(values(callerOptions(BRANCHES, 'client')), ['client', 'third']);
  // У третьих лиц причин не заведено — выбирать не из чего, переключателя не будет.
  const noThird = BRANCHES.filter((node) => node.audience !== 'third');
  assert.deepEqual(values(callerOptions(noThird, 'driver')), ['driver']);
  // Ветка аккаунта предлагается, даже если причин в ней ещё нет: оператор увидит, что их не завели.
  assert.deepEqual(values(callerOptions([TRIP, FOUND], 'driver')), ['driver', 'third']);
  // «Аккаунта нет» — любая ветка, где причины есть.
  assert.deepEqual(values(callerOptions(BRANCHES)), ['driver', 'client', 'third']);
  assert.deepEqual(values(callerOptions(noThird, '')), ['driver', 'client']);
  assert.deepEqual(values(callerOptions([TRIP])), ['client']);
  assert.deepEqual(callerOptions(null), []);

  const audience = (accountKind, extra = {}) => cardAudience({
    options: callerOptions(BRANCHES, accountKind), categories: BRANCHES, accountKind, topics: [], ...extra });
  // Аккаунт выбран — открыта его ветка; оператор переключил — открыта «Третье лицо».
  assert.equal(audience('driver'), 'driver');
  assert.equal(audience('client'), 'client');
  assert.equal(audience('driver', { picked: 'third' }), 'third');
  // Названный звонящий, которого этому аккаунту не предлагают, не считается.
  assert.equal(audience('driver', { picked: 'client' }), 'driver');
  // Карточку открыли снова: ветка — по уже выбранной причине.
  assert.equal(audience('driver', { topics: [{ category_id: 8, subcategory_id: null }] }), 'third');
  assert.equal(audience('driver', { topics: [{ category_id: 8 }], picked: 'driver' }), 'driver');
  // «Аккаунта нет»: пока оператор не назвал, кто звонит, ветки нет — заранее ничего не выбрано.
  assert.equal(audience(''), '');
  assert.equal(audience('', { picked: 'client' }), 'client');
  assert.equal(audience('', { topics: [{ category_id: 5, subcategory_id: 51 }] }), 'client');
  // Причины заведены в одной ветке — она и открыта, спрашивать не о чем.
  assert.equal(cardAudience({ options: callerOptions([TRIP]), categories: [TRIP], topics: [] }), 'client');
  assert.equal(cardAudience({ options: [], categories: [], topics: [] }), '');
});

test('отчёт по причинам: ветка раскрывается уровень за уровнем, «без подтемы» — своей строкой', () => {
  const report = [{ id: 3, title: 'Запрос', count: 9, own: 0, children: [
    { id: 31, title: 'Проблема с заказом', count: 7, own: 2, children: [
      { id: 311, title: 'Не может завершить заказ', count: 4, own: 4, children: [] },
      { id: 312, title: 'Не может отменить заказ', count: 1, own: 1, children: [] }] },
    { id: 32, title: 'Вопрос по оплате', count: 3, own: 3, children: [] }] },
  { id: 2, title: 'Выплаты', count: 1, own: 1, children: [] }];
  const rows = (open) => reportReasonRows(report, (id) => open.includes(id)).map((row) => [row.title, row.count, row.depth]);
  assert.deepEqual(rows([]), [['Запрос', 9, 0], ['Выплаты', 1, 0]]);
  assert.deepEqual(rows([3]), [['Запрос', 9, 0], ['Проблема с заказом', 7, 1], ['Вопрос по оплате', 3, 1], ['Выплаты', 1, 0]]);
  assert.deepEqual(rows([3, 31]), [['Запрос', 9, 0], ['Проблема с заказом', 7, 1], ['Не может завершить заказ', 4, 2],
    ['Не может отменить заказ', 1, 2], ['без подтемы', 2, 2], ['Вопрос по оплате', 3, 1], ['Выплаты', 1, 0]]);
  // Раскрыта только подтема без раскрытой причины над ней — её строк не видно.
  assert.deepEqual(rows([31]), rows([]));
  const [root, , leaf] = reportReasonRows(report, () => true);
  assert.equal(root.hasChildren && root.open, true);
  assert.equal(leaf.hasChildren, false);
  // Причина без подтем не раскрывается, а её own строкой не дублируется.
  assert.deepEqual(reportReasonRows([report[1]], () => true).map((row) => row.title), ['Выплаты']);
  assert.deepEqual(reportReasonRows(null, () => true), []);
});

// ─── Аккаунт ─────────────────────────────────────────────────────────────────

test('подпись аккаунта и подсказка о ссылке', () => {
  assert.equal(accountTitle({ full_name: ' Иванов Иван ', tez_id: 12345 }), 'Иванов Иван · ID 12345');
  assert.equal(accountTitle({ full_name: null, tez_id: 67890 }), 'ID 67890');
  assert.equal(accountTitle(null), '');
  // Новая админка — примеры владельца 18.12.2026, и как их копируют на самом деле.
  assert.equal(looksLikeAccountLink('https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A70001&view=overview'), true);
  assert.equal(looksLikeAccountLink('https://tez-admin.tezapp.org/#/passengers?detail=passenger%3A300001&view=overview'), true);
  assert.equal(looksLikeAccountLink(' tez-admin.tezapp.org/#/passengers?detail=passenger:300002&view=orders '), true);
  assert.equal(looksLikeAccountLink('https://tez-admin.tezapp.org/#/show-driver?view=overview&detail=driver%3A70003'), true);
  assert.equal(looksLikeAccountLink('https://tez-admin.tezapp.org/'), false);
  assert.equal(looksLikeAccountLink('https://tez-admin.tezapp.org/#/orders?detail=order%3A5'), false);
  assert.equal(looksLikeAccountLink('https://tez-admin.tezapp.org.evil.example/#/show-driver?detail=driver%3A1'), false);
  assert.equal(looksLikeAccountLink('https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A1 и текст'), false);
  // Прежняя админка (владелец, 12.11.2026).
  assert.equal(looksLikeAccountLink('https://admin.tezapp.org/admin/drivers/12345'), true);
  assert.equal(looksLikeAccountLink('https://admin.tezapp.org/admin/clients/67890'), true);
  assert.equal(looksLikeAccountLink(' admin.tezapp.org/admin/drivers/12345/edit?tab=1 '), true);
  assert.equal(looksLikeAccountLink('https://admin.tezapp.org/admin/orders/5'), false);
  assert.equal(looksLikeAccountLink('https://example.com/admin/drivers/5'), false);
  assert.equal(looksLikeAccountLink('12345'), false);
});

test('единственный привязанный аккаунт подставляется сам, несколько — выбирает оператор', () => {
  const open = { status: 'open', account_id: null };
  assert.equal(autoAccountId(open, [{ id: 7 }]), 7);
  assert.equal(autoAccountId(open, [{ id: 7 }, { id: 8 }]), null);
  assert.equal(autoAccountId(open, []), null);
  assert.equal(autoAccountId({ status: 'open', account_id: 9 }, [{ id: 7 }]), null);
  assert.equal(autoAccountId({ status: 'done', account_id: null }, [{ id: 7 }]), null);
  assert.equal(autoAccountId(null, [{ id: 7 }]), null);
});

test('строка аккаунта: статус из Тез, дата удаления, номер из профиля, даты у выбранного', () => {
  const phone = '77012345678';
  const verified = { status: 'verified', status_text: 'Проверен', status_tone: 'slate', phone, phone_text: '+7 701 234-56-78' };
  assert.equal(accountStatusText(verified), 'Проверен');
  // Удалённый — с датой удаления (по Алматы); без даты — одной подписью.
  const deleted = { status: 'deleted', status_text: 'Удалён', status_tone: 'red', deleted_at: '2026-10-01T12:00:00+05:00' };
  assert.equal(accountStatusText(deleted), 'Удалён 01.10.2026');
  assert.equal(accountStatusText({ status: 'deleted', status_text: 'Удалён' }), 'Удалён');
  assert.equal(accountStatusText({ status: 'deleted', deleted_at: '2026-10-01T12:00:00+05:00' }), 'Удалён 01.10.2026');
  assert.equal(accountStatusText({}), '');
  assert.equal(accountStatusText(null), '');
  // Красным и жёлтым — только то, что надо заметить; у нормы класса нет.
  assert.match(ACCOUNT_STATUS_CLASSES.red, /text-rose-600/);
  assert.match(ACCOUNT_STATUS_CLASSES.amber, /text-amber-700/);
  assert.equal(ACCOUNT_STATUS_CLASSES.slate, undefined);

  // Номер из профиля показываем, только когда звонят не с него.
  assert.equal(accountOtherPhone(verified, phone), '');
  const moved = { phone: '77059998877', phone_text: '+7 705 999-88-77' };
  assert.equal(accountOtherPhone(moved, phone), '+7 705 999-88-77');
  assert.equal(accountOtherPhone({ phone: '77059998877' }, phone), '+77059998877');
  assert.equal(accountOtherPhone({ phone: null }, phone), '');
  assert.equal(accountOtherPhone(moved, ''), '');

  // Регистрация и последняя поездка — когда профиль пришёл из Тез; частями, чтобы строка
  // в узком окне переносилась между ними, а не обрезалась.
  const known = { known: true, registered_at: '2026-11-05T14:03:11+05:00', last_order_at: '2026-11-10T18:41:00+05:00' };
  assert.deepEqual(accountDates(known), ['Регистрация 05.11.2026', 'последняя поездка 10.11.2026']);
  assert.deepEqual(accountDates({ ...known, last_order_at: null }), ['Регистрация 05.11.2026', 'поездок не было']);
  assert.deepEqual(accountDates({ known: true, registered_at: null, last_order_at: '2026-11-10T18:41:00+05:00' }),
    ['Последняя поездка 10.11.2026']);
  assert.deepEqual(accountDates({ known: true }), []);
  assert.deepEqual(accountDates({ ...known, known: false }), []);
  assert.deepEqual(accountDates(null), []);
  // Строки под именем: город и статус с тоном, номер профиля, если звонят не с него; даты — только
  // у выбранного, остальным строкам они выбрать не помогают.
  const profile = { ...known, city: 'Алматы', status: 'blocked', status_text: 'Заблокирован', status_tone: 'red',
    phone: '77059998877', phone_text: '+7 705 999-88-77' };
  assert.deepEqual(accountRowLines(profile, phone, true), {
    city: 'Алматы', status: 'Заблокирован', tone: 'red', otherPhone: '+7 705 999-88-77',
    dates: ['Регистрация 05.11.2026', 'последняя поездка 10.11.2026'] });
  assert.deepEqual(accountRowLines(profile, phone, false).dates, []);
  assert.deepEqual(accountRowLines({ status: 'verified', status_text: 'Проверен', phone }, phone), {
    city: '', status: 'Проверен', tone: 'slate', otherPhone: '', dates: [] });
  // Строка аккаунта рисуется по этому правилу, ничего не обрезая многоточием.
  const row = source('../src/client_card_embed/CallCard.jsx');
  const rowBody = row.slice(row.indexOf('function AccountRow('), row.indexOf('function NoAccountRow('));
  assert.ok(rowBody.includes('accountRowLines(account, cardPhone, picked)'));
  assert.equal(rowBody.includes('truncate'), false);

  // Подсказка «откуда аккаунт у этого номера».
  const tezLink = { origin: 'tez' };
  assert.equal(accountOriginHint({ ...verified, link: tezLink }, phone), 'Найден в Тез по этому номеру');
  assert.match(accountOriginHint({ ...moved, link: tezLink }, phone), /^Найден в Тез по прежнему номеру/);
  assert.equal(accountOriginHint({ ...moved, link: { origin: 'manual', created_by_name: 'Анна Оператор',
    created_at: '2026-11-12T10:00:00+05:00' } }, phone), 'Привязан по ссылке оператора: Анна Оператор, 12.11.2026');
  assert.equal(accountOriginHint({ ...moved, link: { origin: 'manual' } }, phone), 'Привязан по ссылке оператора');
  assert.equal(accountOriginHint(verified, phone), '');
});

test('найденный в Тез по прежнему номеру сам не подставляется никогда — выбирает оператор', () => {
  const open = { status: 'open', account_id: null, phone: '77012345678' };
  const moved = { id: 7, phone: '77059998877', link: { origin: 'tez' }, last_used_at: null };
  assert.equal(autoAccountId(open, [moved]), null);
  // И когда по нему с этого номера обращались: обращение могло быть до смены номера, а номер — уже чужой.
  assert.equal(autoAccountId(open, [{ ...moved, last_used_at: '2026-11-12T10:00:00+05:00' }]), null);
  // Привязан ссылкой оператора: «звонит с другого номера» — это и есть привязка (задача #335, п. 2).
  assert.equal(autoAccountId(open, [{ ...moved, link: { origin: 'manual' } }]), 7);
  // Номер в профиле тот же (в том числе у удалённого) — подставляем.
  assert.equal(autoAccountId(open, [{ ...moved, phone: '77012345678' }]), 7);
  assert.equal(autoAccountId(open, [{ ...moved, phone: '77012345678', status: 'deleted' }]), 7);
});

test('под списком аккаунтов — что ответил Тез', () => {
  const found = { source: 'accounts', ok: true, error: null, driver_hint: null };
  const driver = { id: 7, kind: 'driver' };
  assert.equal(tezNotice(undefined, []), null);
  // Тез не ответил — предупреждение, а не «аккаунтов нет».
  assert.equal(tezNotice({ source: 'accounts', ok: false, error: 'TEZ APP не отвечает' }, []), 'failed');
  // Проверил номер, пусто — так и сказано; есть привязки — молчим.
  assert.equal(tezNotice(found, []), 'empty');
  assert.equal(tezNotice(found, [driver]), null);
  // Выбранный аккаунт от номера отвязали — он на экране отдельной строкой: «аккаунтов нет» было бы неправдой.
  assert.equal(tezNotice(found, [], driver), null);
  // Оператор отметил «Аккаунта нет» — решение принято, подсказывать нечего.
  assert.equal(tezNotice(found, [], null, true), null);
  // Сбой остаётся сбоем и при отметке: оператор должен видеть, что список не проверен.
  assert.equal(tezNotice({ source: 'accounts', ok: false, error: 'TEZ APP не принял запрос' }, [], null, true), 'failed');
  // Поиск выключен: по датам водителя — подсказка, пока водителя нет среди привязок.
  const hint = { source: 'first_orders', ok: true, error: null, driver_hint: { exists: true } };
  assert.equal(tezNotice(hint, []), 'driver');
  assert.equal(tezNotice(hint, [driver]), null);
  assert.equal(tezNotice({ ...hint, driver_hint: { exists: false } }, []), null);
  // Карточка передаёт в подсказку выбранный аккаунт и отметку; при сбое — «Проверить ещё раз».
  const card = source('../src/client_card_embed/CallCard.jsx');
  assert.ok(card.includes('<TezNotice tez={bundle.tez} accounts={accounts} account={account} noAccount={noAccount}'));
  assert.ok(card.includes('onRetry={onRetryTez && !tezPending ? onRetryTez : null}'));
  assert.ok(card.includes('Проверить ещё раз') && card.includes('не зарегистрирован — отметьте «Аккаунта нет»'));
});

test('при включённом поиске аккаунтов единственный аккаунт подставляется после ответа Тез', () => {
  assert.equal(autoPickWaitsForTez({ tez: { source: 'accounts' } }), true);
  // Поиска нет (выключен или нет ключа) — ждать нечего, подставляем сразу по привязкам номера.
  assert.equal(autoPickWaitsForTez({ tez: { source: 'first_orders' } }), false);
  assert.equal(autoPickWaitsForTez({ tez: { source: 'off' } }), false);
  assert.equal(autoPickWaitsForTez({}), false);
  assert.equal(autoPickWaitsForTez(null), false);
  // До ответа Тез — подстановка только при выключенном поиске.
  const one = { status: 'open', account_id: null, phone: '77012345678' };
  const linked = [{ id: 7, phone: '77012345678', link: { origin: 'manual' } }];
  assert.equal(pickBeforeTez({ tez: { source: 'accounts' } }, one, linked), null);
  assert.equal(pickBeforeTez({ tez: { source: 'first_orders' } }, one, linked), 7);
  assert.equal(pickBeforeTez(null, one, linked), 7);
  // Страница: первая подстановка — по этому правилу; Тез спрашивают и при звонке, и при открытии
  // черновика; подстановка помечена auto — сервер не перебьёт выбор оператора.
  const page = source('../src/client_card_embed/ClientCardEmbed.jsx');
  const between = (from, to) => page.slice(page.indexOf(from), page.indexOf(to));
  const openCall = between('const openCall = useCallback(', 'const handleCall = useCallback(');
  assert.ok(openCall.includes('pickBeforeTez(bootRef.current, data.card, data.accounts) ? await autoPick(data) : data'));
  assert.ok(openCall.includes('lookupTez(latest.card.id, deferred)'));
  const lookup = between('const lookupTez = useCallback(', 'const openCall = useCallback(');
  assert.ok(lookup.indexOf('api.lookup(cardId)') > 0 && lookup.indexOf('api.lookup(cardId)') < lookup.indexOf('autoPick(looked)'));
  assert.ok(lookup.includes('deferred && shown?.card?.id === cardId ? autoPick(shown) : null'));
  const pending = between('const openPending = useCallback(', 'const closeCard = useCallback(');
  assert.ok(pending.includes("if (data.card.status === 'open') lookupTez(id, autoPickWaitsForTez(bootRef.current))"));
  const pick = between('const autoPick = useCallback(', 'const lookupTez = useCallback(');
  assert.ok(pick.includes('api.chooseAccount(data.card.id, accountId, { auto: true })'));
  assert.ok(source('../src/components/client_cards/cardsApi.js').includes('{ account_id: accountId, ...extra }'));
});

test('окно обращения — статус аккаунта при обращении; поле «Город» — пока город не отдал Тез', () => {
  assert.deepEqual(cardAccountStatus({ account_status: 'deleted', account_status_text: 'Удалён',
    account_status_tone: 'red', account_deleted_at: '2026-10-01T12:00:00+05:00' }), { text: 'Удалён 01.10.2026', tone: 'red' });
  assert.deepEqual(cardAccountStatus({ account_status: 'blocked', account_status_text: 'Заблокирован',
    account_status_tone: 'red' }), { text: 'Заблокирован', tone: 'red' });
  assert.deepEqual(cardAccountStatus({ account_status: null, account_status_text: null, account_status_tone: 'slate' }),
    { text: '', tone: 'slate' });
  assert.deepEqual(cardAccountStatus(null), { text: '', tone: 'slate' });
  // Окно обращения берёт снимок карточки, а не нынешний статус аккаунта.
  const detail = source('../src/components/client_cards/CardDetail.jsx');
  assert.ok(detail.includes('cardAccountStatus(card)'));
  assert.equal(detail.includes('accountStatusText(account)'), false);
  assert.equal(detail.includes('account.status_tone'), false);
  // Поле «Город» прячется только перед городом, который отдал сам Тез.
  assert.ok(source('../src/client_card_embed/CallCard.jsx').includes('Boolean(account?.city_from_tez && account?.city)'));
});

test('«Аккаунта нет»: отметку оператора не перебивает найденный позже аккаунт, в списках она видна', () => {
  // Оператор сказал «аккаунта нет» — запоздавший ответ TEZ APP с единственным аккаунтом его не подставит.
  assert.equal(autoAccountId({ status: 'open', account_id: null, no_account: true }, [{ id: 7 }]), null);
  assert.equal(autoAccountId({ status: 'open', account_id: null, no_account: false }, [{ id: 7 }]), 7);
  assert.equal(NO_ACCOUNT_LABEL, 'Аккаунта нет');
  const account = { kind_label: 'Водитель', full_name: 'Иванов Иван', tez_id: 12345 };
  assert.equal(cardAccountText({ account }), 'Водитель · Иванов Иван · ID 12345');
  assert.equal(cardAccountText({ account: null, no_account: true }, 'Аккаунт не указан'), 'Аккаунта нет');
  assert.equal(cardAccountText({ account: null, no_account: false }, 'Аккаунт не указан'), 'Аккаунт не указан');
  assert.equal(cardAccountText(null), '');
  // Аккаунт есть — он и показан, даже если отметка почему-то осталась.
  assert.equal(cardAccountText({ account, no_account: true }), 'Водитель · Иванов Иван · ID 12345');
});

test('карточка звонка: строка «Аккаунта нет» ведёт к причинам так же, как выбранный аккаунт', () => {
  const card = readFileSync(new URL('../src/client_card_embed/CallCard.jsx', import.meta.url), 'utf8').replace(/\r\n/g, '\n');
  assert.match(card, /function NoAccountRow\(/);
  assert.match(card, /const noAccount = Boolean\(card\.no_account\) && !account;/);
  assert.match(card, /const personKnown = Boolean\(account\) \|\| noAccount;/);
  // Отметка ставится своей ручкой, снимается обычным «снять выбор аккаунта».
  assert.match(card, /noAccount \? api\.chooseAccount\(cardId, null\) : api\.noAccount\(cardId\)/);
  // Причины, комментарий, ушедшие запросы и запрос в отдел (18.12.2026 — прямо в карточке) открываются
  // по personKnown, а не только по аккаунту.
  assert.equal((card.match(/\{personKnown && \(/g) || []).length, 4);
  assert.doesNotMatch(card, /\{account && \(\n\s*<section/);
  // Город — только у аккаунта: у звонившего без аккаунта его нет.
  assert.match(card, /\{account && !cityKnownFromTez && \(/);
  const api = readFileSync(new URL('../src/components/client_cards/cardsApi.js', import.meta.url), 'utf8');
  assert.match(api, /noAccount: \(cardId\) => axios\.post\(url\(`\/cards\/\$\{cardId\}\/account`\), \{ none: true \}, config\(\)\)/);
});

// ─── Постобработка и кнопка ──────────────────────────────────────────────────

test('отсчёт постобработки идёт от момента ответа сервера, а не по часам компьютера', () => {
  const card = { state: 'wrapup', wrapup_left_sec: 60 };
  assert.equal(wrapupLeft(card, 1_000_000, 1_000_000), 60);
  assert.equal(wrapupLeft(card, 1_000_000, 1_020_400), 40);
  assert.equal(wrapupLeft(card, 1_000_000, 1_090_000), 0);
  assert.equal(wrapupLeft({ state: 'talking', wrapup_left_sec: null }, 0, 0), null);
  assert.equal(wrapupLeft({ state: 'overdue', wrapup_left_sec: null }, 0, 0), null);
  assert.equal(wrapupLeft(null, 0, 0), null);
  assert.equal(saveLabel({ status: 'open' }), 'Сохранить карточку');
  assert.equal(saveLabel({ status: 'done' }), 'Сохранить изменения');
});

// ─── Мост с телефоном ────────────────────────────────────────────────────────

test('сообщения телефона о звонке', () => {
  assert.deepEqual(parseCallMessage({ type: 'call:start', call_key: 'abc', phone: '+77012345678', direction: 'out' }),
    { kind: 'start', callKey: 'abc', phone: '+77012345678', direction: 'out' });
  // Строкой (WebView2 отдаёт и так) и без направления — входящий.
  assert.deepEqual(parseCallMessage('{"type":"call:start","phone":"77012345678"}'),
    { kind: 'start', callKey: '', phone: '77012345678', direction: 'in' });
  assert.deepEqual(parseCallMessage({ type: 'call:answered', call_key: 'abc' }), { kind: 'answered', callKey: 'abc' });
  assert.deepEqual(parseCallMessage({ type: 'call:ended', call_key: 'abc' }), { kind: 'ended', callKey: 'abc' });
  // Начало звонка без номера карточку не открывает; чужие сообщения — не про звонок.
  assert.equal(parseCallMessage({ type: 'call:start', call_key: 'abc' }), null);
  assert.equal(parseCallMessage({ type: 'auth:token', token: 'x' }), null);
  assert.equal(parseCallMessage('не json'), null);
  assert.equal(parseCallMessage(null), null);
});

test('событие относится к карточке на экране по идентификатору звонка', () => {
  assert.equal(eventIsForCall({ callKey: 'abc' }, 'abc'), true);
  assert.equal(eventIsForCall({ callKey: 'abc' }, 'other'), false);
  // Телефон не прислал идентификатор или карточку открыли руками — событие текущей карточке.
  assert.equal(eventIsForCall({ callKey: '' }, 'abc'), true);
  assert.equal(eventIsForCall({ callKey: 'abc' }, null), true);
});

// ─── Запросы ─────────────────────────────────────────────────────────────────

test('цитата ответа ищется в загруженной нити', () => {
  const messages = [
    { id: 1, tg_message_id: 100, body: 'Запрос', author_name: 'Анна' },
    { id: 2, tg_message_id: 101, body: 'Уточните дату', author_name: 'Айгуль', reply_to_tg_message_id: 100 },
    { id: 3, tg_message_id: 102, body: '10.11', author_name: 'Анна', reply_to_tg_message_id: 101 },
    { id: 4, tg_message_id: 103, body: '', file: { name: 'выписка.pdf' }, author_name: 'Айгуль' },
    { id: 5, tg_message_id: 104, body: 'Спасибо', reply_to_tg_message_id: 103 },
    { id: 6, tg_message_id: 105, body: 'Потерянный ответ', reply_to_tg_message_id: 999 },
  ];
  // Реплай на сам запрос цитатой не показываем: вся нить — о нём.
  assert.equal(quoteOf(messages[1], messages), null);
  assert.deepEqual(quoteOf(messages[2], messages), { author: 'Айгуль', text: 'Уточните дату' });
  assert.deepEqual(quoteOf(messages[4], messages), { author: 'Айгуль', text: 'выписка.pdf' });
  assert.equal(quoteOf(messages[5], messages), null);
  assert.equal(quoteOf(messages[0], messages), null);
});

test('цвет имени держится на id отправителя, а не на имени', () => {
  const first = senderColor({ tg_from_id: 77, author_name: 'Айгуль' });
  assert.equal(senderColor({ tg_from_id: 77, author_name: 'Айгуль Финансы' }), first);
  assert.match(first, /^text-[a-z]+-600$/);
  assert.match(senderColor({}), /^text-[a-z]+-600$/);
  // Сотрудник портала (переписка без группы) — по id учётки: у двоих ведущих доску цвета разные.
  assert.equal(senderColor({ author_user_id: 476, author_name: 'Другое имя' }), senderColor({ author_user_id: 476 }));
  assert.notEqual(senderColor({ author_user_id: 1 }), senderColor({ author_user_id: 2 }));
});

// ─── Список «Запросы» ────────────────────────────────────────────────────────
// Владелец, 07.12.2026: «Раздел запросы надо переделать в формате строк (сейчас колонки) с
// запросами и статусами с основной информацией, фильтрацией всей нужной».

const STAGES = [
  ['new', 'Новое обращение'], ['in_work', 'В работе'], ['needs_info', 'Требует информацию'],
  ['developers', 'Передано разработчикам'], ['analysts', 'Передано аналитикам'], ['two_gis', 'Передано в 2ГИС'],
  ['failed', 'Сделка провалена'], ['resolved', 'Решено'],
].map(([value, label]) => ({ value, label }));

test('строка статусов: «Все», «Открытые» и каждая стадия со счётчиком; старый сервер — без чисел', () => {
  const counts = { new: 2, in_work: 1, needs_info: 0, developers: 4, analysts: 0, two_gis: 0, failed: 3, resolved: 10 };
  const strip = stageFilters(STAGES, counts);
  assert.deepEqual(strip.slice(0, 2), [
    { value: '', label: 'Все', count: 20, tone: null },
    { value: 'open', label: 'Открытые', count: 7, tone: null },
  ]);
  assert.deepEqual(strip.slice(2).map((item) => [item.value, item.label, item.count, item.tone]), [
    ['new', 'Новое обращение', 2, 'blue'], ['in_work', 'В работе', 1, null], ['needs_info', 'Требует информацию', 0, 'amber'],
    ['developers', 'Передано разработчикам', 4, null], ['analysts', 'Передано аналитикам', 0, null],
    ['two_gis', 'Передано в 2ГИС', 0, null], ['failed', 'Сделка провалена', 3, 'red'], ['resolved', 'Решено', 10, 'green'],
  ]);
  // Сервер без списка строками счётчиков не присылает — чисел нет, а не нули.
  assert.ok(stageFilters(STAGES, null).every((item) => item.count === null));
  assert.equal(stageFilters(STAGES, { new: '5' })[0].count, 5);
  assert.deepEqual(stageFilters(null, counts).map((item) => item.value), ['', 'open']);
});

test('статус и фильтры — параметрами сервера; пустое серверу не уходит', () => {
  assert.deepEqual(stageParams('open'), { status: 'active' });
  assert.deepEqual(stageParams('developers'), { stage: 'developers' });
  assert.deepEqual(stageParams(''), {});
  assert.deepEqual(requestListParams({ departmentId: 560, stage: 'open', search: 'бонус', sort: 'created' }),
    { status: 'active', department_id: 560, q: 'бонус', sort: 'created' });
  assert.deepEqual(requestListParams({
    stage: 'new',
    filters: { from: '2026-12-01', to: '2026-12-07', authorId: '30', categoryId: '12', kind: 'client', destinationId: 'none' },
  }), {
    stage: 'new', from: '2026-12-01', to: '2026-12-07', author_id: '30', category_id: '12', kind: 'client',
    destination_id: 'none',
  });
  assert.deepEqual(requestListParams(), {});
  assert.deepEqual(requestListParams({ filters: EMPTY_REQUEST_FILTERS, search: '' }), {});
  // «Сбросить» — когда выбран хоть один фильтр; период — один фильтр, даже из двух дат.
  assert.equal(activeFilterCount(EMPTY_REQUEST_FILTERS), 0);
  assert.equal(activeFilterCount({ from: '2026-12-01', to: '2026-12-01', kind: 'driver' }), 2);
  assert.equal(activeFilterCount({ to: '2026-12-01' }), 1);
  assert.equal(activeFilterCount({ authorId: '30', categoryId: '4', destinationId: 'none' }), 3);
  assert.equal(activeFilterCount(null), 0);
  assert.deepEqual(KIND_FILTERS.map((item) => item.value), ['', 'driver', 'client', 'none']);
  assert.deepEqual(REQUEST_SORTS.map((item) => [item.value, item.label]), [
    ['created', 'Сначала новые'], ['oldest', 'Сначала старые'], ['updated', 'Недавние изменения']]);
});

test('источник запроса (18.12.2026): фильтр «Звонок / Чат Тез» и строка источника у запроса из чата', async () => {
  const rules = await import('../src/components/client_cards/cardRules.js');
  // «WhatsApp» — запрос из карточки переписки «Чатов Тез»: в базе он из карточки, различает вид карточки.
  assert.deepEqual(rules.SOURCE_FILTERS.map((item) => item.value), ['', 'card', 'whatsapp', 'tez_chat']);
  assert.equal(rules.SOURCE_FILTERS.find((item) => item.value === 'whatsapp').label, 'WhatsApp');
  // Пункт «WhatsApp» — только у сервера, который его знает (state.request_sources).
  assert.deepEqual(rules.sourceFilterOptions(null).map((item) => item.value), ['', 'card', 'tez_chat']);
  assert.deepEqual(rules.sourceFilterOptions(['card', 'tez_chat', 'whatsapp']).map((item) => item.value),
    ['', 'card', 'whatsapp', 'tez_chat']);
  assert.deepEqual(rules.requestListParams({ filters: { source: 'tez_chat' } }), { source: 'tez_chat' });
  assert.equal(rules.activeFilterCount({ source: 'card' }), 1);
  // Фильтр под «Ещё фильтры» — число на кнопке, чтобы скрытый выбор не забылся.
  assert.equal(rules.moreFilterCount({ source: 'tez_chat', kind: 'driver' }), 2);
  assert.equal(rules.isChatRequest({ source: 'tez_chat' }), true);
  assert.equal(rules.isChatRequest({ source: 'card' }), false);
  assert.equal(rules.isChatRequest(null), false);
  // Запрос из звонка — обычный случай, его источник не подписываем.
  assert.equal(rules.sourceLine({ source: 'card', source_label: 'Звонок' }), null);
  assert.deepEqual(rules.sourceLine({
    source: 'tez_chat', source_label: 'Чат Тез',
    source_chat: { title: 'Чат с водителем', url: 'https://tez-admin.tezapp.org/#/chats/9', author: 'Анна (Тез)' },
  }), { label: 'Чат Тез', title: 'Чат с водителем', url: 'https://tez-admin.tezapp.org/#/chats/9', author: 'Анна (Тез)' });
  // Ссылка не https — не ссылка.
  assert.equal(rules.sourceLine({ source: 'tez_chat', source_chat: { url: 'javascript:alert(1)' } }).url, '');
  assert.deepEqual(rules.sourceLine({ source: 'tez_chat' }), { label: 'Чат Тез', title: '', url: '', author: '' });
});

test('«Показать ещё»: по свежести — со временем последней строки, по номеру — только номер; без повторов', () => {
  const row = { id: 12, last_message_at: '2026-12-07T10:00:00+05:00' };
  assert.deepEqual(pageCursor(row, 'updated'), { before_at: row.last_message_at, before_id: 12 });
  assert.deepEqual(pageCursor(row, undefined), { before_at: row.last_message_at, before_id: 12 });
  assert.deepEqual(pageCursor(row, 'created'), { before_id: 12 });
  assert.deepEqual(pageCursor(row, 'oldest'), { before_id: 12 });
  assert.deepEqual(pageCursor(null, 'created'), {});
  assert.deepEqual(appendRows([{ id: 3 }, { id: 2 }], [{ id: 2 }, { id: 1 }]).map((item) => item.id), [3, 2, 1]);
  assert.deepEqual(appendRows(null, [{ id: 1 }]).map((item) => item.id), [1]);
  assert.deepEqual(appendRows([{ id: 1 }], null).map((item) => item.id), [1]);
});

test('фоновый опрос не сбрасывает «Показать ещё», а строка, ушедшая из выборки, пропадает', () => {
  const ids = (list) => list.map((item) => item.id);
  // Сначала новые: на экране две порции (6…1). Опрос: пришёл №7, №5 перенесли в другой статус.
  const screen = [6, 5, 4, 3, 2, 1].map((id) => ({ id }));
  const fresh = [7, 6, 4].map((id) => ({ id }));
  assert.deepEqual(ids(mergeRows(screen, fresh, { sort: 'created', freshHasMore: true })), [7, 6, 4, 3, 2, 1]);
  // Свежая порция — весь список: хвоста нет. Не догружали — берём ответ как есть.
  assert.deepEqual(ids(mergeRows(screen, fresh, { sort: 'created', freshHasMore: false })), [7, 6, 4]);
  assert.deepEqual(ids(mergeRows([{ id: 6 }], fresh, { sort: 'created', freshHasMore: true })), [7, 6, 4]);
  assert.equal(mergeRows(null, fresh, { freshHasMore: true }), fresh);
  assert.deepEqual(mergeRows(screen, null, { freshHasMore: true }), []);
  // Сначала старые: №3 закрыли — из хвоста уходит только он.
  assert.deepEqual(ids(mergeRows([1, 2, 3, 4, 5, 6].map((id) => ({ id })), [1, 2, 4].map((id) => ({ id })),
    { sort: 'oldest', freshHasMore: true })), [1, 2, 4, 5, 6]);
  // Недавние изменения: по времени переписки, при равном — по номеру.
  const at = (minute) => `2026-12-07T10:${String(minute).padStart(2, '0')}:00+05:00`;
  const shown = [
    { id: 5, last_message_at: at(52) }, { id: 1, last_message_at: at(50) }, { id: 2, last_message_at: at(40) },
    { id: 3, last_message_at: at(30) }, { id: 4, last_message_at: at(20) },
  ];
  // №3 ответили (он наверху), №5 закрыли (из выборки ушёл) — №2 и №4 остаются хвостом.
  const polled = [{ id: 3, last_message_at: at(55) }, { id: 1, last_message_at: at(50) }];
  assert.deepEqual(ids(mergeRows(shown, polled, { sort: 'updated', freshHasMore: true })), [3, 1, 2, 4]);
  const tie = [{ id: 9, last_message_at: at(50) }, { id: 8, last_message_at: at(50) }];
  assert.deepEqual(ids(mergeRows(tie, [tie[0]], { sort: 'updated', freshHasMore: true })), [9, 8]);
});

test('перенос и ответ: строка обновляется на месте, не подходящая под статус — уходит, счётчики сходятся', () => {
  const rows = [{ id: 1, stage: 'new', unread: 1 }, { id: 2, stage: 'in_work' }];
  assert.deepEqual(applyRequest(rows, { id: 1, stage: 'new', unread: 0 }, 'open'),
    [{ id: 1, stage: 'new', unread: 0 }, { id: 2, stage: 'in_work' }]);
  assert.deepEqual(applyRequest(rows, { id: 1, stage: 'resolved' }, 'open').map((item) => item.id), [2]);
  assert.deepEqual(applyRequest(rows, { id: 1, stage: 'in_work' }, 'new').map((item) => item.id), [2]);
  assert.deepEqual(applyRequest(rows, { id: 1, stage: 'resolved' }, ''), [
    { id: 1, stage: 'resolved', unread: 1 }, { id: 2, stage: 'in_work' }]);
  // Строки нет на экране — список тот же самый.
  assert.equal(applyRequest(rows, { id: 9, stage: 'new' }, ''), rows);
  assert.equal(applyRequest(rows, null, ''), rows);
  assert.equal(applyRequest(null, { id: 1 }, ''), null);
  assert.equal(matchesStage({ stage: 'failed' }, 'open'), false);
  assert.equal(matchesStage({ stage: 'two_gis' }, 'open'), true);
  assert.equal(matchesStage({ stage: 'two_gis' }, 'two_gis'), true);
  assert.equal(matchesStage({ stage: 'two_gis' }, 'new'), false);
  assert.equal(matchesStage(null, ''), false);
  assert.deepEqual(shiftCounts({ new: 1, in_work: 0 }, 'new', 'in_work'), { new: 0, in_work: 1 });
  assert.deepEqual(shiftCounts({ new: 0 }, 'new', 'resolved'), { new: 0, resolved: 1 });
  const same = { new: 1 };
  assert.equal(shiftCounts(same, 'new', 'new'), same);
  assert.equal(shiftCounts(null, 'new', 'in_work'), null);
});

test('строка запроса: кто обращался и причина коротко', () => {
  const phone = '+7 701 234-56-78';
  assert.deepEqual(requestPerson({ phone_text: phone, account: { kind_label: 'Водитель', tez_id: 81234, full_name: 'Сапаров Ерлан' } }),
    { title: 'Сапаров Ерлан', sub: `Водитель · ID 81234 · ${phone}` });
  assert.deepEqual(requestPerson({ phone_text: phone, account: { kind_label: 'Клиент', tez_id: 55 } }),
    { title: 'ID 55', sub: `Клиент · ${phone}` });
  assert.deepEqual(requestPerson({ phone_text: phone, account: null }), { title: phone, sub: 'Без аккаунта' });
  assert.deepEqual(requestPerson({}), { title: '—', sub: 'Без аккаунта' });
  assert.equal(shortTopic('Запрос → Проблема с заказом → Не может завершить заказ'), 'Проблема с заказом → Не может завершить заказ');
  assert.equal(shortTopic('Заказы → Отмена заказа'), 'Заказы → Отмена заказа');
  assert.equal(shortTopic('Выплаты'), 'Выплаты');
  assert.equal(shortTopic(null), '');
});

test('запрос: название, бейдж стадии, «не доставлен» и моё сообщение', () => {
  assert.equal(requestTitle({ id: 12, destination_title: null }), 'Запрос №12');
  assert.equal(requestTitle({ id: 12, destination_title: 'Финансы' }), 'Запрос №12 · Финансы');
  assert.deepEqual(requestBadge({ stage: 'new', stage_label: 'Новое обращение', delivery_status: 'none' }),
    { tone: 'blue', label: 'Новое обращение' });
  assert.deepEqual(requestBadge({ stage: 'developers', stage_label: 'Передано разработчикам', delivery_status: 'sent' }),
    { tone: 'slate', label: 'Передано разработчикам' });
  assert.deepEqual(requestBadge({ stage: 'resolved', stage_label: 'Решено', delivery_status: 'failed' }),
    { tone: 'red', label: 'Не доставлен' });
  // Своё — то, что написал я сам; ответ из группы — не моё; без учётки — по направлению.
  assert.equal(isMine({ author_user_id: 30, direction: 'in' }, 30), true);
  assert.equal(isMine({ author_user_id: 476, direction: 'in' }, 30), false);
  assert.equal(isMine({ author_user_id: 30, direction: 'out' }, 476), false);
  assert.equal(isMine({ direction: 'in', tg_from_id: 77 }, 30), false);
  assert.equal(isMine({ direction: 'out', author_user_id: 30 }, null), true);
});

test('вкладка «Запросы» — список строками: окно запроса — та же переписка, что в телефоне; доски нет', () => {
  const view = source('../src/components/client_cards/ClientCardsView.jsx');
  assert.match(view, /<RequestsList key=\{departmentId\}/);
  assert.match(view, /categories=\{boot\.categories \|\| \[\]\} destinations=\{boot\.destinations \|\| \[\]\}/);
  assert.doesNotMatch(view, /RequestsBoard|RequestsPanel/);
  assert.match(view, /canJournal && \{ value: 'journal', label: 'Обращения' \}/);
  const list = source('../src/components/client_cards/RequestsList.jsx');
  assert.match(list, /import \{ Thread \} from '\.\/RequestsPanel';/);
  assert.match(list, /api\.setRequestStage\(request\.id, next\)/);
  // Сводку (счётчики стадий, операторов) список просит всегда — по ней узнаёт новый сервер.
  assert.match(list, /api\.requests\(\{ \.\.\.params, counts: 1 \}\)/);
  // Перетаскивания по колонкам больше нет.
  assert.doesNotMatch(list, /draggable|onDrop|dataTransfer/);
  const api = source('../src/components/client_cards/cardsApi.js');
  assert.doesNotMatch(api, /requests\/board|board:/);
  assert.doesNotMatch(api, /setRequestStatus/);
  // Телефон показывает тот же список с бейджем стадии; номер учётки — чтобы различать «моё».
  assert.match(source('../src/client_card_embed/ClientCardEmbed.jsx'), /userId=\{boot\.user\?\.id\} stages=\{boot\.request_stages \|\| \[\]\}/);
});

test('файлы проверяются до отправки по пределам сервера', () => {
  const limits = { request_files: 2, request_file_bytes: 1024 };
  assert.equal(uploadsProblem([{ name: 'a.png', size: 10 }], limits), null);
  assert.equal(uploadsProblem([{ name: 'a', size: 1 }, { name: 'b', size: 1 }, { name: 'c', size: 1 }], limits),
    'Не больше 2 файлов');
  assert.match(uploadsProblem([{ name: 'видео.mp4', size: 4096 }], limits), /Файл «видео\.mp4» больше/);
  assert.equal(uploadsProblem([], null), null);
});

// ─── Период и ошибки ─────────────────────────────────────────────────────────

test('готовые периоды отчёта', () => {
  assert.deepEqual(periodPreset('today', '2026-11-12'), { from: '2026-11-12', to: '2026-11-12' });
  assert.deepEqual(periodPreset('yesterday', '2026-11-01'), { from: '2026-10-31', to: '2026-10-31' });
  assert.deepEqual(periodPreset('week', '2026-11-12'), { from: '2026-11-06', to: '2026-11-12' });
  assert.deepEqual(periodPreset('month', '2026-11-12'), { from: '2026-11-01', to: '2026-11-12' });
  assert.deepEqual(periodPreset('prev_month', '2026-03-31'), { from: '2026-02-01', to: '2026-02-28' });
  assert.deepEqual(periodPreset('prev_month', '2026-01-15'), { from: '2025-12-01', to: '2025-12-31' });
});

test('ошибка сервера — его словами, обрыв связи — по-русски', () => {
  assert.equal(errorText({ response: { data: { error: 'Выберите аккаунт' } } }), 'Выберите аккаунт');
  assert.equal(errorText({ message: 'Network Error' }), 'Нет связи с порталом');
  assert.equal(errorText({ response: { data: '<html>' } }, 'Не открылось'), 'Не открылось');
  assert.equal(errorText({ response: { data: { error: '  ' } } }), 'Не получилось — попробуйте ещё раз');
});

// ─── Раздел подключён ────────────────────────────────────────────────────────

test('страница карточки собирается отдельной точкой входа и держит адрес API дословно', () => {
  const vite = source('../vite.config.mjs');
  assert.match(vite, /clientCard: resolve\(rootDir, 'client_card\.html'\)/);
  assert.match(source('../client_card.html'), /src="\/src\/client_card_embed\/main\.jsx"/);
  // Адрес API — той же строкой, что у офисов и тренажёров: её переписывает конфиг стенда.
  const line = "const API_BASE_URL = import.meta.env?.VITE_API_BASE_URL || 'https://api.icorehub.kz';";
  assert.ok(source('../src/client_card_embed/ClientCardEmbed.jsx').includes(line));
  assert.ok(source('../src/offices_embed/OfficesEmbed.jsx').includes(line));
});

test('раздел подключён в портал: меню, охрана доступа, замок QR и колокол', () => {
  const app = source('../src/App.jsx');
  assert.match(app, /const canAccessClientCardsForUser = \(userLike\) => userLike\?\.client_cards_access === true;/);
  assert.match(app, /requestedViewFromUrl !== 'client_cards' \|\| canAccessClientCardsSection/);
  assert.match(app, /if \(view === 'client_cards' && !canAccessClientCardsSection\) \{/);
  assert.match(app, /if \(view === 'client_cards' && canAccessClientCardsSection\) return;/);
  assert.match(app, /handleSidebarViewNavigation\(e, 'client_cards'\)/);
  // У рядового раздел закрыт до QR — двойник замка в client_cards/routes.py.
  assert.match(app, /view === 'client_cards' && canAccessClientCardsSection && \(syntonyLocked \? \(\s*<SensitiveSectionGate/);
  assert.match(app, /nextView === 'client_cards' && Number\(target\)/);
  // Метки ссылки раздела стираются из адреса других разделов — в обоих местах сборки адреса.
  assert.equal(app.split("url.searchParams.delete('cc_request');").length - 1, 2);
  // Метка запроса своя: request носит «Оплата счетов», и портал стирает её у чужих разделов.
  const view = source('../src/components/client_cards/ClientCardsView.jsx');
  assert.match(view, /searchParams\.get\('cc_request'\)/);
  assert.match(source('../client_cards/telegram.py'), /view=client_cards&cc_request=%d/);
  assert.match(source('../src/components/notifications/NotificationsBell.jsx'), /^\s{4}client_cards: \{ label: 'Запросы в отделы'/m);
});

test('раздел называется «Запросы КЦ»: меню, заголовок, замок QR, подсказки карточки и ошибки сервера', () => {
  // Владелец 07.12.2026: «Раздел надо переименовать в Запросы КЦ». Карточка звонка в телефоне
  // по-прежнему «Карточка клиента» — переименован раздел портала.
  const app = source('../src/App.jsx');
  assert.match(app, /handleSidebarViewNavigation\(e, 'client_cards'\)[\s\S]{0,400}<span className="sidebar-text">Запросы КЦ<\/span>/);
  assert.doesNotMatch(app, /sidebar-text">Карточка клиента</);
  assert.match(app, /<SensitiveSectionGate\s+sectionTitle="Запросы КЦ"/);
  assert.doesNotMatch(app, /sectionTitle="Карточка клиента"/);
  const view = source('../src/components/client_cards/ClientCardsView.jsx');
  assert.match(view, /<h1 [^>]*>Запросы КЦ<\/h1>/);
  assert.doesNotMatch(view, />Карточка клиента</);
  // Подсказки в карточке звонка отправляют в раздел портала — его новым именем.
  for (const file of ['CallCard', 'ClientCardEmbed']) {
    const code = source(`../src/client_card_embed/${file}.jsx`);
    assert.doesNotMatch(code, /разделе «Карточка клиента»/, file);
    assert.match(code, /разделе «Запросы КЦ»/, file);
  }
  const routes = source('../client_cards/routes.py');
  assert.match(routes, /'Раздел «Запросы КЦ» вам не открыт'/);
  assert.match(routes, /"Внутренняя ошибка раздела «Запросы КЦ»"/);
  assert.doesNotMatch(routes, /раздела? «Карточка клиента»/);
});

test('системных выпадашек и полей даты в разделе нет', () => {
  // Правило портала: <select> и input[type=date] рисует ОС — в интерфейсе iOS/macOS это чужая деталь.
  for (const file of ['ClientCardsView', 'JournalTab', 'ReportTab', 'SettingsTab', 'RequestsPanel', 'RequestsList', 'RequestComposer', 'CardDetail']) {
    const code = source(`../src/components/client_cards/${file}.jsx`);
    assert.doesNotMatch(code, /<select\b/, file);
    assert.doesNotMatch(code, /type="date"/, file);
    assert.doesNotMatch(code, /<datalist\b/, file);
  }
  for (const file of ['ClientCardEmbed', 'CallCard', 'HistoryTab']) {
    const code = source(`../src/client_card_embed/${file}.jsx`);
    assert.doesNotMatch(code, /<select\b/, file);
    assert.doesNotMatch(code, /<datalist\b/, file);
  }
});

// ─── Запросы между отделами (IC-370) ─────────────────────────────────────────

import * as ic370 from '../src/components/client_cards/cardRules.js';

test('IC-370: срок числом и единицей ↔ минуты; длительность медианы словами', () => {
  assert.deepEqual(ic370.splitMinutes(120), { value: '2', unit: 'hour' });
  assert.deepEqual(ic370.splitMinutes(90), { value: '90', unit: 'min' });
  assert.deepEqual(ic370.splitMinutes(2880), { value: '2', unit: 'day' });
  assert.deepEqual(ic370.splitMinutes(null), { value: '', unit: 'hour' });
  assert.equal(ic370.joinMinutes('1,5', 'hour'), 90);
  assert.equal(ic370.joinMinutes('', 'hour'), null);
  assert.equal(ic370.joinMinutes('0', 'day'), null);
  assert.equal(ic370.fmtMinutes(1530), '1 д 1 ч 30 мин');
  assert.equal(ic370.fmtDuration(null), '—');
  assert.equal(ic370.fmtDuration(45), '45 с');
  assert.equal(ic370.fmtDuration(3600), '1 ч');
});

test('IC-370: срок в строке — просрочка красным, меньше часа — жёлтым, пауза и закрытый — без срока', () => {
  const now = new Date('2026-12-17T09:30:00Z'); // 14:30 по Алматы
  assert.deepEqual(ic370.dueInfo({ accept_due_at: '2026-12-17T15:00:00+05:00' }, now),
    { text: 'Принять до 15:00', tone: 'amber' });
  assert.deepEqual(ic370.dueInfo({ resolve_due_at: '2026-12-17T18:00:00+05:00' }, now),
    { text: 'Решить до 18:00', tone: '' });
  assert.deepEqual(ic370.dueInfo({ overdue: 'resolve', overdue_label: 'Срок решения прошёл',
    resolve_due_at: '2026-12-17T14:00:00+05:00' }, now), { text: 'Срок решения прошёл · срок 14:00', tone: 'red' });
  assert.equal(ic370.dueInfo({ paused: true, resolve_due_at: '2026-12-17T18:00:00+05:00' }, now).tone, '');
  assert.equal(ic370.dueInfo({ closed: true, overdue: 'accept' }, now), null);
  assert.equal(ic370.dueInfo({}, now), null);
});

test('IC-370: форма запроса красит то же, что проверит сервер, и подводит к первому полю', () => {
  const destinations = [
    { id: 1, title: 'L2', is_active: true, types: [
      { id: 5, title: 'Возврат', is_active: true, order_required: true, files_required: true,
        fields: [{ key: 'f1', label: 'Сумма', kind: 'number', required: true },
                 { key: 'f2', label: 'Способ', kind: 'choice', required: false }] },
      { id: 6, title: 'Скрытый', is_active: false, fields: [] }] },
    { id: 2, title: 'Старый', is_active: false, types: [] },
  ];
  // Отдел обязателен — только если есть из чего выбирать.
  assert.deepEqual(ic370.requestFormProblems({ destinations, destinationRequired: true, body: 'Вопрос' }),
    { destination: 'Выберите отдел, которому адресован запрос' });
  assert.deepEqual(ic370.requestFormProblems({ destinations: [destinations[1]], destinationRequired: true, body: 'Вопрос' }), {});
  // У отдела с типами — тип обязателен; скрытый тип не предлагается.
  assert.deepEqual(Object.keys(ic370.requestFormProblems({ destinations, destinationId: 1, body: 'Вопрос' })), ['type']);
  assert.deepEqual(ic370.destinationTypes(destinations[0]).map((item) => item.id), [5]);
  const problems = ic370.requestFormProblems({ destinations, destinationId: 1, typeId: 5, values: { f1: 'много' }, body: 'ok' });
  assert.deepEqual(Object.keys(problems).sort(), ['body', 'field:f1', 'files', 'order_number']);
  assert.equal(ic370.firstProblem(problems, ['f1', 'f2']), 'field:f1');
  assert.deepEqual(ic370.requestFormProblems({ destinations, destinationId: 1, typeId: 5, values: { f1: '1 500,5' },
    orderNumber: '77', files: [{ name: 'a.png' }], body: 'Проверьте' }), {});
});

test('IC-370: фильтры исполнителя, типа, города и просрочки уходят серверу; скрытые — счётчиком на кнопке', () => {
  const filters = { ...ic370.EMPTY_REQUEST_FILTERS, assignee: ic370.ASSIGNEE_ME, typeId: '5', city: 'Алматы', overdue: true };
  assert.deepEqual(ic370.requestListParams({ stage: ic370.STAGE_OPEN, filters }),
    { status: 'active', assignee: 'me', type_id: '5', city: 'Алматы', overdue: 1 });
  assert.equal(ic370.activeFilterCount(filters), 4);
  // На кнопке «Ещё фильтры» — только то, что под ней (тип и город), не исполнитель и не просрочка.
  assert.equal(ic370.moreFilterCount(filters), 2);
  assert.deepEqual(ic370.assigneeOptions([{ id: 7, name: 'Исполнитель Один' }]).map((item) => item.value),
    ['', 'me', 'none', '7']);
});

test('IC-370: скрытая стадия отдела — в строке статусов, только пока в ней есть запросы; строка истории', () => {
  const stages = [{ value: 'new', label: 'Новый' }, { value: 'developers', label: 'Разработчикам', hidden: true }];
  assert.deepEqual(ic370.stageFilters(stages, { new: 1, developers: 0 }).map((item) => item.value), ['', 'open', 'new']);
  assert.deepEqual(ic370.stageFilters(stages, { new: 1, developers: 2 }).map((item) => item.value),
    ['', 'open', 'new', 'developers']);
  assert.deepEqual(ic370.historyLine({ direction: 'event', event_label: 'передал(а) в другой отдел', note: 'L2 → Финансы' }),
    { what: 'передал(а) в другой отдел', note: 'L2 → Финансы' });
  assert.deepEqual(ic370.historyLine({ direction: 'stage', stage_label: 'Решён', note: 'Вернули деньги' }),
    { what: 'Решён', note: 'Вернули деньги' });
  assert.equal(ic370.historyLine({ direction: 'in' }), null);
});

test('IC-370: клиент в строке — с городом; без аккаунта — номер и город', () => {
  assert.deepEqual(ic370.requestPerson({ phone_text: '+7 701 000-10-00', city: 'Алматы',
    account: { kind_label: 'Водитель', tez_id: 5, full_name: 'Иванов Иван', city: 'Астана' } }),
  { title: 'Иванов Иван', sub: 'Водитель · ID 5 · +7 701 000-10-00 · Алматы' });
  assert.deepEqual(ic370.requestPerson({ phone_text: '+7 701 000-10-00', city: 'Шымкент' }),
    { title: '+7 701 000-10-00', sub: 'Без аккаунта · Шымкент' });
});

test('запрос из карточки звонка собирается сразу: отдел по умолчанию и текст из комментария', () => {
  const destinations = [{ id: 1, title: 'L2', is_active: true }, { id: 2, title: 'Финансы', is_active: true },
    { id: 3, title: 'Старый', is_active: false }];
  assert.deepEqual(ic370.composerStart({ destinations, defaultDestinationId: 1, comment: '  Кнопка серая  ' }),
    { destinationId: 1, typeId: null, text: 'Кнопка серая', routedBy: '' });
  // Скрытый или удалённый отдел по умолчанию — окно открывается без выбора.
  assert.deepEqual(ic370.composerStart({ destinations, defaultDestinationId: 3 }),
    { destinationId: null, typeId: null, text: '', routedBy: '' });
  // Кнопка не называет отдел по умолчанию (владелец, 17.12.2026: «есть запросы только в л2?»).
  assert.equal(ic370.composerButtonLabel(destinations, null), 'Создать запрос');
  assert.equal(ic370.composerButtonLabel(destinations, { destinationId: 2 }), 'Запрос в Финансы');
  assert.equal(ic370.composerButtonLabel(destinations, { destinationId: 3 }), 'Создать запрос');
});

/* Дерево причин Тез КЦ, как на проде: отдел и тип уже названы причиной. */
const ROUTE_TREE = [
  { id: 1, title: 'Запрос', audience: 'driver', children: [
    { id: 2, title: 'L2 (ООЗ)', children: [
      { id: 3, title: 'Финансовые запросы', children: [{ id: 4, title: 'Разморозка баланса' }, { id: 5, title: 'Пополнение баланса' }] },
      { id: 6, title: 'Админ. панель', children: [{ id: 7, title: 'Смена номера' }] },
    ] },
    { id: 8, title: 'Фин. отдел', children: [{ id: 9, title: 'Возврат комиссии' }] },
    { id: 10, title: 'Супервайзеру' },
  ] },
  { id: 11, title: 'Консультация', audience: 'driver', children: [{ id: 12, title: 'Вопрос по заказу' }] },
];
const ROUTE_DESTINATIONS = [
  { id: 21, title: 'L2 (ООЗ)', is_active: true, category_ids: [2], types: [
    { id: 31, title: 'Финансовые запросы', is_active: true, category_ids: [3] },
    { id: 32, title: 'Админка', is_active: false, category_ids: [6] },
  ] },
  { id: 22, title: 'Фин. отдел', is_active: true, category_ids: [8], types: [
    { id: 33, title: 'Возврат комиссии', is_active: true, category_ids: [9] },
  ] },
  { id: 23, title: 'Супервайзеры', is_active: true, category_ids: [10], types: [] },
  { id: 24, title: 'Старый', is_active: false, category_ids: [12], types: [] },
];

test('отдел и тип запроса — по причине карточки: ближайшая к ней привязанная ветка решает', () => {
  const route = (leaf, main = 1) => ic370.requestRoute([{ category_id: main, subcategory_id: leaf }], ROUTE_TREE, ROUTE_DESTINATIONS);
  // Подтема ветки типа — и тип, и его отдел.
  assert.deepEqual(route(4), { destinationId: 21, typeId: 31, categoryId: 3, title: 'Финансовые запросы' });
  assert.deepEqual(route(9), { destinationId: 22, typeId: 33, categoryId: 9, title: 'Возврат комиссии' });
  // Тип скрыт — подставляется только отдел (ветка «L2 (ООЗ)» выше).
  assert.deepEqual(route(7), { destinationId: 21, typeId: null, categoryId: 2, title: 'L2 (ООЗ)' });
  // Причина без подтем, привязанная к отделу.
  assert.deepEqual(route(10), { destinationId: 23, typeId: null, categoryId: 10, title: 'Супервайзеру' });
  // Скрытый отдел не подставляется; причина вне веток — ничего.
  assert.equal(route(12, 11), null);
  assert.equal(ic370.requestRoute([], ROUTE_TREE, ROUTE_DESTINATIONS), null);
  // Несколько причин — по порядку карточки: первая с привязкой решает.
  assert.equal(ic370.requestRoute([{ category_id: 11, subcategory_id: 12 }, { category_id: 1, subcategory_id: 9 }],
    ROUTE_TREE, ROUTE_DESTINATIONS).destinationId, 22);
  // Окно запроса начинает с подставленного, а не с отдела по умолчанию, и говорит, по какой ветке.
  assert.deepEqual(ic370.composerStart({ destinations: ROUTE_DESTINATIONS, defaultDestinationId: 23, comment: 'x',
    topics: [{ category_id: 1, subcategory_id: 5 }], categories: ROUTE_TREE }),
  { destinationId: 21, typeId: 31, text: 'x', routedBy: 'Финансовые запросы' });
  assert.equal(ic370.composerButtonLabel(ROUTE_DESTINATIONS, route(4)), 'Запрос в L2 (ООЗ)');
});

test('«Ветки причин» в настройках — все узлы полными путями, коротко — с веткой кто звонит', () => {
  const tree = [
    { id: 1, title: 'Запрос', audience: 'driver', children: [{ id: 2, title: 'L2 (ООЗ)' }] },
    { id: 3, title: 'Запрос (требует решения)', audience: 'client', children: [{ id: 4, title: 'L2 (ООЗ)' }] },
  ];
  assert.deepEqual(ic370.reasonLinkOptions(tree), [
    { value: '1', label: 'Водитель · Запрос', name: 'Запрос · водитель' },
    { value: '2', label: 'Водитель · Запрос → L2 (ООЗ)', name: 'L2 (ООЗ) · водитель' },
    { value: '3', label: 'Клиент · Запрос (требует решения)', name: 'Запрос (требует решения) · клиент' },
    { value: '4', label: 'Клиент · Запрос (требует решения) → L2 (ООЗ)', name: 'L2 (ООЗ) · клиент' },
  ]);
  // Одна ветка — без пометки, чья она.
  assert.deepEqual(ic370.reasonLinkOptions([tree[0]]).map((item) => item.name), ['Запрос', 'L2 (ООЗ)']);
});

test('«есть новое» — только своё: чужой счётчик автора точку не зажигает (видны все запросы отдела)', () => {
  assert.equal(ic370.isFreshFor({ fresh: true, unread: 0, created_by: 31 }, 30), true);
  assert.equal(ic370.isFreshFor({ fresh: false, unread: 2, created_by: 31 }, 30), false);
  // Старый сервер без fresh: по счётчику, но только у своего.
  assert.equal(ic370.isFreshFor({ unread: 1, created_by: 30 }, 30), true);
  assert.equal(ic370.isFreshFor({ unread: 1, created_by: 31 }, 30), false);
});


test('IC-370: фильтр отделов в списке — у человека отдела-получателя только его отделы; один отдел — фильтра нет', () => {
  const all = [{ id: 1, title: 'L2' }, { id: 2, title: 'Финансы' }, { id: 3, title: 'Регионы' }];
  const head = ic370.listDestinationFilter(all, { seesAll: true, myQueueIds: [] });
  assert.deepEqual([head.options.length, head.withNone, head.shown], [3, true, true]);
  const lead = ic370.listDestinationFilter(all, { seesAll: false, myQueueIds: [1] });
  assert.deepEqual([lead.options.map((item) => item.title), lead.withNone, lead.shown], [['L2'], false, false]);
  const twoQueues = ic370.listDestinationFilter(all, { seesAll: false, myQueueIds: ['1', 3] });
  assert.deepEqual([twoQueues.options.map((item) => item.id), twoQueues.shown], [[1, 3], true]);
  // Старый сервер без признака — как раньше: все отделы.
  assert.equal(ic370.listDestinationFilter(all).options.length, 3);
  assert.equal(ic370.listDestinationFilter([], { seesAll: true }).shown, false);
});

// ─── 17.12.2026: запрос на каждую причину, таймеры, ссылка, исправление причины, звук ───────

test('окно запроса: по блоку на причину карточки — свои отдел и тип, общий текст', () => {
  const topics = [{ category_id: 1, subcategory_id: 4 }, { category_id: 1, subcategory_id: 9 }];
  const blocks = ic370.composerBlocks({ destinations: ROUTE_DESTINATIONS, topics, categories: ROUTE_TREE });
  assert.deepEqual(blocks.map((item) => [item.key, item.destinationId, item.typeId, item.routedBy]), [
    ['1:4', 21, 31, 'Финансовые запросы'], ['1:9', 22, 33, 'Возврат комиссии']]);
  assert.deepEqual(blocks[0].values, {}) ;
  // Без причин — один блок, как раньше: отдел по умолчанию.
  assert.deepEqual(ic370.composerBlocks({ destinations: ROUTE_DESTINATIONS, defaultDestinationId: 23 })
    .map((item) => [item.key, item.destinationId, item.typeId]), [['none', 23, null]]);
  // Ошибки — с номером блока; текст и файлы — общие.
  const typed = [{ id: 1, title: 'L2', is_active: true, types: [
    { id: 7, title: 'Заказ', is_active: true, order_required: true, fields: [{ key: 'f1', label: 'Сумма', required: true }] }] }];
  const problems = ic370.composerProblems({
    blocks: [{ destinationId: 1, typeId: 7, values: {}, orderNumber: '' }, { destinationId: 1, typeId: null, values: {}, orderNumber: '' }],
    destinations: typed, body: '' });
  assert.deepEqual(Object.keys(problems).sort(), ['0:field:f1', '0:order_number', '1:type', 'body']);
  assert.deepEqual(ic370.composerProblemOrder(
    [{ destinationId: 1, typeId: 7 }, { destinationId: 1, typeId: null }], typed, problems),
  ['0:field:f1', '0:order_number', '1:type', 'body']);
  assert.equal(ic370.composerButtonLabel(ROUTE_DESTINATIONS, null, 2), 'Создать запросы: 2');
  assert.deepEqual([1, 2, 5, 11, 21, 22].map(ic370.pluralRequests),
    ['запрос', 'запроса', 'запросов', 'запросов', 'запрос', 'запроса']);
  assert.equal(ic370.pluralReasons(3), 'причины');
});

test('таймеры запроса: ждёт, в работе, до срока и просрочка; у закрытого — за сколько решён', () => {
  const now = new Date('2026-12-17T10:30:00+05:00');
  assert.equal(ic370.fmtSpan(40000), '40 с');
  assert.equal(ic370.fmtSpan(12 * 60000), '12 мин');
  assert.equal(ic370.fmtSpan((2 * 60 + 5) * 60000), '2 ч 05 мин');
  assert.equal(ic370.fmtSpan((3 * 24 + 4) * 3600000), '3 д 4 ч');
  const waiting = { created_at: '2026-12-17T10:18:00+05:00', accept_due_at: '2026-12-17T10:33:00+05:00' };
  assert.deepEqual(ic370.requestTimers(waiting, now).map((item) => [item.key, item.text, item.tone]),
    [['wait', '12 мин', ''], ['due', '3 мин', 'amber']]);
  assert.deepEqual(ic370.timerLine(ic370.requestTimers(waiting, now)), { text: 'Ждёт принятия 12 мин · до срока 3 мин', tone: 'amber' });
  const late = { created_at: '2026-12-17T08:00:00+05:00', accepted_at: '2026-12-17T08:20:00+05:00',
    resolve_due_at: '2026-12-17T10:00:00+05:00', overdue: 'resolve' };
  assert.deepEqual(ic370.timerLine(ic370.requestTimers(late, now)), { text: 'В работе 2 ч 10 мин · просрочен на 30 мин', tone: 'red' });
  const paused = { ...late, paused: true };
  assert.equal(ic370.requestTimers(paused, now).find((item) => item.key === 'due').text, 'на паузе');
  const closed = { closed: true, stage: 'resolved', created_at: '2026-12-17T08:00:00+05:00',
    accepted_at: '2026-12-17T08:20:00+05:00', resolved_at: '2026-12-17T10:10:00+05:00' };
  assert.deepEqual(ic370.timerLine(ic370.requestTimers(closed, now)), { text: 'Решён за 2 ч 10 мин', tone: '' });
  assert.deepEqual(ic370.requestTimers(null), []);
});

test('ссылка на запрос и причины для исправления — только последний уровень', () => {
  assert.equal(ic370.requestLink(15, 'https://icorehub.kz/', '/'), 'https://icorehub.kz/?view=client_cards&cc_request=15');
  assert.equal(ic370.requestLink(15, 'https://site', '/OTP/'), 'https://site/OTP/?view=client_cards&cc_request=15');
  const tree = [
    { id: 1, title: 'Запрос', audience: 'driver', children: [
      { id: 2, title: 'L2', children: [{ id: 3, title: 'Разморозка' }, { id: 4, title: 'Скрыта', is_active: false }] },
      { id: 5, title: 'Супервайзеру' }] },
    { id: 6, title: 'Предложение', audience: 'client' },
  ];
  assert.deepEqual(ic370.reasonLeafOptions(tree), [
    { value: '1:3', label: 'Водитель · Запрос → L2 → Разморозка' },
    { value: '1:5', label: 'Водитель · Запрос → Супервайзеру' },
    { value: '6:', label: 'Клиент · Предложение' },
  ]);
  assert.deepEqual(ic370.topicFromValue('1:3'), { category_id: 1, subcategory_id: 3 });
  assert.deepEqual(ic370.topicFromValue('6:'), { category_id: 6, subcategory_id: null });
});

test('звук: только когда «нового» стало больше; первое число после входа — тишина', async () => {
  const sounds = await import('../src/components/client_cards/requestSounds.js');
  assert.equal(sounds.shouldChime(null, 3), false);
  assert.equal(sounds.shouldChime(2, 3), true);
  assert.equal(sounds.shouldChime(3, 2), false);
  assert.deepEqual(Object.keys(sounds.MELODIES), ['chime', 'ping', 'double', 'rise', 'soft']);
  const played = [];
  let loads = 0;
  const chime = sounds.createRequestChime({
    loadSound: async () => { loads += 1; return { enabled: true, name: 'rise' }; },
    play: (name) => { played.push(name); return true; },
  });
  assert.equal(await chime.update(2), false);
  assert.equal(await chime.update(2), false);
  assert.equal(await chime.update(3), true);
  assert.equal(await chime.update(1), false);
  assert.equal(await chime.update(4), true);
  assert.deepEqual(played, ['rise', 'rise']);
  assert.equal(loads, 1);
  // Выключил звук — тишина; вышел и вошёл другой — снова «первое число».
  const quiet = sounds.createRequestChime({ loadSound: async () => ({ enabled: false, name: 'chime' }), play: () => true });
  await quiet.update(1);
  assert.equal(await quiet.update(5), false);
  chime.reset();
  assert.equal(await chime.update(9), false);
  chime.dispose();
  quiet.dispose();
});

// ─── Исходящие звонки (владелец, 18.12.2026) ─────────────────────────────────
// «Без какого либо переключения, а просто пометка что это исход, так же фильтры нужные».

test('18.12: у исходящих своё дерево причин; пока оно пустое — причины входящих', async () => {
  const rules = await import('../src/components/client_cards/cardRules.js');
  const tree = [
    { id: 1, title: 'Заказы', audience: 'driver', children: [] }, // без признака — сервер до 18.12: входящие
    { id: 2, title: 'Жалоба', audience: 'client', direction: 'in', children: [] },
    { id: 3, title: 'Напоминание', audience: 'driver', direction: 'out', children: [] },
  ];
  const ids = (list) => list.map((node) => node.id);
  assert.deepEqual(ids(rules.categoriesOfDirection(tree, 'in')), [1, 2]);
  assert.deepEqual(ids(rules.categoriesOfDirection(tree, 'out')), [3]);
  // Карточка переписки «Чатов Тез» — обращение входящее: причины входящих.
  assert.deepEqual(ids(rules.categoriesOfDirection(tree, 'chat')), [1, 2]);
  // Фильтр «Все» ('') — оба дерева.
  assert.deepEqual(ids(rules.categoriesOfDirection(tree, '')), [1, 2, 3]);
  // Исходящих ещё нет: карточка исходящего звонка берёт входящие, редактор настроек — нет.
  assert.deepEqual(ids(rules.categoriesOfDirection(tree.slice(0, 2), 'out')), [1, 2]);
  assert.deepEqual(rules.categoriesOfDirection(tree.slice(0, 2), 'out', { fallback: false }), []);
  // Продолжение обращения переносит только причины дерева этого звонка.
  assert.deepEqual(rules.topicsInTree([{ category_id: 1 }, { category_id: 3 }], rules.categoriesOfDirection(tree, 'out')),
    [{ category_id: 3 }]);
});

test('18.12: в общих списках причин у двух деревьев — подпись направления, у одного — без неё', async () => {
  const rules = await import('../src/components/client_cards/cardRules.js');
  const tree = [
    { id: 1, title: 'Запрос', audience: 'driver', direction: 'in', children: [] },
    { id: 3, title: 'Запрос', audience: 'driver', direction: 'out', children: [] },
  ];
  assert.deepEqual(rules.reasonFilterOptions(tree).map((item) => item.label), ['Входящие · Запрос', 'Исходящие · Запрос']);
  assert.deepEqual(rules.reasonLinkOptions(tree).map((item) => [item.label, item.name]),
    [['Входящие · Запрос', 'Запрос'], ['Исходящие · Запрос', 'Запрос · исход']]);
  assert.deepEqual(rules.reasonFilterOptions(rules.categoriesOfDirection(tree, 'out')).map((item) => item.label), ['Запрос']);
});

test('18.12: фильтр «Какие звонки» уходит серверу и считается среди выбранных фильтров', async () => {
  const rules = await import('../src/components/client_cards/cardRules.js');
  assert.deepEqual(rules.DIRECTION_FILTERS.map((item) => [item.value, item.label]),
    [['', 'Все'], ['in', 'Входящие'], ['out', 'Исходящие']]);
  assert.equal(rules.EMPTY_REQUEST_FILTERS.direction, '');
  assert.equal(rules.requestListParams({ filters: { direction: 'out' } }).direction, 'out');
  assert.equal('direction' in rules.requestListParams({ filters: { direction: '' } }), false);
  assert.equal('direction' in rules.requestListParams({ filters: { direction: 'всё' } }), false);
  assert.equal(rules.activeFilterCount({ direction: 'in' }), 1);
  // Фильтр на виду — в число под «Ещё фильтры» он не входит.
  assert.equal(rules.moreFilterCount({ direction: 'in' }), 0);
});

test('18.12: раздел не делится на «Входящие / Исходящие» — фильтр стоит в каждой вкладке', () => {
  const app = source('../src/App.jsx');
  assert.doesNotMatch(app, /client_cards_directions/);
  for (const file of ['RequestsList.jsx', 'JournalTab.jsx', 'AnalyticsTab.jsx', 'ReportTab.jsx']) {
    assert.match(source(`../src/components/client_cards/${file}`), /options=\{DIRECTION_FILTERS\}/, file);
  }
  // Карточка звонка в телефоне — по дереву своего направления.
  assert.match(source('../src/client_card_embed/CallCard.jsx'), /categoriesOfDirection\(boot\.categories, card\.direction\)/);
});

test('18.12: фильтр направления и причины исходящих — только у сервера, который их понимает', () => {
  // Сайт выходит раньше сервера: старый молча пропустил бы фильтр, а исходящую причину записал бы во входящие.
  const view = source('../src/components/client_cards/ClientCardsView.jsx');
  assert.match(view, /const directionsOn = Array\.isArray\(boot\?\.directions\)/);
  assert.equal((view.match(/directions=\{directionsOn\}/g) || []).length, 4);
  for (const file of ['RequestsList.jsx', 'JournalTab.jsx', 'AnalyticsTab.jsx', 'ReportTab.jsx']) {
    const text = source(`../src/components/client_cards/${file}`);
    assert.match(text, /directions = false/, file);
    // В «Отчёте» с «Чатами» фильтр направления убирается: у переписки направления нет.
    assert.match(text, /\{directions(?: && channel !== 'chat')? && \(\s*(<div[^>]*>\s*)?<IosSegmented value=\{(filters\.)?direction\}/, file);
  }
  const settings = source('../src/components/client_cards/SettingsTab.jsx');
  assert.match(settings, /const directionsOn = Array\.isArray\(boot\.directions\)/);
  assert.match(settings, /\{directionsOn && \(\s*<Section title="Причины исходящих звонков"/);
  assert.match(settings, /title=\{directionsOn \? 'Причины входящих звонков' : 'Причины обращений'\}/);
});

test('18.12: «Линия / Чаты» и плитки по водителям, клиентам и третьим лицам — только у сервера, который их понимает', () => {
  // Владелец: «деление между клиентами, водителями и посторонним обращением именно по сводкам, так же чаты/линия отдельно».
  const view = source('../src/components/client_cards/ClientCardsView.jsx');
  assert.match(view, /const channelsOn = Array\.isArray\(boot\?\.channels\)/);
  assert.match(view, /<ReportTab[^>]*channels=\{channelsOn\}/);
  const tab = source('../src/components/client_cards/ReportTab.jsx');
  assert.match(tab, /channels = false/);
  assert.match(tab, /\{channels && \(\s*<IosSegmented value=\{channel\} options=\{CHANNEL_FILTERS\}/);
  // Канал — параметром всем отчётам и выгрузкам; с «Чатами» направление сбрасывается.
  assert.match(tab, /channel: channel \|\| undefined/);
  assert.match(tab, /if \(value === 'chat'\) setDirection\(''\)/);
  // Плитки веток — только когда сервер их прислал.
  assert.match(tab, /Array\.isArray\(data\.audiences\) && <AudienceTiles audiences=\{data\.audiences\} done=\{done\} \/>/);
  assert.deepEqual(CHANNEL_FILTERS.map((item) => item.value), ['', 'line', 'chat']);
  assert.deepEqual(CHANNEL_FILTERS.map((item) => item.label), ['Все', 'Линия', 'Чаты']);
  assert.deepEqual(Object.values(AUDIENCE_GROUP_LABELS), ['Водители', 'Клиенты', 'Третьи лица']);
});

test('18.12: новая причина и подтема сохраняются сами — по Enter и когда поле покинули, без кнопки', () => {
  // Владелец: «пока не пропишешь нужную тему и не нажмешь + новый, он не сохраняется… чтобы все сохранялось автоматом».
  const settings = source('../src/components/client_cards/SettingsTab.jsx');
  const addLine = settings.slice(settings.indexOf('export function AddLine'), settings.indexOf('function ReasonNode'));
  assert.ok(addLine.length > 200);
  assert.match(addLine, /onBlur=\{submit\}/);
  assert.match(addLine, /event\.key === 'Enter' && !event\.shiftKey/);
  assert.doesNotMatch(addLine, /Добавить|<button/);
  // Занято другим сохранением — набранное ждёт и уходит следом; не записалось — возвращается в поле.
  assert.match(addLine, /if \(busy\) \{ queued\.current = true; return; \}/);
  assert.match(addLine, /if \(!busy && queued\.current\) submit\(\)/);
  assert.match(addLine, /setText\(\(now\) => \(now\.trim\(\) \? `\$\{raw\}\\n\$\{now\}` : raw\)\)/);
});

// ─── Отчёты 18.12.2026: «Тематика по городам», «Реестр запросов», «Ошибки в категориях» ─────

test('18.12: тон ячейки «Тематики по городам» — сколько обращений, как в выгрузке', async () => {
  const rules = await import('../src/components/client_cards/cardRules.js');
  // Те же ступени, что client_cards/rules.py: heat_level (tests/test_client_cards.py).
  assert.deepEqual([0, 1, 2, 4, 5, 9, 10, 16, 40].map((count) => rules.heatLevel(count, 16)), [0, 1, 2, 2, 3, 3, 4, 4, 4]);
  assert.equal(rules.heatLevel(1, 0), 0);
  assert.equal(rules.heatLevel(undefined, 5), 0);
  // Один звонок из трёх в маленьком городе — самая светлая ступень, а не самая тёмная.
  assert.equal(rules.heatLevel(1, 48), 1);
});

test('18.12: города колонками — «Город не указан» последним, строки — по веткам «кто обратился»', async () => {
  const rules = await import('../src/components/client_cards/cardRules.js');
  const table = { cities: [{ city: 'Алматы', count: 9 }, { city: '', count: 5 }, { city: 'Астана', count: 3 }] };
  assert.deepEqual(rules.cityColumns(table), ['Алматы', 'Астана', '']);
  const tree = [
    { id: 1, title: 'Запрос', audience: 'driver', children: [{ id: 2, title: 'L2', children: [{ id: 3, title: 'Разморозка', children: [] }] }] },
    { id: 9, title: 'Консультация', audience: 'client', children: [] },
  ];
  const open = rules.cityTableRows(tree, () => true);
  assert.deepEqual(open.map((row) => (row.kind === 'section' ? `# ${row.label}` : `${row.depth}:${row.node.title}`)),
    ['# Водитель', '0:Запрос', '1:L2', '2:Разморозка', '# Клиент', '0:Консультация']);
  // Свёрнутая причина прячет подтемы; одна ветка — без заголовка.
  const closed = rules.cityTableRows(tree.slice(0, 1), (id) => id !== 2);
  assert.deepEqual(closed.map((row) => `${row.node.title}:${row.open}`), ['Запрос:true', 'L2:false']);
  assert.deepEqual(rules.parentIds(tree), [1, 2]);
});

test('18.12: в ошибке оператора — только то, что отличается', async () => {
  const rules = await import('../src/components/client_cards/cardRules.js');
  assert.deepEqual(rules.topicDiff('Запрос → L2 (ООЗ) → Изменение статуса заказа → Завершение заказа',
    'Запрос → L2 (ООЗ) → Изменение статуса заказа → Отмена заказа'), {
    context: ['Запрос', 'L2 (ООЗ)', 'Изменение статуса заказа'], from: ['Завершение заказа'], to: ['Отмена заказа'] });
  assert.deepEqual(rules.topicDiff('А → Б', 'А → Б'), { context: ['А'], from: ['Б'], to: ['Б'] });
  assert.deepEqual(rules.topicDiff('', 'Заказы → Отмена'), { context: [], from: [], to: ['Заказы', 'Отмена'] });
  const items = [{ id: 1, operator_id: 3 }, { id: 2, operator_id: null }, { id: 3, operator_id: 3 }];
  assert.deepEqual(rules.correctionsOf(items, 3).map((item) => item.id), [1, 3]);
  assert.deepEqual(rules.correctionsOf(items, undefined).map((item) => item.id), [2]);
});

test('18.12: страница реестра не выходит за края', async () => {
  const rules = await import('../src/components/client_cards/cardRules.js');
  const items = Array.from({ length: 120 }, (_, index) => index + 1);
  const second = rules.pageOf(items, 2, 50);
  assert.deepEqual([second.page, second.pageCount, second.from, second.to, second.rows[0]], [2, 3, 51, 100, 51]);
  assert.deepEqual([rules.pageOf(items, 9, 50).page, rules.pageOf(items, 9, 50).to], [3, 120]);
  assert.deepEqual(rules.pageOf([], 1, 50), { rows: [], page: 1, pageCount: 1, from: 0, to: 0 });
});

test('18.12: вкладка «Отчёт» — по списку отчётов с сервера, главе ООЗ без переключателя', () => {
  const view = source('../src/components/client_cards/ClientCardsView.jsx');
  assert.match(view, /const reportViews = Array\.isArray\(boot\?\.report_views\)/);
  assert.match(view, /canReport && \{ value: 'report', label: 'Отчёт' \}/);
  const tab = source('../src/components/client_cards/ReportTab.jsx');
  assert.match(tab, /\{options\.length > 1 && \(\s*<IosSegmented value=\{active\} options=\{options\}/);
  // Отчёт «Обращения» грузится, только когда открыт: главе ООЗ он закрыт.
  assert.match(tab, /\{active === 'cards' && <CardsReport /);
  // В одном окне — один вид «i» (общий InfoHint), системных выпадашек нет.
  for (const file of ['ReportTab.jsx', 'ReportViews.jsx']) {
    const code = source(`../src/components/client_cards/${file}`);
    assert.doesNotMatch(code, /IosHint/, file);
    assert.doesNotMatch(code, /<select\b/, file);
  }
});

// ─── Карточка запроса 18.12.2026: фото сразу, альбомы, внутренний комментарий, запрос на месте списка ─────

test('18.12: фото одного автора подряд — альбом, комментарий и строки истории — отдельно', async () => {
  const thread = await import('../src/components/client_cards/requestThread.js');
  const photo = (id, at, extra = {}) => ({ id, direction: 'out', author_user_id: 30, author_name: 'Анна',
    created_at: `2026-12-18T16:31:${at}+05:00`, body: '', file: { kind: 'photo', name: `s${id}.webp` }, ...extra });
  const messages = [
    { id: 1, direction: 'out', author_user_id: 30, author_name: 'Анна', created_at: '2026-12-18T16:31:00+05:00', body: 'прошу сменить номер' },
    photo(2, '05'), photo(3, '09'), photo(4, '16'),
    { id: 5, direction: 'event', body: 'taken', author_name: 'Ольга', created_at: '2026-12-18T16:32:00+05:00' },
    { id: 6, direction: 'note', author_user_id: 41, author_name: 'Ольга', body: 'уточняю у Тез', created_at: '2026-12-18T16:33:00+05:00' },
    { id: 7, direction: 'in', author_user_id: 41, author_name: 'Ольга', body: 'Есть второй аккаунт', created_at: '2026-12-18T16:34:00+05:00' },
    photo(8, '50', { direction: 'in', author_user_id: 41, author_name: 'Ольга' }),
  ];
  const items = thread.threadItems(messages);
  assert.deepEqual(items.map((item) => item.type), ['message', 'album', 'line', 'note', 'message', 'message']);
  assert.deepEqual(items[1].messages.map((item) => item.id), [2, 3, 4]);
  // Фото другого автора или с подписью — своей плашкой; пауза больше двух минут — новый альбом.
  const later = thread.threadItems([photo(2, '05'), { ...photo(3, '05'), created_at: '2026-12-18T16:40:00+05:00' }]);
  assert.deepEqual(later.map((item) => item.type), ['message', 'message']);
  const captioned = thread.threadItems([photo(2, '05'), photo(3, '06', { body: 'вот' })]);
  assert.deepEqual(captioned.map((item) => item.type), ['message', 'message']);
  assert.deepEqual(thread.threadPhotos(messages).map((item) => item.id), [2, 3, 4, 8]);
});

test('18.12: превью фото держит место по его размерам и не растягивает маленькое', async () => {
  const thread = await import('../src/components/client_cards/requestThread.js');
  assert.deepEqual(thread.fitPhoto(2560, 1440, 300, 260), { width: 300, height: 169 });
  assert.deepEqual(thread.fitPhoto(720, 1600, 300, 260), { width: 117, height: 260 });
  assert.deepEqual(thread.fitPhoto(120, 80, 300, 260), { width: 120, height: 80 });
  // Без размеров (фото до 18.12) — 4:3 по ширине.
  assert.deepEqual(thread.fitPhoto(null, null, 300, 260), { width: 300, height: 225 });
  assert.deepEqual([1, 2, 3, 4, 5, 7].map(thread.albumColumns), [1, 2, 3, 2, 3, 3]);
});

test('18.12: запрос открывается на месте списка — без окна, с переходом и экраном во всю высоту', () => {
  const list = source('../src/components/client_cards/RequestsList.jsx');
  assert.doesNotMatch(list, /IosModal/);
  assert.match(list, /<SwapView viewKey=\{open \? `request:\$\{open\.id\}` : 'list'\}/);
  assert.match(list, /variant="page" onBack=\{closeRequest\}/);
  // Строка статусов — над списком и над открытым запросом («вот эту плашку оставить»): вне SwapView, и по ней —
  // назад к списку с выбранным статусом.
  const strip = list.indexOf('<StageStrip items={strip} value={stage} onChange={chooseStage} />');
  assert.ok(strip > 0 && strip < list.indexOf('<SwapView'), 'строка статусов стоит над сменой экранов');
  assert.equal(list.match(/<StageStrip /g).length, 1);
  assert.match(list, /const chooseStage = \(value\) => \{\s*setStage\(value\);\s*if \(open\) closeRequest\(\);/);
  const panel = source('../src/components/client_cards/RequestsPanel.jsx');
  // Фото — превью в переписке и просмотр на весь экран, а не ссылка-файл.
  assert.match(panel, /<PhotoAlbum messages=\{album \? item\.messages : \[message\]\}/);
  assert.match(panel, /<PhotoViewer api=\{api\}/);
});

test('18.12: внутренний комментарий — кнопкой «Комментарий» в шапке запроса, поле — внизу, без переключателя', () => {
  const panel = source('../src/components/client_cards/RequestsPanel.jsx');
  // «Не переключением, а просто нажатием на кнопку, как в чат2деск»; «кнопка комментария должна быть в данной части
  // экрана» — в шапке запроса, как «Заметка» в шапке чата ChatApp. Нажатие открывает внизу поле комментария.
  assert.match(panel, /const noteButton = canNote && \(\s*<button type="button" onClick=\{\(\) => setNoteOpen\(\(value\) => !value\)\} aria-pressed=\{noteOpen\}/);
  const header = panel.slice(panel.indexOf('data-request-header'), panel.indexOf('<section className={`flex min-h-[440px]'));
  assert.match(header, /Запрос №\{requestId\}<\/h2>[\s\S]*\{noteButton && <div className="shrink-0 self-center">\{noteButton\}<\/div>\}/);
  // Кнопка объявлена до шапки окна телефона, которая её тоже ставит (иначе — обращение до объявления).
  assert.ok(panel.indexOf('const noteButton = ') < panel.indexOf('const headerBlock = ('));
  // Поле комментария — своё (черновик ответа не теряется), сохранение — своей ручкой; рядом с «Отправить» кнопки нет.
  assert.match(panel, /const saveNote = async \(\) => \{\s*const body = noteText\.trim\(\);[\s\S]{0,160}api\.addNote\(requestId, body\)/);
  assert.match(panel, /\{writingNote \? noteComposer : \(sendable && composer\)\}/);
  const composer = panel.slice(panel.indexOf('const composer = ('), panel.indexOf('const closedRow = '));
  assert.doesNotMatch(composer, /saveNote|Комментарий/);
  assert.doesNotMatch(panel, /noteMode|label: 'Внутренний комментарий'/);
  // Оператору кнопки нет: она только у тех, кому сервер открыл комментарии (can_note).
  assert.match(panel, /const canNote = Boolean\(detail\.can_note\);/);
});

test('18.12: переписка как в чатах ChatApp — лента по центру, дни плашками, свои справа зелёным', () => {
  const panel = source('../src/components/client_cards/RequestsPanel.jsx');
  const chat = source('../src/components/wazzup/WazzupChatsView.jsx');
  // Те же цвета, что у плашек ChatApp: своё — зелёное, чужое — белое с рамкой, полотно — серое.
  for (const color of ['rounded-br-md bg-[#dcf8c6]', 'rounded-bl-md bg-white', 'ring-1 ring-slate-200/60', 'bg-[#f2f2f7]',
    'max-w-[1040px]', 'rounded-full bg-slate-500/10 px-3 py-1 text-[11px] font-medium text-slate-500']) {
    assert.ok(chat.includes(color), `в ChatApp: ${color}`);
    assert.ok(panel.includes(color), `в запросе: ${color}`);
  }
  assert.match(panel, /rows\.map\(\(item\) => \{\s*if \(item\.type === 'day'\) return <DayPill/);
  // Тёмная тема — те же цвета, что у ChatApp.
  const css = source('../src/styles.css');
  assert.match(css, /html\[data-otp-theme='dark'\] \.otp-req-out \{ background-color: #203b31 !important; \}/);
});

test('18.12: дни в переписке — «Сегодня», «Вчера», «16 декабря»; имя — над первой плашкой серии', async () => {
  const thread = await import('../src/components/client_cards/requestThread.js');
  assert.equal(thread.dayLabel('2026-12-18', '2026-12-18'), 'Сегодня');
  assert.equal(thread.dayLabel('2026-12-17', '2026-12-18'), 'Вчера');
  assert.equal(thread.dayLabel('2026-12-16', '2026-12-18'), '16 декабря');
  assert.equal(thread.dayLabel('2025-12-31', '2026-01-01'), 'Вчера');
  assert.equal(thread.dayLabel('2025-11-30', '2026-01-02'), '30 ноября 2025');
  assert.equal(thread.dayLabel('', '2026-12-18'), '');
  const at = (day, time) => `2026-12-${day}T${time}:00+05:00`;
  const items = thread.threadItems([
    { id: 1, direction: 'out', author_user_id: 30, author_name: 'Анна', created_at: at(17, '23:50'), body: 'прошу' },
    { id: 2, direction: 'out', author_user_id: 30, author_name: 'Анна', created_at: at(18, '09:00'), body: 'напоминаю' },
    { id: 3, direction: 'out', author_user_id: 30, author_name: 'Анна', created_at: at(18, '09:01'), body: 'срочно' },
    { id: 4, direction: 'in', author_user_id: 41, author_name: 'Ольга', created_at: at(18, '09:05'), body: 'смотрю' },
    { id: 5, direction: 'event', author_name: 'Ольга', created_at: at(18, '09:06'), body: 'taken' },
    { id: 6, direction: 'in', author_user_id: 41, author_name: 'Ольга', created_at: at(18, '09:07'), body: 'готово' },
  ]);
  const rows = thread.threadWithDays(items, '2026-12-18');
  assert.deepEqual(rows.map((row) => (row.type === 'day' ? row.label : `${row.type}:${row.message.id}${row.showAuthor ? '+' : ''}`)),
    ['Вчера', 'message:1+', 'Сегодня', 'message:2+', 'message:3', 'message:4+', 'line:5', 'message:6+']);
});

test('18.12: карточка клиента в запросе — раскрытием в правой панели, а не окном', () => {
  const view = source('../src/components/client_cards/ClientCardsView.jsx');
  assert.doesNotMatch(view, /CardDetail/);
  const info = source('../src/components/client_cards/RequestInfo.jsx');
  assert.match(info, /<Disclosure open=\{open\}>[\s\S]{0,600}<CardDetailContent api=\{api\}/);
  assert.doesNotMatch(info, /IosModal|onOpenCard/);
  // Окно обращения в журнале и в телефоне — то же содержимое.
  const detail = source('../src/components/client_cards/CardDetail.jsx');
  assert.match(detail, /<IosModal[\s\S]*<CardDetailContent api=\{api\} detail=\{detail\}/);
});
