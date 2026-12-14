import React, { useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import { Loader2, Plus, Trash2 } from 'lucide-react';
import {
    iosBtnGhost, iosBtnPrimary, iosBtnSecondary, iosCard, iosGroupLabel, iosInput, IosHint, IosModal, IosToggle,
} from '../../ui/ios';
import CustomSelect from '../../ui/CustomSelect';
import { IosTimePicker } from '../../ui/TimePicker';
import { fmtDateTime } from './ntRules';

/* Настройки разбора нецелевых (БФТ, раздел 9: «нормативы SLA, справочники, получатели меняются
 * без участия разработки»). Окно одно: второй экран — журнал запусков (НФТ: время, сколько
 * заявок, ошибки по шагам). Менять — глава маркетинга и администраторы; остальные видят, как
 * настроено, без полей ввода.
 */

const STEP_LABELS = { collect: 'Выгрузка из Syntony', analyze: 'Разбор' };
const STATUS_LABELS = { ok: 'готово', partial: 'частично', error: 'ошибка', running: 'идёт' };

function Row({ label, hint, children }) {
    return (
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1.5 py-2.5">
            <span className="flex items-center gap-1.5 text-[13.5px] text-slate-800">
                {label}{hint && <IosHint text={hint} label={label} />}
            </span>
            <div className="flex items-center gap-2">{children}</div>
        </div>
    );
}

function Group({ title, hint, children }) {
    return (
        <section className="space-y-1.5">
            <div className="flex items-center gap-1.5 px-1">
                <span className={iosGroupLabel}>{title}</span>
                {hint && <IosHint text={hint} label={title} />}
            </div>
            <div className={`${iosCard} divide-y divide-slate-100 px-4 py-1`}>{children}</div>
        </section>
    );
}

/* Без права менять настройки значение показывается текстом, как в «Настройках» iOS: выключенное
   поле ввода выглядело бы так же, как рабочее, и звало бы нажать. */
function ReadValue({ children }) {
    return <span className="text-[13.5px] tabular-nums text-slate-700">{children}</span>;
}

function TimeField({ value, disabled, ariaLabel, onChange }) {
    if (disabled) return <ReadValue>{value || '—'}</ReadValue>;
    return <IosTimePicker value={value} allowEmpty={false} ariaLabel={ariaLabel} onChange={onChange} />;
}

function NumberField({ value, onChange, min, max, suffix, disabled, label }) {
    if (disabled) return <ReadValue>{value ?? '—'}{suffix ? ` ${suffix}` : ''}</ReadValue>;
    return (
        <span className="inline-flex items-center gap-1.5">
            <input type="number" inputMode="numeric" value={value ?? ''} min={min} max={max} disabled={disabled}
                   aria-label={label}
                   onChange={(e) => onChange(e.target.value === '' ? '' : Number(e.target.value))}
                   className={`${iosInput} w-20 py-1.5 text-right tabular-nums`} />
            {suffix && <span className="text-[12.5px] text-slate-500">{suffix}</span>}
        </span>
    );
}

function RunsLog({ apiBaseUrl, headers }) {
    const [items, setItems] = useState(null);
    const [error, setError] = useState(null);
    useEffect(() => {
        axios.get(`${apiBaseUrl}/api/ai-qa/nontarget/runs`, { headers: headers() })
            .then((r) => setItems(r.data?.items || []))
            .catch((e) => setError(e?.response?.data?.error || 'Не удалось загрузить журнал'));
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);
    if (error) return <p className="px-1 text-[13px] text-rose-600">{error}</p>;
    if (!items) return <div className="flex justify-center py-10"><Loader2 size={20} className="animate-spin text-blue-500" /></div>;
    if (!items.length) return <p className="px-1 py-6 text-center text-[13px] text-slate-500">Запусков ещё не было</p>;
    return (
        <ol className={`${iosCard} divide-y divide-slate-100`}>
            {items.map((run) => {
                const counts = run.counts || {};
                const facts = run.step === 'collect'
                    ? [counts.in_scope != null && `нецелевых ${counts.in_scope}`, counts.new != null && `новых ${counts.new}`,
                        counts.closed_total != null && `закрыто за день ${counts.closed_total}`,
                        counts.not_human && `закрыл не менеджер ${counts.not_human}`]
                    : [counts.leads != null && `заявок ${counts.leads}`, counts.done != null && `разобрано ${counts.done}`,
                        counts.waiting ? `ждут запись ${counts.waiting}` : null, counts.failed ? `ошибок ${counts.failed}` : null,
                        counts.merged ? `дублей номера ${counts.merged}` : null];
                return (
                    <li key={run.id} className="px-4 py-2.5">
                        <div className="flex items-baseline justify-between gap-2 text-[13px]">
                            <span className="font-medium text-slate-800">{STEP_LABELS[run.step] || run.step} · {run.day ? run.day.split('-').reverse().slice(0, 2).join('.') : ''}</span>
                            <span className={`text-[12px] ${run.status === 'error' ? 'text-rose-600' : run.status === 'partial' ? 'text-amber-600' : 'text-slate-400'}`}>
                                {STATUS_LABELS[run.status] || run.status} · {fmtDateTime(run.started_at)}
                            </span>
                        </div>
                        <p className="mt-0.5 text-[12px] text-slate-500">{facts.filter(Boolean).join(' · ') || '—'}</p>
                        {(run.errors || []).slice(0, 3).map((item, index) => (
                            <p key={index} className="mt-0.5 truncate text-[12px] text-rose-600" title={item.error}>{item.error}</p>
                        ))}
                    </li>
                );
            })}
        </ol>
    );
}

export default function NtSettings({ open, onClose, apiBaseUrl, headers, showToast, currentUser, onSaved }) {
    const [data, setData] = useState(null);
    const [draft, setDraft] = useState(null);
    const [error, setError] = useState(null);
    const [saving, setSaving] = useState(false);
    const [screen, setScreen] = useState('main');
    const [newReason, setNewReason] = useState({ name: '', group: 'Нецелевой', hint: '' });

    useEffect(() => {
        if (!open) return;
        setScreen('main');
        setError(null);
        axios.get(`${apiBaseUrl}/api/ai-qa/nontarget/settings`, { headers: headers() })
            .then((r) => { setData(r.data); setDraft(r.data.settings); })
            .catch((e) => setError(e?.response?.data?.error || 'Не удалось загрузить настройки'));
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [open]);

    const canManage = Boolean(data?.rights?.manage);
    const set = (path, value) => setDraft((current) => {
        const next = { ...current };
        if (path.length === 1) next[path[0]] = value;
        else next[path[0]] = { ...current[path[0]], [path[1]]: value };
        return next;
    });
    const otherReasons = useMemo(() => (draft?.reasons || [])
        .filter((item) => !item.name.startsWith('Нецелевой:')), [draft]);
    const chatOptions = (data?.chats || []).map((chat) => ({ value: String(chat.chat_id), label: chat.title }));
    const chatId = draft?.notify?.chat_id ? String(draft.notify.chat_id) : '';
    if (chatId && !chatOptions.some((item) => item.value === chatId)) {
        chatOptions.unshift({ value: chatId, label: draft.notify.chat_title || `Чат ${chatId}`, muted: true });
    }

    const save = () => {
        if (!canManage || !draft) return;
        setSaving(true);
        axios.put(`${apiBaseUrl}/api/ai-qa/nontarget/settings`, draft, { headers: headers() })
            .then((r) => {
                setData(r.data); setDraft(r.data.settings);
                showToast?.('Настройки сохранены', 'success');
                onSaved?.(r.data.settings);
                onClose();
            })
            .catch((e) => showToast?.(e?.response?.data?.error || 'Не удалось сохранить настройки', 'error'))
            .finally(() => setSaving(false));
    };

    const toggleExtra = (name) => set(['extra_reasons'], (draft.extra_reasons || []).includes(name)
        ? draft.extra_reasons.filter((item) => item !== name) : [...(draft.extra_reasons || []), name]);
    const addReason = () => {
        const name = newReason.name.trim();
        if (!name) return;
        if ((draft.reasons || []).some((item) => item.name.toLowerCase() === name.toLowerCase())) {
            showToast?.('Такая причина уже есть', 'error');
            return;
        }
        set(['reasons'], [...(draft.reasons || []), { ...newReason, name, hint: newReason.hint.trim() }]);
        setNewReason({ name: '', group: newReason.group, hint: '' });
    };

    const footer = screen === 'main' && canManage ? (
        <div className="flex justify-end gap-2">
            <button type="button" onClick={onClose} className={iosBtnSecondary}>Отмена</button>
            <button type="button" onClick={save} disabled={saving || !draft} className={iosBtnPrimary}>
                {saving && <Loader2 size={14} className="animate-spin" />}Сохранить
            </button>
        </div>
    ) : null;

    const sla = draft?.sla || {};
    const notify = draft?.notify || {};
    const note = draft?.syntony_note || {};
    const disabled = !canManage;
    return (
        <IosModal open={open} onClose={onClose} maxWidth="max-w-2xl"
                  onBack={screen === 'runs' ? () => setScreen('main') : null}
                  title={screen === 'runs' ? 'Журнал запусков' : 'Настройки разбора нецелевых'}
                  subtitle={screen === 'main' && data?.updated_at
                      ? `Изменено ${fmtDateTime(data.updated_at)}${data.updated_by ? ` · ${data.updated_by}` : ''}` : null}
                  footer={footer} sizeKey={screen === 'runs' ? 'runs' : draft ? 'ready' : 'loading'}>
            {screen === 'runs' ? (
                <RunsLog apiBaseUrl={apiBaseUrl} headers={headers} />
            ) : error ? (
                <p className="py-8 text-center text-[13px] text-rose-600">{error}</p>
            ) : !draft ? (
                <div className="flex justify-center py-12"><Loader2 size={22} className="animate-spin text-blue-500" /></div>
            ) : (
                <div className="space-y-5">
                    {!canManage && (
                        <p className="rounded-xl bg-slate-50 px-3 py-2 text-[12.5px] text-slate-600">
                            Менять настройки может руководитель маркетинга и администратор — здесь видно, как всё настроено.
                        </p>
                    )}
                    <Group title="Разбор">
                        <Row label="Каждый день по расписанию"
                             hint="С 06:00 — заявки, закрытые вчера нецелевыми: звонки, переписка, расшифровка и ИИ-проверка. Выключено — разбор только вручную.">
                            <IosToggle checked={draft.enabled} disabled={disabled} onChange={(v) => set(['enabled'], v)} ariaLabel="Разбор по расписанию" />
                        </Row>
                        <Row label="Хранить расшифровки"
                             hint="Расшифровки звонков и голосовых и лента общения старше срока стираются; вердикт, чек-лист и цифры остаются.">
                            <NumberField value={draft.retention_days} min={7} max={3650} suffix="дн." disabled={disabled}
                                         label="Срок хранения расшифровок, дней" onChange={(v) => set(['retention_days'], v)} />
                        </Row>
                        <button type="button" onClick={() => setScreen('runs')} className="flex w-full items-center justify-between py-2.5 text-left text-[13.5px] text-blue-600">
                            Журнал запусков<span aria-hidden="true" className="text-slate-300">›</span>
                        </button>
                    </Group>

                    <Group title="Нормативы SLA" hint="По ним код проверяет пункты 1 и 2 чек-листа и решает, какие звонки расшифровывать.">
                        <Row label="Первое касание в рабочее время">
                            <NumberField value={sla.first_touch_minutes} min={1} max={240} suffix="мин" disabled={disabled}
                                         label="Первое касание, минут" onChange={(v) => set(['sla', 'first_touch_minutes'], v)} />
                        </Row>
                        <Row label="Рабочее время" hint="Заявка вне рабочего времени — ночная: коснуться её надо до часа ниже.">
                            <TimeField value={sla.work_start} disabled={disabled} ariaLabel="Начало рабочего дня"
                                           onChange={(v) => set(['sla', 'work_start'], v)} />
                            <span className="text-slate-400">–</span>
                            <TimeField value={sla.work_end} disabled={disabled} ariaLabel="Конец рабочего дня"
                                           onChange={(v) => set(['sla', 'work_end'], v)} />
                        </Row>
                        <Row label="Ночную заявку — коснуться до">
                            <TimeField value={sla.night_deadline} disabled={disabled} ariaLabel="Срок для ночных заявок"
                                           onChange={(v) => set(['sla', 'night_deadline'], v)} />
                        </Row>
                        <Row label="Попыток дозвона, если контакта не было" hint="Меньше — вердикт «Закрыт без контакта».">
                            <NumberField value={sla.min_attempts} min={1} max={20} disabled={disabled} label="Попыток дозвона"
                                         onChange={(v) => set(['sla', 'min_attempts'], v)} />
                        </Row>
                        <Row label="Короткий звонок — до" hint="Звонок короче — «недозвон / сброс», его не расшифровывают.">
                            <NumberField value={sla.short_call_seconds} min={0} max={120} suffix="с" disabled={disabled}
                                         label="Короткий звонок, секунд" onChange={(v) => set(['sla', 'short_call_seconds'], v)} />
                        </Row>
                    </Group>

                    <Group title="Какие закрытия разбирать"
                           hint="Всегда разбираются все причины группы «Нецелевой». Отметьте, какие ещё причины закрытия проверять тем же разбором.">
                        <div className="flex flex-wrap gap-1.5 py-2.5">
                            {otherReasons.map((item) => {
                                const on = (draft.extra_reasons || []).includes(item.name);
                                return (
                                    <button key={item.name} type="button" disabled={disabled} onClick={() => toggleExtra(item.name)}
                                            aria-pressed={on}
                                            className={`rounded-full px-3 py-1.5 text-[12.5px] transition disabled:cursor-default ${
                                                on ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'}`}>
                                        {item.name}
                                    </button>
                                );
                            })}
                        </div>
                    </Group>

                    <Group title="Справочник фактических причин"
                           hint="Из него ИИ выбирает фактическую причину. Названия — как в Syntony, иначе пункт 8 («причина совпадает») не сверится.">
                        {['Нецелевой', 'Отказ', 'Дополнительно'].map((group) => {
                            const items = (draft.reasons || []).filter((item) => item.group === group);
                            if (!items.length) return null;
                            return (
                                <div key={group} className="py-2">
                                    <p className="pb-1 text-[11.5px] font-semibold uppercase tracking-wide text-slate-400">{group}</p>
                                    <ul className="space-y-1">
                                        {items.map((item) => (
                                            <li key={item.name} className="flex items-start gap-2">
                                                <div className="min-w-0 flex-1">
                                                    <p className="text-[13px] text-slate-800">{item.name}</p>
                                                    {item.hint && <p className="text-[12px] text-slate-500">{item.hint}</p>}
                                                </div>
                                                {canManage && (
                                                    <button type="button" aria-label={`Убрать причину ${item.name}`}
                                                            onClick={() => set(['reasons'], draft.reasons.filter((r) => r.name !== item.name))}
                                                            className="grid h-7 w-7 shrink-0 place-items-center rounded-lg text-slate-400 hover:bg-rose-50 hover:text-rose-600">
                                                        <Trash2 size={14} />
                                                    </button>
                                                )}
                                            </li>
                                        ))}
                                    </ul>
                                </div>
                            );
                        })}
                        {canManage && (
                            <div className="space-y-2 py-2.5">
                                <div className="flex flex-wrap gap-2">
                                    <input value={newReason.name} onChange={(e) => setNewReason({ ...newReason, name: e.target.value })}
                                           placeholder="Название как в Syntony, например «Нецелевой: Нет прав»"
                                           className={`${iosInput} min-w-[14rem] flex-1 py-2`} maxLength={120} />
                                    <CustomSelect value={newReason.group} onChange={(v) => setNewReason({ ...newReason, group: v })}
                                                  options={(data?.groups || ['Нецелевой', 'Отказ', 'Дополнительно']).map((g) => ({ value: g, label: g }))}
                                                  variant="ios" ariaLabel="Группа причины" className="w-40" />
                                </div>
                                <div className="flex gap-2">
                                    <input value={newReason.hint} onChange={(e) => setNewReason({ ...newReason, hint: e.target.value })}
                                           placeholder="Пояснение для ИИ — по желанию" className={`${iosInput} flex-1 py-2`} maxLength={300} />
                                    <button type="button" onClick={addReason} disabled={!newReason.name.trim()} className={iosBtnGhost}>
                                        <Plus size={14} />Добавить
                                    </button>
                                </div>
                            </div>
                        )}
                    </Group>

                    <Group title="Регламент для ИИ"
                           hint="Правила отдела продаж, по которым ИИ проверяет разговор: альтернативы, запрещённые вопросы, документы, акции. Пишите обычным текстом.">
                        <div className="py-2.5">
                            {disabled ? (
                                <p className="whitespace-pre-wrap text-[13px] leading-snug text-slate-700">{draft.guidance || '—'}</p>
                            ) : (
                                <textarea value={draft.guidance || ''} onChange={(e) => set(['guidance'], e.target.value)} rows={6}
                                          maxLength={4000} className={`${iosInput} resize-y leading-snug`} />
                            )}
                        </div>
                    </Group>

                    <Group title="Отбивки в Telegram"
                           hint="Чат — группа, куда добавлен бот iCORE: добавьте его в группу «Контроль нецелевых», и она появится в списке.">
                        <Row label="Чат">
                            {canManage ? (
                                <CustomSelect value={chatId} onChange={(v) => {
                                    const picked = chatOptions.find((item) => item.value === v);
                                    setDraft((current) => ({ ...current, notify: { ...current.notify, chat_id: v ? Number(v) : null, chat_title: picked?.label || null } }));
                                }} options={[{ value: '', label: 'Не отправлять' }, ...chatOptions]} variant="ios" ariaLabel="Чат для отбивок"
                                              className="w-64" placeholder="Выберите чат" />
                            ) : (
                                <span className="text-[13px] text-slate-700">{notify.chat_title || 'не выбран'}</span>
                            )}
                        </Row>
                        <Row label="Сводка дня" hint="Одно сообщение за отчётные сутки: вердикты, топ нарушений и причин, менеджеры, заявки «Вернуть в работу» со ссылками.">
                            <IosToggle checked={notify.summary} disabled={disabled} onChange={(v) => set(['notify', 'summary'], v)} ariaLabel="Сводка дня" />
                        </Row>
                        <Row label="Срочные с кнопками" hint="Отдельное сообщение на каждую заявку «вернуть в работу» — с упоминанием менеджера и кнопками «Вернули в работу» и «Оспорить».">
                            <IosToggle checked={notify.urgent} disabled={disabled} onChange={(v) => set(['notify', 'urgent'], v)} ariaLabel="Срочные отбивки" />
                        </Row>
                        <Row label="Время отправки">
                            <TimeField value={notify.send_time} disabled={disabled} ariaLabel="Время отправки"
                                           onChange={(v) => set(['notify', 'send_time'], v)} />
                        </Row>
                        <Row label="Реагировать на срочные до">
                            <TimeField value={notify.react_until} disabled={disabled} ariaLabel="Срок реакции"
                                           onChange={(v) => set(['notify', 'react_until'], v)} />
                        </Row>
                        <Row label="Субботу и воскресенье — в понедельник" hint="Сводки выходных уйдут в понедельник двумя сообщениями.">
                            <IosToggle checked={notify.weekend_hold} disabled={disabled} onChange={(v) => set(['notify', 'weekend_hold'], v)} ariaLabel="Выходные — в понедельник" />
                        </Row>
                    </Group>

                    <Group title="Комментарий в Syntony"
                           hint="Итог проверки — комментарием в переписку клиента в Syntony: статус, нарушения, фактическая причина и ссылка на разбор. Клиенту он не уходит.">
                        <Row label={note.enabled && note.user_id && currentUser?.id !== note.user_id ? 'Писать итог (от имени того, кто включил)' : 'Писать итог от вашего имени'}
                             hint="Ваша учётка iCORE должна быть связана с сотрудником Syntony — как для окна чатов.">
                            <IosToggle checked={Boolean(note.enabled)} disabled={disabled}
                                       onChange={(v) => setDraft((current) => ({ ...current, syntony_note: { enabled: v, user_id: v ? (note.user_id || currentUser?.id || null) : note.user_id } }))}
                                       ariaLabel="Комментарий в Syntony" />
                        </Row>
                    </Group>
                </div>
            )}
        </IosModal>
    );
}
