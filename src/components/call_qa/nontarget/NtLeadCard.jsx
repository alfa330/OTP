import React, { useEffect, useRef, useState } from 'react';
import axios from 'axios';
import {
    Bot, Check, ChevronLeft, Copy, Link2, Loader2, Minus, Mic, PhoneIncoming, PhoneOutgoing, RotateCcw, Scale, Undo2, X,
} from 'lucide-react';
import { iosBtnGhost, iosBtnPrimary, iosBtnSecondary, iosCard, iosGroupLabel, iosInput, IosHint, IosSegmented } from '../../ui/ios';
import { buildNtLink, copyText } from '../evalLink';
import { plural } from '../queueDayRules';
import { Clamp, ErrorCard, Field, ReactionMark, Spinner, VERDICT_ICONS, VerdictBadge, VerdictIcon } from './ntParts';
import {
    CHANNEL_LABELS, CRITERIA_STATUS, fmtClock, fmtDateTime, fmtDuration, fmtMinutes, fmtTime, PHONE_SOURCES,
    REACTION_VIA, REACTIONS, reasonShort, TONE, URGENT_VERDICTS, VERDICT_ORDER, VERDICTS,
} from './ntRules';

/* Карточка разбора заявки: слева — вся лента общения (звонки с записью и расшифровкой по
 * ролям, переписка WhatsApp), справа — вердикт, чек-лист SLA с цитатами, поля заявки из
 * Syntony, разметка РОП и реакция ОП. На телефоне — одной колонкой, вердикт первым.
 */

const STATUS_ICON = {
    met: <Check size={13} strokeWidth={2.6} aria-hidden="true" />,
    violated: <X size={13} strokeWidth={2.6} aria-hidden="true" />,
    na: <Minus size={13} strokeWidth={2.6} aria-hidden="true" />,
    no_data: <span aria-hidden="true" className="text-[11px] font-bold">?</span>,
};

const CALL_NOTES = {
    short: 'короткий — недозвон или сброс, без расшифровки',
    missed: 'без разговора',
    no_record: 'записи разговора нет',
    missing: 'запись не нашлась на станции',
    waiting: 'запись ещё едет со станции',
    ready: 'расшифровывается',
    error: 'расшифровать не удалось',
};

function CallItem({ item }) {
    const outgoing = item.direction === 'out';
    const Icon = outgoing ? PhoneOutgoing : PhoneIncoming;
    const talked = Number(item.talk_seconds) > 0;
    const note = !item.transcript?.length ? CALL_NOTES[item.state] : null;
    return (
        <li className="rounded-2xl bg-slate-50 px-3.5 py-3 ring-1 ring-slate-200/60">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px]">
                <Icon size={15} className="text-slate-500" aria-hidden="true" />
                <span className="font-semibold text-slate-800">Звонок {item.n ? `№${item.n}` : ''} · {outgoing ? 'исходящий' : 'входящий'}</span>
                <span className="tabular-nums text-slate-500">{fmtTime(item.at)}</span>
                <span className="text-slate-500">· {talked ? `разговор ${fmtDuration(item.talk_seconds)}` : (item.result || 'без разговора')}</span>
                {item.operator && <span className="text-slate-500">· {item.operator}</span>}
            </div>
            {item.audio_url && (
                // eslint-disable-next-line jsx-a11y/media-has-caption
                <audio controls preload="none" src={item.audio_url} className="mt-2 h-9 w-full" />
            )}
            {note && talked && <p className="mt-1.5 text-[12px] text-slate-400">{note}</p>}
            {item.transcript?.length > 0 && (
                <ol className="mt-2.5 space-y-1.5">
                    {item.transcript.map((line, index) => {
                        const manager = line.role === 'manager';
                        return (
                            <li key={index} className={`flex ${manager ? 'justify-end' : 'justify-start'}`}>
                                <div className={`max-w-[85%] rounded-2xl px-3 py-1.5 text-[13px] leading-snug ${
                                    manager ? 'bg-blue-500 text-white' : 'bg-white text-slate-800 ring-1 ring-slate-200/70'}`}>
                                    <span className={`mr-1.5 text-[10.5px] tabular-nums ${manager ? 'text-blue-100' : 'text-slate-400'}`}>
                                        {manager ? 'Менеджер' : 'Клиент'} {fmtClock(line.start_ms)}
                                    </span>
                                    {line.text}
                                </div>
                            </li>
                        );
                    })}
                </ol>
            )}
        </li>
    );
}

