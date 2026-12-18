import { useEffect, useMemo, useState, useSyncExternalStore } from 'react';
import {
    arTone,
    chatReplyTone,
    createSnapshotFeed,
    formatAsa,
    formatClock,
    formatDuration,
    formatInt,
    formatMinutes,
    formatPercent,
    pluralRu,
    slTone,
} from './szovWallboardShared';
import { opLeadSyncStaleSeconds } from './opWallboardLeads';
import { applyOpLivePatch, opQueueTone, opQueueWait, wallStamp, withOpClock } from './opWallboardLive';
import { runSseStream } from '../common/sseClient';

/*
 * Общая начинка «Табло ОП» — отдел продаж на телефонии FreePBX.
 *
 * Аналог табло СЗоВ по «Линии», но источник другой, и это видно в составе экрана:
 *   - цифры дня (входящие, принято, потеряно, AR, SL, разговор) приезжают из касаний,
 *     которые мост внутри корпоративной сети досылает каждые двадцать секунд;
 *   - люди и их статусы — из событий iCORE Phone, как на табло Тез КЦ;
 *   - «сейчас» — в реальном времени (с 22.10.2026): коннектор АТС сидит на AMI станции, и поток
 *     /api/op_wallboard/live приносит кадр при каждом изменении — кто говорит, у кого соединение,
 *     сколько ждут в очереди; смена статуса в телефоне приходит тем же потоком. Касания моста
 *     будят перечитку снимка сразу (кадр `refresh`), опрос остаётся страховкой.
 *
 * Механика опроса — из szovWallboardShared импортом (`createSnapshotFeed`): таймер и
 * запрос на весь фронт живут в одном месте. Пороги AR/SL те же, что у СЗоВ (arTone/slTone),
 * и приезжают в снимке: если владелец поменяет коридор на сервере, экран перекрасится сам.
 */

// Серверный TTL снимка — 10 с, мост досылает раз в 20 с: чаще опрашивать бессмысленно.
export const OP_POLL_INTERVAL_MS = 10000;
/*
 * Пока живой поток на связи, снимок перечитывается по его кадру `refresh` (касания моста), а
 * люди и очередь едут в нём самом. Таймер тогда — страховка, и раз в 10 с с каждой стены он
 * стучался впустую (27.10.2026). Не реже 30 с — из-за плиток лидов: их поток не будит, а
 * сервер и так держит их минуту (lead_ttl_seconds). Поток лёг — опрос снова раз в 10 с.
 */
export const OP_LIVE_POLL_GAP_MS = 30000;

export const OP_WALLBOARD_SNAPSHOT_PATH = '/api/op_wallboard/snapshot';
export const OP_WALLBOARD_LIVE_PATH = '/api/op_wallboard/live';

/*
 * Снимок и живой поток одного табло: «Линия» ОП и, с переноса СЗоВ на FreePBX (12.2026), «Линия»
 * СЗоВ — один движок на сервере, один и здесь. Своё состояние у каждого: потоки двух отделов не
 * должны подставлять друг другу кадры.
 */
