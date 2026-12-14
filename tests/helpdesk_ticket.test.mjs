/*
 * Заявка в IT из «Задач» (владелец 27.11.2026): правила формы без React —
 * src/components/tasks/helpdeskTicket.js. Что защищаем: доску узнаём по тому же
 * ключу, что сервер; ответ ИИ не ломает выбранную тему и заполненное; в задачу
 * уходит то, что прочтёт сисадмин, — без разметки и без потерь.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
  HELPDESK_PROJECT_CODE,
  PLACE_ISSUE_TEXT,
  TICKET_TASK_PRIORITY,
  applyTicketAiResult,
  assigneeBaseForBoardChange,
  ticketDescriptionAddendum,
  checksAnswer,
  clipboardFiles,
  emptyHelpdeskTicket,
  emptyPlace,
  isHelpdeskProject,
  isPlaceFilled,
  isTicketTextFresh,
  missingTicketFields,
  normalizePlace,
  placeRequired,
  placeText,
  readableDate,
  requestFieldShown,
  sanitizeTicketFields,
  seedTicketDescription,
  splitAiPlace,
  ticketAiRequest,
  ticketExtraLines,
  ticketIssues,
  ticketLogPayload,
  ticketNeedsCompose,
  ticketRequestLines,
  ticketSignature,
  ticketTaskDescription,
  ticketTaskSubject,
  toggleTicketCheck,
  triedFieldKey,
} from '../src/components/tasks/helpdeskTicket.js';

const CATALOG = {
  op: { label: 'Отдел продаж (ОП)', categories: [{ name: 'Телефония', items: ['Нет звука', 'Не идут звонки'] }] },
  szov: {
    label: 'СЗоВ',
    categories: [
      { name: 'Телефония и Oktell', items: ['Не работают наушники/гарнитура', 'Нет исходящих'] },
      { name: 'Сетевые и интернет-проблемы', items: ['Отсутствует доступ в интернет'] },
    ],
  },
};
const ticket = (patch = {}) => ({ ...emptyHelpdeskTicket(), profile: 'szov', ...patch });
const at = (floor, department, workplace) => ({ floor, department, workplace });

test('доска заявок — по ключу, тому же, что у сервера', () => {
  assert.equal(isHelpdeskProject({ code: 'ITH', name: 'IT Helpdesk' }), true);
  assert.equal(isHelpdeskProject({ code: ' ith ' }), true);
  assert.equal(isHelpdeskProject({ code: 'BE', name: 'IT Helpdesk' }), false, 'по названию не узнаём — его правят');
  assert.equal(isHelpdeskProject(null), false);
  const python = readFileSync(new URL('../task_projects.py', import.meta.url), 'utf8');
  const match = python.match(/^HELPDESK_PROJECT_CODE\s*=\s*'([A-Z0-9]+)'/m);
  assert.ok(match, 'в task_projects.py есть HELPDESK_PROJECT_CODE');
  assert.equal(match[1], HELPDESK_PROJECT_CODE);
});

test('написанное до выбора доски становится описанием проблемы', () => {
  assert.equal(seedTicketDescription({ subject: ' Нет звука ', description: 'РМ 12, со вчера' }), 'Нет звука\nРМ 12, со вчера');
  assert.equal(seedTicketDescription({ subject: '', description: '' }), '');
});

test('поля ИИ: без ключа и повторов, тип из допустимых', () => {
  const fields = sanitizeTicketFields([
    { key: 'what', label: 'Что случилось', type: 'TEXTAREA', required: true, value: 'нет звука' },
    { key: 'what', label: 'дубль' },
    { key: '', label: 'без ключа' },
    { key: 'bad key!', label: 'кривой ключ' },
    { key: 'when', label: 'Когда', type: 'calendar' },
    // Схемы кабинетов больше нет: тип «workplace» — обычное поле.
    { key: 'seat', label: 'Место', type: 'workplace' },
  ]);
  assert.deepEqual(fields.map((field) => [field.key, field.type, field.required]), [
    ['what', 'textarea', true],
    ['when', 'text', false],
    ['seat', 'text', false],
  ]);
  assert.equal(fields[0].value, 'нет звука');
  assert.deepEqual(missingTicketFields(fields, { what: '  ' }).map((field) => field.key), ['what']);
  assert.deepEqual(missingTicketFields(fields, { what: 'нет звука' }), []);
});

test('отмеченные советы — ответ на «что уже пробовали»', () => {
  const fields = [{ key: 'what', label: 'Что случилось' }, { key: 'tried_before', label: 'Что уже пробовали' }];
  assert.equal(triedFieldKey(fields), 'tried_before');
  assert.equal(triedFieldKey([{ key: 'what', label: 'Что' }]), 'tried', 'нет такого поля — свой ключ');
  const base = ticket({ fields, checks: ['Переподключить гарнитуру', 'Выбрать устройство вывода'], done: [] });
  const first = toggleTicketCheck(base, 1);
  assert.deepEqual(first.done, [1]);
  assert.equal(first.values.tried_before, 'Пробовали, не помогло: Выбрать устройство вывода');
  const both = toggleTicketCheck({ ...base, ...first }, 0);
  assert.equal(both.values.tried_before, 'Пробовали, не помогло: Переподключить гарнитуру; Выбрать устройство вывода');
  const none = toggleTicketCheck({ ...base, ...toggleTicketCheck({ ...base, ...first }, 1) }, 99);
  assert.equal(checksAnswer(base.checks, []), '');
  assert.ok(Array.isArray(none.done));
});

test('свой текст в «Уже пробовали» отметки советов не затирают', () => {
  const fields = [{ key: 'tried', label: 'Уже пробовали' }];
  const base = ticket({ fields, checks: ['Переподключить гарнитуру', 'Проверить mute'], values: { tried: 'гарнитуру меняли.' } });
  const ticked = toggleTicketCheck(base, 0);
  assert.equal(ticked.values.tried, 'гарнитуру меняли; Пробовали, не помогло: Переподключить гарнитуру');
  const both = toggleTicketCheck({ ...base, ...ticked }, 1);
  assert.equal(both.values.tried, 'гарнитуру меняли; Пробовали, не помогло: Переподключить гарнитуру; Проверить mute');
  const back = toggleTicketCheck({ ...base, ...toggleTicketCheck({ ...base, ...both }, 0) }, 1);
  assert.equal(back.values.tried, 'гарнитуру меняли', 'сняли все отметки — остался свой текст');
});

test('подпись поля от ИИ — с заглавной', () => {
  const [field] = sanitizeTicketFields([{ key: 'what', label: 'что случилось / симптом', type: 'text' }]);
  assert.equal(field.label, 'Что случилось / симптом');
});

/* ─── Место: этаж, отдел, номер РМ (владелец 08.12.2026: «убрать выбор оп/сзов, после
   описания проблемы иишка выдает по типу - этаж -отдел -рм(просто номер вписать)») ─── */

