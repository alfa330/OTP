import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
    ArrowRight, CalendarClock, Check, ChevronDown, ExternalLink, Info, Loader2, MessageCircle, MessageSquareText, MoreHorizontal,
    Pencil, Phone, PhoneIncoming, PhoneMissed, PhoneOutgoing, Play, Repeat, UserCog, X,
} from 'lucide-react';
import CustomSelect from '../ui/CustomSelect';
import IosDatePicker from '../ui/DatePicker';
import IosTimePicker from '../ui/TimePicker';
import { copyText } from '../call_qa/evalLink';
import { IosHint, IosMenu, IosModal, IosSegmented, iosBtnPrimary, iosBtnSecondary, iosGroupLabel } from '../ui/ios';
import {
    ACCOUNT_DELETE_HOLD, ARCHIVE_STAGE, ASSIGNMENT_LABELS, CALL_DIRECTION_LABELS, CALL_RESULT_LABELS, CALL_RESULT_TONES, FINAL_STAGES, FLOW_VERSION,
    attestationLabel, attestationOf, attestationStepReady,
    HELD_SUBSTAGES, MOTIVATION_LABELS, MOTIVATION_TONES, POOL_STAGES, SOURCE_COLOR_CODES, STAGE_LABELS, STAGE_TONES, SUBSTAGE_LABELS, SUBSTAGE_TONES,
    SYSTEM_TOUCH_LABELS, TOUCH_LABELS, TOUCH_RESULT_LABELS, accountLine, addDays, ageText, attendanceSummary, birthDateIso, birthDateOptional,
    birthDateProblem, canReschedule, cardFlow, contactStatuses, credentialsText,
    codeOf, errorOf, flowHeadline, flowReady, fmtDuration, fullDate, groupDirection, groupPickSections, groupSeats, hhResumeSummary,
    HH_AUTO_RESPONSE_HINTS, hhAutoResponseLabel, formAnswerRows, formUnfitLabel,
    joinDateTime, longTime, markGroupFull, maskBirthDate, openICorePhoneCall, otherDirection, poolReturnWhy, reasonKindFor, rescheduleBody,
    rescheduleGroupReady, rescheduleKind, rescheduleLabel, rescheduleProblem,
    shortTime, sourceChoices, sourceTone, splitDateTime, thinkingAfterInterview, todayIso, traineeName, traineeProblem, traineeRenameReady,
    traineeStepReady, traineeVacancyReady, trainingDay, TRAINEE_STAGES, VACANCY_STAGES,
} from './hiringMeta';
import {
    ConfirmDialog, DATE_TRIGGER, FIELD, ICON_BTN, Label, Loading, Pill, ReasonDialog, SourcePill, TIME_INPUT, TOOLBAR_BTN,
    TOOLBAR_BTN_PRIMARY, TraineeNameDialog, TraineeVacancyDialog,
} from './hiringUi';
import { HhResume } from './HhResume';
import { WhatsAppThread } from './WhatsAppPanel';

/*
 * Карточка кандидата (ТЗ 6): одно окно на весь раздел. Внутри — поля по группам ТЗ 6.1,
 * лента касаний и входов в этапы, переходы по правилам ТЗ 4.2 с их обязательными полями,
 * смены на линии и мотивация. «Отработал 7 дней» и «Отработал 10 дней» система ставит сама по сменам из
 * статусов (SZOV-10) — в карточке их не подтверждают.
 *
 * Связь с кандидатом — кнопками «Позвонить» (icore-phone:call — звонок уходит в iCore Phone на
 * этом компьютере) и «Написать в WhatsApp» — переписка в окне «Чаты» раздела с номера найма (владелец
 * 20.11.2026, вместо WhatsApp Web). Звонок пишет касание сразу — с результатом, который спрашивается
 * (дозвон / недозвон), телефония потом дописывает исход, длительность и запись; переписка — касанием
 * WhatsApp, когда сообщение ушло (одно в день).
 * Телефон удалённому рекрутеру виден только в своих карточках — сервер его иначе не присылает.
 */

const InfoRow = ({ label, children }) => (
    <div className="flex items-start justify-between gap-3 py-1.5 text-[13px]">
        <span className="shrink-0 text-slate-500">{label}</span>
        <span className="min-w-0 text-right text-slate-900">{children ?? '—'}</span>
    </div>
);

const Section = ({ title, right, children }) => (
    <section className="space-y-1.5">
        {(title || right) && (
            <div className="flex items-end justify-between gap-2">
                <div className={iosGroupLabel}>{title}</div>
                {right}
            </div>
        )}
        <div className="rounded-2xl bg-slate-50 px-4 py-2 ring-1 ring-slate-200/60">{children}</div>
    </section>
);

const DateTimeField = ({ date, time, onDate, onTime }) => (
    <div className="grid grid-cols-[1fr_112px] gap-2">
        <IosDatePicker value={date} onChange={onDate} allowEmpty triggerClassName={DATE_TRIGGER} ariaLabel="Дата" />
        <IosTimePicker value={time} onChange={onTime} className="w-full" inputClassName={TIME_INPUT} ariaLabel="Время" />
    </div>
);

/* Дата рождения — её печатают цифрами, точки встают сами: до года рождения календарь пришлось бы листать. Набрана —
   справа возраст: опечатку в годе видно сразу. Ругается поле, только когда дата набрана целиком. */
const BirthDateField = ({ value, onChange, id }) => {
    const iso = birthDateIso(value);
    const problem = birthDateProblem(value);
    return (
        <div>
            <div className="relative">
                <input id={id} className={`${FIELD} tabular-nums`} inputMode="numeric" autoComplete="off" placeholder="ДД.ММ.ГГГГ"
                       value={value || ''} aria-invalid={Boolean(problem)} onChange={(event) => onChange(maskBirthDate(event.target.value))} />
                {iso && !problem && (
                    <span className="pointer-events-none absolute inset-y-0 right-3.5 flex items-center text-[12.5px] text-slate-500">{ageText(iso)}</span>
                )}
            </div>
            {problem && <div className="mt-1 text-[12px] text-rose-600">{problem}</div>}
        </div>
    );
};

/* Источник карточки (владелец 20.11.2026: «понятие Канал убрать и всё запихать в источник» — откуда пришёл кандидат,
   теперь одно поле с цветом). Меню из справочника «Настройки → Источники» у закреплённого рекрутера и руководителя:
   отклику — источники откликов, контакту — базы (сервер проверяет то же); остальным источник виден плашкой. */
const SOURCE_DOT_ICONS = Object.fromEntries(SOURCE_COLOR_CODES.map((code) => [code, () => (
    <span aria-hidden="true" className={`mx-[3px] h-2.5 w-2.5 shrink-0 rounded-full ${sourceTone(code).dot}`} />
)]));

const SourcePicker = ({ card, sources, canEdit, onChange }) => {
    if (!card.source_name) return null;
    const current = <SourcePill name={card.source_name} color={card.source_color} />;
    const offered = sourceChoices(card, sources);
    if (!canEdit || offered.length === 0) return current;
    const items = offered.map((source) => ({
        key: `source-${source.id}`, label: source.name, icon: SOURCE_DOT_ICONS[source.color] || SOURCE_DOT_ICONS.gray,
        checked: Number(source.id) === Number(card.source_id),
        onSelect: () => { if (Number(source.id) !== Number(card.source_id)) onChange(source.id); },
    }));
    return (
        <IosMenu label="Источник" align="left" items={items}
                 trigger={{
                     className: 'inline-flex rounded-full transition active:scale-[0.98] focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/70',
                     text: <SourcePill name={card.source_name} color={card.source_color}><ChevronDown size={12} className="-mr-0.5 shrink-0 opacity-60" /></SourcePill>,
                 }} />
    );
};

/* Выбор группы на обучение — при приглашении и при переносе (владелец 18.11.2026: сколько ещё кандидатов войдёт в группу —
   справа у строки, полная погашена; 05.12.2026: «открыть доступные группы и самостоятельно выбрать нужную дату, время и
   направление», «окно выбора группы надо сделать по больше»). Группы — по дням старта (groupPickSections): в строке
   название (в нём время), направление и тренер. currentId — группа, где кандидат сейчас (перенос): «сейчас здесь», её
   можно выбрать всегда. Группа другого направления, чем вакансия кандидата, подписана — перенос «не туда» заметен.
   Радиогруппа как положено: одна остановка Tab, стрелки и Home/End переводят выбор, пропуская полные. Своей прокрутки у
   списка нет — прокручивается окно. */
const GroupPicker = ({ groups, value, onChange, locked = false, currentId = '', card = null }) => {
    const sections = useMemo(() => groupPickSections(groups), [groups]);
    const rows = useMemo(() => sections.flatMap((section) => section.groups.map((group) => {
        const here = Boolean(currentId) && String(group.id) === String(currentId);
        const seats = groupSeats(group);
        return { group, seats, here, disabled: !here && seats.full, started: section.started };
    })), [sections, currentId]);
    const enabled = rows.filter((row) => !row.disabled).map((row) => String(row.group.id));
    const focusable = enabled.includes(String(value)) ? String(value) : enabled[0];
    const listRef = React.useRef(null);
    const pick = (id) => {
        onChange(id);
        const node = listRef.current?.querySelector(`[data-group-id="${id}"]`);
        if (node) node.focus();
    };
    const onKeyDown = (event) => {
        if (!enabled.length) return;
        const at = Math.max(0, enabled.indexOf(focusable));
        const next = { ArrowDown: at + 1, ArrowRight: at + 1, ArrowUp: at - 1, ArrowLeft: at - 1, Home: 0, End: enabled.length - 1 }[event.key];
        if (next === undefined) return;
        event.preventDefault();
        pick(enabled[(next + enabled.length) % enabled.length]);
    };
    const rowOf = new Map(rows.map((row) => [String(row.group.id), row]));
    return (
        <div ref={listRef} role="radiogroup" aria-label="Группа на обучение" aria-disabled={locked || undefined} onKeyDown={onKeyDown}
             className={`overflow-hidden rounded-2xl bg-slate-50 ring-1 ring-slate-200/60 ${locked ? 'opacity-55' : ''}`}>
            {sections.map((section, index) => (
                <div key={section.key} role="presentation" className={index ? 'border-t border-slate-200/70' : ''}>
                    <div className="px-4 pb-1 pt-2.5 text-[12px] font-semibold text-slate-500">{section.title}</div>
                    <ul className="divide-y divide-slate-200/60">
                        {section.groups.map((group) => {
                            const { seats, here, disabled, started } = rowOf.get(String(group.id));
                            const selected = String(group.id) === String(value);
                            // Пометка «другое направление» — сразу за направлением: на телефоне строка переносится, а не режется.
                            const elsewhere = otherDirection(group, card);
                            const direction = groupDirection(group);
                            const rest = [group.trainer_name, started ? `идёт с ${longTime(group.start_date)}` : ''].filter(Boolean).join(' · ');
                            return (
                                <li key={group.id}>
                                    <button type="button" role="radio" aria-checked={selected} disabled={disabled || locked} data-group-id={group.id}
                                            tabIndex={String(group.id) === focusable ? 0 : -1} onClick={() => onChange(String(group.id))}
                                            className={`flex w-full items-center gap-3 px-4 py-3 text-left transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-500/70 ${selected ? 'bg-blue-50' : 'hover:bg-white'} disabled:cursor-not-allowed disabled:opacity-55 disabled:hover:bg-transparent`}>
                                        <span className="min-w-0 grow basis-0">
                                            <span className={`block truncate text-[14px] font-medium ${selected ? 'text-blue-700' : 'text-slate-900'}`}>{group.name}</span>
                                            <span className="block break-words text-[12.5px] leading-snug text-slate-500">
                                                {direction}
                                                {elsewhere && <span className="text-amber-700">{direction ? ' · ' : ''}другое направление</span>}
                                                {rest && `${direction || elsewhere ? ' · ' : ''}${rest}`}
                                            </span>
                                        </span>
                                        <span className={`shrink-0 text-[12.5px] font-medium tabular-nums ${here ? 'text-slate-500' : seats.full ? 'text-amber-700' : selected ? 'text-blue-700' : 'text-slate-600'}`}>
                                            {here ? 'сейчас здесь' : seats.label}
                                        </span>
                                        <Check size={16} strokeWidth={2.5} className={`shrink-0 text-blue-600 ${selected ? '' : 'invisible'}`} />
                                    </button>
                                </li>
                            );
                        })}
                    </ul>
                </div>
            ))}
        </div>
    );
};

// Окна с выбором группы — шире обычных: строке группы нужно место под направление, тренера и места.
const GROUP_MODAL_WIDTH = 'max-w-2xl';

/* Группы с местами для окна — свежие при каждом открытии: места занимают и другие рекрутеры, а справочник из первого ответа
   раздела мог устареть. groups: null — ещё грузятся. Не загрузились — справочник из первого ответа с честной пометкой
   (stale) и «Повторить», а не молча старые места. */
