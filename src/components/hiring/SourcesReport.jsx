import React, { useEffect, useMemo, useState } from 'react';
import { ChevronLeft, ChevronRight, Download } from 'lucide-react';
import CustomSelect from '../ui/CustomSelect';
import IosDatePicker from '../ui/DatePicker';
import { IosHint, IosSegmented, iosBtnGhost, iosCard } from '../ui/ios';
import ReportCardsModal from './ReportCardsModal';
import { errorOf, percent, sourceTone, todayIso } from './hiringMeta';
import { DATE_TRIGGER, Empty, Loading, TOOLBAR_BTN } from './hiringUi';
import {
    DEFAULT_MODE, PERIOD_MODES, REASON_GROUP_ALL, barWidth, candidatesText, canGoNext, cellKey, clampRange, periodLabel,
    periodRange, reasonKey, reportColumns, rowHint, shiftAnchor, sourcesQuery,
} from './sourcesReportMeta';

/*
 * «Отчёты → Источники» (просьба HR 10.12.2026: «отслеживать эффективность каждого источника и видеть подробную статистику
 * по этапам воронки подбора»). Один лист в языке отчёта за день: шапка с периодом, таблица «этапы × источники» — у каждой
 * цифры процент от этапа выше и тонкая полоска доли от взятых в работу (так видно, на каком этапе источник теряет
 * людей), ниже — причины отказов и отсева теми же столбцами. Период — день, неделя, месяц или свои даты; отбор
 * источников; выгрузка в Excel тем же видом. Цифра раскрывается списком кандидатов. Цвет — только точка источника в шапке
 * столбца (тот же, что на карточках) и полоски: синие у этапов, розовые у потерь.
 *
 * Кандидаты отчёта — впервые взятые в работу в дни периода; что с ними стало — на сегодня (сервер: hiring/source_report.py).
 */

/* Файл приходит ответом API — ссылка на объект в этом же окне, как у выгрузок дашборда и отчёта за день. */
const saveBlob = (blob, name) => {
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = name;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
};

const NAV_BTN = 'grid h-9 w-9 place-items-center text-slate-500 hover:bg-slate-50 disabled:opacity-40';
const CURRENT_LABELS = { day: 'Сегодня', week: 'Эта неделя', month: 'Этот месяц' };

/* «‹ 7 — 13 декабря ›»: день, неделя или месяц стрелками; день — ещё и календарём. Вперёд — не дальше сегодня. */
const PeriodNav = ({ mode, anchor, today, onChange }) => (
    <div className="inline-flex h-9 items-center rounded-xl bg-white ring-1 ring-slate-200/70">
        <button type="button" aria-label="Раньше" onClick={() => onChange(shiftAnchor(mode, anchor, -1))} className={`${NAV_BTN} rounded-l-xl`}>
            <ChevronLeft size={16} />
        </button>
        {mode === 'day' ? (
            <IosDatePicker value={anchor} max={today} ariaLabel="День отчёта"
                           onChange={(next) => { if (next) onChange(next > today ? today : next); }}
                           triggerClassName="flex h-9 items-center gap-1.5 px-2 text-[13px] font-medium tabular-nums text-slate-800 transition hover:bg-slate-50 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/60" />
        ) : (
            <span className="min-w-[150px] px-1 text-center text-[13px] font-medium tabular-nums text-slate-800">{periodLabel(mode, anchor, today)}</span>
        )}
        <button type="button" aria-label="Позже" disabled={!canGoNext(mode, anchor, today)} onClick={() => onChange(shiftAnchor(mode, anchor, 1))}
                className={`${NAV_BTN} rounded-r-xl`}>
            <ChevronRight size={16} />
        </button>
    </div>
);

/* Число листа: ноль — бледный, ненулевое — кнопкой со списком кандидатов (подчёркивание по наведению, без синего: лист
   уходит скриншотом). */
const Num = ({ value, onOpen, strong = false }) => {
    const text = value || 0;
    if (!value || !onOpen) return <span className={`px-1 ${value ? 'text-slate-900' : 'text-slate-300'} ${strong ? 'font-semibold' : ''}`}>{text}</span>;
    return (
        <button type="button" onClick={onOpen}
                className={`rounded-md px-1 tabular-nums text-slate-900 underline-offset-2 transition hover:bg-slate-50 hover:underline ${strong ? 'font-semibold' : ''}`}>
            {text}
        </button>
    );
};

