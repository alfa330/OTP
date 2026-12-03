import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { Ban, Check, ChevronLeft, ChevronRight, Circle, ExternalLink, Loader2, Minus, Pencil, Plus, RotateCcw, Trash2, UserRoundCog, X } from 'lucide-react';
import { iosBtnGhost, iosBtnPrimary, iosBtnSecondary, iosCard, iosInput, IosMenu, IosModal } from '../ui/ios';
import IosDatePicker from '../ui/DatePicker';
import useIsMobileShell from '../common/useIsMobileShell';
import PaymentStageForm, { DocsUploadTask } from './PaymentStageForm';
import {
    ACCOUNTING_CATEGORY_LABELS, ASSET_STATUS_META, CARD_FOLDS, CARD_RECIPIENT_LABELS, CLOSING_DOC_KINDS, CONTRACT_THRESHOLD, DOCS_STATUS_META, HINTS,
    MAX_OBSERVERS, OBJECT_TYPE_LABELS, PAYMENT_METHOD_LABELS, REQUEST_KIND_LABELS, REQUEST_SKELETON, approvalSummary, deletedLine,
    contractSummary, describeEvent, amountLabel, dueLabel, fileKindOptions, filesSummary, fmtDate, fmtDateTime, fmtMoney, fmtQty,
    helpdeskPassedText, historySummary, numbered, isClosed, isOverdue, issuedFromStock, itPriceMissing, observersClosedLine, observersSummary, paidLabel,
    paidWord, parseAmount, recordView, requestState, routeSummary, stageDeadlineLabel, stageStatusLabel, stageStep, tonePill,
    projectLine, proofsAsked, similarSummary,
} from './paymentsMeta';
import {
    AmountInput, ApprovalHint, AttachmentList, Bone, CardNumber, DATE_TRIGGER, ErrorBox, Face, Field, FieldHint, FilePicker, Fold,
    FoldGroup, Lifecycle, NoticeBox, PeopleValue, RequisitesBox, ReturnNotice, Row, SectionTitle, StatePill, TonePill,
    UserSelect, WindowSkeleton, ContractTerms, contractValue, errorText, multipart, useIsoLayoutEffect,
} from './paymentsUi';

/*
 * Карточка заявки «Закуп товара/услуги» (ТЗ «Закуп и оплата», п. 2, п. 20).
 *
 * ОКНО — ИЗ ТРЁХ ЧАСТЕЙ (просьба владельца 13.10.2026: «открывается сама заявка, далее
 * кнопка чтобы пролистать и далее действия данного человека; карточка сверху остаётся,
 * меняется то, что снизу, — для одной модалки слишком много информации»).
 *
 * 1. Сводка наверху — что, сколько, на каком этапе, срок. Стоит на месте всегда.
 * 2. Под ней — две страницы, которые листаются кнопкой в нижней панели:
 *      «Заявка» — сама заявка по разделам: что закупаем, поставщики, оплата и
 *        согласование, получение и документы; ход по этапам, файлы и история — «по
 *        запросу», тремя свёрнутыми строками внизу. Открывается первой.
 *      «Ваша задача» — действия человека по текущему этапу (формы — в
 *        PaymentStageForm.jsx). Есть только у того, чья задача: пользователю без права
 *        на действие форма не рисуется вовсе — кнопка, которая всегда отвечает
 *        отказом, хуже её отсутствия. Ему страница «Заявка» говорит, у кого заявка.
 *    Обе страницы живут в разметке сразу: при перелистывании одна прячется, и
 *    набранное в форме не теряется. Задачу выполнили — окно возвращается к заявке.
 * 3. Нижняя панель — то, что нужно при любом положении прокрутки: «…» с редкими
 *    действиями (возврат средств, отмена, удаление), «Доработать», «Готово» и кнопка
 *    перехода: «К задаче ›» на странице заявки, «‹ К заявке» — на странице задачи.
 *    Статус задачи меняют не переключателем, а кнопкой следующей ступени на странице
 *    задачи («Взять на рассмотрение», «Взять в проверку», «Счёт проверен»…), как в
 *    «Задачах» (просьба владельца 14.10.2026: «не нужен такой переключатель… сделай
 *    кнопками, и чтобы было постепенно»). Синяя кнопка в панели одна — та, что ведёт
 *    дальше.
 *
 * Файлы живут в одном месте — «Документы», с подписью этапа.
 */

const EVENTS_SHOWN = 6;

/* Чем появляется страница окна: заявка после загрузки проявляется, «Ваша задача» приезжает
   справа, возврат к заявке — слева, как уровни карточки имущества и шаги формы заявки. */
const PAGE_APPEAR = 'motion-safe:animate-fade-in-soft';
const PAGE_FORWARD = 'motion-safe:animate-push-in';
const PAGE_BACK = 'motion-safe:animate-pop-in';
// Сколько длится смена роста окна (WINDOW_RESIZE_MAX_MS) — на это время полоса прокрутки страницы спрятана.
const PAGE_TURN_MS = 340;

/* Страницы листаются под сводкой, в своей прокрутке. Верхняя кромка — мягкая: строки,
   уходящие под сводку, гаснут (маской — ей всё равно, светлая тема или тёмная). */
/* НИЗКИЙ ЭКРАН (телефон на боку, окно в полэкрана — ниже 560 px): закреплённая сводка вместе с
   шапкой и нижней панелью не оставила бы страницам места. Там сводка листается вместе со
   страницей: прокрутку берёт на себя тело окна, а у страниц своей нет. */
const CARD_SCROLL = 'thin-scroll min-h-0 flex-1 overflow-y-auto overflow-x-hidden overscroll-contain px-4 sm:px-5 [@media(max-height:559px)]:flex-none [@media(max-height:559px)]:overflow-visible';
const CARD_PAGES = `${CARD_SCROLL} pb-4 pt-3`;
// Заготовка и отказ загрузки: сводки над ними ещё нет, поля — как у обычного тела окна.
const CARD_PLAIN = `${CARD_SCROLL} py-4`;
const PAGES_FADE_IMAGE = 'linear-gradient(to bottom, transparent 0, #000 12px)';
const PAGES_FADE = { maskImage: PAGES_FADE_IMAGE, WebkitMaskImage: PAGES_FADE_IMAGE };

const shortDateTime = (value) => {
    const text = fmtDateTime(value);
    return text.length > 10 ? `${text.slice(0, 5)} ${text.slice(11)}` : text;
};

const StateDot = ({ state }) => {
    if (state === 'done') {
        return <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-emerald-500 text-white"><Check size={12} strokeWidth={3} /></span>;
    }
    if (state === 'open') {
        return <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-blue-600 text-white ring-4 ring-blue-100"><Circle size={7} fill="currentColor" /></span>;
    }
    if (state === 'waiting') {
        return <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-amber-400 text-white"><Minus size={12} strokeWidth={3} /></span>;
    }
    if (state === 'skipped') {
        return <span className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-slate-100 text-[11px] text-slate-400">—</span>;
    }
    return <span className="h-5 w-5 shrink-0 rounded-full bg-white ring-1 ring-slate-200" />;
};

/* Номер другой заявки — ссылкой: она открывается в этом же окне, шеврон в шапке ведёт назад
   (владелец 16.11.2026, п. 2: «прошлые оплаты кликабельные»). Без обработчика — просто текст. */
export const RequestLink = ({ id, onOpen, children, className = '' }) => (onOpen ? (
    <button type="button" data-open-request={id} onClick={() => onOpen(id)}
        className={`font-medium text-blue-600 underline-offset-2 hover:underline ${className}`}>{children}</button>
) : <span className={className}>{children}</span>);

/* Прошлый закуп того же товара или услуги (п. 1): что, у кого, когда и почём — цена за единицу
   рядом, по ней сравнивают. Нажатие открывает ту заявку. */
const PastPurchase = ({ row, onOpen }) => {
    const priced = parseAmount(row.unit_price) > 0;
    const right = [fmtDate(row.paid_on), priced
        ? `${fmtQty(row.quantity)}${row.unit ? ` ${row.unit}` : ''} × ${fmtMoney(row.unit_price)}`
        : fmtMoney(row.paid_amount ?? row.amount)].filter(Boolean).join(' · ');
    const body = (
        <>
            <span className="min-w-0 grow basis-0">
                <span className="block truncate text-[13.5px] text-slate-900">№{row.request_id} · {row.item_name || row.expense_name}</span>
                <span className="block truncate text-[12px] text-slate-500">
                    {[row.counterparty_name, row.match === 'subcategory' ? 'та же подкатегория' : null].filter(Boolean).join(' · ')}
                </span>
            </span>
            <span className="shrink-0 text-right text-[12.5px] tabular-nums text-slate-600">{right}</span>
            {onOpen && <ChevronRight size={14} className="shrink-0 text-slate-300" aria-hidden="true" />}
        </>
    );
    return onOpen ? (
        <button type="button" data-open-request={row.request_id} onClick={() => onOpen(row.request_id)}
            className="flex w-full items-center gap-3 rounded-lg px-2.5 py-2 text-left transition hover:bg-slate-50">{body}</button>
    ) : <div className="flex items-center gap-3 px-2.5 py-2">{body}</div>;
};

