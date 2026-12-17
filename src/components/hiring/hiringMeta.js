/*
 * Подписи и форматирование раздела «Воронка найма» (#404).
 *
 * Время с сервера — наивное время Алматы («2026-10-30T14:00:00»), поэтому разбирается по
 * цифрам строки, а не через new Date(): в браузере с другим поясом Date сдвинул бы часы.
 * Коды этапов, подстатусов и причин — те же, что в hiring/rules.py; подписи приходят в
 * meta первого ответа, здесь — только то, что нужно до загрузки и для форматирования.
 */

export const STAGES = [
    'contacts', 'responses', 'in_work', 'invited_office', 'online_interview', 'invited_training', 'refused', 'on_training',
    'on_line', 'dropped', 'hired', 'no_response',
];
export const STAGE_LABELS = {
    contacts: 'Контакты',
    responses: 'Отклики',
    in_work: 'В работе',
    invited_office: 'Приглашен в офис',
    // Второй путь после дозвона — рядом с офисом (схема владельца 04.12.2026; в схеме подписан «Обучение онлайн»,
    // владелец уточнил: это онлайн-собеседование вместо визита).
    online_interview: 'Собеседование онлайн',
    invited_training: 'Приглашен на обучение',
    refused: 'Отказ',
    on_training: 'Вышел на обучение',
    on_line: 'Вышел на линию',
    dropped: 'Отсев',
    hired: 'Отработал 7 дней',
    // Категория тренера (SZOV-10), не этап: карточка остаётся в «Отработал 7 дней», с десятой смены — ещё и здесь
    // (колонка доски за «7 днями», строка воронки, история). Ставит система сама, как и «7 дней».
    hired_10: 'Отработал 10 дней',
    no_response: 'Не отвечает звонок/чат',
};
/* «Не отвечает звонок/чат» — архив молчащих (владелец 20.11.2026: «отдельный список как архив», «по умолчанию
   завёрнутый и серый»): последняя колонка доски свёрнута, пока её не раскрыли (BoardTab, ARCHIVE_OPEN_KEY). */
export const ARCHIVE_STAGE = 'no_response';
export const POOL_STAGES = ['contacts', 'responses'];
export const FINAL_STAGES = ['refused', 'dropped', 'hired'];
export const FUNNEL_STAGES = ['in_work', 'dialed', 'invited_office', 'online_interview', 'invited_training', 'on_training', 'on_line',
    'hired', 'hired_10'];
export const FUNNEL_LABELS = { ...STAGE_LABELS, dialed: 'Дозвон' };

/* «Недозвон / не ответил» — кандидат не ответил ни на звонок, ни на сообщение в WhatsApp (владелец
   09.11.2026). Исход самого звонка в ленте — TOUCH_RESULT_LABELS: там «Недозвон» без WhatsApp. «Думает» — кандидат на
   связи, но ещё не решил (владелец 05.12.2026). */
export const SUBSTAGE_LABELS = {
    dial: 'Дозвон', no_answer: 'Недозвон / не ответил', whatsapp: 'Переписка в WhatsApp', thinking: 'Думает',
    expected: 'Ожидается', came: 'Пришел', no_show: 'Не пришел', done: 'Проведено',
    ours: 'Наш отказ', candidate: 'Отказ кандидата', self: 'Сам', we: 'Мы',
};
export const TOUCH_RESULT_LABELS = { dial: 'Дозвон', no_answer: 'Недозвон' };

/* Цвет источника (владелец 20.11.2026: «понятие Канал надо убрать и всё запихать в источник… выбрать цвет прямо в
   источниках»; стартовые цвета — его же слова о каналах 09.11.2026: Таргет — синий, hh — красный, Каспи — розовый).
   Палитра — как у списков «Напоминаний»: коды те же, что rules.SOURCE_COLORS на сервере; без цвета — серый. Источник
   на карточке — светлая плашка с цветной точкой: оттенок различим и у близких цветов (красный и розовый), а плашка не
   кричит рядом с подстатусом. Классы — целыми строками, иначе сборка Tailwind их не увидит. */
export const SOURCE_COLORS = {
    red: { label: 'Красный', pill: 'bg-red-50 text-red-700 ring-1 ring-red-200/80', dot: 'bg-red-500' },
    orange: { label: 'Оранжевый', pill: 'bg-orange-50 text-orange-700 ring-1 ring-orange-200/80', dot: 'bg-orange-500' },
    yellow: { label: 'Жёлтый', pill: 'bg-yellow-50 text-yellow-800 ring-1 ring-yellow-200/80', dot: 'bg-yellow-400' },
    green: { label: 'Зелёный', pill: 'bg-green-50 text-green-700 ring-1 ring-green-200/80', dot: 'bg-green-500' },
    teal: { label: 'Бирюзовый', pill: 'bg-teal-50 text-teal-700 ring-1 ring-teal-200/80', dot: 'bg-teal-500' },
    blue: { label: 'Синий', pill: 'bg-blue-50 text-blue-700 ring-1 ring-blue-200/80', dot: 'bg-blue-500' },
    violet: { label: 'Фиолетовый', pill: 'bg-violet-50 text-violet-700 ring-1 ring-violet-200/80', dot: 'bg-violet-500' },
    pink: { label: 'Розовый', pill: 'bg-pink-50 text-pink-700 ring-1 ring-pink-200/80', dot: 'bg-pink-500' },
    gray: { label: 'Серый', pill: 'bg-slate-100 text-slate-700 ring-1 ring-slate-200/80', dot: 'bg-slate-400' },
};
export const SOURCE_COLOR_CODES = Object.keys(SOURCE_COLORS);
export const sourceTone = (color) => SOURCE_COLORS[color] || SOURCE_COLORS.gray;

/** Источники, которые можно поставить карточке: включённые и того же вида — отклику источники откликов, контакту
 *  базы (сервер проверяет то же, HiringService._card_source). Порядок — справочника. */
export const sourceChoices = (card, sources) => {
    const kind = card?.kind === 'contact' ? 'contacts' : 'responses';
    return (sources || []).filter((source) => source.kind === kind && source.is_active !== false);
};

/* ─── «Уведомления» (IC-373): отбивка в Telegram о новом отклике по источникам, QR анкеты ─── */

/** Источники, о новых откликах которых можно включить отбивку: включённые источники откликов, порядок справочника.
 *  Контакты (загруженные базы, «База HeadHunter») откликами в пул не приходят — им отбивки нет (сервер проверяет то же). */
export const notifySourceChoices = (sources) => (sources || [])
    .filter((source) => source?.kind === 'responses' && source.is_active !== false);

/** «Открыть бота»: имя бота портала от сервера (getMe) → ссылка t.me; «@» отрезается, чужое имя — без ссылки. */
export const botLink = (username) => {
    const name = String(username || '').trim().replace(/^@/, '');
    return /^[A-Za-z0-9_]{3,64}$/.test(name) ? `https://t.me/${name}` : null;
};

export const ANKETA_QR_SOURCE = 'qr_form';
/** QR анкеты по языкам: подпись окна и имена файлов при скачивании — как у владельца в «Загрузках». Казахский код ведёт
 *  на ?lang=kk — анкета сразу на казахском (src/job/useLang.js). */
export const ANKETA_QR_LANGS = {
    ru: {
        label: 'Рус', subtitle: 'icorehub.kz/job — анкета откроется на русском',
        cardFile: 'QR анкеты — iGroup карточка.png', codeFile: 'QR анкеты — iGroup фирменный.png',
    },
    kk: {
        label: 'Қаз', subtitle: 'icorehub.kz/job?lang=kk — анкета откроется на казахском',
        cardFile: 'QR анкеты — iGroup карточка (каз).png', codeFile: 'QR анкеты — iGroup фирменный (каз).png',
    },
};

/** Добавить или убрать значение из списка (свёрнутые колонки и группы доски); исходный массив не меняется. */
export const toggleInList = (list, value) => {
    const items = Array.isArray(list) ? list : [];
    return items.includes(value) ? items.filter((item) => item !== value) : [...items, value];
};

/** Свёрнута ли колонка доски: обычная — если её свернули (collapsed), архив «Не отвечает звонок/чат» — пока его не
 *  раскрыли (opened; владелец 20.11.2026: «по умолчанию завёрнутый и серый»). */
export const columnCollapsed = (stage, collapsed, opened) => (stage === ARCHIVE_STAGE
    ? !(Array.isArray(opened) && opened.includes(stage))
    : Array.isArray(collapsed) && collapsed.includes(stage));

/** Ключ группы «Откликов» в списке раскрытых: id источника, у карточек без источника — 'none'. */
export const groupKey = (group) => (group?.source_id === null || group?.source_id === undefined ? 'none' : String(group.source_id));

const GROUP_KEY_RE = /^(\d+|none)$/;

/* «Приглашен в офис» и «Приглашен на обучение» на доске — по дням (владелец 24.11.2026: «разбивку по датам приглашения
   начиная от сегодня… как в откликах раскрыть и посмотреть людей, которые приглашены к этому дню»; «прошлые дни должны
   уходить вниз»). День в офисе — дата визита, на обучении — старт группы; порядок дней задаёт сервер (rules.day_order).
   Дни свёрнуты, пока их не раскрыли, — как группы «Откликов». */
export const DATED_STAGES = ['invited_office', 'online_interview', 'invited_training'];
const DAY_ARG = { invited_office: 'office', online_interview: 'online', invited_training: 'training' };
const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;
const DAY_KEY_RE = /^(\d{4}-\d{2}-\d{2}|none)$/;
// Сколько раскрытых дней колонки помнит браузер: прошедшие дни иначе копились бы в нём без конца.
const OPEN_DAYS_KEPT = 60;

/** Ключ дня в списке раскрытых: «2026-11-24», у карточек без даты — 'none'. */
export const dayKey = (group) => (group?.day ? String(group.day).slice(0, 10) : 'none');

/** Раскрытые дни колонок, как их запомнил браузер: {этап: [ключи]}; чужое и мусор отбрасываются. */
export const openDaysFrom = (raw) => Object.fromEntries(DATED_STAGES.map((stage) => [stage,
    (raw && typeof raw === 'object' && Array.isArray(raw[stage]) ? raw[stage] : [])
        .map(String).filter((key) => DAY_KEY_RE.test(key)).slice(-OPEN_DAYS_KEPT)]));

/** «Показать ещё» у дня: дата добавляется в список один раз; у группы без даты раскрывать нечем. */
export const withExpandedDay = (list, group) => {
    const items = Array.isArray(list) ? list : [];
    const key = dayKey(group);
    return key === 'none' || items.includes(key) ? items : [...items, key];
};

/*
 * Чем период доски отбирает колонки после «Откликов» — выбор у дат (владелец 07.12.2026: «Переключатель у дат»): по дню
 * взятия в работу (как с 26.11.2026, сервер так и делает без выбора) или по дню отклика. Те же коды, что
 * rules.PERIOD_BASES на сервере. «Контакты» и «Отклики» — всегда по дню поступления.
 */
export const PERIOD_BY_TAKEN = 'taken';
export const PERIOD_BY_RECEIVED = 'received';
export const PERIOD_BASE_OPTIONS = [
    { value: PERIOD_BY_TAKEN, label: 'По взятию' },
    { value: PERIOD_BY_RECEIVED, label: 'По отклику' },
];
export const PERIOD_BY_HINT = 'Как даты отбирают колонки после «Откликов». «По взятию» — кого взяли в работу в эти дни: '
    + 'вчерашний отклик, взятый сегодня, — в «Сегодня». «По отклику» — где сейчас кандидаты, откликнувшиеся в эти дни. '
    + '«Контакты» и «Отклики» всегда — по дню отклика.';

/*
 * Автоотклик hh (владелец 07.12.2026: «Надо сделать так что бы интеграция передавала признак Автоотклик»): hh откликнулся
 * за соискателя сам — тот включил автоотклики. Коды — hh.AUTO_RESPONSES на сервере; на карточке — плашка с пояснением.
 */
export const HH_AUTO_RESPONSE_LABELS = { AUTO_RESPONSE: 'Автоотклик', AUTO_RESPONSE_HH_PRO: 'Автоотклик hh PRO' };
export const HH_AUTO_RESPONSE_HINTS = {
    AUTO_RESPONSE: 'Откликнулся hh, а не сам кандидат: у него включены автоотклики, и вакансия подошла к резюме. '
        + 'Об отклике он может не знать.',
    AUTO_RESPONSE_HH_PRO: 'Автоотклик подписчика hh PRO: кандидат отметил, что хочет работать в компании, и hh '
        + 'откликнулся за него. Об отклике он может не знать.',
};
/** Подпись плашки автоотклика по коду карточки (hh_auto_response); незнакомый код и пусто — ''. */
export const hhAutoResponseLabel = (code) => (Object.prototype.hasOwnProperty.call(HH_AUTO_RESPONSE_LABELS, code || '')
    ? HH_AUTO_RESPONSE_LABELS[code] : '');

/*
 * Анкета по QR (задача IC-373, hiring/apply.py): ответы кандидата в карточке (form_answers) — возраст, языки, удобное
 * время смен — и пометка «не подходит» (владелец 10.12.2026: «класть в общий список и с пометкой»). Коды — те же, что
 * у сервера (apply.LANGUAGES, SHIFTS, UNFIT_CODES); tests/test_hiring_apply.py сверяет.
 */
export const FORM_LANGUAGE_LABELS = { both: 'казахский и русский', ru: 'только русский', kk: 'только казахский' };
export const FORM_SHIFT_LABELS = { morning: 'утро', day: 'день', evening: 'вечер', night: 'ночь', any: 'в любое время' };
export const FORM_UNFIT_LABELS = { age: 'младше 18', no_kk: 'нет казахского', no_ru: 'нет русского' };

/** Почему кандидат не подходит по анкете — подписи по порядку: ['младше 18', 'нет казахского']; пусто — подходит. */
export const formUnfitReasons = (answers) => (Array.isArray(answers?.unfit) ? answers.unfit : [])
    .map((code) => FORM_UNFIT_LABELS[code]).filter(Boolean);

/** Пометка в карточке: «не подходит: младше 18, нет казахского» или '' — подходит или анкеты нет. На узкой карточке
 *  доски целиком не помещается — там причины отдельными плашками (formUnfitReasons). */
