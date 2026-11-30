import React, { useEffect, useMemo, useState } from 'react';
import { Loader2, Send } from 'lucide-react';
import { IosHint, IosModal, IosSegmented, IosToggle, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';
import {
    ErrorNote, FIELD, FIELD_INVALID, Field, Footnote, FormDate, FormSelect, Group, GroupTitle, PersonSelect, SHEET_BODY, SheetTabs,
} from '../fixed_assets/fixedAssetsUi';
import {
    EMPTY_FORM, FORM_TABS, INTERVIEW_STAGES_LABEL, REMOTE_CITY, SELECTION_FLAGS, STAFF_TYPES, STAFF_TYPE_LABELS, WORK_FORMATS,
    applyPosition, errorFields, errorText, formFromCard, moneyInput, portraitFields, positionsFor, requestBody, tabOfField,
    tabsWithProblems,
} from './requestsMeta';

/*
 * Форма заявки на найм (ТЗ 3.3): вкладками «Вакансия», «Условия», «Портрет», «Отбор» — экран не превращается
 * в простыню полей. Выбранная должность подставляет тип персонала, оклад, договор, ИС, портрет и этапы отбора
 * (ФТ-2): руководителю линейного найма остаётся указать город, количество и дату. Состав портрета и отбора
 * зависит от типа персонала (ФТ-38).
 *
 * Что не заполнено, говорит сервер при отправке (fields): поле подсвечивается, у вкладки — точка, форма сама
 * встаёт на первую вкладку с пропуском. Черновик сохраняется и неполным.
 */

const TEXTAREA = `${FIELD} min-h-[76px] resize-y leading-snug`;
const YES_NO = [{ value: 'yes', label: 'Да' }, { value: 'no', label: 'Нет' }];
const yesNo = (value) => (value === true ? 'yes' : value === false ? 'no' : '');
const ROW2 = { display: 'grid', gap: 12, gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))' };

