import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
    AlertCircle, ArrowLeftRight, CalendarClock, Check, ChevronDown, ChevronLeft, Download, FileSignature, History, Lock,
    LockOpen, Minus, Pencil, Pin, RotateCcw, ShieldCheck, UserMinus, UserPlus, X,
} from 'lucide-react';
import InfoHint from '../common/InfoHint';
import CustomSelect from '../ui/CustomSelect';
import IosDatePicker from '../ui/DatePicker';
import { IosTimePicker } from '../ui/TimePicker';
import { IosSegmented, IosToggle } from '../ui/ios';
import SantaAgreement from './SantaAgreement';
import { SantaCard } from './SantaDecor';
import SantaLog from './SantaLog';
import {
    GIFT_LIMIT_MAX, GIFT_LIMIT_MIN, WISH_MAX_LENGTH, blobErrorText, cleanWish, counterVisible, errorText, exportFileName,
    formatDay, formatMoney, formatWhen, giftCounts, giftLimitProblem, groupDigits, pairChangeNotes, parseMoney, removalNotes,
    wishLength, wishProblem,
} from './santaModel';

/*
 * Настройки игры за шестерёнкой в углу шапки — на месте содержимого раздела,
 * сайдбар и шапка остаются.
 *
 *   супер-админ — какие отделы участвуют (тумблер; владелец 02.12.2026:
 *                 «суперадмин может включить для конкретного отдела этот ивент»),
 *                 сроки и учёт любого отдела в игре, а в учёте — кто кого вытянул,
 *                 пожелания и подписанные условия (владелец 03.12.2026: «суперадмины
 *                 должны видеть у кого кто попался… так как игру нужно контролировать»);
 *   глава       — только свои отделы в игре: сроки, сумма и учёт сотрудников с
 *                 парами — «админ панель своей группы» (владелец 03.12.2026: «у
 *                 них будет админ панель своей группы где они будут выставлять
 *                 сроки и сумму, так же видеть какой участник кому попался»).
 *
 * Сроки — три даты и сумма подарка: до какого дня принимают условия и пожелания
 * (включительно), с какого дня тянут подопечных, день подарков и предел суммы.
 * Сумма вписывается один раз — с первого сохранения она закреплена (владелец
 * 03.12.2026: «после этого его изменить не получится»), поэтому перед первым
 * сохранением её переспрашиваем. Календарь — IosDatePicker портала.
 *
 * Окно шире, чем было (владелец 03.12.2026: «увеличь модальное окно, чтобы место
 * для информации хватало»): у ведущих игру в учёте пять колонок.
 *
 * Руководителю группы, владельцу портала и Руслану колонка «Дарит подарок» до дня
 * жеребьёвки — выбор, кому кто попадётся (владелец 04.12.2026 — в СЗоВ: «выбранные
 * сотрудники типо случайно будут
 * попадаться друг другу… а пустые поля уже реально будут по случайности»):
 * в каждой строке вступившего — список коллег, по умолчанию «Случайно».
 * Сохраняется сразу; сервер не пропустит пару, после которой кому-то не
 * останется имени, и объяснит у строки, кто остался бы без пары.
 *
 * С начала жеребьёвки (владелец 08.12.2026: «даже после жеребьёвки можно было
 * поменять людей») тем, кто ещё не тянул, имя так же задают заранее, а тем, кто
 * уже вытянул, в «Дарит подарок» — список коллег: выбранное имя у другого Санты —
 * они меняются подопечными, свободное — прежний подопечный снова выпадет в
 * жеребьёвке. Перед записью — подтверждение под строкой: кто кому будет дарить.
 *
 * Не успел вступить к сроку — супер-админ открывает вступление после срока
 * (владелец 07.12.2026: «сделай суперадминам такую возможность таким сотрудникам
 * открывать доступ участвовать в игре»): «Открыть» в колонке «Вступил». Кнопку
 * рисует блок late_join ответа — его шлёт только сервер, который это умеет
 * (фронт выкладывается пушем раньше бэкенда).
 *
 * Пожелание участника меняют владелец портала и Руслан (владелец 07.12.2026: «я и
 * Руслан могли поменять пожелание человека»), с 08.12.2026 и руководитель в своей
 * группе: у них пожелание в учёте — кнопка,
 * правка открывается под строкой во всю ширину учёта. Флаг wish_edit шлёт только
 * сервер, который правку умеет. Поменял не сам участник — под пожеланием бледное
 * «изменено», кто и когда — в подсказке; это видят все, кто видит пожелания.
 *
 * «Принёс подарок» и выгрузка (владелец 07.12.2026 — в СЗоВ: «рукводитель сзов могла
 * отмечать в доп колонке галочкой принесли этот человек своему подопечному подарок, и
 * сделать кнопку выгрузки для сзов»):
 * колонка «Принёс подарок» — галочки у руководителя, владельца портала и Руслана
 * («галочку могут ставить, аур, я и руслан»), у остальных супер-админов — отметки
 * без правки; кнопка «Выгрузить в Excel» — все из учёта со всеми его колонками,
 * вступили они или нет («чтобы в выгрузке были все вне зависимости участвует он или нет»).
 * Блок gifts и флаг export шлёт только сервер, который это умеет. Галочка
 * ставится сразу, а сохраняется следом; ответ сервера — только эта строка.
 *
 * Убрать из игры этого года — владелец портала и Руслан (владелец 08.12.2026: «чтобы
 * я и Руслан могли удалять некоторых сотрудников, чтобы в будущем они не участвовали
 * в жеребьёвке»), затем и руководитель группы: у имени — кнопка (проявляется по
 * наведению), подтверждение — под
 * строкой, с тем, что случится с уже вытянутыми парами. Убранные — во вкладке
 * «Убраны» (её видят все, кому открыт учёт), там же «Вернуть». Кнопки рисует флаг
 * exclude, список — removed: их шлёт только сервер, который это умеет.
 *
 * Журнал изменений (08.12.2026: «журнал изменений, что я и Руслан, так же Ару могли
 * всё видеть») — кнопка «Журнал» над отделами, журнал — на их месте (SantaLog).
 * Кнопку рисует флаг log ответа настроек.
 *
 * Всё это — в каждом отделе игры, у руководителя группы, владельца портала и Руслана
 * (владелец 08.12.2026: «все что есть у сзов сделать и у других, доступы будут у
 * руководителей и у нас с русланом»); кто что может, решает сервер (access.can_control).
 *
 * Игра без жеребьёвки (владелец 09.12.2026, СЗоВ: «в таблице должно остаться сотрудник,
 * вступление, пожелание и отметка, что человек принёс подарок»): флаг no_draw учёта —
 * четыре колонки, без пар и заданных пар; «Принёс подарок» — у вступившего. Флаг шлёт
 * только сервер, который так умеет.
 */

function Counts({ department }) {
    // СЗоВ играет составом (руководитель, СВ, их операторы и стажёры — владелец 07.12.2026):
    // число там — не весь отдел. Признак присылает сервер; без него (старый сервер) — как раньше.
    return (
        <span className="tabular-nums">
            {department.people} {department.composition ? 'в составе' : 'в отделе'} · {department.joined} вступили · {department.no_draw ? 'без жеребьёвки' : `${department.drawn} вытянули`}
        </span>
    );
}

function ScheduleLine({ department }) {
    if (!department.enabled) return null;
    const schedule = department.schedule;
    if (!schedule) {
        return <span className="santa-schedule-missing">Сроки не назначены</span>;
    }
    return (
        <span className="tabular-nums">
            письма до {formatDay(schedule.wish_deadline)}{department.no_draw ? '' : ` · жеребьёвка ${formatWhen(schedule.draw_from, schedule.draw_time)}`} · подарки {formatWhen(schedule.gift_day, schedule.gift_time)}
            {' · '}
            {schedule.gift_limit
                ? <>сумма до {formatMoney(schedule.gift_limit)}</>
                : <span className="santa-schedule-missing">сумма не указана</span>}
        </span>
    );
}

const STATUS_NOTE = {
    annual_leave: 'в отпуске',
    sick_leave: 'на больничном',
};

/* Отметка в строке сотрудника: ✓ — да, «—» — нет, «!» — подопечный ушёл,
   надо тянуть заново. Подпись — для читалок и всплывающей подсказки. */
