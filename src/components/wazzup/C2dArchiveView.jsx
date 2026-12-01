import React, { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react';
import axios from 'axios';
import {
    Bot, CheckCheck, ChevronDown, ChevronLeft, ChevronUp, IdCard, Loader2, MapPin, MessageCircle, RotateCcw,
    Search, Send, UserRound, X,
} from 'lucide-react';
import { IosLightbox, IosSegmented } from '../ui/ios';
import { IosDateRangePicker } from '../ui/DateRangePicker';
import CustomSelect from '../ui/CustomSelect';
import { absoluteFileUrl } from '../wiki/fileUrls';
import { frameStyle } from '../wiki/parkLogo';
import { tokenizeMessageLinks } from './messageTextFormatting';
import { channelInitials, loadChannelParks, matchChannelPark } from './chatChannelParks';
import {
    LIST_INITIAL, authorNote, buildDialogThread, chatPhotos, chatTitle, durationLabel, fileBadge, findMatches,
    formatPhone, highlightRanges, listReducer, listStamp, messengerOf, monthName, monthRange, plural, searchWords,
    splitByRanges, timeLabel, wantsMore,
} from './c2dArchive';
import './c2dArchive.css';

/* «Чаты ОП» → «Архив Chat2Desk» (SZOV-16) в виде самого Chat2Desk (владелец 01.12.2026:
 * «сделай все в стиле чат2деска как было до этого, с иконкой таксопарка»).
 *
 * Сверху — фильтры на виду («сделай полный фильтры чтобы можно было искать информацию, видеть
 * ее, то есть по таксопарку по дате»): поиск, таксопарк с иконкой и числом диалогов, даты
 * «с … по …» и быстрые месяцы — как «От / До» в отчётах Chat2Desk. Найденное видно: в строке
 * списка — само найденное сообщение с подсветкой, диалог открывается на нём, в шапке —
 * «3 из 12» и переход между совпадениями.
 *
 * Как в Chat2Desk: слева диалоги (водитель в канале-таксопарке) со значком мессенджера и
 * иконкой парка, посередине вся история диалога на голубом поле с полосами «Обращение начато /
 * завершено», справа «Карточка клиента». Иконка парка — логотип из «Вики» → «Таксопарки»,
 * без логотипа — цветной кружок с буквами. Номера — одной строкой цифр, как в Chat2Desk.
 * Только чтение: файлы — из закрытого бакета по подписанным ссылкам (c2d_archive/files.py). */

const SEARCH_DELAY_MS = 350;
const WIDE_QUERY = '(min-width: 1280px)';
const PARK_COLORS = ['#f0a33a', '#5aa469', '#549cf0', '#9b6bd6', '#e86a5f', '#3fb0b5', '#d9a12b', '#7a8ca3'];

const parkColor = (name) => {
    let hash = 0;
    for (const char of String(name || '')) hash = (hash * 31 + char.codePointAt(0)) >>> 0;
    return PARK_COLORS[hash % PARK_COLORS.length];
};
const countLabel = (value) => (typeof value === 'number' ? value.toLocaleString('ru-RU') : '');

function WhatsAppGlyph({ size }) {
    return <svg width={size} height={size} viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
        <path d="M20.52 3.48A11.88 11.88 0 0 0 12.04 0C5.43 0 .05 5.38.05 12c0 2.12.55 4.19 1.6 6.02L0 24l6.12-1.6a11.96 11.96 0 0 0 5.92 1.51h.01c6.61 0 11.99-5.38 11.99-12a11.92 11.92 0 0 0-3.52-8.43ZM12.04 21.9a9.94 9.94 0 0 1-5.06-1.38l-.36-.21-3.63.95.97-3.54-.24-.37A9.91 9.91 0 0 1 2.07 12c0-5.5 4.47-9.97 9.97-9.97a9.9 9.9 0 0 1 7.05 2.92A9.9 9.9 0 0 1 22 12c0 5.5-4.47 9.97-9.96 9.97Zm5.47-7.46c-.3-.15-1.77-.87-2.04-.97-.28-.1-.47-.15-.67.15-.2.3-.77.97-.95 1.17-.17.2-.35.22-.65.07-.3-.15-1.26-.46-2.4-1.48-.89-.79-1.49-1.77-1.66-2.07-.18-.3-.02-.46.13-.61.14-.14.3-.35.45-.52.15-.18.2-.3.3-.5.1-.2.05-.37-.03-.52-.07-.15-.67-1.62-.92-2.22-.24-.58-.49-.5-.67-.5h-.57c-.2 0-.52.07-.8.37-.27.3-1.04 1.02-1.04 2.49s1.07 2.89 1.22 3.09c.15.2 2.11 3.22 5.12 4.52.72.31 1.27.5 1.7.64.72.23 1.37.2 1.88.12.58-.09 1.77-.72 2.02-1.42.25-.7.25-1.3.17-1.42-.07-.12-.27-.2-.57-.35Z" />
    </svg>;
}

function MessengerIcon({ transport, size = 18 }) {
    const kind = messengerOf(transport);
    if (!kind) return null;
    const label = kind === 'whatsapp' ? 'WhatsApp' : kind === 'telegram' ? 'Telegram' : String(transport);
    return <span className={`c2d-messenger is-${kind}`} style={{ width: size, height: size }} title={label} aria-label={label}>
        {kind === 'whatsapp' && <WhatsAppGlyph size={Math.round(size * 0.62)} />}
        {kind === 'telegram' && <Send size={Math.round(size * 0.55)} />}
        {kind === 'other' && <MessageCircle size={Math.round(size * 0.55)} />}
    </span>;
}

/* Иконка таксопарка: логотип из «Вики», без него — кружок с буквами парка. */
function ParkIcon({ name, park, base, size = 18 }) {
    const url = absoluteFileUrl(park?.logo_url, base);
    const [failedUrl, setFailedUrl] = useState(null);
    if (!name) return null;
    const logo = url && url !== failedUrl;
    return <span className="c2d-park" title={name} aria-label={`Таксопарк ${name}`}
        style={{ width: size, height: size, fontSize: Math.max(7, Math.round(size * 0.36)),
                 background: logo ? '#fff' : parkColor(name) }}>
        {logo
            ? <img src={url} alt="" loading="lazy" decoding="async" draggable={false}
                onError={() => setFailedUrl(url)} style={frameStyle(park.logo_frame) || undefined} />
            : channelInitials({ name })}
    </span>;
}

/* Текст сообщения: ссылки кликабельны, найденные слова подсвечены. */
function C2dText({ text, words }) {
    return <>{tokenizeMessageLinks(text).map((token, index) => {
        const pieces = splitByRanges(token.text, words?.length ? highlightRanges(token.text, words) : [])
            .map((piece, at) => (piece.mark ? <mark key={at} className="c2d-mark">{piece.text}</mark> : piece.text));
        return token.href
            ? <a key={index} href={token.href} target="_blank" rel="noopener noreferrer">{pieces}</a>
            : <React.Fragment key={index}>{pieces}</React.Fragment>;
    })}</>;
}

function DialogRow({ item, active, onOpen, park, base, words }) {
    const meta = [item.park, item.requests > 1 ? plural(item.requests, 'обращение', 'обращения', 'обращений') : null]
        .filter(Boolean).join(' · ');
    return <button type="button" className={`c2d-row${active ? ' is-active' : ''}`} onClick={() => onOpen(item)}
        aria-current={active ? 'true' : undefined}>
        <span className="c2d-avatar"><UserRound size={20} /></span>
        <span className="c2d-row-main">
            <span className="c2d-row-top">
                <span className="c2d-row-name"><C2dText text={chatTitle(item)} words={words} /></span>
                <span className="c2d-row-icons">
                    <MessengerIcon transport={item.transport} />
                    <ParkIcon name={item.park} park={park} base={base} />
                </span>
            </span>
            {/* С поиском — само найденное сообщение, без поиска — последняя реплика. */}
            <span className={`c2d-row-text${item.hit_text ? ' is-hit' : ''}`}>
                {item.hit_text ? <C2dText text={item.hit_text} words={words} /> : (item.last_text || '—')}
            </span>
            <span className="c2d-row-bottom">
                <span className="c2d-row-park">{meta}</span>
                <span className="c2d-row-time">{listStamp(item.at)}</span>
            </span>
        </span>
    </button>;
}

/* Подпись парка в списке выбора: иконка и название (CustomSelect variant="ios" — эталон списков). */
const ParkLabel = ({ name, park, base }) => <span className="c2d-opt">
    {name ? <ParkIcon name={name} park={park} base={base} size={18} /> : <span className="c2d-park-all" aria-hidden="true">Все</span>}
    <span className="c2d-opt-name">{name || 'Все таксопарки'}</span>
</span>;

function Photo({ url, onOpen }) {
    const [state, setState] = useState('loading');
    return <button type="button" className="c2d-photo" onClick={onOpen} aria-label="Открыть фото">
        <img src={url} alt="" loading="lazy" decoding="async" onLoad={() => setState('ok')}
            onError={() => setState('error')} style={state === 'ok' ? undefined : { opacity: 0 }} />
        {state !== 'ok' && <span className="c2d-photo-note">{state === 'error' ? 'Фото не загрузилось' : 'Загрузка…'}</span>}
    </button>;
}

function FileItem({ file, onPhoto }) {
    if (!file.url) {
        return <span className="c2d-file">
            <span className="c2d-file-badge">{fileBadge(file.name)}</span>
            <span><span className="c2d-file-name">{file.label || file.name}</span>
                <span className="c2d-file-sub">Файл недоступен</span></span>
        </span>;
    }
    if (file.kind === 'photo') return <Photo url={file.url} onOpen={() => onPhoto(file.url)} />;
    if (file.kind === 'video') return <video className="c2d-video" src={file.url} controls preload="metadata" playsInline />;
    if (file.kind === 'audio') return <audio className="c2d-audio" src={file.url} controls preload="none" />;
    const pdf = file.kind === 'pdf';
    return <a className="c2d-file" href={file.url} target="_blank" rel="noopener noreferrer">
        <span className="c2d-file-badge">{fileBadge(file.name)}</span>
        <span style={{ minWidth: 0 }}>
            <span className="c2d-file-name">{pdf ? 'PDF-документ' : (file.label || file.name)}</span>
            <span className="c2d-file-sub">{pdf ? 'Открыть' : 'Скачать'}</span>
        </span>
    </a>;
}

const Message = React.memo(function Message({ message, onPhoto, words, current }) {
    if (message.direction === 'system') {
        return <div className={`c2d-system${current ? ' is-current' : ''}`} data-msg-id={message.id}>
            <div className="c2d-system-bubble">
                <C2dText text={message.text} words={words} />
                <div className="c2d-meta">{timeLabel(message.at)}</div>
            </div>
        </div>;
    }
    const out = message.direction === 'out';
    const note = message.kind === 'comment';
    const who = authorNote(message);
    const robot = message.kind === 'autoreply' || message.kind === 'survey';
    const empty = !message.text && !message.files.length && !message.location;
    return <div className={`c2d-msg ${out ? 'is-out' : 'is-in'}${note ? ' is-note' : ''}${current ? ' is-current' : ''}`}
        data-msg-id={message.id}>
        <div className="c2d-bubble">
            {message.files.length > 0 && <div className="c2d-files">
                {message.files.map((file, index) => <FileItem key={`${file.name}-${index}`} file={file} onPhoto={onPhoto} />)}
            </div>}
            {message.location && (
                <a className="c2d-place" target="_blank" rel="noopener noreferrer"
                    href={`https://yandex.kz/maps/?pt=${message.location.lon},${message.location.lat}&z=16`}>
                    <span className="c2d-file-badge"><MapPin size={16} /></span>
                    <span><span className="c2d-file-name">Геопозиция</span>
                        <span className="c2d-file-sub">Открыть на карте</span></span>
                </a>
            )}
            {message.text && <div className="c2d-text"><C2dText text={message.text} words={words} /></div>}
            {/* Стикер или иное содержимое, которого Chat2Desk не отдал, — не пустой пузырь. */}
            {empty && <div className="c2d-empty-text">Сообщение без текста</div>}
            <div className="c2d-meta">
                {who && <span className="c2d-meta-who">{who}</span>}
                <span>{timeLabel(message.at)}</span>
                {out && !note && <CheckCheck size={12} className="c2d-check" aria-hidden="true" />}
            </div>
        </div>
        {out && <span className="c2d-avatar is-small is-operator" title={who || undefined} aria-hidden="true">
            {robot ? <Bot size={16} /> : <UserRound size={17} />}
        </span>}
    </div>;
});

function Band({ item }) {
    const { request } = item;
    if (item.type === 'start') {
        return <div className="c2d-band" data-request-start={request.chat_id}>
            <span className="c2d-band-pill">
                <span>Обращение начато {timeLabel(request.started_at)}</span>
                {request.tags?.length > 0 && <span className="c2d-band-tags">{request.tags.join(' · ')}</span>}
            </span>
        </div>;
    }
    return <div className="c2d-band"><span className="c2d-band-pill">Обращение завершено {timeLabel(request.ended_at)}</span></div>;
}

function ClientCard({ data, park, base, onClose, onJump }) {
    const { dialog, card, requests } = data;
    const phone = formatPhone(dialog.phone);
    const rows = [
        card.assigned_name && ['Присвоенное имя', card.assigned_name],
        card.region && ['Регион', card.region],
        card.comment && ['Комментарий', <C2dText key="comment" text={card.comment} />],
        ...card.fields.map(([label, value]) => [label, value]),
    ].filter(Boolean);
    return <aside className="c2d-card" aria-label="Карточка клиента">
        <div className="c2d-card-head">
            <span>Карточка клиента</span>
            <button type="button" className="c2d-tool" onClick={onClose} aria-label="Скрыть карточку клиента" title="Скрыть">
                <IdCard size={18} />
            </button>
        </div>
        <div className="c2d-card-body c2d-scroll">
            <div className="c2d-card-client">
                <span className="c2d-avatar"><UserRound size={20} /></span>
                <span style={{ minWidth: 0 }}><b>{chatTitle(dialog)}</b><small>Чат закрыт</small></span>
            </div>
            <dl className="c2d-card-grid">
                {phone && <><dt>Телефон</dt><dd><span className="c2d-card-strong">{phone}</span>
                    {card.country && <div>{card.country}</div>}</dd></>}
                {!phone && card.country && <><dt>Страна</dt><dd>{card.country}</dd></>}
                {rows.map(([label, value]) => <React.Fragment key={label}><dt>{label}</dt><dd>{value}</dd></React.Fragment>)}
            </dl>
            {dialog.park && <div className="c2d-card-section">
                <h4>Таксопарк</h4>
                <div className="c2d-card-group"><div className="c2d-card-park">
                    <ParkIcon name={dialog.park} park={park} base={base} size={32} />
                    <span style={{ minWidth: 0, flex: '1 1 auto' }}>
                        <div>{dialog.park}</div>
                        {card.channel_phone && <div className="c2d-req-sub">{formatPhone(card.channel_phone)}</div>}
                    </span>
                    <MessengerIcon transport={dialog.transport} size={20} />
                </div></div>
            </div>}
            <div className="c2d-card-section">
                <h4>Обращения · {requests.length}</h4>
                <div className="c2d-card-group">
                {requests.length === 0 && <div className="c2d-card-empty">Только служебные отметки</div>}
                {[...requests].reverse().map((request) => (
                    <button key={request.chat_id} type="button" className="c2d-req" onClick={() => onJump(request.chat_id)}>
                        <span className="c2d-req-top">
                            <span>{listStamp(request.started_at)}</span>
                            <span>№ {request.request_id}</span>
                        </span>
                        <span className="c2d-req-sub">
                            {[request.operator_name, request.reaction_sec != null && `первый ответ ${durationLabel(request.reaction_sec)}`,
                              request.rating != null && `оценка ${request.rating}`].filter(Boolean).join(' · ') || 'без ответа оператора'}
                        </span>
                    </button>
                ))}
                </div>
            </div>
            <div className="c2d-card-section">
                <h4>Теги</h4>
                <div className="c2d-card-group">
                    {card.tags.length
                        ? <div className="c2d-tags">{card.tags.map((tag) => <span key={tag} className="c2d-tag">{tag}</span>)}</div>
                        : <div className="c2d-card-empty">Нет тегов</div>}
                </div>
            </div>
        </div>
    </aside>;
}

function ChatEmptyState({ summary, error }) {
    let body;
    if (error) body = <><b>Архив не открылся</b><span>{error}</span></>;
    else if (!summary) body = <Loader2 size={18} className="animate-spin" />;
    else if (!summary.dialogs) body = <><b>Архив ещё не загружен</b></>;
    else {
        const from = summary.from?.split('-').reverse().join('.');
        const to = summary.to?.split('-').reverse().join('.');
        const allOk = summary.days && summary.days_ok === summary.days;
        body = <><b>Выберите диалог слева</b>
            <span>Переписка Chat2Desk с {from} по {to}: {plural(summary.dialogs, 'диалог', 'диалога', 'диалогов')},{' '}
                {plural(summary.messages, 'сообщение', 'сообщения', 'сообщений')}.{' '}
                {allOk ? 'Все сутки сверены с Chat2Desk.' : `Сверено с Chat2Desk ${summary.days_ok} из ${summary.days} суток.`}</span></>;
    }
    return <div className="c2d-chat-empty"><div className="c2d-chat-empty-card">{body}</div></div>;
}

export default function C2dArchiveView({ apiBaseUrl, headers }) {
    const headersRef = useRef(headers);
    headersRef.current = headers;
    const base = String(apiBaseUrl || '').replace(/\/$/, '');
    const wikiBase = `${base}/api/wiki`;
    const get = useCallback((path, params, signal) => axios.get(`${base}/api/c2d_archive${path}`, {
        headers: headersRef.current ? headersRef.current() : {}, params, signal,
    }).then((response) => response.data), [base]);

    const [summary, setSummary] = useState(null);
    const [summaryError, setSummaryError] = useState('');
    const [parks, setParks] = useState([]);
    const [input, setInput] = useState('');
    const [query, setQuery] = useState('');
    const [range, setRange] = useState({ from: '', to: '' });
    const [park, setPark] = useState('');
    const [list, dispatch] = useReducer(listReducer, LIST_INITIAL);
    const listNow = useRef(list);
    listNow.current = list;
    const requestSeq = useRef(0);
    const [selected, setSelected] = useState(null);           // {id, hit, hitMessage, words}
    const [detail, setDetail] = useState({ id: null, data: null, error: '' });
    const [cardToggle, setCardToggle] = useState(null);        // null — как задумано шириной окна
    const [photoIndex, setPhotoIndex] = useState(-1);
    const [find, setFind] = useState({ open: false, text: '', index: 0 });
    const listRequest = useRef(null);
    const feed = useRef(null);
    const sentinel = useRef(null);
    const findInput = useRef(null);
    // На телефоне список прокручивает сама страница: место в списке запоминаем при
    // открытии диалога и возвращаем по «‹».
    const listScroll = useRef(0);

    useEffect(() => {
        const controller = new AbortController();
        get('/summary', null, controller.signal).then(setSummary).catch((error) => {
            if (!axios.isCancel(error)) setSummaryError(error.response?.data?.error || 'Архив не загрузился');
        });
        return () => controller.abort();
    }, [get]);

    // Логотипы парков — справочник «Вики» → «Таксопарки»; нет доступа — кружки с буквами.
    useEffect(() => {
        const controller = new AbortController();
        const timer = setTimeout(() => {
            loadChannelParks({ get: (...args) => axios.get(...args), base: wikiBase,
                headers: () => (headersRef.current ? headersRef.current() : {}), signal: controller.signal })
                .then((items) => { if (!controller.signal.aborted) setParks(items); })
                .catch(() => {});
        }, 0);
        return () => { clearTimeout(timer); controller.abort(); };
    }, [wikiBase]);
    const parkOf = useMemo(() => {
        const cache = new Map();
        return (name) => {
            if (!name) return null;
            if (!cache.has(name)) cache.set(name, matchChannelPark({ name }, parks));
            return cache.get(name);
        };
    }, [parks]);

    useEffect(() => {
        const timer = setTimeout(() => setQuery(input.trim()), SEARCH_DELAY_MS);
        return () => clearTimeout(timer);
    }, [input]);
    const listWords = useMemo(() => searchWords(query), [query]);

    const params = useMemo(() => ({
        q: query || undefined, from: range.from || undefined, to: range.to || undefined, park: park || undefined,
    }), [query, range, park]);

    useEffect(() => {
        listRequest.current?.abort();
        const controller = new AbortController();
        listRequest.current = controller;
        const request = ++requestSeq.current;
        dispatch({ type: 'reset', request });
        get('/dialogs', params, controller.signal)
            .then((data) => dispatch({ type: 'page', request, items: data.items, next: data.next_cursor,
                total: data.total, facets: data.facets }))
            .catch((error) => {
                if (!axios.isCancel(error)) {
                    dispatch({ type: 'pageError', request, error: error.response?.data?.error || 'Список не загрузился' });
                }
            });
        return () => controller.abort();
    }, [get, params]);

    // Следующая страница — только для текущего запроса и по его курсору (listReducer).
    const loadMore = useCallback(() => {
        const state = listNow.current;
        if (state.request !== requestSeq.current || !state.next || state.items === null || state.more === 'loading') return;
        const { request, next: cursor } = state;
        dispatch({ type: 'moreStart', request });
        get('/dialogs', { ...params, cursor }, listRequest.current?.signal)
            .then((data) => dispatch({ type: 'more', request, cursor, items: data.items, next: data.next_cursor }))
            .catch((error) => { if (!axios.isCancel(error)) dispatch({ type: 'moreError', request }); });
    }, [get, params]);

    const autoMore = wantsMore(list);
    const shownCount = list.items?.length || 0;
    useEffect(() => {
        const node = sentinel.current;
        if (!node || !autoMore) return undefined;
        const observer = new IntersectionObserver((entries) => {
            if (entries.some((entry) => entry.isIntersecting)) loadMore();
        }, { rootMargin: '240px' });
        observer.observe(node);
        return () => observer.disconnect();
    }, [autoMore, shownCount, loadMore]);

    const openDialog = useCallback((item) => {
        listScroll.current = document.scrollingElement?.scrollTop || 0;
        setSelected({ id: item.id, hit: item.hit_chat_id || null, hitMessage: item.hit_message_id || null,
            words: item.hit_message_id ? query : '' });
    }, [query]);
    const backToList = useCallback(() => {
        setSelected(null);
        const top = listScroll.current;
        if (top) requestAnimationFrame(() => requestAnimationFrame(() => {
            if (document.scrollingElement) document.scrollingElement.scrollTop = top;
        }));
    }, []);

    /* Прокрутка ленты к элементу или в конец. На компьютере прокручивается сама лента, в
       оболочке телефона — вся страница (лента растёт по содержимому). */
    const scrollFeed = useCallback((target, { center = false, smooth = false } = {}) => {
        const box = feed.current;
        if (!box) return;
        const reduce = typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
        const behavior = smooth && !reduce ? 'smooth' : 'auto';
        if (box.scrollHeight > box.clientHeight + 1) {
            if (target === 'end') { box.scrollTo({ top: box.scrollHeight, behavior }); return; }
            const delta = target.getBoundingClientRect().top - box.getBoundingClientRect().top;
            const top = box.scrollTop + delta - (center ? (box.clientHeight - target.offsetHeight) / 2 : 8);
            box.scrollTo({ top: Math.max(0, top), behavior });
        } else if (target === 'end') {
            const page = document.scrollingElement;
            if (page) page.scrollTo({ top: page.scrollHeight, behavior });
        } else {
            target.scrollIntoView({ block: center ? 'center' : 'start', behavior });
        }
    }, []);
    const jumpToRequest = useCallback((chatId) => {
        const band = feed.current?.querySelector(`[data-request-start="${chatId}"]`);
        if (band) scrollFeed(band, { smooth: true });
    }, [scrollFeed]);

    const data = detail.data;
    const findWords = useMemo(() => (find.open ? searchWords(find.text) : []), [find.open, find.text]);
    const matches = useMemo(() => findMatches(data?.messages, findWords), [data, findWords]);
    const current = matches.length ? matches[Math.min(find.index, matches.length - 1)] : null;
    const showMatch = useCallback((messageId) => {
        const node = feed.current?.querySelector(`[data-msg-id="${messageId}"]`);
        if (node) scrollFeed(node, { center: true, smooth: true });
    }, [scrollFeed]);

    useEffect(() => {
        if (!selected) return undefined;
        const controller = new AbortController();
        setDetail({ id: selected.id, data: null, error: '' });
        setPhotoIndex(-1);
        // Открыт из поиска по тексту — поиск по диалогу уже включён с теми же словами.
        setFind({ open: Boolean(selected.words), text: selected.words || '', index: 0 });
        get(`/dialogs/${selected.id}`, null, controller.signal)
            .then((loaded) => {
                setDetail({ id: selected.id, data: loaded, error: '' });
                if (selected.words) {
                    const found = findMatches(loaded.messages, searchWords(selected.words));
                    const at = Math.max(0, found.indexOf(selected.hitMessage));
                    setFind({ open: true, text: selected.words, index: at });
                }
                // Как в Chat2Desk — на последних сообщениях; из поиска — на найденном.
                requestAnimationFrame(() => {
                    const box = feed.current;
                    const exact = selected.hitMessage && box?.querySelector(`[data-msg-id="${selected.hitMessage}"]`);
                    const band = selected.hit && box?.querySelector(`[data-request-start="${selected.hit}"]`);
                    if (exact) scrollFeed(exact, { center: true });
                    else scrollFeed(band || 'end');
                });
            })
            .catch((error) => {
                if (!axios.isCancel(error)) {
                    setDetail({ id: selected.id, data: null, error: error.response?.data?.error || 'Диалог не загрузился' });
                }
            });
        return () => controller.abort();
    }, [get, selected, scrollFeed]);

    const stepMatch = (delta) => {
        if (!matches.length) return;
        const next = (Math.min(find.index, matches.length - 1) + delta + matches.length) % matches.length;
        setFind((state) => ({ ...state, index: next }));
        requestAnimationFrame(() => showMatch(matches[next]));
    };
    const openFind = () => {
        setFind((state) => ({ ...state, open: true }));
        requestAnimationFrame(() => findInput.current?.focus());
    };

    const thread = useMemo(() => buildDialogThread(data?.messages, data?.requests), [data]);
    const photos = useMemo(() => chatPhotos(data?.messages), [data]);
    const openPhoto = useCallback((url) => setPhotoIndex(photos.findIndex((photo) => photo.url === url)), [photos]);

    const facetParks = list.facets?.parks;
    const parkCounts = useMemo(() => (facetParks
        ? Object.fromEntries(facetParks.map((item) => [item.value, item.dialogs])) : null), [facetParks]);
    const parkNames = useMemo(() => (summary?.parks || []).map((item) => item.value).filter(Boolean), [summary]);
    const monthCounts = useMemo(() => Object.fromEntries((list.facets?.months || []).map((m) => [m.month, m.dialogs])),
        [list.facets]);
    const months = useMemo(() => {
        if (!summary?.from || !summary?.to) return [];
        const keys = [];
        for (let key = summary.from.slice(0, 7); key <= summary.to.slice(0, 7);) {
            keys.push(key);
            const [y, m] = key.split('-').map(Number);
            key = m === 12 ? `${y + 1}-01` : `${y}-${String(m + 1).padStart(2, '0')}`;
        }
        return keys;
    }, [summary]);
    const from = range.from || summary?.from || '';
    const to = range.to || summary?.to || '';
    const wholeArchive = (!range.from || range.from === summary?.from) && (!range.to || range.to === summary?.to);
    const activeMonth = months.find((key) => {
        const bounds = monthRange(key, summary?.from, summary?.to);
        return bounds.from === from && bounds.to === to;
    });
    const filtered = Boolean(query || park || !wholeArchive);
    const parkOptions = useMemo(() => {
        const total = parkCounts ? Object.values(parkCounts).reduce((sum, count) => sum + count, 0) : null;
        return [
            { value: '', label: <ParkLabel base={wikiBase} />, meta: countLabel(total) },
            ...parkNames.map((name) => {
                const count = parkCounts ? parkCounts[name] ?? 0 : null;
                return { value: name, label: <ParkLabel name={name} park={parkOf(name)} base={wikiBase} />,
                    meta: countLabel(count), muted: count === 0 };
            }),
        ];
    }, [parkCounts, parkNames, parkOf, wikiBase]);
    const resetFilters = () => { setInput(''); setQuery(''); setPark(''); setRange({ from: '', to: '' }); };

    const toggleCard = () => {
        const wide = typeof window !== 'undefined' && window.matchMedia?.(WIDE_QUERY).matches;
        const shown = wide ? cardToggle !== false : cardToggle === true;
        setCardToggle(!shown);
    };
    const dialog = data?.dialog;
    const title = dialog ? chatTitle(dialog) : '';
    const phone = dialog ? formatPhone(dialog.phone) : '';
    const rootClass = ['c2d-archive', selected ? 'has-dialog' : '',
        cardToggle === true ? 'is-card-open' : '', cardToggle === false ? 'is-card-closed' : ''].filter(Boolean).join(' ');

    return <div className={rootClass} data-testid="c2d-archive">
        {/* Фильтры на виду — как «От / До» в отчётах Chat2Desk. */}
        <div className="c2d-filterbar" role="search">
            <label className="c2d-field c2d-field-search">
                <Search size={15} aria-hidden="true" />
                <input value={input} onChange={(event) => setInput(event.target.value)} type="search"
                    placeholder="Имя, телефон, текст сообщения или № обращения" aria-label="Поиск по архиву" />
                {input && <button type="button" className="c2d-field-clear" onClick={() => setInput('')} aria-label="Очистить поиск">
                    <X size={14} /></button>}
            </label>
            {/* Кастомные пикеры портала (эталон — выгрузка табло СЗоВ): список парков и календарь периода. */}
            <CustomSelect variant="ios" className="c2d-park-select" value={park} options={parkOptions}
                onChange={(next) => setPark(next || '')} ariaLabel="Таксопарк" />
            {/* Пустой период — весь архив: календарь открывается на его последнем месяце. */}
            <IosDateRangePicker from={from} to={to} min={summary?.from} max={summary?.to} portal
                views={['days', 'months']}
                presets={[{ label: 'Весь архив', range: () => ({ from: '', to: '' }) }]}
                onChange={(next) => setRange({ from: next.from || '', to: next.to || '' })} />
            <div className="c2d-periods"><IosSegmented slide ariaLabel="Быстрый период" value={wholeArchive ? 'all' : (activeMonth || '')}
                onChange={(next) => setRange(next === 'all' ? { from: '', to: '' } : monthRange(next, summary?.from, summary?.to))}
                options={[{ value: 'all', label: 'Весь архив' }, ...months.map((key) => ({
                    value: key,
                    label: <>{monthName(key)}{monthCounts[key] != null
                        && <span className="c2d-seg-count">{countLabel(monthCounts[key])}</span>}</>,
                }))]} /></div>
            {filtered && <button type="button" className="c2d-reset" onClick={resetFilters}>Сбросить</button>}
        </div>

        <div className="c2d-panes">
            <section className="c2d-list" aria-label="Диалоги архива">
                <div className="c2d-found">
                    {list.total != null
                        ? (filtered ? `Найдено ${plural(list.total, 'диалог', 'диалога', 'диалогов')}`
                            : `${plural(list.total, 'диалог', 'диалога', 'диалогов')} · свежие сверху`)
                        : ' '}
                </div>
                <div className="c2d-rows c2d-scroll">
                    {list.items === null && <div className="c2d-list-note"><Loader2 size={15} className="animate-spin" /> Загрузка…</div>}
                    {list.error && <div className="c2d-list-note">{list.error}</div>}
                    {list.items?.length === 0 && !list.error && (
                        <div className="c2d-list-note">{filtered ? 'Ничего не нашлось' : 'В архиве пока пусто'}</div>
                    )}
                    {list.items?.map((item) => (
                        <DialogRow key={item.id} item={item} active={item.id === selected?.id} onOpen={openDialog}
                            park={parkOf(item.park)} base={wikiBase} words={listWords} />
                    ))}
                    {autoMore && <div ref={sentinel} aria-hidden="true" className="c2d-sentinel" />}
                    {list.more === 'loading' && <div className="c2d-list-note"><Loader2 size={15} className="animate-spin" /></div>}
                    {list.more === 'error' && <div className="c2d-list-note">
                        Не загрузилось
                        <button type="button" className="c2d-link" onClick={loadMore}>
                            <RotateCcw size={12} style={{ display: 'inline', verticalAlign: '-1px' }} /> Повторить
                        </button>
                    </div>}
                </div>
            </section>

            <section className="c2d-chat" aria-label="Переписка">
                {!selected && <ChatEmptyState summary={summary} error={summaryError} />}
                {selected && <>
                    <div className="c2d-head">
                        <button type="button" className="c2d-tool c2d-back" onClick={backToList} aria-label="К списку диалогов">
                            <ChevronLeft size={20} />
                        </button>
                        <span className="c2d-avatar is-small"><UserRound size={17} /></span>
                        <div className="c2d-head-title">
                            <div className="c2d-head-name"><span>{title || ' '}</span>
                                {dialog && <MessengerIcon transport={dialog.transport} size={16} />}</div>
                            {dialog && <div className="c2d-head-sub">
                                <ParkIcon name={dialog.park} park={parkOf(dialog.park)} base={wikiBase} size={14} />
                                <span>{[dialog.park, phone !== title && phone].filter(Boolean).join(' · ')}</span>
                            </div>}
                        </div>
                        {data && <div className="c2d-head-tools">
                            {/* Поиск по диалогу, как лупа в шапке Chat2Desk: подсветка и «↑ ↓» по найденному. */}
                            {find.open ? <div className="c2d-find" role="search">
                                <input ref={findInput} value={find.text} placeholder="Найти в диалоге" aria-label="Найти в диалоге"
                                    onChange={(event) => {
                                        const text = event.target.value;
                                        setFind({ open: true, text, index: 0 });
                                        const first = findMatches(data?.messages, searchWords(text))[0];
                                        if (first != null) requestAnimationFrame(() => showMatch(first));
                                    }}
                                    onKeyDown={(event) => {
                                        if (event.key === 'Enter') { event.preventDefault(); stepMatch(event.shiftKey ? -1 : 1); }
                                        if (event.key === 'Escape') setFind({ open: false, text: '', index: 0 });
                                    }} />
                                <span className="c2d-find-count" aria-live="polite">
                                    {findWords.length ? (matches.length ? `${Math.min(find.index, matches.length - 1) + 1} из ${matches.length}` : 'нет') : ''}
                                </span>
                                <button type="button" className="c2d-tool is-small" onClick={() => stepMatch(-1)} disabled={!matches.length}
                                    aria-label="Предыдущее совпадение" title="Предыдущее"><ChevronUp size={16} /></button>
                                <button type="button" className="c2d-tool is-small" onClick={() => stepMatch(1)} disabled={!matches.length}
                                    aria-label="Следующее совпадение" title="Следующее"><ChevronDown size={16} /></button>
                                <button type="button" className="c2d-tool is-small" onClick={() => setFind({ open: false, text: '', index: 0 })}
                                    aria-label="Закрыть поиск по диалогу" title="Закрыть"><X size={15} /></button>
                            </div> : <button type="button" className="c2d-tool" onClick={openFind}
                                aria-label="Найти в диалоге" title="Найти в диалоге"><Search size={17} /></button>}
                            <button type="button" className={`c2d-tool${cardToggle ? ' is-on' : ''}`} onClick={toggleCard}
                                aria-label="Карточка клиента" title="Карточка клиента"><IdCard size={18} /></button>
                        </div>}
                    </div>
                    <div ref={feed} className="c2d-feed c2d-scroll">
                        <div key={`${selected.id}-${data ? 'ready' : 'wait'}`} className="c2d-feed-inner">
                            {!data && !detail.error && <div className="c2d-list-note"><Loader2 size={15} className="animate-spin" /> Загрузка переписки…</div>}
                            {detail.error && <div className="c2d-list-note">{detail.error}</div>}
                            {thread.map((item) => {
                                if (item.type === 'day') return <div key={item.key} className="c2d-day"><span>{item.label}</span></div>;
                                if (item.type === 'start' || item.type === 'end') return <Band key={item.key} item={item} />;
                                return <Message key={item.key} message={item.message} onPhoto={openPhoto}
                                    words={findWords} current={item.message.id === current} />;
                            })}
                        </div>
                    </div>
                </>}
            </section>

            {data && <ClientCard data={data} park={parkOf(data.dialog.park)} base={wikiBase}
                onClose={toggleCard} onJump={jumpToRequest} />}
        </div>

        <IosLightbox url={photos[photoIndex]?.url} alt="Фото из переписки" onClose={() => setPhotoIndex(-1)}
            onPrev={photoIndex > 0 ? () => setPhotoIndex(photoIndex - 1) : undefined}
            onNext={photoIndex >= 0 && photoIndex < photos.length - 1 ? () => setPhotoIndex(photoIndex + 1) : undefined}
            counter={photos.length > 1 && photoIndex >= 0 ? `${photoIndex + 1} из ${photos.length}` : ''} />
    </div>;
}
