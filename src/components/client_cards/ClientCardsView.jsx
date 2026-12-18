/* Раздел «Запросы КЦ» (задача #335; до 07.12.2026 назывался «Карточка клиента» — владелец:
 * «Раздел надо переименовать в Запросы КЦ»): запросы в другие отделы — список строками со
 * статусами и фильтрами (RequestsList), журнал обращений, отчёт по причинам и настройки
 * карточки звонка. Сама карточка звонка в iCORE Phone по-прежнему «Карточка клиента».
 *
 * Саму карточку оператор заполняет в iCORE Phone (страница client_card.html) — здесь то,
 * что вокруг неё: оператор видит свои запросы и ответы по ним и свои обращения,
 * руководитель отдела — всю картину, отчёт и настройки, ведущий доску (поимённо) — только
 * доску «Запросы» отдела. Кто что видит, решает сервер (client_cards/access.py); экран
 * рисует вкладки по присланным правам.
 *
 * IC-370 «Запросы между отделами»: запросы разбирают сами отделы-получатели (их люди видят
 * раздел только с вкладкой «Запросы»), «Аналитика» по запросам — тем, кто ведёт все запросы
 * отдела, и руководителям отделов-получателей; копии уведомлений в Telegram каждый включает
 * себе сам — кнопкой-самолётиком в углу шапки (на месте содержимого вкладки).
 *
 * Ссылки. ?view=client_cards&cc_request=N — запрос из сообщения в группе отдела;
 * ?view=client_cards&cc_tab=report — отчёт из алерта (их читает сам раздел, readLink).
 * Нажатие уведомления в колоколе приходит пропсом focusRequest из App.jsx.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { Bell } from 'lucide-react';

import CustomSelect from '../ui/CustomSelect';
import { APPLE_FONT, IosSegmented, iosCard } from '../ui/ios';
import AnalyticsTab from './AnalyticsTab';
import CardDetail from './CardDetail';
import JournalTab from './JournalTab';
import NotifyPanel from './NotifyPanel';
import ReportTab from './ReportTab';
import RequestsList from './RequestsList';
import SettingsTab from './SettingsTab';
import { TezLinkBanner } from './TezLinks';
import { createCardsApi } from './cardsApi';
import { errorText } from './cardRules';
import { Spinner } from './ui';

const TAB_STORAGE_KEY = 'client_cards:tab';
const TABS = ['requests', 'journal', 'analytics', 'report', 'settings'];

const readStoredTab = () => {
    try {
        return window.localStorage.getItem(TAB_STORAGE_KEY) || '';
    } catch {
        return '';
    }
};

/* Ссылка на раздел: ?cc_request=N — запрос (бот ставит её на слова «Запрос №N» в группе
   отдела), ?cc_tab=report — отчёт (из алерта). Читается один раз при открытии и сразу
   убирается из адреса: обновление страницы не должно заново открывать тот же запрос. */
