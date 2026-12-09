import React, { useMemo, useState } from 'react';
import { ChevronDown, Loader2, LogOut } from 'lucide-react';
import {
    Bar,
    CartesianGrid,
    ComposedChart,
    LabelList,
    Legend,
    Line,
    ReferenceLine,
    ResponsiveContainer,
    Tooltip,
    XAxis,
    YAxis,
} from 'recharts';
import { APPLE_FONT, IosMenuPopover, IosSegmented, iosCard } from '../ui/ios';
import { statusDotClass } from '../wazzup/workspaceStatus';
import { Grid, KeyTile, Section, SegmentedSwitch, StatTile } from './SzovWallboardTiles';
import {
    CHAT_STATUS_STYLE,
    WALLBOARD_TONE_TEXT,
    chatReplyTone,
    formatDuration,
    formatInt,
    formatMinutes,
    formatOfflineSince,
    pluralRu,
} from './szovWallboardShared';

/*
 * «Табло СЗоВ» — направление «Чат» (с 20.11.2026 — Syntony, SZOV-12; раньше Chat2Desk). Второй
 * экран того же раздела: переключатель направления стоит в шапке, раскладка повторяет «Линию»,
 * чтобы взгляд не переучивался.
 *
 * Цель (2 мин) по регламенту СЗоВ — у ПЕРВОГО ответа: он и горит зелёным/красным на плитке, у
 * людей справа и на графике по часам; ответ внутри чата показывается без оценки (правка
 * владельца 20.11.2026, до неё по цели красился ответ внутри чата).
 *
 * Статусы операторов Syntony (метод /operator-statuses, 24.11.2026): пока сервер их забирает,
 * плитки — «Онлайн / Перерыв / Не в системе» (просьба владельца: «чисто кто онлайн, кто на
 * перерыве, справа точные статусы»), остальные статусы — строкой «ещё…», а справа у каждого —
 * статус Syntony как есть и время в нём. Статусов нет (метод не отвечает) — снимок приходит со
 * `statuses: false`, плиток статусов нет, онлайн — ответил водителю за последние 15 минут.
 * Счётчика открытых чатов у Syntony нет вовсе — вместо «в работе» у человека чаты за сутки.
 *
 * Что показываем и почему именно это:
 *   - счётчики «сейчас» — сколько чатников на линии, сколько заняты, сколько на тренинге и
 *     сколько не в системе (запросы владельца); открытые чаты в этом ряду играют роль очереди
 *     с «Линии»;
 *   - график по часам — среднее время ответа ВНУТРИ чата (левая ось, минуты) против того,
 *     сколько чатников держало линию в этот час (правая ось, люди; занятые и на тренинге линию
 *     не держат, их минуты в сумму не идут).
 *
 * Оси две, и это осознанно: минуты и люди — разные величины, но смысл графика именно в их
 * паре («отвечали столько-то минут, а людей на линии было столько»), поэтому у каждой оси
 * подпись, у каждого ряда легенда, а в подсказке обе величины стоят рядом с единицами.
 */

// Ряды графика. Цвета проверены валидатором палитры на различимость при дальтонизме.
const CHART_COLORS = {
    online: '#3b82f6',
    first: '#e11d48',
    target: '#059669',
};

/*
 * Статус чат-менеджера с табло (владелец 09.12.2026: «сделай так чтобы можно было управлять
 * статусами чат менеджера, то есть нужно использовать вебхуки которые мы кидаем синтони»). Чип
 * статуса у человека — кнопка: под ней статусы Syntony (те же, что у кнопки самого чат-менеджера
 * в «Чатах Syntony») и «Завершить смену»; выбор сервер отправляет в Syntony. Меню есть, только
 * когда его прислал сервер (status_control: статусы Syntony забираются и отправка включена) — иначе
 * чип остаётся подписью, как раньше. Стрелка у чипа — только под курсором: на стене она шумела бы
 * у каждой строки.
 */
const STATUS_DOTS = {};
const statusDot = (tone) => {
    if (!STATUS_DOTS[tone]) {
        STATUS_DOTS[tone] = function StatusDot() {
            return <span aria-hidden="true" className={`mx-[3.5px] h-2 w-2 shrink-0 rounded-full ${statusDotClass(tone)}`} />;
        };
    }
    return STATUS_DOTS[tone];
};

