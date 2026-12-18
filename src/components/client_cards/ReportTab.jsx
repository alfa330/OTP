/* Вкладка «Отчёт» раздела «Запросы КЦ» — отчёты за период:
 *
 * «Обращения» (задача #335, п. 11): причины обращений деревом (основная причина → подтемы всех
 * уровней), города, дни и операторы — из заполненных карточек, без ручного сбора. Каждая доля
 * подписана: от чего она считается, видно в заголовке колонки и под «i». Карточка с двумя
 * причинами входит в строки обеих, поэтому доли причин в сумме бывают больше 100 % — об этом
 * сказано там же, а не оставлено на догадку.
 *
 * «Тематика по городам», «Реестр запросов» (для главы ООЗ) и «Ошибки в категориях» — ReportViews.jsx
 * (владелец, 17–18.12.2026). Какие отчёты человеку открыты, решает сервер (boot.report_views):
 * руководителю — все, ведущему запросы без руководства (глава ООЗ) — один реестр, без переключателя.
 * Период, «Линия / Чаты», «Какие звонки» и выгрузка в Excel — общие для всех отчётов, выбранный отчёт
 * запоминается. Над причинами «Обращений» — плитки по водителям, клиентам и третьим лицам (18.12.2026).
 */
import React, { useMemo, useState } from 'react';
import { BarChart3, ChevronDown, Download, Loader2 } from 'lucide-react';

import InfoHint from '../common/InfoHint';
import IosDateRangePicker from '../ui/DateRangePicker';
import { IosSegmented, iosBtnSecondary, iosCard, iosGroupLabel } from '../ui/ios';
import { saveBlobResponse } from './download';
import { CitiesReport, CorrectionsReport, RegistryReport, Tile, useReport } from './ReportViews';
import {
    AUDIENCE_GROUP_LABELS, CHANNEL_FILTERS, DIRECTION_FILTERS, NO_ACCOUNT_LABEL as NO_ACCOUNT, almatyToday, errorText,
    fmtSeconds, fmtShare, periodPreset, reportReasonGroups, reportReasonRows,
} from './cardRules';
import { periodPresets } from './JournalTab';
import { EmptyState, Spinner } from './ui';

const CITY_UNKNOWN = 'Город не указан';

/* Строка разреза: название, число, доля и тонкая полоса доли. Полоса одного цвета —
   это длина, а не оценка. */
const BarRow = ({ title, count, whole, bold = false, depth = 0, muted = false, tree = false, onToggle = null, open = false }) => {
    const share = whole ? Math.min(100, (count / whole) * 100) : 0;
    const body = (
        <>
            {/* Уровень дерева причин — отступом: подтема стоит под своей причиной. */}
            <span className="flex min-w-0 items-center gap-1.5" style={depth ? { paddingLeft: depth * 20 } : undefined}>
                {onToggle && <ChevronDown size={14} className={`shrink-0 text-slate-400 transition-transform ${open ? 'rotate-180' : ''}`} />}
                {/* В дереве причина без подтем держит место стрелки: названия уровня стоят в одну линию. */}
                {tree && !onToggle && <span className="w-3.5 shrink-0" aria-hidden="true" />}
                <span className={`min-w-0 truncate ${bold ? 'font-medium text-slate-900' : muted ? 'text-slate-500' : 'text-slate-700'}`}>{title}</span>
            </span>
            <span className="hidden h-1.5 overflow-hidden rounded-full bg-slate-100 sm:block">
                <span className="block h-full rounded-full bg-slate-400" style={{ width: `${share}%` }} />
            </span>
            <span className={`text-right tabular-nums ${bold ? 'font-semibold text-slate-900' : 'text-slate-700'}`}>{count}</span>
            <span className="text-right tabular-nums text-slate-500">{fmtShare(count, whole)}</span>
        </>
    );
    const grid = 'grid w-full grid-cols-[minmax(0,1fr)_56px_72px] items-center gap-3 px-4 py-2 text-left text-[13px] sm:grid-cols-[minmax(0,1.4fr)_minmax(60px,1fr)_56px_72px]';
    return onToggle
        ? <button type="button" onClick={onToggle} aria-expanded={open} className={`${grid} hover:bg-slate-50`}>{body}</button>
        : <div className={grid}>{body}</div>;
};