test('место — строкой для сисадмина: «18 этаж, СЗоВ, РМ 16»', () => {
  assert.equal(placeText(at('18', 'СЗоВ', '16')), '18 этаж, СЗоВ, РМ 16');
  assert.equal(placeText(at('', 'ОП', '16, 17')), 'ОП, РМ 16, 17');
  assert.equal(placeText(at(' 17 ', '', '')), '17 этаж');
  // Написанное словами — как есть: подпись не дублируется и не прилипает к словам.
  assert.equal(placeText(at('18 этаж', 'Тез КЦ', 'РМ 5')), '18 этаж, Тез КЦ, РМ 5');
  assert.equal(placeText(at('цоколь', '', 'у окна')), 'цоколь, у окна');
  assert.equal(placeText(emptyPlace()), '');
  assert.equal(placeText(undefined), '');
  assert.equal(isPlaceFilled(at('', ' ', '')), false);
  assert.equal(isPlaceFilled(at('', '', '7')), true);
});

test('место от ИИ — без лишних подписей: «18 этаж» → 18, «РМ 16» → 16', () => {
  assert.deepEqual(normalizePlace(at('18 этаж', ' СЗоВ ', 'РМ 16')), at('18', 'СЗоВ', '16'));
  assert.deepEqual(normalizePlace(at('этаж 17', '', 'РМ16')), at('17', '', '16'));
  assert.deepEqual(normalizePlace(at('18-й этаж', '', '№ 3, 5')), at('18', '', '3, 5'));
  assert.deepEqual(normalizePlace(at('цокольный', '', 'РМ у окна')), at('цокольный', '', 'РМ у окна'));
  assert.deepEqual(normalizePlace(null), emptyPlace());
});

test('место в ответе ИИ: объектом place, полем прежнего промпта и полями floor/department', () => {
  // Новый промпт: place отдельно, в «Детали заявки» идут только остальные поля.
  const fresh = splitAiPlace({
    place: { needed: true, floor: '18', department: 'СЗоВ', workplace: '16' },
    form: { fields: [{ key: 'what', label: 'Что случилось' }] },
  });
  assert.deepEqual(fresh.place, at('18', 'СЗоВ', '16'));
  assert.deepEqual([fresh.required, fresh.shown], [true, true]);
  assert.deepEqual(fresh.fields.map((field) => field.key), ['what']);
  // Прежний промпт (сервер ещё не выложен): поле «Где (№ РМ)» со схемой — номер уходит в место.
  const old = splitAiPlace({ form: { fields: [
    { key: 'workplace', label: 'Где (№ РМ)', type: 'workplace', required: true, value: 'РМ 16' },
    { key: 'when', label: 'Когда' },
  ] } });
  assert.deepEqual(old.place, at('', '', '16'));
  assert.deepEqual([old.required, old.shown], [true, true]);
  assert.deepEqual(old.fields.map((field) => field.key), ['when']);
  // Модель не послушалась и отдала место полями — тоже место, а не «Детали заявки».
  const loose = splitAiPlace({ form: { fields: [
    { key: 'floor', label: 'Этаж', type: 'number', value: '17 этаж' },
    { key: 'Department', label: 'Отдел', type: 'text', value: 'ОП' },
    { key: 'seat', label: 'Для кого', type: 'workplace', value: 'РМ 70' },
  ] } });
  assert.deepEqual(loose.place, at('17', 'ОП', '70'));
  assert.equal(loose.required, false, 'поля необязательные — место не требуем');
  assert.equal(loose.shown, true);
  assert.deepEqual(loose.fields, []);
  // Место не нужно (учётная запись) — капсула не раскрывается; «false» строкой — тоже «нет».
  assert.deepEqual(
    [splitAiPlace({ place: { needed: 'false', floor: '', department: '', workplace: '' } }).required,
      splitAiPlace({ place: { needed: 'false', floor: '', department: '', workplace: '' } }).shown],
    [false, false],
  );
  assert.deepEqual(splitAiPlace({}).place, emptyPlace());
  assert.equal(splitAiPlace({ place: { needed: 'true' } }).required, true);
});

