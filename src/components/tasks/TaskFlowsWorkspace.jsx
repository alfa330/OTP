import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { Check, ChevronRight, Play, Plus, RotateCcw, Workflow } from 'lucide-react';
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
import useIsMobileShell from '../common/useIsMobileShell';
import TaskFlowEditor from './TaskFlowEditor';
import { FlowStageBar, FlowStepItems, flowRow } from './TaskFlowStepBlock';
import {
  FLOW_TONE_COLOR,
  flowPendingBoards,
  flowRouteLabel,
  flowRunStatusLabel,
  flowStageCountLabel,
  flowStepSpentLabel,
  flowStepStateText,
  flowStepStatus,
  flowTimingLabel,
  flowWaitingTimingLabel,
  formatFlowMoment,
} from './taskFlows';

/*
 * Вкладка «Процессы» раздела «Задачи» (владелец 08.12.2026: «flow задачи»).
 *
 * Сверху — процессы, которые человек запускает (админ раздела ещё и собирает их в
 * конструкторе). Ниже — запуски его отдела: у каждого полоса этапов и главное для
 * инициатора — какие отделы свою часть ещё не сделали. Карточка запуска открывает ход
 * целиком: этапы, задачи отделов со статусом, когда поступили и сданы, и вписанные
 * отделами данные (пароль — по «Показать»).
 *
 * Вкладка видна, только если сервер знает «Процессы» и человеку есть что в них делать:
 * фронт выезжает раньше бэкенда (useTaskFlowsOverview — запрос без ответа = вкладки нет).
 */

const errorText = (error, fallback) => error?.response?.data?.error || fallback;

const STATUS_OPTIONS = [
  { value: 'active', label: 'Идут' },
  { value: 'done', label: 'Завершены' },
  { value: 'cancelled', label: 'Остановлены' },
];

/* Обзор вкладки: процессы, запуски выбранного статуса и счётчики. available — показывать
   ли вкладку: null — ещё не знаем, false — сервер «Процессов» не знает или делать в них
   человеку нечего. */
export const useTaskFlowsOverview = ({ apiBaseUrl, buildHeaders, userId }) => {
  const [status, setStatus] = useState('active');
  const [data, setData] = useState(null);
  const [failed, setFailed] = useState(false);
  const [loading, setLoading] = useState(false);
  const load = useCallback(async (nextStatus) => {
    const wanted = nextStatus || 'active';
    setLoading(true);
    try {
      const res = await axios.get(`${apiBaseUrl}/api/task_flows`, { headers: buildHeaders(), params: { status: wanted } });
      setData(res?.data || null);
      setStatus(wanted);
      setFailed(false);
      return res?.data || null;
    } catch (error) {
      setFailed(true);
      return null;
    } finally {
      setLoading(false);
    }
  }, [apiBaseUrl, buildHeaders]);
  useEffect(() => {
    if (!userId) return;
    load('active');
  }, [userId, load]);
  const counts = data?.counts || {};
  const available = failed
    ? false
    : data === null
      ? null
      : Boolean(data.can_manage || (data.templates || []).length
        || Object.values(counts).some((value) => Number(value) > 0));
  return { status, data, loading, available, load };
};

const Dot = ({ tone }) => (
  <span className="inline-block h-2 w-2 rounded-full" style={{ background: FLOW_TONE_COLOR[tone] || FLOW_TONE_COLOR.gray }} aria-hidden="true" />
);

/* Точка и слово одной строкой — сеткой: оболочка телефона переносит `flex gap-*`. */
const DotLine = ({ tone, children, className = '' }) => (
  <span className={className} style={flowRow('auto minmax(0, 1fr)', { columnGap: 6 })}>
    <Dot tone={tone} />
    <span className="truncate">{children}</span>
  </span>
);

