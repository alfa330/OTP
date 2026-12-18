/* Карточка клиента «Запросов КЦ» в «Чатах Тез» (владелец, 18.12.2026: «так же как у линии нужно что бы
 * по номеру подтягивалась карточка с возможностью создавать запросы и т.д (весь функционал запросов)»).
 *
 * Та же карточка, что открывает телефон на звонке (client_card_embed/): аккаунты Тез по номеру чата,
 * выбор или ссылка на аккаунт, «Аккаунта нет», причины, комментарий, «Сохранить», запрос в другой
 * отдел, прошлые обращения и вкладка «Запросы». Разница одна: обращение заводит открытый чат, а не
 * звонок (POST /api/client_cards/phone/chats, вид «Чат») — без гудков, разговора и постобработки.
 * Открыл чат и ничего не записал — обращение не состоялось: сервер не пускает его в журнал и отчёт.
 *
 * Номер — из чата (contactPhone, у WhatsApp и сам chatId). Карточка закрыта тем же QR, что и чаты
 * оператора (sensitive_data_unlocked), поэтому своего экрана QR у панели нет: открыта переписка —
 * открыта и карточка. Не включена отделу или человеку — так и пишем, как телефон.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Copy, IdCard, Loader2, RefreshCw, X } from 'lucide-react';

import { IosSegmented, iosBtnSecondary, iosCard } from '../ui/ios';
import CallCard from '../../client_card_embed/CallCard';
import HistoryTab from '../../client_card_embed/HistoryTab';
import RequestsPanel from './RequestsPanel';
import { createCardsApi } from './cardsApi';
import { autoAccountId, autoPickWaitsForTez, errorText, pickBeforeTez, topicsOfAudience, topicsPayload } from './cardRules';

// Состояние для экрана: причины, адресаты, лимиты — одно на вкладку, а не на каждый открытый чат.
const bootCache = { key: '', promise: null, data: null };

const phoneOf = (chat) => {
    const digits = String(chat?.contactPhone || chat?.chatId || '').replace(/\D+/g, '');
    return digits.length >= 10 ? digits : '';
};

function PanelNotice({ title, text = '', onRetry = null, busy = false }) {
    return (
        <div className={`${iosCard} mx-3.5 mt-3.5 px-4 py-5 text-center`}>
            <div className="mx-auto grid h-11 w-11 place-items-center rounded-2xl bg-slate-100 text-slate-500">
                {busy ? <Loader2 size={20} className="animate-spin" aria-hidden="true" /> : <IdCard size={20} aria-hidden="true" />}
            </div>
            <div className="mt-2.5 text-[14.5px] font-semibold text-slate-900">{title}</div>
            {text && <p className="mt-1 text-[12.5px] leading-relaxed text-slate-500">{text}</p>}
            {onRetry && (
                <button type="button" onClick={onRetry} className={`${iosBtnSecondary} mt-3`}>
                    <RefreshCw size={14} /> Повторить
                </button>
            )}
        </div>
    );
}

export default function ChatClientCard({ apiBaseUrl, headers, chat, account, showToast, onClose }) {
    const headersRef = useRef(headers);
    headersRef.current = headers;
    const api = useMemo(() => createCardsApi(apiBaseUrl, () => {
        const value = headersRef.current;
        return (typeof value === 'function' ? value() : value) || {};
    }), [apiBaseUrl]);
    const toast = useCallback((message, kind = 'info') => showToast?.(message, kind), [showToast]);

    const [boot, setBoot] = useState(bootCache.key === apiBaseUrl ? bootCache.data : null);
    const [phase, setPhase] = useState(boot ? 'ready' : 'checking');   // checking | ready | disabled | error
    const [current, setCurrent] = useState(null);                          // { bundle, draftKey }
    const [opening, setOpening] = useState(false);
    const [failure, setFailure] = useState('');
    const [tezPending, setTezPending] = useState(false);
    const [tab, setTab] = useState('card');
    const [historyCount, setHistoryCount] = useState(null);
    const [focusRequest, setFocusRequest] = useState(null);
    const [attempt, setAttempt] = useState(0);
    const currentRef = useRef(current);
    currentRef.current = current;
    const bootRef = useRef(boot);
    bootRef.current = boot;

    const phone = phoneOf(chat);
    const chatKey = chat ? `${account}:${chat.channelId}:${chat.chatId}` : '';
    const chatKeyRef = useRef(chatKey);
    chatKeyRef.current = chatKey;

    useEffect(() => {
        let cancelled = false;
        if (bootCache.key !== apiBaseUrl || !bootCache.promise || attempt) {
            bootCache.key = apiBaseUrl;
            bootCache.data = null;
            // chat: 1 — отдел переписки (Тез КЦ): так карточка открыта и супер-админу, и главе отдела.
            bootCache.promise = api.phoneState({ chat: 1 }).then(({ data }) => { bootCache.data = data; return data; });
            bootCache.promise.catch(() => { bootCache.promise = null; });
        }
        bootCache.promise.then((data) => {
            if (cancelled) return;
            setBoot(data);
            setPhase(data?.enabled ? 'ready' : 'disabled');
        }).catch((error) => {
            if (cancelled) return;
            const status = error?.response?.status;
            setPhase(status === 403 || status === 404 ? 'disabled' : 'error');
        });
        return () => { cancelled = true; };
    }, [api, apiBaseUrl, attempt]);

    /* Ответ сервера по карточке — на экран, если он про карточку этого чата. Ответ по прошлому чату
       (оператор уже в другом) не применяем: он вернул бы на экран чужую карточку. */
    const applyBundle = useCallback((data, extra = {}) => {
        if (!data?.card) return;
        setCurrent((prev) => {
            const same = Boolean(prev) && prev.bundle.card.id === data.card.id;
            if (!same && !extra.replace) return prev;
            const tez = data.tez || (same ? prev.bundle.tez : undefined);
            return { draftKey: ((same && prev.draftKey) || 0) + (extra.remount ? 1 : 0), bundle: { ...data, tez } };
        });
    }, []);

    const autoPick = useCallback(async (data) => {
        const accountId = autoAccountId(data.card, data.accounts);
        if (!accountId) return data;
        try {
            const { data: picked } = await api.chooseAccount(data.card.id, accountId, { auto: true });
            applyBundle(picked);
            return picked;
        } catch {
            return data;
        }
    }, [api, applyBundle]);

    const lookupTez = useCallback((cardId, deferred = false) => {
        setTezPending(cardId);
        return api.lookup(cardId)
            .then(({ data: looked }) => { applyBundle(looked); return autoPick(looked); })
            .catch(() => {
                const shown = currentRef.current?.bundle;
                return deferred && shown?.card?.id === cardId ? autoPick(shown) : null;
            })
            .finally(() => setTezPending((prev) => (prev === cardId ? false : prev)));
    }, [api, applyBundle, autoPick]);

    const openChatCard = useCallback(async () => {
        if (!phone || !chatKey) return;
        const key = chatKey;
        setOpening(true);
        setFailure('');
        try {
            const { data } = await api.openChatCard({ phone, chat_key: key });
            if (chatKeyRef.current !== key) return;
            setHistoryCount(null);
            applyBundle(data, { replace: true });
            const deferred = autoPickWaitsForTez(bootRef.current);
            const latest = pickBeforeTez(bootRef.current, data.card, data.accounts) ? await autoPick(data) : data;
            if (chatKeyRef.current === key && latest?.card?.status === 'open') lookupTez(latest.card.id, deferred);
        } catch (error) {
            if (chatKeyRef.current !== key) return;
            const code = error?.response?.data?.code;
            if (code === 'CLIENT_CARDS_CLOSED' || code === 'CARD_DISABLED' || error?.response?.status === 403) {
                setPhase('disabled');
            }
            setFailure(errorText(error, 'Карточка не открылась'));
        } finally {
            if (chatKeyRef.current === key) setOpening(false);
        }
    }, [api, applyBundle, autoPick, chatKey, lookupTez, phone]);

    // Другой чат — его карточка: прежняя незаконченная или новая (сервер решает сам).
    useEffect(() => {
        setCurrent(null);
        setTab('card');
        setFocusRequest(null);
        if (phase === 'ready' && phone) openChatCard();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [chatKey, phase]);

    /* Сохранили — обращение закрыто; следующее по этому же чату заводится сразу: переписка
       продолжается, и новая причина — уже новое обращение. */
    const onCompleted = useCallback(() => {
        toast('Обращение сохранено', 'success');
        openChatCard();
    }, [openChatCard, toast]);

    const openExternal = useCallback((url) => {
        if (url) window.open(url, '_blank', 'noopener');
    }, []);

    const continueCard = useCallback(async (picked) => {
        const now = currentRef.current;
        if (!now) return;
        const body = { parent_id: picked.id };
        const kind = now.bundle.account?.kind;
        const inherited = kind ? topicsOfAudience(picked.topics, bootRef.current?.categories, kind) : picked.topics;
        if (!now.bundle.card.topics.length && inherited.length) body.topics = topicsPayload(inherited);
        try {
            const { data } = await api.saveCard(now.bundle.card.id, body);
            applyBundle(data, { remount: true });
            setTab('card');
            toast(`Связано с обращением №${picked.id}`, 'success');
        } catch (error) {
            toast(errorText(error), 'error');
        }
    }, [api, applyBundle, toast]);

    const copyPhone = useCallback(() => {
        if (!phone || !navigator.clipboard?.writeText) return;
        navigator.clipboard.writeText(`+${phone}`).then(() => toast('Номер скопирован', 'success'))
            .catch(() => toast('Не получилось скопировать', 'error'));
    }, [phone, toast]);

    const card = current?.bundle?.card || null;
    const tabs = [
        { value: 'card', label: 'Карточка' },
        { value: 'history', label: 'Обращения', count: historyCount || undefined },
        { value: 'requests', label: 'Запросы', count: boot?.unread_requests || undefined },
    ];

    let body;
    if (!phone) {
        body = <PanelNotice title="Номера нет" text="У этого чата нет номера телефона — карточку по нему не завести." />;
    } else if (phase === 'checking') {
        body = <PanelNotice title="Открываем карточку…" busy />;
    } else if (phase === 'disabled') {
        body = <PanelNotice title="Карточка клиента вам не включена"
            text="Её включает руководитель отдела в разделе «Запросы КЦ» → «Настройки»." />;
    } else if (phase === 'error') {
        body = <PanelNotice title="Нет связи с порталом" onRetry={() => setAttempt((value) => value + 1)} />;
    } else if (tab === 'card') {
        body = card ? (
            <div className="px-3.5 pb-6 pt-3.5">
                <CallCard key={`${card.id}:${current.draftKey || 0}`} api={api} bundle={current.bundle} boot={boot}
                    toast={toast} onBundle={applyBundle} onCompleted={onCompleted}
                    onOpenExternal={openExternal} tezPending={tezPending === card.id}
                    onRetryTez={() => lookupTez(card.id)}
                    onOpenRequest={(id) => { setFocusRequest(id); setTab('requests'); }} />
            </div>
        ) : failure ? (
            <PanelNotice title={failure} onRetry={openChatCard} busy={opening} />
        ) : (
            <PanelNotice title="Открываем карточку…" busy />
        );
    } else if (tab === 'history') {
        body = (
            <div className="px-3.5 py-3.5">
                <HistoryTab api={api} card={card} toast={toast} onContinue={continueCard}
                    onCount={(count, more) => setHistoryCount(more ? count + 1 : count)}
                    onOpenRequest={(id) => { setFocusRequest(id); setTab('requests'); }} />
            </div>
        );
    } else {
        body = (
            <div className="h-full bg-white">
                <RequestsPanel api={api} toast={toast} limits={boot?.limits}
                    userId={boot?.user?.id} stages={boot?.request_stages || []} categories={boot?.categories || []}
                    focusRequestId={focusRequest} onFocusHandled={() => setFocusRequest(null)}
                    onUnread={(count) => setBoot((prev) => (prev && prev.unread_requests !== count
                        ? { ...prev, unread_requests: count } : prev))} />
            </div>
        );
    }

    return (
        <aside aria-label="Карточка клиента" data-testid="tez-client-card-panel"
            onKeyDown={(event) => { if (event.key === 'Escape' && event.currentTarget === event.target) onClose?.(); }}
            className="absolute inset-y-0 right-0 z-30 flex w-full flex-col border-l border-slate-200/70 bg-slate-50 shadow-[-12px_0_32px_rgba(15,23,42,0.10)] motion-safe:animate-push-in sm:w-[400px] xl:static xl:z-auto xl:shrink-0 xl:shadow-none">
            <div className="flex items-start gap-3 border-b border-slate-200/70 bg-white/80 px-4 pb-2.5 pt-3">
                <div className="min-w-0 flex-1">
                    <div className="text-[15px] font-semibold text-slate-900">Карточка клиента</div>
                    {phone && (
                        <button type="button" onClick={copyPhone} title="Скопировать номер"
                            className="group mt-0.5 flex items-center gap-1.5 text-[12.5px] tabular-nums text-slate-500">
                            +{phone} <Copy size={11} className="text-slate-300 group-hover:text-slate-500" aria-hidden="true" />
                        </button>
                    )}
                </div>
                <button type="button" onClick={onClose} aria-label="Закрыть карточку"
                    className="grid h-8 w-8 shrink-0 place-items-center rounded-lg text-slate-400 hover:bg-slate-100 hover:text-slate-600">
                    <X size={15} aria-hidden="true" />
                </button>
            </div>
            {phase === 'ready' && phone && (
                <div className="border-b border-slate-200/70 bg-white/80 px-3 pb-2.5 pt-1">
                    <IosSegmented value={tab} options={tabs} onChange={setTab} stretch slide ariaLabel="Разделы карточки" />
                </div>
            )}
            <div className={`thin-scroll min-h-0 flex-1 ${tab === 'requests' && phase === 'ready' ? '' : 'overflow-y-auto'}`}>
                {body}
            </div>
        </aside>
    );
}
