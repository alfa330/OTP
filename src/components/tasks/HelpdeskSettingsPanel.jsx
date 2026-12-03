import React, { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { ChevronDown, Plus, Trash2, X } from 'lucide-react';
import InfoHint from '../common/InfoHint';
import CustomSelect from '../ui/CustomSelect';
import { HELPDESK_PROFILES, helpdeskProfileLabel } from './helpdeskTicket';

/*
 * Настройки заявок в IT — второй экран окна заявки (как «Настройки» в iOS:
 * шеврон назад, а не второе окно поверх первого). Перенесены из окна «Тикет в
 * IT-отдел» раздела «Тех причины» с теми же правами, их проверяет сервер:
 *   Темы — категории и типы проблем, из которых ИИ выбирает тему заявки. Админ
 *          правит оба отдела, глава ОП или СЗоВ — свой.
 *   Инструкции для ИИ — заметки, которые важнее базовых правил промпта (новый
 *          софт, переименованные системы, новые РМ). «Общие» — только админ.
 * Каналы Telegram здесь больше не настраиваются: заявка уходит не в чат, а
 * задачей на доску IT Helpdesk, исполнителям — обычное уведомление о задаче.
 */

const TABS = [
  { value: 'topics', label: 'Темы заявок' },
  { value: 'ai', label: 'Инструкции для ИИ' },
];
// Категории заявок (IC-4) — первой вкладкой у руководителя IT и суперадминов.
const CATEGORIES_TAB = { value: 'categories', label: 'Категории' };
const requestDraftOf = (data) => ({
  types: deepCopy(data?.request_types || []),
  systems: [...(data?.request_directories?.systems || [])],
  programs: [...(data?.request_directories?.programs || [])],
});

const INSTRUCTION_LABELS = { common: 'Общие', op: 'ОП', szov: 'СЗоВ' };
const INSTRUCTIONS_MAX = 8000;

const deepCopy = (value) => JSON.parse(JSON.stringify(value ?? null));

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

/* ─── Темы заявок ─── */

const TopicsEditor = ({ draft, setDraft, profile, disabled }) => {
  const [expanded, setExpanded] = useState(null);
  useEffect(() => { setExpanded(null); }, [profile]);
  const categories = draft?.[profile]?.categories || [];

  const update = (mutate) => setDraft((prev) => {
    const next = deepCopy(prev);
    mutate(next[profile].categories);
    return next;
  });

  const addCategory = () => {
    update((list) => { list.push({ name: '', items: [''] }); });
    setExpanded(categories.length);
  };

  return (
    <div className="tv-hd-topics">
      {categories.length === 0 && <p className="tv-hd-empty">Тем пока нет — добавьте первую.</p>}
      {categories.map((category, index) => {
        const open = expanded === index;
        const items = Array.isArray(category.items) ? category.items : [];
        const filled = items.filter((item) => String(item || '').trim()).length;
        return (
          <div key={index} className={`tv-hd-topic-card${open ? ' is-open' : ''}`}>
            <div className="tv-hd-topic-head">
              <button
                type="button"
                className="tv-hd-topic-toggle"
                aria-expanded={open}
                onClick={() => setExpanded(open ? null : index)}
              >
                <ChevronDown size={15} className="tv-hd-topic-chevron" aria-hidden="true" />
                <span className={`tv-hd-topic-name${category.name ? '' : ' is-empty'}`}>{category.name || 'Без названия'}</span>
                <span className="tv-hd-topic-count">{filled}</span>
              </button>
              <button
                type="button"
                className="tv-hd-icon-btn is-danger"
                title="Убрать тему"
                aria-label={`Убрать тему «${category.name || 'без названия'}»`}
                disabled={disabled}
                onClick={() => { update((list) => { list.splice(index, 1); }); setExpanded(null); }}
              >
                <Trash2 size={14} />
              </button>
            </div>
            {open && (
              <div className="tv-hd-topic-body">
                <input
                  className="tv-input"
                  value={category.name}
                  disabled={disabled}
                  maxLength={200}
                  placeholder="Название темы, например «Телефония»"
                  aria-label="Название темы"
                  autoFocus={!category.name}
                  onChange={(event) => update((list) => { list[index].name = event.target.value; })}
                />
                <div className="tv-hd-topic-items">
                  {items.map((item, itemIndex) => (
                    <div key={itemIndex} className="tv-hd-topic-item">
                      <input
                        className="tv-input"
                        value={item}
                        disabled={disabled}
                        maxLength={300}
                        placeholder="Тип проблемы"
                        aria-label="Тип проблемы"
                        onChange={(event) => update((list) => { list[index].items[itemIndex] = event.target.value; })}
                      />
                      <button
                        type="button"
                        className="tv-hd-icon-btn"
                        title="Убрать тип"
                        aria-label="Убрать тип"
                        disabled={disabled}
                        onClick={() => update((list) => { list[index].items.splice(itemIndex, 1); })}
                      >
                        <X size={14} />
                      </button>
                    </div>
                  ))}
                  <button
                    type="button"
                    className="tv-hd-add"
                    disabled={disabled}
                    onClick={() => update((list) => { (list[index].items = list[index].items || []).push(''); })}
                  >
                    <Plus size={13} /> Тип проблемы
                  </button>
                </div>
              </div>
            )}
          </div>
        );
      })}
      <button type="button" className="tv-hd-add is-block" disabled={disabled} onClick={addCategory}>
        <Plus size={14} /> Тема
      </button>
    </div>
  );
};

/* ─── Категории заявок (IC-4; правят руководитель IT и суперадмины) ─── */

const CategoriesEditor = ({ draft, setDraft, templates, executors, disabled }) => {
  const [expanded, setExpanded] = useState(null);
  const types = draft?.types || [];
  const update = (mutate) => setDraft((prev) => {
    const next = deepCopy(prev);
    mutate(next);
    return next;
  });
  const templateOptions = Object.entries(templates || {}).map(([value, label]) => ({ value, label }));
  const executorOptions = [
    { value: '', label: 'Все исполнители доски' },
    ...(executors || []).map((person) => ({ value: String(person.id), label: person.name })),
  ];
  const addType = () => {
    update((next) => { next.types.push({ id: '', name: '', template: 'other' }); });
    setExpanded(types.length);
  };
  return (
    <div className="tv-hd-topics">
      {types.map((type, index) => {
        const open = expanded === index;
        return (
          <div key={index} className={`tv-hd-topic-card${open ? ' is-open' : ''}`}>
            <div className="tv-hd-topic-head">
              <button
                type="button"
                className="tv-hd-topic-toggle"
                aria-expanded={open}
                onClick={() => setExpanded(open ? null : index)}
              >
                <ChevronDown size={15} className="tv-hd-topic-chevron" aria-hidden="true" />
                <span className={`tv-hd-topic-name${type.name ? '' : ' is-empty'}`}>{type.name || 'Без названия'}</span>
                <span className="tv-hd-topic-hint">{templates?.[type.template] || ''}</span>
              </button>
              <button
                type="button"
                className="tv-hd-icon-btn is-danger"
                title="Убрать категорию"
                aria-label={`Убрать категорию «${type.name || 'без названия'}»`}
                disabled={disabled || types.length <= 1}
                onClick={() => { update((next) => { next.types.splice(index, 1); }); setExpanded(null); }}
              >
                <Trash2 size={14} />
              </button>
            </div>
            {open && (
              <div className="tv-hd-topic-body">
                <input
                  className="tv-input"
                  value={type.name}
                  disabled={disabled}
                  maxLength={160}
                  placeholder="Название категории, например «Не работает оборудование»"
                  aria-label="Название категории"
                  autoFocus={!type.name}
                  onChange={(event) => update((next) => { next.types[index].name = event.target.value; })}
                />
                <div className="tv-composer-row tv-hd-settings-row">
                  <span className="tv-composer-row-label">
                    Поля
                    <InfoHint side="left" text="Набор полей, которые заявитель заполняет под «+ Поля категории», и приоритет по умолчанию (ТЗ, разделы 3 и 6)." />
                  </span>
                  <CustomSelect
                    className="tv-person-select"
                    variant="ios"
                    ariaLabel="Набор полей категории"
                    value={type.template}
                    options={templateOptions}
                    disabled={disabled}
                    onChange={(next) => update((draftNext) => { draftNext.types[index].template = String(next); })}
                  />
                </div>
                <div className="tv-composer-row tv-hd-settings-row">
                  <span className="tv-composer-row-label">
                    Кому направлять
                    <InfoHint side="left" text="Исполнитель заявок этой категории подставляется в форме сам. «Все исполнители доски» — заявку видят и берут все." />
                  </span>
                  <CustomSelect
                    className="tv-person-select"
                    variant="ios"
                    ariaLabel="Кому направлять заявки категории"
                    value={type.executor_id ? String(type.executor_id) : ''}
                    options={executorOptions}
                    disabled={disabled}
                    onChange={(next) => update((draftNext) => {
                      if (next) draftNext.types[index].executor_id = Number(next);
                      else delete draftNext.types[index].executor_id;
                    })}
                  />
                </div>
              </div>
            )}
          </div>
        );
      })}
      <button type="button" className="tv-hd-add is-block" disabled={disabled} onClick={addType}>
        <Plus size={14} /> Категория
      </button>
    </div>
  );
};

/* Справочник строк («Системы», «Программа») — тем же видом, что типы проблем у темы. */
const DirectoryEditor = ({ title, hint, items, onChange, addLabel, disabled }) => (
  <div className="tv-hd-topic-card is-open">
    <div className="tv-hd-topic-head">
      <span className="tv-hd-topic-toggle is-static">
        <span className="tv-hd-topic-name">{title}</span>
        <InfoHint side="left" text={hint} />
      </span>
    </div>
    <div className="tv-hd-topic-body">
      <div className="tv-hd-topic-items">
        {items.map((item, index) => (
          <div key={index} className="tv-hd-topic-item">
            <input
              className="tv-input"
              value={item}
              disabled={disabled}
              maxLength={150}
              aria-label={title}
              onChange={(event) => onChange(items.map((value, i) => (i === index ? event.target.value : value)))}
            />
            <button
              type="button"
              className="tv-hd-icon-btn"
              title="Убрать"
              aria-label="Убрать"
              disabled={disabled}
              onClick={() => onChange(items.filter((_, i) => i !== index))}
            >
              <X size={14} />
            </button>
          </div>
        ))}
        <button type="button" className="tv-hd-add" disabled={disabled} onClick={() => onChange([...items, ''])}>
          <Plus size={13} /> {addLabel}
        </button>
      </div>
    </div>
  </div>
);

/* ─── Экран настроек ─── */

const HelpdeskSettingsPanel = ({ apiBaseUrl, buildHeaders, notify, onBack, onSaved, onDirtyChange }) => {
  const [tab, setTab] = useState('topics');
  const [loading, setLoading] = useState(true);
  const [catalog, setCatalog] = useState(null);
  const [draft, setDraft] = useState(null);
  const [catalogProfiles, setCatalogProfiles] = useState([]);
  const [catalogProfile, setCatalogProfile] = useState('');
  const [instructions, setInstructions] = useState([]);
  const [instructionProfiles, setInstructionProfiles] = useState([]);
  const [instructionProfile, setInstructionProfile] = useState('');
  // Черновики инструкций по отделам: переключили «Общие / ОП / СЗоВ» — набранное на месте.
  const [instructionDrafts, setInstructionDrafts] = useState({});
  const [saving, setSaving] = useState(false);
  const [requestSaved, setRequestSaved] = useState(null);
  const [requestDraft, setRequestDraft] = useState(null);
  const [requestMeta, setRequestMeta] = useState({ editable: false, templates: {}, executors: [], revision: 0 });

  useEffect(() => {
    let alive = true;
    (async () => {
      setLoading(true);
      try {
        const [catalogRes, instructionsRes] = await Promise.all([
          axios.get(`${apiBaseUrl}/api/it_tickets/catalog`, { headers: buildHeaders() }),
          axios.get(`${apiBaseUrl}/api/it_tickets/instructions`, { headers: buildHeaders() })
            .catch(() => ({ data: { items: [], editable_profiles: [] } })),
        ]);
        if (!alive) return;
        const nextCatalog = catalogRes?.data?.catalog || null;
        const editable = (catalogRes?.data?.catalog_editable_profiles || []).filter((profile) => HELPDESK_PROFILES.includes(profile));
        const typesEditable = Boolean(catalogRes?.data?.request_types_editable) && Array.isArray(catalogRes?.data?.request_types);
        setRequestMeta({
          editable: typesEditable,
          templates: catalogRes?.data?.request_templates || {},
          executors: catalogRes?.data?.request_executors || [],
          revision: Number(catalogRes?.data?.request_revision || 0),
        });
        if (typesEditable) {
          const nextRequest = requestDraftOf(catalogRes.data);
          setRequestSaved(nextRequest);
          setRequestDraft(deepCopy(nextRequest));
          // Кто правит категории (руководитель IT, суперадмин), видит их сразу — вкладка первая.
          setTab('categories');
        }
        setCatalog(nextCatalog);
        setDraft(deepCopy(nextCatalog));
        setCatalogProfiles(editable);
        const defaultProfile = catalogRes?.data?.default_profile;
        setCatalogProfile(editable.includes(defaultProfile) ? defaultProfile : (editable[0] || ''));
        const items = Array.isArray(instructionsRes?.data?.items) ? instructionsRes.data.items : [];
        const instructionEditable = Array.isArray(instructionsRes?.data?.editable_profiles) ? instructionsRes.data.editable_profiles : [];
        setInstructions(items);
        setInstructionProfiles(instructionEditable);
        setInstructionProfile(instructionEditable.includes(defaultProfile) ? defaultProfile : (instructionEditable[0] || ''));
      } catch (error) {
        if (alive) notify(error?.response?.data?.error || 'Не удалось загрузить настройки заявок', 'error');
      } finally {
        if (alive) setLoading(false);
      }
    })();
    return () => { alive = false; };
  }, [apiBaseUrl, buildHeaders, notify]);

  const instructionItem = useMemo(
    () => instructions.find((item) => item.profile === instructionProfile) || null,
    [instructions, instructionProfile]
  );
  const savedInstructions = (profile) => instructions.find((item) => item.profile === profile)?.instructions || '';
  const instructionDraft = instructionDrafts[instructionProfile] ?? (instructionItem?.instructions || '');
  const setInstructionDraft = (text) => setInstructionDrafts((prev) => ({ ...prev, [instructionProfile]: text }));

  const catalogDirty = useMemo(() => JSON.stringify(draft) !== JSON.stringify(catalog), [draft, catalog]);
  const instructionsDirty = (instructionItem?.instructions || '') !== instructionDraft;
  const requestDirty = useMemo(
    () => JSON.stringify(requestDraft) !== JSON.stringify(requestSaved),
    [requestDraft, requestSaved],
  );
  const dirty = tab === 'categories' ? requestDirty : tab === 'topics' ? catalogDirty : instructionsDirty;
  // Окну — есть ли несохранённое хоть где-то: «назад» к заявке тогда спросит.
  const anyDirty = catalogDirty || requestDirty || Object.entries(instructionDrafts)
    .some(([profile, text]) => text !== savedInstructions(profile));
  const dirtyRef = useRef(onDirtyChange);
  dirtyRef.current = onDirtyChange;
  useEffect(() => { dirtyRef.current?.(anyDirty); }, [anyDirty]);
  useEffect(() => () => dirtyRef.current?.(false), []);

  const saveCatalog = useCallback(async () => {
    setSaving(true);
    try {
      const res = await axios.put(`${apiBaseUrl}/api/it_tickets/catalog`, { catalog: draft }, { headers: buildHeaders() });
      const saved = res?.data?.catalog || draft;
      setCatalog(saved);
      setDraft(deepCopy(saved));
      notify('Темы заявок сохранены');
      onSaved?.();
    } catch (error) {
      notify(error?.response?.data?.error || 'Не удалось сохранить темы', 'error');
    } finally {
      setSaving(false);
    }
  }, [apiBaseUrl, buildHeaders, draft, notify, onSaved]);

  const saveInstructions = useCallback(async () => {
    setSaving(true);
    try {
      const res = await axios.put(
        `${apiBaseUrl}/api/it_tickets/instructions`,
        { profile: instructionProfile, instructions: instructionDraft },
        { headers: buildHeaders() }
      );
      const item = res?.data?.item;
      if (item) {
        setInstructions((prev) => [...prev.filter((entry) => entry.profile !== item.profile), item]);
        setInstructionDrafts((prev) => {
          const next = { ...prev };
          delete next[item.profile];
          return next;
        });
      }
      notify('Инструкции для ИИ сохранены');
    } catch (error) {
      notify(error?.response?.data?.error || 'Не удалось сохранить инструкции', 'error');
    } finally {
      setSaving(false);
    }
  }, [apiBaseUrl, buildHeaders, instructionDraft, instructionProfile, notify]);

  const saveRequest = useCallback(async () => {
    setSaving(true);
    try {
      const res = await axios.put(
        `${apiBaseUrl}/api/it_tickets/request_types`,
        { ...requestDraft, revision: requestMeta.revision },
        { headers: buildHeaders() }
      );
      const saved = requestDraftOf(res?.data);
      setRequestSaved(saved);
      setRequestDraft(deepCopy(saved));
      setRequestMeta((prev) => ({ ...prev, revision: Number(res?.data?.request_revision || prev.revision) }));
      notify('Категории заявок сохранены');
      onSaved?.();
    } catch (error) {
      notify(error?.response?.data?.error || 'Не удалось сохранить категории', 'error');
    } finally {
      setSaving(false);
    }
  }, [apiBaseUrl, buildHeaders, notify, onSaved, requestDraft, requestMeta.revision]);

  const save = tab === 'categories' ? saveRequest : tab === 'topics' ? saveCatalog : saveInstructions;
  const tabs = requestMeta.editable ? [CATEGORIES_TAB, ...TABS] : TABS;

  return (
    <>
      <div className="tv-modal-body tv-hd-settings">
        <div className="tv-hd-settings-tabs">
          <Segmented value={tab} options={tabs} onChange={setTab} ariaLabel="Что настроить" disabled={saving} />
        </div>
        {loading ? (
          <p className="tv-hd-empty">Загружаю настройки…</p>
        ) : tab === 'categories' ? (
          requestDraft && (
            <>
              <CategoriesEditor
                draft={requestDraft}
                setDraft={setRequestDraft}
                templates={requestMeta.templates}
                executors={requestMeta.executors}
                disabled={saving}
              />
              <DirectoryEditor
                title="Системы"
                hint="Список для поля «Системы» у категорий учётных записей: где завести или закрыть доступ."
                items={requestDraft.systems}
                addLabel="Система"
                disabled={saving}
                onChange={(systems) => setRequestDraft((prev) => ({ ...prev, systems }))}
              />
              <DirectoryEditor
                title="Программы"
                hint="Список для поля «Программа» у категории «Не работает программа». Пустой — заявитель пишет название сам."
                items={requestDraft.programs}
                addLabel="Программа"
                disabled={saving}
                onChange={(programs) => setRequestDraft((prev) => ({ ...prev, programs }))}
              />
            </>
          )
        ) : tab === 'topics' ? (
          catalogProfiles.length === 0 ? (
            <p className="tv-hd-empty">Темы правят администраторы и главы ОП и СЗоВ.</p>
          ) : (
            <>
              <div className="tv-composer-row tv-hd-settings-row">
                <span className="tv-composer-row-label">
                  Отдел
                  <InfoHint side="left" text="У каждого отдела свой список тем: из него ИИ выбирает тему заявки, его же видят в форме. Пустые названия не сохраняются." />
                </span>
                {catalogProfiles.length > 1 ? (
                  <Segmented
                    value={catalogProfile}
                    options={catalogProfiles.map((profile) => ({ value: profile, label: helpdeskProfileLabel(profile) }))}
                    onChange={setCatalogProfile}
                    ariaLabel="Отдел"
                    disabled={saving}
                  />
                ) : (
                  <span className="tv-hd-settings-value">{helpdeskProfileLabel(catalogProfile)}</span>
                )}
              </div>
              {draft?.[catalogProfile] && (
                <TopicsEditor draft={draft} setDraft={setDraft} profile={catalogProfile} disabled={saving} />
              )}
            </>
          )
        ) : instructionProfiles.length === 0 ? (
          <p className="tv-hd-empty">Инструкции для ИИ правят администраторы и главы ОП и СЗоВ.</p>
        ) : (
          <>
            <div className="tv-composer-row tv-hd-settings-row">
              <span className="tv-composer-row-label">
                Для кого
                <InfoHint side="left" text="Заметки добавляются к заданию для ИИ и важнее базовых правил. Сюда пишут недавние изменения: новый софт, переименованные системы, новые рабочие места. «Общие» действуют для всех отделов." />
              </span>
              {instructionProfiles.length > 1 ? (
                <Segmented
                  value={instructionProfile}
                  options={instructionProfiles.map((profile) => ({ value: profile, label: INSTRUCTION_LABELS[profile] || profile }))}
                  onChange={setInstructionProfile}
                  ariaLabel="Для кого инструкции"
                  disabled={saving}
                />
              ) : (
                <span className="tv-hd-settings-value">{INSTRUCTION_LABELS[instructionProfile] || instructionProfile}</span>
              )}
            </div>
            <textarea
              className="tv-textarea tv-hd-instructions"
              value={instructionDraft}
              maxLength={INSTRUCTIONS_MAX}
              disabled={saving}
              rows={9}
              aria-label="Инструкции для ИИ"
              placeholder="Например: «С 01.12 телефония Oktell заменена на iCORE Phone — заявки по звонкам относить к теме „Телефония“. Добавлены РМ 31–35»."
              onChange={(event) => setInstructionDraft(event.target.value)}
            />
            <p className="tv-hd-settings-meta">
              {instructionItem?.updated_at
                ? `Изменил ${instructionItem.updated_by_name || '—'} · ${instructionItem.updated_at}`
                : 'Ещё не заполнялись'}
              <span>{instructionDraft.length}/{INSTRUCTIONS_MAX}</span>
            </p>
          </>
        )}
      </div>
      <div className="tv-modal-footer">
        <button type="button" className="tv-btn tv-btn-ghost tv-modal-cancel" disabled={saving} onClick={onBack}>
          К заявке
        </button>
        <button type="button" className="tv-btn tv-btn-primary" disabled={saving || loading || !dirty} onClick={save}>
          {saving ? 'Сохраняю…' : 'Сохранить'}
        </button>
      </div>
    </>
  );
};

export default memo(HelpdeskSettingsPanel);
