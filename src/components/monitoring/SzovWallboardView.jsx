import React, { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import FaIcon from '../common/FaIcon';
import FullscreenSheet from '../common/FullscreenSheet';
import { APPLE_FONT, iosCard, iosBtnGhost, iosBtnPrimary, iosBtnSecondary, iosInput, IosBadge, IosModal, IosToggle } from '../ui/ios';
import {
    AR_MAX_PERCENT,
    AR_MIN_PERCENT,
    SL_GOOD_RATIO,
    STATUS_STYLE,
    WALLBOARD_METRIC_MAP,
    WALLBOARD_TONE_TEXT,
    canOpenWallboardWidget,
    formatClock,
    formatDuration,
    formatInt,
    formatMinutes,
    pluralRu,
    readWallboardMetric,
    useSzovChatWallboardSnapshot,
    useSzovWallboardSnapshot,
    wallboardDirection,
    wallboardStaleNotice,
    WALLBOARD_DIRECTION_LIST,
} from './szovWallboardShared';
import { SZOV_LINE_BOARD } from './opWallboardShared';
import { LINE_SOURCES, useSzovLineSource } from './szovLineSource';
import SzovChatWallboardBody from './SzovChatWallboard';
import { useChatStatusControl } from './chatStatusMenu';
import { IosDateRangeCalendar, isoDate, rangeLabel } from '../ui/DateRangePicker';
import { Grid, KeyTile, Section, SegmentedSwitch, StatTile } from './SzovWallboardTiles';

/*
 * «Табло СЗоВ» — онлайн-мониторинг входящей линии (задача #108) и чатов.
 *
 * Направлений два, переключатель в шапке: «Линия» (входящая линия Oktell, весь код этого
 * файла) и «Чат» (Chat2Desk, SzovChatWallboard.jsx). Общие у них шапка, полноэкранный режим
 * и механика опроса; всё остальное у каждого своё, потому что и источники разные.
 *
 * Экран рассчитан на вывод на стену, поэтому:
 *   - обновляется сам, без перезагрузки страницы (опрос раз в 15 с, один общий снапшот);
 *   - показатели собраны в сплошные панели без зазоров: соседние ячейки делит волосяная
 *     линия, поэтому цифрам достаётся вся ширина и подписи рядов не нужны;
 *   - цветом помечаем только то, что несёт смысл: AR вне целевого коридора и статусы
 *     операторов (у них цвет задан владельцем, чтобы различать причины с расстояния).
 *
 * Все показатели считает бэкенд (/api/szov_wallboard/snapshot) по формулам «Биллинга Oktell»,
 * чтобы табло и отчёт не расходились в цифрах. Названия, значения и цвета живут в каталоге
 * szovWallboardShared — тот же каталог питает виджет «поверх окон», где каждый выбирает свой
 * набор показателей; здесь остаётся только раскладка стены.
 */

const FULLSCREEN_Z = 150;

/*
 * Плитки берут показатель из каталога: подпись, значение и тон приходят оттуда, а раскладку
 * (размер цифр, фон, отступы) держат общие кирпичи табло — те же, что у направления «Чат».
 * Поэтому цифра на стене и та же цифра в виджете разойтись не могут, а два направления
 * одного экрана не разъедутся в оформлении.
 */
const MetricKeyTile = ({ metricKey, snapshot, scale = 1 }) => {
    const metric = WALLBOARD_METRIC_MAP[metricKey];
    const { value, tone } = readWallboardMetric(metric, snapshot);
    return <KeyTile label={metric.label} value={value} hint={metric.hint} tone={tone} scale={scale} />;
};

/** Плитка дня/операторов. Показатель-пара («Принято / входящих») отдаёт второе число приглушённым. */
const MetricStatTile = ({ metricKey, snapshot, scale = 1 }) => {
    const metric = WALLBOARD_METRIC_MAP[metricKey];
    const { value, secondary, tone } = readWallboardMetric(metric, snapshot);
    return <StatTile label={metric.label} value={value} secondary={secondary} tone={tone} scale={scale} />;
};

/*
 * Блок статуса: подпись с иконкой и список «имя, под ним время в статусе».
 * Счётчик в подписи не дублируем — он уже стоит крупной плиткой в ключевых показателях.
 * Причину показываем чипом ТОЛЬКО когда это не обычный перерыв: иначе тренинг и
 * тех.причина молча смешались бы с перерывом, а лишних чипов на экране не будет.
 */
const StatusBlock = ({ title, icon, entries, scale = 1 }) => {
    const items = Array.isArray(entries) ? entries : [];
    const nameSize = `clamp(1rem, ${(1.25 * scale).toFixed(2)}vw, ${(1.375 * scale).toFixed(3)}rem)`;
    return (
        <div className="flex min-h-0 flex-col">
            <div className="mb-2 flex items-center gap-2.5 text-[15px] font-semibold text-slate-500">
                <FaIcon className={`fas ${icon}`}></FaIcon>
                <span>{title}</span>
            </div>
            {items.length === 0 ? (
                <div className="py-1.5 text-[15px] text-slate-400">Никого</div>
            ) : (
                <ul className="min-h-0 divide-y divide-slate-100 overflow-y-auto">
                    {items.map((item) => {
                        const style = STATUS_STYLE[item.reason_key];
                        const showReason = Boolean(style) && item.reason_key !== 'break';
                        return (
                            <li key={`${item.operator_id ?? item.name}-${item.since ?? ''}`} className="py-3">
                                <div className="flex items-start gap-2">
                                    <span className="min-w-0 leading-snug text-slate-800" style={{ fontSize: nameSize }}>
                                        {item.name}
                                    </span>
                                    {showReason ? (
                                        <span className={`mt-0.5 shrink-0 rounded-md px-2 py-0.5 text-[12px] font-medium ${style.chip}`}>
                                            {item.reason}
                                        </span>
                                    ) : null}
                                </div>
                                <div className="mt-0.5 text-[14px] font-medium tabular-nums text-slate-400">
                                    {formatDuration(item.seconds)}
                                </div>
                            </li>
                        );
                    })}
                </ul>
            )}
        </div>
    );
};

/** Правая колонка табло: перерывы сверху, перезвон прижат к низу карточки. */
const StatusColumn = ({ now, scale = 1 }) => (
    <div className={`${iosCard} flex flex-col p-5`}>
        <StatusBlock title="На перерыве" icon="fa-list-ul" entries={now.break_list} scale={scale} />
        <div className="mt-auto border-t border-slate-200/70 pt-4">
            <StatusBlock title="Перезвон" icon="fa-phone-volume" entries={now.recall_list} scale={scale} />
        </div>
    </div>
);

/*
 * Режимы получателя. Оба стоят в одном расписании — разница только в том, при каких
 * показателях сообщение уходит. «Только при отклонениях» нужен руководству: писать ему
 * каждые четыре часа, когда всё в норме, — тот же шум, что и молчать, когда всё плохо.
 */
const BROADCAST_MODES = [
    { key: 'always', label: 'Каждую отбивку', hint: 'Во все часы расписания' },
    { key: 'deviations', label: 'Только при отклонениях', hint: 'То же расписание, но письмо уходит, только если показатели вне нормы' },
];

const modeLabel = (key) => (BROADCAST_MODES.find((mode) => mode.key === key) || BROADCAST_MODES[0]).label;

/*
 * Что считается отклонением — своё у каждого направления, и это ровно то, что подсвечено на
 * табло. Текст обязателен: режим «только при отклонениях» без него — обещание без содержания,
 * и человек не знает, чего ждать от тишины.
 */
const BROADCAST_DEVIATION_HINT = {
    osnova: () => (
        <>
            Отклонением считаем то же, что подсвечено на табло, но за прошедший час, а не
            накопительно за день: AR вне коридора {AR_MIN_PERCENT}–{AR_MAX_PERCENT}%, SL ниже
            {' '}{Math.round(SL_GOOD_RATIO * 100)}% или Oktell не отвечает и цифры на табло
            замерли. Ночные часы с единичными звонками в тревогу не идут: процент от пяти
            звонков — это случай, а не показатель.
        </>
    ),
    chat: (targetSeconds) => (
        <>
            Отклонением считаем то же, что подсвечено на табло: первый ответ дольше цели
            {' '}{formatMinutes(targetSeconds || 120)} или источник чатов не отвечает и цифры на
            табло замерли. Ночные часы с единичными обращениями в тревогу не идут: среднее
            по паре чатов — это случай, а не показатель.
        </>
    ),
};

const ModeSwitch = (props) => <SegmentedSwitch options={BROADCAST_MODES} {...props} />;

/* Чьи показатели получает чат: весь отдел или одна группа («Табло ОП», 23.09.2026).
   Значение — id группы или null. Подписи и порядок присылает сервер — те же, что у фильтра
   групп на стене, чтобы здесь не завелась вторая копия каталога групп. */
const BroadcastGroupSelect = ({ groups, value, disabled, onChange }) => (
    <select
        className={`${iosInput} w-auto min-w-[9rem]`}
        disabled={disabled}
        value={value ? String(value) : ''}
        onChange={(event) => onChange(event.target.value ? Number(event.target.value) : null)}
        title="Чьи показатели получает этот чат"
    >
        <option value="">Весь отдел</option>
        {groups.map((group) => (
            <option key={group.id} value={group.id}>{group.label}</option>
        ))}
    </select>
);

/** Строка истории «кто менял» человеческим языком. */
const historyLine = (settings) => {
    const title = settings?.chat_title || settings?.chat_id || 'чат';
    const mode = modeLabel(settings?.mode).toLowerCase();
    const state = settings?.is_enabled ? 'отправка включена' : 'отправка выключена';
    if (settings?.action === 'added') return `добавил чат «${title}» — ${mode}`;
    if (settings?.action === 'removed') return `убрал чат «${title}»`;
    if (settings?.action === 'changed') return `изменил чат «${title}» — ${mode}, ${state}`;
    // Записи, сделанные до перехода на список получателей: там был один чат и один тумблер.
    return `${settings?.is_enabled ? 'включил отправку' : 'выключил отправку'}`
        + (settings?.chat_title ? `, чат «${settings.chat_title}»` : '');
};

/*
 * Журнал выходов на перерыв мимо графика (задача #114).
 *
 * Сами нарушения находит бэкенд раз в час и в тот же час пишет о них в отбивку табло; здесь —
 * их полный список «для дальнейшего учёта», который в сообщение не помещается. Список живёт в
 * модалке, а не на самом табло: экран висит на стене и показывает нагрузку линии, а разбор
 * персональной дисциплины смотрят по запросу.
 */
const BREAK_VIOLATION_PERIODS = [
    { key: 'today', label: 'Сегодня', days: 1 },
    { key: 'week', label: '7 дней', days: 7 },
    { key: 'month', label: '30 дней', days: 30 },
];

/** «1 нарушение / 2 нарушения / 5 нарушений» — иначе счётчик читается как опечатка. */
const plural = (count, one, few, many) => {
    const value = Math.abs(Number(count) || 0);
    if (value % 10 === 1 && value % 100 !== 11) return one;
    if (value % 10 >= 2 && value % 10 <= 4 && !(value % 100 >= 12 && value % 100 <= 14)) return few;
    return many;
};

/** Минуты от полуночи -> «14:05». Пусто -> null: Number(null) даёт 0, то есть ложные «00:00». */
const minutesToClock = (value) => {
    if (value === null || value === undefined || value === '' || !Number.isFinite(Number(value))) return null;
    const total = ((Math.round(Number(value)) % 1440) + 1440) % 1440;
    return `${String(Math.floor(total / 60)).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`;
};

/* Чем именно перерыв разошёлся с графиком. Формулировки те же, что уходят в Telegram. */
const breakViolationDetail = (item) => {
    if (item?.kind === 'not_planned') return 'перерывов в графике на этот день нет';
    if (item?.kind === 'no_shift') return 'смены в графике на этот день нет';
    const planned = minutesToClock(item?.planned_start_minutes);
    return planned ? `по графику в ${planned}` : 'в графике на это время перерыва нет';
};

const BreakViolationsModal = ({ open, onClose, direction, directionLabel,
                               apiBaseUrl, withAccessTokenHeader, showToast,
                               endpoint = '/api/szov_wallboard/break_violations' }) => {
    const [period, setPeriod] = useState('today');
    const [state, setState] = useState(null);
    const [loading, setLoading] = useState(false);
    const headersRef = useRef(withAccessTokenHeader);
    headersRef.current = withAccessTokenHeader;
    // showToast приходит новой функцией на каждый рендер родителя (а он перерисовывается раз
    // в 15 с по опросу табло) — в зависимостях эффекта это перезапрашивало бы журнал.
    const toastRef = useRef(showToast);
    toastRef.current = showToast;

    useEffect(() => {
        if (!open) return undefined;
        const days = (BREAK_VIOLATION_PERIODS.find((item) => item.key === period) || BREAK_VIOLATION_PERIODS[0]).days;
        const to = isoDate(new Date());
        const from = isoDate(new Date(Date.now() - (days - 1) * 864e5));
        let cancelled = false;
        setLoading(true);
        const build = headersRef.current;
        const headers = build ? build({ Accept: 'application/json' }) : { Accept: 'application/json' };
        // Адрес ручки — снаружи: у Тез КЦ она своя, потому что и права там свои (журнал
        // отдела смотрит его руководитель, а не глава СЗоВ). Правило сверки при этом одно
        // на всех, поэтому форма списка общая.
        fetch(`${apiBaseUrl}${endpoint}`
            + `?date_from=${from}&date_to=${to}&direction=${direction}`, {
            headers, credentials: 'include',
        })
            .then(async (response) => {
                const data = await response.json().catch(() => ({}));
                if (!response.ok) throw new Error(data?.error || `Сервер ответил ${response.status}`);
                return data;
            })
            .then((data) => { if (!cancelled) setState(data); })
            .catch((error) => {
                if (!cancelled) toastRef.current?.(error.message || 'Не удалось загрузить журнал', 'error');
            })
            .finally(() => { if (!cancelled) setLoading(false); });
        return () => { cancelled = true; };
    }, [open, period, direction, apiBaseUrl, endpoint]);

    const violations = state?.violations || [];

    /* Дни сверху вниз, внутри дня — по времени. Группировку считаем из уже полученного
       списка, а не отдельным запросом. */
    const byDay = useMemo(() => {
        const groups = new Map();
        violations.forEach((item) => {
            const day = item.violation_date || String(item.started_at || '').slice(0, 10);
            if (!groups.has(day)) groups.set(day, []);
            groups.get(day).push(item);
        });
        return [...groups.entries()].sort((a, b) => (a[0] < b[0] ? 1 : -1));
    }, [violations]);

    const operators = useMemo(
        () => new Set(violations.map((item) => item.operator_id)).size,
        [violations],
    );

    const rules = state?.rules;
    /* Сколько человек за период работали без смены в графике. Их перерывы сверять не с чем,
       и в списке их нет — но и молчать нельзя: пустой журнал читался бы как «все по графику»,
       хотя проверка по ним просто не работала. */
    const unscheduled = state?.unscheduled;
    return (
        <IosModal
            open={open}
            onClose={onClose}
            title={`Перерывы не по графику · ${directionLabel}`}
            subtitle={rules
                ? `Перерыв короче ${rules.min_minutes} мин не считаем, допуск к плановому времени ±${rules.tolerance_minutes} мин`
                : 'Сверка фактических перерывов с «Графиками работы»'}
            maxWidth="max-w-3xl"
            footer={<button type="button" className={iosBtnSecondary} onClick={onClose}>Готово</button>}
        >
            <div className="space-y-4">
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <SegmentedSwitch
                        value={period}
                        options={BREAK_VIOLATION_PERIODS}
                        disabled={loading}
                        onChange={setPeriod}
                    />
                    {violations.length > 0 ? (
                        <div className="text-[13px] tabular-nums text-slate-500">
                            {`${formatInt(violations.length)} `}
                            {plural(violations.length, 'нарушение', 'нарушения', 'нарушений')}
                            {` у ${formatInt(operators)} `}
                            {plural(operators, 'оператора', 'операторов', 'операторов')}
                        </div>
                    ) : null}
                </div>

                {unscheduled?.days ? (
                    <div className="rounded-2xl bg-slate-100/70 px-4 py-3 text-[13px] text-slate-500">
                        {`У части сотрудников смен в графике за период нет — их перерывы не сверялись `}
                        {`(дней с такими: ${formatInt(unscheduled.days)}, `}
                        {`до ${formatInt(unscheduled.operators_max)} `}
                        {plural(unscheduled.operators_max, 'человека', 'человек', 'человек')}
                        {' в день). Как только график заполнят, они попадут в проверку сами.'}
                    </div>
                ) : null}

                {loading && !state ? (
                    <div className="py-6 text-center text-[13px] text-slate-500">Загружаем журнал…</div>
                ) : violations.length === 0 ? (
                    <div className={`${iosCard} px-4 py-5 text-[13.5px] text-slate-500`}>
                        Нарушений нет: все перерывы за период шли по графику.
                    </div>
                ) : byDay.map(([day, items]) => (
                    <div key={day} className="space-y-2">
                        <div className="px-1 text-[12px] font-semibold uppercase tracking-wide text-slate-400">
                            {day.split('-').reverse().join('.')}
                        </div>
                        <div className={`${iosCard} divide-y divide-slate-100`}>
                            {items.map((item) => (
                                <div key={item.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 px-4 py-3">
                                    <span className="w-12 shrink-0 text-[14px] font-semibold text-slate-900 tabular-nums">
                                        {String(item.started_at || '').slice(11, 16)}
                                    </span>
                                    <span className="min-w-[10rem] flex-1 truncate text-[14px] text-slate-900">
                                        {item.operator_name || `Оператор ${item.operator_id}`}
                                    </span>
                                    <span className="text-[13px] text-slate-500">{breakViolationDetail(item)}</span>
                                    {Number.isFinite(Number(item.duration_minutes)) ? (
                                        <span className="text-[13px] text-slate-400 tabular-nums">
                                            {item.duration_minutes} мин
                                        </span>
                                    ) : null}
                                </div>
                            ))}
                        </div>
                    </div>
                ))}
            </div>
        </IosModal>
    );
};

/*
 * Кнопка «Перерывы» вместе со своей модалкой — по образцу «Отбивки»: направление получает
 * готовый узел и не держит у себя ни состояния, ни портала.
 */
/*
 * Кнопка «Перерывы» со своим журналом. Экспортируется: «Табло Тез КЦ» ставит её в свою шапку
 * с direction="tez" и своим адресом ручки. Правило сверки одно на компанию, поэтому и список
 * обязан выглядеть и читаться одинаково — копия этой разметки разошлась бы с оригиналом ровно
 * там, где однажды починили одно.
 */
export const BreakViolationsControls = ({ direction, apiBaseUrl, withAccessTokenHeader, showToast,
                                         directionLabel = null, endpoint = undefined }) => {
    const [open, setOpen] = useState(false);
    return (
        <>
            <button type="button" className={iosBtnGhost} onClick={() => setOpen(true)}>
                <FaIcon className="fas fa-user-clock"></FaIcon>
                Перерывы
            </button>
            {createPortal(
                <BreakViolationsModal
                    open={open}
                    onClose={() => setOpen(false)}
                    direction={direction}
                    directionLabel={directionLabel
                        || wallboardDirection(direction === 'chat' ? 'chat' : 'osnova').label}
                    apiBaseUrl={apiBaseUrl}
                    withAccessTokenHeader={withAccessTokenHeader}
                    showToast={showToast}
                    endpoint={endpoint}
                />,
                document.body,
            )}
        </>
    );
};

/*
 * Настройка отбивки показателей в Telegram. Живёт в модалке, а не на самом табло:
 * табло смотрят, а не настраивают, и форма поверх экрана, который висит на стене, — лишний шум.
 */
const BroadcastModal = ({ open, onClose, direction, directionLabel, deviationHint,
                         apiBaseUrl, withAccessTokenHeader, showToast,
                         title = 'Отбивка показателей', withModes = true }) => {
    const [state, setState] = useState(null);
    const [busy, setBusy] = useState(false);
    const [draftChat, setDraftChat] = useState('');
    const [draftMode, setDraftMode] = useState('always');
    const [draftGroup, setDraftGroup] = useState('');
    const [historyOpen, setHistoryOpen] = useState(false);
    const headersRef = useRef(withAccessTokenHeader);
    headersRef.current = withAccessTokenHeader;
    // showToast приходит новой функцией на каждый рендер родителя (а он перерисовывается
    // раз в 15 с по опросу табло). В зависимостях эффекта это дало бы лишний GET на каждый
    // тик, поэтому держим её в ref.
    const toastRef = useRef(showToast);
    toastRef.current = showToast;

    const request = useCallback(async (method, body) => {
        const build = headersRef.current;
        const headers = build ? build({ Accept: 'application/json' }) : { Accept: 'application/json' };
        if (body) headers['Content-Type'] = 'application/json';
        // Направление — в адресе: список получателей, расписание и история у «Линии» и
        // «Чата» свои, а эндпоинт один.
        const response = await fetch(
            `${apiBaseUrl}/api/szov_wallboard/broadcast?direction=${encodeURIComponent(direction)}`, {
                method,
                headers,
                credentials: 'include',
                body: body ? JSON.stringify(body) : undefined,
            });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data?.error || `Сервер ответил ${response.status}`);
        return data;
    }, [apiBaseUrl, direction]);

    // Список тянем при каждом открытии: бота могли добавить в новую группу, пока модалка закрыта.
    useEffect(() => {
        if (!open) return undefined;
        let cancelled = false;
        request('GET')
            .then((data) => { if (!cancelled) setState(data); })
            .catch((error) => {
                if (!cancelled) toastRef.current?.(error.message || 'Не удалось загрузить настройку', 'error');
            });
        return () => { cancelled = true; };
    }, [open, request]);

    const save = async (method, body, successText) => {
        setBusy(true);
        try {
            setState(await request(method, body));
            if (successText) showToast?.(successText, 'success');
        } catch (error) {
            showToast?.(error.message || 'Не удалось сохранить', 'error');
        } finally {
            setBusy(false);
        }
    };

    // target — { chat_id } для группы или { personal: true } для проверки личной отбивки.
    const sendNow = async (target) => {
        setBusy(true);
        try {
            const build = headersRef.current;
            const headers = build ? build({ Accept: 'application/json' }) : { Accept: 'application/json' };
            headers['Content-Type'] = 'application/json';
            const response = await fetch(`${apiBaseUrl}/api/szov_wallboard/broadcast_test`, {
                method: 'POST',
                headers,
                credentials: 'include',
                body: JSON.stringify({ ...target, direction }),
            });
            const data = await response.json().catch(() => ({}));
            if (!response.ok) throw new Error(data?.error || `Сервер ответил ${response.status}`);
            showToast?.('Отбивка отправлена', 'success');
        } catch (error) {
            showToast?.(error.message || 'Не удалось отправить', 'error');
        } finally {
            setBusy(false);
        }
    };

    const recipients = state?.recipients || [];
    const chats = state?.chats || [];
    const sendTimes = state?.send_times || [];
    const personal = state?.personal || null;
    // Группы присылает только табло ОП: у остальных табло групп нет, и выбора тоже нет.
    const groups = state?.groups || [];
    // Групп-получателей человеку может быть не открыто вовсе (поимённый доступ «только лично» к
    // отбивке «Чата» ОП): тогда в форме одна строка «Лично мне». Старый сервер поля не шлёт —
    // значит, группы открыты, как было.
    const groupsAllowed = state?.groups_allowed !== false;

    // Чат, который уже получает отбивку, второй раз не предлагаем: дублей быть не должно.
    const available = useMemo(() => {
        const taken = new Set(recipients.map((item) => String(item.chat_id)));
        return chats.filter((chat) => !taken.has(String(chat.chat_id)));
    }, [chats, recipients]);

    const addRecipient = () => {
        const picked = available.find((chat) => String(chat.chat_id) === draftChat);
        if (!picked) return;
        setDraftChat('');
        setDraftMode('always');
        setDraftGroup('');
        save('POST', {
            chat_id: picked.chat_id,
            chat_title: picked.title || picked.username || String(picked.chat_id),
            // Направление без режимов (withModes={false}) всё равно
            // обязано положить в базу допустимое значение: режим там NOT NULL с CHECK.
            mode: withModes ? draftMode : 'always',
            is_enabled: true,
            ...(groups.length ? { group_id: draftGroup || null } : {}),
        }, 'Группа добавлена');
    };

    return (
        <IosModal
            open={open}
            onClose={onClose}
            title={title}
            subtitle={`${directionLabel} · расписание ${sendTimes.join(', ') || '—'} · Алматы`}
            maxWidth="max-w-3xl"
            footer={<button type="button" className={iosBtnSecondary} onClick={onClose}>Готово</button>}
        >
            {!state ? (
                <div className="py-6 text-center text-[13px] text-slate-500">Загружаем настройку…</div>
            ) : (
                <div className="space-y-5">
                    {/* Отбивка лично себе. Строку присылает сервер — у «Тез КЦ» и «Табло ОП ·
                        Чат», и только админу или супер-админу, которому раздел виден; у остальных
                        направлений и ролей её нет вовсе. Выключить можно и без Telegram:
                        переключатель гаснет лишь на включение. */}
                    {personal ? (
                        <div className={`${iosCard} divide-y divide-slate-100`}>
                            <div className="flex flex-wrap items-center gap-3 px-4 py-3.5">
                                <div className="min-w-[10rem] flex-1">
                                    <div className="text-[14px] font-medium text-slate-900">Лично мне в Telegram</div>
                                    <div className="mt-0.5 text-[12px] text-slate-400">
                                        То же сообщение, что уходит группам, — вам в личные сообщения
                                    </div>
                                </div>
                                {/* Режим — как у группы: отбивка табло идёт каждый час круглые
                                    сутки, и без выбора в личку падало бы 24 сообщения в сутки. */}
                                {personal.enabled && withModes ? (
                                    <ModeSwitch
                                        value={personal.mode || 'always'}
                                        disabled={busy}
                                        onChange={(mode) => save('POST', { personal_mode: mode }, 'Режим изменён')}
                                    />
                                ) : null}
                                {personal.enabled ? (
                                    <button
                                        type="button"
                                        className={iosBtnGhost}
                                        disabled={busy || !personal.telegram_connected}
                                        title="Отправить мне прямо сейчас"
                                        onClick={() => sendNow({ personal: true })}
                                    >
                                        <FaIcon className="fas fa-paper-plane"></FaIcon>
                                    </button>
                                ) : null}
                                <IosToggle
                                    checked={Boolean(personal.enabled)}
                                    disabled={busy || (!personal.enabled && !personal.telegram_connected)}
                                    onChange={(next) => save(
                                        'POST',
                                        { personal: next },
                                        next ? 'Отбивка будет приходить вам лично' : 'Личная отбивка выключена',
                                    )}
                                />
                            </div>
                            {personal.telegram_connected ? null : (
                                <div className="px-4 py-3 text-[12.5px] leading-relaxed text-amber-700">
                                    К вашей учётной записи не привязан Telegram — отправлять некуда.
                                    Привязка делается в боте портала: войдите в него своим логином.
                                </div>
                            )}
                        </div>
                    ) : null}

                    {groupsAllowed ? (<>
                    <div className={`${iosCard} divide-y divide-slate-100`}>
                        {recipients.length === 0 ? (
                            <div className="px-4 py-5 text-[13.5px] text-slate-500">
                                {personal?.enabled
                                    ? 'Групп-получателей пока нет.'
                                    : 'Отбивка никуда не уходит: получателей пока нет.'}
                            </div>
                        ) : recipients.map((item) => (
                            <div key={item.chat_id} className="flex flex-wrap items-center gap-3 px-4 py-3.5">
                                <div className="min-w-[10rem] flex-1">
                                    <div className="flex items-center gap-2">
                                        <span className="truncate text-[14px] font-medium text-slate-900">
                                            {item.chat_title || item.chat_id}
                                        </span>
                                        {item.is_enabled ? null : <IosBadge tone="slate">выключена</IosBadge>}
                                    </div>
                                    <div className="mt-0.5 text-[12px] text-slate-400">
                                        {[item.updated_by_name, String(item.updated_at || '').replace('T', ' ').slice(0, 16)]
                                            .filter(Boolean).join(' · ')}
                                    </div>
                                </div>
                                {groups.length ? (
                                    <BroadcastGroupSelect
                                        groups={groups}
                                        value={item.group_id}
                                        disabled={busy}
                                        onChange={(groupId) => save(
                                            'POST',
                                            { chat_id: item.chat_id, group_id: groupId },
                                            groupId ? 'Чат будет получать показатели группы' : 'Чат будет получать весь отдел',
                                        )}
                                    />
                                ) : null}
                                {/* Направление без режимов переключатель не показывает вовсе:
                                    выбор, который ни на что не влияет, — обещание без
                                    содержания. */}
                                {withModes ? (
                                    <ModeSwitch
                                        value={item.mode}
                                        disabled={busy}
                                        onChange={(mode) => save('POST', { chat_id: item.chat_id, mode }, 'Режим изменён')}
                                    />
                                ) : null}
                                <IosToggle
                                    checked={Boolean(item.is_enabled)}
                                    disabled={busy}
                                    onChange={(next) => save(
                                        'POST',
                                        { chat_id: item.chat_id, is_enabled: next },
                                        next ? 'Отправка включена' : 'Отправка выключена',
                                    )}
                                />
                                <button
                                    type="button"
                                    className={iosBtnGhost}
                                    disabled={busy}
                                    title="Отправить в этот чат прямо сейчас"
                                    onClick={() => sendNow({ chat_id: item.chat_id })}
                                >
                                    <FaIcon className="fas fa-paper-plane"></FaIcon>
                                </button>
                                <button
                                    type="button"
                                    className={`${iosBtnGhost} text-rose-500 hover:bg-rose-50`}
                                    disabled={busy}
                                    title="Убрать группу из получателей"
                                    onClick={() => save('DELETE', { chat_id: item.chat_id }, 'Группа убрана')}
                                >
                                    <FaIcon className="fas fa-trash"></FaIcon>
                                </button>
                            </div>
                        ))}
                    </div>

                    <div className={`${iosCard} space-y-3 p-4`}>
                        <div className="text-[13px] font-semibold text-slate-500">Добавить группу</div>
                        <div className="flex flex-wrap items-end gap-3">
                            <label className="min-w-[14rem] flex-1">
                                <div className="mb-1.5 text-[12.5px] text-slate-500">Чат</div>
                                <select
                                    className={iosInput}
                                    disabled={busy || available.length === 0}
                                    value={draftChat}
                                    onChange={(event) => setDraftChat(event.target.value)}
                                >
                                    <option value="">Выберите чат</option>
                                    {available.map((chat) => (
                                        <option key={chat.chat_id} value={chat.chat_id}>
                                            {chat.title || chat.username || chat.chat_id}
                                        </option>
                                    ))}
                                </select>
                            </label>
                            {groups.length ? (
                                <div>
                                    <div className="mb-1.5 text-[12.5px] text-slate-500">Показатели</div>
                                    <BroadcastGroupSelect groups={groups} value={draftGroup || null} disabled={busy}
                                        onChange={(groupId) => setDraftGroup(groupId ? String(groupId) : '')} />
                                </div>
                            ) : null}
                            {withModes ? (
                                <div>
                                    <div className="mb-1.5 text-[12.5px] text-slate-500">Когда отправлять</div>
                                    <ModeSwitch value={draftMode} disabled={busy} onChange={setDraftMode} />
                                </div>
                            ) : null}
                            <button type="button" className={iosBtnPrimary} disabled={busy || !draftChat} onClick={addRecipient}>
                                <FaIcon className="fas fa-plus"></FaIcon>
                                Добавить
                            </button>
                        </div>
                        {chats.length === 0 ? (
                            <div className="text-[12.5px] text-amber-700">
                                Список пуст: добавьте бота в нужную группу — он появится здесь сам.
                            </div>
                        ) : available.length === 0 ? (
                            <div className="text-[12.5px] text-slate-400">
                                Все известные боту группы уже получают отбивку.
                            </div>
                        ) : null}
                    </div>
                    </>) : null}

                    <div className="px-1 text-[12.5px] leading-relaxed text-slate-500">
                        {deviationHint}
                    </div>

                    {groupsAllowed ? (
                    <div>
                        <button type="button" className={iosBtnGhost} onClick={() => setHistoryOpen((value) => !value)}>
                            <FaIcon className={`fas ${historyOpen ? 'fa-chevron-up' : 'fa-chevron-down'}`}></FaIcon>
                            Кто менял
                        </button>
                        {historyOpen ? (
                            (state.history || []).length === 0 ? (
                                <div className="px-1 py-2 text-[13px] text-slate-400">Изменений пока не было</div>
                            ) : (
                                <ul className="mt-1 divide-y divide-slate-100 text-[13px]">
                                    {(state.history || []).map((item) => (
                                        <li key={`${item.changed_at}-${item.changed_by}`} className="flex flex-wrap justify-between gap-2 py-2">
                                            <span className="text-slate-700">
                                                {item.changed_by_name || 'Неизвестно'}
                                                <span className="text-slate-400">{' · '}{historyLine(item.settings)}</span>
                                            </span>
                                            <span className="tabular-nums text-slate-400">
                                                {String(item.changed_at || '').replace('T', ' ').slice(0, 16)}
                                            </span>
                                        </li>
                                    ))}
                                </ul>
                            )
                        ) : null}
                    </div>
                    ) : null}
                </div>
            )}
        </IosModal>
    );
};

/*
 * Кнопка «Отбивка» вместе со своей модалкой — одна на оба направления. Различается только
 * `direction`, который уезжает в запросы: получатели, расписание и история у направлений
 * свои, а форма, права и поведение общие. Копировать эти двадцать строк во второе
 * направление нельзя — разойдутся ровно там, где однажды починили одно.
 *
 * Модалка идёт через портал, как и полноэкранный режим: она не должна зависеть от
 * вертикальных отступов шапки, а шапка рисуется во всех состояниях экрана.
 */
/*
 * Кнопка «Отбивка» с модалкой получателей. Экспортируется: «Табло ОП» ставит её в свою
 * шапку с direction="op" — ручки настройки общие на все направления. Подпись направления
 * и подсказку отклонений ОП передаёт сам (directionLabel, deviationHint): в справочнике
 * направлений СЗоВ его нет намеренно — иначе он появился бы третьим в переключателе.
 */
export const BroadcastControls = ({ direction, targetSeconds, apiBaseUrl, withAccessTokenHeader,
                                   showToast, directionLabel = null, deviationHint = null,
                                   modalTitle = undefined, withModes = true }) => {
    const [broadcastOpen, setBroadcastOpen] = useState(false);
    const label = directionLabel || wallboardDirection(direction).label;
    const defaultHint = BROADCAST_DEVIATION_HINT[direction] || BROADCAST_DEVIATION_HINT.osnova;
    const hint = deviationHint ? () => deviationHint : defaultHint;
    return (
        <>
            <button type="button" className={iosBtnGhost} onClick={() => setBroadcastOpen(true)}>
                <FaIcon className="fas fa-paper-plane"></FaIcon>
                Отбивка
            </button>
            {createPortal(
                <BroadcastModal
                    open={broadcastOpen}
                    onClose={() => setBroadcastOpen(false)}
                    direction={direction}
                    directionLabel={label}
                    deviationHint={hint(targetSeconds)}
                    apiBaseUrl={apiBaseUrl}
                    withAccessTokenHeader={withAccessTokenHeader}
                    showToast={showToast}
                    title={modalTitle}
                    withModes={withModes}
                />,
                document.body,
            )}
        </>
    );
};

/** Само табло. Выделено в компонент, чтобы встроенный и полноэкранный режим шли одной разметкой. */
const WallboardBody = ({ snapshot, scale }) => {
    const now = snapshot?.now || {};

    // Тренинг и тех.причина отдельных плиток не имеют — чтобы люди в этих статусах не
    // пропадали из виду, показываем их приглушённой строкой, но только когда они есть.
    const asideParts = [
        [Number(now.operators_on_training) || 0, 'на тренинге'],
        [Number(now.operators_on_tech) || 0, 'по тех.причине'],
        [Number(now.operators_other) || 0, 'в прочих статусах (резерв, нет на месте)'],
    ].filter(([count]) => count > 0).map(([count, label]) => `${formatInt(count)} ${label}`);

    return (
        // Две колонки: показатели слева, статусы операторов узкой колонкой справа во всю высоту.
        // На узком экране колонка уезжает вниз.
        <div
            className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1fr)_19rem]"
            style={{ fontFamily: APPLE_FONT }}
        >
            <div className="space-y-4">
            <Section icon="fa-bolt" title="Ключевые показатели · сейчас">
                <Grid>
                    <MetricKeyTile metricKey="queue" snapshot={snapshot} scale={scale} />
                    <MetricKeyTile metricKey="ar_ratio" snapshot={snapshot} scale={scale} />
                    <MetricKeyTile metricKey="operators_online" snapshot={snapshot} scale={scale} />
                    <MetricKeyTile metricKey="operators_on_break" snapshot={snapshot} scale={scale} />
                </Grid>
            </Section>

            <Section icon="fa-chart-bar" title="Показатели за день">
                <Grid>
                    <MetricStatTile metricKey="served_pair" snapshot={snapshot} scale={scale} />
                    <MetricStatTile metricKey="lost" snapshot={snapshot} scale={scale} />
                    <MetricStatTile metricKey="sl_ratio" snapshot={snapshot} scale={scale} />
                    <MetricStatTile metricKey="asa_seconds" snapshot={snapshot} scale={scale} />
                </Grid>
            </Section>

            <Section icon="fa-headset" title="Операторы">
                <Grid>
                    <MetricStatTile metricKey="operators_free" snapshot={snapshot} scale={scale} />
                    <MetricStatTile metricKey="operators_talking" snapshot={snapshot} scale={scale} />
                    <MetricStatTile metricKey="avg_talk_seconds" snapshot={snapshot} scale={scale} />
                    <MetricStatTile metricKey="operators_on_recall" snapshot={snapshot} scale={scale} />
                </Grid>
                {asideParts.length > 0 ? (
                    <div className="mt-3 px-1 text-[14px] text-slate-400">
                        Ещё {asideParts.join(' · ')}
                    </div>
                ) : null}
            </Section>
            </div>

            <StatusColumn now={now} scale={scale} />
        </div>
    );
};

