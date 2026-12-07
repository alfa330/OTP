import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Database, HardDrive, Rows3, Trash2 } from 'lucide-react';
import { IosSegmented } from '../ui/ios';
import { Group, Pager, SearchField, SEARCH_WIDTH, StatusWord } from '../fixed_assets/fixedAssetsUi';
import { Notice, ShareBar, Tile, TILE_GRID } from './dbUi';
import { ago, bytes, compact, errorText, num, percent } from './dbMonitorMeta';

/*
 * «Таблицы»: что занимает место и где база читает лишнее. Размер — данные, индексы и TOAST вместе;
 * мёртвые строки — версии строк после UPDATE и DELETE, которые ещё не убрала чистка (их много — таблица
 * пухнет и читается медленнее); «читается целиком» — доля полных проходов среди всех чтений таблицы
 * (большая таблица, которую читают целиком, — кандидат на индекс). Счётчики — с последнего сброса
 * статистики базы, размеры — на сейчас.
 */
const PAGE = 25;
const SORTS = [
    { value: 'size', label: 'По размеру' },
    { value: 'dead', label: 'Мёртвые строки' },
    { value: 'seq', label: 'Читаются целиком' },
    { value: 'written', label: 'По записи' },
];
const ORDER = {
    size: (a, b) => b.total_bytes - a.total_bytes,
    dead: (a, b) => b.dead_rows - a.dead_rows,
    seq: (a, b) => (b.seq_rows || 0) - (a.seq_rows || 0),
    written: (a, b) => b.written_rows - a.written_rows,
};
const DEAD_WARN = 0.2;
/* Что показывать в строке: мёртвые строки — от 1 %, чтение целиком — от 20 % чтений у таблицы от 8 МБ
   (маленькую таблицу читать целиком нормально). «0 %» в каждой строке — шум, а не сведения. */
const DEAD_SHOW = 0.01;
const SEQ_SHOW = 0.2;
const SEQ_MIN_BYTES = 8 * 1024 * 1024;

const TableRow = ({ item, biggest }) => {
    const deadWarn = item.dead_share !== null && item.dead_share >= DEAD_WARN && item.dead_rows >= 10000;
    return (
        <div className="grid items-center gap-3 px-4 py-3" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
            <span className="min-w-0">
                <span className="block truncate font-mono text-[13px] text-slate-900">{item.name}</span>
                <span className="mt-0.5 block truncate text-[12px] text-slate-500">
                    {compact(item.live_rows)} строк
                    {item.dead_share !== null && item.dead_share >= DEAD_SHOW ? <> · {deadWarn ? <StatusWord tone="amber" className="!text-[12px]">мёртвых {percent(item.dead_share, 0)}</StatusWord> : `мёртвых ${percent(item.dead_share, 0)}`}</> : ''}
                    {item.seq_share !== null && item.seq_share >= SEQ_SHOW && item.total_bytes >= SEQ_MIN_BYTES ? ` · целиком ${percent(item.seq_share, 0)} чтений` : ''}
                    {item.vacuumed_at ? ` · чистка ${ago(item.vacuumed_at)}` : ''}
                </span>
            </span>
            <span className="text-right">
                <span className="block text-[13px] font-semibold tabular-nums text-slate-900">{bytes(item.total_bytes)}</span>
                <span className="mt-1 flex items-center justify-end gap-1.5">
                    <span className="hidden text-[11.5px] tabular-nums text-slate-400 sm:inline">индексы {bytes(item.index_bytes)}</span>
                    <ShareBar share={biggest ? item.total_bytes / biggest : 0} width={56} />
                </span>
            </span>
        </div>
    );
};

export default function DbTables({ api, visible }) {
    const [data, setData] = useState(null);
    const [error, setError] = useState('');
    const [sort, setSort] = useState('size');
    const [search, setSearch] = useState('');
    const [page, setPage] = useState(1);
    const asked = useRef(0);

    const load = useCallback(() => {
        const ticket = asked.current + 1;
        asked.current = ticket;
        api.get('/tables')
            .then(({ data: body }) => { if (asked.current === ticket) { setData(body); setError(''); } })
            .catch((requestError) => {
                if (asked.current === ticket) setError(errorText(requestError, 'Таблицы не загрузились — попробуйте ещё раз'));
            });
    }, [api]);

    useEffect(() => { if (visible && !data) load(); }, [visible, data, load]);
    useEffect(() => { setPage(1); }, [sort, search]);

    const items = useMemo(() => {
        const needle = search.trim().toLowerCase();
        const list = (data?.items || []).filter((item) => !needle || item.name.toLowerCase().includes(needle));
        return [...list].sort(ORDER[sort] || ORDER.size);
    }, [data, sort, search]);
    const biggest = useMemo(() => Math.max(0, ...(data?.items || []).map((item) => item.total_bytes)), [data]);

    if (!data) {
        return error ? <Notice>{error}</Notice> : <div className="py-16 text-center text-[13.5px] text-slate-500">Считаем таблицы…</div>;
    }
    const totals = data.totals || {};
    const shown = items.slice((page - 1) * PAGE, page * PAGE);
    const deadShare = totals.live_rows + totals.dead_rows ? totals.dead_rows / (totals.live_rows + totals.dead_rows) : null;
    return (
        <div className="space-y-5">
            <div style={TILE_GRID}>
                <Tile icon={Database} tone="blue" label="Таблиц" value={num(totals.count)} />
                <Tile icon={HardDrive} tone="violet" label="Данные и индексы" value={bytes(totals.total_bytes)}
                      sub={`из них индексы ${bytes(totals.index_bytes)}`} />
                <Tile icon={Rows3} tone="green" label="Строк" value={compact(totals.live_rows)} />
                <Tile icon={Trash2} tone="slate" label="Мёртвых строк" value={compact(totals.dead_rows)}
                      sub={deadShare !== null ? `${percent(deadShare, 1)} всех` : null}
                      help="Версии строк после UPDATE и DELETE, которые ещё не убрала автоматическая чистка (autovacuum)." />
            </div>

            <div className="grid gap-3" style={{ gridTemplateColumns: 'minmax(0, 1fr)' }}>
                <div className="thin-scroll overflow-x-auto">
                    <div style={{ minWidth: 'min-content', maxWidth: 520 }}>
                        <IosSegmented value={sort} onChange={setSort} options={SORTS} ariaLabel="Порядок таблиц" />
                    </div>
                </div>
                <SearchField value={search} onChange={setSearch} className={SEARCH_WIDTH} placeholder="Имя таблицы" ariaLabel="Поиск таблицы" />
            </div>

            {error && <Notice>{error}</Notice>}
            <Group className="overflow-hidden">
                {shown.map((item) => <TableRow key={item.name} item={item} biggest={biggest} />)}
                {!shown.length && <div className="px-4 py-8 text-center text-[13px] text-slate-500">Такой таблицы нет</div>}
            </Group>
            <Pager page={page} pageSize={PAGE} total={items.length} onPage={setPage} unit={`${num(items.length)} таблиц`} />
        </div>
    );
}
