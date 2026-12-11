import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { Send, UserPlus } from 'lucide-react';
import { APPLE_FONT, IosHint, IosSegmented, iosCard } from '../ui/ios';
import BaseTab from './BaseTab';
import BoardTab from './BoardTab';
import CardSheet from './CardSheet';
import ChatsTab from './ChatsTab';
import DeskTab from './DeskTab';
import GroupsTab from './GroupsTab';
import NotifyPanel from './NotifyPanel';
import NonlinearTab from './NonlinearTab';
import ReportsTab from './ReportsTab';
import RequestsTab from './RequestsTab';
import SettingsTab from './SettingsTab';
import UploadTab from './UploadTab';
import { HH_RESUME_PARAM, errorOf, hhResumeFromSearch, hiringTabs } from './hiringMeta';
import { Loading } from './hiringUi';
import { NL_RESUME_PARAM, NL_VACANCY_PARAM, idFromSearch } from './nonlinearMeta';

/*
 * Раздел «Воронка найма» (#404): рабочий стол рекрутера и канбан-воронка найма.
 *
 * Вкладки — по правам (hiring/access.py):
 *   Рабочий стол   рекрутеры и руководитель рекрутинга: план найма, задачи на сегодня,
 *                  моя воронка, моя мотивация;
 *   Воронка        канбан-доска — всем, кому раздел открыт: тренер читает всю воронку, а действует
 *                  только в своих группах (владелец 19.11.2026); руководитель отдела видит своих;
 *   Чаты           переписка с кандидатами в WhatsApp найма «как в Чатах ОП» (владелец 19.11.2026):
 *                  рекрутеры и руководитель рекрутинга, ответ уходит через сервис на шлюзе;
 *   База hh        поиск по базе резюме hh.kz (владелец 25.11.2026): кандидаты вакансии по баллу ИИ, «Взять в работу»
 *                  (контакты рекрутер открывает на hh сам, карточку заводит мост); поиск настраивает руководитель;
 *   Нелинейные     нелинейные вакансии (владелец 07.12.2026): вакансии специалистов и руководителей строками, резюме
 *                  кандидатов с путём по шагам, статистика отчёта рекрутера и выгрузки в Excel; вкладку открывает HRD
 *                  или суперадмин; ссылки ?view=hiring&nl_vacancy=<id> и &nl_resume=<id>;
 *   Группы         группы на обучение с вместимостью — тренер ведёт свои, руководитель рекрутинга —
 *                  все (владелец 18.11.2026); у тренера это первая вкладка;
 *   Отчёты         дашборд и отчёты: руководителю целиком, рекрутеру — по себе; тренеру их нет —
 *                  там цифры рекрутеров;
 *   Загрузки       база контактов файлом и партии — руководитель рекрутинга;
 *   Настройки      рекрутеры, источники, вакансии, причины, план найма, интеграции.
 *
 * «Уведомления» (IC-373, владелец 11.12.2026) — не вкладка, а кнопка-самолётик Telegram в углу шапки за чертой после
 * вкладок, как шестерёнка «Кадров» (владелец 19.11.2026: настройки — «отдельной кнопкой в углу», на месте содержимого
 * вкладки). Не колокольчик: на телефоне прямо над ней висит колокол портала, два колокола рядом путают; не шестерёнка:
 * у руководителя рядом вкладка «Настройки» раздела.
 * рекрутер выбирает, о новых откликах каких источников ему писать в Telegram, и смотрит или скачивает QR анкеты.
 * Нажат — ни одна вкладка не выбрана, панель на месте её содержимого; вкладка или ещё нажатие — обратно.
 *
 * Карточка кандидата — одно окно на весь раздел (CardSheet): открывается с доски, с рабочего
 * стола, из отчёта и по ссылке ?view=hiring&card=<id> (колокол, Telegram). Резюме «Базы hh» — по ссылке
 * ?view=hiring&hh_resume=<id> (вкладка «База hh» сразу с этим резюме).
 */

const TAB_STORAGE_KEY = 'hiring.tab';
const CARD_QUERY_PARAM = 'card';
const REQUEST_QUERY_PARAM = 'hr_request';

