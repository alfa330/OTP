import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import FaIcon from '../common/FaIcon';
import InfoHint from '../common/InfoHint';
import { IosPager, IosSegmented, IosToggle, iosCard, iosInput } from '../ui/ios';
import { PixelDisc } from './PixelArt';
import { SECTION_ORDER, audiencePage } from './audienceList';
import {
    fetchYearReviewAudience, lookupYearReviewPeople, saveYearReviewPerson, saveYearReviewShow, uploadYearReviewMusic,
} from './yearReviewApi';

/* «Итоги года» → «Кому показываются» (вкладка «Ивентов», только суперадмины — 15.12.2026; владелец 14.12.2026: «сделай список у кого
 * отображается, так же возможность им их отключать»).
 *
 * Список собирает сервер по правилу (year_review/audience.py): СВ СЗоВ и ОП и операторы их групп; стажёрам,
 * тренерам, главам отделов, Тез КЦ и остальным — нет. Сверху — показ сезона: пока он выключен, итоги не видит
 * никто, и список можно спокойно сверить; у каждого человека — свой переключатель «показывать» и просмотр его
 * итогов (так же, как увидит он сам).
 *
 * Человека нет в списке (владелец 15.12.2026: «почему у супервайзера … его нету?» → «да сделай»): поиск показывает
 * ниже «Не в списке» — с причиной, почему правило его не берёт, и тем же переключателем: включить итоги вручную.
 * Включённые вручную стоят в списке с пометкой «Вручную» и причиной. */

const RULE_TEXT = 'Руководители СЗоВ и ОП (итоги по отделу целиком), их супервайзеры и операторы групп — чат-менеджеры '
    + 'и верификаторы тоже. Не попадают: стажёры, тренеры, главы других отделов, Тез КЦ и другие отделы, операторы без '
    + 'группы. Руководитель — «Глава» в разделе «Отделы». Состав — на сегодня, по группам.';
const SHOW_OPTIONS = [{ value: 'off', label: 'Выключен' }, { value: 'on', label: 'Включён' }];
const DEPARTMENTS = [{ value: 'all', label: 'Все' }, { value: 'szov', label: 'СЗоВ' }, { value: 'op', label: 'ОП' }];
const STATES = [{ value: 'all', label: 'Все' }, { value: 'hidden', label: 'Скрытые' }];
const DEPARTMENT_TITLES = { szov: 'СЗоВ', op: 'ОП', other: 'Добавлены вручную' };


const normalize = (value) => String(value || '').toLowerCase().replace(/ё/g, 'е').replace(/\s+/g, ' ').trim();

const plural = (count, forms) => {
    const n = Math.abs(Number(count) || 0) % 100;
    const last = n % 10;
    if (n > 10 && n < 20) return forms[2];
    if (last > 1 && last < 5) return forms[1];
    if (last === 1) return forms[0];
    return forms[2];
};

const errorText = (error, fallback) => error?.response?.data?.error || fallback;

function initials(name) {
    const parts = String(name || '').split(/\s+/).filter(Boolean);
    return (parts[1] ? parts[0][0] + parts[1][0] : (parts[0] || '?').slice(0, 2)).toUpperCase();
}

function Counter({ value, label, tone = 'slate' }) {
    const tones = {
        blue: 'bg-blue-50 text-blue-700 ring-blue-100',
        slate: 'bg-slate-50 text-slate-700 ring-slate-200/70',
        amber: 'bg-amber-50 text-amber-700 ring-amber-100',
    };
    return (
        <div className={`flex min-w-0 flex-col rounded-2xl px-4 py-3 ring-1 ${tones[tone] || tones.slate}`}>
            <span className="text-[22px] font-bold leading-none tabular-nums">{value}</span>
            <span className="mt-1.5 truncate text-[12px] font-medium opacity-80">{label}</span>
        </div>
    );
}