function Mark({ state, yes, no, warn }) {
    if (state === 'warn') {
        return <span className="santa-mark santa-mark-warn" title={warn} aria-label={warn}><AlertCircle size={15} strokeWidth={2.4} /></span>;
    }
    if (state) {
        return <span className="santa-mark santa-mark-yes" title={yes} aria-label={yes}><Check size={15} strokeWidth={2.6} /></span>;
    }
    return <span className="santa-mark santa-mark-no" title={no} aria-label={no}><Minus size={15} strokeWidth={2.4} /></span>;
}

const FILTERS = {
    all: () => true,
    not_joined: (person) => !person.joined,
    not_drawn: (person) => person.joined && person.pair !== 'active',
    no_santa: (person) => person.joined && !person.has_santa,
};

/* Кто кого вытянул и кто Санта — ячейка учёта супер-админа. pinned — пара
   задана заранее (видят только те, кто задаёт пары). */
function PairCell({ person, gone, pinned = false }) {
    if (!person) return <span className="santa-person-none">—</span>;
    return (
        <span className="min-w-0">
            <span className="santa-person-link">
                {pinned && <Pin size={12} strokeWidth={2.4} className="santa-pin" aria-label="Пара задана заранее" />}
                {person.name}
            </span>
            {gone && <span className="santa-person-warn">{gone}</span>}
        </span>
    );
}

/* Заданная главой пара, которая ещё не вытянута: имя бледнее и с булавкой. */
function PlannedCell({ name, note, title }) {
    return (
        <span className="min-w-0">
            <span className="santa-preset-planned" title={title}>
                <Pin size={12} strokeWidth={2.4} className="santa-pin" aria-hidden="true" />
                {name}
            </span>
            {note && <span className="santa-person-warn">{note}</span>}
        </span>
    );
}

// Значение «Случайно» в списке. Пустое значение у CustomSelect совпало бы с
// «ничего не выбрано» — а нужно, чтобы без пары в кнопке стояла бледная
// подсказка «Случайно», как в пустом поле.
const RANDOM = 'random';

/* Кому выпадет имя у сотрудника — выбор руководителя группы до дня жеребьёвки. */
function PresetPicker({ person, people, busy, error, onPick }) {
    const options = useMemo(() => {
        // Имя, заданное в другой строке, второй раз не задать (сервер так же
        // откажет): видно, но погашено.
        const taken = new Set();
        people.forEach((p) => {
            if (p.id === person.id) return;
            if (p.preset) taken.add(p.preset.id);
            if (p.receiver) taken.add(p.receiver.id);
        });
        const list = [{ value: RANDOM, label: 'Случайно' }];
        people.forEach((p) => {
            if (!p.joined || p.id === person.id) return;
            const busyName = taken.has(p.id);
            list.push({ value: String(p.id), label: p.name, disabled: busyName, meta: busyName ? 'занято' : '' });
        });
        return list;
    }, [people, person.id]);
    const off = person.preset && person.preset.state === 'off' ? person.preset.note : '';
    return (
        <span className="santa-preset min-w-0">
            <CustomSelect variant="ios" value={person.preset ? String(person.preset.id) : null}
                          onChange={(value) => onPick(person, value === RANDOM ? null : Number(value))}
                          options={options} placeholder="Случайно" searchable={options.length > 8}
                          searchPlaceholder="Найти коллегу" disabled={busy}
                          ariaLabel={`${person.name}: кому дарит подарок`} />
            {off && <span className="santa-person-warn">{off}</span>}
            {error && <span className="santa-field-error" role="alert">{error}</span>}
        </span>
    );
}

/* Кому дарит тот, кто уже вытянул имя, — список коллег с начала жеребьёвки. Выбор
   не пишется сразу: под строкой открывается подтверждение (PairChangeRow). Имя,
   заданное заранее тому, кто ещё не тянул, занято — сервер так же откажет. */
function PairPicker({ person, people, busy, onPick }) {
    const options = useMemo(() => {
        const reserved = new Set();
        people.forEach((p) => {
            if (p.id !== person.id && !p.receiver && p.preset && p.preset.state === 'works') reserved.add(p.preset.id);
        });
        return people
            .filter((p) => p.joined && p.id !== person.id)
            .map((p) => ({
                value: String(p.id), label: p.name, disabled: reserved.has(p.id), meta: reserved.has(p.id) ? 'задано' : '',
            }));
    }, [people, person.id]);
    return (
        <span className="santa-preset min-w-0">
            <CustomSelect variant="ios" value={String(person.receiver.id)}
                          onChange={(value) => onPick(person, Number(value))}
                          options={options} searchable={options.length > 8}
                          searchPlaceholder="Найти коллегу" disabled={busy}
                          ariaLabel={`${person.name}: поменять подопечного`} />
        </span>
    );
}

/* «Дарит подарок» у того, кто задаёт пары: до жеребьёвки у вступившего — выбор
   заранее; с её начала у вытянувшего — смена подопечного (mode draw), у ещё не
   тянувшего — выбор заранее; вытянутое без права менять — как у всех (с булавкой,
   если выпало заданное). */
function GiverCell({ person, people, mode, busy, error, onPick, onChange }) {
    const preset = person.preset;
    if (person.receiver) {
        if (mode === 'draw' && person.receiver.in_game && onChange) {
            return <PairPicker person={person} people={people} busy={busy} onPick={onChange} />;
        }
        return (
            <PairCell person={person.receiver} pinned={preset?.id === person.receiver.id}
                      gone={!person.receiver.in_game ? 'ушёл(ла) из игры — тянет заново' : ''} />
        );
    }
    if (!person.joined) return <span className="santa-person-none" title="Не вступил(а) в игру">—</span>;
    if (mode === 'open' || mode === 'draw') {
        return <PresetPicker person={person} people={people} busy={busy} error={error} onPick={onPick} />;
    }
    if (preset) {
        return (
            <PlannedCell name={preset.name} note={preset.state === 'off' ? preset.note : ''}
                         title="Задано заранее — выпадет, когда сотрудник вытянет конверт" />
        );
    }
    return <span className="santa-person-none">—</span>;
}

/* «Вступил» у не вступившего: открыто ли ему вступление после срока. Супер-админ
   открывает («Открыть») и закрывает (крестик), пока человек не вступил; глава
   группы видит отметку «Открыто». */
function LateJoinCell({ person, late, busy, error, onToggle }) {
    const manage = Boolean(late);
    let body;
    if (person.late_join) {
        body = (
            <span className="santa-late" title="Вступление открыто после срока: ждём подпись и пожелание">
                <LockOpen size={13} strokeWidth={2.3} aria-hidden="true" />
                Открыто
                {manage && (
                    <button type="button" className="santa-late-close" onClick={() => onToggle(person, false)}
                            disabled={busy} aria-label={`${person.name}: закрыть вступление`} title="Закрыть вступление">
                        <X size={12} strokeWidth={2.6} aria-hidden="true" />
                    </button>
                )}
            </span>
        );
    } else if (manage && late.can_open) {
        body = (
            <button type="button" className="santa-late-open" onClick={() => onToggle(person, true)} disabled={busy}
                    title="Открыть вступление после срока" aria-label={`${person.name}: открыть вступление после срока`}>
                <UserPlus size={13} strokeWidth={2.3} aria-hidden="true" />
                {busy ? 'Открываем…' : 'Открыть'}
            </button>
        );
    } else {
        body = <Mark state={false} no="Ещё не вступил в игру" />;
    }
    return (
        <span className="santa-late-cell min-w-0">
            <span>{body}</span>
            {error && <span className="santa-field-error" role="alert">{error}</span>}
        </span>
    );
}

const LATE_HINT = 'Не успел вступить к сроку — «Открыть»: сотрудник сможет подписать условия и написать пожелание. Если жеребьёвка уже идёт, он встанет в неё, пока кто-то из коллег ещё не вытянул имя.';

const PRESET_HINT = {
    draw: 'Жеребьёвка идёт. Тому, кто уже вытянул, можно поменять подопечного: выберите коллегу — если его имя у другого Санты, они поменяются подопечными. Тому, кто ещё не тянул, можно задать имя заранее — оно выпадет, когда сотрудник потянет конверт. Участникам пары по-прежнему не показываются: каждый видит только своего подопечного.',
    open: 'Выберите, чьё имя вытянет сотрудник: в его конверте окажется этот коллега — для него это обычная жеребьёвка. «Случайно» — имя выпадет случайно из тех, кого вы никому не задали: парню — девушка, девушке — парень, пока так складывается, и без «1 дарит 2, а 2 — 1». Менять можно до дня жеребьёвки. Участники заданных пар не видят.',
    not_yet: 'Когда назначены сроки и сумма подарка, здесь можно выбрать, кому кто попадётся, — до дня жеребьёвки.',
    closed: 'Жеребьёвка началась — заданные пары больше не меняются. Булавка — пара задана заранее.',
};