const HOW_IT_WORKS =
    'Контакты и отклики из всех источников попадают в общий пул. «Взять в работу» закрепляет карточку за одним '
    + 'рекрутером — другие её не видят и не двигают. Карточка идёт по этапам до «Отработал 7 дней»: смены считаются из '
    + 'статусов работы сами, на седьмой найм закрывается и мотивация засчитывается рекрутеру, на десятой кандидат '
    + 'попадает ещё и в «Отработал 10 дней» — засчитывается тренеру группы. Без касаний месяц — карточка сама '
    + 'возвращается в пул.';

const TAB_META = {
    desk: { label: 'Рабочий стол', short: 'Стол', subtitle: 'План найма, задачи на сегодня, моя воронка и мотивация' },
    requests: { label: 'Заявки', short: 'Заявки', subtitle: 'Заявки на найм: согласование и план найма' },
    board: { label: 'Воронка', short: 'Воронка', subtitle: 'Канбан-доска: общий пул и карточки по этапам', hint: HOW_IT_WORKS },
    chats: { label: 'Чаты', short: 'Чаты', subtitle: 'Переписка с кандидатами в WhatsApp найма' },
    nonlinear: { label: 'Нелинейные вакансии', short: 'Нелинейные', subtitle: 'Вакансии специалистов и руководителей: резюме, путь кандидатов, отчёт' },
    base: { label: 'База hh', short: 'База', subtitle: 'Кандидаты из базы резюме hh.kz с баллом ИИ по портрету сотрудника' },
    groups: { label: 'Группы', short: 'Группы', subtitle: 'Группы на обучение: старт, вместимость и свободные места' },
    reports: { label: 'Отчёты', short: 'Отчёты', subtitle: 'Отчёт за день, дашборд воронки, рекрутеры, источники, мотивация' },
    upload: { label: 'Загрузки', short: 'Загрузки', subtitle: 'База контактов файлом и партии загрузок' },
    settings: { label: 'Настройки', short: 'Настройки', subtitle: 'Рекрутеры, источники, вакансии, причины, план и интеграции' },
};
const NOTIFY_META = { subtitle: 'Уведомления в Telegram о новых откликах и QR анкеты' };
// Кнопка «Уведомлений» в углу шапки — круглая, как шестерёнка «Кадров».
const CORNER_BUTTON = 'h-9 w-9 shrink-0 place-items-center rounded-full transition active:scale-95';

const tabLabel = ({ label, short }, count = 0) => {
    const text = short === label ? label : (
        <>
            <span className="sm:hidden">{short}</span>
            <span className="hidden sm:inline">{label}</span>
        </>
    );
    if (!count) return text;
    // «Ждут ответа» — оранжевым счётчиком, как в меню «Чатов ОП».
    return (
        <span className="inline-flex items-center gap-1.5">
            {text}
            <span className="rounded-full bg-orange-600 px-1.5 text-[11px] font-semibold leading-[18px] text-white">{count > 99 ? '99+' : count}</span>
        </span>
    );
};

const SUMMARY_POLL_MS = 30000;

const readStoredTab = () => {
    try {
        return window.localStorage.getItem(TAB_STORAGE_KEY) || '';
    } catch (storageError) {
        return '';
    }
};

const cardFromLocation = () => {
    try {
        const value = new URLSearchParams(window.location.search).get(CARD_QUERY_PARAM);
        return value && /^\d+$/.test(value) ? Number(value) : null;
    } catch (error) {
        return null;
    }
};

/* Заявка на найм по ссылке ?view=hiring&hr_request=<id> (Telegram о просрочке SLA): вкладка «Заявки» с её карточкой. Не «request»: эту метку снимает «Оплата счетов». */
const requestFromLocation = () => {
    try {
        const value = new URLSearchParams(window.location.search).get(REQUEST_QUERY_PARAM);
        return value && /^\d+$/.test(value) ? Number(value) : null;
    } catch (error) {
        return null;
    }
};

const resumeFromLocation = () => {
    try {
        return hhResumeFromSearch(window.location.search);
    } catch (error) {
        return null;
    }
};