/* Пункты меню: статусы с точкой их цвета, у того, кто на смене, — ещё «Завершить смену» («Не в
   сети» в Syntony). current — ключ Syntony нынешнего статуса (у вышедшего его нет). */
export const statusMenuItems = (control, current, onPick) => {
    const items = (control?.statuses || []).map((item) => ({
        key: item.key,
        label: item.label,
        icon: statusDot(item.tone),
        checked: Boolean(current) && item.key === current,
        onSelect: () => { if (item.key !== current) onPick(item.key); },
    }));
    if (current && control?.offline) {
        items.push({ key: control.offline, label: 'Завершить смену', icon: LogOut, separatorBefore: true,
            onSelect: () => onPick(control.offline) });
    }
    return items;
};

const CHIP = 'mt-0.5 shrink-0 rounded-md px-2 py-0.5 text-[12px] font-medium';

const isPending = (pendingIds, id) => Boolean(pendingIds && id != null && pendingIds.has(id));

const StatusChip = ({ name, label, chipClass, control, current = null, pending = false, onStatus,
                      className = '' }) => {
    const [anchor, setAnchor] = useState(null);
    if (!control || !onStatus) {
        return <span className={[CHIP, chipClass, className].filter(Boolean).join(' ')}>{label}</span>;
    }
    const items = statusMenuItems(control, current, (key) => onStatus(key));
    return (
        <>
            <button type="button" disabled={pending} aria-haspopup="menu" aria-expanded={Boolean(anchor)}
                aria-label={`${name}: ${label}. Сменить статус`} title="Сменить статус"
                onClick={(event) => setAnchor(anchor ? null : event.currentTarget)}
                className={['group/chip inline-flex items-center gap-1', CHIP, chipClass,
                    'cursor-pointer transition hover:brightness-95 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-400/60 disabled:cursor-default disabled:opacity-70',
                    className].filter(Boolean).join(' ')}>
                {pending ? <Loader2 size={11} className="animate-spin" aria-hidden="true" /> : null}
                <span>{label}</span>
                <ChevronDown size={12} aria-hidden="true"
                    className="-mr-0.5 opacity-0 transition-opacity group-hover/chip:opacity-60 group-focus-visible/chip:opacity-60 group-aria-expanded/chip:opacity-60" />
            </button>
            <IosMenuPopover open={Boolean(anchor)} anchor={anchor} items={items} align="right"
                label={`Статус: ${name}`}
                onClose={(reason) => {
                    const trigger = anchor;
                    setAnchor(null);
                    if (reason === 'escape') trigger?.focus?.();
                }} />
        </>
    );
};

/*
 * Страница «Не в системе»: кто из чатников вышел и с какого момента. Свежие выходы сверху —
 * порядок задаёт сервер. Статус-чип здесь не нужен: он был бы у всех один и тот же, а страница
 * и так называется «Не в системе». Чтобы поставить статус вышедшему, чип появляется под курсором
 * (и при фокусе с клавиатуры) — со стены его не видно.
 */
const OfflinePeopleList = ({ items, day, nameSize, control, pendingIds, onStatus }) => (
    items.length === 0 ? (
        <div className="py-1.5 text-[15px] text-slate-400">Никого</div>
    ) : (
        <ul className="min-h-0 divide-y divide-slate-100 overflow-y-auto">
            {items.map((item) => {
                const since = formatOfflineSince(item.since, day);
                const pending = isPending(pendingIds, item.operator_id);
                return (
                    <li key={`${item.operator_id ?? item.name}`} className="group/row py-3">
                        <div className="flex items-start gap-2">
                            <div className="min-w-0 flex-1">
                                <div className="leading-snug text-slate-800" style={{ fontSize: nameSize }}>
                                    {item.name}
                                </div>
                                {since ? (
                                    <div className="mt-0.5 text-[14px] font-medium tabular-nums text-slate-400">{since}</div>
                                ) : null}
                            </div>
                            {control && onStatus && item.operator_id != null ? (
                                <StatusChip name={item.name} label={CHAT_STATUS_STYLE.offline.label}
                                    chipClass={CHAT_STATUS_STYLE.offline.chip} control={control} pending={pending}
                                    onStatus={(key) => onStatus(item, key)}
                                    className={pending ? '' : 'opacity-0 focus-visible:opacity-100 aria-expanded:opacity-100 group-hover/row:opacity-100'} />
                            ) : null}
                        </div>
                    </li>
                );
            })}
        </ul>
    )
);