const Section = ({ title, aside, children }) => (
    <div className="border-t border-slate-100">
        <div className="flex items-center justify-between gap-2 px-4 pb-1.5 pt-3 sm:px-5">
            <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">{title}</div>
            {aside}
        </div>
        {children}
    </div>
);

const TH = 'px-3 py-2 text-right font-medium';
const HEAD_ROW = 'border-y border-slate-100 bg-slate-50 text-[12px] text-slate-500';
// Прокрутка вбок — на любой ширине: источников бывает много. Подсказка «i» сама раскрывается вверх или вниз по краю
// этой области (IosHint меряет ближайшего прокручиваемого предка), так что не обрезается.
const SCROLL = 'overflow-x-auto pb-1';
// Первый столбец держится при прокрутке вбок — на узком экране подпись строки не уезжает.
const STICKY = 'sticky left-0 z-[1]';
// Ширина столбца источника — одна у обеих таблиц (раскладка fixed): подписи строк берут остаток ширины, числа причин
// стоят ровно под числами воронки. Узкий экран — таблица листается вбок, подпись строки держится слева.
const COL_WIDTH = 124;
const LABEL_MIN = 220;
const RATE = 'w-[48px] shrink-0 text-right text-[11.5px] tabular-nums text-slate-400';
const Columns = ({ columns }) => (
    <colgroup>
        <col />
        {columns.map((column) => <col key={column.key} style={{ width: COL_WIDTH }} />)}
    </colgroup>
);

const ColumnHead = ({ column, last }) => (
    <th className={`${TH} ${column.total ? 'font-semibold text-slate-700' : ''} ${last ? 'pr-4 sm:pr-5' : ''}`}>
        {/* Точка — в строке текста: длинное имя переносится на вторую строку, а точка остаётся у первого слова. */}
        <span className="line-clamp-2 break-words text-right" title={column.label}>
            {!column.total && <span aria-hidden="true" className={`mr-1.5 inline-block h-2 w-2 rounded-full align-[1px] ${sourceTone(column.color).dot}`} />}
            {column.label}
        </span>
    </th>
);

/* Клетка этапа: число, справа процент от этапа выше; под ними полоска — доля взятых в работу этого источника. */
const StageCell = ({ row, column, onOpen }) => {
    const count = column.counts?.[row.code] || 0;
    const rate = column.conversions?.[row.code];
    const bar = !row.part && row.code !== 'taken';
    return (
        <div className="flex flex-col items-end gap-1">
            <span className="inline-flex items-baseline justify-end">
                <Num value={count} strong={column.total || row.code === 'taken'} onOpen={onOpen} />
                <span className={RATE}>{rate === null || rate === undefined ? '' : percent(rate)}</span>
            </span>
            {bar && (
                <span aria-hidden="true" className={`block h-1 w-full overflow-hidden rounded-full ${row.loss ? 'bg-rose-50' : 'bg-blue-50'}`}>
                    <span className={`block h-full rounded-full ${row.loss ? 'bg-rose-500' : 'bg-blue-500'}`}
                          style={{ width: `${barWidth(count, column.counts?.taken)}%` }} />
                </span>
            )}
        </div>
    );
};

const FunnelTable = ({ data, columns, onCell }) => (
    <div className={SCROLL}>
        <table className="w-full table-fixed text-[13px]" style={{ minWidth: LABEL_MIN + columns.length * COL_WIDTH }}>
            <Columns columns={columns} />
            <thead>
                <tr className={HEAD_ROW}>
                    <th className={`${STICKY} bg-slate-50 py-2 pl-4 pr-3 text-left font-medium sm:pl-5`}>Этап</th>
                    {columns.map((column, index) => <ColumnHead key={column.key} column={column} last={index === columns.length - 1} />)}
                </tr>
            </thead>
            <tbody>
                {data.rows.map((row) => (
                    <tr key={row.code} className={row.code === 'refused' ? 'border-t border-slate-200/80' : ''}>
                        <td className={`${STICKY} bg-white py-1.5 pr-3 ${row.part ? 'pl-9 text-slate-500 sm:pl-10' : 'pl-4 text-slate-900 sm:pl-5'} ${row.code === 'taken' ? 'font-semibold' : ''}`}>
                            <span className="inline-flex items-center gap-1">
                                {row.label}
                                <IosHint text={rowHint(row)} label="Как считается" />
                            </span>
                        </td>
                        {columns.map((column, index) => (
                            <td key={column.key} className={`px-3 py-1.5 ${index === columns.length - 1 ? 'pr-4 sm:pr-5' : ''}`}>
                                <StageCell row={row} column={column}
                                           onOpen={() => onCell(cellKey(column, row.code), `${row.part ? `Собеседование ${row.label}` : row.label} · ${column.label}`)} />
                            </td>
                        ))}
                    </tr>
                ))}
            </tbody>
        </table>
    </div>
);

