/*
 * Открыть задачу по ссылке: ?view=tasks&task_id=N из Telegram, переход из
 * колокола, клик по закреплённой задаче — всё это один и тот же focusTaskRequest,
 * и раздел обязан открыть карточку, где бы задача ни лежала.
 *
 * Правила вынесены отдельным модулем, потому что ломается здесь не отрисовка, а
 * ПОРЯДОК. Наборы раздела («мои», страница списка, задачи сотрудника) приезжают
 * несколькими ответами, эффект перезапускается на каждый из них, а запрос за
 * самой задачей идёт вдогонку — и решение «открыть / сходить за задачей /
 * промолчать» невозможно проверить тестом, не отделив его от эффекта.
 *
 * Два счётчика вместо одного — суть правила:
 *   handled — ссылка ОТРАБОТАНА, карточку открыли. Закрыл человек — не открываем
 *             заново, сколько бы раз наборы ни обновились;
 *   fetched — запрос за задачей уже ушёл. Второй раз не идём, но и «отработанной»
 *             ссылку не считаем: ответ может не прийти или прийти пустым, а
 *             задача — догрузиться в наборах раздела.
 */

const normalizeId = (value) => Number(value || 0);
/* Ключ задачи проекта (?task=HR-125, задача #401) — тот же шаблон, что в
   taskProjects.js; продублирован, чтобы модуль оставался листом для node --test. */
const normalizeKey = (value) => {
  const match = /^\s*#?([A-Za-z][A-Za-z0-9]{1,9})-(\d{1,9})\s*$/.exec(String(value ?? ''));
  return match && Number(match[2]) > 0 ? `${match[1].toUpperCase()}-${Number(match[2])}` : '';
};

/** Задача из любого загруженного набора раздела: наборы приезжают вразнобой. */
export const findFocusTask = (taskId, pools = [], taskKey = '') => {
  const normalizedTaskId = normalizeId(taskId);
  const normalizedKey = normalizeKey(taskKey);
  if (!normalizedTaskId && !normalizedKey) return null;
  for (const pool of pools) {
    if (!Array.isArray(pool)) continue;
    const found = pool.find((task) => (normalizedTaskId
      ? normalizeId(task?.id) === normalizedTaskId
      : normalizeKey(task?.key) === normalizedKey));
    if (found) return found;
  }
  return null;
};

/**
 * Что делать с текущим focusTaskRequest: 'open' — карточка уже в наборах,
 * 'fetch' — идти за ней на сервер, 'idle' — делать нечего.
 */
export const planTaskFocus = ({
  request = null,
  handledRequestId = 0,
  fetchedRequestId = 0,
  pools = [],
} = {}) => {
  const requestId = normalizeId(request?.requestId);
  const taskId = normalizeId(request?.taskId);
  // Ссылка по ключу: номер задачи неизвестен, пока её не нашли. Ключ из набора
  // раздела — не точный «старый» ключ перенесённой задачи, такую найдёт сервер.
  const taskKey = taskId ? '' : normalizeKey(request?.taskKey);
  const idle = { kind: 'idle', requestId, taskId, taskKey, task: null };
  if (!requestId || (!taskId && !taskKey)) return idle;
  if (normalizeId(handledRequestId) === requestId) return idle;

  const task = findFocusTask(taskId, pools, taskKey);
  if (task) return { kind: 'open', requestId, taskId: normalizeId(task.id), taskKey, task };

  if (normalizeId(fetchedRequestId) === requestId) return idle;
  return { kind: 'fetch', requestId, taskId, taskKey, task: null };
};

/**
 * Пришёл ответ на запрос за задачей. Пока он шёл, наборы раздела могли
 * догрузиться (эффект перезапустился и открыл карточку сам), а ссылка — сменить
 * задачу: и то и другое делает этот ответ ненужным.
 */
export const shouldOpenFetchedTask = ({
  task = null,
  requestId = 0,
  handledRequestId = 0,
  fetchedRequestId = 0,
} = {}) => {
  const normalizedRequestId = normalizeId(requestId);
  if (!task || !normalizedRequestId) return false;
  if (normalizeId(fetchedRequestId) !== normalizedRequestId) return false;
  return normalizeId(handledRequestId) !== normalizedRequestId;
};

/**
 * Переход из колокола в «Задачи» по строке заявки на доску (01.12.2026).
 * Цель строки — не номер задачи, а (notifications/sources.py):
 *   'boards:requests' — окно «Доски» на ждущих заявках (руководителю доски);
 *   'boards:join'     — окно «Доски» на «Попросить доступ» (заявку отклонили);
 *   'project:<id>'    — сама доска: доступ к ней открыт.
 * Возвращает часть focusTaskRequest ({ boards: 'manage' | 'join' } | { projectId })
 * или null — цель не про доски (номер задачи разбирает planTaskFocus).
 */
export const taskBellFocus = (target) => {
  const raw = String(target ?? '').trim();
  if (raw === 'boards:requests') return { boards: 'manage' };
  if (raw === 'boards:join') return { boards: 'join' };
  const match = /^project:(\d{1,9})$/.exec(raw);
  return match && Number(match[1]) > 0 ? { projectId: Number(match[1]) } : null;
};
