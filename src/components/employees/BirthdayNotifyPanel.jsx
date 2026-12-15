import React, { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react';
import { CircleAlert, Loader2, Send } from 'lucide-react';
import InfoHint from '../common/InfoHint';
import CustomSelect from '../ui/CustomSelect';
import { IosToggle, iosCard, iosGroupLabel } from '../ui/ios';
import { botLink } from '../hiring/hiringMeta';
import {
    chatIssues, chatOptions, chosenLabels, draftFrom, groupOptions, namesSummary, nextSave, nowhereToSend,
    supportsDelivery, telegramNotice,
} from './birthdayNotify';

/*
 * «Уведомления в Telegram» списка «Сотрудники» раздела «Учет сотрудников» — отбивка о дне рождения сотрудника (задача
 * IC-2; владелец 14.12.2026: «сам выбираешь группы, от которых ты хочешь получать отбивку», и в тот же день — «давай
 * сделаем это в учете сотрудников»; 15.12.2026: «для выбора групп именно селектор… кастомный селектор с поиском и
 * возможность выбирать группы в которые будет отправляться отбивка, так же личная возможность получать отбивки»).
 *
 * Открывается круглой кнопкой-самолётиком в углу шапки списка — на компьютере (App.jsx) и на телефоне
 * (EmployeesMobileView), на месте списка людей. Три строки, как настройки «Воды»:
 *   «Чьи дни рождения» — селектор групп с поиском. Группы — граница «Учета сотрудников» (_birthday_notify_scope в
 *     bot_schedule2.py): глобальному админу, отделу кадров и поимённому допуску к разделу — все, главе — своего отдела;
 *   «Мне в личные сообщения» — тумблер (включён по умолчанию);
 *   «В группы Telegram» — селектор групп Telegram, где есть и бот портала, и сам человек (это проверяет сервер).
 * Выбор меняется на экране сразу, сервер догоняет очередью. Без привязанного Telegram или после отказа Telegram —
 * предупреждение и «Открыть бота».
 */

const PANEL_HINT = 'В 09:00 в день рождения сотрудника выбранных групп бот портала пришлёт его имя и город — вам '
    + 'лично и в выбранные группы Telegram. Стажёров и уволенных в отбивке нет. Колокол портала работает как раньше.';

const chatsHint = (bot) => `Здесь группы Telegram, где есть и вы, и бот портала${bot ? ` @${bot}` : ''}. Нужной `
    + 'группы нет — добавьте в неё бота. О каждом имениннике группа узнаёт один раз, даже если её выбрали несколько '
    + 'человек.';

const LINK_BTN = 'inline-flex h-9 shrink-0 items-center justify-center gap-1.5 rounded-xl bg-white px-3.5 text-[13px] '
    + 'font-medium text-slate-700 ring-1 ring-slate-200/70 shadow-[0_1px_2px_rgba(15,23,42,0.04)] transition '
    + 'hover:bg-slate-50 active:scale-[0.98]';

// Строки — как у настроек «Воды»: подпись слева, поле справа на половине ширины; на узком экране поле под подписью.
// Отступ — у ячейки, линия — у строки внутри: разделитель начинается от текста, как в списках iOS.
const CELL = 'px-4 xl:px-5 2xl:px-6';
const ROW = 'flex min-h-[56px] flex-col gap-2 py-3 md:flex-row md:items-center md:justify-between md:gap-4 '
    + 'xl:min-h-[64px] 2xl:py-4';
const ROW_INLINE = 'flex min-h-[56px] items-center justify-between gap-4 py-3 xl:min-h-[64px] 2xl:py-4';
const LABEL = 'min-w-0 text-[14px] text-slate-800 2xl:text-[15px]';
const FIELD = 'min-w-0 md:w-1/2';
const SELECT_TEXT = 'text-[14px] font-medium text-slate-800';
const NOTE = 'mt-1.5 text-[12.5px] leading-snug';
// Оболочка телефона переводит ряды с justify-between в перенос — тумблер падал бы под подпись.
const NOWRAP = { flexWrap: 'nowrap' };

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

// «i» стоит сразу за последним словом подписи и переносится вместе с ним; сама «i» — вне <label>: нажатие на неё
// открывает подсказку, а не список.
const RowLabel = ({ htmlFor, text, hint }) => {
    const words = text.split(' ');
    const last = words.pop();
    return (
        <div className={LABEL}>
            {hint ? (
                <>
                    {words.length > 0 && <label htmlFor={htmlFor}>{`${words.join(' ')} `}</label>}
                    <span className="whitespace-nowrap">
                        <label htmlFor={htmlFor}>{last}</label>
                        <InfoHint side="left" text={hint} className="ml-1.5 align-middle" />
                    </span>
                </>
            ) : <label htmlFor={htmlFor}>{text}</label>}
        </div>
    );
};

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

    const groupsId = useId();
    const chatsId = useId();
    const [state, setState] = useState(null);       // ответ сервера
    const [draft, setDraft] = useState(null);       // выбор на экране: { groups, personal, chats }
    const [error, setError] = useState('');
    const [chats, setChats] = useState({ status: 'idle', list: [], incomplete: false });
    // Очередь сохранения: confirmed — что знает сервер, desired — что на экране.
    const confirmedRef = useRef(null);
    const desiredRef = useRef(null);
    const savingRef = useRef(false);
    const aliveRef = useRef(true);
    useEffect(() => {
        aliveRef.current = true;
        return () => { aliveRef.current = false; };
    }, []);

    const adopt = useCallback((data) => {
        confirmedRef.current = data;
        desiredRef.current = draftFrom(data);
        setState(data);
        setDraft(desiredRef.current);
    }, []);

    const load = useCallback(async () => {
        setError('');
        try {
            const { ok, data } = await api('/api/birthday_notify');
            if (!aliveRef.current) return;
            if (ok) adopt(data);
            else setError(data?.error || 'Настройки уведомлений не загрузились');
        } catch {
            if (aliveRef.current) setError('Нет связи с сервером — настройки уведомлений не загрузились');
        }
    }, [api, adopt]);
    useEffect(() => { load(); }, [load]);

    const delivery = supportsDelivery(state);
    const linked = Boolean(state?.telegram_linked);

    // Группы Telegram на выбор сервер собирает вопросами к Telegram — отдельным запросом, чтобы остальное не ждало.
    const loadChats = useCallback(async () => {
        setChats((prev) => ({ ...prev, status: 'loading' }));
        try {
            const { ok, data } = await api('/api/birthday_notify/chats');
            if (!aliveRef.current) return;
            setChats(ok
                ? { status: 'ready', list: data?.chats || [], incomplete: Boolean(data?.incomplete) }
                : { status: 'failed', list: [], incomplete: false });
        } catch {
            if (aliveRef.current) setChats({ status: 'failed', list: [], incomplete: false });
        }
    }, [api]);
    useEffect(() => { if (delivery && linked) loadChats(); }, [delivery, linked, loadChats]);

    // Один запрос за раз: щелчки по списку меняют экран сразу, а сервер получает выбор на момент отправки. Пока
    // летел запрос, выбрали ещё — следом уйдёт новый. Ответ сервера — на экран, когда догнали; отказ — тост и экран
    // возвращается к тому, что сохранено.
    const flush = useCallback(async () => {
        if (savingRef.current) return;
        savingRef.current = true;
        let previous = '';
        try {
            for (;;) {
                const body = nextSave(confirmedRef.current, desiredRef.current);
                if (!body) break;
                const key = JSON.stringify(body);
                // Сервер принял, а выбор не сошёлся (группу только что убрали в архив) — повтор ничего не даст.
                if (key === previous) break;
                previous = key;
                const { ok, data } = await api('/api/birthday_notify', { method: 'PUT', body });
                if (!aliveRef.current) return;
                if (!ok) {
                    toast?.(data?.error || 'Не удалось сохранить', 'error');
                    break;
                }
                confirmedRef.current = data;
                setState(data);
            }
        } catch {
            toast?.('Нет связи с сервером — не сохранилось', 'error');
        } finally {
            savingRef.current = false;
        }
        if (!aliveRef.current) return;
        desiredRef.current = draftFrom(confirmedRef.current);
        setDraft(desiredRef.current);
    }, [api, toast]);

    const change = (patch) => {
        desiredRef.current = { ...desiredRef.current, ...patch };
        setDraft(desiredRef.current);
        flush();
    };

    const groupOpts = useMemo(() => groupOptions(state?.groups), [state?.groups]);
    const chosenChats = state?.chosen_chats;
    const chatOpts = useMemo(() => chatOptions(linked ? chats.list : [], chosenChats,
        { incomplete: !linked || chats.incomplete }), [linked, chats.list, chats.incomplete, chosenChats]);
    const issues = useMemo(() => chatIssues(chosenChats), [chosenChats]);

    if (error && !state) {
        return (
            <Notice tone="red" title="Не удалось открыть уведомления"
                    action={<button type="button" className={LINK_BTN} onClick={load}>Повторить</button>}>
                {error}
            </Notice>
        );
    }
    if (!state || !draft) {
        return (
            <div className="flex items-center justify-center gap-2 py-16 text-[13px] text-slate-500">
                <Loader2 size={15} className="animate-spin" /> Загружаем уведомления…
            </div>
        );
    }

    const notice = telegramNotice(state, draft.personal);
    const link = botLink(state.bot_username);
    const listReady = !linked || chats.status === 'ready';
    let chatsPlaceholder = 'Не выбраны';
    if (!linked) chatsPlaceholder = 'Сначала привяжите Telegram';
    else if (chats.status === 'failed') chatsPlaceholder = 'Список групп не загрузился';
    else if (!listReady) chatsPlaceholder = 'Загружаем группы…';
    else if (!chatOpts.length) chatsPlaceholder = 'Нет групп с ботом портала';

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
            <section className="space-y-1.5">
                <div className={`${iosGroupLabel} flex items-center`}>
                    <span className="whitespace-nowrap">Отбивка о днях рождения<InfoHint text={PANEL_HINT} side="left" className="ml-1.5 align-middle" /></span>
                </div>
                <div className={iosCard}>
                    <div className={CELL}>
                        <div className={ROW} data-birthday-groups>
                            <RowLabel htmlFor={groupsId} text="Чьи дни рождения" />
                            <div className={FIELD}>
                                <CustomSelect
                                    id={groupsId}
                                    variant="ios"
                                    roomy
                                    multiple
                                    searchable
                                    bulkActions
                                    textClassName={SELECT_TEXT}
                                    value={draft.groups.map(String)}
                                    onChange={(values) => change({ groups: (values || []).map(Number) })}
                                    options={groupOpts}
                                    disabled={!groupOpts.length}
                                    placeholder={groupOpts.length ? 'Выберите группы' : 'Групп для отбивки нет'}
                                    searchPlaceholder="Поиск группы…"
                                    renderValue={(values) => namesSummary(chosenLabels(groupOpts, values))}
                                    ariaLabel="Чьи дни рождения"
                                />
                            </div>
                        </div>
                    </div>
                    {delivery && (
                        <>
                            <div className={CELL}>
                                <div className={`${ROW_INLINE} border-t border-slate-100`} style={NOWRAP} data-birthday-personal>
                                    <span className={LABEL}>Мне в личные сообщения</span>
                                    <IosToggle checked={draft.personal} onChange={(next) => change({ personal: next })}
                                               ariaLabel="Мне в личные сообщения" />
                                </div>
                            </div>
                            <div className={CELL}>
                                <div className={`${ROW} border-t border-slate-100`} data-birthday-chats>
                                    <RowLabel htmlFor={chatsId} text="В группы Telegram" hint={chatsHint(state.bot_username)} />
                                    <div className={FIELD}>
                                        <CustomSelect
                                            id={chatsId}
                                            variant="ios"
                                            roomy
                                            multiple
                                            searchable
                                            textClassName={SELECT_TEXT}
                                            value={draft.chats.map(String)}
                                            onChange={(values) => change({ chats: (values || []).map(Number) })}
                                            options={chatOpts}
                                            disabled={!listReady || !chatOpts.length}
                                            placeholder={chatsPlaceholder}
                                            searchPlaceholder="Поиск группы…"
                                            renderValue={(values) => namesSummary(chosenLabels(chatOpts, values))}
                                            ariaLabel="В группы Telegram"
                                        />
                                        {linked && chats.status === 'failed' && (
                                            <div className={`${NOTE} text-slate-500`}>
                                                Telegram не ответил.{' '}
                                                <button type="button" onClick={loadChats} className="font-medium text-blue-600 hover:text-blue-700">
                                                    Повторить
                                                </button>
                                            </div>
                                        )}
                                        {linked && chats.status === 'ready' && !chatOpts.length && (
                                            <div className={`${NOTE} text-slate-500`}>
                                                Добавьте бота портала{state.bot_username ? ` @${state.bot_username}` : ''} в группу
                                                Telegram, где состоите вы, — она появится в списке.
                                            </div>
                                        )}
                                        {issues.map((issue) => (
                                            <div key={issue.chatId} className={`${NOTE} text-rose-600`}>
                                                «{issue.title}»: {issue.reason}
                                            </div>
                                        ))}
                                    </div>
                                </div>
                            </div>
                        </>
                    )}
                </div>
                {delivery && nowhereToSend(draft) && (
                    <div className={`${CELL} text-[12.5px] leading-snug text-amber-700`}>
                        Отбивка сейчас никуда не уходит — включите личные сообщения или выберите группу Telegram.
                    </div>
                )}
            </section>
        </div>
    );
};

export default BirthdayNotifyPanel;
