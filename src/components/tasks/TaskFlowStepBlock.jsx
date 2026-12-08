import React, { useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { Check, ChevronRight, Copy, Eye, EyeOff, Workflow } from 'lucide-react';
import { FLOW_FIELD_SECRET, flowBlockStep, flowStageFraction, flowStepMissing } from './taskFlows';

/*
 * Блок «Процесс» в карточке задачи этапа (владелец 08.12.2026: «flow задачи»).
 *
 * Исполнитель видит, для кого задача и на каком она этапе, и тут же выполняет пункты:
 * галочки отмечаются сразу, поля (логин, пароль) сохраняются, когда уходишь из поля.
 * Пока обязательные пункты не выполнены, сервер задачу не сдаст — поэтому пункты стоят
 * в карточке первыми. Сторона инициатора видит то же только на чтение: пароль — точками,
 * «Показать» открывает его (сервер отдаёт пароли отдельной ручкой и только ей и
 * исполнителю). Остальным, кто видит задачу, — ход этапов без значений.
 *
 * Описание задачи в блоке не повторяется — его показывает сама карточка. Ряды — сеткой
 * через style: оболочка телефона ставит `flex items-start` с `flex-1` в колонку.
 */

const errorText = (error, fallback) => error?.response?.data?.error || fallback;

/* Ряд «подпись — значение» и «значок — текст»: сетка, а не flex (см. выше). */
export const flowRow = (columns, extra = {}) => ({
  display: 'grid', gridTemplateColumns: columns, alignItems: 'center', columnGap: 10, ...extra,
});

/* Ход по этапам одной полосой: сделанное — заливкой, текущий этап — голубым следом. */
export const FlowStageBar = ({ run, className = '' }) => (
  <div className={`flex items-center gap-1 ${className}`} aria-hidden="true">
    {(run?.stages || []).map((stage) => {
      const fraction = flowStageFraction(stage);
      const active = stage.state === 'active' && run.status === 'active';
      const tone = run.status === 'cancelled' && stage.state !== 'done'
        ? 'bg-slate-300'
        : active ? 'bg-blue-500' : 'bg-emerald-500';
      return (
        <span
          key={stage.index}
          className={`relative h-1.5 flex-1 overflow-hidden rounded-full ${active ? 'bg-blue-100' : 'bg-slate-200'}`}
        >
          <span className={`absolute inset-y-0 left-0 rounded-full ${tone}`} style={{ width: `${Math.round(fraction * 100)}%` }} />
        </span>
      );
    })}
  </div>
);

const CopyValue = ({ value, mono = false }) => {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(String(value || ''));
      setCopied(true);
      setTimeout(() => setCopied(false), 1200);
    } catch (error) { /* буфер недоступен — значение видно и так */ }
  };
  if (!value) return <span className="text-slate-400">—</span>;
  return (
    <span style={flowRow('minmax(0, max-content) auto', { columnGap: 4 })}>
      <span className={`truncate text-slate-900 ${mono ? 'font-mono text-[12.5px]' : ''}`}>{value}</span>
      <button
        type="button"
        className="rounded-md p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
        title={copied ? 'Скопировано' : 'Скопировать'}
        aria-label="Скопировать"
        onClick={copy}
      >
        {copied ? <Check size={13} strokeWidth={2.4} /> : <Copy size={13} strokeWidth={2} />}
      </button>
    </span>
  );
};

const SecretValue = ({ revealed, onReveal, busy }) => {
  if (revealed === undefined) {
    return (
      <span style={flowRow('auto auto', { justifyContent: 'start', columnGap: 8 })}>
        <span className="tracking-[0.2em] text-slate-500">••••••</span>
        {onReveal && (
          <button
            type="button"
            className="inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[12px] font-medium text-blue-600 hover:bg-blue-50 disabled:opacity-50"
            onClick={onReveal}
            disabled={busy}
          >
            <Eye size={13} strokeWidth={2} /> Показать
          </button>
        )}
      </span>
    );
  }
  return <CopyValue value={revealed || ''} mono />;
};

