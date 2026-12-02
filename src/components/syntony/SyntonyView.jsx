import React, { Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { BarChart3, Loader2, RotateCw, Users } from 'lucide-react';
import lazyWithRetry from '../../utils/lazyWithRetry';
import SyntonyAccessSheet from './SyntonyAccessSheet';
import SyntonyWindow from './SyntonyWindow';
import { SECTIONS } from './syntonyRules';
import './syntony.css';

/* «Аналитика» (IC-3) — свой код, грузится при первом открытии: оператору окна он не нужен. */
const SyntonyOpAnalytics = lazyWithRetry(() => import('./SyntonyOpAnalytics'));
// Аналитика — только у «Чатов Syntony»: она про чаты отдела продаж (владелец 02.12.2026).
const ANALYTICS_SECTION = 'syntony_chats';

/*
 * Разделы «Чаты Syntony» и «Заявки Syntony» — окна Syntony во всю высоту страницы
 * (ТЗ Syntony от 09.11.2026, задача 3).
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
 * и, у супер-админа, «Доступ».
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

const analyticsFallback = (
    <div className="flex h-full min-h-[240px] items-center justify-center gap-2 text-sm text-slate-500">
        <Loader2 size={15} className="animate-spin" aria-hidden="true" /> Загрузка аналитики…
    </div>
);

const SyntonySection = ({
    sectionKey, hidden, apiBaseUrl, withAccessTokenHeader, showToast, canManage, canWindow = true,
    analyticsAllowed = false, analyticsOpen = false, onAnalytics, onAccess, registerReload,
}) => {
    const section = SECTIONS[sectionKey];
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

    return (
        <section
            className="syntony-section flex h-full min-h-0 flex-col bg-white"
            style={hidden ? { display: 'none' } : undefined}
            aria-hidden={hidden || undefined}
            // По этой отметке syntony.css растягивает на телефоне только видимый раздел:
            // спрятанное окно не должно менять раскладку чужого раздела.
            data-active={hidden ? undefined : ''}
            data-testid={`syntony-section-${section.scope}`}
        >
            {/* Слева на компьютере — запас под кнопку сворачивания сайдбара: она выступает
                за его край на 16 px и легла бы на название. */}
            <header className="syntony-bar flex h-12 shrink-0 items-center justify-between gap-3 border-b border-slate-200/70 bg-white px-4 sm:pl-8">
                <h1 className="min-w-0 truncate text-[15px] font-semibold text-slate-900">{section.title}</h1>
                <div className="flex shrink-0 items-center gap-1">
                    {canWindow && !showAnalytics && phase === 'ready' && (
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
            {canWindow && (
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
        </section>
    );
};

const SyntonyView = ({
    active = null, apiBaseUrl, withAccessTokenHeader, showToast, canManage = false, currentUserId = null,
    canWindow = true, canAnalytics = false,
}) => {
    // Без окна в разделе только аналитика «Чатов Syntony»: «Заявки» без окна были бы пустыми.
    const allowed = useCallback((key) => Boolean(SECTIONS[key]) && (canWindow || key === ANALYTICS_SECTION),
        [canWindow]);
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
                />
            ))}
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
