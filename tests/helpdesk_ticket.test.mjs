/*
 * Заявка в IT из «Задач» (владелец 27.11.2026): правила формы без React —
 * src/components/tasks/helpdeskTicket.js. Что защищаем: доску узнаём по тому же
 * ключу, что сервер; ответ ИИ не ломает выбранную тему и заполненное; в задачу
 * уходит то, что прочтёт сисадмин, — без разметки и без потерь.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { helpdeskDeskAvailable, resetHelpdeskDeskAnswers } from '../src/components/tasks/helpdeskDesk.js';
import {
  HELPDESK_PROJECT_CODE,
  TICKET_TASK_PRIORITY,
  applyTicketAiResult,
  assigneeBaseForBoardChange,
  ticketDescriptionAddendum,
  ticketProfileChange,
  toggleCabinetSeats,
  cabinetsForProfile,
  checksAnswer,
  clipboardFiles,
  emptyHelpdeskTicket,
  isHelpdeskProject,
  isTicketTextFresh,
  massContext,
  missingTicketFields,
  sanitizeTicketFields,
  seedTicketDescription,
  selectionFromValue,
  ticketAiRequest,
  ticketExtraLines,
  ticketIssues,
  ticketLogPayload,
  ticketNeedsCompose,
  ticketSignature,
  ticketTaskDescription,
  ticketTaskSubject,
  toggleTicketCheck,
  triedFieldKey,
  workplaceValue,
  historyDate,
  localDay,
  readableDate,
  swimLanes,
} from '../src/components/tasks/helpdeskTicket.js';
import { WORKPLACE_CABINETS } from '../src/components/technical/workplaceCabinets.js';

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
const SUPPORT = WORKPLACE_CABINETS.filter((cabinet) => cabinet.group === 'support');
const SALES = WORKPLACE_CABINETS.filter((cabinet) => cabinet.group === 'sales');
const ticket = (patch = {}) => ({ ...emptyHelpdeskTicket(), profile: 'szov', ...patch });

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
    { key: 'workplace', label: 'Где (№ РМ)', type: 'WORKPLACE', required: true, value: 'РМ 16' },
    { key: 'workplace', label: 'дубль' },
    { key: '', label: 'без ключа' },
    { key: 'bad key!', label: 'кривой ключ' },
    { key: 'when', label: 'Когда', type: 'calendar' },
  ]);
  assert.deepEqual(fields.map((field) => [field.key, field.type, field.required]), [
    ['workplace', 'workplace', true],
    ['when', 'text', false],
  ]);
  assert.equal(fields[0].value, 'РМ 16');
  assert.deepEqual(missingTicketFields(fields, { workplace: '  ' }).map((field) => field.key), ['workplace']);
  assert.deepEqual(missingTicketFields(fields, { workplace: 'РМ 3' }), []);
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
  const [field] = sanitizeTicketFields([{ key: 'workplace', label: 'рабочее место / № РМ', type: 'workplace' }]);
  assert.equal(field.label, 'Рабочее место / № РМ');
});

test('РМ на схеме: строка ↔ выбор, по кабинетам', () => {
  const picked = new Set(['support:5', 'support:3']);
  assert.equal(workplaceValue(picked, SUPPORT), 'РМ 3, 5 (Тех поддержка)');
  assert.deepEqual([...selectionFromValue('РМ 3, 5 (Тех поддержка)', SUPPORT)].sort(), ['support:3', 'support:5']);
  // Номер, которого нет на схеме, не выдумывается.
  assert.deepEqual([...selectionFromValue('РМ 99', SUPPORT)], []);
  const sales = workplaceValue(new Set(['op17:70', 'op2:48', 'op2:50']), SALES);
  assert.equal(sales, 'РМ 70 (ОП · 17 этаж); РМ 48, 50 (ОП 2 · 18 этаж)');
  assert.deepEqual([...selectionFromValue(sales, SALES)].sort(), ['op17:70', 'op2:48', 'op2:50']);
  assert.equal(workplaceValue(new Set(), SUPPORT), '');
});

test('РМ 28 в «ОП 3» не загорается в тех-поддержке (номера 28–30 есть в обоих)', () => {
  const all = WORKPLACE_CABINETS;
  const value = workplaceValue(new Set(['op3:28', 'support:12']), all);
  assert.equal(value, 'РМ 12 (Тех поддержка); РМ 28 (ОП 3 (Честный) · 18 этаж)');
  assert.deepEqual([...selectionFromValue(value, all)].sort(), ['op3:28', 'support:12'],
    'цифры названия «ОП 3 … 18 этаж» номерами не считаются');
  // Без названия кабинета (так пишет ИИ: «РМ 28») — первый кабинет с таким номером.
  assert.deepEqual([...selectionFromValue('РМ 28', all)], ['support:28']);
});

test('схема — кабинеты отдела заявки', () => {
  assert.deepEqual(cabinetsForProfile('op', WORKPLACE_CABINETS).map((cabinet) => cabinet.id), ['op17', 'op2', 'op3']);
  assert.deepEqual(cabinetsForProfile('szov', WORKPLACE_CABINETS).map((cabinet) => cabinet.id), ['support']);
  assert.equal(cabinetsForProfile('', WORKPLACE_CABINETS).length, WORKPLACE_CABINETS.length);
});

test('дозаполненное после сборки не теряется', () => {
  const fields = [
    { key: 'workplace', label: 'Где (№ РМ)', type: 'workplace' },
    { key: 'when', label: 'Когда началось' },
  ];
  const composed = ticket({
    description: 'нет звука',
    composedDescription: 'нет звука',
    fields,
    values: { workplace: '', when: 'сегодня' },
    title: 'Нет звука',
    text: '🔧 <b>Что:</b> нет звука\n🕒 <b>Когда:</b> сегодня',
  });
  const fresh = { ...composed, composed: true };
  fresh.composedSig = ticketSignature(fresh);
  assert.deepEqual(ticketExtraLines(fresh), [], 'свежий текст ИИ — ничего не дописываем');
  const stale = { ...fresh, values: { ...fresh.values, workplace: 'РМ 27 (Тех поддержка)' } };
  assert.deepEqual(ticketExtraLines(stale), ['Где (№ РМ): РМ 27 (Тех поддержка)'], '«сегодня» уже в тексте — не дублируем');
  assert.equal(
    ticketTaskDescription(stale),
    '🔧 Что: нет звука\n🕒 Когда: сегодня\n\nДетали:\nГде (№ РМ): РМ 27 (Тех поддержка)',
  );
  const tried = ticket({ description: 'нет звука', fields, values: { tried: 'Пробовали, не помогло: Переподключить' } });
  assert.deepEqual(ticketExtraLines(tried), ['Пробовали, не помогло: Переподключить']);
});

test('масштаб для срочности: доля затронутых РМ', () => {
  const fields = [{ key: 'workplace', type: 'workplace' }];
  assert.match(massContext(SUPPORT, fields, {}), /~30 РМ\. Конкретные РМ на схеме не выбраны/);
  const half = Array.from({ length: 15 }, (_, i) => i + 1).join(', ');
  const text = massContext(SUPPORT, fields, { workplace: `РМ ${half} (Тех поддержка)` });
  assert.match(text, /Затронуто 15 РМ \(~50% отдела\)/);
  assert.match(text, /Тех поддержка — 15\/30 РМ \(50%\)/);
  assert.equal(massContext([], fields, { workplace: 'РМ 1' }), '');
  // Числа из других полей («с 9 утра») местами не считаются — иначе ложная массовость.
  const mixed = massContext(SUPPORT, [...fields, { key: 'when', type: 'text' }], { workplace: 'РМ 3', when: 'с 9 утра, 12 раз' });
  assert.match(mixed, /Затронуто 1 РМ/);
});

test('смена отдела — разбор заново, описание и срочность остаются', () => {
  const patch = ticketProfileChange('op');
  assert.equal(patch.profile, 'op');
  for (const key of ['category', 'subcategory', 'note', 'text', 'title', 'composedSig', 'composedDescription', 'aiPriority']) {
    assert.equal(patch[key], '', key);
  }
  assert.deepEqual([patch.fields, patch.values, patch.checks, patch.done], [[], {}, [], []]);
  assert.equal(patch.composed, false);
  assert.equal(patch.titleEdited, false);
  assert.equal('description' in patch, false, 'описание пишет человек — не трогаем');
  assert.equal('priority' in patch, false);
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

test('«Весь кабинет»: отметить и снять, соседние кабинеты не трогать', () => {
  const op17 = SALES.find((cabinet) => cabinet.id === 'op17');
  const start = new Set(['op2:50']);
  const all = toggleCabinetSeats(start, op17);
  assert.equal(all.has('op2:50'), true);
  assert.equal(all.has('op17:96'), true, 'и отдельно стоящие места кабинета');
  // 6 + 12 + 7 мест в рядах и 4 отдельно стоящих.
  assert.equal([...all].filter((key) => key.startsWith('op17:')).length, 29);
  const off = toggleCabinetSeats(all, op17);
  assert.deepEqual([...off], ['op2:50']);
  assert.deepEqual([...toggleCabinetSeats(start, null)], ['op2:50']);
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
    fields: [{ key: 'error_text', label: 'Текст ошибки', type: 'text' }, { key: 'workplace', label: 'Где', type: 'workplace' }],
    values: { error_text: 'DNS_PROBE', workplace: '' },
    checks: ['А', 'Б'],
    done: [1],
  });
  const { patch } = applyTicketAiResult(before, {
    status: 'draft',
    form: { fields: [{ key: 'workplace', label: 'Где (№ РМ)', type: 'workplace', required: true, value: 'РМ 16' }, { key: 'when', label: 'Когда' }] },
    checks: ['Б', 'В'],
  }, CATALOG);
  assert.deepEqual(patch.fields.map((field) => field.key), ['workplace', 'when', 'error_text']);
  assert.equal(patch.values.error_text, 'DNS_PROBE');
  assert.equal(patch.values.workplace, 'РМ 16', 'пустое поле берёт значение, распознанное ИИ');
  assert.equal(patch.values.when, '');
  assert.deepEqual(patch.checks, ['Б', 'В']);
  assert.deepEqual(patch.done, [0], 'отмеченный «Б» остался отмеченным на новом месте');
});

test('ИИ: собранный текст, устаревание и заголовок, поправленный руками', () => {
  const base = ticket({ description: 'нет звука', fields: [{ key: 'workplace', type: 'workplace', label: 'Где' }], values: { workplace: '' } });
  const ready = applyTicketAiResult(base, {
    status: 'ready', ticket: { title: 'Нет звука, РМ 27', markdown: '🔧 <b>Что:</b> нет звука' },
  }, CATALOG).patch;
  const composed = { ...base, ...ready };
  assert.equal(composed.title, 'Нет звука, РМ 27');
  assert.equal(isTicketTextFresh(composed), true);
  assert.equal(ticketNeedsCompose(composed), false);

  const edited = { ...composed, values: { workplace: 'РМ 27 (Тех поддержка)' } };
  assert.equal(isTicketTextFresh(edited), false, 'дозаполнили РМ — текст устарел');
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
  assert.deepEqual(ticketIssues(ticket()).map((issue) => issue.key), ['desk-kind','desk-department','desk-impact','ticket-description']);
  const required = {requestKind:'other', departmentId:1, impact:'Только я'};
  const fields = [{ key: 'workplace', label: 'Где', required: true }, { key: 'when', label: 'Когда' }];
  assert.deepEqual(
    ticketIssues(ticket({ ...required, description: 'нет звука', fields, values: {} })).map((issue) => issue.key),
    ['ticket-field-workplace'],
  );
  assert.deepEqual(ticketIssues(ticket({ ...required, description: 'нет звука', fields, values: { workplace: 'РМ 3' } })), []);
});

test('сервер без рабочего стола IC-4: заявка как до него, без категории, отдела и масштаба', () => {
  // Фронт уходит пушем раньше бэкенда прода: справочник /desk/form ответил 404 —
  // форма показывает прежние поля, и требовать скрытое нельзя, иначе заявку не отправить.
  assert.deepEqual(ticketIssues(ticket({ deskless: true })).map((issue) => issue.key), ['ticket-description']);
  assert.deepEqual(ticketIssues(ticket({ deskless: true, description: 'нет звука' })), []);
  const payload = ticketLogPayload(ticket({ deskless: true, description: 'нет звука', category: 'Телефония' }));
  assert.equal(payload.kind, undefined, 'старому серверу — прежний журнал, без полей рабочего стола');
  assert.equal(payload.category, 'Телефония');
  // Справочник ответил — снова всё обязательное.
  assert.deepEqual(
    ticketIssues(ticket({ deskless: false, description: 'нет звука' })).map((issue) => issue.key),
    ['desk-kind', 'desk-department', 'desk-impact'],
  );
});

test('есть ли рабочий стол на сервере: простой GET без входа, 404 — нет', async () => {
  // Запрос с токеном шёл бы с предзапросом OPTIONS, а его 404 браузер прячет за сбоем
  // CORS — поэтому без заголовков: прод 02.12 отвечает 404 на неизвестный путь и 401 на
  // существующий, оба с access-control-allow-origin.
  resetHelpdeskDeskAnswers();
  const calls = [];
  const answer = (status) => (url) => { calls.push(url); return Promise.resolve({ status }); };
  assert.equal(await helpdeskDeskAvailable('https://old.example', answer(404)), false);
  assert.equal(await helpdeskDeskAvailable('https://new.example', answer(401)), true);
  assert.equal(await helpdeskDeskAvailable('https://down.example', () => Promise.reject(new Error('offline'))), true,
    'сбой сети — новый стол сам покажет ошибку загрузки');
  assert.deepEqual(calls, ['https://old.example/api/it_tickets/desk/form', 'https://new.example/api/it_tickets/desk/form']);
  assert.equal(await helpdeskDeskAvailable('https://old.example', answer(401)), false, 'ответ помним до перезагрузки');
  assert.equal(calls.length, 2, 'один запрос на адрес API');
  resetHelpdeskDeskAnswers();
});

test('раздел «Задачи» без рабочего стола на сервере остаётся прежним', () => {
  // Стола нет — доска, обзор и карточка ITH прежние; новые экраны включаются сами,
  // когда бэкенд прода выложат. Пока сервер не ответил — ни того, ни другого (без мигания).
  const view = readFileSync(new URL('../src/components/tasks/TasksView.jsx', import.meta.url), 'utf8');
  const form = readFileSync(new URL('../src/components/tasks/HelpdeskTicketForm.jsx', import.meta.url), 'utf8');
  assert.match(view, /const deskBoardOpen = isHelpdeskProject\(currentProject\) && helpdeskDesk === true;/);
  assert.match(view, /const deskBoardPending = isHelpdeskProject\(currentProject\) && helpdeskDesk === null;/);
  assert.match(view, /helpdeskDeskAvailable\(apiBaseUrl\)\.then\(\(available\) => \{ if \(alive\) setHelpdeskDesk\(available\); \}\)/);
  assert.match(view, /isProjectResolved && !deskBoardOpen && !deskBoardPending && \(/, 'прежний канбан — только когда стола нет');
  assert.match(view, /workspaceTab === 'overview' && !deskBoardOpen && !deskBoardPending && \(/, 'прежний обзор — так же');
  assert.match(view, /drawerTask && isDeskTask\(drawerTask\) && \(/);
  assert.match(view, /drawerTask && !isDeskTask\(drawerTask\) && !isDeskTaskPending\(drawerTask\) && \(/);
  assert.ok(!/isHelpdeskProject\(currentProject\)\s*&&\s*\(/.test(view), 'стол — только через deskBoardOpen');
  assert.ok(!/\/\^ITH-\\d\+\$\/\.test\(taskKeyOf\(drawerTask\)\)\s*&&/.test(view), 'карточка — только через isDeskTask');
  assert.match(form, /if \(!available\) \{ setDesk\(false\); onChange\(\{deskless:true\}\); return null; \}/);
  assert.match(form, /\{desk !== false && <HelpdeskRequestFields/);
  assert.match(form, /\{desk !== false && <div className="tv-composer-row" data-issue-anchor="desk-kind">/);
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

test('запрос к ИИ несёт поля и масштаб', () => {
  const body = ticketAiRequest(ticket({ description: 'нет интернета', values: { workplace: 'РМ 1, 2 (Тех поддержка)' }, fields: [{ key: 'workplace', type: 'workplace' }] }), 'finalize', SUPPORT);
  assert.equal(body.mode, 'finalize');
  assert.equal(body.profile, 'szov');
  assert.deepEqual(body.fields, { workplace: 'РМ 1, 2 (Тех поддержка)' });
  assert.match(body.mass_context, /Затронуто 2 РМ/);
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

/* --- Разбор IC-4 перед выкладкой бэкенда (02.12.2026) --- */

