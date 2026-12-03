import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Bar, BarChart, CartesianGrid, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { Loader2, Minus, Plus, RefreshCw, Table2, X } from 'lucide-react';
import { APPLE_FONT, IosHint, IosSegmented, iosBtnSecondary } from '../ui/ios';
import { ConfirmDialog, Empty, Loading, Stat } from './hiringUi';
import {
    errorOf, hhFloorLine, hhLearnWait, hhPercent, hhRelevanceTone, hhStatsChartRows, longTime, plural,
} from './hiringMeta';

/*
 * «Статистика» вакансии во вкладке «База hh» (задача IC-5, 01.12.2026: «Вести статистику по каждой вакансии: кол-во
 * отобранных, оценённых, подходящих и неподходящих резюме, % релевантности, динамика показателя и основные причины
 * отклонения. Цель: … довести долю подходящих резюме среди оценённых рекрутером до 95% и выше без существенного
 * сокращения кол-ва релевантных кандидатов»).
 *
 * Считается по резюме, найденным за период. Отобрано ботом — балл ИИ от 70 (зелёный балл); релевантность = подошли ÷
 * оценено среди отобранных; ниже 70 — те, кому бот занизил балл, а рекрутер отметил «Подходит» (так видно, что
 * строгость бота не съедает подходящих). Ход релевантности — по дням поиска, столбиками; цель — линией. Ниже — причины
 * «Не подходит» и уточнения, которым бот научился по оценкам: руководитель может убрать неверное, бот его больше не
 * предложит, и обновить критерии сразу, не дожидаясь сторожа.
 *
 * График — по методике dataviz проекта (как QaChart «ИИ-оценки»): один ряд — один цвет без легенды, столбик ≤ 24 px со
 * скруглённым верхом, волосяная сплошная сетка, подсказка при наведении и таблица той же формы по кнопке.
 */

const PERIODS = [
    { value: 7, label: '7 дней' },
    { value: 30, label: '30 дней' },
    { value: 0, label: 'Всё время' },
];
const SERIES = '#2a78d6';      // проверенный цвет одного ряда (QaChart)
const INK = '#64748b';
const GRID = '#e8edf3';
const TARGET_LINE = '#94a3b8';
const CARD = 'rounded-2xl bg-white p-4 ring-1 ring-slate-200/70 sm:p-5';

const ChartTooltip = ({ active, payload }) => {
    if (!active || !payload?.length) return null;
    const row = payload[0].payload;
    return (
        <div className="rounded-xl bg-white/95 px-3 py-2 text-[12px] shadow-[0_10px_30px_rgba(15,23,42,0.14)] ring-1 ring-slate-200/80 backdrop-blur-xl"
             style={{ fontFamily: APPLE_FONT }}>
            <div className="mb-1 font-semibold text-slate-800">{row.label}</div>
            {row.rated ? (
                <>
                    <div className="flex justify-between gap-4"><span className="text-slate-500">Релевантность</span>
                        <span className="font-medium tabular-nums text-slate-900">{hhPercent(row.relevance)}</span></div>
                    <div className="flex justify-between gap-4"><span className="text-slate-500">Оценено</span>
                        <span className="tabular-nums text-slate-900">{row.rated}</span></div>
                    <div className="flex justify-between gap-4"><span className="text-slate-500">Подошли</span>
                        <span className="tabular-nums text-slate-900">{row.fit}</span></div>
                </>
            ) : <div className="text-slate-500">Отобранных оценок нет</div>}
        </div>
    );
};

