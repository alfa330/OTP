/* «Аналитика» запросов между отделами (IC-370, п. 9): «количество поступивших, решённых,
 * находящихся в работе и просроченных запросов, время принятия и решения, количество возвратов
 * в работу — в разрезе отделов, типов запросов и исполнителей».
 *
 * Сверху — ряд показателей за период (плитки, а не график: это несколько итоговых чисел),
 * под ним — одна таблица разреза, который выбран сегментом: отделы, типы или исполнители
 * (три таблицы разом — шум; главное сразу, остальное в клик). Время — медианой: один
 * запрос, пролежавший неделю, не делает «обычное» время в разы больше настоящего; так и
 * подписано под «i». Просрочка — красным и словом, не только цветом.
 *
 * Тем, кто ведёт все запросы отдела, — весь отдел; руководителю отдела-получателя — его
 * отделы (решает сервер, client_cards/service.py: analytics).
 */
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { AlarmClock, BarChart3 } from 'lucide-react';

import InfoHint from '../common/InfoHint';
import IosDateRangePicker from '../ui/DateRangePicker';
import { IosSegmented, iosBtnSecondary, iosCard } from '../ui/ios';
import { DIRECTION_FILTERS, almatyToday, errorText, fmtDuration, periodPreset } from './cardRules';
import { periodPresets } from './JournalTab';
import { EmptyState, Spinner } from './ui';

const GROUPS = [
    { value: 'destination', label: 'По отделам', first: 'Отдел' },
    { value: 'type', label: 'По типам', first: 'Тип запроса' },
    { value: 'assignee', label: 'По исполнителям', first: 'Исполнитель' },
];

const MEDIAN_HINT = 'Медиана: половина запросов уложилась в это время, половина — нет. Один запрос, пролежавший '
    + 'неделю, её почти не сдвигает — в отличие от среднего.';

const Tile = ({ label, value, sub = '', hint = '', alert = false }) => (
    <div className={`${iosCard} px-4 py-3`}>
        <div className="flex items-center text-[12px] text-slate-500">
            <span>{label}</span>
            {hint && <InfoHint side="left" className="ml-1.5 align-middle" text={hint} />}
        </div>
        <div className={`mt-1 flex items-center gap-1.5 text-[22px] font-semibold tabular-nums leading-tight ${alert ? 'text-rose-600' : 'text-slate-900'}`}>
            {alert && <AlarmClock size={18} aria-hidden="true" className="shrink-0" />}
            {value}
        </div>
        {sub && <div className="text-[12px] tabular-nums text-slate-500">{sub}</div>}
    </div>
);

const COLUMNS = 'grid-cols-[minmax(160px,1.6fr)_repeat(9,minmax(76px,1fr))]';

