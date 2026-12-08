/*
 * «Процессы» раздела «Задачи» (владелец 08.12.2026: «flow задачи») — правила экрана без React.
 *
 * Процесс — шаблон из конструктора: этапы по порядку, в этапе — задачи для досок отделов.
 * Запуск — один проход процесса («Иванов Иван»). Этап закрывается, когда все его задачи
 * сданы («На проверке» или «Принята»), и тогда сами поступают задачи следующего. Сервер —
 * task_flows/ (rules.py, service.py); здесь — подписи, сроки словами и черновик конструктора.
 */

export const FLOW_FIELD_TEXT = 'text';
export const FLOW_FIELD_SECRET = 'secret';
export const FLOW_ASSIGN_ALL = 'all';
export const FLOW_RUN_STATUSES = ['active', 'done', 'cancelled'];

/* Состояние задачи этапа — слово и цвет точки. «На проверке» для инициатора значит «отдел
   свою часть сделал»: точка зелёная, как у «Принята». */
export const FLOW_STEP_STATUS = {
  waiting: { label: 'Ждёт своего этапа', tone: 'gray', done: false },
  scheduled: { label: 'Поступит', tone: 'gray', done: false },
  blocked: { label: 'Не поставлена', tone: 'red', done: false },
  cancelled: { label: 'Не поступила', tone: 'gray', done: false },
  deleted: { label: 'Задачу удалили', tone: 'gray', done: true },
  new: { label: 'Новая', tone: 'blue', done: false },
  in_progress: { label: 'В работе', tone: 'amber', done: false },
  returned: { label: 'На доработке', tone: 'orange', done: false },
  review: { label: 'На проверке', tone: 'green', done: true },
  accepted: { label: 'Принята', tone: 'green', done: true },
};

export const FLOW_TONE_COLOR = {
  gray: '#94a3b8',
  blue: '#3b82f6',
  amber: '#f59e0b',
  orange: '#f97316',
  green: '#10b981',
  red: '#ef4444',
};

export const flowStepStatus = (status) => FLOW_STEP_STATUS[status] || FLOW_STEP_STATUS.waiting;

export const pluralRu = (count, one, few, many) => {
  const n = Math.abs(Number(count) || 0) % 100;
  const last = n % 10;
  if (n > 10 && n < 20) return many;
  if (last > 1 && last < 5) return few;
  if (last === 1) return one;
  return many;
};

/* Минуты словами: «30 мин», «2 ч», «1 дн», «1 дн 4 ч». */
export const formatFlowMinutes = (minutes) => {
  const total = Math.max(0, Math.round(Number(minutes) || 0));
  if (!total) return '';
  const days = Math.floor(total / 1440);
  const hours = Math.floor((total % 1440) / 60);
  const rest = total % 60;
  const parts = [];
  if (days) parts.push(`${days} дн`);
  if (hours) parts.push(`${hours} ч`);
  if (rest && !days) parts.push(`${rest} мин`);
  return parts.join(' ') || `${rest} мин`;
};

/* Длительность между двумя метками ISO (наивное время Алматы — одной зоны). */
export const flowDurationMinutes = (fromIso, toIso) => {
  const from = Date.parse(String(fromIso || ''));
  const to = Date.parse(String(toIso || ''));
  if (!Number.isFinite(from) || !Number.isFinite(to) || to < from) return null;
  return Math.round((to - from) / 60000);
};

const pad = (value) => String(value).padStart(2, '0');

/* «08.12 14:30» — время сервера наивное (Алматы): берём цифры как есть, без пересчёта пояса. */
export const formatFlowMoment = (iso) => {
  const match = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/.exec(String(iso || ''));
  if (!match) return '';
  return `${match[3]}.${match[2]} ${match[4]}:${match[5]}`;
};

/* Когда задача поступает и какой у неё срок — одной строкой для конструктора и хода запуска. */
export const flowTimingLabel = (step) => {
  const delay = Number(step?.delay_minutes) || 0;
  const deadline = Number(step?.deadline_minutes) || 0;
  const parts = [delay ? `через ${formatFlowMinutes(delay)}` : 'сразу'];
  if (deadline) parts.push(`срок ${formatFlowMinutes(deadline)}`);
  return parts.join(' · ');
};

/* Задача ещё не поступила (её этап не начался): когда поступит после начала этапа и срок. */
export const flowWaitingTimingLabel = (step) => {
  const delay = Number(step?.delay_minutes) || 0;
  const deadline = Number(step?.deadline_minutes) || 0;
  const parts = [];
  if (delay) parts.push(`поступит через ${formatFlowMinutes(delay)} после начала этапа`);
  if (deadline) parts.push(`срок ${formatFlowMinutes(deadline)}`);
  return parts.join(' · ');
};

