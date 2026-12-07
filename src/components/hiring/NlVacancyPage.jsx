import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
    BadgeCheck, Briefcase, ChevronLeft, Download, ExternalLink, FileText, Handshake, Inbox, Link2, Loader2, MoreHorizontal, Pencil,
    Phone, Plus, UserCheck, Users,
} from 'lucide-react';
import { IosHint, IosMenu } from '../ui/ios';
import useIsMobileShell from '../common/useIsMobileShell';
import { Loading } from '../hr_office/hrUi';
import { fmtDay, saveBlob } from '../fixed_assets/fixedAssetsMeta';
import {
    Avatar, CAPSULE_PRIMARY, EmptyState, ErrorNote, FILL_BTN, Group, GroupRow, GroupTitle, IconCircle, SEARCH_WIDTH, SURFACE,
    SearchField, SheetTabs, StatTiles, StatusWord,
} from '../fixed_assets/fixedAssetsUi';
import NlCandidateForm from './NlCandidateForm';
import NlCandidateSheet from './NlCandidateSheet';
import NlVacancyForm from './NlVacancyForm';
import { CloseDialog, HiredDialog, RejectDialog } from './NlDialogs';
import { NlPath, copyText } from './nlUi';
import { HOVER_REVEAL } from './hiringUi';
import {
    FUNNEL_LABELS, actionLabel, awaitsDecision, candidateLine, candidateState, deadline, errorText, menuActions, percentText,
    plural, reachedStage, rowButtons, safeHref, statusTone, vacancyLink,
} from './nonlinearMeta';

/*
 * Вакансия целиком (владелец 07.12.2026: «при входе в вакансию внизу строками отображаются все отклики и кнопки
 * добавить резюме… добавить в вакансии ту статистику, которая отображается в excel»). Сверху — название, статус и
 * ссылки (своя ссылка iCORE, вакансия на hh, объявление); дальше плитки воронки — колонки отчёта «резюме → телефонное
 * интервью → собеседование с HR → рекомендованы → предложение → вышли» (плитка — и число, и отбор резюме ниже), сроки
 * и сведения; внизу — резюме строками: путь по шагам и кнопка следующего шага («Был телефонный разговор» …).
 */

const FUNNEL_LOOK = {
    new: [FileText, 'slate'], phone: [Phone, 'blue'], hr: [Users, 'violet'], recommended: [UserCheck, 'amber'],
    offer: [Handshake, 'green'], hired: [BadgeCheck, 'green'],
};
const TWO_COL = { display: 'grid', gap: 16, alignItems: 'start', gridTemplateColumns: 'minmax(0, 1fr) minmax(260px, 340px)' };
/* Колонка кнопок — постоянной ширины: полоса пути стоит в одну линию во всех строках. */
const ROW_DESKTOP = { display: 'grid', gap: 14, alignItems: 'center', gridTemplateColumns: 'auto minmax(0, 1fr) minmax(150px, 210px) 268px' };
const ROW_PHONE = { display: 'grid', gap: 12, alignItems: 'start', gridTemplateColumns: 'auto minmax(0, 1fr) auto' };
const ROW_BTN = 'inline-flex h-8 shrink-0 items-center rounded-full px-3 text-[13px] font-semibold transition active:scale-[0.98] disabled:opacity-50';
const ROW_BTN_MAIN = `${ROW_BTN} bg-blue-50 text-blue-700 hover:bg-blue-100`;
const ROW_BTN_SOFT = `${ROW_BTN} bg-slate-100 text-slate-700 hover:bg-slate-200`;
const RATIO_HINT = 'Как в отчёте: плановое кол-во дней ÷ кол-во дней в работе. Больше 100 % — закрываете быстрее плана.';
const day = (value) => (value ? String(value).slice(0, 10).split('-').reverse().join('.') : '');
const BTN_SOFT = 'inline-flex h-9 shrink-0 items-center justify-center rounded-full bg-slate-100 px-4 text-[13.5px] font-semibold text-slate-700 transition hover:bg-slate-200 disabled:opacity-50';
const BTN_MAIN = 'inline-flex h-9 shrink-0 items-center justify-center gap-1.5 rounded-full bg-blue-600 px-4 text-[13.5px] font-semibold text-white transition hover:bg-blue-700 disabled:opacity-50';