export const formUnfitLabel = (answers) => {
    const reasons = formUnfitReasons(answers);
    return reasons.length ? `не подходит: ${reasons.join(', ')}` : '';
};

/** Строки ответов для карточки: [{ label, value, unfit }]; возраст удалённому рекрутеру не приходит (как дата рождения). */
export const formAnswerRows = (answers) => {
    if (!answers || typeof answers !== 'object') return [];
    const unfit = new Set(Array.isArray(answers.unfit) ? answers.unfit : []);
    const rows = [];
    if (Number.isInteger(answers.age)) {
        rows.push({ label: 'Возраст', value: `${answers.age} ${plural(answers.age, 'год', 'года', 'лет')}`, unfit: unfit.has('age') });
    }
    if (FORM_LANGUAGE_LABELS[answers.languages]) {
        rows.push({ label: 'Языки', value: FORM_LANGUAGE_LABELS[answers.languages], unfit: unfit.has('no_kk') || unfit.has('no_ru') });
    }
    const shifts = (Array.isArray(answers.shifts) ? answers.shifts : []).map((code) => FORM_SHIFT_LABELS[code]).filter(Boolean);
    if (shifts.length) rows.push({ label: 'Время смен', value: shifts.join(', '), unfit: false });
    return rows;
};

/** Основа периода, как её запомнил браузер: чужое и пустое — «по взятию», как без выбора. */
export const periodBasisFrom = (value) => (value === PERIOD_BY_RECEIVED ? PERIOD_BY_RECEIVED : PERIOD_BY_TAKEN);

/*
 * Запрос доски. Период — общий для всех колонок (владелец 24.11.2026: «сделать пикер периода общим на все столбцы»; до
 * этого он был только у «Откликов»): from / to, «по» — включительно; periodBy — чем он режет колонки после «Откликов»
 * (уходит, только когда период выбран и выбрано «по отклику»: «по взятию» сервер делает и сам). open — раскрытые группы
 * «Откликов» (группы свёрнуты по умолчанию — решение владельца 20.11.2026): карточки сервер отдаёт только им, '-' — ни
 * одной; без open сервер отдал бы карточки всем. expand — источники, где нажали «Показать ещё». Так же дни колонок
 * «Приглашен в офис / на обучение»: openDays и expandedDays — {этап: [дни]} → office_open, training_open (с openDays
 * уходят оба, '-' — ни одного дня) и office_expand, training_expand. Пустые отборы не отправляются.
 */
export const boardQuery = ({
    mine = false, query = '', filters = {}, period = {}, periodBy = PERIOD_BY_TAKEN, expanded = [], open, openDays, expandedDays,
} = {}) => {
    const dated = Boolean(period?.from || period?.to);
    const params = {
        mine: mine ? '1' : undefined,
        q: String(query || '').trim() || undefined,
        vacancy_id: filters.vacancy_id || undefined,
        city: filters.city || undefined,
        source_id: filters.source_id || undefined,
        recruiter_id: filters.recruiter_id || undefined,
        from: period?.from || undefined,
        to: period?.to || undefined,
        period_by: dated && periodBy === PERIOD_BY_RECEIVED ? PERIOD_BY_RECEIVED : undefined,
        open: Array.isArray(open) ? (open.filter((key) => GROUP_KEY_RE.test(String(key))).join(',') || '-') : undefined,
        expand: (expanded || []).filter((key) => /^\d+$/.test(String(key))).join(',') || undefined,
    };
    DATED_STAGES.forEach((stage) => {
        if (openDays && typeof openDays === 'object') {
            const keys = (Array.isArray(openDays[stage]) ? openDays[stage] : []).filter((key) => DAY_KEY_RE.test(String(key)));
            params[`${DAY_ARG[stage]}_open`] = keys.join(',') || '-';
        }
        const more = Array.isArray(expandedDays?.[stage]) ? expandedDays[stage] : [];
        params[`${DAY_ARG[stage]}_expand`] = more.filter((key) => DAY_RE.test(String(key))).join(',') || undefined;
    });
    return Object.fromEntries(Object.entries(params).filter(([, value]) => value !== undefined));
};

/** Карточки группы «Откликов»: сервер присылает их номера (card_ids), сами карточки лежат в колонке. */
export const groupCards = (group, cardsById) => (group?.card_ids || []).map((id) => cardsById.get(id)).filter(Boolean);

/** «Показать ещё» у группы: её источник добавляется в expand один раз; у группы без источника раскрывать нечем. */
export const withExpanded = (list, group) => {
    const items = Array.isArray(list) ? list : [];
    if (group?.source_id === null || group?.source_id === undefined) return items;
    const key = String(group.source_id);
    return items.includes(key) ? items : [...items, key];
};

/** Тело запроса окна источника: новому — название, вид и цвет, существующему — название и цвет (вид не меняется). */
export const sourceRequestBody = (form, existing = null) => {
    const body = { name: String(form?.name || '').trim(), color: form?.color || null };
    return existing?.id ? body : { ...body, kind: form?.kind === 'contacts' ? 'contacts' : 'responses' };
};

/* Цвет только со смыслом: завершения (отказ, отсев — красный; найм закрыт — зелёный),
   просрочка — янтарный. Рабочие этапы не красятся. */
export const STAGE_TONES = { refused: 'red', dropped: 'red', hired: 'green', hired_10: 'green', no_response: 'gray' };
export const SUBSTAGE_TONES = { no_answer: 'amber', no_show: 'red', came: 'green', dial: 'green', done: 'green', thinking: 'blue' };

export const TOUCH_LABELS = {
    call: 'Звонок', whatsapp: 'WhatsApp', comment: 'Комментарий', repeat_response: 'Повторный отклик', system: 'Система',
};
/* Звонки из телефонии Binotel (hiring/calls.py): исход — как в журнале «Удаленного КЦ». */
export const CALL_RESULT_LABELS = { answered: 'Дозвонились', busy: 'Занято', no_answer: 'Не поднял трубку', other: 'Не состоялся' };
export const CALL_RESULT_TONES = { answered: 'green', busy: 'amber', no_answer: 'amber', other: 'slate' };
export const CALL_DIRECTION_LABELS = { out: 'Исходящий звонок', in: 'Входящий звонок' };

