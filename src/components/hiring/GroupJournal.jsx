import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Check, GraduationCap, Search, Settings2, X } from 'lucide-react';
import IosDatePicker from '../ui/DatePicker';
import { IosHint, IosMenu, IosModal, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';
import {
    ACCOUNT_DELETE_HOLD, addDays, attendanceLine, attestationCounts, attestationLabel, attestationLine, attestationOf, canDeleteAccountRow,
    canChangeVacancyRow, canRenameRow, canTransferRow, cellMarkable, codeOf, errorOf, groupWhen, journalAttestationReady,
    journalDayCounts, journalDayHead, journalDayLine, journalDefaultDay, journalElsewhereLine, journalPhonesReady, journalRowNote,
    journalSearch, journalSearchElsewhere, journalVacancyNote, markLabel, markOf, withAttestation, withMark,
} from './hiringMeta';
import { ConfirmDialog, Empty, Loading, TOOLBAR_BTN, TraineeNameDialog, TraineeVacancyDialog } from './hiringUi';
import { GROUP_MODAL_WIDTH, GroupChoice, usePickGroups } from './CardSheet';

/*
 * Журнал группы (владелец 04.12.2026: «тренер своей группе отмечает дни обучения (каждой группе) и когда эти стажеры
 * приходят он должен у себя отмечать присутсвие»). Сверху — дни обучения полосой (старт группы — всегда день обучения,
 * остальные тренер добавляет сам), ниже — стажёры выбранного дня с отметкой «Был / Не был». Первый «Был» сам переводит
 * карточку в «Вышел на обучение»; отметка ничего никому не рассылает, ошибочную снимают вторым нажатием. «Все были» —
 * отметка сразу всем, у кого день ещё пуст. Журнал ведут тренер группы и руководитель рекрутинга. Над списком — поиск по
 * ФИО, телефону и номеру кандидата (владелец 07.12.2026: «добавить возможность Поиска в плашке отметок по номеру телефона,
 * по фио и т.д»); пока ищут, «Все были» скрыта — она отмечает всю группу, а не найденных. У строки стажёра — «Перевести в
 * другую группу» (владелец 07.12.2026: «удобно переводить стажеров между группами… со всеми отметками»): отметки журнала
 * едут вместе с ним. Поиск находит стажёра и в других группах — с кнопкой «Перевести сюда» (тот же перевод). «Изменить
 * ФИО» в том же меню — тренеру тоже (до 04.12.2026 многих стажёров записали ником или «Кандидатом»).
 *
 * Аттестация (владелец 10.12.2026: «отметить сдал не сдал (с возможностью в дальнейшем поменять)») — плашка справа на
 * полосе дней: выбрали её — у стажёров вместо «Был / Не был» отметка «Сдал / Не сдал», для тех, кто вышел на обучение.
 * «Удалить учётку» в меню строки (владелец 10.12.2026: «удалить аккаунт стажера деактивировав его (обязательно с
 * подтверждением с ожиданием 5 сек)») — кнопка подтверждения оживает через пять секунд.
 */

const DAY_CHIP = 'flex h-[50px] min-w-[56px] shrink-0 flex-col items-center justify-center rounded-xl px-2 transition active:scale-[0.97] '
    + 'focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/70';
// «Добавить день» — тот же календарь раздела, в полосе стоит после дней. «+ Сегодня» — тем же местом, но заметнее:
// без сегодняшнего дня тренеру нечего отмечать.
const ADD_CHIP = 'flex h-[50px] shrink-0 items-center gap-1.5 whitespace-nowrap rounded-xl px-3 text-[13px] font-medium transition '
    + 'hover:bg-white/70 active:scale-[0.97] disabled:opacity-50';
const ADD_DAY_TRIGGER = `${ADD_CHIP} text-slate-600 [&>span]:text-slate-600 [&>svg:last-child]:hidden`;
// Сколько дней от старта группы можно добавить (rules.GROUP_DAYS_SPAN).
const DAYS_SPAN = 120;

const DayChip = ({ item, selected, today, onSelect }) => {
    const head = journalDayHead(item.day);
    const future = item.day > today;
    return (
        <button type="button" role="tab" aria-selected={selected} data-day={item.day} onClick={() => onSelect(item.day)}
                className={`${DAY_CHIP} ${selected ? 'bg-white text-slate-900 shadow-[0_1px_3px_rgba(15,23,42,0.12)]'
                    : `text-slate-500 hover:bg-white/70 ${future ? 'opacity-55' : ''}`}`}>
            <span className="text-[11px] leading-none">{head.weekday}</span>
            <span className={`mt-1 text-[13.5px] font-semibold leading-none tabular-nums ${item.day === today ? 'text-blue-600' : ''}`}>{head.date}</span>
        </button>
    );
};

/* Отметка дня у стажёра — словами, двумя кнопками одного контрола; нажатие на выбранную её снимает. Ширина кнопок
   постоянная: значок у выбранной не раздвигает контрол, и строки списка стоят ровно. Аттестация — тот же контрол со
   своими словами «Сдал / Не сдал». */
const ACTIVE_GOOD = 'bg-white text-emerald-700 shadow-[0_1px_3px_rgba(15,23,42,0.12)]';
const ACTIVE_BAD = 'bg-white text-rose-700 shadow-[0_1px_3px_rgba(15,23,42,0.12)]';
const MARKS = [
    { mark: true, label: 'Был', icon: Check, width: 'w-[66px]', active: ACTIVE_GOOD },
    { mark: false, label: 'Не был', icon: X, width: 'w-[84px]', active: ACTIVE_BAD },
];
const ATTEST_MARKS = [
    { mark: 'passed', label: 'Сдал', icon: Check, width: 'w-[66px]', active: ACTIVE_GOOD },
    { mark: 'failed', label: 'Не сдал', icon: X, width: 'w-[84px]', active: ACTIVE_BAD },
];
// Ширина всего контрола — её же занимает подпись отметки у выбывшего стажёра и в день, который ещё не наступил.
const MARK_WIDTH = 'w-[159px]';
const MarkToggle = ({ value, onChange, disabled, name, options = MARKS, what = 'Отметка' }) => (
    <div role="group" aria-label={`${what}: ${name}`} className={`inline-flex ${MARK_WIDTH} shrink-0 gap-[3px] rounded-[10px] bg-slate-200/70 p-[3px]`}>
        {options.map((option) => {
            const active = value === option.mark;
            const Icon = option.icon;
            return (
                <button key={option.label} type="button" aria-pressed={active} disabled={disabled}
                        onClick={() => onChange(active ? null : option.mark)}
                        className={`inline-flex h-8 ${option.width} items-center justify-center gap-1 rounded-[8px] text-[13px] font-medium transition active:scale-[0.97] disabled:opacity-50 ${active
                            ? option.active : 'text-slate-600 hover:text-slate-900'}`}>
                    {active && <Icon size={13} strokeWidth={2.5} />}
                    {option.label}
                </button>
            );
        })}
    </div>
);

/* Все дни стажёра точками: зелёная — был, красная — не был, серая — не отмечено. Выбранный день обведён. */
const DOT_TONES = { true: 'bg-emerald-500', false: 'bg-rose-400', null: 'bg-slate-300' };
const HistoryDots = ({ row, days, day, name }) => (
    <span className="hidden max-w-[132px] shrink-0 flex-wrap justify-end gap-1 sm:flex" role="img"
          aria-label={`${name}: был ${attendanceLine(row.marks) || '0 из 0'}`}>
        {days.map((item) => {
            const mark = markOf(row, item.day);
            return (
                <span key={item.day} title={`${journalDayHead(item.day).date} — ${markLabel(mark)}`}
                      className={`h-2 w-2 rounded-full ${DOT_TONES[String(mark)]} ${item.day === day ? 'ring-2 ring-slate-400/70 ring-offset-1 ring-offset-slate-50' : ''}`} />
            );
        })}
    </span>
);

/* Плашка «Аттестация» справа на полосе дней — того же вида, что день: сверху подпись, снизу сколько отмечено из тех, кому
   отметку ставят. Выбрана — у стажёров отметка «Сдал / Не сдал». */
const AttestationChip = ({ selected, rows, onSelect }) => {
    const counts = attestationCounts(rows);
    const marked = counts.passed + counts.failed;
    const total = marked + counts.unmarked;
    return (
        <button type="button" aria-pressed={selected} onClick={onSelect} title={attestationLine(rows) || 'Отмечать пока некого'}
                className={`${DAY_CHIP} ${selected ? 'bg-white text-slate-900 shadow-[0_1px_3px_rgba(15,23,42,0.12)]' : 'text-slate-500 hover:bg-white/70'}`}>
            <span className="inline-flex items-center gap-1 text-[11px] leading-none"><GraduationCap size={12} strokeWidth={2.2} /> Аттестация</span>
            <span className="mt-1 text-[13.5px] font-semibold leading-none tabular-nums">{total ? `${marked} из ${total}` : '—'}</span>
        </button>
    );
};

const traineeName = (row) => row?.full_name || `Кандидат №${row?.candidate_no || row?.card_id}`;

/* Перевод стажёра в другую группу: группы с местами — тот же выбор, что при приглашении на обучение; эта группа подписана
   «сейчас здесь». Отметки журнала едут вместе со стажёром. */
const TransferDialog = ({ open, row, group, api, boot, busy, onClose, onConfirm }) => {
    const picker = usePickGroups(api, boot || {}, open);
    const [target, setTarget] = useState('');
    useEffect(() => { if (open) setTarget(''); }, [open, row?.card_id]);
    const here = group?.id ? String(group.id) : '';
    const marks = Object.keys(row?.marks || {}).length;
    const chosen = (picker.groups || []).find((item) => String(item.id) === String(target));
    return (
        <IosModal open={open} onClose={onClose} title={`Перевести: ${traineeName(row)}`} maxWidth={GROUP_MODAL_WIDTH}
                  subtitle={marks ? `Отметки журнала (${marks}) переедут вместе со стажёром` : 'Место в группе проверяется, как при приглашении'}
                  footer={(
                      <div className="flex justify-end gap-2">
                          <button type="button" className={iosBtnSecondary} onClick={onClose} disabled={busy}>Отмена</button>
                          <button type="button" className={iosBtnPrimary} disabled={busy || !target || target === here}
                                  onClick={() => onConfirm(row, target, chosen?.name || '', picker)}>
                              Перевести
                          </button>
                      </div>
                  )}>
            <GroupChoice picker={picker} value={target} onChange={setTarget} currentId={here} card={row ? { vacancy_id: row.vacancy_id } : null} />
        </IosModal>
    );
};

const GroupJournal = ({ open, group, onClose, api, toast, onOpenCard, onSettings, version = 0, boot = null, onChanged }) => {
    const [journal, setJournal] = useState(null);
    const [error, setError] = useState('');
    const [day, setDay] = useState('');
    // Что сейчас сохраняется: id карточки, 'all' («Все были») или 'days' (добавить или убрать день).
    const [busy, setBusy] = useState(null);
    const [removing, setRemoving] = useState(null);
    const [query, setQuery] = useState('');
    // Стажёр, которого переводят в другую группу (окно выбора группы).
    const [transferring, setTransferring] = useState(null);
    // Найденные поиском в других группах ({ query, items, more, loading }) и тот, кого забирают в эту группу.
    const [elsewhere, setElsewhere] = useState(null);
    const [pulling, setPulling] = useState(null);
    // Стажёр, которому меняют ФИО.
    const [renaming, setRenaming] = useState(null);
    // Стажёр, которому меняют вакансию (владелец 17.12.2026: пришёл по одной, а устроился в другой отдел).
    const [rehiring, setRehiring] = useState(null);
    // Стажёр, чью учётку удаляют (окно подтверждения с ожиданием).
    const [deleting, setDeleting] = useState(null);
    // Что отмечают: дни обучения или аттестацию (плашка «Аттестация» на полосе дней).
    const [attesting, setAttesting] = useState(false);
    const [searchStamp, setSearchStamp] = useState(0);
    const groupId = group?.id || null;

    // Ответ по группе, которую уже закрыли или сменили, отбрасывается.
    const shown = useRef(groupId);
    shown.current = open ? groupId : null;
    const accept = useCallback((data, forGroup) => {
        if (shown.current !== forGroup) return;
        setJournal(data.journal);
        setError('');
    }, []);
    const load = useCallback(() => {
        if (!groupId) return undefined;
        return api.get(`/groups/${groupId}/journal`)
            .then(({ data }) => accept(data, groupId))
            .catch((requestError) => { if (shown.current === groupId) setError(errorOf(requestError, 'Журнал не открылся')); });
    }, [api, groupId, accept]);

    useEffect(() => {
        if (!open || !groupId) return;
        setJournal(null);
        setError('');
        setDay('');
        setRemoving(null);
        setQuery('');
        setTransferring(null);
        setElsewhere(null);
        setPulling(null);
        setRenaming(null);
        setRehiring(null);
        setDeleting(null);
        setAttesting(false);
    }, [open, groupId]);
    // Карточку стажёра могли изменить в её окне (отказ, отсев) — журнал перечитывается вместе с разделом.
    useEffect(() => { if (open && groupId) load(); }, [open, groupId, load, version]);

    const today = journal?.today || '';
    const days = useMemo(() => journal?.days || [], [journal]);
    const rows = journal?.rows || [];
    const searching = Boolean(query.trim());
    const shownRows = useMemo(() => journalSearch(rows, query), [rows, query]);
    // Номер в строке — когда ищут по цифрам: видно, почему человек нашёлся.
    const byDigits = /\d/.test(query);
    // Тот же запрос — по другим группам, когда человек перестал печатать. Ответ по прежнему запросу не показывается.
    const askElsewhere = journalSearchElsewhere(journal, query);
    const asked = query.trim();
    useEffect(() => {
        if (!askElsewhere || !groupId) { setElsewhere(null); return undefined; }
        let alive = true;
        setElsewhere((prev) => ({ ...(prev?.query === asked ? prev : { items: [], more: false }), query: asked, loading: true }));
        const timer = setTimeout(() => {
            api.get(`/groups/${groupId}/journal/search`, { q: asked })
                .then(({ data }) => { if (alive) setElsewhere({ query: asked, items: data.items || [], more: Boolean(data.more), loading: false }); })
                .catch(() => { if (alive) setElsewhere({ query: asked, items: [], more: false, loading: false }); });
        }, 300);
        return () => { alive = false; clearTimeout(timer); };
    }, [api, groupId, askElsewhere, asked, searchStamp]);
    const elsewhereItems = elsewhere?.query === asked ? elsewhere.items : [];
    // Выбранный день: пока его не выбрали (или его убрали) — сегодня, если это день обучения, иначе последний прошедший.
    const current = days.some((item) => item.day === day) ? day : journalDefaultDay(days, today);
    const stripRef = useRef(null);
    useEffect(() => {
        const node = stripRef.current?.querySelector(`[data-day="${current}"]`);
        if (node?.scrollIntoView) node.scrollIntoView({ block: 'nearest', inline: 'center' });
    }, [current, days.length]);

    const fail = (requestError, text) => {
        toast(errorOf(requestError, text), 'error');
        load();
    };
    const mark = async (row, value) => {
        if (busy) return;
        setBusy(row.card_id);
        setJournal((prev) => withMark(prev, row.card_id, current, value));
        try {
            const { data } = await api.put(`/groups/${groupId}/attendance`, { card_id: row.card_id, day: current, present: value });
            accept(data, groupId);
        } catch (requestError) {
            fail(requestError, 'Отметка не сохранилась');
        } finally {
            setBusy(null);
        }
    };
    const attest = async (row, value) => {
        if (busy) return;
        setBusy(row.card_id);
        setJournal((prev) => withAttestation(prev, row.card_id, value));
        try {
            const { data } = await api.put(`/groups/${groupId}/attestation`, { card_id: row.card_id, result: value });
            accept(data, groupId);
        } catch (requestError) {
            fail(requestError, 'Отметка аттестации не сохранилась');
        } finally {
            setBusy(null);
        }
    };
    const deleteAccount = async () => {
        const row = deleting;
        if (!row || busy) return;
        setBusy('account');
        try {
            await api.post(`/cards/${row.card_id}/account/delete`);
            setDeleting(null);
            toast(`Учётка удалена: ${traineeName(row)}`, 'success');
            await load();
            onChanged?.();
        } catch (requestError) {
            toast(errorOf(requestError, 'Учётка не удалена'), 'error');
        } finally {
            setBusy(null);
        }
    };
    const markAll = async () => {
        if (busy) return;
        setBusy('all');
        try {
            const { data } = await api.put(`/groups/${groupId}/attendance`, { day: current, all: true });
            accept(data, groupId);
        } catch (requestError) {
            fail(requestError, 'Отметки не сохранились');
        } finally {
            setBusy(null);
        }
    };
    const addDay = async (value) => {
        if (!value || busy) return;
        if (days.some((item) => item.day === value)) { setAttesting(false); setDay(value); return; }
        setBusy('days');
        try {
            const { data } = await api.post(`/groups/${groupId}/days`, { day: value });
            accept(data, groupId);
            setAttesting(false);
            setDay(value);
        } catch (requestError) {
            fail(requestError, 'День не добавлен');
        } finally {
            setBusy(null);
        }
    };
    const transfer = async (row, targetId, targetName, picker) => {
        if (busy) return;
        setBusy('transfer');
        try {
            const { data } = await api.post(`/groups/${groupId}/transfer`, { card_id: row.card_id, to_group_id: Number(targetId) });
            accept(data, groupId);
            setTransferring(null);
            toast(`${traineeName(row)} — в группе «${targetName || 'другой'}»`, 'success');
            onChanged?.();
        } catch (requestError) {
            toast(errorOf(requestError, 'Стажёр не переведён'), 'error');
            // Последнее место заняли, пока окно было открыто: группа гаснет, места перечитываются.
            if (codeOf(requestError) === 'HIRING_GROUP_FULL') {
                picker?.markFull(targetId);
                picker?.reload();
            }
        } finally {
            setBusy(null);
        }
    };
    // «Перевести сюда»: найденного в другой группе — в эту, со всеми отметками.
    const pull = async () => {
        const item = pulling;
        if (!item || busy) return;
        setBusy('transfer');
        try {
            const { data } = await api.post(`/groups/${groupId}/transfer`, { card_id: item.card_id });
            accept(data, groupId);
            setPulling(null);
            setSearchStamp((value) => value + 1);
            toast(`${traineeName(item)} — в этой группе`, 'success');
            onChanged?.();
        } catch (requestError) {
            toast(errorOf(requestError, 'Стажёр не переведён'), 'error');
        } finally {
            setBusy(null);
        }
    };
    const rename = async (name) => {
        const row = renaming;
        try {
            await api.put(`/cards/${row.card_id}/name`, { full_name: name });
            toast('ФИО сохранено', 'success');
            await load();
        } catch (requestError) {
            toast(errorOf(requestError, 'ФИО не сохранено'), 'error');
            throw requestError;
        }
    };
    const changeVacancy = async (vacancyId) => {
        const row = rehiring;
        try {
            const { data } = await api.put(`/cards/${row.card_id}/vacancy`, { vacancy_id: vacancyId });
            toast(`${traineeName(row)} — «${data.card?.vacancy_name || 'вакансия изменена'}»`, 'success');
            await load();
            onChanged?.();
        } catch (requestError) {
            toast(errorOf(requestError, 'Вакансия не изменена'), 'error');
            throw requestError;
        }
    };
    const removeDay = async (value, force) => {
        setBusy('days');
        try {
            const { data } = await api.delete(`/groups/${groupId}/days/${value}${force ? '?force=1' : ''}`);
            accept(data, groupId);
            setRemoving(null);
        } catch (requestError) {
            // За день уже стоят отметки — убрать его можно только вместе с ними, с подтверждением.
            if (codeOf(requestError) === 'HIRING_DAY_HAS_MARKS' && !force) setRemoving({ day: value, text: errorOf(requestError, '') });
            else fail(requestError, 'День не убран');
        } finally {
            setBusy(null);
        }
    };

    const start = journal?.group?.start_date || group?.start_date || '';
    // Аттестация — когда сервер её ведёт и плашку выбрали.
    const attestReady = journalAttestationReady(journal);
    const attestMode = attestReady && attesting;
    const selected = attestMode ? null : days.find((item) => item.day === current);
    const counts = journalDayCounts(rows, current, start);
    const dayOpen = !attestMode && Boolean(current) && current <= today;
    const pickDay = (value) => { setAttesting(false); setDay(value); };
    const todayMissing = Boolean(today) && Boolean(start) && today > start && !days.some((item) => item.day === today);
    const subtitle = group ? [groupWhen(group), group.trainer_name, group.vacancy_name].filter(Boolean).join(' · ') : '';

    return (
        <>
            <IosModal open={open} onClose={onClose} title={group?.name || 'Группа'} subtitle={subtitle} maxWidth="max-w-2xl"
                      sizeKey={journal ? `ready-${rows.length}` : 'loading'}
                      headerActions={group ? (
                          <button type="button" className={TOOLBAR_BTN} onClick={onSettings}><Settings2 size={14} /> Настройки</button>
                      ) : null}>
                {error && !journal && (
                    <div className="flex flex-col items-center gap-3 py-10 text-[13px] text-slate-600">
                        {error}
                        <button type="button" className={TOOLBAR_BTN} onClick={load}>Повторить</button>
                    </div>
                )}
                {!journal && !error && <Loading text="Открываем журнал…" />}
                {journal && (
                    <div className="space-y-3">
                        <div className="flex items-center gap-1 rounded-2xl bg-slate-100 p-1">
                            <div ref={stripRef} role="tablist" aria-label="Дни обучения" className="thin-scroll flex min-w-0 grow items-center gap-1 overflow-x-auto">
                                {days.map((item) => <DayChip key={item.day} item={item} selected={!attestMode && item.day === current} today={today} onSelect={pickDay} />)}
                                {todayMissing && (
                                    <button type="button" className={`${ADD_CHIP} text-blue-600`} onClick={() => addDay(today)} disabled={Boolean(busy)}>
                                        + Сегодня
                                    </button>
                                )}
                                <IosDatePicker value="" onChange={addDay} min={start ? addDays(start, 1) : undefined}
                                               max={start ? addDays(start, DAYS_SPAN) : undefined} placeholder="Добавить день"
                                               triggerClassName={ADD_DAY_TRIGGER} ariaLabel="Добавить день обучения" disabled={Boolean(busy)} />
                            </div>
                            {attestReady && (
                                <>
                                    <span aria-hidden="true" className="h-8 w-px shrink-0 bg-slate-300/70" />
                                    <AttestationChip selected={attestMode} rows={rows} onSelect={() => setAttesting(true)} />
                                </>
                            )}
                        </div>
                        <div className="flex min-h-[36px] flex-wrap items-center gap-2">
                            {attestMode ? (
                                <span className="inline-flex min-w-0 grow basis-0 items-center gap-1 text-[13px] text-slate-500">
                                    <span className="truncate">{attestationLine(rows) || 'Отмечать пока некого — сначала отметьте «Был»'}</span>
                                    <IosHint label="Как отмечать аттестацию"
                                             text="Отметку ставят стажёрам, которые вышли на обучение. Поменять её можно в любой момент; нажатие на выбранную снимает. Сдавших супервайзер видит первыми, когда оформляет операторские аккаунты." />
                                </span>
                            ) : (
                                <span className="inline-flex min-w-0 grow basis-0 items-center gap-1 text-[13px] text-slate-500">
                                    <span className="truncate">{journalDayLine(rows, current, today, start) || 'Отметок пока нет'}</span>
                                    <IosHint label="Как работают отметки"
                                             text="Первый «Был» сам переводит карточку стажёра в «Вышел на обучение». Нажатие на выбранную отметку её снимает." />
                                </span>
                            )}
                            {dayOpen && counts.unmarked > 0 && !searching && (
                                <button type="button" className={TOOLBAR_BTN} onClick={markAll} disabled={Boolean(busy)}>
                                    <Check size={14} /> Все были
                                </button>
                            )}
                            {selected && !selected.start && (
                                <IosMenu label="Действия с днём" disabled={Boolean(busy)}
                                         items={[{ key: 'remove', label: 'Убрать день', danger: true, onSelect: () => removeDay(current, false) }]} />
                            )}
                        </div>
                        {rows.length > 0 && (
                            <label className="relative block">
                                <Search size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                                <input type="search" value={query} onChange={(event) => setQuery(event.target.value)} enterKeyHint="search"
                                       aria-label="Поиск стажёра" autoComplete="off"
                                       placeholder={journalPhonesReady(rows) ? 'ФИО, телефон или № кандидата' : 'ФИО или № кандидата'}
                                       className="h-9 w-full rounded-xl bg-white pl-8 pr-8 text-[13px] text-slate-900 ring-1 ring-slate-200/70 placeholder:text-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-500/70 [&::-webkit-search-cancel-button]:hidden" />
                                {query && (
                                    <button type="button" aria-label="Очистить поиск" onClick={() => setQuery('')}
                                            className="absolute right-2 top-1/2 -translate-y-1/2 rounded-full p-0.5 text-slate-400 hover:text-slate-600">
                                        <X size={14} />
                                    </button>
                                )}
                            </label>
                        )}
                        {rows.length === 0 ? (
                            <div className="rounded-2xl bg-slate-50 ring-1 ring-slate-200/60">
                                <Empty>В группе пока нет стажёров — их приглашают рекрутеры</Empty>
                            </div>
                        ) : shownRows.length === 0 ? (
                            elsewhereItems.length > 0 ? (
                                <div className="px-1 text-[13px] text-slate-500">В этой группе никого не нашли по «{query.trim()}»</div>
                            ) : askElsewhere && elsewhere?.loading ? (
                                <div className="rounded-2xl bg-slate-50 py-8 text-center text-[13px] text-slate-500 ring-1 ring-slate-200/60">
                                    Ищем в других группах…
                                </div>
                            ) : (
                                <div className="flex flex-col items-center gap-2 rounded-2xl bg-slate-50 py-8 text-[13px] text-slate-500 ring-1 ring-slate-200/60">
                                    Никого не нашли по «{query.trim()}»
                                    <button type="button" className={TOOLBAR_BTN} onClick={() => setQuery('')}>Сбросить поиск</button>
                                </div>
                            )
                        ) : (
                            <ul className="divide-y divide-slate-200/60 overflow-hidden rounded-2xl bg-slate-50 ring-1 ring-slate-200/60">
                                {shownRows.map((row) => {
                                    const name = row.full_name || `Кандидат №${row.candidate_no || row.card_id}`;
                                    const value = markOf(row, current);
                                    const note = journalRowNote(row);
                                    // Учится не по своей вакансии — янтарём, пока вакансию не выбрали осознанно.
                                    const other = journalVacancyNote(row, journal);
                                    const line = attendanceLine(row.marks);
                                    const phone = byDigits ? row.phone_pretty || row.phone || '' : '';
                                    return (
                                        <li key={row.card_id} className="flex items-center gap-3 px-3.5 py-2">
                                            <button type="button" onClick={() => onOpenCard?.(row.card_id)}
                                                    className="min-w-0 grow basis-0 rounded-lg text-left transition hover:text-blue-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/70">
                                                <span className={`block truncate text-[13.5px] font-medium ${row.markable ? 'text-slate-900' : 'text-slate-500'}`}>{name}</span>
                                                {/* На телефоне точек-дней нет — итог «был 3 из 4» строкой под именем. */}
                                                {(note || line || phone || other) && (
                                                    <span className="block truncate text-[12px] text-slate-500">
                                                        {phone && <span className="tabular-nums">{phone}</span>}
                                                        {note && `${phone ? ' · ' : ''}${note}`}
                                                        {other && (
                                                            <span className={other.chosen ? '' : 'text-amber-700'}>{note || phone ? ' · ' : ''}{other.text}</span>
                                                        )}
                                                        {line && <span className="sm:hidden">{note || phone || other ? ' · ' : ''}был {line}</span>}
                                                    </span>
                                                )}
                                            </button>
                                            <HistoryDots row={row} days={days.filter((item) => item.day <= today)} day={attestMode ? null : current} name={name} />
                                            {attestMode ? (
                                                row.attestable ? (
                                                    <MarkToggle value={attestationOf(row)} name={name} options={ATTEST_MARKS} what="Аттестация"
                                                                disabled={busy === row.card_id || busy === 'account'} onChange={(next) => attest(row, next)} />
                                                ) : (
                                                    <span className={`${MARK_WIDTH} shrink-0 pr-2 text-right text-[12.5px] text-slate-400`}
                                                          title={attestationOf(row) ? '' : 'Аттестацию отмечают тем, кто вышел на обучение'}>
                                                        {attestationOf(row) ? attestationLabel(attestationOf(row)) : '—'}
                                                    </span>
                                                )
                                            ) : cellMarkable(row, current, today, start) ? (
                                                <MarkToggle value={value} name={name} disabled={busy === row.card_id || busy === 'all' || busy === 'days'}
                                                            onChange={(next) => mark(row, next)} />
                                            ) : (
                                                <span className={`${MARK_WIDTH} shrink-0 pr-2 text-right text-[12.5px] text-slate-400`}>
                                                    {value === null ? '—' : markLabel(value)}
                                                </span>
                                            )}
                                            {canTransferRow(row, journal) || canRenameRow(row, journal) || canChangeVacancyRow(row, journal)
                                                || canDeleteAccountRow(row, journal) ? (
                                                <IosMenu label={`Действия: ${name}`} disabled={Boolean(busy)}
                                                         items={[
                                                             canTransferRow(row, journal) && { key: 'transfer', label: 'Перевести в другую группу', onSelect: () => setTransferring(row) },
                                                             canChangeVacancyRow(row, journal) && { key: 'vacancy', label: 'Сменить вакансию', onSelect: () => setRehiring(row) },
                                                             canRenameRow(row, journal) && { key: 'rename', label: 'Изменить ФИО', onSelect: () => setRenaming(row) },
                                                             canDeleteAccountRow(row, journal) && { key: 'account', label: 'Удалить учётку', danger: true, onSelect: () => setDeleting(row) },
                                                         ]} />
                                            ) : journal.transfer ? <span aria-hidden="true" className="w-8 shrink-0" /> : null}
                                        </li>
                                    );
                                })}
                            </ul>
                        )}
                        {elsewhereItems.length > 0 && (
                            <div>
                                <div className="mb-1.5 px-1 text-[12px] font-semibold text-slate-500">В других группах</div>
                                <ul className="divide-y divide-slate-200/60 overflow-hidden rounded-2xl bg-slate-50 ring-1 ring-slate-200/60">
                                    {elsewhereItems.map((item) => (
                                        <li key={item.card_id} className="flex items-center gap-3 px-3.5 py-2">
                                            <button type="button" onClick={() => onOpenCard?.(item.card_id)}
                                                    className="min-w-0 grow basis-0 rounded-lg text-left transition hover:text-blue-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/70">
                                                <span className="block truncate text-[13.5px] font-medium text-slate-900">{traineeName(item)}</span>
                                                <span className="block truncate text-[12px] text-slate-500 tabular-nums">
                                                    {journalElsewhereLine(item, { phone: byDigits })}
                                                </span>
                                            </button>
                                            {journal.transfer && (
                                                <button type="button" className={TOOLBAR_BTN} onClick={() => setPulling(item)} disabled={Boolean(busy)}>
                                                    Перевести сюда
                                                </button>
                                            )}
                                        </li>
                                    ))}
                                </ul>
                                {elsewhere?.more && (
                                    <div className="mt-1.5 px-1 text-[12px] text-slate-500">Показаны первые 20 — уточните запрос</div>
                                )}
                            </div>
                        )}
                    </div>
                )}
            </IosModal>
            <ConfirmDialog open={Boolean(pulling)} onClose={() => setPulling(null)} busy={busy === 'transfer'}
                           title="Перевести в эту группу?"
                           text={pulling ? `${traineeName(pulling)} — сейчас в «${pulling.group_name}»${pulling.trainer_name ? `, тренер ${pulling.trainer_name}` : ''}. ${
                               pulling.marks_total ? `Отметки журнала (${pulling.marks_total}) переедут вместе со стажёром.` : 'Отметок журнала пока нет.'}` : ''}
                           confirmLabel="Перевести" onConfirm={pull} />
            <TraineeNameDialog open={Boolean(renaming)} onClose={() => setRenaming(null)} initial={renaming?.full_name || ''} onSubmit={rename} />
            <TraineeVacancyDialog open={Boolean(rehiring)} onClose={() => setRehiring(null)} name={rehiring ? traineeName(rehiring) : ''}
                                  vacancies={boot?.dictionaries?.vacancies} current={rehiring?.vacancy_id || null}
                                  groupVacancy={journal?.group?.vacancy_id || null} onSubmit={changeVacancy} />
            <TransferDialog open={Boolean(transferring)} row={transferring} group={group} api={api} boot={boot} busy={busy === 'transfer'}
                            onClose={() => setTransferring(null)} onConfirm={transfer} />
            <ConfirmDialog open={Boolean(deleting)} onClose={() => setDeleting(null)} danger busy={busy === 'account'}
                           holdSeconds={ACCOUNT_DELETE_HOLD} title="Удалить учётку стажёра?" confirmLabel="Удалить" onConfirm={deleteAccount}
                           text={deleting ? `${traineeName(deleting)} больше не сможет войти в портал: учётка закроется и пропадёт из «Стажёров» в «Учёте `
                               + 'сотрудников». Карточка кандидата и отметки журнала останутся.' : ''} />
            <ConfirmDialog open={Boolean(removing)} onClose={() => setRemoving(null)} danger busy={busy === 'days'}
                           title={removing ? `Убрать день ${journalDayHead(removing.day).date}?` : ''}
                           text={removing ? `${removing.text}. Они будут сняты вместе с днём.` : ''}
                           confirmLabel="Убрать" onConfirm={() => removeDay(removing.day, true)} />
        </>
    );
};

export default GroupJournal;