/* Подпись состояния задачи этапа в ходе запуска: слово + когда. */
export const flowStepStateText = (step) => {
  const meta = flowStepStatus(step?.status);
  if (step?.status === 'scheduled' && step?.open_at) return `Поступит ${formatFlowMoment(step.open_at)}`;
  if (step?.status === 'blocked' && step?.blocked_reason) return `Не поставлена: ${step.blocked_reason}`;
  return meta.label;
};

/* Сколько шла часть отдела: от поступления до сдачи. */
export const flowStepSpentLabel = (step) => {
  const minutes = flowDurationMinutes(step?.opened_at, step?.completed_at);
  return minutes === null ? '' : (formatFlowMinutes(minutes) || 'меньше минуты');
};

/* Отделы текущего этапа, которые свою часть ещё не сделали, — главный вопрос инициатора
   («какой отдел ещё не выполнил свою часть»). Отдел — по доске задачи. */
export const flowPendingBoards = (run) => {
  if (!run || run.status !== 'active') return [];
  const stage = (run.stages || [])[run.current_stage];
  if (!stage) return [];
  const names = [];
  (stage.steps || []).forEach((step) => {
    if (step.done) return;
    const name = step.board?.name || step.title;
    if (name && !names.includes(name)) names.push(name);
  });
  return names;
};

/* Доля сделанного по этапу (0..1): для полосы хода запуска. */
export const flowStageFraction = (stage) => {
  const steps = stage?.steps || [];
  if (!steps.length) return 0;
  if (stage.state === 'done') return 1;
  return steps.filter((step) => step.done).length / steps.length;
};

export const flowRunStatusLabel = (run) => {
  if (!run) return '';
  if (run.status === 'done') return 'Завершён';
  if (run.status === 'cancelled') return 'Остановлен';
  const stage = (run.stages || [])[run.current_stage];
  return `Этап ${Number(run.current_stage) + 1} из ${run.stage_count}${stage?.title ? ` · ${stage.title}` : ''}`;
};

/* Задача этапа из ответа GET /api/task_flows/tasks/<id> — та, чья это карточка. */
export const flowBlockStep = (block) => {
  if (!block?.current_step_id) return null;
  return (block.stages || [])
    .flatMap((stage) => stage.steps || [])
    .find((step) => step.id === block.current_step_id) || null;
};

/* Сколько обязательных пунктов исполнителю ещё не выполнить — правило сервера (rules.item_done,
   item_required): галочка отмечена, у пункта с полями заполнены обязательные поля. typed — вписанное,
   но ещё не сохранённое (поле уходит на сервер на выходе из него): {ключ поля: заполнено ли}.
   Не исполнитель (can_edit нет) — 0: сдачу решает сервер. */
export const flowStepMissing = (step, typed = {}) => {
  if (!step?.can_edit) return 0;
  const filled = (field) => {
    const own = Object.prototype.hasOwnProperty.call(typed, field.key) ? typed[field.key] : null;
    if (field.type === FLOW_FIELD_SECRET) return Boolean(field.has_value) || own === true;
    return own === null ? Boolean(field.value) : own;
  };
  const ready = (item) => (item.kind === 'check'
    ? Boolean(item.done)
    : (item.fields || []).every((field) => !field.required || filled(field)));
  return (step.items || []).filter((item) => item.required && !ready(item)).length;
};

/* Доски процесса по этапам — «IT Helpdesk → Разработка, СЗоВ → HR» для плитки и окна запуска. */
export const flowRouteLabel = (template) => {
  const boards = template?.boards || {};
  return (template?.definition?.stages || [])
    .map((stage) => {
      const names = [];
      (stage.steps || []).forEach((step) => {
        const name = boards[String(step.project_id)]?.name || step.title;
        if (name && !names.includes(name)) names.push(name);
      });
      return names.join(', ');
    })
    .filter(Boolean)
    .join(' → ');
};

export const flowStageCountLabel = (count) => `${count} ${pluralRu(count, 'этап', 'этапа', 'этапов')}`;

/* ── Черновик конструктора ──────────────────────────────────────────────── */

let keySeq = 0;
/* Ключ элемента шаблона: короткий, латиница, свой у каждого. По нему запуск находит
   значения пунктов — после сохранения он не меняется. */
export const newFlowKey = (prefix) => {
  keySeq += 1;
  const random = Math.random().toString(36).slice(2, 8);
  return `${prefix}${random}${keySeq.toString(36)}`.slice(0, 24);
};

