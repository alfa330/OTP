import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
    Ban, CalendarClock, CarFront, Check, ChevronRight, CirclePause, Clock3, FileCheck2, FileClock, Globe, Hourglass, Loader2, MessageSquareText,
    PhoneCall, PhoneMissed, PhoneOff, PhoneOutgoing, Play, Plus, RefreshCw, Search, SlidersHorizontal, StickyNote, TriangleAlert,
    Undo2, X,
} from 'lucide-react';
import {
    iosCard, iosInput, iosGroupLabel, iosBtnPrimary, iosBtnSecondary, iosBtnGhost, IosHint, IosModal,
} from '../ui/ios';
import CustomSelect from '../ui/CustomSelect';
import { IosDateRangePicker, isoDate, rangeLabel } from '../ui/DateRangePicker';
import { OutcomeBadge } from './DialListOutcomesPanel';
import { autoHangupHint } from './attemptHints';
import { subtypeChips } from './outcomeFormat';
import { buildPeriodOptions, monthLabel } from './dialListPeriods';
import { SIGN_FILTER_OPTIONS, signMeta } from './signStatus';
import { operatorsForFilter } from './linePicker';
import { PARKED_STAGE } from './batchFocus';
import { responsibleOf, responsibleSub } from './leadPin';
import {
    PROFILE_ACTIVATION, PROFILE_TEZ, TEZ_STAGES, WA_STATUS_LABEL, attemptDueText, attemptModeText, isAutodialProfile,
    leadDue, normalizeProfile, registrationLabel, tezStageLabel, tezSuccessText, tripLabel,
} from './tezAutodial';
import {
    activationGoalFilterName, activationStageLabel, activationStages, providerLabel, providerSourceText, providerTone,
    saparText, tripsLabel,
    tripsLeft, tripsProgress,
} from './driverActivation';

/*
 * Журнал водителей раздела «Обзвон из телефона» (запрос владельца 23.09.2026).
 *
 * Список всех, кого загрузили для обзвона за месяц: этап, ответственный оператор,
 * чем кончился последний звонок и какой итог поставил оператор. Карточка — вся
 * история: каждая попытка с исходом АТС, итогом оператора, длительностью и
 * записью разговора, ручные действия руководителя. Руководитель может вернуть
 * человека в список (попытки обнуляются) или исключить его из обзвона.
 *
 * Раскладка — канон фильтров сайта («Касания», «Посылки», «ИИ-оценка»):
 *   1) полоса: поиск, месяц базы, кнопка «Фильтры · N», обновить;
 *   2) чипы отобранного под полосой — видно, что отобрано, не раскрывая панель;
 *   3) панель редких фильтров (оператор, файл, дата звонка) — только по кнопке;
 *   4) полоса этапов — она же легенда цвета точек в строках, и чипы итогов.
 * Числа на полосе этапов и на чипах итогов сервер считает по той же выборке, что
 * и список (этапы — без фильтра этапа, итоги — без фильтра итога): число на чипе
 * равно числу строк, которые покажет нажатие. Под выбранным итогом — чипы его
 * типов и «Без типа» (запрос владельца 29.09.2026), их числа — без фильтра типа.
 *
 * Цвет — только со смыслом: точка этапа и цвет итога из справочника. Аватар и
 * прочее — нейтральные; раньше аватар красился цветом этапа, и тот же смысл
 * стоял в строке дважды.
 *
 * Номер телефона здесь — только маска (последние 4 цифры), как и везде в
 * разделе: файл с номерами есть у того, кто его загрузил, а сервер номер наружу
 * не отдаёт вовсе. ИИН — так же, хвостом.
 *
 * Подписание документов (запрос владельца 29.09.2026): подписавший — отдельный
 * этап «Подписали» (галочка, а не точка: зелёная точка уже у «Дозвонились»), у
 * него видно, кому засчитана успешка. Фильтр «Документы» — в панели фильтров.
 * В строке остальных этапов состояние документов показывается, только когда оно
 * меняет действия: «на проверке у Яндекса» (водитель уже подписал) и «срок
 * подписания истёк» (звонить поздно). Обычное «не подписал» не пишется — это
 * состояние почти всех строк, и на каждой оно было бы шумом.
 *
 * С 11.10.2026 «на проверке у Яндекса» — свой этап «sign_wait», а не пометка в
 * строке: такой водитель уже подписал, из обзвона он ушёл так же, как
 * подписавший. С 19.11.2026 (владелец: «засчитывать ждут Яндекса сразу в
 * успешки») проверка сразу ставит ему момент подписи и успешку — он в этапе
 * «Подписали»; «sign_wait» остался для строк, которые проверка ещё не обновила,
 * и чип его виден, только пока такие есть. Пометка — для сервера, который
 * этапа ещё не знает.
 *
 * Недозвон пишется «Не поднял трубку», и под ним видно, если трубку положил сам
 * телефон оператора (автосброс, по умолчанию — после пятого гудка): это обычная
 * засчитанная попытка, а не отмена оператором. С 12.10.2026 телефон кладёт трубку
 * и на сообщении сети «абонент недоступен» — приписка об этом своя (attemptHints.js).
 *
 * С 15.10.2026 журнал служит и «Автообзвону Тез» (profile='tez'): цель лида там —
 * выход водителя на линию по TEZ APP, а не подписание. Свои этапы (TEZ_STAGES:
 * «Перезвон назначен», «Обещали выйти», «Вышли на линию»), в строке — срок и метка
 * поездок вместо состояния документов, в карточке — поездки вместо документов,
 * у звонка — кто его начал (автообзвон или оператор сам), срок и офферы из итога,
 * отправки WhatsApp. ИИН у Тез нет — ни в поиске, ни в фильтрах.
 */

const PAGE = 50;
const MAX_PAGE = 200; // JOURNAL_MAX_LIMIT на сервере

/* Этапы в порядке жизни строки. dot — цвет точки: легенда в полосе и точка в
   строке берут его отсюда, разойтись им негде. */
const STAGES = [
    { value: 'queue', label: 'В очереди', dot: 'bg-slate-400' },
    { value: 'waiting', label: 'Ждут повтора', dot: 'bg-amber-400' },
    // Точечная обработка (17.11.2026): файл водителя не отмечен, а другие отмечены. Чип — только когда такие есть.
    PARKED_STAGE,
    { value: 'issued', label: 'У операторов', dot: 'bg-blue-500' },
    { value: 'answered', label: 'Дозвонились', dot: 'bg-emerald-500' },
    { value: 'exhausted', label: 'Не дозвонились', dot: 'bg-rose-500' },
    { value: 'excluded', label: 'Исключены', dot: 'bg-slate-300' },
    // Водитель подписал, ждём Яндекс — шаг перед «Подписали». Голубая точка — в
    // тон синему «на проверке у Яндекса» в статусах документов (signStatus.js).
    // onlyIfReported — чип только у сервера, который этап знает (см. StageStrip);
    // hideIfZero — с 19.11.2026 такие водители сразу в «Подписали», в этапе
    // остаются лишь строки, которые проверка ещё не обновила.
    { value: 'sign_wait', label: 'На проверке у Яндекса', dot: 'bg-sky-500', onlyIfReported: true, hideIfZero: true },
    { value: 'signed', label: 'Подписали', dot: 'bg-emerald-600', check: true },
];
// Общие этапы у Тез — тех же цветов (tezAutodial.js), свои — «Перезвон назначен» и «Обещали выйти».
const STAGE_DOT = Object.fromEntries([...STAGES, ...TEZ_STAGES].map((s) => [s.value, s.dot]));

/* Состояние документов, которое стоит показать в строке (см. шапку файла). */
const SIGN_NOTE = { processing: 'на проверке у Яндекса', expired: 'срок подписания истёк', no_iin: 'нет ИИН' };
/* Отбор «вышли на линию» у Тез — тот же фильтр сервера sign, но словами Тез (чип под полосой). */
const TEZ_SIGN_CHIP = { success: 'после разговора — успешка', self: 'сами, без разговора' };

const RESULT_LABEL = {
    answered: 'Дозвонились', busy: 'Занято', no_answer: 'Не поднял трубку', other: 'Не состоялся', failed: 'Ошибка АТС',
    // Оператор сам завершил звонок до ответа водителя — попытка не засчитана.
    cancelled: 'Отменён до ответа',
};

const STATE_LABEL = {
    requested: 'Звонок запрошен у АТС',
    leg_ringing: 'АТС звонит оператору',
    leg_answered: 'Оператор на линии, набираем водителя',
    ended: 'Разговор завершён, ждём исход от АТС',
};

// «Сначала новые» — бывшие «Сначала свежие», и обратная «Сначала старые» (владелец, 10.11.2026:
// «свежие» — не по-деловому). Обе — по последнему действию с водителем: звонку или загрузке в базу.
const SORT_OPTIONS = [
    { value: 'activity', label: 'Сначала новые' },
    { value: 'activity_asc', label: 'Сначала старые' },
    { value: 'name', label: 'По ФИО' },
    { value: 'created', label: 'По дате загрузки' },
    { value: 'attempts', label: 'Больше попыток' },
];

const TONE = {
    green: 'bg-emerald-50 text-emerald-600',
    amber: 'bg-amber-50 text-amber-600',
    red: 'bg-rose-50 text-rose-500',
    blue: 'bg-blue-50 text-blue-600',
    sky: 'bg-sky-50 text-sky-600',
    slate: 'bg-slate-100 text-slate-500',
};

// Как у «Посылок»: поле даты в панели фильтров — белый чип на всю ширину колонки.
const DATE_TRIGGER = 'flex w-full items-center gap-2 rounded-xl bg-white px-3 py-2 '
    + 'text-left text-[12.5px] font-medium text-slate-700 ring-1 ring-slate-200/70 '
    + 'shadow-[0_1px_2px_rgba(15,23,42,0.04)] transition-all hover:bg-slate-50 '
    + 'active:scale-[0.99] focus:outline-none focus:ring-2 focus:ring-blue-500/60 '
    + '[&>span]:flex-1 [&>span]:text-left [&>span]:truncate';

// Разрушительное действие: своя строка, а не bg-rose поверх iosBtnPrimary —
// какой из двух фонов победит, решает порядок правил в CSS, а не в className.
const BTN_DANGER = 'inline-flex items-center justify-center gap-2 rounded-xl bg-rose-600 px-4 py-2.5 text-[13.5px] '
    + 'font-semibold text-white shadow-sm transition-all hover:bg-rose-700 active:scale-[0.98] '
    + 'disabled:cursor-not-allowed disabled:opacity-50';
const BTN_DANGER_GHOST = 'inline-flex items-center justify-center gap-1.5 rounded-xl px-3 py-2 text-[13px] font-medium '
    + 'text-rose-600 transition-all hover:bg-rose-50 active:scale-[0.98]';

const FIELD_HEAD = `flex h-5 items-center ${iosGroupLabel}`;

const shiftDays = (days) => {
    const d = new Date();
    d.setDate(d.getDate() - days);
    return isoDate(d);
};

const DATE_PRESETS = [
    { label: 'Сегодня', range: () => ({ from: isoDate(new Date()), to: isoDate(new Date()) }) },
    { label: 'Вчера', range: () => ({ from: shiftDays(1), to: shiftDays(1) }) },
    { label: '7 дней', range: () => ({ from: shiftDays(6), to: isoDate(new Date()) }) },
];

const readError = async (resp) => {
    const data = await resp.json().catch(() => ({}));
    return data?.error || `HTTP ${resp.status}`;
};

/* ─── форматирование ────────────────────────────────────────────────────── */

const pad2 = (n) => String(n).padStart(2, '0');
const MONTHS_GEN = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня',
    'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'];

const toDate = (iso) => {
    if (!iso) return null;
    const d = new Date(iso);
    return Number.isNaN(d.getTime()) ? null : d;
};

// Разница в календарных днях: 0 — сегодня, 1 — вчера, -1 — завтра.
const daysAgo = (d) => {
    const start = (x) => new Date(x.getFullYear(), x.getMonth(), x.getDate()).getTime();
    return Math.round((start(new Date()) - start(d)) / 86400000);
};

