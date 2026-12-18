/* Отчёты вкладки «Отчёт» раздела «Запросы КЦ» (владелец, 17–18.12.2026: «нужно доработать отчёты…
 * всё сделай аккуратно и удобно в стиле ios/macos»):
 *
 * «Тематика по городам» — для главы Тез КЦ: строки — причины деревом, сразу раскрытые до тем, под
 * заголовками «Водитель» / «Клиент»; колонки — «Всего» и города от частых к редким, «Город не
 * указан» последним. Тон ячейки — сколько обращений (четыре ступени одного цвета, легенда над
 * таблицей): крупные скопления видны сразу; доля темы в обращениях города — в подсказке ячейки.
 * Шапка, первая колонка и строка «Всего» закреплены — город и тема не теряются при прокрутке.
 *
 * «Реестр запросов» — для главы ООЗ: строка на запрос в колонках владельца — водитель или клиент
 * и его ID, отдел (без отдела-получателя — по ветке причины), категория, тематика, описание
 * оператора, статус и номер, город, дата и время отдельно. Исходящий звонок и запрос из чата Тез помечены, как в списке «Запросы». Строка открывает
 * сам запрос; та же таблица — в Excel.
 *
 * «Ошибки в категориях» — для главы Тез КЦ, тренинг операторов: каждое исправление причины от
 * ООЗ. По операторам — сколько и какая доля их запросов, частая ошибка; строка раскрывает все
 * ошибки оператора. Частые пары «выбрал → исправили на» — без общего начала пути: видно только
 * то, что отличается.
 *
 * Период, «Какие звонки» и выгрузка в Excel — общие, в шапке вкладки (ReportTab). При смене
 * периода прежние цифры остаются под полупрозрачностью, пока не придут новые, — без мигания.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowRight, ChevronDown, ChevronsDownUp, ChevronsUpDown, ClipboardList, MapPin, Tags } from 'lucide-react';

import InfoHint from '../common/InfoHint';
import { IosPager, IosSegmented, iosBtnGhost, iosBtnSecondary, iosCard, iosGroupLabel } from '../ui/ios';
import { ChatMark, DOT, WORD } from './RequestsList';
import {
    STAGE_TONES, cityColumns, cityTableRows, correctionsOf, errorText, fmtShare, fmtWhen, heatLevel, pageOf, parentIds,
    topicDiff,
} from './cardRules';
import { EmptyState, OutgoingMark, Spinner } from './ui';

const CITY_UNKNOWN = 'Город не указан';

/* Загрузка отчёта: первый раз — «Считаем…», дальше прежние цифры под полупрозрачностью, пока не
   пришли новые (смена периода не моргает пустым экраном). Ответ на устаревшие параметры отбрасывается. */
export function useReport(fetch, params, toast, failText) {
    const [data, setData] = useState(null);
    const [failed, setFailed] = useState('');
    const [loading, setLoading] = useState(false);
    const latest = useRef(0);
    const load = useCallback(async () => {
        const ticket = latest.current + 1;
        latest.current = ticket;
        setLoading(true);
        try {
            const { data: body } = await fetch(params);
            if (latest.current !== ticket) return;
            setData(body);
            setFailed('');
        } catch (error) {
            if (latest.current !== ticket) return;
            setFailed(errorText(error, failText));
            toast?.(errorText(error, failText), 'error');
        } finally {
            if (latest.current === ticket) setLoading(false);
        }
    }, [fetch, params, toast, failText]);
    useEffect(() => { load(); }, [load]);
    return { data, failed, loading, reload: load };
}

const Failed = ({ text, onRetry }) => (
    <div className={iosCard}>
        <EmptyState title={text}>
            <button type="button" onClick={onRetry} className={`${iosBtnSecondary} mt-4`}>Повторить</button>
        </EmptyState>
    </div>
);

/* Плитка итога: подпись, число (пропорциональными цифрами — это не столбец таблицы) и строка под ним.
   warn — число, которое требует внимания («Не заполнено»), красным. */