/** «3:07» — длительность разговора в секундах. */
export const fmtDuration = (seconds) => {
    const total = Math.max(0, Number(seconds) || 0);
    return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`;
};
export const MOTIVATION_LABELS = {
    pending: 'Ждёт 7 смен', counted: 'Засчитано', paid: 'Выплачено', cancelled: 'Отменено',
};
export const MOTIVATION_TONES = { pending: 'amber', counted: 'green', paid: 'green', cancelled: 'red' };
export const GRANT_LABELS = { lead: 'Руководитель рекрутинга', staff: 'Штатный рекрутер', remote: 'Удалённый рекрутер' };
export const REASON_KIND_LABELS = {
    refusal_ours: 'Наш отказ', refusal_candidate: 'Отказ кандидата', drop_self: 'Отсев «сам»', drop_we: 'Отсев «мы»',
};
/* Инициатор перехода → вид причины (как rules.REASON_KIND_FOR). */
export const reasonKindFor = (stage, initiator) => ({
    'refused:ours': 'refusal_ours', 'refused:candidate': 'refusal_candidate',
    'dropped:self': 'drop_self', 'dropped:we': 'drop_we',
}[`${stage}:${initiator}`] || null);

export const ASSIGNMENT_LABELS = {
    take: 'Взял в работу', reassign: 'Переназначена', release: 'Возвращена в пул', auto_timeout: 'Вернулась в пул по сроку',
    reactivate: 'Повторная активация', recruiter_off: 'Рекрутер отключён',
};

/* Карточка, вернувшаяся в пул (владелец 09.12.2026: вернувшиеся при отключении рекрутера карточки приняли за новые отклики
   со старой датой): сервер отдаёт у карточки пула pool_return — {reason, at, by_name, comment, recruiter_name}, у свежей —
   null. На доске — пометка «вернулась», в карточке — почему и от кого. */

/** Почему вернулась: «рекрутер отключён», «без касаний 30 дней», «вернул(а) <кто> · «комментарий»». */
export const poolReturnWhy = (info) => {
    if (!info) return '';
    const comment = String(info.comment || '').trim();
    if (info.reason === 'recruiter_off') return 'рекрутер отключён';
    if (info.reason === 'auto_timeout') return comment ? comment.charAt(0).toLowerCase() + comment.slice(1) : 'без касаний по сроку';
    const who = String(info.by_name || '').trim();
    return [who ? `вернул(а) ${who}` : 'вернули вручную', comment ? `«${comment}»` : ''].filter(Boolean).join(' · ');
};

/** Подсказка пометки на доске: когда, почему и у кого была. */
export const poolReturnHint = (info) => (info ? [
    `Вернулась в пул ${shortTime(info.at)}`, poolReturnWhy(info),
    info.recruiter_name ? `прошлый рекрутер — ${info.recruiter_name}` : '',
].filter(Boolean).join(' · ') : '');
export const INTEGRATION_LABELS = { hh: 'HeadHunter', olx: 'OLX', webhook: 'Вебхук площадок' };
export const INTEGRATION_STATE_LABELS = { ok: 'Работает', not_configured: 'Не настроена', error: 'Ошибка' };

/* Вакансии hh.kz в «Настройках → Интеграции» (владелец 23.11.2026: «Добавь в настройки возможность выбрать какие
 * вакансии отслеживать»; 17.12.2026: «новые вакансии не попадали в воронку автоматически а только после включения и выбора
 * вакансии»): тумблер у каждой, у включённой — с какой вакансией iCORE заводить карточки. Без неё отклики не идут, поэтому
 * пункта «без вакансии» в выборе нет: не нужна — выключают тумблером. */
export const HH_LINK_ICORE = 'Выберите вакансию iCORE';

/* Что с откликами вакансии hh: off — выключена, wait — включена и ждёт выбора вакансии iCORE (отклики не идут), on — идут.
 * Прежний сервер поля active не присылает: у него включённая шла и без вакансии iCORE. */
export const hhVacancyState = (vacancy) => {
    if (!vacancy?.on) return 'off';
    return vacancy.active === false ? 'wait' : 'on';
};

/* Строка вакансии, пока правка сохраняется: «идёт» считается тем же правилом, что на сервере, — включена и вакансия iCORE
 * выбрана (закреплённой за «Нелинейной вакансией» она не нужна). */
export const hhWithChange = (vacancy, change) => {
    if (!change) return vacancy;
    const next = { ...vacancy, ...change };
    if (typeof vacancy.active === 'boolean') next.active = Boolean(next.on && (next.vacancy_id || next.nl_vacancy));
    return next;
};

/* Варианты выбора вакансии iCORE: действующие вакансии воронки. */
export const hhIcoreOptions = (vacancies) => (vacancies || [])
    .filter((v) => v.is_active !== false).map((v) => ({ value: String(v.id), label: v.name }));

/* Значение выбора вакансии iCORE: связанная вакансия, если её ещё можно выбрать, иначе null (подсказка) — так же
 * поступает сервер (выключенную вакансию iCORE отклику не ставит). */
export const hhIcoreValue = (vacancyId, options) => {
    const value = vacancyId ? String(vacancyId) : '';
    return value && (options || []).some((option) => option.value === value) ? value : null;
};

/* Подпись под вакансией hh: город, отклики в кабинете и — у включённой позже — с какого момента её отклики идут. */
export const hhVacancyMeta = (vacancy) => [
    vacancy.area,
    vacancy.responses != null ? `откликов ${vacancy.responses}` : null,
    hhVacancyState(vacancy) === 'on' && vacancy.tracked_since ? `отслеживается с ${shortTime(vacancy.tracked_since)}` : null,
].filter(Boolean).join(' · ');

/* «638 карточек», «1 карточка» — сколько откликов выключенной вакансии можно убрать из «Откликов». */
export const cardsCount = (n) => `${n} ${plural(n, 'карточка', 'карточки', 'карточек')}`;

/* Что ответить на «Убрать»: сколько карточек ушло и почему остались остальные. */
export const hhClearedText = ({ removed = 0, kept = 0 } = {}) => [
    removed ? `Убрано из «Откликов»: ${cardsCount(removed)}` : 'Убирать нечего',
    kept ? `Осталось ${kept}: с ними уже работали, или кандидат откликался ещё куда-то` : '',
].filter(Boolean).join('. ');

/* Плашка «Базы hh» о беде моста — только когда поиск по базе правда стоит: мост не берёт задания при потере входа и
 * при защите сайта (cdr_bridge/hh_bridge.py, run_task). «Учётке не видно вакансий» (мост hh/1.8.0, на прежнем портале —
 * «ошибка») и прочие сбои hh поиску не мешают: прежде плашка говорила «потерял вход» при любой беде, и с 1.8.0 висела бы
 * у всех рекрутеров днями, пока на hh не дадут доступ к вакансиям. */
export const hhBaseBridgeNotice = (bridge) => {
    if (!bridge?.ready) return null;
    if (bridge.session === 'login_required') {
        return { title: 'Мост hh потерял вход', text: 'Поиск и резюме не обновляются, пока владелец не войдёт в hh заново' };
    }
    if (bridge.session === 'blocked') {
        return { title: 'hh не пускает мост (защита сайта)', text: 'Поиск и резюме не обновляются, пока hh снова не пустит — мост пробует сам' };
    }
    return null;
};

/* Сколько открытых вакансий компании учётке моста на hh не видно (владелец 04.12.2026: «почему не отображаются вакансии
 * head hunter в интеграции»): их отклики мост не читает, а доступ к ним даёт тот, кто управляет менеджерами компании на
 * hh. Число открытых мост сообщает с hh/1.8.0; прежний мост его не знает — строки нет. Видно всё — строки нет. */
export const hhHiddenNote = (view) => {
    const open = view?.account?.open_vacancies;
    const seen = Array.isArray(view?.vacancies) ? view.vacancies.length : 0;
    if (!Number.isInteger(open) || open <= seen) return null;
    return `Открытых вакансий компании на hh — ${open}, мосту видно ${seen}: отклики остальных не переносятся. `
        + 'Доступ к ним учётке моста даёт тот, кто управляет менеджерами компании на hh.';
};

/* Правило одной вакансии hh в теле настроек. */
const hhRuleBody = (rule) => ({
    on: rule.on === true,
    vacancy_id: rule.vacancy_id || null,
    // Выбор по автооткликам (владелец 07.12.2026) уходит как есть: true — «Переносить», false — «Не переносить». Выбора
    // не было — поля нет, и сервер их не переносит (владелец 11.12.2026: «у новых вакансий были отключены автоотклики
    // дефолтно»).
    ...(typeof rule.auto_responses === 'boolean' ? { auto_responses: rule.auto_responses } : {}),
});

/* Тело PUT /integrations/hh/settings: прежние правила (и вакансий, которых мост сейчас не видит) + правка одной.
 * Выключение связь с вакансией iCORE не стирает: включили снова — она на месте. Правка называет только то, что меняет:
 * тумблер «отслеживать» не сбрасывает выбор по автооткликам. */
export const hhSettingsBody = (savedRules, id, change) => {
    const vacancies = {};
    Object.entries(savedRules || {}).forEach(([key, rule]) => {
        if (rule && typeof rule === 'object') vacancies[key] = hhRuleBody(rule);
    });
    if (id != null && change) {
        const before = vacancies[String(id)] || {};
        vacancies[String(id)] = hhRuleBody({
            ...change,
            auto_responses: change.auto_responses === undefined ? before.auto_responses : change.auto_responses,
        });
    }
    return { vacancies };
};

/* «Автоотклики» у вакансии hh в «Интеграциях» (владелец 07.12.2026: «добавить возможность выключить получение авто
 * откликов в настройках вакансии»): переносить их в «Отклики» или нет. */
export const HH_AUTO_RESPONSE_OPTIONS = [
    { value: 'on', label: 'Переносить' },
    { value: 'off', label: 'Не переносить' },
];
export const HH_AUTO_RESPONSES_HINT = 'Автоотклик — hh откликнулся за кандидата сам: у того включены автоотклики, и '
    + 'вакансия подошла к резюме. «Переносить» — такие отклики приходят в «Отклики» с плашкой «Автоотклик». «Не '
    + 'переносить» — карточек из них нет, а на hh они остаются непросмотренными. У новых вакансий по умолчанию — «Не '
    + 'переносить». На самом hh вакансия продолжает принимать автоотклики.';

/* Резюме отклика hh во вкладке «Резюме» карточки (владелец 23.11.2026: «все резюме и письмо человека который обратился
 * отобразились сразу в карточке»). Подписи кодам hh даёт сервер; здесь — деньги, сроки и сводка одной строкой. */
const HH_MONTHS_SHORT = ['янв', 'фев', 'мар', 'апр', 'май', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];

/** «250 000 ₸» по {amount, sign}. */
export const hhMoney = (salary) => {
    if (!salary || !Number.isFinite(Number(salary.amount)) || Number(salary.amount) <= 0) return '';
    const amount = String(Math.round(Number(salary.amount))).replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
    return `${amount} ${salary.sign || salary.currency || ''}`.trim();
};

/** «5 лет 3 мес.», «1 год», «8 мес.» по {years, months}. */
export const hhSpan = (span) => {
    const years = Number(span?.years) || 0;
    const months = Number(span?.months) || 0;
    return [years ? `${years} ${plural(years, 'год', 'года', 'лет')}` : '', months ? `${months} мес.` : '']
        .filter(Boolean).join(' ');
};

/** «янв 2020 — сейчас» по датам места работы «2020-01-01» / null. */
export const hhPeriod = (start, end) => {
    const label = (iso) => {
        const match = /^(\d{4})-(\d{2})/.exec(String(iso || ''));
        return match ? `${HH_MONTHS_SHORT[Number(match[2]) - 1] || ''} ${match[1]}`.trim() : '';
    };
    const from = label(start);
    if (!from) return '';
    return `${from} — ${label(end) || 'сейчас'}`;
};

/** Сводка резюме для главной вкладки карточки: «Оператор call-центра · 250 000 ₸ · опыт 5 лет 3 мес.». */
export const hhResumeSummary = (resume) => {
    if (!resume) return '';
    const span = hhSpan(resume.experience_total);
    return [resume.title, hhMoney(resume.salary), span ? `опыт ${span}` : (resume.experience?.length ? null : 'без опыта')]
        .filter(Boolean).join(' · ');
};

/* ── Поиск по базе резюме hh.kz (владелец 25.11.2026, вкладка «База hh») ── */

export const HH_KEYWORDS_MAX = 10;
const HH_OPERATOR_WORDS = new Set(['or', 'and', 'not', 'или', 'и', 'не']);

/** Кандидат одной строкой на карточке: «26 лет · Алматы · 200 000 ₸». */
export const hhBaseLine = (item) => [
    item?.age ? `${item.age} ${plural(item.age, 'год', 'года', 'лет')}` : null,
    item?.area || null,
    hhMoney(item?.salary) || null,
].filter(Boolean).join(' · ');

/** Подпись карточки «Базы hh» (владелец 26.11.2026: «чтобы в карточках отображались имена кандидатов, а не вакансия»):
 *  имя с hh или из карточки воронки; hh прячет имя до открытия контактов — «Имя скрыто». Ответ сервера без поля name
 *  (сервер ещё прежний) — по-прежнему должность из резюме. */
export const hhBaseName = (item) => {
    if (!item || !Object.prototype.hasOwnProperty.call(item, 'name')) {
        return { text: item?.title || 'Без должности', hidden: false };
    }
    return item.name ? { text: item.name, hidden: false } : { text: 'Имя скрыто', hidden: true };
};

/** Строка под именем: должность из резюме, возраст, город, зарплата — «Оператор call-центра · 26 лет · Алматы». */
export const hhBaseSubline = (item) => {
    if (!item || !Object.prototype.hasOwnProperty.call(item, 'name')) return hhBaseLine(item);
    return [item.title, hhBaseLine(item)].filter(Boolean).join(' · ');
};

/** Опыт на карточке: «Опыт 3 года 2 мес. · Продавец-консультант, ТОО Ромашка». */
export const hhBaseExperience = (item) => {
    const last = (item?.experience || [])[0];
    const job = last ? [last.position, last.company].filter(Boolean).join(', ') : '';
    const text = item?.experience_text || '';
    const total = text === 'без опыта' ? 'Без опыта' : (text ? `Опыт ${text}` : '');
    return [total, job].filter(Boolean).join(' · ');
};

/* Карточка «Базы hh» в духе выдачи HeadHunter (владелец 26.11.2026: «в целом стиль надо сделать похожим на сам
   HeadHunter»): фото слева, имя, «26 лет • Обновлено вчера», зарплата, зелёные метки, строки «Опыт», «Последнее место
   работы», «Где живёт». */

/** «Обновлено сегодня» / «Обновлено вчера» / «Обновлено 24 ноября» — когда кандидат обновил резюме на hh. */
export const hhUpdatedLabel = (iso, today = todayIso()) => {
    const day = String(iso || '').slice(0, 10);
    if (!/^\d{4}-\d{2}-\d{2}$/.test(day)) return '';
    if (day === today) return 'Обновлено сегодня';
    if (day === addDays(today, -1)) return 'Обновлено вчера';
    const [year, month, date] = day.split('-').map(Number);
    return `Обновлено ${date} ${MONTHS[month - 1]}${String(year) === today.slice(0, 4) ? '' : ` ${year}`}`;
};

/** Метки под зарплатой, как на hh: онлайн, статус поиска работы, контакты без списания или открыты, переписка с нами. */
export const hhBaseTags = (item) => {
    if (!item) return [];
    const tags = [];
    if (item.online) tags.push({ text: 'Онлайн', tone: 'green' });
    if (item.job_status_label) tags.push({ text: item.job_status_label, tone: item.job_status === 'active_search' ? 'green' : 'slate' });
    if (item.access === 'free') tags.push({ text: 'Контакты без списания', tone: 'green' });
    else if (item.access === 'opened') tags.push({ text: 'Контакты открыты', tone: 'green' });
    if (item.topic?.label) tags.push({ text: `${item.topic.label[0].toUpperCase()}${item.topic.label.slice(1)}`, tone: 'slate' });
    return tags;
};

/** Последнее место работы: {company, line: «Продавец-консультант • сен 2023 — окт 2026»} или null. */
export const hhBaseLastJob = (item) => {
    const last = (item?.experience || [])[0];
    if (!last || !(last.company || last.position)) return null;
    return { company: last.company || '', line: [last.position, hhPeriod(last.start, last.end)].filter(Boolean).join(' • ') };
};

/** Цвет балла ИИ: от 70 — зелёный, 50–69 — жёлтый, ниже — красный, без балла — серый. */
export const hhBaseTone = (score) => (score == null ? 'slate' : score >= 70 ? 'green' : score >= 50 ? 'amber' : 'red');

/** Нужен ли рекрутеру заход на hh, чтобы открыть номер: да, кроме уже открытых в кабинете моста. «Без списания» —
 *  тоже: пока на hh не нажали «Показать телефон», там урезанный номер «+7 776 622-» (проба 26.11.2026). */
export const hhBaseNeedsHh = (item) => item?.access !== 'opened';

const HH_STAGE_DOTS = { red: 'red', green: 'green', gray: 'slate', amber: 'amber' };

/** Этап воронки взятого кандидата (владелец 26.11.2026: «во взятых… чтобы в карточке отображались статусы воронки»):
 *  «В работе · Дозвон · №854»; цвет точки — как у этапа и подстатуса на доске (отказ и отсев — красные, «Отработал» —
 *  зелёный, недозвон — жёлтый), прочие этапы — синие. Карточки не видно (сервер прежний) — «В воронке · №…». */
export const hhBaseFunnelState = (known) => {
    const number = known?.candidate_no ? `№${known.candidate_no}` : '';
    const stage = known?.stage ? (FUNNEL_LABELS[known.stage] || STAGE_LABELS[known.stage]) : '';
    if (!stage) return { tone: 'green', text: ['В воронке', number].filter(Boolean).join(' · ') };
    const sub = known.substage ? SUBSTAGE_LABELS[known.substage] : '';
    const tone = HH_STAGE_DOTS[SUBSTAGE_TONES[known.substage]] || HH_STAGE_DOTS[STAGE_TONES[known.stage]] || 'blue';
    return { tone, text: [stage, sub, number].filter(Boolean).join(' · ') };
};

/** Можно ли отметить «Не подходит» (владелец 26.11.2026: «кнопка не подошел почему то отображается не у всех
 *  карточек»): нового — любому, кого берут — тому, кто берёт, и руководителю; взятого ведут в воронке, отклонённого — нет. */
export const hhBaseCanReject = (item, meId, manage = false) => {
    if (!item) return false;
    if (item.status === 'new') return true;
    return item.status === 'taking' && (Boolean(manage) || (meId != null && Number(item.status_by) === Number(meId)));
};

/** Состояние кандидата словом и цветом точки — одно, самое важное. */
export const hhBaseState = (item, meId) => {
    if (!item) return null;
    if (item.status === 'taken') {
        if (item.take_outcome === 'employee') return { tone: 'slate', text: 'Телефон сотрудника' };
        return hhBaseFunnelState(item.known);
    }
    if (item.status === 'taking') {
        const mine = meId != null && Number(item.status_by) === Number(meId);
        return { tone: 'blue', text: mine ? 'Ждём контакты с hh' : `Берёт ${item.status_by_name || 'рекрутер'}` };
    }
    if (item.known && !item.known.is_closed) {
        return { tone: 'amber', text: `Уже в воронке${item.known.candidate_no ? ` · №${item.known.candidate_no}` : ''}` };
    }
    if (item.status === 'rejected') return { tone: 'slate', text: 'Не подошёл' };
    if (item.access === 'free') return { tone: 'green', text: 'Контакты без списания' };
    if (item.topic?.label) return { tone: 'slate', text: `${item.topic.label[0].toUpperCase()}${item.topic.label.slice(1)}` };
    if (item.job_status === 'active_search') return { tone: 'slate', text: 'Активно ищет работу' };
    return null;
};

/** Поиск вакансии одной строкой: «Найдено на hh 6 472 · новых 12 · 25 ноября, 11:00»; идёт — «Ищем на hh…». */
export const hhBaseSearchLine = (vacancy) => {
    if (!vacancy) return '';
    if (vacancy.running) return 'Ищем на hh…';
    if (!vacancy.enabled) return 'Поиск выключен';
    if (!vacancy.last_run_at) return vacancy.last_error ? `Поиск не прошёл: ${vacancy.last_error}` : 'Первый поиск — в ближайшие минуты';
    const total = vacancy.last_total != null && Number.isFinite(Number(vacancy.last_total))
        ? `Найдено на hh ${String(vacancy.last_total).replace(/\B(?=(\d{3})+(?!\d))/g, ' ')}` : null;
    const fresh = vacancy.last_new ? `новых ${vacancy.last_new}` : 'новых нет';
    return [total, fresh, longTime(vacancy.last_run_at)].filter(Boolean).join(' · ');
};

/** Ключевые слова из поля ввода — запятая, точка с запятой и перенос строки разделяют; повтор (без учёта регистра),
 *  слова языка запросов hh (OR, AND, NOT) и больше HH_KEYWORDS_MAX — не добавляются. */
export const hhAddKeywords = (list, text) => {
    const out = [...(list || [])];
    const seen = new Set(out.map((item) => String(item).toLowerCase()));
    String(text || '').split(/[\n,;]+/).forEach((raw) => {
        const word = raw.replace(/["«»()[\]{}!*]+/g, ' ').replace(/\s+/g, ' ').trim().slice(0, 60);
        const key = word.toLowerCase();
        if (!word || seen.has(key) || HH_OPERATOR_WORDS.has(key) || out.length >= HH_KEYWORDS_MAX) return;
        seen.add(key);
        out.push(word);
    });
    return out;
};

/** Тело правки поиска вакансии: {enabled, portrait, keywords}. */
export const hhSearchBody = ({ enabled, portrait, keywords }) => ({
    enabled: Boolean(enabled),
    portrait: String(portrait || '').trim(),
    keywords: hhAddKeywords([], (keywords || []).join('\n')),
});

/* ── Оценка рекрутера и дообучение балла (задача IC-5, 01.12.2026) ──
   «Подходит» / «Не подходит» с обязательной причиной (из списка или своими словами, «Другое» — только словами); по
   оценкам бот уточняет критерии отбора. Справочник причин и пороги приходят с сервера (feedback в обзоре «Базы hh»):
   его нет — сервер ещё прежний, и вкладка показывает прежнюю кнопку «Не подходит». */

/** Нужны ли к выбранным причинам свои слова: «Другое» и любая причина, которую руководитель отметил «только своими
 *  словами» в «Настройки → Причины» (requires_comment). */
export const hhRatingNeedsWords = (reasons = [], feedback = {}) => {
    const picked = new Set(reasons || []);
    const wordy = (feedback?.reasons || []).some((reason) => reason.requires_comment && picked.has(reason.code));
    return wordy || picked.has(feedback?.other || 'other');
};

/** Чего не хватает отметке «Не подходит»: '' — можно сохранять. */
export const hhRatingIssue = ({ reasons = [], comment = '' } = {}, feedback = {}) => {
    const words = String(comment || '').trim();
    const enough = words.length >= (feedback.comment_min || 5);
    if (hhRatingNeedsWords(reasons, feedback) && !enough) return 'Напишите причину своими словами';
    if (!(reasons || []).length && !enough) return 'Выберите причину или напишите её своими словами';
    return '';
};

/** Причины в окне «Не подходит»: включённые и не скрытые у вакансии, и те, что уже стоят у оценки (выключенную или
 *  скрытую можно снять). */
export const hhRatingChoices = (feedback, selected = []) => {
    const picked = new Set(selected || []);
    return (feedback?.reasons || []).filter((reason) => (reason.active !== false && !reason.hidden) || picked.has(reason.code));
};

/** feedback с причинами этой вакансии (владелец 03.12.2026: «каждой вакансии свои»): свои, общие (скрытые — hidden),
 *  «Другое»; у вакансии их нет (сервер прежний, поиск не настроен) — общий список. */
export const hhVacancyFeedback = (feedback, vacancy) => (
    feedback && Array.isArray(vacancy?.reasons) ? { ...feedback, reasons: vacancy.reasons } : feedback);

/** Причины вакансии для окна «Причины»: свои действующие (по порядку добавления) и общие (кроме выключенных в
 *  «Настройки → Причины»), у каждой — hidden (не показывается у этой вакансии). */
export const hhReasonGroups = (reasons) => {
    const list = reasons || [];
    return {
        own: list.filter((reason) => reason.own && reason.active !== false),
        common: list.filter((reason) => !reason.own && reason.active !== false),
    };
};

/** Тело оценки для сервера: {rating, reasons, comment}; у «Подходит» причин не бывает. */
export const hhRatingBody = (rating, reasons = [], comment = '') => ({
    rating: rating || null,
    reasons: rating === 'unfit' ? [...new Set(reasons || [])] : [],
    comment: String(comment || '').trim() || null,
});

/** Причины оценки словами в порядке справочника («Другое» — последним): «Опыт не по профилю, Ожидания по зарплате
 *  выше»; неизвестный код — пропускается. */
export const hhRatingReasons = (item, feedback) => {
    const picked = new Set(item?.rating_reasons || []);
    return (feedback?.reasons || []).filter((reason) => picked.has(reason.code)).map((reason) => reason.label).join(', ');
};

/** Подпись оценки: «Не подходит: Опыт не по профилю — Айсулу» / «Подходит — взят в работу». */
export const hhRatingLine = (item, feedback) => {
    if (!item?.rating) return '';
    if (item.rating === 'fit') {
        return ['Подходит', item.rating_source === 'take' ? 'взят в работу' : item.rating_by_name].filter(Boolean).join(' — ');
    }
    const reasons = hhRatingReasons(item, feedback);
    const head = reasons ? `Не подходит: ${reasons}` : (item.rating_source === 'legacy' || item.rating_source === 'quick'
        ? 'Не подходит, причина не указана' : 'Не подходит');
    return [head, item.rating_by_name].filter(Boolean).join(' — ');
};

/** Процент релевантности: «49%», «94,5%»; нет оценок — «—». */
export const hhPercent = (value) => {
    if (value == null || !Number.isFinite(Number(value))) return '—';
    const rounded = Math.round(Number(value) * 10) / 10;
    return `${String(rounded).replace('.', ',')}%`;
};

/** Цвет релевантности: цель достигнута — зелёный, ниже — янтарный (ждёт внимания), оценок нет — без цвета. */
export const hhRelevanceTone = (value, target = 95) => {
    if (value == null) return undefined;
    return Number(value) >= Number(target) ? 'green' : 'amber';
};

const MONTHS_SHORT = ['янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];

/** Ряд статистики для графика: подпись дня («26 ноя») или недели («с 24 ноя»), релевантность и сколько оценено. */
export const hhStatsChartRows = (series, step = 'day') => (series || []).map((bucket) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(bucket.day || ''));
    const label = match ? `${Number(match[3])} ${MONTHS_SHORT[Number(match[2]) - 1]}` : String(bucket.day || '');
    return {
        day: bucket.day, label: step === 'week' ? `с ${label}` : label, relevance: bucket.relevance ?? null,
        rated: bucket.rated || 0, fit: bucket.fit || 0, unfit: bucket.unfit ?? Math.max(0, (bucket.rated || 0) - (bucket.fit || 0)),
        selected: bucket.selected || 0,
    };
});

/** Что ждёт дообучение: «Бот начнёт уточнять отбор, когда наберётся 15 отметок (сейчас 4)» или ''. */
export const hhLearnWait = (stats) => {
    if (!stats || (stats.lessons || []).length || (stats.rated_total || 0) >= (stats.learn_min || 15)) return '';
    const need = stats.learn_min || 15;
    return `Бот начнёт уточнять отбор, когда наберётся ${need} ${plural(need, 'отметка', 'отметки', 'отметок')} `
        + `(сейчас ${stats.rated_total || 0})`;
};

/* ── Фильтры поиска как на hh и «Отсеяно» (владелец 02.12.2026) ──
   «В воронке найма в базе hh надо добавить возможность поиска по фильтрам как в их поиске… он все ещё выдает возраст выше
   чем указывали менеджеры… отсекал заведомо не подходящие карточки». Фильтры — коды hh (группы и подписи присылает
   сервер в screening обзора), плашки — как над выдачей hh: «Активно ищет работу», «Тип занятости 2», «До 500 000 ₸»,
   «От 16 до 26 лет 1», «Указан пол». */

const HH_FILTER_ORDER = ['job_search_status', 'employment_form', 'work_format', 'experience', 'salary', 'age', 'gender',
    'education_level'];
const HH_FILTER_GROUPS = ['job_search_status', 'employment_form', 'work_format', 'experience', 'education_level'];

const hhYearsAfter = (n) => (n % 10 === 1 && n % 100 !== 11 ? 'года' : 'лет');
const hhThousands = (n) => String(Math.round(Number(n))).replace(/\B(?=(\d{3})+(?!\d))/g, ' ');

/** Возраст фильтра словами, как на hh: «От 16 до 26 лет», «От 21 года», «До 26 лет»; пусто — ''. */
export const hhAgeRange = (rule) => {
    const from = rule?.from ?? null;
    const to = rule?.to ?? null;
    if (from != null && to != null) return `От ${from} до ${to} ${hhYearsAfter(Number(to))}`;
    if (from != null) return `От ${from} ${hhYearsAfter(Number(from))}`;
    if (to != null) return `До ${to} ${hhYearsAfter(Number(to))}`;
    return '';
};

/** Зарплата фильтра словами: «До 500 000 ₸», «От 200 000 ₸», «200 000 – 500 000 ₸»; пусто — ''. */
export const hhSalaryRange = (rule) => {
    const from = rule?.from ?? null;
    const to = rule?.to ?? null;
    if (from != null && to != null) return `${hhThousands(from)} – ${hhThousands(to)} ₸`;
    if (from != null) return `От ${hhThousands(from)} ₸`;
    if (to != null) return `До ${hhThousands(to)} ₸`;
    return '';
};

/** Фильтры вакансии плашками в порядке hh: [{key, text, count}] — одно значение группы — его подпись, несколько —
 *  название группы и сколько отмечено («Тип занятости» · 2); у возраста, зарплаты и пола count 1 — отмечено «только с
 *  указанным…» (как «От 16 до 26 лет 1» на hh). */
export const hhFilterChips = (filters, screening) => {
    if (!filters) return [];
    const chips = [];
    const groups = screening?.groups || [];
    HH_FILTER_ORDER.forEach((key) => {
        const rule = filters[key];
        if (!rule) return;
        if (key === 'age' || key === 'salary') {
            const range = key === 'age' ? hhAgeRange(rule) : hhSalaryRange(rule);
            if (range) chips.push({ key, text: range, count: rule.only_with ? 1 : 0 });
            else if (rule.only_with) chips.push({ key, text: key === 'age' ? 'Указан возраст' : 'Указана зарплата', count: 0 });
            return;
        }
        if (key === 'gender') {
            const label = (screening?.genders || []).find((item) => item.value === rule.value)?.label;
            if (label) chips.push({ key, text: label, count: rule.only_with ? 1 : 0 });
            else if (rule.only_with) chips.push({ key, text: 'Указан пол', count: 0 });
            return;
        }
        if (!Array.isArray(rule) || !rule.length) return;
        const group = groups.find((item) => item.key === key);
        if (rule.length === 1) {
            const option = (group?.options || []).find((item) => item.value === rule[0]);
            chips.push({ key, text: option?.label || group?.title || key, count: 0 });
        } else {
            chips.push({ key, text: group?.title || key, count: rule.length });
        }
    });
    return chips;
};

/** Фильтры без одной плашки (её сняли крестиком). */
export const hhWithoutFilter = (filters, key) => {
    const next = { ...(filters || {}) };
    delete next[key];
    return next;
};

/** Черновик окна «Фильтры» из сохранённых фильтров: группы — списки кодов, числа — строками полей ввода. */
export const hhFilterDraft = (filters) => {
    const draft = {};
    HH_FILTER_GROUPS.forEach((key) => { draft[key] = [...(filters?.[key] || [])]; });
    ['age', 'salary'].forEach((key) => {
        draft[`${key}From`] = filters?.[key]?.from != null ? String(filters[key].from) : '';
        draft[`${key}To`] = filters?.[key]?.to != null ? String(filters[key].to) : '';
        draft[`${key}Only`] = Boolean(filters?.[key]?.only_with);
    });
    draft.gender = filters?.gender?.value || '';
    draft.genderOnly = Boolean(filters?.gender?.only_with);
    return draft;
};

/** Тело сохранения фильтров: {filters, auto_screen}. Число из поля — без пробелов («500 000» → 500000); не число уходит
 *  как есть — сервер скажет, что не так. Пустые части не уходят. */
export const hhFiltersBody = (draft, autoScreen = true) => {
    const number = (value) => {
        const text = String(value ?? '').replace(/[\s ]+/g, '');
        if (!text) return null;
        return /^\d+$/.test(text) ? Number(text) : text;
    };
    const filters = {};
    HH_FILTER_GROUPS.forEach((key) => {
        if (draft?.[key]?.length) filters[key] = [...draft[key]];
    });
    ['age', 'salary'].forEach((key) => {
        const from = number(draft?.[`${key}From`]);
        const to = number(draft?.[`${key}To`]);
        const only = Boolean(draft?.[`${key}Only`]);
        if (from != null || to != null || only) filters[key] = { from, to, only_with: only };
    });
    if (draft?.gender || draft?.genderOnly) filters.gender = { value: draft.gender || null, only_with: Boolean(draft.genderOnly) };
    return { filters, auto_screen: Boolean(autoScreen) };
};

/** Всплывашка после сохранения фильтров — по ответу сервера (saved: {changed, restart}): «Фильтр снят — поиск на hh
 *  начнётся заново»; поиск вакансии выключен — без второй половины; фильтры те же (другой порядок отметок) —
 *  «Сохранено». Сервер без saved — как раньше: поиск начнётся заново. */
export const hhFiltersSavedText = (saved, text) => {
    if (saved && saved.changed === false) return 'Сохранено';
    if (saved && saved.restart === false) return text;
    return `${text} — поиск на hh начнётся заново`;
};

/** Почему кандидат в «Отсеяно» — причина бота с большой буквы: «Балл 12 — ниже порога 30»; не отсеян — ''. */
export const hhScreenLine = (item) => {
    if (!item?.screened) return '';
    const note = item.screen_note || '';
    return note ? note[0].toUpperCase() + note.slice(1) : 'Балл ниже порога';
};

/** Порог отсева в «Статистике»: что бот отсеивает сам и на каких оценках — или почему пока нет. Без фильтров поиска
 *  порога нет: в оценках смешаны отказы «по возрасту», и порог по ним прятал бы хороших. */
export const hhFloorLine = (screening) => {
    if (!screening) return '';
    if (!screening.auto) return 'Отсев по баллу выключен руководителем — бот никого не убирает из «Новых».';
    if (screening.has_filters === false) {
        return 'Бот отсеивает по баллу, только когда у вакансии стоят фильтры поиска: тогда он учится на оценках '
            + 'кандидатов, которые под них подходят.';
    }
    const calibration = screening.calibration || {};
    if (screening.floor) {
        const below = calibration.below || 0;
        const fit = calibration.fit || 0;
        return `Бот отсеивает сам кандидатов с баллом ниже ${screening.floor}: из ${below} `
            + `${plural(below, 'оценённого', 'оценённых', 'оценённых')} рекрутерами с таким баллом `
            + `${fit ? `подошли ${fit}` : 'не подошёл никто'}.`;
    }
    const probe = calibration.probe;
    const need = screening.min_below || 35;
    if (probe && probe.below) {
        return `Бот пока не отсеивает по баллу: ниже ${probe.step} оценено ${probe.below}, подошли ${probe.fit}. `
            + `Порог появится, когда ниже него наберётся хотя бы ${need} оценок и подходящих среди них почти не будет.`;
    }
    return `Бот пока не отсеивает по баллу: порог появится, когда наберётся хотя бы ${need} оценок с низким баллом.`;
};

/* Своя ссылка у каждого резюме «Базы hh» (владелец 26.11.2026: «чтобы у каждого резюме был свой айди в ссылке»):
   ?view=hiring&hh_resume=<номер> открывает вкладку «База hh» сразу с этим резюме. Метку ставит и снимает раздел
   (HiringView), уход в другой раздел снимает её App.jsx. Права проверяет сервер, как у любого резюме. */
export const HH_RESUME_PARAM = 'hh_resume';

/** Номер резюме из адреса (location.search) или null. */
export const hhResumeFromSearch = (search) => {
    try {
        const value = new URLSearchParams(search || '').get(HH_RESUME_PARAM);
        return value && /^\d{1,12}$/.test(value) && Number(value) > 0 ? Number(value) : null;
    } catch (error) {
        return null;
    }
};

/** Ссылка на резюме для коллеги: раздел и само резюме, без прочих меток адреса (открытой карточки, вкладки вики). */
export const hhResumeLink = (href, id) => {
    try {
        const url = new URL(href);
        url.search = '';
        url.hash = '';
        url.searchParams.set('view', 'hiring');
        url.searchParams.set(HH_RESUME_PARAM, String(id));
        return url.toString();
    } catch (error) {
        return '';
    }
};

const MONTHS = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа',
    'сентября', 'октября', 'ноября', 'декабря'];
const MONTHS_NOM = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь', 'Июль', 'Август',
    'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'];

const parts = (iso) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?/.exec(String(iso || ''));
    if (!match) return null;
    const [, year, month, day, hour, minute] = match;
    return { year: +year, month: +month, day: +day, hour: hour || '00', minute: minute || '00', hasTime: Boolean(hour) };
};

/** «30.10 14:00» (без времени — «30.10»). */
export const shortTime = (iso) => {
    const p = parts(iso);
    if (!p) return '';
    const date = `${String(p.day).padStart(2, '0')}.${String(p.month).padStart(2, '0')}`;
    return p.hasTime ? `${date} ${p.hour}:${p.minute}` : date;
};

/** Дата на карточке доски: в «Контактах» и «Откликах» — когда поступила, у взятых — когда взяли в работу (владелец
 *  26.11.2026: «дата обработки почему то ставится днем создания карточки»). Тот же день режет период доски; выбрано у дат
 *  «по отклику» (periodBy received, 07.12.2026) — и у взятых день отклика, по нему тогда режет период. */
export const boardCardDay = (card, periodBy = PERIOD_BY_TAKEN) => shortTime(
    POOL_STAGES.includes(card?.stage) || periodBy === PERIOD_BY_RECEIVED
        ? card?.received_at : (card?.taken_at || card?.received_at),
);

/** «30 октября, 14:00». */
export const longTime = (iso) => {
    const p = parts(iso);
    if (!p) return '';
    return `${p.day} ${MONTHS[p.month - 1]}${p.hasTime ? `, ${p.hour}:${p.minute}` : ''}`;
};

/** «30.10.2026». */
export const fullDate = (iso) => {
    const p = parts(iso);
    return p ? `${String(p.day).padStart(2, '0')}.${String(p.month).padStart(2, '0')}.${p.year}` : '';
};

/** «Октябрь 2026» по «2026-10». */
export const monthLabel = (month) => {
    const match = /^(\d{4})-(\d{2})/.exec(String(month || ''));
    return match ? `${MONTHS_NOM[+match[2] - 1]} ${match[1]}` : '';
};

/** «2026-10» текущего месяца браузера (месяц отчёта по умолчанию). */
export const currentMonth = () => {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
};

/** Сдвиг месяца: «2026-10», −1 → «2026-09». */
export const shiftMonth = (month, delta) => {
    const match = /^(\d{4})-(\d{2})/.exec(String(month || ''));
    if (!match) return currentMonth();
    const total = +match[1] * 12 + (+match[2] - 1) + delta;
    return `${Math.floor(total / 12)}-${String((total % 12) + 1).padStart(2, '0')}`;
};

/** Сегодня «2026-10-30» (локальная дата браузера). */
export const todayIso = () => {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}-${String(now.getDate()).padStart(2, '0')}`;
};

