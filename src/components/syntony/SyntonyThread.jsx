import React, { memo, useMemo, useRef, useState } from 'react';
import { AlertCircle, Bot, FileText, Loader2 } from 'lucide-react';
import { IosModal } from '../ui/ios';
import ChatAudioPlayer from '../wazzup/ChatAudioPlayer';
import ChatMessageImage from '../wazzup/ChatMessageImage';
import ChatMessageText from '../wazzup/ChatMessageText';
import MessageDeliveryStatus from '../wazzup/MessageDeliveryStatus';
import ThreadScrollDate from '../wazzup/ThreadScrollDate';
import useThreadEnd from '../wazzup/useThreadEnd';
import { threadItems } from './inboxRules';

/*
 * Переписка «Чатов Syntony» в виде «Архивных чатов» (владелец 07.12.2026: «сделай чат в таком
 * стиле, типо сообщения центрее и адаптив такой же как в разделе, то есть шрифт немного меньше»).
 *
 * Разметка и классы — те же, что у ленты WazzupChatsView.jsx: колонка до 1040 px по центру,
 * пузырь до 78 % ширины ленты и не шире 720 px (на телефоне — 85 %), водитель — слева белым,
 * сотрудник — справа зелёным, его имя над пузырём, время и галочки внутри пузыря, плашки дат,
 * дата сверху при прокрутке, плеер голосовых. По этим классам (wazzup-message-*, wz-day-pill,
 * wz-wall-*, wz-thread-surface) ложатся темы и обои «Кастомизации» — chatThemes.css,
 * chatWallpaper.css и слои «Ночи», «Розы», «Вишнёвого биома»: меняешь класс здесь — сверь с ними.
 *
 * Отличия от «Архивных чатов»:
 *   * текст 14,5 px, а не 16 — «шрифт немного меньше», в размер остального экрана Syntony;
 *   * ответы ИИ-агента и прочей автоматики — тоже справа, но серым и с подписью: правило ленты
 *     Syntony во всех разделах (syntony_chats/thread.py) — по цвету видно, кто вёл чат;
 *   * «Не доставлено» — красной строкой под своим пузырём, как сбой отправки там.
 */

function FileChip({ href, name }) {
    return (
        <a href={href} target="_blank" rel="noopener noreferrer"
            className="flex max-w-[280px] items-center gap-2.5 rounded-xl bg-slate-100 px-3 py-2 text-left text-[13px] font-medium text-slate-700 transition hover:bg-slate-200">
            <FileText size={20} className="shrink-0" aria-hidden="true" />
            <span className="min-w-0">
                <span className="block truncate">{name}</span>
                <span className="block text-[11px] font-normal text-slate-500">Открыть файл</span>
            </span>
        </a>
    );
}

/* Вложения пузыря: фото — превью с просмотром поверх экрана, видео и голосовое — плееры,
   документ — карточкой с именем. Ссылки — наши подписанные, сервер отдаёт файл Syntony. */
function Media({ item }) {
    const [zoom, setZoom] = useState(false);
    const pieces = [];
    if (item.photo) {
        pieces.push(
            <React.Fragment key="photo">
                <ChatMessageImage src={item.photo} label="Фото" onOpen={() => setZoom(true)} />
                <IosModal open={zoom} onClose={() => setZoom(false)} title="Фото" maxWidth="max-w-3xl">
                    <img src={item.photo} alt="" className="mx-auto max-h-[72vh] w-auto rounded-2xl" />
                    <div className="mt-3 text-center">
                        <a href={item.photo} target="_blank" rel="noopener noreferrer"
                            className="text-[13px] font-medium text-blue-600 hover:underline">
                            Открыть оригинал
                        </a>
                    </div>
                </IosModal>
            </React.Fragment>,
        );
    }
    if (item.video) {
        pieces.push(<video key="video" controls preload="metadata" src={item.video}
            className="max-h-72 w-[280px] max-w-full rounded-xl bg-slate-100" />);
    }
    if (item.audio) pieces.push(<ChatAudioPlayer key="audio" src={item.audio} />);
    if (item.pdf) pieces.push(<FileChip key="pdf" href={item.pdf} name="PDF" />);
    item.attachments.forEach((att, index) => {
        if (att.link !== item.photo) pieces.push(<FileChip key={`file-${index}`} href={att.link} name={att.name || 'Файл'} />);
    });
    if (!pieces.length) return null;
    return <div className="flex flex-col items-start gap-1.5">{pieces}</div>;
}