/** «сегодня, 14:02», «вчера, 09:10», «завтра, 11:00», «22.09, 18:00», «22.09.2025». */
const fmtWhen = (iso) => {
    const d = toDate(iso);
    if (!d) return '';
    const clock = `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
    const ago = daysAgo(d);
    if (ago === 0) return `сегодня, ${clock}`;
    if (ago === 1) return `вчера, ${clock}`;
    if (ago === -1) return `завтра, ${clock}`;
    if (d.getFullYear() !== new Date().getFullYear()) return `${pad2(d.getDate())}.${pad2(d.getMonth() + 1)}.${d.getFullYear()}`;
    return `${pad2(d.getDate())}.${pad2(d.getMonth() + 1)}, ${clock}`;
};

const fmtClock = (iso) => {
    const d = toDate(iso);
    return d ? `${pad2(d.getHours())}:${pad2(d.getMinutes())}` : '';
};

const fmtDate = (iso) => {
    const d = toDate(iso);
    return d ? `${pad2(d.getDate())}.${pad2(d.getMonth() + 1)}.${d.getFullYear()}` : '';
};

/** Заголовок дня в истории: «Сегодня», «Вчера», «22 сентября». */
const fmtDay = (iso) => {
    const d = toDate(iso);
    if (!d) return 'Без даты';
    const ago = daysAgo(d);
    if (ago === 0) return 'Сегодня';
    if (ago === 1) return 'Вчера';
    const year = d.getFullYear() !== new Date().getFullYear() ? ` ${d.getFullYear()}` : '';
    return `${d.getDate()} ${MONTHS_GEN[d.getMonth()]}${year}`;
};

const dayKey = (iso) => {
    const d = toDate(iso);
    return d ? `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}` : '';
};

const fmtDuration = (sec) => {
    const s = Math.max(0, Number(sec) || 0);
    return s ? `${Math.floor(s / 60)}:${pad2(s % 60)}` : '';
};

const plural = (n, one, few, many) => {
    const a = Math.abs(n) % 100;
    const b = a % 10;
    if (a > 10 && a < 20) return many;
    if (b === 1) return one;
    if (b >= 2 && b <= 4) return few;
    return many;
};

const lower = (text) => (text ? text[0].toLowerCase() + text.slice(1) : '');

const initials = (name) => {
    const parts = String(name || '').trim().split(/\s+/).filter(Boolean);
    return parts.length ? parts.slice(0, 2).map((p) => p[0].toUpperCase()).join('') : '•';
};

/** Кому засчитана цель обзвона «Обзвона СЗоК»: оператор / «добрал (перешёл) сам» / ждём конца звонка. block — блок
    activation строки: у обзвона «провайдер» (05.12.2026) цель — переход на провайдера ЭДО. */
const activationSuccessText = (sign, block = null) => {
    if (!sign) return '';
    if (sign.success) return `успешка · ${sign.success.operator?.name || 'оператор'}`;
    if (!sign.resolved) return 'ждём конца звонка';
    return block?.check_kind === 'provider' ? 'перешёл сам, без разговора' : 'добрал сам, без разговора';
};

/** Что стоит за этапом строки — одна короткая фраза под ним. tez — автообзвон Тез (и «Активация водителей»:
    activation — её цель «добрал поездки»). */
const stageDetail = (lead, tez = false, activation = false) => {
    const last = lead.last_call;
    const result = last?.result ? lower(RESULT_LABEL[last.result] || last.result) : '';
    // «Звонили ли» — по последнему звонку, а не по счётчику: итог «Перезвонить» и
    // возврат в список обнуляют attempts_total, а история звонков остаётся.
    const attempt = lead.attempts_total ? `попытка ${lead.attempts_total} из ${lead.max_attempts}` : '';
    switch (lead.stage) {
        case 'queue':
            return last ? [result, attempt].filter(Boolean).join(' · ') : 'ещё не звонили';
        case 'waiting':
            return [result, lead.next_retry_at ? `повтор ${fmtWhen(lead.next_retry_at)}` : attempt].filter(Boolean).join(' · ');
        case 'parked':
            // Точечная обработка: операторы получают только отмеченные файлы, этот — нет.
            return [last ? result : 'ещё не звонили', 'файл не отмечен в работу'].filter(Boolean).join(' · ');
        case 'issued':
            return last ? [result, attempt].filter(Boolean).join(' · ') : 'в списке, ещё не звонили';
        case 'answered':
            return last?.billsec > 0 ? `разговор ${fmtDuration(last.billsec)}` : '';
        case 'exhausted':
            return lead.attempts_total
                ? `${lead.attempts_total} ${plural(lead.attempts_total, 'попытка', 'попытки', 'попыток')} без ответа`
                : result;
        case 'callback':
        case 'followup':
            // Автообзвон Тез: свой срок оператора — перезвон или «дожать» обещавшего выйти.
            return [leadDue(lead)?.text, lead.owner_operator?.name].filter(Boolean).join(' · ');
        case 'sign_wait':
            return 'водитель подписал, ждём Яндекс';
        case 'signed':
            if (activation) return activationSuccessText(lead.sign, lead.activation);
            return tez ? tezSuccessText(lead.sign) : successText(lead.sign);
        default:
            return '';
    }
};

/** Кому засчитано подписание: оператор / «подписал сам» / ждём конца звонка. */
const successText = (sign) => {
    if (!sign) return '';
    if (sign.success) return `успешка · ${sign.success.operator?.name || 'оператор'}`;
    if (!sign.resolved) return 'ждём конца звонка';
    return 'подписал сам, без разговора';
};

/** Этап и его подробность одной строкой + состояние документов, когда оно важно. У Тез
    документов нет: вместо них — метка водителя по TEZ APP (кроме «вышел на линию» — это этап). */
const detailWithSign = (lead, tez = false, activation = false) => {
    const detail = stageDetail(lead, tez, activation);
    if (activation) {
        // Обзвон «Обзвона СЗоК» (05.12.2026): его проверка — поездки (пока не добрал — это и есть этап) или провайдер ЭДО.
        const block = lead.activation;
        if (block?.check_kind === 'provider') return [detail, providerLabel(block)].filter(Boolean).join(' · ');
        return [detail, lead.stage !== 'signed' ? tripsLabel(block) : ''].filter(Boolean).join(' · ');
    }
    // Вернулся в обзвон повторной загрузкой с пометкой (14.12.2026): «Уже был в базе · загружен 06.11».
    if (tez) {
        return [detail, lead.returned?.label || '', lead.stage !== 'signed' ? tripLabel(lead.trip) : '']
            .filter(Boolean).join(' · ');
    }
    // У подписавшего и у ждущего Яндекс состояние документов уже названо этапом —
    // второй раз «на проверке у Яндекса» в той же строке был бы повтором.
    const note = lead.stage !== 'signed' && lead.stage !== 'sign_wait' ? SIGN_NOTE[lead.sign?.status] : '';
    return [detail, note].filter(Boolean).join(' · ');
};

/* ─── мелкие детали ─────────────────────────────────────────────────────── */

const Dot = ({ stage, className = '' }) => (stage === 'signed' ? (
    <span className={`inline-grid h-3 w-3 shrink-0 place-items-center rounded-full bg-emerald-600 text-white ${className}`}>
        <Check size={8} strokeWidth={4} />
    </span>
) : (
    <span className={`inline-block h-2 w-2 shrink-0 rounded-full ${STAGE_DOT[stage] || 'bg-slate-300'} ${className}`} />
));

const Avatar = ({ name, dim = false }) => (
    <div className={`grid h-9 w-9 shrink-0 place-items-center rounded-full bg-slate-100 text-[12px] font-semibold ${dim ? 'text-slate-400' : 'text-slate-500'}`}>
        {initials(name)}
    </div>
);

const Skeleton = ({ className = '' }) => <div className={`animate-pulse rounded-md bg-slate-200/70 ${className}`} />;

/* ─── строка списка ─────────────────────────────────────────────────────── */

/* Широкий экран — колонки (водитель · этап · итог · оператор), узкий — две-три
   строки как в «Недавних» iOS: имя и время звонка, этап, итог с комментарием.
   Одна и та же строка, разная подача: колонки на телефоне не помещаются, а
   стопка на широком экране не даёт пробежать глазами столбец этапов. */
const GRID = 'lg:grid lg:grid-cols-[minmax(0,1.5fr)_minmax(0,1.1fr)_minmax(0,1.3fr)_minmax(0,1fr)_14px] lg:items-center lg:gap-4';

const LeadRow = ({ lead, onOpen, showMonth, tez = false, activation = false }) => {
    const excluded = lead.stage === 'excluded';
    const detail = detailWithSign(lead, tez, activation);
    const stageLabel = activation ? activationStageLabel(lead) : tez ? tezStageLabel(lead) : lead.stage_label;
    // Срок перезвона или дожима наступил — пора звонить: подробность янтарная (цвет со смыслом).
    const detailTone = tez && leadDue(lead)?.overdue ? 'text-amber-600' : 'text-slate-500';
    // Ответственный: в списке сейчас → за кем закреплён (leadPin.js) → кто звонил последним.
    const responsible = responsibleOf(lead);
    const operatorSub = responsibleSub(responsible, fmtWhen(lead.last_call?.at));
    const name = lead.full_name || 'Без имени';
    return (
        <button
            type="button"
            onClick={() => onOpen(lead)}
            className={`w-full px-4 py-3 text-left transition hover:bg-slate-50 active:bg-slate-100 ${GRID}`}
        >
            {/* Узкий экран */}
            <div className="flex items-start gap-3 lg:hidden">
                <Avatar name={lead.full_name} dim={excluded} />
                <div className="min-w-0 flex-1">
                    <div className="flex items-baseline gap-2">
                        <span className={`min-w-0 flex-1 truncate text-[14.5px] font-semibold ${excluded ? 'text-slate-400' : 'text-slate-900'}`}>{name}</span>
                        {lead.last_call && <span className="shrink-0 text-[12px] tabular-nums text-slate-400">{fmtWhen(lead.last_call.at)}</span>}
                    </div>
                    <div className={`mt-0.5 flex min-w-0 items-center gap-1.5 text-[12.5px] ${detailTone}`}>
                        <Dot stage={lead.stage} />
                        <span className="min-w-0 truncate">
                            <span className="text-slate-700">{stageLabel}</span>{detail ? ` · ${detail}` : ''}
                        </span>
                    </div>
                    {(lead.outcome || lead.comment) && (
                        <div className="mt-1.5 flex min-w-0 items-center gap-2">
                            {/* Бейдж не во всю ширину: «Отказ · Уже работает в другом
                                парке» иначе выдавливает комментарий за край. При
                                комментарии бейдж берёт не больше 65 % и обрезается. */}
                            {lead.outcome && (
                                <span className={`flex min-w-0 ${lead.comment ? 'max-w-[65%] shrink-0' : ''}`}>
                                    <OutcomeBadge outcome={lead.outcome} small className="min-w-0" />
                                </span>
                            )}
                            {lead.comment && <span className="min-w-0 truncate text-[12.5px] text-slate-500">{lead.comment}</span>}
                        </div>
                    )}
                </div>
                <ChevronRight size={16} className="mt-2.5 shrink-0 text-slate-300" />
            </div>

            {/* Широкий экран: колонки */}
            <div className="hidden min-w-0 items-center gap-3 lg:flex">
                <Avatar name={lead.full_name} dim={excluded} />
                <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                        <span className={`truncate text-[14px] font-semibold ${excluded ? 'text-slate-400' : 'text-slate-900'}`}>{name}</span>
                        {lead.note && (
                            <span title={`Заметка: ${lead.note}`} className="shrink-0 text-slate-400">
                                <StickyNote size={13} />
                            </span>
                        )}
                    </div>
                    <div className="truncate text-[12px] tabular-nums text-slate-400">
                        {lead.phone_masked}{showMonth && lead.period_label ? ` · ${lead.period_label}` : ''}
                    </div>
                </div>
            </div>
            <div className="hidden min-w-0 lg:block">
                <div className="flex items-center gap-1.5 text-[13px] text-slate-800">
                    <Dot stage={lead.stage} />
                    <span className="truncate">{stageLabel}</span>
                </div>
                {detail && <div className={`truncate pl-3.5 text-[12px] ${detailTone}`}>{detail}</div>}
            </div>
            {/* Пустая клетка, а не «—»: столбец прочерков у каждой ещё не
                обзвоненной строки — тот же шум, только ровными рядами. */}
            <div className="hidden min-w-0 lg:block">
                {lead.outcome && <OutcomeBadge outcome={lead.outcome} small />}
                {lead.comment && <div className="mt-0.5 truncate text-[12px] text-slate-500" title={lead.comment}>{lead.comment}</div>}
            </div>
            <div className="hidden min-w-0 lg:block">
                {responsible.person && <div className="truncate text-[13px] text-slate-800">{responsible.person.name}</div>}
                {responsible.person && operatorSub && <div className="truncate text-[12px] text-slate-500">{operatorSub}</div>}
            </div>
            <ChevronRight size={14} className="hidden text-slate-300 lg:block" />
        </button>
    );
};

/* ─── полосы этапов и итогов ────────────────────────────────────────────── */

/* Полоса этапов — фильтр и легенда разом (как статусы в «Посылках»): точка в
   ней того же цвета, что точка в строке. Переносится по строкам, а не уезжает
   вбок: на телефоне прокрутка вбок прятала половину этапов за край.
   Этап с onlyIfReported показываем, только когда он есть в by_stage: сервер
   кладёт туда все свои этапы, и нулевые тоже, а сервер, который этапа ещё не
   знает, на отбор по нему ответил бы 400 «stage: неизвестный этап». Выбранный
   чип не прячем — иначе отбор было бы нечем снять. */
const StageStrip = ({ value, onChange, counts, stages: list = STAGES }) => {
    const stages = list.filter((s) => (!s.onlyIfReported || value === s.value
        || Object.prototype.hasOwnProperty.call(counts, s.value))
        && (!s.hideIfZero || value === s.value || Number(counts[s.value]) > 0));
    const all = stages.reduce((sum, s) => sum + (Number(counts[s.value]) || 0), 0);
    const items = [{ value: '', label: 'Все', count: all }, ...stages.map((s) => ({ ...s, count: Number(counts[s.value]) || 0 }))];
    return (
        <div role="tablist" aria-label="Этап" className="flex flex-wrap items-center gap-1 rounded-xl bg-slate-100 p-1">
            {items.map((item) => {
                const active = value === item.value;
                return (
                    <button
                        key={item.value || 'all'}
                        type="button"
                        role="tab"
                        aria-selected={active}
                        onClick={() => onChange(item.value)}
                        className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-lg px-2.5 py-1.5 text-[12.5px] transition active:scale-[0.98] ${
                            active
                                ? 'bg-white font-semibold text-slate-900 shadow-[0_1px_3px_rgba(15,23,42,0.10)]'
                                : `font-medium hover:bg-white/60 ${item.count ? 'text-slate-600' : 'text-slate-400'}`
                        }`}
                    >
                        {item.check ? (
                            <span className={`${item.count || active ? '' : 'opacity-40'}`}><Dot stage="signed" /></span>
                        ) : item.dot && <span className={`h-2 w-2 shrink-0 rounded-full ${item.dot} ${item.count || active ? '' : 'opacity-40'}`} />}
                        {item.label}
                        <span className={`tabular-nums ${active ? 'text-slate-500' : 'text-slate-400'}`}>{item.count}</span>
                    </button>
                );
            })}
        </div>
    );
};