export default function AnalyticsTab({ api, departmentId, toast, directions = false }) {
    const [range, setRange] = useState(() => periodPreset('month', almatyToday()));
    // Входящие и исходящие звонки (18.12.2026) — фильтром; '' — все.
    const [direction, setDirection] = useState('');
    const [group, setGroup] = useState(GROUPS[0].value);
    const [data, setData] = useState(null);
    const [failed, setFailed] = useState('');
    const [loading, setLoading] = useState(false);

    const params = useMemo(() => ({ department_id: departmentId, from: range.from, to: range.to,
        direction: direction || undefined }), [departmentId, range, direction]);

    const load = useCallback(async () => {
        setLoading(true);
        try {
            const { data: body } = await api.analytics(params);
            setData(body);
            setFailed('');
        } catch (error) {
            setFailed(errorText(error, 'Аналитика не загрузилась'));
            if (data) toast(errorText(error, 'Аналитика не загрузилась'), 'error');
        } finally {
            setLoading(false);
        }
        // data — только чтобы не прятать прежние цифры за ошибкой обновления.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [api, params]);
    useEffect(() => { load(); }, [load]);

    const total = data?.total;
    const rows = (data && data[group]) || [];
    const meta = GROUPS.find((item) => item.value === group);

    return (
        <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
                <IosDateRangePicker from={range.from} to={range.to} max={almatyToday()} presets={periodPresets()}
                                    onChange={({ from, to }) => { if (from && to) setRange({ from, to }); }} />
                {directions && (
                    <IosSegmented value={direction} options={DIRECTION_FILTERS} onChange={setDirection} ariaLabel="Какие звонки"
                                  className="h-9" />
                )}
                {/* Пояснение к периоду — у правого края: ряд от края до края, как во вкладках рядом (18.12.2026). */}
                <span className="text-[12.5px] text-slate-500 sm:ml-auto">Считаются запросы, созданные за период</span>
            </div>

            {failed && !data && (
                <div className={iosCard}>
                    <EmptyState title={failed}>
                        <button type="button" onClick={load} className={`${iosBtnSecondary} mt-4`}>Повторить</button>
                    </EmptyState>
                </div>
            )}
            {!failed && !data && <Spinner text="Считаем аналитику…" />}

            {total && total.received === 0 && (
                <div className={iosCard}>
                    <EmptyState icon={BarChart3} title="За этот период запросов нет"
                                text="Выберите другой период — аналитика считается по запросам, созданным в нём." />
                </div>
            )}

            {total && total.received > 0 && (
                <div className={`space-y-4 transition-opacity ${loading ? 'opacity-60' : ''}`} aria-busy={loading}>
                    <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
                        <Tile label="Поступило" value={total.received} />
                        <Tile label="Решено" value={total.resolved} sub={total.cancelled ? `отменено ${total.cancelled}` : ''} />
                        <Tile label="В работе" value={total.open} hint="Запросы периода, которые ещё не решены и не отменены — на сегодня." />
                        <Tile label="Просрочено" value={total.overdue_ever} alert={total.overdue_now > 0}
                              sub={total.overdue_now ? `сейчас ${total.overdue_now}` : ''}
                              hint="Сколько запросов хоть раз нарушили срок: не приняты или не решены вовремя. «Сейчас» — просрочены в эту минуту." />
                        <Tile label="Принятие в работу" value={fmtDuration(total.accept_median)} hint={MEDIAN_HINT} />
                        <Tile label="Первый ответ" value={fmtDuration(total.reply_median)} hint={MEDIAN_HINT} />
                        <Tile label="Решение" value={fmtDuration(total.resolve_median)} hint={MEDIAN_HINT} />
                        <Tile label="Возвраты в работу" value={total.reopens}
                              hint="Сколько раз авторы возвращали закрытые запросы в работу: вопрос остался нерешённым." />
                    </div>

                    <div className="space-y-2">
                        <IosSegmented value={group} options={GROUPS} onChange={setGroup} ariaLabel="Разрез аналитики" />
                        <div className={`${iosCard} thin-scroll overflow-x-auto`}>
                            <div className="min-w-[940px]">
                                <div className={`grid ${COLUMNS} items-center gap-3 border-b border-slate-100 px-4 py-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400`}>
                                    <span>{meta.first}</span>
                                    <span className="text-right">Поступило</span>
                                    <span className="text-right">Решено</span>
                                    <span className="text-right">Отменено</span>
                                    <span className="text-right">В работе</span>
                                    <span className="text-right">Просрочено</span>
                                    <span className="text-right">Принятие</span>
                                    <span className="text-right">Ответ</span>
                                    <span className="text-right">Решение</span>
                                    <span className="text-right">Возвраты</span>
                                </div>
                                <div className="divide-y divide-slate-100">
                                    {rows.map((row) => (
                                        <div key={`${group}:${row.id ?? 'none'}`} className={`grid ${COLUMNS} items-center gap-3 px-4 py-2 text-[13px]`}>
                                            <span className={`min-w-0 truncate ${row.id === null ? 'text-slate-500' : 'font-medium text-slate-900'}`}>{row.title}</span>
                                            <span className="text-right tabular-nums text-slate-900">{row.received}</span>
                                            <span className="text-right tabular-nums text-slate-700">{row.resolved}</span>
                                            <span className="text-right tabular-nums text-slate-700">{row.cancelled}</span>
                                            <span className="text-right tabular-nums text-slate-700">{row.open}</span>
                                            <span className={`text-right tabular-nums ${row.overdue_ever ? 'font-medium text-rose-600' : 'text-slate-400'}`}>
                                                {row.overdue_ever}
                                            </span>
                                            <span className="text-right tabular-nums text-slate-700">{fmtDuration(row.accept_median)}</span>
                                            <span className="text-right tabular-nums text-slate-700">{fmtDuration(row.reply_median)}</span>
                                            <span className="text-right tabular-nums text-slate-700">{fmtDuration(row.resolve_median)}</span>
                                            <span className="text-right tabular-nums text-slate-700">{row.reopens}</span>
                                        </div>
                                    ))}
                                </div>
                            </div>
                        </div>
                    </div>
                </div>
            )}
        </div>
    );
}
