/*
 * Ссылка на доску раздела «Задачи» (владелец 30.11.2026: «сделать ссылку активной
 * … при выборе проекта и при выборе доски»). Адрес повторяет выбор — вкладку,
 * проект, раздел доски и чью доску смотрим, — и ссылка открывает у коллеги то же.
 *
 * Без выбора в ссылке доска открывается по роли (владелец 01.12.2026: «у суперадминов
 * только сделать автовыбранным Все доски, у остальных сотрудников автовыбранный это
 * Моя доска») на любой доске проекта, дальше её меняют фильтром. Выбор в адрес
 * пишется всегда, и «Моя доска» (my), и «Все» (all): умолчание у людей разное, и без
 * метки ссылка открыла бы у коллеги не то, что выбрано. «Моя доска» у каждого своя:
 * по ссылке коллега видит СВОЮ доску в том же проекте. Доска сотрудника — его
 * номером: чужие доски выбирают только админы раздела, остальным такая ссылка
 * откроет их собственную.
 * Проект — ключом (HR), как задача в ?task=HR-125: по ссылке видно, какая доска.
 *
 * Метки свои, с приставкой tasks_: «tab» занят вкладкой вики, и App снимает его
 * в каждом другом разделе. Уход из «Задач» снимает и эти метки — список
 * продублирован в App.jsx (buildAppViewUrl, syncAppViewWithUrl), его сверяет
 * tests/task_board_link.test.mjs.
 */
import {
  TASK_PROJECT_ALL,
  TASK_PROJECT_NONE,
  TASK_SECTION_ALL,
  findProject,
  normalizeProjectValue,
  normalizeSectionValue,
} from './taskProjects.js';

export const TASKS_TAB_PARAM = 'tasks_tab';
export const TASKS_PROJECT_PARAM = 'tasks_project';
export const TASKS_SECTION_PARAM = 'tasks_section';
export const TASKS_BOARD_PARAM = 'tasks_board';
export const TASKS_LINK_PARAMS = [TASKS_TAB_PARAM, TASKS_PROJECT_PARAM, TASKS_SECTION_PARAM, TASKS_BOARD_PARAM];
/* Ссылка на задачу (?view=tasks&task=HR-2 или task_id=N) — только задача, как до 30.11:
   меток доски в ней нет, а пришедшие вместе с задачей не читаются (владелец 30.11:
   «испортилась ссылки на задачах в проектах по типу HR-2 … сохранить как было до»). */
export const TASK_LINK_PARAMS = ['task', 'task_id'];

const EMPTY_LINK = Object.freeze({ tab: '', project: '', section: '', board: '' });

/** В адресе ссылка на задачу? */
export const linksToTask = (searchParams) => TASK_LINK_PARAMS.some((name) => Boolean(searchParams?.get?.(name)));

export const BOARD_SCOPE_MY = 'my';
export const BOARD_SCOPE_ALL = 'all';
/* «Личная доска» в выборе над доской (задача IC-8; владелец 07.12.2026: «по фильтрам пусть
   остаётся как сейчас, но просто добавить личная доска»): своя личная доска — вместо
   выбранного проекта и раздела (boardQuery.js, resolveScopeTarget). */
export const BOARD_SCOPE_PERSONAL = 'personal';
/** С чего открывается доска, когда в ссылке выбора нет: у суперадмина — «Все доски»,
    у остальных — «Моя доска» (владелец 01.12.2026). */
export const defaultBoardScope = (isSuperAdmin = false) => (isSuperAdmin ? BOARD_SCOPE_ALL : BOARD_SCOPE_MY);
const SHARED_SCOPES = new Set([BOARD_SCOPE_MY, 'assigned', BOARD_SCOPE_ALL, BOARD_SCOPE_PERSONAL]);
const PERSON_PREFIX = 'person:';

/**
 * Метки ссылки из адреса — как есть: проверять их не по чему, списков ещё нет.
 * В ссылке на задачу метки доски не читаются: она открывает задачу, а доску
 * человек видит свою, как раньше.
 */
