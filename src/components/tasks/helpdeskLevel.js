/*
 * Уровень заявки в IT по ТЗ IC-4 (tasks.it_level): Disaster, High, Medium, Low — от высшего
 * к низшему. Считает сервер, когда заявку подают с категорией (it_tickets/helpdesk.ticket_plan).
 * ТЗ §8: «метка Disaster красная, High оранжевая, Medium синяя, Low серая» — цветами меток
 * нашей доски: розовой (как «Критичная»), янтарной (как «Срочная»), синей и серой.
 * Владелец 03.12.2026: «Надо что бы уровни опасности тоже отображались, в тз это указано».
 */
export const IT_LEVELS = Object.freeze(['Disaster', 'High', 'Medium', 'Low']);

export const IT_LEVEL_META = Object.freeze({
  Disaster: {
    label: 'Disaster', rank: 0, badge: 'tv-badge-rose', dot: '#e11d48',
    hint: 'Disaster — полная остановка: не работает весь офис. Решение — 4 часа, круглосуточно.',
  },
  High: {
    label: 'High', rank: 1, badge: 'tv-badge-amber', dot: '#f59e0b',
    hint: 'High — критический: не работает линия, направление или отдел. Решение — 8 часов, круглосуточно.',
  },
  Medium: {
    label: 'Medium', rank: 2, badge: 'tv-badge-blue', dot: '#3b82f6',
    hint: 'Medium — важный: больше 3 рабочих мест или узкий специалист. Решение — 12 рабочих часов (9:00–21:00).',
  },
  Low: {
    label: 'Low', rank: 3, badge: 'tv-badge-gray', dot: '#94a3b8',
    hint: 'Low — желательный: 1–3 рабочих места, есть обходной путь. Решение — 36 рабочих часов (9:00–21:00).',
  },
});

/** Шкала уровня на карточке доски — четыре полоски по росту, как индикатор сигнала: сколько
 *  закрашено (Disaster — 4, High — 3, Medium — 2, Low — 1). Владелец 03.12.2026: подпись словом
 *  перегружала карточку — «поменять уровни на какие то иконки или шкалу». */
export const LEVEL_BARS = 4;
export const levelBars = (level) => {
  const meta = IT_LEVEL_META[level];
  const filled = meta ? LEVEL_BARS - meta.rank : 0;
  return Array.from({ length: LEVEL_BARS }, (_, index) => index < filled);
};

/** Уровень задачи или null: у задач не из заявки с категорией его нет. */
export const itLevelOf = (task) => (
  Object.prototype.hasOwnProperty.call(IT_LEVEL_META, task?.it_level) ? task.it_level : null
);

const PRIORITY_RANK = Object.freeze({ critical: 0, urgent: 1, normal: 2 });

/** Важность для «Сначала важные»: у заявки — её уровень (0–3), у прочих задач — срочность (0–2).
 *  Тот же порядок, что CASE в db/tasks.py (get_tasks_for_requester, sort=importance). */
export const importanceRank = (task) => {
  const level = itLevelOf(task);
  if (level) return IT_LEVEL_META[level].rank;
  return PRIORITY_RANK[task?.priority] ?? PRIORITY_RANK.normal;
};
