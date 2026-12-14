import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { AlertCircle, AlertTriangle, ArrowUpDown, Download, Loader2, RefreshCw, Search } from 'lucide-react';
import InfoHint from '../common/InfoHint';
import { IosDateRangePicker } from '../ui/DateRangePicker';
import { IosSegmented, iosBtnGhost, iosCard, iosInput } from '../ui/ios';
import {
    ALL_GROUP, PERIOD_PRESETS, activePreset, aiReplyPercent, aiShareParts, chatsLabel, csvFileName, csvRows,
    csvText, formatActivity, formatCount, formatDay, formatDuration, formatHours, formatRate, formatShare, groupsOf,
    isoDay, nextSort, presetRange, visibleRows,
} from './opAnalytics';
import { saveBlob } from './syntonyRules';

/*
 * «Аналитика» раздела «Чаты Syntony» (задача IC-3, 02.12.2026) — показатели менеджеров отдела
 * продаж по переписке Syntony. Владелец: «сделать такие же метрики как и было до этого но с данными
 * синтони» — экран повторяет «Аналитику» «Чатов ОП» (период, группы по направлениям, таблица,
 * выгрузка) и добавляет из задачи «Отработанные часы» и «Чаты/час».
 *
 * Отличия от «Чатов ОП» — только там, где у Syntony нечего показать: вкладки «Привязка» нет (люди
 * сопоставляются по ФИО, как на «Табло ОП · Чат»), поэтому нет и плашки «авторы не привязаны».
 * Ряд бейджей над таблицей не повторён: те же цифры уже есть в карточке группы и в строке «Итого».
 * Пояснения к колонкам — под «i», а не абзацем под таблицей.
 *
 * «Кто отвечал клиентам» (IC-374, владелец 14.12.2026: «доля обработанных чатов с ИИ») — карточка над
 * группами: доля чатов, которые ИИ Syntony закрыл сам, против переданных сотрудникам и оставшихся без ответа.
 */

/* «i» — только у колонок, которые без пояснения читаются неверно (новые и посчитанные по
   правилу); у остальных — подсказка при наведении, как в «Чатах ОП», без значка. */
const COLUMNS = [
    { key: 'name', label: 'Менеджер' },
    { key: 'dialogs', label: 'Диалоги', num: true, hint: 'Чат × день, где он писал: чат в два разных дня считается дважды.' },
    { key: 'messages', label: 'Сообщения', num: true, title: 'Его ответы клиентам; ответы ИИ Syntony — ничьи' },
    {
        key: 'avgResponseSecs', label: 'Ср. ответ', num: true,
        hint: 'Среднее время первого ответа: от сообщения клиента до ответа сотрудника, одно значение на чат за период, '
            + 'засчитано ответившему первым. Ответ ИИ Syntony закрывает ожидание и никому не засчитан; если ИИ передал '
            + 'чат человеку — время считается от передачи.',
    },
    { key: 'medianResponseSecs', label: 'Медиана', num: true, title: 'Медиана того же времени — не зависит от единичных «зависших» чатов' },
    { key: 'answeredChats', label: 'Первых ответов', num: true, title: 'По скольким чатам он ответил клиенту первым — из них среднее и медиана' },
    { key: 'workedHours', label: 'Отработанные часы', num: true, hint: '«Отработанные часы» из «Учёта часов» за те же дни.' },
    {
        key: 'chatsPerHour', label: 'Чаты/час', num: true,
        hint: 'Диалоги ÷ отработанные часы. В итоге группы — только по тем, у кого в «Учёте часов» есть часы за период.',
    },
    { key: 'lastMessageAt', label: 'Активность', num: true, title: 'Последний ответ клиенту' },
];

const initials = (name) => {
    const parts = String(name || '').trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return '?';
    return (parts[0][0] + (parts[1]?.[0] || '')).toUpperCase();
};

