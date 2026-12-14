import React, { useMemo, useState } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { iosCard, iosGroupLabel, IosHint } from '../../ui/ios';
import { dayTitle } from '../queueDayRules';
import { ErrorCard, Spinner, Stat, ToneDot } from './ntParts';
import {
    BAR_GROUPS, barGroup, barSegments, capitalize, CHANNEL_LABELS, pct, reasonShort, redCount, TONE, weekTitle,
} from './ntRules';

/* Неделя (БФТ, раздел 9: «еженедельный срез»): динамика вердиктов по дням, нарушения по
 * менеджерам, нецелевые по каналам и кампаниям с долей из закрытых, и эффект — сколько
 * возвращённых в работу заявок дошли до регистрации.
 *
 * График — столбики по дням, сложенные по вердиктам. Оба красных статуса — одним сегментом
 * «Вернуть в работу»: по цвету их не различить, а смысл у них один. Зазор 2 px между
 * сегментами, скругление только сверху, легенда со значками; таблица дней под графиком —
 * его же числа для тех, кому цвет не помогает.
 */

const WEEKDAY = ['вс', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб'];

/* Заголовок столбца вердикта: точка тона и короткое слово, полное название — в подсказке. */
function VerdictHead({ group: key }) {
    const group = barGroup(key);
    return (
        <span className="inline-flex items-center gap-1" title={group.label}>
            <ToneDot tone={group.tone} className="h-1.5 w-1.5" />{group.column}
        </span>
    );
}

function WeekChart({ days, onOpenDay }) {
    const [hover, setHover] = useState(null);
    const max = Math.max(1, ...days.map((day) => day.total));
    const step = max <= 10 ? 5 : max <= 50 ? 10 : max <= 100 ? 25 : 50;
    const top = Math.ceil(max / step) * step;
    const grid = [];
    for (let value = step; value <= top; value += step) grid.push(value);
    return (
        <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px] text-slate-600" aria-hidden="true">
                {BAR_GROUPS.map((group) => (
                    <span key={group.key} className="inline-flex items-center gap-1.5">
                        <span className={`h-2.5 w-2.5 rounded-[3px] ${TONE[group.tone].dot}`} />{group.label}
                    </span>
                ))}
            </div>
            <div className="relative h-48 pl-8">
                {grid.map((value) => (
                    <div key={value} className="pointer-events-none absolute left-8 right-0 border-t border-slate-100"
                         style={{ bottom: `${(value / top) * 100}%` }}>
                        <span className="absolute -left-8 -top-2 w-6 text-right text-[10.5px] tabular-nums text-slate-400">{value}</span>
                    </div>
                ))}
                <div className="absolute inset-y-0 left-8 right-0 flex items-end justify-around border-b border-slate-200">
                    {days.map((day, index) => {
                        const parts = barSegments(day.verdicts).filter((part) => part.count > 0);
                        const height = (day.total / top) * 100;
                        const date = new Date(`${day.day}T12:00:00`);
                        return (
                            <button key={day.day} type="button" onClick={() => day.total && onOpenDay(day.day)}
                                    onMouseEnter={() => setHover(index)} onMouseLeave={() => setHover(null)}
                                    onFocus={() => setHover(index)} onBlur={() => setHover(null)}
                                    aria-label={`${dayTitle(day.day).title}: ${day.total} — ${parts.map((p) => `${p.label} ${p.count}`).join(', ') || 'нет разбора'}`}
                                    className="relative flex h-full w-full max-w-[64px] items-end justify-center focus-visible:outline-none">
                                {day.total > 0 && (
                                    <div className="flex w-6 flex-col-reverse gap-[2px] overflow-hidden rounded-t-[4px]"
                                         style={{ height: `${height}%` }}>
                                        {parts.map((part) => (
                                            <div key={part.key} className={TONE[part.tone].dot}
                                                 style={{ flexGrow: part.count, flexBasis: 0, minHeight: 2 }} />
                                        ))}
                                    </div>
                                )}
                                {hover === index && (
                                    <div className="pointer-events-none absolute bottom-full z-10 mb-2 w-48 rounded-xl bg-slate-900 px-3 py-2 text-left text-[12px] text-white shadow-lg">
                                        <div className="font-semibold">{dayTitle(day.day).date} · {day.total}</div>
                                        {parts.map((part) => (
                                            <div key={part.key} className="mt-0.5 flex justify-between gap-2">
                                                <span className="inline-flex items-center gap-1.5">
                                                    <ToneDot tone={part.tone} />{part.label}
                                                </span>
                                                <span className="tabular-nums">{part.count}</span>
                                            </div>
                                        ))}
                                        {day.closed_total ? (
                                            <div className="mt-1 text-slate-300">из {day.closed_total} закрытых за день</div>
                                        ) : null}
                                    </div>
                                )}
                                <span className="absolute -bottom-6 text-[11px] tabular-nums text-slate-500">
                                    {WEEKDAY[date.getDay()]} {date.getDate()}
                                </span>
                            </button>
                        );
                    })}
                </div>
            </div>
            <div className="h-4" />
        </div>
    );
}