export const Tile = ({ label, value, sub = '', hint = '', warn = false }) => (
    <div className={`${iosCard} px-4 py-3`}>
        <div className="flex items-center text-[12px] text-slate-500">
            <span>{label}</span>
            {hint && <InfoHint side="left" className="ml-1.5 align-middle" text={hint} />}
        </div>
        <div className={`mt-1 text-[22px] font-semibold leading-tight ${warn ? 'text-rose-600' : 'text-slate-900'}`}>{value}</div>
        {sub && <div className="text-[12px] tabular-nums text-slate-500">{sub}</div>}
    </div>
);

// ─── «Тематика по городам» ───────────────────────────────────────────────────

/* Ступени тона ячейки (cardRules.heatLevel): один цвет от светлого к тёмному, текст остаётся тёмным. */
const HEAT_BG = ['', 'bg-blue-50', 'bg-blue-100', 'bg-blue-200', 'bg-blue-300'];
const CELL = 'border-b border-slate-100 px-3 py-2 text-right tabular-nums';
const STICKY_FIRST = 'sticky left-0 z-10 border-b border-r border-slate-100';

const HeatLegend = () => (
    <div className="flex items-center gap-1.5 text-[11.5px] text-slate-500" aria-label="Цвет ячейки — сколько обращений: чем темнее, тем больше">
        <span>Меньше</span>
        {HEAT_BG.slice(1).map((tone) => (
            <span key={tone} aria-hidden="true" className={`h-3 w-5 rounded-[4px] ring-1 ring-inset ring-blue-200/60 ${tone}`} />
        ))}
        <span>Больше</span>
    </div>
);