/*
 * Направления табло. «Линия» — входящая линия Oktell, «Чат» — Chat2Desk: разные источники,
 * разный темп опроса и разный набор показателей, поэтому каждое направление живёт своим
 * компонентом со своим снимком. Рисуется всегда только выбранное — иначе закрытое направление
 * продолжало бы опрашивать свой источник впустую (а квота Chat2Desk общая на компанию).
 *
 * Подписи и подсказки берём из общего каталога, а не описываем здесь второй раз: тот же
 * каталог питает виджет, и разъехавшиеся названия одного направления — готовая путаница.
 */
const DIRECTIONS = WALLBOARD_DIRECTION_LIST;

const directionStorageKey = (userId) => `otp:szov-wallboard-direction${userId ? `:${userId}` : ''}`;

const readStoredDirection = (userId) => {
    if (typeof window === 'undefined') return DIRECTIONS[0].key;
    try {
        const stored = window.localStorage.getItem(directionStorageKey(userId));
        return DIRECTIONS.some((item) => item.key === stored) ? stored : DIRECTIONS[0].key;
    } catch (error) {
        return DIRECTIONS[0].key;
    }
};

const writeStoredDirection = (userId, direction) => {
    if (typeof window === 'undefined') return;
    try {
        window.localStorage.setItem(directionStorageKey(userId), direction);
    } catch (error) {
        // Выбор направления — предпочтение браузера: не сохранилось, откроется «Линия».
    }
};