function Table({ title, hint, head, rows, empty }) {
    return (
        <section className="min-w-0 space-y-1.5">
            <div className="flex items-center gap-1.5 px-1">
                <span className={iosGroupLabel}>{title}</span>
                {hint && <IosHint text={hint} label={title} />}
            </div>
            <div className={`${iosCard} overflow-x-auto`}>
                <table className="w-full text-[13px]">
                    <thead>
                        <tr className="border-b border-slate-100 text-[11px] uppercase tracking-wide text-slate-400">
                            {head.map((cell, index) => (
                                <th key={index} className={`px-4 py-2 font-medium ${index ? 'text-right' : 'text-left'}`}>{cell}</th>
                            ))}
                        </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                        {rows.length ? rows.map((row) => (
                            <tr key={row.key}>
                                {row.cells.map((cell, index) => (
                                    <td key={index} className={`px-4 py-2 ${index ? 'text-right tabular-nums text-slate-700' : 'max-w-[16rem] truncate text-slate-800'}`}
                                        title={index ? undefined : String(cell)}>{cell}</td>
                                ))}
                            </tr>
                        )) : (
                            <tr><td colSpan={head.length} className="px-4 py-6 text-center text-slate-400">{empty}</td></tr>
                        )}
                    </tbody>
                </table>
            </div>
        </section>
    );
}

