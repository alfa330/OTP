/*
 * Вкладка «Аналитика» раздела «Задачи» (IC-8, ТЗ §11–12; владелец 14.12.2026: «да делай»).
 *
 * Сквозной отчёт по задачам, которые человеку видны на досках: чьи задачи (все
 * доступные, я исполнитель, я постановщик, мои сотрудники, мой отдел), период со
 * сравнением с прошлым таким же, дата отбора и фильтры. Показатели считает сервер
 * (/api/tasks/analytics) — здесь только показ: четыре главные карточки, остальное по
 * «Все показатели», динамика, разрезы. Любое число открывает свои задачи списком,
 * задача — свою карточку; «Выгрузить» — тот же отчёт в Excel.
 * Экран перенесён из ветки IC-8 (после разгрузки 04.12) без оргструктуры.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { ChevronDown, Download, SlidersHorizontal, X } from 'lucide-react';
import CustomSelect from '../ui/CustomSelect';
import { IosDateRangePicker } from '../ui/DateRangePicker';
import InfoHint from '../common/InfoHint';
import {
  ANALYTICS_BASES,
  ANALYTICS_PERIODS,
  BASIS_HINT,
  DIRECTIONS_HINT,
  EMPTY_FILTERS,
  GROUPS,
  GROUP_NAME_HEADERS,
  HEADLINE_METRICS,
  METRIC_HINTS,
  PEOPLE_HINT,
  STATUS_OPTIONS,
  bucketAxisLabel,
  bucketTitle,
  buildAnalyticsParams,
  countFilters,
  formatDay,
  formatMetricValue,
  formatMinutes,
  lastDaysRange,
  metricDelta,
  niceMax,
  taskStatusLabel,
} from './taskAnalytics';
import './task-analytics.css';

const SERIES = [
  { key: 'created', label: 'Поставлено', color: 'var(--ta-created)' },
  { key: 'done', label: 'Завершено', color: 'var(--ta-done)' },
  { key: 'overdue', label: 'Просрочено', color: 'var(--ta-overdue)' },
];

const DRILL_PAGE = 200;

/** Верх столбика скруглён на 4 px, низ прямой — у базовой линии. */
const barPath = (x, y, w, h) => {
  if (h <= 0) return '';
  const r = Math.min(4, w / 2, h);
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
};