const WISH_HINT = 'Нажмите на пожелание, чтобы поменять его — например, если участник попросил. Новое пожелание сразу увидит его Санта. У поменянного — пометка «изменено».';

/* «Изменил(а) Владелец Портала — 7 декабря, 14:30»: время сервера — Алматы, без пояса. */
function byWhen(verb, entry, nobody) {
    const at = String(entry?.at || '');
    const day = formatDay(at.slice(0, 10));
    const time = /T(\d{2}:\d{2})/.exec(at)?.[1] || '';
    const when = [day, time].filter(Boolean).join(', ');
    return `${verb} ${entry?.by_name || nobody}${when ? ` — ${when}` : ''}`;
}

const editedTitle = (edited) => byWhen('Изменил(а)', edited, 'ведущий игры');

/* Пожелание в учёте. Руководителю группы, владельцу портала и Руслану — кнопка правки (карандаш
   проявляется при наведении); поменял не сам участник — бледное «изменено». */
function WishCell({ person, editable, editing, onEdit }) {
    const edited = person.wish_edited;
    return (
        <span className="santa-wish-cell">
            {editable ? (
                <button type="button" className={`santa-wish-btn ${editing ? 'is-editing' : ''}`} onClick={() => onEdit(person)}
                        title={person.wish} aria-expanded={editing} aria-label={`${person.name}: поменять пожелание`}>
                    <span className="santa-person-wish">{person.wish}</span>
                    <Pencil size={12} strokeWidth={2.4} className="santa-wish-pencil" aria-hidden="true" />
                </button>
            ) : (
                <span className="santa-person-wish" title={person.wish || ''}>{person.wish || '—'}</span>
            )}
            {edited && <span className="santa-wish-edited" title={editedTitle(edited)}>изменено</span>}
        </span>
    );
}

/* Правка пожелания — под строкой сотрудника во всю ширину учёта. Те же правила,
   что у самого участника: не пусто и не длиннее предела. ⌘/Ctrl+Enter —
   сохранить, Esc — отмена. */
function WishEditRow({ person, busy, error, onSave, onCancel }) {
    const [text, setText] = useState(person.wish || '');
    const formRef = useRef(null);
    const areaRef = useRef(null);
    useEffect(() => {
        const area = areaRef.current;
        if (!area) return;
        area.focus({ preventScroll: true });
        area.setSelectionRange(area.value.length, area.value.length);
        // На телефоне учёт прокручен вбок к пожеланию, а правка — во всю видимую ширину
        // от левого края строки: возвращаем учёт к началу, иначе поле уехало бы влево.
        const box = formRef.current?.closest('.santa-people');
        if (box && box.scrollLeft) box.scrollLeft = 0;
        // Строка внизу прокручиваемого учёта: правка не должна открыться за краем списка.
        formRef.current?.scrollIntoView?.({ block: 'nearest' });
    }, []);
    const problem = wishProblem(text);
    const unchanged = cleanWish(text) === cleanWish(person.wish || '');
    const submit = (event) => {
        event.preventDefault();
        if (!problem && !unchanged && !busy) onSave(person, text);
    };
    return (
        <form ref={formRef} className="santa-wish-edit" onSubmit={submit}>
            <textarea ref={areaRef} value={text} rows={3} onChange={(e) => setText(e.target.value)}
                      className="santa-input santa-wish-edit-input" aria-label={`Пожелание: ${person.name}`}
                      onKeyDown={(e) => {
                          if (e.key === 'Escape') {
                              e.preventDefault();
                              e.stopPropagation();
                              if (!busy) onCancel();
                          } else if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
                              submit(e);
                          }
                      }} />
            <div className="santa-wish-edit-foot">
                <span className="min-w-0">
                    {error ? (
                        <span className="santa-field-error" role="alert">{error}</span>
                    ) : (
                        <span className={`text-[12px] tabular-nums ${problem === 'too_long' ? 'text-red-600' : 'santa-muted'}`}
                              aria-live="polite">
                            {counterVisible(text) ? `${wishLength(text)} / ${WISH_MAX_LENGTH}` : ''}
                        </span>
                    )}
                </span>
                <span className="flex items-center gap-2">
                    <button type="button" className="santa-btn-secondary santa-btn-sm" onClick={onCancel} disabled={busy}>Отмена</button>
                    <button type="submit" className="santa-btn santa-btn-sm" disabled={Boolean(problem) || unchanged || busy}>
                        {busy ? 'Сохраняем…' : 'Сохранить'}
                    </button>
                </span>
            </div>
        </form>
    );
}

const GIFT_HINT = {
    mark: 'Поставьте галочку, когда сотрудник принёс подарок тому, кого вытянул. Отметки видят руководитель группы и супер-админы, участникам они не показываются.',
    view: 'Отмечают руководитель группы, владелец портала и Руслан: принёс ли сотрудник подарок тому, кого вытянул.',
    // Без жеребьёвки (09.12.2026) пар нет — отметка о самом человеке.
    markNoDraw: 'Поставьте галочку, когда сотрудник принёс подарок. Отметки видят руководитель группы и супер-админы, участникам они не показываются.',
    viewNoDraw: 'Отмечают руководитель группы, владелец портала и Руслан: принёс ли сотрудник подарок.',
};

const giftTitle = (gift) => byWhen('Отметил(а)', gift, 'ведущий игры');

/* «Принёс подарок»: у руководителя группы, владельца портала и Руслана —
   галочка, у остальных супер-админов — отметка без правки. Пока человек не
   вытянул имя, отмечать нечего; в игре без жеребьёвки (09.12.2026) — пока не вступил. */
function GiftCell({ person, canMark, onToggle, noDraw = false }) {
    if (noDraw ? !person.joined : !person.receiver) {
        return (
            <span className="santa-person-none" title={noDraw ? 'Не вступил(а) в игру' : 'Ещё не вытянул(а) подопечного'}>—</span>
        );
    }
    const brought = Boolean(person.gift);
    // Только что поставленная галочка ещё без времени — подсказка появится с ответом сервера.
    const title = brought && person.gift.at ? giftTitle(person.gift) : '';
    if (!canMark) {
        return <Mark state={brought} yes={title || 'Принёс подарок'} no="Подарок не отмечен" />;
    }
    return (
        <button type="button" role="checkbox" aria-checked={brought} onClick={() => onToggle(person, !brought)}
                className={`santa-gift-check ${brought ? 'is-on' : ''}`} title={title || undefined}
                aria-label={`${person.name}: принёс подарок`}>
            <Check size={14} strokeWidth={3} aria-hidden="true" />
        </button>
    );
}

/* «Убрать из игры?» — под строкой сотрудника во всю ширину учёта, как правка
   пожелания: что будет с уже вытянутыми парами (removalNotes). Фокус — на «Отмене»:
   случайный Enter никого не убирает; Esc — отмена. */
function RemoveRow({ person, busy, error, onConfirm, onCancel }) {
    const boxRef = useRef(null);
    const cancelRef = useRef(null);
    useEffect(() => {
        // Как у правки пожелания: учёт на телефоне прокручен вбок — вернуть к началу строки.
        const box = boxRef.current?.closest('.santa-people');
        if (box && box.scrollLeft) box.scrollLeft = 0;
        boxRef.current?.scrollIntoView?.({ block: 'nearest' });
        cancelRef.current?.focus({ preventScroll: true });
    }, []);
    const notes = removalNotes(person);
    return (
        <div ref={boxRef} className="santa-remove-confirm" role="alertdialog" aria-label={`Убрать из игры: ${person.name}`}
             onKeyDown={(event) => {
                 if (event.key === 'Escape' && !busy) {
                     event.preventDefault();
                     event.stopPropagation();
                     onCancel();
                 }
             }}>
            <p className="santa-remove-title">
                <UserMinus size={15} strokeWidth={2.4} aria-hidden="true" />
                <span>Убрать из игры этого года: {person.name}?</span>
            </p>
            <ul className="santa-remove-notes">
                <li>Не будет ни тянуть имя, ни выпадать коллегам. Вернуть можно во вкладке «Убраны».</li>
                {notes.map((note) => <li key={note}>{note}</li>)}
            </ul>
            <div className="santa-wish-edit-foot">
                <span className="min-w-0">{error && <span className="santa-field-error" role="alert">{error}</span>}</span>
                <span className="flex items-center gap-2">
                    <button ref={cancelRef} type="button" className="santa-btn-secondary santa-btn-sm" onClick={onCancel} disabled={busy}>
                        Отмена
                    </button>
                    <button type="button" className="santa-btn santa-btn-sm" onClick={() => onConfirm(person)} disabled={busy}>
                        {busy ? 'Убираем…' : 'Убрать из игры'}
                    </button>
                </span>
            </div>
        </div>
    );
}

