import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { CircleAlert, Loader2, Send } from 'lucide-react';
import InfoHint from '../common/InfoHint';
import { IosToggle, iosCard, iosGroupLabel } from '../ui/ios';
import { botLink } from '../hiring/hiringMeta';
import { groupsByDepartment, telegramNotice, toggleChosen } from './birthdayNotify';

/*
 * «Уведомления в Telegram» списка «Сотрудники» раздела «Учет сотрудников» — отбивка о дне рождения сотрудника (задача
 * IC-2; владелец 14.12.2026: «сам выбираешь группы, от которых ты хочешь получать отбивку», и в тот же день — «давай
 * сделаем это в учете сотрудников»: сперва панель стояла в «Группах»).
 *
 * Открывается круглой кнопкой-самолётиком в углу шапки списка — на компьютере (App.jsx) и на телефоне
 * (EmployeesMobileView), на месте списка людей. Тумблер у каждой группы: включён — в день рождения её сотрудника бот
 * портала пишет человеку в 09:00. Группы — граница «Учета сотрудников» (_birthday_notify_scope в bot_schedule2.py):
 * глобальному админу, отделу кадров и поимённому допуску к разделу — все, главе — своего отдела. Без привязанного
 * Telegram или после отказа Telegram — предупреждение и «Открыть бота».
 */

const HINT = 'В 09:00 в день рождения сотрудника выбранной группы бот портала пришлёт вам его имя и город. '
    + 'Стажёров, уволенных и вас самих в отбивке нет. Колокол портала работает как раньше.';

const LINK_BTN = 'inline-flex h-9 shrink-0 items-center justify-center gap-1.5 rounded-xl bg-white px-3.5 text-[13px] '
    + 'font-medium text-slate-700 ring-1 ring-slate-200/70 shadow-[0_1px_2px_rgba(15,23,42,0.04)] transition '
    + 'hover:bg-slate-50 active:scale-[0.98]';

const Notice = ({ tone = 'amber', title, children, action }) => (
    <div className={`flex flex-wrap items-center gap-x-4 gap-y-2 rounded-2xl px-4 py-3 ring-1 ${tone === 'red'
        ? 'bg-rose-50/80 ring-rose-200/70 text-rose-900' : 'bg-amber-50/80 ring-amber-200/70 text-amber-900'}`}>
        <div className="flex min-w-0 grow basis-0 items-start gap-2.5">
            <CircleAlert size={16} className="mt-0.5 shrink-0 opacity-70" />
            <div className="min-w-0 text-[13px] leading-snug">
                {title && <div className="font-semibold">{title}</div>}
                {children && <div className="mt-0.5 opacity-90">{children}</div>}
            </div>
        </div>
        {action}
    </div>
);

// Плиток в ряду — по самой длинной секции, не больше трёх: одна группа у главы — плитка во всю ширину, две — пополам;
// у админа с несколькими отделами ряды всех отделов одной ширины.
const GRID_COLUMNS = { 1: 'grid-cols-1', 2: 'grid-cols-1 sm:grid-cols-2', 3: 'grid-cols-1 sm:grid-cols-2 xl:grid-cols-3' };

