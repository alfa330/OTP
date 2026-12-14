/*
 * Вкладка «Аналитика» раздела «Задачи» (IC-8, ТЗ §11–12): подписи, периоды, формат
 * чисел и параметры запроса. Сами показатели считает сервер (task_analytics.py) —
 * здесь только показ. Перенесено из ветки IC-8 (orgUi.js) без оргструктуры.
 */

/** Период отчёта; «Свой период» — двумя датами. */
export const ANALYTICS_PERIODS = [
  { value: '7', label: '7 дней' },
  { value: '30', label: '30 дней' },
  { value: '90', label: 'Квартал' },
  { value: '365', label: 'Год' },
  { value: 'custom', label: 'Свой период' },
];

/** «Считать по» — какая дата задачи кладёт её в период (ТЗ §12). */
export const ANALYTICS_BASES = [
  { value: 'created', label: 'Дате постановки' },
  { value: 'due', label: 'Сроку' },
  { value: 'completed', label: 'Дате завершения' },
  { value: 'activity', label: 'Активности' },
];

export const BASIS_HINT = 'Какая дата кладёт задачу в период: постановка, срок, сдача или любое событие '
  + '(смена статуса, перенос срока). Для оценки обязательств — «по сроку»: так видны и задачи, '
  + 'поставленные раньше периода.';

export const STATUS_OPTIONS = [
  { value: 'new', label: 'Новые' },
  { value: 'backlog', label: 'Бэклог' },
  { value: 'in_progress', label: 'В работе' },
  { value: 'on_review', label: 'На проверке' },
  { value: 'done', label: 'Завершённые' },
];

/** Четыре главных показателя сверху; остальные — в «Все показатели»
    (владелец 04.12.2026: одиннадцать карточек на одном экране — перебор). */
export const HEADLINE_METRICS = ['total', 'done', 'overdue', 'on_time_rate'];

/** Как считается показатель — одной фразой для «i» (методика ТЗ §12). */
export const METRIC_HINTS = {
  total: 'Задачи, попавшие в период по выбранной дате.',
  done: 'Принятые постановщиком задачи.',
  overdue: 'Срок прошёл, а исполнитель ещё не сдал. Сданное на проверку просроченным не считается.',
  on_time_rate: 'Принятые задачи, сданные на проверку не позже срока, из всех принятых со сроком. '
    + 'Сравнивается время сдачи: долгая приёмка исполнителю не вредит.',
  on_time_initial_rate: 'То же, но против первого срока задачи. Первый срок записывается с 14.12.2026 — '
    + 'у старых задач его нет.',
  open_overdue_rate: 'Просроченные из незданных задач со сроком.',
  completion_rate: 'Принятые из всех задач периода.',
  avg_work: 'Время от «взял в работу» до сдачи, с доработками; ожидание проверки не входит.',
  avg_cycle: 'От постановки до окончательной приёмки.',
  avg_late: 'Насколько в среднем вышли за срок: открытые просроченные — на сейчас, принятые — на момент сдачи.',
  first_pass_rate: 'Принятые без единого возврата на доработку.',
  postponed: 'Задачи, срок которых сдвигали позже или снимали (учёт — с 14.12.2026).',
  effort_delta: 'Факт из отчётов минус оценка — по задачам, где есть и то и другое.',
  regular_on_time_rate: 'Повторяющиеся задачи с наступившим сроком, сданные вовремя.',
};

/** «Больше — лучше» у показателя: для цвета разницы с прошлым периодом. */
export const METRIC_GOOD_DIRECTION = {
  done: 1, done_on_time: 1, completion_rate: 1, on_time_rate: 1, on_time_initial_rate: 1, first_pass_rate: 1,
  regular_on_time_rate: 1,
  overdue: -1, done_late: -1, open_overdue_rate: -1, avg_work: -1, avg_cycle: -1, avg_late: -1, returns: -1,
  postponed: -1, postponements: -1, no_deadline: -1, awaiting_review: -1, awaiting_my_review: -1,
  avg_review_wait: -1,
};

export const GROUPS = [
  { value: 'boards', label: 'По доскам' },
  { value: 'people', label: 'По сотрудникам' },
  { value: 'departments', label: 'По отделам' },
  { value: 'directions', label: 'По направлениям' },
];

export const GROUP_NAME_HEADERS = {
  boards: 'Доска', people: 'Сотрудник', departments: 'Отдел', directions: 'Направление',
};

export const PEOPLE_HINT = 'Соисполнитель учитывается у каждого исполнителя, поэтому сумма строк может быть больше «Всего».';
export const DIRECTIONS_HINT = 'Внутренние — поставили и делают ваши подразделения; входящие — делают ваши, поставили '
  + 'другие; исходящие — ваши поставили другим; внешние — на ваших досках между людьми других подразделений.';

const pad = (value) => String(value).padStart(2, '0');

