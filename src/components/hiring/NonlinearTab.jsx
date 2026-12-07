import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlarmClock, Archive, Briefcase, CheckCircle2, Download, Layers, PauseCircle, Plus, Shield } from 'lucide-react';
import useIsMobileShell from '../common/useIsMobileShell';
import { saveBlob, shortName, todayIso } from '../fixed_assets/fixedAssetsMeta';
import {
    CAPSULE, CAPSULE_PRIMARY, EmptyState, ErrorNote, FILL_BTN, FilterMenu, IconCircle, SEARCH_WIDTH, SURFACE, SearchField,
    StatTiles, useDebounced,
} from '../fixed_assets/fixedAssetsUi';
import NlVacancyForm from './NlVacancyForm';
import NlVacancyPage from './NlVacancyPage';
import { AccessSheet } from './NlDialogs';
import { TILES, deadline, errorText, funnelSummary, statusTone, tileCount } from './nonlinearMeta';

/*
 * Вкладка «Нелинейные вакансии» воронки найма (владелец 07.12.2026: «раздел Нелинейные вакансии где по строкам будут
 * вакансии с описанием, портретом и требованиями»). Плитки сверху — и счётчики, и отбор; вакансии — строками: название,
 * отдел, город, ответственный и сколько дней из плана, справа — сколько резюме и до какого шага дошли, и новые
 * отклики. Щелчок по строке — вакансия целиком (NlVacancyPage). «Excel» выгружает вакансии по отбору в колонках отчёта
 * рекрутера; «Доступ» — кому открыта вкладка (видят HRD и суперадмин).
 *
 * focusVacancyId / focusResumeId — ссылка ?view=hiring&nl_vacancy=… или &nl_resume=…: вкладка сразу на вакансии
 * (и с открытым резюме).
 */

const TILE_LOOK = { '': [Layers, 'slate'], in_work: [Briefcase, 'blue'], overdue: [AlarmClock, 'rose'],
    paused: [PauseCircle, 'amber'], closed: [CheckCircle2, 'green'] };
const ROW = { display: 'grid', gap: 12, alignItems: 'center', gridTemplateColumns: 'auto minmax(0, 1fr) auto' };

const VacancyRow = ({ item, onOpen, phone }) => {
    const tone = statusTone(item);
    const term = deadline(item);
    const unseen = Number(item.numbers?.unseen) || 0;
    const place = [item.department_name, item.city, phone ? null : shortName(item.recruiter_name)].filter(Boolean).join(' · ');
    let state = null;
    if (item.status === 'closed') state = <span className={tone === 'green' ? 'text-emerald-700' : 'text-slate-500'}>Закрыта {String(item.closed_at || '').slice(0, 10).split('-').reverse().join('.')}</span>;
    else if (item.status === 'paused') state = <span className="text-amber-700">Отложена</span>;
    else if (term) state = <span className={term.over ? 'text-rose-600' : 'text-slate-500'}>{term.text}</span>;
    return (
        <button type="button" onClick={() => onOpen(item.id)} style={ROW}
                className="w-full px-4 py-3 text-left transition hover:bg-slate-50 active:bg-slate-100">
            <IconCircle icon={Briefcase} tone={tone} size={36} soft />
            <span className="min-w-0">
                <span className="flex items-center gap-1.5">
                    {unseen > 0 && <span className="h-2 w-2 shrink-0 rounded-full bg-blue-500" aria-hidden="true" />}
                    <span className={`truncate text-[15px] font-semibold ${item.status === 'closed' ? 'text-slate-600' : 'text-slate-900'}`}>{item.title}</span>
                </span>
                <span className="mt-0.5 block truncate text-[12.5px] text-slate-500">
                    {place || '—'}
                    {unseen > 0 && <span className="font-semibold text-blue-600"> · {unseen} {unseen === 1 ? 'новое' : 'новых'}</span>}
                </span>
            </span>
            <span className="flex flex-col items-end gap-0.5 text-right">
                <span className="whitespace-nowrap text-[13px] font-medium tabular-nums text-slate-700">{funnelSummary(item.numbers?.funnel)}</span>
                {state && <span className="whitespace-nowrap text-[12.5px] font-medium tabular-nums">{state}</span>}
            </span>
        </button>
    );
};