/* «Поменять подопечного?» — под строкой сотрудника во всю ширину учёта, как «Убрать
   из игры»: кто кому будет дарить после смены (pairChangeNotes). Фокус — на «Отмене»:
   случайный Enter ничего не меняет; Esc — отмена. */
function PairChangeRow({ person, receiverId, people, busy, error, onConfirm, onCancel }) {
    const boxRef = useRef(null);
    const cancelRef = useRef(null);
    useEffect(() => {
        const box = boxRef.current?.closest('.santa-people');
        if (box && box.scrollLeft) box.scrollLeft = 0;
        boxRef.current?.scrollIntoView?.({ block: 'nearest' });
        cancelRef.current?.focus({ preventScroll: true });
    }, []);
    const { notes, blocked } = pairChangeNotes(people, person.id, receiverId);
    return (
        <div ref={boxRef} className="santa-remove-confirm santa-pair-confirm" role="alertdialog"
             aria-label={`Поменять подопечного: ${person.name}`}
             onKeyDown={(event) => {
                 if (event.key === 'Escape' && !busy) {
                     event.preventDefault();
                     event.stopPropagation();
                     onCancel();
                 }
             }}>
            <p className="santa-remove-title">
                <ArrowLeftRight size={15} strokeWidth={2.4} aria-hidden="true" />
                <span>Поменять подопечного: {person.name}?</span>
            </p>
            <ul className="santa-remove-notes">
                {blocked ? <li>{blocked}</li> : notes.map((note) => <li key={note}>{note}</li>)}
            </ul>
            <div className="santa-wish-edit-foot">
                <span className="min-w-0">{error && <span className="santa-field-error" role="alert">{error}</span>}</span>
                <span className="flex items-center gap-2">
                    <button ref={cancelRef} type="button" className="santa-btn-secondary santa-btn-sm" onClick={onCancel} disabled={busy}>
                        Отмена
                    </button>
                    <button type="button" className="santa-btn santa-btn-sm" onClick={() => onConfirm(person, receiverId)}
                            disabled={busy || Boolean(blocked)}>
                        {busy ? 'Меняем…' : 'Поменять'}
                    </button>
                </span>
            </div>
        </div>
    );
}

/* Строка вкладки «Убраны»: кто и когда убрал; руководителю группы, владельцу портала и Руслану — «Вернуть». */
function RemovedRow({ person, canRestore, busy, error, onRestore }) {
    const note = STATUS_NOTE[person.status];
    return (
        <li className="santa-person">
            <span className="min-w-0">
                <span className="santa-person-name">{person.name}</span>
                {note && <span className="santa-person-note">{note}</span>}
            </span>
            <span className="santa-removed-when">{byWhen('Убрал(а)', person.removed, 'ведущий игры')}</span>
            <span className="santa-late-cell santa-removed-action">
                {canRestore && (
                    <button type="button" className="santa-late-open" onClick={() => onRestore(person)} disabled={busy}
                            aria-label={`${person.name}: вернуть в игру`} title="Вернуть в игру этого года">
                        <RotateCcw size={13} strokeWidth={2.3} aria-hidden="true" />
                        {busy ? 'Возвращаем…' : 'Вернуть'}
                    </button>
                )}
                {error && <span className="santa-field-error" role="alert">{error}</span>}
            </span>
        </li>
    );
}

/* Файл с сервера — браузеру временной ссылкой на blob, как в остальных выгрузках
   портала: ссылкой на сервер его не скачать — портал авторизуется заголовком. */
