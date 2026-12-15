import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import {
    Download, ExternalLink, FileSpreadsheet, Filter, Loader2, PhoneIncoming, PhoneMissed,
    PhoneOff, PhoneOutgoing, PlugZap, RefreshCw, Search, X,
} from 'lucide-react';

import {
    APPLE_FONT, iosBtnGhost, iosBtnPrimary, iosBtnSecondary, iosCard, iosGroupLabel,
    iosInput, IosModal, IosPager, IosSegmented,
} from '../ui/ios';
import CustomSelect from '../ui/CustomSelect';
import { IosDateRangePicker, isoDate, rangeLabel } from '../ui/DateRangePicker';
import {
    amoAnsweredNote, amoMark, hms, hours, lineCaption, missedFilterShown, missedHint, operatorNote,
    percent, prettyPhone, reportParams,
    REPORTS, reportState, resultTone, ringSeconds, seconds, shortDay, shortTime, silence,
    splitCallType, TYPE_IN_BEFORE_QUEUE, TYPE_IN_SHORT_DROP,
} from './touchMeta';
import { RecordingButton, RecordingModal, RecordingPlayer, useCallRecording } from './CallRecording';
import DealsView from './DealsView';
import LivePanel, { CallButton, usePbxLive } from './LivePanel';
import { RECORDING_PARAM, recordingFromSearch } from './recordingRules';

/* Раздел «Касания» — звонки отдела продаж из CDR АТС FreePBX.
 *
 * Экран подчинён одному действию: выбрать период и получить по нему файл.
 * Поэтому период стоит первым и всегда виден, а всё остальное — фильтры,
 * разрезы, таблица — под ним и по требованию.
 *
 * ПОЧЕМУ ЗДЕСЬ ЕСТЬ ПОЛОСА ПРОГРЕССА. Сутки отдела продаж — это около 23 тысяч
 * строк на станции, и первый заход за новым периодом их выкачивает: месяц идёт
 * минутами. Молчащая кнопка «Выгрузить» на пять минут — это сломанная кнопка,
 * поэтому раздел честно показывает «сутки 12 из 31» и разрешает уйти: работа
 * идёт на сервере, выкачанное остаётся в базе, и второй заход за тот же период
 * мгновенный.
 *
 * ПОЧЕМУ ТАБЛИЦА, А НЕ ТОЛЬКО КНОПКА. Раз данные всё равно легли в базу, экран
 * показывает то же, что уедет в файл. Расхождение между экраном и выгрузкой —
 * самый дорогой сорт расхождения: его замечают уже в переписке с заказчиком.
 */

const POLL_MS = 3000;
const SEARCH_DEBOUNCE_MS = 350;
const PAGE_SIZE = 50;

const errText = (error, fallback) => (
    error?.response?.data?.error || error?.message || fallback);

const dayShift = (days) => isoDate(new Date(Date.now() - days * 864e5));

const monthRange = (offset) => {
    const now = new Date();
    const first = new Date(now.getFullYear(), now.getMonth() - offset, 1);
    const last = new Date(now.getFullYear(), now.getMonth() - offset + 1, 0);
    const today = isoDate(now);
    const to = isoDate(last);
    return { from: isoDate(first), to: to > today ? today : to };
};

/* Пресеты объявлены МОДУЛЬНОЙ константой: инлайновый литерал — это новый массив
 * на каждый рендер, а он уходит пропсом в пикер. */
const DATE_PRESETS = [
    { label: 'Сегодня', range: () => ({ from: dayShift(0), to: dayShift(0) }) },
    { label: 'Вчера', range: () => ({ from: dayShift(1), to: dayShift(1) }) },
    { label: '7 дней', range: () => ({ from: dayShift(6), to: dayShift(0) }) },
    { label: '30 дней', range: () => ({ from: dayShift(29), to: dayShift(0) }) },
    { label: 'Этот месяц', range: () => monthRange(0) },
    { label: 'Прошлый месяц', range: () => monthRange(1) },
];

const TYPE_SEGMENTS = [
    { value: '', label: 'Все' },
    { value: 'Исходящий', label: 'Исходящие', icon: <PhoneOutgoing size={13} /> },
    { value: 'Входящий', label: 'Входящие', icon: <PhoneIncoming size={13} /> },
    { value: 'Входящий (не приняли)', label: 'Не приняли', icon: <PhoneMissed size={13} /> },
    /* Короткий сброс (IC-377): дошёл до очереди и положил трубку раньше 5 секунд — непринятым
       не считается, поэтому в «Не приняли» его нет, а найти его можно здесь. */
    { value: TYPE_IN_SHORT_DROP, label: 'Сброс до 5 с', icon: <PhoneMissed size={13} /> },
    { value: TYPE_IN_BEFORE_QUEUE, label: 'До очереди', icon: <PhoneOff size={13} /> },
];

const TABS = [
    { value: 'touches', label: 'Касания' },
    { value: 'operators', label: 'Операторы' },
    { value: 'daily', label: 'По дням' },
];

/* Два режима раздела. «Звонки» — единица строки звонок; «Сделки» — запись
   источника (сделка amoCRM, лид «Потока», водитель «Платного найма») и все её
   звонки. Один и тот же раздел, а не два: аудитория и права одни, а вопрос
   «позвонили ли по заявке» — продолжение вопроса «кто и сколько звонил». */
const MODES = [
    { value: 'calls', label: 'Звонки' },
    { value: 'deals', label: 'Сделки' },
];

const EMPTY_FILTERS = { result: '', ext: '', queue: '', park: '', talkedOnly: false, amoOnly: false };

/* Метка робота пропущенных (задача #291, SALES-4): «в amoCRM» ссылкой на сделку, «в Syntony»
   текстом (номера заявки Syntony не отдаёт — ссылаться не на что) или «не передан», если CRM
   её не приняла. Одна на таблицу и карточку телефона — чтобы подписи не разъехались. */
