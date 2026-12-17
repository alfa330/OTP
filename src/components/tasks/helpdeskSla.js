/*
 * SLA заявки в IT по ТЗ IC-4 §4 (task.it_sla) — таймер на доске и блок в карточке заявки.
 * Владелец 03.12.2026: «SLA нужно сделать обязательно… Надо расположить все удобно и понятно».
 * Счёт тот же, что it_tickets/sla.py и it_tickets/workflow.py на сервере: Disaster и High —
 * круглосуточно, Medium и Low — в часы IT 9:00–21:00; жёлтый — осталось 25 % срока и меньше,
 * красный — просрочено. Даты сервер отдаёт местным временем без пояса (как due_at).
 */
export const SLA_MINUTES = Object.freeze({
  Disaster: [10, 60, 240],
  High: [15, 120, 480],
  Medium: [60, null, 720],
  Low: [240, null, 2160],
});
export const SLA_UPDATE_EVERY = Object.freeze({
  Disaster: 'каждые 30 мин',
  High: 'каждый час',
  Medium: 'при изменении',
  Low: 'при изменении',
});
export const SLA_PAUSE_REASONS = Object.freeze([
  { value: 'user', label: 'Ждём пользователя' },
  { value: 'supplier', label: 'Ждём поставщика' },
  { value: 'approval', label: 'Ждём согласования' },
]);
export const pauseReasonLabel = (value) => SLA_PAUSE_REASONS.find((item) => item.value === value)?.label || 'Ожидание';
/** Уровни ТЗ от самого срочного — для «Изменить уровень» в блоке SLA. */
export const SLA_LEVELS = Object.freeze(['Disaster', 'High', 'Medium', 'Low']);
/** Пауза готова: причина выбрана, у «ждём пользователя» — и вопрос заявителю написан (ТЗ §9). */
export const slaPauseReady = (reason, comment) => (
  Boolean(reason) && (reason !== 'user' || Boolean(String(comment || '').trim()))
);
/** Сервер умеет «Изменить уровень» — отдаёт историю уровня (поле level_from, пусть и пустое). */
export const slaSupportsRelevel = (sla) => Boolean(sla) && Object.prototype.hasOwnProperty.call(sla, 'level_from');
/** Смена уровня готова: другой уровень и комментарий для заявителя (ТЗ §9: «с комментарием IT»). */
export const slaRelevelReady = (current, next, note) => (
  SLA_LEVELS.includes(next) && next !== current && Boolean(String(note || '').trim())
);

const STAGES = [
  ['response', 'Реакция', 'response_due', 'taken_at', 0],
  ['restore', 'Восстановить работу', 'restore_due', 'restored_at', 1],
  ['solve', 'Решить полностью', 'solve_due', 'resolved_at', 2],
];
const WARN_SHARE = 0.25;
const DAY_MS = 24 * 60 * 60 * 1000;

const aroundTheClock = (level) => level === 'Disaster' || level === 'High';
export const slaCountsWorkHours = (level) => !aroundTheClock(level);

export const parseSlaDate = (value) => {
  if (!value) return null;
  const parsed = value instanceof Date ? value : new Date(value);
  return Number.isNaN(parsed.getTime()) ? null : parsed;
};

const midnight = (date) => new Date(date.getFullYear(), date.getMonth(), date.getDate());
// Минуты от 9:00 этого дня, зажатые в смену 0…720.
const shiftPosition = (date) => {
  const opening = new Date(date.getFullYear(), date.getMonth(), date.getDate(), 9, 0, 0, 0);
  return Math.min(720, Math.max(0, (date - opening) / 60000));
};

/** Сколько минут отсчёта уровня между start и end (как workflow.elapsed_minutes). */
export function elapsedMinutes(start, end, level) {
  if (end < start) return -elapsedMinutes(end, start, level);
  if (aroundTheClock(level)) return (end - start) / 60000;
  const days = Math.round((midnight(end) - midnight(start)) / DAY_MS);
  return days * 720 + shiftPosition(end) - shiftPosition(start);
}

