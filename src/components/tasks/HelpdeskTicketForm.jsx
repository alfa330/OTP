import React, { memo, useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { Check, LoaderCircle, Settings, Sparkles } from 'lucide-react';
import CustomSelect from '../ui/CustomSelect';
import InfoHint from '../common/InfoHint';
import { parseTelegramText, stripTelegramTags } from '../technical/telegramText';
import {
  HELPDESK_PROFILES,
  PLACE_ISSUE_TEXT,
  aiErrorText,
  applyTicketAiResult,
  catalogCategories,
  catalogItems,
  clipboardFiles,
  emptyPlace,
  isPlaceFilled,
  isTicketTextFresh,
  requestFieldShown,
  ticketAiRequest,
  ticketDescriptionAddendum,
  ticketExtraLines,
  ticketNeedsCompose,
  ticketSignature,
  toggleTicketCheck,
} from './helpdeskTicket';
import './helpdesk-ticket.css';

/*
 * Заявка в IT — форма задачи на доске IT Helpdesk (владелец 27.11.2026: перенос
 * «Тикета в IT-отдел» из «Тех причин» в «Задачи», «в стилистике раздела и
 * намного лучше визуально… с таким же функционалом»).
 *
 * Тот же порядок, что у обычной задачи: сверху — описание (на месте «Что нужно
 * сделать?»), потом проект и исполнители, потом капсулы «+ РМ», «+ Тема»,
 * «+ Файлы» с серой панелью раскрытого. Что умел «Тикет в IT-отдел», умеет и
 * она: ИИ разбирает описание, подбирает тему из каталога, срочность по
 * массовости, место (этаж, отдел и номер РМ — в «+ РМ», владелец 08.12.2026),
 * поля «что уточнить» и советы «попробуйте сначала»; собирает короткий текст,
 * его можно поправить руками. Отдел каталога (ОП / СЗоВ) в форме не выбирают —
 * его ставит сервер по отделу заявителя. Вложения — как у задачи (несколько
 * файлов), скриншот вставляется в описание прямо из буфера. Уходит заявка
 * задачей на доску ITH — её ставит TasksView.
 *
 * Состояние заявки живёт в форме задачи (values.ticket) и меняется через
 * onChange(patch); правила — в helpdeskTicket.js.
 */

/* Ответ ИИ — разметка Telegram (<b>, <i>, <code>). HTML не вставляем: разбор в
   дерево (telegramText.js), неизвестные теги остаются текстом. */
const renderTelegram = (nodes) => nodes.map((node, index) => {
  if (typeof node === 'string') return node;
  return React.createElement(
    node.tag,
    { key: index, className: node.tag === 'code' || node.tag === 'pre' ? 'tv-hd-code' : undefined },
    ...renderTelegram(node.children),
  );
});

const escapeTelegram = (value) => String(value ?? '')
  .replace(/&/g, '&amp;')
  .replace(/</g, '&lt;')
  .replace(/>/g, '&gt;');

const Segmented = ({ value, options, onChange, ariaLabel, disabled = false }) => (
  <div className="tv-composer-segmented" role="group" aria-label={ariaLabel}>
    {options.map((option) => (
      <button
        key={option.value}
        type="button"
        className={value === option.value ? 'is-active' : ''}
        aria-pressed={value === option.value}
        disabled={disabled}
        onClick={() => onChange(option.value)}
      >
        {option.label}
      </button>
    ))}
  </div>
);

/* Поле, которое подобрал ИИ. Обёртка одна при любой ошибке — меняется только
   класс: иначе первая же буква, снявшая ошибку, пересоздавала бы поле ввода. */
const TicketField = memo(function TicketField({ field, value, onChange, disabled, issue, anchor }) {
  const labelId = useId();
  const type = field.type;
  const wide = type === 'textarea';
  const change = (next) => onChange(field.key, next);
  let control;
  if (type === 'textarea') {
    control = (
      <textarea
        className="tv-textarea"
        aria-labelledby={labelId}
        value={value ?? ''}
        rows={3}
        disabled={disabled}
        placeholder={field.placeholder}
        onChange={(event) => change(event.target.value)}
      />
    );
  } else if (type === 'select' && field.options.length) {
    control = (
      <CustomSelect
        className="tv-person-select"
        variant="ios"
        ariaLabel={field.label}
        value={value ?? ''}
        options={field.options.map((option) => ({ value: option, label: option }))}
        placeholder={field.placeholder || 'Выберите…'}
        disabled={disabled}
        onChange={(next) => change(String(next ?? ''))}
      />
    );
  } else if (type === 'multi') {
    // Несколько значений из справочника («Системы»): строкой «iCore, Почта», как в журнале.
    const chosen = String(value ?? '').split(', ').filter(Boolean);
    control = (
      <div className="tv-hd-multi" role="group" aria-labelledby={labelId}>
        {field.options.map((option) => {
          const on = chosen.includes(option);
          return (
            <button
              key={option}
              type="button"
              className={`tv-composer-chip${on ? ' is-active' : ''}`}
              aria-pressed={on}
              disabled={disabled}
              onClick={() => change((on ? chosen.filter((item) => item !== option) : [...chosen, option]).join(', '))}
            >
              {on && <Check size={13} aria-hidden="true" />}
              {option}
            </button>
          );
        })}
      </div>
    );
  } else {
    const inputType = ['date', 'time', 'number', 'datetime-local', 'tel'].includes(type) ? type : 'text';
    control = (
      <input
        className="tv-input"
        type={inputType}
        aria-labelledby={labelId}
        value={value ?? ''}
        disabled={disabled}
        placeholder={field.placeholder}
        onChange={(event) => change(event.target.value)}
      />
    );
  }
  return (
    <div
      className={`tv-hd-field${wide || type === 'multi' ? ' is-wide' : ''}${issue ? ' is-invalid' : ''}`}
      data-issue-anchor={anchor || `ticket-field-${field.key}`}
    >
      <div className="tv-hd-field-label">
        <span id={labelId}>{field.label}</span>
        {field.required && <span className="tv-hd-required" title="Обязательное поле">*</span>}
        {field.hint && <InfoHint side="left" text={field.hint} />}
      </div>
      {control}
      {issue && <p className="tv-brief-issue">{issue}</p>}
    </div>
  );
});

/* Где — этаж, отдел и номер РМ в одну строку (владелец 08.12.2026: «этаж -отдел
   -рм(просто номер вписать)»). Этаж и РМ — цифрами: на телефоне сразу цифровая
   клавиатура. Хватает любого из трёх — красным подсвечена вся строка. */
const PLACE_INPUTS = [
  { key: 'floor', label: 'Этаж', inputMode: 'numeric' },
  { key: 'department', label: 'Отдел' },
  { key: 'workplace', label: '№ РМ', inputMode: 'numeric' },
];

const PlaceFields = memo(function PlaceFields({ place, onChange, disabled, issue }) {
  const id = useId();
  return (
    <div
      className={`tv-hd-field is-wide tv-hd-place${issue ? ' is-invalid' : ''}`}
      role="group"
      aria-label="Где"
      data-issue-anchor="ticket-place"
    >
      <div className="tv-hd-place-row">
        {PLACE_INPUTS.map((input) => (
          <div key={input.key} className="tv-hd-place-cell">
            <label className="tv-hd-field-label" htmlFor={`${id}-${input.key}`}>{input.label}</label>
            <input
              id={`${id}-${input.key}`}
              className="tv-input"
              type="text"
              inputMode={input.inputMode}
              autoComplete="off"
              value={place?.[input.key] ?? ''}
              disabled={disabled}
              onChange={(event) => onChange(input.key, event.target.value)}
            />
          </div>
        ))}
      </div>
      {issue && <p className="tv-brief-issue">{issue}</p>}
    </div>
  );
});

/* Капсулы внизу формы. С категорией (IC-4, владелец 01.12: «моменты касательно выбора РМ
   и т.д в нижней части где стоят +»): РМ, поля категории и телефон рядом с темой и
   файлами; «Срочность» не выбирают — приоритет считает система (ТЗ §3). Без справочника
   категорий на сервере — прежние капсулы и «+ РМ»: место у заявки одно, этаж, отдел и
   номер РМ. «Наблюдатели» (владелец 04.12.2026: «в айти хелпдеск проекте нельзя сейчас
   этого сделать») — как у обычной задачи, перед файлами; капсулы нет, когда звать
   некого (окно не передало renderWatchers). */
const SECTION_IDS = ['workplace', 'topic', 'priority', 'watchers', 'files'];
const REQUEST_SECTION_IDS = ['workplace', 'details', 'phone', 'topic', 'watchers', 'files'];

const HelpdeskTicketForm = ({
  ticket,
  onChange,
  disabled = false,
  apiBaseUrl,
  buildHeaders,
  notify,
  boardRows = null,
  priorityOptions = [],
  // Категория с «Кому направлять» — окно ставит этого исполнителя (без него — всех).
  onRoute,
  files = [],
  onAddFiles,
  onClearFiles,
  renderFiles,
  // Наблюдатели заявки: строку выбора рисует окно (то же поле, что у задачи).
  watcherCount = 0,
  onClearWatchers,
  renderWatchers,
  issueFor = () => '',
  onOpenSettings,
  settingsVersion = 0,
  // Окну — «ИИ занят»: пока он разбирает или собирает, заявку не отправить.
  onBusyChange,
}) => {
  const [meta, setMeta] = useState({
    loading: true, catalog: null, defaultProfile: '', editable: [],
    requestTypes: null, requestFields: {}, impactOptions: [], directories: {}, typesEditable: false,
  });
  const [aiMode, setAiMode] = useState(null);
  const [openIds, setOpenIds] = useState(() => new Set());
  const [editingText, setEditingText] = useState(false);
  // Спросили недостающее (need_more_info) — пустые обязательные поля видны сразу, без попытки отправить.
  const [askedMissing, setAskedMissing] = useState(false);
  const ticketRef = useRef(ticket);
  ticketRef.current = ticket;
  const notifyRef = useRef(notify);
  notifyRef.current = notify;
  const toast = useCallback((message, type) => notifyRef.current?.(message, type), []);
  /* Ответ ИИ приходит через секунды. Окно за это время могли закрыть (форма снята)
     — тогда ответ никуда не кладём: в следующую заявку он принёс бы чужой
     заголовок, тему и текст. */
  const aliveRef = useRef(true);
  useEffect(() => () => { aliveRef.current = false; }, []);
  const busyRef = useRef(onBusyChange);
  busyRef.current = onBusyChange;
  useEffect(() => {
    busyRef.current?.(aiMode !== null);
  }, [aiMode]);
  useEffect(() => () => busyRef.current?.(false), []);

  /* Каталог тем, отдел по умолчанию и право настраивать — с сервера, при каждом
     открытии формы и после сохранения настроек. */
  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const res = await axios.get(`${apiBaseUrl}/api/it_tickets/catalog`, { headers: buildHeaders() });
        if (!alive) return;
        const data = res?.data || {};
        // Справочника категорий нет в ответе — сервер ещё без IC-4: форма прежняя.
        const requestTypes = Array.isArray(data.request_types) && data.request_types.length ? data.request_types : null;
        const requestFields = data.request_fields && typeof data.request_fields === 'object' ? data.request_fields : {};
        setMeta({
          loading: false,
          catalog: data.catalog || null,
          defaultProfile: data.default_profile || '',
          editable: (data.catalog_editable_profiles || []).filter((profile) => HELPDESK_PROFILES.includes(profile)),
          requestTypes,
          requestFields,
          impactOptions: Array.isArray(data.impact_options) ? data.impact_options : [],
          directories: data.request_directories || {},
          typesEditable: Boolean(data.request_types_editable),
        });
        if (requestTypes) {
          const current = ticketRef.current;
          const kind = requestTypes.find((type) => type.id === current.requestKind);
          onChange({
            typesOn: true,
            // Категорию поправили в настройках — подписи и поля берём свежие; убрали — выбор снимаем.
            requestKind: kind ? kind.id : '',
            requestName: kind ? kind.name : '',
            requestTemplate: kind ? kind.template : '',
            requestFields: kind ? (requestFields[kind.template] || []) : [],
            phone: current.phone || String(data.requester_phone || ''),
          });
        }
      } catch (error) {
        if (!alive) return;
        setMeta((prev) => ({ ...prev, loading: false }));
        toast(error?.response?.data?.error || 'Не удалось загрузить темы заявок', 'error');
      }
    })();
    return () => { alive = false; };
  }, [apiBaseUrl, buildHeaders, toast, settingsVersion, onChange]);

  /* Отдел каталога — по отделу заявителя (сервер: ОП или СЗоВ, по умолчанию ОП):
     от него темы и инструкции ИИ. В форме его не выбирают (владелец 08.12.2026). */
  useEffect(() => {
    if (meta.loading || ticket.profile) return;
    onChange({ profile: HELPDESK_PROFILES.includes(meta.defaultProfile) ? meta.defaultProfile : HELPDESK_PROFILES[0] });
  }, [meta.loading, meta.defaultProfile, ticket.profile, onChange]);

  const aiBusy = aiMode !== null;
  const locked = disabled || aiBusy;
  const hasAiResult = ticket.fields.length > 0 || ticket.checks.length > 0 || Boolean(ticket.text);

  const runAi = useCallback(async (mode) => {
    const base = ticketRef.current;
    if (!base.description.trim() && !base.category) {
      toast('Опишите, что случилось', 'error');
      return;
    }
    setAiMode(mode);
    try {
      const res = await axios.post(
        `${apiBaseUrl}/api/it_tickets/ai`,
        ticketAiRequest(base, mode),
        { headers: buildHeaders() }
      );
      if (!aliveRef.current) return;
      if (res?.data?.status !== 'success') {
        toast(aiErrorText(res?.data?.error), 'error');
        return;
      }
      const { patch, status, showPlace } = applyTicketAiResult(base, res.data.result || {}, meta.catalog);
      onChange(patch);
      // ИИ спросил место или нашёл его в описании — этаж, отдел и РМ сразу на виду.
      if (showPlace) setOpenIds((prev) => new Set(prev).add('workplace'));
      setAskedMissing(status === 'need_more_info');
      if (status === 'ready') setEditingText(false);
    } catch (error) {
      if (aliveRef.current) toast(aiErrorText(error?.response?.data?.error), 'error');
    } finally {
      if (aliveRef.current) setAiMode(null);
    }
  }, [apiBaseUrl, buildHeaders, meta.catalog, onChange, toast]);

  /* ─── Капсулы «+ Тема», «+ Срочность», «+ Файлы» ───
     Раскрыто то, что открыли руками, и то, у чего есть значение (тему и
     срочность ставит ИИ). Закрыть капсулу — снять значение, как у задачи. */
  const details = ticket.details || {};
  const categoryFields = useMemo(
    () => (ticket.requestFields || []).filter((field) => field.key !== 'workplace'),
    [ticket.requestFields],
  );
  const shownCategoryFields = categoryFields.filter((field) => requestFieldShown(field, details));
  const filledCategoryFields = shownCategoryFields.filter((field) => String(details[field.key] ?? '').trim()).length;
  const setDetail = useCallback((key, value) => {
    onChange({ details: { ...(ticketRef.current.details || {}), [key]: value } });
  }, [onChange]);
  const setPlace = useCallback((key, value) => {
    onChange({ place: { ...emptyPlace(), ...(ticketRef.current.place || {}), [key]: value } });
  }, [onChange]);
  const placeFilled = isPlaceFilled(ticket.place);

  const sectionMeta = useMemo(() => ({
    workplace: {
      label: 'РМ',
      hasValue: placeFilled,
      // Раскрытая капсула и так показывает этаж, отдел и номер — на капсуле не повторяем.
      summary: '',
      clear: () => onChange({ place: emptyPlace() }),
    },
    details: {
      label: 'Поля категории',
      hasValue: filledCategoryFields > 0,
      summary: shownCategoryFields.length ? `${filledCategoryFields}/${shownCategoryFields.length}` : '',
      clear: () => onChange({ details: {} }),
    },
    phone: {
      label: 'Телефон',
      hasValue: Boolean(String(ticket.phone || '').trim()),
      summary: String(ticket.phone || '').trim(),
      clear: () => onChange({ phone: '' }),
    },
    topic: {
      label: 'Тема',
      hasValue: Boolean(ticket.category),
      // Тема с типом длинная, а раскрытая панель и так показывает её списками —
      // на капсуле был бы дубль, выталкивающий соседей на вторую строку.
      summary: '',
      clear: () => onChange({ category: '', subcategory: '', note: '' }),
    },
    priority: {
      label: 'Срочность',
      hasValue: (ticket.priority || 'normal') !== 'normal',
      summary: priorityOptions.find((option) => option.value === ticket.priority)?.label || '',
      clear: () => onChange({ priority: 'normal' }),
    },
    watchers: {
      label: 'Наблюдатели',
      hasValue: watcherCount > 0,
      summary: watcherCount > 0 ? String(watcherCount) : '',
      clear: () => onClearWatchers?.(),
    },
    files: {
      label: 'Файлы',
      hasValue: files.length > 0,
      summary: files.length ? String(files.length) : '',
      clear: () => onClearFiles?.(),
    },
  }), [ticket.category, ticket.subcategory, ticket.priority, ticket.phone, placeFilled, filledCategoryFields,
    shownCategoryFields.length, priorityOptions, watcherCount, onClearWatchers, files.length, onChange, onClearFiles]);
  // Пустое обязательное раскрывает свою капсулу: подвал «Не хватает» листает к полю.
  const placeIssue = issueFor('ticket-place')
    || (askedMissing && ticket.placeAsked && !placeFilled ? PLACE_ISSUE_TEXT : '');
  const sectionIssue = (id) => (id === 'workplace' ? Boolean(placeIssue)
    : id === 'details' ? shownCategoryFields.some((field) => issueFor(`request-field-${field.key}`)) : false);
  const isOpen = (id) => openIds.has(id) || sectionMeta[id].hasValue || sectionIssue(id);
  const sectionIds = (ticket.typesOn
    ? REQUEST_SECTION_IDS.filter((id) => id !== 'details' || categoryFields.length > 0)
    : SECTION_IDS
  ).filter((id) => id !== 'watchers' || typeof renderWatchers === 'function');
  // С категорией срочность не выбирают (ТЗ §3): её ставит сервер, а срочность от ИИ панель не раскрывает.
  const showPriority = !ticket.typesOn && isOpen('priority');
  const toggleSection = (id) => {
    const open = isOpen(id);
    setOpenIds((prev) => {
      const next = new Set(prev);
      if (open) next.delete(id); else next.add(id);
      return next;
    });
    if (open) sectionMeta[id].clear();
  };

  /* Скриншот из буфера (Ctrl+V в описании) — сразу во вложения. Текст из буфера
     вставляется как обычно: глушим вставку, только если в буфере одни файлы. */
  const handlePaste = (event) => {
    // Текст (и вставка ячеек Excel с картинкой выделения) вставляется как текст.
    const pasted = clipboardFiles(event.clipboardData);
    if (!pasted.length || typeof onAddFiles !== 'function') return;
    event.preventDefault();
    onAddFiles(pasted);
    setOpenIds((prev) => new Set(prev).add('files'));
  };

  const categoryOptions = useMemo(
    () => catalogCategories(meta.catalog, ticket.profile).map((category) => ({ value: category.name, label: category.name })),
    [meta.catalog, ticket.profile]
  );
  const itemOptions = useMemo(
    () => catalogItems(meta.catalog, ticket.profile, ticket.category).map((item) => ({ value: item, label: item })),
    [meta.catalog, ticket.profile, ticket.category]
  );

  const setFieldValue = useCallback((key, value) => {
    onChange({ values: { ...(ticketRef.current.values || {}), [key]: value } });
  }, [onChange]);

  const fresh = isTicketTextFresh(ticket);
  const extraLines = ticketExtraLines(ticket);
  const addendum = ticketDescriptionAddendum(ticket);
  const plainText = useMemo(() => stripTelegramTags(ticket.text || ''), [ticket.text]);
  const describeIssue = issueFor('ticket-description');
  const fieldIssue = (field) => issueFor(`ticket-field-${field.key}`)
    || (askedMissing && field.required && !String(ticket.values?.[field.key] ?? '').trim() ? 'Без этого заявку не возьмут в работу' : '');
  const canConfigure = (meta.editable.length > 0 || meta.typesEditable) && typeof onOpenSettings === 'function';
  const kindIssue = issueFor('request-kind');
  const impactIssue = issueFor('request-impact');
  const chooseKind = (id) => {
    const kind = (meta.requestTypes || []).find((type) => type.id === id);
    if (!kind || kind.id === ticket.requestKind) return;
    onChange({
      requestKind: kind.id,
      requestName: kind.name,
      requestTemplate: kind.template,
      requestFields: meta.requestFields[kind.template] || [],
      // Поля прежней категории к новой не относятся; место (этаж, отдел, РМ) — общее, остаётся.
      details: {},
    });
    onRoute?.(kind.executor_id || null);
  };
  /* Поле категории: варианты — свои или из справочника («Системы», «Программа»). */
  const categoryField = (field) => {
    const list = field.options?.length ? field.options : (meta.directories?.[field.directory] || []);
    const type = field.type === 'multi' ? (list.length ? 'multi' : 'text') : (list.length ? 'select' : field.type);
    return { ...field, type, options: list };
  };

  return (
    <>
      {/* Категория — первой строкой (владелец 01.12: «добавить выбор категории сразу сверху»;
          ТЗ §2: тип выбирается первым и обязателен), за ней — массовость: из неё и
          категории система считает приоритет и срок. */}
      {ticket.typesOn && meta.requestTypes && (
        <div className="tv-hd-request">
          <div className={`tv-composer-row${kindIssue ? ' is-invalid' : ''}`} data-issue-anchor="request-kind">
            <span className="tv-composer-row-label">Категория</span>
            <div className="tv-composer-row-body">
              <CustomSelect
                className="tv-person-select"
                variant="ios"
                ariaLabel="Категория заявки"
                value={ticket.requestKind}
                options={meta.requestTypes.map((type) => ({ value: type.id, label: type.name }))}
                placeholder="Выберите категорию"
                disabled={locked}
                onChange={(next) => chooseKind(String(next ?? ''))}
              />
              {kindIssue && <p className="tv-brief-issue">{kindIssue}</p>}
            </div>
          </div>
          <div className={`tv-composer-row${impactIssue ? ' is-invalid' : ''}`} data-issue-anchor="request-impact">
            <span className="tv-composer-row-label">
              Масштаб
              <InfoHint side="left" text="Сколько людей не может работать. По ответу и категории система сама ставит приоритет (Low, Medium, High, Disaster) и срок решения." />
            </span>
            <div className="tv-composer-row-body">
              <CustomSelect
                className="tv-person-select"
                variant="ios"
                ariaLabel="Сколько людей не может работать"
                value={ticket.impact}
                options={meta.impactOptions.map((option) => ({ value: option, label: option }))}
                placeholder="Сколько людей не может работать?"
                disabled={locked}
                onChange={(next) => onChange({ impact: String(next ?? '') })}
              />
              {impactIssue && <p className="tv-brief-issue">{impactIssue}</p>}
            </div>
          </div>
        </div>
      )}

      {/* Описание — на месте «Что нужно сделать?» обычной задачи. */}
      <div className={`tv-hd-describe${describeIssue ? ' is-invalid' : ''}`} data-issue-anchor="ticket-description">
        <textarea
          className="tv-hd-description"
          value={ticket.description}
          readOnly={aiBusy}
          disabled={disabled}
          autoFocus
          aria-label="Что случилось"
          placeholder="Что случилось? Где, что не работает и с какого времени — своими словами"
          onChange={(event) => onChange({ description: event.target.value })}
          onPaste={handlePaste}
        />
        <div className="tv-hd-describe-bar">
          <button
            type="button"
            className="tv-btn tv-hd-ai-btn"
            disabled={locked || (!ticket.description.trim() && !ticket.category)}
            onClick={() => runAi('draft')}
          >
            {aiMode === 'draft'
              ? <LoaderCircle size={15} className="tv-hd-spin" aria-hidden="true" />
              : <Sparkles size={15} aria-hidden="true" />}
            {aiMode === 'draft' ? 'Разбираю…' : (hasAiResult ? 'Разобрать заново' : 'Разобрать с ИИ')}
          </button>
          <InfoHint
            side="left"
            text="ИИ подберёт тему и срочность, спросит, где проблема (этаж, отдел и номер РМ), и соберёт короткий текст заявки. Можно и без него — заявка уйдёт с вашим описанием. Скриншот вставляется сюда же: Ctrl+V."
          />
        </div>
        {describeIssue && <p className="tv-brief-issue">{describeIssue}</p>}
      </div>

      {boardRows}

      <div className="tv-composer-chips">
        {sectionIds.map((id) => {
          const section = sectionMeta[id];
          const active = isOpen(id);
          return (
            <button
              key={id}
              type="button"
              className={`tv-composer-chip ${active ? 'is-active' : ''}`}
              disabled={locked}
              onClick={() => toggleSection(id)}
            >
              <span className="tv-composer-chip-sign">{active ? '×' : '+'}</span>
              {section.label}
              {section.hasValue && section.summary && <span className="tv-composer-chip-value">{section.summary}</span>}
            </button>
          );
        })}
        {canConfigure && (
          <button
            type="button"
            className="tv-hd-settings-btn"
            disabled={aiBusy}
            title={meta.typesEditable ? 'Категории, темы заявок и инструкции для ИИ' : 'Темы заявок и инструкции для ИИ'}
            onClick={onOpenSettings}
          >
            <Settings size={14} aria-hidden="true" />
            Настройки
          </button>
        )}
      </div>

      {isOpen('workplace') && (
        <div className="tv-composer-details tv-hd-fields">
          <PlaceFields place={ticket.place} onChange={setPlace} disabled={locked} issue={placeIssue} />
        </div>
      )}

      {ticket.typesOn && categoryFields.length > 0 && isOpen('details') && (
        <div className="tv-composer-details tv-hd-fields">
          {shownCategoryFields.map((field) => (
            <TicketField
              key={field.key}
              field={categoryField(field)}
              value={details[field.key]}
              onChange={setDetail}
              disabled={locked}
              issue={issueFor(`request-field-${field.key}`)}
              anchor={`request-field-${field.key}`}
            />
          ))}
        </div>
      )}

      {ticket.typesOn && isOpen('phone') && (
        <div className="tv-composer-details tv-hd-fields">
          <TicketField
            field={{ key: 'phone', label: 'Контактный телефон', type: 'tel', options: [] }}
            value={ticket.phone}
            onChange={(_, value) => onChange({ phone: value })}
            disabled={locked}
            anchor="request-phone"
          />
        </div>
      )}

      {(isOpen('topic') || showPriority) && (
        <div className="tv-composer-details">
          {isOpen('topic') && (
            <>
              <div className="tv-composer-row tv-hd-topic-row">
                <span className="tv-composer-row-label">Тема</span>
                <div className="tv-composer-row-body">
                  <div className="tv-hd-topic">
                    <CustomSelect
                      className="tv-person-select"
                      variant="ios"
                      ariaLabel="Категория"
                      value={ticket.category}
                      options={categoryOptions}
                      placeholder={meta.loading ? 'Загрузка…' : 'Категория'}
                      disabled={locked || meta.loading}
                      searchable={categoryOptions.length > 8}
                      searchPlaceholder="Найти тему…"
                      onChange={(next) => onChange({ category: String(next ?? ''), subcategory: '', note: '' })}
                    />
                    <CustomSelect
                      className="tv-person-select"
                      variant="ios"
                      ariaLabel="Тип проблемы"
                      value={ticket.subcategory}
                      options={itemOptions}
                      placeholder="Тип проблемы"
                      disabled={locked || !ticket.category || !itemOptions.length}
                      searchable={itemOptions.length > 8}
                      searchPlaceholder="Найти тип…"
                      onChange={(next) => onChange({ subcategory: String(next ?? ''), note: '' })}
                    />
                  </div>
                  {ticket.note && (
                    <p className="tv-hd-note">
                      <Sparkles size={13} aria-hidden="true" />
                      <span>{ticket.note}</span>
                    </p>
                  )}
                </div>
              </div>
            </>
          )}
          {showPriority && (
            <div className="tv-composer-row">
              <span className="tv-composer-row-label">
                Срочность
                <InfoHint side="left" text="ИИ ставит срочность по массовости: сколько рабочих мест затронуто и встала ли работа. Половина кабинета и больше — критично. Можно поправить." />
              </span>
              <Segmented
                value={ticket.priority}
                options={priorityOptions}
                ariaLabel="Срочность заявки"
                disabled={locked}
                onChange={(priority) => onChange({ priority })}
              />
            </div>
          )}
        </div>
      )}

      {ticket.checks.length > 0 && (
        <section className="tv-hd-group" aria-label="Попробуйте сначала">
          <div className="tv-hd-group-head">
            <span className="tv-hd-group-title">Попробуйте сначала</span>
            <InfoHint
              side="left"
              text="Это первое, о чём спросит сисадмин. Отметьте, что уже сделали, — ответ на «что уже пробовали» попадёт в заявку сам. Если что-то помогло, заявка не нужна."
            />
          </div>
          <div className="tv-hd-checks">
            {ticket.checks.map((check, index) => {
              const done = ticket.done.includes(index);
              return (
                <button
                  key={`${index}-${check.slice(0, 24)}`}
                  type="button"
                  role="checkbox"
                  aria-checked={done}
                  className={`tv-hd-check${done ? ' is-done' : ''}`}
                  disabled={locked}
                  onClick={() => onChange(toggleTicketCheck(ticketRef.current, index))}
                >
                  <span className="tv-hd-check-box" aria-hidden="true">{done && <Check size={11} strokeWidth={3} />}</span>
                  <span className="tv-hd-check-text">{check}</span>
                </button>
              );
            })}
          </div>
        </section>
      )}

      {ticket.fields.length > 0 && (
        <section className="tv-hd-group" aria-label="Детали заявки">
          <div className="tv-hd-group-head">
            <span className="tv-hd-group-title">Детали заявки</span>
            <InfoHint
              side="left"
              text="Поля подобрал ИИ под вашу проблему. Со звёздочкой — обязательные: без них сисадмин не поймёт, что случилось и что взять с собой."
            />
          </div>
          <div className="tv-hd-fields">
            {ticket.fields.map((field) => (
              <TicketField
                key={field.key}
                field={field}
                value={ticket.values?.[field.key]}
                onChange={setFieldValue}
                disabled={locked}
                issue={fieldIssue(field)}
              />
            ))}
          </div>
          {ticketNeedsCompose(ticket) && (
            <div className="tv-hd-group-foot">
              <button
                type="button"
                className="tv-btn tv-hd-compose-btn"
                disabled={locked}
                onClick={() => runAi('finalize')}
              >
                {aiMode === 'finalize'
                  ? <LoaderCircle size={15} className="tv-hd-spin" aria-hidden="true" />
                  : <Sparkles size={15} aria-hidden="true" />}
                {aiMode === 'finalize' ? 'Собираю…' : (ticket.text ? 'Пересобрать заявку' : 'Собрать заявку')}
              </button>
            </div>
          )}
        </section>
      )}

      {Boolean(ticket.text) && (
        <section className="tv-hd-group tv-hd-preview" aria-label="Текст заявки">
          <div className="tv-hd-group-head">
            <span className="tv-hd-group-title">Заявка</span>
            <InfoHint side="left" text="Так её увидит IT: задачей на доске IT Helpdesk. Заголовок и текст можно поправить." />
            {/* Текст устарел (дописали описание), а полей, под которыми стоит
                «Пересобрать заявку», у этой заявки нет — пересборка здесь. */}
            {!fresh && !ticket.fields.length && !editingText && (
              <button
                type="button"
                className="tv-hd-link"
                disabled={locked}
                onClick={() => runAi('finalize')}
              >
                {aiMode === 'finalize' ? 'Собираю…' : 'Пересобрать'}
              </button>
            )}
            <button
              type="button"
              className={`tv-hd-link${!fresh && !ticket.fields.length && !editingText ? ' is-tight' : ''}`}
              disabled={locked}
              onClick={() => setEditingText((value) => !value)}
            >
              {editingText ? 'Готово' : 'Изменить'}
            </button>
          </div>
          <input
            className="tv-hd-preview-title"
            value={ticket.title}
            maxLength={255}
            disabled={locked}
            aria-label="Заголовок заявки"
            placeholder="Заголовок заявки"
            onChange={(event) => onChange({ title: event.target.value, titleEdited: true })}
          />
          {editingText ? (
            <textarea
              className="tv-textarea tv-hd-preview-edit"
              value={plainText}
              rows={8}
              disabled={locked}
              aria-label="Текст заявки"
              // Свой текст — окончательный: «Пересобрать» его не предлагает, пока не поменяют поля.
              onChange={(event) => onChange({
                text: escapeTelegram(event.target.value),
                composed: true,
                composedSig: ticketSignature(ticketRef.current),
                composedDescription: String(ticketRef.current.description || '').trim(),
              })}
            />
          ) : (
            <div className="tv-hd-preview-body">{renderTelegram(parseTelegramText(ticket.text))}</div>
          )}
          {!editingText && addendum && (
            <div className="tv-hd-preview-extra">
              <span className="tv-hd-preview-extra-title">Со слов заявителя</span>
              <span className="tv-hd-preview-extra-text">{addendum}</span>
            </div>
          )}
          {!editingText && extraLines.length > 0 && (
            <div className="tv-hd-preview-extra">
              <span className="tv-hd-preview-extra-title">Детали</span>
              {extraLines.map((line) => <span key={line}>{line}</span>)}
            </div>
          )}
        </section>
      )}

      {sectionIds.includes('watchers') && isOpen('watchers') && renderWatchers()}
      {isOpen('files') && renderFiles?.()}
    </>
  );
};

export default memo(HelpdeskTicketForm);
