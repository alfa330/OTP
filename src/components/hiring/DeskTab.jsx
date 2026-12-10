import React, { useEffect, useMemo, useState } from 'react';
import { AlertTriangle, Building2, CalendarClock, MessageCircle, Phone, PhoneMissed, UserX, Video } from 'lucide-react';
import CustomSelect from '../ui/CustomSelect';
import { iosCard } from '../ui/ios';
import {
    FUNNEL_LABELS, MOTIVATION_LABELS, MOTIVATION_TONES, STAGE_LABELS, SUBSTAGE_LABELS, SUBSTAGE_TONES, currentMonth,
    errorOf, fullDate, openICorePhoneCall, percent, plural, shiftMonth, shortTime,
} from './hiringMeta';
import {
    Empty, FiltersRow, FiltersToggle, Group, GroupHeading, HOVER_REVEAL, ICON_BTN, Loading, MonthSwitch, Pill, SourcePill, Stat,
} from './hiringUi';
import { PlanSheet } from './RequestSettings';
import { MONTHLY_STATUS_LABELS } from './requestsMeta';

/*
 * Вкладка «Рабочий стол» (ТЗ 3): задачи на сегодня, план найма, моя воронка за месяц и моя
 * мотивация. Рекрутер видит своё, руководитель рекрутинга — всех с отбором по рекрутеру.
 * Канбан — на соседней вкладке «Воронка»: на одном экране с четырьмя блоками доска из
 * десяти колонок не читается.
 *
 * Задачи — слева и первыми: это то, с чем рекрутер работает весь день. У строки задачи —
 * «Позвонить» и «Написать» прямо здесь: звонок уходит в iCore Phone, а карточка открывается с
 * окном результата, чтобы отметка не потерялась. Фильтры — за кнопкой, а не строкой селектов.
 */

const TASK_GROUPS = [
    { key: 'overdue', label: 'Просроченные', icon: AlertTriangle, tone: 'red' },
    { key: 'today', label: 'Перезвонить сегодня', icon: CalendarClock },
    { key: 'retry', label: 'Повторный дозвон', icon: PhoneMissed },
    { key: 'office', label: 'Приглашены в офис сегодня', icon: Building2 },
    // Собеседования онлайн с назначенным на сегодня временем (схема владельца 04.12.2026).
    { key: 'online', label: 'Собеседования онлайн сегодня', icon: Video },
    // Приглашённые на обучение, кого тренер отметил «Не был» в журнале группы и кто так и не пришёл: связаться,
    // перенести обучение или оформить отказ.
    { key: 'absent', label: 'Не пришли на обучение', icon: UserX },
];

const EMPTY_FILTERS = { vacancy_id: '', city: '', source_id: '', stage: '' };

const TaskRow = ({ card, onOpen, onCall, onWhatsapp }) => {
    const when = card.stage === 'invited_office' && card.office_visit_at ? card.office_visit_at
        : card.stage === 'online_interview' && card.online_at ? card.online_at : card.next_contact_at;
    return (
        <li className="group relative">
            <button type="button" onClick={() => onOpen(card.id)}
                    className="flex w-full items-center gap-3 px-4 py-2.5 pr-24 text-left transition hover:bg-slate-50">
                <div className="min-w-0 grow basis-0">
                    <div className="truncate text-[13.5px] font-medium text-slate-900">
                        {card.full_name || 'Без имени'}{card.candidate_no ? <span className="ml-1.5 text-[12px] font-normal text-slate-400">№{card.candidate_no}</span> : null}
                    </div>
                    {/* Источник и подстатус — второй строкой, под именем: справа на узкой строке они съедали
                        ФИО целиком («Недозвон / не ответил» длиннее прежнего «Недозвон»). */}
                    <div className="mt-0.5 flex min-w-0 items-center gap-1.5 overflow-hidden text-[12px] text-slate-500">
                        {card.source_name && <SourcePill name={card.source_name} color={card.source_color} className="min-w-0" />}
                        {card.substage && <Pill tone={SUBSTAGE_TONES[card.substage]} className="shrink-0">{SUBSTAGE_LABELS[card.substage]}</Pill>}
                        <span className="min-w-0 truncate">
                            {[card.vacancy_name || card.vacancy_text, card.city].filter(Boolean).join(' · ') || STAGE_LABELS[card.stage]}
                        </span>
                    </div>
                </div>
                {when && <span className="shrink-0 text-[12px] tabular-nums text-slate-500">{shortTime(when)}</span>}
            </button>
            {card.phone && (
                <div className={`absolute right-3 top-1/2 flex -translate-y-1/2 items-center gap-0.5 transition ${HOVER_REVEAL}`}>
                    <button type="button" className={ICON_BTN} aria-label="Позвонить" title="Позвонить из iCore Phone" onClick={() => onCall(card)}>
                        <Phone size={15} />
                    </button>
                    {onWhatsapp && card.whatsapp_link && (
                        <button type="button" className={ICON_BTN} aria-label="Написать в WhatsApp" title="Написать в WhatsApp — откроется чат" onClick={() => onWhatsapp(card)}>
                            <MessageCircle size={15} />
                        </button>
                    )}
                </div>
            )}
        </li>
    );
};

