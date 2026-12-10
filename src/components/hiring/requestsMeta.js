/*
 * Вкладка «Заявки» воронки найма — HR-процесс, очередь 1 (ТЗ «HR-процесс в iCore — от найма до увольнения»).
 * Подписи, поля и помощники без React: их проверяет tests/hiring_requests_meta.test.mjs.
 *
 * Правила — на сервере (hr_process/rules.py, access.py): какие кнопки у человека, говорит карточка (actions),
 * что не заполнено — её problems и ответ на отправку (fields). Здесь только то, что нужно экрану, чтобы
 * показать то же самое заранее, без запроса: какие поля портрета у линейного и нелинейного персонала и что
 * подставляет выбранная должность (ФТ-2).
 */

export const STAFF_TYPES = [
    { value: 'linear', label: 'Линейный' },
    { value: 'nonlinear', label: 'Нелинейный' },
];
export const STAFF_TYPE_LABELS = { linear: 'Линейный', nonlinear: 'Нелинейный' };

export const REASON_LABELS = { growth: 'Рост', replacement: 'Замещение' };

export const STATUS_LABELS = {
    draft: 'Черновик',
    approval: 'На согласовании',
    approved: 'Утверждена',
    in_work: 'В работе',
    closed: 'Закрыта',
    cancelled: 'Отменена',
};
// Цвет — только со смыслом: ждёт решения — янтарный, в работе — синий, закрыта — зелёный, отменена —
// красный; черновик — нейтральный.
export const STATUS_TONE = {
    draft: 'slate', approval: 'amber', approved: 'blue', in_work: 'blue', closed: 'green', cancelled: 'rose',
};

export const STEP_LABELS = {
    monitoring: 'Мониторинг ЗП',
    department: 'Согласование роста',
    individual: 'Индивидуальные условия',
};
// Короткие подписи полосы шагов (Stepper): ключи с приставкой, чтобы общая полоса «Основных средств» не
// подставила свои слова («Закрыт» — про запрос, а здесь заявка).
const TRACK_SHORT = {
    draft: 'Черновик', monitoring: 'Мониторинг', department: 'Согласование', individual: 'Инд. условия',
    approved: 'Утверждена', in_work: 'В работе', closed: 'Закрыта',
};
export const trackSteps = (track = []) => track.map((step) => ({
    code: `hrp-${step.code}`, label: TRACK_SHORT[step.code] || step.label, state: step.state,
}));

export const statusText = (item) => {
    if (!item) return '';
    if (item.status === 'approval' && STEP_LABELS[item.approval_step]) return STEP_LABELS[item.approval_step];
    return STATUS_LABELS[item.status] || item.status;
};

export const WORK_FORMATS = [
    { value: 'office', label: 'Офис' },
    { value: 'hybrid', label: 'Гибрид' },
    { value: 'remote', label: 'Удалённо' },
];
export const WORK_FORMAT_LABELS = { office: 'Офис', hybrid: 'Гибрид', remote: 'Удалённо' };
export const REMOTE_CITY = 'Удаленно';

export const MONTHLY_STATUS_LABELS = {
    open: 'Открыта', selection: 'Подбор', offer: 'Оффер', closed: 'Закрыта', paused: 'Приостановлена', cancelled: 'Отменена',
};
export const MONTHLY_STATUS_TONE = {
    open: 'slate', selection: 'blue', offer: 'violet', closed: 'green', paused: 'amber', cancelled: 'rose',
};
// Кнопка перехода месячной задачи: глагол, а не название статуса.
export const MONTHLY_MOVE_LABELS = {
    selection: 'Начать подбор', offer: 'Оффер', open: 'Возобновить', paused: 'Приостановить', cancelled: 'Отменить',
};
export const MONTHLY_MOVE_NEEDS_REASON = ['paused', 'cancelled'];
export const ITEM_KIND_LABELS = { growth: 'рост', replacement: 'замещение', carry: 'перенос' };