test('условное поле категории не требуется, пока условие не выполнено', () => {
  const requestFields = [
    { key: 'action', label: 'Действие', required: true },
    { key: 'successor', label: 'Кому передать почту и данные', required: true, when: ['action', 'Удалить'] },
  ];
  const base = { requestKind: 'accounts', departmentId: '1', impact: 'Только я', description: 'x', requestFields };
  assert.deepEqual(ticketIssues({ ...base, details: { action: 'Создать' } }), []);
  assert.deepEqual(ticketIssues({ ...base, details: { action: 'Удалить' } }).map((i) => i.key), ['desk-successor']);
});

test('даты полей заявки — по-русски, остальное как есть', () => {
  assert.equal(readableDate('2026-12-20'), '20.12.2026');
  assert.equal(readableDate('2026-12-01T10:30'), '01.12.2026 10:30');
  assert.equal(readableDate('РМ 14'), 'РМ 14');
  assert.equal(readableDate('2026-12-20 и ещё'), '2026-12-20 и ещё');
  const ticket = {
    ...emptyHelpdeskTicket(), description: 'нет звука', requestName: 'Ошибки телефонии', impact: 'Только я',
    requestFields: [{ key: 'first_at', label: 'Время первого случая' }], details: { first_at: '2026-12-01T10:30' },
  };
  assert.match(ticketTaskDescription(ticket), /Время первого случая: 01\.12\.2026 10:30/);
  assert.equal(historyDate('Wed, 02 Dec 2026 11:51:10 GMT'), '02.12.2026, 11:51');
  assert.equal(historyDate(null), '—');
});