function MessageItem({ item }) {
    if (item.who === 'system') {
        return <li className="py-1 text-center text-[11.5px] text-slate-400">{fmtTime(item.at)} · {item.text || 'служебное'}</li>;
    }
    const ours = item.who === 'manager' || item.who === 'ai';
    const author = item.who === 'manager' ? (item.author || 'Менеджер') : item.who === 'ai' ? 'ИИ-агент Syntony' : 'Клиент';
    const voice = item.content === 'audio' || item.content === 'voice' || item.content === 'ptt';
    const text = item.text || (voice ? '' : ({ image: 'Фото', video: 'Видео', document: 'Файл', sticker: 'Стикер' }[item.content] || ''));
    return (
        <li className={`flex ${ours ? 'justify-end' : 'justify-start'}`}>
            <div className={`max-w-[85%] rounded-2xl px-3 py-2 text-[13px] leading-snug ${
                item.who === 'manager' ? 'bg-emerald-500 text-white'
                    : item.who === 'ai' ? 'bg-slate-200/80 text-slate-700' : 'bg-white text-slate-800 ring-1 ring-slate-200/70'}`}>
                <div className={`mb-0.5 flex items-center gap-1 text-[10.5px] ${item.who === 'manager' ? 'text-emerald-50' : 'text-slate-400'}`}>
                    {item.who === 'ai' && <Bot size={11} aria-hidden="true" />}
                    {author} · WhatsApp · {fmtTime(item.at)}
                </div>
                {voice && (
                    <div className="flex items-start gap-1.5">
                        <Mic size={13} className="mt-0.5 shrink-0" aria-hidden="true" />
                        <span className="italic">{item.voice_text ? `«${item.voice_text}»` : 'Голосовое — не расшифровано'}</span>
                    </div>
                )}
                {text && <p className="whitespace-pre-wrap break-words">{text}</p>}
            </div>
        </li>
    );
}

function Timeline({ items }) {
    if (!items?.length) {
        return (
            <div className="rounded-2xl bg-slate-50 px-4 py-8 text-center text-[13px] text-slate-500">
                По заявке не нашлось ни звонков, ни переписки
            </div>
        );
    }
    return (
        <ol className="space-y-2.5">
            {items.map((item) => (item.kind === 'call'
                ? <CallItem key={`c-${item.id}`} item={item} />
                : <MessageItem key={`m-${item.id}`} item={item} />))}
        </ol>
    );
}

function Checklist({ items }) {
    return (
        <ol className="divide-y divide-slate-100">
            {(items || []).map((item) => {
                const status = CRITERIA_STATUS[item.status] || CRITERIA_STATUS.no_data;
                const tone = TONE[status.tone];
                return (
                    <li key={item.code} className="flex gap-3 py-2.5">
                        <span className={`mt-0.5 grid h-5 w-5 shrink-0 place-items-center rounded-full ${
                            item.status === 'met' ? 'bg-emerald-500 text-white'
                                : item.status === 'violated' ? 'bg-rose-500 text-white' : 'bg-slate-200 text-slate-500'}`}
                              title={status.label}>
                            {STATUS_ICON[item.status] || STATUS_ICON.no_data}
                        </span>
                        <div className="min-w-0 flex-1">
                            <div className="flex items-baseline justify-between gap-2">
                                <span className="text-[13px] font-medium text-slate-800">{item.n}. {item.label}</span>
                                <span className={`shrink-0 text-[11.5px] ${item.status === 'violated' ? 'font-medium ' + tone.text : 'text-slate-400'}`}>
                                    {status.label}
                                </span>
                            </div>
                            {item.evidence && <Clamp text={item.evidence} className="mt-0.5 text-[12.5px] leading-snug text-slate-500" />}
                        </div>
                    </li>
                );
            })}
        </ol>
    );
}