function saveBlob(blob, name) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = name;
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function DepartmentPeople({ api, departmentId, version, toast, onRosterChanged }) {
    const [data, setData] = useState(null);
    const [error, setError] = useState('');
    const [filter, setFilter] = useState('all');
    const [signed, setSigned] = useState(null);       // подписанные условия, открытые ведущим игру
    const [signedError, setSignedError] = useState('');
    const [presetBusy, setPresetBusy] = useState(null);       // id строки, чья пара сохраняется
    const [presetErrors, setPresetErrors] = useState({});     // id строки → почему пара не сохранилась
    const [lateBusy, setLateBusy] = useState(null);           // id строки, где открывают/закрывают вступление
    const [lateErrors, setLateErrors] = useState({});         // id строки → почему не вышло
    const [wishEditing, setWishEditing] = useState(null);     // id строки, где правят пожелание
    const [wishBusy, setWishBusy] = useState(false);
    const [wishError, setWishError] = useState('');
    const giftSaving = useRef(new Set());                    // id строк, чья отметка «Принёс подарок» сохраняется
    const [exporting, setExporting] = useState(false);
    const [removing, setRemoving] = useState(null);           // id строки, где спрашиваем «убрать из игры?»
    const [removeBusy, setRemoveBusy] = useState(false);
    const [removeError, setRemoveError] = useState('');
    const [restoreBusy, setRestoreBusy] = useState(null);     // id строки «Убраны», которую возвращают
    const [restoreErrors, setRestoreErrors] = useState({});
    const [changing, setChanging] = useState(null);           // { giverId, receiverId } — ждёт подтверждения
    const [changeBusy, setChangeBusy] = useState(false);
    const [changeError, setChangeError] = useState('');

    useEffect(() => {
        let alive = true;
        setError('');
        api.get(`/settings/departments/${departmentId}/people`)
            .then(({ data: payload }) => { if (alive) setData(payload); })
            .catch((requestError) => { if (alive) setError(errorText(requestError, 'Список не загрузился — попробуйте ещё раз')); });
        return () => { alive = false; };
    }, [api, departmentId, version]);

    // Вернули последнего убранного — вкладки «Убраны» больше нет: обратно ко всем.
    const removedCount = data?.removed?.length || 0;
    useEffect(() => {
        if (filter === 'removed' && !removedCount) setFilter('all');
    }, [filter, removedCount]);

    const askRemove = (person) => {
        if (removeBusy) return;
        setRemoveError('');
        setWishEditing(null);
        setChanging(null);
        setRemoving((current) => (current === person.id ? null : person.id));
    };

    // Смена подопечного вытянувшему: выбор в списке открывает подтверждение под строкой.
    const askChange = (person, receiverId) => {
        if (changeBusy || person.receiver?.id === receiverId) return;
        setChangeError('');
        setRemoving(null);
        setWishEditing(null);
        setChanging({ giverId: person.id, receiverId });
    };

    const closeChange = () => {
        setChanging(null);
        setChangeError('');
    };

    // Поменять; ответ — учёт заново и changed: кто кому теперь дарит (для тоста).
    const changePair = async (person, receiverId) => {
        if (changeBusy) return;
        setChangeBusy(true);
        setChangeError('');
        try {
            const { data: payload } = await api.put(`/settings/departments/${departmentId}/pairs/${person.id}`,
                { receiver_id: receiverId });
            setData(payload);
            setChanging(null);
            const names = new Map((payload.people || []).map((p) => [p.id, p.name]));
            const done = (payload.changed || [])
                .map((row) => `${names.get(row.giver_id) || 'сотрудник'} → ${names.get(row.after_id) || 'сотрудник'}`);
            if (done.length) toast?.(`Поменяли: ${done.join(', ')}`, 'success');
        } catch (requestError) {
            setChangeError(errorText(requestError, 'Не поменялось — попробуйте ещё раз'));
        } finally {
            setChangeBusy(false);
        }
    };

    const closeRemove = () => {
        setRemoving(null);
        setRemoveError('');
    };

    // Убрать из игры этого года; ответ — учёт заново (строка уходит во вкладку «Убраны»).
    const removePerson = async (person) => {
        if (removeBusy) return;
        setRemoveBusy(true);
        setRemoveError('');
        try {
            const { data: payload } = await api.put(`/settings/departments/${departmentId}/people/${person.id}/excluded`,
                { excluded: true });
            setData(payload);
            setRemoving(null);
            onRosterChanged?.();
            toast?.(`${person.name}: убран(а) из игры`, 'success');
        } catch (requestError) {
            setRemoveError(errorText(requestError, 'Не получилось — попробуйте ещё раз'));
        } finally {
            setRemoveBusy(false);
        }
    };

    const restorePerson = async (person) => {
        if (restoreBusy !== null) return;
        setRestoreBusy(person.id);
        setRestoreErrors((prev) => ({ ...prev, [person.id]: '' }));
        try {
            const { data: payload } = await api.put(`/settings/departments/${departmentId}/people/${person.id}/excluded`,
                { excluded: false });
            setData(payload);
            onRosterChanged?.();
            toast?.(`${person.name}: снова в игре`, 'success');
        } catch (requestError) {
            setRestoreErrors((prev) => ({ ...prev, [person.id]: errorText(requestError, 'Не получилось — попробуйте ещё раз') }));
        } finally {
            setRestoreBusy(null);
        }
    };

    // Выбор в строке сохраняется сразу; ответ — учёт заново (у соседних строк
    // могли измениться «занято» и пояснения).
    const pickPreset = async (person, receiverId) => {
        if ((person.preset?.id ?? null) === receiverId) return;
        setPresetBusy(person.id);
        setPresetErrors((prev) => ({ ...prev, [person.id]: '' }));
        try {
            const { data: payload } = await api.put(`/settings/departments/${departmentId}/presets/${person.id}`,
                { receiver_id: receiverId });
            setData(payload);
        } catch (requestError) {
            setPresetErrors((prev) => ({ ...prev, [person.id]: errorText(requestError, 'Не сохранилось — попробуйте ещё раз') }));
        } finally {
            setPresetBusy(null);
        }
    };

    // Открыть или закрыть вступление после срока; ответ — учёт заново.
    const toggleLate = async (person, open) => {
        if (lateBusy !== null) return;
        setLateBusy(person.id);
        setLateErrors((prev) => ({ ...prev, [person.id]: '' }));
        try {
            const { data: payload } = await api.put(`/settings/departments/${departmentId}/people/${person.id}/late_join`,
                { open });
            setData(payload);
        } catch (requestError) {
            setLateErrors((prev) => ({ ...prev, [person.id]: errorText(requestError, 'Не сохранилось — попробуйте ещё раз') }));
        } finally {
            setLateBusy(null);
        }
    };

    const editWish = (person) => {
        if (wishBusy) return;
        setWishError('');
        setRemoving(null);
        setChanging(null);
        setWishEditing((current) => (current === person.id ? null : person.id));
    };

    const closeWish = () => {
        setWishEditing(null);
        setWishError('');
    };

    // Новое пожелание; ответ — учёт заново (у строки появится «изменено»).
    const saveWish = async (person, text) => {
        if (wishBusy) return;
        setWishBusy(true);
        setWishError('');
        try {
            const { data: payload } = await api.put(`/settings/departments/${departmentId}/people/${person.id}/wish`,
                { wish: text });
            setData(payload);
            setWishEditing(null);
        } catch (requestError) {
            setWishError(errorText(requestError, 'Не сохранилось — попробуйте ещё раз'));
        } finally {
            setWishBusy(false);
        }
    };

    const setGift = (id, gift) => setData((prev) => prev && ({
        ...prev,
        people: prev.people.map((p) => (p.id === id ? { ...p, gift } : p)),
    }));

    // «Принёс подарок»: галочка на экране сразу, запись — следом. Ответ — только эта
    // строка: галочки ставят подряд, и учёт целиком из ответа на раннее нажатие
    // откатил бы на экране позднее. Пока строка сохраняется, повторное нажатие ждёт.
    const toggleGift = async (person, brought) => {
        if (giftSaving.current.has(person.id)) return;
        giftSaving.current.add(person.id);
        const before = person.gift || null;
        setGift(person.id, brought ? (before || { at: '', by_name: '' }) : null);
        try {
            const { data: row } = await api.put(`/settings/departments/${departmentId}/people/${person.id}/gift`,
                { brought });
            setGift(person.id, row?.gift ?? null);
        } catch (requestError) {
            setGift(person.id, before);
            toast?.(`${person.name}: ${errorText(requestError, 'отметка не сохранилась — попробуйте ещё раз')}`, 'error');
        } finally {
            giftSaving.current.delete(person.id);
        }
    };

    const exportPeople = async () => {
        if (exporting) return;
        setExporting(true);
        try {
            const response = await api.download(`/settings/departments/${departmentId}/export`);
            saveBlob(response.data, exportFileName(data.season, data.department?.name));
        } catch (requestError) {
            toast?.(await blobErrorText(requestError, 'Выгрузка не собралась — попробуйте ещё раз'), 'error');
        } finally {
            setExporting(false);
        }
    };

    const openSigned = async (person) => {
        setSignedError('');
        try {
            const { data: payload } = await api.get(`/settings/departments/${departmentId}/people/${person.id}/agreement`);
            setSigned(payload);
        } catch (requestError) {
            setSignedError(errorText(requestError, 'Условия не открылись — попробуйте ещё раз'));
        }
    };

    if (error) return <div className="santa-people-empty">{error}</div>;
    if (!data) return <div className="santa-people-empty">Загружаем сотрудников…</div>;
    if (!data.people.length) return <div className="santa-people-empty">В отделе нет работающих сотрудников</div>;

    const details = Boolean(data.details);
    // Игра без жеребьёвки (09.12.2026): пар нет — четыре колонки; флаг шлёт сервер.
    const noDraw = data.no_draw === true;
    // Заданные пары — у руководителя группы, владельца портала и Руслана (блок presets сервер шлёт лишь им).
    const presets = details && data.presets && !noDraw ? data.presets : null;
    // Вступление после срока — блок шлёт сервер только супер-админу.
    const late = data.late_join || null;
    // Правка пожелания — флаг шлёт сервер только руководителю группы, владельцу портала и Руслану.
    const wishEdit = details && data.wish_edit === true;
    // «Принёс подарок» и выгрузка — блок и флаг шлёт сервер тем, кому открыт учёт с парами.
    const gifts = details && data.gifts ? data.gifts : null;
    const canMarkGift = Boolean(gifts?.can_mark);
    const exportable = details && data.export === true;
    const giftTotals = gifts ? giftCounts(data.people, { noDraw }) : null;
    // Убрать из игры и вернуть — флаг шлёт сервер только руководителю группы, владельцу портала и Руслану;
    // кого убрали (removed), видят все, кому открыт учёт.
    const canExclude = details && data.exclude === true;
    const removed = data.removed || [];
    const showRemoved = filter === 'removed' && removed.length > 0;
    const people = showRemoved ? [] : data.people.filter(FILTERS[filter] || FILTERS.all);
    const count = (key) => data.people.filter(FILTERS[key]).length;
    const options = [
        { value: 'all', label: 'Все', count: count('all') },
        { value: 'not_joined', label: 'Не вступили', count: count('not_joined') },
    ];
    if (!noDraw) options.push({ value: 'not_drawn', label: 'Не вытянули', count: count('not_drawn') });
    if (details && !noDraw) options.push({ value: 'no_santa', label: 'Без Санты', count: count('no_santa') });
    if (removed.length) options.push({ value: 'removed', label: 'Убраны', count: removed.length });
    return (
        <div className={`santa-people ${details ? 'is-full' : ''} ${showRemoved ? 'is-removed' : `${presets ? 'has-presets' : ''} ${gifts ? 'has-gifts' : ''} ${noDraw ? 'is-no-draw' : ''}`}`}>
            <div className="flex flex-wrap items-center justify-between gap-2">
                <IosSegmented size="xs" value={filter} onChange={setFilter} ariaLabel="Кого показать" options={options} />
                <span className="flex flex-wrap items-center justify-end gap-x-3 gap-y-1.5">
                    <span className="santa-muted text-[12px] tabular-nums">
                        {noDraw
                            ? `Вступили ${data.counts.joined} из ${data.counts.people}`
                            : `Санта есть у ${data.counts.with_santa} из ${data.counts.joined}`}
                        {giftTotals?.of ? ` · подарки принесли ${giftTotals.brought} из ${giftTotals.of}` : ''}
                    </span>
                    {exportable && (
                        <button type="button" className="santa-export" onClick={exportPeople} disabled={exporting}
                                title="Все сотрудники учёта со всеми колонками — вступили они или нет">
                            <Download size={13} strokeWidth={2.4} aria-hidden="true" />
                            {exporting ? 'Готовим файл…' : 'Выгрузить в Excel'}
                        </button>
                    )}
                </span>
            </div>
            {details && (
                <p className="santa-people-secret">
                    <ShieldCheck size={14} strokeWidth={2.3} aria-hidden="true" />
                    <span>
                        {noDraw
                            ? 'Жеребьёвки в отделе нет: участники видят друг у друга ФИО и пожелания. Подписи и отметки о подарках видят только руководитель группы и супер-админы.'
                            : 'Пары, пожелания и подписи видят только руководитель группы и супер-админы — для контроля игры. Участникам они не показываются.'}
                    </span>
                </p>
            )}
            {signedError && <p className="santa-field-error mt-2" role="alert">{signedError}</p>}
            {showRemoved ? (
                <div className="santa-people-head" aria-hidden="true">
                    <span>Сотрудник</span>
                    <span>Кто убрал</span>
                    <span />
                </div>
            ) : details && noDraw ? (
                <div className="santa-people-head" aria-hidden={late?.can_open || wishEdit || gifts ? undefined : 'true'}>
                    <span>Сотрудник</span>
                    <span>
                        Вступил
                        {late?.can_open && <InfoHint side="right" className="ml-1 align-middle" text={LATE_HINT} />}
                    </span>
                    <span>
                        Пожелание
                        {wishEdit && <InfoHint side="right" className="ml-1 align-middle" text={WISH_HINT} />}
                    </span>
                    {gifts && (
                        <span>
                            Принёс подарок
                            <InfoHint side="left" className="ml-1 align-middle" text={canMarkGift ? GIFT_HINT.markNoDraw : GIFT_HINT.viewNoDraw} />
                        </span>
                    )}
                </div>
            ) : details ? (
                <div className="santa-people-head" aria-hidden={presets || late?.can_open || wishEdit || gifts ? undefined : 'true'}>
                    <span>Сотрудник</span>
                    <span>
                        Вступил
                        {late?.can_open && <InfoHint side="right" className="ml-1 align-middle" text={LATE_HINT} />}
                    </span>
                    <span>
                        Пожелание
                        {wishEdit && <InfoHint side="right" className="ml-1 align-middle" text={WISH_HINT} />}
                    </span>
                    <span>
                        Дарит подарок
                        {presets && <InfoHint side="left" className="ml-1 align-middle" text={PRESET_HINT[presets.mode] || PRESET_HINT.open} />}
                    </span>
                    <span>Его Санта</span>
                    {gifts && (
                        <span>
                            Принёс подарок
                            <InfoHint side="left" className="ml-1 align-middle" text={canMarkGift ? GIFT_HINT.mark : GIFT_HINT.view} />
                        </span>
                    )}
                </div>
            ) : (
                <div className="santa-people-head" aria-hidden="true">
                    <span>Сотрудник</span>
                    <span>Вступил</span>
                    <span>Вытянул</span>
                    <span>Санта</span>
                </div>
            )}
            <ul className="santa-people-list">
                {showRemoved && removed.map((person) => (
                    <RemovedRow key={person.id} person={person} canRestore={canExclude} busy={restoreBusy === person.id}
                                error={restoreErrors[person.id] || ''} onRestore={restorePerson} />
                ))}
                {people.map((person) => {
                    const note = STATUS_NOTE[person.status];
                    const name = (
                        <span className="santa-person-namecell">
                            <span className="min-w-0">
                                <span className="santa-person-name">{person.name}</span>
                                {note && <span className="santa-person-note">{note}</span>}
                            </span>
                            {canExclude && (
                                <button type="button" className={`santa-remove-btn ${removing === person.id ? 'is-open' : ''}`}
                                        onClick={() => askRemove(person)} title="Убрать из игры"
                                        aria-expanded={removing === person.id} aria-label={`${person.name}: убрать из игры`}>
                                    <UserMinus size={13} strokeWidth={2.3} aria-hidden="true" />
                                </button>
                            )}
                        </span>
                    );
                    if (details) {
                        return (
                            <li key={person.id} className="santa-person">
                                {name}
                                <span>
                                    {person.joined ? (
                                        <button type="button" className="santa-signed" onClick={() => openSigned(person)}
                                                title="Открыть подписанные условия">
                                            <FileSignature size={13} strokeWidth={2.3} aria-hidden="true" />
                                            {formatDay(String(person.accepted_at || person.joined_at || '').slice(0, 10)) || 'подписал'}
                                        </button>
                                    ) : (
                                        <LateJoinCell person={person} late={late} busy={lateBusy === person.id}
                                                      error={lateErrors[person.id] || ''} onToggle={toggleLate} />
                                    )}
                                </span>
                                <WishCell person={person} editable={wishEdit && Boolean(person.wish)}
                                          editing={wishEditing === person.id} onEdit={editWish} />
                                {noDraw ? null : presets ? (
                                    <GiverCell person={person} people={data.people} mode={presets.mode}
                                               busy={presetBusy === person.id || (changeBusy && changing?.giverId === person.id)}
                                               error={presetErrors[person.id] || ''}
                                               onPick={pickPreset} onChange={askChange} />
                                ) : (
                                    <PairCell person={person.receiver}
                                              gone={person.receiver && !person.receiver.in_game ? 'ушёл(ла) из игры — тянет заново' : ''} />
                                )}
                                {noDraw ? null : presets && !person.santa && person.preset_santa ? (
                                    <PlannedCell name={person.preset_santa.name} title="Задано заранее — выпадет, когда коллега вытянет конверт" />
                                ) : (
                                    <PairCell person={person.santa} pinned={Boolean(presets) && person.preset_santa?.id === person.santa?.id}
                                              gone={person.santa && !person.santa.in_game ? 'Санта ушёл(ла) из игры' : ''} />
                                )}
                                {gifts && <GiftCell person={person} canMark={canMarkGift} onToggle={toggleGift} noDraw={noDraw} />}
                                {wishEdit && wishEditing === person.id && person.wish && (
                                    <WishEditRow person={person} busy={wishBusy} error={wishError}
                                                 onSave={saveWish} onCancel={closeWish} />
                                )}
                                {canExclude && removing === person.id && (
                                    <RemoveRow person={person} busy={removeBusy} error={removeError}
                                               onConfirm={removePerson} onCancel={closeRemove} />
                                )}
                                {presets && changing?.giverId === person.id && (
                                    <PairChangeRow person={person} receiverId={changing.receiverId} people={data.people}
                                                   busy={changeBusy} error={changeError}
                                                   onConfirm={changePair} onCancel={closeChange} />
                                )}
                            </li>
                        );
                    }
                    return (
                        <li key={person.id} className="santa-person">
                            {name}
                            <Mark state={person.joined} yes="Принял условия и написал пожелание" no="Ещё не вступил в игру" />
                            <Mark state={person.pair === 'gone' ? 'warn' : person.pair === 'active'}
                                  yes="Имя вытянуто" no="Имя ещё не вытянуто"
                                  warn="Подопечный ушёл — нужно вытянуть другое имя" />
                            <Mark state={person.has_santa} yes="Санта есть" no="Санты пока нет" />
                        </li>
                    );
                })}
                {!people.length && !showRemoved && <li className="santa-people-empty">Таких сотрудников нет</li>}
            </ul>
            <SantaAgreement open={Boolean(signed)} mode="view"
                            giftDay={signed?.schedule?.gift_day || null}
                            giftTime={signed?.schedule?.gift_time || null}
                            deadline={signed?.schedule?.wish_deadline || null}
                            giftLimit={signed?.schedule?.gift_limit || null}
                            acceptedAt={signed?.accepted_at || null}
                            savedSignature={signed?.signature || null}
                            signerName={signed?.name || ''}
                            signerWish={signed?.wish || ''}
                            onClose={() => setSigned(null)} />
        </div>
    );
}