const createStationBoardFeed = ({ snapshotPath, livePath }) => {
    const useBaseSnapshot = createSnapshotFeed({
        path: snapshotPath,
        pollIntervalMs: OP_POLL_INTERVAL_MS,
        pollGapMs: () => (liveStore.state.status === 'live' ? OP_LIVE_POLL_GAP_MS : 0),
    });

    /*
     * Живой поток — один на страницу, как и опрос снимка: стена и виджет «поверх окон» живут в одном
     * JS-контексте и делят его. Подписчиков нет — соединение закрыто и место на сервере свободно.
     */
    const liveStore = {
        state: { patch: null, receivedMs: 0, status: 'idle' },
        listeners: new Set(),
        subscribers: 0,
        stream: null,
        source: { apiBaseUrl: '', buildHeaders: null },
        refresh: null,
        refreshTimer: null,
    };

    const patchLive = (next) => {
        liveStore.state = { ...liveStore.state, ...next };
        liveStore.listeners.forEach((listener) => listener());
    };

    const scheduleSnapshotRefresh = () => {
        if (liveStore.refreshTimer || typeof window === 'undefined') return;
        // Разброс: «перечитай» приходит всем стенам разом, а пересчёт снимка — самое тяжёлое на сервере.
        liveStore.refreshTimer = window.setTimeout(() => {
            liveStore.refreshTimer = null;
            liveStore.refresh?.();
        }, 300 + Math.random() * 700);
    };

    const startLive = () => {
        const { apiBaseUrl, buildHeaders } = liveStore.source;
        if (!apiBaseUrl || liveStore.stream || typeof fetch === 'undefined') return;
        liveStore.stream = runSseStream({
            url: `${apiBaseUrl}${livePath}`,
            getHeaders: () => (buildHeaders ? buildHeaders({}) : {}),
            onEvent: (event, payload) => {
                if (event === 'live' && payload) patchLive({ patch: payload, receivedMs: Date.now() });
                else if (event === 'refresh') scheduleSnapshotRefresh();
            },
            onState: (status) => patchLive({ status }),
        });
    };

    const stopLive = () => {
        liveStore.stream?.close();
        liveStore.stream = null;
    };

    const subscribeLive = (listener) => {
        liveStore.listeners.add(listener);
        liveStore.subscribers += 1;
        if (liveStore.subscribers === 1) startLive();
        return () => {
            liveStore.listeners.delete(listener);
            liveStore.subscribers = Math.max(0, liveStore.subscribers - 1);
            if (liveStore.subscribers === 0) stopLive();
        };
    };

    const getLiveState = () => liveStore.state;

    /*
     * Снимок табло вместе с живым слоем: {snapshot, error, loading, refresh, liveStatus}. Снимок
     * пересобирается раз в секунду с новым `clock_now` — по нему тикают статусы людей и очередь.
     */
    return ({ apiBaseUrl, withAccessTokenHeader }) => {
        const base = useBaseSnapshot({ apiBaseUrl, withAccessTokenHeader });
        liveStore.source = { apiBaseUrl, buildHeaders: withAccessTokenHeader };
        liveStore.refresh = base.refresh;
        const live = useSyncExternalStore(subscribeLive, getLiveState, getLiveState);
        // Момент получения — из общего хранилища: виджет, открытый позже стены, тикает так же.
        const snapshotReceivedMs = base.receivedAt || 0;
        const merged = useMemo(
            () => applyOpLivePatch(base.snapshot, live.patch, { snapshotReceivedMs, patchReceivedMs: live.receivedMs }),
            [base.snapshot, live.patch, live.receivedMs, snapshotReceivedMs],
        );
        const [tick, setTick] = useState(() => Date.now());
        useEffect(() => {
            if (!merged || typeof window === 'undefined') return undefined;
            const timer = window.setInterval(() => setTick(Date.now()), 1000);
            return () => window.clearInterval(timer);
        }, [Boolean(merged)]); // eslint-disable-line react-hooks/exhaustive-deps
        const snapshot = useMemo(() => withOpClock(merged, Math.max(tick, Date.now())), [merged, tick]);
        return { ...base, snapshot, liveStatus: live.status };
    };
};

export const useOpWallboardSnapshot = createStationBoardFeed({
    snapshotPath: OP_WALLBOARD_SNAPSHOT_PATH,
    livePath: OP_WALLBOARD_LIVE_PATH,
});

// Поток СЗоВ открывается адресом «Табло ОП»: на проде долгие соединения пропускает поимённый маршрут,
// и по новому адресу поток рвался бы каждые две с половиной минуты.
export const useSzovLineSnapshot = createStationBoardFeed({
    snapshotPath: '/api/szov_line/snapshot',
    livePath: `${OP_WALLBOARD_LIVE_PATH}?board=szov_line`,
});

/*
 * Ноль вместо «нет данных» на стене читается как «всё хорошо, звонков нет». Показателю,
 * который не из чего посчитать (AR при нуле входящих), положен прочерк.
 */
const isBlank = (value) => value === null || value === undefined;
export const formatCount = (value) => (isBlank(value) ? '—' : formatInt(value));
export const formatSeconds = (value) => (isBlank(value) ? '—' : formatDuration(value));
export const formatRatio = (value) => (isBlank(value) ? '—' : formatPercent(value));

/*
 * Клетка «ОСС» (занятость) — колонка «Отчёта по сменам» линии (OpActivityReport.jsx), то же определение,
 * что у «ОСС» «Отчёта по входу»: разговор и набор ÷ всё время на линии. Целыми процентами; из чего
 * число сложилось — в подсказке клетки. На линии не был — прочерк: ноль значил бы «был и ничего не
 * делал». Серым — то, что читается нулём, как нули остальных колонок.
 */
export const opOccupancy = (row) => {
    const online = Number(row?.online_seconds) || 0;
    if (isBlank(row?.occ) || !Number.isFinite(Number(row.occ)) || online <= 0) {
        return { text: '—', title: undefined, zero: true };
    }
    const busy = Number(row?.busy_seconds) || 0;
    const text = formatPercent(row.occ, 0);
    return {
        text,
        title: `Разговор и набор ${formatDuration(busy)} из ${formatDuration(online)} на линии`,
        zero: text === '0%',
    };
};