/*
 * Шапка у обоих направлений одна: заголовок, переключатель, пометка о замерших данных, кнопки.
 * Различаются только подпись под заголовком и набор кнопок в `children`: у «Линии» это
 * отбивка, у «Чата» — отбивка и выгрузка в Excel.
 */
const WallboardHeader = ({
    subtitle, direction, onDirectionChange, staleNotice, loading, onRefresh, onFullscreen,
    widgetOpen, onToggleWidget, children,
}) => (
    <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
            <h1 className="text-[26px] font-semibold text-slate-900">Табло СЗоВ</h1>
            <p className="mt-1 text-[14px] text-slate-500">{subtitle}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
            <SegmentedSwitch value={direction} options={DIRECTIONS} onChange={onDirectionChange} />
            {staleNotice ? (
                <span className="rounded-full bg-amber-50 px-3 py-1 text-[12px] font-medium text-amber-700 ring-1 ring-amber-200">
                    {staleNotice}
                </span>
            ) : null}
            <button type="button" className={iosBtnGhost} onClick={() => onRefresh()} disabled={loading}>
                <FaIcon className="fas fa-rotate"></FaIcon>
                Обновить
            </button>
            {children}
            {/* Виджет — отдельное окно поверх других окон, и оно остаётся открытым после ухода
                из раздела: он для того и нужен, чтобы следить за линией или чатами, занимаясь
                другим. Набор показателей выбирается в самом окне, у каждого направления свой. */}
            {onToggleWidget ? <WidgetButton direction={direction} widgetOpen={widgetOpen}
                                            onToggleWidget={onToggleWidget} /> : null}
            <button type="button" className={iosBtnGhost} onClick={onFullscreen}>
                <FaIcon className="fas fa-expand"></FaIcon>
                На весь экран
            </button>
        </div>
    </div>
);

