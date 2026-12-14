import React, { useMemo, useState } from 'react';
import { CheckCircle2, Clock3, Loader2, Send, X } from 'lucide-react';
import { iosBtnGhost, iosCard, iosGroupLabel, IosHint } from '../../ui/ios';
import { DayHeader, RowChevron } from '../dayKit';
import { plural } from '../queueDayRules';
import { ErrorCard, ReactionMark, Spinner, Stat, ToneDot, VerdictDot } from './ntParts';
import {
    capitalize, CHANNEL_LABELS, fmtTime, matchesFilter, pct, reactionOverdue, REACTIONS, reasonShort, redCount, VERDICTS,
} from './ntRules';

/* Экран дня: сколько закрыли нецелевыми и что из этого вышло, кто и где нарушает, список заявок.
 *
 * Плитки вердиктов — они же фильтр списка (нажатие сужает список, повторное — снимает): так
 * от «3 вернуть в работу» до самих трёх заявок — одно касание, без второй панели фильтров.
 * Выбранный вердикт виден плашкой над списком с крестиком «показать все».
 * Разбивки (нарушения, причины, менеджеры, каналы) — компактными списками «что — сколько»;
 * доли — только с явным знаменателем «из N закрытых».
 */

/* «Вернуть в работу» и «с нарушением SLA» у менеджера — точкой тона и числом; нули не пишем. */
function ToneCounts({ items }) {
    const shown = items.filter((item) => item.value > 0);
    if (!shown.length) return null;
    return (
        <span className="inline-flex items-center gap-2" aria-label={shown.map((item) => `${item.label} ${item.value}`).join(', ')}>
            {shown.map((item) => (
                <span key={item.tone} className="inline-flex items-center gap-1" title={item.label}>
                    <ToneDot tone={item.tone} className="h-1.5 w-1.5" />{item.value}
                </span>
            ))}
        </span>
    );
}

function TopList({ title, hint, items, render, empty }) {
    return (
        <section className="min-w-0 space-y-1.5">
            <div className="flex items-center gap-1.5 px-1">
                <span className={iosGroupLabel}>{title}</span>
                {hint && <IosHint text={hint} label={title} />}
            </div>
            <div className={`${iosCard} divide-y divide-slate-100 px-4 py-1`}>
                {items.length ? items.map(render) : (
                    <p className="py-2.5 text-[12.5px] text-slate-400">{empty}</p>
                )}
            </div>
        </section>
    );
}

function CountRow({ label, count, sub = null }) {
    return (
        <div className="flex items-baseline justify-between gap-3 py-2 text-[13px]">
            <span className="min-w-0 truncate text-slate-700" title={label}>{label}</span>
            <span className="shrink-0 tabular-nums text-slate-900">
                {count}{sub && <span className="ml-1.5 text-[12px] text-slate-400">{sub}</span>}
            </span>
        </div>
    );
}

function LeadRow({ row, day, reactUntil, onOpen }) {
    const info = VERDICTS[row.verdict];
    const overdue = reactionOverdue(row, day, reactUntil);
    const reaction = REACTIONS[row.reaction];
    const place = [row.park_name, row.city].filter(Boolean).join(', ') || 'Парк не указан';
    const reasonChanged = row.actual_reason && row.actual_reason !== row.reason;
    return (
        <button type="button" onClick={() => onOpen(row.lead_id)} data-nt-row={row.lead_id}
                className="group flex w-full items-start gap-3 px-4 py-3 text-left transition hover:bg-slate-50 focus-visible:bg-blue-50/60 focus-visible:outline-none active:bg-slate-100 sm:px-5">
            <span className="mt-1.5">
                {row.state === 'done' ? <VerdictDot code={row.verdict} />
                    : <span aria-hidden="true" className="inline-block h-2.5 w-2.5 rounded-full border-2 border-slate-300" />}
            </span>
            <div className="min-w-0 grow basis-0">
                <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
                    <span className="text-[14px] font-semibold text-slate-900">{place}</span>
                    <span className="text-[12.5px] text-slate-500">{row.assigned_name || 'менеджер не указан'}</span>
                </div>
                <div className="mt-0.5 text-[12.5px] text-slate-600">
                    {reasonShort(row.reason) || '—'}
                    {reasonChanged && <span className="text-slate-400"> → <span className="text-slate-700">{reasonShort(row.actual_reason)}</span></span>}
                    <span className="text-slate-400"> · {CHANNEL_LABELS[row.channel] || row.channel_label || '—'}</span>
                    {row.duplicates > 0 && (
                        <span className="text-slate-400"> · ещё {row.duplicates} {plural(row.duplicates, 'заявка', 'заявки', 'заявок')} номера</span>
                    )}
                </div>
                {row.state === 'done' ? (
                    (row.violations?.length > 0 || info) && (
                        <div className="mt-1 text-[12px] text-slate-500">
                            <span className="font-medium text-slate-700">{info?.short}</span>
                            {row.violations?.length > 0 && <span> · {row.violations.slice(0, 3).join(', ')}</span>}
                        </div>
                    )
                ) : (
                    <div className="mt-1 flex items-center gap-1.5 text-[12px] text-slate-500">
                        {row.state === 'error' ? 'Не разобрана — откройте, чтобы повторить'
                            : row.state === 'waiting' ? <><Clock3 size={12} aria-hidden="true" />ждём запись звонка</>
                                : <><Loader2 size={12} className="animate-spin" aria-hidden="true" />разбирается</>}
                    </div>
                )}
            </div>
            <div className="flex shrink-0 flex-col items-end gap-1 pt-0.5">
                <span className="text-[12px] tabular-nums text-slate-400">{fmtTime(row.closed_at)}</span>
                {reaction ? (
                    <ReactionMark code={row.reaction} className="text-[11.5px] text-slate-500" />
                ) : overdue ? (
                    <span className="text-[11.5px] font-medium text-rose-600">нет реакции</span>
                ) : null}
                {row.human_verdict && (
                    <span className="text-[11.5px] text-slate-400"
                          title={`Разметка РОП: ${VERDICTS[row.human_verdict]?.label || ''}`}>
                        {row.human_verdict === row.verdict ? 'РОП согласен' : 'РОП: иначе'}
                    </span>
                )}
            </div>
            <span className="self-center"><RowChevron /></span>
        </button>
    );
}