export const readTasksLink = (search) => {
  let params;
  try {
    params = new URLSearchParams(search ?? '');
  } catch (error) {
    params = new URLSearchParams();
  }
  if (linksToTask(params)) return { ...EMPTY_LINK };
  const read = (name) => String(params.get(name) || '').trim();
  return {
    tab: read(TASKS_TAB_PARAM),
    project: read(TASKS_PROJECT_PARAM),
    section: read(TASKS_SECTION_PARAM),
    board: read(TASKS_BOARD_PARAM),
  };
};

/**
 * Доска из ссылки → выбор доски: 'my' | 'assigned' | 'all' | 'personal' | 'person:N'.
 * Без метки (и с непонятной) — умолчание по роли (defaultBoardScope). Номер
 * сотрудника — только тому, кто вправе выбирать чужие доски; ссылка на собственную
 * доску (тот же номер) — это «Моя доска», и её же откроет чужой номер тому, кто
 * чужие доски не выбирает.
 */
export const boardScopeFromLink = (value, { canPickPerson = false, currentUserId = 0, isSuperAdmin = false } = {}) => {
  const raw = String(value ?? '').trim().toLowerCase();
  if (SHARED_SCOPES.has(raw)) return raw;
  if (!/^\d{1,9}$/.test(raw)) return defaultBoardScope(isSuperAdmin);
  const personId = Number(raw);
  if (!canPickPerson || personId <= 0 || personId === Number(currentUserId || 0)) return BOARD_SCOPE_MY;
  return `${PERSON_PREFIX}${personId}`;
};

/** Выбор доски → метка ссылки. Пишется всегда: умолчание у людей разное. '' — выбора нет. */
export const boardScopeToLink = (scope) => {
  const value = String(scope || '');
  if (SHARED_SCOPES.has(value)) return value;
  if (!value.startsWith(PERSON_PREFIX)) return '';
  const personId = Number(value.slice(PERSON_PREFIX.length));
  return Number.isInteger(personId) && personId > 0 ? String(personId) : '';
};

/**
 * Проект из ссылки → значение переключателя. '' — в ссылке проекта нет или
 * такой доски человеку не видно: тогда раздел выбирает доску как обычно.
 */
export const projectFromLink = (value, projects) => {
  const raw = String(value ?? '').trim();
  if (!raw) return '';
  if (raw === TASK_PROJECT_ALL || raw === TASK_PROJECT_NONE) return raw;
  const list = Array.isArray(projects) ? projects : [];
  const code = raw.toUpperCase();
  const match = list.find((project) => String(project?.code || '').toUpperCase() === code)
    || list.find((project) => String(project?.id) === raw);
  return match ? String(match.id) : '';
};

/** Значение переключателя → метка ссылки: ключ доски (HR), «all» или «none». */
export const projectToLink = (projectValue, projects) => {
  const value = normalizeProjectValue(projectValue);
  if (value === TASK_PROJECT_ALL || value === TASK_PROJECT_NONE) return value;
  return String(findProject(projects, value)?.code || '').trim() || value;
};

/** Раздел доски → метка ссылки; «Все разделы» — отсутствие метки. */
export const sectionToLink = (sectionValue) => {
  const value = normalizeSectionValue(sectionValue);
  return value === TASK_SECTION_ALL ? '' : value;
};

/** Записать выбор в URL: пустое значение снимает метку. */
export const applyTasksLink = (url, { tab = '', project = '', section = '', board = '' } = {}) => {
  const values = {
    [TASKS_TAB_PARAM]: tab,
    [TASKS_PROJECT_PARAM]: project,
    [TASKS_SECTION_PARAM]: section,
    [TASKS_BOARD_PARAM]: board,
  };
  Object.entries(values).forEach(([name, value]) => {
    const text = String(value || '').trim();
    if (text) url.searchParams.set(name, text);
    else url.searchParams.delete(name);
  });
  return url;
};

/** Снять все метки доски — ссылка на задачу остаётся только задачей. */
export const stripTasksLink = (url) => applyTasksLink(url, EMPTY_LINK);
