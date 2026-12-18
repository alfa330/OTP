/* Вкладка «Запросы» раздела «Запросы КЦ» — список строками.
 *
 * IC-370 «Запросы между отделами» (Тез КЦ, 08.12.2026; владелец, 17.12.2026: «недостающие
 * моменты нужно сделать, чтобы они были настраиваемыми»). Строка по п. 3 ТЗ: номер и дата;
 * клиент, телефон и город; тип и отдел-получатель; автор и ответственный; статус и срок;
 * точка «есть новое» и красная просрочка. Люди отдела-получателя видят запросы своего отдела
 * (из какого бы отдела портала они ни были) и принимают их в работу прямо из строки.
 * Фильтры (п. 8): на виду — период, отдел, исполнитель и «Просроченные», остальные — под
 * «Ещё фильтры» (правило портала: главное сразу, остальное в клик).
 *
 * Владелец, 07.12.2026: «Раздел запросы надо переделать в формате строк (сейчас колонки) с
 * запросами и статусами с основной информацией, фильтрацией всей нужной». До этого здесь была
 * доска из восьми колонок-стадий (19.11.2026, как воронка «L2» в Битрикс24).
 *
 * Строка — один запрос: номер и когда создан, причина и текст, кто обращался (водитель или
 * клиент), оператор, который создал запрос, и статус — стадия словом в её цвете и кто её
 * поставил. Над списком — строка статусов: «Все», «Открытые» и каждая стадия со своим числом
 * (то, что раньше показывали заголовки колонок), под ней — фильтры: период, оператор, причина,
 * водители или клиенты, Telegram-группа, поиск и порядок строк.
 *
 * Кто что видит, решает сервер: ведущие запросы (руководители отдела и названные поимённо) —
 * все запросы отдела и меняют статус прямо в строке (меню у статуса) или в окне запроса;
 * оператор — свои запросы, статус не меняет. Запрос, который после переноса больше не подходит
 * под выбранный статус, уходит из списка сразу — как письмо из папки.
 *
 * Сервер и экран выкладываются порознь: экран — сразу после пуша, сервер — кнопкой позже.
 * Старый сервер фильтров и счётчиков не знает и сводки (counts) не присылает — тогда список
 * показывает строки по свежести переписки, статусы без чисел и только поиск: фильтр, который
 * сервер молча пропустил бы, показал бы неправду.
 *
 * Список перечитывается раз в полминуты и при возврате во вкладку; догруженное «Показать ещё»
 * при этом не пропадает (mergeRows). Пока перенос не подтверждён, фоновый ответ не
 * применяется — он мог уйти до переноса и вернул бы строку в старый статус.
 */
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
    AlarmClock, ChevronDown, Download, Inbox, Loader2, MessagesSquare, RefreshCw, Search, SlidersHorizontal, Timer,
    UserCheck, X,
} from 'lucide-react';

import CustomSelect from '../ui/CustomSelect';
import { IosSegmented, IosMenuPopover, iosBtnSecondary, iosCard } from '../ui/ios';
import { periodPresets } from './JournalTab';
import RequestPeriodPicker from './RequestPeriodPicker';
import { Thread } from './RequestsPanel';
import { SwapView } from './motion';
import {
    CLOSED_STAGES, DESTINATION_NONE, DIRECTION_FILTERS, EMPTY_REQUEST_FILTERS, KIND_FILTERS, REQUEST_SORTS,
    REQUEST_SORT_CREATED, REQUEST_SORT_UPDATED, STAGE_OPEN, STAGE_TONES, activeFilterCount, almatyToday,
    appendRows, applyRequest, assigneeOptions, categoriesOfDirection, dueInfo, errorText, fmtWhen, isChatRequest,
    sourceFilterOptions,
    isFreshFor, listDestinationFilter, mergeRows, moreFilterCount, pageCursor, reasonFilterOptions,
    requestListParams, requestPerson, requestTimers, shiftCounts, shortTopic, stageFilters, timerLine,
} from './cardRules';
import { saveBlobResponse } from './download';
import { EmptyState, OutgoingMark, Spinner } from './ui';

const POLL_MS = 30000;

/* Цвет стадии — только там, где он что-то значит (cardRules.STAGE_TONES): новый запрос ждёт,
   кто его возьмёт; от оператора ждут информацию; запрос закрыт хорошо или плохо. Остальные
   стадии — нейтральные: серая точка и обычное слово. */
export const DOT = { blue: 'bg-blue-500', amber: 'bg-amber-400', red: 'bg-rose-500', green: 'bg-emerald-500' };
export const WORD = { blue: 'text-blue-700', amber: 'text-amber-700', red: 'text-rose-600', green: 'text-emerald-700' };

/* Колонки строки на компьютере (п. 3 ТЗ IC-370); на телефоне строка складывается в карточку. */
const COLUMNS_STAFF = 'md:grid-cols-[96px_minmax(0,1.6fr)_minmax(0,1fr)_minmax(0,0.9fr)_minmax(196px,0.95fr)]';
const COLUMNS_OWN = 'md:grid-cols-[96px_minmax(0,1.8fr)_minmax(0,1fr)_minmax(196px,0.95fr)]';
const DUE_WORD = { red: 'font-medium text-rose-600', amber: 'text-amber-700', '': 'text-slate-500' };

const periodOptions = () => [
    ...periodPresets(),
    { key: 'all', label: 'Весь период', range: () => ({ from: '', to: '' }) },
];