/* Причины отказов и отсева: группа (наш отказ, отказ кандидата, отсев сам / мы) и её причины теми же столбцами. */
const ReasonsTable = ({ data, columns, onCell }) => (
    <div className={SCROLL}>
        <table className="w-full table-fixed text-[13px]" style={{ minWidth: LABEL_MIN + columns.length * COL_WIDTH }}>
            <Columns columns={columns} />
            <thead>
                <tr className={HEAD_ROW}>
                    <th className={`${STICKY} bg-slate-50 py-2 pl-4 pr-3 text-left font-medium sm:pl-5`}>Причина</th>
                    {columns.map((column, index) => <ColumnHead key={column.key} column={column} last={index === columns.length - 1} />)}
                </tr>
            </thead>
            <tbody>
                {data.reasons.map((group) => (
                    <React.Fragment key={group.kind}>
                        <tr className="border-t border-slate-100">
                            <td className={`${STICKY} bg-white py-1.5 pl-4 pr-3 font-semibold text-slate-900 sm:pl-5`}>{group.label}</td>
                            {columns.map((column, index) => (
                                <td key={column.key} className={`px-3 py-1.5 text-right tabular-nums ${index === columns.length - 1 ? 'pr-4 sm:pr-5' : ''}`}>
                                    <span className="inline-flex items-baseline justify-end">
                                        <Num value={group.counts?.[column.key]} strong
                                             onOpen={() => onCell(reasonKey(column, group.kind, REASON_GROUP_ALL), `${group.label} · ${column.label}`)} />
                                        <span aria-hidden="true" className={RATE} />
                                    </span>
                                </td>
                            ))}
                        </tr>
                        {group.rows.map((row) => (
                            <tr key={`${group.kind}-${row.reason}`}>
                                <td className={`${STICKY} bg-white py-1.5 pl-9 pr-3 text-slate-600 sm:pl-10`}>{row.reason}</td>
                                {columns.map((column, index) => (
                                    <td key={column.key} className={`px-3 py-1.5 text-right tabular-nums ${index === columns.length - 1 ? 'pr-4 sm:pr-5' : ''}`}>
                                        <span className="inline-flex items-baseline justify-end">
                                            <Num value={row.counts?.[column.key]}
                                                 onOpen={() => onCell(reasonKey(column, group.kind, row.reason), `${row.reason} · ${column.label}`)} />
                                            <span aria-hidden="true" className={RATE} />
                                        </span>
                                    </td>
                                ))}
                            </tr>
                        ))}
                    </React.Fragment>
                ))}
            </tbody>
        </table>
    </div>
);

