/* Отчёты вкладки «Отчёт» раздела «Запросы КЦ» (владелец, 17.12.2026):
 *
 * «Тематика по городам» — для главы Тез КЦ: обращения и запросы, причина × город. Дерево причин
 * раскрывается, как в отчёте по обращениям; колонки — города от частых к редким, редкие — одной
 * колонкой «Другие». Число у причины с подтемами — обращения с любой её подтемой, без двойного счёта.
 *
 * «Ошибки в категориях» — что ООЗ исправила за операторами: по операторам (сколько и какая доля их
 * запросов), частые пары «выбрал → исправили на» и все исправления. Для тренинга операторов.
 *
 * Период и выгрузка в Excel — общие с вкладкой (ReportTab).
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { ArrowRight, ChevronDown, MapPin, Tags } from 'lucide-react';

import { IosHint, IosSegmented, iosBtnSecondary, iosCard, iosGroupLabel } from '../ui/ios';
import { audienceLabel, errorText, fmtShare, fmtWhen } from './cardRules';
import { EmptyState, Spinner } from './ui';

const CITY_UNKNOWN = 'Город не указан';
const CITY_COLUMNS = 8;

/** Дерево причин с городами → строки для таблицы (раскрытые ветки — с подтемами). */
export const cityTableRows = (tree, isOpen, depth = 0) => (tree || []).flatMap((node) => {
    const children = node.children || [];
    const row = { node, depth, hasChildren: children.length > 0, open: children.length > 0 && isOpen(node.id) };
    return row.open ? [row, ...cityTableRows(children, isOpen, depth + 1)] : [row];
});

function CityTable({ table, unit }) {
    const [open, setOpen] = useState(() => new Set());
    const cities = (table?.cities || []).map((item) => item.city);
    const shown = cities.slice(0, CITY_COLUMNS);
    const rest = cities.slice(CITY_COLUMNS);
    const rows = useMemo(() => cityTableRows(table?.tree, (id) => open.has(id)), [table, open]);
    const named = new Set((table?.tree || []).map((node) => node.audience)).size > 1;
    const toggle = (id) => setOpen((prev) => {
        const next = new Set(prev);
        if (next.has(id)) next.delete(id); else next.add(id);
        return next;
    });
    if (!table?.total) {
        return <p className="px-4 py-4 text-[13px] text-slate-500">За период {unit === 'cards' ? 'заполненных обращений' : 'запросов'} нет.</p>;
    }
    const cell = 'px-2 py-2 text-right tabular-nums';
    const restCount = (node) => rest.reduce((sum, city) => sum + (node.cities?.[city] || 0), 0);
    return (
        <div className="overflow-x-auto">
            <table className="w-full min-w-[640px] border-collapse text-[13px]">
                <thead>
                    <tr className="border-b border-slate-100 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                        <th className="px-4 py-2 text-left font-semibold">Тематика</th>
                        {shown.map((city) => <th key={city || 'none'} className="px-2 py-2 text-right font-semibold">{city || CITY_UNKNOWN}</th>)}
                        {rest.length > 0 && <th className="px-2 py-2 text-right font-semibold" title={rest.map((city) => city || CITY_UNKNOWN).join(', ')}>Другие</th>}
                        <th className="px-4 py-2 text-right font-semibold">Всего</th>
                    </tr>
                </thead>
                <tbody>
                    {rows.map(({ node, depth, hasChildren, open: isOpen }) => (
                        <tr key={node.id} className="border-b border-slate-50 last:border-0 hover:bg-slate-50/70">
                            <td className="px-4 py-2">
                                <button type="button" disabled={!hasChildren} onClick={() => toggle(node.id)} aria-expanded={hasChildren ? isOpen : undefined}
                                        className="flex min-w-0 items-center gap-1.5 text-left disabled:cursor-default" style={depth ? { paddingLeft: depth * 18 } : undefined}>
                                    {hasChildren ? <ChevronDown size={14} className={`shrink-0 text-slate-400 transition-transform ${isOpen ? 'rotate-180' : ''}`} />
                                        : <span className="w-3.5 shrink-0" aria-hidden="true" />}
                                    <span className={`min-w-0 truncate ${depth === 0 ? 'font-medium text-slate-900' : 'text-slate-700'}`}>
                                        {named && depth === 0 ? <span className="text-slate-400">{audienceLabel(node.audience)} · </span> : null}
                                        {node.title}
                                    </span>
                                </button>
                            </td>
                            {shown.map((city) => (
                                <td key={city || 'none'} className={`${cell} ${node.cities?.[city] ? 'text-slate-800' : 'text-slate-300'}`}>
                                    {node.cities?.[city] || '—'}
                                </td>
                            ))}
                            {rest.length > 0 && <td className={`${cell} text-slate-600`}>{restCount(node) || '—'}</td>}
                            <td className={`${cell} px-4 font-semibold text-slate-900`}>{node.total}</td>
                        </tr>
                    ))}
                    <tr className="bg-slate-50/80 font-semibold">
                        <td className="px-4 py-2 text-slate-900">Всего</td>
                        {(table.cities || []).slice(0, CITY_COLUMNS).map((item) => (
                            <td key={item.city || 'none'} className={`${cell} text-slate-900`}>{item.count}</td>
                        ))}
                        {rest.length > 0 && (
                            <td className={`${cell} text-slate-900`}>
                                {(table.cities || []).slice(CITY_COLUMNS).reduce((sum, item) => sum + item.count, 0)}
                            </td>
                        )}
                        <td className={`${cell} px-4 text-slate-900`}>{table.total}</td>
                    </tr>
                </tbody>
            </table>
            {table.unknown > 0 && (
                <p className="px-4 py-2 text-[12px] text-slate-500">
                    Без причины в справочнике: {table.unknown} (запросы до 17.12.2026 или скрытая причина).
                </p>
            )}
        </div>
    );
}