const RunCard = ({ run, onOpen }) => {
  const pending = flowPendingBoards(run);
  let line = null;
  if (run.status === 'done') {
    line = { tone: 'green', text: `Завершён ${formatFlowMoment(run.finished_at)}` };
  } else if (run.status === 'cancelled') {
    line = { tone: 'gray', text: `Остановлен ${formatFlowMoment(run.cancelled_at)}` };
  } else if (pending.length) {
    line = { tone: 'amber', text: `Ждём: ${pending.join(', ')}` };
  }
  return (
    <button
      type="button"
      onClick={onOpen}
      className="group flex w-full flex-col gap-2 rounded-2xl bg-white p-3.5 text-left ring-1 ring-slate-200/70 shadow-[0_1px_2px_rgba(15,23,42,0.04)] transition hover:ring-slate-300 hover:shadow-sm"
    >
      <span className="w-full" style={flowRow('minmax(0, 1fr) auto', { alignItems: 'start' })}>
        <span className="min-w-0">
          <span className="block truncate text-[15px] font-semibold text-slate-900">{run.title}</span>
          <span className="block truncate text-[12px] text-slate-500">{run.name}</span>
        </span>
        <ChevronRight size={16} strokeWidth={2} className="mt-0.5 text-slate-300 group-hover:text-slate-400" />
      </span>
      <FlowStageBar run={run} className="w-full" />
      <span className="block w-full truncate text-[12.5px] text-slate-700">{flowRunStatusLabel(run)}</span>
      {line && <DotLine tone={line.tone} className="w-full text-[12.5px] text-slate-600">{line.text}</DotLine>}
      <span className="block truncate text-[11.5px] text-slate-400">
        {formatFlowMoment(run.created_at)}{run.launched_by?.name ? ` · ${run.launched_by.name}` : ''}
      </span>
    </button>
  );
};

const TemplateTile = ({ template, onLaunch, onEdit, onArchive }) => {
  const stages = (template.definition?.stages || []).length;
  const menu = template.can_edit ? [
    { key: 'edit', label: 'Изменить', onSelect: onEdit },
    { key: 'archive', label: template.is_archived ? 'Вернуть из архива' : 'В архив', danger: !template.is_archived, onSelect: onArchive },
  ] : [];
  return (
    <div className={`flex min-w-0 flex-col gap-2 rounded-2xl bg-white p-3.5 ring-1 ring-slate-200/70 shadow-[0_1px_2px_rgba(15,23,42,0.04)] ${template.is_archived ? 'opacity-60' : ''}`}>
      <div style={flowRow('auto minmax(0, 1fr) auto')}>
        <span className="inline-flex h-9 w-9 items-center justify-center rounded-full bg-violet-500 text-white">
          <Workflow size={17} strokeWidth={2.2} />
        </span>
        <span className="min-w-0">
          <span className="block truncate text-[14px] font-semibold text-slate-900">{template.name}</span>
          <span className="block truncate text-[12px] text-slate-500">
            {template.is_archived ? 'В архиве' : flowStageCountLabel(stages)}
          </span>
        </span>
        {menu.length > 0 ? <IosMenu label="Процесс" items={menu} /> : <span />}
      </div>
      <span className="line-clamp-2 min-h-[32px] text-[12px] leading-4 text-slate-500" title={flowRouteLabel(template)}>
        {flowRouteLabel(template)}
      </span>
      {template.can_launch && (
        <button
          type="button"
          onClick={onLaunch}
          className="inline-flex w-fit items-center gap-1.5 rounded-full bg-slate-100 px-3.5 py-1.5 text-[12.5px] font-semibold text-blue-600 transition hover:bg-slate-200 active:scale-[0.98]"
        >
          <Play size={12} strokeWidth={2.6} /> Запустить
        </button>
      )}
    </div>
  );
};

