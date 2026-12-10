import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { ChevronRight, Loader2, Plus, X } from 'lucide-react';
import { IosHint, IosModal, IosSegmented, IosToggle, iosBtnGhost, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';
import { Loading } from '../hr_office/hrUi';
import {
    ErrorNote, FIELD, FIELD_INVALID, Field, Footnote, FormSelect, Group, GroupRow, GroupTitle, PersonSelect, SHEET_BODY, SheetTabs,
    StatusWord,
} from '../fixed_assets/fixedAssetsUi';
import PlanSubtasks from './PlanSubtasks';
import {
    CHECKLIST_EVENTS, INTERVIEW_STAGES_LABEL, ITEM_KIND_LABELS, MONTHLY_MOVE_LABELS, MONTHLY_MOVE_NEEDS_REASON, MONTHLY_STATUS_LABELS,
    MONTHLY_STATUS_TONE, SELECTION_FLAGS, STAFF_TYPES, STATUS_LABELS, WORK_FORMATS, dayText, errorFields, errorText, fteText,
    contractOptions, monthName, offsetText, parseOffset, portraitFields,
} from './requestsMeta';

/*
 * Настройки HR-процесса во «Воронке найма» (ТЗ «HR-процесс», очередь 1). Ведёт HR («Справочники — HRD/HR: Р»):
 *   ApprovalSection   «Согласование»: согласующий роста по отделам (маршрут ТЗ 5.1), согласующий по умолчанию
 *                     и «Индивидуальных условий», SLA по типу персонала, срок мониторинга ЗП;
 *   PositionSheet     карточка должности (вакансии воронки): что подставится в заявку на найм (ФТ-2);
 *   PlanSheet         месячная задача на найм: рекрутер, статус, структура плана, заявки.
 */

const DANGER_BTN = `${iosBtnGhost} !text-rose-600 hover:!bg-rose-50`;
const TEXTAREA = `${FIELD} min-h-[72px] resize-y leading-snug`;
const ROW2 = { display: 'grid', gap: 12, gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))' };
const YES_NO = [{ value: 'yes', label: 'Да' }, { value: 'no', label: 'Нет' }];

/* Подпись поля с пояснением под «i»: текст нужен, только когда человек не понял поле. */
const HintLabel = ({ text, hint }) => (
    <span className="inline-flex items-center gap-1">{text}<IosHint text={hint} /></span>
);

/* «Мониторинг ЗП»: «HRD» (пусто) и сотрудники HR; ответственный, ушедший из HR, остаётся видимым с пометкой — его
   можно заменить, а система его и так пропускает. */
const monitoringOptions = (data) => {
    const people = data?.hr_people || [];
    const options = [{ value: '', label: 'HRD — глава отдела HR' }, ...people.map((person) => ({ value: String(person.id), label: person.name }))];
    const current = data?.settings?.monitoring_hr_id;
    if (current && !people.some((person) => person.id === current)) {
        options.push({ value: String(current), label: `${data.monitoring_hr_name || 'Сотрудник'} · не в HR` });
    }
    return options;
};

const usePeople = (api) => {
    const [people, setPeople] = useState([]);
    useEffect(() => {
        let alive = true;
        api.get('/requests/people').then(({ data }) => { if (alive) setPeople(data.items || []); }).catch(() => {});
        return () => { alive = false; };
    }, [api]);
    return people;
};