export function CityTable({ table, unit, collapsed, onToggle }) {
    const cities = cityColumns(table);
    const totals = useMemo(() => Object.fromEntries((table?.cities || []).map((item) => [item.city, item.count])), [table]);
    const rows = useMemo(() => cityTableRows(table?.tree, (id) => !collapsed.has(id)), [table, collapsed]);
    // Самое большое число среди тонированных ячеек — от него ступени тона (у раскрытой причины тона нет).
    const peak = useMemo(() => Math.max(0, ...rows.filter((row) => row.kind === 'topic' && !(row.hasChildren && row.open))
        .flatMap((row) => Object.entries(row.node.cities || {}).filter(([city]) => city).map(([, value]) => value))), [rows]);
    if (!table?.total) {
        return (
            <EmptyState icon={MapPin} title={unit === 'cards' ? 'За период заполненных обращений нет' : 'За период запросов нет'}
                        text="Выберите другой период или другие звонки." />
        );
    }
    const what = unit === 'cards' ? 'обращений' : 'запросов';
    const cityName = (city) => city || CITY_UNKNOWN;
    return (
        <div className="thin-scroll max-h-[calc(100vh-250px)] min-h-[320px] overflow-auto">
            <table className="w-full border-separate border-spacing-0 text-[13px]">
                <thead>
                    <tr className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                        <th className={`${STICKY_FIRST} top-0 z-30 w-[340px] min-w-[280px] bg-white px-4 py-2.5 text-left font-semibold`}>Тематика</th>
                        <th className="sticky top-0 z-20 border-b border-r border-slate-100 bg-white px-3 py-2.5 text-right font-semibold">Всего</th>
                        {cities.map((city) => (
                            <th key={city || 'none'} title={cityName(city)}
                                className={`sticky top-0 z-20 whitespace-nowrap border-b border-slate-100 bg-white px-3 py-2.5 text-right font-semibold ${city ? '' : 'text-slate-300'}`}>
                                {city || 'Не указан'}
                            </th>
                        ))}
                    </tr>
                </thead>
                <tbody>
                    {rows.map((row) => {
                        if (row.kind === 'section') {
                            return (
                                <tr key={row.key}>
                                    <td colSpan={cities.length + 2} className="border-b border-slate-100 bg-slate-50 px-0 py-1.5">
                                        <span className="sticky left-0 px-4 text-[11px] font-semibold uppercase tracking-wider text-slate-500">{row.label}</span>
                                    </td>
                                </tr>
                            );
                        }
                        const { node, depth, hasChildren, open } = row;
                        // Тон — у строк, которые видны без своих подтем: у раскрытой причины число — сумма строк под ней.
                        const shaded = !(hasChildren && open);
                        const strong = depth === 0;
                        return (
                            <tr key={row.key} className="group">
                                <td className={`${STICKY_FIRST} bg-white px-4 py-2 group-hover:bg-slate-50`}>
                                    <button type="button" disabled={!hasChildren} onClick={() => onToggle(node.id)}
                                            aria-expanded={hasChildren ? open : undefined}
                                            className="flex w-full min-w-0 items-center gap-1.5 text-left disabled:cursor-default"
                                            style={depth ? { paddingLeft: depth * 18 } : undefined}>
                                        {hasChildren
                                            ? <ChevronDown size={14} aria-hidden="true" className={`shrink-0 text-slate-400 transition-transform duration-200 ${open ? '' : '-rotate-90'}`} />
                                            : <span className="w-3.5 shrink-0" aria-hidden="true" />}
                                        <span className={`min-w-0 ${strong ? 'font-semibold text-slate-900' : hasChildren ? 'font-medium text-slate-800' : 'text-slate-700'}`}>
                                            {node.title}
                                        </span>
                                    </button>
                                </td>
                                <td className={`${CELL} border-r font-semibold text-slate-900 group-hover:bg-slate-50`}>{node.total}</td>
                                {cities.map((city) => {
                                    const value = node.cities?.[city] || 0;
                                    const level = shaded && city ? heatLevel(value, peak) : 0;
                                    const tone = !city ? 'text-slate-400' : level >= 4 ? 'font-semibold text-slate-900'
                                        : shaded ? 'text-slate-700' : 'font-medium text-slate-800';
                                    return (
                                        <td key={city || 'none'}
                                            title={value ? `${cityName(city)}: ${value} из ${totals[city] || 0} ${what} города — ${fmtShare(value, totals[city])}` : undefined}
                                            className={`${CELL} ${HEAT_BG[level]} ${tone} ${level ? '' : 'group-hover:bg-slate-50'}`}>
                                            {value || ''}
                                        </td>
                                    );
                                })}
                            </tr>
                        );
                    })}
                </tbody>
                <tfoot>
                    <tr className="font-semibold text-slate-900">
                        <td className="sticky bottom-0 left-0 z-30 border-r border-t border-slate-200 bg-slate-50 px-4 py-2.5">Всего</td>
                        <td className="sticky bottom-0 z-20 border-r border-t border-slate-200 bg-slate-50 px-3 py-2.5 text-right tabular-nums">{table.total}</td>
                        {cities.map((city) => (
                            <td key={city || 'none'} className={`sticky bottom-0 z-20 border-t border-slate-200 bg-slate-50 px-3 py-2.5 text-right tabular-nums ${city ? '' : 'text-slate-400'}`}>
                                {totals[city] || 0}
                            </td>
                        ))}
                    </tr>
                </tfoot>
            </table>
        </div>
    );
}