// Портрет кандидата (ТЗ 3.3): ключ, подпись, для кого показывается, для кого обязателен. Тот же список, что
// hr_process/rules.py PORTRAIT_FIELDS.
export const PORTRAIT_FIELDS = [
    { key: 'goal', label: 'Цель позиции, ключевые задачи', shown: ['nonlinear'], required: ['nonlinear'] },
    { key: 'results', label: 'Ожидаемый результат через 3 и 6 месяцев', shown: ['nonlinear'], required: [] },
    { key: 'experience', label: 'Опыт: минимальный и обязательный', shown: ['linear', 'nonlinear'], required: ['nonlinear'] },
    { key: 'experience_extra', label: 'Желательный и отраслевой опыт, компании-источники', shown: ['nonlinear'], required: [] },
    { key: 'skills_hard', label: 'Навыки: обязательные / hard skills', shown: ['linear', 'nonlinear'], required: ['nonlinear'] },
    { key: 'skills_soft', label: 'Soft skills', shown: ['linear', 'nonlinear'], required: ['nonlinear'] },
    { key: 'languages', label: 'Языки и уровень', shown: ['linear', 'nonlinear'], required: [] },
    { key: 'schedule_requirements', label: 'Требования к графику (сменность, ночные смены)', shown: ['linear'], required: [] },
    { key: 'systems_education', label: 'Системы и технологии, образование', shown: ['nonlinear'], required: [] },
    { key: 'management', label: 'Управленческий опыт, размер команды', shown: ['nonlinear'], required: [] },
    { key: 'special', label: 'Особые требования', shown: ['linear'], required: [] },
    { key: 'stop_factors', label: 'Стоп-факторы', shown: ['linear', 'nonlinear'], required: ['nonlinear'] },
    { key: 'compromises', label: 'Допустимые компромиссы', shown: ['nonlinear'], required: [] },
];

export const portraitFields = (staffType) => {
    if (!staffType) return PORTRAIT_FIELDS.filter((field) => field.shown.includes('linear'));
    return PORTRAIT_FIELDS.filter((field) => field.shown.includes(staffType));
};

/** Сколько полей шаблона портрета заполнено — «Пустой» в списке шаблонов, когда ноль. */
export const filledPortraitCount = (portrait) => Object.values(portrait || {}).filter((value) => String(value || '').trim()).length;

/** Шаблоны портретов по отделам (общие должности — последней группой); поиск — по должности и отделу. */
export const portraitGroups = (items = [], search = '') => {
    const needle = String(search || '').trim().toLowerCase().replace(/ё/g, 'е');
    const groups = new Map();
    items.forEach((item) => {
        const haystack = `${item.name || ''} ${item.department_name || ''}`.toLowerCase().replace(/ё/g, 'е');
        if (needle && !haystack.includes(needle)) return;
        const key = item.department_id ? `d${item.department_id}` : 'general';
        if (!groups.has(key)) groups.set(key, { key, title: item.department_id ? item.department_name || 'Отдел' : 'Общие должности', items: [] });
        groups.get(key).items.push(item);
    });
    return [...groups.values()].sort((a, b) => (a.key === 'general') - (b.key === 'general') || a.title.localeCompare(b.title, 'ru'));
};

// Процесс отбора: да/нет и что к ним уточнить (условная обязательность ТЗ 3.3).
export const SELECTION_FLAGS = [
    { key: 'phone_screening', label: 'Телефонный скрининг' },
    { key: 'manager_interview', label: 'Собеседование с руководителем' },
    { key: 'tech_interview', label: 'Техническое собеседование', detail: 'tech_interviewer', detailLabel: 'Кто проводит' },
    { key: 'test_task', label: 'Тестовое задание', detail: 'test_task_details', detailLabel: 'Ссылка или описание, срок, проверяющий' },
    { key: 'reference_check', label: 'Reference check' },
    { key: 'training', label: 'Обучение', detail: 'training_days', detailLabel: 'Дней обучения', number: true },
    { key: 'attestation', label: 'Аттестация', detail: 'attestation_pass', detailLabel: 'Формат и проходной результат' },
];
export const INTERVIEW_STAGES_LABEL = 'Этапы интервью, участники, финальный ЛПР';

// Поля формы по вкладкам: какие ключи ошибок сервера к какой вкладке относятся (точка у вкладки).
export const FORM_TABS = [
    { value: 'vacancy', label: 'Вакансия' },
    { value: 'conditions', label: 'Условия' },
    { value: 'portrait', label: 'Портрет' },
    { value: 'selection', label: 'Отбор' },
];
const CONDITION_KEYS = ['contract_type', 'salary', 'salary_min', 'salary_max', 'variable_part', 'motivation', 'schedule',
    'work_format', 'work_address', 'probation', 'probation_days', 'probation_terms', 'benefits', 'individual_conditions'];
