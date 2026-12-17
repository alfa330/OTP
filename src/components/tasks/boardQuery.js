/*
 * Что именно доска просит у сервера: колонка, доска сотрудника, порядок, порция.
 *
 * Вынесено из TaskBoardWorkspace.jsx отдельным модулем, чтобы это можно было
 * гонять тестами: ровно здесь живёт правило «у каждой колонки свой срез»,
 * и ошибка в нём выглядит как «во всех колонках одно и то же».
 */

// Расширение в пути обязательно: этот модуль гоняется тестами через node --test,
// а там ESM не достраивает '.js' сам, в отличие от сборки Vite.
import { projectQueryParams, sectionQueryParams } from './taskProjects.js';
import { BOARD_SCOPE_PERSONAL } from './taskBoardLink.js';

/** Колонка доски = свой срез статусов. Порядок ключей совпадает с BOARD_COLUMNS.
    Неактуальные (17.12.2026) стоят только в своей колонке — статус у них прежний,
    поэтому остальные колонки отсекают их явно, не надеясь на умолчание сервера. */
export const BOARD_COLUMN_QUERY = {
  todo:       { status: 'assigned', backlog: 'exclude', irrelevant: 'exclude' },
  backlog:    { backlog: 'only', irrelevant: 'exclude' },
  progress:   { status: 'in_progress', backlog: 'exclude', irrelevant: 'exclude' },
  returned:   { status: 'returned', backlog: 'exclude', irrelevant: 'exclude' },
  review:     { status: 'completed', backlog: 'exclude', irrelevant: 'exclude' },
  done:       { status: 'accepted', backlog: 'exclude', irrelevant: 'exclude' },
  irrelevant: { irrelevant: 'only' },
};

/**
 * Пришла ли колонка «Неактуальные» от сервера, который её знает. Сайт выезжает
 * раньше сервера: старый сервер параметр irrelevant молча пропустит и отдаст в
 * колонку все задачи подряд. Новый называет срез (irrelevant_filter) — без него
 * колонку считаем пустой.
 */
export const irrelevantColumnServed = (data) => data?.irrelevant_filter === 'only';

/**
 * Сколько карточек подгружать за раз: в канбане — в каждую колонку, в бэклоге и
 * таймлайне — на страницу. Настройка клиентская, но сервер режет по своему потолку.
 */
export const BOARD_CHUNK_SIZES = [20, 40, 60];
export const DEFAULT_BOARD_CHUNK = 20;

export const normalizeBoardChunk = (value) => {
  const parsed = Number(value);
  return BOARD_CHUNK_SIZES.includes(parsed) ? parsed : DEFAULT_BOARD_CHUNK;
};

/**
 * Чьи задачи просим: «Мои» / «На мне» / доска сотрудника («Все» — без фильтра),
 * на какой доске проекта и в каком её разделе (задача #401).
 * Общее у доски и выгрузки: в Excel должен уехать ровно тот же охват, что виден
 * на экране, поэтому охват описан один раз.
 */
export const scopeQueryParams = (scope, projectId = null, sectionId = null) => {
  const params = { ...projectQueryParams(projectId), ...sectionQueryParams(sectionId) };
  if (scope === 'my') return { ...params, mine: 'any' };
  if (scope === 'assigned') return { ...params, mine: 'assignee' };
  if (String(scope || '').startsWith('person:')) {
    return {
      ...params,
      person_id: Number(String(scope).slice('person:'.length) || 0),
      person_scope: 'any',
    };
  }
  return params;
};

/**
 * Что на самом деле открыть: «Личная доска» в выборе над доской (IC-8) — это своя
 * личная доска вместо выбранного проекта и раздела, все её задачи. Своей доски ещё нет
 * (старый сервер её не прислал) — как «Моя доска».
 */
export const resolveScopeTarget = ({ scope, projectId = null, sectionId = null, personalBoardId = null }) => {
  if (scope !== BOARD_SCOPE_PERSONAL) return { scope, projectId, sectionId };
  if (!personalBoardId) return { scope: 'my', projectId, sectionId };
  return { scope: 'all', projectId: String(personalBoardId), sectionId: 'all' };
};

export const boardQueryParams = ({
  scope, mode, sort, column, limit, offset, projectId = null, sectionId = null, withSummary = true,
}) => {
  const params = { limit, offset };
  // Сводка стоит семи агрегатов по всей базе — просим её один раз на загрузку доски.
  if (!withSummary) params.summary = 0;
  // Важность сортирует сервер: иначе в выборку попали бы просто самые свежие,
  // а «критичные» из хвоста наверх бы не поднялись.
  if (sort === 'importance') params.sort = 'importance';
  if (column && BOARD_COLUMN_QUERY[column]) Object.assign(params, BOARD_COLUMN_QUERY[column]);
  else if (mode === 'backlog') params.backlog = 'only';
  return Object.assign(params, scopeQueryParams(scope, projectId, sectionId));
};