/* onOpenRequest — открыть другую заявку в этом же окне (прошлый закуп, прошлая оплата, дубль счёта;
   владелец 16.11.2026, пп. 1, 2); backTo — номер заявки, с которой сюда пришли: шеврон в шапке
   возвращает к ней (onBackTo). */
const PaymentRequestCard = ({
    open, onClose, requestId, apiBaseUrl, headers, dictionaries, users, me, meta, onChanged, onEdit, showToast,
    onOpenRequest = null, backTo = null, onBackTo = null,
}) => {
    const [data, setData] = useState(null);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState('');
    const [busy, setBusy] = useState(false);
    const [comment, setComment] = useState('');
    const [extraFiles, setExtraFiles] = useState([]);
    const [mode, setMode] = useState(null);       // 'cancel' | 'refund' | 'delete' | 'reassign:<kind>'
    const [reassignTo, setReassignTo] = useState(null);
    const [refund, setRefund] = useState({ refund_on: '', refund_amount: 0 });
    // Кого добавить наблюдателями — выбранные в списке, ещё не добавленные (номера строками).
    const [observerPick, setObserverPick] = useState([]);
    // Добавление наблюдателей идёт — крутится его кнопка, а не любая занятость окна.
    const [addingObservers, setAddingObservers] = useState(false);
    // Отказ «добавить / снять» — в самом разделе, а не плашкой над заявкой.
    const [observerError, setObserverError] = useState('');
    const [showAllEvents, setShowAllEvents] = useState(false);
    // Какие разделы «по запросу» человек раскрыл или свернул сам: { route, observers, files, history }.
    const [folds, setFolds] = useState({});
    // Какая страница под сводкой: 'request' — сама заявка, 'task' — задача человека.
    const [page, setPage] = useState('request');
    const [pageMotion, setPageMotion] = useState(PAGE_APPEAR);
    const [turning, setTurning] = useState(false);
    // Место в нижней панели для «Не хватает: N ⌃ ⌄» формы этапа (PaymentStageForm рисует их туда порталом).
    const [issueSlot, setIssueSlot] = useState(null);
    const pageScrollRef = useRef(null);
    const requestScroll = useRef(0);
    const modePanelRef = useRef(null);
    const errorRef = useRef(null);
    const phone = useIsMobileShell();

    const toastRef = useRef(showToast);
    useEffect(() => { toastRef.current = showToast; }, [showToast]);

    const base = `${apiBaseUrl}/api/payments/requests/${requestId}`;

    // `keepError` — перечитать заявку, не стирая отказ: после «этап уже выполнил
    // другой» человек должен увидеть и причину, и заявку как она есть сейчас.
    // Билет отсекает ответ по прежней заявке, если за это время открыли другую.
    const ticketRef = useRef(0);
    const load = useCallback(async ({ keepError = false } = {}) => {
        if (!requestId) return;
        const ticket = ticketRef.current + 1;
        ticketRef.current = ticket;
        setLoading(true);
        if (!keepError) setError('');
        try {
            const response = await axios.get(`${apiBaseUrl}/api/payments/requests/${requestId}`, { headers: headers() });
            if (ticketRef.current === ticket) setData(response.data);
        } catch (err) {
            if (ticketRef.current === ticket) setError(errorText(err, 'Не удалось загрузить заявку'));
        } finally {
            if (ticketRef.current === ticket) setLoading(false);
        }
    }, [apiBaseUrl, headers, requestId]);

    useEffect(() => {
        /* Закрыли — окно пустеет целиком: ни заявки, ни отказа, ни идущей
           загрузки. Иначе следующее открытие начиналось бы с них: ответ, опоздавший
           к закрытому окну, показывал прежнюю заявку первым кадром следующей. */
        if (!open) {
            ticketRef.current += 1;
            setData(null); setMode(null); setError(''); setLoading(false);
            return;
        }
        // Открыли другую заявку поверх прежней (щелчок по колоколу) — прежнюю не показываем.
        setData((prev) => (prev?.request?.id === requestId ? prev : null));
        setExtraFiles([]);
        setObserverPick([]);
        setObserverError('');
        setMode(null);
        setShowAllEvents(false);
        // Каждая заявка открывается коротко: раскрытое в прошлой — её дело.
        setFolds({});
        // И с самой заявки, а не с задачи: сначала читают, потом действуют.
        setPage('request');
        setPageMotion(PAGE_APPEAR);
        requestScroll.current = 0;
        load();
    }, [open, load, requestId]);

    // У каждой панели (отмена, возврат, смена исполнителя) свой текст: набранное
    // в одной не должно всплывать причиной в другой.
    useEffect(() => { setComment(''); }, [mode, open]);

    /* Отказ сервера показан над задачей, а человек в этот момент у кнопки
       ниже — подкручиваем к тексту ошибки, иначе нажатие выглядит как «ничего
       не произошло». */
    useEffect(() => {
        if (error && data) errorRef.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }, [error, data]);

    /* Панель редкого действия открывается из меню в подвале — подкручиваем к ней. */
    useEffect(() => {
        if (mode && !mode.startsWith('reassign')) modePanelRef.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }, [mode]);

    const request = data?.request;
    const subtasks = useMemo(() => data?.subtasks || [], [data]);
    const permissions = data?.permissions || {};
    // Заявка в архиве «Удалённые» (п. 18) не в работе, какой бы статус у неё ни стоял.
    const active = request?.status === 'active' && !request?.deleted;
    /* Заявку закрыли раньше закрывающих документов (владелец 16.11.2026, п. 6): она закрыта, а этап
       документов открыт — по нему бухгалтерия ещё работает, а инициатор досылает документы. */
    const tail = Boolean(request?.docs_tail) && !request?.deleted;
    const current = useMemo(() => ((active || tail) ? subtasks.find((item) => item.state === 'open') : null),
        [subtasks, active, tail]);
    const state = requestState(request);
    // Срок открытого этапа «чек» или «закрывающие документы» (п. 17) — с сервера; у закрытой раньше документов — тоже.
    const stageDue = (active || tail) ? (data?.stage_deadline || null) : null;
    /* Договор (10.11.2026): порог — с сервера. Пока счёт не оплачен, а сумма больше порога, пустое
       поле видно предупреждением: без договора или «Без договора» заявка вернётся инициатору. */
    const contractThreshold = data?.contract_check?.threshold || CONTRACT_THRESHOLD;
    const contractPending = Boolean(active && request?.payment_method === 'invoice' && !request?.paid_on
        && contractSummary(request, contractThreshold).over);
    const titleOf = useCallback((kind) => (meta?.subtasks || []).find((item) => item.kind === kind)?.title || '', [meta]);

    const apply = useCallback((response) => {
        const next = response?.data;
        if (next?.request) {
            setData(next);
            onChanged?.(next.request);
        }
        if (next?.warnings?.length) toastRef.current?.(next.warnings.join('. '), 'info');
    }, [onChanged]);

    const run = useCallback(async (fn, successText) => {
        setBusy(true);
        setError('');
        try {
            const response = await fn();
            apply(response);
            // Текст может зависеть от ответа: куда ушла заявка, решил сервер.
            const text = typeof successText === 'function' ? successText(response?.data || {}) : successText;
            if (text) toastRef.current?.(text, 'success');
            setMode(null);
            setComment('');
            setExtraFiles([]);
            return true;
        } catch (err) {
            const payload = err?.response?.data;
            if (payload?.request) { setData(payload); onChanged?.(payload.request); }
            setError(errorText(err, 'Действие не выполнено'));
            // Заявку успел изменить кто-то другой — показываем её как есть сейчас, вместе с отказом.
            if (err?.response?.status === 409) load({ keepError: true });
            return false;
        } finally {
            setBusy(false);
        }
    }, [apply, onChanged, load]);

    const DONE_TEXT = {
        approve: 'Согласовано', return: 'Заявка возвращена на доработку', reject: 'Заявка отклонена',
        request_info: 'Запрос отправлен инициатору', pay: 'Оплата записана', top_up: 'Пополнение записано',
        provide: 'Чек отправлен', confirm: 'Получение подтверждено', register: 'Имущество поставлено на учёт',
        docs_original: 'Отмечено: оригинал получен', docs_close: 'Документы закрыты', set_entity: 'Согласовано — юр. лицо выбрано',
        // После Helpdesk IT заявка идёт в бухгалтерию (юр. лицо), а не сразу на утверждение (разбор 02.12.2026).
        it_offers: (body) => helpdeskPassedText(body.next), it_stock: 'Выдано из наличия — заявка закрыта',
        docs_due: 'Срок документов изменён', docs_defer: 'Заявка закрыта — документы ждём до срока',
    };

    const act = ({ action, fields, files }) => run(() => axios.post(
        `${base}/act`, multipart({ kind: current.kind, action, ...fields }, files), { headers: headers() },
    ), DONE_TEXT[action]);

    const move = (status) => run(() => axios.post(
        `${base}/move`, { kind: current.kind, status }, { headers: headers() },
    ));

    const reply = ({ comment: text, files }) => run(() => axios.post(
        `${base}/submit`, multipart({ comment: text }, files), { headers: headers() },
    ), 'Заявка отправлена');

    const attach = (files) => run(() => axios.post(
        `${base}/attachments`, multipart({}, files), { headers: headers() },
    ), 'Файлы добавлены');

    // Задача инициатора — закрывающие документы (16.11.2026, п. 6): те же файлы заявки, но о сделанном словами задачи.
    const sendDocs = (files) => run(() => axios.post(
        `${base}/attachments`, multipart({}, files), { headers: headers() },
    ), 'Документы отправлены в бухгалтерию');

    const cancel = () => run(() => axios.post(`${base}/cancel`, { comment }, { headers: headers() }), 'Заявка отменена');

    const reassign = (kind, userId) => run(() => axios.post(
        `${base}/assignee`, { kind, user_id: userId, reason: comment }, { headers: headers() },
    ), 'Исполнитель изменён');

    const saveRefund = () => run(() => axios.post(
        `${base}/refund`, { ...refund, comment }, { headers: headers() },
    ), refund.refund_amount > 0 ? 'Возврат отмечен' : 'Возврат снят');

    const removeAttachment = (attachment) => run(() => axios.delete(
        `${base}/attachments/${attachment.id}`, { headers: headers() },
    ), 'Файл снят');

    /* Добавить и снять наблюдателей. Отказ (предел, уволенный) показывается в самом разделе:
       общая плашка стоит над заявкой, окно уводило к ней, и раздел пропадал из виду, а под
       ним та же фраза о пределе стояла второй раз (разбор 15.10.2026). */
    const changeObservers = async (fn, successText) => {
        setBusy(true);
        setObserverError('');
        try {
            apply(await fn());
            toastRef.current?.(successText, 'success');
            return true;
        } catch (err) {
            setObserverError(errorText(err, 'Не удалось изменить наблюдателей'));
            // Список успел измениться у другого — показываем его как есть сейчас.
            if (err?.response?.status === 409) load({ keepError: true });
            return false;
        } finally {
            setBusy(false);
        }
    };

    const addObservers = async () => {
        const ids = observerPick.map(Number).filter(Boolean);
        if (!ids.length) return;
        setAddingObservers(true);
        await changeObservers(() => axios.post(`${base}/observers`, { user_ids: ids }, { headers: headers() }),
            ids.length > 1 ? 'Наблюдатели добавлены' : 'Наблюдатель добавлен');
        setAddingObservers(false);
        // И после отказа: выбранный тогда человек не должен ждать в списке следующего «Добавить».
        setObserverPick([]);
    };

    const removeObserver = (person) => changeObservers(() => axios.delete(
        `${base}/observers/${person.user_id}`, { headers: headers() },
    ), 'Наблюдатель снят');

    /* Удалить — убрать в архив «Удалённые» (п. 18): история, файлы и имущество остаются,
       причину (если написали) видно в архиве и в истории заявки. */
    const remove = async () => {
        const ok = await run(() => axios.delete(base, { data: { comment }, headers: headers() }), 'Заявка удалена');
        if (ok) { onChanged?.({ id: requestId, deleted: true }); onClose?.(); }
    };

    const loadCard = useCallback(async () => {
        const response = await axios.get(`${apiBaseUrl}/api/payments/requests/${requestId}/card`, { headers: headers() });
        return response.data;
    }, [apiBaseUrl, headers, requestId]);

    const subtaskByKind = useMemo(() => Object.fromEntries(subtasks.map((item) => [item.kind, item])), [subtasks]);
    // Компанию инициатор не знал — её укажет бухгалтерия (этап ещё впереди или идёт сейчас).
    const entityPending = ['pending', 'open'].includes(subtaskByKind.entity_clarify?.state);
    // Пока компании нет, согласующий не выбран: матрица (п. 6) решит по компании. Если этап
    // утверждения администратор передал вручную после отправки — назван он, его и показываем
    // (сервер при уточнении компании такой выбор сохраняет: flow._reassigned_since_sent).
    const approvalReassigned = useMemo(() => (data?.events || []).reduce((manual, event) => {
        if (event.kind === 'submitted') return false;
        return manual || (event.kind === 'reassigned' && event.payload?.kind === 'approval');
    }, false), [data]);
    /* IT-закуп (владелец 04.11.2026): до Helpdesk IT нет ни поставщика, ни настоящей суммы — согласующего
       матрица выберет уже по ним. Проверку прошли — что она решила (поставщики или выдача из наличия). */
    const itStep = subtaskByKind.it_review || null;
    const itPending = ['pending', 'open', 'waiting'].includes(itStep?.state);
    const itRequest = request?.request_kind === 'purchase' && Boolean(request?.it_purchase || request?.category_helpdesk);
    const approverPending = (entityPending || itPending) && !approvalReassigned;
    const approverPendingText = itPending ? 'после Helpdesk IT' : 'после бухгалтерии';
    const canRemoveAttachment = (attachment) => {
        if (permissions.can_delete) return true;
        const stage = attachment.subtask_kind ? subtaskByKind[attachment.subtask_kind] : null;
        const stageOpen = !attachment.subtask_kind || ['open', 'waiting'].includes(stage?.state);
        // Заявку закрыли раньше документов (16.11.2026): свой закрывающий документ в ней снимают, как в идущей.
        const alive = active || (tail && CLOSING_DOC_KINDS.includes(attachment.kind));
        return attachment.uploaded_by === me?.id && alive && stageOpen;
    };

    const offerFiles = useMemo(() => {
        const map = {};
        (data?.attachments || []).forEach((item) => { if (item.offer_id) (map[item.offer_id] ||= []).push(item); });
        return map;
    }, [data]);

    const menuItems = request ? [
        permissions.can_refund && {
            key: 'refund', label: request.refund_amount > 0 ? 'Изменить возврат' : 'Отметить возврат', icon: RotateCcw,
            onSelect: () => { setRefund({ refund_on: request.refund_on ? String(request.refund_on).slice(0, 10) : '', refund_amount: request.refund_amount || 0 }); setMode('refund'); },
        },
        permissions.can_cancel && { key: 'cancel', label: 'Отменить заявку', icon: Ban, onSelect: () => setMode('cancel') },
        permissions.can_delete && { key: 'delete', label: 'Удалить', icon: Trash2, danger: true, separatorBefore: Boolean(permissions.can_refund || permissions.can_cancel), onSelect: () => setMode('delete') },
    ] : [];

    /* Есть ли у человека задача по этой заявке — от этого зависит, из одной страницы окно
       или из двух. Задача — этап, который он вправе выполнить, либо у инициатора — закрывающие
       документы (16.11.2026, п. 6): этап у бухгалтерии, а приложить их может и он. */
    const stageTask = Boolean(current && permissions.can_act);
    const docsTask = Boolean(permissions.can_upload_docs) && !stageTask;
    const hasTask = stageTask || docsTask;
    const onTask = hasTask && page === 'task';

    /* Смену страницы сопровождает смена роста окна (sizeKey): пока рамка едет, страница
       короче своего содержимого, и без этого мелькала бы полоса прокрутки. */
    const turnTimer = useRef(0);
    const turn = (next, motion) => {
        setPageMotion(motion);
        setPage(next);
        setTurning(true);
        clearTimeout(turnTimer.current);
        turnTimer.current = setTimeout(() => setTurning(false), PAGE_TURN_MS);
    };
    useEffect(() => () => clearTimeout(turnTimer.current), []);
    /* Что сейчас прокручивает страницы: их собственная область, а на низком экране — тело окна. */
    const pageScroller = () => {
        const node = pageScrollRef.current;
        const body = node?.parentElement;
        if (!body) return null;
        // Спрашиваем тело окна, а не страницы: у страниц на время смены роста прокрутка выключена.
        return /(auto|scroll)/.test(getComputedStyle(body).overflowY) ? body : node;
    };
    const goTask = () => {
        requestScroll.current = pageScroller()?.scrollTop || 0;
        turn('task', PAGE_FORWARD);
    };
    const goRequest = () => turn('request', PAGE_BACK);

    /* Задачу выполнили (этап сменился) или она ушла к другому — окно возвращается к заявке, к
       её началу: там итог — новый этап в сводке и у кого заявка теперь. */
    const taskKind = stageTask ? current.kind : (docsTask ? 'docs_upload' : null);
    const seenTask = useRef(taskKind);
    useEffect(() => {
        if (seenTask.current === taskKind) return;
        seenTask.current = taskKind;
        if (page !== 'task') return;
        requestScroll.current = 0;
        turn('request', PAGE_BACK);
    // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [taskKind]);

    /* Страница задачи открывается с начала; заявка — с того места, где её читали. */
    useIsoLayoutEffect(() => {
        const node = pageScroller();
        if (node) node.scrollTop = onTask ? 0 : requestScroll.current;
    }, [onTask]);

    /* Статус своей задачи исполнитель двигает кнопкой следующей ступени (STAGE_STEPS):
       она стоит в нижней панели страницы задачи. Ступеней дальше нет — дальше ведёт
       итоговое действие самой формы этапа. */
    const step = stageTask ? stageStep(current.kind, current.status) : null;
    const stepLabel = stageTask ? stageStatusLabel(meta, current.kind, current.status) : '';

    /* Подвал стоит с первого кадра, одной кнопкой «Готово»: появляясь вместе с
       заявкой, он добавлял окну высоты уже после открытия. Остальное встаёт в тот же
       ряд, когда она загрузилась: слева — «…», справа — «Доработать», «Готово» и переход
       между страницами. Как в помощниках macOS: «назад» стоит левее, а синяя кнопка —
       одна, крайняя справа, и это та, что ведёт дальше: «К задаче ›» на странице заявки,
       кнопка следующей ступени — на странице задачи. На последней ступени дальше ведёт
       итоговое действие самой формы, и синей в панели нет. На телефоне кнопка ступени —
       своей строкой во всю ширину над остальными. */
    const footer = (
        <>
            {request && (
                <div className="mr-auto">
                    <IosMenu items={menuItems} label="Ещё действия" align="left" disabled={busy} />
                </div>
            )}
            {request && permissions.can_edit && !onTask && (
                <button type="button" className={iosBtnSecondary} disabled={busy} onClick={() => onEdit?.(data)}>
                    <Pencil size={14} /> Доработать
                </button>
            )}
            {/* Форма этапа ставит сюда стрелки «Не хватает», когда незаполненных полей несколько:
                кнопка этапа — внизу формы, а человек после нажатия уже у первого пустого поля. */}
            {onTask && <div ref={setIssueSlot} data-issue-slot className="contents" />}
            {onTask && (
                <button type="button" data-card-turn="request" className={iosBtnSecondary} onClick={goRequest}>
                    <ChevronLeft size={15} className="-ml-1" /> К заявке
                </button>
            )}
            <button type="button" className={hasTask ? iosBtnSecondary : iosBtnPrimary} onClick={onClose}>Готово</button>
            {onTask && step && (
                <button
                    type="button"
                    data-card-step={step.to}
                    className={`${iosBtnPrimary} max-sm:order-first max-sm:w-full`}
                    disabled={busy}
                    onClick={() => move(step.to)}
                >
                    {busy && <Loader2 size={14} className="animate-spin" />} {step.label}
                </button>
            )}
            {hasTask && !onTask && (
                <button type="button" data-card-turn="task" className={iosBtnPrimary} onClick={goTask}>
                    К задаче <ChevronRight size={15} className="-mr-1" />
                </button>
            )}
        </>
    );
    const view = recordView({ data, error, loading });
    const shownId = request?.id ?? requestId;

    /* Инициатора просят приложить закрывающие документы — «Документы» раскрыты сами: там видно,
       что уже приложено. Приложить — его задача «Приложить закрывающие документы» (DocsUploadTask). */
    const docsWanted = Boolean(active && !permissions.can_act && request?.initiator_id === me?.id
        && current?.kind === 'closing_docs' && request?.closing_docs_status === 'none');
    const foldOpen = (key) => folds[key] ?? (key === 'files' && docsWanted);
    const toggleFold = (key) => setFolds((prev) => ({ ...prev, [key]: !(prev[key] ?? (key === 'files' && docsWanted)) }));

    const events = (data?.events || []).slice().reverse();
    const shownEvents = showAllEvents ? events : events.slice(0, EVENTS_SHOWN);
    const approval = approvalSummary(request?.route_basis);
    const docsMeta = DOCS_STATUS_META[request?.closing_docs_status] || DOCS_STATUS_META.none;
    const closingStarted = Boolean(request && (request.received_on || subtaskByKind.closing_docs?.state === 'open'
        || subtaskByKind.closing_docs?.state === 'done'));
    const waiting = subtasks.find((item) => item.state === 'waiting') || null;
    const overdue = isOverdue(request);
    /* Наблюдатели: раздел виден, когда они есть или их можно добавить (инициатор и
       администратор, пока заявка в работе). В выборе нет самого инициатора и уже
       добавленных; предел — общий с сервером (meta.max_observers). */
    const observers = data?.observers || [];
    const photos = data?.photos || {};
    const maxObservers = Number(meta?.max_observers) || MAX_OBSERVERS;
    const canManageObservers = Boolean(permissions.can_manage_observers);
    const observerExclude = useMemo(() => [request?.initiator_id, ...(data?.observers || []).map((person) => person.user_id)]
        .filter((id) => id !== null && id !== undefined), [request?.initiator_id, data]);
    // Кому раздел не открыт — одной строкой под списком и только тому, кто управляет наблюдателями:
    // остальным исправить нечего, а на пилоте (раздел открыт поимённо) строка стояла бы почти у каждого.
    const observersClosed = observers.filter((person) => person.section_open === false && !person.fired)
        .map((person) => person.name);

    /* Строка этапа в «Ходе заявки». */
    const renderSubtask = (item, isLast) => {
        const reassignOpen = mode === `reassign:${item.kind}`;
        const who = item.assignee_name || item.role_label;
        // Заявка в архиве «Удалённые» (п. 18): этап, на котором её убрали, — не текущий, а точка остановки.
        const stopped = Boolean(request?.deleted) && ['open', 'waiting'].includes(item.state);
        const shownState = stopped ? 'pending' : item.state;
        let right = '';
        if (stopped) right = 'удалена на этом этапе';
        else if (item.state === 'done' && item.done_at) right = `${item.done_by_name || ''} · ${shortDateTime(item.done_at)}`;
        else if (item.state !== 'skipped') right = item.kind === 'approval' && approverPending ? approverPendingText : who;
        // Этапы бухгалтерии и финансового отдела выполняет подразделение целиком
        // (пп. 2 и 9 ТЗ) — сотрудника им не назначают.
        const canReassign = permissions.can_reassign && item.kind !== 'initiation'
            && !['accounting', 'finance'].includes(item.role_code) && ['pending', 'open', 'waiting'].includes(item.state);
        return (
            <li key={item.kind} className="group relative flex gap-3">
                <div className="flex w-5 shrink-0 flex-col items-center pt-px">
                    <StateDot state={shownState} />
                    {!isLast && <div className={`mt-1 w-px flex-1 ${item.state === 'done' ? 'bg-emerald-200' : 'bg-slate-200'}`} />}
                </div>
                <div className={`min-w-0 flex-1 ${isLast ? '' : 'pb-3'}`}>
                    <div className="flex items-baseline justify-between gap-3">
                        <div className={`min-w-0 text-[13.5px] ${shownState === 'open' ? 'font-semibold text-slate-900' : (item.state === 'done' ? 'text-slate-800' : 'text-slate-500')}`}>
                            {item.title}
                        </div>
                        <div className="flex max-w-[58%] shrink-0 items-baseline gap-1.5">
                            {canReassign && (
                                <button
                                    type="button"
                                    aria-label="Сменить исполнителя"
                                    title="Сменить исполнителя"
                                    // На телефоне наведения нет — значок виден всегда; на компьютере проявляется у строки под курсором.
                                    className={`self-center rounded-full p-0.5 text-blue-600 transition hover:bg-blue-50 ${reassignOpen ? '' : 'md:opacity-0 md:group-hover:opacity-100 md:focus:opacity-100'}`}
                                    onClick={() => { setMode(reassignOpen ? null : `reassign:${item.kind}`); setReassignTo(item.assignee_id ?? null); }}
                                >
                                    <UserRoundCog size={13} />
                                </button>
                            )}
                            {right && <div className="truncate text-right text-[12px] tabular-nums text-slate-500">{right}</div>}
                        </div>
                    </div>
                    {item.state === 'skipped' && <div className="text-[12.5px] text-slate-400">{item.comment || 'Этап не требуется'}</div>}
                    {item.state === 'waiting' && !stopped && (
                        <div className="text-[12.5px] text-amber-700">
                            Ждёт инициатора: {item.clarify_label || 'требуется уточнение'}{item.clarify_comment ? ` — ${item.clarify_comment}` : ''}
                        </div>
                    )}
                    {item.state === 'done' && item.comment && item.kind !== 'initiation' && (
                        <div className="whitespace-pre-line text-[12.5px] text-slate-600">{item.comment}</div>
                    )}
                    {reassignOpen && (
                        <div className="mt-2 space-y-2 rounded-xl bg-slate-50 p-3 motion-safe:animate-reveal">
                            <UserSelect compact users={users} value={reassignTo} onChange={setReassignTo} placeholder="Кому передать этап" />
                            <input className={`${iosInput} bg-white !py-2 !text-[13px]`} value={comment} onChange={(event) => setComment(event.target.value)} placeholder="Причина (необязательно)" maxLength={4000} />
                            <div className="flex flex-wrap gap-2">
                                <button type="button" className={iosBtnPrimary} disabled={busy || !reassignTo} onClick={() => reassign(item.kind, reassignTo)}>Передать</button>
                                {item.role_code !== 'manager' && item.assignee_id && (
                                    <button type="button" className={iosBtnSecondary} disabled={busy} onClick={() => reassign(item.kind, null)}>Вернуть: «{item.role_label}»</button>
                                )}
                                <button type="button" className={iosBtnGhost} onClick={() => setMode(null)}>Отмена</button>
                            </div>
                        </div>
                    )}
                </div>
            </li>
        );
    };

    return (
        <IosModal
            open={open}
            onClose={onClose}
            // На странице задачи шеврон в шапке ведёт обратно к заявке, а не закрывает окно.
            onBack={onTask ? goRequest : (backTo && onBackTo ? onBackTo : null)}
            /* Номер известен до ответа сервера, строка под ним — нет: её место
               держит полоса, иначе шапка подрастала бы вместе с заявкой. */
            title={shownId ? `Заявка №${shownId}` : 'Заявка'}
            subtitle={request
                ? `${REQUEST_KIND_LABELS[request.request_kind] || 'Закуп'} · ${fmtDateTime(request.created_at)} · ${request.initiator_name || ''}`
                : (view === 'loading' ? <Bone inline className="h-2 w-56" /> : '')}
            maxWidth="max-w-3xl"
            footer={footer}
            /* Тело окна — не одна прокрутка, а столбик: сводка стоит, страницы под ней листаются
               в своей (CARD_PAGES). */
            bodyClassName="thin-scroll flex min-h-0 flex-1 flex-col overflow-hidden [@media(max-height:559px)]:overflow-y-auto"
            /* Рамка доезжает до нового роста, когда окно сменило содержимое разом: заготовка →
               заявка, страница заявки ↔ страница задачи. Раскрытие разделов в ключ не входит:
               раздел растёт сам, по кадрам (Fold в paymentsUi.jsx), и рамка идёт за ним —
               второе движение ей не нужно. */
            sizeKey={`${view}:${onTask ? 'task' : 'request'}`}
        >
            {view === 'loading' && (
                <div className={CARD_PLAIN}>
                    <WindowSkeleton label="Загружаем заявку" summary wide sections={REQUEST_SKELETON} folds={CARD_FOLDS.length} />
                </div>
            )}
            {view === 'error' && <div className={CARD_PLAIN}><ErrorBox text={error} /></div>}
            {request && (
                <>
                    {/* Сводка заявки стоит на месте, пока под ней листают заявку и свою задачу. */}
                    <div data-card-summary className="shrink-0 px-4 pb-1 pt-4 motion-safe:animate-fade-in-soft sm:px-5">
                        {/* Сводка: что, сколько, на каком этапе. Цвет только у состояний со смыслом. */}
                        <div className={`${iosCard} p-4`}>
                            {/* grow basis-0, а не flex-1: по нему оболочка телефона ставит ряд столбиком. */}
                            <div className="flex flex-wrap items-start justify-between gap-3">
                                <div className="min-w-0 grow basis-0">
                                    <div className="text-[16px] font-semibold leading-snug text-slate-900">{request.expense_name}</div>
                                    <div className="mt-0.5 text-[13px] text-slate-500">
                                        {[request.counterparty_name || (itPending ? 'Поставщиков подберёт Helpdesk IT'
                                            : (issuedFromStock(subtasks) ? 'Выдано из наличия' : 'Поставщик не выбран')),
                                            request.legal_entity_name].filter(Boolean).join(' · ')}
                                    </div>
                                </div>
                                <div className="text-right">
                                    <div className="text-[20px] font-semibold tabular-nums text-slate-900" title={itPriceMissing(request) && itPending ? 'Цены поставит Helpdesk IT' : undefined}>{amountLabel(request)}</div>
                                    {request.refund_amount > 0 && (
                                        <div className="text-[12px] tabular-nums text-slate-500">{fmtMoney(request.amount)} − возврат {fmtMoney(request.refund_amount)}</div>
                                    )}
                                </div>
                            </div>
                            <div className="mt-3">
                                <Lifecycle stages={data.lifecycle} stopped={!active && request.status !== 'done'} oneLine={phone} />
                            </div>
                            {(state !== 'active' || request.due_on || stageDue) && (
                                <div className="mt-2.5 flex flex-wrap items-center gap-2 text-[12.5px]">
                                    <StatePill request={request} />
                                    {request.due_on && !isClosed(request) && (
                                        <span className={`rounded-full px-2 py-0.5 ${overdue ? tonePill('overdue').fill : 'bg-slate-100 text-slate-600'}`}>
                                            {/* У оплаченной «к 19.10» повторяло бы дату слева — пишем, когда оплатили. */}
                                            Срок {fmtDate(request.due_on)} · {request.paid_on ? paidLabel(request) : dueLabel(request)}
                                        </span>
                                    )}
                                    {/* П. 17: свой срок у чека и закрывающих документов (решение владельца 09.11.2026). */}
                                    {stageDue && (
                                        <span data-stage-deadline className={`rounded-full px-2 py-0.5 ${stageDue.days_left < 0 ? tonePill('overdue').fill : 'bg-slate-100 text-slate-600'}`}>
                                            {stageDeadlineLabel(stageDue)}
                                        </span>
                                    )}
                                </div>
                            )}
                            {['rejected', 'cancelled'].includes(request.status) && request.rejected_reason && (
                                <div className="mt-3 text-[13px] text-slate-700">
                                    <span className="text-slate-500">{request.status === 'rejected' ? 'Причина отклонения:' : 'Почему отменена:'}</span> {request.rejected_reason}
                                </div>
                            )}
                            {request.deleted && (
                                <div className="mt-3 text-[13px] text-slate-700" data-deleted-note>
                                    <span className="text-slate-500">{deletedLine(request)}</span>
                                    {request.deleted_comment ? ` — ${request.deleted_comment}` : ''}
                                </div>
                            )}
                        </div>
                    </div>

                    <div
                        ref={pageScrollRef}
                        data-card-pages={onTask ? 'task' : 'request'}
                        className={`${CARD_PAGES}${turning ? ' !overflow-y-hidden' : ''}`}
                        style={PAGES_FADE}
                    >
                        <div className="space-y-4">
                            {/* Отказ сервера и панели редких действий — над обеими страницами: они о заявке
                                целиком, и человек видит их там, где сейчас стоит. Пустыми не рисуются. */}
                            {data && error && <div ref={errorRef} className="scroll-mt-4"><ErrorBox text={error} /></div>}
                            {mode && !mode.startsWith('reassign') && (
                                <div ref={modePanelRef}>
                                    {mode === 'cancel' && (
                                        <div className="space-y-2 rounded-2xl bg-slate-50 p-3.5 ring-1 ring-slate-200 motion-safe:animate-reveal">
                                            <div className="text-[13px] text-slate-700">Заявка будет закрыта как отменённая. Оплаты по ней не было.</div>
                                            <textarea className={`${iosInput} min-h-[56px] resize-y bg-white`} value={comment} onChange={(event) => setComment(event.target.value)} placeholder="Почему отменяем (необязательно)" maxLength={4000} />
                                            <div className="flex gap-2">
                                                <button type="button" className={iosBtnPrimary} disabled={busy} onClick={cancel}>Отменить заявку</button>
                                                <button type="button" className={iosBtnSecondary} onClick={() => setMode(null)}>Назад</button>
                                            </div>
                                        </div>
                                    )}
                                    {mode === 'delete' && (
                                        <div className="space-y-2 rounded-2xl bg-rose-50 p-3.5 ring-1 ring-rose-200 motion-safe:animate-reveal">
                                            <div className="text-[13px] text-rose-800">Заявка пропадёт с досок, из реестра и задач и уйдёт в «Удалённые»: история, файлы и имущество останутся. Обычно достаточно «Отменить заявку» — она останется в реестре.</div>
                                            <textarea className={`${iosInput} min-h-[56px] resize-y bg-white`} value={comment} onChange={(event) => setComment(event.target.value)} placeholder="Почему удаляем (необязательно)" maxLength={4000} />
                                            <div className="flex gap-2">
                                                <button type="button" className={`${iosBtnPrimary} !bg-rose-600 hover:!bg-rose-700`} disabled={busy} onClick={remove}>Удалить</button>
                                                <button type="button" className={iosBtnSecondary} onClick={() => setMode(null)}>Назад</button>
                                            </div>
                                        </div>
                                    )}
                                    {mode === 'refund' && (
                                        <div className="space-y-3 rounded-2xl bg-slate-50 p-3.5 ring-1 ring-slate-200 motion-safe:animate-reveal">
                                            <div className="text-[13px] text-slate-700">Возврат средств: итоговая сумма расхода пересчитается как сумма − возврат.</div>
                                            <div className="grid gap-3 sm:grid-cols-2">
                                                <Field label="Дата возврата" required optionalMark={false}>
                                                    <IosDatePicker value={refund.refund_on} onChange={(value) => setRefund((prev) => ({ ...prev, refund_on: value || '' }))} allowEmpty placeholder="Дата" triggerClassName={`${DATE_TRIGGER} !bg-white`} ariaLabel="Дата возврата" />
                                                </Field>
                                                <Field label="Сумма возврата" required optionalMark={false} hint="Полная или частичная. Ноль — снять возврат.">
                                                    <AmountInput className="bg-white" value={refund.refund_amount} onChange={(value) => setRefund((prev) => ({ ...prev, refund_amount: value }))} ariaLabel="Сумма возврата" />
                                                </Field>
                                            </div>
                                            <div className="flex gap-2">
                                                <button type="button" className={iosBtnPrimary} disabled={busy || (refund.refund_amount > 0 && !refund.refund_on)} onClick={saveRefund}>Сохранить</button>
                                                <button type="button" className={iosBtnSecondary} onClick={() => setMode(null)}>Назад</button>
                                            </div>
                                        </div>
                                    )}
                                </div>
                            )}

                            {/* Страница «Заявка»: сама заявка — что закупаем, у кого, как платим, ход и история. */}
                            <div data-card-page="request" hidden={onTask} className={`space-y-4 ${onTask ? '' : pageMotion}`}>
                                {/* Чужая задача — у кого заявка сейчас. Свою задачу человек открывает кнопкой внизу.
                                    У закрытой раньше документов заявки «сейчас» нет: она закрыта, срок документов — в сводке. */}
                                {current && !hasTask && active && (
                                    <section className="space-y-1.5">
                                        <SectionTitle>Сейчас · {current.title}</SectionTitle>
                                        <div className={`${iosCard} px-4 py-3 text-[13px] text-slate-700`}>
                                            Заявка у: <span className="font-medium text-slate-900">{current.assignee_name || current.role_label}</span>
                                            {waiting && current.kind === 'initiation' && (
                                                <div className="mt-1 text-amber-700">
                                                    {waiting.clarify_label || 'Требуется уточнение'}{waiting.clarify_comment ? ` — ${waiting.clarify_comment}` : ''}
                                                </div>
                                            )}
                                        </div>
                                    </section>
                                )}

                                {/* Заявку вернули — причина видна сразу, не только на странице задачи. */}
                                {hasTask && current.kind === 'initiation' && <ReturnNotice request={request} subtask={current} />}

                                {/* Бухгалтеру тот же дубль подробно показывает форма оплаты — но она теперь на другой
                                    странице, поэтому короткое предупреждение стоит в заявке у всех. */}
                                {(data.duplicates || []).length > 0 && !request.paid_on && active && (
                                    <NoticeBox text="">
                                        <span className="font-medium">Возможный дубль счёта.</span> Тот же поставщик, номер, сумма и дата:
                                        {' '}{data.duplicates.map((item, index) => (
                                            <React.Fragment key={item.id}>
                                                {index > 0 && ', '}
                                                <RequestLink id={item.id} onOpen={onOpenRequest}>заявка №{item.id}</RequestLink>
                                            </React.Fragment>
                                        ))}.
                                    </NoticeBox>
                                )}

                                <section className="space-y-1.5">
                                    <SectionTitle>Заявка</SectionTitle>
                                    <div className={`${iosCard} px-4 py-2`}>
                                        {/* IT-закуп: инициатор пишет пожелания, а не обоснование (владелец 06.11.2026). */}
                                        <Row label={itRequest ? 'Пожелания' : 'Описание и обоснование'} wide>{request.justification}</Row>
                                        <Row label="Позиции" wide>
                                            <div className="space-y-0.5">
                                                {(data.items || []).map((item) => (
                                                    <div key={item.id} className="flex flex-wrap items-baseline justify-between gap-x-3">
                                                        <span>{item.name}</span>
                                                        <span className="tabular-nums text-slate-600">
                                                            {fmtQty(item.quantity)}{item.unit ? ` ${item.unit}` : ''}
                                                            {/* Цены у IT-закупа ставит Helpdesk IT — до него у строки только количество;
                                                                выдали из наличия — цены не будет вовсе. */}
                                                            {parseAmount(item.unit_price) > 0 || !itPriceMissing(request)
                                                                ? ` × ${fmtMoney(item.unit_price)} = ${fmtMoney(item.total)}`
                                                                : (itPending ? ' · цену поставит Helpdesk IT' : '')}
                                                        </span>
                                                    </div>
                                                ))}
                                            </div>
                                        </Row>
                                        <Row label="Тип объекта" wide>
                                            {[OBJECT_TYPE_LABELS[request.object_type], ACCOUNTING_CATEGORY_LABELS[request.accounting_category]].filter(Boolean).join(' · ')
                                                || (itPending ? <span className="text-slate-500">выберет Helpdesk IT</span> : null)}
                                        </Row>
                                        <Row label="Категория закупа" wide>{[request.category_name, request.subcategory_name].filter(Boolean).join(' → ')}</Row>
                                        {/* Юр. лицо выбирает бухгалтерия после руководителя (16.11.2026, п. 7): указанное
                                            инициатором — подсказка, пока этап не пройден. */}
                                        <Row label="Компания" wide>
                                            {request.legal_entity_name
                                                ? <>{request.legal_entity_name}{entityPending && <span className="text-slate-500"> · подтвердит бухгалтерия</span>}</>
                                                : (entityPending ? <span className="text-slate-500">выберет бухгалтерия</span> : null)}
                                        </Row>
                                        <Row label="Подразделение" wide>{request.department_name}</Row>
                                        <Row label="Проект" wide>{projectLine(request)}</Row>
                                        <Row label="Филиал / регион" wide>{request.branch}</Row>
                                        <Row label="Период оплаты" wide>{request.payment_period}</Row>
                                        <Row label="Регулярный платёж" wide>{request.template_name}</Row>
                                        <Row label="Комментарий" wide>{request.notes}</Row>
                                    </div>
                                    {permissions.can_edit && <RequisitesBox entity={data.legal_entity} />}
                                </section>

                                {/* IT-закуп (владелец 04.11.2026): что уже числится за сотрудником. С 16.11.2026 (владелец,
                                    п. 9: «руководителю видны вещи на учёте — ему это не нужно и занимает место, пусть
                                    отображается только у хелпдеск-менеджера») — только тому, кто проверяет заявку в Helpdesk
                                    IT, и только пока проверка идёт: сервер больше никому этих вещей не присылает. */}
                                {(data.initiator_assets || []).length > 0 && (
                                    <section className="space-y-1.5" data-card-helpdesk>
                                        <SectionTitle>Helpdesk IT</SectionTitle>
                                        <div className={`${iosCard} px-4 py-2`}>
                                            {(data.initiator_assets || []).length > 0 && (
                                                <Row label="Числится за сотрудником" wide>
                                                    <div className="space-y-1">
                                                        {data.initiator_assets.map((asset) => (
                                                            <div key={asset.id}>
                                                                {asset.name}
                                                                <div className="text-[12.5px] text-slate-500">
                                                                    {[asset.inventory_number && `инв. ${asset.inventory_number}`, asset.category_name, ASSET_STATUS_META[asset.status]?.label].filter(Boolean).join(' · ')}
                                                                </div>
                                                            </div>
                                                        ))}
                                                    </div>
                                                </Row>
                                            )}
                                        </div>
                                    </section>
                                )}

                                {(data.offers || []).length > 0 && (
                                    <section className="space-y-1.5">
                                        <SectionTitle>{request.no_alternatives ? 'Поставщик' : 'Поставщики'}</SectionTitle>
                                        <div className={`${iosCard} divide-y divide-slate-100`}>
                                            {data.offers.map((offer) => (
                                                <div key={offer.id} className="px-4 py-2.5">
                                                    <div className="flex flex-wrap items-baseline justify-between gap-x-3">
                                                        <span className="text-[13.5px] text-slate-900">
                                                            {offer.supplier_name || '—'}
                                                            {offer.is_recommended && !request.no_alternatives && <span className="ml-2 rounded-md bg-blue-50 px-1.5 py-[2px] text-[11px] font-semibold text-blue-700">Рекомендуемый</span>}
                                                        </span>
                                                        <span className="text-[13.5px] tabular-nums text-slate-900">{offer.amount !== null && offer.amount !== undefined ? fmtMoney(offer.amount) : '—'}</span>
                                                    </div>
                                                    {(offer.terms || offer.comment || offer.link || offerFiles[offer.id]) && (
                                                        <div className="mt-0.5 space-y-0.5 text-[12.5px] text-slate-600">
                                                            {offer.terms && <div>{offer.terms}</div>}
                                                            {offer.comment && <div className="text-slate-500">{offer.comment}</div>}
                                                            {offer.link && (
                                                                <a href={offer.link} target="_blank" rel="noopener noreferrer" className="inline-flex max-w-full items-center gap-1 text-blue-600 hover:underline">
                                                                    <ExternalLink size={12} className="shrink-0" /><span className="truncate">{offer.link}</span>
                                                                </a>
                                                            )}
                                                            {offerFiles[offer.id] && (
                                                                <AttachmentList attachments={offerFiles[offer.id]} apiBaseUrl={apiBaseUrl} headers={headers} showToast={showToast} />
                                                            )}
                                                        </div>
                                                    )}
                                                </div>
                                            ))}
                                            {(request.no_alternatives || request.supplier_choice_reason) && (
                                                <div className="px-4 py-2">
                                                    <Row label="Альтернативные предложения" wide>
                                                        {request.no_alternatives ? ['отсутствуют', (meta?.no_alternatives_reasons || []).find((item) => item.code === request.no_alternatives_reason)?.label, request.no_alternatives_comment].filter(Boolean).join(' — ') : null}
                                                    </Row>
                                                    <Row label="Обоснование выбора" wide>{request.supplier_choice_reason}</Row>
                                                </div>
                                            )}
                                        </div>
                                    </section>
                                )}

                                <section className="space-y-1.5">
                                    <SectionTitle>Оплата и согласование</SectionTitle>
                                    <div className={`${iosCard} px-4 py-2`}>
                                        <Row label="Способ оплаты" wide>
                                            {PAYMENT_METHOD_LABELS[request.payment_method] || (itPending ? <span className="text-slate-500">выберет Helpdesk IT</span> : null)}
                                        </Row>
                                        {request.payment_method === 'card' ? (
                                            <>
                                                <Row label="Получатель" wide>{[CARD_RECIPIENT_LABELS[request.card_recipient], request.card_holder_name].filter(Boolean).join(' · ')}</Row>
                                                <Row label="Номер карты" wide>
                                                    {request.card_mask ? <CardNumber mask={request.card_mask} number={data.card_number || ''} canReveal={permissions.can_view_card} load={loadCard} showToast={showToast} /> : null}
                                                </Row>
                                                <Row label="Назначение" wide>{request.payment_purpose}</Row>
                                            </>
                                        ) : (
                                            <>
                                                <Row label="Счёт" wide>{request.invoice_number || request.invoice_date ? `${request.invoice_number ? numbered(request.invoice_number) : ''}${request.invoice_date ? ` от ${fmtDate(request.invoice_date)}` : ''}`.trim()
                                                    : (request.invoice_required === false ? 'не нужен — оплата по договору' : null)}</Row>
                                                {/* Не выбран, а счёт больше порога — коротко, что значит — под «i» (разбор 10.11.2026).
                                                    Договор с лимитом и сроком — у всех участников заявки (владелец 17.11.2026, пп. 2–4). */}
                                                <Row label="Договор" wide>{data.contract_view ? <ContractTerms view={data.contract_view} /> : contractValue(request, contractThreshold, contractPending ? (
                                                    <span className="inline-flex items-center gap-1">
                                                        <span className="text-amber-700">не выбран</span>
                                                        <FieldHint hint={HINTS.contractPending} />
                                                    </span>
                                                ) : null)}</Row>
                                                <Row label="Реквизиты поставщика" wide>{data.counterparty_account?.text}</Row>
                                                <Row label="Назначение платежа" wide>{request.payment_purpose}</Row>
                                            </>
                                        )}
                                        {/* Документы оплаты, которые просит инициатор (16.11.2026, пп. 3, 4, 10). Пустым не рисуется. */}
                                        <Row label="Документы к оплате" wide>{proofsAsked(request).map((item) => item.label).join(', ') || null}</Row>
                                        <Row label="Руководитель" wide>{request.manager_name}</Row>
                                        <Row label="Согласует" wide>
                                            {/* Утверждения не было (выдали из наличия) — и называть некого. */}
                                            {subtaskByKind.approval?.state === 'skipped' ? null : approverPending ? <span className="text-slate-500">определят {approverPendingText}</span> : approval ? (
                                                <span className="inline-flex flex-wrap items-center gap-1.5">
                                                    {approval.approver}
                                                    <ApprovalHint basis={request.route_basis} />
                                                    {approval.basisText && <span className="text-slate-500">· {approval.basisText}</span>}
                                                </span>
                                            ) : null}
                                        </Row>
                                        <Row label="Согласовано" wide>
                                            {request.approved_at ? `${request.approved_by_name || ''} · ${fmtDateTime(request.approved_at)}${request.amount_approved ? ` · ${fmtMoney(request.amount_approved)}` : ''}` : null}
                                        </Row>
                                        <Row label={paidWord(request)} wide>
                                            {request.paid_on ? `${fmtDate(request.paid_on)} · ${fmtMoney(request.paid_amount)}${request.paid_comment ? ` · ${request.paid_comment}` : ''}` : null}
                                        </Row>
                                        <Row label="Возврат" wide>{request.refund_amount > 0 ? `${fmtDate(request.refund_on)} · ${fmtMoney(request.refund_amount)}` : null}</Row>
                                    </div>
                                </section>

                                {closingStarted && (
                                    <section className="space-y-1.5">
                                        <SectionTitle>Получение и документы</SectionTitle>
                                        <div className={`${iosCard} px-4 py-2`}>
                                            <Row label="Получено" wide>
                                                {request.received_on ? `${fmtDate(request.received_on)}${request.received_quantity ? ` · ${request.received_quantity}` : ''}` : null}
                                            </Row>
                                            <Row label="Закрывающие документы" wide><TonePill tone={docsMeta.tone}>{docsMeta.label}</TonePill></Row>
                                            {(data.assets || []).length > 0 && (
                                                <Row label="Имущество на учёте" wide>
                                                    <div className="space-y-1">
                                                        {data.assets.map((asset) => (
                                                            <div key={asset.id}>
                                                                <span className="tabular-nums">{asset.inventory_number}</span> · {asset.name}
                                                                <div className="text-[12.5px] text-slate-500">
                                                                    {[asset.responsible_name, asset.city, asset.location, ASSET_STATUS_META[asset.status]?.label].filter(Boolean).join(' · ')}
                                                                </div>
                                                            </div>
                                                        ))}
                                                    </div>
                                                </Row>
                                            )}
                                        </div>
                                    </section>
                                )}

                                {/* Условия закрытия (п. 15) — пока заявка не закрыта и деньги уже ушли: счёт оплачен
                                    либо карта пополнена. У карты сотрудника «Оплата проведена» отмечается позже, с чеком. */}
                                {active && request.paid_on && (
                                    <section className="space-y-1.5">
                                        <SectionTitle>Что осталось до закрытия</SectionTitle>
                                        <div className={`${iosCard} px-4 py-2.5`}>
                                            <ul className="space-y-1">
                                                {(data.closing || []).map((item) => (
                                                    <li key={item.label} className={`flex items-center gap-2 text-[13px] ${item.ok ? 'text-slate-500' : 'text-slate-900'}`}>
                                                        {item.ok
                                                            ? <Check size={14} strokeWidth={3} className="shrink-0 text-emerald-600" />
                                                            : <span className="h-3.5 w-3.5 shrink-0 rounded-full ring-1 ring-slate-300" />}
                                                        {/* grow basis-0: на телефоне ряд переносится, и длинная подпись уезжала под кружок отдельной строкой. */}
                                                        <span className="min-w-0 grow basis-0">{item.label}</span>
                                                    </li>
                                                ))}
                                            </ul>
                                        </div>
                                    </section>
                                )}

                                {/* Ход по этапам, документы и история — по запросу: три строки одной
                                    карточкой, каждая раскрывается на месте. Свёрнутой видна суть: у кого
                                    заявка, сколько файлов, когда последнее событие. */}
                                <FoldGroup>
                                    <Fold id="route" title="Ход заявки" summary={routeSummary(request, subtasks)} open={foldOpen('route')} onToggle={() => toggleFold('route')}>
                                        <div className="p-3.5">
                                            <ol>{subtasks.filter((item) => item.kind !== 'initiation').map((item, index, list) => renderSubtask(item, index === list.length - 1))}</ol>
                                        </div>
                                    </Fold>

                                    {/* Прошлые закупы того же товара или услуги (владелец 16.11.2026, п. 1: «связь по прошлому
                                        товару или услуге» — раздел подбирает сам, по названию и подкатегории). Каждый
                                        открывается здесь же (п. 2: «прошлые оплаты кликабельные»). Нет таких — строки нет. */}
                                    {(data.similar || []).length > 0 && (
                                        <Fold id="similar" title="Прошлые закупы" summary={similarSummary(data.similar)} open={foldOpen('similar')} onToggle={() => toggleFold('similar')}>
                                            <div className="divide-y divide-slate-100 px-1.5 py-1" data-card-similar>
                                                {data.similar.map((row) => (
                                                    <PastPurchase key={row.request_id} row={row} onOpen={onOpenRequest} />
                                                ))}
                                            </div>
                                        </Fold>
                                    )}

                                    {/* Наблюдатели (просьба владельца 15.10.2026): кто следит за ходом заявки,
                                        например пока инициатор в отпуске. Добавить и снять — инициатору,
                                        пока заявка в работе; остальным — только список. */}
                                    {(observers.length > 0 || canManageObservers) && (
                                        <Fold id="observers" title="Наблюдатели" summary={observersSummary(observers, me?.id)} open={foldOpen('observers')} onToggle={() => toggleFold('observers')}>
                                            <div className="space-y-2.5 p-3.5">
                                                {observers.length === 0 && (
                                                    <div className="px-0.5 text-[12.5px] leading-relaxed text-slate-500">
                                                        Наблюдатель видит заявку и её ход, а в колокол ему приходят те же сообщения, что и инициатору, — удобно на время отпуска.
                                                    </div>
                                                )}
                                                {observers.map((person) => (
                                                    <div key={person.user_id} data-observer={person.user_id} className="flex items-center gap-3">
                                                        <Face person={{ name: person.name, avatar_url: photos[String(person.user_id)] }} size={28} />
                                                        <div className="min-w-0 grow basis-0">
                                                            <div className="truncate text-[13.5px] text-slate-900">
                                                                {person.name}
                                                                {person.user_id === me?.id && <span className="text-slate-500"> · вы</span>}
                                                            </div>
                                                            {(person.fired || person.department_name) && (
                                                                <div className="truncate text-[12px] text-slate-500">
                                                                    {person.fired ? 'Больше не работает в компании' : person.department_name}
                                                                </div>
                                                            )}
                                                        </div>
                                                        {canManageObservers && (
                                                            <button
                                                                type="button"
                                                                aria-label={`Снять наблюдателя: ${person.name}`}
                                                                title="Снять"
                                                                className="grid h-8 w-8 shrink-0 place-items-center rounded-full text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
                                                                disabled={busy}
                                                                onClick={() => removeObserver(person)}
                                                            >
                                                                <X size={14} />
                                                            </button>
                                                        )}
                                                    </div>
                                                ))}
                                                {/* Как в «Участниках»: вне периметра раздела заявку не открыть, и
                                                    инициатор узнаёт об этом здесь, а не из «мне ничего не приходит». */}
                                                {canManageObservers && observersClosed.length > 0 && (
                                                    <div className="px-0.5 text-[12px] text-amber-700" data-observers-closed>
                                                        {observersClosedLine(observersClosed, observers.filter((person) => !person.fired).length)}
                                                    </div>
                                                )}
                                                {canManageObservers && observers.length < maxObservers && (
                                                    // grow basis-0, а не flex-1: по нему оболочка телефона ставит ряд столбиком.
                                                    <div className="flex flex-col gap-2 pt-1 sm:flex-row" data-observer-add>
                                                        <div className="min-w-0 grow basis-0">
                                                            <UserSelect
                                                                multiple
                                                                users={users}
                                                                value={observerPick}
                                                                onChange={setObserverPick}
                                                                exclude={observerExclude}
                                                                maxSelected={maxObservers - observers.length}
                                                                renderValue={(ids) => <PeopleValue ids={ids} users={users} />}
                                                                placeholder="Кого добавить наблюдателем"
                                                            />
                                                        </div>
                                                        <button type="button" className={`${iosBtnPrimary} shrink-0`} disabled={busy || !observerPick.length} onClick={addObservers}>
                                                            {addingObservers ? <Loader2 size={14} className="animate-spin" /> : <Plus size={14} />} Добавить
                                                        </button>
                                                    </div>
                                                )}
                                                {observerError ? (
                                                    <div className="px-0.5 text-[12.5px] text-rose-600" role="alert" data-observers-error>{observerError}</div>
                                                ) : canManageObservers && observers.length >= maxObservers && (
                                                    <div className="px-0.5 text-[12px] text-slate-500">Наблюдателей у заявки — не больше {maxObservers}.</div>
                                                )}
                                            </div>
                                        </Fold>
                                    )}

                                    {((data.attachments || []).length > 0 || permissions.can_attach) && (
                                        <Fold id="files" title="Документы" summary={filesSummary(data.attachments)} open={foldOpen('files')} onToggle={() => toggleFold('files')}>
                                            <div className="p-2">
                                                <AttachmentList attachments={data.attachments} apiBaseUrl={apiBaseUrl} headers={headers} canRemove={canRemoveAttachment} onRemove={removeAttachment} showToast={showToast} showStep />
                                                {permissions.can_attach && (
                                                    <div className="px-2 pt-1">
                                                        <FilePicker files={extraFiles} onChange={setExtraFiles} kinds={fileKindOptions(closingStarted ? 'closing_docs' : 'request', request.object_type)} label="Добавить документ" />
                                                        {extraFiles.length > 0 && (
                                                            <button type="button" className={`${iosBtnPrimary} mb-1 mt-2`} disabled={busy} onClick={() => attach(extraFiles)}>
                                                                {busy && <Loader2 size={14} className="animate-spin" />} Загрузить
                                                            </button>
                                                        )}
                                                    </div>
                                                )}
                                            </div>
                                        </Fold>
                                    )}

                                    <Fold id="history" title="История" summary={historySummary(data.events)} open={foldOpen('history')} onToggle={() => toggleFold('history')} sizeKey={showAllEvents}>
                                        <div className="px-4 py-2">
                                            {shownEvents.map((event) => (
                                                <div key={event.id} className="flex gap-3 py-1.5 text-[12.5px]">
                                                    <div className="w-[118px] shrink-0 tabular-nums text-slate-500">{fmtDateTime(event.created_at)}</div>
                                                    <div className="min-w-0 flex-1">
                                                        <div className="text-slate-800">{describeEvent(event, titleOf)}{event.actor_name ? <span className="text-slate-500"> · {event.actor_name}</span> : null}</div>
                                                        {event.comment && <div className="mt-0.5 whitespace-pre-line text-slate-600">{event.comment}</div>}
                                                    </div>
                                                </div>
                                            ))}
                                            {events.length > EVENTS_SHOWN && (
                                                <button type="button" className="py-1.5 text-[12px] font-medium text-blue-600 hover:underline" onClick={() => setShowAllEvents((prev) => !prev)}>
                                                    {showAllEvents ? 'Свернуть' : `Вся история · ${events.length}`}
                                                </button>
                                            )}
                                        </div>
                                    </Fold>
                                </FoldGroup>
                            </div>

                            {/* Страница «Ваша задача»: действия человека по текущему этапу. В разметке она с момента
                                загрузки заявки и при перелистывании только прячется — набранное в форме (дата,
                                сумма, приложенный файл, комментарий) не теряется, пока человек сверяется с заявкой. */}
                            {docsTask && (
                                <div data-card-page="task" hidden={!onTask} className={`space-y-4 ${onTask ? pageMotion : ''}`}>
                                    <section className="space-y-1.5">
                                        <SectionTitle>Ваша задача · Приложить закрывающие документы</SectionTitle>
                                        <DocsUploadTask data={data} busy={busy} onAttach={sendDocs} />
                                    </section>
                                </div>
                            )}
                            {stageTask && (
                                <div data-card-page="task" hidden={!onTask} className={`space-y-4 ${onTask ? pageMotion : ''}`}>
                                    <section className="space-y-1.5">
                                        {/* Ступень, на которой задача сейчас, — как колонка на доске. */}
                                        <SectionTitle right={stepLabel ? <TonePill>{stepLabel}</TonePill> : null}>Ваша задача · {current.title}</SectionTitle>
                                        <PaymentStageForm
                                            key={`${request.id}:${current.kind}`}
                                            data={data}
                                            subtask={current}
                                            dictionaries={dictionaries}
                                            users={users}
                                            meta={meta}
                                            apiBaseUrl={apiBaseUrl}
                                            headers={headers}
                                            busy={busy}
                                            showToast={showToast}
                                            permissions={permissions}
                                            onAct={act}
                                            onTake={() => move('in_progress')}
                                            onEdit={(options) => onEdit?.(data, options)}
                                            onReply={reply}
                                            onAttach={attach}
                                            onOpenRequest={onOpenRequest}
                                            loadCard={loadCard}
                                            issueSlot={issueSlot}
                                        />
                                    </section>
                                </div>
                            )}
                        </div>
                    </div>
                </>
            )}
        </IosModal>
    );
};

export default PaymentRequestCard;
