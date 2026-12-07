import React, { useEffect, useState } from 'react';
import { Check, Copy } from 'lucide-react';
import { IosModal } from '../ui/ios';
import { Group, GroupRow, GroupTitle } from '../fixed_assets/fixedAssetsUi';
import { TimeChart } from './DbCharts';
import { Notice } from './dbUi';
import {
    PERIOD_WORD, bytes, duration, errorText, hitPercent, moment, num, percent, rate,
} from './dbMonitorMeta';

/*
 * Карточка запроса: полный текст (нормализованный — $1 вместо значений, личных данных в нём нет), итоги
 * за период и ход по окнам сборщика, ниже — счётчики самой базы «с начала учёта». База обнуляет свою
 * статистику каждые несколько часов, поэтому «с начала учёта» — короткое окно, и время его начала
 * подписано; итоги периода — из истории сборщика.
 *
 * Два графика, а не один с двумя осями: вызовы и среднее время — разные величины.
 */
export default function DbQueryCard({ open, refId, api, period, onClose }) {
    const [data, setData] = useState(null);
    const [error, setError] = useState('');
    const [copied, setCopied] = useState(false);

    useEffect(() => {
        let alive = true;
        setError('');
        api.get(`/queries/${refId}`, { period })
            .then(({ data: body }) => { if (alive) setData(body); })
            .catch((requestError) => { if (alive) setError(errorText(requestError, 'Запрос не открылся — попробуйте ещё раз')); });
        return () => { alive = false; };
    }, [api, refId, period]);

    const copy = () => {
        if (!data?.query?.text || !navigator.clipboard) return;
        navigator.clipboard.writeText(data.query.text).then(() => {
            setCopied(true);
            window.setTimeout(() => setCopied(false), 1600);
        }).catch(() => {});
    };

    const query = data?.query || {};
    const totals = data?.totals || {};
    const current = data?.now;
    const word = PERIOD_WORD[data?.period?.code] || '';
    const title = (query.tables || []).length ? query.tables.slice(0, 3).join(' · ') : 'Запрос';
    return (
        <IosModal open={open} onClose={onClose} title={title} maxWidth="max-w-3xl"
                  subtitle={[query.role && `учётка ${query.role}`, query.toplevel === false ? 'внутри функции или триггера' : null].filter(Boolean).join(' · ') || undefined}>
            {error && <Notice>{error}</Notice>}
            {!data && !error && <div className="py-10 text-center text-[13.5px] text-slate-500">Загружаем запрос…</div>}
            {data && (
                <div className="space-y-5">
                    <section>
                        <GroupTitle right={query.text ? (
                            <button type="button" onClick={copy}
                                    className="inline-flex items-center gap-1 text-[12.5px] font-semibold text-blue-600 hover:text-blue-700">
                                {copied ? <Check size={14} /> : <Copy size={14} />} {copied ? 'Скопировано' : 'Скопировать'}
                            </button>
                        ) : null}>Текст запроса</GroupTitle>
                        <pre className="max-h-[260px] overflow-auto whitespace-pre-wrap break-words rounded-2xl bg-slate-50 p-3.5 font-mono text-[12px] leading-relaxed text-slate-800 ring-1 ring-slate-200/70">
                            {query.text || 'Текст не сохранился: статистику запросов на сервере сбросили раньше, чем сборщик его записал'}
                        </pre>
                    </section>

                    <section>
                        <GroupTitle>Итоги {word}</GroupTitle>
                        <Group>
                            <GroupRow label="Вызовов">{`${num(totals.calls)} · ${percent(totals.share_calls)} всех`}</GroupRow>
                            <GroupRow label="Время работы">{`${duration(totals.exec_ms)} · ${percent(totals.share_time)} всего`}</GroupRow>
                            <GroupRow label="В среднем">{duration(totals.mean_ms)}</GroupRow>
                            <GroupRow label="Строк">{num(totals.rows)}</GroupRow>
                            <GroupRow label="Прочитано с диска">{totals.read_bytes ? bytes(totals.read_bytes) : 'ничего'}</GroupRow>
                        </Group>
                    </section>

                    <div className="grid gap-5" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(min(100%, 300px), 1fr))' }}>
                        <TimeChart title="Вызовов" data={data.series} series={[{ key: 'calls', name: 'вызовов' }]}
                                   format={num} period={data.period?.code} step={data.period?.step || 600} integer />
                        <TimeChart title="Среднее время, мс" data={data.series} series={[{ key: 'mean_ms', name: 'в среднем' }]}
                                   format={duration} tickFormat={rate} period={data.period?.code} step={data.period?.step || 600} area={false} />
                    </div>

                    {current && (
                        <section>
                            <GroupTitle>По счётчикам базы с {moment(current.since)}</GroupTitle>
                            <Group>
                                <GroupRow label="Вызовов">{num(current.calls)}</GroupRow>
                                <GroupRow label="Среднее · разброс">{`${duration(current.mean_ms)} ± ${duration(current.stddev_ms)}`}</GroupRow>
                                <GroupRow label="Самый быстрый · самый долгий">{`${duration(current.min_ms)} · ${duration(current.max_ms)}`}</GroupRow>
                                <GroupRow label="Строк за вызов">{current.calls ? rate(current.rows / current.calls) : '—'}</GroupRow>
                                <GroupRow label="Из кэша">{hitPercent(current.hit_ratio)}</GroupRow>
                                <GroupRow label="Временные файлы">{current.temp_bytes ? bytes(current.temp_bytes) : 'нет'}</GroupRow>
                                <GroupRow label="Записано в журнал (WAL)">{current.wal_bytes ? bytes(current.wal_bytes) : 'нет'}</GroupRow>
                            </Group>
                        </section>
                    )}
                </div>
            )}
        </IosModal>
    );
}