test('«Обзор» по умолчанию — день по часам человека, не по UTC', () => {
  const almaty = new Date(2026, 11, 2, 2, 30).getTime(); // 02:30 по местным часам
  assert.equal(localDay(almaty), '2026-12-02');
});

test('«По исполнителям»: заявку, взятую не исполнителем доски, не теряем', () => {
  const team = [{ id: 1, name: 'Артём' }, { id: 2, name: 'Никита' }];
  const cards = [{ task_id: 10, owner_id: null }, { task_id: 11, owner_id: 1 }, { task_id: 12, owner_id: 99 }];
  const lanes = swimLanes(team, cards);
  assert.deepEqual(lanes.map((l) => [l.name, l.cards.map((c) => c.task_id)]),
    [['Не назначено', [10]], ['Артём', [11]], ['Никита', []], ['Другие', [12]]]);
  assert.equal(swimLanes(team, cards.slice(0, 2)).length, 3, 'строки «Другие» нет, когда она пуста');
});

test('стол IT Helpdesk: разводка правок разбора', () => {
  const board = readFileSync(new URL('../src/components/tasks/HelpdeskBoard.jsx', import.meta.url), 'utf8');
  const settings = readFileSync(new URL('../src/components/tasks/HelpdeskDeskSettings.jsx', import.meta.url), 'utf8');
  const fields = readFileSync(new URL('../src/components/tasks/HelpdeskRequestFields.jsx', import.meta.url), 'utf8');
  // Esc при открытой форме действия закрывает форму, набранный комментарий не пропадает.
  assert.match(board, /if \(actionRef\.current\) setAction\(''\);\s*else onClose\(\);/);
  // Кнопка закупа — только тем, кого пускает «Оплата счетов».
  assert.match(board, /!c\.purchase_id &&\s*data\.actor\.can_purchase &&\s*btn\('purchase'/);
  assert.match(board, /useState\(\(\) => localDay\(Date\.now\(\)\)\)/);
  assert.match(board, /swimLanes\(data\.team, visible\)/);
  assert.match(board, /<dd>\{readableDate\(v\)\}<\/dd>/);
  assert.match(settings, /\{h\.name \|\| 'Система'\} · \{historyDate\(h\.at\)\}/);
  assert.match(settings, /set\(\(d\) => \(\{ \.\.\.d, history: fresh\.data\.history \}\)\)/);
  assert.match(settings, /setTab\(t\);\s*setError\(''\);/);
  assert.match(fields, /f\.key === 'phone' \? ticket\.phone : details\[f\.key\]/);
});
