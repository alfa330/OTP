import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { AlertTriangle, ChevronDown, ListOrdered, Loader2, ShieldCheck, Trash2 } from 'lucide-react';

import { iosCard, IosBadge, IosMenu, IosModal, IosSegmented } from '../ui/ios';
import InfoHint from '../common/InfoHint';
import {
    ACTION_LABEL, actionTone, almatyStamp, GUARD_HINT, GUARD_MODES, GUARD_STATE_LABEL, groupByNumber, groupLog,
    memberState, memberTitle, queueName, queuesPhrase, shortStamp, strategyLabel,
} from './queuesMeta';

/* Окно «Очереди станции»: кто стоит в очередях АТС и что сделал сторож очередей.
 *
 * Зачем: 04–06.12.2026 удалённый на станции номер 6764 остался в одиннадцати входящих очередях,
 * и очередь двое суток звонила ему вместо операторов (поступали только «Global» и «Ноль»). Состав
 * очередей видела только станция. Теперь его раз в минуту присылает коннектор (cdr_bridge/
 * queue_guard.py), а сторож сам убирает номер, которого на АТС нет.
 *
 * Данные — GET /api/pbx/queues; пока окно открыто, они освежаются раз в 20 секунд. Убрать
 * участника — POST /api/pbx/queues/remove (команда коннектору, итог виден в журнале); режим
 * сторожа — POST /api/pbx/queues/mode (только глобальный админ).
 */

const REFRESH_MS = 20000;

const errText = (error, fallback) => (error?.response?.data?.error || error?.message || fallback);

const GuardHint = () => (
    <InfoHint side="left" title="Сторож очередей">
        <div className="space-y-1.5">
            <div>{GUARD_HINT.intro}</div>
            <div className="space-y-1">
                {GUARD_HINT.options.map(([name, meaning]) => (
                    <div key={name}><span className="font-semibold text-slate-800">{name}</span> — {meaning}</div>
                ))}
            </div>
            <div className="text-slate-500">{GUARD_HINT.outro}</div>
        </div>
    </InfoHint>
);

function GuardBar({ data, busyMode, onMode }) {
    const guard = data?.guard || {};
    const me = data?.me || {};
    const mode = guard.mode || 'auto';
    const reported = guard.reported_at ? almatyStamp(guard.reported_at, data?.now) : '';
    const problems = [
        !guard.reported_at && 'Коннектор станции ещё не присылал состав очередей — на VM нужен коннектор 2.1.',
        guard.error && `Последняя проверка не прошла: ${guard.error}`,
        guard.directory_error && `Справочник номеров станции не прочитан — сторож ничего не убирает: ${guard.directory_error}`,
        guard.env && 'Режим задан на сервере (PBX_QUEUE_GUARD) — переключатель здесь не действует.',
    ].filter(Boolean);
    return (
        <section className={`${iosCard} px-4 py-3`}>
            <div className="flex flex-wrap items-center gap-x-2 gap-y-2">
                <ShieldCheck size={16} className={mode === 'off' ? 'text-slate-400' : 'text-emerald-600'} />
                <span className="text-[13.5px] font-semibold text-slate-900">Сторож</span>
                <span className="text-[12.5px] text-slate-500">{GUARD_STATE_LABEL[mode] || mode}</span>
                <GuardHint />
                {me.can_set_queue_guard && !guard.env ? (
                    <div className="ml-auto flex items-center gap-2">
                        {busyMode ? <Loader2 size={14} className="animate-spin text-slate-400" /> : null}
                        <IosSegmented size="xs" value={guard.chosen || mode} options={GUARD_MODES}
                                      onChange={onMode} ariaLabel="Режим сторожа очередей" />
                    </div>
                ) : null}
            </div>
            <div className="mt-1 text-[12px] text-slate-400">
                {reported ? `Состав на ${reported}` : 'Состава ещё нет'}
                {guard.directory ? ` · номеров на станции ${guard.directory}` : ''}
                {guard.chosen_by && guard.chosen_at ? ` · режим выбрал ${guard.chosen_by}` : ''}
            </div>
            {problems.map((text) => (
                <div key={text} className="mt-1.5 text-[12px] text-amber-700">{text}</div>
            ))}
        </section>
    );
}