export const isoDay = (date) => `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;

/** «2026-12-03» или ISO-время → «03.12.2026»; пусто — ''. */
export const formatDay = (value) => {
  if (!value) return '';
  const match = String(value).match(/^(\d{4})-(\d{2})-(\d{2})/);
  return match ? `${match[3]}.${match[2]}.${match[1]}` : String(value);
};

/** Период «последние N дней» до сегодня включительно. */
export const lastDaysRange = (days, now = new Date()) => {
  const end = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const start = new Date(end);
  start.setDate(start.getDate() - (Number(days) - 1));
  return { from: isoDay(start), to: isoDay(end) };
};

/** Минуты → «45 мин», «2 ч 15 мин», «3 дн 4 ч». */
export const formatMinutes = (value) => {
  const minutes = Math.round(Number(value));
  if (!Number.isFinite(minutes)) return '';
  const sign = minutes < 0 ? '−' : '';
  const abs = Math.abs(minutes);
  if (abs < 60) return `${sign}${abs} мин`;
  const hours = Math.floor(abs / 60);
  if (hours < 48) {
    const rest = abs % 60;
    return `${sign}${hours} ч${rest ? ` ${rest} мин` : ''}`;
  }
  const days = Math.floor(hours / 24);
  const restHours = hours % 24;
  return `${sign}${days} дн${restHours ? ` ${restHours} ч` : ''}`;
};

/** Значение показателя словами; null — «Нет данных» (ТЗ §12: нулевой знаменатель). */
export const formatMetricValue = (metric) => {
  const value = metric?.value;
  if (value === null || value === undefined) return 'Нет данных';
  if (metric.unit === 'percent') return `${String(value).replace('.', ',')} %`;
  if (metric.unit === 'minutes') return formatMinutes(value);
  return String(value);
};

/** Разница с прошлым периодом: { text, tone } — tone 'up' (лучше) / 'down' (хуже) / ''. */
export const metricDelta = (metric) => {
  const delta = metric?.delta;
  if (delta === null || delta === undefined || Number(delta) === 0) return { text: '', tone: '' };
  const good = METRIC_GOOD_DIRECTION[metric.key] || 0;
  const tone = good === 0 ? '' : ((delta > 0) === (good > 0) ? 'up' : 'down');
  let body;
  if (metric.unit === 'percent') body = `${String(Math.abs(delta)).replace('.', ',')} п.п.`;
  else if (metric.unit === 'minutes') body = formatMinutes(Math.abs(delta));
  else body = String(Math.abs(delta));
  return { text: `${delta > 0 ? '▲' : '▼'} ${body}`, tone };
};

/** Сколько фильтров задано — число на кнопке «Фильтры». */
export const countFilters = (filters) => ['projectIds', 'departmentIds', 'personIds', 'statuses']
  .reduce((sum, key) => sum + ((filters?.[key] || []).length ? 1 : 0), 0);

export const EMPTY_FILTERS = Object.freeze({ projectIds: [], departmentIds: [], personIds: [], statuses: [] });

/** Параметры запроса /api/tasks/analytics и выгрузки — одни и те же. Режим не выбран — его
    выбирает сервер: самый широкий из доступных смотрящему (ТЗ §11). */
export const buildAnalyticsParams = ({ mode, basis, range, subRole, subjectId, filters }) => {
  const params = { basis, date_from: range.from, date_to: range.to };
  if (mode) params.mode = mode;
  if (mode === 'subordinates') {
    params.sub_role = subRole;
    if (subjectId) params.subject_id = subjectId;
  }
  const lists = {
    project_ids: filters?.projectIds,
    department_ids: filters?.departmentIds,
    person_ids: filters?.personIds,
    statuses: filters?.statuses,
  };
  Object.entries(lists).forEach(([key, values]) => {
    if (Array.isArray(values) && values.length) params[key] = values.join(',');
  });
  return params;
};

/** Корзина динамики: подпись на оси — «3 дек» / «с 1 дек» / «дек 26». */
const MONTHS_SHORT = ['янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];
const MONTHS_NOM = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь', 'Июль', 'Август', 'Сентябрь',
  'Октябрь', 'Ноябрь', 'Декабрь'];

const parseIsoDay = (value) => {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value || ''));
  return match ? new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3])) : null;
};

export const bucketAxisLabel = (start, bucket) => {
  const day = parseIsoDay(start);
  if (!day) return '';
  if (bucket === 'month') return `${MONTHS_SHORT[day.getMonth()]} ${String(day.getFullYear()).slice(2)}`;
  return `${day.getDate()} ${MONTHS_SHORT[day.getMonth()]}`;
};

export const bucketTitle = (start, bucket) => {
  const day = parseIsoDay(start);
  if (!day) return '';
  if (bucket === 'month') return `${MONTHS_NOM[day.getMonth()]} ${day.getFullYear()}`;
  if (bucket === 'week') {
    const end = new Date(day);
    end.setDate(end.getDate() + 6);
    return `Неделя ${day.getDate()} ${MONTHS_SHORT[day.getMonth()]} — ${end.getDate()} ${MONTHS_SHORT[end.getMonth()]}`;
  }
  return formatDay(start);
};

/** Верх шкалы графика: круглое число, кратное четырём делениям. */
export const niceMax = (value) => {
  if (value <= 4) return 4;
  const pow = 10 ** Math.floor(Math.log10(value));
  const step = [1, 2, 2.5, 5, 10].find((item) => item * pow * 4 >= value) || 10;
  return step * pow * 4;
};

/** Статус задачи в списке за числом. */
export const taskStatusLabel = (task) => {
  const status = task?.status;
  if (status === 'assigned') return task?.is_backlog ? 'Бэклог' : 'Новая';
  if (status === 'in_progress') return 'В работе';
  if (status === 'returned') return 'На доработке';
  if (status === 'completed') return 'На проверке';
  if (status === 'accepted') return 'Завершена';
  return status || '';
};
