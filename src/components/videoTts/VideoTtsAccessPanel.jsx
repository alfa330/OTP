import React, { useCallback, useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import { IosHint, IosModal, iosBtnGhost, iosBtnPrimary, iosBtnSecondary, iosCard, iosInput } from '../ui/ios';
import { plural, roleLabel } from '../sessions/userAgent';
import { roleTitle } from '../news/newsShared';

/**
 * Вкладка «Видеоролики» раздела «Сессии»: кому открыта озвучка роликов MCP «Видеоролики iCORE» (video_tts/).
 *
 * Владелец, 30.11.2026: «в айкор сделать админ панель где можно суперадминам выдавать доступы к данному
 * эндпоинты», «лимит 1 доллар это в день». Озвучка открыта тем, кому её выдал суперадмин, и самим
 * суперадминам. Забрать доступ — значит и закрыть уже выданные входы MCP: сервер делает это сразу.
 *
 * Только суперадмину: вкладку показывает SessionsPanel (App.jsx), ручки /api/admin/video-tts отвечают остальным 403.
 */

const errText = (e, fallback) => e?.response?.data?.error || e?.message || fallback;

/* «$1», «$0,0123» — как пишут суммы в портале. */
const usd = (value, digits = 4) => {
    const amount = Number(value) || 0;
    if (Number.isInteger(amount)) return `$${amount}`;
    return `$${amount.toFixed(digits).replace(/0+$/, '').replace(/\.$/, '').replace('.', ',')}`;
};

const collator = new Intl.Collator('ru', { sensitivity: 'base' });
/* «Тренер», «Оператор» — общие названия ролей портала (news/newsShared.js), с заглавной. */
const roleText = (role) => {
    const text = roleTitle(role) || roleLabel(role);
    return text && text !== '—' ? text[0].toUpperCase() + text.slice(1) : '';
};
const byName = (a, b) => collator.compare(a.name || '', b.name || '');

function PersonCard({ item, limit, formatDate, onRevoke }) {
    const subtitle = [roleText(item.role), item.department].filter(Boolean).join(' · ');
    const used = Number(item.spent_today_usd) > 0;
    return (
        <div className={`${iosCard} px-4 py-3.5`}>
            <div className="flex items-start justify-between gap-3">
                <div className="min-w-0">
                    <div className="truncate text-[15px] font-semibold text-slate-900">{item.name}</div>
                    {subtitle && <div className="mt-0.5 truncate text-[12.5px] text-slate-500">{subtitle}</div>}
                    <p className="mt-1.5 text-[12.5px] text-slate-600 tabular-nums">
                        Сегодня {used ? usd(item.spent_today_usd) : '$0'} из {usd(limit)}
                        {Number(item.spent_30d_usd) > 0 && ` · за 30 дней ${usd(item.spent_30d_usd)}`}
                        {item.videos_30d > 0 && ` · ${item.videos_30d} ${plural(item.videos_30d, 'ролик', 'ролика', 'роликов')}`}
                    </p>
                    <p className="mt-0.5 text-[12px] text-slate-400">
                        Выдал{item.granted_by ? ` ${item.granted_by}` : ''} {formatDate(item.granted_at)}
                        {item.last_used_at ? ` · озвучка ${formatDate(item.last_used_at)}` : ''}
                    </p>
                </div>
                <button type="button" onClick={() => onRevoke(item)} className={`${iosBtnGhost} shrink-0`}>
                    Забрать
                </button>
            </div>
        </div>
    );
}

export default function VideoTtsAccessPanel({ base, headers, formatDate }) {
    const [items, setItems] = useState([]);
    const [limit, setLimit] = useState(1);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState('');
    const [granting, setGranting] = useState(false);
    const [candidates, setCandidates] = useState(null);
    const [query, setQuery] = useState('');
    const [busy, setBusy] = useState(false);
    const [revoking, setRevoking] = useState(null);

    const toast = (text, type = 'success') => {
        if (typeof window !== 'undefined' && typeof window.showToast === 'function') window.showToast(text, type);
    };

    const load = useCallback(async () => {
        setError('');
        try {
            const response = await axios.get(`${base}/api/admin/video-tts/access`, { headers });
            setItems(Array.isArray(response.data?.items) ? response.data.items : []);
            setLimit(Number(response.data?.daily_limit_usd) || 1);
        } catch (e) {
            setError(errText(e, 'Список не загрузился'));
        } finally {
            setLoading(false);
        }
    }, [base, headers]);

    useEffect(() => { load(); }, [load]);

    const openGrant = async () => {
        setQuery('');
        setCandidates(null);
        setGranting(true);
        try {
            const response = await axios.get(`${base}/api/admin/video-tts/candidates`, { headers });
            setCandidates((Array.isArray(response.data?.items) ? response.data.items : []).sort(byName));
        } catch (e) {
            setGranting(false);
            toast(errText(e, 'Список сотрудников не загрузился'), 'error');
        }
    };

    const found = useMemo(() => {
        if (!candidates) return [];
        const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
        const list = words.length
            ? candidates.filter((person) => {
                const hay = `${person.name || ''} ${roleText(person.role)} ${person.department || ''}`.toLowerCase();
                return words.every((word) => hay.includes(word));
            })
            : candidates;
        return list.slice(0, 50);
    }, [candidates, query]);

    const grant = async (person) => {
        if (busy) return;
        setBusy(true);
        try {
            await axios.post(`${base}/api/admin/video-tts/access`, { user_id: person.user_id }, { headers });
            toast(`Доступ выдан: ${person.name}`);
            setGranting(false);
            load();
        } catch (e) {
            toast(errText(e, 'Доступ не выдан'), 'error');
        } finally {
            setBusy(false);
        }
    };

    const revoke = async () => {
        const person = revoking;
        if (!person || busy) return;
        setBusy(true);
        try {
            await axios.delete(`${base}/api/admin/video-tts/access/${person.user_id}`, { headers });
            toast(`Доступ забран: ${person.name}`);
            setRevoking(null);
            load();
        } catch (e) {
            toast(errText(e, 'Доступ не забран'), 'error');
        } finally {
            setBusy(false);
        }
    };

    const sorted = useMemo(() => [...items].sort(byName), [items]);

    return (
        <div className="space-y-4">
            <div className="flex items-start justify-between gap-4">
                <div>
                    <h2 className="flex items-center gap-1.5 text-xl font-semibold tracking-tight text-gray-900">
                        Видеоролики
                        <IosHint text={`Озвучка обучающих роликов из Claude (MCP «Видеоролики iCORE»). Лимит — ${usd(limit)} в день на человека, сутки по Алматы. Суперадминам доступ не нужен.`} />
                    </h2>
                    <p className="mt-0.5 text-sm text-gray-400 tabular-nums">
                        {items.length} {plural(items.length, 'человек', 'человека', 'человек')} с доступом · {usd(limit)} в день
                    </p>
                </div>
                <button type="button" onClick={openGrant} className={`${iosBtnPrimary} shrink-0`}>
                    Выдать доступ
                </button>
            </div>

            {error && <p className="text-[13px] text-rose-600">{error}</p>}
            {!loading && !error && items.length === 0 && (
                <div className={`${iosCard} px-4 py-6 text-center text-[13.5px] text-slate-500`}>
                    Доступ пока никому не выдан.
                </div>
            )}

            {sorted.length > 0 && (
                <div className="space-y-2.5">
                    {sorted.map((item) => (
                        <PersonCard key={item.user_id} item={item} limit={limit} formatDate={formatDate} onRevoke={setRevoking} />
                    ))}
                </div>
            )}

            <IosModal
                open={granting}
                onClose={() => { if (!busy) setGranting(false); }}
                title="Выдать доступ"
                subtitle="Озвучка роликов из Claude"
                sizeKey={candidates ? 'ready' : 'loading'}
            >
                <div className="space-y-3">
                    <input
                        type="search"
                        value={query}
                        onChange={(event) => setQuery(event.target.value)}
                        placeholder="ФИО, роль или отдел"
                        className={iosInput}
                        autoFocus
                    />
                    {!candidates && <p className="px-1 text-[13px] text-slate-400">Загрузка…</p>}
                    {candidates && found.length === 0 && (
                        <p className="px-1 text-[13px] text-slate-400">Никого не нашлось</p>
                    )}
                    {found.length > 0 && (
                        <ul className="divide-y divide-slate-100 overflow-hidden rounded-xl ring-1 ring-slate-200/70">
                            {found.map((person) => (
                                <li key={person.user_id}>
                                    <button
                                        type="button"
                                        onClick={() => grant(person)}
                                        disabled={busy}
                                        className="flex w-full items-center justify-between gap-3 px-3.5 py-2.5 text-left transition hover:bg-slate-50 disabled:opacity-50"
                                    >
                                        <span className="min-w-0">
                                            <span className="block truncate text-[14px] font-medium text-slate-900">{person.name}</span>
                                            <span className="block truncate text-[12px] text-slate-500">
                                                {[roleText(person.role), person.department].filter(Boolean).join(' · ')}
                                            </span>
                                        </span>
                                        <span className="shrink-0 text-[13px] font-semibold text-blue-600">Выдать</span>
                                    </button>
                                </li>
                            ))}
                        </ul>
                    )}
                </div>
            </IosModal>

            <IosModal
                open={!!revoking}
                onClose={() => { if (!busy) setRevoking(null); }}
                title="Забрать доступ"
                subtitle={revoking?.name || ''}
                footer={(
                    <div className="flex justify-end gap-2">
                        <button type="button" onClick={() => setRevoking(null)} className={iosBtnSecondary} disabled={busy}>Отмена</button>
                        <button type="button" onClick={revoke} className={iosBtnPrimary} disabled={busy}>Забрать</button>
                    </div>
                )}
            >
                <p className="text-[13.5px] leading-relaxed text-slate-600">
                    Озвучка роликов закроется сразу, вход в Claude тоже.
                </p>
            </IosModal>
        </div>
    );
}
