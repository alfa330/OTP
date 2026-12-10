import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { CheckCircle2, FileText, Hourglass, IdCard, Inbox, Layers, Plus, Repeat, Send, TrendingUp, Users } from 'lucide-react';
import { useSheetState } from '../hr_office/hrUi';
import {
    Avatar, CAPSULE, CAPSULE_PRIMARY, CARD_GRID, CardsSkeleton, EmptyState, ErrorNote, FilterMenu, IconCircle, LEAD_ROW, SEARCH_WIDTH,
    SURFACE, SearchField, StatTiles, StatusWord, useDebounced,
} from '../fixed_assets/fixedAssetsUi';
import RequestForm from './RequestForm';
import RequestPortraits from './RequestPortraits';
import RequestSheet from './RequestSheet';
import { STATUS_TONE, TILE_LABELS, dayText, errorText, fteText, statusText } from './requestsMeta';

/*
 * Вкладка «Заявки» воронки найма — HR-процесс, очередь 1 (ТЗ «HR-процесс в iCore — от найма до увольнения»).
 *
 * Руководитель отдела заводит заявку на рост, она идёт по маршруту согласования (мониторинг ЗП у HR для
 * нелинейного персонала, согласующий отдела, «Индивидуальные условия» — учредитель) и после утверждения сама
 * встаёт в план найма месяца — месячную задачу рекрутера. Плитки сверху — и счётчики, и отбор; заявки —
 * карточками. Что можно человеку, говорит сервер: плитка «Ждут вас», кнопка «Новая заявка» и кнопки
 * карточки приходят оттуда (hr_process/access.py).
 *
 * focusRequestId — заявка из колокола или из месячной задачи: карточка открывается сразу.
 */

const TILE_ICONS = { '': Layers, waiting: Inbox, draft: FileText, approval: Hourglass, work: Users, done: CheckCircle2 };
const TILE_TONES = { '': 'slate', waiting: 'blue', draft: 'slate', approval: 'amber', work: 'violet', done: 'green' };
const REASON_LOOK = { growth: [TrendingUp, 'blue'], replacement: [Repeat, 'violet'] };
const CARD_FOOT = { display: 'grid', gap: 8, alignItems: 'center', gridTemplateColumns: 'minmax(0, 1fr) auto' };

const todayIso = () => {
    const now = new Date();
    const pad = (value) => String(value).padStart(2, '0');
    return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
};

/* Карточка заявки — как карточка задачи в «Задачах»: должность крупно, отдел и FTE под ней, внизу — кто
   руководитель и одно слово справа: «Ждёт вас», статус или срок закрытия по SLA. Своё имя на своих же заявках —
   шум: вместо него номер заявки. */
const RequestTile = ({ item, onOpen, meId }) => {
    const [Icon, tone] = REASON_LOOK[item.reason] || REASON_LOOK.growth;
    const planned = ['approved', 'in_work'].includes(item.status) && item.plan_date;
    const overdue = planned && item.plan_date < todayIso();
    const mine = Boolean(meId) && Number(item.manager_id) === Number(meId);
    let marker = <StatusWord tone={STATUS_TONE[item.status]}>{statusText(item)}</StatusWord>;
    if (item.waiting) marker = <StatusWord tone="blue">{item.returned ? 'Вернули вам' : 'Ждёт вас'}</StatusWord>;
    else if (planned) marker = <StatusWord tone={overdue ? 'rose' : 'blue'}>{overdue ? 'Просрочена' : `до ${dayText(item.plan_date).slice(0, 5)}`}</StatusWord>;
    return (
        <button type="button" onClick={() => onOpen(item.id)}
                className={`${SURFACE} flex min-h-[118px] w-full flex-col gap-3 p-3.5 text-left transition hover:shadow-[0_8px_20px_rgba(15,23,42,0.09),0_0_0_1px_rgba(15,23,42,0.05)] active:scale-[0.99]`}>
            <span className="grid items-start gap-3" style={LEAD_ROW}>
                <IconCircle icon={Icon} tone={tone} size={40} soft />
                <span className="min-w-0">
                    <span className="line-clamp-2 text-[15px] font-semibold leading-snug text-slate-900">
                        {item.vacancy_name || 'Должность не выбрана'}
                    </span>
                    <span className="mt-0.5 block truncate text-[12.5px] text-slate-500">
                        {[item.department_name, item.fte_count ? `${fteText(item.fte_count)} FTE` : null, item.city].filter(Boolean).join(' · ')}
                    </span>
                </span>
            </span>
            <span className="mt-auto" style={CARD_FOOT}>
                {mine ? (
                    <span className="min-w-0 truncate text-[12.5px] tabular-nums text-slate-400">№&nbsp;{item.id}</span>
                ) : (
                    <span className="flex min-w-0 items-center gap-2">
                        <Avatar name={item.manager_name} size={22} />
                        <span className="min-w-0 truncate text-[13px] text-slate-600">{item.manager_name || '—'}</span>
                    </span>
                )}
                {marker}
            </span>
        </button>
    );
};