const usePickGroups = (api, boot, active) => {
    const [groups, setGroups] = useState(null);
    const [stale, setStale] = useState(false);
    const reload = useCallback(() => api.get('/groups', { pick: 1 })
        .then(({ data }) => { setGroups(data.items || []); setStale(false); })
        .catch(() => {
            setStale(true);
            setGroups((prev) => prev || (boot.dictionaries?.groups || []).filter((g) => g.status === 'active'));
        }), [api, boot]);
    useEffect(() => {
        if (!active) return;
        setGroups(null);
        setStale(false);
        reload();
    }, [active, reload]);
    // Последнее место заняли, пока окно было открыто: группа гаснет сразу, даже если перечитать места не выйдет.
    const markFull = useCallback((groupId) => setGroups((prev) => markGroupFull(prev, groupId)), []);
    return { groups, stale, reload, markFull };
};

/* Список групп окна с его состояниями: грузится, групп нет, места не обновились. */
const GroupChoice = ({ picker, value, onChange, locked = false, currentId = '', card = null }) => (
    <>
        {picker.groups === null ? <Loading text="Смотрим свободные места…" />
            : picker.groups.length === 0 ? (
                <div className="rounded-2xl bg-slate-50 px-4 py-3 text-[13px] text-slate-600 ring-1 ring-slate-200/60">
                    Групп на обучение нет — их заводит тренер во вкладке «Группы»
                </div>
            ) : <GroupPicker groups={picker.groups} value={value} onChange={onChange} locked={locked} currentId={currentId} card={card} />}
        {picker.stale && (
            <div className="mt-1.5 flex items-center gap-2 text-[12px] text-amber-700">
                Места не обновились — показаны на момент открытия раздела
                <button type="button" onClick={picker.reload} className="font-medium text-blue-600 hover:underline">Повторить</button>
            </div>
        )}
    </>
);

/* Переход с его обязательными полями (ТЗ 4.1, 4.2). */
const MoveDialog =({ open, onClose, card, target, boot, caps, api, toast, onDone }) => {
    const [form, setForm] = useState({});
    const [saving, setSaving] = useState(false);
    // Из «Не отвечает звонок/чат» — просто снова в работу у того же рекрутера, без повторной активации.
    const backToWork = target === 'in_work' && card?.stage === ARCHIVE_STAGE;
    const picker = usePickGroups(api, boot, open && target === 'invited_training');
    useEffect(() => {
        if (!open) return;
        const initial = { office_date: '', office_time: '10:00', online_date: '', online_time: '10:00', group_id: '', initiator: '',
            reason_id: '', comment: '', day: '', date: '', recruiter_id: card?.recruiter_id ? String(card.recruiter_id) : '',
            full_name: card?.full_name || '', birth: card?.birth_date ? fullDate(card.birth_date) : '' };
        if (target === 'on_training') initial.date = trainingDay(card) || todayIso();
        if (target === 'on_line') initial.date = todayIso();
        if (target === 'refused' && card?.stage === 'invited_office' && card?.substage === 'no_show') initial.presetReason = 'Не пришел в офис';
        if (target === 'refused' && card?.stage === 'invited_training') initial.presetReason = 'Не пришел на обучение';
        if (target === 'refused' && card?.no_answer_suggest) initial.presetReason = 'Не выходит на связь';
        setForm(initial);
    }, [open, target, card]);
    const reasons = boot.dictionaries?.reasons || [];
    const kind = reasonKindFor(target, form.initiator);
    const reasonOptions = reasons.filter((r) => r.kind === kind && r.is_active !== false).map((r) => ({ value: String(r.id), label: r.name }));
    useEffect(() => {
        if (!form.presetReason || form.reason_id || !form.initiator) return;
        const preset = reasons.find((r) => r.kind === kind && r.name === form.presetReason);
        if (preset) setForm((f) => ({ ...f, reason_id: String(preset.id) }));
    }, [form.initiator, form.presetReason, form.reason_id, kind, reasons]);
    useEffect(() => {
        if (target === 'refused' && form.presetReason && !form.initiator) setForm((f) => ({ ...f, initiator: 'candidate' }));
    }, [target, form.presetReason, form.initiator]);
    const reason = reasons.find((r) => String(r.id) === String(form.reason_id));
    const set = (key) => (value) => setForm((prev) => ({ ...prev, [key]: value?.target ? value.target.value : value }));
    // Перевод на обучение: сначала ФИО и дата рождения стажёра, группа — после них (владелец 04.12.2026). Сервер без
    // этого шага (портал выходит раньше него) полей не спрашивает — окно остаётся прежним.
    const traineeStep = target === 'invited_training' && traineeStepReady(boot);
    // Дата рождения необязательна, когда так говорит сервер (владелец 07.12.2026); прежнему серверу она нужна.
    const birthOptional = traineeStep && birthDateOptional(boot);
    const traineeIssue = traineeStep ? traineeProblem(form, todayIso(), { birthOptional }) : '';

    const submit = async () => {
        if (traineeIssue) { toast(traineeIssue, 'error'); return; }
        // flow — отметка «страница знает цепочку кнопок»: по ней сервер отличает страницу, открытую до выкладки.
        const payload = { target, flow: FLOW_VERSION };
        if (traineeStep) { payload.full_name = traineeName(form.full_name); payload.birth_date = birthDateIso(form.birth) || null; }
        if (target === 'invited_office') payload.office_visit_at = joinDateTime(form.office_date, form.office_time);
        // Время собеседования онлайн — сразу или позже, в карточке (схема владельца 04.12.2026).
        if (target === 'online_interview') payload.online_at = form.online_date ? joinDateTime(form.online_date, form.online_time) : null;
        if (target === 'invited_training') payload.group_id = form.group_id ? Number(form.group_id) : null;
        if (target === 'on_training') payload.training_started_at = form.date;
        if (target === 'on_line') payload.line_started_at = form.date;
        if (target === 'refused' || target === 'dropped') {
            payload.initiator = form.initiator;
            payload.reason_id = form.reason_id ? Number(form.reason_id) : null;
            payload.comment = form.comment || null;
            if (target === 'dropped') payload.day = form.day ? Number(form.day) : null;
        }
        if (target === 'in_work' && !backToWork) { payload.reactivate = true; payload.recruiter_id = form.recruiter_id ? Number(form.recruiter_id) : null; }
        setSaving(true);
        try {
            const { data } = await api.post(`/cards/${card.id}/move`, payload);
            toast(`Карточка — «${STAGE_LABELS[target]}»`, 'success');
            onDone(data);
            onClose();
        } catch (error) {
            toast(errorOf(error, 'Переход не выполнен'), 'error');
            // Последнее место заняли, пока окно было открыто: группа гаснет сразу (даже если перечитать не выйдет),
            // выбор снимается, места перечитываются.
            if (codeOf(error) === 'HIRING_GROUP_FULL') {
                picker.markFull(payload.group_id);
                setForm((f) => ({ ...f, group_id: '' }));
                picker.reload();
            }
        } finally {
            setSaving(false);
        }
    };

    const title = `В «${STAGE_LABELS[target] || target}»`;
    const subtitle = {
        invited_office: 'Дата и время собеседования в офисе', online_interview: 'Время можно указать сразу или позже',
        invited_training: !traineeStep ? 'Группа на обучение: старт и свободные места'
            : birthOptional ? 'ФИО стажёра, затем группа' : 'ФИО и дата рождения стажёра, затем группа',
        refused: 'Сначала инициатор, затем причина из его списка', dropped: 'Инициатор, причина и день отсева',
        on_training: 'Дата первого дня обучения', on_line: 'Дата выхода на линию',
        in_work: backToWork ? 'Снова к закреплённому рекрутеру — срок без ответа считается заново'
            : 'Повторная активация: закрепление сохраняется или назначается заново',
    }[target];
    const recruiters = boot.dictionaries?.recruiters || [];
    // Перевод на обучение — окно шире: список групп по дням с направлением и местами (владелец 05.12.2026: «окно выбора
    // группы надо сделать по больше»).
    const wide = target === 'invited_training';
    return (
        <IosModal open={open} onClose={onClose} title={title} subtitle={subtitle} maxWidth={wide ? GROUP_MODAL_WIDTH : undefined}
                  footer={(
                      <div className="flex justify-end gap-2">
                          <button type="button" className={iosBtnSecondary} onClick={onClose}>Отмена</button>
                          <button type="button" className={iosBtnPrimary} onClick={submit} disabled={saving}>Перевести</button>
                      </div>
                  )}>
            <div className="space-y-3">
                {target === 'invited_office' && (
                    <div>
                        <Label required>Собеседование в офисе</Label>
                        <DateTimeField date={form.office_date} time={form.office_time} onDate={set('office_date')} onTime={set('office_time')} />
                    </div>
                )}
                {target === 'online_interview' && (
                    <div>
                        <Label hint="В назначенное время придёт уведомление. Время не обязательно — его можно указать позже в карточке.">
                            Дата и время
                        </Label>
                        <DateTimeField date={form.online_date} time={form.online_time} onDate={set('online_date')} onTime={set('online_time')} />
                    </div>
                )}
                {traineeStep && (
                    <div className="grid gap-3 sm:grid-cols-[minmax(0,1fr)_172px]">
                        <div>
                            <Label required htmlFor="hiring-trainee-name"
                                   hint={boot.meta?.accounts ? `По ФИО${birthOptional ? '' : ' и дате рождения'} стажёру заводится учётка портала — логин и пароль появятся сразу после перевода.` : undefined}>
                                ФИО стажёра
                            </Label>
                            <input id="hiring-trainee-name" className={FIELD} value={form.full_name || ''} onChange={set('full_name')}
                                   maxLength={200} autoComplete="off" placeholder="Фамилия Имя Отчество" />
                        </div>
                        <div>
                            <Label required={!birthOptional} htmlFor="hiring-trainee-birth"
                                   hint={birthOptional ? 'Необязательно. Вписанная дата помогает отличить однофамильцев.' : undefined}>
                                Дата рождения
                            </Label>
                            <BirthDateField id="hiring-trainee-birth" value={form.birth} onChange={set('birth')} />
                        </div>
                    </div>
                )}
                {target === 'invited_training' && (
                    <div>
                        <Label required hint="Группа задаёт день, время и направление обучения и тренера, который отметит выход на обучение. Справа — сколько ещё кандидатов в неё войдёт; полную выбрать нельзя.">
                            Группа на обучение
                        </Label>
                        {Boolean(traineeIssue) && picker.groups !== null && picker.groups.length > 0 && (
                            <div className="mb-1.5 text-[12px] text-slate-500">
                                {!birthOptional ? 'Группа выбирается после ФИО и даты рождения'
                                    : traineeName(form.full_name) ? 'Группа выбирается, когда дата рождения набрана целиком или стёрта'
                                        : 'Группа выбирается после ФИО стажёра'}
                            </div>
                        )}
                        <GroupChoice picker={picker} value={form.group_id} onChange={set('group_id')} locked={Boolean(traineeIssue)} card={card} />
                    </div>
                )}
                {(target === 'on_training' || target === 'on_line') && (
                    <div>
                        <Label required>{target === 'on_training' ? 'Первый день обучения' : 'Дата выхода на линию'}</Label>
                        <IosDatePicker value={form.date} onChange={set('date')} triggerClassName={DATE_TRIGGER} ariaLabel="Дата" />
                    </div>
                )}
                {(target === 'refused' || target === 'dropped') && (
                    <>
                        <div>
                            <Label required hint={target === 'refused'
                                ? 'Наш отказ — не подошёл нам; отказ кандидата — не подошли мы. У каждого свой список причин.'
                                : 'Сам — кандидат ушёл по своей инициативе; мы — отчислен нами. У каждого свой список причин.'}>Инициатор</Label>
                            <IosSegmented stretch value={form.initiator} onChange={(v) => setForm((f) => ({ ...f, initiator: v, reason_id: '' }))} ariaLabel="Инициатор"
                                          options={(boot.meta.substages[target] || []).map((item) => ({ value: item.code, label: item.label }))} />
                        </div>
                        <div>
                            <Label required>Причина</Label>
                            <CustomSelect variant="ios" value={form.reason_id} onChange={set('reason_id')} placeholder={form.initiator ? 'Выберите причину' : 'Сначала инициатор'}
                                          options={reasonOptions} disabled={!form.initiator} invalid={Boolean(form.initiator) && !form.reason_id} />
                        </div>
                        {target === 'dropped' && (
                            <div>
                                <Label required hint="Номер дня обучения или день на линии, на котором кандидат ушёл.">День отсева</Label>
                                <input className={FIELD} inputMode="numeric" value={form.day} onChange={(e) => set('day')(e.target.value.replace(/\D/g, '').slice(0, 3))} placeholder="например, 3" />
                            </div>
                        )}
                        <div>
                            <Label required={Boolean(reason?.requires_comment)}>Комментарий</Label>
                            <textarea className={`${FIELD} min-h-[72px]`} value={form.comment} onChange={set('comment')} />
                        </div>
                    </>
                )}
                {target === 'in_work' && !backToWork && (
                    <div>
                        <Label required>Закрепить за рекрутером</Label>
                        <CustomSelect variant="ios" value={form.recruiter_id} onChange={set('recruiter_id')} placeholder="Выберите рекрутера" searchable
                                      options={recruiters.map((r) => ({ value: String(r.id), label: r.name }))} invalid={!form.recruiter_id} />
                    </div>
                )}
            </div>
        </IosModal>
    );
};

