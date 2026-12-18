/* Запросы в другие отделы: переписка по запросу и список запросов оператора (задача #335, п. 8).
 *
 * Thread — запрос с перепиской, один на два места: окно запроса из списка «Запросы» раздела
 * портала (variant="window", RequestsList.jsx) и вкладка «Запросы» страницы карточки в iCORE
 * Phone (variant="phone": список, по нажатию — переписка с кнопкой «назад», окно телефона
 * узкое). Кто что видит и кто меняет статус запроса, решает сервер; экран только рисует.
 *
 * Переписка. Запрос ушёл в Telegram-группу — пишем в группу, ответы приходят оттуда. Запрос
 * только на доске — переписка остаётся в портале: оператор спрашивает, ведущие доску
 * отвечают ему и просят недостающее. Переносы по доске стоят в переписке строками: оператор
 * видит, кто и когда передал запрос дальше.
 *
 * Свежесть. У страницы телефона нет колокола портала, поэтому список перечитывается сам
 * раз в полминуты, открытая переписка — раз в 15 секунд, и обе — при возврате во вкладку.
 * В портале тот же опрос плюс тычок колокола (reloadKey).
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
    ArrowLeft, ArrowRight, CornerUpLeft, ExternalLink, FileText, Film, IdCard, Image as ImageIcon, Inbox, Link2, Loader2,
    MessagesSquare, Paperclip, RotateCcw, Search, Send, Shuffle, Tag, Timer, UserCheck, UserMinus, UserPlus, X,
} from 'lucide-react';

import CustomSelect from '../ui/CustomSelect';
import { IosSegmented, iosBtnGhost, iosBtnPrimary, iosBtnSecondary, iosInput } from '../ui/ios';
import { resolveRequestFile } from './cardsApi';
import {
    CLOSED_STAGES, REQUEST_FILTERS, categoriesOfDirection, dueInfo, errorText, fieldValueText, fmtSize, fmtWhen,
    historyLine, isFreshFor, isMine, quoteOf, reasonLeafOptions, requestLink, requestTimers, requestTitle, senderColor,
    sourceLine, topicFromValue, uploadsProblem,
} from './cardRules';
import { EmptyState, GrowingTextarea, PickedFiles, RequestBadge, Spinner } from './ui';

const LIST_POLL_MS = 30000;
const THREAD_POLL_MS = 15000;

const FILE_ICONS = { photo: ImageIcon, video: Film, document: FileText };

/* Вложение сообщения. Картинка и видео открываются тут же, документ — в новой вкладке
   (в телефоне её открывает системный браузер). Адрес из памяти освобождаем при закрытии. */
function MessageFile({ api, requestId, message, onError }) {
    const [busy, setBusy] = useState(false);
    const [viewer, setViewer] = useState(null);
    const revokeRef = useRef(null);
    const file = message.file;
    const Icon = FILE_ICONS[file.kind] || FileText;

    const close = useCallback(() => {
        if (revokeRef.current) revokeRef.current();
        revokeRef.current = null;
        setViewer(null);
    }, []);
    useEffect(() => close, [close]);

    const open = async () => {
        if (busy) return;
        setBusy(true);
        try {
            const found = await resolveRequestFile(api, requestId, message.id);
            if (file.kind === 'photo' || file.kind === 'video') {
                revokeRef.current = found.revoke;
                setViewer(found.url);
            } else {
                const link = document.createElement('a');
                link.href = found.url;
                link.target = '_blank';
                link.rel = 'noopener';
                if (found.url.startsWith('blob:')) link.download = file.name || 'file';
                document.body.appendChild(link);
                link.click();
                link.remove();
                // Адрес из памяти нужен браузеру ещё мгновение после нажатия.
                setTimeout(found.revoke, 60000);
            }
        } catch (error) {
            onError(errorText(error, 'Файл не открылся'));
        } finally {
            setBusy(false);
        }
    };

    return (
        <>
            <button type="button" onClick={open}
                    className="mt-1 flex max-w-full items-center gap-2 rounded-xl bg-white/70 px-2.5 py-1.5 text-left text-[12.5px] text-slate-700 ring-1 ring-slate-200/80 transition hover:bg-white active:scale-[0.99]">
                {busy ? <Loader2 size={14} className="shrink-0 animate-spin text-slate-400" />
                    : <Icon size={14} className="shrink-0 text-slate-400" aria-hidden="true" />}
                <span className="min-w-0 truncate">{file.name || 'Файл'}</span>
                {file.size ? <span className="shrink-0 tabular-nums text-slate-400">{fmtSize(file.size)}</span> : null}
            </button>
            {message.pending && (
                <div className="mt-0.5 text-[11px] text-amber-600">Не дошёл до группы — отправьте запрос ещё раз</div>
            )}
            {viewer && (
                <div className="fixed inset-0 z-[150] flex items-center justify-center bg-slate-900/80 p-4"
                     onClick={close} role="dialog" aria-label={file.name || 'Вложение'}>
                    <button type="button" onClick={close} aria-label="Закрыть"
                            className="absolute right-4 top-4 grid h-9 w-9 place-items-center rounded-full bg-white/15 text-white hover:bg-white/25">
                        <X size={18} />
                    </button>
                    {file.kind === 'video'
                        ? <video src={viewer} controls autoPlay className="max-h-full max-w-full rounded-xl"
                                 onClick={(event) => event.stopPropagation()} />
                        : <img src={viewer} alt={file.name || ''} className="max-h-full max-w-full rounded-xl object-contain"
                               onClick={(event) => event.stopPropagation()} />}
                </div>
            )}
        </>
    );
}