const RelevanceChart = ({ rows, target }) => {
    const [table, setTable] = useState(false);
    const tick = { fontSize: 11, fill: INK, fontFamily: APPLE_FONT };
    const any = rows.some((row) => row.rated);
    return (
        <figure aria-label="Релевантность отбора по дням поиска">
            {/* Сеткой, а не flex: оболочка телефона ставит flex-ряд с items-start столбиком, и значок таблицы уезжал вниз. */}
            <div className="grid items-start gap-3" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
                <figcaption className="min-w-0">
                    <div className="text-[13px] font-semibold text-slate-900">Релевантность по дням поиска</div>
                    <div className="mt-0.5 text-[11.5px] text-slate-500">
                        подошли ÷ оценено, среди резюме с баллом от 70 · линия — цель {target}%
                    </div>
                </figcaption>
                <button type="button" onClick={() => setTable((value) => !value)} aria-pressed={table}
                        title={table ? 'Показать график' : 'Показать таблицей'} aria-label={table ? 'Показать график' : 'Показать таблицей'}
                        className={`grid h-7 w-7 shrink-0 place-items-center rounded-lg transition ${
                            table ? 'bg-slate-200/70 text-slate-700' : 'text-slate-400 hover:bg-slate-100 hover:text-slate-600'}`}>
                    <Table2 size={14} aria-hidden="true" />
                </button>
            </div>
            {!any ? <Empty>За период отобранных резюме ещё не оценивали</Empty> : table ? (
                <div className="mt-3 max-h-[220px] overflow-auto">
                    <table className="w-full text-[12.5px]">
                        <thead>
                            <tr className="text-left text-[11px] uppercase tracking-wide text-slate-400">
                                <th className="py-1.5 pr-3 font-medium">День</th>
                                <th className="py-1.5 pr-3 text-right font-medium">Оценено</th>
                                <th className="py-1.5 pr-3 text-right font-medium">Подошли</th>
                                <th className="py-1.5 text-right font-medium">Релевантность</th>
                            </tr>
                        </thead>
                        <tbody>
                            {rows.filter((row) => row.rated).map((row) => (
                                <tr key={row.day} className="border-t border-slate-100">
                                    <td className="py-1.5 pr-3 text-slate-700">{row.label}</td>
                                    <td className="py-1.5 pr-3 text-right tabular-nums text-slate-900">{row.rated}</td>
                                    <td className="py-1.5 pr-3 text-right tabular-nums text-slate-900">{row.fit}</td>
                                    <td className="py-1.5 text-right tabular-nums text-slate-900">{hhPercent(row.relevance)}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            ) : (
                <div className="mt-3 h-[200px]">
                    <ResponsiveContainer width="100%" height="100%">
                        <BarChart data={rows} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
                            <CartesianGrid vertical={false} stroke={GRID} />
                            <XAxis dataKey="label" tick={tick} tickLine={false} axisLine={{ stroke: GRID }}
                                   interval="preserveStartEnd" minTickGap={10} />
                            <YAxis domain={[0, 100]} ticks={[0, 25, 50, 75, 100]} tickFormatter={(value) => `${value}%`}
                                   tick={tick} tickLine={false} axisLine={false} width={42} />
                            {/* Цель — линией без подписи на поле: подпись в подзаголовке не налезает на столбики. */}
                            <ReferenceLine y={target} stroke={TARGET_LINE} strokeWidth={1} ifOverflow="extendDomain" />
                            <Tooltip cursor={{ fill: 'rgba(148,163,184,0.12)' }} content={<ChartTooltip />} />
                            <Bar dataKey="relevance" fill={SERIES} radius={[4, 4, 0, 0]} maxBarSize={24} isAnimationActive={false} />
                        </BarChart>
                    </ResponsiveContainer>
                </div>
            )}
        </figure>
    );
};

/* Причины «Не подходит» вакансии: сколько раз выбрали каждую. О личном (возраст, пол) — с пометкой: бот на них не учится
   (задача IC-5), но видеть, сколько отказов по возрасту, руководителю важно (владелец 03.12.2026). onEdit — у
   руководителя: окно «Причины» этой вакансии. */
const Reasons = ({ stats, onEdit = null }) => {
    const total = (stats.reasons || []).reduce((sum, item) => sum + item.count, 0);
    const top = Math.max(1, ...(stats.reasons || []).map((item) => item.count));
    return (
        <div>
            {/* Сеткой: оболочка телефона ставит flex-ряды столбиком. */}
            <div className="grid items-start gap-3" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
                <div className="min-w-0">
                    <div className="text-[13px] font-semibold text-slate-900">Причины «Не подходит»</div>
                    <div className="mt-0.5 text-[11.5px] text-slate-500">сколько раз рекрутеры выбрали причину</div>
                </div>
                {onEdit && <button type="button" className={iosBtnSecondary} onClick={onEdit}>Причины вакансии</button>}
            </div>
            {total === 0 ? <Empty>Причин пока нет — они появятся с отметками «Не подходит»</Empty> : (
                <ul className="mt-3 space-y-2.5">
                    {stats.reasons.map((item) => (
                        <li key={item.code} className="grid items-center gap-x-3 gap-y-1" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
                            <span className="truncate text-[13px] text-slate-800">
                                {item.label}
                                {item.personal && <span className="text-[12px] text-slate-400"> · бот не учится</span>}
                            </span>
                            <span className="text-right text-[13px] font-medium tabular-nums text-slate-900"
                                  title={item.selected ? `из них с баллом от 70: ${item.selected}` : undefined}>{item.count}</span>
                            <span className="col-span-2 block h-1.5 rounded-full bg-slate-100" aria-hidden="true">
                                <span className="block h-1.5 rounded-full" style={{ width: `${Math.max(4, (item.count / top) * 100)}%`, background: SERIES }} />
                            </span>
                        </li>
                    ))}
                </ul>
            )}
            {(stats.worded > 0 || stats.unexplained > 0) && (
                <div className="mt-3 space-y-0.5 text-[12px] text-slate-500">
                    {stats.worded > 0 && <div>Только своими словами: <span className="tabular-nums">{stats.worded}</span></div>}
                    {stats.unexplained > 0 && <div>Без причины (отмечены до её появления): <span className="tabular-nums">{stats.unexplained}</span></div>}
                </div>
            )}
        </div>
    );
};

/* Отсев «Новых» (владелец 02.12.2026: «сам выводил закономерность и отсекал заведомо не подходящие карточки что бы
   рекрутерам не приходилось постоянно вручную чистить»): сколько кандидатов бот сейчас отсеял по порогу, сколько вернули
   рекрутеры (и сколько из них подошли — так видно, ошибается ли бот), и сам порог словами. Фильтры поиска карточек не
   прячут — они уходят в поиск на hh. */
const Screening = ({ screening }) => (
    <div>
        <div className="flex items-center gap-1.5 text-[13px] font-semibold text-slate-900">
            Отсев «Новых»
            <IosHint text={'Кого бот уверенно счёл неподходящим по оценкам рекрутеров, — в «Отсеяно». Рекрутер может вернуть '
                + 'любого в список, и бот его больше не отсеет. Отказы, которые объясняют фильтры поиска (например, возраст), '
                + 'бот в обучение не берёт.'} />
        </div>
        <div className="mt-3 grid gap-2 sm:grid-cols-2">
            <Stat label="Бот отсеял по баллу" value={screening.floor_count ?? 0} />
            <Stat label="Вернули в список" value={screening.kept || 0}
                  sub={screening.kept ? `подошли ${screening.kept_fit || 0}` : undefined} />
        </div>
        <div className="mt-3 text-[12.5px] leading-snug text-slate-600">{hhFloorLine(screening)}</div>
    </div>
);

const Lessons = ({ stats, manage, onRemove }) => {
    const lessons = stats.lessons || [];
    const groups = [
        { kind: 'unfit', title: 'Не подходят', icon: Minus, tone: 'text-rose-600' },
        { kind: 'fit', title: 'Подходят', icon: Plus, tone: 'text-emerald-600' },
    ];
    const wait = hhLearnWait(stats);
    return (
        <div>
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                <div className="flex items-center gap-1.5 text-[13px] font-semibold text-slate-900">
                    Чему научился бот
                    <IosHint text={'Бот сравнивает отметки рекрутеров со своими баллами и сам дописывает уточнения к портрету — только '
                        + 'профессиональные: опыт, навыки, график, город, зарплата. Возраст, пол и прочее личное он не учитывает. '
                        + 'Уточнения сразу идут в оценку новых резюме, верх списка «Новые» оценивается заново.'} />
                </div>
                {stats.lessons_at && (
                    <div className="text-[11.5px] text-slate-500">
                        обновлено {longTime(stats.lessons_at)}
                        {stats.lessons_rated ? ` · по ${stats.lessons_rated} ${plural(stats.lessons_rated, 'отметке', 'отметкам', 'отметкам')}` : ''}
                    </div>
                )}
            </div>
            {stats.learning && (
                <div className="mt-2 inline-flex items-center gap-1.5 text-[12.5px] text-slate-500">
                    <Loader2 size={13} className="animate-spin" /> Бот обновляет критерии…
                </div>
            )}
            {stats.learn_error && !stats.learning && (
                <div className="mt-2 text-[12.5px] text-amber-700">Последнее обновление не удалось: {stats.learn_error}</div>
            )}
            {stats.lessons_note && lessons.length > 0 && <div className="mt-1 text-[12.5px] text-slate-500">{stats.lessons_note}</div>}
            {lessons.length === 0 ? (
                <Empty>{wait || 'Уточнений пока нет — бот добавит их, когда увидит повторяющиеся расхождения с рекрутерами'}</Empty>
            ) : (
                <div className="mt-3 space-y-3">
                    {groups.map((group) => {
                        const items = lessons.filter((item) => item.kind === group.kind);
                        if (!items.length) return null;
                        const Icon = group.icon;
                        return (
                            <div key={group.kind}>
                                <div className="mb-1 text-[11.5px] font-semibold uppercase tracking-wide text-slate-400">{group.title}</div>
                                <ul className="divide-y divide-slate-100">
                                    {items.map((item) => (
                                        <li key={item.text} className="group grid items-start gap-2 py-2" style={{ gridTemplateColumns: 'auto minmax(0, 1fr) auto' }}>
                                            <Icon size={14} className={`mt-[3px] ${group.tone}`} aria-hidden="true" />
                                            <span className="text-[13px] leading-snug text-slate-800">
                                                {item.text}
                                                {item.support > 0 && (
                                                    <span className="ml-1.5 whitespace-nowrap text-[11.5px] text-slate-400">
                                                        по {item.support} {plural(item.support, 'отметке', 'отметкам', 'отметкам')}
                                                    </span>
                                                )}
                                            </span>
                                            {manage ? (
                                                <button type="button" onClick={() => onRemove(item)} aria-label={`Убрать уточнение «${item.text}»`}
                                                        title="Убрать — бот больше не будет его предлагать"
                                                        className="grid h-7 w-7 place-items-center rounded-full text-slate-300 transition hover:bg-slate-100 hover:text-slate-600">
                                                    <X size={14} />
                                                </button>
                                            ) : <span />}
                                        </li>
                                    ))}
                                </ul>
                            </div>
                        );
                    })}
                </div>
            )}
        </div>
    );
};

const BaseStats = ({ api, toast, vacancy, refreshKey = 0, onEditReasons = null }) => {
    const [days, setDays] = useState(30);
    const [stats, setStats] = useState(null);
    const [learning, setLearning] = useState(false);
    const [removing, setRemoving] = useState(null);
    const [removeBusy, setRemoveBusy] = useState(false);
    const seq = useRef(0);
    const vacancyId = vacancy?.hh_vacancy_id;

    const load = useCallback((quiet) => {
        if (!vacancyId) return;
        const mine = ++seq.current;
        api.get(`/hh/base/${vacancyId}/stats`, { days })
            .then(({ data }) => { if (mine === seq.current) setStats(data); })
            .catch((error) => { if (mine === seq.current && quiet !== true) toast(errorOf(error, 'Статистика не загрузилась'), 'error'); });
    }, [api, vacancyId, days, toast]);
    useEffect(() => { setStats(null); }, [vacancyId, days]);
    useEffect(() => { load(); }, [load]);
    // Тычок живого канала по вакансии (новая оценка, новые уточнения) — перечитать тихо.
    const seen = useRef(refreshKey);
    useEffect(() => {
        if (refreshKey === seen.current) return;
        seen.current = refreshKey;
        load(true);
    }, [refreshKey, load]);

    const rows = useMemo(() => hhStatsChartRows(stats?.series, stats?.step), [stats]);
    const learnNow = () => {
        if (!vacancyId || learning) return;
        setLearning(true);
        api.post(`/hh/search/${vacancyId}/learn`, { days })
            .then(({ data }) => { setStats(data); toast('Критерии отбора обновлены по оценкам рекрутеров', 'success'); })
            .catch((error) => toast(errorOf(error, 'Критерии не обновились'), 'error'))
            .finally(() => setLearning(false));
    };
    const remove = () => {
        if (!removing || removeBusy) return;
        setRemoveBusy(true);
        api.post(`/hh/search/${vacancyId}/lessons/remove`, { text: removing.text, days })
            .then(({ data }) => { setStats(data); setRemoving(null); toast('Уточнение убрано — бот его больше не предложит', 'success'); })
            .catch((error) => toast(errorOf(error, 'Не получилось убрать'), 'error'))
            .finally(() => setRemoveBusy(false));
    };

    if (!vacancyId) return null;
    const manage = Boolean(stats?.can_manage);
    const canLearn = manage && (stats?.rated_total || 0) >= (stats?.learn_manual_min || 5) && !stats?.learning;
    return (
        <div className="max-w-5xl space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-3">
                <IosSegmented value={days} onChange={setDays} options={PERIODS} size="sm" ariaLabel="Период статистики" />
                {manage && (
                    <button type="button" className={iosBtnSecondary} disabled={!canLearn || learning} onClick={learnNow}
                            title={canLearn ? 'Сравнить оценки рекрутеров с баллами и уточнить критерии сейчас'
                                : `Нужно хотя бы ${stats?.learn_manual_min || 5} оценок`}>
                        <RefreshCw size={15} className={learning ? 'animate-spin' : ''} /> Обновить критерии
                    </button>
                )}
            </div>
            {!stats ? <Loading text="Считаем статистику…" /> : (
                <>
                    <div className="grid gap-2 sm:grid-cols-3 lg:grid-cols-5">
                        <Stat label="Релевантность отбора" value={hhPercent(stats.relevance)}
                              tone={hhRelevanceTone(stats.relevance, stats.target)}
                              hint={`Подошли ÷ оценено — среди резюме с баллом ИИ от ${stats.threshold}. Цель — ${stats.target}% и выше.`}
                              sub={`цель ${stats.target}%`} />
                        <Stat label="Отобрано ботом" value={stats.selected}
                              hint={`Резюме с баллом ИИ от ${stats.threshold} среди найденных за период`}
                              sub={`из ${stats.found} ${plural(stats.found, 'найденного', 'найденных', 'найденных')}`} />
                        <Stat label="Оценено" value={stats.rated} sub="из отобранных"
                              hint="Отобранные резюме, которые рекрутеры отметили «Подходит» или «Не подходит» (взять в работу — тоже «Подходит»)" />
                        <Stat label="Подошли" value={stats.fit} />
                        <Stat label="Не подошли" value={stats.unfit} />
                    </div>
                    {stats.low_rated > 0 && (
                        <div className="text-[12.5px] text-slate-500">
                            С баллом ниже {stats.threshold} оценено <span className="tabular-nums">{stats.low_rated}</span>
                            {stats.low_fit > 0
                                ? <>, из них «Подходит» — <span className="tabular-nums">{stats.low_fit}</span>:{' '}
                                    {plural(stats.low_fit, 'этому кандидату', 'этим кандидатам', 'этим кандидатам')} бот занизил балл</>
                                : ' — все не подошли, бот их оценил верно'}
                        </div>
                    )}
                    <div className="grid gap-4 lg:grid-cols-2">
                        <section className={CARD}><RelevanceChart rows={rows} target={stats.target} /></section>
                        <section className={CARD}><Reasons stats={stats} onEdit={onEditReasons} /></section>
                    </div>
                    {stats.screening && <section className={CARD}><Screening screening={stats.screening} /></section>}
                    <section className={CARD}><Lessons stats={stats} manage={manage} onRemove={setRemoving} /></section>
                </>
            )}
            <ConfirmDialog open={Boolean(removing)} onClose={() => setRemoving(null)} busy={removeBusy} onConfirm={remove}
                           title="Убрать уточнение?" confirmLabel="Убрать" danger
                           text={removing ? `«${removing.text}» уйдёт из оценки резюме, и бот больше не будет его предлагать. `
                               + 'Верх списка «Новые» оценится заново.' : ''} />
        </div>
    );
};

export default BaseStats;