/* Окно запуска: процесс (если их несколько) → название запуска и поля → «Запустить». */
const LaunchSheet = ({ open, templates, initialTemplateId, onClose, onLaunched, apiBaseUrl, buildHeaders, notify }) => {
  const launchable = useMemo(() => (templates || []).filter((item) => item.can_launch), [templates]);
  const [templateId, setTemplateId] = useState(null);
  const [title, setTitle] = useState('');
  const [values, setValues] = useState({});
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (!open) return;
    setTemplateId(initialTemplateId || (launchable.length === 1 ? launchable[0].id : null));
    setTitle('');
    setValues({});
    setTried(false);
  }, [open, initialTemplateId, launchable]);
  const template = launchable.find((item) => item.id === templateId) || null;
  const definition = template?.definition || {};
  const fields = definition.launch_fields || [];
  const missingTitle = !title.trim();
  const missingFields = fields.filter((field) => field.required && !String(values[field.key] || '').trim());

  const launch = async () => {
    setTried(true);
    if (!template || missingTitle || missingFields.length) return;
    setBusy(true);
    try {
      const res = await axios.post(`${apiBaseUrl}/api/task_flows/runs`,
        { template_id: template.id, title: title.trim(), values }, { headers: buildHeaders() });
      const run = res?.data;
      const first = (run?.stages || [])[0];
      const boards = [...new Set((first?.steps || []).filter((step) => step.status !== 'scheduled')
        .map((step) => step.board?.name).filter(Boolean))];
      notify?.(boards.length ? `Процесс запущен — задачи поступили: ${boards.join(', ')}` : 'Процесс запущен');
      onLaunched?.(run);
    } catch (error) {
      notify?.(errorText(error, 'Не удалось запустить процесс'), 'error');
    } finally {
      setBusy(false);
    }
  };

  return (
    <IosModal
      open={open}
      onClose={onClose}
      onBack={template && launchable.length > 1 && !initialTemplateId ? () => setTemplateId(null) : null}
      title={template ? template.name : 'Запустить процесс'}
      subtitle={template ? flowStageCountLabel((definition.stages || []).length) : 'Выберите процесс'}
      maxWidth="max-w-lg"
      footer={template ? (
        <div className="flex w-full justify-end gap-2">
          <button type="button" className={iosBtnSecondary} onClick={onClose}>Отмена</button>
          <button type="button" className={iosBtnPrimary} onClick={launch} disabled={busy}>
            <Play size={14} strokeWidth={2.6} /> {busy ? 'Запускаю…' : 'Запустить'}
          </button>
        </div>
      ) : null}
    >
      {!template ? (
        <div className="space-y-2">
          {launchable.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setTemplateId(item.id)}
              className={`${iosCard} w-full p-3 text-left transition hover:ring-slate-300`}
              style={flowRow('auto minmax(0, 1fr) auto', { columnGap: 12 })}
            >
              <span className="inline-flex h-9 w-9 items-center justify-center rounded-full bg-violet-500 text-white">
                <Workflow size={17} strokeWidth={2.2} />
              </span>
              <span className="min-w-0">
                <span className="block truncate text-[14px] font-semibold text-slate-900">{item.name}</span>
                <span className="block truncate text-[12px] text-slate-500">{flowRouteLabel(item)}</span>
              </span>
              <ChevronRight size={16} strokeWidth={2} className="text-slate-300" />
            </button>
          ))}
          {!launchable.length && <div className="py-6 text-center text-[13px] text-slate-500">Процессов для запуска нет</div>}
        </div>
      ) : (
        <div className="space-y-4">
          <div className="space-y-2.5">
            <label className="block">
              <span className={iosGroupLabel}>{definition.title_label || 'Название'}</span>
              <input
                autoFocus
                className={`${iosInput} mt-1.5 ${tried && missingTitle ? 'ring-2 ring-rose-400' : ''}`}
                value={title}
                maxLength={200}
                placeholder="Например, Иванов Иван"
                onChange={(event) => setTitle(event.target.value)}
                onKeyDown={(event) => { if (event.key === 'Enter') launch(); }}
              />
            </label>
            {fields.map((field) => (
              <label key={field.key} className="block">
                <span className={iosGroupLabel}>{field.label}{field.required ? '' : ' — по желанию'}</span>
                <input
                  className={`${iosInput} mt-1.5 ${tried && missingFields.includes(field) ? 'ring-2 ring-rose-400' : ''}`}
                  value={values[field.key] || ''}
                  maxLength={500}
                  onChange={(event) => setValues((prev) => ({ ...prev, [field.key]: event.target.value }))}
                />
              </label>
            ))}
          </div>
          <div>
            <div className={iosGroupLabel}>Как пойдёт</div>
            <ol className={`${iosCard} mt-1.5 divide-y divide-slate-100`}>
              {(definition.stages || []).map((stage, index) => (
                <li key={stage.key} className="px-3.5 py-2.5" style={flowRow('auto minmax(0, 1fr)', { alignItems: 'start', columnGap: 12 })}>
                  <span className="mt-0.5 inline-flex h-5 w-5 items-center justify-center rounded-full bg-slate-100 text-[11px] font-semibold text-slate-600">
                    {index + 1}
                  </span>
                  <span className="min-w-0 space-y-0.5">
                    {(stage.steps || []).map((step) => (
                      <span key={step.key} className="block truncate text-[13px]">
                        <span className="font-medium text-slate-900">
                          {template.boards?.[String(step.project_id)]?.name || 'Доска'}
                        </span>
                        <span className="text-slate-500"> · {step.title}</span>
                        {Number(step.delay_minutes) > 0 && (
                          <span className="text-[12px] text-slate-400"> · {flowTimingLabel({ delay_minutes: step.delay_minutes })}</span>
                        )}
                      </span>
                    ))}
                  </span>
                </li>
              ))}
            </ol>
          </div>
        </div>
      )}
    </IosModal>
  );
};