/*
 * Коридор AR приходит в снимке (ar_min_percent / ar_max_percent). arTone СЗоВ зашит на 3–5 %;
 * здесь то же правило, но с порогами из данных — чтобы серверная настройка была законом.
 */
export const opArTone = (ratio, snapshot) => {
    if (isBlank(ratio) || !Number.isFinite(Number(ratio))) return 'neutral';
    const min = Number(snapshot?.ar_min_percent);
    const max = Number(snapshot?.ar_max_percent);
    if (!Number.isFinite(min) || !Number.isFinite(max)) return arTone(ratio);
    const percent = Number(ratio) * 100;
    // Сравнение с допуском: 0.05 * 100 в двоичной арифметике — это 5.000000000000001.
    if (percent < min - 1e-9 || percent > max + 1e-9) return 'bad';
    return 'good';
};

/*
 * Статусы людей — те же ключи и цвета, что на табло Тез КЦ (там они же приходят из iCORE
 * Phone). Один смысл на всех экранах горит одинаково. «Нет событий» — не состояние
 * человека, а отсутствие данных о нём; «Нет в составе» — звонил, но в отделе не числится.
 */
export const OP_STATUS_STYLE = {
    talking: { label: 'В разговоре', chip: 'bg-blue-100 text-blue-700' },
    // Клиент на музыке (повторная проверка СЗоВ 18.12.2026: «не видно, что звонок на удержании»). Тот же разговор,
    // поэтому оттенок соседний с «В разговоре», но заметно другой.
    hold: { label: 'На удержании', chip: 'bg-indigo-100 text-indigo-700' },
    free: { label: 'Активный', chip: 'bg-green-100 text-green-700' },
    outgoing: { label: 'Исход', chip: 'bg-amber-100 text-amber-700' },
    // Статусы групп ОП (ТЗ 05.10.2026). «Соединение» — набор номера до ответа: не синий
    // «В разговоре», иначе стена показывала бы разговором то, что ещё гудки. «Автодозвон» —
    // работа через систему автодозвона у «Потока». «Офлайн» — простой без звонков, куда
    // телефон переводит сам: красный, потому что это на смене и без работы, а серый
    // «Не в сети» — человек из программы вышел.
    connecting: { label: 'Соединение', chip: 'bg-cyan-100 text-cyan-700' },
    autodial: { label: 'Автодозвон', chip: 'bg-sky-100 text-sky-700' },
    training: { label: 'Тренинг', chip: 'bg-purple-100 text-purple-700' },
    tech: { label: 'Техническая пауза', chip: 'bg-fuchsia-100 text-fuchsia-700' },
    // «Занят» Syntony у верификаторов на «Чате» (07.12.2026) — фиолетовым, как «Занят» у чата СЗоВ.
    busy: { label: 'Занят', chip: 'bg-violet-100 text-violet-700' },
    break: { label: 'Перерыв', chip: 'bg-orange-100 text-orange-700' },
    idle_offline: { label: 'Офлайн', chip: 'bg-red-100 text-red-700' },
    offline: { label: 'Не в сети', chip: 'bg-slate-100 text-slate-500' },
    unknown: { label: 'Нет событий', chip: 'bg-slate-50 text-slate-400 ring-1 ring-slate-200' },
    other: { label: null, chip: 'bg-slate-100 text-slate-600' },
};

/*
 * Чип статуса. Живой звонок станции (`row.live`, коннектор АТС) главнее статуса телефона: станция
 * знает о разговоре в секунду ответа, а телефон присылает «занят» как получится. Цвета те же —
 * «В разговоре» и «Соединение» уже есть в словаре, новых оттенков на стене не появляется.
 */
export const opStatusChip = (row) => {
    if (row?.live?.status_key) {
        const style = OP_STATUS_STYLE[row.live.status_key] || OP_STATUS_STYLE.other;
        return { label: row.live.status_label || style.label || '—', className: style.chip, muted: false };
    }
    const style = OP_STATUS_STYLE[row?.status_key] || OP_STATUS_STYLE.other;
    return {
        label: row?.status_label || style.label || '—',
        className: style.chip,
        muted: row?.status_key === 'unknown' || row?.in_roster === false,
    };
};

/*
 * «Нет в очередях» (07.12.2026): в iCORE человек «Активный», а его номера в очередях станции нет —
 * звонки ему не придут (компьютер уснул и телефон сам вернул «Активный», FOP2 не вошёл). Сервер
 * ставит `station_queues: false` только тем, кому положено стоять в очередях (вход в FOP2 включён),
 * и только при свежем составе очередей; null — не судим. Пометка — только у «Активного»: у перерыва
 * или «Не в сети» отсутствие в очередях — норма.
 */
