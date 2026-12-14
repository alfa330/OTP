/*
 * Заявка в IT из раздела «Задачи» (владелец 27.11.2026): «В разделе тех причины
 * есть возможность создавать тикеты для айти, его надо полностью перенести в
 * раздел задачи при отметке it helpdesk… с таким же функционалом что бы тикеты
 * создавались там же и попадали в их же доску».
 *
 * Выбрали в форме задачи доску IT Helpdesk — форма становится заявкой: человек
 * описывает проблему своими словами, ИИ (те же ручки /api/it_tickets, что были в
 * «Тех причинах») подбирает тему из каталога, срочность по массовости, место
 * (этаж, отдел, номер РМ), поля «что уточнить» и советы «что попробовать до
 * заявки», а потом собирает короткий текст. Уходит заявка обычной задачей на
 * доску ITH: заголовок — заголовок заявки, описание — тема и текст, срочность —
 * срочность.
 *
 * Здесь только правила, без React: их гоняет node --test
 * (tests/helpdesk_ticket.test.mjs). Вид — HelpdeskTicketForm.jsx.
 */
import { stripTelegramTags } from '../technical/telegramText.js';

/* Доску узнаём по ключу. Тот же ключ — в task_projects.HELPDESK_PROJECT_CODE на
   сервере (тест сверяет оба): по нему сервер пускает людей доски к ИИ заявок и
   пишет заявку в журнал it_tickets. Флага в ответе сервера нарочно нет — фронт
   выкладывается при пуше, а бэкенд позже, кнопкой, и в этом окне форма должна
   узнавать доску и у старого сервера. Сменят ключ доски в «Проектах» — сменить
   и здесь, и на сервере. */
export const HELPDESK_PROJECT_CODE = 'ITH';

export const isHelpdeskProject = (project) => (
  String(project?.code || '').trim().toUpperCase() === HELPDESK_PROJECT_CODE
);

/* Профили каталога — по отделу заявителя (как в «Тех причинах»): у ОП и СЗоВ
   свои темы и свои инструкции к ИИ. В форме заявки профиль не выбирают (владелец
   08.12.2026: «убрать выбор оп/сзов») — он берётся по отделу заявителя с сервера;
   выбор остался в настройках тем. Подпись короткая: «Отдел продаж (ОП)» из
   каталога в сегмент настроек не влезает. */
export const HELPDESK_PROFILES = ['op', 'szov'];
export const HELPDESK_PROFILE_LABELS = Object.freeze({ op: 'ОП', szov: 'СЗоВ' });
export const helpdeskProfileLabel = (profile) => HELPDESK_PROFILE_LABELS[profile] || String(profile || '');

/* Срочность. У ИИ четыре уровня (low/medium/high/critical — правило массовости в
   промпте), у задачи — три. Низкий и средний — обычная задача: на доске их и
   раньше не различали бы. В журнал заявок уходит уровень ИИ, а если срочность
   поменяли руками — ближайший ей уровень. */
export const TICKET_TASK_PRIORITY = Object.freeze({
  low: 'normal',
  medium: 'normal',
  high: 'urgent',
  critical: 'critical',
});
export const TASK_TICKET_PRIORITY = Object.freeze({
  normal: 'medium',
  urgent: 'high',
  critical: 'critical',
});

export const HELPDESK_FIELD_TYPES = ['text', 'textarea', 'select', 'date', 'time', 'number'];

/* ─── Где: этаж, отдел и номер РМ ───
   Владелец 08.12.2026: «убрать выбор оп/сзов, после описания проблемы иишка выдает
   по типу - этаж -отдел -рм(просто номер вписать)». Схема кабинетов была только у
   ОП и СЗоВ, а заявки в IT ставят все отделы: место пишут тремя полями. Оно общее
   для разбора ИИ и для категории заявки (там «Рабочее место» обязательно у
   оборудования), живёт в капсуле «+ РМ» и уходит в задачу одной строкой. */
export const PLACE_KEYS = ['floor', 'department', 'workplace'];
export const emptyPlace = () => ({ floor: '', department: '', workplace: '' });
export const PLACE_ISSUE_TEXT = 'Укажите этаж, отдел или номер РМ';