const TableHead = ({ first, shareHint }) => (
    <div className="grid grid-cols-[minmax(0,1fr)_56px_72px] items-center gap-3 border-b border-slate-100 px-4 py-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400 sm:grid-cols-[minmax(0,1.4fr)_minmax(60px,1fr)_56px_72px]">
        <span>{first}</span>
        <span className="hidden sm:block" />
        <span className="text-right">Карточек</span>
        <span className="flex items-center justify-end whitespace-nowrap">Доля<InfoHint side="left" className="ml-1.5 align-middle" text={shareHint} /></span>
    </div>
);

/* Плитки по веткам «кто обращается» (владелец, 18.12.2026: «деление между клиентами, водителями и посторонним
   обращением»): заполненные карточки по ветке причины — как в «Причинах обращений». Три плитки во всю ширину ряда. */
const AudienceTiles = ({ audiences, done }) => (
    <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        {audiences.map((item) => (
            <Tile key={item.audience} label={AUDIENCE_GROUP_LABELS[item.audience] || item.audience} value={item.done}
                  sub={item.done ? [`${fmtShare(item.done, done)} от заполненных`, `людей ${item.people}`,
                      item.requests ? `запросов ${item.requests}` : ''].filter(Boolean).join(' · ') : ''}
                  hint="Заполненные карточки с причиной из этой ветки — как в «Причинах обращений». Карточка с причинами двух веток входит в обе. Незаполненные — только в общих плитках: причины у них нет." />
        ))}
    </div>
);

/* Отчёт «Обращения»: плитки итогов, причины деревом, города, операторы, дни. Грузится, только
   когда открыт: ведущему запросы без руководства этот отчёт не открыт вовсе. */
