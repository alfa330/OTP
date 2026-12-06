import React, { useEffect, useState } from 'react';
import { IosModal, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';
import { IMPORT_PAST_DAYS_READ_SECONDS, importPastDaysSummary, readSecondsLeft } from './importPastDays';

/*
 * Окно «Импорт затронет прошедшие дни» (импорт графика из Excel, «Графики работы»).
 * Зачем и когда — в ./importPastDays.js. «Принять» недоступна первые 5 секунд:
 * отсчёт идёт прямо на кнопке, «Отмена» доступна сразу.
 */

/* Отсчёт «на прочтение»: заново с каждым открытием окна и с каждым новым ответом
   сервера (resetKey), пока окно закрыто — стоит на полном времени. */
export function useReadCountdown(active, resetKey, total = IMPORT_PAST_DAYS_READ_SECONDS) {
    const [openedAt, setOpenedAt] = useState(null);
    const [now, setNow] = useState(0);
    useEffect(() => {
        if (!active) {
            setOpenedAt(null);
            return undefined;
        }
        const start = Date.now();
        setOpenedAt(start);
        setNow(start);
        const timer = setInterval(() => {
            const tick = Date.now();
            setNow(tick);
            if (readSecondsLeft(start, tick, total) <= 0) clearInterval(timer);
        }, 200);
        return () => clearInterval(timer);
    }, [active, resetKey, total]);
    return openedAt == null ? total : readSecondsLeft(openedAt, now, total);
}

export function ImportPastDaysConfirmContent({ summary }) {
    return (
        <div className="space-y-3">
            <div className="rounded-xl bg-amber-50 px-4 py-3 ring-1 ring-amber-200/70">
                <div className="text-[11px] font-semibold uppercase tracking-wider text-amber-700">
                    Прошедшие дни в файле
                </div>
                <div className="mt-1 text-[17px] font-semibold tabular-nums text-slate-900">{summary.period}</div>
                {summary.countsLine && (
                    <div className="mt-0.5 text-[13px] text-slate-600">{summary.countsLine}</div>
                )}
            </div>
            <p className="text-[13.5px] leading-snug text-slate-600">
                Графики этих дней заменятся данными файла, а часы, опоздания и штрафы за них пересчитаются.
                Проверьте месяц в шапке файла.
            </p>
            {summary.filePeriod && (
                <p className="text-[12.5px] leading-snug text-slate-500">
                    Все даты файла: <span className="tabular-nums">{summary.filePeriod}</span> — после «Принять»
                    загрузятся вместе.
                </p>
            )}
        </div>
    );
}

export function ImportPastDaysConfirmFooter({ secondsLeft, onCancel, onAccept }) {
    const waiting = secondsLeft > 0;
    return (
        <div className="flex w-full flex-col gap-2 sm:flex-row sm:justify-end">
            <button type="button" className={`${iosBtnSecondary} w-full sm:w-auto`} onClick={onCancel}>
                Отмена
            </button>
            <button
                type="button"
                className={`${iosBtnPrimary} w-full sm:w-auto sm:min-w-[132px]`}
                disabled={waiting}
                aria-disabled={waiting}
                onClick={() => { if (!waiting) onAccept?.(); }}
            >
                {waiting ? <span className="tabular-nums">Принять ({secondsLeft})</span> : 'Принять'}
            </button>
        </div>
    );
}

export default function ImportPastDaysConfirm({ open, payload, fileName = '', onCancel, onAccept }) {
    const secondsLeft = useReadCountdown(!!open, payload);
    const summary = importPastDaysSummary(payload);
    return (
        <IosModal
            open={!!open}
            onClose={onCancel}
            title="Импорт затронет прошедшие дни"
            subtitle={fileName ? `Файл: ${fileName}` : undefined}
            maxWidth="max-w-md"
            footer={<ImportPastDaysConfirmFooter secondsLeft={secondsLeft} onCancel={onCancel} onAccept={onAccept} />}
        >
            <ImportPastDaysConfirmContent summary={summary} />
        </IosModal>
    );
}