/** Сроки заявки на «сейчас» — те же поля и состояния, что it_tickets/sla.stage_states. */
export function slaStages(sla, now = new Date()) {
  if (!sla?.level || !SLA_MINUTES[sla.level]) return [];
  const level = sla.level;
  const pausedAt = parseSlaDate(sla.paused_at);
  const restoredOrSolved = parseSlaDate(sla.restored_at) || parseSlaDate(sla.resolved_at);
  const out = [];
  STAGES.forEach(([key, label, dueField, doneField, index]) => {
    const due = parseSlaDate(sla[dueField]);
    if (!due) return;
    const doneAt = key === 'restore' ? restoredOrSolved : parseSlaDate(sla[doneField]);
    const budget = SLA_MINUTES[level][index] || 0;
    let state;
    let left = null;
    if (doneAt) {
      state = doneAt <= due ? 'done' : 'late';
    } else {
      left = Math.round(elapsedMinutes(pausedAt || now, due, level));
      if (pausedAt) state = 'paused';
      else if (left < 0) state = 'overdue';
      else if (budget && left <= budget * WARN_SHARE) state = 'warn';
      else state = 'running';
    }
    out.push({ key, label, due, doneAt, left, budget, state });
  });
  return out;
}

/** Ближайший невыполненный срок — по нему таймер на карточке. */
export const slaCurrent = (stages) => stages.find((stage) => stage.state !== 'done' && stage.state !== 'late') || null;

/** «45 мин», «1 ч 10 мин», «2 ч», «1 д 3 ч»; просрочка — со знаком минус. */
export function formatSlaMinutes(minutes) {
  const value = Math.round(Math.abs(Number(minutes) || 0));
  const sign = minutes < 0 ? '−' : '';
  if (value < 60) return `${sign}${value} мин`;
  if (value < 24 * 60) {
    const hours = Math.floor(value / 60);
    const rest = value % 60;
    return `${sign}${hours} ч${rest ? ` ${rest} мин` : ''}`;
  }
  const days = Math.floor(value / (24 * 60));
  const hours = Math.floor((value % (24 * 60)) / 60);
  return `${sign}${days} д${hours ? ` ${hours} ч` : ''}`;
}

const pad = (value) => String(value).padStart(2, '0');
/** «14:26» сегодня, «04.12 10:05» в другой день. */
export function formatSlaMoment(date, now = new Date()) {
  if (!date) return '';
  const time = `${pad(date.getHours())}:${pad(date.getMinutes())}`;
  return midnight(date).getTime() === midnight(now).getTime() ? time : `${pad(date.getDate())}.${pad(date.getMonth() + 1)} ${time}`;
}

const OPEN_STATUSES = new Set(['assigned', 'in_progress', 'returned']);
/** Таймер вместо обычного срока — у открытой заявки с SLA. */
/* Неактуальная заявка (снята с доски, 17.12.2026) таймер не показывает: напоминания о
   сроках по ней тоже не идут (it_tickets/notices.py). */
export const slaShowsTimer = (task) => Boolean(task?.it_sla?.level) && OPEN_STATUSES.has(task?.status)
  && !task?.irrelevant;

/** Метка таймера на карточке доски: { text, tone, title } или null. */
export function slaChip(task, now = new Date()) {
  if (!slaShowsTimer(task)) return null;
  const sla = task.it_sla;
  const stage = slaCurrent(slaStages(sla, now));
  if (!stage) return null;
  const dueText = formatSlaMoment(stage.due, now);
  const mode = slaCountsWorkHours(sla.level) ? ' (в часы 9–21)' : '';
  if (stage.state === 'paused') {
    return {
      text: 'пауза',
      tone: 'paused',
      title: `Ожидание: ${pauseReasonLabel(sla.pause_reason)} — таймер стоит. ${stage.label}: осталось ${formatSlaMinutes(stage.left)}${mode}`,
    };
  }
  const tone = stage.state === 'overdue' ? 'overdue' : stage.state === 'warn' ? 'warn' : 'ok';
  const title = stage.state === 'overdue'
    ? `${stage.label}: просрочено на ${formatSlaMinutes(-stage.left)}${mode}, срок был ${dueText}`
    : `${stage.label}: осталось ${formatSlaMinutes(stage.left)}${mode}, до ${dueText}`;
  return { text: formatSlaMinutes(stage.left), tone, title };
}

/** Ближайший невыполненный срок для «Сначала важные» (тот же ключ, что importance_sla_sql). */
export function slaNextDue(task) {
  const sla = task?.it_sla;
  if (!sla?.level) return null;
  if (!sla.taken_at && sla.response_due) return parseSlaDate(sla.response_due);
  if (!sla.restored_at && !sla.resolved_at && sla.restore_due) return parseSlaDate(sla.restore_due);
  if (!sla.resolved_at && sla.solve_due) return parseSlaDate(sla.solve_due);
  return null;
}
