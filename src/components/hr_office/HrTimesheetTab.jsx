import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ChevronLeft, ChevronRight, Download, History, Hourglass, Loader2, Lock, MoreHorizontal, Printer, Unlock } from 'lucide-react';
import InfoHint, { InfoHintLines } from '../common/InfoHint';
import CustomSelect from '../ui/CustomSelect';
import IosDatePicker from '../ui/DatePicker';
import { IosMenu, IosModal, IosPager, iosBtnGhost, iosBtnPrimary, iosBtnSecondary, iosCard } from '../ui/ios';
import { blobErrorText, cellTone, dateText, errorText, hasDayFacts, minutesText, monthBounds, monthLabel, periodText, shiftMonth, todayIso } from './hrOffice';
import { CELL_TONE, Empty, FIELD, Loading, OriginalSource, OriginalWaitMark, PAGE_SIZE, TOOLBAR_BTN, TOOLBAR_BTN_PRIMARY, pagerProps, useNarrowScreen, useReloadOnRules, useSheetState } from './hrUi';
import { PersonMonthSheet, TimesheetPhoneList } from './HrTimesheetPhone';
import HrJournalSheet from './HrJournalSheet';
import HrOriginalsSheet from './HrOriginalsSheet';

/*
 * Табель учёта рабочего времени (ТЗ п. 6–10). Ячейка — как в табеле HR: часы по графику
 * у «Работает», «В» — выходной или праздник, «О»/«А»/«Б» — по статусу. Под ячейкой —
 * минуты опоздания по «Отметкам» (со знаком минус, как в образце). Нажатие на день — окно
 * дня: приход и уход против плана, опоздание и переработка; в конце строки — сколько раз
 * за месяц опоздал и переработал и сколько минут (владелец, 15.12.2026). Любую ячейку HR
 * правит руками (правка помечена точкой и главнее расчёта), закрытый месяц отдаётся из
 * снимка и не меняется — его дни открываются только посмотреть.
 */
const QUICK = ['8', 'В', 'О', 'А', 'Б'];

function defaultMonth() {
    const today = todayIso();
    // В первые дни месяца табель собирают за прошлый.
    return Number(today.slice(8, 10)) <= 10 ? shiftMonth(today.slice(0, 7), -1) : today.slice(0, 7);
}

