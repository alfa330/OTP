import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Ban, Check, Download, FileUp, Loader2, Paperclip, Pencil, Repeat, Send, TrendingUp, Undo2, UserCheck } from 'lucide-react';
import { IosModal, IosSegmented, iosBtnGhost, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';
import EmployeePicker from './EmployeePicker';
import useIsMobileShell from '../common/useIsMobileShell';
import { Loading } from '../hr_office/hrUi';
import { saveBlob } from '../fixed_assets/fixedAssetsMeta';
import {
    ErrorNote, FIELD, FIELD_INVALID, Field, Footnote, Group, GroupRow, GroupTitle, IconCircle, PersonRow, PersonSelect, SHEET_BODY,
    SheetTabs, StatusMark, StatusWord, Stepper,
} from '../fixed_assets/fixedAssetsUi';
import {
    CLOSURE_VARIANTS, MONTHLY_STATUS_LABELS, PORTRAIT_FIELDS, REASON_LABELS, SALARY_CHECK, SELECTION_FLAGS, STAFF_TYPE_LABELS, STATUS_TONE,
    WORK_FORMAT_LABELS, INTERVIEW_STAGES_LABEL, changedFieldsText, dateTimeText, dayText, errorFields, errorText, eventNote, fteText,
    hireOffsetText, money, monthName, rangeText, statusText, trackSteps,
} from './requestsMeta';

/*
 * Карточка заявки на найм. Сверху — должность, отдел, статус и путь по шагам; остальное по вкладкам:
 * «Заявка» (вакансия, условия, план найма), «Портрет и отбор», «Согласование» (кто и когда решал,
 * мониторинг ЗП) и «История» (журнал ТЗ 8.2). Что делать дальше, говорит главная кнопка внизу — пояснений
 * на экране нет. Кнопки — по списку действий с сервера (hr_process/access.py: allowed_actions): экран не
 * решает, кому что можно. Шаг с вводом (комментарий, причина, мониторинг) — второй уровень внутри окна.
 */

const DANGER_BTN = `${iosBtnGhost} !text-rose-600 hover:!bg-rose-50`;
const TEXTAREA = `${FIELD} min-h-[88px] resize-y leading-snug`;
const REASON_LOOK = { growth: [TrendingUp, 'blue'], replacement: [Repeat, 'violet'] };
const MODE_TITLES = {
    approve: 'Утвердить заявку', return: 'Вернуть на доработку', reject: 'Отклонить заявку', cancel: 'Отменить заявку',
    monitoring: 'Мониторинг ЗП', assign: 'Ответственный за мониторинг',
    internal: 'Закрыть FTE сотрудником', undo_internal: 'Отменить закрытие',
};
/* Кнопка-ссылка внутри строки группы («Сменить»): не спорит с главной кнопкой окна. */
const ROW_LINK = 'shrink-0 rounded-lg px-2 py-1 text-[13px] font-semibold text-blue-600 transition hover:bg-blue-50';
const yes = (value) => (value === true ? 'Да' : value === false ? 'Нет' : '');
const CONTRACT_SHORT = { of: 'ТД', gph: 'ГПХ', smz: 'СМЗ' };

export default function RequestSheet({ open, requestId, api, toast, meta, onClose, onChanged, onEdit }) {
    const narrow = useIsMobileShell();
    const [card, setCard] = useState(null);
    const [loadError, setLoadError] = useState('');
    const [tab, setTab] = useState('request');
    const [mode, setMode] = useState(null);
    const [comment, setComment] = useState('');
    const [monitoring, setMonitoring] = useState({ monitoring_min: '', monitoring_max: '', monitoring_comment: '' });
    const [responsible, setResponsible] = useState(null);
    const [internal, setInternal] = useState({ variant: 'internal', employee: null, comment: '' });
    const [undoing, setUndoing] = useState(null);
    const [file, setFile] = useState(null);
    const [fields, setFields] = useState({});
    const [busy, setBusy] = useState('');
    const [error, setError] = useState('');
    const fileInput = useRef(null);

    const load = useCallback(() => api.get(`/requests/${requestId}`)
        .then(({ data }) => { setCard(data); setLoadError(''); })
        .catch((requestError) => setLoadError(errorText(requestError, 'Заявка не открылась'))), [api, requestId]);
    useEffect(() => { load(); }, [load]);

    const back = () => { setMode(null); setError(''); setFields({}); };
    const startMode = (next) => { setMode(next); setComment(''); setError(''); setFields({}); };
    const contracts = useMemo(() => Object.fromEntries((meta?.contract_types || []).map((item) => [item.code, item.short])), [meta]);

    const act = async (key, request) => {
        setBusy(key);
        setError('');
        try {
            const { data } = await request();
            setCard(data);
            setMode(null);
            setFields({});
            onChanged?.();
            return data;
        } catch (requestError) {
            setFields(errorFields(requestError));
            setError(errorText(requestError, 'Не получилось'));
            return null;
        } finally {
            setBusy('');
        }
    };
    const submit = () => act('submit', () => api.post(`/requests/${requestId}/submit`)).then((data) => {
        if (data) toast('Заявка отправлена на согласование', 'success');
    });
    const DECISION_TOASTS = { approve: 'Решение принято', return: 'Заявка вернулась к заявителю', reject: 'Заявка отклонена' };
    const decide = (decision) => act(decision, () => api.post(`/requests/${requestId}/decision`, { decision, comment }))
        .then((data) => { if (data) toast(DECISION_TOASTS[decision] || 'Готово', 'success'); });
    const cancel = () => act('cancel', () => api.post(`/requests/${requestId}/cancel`, { reason: comment }))
        .then((data) => { if (data) toast('Заявка отменена', 'success'); });
    const attachMonitoring = () => act('monitoring', () => {
        const body = new FormData();
        body.append('payload', JSON.stringify(monitoring));
        if (file) body.append('file', file);
        return api.post(`/requests/${requestId}/monitoring`, body, { headers: { 'Content-Type': 'multipart/form-data' } });
    }).then((data) => { if (data) toast('Мониторинг приложен — заявка ушла согласующему', 'success'); });
    const startAssign = () => { startMode('assign'); setResponsible(card?.monitoring_hr_id || null); };
    const assign = () => act('assign', () => api.post(`/requests/${requestId}/monitoring/assign`, { user_id: responsible }))
        .then((data) => { if (data) toast('Ответственный назначен', 'success'); });
    /* ФТ-47: FTE закрыта внутренним ресурсом или бывшим сотрудником — вместо нового кандидата. */
    const startInternal = () => { startMode('internal'); setInternal({ variant: 'internal', employee: null, comment: '' }); };
    const closeInternal = () => act('internal', () => api.post(`/requests/${requestId}/internal`, {
        variant: internal.variant, employee_id: internal.employee?.id || null, comment: internal.comment,
    })).then((data) => {
        if (data) toast(data.status === 'closed' ? 'FTE закрыта — заявка выполнена' : 'FTE закрыта сотрудником', 'success');
    });
    const startUndo = (closure) => { startMode('undo_internal'); setUndoing(closure); };
    const undoInternal = () => act('undo_internal', () => api.post(`/requests/${requestId}/internal/${undoing.id}/cancel`, { reason: comment }))
        .then((data) => { if (data) toast('Закрытие отменено — штатная единица снова открыта', 'success'); });
    const download = async (item) => {
        try {
            saveBlob(await api.blob(`/requests/${requestId}/files/${item.id}`), item.file_name);
        } catch (requestError) {
            toast(errorText(requestError, 'Файл не скачался'), 'error');
        }
    };

    if (!card) {
        return (
            <IosModal open={open} onClose={onClose} title="Заявка на найм" maxWidth="max-w-2xl">
                {loadError ? <ErrorNote text={loadError} /> : <Loading text="Открываем заявку…" />}
            </IosModal>
        );
    }

    const actions = card.actions || [];
    const [Icon, tone] = REASON_LOOK[card.reason] || REASON_LOOK.growth;
    const problemCount = Object.keys(card.problems || {}).length;
    const spinner = (key) => (busy === key ? <Loader2 size={15} className="animate-spin" /> : null);

    let footer = null;
    if (mode === 'monitoring') {
        footer = (
            <div className="flex justify-end gap-2">
                <button type="button" className={iosBtnSecondary} onClick={back} disabled={Boolean(busy)}>Назад</button>
                <button type="button" className={iosBtnPrimary} onClick={attachMonitoring} disabled={Boolean(busy)}>
                    {spinner('monitoring') || <Send size={15} />} Отправить согласующему
                </button>
            </div>
        );
    } else if (mode === 'internal') {
        footer = (
            <div className="flex justify-end gap-2">
                <button type="button" className={iosBtnSecondary} onClick={back} disabled={Boolean(busy)}>Назад</button>
                <button type="button" className={iosBtnPrimary} onClick={closeInternal} disabled={Boolean(busy) || !internal.employee}>
                    {spinner('internal') || <UserCheck size={15} />} Закрыть FTE
                </button>
            </div>
        );
    } else if (mode === 'undo_internal') {
        footer = (
            <div className="flex justify-end gap-2">
                <button type="button" className={iosBtnSecondary} onClick={back} disabled={Boolean(busy)}>Назад</button>
                <button type="button" className={`${iosBtnPrimary} !bg-rose-600 hover:!bg-rose-700`} onClick={undoInternal} disabled={Boolean(busy)}>
                    {spinner('undo_internal')} Отменить закрытие
                </button>
            </div>
        );
    } else if (mode === 'assign') {
        footer = (
            <div className="flex justify-end gap-2">
                <button type="button" className={iosBtnSecondary} onClick={back} disabled={Boolean(busy)}>Назад</button>
                <button type="button" className={iosBtnPrimary} onClick={assign}
                        disabled={Boolean(busy) || !responsible || Number(responsible) === Number(card.monitoring_hr_id)}>
                    {spinner('assign')} Назначить
                </button>
            </div>
        );
    } else if (mode) {
        const danger = mode === 'reject' || mode === 'cancel';
        const run = mode === 'cancel' ? cancel : () => decide(mode);
        footer = (
            <div className="flex justify-end gap-2">
                <button type="button" className={iosBtnSecondary} onClick={back} disabled={Boolean(busy)}>Назад</button>
                <button type="button" className={`${iosBtnPrimary} ${danger ? '!bg-rose-600 hover:!bg-rose-700' : ''}`} onClick={run} disabled={Boolean(busy)}>
                    {spinner(mode)} {MODE_TITLES[mode].split(' ')[0]}
                </button>
            </div>
        );
    } else {
        const buttons = [];
        // У согласующего красная кнопка одна — «Отклонить»: «Отменить» рядом читалась бы как то же самое.
        if (actions.includes('cancel') && !actions.includes('approve')) {
            buttons.push(<button key="cancel" type="button" className={`${DANGER_BTN} mr-auto`} onClick={() => startMode('cancel')}><Ban size={15} /> Отменить</button>);
        }
        if (actions.includes('approve')) {
            buttons.push(<button key="reject" type="button" className={DANGER_BTN} onClick={() => startMode('reject')}>Отклонить</button>);
            buttons.push(<button key="return" type="button" className={iosBtnSecondary} onClick={() => startMode('return')}><Undo2 size={15} /> Вернуть</button>);
            buttons.push(<button key="approve" type="button" className={iosBtnPrimary} onClick={() => startMode('approve')}><Check size={15} /> Утвердить</button>);
        } else if (actions.includes('monitoring')) {
            buttons.push(<button key="monitoring" type="button" className={iosBtnPrimary} onClick={() => startMode('monitoring')}><Paperclip size={15} /> Приложить мониторинг</button>);
        } else if (actions.includes('submit')) {
            if (problemCount) {
                buttons.push(<button key="fill" type="button" className={iosBtnPrimary} onClick={() => onEdit(card, true)}><Pencil size={15} /> Заполнить заявку</button>);
            } else {
                buttons.push(<button key="edit" type="button" className={iosBtnSecondary} onClick={() => onEdit(card)}><Pencil size={15} /> Изменить</button>);
                buttons.push(<button key="submit" type="button" className={iosBtnPrimary} onClick={submit} disabled={Boolean(busy)}>{spinner('submit') || <Send size={15} />} На согласование</button>);
            }
        } else if (actions.includes('edit')) {
            buttons.push(<button key="edit" type="button" className={iosBtnPrimary} onClick={() => onEdit(card)}><Pencil size={15} /> Изменить</button>);
        }
        // ФТ-47: вместо нового кандидата — свой сотрудник или бывший; пока у заявки есть свободная штатная единица.
        if (actions.includes('close_internal')) {
            buttons.push(<button key="internal" type="button" className={iosBtnSecondary} onClick={startInternal}><UserCheck size={15} /> Закрыть сотрудником</button>);
        }
        footer = buttons.length ? <div className="flex flex-wrap items-center justify-end gap-2">{buttons}</div> : null;
    }

    const tabs = [
        { value: 'request', label: 'Заявка' },
        { value: 'portrait', label: 'Портрет' },
        { value: 'approval', label: 'Согласование' },
        { value: 'history', label: 'История' },
    ];
    const portrait = card.portrait || {};
    const selection = card.selection || {};
    const portraitRows = PORTRAIT_FIELDS.filter((field) => portrait[field.key]);
    const plan = card.plan;
    const meId = meta?.me?.id;
    const approverIsMe = Boolean(meId) && Number(card.current_approver_id) === Number(meId);
    /* У кого заявка сейчас: на мониторинге — у ответственного HR, на согласовании — у согласующего шага. */
    const onMonitoring = card.status === 'approval' && card.approval_step === 'monitoring';
    const holderName = onMonitoring ? card.monitoring_hr_name : card.current_approver_name;
    const holderIsMe = onMonitoring ? Boolean(meId) && Number(card.monitoring_hr_id) === Number(meId) : approverIsMe;
    /* На телефоне у нелинейной заявки семь шагов: подписи не помещаются — подписан только текущий шаг. */
    const steps = trackSteps(card.track || []).map((step) => (narrow && !['current', 'stopped'].includes(step.state)
        ? { ...step, code: `${step.code}-x`, label: '' } : step));

    return (
        <IosModal open={open} onClose={onClose} onBack={mode ? back : null} maxWidth="max-w-2xl" footer={footer} sizeKey={mode || 'card'}
                  title={mode ? MODE_TITLES[mode] : (card.vacancy_name || 'Заявка на найм')}
                  subtitle={mode ? `${card.vacancy_name || 'Заявка'} · № ${card.id}` : [card.department_name, `№ ${card.id}`].filter(Boolean).join(' · ')}>
            {mode ? (
                <div key={mode} className="space-y-3 motion-safe:animate-push-in">
                    <ErrorNote text={error} />
                    {mode === 'assign' && (
                        <>
                            <Field label="Ответственный HR" required error={fields.user_id || ''}>
                                <PersonSelect people={card.monitoring_people || []} value={responsible} onChange={setResponsible}
                                              invalid={Boolean(fields.user_id)} ariaLabel="Ответственный HR" />
                            </Field>
                            <Footnote>
                                {card.monitoring_due ? `Срок мониторинга — ${dayText(card.monitoring_due)}, он не меняется. ` : ''}
                                Новому ответственному придёт уведомление.
                            </Footnote>
                        </>
                    )}
                    {mode === 'internal' && (
                        <>
                            <IosSegmented stretch value={internal.variant} options={CLOSURE_VARIANTS} ariaLabel="Чем закрыта FTE"
                                          onChange={(value) => setInternal((prev) => ({ ...prev, variant: value, employee: null }))} />
                            <Field label="Сотрудник" required error={fields.employee_id || fields.variant || ''}>
                                <EmployeePicker api={api} requestId={card.id} variant={internal.variant} value={internal.employee} invalid={Boolean(fields.employee_id)}
                                                onChange={(person) => setInternal((prev) => ({ ...prev, employee: person }))} />
                            </Field>
                            <Field label="Комментарий">
                                <textarea className={TEXTAREA} value={internal.comment} placeholder="Например, перевод из другого отдела"
                                          onChange={(event) => setInternal((prev) => ({ ...prev, comment: event.target.value }))} />
                            </Field>
                            <Footnote>Свободная штатная единица заявки станет занятой этим сотрудником, закрытие засчитается в план найма.</Footnote>
                        </>
                    )}
                    {mode === 'undo_internal' && undoing && (
                        <Footnote>{[undoing.employee_name, undoing.variant_label?.toLowerCase(), dayText(undoing.created_at)].filter(Boolean).join(' · ')}. Штатная единица снова станет открытой.</Footnote>
                    )}
                    {['assign', 'internal'].includes(mode) ? null : mode === 'monitoring' ? (
                        <>
                            <div className="grid gap-3" style={{ gridTemplateColumns: 'repeat(2, minmax(0, 1fr))' }}>
                                <Field label="Рекомендовано от, ₸" required error={fields.monitoring_min || ''}>
                                    <input className={`${FIELD} ${fields.monitoring_min ? FIELD_INVALID : ''}`} inputMode="decimal" value={monitoring.monitoring_min}
                                           onChange={(event) => setMonitoring((prev) => ({ ...prev, monitoring_min: event.target.value }))} />
                                </Field>
                                <Field label="до, ₸" required error={fields.monitoring_max || ''}>
                                    <input className={`${FIELD} ${fields.monitoring_max ? FIELD_INVALID : ''}`} inputMode="decimal" value={monitoring.monitoring_max}
                                           onChange={(event) => setMonitoring((prev) => ({ ...prev, monitoring_max: event.target.value }))} />
                                </Field>
                            </div>
                            <Field label="Итоговый файл мониторинга" required error={fields.monitoring_file || ''}>
                                <input ref={fileInput} type="file" className="hidden" onChange={(event) => setFile(event.target.files?.[0] || null)} />
                                <button type="button" onClick={() => fileInput.current?.click()}
                                        className={`flex w-full items-center gap-3 rounded-xl bg-slate-100 px-3.5 py-2.5 text-left text-[14px] transition hover:bg-slate-200/70 ${fields.monitoring_file ? FIELD_INVALID : ''}`}>
                                    <FileUp size={17} className="shrink-0 text-slate-500" />
                                    <span className={`min-w-0 truncate ${file ? 'text-slate-900' : 'text-slate-400'}`}>{file ? file.name : 'Выбрать файл'}</span>
                                </button>
                            </Field>
                            <Field label="Комментарий HR">
                                <textarea className={TEXTAREA} value={monitoring.monitoring_comment}
                                          onChange={(event) => setMonitoring((prev) => ({ ...prev, monitoring_comment: event.target.value }))}
                                          placeholder="Выводы, источники, рекомендации" />
                            </Field>
                        </>
                    ) : (
                        <Field label={mode === 'cancel' ? 'Причина отмены' : mode === 'undo_internal' ? 'Почему отменяем' : 'Комментарий'}
                               required={mode !== 'approve'} error={fields.comment || fields.reason || ''}>
                            <textarea autoFocus className={`${TEXTAREA} ${fields.comment || fields.reason ? FIELD_INVALID : ''}`} value={comment}
                                      onChange={(event) => setComment(event.target.value)}
                                      placeholder={mode === 'approve' ? 'Можно без комментария' : ''} />
                        </Field>
                    )}
                </div>
            ) : (
                <div key="card" className="space-y-4 motion-safe:animate-pop-in">
                    <div className="flex items-center gap-3">
                        <IconCircle icon={Icon} tone={tone} size={40} soft />
                        <div className="min-w-0 flex-1">
                            <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                                <StatusWord tone={STATUS_TONE[card.status]}>{statusText(card)}</StatusWord>
                                {card.waiting && <StatusWord tone="blue">· ждёт вас</StatusWord>}
                            </div>
                            <div className="truncate text-[13px] text-slate-500">
                                {[REASON_LABELS[card.reason], card.fte_count ? `${fteText(card.fte_count)} FTE` : null,
                                    card.status === 'approval' && holderName && !holderIsMe
                                        ? `у ${holderName}` : null].filter(Boolean).join(' · ')}
                            </div>
                        </div>
                    </div>
                    <Stepper steps={steps} />
                    {card.status === 'draft' && card.returned_comment && (
                        <div className="rounded-xl bg-amber-50 px-3.5 py-2.5 text-[13px] leading-snug text-amber-800">
                            <span className="font-semibold">Вернули на доработку{card.returned_by_name ? ` · ${card.returned_by_name}` : ''}: </span>
                            {card.returned_comment}
                        </div>
                    )}
                    {card.status === 'draft' && problemCount > 0 && (
                        <Footnote>Перед отправкой осталось заполнить полей: {problemCount}.</Footnote>
                    )}
                    {card.status === 'cancelled' && card.cancel_reason && <ErrorNote text={card.cancel_reason} />}
                    <ErrorNote text={error} />
                    <SheetTabs value={tab} onChange={setTab} options={tabs} ariaLabel="Раздел карточки заявки" />
                    <div className={SHEET_BODY}>
                        {tab === 'request' && (
                            <div className="space-y-4">
                                <Group>
                                    <GroupRow label="Тип персонала">{STAFF_TYPE_LABELS[card.staff_type]}</GroupRow>
                                    <GroupRow label="Компания">{card.company_name}</GroupRow>
                                    <GroupRow label="Отдел">{card.department_name}</GroupRow>
                                    <GroupRow label="Подразделение">{card.subdivision}</GroupRow>
                                    <GroupRow label="Город">{card.city}</GroupRow>
                                    <GroupRow label="Количество FTE">{card.fte_count ? fteText(card.fte_count) : ''}</GroupRow>
                                    <GroupRow label="Желаемая дата выхода">{dayText(card.desired_start)}</GroupRow>
                                </Group>
                                <Group>
                                    <PersonRow label="Руководитель" name={card.manager_name} />
                                    <PersonRow label="Заявку завёл" name={card.created_by_name !== card.manager_name ? card.created_by_name : ''} />
                                    <GroupRow label="Наблюдатели" stacked>{(card.observers || []).map((person) => person.name).filter(Boolean).join(', ')}</GroupRow>
                                </Group>
                                <div>
                                    <GroupTitle>Условия работы</GroupTitle>
                                    <Group>
                                        <GroupRow label="Тип договора">{contracts[card.contract_type] || CONTRACT_SHORT[card.contract_type] || card.contract_type}</GroupRow>
                                        <GroupRow label="Оклад / ставка">{card.individual_conditions ? 'Индивидуальные условия' : money(card.salary)}</GroupRow>
                                        <GroupRow label="Диапазон ЗП">{rangeText(card.salary_min, card.salary_max)}</GroupRow>
                                        <GroupRow label="Переменная часть">{card.variable_part}</GroupRow>
                                        <GroupRow label="Мотивационная схема" stacked>{card.motivation}</GroupRow>
                                        <GroupRow label="График">{card.schedule}</GroupRow>
                                        <GroupRow label="Формат">{WORK_FORMAT_LABELS[card.work_format]}</GroupRow>
                                        <GroupRow label="Адрес работы" stacked>{card.work_address}</GroupRow>
                                        <GroupRow label="Испытательный срок">{card.probation ? `${card.probation_days || '—'} дн.` : yes(card.probation)}</GroupRow>
                                        <GroupRow label="Условия ИС" stacked>{card.probation_terms}</GroupRow>
                                        <GroupRow label="Льготы и компенсации" stacked>{card.benefits}</GroupRow>
                                    </Group>
                                </div>
                                {card.plan_date && (
                                    <div>
                                        <GroupTitle>План найма</GroupTitle>
                                        <Group>
                                            <GroupRow label="Срок закрытия">{`${dayText(card.plan_date)} · SLA ${card.sla_days} дн.`}</GroupRow>
                                            {plan && <GroupRow label="Месячная задача">{`${monthName(plan.month)} · ${MONTHLY_STATUS_LABELS[plan.status] || plan.status}`}</GroupRow>}
                                            {plan && <GroupRow label="Рекрутер">{plan.recruiter_name || 'Не назначен'}</GroupRow>}
                                            {plan && <GroupRow label="План / закрыто">{`${fteText(plan.plan_fte)} / ${fteText(plan.fact)} FTE`}</GroupRow>}
                                            <GroupRow label="Штатные единицы">{(card.fte || []).length ? `${card.fte.length} · ${card.fte.filter((f) => f.status === 'open').length} открыто` : ''}</GroupRow>
                                        </Group>
                                    </div>
                                )}
                                {(card.closures || []).length > 0 && (
                                    <div>
                                        <GroupTitle>Закрыто без нового кандидата</GroupTitle>
                                        <Group>
                                            {card.closures.map((closure) => (
                                                <div key={closure.id} className="flex items-center gap-3 px-4 py-2.5">
                                                    <div className={`min-w-0 flex-1 ${closure.cancelled_at ? 'opacity-60' : ''}`}>
                                                        <div className={`truncate text-[14px] text-slate-900 ${closure.cancelled_at ? 'line-through' : ''}`}>{closure.employee_name}</div>
                                                        <div className="truncate text-[12.5px] text-slate-500">
                                                            {[closure.variant_label, dayText(closure.created_at),
                                                                closure.cancelled_at ? `отменено: ${closure.cancel_reason || ''}` : closure.comment].filter(Boolean).join(' · ')}
                                                        </div>
                                                    </div>
                                                    {closure.undoable && (
                                                        <button type="button" className={ROW_LINK} onClick={() => startUndo(closure)}
                                                                aria-label={`Отменить закрытие: ${closure.employee_name || ''}`}>Отменить</button>
                                                    )}
                                                </div>
                                            ))}
                                        </Group>
                                    </div>
                                )}
                            </div>
                        )}

                        {tab === 'portrait' && (
                            <div className="space-y-4">
                                {portraitRows.length > 0 && <GroupTitle>Портрет кандидата</GroupTitle>}
                                {portraitRows.length > 0 ? (
                                    <Group>
                                        {portraitRows.map((field) => <GroupRow key={field.key} label={field.label} stacked>{portrait[field.key]}</GroupRow>)}
                                    </Group>
                                ) : <Footnote>Портрет не заполнен.</Footnote>}
                                <div>
                                    <GroupTitle>Процесс отбора</GroupTitle>
                                    <Group>
                                        <GroupRow label={INTERVIEW_STAGES_LABEL} stacked>{selection.interview_stages}</GroupRow>
                                        {SELECTION_FLAGS.map((flag) => {
                                            if (selection[flag.key] === undefined) return null;
                                            const detail = flag.detail && selection[flag.key] ? selection[flag.detail] : '';
                                            const value = selection[flag.key] ? (detail ? `Да · ${flag.number ? `${detail} дн.` : detail}` : 'Да') : 'Нет';
                                            return <GroupRow key={flag.key} label={flag.label} stacked={Boolean(detail && !flag.number)}>{value}</GroupRow>;
                                        })}
                                    </Group>
                                </div>
                                {/* ФТ-2: чек-лист приёма приходит из должности — что сделают отделы к выходу сотрудника. */}
                                {(card.hire_checklist || []).length > 0 && (
                                    <div>
                                        <GroupTitle>Чек-лист приёма · из должности</GroupTitle>
                                        <Group>
                                            {card.hire_checklist.map((item) => (
                                                <div key={`${item.text}-${item.department_id}-${item.offset_days}`} className="px-4 py-2.5">
                                                    <div className="text-[14px] text-slate-900">{item.text}</div>
                                                    <div className="text-[12.5px] text-slate-500">
                                                        {[item.department_name, hireOffsetText(item.offset_days), item.required ? null : 'необязательно'].filter(Boolean).join(' · ')}
                                                    </div>
                                                </div>
                                            ))}
                                        </Group>
                                    </div>
                                )}
                            </div>
                        )}

                        {tab === 'approval' && (
                            <div className="space-y-4">
                                {(card.steps || []).length ? (
                                    <Group>
                                        {card.steps.map((step) => {
                                            const current = card.status === 'approval' && card.approval_step === step.code;
                                            // Шаг согласующего: с какого дня ждёт; срок решения вышел — красным (ТЗ 6).
                                            const since = current && step.code !== 'monitoring' && card.approval_since;
                                            const late = since && card.approval_overdue;
                                            const stateTone = step.done ? 'green' : late ? 'rose' : current ? 'amber' : 'slate';
                                            const word = step.done ? 'Готово' : since ? `Ждёт с ${dayText(card.approval_since).slice(0, 5)}` : current ? 'Ждёт' : '';
                                            return (
                                                <div key={step.code} className="flex items-center gap-3 px-4 py-2.5">
                                                    <StatusMark tone={stateTone} />
                                                    <div className="min-w-0 flex-1">
                                                        <div className="text-[14px] text-slate-900">{step.label}</div>
                                                        <div className="truncate text-[12.5px] text-slate-500">{step.user_name || 'Не назначен'}</div>
                                                    </div>
                                                    <StatusWord tone={stateTone}>{word}</StatusWord>
                                                </div>
                                            );
                                        })}
                                    </Group>
                                ) : <Footnote>Эта заявка проходит без согласования.</Footnote>}
                                {(card.monitoring_done_at || card.staff_type === 'nonlinear') && (
                                    <div>
                                        <GroupTitle>Мониторинг ЗП</GroupTitle>
                                        <Group>
                                            {actions.includes('assign_monitoring') ? (
                                                <div className="flex min-h-[44px] items-center justify-between gap-3 px-4 py-2">
                                                    <span className="shrink-0 text-[14px] text-slate-500">Ответственный HR</span>
                                                    <span className="flex min-w-0 items-center gap-1">
                                                        <span className="truncate text-[14px] text-slate-900">{card.monitoring_hr_name || 'Не назначен'}</span>
                                                        <button type="button" className={ROW_LINK} onClick={startAssign}
                                                                aria-label="Сменить ответственного за мониторинг">Сменить</button>
                                                    </span>
                                                </div>
                                            ) : <GroupRow label="Ответственный HR">{card.monitoring_hr_name}</GroupRow>}
                                            <GroupRow label="Срок">{card.monitoring_done_at ? '' : dayText(card.monitoring_due)}</GroupRow>
                                            <GroupRow label="Рекомендованный диапазон">{rangeText(card.monitoring_min, card.monitoring_max)}</GroupRow>
                                            {card.salary_check && (
                                                <GroupRow label="Сверка">
                                                    <StatusWord tone={SALARY_CHECK[card.salary_check].tone}>{SALARY_CHECK[card.salary_check].text}</StatusWord>
                                                </GroupRow>
                                            )}
                                            <GroupRow label="Комментарий HR" stacked>{card.monitoring_comment}</GroupRow>
                                            {card.monitoring_file && (
                                                <button type="button" onClick={() => download(card.monitoring_file)}
                                                        className="flex w-full items-center gap-3 px-4 py-2.5 text-left transition hover:bg-slate-50">
                                                    <Download size={17} className="shrink-0 text-blue-600" />
                                                    <span className="min-w-0 flex-1 truncate text-[14px] text-blue-700">{card.monitoring_file.file_name}</span>
                                                </button>
                                            )}
                                        </Group>
                                    </div>
                                )}
                            </div>
                        )}

                        {tab === 'history' && (
                            <ol className="space-y-2.5">
                                {(card.events || []).slice().reverse().map((event) => (
                                    <li key={event.id} className="flex gap-3">
                                        <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full bg-slate-300" aria-hidden="true" />
                                        <div className="min-w-0 flex-1">
                                            <div className="text-[14px] text-slate-900">{event.label}</div>
                                            <div className="text-[12.5px] text-slate-500">
                                                {[dateTimeText(event.created_at), event.actor_name].filter(Boolean).join(' · ')}
                                            </div>
                                            {eventNote(event) && <div className="mt-0.5 text-[13px] text-slate-700">{eventNote(event)}</div>}
                                            {event.comment && <div className="mt-0.5 whitespace-pre-line text-[13px] text-slate-700">{event.comment}</div>}
                                            {changedFieldsText(event.payload) && (
                                                <div className="mt-0.5 text-[12.5px] text-slate-500">Изменено: {changedFieldsText(event.payload)}</div>
                                            )}
                                        </div>
                                    </li>
                                ))}
                            </ol>
                        )}
                    </div>
                </div>
            )}
        </IosModal>
    );
}
