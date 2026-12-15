import React, { Suspense, useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { BarChart3, ExternalLink, Loader2, Palette, Play, RotateCw, Users } from 'lucide-react';
import lazyWithRetry from '../../utils/lazyWithRetry';
import { IosModal } from '../ui/ios';
import { DEFAULT_CHAT_THEME, chatThemeStyle, useChatTheme, usePortalDark, useThemeMenus, wallpaperAllowed } from '../wazzup/chatThemes';
import { useChatWallpaper } from '../wazzup/chatWallpaper';
import { ShiftStatusButton } from '../wazzup/ShiftStatusMenu';
import SyntonyAccessSheet from './SyntonyAccessSheet';
import SyntonyDriverWindow from './SyntonyDriverWindow';
import SyntonyWindow from './SyntonyWindow';
import { SCOPE_INBOX, SCOPE_PHONE, SECTIONS, forgetLinkedChat, readLinkedChat } from './syntonyRules';
import { directionLabel, onShift, shiftView } from './inboxRules';
import './syntony.css';

/* «Аналитика» (IC-3) — свой код, грузится при первом открытии: оператору окна он не нужен. */
const SyntonyOpAnalytics = lazyWithRetry(() => import('./SyntonyOpAnalytics'));
// Аналитика — только у «Чатов Syntony»: она про чаты отдела продаж (владелец 02.12.2026).
const ANALYTICS_SECTION = 'syntony_chats';
/* «Чаты Syntony» — свой экран iCORE (IC-358, владелец 04.12.2026: «свой экран + ответ окном
   Syntony»): список, вкладки, переписка и перевод — наши, ответ — окном Syntony этого чата,
   листом поверх экрана. Пока пилот — только учёткам с флагом syntony_inbox из профиля
   (владелец портала и СВ СЗоВ, с 08.12.2026 — и два чат-менеджера СЗоВ), остальным — прежнее окно.
   С 10.12.2026 экран выключен у всех — только окно Syntony (App.jsx: SYNTONY_NATIVE_INBOX), а
   статус чат-менеджера остаётся над ним (canShift).
   «Заявки Syntony» — всегда окно. */
const NATIVE_SECTION = 'syntony_chats';
const SyntonyInbox = lazyWithRetry(() => import('./SyntonyInbox.jsx'));
/* «Кастомизация» — то же окно, что в «Архивных чатах» (владелец 07.12.2026: «можно ли добавить
   возможность ставить обои как и в чатах оп, то есть кастомизация… перенести полностью»): тема
   окна, своя картинка на фоне и её вид. Настройка у человека одна на оба раздела. Код окна
   грузится по первому наведению на кнопку. */
const loadCustomizeSheet = () => import('../wazzup/ChatCustomizeSheet');
const ChatCustomizeSheet = lazyWithRetry(loadCustomizeSheet);

/*
 * Разделы «Чаты Syntony» и «Заявки Syntony».
 *
 * «Чаты Syntony» с 04.12.2026 — свой экран iCORE (SyntonyInbox, IC-358): вкладки и счётчики как у
 * оператора Syntony, переписка, «Уведомления», перевод черновика; ответ — окном Syntony этого чата
 * листом поверх экрана (windowSheet ниже), там же — по кнопке статуса — Syntony целиком.
 * «Заявки Syntony» — по-прежнему окно Syntony во всю высоту страницы (ТЗ Syntony от 09.11.2026,
 * задача 3); всё, что ниже сказано про окно в разделе, — про него.
 *
 * ОДИН ХОЗЯИН НА ОБА РАЗДЕЛА, И ОКНА НЕ ЗАКРЫВАЮТСЯ ПРИ УХОДЕ В ДРУГОЙ РАЗДЕЛ. Открытое
 * окно остаётся в дереве спрятанным (display: none), пока человек ходит по порталу:
 * вернулся — тот же открытый чат и недописанный ответ, без новой ссылки и новой
 * загрузки. Иначе каждый заход в «Вики» за справкой сбрасывал бы оператору окно. Так же
 * в портале живёт фрейм «Журнала оценок». Ссылку при этом просим, как и требует ТЗ,
 * только при открытии окна — возвращение к уже открытому открытием не является.
 *
 * Над окном — одна тонкая строка: название раздела, «Открыть заново» (ТЗ, задача 5:
 * окно само пишет «Откройте окно заново» через 8 часов и когда связь сняли), «Аналитика»
 * и, у супер-админа, «Доступ». В «Чатах Syntony» слева, рядом с названием, — статус
 * чат-менеджера (ставится здесь и уходит в Syntony, 08.12.2026; с 10.12.2026 и над окном).
 * У своего экрана чатов вместо «Открыть заново» справа «Окно Syntony» и «Кастомизация»
 * (тема и обои окна, как в «Архивных чатах», 07.12.2026).
 *
 * «АНАЛИТИКА» (IC-3, владелец 02.12.2026: «в разделе чаты синтони, слева от кнопки доступ
 * сделать кнопку аналитика, она будет для ОП… доступы пусть будут как и были с аналитикой в
 * чатах ОП»). Кнопка — у «Чатов Syntony», тем, кому открыта «Аналитика» «Чатов ОП»; показатели
 * встают на место окна, а окно остаётся открытым под ними: вернулся — тот же чат и недописанный
 * ответ. Кому окно не открыто, а аналитика открыта (глава ОП, СВ не из списка доступа), раздел
 * показывает только её — без окна и без переключателя.
 *
 * ВЫСОТА — БЕЗ ПРОЦЕНТОВ. На компьютере раздел берёт всю высоту контента (h-full), на
 * телефоне оболочка высоту у контента снимает, и раздел растягивает flex (syntony.css).
 * Поэтому окно стоит в своей области абсолютно: так ему не нужна «определённая» высота
 * родителя, и оно одинаково занимает её в обоих случаях.
 */

const barButton = 'inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full px-3 text-[12.5px] font-semibold transition active:scale-[0.97]';
// Выбранное — мягкой голубой заливкой, как отметки на сайте, а не чёрным.
const barSelected = 'bg-blue-50 text-blue-700 ring-1 ring-blue-200';

/* Мой статус в Syntony — в строке раздела, как у оператора в самой Syntony. Менять его можно
   только в Syntony (ключ iCORE статусы читает, но не ставит), поэтому нажатие открывает окно
   Syntony целиком — там переключатель статуса. Пока статуса не знаем — просто «Окно Syntony». */
/* Окно Syntony целиком — чаты и заявки так, как в самой Syntony. Статус с 08.12.2026 меняется не
   здесь, а кнопкой слева вверху раздела (ShiftControl). */
const WindowButton = ({ onClick }) => (
    <button type="button" onClick={onClick} data-testid="syntony-window-button"
        title="Открыть окно Syntony: чаты и заявки, как в самой Syntony"
        className={`${barButton} text-slate-600 hover:bg-slate-100`}>
        <ExternalLink size={14} aria-hidden="true" />
        <span className="hidden sm:inline">Окно Syntony</span>
    </button>
);

/*
 * Статус чат-менеджера — слева вверху раздела, на сайте, а не в окне Syntony (владелец
 * 08.12.2026: «он будет в левом верхнем углу на сайте а не в окне синтони, чтобы не перегружать
 * айфрейм»). Не на смене — «Начать смену» (ставит «Активный»); на смене — та же кнопка с меню,
 * что у «Чатов ОП» (ShiftStatusButton): статусы Syntony и «Завершить смену» («Не в сети»). Каждый
 * выбор сервер записывает и отправляет в Syntony (syntony_inbox/status.py).
 */
const ShiftControl = ({ shift, current, onChoose, onClearError }) => {
    if (onShift(current, shift.offline)) {
        return (
            <ShiftStatusButton statuses={shift.statuses} logoutKey={shift.offline} logoutLabel="Завершить смену"
                current={current} receivedAt={shift.receivedAt} pending={shift.pending}
                statusError={shift.error} onPick={onChoose} onClearError={onClearError}
                menuId="syntony-shift-menu" align="left" />
        );
    }
    return (
        <>
            <button type="button" onClick={() => onChoose(shift.start)} disabled={shift.pending || !shift.loaded}
                data-testid="syntony-shift-start"
                className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-full bg-blue-500 px-3.5 text-[12.5px] font-semibold text-white shadow-sm transition hover:bg-blue-600 active:scale-[0.97] disabled:opacity-60">
                {shift.pending ? <Loader2 size={13} className="animate-spin" aria-hidden="true" /> : <Play size={13} aria-hidden="true" />}
                Начать смену
            </button>
            {shift.error && (
                <span role="alert" className="hidden max-w-[300px] truncate text-[12.5px] text-rose-600 md:inline" title={shift.error}>
                    {shift.error}
                </span>
            )}
        </>
    );
};

/* enabled — кнопка нужна этой учётке: отмеченным владельцем чат-менеджерам (syntony_inbox/status.py,
   enabled_for) и с 10.12.2026 верификаторам ОП (у них «Занят» так и подписан — подписи присылает
   сервер). До ответа сервера её нет — у остальных она не мелькает. */
const SHIFT_IDLE = Object.freeze({
    loaded: false, enabled: false, statuses: [], start: 'available', offline: 'offline', current: null,
    receivedAt: 0, pending: false, error: '', syntony: null, syntonyAt: '',
});
/* Над окном Syntony статус сверяем раз в 30 секунд: его меняют и в самом окне, а списка чатов,
   который приносил «я в Syntony» своему экрану, там нет. Тот же шаг, что у отправки статусов. */
const SHIFT_POLL_MS = 30000;

const inboxFallback = (
    <div className="flex h-full min-h-[240px] items-center justify-center gap-2 text-sm text-slate-500">
        <Loader2 size={15} className="animate-spin" aria-hidden="true" /> Загрузка чатов…
    </div>
);

const analyticsFallback = (
    <div className="flex h-full min-h-[240px] items-center justify-center gap-2 text-sm text-slate-500">
        <Loader2 size={15} className="animate-spin" aria-hidden="true" /> Загрузка аналитики…
    </div>
);

const SyntonySection = ({
    sectionKey, hidden, apiBaseUrl, withAccessTokenHeader, showToast, canManage, canWindow = true,
    analyticsOpen = false, onAnalytics, onAccess, registerReload,
    userId = null, onOpenWindow, canInbox = false, canShift = false, isAdmin = false, userName = '',
    inboxDirection = '', analyticsAllowed: analyticsGranted = false,
}) => {
    const section = SECTIONS[sectionKey];
    const native = sectionKey === NATIVE_SECTION && canInbox;
    /* «Аналитика» — показатели менеджеров отдела продаж (IC-3): у чатов СЗоВ своего экрана её нет.
       Без окна (раздел только ради аналитики) направления нет — аналитика как была. */
    const analyticsAllowed = analyticsGranted && !(native && canWindow && inboxDirection === 'szov');
    // Открытый вариант своего экрана — подписью в строке раздела («Чаты Syntony · СЗоВ»).
    const variant = native && canWindow ? directionLabel(inboxDirection) : '';
    const [me, setMe] = useState(null);
    const [meAt, setMeAt] = useState(null);
    const rememberMe = useCallback((value, at) => { setMe(value); setMeAt(at); }, []);

    /* Статус чат-менеджера (ShiftControl): с сервера при каждом возвращении в раздел и по выбору.
       Остаётся и над окном Syntony, когда своего экрана нет (владелец 10.12.2026: «пусть статусы у
       чат менеджеров останется»); нужна ли кнопка учётке, решает сервер (enabled). */
    const shiftOn = sectionKey === NATIVE_SECTION && canShift && canWindow;
    const [shift, setShift] = useState(SHIFT_IDLE);
    const shiftUrl = `${apiBaseUrl}/api/syntony/inbox/status`;
    const applyShift = useCallback((data, { error = '' } = {}) => setShift((value) => ({
        loaded: true,
        // Сервер без этого поля (до 08.12.2026) отдавал кнопку всем учёткам экрана.
        enabled: data?.enabled !== false,
        statuses: Array.isArray(data?.statuses) ? data.statuses : [],
        start: data?.start || 'available',
        offline: data?.offline || 'offline',
        current: data?.current || null,
        receivedAt: Date.now(),
        pending: false,
        error: error || data?.problem || '',
        // Статус в самой Syntony приносит только GET (сервер с 10.12.2026); ответ на выбор — без него.
        ...(data && typeof data === 'object' && 'syntony' in data
            ? { syntony: data.syntony || null, syntonyAt: data.generated_at || '' }
            : { syntony: value.syntony, syntonyAt: value.syntonyAt }),
    })), []);
    // Опрос — только у тех, кому кнопка нужна: остальным сервер уже ответил «не нужна».
    const shiftEnabled = useRef(false);
    useEffect(() => { shiftEnabled.current = shift.enabled; }, [shift.enabled]);
    const shiftPolled = shiftOn && !native;
    useEffect(() => {
        if (!shiftOn || hidden) return undefined;
        let alive = true;
        const load = () => axios.get(shiftUrl, { headers: withAccessTokenHeader ? withAccessTokenHeader() : {}, timeout: 20000 })
            .then(({ data }) => { if (alive) applyShift(data, { error: '' }); })
            .catch(() => { if (alive) setShift((value) => ({ ...value, loaded: true })); });
        load();
        if (!shiftPolled) return () => { alive = false; };
        const again = () => {
            if (shiftEnabled.current && document.visibilityState === 'visible') load();
        };
        const timer = setInterval(again, SHIFT_POLL_MS);
        document.addEventListener('visibilitychange', again);
        return () => {
            alive = false;
            clearInterval(timer);
            document.removeEventListener('visibilitychange', again);
        };
    }, [shiftOn, shiftPolled, hidden, shiftUrl, withAccessTokenHeader, applyShift]);
    const chooseShift = useCallback(async (key) => {
        setShift((value) => ({ ...value, pending: true, error: '' }));
        try {
            const { data } = await axios.post(shiftUrl, { status: key },
                { headers: withAccessTokenHeader ? withAccessTokenHeader() : {}, timeout: 20000 });
            applyShift(data);
        } catch (failure) {
            const closed = failure?.response?.data?.code === 'SYNTONY_STATUS_NOT_ENABLED';
            setShift((value) => ({ ...value, pending: false, enabled: closed ? false : value.enabled,
                error: closed ? '' : failure?.response?.data?.error || 'Не удалось сменить статус. Попробуйте ещё раз.' }));
        }
    }, [shiftUrl, withAccessTokenHeader, applyShift]);
    const clearShiftError = useCallback(() => setShift((value) => ({ ...value, error: '' })), []);
    // Статус в самой Syntony: у своего экрана — из списка чатов (раз в 15 с), над её окном — из опроса выше.
    const shiftCurrent = shiftView({ ours: shift.current, syntony: native ? me?.status : shift.syntony,
        syntonyAt: native ? meAt : shift.syntonyAt, statuses: shift.statuses });
    const windowRef = useRef(null);
    useEffect(() => {
        if (!canWindow) return undefined;
        return registerReload(sectionKey, () => windowRef.current?.reload());
    }, [registerReload, sectionKey, canWindow]);
    const showAnalytics = analyticsAllowed && (analyticsOpen || !canWindow);
    // Раз открытая аналитика остаётся в дереве спрятанной, как окно: вернулся — тот же период и отбор.
    const [analyticsMounted, setAnalyticsMounted] = useState(false);
    useEffect(() => { if (showAnalytics) setAnalyticsMounted(true); }, [showAnalytics]);
    /* «Открыть заново» над окном — только пока окно открыто: тогда она отвечает на его
       собственное «Откройте окно заново». В ошибке ту же кнопку несёт само сообщение, и
       вторая рядом была бы повтором. */
    const [phase, setPhase] = useState('loading');

    /* Тема и обои — у своего экрана чатов, пока он на экране (не под аналитикой), как в
       «Архивных чатах»: те же хуки и та же настройка человека. Раздел носит класс их окна
       (wz-workspace) — по нему темы красят и строку раздела. В тёмном режиме портала окно и так
       тёмное: там тем и обоев нет. */
    const inbox = native && canWindow;
    const inboxShown = inbox && !showAnalytics;
    const portalDark = usePortalDark();
    const chatTheme = useChatTheme(inbox ? userId ?? null : null);
    const themed = inboxShown && !portalDark && chatTheme.applied.id !== DEFAULT_CHAT_THEME;
    // Меню, что рисуются в портал, тема красит меткой на body — только пока раздел на экране:
    // спрятанный раздел живёт в дереве, и чужие меню перекрашивать не должен.
    useThemeMenus(themed && !hidden ? chatTheme.applied.id : null);
    const wallpaper = useChatWallpaper(inbox && !portalDark && wallpaperAllowed(userId) ? userId ?? null : null,
        { apiBaseUrl, headers: withAccessTokenHeader });
    const wallpaperShown = inboxShown && !portalDark && Boolean(wallpaper.wallpaper && wallpaper.url);
    const customizable = inboxShown && !portalDark && (chatTheme.themes.length > 1 || wallpaper.mayUpload
        || Boolean(wallpaper.wallpaper) || isAdmin);
    /* Превью в окне — копия полотна переписки тех же пропорций: размер берём в момент открытия.
       Окно остаётся смонтированным после первого открытия — иначе закрытию нечем было бы сыграть. */
    const chatPane = useRef(null);
    const [customize, setCustomize] = useState({ open: false, mounted: false, pane: null });
    const openCustomize = () => {
        const box = chatPane.current?.getBoundingClientRect();
        setCustomize({ open: true, mounted: true, pane: box && box.width > 200 && box.height > 200
            ? { width: Math.round(box.width), height: Math.round(box.height) } : null });
    };
    const closeCustomize = useCallback(() => setCustomize((current) => ({ ...current, open: false })), []);

    return (
        <section
            className={`syntony-section ${inbox ? 'wz-workspace' : ''} flex h-full min-h-0 flex-col bg-white`}
            style={{ ...(hidden ? { display: 'none' } : {}), ...(themed ? chatThemeStyle(chatTheme.applied) : {}) }}
            data-chat-theme={themed ? chatTheme.applied.id : undefined}
            data-chat-wallpaper={wallpaperShown ? '' : undefined}
            aria-hidden={hidden || undefined}
            // По этой отметке syntony.css растягивает на телефоне только видимый раздел:
            // спрятанное окно не должно менять раскладку чужого раздела.
            data-active={hidden ? undefined : ''}
            data-testid={`syntony-section-${section.scope}`}
        >
            {/* Слева на компьютере — запас под кнопку сворачивания сайдбара: она выступает
                за его край на 16 px и легла бы на название. */}
            <header className="syntony-bar flex h-12 shrink-0 items-center justify-between gap-3 border-b border-slate-200/70 bg-white px-4 sm:pl-8">
                <div className="flex min-w-0 items-center gap-3">
                    <h1 className="min-w-0 truncate text-[15px] font-semibold text-slate-900">
                        {section.title}
                        {variant && <span className="font-medium text-slate-400"> · {variant}</span>}
                    </h1>
                    {shiftOn && shift.enabled && (
                        <ShiftControl shift={shift} current={shiftCurrent} onChoose={chooseShift}
                            onClearError={clearShiftError} />
                    )}
                </div>
                <div className="flex shrink-0 items-center gap-1">
                    {canWindow && native && !showAnalytics && (
                        <WindowButton onClick={() => onOpenWindow?.({ phones: [], title: 'Окно Syntony',
                            subtitle: 'Чаты и заявки — как в самой Syntony' })} />
                    )}
                    {customizable && (
                        <button type="button" onClick={openCustomize}
                            onPointerEnter={() => loadCustomizeSheet().catch(() => {})}
                            onFocus={() => loadCustomizeSheet().catch(() => {})}
                            aria-haspopup="dialog" aria-expanded={customize.open} aria-label="Кастомизация"
                            title="Тема окна чатов и обои"
                            className={`${barButton} text-slate-600 hover:bg-slate-100`}>
                            <Palette size={14} aria-hidden="true" />
                            {/* На телефоне — только значок: строка одна. */}
                            <span className="hidden sm:inline">Кастомизация</span>
                        </button>
                    )}
                    {canWindow && !native && !showAnalytics && phase === 'ready' && (
                        <button type="button" onClick={() => windowRef.current?.reload()}
                            title="Запросить новую ссылку и открыть окно заново" aria-label="Открыть заново"
                            className={`${barButton} text-slate-500 hover:bg-slate-100 hover:text-slate-700`}>
                            <RotateCw size={14} aria-hidden="true" />
                            {/* На телефоне — только значок: строка одна, и ей не во что переноситься. */}
                            <span className="hidden sm:inline">Открыть заново</span>
                        </button>
                    )}
                    {/* Слева от «Доступа» (владелец 02.12.2026). Нажата — показатели на месте окна,
                        второе нажатие возвращает к окну. Без окна переключать не на что: та же
                        таблетка без кнопки говорит, что открыто. */}
                    {analyticsAllowed && (canWindow ? (
                        <button type="button" onClick={onAnalytics} aria-pressed={showAnalytics} aria-label="Аналитика"
                            title={showAnalytics ? 'Вернуться к окну чатов' : 'Показатели менеджеров отдела продаж'}
                            className={`${barButton} ${showAnalytics ? barSelected : 'text-slate-600 hover:bg-slate-100'}`}>
                            <BarChart3 size={14} aria-hidden="true" />
                            {/* На телефоне — только значок, как у «Открыть заново»: строка одна. */}
                            <span className="hidden sm:inline">Аналитика</span>
                        </button>
                    ) : (
                        <span className={`${barButton} ${barSelected} active:scale-100`}>
                            <BarChart3 size={14} aria-hidden="true" /> Аналитика
                        </span>
                    ))}
                    {canManage && (
                        <button type="button" onClick={onAccess}
                            className={`${barButton} bg-slate-100 text-slate-600 hover:bg-slate-200`}>
                            <Users size={14} aria-hidden="true" /> Доступ
                        </button>
                    )}
                </div>
            </header>
            {/* Доска заявок уже 768 px не помещается (ТЗ): на узком экране область
                прокручивается вбок, а окно остаётся нужной ширины. Под аналитикой окно
                прячется, но живёт: фрейм не перезагружается. */}
            {canWindow && native && (
                <div className="relative min-h-0 flex-1 overflow-hidden" style={showAnalytics ? { display: 'none' } : undefined}>
                    <div className="absolute inset-0">
                        <Suspense fallback={inboxFallback}>
                            <SyntonyInbox
                                apiBaseUrl={apiBaseUrl}
                                withAccessTokenHeader={withAccessTokenHeader}
                                showToast={showToast}
                                active={!hidden && !showAnalytics}
                                userId={userId}
                                onMe={rememberMe}
                                onOpenWindow={onOpenWindow}
                                wallpaper={wallpaperShown ? wallpaper : null}
                                paneRef={chatPane}
                                direction={inboxDirection}
                            />
                        </Suspense>
                    </div>
                </div>
            )}
            {canWindow && !native && (
                <div className={`relative min-h-0 flex-1 ${section.minWidth ? 'overflow-x-auto overflow-y-hidden' : 'overflow-hidden'}`}
                    style={showAnalytics ? { display: 'none' } : undefined}>
                    <div className="absolute inset-y-0 left-0 w-full" style={section.minWidth ? { minWidth: section.minWidth } : undefined}>
                        <SyntonyWindow
                            ref={windowRef}
                            apiBaseUrl={apiBaseUrl}
                            withAccessTokenHeader={withAccessTokenHeader}
                            scope={section.scope}
                            manager={canManage}
                            title={section.title}
                            onPhase={setPhase}
                            guard
                        />
                    </div>
                </div>
            )}
            {analyticsAllowed && (showAnalytics || analyticsMounted) && (
                <div className="relative min-h-0 flex-1" style={showAnalytics ? undefined : { display: 'none' }}>
                    <div className="absolute inset-0">
                        <Suspense fallback={analyticsFallback}>
                            <SyntonyOpAnalytics
                                apiBaseUrl={apiBaseUrl}
                                withAccessTokenHeader={withAccessTokenHeader}
                                showToast={showToast}
                            />
                        </Suspense>
                    </div>
                </div>
            )}
            {customize.mounted && (
                <Suspense fallback={null}>
                    <ChatCustomizeSheet open={customize.open} onClose={closeCustomize} pane={customize.pane}
                        themes={chatTheme.themes} selectedTheme={chatTheme.selected} onChooseTheme={chatTheme.choose}
                        wallpaper={wallpaper} admin={isAdmin} author={userName} />
                </Suspense>
            )}
        </section>
    );
};

const SyntonyView = ({
    active = null, apiBaseUrl, withAccessTokenHeader, showToast, canManage = false, currentUserId = null,
    canWindow = true, canAnalytics = false, canInbox = false, canShift = false, isAdmin = false, userName = '',
    inboxDirection = '',
    canLeads = true,
}) => {
    /* Без окна в разделе только аналитика «Чатов Syntony»: «Заявки» без окна были бы пустыми.
       «Заявки» — ещё и по своему флагу (08.12.2026: чат-менеджерам СЗоВ их нет). */
    const allowed = useCallback((key) => Boolean(SECTIONS[key])
        && ((canWindow && (key !== 'syntony_leads' || canLeads)) || key === ANALYTICS_SECTION),
    [canWindow, canLeads]);
    const current = allowed(active) ? active : null;
    // Какие окна уже открывали: они остаются жить, пока человек в портале.
    const [opened, setOpened] = useState(() => (current ? [current] : []));
    useEffect(() => {
        if (!current) return;
        setOpened((list) => (list.includes(current) ? list : [...list, current]));
    }, [current]);

    const [accessOpen, setAccessOpen] = useState(false);
    // Аналитика открыта поверх окна — до второго нажатия, и после ухода в другой раздел тоже.
    const [analyticsOpen, setAnalyticsOpen] = useState(false);
    /* Окно Syntony листом поверх «Чатов Syntony»: чат водителя (по номеру) — ответить, взять,
       завершить; без номера — «Чаты» Syntony целиком (там же статус). Каждое открытие — новая
       одноразовая ссылка: лист закрыли — окна нет. */
    const [windowSheet, setWindowSheet] = useState(null);
    const openWindow = useCallback((sheet) => {
        setWindowSheet({ ...sheet, key: `${Date.now()}` });
    }, []);
    /* Чат по ссылке из уведомления об отказе ИИ (?view=syntony_chats&syntony_chat=…): переписка водителя
       листом поверх раздела, в каком бы парке сети она ни шла. Адрес чистим сразу — обновление
       страницы не должно открывать её снова. */
    const [linkedChat, setLinkedChat] = useState(() => readLinkedChat());
    useEffect(() => { forgetLinkedChat(); }, []);
    const reloaders = useRef({});
    const registerReload = useCallback((key, reload) => {
        reloaders.current[key] = reload;
        return () => { delete reloaders.current[key]; };
    }, []);

    /* Свою строку в списке меняли (добавили себя, сменили почту, сняли) — открытые окна
       просят ссылку заново: ответ Syntony теперь будет другим. */
    const closeAccess = useCallback((selfChanged) => {
        setAccessOpen(false);
        if (selfChanged === true) Object.values(reloaders.current).forEach((reload) => reload());
    }, []);

    const shown = (current && !opened.includes(current) ? [...opened, current] : opened).filter(allowed);

    return (
        <>
            {shown.map((key) => (
                <SyntonySection
                    key={key}
                    sectionKey={key}
                    hidden={key !== current}
                    apiBaseUrl={apiBaseUrl}
                    withAccessTokenHeader={withAccessTokenHeader}
                    showToast={showToast}
                    canManage={canManage}
                    canWindow={canWindow}
                    analyticsAllowed={canAnalytics && key === ANALYTICS_SECTION}
                    analyticsOpen={analyticsOpen}
                    onAnalytics={() => setAnalyticsOpen((open) => !open)}
                    onAccess={() => setAccessOpen(true)}
                    registerReload={registerReload}
                    userId={currentUserId}
                    onOpenWindow={openWindow}
                    canInbox={canInbox}
                    canShift={canShift}
                    isAdmin={isAdmin}
                    userName={userName}
                    inboxDirection={inboxDirection}
                />
            ))}
            {canWindow && canInbox && (
                <IosModal
                    open={Boolean(windowSheet)}
                    onClose={() => setWindowSheet(null)}
                    title={windowSheet?.title || 'Окно Syntony'}
                    subtitle={windowSheet?.subtitle || null}
                    maxWidth="max-w-5xl"
                    /* Тело — фрейм во всю площадь, без полей, как у переписки водителя в «Чатах ОП».
                       thin-scroll — как у всех окон портала (страж test_thin_scroll). */
                    bodyClassName="thin-scroll min-h-0 flex-1 overflow-hidden bg-white sm:h-[min(820px,84vh)] sm:flex-none"
                >
                    {windowSheet && (
                        <SyntonyWindow
                            key={windowSheet.key}
                            apiBaseUrl={apiBaseUrl}
                            withAccessTokenHeader={withAccessTokenHeader}
                            scope={windowSheet.phones?.length ? SCOPE_PHONE : SCOPE_INBOX}
                            phones={windowSheet.phones?.length ? windowSheet.phones : null}
                            manager={canManage}
                            title={windowSheet.title ? `${windowSheet.title} в Syntony` : 'Окно Syntony'}
                        />
                    )}
                </IosModal>
            )}
            {canWindow && (
                <SyntonyDriverWindow
                    open={Boolean(linkedChat)}
                    onClose={() => setLinkedChat('')}
                    conversation={linkedChat}
                    manager={canManage}
                    apiBaseUrl={apiBaseUrl}
                    withAccessTokenHeader={withAccessTokenHeader}
                />
            )}
            {canManage && (
                <SyntonyAccessSheet
                    open={accessOpen}
                    onClose={closeAccess}
                    apiBaseUrl={apiBaseUrl}
                    withAccessTokenHeader={withAccessTokenHeader}
                    showToast={showToast}
                    currentUserId={currentUserId}
                />
            )}
        </>
    );
};

export default SyntonyView;