/** Метка открытого окна в адресе (карточка, резюме «Базы hh»): replaceState — открытые окна не история браузера. */
const writeParam = (name, value) => {
    try {
        const url = new URL(window.location.href);
        if (value) url.searchParams.set(name, String(value));
        else url.searchParams.delete(name);
        if (url.toString() !== window.location.href) window.history.replaceState(window.history.state, '', url.toString());
    } catch (error) {
        // Адрес не обновился — окно всё равно открыто.
    }
};

const HiringView = ({ apiBaseUrl, withAccessTokenHeader, showToast, focusRequest = null }) => {
    const toastRef = useRef(showToast);
    useEffect(() => { toastRef.current = showToast; }, [showToast]);
    const toast = useCallback((...args) => toastRef.current?.(...args), []);
    const headersRef = useRef(withAccessTokenHeader);
    useEffect(() => { headersRef.current = withAccessTokenHeader; }, [withAccessTokenHeader]);

    const api = useMemo(() => {
        const url = (path) => `${apiBaseUrl}/api/hiring${path}`;
        // Заголовки сливаются, а не подменяются: иначе свой Content-Type у загрузки файла стёр бы
        // авторизацию (Authorization / X-Auth-Transport), и запрос жил бы только на cookie.
        const config = (extra = {}) => {
            const { headers: own = {}, ...rest } = extra || {};
            return { headers: { ...(headersRef.current ? headersRef.current() : {}), ...own }, ...rest };
        };
        return {
            get: (path, params) => axios.get(url(path), config({ params })),
            post: (path, body, extra) => axios.post(url(path), body || {}, config(extra)),
            put: (path, body) => axios.put(url(path), body || {}, config()),
            patch: (path, body) => axios.patch(url(path), body || {}, config()),
            delete: (path) => axios.delete(url(path), config()),
            blob: (path, params) => axios.get(url(path), config({ params, responseType: 'blob' })),
            // Живой канал окна «Чаты» читается fetch'ем (sseClient.js) — ему нужны адрес и те же заголовки входа.
            streamUrl: url,
            headers: () => (headersRef.current ? headersRef.current() : {}),
        };
    }, [apiBaseUrl]);

    const [boot, setBoot] = useState(null);
    const [error, setError] = useState('');
    // Ссылки «Нелинейных вакансий» (владелец 07.12.2026: «У каждой вакансии и у каждого резюме должна быть ссылка»):
    // раздел открывается сразу на вакансии или на резюме.
    const [nlFocus, setNlFocus] = useState(() => {
        try {
            const search = window.location.search;
            const vacancyId = idFromSearch(search, NL_VACANCY_PARAM);
            const resumeId = idFromSearch(search, NL_RESUME_PARAM);
            return vacancyId || resumeId ? { vacancyId, resumeId } : null;
        } catch (locationError) {
            return null;
        }
    });
    // Ссылка на резюме «Базы hh» открывает раздел сразу на этой вкладке, ссылка на заявку — на «Заявках».
    const [tab, setTab] = useState(() => (nlFocus ? 'nonlinear' : resumeFromLocation() ? 'base'
        : requestFromLocation() ? 'requests' : readStoredTab()));
    const [openCardId, setOpenCardId] = useState(cardFromLocation);
    // Заявка на найм, которую надо открыть: из адреса, из колокола или из месячной задачи.
    const [requestFocus, setRequestFocus] = useState(requestFromLocation);
    const [openResumeId, setOpenResumeId] = useState(resumeFromLocation);
    // Перетаскивание на доске открывает карточку сразу с выбранным переходом.
    const [openMove, setOpenMove] = useState(null);
    // «Позвонить» со стола или с доски: звонок уже ушёл в iCore Phone, карточка открывается с окном результата.
    const [openCall, setOpenCall] = useState(false);
    // «Перенести» на доске (владелец 24.11.2026): карточка открывается сразу с окном переноса даты.
    const [openReschedule, setOpenReschedule] = useState(false);
    // Растёт после любого изменения карточки — вкладки перечитывают свои списки.
    const [version, setVersion] = useState(0);
    // «Уведомления» открыты на месте вкладки (кнопка в углу шапки).
    const [notifyShown, setNotifyShown] = useState(false);

    const reloadBoot = useCallback(() => api.get('')
        .then(({ data }) => { setBoot(data); return data; })
        .catch((requestError) => { setError(errorOf(requestError, 'Раздел не открылся — попробуйте обновить страницу')); }), [api]);

    useEffect(() => {
        let alive = true;
        api.get('')
            .then(({ data }) => { if (alive) setBoot(data); })
            .catch((requestError) => { if (alive) setError(errorOf(requestError, 'Раздел не открылся — попробуйте обновить страницу')); });
        return () => { alive = false; };
    }, [api]);

    // Переход из колокола: карточка кандидата по номеру или заявка на найм (вкладка «Заявки»).
    useEffect(() => {
        if (focusRequest?.cardId) setOpenCardId(Number(focusRequest.cardId));
        if (focusRequest?.requestId) {
            setRequestFocus(Number(focusRequest.requestId));
            setTab('requests');
            setNotifyShown(false);
        }
    }, [focusRequest]);
    const requestFocusConsumed = useCallback(() => {
        setRequestFocus(null);
        writeParam(REQUEST_QUERY_PARAM, null);
    }, []);
    const openRequest = useCallback((id) => {
        setRequestFocus(Number(id) || null);
        setTab('requests');
        setNotifyShown(false);
    }, []);

    useEffect(() => { writeParam(CARD_QUERY_PARAM, openCardId); }, [openCardId]);
    useEffect(() => { writeParam(HH_RESUME_PARAM, openResumeId); }, [openResumeId]);

    const caps = boot?.capabilities || {};
    // Набор и порядок вкладок по правам — hiringTabs (тренеру «Группы» первой, отчётов у тренера нет).
    const tabs = useMemo(() => hiringTabs(caps), [caps]);
    // Вкладки «База hh» по правам нет — ссылка на резюме ничего не откроет, метку из адреса убрать.
    useEffect(() => { if (boot && !tabs.includes('base')) setOpenResumeId(null); }, [boot, tabs]);
    // Метки «Нелинейных вакансий» в адресе: открытая вакансия и резюме. Вкладки нет (сервер старый, доступа нет) — убрать.
    const setNlVacancyParam = useCallback((id) => writeParam(NL_VACANCY_PARAM, id), []);
    const setNlResumeParam = useCallback((id) => writeParam(NL_RESUME_PARAM, id), []);
    const nlFocusConsumed = useCallback(() => setNlFocus(null), []);
    useEffect(() => {
        if (boot && !tabs.includes('nonlinear')) {
            setNlFocus(null);
            writeParam(NL_VACANCY_PARAM, null);
            writeParam(NL_RESUME_PARAM, null);
        }
    }, [boot, tabs]);
    // Сколько чатов ждут ответа — на вкладке «Чаты», раз в 30 секунд (одна лёгкая выборка).
    const [waitingChats, setWaitingChats] = useState(0);
    const chatsTab = tabs.includes('chats');
    useEffect(() => {
        if (!chatsTab) return undefined;
        let alive = true;
        let timer = null;
        const tick = () => {
            const hidden = typeof document !== 'undefined' && document.visibilityState === 'hidden';
            (hidden ? Promise.resolve() : api.get('/wa/chats/summary').then(({ data }) => {
                if (alive) setWaitingChats(Number(data.waiting_chats) || 0);
            }).catch(() => {})).finally(() => { if (alive) timer = setTimeout(tick, SUMMARY_POLL_MS); });
        };
        tick();
        return () => { alive = false; clearTimeout(timer); };
    }, [api, chatsTab, version]);
    // Отбивку о новых откликах в пуле включает тот, кто пул видит (hiring/access.can_see_pool): рекрутер и руководитель.
    const canNotify = Boolean(caps.pool);
    const showNotify = canNotify && notifyShown;
    // «Уведомления» открыты — ни одна вкладка не выбрана, их панель на месте содержимого вкладки.
    const active = showNotify ? null : (tabs.includes(tab) ? tab : tabs[0]);
    const chooseTab = (value) => {
        setTab(value);
        setNotifyShown(false);
        // Ушли с «Базы hh» — окно резюме закрылось вместе с вкладкой, его метка в адресе не нужна.
        if (value !== 'base') setOpenResumeId(null);
        // То же у «Нелинейных вакансий»: вкладка снова откроется списком.
        if (value !== 'nonlinear') {
            writeParam(NL_VACANCY_PARAM, null);
            writeParam(NL_RESUME_PARAM, null);
        }
        try {
            window.localStorage.setItem(TAB_STORAGE_KEY, value);
        } catch (storageError) {
            // Приватное окно: вкладка просто не запомнится.
        }
    };

    const onChanged = useCallback(() => setVersion((n) => n + 1), []);
    const openCard = useCallback((id, options) => {
        setOpenMove(options?.move || null);
        setOpenCall(Boolean(options?.call));
        setOpenReschedule(Boolean(options?.reschedule));
        setOpenCardId(Number(id) || null);
    }, []);
    const moveConsumed = useCallback(() => setOpenMove(null), []);
    const callConsumed = useCallback(() => setOpenCall(false), []);
    const rescheduleConsumed = useCallback(() => setOpenReschedule(false), []);
    // «WhatsApp» в карточке и на столе — переписка в окне «Чаты», а не WhatsApp Web (владелец 20.11.2026:
    // «при нажатии на ватсап … полноценный чат, мб просто переход на чаты»). Окно само спросит у сервера адрес чата.
    const [chatFocus, setChatFocus] = useState(null);
    const focusConsumed = useCallback(() => setChatFocus(null), []);
    const openChat = (id) => {
        setOpenCardId(null);
        setOpenMove(null);
        setOpenCall(false);
        setOpenReschedule(false);
        setChatFocus({ cardId: Number(id) });
        chooseTab('chats');
    };

    // Доска — на всю ширину экрана (владелец 30.10.2026: на большом мониторе видеть все этапы), остальные
    // вкладки — в обычной ширине раздела. «Чаты» — на весь экран (23.11.2026: «убрав внешний контейнер, который создаёт
    // отдельный внешний скролл для всей страницы»): класс hiring-screen-chats снимает отступы и прокрутку страницы
    // (hiringChats.css), прокручиваются только список чатов и лента.
    const current = active;
    const wide = ['board', 'chats'].includes(current);
    const shell = (children) => (
        <div className={`relative mx-auto min-h-screen w-full ${wide ? 'max-w-none' : 'max-w-[1600px]'} bg-gray-50 px-3 py-4 sm:px-5 sm:py-6 md:min-h-0${
            boot && current === 'chats' ? ' hiring-screen-chats' : ''}`}
             style={{ fontFamily: APPLE_FONT }}>
            {children}
        </div>
    );

    if (error && !boot) return shell(<div className={`${iosCard} p-6 text-center text-[13.5px] text-slate-600`}>{error}</div>);
    if (!boot) return shell(<Loading text="Открываем раздел…" />);

    const meta = showNotify ? NOTIFY_META : (TAB_META[active] || TAB_META.board);
    const shared = { api, toast, boot, caps, onOpenCard: openCard, version, onChanged, reloadBoot };
    const onOpenChat = tabs.includes('chats') ? openChat : undefined;
    // На компьютере — в правом углу за чертой после вкладок, на телефоне — в строке заголовка: в ряду вкладок он ушёл бы
    // на свою строку или спрятал бы крайнюю вкладку за край полосы (как шестерёнка «Кадров»).
    const notifyButton = (display) => (
        <button type="button" onClick={() => setNotifyShown((shown) => !shown)} title="Уведомления в Telegram"
                aria-label="Уведомления в Telegram" aria-pressed={showNotify} data-hiring-notify-button
                className={`${display} ${CORNER_BUTTON} ${showNotify
                    ? 'bg-blue-50 text-blue-600 ring-1 ring-blue-200' : 'bg-slate-100 text-slate-600 hover:bg-slate-200 hover:text-slate-800'}`}>
            <Send size={16} />
        </button>
    );
    return shell(
        <>
            <header className="mb-4 flex flex-wrap items-center justify-between gap-x-4 gap-y-3">
                <div className="flex w-full min-w-0 items-center gap-3 sm:w-auto">
                    {/* Плитка сплошным цветом, без градиента (владелец 27.10.2026). */}
                    <span className="grid h-12 w-12 shrink-0 place-items-center rounded-[14px] bg-blue-600 text-white shadow-sm">
                        <UserPlus size={24} strokeWidth={2} />
                    </span>
                    <div className="min-w-0 grow basis-0">
                        <h1 className="flex items-center gap-1.5 text-[22px] font-bold leading-tight tracking-tight text-slate-900">
                            Воронка найма
                            {meta.hint && <IosHint text={meta.hint} label="Как это работает" />}
                        </h1>
                        <p className="mt-0.5 truncate text-[13px] text-slate-500">
                            {meta.subtitle}{boot.me?.scope_label ? ` · ${boot.me.scope_label}` : ''}
                        </p>
                    </div>
                    {canNotify && notifyButton('grid sm:hidden')}
                </div>
                {(tabs.length > 1 || canNotify) && (
                    <div className="flex min-w-0 max-w-full items-center gap-2">
                        {tabs.length > 1 && (
                            <div className="hiring-tabs -mx-1 min-w-0 max-w-full overflow-x-auto px-1 [scrollbar-width:none]">
                                <IosSegmented value={active || ''} onChange={chooseTab} ariaLabel="Вкладка раздела"
                                              options={tabs.map((value) => ({
                                                  value,
                                                  label: tabLabel(TAB_META[value], value === 'chats' ? waitingChats
                                                      : value === 'requests' ? Number(caps.requests_waiting) || 0 : 0),
                                              }))} />
                            </div>
                        )}
                        {canNotify && tabs.length > 1 && <span aria-hidden="true" className="mx-1 hidden h-6 w-px bg-slate-200 sm:block" />}
                        {canNotify && notifyButton('hidden sm:grid')}
                    </div>
                )}
            </header>
            {active === 'desk' && <DeskTab {...shared} onOpenChat={onOpenChat} onOpenRequest={caps.requests ? openRequest : undefined} />}
            {active === 'requests' && (
                <RequestsTab {...shared} focusRequestId={requestFocus} onFocusConsumed={requestFocusConsumed}
                             onChanged={() => { onChanged(); reloadBoot(); }} />
            )}
            {active === 'board' && <BoardTab {...shared} />}
            {active === 'nonlinear' && (
                <NonlinearTab {...shared} focusVacancyId={nlFocus?.vacancyId || null} focusResumeId={nlFocus?.resumeId || null}
                              onFocusConsumed={nlFocusConsumed} onVacancyOpen={setNlVacancyParam} onResumeOpen={setNlResumeParam} />
            )}
            {active === 'chats' && <ChatsTab {...shared} onWaiting={setWaitingChats} focus={chatFocus} onFocusConsumed={focusConsumed} />}
            {active === 'base' && <BaseTab {...shared} openId={openResumeId} onOpenId={setOpenResumeId} />}
            {active === 'groups' && <GroupsTab {...shared} />}
            {active === 'reports' && <ReportsTab {...shared} />}
            {active === 'upload' && <UploadTab {...shared} />}
            {active === 'settings' && <SettingsTab {...shared} onOpenRequest={caps.requests ? openRequest : undefined} />}
            {showNotify && <NotifyPanel api={api} toast={toast} boot={boot} />}
            <CardSheet
                api={api}
                toast={toast}
                boot={boot}
                reloadBoot={reloadBoot}
                caps={caps}
                cardId={openCardId}
                onClose={() => { setOpenCardId(null); setOpenMove(null); setOpenCall(false); setOpenReschedule(false); }}
                onChanged={onChanged}
                onOpenChat={onOpenChat}
                initialMove={openMove}
                onMoveConsumed={moveConsumed}
                initialCall={openCall}
                onCallConsumed={callConsumed}
                initialReschedule={openReschedule}
                onRescheduleConsumed={rescheduleConsumed}
            />
        </>,
    );
};

export default HiringView;
