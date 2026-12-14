/*
 * Причина переноса срока (IC-8, ТЗ §12; владелец 14.12.2026: «спрашивать причину, когда
 * срок переносят позже — да, обязательно»). Перенос — срок был, и его сдвинули позже
 * больше чем на минуту или сняли. Тогда сервер без причины не примет правку
 * (DUE_REASON_REQUIRED, db/tasks.py _task_require_due_reason), поэтому форма правки,
 * быстрая правка закреплённой и поповер срока на доске спрашивают её заранее.
 * Причина встаёт в «Историю» карточки: было → стало, кто и когда.
 */

export const DUE_REASON_ISSUE = 'Укажите причину переноса срока';
export const DUE_REASON_MAX = 500;

/** Сдвиг меньше минуты — не перенос: поле срока знает его с точностью до минуты. */
const TOLERANCE_MS = 59 * 1000;

const timeOf = (value) => {
  if (!value) return null;
  const ms = new Date(value).getTime();
  return Number.isFinite(ms) ? ms : null;
};

/** Перенос между двумя сроками (строки поля или ISO): был, а стал позже или пустым. */
export const isDuePostponed = (before, after) => {
  const was = timeOf(before);
  if (was === null) return false;
  if (!after) return true;
  const now = timeOf(after);
  return now !== null && now - was > TOLERANCE_MS;
};

/**
 * Перенос в форме задачи. У повторяющейся задачи (isRegulation + repeatFrom) срок —
 * смещение от начала повтора, правило расписания, а не перенос обязательства:
 * причину там не спрашиваем.
 */
export const deadlinePostponedInForm = (values) => {
  if (values?.isRegulation && values?.repeatFrom) return false;
  const before = String(values?.initialDueAt || '');
  const after = String(values?.dueAt || '');
  if (!before || before === after) return false;
  return isDuePostponed(before, after);
};

/** «Чего не хватает» формы: причина переноса пустая. */
export const dueReasonIssues = (values) => (
  deadlinePostponedInForm(values) && !String(values?.dueReason || '').trim()
    ? [{ key: 'dueReason', text: DUE_REASON_ISSUE }]
    : []
);