test('дозаполненное после сборки не теряется', () => {
  const fields = [
    { key: 'error_text', label: 'Текст ошибки' },
    { key: 'when', label: 'Когда началось' },
  ];
  const composed = ticket({
    description: 'нет звука',
    composedDescription: 'нет звука',
    fields,
    values: { error_text: '', when: 'сегодня' },
    title: 'Нет звука',
    text: '🔧 <b>Что:</b> нет звука\n🕒 <b>Когда:</b> сегодня',
  });
  const fresh = { ...composed, composed: true };
  fresh.composedSig = ticketSignature(fresh);
  assert.deepEqual(ticketExtraLines(fresh), [], 'свежий текст ИИ — ничего не дописываем');
  const stale = { ...fresh, values: { ...fresh.values, error_text: 'DNS_PROBE' } };
  assert.deepEqual(ticketExtraLines(stale), ['Текст ошибки: DNS_PROBE'], '«сегодня» уже в тексте — не дублируем');
  assert.equal(
    ticketTaskDescription(stale),
    '🔧 Что: нет звука\n🕒 Когда: сегодня\n\nДетали:\nТекст ошибки: DNS_PROBE',
  );
  // Место дописали после сборки — первой строкой «Детали», раз в тексте его нет.
  const placed = { ...fresh, place: at('18', 'СЗоВ', '27') };
  assert.deepEqual(ticketExtraLines(placed), ['Где: 18 этаж, СЗоВ, РМ 27']);
  const tried = ticket({ description: 'нет звука', fields, values: { tried: 'Пробовали, не помогло: Переподключить' } });
  assert.deepEqual(ticketExtraLines(tried), ['Пробовали, не помогло: Переподключить']);
});

test('«Все» — только на доске заявок и не уезжает с неё', () => {
  const ith = { id: 4, code: 'ITH' };
  const hr = { id: 1, code: 'HR' };
  const fin = { id: 2, code: 'FIN' };
  const values = { assignAll: false, assigneeIds: ['7'] };
  assert.deepEqual(assigneeBaseForBoardChange(values, hr, ith), { assignAll: true, assigneeIds: ['7'] });
  assert.deepEqual(assigneeBaseForBoardChange({ assignAll: true, assigneeIds: ['517', '2'] }, ith, hr), { assignAll: false, assigneeIds: [] });
  assert.equal(assigneeBaseForBoardChange(values, hr, fin), values, 'между обычными досками — как было');
  assert.deepEqual(assigneeBaseForBoardChange(values, null, ith).assignAll, true);
});

test('дописанное в описание после сборки идёт в задачу своим блоком', () => {
  const base = ticket({
    description: 'нет звука на РМ 5',
    text: '🔧 <b>Что:</b> нет звука\n📍 <b>Где:</b> РМ 5',
    composed: true,
  });
  const { patch } = applyTicketAiResult(base, { status: 'ready', ticket: { title: 'Нет звука', markdown: base.text } }, CATALOG);
  const composed = { ...base, ...patch };
  assert.equal(composed.composedDescription, 'нет звука на РМ 5');
  assert.equal(ticketDescriptionAddendum(composed), '', 'свежий текст — ничего не дописываем');
  const edited = { ...composed, description: 'нет звука на РМ 5. И микрофон на РМ 6 тоже' };
  assert.equal(ticketDescriptionAddendum(edited), 'нет звука на РМ 5. И микрофон на РМ 6 тоже');
  assert.equal(
    ticketTaskDescription(edited),
    '🔧 Что: нет звука\n📍 Где: РМ 5\n\nСо слов заявителя:\nнет звука на РМ 5. И микрофон на РМ 6 тоже',
  );
  // Черновик ИИ без «ready» тоже запоминает, из какого описания собран.
  const draft = applyTicketAiResult(ticket({ description: 'сломан ПК' }), { status: 'draft', ticket: { markdown: 'ПК' } }, CATALOG).patch;
  assert.equal(draft.composedDescription, 'сломан ПК');
  assert.equal(ticketDescriptionAddendum(ticket({ description: 'без ИИ' })), '', 'без текста ИИ описание и так уходит целиком');
});