/** Дата ISO + дни → ISO (без поясов браузера). */
export const addDays = (iso, days) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ''));
    if (!match) return '';
    const moment = new Date(Date.UTC(+match[1], +match[2] - 1, +match[3] + days));
    return moment.toISOString().slice(0, 10);
};

/** Дата и время из полей формы → «2026-10-30T14:00». */
export const joinDateTime = (date, time) => (date ? `${date}T${time || '00:00'}` : '');

/** Разобрать «2026-10-30T14:00:00» на поля формы. */
export const splitDateTime = (iso) => {
    const p = parts(iso);
    if (!p) return { date: '', time: '' };
    return { date: `${p.year}-${String(p.month).padStart(2, '0')}-${String(p.day).padStart(2, '0')}`, time: `${p.hour}:${p.minute}` };
};

/** Сколько дней прошло от момента до сегодня (по датам, без часов): «3 дн». */
export const daysSince = (iso, today = todayIso()) => {
    const a = parts(iso);
    const b = parts(today);
    if (!a || !b) return null;
    return Math.round((Date.UTC(b.year, b.month - 1, b.day) - Date.UTC(a.year, a.month - 1, a.day)) / 86400000);
};

const WEEKDAYS = ['Вс', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб'];

/** Шапка дня в колонке доски: «Сегодня, 24 ноября», «Завтра, 25 ноября», «Вчера, 23 ноября», «Чт, 26 ноября»; другой
 *  год — с годом. today — день сервера (Алматы): по нему же сервер расставил дни. */
export const dayLabel = (day, today = todayIso()) => {
    const p = parts(day);
    if (!p) return 'Без даты';
    const date = `${p.day} ${MONTHS[p.month - 1]}`;
    const since = daysSince(day, today);
    const ahead = since === null ? null : -since;
    if (ahead === 0) return `Сегодня, ${date}`;
    if (ahead === 1) return `Завтра, ${date}`;
    if (ahead === -1) return `Вчера, ${date}`;
    const year = parts(today)?.year === p.year ? '' : ` ${p.year}`;
    return `${WEEKDAYS[new Date(Date.UTC(p.year, p.month - 1, p.day)).getUTCDay()]}, ${date}${year}`;
};

/** День уже прошёл — сервер ставит такие дни вниз колонки. */
export const isPastDay = (day, today = todayIso()) => DAY_RE.test(String(day || '').slice(0, 10))
    && String(day).slice(0, 10) < String(today).slice(0, 10);

/** Время визита в офис «14:00» — на карточке внутри дня (сам день — в шапке группы). */
export const visitTime = (card) => {
    const p = parts(card?.office_visit_at);
    return p?.hasTime ? `${p.hour}:${p.minute}` : '';
};

/** Встреча карточки на доске внутри её дня: «визит 14:00» в офисе, «онлайн 15:00» у собеседования онлайн; иначе ''. */
export const meetingLine = (card) => {
    if (card?.stage === 'invited_office') return visitTime(card) ? `визит ${visitTime(card)}` : '';
    if (card?.stage !== 'online_interview') return '';
    const p = parts(card?.online_at);
    return p?.hasTime ? `онлайн ${p.hour}:${p.minute}` : '';
};

/** Дата обучения кандидата: своя, если обучение переносили (training_date), иначе старт группы. */
export const trainingDay = (card) => String(card?.training_date || card?.group_start_date || '').slice(0, 10);

/*
 * Перенос даты приглашения (владелец 24.11.2026: «в колонках Приглашен в офис и Приглашен в обучение возможность менять
 * дату приглашения с указанием причины в категориях — форс-мажор, поменялись планы, учёба, другое с комментом»).
 * Причины — из меты раздела (rules.RESCHEDULE_REASONS), у «Другое» нужен комментарий. Переносить можно закреплённому
 * рекрутеру и руководителю, пока карточка в одной из двух колонок и не закрыта.
 */
export const canReschedule = (card, ownerOrLead) => Boolean(card && ownerOrLead && !card.is_closed && DATED_STAGES.includes(card.stage)
    // Собеседование уже состоялось («Пришел», итог собеседования онлайн) — переносить нечего; дату обучения переносят.
    && (card.stage === 'invited_training' || !card.interview_at));

/* Что переносят у карточки: визит в офис и собеседование онлайн — дата со временем, обучение — дата. Собеседованию
   онлайн время назначают и после приглашения (схема 04.12.2026: «время будет указано позднее») — это ещё не перенос,
   причина не нужна (first). */
export const rescheduleKind = (card) => {
    const stage = card?.stage;
    if (stage === 'invited_office') return { stage, timed: true, first: false, current: String(card.office_visit_at || '') };
    if (stage === 'online_interview') return { stage, timed: true, first: !card.online_at, current: String(card.online_at || '') };
    // group — нынешняя группа кандидата: обучение переносят и в другую группу.
    return { stage: 'invited_training', timed: false, first: false, current: trainingDay(card), group: String(card?.group_id || '') };
};

/** Сервер переносит обучение и в другую группу (владелец 05.12.2026): без этой отметки окно переносит только дату. */
export const rescheduleGroupReady = (boot) => Boolean(boot?.meta?.reschedule_group);

/** Подпись действия переноса на карточке и в окне: «Перенести визит», «Назначить время», «Перенести собеседование»… */
export const rescheduleLabel = (card) => {
    const kind = rescheduleKind(card);
    if (kind.stage === 'invited_office') return 'Перенести визит';
    if (kind.stage === 'online_interview') return kind.first ? 'Назначить время' : 'Перенести собеседование';
    return 'Перенести обучение';
};

/** Что не так с формой переноса — строкой для тоста; всё в порядке — ''. kind — rescheduleKind(card); прежний вызов с
 *  office (true — визит, false — обучение) и current работает как раньше. */
export const rescheduleProblem = (form, kind, reasons = [], current = '') => {
    const what = typeof kind === 'object' && kind ? kind : { stage: kind ? 'invited_office' : 'invited_training', timed: Boolean(kind), first: false, current };
    if (!form?.date) {
        return { invited_office: 'Укажите новую дату и время визита', online_interview: 'Укажите дату и время собеседования онлайн' }[what.stage]
            || 'Укажите новую дату обучения';
    }
    if (!what.first) {
        if (!form.reason) return 'Укажите причину переноса';
        if ((reasons || []).find((reason) => reason.code === form.reason)?.needs_comment && !String(form.comment || '').trim()) {
            return 'Для «Другое» нужен комментарий';
        }
    }
    const chosen = what.timed ? joinDateTime(form.date, form.time) : form.date;
    // Обучение в другую группу — перенос и в тот же день (с 11:00 на 15:00): сверяется пара «группа и дата».
    const withGroup = what.stage === 'invited_training' && Boolean(form.group_id);
    if (withGroup && what.group && String(form.group_id) !== String(what.group)) return '';
    if (what.current && chosen === String(what.current).slice(0, chosen.length)) {
        return withGroup ? 'Это та же группа и дата — выберите другую' : 'Это та же дата — выберите новую';
    }
    return '';
};

/** Тело POST /cards/<id>/reschedule: визиту и собеседованию онлайн — дата со временем, обучению — дата (и группа, если
 *  её выбирали); назначению времени (first) причина не нужна. */
export const rescheduleBody = (form, kind) => {
    const what = typeof kind === 'object' && kind ? kind : { timed: Boolean(kind), first: false };
    const body = {
        when: what.timed ? joinDateTime(form.date, form.time) : form.date,
        reason: what.first ? null : form.reason,
        comment: String(form.comment || '').trim() || null,
    };
    if (what.stage === 'invited_training' && form.group_id) body.group_id = Number(form.group_id);
    return body;
};

/*
 * Выбор группы на обучение — при приглашении и при переносе (владелец 05.12.2026: «открыть доступные группы и
 * самостоятельно выбрать нужную дату, время и направление»). Группы — по дням старта: предстоящие дни по порядку, внутри
 * дня — по времени из названия («ОАК 11:00» раньше «ОАК 15:00»), начавшиеся — последней секцией «Уже идут». Направление
 * — вакансия группы, без неё — отдел.
 */
export const groupDirection = (group) => String(group?.vacancy_name || group?.department_name || '');

/** Время из названия группы — «ОАК 15:00» → «15:00»; времени нет — ''. Только с двоеточием: «Группа 18.11» — это дата. */
export const groupTimeInName = (name) => {
    const match = /(?:^|\D)([01]?\d|2[0-3]):([0-5]\d)(?!\d)/.exec(String(name || ''));
    return match ? `${match[1].padStart(2, '0')}:${match[2]}` : '';
};

const byGroupTime = (a, b) => (groupTimeInName(a?.name) || '99:99').localeCompare(groupTimeInName(b?.name) || '99:99')
    || String(a?.name || '').localeCompare(String(b?.name || ''), 'ru') || Number(a?.id) - Number(b?.id);

/** Секции списка групп: [{ key, title, started, groups }] — дни старта от сегодняшнего, затем «Уже идут». */
export const groupPickSections = (groups, today = todayIso()) => {
    const days = new Map();
    const started = [];
    (groups || []).forEach((group) => {
        const day = String(group?.start_date || '').slice(0, 10);
        if (DAY_RE.test(day) && day < String(today).slice(0, 10)) {
            started.push(group);
            return;
        }
        const key = DAY_RE.test(day) ? day : 'none';
        days.set(key, [...(days.get(key) || []), group]);
    });
    const sections = [...days.entries()]
        .sort(([a], [b]) => (a === 'none') - (b === 'none') || a.localeCompare(b))
        .map(([key, items]) => ({ key, title: key === 'none' ? 'Без даты' : dayLabel(key, today), started: false, groups: [...items].sort(byGroupTime) }));
    if (started.length) {
        sections.push({ key: 'started', title: 'Уже идут', started: true,
            groups: [...started].sort((a, b) => String(b.start_date).localeCompare(String(a.start_date)) || byGroupTime(a, b)) });
    }
    return sections;
};

/** Группа другого направления, чем вакансия кандидата: в списке это видно сразу — перенос «не туда» заметен. */
export const otherDirection = (group, card) => Boolean(card?.vacancy_id && group?.vacancy_id
    && String(group.vacancy_id) !== String(card.vacancy_id));

/* Системные строки ленты со своим названием (остальные подписаны «Система»). */
export const SYSTEM_TOUCH_LABELS = {
    rescheduled: 'Перенос даты',
    // Стажёрская учётка карточки: создана, вход закрыт или открыт снова, новый пароль, переведена в операторскую.
    account: 'Учётка',
    // Цепочка кнопок (схема владельца 04.12.2026): отметки статуса связи, «Пришел», итог, «Не пришел»; «Думает» после
    // собеседования (07.12.2026). mark_thinking — «Думает» в работе, как его отмечали 05–07.12.2026.
    mark_dial: 'Статус связи', mark_whatsapp: 'Статус связи', mark_no_answer: 'Статус связи', mark_thinking: 'Статус связи',
    came: 'Собеседование', came_undone: 'Собеседование', no_show: 'Собеседование', interview_result: 'Итог',
    thinking: 'Решение', thinking_undone: 'Решение',
    // Перевод в другую группу из журнала (07.12.2026); ФИО стажёра поменяли отдельно — и тренер (07.12.2026).
    group_moved: 'Группа', renamed: 'ФИО',
    // Вакансию стажёра поменяли — и тренер (17.12.2026).
    vacancy_changed: 'Вакансия',
    // Отметка аттестации в журнале группы (10.12.2026).
    attestation: 'Аттестация',
};

/*
 * Цепочка кнопок карточки (схема владельца 04.12.2026: «в карточках построить правильную последовательность нажиманий
 * кнопок»). Сервер с цепочкой говорит о ней отметкой в мете раздела (flow ≥ 2): портал выходит раньше сервера, и без
 * отметки карточка рисует прежние кнопки.
 *
 * cardFlow — что сейчас делать с кандидатом: вид шага (step), кнопки в порядке схемы (actions) и можно ли оформить
 * отказ или отсев (closing). Кнопка: { key, label, primary? } и одно из — status (статус связи: PUT /substage),
 * move (переход: окно с его полями), act (действие карточки: came, no_show, result, reschedule, undo_came, thinking,
 * undo_thinking, attested, undo_attested). can(target) — вправе ли человек на переход (права считает карточка по ролям),
 * ownerOrLead — закреплённый рекрутер или руководитель: статус связи, «Пришел», итог, «Думает» и перенос — его. thinking —
 * сервер знает «Думает» после собеседования (thinkingAfterInterview). attest — обучение заканчивает «Сдал аттестацию»: true
 * — человек вправе её отметить, false — нет, null — сервер ещё прежний, и тренер сам переводит на линию.
 */
export const FLOW_VERSION = 4;
// С какой версии сервер ведёт шаг: 2 — сама цепочка кнопок, 3 — ФИО и дата рождения стажёра в окне перевода на обучение,
// 4 — «Сдал аттестацию» вместо «Вышел на линию»: на линию без операторского аккаунта не выходят (владелец 17.12.2026).
const FLOW_CHAIN = 2;
const FLOW_TRAINEE = 3;
const FLOW_ATTESTATION = 4;
export const flowReady = (boot) => Number(boot?.meta?.flow) >= FLOW_CHAIN;
export const traineeStepReady = (boot) => Number(boot?.meta?.flow) >= FLOW_TRAINEE;
export const attestationStepReady = (boot) => Number(boot?.meta?.flow) >= FLOW_ATTESTATION;
// Связь с кандидатом есть — из «В работе» можно приглашать. «Думает» здесь — отметка «В работе», поставленная 05–07.12.2026:
// кандидат тогда ответил; новой такой отметки нет — «Думает» ставят после собеседования.
export const CONTACT_SUBSTAGES = ['dial', 'whatsapp', 'thinking'];
// «Думает» здесь — только пока сервер прежний и держит его статусом связи (meta.substages.in_work): портал выходит раньше
// сервера, и без этого до выкладки сервера кнопки «Думает» не было бы нигде. Сервер с «Думает» после собеседования
// (07.12.2026) его «В работе» не называет — кнопка уходит сама.
export const CONTACT_STATUSES = [
    { value: 'dial', label: 'Дозвон' },
    { value: 'whatsapp', label: 'Переписка в WhatsApp' },
    { value: 'thinking', label: 'Думает' },
    { value: 'no_answer', label: 'Недозвон / не ответил' },
];

/** Кнопки статуса связи, которые знает сервер (meta.substages.in_work). Без меты — прежние три. */
export const contactStatuses = (meta) => {
    const known = meta?.substages?.in_work;
    const codes = Array.isArray(known) ? known.map((item) => item?.code) : ['dial', 'whatsapp', 'no_answer'];
    return CONTACT_STATUSES.filter((status) => codes.includes(status.value));
};

/** «Думает» после собеседования (владелец 07.12.2026: «Кнопку думает нужно поставить после собеседования, потому что
 *  оператор обдумывает решение после собеса») — кнопка есть, когда её знает сервер: «Думает» среди подстатусов
 *  «Приглашен в офис». Портал выходит раньше сервера, и прежний сервер такую отметку не принял бы. */
export const thinkingAfterInterview = (meta) => {
    const known = meta?.substages?.invited_office;
    return Array.isArray(known) && known.some((item) => item?.code === 'thinking');
};
// Собеседование состоялось: в офисе — «Пришел», онлайн — «Проведено»; снятый «Думает» возвращает сюда же.
export const HELD_SUBSTAGES = { invited_office: 'came', online_interview: 'done' };

export const cardFlow = (card, { ownerOrLead = false, can = () => false, statuses = CONTACT_STATUSES, thinking = false, attest = null } = {}) => {
    const empty = { step: null, actions: [], closing: null };
    if (!card || card.is_closed && !can('in_work')) return empty;
    const stage = card.stage;
    const closingOf = (target) => (can(target) ? target : null);
    const moves = (...targets) => targets.filter((target) => can(target))
        .map((target) => ({ key: target, move: target, label: FLOW_MOVE_LABELS[target] || STAGE_LABELS[target] }));
    if (card.is_closed) {
        return { step: 'closed', actions: [{ key: 'in_work', move: 'in_work', label: 'Вернуть в работу' }], closing: null };
    }
    if (stage === 'in_work') {
        const contact = CONTACT_SUBSTAGES.includes(card.substage);
        return {
            step: ownerOrLead ? (contact ? 'contact' : card.substage === 'no_answer' ? 'no_answer' : 'status') : null,
            statuses: ownerOrLead ? statuses : [],
            // Два пути схемы равноправны — обе кнопки одного веса.
            actions: contact ? moves('invited_office', 'online_interview').map((action) => ({ ...action, primary: true })) : [],
            closing: closingOf('refused'),
        };
    }
    if (stage === 'invited_office' || stage === 'online_interview') {
        const office = stage === 'invited_office';
        const thinks = card.substage === 'thinking';
        const held = office ? card.substage === 'came' || thinks : Boolean(card.interview_at);
        const result = String(card.interview_result || '').trim();
        const closing = closingOf('refused');
        if (held && result) {
            // «Думает» (владелец 07.12.2026) — после итога: кандидат прошёл собеседование и ещё не решил. Решил — «Пригласить
            // на обучение» или «Отказ»; отмеченный по ошибке «Думает» снимается тихой кнопкой.
            const decision = !ownerOrLead || !thinking ? []
                : thinks ? [{ key: 'undo_thinking', act: 'undo_thinking', label: 'Снять «Думает»', quiet: true }]
                    : [{ key: 'thinking', act: 'thinking', label: 'Думает',
                         hint: 'Кандидат прошёл собеседование и ещё не решил. Отметка видна на доске и в «Отчётах»' }];
            return { step: 'result', actions: [...moves('invited_training').map((action) => ({ ...action, primary: true })), ...decision],
                     closing, editable: ownerOrLead };
        }
        if (office && held) {
            return { step: 'write_result', actions: ownerOrLead ? [{ key: 'undo_came', act: 'undo_came', label: 'Снять «Пришел»', quiet: true }] : [],
                     closing, editable: ownerOrLead };
        }
        if (!ownerOrLead) return { step: 'waiting', actions: [], closing };
        return {
            step: 'waiting',
            actions: office ? [
                { key: 'came', act: 'came', label: 'Пришел', primary: true },
                { key: 'reschedule', act: 'reschedule', label: 'Перенести визит' },
                ...(can('no_response') ? [{ key: 'no_show', act: 'no_show', label: 'Не пришел' }] : []),
            ] : card.online_at ? [
                { key: 'result', act: 'result', label: 'Написать итог', primary: true },
                { key: 'reschedule', act: 'reschedule', label: rescheduleLabel(card) },
            ] : [
                // Время ещё не назначили: сначала оно, итог — когда собеседование пройдёт.
                { key: 'reschedule', act: 'reschedule', label: rescheduleLabel(card), primary: true },
                { key: 'result', act: 'result', label: 'Написать итог' },
            ],
            closing,
        };
    }
    if (stage === 'invited_training') {
        return {
            step: 'training',
            actions: [...moves('on_training').map((action) => ({ ...action, primary: true })),
                ...(ownerOrLead ? [{ key: 'reschedule', act: 'reschedule', label: 'Перенести обучение' }] : [])],
            closing: closingOf('refused'),
        };
    }
    if (stage === 'on_training') {
        // «Вышел на линию» — только с операторским аккаунтом: его оформляет супервайзер, и этап ставится сам. Кнопка есть,
        // когда аккаунт человеку уже завели отдельно (сервер называет этап среди целей карточки).
        const line = moves('on_line').map((action) => ({ ...action, primary: true }));
        const passed = card.attestation === 'passed';
        const mark = !attest ? [] : passed
            ? [{ key: 'undo_attested', act: 'undo_attested', label: 'Снять «Сдал аттестацию»', quiet: true }]
            : [{ key: 'attested', act: 'attested', label: 'Сдал аттестацию', primary: line.length === 0 }];
        return { step: attest !== null && passed ? 'attested' : 'on_training', actions: [...line, ...mark], closing: closingOf('dropped') };
    }
    if (stage === 'on_line') return { step: 'on_line', actions: [], closing: closingOf('dropped') };
    if (stage === ARCHIVE_STAGE) return { step: 'no_response', actions: moves('in_work'), closing: closingOf('refused') };
    return empty;
};

/* Подписи кнопок-переходов цепочки — действием, а не названием колонки. */
export const FLOW_MOVE_LABELS = {
    invited_office: 'Пригласить в офис', online_interview: 'Собеседование онлайн', invited_training: 'Пригласить на обучение',
    on_training: 'Вышел на обучение', on_line: 'Вышел на линию', in_work: 'Снова в работу',
};

/** Строка о состоянии над кнопками шага: что с кандидатом сейчас. Пустая — кнопки говорят сами. */
export const flowHeadline = (card, flow, { noResponseHours = 48 } = {}) => {
    switch (flow?.step) {
        case 'status': return 'Дальше — после дозвона или переписки';
        case 'no_answer': return `Ждём ответа. Через ${hoursText(noResponseHours)} без него — в «Не отвечает звонок/чат»`;
        case 'waiting':
            if (card.stage === 'invited_office') {
                return card.office_visit_at ? `Визит в офис — ${longTime(card.office_visit_at)}` : 'Визит в офис — дата не указана';
            }
            return card.online_at ? `Собеседование онлайн — ${longTime(card.online_at)}` : 'Время собеседования онлайн ещё не назначено';
        case 'write_result': return 'Кандидат пришёл — запишите итог собеседования';
        case 'result':
            return `${card.stage === 'invited_office' ? 'Итог собеседования' : 'Итог собеседования онлайн'}${
                card.substage === 'thinking' ? ' · кандидат думает' : ''}`;
        case 'training': {
            const day = trainingDay(card);
            return [day ? `Обучение с ${longTime(day)}` : 'Обучение', card.group_name].filter(Boolean).join(' · ');
        }
        case 'on_training':
            return [card.training_started_at ? `На обучении с ${longTime(card.training_started_at)}` : 'На обучении',
                card.has_operator && 'операторский аккаунт уже есть'].filter(Boolean).join(' · ');
        case 'attested': {
            const day = card.attestation_at ? ` ${longTime(String(card.attestation_at).slice(0, 10))}` : '';
            return `Сдал аттестацию${day} · ${card.has_operator ? 'операторский аккаунт уже есть' : 'аккаунт оформит супервайзер'}`;
        }
        case 'on_line': return card.line_started_at ? `На линии с ${longTime(card.line_started_at)}` : 'На линии';
        case 'no_response': return 'Вернётся в работу, когда кандидат выйдет на связь';
        default: return '';
    }
};

/*
 * Стажёр: ФИО и дата рождения при переводе на обучение (владелец 04.12.2026: «в момент перевода карточки сразу указать
 * ФИО стажера и дату рождения только после чего выбирается группа»). Правила — те же, что на сервере (hiring/rules.py:
 * trainee_name, birth_date_problem); тест сверяет границы возраста.
 */
export const TRAINEE_AGE_MIN = 14;
export const TRAINEE_AGE_MAX = 80;

/** ФИО стажёра: пробелы схлопнуты, нужны хотя бы фамилия и имя (два слова с буквами). Не годится — ''. */
export const traineeName = (value) => {
    const name = String(value || '').split(/\s+/).filter(Boolean).join(' ').slice(0, 200);
    return name.split(' ').filter((word) => /\p{L}/u.test(word)).length >= 2 ? name : '';
};

/** Дата рождения, как её печатают: цифры сами встают в ДД.ММ.ГГГГ. */
export const maskBirthDate = (text) => {
    const digits = String(text || '').replace(/\D/g, '').slice(0, 8);
    return [digits.slice(0, 2), digits.slice(2, 4), digits.slice(4, 8)].filter(Boolean).join('.');
};

/** «ДД.ММ.ГГГГ» → «ГГГГ-ММ-ДД»; набрана не до конца или такой даты нет — ''. */
export const birthDateIso = (text) => {
    const match = /^(\d{2})\.(\d{2})\.(\d{4})$/.exec(String(text || '').trim());
    if (!match) return '';
    const [, day, month, year] = match;
    const moment = new Date(Date.UTC(+year, +month - 1, +day));
    const real = moment.getUTCFullYear() === +year && moment.getUTCMonth() === +month - 1 && moment.getUTCDate() === +day;
    return real ? `${year}-${month}-${day}` : '';
};

/** Полных лет на день (обе даты — ISO); не даты — null. */
export const ageOn = (birthIso, dayIso) => {
    const birth = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(birthIso || ''));
    const day = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(dayIso || ''));
    if (!birth || !day) return null;
    const before = +day[2] < +birth[2] || (+day[2] === +birth[2] && +day[3] < +birth[3]);
    return +day[1] - +birth[1] - (before ? 1 : 0);
};

