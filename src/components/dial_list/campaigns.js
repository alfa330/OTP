/*
 * Обзвоны раздела «Обзвон СЗоК» (владелец 05.12.2026: «должна быть возможность создавать новые обзвоны и выбрать цель
 * без создания нового отдела вообще… легко туда подключать операторов»; «быстро создавать новые обзвоны с изменением
 * деталей проверки»; «сверху сделать селектор типа и у каждого типа свои базы и подключённые операторы + на телефоне
 * своя проверка: у Активации кол-во поездок, у провайдера какой у него провайдер»).
 *
 * Обзвон для сервера — «отдел» раздела (свой id, база, итоги, операторы режимом линии), его проверка — в настройках:
 * check_kind 'trips' (добрал trips_goal поездок, CRM) или 'provider' (перешёл на target_provider, кабинет Fleet).
 * Здесь — чистая логика экрана без React: подписи цели, подсказки, форма «Нового обзвона». Тест —
 * tests/dial_list_campaigns.test.mjs.
 */
import { TRIPS_GOAL_DEFAULT, reachedGoalLabel, validateTripsGoal } from './driverActivation.js';

export const CHECK_TRIPS = 'trips';
export const CHECK_PROVIDER = 'provider';
export const TARGET_PROVIDER_DEFAULT = 'Sapar';
export const TARGET_PROVIDER_MAX = 64;
export const CAMPAIGN_NAME_MAX = 120;

/* Варианты проверки — сегментами с «i» (правило владельца: выбор из 2–3 вариантов — сегментами с подсказкой). */
export const CHECK_OPTIONS = [
    {
        value: CHECK_TRIPS,
        label: 'Поездки',
        hint: 'Цель — водитель сделал нужное число поездок за всё время (CRM). Добрал — уходит из обзвона, оператору, '
            + 'который последним поговорил с ним от 10 секунд, — успешка. На телефоне — «34 из 50 поездок». Кто уже добрал '
            + 'по файлу — не загружается.',
    },
    {
        value: CHECK_PROVIDER,
        label: 'Провайдер ЭДО',
        hint: 'Цель — водитель перешёл на нужного провайдера ЭДО (кабинет Fleet). Перешёл — уходит из обзвона, оператору, '
            + 'который последним поговорил с ним от 10 секунд до перехода, — успешка. На телефоне — его провайдер. Кто уже '
            + 'у этого провайдера по файлу — не загружается.',
    },
];

/** Подсказка «i» у выбора проверки: зачем поле и по строке на вариант. */
export const CHECK_HINT = `Что считается целью обзвона — по ней водитель уходит из обзвона, а оператору засчитывается успешка. ${
    CHECK_OPTIONS.map((o) => `«${o.label}» — ${o.hint}`).join(' ')} Проверку меняют, пока в обзвоне нет водителей.`;

/** Проверка обзвона из его строки, настроек или сводки базы: {kind, goal, target}. */
export const checkOf = (source) => ({
    kind: source?.check_kind === CHECK_PROVIDER ? CHECK_PROVIDER : CHECK_TRIPS,
    goal: Number(source?.trips_goal) || TRIPS_GOAL_DEFAULT,
    target: String(source?.target_provider || '').trim() || TARGET_PROVIDER_DEFAULT,
});

export const isProviderCheck = (source) => checkOf(source).kind === CHECK_PROVIDER;

/** Подпись цели во множественном числе — плитки базы и аналитики: «Добрали 50 поездок» / «Перешли на Sapar». */
export const goalTitle = (source) => {
    const check = checkOf(source);
    return check.kind === CHECK_PROVIDER ? `Перешли на ${check.target}` : reachedGoalLabel(check.goal);
};

/** Слово успешки у строки оператора: «добрали» / «перешли». */
export const goalVerb = (source) => (isProviderCheck(source) ? 'перешли' : 'добрали');

/** Проверка одной строкой — подпись обзвона в переключателе и настройках: «Поездки · цель 50» / «Провайдер ЭДО · Sapar». */
export const checkSummary = (source) => {
    const check = checkOf(source);
    return check.kind === CHECK_PROVIDER ? `Провайдер ЭДО · ${check.target}` : `Поездки · цель ${check.goal}`;
};