/* Строка статусов: «Все», «Открытые», черта, восемь стадий. Раскладка — стилем, а не классами:
   оболочка телефона переносит flex-ряды с gap на новые строки, а здесь нужна одна полоса,
   которая листается вбок. */
export const StageStrip = ({ items, value, onChange }) => (
    <div role="tablist" aria-label="Статус запросов" className="thin-scroll overflow-x-auto pb-1"
         style={{ display: 'flex', gap: 6 }}>
        {items.map((item, index) => {
            const active = item.value === value;
            return (
                <React.Fragment key={item.value || 'all'}>
                    {index === 2 && <span aria-hidden="true" className="my-1.5 w-px shrink-0 bg-slate-200" />}
                    <button type="button" role="tab" aria-selected={active} onClick={() => onChange(item.value)}
                            className={`inline-flex h-8 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full px-3 text-[12.5px] font-medium ring-1 ring-inset transition active:scale-[0.98] ${active
                                ? 'bg-blue-50 text-blue-700 ring-blue-200'
                                : 'bg-white text-slate-600 ring-slate-200/70 hover:bg-slate-50'}`}>
                        {item.tone && <span aria-hidden="true" className={`h-1.5 w-1.5 shrink-0 rounded-full ${DOT[item.tone]}`} />}
                        <span>{item.label}</span>
                        {item.count !== null && (
                            <span data-count className={`tabular-nums ${active ? 'text-blue-500' : 'text-slate-400'}`}>{item.count}</span>
                        )}
                    </button>
                </React.Fragment>
            );
        })}
    </div>
);

/* Статус в строке: точка и слово в цвете стадии, под ним — кто и когда её поставил. У тех,
   кто ведёт запросы, статус — кнопка: по ней меню стадий (вместо перетаскивания по доске). */
export const StageCell = ({ request, canMove, onOpenMenu, compact = false, onTake = null, taking = false, now = null }) => {
    const tone = STAGE_TONES[request.stage];
    const due = dueInfo(request);
    // Таймеры (17.12.2026): открытый — «ждёт N» или «в работе N» и «до срока N», закрытый — «решён за N».
    const timer = timerLine(requestTimers(request, now ? new Date(now) : new Date()));
    const undelivered = request.delivery_status === 'failed' || request.delivery_status === 'pending';
    // На телефоне статус стоит в одной строке с номером и не режется: уступает время создания.
    const fit = compact ? 'whitespace-nowrap' : 'max-w-full';
    const word = (
        <>
            <span aria-hidden="true" className={`h-2 w-2 shrink-0 rounded-full ${DOT[tone] || 'bg-slate-300'}`} />
            <span className={`${compact ? 'whitespace-nowrap' : 'min-w-0 truncate'} text-[13px] font-medium ${WORD[tone] || 'text-slate-700'}`}>
                {request.stage_label}
            </span>
            {canMove && <ChevronDown size={13} aria-hidden="true" className="shrink-0 text-slate-400" />}
        </>
    );
    return (
        <div className={compact ? 'shrink-0' : 'min-w-0'}>
            {canMove ? (
                <button type="button" aria-haspopup="menu" aria-label={`Статус запроса №${request.id}: ${request.stage_label}`}
                        onClick={(event) => { event.stopPropagation(); onOpenMenu(request, event.currentTarget); }}
                        className={`-mx-1.5 -my-0.5 inline-flex ${fit} items-center gap-1.5 rounded-lg px-1.5 py-0.5 transition hover:bg-slate-100 active:scale-[0.98]`}>
                    {word}
                </button>
            ) : (
                <div className={`inline-flex ${fit} items-center gap-1.5`}>{word}</div>
            )}
            {!compact && (undelivered ? (
                <div className="mt-0.5 truncate text-[11.5px] font-medium text-rose-600">Не доставлен в группу</div>
            ) : timer ? (
                <div className={`mt-0.5 flex min-w-0 items-center gap-1 text-[11.5px] tabular-nums ${DUE_WORD[timer.tone] || DUE_WORD['']}`}
                     title={[due?.text, request.stage_changed_by_name
                         ? `Статус поставил(а): ${request.stage_changed_by_name}, ${fmtWhen(request.stage_changed_at)}` : '']
                         .filter(Boolean).join(' · ')} data-request-timer>
                    {timer.tone === 'red' ? <AlarmClock size={12} aria-hidden="true" className="shrink-0" />
                        : <Timer size={12} aria-hidden="true" className="shrink-0 text-slate-400" />}
                    <span className="truncate">{timer.text}</span>
                </div>
            ) : due ? (
                <div className={`mt-0.5 flex min-w-0 items-center gap-1 text-[11.5px] ${DUE_WORD[due.tone] || DUE_WORD['']}`}>
                    {due.tone === 'red' && <AlarmClock size={12} aria-hidden="true" className="shrink-0" />}
                    <span className="truncate">{due.text}</span>
                </div>
            ) : request.stage_changed_by_name ? (
                <div className="mt-0.5 truncate text-[11.5px] text-slate-400"
                     title={`Статус поставил: ${request.stage_changed_by_name}, ${fmtWhen(request.stage_changed_at)}`}>
                    {request.stage_changed_by_name} · {fmtWhen(request.stage_changed_at)}
                </div>
            ) : null)}
            {!compact && onTake && request.can_take && (
                <button type="button" disabled={taking} onClick={(event) => { event.stopPropagation(); onTake(request); }}
                        className="mt-1 inline-flex items-center gap-1 rounded-lg bg-blue-50 px-2 py-0.5 text-[12px] font-semibold text-blue-700 ring-1 ring-inset ring-blue-200 transition hover:bg-blue-100 active:scale-[0.98] disabled:opacity-50">
                    {taking ? <Loader2 size={12} className="animate-spin" /> : <UserCheck size={12} />} Принять
                </button>
            )}
        </div>
    );
};

