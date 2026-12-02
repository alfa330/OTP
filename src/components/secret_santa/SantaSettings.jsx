import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertCircle, CalendarClock, Check, ChevronDown, Minus } from 'lucide-react';
import InfoHint from '../common/InfoHint';
import IosDatePicker from '../ui/DatePicker';
import { IosSegmented, IosToggle } from '../ui/ios';
import { SantaCard } from './SantaDecor';
import { errorText, formatDay } from './santaModel';

/*
 * Настройки игры за шестерёнкой в углу шапки — на месте содержимого раздела,
 * сайдбар и шапка остаются.
 *
 *   супер-админ — какие отделы участвуют (тумблер; владелец 02.12.2026:
 *                 «суперадмин может включить для конкретного отдела этот ивент»),
 *                 сроки и учёт любого отдела в игре;
 *   глава       — только свои отделы в игре: сроки и учёт сотрудников
 *                 («даты проставляются главой отдела для своего отдела… у
 *                 руководителя отображаются настройки, где нужно выставить даты»).
 *
 * Сроки — три даты: до какого дня принимают условия и пожелания (включительно),
 * с какого дня тянут подопечных и день подарков. Календарь — IosDatePicker
 * портала (эталон пикера), не системное поле даты.
 *
 * Учёт (владелец 24.11.2026: «учёт всех сотрудников по каждому отделу»): каждый
 * работающий сотрудник и отметки — вступил ли в игру, вытянул ли имя, есть ли у
 * него Санта. Пар, текстов пожеланий и подписей не видно и здесь.
 */