function Section({ title, hint, right = null, children }) {
    return (
        <section className="space-y-1.5">
            <div className="flex items-center justify-between gap-2 px-1">
                <span className="flex items-center gap-1.5">
                    <span className={iosGroupLabel}>{title}</span>
                    {hint && <IosHint text={hint} label={title} />}
                </span>
                {right}
            </div>
            <div className={`${iosCard} px-4 py-2`}>{children}</div>
        </section>
    );
}

function ReviewBlock({ lead, canReview, onSave }) {
    const [mode, setMode] = useState(lead.human_verdict && lead.human_verdict !== lead.verdict ? 'other' : 'agree');
    const [verdict, setVerdict] = useState(lead.human_verdict && lead.human_verdict !== lead.verdict ? lead.human_verdict : '');
    const [comment, setComment] = useState(lead.human_comment || '');
    const [busy, setBusy] = useState(false);
    const [editing, setEditing] = useState(!lead.human_verdict);
    if (lead.state !== 'done') return null;
    const marked = lead.human_verdict;
    if (!canReview && !marked) return null;
    const save = async (value) => {
        setBusy(true);
        const ok = await onSave(value, comment);
        setBusy(false);
        if (ok) setEditing(false);
    };
    return (
        <Section title="Разметка РОП"
                 hint="Правильный вердикт глазами руководителя. По разметке считается совпадение ИИ с РОП — критерий приёмки разбора (≥ 85 %).">
            {marked && !editing ? (
                <div className="flex items-start justify-between gap-3 py-1.5">
                    <div className="min-w-0 text-[13px]">
                        {marked === lead.verdict ? (
                            <p className="font-medium text-emerald-700">ИИ прав</p>
                        ) : (
                            <p className="text-slate-700">Правильно: <VerdictBadge code={marked} className="ml-1" /></p>
                        )}
                        {lead.human_comment && <p className="mt-1 text-slate-600">{lead.human_comment}</p>}
                        <p className="mt-1 text-[12px] text-slate-400">{[lead.human_by_name, fmtDateTime(lead.human_at)].filter(Boolean).join(', ')}</p>
                    </div>
                    {canReview && <button type="button" onClick={() => setEditing(true)} className={iosBtnGhost}>Изменить</button>}
                </div>
            ) : (
                <div className="space-y-2.5 py-1.5">
                    <IosSegmented value={mode} onChange={setMode} stretch slide ariaLabel="Разметка РОП"
                                  options={[{ value: 'agree', label: 'ИИ прав' }, { value: 'other', label: 'Другой вердикт' }]} />
                    {mode === 'other' && (
                        <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
                            {VERDICT_ORDER.filter((code) => code !== lead.verdict).map((code) => {
                                const Icon = VERDICT_ICONS[code];
                                return (
                                    <button key={code} type="button" onClick={() => setVerdict(code)} aria-pressed={verdict === code}
                                            className={`flex items-center gap-2 rounded-xl px-3 py-2 text-left text-[12.5px] transition ${
                                                verdict === code ? 'bg-blue-50 text-blue-800 ring-1 ring-blue-200' : 'bg-slate-50 text-slate-700 hover:bg-slate-100'}`}>
                                        <Icon size={14} strokeWidth={2.2} aria-hidden="true" className={`shrink-0 ${TONE[VERDICTS[code].tone].text}`} />
                                        {VERDICTS[code].label}
                                    </button>
                                );
                            })}
                        </div>
                    )}
                    <textarea value={comment} onChange={(e) => setComment(e.target.value)} rows={2} maxLength={1000}
                              placeholder="Комментарий — по желанию" className={`${iosInput} resize-none`} />
                    <div className="flex justify-end gap-2">
                        {marked && <button type="button" onClick={() => setEditing(false)} className={iosBtnSecondary}>Отмена</button>}
                        {marked && <button type="button" onClick={() => save(null)} disabled={busy} className={iosBtnGhost}>Снять</button>}
                        <button type="button" disabled={busy || (mode === 'other' && !verdict)}
                                onClick={() => save(mode === 'agree' ? lead.verdict : verdict)} className={iosBtnPrimary}>
                            {busy && <Loader2 size={14} className="animate-spin" />}Сохранить
                        </button>
                    </div>
                </div>
            )}
        </Section>
    );
}

