import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Activity, ArrowLeftRight, Database, Hourglass, Plug, Timer } from 'lucide-react';
import { Group, GroupRow } from '../fixed_assets/fixedAssetsUi';
import { TimeChart } from './DbCharts';
import { Block, Notice, QueryRow, Tile, TILE_GRID, CHART_GRID, TWO_COLUMNS } from './dbUi';
import {
    PERIOD_WORD, bytes, compact, duration, errorText, hitPercent, moment, num, percent, rate, seconds,
} from './dbMonitorMeta';

/*
 * «Обзор»: что с базой сейчас и как было за период.
 *
 * Плитки — «сейчас» (последняя минута сборщика), под числом — то же за период одной строкой. Ниже —
 * три блока графиков: нагрузка (запросы, их среднее время, транзакции, запись строк), соединения портала
 * и диск. Внизу — итоги периода строками и пять запросов, съевших больше всего времени: с них начинают,
 * когда «база тормозит».
 *
 * Данные перечитываются раз в минуту, пока вкладка на экране; при перечитывании прежний вид остаётся
 * (без заготовок и прыжков) — графики только бледнеют.
 */
const REFRESH_MS = 60000;
const LONG_QUERY_WARN_S = 10;

const HELP = {
    qps: 'Сколько SQL-запросов база выполняет в секунду — запросы портала, по счётчикам pg_stat_statements. Под числом — среднее и самая нагруженная минута периода.',
    avg: 'Сколько в среднем длится один запрос базы. Растёт — база отвечает медленнее: смотрите вкладку «Запросы».',
    conn: 'Соединения портала с базой (все поды) и предел учётки. Упрётся в предел — новые поды не смогут подключиться.',
    tps: 'Завершённых транзакций в секунду — фиксаций и откатов.',
    size: 'Размер базы на диске — данные, индексы и служебное. Замер раз в 10 минут.',
    long: 'Дольше всего выполняющийся сейчас запрос портала. Минуты — признак зависшего отчёта или блокировки: смотрите вкладку «Сейчас».',
    load: 'Сколько работы делает база. Скорости — средние за точку графика; в подсказке — и самая нагруженная минута.',
    conns: 'Соединения учётки портала по состояниям. «Транзакция открыта» — соединение начало транзакцию и молчит: держит блокировки, пока не закончит.',
    disk: 'Чтение с диска — то, чего не нашлось в памяти базы (кэше). Почти всё должно браться из кэша.',
    top: 'Запросы, на которые база потратила больше всего времени за период (не длиннее недели). Нажмите — откроется текст и ход по времени.',
};

