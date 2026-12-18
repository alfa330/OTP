import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronLeft, ChevronRight, Layers, Loader2, Package, Pencil, Plus, Printer, Users } from 'lucide-react';
import {
    ASSET_FORMS, KIND_LABELS, STATUS_SHORT, STATUS_TONE, countText, errorText, shortName,
} from './fixedAssetsMeta';
import {
    AssetTile, Avatar, CARD_GRID, CardsSkeleton, EmptyState, ErrorNote, FILL_BTN, Footnote, Group, GroupTitle, IconCircle,
    KIND_LOOK, PageTitle, SEARCH_WIDTH, SURFACE, SearchField, StatusWord, useDebounced, CAPSULE_PRIMARY,
} from './fixedAssetsUi';
import FaLabelSheet from './FaLabelSheet';
import FaTmzForm from './FaTmzForm';

/*
 * «Сотрудники» (бухгалтерия, HR, руководитель аналитики): за кем что числится. Список — люди с ОС, ТМЗ или актом
 * на подписи; карточка человека — его акты на подпись, его ОС и ТМЗ количеством.
 *
 * Владелец 18.12.2026: «для всех бухгалтеров открой доступ на просмотр ОС других сотрудников … по конкретному
 * человеку акты по всем его ожидающим ОС … по конкретному сотруднику выбрать все ОС и распечатать на одном листе
 * штрихкоды с черными рамками», и «в одном акте несколько ОС на одного МОЛ нормально». Поэтому акты приёма человека
 * «На подписании» бухгалтерия собирает в один (одна подпись, скан и оригинал), а наклейки выбранных ОС печатает
 * листом A4 (FaLabelSheet).
 */
const PIECES = (count) => `${count} шт.`;
const PERSON_GRID = { display: 'grid', gap: 12, gridTemplateColumns: 'repeat(auto-fill, minmax(260px, 1fr))' };

export default function FaPeople({ api, version, toast, onOpenAsset, onOpenRequest, onChanged }) {
    const [personId, setPersonId] = useState(null);
    return (
        <>
            {/* Список остаётся в дереве: поиск переживает переход в карточку и обратно. */}
            <div hidden={Boolean(personId)}>
                <PeopleList api={api} version={version} onOpen={setPersonId} />
            </div>
            {personId && (
                <PersonPage key={personId} api={api} version={version} toast={toast} userId={personId}
                            onBack={() => setPersonId(null)} onOpenAsset={onOpenAsset} onOpenRequest={onOpenRequest}
                            onChanged={onChanged} />
            )}
        </>
    );
}

function PeopleList({ api, version, onOpen }) {
    const [search, setSearch] = useState('');
    const query = useDebounced(search.trim());
    const [items, setItems] = useState(null);
    const [error, setError] = useState('');
    const ticket = useRef(0);

    useEffect(() => {
        const mine = ticket.current + 1;
        ticket.current = mine;
        api.get('/holders', query ? { q: query } : undefined)
            .then(({ data }) => { if (ticket.current === mine) { setItems(data.items || []); setError(''); } })
            .catch((requestError) => { if (ticket.current === mine) setError(errorText(requestError, 'Список не загрузился')); });
    }, [api, query, version]);

    return (
        <div className="space-y-4">
            <SearchField className={SEARCH_WIDTH} value={search} onChange={setSearch} placeholder="ФИО или отдел" ariaLabel="Поиск сотрудника" />
            <ErrorNote text={error} />
            {!items && !error && <CardsSkeleton count={6} height={96} />}
            {items && items.length > 0 && (
                <div style={PERSON_GRID}>
                    {items.map((person) => <PersonTile key={person.id} person={person} onOpen={onOpen} />)}
                </div>
            )}
            {items && !items.length && (
                <EmptyState icon={Users} title={query ? 'Никого не нашлось' : 'Ни за кем ничего не числится'}>
                    {query ? 'Измените запрос.' : null}
                </EmptyState>
            )}
        </div>
    );
}

function PersonTile({ person, onOpen }) {
    const parts = [
        person.assets ? countText(person.assets, ASSET_FORMS) : '',
        person.tmz_units ? `ТМЗ ${PIECES(person.tmz_units)}` : '',
    ].filter(Boolean);
    return (
        <button type="button" onClick={() => onOpen(person.id)}
                className={`${SURFACE} flex w-full items-center gap-3 p-3.5 text-left transition hover:shadow-[0_8px_20px_rgba(15,23,42,0.09),0_0_0_1px_rgba(15,23,42,0.05)] active:scale-[0.99]`}>
            <Avatar name={person.name} size={42} />
            <span className="min-w-0 flex-1">
                <span className={`block truncate text-[15px] font-semibold ${person.fired ? 'text-slate-500' : 'text-slate-900'}`}>{person.name}</span>
                <span className="block truncate text-[12.5px] text-slate-500">{[person.department_name, person.fired ? 'уволен' : ''].filter(Boolean).join(' · ') || '—'}</span>
                <span className="mt-1 flex flex-wrap items-center gap-x-2 text-[12.5px] tabular-nums">
                    {parts.length > 0 && <span className="text-slate-600">{parts.join(' · ')}</span>}
                    {person.pending_acts > 0 && <StatusWord tone="amber" className="!text-[12.5px]">{`На подписи: ${person.pending_acts}`}</StatusWord>}
                </span>
            </span>
            <ChevronRight size={16} className="shrink-0 text-slate-300" />
        </button>
    );
}