/* Чипы итогов: белые, цвет — только точка. Итог с нулём не показываем — нажатие
   на него дало бы пустой список; выбранный остаётся, чтобы его можно было снять. */
const OutcomeStrip = ({ outcomes, value, onChange, subtypeValue = '', onSubtypeChange }) => {
    const visible = outcomes.filter((o) => o.count > 0 || o.id === value);
    if (!visible.length) return null;
    const selected = value ? outcomes.find((o) => o.id === value) : null;
    const subChips = selected ? subtypeChips(selected, subtypeValue) : [];
    const selectedColor = /^#[0-9A-Fa-f]{6}$/.test(selected?.color || '') ? selected.color : '#8E8E93';
    return (
        <div className="space-y-1.5">
            <div className="flex flex-wrap items-center gap-1.5">
                <span className="mr-0.5 text-[12px] text-slate-500">Итог оператора</span>
                {visible.map((o) => {
                    const active = value === o.id;
                    const color = /^#[0-9A-Fa-f]{6}$/.test(o.color || '') ? o.color : '#8E8E93';
                    return (
                        <button
                            key={o.id}
                            type="button"
                            aria-pressed={active}
                            onClick={() => onChange(active ? '' : o.id)}
                            title={o.is_active === false ? 'Итог выключен, но встречается в истории' : undefined}
                            className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[12.5px] font-medium transition active:scale-[0.97] ${
                                active ? 'text-white shadow-sm' : 'bg-white text-slate-700 ring-1 ring-slate-200/80 hover:ring-slate-300'
                            }`}
                            style={active ? { backgroundColor: color } : undefined}
                        >
                            {!active && <span className="h-2 w-2 shrink-0 rounded-full" style={{ backgroundColor: color }} />}
                            <span className={o.is_active === false ? 'line-through decoration-slate-400' : ''}>{o.name}</span>
                            <span className={`tabular-nums ${active ? 'text-white/80' : 'text-slate-400'}`}>{o.count}</span>
                            {active && <X size={12} className="text-white/80" />}
                        </button>
                    );
                })}
            </div>
            {/* Типы выбранного итога (запрос владельца 29.09.2026) — второй ряд
                помельче, тем же цветом итога. Число — строки, которые покажет
                нажатие: сервер считает их с фильтром итога, но без фильтра типа. */}
            {subChips.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5 pl-3">
                    <span className="mr-0.5 text-[11.5px] text-slate-400">Тип</span>
                    {subChips.map((s) => {
                        const active = subtypeValue === s.id;
                        return (
                            <button
                                key={s.id}
                                type="button"
                                aria-pressed={active}
                                onClick={() => onSubtypeChange?.(active ? '' : s.id)}
                                title={s.none ? 'Итог поставлен без типа' : s.is_active === false ? 'Тип выключен, но встречается в истории' : undefined}
                                className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[12px] font-medium transition active:scale-[0.97] ${
                                    active ? 'text-white shadow-sm' : 'bg-white text-slate-600 ring-1 ring-slate-200/80 hover:ring-slate-300'
                                }`}
                                style={active ? { backgroundColor: selectedColor } : undefined}
                            >
                                {!active && (
                                    <span
                                        className={`h-1.5 w-1.5 shrink-0 rounded-full ${s.none ? 'opacity-40' : ''}`}
                                        style={{ backgroundColor: selectedColor }}
                                    />
                                )}
                                <span className={`${s.none && !active ? 'italic text-slate-500' : ''} ${s.is_active === false ? 'line-through decoration-slate-400' : ''}`}>{s.name}</span>
                                <span className={`tabular-nums ${active ? 'text-white/80' : 'text-slate-400'}`}>{s.count}</span>
                                {active && <X size={11} className="text-white/80" />}
                            </button>
                        );
                    })}
                </div>
            )}
        </div>
    );
};

/* ─── карточка водителя ─────────────────────────────────────────────────── */

/* Сгруппированный список iOS: подпись слева, значение справа, разделитель с
   отступом слева — как в «Настройках». */
const InfoRow = ({ label, children, sub, subTitle }) => (
    <div className="flex items-start justify-between gap-4 py-2.5 pr-4">
        <div className="shrink-0 text-[13.5px] text-slate-500">{label}</div>
        <div className="min-w-0 text-right">
            <div className="text-[13.5px] text-slate-900">{children}</div>
            {sub && <div className="truncate text-[12px] text-slate-400" title={subTitle}>{sub}</div>}
        </div>
    </div>
);

const Bubble = ({ children }) => (
    <div className="mt-1.5 whitespace-pre-wrap break-words rounded-xl bg-slate-100/80 px-3 py-2 text-[13px] leading-snug text-slate-700">
        {children}
    </div>
);

const SOURCE_LABEL = { webhook: 'исход прислал вебхук Binotel', poll: 'исход получен опросом Binotel' };

/* Линия ленты: от кружка события вниз к следующему — события дня читаются одной
   цепочкой, как «Активность» в macOS. У последнего события дня линии нет. */
const TimelineLine = ({ last }) => (last ? null : (
    <span aria-hidden className="absolute bottom-[-12px] left-[15.5px] top-12 w-px bg-slate-200" />
));

const AttemptItem = ({ attempt, recording, onRecording, last = false, tez = false }) => {
    const result = attempt.result;
    const tone = result === 'answered' ? 'green' : result === 'failed' ? 'red'
        : result === 'cancelled' ? 'slate' : result ? 'amber' : 'blue';
    const Icon = result === 'answered' ? PhoneCall : result === 'failed' ? TriangleAlert
        : result === 'other' || result === 'cancelled' ? PhoneOff : result ? PhoneMissed : PhoneOutgoing;
    const title = result ? (RESULT_LABEL[result] || result) : (STATE_LABEL[attempt.state] || 'Звонок');
    // Отмена — оператор положил трубку, пока АТС набирала водителя: такая попытка
    // не идёт в счёт ни строке, ни водителю, поэтому подпись объясняет это явно.
    const cancelledHint = result === 'cancelled'
        ? ' · оператор завершил звонок до ответа водителя, попытка не засчитана' : '';
    // Автосброс: трубку положил сам телефон оператора — не дождавшись ответа за
    // заданное отделом число гудков (по умолчанию пять) либо услышав сообщение сети
    // «абонент недоступен». Это обычный недозвон, попытка засчитана — поэтому и
    // подпись своя, не «отмена». Если водитель всё же успел ответить в последний
    // момент, звонок — разговор, и подпись была бы неправдой (attemptHints.js).
    const autoHint = autoHangupHint(attempt);
    const rec = recording || {};
    const groupOutcomes = Array.isArray(attempt.group_outcomes) ? attempt.group_outcomes.filter((g) => g?.name) : [];
    return (
        <li className="relative flex gap-3 py-3">
            <TimelineLine last={last} />
            <div className={`relative mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-full ${TONE[tone]}`}>
                <Icon size={14} />
            </div>
            <div className="min-w-0 flex-1">
                <div className="flex items-baseline gap-2">
                    <span className="text-[14px] font-semibold text-slate-900">{title}</span>
                    {attempt.is_success && (
                        <span
                            className="inline-flex items-center gap-1 self-center rounded-full bg-emerald-50 px-2 py-0.5 text-[11.5px] font-medium text-emerald-700 ring-1 ring-emerald-100"
                            title={tez
                                ? 'Водитель вышел на линию после этого разговора — успешка засчитана оператору'
                                : 'Водитель подписал документы после этого разговора — успешка засчитана оператору'}
                        >
                            <FileCheck2 size={11} /> Успешка
                        </span>
                    )}
                    {/* Ответ АТС — служебный текст на английском; нужен, только когда
                        разбираются, почему звонок не ушёл, поэтому он под «i». */}
                    {attempt.api_error && <span className="self-center"><IosHint text={attempt.api_error} label="Ответ АТС" /></span>}
                    {attempt.billsec > 0 && <span className="text-[13px] tabular-nums text-slate-500">{fmtDuration(attempt.billsec)}</span>}
                    <span className="ml-auto shrink-0 text-[12px] tabular-nums text-slate-400" title={SOURCE_LABEL[attempt.final_source]}>
                        {fmtClock(attempt.requested_at)}
                    </span>
                </div>
                <div className="text-[12.5px] text-slate-500">
                    {attempt.operator?.name || 'Оператор'}
                    {attempt.internal_number && <> · линия {attempt.internal_number}</>}
                    {tez && attemptModeText(attempt) && <> · {attemptModeText(attempt)}</>}
                    {cancelledHint}
                    {autoHint}
                </div>
                {attempt.outcome && !groupOutcomes.length && <OutcomeBadge outcome={attempt.outcome} className="mt-2" />}
                {groupOutcomes.length > 0 && (
                    // Вкладки итогов (27.11.2026): итог главной вкладки и итоги остальных — подписью вкладки.
                    <div className="mt-2 flex flex-wrap items-center gap-x-2.5 gap-y-1.5">
                        {attempt.outcome && <OutcomeBadge outcome={attempt.outcome} />}
                        {groupOutcomes.map((g) => (
                            <span key={g.group} className="inline-flex min-w-0 items-center gap-1.5 text-[12px] text-slate-500">
                                {g.group_name}
                                <OutcomeBadge
                                    small
                                    outcome={{ name: g.name, color: g.color, subtype: g.subtype ? { name: g.subtype } : null }}
                                />
                            </span>
                        ))}
                    </div>
                )}
                {tez && attemptDueText(attempt) && (
                    <div className="mt-1.5 flex items-center gap-1.5 text-[12.5px] text-slate-600">
                        <CalendarClock size={13} className="shrink-0 text-slate-400" />
                        {attemptDueText(attempt)}
                    </div>
                )}
                {tez && Array.isArray(attempt.offers) && attempt.offers.length > 0 && (
                    <div className="mt-1.5 flex flex-wrap items-center gap-1">
                        <span className="text-[12px] text-slate-500">Предложили:</span>
                        {attempt.offers.map((o) => (
                            <span key={o.id} className="rounded-full bg-slate-100 px-2 py-0.5 text-[11.5px] text-slate-700">{o.title}</span>
                        ))}
                    </div>
                )}
                {tez && attempt.wrapup_expired_at && (
                    <div className="mt-1.5 text-[12px] text-amber-600">
                        Итог не успели поставить за время постобработки — телефон поставил «Офлайн»
                    </div>
                )}
                {attempt.comment && <Bubble>{attempt.comment}</Bubble>}
                {attempt.recording_available && (
                    <div className="mt-2">
                        {rec.url ? (
                            // autoPlay: запись запросили нажатием, второе нажатие «▶» было бы лишним.
                            <audio controls autoPlay preload="auto" src={rec.url} className="h-9 w-full max-w-md" aria-label="Запись разговора" />
                        ) : (
                            <button
                                type="button"
                                onClick={() => onRecording(attempt.id)}
                                disabled={rec.loading}
                                className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-3 py-1.5 text-[12.5px] font-medium text-slate-700 transition hover:bg-slate-200 active:scale-[0.98] disabled:opacity-60"
                            >
                                {rec.loading ? <Loader2 size={12} className="animate-spin" /> : <Play size={12} className="fill-current" />}
                                {rec.loading ? 'Запрашиваем у АТС…' : 'Прослушать запись'}
                            </button>
                        )}
                        {rec.error && <div className="mt-1 text-[12px] text-rose-600">{rec.error}</div>}
                    </div>
                )}
            </div>
        </li>
    );
};

const EVENT_META = {
    requeue: { label: 'Вернули в список', Icon: Undo2 },
    restore: { label: 'Вернули в обзвон', Icon: Undo2 },
    exclude: { label: 'Исключили из обзвона', Icon: Ban },
    note: { label: 'Заметка', Icon: StickyNote },
    // #469, п. 6: оператор записал из iCORE Phone, что было без звонка (переписка, согласие, решённый вопрос).
    comment: { label: 'Комментарий без звонка', Icon: MessageSquareText },
    // 09.12.2026: водитель оставил заявку на сайте (Тильда) — ответы анкеты и страница формы.
    site: { label: 'Заявка с сайта', Icon: Globe },
};

const EventItem = ({ event, last = false }) => {
    const meta = EVENT_META[event.kind] || { label: event.kind, Icon: StickyNote };
    const label = event.kind === 'note' && !event.note ? 'Заметку убрали' : meta.label;
    return (
        <li className="relative flex gap-3 py-3">
            <TimelineLine last={last} />
            <div className={`relative mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-full ${TONE.slate}`}>
                <meta.Icon size={14} />
            </div>
            <div className="min-w-0 flex-1">
                <div className="flex items-baseline gap-2">
                    <span className="text-[14px] font-semibold text-slate-900">{label}</span>
                    <span className="ml-auto shrink-0 text-[12px] tabular-nums text-slate-400">{fmtClock(event.at)}</span>
                </div>
                <div className="text-[12.5px] text-slate-500">{event.actor?.name || 'Руководитель'}</div>
                {event.note && <Bubble>{event.note}</Bubble>}
            </div>
        </li>
    );
};

/* История по дням: заголовок дня (прилипает к верху колонки, пока листаешь его
   события), под ним события без повторения даты у каждого. */