function ReactionBlock({ lead, canReact, onReact }) {
    const [comment, setComment] = useState('');
    const [busy, setBusy] = useState(null);
    const [editing, setEditing] = useState(false);
    if (!URGENT_VERDICTS.includes(lead.verdict)) return null;
    const reaction = REACTIONS[lead.reaction];
    if (!canReact && !reaction) return null;
    const send = async (action) => {
        setBusy(action);
        const ok = await onReact(action, comment);
        setBusy(null);
        if (ok) { setEditing(false); setComment(''); }
    };
    return (
        <Section title="Реакция отдела продаж" hint="Отдел продаж отмечает, что вернул заявку в работу или оспаривает вердикт, — кнопками в отбивке Telegram или здесь.">
            {reaction && !editing ? (
                <div className="flex items-start justify-between gap-3 py-1.5">
                    <div className="min-w-0 text-[13px]">
                        <ReactionMark code={lead.reaction} className="font-medium text-slate-800" />
                        {lead.reaction_comment && <p className="mt-1 text-slate-600">{lead.reaction_comment}</p>}
                        <p className="mt-1 text-[12px] text-slate-400">
                            {[lead.reaction_name, fmtDateTime(lead.reaction_at), REACTION_VIA[lead.reaction_via]].filter(Boolean).join(', ')}
                        </p>
                    </div>
                    {canReact && <button type="button" onClick={() => setEditing(true)} className={iosBtnGhost}>Изменить</button>}
                </div>
            ) : (
                <div className="space-y-2.5 py-1.5">
                    <textarea value={comment} onChange={(e) => setComment(e.target.value)} rows={2} maxLength={1000}
                              placeholder="Комментарий — например, почему оспариваете" className={`${iosInput} resize-none`} />
                    <div className="grid grid-cols-2 gap-2">
                        <button type="button" disabled={Boolean(busy)} onClick={() => send('returned')} className={iosBtnPrimary}>
                            {busy === 'returned' ? <Loader2 size={14} className="animate-spin" /> : <Undo2 size={14} aria-hidden="true" />}
                            Вернули в работу
                        </button>
                        <button type="button" disabled={Boolean(busy)} onClick={() => send('disputed')} className={iosBtnSecondary}>
                            {busy === 'disputed' ? <Loader2 size={14} className="animate-spin" /> : <Scale size={14} aria-hidden="true" />}
                            Оспорить
                        </button>
                    </div>
                    {reaction && <button type="button" onClick={() => setEditing(false)} className={`${iosBtnGhost} w-full`}>Отмена</button>}
                </div>
            )}
        </Section>
    );
}