/*
 * Правая колонка: кто сейчас на смене, в каком статусе, сколько у него чатов в работе и как
 * он на них отвечает. Время ответа тут — ЗА СУТКИ, а не «сейчас» (по одному чату оно скачет
 * от минуты до получаса), и стоит рядом с занятостью намеренно: «7 в работе» у того, кто
 * отвечает за минуту, и у того, кто держит клиента десять, — это разные семь чатов.
 *
 * Страниц у колонки две — «На смене» и «Не в системе» (запрос владельца 02.10.2026). Раньше
 * вышедших было видно только числом внизу колонки, а кто это — со стены не узнать. Общим
 * списком их не показать: смена утонула бы среди тех, кто ушёл домой. Число людей стоит на
 * каждой вкладке, по умолчанию открыта смена — на стене смотрят прежде всего её. Вкладкой
 * управляет тело табло (`page`/`onPageChange`): её открывает и плитка «Не в системе» слева.
 */
export const ChatPeopleColumn = ({ people, offlinePeople, day, targetSeconds, scale = 1, page, onPageChange,
                                   openChats = true, statusControl = null, pendingIds = null, onStatus = null }) => {
    const items = Array.isArray(people) ? people : [];
    const offlineItems = Array.isArray(offlinePeople) ? offlinePeople : [];
    const nameSize = `clamp(1rem, ${(1.25 * scale).toFixed(2)}vw, ${(1.375 * scale).toFixed(3)}rem)`;
    return (
        <div className={`${iosCard} flex flex-col p-5`}>
            <IosSegmented
                stretch
                value={page}
                onChange={onPageChange}
                ariaLabel="Чатники"
                className="mb-2"
                options={[
                    { value: 'shift', label: 'На смене', count: items.length },
                    { value: 'offline', label: 'Не в системе', count: offlineItems.length },
                ]}
            />
            {page === 'offline' ? (
                <OfflinePeopleList items={offlineItems} day={day} nameSize={nameSize} control={statusControl}
                    pendingIds={pendingIds} onStatus={onStatus} />
            ) : items.length === 0 ? (
                <div className="py-1.5 text-[15px] text-slate-400">Никого</div>
            ) : (
                <ul className="min-h-0 divide-y divide-slate-100 overflow-y-auto">
                    {items.map((item) => {
                        const style = CHAT_STATUS_STYLE[item.status_key];
                        return (
                            <li key={`${item.operator_id ?? item.name}`} className="py-3">
                                <div className="flex items-start gap-2">
                                    <span className="min-w-0 leading-snug text-slate-800" style={{ fontSize: nameSize }}>
                                        {item.name}
                                    </span>
                                    {/* Статус стоит у каждого, включая «Онлайн» (запрос владельца):
                                        со стены должно быть видно, кто держит линию, а кто нет,
                                        без вычитания из соседних плиток. Он же — кнопка смены
                                        статуса (StatusChip), если сервер прислал меню. */}
                                    <StatusChip name={item.name} label={item.status}
                                        chipClass={(style || CHAT_STATUS_STYLE.offline).chip}
                                        control={item.syntony_status && item.operator_id != null ? statusControl : null}
                                        current={item.syntony_status || null}
                                        pending={isPending(pendingIds, item.operator_id)}
                                        onStatus={onStatus ? (key) => onStatus(item, key) : null} />
                                </div>
                                {/* flex-wrap + whitespace-nowrap обязательны в паре: без них
                                    строка не переносится ЦЕЛИКОМ, а сжимает каждый кусок по
                                    отдельности, и «с начала суток · 7 в работе» рассыпается
                                    на три колонки с перенесённым внутри словом. */}
                                <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[14px] font-medium tabular-nums text-slate-400">
                                    <span className="whitespace-nowrap">{item.seconds === null || item.seconds === undefined
                                        ? 'с начала суток'
                                        : formatDuration(item.seconds)}</span>
                                    <span className="text-slate-300">·</span>
                                    {/* «12 чатов в работе», а не «12 в работе» (запрос владельца
                                        20.08.2026): со стены должно быть видно, ЧТО человек
                                        обрабатывает, а не просто счётчик неизвестно чего. */}
                                    {/* У Syntony открытых чатов нет — вместо них чаты за сутки. */}
                                    <span className="whitespace-nowrap text-slate-600">
                                        {openChats ? (
                                            <>
                                                {formatInt(item.open_chats)}{' '}
                                                {pluralRu(item.open_chats, 'чат', 'чата', 'чатов')} в работе
                                            </>
                                        ) : (
                                            <>
                                                {formatInt(item.chats)}{' '}
                                                {pluralRu(item.chats, 'чат', 'чата', 'чатов')} за сутки
                                            </>
                                        )}
                                    </span>
                                </div>
                                {/* Строка времени ответа появляется только у того, кто сегодня
                                    брал чаты: у остальных она была бы парой прочерков, то есть
                                    шумом на месте показателя. Строку держим КОРОТКОЙ — в колонке
                                    19rem всё лишнее переносится, и список идёт рваными рядами.
                                    Числа чатов за сутки тут поэтому нет: со словом «чатов» в
                                    строке выше оно перестало влезать, а знаменатель к среднему
                                    есть в выгрузке (колонка «Чатов» на обоих разрезах). */}
                                {item.chats ? (
                                    <div className="mt-1 flex flex-wrap items-baseline gap-x-2 text-[13px] tabular-nums text-slate-400">
                                        <span className="whitespace-nowrap">
                                            первый{' '}
                                            {/* Единственный оценочный цвет в колонке: по регламенту
                                                цель у первого ответа, у ответа внутри чата её нет. */}
                                            <span className={`font-medium ${WALLBOARD_TONE_TEXT[
                                                chatReplyTone(item.first_reply_seconds, targetSeconds)]}`}>
                                                {formatMinutes(item.first_reply_seconds, 1, false)}
                                            </span>
                                        </span>
                                        <span className="text-slate-300">·</span>
                                        <span className="whitespace-nowrap">
                                            внутри{' '}
                                            <span className="font-medium text-slate-600">
                                                {formatMinutes(item.inner_reply_seconds, 1, false)}
                                            </span>
                                        </span>
                                        <span>мин</span>
                                    </div>
                                ) : null}
                            </li>
                        );
                    })}
                </ul>
            )}
        </div>
    );
};