const History = ({ lead, recordings, onRecording, tez = false }) => {
    const groups = useMemo(() => {
        const timeline = [
            ...(lead.attempts || []).map((a) => ({ kind: 'attempt', at: a.requested_at, item: a })),
            ...(lead.events || []).map((e) => ({ kind: 'event', at: e.at, item: e })),
        ].sort((x, y) => String(y.at || '').localeCompare(String(x.at || '')));
        const out = [];
        timeline.forEach((t) => {
            const key = dayKey(t.at);
            if (!out.length || out[out.length - 1].key !== key) out.push({ key, at: t.at, items: [] });
            out[out.length - 1].items.push(t);
        });
        return out;
    }, [lead.attempts, lead.events]);

    if (!groups.length) {
        return (
            <div className="px-6 py-14 text-center">
                <div className="mx-auto grid h-12 w-12 place-items-center rounded-2xl bg-slate-100 text-slate-400">
                    <PhoneOutgoing size={18} />
                </div>
                <div className="mt-3 text-[14px] font-semibold text-slate-800">Звонков ещё не было</div>
                <div className="mt-1 text-[12.5px] text-slate-500">Здесь появятся звонки операторов и действия руководителей.</div>
            </div>
        );
    }
    return groups.map((g) => (
        <section key={g.key || 'none'}>
            <div className="sticky top-0 z-10 border-y border-slate-100 bg-slate-50/95 px-4 py-1.5 text-[12px] font-semibold text-slate-500 backdrop-blur lg:px-5">
                {fmtDay(g.at)}
            </div>
            <ul className="px-4 pb-1 lg:px-5">
                {g.items.map((t, i) => (t.kind === 'attempt'
                    ? <AttemptItem key={`a-${t.item.id}`} attempt={t.item} recording={recordings[t.item.id]} onRecording={onRecording} last={i === g.items.length - 1} tez={tez} />
                    : <EventItem key={`e-${t.item.id}`} event={t.item} last={i === g.items.length - 1} />))}
            </ul>
        </section>
    ));
};

/* Сводка наверху правой колонки: этап крупно (цвет и значок — в тон точке этапа
   в списке), под ним что за ним стоит, и три числа, по которым историю водителя
   видно, не читая её: попытки, звонки, время разговоров. */
const STAGE_BADGE = {
    queue: { Icon: Clock3, tone: 'slate' },
    waiting: { Icon: Hourglass, tone: 'amber' },
    parked: { Icon: CirclePause, tone: 'slate' },
    issued: { Icon: PhoneOutgoing, tone: 'blue' },
    answered: { Icon: PhoneCall, tone: 'green' },
    exhausted: { Icon: PhoneMissed, tone: 'red' },
    excluded: { Icon: Ban, tone: 'slate' },
    sign_wait: { Icon: FileClock, tone: 'sky' },
    signed: { Icon: FileCheck2, tone: 'green' },
    // Автообзвон Тез: свой срок оператора и цель — выход на линию, а не документы.
    callback: { Icon: CalendarClock, tone: 'amber' },
    followup: { Icon: CalendarClock, tone: 'sky' },
};
const TEZ_SIGNED_BADGE = { Icon: CarFront, tone: 'green' };

const LeadSummary = ({ lead, tez = false, activation = false }) => {
    const badge = (tez && lead.stage === 'signed' ? TEZ_SIGNED_BADGE : STAGE_BADGE[lead.stage]) || STAGE_BADGE.queue;
    const detail = detailWithSign(lead, tez, activation);
    const attempts = Array.isArray(lead.attempts) ? lead.attempts : null;
    const calls = attempts ? attempts.filter((a) => a.result !== 'cancelled').length : null;
    const talk = attempts ? attempts.reduce((sum, a) => sum + (a.result === 'answered' ? Number(a.billsec) || 0 : 0), 0) : null;
    const stats = [
        { label: 'Попытки', value: `${lead.attempts_total} из ${lead.max_attempts}` },
        { label: 'Звонков', value: calls == null ? '…' : String(calls) },
        { label: 'Разговоры', value: talk == null ? '…' : (talk ? fmtDuration(talk) : '—') },
    ];
    return (
        <div className={`${iosCard} p-4`}>
            <div className="flex items-start gap-3">
                <div className={`grid h-10 w-10 shrink-0 place-items-center rounded-full ${TONE[badge.tone]}`}>
                    <badge.Icon size={17} />
                </div>
                <div className="min-w-0 pt-0.5">
                    <div className="text-[15px] font-semibold leading-tight text-slate-900">
                        {activation ? activationStageLabel(lead) : tez ? tezStageLabel(lead) : lead.stage_label}
                    </div>
                    {detail && <div className="mt-0.5 text-[12.5px] leading-snug text-slate-500">{detail}</div>}
                </div>
            </div>
            <div className="mt-3.5 grid grid-cols-3 gap-2">
                {stats.map((st) => (
                    <div key={st.label} className="rounded-xl bg-slate-50 px-2.5 py-2">
                        <div className="text-[11px] text-slate-500">{st.label}</div>
                        <div className="mt-0.5 text-[14px] font-semibold tabular-nums text-slate-900">{st.value}</div>
                    </div>
                ))}
            </div>
        </div>
    );
};

const NoteSection = ({ lead, canEdit, busy, draft, setDraft, onSave }) => {
    if (!canEdit && !lead.note) return null;
    const editing = draft !== null;
    const changed = editing && draft.trim() !== (lead.note || '').trim();
    return (
        <section className="space-y-1.5">
            <div className="flex items-center gap-1.5">
                <span className={iosGroupLabel}>Заметка</span>
                <IosHint text="Заметку видят только руководители в журнале. Оператору в телефоне она не показывается." />
            </div>
            <div className={`${iosCard} overflow-hidden`}>
                {editing ? (
                    <div className="p-3">
                        <textarea
                            value={draft}
                            onChange={(e) => setDraft(e.target.value)}
                            onKeyDown={(e) => {
                                if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && changed && !busy) onSave();
                            }}
                            rows={3}
                            maxLength={500}
                            autoFocus
                            placeholder="Например: просил звонить после 18:00"
                            className={`${iosInput} resize-none`}
                        />
                        <div className="mt-2 flex items-center justify-end gap-2">
                            <span className="mr-auto text-[11.5px] tabular-nums text-slate-400">{draft.length}/500</span>
                            <button type="button" onClick={() => setDraft(null)} className={iosBtnGhost}>Отмена</button>
                            <button type="button" onClick={onSave} disabled={busy || !changed} className={iosBtnPrimary}>
                                {busy && <Loader2 size={13} className="animate-spin" />}
                                Сохранить
                            </button>
                        </div>
                    </div>
                ) : lead.note ? (
                    <div className="flex items-start gap-3 px-4 py-3">
                        <div className="min-w-0 flex-1 whitespace-pre-wrap break-words text-[13.5px] leading-snug text-slate-800">{lead.note}</div>
                        {canEdit && (
                            <button type="button" onClick={() => setDraft(lead.note || '')} className="shrink-0 text-[13px] font-medium text-blue-600 hover:text-blue-700">
                                Изменить
                            </button>
                        )}
                    </div>
                ) : (
                    <button
                        type="button"
                        onClick={() => setDraft('')}
                        className="flex w-full items-center gap-2 px-4 py-3 text-left text-[13.5px] font-medium text-blue-600 transition hover:bg-slate-50"
                    >
                        <Plus size={15} /> Добавить заметку
                    </button>
                )}
            </div>
        </section>
    );
};

/* Дополнительные номера водителя Тез (задача #469, п. 5): водитель работает и с другого номера — его заказы с
   любого из номеров засчитываются оператору, а водитель остаётся одной строкой. Номера — хвостом, как основной;
   добавить и убрать может руководитель, оператор добавляет своему водителю в iCORE Phone. Номер в поле —
   любым видом: сервер приводит его к +7 и сам проверяет, что он не основной и не другого водителя базы. */
const PHONE_DIGITS_MIN = 10;
const phoneDigits = (s) => String(s || '').replace(/\D/g, '');

const ExtraPhonesSection = ({ phones, canEdit, busy, onAdd, onRemove }) => {
    const [draft, setDraft] = useState(null); // null — поле закрыто
    const [removing, setRemoving] = useState(null); // id номера, который подтверждают убрать
    const list = Array.isArray(phones) ? phones : [];
    if (!canEdit && !list.length) return null;
    const full = list.length >= 5;
    const ready = draft !== null && phoneDigits(draft).length >= PHONE_DIGITS_MIN && !busy;
    const add = async () => {
        if (!ready) return;
        if (await onAdd(draft.trim())) setDraft(null);
    };
    return (
        <section className="space-y-1.5">
            <div className="flex items-center gap-1.5">
                <span className={iosGroupLabel}>Другие номера</span>
                <IosHint text="Водитель работает и с этих номеров: заказы с любого из них засчитываются оператору, водитель остаётся одной строкой. Оператор добавляет номер своему водителю в iCORE Phone." />
            </div>
            <div className={`${iosCard} overflow-hidden`}>
                {list.length > 0 && (
                    <div className="ml-4 divide-y divide-slate-100">
                        {list.map((p) => (
                            <div key={p.id} className="flex items-center gap-3 py-2.5 pr-3">
                                <div className="min-w-0 flex-1">
                                    <div className="text-[13.5px] tabular-nums text-slate-900">{p.phone}</div>
                                    <div className="truncate text-[12px] text-slate-400">
                                        {[p.added_by, fmtDate(p.added_at)].filter(Boolean).join(' · ')}
                                    </div>
                                </div>
                                {canEdit && (removing === p.id ? (
                                    <div className="flex shrink-0 items-center gap-1.5">
                                        <button type="button" onClick={() => setRemoving(null)} className={iosBtnGhost}>Отмена</button>
                                        <button
                                            type="button"
                                            disabled={busy}
                                            onClick={async () => { if (await onRemove(p.id)) setRemoving(null); }}
                                            className={BTN_DANGER_GHOST}
                                        >
                                            {busy && <Loader2 size={13} className="animate-spin" />}
                                            Убрать
                                        </button>
                                    </div>
                                ) : (
                                    <button
                                        type="button"
                                        onClick={() => setRemoving(p.id)}
                                        aria-label={`Убрать номер ${p.phone}`}
                                        className="grid h-7 w-7 shrink-0 place-items-center rounded-full text-slate-400 transition hover:bg-slate-100 hover:text-slate-600"
                                    >
                                        <X size={15} />
                                    </button>
                                ))}
                            </div>
                        ))}
                    </div>
                )}
                {canEdit && (draft !== null ? (
                    <div className={`p-3 ${list.length ? 'border-t border-slate-100' : ''}`}>
                        <input
                            value={draft}
                            onChange={(e) => setDraft(e.target.value)}
                            onKeyDown={(e) => {
                                if (e.key === 'Enter') add();
                                if (e.key === 'Escape') setDraft(null);
                            }}
                            data-own-escape
                            inputMode="tel"
                            maxLength={24}
                            autoFocus
                            placeholder="+7 700 000 00 00"
                            className={`${iosInput} tabular-nums`}
                        />
                        <div className="mt-2 flex items-center justify-end gap-2">
                            <button type="button" onClick={() => setDraft(null)} className={iosBtnGhost}>Отмена</button>
                            <button type="button" onClick={add} disabled={!ready} className={iosBtnPrimary}>
                                {busy && <Loader2 size={13} className="animate-spin" />}
                                Добавить
                            </button>
                        </div>
                    </div>
                ) : full ? (
                    <div className={`px-4 py-2.5 text-[12.5px] text-slate-400 ${list.length ? 'border-t border-slate-100' : ''}`}>
                        Больше пяти номеров не добавить
                    </div>
                ) : (
                    <button
                        type="button"
                        onClick={() => setDraft('')}
                        className={`flex w-full items-center gap-2 px-4 py-3 text-left text-[13.5px] font-medium text-blue-600 transition hover:bg-slate-50 ${list.length ? 'border-t border-slate-100' : ''}`}
                    >
                        <Plus size={15} /> Добавить номер
                    </button>
                ))}
            </div>
        </section>
    );
};

/* Сколько документов в каком статусе: «подписан ×2 · ждёт подписи водителя». */
const docsSummary = (docs = []) => {
    if (!docs.length) return '';
    const counts = new Map();
    docs.forEach((d) => counts.set(d.label || d.status, (counts.get(d.label || d.status) || 0) + 1));
    const parts = [...counts.entries()].map(([label, n]) => (n > 1 ? `${label} ×${n}` : label));
    return `${docs.length} ${plural(docs.length, 'документ', 'документа', 'документов')}: ${parts.join(' · ')}`;
};

/* Подписание документов по Sapar: статус, ИИН хвостом, когда проверяли, кому
   засчитано. Кнопка «Проверить подписание» — в полосе действий внизу окна,
   вместе с остальными действиями над водителем. */