/* Прежние отклики вакансии hh — только по подтверждению (владелец 07.12.2026: «выходило подтверждение с кол-вом
   предыдущих откликов до подключения что бы можно было только после подтверждения получить предыдущие»): мост
   считает их сам, потом здесь — число и «Перенести». Пусто, перенесено или «не переносить» — строки нет. */
const BacklogLine = ({ backlog, busy, onAction }) => {
    if (!backlog || ['empty', 'imported', 'skipped'].includes(backlog.state)) return null;
    const count = Number(backlog.count) || 0;
    const words = `${count} ${plural(count, 'отклик', 'отклика', 'откликов')}`;
    if (backlog.state === 'counting' || backlog.state === 'importing') {
        return (
            <div className={`${SURFACE} flex items-center gap-3 px-4 py-3`}>
                <Loader2 size={18} className="shrink-0 animate-spin text-slate-400" />
                <span className="text-[14px] text-slate-600">
                    {backlog.state === 'counting' ? 'Считаем отклики, пришедшие на hh до закрепления…'
                        : `Переносим ${words} с hh — появятся здесь в течение нескольких минут`}
                </span>
            </div>
        );
    }
    const failed = backlog.state === 'failed';
    return (
        <div className={`${SURFACE} flex flex-wrap items-center gap-3 px-4 py-3`}>
            <IconCircle icon={Inbox} tone={failed ? 'slate' : 'blue'} size={34} soft />
            <span className="min-w-0 flex-1">
                <span className="block text-[14.5px] font-semibold text-slate-900">
                    {failed ? 'Мосту hh не удалось посчитать прежние отклики' : `До закрепления на hh пришло ${words}`}
                </span>
                {!failed && backlog.since && (
                    <span className="block text-[12.5px] text-slate-500">С {day(backlog.since)} — со дня открытия вакансии</span>
                )}
            </span>
            {failed ? (
                <button type="button" className={BTN_SOFT} disabled={busy} onClick={() => onAction('recount')}>Посчитать снова</button>
            ) : (
                <>
                    <button type="button" className={BTN_SOFT} disabled={busy} onClick={() => onAction('skip')}>Не переносить</button>
                    <button type="button" className={BTN_MAIN} disabled={busy} onClick={() => onAction('import')}>
                        {busy && <Loader2 size={15} className="animate-spin" />} Перенести {count}
                    </button>
                </>
            )}
        </div>
    );
};