function escapeHtml(text) {
    return String(text ?? '').replace(/[&<>"]/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[ch]));
}

/* Печать — отдельной страницей с одной таблицей, как табель HR («Приложение 2», лист « 2026»):
   Times New Roman, сиреневая шапка, отдел — подписью поперёк своих строк, на человека две строки
   (дни и минуты под ними), выходные голубые, «О» зелёная, «А» жёлтая, «Прием дд/мм/гггг» поверх
   дней до приема. Печатать весь портал с меню незачем. */
const HR_SHEET = { head: '#B3A2C7', off: '#92CDDC', plan: '#D7E4BD', О: '#92D050', А: '#FFFF00', Б: '#F4B6B6' };

function slashDate(iso) {
    const [year, month, day] = String(iso || '').slice(0, 10).split('-');
    return year && month && day ? `${day}/${month}/${year}` : '';
}

function printModel(model, people) {
    const win = window.open('', '_blank');
    if (!win) return false;
    const days = model.days;
    const off = (day) => day.weekend || day.holiday;
    const dayHead = days.map((day) => `<th class="d${off(day) ? ' we' : ''}">${day.day}</th>`).join('');
    const weekHead = days.map((day) => `<th class="d${off(day) ? ' we' : ''}">${escapeHtml(day.weekday)}</th>`).join('');
    let number = 0;
    const body = model.groups.map((group) => {
        const members = group.people.filter((person) => people.has(person.user_id));
        if (!members.length) return '';
        return members.map((person, index) => {
            number += 1;
            const cells = person.cells;
            const top = [];
            for (let i = 0; i < cells.length; i += 1) {
                const cell = cells[i];
                if (cell.out && !cell.v && !cell.edited) {
                    let end = i;
                    while (end + 1 < cells.length && cells[end + 1].out === cell.out && !cells[end + 1].v && !cells[end + 1].edited) end += 1;
                    const text = cell.out === 'hire' ? `Прием ${slashDate(person.hired_on)}` : `Увольнение ${slashDate(person.dismissed_on)}`;
                    top.push(`<td class="v" colspan="${end - i + 1}">${escapeHtml(text.trim())}</td>`);
                    i = end;
                } else {
                    const value = String(cell.v ?? '');
                    const tone = HR_SHEET[value] ? ` style="background:${HR_SHEET[value]}"` : (value === 'В' ? ` style="background:${HR_SHEET.off}"` : '');
                    top.push(`<td class="v"${tone}>${escapeHtml(value.replace('.', ','))}</td>`);
                }
            }
            const bottom = cells.map((cell) => `<td class="m">${cell.m === null || cell.m === undefined ? '' : escapeHtml(cell.m)}</td>`).join('');
            const comment = person.note || (person.overwork ? `Переработка ${person.overwork} мин` : '');
            const label = String(person.contract_label || '').replace(/[«»]/g, ' ').replace(/\s+/g, ' ').trim();
            const groupCell = index === 0
                ? `<td rowspan="${members.length * 2}" class="g"><div>${escapeHtml(group.name)}</div></td>` : '';
            return `<tr>${groupCell}<td rowspan="2">${number}</td><td rowspan="2" class="l">${escapeHtml(person.job_title)}</td>`
                + `<td rowspan="2" class="l">${escapeHtml(person.name)}</td><td rowspan="2">${escapeHtml(label)}</td>`
                + `<td rowspan="2" class="p">${escapeHtml(person.schedule)}</td><td rowspan="2" class="p">${person.plan_days}</td>`
                + `<td rowspan="2" class="p">${String(person.plan_hours).replace('.', ',')}</td>${top.join('')}`
                + `<td rowspan="2">${person.totals.shifts}</td><td rowspan="2">${String(person.totals.hours).replace('.', ',')}</td>`
                + `<td rowspan="2">${person.totals.absences}</td><td rowspan="2">${person.totals.minutes}</td>`
                + `<td rowspan="2" class="c">${escapeHtml(comment)}</td></tr><tr>${bottom}</tr>`;
        }).join('');
    }).join('');
    win.document.write(`<!doctype html><html><head><meta charset="utf-8"><title>Табель ${escapeHtml(model.project)} ${escapeHtml(model.title)}</title>
<style>@page{size:A4 landscape;margin:7mm}body{margin:0;font:8px "Times New Roman",Times,serif;color:#000}
table{border-collapse:collapse;width:100%}td,th{border:1px solid #000;padding:1px 2px;text-align:center;vertical-align:middle}
thead th{background:${HR_SHEET.head};font-weight:700}thead th.d{background:#fff}thead th.we{background:${HR_SHEET.off}}
.l{text-align:left}.p{background:${HR_SHEET.plan}}.m{height:9px}.c{text-align:center;font-size:9px}
.g{font-weight:700;border-width:2px;width:16px}.g div{writing-mode:vertical-rl;transform:rotate(180deg);margin:auto}
thead{display:table-header-group}tr{page-break-inside:avoid}</style></head><body>
<table><thead><tr><th rowspan="2">Отдел</th><th rowspan="2"></th><th rowspan="2">Должность</th><th rowspan="2">Ф.И.О должностного лица</th>
<th rowspan="2">ТД/ГПХ</th><th rowspan="2">график</th><th rowspan="2">кол-во рабочих дней план</th><th rowspan="2">план часов</th>${dayHead}
<th rowspan="2">кол-во отработанных смен</th><th rowspan="2">КОЛИЧЕСТВО ОТРАБОТАННЫХ ЧАСОВ</th><th rowspan="2">кол-во пропусков/отпуск/бс/б</th>
<th rowspan="2">итого минут опозданий/переработок</th><th rowspan="2">Комментарии, переработки</th></tr><tr>${weekHead}</tr></thead>
<tbody>${body}</tbody></table>
<script>window.onload=()=>{window.print()}</script></body></html>`);
    win.document.close();
    return true;
}

/* Б/С этого дня, которому нужен бумажный оригинал заявления (порядок HR, 03.12.2026): ждёт — кнопка
   «Оригинал получен», и за дни периода встанет «А»; получен — кто отметил и «Снять отметку» на случай ошибки. */
function OriginalBox({ api, toast, original, onDone }) {
    const [busy, setBusy] = useState(false);
    const send = async (received) => {
        setBusy(true);
        try {
            await api.post(`/originals/${original.id}`, { received });
            onDone();
        } catch (requestError) {
            toast?.(errorText(requestError, 'Не получилось'), 'error');
            setBusy(false);
        }
    };
    const title = `${original.label} · ${periodText(original.start, original.end)}`;
    if (original.wait) {
        return (
            <div className="rounded-xl bg-amber-50/70 px-3.5 py-3 ring-1 ring-amber-100">
                <div className="text-[13px] font-semibold tabular-nums text-slate-800">{title}</div>
                <div className="mt-0.5 text-[12.5px] leading-snug text-slate-600">
                    Ждёт оригинала заявления. Отметьте его полученным — за эти дни встанет «А».
                </div>
                <OriginalSource item={original} className="mt-0.5 text-[12px] text-slate-500" />
                <button type="button" className={`${iosBtnPrimary} mt-2.5 w-full`} disabled={busy} onClick={() => send(true)}>
                    {busy && <Loader2 size={14} className="animate-spin" />} Оригинал получен
                </button>
            </div>
        );
    }
    return (
        /* Столбиком, как и «ждёт»: кнопка справа зажимала текст — ФИО рвалось на три строки. */
        <div className="rounded-xl bg-slate-50 px-3.5 pb-1.5 pt-3 ring-1 ring-slate-100">
            <div className="text-[13px] font-medium tabular-nums text-slate-700">{title}</div>
            <div className="mt-0.5 text-[12px] text-slate-500">
                Оригинал получен{original.received_by ? `: ${original.received_by}` : ''}
                {original.received_at && <span className="whitespace-nowrap"> · {dateText(original.received_at)}</span>}
            </div>
            <button type="button" className={`${iosBtnGhost} -mx-3 mt-0.5`} disabled={busy} onClick={() => send(false)}>
                {busy && <Loader2 size={14} className="animate-spin" />} Снять отметку
            </button>
        </div>
    );
}

/* Расшифровки окна дня под «i» (владелец 15.12.2026: «не понятно — нужны значки i, расшифровка»).
   Строка «Название — смысл» выходит с жирным названием; в пояснении без названия « — » не ставить. */
const FACTS_HINT = [
    'Приход и уход — первая и последняя отметка за день; серым под ними — время смены по плану',
    'Опоздание — на сколько минут позже начала смены пришёл',
    'Переработка — сколько отработано сверх плана, без обеда; считается, когда есть и приход, и уход',
    'Это данные «Отметок» как есть: правка HR их не меняет.',
];
const VALUE_HINT_TAIL = 'Можно вписать своё: число часов (4 или 7,5) или букву. Правка HR главнее расчёта, в табеле у неё синяя точка.';
const MINUTES_HINT = [
    '−15 — опоздание на 15 минут; обычно его ставят «Отметки»',
    '+40 — переработка за день, 40 минут',
    'Пусто — опоздания нет, например по уважительной причине',
    'Текст — короткая пометка, например «в офисе»',
    'Отсюда считаются «Опоздания» и «Переработки» в конце строки табеля.',
];
const COMPUTED_HINT = 'Что табель ставит сам: по графику, статусам и «Отметкам». Если значение или минуты изменены вручную, '
    + '«Вернуть расчёт» снимет правку.';

/* Подпись блока окна дня с «i»: расшифровка открывается наведением или касанием, а не стоит строкой под полем. */
function WindowLabel({ text, lines }) {
    return (
        <div className="flex items-center px-1 text-[12px] font-medium text-slate-500">
            <span className="whitespace-nowrap">{text}</span>
            <InfoHint title={text} side="left" className="ml-1.5 align-middle"><InfoHintLines lines={lines} /></InfoHint>
        </div>
    );
}

function FactTile({ label, value, tone, note = '' }) {
    return (
        <div className="min-w-0 grow basis-0 rounded-2xl bg-white px-3.5 py-2.5 ring-1 ring-slate-200/70">
            <div className="text-[12px] text-slate-500">{label}</div>
            <div className={`mt-0.5 truncate text-[19px] font-semibold leading-tight tabular-nums ${tone}`}>{value}</div>
            {note && <div className="mt-0.5 text-[11px] text-slate-400">{note}</div>}
        </div>
    );
}

function FactRow({ label, value, hint = '' }) {
    return (
        <div className="flex items-center justify-between gap-3 px-3.5 py-2.5">
            <span className="text-[13.5px] text-slate-600">{label}</span>
            <span className="text-right">
                <span className="block text-[13.5px] font-medium tabular-nums text-slate-900">{value}</span>
                {hint && <span className="block text-[11.5px] tabular-nums text-slate-400">{hint}</span>}
            </span>
        </div>
    );
}

const normText = (hours) => `${String(hours).replace('.', ',')} ч`;

/* День по «Отметкам» — что было на самом деле, без правок HR: опоздание и переработка плитками,
   приход и уход против плана — строками, как в карточке дня «Отметок». Переработка считается,
   когда есть и приход, и уход; сегодня до ухода её ещё нет. */
function DayFacts({ cell, live }) {
    const fact = cell.fact || {};
    if (!fact.in && !fact.out) {
        const plan = fact.plan_in && fact.plan_out ? `Смена по плану ${fact.plan_in}–${fact.plan_out}` : '';
        return (
            <div className="rounded-2xl bg-white px-3.5 py-3 ring-1 ring-slate-200/70">
                <div className="flex items-center gap-2 text-[13.5px] text-slate-700">
                    {cell.no_marks && <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-amber-400" />}
                    {live ? 'Отметок пока нет' : 'Отметок за день нет'}
                </div>
                {(plan || fact.norm) && (
                    <div className="mt-0.5 text-[12px] tabular-nums text-slate-500">{plan || `Норма ${normText(fact.norm)}`}</div>
                )}
            </div>
        );
    }
    const overOpen = !fact.out;
    return (
        <div className="flex flex-col gap-2">
            <div className="flex gap-2">
                <FactTile label="Опоздание" value={fact.late ? minutesText(fact.late) : 'Нет'}
                          tone={fact.late ? 'text-rose-600' : 'text-slate-400'} />
                <FactTile label="Переработка" value={overOpen ? '—' : (fact.over ? minutesText(fact.over) : 'Нет')}
                          tone={fact.over ? 'text-slate-900' : 'text-slate-400'} note={overOpen && live ? 'после ухода' : ''} />
            </div>
            <div className="divide-y divide-slate-100 rounded-2xl bg-white ring-1 ring-slate-200/70">
                <FactRow label="Приход" value={fact.in || '—'}
                         hint={fact.plan_in ? `план ${fact.plan_in}` : (fact.norm ? `норма ${normText(fact.norm)}` : '')} />
                <FactRow label="Уход" value={fact.out || '—'}
                         hint={fact.plan_out ? `план ${fact.plan_out}` : (overOpen && !live ? 'нет отметки' : '')} />
            </div>
        </div>
    );
}

/* Конец строки: сколько раз за месяц и сколько всего — число, а под ним время, как минуты под днём.
   У снимков, закрытых до 15.12.2026, переработка по дням не записана — там только время. */
function MonthCount({ count, minutes, late = false }) {
    if (!minutes) return <span className="text-[12.5px] text-slate-300">0</span>;
    const text = minutesText(minutes);
    return (
        <span className="flex flex-col items-center gap-0.5 leading-none" title={count == null ? text : `${count} · ${text}`}>
            <span className={`text-[12.5px] font-semibold tabular-nums ${late ? 'text-rose-500' : 'text-slate-800'}`}>
                {count == null ? text : count}
            </span>
            {count != null && (
                <span className={`whitespace-nowrap text-[10.5px] tabular-nums ${late ? 'text-rose-400' : 'text-slate-500'}`}>{text}</span>
            )}
        </span>
    );
}

function CellEditor({ open = true, api, toast, target, legend = [], onClose, onSaved }) {
    const { person, day, cell, month, readOnly = false } = target;
    const original = cell.original ? (person.originals || []).find((item) => item.id === cell.original.id) : null;
    const [value, setValue] = useState(cell.v ?? '');
    const [minutes, setMinutes] = useState(cell.m === null || cell.m === undefined ? '' : String(cell.m));
    const [busy, setBusy] = useState(false);
    const changedValue = String(value) !== String(cell.v ?? '');
    const changedMinutes = minutes !== (cell.m === null || cell.m === undefined ? '' : String(cell.m));

    const send = async (body) => api.put('/timesheet/cell', { user_id: person.user_id, day: day.date, ...body });
    const save = async () => {
        setBusy(true);
        try {
            if (changedValue) await send({ field: 'value', value, computed: cell.cv });
            if (changedMinutes) await send({ field: 'minutes', value: minutes, computed: cell.cm });
            onSaved();
        } catch (requestError) {
            toast?.(errorText(requestError, 'Не сохранилось'), 'error');
            setBusy(false);
        }
    };
    const reset = async () => {
        setBusy(true);
        try {
            await send({ field: 'value', reset: true, computed: cell.cv });
            await send({ field: 'minutes', reset: true, computed: cell.cm });
            onSaved();
        } catch (requestError) {
            toast?.(errorText(requestError, 'Не получилось'), 'error');
            setBusy(false);
        }
    };
    const computedText = [cell.cv || 'пусто', cell.cm ? `${cell.cm} мин` : ''].filter(Boolean).join(' · ');
    const hasMinutes = cell.m !== null && cell.m !== undefined && cell.m !== '';
    const tableText = [cell.v || 'пусто', hasMinutes ? `${cell.m}${typeof cell.m === 'number' ? ' мин' : ''}` : '']
        .filter(Boolean).join(' · ');
    // Сегодняшний день ещё идёт: переработка будет после ухода, а «нет отметок» — «пока нет».
    const live = !readOnly && day.date === todayIso();
    /* Закрытый месяц: окно только показывает день — правки выключены вместе с таблицей. */
    const footer = readOnly ? (
        <div className="flex justify-end">
            <button type="button" className={iosBtnPrimary} onClick={onClose}>Готово</button>
        </div>
    ) : (
        <div className="flex items-center justify-between gap-2">
            {cell.edited
                ? <button type="button" className={iosBtnGhost} onClick={reset} disabled={busy}>Вернуть расчёт</button>
                : <span />}
            <div className="flex gap-2">
                <button type="button" className={iosBtnSecondary} onClick={onClose} disabled={busy}>Отмена</button>
                <button type="button" className={iosBtnPrimary} onClick={save} disabled={busy || (!changedValue && !changedMinutes)}>
                    {busy && <Loader2 size={14} className="animate-spin" />} Сохранить
                </button>
            </div>
        </div>
    );
    return (
        <IosModal open={open} onClose={onClose} maxWidth="max-w-sm" title={person.name}
                  subtitle={`${dateText(day.date)} · ${day.weekday}${month ? '' : ''}`}
                  footer={footer}>
            <div className="space-y-3">
                {original && !readOnly && <OriginalBox api={api} toast={toast} original={original} onDone={onSaved} />}
                {hasDayFacts(cell) && (
                    <div className="space-y-1">
                        <WindowLabel text="По «Отметкам»" lines={FACTS_HINT} />
                        <DayFacts cell={cell} live={live} />
                    </div>
                )}
                {readOnly ? (
                    cell.edited && <div className="px-1 text-[12px] text-slate-500">В табеле — правка HR: {tableText}</div>
                ) : (
                    <>
                        <div className="space-y-1">
                            <WindowLabel text="Значение дня"
                                         lines={[...legend.map((item) => `${item.code} — ${item.text}`), VALUE_HINT_TAIL]} />
                            <div className="flex gap-1.5">
                                {QUICK.map((item) => (
                                    <button key={item} type="button" onClick={() => setValue(item)}
                                            className={`h-9 flex-1 rounded-xl text-[13.5px] font-semibold transition ${String(value) === item ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-700 hover:bg-slate-200'}`}>
                                        {item}
                                    </button>
                                ))}
                            </div>
                            <input className={FIELD} value={value} onChange={(event) => setValue(event.target.value)}
                                   placeholder="Часы числом или буква" aria-label="Значение дня" />
                        </div>
                        <div className="space-y-1">
                            <WindowLabel text="Под ячейкой" lines={MINUTES_HINT} />
                            <input className={FIELD} value={minutes} onChange={(event) => setMinutes(event.target.value)}
                                   placeholder="Минуты: −15 опоздание, +40 переработка" aria-label="Минуты" />
                        </div>
                        <div className="flex items-center px-1 text-[12px] text-slate-500">
                            <span>По расчёту: {computedText}</span>
                            <InfoHint title="По расчёту" text={COMPUTED_HINT} side="left" className="ml-1.5 align-middle" />
                        </div>
                    </>
                )}
                {cell.edited && (cell.edited_by || cell.edited_at) && (
                    <div className="px-1 text-[12px] text-slate-500">
                        Изменено: {[cell.edited_by, dateText(cell.edited_at)].filter(Boolean).join(' · ')}
                        {cell.edited_at ? ` ${String(cell.edited_at).slice(11, 16)}` : ''}
                    </div>
                )}
            </div>
        </IosModal>
    );
}

function NoteEditor({ open = true, api, toast, target, onClose, onSaved }) {
    const { person, month } = target;
    const [note, setNote] = useState(person.note || '');
    const [busy, setBusy] = useState(false);
    const save = async () => {
        setBusy(true);
        try {
            await api.put('/timesheet/note', { user_id: person.user_id, month, note });
            onSaved();
        } catch (requestError) {
            toast?.(errorText(requestError, 'Не сохранилось'), 'error');
            setBusy(false);
        }
    };
    return (
        <IosModal open={open} onClose={onClose} maxWidth="max-w-sm" title="Комментарий" subtitle={person.name}
                  footer={(
                      <div className="flex justify-end gap-2">
                          <button type="button" className={iosBtnSecondary} onClick={onClose} disabled={busy}>Отмена</button>
                          <button type="button" className={iosBtnPrimary} onClick={save} disabled={busy}>Сохранить</button>
                      </div>
                  )}>
            <textarea className={`${FIELD} min-h-[90px]`} value={note} onChange={(event) => setNote(event.target.value)}
                      placeholder={person.note_auto || 'Например, переработка или причина неявки'} maxLength={300} />
            {person.note_auto && <div className="mt-2 px-1 text-[12px] text-slate-500">Без своего текста: {person.note_auto}</div>}
        </IosModal>
    );
}

export default function HrTimesheetTab({ api, boot, toast, rulesVersion }) {
    const [month, setMonth] = useState(defaultMonth);
    const [project, setProject] = useState('ЦО');
    const [until, setUntil] = useState('');
    const [chosen, setChosen] = useState([]);
    const [model, setModel] = useState(null);
    const [loading, setLoading] = useState(false);
    const [error, setError] = useState('');
    const [busy, setBusy] = useState('');
    // Окна держатся в дереве, пока доигрывают уход (hrUi.useSheetState): закрываются плавно.
    const [editCell, keptCell, openCell, closeCell, , cellToken] = useSheetState(null);
    const [editNote, keptNote, openNote, closeNote, , noteToken] = useSheetState(null);
    const [confirmClose, setConfirmClose] = useState(false);
    const [journal, keptJournal, openJournal, closeJournal, , journalToken] = useSheetState(false);
    const [monthPersonId, keptMonthPerson, openMonthPerson, closeMonthPerson, , monthToken] = useSheetState(null);
    const [originalsOpen, keptOriginals, openOriginals, closeOriginals, , originalsToken] = useSheetState(false);
    const narrow = useNarrowScreen();
    /* Б/С и приостановления без оригинала заявления — по всей компании, не только этот месяц: кнопка
       со счётчиком видна, пока такие есть (порядок HR, 03.12.2026). */
    const [originals, setOriginals] = useState([]);
    const loadOriginals = useCallback(() => {
        api.get('/originals').then(({ data }) => setOriginals(data?.items || [])).catch(() => {});
    }, [api]);
    useEffect(() => { loadOriginals(); }, [loadOriginals]);

    const params = useMemo(() => ({ month, project, ...(until ? { until } : {}) }), [month, project, until]);
    // Ответ применяется, только если он на последний запрос: быстрое листание месяцев иначе
    // ставило бы под «Сентябрём» октябрьскую таблицу, и правки уходили бы не в тот месяц.
    const requestRef = useRef(0);
    const load = useCallback(() => {
        const request = requestRef.current + 1;
        requestRef.current = request;
        setLoading(true);
        api.get('/timesheet', params)
            .then(({ data }) => { if (requestRef.current === request) { setModel(data); setError(''); } })
            .catch((requestError) => {
                if (requestRef.current !== request) return;
                setModel(null);
                setError(errorText(requestError, 'Табель не собрался'));
            })
            .finally(() => { if (requestRef.current === request) setLoading(false); });
    }, [api, params]);
    useEffect(() => { load(); }, [load]);
    useReloadOnRules(rulesVersion, load);
    // Месяц и проект меняются вместе с отбором людей и датой «по» — одним обновлением, чтобы
    // не уходил запрос со старой датой «по», которая уже вне нового месяца.
    const changeMonth = (delta) => { setChosen([]); setUntil(''); setMonth((value) => shiftMonth(value, delta)); };
    const changeProject = (value) => { setChosen([]); setUntil(''); setProject(value); };

    const everyone = useMemo(() => (model?.groups || []).flatMap((group) => group.people), [model]);
    const shown = useMemo(() => new Set(chosen.length ? chosen : everyone.map((person) => person.user_id)), [chosen, everyone]);
    /* На экране — по 50 человек на странице (владелец 12.11.2026: «нормальная пагинация»); группа,
       разрезанная страницей, повторяет заголовок. Печать и Excel — весь отбор, не страница. */
    const rows = useMemo(() => (model?.groups || []).flatMap((group) => {
        const members = group.people.filter((person) => shown.has(person.user_id));
        return members.map((person) => ({ group: group.name, count: members.length, person }));
    }), [model, shown]);
    const pageKey = `${model?.month}|${model?.project}|${chosen.join(',')}`;
    const [pageState, setPageState] = useState({ key: pageKey, number: 1 });
    const pageCount = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
    const page = pageState.key === pageKey ? Math.min(pageState.number, pageCount) : 1;
    const pageGroups = useMemo(() => {
        const out = [];
        rows.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE).forEach((row) => {
            const last = out[out.length - 1];
            if (last && last.name === row.group) last.people.push(row.person);
            else out.push({ name: row.group, count: row.count, people: [row.person] });
        });
        return out;
    }, [rows, page]);
    const bounds = monthBounds(month);
    const closed = model?.closed;
    /* Пока собирается другой месяц или проект, на экране ещё прежняя таблица: править её ячейки,
       комментарии и закрывать месяц нельзя — правка ушла бы в новый месяц, а «Закрыть» решало бы
       по чужому «закрыт / не закрыт». Действия берут месяц и проект из самой таблицы. */
    const stale = loading || !model || model.month !== month || model.project !== project;

    const exportExcel = async () => {
        setBusy('excel');
        try {
            const query = new URLSearchParams(params);
            chosen.forEach((id) => query.append('user_id', id));
            await api.download('get', `/timesheet/export?${query.toString()}`, { fallback: `Табель ${project} ${monthLabel(month)}.xlsx` });
        } catch (requestError) {
            toast?.(await blobErrorText(requestError, 'Файл не собрался'), 'error');
        } finally {
            setBusy('');
        }
    };
    const toggleClose = async () => {
        setBusy('close');
        try {
            if (closed) await api.del('/timesheet/close', { month: model.month, project: model.project });
            else await api.post('/timesheet/close', { month: model.month, project: model.project });
            setConfirmClose(false);
            load();
        } catch (requestError) {
            toast?.(errorText(requestError, 'Не получилось'), 'error');
        } finally {
            setBusy('');
        }
    };

    const projectOptions = (boot.projects || []).map((item) => ({ value: item, label: item }));
    const peopleOptions = everyone.map((person) => ({ value: person.user_id, label: person.name, meta: person.job_title }));
    const legend = (boot.legend || []).map((item) => `${item.code} — ${item.text}`).join('\n')
        + '\nПесочные часы — Б/С или приостановление ждёт оригинала заявления: «А» встанет, когда HR отметит «Оригинал получен».'
        + '\nПод ячейкой — минуты опоздания по «Отметкам». Точка — ручная правка HR; янтарная — в «Отметках» нет отметок.'
        + '\nНажмите на день — приход и уход против плана, опоздание и переработка. «Опоздания» и «Переработки» в конце строки — сколько раз за месяц и сколько всего.'
        + '\nСегодняшний день — по отметкам на момент открытия, не старше 2 минут; янтарная точка — когда смена уже началась, а прихода нет.';

    const printNow = () => {
        if (model && !printModel(model, shown)) toast?.('Разрешите всплывающие окна для печати', 'warning');
    };
    /* День открывается правкой в открытом месяце и окном «посмотреть» в закрытом — если там есть
       что показать по «Отметкам». */
    const canOpenCell = (cell) => !stale && (!closed || hasDayFacts(cell));
    const openDay = (person, day, cell) => openCell({ person, day, cell, month: model.month, readOnly: Boolean(closed) });
    const closeOrReopen = () => (closed ? toggleClose() : setConfirmClose(true));
    /* Телефон: печать, журнал, Excel и закрытие месяца — одним меню «Действия», а не четырьмя рядами кнопок. */
    const actions = [
        originals.length > 0 && {
            key: 'originals', label: `Ждут оригинала · ${originals.length}`, icon: Hourglass, onSelect: () => openOriginals(true),
        },
        model && { key: 'print', label: 'Печать', icon: Printer, onSelect: printNow, separatorBefore: originals.length > 0 },
        { key: 'journal', label: 'Журнал', icon: History, onSelect: () => openJournal(true) },
        model && busy !== 'excel' && { key: 'excel', label: 'Excel', icon: Download, onSelect: exportExcel },
        model && !stale && !chosen.length && busy !== 'close' && {
            key: 'close', label: closed ? 'Открыть заново' : 'Закрыть месяц', icon: closed ? Unlock : Lock,
            onSelect: closeOrReopen, separatorBefore: true,
        },
    ];

    return (
        /* Столбик — flex/gap, а не space-y: окна ниже — его дети, и space-y дал бы им margin-top —
           затемнение начиналось бы на 12 px ниже верха экрана, над ним белая полоса. */
        <div className="flex flex-col gap-3">
            {/* Телефон — три строки: месяц и проект; «по дату» и люди; обозначения и «Действия». С 640 px
                обёртки строк растворяются (sm:contents) — и всё стоит в ряд, как на компьютере. */}
            <div className="flex flex-wrap items-center gap-2">
                <div className="flex w-full items-center gap-2 sm:contents">
                    <div className="flex h-10 min-w-0 grow items-center justify-between rounded-xl bg-white ring-1 ring-slate-200/70 sm:h-9 sm:grow-0">
                        <button type="button" className="grid h-10 w-10 place-items-center text-slate-500 hover:text-slate-800 sm:h-9 sm:w-9"
                                onClick={() => changeMonth(-1)} aria-label="Прошлый месяц">
                            <ChevronLeft size={16} />
                        </button>
                        <span className="min-w-28 text-center text-[14px] font-medium text-slate-800 sm:min-w-32 sm:text-[13.5px]">{monthLabel(month)}</span>
                        <button type="button" className="grid h-10 w-10 place-items-center text-slate-500 hover:text-slate-800 sm:h-9 sm:w-9"
                                onClick={() => changeMonth(1)} aria-label="Следующий месяц">
                            <ChevronRight size={16} />
                        </button>
                    </div>
                    <div className="w-28 shrink-0 sm:w-40">
                        <CustomSelect variant="ios" value={project} onChange={changeProject} options={projectOptions} className="w-full" ariaLabel="Проект" />
                    </div>
                </div>
                <div className="flex w-full items-center gap-2 sm:contents">
                    <div className="min-w-0 grow basis-0 sm:w-48 sm:grow-0 sm:basis-auto">
                        <IosDatePicker value={until} onChange={setUntil} min={bounds.from} max={bounds.to} allowEmpty
                                       placeholder={narrow ? "Весь месяц" : "По конец месяца"} ariaLabel="По какую дату" className="w-full" />
                    </div>
                    <div className="min-w-0 grow basis-0 sm:w-56 sm:grow-0 sm:basis-auto">
                        <CustomSelect variant="ios" multiple value={chosen} onChange={setChosen} options={peopleOptions}
                                      placeholder="Все сотрудники" searchable bulkActions className="w-full" ariaLabel="Сотрудники"
                                      renderValue={(values) => (values.length ? `Выбрано: ${values.length}` : 'Все сотрудники')} />
                    </div>
                </div>
                <div className="flex w-full items-center justify-between gap-2 sm:contents">
                    <span className="flex items-center gap-1.5 text-[13px] text-slate-500">
                        <span className="sm:hidden">Обозначения</span>
                        {/* Строки легенды — каждая своей строкой: одним абзацем «8 — … В — … О — …» не читалось. */}
                        <InfoHint title="Обозначения"><span className="whitespace-pre-line">{legend}</span></InfoHint>
                    </span>
                    <div className="sm:hidden">
                        <IosMenu label="Действия табеля" align="right" items={actions}
                                 trigger={{ icon: <MoreHorizontal size={16} />, text: 'Действия', className: TOOLBAR_BTN }} />
                    </div>
                </div>
                <div className="ml-auto hidden flex-wrap gap-2 sm:flex">
                    {originals.length > 0 && (
                        <button type="button" className={TOOLBAR_BTN} onClick={() => openOriginals(true)}>
                            <Hourglass size={15} className="text-amber-600" /> Ждут оригинала · {originals.length}
                        </button>
                    )}
                    <button type="button" className={TOOLBAR_BTN} onClick={printNow} disabled={!model}>
                        <Printer size={15} /> Печать
                    </button>
                    <button type="button" className={TOOLBAR_BTN} onClick={() => openJournal(true)}>
                        <History size={15} /> Журнал
                    </button>
                    <button type="button" className={TOOLBAR_BTN} onClick={exportExcel} disabled={!model || busy === 'excel'}>
                        {busy === 'excel' ? <Loader2 size={15} className="animate-spin" /> : <Download size={15} />} Excel
                    </button>
                    {!chosen.length && (
                        <button type="button" className={closed ? TOOLBAR_BTN : TOOLBAR_BTN_PRIMARY}
                                onClick={closeOrReopen} disabled={!model || stale || busy === 'close'}>
                            {closed ? <Unlock size={15} /> : <Lock size={15} />} {closed ? 'Открыть заново' : 'Закрыть месяц'}
                        </button>
                    )}
                </div>
            </div>

            {closed && (
                <div className={`${iosCard} px-4 py-2.5 text-[13px] text-slate-600`}>
                    Табель закрыт{closed.by ? ` · ${closed.by}` : ''}{closed.at ? ` · ${dateText(closed.at)}` : ''}: показан снимок, правки выключены.
                </div>
            )}
            {model && model.facts_ok === false && (
                <div className={`${iosCard} px-4 py-2.5 text-[13px] text-amber-700`}>
                    «Отметки» сейчас не прочитались — опозданий и личных графиков в табеле нет. Закрыть месяц можно, когда они загрузятся.
                </div>
            )}
            {model?.pending_days?.length > 0 && (
                <div className={`${iosCard} px-4 py-2.5 text-[13px] text-amber-700`}>
                    «Отметки» ещё не собрали {model.pending_days.length} дн. — опоздания за них появятся позже.
                </div>
            )}
            {model?.live_failed && (
                <div className={`${iosCard} px-4 py-2.5 text-[13px] text-amber-700`}>
                    Сегодняшние отметки сейчас не загрузились — опоздания за сегодня появятся при следующем открытии.
                </div>
            )}
            {error && <div className={`${iosCard} p-4 text-[13.5px] text-rose-600`}>{error}</div>}
            {!model && loading && <Loading text="Собираем табель…" />}
            {model && (
                /* Другой месяц или проект — таблица проявляется заново (key), а не подменяется за кадр;
                   пока грузится — прежняя чуть гаснет. */
                <div key={`${model.month}|${model.project}`}
                     className={`${iosCard} relative overflow-hidden transition-opacity duration-200 motion-safe:animate-fade-in-soft ${loading ? 'opacity-60' : ''}`}>
                    {narrow ? (
                        <>
                            <TimesheetPhoneList groups={pageGroups} onOpen={openMonthPerson} />
                            {everyone.length === 0 && <Empty>В проекте «{project}» за этот месяц никого нет</Empty>}
                        </>
                    ) : (
                    <div className="max-h-[calc(100vh-230px)] overflow-auto">
                        <table className="border-separate border-spacing-0 text-left">
                            <thead className="sticky top-0 z-20 bg-white">
                                <tr className="text-[11px] font-semibold text-slate-500">
                                    <th className="sticky left-0 z-30 w-56 min-w-56 border-b border-r border-slate-100 bg-white px-3 py-2">Сотрудник</th>
                                    <th className="border-b border-slate-100 px-2 py-2 text-center" title="Плановых рабочих дней / часов">План</th>
                                    {model.days.map((day) => (
                                        <th key={day.date} className={`min-w-10 border-b border-l border-slate-100 px-0.5 py-1.5 text-center ${day.weekend || day.holiday ? 'bg-slate-50 text-slate-400' : ''}`}
                                            title={day.holiday ? 'Праздник' : undefined}>
                                            <div className={`text-[12.5px] ${day.holiday ? 'text-rose-400' : 'text-slate-700'}`}>{day.day}</div>
                                            <div className="text-[10px] font-medium">{day.weekday}</div>
                                        </th>
                                    ))}
                                    {['Смен', 'Часов', 'Пропуск.', 'Опоздания', 'Переработки', 'Комментарий'].map((label) => (
                                        <th key={label} className="border-b border-l border-slate-100 px-2 py-2 text-center">{label}</th>
                                    ))}
                                </tr>
                            </thead>
                            <tbody>
                                {pageGroups.map((group) => {
                                    const { people } = group;
                                    return (
                                        <React.Fragment key={group.name}>
                                            <tr>
                                                <td colSpan={model.days.length + 8}
                                                    className="sticky left-0 border-b border-slate-100 bg-slate-50/80 px-3 py-1.5 text-[11.5px] font-semibold uppercase tracking-wide text-slate-500">
                                                    {group.name} · {group.count}
                                                </td>
                                            </tr>
                                            {people.map((person) => (
                                                <tr key={person.user_id} className="align-top">
                                                    <td className="sticky left-0 z-10 border-b border-r border-slate-100 bg-white px-3 py-2">
                                                        <div className="max-w-56 truncate text-[13px] font-medium text-slate-900">{person.name}</div>
                                                        <div className="max-w-56 truncate text-[11.5px] text-slate-500">
                                                            {[person.job_title, person.contract_label].filter(Boolean).join(' · ')}
                                                        </div>
                                                    </td>
                                                    <td className="whitespace-nowrap border-b border-slate-100 px-2 py-2 text-center text-[12px] text-slate-600">
                                                        <div>{person.plan_days} дн</div>
                                                        <div className="text-[11px] text-slate-400">{person.plan_hours} ч · {person.schedule || '—'}</div>
                                                    </td>
                                                    {person.cells.map((cell, index) => {
                                                        const day = model.days[index];
                                                        const tone = cellTone(cell.v);
                                                        const clickable = canOpenCell(cell);
                                                        return (
                                                            <td key={day.date}
                                                                className={`relative border-b border-l border-slate-100 p-0 text-center ${day.weekend || day.holiday ? 'bg-slate-50/70' : ''}`}>
                                                                <button type="button" disabled={!clickable}
                                                                        onClick={() => openDay(person, day, cell)}
                                                                        className={`flex h-full min-h-[40px] w-full flex-col items-center justify-center gap-0.5 leading-none ${clickable ? 'hover:bg-blue-50/60' : 'cursor-default'}`}>
                                                                    {cell.edited && <span className="absolute left-1 top-1 h-1.5 w-1.5 rounded-full bg-blue-500" />}
                                                                    {cell.no_marks && !cell.edited && <span className="absolute right-1 top-1 h-1.5 w-1.5 rounded-full bg-amber-400" title="Нет отметок в «Отметках»" />}
                                                                    {cell.original?.wait && !cell.v
                                                                        ? <OriginalWaitMark />
                                                                        : <span className={CELL_TONE[tone]}>{cell.v || '·'}</span>}
                                                                    {cell.m !== null && cell.m !== undefined && cell.m !== '' && (
                                                                        <span className={`text-[10.5px] tabular-nums ${typeof cell.m === 'number' && cell.m < 0 ? 'text-rose-500' : 'text-slate-500'}`}>{cell.m}</span>
                                                                    )}
                                                                </button>
                                                            </td>
                                                        );
                                                    })}
                                                    <td className="border-b border-l border-slate-100 px-2 py-2 text-center text-[12.5px] font-medium text-slate-800">{person.totals.shifts}</td>
                                                    <td className="border-b border-l border-slate-100 px-2 py-2 text-center text-[12.5px] text-slate-700">{person.totals.hours}</td>
                                                    <td className={`border-b border-l border-slate-100 px-2 py-2 text-center text-[12.5px] ${person.totals.absences ? 'text-slate-800' : 'text-slate-300'}`}>{person.totals.absences}</td>
                                                    <td className="border-b border-l border-slate-100 px-2 py-2 text-center">
                                                        <MonthCount count={person.totals.late_days} minutes={person.totals.late_minutes} late />
                                                    </td>
                                                    <td className="border-b border-l border-slate-100 px-2 py-2 text-center">
                                                        <MonthCount count={person.totals.over_days} minutes={person.totals.over_minutes} />
                                                    </td>
                                                    <td className="border-b border-l border-slate-100 p-0">
                                                        <button type="button" disabled={!!closed || stale} onClick={() => openNote({ person, month: model.month })}
                                                                className="block h-full min-h-10 w-full min-w-40 max-w-56 px-2 py-2 text-left text-[12px] text-slate-600 hover:bg-blue-50/60 disabled:hover:bg-transparent">
                                                            {/* Переработка стоит своей колонкой — в комментарии на экране её не повторяем. */}
                                                            <span className="line-clamp-2">{person.note || <span className="text-slate-400">{person.note_events ?? person.note_auto}</span>}</span>
                                                        </button>
                                                    </td>
                                                </tr>
                                            ))}
                                        </React.Fragment>
                                    );
                                })}
                            </tbody>
                        </table>
                        {everyone.length === 0 && <Empty>В проекте «{project}» за этот месяц никого нет</Empty>}
                    </div>
                    )}
                    {rows.length > PAGE_SIZE && (
                        <div className="border-t border-slate-100 px-4 py-2.5">
                            <IosPager {...pagerProps(page, rows.length)} unit="сотрудники"
                                      onPage={(number) => setPageState({ key: pageKey, number })} />
                        </div>
                    )}
                </div>
            )}

            {/* Месяц человека (телефон) — раньше окон ячейки и комментария: они открываются поверх него. */}
            {keptMonthPerson && model && (
                <PersonMonthSheet key={monthToken} open={monthPersonId === keptMonthPerson} model={model}
                                  person={everyone.find((person) => person.user_id === keptMonthPerson)}
                                  editable={!closed && !stale} canOpenCell={canOpenCell} onClose={closeMonthPerson}
                                  onEditCell={openDay}
                                  onEditNote={(person) => openNote({ person, month: model.month })} />
            )}
            {keptCell && (
                <CellEditor key={cellToken} open={editCell === keptCell} api={api} toast={toast} target={keptCell}
                            legend={boot.legend || []} onClose={closeCell}
                            onSaved={() => { closeCell(); load(); loadOriginals(); }} />
            )}
            {keptOriginals && (
                <HrOriginalsSheet key={originalsToken} open={originalsOpen} api={api} toast={toast} items={originals}
                                  onClose={closeOriginals} onChanged={() => { loadOriginals(); load(); }} />
            )}
            {keptNote && (
                <NoteEditor key={noteToken} open={editNote === keptNote} api={api} toast={toast} target={keptNote} onClose={closeNote}
                            onSaved={() => { closeNote(); load(); }} />
            )}
            {keptJournal && (
                <HrJournalSheet key={journalToken} open={journal} api={api} section="timesheet" today={boot.today} onClose={closeJournal} />
            )}
            {/* Подтверждение всегда в дереве: IosModal сам проявляет его и гасит по open. */}
            <IosModal open={confirmClose} onClose={() => setConfirmClose(false)} maxWidth="max-w-sm" title="Закрыть табель?"
                      subtitle={`${project} · ${monthLabel(month)}`}
                      footer={(
                          <div className="flex justify-end gap-2">
                              <button type="button" className={iosBtnSecondary} onClick={() => setConfirmClose(false)}>Отмена</button>
                              <button type="button" className={iosBtnPrimary} onClick={toggleClose} disabled={busy === 'close'}>
                                  {busy === 'close' && <Loader2 size={14} className="animate-spin" />} Закрыть
                              </button>
                          </div>
                      )}>
                <div className="text-[13.5px] text-slate-600">
                    Табель сохранится снимком: поздние отметки и статусы его не изменят, правки выключатся.
                    Открыть заново можно в любой момент.
                </div>
            </IosModal>
        </div>
    );
}