const BirthdayNotifyPanel = ({ apiBaseUrl, withAccessTokenHeader, userId, toast }) => {
    const api = useCallback(async (path, opts = {}) => {
        const hasBody = opts.body !== undefined;
        const resp = await fetch(`${apiBaseUrl}${path}`, {
            method: opts.method || 'GET',
            credentials: 'include',
            headers: withAccessTokenHeader({
                'X-User-Id': String(userId ?? ''),
                ...(hasBody ? { 'Content-Type': 'application/json' } : {}),
            }),
            body: hasBody ? JSON.stringify(opts.body) : undefined,
        });
        const data = await resp.json().catch(() => ({}));
        return { ok: resp.ok, data };
    }, [apiBaseUrl, withAccessTokenHeader, userId]);

    const [state, setState] = useState(null);
    const [error, setError] = useState('');
    const [busy, setBusy] = useState({});

    const load = useCallback(async () => {
        setError('');
        try {
            const { ok, data } = await api('/api/birthday_notify');
            if (ok) setState(data);
            else setError(data?.error || 'Настройки уведомлений не загрузились');
        } catch {
            setError('Нет связи с сервером — настройки уведомлений не загрузились');
        }
    }, [api]);
    useEffect(() => { load(); }, [load]);

    const sections = useMemo(() => groupsByDepartment(state?.groups), [state?.groups]);
    const chosen = useMemo(() => new Set((state?.chosen || []).map(Number)), [state?.chosen]);

    // Тумблер переключается сразу, ответ сервера кладёт настоящее состояние; не вышло — назад и тост.
    const toggle = async (group, enabled) => {
        setBusy((prev) => ({ ...prev, [group.id]: true }));
        setState((prev) => (prev ? { ...prev, chosen: toggleChosen(prev.chosen, group.id, enabled) } : prev));
        try {
            const { ok, data } = await api('/api/birthday_notify', { method: 'PUT', body: { group_id: group.id, enabled } });
            if (ok) {
                setState(data);
            } else {
                toast?.(data?.error || 'Не удалось сохранить', 'error');
                load();
            }
        } catch {
            toast?.('Нет связи с сервером — не сохранилось', 'error');
            load();
        } finally {
            setBusy((prev) => ({ ...prev, [group.id]: false }));
        }
    };

    if (error && !state) {
        return (
            <Notice tone="red" title="Не удалось открыть уведомления"
                    action={<button type="button" className={LINK_BTN} onClick={load}>Повторить</button>}>
                {error}
            </Notice>
        );
    }
    if (!state) {
        return (
            <div className="flex items-center justify-center gap-2 py-16 text-[13px] text-slate-500">
                <Loader2 size={15} className="animate-spin" /> Загружаем уведомления…
            </div>
        );
    }

    const notice = telegramNotice(state);
    const link = botLink(state.bot_username);
    const titled = sections.length > 1;
    const columns = GRID_COLUMNS[Math.min(3, Math.max(1, ...sections.map((section) => section.groups.length)))];
    return (
        <div className="space-y-4" data-birthday-notify>
            {notice && (
                <Notice title={notice.title}
                        action={link && (
                            <a href={link} target="_blank" rel="noopener noreferrer" className={LINK_BTN}>
                                <Send size={14} /> Открыть бота
                            </a>
                        )}>
                    {notice.text}
                </Notice>
            )}
            <section className="space-y-2">
                <div className={`${iosGroupLabel} flex items-center`}>
                    <span className="whitespace-nowrap">Отбивка о днях рождения<InfoHint text={HINT} side="left" className="ml-1.5 align-middle" /></span>
                </div>
                {sections.length ? sections.map((section) => (
                    <div key={section.key} className="space-y-1.5">
                        {titled && <div className="px-1 text-[12.5px] font-medium text-slate-500">{section.title}</div>}
                        <ul className={`grid gap-2 ${columns}`}>
                            {section.groups.map((group) => (
                                <li key={group.id} className={`${iosCard} flex items-center gap-3 px-4 py-2.5`} data-birthday-group={group.id}>
                                    <span className="min-w-0 flex-1 truncate text-[13.5px] text-slate-900" title={group.name}>{group.name}</span>
                                    <IosToggle checked={chosen.has(Number(group.id))} disabled={Boolean(busy[group.id])}
                                               onChange={(next) => toggle(group, next)}
                                               ariaLabel={`Отбивка о днях рождения: ${group.name}`} />
                                </li>
                            ))}
                        </ul>
                    </div>
                )) : (
                    <div className={`${iosCard} py-10 text-center text-[13px] text-slate-500`}>Групп для отбивки нет</div>
                )}
            </section>
        </div>
    );
};

export default BirthdayNotifyPanel;