export const emptyHelpdeskTicket = () => ({
  /* Категория заявки (IC-4, ТЗ §2): выбирается первой, задаёт поля «+ Поля категории»
     и вместе с массовостью — приоритет и срок (их считает сервер). typesOn — сервер
     прислал справочник категорий: без него (старый бэкенд) форма прежняя. */
  typesOn: false,
  requestKind: '',
  requestName: '',
  requestTemplate: '',
  requestFields: [],
  details: {},
  impact: '',
  phone: '',
  // Где: этаж, отдел, номер РМ. placeAsked — ИИ сказал, что без места заявку не взять.
  place: emptyPlace(),
  placeAsked: false,
  profile: '',
  category: '',
  subcategory: '',
  // Пояснение ИИ, если он поправил тему, выбранную человеком.
  note: '',
  description: '',
  // Поля, которые подобрал ИИ, и их значения (ключ поля → строка).
  fields: [],
  values: {},
  // Советы «что попробовать до заявки» и номера отмеченных.
  checks: [],
  done: [],
  priority: 'normal',
  aiPriority: '',
  title: '',
  titleEdited: false,
  // Текст заявки в разметке Telegram (<b>, <i>, <code>) — так его пишет ИИ.
  text: '',
  composed: false,
  // Отпечаток того, из чего текст собран: поменяли данные — текст устарел.
  composedSig: '',
  // Описание, из которого собран текст: дописали после сборки — дописанное не потеряется.
  composedDescription: '',
});

const trimmed = (value) => String(value ?? '').trim();
const norm = (value) => trimmed(value).toLowerCase();

export const catalogCategories = (catalog, profile) => {
  const list = catalog?.[profile]?.categories;
  return Array.isArray(list) ? list.filter((category) => trimmed(category?.name)) : [];
};

export const catalogItems = (catalog, profile, categoryName) => {
  const category = catalogCategories(catalog, profile).find((item) => item.name === categoryName);
  return Array.isArray(category?.items) ? category.items.filter((item) => trimmed(item)) : [];
};

/* То, что человек написал до выбора доски («Что нужно сделать?» и описание), —
   уже описание проблемы: при переходе в заявку оно не пропадает. */
export const seedTicketDescription = (values) => [values?.subject, values?.description]
  .map(trimmed)
  .filter(Boolean)
  .join('\n');

/* ─── Поля, которые подобрал ИИ ─── */

const FIELD_KEY_RE = /^[A-Za-z0-9_\-.]{1,64}$/;

export function sanitizeTicketFields(fields) {
  const seen = new Set();
  const out = [];
  (Array.isArray(fields) ? fields : []).forEach((field) => {
    const key = trimmed(field?.key);
    if (!key || !FIELD_KEY_RE.test(key) || seen.has(key)) return;
    seen.add(key);
    const type = norm(field?.type);
    // ИИ пишет подписи как попало («рабочее место / № РМ») — подпись поля с заглавной.
    const label = trimmed(field?.label) || key;
    out.push({
      key,
      label: label.charAt(0).toUpperCase() + label.slice(1),
      type: HELPDESK_FIELD_TYPES.includes(type) ? type : 'text',
      required: Boolean(field?.required),
      placeholder: trimmed(field?.placeholder),
      hint: trimmed(field?.hint),
      options: Array.isArray(field?.options) ? field.options.map(trimmed).filter(Boolean) : [],
      value: field?.value === undefined || field?.value === null ? '' : String(field.value),
    });
  });
  return out;
}

export const missingTicketFields = (fields, values) => (Array.isArray(fields) ? fields : [])
  .filter((field) => field?.required && !trimmed(values?.[field.key]));

/* Куда писать отмеченные советы: поле «что уже пробовали», если ИИ его подобрал,
   иначе ключ tried — поля всё равно уходят в ИИ при сборке, и он впишет их в текст. */
const TRIED_RE = /пробов|уже\s*дел|tried|attempt/i;
export const triedFieldKey = (fields) => (
  (Array.isArray(fields) ? fields : []).find((field) => TRIED_RE.test(`${field?.key || ''} ${field?.label || ''}`))?.key
  || 'tried'
);

