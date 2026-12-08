import React, { useCallback, useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import { ArrowDown, ArrowUp, ChevronRight, KeyRound, Plus, Trash2, Type, X } from 'lucide-react';
import FullscreenSheet from '../common/FullscreenSheet';
import CustomSelect from '../ui/CustomSelect';
import InfoHint from '../common/InfoHint';
import {
  IosMenu,
  IosModal,
  IosSegmented,
  iosBtnPrimary,
  iosBtnSecondary,
  iosCard,
  iosGroupLabel,
  iosInput,
} from '../ui/ios';
import { flowRow } from './TaskFlowStepBlock';
import {
  FLOW_ASSIGN_ALL,
  FLOW_FIELD_SECRET,
  FLOW_FIELD_TEXT,
  FLOW_TIME_UNITS,
  emptyFlowDraft,
  emptyFlowField,
  emptyFlowItem,
  emptyFlowStage,
  emptyFlowStep,
  flowDraftFromTemplate,
  flowDraftIssues,
  flowDraftPayload,
  flowTimingLabel,
  joinFlowMinutes,
  moveFlowItem,
  onboardingFlowDraft,
  pluralRu,
  splitFlowMinutes,
} from './taskFlows';

/*
 * Конструктор «Процесса» (владелец 08.12.2026: «конструктор таких задач с возможностью
 * делить на этапы… один этап начинается после выполнения всех задач другого этапа, с
 * таймингами поступления задач в разные отделы»).
 *
 * Этапы — столбиком сверху вниз, как они и пойдут; между ними — «когда все задачи этапа
 * сданы». В этапе — задачи отделов плитками: доска, что сделать, пункты, когда поступает.
 * Щелчок по плитке открывает задачу этапа целиком — на экране конструктора её подробностей
 * нет, чтобы этапы читались одним взглядом. Сохраняется процесс целиком, одним запросом;
 * собирают процессы админы раздела (их же пускает сервер).
 */

const errorText = (error, fallback) => error?.response?.data?.error || fallback;

const PRIORITY_OPTIONS = [
  { value: 'normal', label: 'Обычная' },
  { value: 'urgent', label: 'Срочная' },
  { value: 'critical', label: 'Критичная' },
];

const FIELD_TYPE_OPTIONS = [
  { value: FLOW_FIELD_TEXT, label: 'Строка' },
  { value: FLOW_FIELD_SECRET, label: 'Пароль' },
];

const ITEM_KIND_OPTIONS = [
  { value: 'check', label: 'Галочка' },
  { value: 'fields', label: 'Поля' },
];

const smallInput = 'w-full rounded-lg bg-slate-100 px-2.5 py-1.5 text-[13px] text-slate-900 placeholder-slate-400 focus:bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/60';
const iconBtn = 'inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-slate-400 transition hover:bg-slate-100 hover:text-slate-600 disabled:opacity-30 disabled:hover:bg-transparent';
const addBtn = 'inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[12.5px] font-semibold text-blue-600 transition hover:bg-blue-50';

/* «Поступает» и «Срок» — сегмент «сразу / через…» и число с единицей. */
const MinutesField = ({ label, value, onChange, zeroLabel, setLabel }) => {
  const split = splitFlowMinutes(value);
  const [amount, setAmount] = useState(split.amount);
  const [unit, setUnit] = useState(split.unit);
  const [on, setOn] = useState(Number(value) > 0);
  useEffect(() => {
    const next = splitFlowMinutes(value);
    setAmount(next.amount);
    setUnit(next.unit);
    setOn(Number(value) > 0);
  }, [value]);
  const push = (nextAmount, nextUnit) => onChange(joinFlowMinutes(nextAmount, nextUnit));
  return (
    <div className="flex flex-wrap items-center gap-2">
      <span className="w-[92px] shrink-0 text-[13px] text-slate-600">{label}</span>
      <IosSegmented
        size="xs"
        value={on ? 'set' : 'zero'}
        options={[{ value: 'zero', label: zeroLabel }, { value: 'set', label: setLabel }]}
        onChange={(next) => {
          if (next === 'zero') { setOn(false); onChange(0); return; }
          setOn(true);
          const start = amount || '1';
          setAmount(start);
          push(start, unit);
        }}
      />
      {on && (
        <span className="inline-flex items-center gap-1.5">
          <input
            type="number"
            min="0"
            step="any"
            inputMode="decimal"
            className={`${smallInput} w-[72px]`}
            value={amount}
            onChange={(event) => { setAmount(event.target.value); push(event.target.value, unit); }}
          />
          <IosSegmented
            size="xs"
            value={unit}
            options={FLOW_TIME_UNITS.map((item) => ({ value: item.value, label: item.label }))}
            onChange={(next) => { setUnit(next); push(amount, next); }}
          />
        </span>
      )}
    </div>
  );
};

/* Задача этапа целиком: доска, исполнители, что сделать, пункты, сроки. Правит копию —
   «Готово» возвращает её в черновик процесса. */
const StepModal = ({ open, step, boards, people, onSave, onDelete, onClose }) => {
  const [draft, setDraft] = useState(step);
  const [tried, setTried] = useState(false);
  useEffect(() => { if (open) { setDraft(step); setTried(false); } }, [open, step]);
  const board = useMemo(() => boards.find((item) => Number(item.id) === Number(draft?.project_id)) || null,
    [boards, draft?.project_id]);
  if (!draft) return null;
  const set = (patch) => setDraft((prev) => ({ ...prev, ...patch }));
  const setItems = (items) => set({ items });
  const items = draft.items || [];
  const picking = Array.isArray(draft.assignees);
  const executors = board?.executors || [];
  // Доска без состава принимает задачу «как раньше» — тогда исполнителей выбирают из всех.
  const pickPool = board && !board.has_members ? people : executors;
  const issues = [];
  if (!Number(draft.project_id)) issues.push('Выберите доску отдела');
  if (!String(draft.title || '').trim()) issues.push('Назовите задачу');
  if (picking && !draft.assignees.length) issues.push('Выберите исполнителей');
  if (board && board.has_members && !executors.length) issues.push('У этой доски нет исполнителей — задача не поступит');

  const boardOptions = boards.map((item) => ({
    value: String(item.id),
    label: item.name,
    meta: item.department_name || item.code,
  }));

  const save = () => {
    setTried(true);
    const blocking = issues.filter((text) => !text.startsWith('У этой доски'));
    if (blocking.length) return;
    onSave(draft);
  };

  return (
    <IosModal
      open={open}
      onClose={onClose}
      title={step?.title ? 'Задача этапа' : 'Новая задача этапа'}
      maxWidth="max-w-2xl"
      footer={(
        <div className="flex w-full items-center gap-2">
          {onDelete && (
            <button type="button" className="mr-auto rounded-xl px-3 py-2 text-[13px] font-medium text-rose-600 hover:bg-rose-50" onClick={onDelete}>
              Убрать из этапа
            </button>
          )}
          <button type="button" className={`${iosBtnSecondary} ${onDelete ? '' : 'ml-auto'}`} onClick={onClose}>Отмена</button>
          <button type="button" className={iosBtnPrimary} onClick={save}>Готово</button>
        </div>
      )}
    >
      <div className="space-y-4">
        <div className="space-y-2.5">
          <label className="block">
            <span className={iosGroupLabel}>Доска отдела</span>
            <CustomSelect
              className="mt-1.5"
              variant="ios"
              ariaLabel="Доска отдела"
              placeholder="Куда поступит задача"
              value={draft.project_id ? String(draft.project_id) : ''}
              options={boardOptions}
              searchable
              searchPlaceholder="Найти доску…"
              invalid={tried && !Number(draft.project_id)}
              onChange={(value) => set({ project_id: Number(value), assignees: FLOW_ASSIGN_ALL })}
            />
          </label>
          <label className="block">
            <span className={iosGroupLabel}>Что сделать</span>
            <input
              className={`${iosInput} mt-1.5 ${tried && !String(draft.title || '').trim() ? 'ring-2 ring-rose-400' : ''}`}
              value={draft.title}
              placeholder="Например, учётки и Face ID"
              maxLength={120}
              onChange={(event) => set({ title: event.target.value })}
            />
          </label>
          <textarea
            className={`${iosInput} min-h-[64px] resize-y`}
            value={draft.description}
            placeholder="Подробности для отдела — по желанию"
            maxLength={4000}
            onChange={(event) => set({ description: event.target.value })}
          />
        </div>

        {board && (
          <div className="space-y-2">
            <div className="flex items-center gap-1.5">
              <span className={iosGroupLabel}>Исполнители</span>
            </div>
            <IosSegmented
              value={picking ? 'pick' : FLOW_ASSIGN_ALL}
              options={[
                { value: FLOW_ASSIGN_ALL, label: 'Все исполнители доски' },
                { value: 'pick', label: 'Выбрать' },
              ]}
              onChange={(next) => set({ assignees: next === 'pick' ? [] : FLOW_ASSIGN_ALL })}
            />
            {picking && (
              <div className={`${iosCard} max-h-[220px] overflow-y-auto p-1.5`}>
                {pickPool.length === 0 && (
                  <div className="px-2.5 py-2 text-[13px] text-slate-500">У доски нет исполнителей</div>
                )}
                {pickPool.map((person) => {
                  const checked = draft.assignees.includes(Number(person.id));
                  return (
                    <label
                      key={person.id}
                      className={`flex cursor-pointer items-center gap-2.5 rounded-lg px-2.5 py-1.5 text-[13px] ${checked ? 'bg-blue-50 text-slate-900' : 'text-slate-700 hover:bg-slate-50'}`}
                    >
                      <input
                        type="checkbox"
                        className="h-4 w-4 accent-blue-600"
                        checked={checked}
                        onChange={() => set({
                          assignees: checked
                            ? draft.assignees.filter((id) => id !== Number(person.id))
                            : [...draft.assignees, Number(person.id)],
                        })}
                      />
                      <span className="min-w-0 flex-1 truncate">{person.name}</span>
                      {person.department && <span className="text-[12px] text-slate-400">{person.department}</span>}
                    </label>
                  );
                })}
              </div>
            )}
          </div>
        )}

        <div className="space-y-2">
          <div className="flex items-center gap-1.5">
            <span className={iosGroupLabel}>Пункты</span>
            <InfoHint text="Галочка — отметить, что сделано. Поля — вписать данные: логин строкой, пароль — полем «Пароль» (в базе он хранится зашифрованным, видят его только запустивший процесс и исполнитель). Пока пункты не выполнены, задачу не сдать." />
          </div>
          {items.map((item, itemIndex) => {
            const withFields = (item.fields || []).length > 0;
            const updateItem = (patch) => setItems(items.map((entry, index) => (index === itemIndex ? { ...entry, ...patch } : entry)));
            return (
              <div key={item.key} className={`${iosCard} space-y-2 p-2.5`}>
                <div style={flowRow('20px minmax(0, 1fr) auto auto auto', { columnGap: 8 })}>
                  <span className="text-center text-[12px] font-semibold text-slate-400">{itemIndex + 1}</span>
                  <input
                    className={smallInput}
                    value={item.title}
                    placeholder={withFields ? 'Например, учётка корп. чата' : 'Например, Face ID'}
                    maxLength={120}
                    onChange={(event) => updateItem({ title: event.target.value })}
                  />
                  <IosSegmented
                    size="xs"
                    value={withFields ? 'fields' : 'check'}
                    options={ITEM_KIND_OPTIONS}
                    onChange={(next) => updateItem({
                      fields: next === 'fields'
                        ? [emptyFlowField(FLOW_FIELD_TEXT, 'Логин'), emptyFlowField(FLOW_FIELD_SECRET, 'Пароль')]
                        : [],
                    })}
                  />
                  <button type="button" className={iconBtn} aria-label="Выше" disabled={itemIndex === 0}
                    onClick={() => setItems(moveFlowItem(items, itemIndex, -1))}>
                    <ArrowUp size={14} strokeWidth={2} />
                  </button>
                  <button type="button" className={iconBtn} aria-label="Убрать пункт"
                    onClick={() => setItems(items.filter((_entry, index) => index !== itemIndex))}>
                    <X size={15} strokeWidth={2} />
                  </button>
                </div>
                {withFields && (
                  <div className="space-y-1.5 pl-7">
                    {item.fields.map((field, fieldIndex) => {
                      const updateField = (patch) => updateItem({
                        fields: item.fields.map((entry, index) => (index === fieldIndex ? { ...entry, ...patch } : entry)),
                      });
                      return (
                        <div key={field.key} style={flowRow('auto minmax(0, 1fr) auto auto', { columnGap: 8 })}>
                          {field.type === FLOW_FIELD_SECRET
                            ? <KeyRound size={14} strokeWidth={2} className="text-slate-400" />
                            : <Type size={14} strokeWidth={2} className="text-slate-400" />}
                          <input
                            className={smallInput}
                            value={field.label}
                            placeholder="Название поля"
                            maxLength={60}
                            onChange={(event) => updateField({ label: event.target.value })}
                          />
                          <IosSegmented size="xs" value={field.type} options={FIELD_TYPE_OPTIONS}
                            onChange={(next) => updateField({ type: next })} />
                          <button type="button" className={iconBtn} aria-label="Убрать поле"
                            disabled={item.fields.length === 1}
                            onClick={() => updateItem({ fields: item.fields.filter((_entry, index) => index !== fieldIndex) })}>
                            <X size={14} strokeWidth={2} />
                          </button>
                        </div>
                      );
                    })}
                    {item.fields.length < 6 && (
                      <button type="button" className={addBtn}
                        onClick={() => updateItem({ fields: [...item.fields, emptyFlowField()] })}>
                        <Plus size={13} strokeWidth={2.4} /> Поле
                      </button>
                    )}
                  </div>
                )}
              </div>
            );
          })}
          {items.length < 20 && (
            <button type="button" className={addBtn} onClick={() => setItems([...items, emptyFlowItem()])}>
              <Plus size={13} strokeWidth={2.4} /> Пункт
            </button>
          )}
        </div>

        <div className="space-y-2.5">
          <span className={iosGroupLabel}>Сроки</span>
          <div className={`${iosCard} space-y-2.5 p-3`}>
            <MinutesField
              label="Поступает"
              value={draft.delay_minutes}
              zeroLabel="Сразу"
              setLabel="Через…"
              onChange={(minutes) => set({ delay_minutes: minutes })}
            />
            <MinutesField
              label="Срок"
              value={draft.deadline_minutes}
              zeroLabel="Без срока"
              setLabel="Через…"
              onChange={(minutes) => set({ deadline_minutes: minutes })}
            />
            <div className="flex flex-wrap items-center gap-2">
              <span className="w-[92px] shrink-0 text-[13px] text-slate-600">Срочность</span>
              <IosSegmented size="xs" value={draft.priority || 'normal'} options={PRIORITY_OPTIONS}
                onChange={(next) => set({ priority: next })} />
            </div>
          </div>
        </div>

        {tried && issues.length > 0 && (
          <div className="rounded-xl bg-rose-50 px-3 py-2 text-[12.5px] text-rose-700">
            {issues.map((text) => <div key={text}>{text}</div>)}
          </div>
        )}
      </div>
    </IosModal>
  );
};

const StepTile = ({ step, board, onOpen }) => {
  const itemsCount = (step.items || []).length;
  const who = Array.isArray(step.assignees)
    ? `${step.assignees.length} ${pluralRu(step.assignees.length, 'исполнитель', 'исполнителя', 'исполнителей')}`
    : 'все исполнители';
  return (
    <button
      type="button"
      onClick={onOpen}
      className="group flex min-h-[86px] w-full flex-col items-start gap-1 rounded-xl bg-white px-3 py-2.5 text-left ring-1 ring-slate-200/80 transition hover:ring-blue-300 hover:shadow-sm"
    >
      <span className="flex w-full items-center gap-1.5">
        <span className={`min-w-0 flex-1 truncate text-[12px] font-semibold ${board ? 'text-violet-600' : 'text-rose-500'}`}>
          {board ? board.name : 'Доска не выбрана'}
        </span>
        <ChevronRight size={14} strokeWidth={2} className="shrink-0 text-slate-300 group-hover:text-slate-400" />
      </span>
      <span className="w-full truncate text-[13.5px] font-medium text-slate-900">{step.title || 'Без названия'}</span>
      <span className="w-full truncate text-[12px] text-slate-500">
        {[who, itemsCount ? `${itemsCount} ${pluralRu(itemsCount, 'пункт', 'пункта', 'пунктов')}` : '', flowTimingLabel(step)]
          .filter(Boolean).join(' · ')}
      </span>
    </button>
  );
};

const TaskFlowEditor = ({
  open,
  template = null,
  example = false,
  onClose,
  onSaved,
  apiBaseUrl,
  buildHeaders,
  notify,
}) => {
  const [draft, setDraft] = useState(() => emptyFlowDraft());
  const [options, setOptions] = useState({ boards: [], departments: [], people: [] });
  const [saving, setSaving] = useState(false);
  const [tried, setTried] = useState(false);
  const [editing, setEditing] = useState(null); // { stageIndex, stepIndex | null }

  useEffect(() => {
    if (!open) return undefined;
    setDraft(template ? flowDraftFromTemplate(template) : (example ? onboardingFlowDraft() : emptyFlowDraft()));
    setTried(false);
    setEditing(null);
    let alive = true;
    axios.get(`${apiBaseUrl}/api/task_flows/options`, { headers: buildHeaders() })
      .then((res) => { if (alive) setOptions({ boards: [], departments: [], people: [], ...(res?.data || {}) }); })
      .catch((error) => { if (alive) notify?.(errorText(error, 'Не удалось загрузить доски'), 'error'); });
    return () => { alive = false; };
  }, [open, template, example, apiBaseUrl, buildHeaders, notify]);

  const boardsById = useMemo(() => {
    const map = new Map();
    (options.boards || []).forEach((board) => map.set(Number(board.id), board));
    // Доска из сохранённого процесса, которой больше нет в списке (архив), — по имени из процесса.
    Object.entries(template?.boards || {}).forEach(([id, board]) => {
      if (!map.has(Number(id))) map.set(Number(id), { id: Number(id), ...board, executors: [], has_members: true });
    });
    return map;
  }, [options.boards, template]);

  const stages = draft.definition.stages || [];
  const issues = useMemo(() => flowDraftIssues(draft), [draft]);
  const setDefinition = (patch) => setDraft((prev) => ({ ...prev, definition: { ...prev.definition, ...patch } }));
  const setStages = (next) => setDefinition({ stages: next });
  const updateStage = (stageIndex, patch) => setStages(stages.map((stage, index) => (index === stageIndex ? { ...stage, ...patch } : stage)));

  const editingStep = editing
    ? (editing.stepIndex === null ? editing.fresh : stages[editing.stageIndex]?.steps?.[editing.stepIndex])
    : null;

  const saveStep = (step) => {
    const { stageIndex, stepIndex } = editing;
    const steps = [...(stages[stageIndex]?.steps || [])];
    if (stepIndex === null) steps.push(step); else steps[stepIndex] = step;
    updateStage(stageIndex, { steps });
    setEditing(null);
  };

  const deleteStep = () => {
    const { stageIndex, stepIndex } = editing;
    if (stepIndex !== null) {
      updateStage(stageIndex, { steps: stages[stageIndex].steps.filter((_step, index) => index !== stepIndex) });
    }
    setEditing(null);
  };

  const save = useCallback(async () => {
    setTried(true);
    if (issues.length) {
      notify?.(issues[0], 'error');
      return;
    }
    setSaving(true);
    try {
      const payload = flowDraftPayload(draft);
      if (draft.id) {
        await axios.put(`${apiBaseUrl}/api/task_flows/templates/${draft.id}`, payload, { headers: buildHeaders() });
      } else {
        await axios.post(`${apiBaseUrl}/api/task_flows/templates`, payload, { headers: buildHeaders() });
      }
      notify?.(draft.id ? 'Процесс сохранён' : 'Процесс собран — его можно запускать');
      onSaved?.();
      onClose?.();
    } catch (error) {
      notify?.(errorText(error, 'Не удалось сохранить процесс'), 'error');
    } finally {
      setSaving(false);
    }
  }, [apiBaseUrl, buildHeaders, draft, issues, notify, onClose, onSaved]);

  const departmentOptions = (options.departments || []).map((item) => ({ value: String(item.id), label: item.name }));
  const peopleOptions = (options.people || []).map((item) => ({ value: String(item.id), label: item.name, meta: item.department || '' }));
  const launchFields = draft.definition.launch_fields || [];

  return (
    <FullscreenSheet
      open={open}
      onClose={onClose}
      icon="fa-diagram-project"
      title={draft.id ? draft.name || 'Процесс' : 'Новый процесс'}
      subtitle="Этапы идут по порядку: следующий начинается, когда все задачи этапа сданы"
      actions={(
        <button type="button" className={iosBtnPrimary} onClick={save} disabled={saving}>
          {saving ? 'Сохраняю…' : 'Сохранить'}
        </button>
      )}
    >
      <div className="mx-auto w-full max-w-[920px] space-y-6 pb-10">
        {tried && issues.length > 0 && (
          <div className="rounded-2xl bg-rose-50 px-4 py-3 text-[13px] text-rose-700">
            {issues.slice(0, 6).map((text) => <div key={text}>{text}</div>)}
          </div>
        )}

        <section className="grid gap-4 md:grid-cols-2">
          <div className={`${iosCard} space-y-3 p-4`}>
            <label className="block">
              <span className={iosGroupLabel}>Название процесса</span>
              <input
                className={`${iosInput} mt-1.5 ${tried && !draft.name.trim() ? 'ring-2 ring-rose-400' : ''}`}
                value={draft.name}
                placeholder="Например, оформление нового сотрудника"
                maxLength={120}
                onChange={(event) => setDraft((prev) => ({ ...prev, name: event.target.value }))}
              />
            </label>
            <div>
              <div className="flex items-center gap-1.5">
                <span className={iosGroupLabel}>Кто запускает</span>
                <InfoHint text="Запускают процесс и видят ход его запусков сотрудники и главы выбранных отделов и выбранные люди. Задачи этапов при этом поступают отделам по доскам — им не нужно быть в этом списке." />
              </div>
              <div className="mt-1.5 space-y-2">
                <CustomSelect
                  variant="ios"
                  multiple
                  searchable
                  ariaLabel="Отделы, которые запускают процесс"
                  placeholder="Отделы"
                  value={(draft.launcher_department_ids || []).map(String)}
                  options={departmentOptions}
                  renderValue={(values) => values.length
                    ? departmentOptions.filter((item) => values.includes(item.value)).map((item) => item.label).join(', ')
                    : 'Отделы'}
                  onChange={(values) => setDraft((prev) => ({ ...prev, launcher_department_ids: values.map(Number) }))}
                />
                <CustomSelect
                  variant="ios"
                  multiple
                  searchable
                  ariaLabel="Сотрудники, которые запускают процесс"
                  placeholder="Сотрудники"
                  value={(draft.launcher_user_ids || []).map(String)}
                  options={peopleOptions}
                  renderValue={(values) => values.length
                    ? peopleOptions.filter((item) => values.includes(item.value)).map((item) => item.label).join(', ')
                    : 'Сотрудники'}
                  onChange={(values) => setDraft((prev) => ({ ...prev, launcher_user_ids: values.map(Number) }))}
                />
              </div>
            </div>
          </div>

          <div className={`${iosCard} space-y-3 p-4`}>
            <div className="flex items-center gap-1.5">
              <span className={iosGroupLabel}>При запуске спросить</span>
              <InfoHint text="Первое поле — название запуска: им подписаны задачи всех отделов («Учётки IT · Иванов Иван»). Остальные поля видят исполнители в карточке задачи." />
            </div>
            <input
              className={iosInput}
              value={draft.definition.title_label}
              placeholder="Например, кого оформляем"
              maxLength={60}
              onChange={(event) => setDefinition({ title_label: event.target.value })}
            />
            {launchFields.map((field, index) => (
              <div key={field.key} style={flowRow('minmax(0, 1fr) auto auto', { columnGap: 8 })}>
                <input
                  className={smallInput}
                  value={field.label}
                  placeholder="Например, дата выхода"
                  maxLength={60}
                  onChange={(event) => setDefinition({
                    launch_fields: launchFields.map((entry, position) => (position === index ? { ...entry, label: event.target.value } : entry)),
                  })}
                />
                <label className="inline-flex shrink-0 items-center gap-1.5 text-[12px] text-slate-500">
                  <input
                    type="checkbox"
                    className="h-3.5 w-3.5 accent-blue-600"
                    checked={Boolean(field.required)}
                    onChange={() => setDefinition({
                      launch_fields: launchFields.map((entry, position) => (position === index ? { ...entry, required: !entry.required } : entry)),
                    })}
                  />
                  обязательно
                </label>
                <button type="button" className={iconBtn} aria-label="Убрать поле"
                  onClick={() => setDefinition({ launch_fields: launchFields.filter((_entry, position) => position !== index) })}>
                  <X size={14} strokeWidth={2} />
                </button>
              </div>
            ))}
            {launchFields.length < 10 && (
              <button type="button" className={addBtn}
                onClick={() => setDefinition({ launch_fields: [...launchFields, { key: `a${Date.now().toString(36)}`, label: '', required: false }] })}>
                <Plus size={13} strokeWidth={2.4} /> Поле
              </button>
            )}
          </div>
        </section>

        <section className="space-y-2">
          <div className={iosGroupLabel}>Этапы</div>
          {stages.map((stage, stageIndex) => (
            <React.Fragment key={stage.key}>
              {stageIndex > 0 && (
                <div className="flex items-center justify-center gap-1.5 py-0.5 text-[11.5px] text-slate-400" aria-hidden="true">
                  <ArrowDown size={13} strokeWidth={2} /> когда все задачи этапа {stageIndex} сданы
                </div>
              )}
              <div className={`${iosCard} p-3.5`}>
                <div className="mb-2.5" style={flowRow('auto minmax(0, 1fr) auto', { columnGap: 8 })}>
                  <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-slate-900 text-[12px] font-semibold text-white">
                    {stageIndex + 1}
                  </span>
                  <input
                    className="w-full min-w-0 rounded-lg bg-transparent px-1.5 py-1 text-[14px] font-semibold text-slate-900 placeholder-slate-400 hover:bg-slate-50 focus:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-blue-500/50"
                    value={stage.title}
                    placeholder={`Этап ${stageIndex + 1} — название по желанию`}
                    maxLength={120}
                    onChange={(event) => updateStage(stageIndex, { title: event.target.value })}
                  />
                  <IosMenu
                    label="Этап"
                    items={[
                      { key: 'up', label: 'Выше', disabled: stageIndex === 0, onSelect: () => setStages(moveFlowItem(stages, stageIndex, -1)) },
                      { key: 'down', label: 'Ниже', disabled: stageIndex === stages.length - 1, onSelect: () => setStages(moveFlowItem(stages, stageIndex, 1)) },
                      { key: 'delete', label: 'Убрать этап', danger: true, disabled: stages.length === 1,
                        onSelect: () => setStages(stages.filter((_stage, index) => index !== stageIndex)) },
                    ]}
                  />
                </div>
                <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
                  {(stage.steps || []).map((step, stepIndex) => (
                    <StepTile
                      key={step.key}
                      step={step}
                      board={boardsById.get(Number(step.project_id))}
                      onOpen={() => setEditing({ stageIndex, stepIndex })}
                    />
                  ))}
                  {(stage.steps || []).length < 10 && (
                    <button
                      type="button"
                      onClick={() => setEditing({ stageIndex, stepIndex: null, fresh: emptyFlowStep() })}
                      className={`flex min-h-[86px] items-center justify-center gap-1.5 rounded-xl border border-dashed text-[13px] font-medium transition hover:bg-blue-50/40 ${
                        tried && !(stage.steps || []).length ? 'border-rose-300 text-rose-500' : 'border-slate-300 text-blue-600'
                      }`}
                    >
                      <Plus size={15} strokeWidth={2.2} /> Задача отделу
                    </button>
                  )}
                </div>
              </div>
            </React.Fragment>
          ))}
          {stages.length < 12 && (
            <div className="pt-1">
              <button type="button" className={iosBtnSecondary} onClick={() => setStages([...stages, emptyFlowStage()])}>
                <Plus size={15} strokeWidth={2.2} /> Этап
              </button>
            </div>
          )}
        </section>
      </div>

      <StepModal
        open={Boolean(editing && editingStep)}
        step={editingStep}
        boards={options.boards || []}
        people={options.people || []}
        onClose={() => setEditing(null)}
        onSave={saveStep}
        onDelete={editing && editing.stepIndex !== null ? deleteStep : null}
      />
    </FullscreenSheet>
  );
};

export default TaskFlowEditor;
