import React from 'react';
import { rateByMonthRows } from './rateByMonth';

/* «Ставка по месяцам» над историей изменений сотрудника (IC-359, 05.12.2026).
   Месяц — плашкой «дек 2026 · 0.5»; где ставка сменилась по сравнению с
   месяцем раньше — синим. Пусто — ничего не рисуем: у роли без ставки или у
   старого сервера строка просто не появляется. */
const RateByMonthStrip = ({ items, className = '' }) => {
    const rows = rateByMonthRows(items);
    if (!rows.length) return null;
    return (
        <section className={className} aria-label="Ставка по месяцам">
            <div className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">Ставка по месяцам</div>
            <ul className="mt-1.5 flex flex-wrap gap-1.5">
                {rows.map((row) => (
                    <li
                        key={row.month}
                        title={row.changed ? 'С этого месяца ставка другая' : undefined}
                        className={`flex items-baseline gap-1.5 rounded-lg border px-2 py-1 text-[12px] ${row.changed ? 'border-blue-200 bg-blue-50' : 'border-slate-200 bg-slate-50'}`}
                    >
                        <span className="text-slate-500">{row.label}</span>
                        <span className={`font-semibold tabular-nums ${row.changed ? 'text-blue-700' : 'text-slate-800'}`}>{row.rateLabel}</span>
                    </li>
                ))}
            </ul>
        </section>
    );
};

export default RateByMonthStrip;
