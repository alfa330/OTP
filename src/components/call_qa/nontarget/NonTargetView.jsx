import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { AlertTriangle, CheckCircle2, Download, Loader2, Play, RotateCcw, Settings2 } from 'lucide-react';
import { iosBtnGhost, iosCard, IosSegmented } from '../../ui/ios';
import { DateLeaf, DAY_ROW_CLASS, MonthSection, RowChevron } from '../dayKit';
import { dayNeighbours, dayTitle, monthGroups, plural } from '../queueDayRules';
import { syncNtLink } from '../evalLink';
import NtDayScreen from './NtDayScreen';
import NtLeadCard from './NtLeadCard';
import NtSettings from './NtSettings';
import NtWeek from './NtWeek';
import { ErrorCard, SegmentBar, Spinner } from './ntParts';
import { addDays, fmtDateTime, isoDay, redCount, weekOf } from './ntRules';

/* Вкладка «Маркетинг» раздела «ИИ-оценка»: ежедневный разбор нецелевых заявок Syntony
 * (IC-365, БФТ Сейтақын Т.). Каждое утро сервер сам разбирает заявки, закрытые вчера как
 * нецелевые: звонки с расшифровкой, переписку, чек-лист SLA и вердикт — и шлёт сводку и
 * срочные по «вернуть в работу» в Telegram. Здесь — то же глазами человека:
 *
 *   Дни       дни по месяцам, как «Очередь ревью»: сколько нецелевых и из чего состоит день;
 *   День      плитки вердиктов (они же фильтр), разбивки и список заявок;
 *   Заявка    лента общения, вердикт, чек-лист с цитатами, разметка РОП, реакция ОП;
 *   Неделя    динамика, менеджеры, каналы и кампании, эффект возврата.
 *
 * Отдел здесь не выбирается: заявки Syntony — отдела продаж, и вкладка одна на всех, кому
 * сервер её открыл (/departments → nontarget).
 */

const DAY_COLUMNS = 'sm:grid sm:grid-cols-[minmax(0,1fr)_9rem_4.5rem_1rem] sm:items-center sm:gap-4';

function DayRow({ day, onOpen }) {
    const info = dayTitle(day.day);
    const red = redCount(day.verdicts);
    const pending = Math.max(0, day.total - day.done - (day.failed || 0));
    const label = `${info.title}: ${day.total} ${plural(day.total, 'нецелевая', 'нецелевые', 'нецелевых')}`
        + (red ? `, вернуть в работу ${red}` : '');
    return (
        <button type="button" onClick={() => onOpen(day.day)} data-nt-day={day.day} aria-label={label}
                className={`${DAY_ROW_CLASS} ${DAY_COLUMNS}`}>
            <div className="flex min-w-0 flex-1 items-center gap-3.5">
                <DateLeaf day={day} info={info} />
                <div className="min-w-0 grow basis-0">
                    <div className="flex items-baseline gap-1.5">
                        <span className="text-[16px] font-semibold tabular-nums text-slate-900">{day.total}</span>
                        <span className="text-[13.5px] text-slate-700">{plural(day.total, 'нецелевая', 'нецелевые', 'нецелевых')}</span>
                    </div>
                    <div className="mt-0.5 truncate text-[12.5px] text-slate-500">
                        {red > 0 && <span className="font-medium text-rose-600">{red} вернуть в работу</span>}
                        {red > 0 && (pending > 0 || day.failed > 0) && ' · '}
                        {pending > 0 && <span>разбирается {pending}</span>}
                        {day.failed > 0 && <span className="text-amber-600">{pending ? ' · ' : ''}не разобрано {day.failed}</span>}
                        {!red && !pending && !day.failed && day.done > 0 && <span>все разобраны</span>}
                    </div>
                    <SegmentBar verdicts={day.verdicts} total={day.total} className="mt-2 sm:hidden" height="h-1.5" />
                </div>
            </div>
            <SegmentBar verdicts={day.verdicts} total={day.total} className="hidden sm:flex" />
            <span className="hidden text-right text-[12px] sm:block">
                {day.sent_at ? <CheckCircle2 size={15} className="ml-auto text-emerald-500" aria-label="Сводка отправлена" />
                    : <span className="text-slate-300">—</span>}
            </span>
            <RowChevron />
        </button>
    );
}