const Bubble = memo(function Bubble({ item }) {
    const { out } = item;
    const hasMedia = Boolean(item.photo || item.video || item.audio || item.pdf || item.attachments.length);
    const tone = !out ? 'wazzup-message-incoming rounded-bl-md bg-white text-slate-900 ring-1 ring-slate-200/60'
        : item.auto ? 'syntony-message-auto rounded-br-md bg-slate-200 text-slate-800'
            : 'wazzup-message-outgoing rounded-br-md bg-[#dcf8c6] text-slate-900';
    return (
        <div data-message-id={item.id} data-message-date={item.created}
            className={`wazzup-message-row flex items-start gap-1.5 ${out ? 'justify-end' : 'justify-start'} px-3 sm:px-4`}>
            <div className={`flex min-w-0 max-w-[85%] flex-col sm:max-w-[min(78%,720px)] ${out ? 'items-end' : 'items-start'}`}>
                {item.showAuthor && (
                    <div className="wz-wall-label mb-1 flex max-w-full items-center gap-1 px-1 text-[11px] font-medium leading-4 text-slate-500"
                        title={item.author}>
                        {item.auto && <Bot size={11} className="shrink-0" aria-hidden="true" />}
                        <span className="truncate">{item.author}</span>
                    </div>
                )}
                <div className={`wazzup-message-bubble min-w-0 max-w-full rounded-2xl px-3 py-2 text-[14.5px] leading-[1.45] shadow-[0_1px_1px_rgba(15,23,42,0.05)] ${tone}`}>
                    {hasMedia && <div className={item.text ? 'mb-1' : ''}><Media item={item} /></div>}
                    {item.text && <div className="whitespace-pre-wrap break-words"><ChatMessageText text={item.text} /></div>}
                    {!item.text && !hasMedia && <div className="italic text-slate-500">[сообщение]</div>}
                    <div className="wazzup-message-meta mt-0.5 flex flex-wrap items-center justify-end gap-1 text-[11px] text-slate-500">
                        <span>{item.time}</span>
                        {out && item.status && <MessageDeliveryStatus status={item.status} />}
                    </div>
                </div>
                {item.failure && (
                    <div role="alert" className="wz-wall-label mt-1 flex max-w-full items-start gap-1 px-1 text-[12px] leading-4 text-rose-600">
                        <AlertCircle size={13} className="mt-px shrink-0" aria-hidden="true" />
                        <span>{item.failure}</span>
                    </div>
                )}
            </div>
        </div>
    );
});

export default function SyntonyThread({ chatKey, messages, loading = false, error = '', truncated = false }) {
    const box = useRef(null);
    const items = useMemo(() => threadItems(messages), [messages]);
    const loaded = Array.isArray(messages);
    // Открытый чат — с последних сообщений; новое приходит — лента держится на нём, пока
    // человек сам не ушёл читать выше (тот же хук, что у «Архивных чатов»).
    useThreadEnd(box, { chatKey, loaded });
    return (
        <div className="wz-thread-surface relative min-h-0 flex-1">
            <ThreadScrollDate box={box} chatKey={chatKey} />
            <div ref={box} className="wazzup-scrollbar h-full overflow-y-auto overscroll-contain py-3" data-testid="syntony-thread">
                <div className="mx-auto w-full max-w-[1040px] space-y-2">
                    {error && (
                        <div className="flex justify-center px-4 py-8">
                            <span role="alert" className="wz-wall-note inline-flex items-center gap-2 text-[13px] text-rose-600">
                                <AlertCircle size={15} className="shrink-0" aria-hidden="true" /> {error}
                            </span>
                        </div>
                    )}
                    {!error && !loaded && loading && (
                        <div className="flex justify-center py-8">
                            <span className="wz-wall-note inline-flex items-center gap-2 text-sm text-slate-400">
                                <Loader2 size={15} className="animate-spin" aria-hidden="true" /> Загрузка переписки…
                            </span>
                        </div>
                    )}
                    {!error && loaded && truncated && (
                        <div className="flex justify-center px-4 pb-1">
                            <span className="wz-wall-note rounded-full bg-slate-500/10 px-3 py-1 text-center text-[11.5px] text-slate-500">
                                Показаны последние сообщения — вся переписка в окне Syntony
                            </span>
                        </div>
                    )}
                    {!error && items.map((item) => {
                        if (item.kind === 'day') {
                            return (
                                <div key={item.key} className="flex justify-center py-1.5">
                                    <span className="wz-day-pill rounded-full bg-slate-500/10 px-3 py-1 text-[11px] font-medium text-slate-500">
                                        {item.label}
                                    </span>
                                </div>
                            );
                        }
                        if (item.kind === 'system') {
                            return (
                                <div key={item.key} className="flex justify-center px-4">
                                    <span className="wz-day-pill max-w-[85%] rounded-full bg-slate-500/10 px-3 py-1 text-center text-[11px] font-medium text-slate-500">
                                        {item.text}{item.time ? ` · ${item.time}` : ''}
                                    </span>
                                </div>
                            );
                        }
                        return <Bubble key={item.key} item={item} />;
                    })}
                    {!error && loaded && !items.length && (
                        <div className="flex justify-center py-8">
                            <span className="wz-wall-note text-sm text-slate-400">В этом чате пока нет сообщений</span>
                        </div>
                    )}
                </div>
            </div>
        </div>
    );
}