const AmoMark = ({ touch }) => {
    const mark = amoMark(touch);
    if (!mark) return null;
    if (mark.kind === 'error') {
        return (
            <div className="mt-1 text-[11.5px] font-medium text-rose-600" title={mark.title}>
                {mark.label}
            </div>
        );
    }
    if (!mark.href) {
        return (
            <div className="mt-1 text-[11.5px] font-medium text-slate-500" title={mark.title}>
                {mark.label}
            </div>
        );
    }
    return (
        <a href={mark.href} target="_blank" rel="noreferrer" title={mark.title}
           className="mt-1 inline-flex items-center gap-1 text-[11.5px] font-medium text-blue-600 hover:underline">
            {mark.label} <ExternalLink size={11} />
        </a>
    );
};

const Metric = ({ label, value, hint }) => (
    <div className={`${iosCard} px-3.5 py-3`}>
        <div className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">{label}</div>
        <div className="mt-1 text-[21px] font-semibold tabular-nums leading-none text-slate-900">{value}</div>
        {hint ? <div className="mt-1 text-[11.5px] text-slate-400">{hint}</div> : null}
    </div>
);

/* wrap — заголовок, который длиннее своих значений («Ожид. в очереди» над «41 с»),
   переносится на две строки, а не распирает колонку. */
const Th = ({ children, className = '', wrap = false }) => (
    <th className={`${wrap ? 'whitespace-normal leading-tight' : 'whitespace-nowrap'} px-2.5 py-2 text-left text-[11.5px] font-semibold uppercase tracking-wider text-slate-500 ${className}`}>
        {children}
    </th>
);

/* title пробрасывается в ячейку: без него подсказки у «IVR», «Ожид. в очереди» и
   «Линии» молча терялись — проп принимался и никуда не шёл. */
const Td = ({ children, className = '', title }) => (
    <td title={title} className={`px-2.5 py-2 align-middle text-[13px] text-slate-700 ${className}`}>{children}</td>
);