/* ─── «Согласование» ──────────────────────────────────────────────────────── */
export const ApprovalSection = ({ api, toast }) => {
    const people = usePeople(api);
    const [data, setData] = useState(null);
    const [draft, setDraft] = useState(null);
    const [saving, setSaving] = useState(false);
    const [error, setError] = useState('');
    const load = useCallback(() => api.get('/requests/settings').then(({ data: payload }) => {
        setData(payload);
        setDraft({
            default_approver_id: payload.settings.default_approver_id || null,
            individual_approver_id: payload.settings.individual_approver_id || null,
            monitoring_hr_id: payload.settings.monitoring_hr_id || null,
            sla_linear: String(payload.settings.sla_days.linear),
            sla_nonlinear: String(payload.settings.sla_days.nonlinear),
            monitoring_days: String(payload.settings.monitoring_days),
            approval_days: String(payload.settings.approval_days),
            routes: Object.fromEntries(payload.routes.map((row) => [row.department_id, row.approver_id || null])),
        });
    }).catch((requestError) => setError(errorText(requestError, 'Настройки не загрузились'))), [api]);
    useEffect(() => { load(); }, [load]);

    if (!draft) return error ? <ErrorNote text={error} /> : <Loading text="Загружаем…" />;
    const defaultName = (people.find((p) => p.id === draft.default_approver_id) || {}).name || data.default_approver_name || '';
    const save = async () => {
        setSaving(true);
        setError('');
        try {
            await api.put('/requests/settings', {
                default_approver_id: draft.default_approver_id, individual_approver_id: draft.individual_approver_id,
                monitoring_hr_id: draft.monitoring_hr_id,
                sla_days: { linear: draft.sla_linear, nonlinear: draft.sla_nonlinear }, monitoring_days: draft.monitoring_days,
                approval_days: draft.approval_days,
                routes: Object.entries(draft.routes).map(([departmentId, approverId]) => ({ department_id: Number(departmentId), approver_id: approverId })),
            });
            toast('Настройки сохранены', 'success');
            await load();
        } catch (requestError) {
            setError(errorText(requestError, 'Не сохранилось'));
        } finally {
            setSaving(false);
        }
    };
    const setRoute = (departmentId, approverId) => setDraft((prev) => ({ ...prev, routes: { ...prev.routes, [departmentId]: approverId } }));
    return (
        <div className="max-w-3xl space-y-4">
            <ErrorNote text={error} />
            <div>
                <GroupTitle>Согласующие</GroupTitle>
                <Group>
                    <div className="space-y-3 px-4 py-3">
                        <Field label={<HintLabel text="По умолчанию" hint="Согласует рост любого отдела, у которого нет своего согласующего в списке ниже." />}>
                            <PersonSelect people={people} value={draft.default_approver_id}
                                          onChange={(value) => setDraft((prev) => ({ ...prev, default_approver_id: value }))} />
                        </Field>
                        <Field label={<HintLabel text="Индивидуальные условия" hint="Согласует заявки с индивидуальными условиями — после согласующего отдела. Пусто — тот же, что по умолчанию." />}>
                            <PersonSelect people={people} value={draft.individual_approver_id}
                                          onChange={(value) => setDraft((prev) => ({ ...prev, individual_approver_id: value }))}
                                          placeholder="Тот же, что по умолчанию" />
                        </Field>
                        <Field label={<HintLabel text="Мониторинг ЗП" hint="Кому система поручает мониторинг зарплат нелинейной заявки. Сменить ответственного у конкретной заявки можно в её карточке. «HRD» — глава отдела HR." />}>
                            <FormSelect value={draft.monitoring_hr_id ? String(draft.monitoring_hr_id) : ''} searchable searchPlaceholder="Фамилия…"
                                        onChange={(value) => setDraft((prev) => ({ ...prev, monitoring_hr_id: value ? Number(value) : null }))}
                                        options={monitoringOptions(data)} />
                        </Field>
                    </div>
                </Group>
            </div>
            <div>
                <GroupTitle>Сроки</GroupTitle>
                <Group>
                    <div className="px-4 py-3" style={ROW2}>
                        <Field label="SLA линейного, дней"><input className={FIELD} inputMode="numeric" value={draft.sla_linear}
                                                                  onChange={(event) => setDraft((prev) => ({ ...prev, sla_linear: event.target.value.replace(/[^\d]/g, '') }))} /></Field>
                        <Field label="SLA нелинейного, дней"><input className={FIELD} inputMode="numeric" value={draft.sla_nonlinear}
                                                                    onChange={(event) => setDraft((prev) => ({ ...prev, sla_nonlinear: event.target.value.replace(/[^\d]/g, '') }))} /></Field>
                        <Field label="Мониторинг ЗП, дней"><input className={FIELD} inputMode="numeric" value={draft.monitoring_days}
                                                                  onChange={(event) => setDraft((prev) => ({ ...prev, monitoring_days: event.target.value.replace(/[^\d]/g, '') }))} /></Field>
                        <Field label={<HintLabel text="Согласование, дней" hint="Сколько дней согласующий решает по заявке. Шаг ждёт дольше — согласующему и HRD приходит напоминание в колокол и Telegram, один раз на шаг." />}>
                            <input className={FIELD} inputMode="numeric" value={draft.approval_days}
                                   onChange={(event) => setDraft((prev) => ({ ...prev, approval_days: event.target.value.replace(/[^\d]/g, '') }))} />
                        </Field>
                    </div>
                </Group>
            </div>
            <div>
                <GroupTitle>Согласующий роста по отделам</GroupTitle>
                <Group>
                    {data.routes.map((row) => (
                        <div key={row.department_id} className="grid items-center gap-3 px-4 py-2" style={{ gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1.2fr)' }}>
                            <div className="min-w-0">
                                <div className="truncate text-[14px] text-slate-900">{row.department_name}</div>
                                {row.head_name && <div className="truncate text-[12px] text-slate-500">{row.head_name}</div>}
                            </div>
                            {/* Первый пункт — «По умолчанию»: так выбранного согласующего можно снять. */}
                            <FormSelect value={draft.routes[row.department_id] ? String(draft.routes[row.department_id]) : ''}
                                        onChange={(value) => setRoute(row.department_id, value ? Number(value) : null)} searchable
                                        searchPlaceholder="Фамилия…"
                                        options={[{ value: '', label: defaultName ? `По умолчанию — ${defaultName}` : 'По умолчанию' },
                                            ...people.map((person) => ({ value: String(person.id), label: person.name, meta: person.department_name || '' }))]} />
                        </div>
                    ))}
                </Group>
            </div>
            <div className="flex justify-end">
                <button type="button" className={iosBtnPrimary} onClick={save} disabled={saving}>
                    {saving && <Loader2 size={15} className="animate-spin" />} Сохранить
                </button>
            </div>
        </div>
    );
};

/* ─── Карточка должности (ФТ-2) ───────────────────────────────────────────── */
const POSITION_TABS = [
    { value: 'main', label: 'Должность' },
    { value: 'conditions', label: 'Условия' },
    { value: 'portrait', label: 'Портрет' },
    { value: 'selection', label: 'Отбор' },
    { value: 'checklists', label: 'Чек-листы' },
];
/* Ролевой чек-лист (ТЗ 3.1): пункты по событию — отдел-исполнитель, что сделать, срок относительно даты события. */
const checklistForm = (checklists) => Object.fromEntries(CHECKLIST_EVENTS.map((event) => [event.value,
    ((checklists || {})[event.value] || []).map((item) => ({ department_id: item.department_id || null, text: item.text || '',
        offset_days: String(item.offset_days ?? 0), required: item.required !== false }))]));
const checklistBody = (checklists) => Object.fromEntries(CHECKLIST_EVENTS.map((event) => [event.value,
    ((checklists || {})[event.value] || []).filter((item) => item.text.trim()).map((item) => ({
        department_id: item.department_id || null, text: item.text.trim(),
        offset_days: parseOffset(item.offset_days) ?? 0, required: item.required,
    }))]));
const positionForm = (row) => ({
    name: row?.name || '', department_id: row?.department_id || null, staff_type: row?.staff_type || null,
    salary: row?.salary ?? '', salary_min: row?.salary_min ?? '', salary_max: row?.salary_max ?? '', motivation: row?.motivation || '',
    contract_type: row?.contract_type || null, schedule: row?.schedule || '', work_format: row?.work_format || null,
    probation: row?.probation ?? null, probation_days: row?.probation_days ?? '', portrait: { ...(row?.portrait || {}) },
    selection: { ...(row?.selection || {}) }, is_active: row?.is_active ?? true, checklists: checklistForm(row?.checklists),
});

export const PositionSheet = ({ open, row, api, toast, departments = [], contractTypes = [], onClose, onSaved }) => {
    const [form, setForm] = useState(() => positionForm(row));
    const [initialForm] = useState(() => positionForm(row));
    const [tab, setTab] = useState('main');
    const [checklistEvent, setChecklistEvent] = useState('hire');
    const [fields, setFields] = useState({});
    const [error, setError] = useState('');
    const [saving, setSaving] = useState(false);
    const set = (key, value) => setForm((prev) => ({ ...prev, [key]: value }));
    const items = form.checklists[checklistEvent] || [];
    const setItems = (next) => setForm((prev) => ({ ...prev, checklists: { ...prev.checklists, [checklistEvent]: next } }));
    const setItem = (index, key, value) => setItems(items.map((item, position) => (position === index ? { ...item, [key]: value } : item)));
    const save = async () => {
        const badOffset = CHECKLIST_EVENTS.find((event) => (form.checklists[event.value] || [])
            .some((item) => item.text.trim() && parseOffset(item.offset_days) === null));
        if (badOffset) {
            setChecklistEvent(badOffset.value);
            setTab('checklists');
            setError('Срок пункта чек-листа — целое число дней: −1, 0, 2');
            return;
        }
        setSaving(true);
        setError('');
        try {
            const body = { ...form, salary: form.salary === '' ? null : form.salary, salary_min: form.salary_min === '' ? null : form.salary_min,
                salary_max: form.salary_max === '' ? null : form.salary_max, probation_days: form.probation ? form.probation_days || null : null,
                checklists: checklistBody(form.checklists) };
            // Портрет ведут и главы отделов («Шаблоны портретов»), а окно могло быть открыто давно: «не правили» —
            // сервер оставит сохранённый шаблон. Сам портрет шлём всегда: прежний сервер без него записал бы пустой.
            if (row?.id) body.portrait_changed = JSON.stringify(form.portrait) !== JSON.stringify(initialForm.portrait);
            // Чек-лист — только если его правили: без поля сервер оставляет сохранённый.
            if (row?.id && JSON.stringify(form.checklists) === JSON.stringify(initialForm.checklists)) delete body.checklists;
            const { data } = row?.id ? await api.put(`/requests/positions/${row.id}`, body) : await api.post('/requests/positions', body);
            toast('Должность сохранена', 'success');
            onSaved?.(data);
        } catch (requestError) {
            const errors = errorFields(requestError);
            setFields(errors);
            setError(errorText(requestError, 'Не сохранилось'));
            const first = Object.keys(errors)[0] || '';
            if (first.startsWith('selection')) setTab('selection');
            else if (['salary_max', 'probation_days'].includes(first)) setTab('conditions');
            else if (first) setTab('main');
        } finally {
            setSaving(false);
        }
    };
    const footer = (
        <div className="flex justify-end gap-2">
            <button type="button" className={iosBtnSecondary} onClick={onClose} disabled={saving}>Отмена</button>
            <button type="button" className={iosBtnPrimary} onClick={save} disabled={saving}>{saving && <Loader2 size={15} className="animate-spin" />} Сохранить</button>
        </div>
    );
    return (
        <IosModal open={open} onClose={onClose} title={row?.id ? form.name || 'Должность' : 'Новая должность'} subtitle="Подставится в заявку на найм"
                  maxWidth="max-w-2xl" footer={footer}>
            <div className="space-y-4">
                <SheetTabs value={tab} onChange={setTab} options={POSITION_TABS} ariaLabel="Раздел карточки должности" />
                <ErrorNote text={error} />
                <div className={SHEET_BODY}>
                    {tab === 'main' && (
                        <div className="space-y-3">
                            <Field label="Название" required error={fields.name || ''}>
                                <input className={`${FIELD} ${fields.name ? FIELD_INVALID : ''}`} value={form.name} onChange={(event) => set('name', event.target.value)} />
                            </Field>
                            <Field label="Отдел">
                                <FormSelect value={form.department_id ? String(form.department_id) : ''} searchable placeholder="Не указан"
                                            onChange={(value) => set('department_id', value ? Number(value) : null)}
                                            options={[{ value: '', label: 'Не указан' }, ...departments.map((d) => ({ value: String(d.id), label: d.name }))]} />
                            </Field>
                            <Field label={<HintLabel text="Тип персонала" hint="Определяет SLA заявки и состав портрета кандидата; у нелинейного персонала заявка сначала проходит мониторинг ЗП у HR." />}
                                   required error={fields.staff_type || ''}>
                                <IosSegmented stretch value={form.staff_type || ''} onChange={(value) => set('staff_type', value)} ariaLabel="Тип персонала" options={STAFF_TYPES} />
                            </Field>
                            <Group>
                                <label className="flex min-h-[44px] cursor-pointer items-center justify-between gap-4 px-4 py-2">
                                    <span className="text-[14px] text-slate-900">Действует</span>
                                    <IosToggle checked={Boolean(form.is_active)} onChange={() => set('is_active', !form.is_active)} ariaLabel="Действует" />
                                </label>
                            </Group>
                        </div>
                    )}
                    {tab === 'conditions' && (
                        <div className="space-y-3">
                            <Field label="Тип договора">
                                <IosSegmented stretch value={form.contract_type || ''} onChange={(value) => set('contract_type', value)} ariaLabel="Тип договора"
                                              options={contractOptions(contractTypes, form.contract_type)} />
                            </Field>
                            <div style={ROW2}>
                                <Field label="Типовой оклад, ₸"><input className={FIELD} inputMode="decimal" value={form.salary} onChange={(event) => set('salary', event.target.value)} /></Field>
                                <Field label="Диапазон от, ₸"><input className={FIELD} inputMode="decimal" value={form.salary_min} onChange={(event) => set('salary_min', event.target.value)} /></Field>
                                <Field label="до, ₸" error={fields.salary_max || ''}><input className={`${FIELD} ${fields.salary_max ? FIELD_INVALID : ''}`} inputMode="decimal" value={form.salary_max} onChange={(event) => set('salary_max', event.target.value)} /></Field>
                            </div>
                            <Field label="Мотивационная схема"><textarea className={TEXTAREA} value={form.motivation} onChange={(event) => set('motivation', event.target.value)} /></Field>
                            <Field label="График работы"><input className={FIELD} value={form.schedule} onChange={(event) => set('schedule', event.target.value)} placeholder="2/2, 08:00–20:00" /></Field>
                            <Field label="Формат работы">
                                <IosSegmented stretch value={form.work_format || ''} onChange={(value) => set('work_format', value)} ariaLabel="Формат работы" options={WORK_FORMATS} />
                            </Field>
                            <div style={ROW2}>
                                <Field label="Испытательный срок">
                                    <IosSegmented stretch value={form.probation === true ? 'yes' : form.probation === false ? 'no' : ''}
                                                  onChange={(value) => set('probation', value === 'yes')} ariaLabel="Испытательный срок" options={YES_NO} />
                                </Field>
                                {form.probation && (
                                    <Field label="Срок ИС, дней" required error={fields.probation_days || ''}>
                                        <input className={`${FIELD} ${fields.probation_days ? FIELD_INVALID : ''}`} inputMode="numeric" value={form.probation_days}
                                               onChange={(event) => set('probation_days', event.target.value.replace(/[^\d]/g, ''))} />
                                    </Field>
                                )}
                            </div>
                        </div>
                    )}
                    {tab === 'portrait' && (
                        <div className="space-y-3">
                            {portraitFields(form.staff_type).map((field) => (
                                <Field key={field.key} label={field.label}>
                                    <textarea className={TEXTAREA} value={form.portrait[field.key] || ''}
                                              onChange={(event) => set('portrait', { ...form.portrait, [field.key]: event.target.value })} />
                                </Field>
                            ))}
                        </div>
                    )}
                    {tab === 'selection' && (
                        <div className="space-y-3">
                            {form.staff_type === 'nonlinear' && (
                                <Field label={INTERVIEW_STAGES_LABEL}>
                                    <textarea className={TEXTAREA} value={form.selection.interview_stages || ''}
                                              onChange={(event) => set('selection', { ...form.selection, interview_stages: event.target.value })} />
                                </Field>
                            )}
                            <Group>
                                {SELECTION_FLAGS.map((flag) => {
                                    const on = Boolean(form.selection[flag.key]);
                                    return (
                                        <div key={flag.key} className="px-4 py-2">
                                            <label className="flex min-h-[36px] cursor-pointer items-center justify-between gap-4">
                                                <span className="text-[14px] text-slate-900">{flag.label}</span>
                                                <IosToggle checked={on} onChange={() => set('selection', { ...form.selection, [flag.key]: !on })} ariaLabel={flag.label} />
                                            </label>
                                            {on && flag.detail && (
                                                <div className="mt-1.5 pb-1">
                                                    <Field label={flag.detailLabel} error={fields[`selection.${flag.detail}`] || ''}>
                                                        <input className={FIELD} inputMode={flag.number ? 'numeric' : undefined} value={form.selection[flag.detail] ?? ''}
                                                               onChange={(event) => set('selection', { ...form.selection,
                                                                   [flag.detail]: flag.number ? event.target.value.replace(/[^\d]/g, '') : event.target.value })} />
                                                    </Field>
                                                </div>
                                            )}
                                        </div>
                                    );
                                })}
                            </Group>
                        </div>
                    )}
                    {tab === 'checklists' && (
                        <div className="space-y-3">
                            <IosSegmented stretch value={checklistEvent} onChange={setChecklistEvent} options={CHECKLIST_EVENTS} ariaLabel="Событие" />
                            {items.map((item, index) => (
                                <div key={index} className="space-y-2 rounded-2xl bg-white p-3 ring-1 ring-slate-200/70">
                                    <div className="grid items-center gap-2" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
                                        <input className={FIELD} value={item.text} placeholder="Что сделать: учётки и доступы, пропуск, приказ…"
                                               aria-label="Пункт чек-листа" onChange={(event) => setItem(index, 'text', event.target.value)} />
                                        <button type="button" aria-label="Убрать пункт" onClick={() => setItems(items.filter((_item, position) => position !== index))}
                                                className="rounded-full p-1.5 text-slate-300 transition hover:bg-slate-100 hover:text-slate-500"><X size={16} /></button>
                                    </div>
                                    <div className="grid items-center gap-2" style={{ gridTemplateColumns: 'minmax(0, 1fr) 88px auto' }}>
                                        <FormSelect value={item.department_id ? String(item.department_id) : ''} searchable placeholder="Отдел-исполнитель"
                                                    onChange={(value) => setItem(index, 'department_id', value ? Number(value) : null)}
                                                    options={departments.map((department) => ({ value: String(department.id), label: department.name }))} />
                                        <input className={`${FIELD} ${parseOffset(item.offset_days) === null ? FIELD_INVALID : ''}`} inputMode="text"
                                               value={item.offset_days} aria-label="Срок, дней"
                                               title={offsetText(item.offset_days)} placeholder="0"
                                               onChange={(event) => setItem(index, 'offset_days', event.target.value.replace(/[^\d−-]/g, '').replace('−', '-'))} />
                                        <label className="flex items-center gap-2 text-[13px] text-slate-600">
                                            <IosToggle checked={item.required} onChange={() => setItem(index, 'required', !item.required)} ariaLabel="Обязательный пункт" />
                                            обяз.
                                        </label>
                                    </div>
                                    <div className={`px-1 text-[12px] ${parseOffset(item.offset_days) === null ? 'text-rose-600' : 'text-slate-500'}`}>
                                        {parseOffset(item.offset_days) === null ? 'Срок — целое число дней: −1, 0, 2' : `Срок: ${offsetText(item.offset_days)}`}
                                    </div>
                                </div>
                            ))}
                            <button type="button" className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[13px] font-semibold text-blue-600 transition hover:bg-blue-50"
                                    onClick={() => setItems([...items, { department_id: null, text: '', offset_days: '0', required: true }])}>
                                <Plus size={14} strokeWidth={2.4} /> Пункт
                            </button>
                            <Footnote>Срок — в днях от даты события: −1 — за день до, 0 — в день, 2 — через два дня. Пункты получат отделы при приёме, увольнении или изменении условий сотрудника на этой должности.</Footnote>
                        </div>
                    )}
                </div>
            </div>
        </IosModal>
    );
};

/* Строка должности в списке вакансий: что подставится в заявку — одной строкой. */
export const positionSummary = (row) => [
    row.staff_type === 'nonlinear' ? 'нелинейный' : row.staff_type === 'linear' ? 'линейный' : null,
    row.salary ? `оклад ${Math.round(Number(row.salary)).toLocaleString('ru-RU')} ₸` : null,
    row.probation ? `ИС ${row.probation_days} дн.` : null,
].filter(Boolean).join(' · ');

/* ─── Месячная задача на найм (ТЗ 3.4) ─────────────────────────────────────── */
export const PlanSheet = ({ open, planId, api, toast, recruiters = [], canManage = false, onClose, onChanged, onOpenRequest }) => {
    const [plan, setPlan] = useState(null);
    const [error, setError] = useState('');
    const [busy, setBusy] = useState('');
    const [move, setMove] = useState(null);
    const [reason, setReason] = useState('');
    const load = useCallback(() => api.get(`/plans/${planId}/card`).then(({ data }) => { setPlan(data); setError(''); })
        .catch((requestError) => setError(errorText(requestError, 'Задача не открылась'))), [api, planId]);
    useEffect(() => { load(); }, [load]);

    const setRecruiter = async (recruiterId) => {
        setBusy('recruiter');
        try {
            await api.patch(`/plans/${planId}`, { recruiter_id: recruiterId ? Number(recruiterId) : null });
            await load();
            onChanged?.();
            toast(recruiterId ? 'Рекрутер назначен' : 'Рекрутер снят', 'success');
        } catch (requestError) {
            toast(errorText(requestError, 'Не сохранилось'), 'error');
        } finally {
            setBusy('');
        }
    };
    const runMove = async (target) => {
        if (MONTHLY_MOVE_NEEDS_REASON.includes(target) && !reason.trim()) { setError('Укажите причину'); return; }
        setBusy(target);
        setError('');
        try {
            const { data } = await api.post(`/plans/${planId}/status`, { status: target, reason });
            setPlan(data);
            setMove(null);
            setReason('');
            onChanged?.();
        } catch (requestError) {
            setError(errorText(requestError, 'Не получилось'));
        } finally {
            setBusy('');
        }
    };

    const recruiterOptions = useMemo(() => [{ value: '', label: 'Общий план' }, ...recruiters.map((r) => ({ value: String(r.id), label: r.name }))], [recruiters]);
    if (!plan) {
        return (
            <IosModal open={open} onClose={onClose} title="Месячная задача на найм">
                {error ? <ErrorNote text={error} /> : <Loading text="Открываем…" />}
            </IosModal>
        );
    }
    // Порядок кнопок: красная «Отменить» — слева, главная (ход подбора) — справа, как в карточке заявки.
    const MOVE_ORDER = ['cancelled', 'paused', 'open', 'selection', 'offer'];
    const moves = [...(plan.moves || [])].sort((a, b) => MOVE_ORDER.indexOf(a) - MOVE_ORDER.indexOf(b));
    const structure = Object.entries(plan.structure || {}).filter(([, value]) => Number(value) > 0)
        .map(([kind, value]) => `${ITEM_KIND_LABELS[kind] || kind} ${fteText(value)}`).join(' · ');
    let footer = null;
    if (move) {
        footer = (
            <div className="flex justify-end gap-2">
                <button type="button" className={iosBtnSecondary} onClick={() => { setMove(null); setError(''); }} disabled={Boolean(busy)}>Назад</button>
                <button type="button" className={`${iosBtnPrimary} ${move === 'cancelled' ? '!bg-rose-600 hover:!bg-rose-700' : ''}`}
                        onClick={() => runMove(move)} disabled={Boolean(busy)}>
                    {busy === move && <Loader2 size={15} className="animate-spin" />} {MONTHLY_MOVE_LABELS[move]}
                </button>
            </div>
        );
    } else if (moves.length) {
        footer = (
            <div className="flex flex-wrap justify-end gap-2">
                {moves.map((target) => {
                    const needsReason = MONTHLY_MOVE_NEEDS_REASON.includes(target);
                    const className = target === 'cancelled' ? `${DANGER_BTN} mr-auto` : needsReason ? iosBtnSecondary : iosBtnPrimary;
                    return (
                        <button key={target} type="button" className={className} disabled={Boolean(busy)}
                                onClick={() => (needsReason ? (setMove(target), setReason(''), setError('')) : runMove(target))}>
                            {busy === target && <Loader2 size={15} className="animate-spin" />} {MONTHLY_MOVE_LABELS[target] || target}
                        </button>
                    );
                })}
            </div>
        );
    }
    return (
        <IosModal open={open} onClose={onClose} onBack={move ? () => setMove(null) : null} maxWidth="max-w-xl" footer={footer}
                  title={[plan.vacancy_name, plan.department_name].filter(Boolean).join(' · ') || 'Месячная задача на найм'}
                  subtitle={`План найма · ${monthName(plan.month)}`}>
            {move ? (
                <div className="space-y-3">
                    <ErrorNote text={error} />
                    <Field label="Причина" required>
                        <textarea autoFocus className={TEXTAREA} value={reason} onChange={(event) => setReason(event.target.value)} />
                    </Field>
                </div>
            ) : (
                <div className="space-y-4">
                    <ErrorNote text={error} />
                    <Group>
                        <GroupRow label="Статус"><StatusWord tone={MONTHLY_STATUS_TONE[plan.status]}>{MONTHLY_STATUS_LABELS[plan.status] || plan.status}</StatusWord></GroupRow>
                        <GroupRow label="Причина" stacked>{plan.status_reason}</GroupRow>
                        <GroupRow label="План, FTE">{fteText(plan.plan_fte)}</GroupRow>
                        <GroupRow label="Из чего">{structure}</GroupRow>
                        <GroupRow label="Закрыто">
                            {`${fteText(plan.fact)}${plan.internal_closed ? ` · из них сотрудниками ${fteText(plan.internal_closed)}` : ''}`}
                        </GroupRow>
                        <GroupRow label="Остаток">{fteText(plan.remainder)}</GroupRow>
                        <GroupRow label="Срок закрытия">
                            {plan.planned_date ? <span className={plan.overdue ? 'font-semibold text-rose-600' : ''}>{dayText(plan.planned_date)}{plan.overdue ? ' · просрочен' : ''}</span> : ''}
                        </GroupRow>
                    </Group>
                    <Field label="Рекрутер">
                        {canManage ? (
                            <FormSelect value={plan.recruiter_id ? String(plan.recruiter_id) : ''} onChange={setRecruiter} searchable
                                        options={recruiterOptions} placeholder="Общий план" disabled={busy === 'recruiter'} />
                        ) : <div className="px-1 text-[14px] text-slate-900">{plan.recruiter_name || 'Общий план'}</div>}
                    </Field>
                    <PlanSubtasks plan={plan} api={api} toast={toast} onPlan={(data) => { setPlan(data); onChanged?.(); }} />
                    {(plan.requests || []).length > 0 && (
                        <div>
                            <GroupTitle>Заявки на найм</GroupTitle>
                            <Group>
                                {plan.requests.map((request) => (
                                    <button key={request.id} type="button" disabled={!onOpenRequest}
                                            onClick={() => onOpenRequest?.(request.id)}
                                            className="flex w-full items-center gap-3 px-4 py-2.5 text-left transition hover:bg-slate-50 disabled:hover:bg-transparent">
                                        <div className="min-w-0 flex-1">
                                            <div className="truncate text-[14px] text-slate-900">№ {request.id} · {request.manager_name || request.department_name}</div>
                                            <div className="truncate text-[12.5px] text-slate-500">
                                                {[`${fteText(request.fte_count)} FTE`, request.plan_date ? `до ${dayText(request.plan_date)}` : null].filter(Boolean).join(' · ')}
                                            </div>
                                        </div>
                                        <StatusWord tone="slate">{STATUS_LABELS[request.status] || request.status}</StatusWord>
                                        {onOpenRequest && <ChevronRight size={16} className="shrink-0 text-slate-300" />}
                                    </button>
                                ))}
                            </Group>
                        </div>
                    )}
                    {!(plan.requests || []).length && <Footnote>План заведён вручную, без заявок на найм.</Footnote>}
                </div>
            )}
        </IosModal>
    );
};