const CHECKS_MARK = 'Пробовали, не помогло:';

export const checksAnswer = (checks, done) => {
  const marked = new Set(Array.isArray(done) ? done : []);
  const list = (Array.isArray(checks) ? checks : []).filter((_, index) => marked.has(index));
  return list.length ? `${CHECKS_MARK} ${list.join('; ')}` : '';
};

/* Отметить совет: отмеченное — и есть ответ на «что уже пробовали», он
   собирается сам, пересказывать руками не нужно. То, что человек написал в
   этом поле сам («гарнитуру переподключали»), остаётся впереди: дописываем
   и переписываем только свою часть после «Пробовали, не помогло:». */
export function toggleTicketCheck(ticket, index) {
  const done = new Set(Array.isArray(ticket?.done) ? ticket.done : []);
  if (done.has(index)) done.delete(index); else done.add(index);
  const nextDone = [...done].sort((a, b) => a - b);
  const key = triedFieldKey(ticket?.fields);
  const current = String(ticket?.values?.[key] ?? '');
  const markAt = current.indexOf(CHECKS_MARK);
  const own = (markAt >= 0 ? current.slice(0, markAt) : current).replace(/[\s;,.]+$/, '').trim();
  const answer = checksAnswer(ticket?.checks, nextDone);
  return {
    done: nextDone,
    values: { ...(ticket?.values || {}), [key]: [own, answer].filter(Boolean).join('; ') },
  };
}

/* ─── Место ─── */

export const isPlaceFilled = (place) => PLACE_KEYS.some((key) => trimmed(place?.[key]));

/* Место от ИИ — без подписей, которые поле и так показывает: «18 этаж» → «18»,
   «РМ 16» → «16». Что не похоже на номер («цоколь», «у окна»), остаётся как есть. */
const floorOnly = (value) => trimmed(value)
  .replace(/этаж[а-яё]*/gi, ' ')
  .replace(/\s+/g, ' ')
  .replace(/^[\s\-–.,]+|[\s\-–.,]+$/g, '')
  .replace(/^(\d+)\s*-?\s*(?:й|ой|ый)$/i, '$1');
const seatOnly = (value) => trimmed(value).replace(/^(?:рм|р\.\s?м\.|№)\s*[№:.\-–]?\s*(?=\d)/i, '');

export const normalizePlace = (place) => ({
  floor: floorOnly(place?.floor),
  department: trimmed(place?.department),
  workplace: seatOnly(place?.workplace),
});

/* Строка для сисадмина: «18 этаж, СЗоВ, РМ 16». Голое число этажа и РМ
   подписываем, написанное словами («цоколь», «РМ у окна») — как есть. */
export function placeText(place) {
  const floor = trimmed(place?.floor);
  const department = trimmed(place?.department);
  const seat = trimmed(place?.workplace);
  return [
    floor && /^\d+$/.test(floor) ? `${floor} этаж` : floor,
    department,
    seat && /^\d/.test(seat) ? `РМ ${seat}` : seat,
  ].filter(Boolean).join(', ');
}

/* Где место в ответе ИИ. Новый промпт отдаёт его объектом place; прежний (до
   выкладки сервера) — полем «Где (№ РМ)» со схемой, а модель, не послушав, — полями
   floor / department / workplace. Такие поля в «Детали заявки» не идут: у места
   своя капсула, второго поля РМ рядом с ней нет. */
const placeKeyOf = (field) => {
  const key = norm(field?.key);
  if (key === 'workplace' || norm(field?.type) === 'workplace') return 'workplace';
  return key === 'floor' || key === 'department' ? key : '';
};

// Модель без схемы ответа (Groq) может прислать "false" строкой — это «нет».
const isTrue = (value) => value === true || norm(value) === 'true';