/*
 * Кнопка виджета. Открытое окно всегда одно, поэтому кнопка «зажата» только у того направления,
 * чей виджет сейчас открыт; нажатие на соседнем направлении переоткрывает окно под него.
 * Экспортируется: «Табло ОП» ставит в шапку ту же кнопку со своим направлением.
 */
export const WidgetButton = ({ direction, widgetOpen, onToggleWidget }) => {
    // Умеет ли браузер окно поверх других, выясняем здесь, чтобы кнопка не обещала того, чего не будет.
    const supported = useMemo(() => canOpenWallboardWidget(), []);
    const isOpen = widgetOpen === direction;
    return (
        <button
            type="button"
            className={`${iosBtnGhost} disabled:opacity-40 ${isOpen ? 'bg-slate-100 text-slate-900' : ''}`}
            disabled={!supported}
            title={supported
                ? 'Окно поверх других программ: выберите в нём, что мониторить'
                : 'Окно поверх других программ умеют Chrome и Edge — в этом браузере недоступно'}
            onClick={() => onToggleWidget(isOpen ? null : direction)}
        >
            <FaIcon className="fas fa-picture-in-picture"></FaIcon>
            {isOpen ? 'Виджет открыт' : 'Виджет'}
        </button>
    );
};

/** Пустые состояния (грузим / источник молчит) — одни на оба направления. */
const WallboardPlaceholder = ({ header, message, tone = 'muted' }) => (
    <div className="space-y-5" style={{ fontFamily: APPLE_FONT }}>
        {header}
        <div className={`${iosCard} p-6 text-[13px] ${tone === 'error' ? 'text-rose-600' : 'text-slate-500'}`}>
            {message}
        </div>
    </div>
);

