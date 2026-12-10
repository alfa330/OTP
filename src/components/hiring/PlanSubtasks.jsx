import React, { useState } from 'react';
import { CheckCircle2, Circle, Loader2, Plus, X } from 'lucide-react';
import { IosSegmented, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';
import { ErrorNote, FIELD, FIELD_INVALID, Field, Footnote, FormDate, Group, GroupTitle, PersonSelect } from '../fixed_assets/fixedAssetsUi';
import { SUBTASK_KINDS, errorFields, errorText, subtaskMeta } from './requestsMeta';

/*
 * Подзадачи месячной задачи на найм (ТЗ 3.4, ФТ-8: «рекрутер создаёт подзадачи — поиск, собеседования, оффер»).
 * Заводят и правят рекрутер задачи и HR (plan.can_manage_subtasks), отмечает выполненной ещё и исполнитель
 * (item.can_toggle) — права говорит сервер. Просроченная — красным: о ней исполнителю приходит колокол и Telegram.
 * Форма — тут же, под заголовком, без второго окна: у задачи и так подвал с переходами статуса.
 */

const ROW_LINK = 'inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[13px] font-semibold text-blue-600 transition hover:bg-blue-50';
const todayIso = () => {
    const now = new Date();
    const pad = (value) => String(value).padStart(2, '0');
    return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
};

const SubtaskForm = ({ initial, people, adding, busy, saving, error, fields, onCancel, onSubmit }) => {
    const [form, setForm] = useState(initial);
    const pickKind = (kind) => {
        const item = SUBTASK_KINDS.find((entry) => entry.value === kind);
        // Название по виду меняется само, пока его не правили руками.
        const auto = SUBTASK_KINDS.some((entry) => entry.label === form.title) || !form.title;
        setForm((prev) => ({ ...prev, kind, title: auto && kind !== 'other' ? item.label : (kind === 'other' && auto ? '' : prev.title) }));
    };
    return (
        <div className="space-y-3 rounded-2xl bg-slate-50 p-3 ring-1 ring-slate-200/70">
            <ErrorNote text={error} />
            {adding && (
                <IosSegmented stretch value={form.kind} onChange={pickKind} ariaLabel="Вид подзадачи"
                              options={SUBTASK_KINDS.map((item) => ({ value: item.value, label: item.short }))} />
            )}
            <Field label="Что сделать" required error={fields.title || ''}>
                <input className={`${FIELD} ${fields.title ? FIELD_INVALID : ''}`} value={form.title} autoFocus={form.kind === 'other'}
                       onChange={(event) => setForm((prev) => ({ ...prev, title: event.target.value }))} placeholder="Например, разместить вакансию на hh" />
            </Field>
            <div className="grid gap-3" style={{ gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))' }}>
                <Field label="Срок" error={fields.due_date || ''}>
                    <FormDate value={form.due_date || ''} min={todayIso()} allowEmpty invalid={Boolean(fields.due_date)} ariaLabel="Срок подзадачи"
                              onChange={(value) => setForm((prev) => ({ ...prev, due_date: value }))} />
                </Field>
                <Field label="Исполнитель" error={fields.assignee_id || ''}>
                    <PersonSelect people={people} value={form.assignee_id} invalid={Boolean(fields.assignee_id)} ariaLabel="Исполнитель подзадачи"
                                  onChange={(value) => setForm((prev) => ({ ...prev, assignee_id: value }))} />
                </Field>
            </div>
            <div className="flex justify-end gap-2">
                <button type="button" className={iosBtnSecondary} onClick={onCancel} disabled={busy}>Отмена</button>
                <button type="button" className={iosBtnPrimary} onClick={() => onSubmit(form)} disabled={busy}>
                    {saving && <Loader2 size={15} className="animate-spin" />} {adding ? 'Добавить' : 'Сохранить'}
                </button>
            </div>
        </div>
    );
};

export default function PlanSubtasks({ plan, api, toast, onPlan }) {
    const [editing, setEditing] = useState(null);       // 'new' | id подзадачи
    const [busy, setBusy] = useState('');
    const [error, setError] = useState('');
    const [fields, setFields] = useState({});
    const [confirmCancel, setConfirmCancel] = useState(null);
    const items = plan.subtasks || [];
    const manage = Boolean(plan.can_manage_subtasks);
    const people = plan.subtask_people || [];

    /* Форма закрывается и показывает ошибки только своего запроса ('form'): отметка или отмена соседней строки не
       сбрасывает набранное в открытой форме, а их ошибки — тостом. */
    const run = async (key, request, done) => {
        const own = key === 'form';
        setBusy(key);
        if (own) setError('');
        try {
            const { data } = await request();
            onPlan(data);
            if (own) {
                setEditing(null);
                setFields({});
            }
            setConfirmCancel(null);
            if (done) toast(done, 'success');
        } catch (requestError) {
            if (own) {
                setFields(errorFields(requestError));
                setError(errorText(requestError, 'Не сохранилось'));
            } else {
                toast(errorText(requestError, 'Не сохранилось'), 'error');
            }
        } finally {
            setBusy('');
        }
    };
    const add = (form) => run('form', () => api.post(`/plans/${plan.id}/subtasks`, {
        kind: form.kind, title: form.title, due_date: form.due_date || null, assignee_id: form.assignee_id || null,
    }), 'Подзадача добавлена');
    const save = (item, form) => run('form', () => api.patch(`/plans/${plan.id}/subtasks/${item.id}`, {
        title: form.title, due_date: form.due_date || null, assignee_id: form.assignee_id,
    }), 'Подзадача сохранена');
    const toggle = (item) => run(`toggle-${item.id}`, () => api.patch(`/plans/${plan.id}/subtasks/${item.id}`, {
        status: item.status === 'done' ? 'open' : 'done',
    }));
    /* Отмена — вторым нажатием: отменённая подзадача назад не открывается. */
    const cancel = (item) => {
        if (confirmCancel !== item.id) { setConfirmCancel(item.id); return; }
        run(`cancel-${item.id}`, () => api.patch(`/plans/${plan.id}/subtasks/${item.id}`, { status: 'cancelled' }), 'Подзадача отменена');
    };
    const startAdd = () => { setEditing('new'); setError(''); setFields({}); };
    const close = () => { setEditing(null); setError(''); setFields({}); };

    if (!items.length && !manage) return null;
    const newForm = { kind: 'search', title: SUBTASK_KINDS[0].label, due_date: plan.planned_date && plan.planned_date >= todayIso() ? plan.planned_date : '',
        assignee_id: plan.recruiter_id || null };
    return (
        <div>
            <GroupTitle right={manage && editing === null ? (
                <button type="button" className={ROW_LINK} onClick={startAdd}><Plus size={14} strokeWidth={2.4} /> Подзадача</button>
            ) : null}>Подзадачи</GroupTitle>
            <div className="space-y-2">
                {editing === 'new' && (
                    <SubtaskForm initial={newForm} people={people} adding busy={Boolean(busy)} saving={busy === 'form'} error={error} fields={fields}
                                 onCancel={close} onSubmit={add} />
                )}
                {items.length > 0 && (
                    <Group>
                        {items.map((item) => (editing === item.id ? (
                            <div key={item.id} className="p-2">
                                <SubtaskForm initial={{ kind: item.kind, title: item.title, due_date: item.due_date || '', assignee_id: item.assignee_id }}
                                             people={people} busy={Boolean(busy)} saving={busy === 'form'} error={error} fields={fields} onCancel={close}
                                             onSubmit={(form) => save(item, form)} />
                            </div>
                        ) : (
                            <div key={item.id} className="flex items-center gap-3 px-4 py-2.5">
                                <button type="button" disabled={!item.can_toggle || Boolean(busy)} onClick={() => toggle(item)}
                                        aria-label={item.status === 'done' ? 'Вернуть в работу' : 'Отметить выполненной'}
                                        className="shrink-0 rounded-full text-slate-300 transition enabled:hover:text-blue-600 disabled:cursor-default">
                                    {busy === `toggle-${item.id}` ? <Loader2 size={20} className="animate-spin text-slate-400" />
                                        : item.status === 'done' ? <CheckCircle2 size={20} className="text-emerald-500" /> : <Circle size={20} />}
                                </button>
                                <button type="button" disabled={!manage || item.status !== 'open'} onClick={() => { setEditing(item.id); setError(''); setFields({}); }}
                                        className="min-w-0 flex-1 text-left disabled:cursor-default">
                                    <div className={`truncate text-[14px] ${item.status === 'open' ? 'text-slate-900' : 'text-slate-400 line-through'}`}>{item.title}</div>
                                    <div className={`truncate text-[12.5px] ${item.overdue ? 'font-medium text-rose-600' : 'text-slate-500'}`}>
                                        {subtaskMeta(item)}{item.overdue ? ' · просрочена' : ''}
                                    </div>
                                </button>
                                {manage && item.status === 'open' && (confirmCancel === item.id ? (
                                    <button type="button" className="shrink-0 rounded-lg px-2 py-1 text-[13px] font-semibold text-rose-600 transition hover:bg-rose-50"
                                            onClick={() => cancel(item)} onBlur={() => setConfirmCancel(null)}>Отменить?</button>
                                ) : (
                                    <button type="button" aria-label="Отменить подзадачу" onClick={() => cancel(item)}
                                            className="shrink-0 rounded-full p-1 text-slate-300 transition hover:bg-slate-100 hover:text-slate-500"><X size={16} /></button>
                                ))}
                            </div>
                        )))}
                    </Group>
                )}
                {!items.length && editing === null && (
                    <Footnote>Разбейте задачу на шаги со сроками: поиск, собеседования, оффер. Просроченный шаг напомнит исполнителю.</Footnote>
                )}
            </div>
        </div>
    );
}