function MissingAlert({ groups, canManage, busy, onRemoveAll }) {
    const missing = groups.filter((group) => group.missing);
    if (!missing.length) return null;
    return (
        <section className="rounded-2xl bg-rose-50 px-4 py-3 ring-1 ring-rose-100">
            {missing.map((group) => {
                const queues = group.members.filter((m) => m.missing).map((m) => queueName(m.queue, m.label));
                return (
                    <div key={group.key} className="flex flex-wrap items-start gap-x-3 gap-y-2">
                        <AlertTriangle size={16} className="mt-0.5 shrink-0 text-rose-600" />
                        <div className="min-w-0 flex-1">
                            <div className="text-[13.5px] font-semibold text-rose-700">
                                {group.ext ? `SIP ${group.ext}` : group.key} · номера нет на АТС, а очереди звонят ему
                            </div>
                            <div className="mt-0.5 text-[12.5px] text-rose-700/80">
                                {group.title} · {queues.length === 1 ? 'в очереди' : `в ${queues.length} очередях`}: {queues.join(', ')}
                            </div>
                        </div>
                        {canManage ? (
                            <button type="button" disabled={busy}
                                    className="inline-flex items-center gap-1.5 rounded-xl bg-rose-600 px-3 py-1.5 text-[12.5px] font-semibold text-white transition hover:bg-rose-700 active:scale-[0.98] disabled:opacity-50"
                                    onClick={() => onRemoveAll(group.members.filter((m) => m.missing))}>
                                {busy ? <Loader2 size={13} className="animate-spin" /> : <Trash2 size={13} />}
                                Убрать из всех очередей
                            </button>
                        ) : null}
                    </div>
                );
            })}
        </section>
    );
}

function NumberRow({ group, canManage, onRemove }) {
    const queues = group.members.map((m) => queueName(m.queue, m.label));
    const items = canManage ? group.members.map((member, index) => ({
        key: `${member.queue}|${member.interface}`, icon: Trash2, danger: true, separatorBefore: index === 0 && group.members.length > 1,
        label: `Убрать из очереди ${queueName(member.queue, member.label)}`,
        onSelect: () => onRemove([member]),
    })) : [];
    if (canManage && group.members.length > 1) {
        items.unshift({ key: 'all', icon: Trash2, danger: true, label: `Убрать из всех (${group.members.length})`,
                        onSelect: () => onRemove(group.members) });
    }
    return (
        <li className="flex items-center gap-3 py-2">
            <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <span className="text-[13.5px] font-medium tabular-nums text-slate-900">{group.ext || group.key}</span>
                    <span className="truncate text-[13px] text-slate-700">{group.title}</span>
                    {group.direction ? <span className="text-[12px] text-slate-400">{group.direction}</span> : null}
                    {group.state.label ? <IosBadge tone={group.state.tone}>{group.state.label}</IosBadge> : null}
                </div>
                <div className="truncate text-[12px] text-slate-500" title={queues.join(', ')}>
                    {queues.length === 1 ? 'Очередь' : `Очереди (${queues.length})`}: {queues.join(', ')}
                </div>
            </div>
            {items.length ? <IosMenu items={items} label="Действия с номером" /> : null}
        </li>
    );
}