export default function NonTargetView({ apiBaseUrl, withAccessTokenHeader, showToast, user, initial, onCardChange }) {
    const headers = useCallback(() => (withAccessTokenHeader ? withAccessTokenHeader() : {}), [withAccessTokenHeader]);
    const [mode, setMode] = useState('days');               // days | week
    const [days, setDays] = useState(null);
    const [meta, setMeta] = useState({});
    const [daysError, setDaysError] = useState(null);
    const [openDay, setOpenDay] = useState(initial?.day || null);
    const [dayData, setDayData] = useState({});
    const [lead, setLead] = useState(initial?.lead || null);
    const [week, setWeek] = useState(() => weekOf(addDays(isoDay(new Date()), -1)));
    const [weekData, setWeekData] = useState({});
    const [settingsOpen, setSettingsOpen] = useState(false);
    const [sending, setSending] = useState(false);
    const [running, setRunning] = useState(false);
    const dayRequest = useRef({});
    const returnTo = useRef(null);

    const loadDays = useCallback(() => {
        setDaysError(null);
        axios.get(`${apiBaseUrl}/api/ai-qa/nontarget/days`, { headers: headers() })
            .then((r) => {
                setDays(r.data?.items || []);
                setMeta({ rights: r.data?.rights || {}, chatReady: r.data?.chat_ready, enabled: r.data?.enabled,
                          lastRun: r.data?.last_run || null });
            })
            .catch((e) => { setDays([]); setDaysError(e?.response?.data?.error || 'Не удалось загрузить дни'); });
    }, [apiBaseUrl, headers]);

    const loadDay = useCallback((day) => {
        if (!day) return;
        const id = (dayRequest.current[day] || 0) + 1;
        dayRequest.current[day] = id;
        setDayData((map) => ({ ...map, [day]: { ...(map[day] || {}), loading: true, error: null } }));
        axios.get(`${apiBaseUrl}/api/ai-qa/nontarget/day`, { params: { day }, headers: headers() })
            .then((r) => {
                if (dayRequest.current[day] !== id) return;
                setDayData((map) => ({ ...map, [day]: { data: r.data, loading: false, error: null } }));
            })
            .catch((e) => {
                if (dayRequest.current[day] !== id) return;
                setDayData((map) => ({ ...map, [day]: { ...(map[day] || {}), loading: false,
                    error: e?.response?.data?.error || 'Не удалось загрузить день' } }));
            });
    }, [apiBaseUrl, headers]);

    const weekKey = `${week.from}_${week.to}`;
    const loadWeek = useCallback(() => {
        setWeekData((map) => ({ ...map, [weekKey]: { ...(map[weekKey] || {}), loading: true, error: null } }));
        axios.get(`${apiBaseUrl}/api/ai-qa/nontarget/period`, { params: { from: week.from, to: week.to }, headers: headers() })
            .then((r) => setWeekData((map) => ({ ...map, [weekKey]: { data: r.data, loading: false } })))
            .catch((e) => setWeekData((map) => ({ ...map, [weekKey]: { loading: false,
                error: e?.response?.data?.error || 'Не удалось посчитать неделю' } })));
    }, [apiBaseUrl, headers, week, weekKey]);

    useEffect(() => { loadDays(); }, [loadDays]);
    useEffect(() => { if (openDay) loadDay(openDay); }, [openDay, loadDay]);
    useEffect(() => { if (mode === 'week' && !weekData[weekKey]) loadWeek(); }, [mode, weekKey, weekData, loadWeek]);

    // Открытый разбор и день — в адресе: ссылку можно отправить, перезагрузка вернёт туда же.
    useEffect(() => { syncNtLink({ lead, day: mode === 'days' ? openDay : null }); }, [lead, openDay, mode]);
    useEffect(() => () => syncNtLink({}), []);
    useEffect(() => { onCardChange?.(Boolean(lead)); }, [lead, onCardChange]);
    useEffect(() => () => onCardChange?.(false), [onCardChange]);

    const openLead = (leadId) => {
        returnTo.current = { key: leadId, scroll: document.querySelector('.main-content')?.scrollTop ?? null };
        setLead(leadId);
    };
    const closeLead = () => {
        setLead(null);
        if (openDay) loadDay(openDay);
        const back = returnTo.current;
        returnTo.current = null;
        window.setTimeout(() => {
            const row = back?.key && document.querySelector(`[data-nt-row="${window.CSS?.escape ? window.CSS.escape(back.key) : back.key}"]`);
            if (row) { row.scrollIntoView({ block: 'center' }); row.focus({ preventScroll: true }); }
        }, 0);
    };
    const openDayScreen = (day) => { setMode('days'); setOpenDay(day); };
    const closeDay = () => {
        const day = openDay;
        setOpenDay(null);
        loadDays();
        window.setTimeout(() => document.querySelector(`[data-nt-day="${day}"]`)?.focus(), 0);
    };

    const sendSummary = (day) => {
        setSending(true);
        axios.post(`${apiBaseUrl}/api/ai-qa/nontarget/send-summary`, { day }, { headers: headers() })
            .then((r) => {
                showToast?.(`Сводка отправлена${r.data?.urgent_sent ? `, срочных — ${r.data.urgent_sent}` : ''}`, 'success');
                loadDay(day);
            })
            .catch((e) => showToast?.(e?.response?.data?.error || 'Сводка не ушла', 'error'))
            .finally(() => setSending(false));
    };

    const runYesterday = () => {
        const day = addDays(isoDay(new Date()), -1);
        setRunning(true);
        axios.post(`${apiBaseUrl}/api/ai-qa/nontarget/run`, { day }, { headers: headers() })
            .then(() => {
                showToast?.('Разбор вчерашнего дня запущен — список обновится через пару минут', 'success');
                window.setTimeout(loadDays, 60000);
            })
            .catch((e) => showToast?.(e?.response?.data?.error || 'Не удалось запустить разбор', 'error'))
            .finally(() => window.setTimeout(() => setRunning(false), 4000));
    };

    /* Таблица результатов (БФТ, раздел 9) — через axios с blob: токен живёт в заголовке, и
       голая ссылка ушла бы без него (так же выгружает панель фильтров раздела). */
    const [exporting, setExporting] = useState(false);
    const exportXlsx = async () => {
        const range = mode === 'week' ? week : (openDay ? { from: openDay, to: openDay }
            : { from: addDays(isoDay(new Date()), -7), to: addDays(isoDay(new Date()), -1) });
        setExporting(true);
        try {
            const response = await axios.get(`${apiBaseUrl}/api/ai-qa/nontarget/export`, {
                params: { from: range.from, to: range.to }, headers: headers(), responseType: 'blob',
            });
            const disposition = response.headers?.['content-disposition'] || '';
            const match = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
            const name = match ? decodeURIComponent(match[1]) : `Нецелевые ${range.from} — ${range.to}.xlsx`;
            const url = URL.createObjectURL(response.data);
            const link = document.createElement('a');
            link.href = url; link.download = name;
            document.body.appendChild(link); link.click(); link.remove();
            URL.revokeObjectURL(url);
        } catch (error) {
            showToast?.('Не удалось выгрузить таблицу', 'error');
        } finally {
            setExporting(false);
        }
    };

    const groups = useMemo(() => monthGroups(days || []), [days]);
    const neighbours = useMemo(() => (openDay ? dayNeighbours(days || [], openDay) : {}), [days, openDay]);
    const rights = meta.rights || {};

    if (lead) {
        return <NtLeadCard apiBaseUrl={apiBaseUrl} headers={headers} leadId={lead} onClose={closeLead} showToast={showToast} />;
    }

    const toolbar = (
        <div className="flex flex-wrap items-center justify-between gap-2">
            <IosSegmented value={mode} onChange={(value) => { setMode(value); if (value === 'week') setOpenDay(null); }}
                          slide ariaLabel="Дни или неделя"
                          options={[{ value: 'days', label: 'Дни' }, { value: 'week', label: 'Неделя' }]} />
            <div className="flex items-center gap-1">
                {rights.manage && (
                    <button type="button" onClick={runYesterday} disabled={running} className={`${iosBtnGhost} disabled:opacity-50`}
                            title="Разобрать вчерашний день сейчас, не дожидаясь расписания">
                        {running ? <Loader2 size={14} className="animate-spin" /> : <Play size={14} />}
                        <span className="hidden sm:inline">Разобрать вчера</span>
                    </button>
                )}
                <button type="button" onClick={exportXlsx} disabled={exporting} className={`${iosBtnGhost} disabled:opacity-50`}
                        title={mode === 'week' ? 'Таблица результатов за неделю' : openDay ? 'Таблица результатов за день' : 'Таблица результатов за последние 7 дней'}>
                    {exporting ? <Loader2 size={14} className="animate-spin" /> : <Download size={14} />}
                    <span className="hidden sm:inline">Excel</span>
                </button>
                <button type="button" onClick={() => setSettingsOpen(true)} className={iosBtnGhost} title="Нормативы SLA, причины, отбивки">
                    <Settings2 size={14} /><span className="hidden sm:inline">Настройки</span>
                </button>
            </div>
        </div>
    );

    const warning = rights.manage && meta.chatReady === false ? (
        <div className="flex items-start gap-2.5 rounded-2xl bg-amber-50 px-4 py-3 text-[13px] text-amber-800 ring-1 ring-amber-100">
            <AlertTriangle size={16} className="mt-0.5 shrink-0" aria-hidden="true" />
            <span>
                Чат для отбивок не выбран — сводка и срочные никуда не уходят.{' '}
                <button type="button" onClick={() => setSettingsOpen(true)} className="font-medium underline">Выбрать чат</button>
            </span>
        </div>
    ) : null;

    let body;
    if (mode === 'week') {
        const entry = weekData[weekKey] || {};
        const today = isoDay(new Date());
        body = (
            <NtWeek range={week} data={entry.data} error={entry.error} loading={entry.loading} onRetry={loadWeek}
                    onPrev={() => setWeek(weekOf(addDays(week.from, -7)))}
                    onNext={() => setWeek(weekOf(addDays(week.from, 7)))} canNext={addDays(week.to, 1) <= today}
                    onOpenDay={openDayScreen} />
        );
    } else if (openDay) {
        const entry = dayData[openDay] || {};
        body = (
            <NtDayScreen day={openDay} data={entry.data} error={entry.error} loading={entry.loading}
                         earlier={neighbours.earlier} later={neighbours.later} onClose={closeDay}
                         onOpenDay={(day) => day && setOpenDay(day)} onOpenLead={openLead} onRetry={() => loadDay(openDay)}
                         rights={entry.data?.rights || rights} reactUntil="14:00" onSendSummary={sendSummary} sending={sending} />
        );
    } else if (days === null) {
        body = <Spinner text="Загружаю дни разбора…" />;
    } else if (daysError) {
        body = <ErrorCard text={daysError} onRetry={loadDays} />;
    } else if (!days.length) {
        body = (
            <div className={`${iosCard} flex flex-col items-center gap-2 px-6 py-14 text-center`}>
                <p className="text-[14px] font-semibold text-slate-700">Разборов пока нет</p>
                <p className="max-w-md text-[12.5px] text-slate-500">
                    Каждый день с 06:00 сервер сам разбирает заявки, закрытые вчера как нецелевые.
                    {rights.manage ? ' Можно не ждать — «Разобрать вчера».' : ''}
                </p>
            </div>
        );
    } else {
        body = (
            <div className="space-y-6">
                <div className="flex items-center justify-between gap-3 px-1 text-[12.5px] text-slate-500">
                    <span>
                        {meta.lastRun ? `Последний запуск: ${fmtDateTime(meta.lastRun.started_at)}` : 'Запусков ещё не было'}
                        {meta.enabled === false && <span className="text-amber-600"> · разбор по расписанию выключен</span>}
                    </span>
                    <button type="button" onClick={loadDays} title="Обновить" aria-label="Обновить"
                            className="grid h-8 w-8 place-items-center rounded-xl text-slate-400 transition hover:bg-slate-200/60 hover:text-slate-600">
                        <RotateCcw size={15} />
                    </button>
                </div>
                {groups.map((group) => (
                    <MonthSection key={group.key} group={group} columns={DAY_COLUMNS}
                                  aside={(() => {
                                      const total = group.days.reduce((sum, day) => sum + day.total, 0);
                                      const red = group.days.reduce((sum, day) => sum + redCount(day.verdicts), 0);
                                      return (
                                          <span className="text-[12.5px] text-slate-500">
                                              {total} {plural(total, 'нецелевая', 'нецелевые', 'нецелевых')}
                                              {red > 0 && <span className="text-rose-600"> · {red} вернуть в работу</span>}
                                          </span>
                                      );
                                  })()}
                                  head={(
                                      <>
                                          <span>День</span>
                                          <span>Вердикты</span>
                                          <span className="text-right" title="Сводка ушла в Telegram">Сводка</span>
                                          <span />
                                      </>
                                  )}
                                  renderDay={(day) => <DayRow day={day} onOpen={openDayScreen} />} />
                ))}
            </div>
        );
    }

    /* Окно настроек — вне контейнера с отступами: space-y-4 даёт своим детям margin-top, и
       затемнение окна (fixed, inset-0) съезжало на 16 px вниз — над ним белела полоса. */
    return (
        <>
            <div className="space-y-4">
                {toolbar}
                {warning}
                {body}
            </div>
            <NtSettings open={settingsOpen} onClose={() => setSettingsOpen(false)} apiBaseUrl={apiBaseUrl} headers={headers}
                        showToast={showToast} currentUser={user}
                        onSaved={(settings) => setMeta((current) => ({ ...current, chatReady: Boolean(settings?.notify?.chat_id),
                            enabled: settings?.enabled }))} />
        </>
    );
}