/** Направление «Линия»: входящая линия Oktell. sourceSwitch — выбор источника на время переноса. */
const LineWallboard = ({
    apiBaseUrl, withAccessTokenHeader, showToast, canManageBroadcast, widgetOpen, onToggleWidget,
    direction, onDirectionChange, sourceSwitch = null,
}) => {
    // Снимок и опрос общие с виджетом: один запрос к Oktell на оба экрана, одни цифры в обоих.
    const { snapshot, error, loading, refresh } = useSzovWallboardSnapshot({ apiBaseUrl, withAccessTokenHeader });
    const [fullscreen, setFullscreen] = useState(false);

    const staleNotice = useMemo(() => wallboardStaleNotice(snapshot, error), [error, snapshot]);

    const header = (
        <WallboardHeader
            subtitle={`Входящая линия в реальном времени${
                snapshot?.oktell_now ? ` · данные Oktell на ${formatClock(snapshot.oktell_now)}` : ''}`}
            direction={direction}
            onDirectionChange={onDirectionChange}
            staleNotice={staleNotice}
            loading={loading}
            onRefresh={refresh}
            onFullscreen={() => setFullscreen(true)}
            widgetOpen={widgetOpen}
            onToggleWidget={onToggleWidget}
        >
            {sourceSwitch}
            <BreakViolationsControls
                direction="line"
                apiBaseUrl={apiBaseUrl}
                withAccessTokenHeader={withAccessTokenHeader}
                showToast={showToast}
            />
            {canManageBroadcast ? (
                <BroadcastControls
                    direction={direction}
                    apiBaseUrl={apiBaseUrl}
                    withAccessTokenHeader={withAccessTokenHeader}
                    showToast={showToast}
                />
            ) : null}
        </WallboardHeader>
    );

    if (!snapshot) {
        return (
            <WallboardPlaceholder
                header={header}
                message={loading ? 'Загружаем данные Oktell…' : (error || 'Данные недоступны')}
                tone={loading ? 'muted' : 'error'}
            />
        );
    }

    return (
        <div className="space-y-5" style={{ fontFamily: APPLE_FONT }}>
            {header}
            <WallboardBody snapshot={snapshot} scale={1} />
            {fullscreen ? createPortal(
                <FullscreenSheet
                    open
                    wide
                    z={FULLSCREEN_Z}
                    icon="fa-tachometer-alt"
                    title="Табло СЗоВ"
                    subtitle={`${snapshot?.oktell_now ? `Данные Oktell на ${formatClock(snapshot.oktell_now)} · ` : ''}Esc чтобы выйти`}
                    onClose={() => setFullscreen(false)}
                >
                    <WallboardBody snapshot={snapshot} scale={1.5} />
                </FullscreenSheet>,
                document.body,
            ) : null}
        </div>
    );
};

