import React, { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import {
    AlertCircle, AlertTriangle, ArrowLeft, Bot, Check, Copy, ExternalLink, Headset, Languages, Loader2,
    MessagesSquare, Search, Send, Sparkles, Undo2, X,
} from 'lucide-react';
import CustomSelect from '../ui/CustomSelect';
import { APPLE_FONT, iosBtnPrimary, iosInput } from '../ui/ios';
import ChatWallpaperLayer from '../wazzup/ChatWallpaperLayer';
import SyntonyThread from './SyntonyThread';
import {
    DEFAULT_TAB, NOTIFICATIONS_TAB, POLL_MS, SEARCH_DEBOUNCE_MS, TABS, absolutizeMessages, chatBanner,
    emptyText, initials, listQuery, listTime, ownerLabel, phoneText, readSeen, replyPhones, tabAlert,
    writeSeen,
} from './inboxRules';
// Вид окна — как у «Архивных чатов»: лента, темы и обои «Кастомизации» (SyntonyView.jsx).
import '../wazzup/chatThread.css';
import '../wazzup/chatThemes.css';
import '../wazzup/chatWallpaper.css';

/*
 * «Чаты Syntony» своим экраном iCORE (IC-358, решение владельца 04.12.2026: «свой экран + ответ
 * окном Syntony»; «расположение деталей как в Syntony, но стиль наш, аккуратно, в стиле iOS/macOS»).
 *
 * Слева — как у оператора в Syntony: поиск, «Все парки / Все операторы», восемь вкладок с
 * числами (семь Syntony и «Уведомления») и список. Справа — шапка чата, полоса «кто ведёт»,
 * переписка и поле ответа с переводом на русский, на казахский и перефразом — тот же ИИ, что в
 * бывших «Чатах ОП».
 *
 * ВИД ОКНА — КАК У «АРХИВНЫХ ЧАТОВ» (владелец 07.12.2026: «сделай чат в таком стиле… так же
 * можно ли добавить возможность ставить обои как и в чатах оп… перенести полностью»): лента
 * SyntonyThread — их разметка и классы, а окно носит их структурные классы (wz-columns,
 * wz-contact-list, wz-contact-row, wz-chat-pane), по которым ложатся темы и обои. Тему и обои
 * выбирает человек в «Кастомизации» в строке раздела (SyntonyView), настройка — та же, что в
 * «Архивных чатах»: тема — в этом браузере, обои — на сервере (wazzup/appearance.py).
 *
 * ОТВЕТ — ОКНОМ SYNTONY. Ключ iCORE переписку только читает; «Ответить в Syntony» копирует
 * готовый текст и открывает поверх экрана окно Syntony этого чата (по номеру водителя): там
 * оператор берёт чат, вставляет текст (⌘V) и отправляет. Окно держит хозяин раздела
 * (SyntonyView, onOpenWindow): тот же лист открывает и кнопка статуса в строке раздела.
 *
 * Данные — своя база (вебхук Syntony за 10–20 секунд и сторож API раз в 3 минуты): список
 * переспрашивается раз в 15 секунд, пока раздел на экране и вкладка браузера видна.
 */

const drafts = new Map();

const requestHeaders = (withAccessTokenHeader) => (withAccessTokenHeader ? withAccessTokenHeader() : {});

const ErrorState = ({ text, onRetry }) => (
    <div className="flex h-full min-h-[240px] items-center justify-center px-6" role="alert">
        <div className="flex max-w-sm flex-col items-center text-center">
            <span className="grid h-12 w-12 place-items-center rounded-2xl bg-slate-100 text-slate-400">
                <AlertCircle size={22} aria-hidden="true" />
            </span>
            <p className="mt-3 text-[14px] leading-relaxed text-slate-700">{text}</p>
            {onRetry && (
                <button type="button" onClick={onRetry} className={`${iosBtnPrimary} mt-4 !py-2`}>
                    Повторить
                </button>
            )}
        </div>
    </div>
);

/* Восемь вкладок сеткой 4×2, как у Syntony. Выбранная — мягкой голубой заливкой. */
const TabGrid = memo(({ tab, counts, onTab }) => (
    <div role="tablist" aria-label="Вкладки чатов" className="grid grid-cols-4 gap-1">
        {TABS.map((item) => {
            const selected = item.key === tab;
            const count = counts?.[item.key];
            const alert = tabAlert(item.key, count);
            return (
                <button
                    key={item.key}
                    type="button"
                    role="tab"
                    aria-selected={selected}
                    onClick={() => onTab(item.key)}
                    className={`flex min-w-0 flex-col items-center rounded-xl px-1 py-1.5 transition active:scale-[0.97] ${
                        selected ? 'bg-blue-50 ring-1 ring-blue-200' : 'hover:bg-slate-100/80'}`}
                >
                    <span className={`text-[16px] font-semibold leading-5 tabular-nums ${
                        alert ? 'text-rose-600' : selected ? 'text-blue-700' : 'text-slate-800'}`}>
                        {count ?? '–'}
                    </span>
                    <span className={`mt-0.5 w-full truncate text-center text-[10.5px] leading-4 ${
                        selected ? 'text-blue-700/90' : 'text-slate-500'}`}>
                        {item.label}
                    </span>
                </button>
            );
        })}
    </div>
));
TabGrid.displayName = 'TabGrid';

const PreviewIcon = ({ from }) => {
    if (from === 'ai') return <Bot size={12} className="mt-[3px] shrink-0 text-slate-400" aria-label="ИИ" />;
    if (from === 'operator') return <Headset size={12} className="mt-[3px] shrink-0 text-slate-400" aria-label="Сотрудник" />;
    return null;
};

const ChatRow = memo(({ chat, selected, nowIso, myIds, onOpen }) => {
    const owner = ownerLabel(chat, myIds);
    const waitingOperator = chat.status === 'active' && chat.kind !== 'user' && chat.handoff === 'open';
    return (
        <button
            type="button"
            onClick={() => onOpen(chat.id)}
            aria-current={selected || undefined}
            className={`wz-contact-row block w-full rounded-xl px-3 py-2.5 text-left transition ${
                selected ? 'bg-blue-50 ring-1 ring-blue-200' : 'hover:bg-slate-50'}`}
        >
            <div className="flex items-baseline justify-between gap-2">
                <span className="truncate text-[14px] font-semibold text-slate-900">{chat.name}</span>
                <span className="shrink-0 text-[11.5px] tabular-nums text-slate-400">
                    {listTime(chat.status === 'closed' ? chat.closed_at || chat.last_at : chat.last_at, nowIso)}
                </span>
            </div>
            <div className="mt-0.5 flex items-start justify-between gap-2">
                <span className="flex min-w-0 items-start gap-1">
                    <PreviewIcon from={chat.preview_from} />
                    <span className="truncate text-[13px] text-slate-600">{chat.preview || ' '}</span>
                </span>
                {chat.unanswered > 0 && chat.status === 'active' && (
                    <span className="grid h-5 min-w-5 shrink-0 place-items-center rounded-full bg-blue-500 px-1.5 text-[11px] font-semibold tabular-nums text-white"
                        aria-label={`Без ответа: ${chat.unanswered}`}>
                        {chat.unanswered}
                    </span>
                )}
            </div>
            <div className="mt-1 flex min-w-0 items-center gap-1.5 text-[11.5px] text-slate-400">
                {chat.park && <span className="truncate">{chat.park}</span>}
                {chat.park && owner && <span aria-hidden="true">·</span>}
                <span className={`shrink-0 truncate ${waitingOperator ? 'font-medium text-amber-600' : ''}`}>{owner}</span>
            </div>
        </button>
    );
});
ChatRow.displayName = 'ChatRow';

const NoticeRow = memo(({ item, selected, nowIso, onOpen }) => {
    const handoff = item.kind === 'handoff';
    return (
        <button
            type="button"
            onClick={() => onOpen(item.conversation_id, item.id)}
            aria-current={selected || undefined}
            className={`wz-contact-row block w-full rounded-xl px-3 py-2.5 text-left transition ${
                selected ? 'bg-blue-50 ring-1 ring-blue-200' : 'hover:bg-slate-50'}`}
        >
            <div className="flex items-start gap-2.5">
                <span className={`mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-full ${
                    handoff ? 'bg-slate-100 text-slate-500' : 'bg-rose-50 text-rose-500'}`}>
                    {handoff ? <Bot size={14} aria-hidden="true" /> : <AlertTriangle size={14} aria-hidden="true" />}
                </span>
                <span className="min-w-0 flex-1">
                    <span className="flex items-baseline justify-between gap-2">
                        <span className="truncate text-[13.5px] font-semibold text-slate-900">
                            {handoff ? 'ИИ передал чат' : 'Не доставлено'}
                            <span className="font-normal text-slate-500"> · {item.name}</span>
                        </span>
                        <span className="shrink-0 text-[11.5px] tabular-nums text-slate-400">{listTime(item.at, nowIso)}</span>
                    </span>
                    {(handoff ? item.summary || item.reason : item.reason) && (
                        <span className="mt-0.5 line-clamp-2 block text-[12.5px] leading-snug text-slate-600">
                            {handoff ? (item.summary || item.reason) : item.reason}
                        </span>
                    )}
                    <span className="mt-1 flex min-w-0 items-center gap-1.5 text-[11.5px] text-slate-400">
                        {item.park && <span className="truncate">{item.park}</span>}
                        {handoff && (
                            <>
                                {item.park && <span aria-hidden="true">·</span>}
                                <span className={`truncate ${item.taken ? '' : 'font-medium text-amber-600'}`}>
                                    {item.taken ? (item.operator ? `Ведёт ${item.operator}` : 'Брали в работу') : 'Ждёт оператора'}
                                </span>
                            </>
                        )}
                        {!handoff && item.author && (
                            <>
                                {item.park && <span aria-hidden="true">·</span>}
                                <span className="truncate">{item.author}</span>
                            </>
                        )}
                    </span>
                </span>
            </div>
        </button>
    );
});
NoticeRow.displayName = 'NoticeRow';

const ASSIST_ACTIONS = [
    ['ru', 'Перевести на русский', 'RU'],
    ['kk', 'Қазақшаға аудару', 'ҚАЗ'],
];

/* Поле ответа. Черновик живёт у каждого чата свой, пока открыт портал. Перевод и перефраз
   правят текст в поле — ничего не отправляют (правило портала: ИИ не отправляет за человека). */
const ReplyComposer = ({ chatId, apiBaseUrl, withAccessTokenHeader, onReply }) => {
    const [text, setText] = useState(() => drafts.get(chatId) || '');
    const [undo, setUndo] = useState(null);
    const [busy, setBusy] = useState(null);
    const [error, setError] = useState('');
    const textareaRef = useRef(null);
    const versionRef = useRef(0);
    const abortRef = useRef(null);

    useEffect(() => () => abortRef.current?.abort(), []);

    const resize = () => {
        const area = textareaRef.current;
        if (!area) return;
        area.style.height = 'auto';
        area.style.height = `${Math.min(area.scrollHeight, 160)}px`;
    };
    useEffect(resize, [text]);

    const change = (value) => {
        versionRef.current += 1;
        setText(value);
        drafts.set(chatId, value);
        setError('');
    };

    const assist = async (action) => {
        const original = text;
        if (!original.trim() || busy) return;
        const version = versionRef.current;
        const controller = new AbortController();
        abortRef.current = controller;
        setBusy(action);
        setError('');
        try {
            const { data } = await axios.post(`${apiBaseUrl}/api/syntony/inbox/assist`,
                { account: 'op', action, text: original },
                { headers: requestHeaders(withAccessTokenHeader), signal: controller.signal, timeout: 25000 });
            // Человек правил текст, пока ИИ думал, — старый ответ его правку не перепишет.
            if (controller.signal.aborted || versionRef.current !== version) return;
            if (typeof data?.text !== 'string' || !data.text.trim()) {
                setError('Не удалось получить готовый текст. Исходное сообщение сохранено.');
                return;
            }
            change(data.text);
            setUndo(original);
            textareaRef.current?.focus();
        } catch (failure) {
            if (controller.signal.aborted || versionRef.current !== version) return;
            setError(failure?.response?.data?.error || 'Не удалось обработать текст. Попробуйте ещё раз.');
        } finally {
            if (abortRef.current === controller) abortRef.current = null;
            setBusy(null);
        }
    };

    const submit = (event) => {
        event?.preventDefault();
        if (busy) return;
        onReply(text);
    };

    const empty = !text.trim();
    // Вид — поля «Архивных чатов» (ChatPilotComposer.jsx): колонка той же ширины, что лента.
    return (
        <form onSubmit={submit} className="shrink-0 border-t border-slate-200/70 bg-white p-2.5 sm:px-4"
            data-testid="syntony-reply-composer">
            <div className="mx-auto w-full max-w-[1040px]">
                <div className="flex flex-wrap items-end gap-1.5 sm:flex-nowrap">
                    <textarea
                        ref={textareaRef}
                        value={text}
                        rows={1}
                        maxLength={4096}
                        onChange={(event) => change(event.target.value)}
                        onKeyDown={(event) => {
                            if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent?.isComposing
                                && event.keyCode !== 229) submit(event);
                        }}
                        placeholder="Сообщение…"
                        aria-label="Сообщение"
                        className="wazzup-thin-scrollbar order-first block max-h-40 min-h-10 w-full min-w-0 resize-none rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-[14.5px] leading-6 text-slate-900 outline-none placeholder:text-slate-400 focus:border-blue-400 focus:ring-2 focus:ring-blue-100 sm:order-none sm:flex-1"
                    />
                    <div className="ml-auto flex shrink-0 items-center gap-0.5">
                        {ASSIST_ACTIONS.map(([action, label, short]) => (
                            <button key={action} type="button" disabled={empty || Boolean(busy)} onClick={() => assist(action)}
                                aria-label={label} title={label}
                                className="relative flex h-10 w-9 items-start justify-center rounded-lg pt-1.5 text-slate-500 hover:bg-slate-100 hover:text-blue-600 disabled:opacity-35">
                                {busy === action ? <Loader2 size={17} className="animate-spin" /> : <Languages size={17} />}
                                <span aria-hidden="true" className="absolute bottom-0.5 text-[8px] font-semibold leading-3">{short}</span>
                            </button>
                        ))}
                        <button type="button" disabled={empty || Boolean(busy)} onClick={() => assist('rewrite')}
                            aria-label="Перефразировать" title="Перефразировать: вежливо и грамотно"
                            className="flex h-10 w-9 items-center justify-center rounded-lg text-slate-500 hover:bg-slate-100 hover:text-blue-600 disabled:opacity-35">
                            {busy === 'rewrite' ? <Loader2 size={18} className="animate-spin" /> : <Sparkles size={18} />}
                        </button>
                        {undo !== null && (
                            <button type="button" onClick={() => { change(undo); setUndo(null); }}
                                aria-label="Вернуть исходный текст" title="Вернуть исходный текст"
                                className="flex h-10 w-9 items-center justify-center rounded-lg text-slate-500 hover:bg-slate-100">
                                <Undo2 size={17} />
                            </button>
                        )}
                        <button type="submit" disabled={Boolean(busy)}
                            title={empty ? 'Открыть этот чат в окне Syntony' : 'Скопировать текст и открыть чат в окне Syntony · Enter'}
                            className="ml-1 inline-flex h-10 shrink-0 items-center justify-center gap-1.5 rounded-xl bg-blue-500 px-3 text-[12.5px] font-semibold text-white transition hover:bg-blue-600 active:scale-[0.98] disabled:opacity-50">
                            <Send size={17} aria-hidden="true" />
                            <span className="hidden lg:inline">Ответить в Syntony</span>
                            <span className="lg:hidden">Ответить</span>
                        </button>
                    </div>
                </div>
                {error && (
                    <div role="alert" className="mt-2 flex items-start gap-1.5 text-[12px] text-amber-700">
                        <AlertCircle size={14} className="mt-0.5 shrink-0" /> <span>{error}</span>
                    </div>
                )}
            </div>
        </form>
    );
};