export default function DbOverview({ api, period, visible, onOpenQuery, onShowQueries }) {
    const [data, setData] = useState(null);
    const [error, setError] = useState('');
    const [loading, setLoading] = useState(false);
    const asked = useRef(0);

    const load = useCallback(() => {
        const ticket = asked.current + 1;
        asked.current = ticket;
        setLoading(true);
        return api.get('/overview', { period })
            .then(({ data: body }) => {
                if (asked.current !== ticket) return;
                setData(body);
                setError('');
            })
            .catch((requestError) => {
                if (asked.current === ticket) setError(errorText(requestError, 'Обзор не загрузился — попробуйте ещё раз'));
            })
            .finally(() => { if (asked.current === ticket) setLoading(false); });
    }, [api, period]);

    useEffect(() => { if (visible) load(); }, [visible, load]);
    useEffect(() => {
        if (!visible) return undefined;
        const timer = window.setInterval(() => {
            if (document.visibilityState === 'visible') load();
        }, REFRESH_MS);
        return () => window.clearInterval(timer);
    }, [visible, load]);

    if (!data) {
        return error ? <Notice>{error}</Notice> : <div className="py-16 text-center text-[13.5px] text-slate-500">Загружаем показатели…</div>;
    }

    const { now = {}, totals = {}, limits = {}, collector = {}, series = [], top = [] } = data;
    const step = data.period?.step || 900;
    const word = PERIOD_WORD[data.period?.code] || '';
    const roleLimit = limits.role_limit || limits.max_connections || null;
    const connShare = roleLimit && now.conn_app !== null && now.conn_app !== undefined ? now.conn_app / roleLimit : null;
    const sizeGrowth = now.db_size_bytes && now.db_size_day_ago ? now.db_size_bytes - now.db_size_day_ago : null;
    const longWarn = now.longest_query_s !== null && now.longest_query_s !== undefined && now.longest_query_s >= LONG_QUERY_WARN_S;
    const collectedFrom = collector.first_sample_at && data.period?.start && collector.first_sample_at > data.period.start
        ? collector.first_sample_at : null;
    const sizes = series.map((point) => point.db_size_bytes).filter((value) => value !== null && value !== undefined);
    const sizeChange = sizes.length > 1
        ? `${sizes[sizes.length - 1] - sizes[0] >= 0 ? '+' : ''}${bytes(sizes[sizes.length - 1] - sizes[0])} ${word}` : null;

    return (
        <div className={`space-y-6 transition-opacity ${loading ? 'opacity-70' : ''}`}>
            {!collector.last_sample_at && (
                <Notice>Сбор показателей ещё не начался — он идёт на воркере портала и начнётся после его выкладки. Сеансы и таблицы уже видны во вкладках «Сейчас» и «Таблицы».</Notice>
            )}
            {collector.last_sample_at && collector.stale && (
                <Notice>Сборщик молчит с {moment(collector.last_sample_at)} — показаны данные до этого времени.</Notice>
            )}
            {error && <Notice>{error}</Notice>}

            <div style={TILE_GRID}>
                <Tile icon={Activity} tone="blue" label="Запросов в секунду" help={HELP.qps}
                      value={collector.statements ? rate(now.qps) : '—'}
                      sub={collector.statements
                          ? `в среднем ${rate(totals.qps_avg)}, пик ${rate(totals.qps_peak)}`
                          : 'статистика запросов на базе выключена'} />
                <Tile icon={Timer} tone="violet" label="Время запроса" help={HELP.avg}
                      value={duration(now.avg_ms)} sub={`${word} ${duration(totals.avg_ms)}`} />
                <Tile icon={Plug} tone="green" label="Соединения портала" help={HELP.conn}
                      value={num(now.conn_app)} unit={roleLimit ? `из ${num(roleLimit)}` : null}
                      meter={connShare}
                      alert={connShare >= 0.9 ? { tone: 'rose', word: 'у предела' } : connShare >= 0.7 ? { tone: 'amber', word: 'близко к пределу' } : null}
                      sub={`пик ${word} ${num(totals.conn_app_max)}`} />
                <Tile icon={ArrowLeftRight} tone="slate" label="Транзакций в секунду" help={HELP.tps}
                      value={rate(now.tps)} sub={`в среднем ${rate(totals.tps_avg)}`} />
                <Tile icon={Database} tone="blue" label="Размер базы" help={HELP.size}
                      value={bytes(now.db_size_bytes)}
                      sub={sizeGrowth !== null ? `${sizeGrowth >= 0 ? '+' : ''}${bytes(sizeGrowth)} за сутки` : null} />
                <Tile icon={Hourglass} tone="slate" label="Долгий запрос" help={HELP.long}
                      value={now.longest_query_s ? seconds(now.longest_query_s) : 'нет'}
                      alert={longWarn ? { tone: 'amber', word: 'долго' } : null}
                      sub={totals.longest_query_s ? `${word} до ${seconds(totals.longest_query_s)}` : null} />
            </div>

            <Block title="Нагрузка" help={HELP.load}
                   right={collectedFrom ? <span className="text-[12px] text-slate-400">данные с {moment(collectedFrom)}</span> : null}>
                <div style={CHART_GRID}>
                    <TimeChart title="Запросов в секунду" data={series} series={[{ key: 'qps', name: 'запросов в секунду' }]}
                               format={rate} tickFormat={compact} period={data.period?.code} step={step}
                               extra={(point) => (point.qps_peak ? [{ label: 'самая нагруженная минута', value: rate(point.qps_peak) }] : [])} />
                    {/* Единица — в заголовке, ось — числами: «0,45 мс» на оси шириной 52 px ломалось в две строки. */}
                    <TimeChart title="Среднее время запроса, мс" data={series} series={[{ key: 'avg_ms', name: 'среднее время' }]}
                               format={duration} tickFormat={rate} period={data.period?.code} step={step} area={false} />
                    <TimeChart title="Транзакций в секунду" data={series} series={[{ key: 'tps', name: 'транзакций в секунду' }]}
                               format={rate} tickFormat={compact} period={data.period?.code} step={step} area={false} />
                    <TimeChart title="Записано строк в секунду" data={series}
                               series={[{ key: 'rows_written_s', name: 'строк в секунду' }]}
                               format={rate} tickFormat={compact} period={data.period?.code} step={step} area={false} />
                </div>
            </Block>

            <Block title="Соединения" help={HELP.conns}>
                <div style={CHART_GRID}>
                    <TimeChart title="Соединения портала" data={series} series={[{ key: 'conn_app_max', name: 'соединений, наибольшее' }]}
                               format={num} period={data.period?.code} step={step} area={false} integer
                               limit={roleLimit ? { value: roleLimit, label: `предел учётки, ${num(roleLimit)}` } : null} />
                    <TimeChart title="Заняты" data={series}
                               series={[{ key: 'conn_active', name: 'выполняют запрос' },
                                        { key: 'conn_idle_tx_max', name: 'транзакция открыта' },
                                        { key: 'conn_waiting_max', name: 'ждут блокировку' }]}
                               format={(value) => rate(value)} tickFormat={num} period={data.period?.code} step={step} integer />
                </div>
            </Block>

            <Block title="Диск" help={HELP.disk}>
                <div style={CHART_GRID}>
                    <TimeChart title="Чтение с диска в секунду" data={series} series={[{ key: 'read_bps', name: 'в секунду' }]}
                               format={(value) => `${bytes(value)}/с`} tickFormat={bytes} period={data.period?.code} step={step}
                               value={totals.cache_hit !== null && totals.cache_hit !== undefined ? `из кэша ${hitPercent(totals.cache_hit)}` : null} />
                    {/* Размер меняется на мегабайты при 5 ГБ: деления оси были бы все «5,1 ГБ». Видна форма линии,
                        прирост за период — числом в заголовке, точное значение — в подсказке. Замер раз в 10 минут —
                        точки соединяются через пустые шаги. */}
                    <TimeChart title="Размер базы" data={series} series={[{ key: 'db_size_bytes', name: 'размер' }]}
                               format={bytes} period={data.period?.code} step={step} area={false} zero={false}
                               connect axis={false} value={sizeChange} />
                </div>
            </Block>

            <div style={TWO_COLUMNS}>
                <section className="min-w-0">
                    <div className="mb-2 flex items-baseline gap-2 px-1">
                        <span className="text-[17px] font-bold tracking-tight text-slate-900">Итоги {word}</span>
                        {/* Сбор начался позже начала периода — итог не «за час», а за то, что успели снять. */}
                        {collectedFrom && <span className="text-[12px] text-slate-400">по данным с {moment(collectedFrom)}</span>}
                    </div>
                    <Group>
                        <GroupRow label="Запросов">{collector.statements ? compact(totals.queries) : '—'}</GroupRow>
                        <GroupRow label="Время работы запросов">{totals.exec_seconds !== null && totals.exec_seconds !== undefined ? seconds(totals.exec_seconds) : '—'}</GroupRow>
                        <GroupRow label="Транзакций">{`${compact(totals.transactions)}${totals.transactions ? ` · откатов ${percent(totals.rollbacks / totals.transactions, 2)}` : ''}`}</GroupRow>
                        <GroupRow label="Записано строк">{compact(totals.rows_written)}</GroupRow>
                        <GroupRow label="Прочитано с диска">{`${bytes(totals.disk_read_bytes)} · из кэша ${hitPercent(totals.cache_hit)}`}</GroupRow>
                        <GroupRow label="Временные файлы">{totals.temp_files ? `${num(totals.temp_files)} · ${bytes(totals.temp_bytes)}` : 'нет'}</GroupRow>
                        <GroupRow label="Взаимные блокировки">{totals.deadlocks ? num(totals.deadlocks) : 'нет'}</GroupRow>
                        <GroupRow label="Ждали блокировку, наибольшее">{totals.conn_waiting_max ? num(totals.conn_waiting_max) : 'никто'}</GroupRow>
                        <GroupRow label="Postgres">{[limits.version, limits.database].filter(Boolean).join(' · база ') || null}</GroupRow>
                    </Group>
                </section>
                <section className="min-w-0">
                    <div className="mb-2 grid items-end gap-2 px-1" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
                        <span className="truncate text-[17px] font-bold tracking-tight text-slate-900">
                            Тяжёлые запросы {PERIOD_WORD[data.top_period] || word}
                        </span>
                        <button type="button" onClick={onShowQueries}
                                className="text-[13px] font-semibold text-blue-600 hover:text-blue-700">Все запросы</button>
                    </div>
                    <Group className="overflow-hidden">
                        {top.length ? top.map((item) => <QueryRow key={item.ref} item={item} onOpen={onOpenQuery} />) : (
                            <div className="px-4 py-6 text-center text-[13px] text-slate-500">
                                {collector.statements ? 'Запросов за период ещё нет — разрез пишется раз в 10 минут' : 'Статистика запросов на этой базе выключена'}
                            </div>
                        )}
                    </Group>
                </section>
            </div>
        </div>
    );
}