export default function RequestsTab({ api, toast, caps, version, onChanged, focusRequestId = null, onFocusConsumed }) {
    const [meta, setMeta] = useState(null);
    const [metaError, setMetaError] = useState('');
    const [people, setPeople] = useState(null);
    const peopleAsked = useRef(false);
    const needPeople = useCallback(() => {
        if (peopleAsked.current) return;
        peopleAsked.current = true;
        api.get('/requests/people').then(({ data }) => setPeople(data.items || [])).catch(() => { peopleAsked.current = false; });
    }, [api]);

    const loadMeta = useCallback(() => api.get('/requests/meta')
        .then(({ data }) => { setMeta(data); setMetaError(''); })
        .catch((error) => setMetaError(errorText(error, 'Справочники заявок не загрузились'))), [api]);
    useEffect(() => { loadMeta(); }, [loadMeta]);

    const [search, setSearch] = useState('');
    const query = useDebounced(search.trim());
    const [departmentId, setDepartmentId] = useState('');
    const [tile, setTile] = useState(null);
    const [data, setData] = useState(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState('');
    const ticket = useRef(0);

    const load = useCallback(async () => {
        const mine = ticket.current + 1;
        ticket.current = mine;
        setLoading(true);
        try {
            const params = {};
            if (query) params.q = query;
            if (departmentId) params.department_id = departmentId;
            if (tile) params.group = tile;
            const response = await api.get('/requests', params);
            if (ticket.current !== mine) return;
            setData(response.data);
            setError('');
        } catch (requestError) {
            if (ticket.current !== mine) return;
            setError(errorText(requestError, 'Заявки не загрузились'));
        } finally {
            if (ticket.current === mine) setLoading(false);
        }
    }, [api, query, departmentId, tile]);
    useEffect(() => { load(); }, [load, version]);
    /* Новые заявки и решения других людей доезжают сами: раз в минуту, пока вкладка на экране. */
    useEffect(() => {
        const timer = setInterval(() => {
            if (typeof document === 'undefined' || document.visibilityState !== 'hidden') load();
        }, 60000);
        return () => clearInterval(timer);
    }, [load]);

    /* С какой плитки вкладка открывается: есть заявки, которые ждут человека, — с них, иначе со всех.
       Решается один раз: плитка не прыгает, когда «Ждут вас» опустело. */
    const firstTile = useRef(null);
    useEffect(() => {
        if (firstTile.current !== null || !data) return;
        firstTile.current = Number(data.counts?.waiting) > 0 ? 'waiting' : '';
        if (firstTile.current) setTile(firstTile.current);
    }, [data]);

    const counts = data?.counts || {};
    const showWaiting = Boolean(caps.requests_hr) || Number(counts.waiting) > 0;
    const all = ['draft', 'approval', 'work', 'done'].reduce((sum, key) => sum + (Number(counts[key]) || 0), 0);
    const tiles = useMemo(() => [
        { key: '', label: 'Все', icon: TILE_ICONS[''], tone: TILE_TONES[''], count: data ? all : undefined },
        ...(showWaiting ? ['waiting'] : []).concat(['draft', 'approval', 'work', 'done']).map((key) => ({
            key, label: TILE_LABELS[key], icon: TILE_ICONS[key], tone: TILE_TONES[key], count: data ? Number(counts[key]) || 0 : undefined,
        })),
    ], [data, all, counts, showWaiting]);
    // Отбор по отделу — тем, кто видит заявки всех отделов (HR, суперадмин): у главы одного отдела он был бы шумом.
    const departmentOptions = useMemo(() => (caps.requests_all ? (meta?.departments || []) : [])
        .map((item) => ({ value: String(item.id), label: item.name })), [meta, caps.requests_all]);
    const items = data?.items || [];
    const narrowed = Boolean(query || departmentId || tile);

    /* Окна: карточка заявки и форма сменяют друг друга, а не встают одно на другое. */
    const [requestId, keptRequestId, openRequestSheet, closeRequestSheet, swapRequest, requestToken] = useSheetState(null);
    const [form, keptForm, openFormSheet, closeForm, swapForm, formToken] = useSheetState(null);
    const [portraits, keptPortraits, openPortraits, closePortraits, , portraitsToken] = useSheetState(false);

    useEffect(() => {
        if (!focusRequestId) return;
        openRequestSheet(Number(focusRequestId));
        onFocusConsumed?.();
        load();
    }, [focusRequestId, openRequestSheet, onFocusConsumed]); // eslint-disable-line react-hooks/exhaustive-deps

    const changed = useCallback(() => { onChanged?.(); }, [onChanged]);
    const startNew = () => { needPeople(); openFormSheet({ card: null }); };
    /* «Изменить» / «Заполнить заявку»: карточка уходит, форма встаёт на её место — два окна разом не стоят. С пропусками
       форма сразу подсвечивает поля и открывается на первой вкладке, где они есть. */
    const editCard = useCallback((card, showProblems = false) => {
        needPeople();
        closeRequestSheet();
        swapForm({ card, showProblems });
    }, [needPeople, closeRequestSheet, swapForm]);
    const formSaved = useCallback((card) => {
        changed();
        closeForm();
        if (card?.id) swapRequest(card.id);
    }, [changed, closeForm, swapRequest]);

    if (metaError && !meta) return <ErrorNote text={metaError} />;

    return (
        <div className="space-y-4">
            <StatTiles ariaLabel="Отбор заявок" value={tile ?? ''} onChange={(key) => setTile(key || '')} items={tiles} />

            <div className="flex flex-wrap items-center gap-2">
                <SearchField className={SEARCH_WIDTH} value={search} onChange={setSearch}
                             placeholder="Должность, отдел, руководитель, №" ariaLabel="Поиск заявок" />
                {departmentOptions.length > 1 && (
                    <FilterMenu title="Отдел" allLabel="Все отделы" value={departmentId} options={departmentOptions} onChange={setDepartmentId} />
                )}
                {(caps.requests_portraits || caps.requests_create) && (
                    <div className="ml-auto flex flex-wrap items-center gap-2">
                        {/* ТЗ 3.1: шаблоны портретов своих должностей ведут руководители отделов, HR — все. */}
                        {caps.requests_portraits && (
                            <button type="button" className={CAPSULE} onClick={() => openPortraits(true)}>
                                <IdCard size={17} /> Шаблоны портретов
                            </button>
                        )}
                        {caps.requests_create && (
                            <button type="button" className={CAPSULE_PRIMARY} onClick={startNew} disabled={!meta}>
                                <Plus size={17} strokeWidth={2.4} /> Новая заявка
                            </button>
                        )}
                    </div>
                )}
            </div>

            <ErrorNote text={error} />
            {!data && loading && <CardsSkeleton count={6} />}

            {items.length > 0 && (
                <div style={CARD_GRID}>
                    {items.map((item) => <RequestTile key={item.id} item={item} onOpen={openRequestSheet} meId={meta?.me?.id} />)}
                </div>
            )}

            {data && !items.length && !loading && (
                <EmptyState icon={tile === 'waiting' ? Send : Inbox}
                            title={tile === 'waiting' ? 'Вас ничего не ждёт' : (narrowed ? 'Ничего не нашлось' : 'Заявок пока нет')}>
                    {!narrowed && caps.requests_create ? 'Заявку на рост заводит кнопка «Новая заявка».' : null}
                </EmptyState>
            )}

            {keptRequestId && (
                <RequestSheet key={`request-${requestToken}`} open={Boolean(requestId)} requestId={keptRequestId} api={api}
                              toast={toast} meta={meta} onClose={closeRequestSheet} onChanged={() => { changed(); load(); }}
                              onEdit={editCard} />
            )}
            {keptForm && meta && (
                <RequestForm key={`form-${formToken}`} open={Boolean(form)} card={keptForm.card} showProblems={Boolean(keptForm.showProblems)}
                             api={api} toast={toast} meta={meta} caps={caps} people={people} onClose={closeForm} onSaved={formSaved} />
            )}
            {keptPortraits && (
                <RequestPortraits key={`portraits-${portraitsToken}`} open={Boolean(portraits)} api={api} toast={toast}
                                  onClose={() => { closePortraits(); loadMeta(); }} />
            )}
        </div>
    );
}