/*
 * Людей на линии считает сервер ГОЛОВАМИ: кто был онлайн минуту и больше, тот один человек
 * (решение владельца 19.08.2026, вечер — прежняя дробная FTE-доля «3,84 человека» отменена).
 * Здесь остаётся только подпись столбика: число уже целое, а ноль не подписываем — пустой час
 * и так пустой, цифра в нём только шумит.
 */
const formatPeople = (value) => {
    const number = Number(value);
    if (!Number.isFinite(number) || number <= 0) return '';
    return String(Math.round(number));
};

/*
 * Час — промежуток, а не момент: в столбик идут чаты, начавшиеся с 12:00:00 по 12:59:59.
 * Подписываем его так же, как почасовой отчёт в Telegram, чтобы «12–13» на табло и «12:00–13:00»
 * в отчёте читались как одно и то же и никто не гадал, накопление это или интервал.
 */
const hourLabel = (hour) => `${String(hour).padStart(2, '0')}–${String((hour + 1) % 24).padStart(2, '0')}`;

/*
 * Режимы подсказки. График в обоих один и тот же — меняется только то, что показывают при
 * наведении: цифры часа или состав смены этого часа по ФИО (запрос владельца 19.08.2026).
 * Состав живёт в подсказке, а не на самом графике: 24 столбика с подписанными именами на стене
 * прочитать невозможно, а под курсором нужен ровно один час.
 */
export const HOURLY_TOOLTIP_MODES = [
    { key: 'metrics', label: 'Показатели', hint: 'Чаты, время ответа и сколько людей было на линии' },
    { key: 'people', label: 'Кто на линии', hint: 'ФИО тех, кто держал линию в этом часу' },
];

// Сколько ФИО показываем под курсором. Чатников на смене около двух десятков, и при аварийном
// часе список вылез бы за экран — остаток сворачиваем в «и ещё N».
const TOOLTIP_NAMES_LIMIT = 12;

/** Заголовок подсказки: час и пометка о том, что он ещё не закончился. */
const TooltipHeader = ({ label, partial }) => (
    <div className="mb-1 font-semibold text-slate-900">
        {label}
        {partial ? <span className="ml-1 font-normal text-slate-400">· час идёт</span> : null}
    </div>
);

