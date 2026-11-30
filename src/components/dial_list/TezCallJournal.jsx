import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
    Check, Copy, Loader2, MessageSquareText, PhoneIncoming, PhoneMissed, PhoneOff, PhoneOutgoing, Play, RefreshCw,
    Search, X,
} from 'lucide-react';
import { iosCard, iosBtnSecondary, IosSegmented } from '../ui/ios';
import CustomSelect from '../ui/CustomSelect';
import { IosDateRangePicker, isoDate } from '../ui/DateRangePicker';
import copyText from '../../embed/copyText';
import {
    PAGE, VIEW_OPTIONS, buildQuery, callKind, callLine, copyableDigits, fmtClock, groupByDay, isQrLocked, totalText,
} from './callJournal';

/*
 * Журнал звонков Тез КЦ (задача #469, п. 2: «единый журнал звонков для ОП и ТП… вся история звонков с поиском и
 * фильтрацией по номеру телефона, оператору, дате; при возможности — с записями разговоров»).
 *
 * Один экран на два места: вкладка «Звонки» раздела у Тез КЦ на сайте (руководитель: номер хвостом) и страница
 * tez_calls.html во вкладке «Журнал звонков» iCORE Phone (оператор ОП и ТП: номер целиком, щелчок по значку
 * копирует его — позвонить с панели набора). Данные — зеркало всех звонков компании Тез в Binotel
 * (dial_list/call_journal.py): ОП и ТП, автообзвон и ручные, входящие и исходящие; у звонка автообзвона — итог
 * оператора и его комментарий. Запись — у разговора: ссылку сервер берёт у Binotel по нажатию (она подписана и
 * живёт около часа), плеер — под строкой.
 *
 * Раскладка узкая с запасом: вкладка телефона ~390 px. Поиск — номер любым куском (8 701…, +7 (701)…) или ФИО
 * оператора; вид ленты — одним переключателем; оператор и даты — под ним; лента — по дням, свежие сверху, по 50.
 */

const DATE_PRESETS = [
    { label: 'Сегодня', range: () => ({ from: isoDate(new Date()), to: isoDate(new Date()) }) },
    { label: 'Вчера', range: () => { const d = new Date(); d.setDate(d.getDate() - 1); return { from: isoDate(d), to: isoDate(d) }; } },
    { label: '7 дней', range: () => { const d = new Date(); d.setDate(d.getDate() - 6); return { from: isoDate(d), to: isoDate(new Date()) }; } },
];

const DATE_TRIGGER = 'flex w-full items-center gap-2 rounded-xl bg-white px-3 py-2 '
    + 'text-left text-[12.5px] font-medium text-slate-700 ring-1 ring-slate-200/70 '
    + 'shadow-[0_1px_2px_rgba(15,23,42,0.04)] transition-all hover:bg-slate-50 '
    + 'active:scale-[0.99] focus:outline-none focus:ring-2 focus:ring-blue-500/60 '
    + '[&>span]:flex-1 [&>span]:text-left [&>span]:truncate';

// Значок вида звонка: синий — входящий разговор, зелёный — исходящий, красный — пропущенный входящий, серый — не
// дозвонились. Цвет только со смыслом, как в журнале водителей.
const KIND_LOOK = {
    in: { Icon: PhoneIncoming, tone: 'bg-blue-50 text-blue-600' },
    out: { Icon: PhoneOutgoing, tone: 'bg-emerald-50 text-emerald-600' },
    missed: { Icon: PhoneMissed, tone: 'bg-rose-50 text-rose-600' },
    'no-answer': { Icon: PhoneOff, tone: 'bg-slate-100 text-slate-500' },
};

// Перечитать первую страницу, когда вкладку открыли снова, а лента старше этого.
const STALE_MS = 60000;

const readJson = async (resp) => resp.json().catch(() => ({}));