test('ИИ: тема из каталога, выбранную человеком не трогает без пометки', () => {
  const fromEmpty = applyTicketAiResult(ticket(), {
    status: 'draft', category: 'телефония и oktell ', subcategory: 'Не работают наушники/гарнитура', priority: 'high',
  }, CATALOG).patch;
  assert.equal(fromEmpty.category, 'Телефония и Oktell', 'строка — из каталога, а не из ответа');
  assert.equal(fromEmpty.subcategory, 'Не работают наушники/гарнитура');
  assert.equal(fromEmpty.priority, 'urgent');
  assert.equal(fromEmpty.aiPriority, 'high');

  const kept = applyTicketAiResult(ticket({ category: 'Сетевые и интернет-проблемы' }), {
    status: 'draft', category: 'Телефония и Oktell', subcategory: 'Нет исходящих',
  }, CATALOG).patch;
  assert.equal(kept.category, undefined, 'без category_adjusted тема человека остаётся');
  assert.equal(kept.subcategory, undefined, 'тип из чужой темы не подставляется');

  const adjusted = applyTicketAiResult(
    ticket({ category: 'Сетевые и интернет-проблемы', subcategory: 'Отсутствует доступ в интернет' }),
    { status: 'draft', category: 'Телефония и Oktell', subcategory: 'нет такого типа', category_adjusted: true, category_adjustment_note: 'Это про гарнитуру' },
    CATALOG,
  ).patch;
  assert.equal(adjusted.category, 'Телефония и Oktell');
  assert.equal(adjusted.subcategory, '', 'тип прежней темы новой не остаётся');
  assert.equal(adjusted.note, 'Это про гарнитуру');

  const unknown = applyTicketAiResult(ticket(), { status: 'draft', category: 'Выдуманная', priority: 'urgent!' }, CATALOG).patch;
  assert.equal(unknown.category, undefined);
  assert.equal(unknown.priority, undefined);
});

test('ИИ: заполненное не пропадает, отметки советов — по тексту', () => {
  const before = ticket({
    fields: [{ key: 'error_text', label: 'Текст ошибки', type: 'text' }, { key: 'since', label: 'С какого времени', type: 'text' }],
    values: { error_text: 'DNS_PROBE', since: '' },
    checks: ['А', 'Б'],
    done: [1],
  });
  const { patch, showPlace } = applyTicketAiResult(before, {
    status: 'draft',
    form: { fields: [{ key: 'since', label: 'С какого времени', required: true, value: 'с утра' }, { key: 'when', label: 'Когда' }] },
    checks: ['Б', 'В'],
  }, CATALOG);
  assert.deepEqual(patch.fields.map((field) => field.key), ['since', 'when', 'error_text']);
  assert.equal(patch.values.error_text, 'DNS_PROBE');
  assert.equal(patch.values.since, 'с утра', 'пустое поле берёт значение, распознанное ИИ');
  assert.equal(patch.values.when, '');
  assert.deepEqual(patch.checks, ['Б', 'В']);
  assert.deepEqual(patch.done, [0], 'отмеченный «Б» остался отмеченным на новом месте');
  // Место ИИ не спрашивал — капсула «+ РМ» остаётся как была.
  assert.deepEqual([patch.placeAsked, showPlace, 'place' in patch], [false, false, false]);
});

test('ИИ: место — в «+ РМ», написанное человеком остаётся, пустое заполняет ИИ', () => {
  const answer = {
    status: 'draft',
    place: { needed: true, floor: '18', department: 'СЗоВ', workplace: '16' },
    form: { fields: [{ key: 'what', label: 'Что случилось', required: true }] },
  };
  const first = applyTicketAiResult(ticket({ description: 'не включается монитор на 16 месте' }), answer, CATALOG);
  assert.deepEqual(first.patch.place, at('18', 'СЗоВ', '16'));
  assert.equal(first.patch.placeAsked, true);
  assert.equal(first.showPlace, true, 'капсула раскрывается сама');
  assert.deepEqual(first.patch.fields.map((field) => field.key), ['what'], 'второго поля РМ в «Детали заявки» нет');
  // Человек уже вписал отдел и номер — ИИ их не переписывает, дописывает только этаж.
  const own = applyTicketAiResult(ticket({ place: at('', 'ОП', '70') }), answer, CATALOG).patch;
  assert.deepEqual(own.place, at('18', 'ОП', '70'));
  // Всё уже вписано — место в ответе не трогаем.
  assert.equal('place' in applyTicketAiResult(ticket({ place: at('17', 'ОП', '70') }), answer, CATALOG).patch, false);
  // Место нужно, но в описании его нет — капсула раскрыта пустой, место обязательно.
  const empty = applyTicketAiResult(ticket(), { status: 'draft', place: { needed: true, floor: '', department: '', workplace: '' } }, CATALOG);
  assert.deepEqual([empty.patch.placeAsked, empty.showPlace, 'place' in empty.patch], [true, true, false]);
  // Собранный текст помнит место: поменяли номер — текст устарел.
  const ready = applyTicketAiResult(ticket({ description: 'нет звука' }), { ...answer, status: 'ready', ticket: { markdown: 'x' } }, CATALOG).patch;
  const composed = { ...ticket({ description: 'нет звука' }), ...ready };
  assert.equal(isTicketTextFresh(composed), true);
  assert.equal(isTicketTextFresh({ ...composed, place: at('18', 'СЗоВ', '17') }), false);
});