export function CitiesReport({ api, params, toast }) {
    const { data, failed, loading, reload } = useReport(api.reportCities, params, toast, 'Отчёт не собрался');
    const [unit, setUnit] = useState('cards');
    // Свёрнутые причины; по умолчанию раскрыто всё — тема видна сразу, без поиска по веткам.
    const [collapsed, setCollapsed] = useState(() => new Set());
    const table = data?.[unit];
    const branches = useMemo(() => parentIds(table?.tree), [table]);
    const allCollapsed = branches.length > 0 && branches.every((id) => collapsed.has(id));
    const toggle = useCallback((id) => setCollapsed((prev) => {
        const next = new Set(prev);
        if (next.has(id)) next.delete(id); else next.add(id);
        return next;
    }), []);

    if (failed && !data) return <Failed text={failed} onRetry={reload} />;
    if (!data) return <Spinner text="Считаем тематику по городам…" />;
    return (
        <section className={`space-y-2 transition-opacity ${loading ? 'opacity-60' : ''}`} aria-busy={loading}>
            <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
                <IosSegmented value={unit} onChange={setUnit} ariaLabel="Что считать"
                              options={[{ value: 'cards', label: 'Обращения', count: data.cards?.total || 0 },
                                  { value: 'requests', label: 'Запросы в отделы', count: data.requests?.total || 0 }]} />
                <InfoHint side="left" className="align-middle"
                          text="Обращения — заполненные карточки звонков, город — из карточки. Запросы — по своей причине, город — запроса. Число у причины с подтемами — обращения с любой её подтемой, без двойного счёта; обращение с двумя причинами входит в строки обеих. Цвет ячейки — сколько обращений: чем темнее, тем больше; какая это доля от обращений города — в подсказке над ячейкой." />
                <div className="flex flex-wrap items-center gap-3 sm:ml-auto">
                    <HeatLegend />
                    {branches.length > 0 && (
                        <button type="button" className={`${iosBtnGhost} h-8`}
                                onClick={() => setCollapsed(allCollapsed ? new Set() : new Set(branches))}>
                            {allCollapsed ? <ChevronsUpDown size={14} aria-hidden="true" /> : <ChevronsDownUp size={14} aria-hidden="true" />}
                            {allCollapsed ? 'Развернуть всё' : 'Свернуть всё'}
                        </button>
                    )}
                </div>
            </div>
            <div className={`${iosCard} overflow-hidden`}>
                {/* key — новая таблица при смене «что считать»: прокрутка начинается сверху. */}
                <CityTable key={unit} table={table} unit={unit} collapsed={collapsed} onToggle={toggle} />
            </div>
            {table?.unknown > 0 && (
                <p className="px-1 text-[12px] text-slate-500">
                    Без причины в справочнике: {table.unknown} — запросы до 17.12.2026 или со скрытой причиной.
                </p>
            )}
        </section>
    );
}

// ─── «Реестр запросов» ───────────────────────────────────────────────────────

const REGISTRY_PAGE = 50;
// Наименьшие ширины — так, чтобы реестр с «Телефоном» помещался в окно владельца (≈1680 CSS px при 90 %,
// 18.12.2026): иначе «Время» уходило за правый край. Шире окно — колонки с fr растут.
const REGISTRY_COLUMNS = 'grid-cols-[140px_128px_minmax(90px,0.5fr)_minmax(130px,0.8fr)_minmax(160px,1fr)_minmax(180px,1.7fr)_minmax(184px,0.75fr)_52px_minmax(96px,0.55fr)_84px_48px]';

const Stage = ({ item }) => {
    const tone = STAGE_TONES[item.stage];
    return (
        <span className="flex min-w-0 items-center gap-1.5">
            <span aria-hidden="true" className={`h-2 w-2 shrink-0 rounded-full ${DOT[tone] || 'bg-slate-300'}`} />
            <span className={`min-w-0 truncate font-medium ${WORD[tone] || 'text-slate-700'}`}>{item.stage_label}</span>
        </span>
    );
};

const fmtDay = (iso) => (iso ? iso.split('-').reverse().join('.') : '');

/* Строка реестра: ID в Тез — ссылкой в админку (строку при этом не открывает), под ним кто обратился;
   исходящий звонок и чат Тез — пометками, как в списке «Запросы». onOpen — открыть сам запрос. */