/* Запрос из чата Тез (18.12.2026) — значок у номера: источник виден, но строку не удлиняет
   (запрос из звонка — обычный случай, его не помечаем). Словом — в подсказке и окне запроса. */
export const ChatMark = ({ request }) => (isChatRequest(request) ? (
    <span title="Из чата Тез" aria-label="Из чата Тез" role="img" data-request-source="tez_chat"
          className="inline-flex shrink-0 text-slate-400">
        <MessagesSquare size={13} aria-hidden="true" />
    </span>
) : null);

export const RequestRow = ({ request, userId, staff, canMove, onOpen, onOpenMenu, onTake = null, taking = false, now = null }) => {
    // «Есть новое»: автору — ответ или статус, получателю — его уведомление (сервер: fresh).
    const fresh = isFreshFor(request, userId);
    const person = requestPerson(request);
    const topic = request.type_title || shortTopic(request.topic_title);
    const where = request.destination_title || '';
    const movable = request.can_move ?? canMove;
    const outgoing = request.direction === 'out';
    const open = () => onOpen(request);
    return (
        <div role="button" tabIndex={0} onClick={open} data-request-row={request.id}
             onKeyDown={(event) => {
                 if ((event.key === 'Enter' || event.key === ' ') && event.target === event.currentTarget) {
                     event.preventDefault();
                     open();
                 }
             }}
             className="cursor-pointer px-4 py-3 outline-none transition hover:bg-slate-50 focus-visible:bg-slate-50">
            {/* Телефон: номер и статус в одну строку, ниже причина, текст и кто обращался. */}
            <div className="space-y-0.5 md:hidden">
                <div className="flex items-center gap-2">
                    {fresh && <span className="h-2 w-2 shrink-0 rounded-full bg-blue-600" aria-label="Есть новое" />}
                    <span className="shrink-0 text-[13.5px] font-semibold tabular-nums text-slate-900">№{request.id}</span>
                    <ChatMark request={request} />
                    {outgoing && <OutgoingMark />}
                    <span className="min-w-0 flex-1 truncate text-[12px] tabular-nums text-slate-500">{fmtWhen(request.created_at)}</span>
                    <StageCell request={request} canMove={movable} onOpenMenu={onOpenMenu} compact />
                </div>
                <div className="truncate text-[13.5px] font-medium text-slate-900" title={request.topic_title || ''}>{topic || 'Причина не указана'}</div>
                {request.body && <div className="line-clamp-2 text-[12.5px] leading-snug text-slate-500">{request.body}</div>}
                <div className="truncate text-[12px] text-slate-500">
                    {[person.title, where, request.assignee_name, staff ? request.created_by_name : ''].filter(Boolean).join(' · ')}
                </div>
                {request.overdue && <div className="text-[12px] font-medium text-rose-600">{request.overdue_label}</div>}
            </div>

            <div className={`hidden md:grid md:items-center md:gap-x-4 ${staff ? COLUMNS_STAFF : COLUMNS_OWN}`}>
                <div className="flex min-w-0 items-start gap-1.5">
                    {fresh && <span className="mt-[7px] h-2 w-2 shrink-0 rounded-full bg-blue-600" aria-label="Есть новое" />}
                    <div className="min-w-0">
                        <div className="flex items-center gap-1.5">
                            <span className="text-[13.5px] font-semibold tabular-nums text-slate-900">№{request.id}</span>
                            <ChatMark request={request} />
                            {outgoing && <OutgoingMark />}
                        </div>
                        <div className="truncate text-[12px] tabular-nums text-slate-500">{fmtWhen(request.created_at)}</div>
                    </div>
                </div>
                <div className="min-w-0">
                    <div className="truncate text-[13.5px] font-medium text-slate-900" title={request.topic_title || ''}>
                        {topic || 'Причина не указана'}
                    </div>
                    {where && <div className="truncate text-[12px] text-slate-500">{where}</div>}
                    {request.body && <div className="truncate text-[12.5px] text-slate-500" title={request.body}>{request.body}</div>}
                </div>
                <div className="min-w-0">
                    <div className="truncate text-[13px] text-slate-800">{person.title}</div>
                    <div className="truncate text-[12px] text-slate-500">{person.sub}</div>
                </div>
                {staff && (
                    <div className="min-w-0">
                        <div className="truncate text-[13px] text-slate-800" title="Автор запроса">{request.created_by_name || '—'}</div>
                        <div className={`truncate text-[12px] ${request.assignee_name ? 'text-slate-500' : 'text-slate-400'}`} title="Ответственный">
                            {request.assignee_name || (request.closed ? '' : 'Не принят')}
                        </div>
                    </div>
                )}
                <StageCell request={request} canMove={movable} onOpenMenu={onOpenMenu} onTake={onTake} taking={taking} now={now} />
            </div>
        </div>
    );
};

const NO_IDS = [];

/* Что прокручивает список: ближайший прокручиваемый родитель или окно. Запрос открывается на месте списка
   (18.12.2026) — страницу поднимаем к его началу, а при «назад» возвращаем, где список читали. */