test('ИИ: собранный текст, устаревание и заголовок, поправленный руками', () => {
  const base = ticket({ description: 'нет звука', fields: [{ key: 'since', type: 'text', label: 'С какого времени' }], values: { since: '' } });
  const ready = applyTicketAiResult(base, {
    status: 'ready', ticket: { title: 'Нет звука, РМ 27', markdown: '🔧 <b>Что:</b> нет звука' },
  }, CATALOG).patch;
  const composed = { ...base, ...ready };
  assert.equal(composed.title, 'Нет звука, РМ 27');
  assert.equal(isTicketTextFresh(composed), true);
  assert.equal(ticketNeedsCompose(composed), false);

  const edited = { ...composed, values: { since: 'с 9 утра' } };
  assert.equal(isTicketTextFresh(edited), false, 'дозаполнили поле — текст устарел');
  assert.equal(ticketNeedsCompose(edited), true);
  assert.equal(isTicketTextFresh({ ...composed, priority: 'critical', title: 'другой' }), true, 'срочность и заголовок текст не меняют');

  const manual = { ...composed, title: 'Мой заголовок', titleEdited: true };
  const again = applyTicketAiResult(manual, { status: 'ready', ticket: { title: 'ИИ-заголовок', markdown: 'x' } }, CATALOG).patch;
  assert.equal(again.title, undefined);

  const more = applyTicketAiResult(composed, { status: 'need_more_info' }, CATALOG).patch;
  assert.equal(more.composed, false);
  const draft = applyTicketAiResult(composed, { status: 'draft', ticket: { markdown: 'черновик' } }, CATALOG).patch;
  assert.equal(draft.text, undefined, 'черновик не затирает собранный текст');
  assert.equal(ticketNeedsCompose(ticket({ description: 'без ИИ' })), false, 'без ИИ собирать нечего');
});

test('задача из заявки: тема и текст без разметки', () => {
  const composed = ticket({
    category: 'Телефония и Oktell',
    subcategory: 'Не работают наушники/гарнитура',
    title: '  Не работают наушники,   РМ 27 ',
    text: '🔧 <b>Что:</b> не слышно &lt;оператора&gt;\n📍 <b>Где:</b> РМ 27 <code>Тех поддержка</code>',
    description: 'исходный текст человека',
    composedDescription: 'исходный текст человека',
  });
  assert.equal(ticketTaskSubject(composed), 'Не работают наушники, РМ 27');
  assert.equal(
    ticketTaskDescription(composed),
    'Тема: Телефония и Oktell → Не работают наушники/гарнитура\n\n🔧 Что: не слышно <оператора>\n📍 Где: РМ 27 Тех поддержка',
  );
  const plain = ticket({ description: 'у оператора на РМ 12 нет звука в Oktell\nперезагрузка не помогла' });
  assert.equal(ticketTaskDescription(plain), 'у оператора на РМ 12 нет звука в Oktell\nперезагрузка не помогла');
  assert.equal(ticketTaskSubject(plain), 'У оператора на РМ 12 нет звука в Oktell');
  const long = ticket({ description: 'очень '.repeat(40) + 'длинно' });
  const subject = ticketTaskSubject(long);
  assert.ok(subject.length <= 121, subject);
  assert.ok(subject.endsWith('…'));
  assert.ok(!/\s…$/.test(subject), 'по границе слова, без пробела перед многоточием');
});

test('чего не хватает перед отправкой', () => {
  assert.deepEqual(ticketIssues(ticket()).map((issue) => issue.key), ['ticket-description']);
  const fields = [{ key: 'what', label: 'Что случилось', required: true }, { key: 'when', label: 'Когда' }];
  assert.deepEqual(
    ticketIssues(ticket({ description: 'нет звука', fields, values: {} })).map((issue) => issue.key),
    ['ticket-field-what'],
  );
  assert.deepEqual(ticketIssues(ticket({ description: 'нет звука', fields, values: { what: 'нет звука' } })), []);
});

test('место: обязательно, когда его спросил ИИ, — хватает любого из трёх полей', () => {
  const asked = ticket({ description: 'нет звука', placeAsked: true });
  assert.deepEqual(ticketIssues(asked), [{ key: 'ticket-place', text: PLACE_ISSUE_TEXT }]);
  // Весь кабинет без интернета — номера РМ нет, этажа и отдела хватает.
  assert.deepEqual(ticketIssues({ ...asked, place: at('18', 'СЗоВ', '') }), []);
  assert.deepEqual(ticketIssues({ ...asked, place: at('', '', '16') }), []);
  assert.deepEqual(ticketIssues({ ...asked, place: at(' ', '', '') }).map((issue) => issue.key), ['ticket-place']);
  // Не спрашивал — место по желанию.
  assert.deepEqual(ticketIssues(ticket({ description: 'нет звука' })), []);
  assert.equal(placeRequired(ticket()), false);
});

test('журнал заявок: срочность в шкале ИИ, только заполненные поля', () => {
  const sameAsAi = ticketLogPayload(ticket({ priority: 'normal', aiPriority: 'low', values: { a: ' x ', b: '' } }));
  assert.equal(sameAsAi.priority, 'low', 'не меняли — уровень ИИ');
  assert.deepEqual(sameAsAi.fields, { a: 'x' });
  assert.equal(ticketLogPayload(ticket({ priority: 'critical', aiPriority: 'medium' })).priority, 'critical');
  assert.equal(ticketLogPayload(ticket({ priority: 'urgent' })).priority, 'high');
  assert.equal(ticketLogPayload(ticket({ profile: 'hack' })).profile, '');
  assert.equal(ticketLogPayload(ticket({ values: { big: 'я'.repeat(5000) } })).fields.big.length, 2000);
  assert.deepEqual(Object.keys(TICKET_TASK_PRIORITY).sort(), ['critical', 'high', 'low', 'medium']);
});