export function CitiesReport({ api, params, toast }) {
    const [data, setData] = useState(null);
    const [failed, setFailed] = useState('');
    const [unit, setUnit] = useState('cards');
    const load = useCallback(async () => {
        try {
            const { data: body } = await api.reportCities(params);
            setData(body);
            setFailed('');
        } catch (error) {
            setFailed(errorText(error, 'Отчёт не собрался'));
            toast?.(errorText(error, 'Отчёт не собрался'), 'error');
        }
    }, [api, params, toast]);
    useEffect(() => { setData(null); load(); }, [load]);

    if (failed && !data) {
        return (
            <EmptyState title={failed}>
                <button type="button" onClick={load} className={`${iosBtnSecondary} mt-4`}>Повторить</button>
            </EmptyState>
        );
    }
    if (!data) return <Spinner text="Считаем тематику по городам…" />;
    const table = data[unit] || {};
    return (
        <section className="space-y-2">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <div className={`${iosGroupLabel} flex items-center gap-1.5`}>
                    <MapPin size={13} aria-hidden="true" /> Тематика по городам
                    <IosHint label="Как считается" text="Обращения — заполненные карточки звонков, город — карточки. Запросы — по своей причине, город — запроса. Число у причины с подтемами — с любой её подтемой, без двойного счёта; обращение с двумя причинами входит в строки обеих." />
                </div>
                <IosSegmented size="xs" value={unit} onChange={setUnit} ariaLabel="Что считать"
                              options={[{ value: 'cards', label: `Обращения · ${data.cards?.total || 0}` },
                                  { value: 'requests', label: `Запросы · ${data.requests?.total || 0}` }]} />
            </div>
            <div className={`${iosCard} overflow-hidden`}>
                <CityTable table={table} unit={unit} />
            </div>
        </section>
    );
}

