/*
 * Окно «Добавить оператора»: стажёры, которых ещё не оформили (владелец 17.12.2026: «в моменте когда СВ хотят открыть ещё
 * один аккаунт выходило окно с аккаунтами стажеров у данного отдела и что бы среди них можно было выбрать, дозаполнить
 * данные и перевести его на операторский аккаунт»).
 *
 * Здесь — правила без React: секции, подписи строк, поиск, черновик формы и ответ сервера без этой ручки. Экран —
 * TraineePicker.jsx, чей стажёр и кто ждёт — решает сервер (employees/trainees.py).
 */

import { plural } from './employeesPhoneList.js';

/* Сверху — сдавшие аттестацию: обучение они закончили и ждут только аккаунта; на линию без него не выходят (владелец
   17.12.2026). Приглашённые свёрнуты: их больше всех, и многие на обучение ещё не вышли, — а СВ пришёл за теми, кто уже здесь. */
export const TRAINEE_SECTIONS = [
    { key: 'passed', label: 'Сдали аттестацию' },
    { key: 'training', label: 'Учатся' },
    { key: 'other', label: 'Заведены вручную' },
    { key: 'invited', label: 'Приглашены на обучение', folded: true },
];

// Поле поиска нужно, когда список не виден целиком.
export const TRAINEE_SEARCH_FROM = 8;

const KAZAKH = { ә: 'а', ғ: 'г', қ: 'к', ң: 'н', ө: 'о', ұ: 'у', ү: 'у', һ: 'х', і: 'и', ё: 'е' };
export const searchText = (value) => String(value ?? '').toLowerCase()
    .replace(/[әғқңөұүһіё]/g, (letter) => KAZAKH[letter]).replace(/\s+/g, ' ').trim();

/* Все слова запроса — в ФИО, логине или телефоне: «Дарибаев» находит и «Дәрібаев». */
export const traineeMatches = (item, query) => {
    const words = searchText(query).split(' ').filter(Boolean);
    if (!words.length) return true;
    const text = searchText([item?.name, item?.login, item?.draft?.phone].filter(Boolean).join(' '));
    return words.every((word) => text.includes(word));
};

/* Секция стажёра. Сайт обновляется раньше сервера: прежний присылал 'line' («Вышел на линию» без аккаунта) и сдавших держал
   среди тех, кто учится, — обе части и есть «Сдали аттестацию». Незнакомая секция — к заведённым вручную. */
const KNOWN_SECTIONS = new Set(TRAINEE_SECTIONS.map((section) => section.key));
export const sectionOf = (item) => {
    if (item?.section === 'line' || (item?.section === 'training' && item.attestation === 'passed')) return 'passed';
    return KNOWN_SECTIONS.has(item?.section) ? item.section : 'other';
};

/* Список → секции с людьми: [{ key, label, items, folded }]. Пустых нет; порядок внутри — сервера. Единственная секция и
   любая при поиске раскрыты: прятать найденное незачем. */
export const traineeSections = (items, query = '') => {
    const found = (items || []).filter((item) => traineeMatches(item, query));
    const sections = TRAINEE_SECTIONS
        .map((section) => ({
            key: section.key, label: section.label, folded: !!section.folded,
            items: found.filter((item) => sectionOf(item) === section.key),
        }))
        .filter((section) => section.items.length);
    const open = sections.length === 1 || searchText(query) !== '';
    return sections.map((section) => ({ ...section, folded: section.folded && !open }));
};

/* «2026-12-14» → «14.12»; другой год — с годом. */
export const shortDay = (value, now = new Date()) => {
    const match = String(value || '').match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (!match) return '';
    const [, year, month, day] = match;
    return Number(year) === now.getFullYear() ? `${day}.${month}` : `${day}.${month}.${year}`;
};

/* Что сказать о стажёре: when — справа, place — второй строкой (группа обучения, тренер, аттестация; отдел — тому, кто
   смотрит всю компанию), note — янтарём: пришёл по вакансии другого отдела. У сдавших аттестацию об этом говорят сама
   секция и день справа — с него человек ждёт аккаунта. */
export const traineeFacts = (item, { withDepartment = false, now = new Date() } = {}) => {
    const section = sectionOf(item);
    const day = shortDay(item.training_day, now);
    const days = Number(item.days_present) || 0;
    const passedDay = shortDay(item.passed_day, now);
    const when = {
        passed: passedDay ? `ждёт с ${passedDay}` : '',
        training: days ? `${days} ${plural(days, ['день', 'дня', 'дней'])} обучения` : (day ? `учится с ${day}` : ''),
        invited: day ? `обучение ${day}` : '',
    }[section] || '';
    const attestation = { failed: 'аттестация не сдана' }[item.attestation];
    return {
        when,
        // Длинное режется с конца: имя тренера СВ знает и так, аттестацию — нет. У отдела — короткое имя: «СЗоВ».
        place: [withDepartment && String(item.department_name || '').split(' — ')[0], item.training_group, attestation,
            item.trainer_name && `тренер ${item.trainer_name}`].filter(Boolean).join(' · '),
        note: item.other_vacancy && item.vacancy_name ? `вакансия — ${item.vacancy_name}` : '',
    };
};

/* Учётка оператора, которую этому человеку, похоже, уже завели: строка и чем он похож. */
export const sameFacts = (same, now = new Date()) => (same ? {
    title: same.name,
    place: [same.login, same.group_name, same.hire_date && `с ${shortDay(same.hire_date, now)}`].filter(Boolean).join(' · '),
    why: same.by === 'phone' ? 'совпал телефон' : 'совпали фамилия и имя',
} : null);

/* Черновик формы: поля кнопки, поверх них — известное о стажёре. Пустые поля стажёра форму не затирают (СВ у кнопки
   «Добавить оператора» — сам смотрящий); id нет — иначе форма решила бы, что правят сотрудника. */
export const traineeDraft = (base, item) => {
    const known = Object.entries(item?.draft || {}).filter(([key, value]) => key !== 'id' && value !== null && value !== undefined && value !== '');
    return { ...base, ...Object.fromEntries(known), trainee_user_id: item.id, trainee_login: item.login || '' };
};

/* Список не прочитался. Сайт обновляется раньше сервера, и ручки может ещё не быть: предзапрос к ней браузер обрывает без
   ответа, поэтому причину узнаёт probe — простой запрос без заголовков входа (404 — ручки нет). 'blank' — открыть пустую
   форму, как раньше; 'failed' — сказать об ошибке: молча открытая форма снова плодила бы вторые учётки. */
const failurePhase = async (error, probe) => {
    const status = Number(error?.response?.status) || 0;
    if (status === 404 || status === 403) return 'blank';
    if (status) return 'failed';
    try {
        return (await probe())?.status === 404 ? 'blank' : 'failed';
    } catch {
        return 'failed';
    }
};

/* Прочитать список: { phase, items }. 'ready' — есть кого выбирать, 'blank' — стажёров нет, сразу форма, 'failed' — ошибка. */
export const readTrainees = async ({ load, probe, departmentId }) => {
    try {
        const items = await load(departmentId);
        return { phase: items.length ? 'ready' : 'blank', items };
    } catch (error) {
        return { phase: await failurePhase(error, probe), items: [] };
    }
};