/** «25 лет», «21 год», «33 года». */
export const ageText = (birthIso, dayIso = todayIso()) => {
    const age = ageOn(birthIso, dayIso);
    return age === null ? '' : `${age} ${plural(age, 'год', 'года', 'лет')}`;
};

/** Что не так с набранной датой рождения. Пока её печатают (не все цифры) — ничего: поле не ругается раньше времени. */
export const birthDateProblem = (text, dayIso = todayIso()) => {
    if (String(text || '').replace(/\D/g, '').length < 8) return '';
    const iso = birthDateIso(text);
    if (!iso) return 'Такой даты нет';
    const age = ageOn(iso, dayIso);
    return age < TRAINEE_AGE_MIN || age > TRAINEE_AGE_MAX
        ? `Проверьте год: стажёру должно быть от ${TRAINEE_AGE_MIN} до ${TRAINEE_AGE_MAX} лет` : '';
};

/** Чего не хватает в ФИО и дате рождения стажёра перед выбором группы — текстом для человека; всё есть — ''.
 *  birthOptional — дата рождения необязательна (владелец 07.12.2026, сервер говорит об этом отметкой в мете): пустое поле
 *  годится, набранное не до конца или неверное — нет. */
export const traineeProblem = ({ full_name: fullName, birth } = {}, dayIso = todayIso(), { birthOptional = false } = {}) => {
    if (!traineeName(fullName)) return 'Укажите ФИО стажёра: фамилию и имя';
    const digits = String(birth || '').replace(/\D/g, '').length;
    if (birthOptional && digits === 0) return '';
    if (digits < 8) return birthOptional ? 'Дата рождения набрана не до конца — допечатайте её или сотрите' : 'Укажите дату рождения стажёра';
    return birthDateProblem(birth, dayIso);
};