const TezCallJournal = ({
    apiBaseUrl = '', authHeaders, listPath, recordingPath, showToast, fullNumbers = false, onLocked,
}) => {
    const [q, setQ] = useState('');
    const [qDebounced, setQDebounced] = useState('');
    const [view, setView] = useState('');
    const [operator, setOperator] = useState('');
    const [range, setRange] = useState({ from: '', to: '' });
    const [items, setItems] = useState([]);
    const [total, setTotal] = useState(0);
    const [operators, setOperators] = useState([]);
    const [loading, setLoading] = useState(true);
    const [loadingMore, setLoadingMore] = useState(false);
    const [error, setError] = useState('');
    const [records, setRecords] = useState({}); // id → {status: 'loading'|'ready'|'error', url}
    const [openRecord, setOpenRecord] = useState(null);
    const [copiedId, setCopiedId] = useState(null);
    const seq = useRef(0);
    const loadedAt = useRef(0);
    const headersRef = useRef(authHeaders);
    headersRef.current = authHeaders;

    const toast = useCallback((msg, kind = 'success') => {
        if (typeof showToast === 'function') showToast(msg, kind);
    }, [showToast]);

    useEffect(() => {
        const t = setTimeout(() => setQDebounced(q.trim()), 350);
        return () => clearTimeout(t);
    }, [q]);

    const headers = () => (typeof headersRef.current === 'function' ? headersRef.current() : {});

    const load = useCallback(async (offset = 0) => {
        const mine = ++seq.current;
        if (offset === 0) setLoading(true); else setLoadingMore(true);
        setError('');
        try {
            const params = buildQuery({
                q: qDebounced, view, operator, from: range.from, to: range.to, limit: PAGE, offset,
                withOperators: offset === 0,
            });
            const resp = await fetch(`${apiBaseUrl}${listPath}?${params.toString()}`, { credentials: 'include', headers: headers() });
            const data = await readJson(resp);
            if (mine !== seq.current) return;
            if (!resp.ok) {
                if (isQrLocked(resp.status, data)) { onLocked?.(); return; }
                throw new Error(data?.error || `HTTP ${resp.status}`);
            }
            const list = Array.isArray(data.items) ? data.items : [];
            setItems((cur) => {
                if (offset === 0) return list;
                const seen = new Set(cur.map((it) => it.id));
                return [...cur, ...list.filter((it) => !seen.has(it.id))];
            });
            setTotal(Number(data.total) || 0);
            if (Array.isArray(data.operators)) setOperators(data.operators);
            if (offset === 0) loadedAt.current = Date.now();
        } catch (e) {
            if (mine !== seq.current) return;
            setError(e?.message === 'Failed to fetch' ? 'Нет связи с iCORE — попробуйте ещё раз' : (e?.message || 'Не удалось загрузить звонки'));
        } finally {
            if (mine === seq.current) { setLoading(false); setLoadingMore(false); }
        }
    // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [apiBaseUrl, listPath, qDebounced, view, operator, range.from, range.to, onLocked]);

    useEffect(() => { load(0); }, [load]);

    // Вкладку открыли снова — свежие звонки сверху (телефон держит страницу открытой часами).
    useEffect(() => {
        const onVisible = () => {
            if (document.visibilityState === 'visible' && Date.now() - loadedAt.current > STALE_MS) load(0);
        };
        document.addEventListener('visibilitychange', onVisible);
        return () => document.removeEventListener('visibilitychange', onVisible);
    }, [load]);

    const playRecord = async (item) => {
        const current = records[item.id];
        if (current?.status === 'ready') {
            setOpenRecord((id) => (id === item.id ? null : item.id));
            return;
        }
        if (current?.status === 'loading') return;
        setRecords((cur) => ({ ...cur, [item.id]: { status: 'loading' } }));
        try {
            const resp = await fetch(`${apiBaseUrl}${recordingPath(item.id)}`, { credentials: 'include', headers: headers() });
            const data = await readJson(resp);
            if (!resp.ok || !data.url) {
                if (isQrLocked(resp.status, data)) { onLocked?.(); return; }
                throw new Error(data?.error || `HTTP ${resp.status}`);
            }
            setRecords((cur) => ({ ...cur, [item.id]: { status: 'ready', url: data.url } }));
            setOpenRecord(item.id);
        } catch (e) {
            setRecords((cur) => ({ ...cur, [item.id]: { status: 'error' } }));
            toast(e?.message || 'Запись не открылась', 'error');
        }
    };

    const copyNumber = async (item) => {
        const ok = await copyText(copyableDigits(item.phone));
        if (ok) {
            setCopiedId(item.id);
            setTimeout(() => setCopiedId((id) => (id === item.id ? null : id)), 1500);
        }
        toast(ok ? 'Номер скопирован — позвонить можно с панели набора' : 'Не удалось скопировать номер', ok ? 'success' : 'error');
    };

    const operatorOptions = useMemo(() => [
        { value: '', label: 'Все операторы' },
        ...operators.map((o) => ({ value: o.name, label: o.name })),
        // Выбранный оператор пропал из списка (звонков за 90 дней нет) — остаётся выбранным, а не «Все».
        ...(operator && !operators.some((o) => o.name === operator) ? [{ value: operator, label: operator }] : []),
    ], [operators, operator]);

    const groups = useMemo(() => groupByDay(items), [items]);
    const filtered = Boolean(qDebounced || view || operator || range.from || range.to);

    return (
        <section className="space-y-3">
            <div className="flex items-center gap-2">
                <label className="relative min-w-0 flex-1">
                    <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                    <input
                        value={q}
                        onChange={(e) => setQ(e.target.value)}
                        placeholder="Номер или ФИО оператора"
                        inputMode="search"
                        className="w-full rounded-xl bg-white py-2 pl-9 pr-8 text-[13.5px] text-slate-900 ring-1 ring-slate-200/70 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-500/60"
                        aria-label="Поиск по номеру или оператору"
                    />
                    {q && (
                        <button
                            type="button"
                            onClick={() => setQ('')}
                            aria-label="Очистить поиск"
                            className="absolute right-2 top-1/2 grid h-6 w-6 -translate-y-1/2 place-items-center rounded-full text-slate-400 hover:bg-slate-100"
                        >
                            <X size={13} />
                        </button>
                    )}
                </label>
                <button
                    type="button"
                    onClick={() => load(0)}
                    disabled={loading}
                    aria-label="Обновить"
                    className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-white text-slate-500 ring-1 ring-slate-200/70 transition hover:bg-slate-50 disabled:opacity-60"
                >
                    <RefreshCw size={15} className={loading ? 'animate-spin' : ''} />
                </button>
            </div>

            <div className="-mx-1 overflow-x-auto px-1" style={{ scrollbarWidth: 'none' }}>
                <IosSegmented value={view} onChange={setView} options={VIEW_OPTIONS} stretch className="min-w-max" ariaLabel="Какие звонки" />
            </div>

            <div className="grid gap-2 sm:grid-cols-2">
                <CustomSelect
                    value={operator}
                    onChange={setOperator}
                    options={operatorOptions}
                    variant="ios"
                    searchable={operators.length > 8}
                    ariaLabel="Оператор"
                />
                <IosDateRangePicker
                    from={range.from}
                    to={range.to}
                    max={isoDate(new Date())}
                    presets={DATE_PRESETS}
                    triggerClassName={DATE_TRIGGER}
                    onChange={(next) => setRange({ from: next?.from || '', to: next?.to || '' })}
                />
            </div>

            <div className="flex items-center justify-between gap-2 px-1 text-[12px] text-slate-500">
                <span className="tabular-nums">{loading && !items.length ? 'Загружаем…' : totalText(total)}</span>
                {filtered && (
                    <button
                        type="button"
                        onClick={() => { setQ(''); setView(''); setOperator(''); setRange({ from: '', to: '' }); }}
                        className="font-medium text-blue-600 hover:text-blue-700"
                    >
                        Сбросить фильтры
                    </button>
                )}
            </div>

            {error && (
                <div className="flex items-center justify-between gap-3 rounded-xl bg-rose-50 px-3 py-2.5 text-[13px] text-rose-700">
                    <span>{error}</span>
                    <button type="button" onClick={() => load(0)} className="shrink-0 font-medium text-rose-700 underline">Повторить</button>
                </div>
            )}

            {loading && !items.length ? (
                <div className={`${iosCard} space-y-4 p-4`}>
                    {[0, 1, 2, 3].map((i) => (
                        <div key={i} className="flex animate-pulse items-center gap-3">
                            <div className="h-9 w-9 rounded-full bg-slate-100" />
                            <div className="flex-1 space-y-2"><div className="h-3.5 w-2/5 rounded bg-slate-100" /><div className="h-3 w-3/5 rounded bg-slate-100" /></div>
                        </div>
                    ))}
                </div>
            ) : !items.length ? (
                !error && (
                    <div className={`${iosCard} px-4 py-10 text-center text-[13.5px] text-slate-500`}>
                        {filtered ? 'По этим условиям звонков нет' : 'Звонков пока нет'}
                    </div>
                )
            ) : (
                <div className={`${iosCard} overflow-hidden`}>
                    {groups.map((group) => (
                        <div key={group.key || group.title}>
                            <div className="sticky top-0 z-[1] border-b border-slate-100 bg-slate-50/95 px-4 py-1.5 text-[12px] font-semibold text-slate-500 backdrop-blur">
                                {group.title}
                            </div>
                            <div className="divide-y divide-slate-100">
                                {group.items.map((item) => {
                                    const kind = callKind(item);
                                    const look = KIND_LOOK[kind];
                                    const record = records[item.id];
                                    const canCopy = fullNumbers && Boolean(copyableDigits(item.phone));
                                    return (
                                        <div key={item.id} className="px-4 py-3">
                                            <div className="flex items-start gap-3">
                                                <div className={`mt-0.5 grid h-9 w-9 shrink-0 place-items-center rounded-full ${look.tone}`}>
                                                    <look.Icon size={16} />
                                                </div>
                                                <div className="min-w-0 flex-1">
                                                    <div className="flex items-center gap-1">
                                                        <span className="truncate text-[14px] font-semibold tabular-nums text-slate-900">{item.phone}</span>
                                                        {canCopy && (
                                                            <button
                                                                type="button"
                                                                onClick={() => copyNumber(item)}
                                                                aria-label={`Скопировать номер ${item.phone}`}
                                                                className="grid h-6 w-6 shrink-0 place-items-center rounded-md text-slate-400 transition hover:bg-slate-100 hover:text-blue-600"
                                                            >
                                                                {copiedId === item.id ? <Check size={13} className="text-emerald-600" /> : <Copy size={13} />}
                                                            </button>
                                                        )}
                                                    </div>
                                                    <div className="truncate text-[12.5px] text-slate-500">{callLine(item, fmtClock(item.at))}</div>
                                                    {item.outcome && (
                                                        <div className="mt-1 flex items-center gap-1.5 text-[12.5px] text-slate-700">
                                                            <span className="h-2 w-2 shrink-0 rounded-full" style={{ background: item.outcome.color }} />
                                                            <span className="truncate">{item.outcome.name}</span>
                                                        </div>
                                                    )}
                                                    {item.outcome?.comment && (
                                                        <div className="mt-1 flex items-start gap-1.5 text-[12.5px] leading-snug text-indigo-800">
                                                            <MessageSquareText size={13} className="mt-0.5 shrink-0 text-indigo-500" />
                                                            <span className="min-w-0 break-words">{item.outcome.comment}</span>
                                                        </div>
                                                    )}
                                                </div>
                                                {item.recording && (
                                                    <button
                                                        type="button"
                                                        onClick={() => playRecord(item)}
                                                        aria-label="Запись разговора"
                                                        title="Запись разговора"
                                                        className={`grid h-8 w-8 shrink-0 place-items-center rounded-full transition ${openRecord === item.id ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'}`}
                                                    >
                                                        {record?.status === 'loading' ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} className="translate-x-[1px]" />}
                                                    </button>
                                                )}
                                            </div>
                                            {openRecord === item.id && record?.status === 'ready' && (
                                                // eslint-disable-next-line jsx-a11y/media-has-caption
                                                <audio controls autoPlay src={record.url} className="mt-2 h-9 w-full" />
                                            )}
                                        </div>
                                    );
                                })}
                            </div>
                        </div>
                    ))}
                </div>
            )}

            {items.length > 0 && items.length < total && (
                <div className="flex justify-center">
                    <button type="button" onClick={() => load(items.length)} disabled={loadingMore || loading} className={iosBtnSecondary}>
                        {loadingMore && <Loader2 size={13} className="animate-spin" />}
                        Показать ещё
                    </button>
                </div>
            )}
        </section>
    );
};

export default TezCallJournal;