export function splitAiPlace(result) {
  const source = result?.place && typeof result.place === 'object' ? result.place : {};
  const place = { ...emptyPlace() };
  PLACE_KEYS.forEach((key) => {
    const value = source[key];
    place[key] = value === undefined || value === null ? '' : String(value);
  });
  let required = isTrue(source.needed);
  let shown = required;
  const fields = [];
  (Array.isArray(result?.form?.fields) ? result.form.fields : []).forEach((field) => {
    const key = placeKeyOf(field);
    if (!key) {
      fields.push(field);
      return;
    }
    shown = true;
    if (isTrue(field?.required)) required = true;
    if (!trimmed(place[key]) && field?.value !== undefined && field?.value !== null) place[key] = String(field.value);
  });
  const normalized = normalizePlace(place);
  return { place: normalized, required, shown: shown || isPlaceFilled(normalized), fields };
}

/* Место — полями для ИИ: заполненное он видит в FIELDS и не спрашивает заново. */
const placeFields = (place) => Object.fromEntries(
  PLACE_KEYS.map((key) => [key, trimmed(place?.[key])]).filter(([, value]) => value),
);

/* Место обязательно: ИИ сказал, что без него заявку не взять, или его требует
   категория («Рабочее место» у оборудования). Хватает любого из трёх полей: при
   сбое на весь кабинет номера РМ нет, а этажа и отдела сисадмину достаточно. */
export const placeRequired = (ticket) => Boolean(ticket?.placeAsked)
  || (Boolean(ticket?.typesOn) && (ticket?.requestFields || []).some((field) => field?.key === 'workplace' && field?.required));

/* ─── ИИ ─── */

export const AI_ERROR_MESSAGES = Object.freeze({
  ai_unavailable: 'ИИ перегружен — попробуйте ещё раз',
  ai_timeout: 'ИИ долго отвечает — попробуйте ещё раз',
  ai_blocked: 'ИИ не понял описание — уточните его',
  json_parse_error: 'ИИ ответил непонятно — попробуйте ещё раз',
  ai_failed: 'ИИ временно недоступен',
});
export const aiErrorText = (code) => AI_ERROR_MESSAGES[code] || 'ИИ не смог разобрать заявку';

export const ticketAiRequest = (ticket, mode) => ({
  mode,
  profile: ticket?.profile || '',
  category: ticket?.category || '',
  subcategory: ticket?.subcategory || '',
  description: ticket?.description || '',
  // ИИ видит и категорию с массовостью, и уже заполненное: место, поля категории.
  fields: {
    ...(ticket?.values || {}),
    ...(ticket?.details || {}),
    ...placeFields(ticket?.place),
    ...(ticket?.requestName ? { category_type: ticket.requestName } : {}),
    ...(ticket?.impact ? { impact: ticket.impact } : {}),
  },
});

/* Отпечаток данных, из которых собран текст: описание, тема, место и поля.
   Срочность и заголовок в него не входят — текст заявки от них не зависит. */
export const ticketSignature = (ticket) => JSON.stringify([
  trimmed(ticket?.description),
  trimmed(ticket?.category),
  trimmed(ticket?.subcategory),
  trimmed(ticket?.requestKind),
  trimmed(ticket?.impact),
  PLACE_KEYS.map((key) => trimmed(ticket?.place?.[key])),
  Object.entries({ ...(ticket?.values || {}), ...(ticket?.details || {}) })
    .map(([key, value]) => [key, trimmed(value)])
    .filter(([, value]) => value)
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0)),
]);

/* Текст собран и с тех пор ничего не меняли. */
export const isTicketTextFresh = (ticket) => Boolean(ticket?.composed)
  && Boolean(trimmed(ticket?.text))
  && ticket?.composedSig === ticketSignature(ticket);

/* Перед отправкой текст надо собрать (или пересобрать): ИИ уже подбирал поля, а
   текст не собран или устарел — иначе в задачу ушло бы описание без того, что
   человек дозаполнил (номер РМ, отмеченные проверки). */
export const ticketNeedsCompose = (ticket) => (Array.isArray(ticket?.fields) && ticket.fields.length > 0)
  && !isTicketTextFresh(ticket);

