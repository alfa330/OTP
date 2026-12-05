/*
 * Поиск и фильтр по отделам во вкладке «Линии» (владелец 05.12.2026: «К табу Линии нужно добавить возможность поиск и
 * фильтрацию по отделам»). Без React — правила проверяются node-тестом (tests/dial_list_lines_filter.test.mjs).
 *
 * Отдел линии — отдел сотрудника iCORE на ней (home_department с сервера). Старый сервер даёт отдел только «гостям»
 * (department_name), а свой сотрудник на линиях отдела — всегда из отдела-хозяина линий: его название передаёт панель
 * (ownDepartment). Линия без сотрудника — «Свободные линии». Поиск — по словам: каждое слово должно найтись в номере
 * линии, ФИО, логине, имени и почте в Binotel или отделе (регистр и «ё» не важны).
 */

export const ALL_DEPARTMENTS = '';
export const FREE_LINES = '__free__';
const NO_DEPARTMENT = 'Без отдела';

const fold = (value) => String(value ?? '').toLowerCase().replace(/ё/g, 'е').replace(/\s+/g, ' ').trim();

/** Отдел сотрудника на линии; '' — линия свободна. ownDepartment — отдел-хозяин линий (свой сотрудник у старого
    сервера). Сотрудник без отдела — «Без отдела». */
export const lineDepartment = (line, ownDepartment = '') => {
    const user = line?.icore_user;
    if (!user) return '';
    const fallback = user.guest ? user.department_name : ownDepartment;
    return String(user.home_department || fallback || '').trim() || NO_DEPARTMENT;
};

/** Варианты фильтра: «Все отделы», отделы по числу линий (больше — выше), «Свободные линии». С числом в подписи. */
export const departmentOptions = (lines, ownDepartment = '') => {
    const list = Array.isArray(lines) ? lines : [];
    const counts = new Map();
    let free = 0;
    for (const line of list) {
        const name = lineDepartment(line, ownDepartment);
        if (!name) {
            free += 1;
            continue;
        }
        counts.set(name, (counts.get(name) || 0) + 1);
    }
    const departments = [...counts.entries()]
        .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], 'ru'))
        .map(([name, count]) => ({ value: name, label: `${name} · ${count}` }));
    return [
        { value: ALL_DEPARTMENTS, label: `Все отделы · ${list.length}` },
        ...departments,
        ...(free ? [{ value: FREE_LINES, label: `Свободные линии · ${free}` }] : []),
    ];
};

/** Подходит ли линия под строку поиска: каждое слово — в номере, ФИО, логине, Binotel или отделе. */
export const lineMatches = (line, query, ownDepartment = '') => {
    const words = fold(query).split(' ').filter(Boolean);
    if (!words.length) return true;
    const user = line?.icore_user || {};
    const binotel = line?.binotel_employee || {};
    const haystack = fold([
        line?.internal_number, user.name, user.login, user.login ? `@${user.login}` : '', binotel.name, binotel.email,
        lineDepartment(line, ownDepartment),
    ].join(' '));
    return words.every((word) => haystack.includes(word));
};

/** Линии под поиск и выбранный отдел (ALL_DEPARTMENTS — все, FREE_LINES — без сотрудника). */
export const filterLines = (lines, { query = '', department = ALL_DEPARTMENTS, ownDepartment = '' } = {}) => (
    Array.isArray(lines) ? lines : []).filter((line) => {
    if (department === FREE_LINES) {
        if (line?.icore_user) return false;
    } else if (department && lineDepartment(line, ownDepartment) !== department) {
        return false;
    }
    return lineMatches(line, query, ownDepartment);
});

/** Включён ли поиск или фильтр: тогда «Всем» в режиме линий действует только на показанных. */
export const filterActive = ({ query = '', department = ALL_DEPARTMENTS } = {}) => Boolean(fold(query) || department);

/** Кого переключать кнопкой «Показанным»: сотрудники iCORE на показанных линиях (как «Всем» — все занятые линии,
    и на линии автоинформатора, если туда посадили человека). */
export const shownOperatorIds = (lines) => [...new Set((Array.isArray(lines) ? lines : [])
    .filter((line) => line?.icore_user && line.icore_user.id != null)
    .map((line) => Number(line.icore_user.id)))];