const SourcesReport = ({ api, toast, boot, onOpenCard, version, switcher }) => {
    const today = todayIso();
    const [mode, setMode] = useState(DEFAULT_MODE);
    const [anchor, setAnchor] = useState(today);
    // Свои даты («Период»): по умолчанию — с 1-го числа по сегодня.
    const [custom, setCustom] = useState(() => ({ from: periodRange('month', today).from, to: today }));
    const [sources, setSources] = useState([]);
    const [data, setData] = useState(null);
    const [loading, setLoading] = useState(false);
    const [request, setRequest] = useState(null);

    const range = useMemo(() => clampRange(mode === 'period' ? custom : periodRange(mode, anchor), today), [mode, custom, anchor, today]);
    const query = useMemo(() => sourcesQuery(range, sources), [range, sources]);
    useEffect(() => {
        let alive = true;
        setLoading(true);
        api.get('/reports/sources', query)
            .then(({ data: payload }) => { if (alive) setData(payload); })
            .catch((error) => { if (alive) toast(errorOf(error, 'Отчёт не загрузился'), 'error'); })
            .finally(() => { if (alive) setLoading(false); });
        return () => { alive = false; };
    }, [api, query, toast, version]);

    const download = async () => {
        try {
            const response = await api.blob('/reports/sources/export', query);
            const header = response.headers?.['content-disposition'] || '';
            const match = /filename\*=UTF-8''([^;]+)/.exec(header);
            saveBlob(response.data, match ? decodeURIComponent(match[1]) : `Воронка найма — источники ${range.from}.xlsx`);
        } catch (error) {
            toast(errorOf(error, 'Выгрузка не удалась'), 'error');
        }
    };

    const sourceOptions = (boot.dictionaries?.sources || []).map((source) => ({ value: String(source.id), label: source.name }));
    const columns = reportColumns(data);
    const taken = data?.total?.counts?.taken || 0;
    const away = mode !== 'period' && periodRange(mode, anchor).from !== periodRange(mode, today).from;
    const onCell = (key, label) => setRequest({ key, label });

    return (
        <div className="max-w-[1280px] space-y-3">
            <div className="flex flex-wrap items-center gap-2">
                {switcher}
                <IosSegmented size="xs" value={mode} onChange={setMode} options={PERIOD_MODES} ariaLabel="Период отчёта" />
                {mode === 'period' ? (
                    <>
                        <div className="w-36">
                            <IosDatePicker value={custom.from} max={today} placeholder="с" triggerClassName={DATE_TRIGGER} ariaLabel="Период с"
                                           onChange={(next) => { if (next) setCustom((prev) => ({ ...prev, from: next })); }} />
                        </div>
                        <div className="w-36">
                            <IosDatePicker value={custom.to} max={today} placeholder="по" triggerClassName={DATE_TRIGGER} ariaLabel="Период по"
                                           onChange={(next) => { if (next) setCustom((prev) => ({ ...prev, to: next })); }} />
                        </div>
                    </>
                ) : (
                    <>
                        <PeriodNav mode={mode} anchor={anchor} today={today} onChange={setAnchor} />
                        {away && <button type="button" className={iosBtnGhost} onClick={() => setAnchor(today)}>{CURRENT_LABELS[mode]}</button>}
                    </>
                )}
                <CustomSelect variant="ios" multiple value={sources} onChange={setSources} className="w-52" ariaLabel="Источники"
                              placeholder="Все источники" options={sourceOptions} bulkActions searchable
                              renderValue={(values) => (values.length ? `Источники: ${values.length}` : 'Все источники')} />
                <button type="button" className={`${TOOLBAR_BTN} ml-auto`} onClick={download}><Download size={14} /> Excel</button>
            </div>
            {!data ? <Loading text="Считаем…" /> : (
                <section className={`${iosCard} transition-opacity ${loading ? 'opacity-60' : ''}`} aria-busy={loading}>
                    <header className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-0.5 px-4 pb-2.5 pt-3.5 sm:px-5">
                        <h2 className="text-[17px] font-semibold tracking-tight text-slate-900">Кандидаты по источникам</h2>
                        <span className="inline-flex items-center gap-1 text-[13px] tabular-nums text-slate-500">
                            взяты в работу {data.title} · {candidatesText(taken)}
                            <IosHint align="right" label="Кто в отчёте"
                                     text="Кандидаты, впервые взятые в работу в эти дни. Что с ними стало — на сегодня: этап засчитан, если кандидат хоть раз на нём был. За последние дни часть кандидатов ещё в пути. Как считается каждая строка и от чего процент — под «i» у строки; любая цифра открывает список кандидатов." />
                        </span>
                    </header>
                    {columns.length === 0 ? (
                        <div className="border-t border-slate-100"><Empty>В эти дни кандидатов в работу не брали</Empty></div>
                    ) : (
                        <>
                            <Section title="Воронка по этапам">
                                <FunnelTable data={data} columns={columns} onCell={onCell} />
                            </Section>
                            {data.reasons?.length > 0 && (
                                <Section title="Причины отказов и отсева">
                                    <ReasonsTable data={data} columns={columns} onCell={onCell} />
                                </Section>
                            )}
                        </>
                    )}
                </section>
            )}
            <ReportCardsModal api={api} toast={toast} request={request} onClose={() => setRequest(null)} onOpenCard={onOpenCard}
                              path="/reports/sources/cards" params={query} />
        </div>
    );
};

export default SourcesReport;