function QueueBlock({ queue, members, canManage, onRemove }) {
    const [open, setOpen] = useState(queue.missing > 0);
    return (
        <li className="py-1">
            <button type="button" onClick={() => setOpen((value) => !value)}
                    className="flex w-full items-center gap-2 rounded-xl px-1 py-1.5 text-left transition hover:bg-slate-50">
                <ChevronDown size={14} className={`shrink-0 text-slate-400 transition-transform ${open ? '' : '-rotate-90'}`} />
                <span className="text-[13.5px] font-medium text-slate-900">{queueName(queue.queue, queue.label)}</span>
                <span className="text-[12px] tabular-nums text-slate-400">{queue.queue}</span>
                {queue.missing ? <IosBadge tone="red">нет на АТС: {queue.missing}</IosBadge> : null}
                <span className="ml-auto shrink-0 text-[12px] text-slate-500">
                    {queue.members} в очереди · ждут звонка {queue.online}
                    {queue.waiting ? ` · клиентов ждёт ${queue.waiting}` : ''}
                </span>
            </button>
            {open ? (
                <div className="pb-1 pl-6">
                    {queue.strategy ? (
                        <div className="pb-1 text-[12px] text-slate-400">Кому звонит: {strategyLabel(queue.strategy)}</div>
                    ) : null}
                    <ul className="divide-y divide-slate-100">
                        {members.map((member) => {
                            const state = memberState(member);
                            return (
                                <li key={member.interface} className="flex items-center gap-2 py-1.5">
                                    <span className="w-12 shrink-0 text-[12.5px] tabular-nums text-slate-700">{member.ext || '—'}</span>
                                    <span className="min-w-0 flex-1 truncate text-[12.5px] text-slate-700">{memberTitle(member)}</span>
                                    {state.label ? <IosBadge tone={state.tone}>{state.label}</IosBadge> : null}
                                    {canManage ? (
                                        <IosMenu label="Действия с участником" items={[{
                                            key: 'remove', icon: Trash2, danger: true, label: 'Убрать из этой очереди',
                                            onSelect: () => onRemove([member]),
                                        }]} />
                                    ) : null}
                                </li>
                            );
                        })}
                    </ul>
                </div>
            ) : null}
        </li>
    );
}

function GuardLog({ rows, now }) {
    const groups = useMemo(() => groupLog(rows), [rows]);
    if (!groups.length) {
        return <div className="px-1 py-2 text-[12.5px] text-slate-400">Сторож ещё ничего не делал.</div>;
    }
    return (
        <ul className="divide-y divide-slate-100">
            {groups.slice(0, 40).map((row) => (
                <li key={row.key} className="flex items-start gap-3 py-2">
                    <span className="w-[74px] shrink-0 pt-[3px] text-[12px] tabular-nums text-slate-400">{shortStamp(row.at, now)}</span>
                    <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                            <IosBadge tone={actionTone(row.action)}>{ACTION_LABEL[row.action] || row.action}</IosBadge>
                            {row.who ? <span className="text-[13px] tabular-nums text-slate-800">{row.who}</span> : null}
                            {row.queues.length ? <span className="text-[12.5px] text-slate-500">{queuesPhrase(row.queues)}</span> : null}
                        </div>
                        <div className="mt-0.5 text-[12px] text-slate-500" title={row.queues.join(', ')}>
                            {row.action === 'manual' && row.by ? `Убрал ${row.by}` : row.message}
                            {row.queues.length > 1 ? ` · ${row.queues.join(', ')}` : ''}
                        </div>
                    </div>
                </li>
            ))}
        </ul>
    );
}

