/*
 * Короткая ссылка на задачу (владелец 30.11.2026: «чтобы ссылка не была такой
 * длинной, главный момент — номер задачи должен быть в конце ссылки, чтобы она
 * была максимально заметной»): https://icorehub.kz/?task=HR-2, у задачи без
 * проекта — ?task_id=N. Ни меток доски, ни view: раздел «Задачи» приложение
 * узнаёт по самой метке задачи (viewFromSearchParams).
 *
 * Модуль без зависимостей: его читает App.jsx до загрузки раздела.
 */

export const TASK_KEY_PARAM = 'task';
export const TASK_ID_PARAM = 'task_id';

/** Раздел из адреса: view, а без него ссылка на задачу — это «Задачи». */
export const viewFromSearchParams = (searchParams) => {
  const view = String(searchParams?.get?.('view') || '').trim();
  if (view) return view;
  const linksTask = String(searchParams?.get?.(TASK_KEY_PARAM) || '').trim()
    || String(searchParams?.get?.(TASK_ID_PARAM) || '').trim();
  return linksTask ? 'tasks' : '';
};

/** Ссылка на задачу: адрес портала и одна метка — номер задачи в самом конце. */
export const buildShortTaskLink = (href, { key = '', id = 0 } = {}) => {
  const base = new URL(href);
  const link = new URL(`${base.origin}${base.pathname}`);
  if (key) link.searchParams.set(TASK_KEY_PARAM, key);
  else link.searchParams.set(TASK_ID_PARAM, String(id));
  return link.toString();
};
