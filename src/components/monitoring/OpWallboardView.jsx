import React, { Suspense, lazy, useCallback, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import FaIcon from '../common/FaIcon';
import FullscreenSheet from '../common/FullscreenSheet';
import { APPLE_FONT, IosSegmented, iosCard, iosBtnGhost } from '../ui/ios';
import { isoDate } from '../ui/DateRangePicker';
import { formatInt, wallboardStaleNotice } from './szovWallboardShared';
import { Grid, KeyTile, Section, SegmentedSwitch, StatTile } from './SzovWallboardTiles';
import { BroadcastControls, ChatExportControls, WidgetButton } from './SzovWallboardView';
import OpStatusJournalPanel from './OpStatusJournal';
import OpChatWallboardBody from './OpChatWallboard';
import { useChatStatusControl } from './chatStatusMenu';
import PhoneControlMenu from '../phone_control/PhoneControlMenu';
import usePhoneControlMenu from '../phone_control/usePhoneControlMenu';
import { OP_GROUP_ALL, opEntryTime, opGroupOptions, opGroupView, opHourRange, opSelectedGroup } from './opWallboardGroups';
import { opStatusElapsed } from './opWallboardLive';
import {
    OP_CHAT_STATUS_PATH,
    OP_LINE_BOARD,
    OP_METRIC_MAP,
    OP_WALLBOARD_VIEWS,
    formatCount,
    formatSeconds,
    opClockLabel,
    opDataGapNotice,
    opFreshnessNotice,
    opLeadSyncNotice,
    opMetricHint,
    opChatClockLabel,
    opChatFreshnessNotice,
    opStatusChip,
    OP_NOT_IN_QUEUES_HINT,
    opNotInQueues,
    readOpMetric,
    szovOktellPartNotice,
    useOpChatWallboardSnapshot,
} from './opWallboardShared';

// «Отчёт по сменам» (ТЗ #392 — линия, SALES-1 — чат) — завершённые смены за месяц, полноэкранным
// окном из шапки табло, рядом с «Отбивкой» и «Виджетом». Код отчёта грузится при первом открытии и
// заранее — при наведении на кнопку, а на телефоне — в момент касания: стене в зале он не нужен.
const loadActivityReport = () => import('./OpActivityReport');
const OpActivityReportSheet = lazy(loadActivityReport);

/*
 * «Табло ОП» — отдел продаж на FreePBX. Раскладка та же, что у табло СЗоВ и Тез: ключевые
 * плитки «сейчас» и итоги дня сверху, разрез по часам, поимённый список — чтобы глазу не
 * переучиваться при переходе между стенами. Экран рассчитан на стену: обновляется сам, цветом
 * помечено только то, что несёт смысл (AR вне коридора, SL ниже порога, статусы людей), при
 * отставании данных — янтарный чип, а не пустой экран.
 *
 * Разреза «по линиям» нет нигде — ни здесь, ни в снимке, ни в отбивке (снят 16.09.2026 по
 * решению владельца): очереди станции — это внутренние номера вида 3010, они читались как шум.
 *
 * ТЗ #339: фильтр по группам пересчитывает всё табло сразу (разрезы приезжают в том же снимке),
 * в списке — время входа, а ФИО открывает журнал статусов боковой панелью здесь же.
 *
 * Задача #367: у раздела два направления, как у табло СЗоВ, — «Линия» (всё, что выше) и «Чат»
 * (чаты верификаторов: Syntony, раньше Wazzup — OpChatWallboard.jsx). Переключатель в шапке; монтируется только
 * выбранное направление, поэтому скрытое не опрашивает свой источник.
 *
 * «Линия» — общий экран двух отделов на одной станции: с переносом СЗоВ с Oktell (12.2026) она же
 * стоит на «Табло СЗоВ» (владелец 17.12.2026: «сделать табло как у оп»). Чем табло отличаются — в
 * OP_LINE_BOARD и SZOV_LINE_BOARD (opWallboardShared.js).
 */

const FULLSCREEN_Z = 150;
// Журнал поверх табло: на странице — ниже модальных окон (z 90), на весь экран — над полотном.
const JOURNAL_Z = 85;
const SOURCE_LABEL = 'мост «Касаний»';

// Выбранная группа — удобство зрителя (стена ОП утром включается на своей группе), а не общая
// настройка: живёт в браузере и молча отступает на «Все», если хранилище недоступно.
const readStoredGroup = (storageKey) => {
    try {
        return window.localStorage.getItem(storageKey) || OP_GROUP_ALL;
    } catch (storageError) {
        return OP_GROUP_ALL;
    }
};

const MetricKeyTile = ({ metricKey, snapshot, scale = 1 }) => {
    const metric = OP_METRIC_MAP[metricKey];
    const { value, tone } = readOpMetric(metric, snapshot);
    return <KeyTile label={metric.label} value={value} hint={opMetricHint(metric, snapshot)} tone={tone} scale={scale} />;
};

const MetricStatTile = ({ metricKey, snapshot, scale = 1 }) => {
    const metric = OP_METRIC_MAP[metricKey];
    const { value, secondary, tone } = readOpMetric(metric, snapshot);
    return <StatTile label={metric.label} value={value} secondary={secondary} tone={tone} scale={scale} />;
};

/*
 * По часам: столбики принятых, потерянных и исходящих, без библиотек — на стене нужны пропорции, а
 * не подписи к каждому делению. Ось часов одна на отдел и группы (`range` из полного снимка) и
 * доходит до текущего часа: при переключении группы столбики не прыгают по ширине и месту, а у
 * группы с двумя рабочими часами не разрастаются в две плиты на всю карточку. Пустые часы до начала
 * дня не рисуются, чтобы утро не читалось как провал.
 */
const HourlyBars = ({ snapshot, range, scale = 1 }) => {
    const hourly = snapshot?.hourly || [];
    if (!range || !hourly.some((h) => h.arrived || h.outgoing)) {
        return <div className="text-[13px] text-slate-500">Звонков за сегодня ещё не было.</div>;
    }
    const shown = hourly.slice(range.first, range.last + 1);
    const peak = Math.max(1, ...shown.map((h) => h.arrived + h.outgoing));
    const height = 132 * scale;
    const px = (n) => Math.round((n / peak) * height);
    return (
        <div>
            <div className="flex items-end gap-1.5 border-b border-slate-200/80" style={{ height: `${height}px` }}>
                {shown.map((h) => (
                    <div key={h.hour} className="flex h-full min-w-0 flex-1 items-end justify-center"
                         title={`${h.hour}:00 — входящих ${h.arrived} (принято ${h.answered}, потеряно ${h.missed}), исходящих ${h.outgoing}`}>
                        <div className="flex w-full max-w-[56px] flex-col justify-end overflow-hidden rounded-t-[6px]">
                            <div className="w-full bg-slate-300" style={{ height: `${px(h.outgoing)}px` }} />
                            <div className="w-full bg-amber-400" style={{ height: `${px(h.missed)}px` }} />
                            <div className="w-full bg-green-500" style={{ height: `${px(h.answered)}px` }} />
                        </div>
                    </div>
                ))}
            </div>
            <div className="mt-1.5 flex gap-1.5">
                {shown.map((h) => (
                    <div key={h.hour} className="min-w-0 flex-1 text-center tabular-nums text-slate-400" style={{ fontSize: `${11 * scale}px` }}>
                        {String(h.hour).padStart(2, '0')}
                    </div>
                ))}
            </div>
        </div>
    );
};

const HourlyLegend = () => (
    <div className="flex items-center gap-4 text-[12px] text-slate-500">
        <span className="flex items-center gap-1"><i className="inline-block h-2.5 w-2.5 rounded-sm bg-green-500" />принято</span>
        <span className="flex items-center gap-1"><i className="inline-block h-2.5 w-2.5 rounded-sm bg-amber-400" />потеряно</span>
        <span className="flex items-center gap-1"><i className="inline-block h-2.5 w-2.5 rounded-sm bg-slate-300" />исходящих</span>
    </div>
);

/*
 * Молчащий телефон: событий за 16 часов нет и звонков сегодня нет. Обычно это люди не на смене —
 * на стене ОП их два десятка, и список вырастал вдвое серыми строками. Они не прячутся, а
 * сворачиваются в одну строку с числом: развернуть можно одним нажатием.
 */
const isIdleRow = (row) => (
    row.in_roster !== false && row.status_key === 'unknown' && !row.live
    && !row.answered && !row.missed && !row.outgoing
);

/*
 * Поимённый список: статус телефона, время входа и счётчики дня. Порядок — по разряду статуса.
 * Столбец «Группа» есть только в «Все»: внутри выбранной группы он повторял бы фильтр в каждой
 * строке. Строка с журналом нажимается целиком, как строка списка в macOS: подсветка при наведении,
 * шеврон справа, ФИО — кнопка для клавиатуры. Журнал есть только у тех, от чьего телефона были
 * статусы: у «Нет событий» он всегда пуст. Нули — светло-серые, чтобы глаз цеплялся за ненулевое.
 *
 * control — { apiBaseUrl, withAccessTokenHeader, showToast, onDone } у руководителя в разделе: статус сотрудника
 * открывает меню его iCORE Phone — сменить статус, выйти (владелец 03.12.2026: «Надо сделать это не только в тез
 * но и в ОП»). Щелчок по статусу журнал строки не открывает. Номер без сотрудника (row.id нет) — без меню.
 */
const OperatorsTable = ({ snapshot, scale = 1, showGroup = false, selectedId = null, onOpenJournal = null, control = null }) => {
    const [showIdle, setShowIdle] = useState(false);
    const { menu, openMenu, closeMenu } = usePhoneControlMenu();
    const rows = snapshot?.operators || [];
    if (!rows.length) {
        return (
            <div className="text-[13px] text-slate-500">
                {showGroup || !snapshot?.groups?.length
                    ? 'В составе отдела нет сотрудников с внутренним номером.'
                    : 'В группе нет сотрудников.'}
            </div>
        );
    }
    const idle = rows.filter(isIdleRow);
    const shown = showIdle ? [...rows.filter((row) => !isIdleRow(row)), ...idle] : rows.filter((row) => !isIdleRow(row));
    const head = 'px-3 pb-2 text-[12px] font-medium text-slate-400';
    const cell = 'px-3 py-2.5 text-right tabular-nums';
    const count = (value, tone = 'text-slate-700') => (
        <td className={`${cell} ${value ? tone : 'text-slate-300'}`}>{formatCount(value)}</td>
    );
    const toggle = idle.length ? (
        <button
            type="button"
            onClick={() => setShowIdle((value) => !value)}
            className="mt-2 inline-flex items-center gap-2 rounded-lg px-3 py-1.5 text-[12.5px] font-medium text-slate-500 transition hover:bg-slate-100 hover:text-slate-700 active:scale-[0.98]"
        >
            <FaIcon className={`fas ${showIdle ? 'fa-chevron-up' : 'fa-chevron-down'} text-[10px]`} aria-hidden="true" />
            {showIdle ? 'Скрыть' : 'Показать'} без событий телефона
            <span className="tabular-nums text-slate-400">{idle.length}</span>
        </button>
    ) : null;
    if (!shown.length) {
        return (
            <div>
                <div className="text-[13px] text-slate-500">Сегодня телефоны группы молчат.</div>
                {toggle}
            </div>
        );
    }
    return (
        <div>
            <div className="-mx-3 overflow-x-auto">
                <table className="w-full text-left" style={{ fontSize: `${13 * scale}px` }}>
                    <thead>
                        <tr className="border-b border-slate-200/80">
                            <th className={head}>Сотрудник</th>
                            <th className={head}>Внутренний</th>
                            {showGroup ? <th className={head}>Группа</th> : null}
                            <th className={head}>Статус</th>
                            <th className={head}>Время входа</th>
                            <th className={`${head} text-right`}>Принято</th>
                            <th className={`${head} text-right`}>Потеряно</th>
                            <th className={`${head} text-right`}>Исходящих</th>
                            <th className={`${head} text-right`}>Разговор</th>
                            <th className="w-8 pb-2" aria-hidden="true" />
                        </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                        {shown.map((row) => {
                            const chip = opStatusChip(row);
                            const elapsed = opStatusElapsed(row, snapshot);
                            const entry = opEntryTime(row.entry_at, snapshot?.day);
                            const canOpen = row.id != null && row.status_key !== 'unknown' && Boolean(onOpenJournal);
                            const selected = canOpen && row.id === selectedId;
                            return (
                                <tr
                                    key={`${row.id ?? 'ext'}-${row.ext}`}
                                    onClick={canOpen ? () => onOpenJournal(row) : undefined}
                                    className={`transition-colors ${canOpen ? 'cursor-pointer' : ''} ${
                                        selected ? 'bg-blue-50' : canOpen ? 'hover:bg-slate-50' : ''} ${
                                        chip.muted ? 'text-slate-400' : 'text-slate-700'}`}
                                >
                                    <td className="px-3 py-2.5">
                                        {canOpen ? (
                                            <button
                                                type="button"
                                                onClick={(event) => { event.stopPropagation(); onOpenJournal(row); }}
                                                title="Журнал статусов"
                                                className={`rounded text-left font-medium transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/60 ${
                                                    selected ? 'text-blue-700' : 'text-slate-900'}`}
                                            >
                                                {row.name}
                                            </button>
                                        ) : <span className="font-medium">{row.name}</span>}
                                    </td>
                                    <td className="px-3 py-2.5 tabular-nums text-slate-500">{row.ext || '—'}</td>
                                    {showGroup ? <td className="px-3 py-2.5 text-slate-500">{row.group_label || '—'}</td> : null}
                                    <td className="px-3 py-2.5">
                                        {control && row.id != null ? (
                                            <button
                                                type="button"
                                                title="Телефон сотрудника: сменить статус или выйти"
                                                onClick={(event) => {
                                                    event.stopPropagation();
                                                    openMenu(row.id, row.name, event.currentTarget);
                                                }}
                                                className={`inline-flex cursor-pointer items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-0.5 text-[0.92em] font-medium transition hover:ring-2 hover:ring-slate-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-400 ${chip.className}`}
                                            >
                                                {chip.label}
                                                {elapsed ? <span className="font-normal tabular-nums opacity-70">{formatSeconds(elapsed)}</span> : null}
                                            </button>
                                        ) : (
                                            <span className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-0.5 text-[0.92em] font-medium ${chip.className}`}>
                                                {chip.label}
                                                {elapsed ? <span className="font-normal tabular-nums opacity-70">{formatSeconds(elapsed)}</span> : null}
                                            </span>
                                        )}
                                        {opNotInQueues(row) ? (
                                            <span
                                                title={OP_NOT_IN_QUEUES_HINT}
                                                className="ml-1.5 inline-flex items-center gap-1 whitespace-nowrap text-[0.85em] font-medium text-red-600"
                                            >
                                                <FaIcon className="fas fa-circle-exclamation" style={{ width: '0.85em', height: '0.85em' }} />
                                                нет в очередях
                                            </span>
                                        ) : null}
                                    </td>
                                    <td className={`px-3 py-2.5 tabular-nums ${entry.time === '—' ? 'text-slate-300' : ''}`}>
                                        {entry.time}
                                        {entry.previousDay ? <span className="ml-1.5 text-slate-400">вчера</span> : null}
                                    </td>
                                    {count(row.answered)}
                                    {count(row.missed, 'text-amber-600')}
                                    <td className={`${cell} ${row.outgoing ? 'text-slate-700' : 'text-slate-300'}`}>
                                        {formatCount(row.outgoing)}
                                        {row.outgoing ? <span className="text-slate-400"> → {formatInt(row.outgoing_answered)}</span> : null}
                                    </td>
                                    <td className={`${cell} ${row.talk_seconds ? 'text-slate-700' : 'text-slate-300'}`}>{formatSeconds(row.talk_seconds)}</td>
                                    <td className="py-2.5 pr-3 text-right text-[11px] text-slate-300">
                                        {canOpen ? <FaIcon className="fas fa-chevron-right" aria-hidden="true" /> : null}
                                    </td>
                                </tr>
                            );
                        })}
                    </tbody>
                </table>
            </div>
            {toggle}
            {control ? (
                <PhoneControlMenu
                    open={Boolean(menu)}
                    anchor={menu?.anchor || null}
                    operatorId={menu?.operatorId || null}
                    operatorName={menu?.name || ''}
                    control={control}
                    onClose={closeMenu}
                />
            ) : null}
        </div>
    );
};

/** Тело табло — одно и то же встроенным и на весь экран, различается только масштабом. */
function OpWallboardBody({ snapshot, hourRange = null, scale = 1, showGroup = false, selectedId = null, onOpenJournal = null, control = null, dayTile = OP_LINE_BOARD.dayTile }) {
    return (
        <div className="space-y-4" style={{ fontFamily: APPLE_FONT }}>
            <Section icon="fa-bolt" title="Ключевые показатели · сейчас">
                {/* Шесть плиток — два ряда по три: сначала линия (очередь — то, на что смотрят
                    первым), потом люди. С коннектором АТС всё это живое, без ожидания опроса. */}
                <Grid cols={3}>
                    <MetricKeyTile metricKey="op_queue" snapshot={snapshot} scale={scale} />
                    <MetricKeyTile metricKey="op_queue_wait" snapshot={snapshot} scale={scale} />
                    <MetricKeyTile metricKey="op_online" snapshot={snapshot} scale={scale} />
                    <MetricKeyTile metricKey="op_talking" snapshot={snapshot} scale={scale} />
                    <MetricKeyTile metricKey="op_free" snapshot={snapshot} scale={scale} />
                    <MetricKeyTile metricKey="op_break" snapshot={snapshot} scale={scale} />
                </Grid>
            </Section>
            <Section icon="fa-chart-bar" title="Показатели за день">
                {/* Девять плиток — три ряда по три, одной сеткой: при четырёх в ряд девятая стояла
                    бы одна с тремя пустыми ячейками, а пустая ячейка со стены читается как «сюда
                    что-то не приехало». Ряды по смыслу: объём входящих, качество их обслуживания,
                    разговор и исходящая работа — с принятием лида в работу рядом с исходящими. */}
                <Grid cols={3}>
                    <MetricStatTile metricKey="op_arrived" snapshot={snapshot} scale={scale} />
                    <MetricStatTile metricKey="op_answered" snapshot={snapshot} scale={scale} />
                    <MetricStatTile metricKey="op_missed" snapshot={snapshot} scale={scale} />
                    <MetricStatTile metricKey="op_ar" snapshot={snapshot} scale={scale} />
                    <MetricStatTile metricKey="op_sl" snapshot={snapshot} scale={scale} />
                    <MetricStatTile metricKey="op_avg_wait" snapshot={snapshot} scale={scale} />
                    <MetricStatTile metricKey="op_avg_talk" snapshot={snapshot} scale={scale} />
                    <MetricStatTile metricKey="op_outgoing" snapshot={snapshot} scale={scale} />
                    {/* Уже lg сетка в две колонки (на телефоне — и в оболочке): девятая плитка там
                        во всю строку, а не одна рядом с пустой ячейкой. */}
                    <div className="col-span-2 grid lg:col-span-1">
                        <MetricStatTile metricKey={dayTile} snapshot={snapshot} scale={scale} />
                    </div>
                </Grid>
            </Section>
            <Section icon="fa-clock" title="По часам" right={<HourlyLegend />}>
                <HourlyBars snapshot={snapshot} range={hourRange} scale={scale} />
            </Section>
            <Section icon="fa-users" title="Сотрудники" right={<span className="text-[12px] text-slate-500">статусы — iCORE Phone, счётчики — касания за день</span>}>
                <OperatorsTable snapshot={snapshot} scale={scale} showGroup={showGroup}
                                selectedId={selectedId} onOpenJournal={onOpenJournal} control={control} />
            </Section>
        </div>
    );
}

const clockLabel = opClockLabel;

const BROADCAST_HINT = (
    <>
        Отклонением считаем то же, что подсвечено на табло, но за прошедший час, а не
        накопительно за день: AR вне коридора нормы, SL ниже 80 % или мост «Касаний» замолчал и
        цифры на табло замерли. Проценты считаются, когда за час накопилось хотя бы 10 входящих —
        единичные звонки поводом не считаются.
    </>
);

/** «Линия» на станции: звонки FreePBX и статусы iCORE Phone. Отдел — в board; actions — кнопки отдела
 *  в шапке (отбивка, нарушения перерывов). */
export function StationLineBoard({
    apiBaseUrl, withAccessTokenHeader, showToast, board = OP_LINE_BOARD, actions = null, widgetOpen, onToggleWidget,
    directionSwitch = null, reportButton = null,
}) {
    const { useSnapshot } = board;
    const { snapshot, error, loading, refresh } = useSnapshot({ apiBaseUrl, withAccessTokenHeader });
    const [fullscreen, setFullscreen] = useState(false);
    const [groupKey, setGroupKey] = useState(() => readStoredGroup(board.groupStorageKey));
    const [journalOperatorId, setJournalOperatorId] = useState(null);
    // Меню iCORE Phone сотрудника — от статуса в списке (как на «Табло Тез КЦ»); права решает сервер. Исполненная
    // команда — табло перечитывается, не дожидаясь своего опроса.
    const control = useMemo(() => ({ apiBaseUrl, withAccessTokenHeader, showToast, onDone: refresh }),
        [apiBaseUrl, withAccessTokenHeader, showToast, refresh]);

    const chooseGroup = useCallback((value) => {
        setGroupKey(value);
        try {
            window.localStorage.setItem(board.groupStorageKey, value);
        } catch (storageError) {
            // Приватное окно или запрет хранилища: фильтр работает, просто не запомнится.
        }
    }, [board.groupStorageKey]);

    // Группа, которой больше нет в снимке, читается как «Все» — без эффекта и без мигания.
    const group = useMemo(() => opSelectedGroup(snapshot, groupKey), [groupKey, snapshot]);
    const view = useMemo(() => opGroupView(snapshot, group), [group, snapshot]);
    const groupOptions = useMemo(() => opGroupOptions(snapshot), [snapshot]);
    const hourRange = useMemo(() => opHourRange(snapshot), [snapshot]);
    const showGroupColumn = !group && groupOptions.length > 1;

    // Строку журнала берём из полного снимка, а не из отфильтрованного: смена группы на экране
    // не закрывает журнал человека, которого сейчас смотрят.
    const journalRow = useMemo(
        () => (snapshot?.operators || []).find((row) => row.id != null && row.id === journalOperatorId) || null,
        [journalOperatorId, snapshot],
    );
    const journalRefreshKey = journalRow ? `${snapshot?.day}|${journalRow.status_key}|${journalRow.status_at}` : '';
    const openJournal = useCallback((row) => setJournalOperatorId(row.id), []);
    const closeJournal = useCallback(() => setJournalOperatorId(null), []);

    const staleNotice = useMemo(() => wallboardStaleNotice(snapshot, error, SOURCE_LABEL), [error, snapshot]);
    const freshness = useMemo(() => opFreshnessNotice(snapshot), [snapshot]);
    const notice = staleNotice || freshness;
    // Прочерк в SL и ожидании без объяснения читался бы как поломка табло: причина — в данных
    // станции, и сказать об этом надо один раз, серым, рядом с заголовком.
    const dataGap = useMemo(() => opDataGapNotice(snapshot), [snapshot]);
    // Список сделок amoCRM замер, а мост жив: плитка «Принятие лида» считает по старым сделкам.
    // По виду группы: у ЯР и «Потока» плитка — прочерк, предупреждать про неё там нечего.
    const leadSync = useMemo(() => opLeadSyncNotice(view), [view]);
    const oktellPart = useMemo(() => szovOktellPartNotice(snapshot), [snapshot]);

    const groupSwitch = groupOptions.length > 1 ? (
        <IosSegmented
            value={group ? String(group.id) : OP_GROUP_ALL}
            options={groupOptions}
            onChange={chooseGroup}
            ariaLabel="Группа"
        />
    ) : null;

    const header = (
        <div className={`${iosCard} flex flex-wrap items-center justify-between gap-3 p-4`}>
            <div>
                <div className="flex items-center gap-2 text-[17px] font-semibold text-slate-900">
                    <FaIcon className="fas fa-tachometer-alt text-blue-600"></FaIcon>
                    {board.title}
                </div>
                <div className="text-[13px] text-slate-500">
                    {board.subtitle}{clockLabel(snapshot) ? ` · ${clockLabel(snapshot)}` : ''}
                </div>
                {notice ? (
                    <div className="mt-1 inline-flex items-center gap-2 rounded-full bg-amber-50 px-2.5 py-0.5 text-[12px] text-amber-800 ring-1 ring-amber-200">
                        <FaIcon className="fas fa-triangle-exclamation"></FaIcon>
                        {notice}
                    </div>
                ) : null}
                {dataGap ? (
                    <div className="mt-1 inline-flex items-center gap-2 rounded-full bg-slate-100 px-2.5 py-0.5 text-[12px] text-slate-600">
                        <FaIcon className="fas fa-circle-info"></FaIcon>
                        {dataGap}
                    </div>
                ) : null}
                {leadSync ? (
                    <div className="mt-1 inline-flex items-center gap-2 rounded-full bg-amber-50 px-2.5 py-0.5 text-[12px] text-amber-800 ring-1 ring-amber-200">
                        <FaIcon className="fas fa-triangle-exclamation"></FaIcon>
                        {leadSync}
                    </div>
                ) : null}
                {oktellPart ? (
                    <div className="mt-1 inline-flex items-center gap-2 rounded-full bg-slate-100 px-2.5 py-0.5 text-[12px] text-slate-600">
                        <FaIcon className="fas fa-circle-info"></FaIcon>
                        {oktellPart}
                    </div>
                ) : null}
            </div>
            <div className="flex flex-wrap items-center justify-end gap-2">
                {directionSwitch}
                {/* Фильтр — в одной строке с действиями, как сегменты в тулбаре macOS; на узком
                    экране строка переносится сама. */}
                {groupSwitch ? <div className="mr-2">{groupSwitch}</div> : null}
                {actions}
                {reportButton}
                <button type="button" className={`${iosBtnGhost} disabled:opacity-40`} disabled={loading} onClick={() => refresh()}>
                    <FaIcon className={`fas fa-rotate ${loading ? 'animate-spin' : ''}`}></FaIcon>
                    Обновить
                </button>
                {/* Виджет — окно поверх других программ, как у СЗоВ: остаётся открытым после
                    ухода из раздела, набор показателей выбирается в самом окне. */}
                {onToggleWidget ? <WidgetButton direction={board.widgetDirection} widgetOpen={widgetOpen}
                                                onToggleWidget={onToggleWidget} /> : null}
                <button type="button" className={iosBtnGhost} onClick={() => setFullscreen(true)} title="На весь экран — для вывода на стену">
                    <FaIcon className="fas fa-expand"></FaIcon>
                    На стену
                </button>
            </div>
        </div>
    );

    if (!snapshot) {
        return (
            <div className="space-y-5" style={{ fontFamily: APPLE_FONT }}>
                {header}
                <div className={`${iosCard} p-6 text-[13px] ${loading ? 'text-slate-500' : 'text-rose-600'}`}>
                    {loading ? 'Загружаем касания за сегодня…' : (error || 'Данные недоступны')}
                </div>
            </div>
        );
    }

    return (
        <div className="space-y-5" style={{ fontFamily: APPLE_FONT }}>
            {header}
            <OpWallboardBody snapshot={view} hourRange={hourRange} scale={1} showGroup={showGroupColumn}
                             selectedId={journalRow?.id ?? null} onOpenJournal={openJournal} control={control}
                             dayTile={board.dayTile} />
            {fullscreen ? createPortal(
                <FullscreenSheet
                    open
                    wide
                    z={FULLSCREEN_Z}
                    icon="fa-tachometer-alt"
                    title={group ? `${board.title} · ${group.label}` : board.title}
                    subtitle={`${clockLabel(snapshot) ? `${clockLabel(snapshot)} · ` : ''}Esc чтобы выйти`}
                    actions={groupSwitch}
                    // Esc при открытом журнале закрывает журнал, а не всю стену разом.
                    closeOnEscape={!journalRow}
                    onClose={() => setFullscreen(false)}
                >
                    <OpWallboardBody snapshot={view} hourRange={hourRange} scale={1.5} showGroup={showGroupColumn}
                                     selectedId={journalRow?.id ?? null} onOpenJournal={openJournal} control={control}
                                     dayTile={board.dayTile} />
                </FullscreenSheet>,
                document.body,
            ) : null}
            <OpStatusJournalPanel
                operator={journalRow}
                refreshKey={journalRefreshKey}
                apiBaseUrl={apiBaseUrl}
                withAccessTokenHeader={withAccessTokenHeader}
                onClose={closeJournal}
                z={fullscreen ? FULLSCREEN_Z + 10 : JOURNAL_Z}
                path={board.journalPath}
            />
        </div>
    );
}

/** Направление «Линия» отдела продаж. */
const OpLineWallboard = ({ canManageBroadcast = false, ...props }) => (
    <StationLineBoard
        {...props}
        actions={canManageBroadcast ? (
            <BroadcastControls
                direction="op"
                directionLabel="ОП"
                deviationHint={BROADCAST_HINT}
                apiBaseUrl={props.apiBaseUrl}
                withAccessTokenHeader={props.withAccessTokenHeader}
                showToast={props.showToast}
            />
        ) : null}
    />
);

// ── Направление «Чат»: чаты верификаторов (задача #367; с 26.11.2026 — Syntony) ────────────────

// «… не отвечает» у замершего снимка: снимок Syntony называет источник сам (source_label) — он и
// молчит; у Wazzup — наша база: переписка уже лежит в ней, и снимок замирает только при её сбое.
// Молчание самой переписки — отдельное предупреждение (stream.silent).
const OP_CHAT_SOURCE_LABEL = 'База iCORE';

// Потолок выгрузки — тот же, что на сервере (OP_CHAT_EXPORT_MAX_DAYS): просить больше — получить 400.
// Месяц, а не неделя, как у СЗоВ: переписка уже лежит в нашей базе, вендора никто не качает.
const OP_CHAT_EXPORT_MAX_DAYS = 31;

const opChatExportPresets = [
    { label: 'Сегодня', range: () => ({ from: isoDate(new Date()), to: isoDate(new Date()) }) },
    { label: '7 дней', range: () => ({ from: isoDate(new Date(Date.now() - 6 * 864e5)), to: isoDate(new Date()) }) },
    { label: '30 дней', range: () => ({ from: isoDate(new Date(Date.now() - 29 * 864e5)), to: isoDate(new Date()) }) },
];

const OP_CHAT_EXPORT_HINTS = {
    single: 'Сводка, по часам и по каждому верификатору',
    multi: 'Считается из переписки в базе — несколько секунд',
};

/* Имя собирает фронт: Content-Disposition через CORS сюда не доходит. */
const opChatExportFileName = (snapshot, from, to) => {
    const day = (value) => String(value || '').replace(/-/g, '');
    if (from && to && from !== to) return `op_wallboard_chat_${day(from)}_${day(to)}.xlsx`;
    return `op_wallboard_chat_${day(from || to || snapshot?.day) || 'now'}.xlsx`;
};

const OP_CHAT_BROADCAST_HINT = (
    <>
        Отклонением считаем то же, что подсвечено на табло: первый ответ или ответ внутри чата за
        сутки дольше нормы, либо переписка перестала приходить и цифры замерли. Время ответа
        судим, когда за сутки набралось хотя бы 5 чатов — ночные единицы поводом не считаются.
    </>
);

/** Направление «Чат»: переписка верификаторов (Syntony) — чаты в работе, время ответа, люди. */
function OpChatBoard({
    apiBaseUrl, withAccessTokenHeader, showToast, canManageBroadcast = false,
    canPersonalChatBroadcast = false, widgetOpen, onToggleWidget, directionSwitch = null, reportButton = null,
}) {
    const { snapshot, error, loading, refresh, reload } = useOpChatWallboardSnapshot({ apiBaseUrl, withAccessTokenHeader });
    // Статус верификатора — меню у статуса в таблице (10.12.2026, как у чат-менеджеров на табло СЗоВ):
    // выбор уходит в Syntony, экран перечитывает снимок, не дожидаясь своего опроса.
    const { pendingIds, setStatus } = useChatStatusControl({ apiBaseUrl, withAccessTokenHeader, showToast, reload,
        path: OP_CHAT_STATUS_PATH });
    const [fullscreen, setFullscreen] = useState(false);
    const [journalOperatorId, setJournalOperatorId] = useState(null);
    const notice = useMemo(
        () => wallboardStaleNotice(snapshot, error, OP_CHAT_SOURCE_LABEL) || opChatFreshnessNotice(snapshot),
        [error, snapshot],
    );
    const clock = opChatClockLabel(snapshot);

    // Журнал статусов смены — как у «Линии»: перечитывается, когда в снимке у человека сменился статус.
    const journalRow = useMemo(
        () => (snapshot?.now?.operators || []).find((row) => row.id != null && row.id === journalOperatorId) || null,
        [journalOperatorId, snapshot],
    );
    const journalRefreshKey = journalRow ? `${snapshot?.day}|${journalRow.status_key}|${journalRow.status_at}` : '';
    const openJournal = useCallback((row) => setJournalOperatorId(row.id), []);
    const closeJournal = useCallback(() => setJournalOperatorId(null), []);

    const header = (
        <div className={`${iosCard} flex flex-wrap items-center justify-between gap-3 p-4`}>
            <div>
                <div className="flex items-center gap-2 text-[17px] font-semibold text-slate-900">
                    <FaIcon className="fas fa-tachometer-alt text-blue-600"></FaIcon>
                    Табло ОП
                </div>
                <div className="text-[13px] text-slate-500">
                    Чаты верификаторов · {snapshot?.source_label || 'Wazzup'}{clock ? ` · ${clock}` : ''}
                </div>
                {notice ? (
                    <div className="mt-1 inline-flex items-center gap-2 rounded-full bg-amber-50 px-2.5 py-0.5 text-[12px] text-amber-800 ring-1 ring-amber-200">
                        <FaIcon className="fas fa-triangle-exclamation"></FaIcon>
                        {notice}
                    </div>
                ) : null}
            </div>
            <div className="flex flex-wrap items-center justify-end gap-2">
                {directionSwitch}
                {/* Кнопку видит и тот, кому отбивка открыта только лично себе: форма у него
                    сама покажет одну строку «Лично мне» — группы сервер ему не отдаёт. */}
                {canManageBroadcast || canPersonalChatBroadcast ? (
                    <BroadcastControls
                        direction="op_chat"
                        directionLabel="ОП · Чат"
                        deviationHint={OP_CHAT_BROADCAST_HINT}
                        apiBaseUrl={apiBaseUrl}
                        withAccessTokenHeader={withAccessTokenHeader}
                        showToast={showToast}
                    />
                ) : null}
                {reportButton}
                {/* Пока снимка нет, выгружать нечего: кнопка появляется вместе с цифрами. */}
                {snapshot ? (
                    <ChatExportControls
                        apiBaseUrl={apiBaseUrl}
                        withAccessTokenHeader={withAccessTokenHeader}
                        showToast={showToast}
                        snapshot={snapshot}
                        exportPath="/api/op_wallboard/chat_export"
                        fileName={opChatExportFileName}
                        maxDays={OP_CHAT_EXPORT_MAX_DAYS}
                        presets={opChatExportPresets}
                        hints={OP_CHAT_EXPORT_HINTS}
                    />
                ) : null}
                <button type="button" className={`${iosBtnGhost} disabled:opacity-40`} disabled={loading} onClick={() => refresh()}>
                    <FaIcon className={`fas fa-rotate ${loading ? 'animate-spin' : ''}`}></FaIcon>
                    Обновить
                </button>
                {onToggleWidget ? <WidgetButton direction="op_chat" widgetOpen={widgetOpen}
                                                onToggleWidget={onToggleWidget} /> : null}
                <button type="button" className={iosBtnGhost} onClick={() => setFullscreen(true)} title="На весь экран — для вывода на стену">
                    <FaIcon className="fas fa-expand"></FaIcon>
                    На стену
                </button>
            </div>
        </div>
    );

    if (!snapshot) {
        return (
            <div className="space-y-5" style={{ fontFamily: APPLE_FONT }}>
                {header}
                <div className={`${iosCard} p-6 text-[13px] ${loading ? 'text-slate-500' : 'text-rose-600'}`}>
                    {loading ? 'Загружаем чаты верификаторов…' : (error || 'Данные недоступны')}
                </div>
            </div>
        );
    }

    return (
        <div className="space-y-5" style={{ fontFamily: APPLE_FONT }}>
            {header}
            <OpChatWallboardBody snapshot={snapshot} scale={1}
                                 selectedId={journalRow?.id ?? null} onOpenJournal={openJournal}
                                 pendingIds={pendingIds} onStatus={setStatus} />
            {fullscreen ? createPortal(
                <FullscreenSheet
                    open
                    wide
                    z={FULLSCREEN_Z}
                    icon="fa-comments"
                    title="Табло ОП · чаты"
                    subtitle={`${clock ? `${clock} · ` : ''}Esc чтобы выйти`}
                    // Esc при открытом журнале закрывает журнал, а не всю стену разом.
                    closeOnEscape={!journalRow}
                    onClose={() => setFullscreen(false)}
                >
                    <OpChatWallboardBody snapshot={snapshot} scale={1.35}
                                         selectedId={journalRow?.id ?? null} onOpenJournal={openJournal}
                                         pendingIds={pendingIds} onStatus={setStatus} />
                </FullscreenSheet>,
                document.body,
            ) : null}
            <OpStatusJournalPanel
                operator={journalRow}
                refreshKey={journalRefreshKey}
                apiBaseUrl={apiBaseUrl}
                withAccessTokenHeader={withAccessTokenHeader}
                onClose={closeJournal}
                z={fullscreen ? FULLSCREEN_Z + 10 : JOURNAL_Z}
                direction="chat"
            />
        </div>
    );
}

// Выбор направления — удобство зрителя (стена верификаторов утром включается на «Чате»), поэтому
// живёт в браузере, с id пользователя в ключе, и молча отступает на «Линию», если хранилище недоступно.
const directionStorageKey = (userId) => `otp:op-wallboard-direction${userId ? `:${userId}` : ''}`;

const readStoredDirection = (userId) => {
    try {
        const stored = window.localStorage.getItem(directionStorageKey(userId));
        return OP_WALLBOARD_VIEWS.some((item) => item.key === stored) ? stored : OP_WALLBOARD_VIEWS[0].key;
    } catch (storageError) {
        return OP_WALLBOARD_VIEWS[0].key;
    }
};

export default function OpWallboardView(props) {
    const userId = props.user?.id;
    const [direction, setDirection] = useState(() => readStoredDirection(userId));

    const changeDirection = useCallback((next) => {
        setDirection(next);
        try {
            window.localStorage.setItem(directionStorageKey(userId), next);
        } catch (storageError) {
            // Приватное окно или запрет хранилища: переключение работает, просто не запомнится.
        }
    }, [userId]);

    const directionSwitch = (
        <SegmentedSwitch value={direction} options={OP_WALLBOARD_VIEWS} onChange={changeDirection} />
    );

    // «Отчёт по сменам» — один на табло: кнопка стоит в шапке любого направления рядом с
    // «Отбивкой», окно живёт здесь и переживает переключение «Линия / Чат». Раз открытое, оно
    // остаётся смонтированным: закрывается плавно и при повторном открытии стоит на тех же
    // фильтрах и той же странице. Отчётов в окне два (SALES-1): линии и чата — окно открывается на
    // направлении табло, а переключатель в его шапке меняет отчёт, не трогая само табло.
    const [reportOpen, setReportOpen] = useState(false);
    const [reportMounted, setReportMounted] = useState(false);
    const [reportDirection, setReportDirection] = useState(direction);
    const openReport = useCallback(() => {
        setReportDirection(direction);
        setReportMounted(true);
        setReportOpen(true);
    }, [direction]);
    const closeReport = useCallback(() => setReportOpen(false), []);
    const reportButton = (
        <button type="button" className={iosBtnGhost} onClick={openReport}
                onMouseEnter={loadActivityReport} onFocus={loadActivityReport} onPointerDown={loadActivityReport}
                title="Завершённые смены за месяц: линия и чат, журнал смены, Excel">
            <FaIcon className="fas fa-clock-rotate-left"></FaIcon>
            Отчёт по сменам
        </button>
    );
    const reportSheet = reportMounted ? (
        <Suspense fallback={null}>
            <OpActivityReportSheet
                open={reportOpen}
                onClose={closeReport}
                direction={reportDirection}
                onDirectionChange={setReportDirection}
                user={props.user}
                apiBaseUrl={props.apiBaseUrl}
                withAccessTokenHeader={props.withAccessTokenHeader}
                showToast={props.showToast}
                z={FULLSCREEN_Z}
            />
        </Suspense>
    ) : null;

    // Монтируется только выбранное направление: у каждого свой опрос, и скрытое молчит.
    return (
        <>
            {direction === 'chat'
                ? <OpChatBoard {...props} directionSwitch={directionSwitch} reportButton={reportButton} />
                : <OpLineWallboard {...props} directionSwitch={directionSwitch} reportButton={reportButton} />}
            {reportSheet}
        </>
    );
}