export const RegistryRow = ({ item, onOpen = null }) => (
    <div role="row" tabIndex={onOpen ? 0 : undefined}
         onClick={onOpen ? () => onOpen(item.id) : undefined}
         onKeyDown={onOpen ? (event) => { if (event.key === 'Enter') onOpen(item.id); } : undefined}
         className={`grid ${REGISTRY_COLUMNS} items-start gap-3 px-4 py-2.5 text-[13px] ${onOpen ? 'cursor-pointer transition-colors hover:bg-slate-50 focus:bg-slate-50 focus:outline-none' : ''}`}>
        <span role="cell" className="min-w-0">
            <span className="flex items-center gap-1.5">
                {item.tez_id
                    ? (item.account_url
                        ? <a href={item.account_url} target="_blank" rel="noopener noreferrer" onClick={(event) => event.stopPropagation()}
                             title="Открыть в админке Тез" className="font-medium tabular-nums text-slate-900 hover:text-blue-600 hover:underline">{item.tez_id}</a>
                        : <span className="font-medium tabular-nums text-slate-900">{item.tez_id}</span>)
                    : <span className="text-slate-400">—</span>}
                {item.direction === 'out' && <OutgoingMark />}
                <ChatMark request={item} />
            </span>
            <span className="block text-[12px] text-slate-500">{item.kind_label}</span>
        </span>
        {/* Номер звонившего (владелец, 18.12.2026: «в отчётах не имеется номеров телефонов») — у обращения
            без аккаунта по нему одному и находят человека. Строку не открывает: номер выделяют и копируют. */}
        <span role="cell" onClick={(event) => event.stopPropagation()}
              className="cursor-text select-text whitespace-nowrap tabular-nums text-slate-700">
            {item.phone || <span className="text-slate-400">—</span>}
        </span>
        <span role="cell" className="line-clamp-2 min-w-0 break-words text-slate-600">{item.department || '—'}</span>
        <span role="cell" className="line-clamp-2 min-w-0 break-words text-slate-600">{item.category || '—'}</span>
        <span role="cell" className="line-clamp-2 min-w-0 break-words font-medium text-slate-900">{item.topic || (item.category ? '—' : 'Причина не указана')}</span>
        <span role="cell" title={item.body} className="line-clamp-2 min-w-0 break-words text-slate-600">{item.body || '—'}</span>
        <span role="cell" className="min-w-0"><Stage item={item} /></span>
        <span role="cell" className="text-right tabular-nums text-slate-700">№{item.id}</span>
        <span role="cell" className="min-w-0 truncate text-slate-700">{item.city || <span className="text-slate-400">—</span>}</span>
        <span role="cell" className="tabular-nums text-slate-700">{fmtDay(item.date)}</span>
        <span role="cell" className="tabular-nums text-slate-700">{item.time}</span>
    </div>
);

export function RegistryReport({ api, params, toast, onOpenRequest = null }) {
    const { data, failed, loading, reload } = useReport(api.reportRequests, params, toast, 'Реестр не собрался');
    const [page, setPage] = useState(1);
    useEffect(() => { setPage(1); }, [params]);
    const items = data?.items || [];
    const view = pageOf(items, page, REGISTRY_PAGE);

    if (failed && !data) return <Failed text={failed} onRetry={reload} />;
    if (!data) return <Spinner text="Собираем реестр…" />;
    if (!items.length) {
        return (
            <div className={iosCard}>
                <EmptyState icon={ClipboardList} title="За период запросов нет"
                            text="Реестр собирается сам из запросов, которые операторы отправляют из карточки звонка." />
            </div>
        );
    }
    return (
        <section className={`space-y-2 transition-opacity ${loading ? 'opacity-60' : ''}`} aria-busy={loading}>
            <div className="flex flex-wrap items-center justify-between gap-2 px-1">
                <div className={iosGroupLabel}>Запросов за период · {items.length}</div>
                {data.truncated && (
                    <span className="text-[12px] text-amber-700">Показаны первые {data.limit} — выберите период короче</span>
                )}
            </div>
            <div className={`${iosCard} thin-scroll overflow-x-auto`}>
                <div className="min-w-[1440px]" role="table" aria-label="Реестр запросов">
                    <div role="row" className={`grid ${REGISTRY_COLUMNS} items-center gap-3 border-b border-slate-100 px-4 py-2.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400`}>
                        <span role="columnheader" className="whitespace-nowrap">Водитель / клиент</span>
                        <span role="columnheader">Телефон</span>
                        <span role="columnheader">Отдел</span>
                        <span role="columnheader">Категория</span>
                        <span role="columnheader">Тематика</span>
                        <span role="columnheader">Описание оператора</span>
                        <span role="columnheader">Статус</span>
                        <span role="columnheader" className="text-right">№</span>
                        <span role="columnheader">Город</span>
                        <span role="columnheader">Дата</span>
                        <span role="columnheader">Время</span>
                    </div>
                    <div className="divide-y divide-slate-100">
                        {view.rows.map((item) => <RegistryRow key={item.id} item={item} onOpen={onOpenRequest} />)}
                    </div>
                </div>
            </div>
            <IosPager page={view.page} pageCount={view.pageCount} total={items.length} from={view.from} to={view.to}
                      onPage={setPage} unit="запросы" />
        </section>
    );
}

// ─── «Ошибки в категориях» ───────────────────────────────────────────────────

/* Исправление словами без повторов: общее начало пути — мелко и серым, дальше что выбрал оператор
   (серым) и на что исправили (обычным). */