/* Панель звонка в ленте касаний — после «Позвонить» (владелец 30.10.2026: исход подтягивается из
   телефонии сам, рекрутер дописывает недостающее). Пока телефония молчит, касание «ждёт исход»;
   здесь — комментарий, следующий контакт и, если звонок прошёл мимо телефонии, исход руками. */
const CallPanel = ({ touch, call, api, toast, card, onDone, onClose }) => {
    const [comment, setComment] = useState('');
    const [next, setNext] = useState({ date: '', time: '10:00' });
    const [saving, setSaving] = useState(false);
    const waiting = !touch.call_id && !touch.result;
    // Исход ждём из телефонии; ручной выбор показывается, только если за 45 секунд ничего не пришло
    // (рекрутер не на линии удалённого КЦ или звонок не прошёл).
    const [showManual, setShowManual] = useState(false);
    useEffect(() => {
        if (!waiting) return undefined;
        const timer = setTimeout(() => setShowManual(true), 45000);
        return () => clearTimeout(timer);
    }, [waiting]);
    const patch = async (payload, closeAfter) => {
        setSaving(true);
        try {
            await api.patch(`/cards/${card.id}/touches/${touch.id}`, payload);
            onDone();
            if (closeAfter) onClose();
        } catch (error) {
            toast(errorOf(error, 'Не сохранилось'), 'error');
        } finally {
            setSaving(false);
        }
    };
    const save = () => {
        const payload = {};
        // У звонка из телефонии первая строка тела — его исход; комментарий дописывается под ней.
        if (comment.trim()) payload.body = touch.call_id && touch.body ? `${touch.body.split('\n')[0]}\n${comment.trim()}` : comment.trim();
        if (next.date) payload.next_contact_at = joinDateTime(next.date, next.time);
        if (!Object.keys(payload).length) { onClose(); return; }
        patch(payload, true);
    };
    const result = call ? (call.result || 'other') : null;
    return (
        <div className="mb-3 rounded-2xl bg-white p-3 ring-1 ring-blue-200">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px]">
                <Phone size={14} className="text-slate-500" />
                <span className="font-medium text-slate-900">{call ? CALL_DIRECTION_LABELS[call.direction] || 'Звонок' : 'Звонок'}</span>
                {waiting ? (
                    <span className="inline-flex items-center gap-1.5 text-slate-500"><Loader2 size={13} className="animate-spin" /> ждём исход из телефонии</span>
                ) : call ? (
                    <>
                        <Pill tone={CALL_RESULT_TONES[result]}>{CALL_RESULT_LABELS[result] || result}</Pill>
                        {call.billsec > 0 && <span className="tabular-nums text-slate-500">{fmtDuration(call.billsec)}</span>}
                    </>
                ) : (
                    <Pill tone={touch.result === 'dial' ? 'green' : 'amber'}>{TOUCH_RESULT_LABELS[touch.result]}</Pill>
                )}
                <button type="button" className={`${ICON_BTN} ml-auto`} aria-label="Закрыть" onClick={onClose}><X size={14} /></button>
            </div>
            <div className="mt-2 space-y-3">
                <div>
                    <Label>Комментарий</Label>
                    <input className={FIELD} value={comment} onChange={(e) => setComment(e.target.value)} placeholder="О чём договорились"
                           onKeyDown={(e) => { if (e.key === 'Enter') save(); }} />
                </div>
                <div>
                    <Label hint="Наступит дата — напомним в колоколе и покажем в задачах на сегодня.">Следующий контакт</Label>
                    <div className="flex flex-wrap items-center gap-1.5">
                        {[['Завтра', 1], ['Через 3 дня', 3], ['Через неделю', 7]].map(([label, days]) => (
                            <button key={label} type="button" className={TOOLBAR_BTN} onClick={() => setNext((n) => ({ ...n, date: addDays(todayIso(), days) }))}>{label}</button>
                        ))}
                        <div className="w-full sm:w-72">
                            <DateTimeField date={next.date} time={next.time} onDate={(v) => setNext((n) => ({ ...n, date: v }))} onTime={(v) => setNext((n) => ({ ...n, time: v }))} />
                        </div>
                    </div>
                </div>
                {waiting && showManual && (
                    <div>
                        <Label hint="Исход и длительность приходят из телефонии сами, если рекрутер посажен на линию удалённого КЦ. Звонок прошёл мимо неё — отметьте исход здесь.">Если телефония не увидела звонок</Label>
                        <IosSegmented value="" onChange={(value) => patch({ result: value }, false)} ariaLabel="Исход звонка" size="xs"
                                      options={[{ value: 'dial', label: 'Дозвон' }, { value: 'no_answer', label: 'Недозвон' }]} />
                    </div>
                )}
            </div>
            <div className="mt-3 flex justify-end gap-2">
                <button type="button" className={iosBtnSecondary} onClick={onClose} disabled={saving}>Закрыть</button>
                <button type="button" className={iosBtnPrimary} onClick={save} disabled={saving}>Сохранить</button>
            </div>
        </div>
    );
};

const EditDialog = ({ open, onClose, api, toast, card, boot, onDone }) => {
    const [form, setForm] = useState({});
    const [saving, setSaving] = useState(false);
    useEffect(() => {
        if (!open || !card) return;
        const next = splitDateTime(card.next_contact_at);
        setForm({ full_name: card.full_name || '', whatsapp: card.whatsapp || '', city: card.city || '',
            vacancy_id: card.vacancy_id ? String(card.vacancy_id) : '', referred_by: card.referred_by || '', comment: card.comment || '',
            next_date: next.date, next_time: next.time || '10:00', birth: card.birth_date ? fullDate(card.birth_date) : '' });
    }, [open, card]);
    // Дата рождения — поле сервера с шагом «ФИО и дата рождения стажёра»; до него её не показываем и не шлём.
    const withBirth = traineeStepReady(boot);
    const set = (key) => (value) => setForm((prev) => ({ ...prev, [key]: value?.target ? value.target.value : value }));
    const vacancies = (boot.dictionaries?.vacancies || []).filter((v) => v.is_active !== false || String(v.id) === form.vacancy_id);
    const submit = async () => {
        // Дата рождения набрана не до конца или неверна — не шлём: сервер стёр бы её или отказал без подсказки у поля.
        const birthIssue = withBirth && form.birth ? (birthDateIso(form.birth) ? birthDateProblem(form.birth) : 'Дата рождения набрана не до конца') : '';
        if (birthIssue) { toast(birthIssue, 'error'); return; }
        setSaving(true);
        try {
            const payload = { full_name: form.full_name, whatsapp: form.whatsapp || null, city: form.city || null,
                vacancy_id: form.vacancy_id ? Number(form.vacancy_id) : null, referred_by: form.referred_by || null, comment: form.comment || null,
                next_contact_at: form.next_date ? joinDateTime(form.next_date, form.next_time) : null };
            if (withBirth) payload.birth_date = birthDateIso(form.birth) || null;
            await api.patch(`/cards/${card.id}`, payload);
            onDone();
            onClose();
        } catch (error) {
            toast(errorOf(error, 'Не сохранилось'), 'error');
        } finally {
            setSaving(false);
        }
    };
    return (
        <IosModal open={open} onClose={onClose} title="Изменить карточку"
                  footer={(
                      <div className="flex justify-end gap-2">
                          <button type="button" className={iosBtnSecondary} onClick={onClose}>Отмена</button>
                          <button type="button" className={iosBtnPrimary} onClick={submit} disabled={saving}>Сохранить</button>
                      </div>
                  )}>
            <div className="grid gap-3 sm:grid-cols-2">
                <div className="sm:col-span-2"><Label>ФИО</Label><input className={FIELD} value={form.full_name || ''} onChange={set('full_name')} /></div>
                {withBirth && (
                    <div>
                        <Label htmlFor="hiring-edit-birth">Дата рождения</Label>
                        <BirthDateField id="hiring-edit-birth" value={form.birth} onChange={set('birth')} />
                    </div>
                )}
                <div><Label>Город</Label><input className={FIELD} value={form.city || ''} onChange={set('city')} /></div>
                <div><Label>WhatsApp</Label><input className={FIELD} value={form.whatsapp || ''} onChange={set('whatsapp')} placeholder="если отличается" inputMode="tel" /></div>
                <div>
                    <Label>Вакансия</Label>
                    <CustomSelect variant="ios" value={form.vacancy_id || ''} onChange={set('vacancy_id')} placeholder="Не указана"
                                  options={[{ value: '', label: 'Не указана' }, ...vacancies.map((v) => ({ value: String(v.id), label: v.name }))]} />
                </div>
                <div className={withBirth ? 'sm:col-span-2' : undefined}>
                    <Label>Кто привёл</Label><input className={FIELD} value={form.referred_by || ''} onChange={set('referred_by')} />
                </div>
                <div className="sm:col-span-2">
                    <Label>Следующий контакт</Label>
                    <DateTimeField date={form.next_date} time={form.next_time} onDate={set('next_date')} onTime={set('next_time')} />
                </div>
                <div className="sm:col-span-2"><Label>Комментарий</Label><textarea className={`${FIELD} min-h-[72px]`} value={form.comment || ''} onChange={set('comment')} /></div>
            </div>
        </IosModal>
    );
};

/* Причина переноса — сегментами, как «Инициатор» в окне отказа: на широком экране одной строкой (длинная подпись берёт
   свою ширину), на узком — в две строки. */
const ReasonChoice = ({ value, options, onChange }) => (
    <div role="radiogroup" aria-label="Причина переноса" className="grid grid-cols-2 gap-[3px] rounded-[10px] bg-slate-100 p-[3px] sm:flex">
        {options.map((option) => {
            const active = option.code === value;
            return (
                <button key={option.code} type="button" role="radio" aria-checked={active} onClick={() => onChange(option.code)}
                        className={`whitespace-nowrap rounded-[8px] px-2 py-[5px] text-[12.5px] font-medium transition active:scale-[0.98] sm:flex-1 sm:px-3 ${active
                            ? 'bg-white text-slate-900 shadow-[0_1px_3px_rgba(15,23,42,0.10)]' : 'text-slate-500 hover:text-slate-800'}`}>
                    {option.label}
                </button>
            );
        })}
    </div>
);

const RESCHEDULED_TEXT = { invited_office: 'Визит перенесён на', online_interview: 'Собеседование перенесено на',
    invited_training: 'Обучение перенесено на' };
const RESCHEDULE_FIELD = { invited_office: 'Новые дата и время визита', online_interview: 'Новые дата и время собеседования',
    invited_training: 'Новая дата обучения', first: 'Дата и время' };

/* Перенос даты приглашения (владелец 24.11.2026: «менять дату приглашения с указанием причины в категориях — форс-мажор,
   поменялись планы, учёба, другое с комментом»; HR-6: «кандидат перенёс обучение — просто изменить дату в карточке, без
   нового приглашения»). Визиту — новые дата и время. Обучению — группа и дата (владелец 05.12.2026: «при переносе
   кандидата хотелось бы иметь возможность открыть доступные группы и самостоятельно выбрать нужную дату, время и
   направление, в которое мы его перезаписываем»): другая группа — кандидат переходит в неё со старта группы (дату можно
   поправить), своя группа — меняется только его дата. Сервер без переноса в группу (портал выходит раньше сервера) —
   только дата, как раньше. Прежняя дата, новая и причина ложатся строкой в ленту карточки. */