const DATE_FIELDS = [
    { key: 'wish_deadline', label: 'Письма и условия — до', hint: 'Последний день, когда можно вступить: подписать условия и написать пожелание' },
    { key: 'draw_from', time: 'draw_time', label: 'Жеребьёвка — с', hint: 'С этого дня (и времени, если оно задано) вступившие тянут подопечных; тогда же им придёт уведомление' },
    { key: 'gift_day', time: 'gift_time', label: 'День подарков', hint: 'Когда дарят подарки — до этого момента у вытянувших идёт отсчёт' },
];

const LIMIT_PROBLEM_TEXT = {
    required: 'Впишите сумму',
    invalid: 'Сумма — целое число тенге',
    range: `От ${formatMoney(GIFT_LIMIT_MIN)} до ${formatMoney(GIFT_LIMIT_MAX)}`,
};

const addDays = (iso, days) => {
    if (!iso) return '';
    const date = new Date(`${iso}T12:00:00Z`);
    date.setUTCDate(date.getUTCDate() + days);
    return date.toISOString().slice(0, 10);
};

/* Время начала жеребьёвки и вручения подарков (владелец 08.12.2026: «дату и точное
   время нужно задавать, могут менять суперадмины») — поле рядом с датой. Менять его
   может супер-админ (canTime); руководителю заданное время видно, поле закрыто.
   Время не задано — с начала дня, как было. */