test('запрос к ИИ несёт поля и место', () => {
  const body = ticketAiRequest(ticket({
    description: 'нет интернета',
    values: { since: 'с утра' },
    fields: [{ key: 'since', type: 'text' }],
    place: at('18', ' СЗоВ ', ''),
  }), 'finalize');
  assert.equal(body.mode, 'finalize');
  assert.equal(body.profile, 'szov');
  // Пустое из места не шлём — ИИ поймёт, чего не хватает.
  assert.deepEqual(body.fields, { since: 'с утра', floor: '18', department: 'СЗоВ' });
  // Схемы кабинетов нет — и масштаба по ней тоже.
  assert.equal('mass_context' in body, false);
});

test('скриншот из буфера получает своё имя', () => {
  const png = new File(['x'], 'image.png', { type: 'image/png' });
  const doc = new File(['y'], 'отчёт.pdf', { type: 'application/pdf' });
  const clipboard = {
    items: [
      { kind: 'file', getAsFile: () => png },
      { kind: 'string', getAsFile: () => null },
      { kind: 'file', getAsFile: () => doc },
    ],
  };
  const files = clipboardFiles(clipboard, new Date(2026, 10, 27, 9, 5, 7));
  assert.deepEqual(files.map((file) => file.name), ['Снимок 09-05-07.png', 'отчёт.pdf']);
  assert.deepEqual(clipboardFiles({ items: [] }), []);
  assert.deepEqual(clipboardFiles(null), []);
  // Два снимка одной вставкой — разные имена.
  const two = clipboardFiles({
    items: [{ kind: 'file', getAsFile: () => png }, { kind: 'file', getAsFile: () => new File(['y'], 'image.png', { type: 'image/png' }) }],
  }, new Date(2026, 10, 27, 9, 5, 7));
  assert.deepEqual(two.map((file) => file.name), ['Снимок 09-05-07.png', 'Снимок 09-05-07-2.png']);
});

test('вставка ячеек Excel или текста Word — текст, а не вложение', () => {
  const picture = new File(['x'], 'image.png', { type: 'image/png' });
  const excel = {
    types: ['text/plain', 'text/html', 'Files'],
    getData: (type) => (type === 'text/plain' ? 'РМ 12\tнет звука' : ''),
    items: [{ kind: 'string' }, { kind: 'string' }, { kind: 'file', getAsFile: () => picture }],
  };
  assert.deepEqual(clipboardFiles(excel), []);
  const htmlOnly = { types: ['text/html', 'Files'], getData: () => '', items: [{ kind: 'file', getAsFile: () => picture }] };
  assert.deepEqual(clipboardFiles(htmlOnly), []);
  const screenshot = { types: ['Files'], getData: () => '', items: [{ kind: 'file', getAsFile: () => picture }] };
  assert.equal(clipboardFiles(screenshot).length, 1, 'снимок экрана без текста — вложение');
});

/* ─── Категории заявок (IC-4 заново, шаг 1; владелец 02.12.2026: «выбор категории сразу
   сверху», РМ и прочее — «в нижней части где стоят +») ─── */
const HW_FIELDS = [
  { key: 'equipment', label: 'Что не работает', type: 'select', required: true, options: ['Гарнитура'] },
  { key: 'inventory', label: 'Инвентарный номер', type: 'text', required: true },
  { key: 'workplace', label: 'Рабочее место / кабинет', type: 'workplace', required: true },
  { key: 'action', label: 'Действие', type: 'select', required: false, options: ['Создать', 'Удалить'] },
  { key: 'successor', label: 'Кому передать', type: 'text', required: true, when: ['action', 'Удалить'] },
  { key: 'error', label: 'Текст ошибки или скриншот', type: 'textarea', required: true, attachment: 'image' },
  { key: 'model', label: 'Доступы как у', type: 'text', required: false },
];
const withKind = (patch = {}) => ticket({
  typesOn: true, description: 'нет звука', requestKind: 'hardware', requestName: 'Не работает оборудование',
  requestTemplate: 'hardware', requestFields: HW_FIELDS, impact: 'Только я', ...patch,
});
const issueKeys = (issues) => issues.map((issue) => issue.key);

test('категория: не хватает категории — только когда сервер прислал справочник; «Масштаб» по желанию', () => {
  assert.deepEqual(issueKeys(ticketIssues(ticket({ typesOn: true, description: 'нет звука' }))), ['request-kind']);
  // Владелец 11.12: массовость необязательна — без неё заявка уходит, приоритет по категории.
  const filled = { details: { equipment: 'Гарнитура', inventory: 'INV-1', error: 'x' }, place: at('', '', '70') };
  assert.deepEqual(issueKeys(ticketIssues(withKind({ ...filled, impact: '' }))), []);
  // Пустой ответ уходит пустой строкой — сервер читает её как «не указано».
  assert.equal(ticketLogPayload(withKind({ ...filled, impact: '' })).impact, '');
  assert.equal(ticketRequestLines(withKind({ ...filled, impact: '' })).some((line) => line.startsWith('Сколько людей')), false);
  // Старый сервер (без справочника) — прежняя форма, новых пунктов нет.
  assert.deepEqual(
    issueKeys(ticketIssues(ticket({ description: 'нет звука', requestKind: 'hardware', requestFields: HW_FIELDS }))), []);
});