export const OP_NOT_IN_QUEUES_HINT = 'Номера нет в очередях АТС: звонки ему не приходят. '
    + 'Обычно компьютер уснул и телефон сам вернул «Активный» или телефон не вошёл в FOP2 — '
    + 'перезапустить iCORE Phone.';

export const opNotInQueues = (row) => row?.station_queues === false
    && (row?.live?.status_key || row?.status_key) === 'free';

/*
 * SL, среднее ожидание и разговор считаются по моменту, когда трубку снял сотрудник. В CDR
 * станции этого момента с 09.09.2026 нет (очередь «отвечает» звонок сама в секунду входа),
 * поэтому сервер берёт его из событий iCORE Phone: «занят» в секунду ответа, «готов» —
 * в секунду отбоя. `wait_measured` в итогах — у скольких принятых пара нашлась; если ни у
 * одного (телефоны молчат), снимок отдаёт SL и ожидание как null, и экран объясняет прочерк
 * одной строкой, а не молчит и не рисует 0 %.
 */
export const ANSWER_MOMENT_MISSING = 'телефоны iCORE Phone не прислали ни одного момента ответа';

export const opAnswerMomentMissing = (snapshot) => (
    (snapshot?.totals?.answered || 0) > 0 && !(snapshot?.totals?.wait_measured || 0)
);

export const opDataGapNotice = (snapshot) => (
    opAnswerMomentMissing(snapshot) ? `SL и ASA не считаются: ${ANSWER_MOMENT_MISSING}` : null
);

/** «по 120 из 130 принятых» — когда момент ответа известен не у всех; иначе пусто. */
export const opMeasuredNote = (snapshot) => {
    const answered = Number(snapshot?.totals?.answered || 0);
    const measured = Number(snapshot?.totals?.wait_measured || 0);
    if (!measured || measured >= answered) return '';
    return ` · момент ответа известен у ${formatInt(measured)} из ${formatInt(answered)} принятых`;
};

/*
 * Каталог показателей: единственное место, где сказано «как называется, откуда берётся,
 * каким цветом». Экран берёт отсюда подпись, значение и тон; виджет «поверх окон» — тот же
 * каталог через реестр направления ниже (OP_WALLBOARD_DIRECTIONS).
 *
 * `read` получает снимок целиком, а не пару (now, today), как у СЗоВ: у табло ОП итоги дня
 * лежат в `totals`, и виджету об этом знать незачем — он читает через `readMetric` из реестра.
 */
