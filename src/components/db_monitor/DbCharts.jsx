import React, { useMemo, useState } from 'react';
import {
    Area, AreaChart, CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from 'recharts';
import { Table2 } from 'lucide-react';
import { APPLE_FONT, IosHint } from '../ui/ios';
import { axisTick, pointRange } from './dbMonitorMeta';

/*
 * Графики раздела «База данных» — по методике dataviz проекта, как QaChart «ИИ-оценки» и «Статистика»
 * базы hh: один показатель — один график (никакой второй оси: «запросов в секунду» и «миллисекунд» на
 * одном поле рисуют связь, которой в данных нет); линия 2 px, у одного ряда — заливка 10 %; сетка —
 * сплошная волосяная; цвет — только у линии, подписи и числа — цветом текста; несколько рядов — с
 * легендой у заголовка; подсказка с перекрестием показывает все ряды точки; таблица той же формы — по
 * кнопке, цвет никогда не единственный носитель числа. Пропуск сборщика — разрыв линии, а не провал в ноль.
 *
 * Палитра — проверенная валидатором палитра QaChart (синий, оранжевый, зелёный, жёлтый), порядок не меняется.
 */
export const PALETTE = ['#2a78d6', '#eb6834', '#1baf7a', '#eda100'];
const INK = '#64748b';
const GRID = '#e8edf3';
const LIMIT = '#94a3b8';
const CHART_HEIGHT = 176;

const Tip = ({ active, payload, label, series, format, step, extra }) => {
    if (!active || !payload?.length) return null;
    const point = payload[0]?.payload || {};
    const rows = series.map((item) => ({ ...item, value: point[item.key] }));
    const more = extra ? extra(point) : [];
    return (
        <div className="min-w-[180px] rounded-xl bg-white/95 px-3 py-2 text-[12px] shadow-[0_10px_30px_rgba(15,23,42,0.14)] ring-1 ring-slate-200/80 backdrop-blur-xl"
             style={{ fontFamily: APPLE_FONT }}>
            <div className="mb-1 text-[11.5px] text-slate-500">{pointRange(label, step)}</div>
            {rows.map((row) => (
                <div key={row.key} className="flex items-center gap-2 py-px">
                    {series.length > 1 && <span className="h-[3px] w-3.5 shrink-0 rounded-full" style={{ background: row.color }} aria-hidden="true" />}
                    <span className="font-semibold tabular-nums text-slate-900">{row.value === null || row.value === undefined ? '—' : format(row.value)}</span>
                    <span className="ml-auto pl-3 text-slate-500">{row.name}</span>
                </div>
            ))}
            {more.map((row) => (
                <div key={row.label} className="flex items-center gap-2 py-px">
                    <span className="tabular-nums text-slate-700">{row.value}</span>
                    <span className="ml-auto pl-3 text-slate-500">{row.label}</span>
                </div>
            ))}
        </div>
    );
};

/* Легенда у заголовка: короткая линия цвета ряда и имя текстом. */
const Legend = ({ series }) => (
    <div className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-0.5">
        {series.map((item) => (
            <span key={item.key} className="inline-flex items-center gap-1.5 text-[11.5px] text-slate-500">
                <span className="h-[3px] w-3 rounded-full" style={{ background: item.color }} aria-hidden="true" />
                {item.name}
            </span>
        ))}
    </div>
);

/**
 * График по времени.
 *  data    — точки ряда с полем t (мс эпохи);
 *  series  — [{ key, name }] — цвет по порядку из PALETTE (не по рангу: ряд не перекрашивается);
 *  format  — число для подсказки и таблицы; tickFormat — для оси (короче);
 *  period, step — подписи оси и подсказки; limit — { value, label } линией без подписи на поле;
 *  extra(point) — дополнительные строки подсказки (пик минуты у «запросов в секунду»);
 *  zero — ось от нуля (по умолчанию); размер базы — без: рост на гигабайты от нуля не виден;
 *  integer — деления оси только целые (соединения: «1, 1, 1, 0» у дробных делений);
 *  connect — соединять точки через пустые шаги (размер базы меряется раз в 10 минут);
 *  axis — показывать ось значений (у размера базы — нет: деления сливаются в одно «5,1 ГБ»).
 */
export const TimeChart = ({
    title, help = null, data = [], series, format, tickFormat = null, period, step, limit = null, extra = null,
    area = null, value = null, zero = true, integer = false, connect = false, axis = true,
}) => {
    const [table, setTable] = useState(false);
    const painted = useMemo(() => series.map((item, index) => ({ ...item, color: item.color || PALETTE[index] })), [series]);
    const filled = area === null ? painted.length === 1 : area;
    const any = data.some((point) => painted.some((item) => point[item.key] !== null && point[item.key] !== undefined));
    const peak = useMemo(() => Math.max(0, ...data.flatMap((point) => painted.map((item) => Number(point[item.key]) || 0))), [data, painted]);
    // Предел — линией, только когда ряд до него дотягивается хотя бы наполовину: иначе он сплющивает график.
    const showLimit = limit && limit.value && peak >= limit.value * 0.5;
    const tick = { fontSize: 11, fill: INK, fontFamily: APPLE_FONT };
    const Chart = filled ? AreaChart : LineChart;
    return (
        <figure className="min-w-0" aria-label={title}>
            <div className="grid items-start gap-2" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
                <figcaption className="min-w-0">
                    <div className="flex items-center gap-1.5">
                        <span className="truncate text-[13px] font-semibold text-slate-900">{title}</span>
                        {help && <IosHint text={help} label={`Что показывает «${title}»`} />}
                        {value !== null && value !== undefined && (
                            <span className="ml-1 shrink-0 text-[12px] tabular-nums text-slate-500">{value}</span>
                        )}
                    </div>
                    {painted.length > 1 && <Legend series={painted} />}
                </figcaption>
                <button type="button" onClick={() => setTable((on) => !on)} aria-pressed={table}
                        title={table ? 'Показать график' : 'Показать таблицей'} aria-label={table ? 'Показать график' : 'Показать таблицей'}
                        className={`grid h-7 w-7 shrink-0 place-items-center rounded-lg transition ${
                            table ? 'bg-slate-200/70 text-slate-700' : 'text-slate-400 hover:bg-slate-100 hover:text-slate-600'}`}>
                    <Table2 size={14} aria-hidden="true" />
                </button>
            </div>
            {!any ? (
                <div className="mt-2 grid place-items-center rounded-xl bg-slate-50 text-[12.5px] text-slate-400" style={{ height: CHART_HEIGHT }}>
                    Нет данных за период
                </div>
            ) : table ? (
                <div className="mt-2 overflow-auto" style={{ maxHeight: CHART_HEIGHT }}>
                    <table className="w-full text-[12.5px]">
                        <thead>
                            <tr className="text-left text-[11px] uppercase tracking-wide text-slate-400">
                                <th className="py-1.5 pr-3 font-medium">Время</th>
                                {painted.map((item) => <th key={item.key} className="py-1.5 pl-3 text-right font-medium">{item.name}</th>)}
                            </tr>
                        </thead>
                        <tbody>
                            {[...data].reverse().filter((point) => painted.some((item) => point[item.key] !== null && point[item.key] !== undefined)).map((point) => (
                                <tr key={point.t} className="border-t border-slate-100">
                                    <td className="whitespace-nowrap py-1.5 pr-3 text-slate-600">{pointRange(point.t, step)}</td>
                                    {painted.map((item) => (
                                        <td key={item.key} className="py-1.5 pl-3 text-right tabular-nums text-slate-900">
                                            {point[item.key] === null || point[item.key] === undefined ? '—' : format(point[item.key])}
                                        </td>
                                    ))}
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            ) : (
                <div className="mt-2" style={{ height: CHART_HEIGHT }}>
                    <ResponsiveContainer width="100%" height="100%">
                        <Chart data={data} margin={{ top: 6, right: 6, bottom: 0, left: 0 }}>
                            <CartesianGrid vertical={false} stroke={GRID} />
                            <XAxis dataKey="t" type="number" scale="time" domain={['dataMin', 'dataMax']}
                                   tickFormatter={axisTick(period)} tick={tick} tickLine={false}
                                   axisLine={{ stroke: GRID }} minTickGap={36} />
                            <YAxis tickFormatter={tickFormat || format} tick={tick} tickLine={false} axisLine={false}
                                   width={axis ? 52 : 0} hide={!axis} allowDecimals={!integer}
                                   domain={zero ? [0, 'auto'] : ['auto', 'auto']} />
                            {showLimit && <ReferenceLine y={limit.value} stroke={LIMIT} strokeWidth={1} ifOverflow="extendDomain" />}
                            <Tooltip cursor={{ stroke: '#cbd5e1', strokeWidth: 1 }} isAnimationActive={false}
                                     content={<Tip series={painted} format={format} step={step} extra={extra} />} />
                            {painted.map((item) => (filled ? (
                                <Area key={item.key} type="linear" dataKey={item.key} name={item.name} stroke={item.color}
                                      strokeWidth={2} fill={item.color} fillOpacity={0.1} connectNulls={connect}
                                      dot={false} activeDot={{ r: 4, strokeWidth: 2, stroke: '#fff' }} isAnimationActive={false} />
                            ) : (
                                <Line key={item.key} type="linear" dataKey={item.key} name={item.name} stroke={item.color}
                                      strokeWidth={2} connectNulls={connect} dot={false}
                                      activeDot={{ r: 4, strokeWidth: 2, stroke: '#fff' }} isAnimationActive={false} />
                            )))}
                        </Chart>
                    </ResponsiveContainer>
                </div>
            )}
            {showLimit && !table && any && (
                <div className="mt-1 text-[11px] text-slate-400">серая линия — {limit.label}</div>
            )}
        </figure>
    );
};