export const emptyFlowField = (type = FLOW_FIELD_TEXT, label = '') => ({
  key: newFlowKey('f'), label, type, required: true,
});

export const emptyFlowItem = (title = '', fields = []) => ({
  key: newFlowKey('i'), title, required: true, fields,
});

export const emptyFlowStep = () => ({
  key: newFlowKey('t'),
  title: '',
  project_id: null,
  assignees: FLOW_ASSIGN_ALL,
  description: '',
  priority: 'normal',
  delay_minutes: 0,
  deadline_minutes: 0,
  items: [],
});

export const emptyFlowStage = () => ({ key: newFlowKey('s'), title: '', steps: [] });

export const emptyFlowDraft = () => ({
  id: null,
  revision: null,
  name: '',
  description: '',
  launcher_department_ids: [],
  launcher_user_ids: [],
  definition: {
    title_label: 'Кого оформляем',
    launch_fields: [],
    stages: [emptyFlowStage()],
  },
});

const clone = (value) => JSON.parse(JSON.stringify(value));

/* Процесс с сервера → черновик (копия: правка черновика не трогает список). */
export const flowDraftFromTemplate = (template) => {
  if (!template) return emptyFlowDraft();
  const definition = clone(template.definition || {});
  return {
    id: template.id,
    revision: template.revision,
    name: template.name || '',
    description: template.description || '',
    launcher_department_ids: [...(template.launcher_department_ids || [])],
    launcher_user_ids: [...(template.launcher_user_ids || [])],
    definition: {
      title_label: definition.title_label || 'Название',
      launch_fields: definition.launch_fields || [],
      stages: (definition.stages || []).map((stage) => ({
        ...stage,
        title: stage.title || '',
        steps: (stage.steps || []).map((step) => ({ ...emptyFlowStep(), ...step, items: step.items || [] })),
      })),
    },
  };
};

/* Что мешает сохранить — по-русски, по порядку экрана. Сервер проверяет то же. */
export const flowDraftIssues = (draft) => {
  const issues = [];
  if (!String(draft?.name || '').trim()) issues.push('Назовите процесс');
  if (!(draft?.launcher_department_ids || []).length && !(draft?.launcher_user_ids || []).length) {
    issues.push('Укажите, кто запускает процесс: отдел или сотрудника');
  }
  const stages = draft?.definition?.stages || [];
  if (!stages.length) issues.push('Добавьте хотя бы один этап');
  stages.forEach((stage, stageIndex) => {
    const label = `Этап ${stageIndex + 1}`;
    if (!(stage.steps || []).length) issues.push(`${label}: добавьте задачу для отдела`);
    (stage.steps || []).forEach((step, stepIndex) => {
      const where = `${label}, задача ${stepIndex + 1}`;
      if (!Number(step.project_id)) issues.push(`${where}: выберите доску отдела`);
      if (!String(step.title || '').trim()) issues.push(`${where}: нужно название`);
      if (Array.isArray(step.assignees) && !step.assignees.length) issues.push(`${where}: выберите исполнителей`);
      (step.items || []).forEach((item, itemIndex) => {
        const hasLabels = (item.fields || []).some((field) => String(field.label || '').trim());
        if (!String(item.title || '').trim() && (hasLabels || (item.fields || []).length)) {
          issues.push(`${where}, пункт ${itemIndex + 1}: нужно название`);
        }
        (item.fields || []).forEach((field) => {
          if (!String(field.label || '').trim()) issues.push(`${where}, пункт ${itemIndex + 1}: у поля нет названия`);
        });
      });
    });
  });
  return issues;
};

/* Черновик → тело запроса. Пустые строки пунктов (не начатые) не отправляем. */
export const flowDraftPayload = (draft) => ({
  name: String(draft.name || '').trim(),
  description: String(draft.description || '').trim(),
  revision: draft.revision,
  launcher_department_ids: draft.launcher_department_ids || [],
  launcher_user_ids: draft.launcher_user_ids || [],
  definition: {
    title_label: String(draft.definition?.title_label || '').trim() || 'Название',
    launch_fields: (draft.definition?.launch_fields || [])
      .filter((field) => String(field.label || '').trim())
      .map((field) => ({ key: field.key, label: String(field.label).trim(), required: Boolean(field.required) })),
    stages: (draft.definition?.stages || []).map((stage) => ({
      key: stage.key,
      title: String(stage.title || '').trim(),
      steps: (stage.steps || []).map((step) => ({
        key: step.key,
        title: String(step.title || '').trim(),
        project_id: Number(step.project_id) || null,
        assignees: Array.isArray(step.assignees) ? step.assignees.map(Number) : FLOW_ASSIGN_ALL,
        description: String(step.description || '').trim(),
        priority: step.priority || 'normal',
        delay_minutes: Math.max(0, Math.round(Number(step.delay_minutes) || 0)),
        deadline_minutes: Math.max(0, Math.round(Number(step.deadline_minutes) || 0)),
        items: (step.items || [])
          .filter((item) => String(item.title || '').trim() || (item.fields || []).length)
          .map((item) => ({
            key: item.key,
            title: String(item.title || '').trim(),
            required: item.required !== false,
            fields: (item.fields || []).map((field) => ({
              key: field.key,
              label: String(field.label || '').trim(),
              type: field.type === FLOW_FIELD_SECRET ? FLOW_FIELD_SECRET : FLOW_FIELD_TEXT,
              required: field.required !== false,
            })),
          })),
      })),
    })),
  },
});