const readLink = () => {
    try {
        const url = new URL(window.location.href);
        const request = Number(url.searchParams.get('cc_request') || 0);
        const tab = url.searchParams.get('cc_tab') || '';
        if (request || tab) {
            url.searchParams.delete('cc_request');
            url.searchParams.delete('cc_tab');
            window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`);
        }
        return { request: Number.isInteger(request) && request > 0 ? request : null, tab };
    } catch {
        return { request: null, tab: '' };
    }
};

export default function ClientCardsView({ apiBaseUrl, withAccessTokenHeader, showToast, focusRequest = null }) {
    // showToast из App.jsx — новая функция на каждый рендер: держим её в ref, иначе загрузка
    // перезапускалась бы после каждого тоста (как в «Аренде авто»).
    const toastRef = useRef(showToast);
    useEffect(() => { toastRef.current = showToast; }, [showToast]);
    const toast = useCallback((...args) => toastRef.current?.(...args), []);
    const headersRef = useRef(withAccessTokenHeader);
    useEffect(() => { headersRef.current = withAccessTokenHeader; }, [withAccessTokenHeader]);
    const api = useMemo(
        () => createCardsApi(apiBaseUrl, () => (headersRef.current ? headersRef.current() : {})),
        [apiBaseUrl]);

    const [link] = useState(readLink);
    const [boot, setBoot] = useState(null);
    const [error, setError] = useState('');
    const [departmentId, setDepartmentId] = useState(null);
    const [tab, setTab] = useState(() => (link.request ? 'requests' : TABS.includes(link.tab) ? link.tab : readStoredTab()));
    const [focus, setFocus] = useState(link.request);
    const clearFocus = useCallback(() => setFocus(null), []);
    // «Уведомления в Telegram» — на месте содержимого вкладки, пока открыты.
    const [notifyOpen, setNotifyOpen] = useState(false);
    // Карточка клиента, открытая из запроса (IC-370, п. 3).
    const [cardId, setCardId] = useState(null);

    const load = useCallback(async (department) => {
        try {
            const { data } = await api.screen(department);
            setBoot(data);
            setDepartmentId(data.department_id);
            setError('');
        } catch (requestError) {
            if (axios.isCancel(requestError)) return;
            setError(errorText(requestError, 'Раздел не открылся — попробуйте обновить страницу'));
        }
    }, [api]);

    useEffect(() => { load(null); }, [load]);

    // Нажали уведомление в колоколе: открыть вкладку «Запросы» и сам запрос. nonce — чтобы
    // повторное нажатие на то же уведомление открывало запрос снова.
    useEffect(() => {
        if (!focusRequest?.requestId) return;
        setTab('requests');
        setFocus(Number(focusRequest.requestId));
    }, [focusRequest?.requestId, focusRequest?.nonce]);

    const canManage = Boolean(boot?.can_manage);
    // «Настройки» — руководителю и тем, кому их выдали поимённо (без «Отчёта»). Сервер до
    // этого флага его не присылал: тогда настройки — по праву руководителя, как раньше.
    const canSettings = Boolean(boot?.can_settings ?? boot?.can_manage);
    // Вкладка «Настройки» и тем, кто правит только причины (ООЗ, 17.12.2026): у них в ней одни «Причины обращений».
    const canCategories = Boolean(boot?.can_categories);
    const settingsTab = canSettings || canCategories;
    // «Обращения» — руководителю и оператору с карточкой; ведущему доску своих обращений нет.
    const canJournal = boot?.can_journal !== false;
    const canAnalytics = Boolean(boot?.can_analytics);
    // Отчёты вкладки «Отчёт» (18.12.2026): руководителю — все, главе ООЗ — «Реестр запросов». Сервер до этого
    // списка не присылал — тогда отчёт по праву руководителя, как раньше.
    const reportViews = Array.isArray(boot?.report_views) ? boot.report_views : (canManage ? undefined : []);
    const canReport = reportViews === undefined || reportViews.length > 0;
    // Сервер понимает фильтр «Входящие / Исходящие» и причины исходящих звонков (18.12.2026).
    const directionsOn = Array.isArray(boot?.directions);
    // …и фильтр отчёта «Линия / Чаты» с плитками по водителям, клиентам и третьим лицам (18.12.2026).
    const channelsOn = Array.isArray(boot?.channels);
    const tabs = useMemo(() => [
        { value: 'requests', label: 'Запросы', count: boot?.unread_requests || undefined },
        canJournal && { value: 'journal', label: 'Обращения' },
        canAnalytics && { value: 'analytics', label: 'Аналитика' },
        canReport && { value: 'report', label: 'Отчёт' },
        settingsTab && { value: 'settings', label: canSettings ? 'Настройки' : 'Причины' },
    ].filter(Boolean), [canReport, canSettings, settingsTab, canJournal, canAnalytics, boot?.unread_requests]);
    const active = tabs.some((item) => item.value === tab) ? tab : 'requests';
    const chooseTab = (value) => {
        setNotifyOpen(false);
        setTab(value);
        try {
            window.localStorage.setItem(TAB_STORAGE_KEY, value);
        } catch {
            // Приватное окно: вкладка просто не запомнится.
        }
    };

    // Раздел занимает всю ширину экрана (владелец, 13.11.2026: «сжатым… лучше на всю ширину»):
    // потолка ширины нет, широкий экран разбирают сами вкладки — колонками строк.
    const shell = (children) => (
        <div className="relative min-h-screen w-full bg-gray-50 px-3 py-4 sm:px-5 sm:py-6 md:min-h-0"
             style={{ fontFamily: APPLE_FONT }}>
            {children}
        </div>
    );

    if (error && !boot) return shell(<div className={`${iosCard} p-6 text-center text-[13.5px] text-slate-600`}>{error}</div>);
    if (!boot) return shell(<Spinner text="Открываем раздел…" />);

    const departments = boot.departments || [];
    const mergeBoot = (part) => setBoot((prev) => ({ ...prev, ...part }));

    return shell(
        <>
            <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
                <div className="min-w-0">
                    <h1 className="text-[22px] font-semibold tracking-tight text-slate-900">Запросы КЦ</h1>
                    {canSettings && !boot.settings.enabled && (
                        <p className="mt-0.5 text-[12.5px] text-amber-700">
                            Карточка операторам ещё не включена — заведите причины и включите её во вкладке «Настройки».
                        </p>
                    )}
                </div>
                <div className="flex flex-wrap items-center gap-2">
                    {departments.length > 1 && (
                        <CustomSelect variant="ios" value={String(departmentId)} className="w-52" ariaLabel="Отдел"
                                      options={departments.map((item) => ({ value: String(item.id), label: item.name }))}
                                      onChange={(value) => { setBoot(null); load(Number(value)); }} />
                    )}
                    {/* Одна вкладка — переключатель ни к чему (у ведущего доску только «Запросы»). */}
                    {tabs.length > 1 && (
                        <IosSegmented value={notifyOpen ? '' : active} options={tabs} onChange={chooseTab} slide ariaLabel="Вкладки раздела" />
                    )}
                    {/* «Уведомления» — подписанной кнопкой (владелец, 17.12.2026: «с кнопкой получать
                        уведомления»): Telegram по тумблеру и звук с мелодией. */}
                    <button type="button" onClick={() => setNotifyOpen((prev) => !prev)} aria-pressed={notifyOpen}
                            title="Уведомления в Telegram и звук"
                            className={`inline-flex h-9 shrink-0 items-center gap-1.5 rounded-full px-3.5 text-[13px] font-medium ring-1 ring-inset transition active:scale-[0.97] ${
                                notifyOpen ? 'bg-blue-50 text-blue-700 ring-blue-200' : 'bg-white text-slate-700 ring-slate-200/70 hover:bg-slate-50'}`}>
                        <Bell size={15} /> Уведомления
                    </button>
                </div>
            </div>

            {/* Тез просит связать аккаунт его чата с учётной записью (18.12.2026) — пока просьба ждёт ответа. */}
            {boot.tez_links && <TezLinkBanner api={api} toast={toast} />}

            {notifyOpen && <NotifyPanel api={api} toast={toast} tezLinks={Boolean(boot.tez_links)} />}

            {/* Входящие и исходящие звонки (18.12.2026): фильтр «Входящие / Исходящие» — только у сервера, который
                его понимает (поле directions в boot): сайт выходит раньше сервера, старый пропустил бы фильтр молча. */}
            {!notifyOpen && active === 'requests' && (
                <RequestsList key={departmentId} api={api} toast={toast} departmentId={departmentId}
                              canMove={Boolean(boot.can_move)} staff={boot.staff ?? Boolean(boot.can_move)}
                              userId={boot.user_id} stages={boot.request_stages || []}
                              categories={boot.categories || []} destinations={boot.destinations || []}
                              seesAll={boot.sees_all_requests ?? true} myQueueIds={boot.my_queue_ids || []}
                              canExport={Boolean(boot.can_export)}
                              sourceFilter={Object.prototype.hasOwnProperty.call(boot, 'tez_links')}
                              sources={boot.request_sources || null}
                              directions={directionsOn}
                              focusRequestId={focus} onFocusHandled={clearFocus} onOpenCard={setCardId}
                              onUnread={(count) => setBoot((prev) => (prev && prev.unread_requests !== count
                                  ? { ...prev, unread_requests: count } : prev))} />
            )}
            {!notifyOpen && active === 'analytics' && canAnalytics && (
                <AnalyticsTab api={api} departmentId={departmentId} toast={toast} directions={directionsOn} />
            )}
            {cardId && <CardDetail api={api} cardId={cardId} onClose={() => setCardId(null)} />}
            {!notifyOpen && active === 'journal' && (
                <JournalTab api={api} departmentId={departmentId} categories={boot.categories} toast={toast} directions={directionsOn}
                            onOpenRequest={(id) => { setFocus(id); chooseTab('requests'); }} />
            )}
            {!notifyOpen && active === 'report' && canReport && (
                <ReportTab api={api} departmentId={departmentId} toast={toast} directions={directionsOn} channels={channelsOn}
                           views={reportViews}
                           onOpenRequest={(id) => { setFocus(id); chooseTab('requests'); }} />
            )}
            {!notifyOpen && active === 'settings' && settingsTab && (
                <SettingsTab api={api} boot={boot} toast={toast} onBoot={mergeBoot} onReload={() => load(departmentId)} />
            )}
        </>,
    );
}