function PersonPage({ api, version, toast, userId, onBack, onOpenAsset, onOpenRequest, onChanged }) {
    const [data, setData] = useState(null);
    const [error, setError] = useState('');
    const [selected, setSelected] = useState(() => new Set());
    const [sheet, setSheet] = useState(false);
    const [tmzForm, setTmzForm] = useState(null);
    const [merging, setMerging] = useState(false);

    const load = useCallback(() => api.get(`/people/${userId}/summary`)
        .then(({ data: body }) => { setData(body); setError(''); })
        .catch((requestError) => setError(errorText(requestError, 'Карточка сотрудника не загрузилась'))), [api, userId]);
    useEffect(() => { load(); }, [load, version]);

    const assets = data?.assets || [];
    /* Выбор живёт по id: после перечитывания (принят новый ОС, изменили штрихкод) выбранное остаётся выбранным. */
    const chosen = useMemo(() => assets.filter((asset) => selected.has(asset.id)), [assets, selected]);
    const allChosen = assets.length > 0 && chosen.length === assets.length;
    const toggle = (id) => setSelected((previous) => {
        const next = new Set(previous);
        if (next.has(id)) next.delete(id);
        else next.add(id);
        return next;
    });
    const toggleAll = () => setSelected(allChosen ? new Set() : new Set(assets.map((asset) => asset.id)));

    const merge = async () => {
        setMerging(true);
        try {
            const { data: body } = await api.post(`/people/${userId}/merge-intake`);
            const acts = body.acts || [];
            const total = acts.reduce((sum, act) => sum + act.count, 0);
            toast?.(acts.length === 1 ? `Собран акт № ${acts[0].request_id}: ${countText(total, ASSET_FORMS)}`
                : `Собрано актов: ${acts.length}, в них ${countText(total, ASSET_FORMS)}`, 'success');
            await load();
            onChanged?.();
            if (acts.length === 1) onOpenRequest?.(acts[0].request_id);
        } catch (requestError) {
            toast?.(errorText(requestError, 'Акты не собрались — попробуйте ещё раз'), 'error');
        } finally {
            setMerging(false);
        }
    };
    const tmzSaved = (items) => {
        setData((previous) => (previous ? { ...previous, tmz: items } : previous));
        setTmzForm(null);
        onChanged?.();
    };

    const back = (
        <button type="button" className={`${FILL_BTN} !h-9 !px-3`} onClick={onBack}>
            <ChevronLeft size={16} /> Сотрудники
        </button>
    );
    if (error && !data) return <div className="space-y-4">{back}<ErrorNote text={error} /></div>;
    if (!data) return <div className="space-y-4">{back}<CardsSkeleton count={4} /></div>;

    const { person } = data;
    const acts = data.acts || [];
    const tmz = data.tmz || [];
    const tmzUnits = tmz.reduce((sum, item) => sum + item.quantity, 0);
    return (
        <div className="space-y-7">
            <div className="space-y-4">
                {back}
                <div className="grid items-center gap-3.5" style={{ gridTemplateColumns: 'auto minmax(0, 1fr)' }}>
                    <Avatar name={person.name} size={52} />
                    <div className="min-w-0">
                        <PageTitle className="truncate">{person.name}</PageTitle>
                        <div className="truncate text-[13.5px] text-slate-500">
                            {[person.department_name, person.job_title, person.fired ? 'уволен' : ''].filter(Boolean).join(' · ') || '—'}
                        </div>
                    </div>
                </div>
            </div>

            {acts.length > 0 && (
                <section className="max-w-3xl">
                    <GroupTitle right={data.can_merge ? (
                        <button type="button" className={`${FILL_BTN} !h-8 !px-3 !text-[13px]`} onClick={merge} disabled={merging}>
                            {merging ? <Loader2 size={14} className="animate-spin" /> : <Layers size={14} />}
                            {` Один акт на все (${data.pending_intake})`}
                        </button>
                    ) : null}>
                        Акты на подпись
                    </GroupTitle>
                    <Group className="max-w-3xl">
                        {acts.map((act) => {
                            const [Icon, tone] = KIND_LOOK[act.kind] || [Package, 'slate'];
                            return (
                                <button key={act.id} type="button" onClick={() => onOpenRequest?.(act.id)}
                                        className="flex w-full items-center gap-3 px-4 py-3 text-left transition first:rounded-t-2xl last:rounded-b-2xl hover:bg-slate-50">
                                    <IconCircle icon={Icon} tone={tone} size={30} soft />
                                    <span className="min-w-0 flex-1">
                                        <span className="block truncate text-[14.5px] font-medium text-slate-900">{`${KIND_LABELS[act.kind] || 'Запрос'} № ${act.id}`}</span>
                                        <span className="block truncate text-[12.5px] text-slate-500">
                                            {act.items_count > 1 ? countText(act.items_count, ASSET_FORMS) : (act.items_title || '—')}
                                        </span>
                                    </span>
                                    <StatusWord tone={STATUS_TONE[act.status]} className="shrink-0">{STATUS_SHORT[act.status]}</StatusWord>
                                    <ChevronRight size={16} className="shrink-0 text-slate-300" />
                                </button>
                            );
                        })}
                    </Group>
                    {data.can_merge && (
                        <Footnote className="mt-1.5">
                            Акты приёма на подписании можно собрать в один: одна подпись сотрудника, один скан и один оригинал на все ОС.
                        </Footnote>
                    )}
                </section>
            )}

            <section>
                <GroupTitle right={assets.length > 0 ? (
                    <span className="flex items-center gap-2">
                        <button type="button" className="text-[13px] font-semibold text-blue-600 hover:text-blue-700" onClick={toggleAll}>
                            {allChosen ? 'Снять выбор' : 'Выбрать все'}
                        </button>
                        <button type="button" className={`${CAPSULE_PRIMARY} !h-8 !px-3.5 !text-[13px]`} onClick={() => setSheet(true)} disabled={!chosen.length}>
                            <Printer size={14} /> {chosen.length ? `Наклейки на листе (${chosen.length})` : 'Наклейки на листе'}
                        </button>
                    </span>
                ) : null}>
                    {assets.length ? countText(assets.length, ASSET_FORMS) : 'ОС'}
                </GroupTitle>
                {assets.length > 0 ? (
                    <div style={CARD_GRID}>
                        {assets.map((asset) => {
                            const on = selected.has(asset.id);
                            return (
                                <div key={asset.id} className={`relative rounded-2xl transition ${on ? 'ring-2 ring-blue-500' : ''}`}>
                                    <AssetTile asset={asset} onOpen={onOpenAsset} holder={false} />
                                    {/* Отметка — в углу снимка, как выбор фото: нажатие на саму карточку её открывает. */}
                                    <button type="button" role="checkbox" aria-checked={on} aria-label={`Выбрать: ${asset.inventory_number}`}
                                            onClick={() => toggle(asset.id)}
                                            className={`absolute left-2 top-2 grid h-6 w-6 place-items-center rounded-full shadow-sm ring-1 transition ${
                                                on ? 'bg-blue-600 text-white ring-blue-600' : 'bg-white/95 text-transparent ring-slate-300 hover:ring-slate-400'}`}>
                                        <Check size={14} strokeWidth={3} />
                                    </button>
                                </div>
                            );
                        })}
                    </div>
                ) : (
                    <Footnote>За сотрудником нет основных средств на учёте.</Footnote>
                )}
            </section>

            <section className="max-w-3xl">
                <GroupTitle right={data.can_manage_tmz ? (
                    <button type="button" className={`${FILL_BTN} !h-8 !px-3 !text-[13px]`} onClick={() => setTmzForm({ row: null })}>
                        <Plus size={14} /> Выдать ТМЗ
                    </button>
                ) : null}>
                    {tmz.length ? `ТМЗ · ${PIECES(tmzUnits)}` : 'ТМЗ'}
                </GroupTitle>
                {tmz.length > 0 ? (
                    <Group className="max-w-3xl">
                        {tmz.map((item) => (
                            <div key={item.id} className="flex min-h-[52px] items-center gap-3 px-4 py-2.5">
                                <span className="min-w-0 flex-1">
                                    <span className="block truncate text-[14.5px] font-medium text-slate-900">{item.name}</span>
                                    {item.note && <span className="block truncate text-[12.5px] text-slate-500">{item.note}</span>}
                                </span>
                                <span className="shrink-0 text-[14.5px] font-semibold tabular-nums text-slate-900">{PIECES(item.quantity)}</span>
                                {data.can_manage_tmz && (
                                    <button type="button" className="grid h-8 w-8 shrink-0 place-items-center rounded-full text-slate-400 transition hover:bg-slate-100 hover:text-slate-700"
                                            aria-label={`Изменить: ${item.name}`} onClick={() => setTmzForm({ row: item })}>
                                        <Pencil size={15} />
                                    </button>
                                )}
                            </div>
                        ))}
                    </Group>
                ) : (
                    <Footnote>ТМЗ за сотрудником нет.</Footnote>
                )}
            </section>

            {sheet && (
                <FaLabelSheet open={sheet} assets={chosen} title={`Наклейки — ${shortName(person.name) || person.name}`}
                              toast={toast} onClose={() => setSheet(false)} />
            )}
            {tmzForm && (
                <FaTmzForm open={Boolean(tmzForm)} person={person} row={tmzForm.row} api={api} toast={toast}
                           onClose={() => setTmzForm(null)} onSaved={tmzSaved} />
            )}
        </div>
    );
}