/** Сервер пропускает перевод на обучение без даты рождения (владелец 07.12.2026: «Указание день рождения при переводе на
 *  обучение нужно убрать или сделать не обязательной»). Портал выходит раньше сервера: без отметки дата обязательна. */
export const birthDateOptional = (boot) => Boolean(boot?.meta?.birth_date_optional);

/*
 * Журнал группы (владелец 04.12.2026: «тренер своей группе отмечает дни обучения (каждой группе) и когда эти стажеры
 * приходят он должен у себя отмечать присутсвие»). Сервер с журналом говорит о нём отметкой в мете раздела (journal):
 * без неё нажатие на группу открывает её настройки, как раньше. Журнал — { today, days: [{ day, start }], rows:
 * [{ card_id, full_name, stage, markable, marks: { 'ГГГГ-ММ-ДД': true | false } }] }; отметка дня у стажёра:
 * true — был, false — не был, нет ключа — не отмечено.
 */
export const journalReady = (boot) => Boolean(boot?.meta?.journal);

export const markLabel = (mark) => (mark === true ? 'Был' : mark === false ? 'Не был' : 'Не отмечено');
/** Отметка дня из строки журнала: true / false / null. */
export const markOf = (row, day) => {
    const value = row?.marks ? row.marks[day] : undefined;
    return value === true || value === false ? value : null;
};