export const OP_METRICS = [
    {
        key: 'op_arrived', group: 'day', label: 'Входящих',
        // Сброс до 5 с ожидания (IC-377) входящим не считается — ни здесь, ни в AR и SL. У линии СЗоВ
        // считается (short_drops_counted): так её AR считали и по Oktell.
        hint: (s) => (s?.short_drops_counted ? 'Дошли до очереди за сегодня' : 'Дошли до линии за сегодня, кроме сбросов до 5 с'),
        read: (s) => ({ value: formatCount(s.totals?.arrived) }),
    },
    {
        key: 'op_answered', group: 'day', label: 'Принято',
        hint: 'Входящих с разговором',
        read: (s) => ({ value: formatCount(s.totals?.answered) }),
    },
    {
        // Потерян — дошёл до линии, а до разговора с сотрудником не дошло: сброс в очереди,
        // занято, нет ответа. Очередь станции сама «отвечает» звонок (в CDR он ANSWERED),
        // поэтому в отчёте FreePBX такие звонки пропущенными не считаются — а здесь считаются.
        key: 'op_missed', group: 'day', label: 'Потеряно',
        hint: (s) => (s?.short_drops_counted
            ? 'Дошли до очереди, разговора с сотрудником не было'
            : 'Ждали на линии от 5 с, разговора с сотрудником не было'),
        read: (s) => ({
            value: formatCount(s.totals?.missed),
            tone: (s.totals?.missed || 0) > 0 ? 'warn' : 'neutral',
        }),
    },
    {
        key: 'op_ar', group: 'day', label: 'AR',
        hint: 'Потеряно / входящих',
        read: (s) => ({ value: formatRatio(s.totals?.ar), tone: opArTone(s.totals?.ar, s) }),
    },
    {
        key: 'op_sl', group: 'day', label: 'SL',
        hint: (s) => (opAnswerMomentMissing(s)
            ? ANSWER_MOMENT_MISSING
            : `Отвечено не позже ${s?.sl_threshold_seconds ?? 20} с после входа в очередь${opMeasuredNote(s)}`),
        read: (s) => ({ value: formatRatio(s.totals?.sl), tone: slTone(s.totals?.sl) }),
    },
    {
        key: 'op_avg_talk', group: 'day', label: 'Средний разговор',
        hint: 'От ответа до отбоя по телефону, усечённое',
        read: (s) => ({ value: formatSeconds(s.totals?.avg_talk_seconds) }),
    },
    {
        // ASA (владелец, 17.09.2026): ожидание принятых / принятые — ровно то, что сервер и раньше
        // считал в avg_wait_seconds, поэтому это переименование плитки, а не вторая плитка с той же
        // цифрой. Ключ прежний: по нему лежат наборы показателей виджета у пользователей.
        key: 'op_avg_wait', group: 'day', label: 'ASA',
        hint: (s) => (opAnswerMomentMissing(s)
            ? ANSWER_MOMENT_MISSING
            : `Ожидание до ответа на принятый звонок, сек: от входа в очередь (после автоинформатора)${opMeasuredNote(s)}`),
        read: (s) => ({ value: formatAsa(s.totals?.avg_wait_seconds) }),
    },
    {
        key: 'op_outgoing', group: 'day', label: 'Исходящих',
        hint: 'Набрали → дозвонились',
        read: (s) => ({
            value: formatCount(s.totals?.outgoing),
            secondary: isBlank(s.totals?.outgoing_answered) ? null : formatInt(s.totals.outgoing_answered),
        }),
    },
    {
        // Владелец, 02.10.2026: «время поступления лида в amoCRM и момент попытки дозвона по основе».
        // Среднее по сегодняшним сделкам «Основы», у которых попытка уже была; считает сервер
        // (op_wallboard/lead_speed.py). У групп без сделок amoCRM блока нет — прочерк, как AR и SL
        // у групп без входящих. Цвета нет: нормы владелец не называл.
        key: 'op_lead_take', group: 'day', label: 'Принятие лида в работу',
        hint: (s) => {
            const taken = s?.lead_speed?.taken;
            return `Среднее от создания сделки в amoCRM до первого набора клиента оператором Основы${
                taken ? ` · сделок с попыткой: ${formatInt(taken)}` : ''}`;
        },
        read: (s) => ({ value: formatSeconds(s.lead_speed?.avg_seconds) }),
    },
    {
        // В реальном времени с коннектором АТС (22.10.2026): входящие, вставшие в очередь и ещё не
        // принятые. Заявки автообзвона сюда не входят — они ждут оператора, а не ответа клиенту.
        // Цвет — то же правило, что у табло СЗоВ: одна величина на двух стенах горит одинаково.
        key: 'op_queue', group: 'now', label: 'В очереди',
        hint: (s) => (s?.live?.online === false ? 'Коннектор АТС не на связи' : 'Ждут ответа оператора'),
        read: (s) => ({ value: formatCount(s.now?.queue), tone: opQueueTone(s.now) }),
    },
    {
        key: 'op_queue_wait', group: 'now', label: 'Ждут дольше всех',
        hint: 'Самый долгий звонок в очереди, от входа в неё',
        read: (s) => ({ value: formatSeconds(opQueueWait(s)) }),
    },
    {
        key: 'op_online', group: 'now', label: 'Онлайн',
        // Со статусами групп ОП (ТЗ 05.10.2026) сервер считает онлайн шире: набор номера
        // («Соединение») и «Автодозвон» — тоже на линии. Без этого оператор Основы на время
        // гудков выпадал бы из плитки. «Исход» и «Офлайн» сюда не входят.
        hint: 'Свободны, набирают, на автодозвоне и в разговоре',
        read: (s) => ({ value: formatCount(s.now?.operators_online), tone: 'info' }),
    },
    {
        key: 'op_free', group: 'now', label: 'Свободны',
        hint: 'Готовы принять звонок',
        read: (s) => ({ value: formatCount(s.now?.operators_free) }),
    },
    {
        key: 'op_talking', group: 'now', label: 'В разговоре',
        hint: 'Сотрудников',
        read: (s) => ({ value: formatCount(s.now?.operators_talking) }),
    },
    {
        key: 'op_break', group: 'now', label: 'На перерыве',
        hint: 'Перерыв, тренинг, тех.причина',
        read: (s) => ({
            value: formatCount(s.now?.operators_on_break),
            tone: (s.now?.operators_on_break || 0) > 0 ? 'warn' : 'neutral',
        }),
    },
];