/** Режим «Кто на линии»: ФИО и сколько минут человек держал линию в этом часу. */
const PeopleTooltip = ({ active, payload, label }) => {
    if (!active || !payload?.length) return null;
    const row = payload[0]?.payload || {};
    const people = Array.isArray(row.people) ? row.people : [];
    const shown = people.slice(0, TOOLTIP_NAMES_LIMIT);
    return (
        <div className="max-w-[24rem] rounded-xl border border-slate-200 bg-white/95 px-3 py-2 text-[12.5px] shadow-lg">
            <TooltipHeader label={label} partial={row.partial} />
            {people.length === 0 ? (
                <div className="text-slate-400">Никого на линии</div>
            ) : (
                <>
                    <div className="mb-1 text-slate-500">
                        Держали линию:{' '}
                        <span className="font-medium tabular-nums" style={{ color: CHART_COLORS.online }}>
                            {formatInt(people.length)}
                        </span>
                    </div>
                    <ul className="space-y-0.5 text-slate-700">
                        {shown.map((person) => (
                            <li key={person.name} className="flex items-baseline justify-between gap-3">
                                <span className="min-w-0">{person.name}</span>
                                {/* Минуты рядом с ФИО: голова не отличает отработавшего час от
                                    заглянувшего на две минуты, а под курсором это видно. */}
                                <span className="shrink-0 tabular-nums text-slate-400">
                                    {formatMinutes(person.seconds, 0)}
                                </span>
                            </li>
                        ))}
                    </ul>
                    {people.length > shown.length ? (
                        <div className="mt-0.5 text-slate-400">и ещё {formatInt(people.length - shown.length)}</div>
                    ) : null}
                </>
            )}
            {row.underMinute > 0 ? (
                <div className="mt-1 border-t border-slate-100 pt-1 text-slate-400">
                    Ещё {formatInt(row.underMinute)} были на линии меньше минуты — в счёт не идут
                </div>
            ) : null}
        </div>
    );
};

/** Подсказка графика: обе оси рядом, каждая со своей единицей — иначе их легко перепутать. */
const ChartTooltip = ({ active, payload, label }) => {
    if (!active || !payload?.length) return null;
    const row = payload[0]?.payload || {};
    return (
        <div className="rounded-xl border border-slate-200 bg-white/95 px-3 py-2 text-[12.5px] shadow-lg">
            <TooltipHeader label={label} partial={row.partial} />
            <div className="space-y-0.5 text-slate-600">
                {row.chatsNew === null ? (
                    <div>Чатов начато: <span className="font-medium tabular-nums text-slate-900">{formatInt(row.chats)}</span></div>
                ) : (
                    <>
                        {/* Syntony: диалог живёт днями — «чатов» с сообщением водителя в этом часу
                            и «поступивших», начатых в нём, — разные числа. */}
                        <div>Чатов: <span className="font-medium tabular-nums text-slate-900">{formatInt(row.chats)}</span></div>
                        <div>Поступивших: <span className="font-medium tabular-nums text-slate-900">{formatInt(row.chatsNew)}</span></div>
                    </>
                )}
                <div>
                    Первый ответ:{' '}
                    <span className="font-medium tabular-nums" style={{ color: CHART_COLORS.first }}>
                        {formatMinutes(row.firstSeconds)}
                    </span>
                </div>
                <div>
                    Ответ внутри чата:{' '}
                    <span className="font-medium tabular-nums text-slate-900">
                        {formatMinutes(row.innerSeconds)}
                    </span>
                </div>
                <div>
                    {/* Рядом с головами — сколько ВСЕГО минут смена простояла на линии в этом
                        часу: два человека по часу и два по десять минут — разные вещи. */}
                    Было на линии:{' '}
                    <span className="font-medium tabular-nums" style={{ color: CHART_COLORS.online }}>
                        {row.online === null ? '—' : `${formatPeople(row.online) || '0'} чел.`}
                    </span>
                    {row.onlineSeconds === null ? null : (
                        <span className="tabular-nums text-slate-400">
                            {' · '}{formatMinutes(row.onlineSeconds, 0)} на линии
                        </span>
                    )}
                    {row.underMinute > 0 ? (
                        <span className="tabular-nums text-slate-400">
                            {' · ещё '}{formatInt(row.underMinute)} меньше минуты
                        </span>
                    ) : null}
                </div>
            </div>
        </div>
    );
};