/* Открытый чат. Лежит на полотне .wz-chat-pane (его держит SyntonyInbox вместе с обоями):
   шапка и полоса «кто ведёт» — стеклом поверх полотна, как шапка чата в «Архивных чатах». */
const ChatPane = ({ chatId, thread, myIds, onBack, onReply, onCopyPhone, copied, apiBaseUrl, withAccessTokenHeader }) => {
    const card = thread.card;
    const banner = chatBanner(card, myIds);
    const [summaryOpen, setSummaryOpen] = useState(false);
    useEffect(() => { setSummaryOpen(false); }, [chatId]);
    // «ИИ» у имени — пока чат ведёт ИИ; передал оператору — уже не ведёт.
    const aiLed = card && card.status === 'active' && card.kind !== 'user' && card.handoff?.state !== 'open';

    return (
        <section className="flex h-full min-h-0 flex-col" aria-label="Переписка">
            <header className="relative z-20 flex shrink-0 items-center gap-2.5 border-b border-slate-200/70 bg-white/85 px-3 py-2.5 backdrop-blur-xl sm:px-4">
                <button type="button" onClick={onBack} aria-label="К списку чатов"
                    className="-ml-1 grid h-9 w-9 shrink-0 place-items-center rounded-full text-blue-600 transition hover:bg-slate-100 md:hidden">
                    <ArrowLeft size={18} />
                </button>
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-slate-200 text-[13px] font-medium text-slate-600">
                    {initials(card?.name)}
                </div>
                <div className="min-w-0 flex-1">
                    <div className="flex min-w-0 items-center gap-2">
                        <span className="truncate text-[14px] font-semibold text-slate-900">{card?.name || '…'}</span>
                        {aiLed && (
                            <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-indigo-50 px-2 py-0.5 text-[11px] font-semibold text-indigo-600 ring-1 ring-indigo-100">
                                <Sparkles size={10} aria-hidden="true" /> ИИ
                            </span>
                        )}
                    </div>
                    <div className="flex min-w-0 items-center gap-1.5 text-[11px] text-slate-400">
                        {card?.phone && (
                            <button type="button" onClick={() => onCopyPhone(card.phone)} title="Скопировать номер"
                                className="inline-flex shrink-0 items-center gap-1 rounded-md tabular-nums text-slate-400 transition hover:text-blue-600">
                                {phoneText(card.phone)}
                                {copied ? <Check size={11} className="text-emerald-500" /> : <Copy size={10} />}
                            </button>
                        )}
                        {card?.phone && card?.park && <span aria-hidden="true">·</span>}
                        {card?.park && <span className="truncate">{card.park}</span>}
                    </div>
                </div>
                <button type="button" onClick={() => onReply('')} disabled={!card}
                    title="Открыть этот чат в окне Syntony: ответить, взять, завершить"
                    className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-slate-100 px-3 py-1.5 text-[12px] font-semibold text-slate-600 transition hover:bg-slate-200 active:scale-[0.97] disabled:opacity-50">
                    <ExternalLink size={12} aria-hidden="true" />
                    <span className="hidden sm:inline">Открыть в Syntony</span>
                </button>
            </header>
            {banner && (
                <div className={`relative z-10 shrink-0 border-b px-4 py-2 backdrop-blur-xl ${banner.tone === 'amber'
                    ? 'border-amber-200/70 bg-amber-50/90' : 'border-slate-200/70 bg-white/80'}`}>
                    <div className="mx-auto flex w-full max-w-[1040px] items-center justify-between gap-3">
                        <span className={`min-w-0 text-[13px] ${banner.tone === 'amber' ? 'font-medium text-amber-800' : 'text-slate-600'}`}>
                            {banner.text}
                        </span>
                        {banner.action && (
                            <button type="button" onClick={() => onReply('')}
                                className="inline-flex h-8 shrink-0 items-center rounded-full bg-blue-500 px-3.5 text-[12.5px] font-semibold text-white shadow-sm transition hover:bg-blue-600 active:scale-[0.97]">
                                Взять в работу
                            </button>
                        )}
                    </div>
                    {banner.summary && (
                        <button type="button" onClick={() => setSummaryOpen((open) => !open)} aria-expanded={summaryOpen}
                            className={`mx-auto mt-1 block w-full max-w-[1040px] text-left text-[12.5px] leading-snug text-amber-900/80 ${summaryOpen ? '' : 'line-clamp-2'}`}
                            title={summaryOpen ? 'Свернуть' : 'Показать целиком'}>
                            {banner.summary}
                        </button>
                    )}
                </div>
            )}
            <SyntonyThread
                chatKey={chatId}
                messages={thread.messages}
                loading={thread.loading}
                error={thread.error}
                truncated={thread.truncated}
            />
            {card && (
                <ReplyComposer key={chatId} chatId={chatId} apiBaseUrl={apiBaseUrl}
                    withAccessTokenHeader={withAccessTokenHeader} onReply={onReply} />
            )}
        </section>
    );
};