/**
 * Ответ ИИ → изменения заявки. Тему из ответа берём, только если она есть в
 * действующем каталоге (с точной строкой оттуда): иначе список показал бы
 * пустоту. Тему, выбранную человеком, ИИ меняет, только когда сам говорит, что
 * поправил её (category_adjusted), и тогда же объясняет — note. Место (этаж,
 * отдел, РМ) ложится в капсулу «+ РМ»: пустое заполняет ИИ, написанное человеком
 * остаётся; showPlace — ИИ спросил место или нашёл его, капсулу пора раскрыть.
 * @returns {{patch: object, status: string, showPlace: boolean}}
 */
export function applyTicketAiResult(ticket, result, catalog) {
  const current = ticket || emptyHelpdeskTicket();
  const categories = catalogCategories(catalog, current.profile);
  const findCategory = (name) => (trimmed(name) ? categories.find((item) => norm(item.name) === norm(name)) : null);
  const adjusted = Boolean(result?.category_adjusted);
  const patch = {};

  let category = current.category;
  const categoryMatch = findCategory(result?.category);
  if (categoryMatch && (adjusted || !current.category)) {
    category = categoryMatch.name;
    patch.category = categoryMatch.name;
  }
  let subApplied = false;
  if (trimmed(result?.subcategory)) {
    const owner = findCategory(category);
    const items = Array.isArray(owner?.items) ? owner.items : [];
    const subMatch = items.find((item) => norm(item) === norm(result.subcategory));
    if (subMatch && (adjusted || !current.subcategory || category !== current.category)) {
      patch.subcategory = subMatch;
      subApplied = true;
    }
  }
  // Тема сменилась, а тип из ответа к ней не подошёл — прежний тип чужой теме не оставляем.
  if (category !== current.category && !subApplied) patch.subcategory = '';
  patch.note = adjusted && (categoryMatch || subApplied) && trimmed(result?.category_adjustment_note)
    ? trimmed(result.category_adjustment_note)
    : '';

  const aiPriority = norm(result?.priority);
  if (TICKET_TASK_PRIORITY[aiPriority]) {
    patch.priority = TICKET_TASK_PRIORITY[aiPriority];
    patch.aiPriority = aiPriority;
  }

  const ai = splitAiPlace(result);
  const place = { ...emptyPlace(), ...(current.place || {}) };
  let placeFound = false;
  PLACE_KEYS.forEach((key) => {
    if (!trimmed(place[key]) && ai.place[key]) {
      place[key] = ai.place[key];
      placeFound = true;
    }
  });
  if (placeFound) patch.place = place;
  patch.placeAsked = ai.required;

  const fields = sanitizeTicketFields(ai.fields);
  if (fields.length) {
    // Поля нового ответа и те прежние, что уже заполнены: заполненное не пропадает.
    const keys = new Set(fields.map((field) => field.key));
    const keptFilled = (current.fields || []).filter((field) => !keys.has(field.key) && trimmed(current.values?.[field.key]));
    patch.fields = [...fields, ...keptFilled];
    const values = { ...(current.values || {}) };
    fields.forEach((field) => {
      if (values[field.key] === undefined || (!trimmed(values[field.key]) && field.value)) values[field.key] = field.value;
    });
    patch.values = values;
  }

  if (Array.isArray(result?.checks)) {
    const checks = result.checks.map(trimmed).filter(Boolean);
    // Отметки переживают повторный ответ, если совет тот же — по тексту, не по номеру.
    const doneTexts = new Set((current.done || []).map((index) => current.checks?.[index]).filter(Boolean));
    patch.checks = checks;
    patch.done = checks.map((check, index) => (doneTexts.has(check) ? index : -1)).filter((index) => index >= 0);
  }

  const markdown = trimmed(result?.ticket?.markdown) || trimmed(result?.ticket?.summary);
  if (trimmed(result?.ticket?.title) && !current.titleEdited) patch.title = trimmed(result.ticket.title).slice(0, 255);

  const status = String(result?.status || 'draft');
  if (status === 'ready') {
    if (markdown) patch.text = markdown;
    patch.composed = Boolean(markdown || trimmed(current.text));
    patch.composedSig = ticketSignature({ ...current, ...patch });
    patch.composedDescription = trimmed(current.description);
  } else if (status === 'need_more_info') {
    patch.composed = false;
  } else if (markdown && !trimmed(current.text)) {
    patch.text = markdown;
    patch.composedDescription = trimmed(current.description);
  }
  return { patch, status, showPlace: ai.shown };
}