// Плитка одной «Линии» СЗоВ: у отдела продаж сбросов на приветствии на табло нет, и в наборе показателей
// его виджета она была бы вечным прочерком. Группы у такого звонка нет — в разрезе группы тоже прочерк.
export const SZOV_LINE_GREET_DROP = {
    key: 'szov_greet_drop', group: 'day', label: 'Сброс на приветствии',
    hint: 'Положили трубку до очереди — в AR не входят',
    read: (s) => ({ value: formatCount(s.totals?.greet_drop) }),
};

export const OP_METRIC_MAP = [...OP_METRICS, SZOV_LINE_GREET_DROP].reduce((acc, metric) => {
    acc[metric.key] = metric;
    return acc;
}, {});

/** Значение плитки по каталогу: подпись, число, тон. */
export const readOpMetric = (metric, snapshot) => {
    if (!metric || !snapshot) return { value: '—', tone: 'neutral', secondary: null };
    const out = metric.read(snapshot) || {};
    return { value: out.value ?? '—', tone: out.tone || metric.tone || 'neutral', secondary: out.secondary ?? null };
};

export const opMetricHint = (metric, snapshot) => (
    typeof metric.hint === 'function' ? metric.hint(snapshot) : metric.hint
);

/*
 * Свежесть. Снимок считается порталом из своей базы, а базу кормит мост: если мост замолчал,
 * цифры на стене замирают, хотя сам снимок «свежий». Поэтому возраст показываем по последнему
 * живому приращению моста (bridge.live_age_seconds), а не по generated_at снимка.
 */
export const OP_LIVE_WARN_SECONDS = 120;

export const opFreshnessNotice = (snapshot) => {
    const age = snapshot?.bridge?.live_age_seconds;
    if (isBlank(age)) {
        return snapshot?.bridge?.connected
            ? 'Мост на связи, но живых данных за сегодня ещё не присылал'
            : 'Мост не выходил на связь — цифры могут быть неполными';
    }
    if (age > OP_LIVE_WARN_SECONDS) {
        return `Данные моста устарели: последнее обновление ${formatDuration(age)} назад`;
    }
    // Итоги дня на месте, но «сейчас» без станции: очередь — прочерк, люди — по телефонам.
    if (snapshot?.live && snapshot.live.online === false) {
        return 'Коннектор АТС не на связи — «сейчас» по статусам телефонов, очереди не видно';
    }
    return null;
};

/*
 * Список сделок для «Принятия лида в работу» замер, а мост жив (порог — в opWallboardLeads.js).
 * Читается по виду выбранной группы: у ЯР и «Потока» плитка — прочерк, и предупреждать про неё
 * там нечего.
 */
export const opLeadSyncNotice = (snapshot) => {
    const age = opLeadSyncStaleSeconds(snapshot);
    return age === null ? null
        : `Сделки amoCRM не обновлялись ${formatDuration(age)} — «Принятие лида» считается по старому списку`;
};

/*
 * Отметка времени для шапки. Коннектор АТС на связи — «сейчас» живое, и часы идут по серверу
 * каждую секунду; иначе — по последнему живому приращению моста, а не по снимку.
 */
export const opClockLabel = (snapshot) => {
    if (snapshot?.live?.online && Number.isFinite(snapshot?.clock_now)) {
        return `данные на ${formatClock(wallStamp(snapshot.clock_now))}`;
    }
    const at = snapshot?.bridge?.live_at || snapshot?.captured_at;
    return at ? `данные на ${formatClock(at)}` : null;
};

/*
 * Реестр направления для виджета «поверх окон» — той же формы, что WALLBOARD_DIRECTIONS СЗоВ и
 * TEZ_WALLBOARD_DIRECTIONS, и по той же причине свой, а не запись в чужом словаре: словарь СЗоВ
 * напрямую питает переключатель направлений в его разделе, и «ОП» там был бы лишним пунктом.
 *
 * Три поля сверх общей формы — потому что источник другой:
 *   - readMetric: показатели ОП читают снимок целиком (см. OP_METRICS), общий
 *     readWallboardMetric отдал бы им `now` вместо снимка и прочерки во всех плитках;
 *   - clockLabel: часы берутся из bridge.live_at, а не из поля вида `oktell_now`;
 *   - freshnessNotice: «мост замолчал» — предупреждение этого табло, у снимка Oktell его нет.
 */
export const OP_METRIC_GROUPS = [
    { key: 'now', title: 'Сейчас' },
    { key: 'day', title: 'За день' },
];

// По умолчанию — то же, что крупными плитками на стене: кто на линии и сколько потеряли.
export const DEFAULT_OP_WIDGET_METRICS = [
    'op_queue',
    'op_online',
    'op_talking',
    'op_free',
    'op_arrived',
    'op_missed',
    'op_ar',
];