export default function NtDayScreen({ day, data, error, loading, earlier, later, onClose, onOpenDay,
                                       onOpenLead, onRetry, rights, reactUntil, onSendSummary, sending }) {
    const [filter, setFilter] = useState('all');
    const rows = useMemo(() => (data?.items || []).filter((row) => matchesFilter(row, filter)), [data, filter]);
    const stats = data?.stats;
    const header = (
        <DayHeader day={day} earlier={earlier} later={later} onClose={onClose} onOpenDay={onOpenDay}
                   titleId="qa-nt-day-title"
                   right={rights?.manage && data && (
                       <button type="button" onClick={() => onSendSummary(day)} disabled={sending}
                               className={`${iosBtnGhost} disabled:opacity-50`}
                               title="Отправить сводку этого дня в чат отбивок ещё раз">
                           {sending ? <Loader2 size={14} className="animate-spin" /> : <Send size={14} />}
                           {data?.summary?.sent_at ? 'Отправить ещё раз' : 'Отправить сводку'}
                       </button>
                   )} />
    );
    if (loading && !data) return <div className="space-y-4">{header}<Spinner text="Загружаю день…" /></div>;
    if (error && !data) return <div className="space-y-4">{header}<ErrorCard text={error} onRetry={onRetry} /></div>;
    if (!stats) return <div className="space-y-4">{header}</div>;

    const red = redCount(stats.by_verdict);
    const sent = data.summary?.sent_at;
    const tiles = [
        { key: 'all', label: 'Всего нецелевых', value: stats.total,
          sub: stats.closed_total ? `${pct(stats.share)} из ${stats.closed_total} закрытых` : (stats.pending ? `не разобрано ${stats.pending}` : null) },
        { key: 'red', label: 'Вернуть в работу', value: red, tone: 'red',
          sub: red ? `${stats.returned || 0} вернули · ${stats.disputed || 0} оспорили` : null },
        { key: 'wrong_reason', label: 'Неверная причина', value: stats.by_verdict.wrong_reason, tone: 'orange' },
        { key: 'sla_violation', label: 'С нарушением SLA', value: stats.by_verdict.sla_violation, tone: 'yellow' },
        { key: 'confirmed', label: 'Подтверждён', value: stats.by_verdict.confirmed, tone: 'green' },
        { key: 'no_data', label: 'Нет данных', value: stats.by_verdict.no_data, tone: 'gray' },
    ];
    const activeTile = filter !== 'all' ? tiles.find((tile) => tile.key === filter) || null : null;
    const channels = (stats.channels || []).slice(0, 5);
    const managers = (stats.managers || []).slice(0, 6);
    return (
        <div className="space-y-5">
            {header}
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-1 text-[12.5px] text-slate-500">
                {sent ? (
                    <span className="inline-flex items-center gap-1"><CheckCircle2 size={13} className="text-emerald-500" aria-hidden="true" />
                        Сводка отправлена {String(sent).slice(8, 10)}.{String(sent).slice(5, 7)} в {String(sent).slice(11, 16)}</span>
                ) : <span>Сводка ещё не отправлялась</span>}
                {stats.pending > 0 && <span>· не разобрано {stats.pending}</span>}
                {stats.no_phone > 0 && (
                    <span title="У заявки нет переписки в Syntony, а звонок однозначно не сопоставился — звонков в разборе нет">
                        · номер не нашёлся у {stats.no_phone}
                    </span>
                )}
                {stats.marked > 0 && (
                    <span>· разметка РОП {stats.marked}, совпадение с ИИ {pct(stats.agreement)}</span>
                )}
            </div>

            <div className={`${iosCard} grid grid-cols-2 gap-px overflow-hidden bg-slate-100 sm:grid-cols-3 lg:grid-cols-6`}>
                {tiles.map((tile) => (
                    <Stat key={tile.key} label={tile.label} value={tile.value} sub={tile.sub} tone={tile.tone}
                          active={filter !== 'all' && filter === tile.key}
                          onClick={() => setFilter((current) => (current === tile.key || tile.key === 'all' ? 'all' : tile.key))} />
                ))}
            </div>

            <div className="grid gap-4 lg:grid-cols-2 xl:grid-cols-4">
                <TopList title="Нарушения SLA" items={(stats.violations || []).slice(0, 5)} empty="Нарушений нет"
                         render={(item) => <CountRow key={item.code} label={capitalize(item.label)} count={item.count} />} />
                <TopList title="Фактические причины" items={(stats.actual_reasons || []).slice(0, 5)}
                         hint="Причина по разговору — её определяет ИИ по справочнику причин из настроек."
                         empty="Ещё нет разобранных разговоров"
                         render={(item) => <CountRow key={item.reason} label={reasonShort(item.reason)} count={item.count} />} />
                <TopList title="Менеджеры" items={managers} empty="—"
                         hint="Нецелевых у менеджера, а рядом — сколько из них «Вернуть в работу» (красная точка) и «С нарушением SLA» (жёлтая)."
                         render={(item) => (
                             <CountRow key={item.name} label={item.name} count={item.total}
                                       sub={<ToneCounts items={[
                                           { tone: 'red', value: item.red, label: 'Вернуть в работу' },
                                           { tone: 'yellow', value: item.yellow, label: 'С нарушением SLA' },
                                       ]} />} />
                         )} />
                <TopList title="Каналы" items={channels} empty="—"
                         hint="Нецелевых из закрытых за день по каналу заявки. Доля — только у каналов, где закрытий не меньше пяти."
                         render={(item) => (
                             <CountRow key={item.value} label={CHANNEL_LABELS[item.value] || item.value}
                                       count={item.count}
                                       sub={item.base ? `из ${item.base} · ${pct(item.share)}` : null} />
                         )} />
            </div>

            <section className="space-y-2">
                <div className="flex min-h-[28px] flex-wrap items-center justify-between gap-2 px-1">
                    <h3 className="text-[16px] font-semibold text-slate-900">
                        Заявки <span className="text-slate-400 tabular-nums">{rows.length}</span>
                    </h3>
                    {activeTile && (
                        <button type="button" onClick={() => setFilter('all')}
                                title="Показать все заявки дня"
                                className="inline-flex items-center gap-1.5 rounded-full bg-white py-1 pl-2.5 pr-2 text-[12.5px] font-medium text-slate-700 shadow-sm ring-1 ring-slate-200/70 transition hover:bg-slate-50 active:scale-[0.98] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/60">
                            <ToneDot tone={activeTile.tone} />
                            {activeTile.label}
                            <X size={13} className="text-slate-400" aria-hidden="true" />
                            <span className="sr-only">— показать все</span>
                        </button>
                    )}
                </div>
                <div className={`${iosCard} overflow-hidden`}>
                    {rows.length ? (
                        <div role="list" className="divide-y divide-slate-100">
                            {rows.map((row) => (
                                <div role="listitem" key={row.lead_id}>
                                    <LeadRow row={row} day={day} reactUntil={reactUntil} onOpen={onOpenLead} />
                                </div>
                            ))}
                        </div>
                    ) : (
                        <p className="px-5 py-10 text-center text-[13px] text-slate-500">
                            {filter === 'all' ? 'За этот день нецелевых нет' : 'Под этот вердикт заявок нет'}
                        </p>
                    )}
                </div>
                {filter === 'red' ? (
                    <p className="px-1 text-[11.5px] text-slate-500">
                        Реакцию ОП ждём до {reactUntil} следующего дня — кнопками в отбивке или в карточке заявки.
                    </p>
                ) : null}
            </section>
        </div>
    );
}