/* Исполнители при смене доски в окне «Новая задача». Заявку в IT берёт любой
   исполнитель доски — на доске IT Helpdesk сразу «Все». А уходя с неё, «Все»
   с собой не уносим: на другой доске это разослало бы обычную задачу всем её
   исполнителям — выбор там начинается с чистого поля. */
export const assigneeBaseForBoardChange = (values, currentProject, nextProject) => {
  if (isHelpdeskProject(nextProject)) return { ...values, assignAll: true };
  if (isHelpdeskProject(currentProject)) return { ...values, assignAll: false, assigneeIds: [] };
  return values;
};

/* ─── Задача из заявки ─── */

export const ticketTopic = (category, subcategory) => [category, subcategory]
  .map(trimmed)
  .filter(Boolean)
  .join(' → ');

/* Что прочтёт сисадмин: собранный текст без разметки, а без ИИ — описание как есть. */
export const ticketBodyText = (ticket) => (
  trimmed(stripTelegramTags(ticket?.text || '').replace(/\r\n?/g, '\n')) || trimmed(ticket?.description)
);

const flat = (value) => trimmed(value).replace(/\s+/g, ' ').toLowerCase();

/* Дозаполненное после сборки текста. Текст собран и свежий — в нём уже всё,
   ИИ сам вписал поля. Текста нет или он устарел (дозаполнили номер РМ, а
   «Пересобрать» не нажали; ИИ недоступен) — поля, которых в тексте нет, идут
   строками «подпись: значение» под ним: ничего из заполненного не теряется.
   Место заявки с категорией идёт строкой категории (ticketRequestLines). */
export function ticketExtraLines(ticket) {
  if (isTicketTextFresh(ticket)) return [];
  const body = flat(ticketBodyText(ticket));
  const fields = Array.isArray(ticket?.fields) ? ticket.fields : [];
  const triedKey = triedFieldKey(fields);
  const place = ticket?.requestKind ? '' : placeText(ticket?.place);
  const lines = Object.entries(ticket?.values || {})
    .map(([key, value]) => [key, trimmed(value)])
    .filter(([, value]) => value && !body.includes(flat(value)))
    .map(([key, value]) => {
      // Ответ из отмеченных советов подписан сам («Пробовали, не помогло: …»).
      if (key === triedKey && /^пробовали/i.test(value)) return value;
      const label = fields.find((field) => field.key === key)?.label
        || (key === triedKey ? 'Уже пробовали' : key);
      return `${label}: ${value}`;
    });
  return place && !body.includes(flat(place)) ? [`Где: ${place}`, ...lines] : lines;
}

/* Описание, дописанное после сборки текста ИИ («и микрофон на РМ 6 тоже»): в
   собранный текст оно уже не попало, а «Пересобрать» не нажали. Тогда описание
   идёт в задачу целиком, своим блоком, — какая часть новая, не угадать. */
export function ticketDescriptionAddendum(ticket) {
  const description = trimmed(ticket?.description);
  if (!description || !trimmed(ticket?.text) || isTicketTextFresh(ticket)) return '';
  return description === trimmed(ticket?.composedDescription) ? '' : description;
}

/* Поле категории показано сейчас: условия выполнены (как field_shown на сервере).
   when — значение другого поля («Доступы как у» — при «Создать» и «Изменить доступы»),
   when_checked — отмеченный пункт списка со словом в названии: «Кому передать почту» —
   при «Удалить», только если в «Системах» отмечена почта («Почта», «Корпоративная почта»,
   «Gmail»: справочник правит IT). */
export const requestFieldShown = (field, details) => {
  const values = details || {};
  if (field?.when && !field.when.slice(1).includes(values[field.when[0]])) return false;
  const checked = field?.when_checked;
  if (!checked) return true;
  const chosen = String(values[checked[0]] ?? '').toLowerCase();
  return checked.slice(1).some((word) => chosen.includes(String(word).toLowerCase()));
};