export const tabOfField = (key) => {
    const name = String(key || '');
    if (name.startsWith('portrait')) return 'portrait';
    if (name.startsWith('selection')) return 'selection';
    if (CONDITION_KEYS.includes(name)) return 'conditions';
    return 'vacancy';
};
export const tabsWithProblems = (problems = {}) => new Set(Object.keys(problems || {}).map(tabOfField));

// ФТ-2: что подставляет выбранная должность — минимум ручного ввода. Смена должности заменяет ВСЕ её поля (у новой
// должности поля нет — поле пустеет): иначе в заявке оставались бы оклад и портрет прежней должности.
const POSITION_KEYS = ['staff_type', 'salary', 'salary_min', 'salary_max', 'motivation', 'contract_type', 'schedule',
    'work_format', 'probation', 'probation_days'];
const asField = (key, value) => {
    if (value === null || value === undefined) return EMPTY_FORM[key];
    return ['salary', 'salary_min', 'salary_max', 'probation_days'].includes(key) ? String(value) : value;
};
export const applyPosition = (form, position) => {
    if (!position) return form;
    const next = { ...form };
    POSITION_KEYS.forEach((key) => { next[key] = asField(key, position[key]); });
    next.portrait = { ...(position.portrait || {}) };
    next.selection = { ...(position.selection || {}) };
    return next;
};

/** Сумма в поле ввода: только цифры и пробелы-разряды («300,000» и «280 000 тг» иначе читались бы неверно). */
export const moneyInput = (value) => String(value || '').replace(/[^\d ]/g, '').replace(/\s{2,}/g, ' ');

export const EMPTY_FORM = {
    department_id: null, vacancy_id: null, staff_type: null, company_id: null, city: '', subdivision: '',
    manager_id: null, fte_count: 1, desired_start: '', contract_type: null, salary: '', salary_min: '', salary_max: '',
    variable_part: '', motivation: '', schedule: '', work_format: null, work_address: '', probation: null,
    probation_days: '', probation_terms: '', benefits: '', individual_conditions: false, portrait: {}, selection: {},
    observer_ids: [],
};

/** Заявка с сервера → поля формы (числа — строкой для полей ввода). */
export const formFromCard = (card) => {
    const form = { ...EMPTY_FORM };
    Object.keys(EMPTY_FORM).forEach((key) => {
        const value = card?.[key];
        if (value === null || value === undefined) return;
        form[key] = ['salary', 'salary_min', 'salary_max', 'probation_days'].includes(key) ? String(value) : value;
    });
    form.portrait = { ...(card?.portrait || {}) };
    form.selection = { ...(card?.selection || {}) };
    form.observer_ids = [...(card?.observer_ids || [])];
    return form;
};

const numberOrNull = (value) => {
    if (value === null || value === undefined || value === '') return null;
    const text = String(value).replace(/\s/g, '').replace(',', '.');
    const number = Number(text);
    return Number.isFinite(number) ? number : text;
};

/** Поля формы → тело запроса. Пустые строки — null: сервер различает «не заполнено» и «0». */
export const requestBody = (form) => ({
    ...form,
    department_id: form.department_id ? Number(form.department_id) : null,
    vacancy_id: form.vacancy_id ? Number(form.vacancy_id) : null,
    company_id: form.company_id ? Number(form.company_id) : null,
    manager_id: form.manager_id ? Number(form.manager_id) : null,
    fte_count: form.fte_count === '' || form.fte_count === null ? null : numberOrNull(form.fte_count),
    salary: form.individual_conditions && (form.salary === '' || form.salary === null) ? null : numberOrNull(form.salary),
    salary_min: numberOrNull(form.salary_min),
    salary_max: numberOrNull(form.salary_max),
    probation_days: form.probation ? numberOrNull(form.probation_days) : null,
    work_address: form.work_format === 'office' ? form.work_address : (form.work_address || ''),
    desired_start: form.desired_start || null,
    selection: Object.fromEntries(Object.entries(form.selection || {}).filter(([, value]) => value !== '' && value !== null)),
    portrait: Object.fromEntries(Object.entries(form.portrait || {}).filter(([, value]) => String(value || '').trim())),
});

/** Должности, подходящие отделу: его собственные и общие (без отдела). */
export const positionsFor = (positions = [], departmentId) => positions.filter((position) => !position.department_id
    || !departmentId || Number(position.department_id) === Number(departmentId));

// ─── Формат ──────────────────────────────────────────────────────────────────