const Avatar = ({ name, muted }) => (
    <div className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full text-[12.5px] font-medium ${
        muted ? 'bg-slate-100 text-slate-400' : 'bg-slate-200 text-slate-600'}`}>
        {initials(name)}
    </div>
);

/* «Кто отвечал клиентам» (IC-374): тонкая составная полоса без цифр — цифры в подписях под ней.
   ИИ — две ступени одного синего (темнее — больше ИИ), без ИИ — серый, «беда» — янтарь и розовый, и в
   подписи у неё значок, а не только цвет. Между частями — 2 px фона; часть без чатов не рисуется. */
const AI_SHARE_TONES = {
    aiOnly: 'bg-blue-700',
    aiAndHuman: 'bg-blue-400',
    humanOnly: 'bg-slate-300',
    handoffUnanswered: 'bg-amber-400',
    unanswered: 'bg-rose-500',
};

const AI_SHARE_HINT = 'Чаты номеров ОП, где клиент писал, — по тому, кто ему ответил. Чат — клиент на номере за сутки, '
    + 'как в «Диалогах». «ИИ сам» — отвечал только ИИ Syntony. «ИИ и сотрудник» — ИИ передал чат сотруднику или они '
    + 'отвечали вместе. «Только сотрудник» — ИИ не отвечал. «ИИ передал, нет ответа» — сотрудник в те сутки так и не '
    + 'ответил. Справа — какую часть всех ответов клиентам написал ИИ. Группы ниже на эти цифры не влияют.';

function AiShareCard({ share }) {
    const parts = aiShareParts(share);
    const total = Math.max(0, Number(share?.chats) || 0);
    const replies = aiReplyPercent(share);
    const drawn = parts.filter((part) => part.count > 0);
    return (
        <section className={`${iosCard} shrink-0 px-4 py-3`} aria-label="Кто отвечал клиентам" data-testid="syntony-ai-share">
            <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1">
                <div className="flex items-center gap-1.5">
                    <h3 className="text-[13px] font-semibold text-slate-900">Кто отвечал клиентам</h3>
                    <InfoHint text={AI_SHARE_HINT} side="left" />
                </div>
                <div className="text-[12px] tabular-nums text-slate-500">
                    {chatsLabel(total)}
                    {replies !== null && <> · ИИ написал {replies} % ответов</>}
                </div>
            </div>
            {total > 0 ? (
                <>
                    <div className="mt-2.5 flex h-2 w-full gap-[2px] overflow-hidden rounded-full" role="img"
                        aria-label={drawn.map((part) => `${part.label}: ${formatShare(part)}, ${chatsLabel(part.count)}`).join('; ')}>
                        {drawn.map((part) => (
                            <div key={part.key} title={`${part.label}: ${formatShare(part)} · ${chatsLabel(part.count)}`}
                                className={`h-full ${AI_SHARE_TONES[part.key]}`}
                                style={{ flexGrow: part.count, flexBasis: 0, minWidth: 3 }} />
                        ))}
                    </div>
                    <ul className="mt-2 flex flex-wrap gap-x-5 gap-y-1 text-[12px]">
                        {parts.map((part) => (
                            <li key={part.key} className="flex items-center gap-1.5">
                                {part.problem
                                    ? <AlertTriangle size={11} aria-hidden="true"
                                        className={part.key === 'unanswered' ? 'text-rose-500' : 'text-amber-500'} />
                                    : <span className={`h-2 w-2 shrink-0 rounded-full ${AI_SHARE_TONES[part.key]}`} aria-hidden="true" />}
                                <span className="text-slate-600">{part.label}</span>
                                <span className="font-semibold tabular-nums text-slate-900">{formatShare(part)}</span>
                                <span className="tabular-nums text-slate-400">{formatCount(part.count)}</span>
                            </li>
                        ))}
                    </ul>
                </>
            ) : (
                <p className="mt-1 text-[12px] text-slate-400">За выбранный период клиенты не писали</p>
            )}
        </section>
    );
}

const errorText = (failure) => {
    const status = failure?.response?.status;
    if (status === 403) return 'Аналитика вам не открыта';
    return 'Не удалось загрузить аналитику';
};

export default function SyntonyOpAnalytics({ apiBaseUrl, withAccessTokenHeader, showToast }) {
    const headersRef = useRef(withAccessTokenHeader);
    useEffect(() => { headersRef.current = withAccessTokenHeader; }, [withAccessTokenHeader]);
    const [range, setRange] = useState(() => presetRange(30));
    const [data, setData] = useState(null);      // ответ сервера; null — идёт загрузка
    const [error, setError] = useState('');
    // С какого дня в базе есть переписка Syntony: календарь раньше дни не предлагает.
    const [dataFrom, setDataFrom] = useState('');
    const [query, setQuery] = useState('');
    const [group, setGroup] = useState(ALL_GROUP);
    const [sort, setSort] = useState({ key: 'dialogs', dir: 'desc' });
    const request = useRef(0);

    const load = useCallback((next) => {
        const id = request.current + 1;
        request.current = id;
        setData(null);
        setError('');
        axios.get(`${apiBaseUrl}/api/syntony/op_analytics`, {
            headers: headersRef.current ? headersRef.current() : {},
            params: { from: next.from || undefined, to: next.to || undefined },
        }).then((response) => {
            if (id !== request.current) return;
            setData(response.data || {});
            if (response.data?.dataFrom) setDataFrom(response.data.dataFrom);
        }).catch((failure) => {
            if (id !== request.current) return;
            setError(errorText(failure));
        });
    }, [apiBaseUrl]);

    // Первый заход — 30 дней; дальше период меняют пресеты и календарь.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    useEffect(() => { load(range); }, [load]);

    const pick = (next) => { setRange(next); load(next); };
    const preset = activePreset(range.from, range.to);

    const groups = useMemo(() => groupsOf(data), [data]);
    const activeGroup = groups.find((item) => item.key === group) || groups[0];
    const rows = useMemo(() => visibleRows(data?.items, { group, query, sort }), [data, group, query, sort]);
    const summary = activeGroup || {};

    const exportCsv = () => {
        if (!rows.length) return;
        const blob = new Blob([csvText(csvRows(rows))], { type: 'text/csv;charset=utf-8;' });
        if (saveBlob(blob, csvFileName(group, data?.from || range.from, data?.to || range.to))) {
            showToast?.(`Выгружено ${rows.length} строк`, 'success');
        }
    };

    // Период раньше данных Syntony подтянут к ним — говорим, с какого дня цифры.
    const dataNote = data && data.dataFrom && (data.clamped || !data.items?.length)
        ? `Переписка Syntony в iCORE — с ${formatDay(data.dataFrom)}`
        : '';
    const cell = (column) => `px-3 py-2.5 ${column.num ? 'text-right tabular-nums' : 'text-left'}`;

    return (
        <div className="flex h-full min-h-0 flex-col gap-3 overflow-y-auto bg-white px-4 py-4 sm:overflow-hidden sm:pl-8 sm:pr-6"
            data-testid="syntony-op-analytics">
            <div className="flex shrink-0 flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                    <IosSegmented
                        ariaLabel="Период"
                        value={preset?.key || ''}
                        options={PERIOD_PRESETS.map((item) => ({ value: item.key, label: item.label }))}
                        onChange={(key) => {
                            const item = PERIOD_PRESETS.find((entry) => entry.key === key);
                            if (item) pick(presetRange(item.days));
                        }}
                    />
                    <IosDateRangePicker
                        from={range.from}
                        to={range.to}
                        max={isoDay(new Date())}
                        min={dataFrom || undefined}
                        onChange={({ from, to }) => pick({ from, to })}
                    />
                </div>
                <div className="flex flex-wrap items-center gap-2">
                    <div className="relative">
                        <Search size={13} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" aria-hidden="true" />
                        <input
                            value={query}
                            onChange={(event) => setQuery(event.target.value)}
                            placeholder="Поиск менеджера…"
                            aria-label="Поиск менеджера"
                            className={`${iosInput} w-52 py-2 pl-8 text-[13px]`}
                        />
                    </div>
                    <button type="button" onClick={exportCsv} disabled={!rows.length}
                        className={`${iosBtnGhost} disabled:opacity-40`}>
                        <Download size={13} aria-hidden="true" /> Выгрузить
                    </button>
                    <button type="button" onClick={() => load(range)} className={iosBtnGhost}>
                        <RefreshCw size={13} aria-hidden="true" /> Обновить
                    </button>
                </div>
            </div>

            {/* Над группами: это про номера, а не про людей, и переключатель групп его не меняет. Старый
                сервер поля не присылает — карточки нет. */}
            {data?.aiShare && <AiShareCard share={data.aiShare} />}

            {/* Деление по направлениям — как в «Чатах ОП»: карточки сразу дают итоги групп и
                служат переключателем таблицы. */}
            {data && (
                // Колонки — от ширины: все группы в один ряд, пока помещаются, без одинокой карточки внизу.
                <div className="grid shrink-0 grid-cols-[repeat(auto-fit,minmax(150px,1fr))] gap-2">
                    {groups.map((item) => {
                        const active = item.key === activeGroup?.key;
                        return (
                            <button key={item.key} type="button" onClick={() => setGroup(item.key)}
                                aria-pressed={active}
                                className={`rounded-2xl px-3.5 py-2.5 text-left transition-all active:scale-[0.98] ${
                                    active ? 'bg-white shadow-[0_1px_3px_rgba(15,23,42,0.12)] ring-1 ring-blue-500/60'
                                        : 'bg-slate-100/80 hover:bg-slate-100'}`}>
                                <div className="flex items-baseline justify-between gap-2">
                                    <span className={`truncate text-[12.5px] font-semibold ${active ? 'text-slate-900' : 'text-slate-600'}`}>
                                        {item.label}
                                    </span>
                                    <span className="shrink-0 text-[11px] tabular-nums text-slate-400">{item.managers ?? 0} чел.</span>
                                </div>
                                <div className="mt-0.5 text-[17px] font-semibold tabular-nums text-slate-900">{item.chats ?? 0}</div>
                                <div className="text-[11px] tabular-nums text-slate-400">
                                    диалогов · ср. {formatDuration(item.avgResponseSecs)}
                                </div>
                            </button>
                        );
                    })}
                </div>
            )}

            {data === null && !error && (
                <div className={`${iosCard} flex shrink-0 items-center justify-center gap-2 py-12 text-[13px] text-slate-400`}>
                    <Loader2 size={15} className="animate-spin" aria-hidden="true" /> Загрузка…
                </div>
            )}
            {error && (
                <div className={`${iosCard} flex shrink-0 items-center justify-center gap-2 py-10 text-[13px] text-rose-500`} role="alert">
                    <AlertCircle size={15} aria-hidden="true" /> {error}
                </div>
            )}

            {data && (
                // Таблица прокручивается сама, шапка и «Итого» стоят на месте (как в «Чатах ОП»).
                // На телефоне прокручивается вся панель: высоты на внутреннюю прокрутку там нет.
                <div className={`${iosCard} shrink-0 overflow-x-auto sm:min-h-0 sm:shrink sm:overflow-auto`}>
                    <table className="w-full border-collapse text-[13px]">
                        <thead className="sticky top-0 z-10 bg-white/90 backdrop-blur-xl">
                            <tr className="border-b border-slate-200/70">
                                {COLUMNS.map((column) => (
                                    <th key={column.key} scope="col" title={column.title}
                                        aria-sort={sort.key === column.key ? (sort.dir === 'asc' ? 'ascending' : 'descending') : undefined}
                                        className={`${cell(column)} whitespace-nowrap text-[11px] font-semibold uppercase tracking-wider text-slate-500`}>
                                        <span className="inline-flex items-center gap-1">
                                            <button type="button" onClick={() => setSort((prev) => nextSort(prev, column.key))}
                                                className={`inline-flex items-center gap-1 uppercase tracking-wider transition hover:text-slate-800 ${column.num ? 'flex-row-reverse' : ''}`}>
                                                {column.label}
                                                <ArrowUpDown size={10} aria-hidden="true"
                                                    className={sort.key === column.key ? 'text-blue-500' : 'text-slate-300'} />
                                            </button>
                                            {column.hint && <InfoHint text={column.hint} side={column.num ? 'right' : 'left'} className="normal-case tracking-normal" />}
                                        </span>
                                    </th>
                                ))}
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100">
                            {rows.length === 0 && (
                                <tr>
                                    <td colSpan={COLUMNS.length} className="px-4 py-10 text-center text-[13px] text-slate-400">
                                        {query ? 'Никого не найдено'
                                            : group === ALL_GROUP
                                                ? 'За выбранный период ответов нет'
                                                : `За выбранный период в направлении «${activeGroup?.label}» ответов нет`}
                                    </td>
                                </tr>
                            )}
                            {rows.map((row) => (
                                <tr key={row.key} className="transition-colors hover:bg-slate-50/80">
                                    <td className="px-3 py-2">
                                        <div className="flex items-center gap-2.5">
                                            <Avatar name={row.name} muted={!row.linked} />
                                            <div className="min-w-0">
                                                <div className="flex items-center gap-1.5">
                                                    <span className="truncate font-semibold text-slate-900">{row.name}</span>
                                                    {/* Направление — только в общем списке: внутри группы оно у всех одно. */}
                                                    {group === ALL_GROUP && row.linked && row.directionName && (
                                                        <span className="shrink-0 rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-500">
                                                            {row.directionName}
                                                        </span>
                                                    )}
                                                </div>
                                                {!row.linked && (
                                                    <div className="text-[11px] text-amber-600">не найден среди операторов ОП</div>
                                                )}
                                            </div>
                                        </div>
                                    </td>
                                    <td className="px-3 py-2 text-right font-semibold tabular-nums text-slate-900">{row.dialogs}</td>
                                    <td className="px-3 py-2 text-right tabular-nums text-slate-600">{row.messages}</td>
                                    <td className="px-3 py-2 text-right font-medium tabular-nums text-slate-900">{formatDuration(row.avgResponseSecs)}</td>
                                    <td className="px-3 py-2 text-right tabular-nums text-slate-600">{formatDuration(row.medianResponseSecs)}</td>
                                    <td className="px-3 py-2 text-right tabular-nums text-slate-500">{row.answeredChats}</td>
                                    <td className="px-3 py-2 text-right tabular-nums text-slate-600">{formatHours(row.workedHours)}</td>
                                    <td className="px-3 py-2 text-right font-semibold tabular-nums text-slate-900">{formatRate(row.chatsPerHour)}</td>
                                    <td className="px-3 py-2 text-right tabular-nums text-slate-400">{formatActivity(row.lastMessageAt)}</td>
                                </tr>
                            ))}
                        </tbody>
                        {rows.length > 0 && (
                            <tfoot className="sticky bottom-0 bg-slate-50/90 backdrop-blur-xl">
                                <tr className="border-t border-slate-200/70 text-[12.5px] font-semibold text-slate-600">
                                    {/* Итог считает сервер по сырым значениям: он про всю группу,
                                        и поиск по имени его не сужает. */}
                                    <td className="px-3 py-2.5">
                                        Итого{group === ALL_GROUP ? '' : ` · ${activeGroup?.label}`}
                                        {query && <span className="font-normal text-slate-400"> (без учёта поиска)</span>}
                                    </td>
                                    <td className="px-3 py-2.5 text-right tabular-nums">{summary.chats ?? 0}</td>
                                    <td className="px-3 py-2.5 text-right tabular-nums">{summary.messages ?? 0}</td>
                                    <td className="px-3 py-2.5 text-right tabular-nums">{formatDuration(summary.avgResponseSecs)}</td>
                                    <td className="px-3 py-2.5 text-right tabular-nums">{formatDuration(summary.medianResponseSecs)}</td>
                                    <td className="px-3 py-2.5 text-right tabular-nums">{summary.answeredChats ?? 0}</td>
                                    <td className="px-3 py-2.5 text-right tabular-nums">{formatHours(summary.workedHours)}</td>
                                    <td className="px-3 py-2.5 text-right tabular-nums">{formatRate(summary.chatsPerHour)}</td>
                                    <td />
                                </tr>
                            </tfoot>
                        )}
                    </table>
                </div>
            )}

            {dataNote && <p className="shrink-0 px-1 text-[11.5px] text-slate-500">{dataNote}</p>}
        </div>
    );
}