const SignSection = ({ lead }) => {
    const sign = lead.sign || {};
    const meta = signMeta(sign.status);
    const signed = sign.status === 'signed';
    const title = sign.doc_month_label ? `Документы за ${sign.doc_month_label.toLowerCase()}` : 'Документы';
    return (
        <section className="space-y-1.5">
            <div className="flex items-center gap-1.5">
                <span className={iosGroupLabel}>{title}</span>
                <IosHint text="Подписание проверяется по ИИН в Sapar по кругу, без перерыва: о каждом неподписавшем водителе базы сервер спрашивает раз в несколько минут (когда закончится текущий круг — в «Аналитике»). Документы месяца приходят в следующем, поэтому база месяца проверяется по документам прошлого. Общий статус — худший из документов. Подписал — когда водитель подписал все документы, даже если они ещё на проверке у Яндекса: успешка засчитывается сразу, статус Яндекса сервер обновляет сам. Успешка — оператору, который последним поговорил с водителем не меньше 10 секунд до подписи." />
            </div>
            <div className={`${iosCard} overflow-hidden`}>
                <div className="ml-4 divide-y divide-slate-100">
                    {/* У подписавшего статус уже назван этапом выше — вместо второго
                        «Подписал» строка «Успешка» с временем подписи. */}
                    {!signed && (
                        <InfoRow label="Статус" sub={docsSummary(sign.documents)} subTitle={docsSummary(sign.documents)}>
                            <span className="inline-flex items-center gap-1.5">
                                <span className="h-2 w-2 rounded-full" style={{ backgroundColor: meta.color }} />
                                {sign.label || meta.label}
                            </span>
                        </InfoRow>
                    )}
                    {signed && (
                        <InfoRow
                            label="Успешка"
                            sub={[sign.signed_at ? `подписал ${fmtWhen(sign.signed_at)}` : '',
                                sign.documents?.length ? `${sign.documents.length} ${plural(sign.documents.length, 'документ', 'документа', 'документов')}` : '']
                                .filter(Boolean).join(' · ')}
                        >
                            {sign.success ? sign.success.operator?.name || 'Оператор'
                                : <span className="text-slate-500">{successText(sign)}</span>}
                        </InfoRow>
                    )}
                    <InfoRow label="ИИН">
                        {lead.iin_masked ? <span className="tabular-nums">{lead.iin_masked}</span>
                            : <span className="text-slate-400">не указан</span>}
                    </InfoRow>
                    {lead.has_iin && !signed && (
                        <InfoRow label="Проверено" sub={sign.error ? 'Sapar не ответил — спросим снова' : ''} subTitle={sign.error}>
                            {sign.checked_at ? fmtWhen(sign.checked_at) : <span className="text-slate-400">ещё нет</span>}
                        </InfoRow>
                    )}
                </div>
            </div>
        </section>
    );
};

/* Автообзвон Тез: вместо документов — поездки водителя по TEZ APP и кому засчитан
   выход на линию. Кнопка «Проверить поездки» — в полосе действий внизу окна. */
const TripSection = ({ lead }) => {
    const trip = lead.trip || {};
    const sign = lead.sign || {};
    const online = lead.stage === 'signed';
    const label = tripLabel(trip);
    const registration = registrationLabel(trip);
    return (
        <section className="space-y-1.5">
            <div className="flex items-center gap-1.5">
                <span className={iosGroupLabel}>Поездки в TEZ APP</span>
                <IosHint text="Сервер спрашивает TEZ APP по номеру раз в час и перед звонком: был ли у водителя завершённый заказ в этом месяце и есть ли у него аккаунт. Вышел на линию — водитель уходит из обзвона; успешка — оператору, который последним поговорил с ним не меньше 10 секунд до первого заказа. Если файл вернул водителя в обзвон, считаются разговоры после возврата. «Зарегистрирован» — когда создан аккаунт в TEZ APP; «Не зарегистрирован» — аккаунта нет или он удалён." />
            </div>
            <div className={`${iosCard} overflow-hidden`}>
                <div className="ml-4 divide-y divide-slate-100">
                    {online ? (
                        <InfoRow
                            label="Успешка"
                            sub={trip.month_first_order_at ? `первый заказ ${fmtWhen(trip.month_first_order_at)}` : ''}
                        >
                            {sign.success ? sign.success.operator?.name || 'Оператор'
                                : <span className="text-slate-500">{tezSuccessText(sign)}</span>}
                        </InfoRow>
                    ) : (
                        <InfoRow label="Поездки">
                            {label || <span className="text-slate-400">ещё не проверяли</span>}
                        </InfoRow>
                    )}
                    <InfoRow label="Регистрация">
                        {registration || <span className="text-slate-400">ещё не проверяли</span>}
                    </InfoRow>
                    {lead.promised_online_at && (
                        <InfoRow label="Обещал выйти">{fmtWhen(lead.promised_online_at)}</InfoRow>
                    )}
                    {lead.returned?.at && (
                        <InfoRow label="Снова в обзвоне" sub={lead.returned.label || 'как новый'}>
                            {fmtWhen(lead.returned.at)}
                        </InfoRow>
                    )}
                    <InfoRow label="Проверено">
                        {trip.checked_at ? fmtWhen(trip.checked_at) : <span className="text-slate-400">ещё нет</span>}
                    </InfoRow>
                    {lead.profile_url && (
                        <InfoRow label="Профиль">
                            <a href={lead.profile_url} target="_blank" rel="noreferrer" className="font-medium text-blue-600 hover:underline">
                                открыть в админке
                            </a>
                        </InfoRow>
                    )}
                </div>
            </div>
        </section>
    );
};

/* «Активация водителей» (26.11.2026): поездки (CRM) и провайдер ЭДО (кабинет Fleet), у каждого — своя кнопка
   «Обновить» (решение владельца: кнопки у руководителя в журнале; в телефоне — следующим выпуском). Ниже — кто
   перевёл на Sapar, парк, ID водителя и ссылка в кабинет Fleet. */
const PROVIDER_DOT = { green: '#16a34a', amber: '#eda100', slate: '#94a3b8' };

const RefreshLink = ({ onClick, busy, disabled, children }) => (
    <button
        type="button"
        onClick={onClick}
        disabled={busy || disabled}
        className="inline-flex items-center gap-1 text-[12px] font-medium text-blue-600 transition hover:text-blue-700 disabled:cursor-default disabled:text-slate-400"
    >
        {busy ? <Loader2 size={12} className="animate-spin" /> : <RefreshCw size={12} />}
        {children}
    </button>
);

const ActivationSection = ({ lead, canCheck, checking, onCheck }) => {
    const block = lead.activation || {};
    const sign = lead.sign || {};
    const reached = lead.stage === 'signed';
    // Проверка обзвона (05.12.2026): у «поездок» — поездки, у «провайдера» — провайдер ЭДО; другая не спрашивается.
    const byProvider = block.check_kind === 'provider';
    const target = block.target_provider || 'Sapar';
    const progress = tripsProgress(block);
    const left = tripsLeft(block);
    const tripsSub = [
        block.trips_from_file ? 'из файла, CRM ещё не проверяла' : block.trips_checked_at ? `CRM · ${fmtWhen(block.trips_checked_at)}` : '',
        left ? `не хватает ${left}` : '',
    ].filter(Boolean).join(' · ');
    const providerSub = [providerSourceText(block), block.provider_checked_at ? fmtWhen(block.provider_checked_at) : '']
        .filter(Boolean).join(' · ');
    const sapar = saparText(block);
    return (
        <section className="space-y-1.5">
            <div className="flex items-center gap-1.5">
                <span className={iosGroupLabel}>{byProvider ? 'Провайдер ЭДО' : 'Поездки'}</span>
                <IosHint text={byProvider
                    ? `Провайдер ЭДО — из карточки водителя в кабинете Fleet: после разговора, раз в сутки и перед звонком, если ему больше 6 часов. Перешёл на ${target} — уходит из обзвона, успешка оператору, который последним поговорил с ним не меньше 10 секунд до перехода. «Обновить» спрашивает сразу.`
                    : `Поездки — завершённые поездки водителя за всё время, по CRM: сервер спрашивает раз в час и перед звонком. Добрал ${block.trips_goal ?? 50} — уходит из обзвона, успешка оператору, который последним поговорил с ним не меньше 10 секунд до этого. «Обновить» спрашивает сразу.`} />
            </div>
            <div className={`${iosCard} overflow-hidden`}>
                <div className="ml-4 divide-y divide-slate-100">
                    {reached ? (
                        <InfoRow label="Успешка" sub={block.reached_at ? `${byProvider ? 'перешёл' : 'добрал'} ${fmtWhen(block.reached_at)}` : ''}>
                            {sign.success ? sign.success.operator?.name || 'Оператор'
                                : <span className="text-slate-500">{activationSuccessText(sign, block)}</span>}
                        </InfoRow>
                    ) : !byProvider && (
                        <div className="py-2.5 pr-4">
                            <div className="flex items-start justify-between gap-4">
                                <div className="shrink-0 text-[13.5px] text-slate-500">Поездки</div>
                                <div className="min-w-0 text-right">
                                    <div className="text-[13.5px] font-medium text-slate-900">{tripsLabel(block)}</div>
                                    {tripsSub && <div className="truncate text-[12px] text-slate-400">{tripsSub}</div>}
                                    {block.trips_error && <div className="text-[12px] text-rose-600">{block.trips_error}</div>}
                                </div>
                            </div>
                            {progress !== null && (
                                <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-slate-100" aria-hidden="true">
                                    <div className="h-full rounded-full bg-emerald-500" style={{ width: `${progress}%` }} />
                                </div>
                            )}
                            {canCheck && (
                                <div className="mt-1.5 text-right">
                                    <RefreshLink onClick={() => onCheck('trips')} busy={checking === 'trips'} disabled={Boolean(checking)}>
                                        Обновить поездки
                                    </RefreshLink>
                                </div>
                            )}
                        </div>
                    )}
                    {byProvider && (
                    <div className="py-2.5 pr-4">
                        <div className="flex items-start justify-between gap-4">
                            <div className="shrink-0 text-[13.5px] text-slate-500">Провайдер ЭДО</div>
                            <div className="min-w-0 text-right">
                                <div className="inline-flex items-center gap-1.5 text-[13.5px] font-medium text-slate-900">
                                    <span className="h-2 w-2 rounded-full" style={{ backgroundColor: PROVIDER_DOT[providerTone(block)] }} />
                                    {providerLabel(block).replace(/^ЭДО: /, '')}
                                </div>
                                {providerSub && <div className="truncate text-[12px] text-slate-400">{providerSub}</div>}
                                {block.provider_error && <div className="text-[12px] text-rose-600">{block.provider_error}</div>}
                            </div>
                        </div>
                        {canCheck && !reached && !(block.on_target ?? block.on_sapar) && (
                            <div className="mt-1.5 text-right">
                                <RefreshLink onClick={() => onCheck('provider')} busy={checking === 'provider'} disabled={Boolean(checking)}>
                                    Обновить провайдера
                                </RefreshLink>
                            </div>
                        )}
                    </div>
                    )}
                    {sapar && <InfoRow label="Sapar" sub={block.sapar?.at ? fmtWhen(block.sapar.at) : ''}>{sapar}</InfoRow>}
                    {block.park_name && <InfoRow label="Диспетчерская">{block.park_name}</InfoRow>}
                    {block.driver_id && (
                        <InfoRow label="ID водителя">
                            <span className="font-mono text-[12px]">{block.driver_id}</span>
                        </InfoRow>
                    )}
                    {block.fleet_url && (
                        <InfoRow label="Кабинет Fleet">
                            <a href={block.fleet_url} target="_blank" rel="noreferrer" className="font-medium text-blue-600 hover:underline">
                                открыть карточку
                            </a>
                        </InfoRow>
                    )}
                </div>
            </div>
        </section>
    );
};

/* Сообщения WhatsApp, которые операторы отправили водителю: у Тез — шаблоны ChatApp, у удалённого КЦ — сообщение о
   подписании через Syntony (15.12.2026). */
const WaSection = ({ messages }) => (
    <section className="space-y-1.5">
        <div className={iosGroupLabel}>WhatsApp</div>
        <div className={`${iosCard} overflow-hidden`}>
            <div className="ml-4 divide-y divide-slate-100">
                {messages.map((m, i) => (
                    // eslint-disable-next-line react/no-array-index-key
                    <InfoRow
                        key={i}
                        label={m.template_title || 'Шаблон'}
                        sub={[m.operator_name, fmtWhen(m.sent_at || m.created_at)].filter(Boolean).join(' · ')}
                        subTitle={m.error || undefined}
                    >
                        <span className={m.status === 'failed' ? 'text-rose-600' : m.status === 'sent' ? 'text-slate-900' : 'text-slate-500'}>
                            {WA_STATUS_LABEL[m.status] || m.status}
                        </span>
                    </InfoRow>
                ))}
            </div>
        </div>
    </section>
);

const CONFIRM_TEXT = {
    exclude: 'Исключить водителя из обзвона? Операторы больше его не получат.',
    requeue: 'Вернуть водителя в список? Попытки обнулятся. Если его строка ещё на экране у оператора — '
        + 'она снова станет доступной для звонка, иначе водитель попадёт в ближайшую порцию.',
    restore: 'Вернуть водителя в обзвон? Попытки обнулятся, он попадёт в ближайшую порцию.',
};

