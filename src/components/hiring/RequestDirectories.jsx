import React, { useCallback, useEffect, useState } from 'react';
import { ChevronRight, Loader2, Plus } from 'lucide-react';
import { IosModal, IosSegmented, IosToggle, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';
import { Loading } from '../hr_office/hrUi';
import { ErrorNote, FIELD, FIELD_INVALID, Field, Footnote, FormSelect, Group, GroupTitle, StatusWord } from '../fixed_assets/fixedAssetsUi';
import { EXECUTOR_KINDS, INITIATORS, errorFields, errorText, executorText, offsetText, parseOffset } from './requestsMeta';

/*
 * «Настройки → Справочники» HR-процесса (ТЗ 3.1): типы договоров, сроки увольнения (шаги offboarding по типу договора,
 * ТЗ 5.6), причины увольнения. Ведёт HR; заполнены значениями ТЗ, дальше — его данные. Удаления нет — выключатель
 * «Действует» (ТЗ 8.2: сущности не удаляются). Ролевой чек-лист живёт в карточке должности («Вакансии»).
 * Понадобятся заявке на приём и увольнению (очереди 2–3); сейчас ими пользуется заявка на найм — тип договора.
 */

const SECTIONS = [{ value: 'contracts', label: 'Договоры' }, { value: 'dismissal', label: 'Увольнение' }];
const ROW = 'flex w-full items-center gap-3 px-4 py-2.5 text-left transition hover:bg-slate-50';
const ADD = 'inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[13px] font-semibold text-blue-600 transition hover:bg-blue-50';

const EditModal = ({ open, title, saving, error, onClose, onSave, children }) => (
    <IosModal open={open} onClose={onClose} title={title} maxWidth="max-w-lg"
              footer={(
                  <div className="flex justify-end gap-2">
                      <button type="button" className={iosBtnSecondary} onClick={onClose} disabled={saving}>Отмена</button>
                      <button type="button" className={iosBtnPrimary} onClick={onSave} disabled={saving}>
                          {saving && <Loader2 size={15} className="animate-spin" />} Сохранить
                      </button>
                  </div>
              )}>
        <div className="space-y-3">
            <ErrorNote text={error} />
            {children}
        </div>
    </IosModal>
);

const ActiveRow = ({ value, onChange }) => (
    <Group>
        <label className="flex min-h-[44px] cursor-pointer items-center justify-between gap-4 px-4 py-2">
            <span className="text-[14px] text-slate-900">Действует</span>
            <IosToggle checked={Boolean(value)} onChange={() => onChange(!value)} ariaLabel="Действует" />
        </label>
    </Group>
);

export default function RequestDirectories({ api, toast }) {
    const [section, setSection] = useState('contracts');
    const [data, setData] = useState(null);
    const [error, setError] = useState('');
    const [edit, setEdit] = useState(null);           // { kind, row, form }
    const [saving, setSaving] = useState(false);
    const [formError, setFormError] = useState('');
    const [fields, setFields] = useState({});

    const load = useCallback(() => api.get('/requests/directories').then(({ data: payload }) => { setData(payload); setError(''); })
        .catch((requestError) => setError(errorText(requestError, 'Справочники не загрузились'))), [api]);
    useEffect(() => { load(); }, [load]);

    const open = (kind, row, form) => { setEdit({ kind, row, form }); setFormError(''); setFields({}); };
    const set = (key, value) => setEdit((prev) => ({ ...prev, form: { ...prev.form, [key]: value } }));
    const save = async () => {
        const { kind, row, form } = edit;
        const paths = {
            contract: row ? ['put', `/requests/directories/contract_types/${row.code}`] : ['post', '/requests/directories/contract_types'],
            step: row ? ['put', `/requests/directories/offboarding/${row.id}`] : ['post', '/requests/directories/offboarding'],
            reason: row ? ['put', `/requests/directories/reasons/${row.id}`] : ['post', '/requests/directories/reasons'],
        };
        const [method, path] = paths[kind];
        // «−2», «-2», «2», пусто — ноль; иное — ошибка у поля, не тихий ноль и не NaN на сервере.
        const offset = kind === 'step' ? parseOffset(form.offset_days) : 0;
        if (offset === null) {
            setFields({ offset_days: 'Целое число дней: −2, 0, 3' });
            setFormError('');
            return;
        }
        setSaving(true);
        setFormError('');
        try {
            const body = kind === 'step' ? { ...form, offset_days: offset } : form;
            const { data: payload } = await api[method](path, body);
            setData(payload);
            setEdit(null);
            toast('Справочник сохранён', 'success');
        } catch (requestError) {
            setFields(errorFields(requestError));
            setFormError(errorText(requestError, 'Не сохранилось'));
        } finally {
            setSaving(false);
        }
    };

    if (!data) return error ? <ErrorNote text={error} /> : <Loading text="Загружаем…" />;
    const contracts = data.contract_types || [];
    const contractShort = Object.fromEntries(contracts.map((item) => [item.code, item.short]));
    const departments = data.departments || [];

    return (
        <div className="max-w-3xl space-y-4">
            <IosSegmented value={section} onChange={setSection} options={SECTIONS} ariaLabel="Справочник" />
            {section === 'contracts' && (
                <div>
                    <GroupTitle right={<button type="button" className={ADD} onClick={() => open('contract', null, { code: '', short_name: '', name: '', is_active: true })}><Plus size={14} strokeWidth={2.4} /> Тип договора</button>}>
                        Типы договоров
                    </GroupTitle>
                    <Group>
                        {contracts.map((item) => (
                            <button key={item.code} type="button" className={`${ROW} ${item.is_active ? '' : 'opacity-60'}`}
                                    onClick={() => open('contract', item, { short_name: item.short, name: item.name, is_active: item.is_active })}>
                                <span className="w-14 shrink-0 text-[14px] font-semibold text-slate-900">{item.short}</span>
                                <span className="min-w-0 flex-1 truncate text-[14px] text-slate-700">{item.name}</span>
                                {!item.is_active && <StatusWord tone="slate">выключен</StatusWord>}
                                <ChevronRight size={16} className="shrink-0 text-slate-300" />
                            </button>
                        ))}
                    </Group>
                    <Footnote className="mt-1.5">Тип договора выбирают в должности и в заявке на найм; от него зависят шаги увольнения.</Footnote>
                </div>
            )}
            {section === 'dismissal' && (
                <>
                    <div>
                        <GroupTitle right={<button type="button" className={ADD} onClick={() => open('step', null, { title: '', executor: 'department', department_id: null, executor_label: '', offset_days: '0', contract_types: contracts.filter((c) => c.is_active).map((c) => c.code), required: true, is_active: true })}><Plus size={14} strokeWidth={2.4} /> Шаг</button>}>
                            Сроки увольнения
                        </GroupTitle>
                        <Group>
                            {(data.offboarding_steps || []).map((step) => (
                                <button key={step.id} type="button" className={`${ROW} ${step.is_active ? '' : 'opacity-60'}`}
                                        onClick={() => open('step', step, { title: step.title, executor: step.executor, department_id: step.department_id,
                                            executor_label: step.executor_label || '', offset_days: String(step.offset_days), contract_types: step.contract_types || [],
                                            required: step.required, is_active: step.is_active })}>
                                    <span className="min-w-0 flex-1">
                                        <span className="block truncate text-[14px] text-slate-900">{step.title}</span>
                                        <span className="block truncate text-[12.5px] text-slate-500">
                                            {[executorText(step), offsetText(step.offset_days), (step.contract_types || []).map((code) => contractShort[code] || code).join(', ')]
                                                .filter(Boolean).join(' · ')}
                                        </span>
                                    </span>
                                    {step.executor === 'department' && !step.department_id && <StatusWord tone="amber">отдел?</StatusWord>}
                                    {!step.is_active && <StatusWord tone="slate">выключен</StatusWord>}
                                    <ChevronRight size={16} className="shrink-0 text-slate-300" />
                                </button>
                            ))}
                        </Group>
                        <Footnote className="mt-1.5">Срок — относительно последнего рабочего дня. Значения из ТЗ предварительные: замените регламентными.</Footnote>
                    </div>
                    <div>
                        <GroupTitle right={<button type="button" className={ADD} onClick={() => open('reason', null, { name: '', initiator: 'employee', is_active: true })}><Plus size={14} strokeWidth={2.4} /> Причина</button>}>
                            Причины увольнения
                        </GroupTitle>
                        <Group>
                            {(data.dismissal_reasons || []).map((reason) => (
                                <button key={reason.id} type="button" className={`${ROW} ${reason.is_active ? '' : 'opacity-60'}`}
                                        onClick={() => open('reason', reason, { name: reason.name, initiator: reason.initiator, is_active: reason.is_active })}>
                                    <span className="min-w-0 flex-1 truncate text-[14px] text-slate-900">{reason.name}</span>
                                    <span className="shrink-0 text-[12.5px] text-slate-500">{(INITIATORS.find((item) => item.value === reason.initiator) || {}).label}</span>
                                    <ChevronRight size={16} className="shrink-0 text-slate-300" />
                                </button>
                            ))}
                        </Group>
                    </div>
                </>
            )}

            {edit?.kind === 'contract' && (
                <EditModal open title={edit.row ? edit.row.name : 'Новый тип договора'} saving={saving} error={formError} onClose={() => setEdit(null)} onSave={save}>
                    {!edit.row && (
                        <Field label="Код" error={fields.code || ''}>
                            <input className={`${FIELD} ${fields.code ? FIELD_INVALID : ''}`} value={edit.form.code} placeholder="Латиницей, можно пусто"
                                   onChange={(event) => set('code', event.target.value.toLowerCase())} />
                        </Field>
                    )}
                    <div className="grid gap-3" style={{ gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 2.4fr)' }}>
                        <Field label="Кратко" required error={fields.short_name || ''}>
                            <input className={FIELD} value={edit.form.short_name} placeholder="ДП" onChange={(event) => set('short_name', event.target.value)} />
                        </Field>
                        <Field label="Название" required error={fields.name || ''}>
                            <input className={FIELD} value={edit.form.name} placeholder="Договор подряда" onChange={(event) => set('name', event.target.value)} />
                        </Field>
                    </div>
                    <ActiveRow value={edit.form.is_active} onChange={(value) => set('is_active', value)} />
                </EditModal>
            )}
            {edit?.kind === 'step' && (
                <EditModal open title={edit.row ? 'Шаг увольнения' : 'Новый шаг увольнения'} saving={saving} error={formError} onClose={() => setEdit(null)} onSave={save}>
                    <Field label="Что сделать" required error={fields.title || ''}>
                        <input className={FIELD} value={edit.form.title} placeholder="Удаление доступов, приём оборудования" onChange={(event) => set('title', event.target.value)} />
                    </Field>
                    <Field label="Исполнитель">
                        <IosSegmented stretch value={edit.form.executor} onChange={(value) => set('executor', value)} ariaLabel="Исполнитель"
                                      options={EXECUTOR_KINDS.map((item) => ({ value: item.value, label: item.short }))} />
                    </Field>
                    {edit.form.executor === 'department' && (
                        <Field label="Отдел" error={fields.department_id || ''}>
                            <FormSelect value={edit.form.department_id ? String(edit.form.department_id) : ''} searchable placeholder={edit.form.executor_label || 'Выберите отдел'}
                                        onChange={(value) => set('department_id', value ? Number(value) : null)}
                                        options={departments.map((item) => ({ value: String(item.id), label: item.name }))} />
                        </Field>
                    )}
                    <Field label="Срок, дней от последнего рабочего дня" error={fields.offset_days || ''}>
                        {/* Обычная клавиатура: у цифровой на iPhone нет минуса, а «за два дня до» — это −2. */}
                        <input className={`${FIELD} ${fields.offset_days ? FIELD_INVALID : ''}`} inputMode="text" value={edit.form.offset_days}
                               placeholder="0 — в день, −2 — за два дня до"
                               onChange={(event) => { set('offset_days', event.target.value); if (fields.offset_days) setFields((prev) => ({ ...prev, offset_days: '' })); }} />
                    </Field>
                    <Field label="Для договоров" required error={fields.contract_types || ''}>
                        <div className="flex flex-wrap gap-2">
                            {contracts.filter((item) => item.is_active || (edit.form.contract_types || []).includes(item.code)).map((item) => {
                                const on = (edit.form.contract_types || []).includes(item.code);
                                return (
                                    <button key={item.code} type="button" aria-pressed={on}
                                            onClick={() => set('contract_types', on ? edit.form.contract_types.filter((code) => code !== item.code) : [...(edit.form.contract_types || []), item.code])}
                                            className={`h-9 rounded-xl px-3 text-[13px] font-semibold transition ${on ? 'bg-blue-50 text-blue-700 ring-1 ring-inset ring-blue-200' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'}`}>
                                        {item.short}
                                    </button>
                                );
                            })}
                        </div>
                    </Field>
                    <Group>
                        <label className="flex min-h-[44px] cursor-pointer items-center justify-between gap-4 px-4 py-2">
                            <span className="text-[14px] text-slate-900">Обязательный шаг</span>
                            <IosToggle checked={Boolean(edit.form.required)} onChange={() => set('required', !edit.form.required)} ariaLabel="Обязательный шаг" />
                        </label>
                    </Group>
                    <ActiveRow value={edit.form.is_active} onChange={(value) => set('is_active', value)} />
                </EditModal>
            )}
            {edit?.kind === 'reason' && (
                <EditModal open title={edit.row ? 'Причина увольнения' : 'Новая причина увольнения'} saving={saving} error={formError} onClose={() => setEdit(null)} onSave={save}>
                    <Field label="Причина" required error={fields.name || ''}>
                        <input className={FIELD} value={edit.form.name} placeholder="Переезд в другой город" onChange={(event) => set('name', event.target.value)} />
                    </Field>
                    <Field label="Инициатор" required error={fields.initiator || ''}>
                        <IosSegmented stretch value={edit.form.initiator} onChange={(value) => set('initiator', value)} ariaLabel="Инициатор" options={INITIATORS} />
                    </Field>
                    <ActiveRow value={edit.form.is_active} onChange={(value) => set('is_active', value)} />
                </EditModal>
            )}
        </div>
    );
}