const RescheduleDialog = ({ open, onClose, api, toast, card, boot, onDone }) => {
    // Что переносят: визит в офис, собеседование онлайн (ему время назначают и после приглашения — без причины) или обучение.
    const kind = rescheduleKind(card);
    const office = kind.timed;
    const { current } = kind;
    const withGroups = kind.stage === 'invited_training' && rescheduleGroupReady(boot);
    const picker = usePickGroups(api, boot, open && withGroups);
    const [form, setForm] = useState({ date: '', time: '10:00', reason: '', comment: '', group_id: '' });
    const [saving, setSaving] = useState(false);
    useEffect(() => {
        if (!open) return;
        const was = splitDateTime(current);
        setForm({ date: was.date, time: was.time && was.time !== '00:00' ? was.time : '10:00', reason: '', comment: '',
                  group_id: withGroups ? kind.group : '' });
    }, [open, current, withGroups, kind.group]);
    const reasons = boot.meta?.reschedule_reasons || [];
    const needsComment = Boolean(reasons.find((reason) => reason.code === form.reason)?.needs_comment);
    const set = (key) => (value) => setForm((prev) => ({ ...prev, [key]: value?.target ? value.target.value : value }));
    const groupOf = (id) => (picker.groups || []).find((group) => String(group.id) === String(id));
    // Выбрали группу — дата становится её стартом; вернулись к своей — прежней датой кандидата.
    const pickGroup = (id) => setForm((prev) => ({
        ...prev, group_id: String(id),
        date: String(id) === kind.group ? String(current).slice(0, 10) : String(groupOf(id)?.start_date || prev.date).slice(0, 10),
    }));
    const moving = withGroups && Boolean(form.group_id) && form.group_id !== kind.group;
    const submit = async () => {
        const problem = rescheduleProblem(form, kind, reasons);
        if (problem) return toast(problem, 'error');
        setSaving(true);
        const body = rescheduleBody(form, kind);
        try {
            await api.post(`/cards/${card.id}/reschedule`, body);
            toast(kind.first ? `Собеседование онлайн — ${longTime(body.when)}`
                : moving ? `Обучение перенесено: «${groupOf(form.group_id)?.name || 'новая группа'}», ${longTime(body.when)}`
                    : `${RESCHEDULED_TEXT[kind.stage]} ${longTime(body.when)}`, 'success');
            onDone();
            onClose();
        } catch (error) {
            toast(errorOf(error, 'Дата не перенесена'), 'error');
            // Последнее место в выбранной группе заняли, пока окно было открыто: она гаснет, выбор — снова своя группа.
            if (codeOf(error) === 'HIRING_GROUP_FULL') {
                picker.markFull(body.group_id);
                pickGroup(kind.group);
                picker.reload();
            }
        } finally {
            setSaving(false);
        }
        return undefined;
    };
    return (
        <IosModal open={open} onClose={onClose} title={kind.first ? 'Время собеседования онлайн' : rescheduleLabel(card)}
                  subtitle={current ? `Сейчас: ${longTime(current)}${office ? '' : card?.group_name ? ` · ${card.group_name}` : ''}` : ''}
                  maxWidth={withGroups ? GROUP_MODAL_WIDTH : undefined}
                  footer={(
                      <div className="flex justify-end gap-2">
                          <button type="button" className={iosBtnSecondary} onClick={onClose}>Отмена</button>
                          <button type="button" className={iosBtnPrimary} onClick={submit} disabled={saving}>{kind.first ? 'Назначить' : 'Перенести'}</button>
                      </div>
                  )}>
            <div className="space-y-3">
                {withGroups && (
                    <div>
                        <Label required hint="Группа задаёт день, время и направление обучения. Кандидат переходит в выбранную группу — его увидит в журнале её тренер. Справа — сколько ещё кандидатов в неё войдёт; полную выбрать нельзя.">
                            Группа
                        </Label>
                        <GroupChoice picker={picker} value={form.group_id} onChange={pickGroup} currentId={kind.group} card={card} />
                    </div>
                )}
                <div>
                    <Label required hint={kind.first ? 'В назначенное время придёт уведомление.'
                        : office ? undefined
                            : withGroups ? 'По умолчанию — старт выбранной группы. Другую дату ставят, если кандидат придёт позже старта.'
                                : 'Кандидат остаётся в своей группе — меняется только его дата.'}>
                        {withGroups ? 'Дата обучения' : RESCHEDULE_FIELD[kind.first ? 'first' : kind.stage]}
                    </Label>
                    {office ? <DateTimeField date={form.date} time={form.time} onDate={set('date')} onTime={set('time')} />
                        : <IosDatePicker value={form.date} onChange={set('date')} triggerClassName={DATE_TRIGGER} ariaLabel="Дата обучения" />}
                </div>
                {/* Назначить время собеседованию онлайн — ещё не перенос: причина не нужна. */}
                {!kind.first && (
                    <>
                        <div>
                            <Label required>Причина</Label>
                            <ReasonChoice value={form.reason} options={reasons} onChange={set('reason')} />
                        </div>
                        <div>
                            <Label required={needsComment}>Комментарий</Label>
                            <textarea className={`${FIELD} min-h-[72px]`} value={form.comment} onChange={set('comment')}
                                      placeholder={needsComment ? 'Что случилось' : 'Если нужно'} />
                        </div>
                    </>
                )}
            </div>
        </IosModal>
    );
};

const ReassignDialog = ({ open, onClose, api, toast, card, boot, onDone }) => {
    const [recruiterId, setRecruiterId] = useState('');
    const [comment, setComment] = useState('');
    const [saving, setSaving] = useState(false);
    useEffect(() => { if (open) { setRecruiterId(''); setComment(''); } }, [open]);
    const submit = async (toPool) => {
        if (!comment.trim()) return toast('Укажите причину', 'error');
        if (!toPool && !recruiterId) return toast('Выберите рекрутера', 'error');
        setSaving(true);
        try {
            await api.post(`/cards/${card.id}/reassign`, { recruiter_id: toPool ? null : Number(recruiterId), comment });
            toast(toPool ? 'Карточка возвращена в пул' : 'Карточка переназначена', 'success');
            onDone();
            onClose();
        } catch (error) {
            toast(errorOf(error, 'Не удалось'), 'error');
        } finally {
            setSaving(false);
        }
        return undefined;
    };
    const canReturn = ['in_work', 'invited_office', 'online_interview', 'invited_training'].includes(card?.stage);
    return (
        <IosModal open={open} onClose={onClose} title="Переназначить" subtitle="История закреплений сохраняется, причина — обязательна"
                  footer={(
                      <div className="flex flex-wrap justify-end gap-2">
                          {canReturn && <button type="button" className={iosBtnSecondary} onClick={() => submit(true)} disabled={saving}>Вернуть в пул</button>}
                          <button type="button" className={iosBtnPrimary} onClick={() => submit(false)} disabled={saving}>Переназначить</button>
                      </div>
                  )}>
            <div className="space-y-3">
                <div>
                    <Label>Новый рекрутер</Label>
                    <CustomSelect variant="ios" value={recruiterId} onChange={setRecruiterId} placeholder="Выберите рекрутера" searchable
                                  options={(boot.dictionaries?.recruiters || []).filter((r) => r.id !== card?.recruiter_id).map((r) => ({ value: String(r.id), label: r.name }))} />
                </div>
                <div>
                    <Label required>Причина</Label>
                    <textarea className={`${FIELD} min-h-[64px]`} value={comment} onChange={(e) => setComment(e.target.value)} />
                </div>
            </div>
        </IosModal>
    );
};

/* Звонок из телефонии в ленте — как в журнале «Удаленного КЦ»: направление, исход, длительность,
   линия, запись по нажатию (ссылка у Binotel живёт около часа, поэтому спрашивается на клик). */
const CallRow = ({ item, call, api }) => {
    const [rec, setRec] = useState({});
    const load = async () => {
        setRec({ loading: true });
        try {
            const { data } = await api.get(`/calls/${call.id}/recording`);
            setRec({ url: data.url });
        } catch (error) {
            setRec({ error: errorOf(error, 'АТС не отдала запись') });
        }
    };
    const result = call.result || 'other';
    return (
        <div className="text-[13px] text-slate-800">
            <div className="flex flex-wrap items-center gap-x-1.5 gap-y-1">
                <span className="font-medium">{CALL_DIRECTION_LABELS[call.direction] || 'Звонок'}</span>
                <Pill tone={CALL_RESULT_TONES[result]}>{CALL_RESULT_LABELS[result] || result}</Pill>
                {call.billsec > 0 && <span className="tabular-nums text-slate-500">{fmtDuration(call.billsec)}</span>}
                <span className="text-slate-400">· линия {call.internal_number}{item.author ? ` · ${item.author}` : ''}</span>
            </div>
            {item.body && item.body.split('\n').slice(1).join('\n') && (
                <div className="whitespace-pre-wrap text-slate-600">{item.body.split('\n').slice(1).join('\n')}</div>
            )}
            {call.recording === 'available' && (
                <div className="mt-1.5">
                    {rec.url ? (
                        <audio controls autoPlay preload="auto" src={rec.url} className="h-9 w-full max-w-md" aria-label="Запись разговора" />
                    ) : (
                        <button type="button" onClick={load} disabled={rec.loading}
                                className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-3 py-1.5 text-[12.5px] font-medium text-slate-700 transition hover:bg-slate-200 active:scale-[0.98] disabled:opacity-60">
                            {rec.loading ? <Loader2 size={12} className="animate-spin" /> : <Play size={12} className="fill-current" />}
                            {rec.loading ? 'Запрашиваем у АТС…' : 'Прослушать запись'}
                        </button>
                    )}
                    {rec.error && <div className="mt-1 text-[12px] text-rose-600">{rec.error}</div>}
                </div>
            )}
        </div>
    );
};

/* Значок события ленты — серый, чтобы лента читалась с одного взгляда: звонок (и куда он
   прошёл), переписка, комментарий, повторный отклик. Цвет остаётся за исходом. */
const timelineIcon = (item, call) => {
    if (item.kind === 'call') {
        if (call) return call.direction === 'in' ? PhoneIncoming : (call.result === 'answered' ? PhoneOutgoing : PhoneMissed);
        return item.result === 'no_answer' ? PhoneMissed : PhoneOutgoing;
    }
    if (item.kind === 'whatsapp') return MessageCircle;
    if (item.kind === 'comment') return MessageSquareText;
    if (item.kind === 'repeat_response') return Repeat;
    if (item.kind === 'system' && item.result === 'rescheduled') return CalendarClock;
    return Info;
};

const SMALL_BTN = 'inline-flex h-7 items-center rounded-lg bg-white px-2.5 text-[12px] font-medium text-slate-700 ring-1 ring-slate-200/70 transition hover:bg-slate-50 active:scale-[0.98]';
// Действие в ряду переходов карточки, не переход (перенос даты), — тем же видом, что шаг вперёд.
const STEP_BTN = 'inline-flex h-8 items-center gap-1 rounded-xl bg-white px-3 text-[12.5px] font-medium text-slate-700 ring-1 ring-slate-200/70 transition hover:bg-slate-50 active:scale-[0.98]';
// Завершающий переход («Отказ», «Отсев») — в конце ряда и красным контуром.
const isClosingStep = (target) => FINAL_STAGES.includes(target) && target !== 'hired';

/* Лента касаний: свежие сверху. Звонок без исхода ждёт телефонию; если звонок прошёл мимо неё,
   закреплённый рекрутер ставит исход прямо в строке. */
const Timeline = ({ touches, calls = [], api, canEdit, onSetResult }) => {
    const callsByTouch = useMemo(() => Object.fromEntries(calls.filter((c) => c.touch_id).map((c) => [c.touch_id, c])), [calls]);
    const items = useMemo(() => [...touches].sort((a, b) => (a.at < b.at ? 1 : a.at > b.at ? -1 : b.id - a.id)), [touches]);
    if (!items.length) return <div className="py-4 text-center text-[12.5px] text-slate-500">Касаний пока нет</div>;
    return (
        <ul className="divide-y divide-slate-200/70">
            {items.map((item) => {
                const call = item.kind === 'call' ? callsByTouch[item.id] : null;
                const pending = item.kind === 'call' && !call && !item.result;
                const Icon = timelineIcon(item, call);
                return (
                    <li key={item.id} className="flex gap-3 py-2">
                        <span className="w-[88px] shrink-0 text-[12px] tabular-nums text-slate-400">{shortTime(item.at)}</span>
                        <span className="mt-px grid h-5 w-5 shrink-0 place-items-center rounded-full bg-white text-slate-400 ring-1 ring-slate-200/70">
                            <Icon size={11} strokeWidth={2.25} />
                        </span>
                        <div className="min-w-0 grow">
                            {call ? <CallRow item={item} call={call} api={api} /> : (
                                <div className="text-[13px] text-slate-800">
                                    <span className="font-medium">
                                        {(item.kind === 'system' && SYSTEM_TOUCH_LABELS[item.result]) || TOUCH_LABELS[item.kind] || item.kind}
                                    </span>
                                    {item.kind === 'call' && item.result ? <Pill tone={item.result === 'dial' ? 'green' : 'amber'} className="ml-1.5">{TOUCH_RESULT_LABELS[item.result]}</Pill> : null}
                                    {pending && <Pill className="ml-1.5">ждём исход из телефонии</Pill>}
                                    {item.author_name ? <span className="text-slate-400"> · {item.author_name}</span> : null}
                                    {item.body && <div className="whitespace-pre-wrap text-slate-600">{item.body}</div>}
                                    {pending && canEdit && (
                                        <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-[12px] text-slate-500">
                                            <span>Звонок прошёл мимо телефонии — исход:</span>
                                            <button type="button" className={SMALL_BTN} onClick={() => onSetResult(item.id, 'dial')}>Дозвон</button>
                                            <button type="button" className={SMALL_BTN} onClick={() => onSetResult(item.id, 'no_answer')}>Недозвон</button>
                                        </div>
                                    )}
                                </div>
                            )}
                        </div>
                    </li>
                );
            })}
        </ul>
    );
};

const INTERVIEW_KIND_LABELS = { office: 'В офисе', online: 'Онлайн' };

/* Вкладка «История»: входы в этапы и закрепления — то, что в ленте касаний только мешало бы; собеседования карточки с
   итогами (и прошлых кругов) — отдельным списком, когда они были. */