function ScheduleForm({ api, department, today, seasonLastDay, onSaved, toast, canTime = false }) {
    const saved = department.schedule;
    const savedLimit = saved?.gift_limit ?? null;
    const limitLocked = savedLimit !== null && savedLimit !== undefined;
    const initial = useMemo(() => ({
        wish_deadline: saved?.wish_deadline || '',
        draw_from: saved?.draw_from || '',
        gift_day: saved?.gift_day || '',
        draw_time: saved?.draw_time || '',
        gift_time: saved?.gift_time || '',
        gift_limit: limitLocked ? groupDigits(savedLimit) : '',
    }), [saved?.wish_deadline, saved?.draw_from, saved?.gift_day, saved?.draw_time, saved?.gift_time, limitLocked, savedLimit]);
    const [form, setForm] = useState(initial);
    const [missing, setMissing] = useState([]);
    const [limitError, setLimitError] = useState('');
    const [confirming, setConfirming] = useState(false);
    const [error, setError] = useState('');
    const [busy, setBusy] = useState(false);
    useEffect(() => {
        setForm(initial);
        setMissing([]);
        setLimitError('');
        setConfirming(false);
        setError('');
    }, [initial]);

    const locked = department.dates_locked;
    const changed = DATE_FIELDS.some(({ key }) => form[key] !== initial[key])
        || (canTime && ['draw_time', 'gift_time'].some((key) => form[key] !== initial[key]))
        || (!limitLocked && form.gift_limit !== initial.gift_limit);
    const set = (key) => (value) => {
        setForm((prev) => ({ ...prev, [key]: value }));
        setMissing((prev) => prev.filter((item) => item !== key));
        setConfirming(false);
        setError('');
    };
    const setLimit = (text) => {
        set('gift_limit')(groupDigits(String(text).replace(/\D/g, '').slice(0, 8)));
        setLimitError('');
    };

    const send = async () => {
        setBusy(true);
        setError('');
        try {
            const payload = {
                wish_deadline: form.wish_deadline,
                draw_from: form.draw_from,
                gift_day: form.gift_day,
                // Время шлёт только супер-админ: от главы сервер его всё равно не берёт.
                ...(canTime ? { draw_time: form.draw_time || null, gift_time: form.gift_time || null } : {}),
                ...(limitLocked ? {} : { gift_limit: parseMoney(form.gift_limit) }),
            };
            const { data } = await api.put(`/settings/departments/${department.id}/schedule`, payload);
            setConfirming(false);
            onSaved?.(data);
            toast?.('Сроки сохранены', 'success');
        } catch (requestError) {
            setError(errorText(requestError, 'Сроки не сохранились — попробуйте ещё раз'));
        } finally {
            setBusy(false);
        }
    };

    const save = () => {
        // Чего не хватает — красным у поля, кнопка не серая (правило раздела).
        const empty = DATE_FIELDS.filter(({ key }) => !form[key]).map(({ key }) => key);
        const problem = limitLocked ? null : giftLimitProblem(form.gift_limit);
        if (problem === 'required') empty.push('gift_limit');
        if (empty.length) {
            setMissing(empty);
            return;
        }
        if (problem) {
            setLimitError(LIMIT_PROBLEM_TEXT[problem]);
            return;
        }
        // Сумма закрепится навсегда — переспросить перед первой записью.
        if (!limitLocked) {
            setConfirming(true);
            return;
        }
        send();
    };

    const mins = {
        wish_deadline: today,
        // Супер-админ может назначить жеребьёвку в последний день приёма писем — с точным
        // временем (08.12.2026); главе — со следующего дня, как было.
        draw_from: form.wish_deadline ? (canTime ? form.wish_deadline : addDays(form.wish_deadline, 1)) : today,
        gift_day: form.draw_from || today,
    };
    const disabledField = (key) => locked && key !== 'gift_day';
    // Игра без жеребьёвки (09.12.2026): дня жеребьёвки на экране нет — он больше ничего не решает.
    const noDraw = department.no_draw === true;
    const fields = noDraw ? DATE_FIELDS.filter(({ key }) => key !== 'draw_from') : DATE_FIELDS;
    const limitMissing = missing.includes('gift_limit');
    return (
        <div className="santa-schedule">
            <div className="santa-schedule-head">
                <CalendarClock size={15} strokeWidth={2.3} aria-hidden="true" /> Сроки игры
                <InfoHint side="left" className="ml-1 align-middle"
                          text="До срока каждый, кто хочет играть, подписывает условия и пишет пожелание. После — состав игры закрыт: вступившие ждут жеребьёвку с обратным отсчётом, в её день им придёт уведомление." />
            </div>
            <div className={`santa-schedule-grid ${noDraw ? 'is-no-draw' : ''}`}>
                {fields.map(({ key, time, label, hint }) => (
                    <div key={key} className={`santa-field ${missing.includes(key) ? 'is-missing' : ''}`}>
                        <span className="santa-field-label">{label}</span>
                        <div className="santa-when">
                            <IosDatePicker value={form[key]} onChange={set(key)} min={mins[key]} max={seasonLastDay}
                                           disabled={disabledField(key) || busy} placeholder="Выберите день"
                                           ariaLabel={label} tip={hint} className="santa-date min-w-0 flex-1" />
                            {time && (canTime || form[time]) && (
                                <span className="santa-time" title={canTime ? undefined : 'Время задаёт супер-админ'}>
                                    <IosTimePicker value={form[time]} onChange={set(time)} step={5}
                                                   disabled={!canTime || disabledField(key) || busy}
                                                   inputClassName="santa-time-input" ariaLabel={`${label}: время`} />
                                </span>
                            )}
                        </div>
                        {missing.includes(key) && <span className="santa-field-error">Выберите день</span>}
                    </div>
                ))}
                <div className={`santa-field ${limitMissing || limitError ? 'is-missing' : ''}`}>
                    <span className="santa-field-label">
                        Сумма подарка — до
                        <InfoHint side="left" className="ml-1 align-middle"
                                  text="Предел стоимости подарка для всего отдела. Участники видят его в письме, в условиях и в карточке подопечного. Вписывается один раз — потом сумму не изменить." />
                    </span>
                    {limitLocked ? (
                        <div className="santa-money is-locked" title="Сумма закреплена при назначении сроков — изменить нельзя">
                            <span className="tabular-nums">{formatMoney(savedLimit)}</span>
                            <Lock size={14} strokeWidth={2.4} aria-label="Закреплена" />
                        </div>
                    ) : (
                        <label className="santa-money">
                            <input value={form.gift_limit} onChange={(event) => setLimit(event.target.value)}
                                   inputMode="numeric" autoComplete="off" placeholder="10 000"
                                   aria-label="Сумма подарка, тенге" disabled={busy} />
                            <span className="santa-money-sign" aria-hidden="true">₸</span>
                        </label>
                    )}
                    {limitMissing && <span className="santa-field-error">Впишите сумму</span>}
                    {limitError && <span className="santa-field-error">{limitError}</span>}
                </div>
            </div>
            {locked && (
                <p className="santa-muted mt-2 text-[12px]">
                    {noDraw ? 'Жеребьёвки в отделе нет: срок писем не меняется' : 'Жеребьёвка уже идёт: срок писем и начало жеребьёвки не меняются'}
                    {' — только '}{canTime ? 'день и время подарков' : 'день подарков'}.
                </p>
            )}
            {limitLocked && (
                <p className="santa-muted mt-2 flex items-center gap-1.5 text-[12px]">
                    <Lock size={12} strokeWidth={2.4} aria-hidden="true" /> Сумма закреплена при назначении сроков — изменить её нельзя.
                </p>
            )}
            {error && <p className="santa-field-error mt-2" role="alert">{error}</p>}
            {confirming ? (
                <div className="santa-confirm" role="alertdialog" aria-label="Подтвердите сумму подарка">
                    <span className="santa-confirm-text">
                        <Lock size={15} strokeWidth={2.4} aria-hidden="true" />
                        <span>Сумма <b className="tabular-nums">{formatMoney(parseMoney(form.gift_limit))}</b> закрепится — потом её не изменить ни вам, ни супер-админу.</span>
                    </span>
                    <span className="flex flex-wrap justify-end gap-2">
                        <button type="button" className="santa-btn-secondary santa-btn-sm" onClick={() => setConfirming(false)} disabled={busy}>
                            Изменить
                        </button>
                        <button type="button" className="santa-btn santa-btn-sm" onClick={send} disabled={busy}>
                            {busy ? 'Сохраняем…' : 'Да, назначить'}
                        </button>
                    </span>
                </div>
            ) : (
                <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
                    <span className="santa-muted text-[12px]">
                        {saved
                            ? (saved.set_by_name ? `Сроки выставил(а): ${saved.set_by_name}` : 'Сроки назначены')
                            : 'Без дат жеребьёвка не начнётся'}
                    </span>
                    <button type="button" className="santa-btn santa-btn-sm" onClick={save} disabled={busy || (!changed && Boolean(saved))}>
                        {busy ? 'Сохраняем…' : (saved ? 'Сохранить сроки' : 'Назначить сроки')}
                    </button>
                </div>
            )}
        </div>
    );
}

