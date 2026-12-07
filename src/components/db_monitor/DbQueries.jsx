import React, { useCallback, useEffect, useRef, useState } from 'react';
import { IosSegmented } from '../ui/ios';
import { Group, Pager, SearchField, SEARCH_WIDTH, useDebounced } from '../fixed_assets/fixedAssetsUi';
import { Notice, QueryRow } from './dbUi';
import { PERIOD_WORD, compact, errorText, num, percent, seconds } from './dbMonitorMeta';

/*
 * «Запросы»: на что база тратит время. Список — по убыванию выбранного: всего времени (по умолчанию —
 * это и есть нагрузка), числа вызовов, среднего времени, строк, чтения с диска. Доля — от итога всех
 * запросов периода, вместе с теми, что ниже верха (сборщик хранит их одной суммой), поэтому последней
 * строкой — «остальные». Поиск — по тексту запроса: имя таблицы находит всё, что её читает и пишет.
 */
/* По 20 на страницу: сотня строк лентой — та самая стена текста; страница — один взгляд. */
const PAGE = 20;
const SORTS = [
    { value: 'time', label: 'По времени' },
    { value: 'calls', label: 'По вызовам' },
    { value: 'mean', label: 'По среднему' },
    { value: 'rows', label: 'По строкам' },
    { value: 'read', label: 'С диска' },
];

export default function DbQueries({ api, period, visible, onOpenQuery }) {
    const [sort, setSort] = useState('time');
    const [search, setSearch] = useState('');
    const query = useDebounced(search.trim(), 350);
    const [data, setData] = useState(null);
    const [error, setError] = useState('');
    const [loading, setLoading] = useState(false);
    const [page, setPage] = useState(1);
    const asked = useRef(0);

    const load = useCallback(() => {
        const ticket = asked.current + 1;
        asked.current = ticket;
        setLoading(true);
        api.get('/queries', { period, sort, q: query || undefined })
            .then(({ data: body }) => {
                if (asked.current !== ticket) return;
                setData(body);
                setPage(1);
                setError('');
            })
            .catch((requestError) => {
                if (asked.current === ticket) setError(errorText(requestError, 'Список запросов не загрузился — попробуйте ещё раз'));
            })
            .finally(() => { if (asked.current === ticket) setLoading(false); });
    }, [api, period, sort, query]);

    useEffect(() => { if (visible) load(); }, [visible, load]);

    const summary = data?.summary || {};
    const items = data?.items || [];
    const pages = Math.max(1, Math.ceil(items.length / PAGE));
    const shown = items.slice((page - 1) * PAGE, page * PAGE);
    const word = PERIOD_WORD[data?.period?.code] || '';
    return (
        <div className="space-y-4">
            <div className="grid gap-3" style={{ gridTemplateColumns: 'minmax(0, 1fr)' }}>
                <div className="thin-scroll overflow-x-auto">
                    <div style={{ minWidth: 'min-content', maxWidth: 560 }}>
                        <IosSegmented value={sort} onChange={setSort} options={SORTS} ariaLabel="Порядок запросов" />
                    </div>
                </div>
                <SearchField value={search} onChange={setSearch} className={SEARCH_WIDTH}
                             placeholder="Таблица или слово из запроса" ariaLabel="Поиск по тексту запроса" />
            </div>

            {error && <Notice>{error}</Notice>}
            {data && data.statements === false && <Notice tone="slate">Статистика запросов (pg_stat_statements) на этой базе выключена — списка не будет.</Notice>}

            {data && (
                <div className={`space-y-2 transition-opacity ${loading ? 'opacity-70' : ''}`}>
                    <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-1">
                        <span className="text-[13px] text-slate-500">
                            {summary.calls
                                ? `${word[0]?.toUpperCase() || ''}${word.slice(1)} — ${compact(summary.calls)} запросов, ${seconds((summary.exec_ms || 0) / 1000)} работы`
                                : `${word[0]?.toUpperCase() || ''}${word.slice(1)} запросов ещё нет — разрез пишется раз в 10 минут`}
                        </span>

                    </div>
                    <Group className="overflow-hidden">
                        {shown.map((item) => (
                            <QueryRow key={item.ref} item={item} onOpen={onOpenQuery} metric={sort === 'calls' ? 'calls' : 'time'} />
                        ))}
                        {!items.length && (
                            <div className="px-4 py-8 text-center text-[13px] text-slate-500">
                                {query ? 'Ничего не нашлось — попробуйте другое слово' : 'Запросов за период нет'}
                            </div>
                        )}
                        {data.other && page >= pages && (
                            <div className="grid items-center gap-3 px-4 py-3" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
                                <span className="min-w-0">
                                    <span className="block text-[13px] text-slate-600">Остальные запросы</span>
                                    <span className="block text-[12px] text-slate-400">{num(data.other.calls)} вызовов</span>
                                </span>
                                <span className="text-right">
                                    <span className="block text-[13px] font-semibold tabular-nums text-slate-600">
                                        {percent(sort === 'calls' ? data.other.share_calls : data.other.share_time)}
                                    </span>
                                    <span className="block text-[11.5px] text-slate-400">{sort === 'calls' ? 'вызовов' : 'времени'}</span>
                                </span>
                            </div>
                        )}
                    </Group>
                    <Pager page={page} pageSize={PAGE} total={items.length} onPage={setPage}
                           unit={data.matched > items.length ? `${num(items.length)} из ${num(data.matched)}` : `${num(items.length)} запросов`} />
                </div>
            )}
            {!data && !error && <div className="py-16 text-center text-[13.5px] text-slate-500">Загружаем запросы…</div>}
        </div>
    );
}
