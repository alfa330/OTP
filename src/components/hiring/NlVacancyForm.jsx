import React, { useMemo, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { IosHint, IosModal, IosSegmented, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';
import {
    ErrorNote, FIELD, FIELD_INVALID, Field, FormDate, FormSelect, PersonSelect, SHEET_BODY, SheetTabs,
} from '../fixed_assets/fixedAssetsUi';
import { errorText, fieldErrors, hhOptions, vacancyBody, vacancyDraft } from './nonlinearMeta';

/*
 * Форма нелинейной вакансии: «Вакансия» — поля отчёта рекрутера, которые вносят руками (компания, город,
 * департамент, категория, тип, количество, руководитель, ответственный, даты и сроки, вакансия hh); «Описание» —
 * описание, портрет и требования (владелец 07.12.2026: «вакансии с описанием, портретом и требованиями»).
 * У «Замены» появляются заменяемый, причина и дата ухода — от неё считаются дни отсутствия сотрудника.
 * Чего не хватает, говорит сервер (fields): поле подсвечивается, форма встаёт на его вкладку.
 */

const TEXTAREA = `${FIELD} min-h-[120px] resize-y leading-snug`;
const ROW2 = { display: 'grid', gap: 12, gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))' };
const YES_NO = [{ value: 'yes', label: 'Да' }, { value: 'no', label: 'Нет' }];
const TEXT_TAB_FIELDS = ['description', 'portrait', 'requirements'];
const HH_HINT = 'Отклики закреплённой вакансии hh.kz приходят сюда, а не в общий пул «Откликов». Пришедшие раньше — '
    + 'только с вашего подтверждения: мост посчитает их со дня открытия вакансии, и на её странице появится «Перенести». '
    + 'Снять закрепление — вакансия hh перестанет отслеживаться.';
const PLAN_HINT = 'Сколько дней отведено на закрытие. «% выполнения сроков» в отчёте — плановые дни ÷ дни в работе, как '
    + 'в вашем файле.';

export default function NlVacancyForm({ open, vacancy = null, meta, people, today, onClose, onSaved, api, toast }) {
    const editing = Boolean(vacancy?.id);
    const [draft, setDraft] = useState(() => vacancyDraft(vacancy, meta, today));
    const [initial] = useState(() => JSON.stringify(draft));
    const [tab, setTab] = useState('main');
    const [fields, setFields] = useState({});
    const [error, setError] = useState('');
    const [busy, setBusy] = useState(false);
    const [confirmClose, setConfirmClose] = useState(false);
    const dirty = JSON.stringify(draft) !== initial;

    const set = (key, value) => setDraft((prev) => ({ ...prev, [key]: value }));
    const invalid = (key) => Boolean(fields[key]);
    const requestClose = () => {
        if (dirty && !confirmClose) { setConfirmClose(true); return; }
        onClose();
    };

    const departments = useMemo(() => (meta?.departments || []).map((d) => ({ value: String(d.id), label: d.name })), [meta]);
    const companies = useMemo(() => (meta?.companies || []).map((c) => ({ value: String(c.id), label: c.name })), [meta]);
    const categories = useMemo(() => (meta?.categories || []).map((c) => ({ value: c.code, label: c.label })), [meta]);
    const kinds = useMemo(() => (meta?.kinds || []).map((k) => ({ value: k.code, label: k.label })), [meta]);
    const reasons = useMemo(() => (meta?.leave_reasons || []).map((r) => ({ value: r.code, label: r.label })), [meta]);
    const hh = useMemo(() => [{ value: '', label: 'Не закреплять' }, ...hhOptions(meta?.hh_vacancies, vacancy?.id)],
        [meta, vacancy]);
    const working = useMemo(() => (people || []).filter((person) => !person.fired), [people]);
    const leavers = useMemo(() => (people || []).map((person) => ({
        ...person, department_name: person.fired ? `уволен${person.left_at ? ` ${String(person.left_at).split('-').reverse().join('.')}` : ''}` : person.department_name,
    })), [people]);

    const pickReplaced = (id) => {
        setDraft((prev) => {
            const person = (people || []).find((row) => row.id === id);
            // Уволенный с известной датой ухода — дата подставляется (её можно поправить).
            const leftAt = person?.fired && person.left_at && !prev.left_at ? String(person.left_at).slice(0, 10) : prev.left_at;
            return { ...prev, replaced_user_id: id || null, left_at: leftAt };
        });
    };

    const save = async () => {
        setBusy(true);
        setError('');
        try {
            const body = vacancyBody(draft);
            const { data } = editing ? await api.patch(`/nl/vacancies/${vacancy.id}`, body) : await api.post('/nl/vacancies', body);
            toast(editing ? 'Вакансия сохранена' : 'Вакансия заведена', 'success');
            onSaved(data);
        } catch (requestError) {
            const next = fieldErrors(requestError);
            setFields(next);
            const keys = Object.keys(next);
            if (keys.length) setTab(TEXT_TAB_FIELDS.includes(keys[0]) ? 'text' : 'main');
            setError(errorText(requestError, 'Вакансия не сохранилась'));
        } finally {
            setBusy(false);
        }
    };

    const footer = confirmClose ? (
        <div className="flex flex-wrap items-center justify-end gap-2">
            <button type="button" className={iosBtnSecondary} onClick={() => setConfirmClose(false)}>Продолжить</button>
            <button type="button" className={`${iosBtnPrimary} !bg-rose-600 hover:!bg-rose-700`} onClick={onClose}>Закрыть без сохранения</button>
        </div>
    ) : (
        <div className="flex flex-wrap items-center justify-end gap-2">
            <button type="button" className={iosBtnSecondary} onClick={requestClose} disabled={busy}>Отмена</button>
            <button type="button" className={iosBtnPrimary} onClick={save} disabled={busy}>
                {busy && <Loader2 size={15} className="animate-spin" />} {editing ? 'Сохранить' : 'Завести вакансию'}
            </button>
        </div>
    );
    const textDot = TEXT_TAB_FIELDS.some((key) => fields[key]);
    const tabs = [
        { value: 'main', label: 'Вакансия' },
        { value: 'text', label: textDot ? <span className="inline-flex items-center gap-1.5">Описание<span className="h-1.5 w-1.5 rounded-full bg-rose-500" /></span> : 'Описание' },
    ];

    return (
        <IosModal open={open} onClose={requestClose} maxWidth="max-w-2xl" footer={footer}
                  title={editing ? 'Изменить вакансию' : 'Новая вакансия'}
                  subtitle={editing ? vacancy.title : 'Нелинейная вакансия'}>
            <div className="space-y-4">
                {confirmClose && <ErrorNote text="Изменения не сохранены. Закрыть форму без сохранения?" />}
                <SheetTabs value={tab} onChange={setTab} options={tabs} ariaLabel="Раздел формы вакансии" />
                <ErrorNote text={error} />
                <div className={SHEET_BODY}>
                    {tab === 'main' ? (
                        <div key="main" className="space-y-3 motion-safe:animate-fade-in-soft">
                            <Field label="Наименование вакансии" required error={fields.title}>
                                <input className={`${FIELD} ${invalid('title') ? FIELD_INVALID : ''}`} value={draft.title} maxLength={200}
                                       placeholder="Senior / Lead специалист по информационной безопасности"
                                       onChange={(event) => set('title', event.target.value)} />
                            </Field>
                            <div style={ROW2}>
                                {companies.length > 0 && (
                                    <Field label="Компания" error={fields.company_id}>
                                        <FormSelect value={draft.company_id} options={companies} placeholder="Выберите компанию"
                                                    invalid={invalid('company_id')} onChange={(value) => set('company_id', value || '')} />
                                    </Field>
                                )}
                                <Field label="Город" error={fields.city}>
                                    <input className={`${FIELD} ${invalid('city') ? FIELD_INVALID : ''}`} value={draft.city} maxLength={120}
                                           placeholder="Алматы" onChange={(event) => set('city', event.target.value)} />
                                </Field>
                            </div>
                            <div style={ROW2}>
                                <Field label="Департамент" error={fields.department_id}>
                                    <FormSelect value={draft.department_id} options={departments} placeholder="Выберите" searchable
                                                invalid={invalid('department_id')} onChange={(value) => set('department_id', value || '')} />
                                </Field>
                                <Field label="Категория" error={fields.category}>
                                    <FormSelect value={draft.category} options={categories} placeholder="Выберите"
                                                invalid={invalid('category')} onChange={(value) => set('category', value || '')} />
                                </Field>
                            </div>
                            <div style={ROW2}>
                                <Field label="Тип вакансии" required error={fields.kind}>
                                    <IosSegmented stretch value={draft.kind} options={kinds} onChange={(value) => set('kind', value)}
                                                  ariaLabel="Тип вакансии" />
                                </Field>
                                <Field label="Кол-во вакансий" required error={fields.headcount}>
                                    <input className={`${FIELD} ${invalid('headcount') ? FIELD_INVALID : ''}`} inputMode="numeric"
                                           value={draft.headcount} onChange={(event) => set('headcount', event.target.value.replace(/[^\d]/g, ''))} />
                                </Field>
                            </div>
                            {draft.kind === 'replacement' && (
                                <div className="space-y-3 rounded-2xl bg-slate-50 p-3 ring-1 ring-slate-200/60">
                                    <div style={ROW2}>
                                        <Field label="Кого заменяем" error={fields.replaced_user_id}>
                                            <PersonSelect people={leavers} value={draft.replaced_user_id} onChange={pickReplaced}
                                                          placeholder="Сотрудник" invalid={invalid('replaced_user_id')} />
                                        </Field>
                                        {!draft.replaced_user_id && (
                                            <Field label="или ФИО словами" error={fields.replaced_name}>
                                                <input className={FIELD} value={draft.replaced_name} maxLength={200}
                                                       onChange={(event) => set('replaced_name', event.target.value)} />
                                            </Field>
                                        )}
                                    </div>
                                    <div style={ROW2}>
                                        <Field label="Причина ухода" error={fields.leave_reason}>
                                            <FormSelect value={draft.leave_reason} options={reasons} placeholder="Выберите"
                                                        invalid={invalid('leave_reason')} onChange={(value) => set('leave_reason', value || '')} />
                                        </Field>
                                        <Field label="Дата ухода" error={fields.left_at}>
                                            <FormDate value={draft.left_at} onChange={(value) => set('left_at', value || '')} allowEmpty
                                                      invalid={invalid('left_at')} placeholder="Когда ушёл" />
                                        </Field>
                                    </div>
                                    {draft.leave_reason && (
                                        <Field label={draft.leave_reason === 'other' ? 'Причина своими словами' : 'Уточнение'} error={fields.leave_note}>
                                            <input className={FIELD} value={draft.leave_note} maxLength={300}
                                                   onChange={(event) => set('leave_note', event.target.value)} />
                                        </Field>
                                    )}
                                </div>
                            )}
                            <div style={ROW2}>
                                <Field label="Линейный руководитель" error={fields.manager_id}>
                                    <PersonSelect people={working} value={draft.manager_id} onChange={(id) => set('manager_id', id)}
                                                  placeholder="Выберите" invalid={invalid('manager_id')} />
                                </Field>
                                <Field label="Ответственный за вакансию" error={fields.recruiter_id}>
                                    <PersonSelect people={meta?.recruiters || []} value={draft.recruiter_id}
                                                  onChange={(id) => set('recruiter_id', id)} placeholder="Выберите" invalid={invalid('recruiter_id')} />
                                </Field>
                            </div>
                            <div style={ROW2}>
                                <Field label="Дата открытия" required error={fields.opened_at}>
                                    <FormDate value={draft.opened_at} onChange={(value) => set('opened_at', value || '')} invalid={invalid('opened_at')} />
                                </Field>
                                <Field label={<span className="inline-flex items-center gap-1">Плановое кол-во дней <IosHint text={PLAN_HINT} label="Плановое кол-во дней" /></span>}
                                       required error={fields.plan_days}>
                                    <input className={`${FIELD} ${invalid('plan_days') ? FIELD_INVALID : ''}`} inputMode="numeric"
                                           value={draft.plan_days} onChange={(event) => set('plan_days', event.target.value.replace(/[^\d]/g, ''))} />
                                </Field>
                            </div>
                            <div style={ROW2}>
                                <Field label="Утверждена ген. директором">
                                    <IosSegmented stretch value={draft.ceo_approved} options={YES_NO}
                                                  onChange={(value) => set('ceo_approved', value === draft.ceo_approved ? '' : value)}
                                                  ariaLabel="Утверждена ген. директором" />
                                </Field>
                                <Field label="Испытательный срок, мес." error={fields.probation_months}>
                                    <input className={`${FIELD} ${invalid('probation_months') ? FIELD_INVALID : ''}`} inputMode="numeric"
                                           value={draft.probation_months}
                                           onChange={(event) => set('probation_months', event.target.value.replace(/[^\d]/g, ''))} />
                                </Field>
                            </div>
                            <Field label={<span className="inline-flex items-center gap-1">Вакансия на hh.kz <IosHint text={HH_HINT} label="Вакансия на hh.kz" /></span>}
                                   error={fields.hh_vacancy_id}>
                                <FormSelect value={draft.hh_vacancy_id} options={hh} searchable invalid={invalid('hh_vacancy_id')}
                                            placeholder={(meta?.hh_vacancies || []).length ? 'Не закреплять' : 'Мосту hh.kz вакансии не видны'}
                                            onChange={(value) => set('hh_vacancy_id', value || '')} />
                            </Field>
                            {!draft.hh_vacancy_id && (
                                <Field label="Ссылка на объявление" error={fields.posting_url}>
                                    <input className={`${FIELD} ${invalid('posting_url') ? FIELD_INVALID : ''}`} value={draft.posting_url}
                                           inputMode="url" placeholder="https://…" onChange={(event) => set('posting_url', event.target.value)} />
                                </Field>
                            )}
                        </div>
                    ) : (
                        <div key="text" className="space-y-3 motion-safe:animate-fade-in-soft">
                            <Field label="Описание" error={fields.description}>
                                <textarea className={TEXTAREA} value={draft.description} maxLength={8000}
                                          placeholder="Чем предстоит заниматься, условия, команда"
                                          onChange={(event) => set('description', event.target.value)} />
                            </Field>
                            <Field label="Портрет кандидата" error={fields.portrait}>
                                <textarea className={TEXTAREA} value={draft.portrait} maxLength={8000}
                                          placeholder="Каким видим человека: опыт, сильные стороны, мотивация"
                                          onChange={(event) => set('portrait', event.target.value)} />
                            </Field>
                            <Field label="Требования" error={fields.requirements}>
                                <textarea className={TEXTAREA} value={draft.requirements} maxLength={8000}
                                          placeholder="Обязательные знания, навыки, образование, стоп-факторы"
                                          onChange={(event) => set('requirements', event.target.value)} />
                            </Field>
                        </div>
                    )}
                </div>
            </div>
        </IosModal>
    );
}