export default function SantaSettings({ api, toast, onChanged }) {
    const [data, setData] = useState(null);
    const [error, setError] = useState('');
    const [pending, setPending] = useState(() => new Set());
    const [open, setOpen] = useState(() => new Set());
    const [version, setVersion] = useState(0);
    const [view, setView] = useState('departments');     // 'log' — журнал изменений на месте отделов
    /* Ответы на переключения разных отделов могут прийти не по порядку: ответ на
       ранний запрос — снимок, где позднее включённый отдел ещё выключен. Экран
       берёт только ответ на последний запрос (разбор 24.11.2026). */
    const seqRef = useRef(0);
    const autoOpenedRef = useRef(false);

    const load = useCallback(() => {
        const seq = ++seqRef.current;
        return api.get('/settings')
            .then(({ data: payload }) => {
                if (seq === seqRef.current) {
                    setData(payload);
                    setError('');
                }
            })
            .catch((requestError) => setError(errorText(requestError, 'Настройки не открылись — обновите страницу')));
    }, [api]);

    useEffect(() => { load(); }, [load]);

    // Главе — его отдел(ы) сразу раскрыты: ради них он сюда и пришёл.
    useEffect(() => {
        if (!data || data.can_manage || autoOpenedRef.current) return;
        autoOpenedRef.current = true;
        setOpen(new Set(data.departments.map((d) => d.id)));
    }, [data]);

    const toggle = async (department, enabled) => {
        setPending((prev) => new Set(prev).add(department.id));
        // Сразу на экране — ответ сервера придёт следом и всё сверит.
        setData((prev) => prev && ({
            ...prev,
            departments: prev.departments.map((d) => (d.id === department.id ? { ...d, enabled } : d)),
        }));
        const seq = ++seqRef.current;
        try {
            const { data: payload } = await api.put(`/settings/departments/${department.id}`, { enabled });
            if (seq === seqRef.current) setData(payload);
            onChanged?.();
        } catch (requestError) {
            toast?.(errorText(requestError, 'Не удалось сохранить'), 'error');
            load();
        } finally {
            setPending((prev) => {
                const next = new Set(prev);
                next.delete(department.id);
                return next;
            });
        }
    };

    const scheduleSaved = (payload) => {
        ++seqRef.current;
        setData(payload);
        setVersion((v) => v + 1);
        onChanged?.();
    };

    const toggleOpen = (id) => setOpen((prev) => {
        const next = new Set(prev);
        if (next.has(id)) next.delete(id);
        else next.add(id);
        return next;
    });

    if (error && !data) {
        return <SantaCard as="div" seed={9} className="santa-settings-wrap mx-auto w-full px-6 pb-6 text-center text-[14px] santa-text">{error}</SantaCard>;
    }
    if (!data) {
        return <div className="mt-6 text-center text-[14px] santa-on-dark-muted">Загружаем отделы…</div>;
    }

    const manage = Boolean(data.can_manage);
    const playing = data.departments.filter((d) => d.enabled);
    const title = manage ? 'Отделы в игре' : (data.departments.length > 1 ? 'Ваши отделы' : 'Ваш отдел');
    if (view === 'log' && data.log === true) {
        return (
            <div className="santa-settings-wrap mx-auto w-full space-y-6 santa-rise">
                <div className="flex items-end justify-between gap-3 px-1">
                    <button type="button" className="santa-back" onClick={() => setView('departments')}>
                        <ChevronLeft size={17} strokeWidth={2.4} aria-hidden="true" />
                        {title}
                    </button>
                </div>
                <SantaLog api={api} toast={toast} />
            </div>
        );
    }
    return (
        <div className="santa-settings-wrap mx-auto w-full space-y-6 santa-rise">
            <div className="flex items-end justify-between gap-3 px-1">
                <div className="santa-on-dark text-[14px] font-semibold">
                    <span className="whitespace-nowrap">
                        {title}
                        <InfoHint side="left" className="ml-1.5 align-middle"
                                  text={manage
                                      ? 'Включённый отдел играет целиком: каждый работающий сотрудник видит раздел и может вступить в игру своего отдела. В СЗоВ играет состав: руководитель, супервайзеры, их операторы и стажёры. Сроки и сумму подарка выставляет глава отдела (или вы). Нажмите на отдел — сроки и учёт: кто вступил, кто кого вытянул и пожелания. Пары видят руководитель группы и супер-админы, участникам они не показываются.'
                                      : 'Здесь игра вашей группы: выставьте сроки и сумму подарка, следите, кто вступил, кто кого вытянул и какие пожелания. Участникам пары не показываются.'} />
                    </span>
                </div>
                <div className="flex items-center gap-3">
                    {manage && (
                        <div className="santa-on-dark-muted text-[13px]">
                            {playing.length ? `Играют: ${playing.length}` : 'Пока ни одного'}
                        </div>
                    )}
                    {/* Журнал изменений (08.12.2026) — владельцу портала, Руслану и руководителям групп: флаг log шлёт сервер. */}
                    {data.log === true && (
                        <button type="button" className="santa-log-btn" onClick={() => setView('log')}>
                            <History size={14} strokeWidth={2.3} aria-hidden="true" />
                            Журнал
                        </button>
                    )}
                </div>
            </div>
            <SantaCard as="div" seed={13} className="!pt-6">
                {data.departments.map((department, index) => {
                    const expanded = open.has(department.id);
                    return (
                        <div key={department.id} className={index ? 'santa-divider' : ''}>
                            <div className="flex items-center gap-3 px-4 py-3">
                                <button type="button" className="santa-dept-toggle" aria-expanded={expanded}
                                        onClick={() => toggleOpen(department.id)}>
                                    <ChevronDown size={16} aria-hidden="true"
                                                 className={`santa-dept-chevron ${expanded ? 'is-open' : ''}`} />
                                    <span className="min-w-0 flex-1 text-left">
                                        <span className="santa-h2 block truncate text-[14px] font-medium">{department.name}</span>
                                        <span className="santa-muted mt-0.5 block text-[12.5px]"><Counts department={department} /></span>
                                        {department.enabled && (
                                            <span className="santa-muted mt-0.5 block text-[12px]"><ScheduleLine department={department} /></span>
                                        )}
                                    </span>
                                </button>
                                {manage && (
                                    <IosToggle checked={department.enabled}
                                               disabled={pending.has(department.id)}
                                               ariaLabel={`${department.name}: участвует в игре`}
                                               onChange={(next) => toggle(department, next)} />
                                )}
                            </div>
                            {expanded && (
                                <>
                                    {department.can_schedule && (
                                        <ScheduleForm api={api} department={department} today={data.today}
                                                      seasonLastDay={data.season_last_day} onSaved={scheduleSaved} toast={toast}
                                                      canTime={manage} />
                                    )}
                                    {department.enabled && (
                                        <DepartmentPeople api={api} departmentId={department.id} version={version} toast={toast}
                                                          onRosterChanged={load} />
                                    )}
                                    {!department.enabled && (
                                        <div className="santa-people-empty">Отдел не в игре — включите его, чтобы выставить сроки</div>
                                    )}
                                </>
                            )}
                        </div>
                    );
                })}
                {!data.departments.length && (
                    <div className="santa-muted px-4 py-6 text-center text-[13.5px]">
                        {manage ? 'Активных отделов нет' : 'Ваш отдел пока не включён в игру — включает супер-админ'}
                    </div>
                )}
            </SantaCard>
        </div>
    );
}