const useElementWidth = () => {
  const ref = useRef(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const node = ref.current;
    if (!node) return undefined;
    const update = () => setWidth(node.getBoundingClientRect().width);
    update();
    if (typeof ResizeObserver === 'undefined') return undefined;
    const observer = new ResizeObserver(update);
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  return [ref, width];
};

const DynamicsChart = ({ dynamics }) => {
  const [ref, width] = useElementWidth();
  const [hover, setHover] = useState(null);
  const rows = dynamics?.rows || [];
  const bucket = dynamics?.bucket || 'day';
  const height = 230;
  const pad = { top: 12, right: 8, bottom: 26, left: 34 };
  const innerW = Math.max(0, width - pad.left - pad.right);
  const innerH = height - pad.top - pad.bottom;
  const maxValue = niceMax(Math.max(1, ...rows.flatMap((row) => SERIES.map((s) => Number(row[s.key]) || 0))));
  const band = rows.length ? innerW / rows.length : 0;
  const gap = 2;
  const barW = Math.max(2, Math.min(24, (band * 0.78 - gap * (SERIES.length - 1)) / SERIES.length));
  const groupW = barW * SERIES.length + gap * (SERIES.length - 1);
  const y = (value) => pad.top + innerH - (value / maxValue) * innerH;
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((share) => Math.round(maxValue * share));
  const labelEvery = Math.max(1, Math.ceil(rows.length / Math.max(1, Math.floor(innerW / 58))));

  return (
    <div ref={ref} style={{ position: 'relative' }}>
      {width > 0 && (
        <svg className="ta-chart" width={width} height={height} role="img"
          aria-label="Динамика: поставлено, завершено и просрочено по периодам">
          {ticks.map((tick) => (
            <g key={tick}>
              <line x1={pad.left} x2={width - pad.right} y1={y(tick)} y2={y(tick)} className="ta-chart-grid" />
              <text x={pad.left - 8} y={y(tick)} dy="0.32em" textAnchor="end" className="ta-chart-tick">{tick}</text>
            </g>
          ))}
          {rows.map((row, index) => {
            const x0 = pad.left + band * index + (band - groupW) / 2;
            return (
              <g key={row.start}>
                {SERIES.map((series, sIndex) => {
                  const value = Number(row[series.key]) || 0;
                  const top = y(value);
                  return (
                    <path key={series.key} d={barPath(x0 + sIndex * (barW + gap), top, barW, pad.top + innerH - top)}
                      fill={series.color} opacity={hover === null || hover === index ? 1 : 0.35} />
                  );
                })}
                {index % labelEvery === 0 && (
                  <text x={pad.left + band * index + band / 2} y={height - 8} textAnchor="middle" className="ta-chart-tick">
                    {bucketAxisLabel(row.start, bucket)}
                  </text>
                )}
                <rect x={pad.left + band * index} y={pad.top} width={band} height={innerH} fill="transparent"
                  onMouseEnter={() => setHover(index)} onMouseLeave={() => setHover(null)} />
              </g>
            );
          })}
          <line x1={pad.left} x2={width - pad.right} y1={pad.top + innerH} y2={pad.top + innerH} className="ta-chart-axis" />
        </svg>
      )}
      {hover !== null && rows[hover] && (
        <div
          className="ta-chart-tip"
          style={{
            left: Math.min(Math.max(pad.left + band * hover + band / 2, 90), Math.max(90, width - 90)),
            top: Math.max(4, y(Math.max(...SERIES.map((s) => Number(rows[hover][s.key]) || 0))) - 8),
          }}
        >
          <div className="ta-chart-tip-title">{bucketTitle(rows[hover].start, bucket)}</div>
          {SERIES.map((series) => (
            <div key={series.key} className="ta-chart-tip-row">
              <i style={{ background: series.color }} />
              <span>{series.label}</span>
              <b>{rows[hover][series.key]}</b>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

const DynamicsTable = ({ dynamics }) => (
  <div className="ta-table-wrap">
    <table className="ta-table">
      <thead>
        <tr><th>Период</th>{SERIES.map((s) => <th key={s.key} className="is-num">{s.label}</th>)}</tr>
      </thead>
      <tbody>
        {(dynamics?.rows || []).map((row) => (
          <tr key={row.start}>
            <td>{bucketTitle(row.start, dynamics.bucket)}</td>
            {SERIES.map((s) => <td key={s.key} className="is-num">{row[s.key]}</td>)}
          </tr>
        ))}
      </tbody>
    </table>
  </div>
);

const RateCell = ({ value }) => {
  if (value === null || value === undefined) return <span className="ta-muted">Нет данных</span>;
  return (
    <span className="ta-rate">
      <span className="ta-bar"><span style={{ width: `${Math.max(0, Math.min(100, value))}%` }} /></span>
      <span className="ta-rate-value">{String(value).replace('.', ',')} %</span>
    </span>
  );
};

const GroupTable = ({ rows, onDrill, nameHeader }) => (
  <div className="ta-table-wrap">
    <table className="ta-table">
      <thead>
        <tr>
          <th>{nameHeader}</th>
          <th className="is-num">Всего</th>
          <th className="is-num">Открыто</th>
          <th className="is-num">Завершено</th>
          <th className="is-num">Просрочено</th>
          <th className="is-num">Возвраты</th>
          <th>Доля завершения</th>
          <th>В срок</th>
          <th className="is-num">Среднее исполнение</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={`${row.id ?? row.name}`} className={row.total ? 'is-clickable' : ''}
            onClick={() => row.total && onDrill(row.ids || [], row.name)}>
            <td>{row.name}</td>
            <td className="is-num"><b>{row.total}</b></td>
            <td className="is-num">{row.open}</td>
            <td className="is-num">{row.done}</td>
            <td className="is-num">{row.overdue ? <span className="ta-overdue">{row.overdue}</span> : 0}</td>
            <td className="is-num">{row.returns}</td>
            <td><RateCell value={row.completion_rate} /></td>
            <td><RateCell value={row.on_time_rate} /></td>
            <td className="is-num">
              {row.avg_work === null || row.avg_work === undefined ? <span className="ta-muted">—</span> : formatMinutes(row.avg_work)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
    {!rows.length && <div className="ta-empty">За период задач нет</div>}
  </div>
);

/** Задачи за числом: первые 200 — списком, задача открывает свою карточку. */
const DrillList = ({ drill, apiBaseUrl, buildHeaders, notify, onOpenTask, onClose }) => {
  const [tasks, setTasks] = useState(null);
  useEffect(() => {
    let cancelled = false;
    setTasks(null);
    const ids = (drill.ids || []).slice(0, DRILL_PAGE);
    if (!ids.length) { setTasks([]); return undefined; }
    axios.get(`${apiBaseUrl}/api/tasks`, {
      headers: buildHeaders(),
      params: { ids: ids.join(','), limit: ids.length, offset: 0, summary: 0 },
    })
      .then((res) => { if (!cancelled) setTasks(Array.isArray(res?.data?.tasks) ? res.data.tasks : []); })
      .catch(() => { if (!cancelled) { setTasks([]); notify('Не удалось загрузить задачи', 'error'); } });
    return () => { cancelled = true; };
  }, [drill, apiBaseUrl, buildHeaders, notify]);

  const total = (drill.ids || []).length;
  return (
    <div className="ta-card ta-drill-card">
      <div className="ta-card-head">
        <div>
          <h3 className="ta-card-title">{drill.title}</h3>
          <p className="ta-card-sub">
            Задач: {total}{total > DRILL_PAGE ? ` — здесь первые ${DRILL_PAGE}, весь список — в «Выгрузить»` : ''}
          </p>
        </div>
        <span className="ta-spacer" />
        <button type="button" className="tv-btn tv-btn-ghost" onClick={onClose}>
          <X size={14} strokeWidth={2.2} /> Скрыть
        </button>
      </div>
      {tasks === null && <div className="ta-empty">Загружаю…</div>}
      {tasks && (
        <div className="ta-table-wrap">
          <table className="ta-table ta-drill-table">
            <thead><tr><th>Задача</th><th>Статус</th><th>Исполнители</th><th>Доска</th><th>Срок</th></tr></thead>
            <tbody>
              {tasks.map((task) => (
                <tr key={task.id} className="is-clickable" onClick={() => onOpenTask?.(task)}>
                  <td>
                    <span className="ta-muted">{task.key || `#${task.id}`}</span>{' '}
                    {task.subject}
                  </td>
                  <td>{taskStatusLabel(task)}</td>
                  <td>
                    {Array.isArray(task.assignees) && task.assignees.length
                      ? task.assignees.map((person) => person?.name).filter(Boolean).join(', ')
                      : (task.assignee?.name || '—')}
                  </td>
                  <td className="ta-muted">
                    {task.project?.board_type === 'personal' ? 'Личная' : (task.project?.code || '—')}
                  </td>
                  <td className="ta-nowrap">{task.due_at ? formatDay(task.due_at) : <span className="ta-muted">без срока</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {!tasks.length && <div className="ta-empty">Задач нет</div>}
        </div>
      )}
    </div>
  );
};

/** Фильтр списком: пусто — «все», одно — его подпись, несколько — «Доски: 2». */
const FilterSelect = ({ label, allLabel, options, value, onChange }) => (
  <div className="ta-filter">
    <span className="ta-label">{label}</span>
    <CustomSelect
      variant="ios"
      multiple
      value={value}
      options={options}
      placeholder={allLabel}
      ariaLabel={label}
      searchable={options.length > 8}
      searchPlaceholder="Поиск…"
      renderValue={(values) => {
        if (!values.length) return allLabel;
        if (values.length === 1) return options.find((item) => item.value === values[0])?.label || allLabel;
        return `${label}: ${values.length}`;
      }}
      onChange={(next) => onChange(Array.isArray(next) ? next.map(String) : [])}
    />
  </div>
);

const downloadBlob = (data, fileName) => {
  const url = window.URL.createObjectURL(new Blob([data]));
  const link = document.createElement('a');
  link.href = url;
  link.download = fileName;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.URL.revokeObjectURL(url);
};

const TaskAnalyticsPanel = ({ apiBaseUrl, buildHeaders, notify, onOpenTask }) => {
  // '' — режим выбирает сервер: самый широкий из доступных (ТЗ §11).
  const [mode, setMode] = useState('');
  const [basis, setBasis] = useState('created');
  const [period, setPeriod] = useState('30');
  const [custom, setCustom] = useState(() => lastDaysRange(30));
  const [subRole, setSubRole] = useState('assignee');
  const [subjectId, setSubjectId] = useState('');
  const [filters, setFilters] = useState(EMPTY_FILTERS);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [report, setReport] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [group, setGroup] = useState('boards');
  const [showAll, setShowAll] = useState(false);
  const [asTable, setAsTable] = useState(false);
  const [drill, setDrill] = useState(null);
  const [exporting, setExporting] = useState(false);

  const range = period === 'custom' ? custom : lastDaysRange(Number(period));
  const params = useMemo(
    () => buildAnalyticsParams({ mode, basis, range, subRole, subjectId, filters }),
    // range — новый объект на каждый рендер; зависим от его дат.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [mode, basis, range.from, range.to, subRole, subjectId, filters]
  );

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    axios.get(`${apiBaseUrl}/api/tasks/analytics`, { headers: buildHeaders(), params })
      .then((res) => {
        if (cancelled) return;
        setReport(res.data);
        setError('');
      })
      .catch((e) => { if (!cancelled) setError(e?.response?.data?.error || 'Не удалось посчитать аналитику'); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [apiBaseUrl, buildHeaders, params]);

  useEffect(() => { setDrill(null); }, [params]);

  const exportFile = useCallback(async () => {
    setExporting(true);
    try {
      const res = await axios.get(`${apiBaseUrl}/api/tasks/analytics/export`, {
        headers: buildHeaders(), params, responseType: 'blob',
      });
      downloadBlob(res.data, `Аналитика_задач_${new Date().toISOString().slice(0, 10)}.xlsx`);
    } catch (e) {
      notify('Не удалось сформировать выгрузку', 'error');
    } finally {
      setExporting(false);
    }
  }, [apiBaseUrl, buildHeaders, params, notify]);

  const modeOptions = report?.modes?.length ? report.modes : [{ value: 'assignee', label: 'Я исполнитель' }];
  // Чей отчёт на экране — по ответу сервера: недоступный режим он заменяет своим умолчанием.
  const shownMode = report?.mode || mode;
  const metrics = report?.metrics || [];
  const byKey = useMemo(() => new Map(metrics.map((item) => [item.key, item])), [metrics]);
  const headline = HEADLINE_METRICS.map((key) => byKey.get(key)).filter(Boolean);
  const groups = report?.groups || {};
  // Разрезы — какие прислал сервер: по людям и отделам — только в аналитике руководителя (ТЗ §03–04).
  const groupOptions = GROUPS.filter((item) => Array.isArray(groups[item.value]));
  const activeGroup = groupOptions.some((item) => item.value === group) ? group : 'boards';
  const groupRows = groups[activeGroup] || [];
  const filterCount = countFilters(filters);
  const options = report?.options || {};
  const subjectOptions = [{ value: '', label: 'Все сотрудники' },
    ...(report?.people || []).map((person) => ({
      value: String(person.id), label: person.name, groupLabel: person.department || 'Без отдела',
    }))];

  const openDrill = (ids, title) => setDrill({ ids, title });
  const setFilter = (key, values) => setFilters((prev) => ({ ...prev, [key]: values }));

  return (
    <div className="ta-root">
      <div className="ta-card">
        {/* Одна строка управления: чьи задачи, период, дата отбора; фильтры — по кнопке,
            выгрузка — одной кнопкой (владелец 04.12.2026: разгрузить экран). */}
        <div className="ta-toolbar">
          <div className="ta-mode">
            <CustomSelect variant="ios" value={shownMode} options={modeOptions} ariaLabel="Чьи задачи"
              onChange={(value) => { setMode(String(value)); setSubjectId(''); }} />
          </div>
          <div className="tv-composer-segmented ta-periods" role="group" aria-label="Период">
            {ANALYTICS_PERIODS.map((item) => (
              <button key={item.value} type="button" className={period === item.value ? 'is-active' : ''}
                aria-pressed={period === item.value} onClick={() => setPeriod(item.value)}>
                {item.label}
              </button>
            ))}
          </div>
          {period === 'custom' && (
            <IosDateRangePicker from={custom.from} to={custom.to} portal
              onChange={(next) => next?.from && next?.to && setCustom({ from: next.from, to: next.to })} />
          )}
          <span className="ta-label ta-basis-label">
            Считать по
            <InfoHint side="left" text={BASIS_HINT} />
          </span>
          <div className="ta-basis">
            <CustomSelect variant="ios" value={basis} options={ANALYTICS_BASES} ariaLabel="Считать по"
              onChange={(value) => setBasis(String(value))} />
          </div>
          <span className="ta-spacer" />
          <button type="button" className={`tv-btn tv-btn-ghost ta-filters-btn${filtersOpen || filterCount ? ' is-active' : ''}`}
            aria-expanded={filtersOpen} onClick={() => setFiltersOpen((value) => !value)}>
            <SlidersHorizontal size={14} strokeWidth={2.2} />
            Фильтры{filterCount ? ` · ${filterCount}` : ''}
          </button>
          <button type="button" className="tv-btn tv-btn-ghost" disabled={exporting || !report} onClick={exportFile}>
            <Download size={14} strokeWidth={2.2} />
            {exporting ? 'Готовлю…' : 'Выгрузить'}
          </button>
        </div>

        {shownMode === 'subordinates' && (
          <div className="ta-toolbar ta-toolbar-sub">
            <div className="tv-composer-segmented" role="group" aria-label="Задачи сотрудников">
              {[{ value: 'assignee', label: 'Исполняют' }, { value: 'author', label: 'Поставили' }].map((item) => (
                <button key={item.value} type="button" className={subRole === item.value ? 'is-active' : ''}
                  aria-pressed={subRole === item.value} onClick={() => setSubRole(item.value)}>{item.label}</button>
              ))}
            </div>
            <div className="ta-subject">
              <CustomSelect variant="ios" value={subjectId} options={subjectOptions} ariaLabel="Сотрудник"
                searchable={subjectOptions.length > 8} searchPlaceholder="Поиск по имени…"
                onChange={(value) => setSubjectId(String(value ?? ''))} />
            </div>
          </div>
        )}

        {filtersOpen && (
          <div className="ta-filters">
            <FilterSelect label="Доски" allLabel="Все доски" options={options.boards || []}
              value={filters.projectIds} onChange={(values) => setFilter('projectIds', values)} />
            {/* Отделы и сотрудники — только своей зоны и только в отчётах руководителя (ТЗ §03–04). */}
            {(options.departments || []).length > 0 && (
              <FilterSelect label="Отделы" allLabel="Все отделы" options={options.departments}
                value={filters.departmentIds} onChange={(values) => setFilter('departmentIds', values)} />
            )}
            {(options.people || []).length > 0 && (
              <FilterSelect label="Сотрудники" allLabel="Все сотрудники" options={options.people}
                value={filters.personIds} onChange={(values) => setFilter('personIds', values)} />
            )}
            <FilterSelect label="Статусы" allLabel="Все статусы" options={STATUS_OPTIONS}
              value={filters.statuses} onChange={(values) => setFilter('statuses', values)} />
            {filterCount > 0 && (
              <button type="button" className="ta-link-btn" onClick={() => setFilters(EMPTY_FILTERS)}>Сбросить</button>
            )}
          </div>
        )}

        {report && (
          <p className="ta-period-line">
            {formatDay(report.period?.from)} — {formatDay(report.period?.to)}
            {' '}· сравнение с {formatDay(report.previous_period?.from)} — {formatDay(report.previous_period?.to)}
            {loading ? ' · обновляю…' : ''}
          </p>
        )}
      </div>

      {error && <div className="ta-card"><div className="ta-empty">{error}</div></div>}
      {!report && !error && <div className="ta-card"><div className="ta-empty">Считаю показатели…</div></div>}

      {report && (
        <>
          {report.truncated && (
            <div className="ta-note">Задач больше 20 000 — показатели посчитаны по первым 20 000. Сузьте период или фильтры.</div>
          )}

          <div className="ta-cards">
            {headline.map((metric) => {
              const delta = metricDelta(metric);
              const empty = metric.value === null || metric.value === undefined;
              const ids = metric.ids || [];
              return (
                <div key={metric.key} className="ta-kpi-wrap">
                  <button type="button" className="ta-kpi" disabled={!ids.length}
                    onClick={() => openDrill(ids, metric.label)}
                    title={ids.length ? 'Открыть задачи' : undefined}>
                    <span className="ta-kpi-label">{metric.label}</span>
                    <span className={`ta-kpi-value${empty ? ' is-empty' : ''}`}>{formatMetricValue(metric)}</span>
                    <span className="ta-kpi-foot">
                      {delta.text && <span className={`ta-delta${delta.tone ? ` is-${delta.tone}` : ''}`}>{delta.text}</span>}
                      {metric.previous !== null && metric.previous !== undefined
                        ? <span>было {formatMetricValue({ ...metric, value: metric.previous })}</span>
                        : <span>прошлый период: нет данных</span>}
                    </span>
                  </button>
                  {METRIC_HINTS[metric.key] && (
                    <span className="ta-kpi-hint"><InfoHint side="left" text={METRIC_HINTS[metric.key]} /></span>
                  )}
                </div>
              );
            })}
          </div>

          {drill && (
            <DrillList drill={drill} apiBaseUrl={apiBaseUrl} buildHeaders={buildHeaders} notify={notify}
              onOpenTask={onOpenTask} onClose={() => setDrill(null)} />
          )}

          <div className={showAll ? 'ta-card' : 'ta-more'}>
            <button type="button" className={`ta-more-btn${showAll ? ' is-open' : ''}`} aria-expanded={showAll}
              onClick={() => setShowAll((value) => !value)}>
              <ChevronDown size={15} strokeWidth={2.4} />
              {showAll ? 'Скрыть' : 'Все показатели'} · {metrics.length}
            </button>
            {showAll && (
              <div className="ta-table-wrap ta-all-metrics">
                <table className="ta-table">
                  <thead>
                    <tr>
                      <th>Показатель</th><th className="is-num">Сейчас</th><th className="is-num">Прошлый период</th>
                      <th className="is-num">Разница</th><th className="is-num">Из чего</th>
                    </tr>
                  </thead>
                  <tbody>
                    {metrics.map((metric) => {
                      const delta = metricDelta(metric);
                      const ids = metric.ids || [];
                      return (
                        <tr key={metric.key} className={ids.length ? 'is-clickable' : ''}
                          onClick={() => ids.length && openDrill(ids, metric.label)}>
                          <td>
                            <span className="ta-metric-name">
                              {metric.label}
                              {METRIC_HINTS[metric.key] && (
                                <span onClick={(event) => event.stopPropagation()} role="presentation">
                                  <InfoHint side="right" text={METRIC_HINTS[metric.key]} />
                                </span>
                              )}
                            </span>
                          </td>
                          <td className="is-num"><b>{formatMetricValue(metric)}</b></td>
                          <td className="is-num ta-muted">{formatMetricValue({ ...metric, value: metric.previous })}</td>
                          <td className="is-num">
                            {delta.text
                              ? <span className={`ta-delta${delta.tone ? ` is-${delta.tone}` : ''}`}>{delta.text}</span>
                              : <span className="ta-muted">—</span>}
                          </td>
                          <td className="is-num ta-muted">
                            {metric.denominator !== undefined && metric.denominator !== null
                              ? `${metric.numerator} из ${metric.denominator}` : ''}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          <div className="ta-card">
            <div className="ta-card-head">
              <h3 className="ta-section-title">
                Динамика · {report.dynamics?.bucket === 'month' ? 'по месяцам'
                  : (report.dynamics?.bucket === 'week' ? 'по неделям' : 'по дням')}
              </h3>
              <span className="ta-spacer" />
              <div className="tv-composer-segmented" role="group" aria-label="Вид динамики">
                <button type="button" className={asTable ? '' : 'is-active'} aria-pressed={!asTable} onClick={() => setAsTable(false)}>График</button>
                <button type="button" className={asTable ? 'is-active' : ''} aria-pressed={asTable} onClick={() => setAsTable(true)}>Таблица</button>
              </div>
            </div>
            {asTable ? <DynamicsTable dynamics={report.dynamics} /> : (
              <>
                <DynamicsChart dynamics={report.dynamics} />
                <div className="ta-chart-legend">
                  {SERIES.map((series) => (
                    <span key={series.key}><i style={{ background: series.color }} />{series.label}</span>
                  ))}
                </div>
              </>
            )}
          </div>

          <div className="ta-card">
            <div className="ta-card-head">
              <div className="tv-composer-segmented ta-groups" role="group" aria-label="Разрез">
                {groupOptions.map((item) => (
                  <button key={item.value} type="button" className={activeGroup === item.value ? 'is-active' : ''}
                    aria-pressed={activeGroup === item.value} onClick={() => setGroup(item.value)}>{item.label}</button>
                ))}
              </div>
              {activeGroup === 'people' && <InfoHint side="left" text={PEOPLE_HINT} />}
              {activeGroup === 'directions' && <InfoHint side="left" text={DIRECTIONS_HINT} />}
            </div>
            <GroupTable rows={groupRows} onDrill={openDrill} nameHeader={GROUP_NAME_HEADERS[activeGroup]} />
          </div>
        </>
      )}
    </div>
  );
};

export default TaskAnalyticsPanel;