const Diff = ({ fromTitle, toTitle }) => {
    const { context, from, to } = topicDiff(fromTitle, toTitle);
    return (
        <span className="block min-w-0">
            {context.length > 0 && (
                <span className="block truncate text-[11.5px] text-slate-400" title={context.join(' › ')}>{context.join(' › ')}</span>
            )}
            <span className="flex min-w-0 flex-wrap items-center gap-x-1.5 gap-y-0.5">
                <span className="break-words text-slate-500">{from.join(' › ') || 'без причины'}</span>
                <ArrowRight size={13} aria-hidden="true" className="shrink-0 text-slate-400" />
                <span className="break-words font-medium text-slate-900">{to.join(' › ')}</span>
            </span>
        </span>
    );
};

/** Исправление одной строкой: «Завершение заказа → Отмена заказа» — без общего начала пути. */
const diffText = (fromTitle, toTitle) => {
    const { from, to } = topicDiff(fromTitle, toTitle);
    return `${from.join(' › ') || 'без причины'} → ${to.join(' › ')}`;
};

const OPERATOR_COLUMNS = 'grid-cols-[minmax(0,1fr)_72px_84px_minmax(120px,150px)]';

function OperatorRow({ operator, items, open, onToggle, onOpenRequest }) {
    const mine = useMemo(() => (open ? correctionsOf(items, operator.operator_id) : []), [open, items, operator.operator_id]);
    const share = operator.requests ? Math.min(100, (operator.corrections / operator.requests) * 100) : 0;
    const top = operator.top_error;
    return (
        <div>
            <button type="button" onClick={onToggle} aria-expanded={open}
                    className={`grid w-full ${OPERATOR_COLUMNS} items-center gap-3 px-4 py-2.5 text-left text-[13px] transition-colors hover:bg-slate-50`}>
                <span className="flex min-w-0 items-start gap-1.5">
                    <ChevronDown size={14} aria-hidden="true" className={`mt-[3px] shrink-0 text-slate-400 transition-transform duration-200 ${open ? '' : '-rotate-90'}`} />
                    <span className="min-w-0">
                        <span className="block truncate font-medium text-slate-900">{operator.name || '—'}</span>
                        {/* Частая ошибка — под именем; одна ошибка у оператора — она сама, без «чаще всего». */}
                        {top && (
                            <span className="block truncate text-[12px] text-slate-500">
                                {operator.corrections > 1 ? 'Чаще всего: ' : ''}{diffText(top.from_title, top.to_title)}
                                {top.count > 1 ? ` · ${top.count}` : ''}
                            </span>
                        )}
                    </span>
                </span>
                <span className="text-right tabular-nums text-slate-600">{operator.requests}</span>
                <span className="text-right font-semibold tabular-nums text-slate-900">{operator.corrections}</span>
                <span className="flex items-center justify-end gap-2">
                    <span className="h-1.5 w-full max-w-[64px] overflow-hidden rounded-full bg-slate-100" aria-hidden="true">
                        <span className="block h-full rounded-full bg-slate-400" style={{ width: `${share}%` }} />
                    </span>
                    <span className="w-12 text-right tabular-nums text-slate-500">{fmtShare(operator.corrections, operator.requests)}</span>
                </span>
            </button>
            {open && (
                <div className="space-y-px border-t border-slate-100 bg-slate-50/60 py-1.5 pl-10 pr-4">
                    {mine.map((item) => (
                        <div key={item.id} className="grid grid-cols-[92px_64px_minmax(0,1fr)] items-start gap-3 py-1.5 text-[12.5px] md:grid-cols-[92px_64px_minmax(0,1fr)_minmax(0,180px)]">
                            <span className="tabular-nums text-slate-500">{fmtWhen(item.corrected_at)}</span>
                            {onOpenRequest
                                ? <button type="button" onClick={() => onOpenRequest(item.request_id)}
                                          className="text-left font-medium tabular-nums text-blue-600 hover:underline">№{item.request_id}</button>
                                : <span className="font-medium tabular-nums text-slate-700">№{item.request_id}</span>}
                            <Diff fromTitle={item.from_title} toTitle={item.to_title} />
                            <span className="hidden truncate text-slate-500 md:block">исправил(а) {item.corrected_by_name || '—'}</span>
                        </div>
                    ))}
                    {operator.corrections > mine.length && (
                        <p className="py-1 text-[12px] text-slate-500">Остальные — в выгрузке Excel.</p>
                    )}
                </div>
            )}
        </div>
    );
}