const JOURNAL_WEEKDAYS = ['вс', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб'];
/** Подпись дня на полосе дней: { weekday: 'пн', date: '07.12' }. */
export const journalDayHead = (iso) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ''));
    if (!match) return { weekday: '', date: '' };
    return { weekday: JOURNAL_WEEKDAYS[new Date(Date.UTC(+match[1], +match[2] - 1, +match[3])).getUTCDay()], date: `${match[3]}.${match[2]}` };
};

/** День, с которого открывается журнал: сегодня, если это день обучения; иначе последний прошедший; иначе первый. */
export const journalDefaultDay = (days, today) => {
    const list = (days || []).map((item) => String(item?.day || '')).filter(Boolean).sort();
    if (!list.length) return '';
    if (list.includes(String(today))) return String(today);
    const past = list.filter((day) => day < String(today));
    return past.length ? past[past.length - 1] : list[0];
};

/** Ставится ли отметка: стажёр ещё в группе, день — сегодня или прошедший. */
/** Ставится ли отметка: стажёр ещё в группе, день — сегодня или прошедший. День раньше старта группы (start) есть в журнале
 *  только из-за чьих-то отметок — стажёра перевели из другой группы, старт сдвинули позже: в нём меняют лишь уже стоящие
 *  отметки (сервер — rules.day_open_for). */
export const cellMarkable = (row, day, today, start = '') => Boolean(row?.markable) && Boolean(day) && String(day) <= String(today)
    && (!start || String(day) >= String(start) || markOf(row, day) !== null);

/** Итог дня: сколько были, не были и скольким стажёрам группы день ещё не отмечен. */
export const journalDayCounts = (rows, day, start = '') => {
    const counts = { present: 0, absent: 0, unmarked: 0 };
    // До старта группы неотмеченных нет: тогда учились только переведённые, и их отметки уже стоят.
    const open = !start || String(day) >= String(start);
    (rows || []).forEach((row) => {
        const mark = markOf(row, day);
        if (mark === true) counts.present += 1;
        else if (mark === false) counts.absent += 1;
        else if (row?.markable && open) counts.unmarked += 1;
    });
    return counts;
};

/** Строка итога дня: «был 5 · не был 1 · не отмечено 2» — без нулевых частей; день ещё не наступил — так и сказано. */
export const journalDayLine = (rows, day, today, start = '') => {
    if (!day) return '';
    if (String(day) > String(today)) return 'День ещё не наступил';
    const counts = journalDayCounts(rows, day, start);
    const parts = [counts.present && `был ${counts.present}`, counts.absent && `не был ${counts.absent}`,
        counts.unmarked && `не отмечено ${counts.unmarked}`].filter(Boolean);
    return parts.join(' · ');
};

/** «3 из 4» — в скольких отмеченных днях стажёр был; отметок нет — ''. */
export const attendanceLine = (marks) => {
    const values = Object.values(marks || {}).filter((value) => value === true || value === false);
    return values.length ? `${values.filter(Boolean).length} из ${values.length}` : '';
};

/** Подпись под ФИО в журнале — только у тех, кто уже не учится здесь: перенесён в другую группу, вышел на линию или
 *  выбыл; у того, кто учится, — если его учётку удалили (10.12.2026): без неё стажёр в портал не войдёт. */
export const journalRowNote = (row) => {
    if (!row) return '';
    // Перенос в другую группу (владелец 05.12.2026): строка остаётся в журнале прежней группы ради её отметок.
    if (row.moved_to) return `перенос в «${row.moved_to}»`;
    if (row.stage === 'refused') return 'отказ';
    if (row.stage === 'dropped') return 'отсев';
    if (row.stage === 'on_line' || row.stage === 'hired') return 'на линии';
    if (row.account === 'closed') return 'учётка удалена';
    return '';
};

/*
 * Аттестация стажёра в журнале группы (владелец 10.12.2026: «Надо добавить возможность отметить сдал не сдал (с
 * возможностью в дальнейшем поменять)»). Сервер, который её ведёт, говорит об этом отметкой journal.attestation; строка
 * несёт attestation ('passed' / 'failed' / null) и attestable — отметку можно ставить (стажёр этой группы вышел на
 * обучение). Нажатие на выбранную отметку её снимает — как у «Был / Не был».
 */
export const ATTESTATION_LABELS = { passed: 'Сдал', failed: 'Не сдал' };
export const journalAttestationReady = (journal) => Boolean(journal?.attestation);
export const attestationOf = (row) => (row?.attestation === 'passed' || row?.attestation === 'failed' ? row.attestation : null);
export const attestationLabel = (value) => ATTESTATION_LABELS[value] || 'Не отмечено';

/** Итог аттестации группы: «сдали 5 · не сдали 1 · не отмечено 2» — без нулевых частей; считаются только те, кому отметку
 *  ставят (attestable) или она уже стоит. Отмечать некого — ''. */
export const attestationCounts = (rows) => {
    const counts = { passed: 0, failed: 0, unmarked: 0 };
    (rows || []).forEach((row) => {
        const value = attestationOf(row);
        if (value) counts[value] += 1;
        else if (row?.attestable) counts.unmarked += 1;
    });
    return counts;
};
export const attestationLine = (rows) => {
    const counts = attestationCounts(rows);
    return [counts.passed && `сдали ${counts.passed}`, counts.failed && `не сдали ${counts.failed}`,
        counts.unmarked && `не отмечено ${counts.unmarked}`].filter(Boolean).join(' · ');
};

/** Журнал после отметки аттестации, пока сервер не ответил: та же строка с новой отметкой (null — снята). */
export const withAttestation = (journal, cardId, value) => (journal ? {
    ...journal,
    rows: (journal.rows || []).map((row) => (Number(row.card_id) === Number(cardId)
        ? { ...row, attestation: value === 'passed' || value === 'failed' ? value : null } : row)),
} : journal);

/*
 * «Удалить учётку» стажёра (владелец 10.12.2026: «у тренера должна быть возможность в любой момент удалить аккаунт стажера
 * деактивировав его (обязательно с подтверждением с ожиданием 5 сек)»). В журнале — у строки со стажёрской учёткой
 * (account === 'trainee'), если сервер это умеет (journal.account_delete); в карточке — по account.can_delete. Кнопка
 * подтверждения оживает через ACCOUNT_DELETE_HOLD секунд.
 */
export const ACCOUNT_DELETE_HOLD = 5;
export const canDeleteAccountRow = (row, journal) => Boolean(journal?.account_delete) && row?.account === 'trainee' && !row?.moved_to;

/** Сколько целых секунд ещё ждать кнопку подтверждения: окно открыли в openedAt (мс), ждать seconds. */
export const holdLeft = (openedAt, seconds, now) => {
    const total = Number(seconds) || 0;
    if (total <= 0 || openedAt === null || openedAt === undefined || !Number.isFinite(Number(openedAt))
        || !Number.isFinite(Number(now))) return 0;
    return Math.min(total, Math.max(0, Math.ceil(total - (Number(now) - Number(openedAt)) / 1000)));
};

/*
 * Поиск в журнале группы (владелец 07.12.2026: «у тренера когда он отмечает своих стажеров кто пришел и не пришел на
 * обучение, надо добавить возможность Поиска в плашке отметок по номеру телефона, по фио и т.д»). ФИО — все слова запроса
 * в любом порядке, «е» и «ё» одинаковы; телефон и WhatsApp — от трёх цифр, с «8» или «+7» впереди и без; номер
 * кандидата — точным совпадением. Цифры ищутся, только когда запрос — номер (цифры, пробелы, скобки, «+», «-», «№»).
 */
const journalText = (value) => String(value || '').toLowerCase().replace(/ё/g, 'е').replace(/\s+/g, ' ').trim();
const digitsOf = (value) => String(value || '').replace(/\D/g, '');
export const JOURNAL_PHONE_MIN_DIGITS = 3;

export const journalRowMatches = (row, query) => {
    const text = journalText(query);
    if (!text) return true;
    const name = journalText(row?.full_name);
    if (text.split(' ').every((word) => name.includes(word))) return true;
    if (/[^\d\s()+\-№]/.test(text)) return false;
    const digits = digitsOf(text);
    if (!digits) return false;
    if (String(row?.candidate_no ?? '') === digits) return true;
    if (digits.length < JOURNAL_PHONE_MIN_DIGITS) return false;
    // «8 705…» — тот же номер, что «+7 705…»: восьмёрка впереди — выход на межгород, в записи номера её нет.
    const local = digits.length > 1 && digits[0] === '8' ? digits.slice(1) : digits;
    return [row?.phone, row?.whatsapp].some((phone) => {
        const own = digitsOf(phone);
        return Boolean(own) && (own.includes(digits) || own.includes(local));
    });
};

export const journalSearch = (rows, query) => (rows || []).filter((row) => journalRowMatches(row, query));

/** Сервер присылает телефоны в строках журнала (после выкладки 07.12.2026): тогда поиск и по номеру. */
export const journalPhonesReady = (rows) => (rows || []).some((row) => row && Object.prototype.hasOwnProperty.call(row, 'phone'));

/*
 * Перевод стажёра между группами из журнала (владелец 07.12.2026: «в самих группах добавить возможность удобно переводить
 * стажеров между группами если вдруг они решили поменять группу»; «перевести его со всеми отметками»). Переводят тех, кто
 * приглашён на обучение или уже учится; сервер говорит, что умеет это, отметкой journal.transfer.
 */
export const TRANSFER_STAGES = ['invited_training', 'on_training'];
export const journalTransferReady = (journal) => Boolean(journal?.transfer);
export const canTransferRow = (row, journal) => journalTransferReady(journal) && Boolean(row?.markable)
    && TRANSFER_STAGES.includes(row?.stage);

/* Поиск по другим группам (владелец 07.12.2026: «если стажера поиск нашел в другой группе то будет кнопка перевести его в
   эту»): сервер ищет от двух знаков тем же правилом (rules.trainee_matches) и говорит, что умеет, отметкой
   journal.search_elsewhere. */
export const JOURNAL_SEARCH_MIN_CHARS = 2;
export const journalSearchElsewhere = (journal, query) => {
    const text = String(query || '').trim();
    // От двух знаков; номер кандидата — и одной цифрой (совпадение точное), как на сервере (rules.journal_search_ready).
    return Boolean(journal?.search_elsewhere) && (text.length >= JOURNAL_SEARCH_MIN_CHARS || /^[0-9]+$/.test(text));
};

/** Подпись найденного в другой группе: номер (когда ищут по цифрам), группа и сколько дней был. */
export const journalElsewhereLine = (item, { phone = false } = {}) => [
    phone ? item?.phone_pretty || item?.phone || '' : '',
    item?.group_name ? `«${item.group_name}»` : '',
    item?.marks_total ? `был ${item.marks_present || 0} из ${item.marks_total}` : '',
].filter(Boolean).join(' · ');

/* ФИО стажёра — и тренеру его группы (владелец 07.12.2026: «у Тренера должна быть возможность поменять фио стажера»):
   стажёрам — приглашённым на обучение и дальше; сервер говорит, что умеет, отметкой journal.rename (в журнале) и
   meta.trainee_rename (в карточке). */
