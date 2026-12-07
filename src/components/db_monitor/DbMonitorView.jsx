import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ServerCog } from 'lucide-react';
import { APPLE_FONT, IosSegmented } from '../ui/ios';
import { useSheetState } from '../hr_office/hrUi';
import { EmptyState } from '../fixed_assets/fixedAssetsUi';
import DbOverview from './DbOverview';
import DbQueries from './DbQueries';
import DbLive from './DbLive';
import DbTables from './DbTables';
import DbQueryCard from './DbQueryCard';
import { DEFAULT_PERIOD, PERIODS, QUERY_PERIODS, createApi, sectionDeployed } from './dbMonitorMeta';

/*
 * «База данных» — раздел суперадмина (владелец 07.12.2026: «надо бы сделать раздел или что то ещё что бы
 * следить за всеми метриками бдшки, сколько запросов и т.д»).
 *
 *   Обзор    — что с базой сейчас и за период: запросы в секунду, их время, соединения, диск, размер;
 *   Запросы  — на что база тратит время: каждый запрос портала с долей, средним, вызовами и текстом;
 *   Сейчас   — сеансы в эту секунду: кто держит соединения (под портала), что выполняется, кто кого ждёт;
 *   Таблицы  — размеры, мёртвые строки, чтение целиком.
 *
 * Показатели снимает сборщик на воркере раз в минуту (db_monitor/sampler.py). Период — одной строкой над
 * содержимым и общий для «Обзора» и «Запросов»; «Месяц» у «Запросов» — неделя (разрез хранится 8 суток).
 * Вкладка и период — в адресе: обновление страницы их не теряет. Открытые вкладки остаются в дереве
 * (hidden) и не перечитываются при каждом переключении.
 */
const TAB_PARAM = 'db_tab';
const PERIOD_PARAM = 'db_period';
const TABS = [
    { value: 'overview', label: 'Обзор' },
    { value: 'queries', label: 'Запросы' },
    { value: 'live', label: 'Сейчас' },
    { value: 'tables', label: 'Таблицы' },
];
const TAB_WIDTH = 124;

const readParam = (name) => {
    try {
        return new URLSearchParams(window.location.search).get(name) || '';
    } catch {
        return '';
    }
};

const writeParam = (name, value) => {
    try {
        const url = new URL(window.location.href);
        if (value) url.searchParams.set(name, String(value));
        else url.searchParams.delete(name);
        window.history.replaceState(window.history.state, '', url.toString());
    } catch {
        // встроенное окно без адресной строки — просто не запоминаем
    }
};

export default function DbMonitorView({ apiBaseUrl, withAccessTokenHeader }) {
    const headersRef = useRef(withAccessTokenHeader);
    useEffect(() => { headersRef.current = withAccessTokenHeader; }, [withAccessTokenHeader]);
    const api = useMemo(() => createApi(apiBaseUrl, headersRef), [apiBaseUrl]);

    const [tab, setTab] = useState(() => (TABS.some((item) => item.value === readParam(TAB_PARAM)) ? readParam(TAB_PARAM) : 'overview'));
    const [period, setPeriod] = useState(() => (PERIODS.some((item) => item.value === readParam(PERIOD_PARAM)) ? readParam(PERIOD_PARAM) : DEFAULT_PERIOD));
    const [visited, setVisited] = useState(() => new Set([tab]));
    const [deployed, setDeployed] = useState(true);
    const [queryRef, keptQueryRef, openQuerySheet, closeQuerySheet, , queryToken] = useSheetState(null);

    useEffect(() => {
        let alive = true;
        sectionDeployed(api).then((answer) => { if (alive) setDeployed(answer); });
        return () => { alive = false; };
    }, [api]);

    const choose = useCallback((value) => {
        setTab(value);
        setVisited((prev) => (prev.has(value) ? prev : new Set(prev).add(value)));
        writeParam(TAB_PARAM, value === 'overview' ? '' : value);
    }, []);
    const choosePeriod = useCallback((value) => {
        setPeriod(value);
        writeParam(PERIOD_PARAM, value === DEFAULT_PERIOD ? '' : value);
    }, []);
    const showQueries = useCallback(() => choose('queries'), [choose]);
    const queryPeriod = period === '30d' ? '7d' : period;

    const shell = (children) => (
        <div className="relative mx-auto min-h-screen w-full max-w-[1800px] bg-gray-50 px-3 py-4 sm:px-6 sm:py-7 md:min-h-0"
             style={{ fontFamily: APPLE_FONT }}>
            <h1 className="mb-4 text-[28px] font-bold leading-[1.05] tracking-tight text-slate-900 sm:mb-5 sm:text-[34px]">База данных</h1>
            {children}
        </div>
    );

    if (!deployed) {
        return shell(
            <EmptyState icon={ServerCog} title="Раздел заработает после выкладки сервера">
                Экран уже на месте, а ручки показателей появятся с ближайшей выкладкой бэкенда.
            </EmptyState>,
        );
    }

    return shell(
        <>
            <div className="thin-scroll mb-4 overflow-x-auto">
                <div style={{ width: TABS.length * TAB_WIDTH, maxWidth: '100%', minWidth: 'min-content' }}>
                    <IosSegmented size="lg" slide value={tab} onChange={choose} options={TABS} ariaLabel="Вкладка раздела «База данных»" />
                </div>
            </div>

            {(tab === 'overview' || tab === 'queries') && (
                <div className="thin-scroll mb-5 overflow-x-auto">
                    <div style={{ minWidth: 'min-content', maxWidth: tab === 'overview' ? 460 : 380 }}>
                        <IosSegmented value={tab === 'queries' ? queryPeriod : period} onChange={choosePeriod}
                                      options={tab === 'queries' ? QUERY_PERIODS : PERIODS} ariaLabel="Период" />
                    </div>
                </div>
            )}

            {TABS.filter((item) => item.value === tab || visited.has(item.value)).map((item) => {
                const shown = item.value === tab;
                let body = null;
                if (item.value === 'overview') {
                    body = <DbOverview api={api} period={period} visible={shown} onOpenQuery={openQuerySheet} onShowQueries={showQueries} />;
                } else if (item.value === 'queries') {
                    body = <DbQueries api={api} period={queryPeriod} visible={shown} onOpenQuery={openQuerySheet} />;
                } else if (item.value === 'live') {
                    body = <DbLive api={api} visible={shown} />;
                } else if (item.value === 'tables') {
                    body = <DbTables api={api} visible={shown} />;
                }
                return (
                    <div key={item.value} hidden={!shown} className={shown ? 'motion-safe:animate-fade-in-soft' : ''}>
                        {body}
                    </div>
                );
            })}

            {keptQueryRef && (
                <DbQueryCard key={`query-${queryToken}`} open={Boolean(queryRef)} refId={keptQueryRef} api={api}
                             period={queryPeriod} onClose={closeQuerySheet} />
            )}
        </>,
    );
}