const CandidateRow = ({ candidate, phone, today, onOpen, onStep }) => {
    const state = candidateState(candidate, day);
    const buttons = rowButtons(candidate);
    const extra = menuActions(candidate);
    const fresh = !candidate.seen_at && !candidate.rejected_at;
    const dim = Boolean(candidate.rejected_at);
    const stop = (event) => event.stopPropagation();
    // Обычный следующий шаг — по наведению (на сенсорном видно сразу); решение, которого ждут, — всегда.
    const reveal = awaitsDecision(candidate, today) ? '' : HOVER_REVEAL;
    const stepButtons = buttons.map((action) => (
        <button key={action} type="button" onClick={() => onStep(candidate, action)}
                className={['offer_declined', 'probation_failed'].includes(action) ? ROW_BTN_SOFT : ROW_BTN_MAIN}>
            {actionLabel(candidate, action)}
        </button>
    ));
    const menu = extra.length > 0 ? (
        <IosMenu label="Ещё" trigger={{ className: 'grid h-8 w-8 place-items-center rounded-full text-slate-400 transition hover:bg-slate-100 hover:text-slate-600', text: <MoreHorizontal size={17} /> }}
                 items={extra.map((action) => ({ key: action, label: actionLabel(candidate, action), danger: action === 'reject',
                     onSelect: () => onStep(candidate, action) }))} />
    ) : null;
    const controls = (
        <span className={`flex items-center justify-end gap-1.5 transition-opacity ${reveal}`} onClick={stop} onKeyDown={stop} role="presentation">
            {stepButtons}
            {menu}
        </span>
    );
    const who = (
        <span className="min-w-0">
            <span className="flex items-center gap-1.5">
                {fresh && <span className="h-2 w-2 shrink-0 rounded-full bg-blue-500" aria-label="Новое резюме" />}
                <span className={`truncate text-[14.5px] font-semibold ${dim ? 'text-slate-500' : 'text-slate-900'}`}>{candidate.full_name || 'Без имени'}</span>
            </span>
            <span className="mt-0.5 block truncate text-[12.5px] text-slate-500">{candidateLine(candidate, fmtDay)}</span>
            {phone && <span className="mt-1 block"><StatusWord tone={state.tone} className="!text-[12.5px]">{state.text}</StatusWord></span>}
        </span>
    );
    return (
        <div role="button" tabIndex={0} onClick={() => onOpen(candidate.id)}
             onKeyDown={(event) => { if (event.key === 'Enter') onOpen(candidate.id); }}
             className="group cursor-pointer px-4 py-3 outline-none transition hover:bg-slate-50 focus-visible:bg-slate-50">
            {phone ? (
                <>
                    {/* Телефон: «…» — в углу строки, кнопка шага — под текстом (наведения нет, видна сразу). */}
                    <span style={ROW_PHONE}>
                        <Avatar name={candidate.full_name} size={36} />
                        {who}
                        <span onClick={stop} onKeyDown={stop} role="presentation">{menu}</span>
                    </span>
                    {stepButtons.length > 0 && (
                        <span className="mt-2 flex justify-end gap-1.5" onClick={stop} onKeyDown={stop} role="presentation">{stepButtons}</span>
                    )}
                </>
            ) : (
                <span style={ROW_DESKTOP}>
                    <Avatar name={candidate.full_name} size={36} />
                    {who}
                    <span className="min-w-0">
                        <NlPath candidate={candidate} />
                        <span className={`mt-1.5 block truncate text-[12.5px] font-medium ${state.tone === 'rose' ? 'text-rose-600'
                            : state.tone === 'green' ? 'text-emerald-700' : state.tone === 'amber' ? 'text-amber-700'
                                : state.tone === 'blue' ? 'text-blue-600' : 'text-slate-600'}`} title={state.text}>{state.text}</span>
                    </span>
                    {controls}
                </span>
            )}
        </div>
    );
};