const StageHistory = ({ stages, assignments, interviews = [] }) => (
    <div className="grid gap-4 md:grid-cols-2">
        {interviews.length > 0 && (
            <div className="md:col-span-2">
                <Section title="Собеседования">
                    <ul className="divide-y divide-slate-200/70">
                        {[...interviews].reverse().map((row) => (
                            <li key={row.id} className="flex gap-3 py-2 text-[13px]">
                                <span className="w-[88px] shrink-0 text-[12px] tabular-nums text-slate-400">{shortTime(row.held_at)}</span>
                                <div className="min-w-0 text-slate-700">
                                    <span className="font-medium">{INTERVIEW_KIND_LABELS[row.kind] || row.kind}</span>
                                    {row.recruiter_name ? <span className="text-slate-400"> · {row.recruiter_name}</span> : null}
                                    {row.result
                                        ? <div className="whitespace-pre-wrap break-words text-slate-600">{row.result}</div>
                                        : <div className="text-slate-400">итог не записан</div>}
                                </div>
                            </li>
                        ))}
                    </ul>
                </Section>
            </div>
        )}
        <Section title="Этапы">
            {stages.length === 0 ? <div className="py-3 text-center text-[12.5px] text-slate-500">Переходов ещё не было</div> : (
                <ul className="divide-y divide-slate-200/70">
                    {[...stages].reverse().map((row) => (
                        <li key={row.id} className="flex gap-3 py-2 text-[13px]">
                            <span className="w-[88px] shrink-0 text-[12px] tabular-nums text-slate-400">{shortTime(row.entered_at)}</span>
                            <div className="min-w-0 text-slate-700">
                                <span className="font-medium">{STAGE_LABELS[row.stage]}</span>
                                {row.substage ? ` · ${SUBSTAGE_LABELS[row.substage]}` : ''}
                                {row.by_user_name ? <span className="text-slate-400"> · {row.by_user_name}</span> : null}
                            </div>
                        </li>
                    ))}
                </ul>
            )}
        </Section>
        <Section title="Закрепления">
            {assignments.length === 0 ? <div className="py-3 text-center text-[12.5px] text-slate-500">Карточку ещё не брали в работу</div> : (
                <ul className="divide-y divide-slate-200/70">
                    {[...assignments].reverse().map((row) => (
                        <li key={row.id} className="flex gap-3 py-2 text-[13px]">
                            <span className="w-[88px] shrink-0 text-[12px] tabular-nums text-slate-400">{shortTime(row.assigned_at)}</span>
                            <div className="min-w-0 text-slate-700">
                                <span className="font-medium">{ASSIGNMENT_LABELS[row.reason] || row.reason}</span>
                                {row.recruiter_name ? ` · ${row.recruiter_name}` : ''}
                                {row.comment ? <div className="text-slate-500">{row.comment}</div> : null}
                            </div>
                        </li>
                    ))}
                </ul>
            )}
        </Section>
    </div>
);

/* Логин и пароль стажёрской учётки. Пароль портал не хранит в открытом виде, поэтому показывает его один раз: когда
   учётка создана переводом на обучение и после «Новый пароль». */
const CredentialsDialog = ({ issued, onClose, toast }) => {
    // Пока окно уходит с экрана, в нём остаются прежние логин и пароль, а не пустые строки.
    const last = useRef(issued);
    if (issued) last.current = issued;
    const shown = issued || last.current;
    const copy = async () => {
        const copied = await copyText(credentialsText(shown));
        toast(copied ? 'Логин и пароль скопированы' : 'Скопировать не получилось — выделите текст', copied ? 'success' : 'error');
    };
    return (
        <IosModal open={Boolean(issued)} onClose={onClose} title="Учётка стажёра" maxWidth="max-w-md"
                  subtitle="Пароль показывается один раз"
                  footer={(
                      <div className="flex justify-end gap-2">
                          <button type="button" className={iosBtnSecondary} onClick={onClose}>Закрыть</button>
                          <button type="button" className={iosBtnPrimary} onClick={copy}>Скопировать</button>
                      </div>
                  )}>
            <div className="rounded-2xl bg-slate-50 px-4 py-2 ring-1 ring-slate-200/60">
                <InfoRow label="Логин"><span className="select-all break-all font-mono text-[14px]">{shown?.login}</span></InfoRow>
                <InfoRow label="Пароль"><span className="select-all break-all font-mono text-[14px]">{shown?.password}</span></InfoRow>
            </div>
        </IosModal>
    );
};

/* Статус связи — кнопки одним контролом, как «Причина» в окне переноса: на широком экране строкой, на телефоне —
   столбиком (подписи длинные). Выбранный — белым, без цвета: цвет статуса несёт плашка в шапке карточки. */
const StatusChoice = ({ value, options, onChange, disabled }) => (
    <div role="radiogroup" aria-label="Связь с кандидатом" className="grid grid-cols-1 gap-[3px] rounded-[10px] bg-slate-100 p-[3px] sm:flex">
        {options.map((option) => {
            const active = option.value === value;
            return (
                <button key={option.value} type="button" role="radio" aria-checked={active} disabled={disabled}
                        onClick={() => { if (!active) onChange(option.value); }}
                        className={`whitespace-nowrap rounded-[8px] px-3 py-[6px] text-[13px] font-medium transition active:scale-[0.98] sm:flex-1 ${active
                            ? 'bg-white text-slate-900 shadow-[0_1px_3px_rgba(15,23,42,0.10)]' : 'text-slate-500 hover:text-slate-800'}`}>
                    {option.label}
                </button>
            );
        })}
    </div>
);

// Меню строки «Учётка» — кнопка в высоту строки, чтобы строка не раздвигалась.
const ACCOUNT_MENU_BTN = 'grid h-6 w-6 place-items-center rounded-full text-slate-400 transition hover:bg-slate-200/70 hover:text-slate-700 active:scale-95';
const FLOW_CLOSE_BTN = 'inline-flex h-9 shrink-0 items-center justify-center gap-1.5 rounded-xl bg-white px-3.5 text-[13px] font-medium '
    + 'text-rose-700 ring-1 ring-rose-200 transition hover:bg-rose-50 active:scale-[0.98] disabled:opacity-50';
const FLOW_QUIET_BTN = 'inline-flex h-9 shrink-0 items-center gap-1.5 rounded-xl px-2.5 text-[12.5px] font-medium text-slate-500 '
    + 'transition hover:bg-slate-100 hover:text-slate-700 active:scale-[0.98] disabled:opacity-50';
const RESULT_MAX = 4000;

/* Шаг цепочки карточки (схема владельца 04.12.2026: «в карточках построить правильную последовательность нажиманий
   кнопок»): что сейчас делать с кандидатом. «В работе» — статус связи, после дозвона или переписки — «Пригласить в офис»
   и «Собеседование онлайн»; в офисе — «Пришел / Перенести визит / Не пришел»; после «Пришел» и после собеседования
   онлайн — итог, и только потом «Пригласить на обучение» — или «Думает», если кандидат ещё не решил (владелец
   07.12.2026). «Отказ» (на обучении и на линии — «Отсев») — справа на каждом
   шаге. Какие кнопки и в каком порядке — cardFlow (hiringMeta, проверен node-тестом); здесь — их вид и поле итога. */
const FlowSteps = ({ card, flow, meta, onStatus, onMove, onAct, onResult }) => {
    const [writing, setWriting] = useState(false);
    const [text, setText] = useState('');
    const [saving, setSaving] = useState(false);
    const result = String(card.interview_result || '');
    // Поле итога открыто, пока итога нет после «Пришел», и по кнопкам «Написать итог» и «Изменить».
    const editorOpen = flow.step === 'write_result' || writing;
    useEffect(() => { setWriting(false); setText(''); }, [card.id, card.stage, card.substage]);
    // Курсор в поле итога — когда поле открыли сами: кнопкой («Написать итог», «Изменить») или отметкой «Пришел» в
    // открытой карточке. Карточка, открытая уже с ожидающим итогом, клавиатуру телефона сама не поднимает.
    const fieldRef = useRef(null);
    const shown = useRef({ id: card.id, step: flow.step });
    useEffect(() => {
        const before = shown.current;
        shown.current = { id: card.id, step: flow.step };
        if (before.id === card.id && before.step !== flow.step && flow.step === 'write_result') fieldRef.current?.focus();
    }, [card.id, flow.step]);
    const openEditor = () => { setText(result); setWriting(true); };
    // Нажатый статус связи выделяется сразу, не дожидаясь ответа сервера; не записался — выделение возвращается.
    const [picked, setPicked] = useState(null);
    useEffect(() => { setPicked(null); }, [card.id, card.stage, card.substage]);
    const pickStatus = async (value) => {
        setPicked(value);
        if (!(await onStatus(value))) setPicked(null);
    };
    const save = async () => {
        if (!text.trim() || saving) return;
        setSaving(true);
        try {
            await onResult(text.trim());
            setWriting(false);
            setText('');
        } catch (error) {
            // Ошибку показала карточка; написанное остаётся в поле.
        } finally {
            setSaving(false);
        }
    };
    const run = (action) => {
        if (action.move) return onMove(action.move);
        if (action.act === 'result') return openEditor();
        return onAct(action.act);
    };
    const headline = flowHeadline(card, flow, { noResponseHours: meta?.no_response_hours });
    // Пока пишут итог, кнопок шага нет — только тихие (снять ошибочный «Пришел») и «Отказ».
    const actions = (flow.actions || []).filter((action) => !editorOpen || action.quiet);
    if (!flow.step && !actions.length && !flow.closing) return null;
    // Шаг без кнопок (ждём ответа кандидата, кандидат на линии): строка о состоянии встаёт на их место, в ряд с «Отказом».
    const inline = Boolean(headline) && !editorOpen && (flow.actions || []).length === 0 && flow.step !== 'result';
    const quietLine = flow.step === 'no_response';
    const canWrite = editorOpen && flow.editable !== false;
    return (
        <section className="space-y-2.5 rounded-2xl bg-slate-50 px-4 py-3 ring-1 ring-slate-200/60">
            {(flow.statuses || []).length > 0 && (
                <div>
                    <Label hint="Звонок с линии и сообщение из «Чатов» ставят статус сами. Отметьте его здесь, если связались иначе — например, с личного телефона.">
                        Связь с кандидатом
                    </Label>
                    <StatusChoice value={picked ?? (card.substage || '')} options={flow.statuses} onChange={pickStatus} />
                </div>
            )}
            {flow.step === 'result' ? (
                <div>
                    <div className="flex min-h-[28px] items-center justify-between gap-2">
                        <span className="text-[12px] font-medium text-slate-500">{headline}</span>
                        {flow.editable && !editorOpen && (
                            <button type="button" className={`${FLOW_QUIET_BTN} -mr-2 h-7`} onClick={openEditor}><Pencil size={12} /> Изменить</button>
                        )}
                    </div>
                    {!editorOpen && <div className="whitespace-pre-wrap break-words text-[13.5px] leading-snug text-slate-900">{result}</div>}
                </div>
            ) : headline && !inline ? (
                <div className={`text-[13px] leading-snug ${quietLine ? 'text-slate-500' : 'font-medium text-slate-900'}`}>{headline}</div>
            ) : null}
            {canWrite && (
                <textarea ref={fieldRef} className={`${FIELD} min-h-[76px]`} value={text} maxLength={RESULT_MAX} autoFocus={writing}
                          aria-label="Итог собеседования" placeholder="Как прошло собеседование, что решили"
                          onChange={(event) => setText(event.target.value)} />
            )}
            {(actions.length > 0 || flow.closing || inline || canWrite) && (
                <div className="flex flex-wrap items-center gap-2">
                    {inline && <span className="min-w-0 grow basis-0 text-[13px] leading-snug text-slate-500">{headline}</span>}
                    {/* Пишут итог — в ряду кнопок шага «Сохранить итог» (и «Отмена», если поле открыли кнопкой). */}
                    {canWrite && (
                        <button type="button" className={TOOLBAR_BTN_PRIMARY} onClick={save} disabled={saving || !text.trim()}>Сохранить итог</button>
                    )}
                    {canWrite && writing && (
                        <button type="button" className={TOOLBAR_BTN} onClick={() => setWriting(false)} disabled={saving}>Отмена</button>
                    )}
                    {actions.map((action) => (
                        <button key={action.key} type="button" onClick={() => run(action)} title={action.hint}
                                className={action.quiet ? FLOW_QUIET_BTN : action.primary ? TOOLBAR_BTN_PRIMARY : TOOLBAR_BTN}>
                            {action.act === 'reschedule' && <CalendarClock size={14} className="opacity-70" />}
                            {action.label}
                        </button>
                    ))}
                    {flow.closing && (
                        <button type="button" className={`${FLOW_CLOSE_BTN} ml-auto`} onClick={() => onMove(flow.closing)}>
                            {STAGE_LABELS[flow.closing]}
                        </button>
                    )}
                </div>
            )}
        </section>
    );
};