export default function TouchesView({ apiBaseUrl, withAccessTokenHeader, showToast }) {
    const headers = useCallback(
        () => (withAccessTokenHeader ? withAccessTokenHeader() : {}),
        [withAccessTokenHeader],
    );
    const base = `${apiBaseUrl}/api/cdr`;

    /* showToast приходит новой функцией на каждый рендер родителя. В зависимостях
       эффекта это означало бы перезапрос данных при каждом чужом рендере, поэтому
       держим его в ref — тот же приём, что в остальных разделах. */
    const toastRef = useRef(showToast);
    toastRef.current = showToast;

    const [mode, setMode] = useState('calls');
    const [range, setRange] = useState(() => ({ from: dayShift(6), to: dayShift(0) }));
    const [callType, setCallType] = useState('');
    const [filters, setFilters] = useState(EMPTY_FILTERS);
    const [filtersOpen, setFiltersOpen] = useState(false);
    const [phoneInput, setPhoneInput] = useState('');
    const [phone, setPhone] = useState('');
    const [page, setPage] = useState(1);
    const [tab, setTab] = useState('touches');

    /* Смена любого фильтра возвращает на первую страницу — и делает это В ТОМ ЖЕ
       обновлении состояния, а не эффектом следом. Эффектом получалось два
       запроса: сперва со старой страницей (её результат успевал отрисоваться),
       потом с первой. */
    const applyRange = (next) => {
        setRange({ from: next.from || next.to, to: next.to || next.from });
        setPage(1);
    };
    const applyCallType = (value) => { setCallType(value); setPage(1); };
    const applyFilters = (updater) => { setFilters(updater); setPage(1); };
    const resetFilters = () => {
        setFilters(EMPTY_FILTERS);
        setCallType('');
        setPhoneInput('');
        setPhone('');
        setPage(1);
    };

    const [meta, setMeta] = useState(null);
    const [data, setData] = useState(null);
    const [stats, setStats] = useState(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState(null);
    /* Окно «Отчёты» и ключ отчёта, который сейчас собирается ('' — ни один). Ключ, а не
       флаг: в окне два отчёта, и «Готовим…» должно гореть на том, который нажали. */
    const [reportsOpen, setReportsOpen] = useState(false);
    const [downloading, setDownloading] = useState('');

    const poll = useRef(null);

    /* Живые звонки станции и click-to-call — коннектор АТС (/api/pbx). Опрос идёт только в
       режиме «Звонки»; раздел без коннектора работает как раньше, панель просто не рисуется. */
    const pbx = usePbxLive(apiBaseUrl, headers, mode === 'calls', showToast);

    /* Запись звонка играет прямо здесь (CallRecording.jsx): в таблице — под своей строкой, а по
       ссылке из файла Excel (?view=touches&rec=…) — своим окном: того звонка может не быть в
       периоде, который сейчас на экране. Это два плеера, чтобы один разговор не звучал дважды. */
    const recording = useCallRecording({ apiBaseUrl, headers });
    const linked = useCallRecording({ apiBaseUrl, headers });
    useEffect(() => {
        const linkedid = recordingFromSearch(window.location.search);
        if (linkedid) linked.open(linkedid);
        // Ссылка читается один раз — при входе в раздел.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, []);
    const closeLinked = () => {
        linked.close();
        // Метка своё отработала: обновление страницы не должно открывать запись снова.
        const url = new URL(window.location.href);
        url.searchParams.delete(RECORDING_PARAM);
        window.history.replaceState(window.history.state, '', url);
    };

    useEffect(() => {
        let alive = true;
        axios.get(`${base}/meta`, { headers: headers() })
            .then((response) => { if (alive) setMeta(response.data); })
            .catch(() => { /* раздел работает и без меты: она только подписи */ });
        return () => { alive = false; };
    }, [base, headers]);

    /* Задержка поиска по телефону. Зависимость только от значения поля: положи
       сюда нестабильный колбэк — таймер сбрасывался бы на каждом рендере и
       запрос не уходил бы вовсе. */
    useEffect(() => {
        const timer = setTimeout(() => {
            setPhone(phoneInput.replace(/\D/g, ''));
            setPage(1);
        }, SEARCH_DEBOUNCE_MS);
        return () => clearTimeout(timer);
    }, [phoneInput]);

    const query = useMemo(() => {
        const params = {
            date_from: range.from,
            date_to: range.to,
            page,
            page_size: PAGE_SIZE,
        };
        if (callType) params.call_type = callType;
        if (filters.result) params.result = filters.result;
        if (filters.ext) params.ext = filters.ext;
        if (filters.queue) params.queue = filters.queue;
        if (filters.park) params.park = filters.park;
        if (filters.talkedOnly) params.talked_only = 1;
        if (filters.amoOnly) params.amo = 1;
        if (phone) params.phone = phone;
        return params;
    }, [range.from, range.to, page, callType, filters, phone]);

    /* Другая страница, фильтр или вкладка — плеер закрывается: его строки на экране больше нет,
       а с возвратом на неё запись заиграла бы сама. */
    const closeRecording = recording.close;
    useEffect(() => { closeRecording(); }, [closeRecording, query, tab, mode]);

    const load = useCallback((withSync) => {
        setError(null);
        return axios.get(`${base}/period`, {
            headers: headers(),
            params: { ...query, sync: withSync ? 1 : 0 },
        })
            .then((response) => setData(response.data))
            .catch((exc) => setError(errText(exc, 'Не удалось загрузить касания')))
            .finally(() => setLoading(false));
    }, [base, headers, query]);

    /* Первый заход за период сам ставит недостающие сутки в очередь: человек
       пришёл за данными, а не за кнопкой «а теперь загрузите их». В режиме
       «Сделки» этим занимается его собственный экран — здесь не грузим ничего. */
    useEffect(() => {
        if (mode !== 'calls') return;
        setLoading(true);
        load(true);
    }, [load, mode]);

    const pending = mode === 'calls' ? (data?.coverage?.pending || 0) : 0;

    // Пока сутки выкачиваются — подтягиваем прогресс; закончилось — опрос
    // прекращается сам. Синхронизацию при этом не перезапускаем: очередь на
    // сервере уже стоит, и второй запрос только добавил бы ей работы.
    useEffect(() => {
        clearInterval(poll.current);
        if (pending > 0) poll.current = setInterval(() => load(false), POLL_MS);
        return () => clearInterval(poll.current);
    }, [pending, load]);

    // Разрезы по операторам и дням тянем отдельно и только когда их смотрят:
    // это два GROUP BY по всему периоду, и на каждом опросе прогресса они были
    // бы лишней работой базы.
    useEffect(() => {
        /* Ждать полного периода нельзя: сегодняшние сутки дочитываются весь день,
           и на этом вкладки не грузились бы вовсе. Показываем по тому, что есть. */
        if (tab === 'touches' || mode !== 'calls') return undefined;
        let alive = true;
        const { page: _p, page_size: _s, ...rest } = query;
        axios.get(`${base}/stats`, { headers: headers(), params: rest })
            .then((response) => { if (alive) setStats(response.data); })
            .catch(() => { if (alive) setStats(null); });
        return () => { alive = false; };
    }, [base, headers, query, tab]);



    const resync = () => {
        axios.post(`${base}/sync`, null, {
            headers: headers(),
            params: { date_from: range.from, date_to: range.to, force: 1 },
        })
            .then(() => load(false))
            .catch((exc) => toastRef.current?.(
                errText(exc, 'Не удалось обновить данные со станции'), 'error'));
    };

    /* Любой отчёт раздела — файл за период, выбранный на экране (REPORTS в touchMeta). */
    const downloadReport = (report) => {
        setDownloading(report.key);
        axios.get(`${base}${report.path}`, {
            headers: headers(), params: reportParams(report, query), responseType: 'blob',
        })
            .then((response) => {
                const url = URL.createObjectURL(response.data);
                const link = document.createElement('a');
                link.href = url;
                link.download = report.fileName(range.from, range.to);
                document.body.appendChild(link);
                link.click();
                link.remove();
                URL.revokeObjectURL(url);
            })
            .catch(async (exc) => {
                // Ошибку сервер прислал JSON-ом, а мы просили blob — разворачиваем.
                let message = `Не удалось собрать отчёт «${report.title}»`;
                try {
                    const text = await exc?.response?.data?.text?.();
                    message = JSON.parse(text || '{}').error || message;
                } catch (_) { /* пусто — останется общая фраза */ }
                toastRef.current?.(message, 'error');
            })
            .finally(() => setDownloading(''));
    };

    const summary = data?.summary || {};
    const coverage = data?.coverage || {};
    const touches = data?.touches || [];
    const total = data?.total || 0;
    const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
    const activeFilters = [
        /* Тип звонка выбирается сегментами над таблицей, а не в панели фильтров,
           но фильтром быть от этого не перестаёт: без него счётчик «Фильтры · N»
           врал, а «сбросить» его не снимал. */
        callType && { key: 'callType', label: callType },
        filters.park && { key: 'park', label: filters.park },
        filters.result && { key: 'result', label: filters.result },
        filters.ext && { key: 'ext', label: `Номер ${filters.ext}` },
        filters.queue && { key: 'queue', label: `Очередь ${filters.queue}` },
        filters.talkedOnly && { key: 'talkedOnly', label: 'Только разговоры' },
        filters.amoOnly && { key: 'amoOnly', label: 'Переданы в CRM' },
        phone && { key: 'phone', label: `Телефон …${phone.slice(-4)}` },
    ].filter(Boolean);

    const dropFilter = (key) => {
        if (key === 'phone') { setPhoneInput(''); setPhone(''); setPage(1); return; }
        if (key === 'callType') { applyCallType(''); return; }
        applyFilters((prev) => ({
            ...prev, [key]: key === 'talkedOnly' || key === 'amoOnly' ? false : '',
        }));
    };

    const resultOptions = useMemo(() => [
        { value: '', label: 'Любой результат' },
        ...(data?.filter_values?.results || []).map((value) => ({ value, label: value })),
    ], [data]);

    const queueOptions = useMemo(() => [
        { value: '', label: 'Любая очередь' },
        ...(data?.filter_values?.queues || []).map((value) => ({ value, label: value })),
    ], [data]);

    const parkOptions = useMemo(() => [
        { value: '', label: 'Любой парк' },
        ...(data?.filter_values?.parks || []).map((value) => ({ value, label: value })),
    ], [data]);

    /* Состояние моста берём из ответа периода, а не из меты: мета грузится один
       раз при входе, а мост может отвалиться, пока человек смотрит на экран. */
    const bridge = coverage.bridge || meta?.bridge || null;
    const bridgeDown = bridge && !bridge.connected;

    /* Фильтр «переданные в CRM» — только там, где он может что-то найти (missedFilterShown). */
    const amoFilterShown = missedFilterShown(meta, summary, filters);

    return (
        /* Раздел тянется до 1480px: на 1240 таблица из десяти колонок упиралась в край
           и давала прокрутку даже на широком мониторе. */
        <div className="mx-auto w-full max-w-[1480px] px-3 py-4 sm:px-5 sm:py-6"
             style={{ fontFamily: APPLE_FONT }}>
            <header className="flex flex-col gap-3 sm:flex-row sm:items-center">
                <div className="min-w-0 sm:flex-1">
                    <h1 className="text-[19px] font-semibold leading-tight text-slate-900">Касания</h1>
                    <p className="mt-0.5 text-[12.5px] text-slate-500">
                        {mode === 'calls'
                            ? 'Звонки отдела продаж из CDR АТС: кто звонил, чем закончилось, сколько говорили — и запись разговора.'
                            : 'Сделки, лиды и водители — и все звонки отдела продаж по каждому: позвонили ли, с какой попытки дозвонились и кто.'}
                    </p>
                </div>
                <div className="flex shrink-0 items-center gap-2">
                    <IosSegmented value={mode} options={MODES} onChange={setMode} ariaLabel="Режим раздела" />
                    {mode === 'calls' ? (
                        <>
                            <button type="button" className={iosBtnGhost} onClick={resync}
                                    disabled={pending > 0}
                                    title="Перечитать период со станции — если там дописали звонки задним числом">
                                <RefreshCw size={14} className={pending > 0 ? 'animate-spin' : ''} />
                            </button>
                            {/* Одна кнопка на все файлы раздела: отчётов больше одного, и
                                что в каком — сказано в окне, а не на кнопке. */}
                            <button type="button" className={`${iosBtnPrimary} flex-1 sm:flex-none`}
                                    onClick={() => setReportsOpen(true)}>
                                <FileSpreadsheet size={15} />
                                Отчёты
                            </button>
                        </>
                    ) : null}
                </div>
            </header>

            {mode === 'deals' ? (
                <DealsView apiBaseUrl={apiBaseUrl} withAccessTokenHeader={withAccessTokenHeader}
                           showToast={showToast} presets={DATE_PRESETS}
                           today={meta?.today || isoDate(new Date())} />
            ) : (
            <>
            {bridgeDown ? (
                <div className="mt-4 flex items-start gap-2 rounded-2xl bg-amber-50 px-4 py-3 text-[13px] text-amber-800 ring-1 ring-amber-100">
                    <PlugZap size={16} className="mt-0.5 shrink-0" />
                    <span>
                        {/* Разделяем «никогда не приходил» и «замолчал»: это разные
                            поломки, и чинят их разные люди. */}
                        {bridge.last_seen_at ? (
                            <>
                                Мост в корпоративной сети молчит {silence(bridge.silent_minutes)}.
                                Новые сутки не приедут — показываем то, что уже в базе.
                                {bridge.hostname ? ` Последний раз выходил на связь с ${bridge.hostname}.` : ''}
                            </>
                        ) : (
                            <>
                                Мост ещё ни разу не выходил на связь. Станция стоит в
                                корпоративной сети, и данные приносит служба оттуда —
                                пока её не подняли, раздел показывает пустой период.
                            </>
                        )}
                        {bridge.last_error ? (
                            <span className="mt-1 block text-[12.5px] text-amber-700">
                                Последняя ошибка: {bridge.last_error}
                            </span>
                        ) : null}
                    </span>
                </div>
            ) : null}

            {/* Период и поиск — одной полосой: с них начинается работа с разделом. */}
            <section className="mt-4 flex flex-col gap-2.5 sm:flex-row sm:items-center">
                <IosDateRangePicker
                    from={range.from} to={range.to}
                    max={meta?.today || isoDate(new Date())}
                    presets={DATE_PRESETS}
                    onChange={applyRange}
                />
                <div className="relative sm:flex-1">
                    <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                    <input
                        type="search" className={`${iosInput} pl-9`} value={phoneInput}
                        onChange={(event) => setPhoneInput(event.target.value)}
                        placeholder="Телефон клиента — хватит последних цифр" />
                </div>
                <button type="button" onClick={() => setFiltersOpen((open) => !open)}
                        className={`${activeFilters.length ? iosBtnPrimary : iosBtnSecondary} shrink-0`}>
                    <Filter size={14} />
                    Фильтры{activeFilters.length ? ` · ${activeFilters.length}` : ''}
                </button>
            </section>

            {filtersOpen ? (
                <section className={`${iosCard} mt-3 grid gap-3 p-3.5 sm:grid-cols-2 lg:grid-cols-5`}>
                    <label className="block space-y-1.5">
                        <span className={iosGroupLabel}>Таксопарк</span>
                        <CustomSelect variant="ios" value={filters.park} options={parkOptions}
                                      onChange={(value) => applyFilters((prev) => ({ ...prev, park: value }))} />
                    </label>
                    <label className="block space-y-1.5">
                        <span className={iosGroupLabel}>Результат</span>
                        <CustomSelect variant="ios" value={filters.result} options={resultOptions}
                                      onChange={(value) => applyFilters((prev) => ({ ...prev, result: value }))} />
                    </label>
                    <label className="block space-y-1.5">
                        <span className={iosGroupLabel}>Внутренний номер</span>
                        <input className={iosInput} value={filters.ext} inputMode="numeric"
                               placeholder="например 6474"
                               onChange={(event) => applyFilters((prev) => ({
                                   ...prev, ext: event.target.value.replace(/\D/g, '').slice(0, 6),
                               }))} />
                    </label>
                    <label className="block space-y-1.5">
                        <span className={iosGroupLabel}>Очередь</span>
                        <CustomSelect variant="ios" value={filters.queue} options={queueOptions}
                                      onChange={(value) => applyFilters((prev) => ({ ...prev, queue: value }))} />
                    </label>
                    <div className="flex flex-col justify-end gap-2 pb-1">
                        <label className="flex items-center gap-2">
                            <input type="checkbox" checked={filters.talkedOnly}
                                   className="h-4 w-4 rounded border-slate-300 text-blue-600 focus:ring-blue-500/70"
                                   onChange={(event) => applyFilters((prev) => ({
                                       ...prev, talkedOnly: event.target.checked,
                                   }))} />
                            <span className="text-[13px] text-slate-700">Только состоявшиеся разговоры</span>
                        </label>
                        {amoFilterShown ? (
                            <label className="flex items-center gap-2">
                                <input type="checkbox" checked={filters.amoOnly}
                                       className="h-4 w-4 rounded border-slate-300 text-blue-600 focus:ring-blue-500/70"
                                       onChange={(event) => applyFilters((prev) => ({
                                           ...prev, amoOnly: event.target.checked,
                                       }))} />
                                <span className="text-[13px] text-slate-700">Только переданные в CRM</span>
                            </label>
                        ) : null}
                    </div>
                </section>
            ) : null}

            {activeFilters.length ? (
                <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
                    {activeFilters.map((chip) => (
                        <button key={chip.key} type="button" onClick={() => dropFilter(chip.key)}
                                className="inline-flex items-center gap-1 rounded-full bg-white px-2.5 py-1 text-[12.5px] text-slate-700 ring-1 ring-slate-200/80 transition hover:bg-slate-50">
                            {chip.label}
                            <X size={12} className="text-slate-400" />
                        </button>
                    ))}
                    <button type="button" onClick={resetFilters}
                            className="px-1.5 text-[12.5px] font-medium text-slate-500 hover:text-slate-800">
                        сбросить
                    </button>
                </div>
            ) : null}

            <LivePanel pbx={pbx} />

            {pending > 0 && !bridgeDown ? (
                <SyncProgress coverage={coverage} range={range} />
            ) : null}

            {coverage.errors?.length ? (
                <div className="mt-3 rounded-2xl bg-rose-50 px-4 py-3 text-[13px] text-rose-700 ring-1 ring-rose-100">
                    Станция не отдала {coverage.errors.length}&nbsp;сут.:{' '}
                    {coverage.errors.slice(0, 3).map((row) => shortDay(row.day)).join(', ')}
                    {coverage.errors.length > 3 ? '…' : ''}. Нажмите «обновить» — попробуем ещё раз.
                </div>
            ) : null}

            {error ? (
                <div className={`${iosCard} mt-3 flex items-center gap-2 px-4 py-3 text-[13px] text-amber-700`}>
                    {error}
                    <button type="button" className="font-semibold text-amber-800 underline"
                            onClick={() => load(false)}>Повторить</button>
                </div>
            ) : null}

            {data ? (
            <section className="mt-4 grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-6">
                {/* Не дошедшие до очереди — строки таблицы, но не касания: оператору они
                    не поступали. Поэтому числом рядом, а не внутри «Касаний». */}
                <Metric label="Касаний" value={(summary.total || 0).toLocaleString('ru-RU')}
                        hint={summary.before_queue
                            ? `ещё ${summary.before_queue.toLocaleString('ru-RU')} не дошли до очереди`
                            : null} />
                <Metric label="Разговоров" value={(summary.talks || 0).toLocaleString('ru-RU')}
                        hint={`${percent(summary.talks || 0, summary.total || 0)}% дозваниваемость`} />
                <Metric label="Время разговоров" value={`${hours(summary.talk_seconds)} ч`} />
                <Metric label="Исходящих" value={(summary.outgoing || 0).toLocaleString('ru-RU')} />
                <Metric label="Входящих" value={(summary.incoming || 0).toLocaleString('ru-RU')}
                        hint={missedHint(summary)} />
                <Metric label="Клиентов" value={(summary.phones || 0).toLocaleString('ru-RU')}
                        hint={`${summary.operators || 0} внутр. номеров`} />
            </section>
            ) : null}

            <div className="mt-4 flex flex-col gap-2.5 sm:flex-row sm:items-center sm:justify-between">
                <IosSegmented value={tab} options={TABS} onChange={setTab} ariaLabel="Что показывать" />
                {tab === 'touches' ? (
                    /* Шесть сегментов на телефоне в ширину не помещаются — прокрутка, а не перенос. */
                    <div className="-mx-1 max-w-full overflow-x-auto px-1">
                        <IosSegmented value={callType} options={TYPE_SEGMENTS} onChange={applyCallType}
                                      ariaLabel="Тип звонка" />
                    </div>
                ) : null}
            </div>

            {loading && !data ? (
                <div className={`${iosCard} mt-3 flex items-center justify-center gap-2 px-4 py-10 text-[13px] text-slate-400`}>
                    <Loader2 size={15} className="animate-spin" /> считаем…
                </div>
            ) : null}

            {tab === 'touches' && data ? (
                <TouchesTable touches={touches} total={total} page={page} pageCount={pageCount}
                              onPage={setPage} pbx={pbx} recording={recording} />
            ) : null}
            {tab === 'operators' && data ? <OperatorsTable rows={stats?.operators || []} /> : null}
            {tab === 'daily' && data ? <DailyTable rows={stats?.daily || []} /> : null}

            <p className="mt-4 px-1 text-[11.5px] leading-relaxed text-slate-400">
                Касание — это один вызов, а не строка CDR: плечи склеены по linkedid.
                «IVR» — сколько человек слушал приветствие или меню до очереди, «Ожид. в очереди» —
                от входа в очередь до ответа оператора (у потерянных — до отбоя). Прочерк значит,
                что станция этой величины не назвала, а не ноль секунд.
                «Линия» — номер парка: у входящего его набрал клиент, у исходящего с него
                позвонили; под номером — таксопарк и очередь звонка.
                «Не дошёл до очереди» — клиент положил трубку на приветствии: строка есть,
                но в «Касаний», «Операторы», «По дням» и «Сделки» такие звонки не входят.
                «В amoCRM» и «в Syntony» — непринятый звонок передан на перезвон: через минуту
                после звонка клиент так и не дозвонился. У Syntony без ссылки — номера заявки
                она не отдаёт; заявку там находят по тегу «Пропущенный входящий».
                Запись есть у звонков с разговором; сделанные до 11.12.2026 остались на прежней АТС
                и открываются не все.
                {meta?.cached_from ? ` В базе уже есть данные с ${shortDay(meta.cached_from)}.` : ''}
            </p>

            <ReportsModal open={reportsOpen} onClose={() => setReportsOpen(false)}
                          range={range} total={total} filtersCount={activeFilters.length}
                          downloading={downloading} onDownload={downloadReport} />
            </>
            )}

            <RecordingModal recording={linked} onClose={closeLinked} />
        </div>
    );
}

/* Окно «Отчёты»: файлы раздела списком, у каждого — что в нём. Период не выбирается
   заново, а назван в шапке: он уже выбран на экране, и второй пикер рядом с первым
   заставлял бы гадать, какой из двух уйдёт в файл. */
export function ReportsModal({ open, onClose, range, total, filtersCount, downloading, onDownload }) {
    return (
        <IosModal open={open} onClose={onClose} title="Отчёты" maxWidth="max-w-xl"
                  subtitle={`Период: ${rangeLabel(range.from, range.to)}`}>
            <ul className={`${iosCard} overflow-hidden`}>
                {REPORTS.map((report) => {
                    const state = reportState(report, { total, filtersCount });
                    const busy = downloading === report.key;
                    return (
                        <li key={report.key}
                            className="flex flex-col gap-3 border-b border-slate-100 px-4 py-3.5 last:border-0 sm:flex-row sm:items-center sm:gap-4">
                            <div className="min-w-0 flex-1">
                                <div className="text-[14px] font-semibold text-slate-900">{report.title}</div>
                                <p className="mt-0.5 text-[12.5px] leading-relaxed text-slate-500">{report.text}</p>
                                {state.note ? (
                                    <p className="mt-1 text-[12px] text-slate-400">{state.note}</p>
                                ) : null}
                            </div>
                            {/* Пока собирается один файл, второй не начать: оба читают период
                                целиком, и два запроса разом только удлинили бы оба. */}
                            <button type="button" className={`${iosBtnSecondary} shrink-0`}
                                    onClick={() => onDownload(report)}
                                    disabled={state.disabled || Boolean(downloading)}>
                                {busy ? <Loader2 size={15} className="animate-spin" /> : <Download size={15} />}
                                {busy ? 'Готовим…' : 'Скачать'}
                            </button>
                        </li>
                    );
                })}
            </ul>
        </IosModal>
    );
}

/* Прогресс выкачки. Показывает сутки, а не проценты «вообще»: сутки — это то,
   чем измеряется работа, и по ним видно, сколько ещё ждать. */
function SyncProgress({ coverage, range }) {
    const done = coverage.days_total - coverage.days_missing;
    return (
        <section className={`${iosCard} mt-3 px-4 py-3`}>
            <div className="flex items-center gap-2 text-[13px] text-slate-700">
                <Loader2 size={15} className="shrink-0 animate-spin text-blue-500" />
                <span className="min-w-0">
                    Мост забирает со станции {rangeLabel(range.from, range.to)}: сутки{' '}
                    <b className="tabular-nums">{Math.max(done, 0)}</b> из{' '}
                    <b className="tabular-nums">{coverage.days_total}</b>
                    {coverage.rows_fetched
                        ? ` · прочитано ${coverage.rows_fetched.toLocaleString('ru-RU')} строк CDR`
                        : ''}
                </span>
            </div>
            <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-slate-100">
                <div className="h-full rounded-full bg-blue-500 transition-all duration-500"
                     style={{ width: `${Math.max(4, coverage.percent || 0)}%` }} />
            </div>
            <p className="mt-1.5 text-[11.5px] text-slate-400">
                Страницу можно закрыть — сутки забирает служба в корпоративной сети,
                а забранное остаётся в базе: второй заход за этот период мгновенный.
            </p>
        </section>
    );
}

function TouchesTable({ touches, total, page, pageCount, onPage, pbx, recording }) {
    if (!touches.length) {
        return (
            <div className={`${iosCard} mt-3 px-4 py-10 text-center text-[13px] text-slate-500`}>
                За этот период под фильтры ничего не попало.
            </div>
        );
    }
    return (
        <>
            <div className={`${iosCard} mt-3 hidden overflow-x-auto md:block`}>
                <table className="w-full min-w-[1080px] border-collapse">
                    <thead className="bg-slate-50">
                        <tr>
                            <Th>Когда</Th>
                            <Th>Клиент</Th>
                            <Th>Оператор</Th>
                            <Th>Тип</Th>
                            <Th>Результат</Th>
                            <Th className="text-right">Разговор</Th>
                            <Th className="text-right">IVR</Th>
                            <Th className="text-right" wrap>Ожид. в очереди</Th>
                            <Th>Линия</Th>
                            <Th>Запись</Th>
                        </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                        {touches.map((touch) => (
                            <React.Fragment key={`${touch.linkedid}-${touch.phone}`}>
                            <tr className="hover:bg-slate-50/70">
                                <Td className="whitespace-nowrap tabular-nums">
                                    <span className="text-slate-500">{shortDay(touch.started_at)}</span>{' '}
                                    {shortTime(touch.started_at)}
                                    {/* Момент ответа — второй строкой, как подписи в соседних
                                        ячейках: в одной строке он прибавлял колонке 60px. */}
                                    {touch.answered_at ? (
                                        <div className="text-[11.5px] text-slate-400"
                                             title="Начало плеча, на котором состоялся разговор — момент, когда вызов дошёл до оператора">
                                            → {shortTime(touch.answered_at)}
                                        </div>
                                    ) : null}
                                </Td>
                                <Td className="whitespace-nowrap tabular-nums">
                                    {prettyPhone(touch.phone)}
                                    <CallButton pbx={pbx} phone={touch.phone} lineNumber={touch.line_number} />
                                </Td>
                                <Td>
                                    <div className="truncate max-w-[200px]" title={touch.operator || undefined}>{touch.operator || '—'}</div>
                                    {/* Причина «без оператора» — фразой в две строки, а не обрезкой:
                                        «некого было звать — …, ждал 58 с» иначе теряла бы цифру. */}
                                    <div className="max-w-[230px] text-[11.5px] leading-snug text-slate-400"
                                         title={touch.no_operator_reason || undefined}>
                                        {operatorNote(touch)}
                                        {touch.direction ? ` · ${touch.direction}` : ''}
                                    </div>
                                </Td>
                                <Td className="whitespace-nowrap">
                                    <span className="inline-flex items-center gap-1.5 text-slate-600">
                                        {touch.call_type === 'Исходящий' ? <PhoneOutgoing size={13} className="text-slate-400" />
                                            : touch.call_type === 'Входящий' ? <PhoneIncoming size={13} className="text-slate-400" />
                                                : touch.call_type === TYPE_IN_BEFORE_QUEUE ? <PhoneOff size={13} className="text-slate-400" />
                                                    : <PhoneMissed size={13} className="text-slate-400" />}
                                        {splitCallType(touch.call_type).base}
                                    </span>
                                    {/* «не приняли», «не дошёл до очереди» — второй строкой: одной
                                        строкой тип был шириной 244px и выталкивал таблицу за край. */}
                                    {splitCallType(touch.call_type).note ? (
                                        <div className="pl-[19px] text-[11.5px] text-slate-400">
                                            {splitCallType(touch.call_type).note}
                                        </div>
                                    ) : null}
                                </Td>
                                <Td>
                                    <span title={amoAnsweredNote(touch) || undefined}
                                          className={`inline-flex whitespace-nowrap rounded-full px-2.5 py-1 text-[11.5px] font-medium ring-1 ${
                                        resultTone(touch.result)}`}>
                                        {touch.result}
                                    </span>
                                    {/* «Клиент сбросил» — сколько звонил телефон: по этой цифре
                                        видно, что снять трубку оператор не успевал. */}
                                    {ringSeconds(touch.ring_ms) ? (
                                        <div className="mt-0.5 text-[11.5px] tabular-nums text-slate-400"
                                             title="Сколько звонил телефон оператора, когда клиент положил трубку">
                                            звонил {ringSeconds(touch.ring_ms)}
                                        </div>
                                    ) : null}
                                    {/* Второй строкой, как подписи в соседних ячейках: метка
                                        «в amoCRM» рядом с плашкой расширяла бы колонку. */}
                                    <div><AmoMark touch={touch} /></div>
                                </Td>
                                <Td className="whitespace-nowrap text-right tabular-nums">{hms(touch.talk_seconds)}</Td>
                                {/* Две величины вместо прежней «Вызов всего»: она складывала
                                    приветствие, ожидание и разговор в одно число, и по ней
                                    нельзя было сказать, где человек провёл эти минуты.
                                    Прочерк значит «станция не сказала», а не «ноль секунд». */}
                                <Td className="whitespace-nowrap text-right tabular-nums text-slate-500"
                                    title="Сколько человек слушал приветствие или меню до попадания в очередь">
                                    {seconds(touch.ivr_seconds)}
                                </Td>
                                <Td className="whitespace-nowrap text-right tabular-nums text-slate-500"
                                    title="Сколько ждал в очереди: от входа в очередь до ответа оператора, а у потерянных — до отбоя">
                                    {seconds(touch.wait_seconds)}
                                </Td>
                                {/* Номер парка, а под ним парк и очередь. Раньше здесь была
                                    одна очередь — «3034» человеку ничего не говорит, а
                                    вопрос был «на какой номер, какого парка звонили». */}
                                <Td className="whitespace-nowrap"
                                    title={touch.call_type === 'Исходящий'
                                        ? 'Номер, с которого позвонили клиенту'
                                        : 'Номер, который набрал клиент'}>
                                    <div className="tabular-nums text-slate-700">{prettyPhone(touch.line_number)}</div>
                                    {lineCaption(touch.line_park, touch.queue) ? (
                                        <div className="text-[11.5px] text-slate-400">
                                            {lineCaption(touch.line_park, touch.queue)}
                                        </div>
                                    ) : null}
                                </Td>
                                <Td>
                                    {touch.has_recording
                                        ? <RecordingButton touch={touch} recording={recording} />
                                        : <span className="text-slate-300">—</span>}
                                </Td>
                            </tr>
                            {/* Плеер — под своей строкой, у правого края: там же, где нажали. */}
                            {recording?.current?.linkedid === touch.linkedid ? (
                                <tr className="!border-t-0 bg-slate-50/60">
                                    <td colSpan={10} className="px-2.5 pb-2.5">
                                        <RecordingPlayer recording={recording} onClose={recording.close} on="wide" className="justify-end" />
                                    </td>
                                </tr>
                            ) : null}
                            </React.Fragment>
                        ))}
                    </tbody>
                </table>
            </div>

            {/* На телефоне таблица в девять колонок нечитаема — карточки. */}
            <div className="mt-3 space-y-2 md:hidden">
                {touches.map((touch) => (
                    <div key={`${touch.linkedid}-${touch.phone}`} className={`${iosCard} px-3.5 py-3`}>
                        <div className="flex items-baseline justify-between gap-2">
                            <span className="text-[14px] font-medium tabular-nums text-slate-900">
                                {prettyPhone(touch.phone)}
                            </span>
                            <span className="shrink-0 text-[12px] tabular-nums text-slate-400">
                                {shortDay(touch.started_at)} {shortTime(touch.started_at)}
                            </span>
                        </div>
                        <div className="mt-1 text-[12.5px] text-slate-500">
                            {touch.operator || '—'}{touch.ext ? ` · вн. ${touch.ext}` : ''}
                        </div>
                        {touch.no_operator_reason ? (
                            <div className="mt-0.5 text-[12px] text-slate-400">{operatorNote(touch)}</div>
                        ) : null}
                        {touch.line_number || touch.line_park ? (
                            <div className="mt-0.5 text-[12px] tabular-nums text-slate-400">
                                {[touch.line_park, touch.line_number ? prettyPhone(touch.line_number) : '']
                                    .filter(Boolean).join(' · ')}
                            </div>
                        ) : null}
                        <div className="mt-2 flex flex-wrap items-center gap-1.5">
                            <span className={`inline-flex rounded-full px-2.5 py-1 text-[11.5px] font-medium ring-1 ${
                                resultTone(touch.result)}`}>
                                {touch.result}
                            </span>
                            <span className="text-[12px] text-slate-500">{touch.call_type}</span>
                            {touch.talk_seconds > 0 ? (
                                <span className="text-[12px] tabular-nums text-slate-500">· {hms(touch.talk_seconds)}</span>
                            ) : null}
                            {/* На карточке те же две величины, что в колонках, но только когда
                                они известны: пара прочерков на телефоне — это шум. */}
                            {touch.ivr_seconds !== null && touch.ivr_seconds !== undefined ? (
                                <span className="text-[12px] tabular-nums text-slate-400">· IVR {seconds(touch.ivr_seconds)}</span>
                            ) : null}
                            {touch.wait_seconds !== null && touch.wait_seconds !== undefined ? (
                                <span className="text-[12px] tabular-nums text-slate-400">· ждал {seconds(touch.wait_seconds)}</span>
                            ) : null}
                            {ringSeconds(touch.ring_ms) ? (
                                <span className="text-[12px] tabular-nums text-slate-400">· звонил {ringSeconds(touch.ring_ms)}</span>
                            ) : null}
                            <RecordingButton touch={touch} recording={recording} className="ml-auto" />
                        </div>
                        {recording?.current?.linkedid === touch.linkedid ? (
                            <RecordingPlayer recording={recording} on="narrow" className="mt-2" />
                        ) : null}
                        <AmoMark touch={touch} />
                    </div>
                ))}
            </div>

            <div className="mt-3">
                <IosPager page={page} pageCount={pageCount} total={total}
                          from={(page - 1) * PAGE_SIZE + 1}
                          to={Math.min(page * PAGE_SIZE, total)}
                          onPage={onPage} unit="касания" />
            </div>
        </>
    );
}

function OperatorsTable({ rows }) {
    if (!rows.length) {
        return (
            <div className={`${iosCard} mt-3 px-4 py-10 text-center text-[13px] text-slate-500`}>
                Пока считаем — или за период звонков не было.
            </div>
        );
    }
    return (
        <div className={`${iosCard} mt-3 overflow-x-auto`}>
            <table className="w-full min-w-[720px] border-collapse">
                <thead className="bg-slate-50">
                    <tr>
                        <Th>Оператор</Th>
                        <Th>Вн. номера</Th>
                        <Th className="text-right">Касаний</Th>
                        <Th className="text-right">Разговоров</Th>
                        <Th className="text-right">Дозваниваемость</Th>
                        <Th className="text-right">Разговор, ч</Th>
                    </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                    {rows.map((row) => (
                        <tr key={row.operator} className="hover:bg-slate-50/70">
                            <Td>
                                <div className="truncate max-w-[280px]">{row.operator}</div>
                                {row.direction ? (
                                    <div className="text-[11.5px] text-slate-400">{row.direction}</div>
                                ) : null}
                            </Td>
                            <Td className="tabular-nums text-slate-500">{row.exts || '—'}</Td>
                            <Td className="text-right tabular-nums">{row.touches.toLocaleString('ru-RU')}</Td>
                            <Td className="text-right tabular-nums">{row.talks.toLocaleString('ru-RU')}</Td>
                            <Td className="text-right tabular-nums">{percent(row.talks, row.touches)}%</Td>
                            <Td className="text-right tabular-nums">{hours(row.talk_seconds)}</Td>
                        </tr>
                    ))}
                </tbody>
            </table>
        </div>
    );
}

function DailyTable({ rows }) {
    const peak = rows.reduce((max, row) => Math.max(max, row.touches), 0);
    if (!rows.length) {
        return (
            <div className={`${iosCard} mt-3 px-4 py-10 text-center text-[13px] text-slate-500`}>
                Пока считаем — или за период звонков не было.
            </div>
        );
    }
    return (
        <div className={`${iosCard} mt-3 overflow-x-auto`}>
            <table className="w-full min-w-[620px] border-collapse">
                <thead className="bg-slate-50">
                    <tr>
                        <Th>День</Th>
                        <Th className="text-right">Касаний</Th>
                        <Th className="text-right">Разговоров</Th>
                        <Th className="text-right">Дозваниваемость</Th>
                        <Th className="text-right">Разговор, ч</Th>
                        <Th className="w-[30%]">Нагрузка</Th>
                    </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                    {rows.map((row) => (
                        <tr key={row.day} className="hover:bg-slate-50/70">
                            <Td className="whitespace-nowrap tabular-nums">{shortDay(row.day)}</Td>
                            <Td className="text-right tabular-nums">{row.touches.toLocaleString('ru-RU')}</Td>
                            <Td className="text-right tabular-nums">{row.talks.toLocaleString('ru-RU')}</Td>
                            <Td className="text-right tabular-nums">{percent(row.talks, row.touches)}%</Td>
                            <Td className="text-right tabular-nums">{hours(row.talk_seconds)}</Td>
                            <Td>
                                <div className="h-1.5 overflow-hidden rounded-full bg-slate-100">
                                    <div className="h-full rounded-full bg-blue-500"
                                         style={{ width: `${peak ? Math.round((100 * row.touches) / peak) : 0}%` }} />
                                </div>
                            </Td>
                        </tr>
                    ))}
                </tbody>
            </table>
        </div>
    );
}