const LeadSheet = ({
    open, lead, loading, error, canEdit, busy, recordings,
    onClose, onRetry, onRequeue, onExclude, onSaveNote, onRecording, onSignCheck, checking, tez = false,
    activation = false, onAddPhone, onRemovePhone,
}) => {
    const [confirm, setConfirm] = useState(null); // 'requeue' | 'restore' | 'exclude' | null
    const [reason, setReason] = useState('');
    const [noteDraft, setNoteDraft] = useState(null); // null — заметку не редактируем
    const leadId = lead?.id;

    useEffect(() => { setConfirm(null); setReason(''); setNoteDraft(null); }, [leadId, open]);

    /* Набранная, но не сохранённая заметка не должна пропадать от промаха мимо
       окна, крестика или системного «назад»: спрашиваем. false — окно остаётся
       (так его понимают и IosModal, и жест «назад» на телефоне). */
    const noteDirty = noteDraft !== null && noteDraft.trim() !== (lead?.note || '').trim();
    const requestClose = () => {
        if (noteDirty && !window.confirm('Заметка не сохранена. Закрыть карточку без неё?')) return false;
        onClose();
        return true;
    };

    /* Escape снимает сперва то, что открыто внутри окна (подтверждение, правку
       заметки), и только потом закрывает само окно. Нажатие, пришедшее из
       раскрытого элемента (подсказка «i» и т. п.), — его собственное: оно
       закрывает подсказку, а не карточку.
       Слушаем в фазе ЗАХВАТА: на всплытии React уже успевает перерисовать
       подсказку закрытой, и aria-expanded="true" на ней было бы не застать. */
    const escRef = useRef(null);
    escRef.current = (e) => {
        // data-own-escape — поле, которое закрывает Escape само (новый номер водителя).
        if (e.target?.closest?.('[aria-expanded="true"], [data-own-escape]')) return;
        if (confirm) { setConfirm(null); setReason(''); return; }
        if (noteDraft !== null) { setNoteDraft(null); return; }
        requestClose();
    };
    useEffect(() => {
        if (!open) return undefined;
        const onKey = (e) => { if (e.key === 'Escape') escRef.current?.(e); };
        window.addEventListener('keydown', onKey, true);
        return () => window.removeEventListener('keydown', onKey, true);
    }, [open]);

    const historyReady = Array.isArray(lead?.attempts);
    // У Тез вернуть в список можно и того, кто ждёт своего перезвона или дожима: срок снимается.
    const requeueStages = tez ? ['answered', 'exhausted', 'waiting', 'excluded', 'callback', 'followup']
        : ['answered', 'exhausted', 'waiting', 'excluded'];
    const canRequeue = canEdit && historyReady && requeueStages.includes(lead.stage);
    // Подписавшему ни возврат, ни исключение не нужны: обзвон для него окончен.
    // Ждущему Яндекс — тоже: из обзвона он ушёл, а этап «На проверке у Яндекса»
    // сервер ставит раньше «Исключён», так что исключение не было бы видно.
    const canExclude = canEdit && historyReady && lead.stage !== 'excluded' && lead.stage !== 'signed'
        && lead.stage !== 'sign_wait';
    const requeueKind = lead?.stage === 'excluded' ? 'restore' : 'requeue';

    const submit = async () => {
        const ok = await (confirm === 'exclude' ? onExclude(reason) : onRequeue(reason));
        if (ok) { setConfirm(null); setReason(''); }
    };
    const saveNote = async () => {
        if (await onSaveNote(noteDraft)) setNoteDraft(null);
    };

    // «Проверить подписание» — водителю с ИИН, пока он не подписал (подписавшего не перепроверяем).
    // У Тез — «Проверить поездки»: ИИН не нужен, вышедшего на линию не перепроверяем.
    const canCheck = canEdit && historyReady && lead.stage !== 'signed'
        && (tez || (lead.has_iin && lead.sign?.can_check !== false));

    /* Полоса действий внизу окна — все действия над водителем в одном месте:
       разрушительное слева и отдельно от остальных, главное — справа, последним. */
    let footer = null;
    if (lead && (canRequeue || canExclude || canCheck)) {
        footer = confirm ? (
            <div className="w-full space-y-2.5">
                <div className="text-[13px] leading-snug text-slate-700">
                    {CONFIRM_TEXT[confirm]}
                    {confirm === 'exclude' && lead.stage === 'issued' ? ' Строка уйдёт из списка оператора.' : ''}
                </div>
                <div className="flex flex-col gap-2 lg:flex-row lg:items-center">
                    <input
                        value={reason}
                        onChange={(e) => setReason(e.target.value)}
                        onKeyDown={(e) => { if (e.key === 'Enter' && !busy) submit(); }}
                        maxLength={500}
                        autoFocus
                        placeholder="Причина — необязательно"
                        className={`${iosInput} lg:flex-1`}
                    />
                    <div className="flex shrink-0 justify-end gap-2">
                        <button type="button" onClick={() => { setConfirm(null); setReason(''); }} className={iosBtnSecondary}>Отмена</button>
                        <button type="button" disabled={busy} onClick={submit} className={confirm === 'exclude' ? BTN_DANGER : iosBtnPrimary}>
                            {busy && <Loader2 size={14} className="animate-spin" />}
                            {confirm === 'exclude' ? 'Исключить' : requeueKind === 'restore' ? 'Вернуть в обзвон' : 'Вернуть в список'}
                        </button>
                    </div>
                </div>
            </div>
        ) : (
            <>
                {canExclude && (
                    <button type="button" onClick={() => setConfirm('exclude')} className={`${BTN_DANGER_GHOST} mr-auto`}>
                        <Ban size={14} /> Исключить из обзвона
                    </button>
                )}
                {/* Без «i»: подвал окна режет всплывающую подсказку своим краем. */}
                {lead.stage === 'issued' && (
                    <span className="text-[12.5px] text-slate-500">Сейчас у оператора — вернуть можно после звонка</span>
                )}
                {canCheck && (
                    <button type="button" onClick={() => onSignCheck('')} disabled={Boolean(checking)} className={iosBtnSecondary}>
                        {checking === 'all' ? <Loader2 size={14} className="animate-spin" /> : <RefreshCw size={14} />}
                        {activation ? 'Обновить поездки и ЭДО' : tez ? 'Проверить поездки' : 'Проверить подписание'}
                    </button>
                )}
                {canRequeue && (
                    <button type="button" onClick={() => setConfirm(requeueKind)} className={iosBtnPrimary}>
                        <Undo2 size={15} /> {requeueKind === 'restore' ? 'Вернуть в обзвон' : 'Вернуть в список'}
                    </button>
                )}
            </>
        );
    }

    const firstBatch = lead?.batches?.[0];
    const batchLine = [firstBatch?.file_name, fmtDate(firstBatch?.uploaded_at || lead?.created_at), firstBatch?.uploaded_by]
        .filter(Boolean).join(' · ');
    const eventsCount = historyReady ? (lead.events || []).length : 0;
    const callsCount = historyReady ? lead.attempts.length : 0;
    const historyCount = [
        callsCount ? `${callsCount} ${plural(callsCount, 'звонок', 'звонка', 'звонков')}` : '',
        eventsCount ? `${eventsCount} ${plural(eventsCount, 'действие', 'действия', 'действий')}` : '',
    ].filter(Boolean).join(' · ');

    /* Раскладка — как у окна-инспектора в macOS. На широком экране слева история
       (белое полотно, своя прокрутка), справа сведения о водителе (серая панель с
       группами, своя прокрутка), внизу — полоса действий: историю можно листать,
       не теряя из виду этап, документы и заметку. Высота окна постоянная — оно не
       прыгает, пока догружается история. На узком экране — одна колонка: сводка,
       группы, история; действия так же внизу. */
    return (
        <IosModal
            open={open}
            onClose={requestClose}
            title={lead?.full_name || (loading ? 'Загрузка…' : 'Водитель')}
            subtitle={lead ? [lead.phone_masked, monthLabel(lead.period)].filter(Boolean).join(' · ') : undefined}
            maxWidth="max-w-5xl"
            bodyClassName="thin-scroll flex-1 overflow-y-auto overflow-x-hidden overscroll-contain lg:overflow-hidden"
            footer={footer}
        >
            {!lead && error ? (
                <div className="px-4 py-10 text-center">
                    <div className="text-[13.5px] text-rose-600">{error}</div>
                    <button type="button" onClick={onRetry} className={`${iosBtnSecondary} mt-3`}>Повторить</button>
                </div>
            ) : !lead ? (
                <div className="space-y-3 px-5 py-6">
                    <Skeleton className="h-4 w-1/2" /><Skeleton className="h-4 w-2/3" /><Skeleton className="h-4 w-1/3" />
                </div>
            ) : (
                <div className="flex flex-col gap-4 py-4 lg:grid lg:h-[min(760px,calc(92vh-9rem))] lg:grid-cols-[minmax(0,1fr)_360px] lg:gap-0 lg:py-0">
                    <aside
                        aria-label="О водителе"
                        className="thin-scroll space-y-4 px-4 lg:order-2 lg:overflow-y-auto lg:overscroll-contain lg:border-l lg:border-slate-200/70 lg:px-5 lg:py-5"
                    >
                        <LeadSummary lead={lead} tez={tez} activation={activation} />

                        <section className="space-y-1.5">
                            <div className={iosGroupLabel}>Обзвон</div>
                            <div className={`${iosCard} overflow-hidden`}>
                                <div className="ml-4 divide-y divide-slate-100">
                                    <InfoRow
                                        label="Ответственный"
                                        sub={responsibleSub(responsibleOf(lead), 'по последнему звонку')}
                                    >
                                        {responsibleOf(lead).person?.name || <span className="text-slate-400">ещё не выдавался</span>}
                                    </InfoRow>
                                    <InfoRow
                                        label="База"
                                        sub={`${batchLine}${lead.upload_count > 1
                                            ? ` · в файлах ${lead.upload_count} ${plural(lead.upload_count, 'раз', 'раза', 'раз')}` : ''}`}
                                        subTitle={batchLine}
                                    >
                                        {monthLabel(lead.period) || '—'}
                                    </InfoRow>
                                    {lead.city && <InfoRow label="Город">{lead.city}</InfoRow>}
                                    {tez && leadDue(lead) && (
                                        <InfoRow label="Срок" sub={lead.owner_operator?.name ? `ждёт оператора ${lead.owner_operator.name}` : ''}>
                                            <span className={leadDue(lead).overdue ? 'text-amber-600' : ''}>{leadDue(lead).text}</span>
                                        </InfoRow>
                                    )}
                                </div>
                            </div>
                        </section>

                        {tez ? (
                            <>
                                {activation
                                    ? <ActivationSection lead={lead} canCheck={canCheck} checking={checking} onCheck={onSignCheck} />
                                    : <TripSection lead={lead} />}
                                {!activation && historyReady && Array.isArray(lead.extra_phones) && (
                                    <ExtraPhonesSection
                                        key={leadId}
                                        phones={lead.extra_phones}
                                        canEdit={canEdit}
                                        busy={busy}
                                        onAdd={onAddPhone}
                                        onRemove={onRemovePhone}
                                    />
                                )}
                            </>
                        ) : historyReady && lead.sign && <SignSection lead={lead} />}
                        {historyReady && Array.isArray(lead.wa_messages) && lead.wa_messages.length > 0 && (
                            <WaSection messages={lead.wa_messages} />
                        )}

                        <NoteSection lead={lead} canEdit={canEdit && historyReady} busy={busy} draft={noteDraft} setDraft={setNoteDraft} onSave={saveNote} />
                    </aside>

                    <section
                        aria-label="История"
                        className="thin-scroll mx-4 overflow-hidden rounded-2xl bg-white ring-1 ring-slate-200/70 lg:order-1 lg:mx-0 lg:overflow-y-auto lg:overscroll-contain lg:rounded-none lg:ring-0"
                    >
                        <div className="flex items-baseline justify-between gap-3 px-4 pb-2 pt-3.5 lg:px-5 lg:pt-4">
                            <span className="text-[15px] font-semibold text-slate-900">История</span>
                            {historyCount && <span className="text-[12px] tabular-nums text-slate-400">{historyCount}</span>}
                        </div>
                        {historyReady ? (
                            <History lead={lead} recordings={recordings} onRecording={onRecording} tez={tez} />
                        ) : error ? (
                            <div className="px-4 py-8 text-center text-[13px] text-rose-600">
                                {error}
                                <button type="button" onClick={onRetry} className="ml-2 font-medium text-blue-600">Повторить</button>
                            </div>
                        ) : (
                            <div className="space-y-5 px-4 py-4 lg:px-5">
                                {[0, 1, 2].map((i) => (
                                    <div key={i} className="flex gap-3">
                                        <Skeleton className="h-8 w-8 rounded-full" />
                                        <div className="flex-1 space-y-2"><Skeleton className="h-3.5 w-2/5" /><Skeleton className="h-3 w-3/5" /></div>
                                    </div>
                                ))}
                            </div>
                        )}
                    </section>
                </div>
            )}
        </IosModal>
    );
};

/* ─── сам журнал ────────────────────────────────────────────────────────── */