/* Дата и время полей заявки в тексте задачи — как везде в портале: «20.12.2026»,
   «01.12.2026 10:30», а не ISO с латинской «T». Остальные значения — как есть. */
export function readableDate(value) {
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?$/.exec(String(value ?? '').trim());
  if (!m) return value;
  return `${m[3]}.${m[2]}.${m[1]}` + (m[4] ? ` ${m[4]}:${m[5]}` : '');
}

/* Строки категории в тексте задачи: что выбрал и заполнил заявитель, в порядке полей. */
export function ticketRequestLines(ticket) {
  if (!ticket?.requestKind) return [];
  const details = ticket.details || {};
  const lines = [`Категория: ${ticket.requestName || ticket.requestKind}`];
  if (trimmed(ticket.impact)) lines.push(`Сколько людей не может работать: ${trimmed(ticket.impact)}`);
  const fields = ticket.requestFields || [];
  // Подпись-вопрос («Можно пересесть на другое место?») — без двоеточия после знака вопроса.
  fields.filter((f) => f.key !== 'workplace' && requestFieldShown(f, details) && trimmed(details[f.key]))
    .forEach((f) => lines.push(`${f.label}${/[?:]$/.test(f.label) ? '' : ':'} ${readableDate(trimmed(details[f.key]))}`));
  const place = placeText(ticket.place);
  if (place) lines.push(`Где: ${place}`);
  if (trimmed(ticket.phone)) lines.push(`Контактный телефон: ${trimmed(ticket.phone)}`);
  return lines;
}

export function ticketTaskDescription(ticket) {
  const topic = ticketTopic(ticket?.category, ticket?.subcategory);
  const addendum = ticketDescriptionAddendum(ticket);
  const extra = ticketExtraLines(ticket);
  const request = ticketRequestLines(ticket);
  return [
    request.length ? request.join('\n') : '',
    topic ? `Тема: ${topic}` : '',
    ticketBodyText(ticket),
    addendum ? `Со слов заявителя:\n${addendum}` : '',
    extra.length ? ['Детали:', ...extra].join('\n') : '',
  ].filter(Boolean).join('\n\n');
}

const SUBJECT_MAX = 120;

/* Заголовок задачи — заголовок заявки от ИИ; без ИИ — первая строка описания,
   по границе слова. */
export function ticketTaskSubject(ticket) {
  const title = trimmed(String(ticket?.title || '').replace(/\s+/g, ' '));
  if (title) return title.slice(0, 255);
  const source = trimmed(ticket?.description) || trimmed(stripTelegramTags(ticket?.text || ''));
  let line = source.split(/\r?\n/).map(trimmed).find(Boolean) || '';
  line = line.replace(/\s+/g, ' ');
  if (line.length > SUBJECT_MAX) {
    const cut = line.slice(0, SUBJECT_MAX);
    const space = cut.lastIndexOf(' ');
    line = `${(space > SUBJECT_MAX * 0.6 ? cut.slice(0, space) : cut).replace(/[\s,.;:—-]+$/, '')}…`;
  }
  return line ? line.charAt(0).toUpperCase() + line.slice(1) : '';
}

/* Чего не хватает, чтобы отправить. Ключи — якоря полей (data-issue-anchor):
   по ним подвал формы листает к первому пустому. */
export function ticketIssues(ticket, files = []) {
  const issues = [];
  // Категория (ТЗ §2) — только когда сервер прислал справочник категорий. «Масштаб»
  // (сколько людей не может работать) — по желанию (владелец 11.12): без ответа сервер
  // считает приоритет по одной категории.
  if (ticket?.typesOn && !ticket.requestKind) issues.push({ key: 'request-kind', text: 'Выберите категорию заявки' });
  // Место — капсула «+ РМ», она в форме перед полями категории.
  if (placeRequired(ticket) && !isPlaceFilled(ticket?.place)) issues.push({ key: 'ticket-place', text: PLACE_ISSUE_TEXT });
  if (ticket?.typesOn) {
    const details = ticket.details || {};
    (ticket.requestFields || []).forEach((f) => {
      if (f.key === 'workplace' || !f.required || !requestFieldShown(f, details) || trimmed(details[f.key])) return;
      // Скриншот или аудио, приложенные через «+ Файлы», заменяют текст поля (ТЗ §6).
      if (f.attachment && files.some((file) => String(file?.type || '').startsWith(`${f.attachment}/`))) return;
      issues.push({ key: `request-field-${f.key}`, text: `Заполните «${f.label}»` });
    });
  }
  if (!ticketBodyText(ticket)) issues.push({ key: 'ticket-description', text: 'Опишите, что случилось' });
  missingTicketFields(ticket?.fields, ticket?.values).forEach((field) => {
    issues.push({ key: `ticket-field-${field.key}`, text: 'Без этого заявку не возьмут в работу' });
  });
  return issues;
}

