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
  appendToColumn, initialsOf, isMine, mergeBoard, moveOnBoard, replaceOnBoard, requestBadge, requestTitle,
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
  // Два вида ссылок, названные владельцем 12.11.2026.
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
  // Причины, комментарий и запрос в отдел открываются по personKnown, а не только по аккаунту.
  assert.equal((card.match(/\{personKnown && \(/g) || []).length, 3);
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

// ─── Доска «Запросы» ─────────────────────────────────────────────────────────

const board = () => ([
  { stage: 'new', label: 'Новое обращение', total: 3, items: [{ id: 3, stage: 'new' }, { id: 2, stage: 'new' }] },
  { stage: 'in_work', label: 'В работе', total: 1, items: [{ id: 1, stage: 'in_work' }] },
  { stage: 'resolved', label: 'Решено', total: 0, items: [] },
]);

test('доска: перенесённая карточка встаёт наверх новой колонки, счётчики сходятся', () => {
  const before = board();
  const after = moveOnBoard(before, 2, 'resolved');
  assert.deepEqual(after.map((column) => [column.stage, column.total, column.items.map((item) => item.id)]), [
    ['new', 2, [3]], ['in_work', 1, [1]], ['resolved', 1, [2]],
  ]);
  assert.deepEqual(after[2].items[0], { id: 2, stage: 'resolved', stage_label: 'Решено', closed: true });
  // Исходные колонки не тронуты — откат после отказа сервера берёт их из ответа, а не из памяти.
  assert.deepEqual(before, board());
  assert.deepEqual(moveOnBoard(after, 1, 'new')[0].items.map((item) => item.id), [1, 3]);
  // Той же колонки, неизвестной карточки и неизвестной стадии перенос не меняет.
  assert.equal(moveOnBoard(before, 3, 'new'), before);
  assert.equal(moveOnBoard(before, 99, 'resolved'), before);
  assert.equal(moveOnBoard(before, 3, 'nowhere'), before);
  assert.deepEqual(moveOnBoard(null, 1, 'new'), []);
});

test('доска: свежий запрос заменяет карточку на месте, догрузка колонки без повторов', () => {
  const updated = replaceOnBoard(board(), { id: 2, stage: 'new', unread: 0, stage_changed_by_name: 'Анна' });
  assert.deepEqual(updated[0].items[1], { id: 2, stage: 'new', unread: 0, stage_changed_by_name: 'Анна' });
  assert.equal(replaceOnBoard(board(), null).length, 3);
  const more = appendToColumn(board(), 'new', [{ id: 2, stage: 'new' }, { id: 0, stage: 'new' }]);
  assert.deepEqual(more[0].items.map((item) => item.id), [3, 2, 0]);
  assert.deepEqual(more[1], board()[1]);
});

test('доска: фоновый опрос не сбрасывает «Показать ещё», а перенесённое уходит из хвоста', () => {
  // На экране колонка догружена: 4 карточки при первой порции в 2.
  const screen = [
    { stage: 'new', label: 'Новое обращение', total: 4, items: [5, 4, 3, 2].map((id) => ({ id, stage: 'new' })) },
    { stage: 'resolved', label: 'Решено', total: 0, items: [] },
  ];
  // Опрос: пришёл новый №6, а №3 тем временем закрыли — он наверху «Решено».
  const fresh = [
    { stage: 'new', label: 'Новое обращение', total: 4, items: [6, 5].map((id) => ({ id, stage: 'new' })) },
    { stage: 'resolved', label: 'Решено', total: 1, items: [{ id: 3, stage: 'resolved' }] },
  ];
  const merged = mergeBoard(screen, fresh);
  assert.deepEqual(merged[0].items.map((item) => item.id), [6, 5, 4, 2]);
  assert.deepEqual(merged[1].items.map((item) => item.id), [3]);
  assert.equal(merged[0].total, 4);
  // Не догружали — колонка ровно как в опросе; доски ещё не было — берём ответ целиком.
  const plain = mergeBoard(fresh, screen);
  assert.deepEqual(plain[0].items.map((item) => item.id), [5, 4, 3, 2]);
  assert.equal(mergeBoard(null, fresh), fresh);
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
  assert.equal(initialsOf('Анна  Оператор Иванова'), 'АО');
  assert.equal(initialsOf(''), '');
});

test('доска подключена: вкладка «Запросы» — доска, окно запроса — та же переписка, что в телефоне', () => {
  const view = source('../src/components/client_cards/ClientCardsView.jsx');
  assert.match(view, /<RequestsBoard key=\{departmentId\}/);
  assert.doesNotMatch(view, /RequestsPanel/);
  assert.match(view, /canJournal && \{ value: 'journal', label: 'Обращения' \}/);
  const boardCode = source('../src/components/client_cards/RequestsBoard.jsx');
  assert.match(boardCode, /import \{ Thread \} from '\.\/RequestsPanel';/);
  assert.match(boardCode, /api\.setRequestStage\(item\.id, stage\)/);
  // Тянуть карточки и бросать в колонки можно только тем, кто ведёт доску.
  assert.match(boardCode, /draggable=\{canMove\}/);
  assert.match(boardCode, /const dropProps = canMove \?/);
  const api = source('../src/components/client_cards/cardsApi.js');
  assert.match(api, /board: \(params\) => axios\.get\(url\('\/requests\/board'\)/);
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
  for (const file of ['ClientCardsView', 'JournalTab', 'ReportTab', 'SettingsTab', 'RequestsPanel', 'RequestsBoard', 'RequestComposer', 'CardDetail']) {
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