function PersonRow({ person, busy, onToggle, onOpen, outside = false }) {
    const shown = !person.hidden;
    return (
        <li className="flex items-center gap-3 px-4 py-3 sm:px-5">
            <div className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-full text-[13px] font-semibold ${
                person.role === 'sv' || person.role === 'head' ? 'bg-blue-600 text-white' : 'bg-blue-50 text-blue-700'} ${shown ? '' : 'opacity-40'}`}>
                {initials(person.name)}
            </div>
            <div className={`min-w-0 flex-1 ${shown ? '' : 'opacity-50'}`}>
                <div className="truncate text-[14.5px] font-semibold text-slate-900">{person.name}</div>
                <div className="truncate text-[12.5px] text-slate-500">
                    {person.title}
                    {outside && person.department_label ? ` · ${person.department_label}` : ''}
                    {person.groups?.length ? ` · ${person.groups.join(', ')}` : ''}
                </div>
                {person.reason && (
                    <div className={`mt-0.5 truncate text-[12px] ${outside ? 'text-slate-500' : 'text-amber-700'}`} title={person.reason}>
                        {outside ? person.reason : `По правилу не попадает: ${person.reason}`}
                    </div>
                )}
            </div>
            {person.manual && !outside && (
                <span className="hidden shrink-0 rounded-full bg-blue-50 px-2.5 py-1 text-[11.5px] font-medium text-blue-700 sm:inline-flex">
                    Вручную
                </span>
            )}
            {!shown && !outside && (
                <span className="hidden shrink-0 rounded-full bg-slate-100 px-2.5 py-1 text-[11.5px] font-medium text-slate-500 sm:inline-flex">
                    {person.manual ? 'Убран' : 'Скрыто'}
                </span>
            )}
            <button
                type="button"
                onClick={() => onOpen(person)}
                className="inline-flex h-9 shrink-0 items-center gap-2 rounded-xl px-3 text-[13px] font-medium text-blue-700 transition hover:bg-blue-50 active:scale-[0.98]"
                aria-label={`Посмотреть итоги: ${person.name}`}
                title="Посмотреть итоги так, как их увидит сотрудник"
            >
                <FaIcon className="fas fa-play text-[11px]" />
                <span className="hidden md:inline">Посмотреть</span>
            </button>
            <IosToggle
                checked={shown}
                disabled={busy || person.fired}
                onChange={(next) => onToggle(person, next)}
                ariaLabel={`${shown ? 'Скрыть' : 'Показывать'} итоги: ${person.name}`}
            />
        </li>
    );
}

export default function YearReviewAudience({ apiBaseUrl, withAccessTokenHeader, notify, onOpenReview }) {
    const headersRef = useRef(withAccessTokenHeader);
    headersRef.current = withAccessTokenHeader;
    const headers = useCallback(() => headersRef.current?.() || {}, []);
    const [load, setLoad] = useState({ status: 'loading', data: null, error: '' });
    const [showBusy, setShowBusy] = useState(false);
    const [busyIds, setBusyIds] = useState(() => new Set());
    const [query, setQuery] = useState('');
    const [department, setDepartment] = useState('all');
    const [state, setState] = useState('all');
    // «Не в списке»: люди не из правила по части ФИО — с причиной (сервер), ищутся после паузы в наборе.
    const [outside, setOutside] = useState({ query: '', people: [], status: 'idle' });
    const [page, setPage] = useState(1);
    const listTopRef = useRef(null);
    // Музыка историй: есть ли файл на сервере и идёт ли загрузка (владелец 15.12.2026: «нужно добавить музыку»).
    const [musicBusy, setMusicBusy] = useState(false);
    const musicInputRef = useRef(null);

    const reload = useCallback(() => {
        let alive = true;
        setLoad((prev) => ({ ...prev, status: prev.data ? 'ready' : 'loading', error: '' }));
        fetchYearReviewAudience({ apiBaseUrl, withAccessTokenHeader: headers })
            .then((data) => alive && setLoad({ status: 'ready', data, error: '' }))
            .catch((error) => alive && setLoad({ status: 'error', data: null, error: errorText(error, 'Не удалось загрузить список') }));
        return () => {
            alive = false;
        };
    }, [apiBaseUrl, headers]);

    useEffect(() => reload(), [reload]);

    const needle = normalize(query);
    useEffect(() => {
        if (needle.length < 2) {
            setOutside({ query: '', people: [], status: 'idle' });
            return undefined;
        }
        let alive = true;
        setOutside((prev) => ({ ...prev, status: 'loading' }));
        const timer = window.setTimeout(() => {
            lookupYearReviewPeople({ apiBaseUrl, withAccessTokenHeader: headers, query: needle })
                .then((people) => alive && setOutside({ query: needle, people, status: 'ready' }))
                .catch(() => alive && setOutside({ query: needle, people: [], status: 'error' }));
        }, 350);
        return () => {
            alive = false;
            window.clearTimeout(timer);
        };
    }, [apiBaseUrl, headers, needle]);

    const data = load.data;
    const people = useMemo(() => data?.people || [], [data]);
    const counts = useMemo(() => {
        const shown = people.filter((person) => !person.hidden);
        return {
            total: people.length,
            shown: shown.length,
            hidden: people.length - shown.length,
            sv: shown.filter((person) => person.role === 'sv' || person.role === 'head').length,
            operators: shown.filter((person) => person.role === 'operator').length,
            szov: shown.filter((person) => person.department === 'szov').length,
            op: shown.filter((person) => person.department === 'op').length,
        };
    }, [people]);

    const visible = useMemo(() => {
        return people.filter((person) => {
            if (department !== 'all' && person.department !== department) return false;
            if (state === 'hidden' && !person.hidden) return false;
            if (!needle) return true;
            return normalize(person.name).includes(needle) || (person.groups || []).some((group) => normalize(group).includes(needle));
        });
    }, [people, needle, department, state]);

    // Новый поиск или фильтр — с первой страницы.
    useEffect(() => setPage(1), [needle, department, state]);
    const paged = useMemo(() => audiencePage(visible, page), [visible, page]);
    const sections = useMemo(() => SECTION_ORDER
        .map((code) => ({
            code,
            people: paged.items.filter((person) => person.department === code),
            total: visible.filter((person) => person.department === code).length,
        }))
        .filter((section) => section.people.length > 0), [paged, visible]);
    const goToPage = useCallback((next) => {
        setPage(next);
        listTopRef.current?.scrollIntoView({ block: 'start', behavior: 'smooth' });
    }, []);

    const switchShow = useCallback((value) => {
        const enabled = value === 'on';
        if (!data || data.enabled === enabled || showBusy) return;
        setShowBusy(true);
        setLoad((prev) => ({ ...prev, data: { ...prev.data, enabled } }));
        saveYearReviewShow({ apiBaseUrl, withAccessTokenHeader: headers, enabled })
            .then(() => notify?.(enabled
                ? `Показ включён: итоги видят ${counts.shown} ${plural(counts.shown, ['сотрудник', 'сотрудника', 'сотрудников'])}`
                : 'Показ выключен: итоги никто не видит'))
            .catch((error) => {
                setLoad((prev) => ({ ...prev, data: { ...prev.data, enabled: !enabled } }));
                notify?.(errorText(error, 'Не удалось переключить показ'), 'error');
            })
            .finally(() => setShowBusy(false));
    }, [apiBaseUrl, counts.shown, data, headers, notify, showBusy]);

    const togglePerson = useCallback((person, show) => {
        setBusyIds((prev) => new Set(prev).add(person.id));
        const inList = (data?.people || []).some((item) => item.id === person.id);
        const patch = (value) => setLoad((prev) => ({
            ...prev,
            data: { ...prev.data, people: prev.data.people.map((item) => (item.id === person.id ? { ...item, hidden: value } : item)) },
        }));
        if (inList) patch(!show);
        saveYearReviewPerson({ apiBaseUrl, withAccessTokenHeader: headers, personId: person.id, show })
            .then(() => {
                if (inList) return;
                // Включили человека не из правила — он встаёт в список с пометкой «Вручную» и уходит из «Не в списке».
                setLoad((prev) => ({
                    ...prev,
                    data: { ...prev.data, people: [...prev.data.people, { ...person, manual: true, hidden: false }] },
                }));
                setOutside((prev) => ({ ...prev, people: prev.people.filter((item) => item.id !== person.id) }));
                notify?.(`${person.name}: итоги включены вручную`);
            })
            .catch((error) => {
                if (inList) patch(show);
                notify?.(errorText(error, 'Не удалось сохранить'), 'error');
            })
            .finally(() => setBusyIds((prev) => {
                const next = new Set(prev);
                next.delete(person.id);
                return next;
            }));
    }, [apiBaseUrl, data, headers, notify]);

    const uploadMusic = useCallback((file) => {
        if (!file) return;
        setMusicBusy(true);
        uploadYearReviewMusic({ apiBaseUrl, withAccessTokenHeader: headers, file })
            .then(() => {
                setLoad((prev) => ({ ...prev, data: { ...prev.data, music: true } }));
                notify?.('Музыка загружена: истории играют с ней у всех, кто откроет их заново');
            })
            .catch((error) => notify?.(errorText(error, 'Не удалось загрузить музыку'), 'error'))
            .finally(() => {
                setMusicBusy(false);
                if (musicInputRef.current) musicInputRef.current.value = '';
            });
    }, [apiBaseUrl, headers, notify]);

    const listedIds = useMemo(() => new Set(people.map((person) => person.id)), [people]);
    const outsidePeople = useMemo(() => outside.people
        .filter((person) => !listedIds.has(person.id))
        .map((person) => ({ ...person, hidden: true })), [outside.people, listedIds]);

    const year = data?.year || new Date().getFullYear();
    const digits = String(year).split('');
    const enabled = Boolean(data?.enabled);

    return (
        <div className="mx-auto w-full max-w-5xl space-y-4">
            <section className={`${iosCard} overflow-hidden`}>
                <div className="flex flex-wrap items-center justify-between gap-4 px-5 py-5 sm:px-6">
                    <div className="flex min-w-0 items-center gap-4">
                        <div className="flex shrink-0 items-center -space-x-1.5" aria-hidden="true">
                            {digits.map((digit, index) => (
                                <div key={`${digit}-${index}`} className="w-8">
                                    <PixelDisc digit={digit} variant={index === 1 || index === 2 ? 'white' : 'orange'} />
                                </div>
                            ))}
                        </div>
                        <div className="min-w-0">
                            <div className="flex items-center gap-2">
                                <h3 className="text-[19px] font-bold leading-tight text-slate-900">Итоги {year}</h3>
                                <InfoHint title="Кому положены итоги" text={RULE_TEXT} />
                            </div>
                            <p className="mt-0.5 text-[13px] text-slate-500">Кому показываются истории</p>
                        </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-3">
                        <span className="text-[13px] font-medium text-slate-600">Показ сотрудникам</span>
                        <IosSegmented
                            value={enabled ? 'on' : 'off'}
                            options={SHOW_OPTIONS}
                            onChange={switchShow}
                            ariaLabel="Показ итогов сотрудникам"
                            slide
                        />
                        <InfoHint
                            side="right"
                            title="Показ сотрудникам"
                            text={'Выключен — итоги не видит никто: сверьте список и включите. Включён — баннер в «Моих часах» '
                                + 'и «Профиле» и истории у всех из списка, кроме скрытых переключателем. Суперадмин смотрит итоги '
                                + 'любого кнопкой «Посмотреть» в любом случае.'}
                        />
                    </div>
                </div>
                {load.status === 'ready' && (
                    <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 px-5 py-3 sm:px-6">
                        <div className="flex min-w-0 items-center gap-2.5 text-[13px]">
                            <FaIcon className={`fas fa-headphones text-[13px] ${data?.music ? 'text-blue-600' : 'text-slate-400'}`} />
                            <span className="font-medium text-slate-700">Музыка историй</span>
                            <span className={data?.music ? 'text-emerald-700' : 'text-slate-500'}>
                                {data?.music ? '— загружена' : '— нет, истории идут без звука'}
                            </span>
                        </div>
                        <input
                            ref={musicInputRef}
                            type="file"
                            accept=".m4a,.mp4,.mp3,audio/mp4,audio/x-m4a,audio/mpeg"
                            className="hidden"
                            onChange={(event) => uploadMusic(event.target.files?.[0])}
                        />
                        <button
                            type="button"
                            disabled={musicBusy}
                            onClick={() => musicInputRef.current?.click()}
                            className="inline-flex h-9 items-center gap-2 rounded-xl bg-slate-100 px-3.5 text-[13px] font-semibold text-slate-700 transition hover:bg-slate-200 active:scale-[0.98] disabled:opacity-50"
                        >
                            <FaIcon className={`fas ${musicBusy ? 'fa-spinner fa-spin' : 'fa-upload'} text-[12px]`} />
                            {musicBusy ? 'Загружаем…' : data?.music ? 'Заменить файл' : 'Загрузить файл'}
                        </button>
                    </div>
                )}
                {load.status === 'ready' && (
                    <div className={`border-t px-5 py-3 text-[13px] sm:px-6 ${enabled
                        ? 'border-emerald-100 bg-emerald-50/70 text-emerald-800'
                        : 'border-amber-100 bg-amber-50/70 text-amber-800'}`}
                    >
                        {enabled
                            ? `Итоги видят ${counts.shown} ${plural(counts.shown, ['сотрудник', 'сотрудника', 'сотрудников'])}.`
                            : `Сейчас итоги не видит никто. После включения их увидят ${counts.shown} ${
                                plural(counts.shown, ['сотрудник', 'сотрудника', 'сотрудников'])}.`}
                    </div>
                )}
            </section>

            {load.status === 'error' && (
                <div className={`${iosCard} flex items-center justify-between gap-3 px-5 py-4`}>
                    <span className="text-[14px] text-slate-700">{load.error}</span>
                    <button type="button" onClick={reload} className="rounded-xl bg-slate-100 px-4 py-2 text-[13px] font-semibold text-slate-700 hover:bg-slate-200">
                        Повторить
                    </button>
                </div>
            )}

            {load.status === 'loading' && (
                <div className={`${iosCard} space-y-3 p-5`} aria-busy="true">
                    {Array.from({ length: 6 }).map((_, index) => (
                        <div key={index} className="flex items-center gap-3">
                            <div className="h-10 w-10 animate-pulse rounded-full bg-slate-100" />
                            <div className="flex-1 space-y-2">
                                <div className="h-3 w-1/3 animate-pulse rounded bg-slate-100" />
                                <div className="h-3 w-1/2 animate-pulse rounded bg-slate-100" />
                            </div>
                        </div>
                    ))}
                </div>
            )}

            {load.status === 'ready' && (
                <>
                    <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                        <Counter value={counts.shown} label={enabled ? 'видят итоги' : 'увидят после включения'} tone="blue" />
                        <Counter value={counts.hidden} label="скрыто" tone={counts.hidden ? 'amber' : 'slate'} />
                        <Counter value={`${counts.szov} · ${counts.op}`} label="СЗоВ · ОП" />
                        <Counter value={`${counts.sv} · ${counts.operators}`} label="руководители и СВ · операторы" />
                    </div>

                    <div ref={listTopRef} className="flex scroll-mt-4 flex-wrap items-center gap-3">
                        <div className="relative min-w-[220px] flex-1">
                            <FaIcon className="fas fa-magnifying-glass pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-[13px] text-slate-400" />
                            <input
                                type="search"
                                value={query}
                                onChange={(event) => setQuery(event.target.value)}
                                placeholder="ФИО или группа"
                                className={`${iosInput} pl-10`}
                                aria-label="Поиск по ФИО или группе"
                            />
                        </div>
                        <IosSegmented value={department} options={DEPARTMENTS} onChange={setDepartment} ariaLabel="Отдел" slide />
                        <IosSegmented value={state} options={STATES} onChange={setState} ariaLabel="Показ" slide />
                    </div>

                    {sections.length === 0 ? (needle.length < 2 && (
                        <div className={`${iosCard} px-5 py-10 text-center text-[14px] text-slate-500`}>
                            {people.length ? 'Никого не нашлось — измените поиск или фильтр' : 'По правилу итоги сейчас не положены никому'}
                        </div>
                    )) : sections.map((section) => (
                        <section key={section.code} className="space-y-1.5">
                            <div className="flex items-baseline justify-between px-1">
                                <span className="text-[12px] font-semibold uppercase tracking-wider text-slate-500">
                                    {DEPARTMENT_TITLES[section.code]}
                                </span>
                                <span className="text-[12px] text-slate-400">
                                    {section.total} {plural(section.total, ['человек', 'человека', 'человек'])}
                                </span>
                            </div>
                            <ul className={`${iosCard} divide-y divide-slate-100`}>
                                {section.people.map((person) => (
                                    <PersonRow
                                        key={person.id}
                                        person={person}
                                        busy={busyIds.has(person.id)}
                                        onToggle={togglePerson}
                                        onOpen={(item) => onOpenReview?.(item.id)}
                                    />
                                ))}
                            </ul>
                        </section>
                    ))}

                    <IosPager
                        page={paged.page}
                        pageCount={paged.pageCount}
                        total={paged.total}
                        from={paged.from}
                        to={paged.to}
                        onPage={goToPage}
                        unit="сотрудники"
                    />

                    {needle.length >= 2 && (
                        <section className="space-y-1.5">
                            <div className="flex items-baseline justify-between px-1">
                                <span className="text-[12px] font-semibold uppercase tracking-wider text-slate-500">Не в списке</span>
                                <span className="text-[12px] text-slate-400">
                                    {outside.status === 'loading' ? 'Ищем…' : 'переключатель включает итоги вручную'}
                                </span>
                            </div>
                            {outsidePeople.length > 0 ? (
                                <ul className={`${iosCard} divide-y divide-slate-100`}>
                                    {outsidePeople.map((person) => (
                                        <PersonRow
                                            key={person.id}
                                            person={person}
                                            outside
                                            busy={busyIds.has(person.id)}
                                            onToggle={togglePerson}
                                            onOpen={(item) => onOpenReview?.(item.id)}
                                        />
                                    ))}
                                </ul>
                            ) : outside.status !== 'loading' && (
                                <div className={`${iosCard} px-5 py-4 text-[13px] text-slate-500`}>
                                    {outside.status === 'error' ? 'Не удалось проверить — попробуйте ещё раз' : 'Других сотрудников с таким ФИО нет'}
                                </div>
                            )}
                        </section>
                    )}
                </>
            )}
        </div>
    );
}