/* Сдвиг элемента в списке (стрелки «выше/ниже»). Возвращает новый массив. */
export const moveFlowItem = (list, index, delta) => {
  const next = [...(list || [])];
  const target = index + delta;
  if (index < 0 || index >= next.length || target < 0 || target >= next.length) return next;
  const [item] = next.splice(index, 1);
  next.splice(target, 0, item);
  return next;
};

/* Минуты ↔ число и единица для поля «через N ч / дн». */
export const FLOW_TIME_UNITS = [
  { value: 'h', label: 'ч', minutes: 60 },
  { value: 'd', label: 'дн', minutes: 1440 },
];

export const splitFlowMinutes = (minutes) => {
  const total = Math.max(0, Math.round(Number(minutes) || 0));
  if (!total) return { amount: '', unit: 'h' };
  if (total % 1440 === 0) return { amount: String(total / 1440), unit: 'd' };
  return { amount: String(Math.round((total / 60) * 100) / 100), unit: 'h' };
};

export const joinFlowMinutes = (amount, unit) => {
  const number = Number(String(amount || '').replace(',', '.'));
  if (!Number.isFinite(number) || number <= 0) return 0;
  const size = FLOW_TIME_UNITS.find((item) => item.value === unit)?.minutes || 60;
  return Math.round(number * size);
};

/* Ссылка из Telegram «Процесс завершён»: ?view=tasks&flow_run=15 — открыть ход запуска. */
export const FLOW_RUN_PARAM = 'flow_run';

export const readFlowRunLink = (search = (typeof window !== 'undefined' ? window.location.search : '')) => {
  try {
    const value = Number(new URLSearchParams(search || '').get(FLOW_RUN_PARAM));
    return Number.isInteger(value) && value > 0 ? value : null;
  } catch (error) {
    return null;
  }
};

/* Запуск открыт — метку из адреса убираем, остальное не трогаем: обновление страницы
   не должно открывать его снова. */
export const stripFlowRunLink = () => {
  if (typeof window === 'undefined') return;
  try {
    const url = new URL(window.location.href);
    if (!url.searchParams.has(FLOW_RUN_PARAM)) return;
    url.searchParams.delete(FLOW_RUN_PARAM);
    window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`);
  } catch (error) { /* адрес не разобрать — оставляем как есть */ }
};

/* Пример владельца — заготовка «Оформление нового сотрудника» для пустого конструктора:
   этапы и пункты уже стоят, остаётся выбрать доски отделов. */
export const onboardingFlowDraft = () => {
  const draft = emptyFlowDraft();
  draft.name = 'Оформление нового сотрудника';
  const step = (title, items) => ({ ...emptyFlowStep(), title, items });
  const pair = (title) => emptyFlowItem(title, [
    emptyFlowField(FLOW_FIELD_TEXT, 'Логин'), emptyFlowField(FLOW_FIELD_SECRET, 'Пароль'),
  ]);
  draft.definition.stages = [
    { ...emptyFlowStage(), title: 'IT Helpdesk', steps: [step('Учётки и Face ID', [
      pair('Учётка корп. чата'), pair('Учётка Oktell'), emptyFlowItem('Face ID'),
    ])] },
    { ...emptyFlowStage(), title: 'Разработка', steps: [step('Операторская учётка', [pair('Учётка оператора')])] },
    { ...emptyFlowStage(), title: 'СЗоВ', steps: [step('Учётка Syntony', [emptyFlowItem('Учётка Syntony создана')])] },
    { ...emptyFlowStage(), title: 'HR', steps: [step('Кадры', [
      emptyFlowItem('Сотрудник оформлен'), emptyFlowItem('Пропуск выдан'),
    ])] },
  ];
  return draft;
};
