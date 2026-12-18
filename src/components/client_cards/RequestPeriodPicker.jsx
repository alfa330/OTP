/* Период списка «Запросы» с точным временем (владелец, 18.12.2026: «нужно сделать чтобы можно было выбрать день и
 * точное время, от этого до этого, сделай аккуратно и удобно, в стиле ios/macos»).
 *
 * Чип — как у календаря портала. В панели — тот же календарь периода (IosDateRangeCalendar, эталон пикера), быстрые
 * периоды — сеткой по два (шесть в строку ломали «Прошлый месяц» на две строки), под ними — время «С» и «По»
 * полями IosTimePicker: набор с клавиатуры, часы и минуты — по шеврону. Время — у границ периода: «С 09:00» — с этого
 * часа первого дня, «По 13:00» — до 13:00 последнего (сервер: client_cards/rules.request_period).
 *
 * Выбор применяется сразу — список перечитывается на каждый день, а время — через миг после набора (поле отдаёт
 * значение по ходу набора, и список не дёргается на каждой цифре); «Готово» только закрывает панель. Пока
 * день не выбран, время недоступно: «с 09:00» неизвестно какого дня. «По» раньше «С» того же дня — поле краснеет и
 * такой выбор не уходит в список. «Весь день» снимает время, «Весь период» — и дни, и время.
 */
import React, { useEffect, useRef, useState } from 'react';
import { Calendar, ChevronUp } from 'lucide-react';

import { IosDateRangeCalendar, rangeLabel } from '../ui/DateRangePicker';
import IosTimePicker from '../ui/TimePicker';
import { periodTimeInverted, periodTimeLabel } from './cardRules';

const TIME_INPUT = 'h-9 w-full rounded-xl border-0 bg-slate-100 px-6 text-center text-[14px] tabular-nums text-slate-900 '
    + 'placeholder-slate-400 transition focus:bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/70 '
    + 'disabled:cursor-not-allowed disabled:opacity-40';
const TIME_INPUT_BAD = TIME_INPUT.replace('bg-slate-100', 'bg-rose-50 ring-2 ring-rose-300');
const TIME_SETTLE_MS = 450;