test('категория: обязательные поля — с учётом условий, скриншот заменяет текст поля', () => {
  // «Рабочее место» категории — это место заявки (капсула «+ РМ»): она в форме перед полями категории.
  assert.deepEqual(issueKeys(ticketIssues(withKind())), [
    'ticket-place', 'request-field-equipment', 'request-field-inventory', 'request-field-error',
  ]);
  const filled = { equipment: 'Гарнитура', inventory: 'INV-1' };
  const placed = { details: filled, place: at('', '', '70') };
  assert.deepEqual(issueKeys(ticketIssues(withKind(placed), [{ type: 'image/png' }])), []);
  assert.deepEqual(issueKeys(ticketIssues(withKind(placed), [{ type: 'application/pdf' }])), ['request-field-error']);
  // Место категория требует, даже если ИИ его не спрашивал.
  assert.equal(placeRequired(withKind()), true);
  assert.equal(placeRequired(withKind({ requestFields: HW_FIELDS.filter((field) => field.key !== 'workplace') })), false);
  // «Кому передать» — только при «Удалить».
  assert.deepEqual(
    issueKeys(ticketIssues(withKind({ ...placed, details: { ...filled, error: 'x', action: 'Удалить' } }))), ['request-field-successor']);
  assert.equal(requestFieldShown(HW_FIELDS[4], { action: 'Создать' }), false);
  assert.equal(requestFieldShown(HW_FIELDS[4], { action: 'Удалить' }), true);
  assert.equal(requestFieldShown(HW_FIELDS[0], {}), true);
});

/* Владелец 14.12.2026: «зачем поля: доступ как у и кому передать почту и данные?» — при
   «Удалить» копировать доступы некуда, а передавать почту — только когда она у человека есть,
   и то по желанию. */
test('учётные записи: «Доступы как у» — при «Создать»/«Изменить доступы», «Кому передать» — при «Удалить» с почтой', () => {
  const model = { key: 'model_employee', label: 'Доступы как у', required: false, when: ['action', 'Создать', 'Изменить доступы'] };
  const successor = {
    key: 'successor', label: 'Кому передать почту и данные', required: false,
    when: ['action', 'Удалить'], when_checked: ['systems', 'почт', 'mail'],
  };
  assert.equal(requestFieldShown(model, { action: 'Создать' }), true);
  assert.equal(requestFieldShown(model, { action: 'Изменить доступы' }), true);
  assert.equal(requestFieldShown(model, { action: 'Удалить' }), false);
  assert.equal(requestFieldShown(model, {}), false, 'действие не выбрано — поле ещё не нужно');
  assert.equal(requestFieldShown(successor, { action: 'Удалить', systems: 'iCore, СИП / телефония' }), false);
  assert.equal(requestFieldShown(successor, { action: 'Удалить' }), false);
  // Справочник «Системы» правит IT: переименованная почта — всё равно почта.
  ['iCore, Почта', 'Корпоративная почта', 'Gmail'].forEach((systems) => {
    assert.equal(requestFieldShown(successor, { action: 'Удалить', systems }), true, systems);
    assert.equal(requestFieldShown(successor, { action: 'Создать', systems }), false, systems);
  });
  // «Не хватает» и строки в тексте задачи — по тем же условиям: спрятанное не требуется и не уходит.
  const fields = [
    { key: 'action', label: 'Действие', required: true },
    { key: 'systems', label: 'Системы', required: true },
    model,
    successor,
  ];
  const accounts = (details) => ticket({
    typesOn: true, description: 'увольнение', requestKind: 'accounts', requestName: 'Учётные записи',
    requestFields: fields, details,
  });
  assert.deepEqual(issueKeys(ticketIssues(accounts({ action: 'Удалить', systems: 'iCore' }))), []);
  // «Кому передать» по желанию: и с почтой заявка уходит без него.
  assert.deepEqual(issueKeys(ticketIssues(accounts({ action: 'Удалить', systems: 'iCore, Почта' }))), []);
  const lines = ticketRequestLines(accounts({
    action: 'Удалить', systems: 'iCore', model_employee: 'Коллега', successor: 'Руководитель',
  }));
  assert.equal(lines.some((line) => /Доступы как у|Кому передать/.test(line)), false, lines.join('\n'));
  const withMail = ticketRequestLines(accounts({ action: 'Удалить', systems: 'iCore, Почта', successor: 'Руководитель' }));
  assert.ok(withMail.includes('Кому передать почту и данные: Руководитель'), withMail.join('\n'));
});