/** Подсказка «i» в шапке раздела — что делает выбранный обзвон. */
export const campaignHint = (source) => {
    const check = checkOf(source);
    const common = ' В статусе «Активный» телефон оператора звонит сам, подряд; в «Исходе» оператор звонит сам из своих списков. '
        + 'Номер водителя телефону не передаётся: звонок через Binotel. Операторов подключают во вкладке «Линии», новый обзвон '
        + 'заводят кнопкой «Обзвон» вверху.';
    if (check.kind === CHECK_PROVIDER) {
        return `Обзвон водителей, которых нужно перевести на провайдера ЭДО ${check.target}. У каждого водителя — его провайдер `
            + `(кабинет Fleet). Перешёл на ${check.target} — уходит из обзвона, это успешка.${common}`;
    }
    return `Обзвон водителей, которые ещё не сделали ${check.goal} поездок. У каждого водителя — поездки за всё время (CRM). `
        + `Добрал — уходит из обзвона, это успешка.${common}`;
};

/** Почему строки файла не загружены — итог загрузки: «уже добрали цель (50)» / «уже на Sapar». */
export const reachedAtUploadText = (data) => {
    const check = checkOf(data);
    return check.kind === CHECK_PROVIDER ? `уже на ${check.target}` : `уже добрали цель (${check.goal})`;
};

/** Варианты переключателя обзвонов: [{value, label}] по порядку раздела. */
export const campaignOptions = (units = []) => (Array.isArray(units) ? units : []).map((u) => ({
    value: String(u.department_id),
    label: u.department_name || `Обзвон ${u.department_id}`,
}));

/** Чей обзвон (отдел-владелец) — для «Нового обзвона»: у обзвона реестра — owner, у отдела без реестра — он сам. */
export const campaignOwnerId = (unit) => (unit ? (unit.owner_department_id ?? unit.department_id ?? null) : null);

/** Пустая форма «Нового обзвона»; образец — выбранный обзвон (его настройки, линии и итоги). Проверка не выбрана:
 *  обязательный выбор без молчаливого значения по умолчанию (правило владельца: «не выбрано» ≠ «нет»). */
export const newCampaignForm = (template = null) => ({
    name: '',
    check_kind: null,
    trips_goal: String(TRIPS_GOAL_DEFAULT),
    target_provider: TARGET_PROVIDER_DEFAULT,
    template_id: template?.department_id != null ? String(template.department_id) : '',
});

const normName = (value) => String(value ?? '').trim().replace(/\s+/g, ' ');

/** Ошибка формы «Нового обзвона» словами ('' — можно отправлять). Пределы — как у сервера. */
export const validateCampaignForm = (form, units = []) => {
    const name = normName(form?.name);
    if (!name) return 'Назовите обзвон';
    if (name.length > CAMPAIGN_NAME_MAX) return `Название — не длиннее ${CAMPAIGN_NAME_MAX} символов`;
    if ((Array.isArray(units) ? units : []).some((u) => normName(u.department_name).toLowerCase() === name.toLowerCase())) {
        return 'Обзвон с таким названием уже есть';
    }
    if (form?.check_kind !== CHECK_TRIPS && form?.check_kind !== CHECK_PROVIDER) return 'Выберите проверку: поездки или провайдер ЭДО';
    if (form?.check_kind === CHECK_PROVIDER) {
        const target = normName(form?.target_provider);
        if (!target) return 'Укажите провайдера ЭДО, на которого переводим';
        if (target.length > TARGET_PROVIDER_MAX) return `Провайдер — не длиннее ${TARGET_PROVIDER_MAX} символов`;
        return '';
    }
    return validateTripsGoal(form?.trips_goal);
};

/** Тело POST /api/dial_list/campaigns из формы. */
export const campaignPayload = (form, ownerId) => {
    const provider = form?.check_kind === CHECK_PROVIDER;
    return {
        owner_department_id: Number(ownerId),
        name: normName(form?.name),
        check_kind: provider ? CHECK_PROVIDER : CHECK_TRIPS,
        ...(provider ? { target_provider: normName(form?.target_provider) }
            : { trips_goal: Number(String(form?.trips_goal ?? '').trim()) }),
        ...(form?.template_id ? { template_id: Number(form.template_id) } : {}),
    };
};