/** value: { from, to, fromTime, toTime }; onChange — тот же вид, только с годным выбором. */
export default function RequestPeriodPicker({ value, onChange, max, presets }) {
    const [open, setOpen] = useState(false);
    // Время — черновиком: «По» раньше «С» показываем красным, но в список не отдаём.
    const [times, setTimes] = useState({ fromTime: value.fromTime || '', toTime: value.toTime || '' });
    const ref = useRef(null);
    const triggerRef = useRef(null);
    const timerRef = useRef(null);
    useEffect(() => () => window.clearTimeout(timerRef.current), []);

    useEffect(() => {
        if (!open) setTimes({ fromTime: value.fromTime || '', toTime: value.toTime || '' });
    }, [open, value.fromTime, value.toTime]);

    useEffect(() => {
        if (!open) return undefined;
        // Клик мимо панели — закрыть; панель часов поля времени живёт в портале и помечена data-picker-panel.
        const onDown = (event) => {
            if (ref.current?.contains(event.target) || event.target.closest?.('[data-picker-panel]')) return;
            setOpen(false);
        };
        const onKey = (event) => {
            if (event.key !== 'Escape' || document.querySelector('[data-picker-panel]')) return;
            setOpen(false);
            triggerRef.current?.focus();
        };
        document.addEventListener('mousedown', onDown);
        document.addEventListener('keydown', onKey);
        return () => {
            document.removeEventListener('mousedown', onDown);
            document.removeEventListener('keydown', onKey);
        };
    }, [open]);

    const hasDays = Boolean(value.from || value.to);
    const next = { ...value, ...times };
    const inverted = periodTimeInverted(next);
    const apply = (patch, { settle = false } = {}) => {
        const draft = { ...value, ...times, ...patch };
        setTimes({ fromTime: draft.fromTime || '', toTime: draft.toTime || '' });
        window.clearTimeout(timerRef.current);
        if (periodTimeInverted(draft)) return;
        if (settle) timerRef.current = window.setTimeout(() => onChange(draft), TIME_SETTLE_MS);
        else onChange(draft);
    };
    const pickDays = ({ from, to }) => {
        // «Весь период» — без дней и без времени; другой день — время остаётся у новых границ.
        if (!from && !to) apply({ from: '', to: '', fromTime: '', toTime: '' });
        else apply({ from: from || '', to: to || '' });
    };
    const label = periodTimeLabel(value) || rangeLabel(value.from, value.to);
    // Строка под временем — только подсказка или ошибка: выбранный период и так подписан на чипе над панелью.
    const summary = !hasDays ? 'Сначала выберите день — время встанет у его начала и конца'
        : inverted ? '«По» раньше, чем «С»' : '';

    return (
        <div ref={ref} className="relative">
            <button ref={triggerRef} type="button" onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-haspopup="dialog"
                    className={`flex w-full items-center gap-2 rounded-xl px-3 py-2 text-[13px] font-medium transition ${
                        open ? 'bg-white text-slate-900 ring-2 ring-blue-500/70' : 'bg-slate-100 text-slate-700 hover:bg-slate-200/80'}`}>
                <Calendar size={14} className="shrink-0 text-slate-400" />
                <span className="min-w-0 flex-1 truncate text-left tabular-nums">{label}</span>
                <ChevronUp size={13} className={`shrink-0 text-slate-400 transition-transform ${open ? '' : 'rotate-180'}`} />
            </button>
            {open && (
                <div role="dialog" aria-label="Период и время" className="absolute left-0 top-full z-50 mt-2 motion-safe:animate-popover-in">
                    <IosDateRangeCalendar
                        from={value.from} to={value.to} max={max} presets={presets} presetColumns={2}
                        onChange={pickDays}
                        footer={(
                            <div className="mt-2.5 border-t border-slate-100 pt-2.5">
                                <div className="mb-1.5 flex items-center justify-between px-0.5">
                                    <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">Время</span>
                                    {(times.fromTime || times.toTime) && (
                                        <button type="button" onClick={() => apply({ fromTime: '', toTime: '' })}
                                                className="rounded-md px-1.5 py-0.5 text-[12px] font-medium text-blue-600 transition hover:bg-blue-50">
                                            Весь день
                                        </button>
                                    )}
                                </div>
                                <div className="grid grid-cols-2 gap-2">
                                    <label className="min-w-0">
                                        <span className="mb-1 block px-0.5 text-[11.5px] text-slate-500">С</span>
                                        <IosTimePicker value={times.fromTime} onChange={(fromTime) => apply({ fromTime }, { settle: true })} disabled={!value.from}
                                                       placeholder="00:00" defaultTime="09:00" className="w-full" inputClassName={TIME_INPUT}
                                                       ariaLabel="Время начала периода" />
                                    </label>
                                    <label className="min-w-0">
                                        <span className="mb-1 block px-0.5 text-[11.5px] text-slate-500">По</span>
                                        <IosTimePicker value={times.toTime} onChange={(toTime) => apply({ toTime }, { settle: true })} disabled={!value.to}
                                                       placeholder="23:59" defaultTime="18:00" className="w-full"
                                                       inputClassName={inverted ? TIME_INPUT_BAD : TIME_INPUT} ariaLabel="Время конца периода" />
                                    </label>
                                </div>
                                {summary && (
                                    <p className={`mt-2 text-center text-[11.5px] tabular-nums ${inverted ? 'text-rose-600' : 'text-slate-500'}`}>
                                        {summary}
                                    </p>
                                )}
                                <button type="button" onClick={() => { setOpen(false); triggerRef.current?.focus(); }}
                                        className="mt-2.5 w-full rounded-xl bg-blue-600 py-2 text-[13px] font-semibold text-white shadow-sm transition hover:bg-blue-700 active:scale-[0.98]">
                                    Готово
                                </button>
                            </div>
                        )}
                    />
                </div>
            )}
        </div>
    );
}