function Counts({ department }) {
    return (
        <span className="tabular-nums">
            {department.people} в отделе · {department.joined} вступили · {department.drawn} вытянули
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
            письма до {formatDay(schedule.wish_deadline)} · жеребьёвка {formatDay(schedule.draw_from)} · подарки {formatDay(schedule.gift_day)}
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
};

function DepartmentPeople({ api, departmentId, version }) {
    const [data, setData] = useState(null);
    const [error, setError] = useState('');
    const [filter, setFilter] = useState('all');

    useEffect(() => {
        let alive = true;
        setError('');
        api.get(`/settings/departments/${departmentId}/people`)
            .then(({ data: payload }) => { if (alive) setData(payload); })
            .catch((requestError) => { if (alive) setError(errorText(requestError, 'Список не загрузился — попробуйте ещё раз')); });
        return () => { alive = false; };
    }, [api, departmentId, version]);

    if (error) return <div className="santa-people-empty">{error}</div>;
    if (!data) return <div className="santa-people-empty">Загружаем сотрудников…</div>;
    if (!data.people.length) return <div className="santa-people-empty">В отделе нет работающих сотрудников</div>;

    const people = data.people.filter(FILTERS[filter]);
    const count = (key) => data.people.filter(FILTERS[key]).length;
    return (
        <div className="santa-people">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <IosSegmented size="xs" value={filter} onChange={setFilter} ariaLabel="Кого показать"
                              options={[
                                  { value: 'all', label: 'Все', count: count('all') },
                                  { value: 'not_joined', label: 'Не вступили', count: count('not_joined') },
                                  { value: 'not_drawn', label: 'Не вытянули', count: count('not_drawn') },
                              ]} />
                <span className="santa-muted text-[12px] tabular-nums">
                    Санта есть у {data.counts.with_santa} из {data.counts.joined}
                </span>
            </div>
            <div className="santa-people-head" aria-hidden="true">
                <span>Сотрудник</span>
                <span>Вступил</span>
                <span>Вытянул</span>
                <span>Санта</span>
            </div>
            <ul className="santa-people-list">
                {people.map((person) => {
                    const note = STATUS_NOTE[person.status];
                    return (
                        <li key={person.id} className="santa-person">
                            <span className="min-w-0">
                                <span className="santa-person-name">{person.name}</span>
                                {note && <span className="santa-person-note">{note}</span>}
                            </span>
                            <Mark state={person.joined} yes="Принял условия и написал пожелание" no="Ещё не вступил в игру" />
                            <Mark state={person.pair === 'gone' ? 'warn' : person.pair === 'active'}
                                  yes="Имя вытянуто" no="Имя ещё не вытянуто"
                                  warn="Подопечный ушёл — нужно вытянуть другое имя" />
                            <Mark state={person.has_santa} yes="Санта есть" no="Санты пока нет" />
                        </li>
                    );
                })}
                {!people.length && <li className="santa-people-empty">Таких сотрудников нет</li>}
            </ul>
        </div>
    );
}

const DATE_FIELDS = [
    { key: 'wish_deadline', label: 'Письма и условия — до', hint: 'Последний день, когда можно вступить: подписать условия и написать пожелание' },
    { key: 'draw_from', label: 'Жеребьёвка — с', hint: 'С этого дня вступившие тянут подопечных; в этот день им придёт уведомление' },
    { key: 'gift_day', label: 'День подарков', hint: 'Когда дарят подарки — до него у вытянувших идёт отсчёт' },
];

const addDays = (iso, days) => {
    if (!iso) return '';
    const date = new Date(`${iso}T12:00:00Z`);
    date.setUTCDate(date.getUTCDate() + days);
    return date.toISOString().slice(0, 10);
};

function ScheduleForm({ api, department, today, seasonLastDay, onSaved, toast }) {
    const saved = department.schedule;
    const initial = useMemo(() => ({
        wish_deadline: saved?.wish_deadline || '',
        draw_from: saved?.draw_from || '',
        gift_day: saved?.gift_day || '',
    }), [saved?.wish_deadline, saved?.draw_from, saved?.gift_day]);
    const [form, setForm] = useState(initial);
    const [missing, setMissing] = useState([]);
    const [error, setError] = useState('');
    const [busy, setBusy] = useState(false);
    useEffect(() => { setForm(initial); setMissing([]); setError(''); }, [initial]);

    const locked = department.dates_locked;
    const changed = DATE_FIELDS.some(({ key }) => form[key] !== initial[key]);
    const set = (key) => (value) => {
        setForm((prev) => ({ ...prev, [key]: value }));
        setMissing((prev) => prev.filter((item) => item !== key));
        setError('');
    };

    const save = async () => {
        // Чего не хватает — красным у поля, кнопка не серая (правило раздела).
        const empty = DATE_FIELDS.filter(({ key }) => !form[key]).map(({ key }) => key);
        if (empty.length) {
            setMissing(empty);
            return;
        }
        setBusy(true);
        setError('');
        try {
            const { data } = await api.put(`/settings/departments/${department.id}/schedule`, form);
            onSaved?.(data);
            toast?.('Сроки сохранены', 'success');
        } catch (requestError) {
            setError(errorText(requestError, 'Сроки не сохранились — попробуйте ещё раз'));
        } finally {
            setBusy(false);
        }
    };

    const mins = {
        wish_deadline: today,
        draw_from: form.wish_deadline ? addDays(form.wish_deadline, 1) : today,
        gift_day: form.draw_from || today,
    };
    const disabledField = (key) => locked && key !== 'gift_day';
    return (
        <div className="santa-schedule">
            <div className="santa-schedule-head">
                <CalendarClock size={15} strokeWidth={2.3} aria-hidden="true" /> Сроки игры
                <InfoHint side="left" className="ml-1 align-middle"
                          text="До срока каждый, кто хочет играть, подписывает условия и пишет пожелание. После — состав игры закрыт: вступившие ждут жеребьёвку с обратным отсчётом, в её день им придёт уведомление." />
            </div>
            <div className="santa-schedule-grid">
                {DATE_FIELDS.map(({ key, label, hint }) => (
                    <div key={key} className={`santa-field ${missing.includes(key) ? 'is-missing' : ''}`}>
                        <span className="santa-field-label">{label}</span>
                        <IosDatePicker value={form[key]} onChange={set(key)} min={mins[key]} max={seasonLastDay}
                                       disabled={disabledField(key) || busy} placeholder="Выберите день"
                                       ariaLabel={label} tip={hint} className="santa-date w-full" />
                        {missing.includes(key) && <span className="santa-field-error">Выберите день</span>}
                    </div>
                ))}
            </div>
            {locked && (
                <p className="santa-muted mt-2 text-[12px]">
                    Жеребьёвка уже идёт: срок писем и день жеребьёвки не меняются — только день подарков.
                </p>
            )}
            {error && <p className="santa-field-error mt-2" role="alert">{error}</p>}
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
        </div>
    );
}

export default function SantaSettings({ api, toast, onChanged }) {
    const [data, setData] = useState(null);
    const [error, setError] = useState('');
    const [pending, setPending] = useState(() => new Set());
    const [open, setOpen] = useState(() => new Set());
    const [version, setVersion] = useState(0);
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
        return <SantaCard as="div" seed={9} className="mx-auto w-full max-w-[720px] px-6 pb-6 text-center text-[14px] santa-text">{error}</SantaCard>;
    }
    if (!data) {
        return <div className="mt-6 text-center text-[14px] santa-on-dark-muted">Загружаем отделы…</div>;
    }

    const manage = Boolean(data.can_manage);
    const playing = data.departments.filter((d) => d.enabled);
    return (
        <div className="mx-auto w-full max-w-[720px] space-y-6 santa-rise">
            <div className="flex items-end justify-between gap-3 px-1">
                <div className="santa-on-dark text-[14px] font-semibold">
                    <span className="whitespace-nowrap">
                        {manage ? 'Отделы в игре' : (data.departments.length > 1 ? 'Ваши отделы' : 'Ваш отдел')}
                        <InfoHint side="left" className="ml-1.5 align-middle"
                                  text={manage
                                      ? 'Включённый отдел играет целиком: каждый работающий сотрудник видит раздел и может вступить в игру своего отдела. Сроки выставляет глава отдела (или вы). Нажмите на отдел — сроки и учёт сотрудников. Пар не видит никто, даже здесь.'
                                      : 'Выставьте сроки игры для своего отдела и следите, кто уже вступил и вытянул имя. Пар не видит никто, даже руководитель.'} />
                    </span>
                </div>
                {manage && (
                    <div className="santa-on-dark-muted text-[13px]">
                        {playing.length ? `Играют: ${playing.length}` : 'Пока ни одного'}
                    </div>
                )}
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
                                                      seasonLastDay={data.season_last_day} onSaved={scheduleSaved} toast={toast} />
                                    )}
                                    {department.enabled && <DepartmentPeople api={api} departmentId={department.id} version={version} />}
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