/* Строка истории посреди переписки: перенос по статусам и события обработки (IC-370) —
   кто принял, кому назначили, куда передали, кто вернул в работу. Под ней — подробность:
   итог решения, причина отмены, комментарий к передаче. */
const StageLine = ({ message }) => {
    const line = historyLine(message);
    const what = line?.what || message.stage_label || message.event_label || '';
    return (
        <div className="flex flex-col items-center gap-0.5 py-0.5">
            <span className="inline-flex max-w-full items-center gap-1.5 rounded-full bg-slate-100 px-2.5 py-1 text-[11.5px] text-slate-500">
                <ArrowRight size={12} className="shrink-0 text-slate-400" aria-hidden="true" />
                <span className="min-w-0 truncate">
                    {message.direction === 'event' && message.author_name ? (
                        <><span className="font-medium text-slate-700">{message.author_name}</span> {what}</>
                    ) : (
                        <><span className="font-medium text-slate-700">{what}</span>{message.author_name ? ` · ${message.author_name}` : ''}</>
                    )}
                </span>
                <span className="shrink-0 tabular-nums text-slate-400">{fmtWhen(message.created_at)}</span>
            </span>
            {line?.note && (
                <span className="max-w-[min(85%,40rem)] whitespace-pre-wrap break-words text-center text-[12px] text-slate-600">{line.note}</span>
            )}
        </div>
    );
};

const DUE_TONES = { red: 'text-rose-600 font-medium', amber: 'text-amber-700', '': 'text-slate-500' };