export default function RequestForm({ open, card, showProblems = false, api, toast, meta, caps, people, onClose, onSaved }) {
    const editing = Boolean(card?.id);
    const cardProblems = editing ? card.problems || {} : {};
    const openWithProblems = Boolean(showProblems && Object.keys(cardProblems).length);
    const creatable = useMemo(() => (meta.departments || []).filter((d) => d.can_create || (editing && d.id === card.department_id)),
        [meta.departments, editing, card]);
    const [form, setForm] = useState(() => {
        if (editing) return formFromCard(card);
        const only = creatable.length === 1 ? creatable[0].id : null;
        return { ...EMPTY_FORM, department_id: only };
    });
    // «Заполнить заявку» в карточке: форма сразу подсвечивает пропуски и встаёт на первую вкладку с ними.
    const [tab, setTab] = useState(() => (openWithProblems ? tabOfField(Object.keys(cardProblems)[0]) : 'vacancy'));
    const [problems, setProblems] = useState(cardProblems);
    const [shownProblems, setShownProblems] = useState(openWithProblems);
    const [busy, setBusy] = useState('');
    const [error, setError] = useState('');
    // Закрыть форму с несохранёнными правками — только подтверждением: щелчок мимо окна стирал бы всю заявку.
    const [initial] = useState(() => JSON.stringify(form));
    const [confirmClose, setConfirmClose] = useState(false);
    const dirty = JSON.stringify(form) !== initial;
    const requestClose = () => {
        if (dirty && !confirmClose) {
            setConfirmClose(true);
            return;
        }
        onClose();
    };

    const set = (key, value) => setForm((prev) => ({ ...prev, [key]: value }));
    const setPortrait = (key, value) => setForm((prev) => ({ ...prev, portrait: { ...prev.portrait, [key]: value } }));
    const setSelection = (key, value) => setForm((prev) => ({ ...prev, selection: { ...prev.selection, [key]: value } }));

    const positions = useMemo(() => positionsFor(meta.positions || [], form.department_id), [meta.positions, form.department_id]);
    const department = (meta.departments || []).find((d) => d.id === Number(form.department_id));
    useEffect(() => {
        // Должность другого отдела после смены отдела не остаётся выбранной.
        if (form.vacancy_id && !positions.some((p) => p.id === Number(form.vacancy_id))) set('vacancy_id', null);
    }, [positions]); // eslint-disable-line react-hooks/exhaustive-deps

    /* Та же должность — ничего не меняется (ручные правки не стираются); другая — её поля заменяют прежние целиком. */
    const choosePosition = (value) => {
        if (Number(value || 0) === Number(form.vacancy_id || 0)) return;
        const position = (meta.positions || []).find((p) => p.id === Number(value));
        setForm((prev) => applyPosition({ ...prev, vacancy_id: value ? Number(value) : null }, position));
    };
    const chosenPosition = (meta.positions || []).find((p) => p.id === Number(form.vacancy_id)) || null;

    const invalid = (key) => shownProblems && Boolean(problems[key]);
    const fieldError = (key) => (shownProblems ? problems[key] || '' : '');
    const problemTabs = shownProblems ? tabsWithProblems(problems) : new Set();
    const tabs = FORM_TABS.map((item) => ({
        value: item.value,
        label: problemTabs.has(item.value)
            ? <span className="inline-flex items-center gap-1.5">{item.label}<span className="h-1.5 w-1.5 rounded-full bg-rose-500" aria-label="есть пропуски" /></span>
            : item.label,
    }));

    const save = async (submit) => {
        setBusy(submit ? 'submit' : 'save');
        setError('');
        try {
            const body = { ...requestBody(form), submit };
            const { data } = editing ? await api.put(`/requests/${card.id}`, body) : await api.post('/requests', body);
            toast(submit ? 'Заявка отправлена на согласование' : 'Черновик сохранён', 'success');
            onSaved(data);
        } catch (requestError) {
            const fields = errorFields(requestError);
            if (Object.keys(fields).length) {
                setProblems(fields);
                setShownProblems(true);
                setTab(tabOfField(Object.keys(fields)[0]));
            }
            setError(errorText(requestError, 'Заявка не сохранилась'));
        } finally {
            setBusy('');
        }
    };

    const staffType = form.staff_type;
    const footer = confirmClose ? (
        <div className="flex flex-wrap items-center justify-end gap-2">
            <button type="button" className={iosBtnSecondary} onClick={() => setConfirmClose(false)}>Продолжить</button>
            <button type="button" className={`${iosBtnPrimary} !bg-rose-600 hover:!bg-rose-700`} onClick={onClose}>Закрыть без сохранения</button>
        </div>
    ) : (
        <div className="flex flex-wrap items-center justify-end gap-2">
            <button type="button" className={iosBtnSecondary} onClick={() => save(false)} disabled={Boolean(busy)}>
                {busy === 'save' && <Loader2 size={15} className="animate-spin" />} {editing ? 'Сохранить' : 'Сохранить черновик'}
            </button>
            <button type="button" className={iosBtnPrimary} onClick={() => save(true)} disabled={Boolean(busy)}>
                {busy === 'submit' ? <Loader2 size={15} className="animate-spin" /> : <Send size={15} />} На согласование
            </button>
        </div>
    );

    return (
        <IosModal open={open} onClose={requestClose} maxWidth="max-w-2xl" footer={footer}
                  title={editing ? `Заявка № ${card.id}` : 'Новая заявка на найм'}
                  subtitle={editing ? 'Черновик' : 'Рост штата'}>
            <div className="space-y-4">
                {confirmClose && <ErrorNote text="Изменения не сохранены. Закрыть форму без сохранения?" />}
                <SheetTabs value={tab} onChange={setTab} options={tabs} ariaLabel="Раздел формы заявки" />
                <ErrorNote text={error} />
                <div className={SHEET_BODY}>
                    {tab === 'vacancy' && (
                        <div key="vacancy" className="space-y-3 motion-safe:animate-fade-in-soft">
                            <Field label="Отдел" required error={fieldError('department_id')}>
                                <FormSelect value={form.department_id ? String(form.department_id) : ''} invalid={invalid('department_id')}
                                            onChange={(value) => set('department_id', value ? Number(value) : null)} placeholder="Выберите отдел" searchable
                                            options={creatable.map((d) => ({ value: String(d.id), label: d.name }))} />
                            </Field>
                            <Field label="Должность" required error={fieldError('vacancy_id')}>
                                <FormSelect value={form.vacancy_id ? String(form.vacancy_id) : ''} invalid={invalid('vacancy_id')} onChange={choosePosition}
                                            placeholder={positions.length ? 'Выберите должность' : 'Должностей отдела нет — их заводит HR'} searchable
                                            options={positions.map((p) => ({ value: String(p.id), label: p.name, meta: p.staff_type === 'nonlinear' ? 'нелинейный' : '' }))} />
                            </Field>
                            {/* Тип персонала задаёт должность (от него SLA и мониторинг ЗП) — руководитель его не меняет. */}
                            {chosenPosition?.staff_type ? (
                                <Field label="Тип персонала">
                                    <div className="px-1 text-[14px] text-slate-900">{STAFF_TYPE_LABELS[chosenPosition.staff_type]}</div>
                                </Field>
                            ) : (
                                <Field label="Тип персонала" required error={fieldError('staff_type')}>
                                    <IosSegmented stretch value={staffType || ''} onChange={(value) => set('staff_type', value)} ariaLabel="Тип персонала"
                                                  options={STAFF_TYPES} />
                                </Field>
                            )}
                            <div style={ROW2}>
                                <Field label="Компания" required error={fieldError('company_id')}>
                                    <FormSelect value={form.company_id ? String(form.company_id) : ''} invalid={invalid('company_id')}
                                                onChange={(value) => set('company_id', value ? Number(value) : null)} placeholder="Выберите компанию"
                                                options={(meta.companies || []).map((c) => ({ value: String(c.id), label: c.name }))} />
                                </Field>
                                <Field label="Город" required error={fieldError('city')}>
                                    <div className="grid items-center gap-2" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
                                        <input className={`${FIELD} ${invalid('city') ? FIELD_INVALID : ''}`} value={form.city || ''}
                                               onChange={(event) => set('city', event.target.value)} placeholder="Алматы" />
                                        <button type="button" onClick={() => set('city', REMOTE_CITY)}
                                                className={`h-10 rounded-xl px-3 text-[13px] font-semibold transition ${form.city === REMOTE_CITY
                                                    ? 'bg-blue-50 text-blue-700 ring-1 ring-inset ring-blue-200' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'}`}>
                                            Удаленно
                                        </button>
                                    </div>
                                </Field>
                            </div>
                            <div style={ROW2}>
                                <Field label="Количество FTE" required error={fieldError('fte_count')}>
                                    <input className={`${FIELD} ${invalid('fte_count') ? FIELD_INVALID : ''}`} inputMode="numeric" value={form.fte_count ?? ''}
                                           onChange={(event) => set('fte_count', event.target.value.replace(/[^\d]/g, ''))} placeholder="1" />
                                </Field>
                                <Field label="Желаемая дата выхода" required error={fieldError('desired_start')}>
                                    <FormDate value={form.desired_start || ''} onChange={(value) => set('desired_start', value)} invalid={invalid('desired_start')}
                                              ariaLabel="Желаемая дата выхода" />
                                </Field>
                            </div>
                            <Field label="Подразделение">
                                <input className={FIELD} value={form.subdivision || ''} onChange={(event) => set('subdivision', event.target.value)}
                                       placeholder="Если у отдела есть детализация" />
                            </Field>
                            {caps.requests_manager ? (
                                <Field label="Руководитель" error={fieldError('manager_id')}>
                                    <PersonSelect people={people || []} value={form.manager_id}
                                                  onChange={(value) => set('manager_id', value)}
                                                  placeholder={department?.head_name ? `${department.head_name} — из оргструктуры` : 'Из оргструктуры'} />
                                </Field>
                            ) : (department?.head_name && (
                                <Footnote>Руководитель — {department.head_name}, из оргструктуры.</Footnote>
                            ))}
                            <Field label="Наблюдатели">
                                <FormSelect multiple value={(form.observer_ids || []).map(String)} searchable searchPlaceholder="Фамилия…"
                                            onChange={(values) => set('observer_ids', (values || []).map(Number))}
                                            placeholder={meta.hrd_id ? 'HRD добавится сам' : 'Кому присылать новости по заявке'}
                                            options={(people || []).map((person) => ({ value: String(person.id), label: person.name, meta: person.department_name || '' }))} />
                            </Field>
                        </div>
                    )}

                    {tab === 'conditions' && (
                        <div key="conditions" className="space-y-3 motion-safe:animate-fade-in-soft">
                            <Field label="Тип договора" required error={fieldError('contract_type')}>
                                <IosSegmented stretch value={form.contract_type || ''} onChange={(value) => set('contract_type', value)} ariaLabel="Тип договора"
                                              options={(meta.contract_types || []).map((item) => ({ value: item.code, label: item.short }))} />
                            </Field>
                            <Group>
                                <div className="flex min-h-[48px] items-center justify-between gap-4 px-4 py-2">
                                    <span className="flex min-w-0 items-center gap-1.5 text-[14px] text-slate-900">
                                        Индивидуальные условия
                                        <IosHint text="Размер ЗП в вакансии не указывается. Заявка дополнительно уходит на согласование учредителю — в любом отделе." />
                                    </span>
                                    <IosToggle checked={Boolean(form.individual_conditions)} onChange={() => set('individual_conditions', !form.individual_conditions)}
                                               ariaLabel="Индивидуальные условия" />
                                </div>
                            </Group>
                            <div style={ROW2}>
                                <Field label="Оклад / ставка, ₸" required={!form.individual_conditions} error={fieldError('salary')}>
                                    <input className={`${FIELD} ${invalid('salary') ? FIELD_INVALID : ''}`} inputMode="numeric" value={form.salary || ''}
                                           onChange={(event) => set('salary', moneyInput(event.target.value))} placeholder={form.individual_conditions ? 'Можно не указывать' : '300 000'} />
                                </Field>
                                <Field label="Диапазон ЗП, ₸" error={fieldError('salary_max')}>
                                    <div className="grid gap-2" style={{ gridTemplateColumns: 'repeat(2, minmax(0, 1fr))' }}>
                                        <input className={FIELD} inputMode="numeric" value={form.salary_min || ''} onChange={(event) => set('salary_min', moneyInput(event.target.value))} placeholder="от" />
                                        <input className={`${FIELD} ${invalid('salary_max') ? FIELD_INVALID : ''}`} inputMode="numeric" value={form.salary_max || ''}
                                               onChange={(event) => set('salary_max', moneyInput(event.target.value))} placeholder="до" />
                                    </div>
                                </Field>
                            </div>
                            <div style={ROW2}>
                                <Field label="Переменная часть">
                                    <input className={FIELD} value={form.variable_part || ''} onChange={(event) => set('variable_part', event.target.value)} placeholder="Бонус, процент" />
                                </Field>
                                <Field label="KPI / мотивационная схема">
                                    <input className={FIELD} value={form.motivation || ''} onChange={(event) => set('motivation', event.target.value)} placeholder="Ссылка или описание" />
                                </Field>
                            </div>
                            <Field label="График работы" required error={fieldError('schedule')}>
                                <input className={`${FIELD} ${invalid('schedule') ? FIELD_INVALID : ''}`} value={form.schedule || ''}
                                       onChange={(event) => set('schedule', event.target.value)} placeholder="5/2, 09:00–18:00" />
                            </Field>
                            <Field label="Формат работы" required error={fieldError('work_format')}>
                                <IosSegmented stretch value={form.work_format || ''} onChange={(value) => set('work_format', value)} ariaLabel="Формат работы"
                                              options={WORK_FORMATS} />
                            </Field>
                            {form.work_format === 'office' && (
                                <Field label="Адрес работы" required error={fieldError('work_address')}>
                                    <input className={`${FIELD} ${invalid('work_address') ? FIELD_INVALID : ''}`} value={form.work_address || ''}
                                           onChange={(event) => set('work_address', event.target.value)} placeholder="Город, улица, дом" />
                                </Field>
                            )}
                            <div style={ROW2}>
                                <Field label="Испытательный срок" required error={fieldError('probation')}>
                                    <IosSegmented stretch value={yesNo(form.probation)} onChange={(value) => set('probation', value === 'yes')} ariaLabel="Испытательный срок"
                                                  options={YES_NO} />
                                </Field>
                                {form.probation && (
                                    <Field label="Срок ИС, дней" required error={fieldError('probation_days')}>
                                        <input className={`${FIELD} ${invalid('probation_days') ? FIELD_INVALID : ''}`} inputMode="numeric" value={form.probation_days || ''}
                                               onChange={(event) => set('probation_days', event.target.value.replace(/[^\d]/g, ''))} placeholder="30" />
                                    </Field>
                                )}
                            </div>
                            {form.probation && (
                                <Field label="Условия на период ИС и после">
                                    <textarea className={TEXTAREA} value={form.probation_terms || ''} onChange={(event) => set('probation_terms', event.target.value)}
                                              placeholder="Если отличаются от постоянных" />
                                </Field>
                            )}
                            <Field label="Льготы и компенсации">
                                <textarea className={TEXTAREA} value={form.benefits || ''} onChange={(event) => set('benefits', event.target.value)}
                                          placeholder="Связь, транспорт, питание" />
                            </Field>
                        </div>
                    )}

                    {tab === 'portrait' && (
                        <div key="portrait" className="space-y-3 motion-safe:animate-fade-in-soft">
                            {!staffType && <Footnote>Состав портрета зависит от типа персонала — выберите его на вкладке «Вакансия».</Footnote>}
                            {staffType === 'linear' && invalid('portrait') && <ErrorNote text={problems.portrait} />}
                            {portraitFields(staffType).map((field) => (
                                <Field key={field.key} label={field.label} required={field.required.includes(staffType)}
                                       error={fieldError(`portrait.${field.key}`)}>
                                    <textarea className={`${TEXTAREA} ${invalid(`portrait.${field.key}`) ? FIELD_INVALID : ''}`}
                                              value={form.portrait?.[field.key] || ''} onChange={(event) => setPortrait(field.key, event.target.value)} />
                                </Field>
                            ))}
                        </div>
                    )}

                    {tab === 'selection' && (
                        <div key="selection" className="space-y-3 motion-safe:animate-fade-in-soft">
                            {staffType && (
                                <Field label={INTERVIEW_STAGES_LABEL} required={staffType === 'nonlinear'} error={fieldError('selection.interview_stages')}>
                                    <textarea className={`${TEXTAREA} ${invalid('selection.interview_stages') ? FIELD_INVALID : ''}`}
                                              value={form.selection?.interview_stages || ''} onChange={(event) => setSelection('interview_stages', event.target.value)}
                                              placeholder="2 этапа: техническое и с руководителем; ЛПР — руководитель отдела" />
                                </Field>
                            )}
                            <GroupTitle>Этапы отбора</GroupTitle>
                            <Group>
                                {SELECTION_FLAGS.map((flag) => {
                                    const on = Boolean(form.selection?.[flag.key]);
                                    const detailKey = flag.detail ? `selection.${flag.detail}` : '';
                                    return (
                                        <div key={flag.key} className="px-4 py-2">
                                            <label className="flex min-h-[36px] cursor-pointer items-center justify-between gap-4">
                                                <span className="text-[14px] text-slate-900">{flag.label}</span>
                                                <IosToggle checked={on} onChange={() => setSelection(flag.key, !on)} ariaLabel={flag.label} />
                                            </label>
                                            {on && flag.detail && (
                                                <div className="mt-1.5 pb-1">
                                                    <Field label={flag.detailLabel} required={flag.key !== 'tech_interview'} error={fieldError(detailKey)}>
                                                        <input className={`${FIELD} ${invalid(detailKey) ? FIELD_INVALID : ''}`}
                                                               inputMode={flag.number ? 'numeric' : undefined}
                                                               value={form.selection?.[flag.detail] ?? ''}
                                                               onChange={(event) => setSelection(flag.detail, flag.number
                                                                   ? event.target.value.replace(/[^\d]/g, '') : event.target.value)} />
                                                    </Field>
                                                </div>
                                            )}
                                        </div>
                                    );
                                })}
                            </Group>
                        </div>
                    )}
                </div>
            </div>
        </IosModal>
    );
}
