import React, { useCallback, useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import { IosHint, IosModal, IosSegmented, iosBtnSecondary, iosCard, iosInput } from '../ui/ios';
import { dayLabel, fileNameFromDisposition, formatBytes, logQuery, phoneMatches, timeRange } from './phoneDiag';

/**
 * Вкладка «Телефоны» раздела «Сессии»: журнал iCORE Phone, который телефон присылает сам (phone_diag/).
 *
 * Владелец, 01.12.2026: «можно ли сделать так, чтобы у операторов я постоянно не запрашивал журнал
 * диагностики? Это мешает быстро решать проблемы, связанные с iCORE Phone». Телефон 3.22.72+ шлёт новый
 * хвост icore-diag.log раз в несколько минут, сервер хранит его неделю; здесь его скачивают за день.
 *
 * В журнале номера клиентов — вкладку показывает только суперадмину SessionsPanel (App.jsx), ручки
 * /api/admin/phone-diag отвечают остальным 403.
 */

const errText = (e, fallback) => e?.response?.data?.error || e?.message || fallback;

/* Ответ скачивания — Blob, и ошибка сервера в нём тоже Blob с JSON: достаём текст ошибки оттуда. */
const blobErrText = async (e, fallback) => {
    const data = e?.response?.data;
    if (data && typeof data.text === 'function') {
        try {
            const parsed = JSON.parse(await data.text());
            if (parsed?.error) return parsed.error;
        } catch {
            /* не JSON — общий текст ниже */
        }
    }
    return errText(e, fallback);
};

const VIEW_OPTIONS = [{ value: 'all', label: 'Весь журнал' }, { value: 'phone', label: 'Без SIP' }];

function PhoneCard({ item, formatDate, onOpen }) {
    const subtitle = [item.sip_number ? `SIP ${item.sip_number}` : '', item.department].filter(Boolean).join(' · ');
    const device = [item.machine, item.version ? `iCORE Phone ${item.version}` : ''].filter(Boolean).join(' · ');
    return (
        <div className={`${iosCard} px-4 py-3.5`}>
            <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                    <div className="truncate text-[15px] font-semibold text-slate-900">{item.name || `Сотрудник ${item.user_id}`}</div>
                    {subtitle && <div className="mt-0.5 truncate text-[12.5px] text-slate-500">{subtitle}</div>}
                    <p className="mt-1.5 text-[12px] text-slate-400 tabular-nums">
                        {device}{device ? ' · ' : ''}выгрузка {formatDate(item.last_received_at)}
                    </p>
                </div>
                <button type="button" onClick={() => onOpen(item)} className={`${iosBtnSecondary} shrink-0`}>
                    Журнал
                </button>
            </div>
        </div>
    );
}

export default function PhoneDiagPanel({ base, headers, formatDate }) {
    const [items, setItems] = useState([]);
    const [meta, setMeta] = useState({ retention_days: 7, interval_s: 300, enabled: true });
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState('');
    const [query, setQuery] = useState('');
    const [person, setPerson] = useState(null);
    const [days, setDays] = useState(null);
    const [view, setView] = useState('all');
    const [downloading, setDownloading] = useState('');

    const toast = (text, type = 'success') => {
        if (typeof window !== 'undefined' && typeof window.showToast === 'function') window.showToast(text, type);
    };

    const load = useCallback(async () => {
        setError('');
        try {
            const response = await axios.get(`${base}/api/admin/phone-diag/phones`, { headers });
            setItems(Array.isArray(response.data?.items) ? response.data.items : []);
            setMeta({
                retention_days: Number(response.data?.retention_days) || 7,
                interval_s: Number(response.data?.interval_s) || 300,
                enabled: response.data?.enabled !== false
            });
        } catch (e) {
            setError(errText(e, 'Список не загрузился'));
        } finally {
            setLoading(false);
        }
    }, [base, headers]);

    useEffect(() => { load(); }, [load]);

    const found = useMemo(() => items.filter((item) => phoneMatches(item, query)), [items, query]);

    const open = async (item) => {
        setPerson(item);
        setDays(null);
        try {
            const response = await axios.get(`${base}/api/admin/phone-diag/days`, {
                headers, params: { user_id: item.user_id }
            });
            setDays(Array.isArray(response.data?.days) ? response.data.days : []);
        } catch (e) {
            setPerson(null);
            toast(errText(e, 'Дни журнала не загрузились'), 'error');
        }
    };

    const download = async (day) => {
        if (!person || downloading) return;
        setDownloading(day.date);
        try {
            const query = logQuery({ userId: person.user_id, date: day.date, withoutSip: view === 'phone' });
            const response = await axios.get(`${base}/api/admin/phone-diag/log?${query}`, {
                headers, responseType: 'blob'
            });
            const url = URL.createObjectURL(response.data);
            const link = document.createElement('a');
            link.href = url;
            link.download = fileNameFromDisposition(response.headers?.['content-disposition'],
                `icore-diag-${person.sip_number || person.user_id}-${day.date}${view === 'phone' ? '-phone' : ''}.log`);
            document.body.appendChild(link);
            link.click();
            link.remove();
            setTimeout(() => URL.revokeObjectURL(url), 1000);
        } catch (e) {
            toast(await blobErrText(e, 'Журнал не скачался'), 'error');
        } finally {
            setDownloading('');
        }
    };

    const minutes = Math.max(1, Math.round(meta.interval_s / 60));

    return (
        <div className="space-y-4">
            <div>
                <h2 className="flex items-center gap-1.5 text-xl font-semibold tracking-tight text-gray-900">
                    Журналы телефонов
                    <IosHint text={`iCORE Phone 3.22.72 и новее сам присылает свой журнал раз в ${minutes} мин. и при выходе, сервер хранит его ${meta.retention_days} дн. В журнале номера клиентов, поэтому он открыт только суперадминам.`} />
                </h2>
                <p className="mt-0.5 text-sm text-gray-400 tabular-nums">
                    {meta.enabled ? `${items.length} с журналом за ${meta.retention_days} дн.` : 'Выгрузка журналов выключена на сервере'}
                </p>
            </div>

            <input
                type="search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="ФИО, логин или номер SIP"
                className={iosInput}
            />

            {error && <p className="text-[13px] text-rose-600">{error}</p>}
            {!loading && !error && items.length === 0 && (
                <div className={`${iosCard} px-4 py-6 text-center text-[13.5px] text-slate-500`}>
                    Пока ни один телефон не прислал журнал.
                </div>
            )}
            {!loading && items.length > 0 && found.length === 0 && (
                <p className="px-1 text-[13px] text-slate-400">Никого не нашлось</p>
            )}

            {found.length > 0 && (
                <div className="space-y-2.5">
                    {found.map((item) => (
                        <PhoneCard key={item.user_id} item={item} formatDate={formatDate} onOpen={open} />
                    ))}
                </div>
            )}

            <IosModal
                open={!!person}
                onClose={() => { if (!downloading) setPerson(null); }}
                title={person?.name || 'Журнал телефона'}
                subtitle={[person?.sip_number ? `SIP ${person.sip_number}` : '', person?.machine].filter(Boolean).join(' · ')}
                sizeKey={days ? 'ready' : 'loading'}
            >
                <div className="space-y-3">
                    <div className="flex items-center gap-2">
                        <IosSegmented ariaLabel="Что скачать" value={view} onChange={setView} options={VIEW_OPTIONS} size="sm" />
                        <IosHint text="«Без SIP» — только строки телефона: статусы, звонки, отказы, регистрация. Дампы SIP-сообщений (почти весь объём) убраны." />
                    </div>
                    {!days && <p className="px-1 text-[13px] text-slate-400">Загрузка…</p>}
                    {days && days.length === 0 && (
                        <p className="px-1 text-[13px] text-slate-400">Журнала за последние дни нет</p>
                    )}
                    {days && days.length > 0 && (
                        <ul className="divide-y divide-slate-100 overflow-hidden rounded-xl ring-1 ring-slate-200/70">
                            {days.map((day) => (
                                <li key={day.date} className="flex items-center justify-between gap-3 px-3.5 py-2.5">
                                    <span className="min-w-0">
                                        <span className="block truncate text-[14px] font-medium text-slate-900">{dayLabel(day.date)}</span>
                                        <span className="block truncate text-[12px] text-slate-500 tabular-nums">
                                            {[timeRange(day.first_line_at, day.last_line_at), formatBytes(day.raw_bytes),
                                                (day.machines || []).join(', ')].filter(Boolean).join(' · ')}
                                        </span>
                                    </span>
                                    <button
                                        type="button"
                                        onClick={() => download(day)}
                                        disabled={!!downloading}
                                        className="shrink-0 text-[13px] font-semibold text-blue-600 transition hover:text-blue-700 disabled:opacity-40"
                                    >
                                        {downloading === day.date ? 'Скачиваем…' : 'Скачать'}
                                    </button>
                                </li>
                            ))}
                        </ul>
                    )}
                </div>
            </IosModal>
        </div>
    );
}