export function Thread({
    api, requestId, variant = 'phone', onBack = null, onChanged, toast, limits, reloadKey = 0, userId = null,
    stages = [], onOpenCard = null, onLeft = null, initialPanel = null, categories = [],
}) {
    const [detail, setDetail] = useState(null);
    // Таймеры тикают сами (владелец, 17.12.2026: «отслеживать время и скорость обработки»).
    const [nowMs, setNowMs] = useState(() => Date.now());
    useEffect(() => {
        const timer = setInterval(() => setNowMs(Date.now()), 20000);
        return () => clearInterval(timer);
    }, []);
    const [failed, setFailed] = useState('');
    const [text, setText] = useState('');
    const [files, setFiles] = useState([]);
    const [replyTo, setReplyTo] = useState(null);
    const [busy, setBusy] = useState('');
    // Действие, которому нужен ввод, — на месте поля сообщения: закрыть с итогом, передать в
    // другой отдел, вернуть в работу. Вложенных окон поверх окна запроса нет.
    const [panel, setPanel] = useState(null);
    const [panelText, setPanelText] = useState('');
    const [panelTarget, setPanelTarget] = useState('');
    const [panelTried, setPanelTried] = useState(false);
    const endRef = useRef(null);
    const fileRef = useRef(null);
    const countRef = useRef(0);
    const phone = variant === 'phone';

    const load = useCallback(async (quiet = false) => {
        try {
            const { data } = await api.request(requestId);
            setDetail(data);
            setFailed('');
            // Автор открыл запрос — «непрочитано» погасло и в списке.
            if (!quiet) onChanged(data.request);
        } catch (error) {
            if (!quiet) setFailed(errorText(error, 'Запрос не открылся'));
        }
    }, [api, requestId, onChanged]);

    useEffect(() => {
        setDetail(null);
        setText('');
        setFiles([]);
        setReplyTo(null);
        setPanel(null);
        countRef.current = 0;
        load();
    }, [load]);

    useEffect(() => {
        const timer = setInterval(() => {
            if (document.visibilityState !== 'hidden') load(true);
        }, THREAD_POLL_MS);
        return () => clearInterval(timer);
    }, [load]);
    useEffect(() => { if (reloadKey) load(true); }, [reloadKey, load]);

    // Вниз — когда в нити прибавилось сообщений (и при открытии), а не на каждый опрос.
    const messages = detail?.messages || [];
    useEffect(() => {
        if (messages.length !== countRef.current) {
            countRef.current = messages.length;
            endRef.current?.scrollIntoView({ block: 'end' });
        }
    }, [messages.length]);

    // Из меню статуса в списке выбрали «Решён» или «Отменён» — окно открывается сразу на поле итога.
    const initialRef = useRef(initialPanel);
    useEffect(() => {
        const first = initialRef.current;
        if (!detail || !first) return;
        initialRef.current = null;
        if (first.kind === 'close' && detail.can_move) openPanel('close', { stage: first.stage });
        // openPanel — обычная функция этого же рендера, от неё эффект не зависит.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [detail]);

    const act = async (name, work, done) => {
        if (busy) return false;
        setBusy(name);
        try {
            const { data } = await work();
            if (data.left) {
                // Запрос ушёл в отдел, где смотрящего нет: окно закрывается, в списке его больше нет.
                toast(typeof done === 'function' ? done(data) : done, 'success');
                onChanged(data.request);
                onLeft?.(data.request);
                return true;
            }
            setDetail(data);
            if (data.delivery_error) toast(`Не всё дошло до группы: ${data.delivery_error}`, 'error');
            else if (done) toast(typeof done === 'function' ? done(data) : done, 'success');
            onChanged(data.request);
            return true;
        } catch (error) {
            toast(errorText(error), 'error');
            return false;
        } finally {
            setBusy('');
        }
    };

    const send = async () => {
        const body = text.trim();
        if (!body && !files.length) return;
        const ok = await act('send', () => api.replyRequest(requestId, { body, reply_to: replyTo?.id }, files));
        if (ok) {
            setText('');
            setFiles([]);
            setReplyTo(null);
        }
    };

    const pickFiles = (event) => {
        const next = [...files, ...Array.from(event.target.files || [])];
        event.target.value = '';
        const problem = uploadsProblem(next, limits);
        if (problem) { toast(problem, 'error'); return; }
        setFiles(next);
    };

    const openPanel = (kind, extra = {}) => {
        setPanel({ kind, ...extra });
        setPanelText('');
        setPanelTarget('');
        setPanelTried(false);
    };

    const stageList = (detail?.stages?.length ? detail.stages : stages) || [];
    const request = detail?.request;
    // В меню — видимые стадии и та, где запрос стоит сейчас (даже если её скрыли).
    const stageOptions = useMemo(() => stageList
        .filter((item) => !item.hidden || item.value === request?.stage)
        .map((item) => ({ value: item.value, label: item.label })), [stageList, request?.stage]);
    // Причины для «Исправить причину» — до ранних выходов: хуки идут в одном порядке на каждом рендере.
    // Из дерева направления звонка запроса (18.12.2026): у исходящих свои причины.
    const reasonOptions = useMemo(() => reasonLeafOptions(categoriesOfDirection(categories, request?.direction)),
        [categories, request?.direction]);

    if (failed) {
        return (
            <div className="flex h-full flex-col">
                {phone && <BackRow onBack={onBack} />}
                <EmptyState title={failed}>
                    <button type="button" onClick={() => load()} className={`${iosBtnSecondary} mt-4`}>Повторить</button>
                </EmptyState>
            </div>
        );
    }
    if (!detail) return <Spinner text="Открываем запрос…" />;

    const closed = Boolean(request.closed);
    // Запрос с группой, который до неё не дошёл: писать некуда, пока не отправят заново.
    const undelivered = request.delivery_status === 'failed' || request.delivery_status === 'pending';
    const boardOnly = request.delivery_status === 'none';
    const own = Number(request.created_by) === Number(userId);
    const placeholder = !boardOnly ? 'Написать в группу отдела…'
        : own ? 'Написать по запросу…' : detail.can_move ? 'Написать автору…' : 'Дополнить запрос…';
    const due = dueInfo(request);
    const timers = requestTimers(request, new Date(nowMs));
    const dueTimer = timers.some((item) => item.key === 'due');
    // Запрос из чата Тез (18.12.2026): строка источника в шапке; запрос из звонка не подписываем.
    const source = sourceLine(request);
    const stageLabel = (value) => stageList.find((item) => item.value === value)?.label || value;
    const chooseStage = (value) => {
        if (!value || value === request.stage) return;
        // «Решён» и «Отменён» — только с итогом или причиной: их увидит автор (п. 5 ТЗ).
        if (CLOSED_STAGES.includes(value)) { openPanel('close', { stage: value }); return; }
        act('stage', () => api.setRequestStage(requestId, value), (data) => `Запрос №${requestId} — «${data.request.stage_label}»`);
    };
    const memberOptions = (detail.members || []).map((item) => ({
        value: String(item.user_id), label: item.role === 'lead' ? `${item.name} · руководитель` : item.name,
    }));
    const hasActions = detail.can_take || detail.can_assign || detail.can_transfer || (onOpenCard && request.card_id);

    const submitPanel = async () => {
        setPanelTried(true);
        if (panel.kind === 'close') {
            if (panelText.trim().length < 3) return;
            const ok = await act('stage', () => api.setRequestStage(requestId, panel.stage, panelText.trim()),
                (data) => `Запрос №${requestId} — «${data.request.stage_label}»`);
            if (ok) setPanel(null);
        } else if (panel.kind === 'transfer') {
            if (!panelTarget) return;
            const target = (detail.targets || []).find((item) => String(item.id) === String(panelTarget));
            const ok = await act('transfer', () => api.transferRequest(requestId, Number(panelTarget), panelText.trim()),
                `Запрос №${requestId} передан в отдел «${target?.title || ''}»`);
            if (ok) setPanel(null);
        } else if (panel.kind === 'reopen') {
            const ok = await act('reopen', () => api.reopenRequest(requestId, panelText.trim()), `Запрос №${requestId} снова в работе`);
            if (ok) setPanel(null);
        } else if (panel.kind === 'topic') {
            if (!panelTarget) return;
            const ok = await act('topic', () => api.correctTopic(requestId, topicFromValue(panelTarget)),
                (data) => `Причина исправлена: ${data.request.topic_title}`);
            if (ok) setPanel(null);
        }
    };

    // Ссылка на запрос — в буфер; в телефоне буфера может не быть — тогда через скрытое поле.
    const copyLink = async () => {
        const base = (typeof import.meta !== 'undefined' && import.meta.env?.BASE_URL) || '/';
        const link = requestLink(requestId, window.location.origin, base);
        try {
            await navigator.clipboard.writeText(link);
        } catch {
            const area = document.createElement('textarea');
            area.value = link;
            area.setAttribute('readonly', '');
            area.style.position = 'fixed';
            area.style.opacity = '0';
            document.body.appendChild(area);
            area.select();
            try { document.execCommand('copy'); } catch { /* нечем копировать — ссылку покажет тост */ }
            area.remove();
        }
        toast(`Ссылка на запрос №${requestId} скопирована`, 'success');
    };

    const panelBlock = panel && (
        <div className="space-y-2" data-request-panel={panel.kind}>
            <div className="text-[13px] font-semibold text-slate-800">
                {panel.kind === 'close' && (panel.stage === 'resolved' ? `${stageLabel(panel.stage)}: результат решения` : `${stageLabel(panel.stage)}: причина`)}
                {panel.kind === 'transfer' && 'Передать в другой отдел'}
                {panel.kind === 'reopen' && 'Вернуть в работу'}
                {panel.kind === 'topic' && 'Исправить причину'}
            </div>
            {panel.kind === 'topic' && (
                <div className="space-y-1">
                    <p className="px-1 text-[12px] text-slate-500">
                        Оператор выбрал: {request.topic_title || 'без причины'}. Исправление попадёт в отчёт «Ошибки в категориях».
                    </p>
                    <CustomSelect variant="ios" searchable value={panelTarget} onChange={setPanelTarget} placeholder="Выберите верную причину"
                                  options={reasonOptions} className={`w-full rounded-xl ${panelTried && !panelTarget ? 'ring-2 ring-rose-300' : ''}`}
                                  ariaLabel="Верная причина запроса" />
                    {panelTried && !panelTarget && <p className="px-1 text-[12px] text-rose-600">Выберите причину</p>}
                </div>
            )}
            {panel.kind === 'transfer' && (
                <div className="space-y-1">
                    <CustomSelect variant="ios" value={panelTarget} onChange={setPanelTarget} placeholder="Выберите отдел"
                                  options={(detail.targets || []).map((item) => ({ value: String(item.id), label: item.title }))}
                                  className={`w-full rounded-xl ${panelTried && !panelTarget ? 'ring-2 ring-rose-300' : ''}`}
                                  ariaLabel="Отдел, которому передать запрос" />
                    {panelTried && !panelTarget && <p className="px-1 text-[12px] text-rose-600">Выберите отдел</p>}
                </div>
            )}
            {panel.kind !== 'topic' && (
            <GrowingTextarea value={panelText} onChange={setPanelText} maxRows={5} autoFocus={panel.kind !== 'transfer'}
                             placeholder={panel.kind === 'close' ? (panel.stage === 'resolved' ? 'Что сделали — это увидит автор запроса' : 'Почему запрос отменён — это увидит автор')
                                 : panel.kind === 'transfer' ? 'Комментарий для отдела — необязательно' : 'Что осталось нерешённым — необязательно'}
                             className={`${iosInput} min-h-[40px] w-full ${panel.kind === 'close' && panelTried && panelText.trim().length < 3 ? 'ring-2 ring-rose-300' : ''}`} />
            )}
            {panel.kind === 'close' && panelTried && panelText.trim().length < 3 && (
                <p className="px-1 text-[12px] text-rose-600">
                    {panel.stage === 'resolved' ? 'Напишите результат решения' : 'Напишите причину отмены'}
                </p>
            )}
            <div className="flex justify-end gap-2">
                <button type="button" onClick={() => setPanel(null)} disabled={Boolean(busy)} className={iosBtnSecondary}>Отмена</button>
                <button type="button" onClick={submitPanel} disabled={Boolean(busy)} className={iosBtnPrimary}>
                    {busy ? <Loader2 size={15} className="animate-spin" /> : null}
                    {panel.kind === 'close' ? 'Закрыть запрос' : panel.kind === 'transfer' ? 'Передать'
                        : panel.kind === 'topic' ? 'Исправить' : 'Вернуть в работу'}
                </button>
            </div>
        </div>
    );

    return (
        <div className="flex h-full min-h-0 flex-col">
            <div className="shrink-0 border-b border-slate-200/70 px-4 py-3">
                <div className="flex items-start gap-2">
                    {/* В телефоне список скрыт под перепиской — назад к нему стрелкой. */}
                    {phone && (
                        <button type="button" onClick={onBack} aria-label="К списку запросов"
                                className="-ml-1.5 mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-lg text-slate-500 hover:bg-slate-100">
                            <ArrowLeft size={17} />
                        </button>
                    )}
                    <div className="min-w-0 flex-1">
                        {phone && (
                            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                                <span className="text-[15px] font-semibold text-slate-900">{requestTitle(request)}</span>
                                {!detail.can_move && <RequestBadge request={request} />}
                            </div>
                        )}
                        {(request.type_title || request.topic_title) && (
                            <div className={phone ? 'mt-0.5 text-[12.5px] text-slate-600' : 'text-[13.5px] font-medium text-slate-800'}>
                                {request.type_title || request.topic_title}
                            </div>
                        )}
                        {request.type_title && request.topic_title && (
                            <div className="text-[12px] text-slate-500">{request.topic_title}</div>
                        )}
                        <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[12px] text-slate-500">
                            {request.account && (
                                <a href={request.account.url} target="_blank" rel="noopener noreferrer"
                                   className="inline-flex items-center gap-1 text-blue-600 hover:underline">
                                    {request.account.kind_label}{request.account.full_name ? ` · ${request.account.full_name}` : ''} · ID {request.account.tez_id}
                                    <ExternalLink size={11} aria-hidden="true" />
                                </a>
                            )}
                            {request.phone_text && <span className="tabular-nums">{request.phone_text}</span>}
                            {request.city && <span>{request.city}</span>}
                            {request.order_number && <span className="tabular-nums">Заказ {request.order_number}</span>}
                            {/* Источник (18.12.2026): запрос из чата Тез — откуда он и ссылка на сам чат. */}
                            {source && (
                                <span className="inline-flex min-w-0 items-center gap-1 text-slate-600" data-request-source={request.source}
                                      title={source.author ? `В Тез: ${source.author}` : undefined}>
                                    <MessagesSquare size={12} className="shrink-0 text-slate-400" aria-hidden="true" />
                                    {source.url ? (
                                        <a href={source.url} target="_blank" rel="noopener noreferrer"
                                           className="inline-flex min-w-0 items-center gap-1 text-blue-600 hover:underline">
                                            <span className="truncate">{source.title ? `${source.label} · ${source.title}` : source.label}</span>
                                            <ExternalLink size={11} className="shrink-0" aria-hidden="true" />
                                        </a>
                                    ) : (
                                        <span className="truncate">{source.title ? `${source.label} · ${source.title}` : source.label}</span>
                                    )}
                                </span>
                            )}
                            <span>{request.created_by_name} · {fmtWhen(request.created_at)}</span>
                        </div>
                        {((phone && request.destination_title) || !detail.can_assign || (due && !dueTimer)) && (
                            <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5 text-[12px] text-slate-500">
                                {/* В окне портала отдел уже стоит в заголовке окна — второй раз не пишем. */}
                                {phone && request.destination_title && (
                                    <span>Отдел: <span className="text-slate-700">{request.destination_title}</span></span>
                                )}
                                {!detail.can_assign && (
                                    <span>Ответственный: <span className="text-slate-700">{request.assignee_name || 'ещё не принят'}</span></span>
                                )}
                                {/* Срок, у которого уже есть таймер, второй строкой не пишем — точное время в подсказке таймера. */}
                                {due && !dueTimer && <span className={DUE_TONES[due.tone] || DUE_TONES['']}>{due.text}</span>}
                            </div>
                        )}
                        {timers.length > 0 && (
                            <div className="mt-1.5 flex flex-wrap items-center gap-1.5" data-request-timers>
                                <Timer size={13} className="text-slate-400" aria-hidden="true" />
                                {timers.map((item) => (
                                    <span key={item.key} title={item.key === 'due' ? (due?.text || '') : ''}
                                          className={`inline-flex items-center gap-1 rounded-lg px-2 py-0.5 text-[12px] tabular-nums ${
                                        item.tone === 'red' ? 'bg-rose-50 text-rose-700' : item.tone === 'amber' ? 'bg-amber-50 text-amber-800' : 'bg-slate-100 text-slate-600'}`}>
                                        <span className="text-slate-400">{item.label}</span> {item.text}
                                    </span>
                                ))}
                            </div>
                        )}
                        {request.fields?.length > 0 && (
                            <div className="mt-1.5 flex flex-wrap gap-1.5">
                                {request.fields.map((field) => (
                                    <span key={field.label} className="inline-flex max-w-full items-center gap-1 rounded-lg bg-slate-100 px-2 py-0.5 text-[12px] text-slate-600">
                                        <span className="shrink-0 text-slate-400">{field.label}:</span>
                                        <span className="min-w-0 truncate text-slate-800">{fieldValueText(field)}</span>
                                    </span>
                                ))}
                            </div>
                        )}
                    </div>
                    {/* Статус меняют те, кто ведёт запрос; остальным он виден бейджем. */}
                    {detail.can_move ? (
                        <CustomSelect variant="ios" value={request.stage} options={stageOptions} className="w-52 shrink-0"
                                      ariaLabel="Статус запроса" disabled={Boolean(busy)} onChange={chooseStage} />
                    ) : (!phone && <RequestBadge request={request} className="shrink-0" />)}
                </div>
                {/* Поделиться, присоединиться, исправить причину (17.12.2026) — и у закрытого запроса. */}
                <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[12.5px]">
                    <button type="button" onClick={copyLink} className={`${iosBtnGhost} py-1`} title="Скопировать ссылку на запрос">
                        <Link2 size={14} /> Ссылка
                    </button>
                    {detail.can_join && (
                        <button type="button" disabled={Boolean(busy)} className={`${iosBtnGhost} py-1`}
                                onClick={() => act('join', () => api.joinRequest(requestId), `Вы присоединились к запросу №${requestId}`)}>
                            <UserPlus size={14} /> Присоединиться
                        </button>
                    )}
                    {detail.joined && (
                        <button type="button" disabled={Boolean(busy)} className={`${iosBtnGhost} py-1`} title="Перестать следить за запросом"
                                onClick={() => act('leave', () => api.leaveRequest(requestId), `Вы больше не следите за запросом №${requestId}`)}>
                            <UserMinus size={14} /> Отписаться
                        </button>
                    )}
                    {detail.can_correct_topic && reasonOptions.length > 0 && (
                        <button type="button" disabled={Boolean(busy)} className={`${iosBtnGhost} py-1`}
                                onClick={() => openPanel('topic')}>
                            <Tag size={14} /> Исправить причину
                        </button>
                    )}
                    {(detail.participants || []).length > 0 && (
                        <span className="min-w-0 truncate text-slate-500" title={detail.participants.map((item) => item.name).join(', ')}>
                            Участники: {detail.participants.map((item) => item.name).join(', ')}
                        </span>
                    )}
                </div>
                {hasActions && !closed && (
                    <div className="mt-2 flex flex-wrap items-center gap-2">
                        {detail.can_take && (
                            <button type="button" disabled={Boolean(busy)} className={`${iosBtnPrimary} py-1.5`}
                                    onClick={() => act('take', () => api.takeRequest(requestId), `Запрос №${requestId} — вы ответственный`)}>
                                {busy === 'take' ? <Loader2 size={14} className="animate-spin" /> : <UserCheck size={14} />} Принять в работу
                            </button>
                        )}
                        {detail.can_assign && memberOptions.length > 0 && (
                            <span className="flex items-center gap-1.5 text-[12.5px] text-slate-500">
                                Ответственный
                                <CustomSelect variant="ios" searchable value={request.assignee_id ? String(request.assignee_id) : ''}
                                              placeholder="Не назначен" options={memberOptions} className="w-56" disabled={Boolean(busy)}
                                              ariaLabel="Ответственный за запрос"
                                              onChange={(value) => {
                                                  if (!value || String(value) === String(request.assignee_id)) return;
                                                  act('assign', () => api.assignRequest(requestId, Number(value)),
                                                      (data) => `Ответственный — ${data.request.assignee_name}`);
                                              }} />
                            </span>
                        )}
                        {detail.can_transfer && (detail.targets || []).length > 0 && (
                            <button type="button" disabled={Boolean(busy)} onClick={() => openPanel('transfer')}
                                    className={`${iosBtnSecondary} py-1.5`}>
                                <Shuffle size={14} /> Передать в другой отдел
                            </button>
                        )}
                        {onOpenCard && request.card_id && (
                            <button type="button" onClick={() => onOpenCard(request.card_id)} className={`${iosBtnGhost} py-1.5`}>
                                <IdCard size={14} /> Карточка клиента
                            </button>
                        )}
                    </div>
                )}
                {undelivered && (
                    <div className="mt-2 flex flex-wrap items-center gap-2 rounded-xl bg-rose-50 px-3 py-2 text-[12.5px] text-rose-700 ring-1 ring-rose-100">
                        <span className="min-w-0 flex-1">
                            Запрос не дошёл до группы{request.delivery_error ? `: ${request.delivery_error}` : ''}
                        </span>
                        {detail.can_act && (
                            <button type="button" disabled={Boolean(busy)}
                                    onClick={() => act('retry', () => api.retryRequest(requestId), 'Запрос отправлен')}
                                    className="inline-flex items-center gap-1.5 rounded-lg bg-white px-2.5 py-1 font-semibold text-rose-700 ring-1 ring-rose-200 hover:bg-rose-50 disabled:opacity-50">
                                <RotateCcw size={12} /> Отправить ещё раз
                            </button>
                        )}
                    </div>
                )}
            </div>

            <div className="thin-scroll min-h-0 flex-1 space-y-2 overflow-y-auto px-4 py-3">
                {messages.map((message) => {
                    if (message.direction === 'stage' || message.direction === 'event') {
                        return <StageLine key={message.id} message={message} />;
                    }
                    const mine = isMine(message, userId);
                    const quote = quoteOf(message, messages);
                    return (
                        <div key={message.id} className={`group flex ${mine ? 'justify-end' : 'justify-start'}`}>
                            {/* Потолок ширины — для чтения: на широком экране 85 % переписки дали бы строку во весь монитор. */}
                            <div className={`max-w-[min(85%,46rem)] rounded-2xl px-3 py-2 text-[13.5px] leading-snug ${
                                mine ? 'bg-blue-50 text-slate-900' : 'bg-slate-100 text-slate-900'}`}>
                                {!mine && (
                                    <div className={`text-[11.5px] font-semibold ${senderColor(message)}`}>
                                        {message.author_name || 'Сотрудник отдела'}
                                    </div>
                                )}
                                {quote && (
                                    <div className="mb-1 border-l-2 border-slate-300 pl-2 text-[11.5px] text-slate-500">
                                        <span className="font-medium">{quote.author}</span>
                                        <span className="block truncate">{quote.text}</span>
                                    </div>
                                )}
                                {message.body && <div className="whitespace-pre-wrap break-words">{message.body}</div>}
                                {message.file && (
                                    <MessageFile api={api} requestId={requestId} message={message}
                                                 onError={(problem) => toast(problem, 'error')} />
                                )}
                                <div className="mt-0.5 flex items-center justify-end gap-2 text-[10.5px] text-slate-400">
                                    {!mine && detail.can_act && !closed && message.tg_message_id && (
                                        <button type="button" onClick={() => setReplyTo(message)}
                                                className="inline-flex items-center gap-0.5 text-slate-400 hover:text-blue-600">
                                            <CornerUpLeft size={11} /> Ответить
                                        </button>
                                    )}
                                    {message.via === 'partner' && <span>из чата Тез</span>}
                                    <span className="tabular-nums">{fmtWhen(message.created_at)}</span>
                                </div>
                            </div>
                        </div>
                    );
                })}
                <div ref={endRef} />
            </div>

            {/* Окошко действия (в т. ч. «Исправить причину» у ООЗ, которая запрос не ведёт) — и без права писать. */}
            {!(detail.can_act || detail.can_reopen) && panelBlock && (
                <div className="shrink-0 space-y-2 border-t border-slate-200/70 px-4 py-3">{panelBlock}</div>
            )}
            {(detail.can_act || detail.can_reopen) && (
                <div className="shrink-0 space-y-2 border-t border-slate-200/70 px-4 py-3">
                    {panelBlock || (closed ? (
                        <div className="flex flex-wrap items-start gap-2">
                            <div className="min-w-0 flex-1 text-[12.5px] text-slate-500">
                                <div>
                                    {request.stage_label}{request.resolved_by_name ? ` · ${request.resolved_by_name}` : ''}
                                    {request.resolved_at ? ` · ${fmtWhen(request.resolved_at)}` : ''}
                                </div>
                                {request.resolution && (
                                    <div className="mt-0.5 whitespace-pre-wrap break-words text-[13px] text-slate-700">{request.resolution}</div>
                                )}
                            </div>
                            {detail.can_reopen && (
                                <button type="button" onClick={() => openPanel('reopen')} disabled={Boolean(busy)}
                                        className={`${iosBtnSecondary} shrink-0 py-1.5`}>
                                    <RotateCcw size={14} /> Вернуть в работу
                                </button>
                            )}
                        </div>
                    ) : detail.can_act && (
                        <>
                            {replyTo && (
                                <div className="flex items-center gap-2 rounded-lg bg-slate-100 px-2.5 py-1.5 text-[12px] text-slate-600">
                                    <CornerUpLeft size={12} className="shrink-0 text-slate-400" />
                                    <span className="min-w-0 flex-1 truncate">
                                        Ответ для {replyTo.author_name || 'сотрудника'}: {replyTo.body || 'файл'}
                                    </span>
                                    <button type="button" onClick={() => setReplyTo(null)} aria-label="Не отвечать на это сообщение"
                                            className="grid h-5 w-5 place-items-center rounded-md text-slate-400 hover:bg-slate-200">
                                        <X size={12} />
                                    </button>
                                </div>
                            )}
                            <PickedFiles files={files} onRemove={(index) => setFiles(files.filter((_, i) => i !== index))} />
                            {!undelivered && (
                                <div className="flex items-end gap-2">
                                    <input ref={fileRef} type="file" multiple className="hidden" onChange={pickFiles}
                                           accept="image/*,video/*,.pdf,.doc,.docx,.xls,.xlsx,.txt,.zip" />
                                    <button type="button" onClick={() => fileRef.current?.click()} aria-label="Приложить файл"
                                            className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-slate-100 text-slate-500 hover:bg-slate-200">
                                        <Paperclip size={16} />
                                    </button>
                                    <GrowingTextarea value={text} onChange={setText} placeholder={placeholder}
                                                     className={`${iosInput} min-h-[40px] flex-1`}
                                                     onKeyDown={(event) => {
                                                         if (event.key === 'Enter' && (event.ctrlKey || event.metaKey)) send();
                                                     }} />
                                    <button type="button" onClick={send} aria-label="Отправить"
                                            disabled={Boolean(busy) || (!text.trim() && !files.length)}
                                            className="grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-blue-600 text-white transition hover:bg-blue-700 active:scale-[0.97] disabled:opacity-40">
                                        {busy === 'send' ? <Loader2 size={16} className="animate-spin" /> : <Send size={16} />}
                                    </button>
                                </div>
                            )}
                        </>
                    ))}
                </div>
            )}
        </div>
    );
}

const BackRow = ({ onBack }) => (
    <div className="shrink-0 border-b border-slate-200/70 px-3 py-2">
        <button type="button" onClick={onBack}
                className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1 text-[13px] font-medium text-slate-600 hover:bg-slate-100">
            <ArrowLeft size={15} /> К списку
        </button>
    </div>
);

/* Список запросов оператора в окне телефона: свои запросы со стадией доски, по нажатию —
   переписка. Сам запрос по доске оператор не двигает — это делают те, кто её ведёт. */
export default function RequestsPanel({
    api, toast, limits = null, userId = null, stages = [], categories = [],
    focusRequestId = null, onFocusHandled = null, reloadKey = 0, onUnread = null,
}) {
    const [filter, setFilter] = useState('active');
    const [query, setQuery] = useState('');
    const [search, setSearch] = useState('');
    const [list, setList] = useState(null);
    const [hasMore, setHasMore] = useState(false);
    const [failed, setFailed] = useState('');
    const [openId, setOpenId] = useState(null);
    const [loadingMore, setLoadingMore] = useState(false);
    const unreadRef = useRef(onUnread);
    unreadRef.current = onUnread;

    // Поиск — с паузой: запрос на каждую букву ни к чему.
    useEffect(() => {
        const timer = setTimeout(() => setSearch(query.trim()), 350);
        return () => clearTimeout(timer);
    }, [query]);

    const params = useMemo(() => ({ status: filter || undefined, q: search || undefined }), [filter, search]);

    const load = useCallback(async (quiet = false) => {
        try {
            const { data } = await api.requests(params);
            setList(data.items);
            setHasMore(Boolean(data.has_more));
            setFailed('');
            unreadRef.current?.(data.unread_requests || 0);
        } catch (error) {
            if (!quiet) setFailed(errorText(error, 'Запросы не загрузились'));
        }
    }, [api, params]);

    useEffect(() => { setList(null); load(); }, [load]);
    useEffect(() => {
        const tick = () => { if (document.visibilityState !== 'hidden') load(true); };
        const timer = setInterval(tick, LIST_POLL_MS);
        document.addEventListener('visibilitychange', tick);
        return () => {
            clearInterval(timer);
            document.removeEventListener('visibilitychange', tick);
        };
    }, [load]);
    useEffect(() => { if (reloadKey) load(true); }, [reloadKey, load]);

    // Ссылка из колокола или истории: открыть названный запрос.
    useEffect(() => {
        if (!focusRequestId) return;
        setOpenId(Number(focusRequestId));
        onFocusHandled?.();
    }, [focusRequestId, onFocusHandled]);

    const more = async () => {
        const last = list?.[list.length - 1];
        if (!last || loadingMore) return;
        setLoadingMore(true);
        try {
            const { data } = await api.requests({ ...params, before_at: last.last_message_at, before_id: last.id });
            setList([...list, ...data.items]);
            setHasMore(Boolean(data.has_more));
        } catch (error) {
            toast(errorText(error), 'error');
        } finally {
            setLoadingMore(false);
        }
    };

    const onChanged = useCallback(() => { load(true); }, [load]);

    if (openId) {
        return (
            <div className="h-full min-h-0">
                <Thread key={openId} api={api} requestId={openId} variant="phone" onBack={() => setOpenId(null)}
                        onChanged={onChanged} toast={toast} limits={limits} reloadKey={reloadKey}
                        userId={userId} stages={stages} categories={categories} />
            </div>
        );
    }

    return (
        <div className="flex h-full min-h-0 flex-col">
            <div className="shrink-0 space-y-2 px-3 pb-2 pt-3">
                <IosSegmented value={filter} options={REQUEST_FILTERS} onChange={setFilter} ariaLabel="Какие запросы показать" />
                <label className="relative block">
                    <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" aria-hidden="true" />
                    <input value={query} onChange={(event) => setQuery(event.target.value)}
                           placeholder="Номер запроса, телефон, ID, текст" className={`${iosInput} py-2 pl-8`} />
                </label>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-3">
                {failed && !list && (
                    <EmptyState title={failed}>
                        <button type="button" onClick={() => load()} className={`${iosBtnSecondary} mt-4`}>Повторить</button>
                    </EmptyState>
                )}
                {!failed && !list && <Spinner />}
                {list && !list.length && (
                    <EmptyState icon={Inbox} title={search ? 'Ничего не нашлось' : 'Запросов нет'}
                                text={search ? '' : 'Запрос в другой отдел создаётся из карточки звонка.'} />
                )}
                {list?.map((item) => {
                    const fresh = isFreshFor(item, userId);
                    return (
                        <button key={item.id} type="button" onClick={() => setOpenId(item.id)}
                                className="mb-1 block w-full rounded-xl px-3 py-2.5 text-left transition hover:bg-slate-100/80 active:scale-[0.995]">
                            <div className="flex items-center gap-2">
                                {fresh && <span className="h-2 w-2 shrink-0 rounded-full bg-blue-600" aria-label="Есть новое" />}
                                <span className={`min-w-0 flex-1 truncate text-[13.5px] ${fresh ? 'font-semibold text-slate-900' : 'font-medium text-slate-800'}`}>
                                    {requestTitle(item)}
                                </span>
                                <span className="shrink-0 text-[11.5px] tabular-nums text-slate-400">{fmtWhen(item.last_message_at)}</span>
                            </div>
                            <div className="mt-0.5 truncate text-[12.5px] text-slate-600">{item.type_title || item.topic_title || item.body}</div>
                            <div className="mt-1 flex items-center gap-2">
                                <span className="min-w-0 flex-1 truncate text-[11.5px] text-slate-400">
                                    {/* Видны все запросы отдела (владелец, 17.12.2026) — чужой подписан автором. */}
                                    {[item.account ? `${item.account.kind_label} · ${item.account.full_name || `ID ${item.account.tez_id}`}` : item.phone_text,
                                        Number(item.created_by) !== Number(userId) ? item.created_by_name : '',
                                        item.assignee_name].filter(Boolean).join(' · ')}
                                </span>
                                {item.overdue && <span className="shrink-0 text-[11px] font-medium text-rose-600">Просрочен</span>}
                                <RequestBadge request={item} />
                            </div>
                        </button>
                    );
                })}
                {hasMore && (
                    <button type="button" onClick={more} disabled={loadingMore} className={`${iosBtnSecondary} mx-auto mt-2 flex`}>
                        {loadingMore ? 'Загружаем…' : 'Показать ещё'}
                    </button>
                )}
            </div>
        </div>
    );
}