// ── Направление «Чат»: чаты верификаторов (задача #367; с 26.11.2026 — Syntony) ────────────────
/*
 * Второй экран раздела, как «Чат» у табло СЗоВ. Переписка приходит в нашу базу (Syntony — вебхуком и
 * сторожем API, раньше Wazzup — вебхуком). Статусы людей у Syntony — по ответам (онлайн — ответил
 * клиенту за 15 минут), у Wazzup были кнопкой смены в «Чатах ОП»; опрос тот же, что у «Линии» —
 * снимок сервер держит 10 с.
 * «Сейчас» в плитках — это чаты: в работе (последнее сообщение не старше окна) и ждущие ответа.
 */
export const OP_CHAT_POLL_INTERVAL_MS = 10000;

export const OP_CHAT_SNAPSHOT_PATH = '/api/op_wallboard/chat_snapshot';

// Статус верификатора со стены «Чата» (10.12.2026): выбор в меню у человека уходит в Syntony.
export const OP_CHAT_STATUS_PATH = '/api/op_wallboard/chat_status';

export const useOpChatWallboardSnapshot = createSnapshotFeed({
    path: OP_CHAT_SNAPSHOT_PATH,
    pollIntervalMs: OP_CHAT_POLL_INTERVAL_MS,
});

// Переключатель в шапке раздела: подписи те же, что у табло СЗоВ («Линия / Чат», запрос владельца).
export const OP_WALLBOARD_VIEWS = [
    { key: 'line', label: 'Линия', hint: 'Звонки отдела продаж: FreePBX и iCORE Phone' },
    { key: 'chat', label: 'Чат', hint: 'Чаты верификаторов: Syntony' },
];

/*
 * Каталог показателей «Чата» — для плиток экрана и для виджета. Цвет только у времени ответа и
 * только относительно нормы, которая приходит в снимке (first_target_seconds, inner_target_seconds):
 * поправят норму на сервере — экран перекрасится сам. Очередь «ждут ответа» не красится: клиенты
 * ждут секунды постоянно, и плитка горела бы весь день. «Ждёт дольше всех» владелец убрал отовсюду
 * (27.11.2026: с табло, из отбивки и из виджета) — у кого он был в наборе виджета, тот его молча
 * теряет (sanitizeWidgetMetrics), пустой набор — показатели по умолчанию.
 */
export const OP_CHAT_METRICS = [
    {
        key: 'op_chat_in_work', group: 'now', label: 'Чатов в работе',
        hint: (s) => `последнее сообщение не старше ${s?.in_work_minutes ?? 15} мин`,
        read: (s) => ({ value: formatCount(s.now?.chats_in_work) }),
    },
    {
        key: 'op_chat_waiting', group: 'now', label: 'Ждут ответа',
        hint: (s) => `клиент написал, ответа ещё нет · до ${s?.waiting_max_minutes ?? 60} мин`,
        read: (s) => ({ value: formatCount(s.now?.chats_waiting) }),
    },
    {
        key: 'op_chat_verifiers', group: 'now', label: 'Верификаторов в работе',
        hint: 'у кого есть чаты в работе',
        read: (s) => ({ value: formatCount(s.now?.verifiers_in_work) }),
    },
    {
        key: 'op_chat_chats', group: 'day', label: 'Чатов за сутки',
        hint: 'Диалогов с клиентами, начатых сегодня',
        read: (s) => ({ value: formatCount(s.today?.chats) }),
    },
    {
        key: 'op_chat_first', group: 'day', label: 'Первый ответ',
        // Снимка может не быть (окно выбора показателей виджета): тогда норма — умолчание сервера.
        hint: (s) => `Среднее за сутки, норма ${formatMinutes(s?.first_target_seconds ?? 60, 0)}`,
        read: (s) => ({
            value: formatMinutes(s.today?.first_reply_seconds),
            tone: chatReplyTone(s.today?.first_reply_seconds, s.first_target_seconds),
        }),
    },
    {
        key: 'op_chat_inner', group: 'day', label: 'Ответ внутри чата',
        hint: (s) => `Среднее за сутки, норма ${formatMinutes(s?.inner_target_seconds ?? 240, 0)}`,
        read: (s) => ({
            value: formatMinutes(s.today?.inner_reply_seconds),
            tone: chatReplyTone(s.today?.inner_reply_seconds, s.inner_target_seconds),
        }),
    },
];

export const OP_CHAT_METRIC_MAP = OP_CHAT_METRICS.reduce((acc, metric) => {
    acc[metric.key] = metric;
    return acc;
}, {});