const scrollParentOf = (node) => {
    let element = node?.parentElement;
    while (element && element !== document.body) {
        const style = window.getComputedStyle(element);
        if (/(auto|scroll)/.test(style.overflowY) && element.scrollHeight > element.clientHeight + 1) return element;
        element = element.parentElement;
    }
    return window;
};
const scrollOf = (parent) => (parent === window ? window.scrollY : parent.scrollTop);
const scrollToTop = (parent, top) => {
    if (parent === window) window.scrollTo({ top, behavior: 'auto' });
    else parent.scrollTo({ top, behavior: 'auto' });
};

/* Экран запроса — во всю высоту окна под шапкой раздела (на компьютере): переписка прокручивается внутри,
   поле ответа всегда внизу на виду. На узком экране — обычной высоты, информация под перепиской. */
function RequestFrame({ children }) {
    const ref = useRef(null);
    const [height, setHeight] = useState(null);
    useLayoutEffect(() => {
        const measure = () => {
            const node = ref.current;
            if (!node) return;
            if (window.innerWidth < 1024) { setHeight(null); return; }
            const top = node.getBoundingClientRect().top;
            setHeight(Math.max(520, Math.round(window.innerHeight - Math.max(0, top) - 24)));
        };
        measure();
        // После того как страницу подняли к началу экрана запроса.
        const frame = requestAnimationFrame(measure);
        window.addEventListener('resize', measure);
        return () => {
            cancelAnimationFrame(frame);
            window.removeEventListener('resize', measure);
        };
    }, []);
    return <div ref={ref} style={height ? { height } : undefined}>{children}</div>;
}