const DeskTab = ({ api, toast, boot, caps, onOpenCard, onOpenChat, onOpenRequest, version }) => {
    const [month, setMonth] = useState(currentMonth);
    // Месячная задача: рекрутер ведёт подбор и подзадачи (ФТ-8 — у любой задачи, не только из заявок), руководитель —
    // ещё статус и рекрутера. Сервер открывает её HR и её рекрутеру.
    const [openPlan, setOpenPlan] = useState(null);
    const [planVersion, setPlanVersion] = useState(0);
    const myId = boot?.me?.id;
    const canOpenPlan = (plan) => Boolean(caps.manage || (plan.recruiter_id && myId && Number(plan.recruiter_id) === Number(myId)));
    const [recruiterId, setRecruiterId] = useState('');
    // Фильтры рабочего стола (ТЗ 3): вакансия, город, источник, этап — на задачи и воронку.
    const [filters, setFilters] = useState(EMPTY_FILTERS);
    const [filtersOpen, setFiltersOpen] = useState(false);
    const [data, setData] = useState(null);
    const [loading, setLoading] = useState(true);

    useEffect(() => {
        let alive = true;
        setLoading(true);
        api.get('/desk', {
            month, recruiter_id: caps.lead && recruiterId ? recruiterId : undefined,
            vacancy_id: filters.vacancy_id || undefined, city: filters.city || undefined,
            source_id: filters.source_id || undefined, stage: filters.stage || undefined,
        })
            .then(({ data: payload }) => { if (alive) setData(payload); })
            .catch((error) => toast(errorOf(error, 'Не удалось загрузить рабочий стол'), 'error'))
            .finally(() => { if (alive) setLoading(false); });
        return () => { alive = false; };
    }, [api, month, recruiterId, filters, caps.lead, version, planVersion, toast]);

    const dictionaries = boot.dictionaries || {};
    const recruiterOptions = useMemo(() => [{ value: '', label: 'Все рекрутеры' },
        ...(dictionaries.recruiters || []).map((r) => ({ value: String(r.id), label: r.name }))], [dictionaries]);
    const filterOptions = useMemo(() => ({
        vacancies: [{ value: '', label: 'Все вакансии' }, ...(dictionaries.vacancies || []).map((v) => ({ value: String(v.id), label: v.name }))],
        cities: [{ value: '', label: 'Все города' }, ...(dictionaries.cities || []).map((c) => ({ value: c, label: c }))],
        sources: [{ value: '', label: 'Все источники' }, ...(dictionaries.sources || []).map((s) => ({ value: String(s.id), label: s.name }))],
        stages: [{ value: '', label: 'Все этапы' }, ...(boot.meta?.stages || []).map((s) => ({ value: s.code, label: s.label }))],
    }), [dictionaries, boot.meta]);
    const setFilter = (key) => (value) => setFilters((prev) => ({ ...prev, [key]: value }));
    const activeFilters = Object.values(filters).filter(Boolean).length;

    // Звонок — в обработчике клика (иначе браузер не пустит внешнюю схему), карточка — с окном результата.
    const call = (card) => {
        try {
            openICorePhoneCall(card.phone);
        } catch (error) {
            toast(error.message || 'Номер для звонка не разобран', 'error');
            return;
        }
        onOpenCard(card.id, { call: true });
    };
    // Переписка — в окне «Чаты» раздела (владелец 20.11.2026), касание пишет отправленное сообщение.
    const whatsapp = onOpenChat ? (card) => onOpenChat(card.id) : null;

    const tasks = data?.tasks || {};
    const taskTotal = Object.values(tasks).reduce((sum, items) => sum + items.length, 0);
    const funnel = data?.funnel || [];
    const funnelMax = Math.max(1, ...funnel.map((row) => row.count));
    const mine = recruiterId || !caps.lead;

    return (
        <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-2">
                {/* Следующий месяц тоже открыт: месячная задача из заявки ложится в месяц срока по SLA (ФТ-5), а
                    искать людей рекрутер начинает сразу. */}
                <MonthSwitch value={month} onChange={setMonth} max={shiftMonth(currentMonth(), 1)} />
                {caps.lead && (
                    <CustomSelect variant="ios" value={recruiterId} onChange={setRecruiterId} options={recruiterOptions}
                                  className="w-56" ariaLabel="Рекрутер" searchable />
                )}
                <FiltersToggle open={filtersOpen} count={activeFilters} onToggle={() => setFiltersOpen((v) => !v)} />
            </div>
            <FiltersRow open={filtersOpen} count={activeFilters} onReset={() => setFilters(EMPTY_FILTERS)}>
                <CustomSelect variant="ios" value={filters.vacancy_id} onChange={setFilter('vacancy_id')} options={filterOptions.vacancies} className="w-44" ariaLabel="Вакансия" />
                <CustomSelect variant="ios" value={filters.city} onChange={setFilter('city')} options={filterOptions.cities} className="w-40" ariaLabel="Город" searchable />
                <CustomSelect variant="ios" value={filters.source_id} onChange={setFilter('source_id')} options={filterOptions.sources} className="w-44" ariaLabel="Источник" />
                <CustomSelect variant="ios" value={filters.stage} onChange={setFilter('stage')} options={filterOptions.stages} className="w-48" ariaLabel="Этап" />
            </FiltersRow>

            {loading && !data ? <Loading text="Собираем рабочий стол…" /> : null}
            {data && (
                <div className="grid gap-4 pt-1 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
                    {/* Задачи на сегодня (ТЗ 3) — первыми и слева: с ними рекрутер работает весь день. */}
                    <Group title={`Задачи на сегодня${taskTotal ? ` · ${taskTotal}` : ''}`}>
                        <div className={`${iosCard} overflow-hidden`}>
                            {taskTotal === 0 ? <Empty>На сегодня задач нет</Empty> : TASK_GROUPS.map((group) => (tasks[group.key] || []).length ? (
                                <div key={group.key}>
                                    <GroupHeading icon={group.icon} label={group.label} count={tasks[group.key].length} tone={group.tone} />
                                    <ul className="divide-y divide-slate-100">
                                        {tasks[group.key].map((card) => (
                                            <TaskRow key={card.id} card={card} onOpen={onOpenCard} onCall={call} onWhatsapp={whatsapp} />
                                        ))}
                                    </ul>
                                </div>
                            ) : null)}
                        </div>
                    </Group>

                    <div className="space-y-4">
                        {/* План найма (ТЗ 1.2, 3): месячные задачи — план FTE, факт, остаток, срок. */}
                        <Group title="План найма">
                            <div className={`${iosCard} overflow-hidden`}>
                                {data.plans.length === 0
                                    ? <Empty>На этот месяц задач на найм нет{caps.manage ? ' — они заводятся в «Настройках»' : ''}</Empty>
                                    : (
                                        <ul className="divide-y divide-slate-100">
                                            {data.plans.map((plan) => {
                                                const total = Number(plan.plan_fte) || 0;
                                                const done = total ? Math.min(100, (plan.fact / total) * 100) : 0;
                                                const clickable = canOpenPlan(plan);
                                                // Ход месячной задачи (HR-процесс) — словом, только если он не обычный «Открыта».
                                                const stage = plan.status && plan.status !== 'open' ? MONTHLY_STATUS_LABELS[plan.status] : '';
                                                return (
                                                    <li key={plan.id} className={`px-4 py-2.5 ${clickable ? 'cursor-pointer transition hover:bg-slate-50' : ''}`}
                                                        onClick={clickable ? () => setOpenPlan(plan.id) : undefined}>
                                                        <div className="flex items-center gap-3">
                                                            <div className="min-w-0 grow basis-0">
                                                                <div className="truncate text-[13.5px] font-medium text-slate-900">
                                                                    {plan.vacancy_name || 'Любая вакансия'}{plan.department_name ? ` · ${plan.department_name}` : ''}
                                                                </div>
                                                                <div className="truncate text-[12px] text-slate-500">
                                                                    {plan.recruiter_name ? plan.recruiter_name : 'Общий план'}
                                                                    {plan.planned_date ? ` · до ${fullDate(plan.planned_date)}` : ''}
                                                                    {stage ? ` · ${stage}` : ''}
                                                                </div>
                                                            </div>
                                                            <div className="text-right tabular-nums">
                                                                <div className="text-[14px] font-semibold text-slate-900">
                                                                    {plan.fact} <span className="font-normal text-slate-400">/ {total}</span>
                                                                </div>
                                                                <div className={`text-[11.5px] ${plan.overdue ? 'text-rose-600' : 'text-slate-400'}`}>
                                                                    {plan.remaining > 0 ? `осталось ${plan.remaining}` : 'закрыт'}{plan.overdue ? ' · просрочен' : ''}
                                                                </div>
                                                            </div>
                                                        </div>
                                                        <div className="mt-2 h-1 overflow-hidden rounded-full bg-slate-100">
                                                            <div className={`h-full rounded-full ${plan.remaining > 0 ? (plan.overdue ? 'bg-rose-500' : 'bg-blue-500') : 'bg-emerald-500'}`} style={{ width: `${done}%` }} />
                                                        </div>
                                                    </li>
                                                );
                                            })}
                                        </ul>
                                    )}
                            </div>
                            {openPlan && (
                                <PlanSheet key={openPlan} open planId={openPlan} api={api} toast={toast}
                                           recruiters={dictionaries.recruiters || []} canManage={Boolean(caps.manage)}
                                           onClose={() => setOpenPlan(null)} onChanged={() => setPlanVersion((value) => value + 1)}
                                           onOpenRequest={onOpenRequest ? (id) => { setOpenPlan(null); onOpenRequest(id); } : undefined} />
                            )}
                        </Group>

                        {/* Моя воронка (ТЗ 3): взятые в работу за месяц и конверсия между этапами. */}
                        <Group title={mine ? 'Моя воронка' : 'Воронка за месяц'}>
                            <div className={`${iosCard} p-4`}>
                                {funnel.every((row) => !row.count)
                                    ? <Empty>За этот месяц карточек в работу не брали</Empty>
                                    : (
                                        <ul className="space-y-2">
                                            {funnel.map((row) => (
                                                <li key={row.stage} className="grid grid-cols-[minmax(0,1fr)_auto] items-center gap-x-3 gap-y-0.5">
                                                    <div className="flex items-center justify-between text-[12.5px] text-slate-600">
                                                        <span className="truncate">{FUNNEL_LABELS[row.stage] || row.label}</span>
                                                        <span className="tabular-nums text-slate-400">{row.stage === 'in_work' ? '' : percent(row.from_previous)}</span>
                                                    </div>
                                                    <span className="w-10 text-right text-[13.5px] font-semibold tabular-nums text-slate-900">{row.count}</span>
                                                    <div className="col-span-2 h-1.5 overflow-hidden rounded-full bg-slate-100">
                                                        <div className="h-full rounded-full bg-blue-500" style={{ width: `${Math.max(2, (row.count / funnelMax) * 100)}%` }} />
                                                    </div>
                                                </li>
                                            ))}
                                        </ul>
                                    )}
                            </div>
                        </Group>

                        {/* Моя мотивация (ТЗ 7.2): засчитано за месяц, ожидают подтверждения 7 смен. */}
                        <Group title={mine ? 'Моя мотивация' : 'Мотивация за месяц'}>
                            <div className="grid grid-cols-2 gap-3">
                                <Stat label="Засчитано за месяц" value={data.motivation.counted} tone={data.motivation.counted ? 'green' : undefined} />
                                <Stat label="Ожидают 7 смен" value={data.motivation.pending} />
                            </div>
                            {data.motivation.items.length > 0 && (
                                <div className={`${iosCard} mt-3 overflow-hidden`}>
                                    <ul className="divide-y divide-slate-100">
                                        {data.motivation.items.map((item) => (
                                            <li key={item.id}>
                                                <button type="button" onClick={() => onOpenCard(item.card_id)}
                                                        className="flex w-full items-center gap-3 px-4 py-2.5 text-left transition hover:bg-slate-50">
                                                    <div className="min-w-0 grow basis-0">
                                                        <div className="truncate text-[13.5px] font-medium text-slate-900">
                                                            {item.full_name || 'Без имени'}<span className="ml-1.5 text-[12px] font-normal text-slate-400">№{item.candidate_no}</span>
                                                        </div>
                                                        <div className="truncate text-[12px] text-slate-500">
                                                            {[item.vacancy_name, caps.lead && !recruiterId ? item.recruiter_name : null,
                                                                item.status === 'pending' ? `${item.shifts_done} из ${boot.meta.shifts_to_hire} ${plural(boot.meta.shifts_to_hire, 'смены', 'смен', 'смен')}` : null,
                                                                item.confirmed_at ? `подтверждено ${shortTime(item.confirmed_at)}` : null].filter(Boolean).join(' · ')}
                                                        </div>
                                                    </div>
                                                    <Pill tone={MOTIVATION_TONES[item.status]}>{MOTIVATION_LABELS[item.status]}</Pill>
                                                </button>
                                            </li>
                                        ))}
                                    </ul>
                                </div>
                            )}
                        </Group>
                    </div>
                </div>
            )}
        </div>
    );
};

export default DeskTab;