/*
 * Имя файла выгрузки: одна дата на однодневной выгрузке, обе — на периоде. У сегодняшнего дня
 * в имени стоит ещё и момент ДАННЫХ, а не скачивания: две выгрузки подряд в пределах кэша
 * содержат один и тот же снимок и различаться именами не должны. Имя собирает фронт, а не
 * сервер: Content-Disposition через CORS сюда не доходит (в Expose-Headers его нет).
 */
const chatExportFileName = (snapshot, from, to) => {
    const day = (value) => String(value || '').replace(/-/g, '');
    if (from && to && from !== to) return `szov_wallboard_chat_${day(from)}_${day(to)}.xlsx`;
    const single = day(from || to || snapshot?.day);
    const clock = single === day(snapshot?.day)
        ? String(snapshot?.source_now || snapshot?.chat2desk_now || '').slice(11, 16).replace(':', '')
        : '';
    const stamp = [single, clock].filter(Boolean).join('_');
    return `szov_wallboard_chat_${stamp || 'now'}.xlsx`;
};

/*
 * Пресеты периода. «Весь период» здесь не годится: выгрузка качает Chat2Desk по дню на день,
 * и пустой диапазон означал бы «за всё время», чего никто не дождётся.
 */
const chatExportPresets = [
    { label: 'Сегодня', range: () => ({ from: isoDate(new Date()), to: isoDate(new Date()) }) },
    { label: '3 дня', range: () => ({ from: isoDate(new Date(Date.now() - 2 * 864e5)), to: isoDate(new Date()) }) },
    { label: '7 дней', range: () => ({ from: isoDate(new Date(Date.now() - 6 * 864e5)), to: isoDate(new Date()) }) },
];