export const money = (value) => {
    if (value === null || value === undefined || value === '') return '';
    const number = Number(value);
    if (!Number.isFinite(number)) return String(value);
    return `${Math.round(number).toLocaleString('ru-RU').replace(/,/g, ' ')} ₸`;
};

export const rangeText = (low, high) => {
    if ((low === null || low === undefined || low === '') && (high === null || high === undefined || high === '')) return '';
    if (low !== null && low !== undefined && low !== '' && high !== null && high !== undefined && high !== '') {
        return `${money(low)} – ${money(high)}`;
    }
    return low !== null && low !== undefined && low !== '' ? `от ${money(low)}` : `до ${money(high)}`;
};

export const fteText = (value) => {
    const number = Number(value);
    if (!Number.isFinite(number)) return '—';
    return Number.isInteger(number) ? String(number) : String(Math.round(number * 100) / 100).replace('.', ',');
};

const MONTHS = ['январь', 'февраль', 'март', 'апрель', 'май', 'июнь', 'июль', 'август', 'сентябрь', 'октябрь', 'ноябрь', 'декабрь'];
export const monthName = (iso) => {
    const match = /^(\d{4})-(\d{2})/.exec(String(iso || ''));
    if (!match) return '';
    return `${MONTHS[Number(match[2]) - 1]} ${match[1]}`;
};

export const dayText = (iso) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ''));
    return match ? `${match[3]}.${match[2]}.${match[1]}` : '';
};

export const dateTimeText = (iso) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(String(iso || ''));
    return match ? `${match[3]}.${match[2]}.${match[1]} ${match[4]}:${match[5]}` : dayText(iso);
};

/** Сверка оклада с рекомендованным диапазоном мониторинга (ФТ-41) — словами. */
export const SALARY_CHECK = {
    below: { text: 'Оклад ниже рекомендованного диапазона', tone: 'amber' },
    above: { text: 'Оклад выше рекомендованного диапазона', tone: 'amber' },
    inside: { text: 'Оклад в рекомендованном диапазоне', tone: 'green' },
};

// Журнал: подписи полей «было → стало» (ТЗ 8.2).
export const FIELD_LABELS = {
    staff_type: 'Тип персонала', company_id: 'Компания', department_id: 'Отдел', vacancy_id: 'Должность', city: 'Город',
    subdivision: 'Подразделение', manager_id: 'Руководитель', fte_count: 'Количество FTE', desired_start: 'Желаемая дата выхода',
    contract_type: 'Тип договора', salary: 'Оклад', salary_min: 'Диапазон ЗП: от', salary_max: 'Диапазон ЗП: до',
    variable_part: 'Переменная часть', motivation: 'Мотивационная схема', schedule: 'График работы',
    work_format: 'Формат работы', work_address: 'Адрес работы', probation: 'ИС', probation_days: 'Срок ИС',
    probation_terms: 'Условия ИС', benefits: 'Льготы и компенсации', individual_conditions: 'Индивидуальные условия',
    portrait: 'Портрет', selection: 'Процесс отбора', observer_ids: 'Наблюдатели',
};
export const changedFieldsText = (payload) => {
    const changes = Array.isArray(payload?.changes) ? payload.changes : [];
    return changes.map((change) => FIELD_LABELS[change.field] || change.field).join(', ');
};

// Закрытие FTE без нового кандидата (ТЗ 3.3, ФТ-47): тот же список, что hr_process/rules.py CLOSURE_LABELS.
export const CLOSURE_VARIANTS = [
    { value: 'internal', label: 'Внутренний ресурс' },
    { value: 'former', label: 'Бывший сотрудник' },
];
export const CLOSURE_LABELS = { internal: 'Внутренний ресурс', former: 'Бывший сотрудник' };

/** Подробность строки журнала одной фразой — для событий, где суть в данных, а не в комментарии. */
export const eventNote = (event) => {
    const payload = event?.payload || {};
    if (event?.kind === 'monitoring_assigned' && payload.to_name) {
        return payload.from_name ? `${payload.from_name} → ${payload.to_name}` : payload.to_name;
    }
    if (event?.kind === 'approval_overdue' && payload.since) return `Ждёт решения с ${dayText(payload.since)}`;
    if (['internal_closed', 'internal_undone'].includes(event?.kind) && payload.employee_name) {
        return [payload.employee_name, CLOSURE_LABELS[payload.variant]?.toLowerCase()].filter(Boolean).join(' · ');
    }
    return '';
};