/*
 * График по часам. Слева минуты — первый ответ (по регламенту цель — у него, правка владельца
 * 20.11.2026; до неё линией шёл ответ внутри чата, он теперь в подсказке), справа люди —
 * сколько чатников держало линию в этот час. Пунктир — цель по первому ответу.
 * Столбик «сколько людей нужно под цель» отсюда убран: пропорция от факта завышала в разы,
 * и на стене это читалось как план найма, которым оно не было (решение владельца 18.08.2026).
 */
const HourlyChart = ({ rows, targetSeconds, scale = 1, tooltipMode = 'metrics' }) => {
    const data = useMemo(() => (rows || []).map((row) => ({
        hour: hourLabel(row.hour),
        chats: row.chats,
        chatsNew: row.chats_new ?? null,
        firstMinutes: row.first_reply_seconds === null || row.first_reply_seconds === undefined
            ? null : Number((row.first_reply_seconds / 60).toFixed(2)),
        innerSeconds: row.inner_reply_seconds ?? null,
        firstSeconds: row.first_reply_seconds ?? null,
        online: row.operators_online ?? null,
        onlineSeconds: row.online_seconds ?? null,
        // Состав часа по ФИО: его показывает подсказка в режиме «Кто на линии».
        people: Array.isArray(row.operators) ? row.operators : [],
        underMinute: Number(row.operators_under_minute) || 0,
        partial: Boolean(row.partial),
    })), [rows]);

    if (data.length === 0) {
        return <div className="py-10 text-center text-[14px] text-slate-400">За сегодня чатов ещё не было</div>;
    }
    return (
        <div style={{ height: `${Math.round(300 * scale)}px` }}>
            <ResponsiveContainer width="100%" height="100%">
                {/* Верхний отступ держит подписи осей: без него «мин» и «чатники» обрезаются
                    краем области рисования. */}
                <ComposedChart data={data} margin={{ top: 26, right: 8, left: 0, bottom: 0 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#eef2f7" vertical={false} />
                    <XAxis dataKey="hour" tick={{ fontSize: 11 * scale, fill: '#94a3b8' }}
                           tickLine={false} axisLine={{ stroke: '#e2e8f0' }} interval="preserveStartEnd" />
                    {/* Подписи осей уводим выше делений: без отступа «мин» садится вплотную к
                        верхнему делению и читается как часть числа. */}
                    <YAxis yAxisId="left" tick={{ fontSize: 11 * scale, fill: '#94a3b8' }}
                           tickLine={false} axisLine={false} width={44 * scale}
                           label={{ value: 'мин', position: 'top', offset: 12,
                                    fontSize: 11 * scale, fill: '#94a3b8' }} />
                    <YAxis yAxisId="right" orientation="right" allowDecimals={false}
                           tick={{ fontSize: 11 * scale, fill: '#94a3b8' }} tickLine={false} axisLine={false}
                           width={44 * scale}
                           label={{ value: 'чатники', position: 'top', offset: 12,
                                    fontSize: 11 * scale, fill: '#94a3b8' }} />
                    {/* График в обоих режимах один и тот же — меняется только подсказка. */}
                    <Tooltip content={tooltipMode === 'people' ? <PeopleTooltip /> : <ChartTooltip />}
                             cursor={{ fill: '#f8fafc' }} />
                    <Legend verticalAlign="bottom" height={28} iconType="circle"
                            wrapperStyle={{ fontSize: 12 * scale, color: '#475569' }} />
                    {/* Число над столбиком: людей на линии единицы, и на глаз 3 от 4 не отличить. */}
                    <Bar yAxisId="right" dataKey="online" name="Чатников на линии"
                         fill={CHART_COLORS.online} radius={[4, 4, 0, 0]} maxBarSize={26}>
                        <LabelList dataKey="online" position="top" formatter={formatPeople}
                                   style={{ fontSize: 10.5 * scale, fill: '#1d4ed8', fontWeight: 600 }} />
                    </Bar>
                    <ReferenceLine yAxisId="left" y={targetSeconds / 60} stroke={CHART_COLORS.target}
                                   strokeDasharray="5 4" strokeWidth={2}
                                   label={{ value: `цель ${formatMinutes(targetSeconds, 0)}`, position: 'right',
                                            fontSize: 11 * scale, fill: CHART_COLORS.target }} />
                    <Line yAxisId="left" type="monotone" dataKey="firstMinutes" name="Первый ответ"
                          stroke={CHART_COLORS.first} strokeWidth={2} dot={{ r: 3 }} connectNulls={false} />
                </ComposedChart>
            </ResponsiveContainer>
        </div>
    );
};

/** Тело табло по чатам. Отдельный компонент, чтобы встроенный и полноэкранный режим шли одной разметкой.
    onStatus(человек, ключ) — сменить статус чатнику (меню у чипа), pendingIds — чьи статусы сейчас уходят. */
export default function SzovChatWallboardBody({ snapshot, scale = 1, pendingIds = null, onStatus = null }) {
    // Режим подсказки графика — состояние экрана, а не данных: в снимке ему делать нечего, а
    // полноэкранный режим и встроенный переключаются каждый сам за себя.
    const [tooltipMode, setTooltipMode] = useState(HOURLY_TOOLTIP_MODES[0].key);
    // Страница правой колонки: «На смене» или «Не в системе». Живёт здесь, а не в колонке:
    // её открывает и плитка «Не в системе» — число ведёт к тому, кто за ним стоит.
    const [peoplePage, setPeoplePage] = useState('shift');
    const now = snapshot?.now || {};
    const today = snapshot?.today || {};
    const targetSeconds = Number(snapshot?.target_seconds) || 120;
    const inner = today.inner_reply_seconds;
    const first = today.first_reply_seconds;
    // Единственный оценочный цвет табло — у первого ответа (регламент СЗоВ, 20.11.2026).
    const firstTone = first === null || first === undefined
        ? 'neutral' : (Number(first) <= targetSeconds ? 'good' : 'bad');
    // Источник и статусы называет сам снимок: Syntony (с 20.11.2026) или откатом Chat2Desk;
    // статусов нет, пока Syntony не отдаёт их методом (`statuses: false`).
    const syntony = snapshot?.source === 'syntony' || snapshot?.statuses === false;
    const statuses = snapshot?.statuses !== false;
    // Меню статуса у чатника — только при статусах Syntony и если его прислал сервер.
    const statusControl = statuses && syntony && Array.isArray(snapshot?.status_control?.statuses)
        ? snapshot.status_control : null;

    // Статусы без своей плитки показываем приглушённой строкой и только когда есть кого
    // показывать — как тренинг и тех.причину на «Линии».
    const asideParts = !statuses ? [] : (syntony ? [
        // Syntony: плитки — онлайн и перерыв; закрытие чатов («Занят» Syntony — решение
        // владельца 27.11.2026), тренинг и прочее (техническая причина, офлайн-работа) — здесь,
        // а точный статус у каждого справа.
        [Number(now.operators_on_holiday) || 0, 'на закрытии чатов'],
        [Number(now.operators_on_training) || 0, 'на тренинге'],
        [Number(now.operators_other) || 0, 'в прочих статусах'],
    ] : [
        [Number(now.operators_on_break) || 0, 'на перерыве'],
        // `holiday` в Chat2Desk — не отпуск, а «Закрытие чатов»: человек дорабатывает открытые
        // и новых не берёт. Подпись сверена со справочником Chat2Desk, см. CHAT_STATUS_STYLE.
        [Number(now.operators_on_holiday) || 0, 'на закрытии чатов'],
        // «Прочее» — статус, которого мы ещё не видели: Chat2Desk завёл новый или переименовал.
        // Человек в нём не пропадает с табло, хотя своей плитки у такого статуса нет.
        [Number(now.operators_other) || 0, 'в прочих статусах'],
    ]).filter(([count]) => count > 0).map(([count, label]) => `${formatInt(count)} ${label}`);

    return (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1fr)_19rem]" style={{ fontFamily: APPLE_FONT }}>
            <div className="space-y-4">
                <Section icon="fa-bolt" title="Чатники · сейчас">
                    {/* «Не в системе» — плиткой на самом табло (запрос владельца 02.10.2026: числа
                        только во вкладке справа мало). Стоит рядом с остальными людьми, до чатов;
                        нажатие открывает справа список — кто это и с какого момента. */}
                    {statuses && syntony ? (
                        <Grid cols={3}>
                            <KeyTile label="Онлайн" value={formatInt(now.operators_online)} tone="info" scale={scale}
                                     hint="статус «Онлайн» в Syntony" />
                            <KeyTile label="Перерыв" value={formatInt(now.operators_on_break)} tone="warn" scale={scale} />
                            <KeyTile label="Не в системе" value={formatInt(now.operators_offline)} tone="neutral"
                                     scale={scale} title="Показать, кто не в системе"
                                     onClick={() => setPeoplePage('offline')} />
                        </Grid>
                    ) : statuses ? (
                        <Grid cols={5}>
                            <KeyTile label="Онлайн" value={formatInt(now.operators_online)} tone="info" scale={scale}
                                     hint="держат линию" />
                            <KeyTile label="Занят" value={formatInt(now.operators_busy)} tone="violet" scale={scale}
                                     hint="в системе, но не на линии" />
                            <KeyTile label="Тренинг" value={formatInt(now.operators_on_training)} tone="good" scale={scale} />
                            <KeyTile label="Не в системе" value={formatInt(now.operators_offline)} tone="neutral"
                                     scale={scale} title="Показать, кто не в системе"
                                     onClick={() => setPeoplePage('offline')} />
                            {/* Пятая плитка ниже xl идёт на всю ширину: иначе рядом с ней пустая
                                ячейка, а она читается как «сюда что-то не приехало». */}
                            <KeyTile label="Открыто чатов" value={formatInt(now.open_chats)} tone="neutral" scale={scale}
                                     hint="в работе у чатников" className="col-span-2 xl:col-span-1" />
                        </Grid>
                    ) : (
                        <Grid cols={2}>
                            <KeyTile label="Онлайн" value={formatInt(now.operators_online)} tone="info" scale={scale}
                                     hint="ответили за 15 минут" />
                            <KeyTile label="Не в системе" value={formatInt(now.operators_offline)} tone="neutral"
                                     scale={scale} title="Показать, кто не в системе"
                                     onClick={() => setPeoplePage('offline')} />
                        </Grid>
                    )}
                    {asideParts.length > 0 ? (
                        <div className="mt-3 px-1 text-[14px] text-slate-400">Ещё {asideParts.join(' · ')}</div>
                    ) : null}
                </Section>

                <Section icon="fa-chart-bar" title="Показатели за день">
                    {/* Плиток три, а не четыре: «Часов в цели» убрана по решению владельца
                        20.08.2026. Доля часов в цели — оценка дня задним числом, со стены по
                        ней ничего не сделаешь, а место она занимала наравне с показателями,
                        на которые смена реагирует прямо сейчас. */}
                    {/* У Syntony плиток четыре: «чатов за сутки» — где водитель писал сегодня,
                        «поступивших» — начатые сегодня (решение владельца 20.11.2026). */}
                    <Grid cols={syntony ? 4 : 3}>
                        <StatTile label="Чатов за сутки" value={formatInt(today.chats)} scale={scale} />
                        {!syntony ? null : (
                            <StatTile label="Поступивших" value={formatInt(today.chats_new)} scale={scale} />
                        )}
                        <StatTile label="Ответ внутри чата" value={formatMinutes(inner, 1, false)} unit="мин"
                                  scale={scale} />
                        <StatTile label="Первый ответ" value={formatMinutes(first, 1, false)}
                                  unit="мин" tone={firstTone} scale={scale} />
                    </Grid>
                </Section>

                <Section
                    icon="fa-clock"
                    title="По часам"
                    right={(
                        <div className="flex items-center gap-3">
                            <span className="hidden text-[12.5px] text-slate-400 xl:inline">
                                {tooltipMode === 'people'
                                    ? 'наведите на час — покажем, кто держал линию'
                                    : `время первого ответа и сколько чатников держало линию; цель ${
                                        formatMinutes(targetSeconds, 0)}`}
                            </span>
                            <SegmentedSwitch
                                compact
                                value={tooltipMode}
                                options={HOURLY_TOOLTIP_MODES}
                                onChange={setTooltipMode}
                            />
                        </div>
                    )}
                >
                    <HourlyChart rows={snapshot?.hourly} targetSeconds={targetSeconds} scale={scale}
                                 tooltipMode={tooltipMode} />
                </Section>
            </div>

            <ChatPeopleColumn people={now.operators} offlinePeople={now.offline_operators} day={snapshot?.day}
                              targetSeconds={targetSeconds} scale={scale} openChats={!syntony}
                              page={peoplePage} onPageChange={setPeoplePage}
                              statusControl={statusControl} pendingIds={pendingIds} onStatus={onStatus} />
        </div>
    );
}