function CardsReport({ api, params, toast, onTotals }) {
    const { data, failed, loading, reload } = useReport(api.report, params, toast, 'Отчёт не загрузился');
    const [open, setOpen] = useState(() => new Set());
    const toggle = (id) => setOpen((prev) => {
        const next = new Set(prev);
        if (next.has(id)) next.delete(id); else next.add(id);
        return next;
    });
    const totals = data?.totals;
    const calls = totals?.calls || 0;
    React.useEffect(() => { onTotals?.(data ? calls : null); }, [data, calls, onTotals]);

    if (failed && !data) {
        return (
            <EmptyState title={failed}>
                <button type="button" onClick={reload} className={`${iosBtnSecondary} mt-4`}>Повторить</button>
            </EmptyState>
        );
    }
    if (!data) return <Spinner text="Считаем отчёт…" />;
    if (!totals.calls) {
        return (
            <EmptyState icon={BarChart3} title="За период звонков с карточкой не было"
                        text="Отчёт собирается сам из карточек, которые операторы заполняют в iCORE Phone." />
        );
    }
    const done = totals.done || 0;
    const noAccount = totals.no_account || 0;
    // Обращения из «Чатов Тез» (карточка, начатая в переписке): с ними отчёт считает обращения, а не
    // только звонки, и подписи это говорят. Без чатов отчёт выглядит, как раньше.
    const chats = totals.chats || 0;
    const unitOf = chats ? 'обращений' : 'звонков';
    const shareHint = `Доля = карточек ÷ заполненных карточек за период (${done}). Не от всех ${unitOf}: у незаполненной карточки причины и города нет.`;
    return (
        <div className={`space-y-4 transition-opacity ${loading ? 'opacity-60' : ''}`} aria-busy={loading}>
            <div className="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
                {chats ? (
                    <Tile label="Обращений" value={totals.calls}
                          sub={params.channel === 'chat' ? '' : `входящих ${totals.incoming} · исходящих ${totals.outgoing} · из чатов ${chats}`}
                          hint="Звонки, по которым телефон открыл карточку, и переписки «Чатов Тез», в которых оператор начал карточку. Звонки без разговора и без записи и нетронутые карточки чатов не считаются." />
                ) : (
                    <Tile label="Звонков" value={totals.calls} sub={`входящих ${totals.incoming} · исходящих ${totals.outgoing}`}
                          hint="Состоявшиеся звонки, по которым телефон открыл карточку. Звонки без разговора и без записи оператора не считаются." />
                )}
                <Tile label="Заполнено" value={done} sub={`${fmtShare(done, totals.calls)} от ${unitOf}`}
                      hint={`Оператор выбрал аккаунт (или отметил «Аккаунта нет») и причину и сохранил карточку. Доля = заполнено ÷ ${unitOf}.`} />
                <Tile label="Не заполнено" value={totals.pending} warn={totals.pending > 0}
                      sub={totals.pending ? `${fmtShare(totals.pending, totals.calls)} от ${unitOf}` : ''}
                      hint={chats
                          ? 'Обращение было, а карточка не сохранена. В разрезах по причинам и городам таких карточек нет.'
                          : 'Звонок состоялся, а карточка не сохранена. В разрезах по причинам и городам таких карточек нет.'} />
                <Tile label="Разных людей" value={totals.people}
                      hint={`По аккаунту, а где его нет — по номеру. Один человек с пятью ${chats ? 'обращениями' : 'звонками'} — один.`} />
                <Tile label="Время на карточку" value={fmtSeconds(totals.avg_wrapup_sec)}
                      hint="Среднее от конца звонка до сохранения карточки. Карточки, сохранённые ещё во время разговора, в среднее не входят." />
                <Tile label="Позже срока" value={totals.late}
                      sub={totals.late ? `${fmtShare(totals.late, done)} от заполненных` : ''}
                      hint="Карточка сохранена после того, как вышло время постобработки. Доля = позже срока ÷ заполнено." />
            </div>
            {Array.isArray(data.audiences) && <AudienceTiles audiences={data.audiences} done={done} />}

            <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
                <section className="space-y-1.5">
                    <div className={iosGroupLabel}>Причины обращений</div>
                    <div className={`${iosCard} overflow-hidden`}>
                        <TableHead first="Причина и подтемы"
                                   shareHint={`${shareHint} Карточка с двумя причинами входит в строки обеих, поэтому доли в сумме бывают больше 100 %. Число у причины с подтемами — карточки с любой её подтемой, без двойного счёта.`} />
                        {!data.categories.length && <p className="px-4 py-4 text-[13px] text-slate-500">Заполненных карточек за период нет.</p>}
                        {/* У водителей, клиентов и третьих лиц свои причины — каждая ветка под своим заголовком.
                            Внутри — дерево: причина раскрывается нажатием, уровень за уровнем. */}
                        {reportReasonGroups(data.categories).map((group) => (
                            <div key={group.audience} className="border-b border-slate-100 last:border-b-0">
                                <div className="border-b border-slate-100 bg-slate-50/70 px-4 py-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                                    {group.label}
                                </div>
                                {group.categories.map((category) => (
                                    <div key={category.id} className="border-b border-slate-100 last:border-b-0">
                                        {reportReasonRows([category], (id) => open.has(id)).map((row) => (
                                            <BarRow key={row.key} tree title={row.title} count={row.count} whole={done} depth={row.depth}
                                                    bold={row.depth === 0} muted={row.muted} open={row.open}
                                                    onToggle={row.hasChildren ? () => toggle(row.id) : null} />
                                        ))}
                                    </div>
                                ))}
                            </div>
                        ))}
                    </div>
                </section>

                <section className="space-y-1.5">
                    <div className={iosGroupLabel}>Города</div>
                    <div className={`${iosCard} overflow-hidden`}>
                        <TableHead first="Город аккаунта" shareHint={`${shareHint} У карточки один город, сумма строк равна числу заполненных.`} />
                        {!data.cities.length && !noAccount && <p className="px-4 py-4 text-[13px] text-slate-500">Заполненных карточек за период нет.</p>}
                        {data.cities.map((city) => (
                            <div key={city.city || 'none'} className="border-b border-slate-100 last:border-b-0">
                                <BarRow title={city.city || CITY_UNKNOWN} count={city.count} whole={done} />
                            </div>
                        ))}
                        {/* Обращения без аккаунта — своей строкой: города у них быть не может. */}
                        {noAccount > 0 && (
                            <div className="border-b border-slate-100 last:border-b-0">
                                <BarRow title={NO_ACCOUNT} count={noAccount} whole={done} />
                            </div>
                        )}
                    </div>
                </section>
            </div>

            <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
                <section className="space-y-1.5">
                    <div className={iosGroupLabel}>Операторы</div>
                    <div className={`${iosCard} overflow-x-auto`}>
                        <table className="w-full min-w-[520px] text-[13px]">
                            <thead>
                                <tr className="border-b border-slate-100 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                                    <th className="px-4 py-2 text-left font-semibold">Оператор</th>
                                    <th className="px-2 py-2 text-right font-semibold">{chats ? 'Обращений' : 'Звонков'}</th>
                                    <th className="px-2 py-2 text-right font-semibold">Заполнено</th>
                                    <th className="px-2 py-2 text-right font-semibold">Не заполнено</th>
                                    <th className="px-2 py-2 text-right font-semibold">Позже срока</th>
                                    <th className="px-4 py-2 text-right font-semibold">На карточку</th>
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-100">
                                {data.operators.map((operator) => (
                                    <tr key={operator.id}>
                                        <td className="px-4 py-2 text-slate-900">{operator.name}</td>
                                        <td className="px-2 py-2 text-right tabular-nums text-slate-700">{operator.calls}</td>
                                        <td className="px-2 py-2 text-right tabular-nums text-slate-700">
                                            {operator.done} <span className="text-slate-400">· {fmtShare(operator.done, operator.calls)}</span>
                                        </td>
                                        <td className={`px-2 py-2 text-right tabular-nums ${operator.pending ? 'font-medium text-rose-600' : 'text-slate-400'}`}>{operator.pending}</td>
                                        <td className="px-2 py-2 text-right tabular-nums text-slate-700">{operator.late}</td>
                                        <td className="px-4 py-2 text-right tabular-nums text-slate-700">{fmtSeconds(operator.avg_wrapup_sec)}</td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                </section>

                <section className="space-y-1.5">
                    <div className={iosGroupLabel}>По дням</div>
                    <div className={`${iosCard} max-h-[340px] overflow-y-auto`}>
                        <table className="w-full text-[13px]">
                            <thead className="sticky top-0 bg-white">
                                <tr className="border-b border-slate-100 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                                    <th className="px-4 py-2 text-left font-semibold">Дата</th>
                                    <th className="px-2 py-2 text-right font-semibold">{chats ? 'Обращений' : 'Звонков'}</th>
                                    <th className="px-4 py-2 text-right font-semibold">Заполнено</th>
                                </tr>
                            </thead>
                            <tbody className="divide-y divide-slate-100">
                                {data.days.map((day) => (
                                    <tr key={day.date}>
                                        <td className="px-4 py-2 tabular-nums text-slate-900">{day.date.split('-').reverse().join('.')}</td>
                                        <td className="px-2 py-2 text-right tabular-nums text-slate-700">{day.calls}</td>
                                        <td className="px-4 py-2 text-right tabular-nums text-slate-700">
                                            {day.done} <span className="text-slate-400">· {fmtShare(day.done, day.calls)}</span>
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                </section>
            </div>

            <p className="px-1 text-[12px] text-slate-500">
                Запросов в другие отделы за период: {data.requests.total}
                {data.requests.total ? `, без решения — ${data.requests.active}` : ''}
                {data.requests.avg_first_reply_sec !== null ? `; первый ответ отдела в среднем через ${fmtSeconds(data.requests.avg_first_reply_sec)}` : ''}.
            </p>
        </div>
    );
}

/* Отчёты вкладки в порядке переключателя; кому какие открыты — boot.report_views с сервера. */
const REPORT_VIEWS = [
    { value: 'cards', label: 'Обращения' },
    { value: 'cities', label: 'Тематика по городам' },
    { value: 'registry', label: 'Реестр запросов' },
    { value: 'corrections', label: 'Ошибки в категориях' },
];
const VIEW_STORAGE_KEY = 'client_cards:report_view';
// Сервер до 18.12.2026 списка не присылал: отчёт был только у руководителя — прежние три.
const LEGACY_VIEWS = ['cards', 'cities', 'corrections'];

const readStoredView = () => {
    try {
        return window.localStorage.getItem(VIEW_STORAGE_KEY) || '';
    } catch {
        return '';
    }
};

export default function ReportTab({ api, departmentId, toast, directions = false, channels = false, views = LEGACY_VIEWS,
    onOpenRequest = null }) {
    const options = useMemo(() => REPORT_VIEWS.filter((item) => views.includes(item.value)), [views]);
    const [view, setView] = useState(readStoredView);
    const active = options.some((item) => item.value === view) ? view : options[0]?.value;
    const [range, setRange] = useState(() => periodPreset('month', almatyToday()));
    // Входящие и исходящие звонки (18.12.2026) — фильтром на все отчёты и выгрузки; '' — все.
    const [direction, setDirection] = useState('');
    // Линия и чаты (18.12.2026: «так же чаты/линия отдельно») — тоже на все отчёты и выгрузки; '' — оба.
    const [channel, setChannel] = useState('');
    const [exporting, setExporting] = useState(false);
    // Звонков в отчёте «Обращения»: без них выгружать нечего (null — ещё не посчитан).
    const [cardsCalls, setCardsCalls] = useState(null);

    const params = useMemo(() => ({ department_id: departmentId, from: range.from, to: range.to,
        direction: direction || undefined, channel: channel || undefined }), [departmentId, range, direction, channel]);
    // У переписки направления нет — она входящая: с «Чатами» фильтр «Входящие / Исходящие» убирается.
    const chooseChannel = (value) => {
        setChannel(value);
        if (value === 'chat') setDirection('');
    };

    const chooseView = (value) => {
        setView(value);
        try {
            window.localStorage.setItem(VIEW_STORAGE_KEY, value);
        } catch {
            // Приватное окно: выбор просто не запомнится.
        }
    };

    const EXPORTS = {
        cards: [api.reportExport, `Карточка клиента ${range.from}–${range.to}.xlsx`],
        cities: [api.reportCitiesExport, 'Тематика по городам.xlsx'],
        registry: [api.reportRequestsExport, 'Реестр запросов.xlsx'],
        corrections: [api.reportCorrectionsExport, 'Ошибки в категориях.xlsx'],
    };
    const exportXlsx = async () => {
        if (exporting || !EXPORTS[active]) return;
        const [request, fallback] = EXPORTS[active];
        setExporting(true);
        try {
            saveBlobResponse(await request(params), fallback);
        } catch (error) {
            toast(errorText(error, 'Выгрузка не собралась'), 'error');
        } finally {
            setExporting(false);
        }
    };

    if (!options.length) return null;
    return (
        <div className="space-y-4">
            {/* Шапка отчёта — двумя рядами от края до края (владелец, 18.12.2026: «нужно сделать красиво и
                аккуратно»): какой отчёт — во всю ширину; под ним период и «Какие звонки» слева, выгрузка справа.
                Один отчёт (у главы ООЗ — реестр) — без переключателя. */}
            <div className="space-y-2">
                {options.length > 1 && (
                    <IosSegmented value={active} options={options} onChange={chooseView} ariaLabel="Какой отчёт" stretch slide />
                )}
                <div className="flex flex-wrap items-center gap-2">
                    <IosDateRangePicker from={range.from} to={range.to} max={almatyToday()} presets={periodPresets()}
                                        onChange={({ from, to }) => { if (from && to) setRange({ from, to }); }} />
                    {channels && (
                        <IosSegmented value={channel} options={CHANNEL_FILTERS} onChange={chooseChannel} ariaLabel="Линия или чаты"
                                      className="h-9" />
                    )}
                    {directions && channel !== 'chat' && (
                        <IosSegmented value={direction} options={DIRECTION_FILTERS} onChange={setDirection} ariaLabel="Какие звонки"
                                      className="h-9" />
                    )}
                    <button type="button" onClick={exportXlsx} disabled={exporting || (active === 'cards' && !cardsCalls)}
                            className={`${iosBtnSecondary} sm:ml-auto`}>
                        {exporting ? <Loader2 size={14} className="animate-spin" /> : <Download size={14} />} Выгрузить в Excel
                    </button>
                </div>
            </div>

            {active === 'cards' && <CardsReport api={api} params={params} toast={toast} onTotals={setCardsCalls} />}
            {active === 'cities' && <CitiesReport api={api} params={params} toast={toast} />}
            {active === 'registry' && <RegistryReport api={api} params={params} toast={toast} onOpenRequest={onOpenRequest} />}
            {active === 'corrections' && <CorrectionsReport api={api} params={params} toast={toast} onOpenRequest={onOpenRequest} />}
        </div>
    );
}