// Подзадачи месячной задачи (ФТ-8): тот же список, что hr_process/rules.py SUBTASK_KINDS. Вид задаёт название.
export const SUBTASK_KINDS = [
    { value: 'search', label: 'Поиск кандидатов', short: 'Поиск' },
    { value: 'interview', label: 'Собеседования', short: 'Собеседования' },
    { value: 'offer', label: 'Оффер', short: 'Оффер' },
    { value: 'other', label: 'Другое', short: 'Другое' },
];
/** Подзадача строкой под названием: кто и до какого дня; выполненная — кто отметил. */
export const subtaskMeta = (item) => {
    if (!item) return '';
    if (item.status === 'done') return ['Выполнено', item.done_by_name].filter(Boolean).join(' · ');
    if (item.status === 'cancelled') return 'Отменена';
    return [item.assignee_name, item.due_date ? `до ${dayText(item.due_date).slice(0, 5)}` : null].filter(Boolean).join(' · ');
};

// Справочники ТЗ 3.1 (как hr_process/rules.py): события ролевого чек-листа, исполнители шагов увольнения, инициаторы.
export const CHECKLIST_EVENTS = [
    { value: 'hire', label: 'Приём' },
    { value: 'dismissal', label: 'Увольнение' },
    { value: 'change', label: 'Изменение условий' },
];
export const EXECUTOR_KINDS = [
    { value: 'department', label: 'Отдел', short: 'Отдел' },
    { value: 'manager', label: 'Руководитель сотрудника', short: 'Руководитель' },
    { value: 'contract_owner', label: 'Ответственный за договор', short: 'За договор' },
    { value: 'hr', label: 'HR', short: 'HR' },
];
export const INITIATORS = [{ value: 'employee', label: 'Сотрудник' }, { value: 'company', label: 'Компания' }];

/** Срок в днях из поля: «−1», «-1», «2»; пусто или один минус — 0 (в день события); иное — null: ошибка у поля, а не
 *  тихий ноль на сервере. */
export const parseOffset = (text) => {
    const value = String(text ?? '').trim().replace(/−/g, '-');
    if (value === '' || value === '-' || value === '+') return 0;
    return /^[-+]?\d{1,3}$/.test(value) ? Number(value) : null;
};

/** Срок шага относительно события: «за 2 дн. до», «в день события», «через 1 дн. после» — как rules.offset_text. */
export const offsetText = (days) => {
    const value = Number(days) || 0;
    if (value < 0) return `за ${-value} дн. до`;
    if (value > 0) return `через ${value} дн. после`;
    return 'в день события';
};

/** Срок пункта чек-листа приёма — от даты выхода сотрудника. */
export const hireOffsetText = (days) => {
    const value = Number(days) || 0;
    if (value < 0) return `за ${-value} дн. до выхода`;
    if (value > 0) return `через ${value} дн. после выхода`;
    return 'в день выхода';
};

/** Кто исполняет шаг увольнения: выбранный отдел (или подсказка из ТЗ, пока отдел не выбран) либо роль. */
export const executorText = (step) => {
    if (!step) return '';
    if (step.executor === 'department') return step.department_name || step.executor_label || 'Отдел не выбран';
    return (EXECUTOR_KINDS.find((item) => item.value === step.executor) || {}).label || step.executor;
};

/** Типы договоров для выбора: действующие и уже выбранный (выключенный не пропадает из старой карточки). */
export const contractOptions = (types = [], current = null) => types
    .filter((item) => item.is_active !== false || item.code === current)
    .map((item) => ({ value: item.code, label: item.short }));

/** Поиск сотрудника «по первым буквам ФИО» стоит запускать: две буквы и больше (как сервер). */
export const employeeSearchReady = (text) => String(text || '').replace(/\s+/g, '').length >= 2;

/** Плитки-отборы вкладки: число и отбор сразу. «Ждут вас» — только тем, кого заявки ждут. */
export const TILE_KEYS = ['waiting', 'draft', 'approval', 'work', 'done'];
export const TILE_LABELS = {
    waiting: 'Ждут вас', draft: 'Черновики', approval: 'На согласовании', work: 'В работе', done: 'Закрытые',
};

export const errorText = (error, fallback) => {
    const data = error?.response?.data;
    return (data && (data.error || data.message)) || fallback;
};
export const errorFields = (error) => error?.response?.data?.fields || {};
