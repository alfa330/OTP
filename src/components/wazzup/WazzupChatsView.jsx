import React, { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import lazyWithRetry from '../../utils/lazyWithRetry';
import axios from 'axios';
import {
    Search, RefreshCw, Loader2, AlertCircle, MessageSquare, ExternalLink,
    ChevronDown, ChevronUp, FileText, MapPin, Ban, Users, Bot, Wand2, Link2,
    Contact2, PhoneMissed, BarChart3, Download, Timer, ArrowUpDown, Clock3, Reply, MessageSquareText, FilePen,
    IdCard, LogOut, Palette, Archive,
} from 'lucide-react';
import {
    APPLE_FONT, iosCard, iosInput, iosGroupLabel, iosBtnGhost,
    IosBadge, IosToggle, IosModal,
} from '../ui/ios';
import { IosDateRangePicker, isoDate } from '../ui/DateRangePicker';
import {
    buildWazzupChatLink, findWazzupChatExact, matchWazzupChatsByPhone, syncWazzupChatDeepLink,
    normalizeWazzupAccount, WAZZUP_CHATS_VIEW, WAZZUP_DEFAULT_ACCOUNT,
} from './chatLink';
import { compareMessageTime, lateDeliveryNote, localDayKey } from './messageTime';
import useChatPilot from './useChatPilot';
import useSharedChatUnread from './useSharedChatUnread';
import ChatPilotComposer from './ChatPilotComposer';
import ChatTypingIndicator from './ChatTypingIndicator';
import { createChatTypingStore } from './chatTypingPresence';
import { GLOBAL_CHANNEL_IDS, isProcessingAccount, mergePilotMessages, outboxMessages, pilotChatKey } from './chatPilot';
import {
    chatKeyOf, configureSendQueue, discardMessage, enqueueMessage, outboxProblems, retryMessage, settleOutbox,
    takeBackMessage, useChatOutbox, useOutbox,
} from './sendQueue';
import { chatListDraft, useChatDrafts } from './chatDrafts';
import { applyDeliveryToRows, mergeChatRow, orderChatList, waitingCount } from './chatListOrder';
import ChatChannelsOfNumber from './ChatChannelsOfNumber';
import { chatThemeStyle, useChatTheme, usePortalDark, useThemeMenus, wallpaperAllowed } from './chatThemes';
import { useChatWallpaper } from './chatWallpaper';
import ChatWallpaperLayer from './ChatWallpaperLayer';
import { messageQuote, shouldShowMessageAuthor } from './threadPresentation';
import ThreadScrollDate from './ThreadScrollDate';
import { attachmentName, attachmentPreviewKind } from './chatAttachments';
import { buildAttachmentGroup } from './chatAttachmentGroups';
import { latestInboundTime } from './useWabaWindowExpired';
import ChatMessageImage from './ChatMessageImage';
import ChatMessageVideo from './ChatMessageVideo';
import ChatAudioPlayer from './ChatAudioPlayer';
import ChatVoiceTranscript from './ChatVoiceTranscript';
import useVoiceTranscripts from './useVoiceTranscripts';
import MessageDeliveryStatus from './MessageDeliveryStatus';
import useInternalNotes from './useInternalNotes';
import useThreadEnd, { centerMessageRow, messageRow } from './useThreadEnd';
import useMessageSearch from './useMessageSearch';
import ChatMessageHits from './ChatMessageHits';
import { claimSectionWaiting, publishWaiting } from './chatWaitingBadge';
import ChatInternalNote from './ChatInternalNote';
import ChatMessageText from './ChatMessageText';
import ChatInternalNoteComposer from './ChatInternalNoteComposer';
import { DriverCardButton, DriverCardPanel } from './ChatDriverCard';
import DriverCardsTab from './DriverCardsTab';
import useDriverCard from './useDriverCard';
import ChatAccessGate from './ChatAccessGate';
import NewChatButton from './NewChatButton';
import { draftChat } from './newChat';
import { canReadC2dArchive } from './c2dArchive';
import { replyToEmbedParent, setEmbedStatus, takeEmbedCommands, takeEmbedIdentity } from './embedBridge';
import ShiftStartScreen from './ShiftStartScreen';
import ShiftStatusMenu from './ShiftStatusMenu';
import ShiftWriteLock from './ShiftWriteLock';
import { shiftWriteLock } from './workspaceStatus';
import { configureWorkspace, loadWorkspace, useWorkspace } from './workspaceStore';
import { attachmentCache } from './attachmentCache';
import { isAdminLikeRole, normalizeRole } from '../../utils/roles';
import './chatThread.css';
import './chatThemes.css';
import './chatWallpaper.css';
import './workspace.css';

let attachmentViewerModule;
const loadAttachmentViewer = () => {
    attachmentViewerModule ||= import('./ChatAttachmentViewer').catch((error) => {
        attachmentViewerModule = null;
        throw error;
    });
    return attachmentViewerModule;
};
const warmAttachmentViewer = (kind) => {
    // Intent loads code only; private files remain on-demand after opening.
    loadAttachmentViewer().catch(() => {});
    if (kind === 'pdf') import('./pdfRuntime').catch(() => {});
};
const ChatAttachmentViewer = lazyWithRetry(loadAttachmentViewer);

function AttachmentViewerFallback({ message, onClose }) {
    const image = attachmentPreviewKind(message) === 'image';
    return <IosModal open onClose={onClose} title={attachmentName(message) || 'Просмотр вложения'}
        maxWidth="max-w-6xl" bodyClassName="thin-scroll flex min-h-0 flex-1 flex-col p-0">
        <div className="flex items-center justify-center overflow-auto bg-slate-200/70 p-3" style={{ height: 'min(78vh, 900px)' }}>
            {image ? <img src={message.contentUri} alt="Вложение из сообщения" className="m-auto max-h-full max-w-full object-contain" />
                : <div className="flex items-center justify-center gap-2 text-sm text-slate-500"><Loader2 size={16} className="animate-spin" /> Открываем просмотр…</div>}
        </div>
    </IosModal>;
}

/* Чаты Wazzup отдела продаж («Чаты ОП»): просмотр переписки «как в мессенджере»
 * + вкладка «Операторы» (показатели по направлениям и привязка авторов Wazzup
 * к нашим операторам). Раздел начинался с одних Верификаторов, но к Wazzup
 * подключились и другие направления ОП — отсюда деление показателей.
 * Данные копятся вебхуком с 2026-07-17, ретеншн 45 дней (database.py:
 * cleanup_wazzup_messages, джоба зовёт её без аргументов) — более ранняя
 * история доступна только в самом Wazzup (кнопка «Открыть в Wazzup»).
 *
 * Аккаунтов Wazzup два («op» — Верификаторы, «potok» — «Поток», см.
 * wazzup/accounts.py на бэкенде), и раздел переключается между ними целиком:
 * каналы, чаты, лента, показатели и привязка — всё по выбранному аккаунту.
 * Переписку «Потока» бэкенд забирает сам (wazzup/potok_sync.py). */

const PAGE_SIZE = 30;
const THREAD_PAGE = 50;

// Воркспейсы аккаунтов в веб-приложении Wazzup; конкретный чат открывается по
// /chat/<chatType>/<chatId>/<channelId> внутри воркспейса. Актуальный список
// приходит из /api/wazzup/accounts, это — запас на случай, если ручка не ответила.
const FALLBACK_ACCOUNTS = [
    { key: 'op', label: 'Верификаторы', workspace: '6757-7677' },
    { key: 'potok', label: 'Поток', workspace: '2682-1109' },
];
const workspaceBase = (accounts, account) => {
    const meta = (accounts || []).find((a) => a.key === account)
        || FALLBACK_ACCOUNTS.find((a) => a.key === account) || FALLBACK_ACCOUNTS[0];
    return `https://app.wazzup24.com/${meta.workspace}`;
};
const wazzupChatUrl = (chat, accounts, account) =>
    `${workspaceBase(accounts, account)}/chat/${chat.chatType || 'whatsapp'}/${encodeURIComponent(chat.chatId)}/${chat.channelId}`;

const MEDIA_LABELS = {
    image: 'Фото', video: 'Видео', audio: 'Голосовое', document: 'Документ',
    geo: 'Геолокация', vcard: 'Контакт', missing_call: 'Пропущенный звонок',
    unsupported: 'Вложение',
};

const MEDIA_ICONS = {
    document: FileText, geo: MapPin, vcard: Contact2, missing_call: PhoneMissed,
};

const fmtTime = (iso) => {
    if (!iso) return '';
    return new Date(iso).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
};

const fmtDay = (iso) => {
    if (!iso) return '';
    return new Date(iso).toLocaleDateString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' });
};

const fmtListDate = (iso) => {
    if (!iso) return '';
    const d = new Date(iso);
    const today = new Date();
    return d.toDateString() === today.toDateString()
        ? fmtTime(iso)
        : d.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit' });
};

// '[image]' из сводки чата → человеческий label
const previewText = (text) => {
    const m = /^\[(\w+)\]$/.exec(text || '');
    if (m) return MEDIA_LABELS[m[1]] || m[1];
    return text || '—';
};

// Длительность ответа: секунды → «45 с» / «5 м 30 с» / «2 ч 15 м»
const fmtDur = (secs) => {
    if (secs === null || secs === undefined) return '—';
    const s = Math.round(secs);
    if (s < 60) return `${s} с`;
    if (s < 3600) {
        const m = Math.floor(s / 60);
        return s % 60 ? `${m} м ${s % 60} с` : `${m} м`;
    }
    const h = Math.floor(s / 3600);
    const m = Math.round((s % 3600) / 60);
    return m ? `${h} ч ${m} м` : `${h} ч`;
};


const daysAgo = (n) => {
    const d = new Date();
    d.setDate(d.getDate() - n);
    return isoDate(d);
};

// Обе границы включены: «7 дней» = сегодня и шесть предыдущих дней.
const presetStart = (days) => daysAgo(Math.max(0, days - 1));

// CSV для Excel: BOM + ';' (ru-локаль сама не делит по запятой)
const csvCell = (v) => {
    const s = v === null || v === undefined ? '' : String(v);
    return /[";\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
};

const downloadCsv = (filename, rows) => {
    const body = rows.map((r) => r.map(csvCell).join(';')).join('\r\n');
    const blob = new Blob([`﻿${body}`], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
};

const initials = (name) => {
    const parts = String(name || '').trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return '?';
    return (parts[0][0] + (parts[1]?.[0] || '')).toUpperCase();
};

const Avatar = ({ name, size = 'h-9 w-9', muted = false, icon: Icon = null }) => (
    <div className={`${size} flex shrink-0 items-center justify-center rounded-full text-[13px] font-medium ${
        muted ? 'bg-slate-100 text-slate-400' : 'bg-slate-200 text-slate-600'}`}>
        {Icon ? <Icon size={15} /> : initials(name)}
    </div>
);

/* Медиа-содержимое пузыря: фото с лайтбоксом, аудио/видео плееры (под голосовым —
 * его текст, useVoiceTranscripts), для остального — аккуратный чип со ссылкой.
 * Битая ссылка → чип. */
function MediaContent({ msg, light, onAttachment, transcript, onTranscriptRetry }) {
    const [zoom, setZoom] = useState(false);
    const uri = msg.contentUri;
    const previewKind = onAttachment ? attachmentPreviewKind(msg) : null;

    if (previewKind) {
        const label = attachmentName(msg) || (previewKind === 'pdf' ? 'PDF-документ' : previewKind === 'image' ? 'Фото' : previewKind === 'video' ? 'Видео' : 'Документ');
        const warm = () => warmAttachmentViewer(previewKind);
        let content;
        if (previewKind === 'video') content = <ChatMessageVideo src={uri} label={label} onOpen={() => onAttachment(msg)} />;
        else if (previewKind === 'image') content = <ChatMessageImage src={uri} label={label} light={light}
            onOpen={() => onAttachment(msg)} />;
        else content = <button type="button" onClick={() => onAttachment(msg)} title="Посмотреть в чате"
            className={`inline-flex max-w-full items-center gap-2 rounded-lg px-2.5 py-2 text-left text-[14px] font-medium ${
                light ? 'bg-white/20 text-white hover:bg-white/30' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'}`}>
            <FileText size={20} className="shrink-0" />
            <span className="min-w-0"><span className="block truncate">{label}</span>
                <span className={`block text-[11px] font-normal ${light ? 'text-blue-100' : 'text-slate-500'}`}>Просмотреть в чате</span>
            </span>
        </button>;
        return <div className="contents" onPointerEnter={warm} onFocus={warm}>{content}</div>;
    }

    if (uri && msg.type === 'image') {
        return (
            <>
                <ChatMessageImage src={uri} label={attachmentName(msg) || 'Фото'} light={light}
                    onOpen={() => setZoom(true)} />
                <IosModal open={zoom} onClose={() => setZoom(false)} title="Фото" maxWidth="max-w-3xl">
                    <img src={uri} alt="" className="mx-auto max-h-[72vh] w-auto rounded-2xl" />
                    <div className="mt-3 text-center">
                        <a href={uri} target="_blank" rel="noopener noreferrer"
                           className="text-[13px] font-medium text-blue-600 hover:underline">
                            Открыть оригинал
                        </a>
                    </div>
                </IosModal>
            </>
        );
    }
    if (uri && msg.type === 'audio') {
        return <>
            <ChatAudioPlayer src={uri} />
            <ChatVoiceTranscript state={transcript}
                onRetry={onTranscriptRetry ? () => onTranscriptRetry(msg.messageId) : undefined} />
        </>;
    }
    const label = MEDIA_LABELS[msg.type] || msg.type || 'Вложение';
    const Icon = MEDIA_ICONS[msg.type] || FileText;
    const chip = `inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-[12.5px] font-medium ${
        light ? 'bg-white/20 text-white' : 'bg-slate-100 text-slate-600'}`;
    return uri
        ? <a href={uri} target="_blank" rel="noopener noreferrer" className={`${chip} hover:opacity-80`}>
              <Icon size={13} /> {label}
          </a>
        : <span className={chip}><Icon size={13} /> {label}</span>;
}

/* Исходящие — мягко-зелёные справа, входящие — белые слева.
 * Своё ещё не подтверждённое сообщение (msg.local, sendQueue.js) рисуется тем
 * же пузырём; сбой отправки — строкой под ним с действиями. */
const MessageBubble = React.memo(function MessageBubble({ msg, quote, onReply, onQuote, onAttachment, onRetry, onDiscard,
    onEdit, showAuthor = true, transcript, onTranscriptRetry }) {
    const out = msg.isEcho;
    const hasMedia = Boolean(MEDIA_LABELS[msg.type]) || (msg.type && msg.type !== 'text');
    const lateNote = lateDeliveryNote(msg);
    const stuck = msg.local && (msg.local.state === 'failed' || msg.local.state === 'unknown') ? msg.local.state : null;
    return (
        <div data-message-id={msg.messageId} data-message-date={msg.dt}
            className={`wazzup-message-row flex items-start gap-1.5 ${out ? 'justify-end' : 'justify-start'} px-3 sm:px-4`}>
            <div className={`flex min-w-0 max-w-[85%] flex-col sm:max-w-[min(78%,720px)] ${out ? 'items-end' : 'items-start'}`}>
                {out && showAuthor && msg.authorName && (
                    <div className="wz-wall-label mb-1 max-w-full truncate px-1 text-[11px] font-medium leading-4 text-slate-500"
                        title={msg.authorName}>
                        {msg.authorName}
                    </div>
                )}
            <div className={`wazzup-message-bubble min-w-0 max-w-full rounded-2xl px-3 py-2 text-[16px] leading-[1.45] shadow-[0_1px_1px_rgba(15,23,42,0.05)] ${
                out ? 'wazzup-message-outgoing rounded-br-md bg-[#dcf8c6] text-slate-900'
                    : 'wazzup-message-incoming rounded-bl-md bg-white text-slate-900 ring-1 ring-slate-200/60'
            } ${msg.isDeleted ? 'opacity-70' : ''}`}>
                {quote && <button type="button" onClick={() => onQuote?.(quote.messageId)}
                    title="Перейти к исходному сообщению"
                    className={`wazzup-message-quote mb-2 block w-full overflow-hidden rounded-lg border-l-[3px] px-2.5 py-1.5 text-left text-[13px] ${
                        out ? 'border-emerald-600 bg-black/5 text-emerald-950' : 'border-blue-400 bg-slate-100 text-slate-600'}`}>
                    <span className="block truncate font-semibold">{quote.author}</span>
                    <span className="line-clamp-2 whitespace-pre-wrap break-words"><ChatMessageText text={quote.text} links={false} /></span>
                </button>}
                {hasMedia && <div className={msg.text ? 'mb-1' : ''}><MediaContent msg={msg} light={false} onAttachment={onAttachment}
                    transcript={transcript} onTranscriptRetry={onTranscriptRetry} /></div>}
                {msg.text && <div className="whitespace-pre-wrap break-words"><ChatMessageText text={msg.text} /></div>}
                {!msg.text && !hasMedia && (
                    <div className="italic text-slate-500">
                        [{msg.type || 'сообщение'}]
                    </div>
                )}
                <div className="wazzup-message-meta mt-0.5 flex flex-wrap items-center justify-end gap-1 text-[11px] text-slate-500">
                    {msg.isDeleted && (
                        <span className="flex items-center gap-0.5 text-rose-600">
                            <Ban size={10} /> удалено
                        </span>
                    )}
                    {msg.isEdited && !msg.isDeleted && <span>изменено</span>}
                    {lateNote ? (
                        <span className="flex cursor-help items-center gap-0.5" title={lateNote}
                              aria-label={lateNote} data-testid="wazzup-late-delivery">
                            <Clock3 size={10} /> {fmtTime(msg.dt)}
                        </span>
                    ) : <span>{fmtTime(msg.dt)}</span>}
                    {out && <MessageDeliveryStatus status={msg.status} />}
                </div>
            </div>
            {stuck && <div role="alert" data-testid="wazzup-send-problem"
                className="wz-wall-label mt-1 flex max-w-full flex-wrap items-center justify-end gap-x-2.5 gap-y-0.5 px-1 text-[12px] leading-4">
                <span className={stuck === 'failed' ? 'text-rose-600' : 'text-amber-700'}>
                    {msg.local.error || (stuck === 'failed' ? 'Не отправлено' : 'Отправка не подтверждена')}
                </span>
                <button type="button" onClick={() => onRetry?.(msg.clientMessageId)}
                    disabled={msg.local.checkInFlight}
                    title={stuck === 'failed' ? 'Отправить это сообщение ещё раз'
                        : 'Проверить полученные подтверждения и переписку — без повторной отправки'}
                    className="font-semibold text-blue-600 hover:underline disabled:opacity-60">
                    {msg.local.checkInFlight ? 'Проверяем…' : stuck === 'failed' ? 'Повторить' : 'Проверить'}
                </button>
                {msg.local.candidates?.map((candidate) => <button key={candidate.messageId} type="button"
                    onClick={() => onQuote?.(candidate.messageId)}
                    className="font-semibold text-blue-600 hover:underline">
                    Посмотреть совпадение {fmtTime(candidate.dt)}
                    {' · '}{({ pending: 'принято Wazzup', sent: 'отправлено', delivered: 'доставлено',
                        read: 'прочитано', error: 'ошибка доставки' })[candidate.status] || 'статус неизвестен'}
                </button>)}
                {msg.local.editable
                    ? <button type="button" onClick={() => onEdit?.(msg.clientMessageId)}
                        title="Вернуть текст в поле ввода, чтобы исправить его"
                        className="font-semibold text-slate-500 hover:underline">Изменить</button>
                    : <button type="button" onClick={() => onDiscard?.(msg.clientMessageId)}
                        className="font-semibold text-slate-500 hover:underline">Убрать</button>}
            </div>}
            </div>
            {onReply && !msg.isDeleted && <button type="button" onClick={() => onReply(msg)}
                aria-label="Ответить на сообщение" title="Ответить на сообщение"
                className={`wazzup-message-reply shrink-0 rounded-full p-1.5 text-slate-500 hover:bg-slate-200/70 focus-visible:outline focus-visible:outline-2 focus-visible:outline-blue-400 ${out ? 'order-first' : ''} ${out && showAuthor && msg.authorName ? 'mt-6' : 'mt-1'}`}>
                <Reply size={17} />
            </button>}
        </div>
    );
});

const SegButton = ({ active, onClick, icon: Icon, children }) => (
    <button onClick={onClick}
            className={`flex items-center gap-1.5 rounded-[9px] px-3.5 py-1.5 text-[12.5px] font-semibold transition-all ${
                active ? 'bg-white text-slate-900 shadow-[0_1px_3px_rgba(15,23,42,0.12)]'
                       : 'text-slate-500 hover:text-slate-700'}`}>
        <Icon size={13} /> {children}
    </button>
);

/* ── Аналитика по менеджерам ──────────────────────────────────────────────
 * Диалоги повторяют агрегацию Wazzup: активные чаты считаются отдельно за
 * каждый день. Время ответа — локальная оценка по доступным webhook-событиям.
 *
 * Показатели делятся по направлениям отдела продаж (Верификаторы, Поток,
 * остальные направления, «Без привязки»). Итоги групп приходят с бэкенда
 * ГОТОВЫМИ: среднее и медиану времени ответа нельзя пересчитать из строк
 * таблицы — их считают по сырым значениям, а не усреднением средних. Поэтому
 * переключатель групп не фильтрует итог на фронте, а берёт нужный. */

const ALL_GROUP = 'all';
// близнец на бэкенде — WAZZUP_UNLINKED_GROUP_KEY (bot_schedule2.py)
const UNLINKED_GROUP = 'unlinked';

const ANALYTICS_COLS = [
    { key: 'name', label: 'Менеджер', num: false },
    { key: 'dialogs', label: 'Диалоги', num: true, hint: 'Сумма активных чатов по дням; чат в разные дни считается повторно' },
    { key: 'messages', label: 'Сообщения', num: true, hint: 'Его исходящие сообщения' },
    { key: 'avgResponseSecs', label: 'Ср. ответ', num: true, hint: 'Среднее: первый ответ менеджера − первое сообщение клиента в чате' },
    { key: 'medianResponseSecs', label: 'Медиана', num: true, hint: 'Медиана того же времени — устойчива к единичным «зависшим» чатам' },
    { key: 'answeredChats', label: 'Первых ответов', num: true, hint: 'По скольким чатам он ответил клиенту первым (база для среднего)' },
    { key: 'lastMessageAt', label: 'Активность', num: true, hint: 'Последнее сообщение менеджера' },
];

const PERIOD_PRESETS = [
    { label: '7 дней', days: 7 },
    { label: '30 дней', days: 30 },
    { label: 'Всё', days: null },
];

// ── Пикер диапазона дат в стиле сайта ────────────────────────────────────
// Свой календарь вместо <input type="date">: нативный рендерится по-разному в
// каждом браузере и выбивается из iOS-оформления. Диапазон — двумя кликами,
// с подсветкой при наведении; неделя с понедельника (ru).





function AnalyticsTab({ apiBaseUrl, headers, showToast, onGoToMapping, account }) {
    const [from, setFrom] = useState(presetStart(30));
    const [to, setTo] = useState(isoDate(new Date()));
    const [data, setData] = useState(null);          // {items, summary, groups} | null = загрузка
    const [error, setError] = useState(null);
    const [filter, setFilter] = useState('');
    const [group, setGroup] = useState(ALL_GROUP);
    const [sort, setSort] = useState({ key: 'dialogs', dir: 'desc' });
    const request = useRef({ id: 0 });

    const load = (range = { from, to }) => {
        const requestId = request.current.id + 1;
        request.current.id = requestId;
        setData(null); setError(null);
        axios.get(`${apiBaseUrl}/api/wazzup/analytics`, {
            headers: headers(),
            params: { from: range.from || undefined, to: range.to || undefined, account },
        }).then((r) => {
            if (requestId !== request.current.id) return;
            setData({ items: r.data.items || [], summary: r.data.summary || {},
                      groups: r.data.groups || [] });
        }).catch(() => {
            if (requestId !== request.current.id) return;
            setError('Не удалось загрузить аналитику');
        });
    };
    useEffect(() => { load(); /* eslint-disable-next-line */ }, [apiBaseUrl, account]);

    const applyPreset = (days) => {
        const next = days === null ? { from: '', to: '' }
                                   : { from: presetStart(days), to: isoDate(new Date()) };
        setFrom(next.from); setTo(next.to);
        load(next);
    };

    const activePreset = PERIOD_PRESETS.find((p) => (
        p.days === null
            ? (!from && !to)
            : (from === presetStart(p.days) && to === isoDate(new Date()))
    ));

    /* Группы для переключателя: «Все» + то, что прислал бэкенд. Пустые группы
       остаются на месте — «Поток: 0 диалогов» это ответ, а не поломка. */
    const groups = useMemo(() => ([
        { key: ALL_GROUP, label: 'Все', ...(data?.summary || {}) },
        ...(data?.groups || []),
    ]), [data]);
    const activeGroup = groups.find((g) => g.key === group) || groups[0];
    const unlinked = (data?.groups || []).find((g) => g.key === UNLINKED_GROUP);

    const rows = useMemo(() => {
        const q = filter.trim().toLowerCase();
        const list = (data?.items || []).filter((r) => (
            (group === ALL_GROUP || r.group === group)
            && (!q || String(r.name || '').toLowerCase().includes(q))
        ));
        const { key, dir } = sort;
        const mul = dir === 'asc' ? 1 : -1;
        return [...list].sort((a, b) => {
            const av = a[key], bv = b[key];
            // пустые значения (нет ответов / нет привязки) всегда внизу
            if (av === null || av === undefined) return bv === null || bv === undefined ? 0 : 1;
            if (bv === null || bv === undefined) return -1;
            if (key === 'name') return String(av).localeCompare(String(bv), 'ru') * mul;
            if (key === 'lastMessageAt') return (new Date(av) - new Date(bv)) * mul;
            return (av - bv) * mul;
        });
    }, [data, filter, group, sort]);

    const toggleSort = (key) => setSort((prev) => (
        prev.key === key ? { key, dir: prev.dir === 'asc' ? 'desc' : 'asc' }
                         : { key, dir: key === 'name' ? 'asc' : 'desc' }
    ));

    const exportCsv = () => {
        if (!rows.length) return;
        // имя файла — ASCII: не все корпоративные почтовики/диски переживают кириллицу
        downloadCsv(`wazzup_analytics_${group}_${from || 'all'}_${to || 'now'}.csv`, [
            ['Менеджер', 'Направление', 'Автор в Wazzup', 'Привязан', 'Диалоги', 'Сообщения',
             'Первых ответов', 'Ср. время ответа', 'Ср. время ответа, сек',
             'Медиана времени ответа', 'Медиана, сек', 'Последняя активность'],
            ...rows.map((r) => [
                r.name, r.groupLabel || '', r.authorName || '', r.linked ? 'да' : 'нет',
                r.dialogs, r.messages, r.answeredChats,
                fmtDur(r.avgResponseSecs),
                r.avgResponseSecs === null ? '' : Math.round(r.avgResponseSecs),
                fmtDur(r.medianResponseSecs),
                r.medianResponseSecs === null ? '' : Math.round(r.medianResponseSecs),
                r.lastMessageAt ? new Date(r.lastMessageAt).toLocaleString('ru-RU') : '',
            ]),
        ]);
        showToast?.(`Выгружено ${rows.length} строк`, 'success');
    };

    const summary = activeGroup || {};
    const cell = (col) => `px-3 py-2.5 ${col.num ? 'text-right tabular-nums' : 'text-left'}`;

    return (
        <div className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                    <div className="flex rounded-xl bg-slate-100 p-1">
                        {PERIOD_PRESETS.map((p) => (
                            <button key={p.label} onClick={() => applyPreset(p.days)}
                                    className={`rounded-[9px] px-3 py-1.5 text-[12.5px] font-semibold transition-all ${
                                        activePreset === p ? 'bg-white text-slate-900 shadow-[0_1px_3px_rgba(15,23,42,0.12)]'
                                                           : 'text-slate-500 hover:text-slate-700'}`}>
                                {p.label}
                            </button>
                        ))}
                    </div>
                    <IosDateRangePicker from={from} to={to} max={isoDate(new Date())}
                                        onChange={({ from: f, to: t }) => {
                                            setFrom(f); setTo(t); load({ from: f, to: t });
                                        }} />
                </div>
                <div className="flex items-center gap-2">
                    <div className="relative">
                        <Search size={13} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                        <input value={filter} onChange={(e) => setFilter(e.target.value)}
                               placeholder="Поиск менеджера…"
                               className={`${iosInput} w-52 py-2 pl-8 text-[13px]`} />
                    </div>
                    <button onClick={exportCsv} disabled={!rows.length} className={iosBtnGhost}>
                        <Download size={13} /> Выгрузить
                    </button>
                    <button onClick={() => load()} className={iosBtnGhost}>
                        <RefreshCw size={13} /> Обновить
                    </button>
                </div>
            </div>

            {/* Деление по направлениям: карточки сразу показывают итоги каждой
                группы (сравнение без переключений) и служат переключателем
                таблицы. Активная — белая, как сегменты выше. */}
            {data && (
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
                    {groups.map((g) => {
                        const active = g.key === activeGroup?.key;
                        return (
                            <button key={g.key} onClick={() => setGroup(g.key)}
                                    title={`${g.label}: ${g.managers ?? 0} менеджеров, ${g.messages ?? 0} сообщений`}
                                    className={`rounded-2xl px-3.5 py-2.5 text-left transition-all ${
                                        active ? 'bg-white shadow-[0_1px_3px_rgba(15,23,42,0.12)] ring-1 ring-blue-500/60'
                                               : 'bg-slate-100/80 hover:bg-slate-100'}`}>
                                <div className="flex items-baseline justify-between gap-2">
                                    <span className={`truncate text-[12.5px] font-semibold ${
                                        active ? 'text-slate-900' : 'text-slate-600'}`}>{g.label}</span>
                                    <span className="shrink-0 text-[11px] text-slate-400">
                                        {g.managers ?? 0} чел.
                                    </span>
                                </div>
                                <div className="mt-0.5 text-[17px] font-semibold tabular-nums text-slate-900">
                                    {g.chats ?? 0}
                                </div>
                                <div className="text-[11px] text-slate-400">
                                    диалогов · ср. {fmtDur(g.avgResponseSecs)}
                                </div>
                            </button>
                        );
                    })}
                </div>
            )}

            {data && (
                <div className="flex flex-wrap items-center gap-2">
                    <IosBadge tone="slate">{summary.managers ?? 0} менеджеров</IosBadge>
                    <IosBadge tone="blue">{summary.chats ?? 0} чатов</IosBadge>
                    <IosBadge tone="slate">{summary.messages ?? 0} сообщений</IosBadge>
                    <IosBadge tone="green">
                        <Timer size={11} /> ср. ответ {fmtDur(summary.avgResponseSecs)}
                    </IosBadge>
                    <IosBadge tone="slate">медиана {fmtDur(summary.medianResponseSecs)}</IosBadge>
                    {group !== ALL_GROUP && (
                        <button onClick={() => setGroup(ALL_GROUP)}
                                className="text-[12px] font-semibold text-blue-600 hover:underline">
                            показать все направления
                        </button>
                    )}
                </div>
            )}

            {/* Непривязанный автор не попадает НИ В ОДНО направление — пока он
                висит в «Без привязки», его цифры выпадают из деления. Говорим
                это прямо и уводим туда, где это чинится. */}
            {data && unlinked?.managers > 0 && group !== UNLINKED_GROUP && (
                <div className={`${iosCard} flex flex-wrap items-center gap-2 px-4 py-3 text-[12.5px] text-slate-600`}>
                    <AlertCircle size={14} className="text-amber-500" />
                    <span>
                        {unlinked.managers} авторов Wazzup не привязаны к операторам —
                        их {unlinked.messages} сообщений не попали ни в одно направление.
                    </span>
                    {onGoToMapping && (
                        <button onClick={onGoToMapping}
                                className="font-semibold text-blue-600 hover:underline">
                            Привязать
                        </button>
                    )}
                </div>
            )}

            {data === null && !error && (
                <div className={`${iosCard} flex items-center justify-center gap-2 py-12 text-[13px] text-slate-400`}>
                    <Loader2 size={15} className="animate-spin" /> Загрузка…
                </div>
            )}
            {error && (
                <div className={`${iosCard} flex items-center justify-center gap-2 py-10 text-[13px] text-rose-500`}>
                    <AlertCircle size={15} /> {error}
                </div>
            )}

            {data && (
                <div className={`${iosCard} overflow-hidden`}>
                    <div className="max-h-[calc(100vh-330px)] overflow-auto">
                        <table className="w-full border-collapse text-[13px]">
                            <thead className="sticky top-0 z-10 bg-white/85 backdrop-blur-xl">
                                <tr className="border-b border-slate-200/70">
                                    {ANALYTICS_COLS.map((col) => (
                                        <th key={col.key} title={col.hint}
                                            onClick={() => toggleSort(col.key)}
                                            className={`${cell(col)} cursor-pointer select-none whitespace-nowrap text-[11px] font-semibold uppercase tracking-wider text-slate-500 transition hover:text-slate-800`}>
                                            <span className={`inline-flex items-center gap-1 ${col.num ? 'flex-row-reverse' : ''}`}>
                                                {col.label}
                                                <ArrowUpDown size={10}
                                                             className={sort.key === col.key ? 'text-blue-500' : 'text-slate-300'} />
                                            </span>
                                        </th>
                                    ))}
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-100">
                                {rows.length === 0 && (
                                    <tr>
                                        <td colSpan={ANALYTICS_COLS.length}
                                            className="px-4 py-10 text-center text-[13px] text-slate-400">
                                            {filter ? 'Никого не найдено'
                                                : group === ALL_GROUP
                                                    ? 'За выбранный период сообщений нет'
                                                    : `За выбранный период в направлении «${activeGroup?.label}» сообщений нет`}
                                        </td>
                                    </tr>
                                )}
                                {rows.map((r) => (
                                    <tr key={r.key} className="transition-colors hover:bg-slate-50/80">
                                        <td className="px-3 py-2">
                                            <div className="flex items-center gap-2.5">
                                                <Avatar name={r.name} size="h-8 w-8" muted={!r.linked} />
                                                <div className="min-w-0">
                                                    <div className="flex items-center gap-1.5">
                                                        <span className="truncate font-semibold text-slate-900">{r.name}</span>
                                                        {/* направление показываем, только когда список общий:
                                                            внутри группы оно у всех одно и лишь шумит */}
                                                        {group === ALL_GROUP && r.linked && r.directionName && (
                                                            <IosBadge tone={r.group === 'verifier' ? 'blue' : 'slate'}>
                                                                {r.directionName}
                                                            </IosBadge>
                                                        )}
                                                    </div>
                                                    {!r.linked && (
                                                        <div className="text-[11px] text-amber-600">не привязан к оператору</div>
                                                    )}
                                                </div>
                                            </div>
                                        </td>
                                        <td className="px-3 py-2 text-right font-semibold tabular-nums text-slate-900">{r.dialogs}</td>
                                        <td className="px-3 py-2 text-right tabular-nums text-slate-600">{r.messages}</td>
                                        <td className="px-3 py-2 text-right tabular-nums font-medium text-slate-900">{fmtDur(r.avgResponseSecs)}</td>
                                        <td className="px-3 py-2 text-right tabular-nums text-slate-600">{fmtDur(r.medianResponseSecs)}</td>
                                        <td className="px-3 py-2 text-right tabular-nums text-slate-500">{r.answeredChats}</td>
                                        <td className="px-3 py-2 text-right tabular-nums text-slate-400">{fmtListDate(r.lastMessageAt)}</td>
                                    </tr>
                                ))}
                            </tbody>
                            {rows.length > 0 && (
                                <tfoot className="sticky bottom-0 bg-slate-50/90 backdrop-blur-xl">
                                    <tr className="border-t border-slate-200/70 text-[12.5px] font-semibold text-slate-600">
                                        {/* итог считает бэкенд по сырым значениям, поэтому он
                                            относится ко всей группе и поиском по имени не сужается */}
                                        <td className="px-3 py-2.5"
                                            title={filter ? 'Итог по всей группе — поиск по имени его не сужает' : undefined}>
                                            Итого{group === ALL_GROUP ? '' : ` · ${activeGroup?.label}`}
                                            {filter && <span className="font-normal text-slate-400"> (без учёта поиска)</span>}
                                        </td>
                                        <td className="px-3 py-2.5 text-right tabular-nums" title="Сумма активных чатов менеджеров по дням">
                                            {summary.chats ?? 0}
                                        </td>
                                        <td className="px-3 py-2.5 text-right tabular-nums">{summary.messages ?? 0}</td>
                                        <td className="px-3 py-2.5 text-right tabular-nums">{fmtDur(summary.avgResponseSecs)}</td>
                                        <td className="px-3 py-2.5 text-right tabular-nums">{fmtDur(summary.medianResponseSecs)}</td>
                                        <td className="px-3 py-2.5 text-right tabular-nums">{summary.answeredChats ?? 0}</td>
                                        <td />
                                    </tr>
                                </tfoot>
                            )}
                        </table>
                    </div>
                </div>
            )}

            <p className="px-1 text-[11px] leading-relaxed text-slate-500">
                Диалоги считаются отдельно за каждый день, как в Wazzup. Время ответа здесь —
                оценка по доступным сообщениям: первый исходящий после первого входящего в чате.
                Wazzup дополнительно учитывает ответственного по сделке, кнопку «конверт»,
                рабочее время и источник ответа, поэтому время может отличаться. Авторы,
                отмеченные ботами на вкладке «Привязка», в расчёт не входят.
                Направление менеджера берётся из его карточки в системе, поэтому в
                «Верификаторов» и «Поток» попадают только привязанные авторы.
            </p>
        </div>
    );
}

/* Вкладка «Привязка»: привязка авторов Wazzup к нашим операторам.
 * Привязка нужна атрибуции ИИ-оценки; «Бот» исключает авторассылки. */
function AuthorRow({ author, operators, saving, onSave }) {
    /* Операторы приходят уже в порядке групп показателей (Верификаторы, Поток,
       остальные направления) — здесь только режем список на optgroup'ы, не
       пересортировывая: иначе порядок в «Привязке» разойдётся с отчётом. */
    const optGroups = [];
    operators.forEach((o) => {
        const label = o.group || 'Без направления';
        const last = optGroups[optGroups.length - 1];
        if (last && last.label === label) last.items.push(o);
        else optGroups.push({ label, items: [o] });
    });
    return (
        <div className={`flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3 ${author.isBot ? 'opacity-55' : ''}`}>
            <div className="flex min-w-0 flex-1 items-center gap-3" style={{ minWidth: 220 }}>
                <Avatar name={author.authorName} muted={author.isBot} icon={author.isBot ? Bot : null} />
                <div className="min-w-0">
                    <div className="truncate text-[14px] font-semibold text-slate-900">
                        {author.authorName || '—'}
                    </div>
                    <div className="flex items-center gap-1.5 text-[11px] text-slate-400">
                        <span>{author.messagesCount} сообщ. · {author.chatsCount} чат.</span>
                        {author.lastMessageAt && <span>· {fmtListDate(author.lastMessageAt)}</span>}
                    </div>
                </div>
            </div>
            <div className="flex items-center gap-2">
                {!author.isBot && !author.userId && author.suggestedUserId && !saving && (
                    <button onClick={() => onSave(author, { userId: author.suggestedUserId })}
                            title={`Похоже, это ${author.suggestedUserName}`}
                            className="inline-flex items-center gap-1.5 rounded-full bg-amber-50 px-3 py-1.5 text-[12px] font-semibold text-amber-700 ring-1 ring-amber-200 transition hover:bg-amber-100 active:scale-[0.97]">
                        <Wand2 size={12} /> {author.suggestedUserName}
                    </button>
                )}
                <div className="relative">
                    <select value={author.userId ?? ''} disabled={author.isBot || saving}
                            onChange={(e) => onSave(author, { userId: e.target.value ? Number(e.target.value) : null })}
                            className={`w-56 appearance-none rounded-xl border-0 px-3.5 py-2 pr-8 text-[13px] font-medium focus:outline-none focus:ring-2 focus:ring-blue-500/70 disabled:cursor-not-allowed ${
                                author.userId ? 'bg-emerald-50 text-emerald-800 ring-1 ring-emerald-200'
                                              : 'bg-slate-100 text-slate-600'}`}>
                        <option value="">— не привязан —</option>
                        {optGroups.map((g) => (
                            <optgroup key={g.label} label={g.label}>
                                {g.items.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
                            </optgroup>
                        ))}
                    </select>
                    <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-slate-400">
                        {saving ? <Loader2 size={13} className="animate-spin" />
                                : author.userId ? <Link2 size={13} className="text-emerald-500" />
                                : <svg width="10" height="6" viewBox="0 0 10 6" fill="none"><path d="M1 1l4 4 4-4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round"/></svg>}
                    </span>
                </div>
                <label className="flex items-center gap-2 text-[12px] font-medium text-slate-500">
                    <IosToggle checked={author.isBot} disabled={saving}
                               onChange={(v) => onSave(author, { isBot: v })} />
                    Бот
                </label>
            </div>
        </div>
    );
}

function AuthorsTab({ apiBaseUrl, headers, showToast, account }) {
    const [data, setData] = useState(null);       // {items, operators} | null = загрузка
    const [error, setError] = useState(null);
    const [savingId, setSavingId] = useState(null);
    const [filter, setFilter] = useState('');

    const load = () => {
        setData(null); setError(null);
        axios.get(`${apiBaseUrl}/api/wazzup/authors`, { headers: headers(), params: { account } })
            .then((r) => setData({ items: r.data.items || [], operators: r.data.operators || [] }))
            .catch(() => setError('Не удалось загрузить авторов'));
    };
    useEffect(() => { load(); /* eslint-disable-next-line */ }, [apiBaseUrl, account]);

    const save = (author, patch) => {
        const next = { userId: author.userId, isBot: author.isBot, ...patch };
        if (patch.isBot) next.userId = null;
        setSavingId(author.authorId);
        axios.post(`${apiBaseUrl}/api/wazzup/authors/map`, {
            authorId: author.authorId, authorName: author.authorName,
            userId: next.isBot ? null : next.userId, isBot: next.isBot, account,
        }, { headers: headers() }).then(() => {
            setSavingId(null);
            const opName = (data.operators.find((o) => o.id === next.userId) || {}).name || null;
            setData((prev) => ({
                ...prev,
                items: prev.items.map((it) => it.authorId === author.authorId
                    ? { ...it, userId: next.isBot ? null : next.userId,
                        userName: next.isBot ? null : opName, isBot: next.isBot }
                    : it),
            }));
        }).catch(() => {
            setSavingId(null);
            showToast?.('Не удалось сохранить привязку', 'error');
        });
    };

    const filtered = (data?.items || []).filter((a) =>
        !filter.trim() || String(a.authorName || '').toLowerCase().includes(filter.trim().toLowerCase()));
    const pending = filtered.filter((a) => !a.userId && !a.isBot);
    const done = filtered.filter((a) => a.userId || a.isBot);

    const renderGroup = (title, list, emptyHint) => (
        <section className="space-y-1.5">
            <div className="flex items-center justify-between">
                <div className={iosGroupLabel}>{title}</div>
                <span className="pr-1 text-[11px] text-slate-400">{list.length}</span>
            </div>
            <div className={`${iosCard} divide-y divide-slate-100 overflow-hidden`}>
                {list.length === 0 && (
                    <div className="px-4 py-5 text-center text-[13px] text-slate-400">{emptyHint}</div>
                )}
                {list.map((a) => (
                    <AuthorRow key={a.authorId} author={a} operators={data.operators}
                               saving={savingId === a.authorId} onSave={save} />
                ))}
            </div>
        </section>
    );

    return (
        <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                    {data && (
                        <>
                            <IosBadge tone="slate">{data.items.length} авторов</IosBadge>
                            {pending.length > 0 && <IosBadge tone="amber">без привязки: {pending.length}</IosBadge>}
                            {data.items.some((a) => a.isBot) && (
                                <IosBadge tone="slate"><Bot size={11} /> ботов: {data.items.filter((a) => a.isBot).length}</IosBadge>
                            )}
                        </>
                    )}
                </div>
                <div className="flex items-center gap-2">
                    <div className="relative">
                        <Search size={13} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                        <input value={filter} onChange={(e) => setFilter(e.target.value)}
                               placeholder="Поиск автора…"
                               className={`${iosInput} w-52 py-2 pl-8 text-[13px]`} />
                    </div>
                    <button onClick={load} className={iosBtnGhost}><RefreshCw size={13} /> Обновить</button>
                </div>
            </div>

            {data === null && !error && (
                <div className={`${iosCard} flex items-center justify-center gap-2 py-12 text-[13px] text-slate-400`}>
                    <Loader2 size={15} className="animate-spin" /> Загрузка…
                </div>
            )}
            {error && (
                <div className={`${iosCard} flex items-center justify-center gap-2 py-10 text-[13px] text-rose-500`}>
                    <AlertCircle size={15} /> {error}
                </div>
            )}
            {data && (
                <>
                    {renderGroup('Требуют привязки', pending,
                        filter ? 'Никого не найдено' : 'Все авторы привязаны — отлично')}
                    {renderGroup('Привязанные и боты', done,
                        'Пока пусто: привяжите авторов к операторам или отметьте ботов')}
                    <p className="px-1 text-[11px] text-slate-500">
                        Привязка соединяет автора исходящих сообщений Wazzup с оператором в системе.
                        По ней показатели делятся на Верификаторов и Поток, и по ней же ИИ-оценка
                        относит диалоги к людям: пока автор не привязан, его цифры стоят
                        отдельной строкой «без привязки» и ни в одно направление не попадают.
                        «Бот» исключает авторассылки и интеграции из оценки.
                    </p>
                </>
            )}
        </div>
    );
}

/* Подраздел «Операторы»: аналитика открывается первой — привязка нужна реже,
 * это разовая настройка. */
function OperatorsTab({ apiBaseUrl, headers, showToast, account }) {
    const [subTab, setSubTab] = useState('analytics');
    return (
        <div className="space-y-3">
            <div className="flex w-fit rounded-xl bg-slate-100 p-1">
                <SegButton active={subTab === 'analytics'} onClick={() => setSubTab('analytics')}
                           icon={BarChart3}>Аналитика</SegButton>
                <SegButton active={subTab === 'mapping'} onClick={() => setSubTab('mapping')}
                           icon={Link2}>Привязка</SegButton>
            </div>
            {subTab === 'analytics'
                ? <AnalyticsTab apiBaseUrl={apiBaseUrl} headers={headers} showToast={showToast}
                                account={account} onGoToMapping={() => setSubTab('mapping')} />
                : <AuthorsTab apiBaseUrl={apiBaseUrl} headers={headers} showToast={showToast}
                              account={account} />}
        </div>
    );
}

/* Архив Chat2Desk (SZOV-16) — свой вид, грузится, только когда его открыли. */
const C2dArchiveView = lazyWithRetry(() => import('./C2dArchiveView'));

// Окно «Кастомизация» открывают редко — его код грузится по первому наведению.
const loadCustomizeSheet = () => import('./ChatCustomizeSheet');
const ChatCustomizeSheet = lazyWithRetry(loadCustomizeSheet);

/* Сам раздел: каналы, список чатов, лента и всё, что вокруг них.
 *
 * operator — раздел открыт верификатору в режиме обработки (OperatorWorkspace
 * ниже). Ему оставлено только рабочее: чаты аккаунта «Верификаторы» и кнопка
 * статуса смены (toolbar) рядом с «Обновить». Второго аккаунта, показателей с
 * привязкой и ссылок в сам Wazzup в этом режиме нет — постановка владельца
 * 08.10.2026, и сервер их верификатору тоже не отдаёт (_wazzup_chat_reader_guard).
 * entering — окно только что открылось кнопкой «Начать смену» (workspace.css).
 * writeLock — верификатор не в «Активном» (shiftWriteLock): поле ввода и «Ответить»
 * закрыты, на месте поля — строка ShiftWriteLock (владелец 19.10.2026). */
function ChatsWorkspace(props) {
    /* initialChat — цель перехода по ссылке (chatLink.js): либо пара
       «канал/чат», либо один номер телефона. Гасим её через
       onInitialChatConsumed, как это делает витрина вики со слагом статьи. */
    const { apiBaseUrl, withAccessTokenHeader, showToast, initialChat, onInitialChatConsumed, user,
        operator = false, potok = false, toolbar = null, entering = false, writeLock = null,
        embed = false, onLogout = null,
        /* Раздел со своим аккаунтом — «Чаты Тез» (18.12.2026): переписка ChatApp отдела Тез КЦ.
           Переключателя аккаунтов Wazzup, архива Chat2Desk, карточек водителя amoCRM и ссылок в
           Wazzup у него нет; справа — карточка клиента «Запросов КЦ» (sidePanel). */
        accountScope = null, view: sectionView = WAZZUP_CHATS_VIEW, title = 'Архивные чаты', subtitle = '',
        sidePanel = null } = props;
    const scoped = Boolean(accountScope);
    const headers = () => (withAccessTokenHeader ? withAccessTokenHeader() : {});
    /* Кому вообще есть смысл спрашивать сервер про обработку: верификатору и
       супер-админу (wazzup/access.py). Это подсказка, а не право — решает ответ
       /api/wazzup/pilot; она лишь избавляет остальных от запроса и живого потока. */
    const mayProcess = operator || normalizeRole(user?.role) === 'super_admin';
    const typing = useMemo(() => createChatTypingStore({ ownerId: user?.id, account: accountScope || 'op' }),
        [user?.id, accountScope]);
    useEffect(() => () => typing.clear(), [typing]);
    /* Открытые вложения и распознанный текст держатся в памяти вкладки
       (attachmentCache.js) — и принадлежат одному человеку: вошёл другой, и
       накопленное сбрасывается. */
    useEffect(() => { attachmentCache.setOwner(user?.id); }, [user?.id]);
    /* Очередь исходящих (sendQueue.js) одна на вкладку и принадлежит человеку:
       вошёл другой — неотправленное прежнего под его учёткой не уйдёт. */
    const tokenHeaders = useRef(withAccessTokenHeader);
    tokenHeaders.current = withAccessTokenHeader;
    useEffect(() => {
        if (!mayProcess) return;
        configureSendQueue({ apiBaseUrl, ownerId: user?.id ?? null, authorName: user?.name || '',
            headers: () => (tokenHeaders.current ? tokenHeaders.current() : {}) });
    }, [mayProcess, apiBaseUrl, user?.id, user?.name]);
    const [mainTab, setMainTab] = useState('chats');
    /* «Архив Chat2Desk» — третий источник раздела рядом с аккаунтами Wazzup: переписка
       СЗоВ до переезда в Syntony, только чтение. Чаты Wazzup при этом не размонтируются —
       выбранный чат и поиск ждут возврата. Открыт супер-админам и Омаровой Ару
       (c2dArchive.js, canReadC2dArchive); верификатору, «Потоку» и окну CRM его нет. */
    const archiveAllowed = !operator && !embed && !scoped && canReadC2dArchive(user);
    const [archive, setArchive] = useState(false);
    const showArchive = archiveAllowed && archive;
    // Открытый однажды архив остаётся смонтированным: поиск и открытый чат ждут возврата.
    const [archiveMounted, setArchiveMounted] = useState(false);

    /* Аккаунт Wazzup, в который смотрит раздел. Стартовый — из ссылки на чат
       (account=potok), иначе основной. Загрузчики читают аккаунт через ref, а
       не из state: переход по ссылке на чат «Потока» переключает аккаунт и в том
       же тике грузит чат — state к этому моменту ещё старый. */
    const [account, setAccount] = useState(accountScope || (operator ? 'op' : normalizeWazzupAccount(initialChat?.account)));
    // Режим обработки (писать, «ждут ответа», заметки) — у «Верификаторов» и «Чатов Тез».
    const processing = isProcessingAccount(account);
    const accountRef = useRef(account);
    accountRef.current = account;
    const [accounts, setAccounts] = useState(null);      // из /api/wazzup/accounts
    const accountList = accounts || FALLBACK_ACCOUNTS;
    const loadAccounts = () => {
        axios.get(`${apiBaseUrl}/api/wazzup/accounts`, { headers: headers() })
            .then((r) => setAccounts(r.data.items?.length ? r.data.items : FALLBACK_ACCOUNTS))
            .catch(() => setAccounts(FALLBACK_ACCOUNTS));
    };

    const [channels, setChannels] = useState(null);       // null = загрузка
    const [chats, setChats] = useState(null);
    const [chatsTotal, setChatsTotal] = useState(0);
    const [chatsError, setChatsError] = useState(null);
    const [search, setSearch] = useState('');
    const [appliedSearch, setAppliedSearch] = useState('');
    // Поиск по тексту сообщений — блок «Сообщения» под найденными чатами.
    const messageSearch = useMessageSearch({ apiBaseUrl, headers, account });
    // Строка «Сообщений», с которой открыт чат: она отмечена в списке.
    const [searchFocusId, setSearchFocusId] = useState(null);
    // Сообщение, на котором откроется грузящаяся лента (useThreadEnd).
    const threadFocus = useRef(null);
    const [selected, setSelected] = useState(null);       // {channelId, chatId, ...}
    const [thread, setThread] = useState(null);
    const [inboundTime, setInboundTime] = useState(null);
    const [replySelection, setReplySelection] = useState(null);
    const [attachmentSelection, setAttachmentSelection] = useState(null);
    const [noteComposerKey, setNoteComposerKey] = useState(null);
    /* Панель карточки водителя справа. Остаётся открытой при переходе к другому
       чату — верификатор идёт по чатам подряд, и каждый раз открывать её заново
       незачем; у чата без карточки в ней «не заполнена» и «Заполнить». */
    // У «Чатов Тез» карточка клиента открыта сразу — как у линии: номер звонящего — карточка (владелец 18.12.2026).
    const [cardPanelOpen, setCardPanelOpen] = useState(scoped);
    const [threadHasMore, setThreadHasMore] = useState(false);
    const [threadLoadingMore, setThreadLoadingMore] = useState(false);
    /* Переход по ссылке: пока номер разрешается в чат, лента не имеет права
       показывать «Выберите чат слева» — человек пришёл по ссылке и решил бы,
       что она не сработала. deepLinkMiss — то, что найти не удалось. */
    const [deepLinkResolving, setDeepLinkResolving] = useState(false);
    const [deepLinkMiss, setDeepLinkMiss] = useState('');
    // Номер подошёл нескольким чатам: выбор за человеком, но сказать об этом
    // надо словами — иначе экран не отличить от обычного входа без ссылки.
    const [deepLinkMany, setDeepLinkMany] = useState('');
    /* Адрес того же чата в самом Wazzup — для промаха по ТОЧНОЙ паре: пара
       известна, и отправлять человека в корень воркспейса, когда можно открыть
       конкретный диалог, незачем. Для формы-номера канал неизвестен, и здесь
       остаётся пусто. */
    const [deepLinkChatUrl, setDeepLinkChatUrl] = useState('');
    const initialChatDone = useRef('');
    const deepLinkRequest = useRef(null);
    // Цель ссылки ещё не разрешена — эффект синхронизации адреса ждёт.
    const deepLinkPending = useRef(false);
    const chatsRequest = useRef({ id: 0, controller: null });
    const threadRequest = useRef({ id: 0, controller: null });
    const threadBox = useRef(null);
    const quoteHighlight = useRef({ node: null, timer: null });
    const selectedKey = pilotChatKey(account, selected);
    const attachmentThread = useRef([]);
    const openAttachment = useCallback((message, videoOnly = false) => {
        if (!selected) return;
        warmAttachmentViewer(attachmentPreviewKind(message));
        const items = buildAttachmentGroup(attachmentThread.current, message)
            .filter((item) => !videoOnly || attachmentPreviewKind(item) === 'video');
        setAttachmentSelection((current) => ({ key: selectedKey, chat: { ...selected }, account,
            ownerId: user?.id, apiBaseUrl, videoOnly, message: { ...message }, items,
            detached: current?.key === selectedKey && Boolean(current.detached) }));
    }, [selectedKey, selected, account, user?.id, apiBaseUrl]);
    const selectAttachment = useCallback((message) => {
        setAttachmentSelection((current) => {
            if (!current || current.key !== attachmentSelection?.key) return current;
            const item = current.items.find((item) => item.messageId === message.messageId);
            return item ? { ...current, message: item } : current;
        });
    }, [attachmentSelection?.key]);
    const setAttachmentDetached = useCallback((detached) => {
        setAttachmentSelection((current) => current && current.key === attachmentSelection?.key
            ? { ...current, detached } : current);
    }, [attachmentSelection?.key]);
    const chooseReply = useCallback((message) => {
        setNoteComposerKey(null);
        setReplySelection({ key: selectedKey, message: { ...message } });
    }, [selectedKey]);
    const cancelReply = useCallback((messageId) => {
        setReplySelection((current) => current?.key === selectedKey
            && (!messageId || current.message.messageId === messageId) ? null : current);
    }, [selectedKey]);
    // Короткая обводка пузыря: сюда привела цитата или поиск.
    const flashMessage = useCallback((row, ms = 1400) => {
        clearTimeout(quoteHighlight.current.timer);
        quoteHighlight.current.node?.removeAttribute('data-quote-highlight');
        row.dataset.quoteHighlight = 'true';
        quoteHighlight.current = { node: row, timer: setTimeout(() => {
            row.removeAttribute('data-quote-highlight');
        }, ms) };
    }, []);
    const jumpToQuote = useCallback((messageId) => {
        const row = messageRow(threadBox.current, messageId);
        if (!row) {
            showToast?.(operator || scoped ? 'Исходное сообщение не загружено. Нажмите «Более ранние».'
                : 'Исходное сообщение не загружено. Нажмите «Более ранние» или откройте чат в Wazzup.', 'info');
            return;
        }
        row.scrollIntoView({ block: 'center', behavior: window.matchMedia?.('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth' });
        flashMessage(row);
    }, [showToast, operator, flashMessage]);
    useEffect(() => {
        setReplySelection(null);
        // A floating attachment keeps the original conversation snapshot.
        // Returning it to a modal does not change the chat open behind it.
        setAttachmentSelection((current) => current?.detached ? current : null);
        setNoteComposerKey(null);
        return () => {
            clearTimeout(quoteHighlight.current.timer);
            quoteHighlight.current.node?.removeAttribute('data-quote-highlight');
        };
    }, [selectedKey]);
    const searchDebounce = useRef(null);
    useEffect(() => () => {
        deepLinkRequest.current?.abort();
        initialChatDone.current = '';
        clearTimeout(searchDebounce.current);
    }, []);
    // Личные черновики (chatDrafts.js): «Черновик: …» в списке видит только их автор.
    const draftOwner = processing && mayProcess ? user?.id ?? null : null;
    const drafts = useChatDrafts(draftOwner);
    // Тема окна (chatThemes.js) — личная; в тёмном режиме портала окно и так тёмное.
    const portalDark = usePortalDark();
    const chatTheme = useChatTheme(user?.id ?? null);
    const themed = !portalDark && chatTheme.applied.id !== 'standard';
    useThemeMenus(themed ? chatTheme.applied.id : null);
    /* Обои (chatWallpaper.js) — тоже личные и, как темы, только в светлом
       портале. Тема, обои и их вид настраиваются в одном окне «Кастомизация»;
       кнопки нет, когда настраивать нечего. */
    const wallpaper = useChatWallpaper(!portalDark && wallpaperAllowed(user?.id) ? user?.id ?? null : null,
        { apiBaseUrl, headers });
    const wallpaperShown = Boolean(wallpaper.wallpaper && wallpaper.url);
    const admin = isAdminLikeRole(user?.role);
    const customizable = !portalDark && (chatTheme.themes.length > 1 || wallpaper.mayUpload
        || Boolean(wallpaper.wallpaper) || admin);
    const chatPane = useRef(null);
    /* Превью в окне — копия окна переписки тех же пропорций: размер берём в
       момент открытия. Окно остаётся смонтированным после первого открытия —
       иначе закрытию нечем было бы сыграть. */
    const [customize, setCustomize] = useState({ open: false, mounted: false, pane: null });
    const openCustomize = () => {
        const box = chatPane.current?.getBoundingClientRect();
        setCustomize({ open: true, mounted: true, pane: box && box.width > 200 && box.height > 200
            ? { width: Math.round(box.width), height: Math.round(box.height) } : null });
    };
    const closeCustomize = useCallback(() => setCustomize((current) => ({ ...current, open: false })), []);
    const outbox = useChatOutbox(processing && mayProcess ? selectedKey : '');
    // Свои сообщения, которые архив ещё не подтвердил (sendQueue.js).
    const localMessages = useMemo(() => outboxMessages(thread, outbox), [thread, outbox]);
    // Строка архива пришла — локальная копия больше не нужна.
    useEffect(() => { if (thread && outbox.length) settleOutbox(thread); }, [thread, outbox]);
    /* Сбой отправки виден не только в своём чате: оператор, нажав Enter, уже в
       следующем. Отметка в списке держится, пока сбой не решён, и одно
       уведомление — на каждый новый сбой не в открытом чате. */
    const allOutbox = useOutbox();
    const sendProblems = useMemo(() => (mayProcess ? outboxProblems(allOutbox) : []), [allOutbox, mayProcess]);
    const problemChats = useMemo(() => new Set(sendProblems.map(chatKeyOf)), [sendProblems]);
    const toastRef = useRef(showToast);
    toastRef.current = showToast;
    const chatsRef = useRef(chats);
    chatsRef.current = chats;
    const notifiedProblems = useRef(null);
    // «Изменить» у отклонённого сообщения: его текст возвращается в поле этого чата.
    const [draftRestore, setDraftRestore] = useState(null);
    const editFailed = useCallback((clientMessageId) => {
        const text = takeBackMessage(clientMessageId);
        if (text !== null) setDraftRestore({ key: selectedKey, id: clientMessageId, text });
    }, [selectedKey]);
    const pilotView = useRef({});
    pilotView.current = { key: pilotChatKey(account, selected), thread, selected, account, mainTab };
    const pilotRefresh = useRef({ id: 0, controller: null });
    const liveChatSummaries = useRef({ seq: 0, items: new Map() });
    const [unreadOnly, setUnreadOnly] = useState(false);
    // Строка, у которой раскрыты «Чаты по каналам» (одна за раз).
    const [channelsOpen, setChannelsOpen] = useState('');
    const unread = useSharedChatUnread({
        enabled: processing && mayProcess, account,
        active: mainTab === 'chats', selected, thread, box: threadBox, apiBaseUrl, headers,
        // Свой ответ гасит ожидание чата в момент нажатия, не дожидаясь Wazzup.
        outbox: allOutbox,
    });

    const channelName = useMemo(() => {
        const map = {};
        (channels || []).forEach((c) => { map[c.channelId] = c.name || c.plainId || c.channelId; });
        return map;
    }, [channels]);

    const loadChannels = () => {
        const acc = accountRef.current;
        axios.get(`${apiBaseUrl}/api/wazzup/channels`, { headers: headers(), params: { account: acc } })
            .then((r) => { if (accountRef.current === acc) setChannels(r.data.items || []); })
            .catch(() => { setChannels([]); showToast?.('Не удалось загрузить каналы', 'error'); });
    };

    /* Отдаёт промис со строками страницы. Поиск по ссылке-номеру использует
       тот же запрос; точный чат вне страницы получает метаданные отдельно,
       не меняя список, общее количество и offset следующей страницы.

       МАССИВ — это ответ сервера, и только он. Отмена, устаревший ответ и
       ошибка отдают null: пустой массив в этих ветках означал бы «чатов нет»,
       и переход по ссылке на нём закрывал бы уже открытую переписку и вешал
       ложную плашку «чат не найден» — достаточно было соседнему запросу
       отменить наш или токену истечь. */
    const loadChats = ({ reset = true, q = appliedSearch, silent = false } = {}) => {
        if (silent && chatsRequest.current.loading) return Promise.resolve(false);
        chatsRequest.current.controller?.abort();
        const controller = new AbortController();
        const requestId = chatsRequest.current.id + 1;
        chatsRequest.current = { id: requestId, controller, loading: true };
        const offset = reset ? 0 : (chats?.length || 0);
        const requestAccount = accountRef.current;
        const liveSeq = liveChatSummaries.current.seq;
        if (reset && !silent) { setChats(null); setChatsError(null); }
        return axios.get(`${apiBaseUrl}/api/wazzup/chats`, {
            headers: headers(), signal: controller.signal,
            params: { q: q || undefined,
                      limit: silent ? Math.min(100, Math.max(PAGE_SIZE, chats?.length || 0)) : PAGE_SIZE, offset,
                      account: accountRef.current },
        }).then((r) => {
            if (requestId !== chatsRequest.current.id || requestAccount !== accountRef.current) return null;
            const responseItems = new Map((r.data.items || []).map((chat) => [pilotChatKey(requestAccount, chat), chat]));
            if (isProcessingAccount(requestAccount)) for (const [key, event] of liveChatSummaries.current.items) {
                if (event.seq <= liveSeq) continue;
                const chat = event.chat;
                const query = q.trim().toLowerCase();
                if (!query || [chat.contactName, chat.contactPhone, chat.chatId]
                    .some((value) => String(value || '').toLowerCase().includes(query))) responseItems.set(key, mergeChatRow(responseItems.get(key), chat));
                else responseItems.delete(key);
            }
            r.data.items = [...responseItems.values()].sort((a,b) => new Date(b.lastMessageAt || 0) - new Date(a.lastMessageAt || 0));
            setChatsTotal(r.data.total || 0);
            setChatsError(null);
            if (silent) setSelected((prev) => prev && (
                (r.data.items || []).find((chat) => chat.channelId === prev.channelId && chat.chatId === prev.chatId) || prev
            ));
            setChats((prev) => {
                if (!silent && reset) return r.data.items || [];
                const byId = new Map((prev || []).map((chat) => [pilotChatKey(accountRef.current, chat), chat]));
                (r.data.items || []).forEach((chat) => {
                    const key = pilotChatKey(accountRef.current, chat);
                    byId.set(key, mergeChatRow(byId.get(key), chat));
                });
                return [...byId.values()].sort((a, b) => new Date(b.lastMessageAt || 0) - new Date(a.lastMessageAt || 0));
            });
            return r.data.items || [];
        }).catch((e) => {
            if (axios.isCancel?.(e) || e.name === 'CanceledError') return null;
            if (requestId !== chatsRequest.current.id) return null;
            setChats((prev) => prev || []);
            setChatsError('Не удалось загрузить чаты');
            if (silent) throw e;
            return null;
        }).finally(() => {
            if (requestId === chatsRequest.current.id) chatsRequest.current.loading = false;
        });
    };

    /* focus — сообщение из поиска: сервер отдаёт ленту от него до конца, и
       useThreadEnd ставит его посередине окна вместо конца ленты. */
    const loadThread = (chat, { before = null, focus = null } = {}) => {
        pilotRefresh.current.controller?.abort();
        pilotRefresh.current.id += 1;
        threadRequest.current.controller?.abort();
        const controller = new AbortController();
        const requestId = threadRequest.current.id + 1;
        const requestAccount = accountRef.current;
        threadRequest.current = { id: requestId, controller };
        if (!before) {
            setThread(null); setThreadLoadingMore(false);
            threadFocus.current = focus ? { key: pilotChatKey(requestAccount, chat), messageId: focus,
                done: (row) => {
                    if (row) flashMessage(row, 2200);
                    else showToast?.('Сообщение не найдено в переписке — возможно, его удалили', 'info');
                } } : null;
        } else setThreadLoadingMore(true);
        axios.get(`${apiBaseUrl}/api/wazzup/chat-messages`, {
            headers: headers(), signal: controller.signal,
            params: { channel_id: chat.channelId, chat_id: chat.chatId,
                      before: before || undefined, focus: (!before && focus) || undefined, limit: THREAD_PAGE,
                      account: accountRef.current },
        }).then((r) => {
            if (requestId !== threadRequest.current.id || requestAccount !== accountRef.current) return;
            const key = pilotChatKey(requestAccount, chat);
            setInboundTime((previous) => ({ key, at: latestInboundTime(r.data.items,
                latestInboundTime([{ isEcho: false, dt: r.data.lastInboundAt }], previous?.key === key ? previous.at : null)) }));
            setThreadHasMore(Boolean(r.data.hasMore));
            setThreadLoadingMore(false);
            if (before) {
                const box = threadBox.current;
                const prevHeight = box ? box.scrollHeight : 0;
                const prevTop = box ? box.scrollTop : 0;
                setThread((prev) => mergePilotMessages(prev, r.data.items || []));
                // сохранить позицию скролла при подгрузке вверх
                requestAnimationFrame(() => {
                    if (box) box.scrollTop = prevTop + box.scrollHeight - prevHeight;
                });
            } else {
                // В конец ленты её ставит useThreadEnd — после отрисовки, а не по кадру.
                setThread(r.data.items || []);
            }
        }).catch((e) => {
            if (axios.isCancel?.(e) || e.name === 'CanceledError') return;
            if (requestId !== threadRequest.current.id) return;
            setThreadLoadingMore(false);
            // Ленты нет вовсе — искать в ней найденное сообщение незачем.
            if (!before) { threadFocus.current = null; setThread([]); }
            showToast?.('Не удалось загрузить переписку', 'error');
        });
    };

    const refreshPilotThread = async () => {
        const snapshot = pilotView.current;
        if (!isProcessingAccount(snapshot.account) || !snapshot.selected || snapshot.mainTab !== 'chats') return;
        if (snapshot.thread === null || threadLoadingMore) return false;
        pilotRefresh.current.controller?.abort();
        const controller = new AbortController();
        const id = pilotRefresh.current.id + 1;
        pilotRefresh.current = { id, controller };
        try {
            const { data } = await axios.post(`${apiBaseUrl}/api/wazzup/pilot/refresh`, {
                account: snapshot.account, channelId: snapshot.selected.channelId, chatId: snapshot.selected.chatId,
                messageIds: snapshot.thread.slice(-2000).map((message) => message.messageId),
            }, { headers: headers(), signal: controller.signal });
            if (id !== pilotRefresh.current.id || snapshot.key !== pilotView.current.key) return;
            setInboundTime((previous) => ({ key: snapshot.key, at: latestInboundTime(data.items,
                latestInboundTime([{ isEcho: false, dt: data.lastInboundAt }], previous?.key === snapshot.key ? previous.at : null)) }));
            const box = threadBox.current;
            const atBottom = box && box.scrollHeight - box.scrollTop - box.clientHeight < 80;
            setThread((prev) => data.reset ? data.items : mergePilotMessages(prev, data.items));
            if (data.reset) setThreadHasMore(Boolean(data.hasMore));
            if (atBottom) requestAnimationFrame(() => {
                if (box && snapshot.key === pilotView.current.key) box.scrollTop = box.scrollHeight;
            });
        } catch (error) {
            if (!controller.signal.aborted) throw error;
        }
    };
    const applyPilotChanges = (changes) => {
        const acc = accountRef.current;
        if (!isProcessingAccount(acc)) return { thread: false, list: false };
        unread.apply(changes.filter((event) => event.kind !== 'note'));
        const snapshot = pilotView.current;
        const noteChanges = changes.filter((event) => event.kind === 'note'
            && pilotChatKey(acc, event) === snapshot.key);
        noteChanges.forEach((event) => notes.apply(event));
        const relevant = changes.filter((event) => event.kind !== 'unread' && event.kind !== 'note');
        const current = relevant.filter((event) => pilotChatKey(acc, event) === snapshot.key);
        if (current.some((event) => event.message?.isEcho === false)) {
            setInboundTime((previous) => ({ key: snapshot.key, at: latestInboundTime(
                current.flatMap((event) => event.message ? [event.message] : []),
                previous?.key === snapshot.key ? previous.at : null) }));
        }
        const box = threadBox.current;
        const atBottom = box && box.scrollHeight - box.scrollTop - box.clientHeight < 80;
        if (atBottom && noteChanges.some((event) => event.note)) requestAnimationFrame(() => {
            if (snapshot.key === pilotView.current.key && box) box.scrollTop = box.scrollHeight;
        });
        if (snapshot.thread !== null && current.length) {
            setThread((prev) => {
                const known = new Set((prev || []).map((message) => message.messageId));
                const incoming = current.flatMap((event) => event.message ? [event.message]
                    : event.statusOnly && known.has(event.messageId) ? [{ messageId: event.messageId, status: event.status }] : []);
                return incoming.length ? mergePilotMessages(prev, incoming) : prev;
            });
            if (atBottom && current.some((event) => event.message)) requestAnimationFrame(() => {
                if (snapshot.key === pilotView.current.key && box) box.scrollTop = box.scrollHeight;
            });
        }
        const summaries = relevant.filter((event) => event.chat && event.affectsList !== false).map((event) => event.chat);
        if (summaries.length) {
            for (const chat of summaries) {
                const cache = liveChatSummaries.current;
                const key = pilotChatKey(acc, chat);
                cache.items.delete(key);
                cache.items.set(key, { chat, seq: ++cache.seq });
                if (cache.items.size > 1000) cache.items.delete(cache.items.keys().next().value);
            }
            setSelected((prev) => summaries.find((chat) => pilotChatKey(acc, chat) === pilotChatKey(acc, prev)) || prev);
            setChats((prev) => {
                if (!prev) return prev;
                const byId = new Map(prev.map((chat) => [pilotChatKey(acc, chat), chat]));
                for (const chat of summaries) {
                    const q = appliedSearch.trim().toLowerCase();
                    const matches = !q || [chat.contactName, chat.contactPhone, chat.chatId].some((s) => String(s || '').toLowerCase().includes(q));
                    if (matches) byId.set(pilotChatKey(acc, chat), mergeChatRow(byId.get(pilotChatKey(acc, chat)), chat));
                    else byId.delete(pilotChatKey(acc, chat));
                }
                return [...byId.values()].sort((a,b) => new Date(b.lastMessageAt || 0) - new Date(a.lastMessageAt || 0));
            });
        }
        // Доставлено/прочитано последнего сообщения — сразу в галочки строки списка.
        const deliveries = relevant.filter((event) => event.statusOnly === true && event.status);
        if (deliveries.length) setChats((prev) => applyDeliveryToRows(prev, deliveries, acc));
        return {
            notes: noteChanges.some((event) => !event.note),
            thread: current.some((event) => !event.statusOnly && (!event.message || snapshot.thread === null)),
            list: relevant.some((event) => event.affectsList !== false && !event.chat),
        };
    };
    const pilot = useChatPilot({ apiBaseUrl, mayProcess, account, active: mainTab === 'chats', headers,
        selected, refreshThread: refreshPilotThread, refreshList: () => loadChats({ silent: true }),
        onChanges: applyPilotChanges, refreshUnread: unread.refresh, refreshNotes: () => notes.refresh(),
        onTyping: typing.apply, clearTyping: typing.hide,
        onCards: (events) => events.forEach((event) => driverCard.apply(event)),
        refreshCards: () => driverCard.refresh() });
    /* Принятое сервером сообщение приходит строкой архива по живому потоку за
       доли секунды, поэтому после отправки лента и список больше не
       перечитываются. Страховка — только если строки нет: без потока сразу,
       с потоком — если событие всё же потерялось. */
    const acceptedIds = localMessages.filter((message) => message.local.state === 'sent')
        .map((message) => message.clientMessageId).join('|');
    const live = pilot.connection === 'live';
    const refreshers = useRef({});
    refreshers.current = { thread: refreshPilotThread, list: () => loadChats({ silent: true }) };
    const retryOutboxMessage = useCallback(async (id) => {
        await retryMessage(id);
        // The checked message/candidate may have arrived while SSE was offline.
        await refreshers.current.thread().catch(() => {});
    }, []);
    useEffect(() => {
        if (!acceptedIds) return undefined;
        // Каждое новое принятое сообщение заводит свою проверку: сверка, ушедшая
        // раньше ответа на него, его строку принести не могла.
        let attempts = 0;
        let timer = setTimeout(function check() {
            attempts += 1;
            refreshers.current.thread().catch(() => {});
            if (!live) Promise.resolve(refreshers.current.list()).catch(() => {});
            if (attempts < 3) timer = setTimeout(check, 3000);
        }, live ? 4000 : 600);
        // Строка так и не пришла — локальная копия всё равно уходит по сроку.
        const expiry = setTimeout(() => settleOutbox(pilotView.current.thread || []), 2 * 60 * 1000 + 1000);
        return () => { clearTimeout(timer); clearTimeout(expiry); };
    }, [acceptedIds, live]);
    useEffect(() => {
        const seen = notifiedProblems.current;
        if (seen === null) {
            // Сбои, которые были до открытия раздела, уже отмечены в списке.
            notifiedProblems.current = new Set(sendProblems.map((item) => item.clientMessageId));
            return;
        }
        for (const item of sendProblems) {
            if (seen.has(item.clientMessageId)) continue;
            seen.add(item.clientMessageId);
            const key = chatKeyOf(item);
            if (key === pilotView.current.key && pilotView.current.mainTab === 'chats') continue;
            const chat = (chatsRef.current || []).find((row) => pilotChatKey(accountRef.current, row) === key);
            const who = chat?.contactName || chat?.contactPhone || item.chatId;
            toastRef.current?.(item.state === 'failed'
                ? `Сообщение для ${who} не отправлено — откройте этот чат`
                : `Сообщение для ${who} не подтверждено — откройте этот чат`, 'error');
        }
    }, [sendProblems]);
    /* Своё новое сообщение всегда видно: лента прокручивается к нему. Строка
       сбоя под пузырём появляется позже — её докручиваем, только если человек
       и так внизу, а не читает историю выше. */
    const localSignature = localMessages.map((message) => `${message.messageId}:${message.local.state}`).join('|');
    const lastLocalCount = useRef(0);
    useEffect(() => {
        const box = threadBox.current;
        const grew = localMessages.length > lastLocalCount.current;
        lastLocalCount.current = localMessages.length;
        if (!box || !localSignature) return;
        if (grew || box.scrollHeight - box.scrollTop - box.clientHeight < 200) requestAnimationFrame(() => {
            box.scrollTop = box.scrollHeight;
        });
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [localSignature]);
    // Открытый чат — с последних сообщений, и лента держится на них, пока человек внизу.
    useThreadEnd(threadBox, { chatKey: selectedKey, loaded: thread !== null, focus: threadFocus });
    const attachmentAllowed = Boolean(attachmentSelection
        && attachmentSelection.account === account && attachmentSelection.ownerId === user?.id
        && attachmentSelection.apiBaseUrl === apiBaseUrl
        && (attachmentSelection.videoOnly || (pilot.enabled
            && !pilot.capability?.excludedChannelIds?.includes(attachmentSelection.chat.channelId))));
    useEffect(() => {
        if (!attachmentAllowed) setAttachmentSelection(null);
    }, [attachmentAllowed]);
    // Заготовке чата из «+» (newChat.js) заметки, карточка и ссылка ни к чему: чата ещё нет.
    const notesEnabled = pilot.enabled && mainTab === 'chats' && Boolean(selected) && !selected.isNew
        && !pilot.capability?.excludedChannelIds?.includes(selected?.channelId);
    const notes = useInternalNotes({ enabled: notesEnabled, chat: selected, apiBaseUrl, headers, account });
    // Текст голосовых открытого чата — всем, кто читает переписку (wazzup/voice.py).
    const voice = useVoiceTranscripts({ account, chat: mainTab === 'chats' ? selected : null, thread,
        apiBaseUrl, headers });
    /* Карточка водителя (ChatDriverCard.jsx) — у каждого чата Верификаторов,
       кроме номеров, которые обрабатывает Syntony (GLOBAL_CHANNEL_IDS). Видят её все, кому открыта
       переписка; заполнять может тот, кто обрабатывает (решает сервер, canEdit). */
    const driverCardEnabled = account === 'op' && !potok && Boolean(selected?.channelId && selected?.chatId)
        && !selected.isNew && !GLOBAL_CHANNEL_IDS.has(selected.channelId);
    const driverCard = useDriverCard({ enabled: driverCardEnabled, chat: selected, apiBaseUrl, headers,
        live: pilot.enabled && pilot.connection === 'live' });
    // Ждущие ответа — вверху списка (chatListOrder.js); счётчик ведётся у аккаунтов обработки.
    const waiting = useMemo(() => (processing ? { items: unread.items, ready: unread.ready } : null),
        [processing, unread.items, unread.ready]);
    /* Тот же счётчик — в боковой панели портала (chatWaitingBadge.js). Пока
       раздел открыт на «Чатах», число ведёт он своим потоком, а сторож портала
       молчит: второй поток вкладке не нужен. */
    const countsWaiting = processing && pilot.enabled && mainTab === 'chats';
    useEffect(() => (countsWaiting ? claimSectionWaiting(account) : undefined), [countsWaiting, account]);
    useEffect(() => {
        if (countsWaiting && unread.ready) publishWaiting(unread.chats, 'section', account);
    }, [countsWaiting, unread.ready, unread.chats, account]);
    const visibleChats = useMemo(() => orderChatList(chats, waiting, {
        unreadOnly: unreadOnly && pilot.enabled, search: appliedSearch, account,
    }), [chats, waiting, unreadOnly, pilot.enabled, appliedSearch, account]);
    // «Ожидают ответа» — про чаты, а не про сообщения с текстом.
    const searchHitsShown = !(unreadOnly && pilot.enabled) && Boolean(appliedSearch) && Boolean(messageSearch.query);
    const selectedChannel = (channels || []).find((channel) => channel.channelId === selected?.channelId);
    const pilotChannelCanSend = pilot.enabled && pilot.capability?.canSend && selected?.chatType === 'whatsapp'
        && !pilot.capability.excludedChannelIds?.includes(selected.channelId)
        && selectedChannel?.state === 'active' && ['whatsapp', 'wapi'].includes(selectedChannel?.transport);
    const pilotCanSend = pilotChannelCanSend && !writeLock;
    // Каналы «+» считает сервер (wazzup/new_chat.py); писать первыми — то же письмо клиенту.
    const newChatChannelIds = useMemo(() => pilot.capability?.newChatChannelIds || [], [pilot.capability]);
    const canStartChats = pilot.enabled && processing && Boolean(pilot.capability?.canSend)
        && !writeLock && newChatChannelIds.length > 0;
    useEffect(() => {
        if (pilot.enabled && selected && thread !== null) refreshPilotThread().catch(() => {});
        return () => {
            pilotRefresh.current.controller?.abort();
            pilotRefresh.current.id += 1;
        };
        // Reconcile after initial history loads as well as after changing the chat.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [pilot.enabled, pilotChatKey(account, selected), thread === null, threadLoadingMore]);

    // Список аккаунтов нужен переключателю, а у верификатора его нет (и ручка ему закрыта).
    useEffect(() => { if (!operator && !scoped) loadAccounts(); loadChannels(); loadChats(); /* eslint-disable-next-line */ }, [apiBaseUrl]);

    /* Переключение аккаунта — это смена источника целиком: каналы, список,
       открытая переписка и поиск относятся к прошлому аккаунту и сбрасываются.
       Ref обновляем сразу, чтобы загрузчики этого же тика пошли в новый аккаунт. */
    const switchAccount = (next) => {
        const key = normalizeWazzupAccount(next);
        if (scoped || (operator && key !== 'op')) return;
        if (key === accountRef.current) return;
        deepLinkRequest.current?.abort();
        clearTimeout(searchDebounce.current);
        accountRef.current = key;
        setAccount(key);
        setUnreadOnly(false);
        // Карточки водителя есть только у Верификаторов.
        if (key !== 'op') setMainTab((tab) => (tab === 'cards' ? 'chats' : tab));
        chatsRequest.current.controller?.abort();
        threadRequest.current.controller?.abort();
        setSearch(''); setAppliedSearch('');
        messageSearch.reset(); setSearchFocusId(null);
        setSelected(null); setThread(null); setThreadHasMore(false);
        setDeepLinkResolving(false);
        setDeepLinkMiss(''); setDeepLinkMany(''); setDeepLinkChatUrl('');
        deepLinkPending.current = false;
        setChannels(null);
        loadChannels();
        loadChats({ reset: true, q: '' });
    };

    const onSearchInput = (value) => {
        deepLinkRequest.current?.abort();
        setDeepLinkResolving(false);
        setSearch(value);
        // Человек взялся искать сам — плашки про ссылку больше не про него.
        setDeepLinkMiss(''); setDeepLinkMany(''); setDeepLinkChatUrl('');
        deepLinkPending.current = false;
        clearTimeout(searchDebounce.current);
        searchDebounce.current = setTimeout(() => {
            setAppliedSearch(value.trim());
            // Чаты по имени и номеру и сообщения по тексту — двумя запросами разом.
            loadChats({ q: value.trim() });
            messageSearch.search(value);
        }, 350);
    };

    const openChat = (chat, { focus = null } = {}) => {
        deepLinkRequest.current?.abort();
        setDeepLinkResolving(false);
        setSelected(chat);
        setThreadHasMore(false);
        setDeepLinkMiss(''); setDeepLinkMany(''); setDeepLinkChatUrl('');
        deepLinkPending.current = false;
        if (!focus) setSearchFocusId(null);
        loadThread(chat, { focus });
    };

    /* «+» (newChat.js): номер, которому уже писали в этом канале, открывает свой
       чат; новый — заготовку, которую заведёт первое сообщение. Сбой проверки —
       строкой в окне «+», а не тостом: окно остаётся открытым с набранным. */
    const startNewChat = async ({ channelId, phone, name }) => {
        let row = null;
        try {
            const { data } = await axios.get(`${apiBaseUrl}/api/wazzup/chats`, {
                headers: headers(), params: { account: accountRef.current, channel_id: channelId, chat_id: phone, limit: 1 },
            });
            row = findWazzupChatExact(data.items || [], { channelId, chatId: phone });
        } catch (error) {
            throw new Error('Не удалось проверить номер. Попробуйте ещё раз.');
        }
        setMainTab('chats');
        openChat(row || draftChat({ channelId, phone, name }));
    };

    /* Первое сообщение заготовки несёт newChat — им сервер и заводит чат
       (wazzup/new_chat.py). Дальше заготовку заменяет настоящая строка чата. */
    const sendMessage = (message) => enqueueMessage(selected?.isNew
        && pilotChatKey(account, selected) === pilotChatKey(message.account || account, message)
        ? { ...message, newChat: true, contactName: selected.contactName || undefined } : message);

    /* Строка «Сообщений»: чат открывается сразу на найденном. Уже открытый чат,
       где это сообщение загружено, не перечитывается — лента лишь встаёт на него. */
    const openSearchHit = (hit) => {
        setSearchFocusId(hit.messageId);
        const loadedRow = pilotChatKey(accountRef.current, hit.chat) === pilotChatKey(accountRef.current, selected)
            && thread !== null ? messageRow(threadBox.current, hit.messageId) : null;
        if (loadedRow) {
            centerMessageRow(threadBox.current, loadedRow);
            flashMessage(loadedRow, 2200);
            return;
        }
        openChat(hit.chat, { focus: hit.messageId });
    };

    /* Переход по ссылке на чат (?view=wazzup_chats&chat=…).
     *
     * Две формы. Точная пара «канал/чат» открывается СРАЗУ: переписку отдаёт
     * /api/wazzup/chat-messages, которому кроме пары ничего не нужно, и ждать
     * список незачем; метаданные чата вне первой страницы загружаем отдельно.
     * Форма «только номер» сначала разрешается обычным поиском.
     *
     * Точная ссылка восстанавливает переписку без подстановки номера в поиск.
     * Только ссылка без канала фильтрует список по номеру для выбора диалога.
     * Подмешивать строку в chats руками нельзя — offset следующей страницы
     * считается как chats.length, и это спрятало бы один настоящий чат.
     *
     * Гвард — по строковому КЛЮЧУ цели, а не по идентичности объекта: App
     * пересоздаёт объект на каждое изменение адреса. В зависимостях только
     * initialChat: loadChats и openChat пересоздаются на каждый рендер, и с
     * ними в deps получилась бы бесконечная очередь запросов.
     */
    useEffect(() => {
        const target = initialChat;
        if (!target) return;
        const targetAccount = scoped ? accountScope : normalizeWazzupAccount(target.account);
        if (!scoped && operator && targetAccount !== 'op') {
            onInitialChatConsumed?.();
            return;
        }
        const key = `${targetAccount}:${target.channelId ? `${target.channelId}/${target.chatId}` : target.phone}`;
        if (!target.channelId && !target.phone) return;
        if (initialChatDone.current === key) return;
        initialChatDone.current = key;
        deepLinkRequest.current?.abort();
        clearTimeout(searchDebounce.current);
        // Карточка чатов не размонтируется, а скрывается display:none: придя на
        // вкладке «Операторы», ссылка выставила бы чат невидимо.
        setMainTab('chats');
        /* Ссылка на чат «Потока» переключает раздел на «Поток» до загрузки чата:
           ref — сразу (им пользуются загрузчики ниже), state — к следующему рендеру. */
        if (accountRef.current !== targetAccount) {
            accountRef.current = targetAccount;
            setAccount(targetAccount);
            setChannels(null);
            loadChannels();
        }
        setDeepLinkMiss(''); setDeepLinkMany(''); setDeepLinkChatUrl('');
        // При восстановлении точного чата список остаётся без фильтра.
        const q = target.channelId ? '' : target.phone;
        setSearch(q);
        setAppliedSearch(q);
        // Номер из ссылки ищет чат, а не сообщения с этими цифрами.
        messageSearch.reset();
        if (target.channelId) openChat({ channelId: target.channelId, chatId: target.chatId });
        else setDeepLinkResolving(true);
        const controller = new AbortController();
        deepLinkRequest.current = controller;
        const isCurrent = () => !controller.signal.aborted && accountRef.current === targetAccount;
        /* Флаг поднимаем ПОСЛЕ openChat: она его снимает (открытие чата руками
           — это уже разрешённая цель), и поднятый раньше он тут же гаснул бы,
           а промах по точной паре терял метку chat= из адреса. */
        deepLinkPending.current = true;
        loadChats({ reset: true, q }).then(async (items) => {
            if (!isCurrent()) return;
            setDeepLinkResolving(false);
            /* null — это «не знаем»: запрос отменили, он устарел или сервер
               ответил ошибкой. Пустого списка тут нет, и трактовать это как
               «чата нет» нельзя: так закрывалась уже открытая переписка и
               вешалась плашка про срок хранения на ровном месте. */
            if (!items) { deepLinkPending.current = false; return; }
            /* Флаг «цель не разрешена» снимает openChat — то есть только
               успешный исход. При промахе и при нескольких совпадениях он
               остаётся поднятым, и метка chat= держится в адресе: перезагрузка
               обязана воспроизводить то же состояние, а не отправлять человека
               к полному списку, будто ссылки и не было. Снимут его первые
               действия человека — поиск или открытие чата. */
            if (target.channelId) {
                let row = findWazzupChatExact(items, target);
                if (!row) {
                    const { data } = await axios.get(`${apiBaseUrl}/api/wazzup/chats`, {
                        headers: headers(), signal: controller.signal,
                        params: { account: targetAccount, channel_id: target.channelId, chat_id: target.chatId, limit: 1 },
                    });
                    if (!isCurrent()) return;
                    row = findWazzupChatExact(data.items || [], target);
                }
                if (row) {
                    // Строка ответа заменяет заглушку: шапке нужны имя, номер и счётчики.
                    setSelected((prev) => (prev && prev.channelId === row.channelId
                        && prev.chatId === row.chatId ? row : prev));
                    deepLinkPending.current = false;
                    return;
                }
                // Чата нет ни в списке, ни в сообщениях: ретеншн чистит обе
                // таблицы одним правилом (database.cleanup_wazzup_messages).
                threadRequest.current.controller?.abort();
                threadRequest.current.id += 1;
                setSelected(null); setThread(null);
                setDeepLinkMiss(target.chatId);
                setDeepLinkChatUrl(wazzupChatUrl(target, accounts, accountRef.current));
                return;
            }
            const matches = matchWazzupChatsByPhone(items, target.phone);
            // Один номер мог писать в два канала — тогда выбор за человеком,
            // список уже отфильтрован по этому номеру. Но сказать об этом надо
            // словами: без плашки экран не отличается от обычного входа, и
            // ссылка читается как нерабочая.
            if (matches.length === 1) openChat(matches[0]);
            else if (matches.length) setDeepLinkMany(target.phone);
            else setDeepLinkMiss(target.phone);
        }).catch((error) => {
            if (!isCurrent() || axios.isCancel?.(error)) return;
            // Ошибка загрузки метаданных не означает, что переписки нет.
            setDeepLinkResolving(false);
            deepLinkPending.current = false;
            showToast?.('Не удалось загрузить данные чата. Попробуйте обновить.', 'error');
        });
        onInitialChatConsumed?.();
        /* eslint-disable-next-line */
    }, [initialChat]);

    /* Открытый чат живёт в адресной строке: ?view=wazzup_chats&chat=<канал>/<чат>.
       Это и есть «ссылка на чат» — её копирует кнопка «Ссылка» в шапке, и по ней
       же перезагрузка возвращает человека в чат, а не в список. Побочная польза:
       ссылка-по-номеру после разрешения переписывается в точную форму. Метку
       снимаем при закрытии чата и при уходе из раздела — иначе она осталась бы
       в адресе показывать то, чего на экране нет.

       Пока цель ссылки не разрешена — адрес не трогаем вовсе. Этот эффект
       объявлен ПОСЛЕ диплинк-эффекта, но на первом коммите видит selected из
       того же рендера, то есть null: без гварда первым же действием раздела
       была бы очистка chat= — до того, как раздел его отработал. Перезагрузка
       после этого теряла и чат, и состояния «не найден» / «несколько». */
    useEffect(() => {
        if (!selected && deepLinkPending.current) return undefined;
        /* Заготовка из «+» в адрес не попадает: такого чата ещё нет, и
           перезагрузка показала бы «не найден» вместо пустого раздела. */
        syncWazzupChatDeepLink(selected?.isNew ? null : selected, account, sectionView);
        return () => {
            /* Уборку тоже держим за флагом. Она срабатывает не только при
               размонтировании, но и перед КАЖДЫМ следующим прогоном эффекта —
               в том числе когда промах по точной паре закрывает чат-заглушку.
               Без этой проверки метка chat= стиралась там, где перезагрузка
               обязана воспроизвести тот же экран «чат не найден». Уход из
               раздела метку снимает сам App (syncAppViewWithUrl). */
            if (!deepLinkPending.current) syncWazzupChatDeepLink(null, accountRef.current, sectionView);
        };
    }, [selected?.channelId, selected?.chatId, selected?.isNew, account]);

    /* Номер, который писал в несколько каналов: список отбирается по номеру, выбор
       за человеком — как у ссылки на номер (chatLink.js). */
    const showNumberChats = (phone) => {
        deepLinkRequest.current?.abort();
        clearTimeout(searchDebounce.current);
        setMainTab('chats');
        setSearch(phone); setAppliedSearch(phone);
        messageSearch.reset(); setSearchFocusId(null);
        threadRequest.current.controller?.abort();
        setSelected(null); setThread(null);
        setDeepLinkMiss(''); setDeepLinkChatUrl(''); setDeepLinkMany(phone);
        loadChats({ reset: true, q: phone });
    };

    /* Команда CRM «открыть чат с номером» (embedBridge.js). Свой чат номера —
       открыть; номер писал в несколько каналов — показать их; номеру ещё не
       писали — новый чат, как «+»: в канале из команды, единственном доступном
       или выбранном человеком. Первое сообщение отправляет человек. */
    const [newChatRequest, setNewChatRequest] = useState(null);
    const openForEmbed = async ({ phone, name, channelId, requestId }) => {
        const reply = (type, payload = {}) => replyToEmbedParent(type, { requestId, phone, ...payload });
        let rows;
        try {
            const { data } = await axios.get(`${apiBaseUrl}/api/wazzup/chats`, {
                headers: headers(), params: { account: 'op', chat_id: phone, limit: 20 },
            });
            rows = (data.items || []).filter((row) => row.chatId === phone
                && (!channelId || row.channelId === channelId));
        } catch (error) {
            reply('error', { code: 'LOAD_FAILED', message: 'Не удалось проверить номер, повторите' });
            return;
        }
        setMainTab('chats');
        if (rows.length === 1) {
            openChat(rows[0]);
            reply('opened', { channelId: rows[0].channelId, chatId: rows[0].chatId, isNew: false });
            return;
        }
        if (rows.length > 1) {
            showNumberChats(phone);
            reply('pending', { reason: 'several_chats' });
            return;
        }
        const allowed = canStartChats ? newChatChannelIds : [];
        const target = channelId ? (allowed.includes(channelId) ? channelId : '')
            : (allowed.length === 1 ? allowed[0] : '');
        if (target) {
            openChat(draftChat({ channelId: target, phone, name }));
            reply('opened', { channelId: target, chatId: phone, isNew: true });
            return;
        }
        if (!channelId && allowed.length > 1) {
            setNewChatRequest({ phone, name, nonce: Date.now() });
            reply('pending', { reason: 'choose_channel' });
            return;
        }
        reply('error', { code: 'CANNOT_START', message: 'С этим номером чата нет, а начать новый здесь нельзя' });
    };
    const openForEmbedRef = useRef(openForEmbed);
    openForEmbedRef.current = openForEmbed;
    // Готово, когда известно, где можно начинать чаты: иначе «новый чат» решался бы вслепую.
    const embedReady = embed && (!mayProcess || pilot.capability !== null || pilot.connection === 'unavailable');
    useEffect(() => {
        if (!embedReady) return undefined;
        setEmbedStatus('ready');
        return takeEmbedCommands((command) => openForEmbedRef.current(command));
    }, [embedReady]);
    /* Пользователь CRM за этой учёткой (wazzup/crm_identity.py): пересылка в CRM
       подпишет им эхо наших отправок — CRM видит, кто написал. Пишет тот, кто
       обрабатывает чаты, — ему пару и запоминать. */
    useEffect(() => {
        if (!embedReady || !pilot.enabled) return undefined;
        let sentKey = '';
        return takeEmbedIdentity((identity) => {
            const key = `${identity.crmUserId}|${identity.crmUserName}`;
            if (key === sentKey) return;
            sentKey = key;
            axios.post(`${apiBaseUrl}/api/wazzup/pilot/crm-identity`, identity, { headers: headers() })
                .then(() => replyToEmbedParent('identified', { crmUserId: identity.crmUserId }))
                .catch(() => { sentKey = ''; });
        });
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [embedReady, pilot.enabled, apiBaseUrl]);

    /* Ссылка на этот чат. Кладём в буфер: адресную строку человек не открывает,
       а ссылку надо отправить в переписке. Запасной путь через execCommand
       нужен не для красоты — clipboard.writeText есть только в защищённом
       контексте, и в старом вебвью кнопка иначе молча ничего не делала бы. */
    const copyChatLink = () => {
        const link = buildWazzupChatLink(selected, account, sectionView);
        if (!link) { showToast?.('Не удалось собрать ссылку на чат', 'error'); return; }
        const ok = () => showToast?.('Ссылка на чат скопирована', 'success');
        const fallback = () => {
            const field = document.createElement('textarea');
            field.value = link;
            field.setAttribute('readonly', '');
            field.style.position = 'fixed';
            field.style.opacity = '0';
            document.body.appendChild(field);
            field.select();
            let copied = false;
            try { copied = document.execCommand('copy'); } catch (error) { copied = false; }
            document.body.removeChild(field);
            if (copied) ok();
            else showToast?.('Не удалось скопировать — адрес чата есть в адресной строке', 'error');
        };
        if (!navigator.clipboard?.writeText) { fallback(); return; }
        navigator.clipboard.writeText(link).then(ok).catch(fallback);
    };

    const refreshAll = () => {
        loadChannels();
        loadChats();
        if (selected) loadThread(selected);
        notes.refresh().catch(() => {});
        driverCard.refresh();
    };

    /* Строка «Карточек» открывает свой чат — как переход по ссылке на точную
       пару: переписка сразу, строка списка (счётчики, транспорт) догружается. */
    const openCardChat = (card) => {
        const chat = { channelId: card.channelId, chatId: card.chatId, chatType: card.chatType || undefined,
            contactName: card.contactName, contactPhone: card.contactPhone };
        setMainTab('chats');
        openChat(chat);
        // Пришли из «Карточек» смотреть карточку — она сразу и открыта.
        setCardPanelOpen(true);
        axios.get(`${apiBaseUrl}/api/wazzup/chats`, {
            headers: headers(), params: { account: 'op', channel_id: card.channelId, chat_id: card.chatId, limit: 1 },
        }).then(({ data }) => {
            const row = findWazzupChatExact(data.items || [], chat);
            if (row) setSelected((prev) => (prev && prev.channelId === row.channelId && prev.chatId === row.chatId ? row : prev));
        }).catch(() => {});
    };

    // Группировка ленты по дням для разделителей — по местному дню (messageTime.js)
    const threadWithDays = useMemo(() => {
        if (!thread) return [];
        const out = [];
        let lastDay = null;
        // Сообщения в пути — в конце ленты; сбой — на своём времени (chatPilot.js).
        const entries = [...thread, ...localMessages.filter((m) => !m.local.pinned), ...notes.items.map((note) => ({
            _note: note, messageId: `note:${note.id}`, dt: note.createdAt,
        }))].sort(compareMessageTime);
        [...entries, ...localMessages.filter((m) => m.local.pinned)].forEach((m) => {
            const day = localDayKey(m.dt);
            if (day && day !== lastDay) { out.push({ _day: fmtDay(m.dt), messageId: `day-${day}` }); lastDay = day; }
            out.push(m);
        });
        return out;
    }, [thread, notes.items, localMessages]);
    // Read the current displayed order without changing every bubble's click handler on SSE updates.
    attachmentThread.current = threadWithDays;
    const threadQuotes = useMemo(() => {
        const byId = new Map((thread || []).map((message) => [message.messageId, message]));
        return new Map([...(thread || []), ...localMessages]
            .map((message) => [message.messageId, messageQuote(message, byId)]));
    }, [thread, localMessages]);
    const lastIncomingMessageId = useMemo(() => {
        for (let index = (thread?.length || 0) - 1; index >= 0; index -= 1) {
            const message = thread[index];
            if (!message.isEcho && !message.isDeleted) return message.messageId;
        }
        return null;
    }, [thread]);
    const selectedUnread = selected ? unread.items[pilotChatKey(account, selected)] : null;
    const lastInboundAt = useMemo(() => latestInboundTime(thread,
        inboundTime?.key === selectedKey ? inboundTime.at : null), [thread, inboundTime, selectedKey]);

    const segBtn = (key, Icon, label) => (
        <SegButton active={mainTab === key} onClick={() => setMainTab(key)} icon={Icon}>
            {label}
        </SegButton>
    );

    /* Связь с живыми обновлениями показываем, только когда с ней что-то не так:
       «подключено» — обычное состояние, и строка о нём стояла бы в шапке весь
       день ни о чём. Первые секунды подключения — тоже не новость. */
    const connectionNote = pilot.enabled && mainTab === 'chats' && !showArchive ? ({
        reconnecting: 'Восстанавливаем связь…',
        unavailable: 'Живые обновления недоступны — нажмите «Обновить»',
    })[pilot.connection] : '';

    return (
        <div className={`wz-workspace flex h-full min-h-0 w-full flex-col ${entering ? 'wz-workspace-enter' : ''}`}
             data-chat-theme={themed ? chatTheme.applied.id : undefined}
             data-chat-wallpaper={wallpaperShown ? '' : undefined}
             style={{ fontFamily: APPLE_FONT, '--wz-mobile-header-space': operator ? '154px' : '170px',
                      ...(themed ? chatThemeStyle(chatTheme.applied) : {}) }}>
            <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 px-4 py-3 sm:pl-11 sm:pr-6">
                <div>
                    <h2 className="text-lg font-semibold tracking-tight text-slate-900">{title}</h2>
                    {!operator && (
                        <p className="text-xs text-slate-500">
                            {showArchive ? 'Архив переписки Chat2Desk — только просмотр'
                                : subtitle || 'Переписка Wazzup; история хранится 45 дней, более ранняя — в самом Wazzup'}
                        </p>
                    )}
                    {connectionNote && (
                        <p role="status" className={`text-xs text-amber-600 ${operator ? '' : 'mt-1'}`}>
                            {connectionNote}
                        </p>
                    )}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                    {/* Аккаунт Wazzup: «Верификаторы» и «Поток» — два разных аккаунта
                        с разной перепиской и своими показателями; переключатель
                        меняет источник всего раздела. Счётчик — чатов в окне хранения. */}
                    {!operator && scoped && (
                        <div className="flex rounded-xl bg-slate-100 p-1">
                            {segBtn('chats', MessageSquare, 'Чаты')}
                            {segBtn('authors', Users, 'Операторы')}
                        </div>
                    )}
                    {!operator && !scoped && <>
                    <div className="flex rounded-xl bg-slate-100 p-1" data-testid="wazzup-account-switch">
                        {accountList.map((a) => {
                            const active = !showArchive && account === a.key;
                            return (
                            <button key={a.key} onClick={() => { setArchive(false); switchAccount(a.key); }}
                                    title={a.lastMessageAt ? `Последнее сообщение: ${fmtListDate(a.lastMessageAt)}` : undefined}
                                    className={`flex items-center gap-1.5 rounded-[9px] px-3.5 py-1.5 text-[12.5px] font-semibold transition-all ${
                                        active ? 'bg-white text-slate-900 shadow-[0_1px_3px_rgba(15,23,42,0.12)]'
                                               : 'text-slate-500 hover:text-slate-700'}`}>
                                {a.label}
                                {typeof a.chatsCount === 'number' && (
                                    <span className={`rounded-full px-1.5 text-[10.5px] tabular-nums ${
                                        active ? 'bg-blue-50 text-blue-600' : 'bg-slate-200/70 text-slate-500'}`}>
                                        {a.chatsCount}
                                    </span>
                                )}
                            </button>
                            );
                        })}
                        {archiveAllowed && (
                            <button type="button" onClick={() => { setArchive(true); setArchiveMounted(true); }}
                                    aria-pressed={showArchive} aria-label="Архив Chat2Desk"
                                    data-testid="c2d-archive-switch" title="Переписка Chat2Desk до переезда в Syntony"
                                    className={`flex items-center gap-1.5 whitespace-nowrap rounded-[9px] px-3.5 py-1.5 text-[12.5px] font-semibold transition-all ${
                                        showArchive ? 'bg-white text-slate-900 shadow-[0_1px_3px_rgba(15,23,42,0.12)]'
                                                    : 'text-slate-500 hover:text-slate-700'}`}>
                                {/* На телефоне — коротко, чтобы сегмент не ломался на две строки. */}
                                <Archive size={13} /> Архив<span className="hidden sm:inline"> Chat2Desk</span>
                            </button>
                        )}
                    </div>
                    {!showArchive && <>
                    <div className="flex rounded-xl bg-slate-100 p-1">
                        {segBtn('chats', MessageSquare, 'Чаты')}
                        {account === 'op' && segBtn('cards', IdCard, 'Карточки')}
                        {segBtn('authors', Users, 'Операторы')}
                    </div>
                    <a href={workspaceBase(accounts, account)} target="_blank" rel="noopener noreferrer"
                       className={iosBtnGhost}>
                        <ExternalLink size={13} /> Открыть в Wazzup
                    </a>
                    </>}
                    </>}
                    {/* Верификатору — только переписка и «только карточки»; «Потоку» — одна переписка. */}
                    {operator && !potok && !scoped && (
                        <div className="flex rounded-xl bg-slate-100 p-1">
                            {segBtn('chats', MessageSquare, 'Чаты')}
                            {segBtn('cards', IdCard, 'Карточки')}
                        </div>
                    )}
                    {toolbar}
                    {mainTab === 'chats' && !showArchive && customizable && (
                        <button type="button" onClick={openCustomize} className={iosBtnGhost}
                            onPointerEnter={() => loadCustomizeSheet().catch(() => {})}
                            onFocus={() => loadCustomizeSheet().catch(() => {})}
                            aria-haspopup="dialog" aria-expanded={customize.open}>
                            <Palette size={13} /> Кастомизация
                        </button>
                    )}
                    {mainTab === 'chats' && !showArchive && (
                        <button onClick={refreshAll} className={iosBtnGhost}>
                            <RefreshCw size={13} /> Обновить
                        </button>
                    )}
                    {/* В окне CRM меню портала нет — выйти из учётки можно только здесь. */}
                    {embed && onLogout && (
                        <button type="button" onClick={onLogout} className={iosBtnGhost} title="Выйти из учётки iCORE">
                            <LogOut size={13} /> Выйти
                        </button>
                    )}
                </div>
            </div>

            {archiveAllowed && archiveMounted && (
                <div className="flex min-h-0 flex-1 flex-col" style={{ display: showArchive ? undefined : 'none' }}>
                    <Suspense fallback={<div className="flex flex-1 items-center justify-center border-t border-slate-200/70">
                        <Loader2 size={18} className="animate-spin text-slate-400" /></div>}>
                        <C2dArchiveView apiBaseUrl={apiBaseUrl} headers={headers} />
                    </Suspense>
                </div>
            )}

            {mainTab === 'authors' && !showArchive && (
                <div className="wazzup-scrollbar min-h-0 flex-1 overflow-y-auto p-4 sm:p-6">
                    <OperatorsTab apiBaseUrl={apiBaseUrl} headers={headers} showToast={showToast}
                                  account={account} />
                </div>
            )}

            {/* «Только карточки». Скрывается, а не размонтируется: поиск и период
                переживают переход в чат и обратно; список свежий при каждом открытии. */}
            {account === 'op' && !potok && (
                <div className="wazzup-scrollbar min-h-0 flex-1 overflow-y-auto p-4 sm:p-6"
                     style={{ display: mainTab === 'cards' && !showArchive ? undefined : 'none' }}>
                    <DriverCardsTab apiBaseUrl={apiBaseUrl} headers={headers} active={mainTab === 'cards' && !showArchive}
                        onOpenChat={openCardChat} />
                </div>
            )}

            {/* Колонки занимают весь остаток после шапки, в том числе когда
                кнопки переносятся на вторую строку или окно меняет высоту. */}
            <div className="wz-columns relative flex min-h-0 flex-1 overflow-hidden border-t border-slate-200/70 bg-white"
                 style={{ display: mainTab === 'chats' && !showArchive ? undefined : 'none' }}>
                {/* Список чатов */}
                <div className="wz-contact-list flex w-80 shrink-0 flex-col border-r border-slate-200">
                    <div className="border-b border-slate-100 p-2.5">
                        <div className="flex items-center gap-2">
                            <div className="relative min-w-0 flex-1">
                                <Search size={14} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                                <input value={search} onChange={(e) => onSearchInput(e.target.value)}
                                       placeholder="Имя, телефон или текст…"
                                       className={`${iosInput} py-2 pl-9 text-[13px]`} />
                            </div>
                            {canStartChats && <NewChatButton channels={channels} allowedIds={newChatChannelIds}
                                preferredChannelId={selected?.channelId} onStart={startNewChat}
                                request={newChatRequest} />}
                        </div>
                        {pilot.enabled && <div className="mt-2 flex items-center gap-2 text-xs">
                            <button type="button" onClick={() => setUnreadOnly(!unreadOnly)}
                                aria-pressed={unreadOnly} title="Общий счётчик сообщений, ожидающих ответа команды"
                                className={`rounded-full px-3 py-1.5 ${unreadOnly ? 'bg-orange-600 text-white' : 'bg-orange-50 text-orange-700'}`}>
                                Ожидают ответа · {unread.total}
                            </button>
                            {unread.error && <button type="button" onClick={() => unread.refresh().catch(() => {})}
                                className="text-amber-700" title={unread.error}>Обновить счётчик</button>}
                        </div>}
                    </div>
                    <div className="wazzup-scrollbar flex-1 overflow-y-auto">
                        {chats === null && (
                            <div className="flex items-center justify-center gap-2 py-8 text-sm text-slate-400">
                                <Loader2 size={15} className="animate-spin" /> Загрузка чатов…
                            </div>
                        )}
                        {chatsError && (
                            <div className="flex items-center justify-center gap-2 py-6 text-sm text-rose-500">
                                <AlertCircle size={15} /> {chatsError}
                            </div>
                        )}
                        {visibleChats !== null && visibleChats.length === 0 && !chatsError
                            && !(searchHitsShown && (messageSearch.items.length || messageSearch.loading || messageSearch.error)) && (
                            <div className="px-4 py-8 text-center text-sm text-slate-400">
                                {/* «База пуста» и «фильтр ничего не нашёл» — разные вещи.
                                    Раньше в эту строку попадали только руками через
                                    поиск, а с переходом по ссылке это штатный экран. */}
                                {unreadOnly ? 'Нет сообщений, ожидающих ответа' : appliedSearch
                                    ? 'Ничего не нашлось по этому фильтру'
                                    : 'Чатов пока нет — сбор идёт с 17.07.2026'}
                            </div>
                        )}
                        {(visibleChats || []).map((chat) => {
                            const isSel = selected && selected.chatId === chat.chatId && selected.channelId === chat.channelId;
                            const draftText = chatListDraft(drafts, pilotChatKey(account, chat), { owner: draftOwner, open: isSel });
                            const waitingReplies = waitingCount(chat, waiting, account);
                            const rowKey = `${chat.channelId}:${chat.chatId}`;
                            // «Чаты по каналам» — только если номер писал больше чем в один канал.
                            const byNumber = chat.channelsCount > 1;
                            const byNumberOpen = byNumber && channelsOpen === rowKey;
                            const byNumberId = `wz-by-number-${chat.channelId}-${chat.chatId}`;
                            return (
                                <div key={rowKey} className="relative">
                                <div className="relative">
                                <button onClick={() => openChat(chat)}
                                        aria-current={isSel ? 'true' : undefined}
                                        className={`wz-contact-row block min-h-[72px] w-full py-3 pl-4 pr-8 text-left transition ${
                                            isSel ? 'bg-slate-100' : 'hover:bg-slate-50'}`}>
                                    <div className="flex items-center gap-3">
                                        <Avatar name={chat.contactName || chat.contactPhone || chat.chatId} size="h-11 w-11" />
                                        <div className="min-w-0 flex-1">
                                            <div className="flex items-baseline justify-between gap-2">
                                                <span className="truncate text-[15px] font-medium leading-5 text-slate-900">
                                                    {chat.contactName || chat.contactPhone || chat.chatId}
                                                </span>
                                                <span className="shrink-0 text-[11px] text-slate-400">{fmtListDate(chat.lastMessageAt)}</span>
                                            </div>
                                            <div className="mt-1 flex items-center gap-1 text-[13px] leading-5 text-slate-500">
                                                {problemChats.has(pilotChatKey(account, chat)) && processing &&
                                                    <AlertCircle size={12} className="shrink-0 text-rose-600"
                                                        role="img" aria-label="Есть неотправленное сообщение"
                                                        data-testid="wazzup-chat-send-problem" />}
                                                <ChatTypingIndicator store={typing} chatKey={pilotChatKey(account, chat)} fallback={draftText ? <>
                                                    <span className="shrink-0 text-rose-600">Черновик:</span>
                                                    <span className="truncate" data-testid="wazzup-chat-draft">
                                                        <ChatMessageText text={draftText} links={false} />
                                                    </span>
                                                </> : <span className="truncate"><ChatMessageText text={previewText(chat.lastMessageText)} links={false} /></span>} />
                                                {/* Справа под временем, как в мессенджерах: черновик, иначе
                                                    галочки своего последнего сообщения; счётчик ждущих — следом. */}
                                                <span className="ml-auto flex shrink-0 items-center gap-1 pl-1">
                                                    {draftText
                                                        ? <FilePen size={13} className="text-slate-400" role="img" aria-label="Черновик" />
                                                        : chat.lastMessageIsEcho && <MessageDeliveryStatus status={chat.lastMessageStatus} size={15} />}
                                                    {waitingReplies > 0 &&
                                                        <span className="rounded-full bg-orange-600 px-1.5 text-[11px] font-semibold text-white"
                                                            title="Ждут ответа" data-testid="wazzup-chat-waiting">
                                                            {waitingReplies}
                                                        </span>}
                                                </span>
                                            </div>
                                        </div>
                                    </div>
                                </button>
                                {byNumber && (
                                    <button type="button" onClick={() => setChannelsOpen(byNumberOpen ? '' : rowKey)}
                                        aria-expanded={byNumberOpen} aria-controls={byNumberOpen ? byNumberId : undefined}
                                        aria-label="Чаты по каналам" title="Чаты по каналам"
                                        className="absolute right-2.5 top-1/2 grid h-6 w-6 -translate-y-1/2 place-items-center rounded-md text-slate-400 transition hover:bg-slate-200/70 hover:text-slate-600">
                                        <ChevronDown size={15} className={`transition-transform ${byNumberOpen ? 'rotate-180' : ''}`} />
                                    </button>
                                )}
                                </div>
                                {byNumberOpen && (
                                    <ChatChannelsOfNumber id={byNumberId} chat={chat} account={account}
                                        apiBaseUrl={apiBaseUrl} headers={headers} channelName={channelName}
                                        selected={selected} onOpen={openChat} formatTime={fmtListDate} />
                                )}
                                <div aria-hidden="true" className="pointer-events-none absolute bottom-0 left-[72px] right-0 border-b border-slate-200" />
                                </div>
                            );
                        })}
                        {!unreadOnly && chats !== null && chats.length < chatsTotal && (
                            <button onClick={() => loadChats({ reset: false })}
                                    className="block w-full py-2.5 text-center text-[12px] font-semibold text-blue-600 hover:bg-slate-50">
                                Показать ещё ({chats.length} из {chatsTotal})
                            </button>
                        )}
                        {searchHitsShown && (
                            <ChatMessageHits search={messageSearch} formatTime={fmtListDate}
                                currentId={selected && searchFocusId ? searchFocusId : null}
                                onOpen={openSearchHit} onMore={messageSearch.more}
                                onRetry={() => messageSearch.search(appliedSearch)} />
                        )}
                    </div>
                </div>

                {/* Лента переписки. isolate — слой обоев ложится под всё её
                    содержимое (ChatWallpaperLayer.jsx). */}
                <div ref={chatPane} className="wz-chat-pane relative isolate flex min-w-0 flex-1 flex-col bg-[#f2f2f7]">
                    {wallpaperShown && <ChatWallpaperLayer url={wallpaper.url} settings={wallpaper.settings} className="-z-10" />}
                    {/* Пришли по ссылке с одним номером: пока он разрешается в чат,
                        «Выберите чат слева» читалось бы как «ссылка не работает».
                        wz-wall-card — подложка-стекло, когда стоят обои (chatWallpaper.css). */}
                    {!selected && deepLinkResolving && (
                        <div className="flex flex-1 items-center justify-center px-6">
                            <div className="wz-wall-card flex flex-col items-center gap-2 text-slate-400">
                                <Loader2 size={26} className="animate-spin" strokeWidth={1.5} />
                                <span className="text-sm">Открываем чат по ссылке…</span>
                            </div>
                        </div>
                    )}
                    {/* Номер подошёл нескольким чатам. Без этой плашки экран
                        совпадал с обычным входом, и ссылка читалась как битая. */}
                    {!selected && !deepLinkResolving && deepLinkMany && (
                        <div className="flex flex-1 items-center justify-center px-8">
                            <div className="wz-wall-card flex flex-col items-center gap-2 text-center">
                                <MessageSquare size={28} strokeWidth={1.5} className="text-blue-500" />
                                <span className="text-sm font-semibold text-slate-700">
                                    Номер {deepLinkMany} писал в несколько каналов
                                </span>
                                <span className="max-w-sm text-[12.5px] text-slate-500">
                                    Список слева уже отфильтрован по этому номеру — выберите нужный чат.
                                </span>
                            </div>
                        </div>
                    )}
                    {!selected && !deepLinkResolving && !deepLinkMany && deepLinkMiss && (
                        <div className="flex flex-1 items-center justify-center px-6">
                            <div className="wz-wall-card flex flex-col items-center gap-2 text-center">
                                <AlertCircle size={28} strokeWidth={1.5} className="text-amber-500" />
                                <span className="text-sm font-semibold text-slate-700">
                                    Чат {deepLinkMiss} не найден
                                </span>
                                {/* Причин две, и назвать одну как единственную нельзя:
                                    человек с опечаткой в номере уходил искать в Wazzup
                                    переписку, которой там тоже нет. */}
                                <span className="max-w-md text-[12.5px] text-slate-500">
                                    Либо переписки с этим номером не было, либо она старше срока
                                    хранения в портале и осталась только в самом Wazzup. Стоит
                                    проверить номер и поискать вручную.
                                </span>
                                {!operator && !scoped && (
                                <a href={deepLinkChatUrl || workspaceBase(accounts, account)} target="_blank" rel="noopener noreferrer"
                                   className="mt-1 inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-3 py-1.5 text-[12px] font-semibold text-slate-600 transition hover:bg-slate-200 active:scale-[0.97]">
                                    <ExternalLink size={12} /> {deepLinkChatUrl ? 'Открыть чат в Wazzup' : 'Открыть Wazzup'}
                                </a>
                                )}
                            </div>
                        </div>
                    )}
                    {!selected && !deepLinkResolving && !deepLinkMiss && !deepLinkMany && (
                        <div className="flex flex-1 items-center justify-center px-6">
                            <div className="wz-wall-card flex flex-col items-center gap-2 text-slate-400">
                                <MessageSquare size={32} strokeWidth={1.5} />
                                <span className="text-sm">Выберите чат слева</span>
                            </div>
                        </div>
                    )}
                    {selected && (
                        <>
                            {/* relative z-20: окно карточки водителя из кнопки шапки ложится
                                поверх переписки, а не под неё. */}
                            <div className="relative z-20 flex flex-wrap items-center justify-between gap-2 border-b border-slate-200/70 bg-white/85 px-4 py-2.5 backdrop-blur-xl">
                                <div className="flex min-w-0 items-center gap-2.5">
                                    <Avatar name={selected.contactName || selected.contactPhone || selected.chatId} />
                                    <div className="min-w-0">
                                        <div className="truncate text-[14px] font-semibold text-slate-900">
                                            {selected.contactName || selected.contactPhone || selected.chatId}
                                        </div>
                                        <div className="truncate text-[11px] text-slate-400">
                                            {selected.contactPhone && `${selected.contactPhone} · `}
                                            {channelName[selected.channelId] || selected.channelId}
                                        </div>
                                    </div>
                                    {/* Карточка водителя — рядом с номером (владелец 16.10.2026):
                                        пустая — окно для ID, заполненная — панель справа. */}
                                    {scoped && sidePanel && !selected.isNew && (
                                        <button type="button" onClick={() => setCardPanelOpen((open) => !open)}
                                            aria-pressed={cardPanelOpen} title="Карточка клиента по номеру чата"
                                            className={`ml-1 inline-flex shrink-0 items-center gap-1.5 rounded-full px-3 py-1.5 text-[12px] font-semibold transition active:scale-[0.97] ${
                                                cardPanelOpen ? 'bg-blue-600 text-white' : 'bg-blue-50 text-blue-700 hover:bg-blue-100'}`}>
                                            <IdCard size={13} /> Карточка
                                        </button>
                                    )}
                                    {driverCardEnabled && (
                                        <div className="ml-1 shrink-0">
                                            <DriverCardButton key={`card-button:${selectedKey}`} card={driverCard} chat={selected}
                                                apiBaseUrl={apiBaseUrl} headers={headers} panelOpen={cardPanelOpen}
                                                onTogglePanel={() => setCardPanelOpen((open) => !open)} />
                                        </div>
                                    )}
                                </div>
                                <div className="flex flex-wrap items-center gap-2">
                                    {notesEnabled && <button type="button"
                                        onClick={() => setNoteComposerKey((key) => key === selectedKey ? null : selectedKey)}
                                        aria-label="Внутренняя заметка" title="Внутренняя заметка"
                                        aria-pressed={noteComposerKey === selectedKey}
                                        className={`inline-flex h-9 items-center justify-center gap-1.5 rounded-full px-3 text-xs font-semibold transition ${
                                            noteComposerKey === selectedKey ? 'bg-amber-100 text-amber-800 ring-1 ring-amber-300'
                                                : 'bg-amber-50 text-amber-700 hover:bg-amber-100'}`}>
                                        <MessageSquareText size={17} aria-hidden="true" /> Заметка
                                    </button>}
                                    {/* Пока не пришла строка списка, счётчиков у чата нет.
                                        «0 вх. · 0 исх.» здесь было бы не «нет данных», а
                                        конкретной неправдой — ссылка открывает переписку
                                        раньше, чем отвечает список. Оператору счётчик не
                                        нужен вовсе — решение владельца 12.10.2026. */}
                                    {!operator && selected.messagesCount != null && (
                                        <IosBadge tone="slate">
                                            {selected.inboundCount ?? 0} вх. · {selected.outboundCount ?? 0} исх.
                                        </IosBadge>
                                    )}
                                    {!selected.isNew && <button type="button" onClick={copyChatLink}
                                            title="Скопировать ссылку на этот чат"
                                            className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-3 py-1.5 text-[12px] font-semibold text-slate-600 transition hover:bg-slate-200 active:scale-[0.97]">
                                        <Link2 size={12} /> Ссылка
                                    </button>}
                                    {/* Пока строка списка не пришла, транспорт чата
                                        неизвестен, а он стоит в адресе Wazzup: ссылка
                                        собралась бы наугад «как whatsapp» и у чата
                                        другого транспорта вела бы в пустоту. */}
                                    {selected.chatType && !operator && !scoped && !selected.isNew && (
                                        <a href={wazzupChatUrl(selected, accounts, account)} target="_blank" rel="noopener noreferrer"
                                           title="Открыть этот чат в Wazzup (там доступна и история старше 45 дней)"
                                           className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-3 py-1.5 text-[12px] font-semibold text-slate-600 transition hover:bg-slate-200 active:scale-[0.97]">
                                            <ExternalLink size={12} /> В Wazzup
                                        </a>
                                    )}
                                </div>
                            </div>
                            <div className="wz-thread-surface relative min-h-0 flex-1">
                            <ThreadScrollDate box={threadBox} chatKey={selectedKey} />
                            <div ref={threadBox} className="wazzup-scrollbar h-full overflow-y-auto py-3">
                            <div className="mx-auto w-full max-w-[1040px] space-y-2">
                                {thread === null && (
                                    <div className="flex justify-center py-8">
                                        <span className="wz-wall-note inline-flex items-center gap-2 text-sm text-slate-400">
                                            <Loader2 size={15} className="animate-spin" /> Загрузка переписки…
                                        </span>
                                    </div>
                                )}
                                {thread !== null && threadHasMore && (
                                    <div className="flex justify-center pb-1">
                                        <button disabled={threadLoadingMore}
                                                onClick={() => loadThread(selected, { before: thread[0]?.dt })}
                                                className="flex items-center gap-1 rounded-full bg-white px-3.5 py-1.5 text-[12px] font-medium text-slate-500 shadow-sm ring-1 ring-slate-200/70 transition hover:bg-slate-50 active:scale-[0.97] disabled:opacity-50">
                                            {threadLoadingMore ? <Loader2 size={12} className="animate-spin" /> : <ChevronUp size={12} />}
                                            Более ранние
                                        </button>
                                    </div>
                                )}
                                {notes.error && <div role="alert" className="flex justify-center px-4">
                                    <span className="wz-wall-label text-center text-xs text-amber-700">
                                        {notes.error} <button type="button" onClick={() => notes.refresh().catch(() => {})}
                                            className="font-semibold underline">Повторить</button>
                                    </span>
                                </div>}
                                {threadWithDays.map((m, index) => m._day ? (
                                    <div key={m.messageId} className="flex justify-center py-1.5">
                                        <span className="wz-day-pill rounded-full bg-slate-500/10 px-3 py-1 text-[11px] font-medium text-slate-500">
                                            {m._day}
                                        </span>
                                    </div>
                                ) : m._note ? (
                                    <div key={m.messageId} data-message-id={m.messageId} data-message-date={m.dt}>
                                        <ChatInternalNote note={m._note} />
                                    </div>
                                ) : (
                                    <React.Fragment key={m.messageId}>
                                        <MessageBubble msg={m} quote={threadQuotes.get(m.messageId)}
                                            showAuthor={shouldShowMessageAuthor(m, threadWithDays[index - 1])}
                                            onReply={pilotCanSend && !m.local ? chooseReply : undefined} onQuote={jumpToQuote}
                                            onRetry={retryOutboxMessage} onDiscard={discardMessage} onEdit={editFailed}
                                            transcript={voice.byId[m.messageId]} onTranscriptRetry={voice.retry}
                                            onAttachment={m.local ? undefined : pilot.enabled && !pilot.capability.excludedChannelIds?.includes(selected.channelId)
                                                ? openAttachment : attachmentPreviewKind(m) === 'video' ? (message) => openAttachment(message, true) : undefined} />
                                        {pilot.enabled && selectedUnread?.unreadCount > 0 && m.messageId === lastIncomingMessageId &&
                                            <div className="flex justify-start px-3 sm:px-4">
                                                <button type="button" onClick={() => unread.markRead(selected, selectedUnread.lastInboundId)}
                                                    title="Закрыть ожидающие ответа сообщения для всей команды"
                                                    className="inline-flex items-center gap-1.5 rounded-full border border-orange-500 bg-white py-1 pl-2.5 pr-1 text-xs font-semibold text-orange-600 transition hover:bg-orange-50">
                                                    Ответ не нужен
                                                    <span className="flex min-h-5 min-w-5 items-center justify-center rounded-full bg-orange-600 px-1 text-[11px] text-white">
                                                        {selectedUnread.unreadCount}
                                                    </span>
                                                </button>
                                            </div>}
                                    </React.Fragment>
                                ))}
                                {thread !== null && thread.length === 0 && notes.items.length === 0 && localMessages.length === 0 && (
                                    <div className="flex justify-center py-8">
                                        <span className="wz-wall-note text-sm text-slate-400">Сообщений нет</span>
                                    </div>
                                )}
                            </div>
                            </div>
                            </div>
                            <ChatTypingIndicator store={typing} chatKey={selectedKey} threadBox={threadBox} bubble />
                            {notesEnabled && noteComposerKey === selectedKey ? (
                                <ChatInternalNoteComposer key={selectedKey} chat={selected} account={account}
                                    apiBaseUrl={apiBaseUrl} headers={headers}
                                    onCancel={() => setNoteComposerKey(null)}
                                    onSaved={(item) => {
                                        notes.apply({ kind: 'note', account, channelId: selected.channelId,
                                            chatId: selected.chatId, note: item });
                                        setNoteComposerKey(null);
                                        requestAnimationFrame(() => {
                                            if (pilotView.current.key === selectedKey && threadBox.current)
                                                threadBox.current.scrollTop = threadBox.current.scrollHeight;
                                        });
                                    }} />
                            ) : writeLock && pilotChannelCanSend ? (
                                <ShiftWriteLock />
                            ) : pilotCanSend && (
                                <ChatPilotComposer key={pilotChatKey(account, selected)} chat={selected} account={account}
                                    typingEnabled={pilotCanSend && mainTab === 'chats' && !selected.isNew}
                                    firstContact={Boolean(selected.isNew)}
                                    channelTransport={selectedChannel?.transport}
                                    lastInboundAt={lastInboundAt}
                                    apiBaseUrl={apiBaseUrl} headers={headers} maxLength={pilot.capability.maxTextLength}
                                    replyTo={replySelection?.key === selectedKey ? replySelection.message : null}
                                    onCancelReply={cancelReply}
                                    authorName={user?.name || ''}
                                    draftOwner={draftOwner}
                                    restore={draftRestore?.key === selectedKey ? draftRestore : null}
                                    onRestored={(id) => setDraftRestore((current) => (current?.id === id ? null : current))}
                                    onSend={sendMessage} />
                            )}
                        </>
                    )}
                </div>
                {/* Своя панель раздела со своим аккаунтом («Чаты Тез» — карточка клиента
                    «Запросов КЦ» по номеру чата): третьей колонкой, как карточка водителя. */}
                {scoped && sidePanel && selected && !selected.isNew && cardPanelOpen && sidePanel({
                    chat: selected, account, onClose: () => setCardPanelOpen(false),
                })}
                {/* Карточка водителя справа: на широком экране — третьей колонкой
                    рядом с перепиской, на узком — поверх её правого края. */}
                {driverCardEnabled && cardPanelOpen && (
                    <DriverCardPanel key={`card-panel:${selectedKey}`} card={driverCard} chat={selected}
                        apiBaseUrl={apiBaseUrl} headers={headers} showToast={showToast}
                        onClose={() => setCardPanelOpen(false)}
                        /* «Переписка в Syntony» — тем, кому открыто само окно Syntony (флаг профиля
                           syntony_window: человек в списке доступа). В окне чатов внутри CRM её
                           нет: там сессии открыты только ручки чатов. */
                        syntonyAccess={!embed && user?.syntony_window === true} />
                )}
            </div>
            {customize.mounted && (
                <Suspense fallback={null}>
                    <ChatCustomizeSheet open={customize.open} onClose={closeCustomize} pane={customize.pane}
                        themes={chatTheme.themes} selectedTheme={chatTheme.selected} onChooseTheme={chatTheme.choose}
                        wallpaper={wallpaper} admin={admin} author={user?.name || ''} />
                </Suspense>
            )}
            {attachmentAllowed &&
                <Suspense fallback={<AttachmentViewerFallback message={attachmentSelection.message} onClose={() => setAttachmentSelection(null)} />}>
                    <ChatAttachmentViewer key={attachmentSelection.key} account={attachmentSelection.account}
                        apiBaseUrl={apiBaseUrl} headers={headers} chat={attachmentSelection.chat} message={attachmentSelection.message}
                        items={pilot.enabled && !pilot.capability.excludedChannelIds?.includes(attachmentSelection.chat.channelId)
                            ? attachmentSelection.items : attachmentSelection.items.filter((item) => attachmentPreviewKind(item) === 'video')} onSelect={selectAttachment}
                        onDetachedChange={setAttachmentDetached}
                        onClose={() => setAttachmentSelection(null)} />
                </Suspense>}
        </div>
    );
}

/* Раздел у верификатора. Порядок экранов — порядок его рабочего дня:
 *   1. доступ не подтверждён — код для супервайзера (ChatAccessGate);
 *   2. доступ есть, смена не начата — одна кнопка «Начать смену» посередине;
 *   3. смена идёт — рабочее окно с кнопкой статуса вместо всего остального.
 * Само окно монтируется только на третьем шаге: до него ни одного запроса к
 * чатам не уходит — сервер верификатору без подтверждения их и не отдаст.
 *
 * Состояние смены общее с WazzupShiftKeeper (workspaceStore.js): он грузит его
 * при входе в портал, поэтому раздел обычно открывается без запроса. */
/* Состояние замка и смены — общее хранилище workspaceStore.js: у верификатора его
   ведёт ещё и WazzupShiftKeeper, у «Потока» — только раздел. */
function useGatedWorkspace({ apiBaseUrl, withAccessTokenHeader, user, accountScope = null }) {
    // Замок спрашивается про свой аккаунт: у «Чатов Тез» правила доступа свои (wazzup/access.py).
    const account = accountScope || 'op';
    const workspace = useWorkspace(user?.id, account);
    const headers = useRef(withAccessTokenHeader);
    headers.current = withAccessTokenHeader;
    useEffect(() => {
        if (workspace.ready) return;
        configureWorkspace({ apiBaseUrl, ownerId: user?.id, account, headers: () => headers.current?.() });
        loadWorkspace();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [apiBaseUrl, user?.id, account]);
    return workspace;
}

function WorkspaceLoading({ error }) {
    return (
        <div className="grid h-full overflow-y-auto px-4 py-8 place-items-center text-[13.5px] text-slate-500" style={{ fontFamily: APPLE_FONT }}>
            {error ? (
                <div className="max-w-sm text-center">
                    <AlertCircle size={22} className="mx-auto text-slate-400" />
                    <p className="mt-2">{error}</p>
                    <button type="button" onClick={loadWorkspace} className={`${iosBtnGhost} mt-2`}>
                        <RefreshCw size={13} /> Повторить
                    </button>
                </div>
            ) : <Loader2 size={20} className="animate-spin text-slate-400" />}
        </div>
    );
}

/* Экран до окна чатов (замок, «Начать смену»). В окне CRM меню портала нет —
   выйти из чужой учётки можно только отсюда; CRM узнаёт, что окно ждёт человека. */
function GateScreen({ embed, onLogout, children }) {
    useEffect(() => { if (embed) setEmbedStatus('locked'); }, [embed]);
    return (
        <div className="wazzup-scrollbar h-full overflow-y-auto">
            {children}
            {embed && onLogout && (
                <div className="flex justify-center pb-6">
                    <button type="button" onClick={onLogout} className={iosBtnGhost}>
                        <LogOut size={13} /> Выйти из учётки
                    </button>
                </div>
            )}
        </div>
    );
}

function OperatorWorkspace(props) {
    const workspace = useGatedWorkspace(props);
    /* Окно открыто кнопкой «Начать смену» — играем открытие. Перезагрузка
       страницы посреди смены его не играет: человек уже работал. Ref, а не
       состояние: признак обязан быть готов к первому же кадру окна, иначе оно
       мелькнуло бы целиком до начала анимации. */
    const startedHere = useRef(false);

    const onShift = Boolean(workspace.current?.onShift);
    useEffect(() => { if (!onShift) startedHere.current = false; }, [onShift]);

    if (!workspace.ready) return <WorkspaceLoading error={workspace.error} />;
    if (workspace.locked) return <GateScreen embed={props.embed} onLogout={props.onLogout}><ChatAccessGate /></GateScreen>;
    if (!onShift) return <GateScreen embed={props.embed} onLogout={props.onLogout}>
        <ShiftStartScreen onStartIntent={(value) => { startedHere.current = value; }} />
    </GateScreen>;
    return <ChatsWorkspace {...props} operator entering={startedHere.current} toolbar={<ShiftStatusMenu />}
        writeLock={shiftWriteLock(workspace.current, workspace.startKey)} />;
}

/* Раздел у группы «Поток» (владелец, 20.10.2026): тот же замок с обычным QR от
 * супервайзера, затем окно чатов — только канал +77070253322 (остальные сервер
 * не отдаёт) и без смены: ни «Начать смену», ни статусов, писать можно сразу.
 * Карточки водителя нет — она пишет сделку amoCRM верификаторов, а «Поток»
 * ведёт водителей в своей CRM. Тот же экран — в окне CRM у того, кто пишет там
 * без своего права в разделе (режим «crm», владелец 23.10.2026): по ссылке CRM замок
 * сразу открыт, после входа паролем — за QR. */
function PotokWorkspace(props) {
    const workspace = useGatedWorkspace(props);
    if (!workspace.ready) return <WorkspaceLoading error={workspace.error} />;
    if (workspace.locked) return <GateScreen embed={props.embed} onLogout={props.onLogout}><ChatAccessGate /></GateScreen>;
    return <ChatsWorkspace {...props} operator potok />;
}

/* «Чаты Тез» у рядового оператора Тез КЦ (владелец, 18.12.2026): тот же замок с обычным QR от
 * старшего, что у верификатора, затем окно чатов — без смены и статусов (их у Тез КЦ ведёт телефон),
 * писать можно сразу. Аккаунт 'tez' — оператору сервер другого не отдаёт. */
function TezOperatorWorkspace(props) {
    const workspace = useGatedWorkspace(props);
    if (!workspace.ready) return <WorkspaceLoading error={workspace.error} />;
    if (workspace.locked) return <GateScreen><ChatAccessGate /></GateScreen>;
    return <ChatsWorkspace {...props} operator />;
}

/* Кому раздел открыт верификатором или «Потоком», сообщает сервер флагами
   профиля (wazzup_chat_operator, wazzup_chat_potok): группа определяется моделью
   группы на сегодня, и портал сам этого не выведет. Окно CRM — флагом сессии
   wazzup_chat_crm. Раздел со своим аккаунтом («Чаты Тез», accountScope) — флагом
   tez_chat_operator: рядовой оператор Тез КЦ — за замком, остальные смотрят сразу. */
export default function WazzupChatsView(props) {
    if (props.accountScope) {
        const tezOperator = Boolean(props.user?.tez_chat_operator ?? props.user?.tezChatOperator);
        if (tezOperator) return <TezOperatorWorkspace key={`${props.accountScope}:${props.user?.id}`} {...props} />;
        return <ChatsWorkspace key={`${props.accountScope}:${props.user?.id}`} {...props} />;
    }
    const operator = Boolean(props.user?.wazzup_chat_operator ?? props.user?.wazzupChatOperator);
    const potok = Boolean(props.user?.wazzup_chat_potok ?? props.user?.wazzupChatPotok);
    const crm = Boolean(props.user?.wazzup_chat_crm ?? props.user?.wazzupChatCrm);
    if (operator) return <OperatorWorkspace key={props.user?.id} {...props} />;
    if (potok || crm) return <PotokWorkspace key={props.user?.id} {...props} />;
    return <ChatsWorkspace key={props.user?.id} {...props} />;
}