export const TRAINEE_STAGES = ['invited_training', 'on_training', 'on_line', 'hired'];
export const canRenameRow = (row, journal) => Boolean(journal?.rename) && TRAINEE_STAGES.includes(row?.stage) && !row?.moved_to;
export const traineeRenameReady = (boot) => Boolean(boot?.meta?.trainee_rename);

/*
 * Вакансия стажёра (владелец 17.12.2026: «бывают моменты когда стажер пришел по вакансии тех поддержки но ушел в отдел
 * продаж, тренеру нужно добавить возможность поменять вакансию на отдел в который стажер устроился»). Меняют с приглашения
 * на обучение до «Отработал 7 дней» (rules.VACANCY_STAGES); отдел стажёрской учётки сервер ведёт за вакансией. Умеет ли
 * это сервер, говорят отметки journal.vacancy и meta.trainee_vacancy.
 */
export const VACANCY_STAGES = ['invited_training', 'on_training', 'on_line'];
export const traineeVacancyReady = (boot) => Boolean(boot?.meta?.trainee_vacancy);
export const canChangeVacancyRow = (row, journal) => Boolean(journal?.vacancy) && VACANCY_STAGES.includes(row?.stage) && !row?.moved_to;

/** Стажёр учится не по своей вакансии: { text, chosen } для подписи строки журнала; по своей — null. chosen — вакансию
 *  выбрали осознанно, внимания она уже не просит. */
export const journalVacancyNote = (row, journal) => {
    if (!canChangeVacancyRow(row, journal) || !otherDirection(journal?.group, row) || !row.vacancy_name) return null;
    return { text: `вакансия — ${row.vacancy_name}`, chosen: Boolean(row.vacancy_chosen) };
};

/** Варианты окна «Вакансия стажёра»: действующие вакансии, нынешняя отмечена и не выбирается. Вакансия группы, если она
 *  другая, — первой: чаще всего стажёр ушёл именно туда. */
export const vacancyChoices = (vacancies, current = null, groupVacancy = null) => (vacancies || [])
    .filter((item) => item.is_active !== false)
    .map((item) => {
        const here = current != null && String(item.id) === String(current);
        const byGroup = groupVacancy != null && String(item.id) === String(groupVacancy);
        return { value: String(item.id), label: item.name, here, byGroup: byGroup && !here,
            note: [item.department_name, here ? 'сейчас' : byGroup ? 'по ней учится группа' : ''].filter(Boolean).join(' · ') };
    })
    .sort((a, b) => Number(b.byGroup) - Number(a.byGroup));

/** Журнал после отметки, пока сервер не ответил: та же строка с новой отметкой (null — снята). */
export const withMark = (journal, cardId, day, mark) => (journal ? {
    ...journal,
    rows: (journal.rows || []).map((row) => {
        if (Number(row.card_id) !== Number(cardId)) return row;
        const marks = { ...(row.marks || {}) };
        if (mark === true || mark === false) marks[day] = mark;
        else delete marks[day];
        return { ...row, marks };
    }),
} : journal);

/** «3 из 4 дней» для карточки по её отметкам [{ day, present }]; отметок нет — ''. */
export const attendanceSummary = (attendance) => {
    const rows = (attendance || []).filter((item) => item && (item.present === true || item.present === false));
    if (!rows.length) return '';
    const present = rows.filter((item) => item.present).length;
    return `${present} из ${rows.length} ${plural(rows.length, 'дня', 'дней', 'дней')}`;
};

/*
 * Стажёрская учётка карточки (владелец 04.12.2026; задача IC-355): создаётся при переводе на обучение и прикрепляется
 * к карточке, отказ и отсев закрывают вход, операторской её делает супервайзер в «Учёте сотрудников» (17.12.2026). account
 * карточки — { login, state, can_password, can_delete } (hiring/service.py, account_brief): её получают закреплённый
 * рекрутер, руководитель и тренер группы; сервер без учёток её не отдаёт.
 */
export const ACCOUNT_STATE_LABELS = { trainee: 'стажёрская', operator: 'операторская', closed: 'вход закрыт' };
/** «trainee_ab12cd34 · стажёрская» — строка учётки в карточке. */
export const accountLine = (account) => (account?.login
    ? [account.login, ACCOUNT_STATE_LABELS[account.state]].filter(Boolean).join(' · ') : '');
/** Логин и пароль двумя строками — так их пересылают стажёру. */
export const credentialsText = (issued) => (issued?.login ? `Логин: ${issued.login}\nПароль: ${issued.password || ''}` : '');

/** «48 часов», «72 часа», «1 час» — срок молчания до «Не отвечает звонок/чат» из меты раздела. */
export const hoursText = (hours) => {
    const n = Math.trunc(Number(hours) || 0);
    return `${n} ${plural(n, 'час', 'часа', 'часов')}`;
};

/*
 * Звонок из карточки — в iCore Phone на этом же компьютере (владелец 30.10.2026: «заменить tel:
 * на наш icore-phone:call?number=»). Формат — docs/CLICK-TO-CALL.md телефона:
 * icore-phone:call?number=<2–15 цифр>, префикс не нужен — рекрутеры сидят на линиях Binotel.
 * Открывается скрытым iframe (как помощник icore-phone.js), а не переходом страницы: переход
 * поднял бы «Покинуть страницу?» у несохранённых форм. Вызывать прямо в обработчике клика.
 */
export const ICORE_PHONE_FRAME_ID = 'icore-phone-call-frame';

export const buildICorePhoneUrl = (phone) => {
    const digits = String(phone || '').replace(/\D/g, '');
    if (digits.length < 2 || digits.length > 15) return null;
    // «+» впереди обязателен: без него линия Binotel номер не набирала (владелец 30.10.2026); в ссылке — %2B.
    return `icore-phone:call?number=%2B${digits}`;
};

export const openICorePhoneCall = (phone, doc = typeof document === 'undefined' ? null : document) => {
    const url = buildICorePhoneUrl(phone);
    if (!url) throw new Error('Номер для звонка не разобран');
    if (!doc) return url;
    let frame = doc.getElementById(ICORE_PHONE_FRAME_ID);
    if (!frame) {
        frame = doc.createElement('iframe');
        frame.id = ICORE_PHONE_FRAME_ID;
        frame.title = 'Звонок в iCore Phone';
        frame.tabIndex = -1;
        frame.setAttribute('aria-hidden', 'true');
        frame.style.display = 'none';
        doc.body.appendChild(frame);
    }
    frame.src = url;
    return url;
};

export const errorOf = (error, fallback) => error?.response?.data?.error || fallback;
export const codeOf = (error) => error?.response?.data?.code || '';

/** «+7 705 123 45 67» из «+77051234567». */
export const prettyPhone = (phone) => {
    const digits = String(phone || '').replace(/\D/g, '');
    if (digits.length !== 11) return String(phone || '');
    return `+7 ${digits.slice(1, 4)} ${digits.slice(4, 7)} ${digits.slice(7, 9)} ${digits.slice(9)}`;
};

/** Инициалы для круглого бейджа рекрутера. */
export const initials = (name) => String(name || '').split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join('').toUpperCase();

/** Конверсия для таблицы: «42,1 %» / «—». */
export const percent = (value) => (value === null || value === undefined ? '—' : `${String(value).replace('.', ',')} %`);

/** Склонение: 1 карточка, 2 карточки, 5 карточек. */
export const plural = (n, one, few, many) => {
    const abs = Math.abs(n) % 100;
    const last = abs % 10;
    if (abs > 10 && abs < 20) return many;
    if (last > 1 && last < 5) return few;
    if (last === 1) return one;
    return many;
};

/*
 * Места в группе на обучение (владелец 18.11.2026): вместимость задаёт тренер, рекрутер видит, сколько
 * ещё кандидатов войдёт. Место занимает приглашённый и не отпавший (hiring/rules.py SEAT_STAGES); сервер
 * присылает capacity и seats_taken. У групп до 18.11.2026 вместимости нет — предела нет, места не считаются.
 */
export const GROUP_CAPACITY_MAX = 500;

export const groupSeats = (group) => {
    const taken = Math.max(0, Math.trunc(Number(group?.seats_taken) || 0));
    const raw = group?.capacity;
    const capacity = raw === null || raw === undefined || raw === '' || !Number.isFinite(Number(raw)) ? null : Number(raw);
    if (capacity === null) return { capacity: null, taken, free: null, full: false, share: 0, label: 'вместимость не указана' };
    const free = Math.max(0, capacity - taken);
    return {
        capacity, taken, free, full: free === 0, share: capacity > 0 ? Math.min(1, taken / capacity) : 1,
        label: free === 0 ? 'мест нет' : `свободно ${free} из ${capacity}`,
    };
};

/** Название группы по дате старта, пока тренер не написал своё: «Группа 24.11». */
export const groupNameFor = (startIso) => (shortTime(startIso) ? `Группа ${shortTime(startIso)}` : '');

/** Название при смене даты старта: пока его не трогали руками, оно идёт за датой; своё не затирается. */
export const groupNameAfterStart = (name, startIso, touched) => (touched ? name : groupNameFor(startIso));

/** Шаг степпера вместимости: из пустого поля «+» ставит число занятых мест (не меньше 1) — меньше всё равно
 *  нельзя; «−» не опускает ниже занятых и ниже 1; сверху — GROUP_CAPACITY_MAX. */
export const stepCapacity = (value, delta, taken = 0) => {
    const floor = Math.min(GROUP_CAPACITY_MAX, Math.max(1, Math.trunc(Number(taken) || 0)));
    const number = Math.trunc(Number(value) || 0);
    if (!number) return delta > 0 ? String(floor) : '';
    return String(Math.min(GROUP_CAPACITY_MAX, Math.max(floor, number + delta)));
};

/** Тело запроса окна группы. Тренера и отдел группе назначает руководитель: тренер их не шлёт, иначе
 *  сервер ответит 403 «Тренера и отдел группы назначает руководитель рекрутинга». */
export const groupRequestBody = (form, { lead = false } = {}) => {
    const body = {
        name: String(form?.name || '').trim() || groupNameFor(form?.start_date),
        start_date: form?.start_date || '',
        capacity: Number(form?.capacity),
        vacancy_id: form?.vacancy_id ? Number(form.vacancy_id) : null,
    };
    if (lead) {
        body.trainer_id = form?.trainer_id ? Number(form.trainer_id) : null;
        body.department_id = form?.department_id ? Number(form.department_id) : null;
    }
    return body;
};

/** Когда группа: «старт 24 ноября», а уже начавшаяся — «идёт с 5 ноября» (рекрутер видит, что обучение идёт). */
export const groupWhen = (group, today = todayIso()) => {
    const start = String(group?.start_date || '').slice(0, 10);
    if (!start) return '';
    return start < String(today).slice(0, 10) ? `идёт с ${longTime(start)}` : `старт ${longTime(start)}`;
};

/** Сервер ответил «мест нет»: группа помечается полной у себя, даже если перечитать места не удалось. */
export const markGroupFull = (groups, groupId) => (groups || []).map((group) => (
    String(group.id) === String(groupId) && group.capacity !== null && group.capacity !== undefined
        ? { ...group, seats_taken: Math.max(Number(group.seats_taken) || 0, Number(group.capacity)), seats_free: 0 }
        : group));

/** Вкладки раздела по правам (hiring/access.py, capabilities). Тренеру — не рекрутеру и не руководителю —
 *  «Группы» первой: группы он ведёт сам, а доска — его кандидаты по этапам. Отчётов у тренера нет: там цифры
 *  рекрутеров, по нему пустые. «Чаты» (переписка WhatsApp найма, владелец 19.11.2026) — тем, кто отвечает
 *  кандидатам: рекрутерам и руководителю рекрутинга. */
export const hiringTabs = (caps = {}) => {
    const trainerOnly = Boolean(caps.groups && !caps.recruiter && !caps.lead);
    const funnelRoles = caps.recruiter || caps.lead || caps.groups || caps.trainer || caps.dept_head;
    // Только «Нелинейные вакансии» (владелец 07.12.2026: доступ открывает HRD или суперадмин) — без ролей воронки
    // человек видит одну эту вкладку (и «Заявки», если они ему открыты).
    if (caps.nonlinear && !funnelRoles) return [caps.requests && 'requests', 'nonlinear'].filter(Boolean);
    // Только заявки на найм (HR-процесс): глава отдела без вакансии в воронке, согласующий — одна вкладка «Заявки».
    if (caps.requests && !funnelRoles) return ['requests'];
    return [
        trainerOnly && 'groups',
        caps.recruiter && 'desk',
        // «Заявки» (ТЗ «HR-процесс»): заявка на найм — начало подбора, поэтому перед воронкой.
        caps.requests && 'requests',
        'board',
        // «Нелинейные вакансии» — свой подбор рядом с массовой воронкой (вкладку открывает HRD или суперадмин).
        caps.nonlinear && 'nonlinear',
        (caps.recruiter || caps.lead) && 'chats',
        // «База hh» — поиск по базе резюме hh.kz (владелец 25.11.2026): рекрутеры берут кандидатов, руководитель настраивает.
        (caps.recruiter || caps.lead) && 'base',
        caps.groups && !trainerOnly && 'groups',
        (caps.recruiter || caps.lead || caps.dept_head) && 'reports',
        caps.upload && 'upload',
        caps.manage && 'settings',
    ].filter(Boolean);
};

/** Отбор карточек по строке поиска на клиенте: имя, телефон, город, вакансия, номер. */
export const matchesQuery = (card, query) => {
    const text = String(query || '').trim().toLowerCase();
    if (!text) return true;
    const digits = text.replace(/\D/g, '');
    const hay = [card.full_name, card.city, card.vacancy_name, card.vacancy_text, card.source_name, card.recruiter_name]
        .map((v) => String(v || '').toLowerCase());
    if (hay.some((v) => v.includes(text))) return true;
    // Номер кандидата — точным совпадением цифр, телефон — вхождением от трёх цифр.
    if (digits && digits === text && String(card.candidate_no || '') === digits) return true;
    if (digits.length >= 3 && String(card.phone || '').replace(/\D/g, '').includes(digits)) return true;
    return false;
};