test('категория: строки в тексте задачи — по порядку полей, даты по-русски, вопрос без двоеточия', () => {
  const fields = [
    { key: 'equipment', label: 'Что не работает' },
    { key: 'can_move', label: 'Можно пересесть на другое место?' },
    { key: 'first_at', label: 'Когда началось' },
    { key: 'successor', label: 'Кому передать', when: ['action', 'Удалить'] },
    { key: 'workplace', label: 'Рабочее место / кабинет' },
  ];
  const lines = ticketRequestLines(ticket({
    requestKind: 'hardware', requestName: 'Не работает оборудование', impact: 'Только я', requestFields: fields,
    details: { equipment: 'Гарнитура', can_move: 'Да', first_at: '2026-12-01T10:30', successor: 'Тест' },
    place: at('17', 'ОП', '70'),
    phone: ' +7 700 000-00-04 ',
  }));
  assert.deepEqual(lines, [
    'Категория: Не работает оборудование',
    'Сколько людей не может работать: Только я',
    'Что не работает: Гарнитура',
    'Можно пересесть на другое место? Да',
    'Когда началось: 01.12.2026 10:30',
    'Где: 17 этаж, ОП, РМ 70',
    'Контактный телефон: +7 700 000-00-04',
  ]);
  assert.deepEqual(ticketRequestLines(ticket()), []);
  assert.equal(readableDate('2026-12-20'), '20.12.2026');
  assert.equal(readableDate('РМ 5'), 'РМ 5');
  const description = ticketTaskDescription(withKind({ details: { equipment: 'Гарнитура' } }));
  assert.ok(description.startsWith(
    'Категория: Не работает оборудование\nСколько людей не может работать: Только я\nЧто не работает: Гарнитура'));
});

test('категория: в журнал уходит только выбранная, с очищенными полями', () => {
  const payload = ticketLogPayload(withKind({ details: { inventory: ' INV-1 ', empty: '  ' }, phone: ' +7 700 ' }));
  assert.equal(payload.kind, 'hardware');
  assert.equal(payload.impact, 'Только я');
  assert.deepEqual(payload.details, { inventory: 'INV-1' });
  assert.equal(payload.phone, '+7 700');
  const plain = ticketLogPayload(ticket({ description: 'x' }));
  assert.equal('kind' in plain || 'details' in plain || 'impact' in plain, false);
  assert.equal('workplace' in plain.fields, false, 'места нет — и ключа нет');
});

test('место в журнале и в «Рабочем месте» категории — одной строкой', () => {
  // Сервер проверяет «Рабочее место» оборудования по details.workplace — туда и идёт место.
  const withPlace = ticketLogPayload(withKind({ details: { inventory: 'INV-1' }, place: at('18', 'СЗоВ', '16') }));
  assert.deepEqual(withPlace.details, { inventory: 'INV-1', workplace: '18 этаж, СЗоВ, РМ 16' });
  assert.equal(withPlace.fields.workplace, '18 этаж, СЗоВ, РМ 16');
  // Без категории — в поля журнала, как прежде шло поле РМ.
  const plain = ticketLogPayload(ticket({ values: { what: 'нет звука' }, place: at('', 'ОП', '70') }));
  assert.deepEqual(plain.fields, { what: 'нет звука', workplace: 'ОП, РМ 70' });
});

test('категория: ИИ видит категорию, массовость и место, найденное место кладёт в «+ РМ»', () => {
  const request = ticketAiRequest(withKind({ details: { inventory: 'INV-1' }, place: at('', '', '5') }), 'parse');
  assert.equal(request.fields.category_type, 'Не работает оборудование');
  assert.equal(request.fields.impact, 'Только я');
  assert.equal(request.fields.workplace, '5');
  assert.equal(request.fields.inventory, 'INV-1');
  // Прежний промпт: поле РМ со схемой — номер в «+ РМ», в «Детали заявки» его нет.
  const answer = { form: { fields: [
    { key: 'workplace', label: 'Рабочее место', type: 'workplace', value: 'РМ 14', required: true },
    { key: 'since', label: 'С какого времени', type: 'text', value: '' },
  ] } };
  const { patch } = applyTicketAiResult(withKind({ details: {} }), answer, CATALOG);
  assert.deepEqual(patch.place, at('', '', '14'));
  assert.equal(patch.details, undefined, 'поля категории ИИ не трогает');
  assert.deepEqual(patch.fields.map((field) => field.key), ['since'], 'второго поля РМ рядом с «+ РМ» нет');
  // Номер уже вписал человек — ИИ его не переписывает.
  const kept = applyTicketAiResult(withKind({ place: at('', '', '70') }), answer, CATALOG).patch;
  assert.equal(kept.place, undefined);
  // Без категории — так же: место одно, в «+ РМ».
  const plain = applyTicketAiResult(ticket({ description: 'x' }), answer, CATALOG).patch;
  assert.deepEqual([plain.place, plain.fields.map((field) => field.key)], [at('', '', '14'), ['since']]);
});

test('категория: отпечаток текста меняется от категории, массовости и полей категории', () => {
  const base = withKind({ details: { inventory: 'INV-1' } });
  assert.notEqual(ticketSignature(base), ticketSignature({ ...base, requestKind: 'software' }));
  assert.notEqual(ticketSignature(base), ticketSignature({ ...base, impact: 'Весь офис' }));
  assert.notEqual(ticketSignature(base), ticketSignature({ ...base, details: { inventory: 'INV-2' } }));
  assert.notEqual(ticketSignature(base), ticketSignature({ ...base, place: at('', 'ОП', '') }));
});