const DialListJournal = ({
    apiBaseUrl, authHeaders, departmentId, batches = [], periods = [], activePeriod = '',
    period = '', onPeriodChange, canEdit = true, showToast, onChanged, preset = null, profile = '', check = null,
}) => {
    // check — проверка обзвона «Обзвона СЗоК» ({check_kind, target_provider}, 06.12.2026): этапы и отбор цели — её
    // словами («Перешли на Sapar» у «провайдера», «Добрали поездки» у поездок).
    // Движок автообзвона — Тез и «Активация водителей» (26.11.2026): свои этапы и сроки; у активации — поездки и ЭДО.
    const tez = isAutodialProfile(profile);
    const activation = normalizeProfile(profile) === PROFILE_ACTIVATION;
    // Тез КЦ (владелец, 12.12.2026): база к месяцу не привязана — журнал всегда по всей базе, без выбора месяца.
    const tezOnly = normalizeProfile(profile) === PROFILE_TEZ;
    const [q, setQ] = useState('');
    const [qDebounced, setQDebounced] = useState('');
    // Отбор из «Аналитики» применяется сразу при открытии — без запроса с пустыми фильтрами.
    const [stage, setStage] = useState(() => preset?.stage || '');
    const [operatorId, setOperatorId] = useState(() => preset?.operatorId || '');
    const [batchId, setBatchId] = useState('');
    const [outcomeId, setOutcomeId] = useState(() => preset?.outcomeId || '');
    // Тип итога: '' — все, uuid — тип, 'none' — «Без типа». Имеет смысл только при outcomeId.
    const [outcomeSubtypeId, setOutcomeSubtypeId] = useState(() => (preset?.outcomeId && preset?.outcomeSubtypeId) || '');
    const [range, setRange] = useState(() => ({ from: preset?.range?.from || '', to: preset?.range?.to || '' }));
    // Вышли на линию в этом месяце ('YYYY-MM-01') — переход из «Аналитики» Тез за месяц: строка успешек месяца.
    const [onlineMonth, setOnlineMonth] = useState(() => preset?.onlineMonth || '');
    // Подписание документов: '' — любые, иначе ключ service.JOURNAL_SIGN_FILTERS.
    const [sign, setSign] = useState(() => preset?.sign || '');
    const appliedPreset = useRef(preset?.nonce || 0);
    const [sort, setSort] = useState('activity');
    const [filtersOpen, setFiltersOpen] = useState(false);

    const [items, setItems] = useState([]);
    const [total, setTotal] = useState(0);
    const [byStage, setByStage] = useState({});
    const [byOutcome, setByOutcome] = useState([]);
    const [meta, setMeta] = useState({});
    const [loading, setLoading] = useState(true);
    const [loadingMore, setLoadingMore] = useState(false);
    const [error, setError] = useState('');
    const [users, setUsers] = useState([]);

    const [openId, setOpenId] = useState(null);
    const [card, setCard] = useState(null);
    const [cardLoading, setCardLoading] = useState(false);
    const [cardError, setCardError] = useState('');
    const [busy, setBusy] = useState(false);
    // Что сейчас проверяется: '' — ничего, 'all' — всё сразу, 'trips' / 'provider' — у «Активации водителей».
    const [checking, setChecking] = useState('');
    const [recordings, setRecordings] = useState({});
    const requestSeq = useRef(0);
    const summarySeq = useRef(0);
    const cardSeq = useRef(0);
    const openIdRef = useRef(null);
    const itemsCount = useRef(0);
    itemsCount.current = items.length;

    const toast = useCallback((msg, kind = 'success') => {
        if (typeof showToast === 'function') showToast(msg, kind);
    }, [showToast]);

    useEffect(() => {
        const t = setTimeout(() => setQDebounced(q.trim()), 300);
        return () => clearTimeout(t);
    }, [q]);

    /* Переход из «Аналитики»: журнал открывается ровно с тем отбором, по которому
       нажали (этап, документы или оператор), остальные фильтры снимаются — иначе
       число в журнале не совпало бы с числом, на которое нажали. */
    useEffect(() => {
        if (!preset?.nonce || preset.nonce === appliedPreset.current) return;
        appliedPreset.current = preset.nonce;
        setQ(''); setQDebounced(''); setBatchId('');
        // «Аналитика» Тез за месяц: итоги и операторы — с «Датой звонка» месяца, успешки — «вышли в месяце».
        setRange({ from: preset.range?.from || '', to: preset.range?.to || '' });
        setOnlineMonth(preset.onlineMonth || '');
        // Итог (и его тип) — из «Аналитики» Тез: нажатие на строку итога.
        setOutcomeId(preset.outcomeId || '');
        setOutcomeSubtypeId((preset.outcomeId && preset.outcomeSubtypeId) || '');
        setStage(preset.stage || '');
        setSign(preset.sign || '');
        setOperatorId(preset.operatorId || '');
        setFiltersOpen(false);
    }, [preset?.nonce]); // eslint-disable-line react-hooks/exhaustive-deps

    useEffect(() => {
        let cancelled = false;
        (async () => {
            try {
                const resp = await fetch(`${apiBaseUrl}/api/dial_list/departments/${departmentId}/users`, { credentials: 'include', headers: authHeaders() });
                const data = await resp.json().catch(() => ({}));
                if (!resp.ok) throw new Error(data?.error || `HTTP ${resp.status}`);
                // former — кто обзванивал базу, но в нынешнем составе раздела его нет
                // (сняли с линии, уволили): отбор по ним обязан работать так же.
                if (!cancelled) setUsers(operatorsForFilter(data));
            } catch {
                if (!cancelled) setUsers([]);
            }
        })();
        return () => { cancelled = true; };
    }, [apiBaseUrl, authHeaders, departmentId]);

    // Месяц: '' — обзваниваемый (сервер знает какой), 'all' — все, иначе ISO первого дня.
    const shownPeriod = period || activePeriod || '';

    const buildQuery = useCallback((offset, limit) => {
        const qs = new URLSearchParams({ limit: String(limit), offset: String(offset), sort });
        if (qDebounced) qs.set('q', qDebounced);
        if (stage) qs.set('stage', stage);
        if (operatorId) qs.set('operator_id', operatorId);
        if (batchId) qs.set('batch_id', batchId);
        if (outcomeId) qs.set('outcome_id', outcomeId);
        if (outcomeId && outcomeSubtypeId) qs.set('outcome_subtype_id', outcomeSubtypeId);
        if (period) qs.set('period', period);
        if (range.from) qs.set('date_from', range.from);
        if (range.to) qs.set('date_to', range.to);
        if (sign) qs.set('sign', sign);
        if (onlineMonth) qs.set('online_month', onlineMonth.slice(0, 7));
        return qs;
    }, [qDebounced, stage, operatorId, batchId, outcomeId, outcomeSubtypeId, period, range.from, range.to, sort, sign,
        onlineMonth]);

    const applySummary = (data) => {
        setTotal(Number(data.total) || 0);
        setByStage(data.by_stage || {});
        setByOutcome(Array.isArray(data.by_outcome) ? data.by_outcome : []);
        setMeta({ period: data.period, period_label: data.period_label, active_period: data.active_period });
    };

    /* keepSize — перечитать столько строк, сколько уже показано: после действия в
       карточке список не должен схлопываться обратно до первой страницы. Сервер
       отдаёт за раз не больше MAX_PAGE строк; если показано больше, перечитываем
       только числа (total и сводку), а саму строку уже поправили на месте. */
    const load = useCallback(async (offset = 0, { keepSize = false } = {}) => {
        if (keepSize && itemsCount.current > MAX_PAGE) {
            const seq = ++summarySeq.current;
            try {
                const resp = await fetch(`${apiBaseUrl}/api/dial_list/departments/${departmentId}/leads?${buildQuery(0, 1).toString()}`, { credentials: 'include', headers: authHeaders() });
                if (resp.ok && seq === summarySeq.current) applySummary(await resp.json());
            } catch { /* числа догонят на следующей загрузке */ }
            return;
        }
        const seq = ++requestSeq.current;
        const limit = keepSize ? Math.max(PAGE, itemsCount.current) : PAGE;
        if (offset === 0) setLoading(true); else setLoadingMore(true);
        setError('');
        try {
            const resp = await fetch(`${apiBaseUrl}/api/dial_list/departments/${departmentId}/leads?${buildQuery(offset, limit).toString()}`, { credentials: 'include', headers: authHeaders() });
            if (!resp.ok) throw new Error(await readError(resp));
            const data = await resp.json();
            if (seq !== requestSeq.current) return;
            const list = Array.isArray(data.items) ? data.items : [];
            // При «Сначала новые» водитель, по которому только что позвонили, между
            // страницами переезжает вверх, при «Сначала старые» — вниз, и пришёл бы
            // второй раз — с тем же key.
            setItems((cur) => {
                if (offset === 0) return list;
                const seen = new Set(cur.map((it) => it.id));
                return [...cur, ...list.filter((it) => !seen.has(it.id))];
            });
            applySummary(data);
        } catch (e) {
            if (seq !== requestSeq.current) return;
            setError(e.message || 'Не удалось загрузить журнал');
        } finally {
            if (seq === requestSeq.current) { setLoading(false); setLoadingMore(false); }
        }
    }, [apiBaseUrl, authHeaders, departmentId, buildQuery]);

    useEffect(() => { load(0); }, [load]);

    const loadCard = useCallback(async (leadId) => {
        const seq = ++cardSeq.current;
        setCardLoading(true);
        setCardError('');
        try {
            const resp = await fetch(`${apiBaseUrl}/api/dial_list/leads/${leadId}`, { credentials: 'include', headers: authHeaders() });
            if (!resp.ok) throw new Error(await readError(resp));
            const data = await resp.json();
            if (seq === cardSeq.current && data.lead) setCard(data.lead);
        } catch (e) {
            if (seq === cardSeq.current) setCardError(e.message || 'Не удалось открыть карточку');
        } finally {
            if (seq === cardSeq.current) setCardLoading(false);
        }
    }, [apiBaseUrl, authHeaders]);

    // Строку списка показываем сразу, историю догружаем: окно открывается без пустой паузы.
    const openLead = (lead) => {
        openIdRef.current = lead.id;
        setOpenId(lead.id);
        setCard({ ...lead, attempts: undefined, events: undefined });
        setRecordings({});
        loadCard(lead.id);
    };

    /* Карточку при закрытии не обнуляем: на телефоне экран ещё уезжает вправо, и
       на нём должна остаться та же карточка, а не скелетон «Загрузка…». Следующее
       открытие всё равно ставит свою. */
    const closeCard = useCallback(() => {
        cardSeq.current += 1;
        openIdRef.current = null;
        setOpenId(null);
        setCardLoading(false);
        setCardError('');
    }, []);

    const act = async (path, method, body, okMessage) => {
        const leadId = openId;
        if (!leadId) return false;
        setBusy(true);
        try {
            const resp = await fetch(`${apiBaseUrl}/api/dial_list/leads/${leadId}/${path}`, {
                method, credentials: 'include',
                headers: authHeaders({ 'Content-Type': 'application/json' }),
                body: JSON.stringify(body || {}),
            });
            if (!resp.ok) throw new Error(await readError(resp));
            const data = await resp.json();
            if (data.lead) {
                // Пока шёл запрос, карточку могли закрыть и открыть другую: ответ по
                // прежнему водителю в неё не кладём, иначе кнопки действовали бы на
                // одного, а на экране был бы другой.
                if (openIdRef.current === leadId) setCard(data.lead);
                setItems((cur) => cur.map((it) => (it.id === data.lead.id ? { ...it, ...data.lead, attempts: undefined, events: undefined } : it)));
                load(0, { keepSize: true });
                onChanged?.();
            }
            if (okMessage) toast(okMessage, 'success');
            return true;
        } catch (e) {
            toast(e.message || 'Не получилось', 'error');
            return false;
        } finally {
            setBusy(false);
        }
    };

    /* Другие номера водителя (#469, п. 5): ответ — номера водителя целиком, их и кладём в открытую карточку. */
    const phoneAct = async (method, path, body, okMessage) => {
        const leadId = openId;
        if (!leadId) return false;
        setBusy(true);
        try {
            const resp = await fetch(`${apiBaseUrl}/api/dial_list/leads/${leadId}/${path}`, {
                method, credentials: 'include',
                headers: authHeaders({ 'Content-Type': 'application/json' }),
                ...(body ? { body: JSON.stringify(body) } : {}),
            });
            if (!resp.ok) throw new Error(await readError(resp));
            const data = await resp.json();
            if (openIdRef.current === leadId && Array.isArray(data.phones)) {
                setCard((cur) => (cur && cur.id === leadId ? { ...cur, extra_phones: data.phones } : cur));
            }
            toast(okMessage, 'success');
            return true;
        } catch (e) {
            toast(e.message || 'Не получилось', 'error');
            return false;
        } finally {
            setBusy(false);
        }
    };

    /* «Проверить сейчас»: ответ — обновлённая карточка; тост называет итог. what — у «Активации водителей»:
       'trips' — поездки, 'provider' — провайдер ЭДО, '' — оба; checking — что сейчас проверяется. */
    const checkSign = async (what = '') => {
        const leadId = openId;
        if (!leadId || checking) return;
        // Этап до проверки — чтобы после неё заметить любую его смену.
        const prevStage = card?.stage;
        setChecking(activation && what ? what : 'all');
        try {
            const qs = activation && what ? `?what=${encodeURIComponent(what)}` : '';
            const resp = await fetch(`${apiBaseUrl}/api/dial_list/leads/${leadId}/sign_check${qs}`, {
                method: 'POST', credentials: 'include',
                headers: authHeaders({ 'Content-Type': 'application/json' }), body: '{}',
            });
            if (!resp.ok) throw new Error(await readError(resp));
            const data = await resp.json();
            if (data.lead) {
                if (openIdRef.current === leadId) setCard(data.lead);
                setItems((cur) => cur.map((it) => (it.id === data.lead.id ? { ...it, ...data.lead, attempts: undefined, events: undefined } : it)));
                // Этап сменился — числа этапов и «доступно сейчас» у раздела уже не
                // те: перечитываем их вместе со списком. Это уход из обзвона: с
                // 19.11.2026 и «на проверке у Яндекса» — сразу «Подписали», а подпись
                // и успешка назад не отзываются. «Подписали» — всегда, как раньше.
                if (data.lead.stage !== prevStage || data.lead.stage === 'signed') {
                    load(0, { keepSize: true }); onChanged?.();
                }
                const label = data.lead.sign?.label || '';
                if (activation) {
                    const block = data.lead.activation;
                    toast(data.lead.stage === 'signed'
                        ? `Добрал поездки — ${lower(activationSuccessText(data.lead.sign))}`
                        : [tripsLabel(block), providerLabel(block)].filter(Boolean).join(' · '), 'success');
                } else if (tez) {
                    toast(data.lead.stage === 'signed'
                        ? `Вышел на линию — ${lower(tezSuccessText(data.lead.sign))}`
                        : `TEZ APP: ${lower(tripLabel(data.lead.trip) || 'заказов не было')}`, 'success');
                } else {
                    toast(data.lead.stage === 'signed' ? `Подписал документы — ${lower(successText(data.lead.sign))}` : `Sapar: ${lower(label)}`, 'success');
                }
            }
        } catch (e) {
            toast(e.message || 'Не удалось проверить', 'error');
        } finally {
            setChecking('');
        }
    };

    const fetchRecording = async (attemptId) => {
        setRecordings((cur) => ({ ...cur, [attemptId]: { loading: true } }));
        try {
            const resp = await fetch(`${apiBaseUrl}/api/dial_list/attempts/${attemptId}/recording`, { credentials: 'include', headers: authHeaders() });
            if (!resp.ok) throw new Error(await readError(resp));
            const data = await resp.json();
            setRecordings((cur) => ({ ...cur, [attemptId]: { url: data.url } }));
        } catch (e) {
            setRecordings((cur) => ({ ...cur, [attemptId]: { error: e.message || 'Запись недоступна' } }));
        }
    };

    const operatorOptions = useMemo(() => [
        { value: '', label: 'Все операторы' },
        ...users.map((u) => ({
            value: String(u.id), label: u.name || u.login || `#${u.id}`, ...(u.former ? { muted: true } : {}),
        })),
    ], [users]);

    const batchOptions = useMemo(() => [
        { value: '', label: 'Все файлы' },
        ...batches.map((b) => ({ value: String(b.id), label: `${b.file_name || 'файл'} · ${fmtDate(b.created_at)}` })),
    ], [batches]);

    const periodOptions = useMemo(
        () => buildPeriodOptions(periods, { includeAll: true, activePeriod, grouped: true }),
        [periods, activePeriod],
    );

    /* Отобранное в панели — чипами под полосой. Этап и итог сюда не входят: у них
       свои полосы, и выбранное там и так видно. */
    const chips = [
        operatorId && {
            key: 'operator', name: 'Оператор',
            label: operatorOptions.find((o) => o.value === operatorId)?.label || `#${operatorId}`,
            clear: () => setOperatorId(''),
        },
        batchId && {
            key: 'batch', name: 'Файл',
            label: batchOptions.find((o) => o.value === batchId)?.label || 'файл',
            clear: () => setBatchId(''),
        },
        (range.from || range.to) && {
            key: 'range', name: 'Звонили', label: rangeLabel(range.from, range.to),
            clear: () => setRange({ from: '', to: '' }),
        },
        onlineMonth && {
            key: 'online', name: 'Вышли на линию', label: monthLabel(onlineMonth),
            clear: () => setOnlineMonth(''),
        },
        sign && {
            // У Тез отбор приходит только из «Аналитики» (успешки): документов там нет.
            key: 'sign', name: activation ? activationGoalFilterName(check) : tez ? 'Вышли на линию' : 'Документы',
            label: (tez ? TEZ_SIGN_CHIP[sign] : SIGN_FILTER_OPTIONS.find((o) => o.value === sign)?.label) || sign,
            clear: () => setSign(''),
        },
    ].filter(Boolean);

    const hasFilters = Boolean(qDebounced || stage || outcomeId || outcomeSubtypeId || chips.length);
    const resetFilters = () => {
        setQ(''); setStage(''); setOperatorId(''); setBatchId(''); setOutcomeId(''); setOutcomeSubtypeId(''); setRange({ from: '', to: '' });
        setSign(''); setOnlineMonth('');
    };
    /* Тип принадлежит итогу: сменили итог — тип сбрасываем здесь же, в
       обработчике, а не эффектом (эффект дал бы лишний запрос со старым типом). */
    const changeOutcome = (id) => {
        setOutcomeId(id);
        setOutcomeSubtypeId('');
    };
    const viewingOtherMonth = !tezOnly && shownPeriod && shownPeriod !== 'all' && activePeriod && shownPeriod !== activePeriod;

    return (
        <section className="space-y-3">
            {/* Полоса: поиск · месяц · фильтры · обновить */}
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                <div className="relative sm:flex-1">
                    <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                    <input
                        type="search"
                        value={q}
                        onChange={(e) => setQ(e.target.value)}
                        placeholder={tez ? 'ФИО или последние цифры номера' : 'ФИО, последние цифры номера или ИИН'}
                        className={`${iosInput} pl-9`}
                        aria-label="Поиск по журналу"
                    />
                </div>
                <div className="flex items-center gap-2">
                    {!tezOnly && (
                        <CustomSelect
                            value={shownPeriod}
                            onChange={(v) => onPeriodChange?.(v)}
                            options={periodOptions}
                            variant="ios"
                            className="min-w-0 flex-1 sm:w-64 sm:flex-none"
                            ariaLabel="Месяц базы"
                        />
                    )}
                    <button
                        type="button"
                        onClick={() => setFiltersOpen((v) => !v)}
                        aria-expanded={filtersOpen}
                        className={`${chips.length ? iosBtnPrimary : iosBtnSecondary} shrink-0`}
                    >
                        <SlidersHorizontal size={15} />
                        Фильтры{chips.length ? <span className="tabular-nums">· {chips.length}</span> : null}
                    </button>
                    <button
                        type="button"
                        onClick={() => load(0, { keepSize: items.length <= MAX_PAGE })}
                        disabled={loading}
                        className={`${iosBtnGhost} shrink-0`}
                        aria-label="Обновить"
                        title="Обновить"
                    >
                        <RefreshCw size={15} className={loading ? 'animate-spin' : ''} />
                    </button>
                </div>
            </div>

            {chips.length > 0 && (
                <div className="flex flex-wrap items-center gap-1.5">
                    {chips.map((chip) => (
                        <button
                            key={chip.key}
                            type="button"
                            onClick={chip.clear}
                            title={`Убрать: ${chip.label}`}
                            className="group inline-flex max-w-full items-center gap-1.5 rounded-full bg-white px-2.5 py-1 text-[12.5px] text-slate-700 ring-1 ring-slate-200/80 transition hover:ring-slate-300 active:scale-[0.98]"
                        >
                            <span className="text-slate-400">{chip.name}</span>
                            <span className="truncate font-medium">{chip.label}</span>
                            <X size={12} className="shrink-0 text-slate-400 group-hover:text-slate-600" />
                        </button>
                    ))}
                    <button
                        type="button"
                        onClick={() => { setOperatorId(''); setBatchId(''); setRange({ from: '', to: '' }); setSign(''); setOnlineMonth(''); }}
                        className="px-1.5 text-[12.5px] text-slate-500 underline decoration-slate-300 underline-offset-2 transition hover:text-slate-700"
                    >
                        сбросить всё
                    </button>
                </div>
            )}

            {filtersOpen && (
                /* Подпись каждого поля — блок одной высоты (FIELD_HEAD). Строчная
                   подпись внутри <label> занимала строку высотой со шрифт самого
                   label (~24 px), а подпись-блок — свою (18 px), и поле дат
                   стояло на 6 px выше соседей. */
                <div className={`${iosCard} grid gap-3 p-3.5 sm:grid-cols-2 ${tez ? 'lg:grid-cols-3' : 'lg:grid-cols-4'}`}>
                    <label className="block space-y-1.5">
                        <span className={FIELD_HEAD}>Оператор</span>
                        <CustomSelect value={operatorId} onChange={setOperatorId} options={operatorOptions} variant="ios" searchable={users.length > 8} ariaLabel="Оператор" />
                    </label>
                    <label className="block space-y-1.5">
                        <span className={FIELD_HEAD}>Файл загрузки</span>
                        <CustomSelect value={batchId} onChange={setBatchId} options={batchOptions} variant="ios" ariaLabel="Файл загрузки" />
                    </label>
                    {/* У Тез документов нет: цель — выход на линию, он — этап. */}
                    {!tez && (
                        <label className="block space-y-1.5">
                            <span className={FIELD_HEAD}>Документы</span>
                            <CustomSelect value={sign} onChange={setSign} options={SIGN_FILTER_OPTIONS} variant="ios" ariaLabel="Подписание документов" />
                        </label>
                    )}
                    {/* div, а не label: календарь раскрывается внутри, и label
                        отдавал бы щелчок по пустому месту календаря кнопке-чипу —
                        календарь закрывался бы на полуслове. */}
                    <div className="space-y-1.5">
                        <span className={FIELD_HEAD}>Дата звонка</span>
                        <IosDateRangePicker
                            from={range.from}
                            to={range.to}
                            max={isoDate(new Date())}
                            presets={DATE_PRESETS}
                            triggerClassName={DATE_TRIGGER}
                            onChange={(next) => setRange({ from: next?.from || '', to: next?.to || '' })}
                        />
                    </div>
                </div>
            )}

            <StageStrip value={stage} onChange={setStage} counts={byStage} stages={activation ? activationStages(check) : tez ? TEZ_STAGES : STAGES} />
            <OutcomeStrip
                outcomes={byOutcome}
                value={outcomeId}
                onChange={changeOutcome}
                subtypeValue={outcomeSubtypeId}
                onSubtypeChange={setOutcomeSubtypeId}
            />

            {viewingOtherMonth && (
                <div className="rounded-xl bg-amber-50 px-3.5 py-2.5 text-[12.5px] text-amber-800 ring-1 ring-amber-100">
                    {monthLabel(shownPeriod)} сейчас не обзванивается: операторы получают порции из базы за {monthLabel(activePeriod)}.
                </div>
            )}

            <div className="space-y-1.5 pt-1">
                <div className="flex items-center justify-between gap-3">
                    <div className="flex items-center gap-2 px-1 text-[13px] text-slate-500">
                        <span>
                            <span className="font-semibold tabular-nums text-slate-900">{total}</span>{' '}
                            {plural(total, 'водитель', 'водителя', 'водителей')}
                        </span>
                        {loading && items.length > 0 && <Loader2 size={13} className="animate-spin text-slate-400" />}
                    </div>
                    <CustomSelect value={sort} onChange={setSort} options={SORT_OPTIONS} variant="ios" className="w-44" ariaLabel="Сортировка" />
                </div>

                <div className={`${iosCard} overflow-hidden`}>
                    <div className={`hidden border-b border-slate-100 bg-slate-50/70 px-4 py-2 text-[11px] font-semibold uppercase tracking-wider text-slate-400 ${GRID}`}>
                        <div className="pl-12">Водитель</div>
                        <div>Этап</div>
                        <div>Итог оператора</div>
                        <div>Оператор</div>
                        <div />
                    </div>
                    {error ? (
                        <div className="px-4 py-6 text-center text-[13px] text-rose-600">
                            {error}
                            <button type="button" onClick={() => load(0)} className="ml-2 font-medium text-blue-600">Повторить</button>
                        </div>
                    ) : loading && items.length === 0 ? (
                        <div className="divide-y divide-slate-100">
                            {[0, 1, 2, 3, 4].map((i) => (
                                <div key={i} className="flex items-center gap-3 px-4 py-3.5">
                                    <Skeleton className="h-9 w-9 rounded-full" />
                                    <div className="flex-1 space-y-2"><Skeleton className="h-3.5 w-1/3" /><Skeleton className="h-3 w-1/2" /></div>
                                </div>
                            ))}
                        </div>
                    ) : items.length === 0 ? (
                        <div className="px-4 py-12 text-center">
                            <div className="mx-auto grid h-12 w-12 place-items-center rounded-2xl bg-slate-100 text-slate-400">
                                <Search size={18} />
                            </div>
                            <div className="mt-3 text-[14px] font-semibold text-slate-800">
                                {hasFilters ? 'Никого не нашли' : `В базе за ${meta.period_label || monthLabel(shownPeriod) || 'этот месяц'} пока никого`}
                            </div>
                            <div className="mt-1 text-[12.5px] text-slate-500">
                                {hasFilters ? 'Под выбранные условия никто не подходит.' : 'Загрузите список водителей во вкладке «База водителей» — они появятся здесь.'}
                            </div>
                            {hasFilters && (
                                <button type="button" onClick={resetFilters} className={`${iosBtnSecondary} mt-4`}>Сбросить фильтры</button>
                            )}
                        </div>
                    ) : (
                        <>
                            <div className={`divide-y divide-slate-100 transition-opacity ${loading ? 'opacity-60' : ''}`}>
                                {items.map((lead) => (
                                    <LeadRow key={lead.id} lead={lead} onOpen={openLead} showMonth={shownPeriod === 'all'} tez={tez} activation={activation} />
                                ))}
                            </div>
                            {items.length < total && (
                                <div className="flex items-center justify-between gap-3 border-t border-slate-100 px-4 py-2.5">
                                    <span className="text-[12px] tabular-nums text-slate-500">Показано {items.length} из {total}</span>
                                    <button type="button" onClick={() => load(items.length)} disabled={loadingMore || loading} className={iosBtnSecondary}>
                                        {loadingMore && <Loader2 size={13} className="animate-spin" />}
                                        Показать ещё
                                    </button>
                                </div>
                            )}
                        </>
                    )}
                </div>
            </div>

            <LeadSheet
                open={Boolean(openId)}
                lead={card}
                loading={cardLoading}
                error={cardError}
                canEdit={canEdit}
                busy={busy}
                recordings={recordings}
                onClose={closeCard}
                onRetry={() => openId && loadCard(openId)}
                onRequeue={(note) => act('requeue', 'POST', { note }, card?.stage === 'excluded' ? 'Водитель возвращён в обзвон' : 'Водитель возвращён в список')}
                onExclude={(note) => act('exclude', 'POST', { note }, 'Водитель исключён из обзвона')}
                onSaveNote={(note) => act('note', 'PUT', { note }, note.trim() ? 'Заметка сохранена' : 'Заметка удалена')}
                onRecording={fetchRecording}
                onSignCheck={checkSign}
                checking={checking}
                tez={tez}
                activation={activation}
                onAddPhone={(phone) => phoneAct('POST', 'phones', { phone }, 'Номер добавлен — поездки с него проверим')}
                onRemovePhone={(phoneId) => phoneAct('DELETE', `phones/${phoneId}`, null, 'Номер убран')}
            />
        </section>
    );
};

export default DialListJournal;