export default function NtWeek({ range, data, error, loading, onPrev, onNext, canNext, onRetry, onOpenDay }) {
    const stats = data?.stats;
    const days = useMemo(() => stats?.days || [], [stats]);
    const nav = (
        <div className="flex items-center justify-between gap-2 px-1">
            <h2 className="text-[20px] font-semibold text-slate-900">{weekTitle(range)}</h2>
            <div className="flex items-center gap-0.5 rounded-xl bg-slate-100 p-0.5">
                <button type="button" onClick={onPrev} aria-label="Предыдущая неделя"
                        className="grid h-8 w-8 place-items-center rounded-lg text-slate-600 transition hover:bg-white hover:shadow-sm">
                    <ChevronLeft size={16} />
                </button>
                <button type="button" onClick={onNext} disabled={!canNext} aria-label="Следующая неделя"
                        className="grid h-8 w-8 place-items-center rounded-lg text-slate-600 transition hover:bg-white hover:shadow-sm disabled:text-slate-300 disabled:hover:bg-transparent disabled:hover:shadow-none">
                    <ChevronRight size={16} />
                </button>
            </div>
        </div>
    );
    if (loading && !stats) return <div className="space-y-4">{nav}<Spinner text="Считаю неделю…" /></div>;
    if (error && !stats) return <div className="space-y-4">{nav}<ErrorCard text={error} onRetry={onRetry} /></div>;
    if (!stats) return <div className="space-y-4">{nav}</div>;
    const red = redCount(stats.by_verdict);
    const managers = (stats.managers || []).filter((item) => item.total).slice(0, 12);
    const channels = (stats.channels || []).slice(0, 8);
    const campaigns = (stats.campaigns || []).slice(0, 8);
    return (
        <div className="space-y-5">
            {nav}
            <div className={`${iosCard} grid grid-cols-2 gap-px overflow-hidden bg-slate-100 sm:grid-cols-4`}>
                <Stat label="Нецелевых за неделю" value={stats.total}
                      sub={stats.closed_total ? `${pct(stats.share)} из ${stats.closed_total} закрытых` : null} />
                <Stat label="Вернуть в работу" value={red} tone="red"
                      sub={red ? `вернули ${stats.returned}, оспорили ${stats.disputed}` : null} />
                <Stat label="Дошли до регистрации" value={stats.returned_registered} tone="green"
                      sub={stats.returned ? `из ${stats.returned} возвращённых` : 'возвращённых пока нет'} />
                <Stat label="Совпадение с РОП" value={stats.agreement == null ? null : pct(stats.agreement)}
                      sub={stats.marked ? `по ${stats.marked} размеченным` : 'разметки пока нет'} />
            </div>
            <section className="space-y-1.5">
                <div className="flex items-center gap-1.5 px-1">
                    <span className={iosGroupLabel}>Вердикты по дням</span>
                    <IosHint text="Столбик — разобранные нецелевые дня, сложенные по вердиктам. Нажмите столбик — откроется день." label="Как читать" />
                </div>
                <div className={`${iosCard} px-4 pb-4 pt-3`}>
                    <WeekChart days={days} onOpenDay={onOpenDay} />
                </div>
            </section>
            <Table title="Дни" head={['День', 'Нецелевых', <VerdictHead group="red" />, <VerdictHead group="orange" />,
                                       <VerdictHead group="yellow" />, <VerdictHead group="green" />, <VerdictHead group="gray" />,
                                       'Из закрытых']}
                   empty="Разборов за неделю нет"
                   rows={days.filter((day) => day.total || day.closed_total).map((day) => ({
                       key: day.day,
                       cells: [dayTitle(day.day).title, day.total, redCount(day.verdicts), day.verdicts.wrong_reason,
                           day.verdicts.sla_violation, day.verdicts.confirmed, day.verdicts.no_data,
                           day.closed_total ? `${day.total} из ${day.closed_total}` : '—'],
                   }))} />
            <div className="grid gap-4 xl:grid-cols-2">
                <Table title="Менеджеры" empty="—"
                       head={['Менеджер', 'Нецелевых', <VerdictHead group="red" />, <VerdictHead group="orange" />, <VerdictHead group="yellow" />]}
                       hint="Сколько нецелевых закрыл менеджер за неделю и сколько из них «Вернуть в работу», с неверной причиной и с нарушением SLA."
                       rows={managers.map((item) => ({ key: item.name, cells: [item.name, item.total, item.red, item.orange, item.yellow] }))} />
                <Table title="Нарушения SLA" head={['Нарушение', 'Заявок']} empty="Нарушений нет"
                       rows={(stats.violations || []).map((item) => ({ key: item.code, cells: [capitalize(item.label), item.count] }))} />
                <Table title="Каналы" head={['Канал', 'Нецелевых', 'Из закрытых', 'Доля']} empty="—"
                       hint="Доля — нецелевых из всех закрытых за неделю заявок этого канала."
                       rows={channels.map((item) => ({ key: item.value,
                           cells: [CHANNEL_LABELS[item.value] || item.value, item.count, item.base ?? '—', pct(item.share)] }))} />
                <Table title="Кампании" head={['Кампания', 'Нецелевых', 'Из закрытых', 'Доля']} empty="Кампаний с метками нет"
                       hint="Кампания — utm_campaign заявки. Доля — нецелевых из всех закрытых за неделю заявок кампании."
                       rows={campaigns.map((item) => ({ key: item.value, cells: [item.value, item.count, item.base ?? '—', pct(item.share)] }))} />
                <Table title="Фактические причины" head={['Причина', 'Заявок']} empty="—"
                       rows={(stats.actual_reasons || []).slice(0, 10).map((item) => ({ key: item.reason, cells: [reasonShort(item.reason), item.count] }))} />
            </div>
        </div>
    );
}