const CardSheet = ({
    api, toast, boot, reloadBoot, caps, cardId, onClose, onChanged, onOpenChat, initialMove = null, onMoveConsumed, initialCall = false,
    onCallConsumed, initialReschedule = false, onRescheduleConsumed,
}) => {
    const [data, setData] = useState(null);
    const [error, setError] = useState('');
    const [tab, setTab] = useState('card');
    const [move, setMove] = useState(null);
    const [rescheduling, setRescheduling] = useState(false);
    const [editing, setEditing] = useState(false);
    // Тренер меняет ФИО стажёра своей группы (владелец 07.12.2026) и его вакансию (17.12.2026).
    const [renaming, setRenaming] = useState(false);
    const [rehiring, setRehiring] = useState(false);
    const [reassigning, setReassigning] = useState(false);
    const [cancelling, setCancelling] = useState(false);
    const [comment, setComment] = useState('');
    const [savingComment, setSavingComment] = useState(false);
    // Касание звонка, с которым рекрутер работает сейчас (панель в ленте).
    const [activeCallId, setActiveCallId] = useState(null);

    // Ответ по карточке, которую уже закрыли или сменили другой, отбрасывается: иначе лист показал бы чужие данные, а перенос
    // даты или звонок, открытые с доски, ушли бы в чужую карточку (разбор 24.11.2026).
    const shownCardId = useRef(cardId);
    shownCardId.current = cardId;
    const load = useCallback(() => {
        if (!cardId) return undefined;
        return api.get(`/cards/${cardId}`)
            .then(({ data: payload }) => {
                if (shownCardId.current !== cardId) return;
                setData(payload);
                setError('');
            })
            .catch((requestError) => { if (shownCardId.current === cardId) setError(errorOf(requestError, 'Карточка не открылась')); });
    }, [api, cardId]);

    useEffect(() => {
        // Новая карточка — чистое окно: вкладка, черновик комментария, дата смены и открытые диалоги
        // прошлой карточки не должны переехать в следующую (окно смонтировано всегда).
        setData(null);
        setError('');
        setTab('card');
        setMove(null);
        setRescheduling(false);
        setComment('');
        setEditing(false);
        setRehiring(false);
        setReassigning(false);
        setCancelling(false);
        setActiveCallId(null);
        if (cardId) load();
    }, [cardId, load]);

    useEffect(() => {
        if (initialMove && data?.card) { setMove(initialMove); onMoveConsumed?.(); }
    }, [initialMove, data?.card, onMoveConsumed]);

    const changed = useCallback(() => { load(); onChanged(); }, [load, onChanged]);

    const card = data?.card;
    const actor = data?.actor || [];
    const isOwnerOrLead = actor.includes('owner') || actor.includes('lead');
    // Тренеру группы — только ФИО стажёра, если сервер это умеет; закреплённый рекрутер и руководитель правят всю карточку.
    const trainerRenames = Boolean(card) && !isOwnerOrLead && actor.includes('trainer') && TRAINEE_STAGES.includes(card.stage)
        && traineeRenameReady(boot);
    const renameTrainee = async (name) => {
        try {
            await api.put(`/cards/${card.id}/name`, { full_name: name });
            toast('ФИО сохранено', 'success');
            changed();
        } catch (requestError) {
            toast(errorOf(requestError, 'ФИО не сохранено'), 'error');
            throw requestError;
        }
    };
    // Вакансия стажёра — прямо у строки «Вакансия»: тренеру группы, закреплённому рекрутеру и руководителю.
    const vacancyEditable = Boolean(card) && traineeVacancyReady(boot) && VACANCY_STAGES.includes(card.stage) && !card.is_closed
        && (isOwnerOrLead || actor.includes('trainer'));
    const changeVacancy = async (vacancyId) => {
        try {
            await api.put(`/cards/${card.id}/vacancy`, { vacancy_id: vacancyId });
            toast('Вакансия изменена', 'success');
            changed();
        } catch (requestError) {
            toast(errorOf(requestError, 'Вакансия не изменена'), 'error');
            throw requestError;
        }
    };
    // Тренер читает всю воронку (владелец 19.11.2026): в чужой карточке — только просмотр, без комментария и пересчёта смен.
    const readOnly = Boolean(data?.read_only);
    const canMoveTo = (target) => {
        if (!card) return false;
        if (!(card.targets || []).includes(target)) return false;
        // Из «Не отвечает звонок/чат» снова в работу — закреплённый рекрутер (владелец 20.11.2026), из «Отказа» и «Отсева» —
        // повторная активация руководителем.
        if (target === 'in_work') {
            if (POOL_STAGES.includes(card.stage)) return caps.take;
            return card.stage === ARCHIVE_STAGE ? isOwnerOrLead : actor.includes('lead');
        }
        if (target === 'on_training') return actor.includes('trainer') || isOwnerOrLead;
        if (target === 'on_line' || (target === 'dropped' && card.stage === 'on_training')) return actor.includes('trainer') || isOwnerOrLead;
        if (target === 'dropped' && card.stage === 'on_line') return actor.includes('dept_head') || isOwnerOrLead;
        return isOwnerOrLead;
    };
    const targets = card ? (card.targets || []).filter(canMoveTo) : [];
    const stepButton = (target) => (
        <button key={target} type="button" onClick={() => setMove(target)}
                className={`inline-flex h-8 items-center gap-1 rounded-xl px-3 text-[12.5px] font-medium ring-1 transition active:scale-[0.98] ${
                    isClosingStep(target) ? 'bg-white text-rose-700 ring-rose-200 hover:bg-rose-50'
                        : target === 'hired' ? 'bg-emerald-600 text-white ring-emerald-600 hover:bg-emerald-700'
                            : 'bg-white text-slate-700 ring-slate-200/70 hover:bg-slate-50'}`}>
            <ArrowRight size={13} className="opacity-60" /> {STAGE_LABELS[target]}
        </button>
    );
    // Перенос даты визита или обучения — с причиной (владелец 24.11.2026); с доски карточка открывается сразу с окном.
    const reschedulable = canReschedule(card, isOwnerOrLead);
    // Окно переноса и звонок с доски — только по данным той карточки, что открыли: пока они не пришли, просьба ждёт.
    const loadedHere = Boolean(data?.card) && Number(data.card.id) === Number(cardId);
    useEffect(() => {
        if (!initialReschedule || !loadedHere) return;
        onRescheduleConsumed?.();
        if (canReschedule(data.card, (data.actor || []).some((kind) => kind === 'owner' || kind === 'lead'))) setRescheduling(true);
    }, [initialReschedule, loadedHere, data, onRescheduleConsumed]);

    // Сам вызов уже ушёл в iCore Phone (кнопкой здесь или со стола/доски). В ленте появляется касание
    // «ждём исход из телефонии», а панель над лентой — для комментария и следующего контакта.
    const startCall = useCallback(async () => {
        if (!card) return;
        try {
            const { data: payload } = await api.post(`/cards/${card.id}/touches`, { kind: 'call' });
            const mine = [...(payload.touches || [])].reverse().find((t) => t.kind === 'call' && !t.result && !t.call_id);
            setActiveCallId(mine?.id || null);
            setTab('touches');
            changed();
        } catch (requestError) {
            toast(errorOf(requestError, 'Звонок не записан'), 'error');
        }
    }, [api, card, changed, toast]);
    useEffect(() => {
        if (initialCall && loadedHere) { onCallConsumed?.(); startCall(); }
    }, [initialCall, loadedHere, onCallConsumed, startCall]);

    const activeTouch = useMemo(() => (data?.touches || []).find((t) => t.id === activeCallId) || null, [data, activeCallId]);
    const activeCall = useMemo(() => (activeTouch?.call_id ? (data?.calls || []).find((c) => c.id === activeTouch.call_id) || null : null), [data, activeTouch]);
    const waitingTelephony = Boolean(activeTouch && !activeTouch.call_id && !activeTouch.result);
    // Пока ждём исход, карточка перечитывается раз в восемь секунд — не дольше пятнадцати минут.
    useEffect(() => {
        if (!waitingTelephony) return undefined;
        const startedAt = Date.now();
        const timer = setInterval(() => {
            if (Date.now() - startedAt > 15 * 60 * 1000) { clearInterval(timer); return; }
            load();
        }, 8000);
        return () => clearInterval(timer);
    }, [waitingTelephony, load]);

    const call = () => {
        if (!card?.phone) return;
        // Внешнюю схему браузер пускает только из обработчика клика; телефон должен быть запущен,
        // вход выполнен, рекрутер — на линии. Исход звонка придёт из телефонии сам.
        try {
            openICorePhoneCall(card.phone);
        } catch (requestError) {
            toast(requestError.message || 'Номер для звонка не разобран', 'error');
            return;
        }
        startCall();
    };
    // Переписка — в окне «Чаты» (карточка закрывается); касание пишет отправленное сообщение, а не нажатие.
    const whatsapp = () => { if (card?.id) onOpenChat?.(card.id); };
    const addComment = async () => {
        if (!comment.trim()) return;
        setSavingComment(true);
        try {
            await api.post(`/cards/${card.id}/touches`, { kind: 'comment', body: comment.trim() });
            setComment('');
            changed();
        } catch (requestError) {
            toast(errorOf(requestError, 'Комментарий не записан'), 'error');
        } finally {
            setSavingComment(false);
        }
    };
    const setResult = async (touchId, result) => {
        try {
            await api.patch(`/cards/${card.id}/touches/${touchId}`, { result });
            changed();
        } catch (requestError) {
            toast(errorOf(requestError, 'Исход не записан'), 'error');
        }
    };
    const setSubstage = async (substage) => {
        try {
            await api.put(`/cards/${card.id}/substage`, { substage });
            changed();
            return true;
        } catch (requestError) {
            toast(errorOf(requestError, 'Подстатус не изменён'), 'error');
            return false;
        }
    };
    const setAttestation = async (result) => {
        try {
            await api.put(`/cards/${card.id}/attestation`, { result });
            changed();
        } catch (requestError) {
            toast(errorOf(requestError, 'Отметка аттестации не сохранилась'), 'error');
        }
    };
    // Цепочка кнопок (схема владельца 04.12.2026): шаг карточки, если сервер её ведёт (meta.flow); иначе — прежние кнопки.
    const flow = card && flowReady(boot)
        ? cardFlow(card, { ownerOrLead: isOwnerOrLead, can: canMoveTo, statuses: contactStatuses(boot.meta),
                           thinking: thinkingAfterInterview(boot.meta),
                           attest: attestationStepReady(boot) ? isOwnerOrLead || actor.includes('trainer') : null }) : null;
    const flowAct = (act) => {
        if (act === 'came') return setSubstage('came');
        if (act === 'undo_came') return setSubstage('expected');
        // «Думает» после собеседования (владелец 07.12.2026); снятая отметка возвращает «Пришел» / «Проведено».
        if (act === 'thinking') return setSubstage('thinking');
        if (act === 'undo_thinking') return setSubstage(HELD_SUBSTAGES[card.stage]);
        // «Сдал аттестацию» (владелец 17.12.2026) — та же отметка, что в журнале группы: дальше аккаунт оформляет супервайзер.
        if (act === 'attested') return setAttestation('passed');
        if (act === 'undo_attested') return setAttestation(null);
        if (act === 'no_show') return setMove('no_response');
        if (act === 'reschedule') return setRescheduling(true);
        return undefined;
    };
    const saveResult = async (text) => {
        try {
            await api.post(`/cards/${card.id}/interview`, { result: text });
            toast('Итог записан', 'success');
            changed();
        } catch (requestError) {
            toast(errorOf(requestError, 'Итог не записан'), 'error');
            throw requestError;
        }
    };
    // Стажёрская учётка: логин и пароль к показу (после перевода на обучение и «Нового пароля») и подтверждение сброса.
    const [issued, setIssued] = useState(null);
    const [resetting, setResetting] = useState(false);
    const [resetBusy, setResetBusy] = useState(false);
    useEffect(() => { setIssued(null); setResetting(false); }, [cardId]);
    const moved = (reply) => {
        changed();
        if (reply?.account?.password) setIssued(reply.account);
    };
    const newPassword = async () => {
        setResetBusy(true);
        try {
            const { data: reply } = await api.post(`/cards/${card.id}/account/password`);
            setResetting(false);
            setIssued(reply.account);
            changed();
        } catch (requestError) {
            toast(errorOf(requestError, 'Пароль не выдан'), 'error');
        } finally {
            setResetBusy(false);
        }
    };
    // «Удалить учётку» стажёра (владелец 10.12.2026) — тренер группы и руководитель; подтверждение ждёт пять секунд.
    const [deletingAccount, setDeletingAccount] = useState(false);
    const [deleteBusy, setDeleteBusy] = useState(false);
    useEffect(() => { setDeletingAccount(false); }, [cardId]);
    const deleteAccount = async () => {
        setDeleteBusy(true);
        try {
            await api.post(`/cards/${card.id}/account/delete`);
            setDeletingAccount(false);
            toast('Учётка стажёра удалена', 'success');
            changed();
        } catch (requestError) {
            toast(errorOf(requestError, 'Учётка не удалена'), 'error');
        } finally {
            setDeleteBusy(false);
        }
    };
    // «Не пришел» — с подтверждением: карточка уходит в «Не отвечает звонок/чат» до активности кандидата.
    const [noShowBusy, setNoShowBusy] = useState(false);
    const confirmNoShow = async () => {
        setNoShowBusy(true);
        try {
            await api.post(`/cards/${card.id}/move`, { target: 'no_response', flow: FLOW_VERSION });
            toast(`Карточка — «${STAGE_LABELS.no_response}»`, 'success');
            setMove(null);
            changed();
        } catch (requestError) {
            toast(errorOf(requestError, 'Переход не выполнен'), 'error');
        } finally {
            setNoShowBusy(false);
        }
    };
    const setSource = async (sourceId) => {
        try {
            await api.patch(`/cards/${card.id}`, { source_id: sourceId });
            changed();
        } catch (requestError) {
            toast(errorOf(requestError, 'Источник не изменён'), 'error');
            // Справочник у открытой страницы мог устареть (руководитель выключил источник или добавил новый) —
            // перечитываем, чтобы меню показало то, что есть сейчас.
            if (codeOf(requestError) === 'HIRING_BAD_SOURCE') reloadBoot?.();
        }
    };
    const take = async () => {
        try {
            await api.post(`/cards/${card.id}/take`);
            toast('Карточка в работе у вас', 'success');
            changed();
        } catch (requestError) {
            toast(codeOf(requestError) === 'HIRING_ALREADY_TAKEN' ? 'Уже в работе' : errorOf(requestError, 'Не удалось взять в работу'), 'error');
            load();
        }
    };
    const motivation = async (status, reason = null) => {
        try {
            await api.put(`/cards/${card.id}/motivation`, { status, reason });
            changed();
        } catch (requestError) {
            toast(errorOf(requestError, 'Статус начисления не изменён'), 'error');
            throw requestError;
        }
    };

    const open = Boolean(cardId);
    const title = card ? (card.full_name || 'Без имени') : 'Карточка';
    const subtitle = card ? [card.candidate_no ? `ID кандидата ${card.candidate_no}` : (card.kind === 'contact' ? 'Контакт' : 'Отклик'),
        card.vacancy_name || card.vacancy_text, card.city].filter(Boolean).join(' · ') : '';
    const substages = card ? (boot.meta.substages[card.stage] || []) : [];
    const shiftsDone = data?.shifts?.length || 0;
    // Смены считаются, пока не засчитаны обе категории (SZOV-10): на линии — до седьмой, в «Отработал 7 дней» — до десятой.
    const shiftsGoal = card?.stage === 'on_line' ? boot.meta.shifts_to_hire
        : card?.stage === 'hired' && !card.hired10_at ? (boot.meta.shifts_for_trainer || 10) : null;
    const touchCount = (data?.touches || []).length;
    const showHire = Boolean(card && (card.stage === 'on_line' || card.stage === 'hired' || data?.motivation));
    // Переписка с номером WhatsApp найма — вкладкой (только чтение), только когда она есть и телефон виден человеку.
    // У кого есть окно «Чаты», тому вместо вкладки — кнопка в чат: там можно и ответить (владелец 20.11.2026).
    const whatsappCount = data?.whatsapp?.messages || 0;
    const canContact = Boolean(card?.phone && !POOL_STAGES.includes(card.stage) && isOwnerOrLead && !card.is_closed);
    const chatButton = Boolean(onOpenChat && card?.whatsapp_link && (canContact || whatsappCount));
    // Резюме и сопроводительное письмо откликов hh (владелец 23.11.2026: «все резюме и письмо… сразу в карточке») —
    // своей вкладкой, а на главной — сводка одной строкой со ссылкой на неё.
    const hhResponses = data?.hh || [];
    const hhSummary = hhResponses.length ? [hhResumeSummary(hhResponses.find((item) => item.resume)?.resume),
        hhResponses.some((item) => item.letter) ? 'есть письмо' : null].filter(Boolean).join(' · ') || 'с hh' : '';
    // Вкладки карточки (владелец 30.10.2026: карточка перегружена — поделить хотя бы на табы).
    const tabs = card ? [
        { value: 'card', label: 'Карточка' },
        ...(hhResponses.length ? [{ value: 'resume', label: 'Резюме' }] : []),
        { value: 'touches', label: touchCount ? `Касания · ${touchCount}` : 'Касания' },
        ...(whatsappCount && !onOpenChat ? [{ value: 'whatsapp', label: `WhatsApp · ${whatsappCount}` }] : []),
        ...(showHire ? [{ value: 'hire', label: 'Смены и мотивация' }] : []),
        { value: 'history', label: 'История' },
    ] : [];
    const activeTab = tabs.some((item) => item.value === tab) ? tab : 'card';

    return (
        <>
            <IosModal open={open} onClose={onClose} title={title} subtitle={subtitle} maxWidth="max-w-3xl" sizeKey={card ? `ready-${activeTab}` : 'loading'}
                      headerActions={card && isOwnerOrLead && !card.is_closed ? (
                          <button type="button" className={TOOLBAR_BTN} onClick={() => setEditing(true)}><Pencil size={14} /> Изменить</button>
                      ) : card && trainerRenames ? (
                          // Тренеру — только ФИО стажёра (владелец 07.12.2026: «у Тренера должна быть возможность поменять фио»).
                          <button type="button" className={TOOLBAR_BTN} onClick={() => setRenaming(true)}><Pencil size={14} /> Изменить ФИО</button>
                      ) : null}>
                {error && <div className="py-10 text-center text-[13px] text-rose-600">{error}</div>}
                {!card && !error && <Loading text="Открываем карточку…" />}
                {card && (
                    <div className="space-y-4">
                        {/* Этап и действия — всегда на виду, над вкладками. */}
                        <div className="flex flex-wrap items-center gap-2">
                            <Pill tone={STAGE_TONES[card.stage]} className="text-[13px]">{STAGE_LABELS[card.stage]}</Pill>
                            {card.hired10_at && <Pill tone={STAGE_TONES.hired_10} className="text-[13px]">{STAGE_LABELS.hired_10}</Pill>}
                            {card.substage && <Pill tone={SUBSTAGE_TONES[card.substage]}>{SUBSTAGE_LABELS[card.substage]}</Pill>}
                            {/* Источник завершённой карточки — разрез отчёта: его правит только руководитель (сервер — так же). */}
                            <SourcePicker card={card} sources={boot.dictionaries?.sources || []} canEdit={isOwnerOrLead && (!card.is_closed || Boolean(caps.lead))}
                                          onChange={setSource} />
                            {/* Автоотклик hh (владелец 07.12.2026): откликнулся hh за кандидата — он может об этом не знать. */}
                            {hhAutoResponseLabel(card.hh_auto_response) && (
                                <Pill tone="amber" title={HH_AUTO_RESPONSE_HINTS[card.hh_auto_response]}>{hhAutoResponseLabel(card.hh_auto_response)}</Pill>
                            )}
                            {card.repeat_of_card_id && <Pill tone="blue"><Repeat size={11} /> повторное обращение</Pill>}
                            {/* Анкета по QR (IC-373): не подходит по возрасту или языку — пометкой, карточка в общем пуле. */}
                            {formUnfitLabel(card.form_answers) && <Pill tone="amber">{formUnfitLabel(card.form_answers)}</Pill>}
                            {card.no_answer_suggest && <Pill tone="amber">3 недозвона подряд — предложить «Отказ: не выходит на связь»</Pill>}
                            <div className="ml-auto flex flex-wrap items-center gap-2">
                                {POOL_STAGES.includes(card.stage) && caps.take && !card.is_closed && (
                                    <button type="button" className={iosBtnPrimary} onClick={take}>Взять в работу</button>
                                )}
                                {canContact && (
                                    <button type="button" className={TOOLBAR_BTN} onClick={call}><Phone size={14} /> Позвонить</button>
                                )}
                                {chatButton && (
                                    <button type="button" className={TOOLBAR_BTN} onClick={whatsapp}>
                                        <MessageCircle size={14} /> {canContact ? 'Написать в WhatsApp' : `WhatsApp · ${whatsappCount}`}
                                    </button>
                                )}
                                {caps.manage && !card.is_closed && !POOL_STAGES.includes(card.stage) && (
                                    <button type="button" className={TOOLBAR_BTN} onClick={() => setReassigning(true)}><UserCog size={14} /> Переназначить</button>
                                )}
                            </div>
                        </div>

                        <IosSegmented value={activeTab} onChange={setTab} options={tabs} ariaLabel="Раздел карточки" />

                        {activeTab === 'card' && (
                            <>
                                {flow && (
                                    <FlowSteps card={card} flow={flow} meta={boot.meta} onStatus={setSubstage} onMove={setMove}
                                               onAct={flowAct} onResult={saveResult} />
                                )}
                                {!flow && (targets.length > 0 || reschedulable) && (
                                    <div className="flex flex-wrap items-center gap-1.5">
                                        {/* Шаги вперёд — первыми, перенос даты — за ними, завершения («Отказ», «Отсев») — в конце и
                                            красным контуром. */}
                                        {targets.filter((target) => !isClosingStep(target)).map(stepButton)}
                                        {reschedulable && (
                                            <button type="button" onClick={() => setRescheduling(true)} className={STEP_BTN}>
                                                <CalendarClock size={13} className="opacity-60" /> {card.stage === 'invited_office' ? 'Перенести визит' : 'Перенести обучение'}
                                            </button>
                                        )}
                                        {targets.filter(isClosingStep).map(stepButton)}
                                    </div>
                                )}

                                {!flow && substages.length > 0 && isOwnerOrLead && !card.is_closed && (
                                    <IosSegmented value={card.substage || ''} onChange={setSubstage} ariaLabel="Подстатус" size="xs"
                                                  options={substages.map((item) => ({ value: item.code, label: item.label }))} />
                                )}

                                <div className="grid gap-4 md:grid-cols-2">
                                    <Section title="Основное">
                                        <InfoRow label="Телефон">
                                            {card.phone_hidden ? <span className="text-slate-400">скрыт до взятия в работу</span>
                                                : card.phone ? <span className="tabular-nums">{card.phone_pretty || card.phone}</span> : '—'}
                                        </InfoRow>
                                        {card.whatsapp && card.whatsapp !== card.phone && <InfoRow label="WhatsApp"><span className="tabular-nums">{card.whatsapp}</span></InfoRow>}
                                        {card.birth_date && <InfoRow label="Дата рождения">{fullDate(card.birth_date)} · {ageText(card.birth_date)}</InfoRow>}
                                        {/* Ответы анкеты по QR: то, по чему кандидат не подходит, — красным. */}
                                        {formAnswerRows(card.form_answers).map((row) => (
                                            <InfoRow key={row.label} label={row.label}>
                                                <span className={row.unfit ? 'text-rose-600' : undefined}>{row.value}</span>
                                            </InfoRow>
                                        ))}
                                        <InfoRow label="Город">{card.city}</InfoRow>
                                        <InfoRow label="Вакансия">
                                            {card.vacancy_name || card.vacancy_text || '—'}
                                            {vacancyEditable && (
                                                <button type="button" onClick={() => setRehiring(true)} className="ml-2 text-blue-700 hover:underline">Сменить</button>
                                            )}
                                        </InfoRow>
                                        <InfoRow label="Тип">{card.kind === 'contact' ? 'Контакт' : 'Отклик'}</InfoRow>
                                        {/* Источник — плашкой над вкладками (там же его меняют); здесь — только файл базы контакта. */}
                                        {card.batch_file && <InfoRow label="Файл базы">{card.batch_file}</InfoRow>}
                                        {card.campaign && <InfoRow label="Кампания">{card.campaign}</InfoRow>}
                                        {card.referred_by && <InfoRow label="Кто привёл">{card.referred_by}</InfoRow>}
                                        <InfoRow label="Поступил">{longTime(card.received_at)}</InfoRow>
                                        {hhSummary && (
                                            <InfoRow label="Резюме">
                                                <button type="button" onClick={() => setTab('resume')} className="text-right text-blue-700 hover:underline">
                                                    {hhSummary}
                                                </button>
                                            </InfoRow>
                                        )}
                                        {card.platform_ref && /^https?:/.test(card.platform_ref) && (
                                            <InfoRow label="Площадка">
                                                <a href={card.platform_ref} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-blue-700 hover:underline">
                                                    открыть <ExternalLink size={12} />
                                                </a>
                                            </InfoRow>
                                        )}
                                        {data.repeat_of && (
                                            <InfoRow label="Прошлая карточка">
                                                №{data.repeat_of.candidate_no || data.repeat_of.id} · {STAGE_LABELS[data.repeat_of.stage]}
                                                {data.repeat_of.close_reason_text ? ` · ${data.repeat_of.close_reason_text}` : ''}
                                            </InfoRow>
                                        )}
                                        {card.comment && <div className="whitespace-pre-wrap py-1.5 text-[13px] text-slate-700">{card.comment}</div>}
                                    </Section>

                                    <Section title="Закрепление и воронка">
                                        <InfoRow label="Рекрутер">{card.recruiter_name || <span className="text-slate-400">в общем пуле</span>}</InfoRow>
                                        {/* Вернулась в пул от рекрутера (владелец 09.12.2026) — не новый отклик: когда, почему и у кого была. */}
                                        {card.pool_return && POOL_STAGES.includes(card.stage) && (
                                            <>
                                                <InfoRow label="Вернулась в пул">
                                                    {[longTime(card.pool_return.at), poolReturnWhy(card.pool_return)].filter(Boolean).join(' · ')}
                                                </InfoRow>
                                                {card.pool_return.recruiter_name && <InfoRow label="Прошлый рекрутер">{card.pool_return.recruiter_name}</InfoRow>}
                                            </>
                                        )}
                                        {/* В пуле «В работе с» — от прошлого круга и спорит с «в общем пуле»: у вернувшейся карточки не показываем. */}
                                        {card.taken_at && !POOL_STAGES.includes(card.stage) && <InfoRow label="В работе с">{longTime(card.taken_at)}</InfoRow>}
                                        {card.next_contact_at && !card.is_closed && <InfoRow label="Следующий контакт">{longTime(card.next_contact_at)}</InfoRow>}
                                        {/* Время встречи, которой ждут, уже стоит в шаге над разделами — здесь не повторяется. */}
                                        {card.office_visit_at && !(flow?.step === 'waiting' && card.stage === 'invited_office') && (
                                            <InfoRow label="Визит в офис">{longTime(card.office_visit_at)}</InfoRow>
                                        )}
                                        {card.online_at && !(flow?.step === 'waiting' && card.stage === 'online_interview') && (
                                            <InfoRow label="Собеседование онлайн">{longTime(card.online_at)}</InfoRow>
                                        )}
                                        {/* Прошло не в назначенное время (раньше него или время не назначали) — отдельной строкой. */}
                                        {card.interview_at && card.interview_at !== card.office_visit_at && card.interview_at !== card.online_at && (
                                            <InfoRow label="Собеседование прошло">{longTime(card.interview_at)}</InfoRow>
                                        )}
                                        {/* Итог — в шаге, пока карточка на собеседовании; дальше он остаётся здесь. */}
                                        {card.interview_result && !['invited_office', 'online_interview'].includes(card.stage) && (
                                            <InfoRow label="Итог собеседования"><span className="whitespace-pre-wrap">{card.interview_result}</span></InfoRow>
                                        )}
                                        {card.group_name && <InfoRow label="Группа">{card.group_name}{card.group_start_date ? ` · с ${fullDate(card.group_start_date)}` : ''}</InfoRow>}
                                        {/* Отметки тренера в журнале группы: в скольких днях обучения стажёр был. */}
                                        {attendanceSummary(data.attendance) && <InfoRow label="Был на обучении">{attendanceSummary(data.attendance)}</InfoRow>}
                                        {/* Аттестация — отметка тренера в журнале группы (владелец 10.12.2026). */}
                                        {attestationOf(card) && (
                                            <InfoRow label="Аттестация">
                                                <span className={attestationOf(card) === 'passed' ? 'text-emerald-700' : 'text-rose-700'}>{attestationLabel(attestationOf(card))}</span>
                                                {card.attestation_at ? <span className="text-slate-500"> · {longTime(card.attestation_at)}</span> : null}
                                            </InfoRow>
                                        )}
                                        {/* Стажёрская учётка: создаётся переводом на обучение; пароль выдают заново отсюда же. */}
                                        {data.account && (
                                            <InfoRow label="Учётка">
                                                <span className="-my-0.5 inline-flex items-center justify-end gap-1">
                                                    <span className="break-all">{accountLine(data.account)}</span>
                                                    <IosMenu label="Действия с учёткой" trigger={{ className: ACCOUNT_MENU_BTN, icon: <MoreHorizontal size={15} /> }} items={[
                                                        data.account.can_password && { key: 'password', label: 'Новый пароль', onSelect: () => setResetting(true) },
                                                        data.account.can_delete && { key: 'delete', label: 'Удалить учётку', danger: true, onSelect: () => setDeletingAccount(true) },
                                                    ]} />
                                                </span>
                                            </InfoRow>
                                        )}
                                        {/* Обучение переносили — у кандидата своя дата, группа та же (владелец 24.11.2026). */}
                                        {card.training_date && card.stage === 'invited_training' && (
                                            <InfoRow label="Дата обучения">{fullDate(card.training_date)}</InfoRow>
                                        )}
                                        {card.training_started_at && <InfoRow label="Вышел на обучение">{fullDate(card.training_started_at)}</InfoRow>}
                                        {card.line_started_at && <InfoRow label="Вышел на линию">{fullDate(card.line_started_at)}</InfoRow>}
                                        {card.hired_at && <InfoRow label={STAGE_LABELS.hired}>{longTime(card.hired_at)}</InfoRow>}
                                        {card.hired10_at && <InfoRow label={STAGE_LABELS.hired_10}>{longTime(card.hired10_at)}</InfoRow>}
                                        {card.is_closed && card.stage !== 'hired' && (
                                            <>
                                                <InfoRow label={card.stage === 'refused' ? 'Отказ' : 'Отсев'}>
                                                    {SUBSTAGE_LABELS[card.close_initiator]} · {card.close_reason_text}
                                                    {card.close_stage ? ` · ${card.close_stage === 'line' ? 'линия' : 'обучение'}, день ${card.close_day}` : ''}
                                                </InfoRow>
                                                {card.close_comment && <div className="whitespace-pre-wrap py-1 text-[13px] text-slate-700">{card.close_comment}</div>}
                                            </>
                                        )}
                                    </Section>
                                </div>
                            </>
                        )}

                        {activeTab === 'touches' && (
                            <Section>
                                {activeTouch && (
                                    <CallPanel touch={activeTouch} call={activeCall} api={api} toast={toast} card={card} onDone={changed}
                                               onClose={() => setActiveCallId(null)} />
                                )}
                                {!readOnly && (
                                    <div className="flex gap-2 py-2">
                                        <input className={FIELD} value={comment} onChange={(e) => setComment(e.target.value)} placeholder="Комментарий в ленту"
                                               onKeyDown={(e) => { if (e.key === 'Enter') addComment(); }} />
                                        <button type="button" className={iosBtnSecondary} onClick={addComment} disabled={savingComment || !comment.trim()}>Записать</button>
                                    </div>
                                )}
                                <Timeline touches={data.touches || []} calls={data.calls || []} api={api}
                                          canEdit={isOwnerOrLead && !card.is_closed} onSetResult={setResult} />
                            </Section>
                        )}

                        {activeTab === 'hire' && (
                            <div className="space-y-4">
                                {/* Смены на линии (ТЗ 7.2) — из статусов работы сотрудника (владелец 30.10.2026: руками не
                                    ведутся): день с работой по статусам не меньше часа — смена. Седьмая сама ставит
                                    «Отработал 7 дней», десятая — «Отработал 10 дней» (SZOV-10): ни проверять, ни подтверждать
                                    в карточке нечего. */}
                                {(card.stage === 'on_line' || card.stage === 'hired') && (
                                    <Section title={`Смены на линии · ${shiftsDone}${shiftsGoal ? ` из ${shiftsGoal}` : ''}`}
                                             right={<IosHint align="right" text={`Смены считаются из статусов работы сами, раз в полчаса: день, где по статусам отработано не меньше часа, — смена. На ${boot.meta.shifts_to_hire}-й карточка сама переходит в «Отработал 7 дней» — засчитывается рекрутеру, на ${boot.meta.shifts_for_trainer || 10}-й — в «Отработал 10 дней» — засчитывается тренеру группы.`} />}>
                                        <div className="py-1.5 text-[12.5px] text-slate-500">
                                            {card.employee_name
                                                ? <>По статусам работы сотрудника <span className="font-medium text-slate-700">{card.employee_name}</span></>
                                                : 'Сотрудник с этим телефоном в «Учете сотрудников» пока не найден — смены подтянутся, когда учётка появится'}
                                        </div>
                                        <div className="flex flex-wrap items-center gap-2 py-1">
                                            {(data.shifts || []).map((shift) => (
                                                <Pill key={shift.shift_date} tone="green" title={shift.source === 'auto' ? 'По статусам работы' : `Отмечено: ${shift.marked_by_name || ''}`}>
                                                    {fullDate(shift.shift_date)}{shift.work_hours ? ` · ${String(Math.round(Number(shift.work_hours) * 10) / 10).replace('.', ',')} ч` : ''}
                                                </Pill>
                                            ))}
                                            {shiftsDone === 0 && <span className="text-[12.5px] text-slate-500">Смен пока нет</span>}
                                        </div>
                                    </Section>
                                )}
                                {data.motivation && (
                                    <Section title="Мотивация" right={caps.manage && data.motivation.status === 'counted' ? (
                                        <div className="flex gap-1.5">
                                            <button type="button" className={TOOLBAR_BTN} onClick={() => motivation('paid').catch(() => {})}>Выплачено</button>
                                            <button type="button" className={TOOLBAR_BTN} onClick={() => setCancelling(true)}>Отменить</button>
                                        </div>
                                    ) : null}>
                                        <InfoRow label="Статус"><Pill tone={MOTIVATION_TONES[data.motivation.status]}>{MOTIVATION_LABELS[data.motivation.status]}</Pill></InfoRow>
                                        <InfoRow label="Рекрутер">{data.motivation.recruiter_name}</InfoRow>
                                        {/* Категория тренера (SZOV-10): десятая смена засчитана тренеру группы кандидата. */}
                                        {card.hired10_at && (
                                            <InfoRow label="Тренер">{card.trainer_name ? `${card.trainer_name} · засчитано 10 смен` : 'без группы — засчитывать некому'}</InfoRow>
                                        )}
                                        {data.motivation.confirmed_at && <InfoRow label="Засчитано">{longTime(data.motivation.confirmed_at)}</InfoRow>}
                                        {data.motivation.paid_at && <InfoRow label="Выплачено">{longTime(data.motivation.paid_at)}</InfoRow>}
                                        {data.motivation.cancel_reason && <InfoRow label="Отмена">{data.motivation.cancel_reason}</InfoRow>}
                                    </Section>
                                )}
                            </div>
                        )}

                        {activeTab === 'resume' && <HhResume responses={hhResponses} />}
                        {activeTab === 'whatsapp' && <WhatsAppThread api={api} cardId={card.id} />}
                        {activeTab === 'history' && <StageHistory stages={data.stages || []} assignments={data.assignments || []} interviews={data.interviews || []} />}
                    </div>
                )}
            </IosModal>
            {card && <MoveDialog open={Boolean(move) && move !== 'no_response'} onClose={() => setMove(null)} card={card} target={move} boot={boot} caps={caps} api={api} toast={toast} onDone={moved} />}
            {card && (
                <ConfirmDialog open={move === 'no_response'} onClose={() => setMove(null)} title="Не пришел" confirmLabel="Не пришел"
                               busy={noShowBusy} onConfirm={confirmNoShow}
                               text="Карточка уйдёт в «Не отвечает звонок/чат» и останется за вами. Выйдет кандидат на связь — она сама вернётся «В работу»." />
            )}
            {card && <RescheduleDialog open={rescheduling} onClose={() => setRescheduling(false)} api={api} toast={toast} card={card} boot={boot} onDone={changed} />}
            <ConfirmDialog open={resetting} onClose={() => setResetting(false)} title="Новый пароль" confirmLabel="Выдать" busy={resetBusy}
                           onConfirm={newPassword} text="Прежний пароль перестанет действовать — стажёру придётся войти заново." />
            <ConfirmDialog open={deletingAccount} onClose={() => setDeletingAccount(false)} danger busy={deleteBusy} holdSeconds={ACCOUNT_DELETE_HOLD}
                           title="Удалить учётку стажёра?" confirmLabel="Удалить" onConfirm={deleteAccount}
                           text={`${card?.full_name || 'Стажёр'} больше не сможет войти в портал: учётка закроется и пропадёт из «Стажёров» в «Учёте `
                               + 'сотрудников». Карточка кандидата и отметки журнала останутся.'} />
            <CredentialsDialog issued={issued} onClose={() => setIssued(null)} toast={toast} />
            {card && <EditDialog open={editing} onClose={() => setEditing(false)} api={api} toast={toast} card={card} boot={boot} onDone={changed} />}
            {card && trainerRenames && (
                <TraineeNameDialog open={renaming} onClose={() => setRenaming(false)} initial={card.full_name || ''} onSubmit={renameTrainee} />
            )}
            {card && vacancyEditable && (
                <TraineeVacancyDialog open={rehiring} onClose={() => setRehiring(false)} name={card.full_name || ''}
                                      vacancies={boot.dictionaries?.vacancies} current={card.vacancy_id || null}
                                      groupVacancy={(boot.dictionaries?.groups || []).find((g) => g.id === card.group_id)?.vacancy_id || null}
                                      onSubmit={changeVacancy} />
            )}
            {card && <ReassignDialog open={reassigning} onClose={() => setReassigning(false)} api={api} toast={toast} card={card} boot={boot} onDone={changed} />}
            {card && (
                <ReasonDialog open={cancelling} onClose={() => setCancelling(false)} title="Отменить начисление" danger confirmLabel="Отменить начисление"
                              subtitle="Причина останется в карточке — её увидит рекрутер" label="Причина отмены"
                              onSubmit={(reason) => motivation('cancelled', reason)} />
            )}
        </>
    );
};

// Выбор группы с местами — и в журнале группы: перевод стажёра в другую группу (владелец 07.12.2026).
export { GROUP_MODAL_WIDTH, GroupChoice, usePickGroups };

export default CardSheet;