export default function RequestsList({
    api, toast, departmentId = null, canMove = false, staff: staffView = null, userId = null, stages = [], categories = [],
    destinations: allDestinations = NO_IDS, seesAll = true, myQueueIds = NO_IDS, limits = null, focusRequestId = null,
    onFocusHandled = null, onUnread = null, canExport = false, sourceFilter = false, directions = false,
    sources = null,
}) {
    // Таймеры строк тикают раз в полминуты — без перечитывания списка.
    const [nowMs, setNowMs] = useState(() => Date.now());
    useEffect(() => {
        const timer = setInterval(() => setNowMs(Date.now()), 30000);
        return () => clearInterval(timer);
    }, []);
    const [exporting, setExporting] = useState(false);
    const destinationFilter = useMemo(() => listDestinationFilter(allDestinations, { seesAll, myQueueIds }),
        [allDestinations, seesAll, myQueueIds]);
    const destinations = destinationFilter.options;
    const [stage, setStage] = useState(STAGE_OPEN);
    const [sort, setSort] = useState(REQUEST_SORT_CREATED);
    const [filters, setFilters] = useState(EMPTY_REQUEST_FILTERS);
    const [query, setQuery] = useState('');
    const [search, setSearch] = useState('');
    const [rows, setRows] = useState(null);
    const [hasMore, setHasMore] = useState(false);
    // Сводка сервера: счётчики стадий и операторы. null — ещё не пришла; false — сервер без
    // списка строками (сводки не прислал): фильтров, которых он не знает, не показываем.
    const [summary, setSummary] = useState(null);
    const [failed, setFailed] = useState('');
    const [loading, setLoading] = useState(false);
    const [moreBusy, setMoreBusy] = useState(false);
    const [open, setOpen] = useState(null);
    // Запрос открывается на месте списка (владелец, 18.12.2026): где список читали — туда и вернёмся.
    const rootRef = useRef(null);
    const savedScroll = useRef(null);
    const openPage = useCallback((next) => {
        setOpen((prev) => {
            if (!prev && rootRef.current) savedScroll.current = scrollOf(scrollParentOf(rootRef.current));
            return next;
        });
    }, []);
    const closeRequest = useCallback(() => setOpen(null), []);
    const openId = open?.id ?? null;
    useLayoutEffect(() => {
        const node = rootRef.current;
        if (!node) return;
        const parent = scrollParentOf(node);
        if (openId) {
            const base = parent === window ? 0 : parent.getBoundingClientRect().top;
            const top = node.getBoundingClientRect().top - base + scrollOf(parent) - 12;
            if (scrollOf(parent) > top) scrollToTop(parent, Math.max(0, top));
        } else if (savedScroll.current !== null) {
            scrollToTop(parent, savedScroll.current);
            savedScroll.current = null;
        }
    }, [openId]);
    const [menu, setMenu] = useState(null);
    const [moreOpen, setMoreOpen] = useState(false);
    const [taking, setTaking] = useState(null);
    const seqRef = useRef(0);
    const busyRef = useRef(0);
    const rowsKeyRef = useRef('');
    const movingRef = useRef(0);
    const rowsRef = useRef(rows);
    rowsRef.current = rows;
    const hasMoreRef = useRef(hasMore);
    hasMoreRef.current = hasMore;
    const stageRef = useRef(stage);
    stageRef.current = stage;
    const unreadRef = useRef(onUnread);
    unreadRef.current = onUnread;

    // Поиск — с паузой: запрос на каждую букву ни к чему.
    useEffect(() => {
        const timer = setTimeout(() => setSearch(query.trim()), 350);
        return () => clearTimeout(timer);
    }, [query]);

    const full = summary ? true : summary === false ? false : null;
    // Старый сервер сортирует только по свежести переписки — по ней же и листаем.
    const listSort = full === false ? REQUEST_SORT_UPDATED : sort;
    // Параметры — строкой: одинаковый набор не перечитывает список заново (например, когда
    // пришла первая сводка и стало ясно, что сервер фильтры знает).
    const paramsKey = JSON.stringify(requestListParams({
        departmentId, stage, search, sort, filters: full === false ? null : filters,
    }));
    const params = useMemo(() => JSON.parse(paramsKey), [paramsKey]);
    const paramsRef = useRef(params);
    paramsRef.current = params;

    /* quiet — фоновое обновление: строки сливаются с догруженными, загрузку не показываем.
       Пока идёт полная загрузка (сменили фильтр), фоновое не начинается: свежие строки и так
       придут, а более позднее фоновое отменило бы её ответ — и экран остался бы «загружаемым».
       Сливать можно только строки того же фильтра (rowsKeyRef): иначе в хвост списка попали
       бы строки прежнего. */
    const load = useCallback(async (quiet = false) => {
        if (quiet && busyRef.current) return;
        const seq = ++seqRef.current;
        if (!quiet) {
            busyRef.current += 1;
            setLoading(true);
        }
        try {
            const { data } = await api.requests({ ...params, counts: 1 });
            unreadRef.current?.(data.unread_requests || 0);
            if (seq !== seqRef.current || movingRef.current > 0) return;
            const known = Boolean(data.counts) && typeof data.counts === 'object';
            setSummary(known ? {
                counts: data.counts, authors: Array.isArray(data.authors) ? data.authors : [],
                assignees: Array.isArray(data.assignees) ? data.assignees : [], cities: Array.isArray(data.cities) ? data.cities : [],
            } : false);
            const items = Array.isArray(data.items) ? data.items : [];
            if (quiet && rowsKeyRef.current === paramsKey) {
                const merged = mergeRows(rowsRef.current, items, {
                    sort: known ? sort : REQUEST_SORT_UPDATED, freshHasMore: Boolean(data.has_more),
                });
                setRows(merged);
                setHasMore(merged.length > items.length ? hasMoreRef.current : Boolean(data.has_more));
            } else {
                setRows(items);
                setHasMore(Boolean(data.has_more));
            }
            rowsKeyRef.current = paramsKey;
            setFailed('');
        } catch (error) {
            if (!quiet) setFailed(errorText(error, 'Запросы не загрузились'));
        } finally {
            if (!quiet) {
                busyRef.current -= 1;
                if (seq === seqRef.current) setLoading(false);
            }
        }
    }, [api, params, paramsKey, sort]);
    const loadRef = useRef(load);
    loadRef.current = load;

    useEffect(() => { load(); }, [load]);
    useEffect(() => {
        const tick = () => { if (document.visibilityState !== 'hidden') loadRef.current(true); };
        const timer = setInterval(tick, POLL_MS);
        document.addEventListener('visibilitychange', tick);
        return () => {
            clearInterval(timer);
            document.removeEventListener('visibilitychange', tick);
        };
    }, []);

    // Ссылка из Telegram, колокола или журнала: открыть названный запрос.
    useEffect(() => {
        if (!focusRequestId) return;
        openPage({ id: Number(focusRequestId), subtitle: '' });
        onFocusHandled?.();
    }, [focusRequestId, onFocusHandled]);

    const more = async () => {
        const last = rows?.[rows.length - 1];
        // Пока список перечитывается после смены фильтра, на экране строки прежнего — порция
        // от них легла бы не туда.
        if (!last || moreBusy || busyRef.current) return;
        const asked = params;
        setMoreBusy(true);
        try {
            const { data } = await api.requests({ ...asked, ...pageCursor(last, listSort) });
            // Фильтр успели сменить — эта порция уже не к тому списку.
            if (paramsRef.current !== asked) return;
            setRows((prev) => appendRows(prev, data.items));
            setHasMore(Boolean(data.has_more));
        } catch (error) {
            toast(errorText(error), 'error');
        } finally {
            setMoreBusy(false);
        }
    };

    const stageLabel = (value) => (stages || []).find((item) => item.value === value)?.label || '';

    const changeStage = async (request, next) => {
        if (!next || next === request.stage) return;
        // «Решён» и «Отменён» — с итогом: открываем запрос сразу на поле итога (п. 5 ТЗ IC-370).
        if (CLOSED_STAGES.includes(next)) {
            openPage({ id: request.id, subtitle: openSubtitle(request), panel: { kind: 'close', stage: next } });
            return;
        }
        movingRef.current += 1;
        // Сразу на экране: строка со своим новым статусом (или уходит из чужого ей статуса) и счётчики.
        setRows((prev) => applyRequest(prev, {
            ...request, stage: next, stage_label: stageLabel(next), closed: CLOSED_STAGES.includes(next),
        }, stageRef.current));
        setSummary((prev) => (prev ? { ...prev, counts: shiftCounts(prev.counts, request.stage, next) } : prev));
        let ok = false;
        try {
            const { data } = await api.setRequestStage(request.id, next);
            ok = true;
            setRows((prev) => applyRequest(prev, data.request, stageRef.current));
            toast(`Запрос №${request.id} — «${data.request?.stage_label || stageLabel(next)}»`, 'success');
        } catch (error) {
            toast(errorText(error, 'Статус не изменён'), 'error');
        } finally {
            movingRef.current -= 1;
            // Сверка с сервером: после успеха — тихо (счётчики и порядок); после отказа или поверх
            // загрузки, ушедшей до переноса, — целиком: строка вернётся на место, старый ответ не ляжет.
            if (!movingRef.current) loadRef.current(ok && !busyRef.current);
        }
    };

    // Окно запроса поменяло его (статус, «прочитано», переписку) — та же строка в списке.
    const onThreadChanged = useCallback((request) => {
        if (!request) return;
        const known = (rowsRef.current || []).find((row) => row.id === request.id);
        setRows((prev) => applyRequest(prev, request, stageRef.current));
        if (!known || known.stage !== request.stage) loadRef.current(!busyRef.current);
    }, []);

    const openSubtitle = (request) => [request.destination_title ? `Отдел: ${request.destination_title}` : '',
        request.chat_title ? `Telegram-группа: ${request.chat_title}` : ''].filter(Boolean).join(' · ');
    const exportList = async () => {
        if (exporting) return;
        setExporting(true);
        try {
            const response = await api.exportRequests(params);
            saveBlobResponse(response, 'Запросы.xlsx');
        } catch (error) {
            toast(errorText(error, 'Выгрузка не собралась'), 'error');
        } finally {
            setExporting(false);
        }
    };

    const openRequest = (request) => openPage({ id: request.id, subtitle: openSubtitle(request) });
    const openMenu = (request, anchor) => setMenu({ request, anchor });

    // «Принять в работу» из строки: кто успел первым — тот ответственный; опоздавшему — кто взял.
    const take = async (request) => {
        if (taking) return;
        setTaking(request.id);
        try {
            const { data } = await api.takeRequest(request.id);
            setRows((prev) => applyRequest(prev, { ...data.request, can_take: false, can_move: true }, stageRef.current));
            toast(`Запрос №${request.id} — вы ответственный`, 'success');
            loadRef.current(!busyRef.current);
        } catch (error) {
            toast(errorText(error, 'Принять не получилось'), 'error');
            loadRef.current(!busyRef.current);
        } finally {
            setTaking(null);
        }
    };

    // Чужие запросы (колонки «Автор» и «Исполнитель», фильтры по людям) — у тех, кто их видит:
    // ведущих все запросы и людей отделов-получателей (сервер: staff).
    const staff = staffView ?? canMove;
    const counts = summary ? summary.counts : null;
    const strip = useMemo(() => stageFilters(stages, counts), [stages, counts]);
    const selectedCount = strip.find((item) => item.value === stage)?.count;
    const left = selectedCount !== null && selectedCount !== undefined && rows ? Math.max(0, selectedCount - rows.length) : 0;
    const authors = summary ? summary.authors : [];
    const authorOptions = useMemo(() => [
        { value: '', label: 'Все авторы' },
        ...authors.map((item) => ({ value: String(item.id), label: item.name })),
    ], [authors]);
    // Причина любого уровня: выбрали «Заказы» — в списке и запросы по всем её подтемам.
    const categoryOptions = useMemo(() => [
        { value: '', label: 'Все причины' },
        // Выбраны исходящие или входящие — и причины только их дерева.
        ...reasonFilterOptions(categoriesOfDirection(categories, filters.direction)).map((item) => ({ value: String(item.id), label: item.label })),
    ], [categories, filters.direction]);
    const destinationOptions = useMemo(() => [
        { value: '', label: 'Все отделы' },
        ...destinations.map((item) => ({ value: String(item.id), label: item.title })),
        ...(destinationFilter.withNone ? [{ value: DESTINATION_NONE, label: 'Без отдела' }] : []),
    ], [destinations, destinationFilter.withNone]);
    const peopleOptions = useMemo(() => assigneeOptions(summary ? summary.assignees : []), [summary]);
    const typeOptions = useMemo(() => {
        const list = destinations.flatMap((item) => (item.types || []).map((type) => ({
            value: String(type.id), label: type.title, groupLabel: item.title })));
        return [{ value: '', label: 'Все типы' }, ...list];
    }, [destinations]);
    const cityOptions = useMemo(() => [
        { value: '', label: 'Все города' },
        ...((summary && summary.cities) || []).map((city) => ({ value: city, label: city })),
    ], [summary]);
    const setFilter = (key) => (value) => setFilters((prev) => ({ ...prev, [key]: value || '' }));
    const filtered = activeFilterCount(filters) > 0;
    const hiddenPicked = moreFilterCount(filters);
    const total = strip[0].count;
    const emptyTitle = filtered || search ? 'Ничего не нашлось'
        : total === 0 || !stage ? 'Запросов пока нет'
            : stage === STAGE_OPEN ? 'Открытых запросов нет' : 'В этом статусе запросов нет';
    const resetFilters = () => {
        setFilters(EMPTY_REQUEST_FILTERS);
        setQuery('');
        setSearch('');
    };

    const stageMenuItems = menu ? (stages || []).filter((item) => !item.hidden || item.value === menu.request.stage).map((item) => ({
        key: item.value,
        label: item.label,
        checked: item.value === menu.request.stage,
        onSelect: () => changeStage(menu.request, item.value),
    })) : [];

    // Строка статусов стоит и над открытым запросом (владелец, 18.12.2026: «вот эту плашку оставить»): по ней —
    // назад к списку, сразу с выбранным статусом.
    const chooseStage = (value) => {
        setStage(value);
        if (open) closeRequest();
    };

    const listView = (
        <div className="space-y-3">
            {/* Фильтры — двумя рядами от края до края (владелец, 18.12.2026: «почему это не симметрично, нужно
                сделать красиво и аккуратно»). Первый ряд: поиск (тянется на свободное место), период, «Какие звонки»
                и отдел; второй: исполнитель, «Просроченные» и «Ещё фильтры» слева, порядок, выгрузка и «Обновить»
                справа. На телефоне фильтры — сеткой в две колонки. Остальные фильтры — по кнопке «Ещё фильтры». */}
            <div className="space-y-2">
                <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                    <label className="relative block min-w-0 sm:flex-1">
                        <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" aria-hidden="true" />
                        <input value={query} onChange={(event) => setQuery(event.target.value)}
                               placeholder="Номер, телефон, ID, текст" aria-label="Поиск запросов"
                               className="h-9 w-full rounded-xl bg-white pl-8 pr-8 text-[13px] text-slate-900 ring-1 ring-slate-200/70 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-500/70" />
                        {query && (
                            <button type="button" aria-label="Очистить поиск" onClick={() => setQuery('')}
                                    className="absolute right-2 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600">
                                <X size={14} />
                            </button>
                        )}
                    </label>
                    {full && (
                        <div className="grid grid-cols-2 gap-2 sm:flex sm:shrink-0 sm:items-center">
                            <div className="min-w-0 [&>div>button]:w-full sm:[&>div>button]:w-auto">
                                {/* День и точное время, «от этого до этого» (18.12.2026) — RequestPeriodPicker. */}
                                <RequestPeriodPicker value={{ from: filters.from, to: filters.to, fromTime: filters.fromTime, toTime: filters.toTime }}
                                                     max={almatyToday()} presets={periodOptions()}
                                                     onChange={({ from, to, fromTime, toTime }) => setFilters((prev) => ({
                                                         ...prev, from: from || '', to: to || '', fromTime: fromTime || '', toTime: toTime || '' }))} />
                            </div>
                            {/* Входящие и исходящие звонки (18.12.2026) — фильтром, без деления раздела. */}
                            {directions && (
                                <div className="col-span-2 min-w-0 sm:col-span-1">
                                    <IosSegmented value={filters.direction} options={DIRECTION_FILTERS} ariaLabel="Какие звонки" className="h-9"
                                                  onChange={(value) => setFilters((prev) => ({ ...prev, direction: value || '' }))} />
                                </div>
                            )}
                            {destinationFilter.shown && (
                                <CustomSelect variant="ios" value={filters.destinationId} onChange={setFilter('destinationId')}
                                              options={destinationOptions} className="col-span-2 min-w-0 sm:col-span-1 sm:w-44" ariaLabel="Отдел-получатель" />
                            )}
                        </div>
                    )}
                </div>
                <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                    {full && (
                        <div className="grid grid-cols-2 gap-2 sm:flex sm:items-center">
                            {staff && (
                                <CustomSelect variant="ios" searchable value={filters.assignee} onChange={setFilter('assignee')}
                                              options={peopleOptions} className="col-span-2 min-w-0 sm:col-span-1 sm:w-48" ariaLabel="Исполнитель" />
                            )}
                            <button type="button" aria-pressed={Boolean(filters.overdue)}
                                    onClick={() => setFilters((prev) => ({ ...prev, overdue: !prev.overdue }))}
                                    className={`inline-flex h-9 items-center justify-center gap-1.5 rounded-xl px-3 text-[13px] font-medium ring-1 ring-inset transition active:scale-[0.98] ${
                                        filters.overdue ? 'bg-rose-50 text-rose-700 ring-rose-200' : 'bg-white text-slate-600 ring-slate-200/70 hover:bg-slate-50'}`}>
                                <AlarmClock size={14} aria-hidden="true" /> Просроченные
                            </button>
                            <button type="button" aria-expanded={moreOpen} onClick={() => setMoreOpen((prev) => !prev)}
                                    className={`inline-flex h-9 items-center justify-center gap-1.5 rounded-xl px-3 text-[13px] font-medium ring-1 ring-inset transition active:scale-[0.98] ${
                                        moreOpen || hiddenPicked ? 'bg-blue-50 text-blue-700 ring-blue-200' : 'bg-white text-slate-600 ring-slate-200/70 hover:bg-slate-50'}`}>
                                <SlidersHorizontal size={14} aria-hidden="true" /> Ещё фильтры
                                {hiddenPicked > 0 && <span className="tabular-nums">· {hiddenPicked}</span>}
                            </button>
                            {filtered && (
                                <button type="button" onClick={() => setFilters(EMPTY_REQUEST_FILTERS)}
                                        className="justify-self-start rounded-lg px-2 py-1.5 text-[12.5px] font-medium text-blue-600 transition hover:bg-blue-50">
                                    Сбросить
                                </button>
                            )}
                        </div>
                    )}
                    <div className="flex w-full items-center gap-2 sm:ml-auto sm:w-auto">
                        {full && (
                            <CustomSelect variant="ios" value={sort} onChange={(value) => setSort(value || REQUEST_SORT_CREATED)}
                                          options={REQUEST_SORTS} className="min-w-0 flex-1 sm:w-48 sm:flex-none" ariaLabel="Порядок строк" />
                        )}
                        {/* Выгрузка списком (17.12.2026, для главы ООЗ) — с теми же фильтрами и поиском. */}
                        {canExport && full && (
                            <button type="button" onClick={exportList} disabled={exporting} title="Выгрузить в Excel с этими фильтрами"
                                    className="inline-flex h-9 shrink-0 items-center gap-1.5 rounded-xl bg-white px-3 text-[13px] font-medium text-slate-700 ring-1 ring-slate-200/70 transition hover:bg-slate-50 disabled:opacity-60">
                                {exporting ? <Loader2 size={14} className="animate-spin" /> : <Download size={14} />} Выгрузить
                            </button>
                        )}
                        <button type="button" onClick={() => load()} disabled={loading} aria-label="Обновить список" title="Обновить"
                                className="ml-auto grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-white text-slate-500 ring-1 ring-slate-200/70 transition hover:text-slate-700 disabled:opacity-60">
                            <RefreshCw size={14} className={loading ? 'animate-spin' : ''} />
                        </button>
                    </div>
                </div>
            </div>

            {full && moreOpen && (
                <div className="grid grid-cols-2 gap-2 sm:flex sm:flex-wrap sm:items-center">
                    {typeOptions.length > 1 && (
                        <CustomSelect variant="ios" searchable value={filters.typeId} onChange={setFilter('typeId')}
                                      options={typeOptions} className="min-w-0 sm:w-52" ariaLabel="Тип запроса" />
                    )}
                    {cityOptions.length > 1 && (
                        <CustomSelect variant="ios" searchable value={filters.city} onChange={setFilter('city')}
                                      options={cityOptions} className="min-w-0 sm:w-44" ariaLabel="Город" />
                    )}
                    {staff && authors.length > 1 && (
                        <CustomSelect variant="ios" searchable value={filters.authorId} onChange={setFilter('authorId')}
                                      options={authorOptions} className="min-w-0 sm:w-48" ariaLabel="Автор" />
                    )}
                    {categoryOptions.length > 1 && (
                        <CustomSelect variant="ios" searchable value={filters.categoryId} onChange={setFilter('categoryId')}
                                      options={categoryOptions} className="min-w-0 sm:w-56" ariaLabel="Причина" />
                    )}
                    <CustomSelect variant="ios" value={filters.kind} onChange={setFilter('kind')}
                                  options={KIND_FILTERS} className="min-w-0 sm:w-40" ariaLabel="Кто обращался" />
                    {/* Источник (18.12.2026): из звонка или из чата Тез. Только у сервера, который его
                        понимает: старый молча пропустил бы фильтр и показал бы все запросы под ним. */}
                    {sourceFilter && (
                        <CustomSelect variant="ios" value={filters.source} onChange={setFilter('source')}
                                      options={sourceFilterOptions(sources)} className="min-w-0 sm:w-40" ariaLabel="Источник" />
                    )}
                </div>
            )}

            {failed && !rows && (
                <div className={iosCard}>
                    <EmptyState title={failed}>
                        <button type="button" onClick={() => load()} className={`${iosBtnSecondary} mt-4`}>Повторить</button>
                    </EmptyState>
                </div>
            )}
            {!failed && !rows && <Spinner text="Загружаем запросы…" />}
            {rows && !rows.length && (
                <div className={iosCard}>
                    <EmptyState icon={Inbox} title={emptyTitle}
                                text={emptyTitle !== 'Запросов пока нет' ? '' : staff
                                    ? 'Запросы появятся, когда операторы создадут их из карточки звонка.'
                                    : 'Запрос в другой отдел создаётся из карточки звонка в iCORE Phone.'}>
                        {(filtered || search) && (
                            <button type="button" onClick={resetFilters} className={`${iosBtnSecondary} mt-4`}>Сбросить фильтры</button>
                        )}
                    </EmptyState>
                </div>
            )}
            {rows?.length > 0 && (
                <div className={`${iosCard} overflow-hidden transition-opacity ${loading ? 'opacity-60' : ''}`} aria-busy={loading}>
                    <div className={`hidden border-b border-slate-100 px-4 py-2 text-[12px] font-medium text-slate-400 md:grid md:gap-x-4 ${staff ? COLUMNS_STAFF : COLUMNS_OWN}`}>
                        <span>Запрос</span>
                        <span>Тип, отдел и текст</span>
                        <span>Клиент</span>
                        {staff && <span>Автор и исполнитель</span>}
                        <span>Статус и срок</span>
                    </div>
                    <div className="divide-y divide-slate-100">
                        {rows.map((request) => (
                            <RequestRow key={request.id} request={request} userId={userId} staff={staff} canMove={canMove}
                                        onOpen={openRequest} onOpenMenu={openMenu} onTake={take} taking={taking === request.id}
                                        now={nowMs} />
                        ))}
                    </div>
                </div>
            )}
            {rows?.length > 0 && hasMore && (
                <button type="button" onClick={more} disabled={moreBusy || loading} className={`${iosBtnSecondary} mx-auto flex items-center gap-1.5`}>
                    {moreBusy && <Loader2 size={13} className="animate-spin" />}
                    Показать ещё{left > 0 ? ` · ${left}` : ''}
                </button>
            )}
        </div>
    );

    return (
        <div ref={rootRef} className="space-y-3">
            <StageStrip items={strip} value={stage} onChange={chooseStage} />
            {/* Запрос открывается на месте списка, а не окном поверх (владелец, 18.12.2026): слева задача и
                переписка, справа вся информация; «‹ Запросы» возвращает к списку там же, где его читали. */}
            <SwapView viewKey={open ? `request:${open.id}` : 'list'} direction={open ? 1 : -1}>
                {open ? (
                    <RequestFrame>
                        <Thread key={open.id} api={api} requestId={open.id} variant="page" onBack={closeRequest}
                                onChanged={onThreadChanged} toast={toast} limits={limits} userId={userId} stages={stages}
                                initialPanel={open.panel || null} categories={categories}
                                onOpenRequest={(id) => openPage({ id: Number(id), subtitle: '' })}
                                onLeft={() => { closeRequest(); loadRef.current(!busyRef.current); }} />
                    </RequestFrame>
                ) : listView}
            </SwapView>
            <IosMenuPopover open={Boolean(menu)} anchor={menu?.anchor} items={stageMenuItems} label="Статус запроса"
                            onClose={() => setMenu(null)} />
        </div>
    );
}