/* Поле исполнителя: своё значение, пока он печатает; на выходе из поля — на сервер. */
const FieldInput = ({ field, onSave, onDraft }) => {
  const isSecret = field.type === FLOW_FIELD_SECRET;
  const [value, setValue] = useState(isSecret ? '' : (field.value || ''));
  /* Вписанное, но ещё не сохранённое (поле сохраняется на выходе из него) — блок считает пункт
     заполненным: человек, вписавший последний пароль и сразу нажавший «Отметить выполненной», не
     должен получать «сначала выполните пункты». Сервер к отправке отчёта значение уже сохранит. */
  useEffect(() => { onDraft?.(field.key, isSecret ? value !== '' : value.trim() !== ''); },
    [value, field.key, isSecret, onDraft]);
  const [shown, setShown] = useState(false);
  const saved = useRef(isSecret ? '' : (field.value || ''));
  useEffect(() => {
    if (isSecret) return;
    saved.current = field.value || '';
    setValue(field.value || '');
  }, [field.value, isSecret]);
  const commit = () => {
    const next = isSecret ? value : value.trim();
    if (isSecret && !next) return; // пустое поле пароля — «не меняли», а не «стереть»
    if (!isSecret && next === saved.current) return;
    saved.current = next;
    onSave(field.key, next).then((ok) => { if (ok && isSecret) setValue(''); });
  };
  return (
    <span className="relative block min-w-0">
      <input
        type={isSecret && !shown ? 'password' : 'text'}
        autoComplete={isSecret ? 'new-password' : 'off'}
        className="w-full rounded-lg bg-white px-2.5 py-1.5 pr-8 text-[13px] text-slate-900 ring-1 ring-slate-200 placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-500/60 disabled:opacity-60"
        value={value}
        placeholder={isSecret ? (field.has_value ? 'Вписан — введите новый, чтобы заменить' : 'Пароль') : field.label}
        onChange={(event) => setValue(event.target.value)}
        onBlur={commit}
        onKeyDown={(event) => { if (event.key === 'Enter') { event.preventDefault(); event.currentTarget.blur(); } }}
      />
      {isSecret && (
        <button
          type="button"
          className="absolute right-1.5 top-1/2 -translate-y-1/2 rounded-md p-1 text-slate-400 hover:text-slate-600"
          aria-label={shown ? 'Скрыть пароль' : 'Показать пароль'}
          onClick={() => setShown((prev) => !prev)}
          tabIndex={-1}
        >
          {shown ? <EyeOff size={14} strokeWidth={2} /> : <Eye size={14} strokeWidth={2} />}
        </button>
      )}
    </span>
  );
};

const DoneMark = ({ done }) => (
  <span
    className={`inline-flex h-[17px] w-[17px] items-center justify-center rounded-full ${
      done ? 'bg-emerald-500 text-white' : 'ring-1 ring-inset ring-slate-300'
    }`}
    aria-hidden="true"
  >
    {done && <Check size={11} strokeWidth={3} />}
  </span>
);

/* Пункты задачи этапа. editable — исполнитель заполняет; иначе — только чтение: у
   невыполненного пункта пустые поля не перечисляются (прочерки были бы шумом). */