/* Журнал заявок (it_tickets): тема, профиль, срочность в шкале ИИ и
   заполненные поля. Заголовок и текст сервер берёт из самой задачи. Место —
   строкой «18 этаж, СЗоВ, РМ 16» под прежним ключом workplace: им же категория
   («Рабочее место» у оборудования) проверяет, что место указано. */
export function ticketLogPayload(ticket) {
  const place = placeText(ticket?.place).slice(0, 2000);
  const fields = {};
  Object.entries(ticket?.values || {}).forEach(([key, value]) => {
    const text = trimmed(value);
    if (key && text) fields[key] = text.slice(0, 2000);
  });
  if (place) fields.workplace = place;
  const aiPriority = norm(ticket?.aiPriority);
  const priority = aiPriority && TICKET_TASK_PRIORITY[aiPriority] === ticket?.priority
    ? aiPriority
    : (TASK_TICKET_PRIORITY[ticket?.priority] || 'medium');
  const details = {};
  Object.entries(ticket?.details || {}).forEach(([key, value]) => {
    const text = trimmed(value);
    if (key && text) details[key] = text.slice(0, 2000);
  });
  if (place) details.workplace = place;
  return {
    profile: HELPDESK_PROFILES.includes(ticket?.profile) ? ticket.profile : '',
    category: trimmed(ticket?.category),
    subcategory: trimmed(ticket?.subcategory),
    priority,
    fields,
    // Категория (IC-4): по ней сервер проверяет обязательные поля и считает приоритет и срок.
    ...(ticket?.requestKind ? {
      kind: ticket.requestKind,
      impact: trimmed(ticket.impact),
      details,
      phone: trimmed(ticket.phone).slice(0, 80),
    } : {}),
  };
}

/* Скриншот из буфера обмена (Ctrl+V в описании) — вложение заявки. Имя
   у вставленной картинки браузер даёт одинаковое («image.png»), поэтому
   подписываем временем: два снимка подряд не схлопнутся в один. */
export function clipboardFiles(clipboardData, now = new Date()) {
  /* Скопировали ячейки Excel или абзац Word — Office кладёт рядом с текстом ещё и
     картинку выделения. Это вставка текста, а не скриншот: вложением её не берём. */
  const types = Array.from(clipboardData?.types || []);
  const text = typeof clipboardData?.getData === 'function' ? clipboardData.getData('text/plain') : '';
  if (text || types.includes('text/plain') || types.includes('text/html')) return [];
  const items = Array.from(clipboardData?.items || []);
  const stamp = `${String(now.getHours()).padStart(2, '0')}-${String(now.getMinutes()).padStart(2, '0')}-${String(now.getSeconds()).padStart(2, '0')}`;
  return items
    .filter((item) => item?.kind === 'file')
    .map((item) => item.getAsFile?.())
    .filter(Boolean)
    .map((file, index) => {
      const isImage = String(file.type || '').startsWith('image/');
      const generic = !file.name || /^image\.(png|jpe?g|gif|webp)$/i.test(file.name);
      if (!isImage || !generic || typeof File === 'undefined') return file;
      const ext = (String(file.type).split('/')[1] || 'png').replace('jpeg', 'jpg');
      return new File([file], `Снимок ${stamp}${index ? `-${index + 1}` : ''}.${ext}`, { type: file.type });
    });
}