export default function NonlinearTab({ api, toast, boot, caps, version, onChanged, focusVacancyId = null, focusResumeId = null,
    onFocusConsumed, onVacancyOpen, onResumeOpen }) {
    const phone = useIsMobileShell();
    const today = todayIso();
    const [meta, setMeta] = useState(null);
    const [metaError, setMetaError] = useState('');
    const [people, setPeople] = useState(null);
    const peopleAsked = useRef(false);
    const needPeople = useCallback(() => {
        if (peopleAsked.current) return;
        peopleAsked.current = true;
        api.get('/nl/people').then(({ data }) => setPeople(data.items || [])).catch(() => { peopleAsked.current = false; });
    }, [api]);

    const loadMeta = useCallback(() => api.get('/nl/meta')
        .then(({ data }) => { setMeta({ ...data, me_id: boot?.me?.id || null }); setMetaError(''); })
        .catch((error) => setMetaError(errorText(error, 'Справочники вкладки не загрузились'))), [api, boot]);
    useEffect(() => { loadMeta(); }, [loadMeta]);

    const [search, setSearch] = useState('');
    const query = useDebounced(search.trim());
    const [tile, setTile] = useState('in_work');
    const [departmentId, setDepartmentId] = useState('');
    const [recruiterId, setRecruiterId] = useState('');
    const [data, setData] = useState(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState('');
    const ticket = useRef(0);

    const params = useMemo(() => {
        const out = {};
        if (query) out.q = query;
        if (tile) out.group = tile;
        if (departmentId) out.department_id = departmentId;
        if (recruiterId) out.recruiter_id = recruiterId;
        return out;
    }, [query, tile, departmentId, recruiterId]);

    const load = useCallback(async () => {
        const mine = ticket.current + 1;
        ticket.current = mine;
        setLoading(true);
        try {
            const response = await api.get('/nl', params);
            if (ticket.current !== mine) return;
            setData(response.data);
            setError('');
        } catch (requestError) {
            if (ticket.current !== mine) return;
            setError(errorText(requestError, 'Вакансии не загрузились'));
        } finally {
            if (ticket.current === mine) setLoading(false);
        }
    }, [api, params]);
    useEffect(() => { load(); }, [load, version]);
    /* Открывается на «В работе»; там пусто, а вакансии есть — на «Все». Решается один раз: плитка не прыгает потом. */
    const firstTile = useRef(false);
    useEffect(() => {
        if (firstTile.current || !data) return;
        firstTile.current = true;
        if (tile === 'in_work' && !tileCount(data.counts, 'in_work') && tileCount(data.counts, '')) setTile('');
    }, [data]); // eslint-disable-line react-hooks/exhaustive-deps

    /* Вакансия открыта — список не рисуется, а страница вакансии на его месте; адрес держит её номер. */
    const [vacancyId, setVacancyId] = useState(focusVacancyId);
    const [resumeFocus, setResumeFocus] = useState(focusResumeId);
    useEffect(() => {
        if (focusVacancyId) { setVacancyId(focusVacancyId); onFocusConsumed?.(); }
    }, [focusVacancyId]); // eslint-disable-line react-hooks/exhaustive-deps
    useEffect(() => {
        if (!focusResumeId) return;
        // Ссылка на резюме: узнать его вакансию и открыть её с этим резюме.
        api.get(`/nl/candidates/${focusResumeId}`)
            .then(({ data: candidate }) => { setResumeFocus(focusResumeId); setVacancyId(candidate.vacancy_id); })
            .catch((requestError) => toast(errorText(requestError, 'Резюме по ссылке не открылось'), 'error'))
            .finally(() => onFocusConsumed?.());
    }, [focusResumeId]); // eslint-disable-line react-hooks/exhaustive-deps
    useEffect(() => { onVacancyOpen?.(vacancyId); }, [vacancyId, onVacancyOpen]);
    useEffect(() => { if (vacancyId) needPeople(); }, [vacancyId, needPeople]);

    const [creating, setCreating] = useState(false);
    const [accessOpen, setAccessOpen] = useState(false);
    const startNew = () => { needPeople(); setCreating(true); };
    const exportAll = async () => {
        try {
            saveBlob(await api.blob('/nl/export', params), 'Нелинейные вакансии.xlsx');
        } catch (requestError) {
            toast(errorText(requestError, 'Выгрузка не скачалась'), 'error');
        }
    };
    const changed = useCallback(() => { load(); onChanged?.(); }, [load, onChanged]);

    const departmentOptions = useMemo(() => (meta?.departments || []).map((d) => ({ value: String(d.id), label: d.name })), [meta]);
    const recruiterOptions = useMemo(() => (meta?.recruiters || []).map((p) => ({ value: String(p.id), label: p.name })), [meta]);
    const counts = data?.counts || {};
    const tiles = useMemo(() => TILES.map((item) => ({
        key: item.key, label: item.label, icon: TILE_LOOK[item.key][0], tone: TILE_LOOK[item.key][1],
        count: data ? tileCount(counts, item.key) : undefined,
    })), [data, counts]);

    if (metaError && !meta) return <ErrorNote text={metaError} />;

    if (vacancyId) {
        return (
            <NlVacancyPage key={vacancyId} api={api} toast={toast} meta={meta} people={people} vacancyId={vacancyId} today={today}
                           focusResumeId={resumeFocus} onFocusConsumed={() => setResumeFocus(null)}
                           onBack={() => { setVacancyId(null); onResumeOpen?.(null); load(); }} onChanged={changed}
                           onResumeOpen={onResumeOpen} />
        );
    }

    const items = data?.items || [];
    const narrowed = Boolean(query || departmentId || recruiterId || tile);
    return (
        <div className="space-y-4">
            <StatTiles ariaLabel="Отбор вакансий" value={tile} onChange={(key) => setTile(key || '')} items={tiles} />

            <div className="flex flex-wrap items-center gap-2">
                <SearchField className={SEARCH_WIDTH} value={search} onChange={setSearch}
                             placeholder="Вакансия, отдел, руководитель, ответственный" ariaLabel="Поиск вакансий" />
                {departmentOptions.length > 1 && (
                    <FilterMenu title="Департамент" allLabel="Все департаменты" value={departmentId} options={departmentOptions} onChange={setDepartmentId} />
                )}
                {recruiterOptions.length > 1 && (
                    <FilterMenu title="Ответственный" allLabel="Все ответственные" value={recruiterId} options={recruiterOptions} onChange={setRecruiterId} />
                )}
                <span className="ml-auto flex flex-wrap items-center gap-2">
                    {meta?.can_grant && (
                        <button type="button" className={FILL_BTN} onClick={() => { needPeople(); setAccessOpen(true); }}>
                            <Shield size={16} /> Доступ
                        </button>
                    )}
                    <button type="button" className={FILL_BTN} onClick={exportAll} disabled={!items.length}>
                        <Download size={16} /> Excel
                    </button>
                    <button type="button" className={CAPSULE_PRIMARY} onClick={startNew} disabled={!meta}>
                        <Plus size={17} strokeWidth={2.4} /> Новая вакансия
                    </button>
                </span>
            </div>

            <ErrorNote text={error} />
            {!data && loading && (
                <div className={`${SURFACE} divide-y divide-slate-100`} role="status" aria-busy="true" aria-label="Загружаем">
                    {[0, 1, 2, 3].map((index) => (
                        <div key={index} className="flex items-center gap-3 px-4 py-3.5">
                            <span className="h-9 w-9 animate-pulse rounded-full bg-slate-100" />
                            <span className="flex-1 space-y-2">
                                <span className="block h-3.5 w-2/5 animate-pulse rounded bg-slate-100" />
                                <span className="block h-3 w-1/4 animate-pulse rounded bg-slate-100" />
                            </span>
                        </div>
                    ))}
                </div>
            )}
            {items.length > 0 && (
                <div className={`${SURFACE} divide-y divide-slate-100 overflow-hidden`}>
                    {items.map((item) => <VacancyRow key={item.id} item={item} onOpen={setVacancyId} phone={phone} />)}
                </div>
            )}
            {data && !items.length && !loading && (
                <div className={SURFACE}>
                    <EmptyState icon={narrowed ? Archive : Briefcase}
                                title={narrowed ? 'Ничего не нашлось' : 'Вакансий пока нет'}>
                        {narrowed ? (
                            tile ? <button type="button" className={`${CAPSULE} mt-2`} onClick={() => setTile('')}>Показать все</button> : null
                        ) : 'Новую заводит кнопка «Новая вакансия».'}
                    </EmptyState>
                </div>
            )}

            {creating && meta && (
                <NlVacancyForm open meta={meta} people={people} today={today} api={api} toast={toast}
                               onClose={() => setCreating(false)}
                               onSaved={(page) => { setCreating(false); changed(); setVacancyId(page.vacancy.id); }} />
            )}
            {accessOpen && (
                <AccessSheet open api={api} toast={toast} people={people} onClose={() => setAccessOpen(false)} />
            )}
        </div>
    );
}