export default function NlVacancyPage({ api, toast, meta, people, vacancyId, today, focusResumeId, onFocusConsumed, onBack,
    onChanged, onResumeOpen }) {
    const phone = useIsMobileShell();
    const [page, setPage] = useState(null);
    const [loadError, setLoadError] = useState('');
    const [info, setInfo] = useState('details');
    const [stage, setStage] = useState('');
    const [search, setSearch] = useState('');
    const [openId, setOpenId] = useState(null);
    const [sheetToken, setSheetToken] = useState(0);
    const [form, setForm] = useState(null);            // {kind: 'vacancy'} | {kind: 'candidate', candidate}
    const [dialog, setDialog] = useState(null);        // {kind: 'reject'|'hired'|'close', candidate, done}

    const load = useCallback(() => api.get(`/nl/vacancies/${vacancyId}`)
        .then(({ data }) => { setPage(data); setLoadError(''); })
        .catch((error) => setLoadError(errorText(error, 'Вакансия не открылась'))), [api, vacancyId]);
    useEffect(() => { load(); }, [load]);
    /* Новые отклики hh доезжают сами: раз в минуту, пока вкладка на экране; пока мост считает или переносит прежние
       отклики — чаще, чтобы число и перенесённые появились без обновления страницы. */
    const backlogState = page?.vacancy?.hh_backlog?.state;
    const busyBacklog = backlogState === 'counting' || backlogState === 'importing';
    useEffect(() => {
        const timer = setInterval(() => {
            if (typeof document === 'undefined' || document.visibilityState !== 'hidden') load();
        }, busyBacklog ? 8000 : 60000);
        return () => clearInterval(timer);
    }, [load, busyBacklog]);
    const [backlogBusy, setBacklogBusy] = useState(false);
    const backlogAction = async (action) => {
        setBacklogBusy(true);
        try {
            const { data } = await api.post(`/nl/vacancies/${vacancyId}/hh-backlog`, { action });
            // Что дальше, говорит строка над плитками («Переносим…») — тост повторял бы её.
            setPage(data);
        } catch (error) {
            toast(errorText(error, 'Не получилось — обновите страницу'), 'error');
        } finally {
            setBacklogBusy(false);
        }
    };

    const openCandidate = useCallback((id) => {
        setOpenId(id);
        setSheetToken((value) => value + 1);
        onResumeOpen?.(id);
    }, [onResumeOpen]);
    const closeCandidate = () => { setOpenId(null); onResumeOpen?.(null); };
    useEffect(() => {
        if (!focusResumeId) return;
        openCandidate(focusResumeId);
        onFocusConsumed?.();
    }, [focusResumeId]); // eslint-disable-line react-hooks/exhaustive-deps

    const refresh = useCallback(() => { load(); onChanged?.(); }, [load, onChanged]);

    /* Кнопка пути кандидата. Отказ и «Вышел на работу» спрашивают подробности окном, остальное — сразу. */
    const step = useCallback(async (candidate, action, done) => {
        if (action === 'reject') { setDialog({ kind: 'reject', candidate, done }); return; }
        if (action === 'advance' && candidate.stage === 'offer') { setDialog({ kind: 'hired', candidate, done }); return; }
        try {
            const { data } = await api.post(`/nl/candidates/${candidate.id}/step`, { action });
            done?.(data);
        } catch (error) {
            toast(errorText(error, 'Не получилось — обновите страницу'), 'error');
        }
        refresh();
    }, [api, toast, refresh]);

    const exportOne = async () => {
        try {
            saveBlob(await api.blob(`/nl/vacancies/${vacancyId}/export`), 'Вакансия.xlsx');
        } catch (error) {
            toast(errorText(error, 'Выгрузка не скачалась'), 'error');
        }
    };
    const copyLink = async () => {
        const ok = await copyText(vacancyLink(window.location.origin, vacancyId));
        toast(ok ? 'Ссылка на вакансию скопирована' : 'Не удалось скопировать ссылку', ok ? 'success' : 'error');
    };
    const setStatus = async (action) => {
        try {
            const { data } = await api.post(`/nl/vacancies/${vacancyId}/status`, { action });
            setPage(data);
            onChanged?.();
        } catch (error) {
            toast(errorText(error, 'Статус не сменился'), 'error');
        }
    };

    const candidates = page?.candidates || [];
    const shown = useMemo(() => {
        const text = search.trim().toLowerCase();
        const digits = text.replace(/\D/g, '');
        return candidates.filter((row) => reachedStage(row, stage) && (!text
            || [row.full_name, row.email, row.city, row.source_label].some((value) => String(value || '').toLowerCase().includes(text))
            || (digits.length >= 3 && String(row.phone || '').replace(/\D/g, '').includes(digits))));
    }, [candidates, stage, search]);

    if (!page) {
        return (
            <div className="space-y-4">
                <button type="button" onClick={onBack} className={FILL_BTN}><ChevronLeft size={17} /> Вакансии</button>
                {loadError ? <ErrorNote text={loadError} /> : <Loading text="Открываем вакансию…" />}
            </div>
        );
    }

    const vacancy = page.vacancy;
    const numbers = vacancy.numbers || {};
    const tone = statusTone(vacancy);
    const term = deadline(vacancy);
    const hhHref = safeHref(vacancy.hh_url);
    const postingHref = safeHref(vacancy.posting_url);
    const tiles = (numbers.funnel || []).map((row) => ({
        key: row.code === 'new' ? '' : row.code, label: FUNNEL_LABELS[row.code] || row.label, count: row.count,
        icon: FUNNEL_LOOK[row.code][0], tone: FUNNEL_LOOK[row.code][1],
    }));
    const statusLine = vacancy.status === 'closed'
        ? `Закрыта ${day(vacancy.closed_at)}`
        : vacancy.status === 'paused' ? 'Отложена' : 'В работе';
    const statusMenu = [
        vacancy.status === 'in_work' && { key: 'pause', label: 'Отложить', onSelect: () => setStatus('pause') },
        vacancy.status === 'paused' && { key: 'resume', label: 'Возобновить', onSelect: () => setStatus('resume') },
        vacancy.status !== 'closed' && { key: 'close', label: 'Закрыть вакансию', onSelect: () => setDialog({ kind: 'close' }) },
        vacancy.status === 'closed' && { key: 'reopen', label: 'Открыть снова', onSelect: () => setStatus('reopen') },
        { key: 'edit', label: 'Изменить', icon: Pencil, separatorBefore: true, onSelect: () => setForm({ kind: 'vacancy' }) },
        { key: 'link', label: 'Скопировать ссылку', icon: Link2, onSelect: copyLink },
        { key: 'excel', label: 'Выгрузить в Excel', icon: Download, onSelect: exportOne },
    ];
    const texts = { description: vacancy.description, portrait: vacancy.portrait, requirements: vacancy.requirements };
    const infoTabs = [
        { value: 'details', label: 'Сведения' },
        { value: 'description', label: 'Описание' },
        { value: 'portrait', label: 'Портрет' },
        { value: 'requirements', label: 'Требования' },
    ];
    const accepted = numbers.accepted || [];

    return (
        <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
                <button type="button" onClick={onBack} className={FILL_BTN}><ChevronLeft size={17} /> Вакансии</button>
                <span className="ml-auto flex flex-wrap items-center gap-2">
                    {!phone && (
                        <>
                            <button type="button" onClick={copyLink} className={FILL_BTN}><Link2 size={16} /> Ссылка</button>
                            <button type="button" onClick={exportOne} className={FILL_BTN}><Download size={16} /> Excel</button>
                        </>
                    )}
                    {vacancy.status !== 'closed' && !phone && (
                        <button type="button" onClick={() => setDialog({ kind: 'close' })} className={FILL_BTN}>Закрыть вакансию</button>
                    )}
                    <IosMenu label="Действия с вакансией" items={statusMenu}
                             trigger={{ className: `${FILL_BTN} !px-2.5`, text: <MoreHorizontal size={18} /> }} />
                </span>
            </div>

            <header className="flex items-start gap-3">
                <IconCircle icon={Briefcase} tone={tone === 'slate' ? 'slate' : tone} size={48} soft />
                <div className="min-w-0 flex-1">
                    <h2 className="text-[22px] font-bold leading-tight tracking-tight text-slate-900">{vacancy.title}</h2>
                    <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px] text-slate-500">
                        <StatusWord tone={tone === 'blue' ? 'slate' : tone}>{statusLine}</StatusWord>
                        {term && vacancy.status !== 'closed' && (
                            <span className={term.over ? 'font-semibold text-rose-600' : ''}>· {term.text}</span>
                        )}
                        {[vacancy.department_name, vacancy.city, vacancy.company_name].filter(Boolean).map((part) => <span key={part}>· {part}</span>)}
                        {hhHref && (
                            <a href={hhHref} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 font-medium text-blue-600 hover:underline">
                                · hh.kz <ExternalLink size={13} />
                            </a>
                        )}
                        {postingHref && (
                            <a href={postingHref} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 font-medium text-blue-600 hover:underline">
                                · Объявление <ExternalLink size={13} />
                            </a>
                        )}
                    </div>
                </div>
            </header>

            <BacklogLine backlog={vacancy.hh_backlog} busy={backlogBusy} onAction={backlogAction} />

            <StatTiles ariaLabel="Воронка вакансии" value={stage} onChange={(key) => setStage(key || '')} items={tiles} />

            <div style={phone ? { display: 'grid', gap: 16 } : TWO_COL}>
                <section className="space-y-2">
                    <SheetTabs value={info} onChange={setInfo} options={infoTabs} ariaLabel="Сведения о вакансии" />
                    {info === 'details' ? (
                        <Group>
                            <GroupRow label="Компания">{vacancy.company_name}</GroupRow>
                            <GroupRow label="Категория">{vacancy.category_label}</GroupRow>
                            <GroupRow label="Тип вакансии">{vacancy.kind_label}</GroupRow>
                            <GroupRow label="Кол-во вакансий">{vacancy.headcount}</GroupRow>
                            <GroupRow label="Линейный руководитель">{vacancy.manager_name}</GroupRow>
                            <GroupRow label="Ответственный">{vacancy.recruiter_name}</GroupRow>
                            <GroupRow label="Утверждена ген. директором">{vacancy.ceo_approved === true ? 'Да' : vacancy.ceo_approved === false ? 'Нет' : ''}</GroupRow>
                            <GroupRow label="Испытательный срок">{vacancy.probation_months ? `${vacancy.probation_months} мес.` : 'Без ИС'}</GroupRow>
                            <GroupRow label="Заменяем">{vacancy.kind === 'replacement' ? vacancy.replaced_label : ''}</GroupRow>
                            <GroupRow label="Причина ухода">{vacancy.leave_text}</GroupRow>
                            <GroupRow label="Дата ухода">{day(vacancy.left_at)}</GroupRow>
                            <GroupRow label="Вакансия на hh.kz">{vacancy.hh_vacancy_name}</GroupRow>
                        </Group>
                    ) : (
                        <Group>
                            {texts[info] ? (
                                <div className="whitespace-pre-line break-words px-4 py-3 text-[14px] leading-relaxed text-slate-900">{texts[info]}</div>
                            ) : (
                                <button type="button" onClick={() => setForm({ kind: 'vacancy' })}
                                        className="w-full px-4 py-3 text-left text-[14px] text-slate-400 transition hover:bg-slate-50">
                                    Не заполнено — <span className="font-medium text-blue-600">заполнить</span>
                                </button>
                            )}
                        </Group>
                    )}
                </section>
                <section className="space-y-2">
                    <GroupTitle>Сроки</GroupTitle>
                    <Group>
                        <GroupRow label="Открыта">{day(vacancy.opened_at)}</GroupRow>
                        <GroupRow label="Плановое кол-во дней">{vacancy.plan_days}</GroupRow>
                        <GroupRow label="Дней в работе">
                            <span className={numbers.overdue ? 'font-semibold text-rose-600' : ''}>{numbers.days_in_work}</span>
                        </GroupRow>
                        <GroupRow label={<span className="inline-flex items-center gap-1">Выполнение сроков <IosHint text={RATIO_HINT} label="Выполнение сроков" /></span>}>
                            {percentText(numbers.plan_ratio)}
                        </GroupRow>
                        <GroupRow label="Закрыта">{vacancy.status === 'closed' ? `${day(vacancy.closed_at)} · ${numbers.close_month}` : ''}</GroupRow>
                        <GroupRow label="Дней без сотрудника">{numbers.days_absent}</GroupRow>
                    </Group>
                    {accepted.length > 0 && (
                        <>
                            <GroupTitle className="pt-2">Принят на работу</GroupTitle>
                            <Group>
                                {accepted.map((person) => (
                                    <button key={person.id} type="button" onClick={() => openCandidate(person.id)}
                                            className="flex w-full items-center gap-3 px-4 py-2.5 text-left transition hover:bg-slate-50">
                                        <Avatar name={person.full_name} size={32} />
                                        <span className="min-w-0 flex-1">
                                            <span className="block truncate text-[14px] font-medium text-slate-900">{person.full_name}</span>
                                            <span className="block truncate text-[12.5px] text-slate-500">
                                                {[person.source, person.start_date ? `вышел ${day(person.start_date)}` : 'ещё не вышел',
                                                    person.probation_end ? `ИС до ${day(person.probation_end)}` : null,
                                                    person.probation_result === 'passed' ? 'ИС пройден' : person.probation_result === 'failed' ? 'ИС не пройден' : null]
                                                    .filter(Boolean).join(' · ')}
                                            </span>
                                        </span>
                                    </button>
                                ))}
                            </Group>
                        </>
                    )}
                </section>
            </div>

            <section className="space-y-2">
                <div className="flex flex-wrap items-center gap-2 pt-2">
                    <h3 className="text-[18px] font-bold tracking-tight text-slate-900">
                        Резюме <span className="font-semibold tabular-nums text-slate-400">{candidates.length}</span>
                    </h3>
                    <span className="ml-auto flex w-full flex-wrap items-center gap-2 sm:w-auto">
                        {candidates.length > 6 && (
                            <SearchField className={SEARCH_WIDTH} value={search} onChange={setSearch} placeholder="ФИО, телефон, почта" ariaLabel="Поиск резюме" />
                        )}
                        <button type="button" className={`${CAPSULE_PRIMARY} ${phone ? 'w-full' : ''}`} onClick={() => setForm({ kind: 'candidate' })}>
                            <Plus size={17} strokeWidth={2.4} /> Добавить резюме
                        </button>
                    </span>
                </div>
                {shown.length > 0 ? (
                    <div className={`${SURFACE} divide-y divide-slate-100 overflow-hidden`}>
                        {shown.map((candidate) => (
                            <CandidateRow key={candidate.id} candidate={candidate} phone={phone} today={today} onOpen={openCandidate}
                                          onStep={step} />
                        ))}
                    </div>
                ) : (
                    <div className={SURFACE}>
                        <EmptyState icon={Inbox} title={candidates.length ? 'Под отбор никто не подошёл' : 'Резюме пока нет'}>
                            {candidates.length ? null : (vacancy.hh_vacancy_id ? 'Отклики с hh.kz придут сюда сами.' : null)}
                        </EmptyState>
                    </div>
                )}
            </section>

            {openId && (
                <NlCandidateSheet key={`candidate-${sheetToken}`} open={Boolean(openId)} candidateId={openId} api={api} toast={toast}
                                  onClose={closeCandidate} onChanged={refresh}
                                  onEdit={(candidate) => { closeCandidate(); setForm({ kind: 'candidate', candidate }); }}
                                  onStep={step} />
            )}
            {form?.kind === 'vacancy' && (
                <NlVacancyForm open vacancy={vacancy} meta={meta} people={people} today={today} api={api} toast={toast}
                               onClose={() => setForm(null)} onSaved={(data) => { setForm(null); setPage(data); onChanged?.(); }} />
            )}
            {form?.kind === 'candidate' && (
                <NlCandidateForm open vacancy={vacancy} candidate={form.candidate || null} meta={meta} today={today} api={api} toast={toast}
                                 onClose={() => setForm(null)} onSaved={() => { setForm(null); refresh(); }} />
            )}
            {dialog?.kind === 'reject' && (
                <RejectDialog open candidate={dialog.candidate} meta={meta} api={api} onClose={() => setDialog(null)}
                              onDone={(data) => { dialog.done?.(data); setDialog(null); refresh(); }} />
            )}
            {dialog?.kind === 'hired' && (
                <HiredDialog open candidate={dialog.candidate} months={vacancy.probation_months} today={today} api={api}
                             onClose={() => setDialog(null)} onDone={(data) => { dialog.done?.(data); setDialog(null); refresh(); }} />
            )}
            {dialog?.kind === 'close' && (
                <CloseDialog open vacancy={vacancy} today={today} api={api} onClose={() => setDialog(null)}
                             onDone={(data) => { setDialog(null); setPage(data); onChanged?.(); }} />
            )}
        </div>
    );
}