export default function QueuesDialog({ open, onClose, apiBaseUrl, headers, showToast }) {
    const base = `${apiBaseUrl}/api/pbx/queues`;
    const toastRef = useRef(showToast);
    toastRef.current = showToast;
    const [data, setData] = useState(null);
    const [error, setError] = useState('');
    const [view, setView] = useState('numbers');
    const [busyMode, setBusyMode] = useState(false);
    const [removing, setRemoving] = useState(false);

    const load = useCallback(() => axios.get(base, { headers: headers() })
        .then((response) => { setData(response.data); setError(''); })
        .catch((exc) => setError(errText(exc, 'Состав очередей не загрузился'))), [base, headers]);

    useEffect(() => {
        if (!open) return undefined;
        load();
        const timer = setInterval(() => {
            if (document.visibilityState === 'visible') load();
        }, REFRESH_MS);
        return () => clearInterval(timer);
    }, [open, load]);

    const groups = useMemo(() => groupByNumber(data?.members), [data]);
    const membersByQueue = useMemo(() => {
        const out = {};
        for (const member of data?.members || []) (out[member.queue] = out[member.queue] || []).push(member);
        return out;
    }, [data]);
    const canManage = Boolean(data?.me?.can_manage_queues);

    const setMode = (mode) => {
        if (busyMode || mode === (data?.guard?.chosen || data?.guard?.mode)) return;
        setBusyMode(true);
        axios.post(`${base}/mode`, { mode }, { headers: headers() })
            .then(() => load())
            .catch((exc) => toastRef.current?.(errText(exc, 'Режим не сохранился'), 'error'))
            .finally(() => setBusyMode(false));
    };

    /* Убрать по одному: команда на участника; коннектор исполняет за доли секунды, итог — в журнале. */
    const remove = async (members) => {
        if (removing || !members.length) return;
        setRemoving(true);
        let failed = '';
        for (const member of members) {
            try {
                await axios.post(`${base}/remove`, { queue: member.queue, interface: member.interface }, { headers: headers() });
            } catch (exc) {
                failed = errText(exc, 'Станция не убрала участника');
                break;
            }
        }
        setRemoving(false);
        if (failed) toastRef.current?.(failed, 'error');
        else toastRef.current?.(members.length === 1 ? 'Команда ушла на станцию' : `Команды ушли на станцию: ${members.length}`, 'success');
        setTimeout(load, 1500);
    };

    const queues = data?.queues || [];
    return (
        <IosModal open={open} onClose={onClose} title="Очереди станции" maxWidth="max-w-3xl"
                  subtitle="Кто стоит во входящих очередях АТС и что сделал сторож очередей">
            {!data && !error ? (
                <div className="flex items-center gap-2 py-8 text-[13px] text-slate-500">
                    <Loader2 size={16} className="animate-spin" /> Загружаю состав очередей…
                </div>
            ) : null}
            {error && !data ? <div className="py-6 text-[13px] text-rose-600">{error}</div> : null}
            {data ? (
                <div className="flex flex-col gap-3">
                    <MissingAlert groups={groups} canManage={canManage} busy={removing} onRemoveAll={remove} />
                    <GuardBar data={data} busyMode={busyMode} onMode={setMode} />
                    <section className={`${iosCard} px-4 py-3`}>
                        <div className="flex flex-wrap items-center gap-2">
                            <ListOrdered size={16} className="text-slate-400" />
                            <h3 className="text-[13.5px] font-semibold text-slate-900">Состав</h3>
                            <span className="text-[12.5px] text-slate-500">
                                номеров {groups.length} · очередей {queues.length}
                            </span>
                            <IosSegmented size="xs" className="ml-auto" value={view} onChange={setView}
                                          ariaLabel="Как показывать состав" options={[
                                              { value: 'numbers', label: 'По номерам' },
                                              { value: 'queues', label: 'По очередям' },
                                          ]} />
                        </div>
                        {view === 'numbers' ? (
                            <ul className="mt-1 divide-y divide-slate-100">
                                {groups.map((group) => (
                                    <NumberRow key={group.key} group={group} canManage={canManage} onRemove={remove} />
                                ))}
                            </ul>
                        ) : (
                            <ul className="mt-1">
                                {queues.map((queue) => (
                                    <QueueBlock key={queue.queue} queue={queue} members={membersByQueue[queue.queue] || []}
                                                canManage={canManage} onRemove={remove} />
                                ))}
                            </ul>
                        )}
                        {!groups.length ? (
                            <div className="py-3 text-[12.5px] text-slate-400">Участников очередей нет.</div>
                        ) : null}
                    </section>
                    <section className={`${iosCard} px-4 py-3`}>
                        <h3 className="text-[13.5px] font-semibold text-slate-900">Журнал сторожа</h3>
                        <GuardLog rows={data.log} now={data.now} />
                    </section>
                </div>
            ) : null}
            {error && data ? <div className="mt-2 text-[12px] text-amber-700">{error}</div> : null}
        </IosModal>
    );
}