export function CorrectionsReport({ api, params, toast, onOpenRequest = null }) {
    const { data, failed, loading, reload } = useReport(api.reportCorrections, params, toast, 'Отчёт не собрался');
    const [open, setOpen] = useState(() => new Set());
    const toggle = (key) => setOpen((prev) => {
        const next = new Set(prev);
        if (next.has(key)) next.delete(key); else next.add(key);
        return next;
    });

    if (failed && !data) return <Failed text={failed} onRetry={reload} />;
    if (!data) return <Spinner text="Собираем исправления…" />;
    if (!data.total) {
        return (
            <div className={iosCard}>
                <EmptyState icon={Tags} title="За период исправлений не было"
                            text="Когда ООЗ исправляет причину в запросе, ошибка оператора попадает сюда — для тренинга." />
            </div>
        );
    }
    const operators = data.operators || [];
    return (
        <div className={`space-y-4 transition-opacity ${loading ? 'opacity-60' : ''}`} aria-busy={loading}>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <Tile label="Исправлено ООЗ" value={data.total}
                      hint="Сколько раз ООЗ исправила причину в запросе за период: каждое исправление — ошибка оператора в категории." />
                <Tile label="Доля исправленных запросов" value={fmtShare(data.total, data.requests_total)}
                      sub={`${data.total} из ${data.requests_total} запросов за период`}
                      hint="Исправления ÷ все запросы отдела за тот же период." />
                <Tile label="Операторов с ошибками" value={operators.length}
                      sub={data.authors_total ? `из ${data.authors_total}, кто отправлял запросы` : ''} />
            </div>
            <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-[minmax(0,1.25fr)_minmax(0,1fr)]">
                <section className="space-y-1.5">
                    <div className={iosGroupLabel}>По операторам</div>
                    <div className={`${iosCard} overflow-hidden`}>
                        <div className={`grid ${OPERATOR_COLUMNS} items-center gap-3 border-b border-slate-100 px-4 py-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400`}>
                            <span className="pl-5">Оператор</span>
                            <span className="text-right">Запросов</span>
                            <span className="text-right">Исправлено</span>
                            <span className="flex items-center justify-end whitespace-nowrap">
                                Доля<InfoHint side="left" className="ml-1.5 align-middle" text="Доля = исправленные запросы оператора ÷ все его запросы за тот же период." />
                            </span>
                        </div>
                        <div className="divide-y divide-slate-100">
                            {operators.map((operator) => {
                                const key = String(operator.operator_id ?? 'none');
                                return (
                                    <OperatorRow key={key} operator={operator} items={data.items} open={open.has(key)}
                                                 onToggle={() => toggle(key)} onOpenRequest={onOpenRequest} />
                                );
                            })}
                        </div>
                    </div>
                </section>
                <section className="space-y-1.5">
                    <div className={iosGroupLabel}>Частые ошибки</div>
                    <div className={`${iosCard} divide-y divide-slate-100`}>
                        {(data.pairs || []).map((pair) => (
                            <div key={`${pair.from_title}→${pair.to_title}`} className="flex items-start gap-3 px-4 py-2.5 text-[13px]">
                                <div className="min-w-0 flex-1">
                                    <Diff fromTitle={pair.from_title} toTitle={pair.to_title} />
                                    {(pair.operators || []).length > 0 && (
                                        <span className="mt-0.5 block truncate text-[12px] text-slate-500">
                                            {pair.operators.map((person) => (person.count > 1 ? `${person.name || '—'} · ${person.count}` : (person.name || '—'))).join(', ')}
                                        </span>
                                    )}
                                </div>
                                <span className="shrink-0 font-semibold tabular-nums text-slate-900" title="Сколько раз">{pair.count}</span>
                            </div>
                        ))}
                    </div>
                </section>
            </div>
        </div>
    );
}