const SyntonyInbox = ({
    apiBaseUrl, withAccessTokenHeader, showToast, active = true, userId = null, onMe, onOpenWindow,
    wallpaper = null, paneRef = null, direction = '',
}) => {
    const headersRef = useRef(withAccessTokenHeader);
    useEffect(() => { headersRef.current = withAccessTokenHeader; }, [withAccessTokenHeader]);
    const onMeRef = useRef(onMe);
    useEffect(() => { onMeRef.current = onMe; }, [onMe]);

    const [tab, setTab] = useState(DEFAULT_TAB);
    const [park, setPark] = useState('');
    const [operator, setOperator] = useState('');
    const [search, setSearch] = useState('');
    const [query, setQuery] = useState('');
    const [seen, setSeen] = useState(() => readSeen(userId, undefined, direction));
    const [data, setData] = useState(null);
    const [filters, setFilters] = useState(null);
    const [listError, setListError] = useState(null);
    const [listErrorCode, setListErrorCode] = useState('');
    const [listLoading, setListLoading] = useState(true);
    const [selectedId, setSelectedId] = useState(null);
    // У одного чата бывает несколько уведомлений — подсвечиваем то, по которому открыли.
    const [selectedNotice, setSelectedNotice] = useState(null);
    const [thread, setThread] = useState({ id: null, card: null, messages: null, loading: false, error: '', truncated: false });
    const [copiedPhone, setCopiedPhone] = useState(false);
    const listRequest = useRef(0);
    const threadRequest = useRef(0);
    const filtersLoaded = useRef(false);

    useEffect(() => {
        const timer = setTimeout(() => setQuery(search.trim()), SEARCH_DEBOUNCE_MS);
        return () => clearTimeout(timer);
    }, [search]);

    const loadList = useCallback(async () => {
        const id = ++listRequest.current;
        try {
            const qs = listQuery({ tab, direction, park, operator, search: query, seen, withFilters: !filtersLoaded.current });
            const { data: payload } = await axios.get(`${apiBaseUrl}/api/syntony/inbox?${qs}`,
                { headers: requestHeaders(headersRef.current), timeout: 20000 });
            if (id !== listRequest.current) return;
            setData(payload);
            if (payload?.filters) {
                setFilters(payload.filters);
                filtersLoaded.current = true;
            }
            setListError(null);
            setListErrorCode('');
            onMeRef.current?.(payload?.me || null, payload?.generated_at || null);
        } catch (failure) {
            if (id !== listRequest.current) return;
            setListError(failure?.response?.data?.error || 'Не удалось загрузить чаты Syntony. Проверьте связь и повторите.');
            setListErrorCode(failure?.response?.data?.code || '');
        } finally {
            if (id === listRequest.current) setListLoading(false);
        }
    }, [apiBaseUrl, tab, direction, park, operator, query, seen]);

    /* Сменили направление (подменю пункта сайдбара: ОП / СЗоВ) — это другой список: открытый чат,
       фильтры парков и сотрудников, отметка уведомлений — с нуля. Эффект стоит ДО опроса ниже:
       иначе свежий запрос опроса ушёл бы раньше сброса и его ответ был бы отброшен. */
    const shownDirection = useRef(direction);
    useEffect(() => {
        if (shownDirection.current === direction) return;
        shownDirection.current = direction;
        listRequest.current += 1;
        threadRequest.current += 1;
        filtersLoaded.current = false;
        setSelectedId(null);
        setSelectedNotice(null);
        setThread({ id: null, card: null, messages: null, loading: false, error: '', truncated: false });
        setPark('');
        setOperator('');
        setFilters(null);
        setData(null);
        setListError(null);
        setListErrorCode('');
        setListLoading(true);
        setSeen(readSeen(userId, undefined, direction));
    }, [direction, userId]);

    // Смена вкладки, фильтра или поиска — сразу; дальше раз в 15 секунд, пока раздел на экране.
    useEffect(() => {
        if (!active) return undefined;
        setListLoading(true);
        loadList();
        const timer = setInterval(() => {
            if (document.visibilityState === 'visible') loadList();
        }, POLL_MS);
        const onVisible = () => { if (document.visibilityState === 'visible') loadList(); };
        document.addEventListener('visibilitychange', onVisible);
        return () => {
            clearInterval(timer);
            document.removeEventListener('visibilitychange', onVisible);
        };
    }, [active, loadList]);

    // Открыли «Уведомления» — всё, что сейчас в ней, просмотрено.
    useEffect(() => {
        if (tab !== NOTIFICATIONS_TAB) return;
        const now = new Date().toISOString();
        writeSeen(userId, now, undefined, direction);
        setSeen(now);
    }, [tab, userId, direction, data?.notifications_total]);

    const loadThread = useCallback(async (conversationId, { quiet = false } = {}) => {
        if (!conversationId) return;
        const id = ++threadRequest.current;
        if (!quiet) setThread({ id: conversationId, card: null, messages: null, loading: true, error: '', truncated: false });
        try {
            const { data: payload } = await axios.get(
                `${apiBaseUrl}/api/syntony/inbox/${encodeURIComponent(conversationId)}`,
                { headers: requestHeaders(headersRef.current), timeout: 20000 });
            if (id !== threadRequest.current) return;
            setThread({
                id: conversationId,
                card: payload?.conversation || null,
                messages: absolutizeMessages(payload?.messages, apiBaseUrl),
                loading: false,
                error: '',
                truncated: Boolean(payload?.truncated),
            });
        } catch (failure) {
            if (id !== threadRequest.current) return;
            if (quiet) return;
            setThread({ id: conversationId, card: null, messages: null, loading: false, truncated: false,
                error: failure?.response?.data?.error || 'Не удалось загрузить переписку' });
        }
    }, [apiBaseUrl]);

    const openChat = useCallback((conversationId, noticeId = null) => {
        setSelectedId(conversationId);
        setSelectedNotice(noticeId);
        setCopiedPhone(false);
        loadThread(conversationId);
    }, [loadThread]);

    // Открытый чат обновился в списке (новое сообщение, взяли, закрыли) — перечитать переписку.
    const selectedChat = useMemo(() => (data?.chats || []).find((chat) => chat.id === selectedId) || null,
        [data?.chats, selectedId]);
    const stamp = selectedChat ? `${selectedChat.last_at}|${selectedChat.status}|${selectedChat.kind}|${selectedChat.handoff}|${selectedChat.operator_id}` : '';
    const stampRef = useRef({ id: null, stamp: '' });
    useEffect(() => {
        const previous = stampRef.current;
        stampRef.current = { id: selectedId, stamp };
        // Только что открытый чат уже читается openChat — сравниваем со следующими опросами.
        if (!stamp || !previous.stamp || previous.id !== selectedId) return;
        if (previous.stamp !== stamp) loadThread(selectedId, { quiet: true });
    }, [stamp, selectedId, loadThread]);
    /* Чат открыт из «Уведомлений» или из другой вкладки и в текущем списке его нет — по нему
       не видно, изменился ли он, поэтому переписка перечитывается с каждым опросом списка. */
    const generatedAt = data?.generated_at;
    const threadRef = useRef(thread);
    useEffect(() => { threadRef.current = thread; }, [thread]);
    useEffect(() => {
        if (!selectedId || stamp || !generatedAt) return;
        const current = threadRef.current;
        if (current.id === selectedId && !current.loading && !current.error) loadThread(selectedId, { quiet: true });
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [generatedAt]);

    const myIds = useMemo(() => data?.me?.syntony_ids || [], [data?.me?.syntony_ids]);
    const nowIso = data?.generated_at || '';

    const parkOptions = useMemo(() => [{ value: '', label: 'Все парки' },
        ...(filters?.parks || []).map((item) => ({ value: item.id, label: item.name, meta: String(item.count) }))], [filters]);
    const operatorOptions = useMemo(() => [{ value: '', label: 'Все операторы' },
        ...(filters?.operators || []).map((item) => ({ value: item.id, label: item.name, meta: String(item.count) }))], [filters]);

    const reply = useCallback((text) => {
        const card = thread.card;
        if (!card) return;
        const body = String(text || '').trim();
        const open = () => onOpenWindow?.({
            phones: replyPhones(card),
            title: card.name,
            subtitle: [card.park, card.phone ? phoneText(card.phone) : ''].filter(Boolean).join(' · '),
        });
        if (!body) {
            open();
            return;
        }
        const done = () => {
            showToast?.('Текст скопирован — вставьте его в окне Syntony (⌘V)', 'success');
            open();
        };
        if (navigator.clipboard?.writeText) {
            navigator.clipboard.writeText(body).then(done).catch(() => {
                showToast?.('Не удалось скопировать текст — скопируйте его из поля вручную', 'error');
                open();
            });
        } else {
            done();
        }
    }, [thread.card, onOpenWindow, showToast]);

    const copyPhone = useCallback((phone) => {
        const digits = String(phone || '').replace(/\D/g, '');
        if (!digits || !navigator.clipboard?.writeText) return;
        navigator.clipboard.writeText(digits).then(() => {
            setCopiedPhone(true);
            setTimeout(() => setCopiedPhone(false), 1500);
        }).catch(() => {});
    }, []);

    /* Ответ ещё за прошлую вкладку — её строки под новой вкладкой не показываем: на долю
       секунды это выглядело бы как чужой список. */
    const tabPending = Boolean(data) && (data.tab !== tab
        || Boolean(direction && data.direction && data.direction !== direction));
    const chats = tabPending ? [] : (data?.chats || []);
    const notices = tabPending ? [] : (data?.notifications || []);
    const showingNotices = tab === NOTIFICATIONS_TAB;
    const items = showingNotices ? notices : chats;
    const firstLoad = (listLoading && !data) || (tabPending && !listError);

    if (listError && !data) {
        // С телефона повтор ничего не изменит — кнопки нет.
        const retry = listErrorCode === 'SYNTONY_INBOX_PHONE' ? null : () => { setListLoading(true); loadList(); };
        return <ErrorState text={listError} onRetry={retry} />;
    }

    return (
        <div className="wz-columns flex h-full min-h-0 bg-white" style={{ fontFamily: APPLE_FONT }} data-testid="syntony-inbox">
            {/* Слева — список. На узком экране он на весь экран, пока чат не открыт. */}
            <aside className={`wz-contact-list ${selectedId ? 'hidden md:flex' : 'flex'} h-full min-h-0 w-full flex-col border-r border-slate-200/70 md:w-[340px] lg:w-[380px] 2xl:w-[420px]`}>
                <div className="shrink-0 space-y-2.5 border-b border-slate-200/70 p-3">
                    <div className="relative">
                        <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" aria-hidden="true" />
                        <input
                            type="search"
                            value={search}
                            onChange={(event) => setSearch(event.target.value)}
                            placeholder="Имя, телефон или текст сообщения"
                            aria-label="Поиск по чатам"
                            className={`${iosInput} !py-2 pl-9 pr-8 text-[13.5px]`}
                        />
                        {search && (
                            <button type="button" onClick={() => setSearch('')} aria-label="Очистить поиск"
                                className="absolute right-2 top-1/2 grid h-6 w-6 -translate-y-1/2 place-items-center rounded-full text-slate-400 transition hover:bg-slate-200 hover:text-slate-600">
                                <X size={13} />
                            </button>
                        )}
                    </div>
                    <div className="grid grid-cols-2 gap-2">
                        <CustomSelect variant="ios" value={park} onChange={setPark} options={parkOptions}
                            searchable={parkOptions.length > 8} ariaLabel="Таксопарк" textClassName="text-[13px] text-slate-700" />
                        <CustomSelect variant="ios" value={operator} onChange={setOperator} options={operatorOptions}
                            searchable={operatorOptions.length > 8} ariaLabel="Сотрудник" textClassName="text-[13px] text-slate-700" />
                    </div>
                    <TabGrid tab={tab} counts={data?.counts} onTab={setTab} />
                </div>
                {data?.stale_minutes ? (
                    <div className="shrink-0 border-b border-amber-200/70 bg-amber-50 px-3 py-1.5 text-[12px] text-amber-800">
                        Данные Syntony не обновлялись {data.stale_minutes} мин — список может отставать
                    </div>
                ) : null}
                <div className="thin-scroll min-h-0 flex-1 overflow-y-auto overscroll-contain px-2 py-2" aria-busy={listLoading || undefined}>
                    {firstLoad && (
                        <div className="flex items-center justify-center gap-2 py-10 text-[13px] text-slate-400">
                            <Loader2 size={15} className="animate-spin" /> Загрузка чатов…
                        </div>
                    )}
                    {!firstLoad && listError && (
                        <div className="mx-1 mb-2 rounded-xl bg-rose-50 px-3 py-2 text-[12.5px] text-rose-700" role="alert">{listError}</div>
                    )}
                    {!firstLoad && !items.length && (
                        <div className="flex flex-col items-center gap-2 px-6 py-12 text-center text-[13px] text-slate-400">
                            <MessagesSquare size={22} className="text-slate-300" aria-hidden="true" />
                            {emptyText(tab, Boolean(query) && !showingNotices)}
                        </div>
                    )}
                    {showingNotices
                        ? notices.map((item) => (
                            <NoticeRow key={item.id} item={item} nowIso={nowIso}
                                selected={item.conversation_id === selectedId && (!selectedNotice || item.id === selectedNotice)}
                                onOpen={openChat} />
                        ))
                        : chats.map((chat) => (
                            <ChatRow key={chat.id} chat={chat} nowIso={nowIso} myIds={myIds} selected={chat.id === selectedId}
                                onOpen={openChat} />
                        ))}
                    {!showingNotices && data?.truncated && (
                        <p className="px-3 py-3 text-center text-[11.5px] text-slate-400">
                            Показаны последние {chats.length} — остальные найдутся поиском
                        </p>
                    )}
                </div>
            </aside>
            {/* Справа — открытый чат на полотне окна. isolate — слой обоев ложится под всё
                содержимое полотна (ChatWallpaperLayer.jsx), как в «Архивных чатах». */}
            <div ref={paneRef}
                className={`wz-chat-pane relative isolate ${selectedId ? 'flex' : 'hidden md:flex'} h-full min-h-0 min-w-0 flex-1 flex-col bg-[#f2f2f7]`}>
                {wallpaper?.url && <ChatWallpaperLayer url={wallpaper.url} settings={wallpaper.settings} className="-z-10" />}
                {selectedId ? (
                    <ChatPane
                        chatId={selectedId}
                        thread={thread.id === selectedId ? thread : { card: null, messages: null, loading: true, error: '' }}
                        myIds={myIds}
                        onBack={() => setSelectedId(null)}
                        onReply={reply}
                        onCopyPhone={copyPhone}
                        copied={copiedPhone}
                        apiBaseUrl={apiBaseUrl}
                        withAccessTokenHeader={withAccessTokenHeader}
                    />
                ) : (
                    <div className="flex flex-1 items-center justify-center px-6">
                        {/* wz-wall-card — подложка-стекло, когда стоят обои (chatWallpaper.css). */}
                        <div className="wz-wall-card flex max-w-xs flex-col items-center gap-2 text-center text-slate-400">
                            <MessagesSquare size={32} strokeWidth={1.5} aria-hidden="true" />
                            <span className="text-sm">Выберите чат слева</span>
                            <span className="text-[12.5px] leading-relaxed">
                                Ответить, взять или завершить чат можно в окне Syntony — кнопкой в чате.
                            </span>
                        </div>
                    </div>
                )}
            </div>
        </div>
    );
};

export default SyntonyInbox;