// Тот же потолок, что на сервере (SZOV_CHAT_EXPORT_MAX_DAYS): просить больше бессмысленно —
// придёт 400. Проверяем и здесь, чтобы «Подтвердить» гасло до запроса, а не после ожидания.
// Неделя — решение владельца: каждый прошедший день качается из Chat2Desk отдельно.
const CHAT_EXPORT_MAX_DAYS = 7;

const rangeDays = (from, to) => {
    if (!from || !to) return 1;
    return Math.round((new Date(to) - new Date(from)) / 864e5) + 1;
};

// Подсказка под «Подтвердить»: у СЗоВ прошедшие дни качаются из Chat2Desk, и о времени ожидания
// говорим до нажатия. Другое табло (чаты «Табло ОП») передаёт свои слова.
const CHAT_EXPORT_HINTS = {
    single: 'Сводка, по часам, люди на линии и состав смены',
    multi: 'Прошедшие дни качаются из Chat2Desk по дню — это займёт до минуты',
};
// Syntony (SZOV-12): прошедшие дни лежат в своей базе — ждать нечего.
const CHAT_EXPORT_HINTS_SYNTONY = {
    single: CHAT_EXPORT_HINTS.single,
    multi: 'Сводка, по дням, по часам и люди на линии',
};

/*
 * Выгрузка показателей направления «Чат» в Excel за выбранный период. Календарь — тот же, что в
 * «Чатах ChatApp», но раскрывается из самой кнопки «Выгрузить», а под ним стоит «Подтвердить»
 * (так попросил владелец): на стене табло чипу с датой места нет, а выгрузка — действие редкое,
 * и период выбирается ровно в момент, когда он нужен.
 * Сегодняшний день сервер берёт из кэша табло (цифры совпадают с экраном и ни одного лишнего
 * запроса к Chat2Desk), прошедшие дни качает по дню на день — поэтому долгий период честно
 * предупреждает о времени под кнопкой.
 */
/*
 * Экспортируется: чаты «Табло ОП» (#367) ставят ту же кнопку со своей ручкой, именем файла,
 * потолком периода и подсказками — календарь и поведение у выгрузок не должны разъезжаться.
 */
export const ChatExportControls = ({ apiBaseUrl, withAccessTokenHeader, showToast, snapshot,
                                     exportPath = '/api/szov_wallboard/chat_export',
                                     fileName = chatExportFileName, maxDays = CHAT_EXPORT_MAX_DAYS,
                                     presets = chatExportPresets, hints = CHAT_EXPORT_HINTS }) => {
    const [open, setOpen] = useState(false);
    const [busy, setBusy] = useState(false);
    const [range, setRange] = useState(() => ({ from: isoDate(new Date()), to: isoDate(new Date()) }));
    const ref = useRef(null);
    // showToast приходит новой функцией на каждый рендер родителя, а он перерисовывается раз в
    // 15 с по опросу табло: держим её в ref, чтобы не тянуть в зависимости.
    const toastRef = useRef(showToast);
    toastRef.current = showToast;
    const snapshotRef = useRef(snapshot);
    snapshotRef.current = snapshot;

    // Клик мимо и Esc закрывают панель — как у чипа-пикера в остальных разделах.
    useEffect(() => {
        if (!open) return undefined;
        const onDown = (event) => {
            if (ref.current && !ref.current.contains(event.target)) setOpen(false);
        };
        const onKey = (event) => { if (event.key === 'Escape') setOpen(false); };
        document.addEventListener('mousedown', onDown);
        document.addEventListener('keydown', onKey);
        return () => {
            document.removeEventListener('mousedown', onDown);
            document.removeEventListener('keydown', onKey);
        };
    }, [open]);

    const days = rangeDays(range.from, range.to);
    const tooLong = days > maxDays;

    const download = useCallback(async (from, to) => {
        setOpen(false);
        setBusy(true);
        try {
            const build = withAccessTokenHeader;
            const query = new URLSearchParams();
            if (from) query.set('date_from', from);
            if (to) query.set('date_to', to);
            const response = await fetch(
                `${apiBaseUrl}${exportPath}?${query.toString()}`,
                { credentials: 'include', headers: build ? build() : {} },
            );
            if (!response.ok) {
                const payload = await response.json().catch(() => ({}));
                throw new Error(payload?.error || `Сервер ответил ${response.status}`);
            }
            const blob = await response.blob();
            const url = window.URL.createObjectURL(blob);
            const link = document.createElement('a');
            link.href = url;
            link.download = fileName(snapshotRef.current, from, to);
            document.body.appendChild(link);
            link.click();
            link.remove();
            window.URL.revokeObjectURL(url);
        } catch (error) {
            toastRef.current?.(`Не удалось выгрузить показатели: ${error?.message || error}`, 'error');
        } finally {
            setBusy(false);
        }
    }, [apiBaseUrl, exportPath, fileName, withAccessTokenHeader]);

    // Сколько ждать, говорим ДО нажатия: сегодня отдаётся из кэша мгновенно, а каждый прошедший
    // день — это отдельная выкачка из Chat2Desk, то есть десятки секунд на неделю.
    const hint = tooLong
        ? `Максимум ${maxDays} ${pluralRu(maxDays, 'сутки', 'суток', 'суток')} за раз — выберите период короче`
        : (days > 1 ? hints.multi : hints.single);

    return (
        <div ref={ref} className="relative">
            <button type="button" className={`${iosBtnGhost} ${open ? 'bg-slate-100 text-slate-900' : ''}`}
                    onClick={() => setOpen((value) => !value)} disabled={busy}
                    title="Показатели табло в Excel за выбранный период">
                <FaIcon className={`fas ${busy ? 'fa-spinner fa-spin' : 'fa-file-excel'}`}></FaIcon>
                {busy ? 'Готовим…' : 'Выгрузить'}
            </button>
            {open ? (
                /* Панель прижата к правому краю кнопки: кнопка стоит у правого края шапки, и
                   раскрытие влево увело бы календарь за экран. */
                <div className="absolute right-0 top-full z-[60] mt-2">
                    <IosDateRangeCalendar
                        from={range.from}
                        to={range.to}
                        max={isoDate(new Date())}
                        presets={presets}
                        onChange={(next) => setRange({ from: next.from || next.to, to: next.to || next.from })}
                        footer={(
                            <div className="mt-2.5 border-t border-slate-100 pt-2.5">
                                <button type="button" className={`${iosBtnPrimary} w-full`} disabled={tooLong}
                                        onClick={() => download(range.from, range.to)}>
                                    <FaIcon className="fas fa-file-excel"></FaIcon>
                                    Подтвердить
                                </button>
                                <p className={`mt-1.5 text-center text-[11px] ${
                                    tooLong ? 'text-rose-500' : 'text-slate-400'}`}>
                                    {rangeLabel(range.from, range.to)} · {hint}
                                </p>
                            </div>
                        )}
                    />
                </div>
            ) : null}
        </div>
    );
};

/*
 * Статус чатника с табло (владелец 09.12.2026): POST /api/szov_wallboard/chat_status — сервер
 * записывает его и отправляет в Syntony тем же путём, что кнопка самого чат-менеджера. Сама отправка
 * — общая с «Табло ОП» · «Чат» (chatStatusMenu.jsx, useChatStatusControl).
 */
const SZOV_CHAT_STATUS_PATH = '/api/szov_wallboard/chat_status';