export const FlowStepItems = ({ step, editable, busy, onToggle, onSaveField, onDraft, revealed, onReveal, revealing }) => (
  <div className="space-y-2">
    {(step.items || []).map((item) => {
      const fields = editable
        ? item.fields
        : item.fields.filter((field) => (field.type === FLOW_FIELD_SECRET ? field.has_value : Boolean(field.value)));
      return (
        <div key={item.key} className="rounded-xl bg-white px-3 py-2.5 ring-1 ring-slate-200/70">
          <div style={flowRow('auto minmax(0, 1fr)', { alignItems: 'start' })}>
            <span className="pt-0.5">
              {item.kind === 'check' && editable ? (
                <input
                  type="checkbox"
                  className="h-[17px] w-[17px] accent-emerald-500"
                  checked={Boolean(item.done)}
                  disabled={busy}
                  onChange={() => onToggle?.(item.key, !item.done)}
                  aria-label={item.title}
                />
              ) : (
                <DoneMark done={item.done} />
              )}
            </span>
            <div className="min-w-0">
              <div className={`text-[13.5px] font-medium ${item.done ? 'text-slate-500' : 'text-slate-900'}`}>{item.title}</div>
              {fields.length > 0 && (
                <div className="mt-2 space-y-1.5">
                  {fields.map((field) => (
                    <div key={field.key} className="text-[13px]" style={flowRow('minmax(56px, max-content) minmax(0, 1fr)')}>
                      <span className="text-slate-500">{field.label}</span>
                      {editable ? (
                        <FieldInput field={field} onSave={onSaveField} onDraft={onDraft} />
                      ) : field.type === FLOW_FIELD_SECRET ? (
                        <SecretValue
                          revealed={revealed ? revealed[field.key] : undefined}
                          onReveal={onReveal}
                          busy={revealing}
                        />
                      ) : (
                        <CopyValue value={field.value} />
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      );
    })}
  </div>
);

const TaskFlowStepBlock = ({ task, apiBaseUrl, buildHeaders, notify, onOpenRun, onMissingChange }) => {
  const taskId = task?.id;
  const [block, setBlock] = useState(null);
  const [busy, setBusy] = useState(false);
  const [revealed, setRevealed] = useState(null);
  const [revealing, setRevealing] = useState(false);
  const [earlierOpen, setEarlierOpen] = useState(false);
  const [drafts, setDrafts] = useState({});
  const onDraft = useCallback((key, filled) => {
    setDrafts((prev) => (prev[key] === filled ? prev : { ...prev, [key]: filled }));
  }, []);
  const statusKey = `${taskId}:${task?.status}:${task?.updated_at}`;

  /* Блок перечитывается при смене задачи и её статуса: сдали — поля закрылись,
     вернули — снова открыты. Пароли, открытые «Показать», при этом забываются. */
  useEffect(() => {
    if (!taskId) return undefined;
    let alive = true;
    axios.get(`${apiBaseUrl}/api/task_flows/tasks/${taskId}`, { headers: buildHeaders() })
      .then((res) => { if (alive) setBlock(res?.data || null); })
      .catch(() => { if (alive) setBlock(null); });
    return () => { alive = false; };
    // statusKey включает статус и время правки задачи.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [statusKey, apiBaseUrl, buildHeaders]);
  useEffect(() => { setBlock(null); setRevealed(null); setEarlierOpen(false); setDrafts({}); }, [taskId]);

  const step = flowBlockStep(block);

  const patch = useCallback(async (body) => {
    if (!step) return false;
    setBusy(true);
    try {
      const res = await axios.patch(`${apiBaseUrl}/api/task_flows/steps/${step.id}`, body, { headers: buildHeaders() });
      setBlock(res?.data || null);
      return true;
    } catch (error) {
      notify?.(errorText(error, 'Не удалось сохранить пункт'), 'error');
      return false;
    } finally {
      setBusy(false);
    }
  }, [apiBaseUrl, buildHeaders, notify, step]);

  const reveal = useCallback(async () => {
    if (!step) return;
    setRevealing(true);
    try {
      const res = await axios.get(`${apiBaseUrl}/api/task_flows/steps/${step.id}/secrets`, { headers: buildHeaders() });
      setRevealed(res?.data?.secrets || {});
    } catch (error) {
      notify?.(errorText(error, 'Не удалось открыть пароль'), 'error');
    } finally {
      setRevealing(false);
    }
  }, [apiBaseUrl, buildHeaders, notify, step]);

  /* Шапка — сразу из самой задачи (task.flow), чтобы карточка не прыгала, пока
     пункты едут с сервера. */
  const flow = task?.flow || {};
  const title = block?.title || flow.title || '';
  const canOpenRun = Boolean(block?.is_initiator) && typeof onOpenRun === 'function';
  const stageIndex = step
    ? (block.stages || []).findIndex((stage) => (stage.steps || []).some((item) => item.id === step.id))
    : -1;
  /* В шапке — этап САМОЙ задачи (её задача из этапа 1, даже когда процесс уже на этапе 2); ход
     всего процесса показывает полоса под шапкой. */
  const stageTitle = stageIndex >= 0 ? block.stages[stageIndex]?.title : '';
  const runState = block?.status === 'done' ? ' · процесс завершён' : block?.status === 'cancelled' ? ' · процесс остановлен' : '';
  const subtitle = step
    ? `${block.name} · Этап ${stageIndex + 1} из ${block.stage_count}${stageTitle ? ` · ${stageTitle}` : ''}${runState}`
    : `${flow.name || 'Процесс'} · Этап ${flow.stage || 1} из ${flow.stages || 1}`;
  const items = step?.items || [];
  const done = items.filter((item) => item.done).length;
  /* Сколько обязательных пунктов осталось исполнителю: карточка по этому числу не даёт открыть
     окно сдачи раньше времени (сервер всё равно не примет — FLOW_STEP_INCOMPLETE). */
  const missing = flowStepMissing(step, drafts);
  useEffect(() => { onMissingChange?.(missing); }, [missing, onMissingChange]);
  // Строки прошлых этапов — исполнителю следующих (без паролей) и стороне инициатора.
  const earlier = step
    ? (block.stages || []).slice(0, Math.max(0, stageIndex))
      .flatMap((stage) => (stage.steps || []).filter((item) => (item.items || []).some((entry) => entry.fields.length)))
    : [];

  return (
    <div className="tv-flow-block rounded-2xl bg-slate-50 p-3.5 ring-1 ring-slate-200/70">
      <button
        type="button"
        className="w-full text-left disabled:cursor-default"
        style={flowRow('auto minmax(0, 1fr) auto')}
        onClick={() => onOpenRun?.(block.id)}
        disabled={!canOpenRun}
        title={canOpenRun ? 'Открыть ход процесса' : undefined}
      >
        <span className="inline-flex h-8 w-8 items-center justify-center rounded-full bg-violet-500 text-white">
          <Workflow size={16} strokeWidth={2.2} />
        </span>
        <span className="min-w-0">
          <span className="block truncate text-[13.5px] font-semibold text-slate-900">{title}</span>
          <span className="block truncate text-[12px] text-slate-500">{subtitle}</span>
        </span>
        {canOpenRun ? <ChevronRight size={16} strokeWidth={2} className="text-slate-400" /> : <span />}
      </button>
      {block && <FlowStageBar run={block} className="mt-2.5" />}

      {(block?.launch_values || []).length > 0 && (
        <div className="mt-3 text-[13px]" style={{ display: 'grid', gridTemplateColumns: 'max-content minmax(0, 1fr)', columnGap: 12, rowGap: 4 }}>
          {block.launch_values.map((row) => (
            <React.Fragment key={row.key}>
              <span className="text-slate-500">{row.label}</span>
              <span className="min-w-0 text-slate-900">{row.value}</span>
            </React.Fragment>
          ))}
        </div>
      )}

      {items.length > 0 && step.value_access !== 'none' && (
        <div className="mt-3">
          <div className="mb-1.5 px-0.5 text-[11.5px] font-semibold uppercase tracking-wide text-slate-500">
            Пункты · {done}/{items.length}
          </div>
          <FlowStepItems
            step={step}
            editable={step.can_edit}
            busy={busy}
            onToggle={(key, value) => patch({ checks: { [key]: value } })}
            onSaveField={(key, value) => patch({ values: { [key]: value } })}
            onDraft={onDraft}
            revealed={revealed}
            onReveal={reveal}
            revealing={revealing}
          />
        </div>
      )}

      {earlier.length > 0 && (
        <div className="mt-3">
          <button
            type="button"
            className="inline-flex items-center gap-1 text-[12.5px] font-medium text-blue-600 hover:text-blue-700"
            aria-expanded={earlierOpen}
            onClick={() => setEarlierOpen((prev) => !prev)}
          >
            <ChevronRight
              size={14}
              strokeWidth={2.2}
              className={`transition-transform ${earlierOpen ? 'rotate-90' : ''}`}
            />
            Данные прошлых этапов
          </button>
          {earlierOpen && (
            <div className="mt-2 space-y-2">
              {earlier.map((item) => (
                <div key={item.id}>
                  <div className="mb-1 px-0.5 text-[12px] text-slate-500">{item.board?.name} · {item.title}</div>
                  <FlowStepItems step={item} editable={false} revealed={null} onReveal={null} />
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export default TaskFlowStepBlock;