/* initialData — готовый ответ ручки карточки (проверка отрисовки без сети); обычно не передаётся. */
export default function NtLeadCard({ apiBaseUrl, headers, leadId, onClose, showToast, initialData = null }) {
    const [data, setData] = useState(initialData);
    const [error, setError] = useState(null);
    const [reanalyzing, setReanalyzing] = useState(false);
    const pollRef = useRef(null);
    const requestRef = useRef(0);

    const load = (quiet = false) => {
        const id = requestRef.current + 1;
        requestRef.current = id;
        if (!quiet) { setError(null); }
        return axios.get(`${apiBaseUrl}/api/ai-qa/nontarget/lead/${encodeURIComponent(leadId)}`, { headers: headers() })
            .then((r) => {
                if (id !== requestRef.current) return null;
                setData(r.data);
                return r.data;
            })
            .catch((e) => {
                if (id === requestRef.current && !quiet) setError(e?.response?.data?.error || 'Не удалось загрузить разбор');
                return null;
            });
    };

    useEffect(() => {
        if (!initialData) setData(null);
        load();
        return () => { if (pollRef.current) clearTimeout(pollRef.current); };
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [leadId]);

    const lead = data?.lead;
    const rights = data?.rights || {};

    const copyLink = async () => {
        const ok = await copyText(buildNtLink(lead?.lead_id || leadId));
        showToast?.(ok ? 'Ссылка на разбор скопирована' : 'Не удалось скопировать ссылку', ok ? 'success' : 'error');
    };
    const copyId = async () => {
        const ok = await copyText(String(lead?.lead_id || ''));
        showToast?.(ok ? 'ID заявки скопирован — найдите её в «Заявках Syntony»' : 'Не удалось скопировать', ok ? 'success' : 'error');
    };

    const reanalyze = () => {
        if (!lead || reanalyzing) return;
        const before = lead.analyzed_at;
        setReanalyzing(true);
        axios.post(`${apiBaseUrl}/api/ai-qa/nontarget/lead/${encodeURIComponent(lead.lead_id)}/reanalyze`, {}, { headers: headers() })
            .then(() => {
                showToast?.('Разбор запущен заново — займёт до пары минут', 'success');
                let tries = 0;
                const poll = () => {
                    tries += 1;
                    load(true).then((next) => {
                        const done = next?.lead && next.lead.analyzed_at !== before && !next.reanalyzing;
                        if (done || tries > 36) {
                            setReanalyzing(false);
                            if (done) showToast?.('Разбор обновлён', 'success');
                            return;
                        }
                        pollRef.current = setTimeout(poll, 5000);
                    });
                };
                pollRef.current = setTimeout(poll, 5000);
            })
            .catch((e) => {
                setReanalyzing(false);
                showToast?.(e?.response?.data?.error || 'Не удалось запустить разбор', 'error');
            });
    };

    const saveReview = (verdict, comment) => axios.post(
        `${apiBaseUrl}/api/ai-qa/nontarget/lead/${encodeURIComponent(lead.lead_id)}/review`,
        { verdict, comment }, { headers: headers() })
        .then(() => { showToast?.(verdict ? 'Разметка сохранена' : 'Разметка снята', 'success'); load(true); return true; })
        .catch((e) => { showToast?.(e?.response?.data?.error || 'Не удалось сохранить разметку', 'error'); return false; });

    const react = (action, comment) => axios.post(
        `${apiBaseUrl}/api/ai-qa/nontarget/lead/${encodeURIComponent(lead.lead_id)}/reaction`,
        { action, comment }, { headers: headers() })
        .then(() => { showToast?.(REACTIONS[action]?.label || 'Отмечено', 'success'); load(true); return true; })
        .catch((e) => { showToast?.(e?.response?.data?.error || 'Не удалось отметить', 'error'); return false; });

    const top = (
        <div className="flex shrink-0 items-center justify-between gap-2">
            <button type="button" onClick={onClose} className={`${iosBtnGhost} -ml-2`}>
                <ChevronLeft size={16} aria-hidden="true" />Назад
            </button>
            {lead && (
                <div className="flex items-center gap-1">
                    <button type="button" onClick={copyLink} className={iosBtnGhost} title="Скопировать ссылку на этот разбор">
                        <Link2 size={14} aria-hidden="true" /><span className="hidden sm:inline">Ссылка</span>
                    </button>
                    {rights.manage && (
                        <button type="button" onClick={reanalyze} disabled={reanalyzing || data?.reanalyzing}
                                className={`${iosBtnGhost} disabled:opacity-50`}
                                title="Собрать звонки и переписку заново и разобрать заявку ещё раз">
                            {reanalyzing || data?.reanalyzing ? <Loader2 size={14} className="animate-spin" /> : <RotateCcw size={14} />}
                            <span className="hidden sm:inline">{reanalyzing || data?.reanalyzing ? 'Разбираю…' : 'Переразобрать'}</span>
                        </button>
                    )}
                </div>
            )}
        </div>
    );
    if (error && !data) return <div className="space-y-3">{top}<ErrorCard text={error} onRetry={() => load()} /></div>;
    if (!lead) return <div className="space-y-3">{top}<Spinner text="Загружаю разбор заявки…" /></div>;

    const facts = lead.facts || {};
    const place = [lead.park_name, lead.city].filter(Boolean).join(', ') || 'Парк не указан';
    const verdict = VERDICTS[lead.verdict];
    const reasonChanged = lead.actual_reason && lead.actual_reason !== lead.reason;
    return (
        <div className="space-y-3">
            {top}
            <header className="px-1">
                <p className="text-[13px] font-medium text-slate-500">Заявка закрыта {fmtDateTime(lead.closed_at)} · {lead.assigned_name || 'менеджер не указан'}</p>
                <h2 className="mt-0.5 text-[22px] font-semibold leading-tight text-slate-900">{place}</h2>
            </header>
            {/* Три части сеткой: на телефоне — вердикт и реакция, потом общение, потом чек-лист и поля;
                на компьютере общение — слева во всю высоту и прилипает при прокрутке правой колонки. */}
            <div className="grid gap-4 lg:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)] lg:grid-rows-[auto_1fr] lg:items-start">
                <div className="space-y-4 lg:col-start-2 lg:row-start-1">
                    <div className={`${iosCard} space-y-3 p-4`}>
                        {lead.state === 'done' && verdict ? (
                            <>
                                <div className="flex flex-wrap items-center gap-2.5">
                                    <VerdictIcon code={lead.verdict} />
                                    <span className="text-[17px] font-semibold text-slate-900">{verdict.label}</span>
                                    {lead.driver_registered && (
                                        <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11.5px] font-medium text-emerald-700 ring-1 ring-emerald-100">
                                            водитель зарегистрирован
                                        </span>
                                    )}
                                </div>
                                {lead.summary && <p className="text-[13.5px] leading-snug text-slate-700">{lead.summary}</p>}
                                {lead.action && (
                                    <p className="rounded-xl bg-slate-50 px-3 py-2 text-[13px] text-slate-700">
                                        <span className="font-medium text-slate-900">Что сделать: </span>{lead.action}
                                    </p>
                                )}
                                <p className="text-[12.5px] text-slate-500">
                                    В Syntony: «{reasonShort(lead.reason)}»
                                    {reasonChanged && <> → по разговору: <span className="font-medium text-slate-700">«{reasonShort(lead.actual_reason)}»</span></>}
                                </p>
                            </>
                        ) : (
                            <div className="flex items-center gap-2 text-[13.5px] text-slate-600">
                                {lead.state === 'error' ? (
                                    <span>Разбор не удался{lead.error ? `: ${lead.error}` : ''}. {rights.manage ? 'Нажмите «Переразобрать».' : ''}</span>
                                ) : (
                                    <><Loader2 size={15} className="animate-spin text-blue-500" aria-hidden="true" />
                                        {lead.state === 'waiting' ? 'Ждём запись звонка со станции — разбор продолжится сам' : 'Заявка ещё разбирается'}</>
                                )}
                            </div>
                        )}
                    </div>
                    <ReactionBlock lead={lead} canReact={rights.react} onReact={react} />
                </div>
                <div className="space-y-1.5 lg:sticky lg:top-4 lg:col-start-1 lg:row-span-2 lg:row-start-1">
                    <div className="flex items-center justify-between px-1">
                        <span className={iosGroupLabel}>Общение с клиентом</span>
                        <span className="text-[12px] tabular-nums text-slate-400">
                            {facts.calls || 0} {plural(facts.calls || 0, 'звонок', 'звонка', 'звонков')}
                            {' · '}{facts.messages || 0} {plural(facts.messages || 0, 'сообщение', 'сообщения', 'сообщений')}
                        </span>
                    </div>
                    <div className={`${iosCard} p-3 sm:p-4`}>
                        <Timeline items={lead.timeline} />
                    </div>
                </div>
                <div className="space-y-4 lg:col-start-2 lg:row-start-2">
                    {lead.checklist?.length > 0 && (
                        <Section title="Чек-лист SLA" hint="Пункты 1–2 посчитаны по данным станции и Syntony, 8 — сверкой причин, остальные проверил ИИ по разговору.">
                            <Checklist items={lead.checklist} />
                        </Section>
                    )}
                    <ReviewBlock key={`${lead.lead_id}-${lead.human_at || ''}`} lead={lead} canReview={rights.review} onSave={saveReview} />
                    <Section title="Заявка в Syntony">
                        <div className="divide-y divide-slate-100">
                            <Field label="ID заявки">
                                <button type="button" onClick={copyId} className="inline-flex items-center gap-1 font-mono text-[12px] text-slate-600 hover:text-blue-600"
                                        title="Скопировать ID — по нему заявку находят в «Заявках Syntony»">
                                    {String(lead.lead_id).slice(0, 8)}… <Copy size={12} aria-hidden="true" />
                                </button>
                            </Field>
                            <Field label="Создана">{fmtDateTime(lead.created_at)}</Field>
                            <Field label="Закрыта">{fmtDateTime(lead.closed_at)}{facts.lifetime_minutes != null ? ` · через ${fmtMinutes(facts.lifetime_minutes)}` : ''}</Field>
                            <Field label="Первое касание">{facts.first_touch ? `через ${fmtMinutes(facts.first_touch_minutes)}` : (lead.state === 'done' ? 'не было' : null)}</Field>
                            <Field label="Попыток дозвона">{lead.state === 'done' ? String(facts.attempts ?? 0) : null}</Field>
                            <Field label="Направление">{lead.direction_label}</Field>
                            <Field label="Канал">{CHANNEL_LABELS[lead.channel] || lead.channel_label}</Field>
                            <Field label="Источник">{lead.source}</Field>
                            <Field label="Кампания">{lead.campaign}</Field>
                            <Field label="Форма">{lead.form_name}</Field>
                            <Field label="Теги">{lead.tags}</Field>
                            <Field label="Номер">{lead.phone_display ? `${lead.phone_display}${lead.phone_source ? ` · ${PHONE_SOURCES[lead.phone_source] || ''}` : ''}` : null}</Field>
                            <Field label="Сейчас в Syntony">{lead.is_active ? `в работе — ${lead.current_stage || ''}` : lead.current_stage}</Field>
                            <Field label="Модель">{lead.model ? `${lead.model}, ${fmtDateTime(lead.analyzed_at)}` : null}</Field>
                        </div>
                        {!lead.phone_found && (
                            <p className="py-2 text-[12px] leading-snug text-amber-700">
                                Номер клиента не нашёлся: у заявки нет переписки в Syntony, а звонок однозначно не сопоставился —
                                звонков в разборе нет.
                            </p>
                        )}
                    </Section>
                    {lead.duplicates_list?.length > 0 && (
                        <Section title="Ещё заявки этого номера за день"
                                 hint="Дубли по одному номеру сведены: разбор — по последнему закрытию, лента — по всем.">
                            <ul className="divide-y divide-slate-100">
                                {lead.duplicates_list.map((item) => (
                                    <li key={item.lead_id} className="flex items-center justify-between gap-2 py-2 text-[12.5px]">
                                        <span className="text-slate-600">{reasonShort(item.reason)}</span>
                                        <span className="tabular-nums text-slate-400">{fmtDateTime(item.closed_at)}</span>
                                    </li>
                                ))}
                            </ul>
                        </Section>
                    )}
                </div>
            </div>
        </div>
    );
}