/* Ход запуска целиком: этапы → задачи отделов, когда поступили и сданы, вписанные данные. */
const RunSheet = ({ runId, onClose, onChanged, onOpenTask, apiBaseUrl, buildHeaders, notify }) => {
  const [run, setRun] = useState(null);
  const [revealed, setRevealed] = useState({});
  const [busyKey, setBusyKey] = useState('');
  const [confirmStop, setConfirmStop] = useState(false);
  const open = Boolean(runId);
  /* Закрыть и сообщить — через ref: хозяин окна передаёт новые функции на каждой
     перерисовке, и в зависимостях они перечитывали бы запуск по кругу. */
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const notifyRef = useRef(notify);
  notifyRef.current = notify;

  useEffect(() => {
    if (!runId) return undefined;
    setRun(null);
    setRevealed({});
    setConfirmStop(false);
    let alive = true;
    axios.get(`${apiBaseUrl}/api/task_flows/runs/${runId}`, { headers: buildHeaders() })
      .then((res) => { if (alive) setRun(res?.data || null); })
      .catch((error) => {
        if (!alive) return;
        notifyRef.current?.(errorText(error, 'Не удалось открыть запуск'), 'error');
        onCloseRef.current?.();
      });
    return () => { alive = false; };
  }, [runId, apiBaseUrl, buildHeaders]);

  const reveal = async (step) => {
    setBusyKey(`reveal:${step.id}`);
    try {
      const res = await axios.get(`${apiBaseUrl}/api/task_flows/steps/${step.id}/secrets`, { headers: buildHeaders() });
      setRevealed((prev) => ({ ...prev, [step.id]: res?.data?.secrets || {} }));
    } catch (error) {
      notify?.(errorText(error, 'Не удалось открыть пароль'), 'error');
    } finally {
      setBusyKey('');
    }
  };

  const act = async (key, url, message) => {
    setBusyKey(key);
    try {
      const res = await axios.post(url, {}, { headers: buildHeaders() });
      setRun(res?.data || null);
      setConfirmStop(false);
      notify?.(message);
      onChanged?.();
    } catch (error) {
      notify?.(errorText(error, 'Не удалось выполнить действие'), 'error');
    } finally {
      setBusyKey('');
    }
  };

  const footer = run?.can_manage ? (
    <div className="flex w-full items-center justify-end gap-2">
      {confirmStop ? (
        <>
          <span className="mr-auto text-[12.5px] text-slate-500">Задачи, которые уже поступили, останутся у отделов</span>
          <button type="button" className={iosBtnSecondary} onClick={() => setConfirmStop(false)}>Не останавливать</button>
          <button
            type="button"
            className="inline-flex items-center justify-center rounded-xl bg-rose-600 px-4 py-2.5 text-[13.5px] font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
            disabled={busyKey === 'cancel'}
            onClick={() => act('cancel', `${apiBaseUrl}/api/task_flows/runs/${run.id}/cancel`, 'Процесс остановлен')}
          >
            Остановить
          </button>
        </>
      ) : (
        <button type="button" className="rounded-xl px-3 py-2 text-[13px] font-medium text-rose-600 hover:bg-rose-50" onClick={() => setConfirmStop(true)}>
          Остановить процесс
        </button>
      )}
    </div>
  ) : null;

  return (
    <IosModal
      open={open}
      onClose={onClose}
      title={run?.title || 'Запуск'}
      subtitle={run ? `${run.name} · ${flowRunStatusLabel(run)}` : ''}
      maxWidth="max-w-3xl"
      footer={footer}
    >
      {!run ? (
        <div className="space-y-2">
          {[0, 1, 2].map((index) => <div key={index} className="h-16 animate-pulse rounded-2xl bg-slate-100" />)}
        </div>
      ) : (
        <div className="space-y-4">
          <FlowStageBar run={run} />
          {(run.launch_values || []).length > 0 && (
            <div className={`${iosCard} divide-y divide-slate-100`}>
              {run.launch_values.map((row) => (
                <div key={row.key} className="flex items-baseline gap-3 px-3.5 py-2 text-[13px]">
                  <span className="w-[140px] shrink-0 text-slate-500">{row.label}</span>
                  <span className="min-w-0 flex-1 text-slate-900">{row.value}</span>
                </div>
              ))}
            </div>
          )}
          <ol className="space-y-3">
            {(run.stages || []).map((stage) => (
              <li key={stage.index}>
                <div className="mb-1.5 px-0.5" style={flowRow('auto minmax(0, 1fr)', { columnGap: 8 })}>
                  <span className={`inline-flex h-5 w-5 items-center justify-center rounded-full text-[11px] font-semibold ${
                    stage.state === 'done' ? 'bg-emerald-500 text-white'
                      : stage.state === 'active' ? 'bg-blue-500 text-white' : 'bg-slate-200 text-slate-500'
                  }`}>
                    {stage.state === 'done' ? <Check size={12} strokeWidth={3} /> : stage.index + 1}
                  </span>
                  <span className="truncate text-[13.5px] font-semibold text-slate-900">
                    {stage.label}
                    {stage.state === 'waiting' && <span className="ml-2 text-[12px] font-normal text-slate-400">ждёт прошлый этап</span>}
                  </span>
                </div>
                <div className="space-y-2 pl-7">
                  {(stage.steps || []).map((step) => {
                    const meta = flowStepStatus(step.status);
                    const people = (step.task?.assignees || []).map((person) => person.name).join(', ');
                    const spent = flowStepSpentLabel(step);
                    const waiting = step.status === 'waiting';
                    const facts = [
                      people,
                      step.opened_at ? `поступила ${formatFlowMoment(step.opened_at)}` : (waiting ? flowWaitingTimingLabel(step) : ''),
                      step.completed_at ? `сдана ${formatFlowMoment(step.completed_at)}${spent ? ` · за ${spent}` : ''}` : '',
                    ].filter(Boolean).join(' · ');
                    return (
                      <div key={step.id} className={`${iosCard} p-3`}>
                        <div style={flowRow('minmax(0, 1fr) auto auto', { alignItems: 'start' })}>
                          <span className="min-w-0">
                            <span className="block truncate text-[12px] font-semibold text-violet-600">{step.board?.name}</span>
                            <span className="block truncate text-[13.5px] font-medium text-slate-900">{step.title}</span>
                          </span>
                          {/* У ждущего этапа «ждёт» уже сказано в его шапке — второй раз не пишем. */}
                          {waiting ? <span /> : (
                            <DotLine tone={meta.tone} className="text-[12.5px] text-slate-700">{flowStepStateText(step)}</DotLine>
                          )}
                          {step.task?.id && typeof onOpenTask === 'function' ? (
                            <button
                              type="button"
                              className="rounded-full bg-slate-100 px-2.5 py-0.5 text-[12px] font-semibold text-blue-600 hover:bg-slate-200"
                              onClick={() => onOpenTask(step.task.id)}
                            >
                              {step.task.key || 'Задача'}
                            </button>
                          ) : <span />}
                        </div>
                        {facts && <div className="mt-1 truncate text-[12px] text-slate-500">{facts}</div>}
                        {step.status === 'blocked' && run.can_manage && (
                          <button
                            type="button"
                            className="mt-2 inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-3 py-1 text-[12.5px] font-semibold text-blue-600 hover:bg-slate-200 disabled:opacity-50"
                            disabled={busyKey === `retry:${step.id}`}
                            onClick={() => act(`retry:${step.id}`, `${apiBaseUrl}/api/task_flows/runs/${run.id}/steps/${step.id}/retry`, 'Задача поставлена снова')}
                          >
                            <RotateCcw size={13} strokeWidth={2.4} /> Поставить снова
                          </button>
                        )}
                        {(step.items || []).length > 0 && step.value_access !== 'none' && step.status !== 'waiting' && (
                          <div className="mt-2.5">
                            <FlowStepItems
                              step={step}
                              editable={false}
                              revealed={revealed[step.id]}
                              onReveal={() => reveal(step)}
                              revealing={busyKey === `reveal:${step.id}`}
                            />
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              </li>
            ))}
          </ol>
        </div>
      )}
    </IosModal>
  );
};

const TaskFlowsWorkspace = ({
  flows,
  apiBaseUrl,
  buildHeaders,
  notify,
  onOpenTask,
  focusRunId = null,
  onFocusHandled,
}) => {
  const { data, status, load } = flows;
  const [launch, setLaunch] = useState(null); // { templateId }
  const [runId, setRunId] = useState(null);
  const [editor, setEditor] = useState(null); // { template, example }

  useEffect(() => {
    if (!focusRunId) return;
    setRunId(Number(focusRunId));
    onFocusHandled?.();
  }, [focusRunId, onFocusHandled]);

  const templates = data?.templates || [];
  const runs = data?.runs || [];
  const counts = data?.counts || {};
  const canManage = Boolean(data?.can_manage);
  const visibleTemplates = templates.filter((item) => item.can_launch || item.can_edit);
  const reload = useCallback(() => load(status), [load, status]);

  const archive = async (template) => {
    try {
      await axios.post(`${apiBaseUrl}/api/task_flows/templates/${template.id}/archive`,
        { archived: !template.is_archived }, { headers: buildHeaders() });
      notify?.(template.is_archived ? 'Процесс возвращён из архива' : 'Процесс в архиве — запускать его больше нельзя');
      reload();
    } catch (error) {
      notify?.(errorText(error, 'Не удалось изменить процесс'), 'error');
    }
  };

  const statusOptions = STATUS_OPTIONS.map((option) => ({ ...option, count: Number(counts[option.value]) || 0 }));
  const isMobileShell = useIsMobileShell();

  return (
    <div className="tv-flows space-y-6">
      <section className="space-y-2.5">
        <div className="flex items-center justify-between gap-3">
          <span className="tv-section-title heading">Процессы</span>
          {/* «Запустить» — на плитке своего процесса: второй такой кнопки в шапке нет. */}
          {canManage && visibleTemplates.length > 0 && (
            <button type="button" className={iosBtnSecondary} onClick={() => setEditor({ template: null, example: false })}>
              <Plus size={15} strokeWidth={2.2} /> Новый процесс
            </button>
          )}
        </div>
        {visibleTemplates.length > 0 ? (
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
            {visibleTemplates.map((template) => (
              <TemplateTile
                key={template.id}
                template={template}
                onLaunch={() => setLaunch({ templateId: template.id })}
                onEdit={() => setEditor({ template, example: false })}
                onArchive={() => archive(template)}
              />
            ))}
          </div>
        ) : (
          <div className={`${iosCard} flex flex-col items-center gap-2 px-6 py-8 text-center`}>
            <span className="inline-flex h-11 w-11 items-center justify-center rounded-full bg-violet-500 text-white">
              <Workflow size={20} strokeWidth={2.2} />
            </span>
            <div className="text-[15px] font-semibold text-slate-900">Процессов пока нет</div>
            <div className="max-w-md text-[13px] text-slate-500">
              Процесс — задачи для нескольких отделов по очереди: следующий отдел получает свою задачу, когда предыдущие сдали свои.
            </div>
            {canManage && (
              <div className="mt-1 flex flex-wrap justify-center gap-2">
                <button type="button" className={iosBtnPrimary} onClick={() => setEditor({ template: null, example: false })}>
                  <Plus size={15} strokeWidth={2.2} /> Собрать процесс
                </button>
                <button type="button" className={iosBtnSecondary} onClick={() => setEditor({ template: null, example: true })}>
                  Начать с примера «Оформление сотрудника»
                </button>
              </div>
            )}
          </div>
        )}
      </section>

      <section className="space-y-2.5">
        <div className={isMobileShell ? 'space-y-2' : 'flex items-center justify-between gap-3'}>
          <span className="tv-section-title heading">Запуски</span>
          <IosSegmented value={status} options={statusOptions} onChange={(next) => load(next)} stretch={isMobileShell} />
        </div>
        {runs.length > 0 ? (
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
            {runs.map((run) => <RunCard key={run.id} run={run} onOpen={() => setRunId(run.id)} />)}
          </div>
        ) : (
          <div className={`${iosCard} px-6 py-8 text-center text-[13px] text-slate-500`}>
            {status === 'active' ? 'Идущих запусков нет' : status === 'done' ? 'Завершённых запусков нет' : 'Остановленных запусков нет'}
          </div>
        )}
      </section>

      <LaunchSheet
        open={Boolean(launch)}
        templates={templates}
        initialTemplateId={launch?.templateId || null}
        onClose={() => setLaunch(null)}
        onLaunched={(run) => {
          setLaunch(null);
          load('active');
          if (run?.id) setRunId(run.id);
        }}
        apiBaseUrl={apiBaseUrl}
        buildHeaders={buildHeaders}
        notify={notify}
      />
      <RunSheet
        runId={runId}
        onClose={() => setRunId(null)}
        onChanged={reload}
        onOpenTask={onOpenTask ? (taskId) => { setRunId(null); onOpenTask(taskId); } : null}
        apiBaseUrl={apiBaseUrl}
        buildHeaders={buildHeaders}
        notify={notify}
      />
      {canManage && (
        <TaskFlowEditor
          open={Boolean(editor)}
          template={editor?.template || null}
          example={Boolean(editor?.example)}
          onClose={() => setEditor(null)}
          onSaved={reload}
          apiBaseUrl={apiBaseUrl}
          buildHeaders={buildHeaders}
          notify={notify}
        />
      )}
    </div>
  );
};

export default TaskFlowsWorkspace;