export function CorrectionsReport({ api, params, toast }) {
    const [data, setData] = useState(null);
    const [failed, setFailed] = useState('');
    const load = useCallback(async () => {
        try {
            const { data: body } = await api.reportCorrections(params);
            setData(body);
            setFailed('');
        } catch (error) {
            setFailed(errorText(error, 'Отчёт не собрался'));
            toast?.(errorText(error, 'Отчёт не собрался'), 'error');
        }
    }, [api, params, toast]);
    useEffect(() => { setData(null); load(); }, [load]);

    if (failed && !data) {
        return (
            <EmptyState title={failed}>
                <button type="button" onClick={load} className={`${iosBtnSecondary} mt-4`}>Повторить</button>
            </EmptyState>
        );
    }
    if (!data) return <Spinner text="Собираем исправления…" />;
    if (!data.total) {
        return (
            <EmptyState icon={Tags} title="За период исправлений не было"
                        text="Когда ООЗ исправляет причину в запросе, ошибка оператора попадает сюда — для тренинга." />
        );
    }
    return (
        <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
            <section className="space-y-1.5">
                <div className={iosGroupLabel}>По операторам · исправлений {data.total}</div>
                <div className={`${iosCard} overflow-hidden`}>
                    <div className="grid grid-cols-[minmax(0,1fr)_88px_88px_72px] gap-3 border-b border-slate-100 px-4 py-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                        <span>Оператор</span><span className="text-right">Исправлений</span><span className="text-right">Запросов</span>
                        <span className="flex items-center justify-end gap-1">Доля <IosHint align="right" label="От чего доля" text="Доля = исправленные запросы оператора ÷ все его запросы за тот же период." /></span>
                    </div>
                    {data.operators.map((item) => (
                        <div key={item.operator_id ?? item.name} className="grid grid-cols-[minmax(0,1fr)_88px_88px_72px] items-center gap-3 px-4 py-2 text-[13px]">
                            <span className="min-w-0 truncate text-slate-800">{item.name || '—'}</span>
                            <span className="text-right font-semibold tabular-nums text-slate-900">{item.corrections}</span>
                            <span className="text-right tabular-nums text-slate-600">{item.requests}</span>
                            <span className="text-right tabular-nums text-slate-500">{fmtShare(item.corrections, item.requests)}</span>
                        </div>
                    ))}
                </div>
            </section>
            <section className="space-y-1.5">
                <div className={iosGroupLabel}>Частые ошибки</div>
                <div className={`${iosCard} divide-y divide-slate-100`}>
                    {data.pairs.map((item) => (
                        <div key={`${item.from_title}→${item.to_title}`} className="flex items-start gap-3 px-4 py-2 text-[13px]">
                            <div className="min-w-0 flex-1">
                                <div className="break-words text-slate-500 line-through decoration-slate-300">{item.from_title || 'без причины'}</div>
                                <div className="flex items-start gap-1 break-words text-slate-900">
                                    <ArrowRight size={13} className="mt-[3px] shrink-0 text-slate-400" aria-hidden="true" /> {item.to_title}
                                </div>
                            </div>
                            <span className="shrink-0 font-semibold tabular-nums text-slate-900">{item.count}</span>
                        </div>
                    ))}
                </div>
            </section>
            <section className="space-y-1.5 xl:col-span-2">
                <div className={iosGroupLabel}>Все исправления</div>
                <div className={`${iosCard} divide-y divide-slate-100`}>
                    {data.items.map((item) => (
                        <div key={item.id} className="grid grid-cols-1 gap-1 px-4 py-2 text-[13px] md:grid-cols-[120px_80px_minmax(0,1fr)_minmax(0,1.6fr)_minmax(0,1fr)] md:items-center md:gap-3">
                            <span className="tabular-nums text-slate-500">{fmtWhen(item.corrected_at)}</span>
                            <span className="font-medium tabular-nums text-slate-800">№{item.request_id}</span>
                            <span className="min-w-0 truncate text-slate-800">{item.operator_name || '—'}</span>
                            <span className="min-w-0 break-words text-slate-600">
                                <span className="text-slate-400 line-through decoration-slate-300">{item.from_title || 'без причины'}</span>
                                {' → '}<span className="text-slate-900">{item.to_title}</span>
                            </span>
                            <span className="min-w-0 truncate text-slate-500">исправил(а): {item.corrected_by_name || '—'}</span>
                        </div>
                    ))}
                </div>
            </section>
        </div>
    );
}