export const DEFAULT_OP_CHAT_WIDGET_METRICS = [
    'op_chat_in_work',
    'op_chat_waiting',
    'op_chat_chats',
    'op_chat_first',
    'op_chat_inner',
];

/*
 * Переписка перестала приходить — цифры на стене замерли, хотя снимок «свежий». Порог сервер
 * выбирает по часу (ночью тишина — норма) и присылает готовый признак `stream.silent`; источник
 * снимок называет сам (Syntony), у старого снимка Wazzup подписи нет.
 */
export const opChatFreshnessNotice = (snapshot) => {
    const stream = snapshot?.stream;
    if (!stream?.silent) return null;
    const source = snapshot?.source_label || 'Wazzup';
    if (isBlank(stream.silent_seconds)) return `${source}: сообщений ещё нет`;
    return `${source} молчит ${formatDuration(stream.silent_seconds)} — цифры могут отставать`;
};

/** «данные на 19:09:55» — по последнему сообщению переписки, а не по моменту снимка. */
export const opChatClockLabel = (snapshot) => {
    const at = snapshot?.source_now || snapshot?.captured_at;
    return at ? `данные на ${formatClock(at)}` : null;
};

export const OP_WALLBOARD_DIRECTIONS = {
    op: {
        key: 'op',
        label: 'ОП',
        hint: 'Отдел продаж: FreePBX',
        title: 'Табло ОП',
        source: 'мост «Касаний»',
        clockField: 'captured_at',
        icon: 'fa-tachometer-alt',
        useSnapshot: useOpWallboardSnapshot,
        metrics: OP_METRICS,
        metricMap: OP_METRIC_MAP,
        metricGroups: OP_METRIC_GROUPS,
        defaultMetrics: DEFAULT_OP_WIDGET_METRICS,
        readMetric: readOpMetric,
        clockLabel: (snapshot) => {
            const clock = opClockLabel(snapshot);
            return clock ? `Мост «Касаний», ${clock}` : null;
        },
        freshnessNotice: opFreshnessNotice,
    },
    op_chat: {
        key: 'op_chat',
        label: 'ОП · Чат',
        hint: 'Чаты верификаторов: Syntony',
        title: 'Табло ОП · чаты',
        source: 'Syntony',
        clockField: 'source_now',
        icon: 'fa-comments',
        useSnapshot: useOpChatWallboardSnapshot,
        metrics: OP_CHAT_METRICS,
        metricMap: OP_CHAT_METRIC_MAP,
        metricGroups: OP_METRIC_GROUPS,
        defaultMetrics: DEFAULT_OP_CHAT_WIDGET_METRICS,
        readMetric: readOpMetric,
        clockLabel: (snapshot) => {
            const clock = opChatClockLabel(snapshot);
            return clock ? `${snapshot?.source_label || 'Wazzup'}, ${clock}` : null;
        },
        freshnessNotice: opChatFreshnessNotice,
    },
};

export const opWallboardDirection = (key) => OP_WALLBOARD_DIRECTIONS[key] || OP_WALLBOARD_DIRECTIONS.op;

// Журнал статусов сотрудника (ТЗ #339): боковая панель, OpStatusJournal.jsx.
export const OP_JOURNAL_PATH = '/api/op_wallboard/journal';

/*
 * Чем отличаются два табло одного движка (OpWallboardView.jsx, StationLineBoard). dayTile — девятая
 * плитка дня: у отдела продаж это сделки amoCRM, у СЗоВ их нет.
 */
export const OP_LINE_BOARD = {
    title: 'Табло ОП',
    subtitle: 'Отдел продаж в реальном времени',
    useSnapshot: useOpWallboardSnapshot,
    journalPath: OP_JOURNAL_PATH,
    groupStorageKey: 'otp.opWallboard.group',
    dayTile: 'op_lead_take',
    widgetDirection: 'op',
};

export const SZOV_LINE_BOARD = {
    title: 'Табло СЗоВ',
    subtitle: 'Входящая линия в реальном времени',
    useSnapshot: useSzovLineSnapshot,
    journalPath: '/api/szov_line/journal',
    groupStorageKey: 'otp.szovLine.group',
    dayTile: 'szov_greet_drop',
    widgetDirection: 'osnova',
};

/** Часть суток, которую до переноса принял Oktell: сказать о ней надо, иначе итоги не сойдутся со списком людей. */
export const szovOktellPartNotice = (snapshot) => {
    const arrived = Number(snapshot?.oktell_part?.arrived || 0);
    return arrived ? `Вместе с Oktell: ${formatInt(arrived)} ${pluralRu(arrived, 'звонок', 'звонка', 'звонков')} до переноса` : null;
};