/** Направление «Чат»: Syntony (SZOV-12), при откате на сервере — Chat2Desk. */
const ChatWallboard = ({ apiBaseUrl, withAccessTokenHeader, showToast, canManageBroadcast,
                        direction, onDirectionChange, widgetOpen, onToggleWidget }) => {
    const { snapshot, error, loading, refresh, reload } = useSzovChatWallboardSnapshot({ apiBaseUrl, withAccessTokenHeader });
    const { pendingIds, setStatus } = useChatStatusControl({ apiBaseUrl, withAccessTokenHeader, showToast, reload,
        path: SZOV_CHAT_STATUS_PATH });
    const [fullscreen, setFullscreen] = useState(false);

    // Источник называет сам снимок: Syntony или (откатом) Chat2Desk.
    const sourceLabel = snapshot?.source_label || 'Chat2Desk';
    const sourceClock = snapshot?.source_now || snapshot?.chat2desk_now;
    // Перерывы с графиком сверяются только по статусам Chat2Desk: по Syntony журнала нарушений нет.
    const syntony = snapshot?.source === 'syntony' || snapshot?.statuses === false;
    const staleNotice = useMemo(() => wallboardStaleNotice(snapshot, error, sourceLabel), [error, snapshot, sourceLabel]);

    const header = (
        <WallboardHeader
            subtitle={`Чаты в реальном времени${
                sourceClock ? ` · данные ${sourceLabel} на ${formatClock(sourceClock)}` : ''}`}
            direction={direction}
            onDirectionChange={onDirectionChange}
            staleNotice={staleNotice}
            loading={loading}
            onRefresh={refresh}
            onFullscreen={() => setFullscreen(true)}
            widgetOpen={widgetOpen}
            onToggleWidget={onToggleWidget}
        >
            {/* Отбивка настраивается и без снимка: получатели и расписание живут на сервере,
                а цифры для сообщения он берёт сам. Цель времени ответа передаём из снимка,
                когда он есть, — иначе подсказка о норме назвала бы значение по умолчанию. */}
            {!syntony ? (
                <BreakViolationsControls
                    direction="chat"
                    apiBaseUrl={apiBaseUrl}
                    withAccessTokenHeader={withAccessTokenHeader}
                    showToast={showToast}
                />
            ) : null}
            {canManageBroadcast ? (
                <BroadcastControls
                    direction={direction}
                    targetSeconds={snapshot?.target_seconds}
                    apiBaseUrl={apiBaseUrl}
                    withAccessTokenHeader={withAccessTokenHeader}
                    showToast={showToast}
                />
            ) : null}
            {/* Пока снимка нет, выгружать нечего: пикер и кнопка появляются вместе с цифрами. */}
            {snapshot ? (
                <ChatExportControls
                    apiBaseUrl={apiBaseUrl}
                    withAccessTokenHeader={withAccessTokenHeader}
                    showToast={showToast}
                    snapshot={snapshot}
                    hints={syntony ? CHAT_EXPORT_HINTS_SYNTONY : CHAT_EXPORT_HINTS}
                />
            ) : null}
        </WallboardHeader>
    );

    if (!snapshot) {
        return (
            <WallboardPlaceholder
                header={header}
                message={loading ? 'Загружаем данные чатов…' : (error || 'Данные недоступны')}
                tone={loading ? 'muted' : 'error'}
            />
        );
    }

    return (
        <div className="space-y-5" style={{ fontFamily: APPLE_FONT }}>
            {header}
            <SzovChatWallboardBody snapshot={snapshot} scale={1} pendingIds={pendingIds} onStatus={setStatus} />
            {fullscreen ? createPortal(
                <FullscreenSheet
                    open
                    wide
                    z={FULLSCREEN_Z}
                    icon="fa-comments"
                    title="Табло СЗоВ · чаты"
                    subtitle={`${sourceClock ? `Данные ${sourceLabel} на ${formatClock(sourceClock)} · ` : ''}Esc чтобы выйти`}
                    onClose={() => setFullscreen(false)}
                >
                    <SzovChatWallboardBody snapshot={snapshot} scale={1.35} pendingIds={pendingIds} onStatus={setStatus} />
                </FullscreenSheet>,
                document.body,
            ) : null}
        </div>
    );
};

// Экран «Линии» на станции — общий с «Табло ОП» (владелец 17.12.2026: «сделать табло как у оп»). Грузится
// отдельно: OpWallboardView сам берёт отсюда отбивку и виджет.
const StationLineBoard = lazy(() => import('./OpWallboardView').then((module) => ({ default: module.StationLineBoard })));

/**
 * «Линия» СЗоВ: до переноса — по Oktell, с первых звонков на станции — табло FreePBX (szovLineSource.js).
 * Монтируется одно: прежнее табло, пока не на экране, Oktell не опрашивает.
 */
const LineDirection = (props) => {
    const { apiBaseUrl, withAccessTokenHeader, showToast, canManageBroadcast, direction, onDirectionChange } = props;
    const { source, pick } = useSzovLineSource({ apiBaseUrl, withAccessTokenHeader });
    const directionSwitch = <SegmentedSwitch value={direction} options={DIRECTIONS} onChange={onDirectionChange} />;
    const sourceSwitch = <SegmentedSwitch value={source} options={LINE_SOURCES} onChange={pick} />;
    const placeholder = (
        <WallboardPlaceholder
            header={(
                <div className="flex flex-wrap items-center justify-between gap-3">
                    <h1 className="text-[26px] font-semibold text-slate-900">Табло СЗоВ</h1>
                    {directionSwitch}
                </div>
            )}
            message="Загружаем табло…"
        />
    );
    if (source === null) return placeholder;
    if (source === 'oktell') return <LineWallboard {...props} sourceSwitch={sourceSwitch} />;
    return (
        <Suspense fallback={placeholder}>
            <StationLineBoard
                apiBaseUrl={apiBaseUrl}
                withAccessTokenHeader={withAccessTokenHeader}
                showToast={showToast}
                board={SZOV_LINE_BOARD}
                widgetOpen={props.widgetOpen}
                onToggleWidget={props.onToggleWidget}
                directionSwitch={<>{directionSwitch}{sourceSwitch}</>}
                actions={(
                    <>
                        <BreakViolationsControls
                            direction="line"
                            apiBaseUrl={apiBaseUrl}
                            withAccessTokenHeader={withAccessTokenHeader}
                            showToast={showToast}
                        />
                        {canManageBroadcast ? (
                            <BroadcastControls
                                direction={direction}
                                apiBaseUrl={apiBaseUrl}
                                withAccessTokenHeader={withAccessTokenHeader}
                                showToast={showToast}
                            />
                        ) : null}
                    </>
                )}
            />
        </Suspense>
    );
};

export default function SzovWallboardView(props) {
    const { user, apiBaseUrl, withAccessTokenHeader, showToast, canManageBroadcast, widgetOpen, onToggleWidget } = props;
    const userId = user?.id;
    // Выбор направления запоминаем: чат-менеджеру незачем каждый раз переключаться с линии.
    const [direction, setDirection] = useState(() => readStoredDirection(userId));

    const changeDirection = useCallback((next) => {
        setDirection(next);
        writeStoredDirection(userId, next);
    }, [userId]);

    if (direction === 'chat') {
        return (
            <ChatWallboard
                apiBaseUrl={apiBaseUrl}
                withAccessTokenHeader={withAccessTokenHeader}
                showToast={showToast}
                canManageBroadcast={canManageBroadcast}
                direction={direction}
                onDirectionChange={changeDirection}
                widgetOpen={widgetOpen}
                onToggleWidget={onToggleWidget}
            />
        );
    }
    return (
        <LineDirection
            apiBaseUrl={apiBaseUrl}
            withAccessTokenHeader={withAccessTokenHeader}
            showToast={showToast}
            canManageBroadcast={canManageBroadcast}
            widgetOpen={widgetOpen}
            onToggleWidget={onToggleWidget}
            direction={direction}
            onDirectionChange={changeDirection}
        />
    );
}
