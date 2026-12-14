import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Check } from 'lucide-react';
import FaIcon from '../common/FaIcon';
import { iosCard, iosInput, iosGroupLabel, iosBtnPrimary, iosBtnSecondary, iosBtnGhost, IosBadge, IosHint, IosToggle, IosSegmented } from '../ui/ios';
import CustomSelect from '../ui/CustomSelect';
import useStableCallback from '../wiki/useStableCallback';
import { buildPeriodOptions, monthLabel } from '../dial_list/dialListPeriods';
import { citiesSummary } from '../dial_list/signReport';
import { REPEAT_SHARE_MAX, repeatShareHint, repeatShareValue } from '../dial_list/repeatShare';
import DialListBaseExport from '../dial_list/DialListBaseExport';
import {
    CHECK_HINT, CHECK_OPTIONS, CHECK_PROVIDER, CHECK_TRIPS, TARGET_PROVIDER_MAX, checkOf, goalTitle, isProviderCheck,
} from '../dial_list/campaigns';
import {
    batchProgress, batchRowState, focusErrorText, focusHint, focusStateText, focusWaitingText, goalLabel,
    summaryMatchesScope, toggledFocus, uploadFocusNote, withFocusDraft,
} from '../dial_list/batchFocus';
import {
    LIMITS, PROFILE_ACTIVATION, PROFILE_REMOTE_CC, PROFILE_TEZ, RETRY_MINUTES_MAX, RETRY_SCHEDULE_MAX, formatMinutes,
    formatSchedule,
    formatSeconds, isAutodialProfile, mirrorSummary, normalizeProfile, rateLabel, retryPlanText, scheduleFromInputs,
    tezSettingsForm, tezSettingsPayload, tezUploadSummary, validateTezSettings, whenText, wrapupText,
} from '../dial_list/tezAutodial';
import {
    TRIPS_GOAL_DEFAULT, TRIPS_GOAL_MAX, TRIPS_GOAL_MIN, activationUploadSummary, checkWarning, reachedGoalLabel,
    validateTripsGoal,
} from '../dial_list/driverActivation';
import {
    REMOTE_AUTODIAL_INFO, REMOTE_INTERVAL_INFO, REMOTE_WRAPUP_INFO, remoteAutodialForm, remoteAutodialPayload,
    validateRemoteAutodial,
} from '../dial_list/remoteAutodial';
import { queueHeadline, queueHint, queueOf, queueParts } from '../dial_list/queueState';

/*
 * Обзвон из телефона (раздел dial_list): панели настроек отдела, базы водителей
 * и переключатель у сотрудника. Используются в разделе «Удаленный КЦ» (до 07.10.2026
 * он назывался «Обзвон из телефона») и в карточке отдела на Binotel в «Настройках SIP».
 *
 * Как работает режим: оператор видит в iCORE Phone только ФИО водителей и кнопку
 * «Позвонить»; номер в телефон не уходит — звонок инициирует сервер через Binotel
 * API, а телефон принимает входящее плечо от АТС. У отдела свой список водителей.
 * Подключение к Binotel настраивается на сервере, в интерфейсе его нет.
 *
 * Компоненты самостоятельные: сами ходят в /api/dial_list/… и не зависят от
 * состояния «Настроек SIP».
 *
 * С 15.10.2026 те же панели работают и в разделе Тез КЦ («Воронка ОП Tez», до 03.11.2026 —
 * «Автообзвон Тез») — с параметром
 * profile='tez' (контракт сервер ↔ сайт ↔ телефон): там нет ИИН и Sapar, цель лида —
 * выход водителя на линию, а в настройках — автообзвон, постобработка и расписание
 * недозвонов. Без параметра (profile='remote_cc') панели те же, что были.
 *
 * С 26.11.2026 — и в разделе «Активация водителей» (profile='activation', СЗоВ): тот же движок автообзвона, цель —
 * водитель добрал N поездок (N — «Цель по поездкам» в настройках), вторая цель — провайдер ЭДО Sapar. База —
 * выгрузка «Новички по поездкам с ЭДО» (ID водителя, ФИО, телефон, поездки, провайдер).
 */

const OPERATOR_MODES = [
    { value: 'inherit', label: 'Как у отдела' },
    { value: 'on', label: 'Включён' },
    { value: 'off', label: 'Выключен' },
];

const modeFrom = (value) => (value == null ? 'inherit' : (value ? 'on' : 'off'));
const modeTo = (mode) => (mode === 'inherit' ? null : mode === 'on');

const numOr = (value, fallback) => {
    const n = Number(value);
    return Number.isFinite(n) ? n : fallback;
};

const readError = async (resp) => {
    const data = await resp.json().catch(() => ({}));
    return data?.error || `HTTP ${resp.status}`;
};

/* «строки 5, 17, 23…» — чтобы ошибку можно было найти в файле. */
const rowsText = (rows = [], total = 0) => {
    if (!rows.length) return '';
    const more = total > rows.length ? '…' : '';
    return `${rows.length === 1 && total <= 1 ? 'строка' : 'строки'} ${rows.join(', ')}${more}`;
};

const CITIES_HINT = 'Файл с колонками «ИИН» и «Город» — список СМЗ-ИП за месяц. По нему строится отчёт '
    + '«Подписание водителей по городам»: в отчёте ровно водители списка. Город проставится водителям базы по '
    + 'ИИН; кого из списка в базе нет, добавим без номера — только для отчёта, операторам они не выдаются. '
    + 'Водители базы, которых в списке нет, обзваниваются как раньше, но в отчёт не входят. Новый файл '
    + 'заменяет прежний список месяца.';

/* Итог загрузки одной фразой: что добавилось и что не загрузилось и почему. */
const uploadSummary = (data, period) => {
    const parts = [`новых ${data.rows_new ?? 0}`];
    if (data.rows_duplicate) parts.push(`повторов ${data.rows_duplicate}`);
    if (data.rows_bad_iin) {
        const where = rowsText(data.bad_iin_rows, data.rows_bad_iin);
        parts.push(`без ИИН или с ошибкой в нём ${data.rows_bad_iin}${where ? ` (${where})` : ''}`);
    }
    if (data.rows_invalid) {
        const where = rowsText(data.invalid_rows, data.rows_invalid);
        parts.push(`без номера ${data.rows_invalid}${where ? ` (${where})` : ''}`);
    }
    return `${monthLabel(data.period || period)}: ${parts.join(', ')}`;
};

const fmtDate = (iso) => {
    if (!iso) return '';
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    return d.toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' });
};

/* Строка iOS-списка настроек: подпись слева, элемент управления справа.
   info — пояснение под «i» рядом с подписью (правило владельца: на экране числа и
   названия); им пользуются строки автообзвона Тез, у прежних строк — видимый hint. */
const Row = ({ label, hint, info, children, wrap = false }) => (
    <div className={`flex ${wrap ? 'flex-col gap-2' : 'items-center justify-between gap-3'} px-4 py-3`}>
        <div className="min-w-0">
            <div className="flex items-center gap-1.5 text-[13.5px] text-slate-800">
                {label}
                {info && <IosHint text={info} label={`Что значит «${label}»`} />}
            </div>
            {hint && <div className="text-[11.5px] leading-snug text-slate-500">{hint}</div>}
        </div>
        <div className={wrap ? '' : 'shrink-0'}>{children}</div>
    </div>
);

/* Загрузка состояния отдела: настройки + сводка базы за месяц (period — ISO
 * первого дня; пусто — обзваниваемый месяц). Один хук на все панели.
 *
 * profile — какого профиля отделы показывает раздел ('remote_cc' — «Удаленный КЦ»,
 * 'tez' — «Воронка ОП Tez», до 03.11.2026 «Автообзвон Тез»). Профиль самого отдела приходит в его настройках
 * (сервер до профилей ключа не присылал — значит, удалённый КЦ); mismatch — отдел
 * чужого профиля: раздел его не показывает, а не правит чужими панелями. */
export const useDialListDepartment = ({ apiBaseUrl, authHeaders, departmentId, period = '', profile = PROFILE_REMOTE_CC }) => {
    const [settings, setSettings] = useState(null);
    const [summary, setSummary] = useState(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState('');
    // 403 — раздел не для этого человека (пилот или чужой отдел): встроенные
    // карточки в таком случае не показываются вовсе, а не пишут ошибку.
    const [forbidden, setForbidden] = useState(false);
    // Номер загрузки: ответ, который обогнали более новая загрузка или сводка, уже возвращённая сервером на
    // действие (applySummary — отметки файлов, 17.11.2026), не применяется. Иначе опрос сводки у Тез (раз в 5 с,
    // пока идёт проверка поездок), начатый до отметки, возвращал бы на экран прежние отметки.
    const loadSeq = useRef(0);

    const load = useCallback(async () => {
        if (!departmentId) return;
        const my = ++loadSeq.current;
        setLoading(true);
        setError('');
        try {
            const qs = period && period !== 'all' ? `?period=${encodeURIComponent(period)}` : '';
            const [sResp, lResp] = await Promise.all([
                fetch(`${apiBaseUrl}/api/dial_list/departments/${departmentId}/settings`, { credentials: 'include', headers: authHeaders() }),
                fetch(`${apiBaseUrl}/api/dial_list/departments/${departmentId}/leads/summary${qs}`, { credentials: 'include', headers: authHeaders() }),
            ]);
            if (my !== loadSeq.current) return;
            if (sResp.status === 403) { setForbidden(true); return; }
            if (!sResp.ok) throw new Error(await readError(sResp));
            const sData = await sResp.json();
            const lData = lResp.ok ? await lResp.json() : null;
            if (my !== loadSeq.current) return;
            setSettings(sData.settings || {});
            setSummary(lData);
        } catch (e) {
            if (my !== loadSeq.current) return;
            setError(e.message || 'Не удалось загрузить настройки обзвона');
        } finally {
            if (my === loadSeq.current) setLoading(false);
        }
    }, [apiBaseUrl, authHeaders, departmentId, period]);

    // Отдел и месяц, которые сейчас на экране: ответ на отметку, пришедший после их смены, не применяется
    // (summaryMatchesScope) — иначе он лёг бы поверх загрузки нового отдела или месяца (ревью 17.11.2026).
    const scopeRef = useRef({ departmentId, period });
    scopeRef.current = { departmentId, period };
    const applySummary = useCallback((data) => {
        if (!summaryMatchesScope(data, scopeRef.current)) return false;
        loadSeq.current += 1;
        setSummary(data);
        setLoading(false);
        return true;
    }, []);

    useEffect(() => { load(); }, [load]);

    const departmentProfile = settings ? normalizeProfile(settings.profile) : null;
    return {
        // applySummary — сводка, которую сервер уже вернул ответом на действие (отметки файлов,
        // 17.11.2026): экран обновляется сразу, без второго запроса.
        settings, summary, loading, error, forbidden, reload: load, applySummary,
        profile: departmentProfile,
        mismatch: departmentProfile !== null && departmentProfile !== normalizeProfile(profile),
    };
};

/* Интервалы недозвона автообзвона Тез: список минут, у каждого — вид словами, под
   списком — что это значит для попыток («2-я попытка — через 1 ч, 3-я — через 3 ч»). */
const RetryScheduleEditor = ({ values, onChange, maxAttempts, canEdit }) => {
    const list = Array.isArray(values) ? values : [];
    const schedule = scheduleFromInputs(list);
    const plan = retryPlanText(schedule, maxAttempts);
    const set = (idx, value) => onChange(list.map((v, i) => (i === idx ? value : v)));
    const remove = (idx) => onChange(list.filter((_, i) => i !== idx));
    // Новый интервал — копия последнего: так обычно и растёт лесенка «1 ч, 3 ч, 24 ч».
    const add = () => onChange([...list, list.length ? list[list.length - 1] : '60']);
    return (
        <div className="space-y-2">
            <div className="flex flex-wrap items-center gap-2">
                {list.map((value, idx) => (
                    // eslint-disable-next-line react/no-array-index-key
                    <div key={idx} className="flex items-center gap-1.5 rounded-xl bg-slate-50 py-1 pl-1 pr-1.5 ring-1 ring-slate-200/70">
                        <input
                            type="number"
                            min={1}
                            max={RETRY_MINUTES_MAX}
                            value={value}
                            onChange={(e) => set(idx, e.target.value)}
                            disabled={!canEdit}
                            aria-label={`Интервал ${idx + 1}, минут`}
                            className={`${iosInput} w-20 bg-white py-1.5 text-center font-mono`}
                        />
                        <span className="min-w-[3rem] text-[12px] tabular-nums text-slate-500">{formatMinutes(value) || '—'}</span>
                        {canEdit && (
                            <button type="button" onClick={() => remove(idx)} className={`${iosBtnGhost} px-1.5 py-1`} aria-label={`Убрать интервал ${idx + 1}`}>
                                <FaIcon className="fas fa-xmark" style={{ width: 10, height: 10 }} />
                            </button>
                        )}
                    </div>
                ))}
                {canEdit && list.length < RETRY_SCHEDULE_MAX && (
                    <button type="button" onClick={add} className={`${iosBtnGhost} py-1.5 text-[12.5px]`}>
                        <FaIcon className="fas fa-plus" style={{ width: 10, height: 10 }} /> Интервал
                    </button>
                )}
            </div>
            <div className="text-[12px] text-slate-500">
                {!schedule.length
                    ? 'Список пуст — повтор через «Повтор через, часов»'
                    : plan || 'Одна попытка: после недозвона водитель не возвращается'}
            </div>
        </div>
    );
};

/* Настройки автообзвона Тез (контракт 15.10.2026, §2) — вместо группы «Режим». Режима
   отдела целиком здесь нет намеренно (решение владельца): у Тез он остаётся выключенным,
   иначе «Настройки SIP» заперли бы карточки всех операторов, а телефоны всего отдела
   переключились бы в обзвон. Кому работать в режиме, руководитель включает лично —
   «Сотрудники» ниже; это и есть «операторы под распределение». Пояснения — под «i»,
   на экране числа и их вид словами. */
export const TezAutodialRows = ({ form, setForm, canEdit, numberInput, activation = false, hosted = false }) => {
    const schedule = scheduleFromInputs(form.retry_schedule);
    // «Активация» на линиях удалённого КЦ (режим линий, 26.11.2026): своих сотрудников у отдела нет — операторов
    // переводят в её режим во вкладке «Линии».
    const howEnabled = hosted
        ? 'Операторов переводят в режим «Активация» во вкладке «Линии» — по линии или все сразу: им сервер и раздаёт пачки. Режим отдела целиком здесь не включается. Телефон подхватывает эти настройки при следующем обновлении списка.'
        : `Режим включают каждому оператору лично — «Сотрудники» ниже: им сервер и раздаёт пачки. Режим отдела целиком ${activation ? 'здесь' : 'у Тез'} не включается. Телефон подхватывает эти настройки при следующем обновлении списка.`;
    return (
        <>
            <section className="space-y-1.5">
                <div className="flex items-center gap-1.5">
                    <span className={iosGroupLabel}>Автообзвон</span>
                    <IosHint label="Как включается режим" text={howEnabled} />
                </div>
                <div className={`${iosCard} divide-y divide-slate-100`}>
                    <Row
                        label="Автообзвон"
                        info="В статусе «Активный» телефон звонит сам, подряд: после итога и паузы — следующему водителю своей пачки, а кому пора перезвонить — первым. В статусе «Исход» автообзвон стоит: оператор сам звонит водителям из своих списков. В перерыве, тренинге, тех. перерыве и офлайне звонков нет. Выключено — телефон сам не звонит."
                    >
                        <IosToggle checked={!!form.auto_dial} disabled={!canEdit} onChange={(v) => setForm((f) => ({ ...f, auto_dial: v }))} />
                    </Row>
                    <Row
                        label="Пауза между звонками, с"
                        hint={formatSeconds(form.call_interval_sec)}
                        info="Сколько секунд телефон ждёт после итога, прежде чем звонить следующему водителю. Слишком короткая пауза упирается в лимит Binotel на число звонков."
                    >
                        {numberInput('call_interval_sec', ...LIMITS.call_interval_sec)}
                    </Row>
                    <Row
                        label="Постобработка, с"
                        hint={wrapupText(form.wrapup_sec)}
                        info="Сколько секунд после разговора у оператора на итог. Не успел — телефон сам ставит статус «Офлайн» (это время не оплачивается); чтобы продолжить, оператор заполняет итог и сам выбирает «Активный». 0 — без ограничения."
                    >
                        {numberInput('wrapup_sec', 0, LIMITS.wrapup_sec[1])}
                    </Row>
                    <Row
                        label="Строк за раз"
                        info="Сколько водителей оператор получает одной пачкой. Пачки выдаются по очереди, как в удалённом КЦ."
                    >
                        {numberInput('portion_size', ...LIMITS.portion_size)}
                    </Row>
                    {/* Доля повторов (владелец 30.11.2026: «поделить перезвоны на 5 % и 95 % новых») — у «Активации»;
                        у Тез свои сроки перезвона, доля там не ограничена. */}
                    {activation && (
                        <Row
                            label="Повторов в пачке, не больше, %"
                            hint={repeatShareHint(form.repeat_share_pct, form.portion_size)}
                            info="Повтор — водитель, с которым уже говорили и которого вернули в общий список: сброс, отказ или перезвон, который не взял свой оператор. Пока есть новые и недозвоны, повторов в пачке не больше этой доли; их мало — пачка короче; их нет — пачка из повторов. 100 — без ограничения."
                        >
                            {numberInput('repeat_share_pct', 0, REPEAT_SHARE_MAX)}
                        </Row>
                    )}
                </div>
            </section>

            <section className="space-y-1.5">
                <div className={iosGroupLabel}>Недозвон</div>
                <div className={`${iosCard} divide-y divide-slate-100`}>
                    <Row
                        label="Попыток на номер"
                        info="Сколько раз звонить водителю, который не берёт трубку. После последнего недозвона он в обзвон не возвращается."
                    >
                        {numberInput('max_attempts', ...LIMITS.max_attempts)}
                    </Row>
                    <Row
                        label="Интервалы недозвона, мин"
                        hint={formatSchedule(schedule) || 'не заданы'}
                        info="Пауза перед следующей попыткой после недозвона, в минутах: первое число — после первого недозвона, второе — после второго, последнее повторяется. Например 60, 180, 1440 — через 1 ч, 3 ч и 24 ч. Недозвон берёт любой оператор."
                        wrap
                    >
                        <RetryScheduleEditor
                            values={form.retry_schedule}
                            onChange={(list) => setForm((f) => ({ ...f, retry_schedule: list }))}
                            maxAttempts={Number(form.max_attempts) || 1}
                            canEdit={canEdit}
                        />
                    </Row>
                    {schedule.length === 0 && (
                        <Row
                            label="Повтор через, часов"
                            info="Пока интервалы не заданы, недозвон возвращается в пачки через столько часов."
                        >
                            {numberInput('retry_after_hours', ...LIMITS.retry_after_hours)}
                        </Row>
                    )}
                </div>
            </section>

            <section className="space-y-1.5">
                <div className={iosGroupLabel}>Перезвоны и дожим</div>
                <div className={`${iosCard} divide-y divide-slate-100`}>
                    <Row
                        label="Перезвон ждёт своего оператора, мин"
                        hint={formatMinutes(form.callback_own_minutes) || 'сразу любой'}
                        info="Перезвон и дожим сначала ждут оператора, который их назначил. Не позвонил за столько минут после срока — водителя может взять любой оператор. 0 — сразу любой."
                    >
                        {numberInput('callback_own_minutes', ...LIMITS.callback_own_minutes)}
                    </Row>
                    <Row
                        label="Дожать через, мин"
                        hint={formatMinutes(form.followup_after_min) || 'сразу'}
                        info={activation
                            ? 'Водитель обещал начать ездить, а поездок не прибавилось — через столько минут после обещанного времени он вернётся к своему оператору, чтобы дожать.'
                            : 'Водитель обещал выйти на линию, а завершённого заказа в TEZ APP так и нет — через столько минут после обещанного времени он вернётся к своему оператору, чтобы дожать.'}
                    >
                        {numberInput('followup_after_min', ...LIMITS.followup_after_min)}
                    </Row>
                </div>
            </section>
        </>
    );
};

/** Панель настроек отдела: режим, порция, повторы, обзваниваемый месяц, номер для линии оператора.
    profile='tez' — вместо режима отдела автообзвон, постобработка, расписание недозвонов,
    перезвоны и дожим (TezAutodialRows выше). */
/* campaign — строка обзвона «Обзвона СЗоК» (05.12.2026): название, проверка, «В архив»; onCampaignArchived — после
   архива (раздел переключается на другой обзвон). */
export const DialListSettingsPanel = ({ apiBaseUrl, authHeaders, departmentId, settings, periods = [], onSaved, canEdit = true, showToast, profile = PROFILE_REMOTE_CC,
    campaign = null, onCampaignArchived }) => {
    // Движок автообзвона — Тез и «Активация водителей» (26.11.2026); у активации ещё «Цель по поездкам».
    const isTez = isAutodialProfile(profile);
    const isActivation = normalizeProfile(profile) === PROFILE_ACTIVATION;
    const [form, setForm] = useState(null);
    const [saving, setSaving] = useState(false);

    const toast = useCallback((msg, kind = 'success') => {
        if (typeof showToast === 'function') showToast(msg, kind);
    }, [showToast]);

    useEffect(() => {
        if (!settings) return;
        setForm({
            enabled: !!settings.enabled,
            portion_size: String(settings.portion_size ?? 20),
            max_attempts: String(settings.max_attempts ?? 3),
            retry_after_hours: String(settings.retry_after_hours ?? 24),
            repeat_share_pct: String(settings.repeat_share_pct ?? REPEAT_SHARE_MAX),
            caller_id_for_employee: settings.caller_id_for_employee || '',
            active_period: settings.active_period || '',
            ...(isTez ? tezSettingsForm(settings) : remoteAutodialForm(settings)),
            ...(isActivation ? {
                trips_goal: String(settings.trips_goal ?? TRIPS_GOAL_DEFAULT),
                check_kind: checkOf(settings).kind,
                target_provider: checkOf(settings).target,
                campaign_name: campaign?.department_name || '',
            } : {}),
        });
    }, [settings, isTez, isActivation, campaign?.department_name]);
    const [archiving, setArchiving] = useState(false);
    // Проверку меняют, пока в обзвоне нет водителей (сервер скажет так же — 409).
    const checkLocked = Number(campaign?.leads_total || 0) > 0;

    const save = async () => {
        if (!form) return;
        // Тез: пределы проверяем до запроса (tezAutodial.js — те же, что у сервера), а
        // режим отдела не отправляем вовсе — он у Тез остаётся выключенным.
        const tezPayload = isTez ? tezSettingsPayload(form) : null;
        if (tezPayload) {
            const problem = validateTezSettings(tezPayload);
            if (problem) { toast(problem, 'error'); return; }
        }
        if (tezPayload && isActivation) {
            const goalProblem = validateTripsGoal(form.trips_goal);
            if (goalProblem) { toast(goalProblem, 'error'); return; }
            tezPayload.trips_goal = Number(String(form.trips_goal).trim());
            // Проверка обзвона (05.12.2026): вид и целевой провайдер.
            tezPayload.check_kind = form.check_kind;
            if (form.check_kind === CHECK_PROVIDER) {
                const target = String(form.target_provider || '').trim();
                if (!target) { toast('Укажите провайдера ЭДО, на которого переводим', 'error'); return; }
                tezPayload.target_provider = target;
            }
            if (campaign && !String(form.campaign_name || '').trim()) { toast('Назовите обзвон', 'error'); return; }
            // Доля повторов в пачке (30.11.2026): поле только у «Активации»; пустое — прежнее значение отдела.
            tezPayload.repeat_share_pct = repeatShareValue(form.repeat_share_pct, settings?.repeat_share_pct ?? REPEAT_SHARE_MAX);
        }
        // Автообзвон удалённого КЦ (09.12.2026): пределы паузы и постобработки — до запроса, как у Тез.
        const remoteAuto = tezPayload ? null : remoteAutodialPayload(form);
        if (remoteAuto) {
            const problem = validateRemoteAutodial(remoteAuto);
            if (problem) { toast(problem, 'error'); return; }
        }
        setSaving(true);
        try {
            const payload = tezPayload || {
                ...remoteAuto,
                enabled: form.enabled,
                portion_size: numOr(form.portion_size, 20),
                max_attempts: numOr(form.max_attempts, 3),
                retry_after_hours: numOr(form.retry_after_hours, 24),
                repeat_share_pct: repeatShareValue(form.repeat_share_pct, settings?.repeat_share_pct ?? REPEAT_SHARE_MAX),
                caller_id_for_employee: form.caller_id_for_employee.trim(),
                active_period: form.active_period || '',
            };
            const resp = await fetch(`${apiBaseUrl}/api/dial_list/departments/${departmentId}/settings`, {
                method: 'PUT',
                credentials: 'include',
                headers: authHeaders({ 'Content-Type': 'application/json' }),
                body: JSON.stringify(payload),
            });
            if (!resp.ok) throw new Error(await readError(resp));
            const newName = String(form.campaign_name || '').trim().replace(/\s+/g, ' ');
            if (campaign && isActivation && newName && newName !== campaign.department_name) {
                const renamed = await fetch(`${apiBaseUrl}/api/dial_list/campaigns/${departmentId}`, {
                    method: 'PUT', credentials: 'include', headers: authHeaders({ 'Content-Type': 'application/json' }),
                    body: JSON.stringify({ name: newName }),
                });
                if (!renamed.ok) throw new Error(await readError(renamed));
            }
            toast(isTez ? 'Настройки автообзвона сохранены. Телефоны подхватят их при следующем обновлении списка' : 'Настройки обзвона сохранены', 'success');
            onSaved?.();
        } catch (e) {
            toast(e.message || 'Не удалось сохранить', 'error');
        } finally {
            setSaving(false);
        }
    };

    const archive = async () => {
        if (!campaign || archiving) return;
        if (!window.confirm(`Убрать обзвон «${campaign.department_name || ''}» в архив? Его не будет в разделе и на линиях; база и история звонков останутся. Операторов этого обзвона сначала переключите во вкладке «Линии».`)) return;
        setArchiving(true);
        try {
            const resp = await fetch(`${apiBaseUrl}/api/dial_list/campaigns/${departmentId}`, {
                method: 'PUT', credentials: 'include', headers: authHeaders({ 'Content-Type': 'application/json' }),
                body: JSON.stringify({ archived: true }),
            });
            if (!resp.ok) throw new Error(await readError(resp));
            toast(`Обзвон «${campaign.department_name || ''}» в архиве`, 'success');
            onCampaignArchived?.();
        } catch (e) {
            toast(e.message || 'Не удалось убрать обзвон в архив', 'error');
        } finally {
            setArchiving(false);
        }
    };

    if (!form) {
        return <div className={`${iosCard} p-4 text-[13px] text-slate-500`}><FaIcon className="fas fa-spinner fa-spin" /> Загрузка…</div>;
    }

    const numberInput = (key, min, max) => (
        <input
            type="number"
            min={min}
            max={max}
            value={form[key]}
            onChange={(e) => setForm((f) => ({ ...f, [key]: e.target.value }))}
            disabled={!canEdit}
            className={`${iosInput} w-24 text-center font-mono`}
        />
    );

    return (
        <div className="space-y-4">
            {isActivation && (
                <section className="space-y-1.5">
                    <div className={iosGroupLabel}>Обзвон и проверка</div>
                    <div className={`${iosCard} divide-y divide-slate-100`}>
                        {campaign && (
                            <Row label="Название" hint="Так обзвон назван в переключателе раздела">
                                <input
                                    value={form.campaign_name}
                                    onChange={(e) => setForm((f) => ({ ...f, campaign_name: e.target.value }))}
                                    maxLength={120}
                                    disabled={!canEdit}
                                    className={`${iosInput} w-56`}
                                />
                            </Row>
                        )}
                        <Row
                            label="Проверка"
                            hint={checkLocked ? 'В обзвоне уже есть водители — проверку не меняют: заведите новый обзвон' : 'Что считается целью водителя'}
                            info={CHECK_HINT}
                        >
                            <IosSegmented
                                value={form.check_kind}
                                options={CHECK_OPTIONS.map(({ value, label }) => ({ value, label }))}
                                onChange={(v) => { if (canEdit && !checkLocked) setForm((f) => ({ ...f, check_kind: v })); }}
                                size="xs"
                                ariaLabel="Проверка обзвона"
                            />
                        </Row>
                        {form.check_kind === CHECK_TRIPS ? (
                            <Row
                                label="Цель по поездкам"
                                hint={`Добрал — уходит из обзвона. Сейчас: ${settings?.trips_goal ?? TRIPS_GOAL_DEFAULT}`}
                                info="Сколько завершённых поездок за всё время должен сделать водитель. Добрал — он уходит из обзвона, а оператору, который последним поговорил с ним не меньше 10 секунд, засчитывается успешка. Водители, у которых в файле уже столько поездок, не загружаются. Если цель поднять, уже добравшие в обзвон не вернутся; если опустить — следующая проверка уберёт тех, кто до неё дотянул."
                            >
                                {numberInput('trips_goal', TRIPS_GOAL_MIN, TRIPS_GOAL_MAX)}
                            </Row>
                        ) : (
                            <Row
                                label="Провайдер ЭДО"
                                hint={checkLocked ? 'В обзвоне уже есть водители — провайдера не меняют' : 'На кого переводим — как в кабинете Fleet'}
                                info="Перешёл на этого провайдера — водитель уходит из обзвона, а оператору, который последним поговорил с ним не меньше 10 секунд до перехода, засчитывается успешка. Кто уже у этого провайдера по файлу, не загружается."
                            >
                                <input
                                    value={form.target_provider}
                                    onChange={(e) => setForm((f) => ({ ...f, target_provider: e.target.value }))}
                                    maxLength={TARGET_PROVIDER_MAX}
                                    disabled={!canEdit || checkLocked}
                                    className={`${iosInput} w-40`}
                                />
                            </Row>
                        )}
                        {campaign && canEdit && (
                            <Row label="Архив" hint="База и история звонков останутся, в разделе обзвона не будет">
                                <button type="button" onClick={archive} disabled={archiving} className={iosBtnSecondary}>
                                    {archiving ? <FaIcon className="fas fa-spinner fa-spin" /> : <FaIcon className="fas fa-box-archive" />}
                                    В архив
                                </button>
                            </Row>
                        )}
                    </div>
                </section>
            )}
            {isTez ? (
                <TezAutodialRows form={form} setForm={setForm} canEdit={canEdit} numberInput={numberInput} activation={isActivation}
                    hosted={isActivation && settings?.host_department_id != null} />
            ) : (
                <section className="space-y-1.5">
                    <div className={iosGroupLabel}>Режим</div>
                    <div className={`${iosCard} divide-y divide-slate-100`}>
                        <Row
                            label="Обзвон из телефона включён"
                            hint="У операторов отдела в iCORE Phone появляется вкладка «Обзвон». Применяется после перезапуска телефона."
                        >
                            <IosToggle checked={form.enabled} disabled={!canEdit} onChange={(v) => setForm((f) => ({ ...f, enabled: v }))} />
                        </Row>
                        <Row label="Строк за раз" hint="Сколько ФИО оператор получает одной порцией">{numberInput('portion_size', 1, 100)}</Row>
                        <Row label="Попыток на номер" hint="После этого водитель в список не возвращается">{numberInput('max_attempts', 1, 20)}</Row>
                        <Row label="Повтор через, часов" hint="Через сколько недозвон снова попадёт в порции">{numberInput('retry_after_hours', 0, 720)}</Row>
                        <Row
                            label="Повторов в пачке, не больше, %"
                            hint={repeatShareHint(form.repeat_share_pct, form.portion_size)}
                            info="Повтор — водитель, с которым уже говорили и которого итог с «перезвонить» вернул в список. Пока есть водители, с которыми ещё не говорили (новые и недозвоны), повторов в пачке не больше этой доли. Такие водители кончились — пачка из повторов. 100 — без ограничения."
                        >
                            {numberInput('repeat_share_pct', 0, REPEAT_SHARE_MAX)}
                        </Row>
                    </div>
                </section>
            )}
            {/* Автообзвон удалённого КЦ (владелец 09.12.2026): в «Активном» телефон звонит сам, подряд. */}
            {!isTez && (
                <section className="space-y-1.5">
                    <div className={iosGroupLabel}>Автообзвон</div>
                    <div className={`${iosCard} divide-y divide-slate-100`}>
                        <Row label="Автообзвон" info={REMOTE_AUTODIAL_INFO}>
                            <IosToggle checked={!!form.auto_dial} disabled={!canEdit} onChange={(v) => setForm((f) => ({ ...f, auto_dial: v }))} />
                        </Row>
                        {form.auto_dial && (
                            <>
                                <Row label="Пауза между звонками, с" hint={formatSeconds(form.call_interval_sec)} info={REMOTE_INTERVAL_INFO}>
                                    {numberInput('call_interval_sec', ...LIMITS.call_interval_sec)}
                                </Row>
                                <Row label="Постобработка, с" hint={wrapupText(form.wrapup_sec)} info={REMOTE_WRAPUP_INFO}>
                                    {numberInput('wrapup_sec', 0, LIMITS.wrapup_sec[1])}
                                </Row>
                            </>
                        )}
                    </div>
                </section>
            )}

            {/* У Тез КЦ база к месяцу не привязана (владелец, 12.12.2026): месяца обзвона нет. */}
            {normalizeProfile(profile) !== PROFILE_TEZ && (
            <section className="space-y-1.5">
                <div className={iosGroupLabel}>База</div>
                <div className={`${iosCard} divide-y divide-slate-100`}>
                    <Row
                        label="Какой месяц обзванивается"
                        hint={`Операторы получают порции только из базы этого месяца. Сейчас: ${monthLabel(settings?.period) || 'текущий месяц'}. Номер может повторяться в базах разных месяцев.`}
                        wrap
                    >
                        <CustomSelect
                            value={form.active_period}
                            onChange={(v) => setForm((f) => ({ ...f, active_period: v }))}
                            disabled={!canEdit}
                            options={[{ value: '', label: 'Текущий календарный месяц (автоматически)' },
                                ...buildPeriodOptions(periods, { includeNext: true }).filter((o) => o.value !== 'all')]}
                            ariaLabel="Обзваниваемый месяц"
                        />
                    </Row>
                </div>
            </section>
            )}

            <section className="space-y-1.5">
                <div className={iosGroupLabel}>Звонок</div>
                <div className={`${iosCard} divide-y divide-slate-100`}>
                    <Row
                        label="Номер, который видит линия оператора"
                        hint="Что АТС подставляет как звонящего, когда соединяет оператора с водителем. Пусто — внутренний номер самого оператора. Номер водителя сюда не попадает никогда."
                        wrap
                    >
                        <input
                            type="text"
                            value={form.caller_id_for_employee}
                            onChange={(e) => setForm((f) => ({ ...f, caller_id_for_employee: e.target.value }))}
                            placeholder="например 100"
                            disabled={!canEdit}
                            className={`${iosInput} font-mono`}
                        />
                    </Row>
                </div>
            </section>

            {canEdit && (
                <div className="flex justify-end">
                    <button type="button" onClick={save} disabled={saving} className={iosBtnPrimary}>
                        <FaIcon className={saving ? 'fas fa-spinner fa-spin' : 'fas fa-check'} />
                        Сохранить
                    </button>
                </div>
            )}
        </div>
    );
};

/** Панель базы водителей отдела за месяц: цифры, загрузка файла, последние загрузки. */
/* Плитки базы автообзвона Тез (контракт §5, leads/summary): цель — выход на линию,
   поэтому «Подписали» здесь нет. Цвет — только со смыслом: зелёный — цель,
   янтарный — перезвоны и дожим, по которым пора звонить. Сервер, который новых
   ключей ещё не присылает, даёт прочерк, а не ноль: ноль соврал бы. */
const tezLeadTiles = (summary) => {
    const status = summary?.by_status || {};
    const has = (key) => summary && Object.prototype.hasOwnProperty.call(summary, key);
    const due = has('callbacks_due') || has('followups_due')
        ? (Number(summary.callbacks_due) || 0) + (Number(summary.followups_due) || 0) : '—';
    return [
        { label: 'Всего', value: summary?.total ?? 0, tone: 'text-slate-900',
            info: 'Водители базы выбранного месяца.' },
        { label: 'Уже на линии при загрузке', value: has('online_at_upload') ? summary.online_at_upload : '—', tone: 'text-slate-900',
            info: 'Работали ещё до загрузки базы: первый заказ месяца раньше, чем водителя загрузили. Обзвон им не нужен, успешек по ним нет.' },
        { label: 'Вышли на линию', value: has('online') ? summary.online : (summary?.signed ?? 0), tone: 'text-emerald-600',
            info: 'Всего водителей базы с завершённым заказом в TEZ APP в месяце базы. Такой водитель уходит из обзвона.' },
        { label: 'В обзвоне', value: (Number(status.new) || 0) + (Number(status.in_progress) || 0), tone: 'text-slate-900',
            info: 'Ещё не вышли на линию и не закрыты: новые и те, кому уже звонили.' },
        { label: 'Перезвоны и дожим к звонку', value: due, tone: Number(due) > 0 ? 'text-amber-600' : 'text-slate-900',
            info: 'Срок наступил: перезвон, который назначил оператор, или «дожать» водителя, обещавшего выйти на линию.' },
        { label: 'Обработано', value: (Number(status.done) || 0) + (Number(status.excluded) || 0), tone: 'text-slate-900',
            info: 'Обзвон закончен: дозвонились без перезвона, попытки кончились или руководитель исключил.' },
    ];
};

/* Плитки базы «Активации водителей» (26.11.2026, leads/summary): цель — добрал поездки, вторая цель — Sapar.
   Зелёный — цель, синий — Sapar. Ключа нет — прочерк, а не ноль. */
const activationLeadTiles = (summary) => {
    const status = summary?.by_status || {};
    const has = (key) => summary && Object.prototype.hasOwnProperty.call(summary, key);
    const dash = (key) => (has(key) ? summary[key] : '—');
    const goal = summary?.trips_goal ?? TRIPS_GOAL_DEFAULT;
    // Обзвон «провайдер» (05.12.2026): цель — переход на целевого провайдера, поездки не спрашиваются.
    if (isProviderCheck(summary)) {
        const { target } = checkOf(summary);
        return [
            { label: 'Всего', value: summary?.total ?? 0, tone: 'text-slate-900',
                info: 'Водители базы выбранного месяца.' },
            { label: goalTitle(summary), value: dash('reached'), tone: 'text-emerald-600',
                info: `Проверка карточкой Fleet нашла у водителя провайдера ${target}. Такой водитель уходит из обзвона; успешка — оператору, который последним поговорил с ним не меньше 10 секунд до перехода. Кто был у ${target} уже при первой проверке, — без успешки.` },
            { label: 'В обзвоне', value: (Number(status.new) || 0) + (Number(status.in_progress) || 0), tone: 'text-slate-900',
                info: `Ещё не перешли на ${target} и не закрыты: новые и те, кому уже звонили.` },
            { label: 'Проверено карточкой', value: dash('provider_checked'), tone: 'text-blue-600',
                info: 'Водители, чей провайдер уже показала карточка Fleet. Операторам выдают только их: провайдер из файла бывает старым.' },
            // Ждут проверки и не проверить (06.12.2026): без карточки водителя не выдают — вдруг он уже у целевого.
            { label: 'Ждут проверки ЭДО', value: dash('provider_waiting'),
                tone: Number(summary?.provider_waiting) > 0 ? 'text-amber-600' : 'text-slate-900',
                info: `Карточку Fleet ещё не спросили — операторам такого водителя пока не выдают: вдруг он уже у ${target}. Проверка идёт сама: сразу после загрузки и каждые полчаса, около 16 карточек в минуту.` },
            { label: 'Не проверить ЭДО', value: dash('provider_unknown'), tone: 'text-slate-900',
                info: 'Карточку не открыть: у учётки Fleet нет доступа к парку водителя, его нет в парке или CRM его не знает. Операторам не выдаётся; проверка повторится через сутки.' },
            { label: 'Перезвоны и дожим', value: (Number(summary?.callbacks) || 0) + (Number(summary?.followups) || 0),
                tone: 'text-slate-900', info: 'Водители, которым оператор назначил перезвон или «дожать» (обещали перейти).' },
        ];
    }
    return [
        { label: 'Всего', value: summary?.total ?? 0, tone: 'text-slate-900',
            info: 'Водители базы выбранного месяца.' },
        { label: reachedGoalLabel(goal), value: dash('reached'), tone: 'text-emerald-600',
            info: `Водители базы, у которых по CRM завершённых поездок уже не меньше цели (${goal}). Такой водитель уходит из обзвона; успешка — оператору, который последним поговорил с ним не меньше 10 секунд до этого.` },
        { label: 'В обзвоне', value: (Number(status.new) || 0) + (Number(status.in_progress) || 0), tone: 'text-slate-900',
            info: 'Ещё не добрали поездки и не закрыты: новые и те, кому уже звонили.' },
        { label: 'Перезвоны и дожим', value: (Number(summary?.callbacks) || 0) + (Number(summary?.followups) || 0),
            tone: 'text-slate-900', info: 'Водители, которым оператор назначил перезвон или «дожать» (обещали начать ездить).' },
    ];
};

/* Проверка водителей «Активации» (leads/summary → activation_check): поездки в CRM и провайдер в кабинете Fleet. */
const ActivationCheckCard = ({ summary }) => {
    const check = summary?.activation_check;
    if (!check) return null;
    let state;
    if (check.configured === false) state = 'CRM не настроена на сервере — поездки не проверяются';
    else if (check.running) state = 'идёт проверка…';
    else if (check.last_run) state = `проверено ${whenText(check.last_run)}`;
    else state = 'ещё не проверяли';
    const warning = checkWarning(summary);
    const stats = check.configured === false ? [] : [
        { label: 'Поездки (CRM)', value: summary?.trips_checked },
        { label: 'Провайдер по карточке', value: summary?.provider_checked },
        { label: 'Без ID водителя', value: summary?.without_driver_id, bad: true },
    ].filter((x) => x.value !== undefined && x.value !== null && !(x.bad && !Number(x.value)));
    return (
        <section className="space-y-1.5">
            <div className="flex items-center gap-1.5">
                <span className={iosGroupLabel}>Поездки и провайдер ЭДО</span>
                <IosHint text="Сервер проверяет базу каждые 30 минут и сразу после загрузки: поездки каждого водителя (завершённые за всё время) спрашивает в CRM раз в час, провайдера ЭДО — по одной карточке кабинета Fleet (около 20 карточек в минуту): сначала тех, с кем говорили после прошлой проверки, потом тех, о ком известно только из файла, остальных — раз в сутки. Кто уже на Sapar, не перепроверяется. Перед звонком сервер освежает поездки этого водителя, а провайдера — если ему больше 6 часов." />
            </div>
            <div className={`${iosCard} flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3`}>
                <div className={`flex min-w-0 items-center gap-2 text-[13px] ${check.configured === false ? 'text-amber-700' : 'text-slate-700'}`}>
                    {check.running && <FaIcon className="fas fa-spinner fa-spin" />}
                    <span className="min-w-0">{state}</span>
                </div>
                {stats.map((x) => (
                    <div key={x.label} className="text-[12.5px] text-slate-500">
                        {x.label} <span className={`font-semibold tabular-nums ${x.bad ? 'text-rose-600' : 'text-slate-900'}`}>{x.value}</span>
                    </div>
                ))}
            </div>
            {warning && check.configured !== false && (
                <div className="rounded-xl bg-amber-50 px-3 py-2 text-[12.5px] text-amber-800">{warning}</div>
            )}
        </section>
    );
};

/* Проверка поездок в TEZ APP (leads/summary → trip_check): идёт / когда была / что нашла. */
const TripCheckCard = ({ check }) => {
    if (!check) return null;
    let state;
    if (check.configured === false) state = 'TEZ APP не настроен на сервере — поездки не проверяются';
    else if (check.running) state = 'идёт проверка…';
    else if (check.last_run) state = `проверено ${whenText(check.last_run)}`;
    else state = 'ещё не проверяли';
    const stats = check.configured === false ? [] : [
        { label: 'Проверено', value: check.checked },
        { label: 'Вышли на линию', value: check.online },
        { label: 'Ошибок', value: check.errors },
    ].filter((s) => s.value !== undefined && s.value !== null);
    return (
        <section className="space-y-1.5">
            <div className="flex items-center gap-1.5">
                <span className={iosGroupLabel}>Поездки в TEZ APP</span>
                <IosHint text="Раз в 30 минут и сразу после загрузки базы сервер спрашивает TEZ APP по номеру, был ли у водителя завершённый заказ в месяце базы. Вышел на линию — водитель уходит из обзвона, а успешка засчитывается оператору, который последним поговорил с ним не меньше 10 секунд до первого заказа. «Нет аккаунта» от «не ездил» TEZ APP не отличает." />
            </div>
            <div className={`${iosCard} flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3`}>
                <div className={`flex min-w-0 items-center gap-2 text-[13px] ${check.configured === false ? 'text-amber-700' : 'text-slate-700'}`}>
                    {check.running && <FaIcon className="fas fa-spinner fa-spin" />}
                    <span className="min-w-0">{state}</span>
                </div>
                {stats.map((s) => (
                    <div key={s.label} className="text-[12.5px] text-slate-500">
                        {s.label} <span className={`font-semibold tabular-nums ${s.label === 'Ошибок' && Number(s.value) > 0 ? 'text-rose-600' : 'text-slate-900'}`}>{s.value}</span>
                    </div>
                ))}
            </div>
        </section>
    );
};

/* Части остатка точками (queueState.js): «● Ждут повтора 346 с 19:35». compact — под полосой файла, мельче. */
const QueueLegend = ({ parts, compact = false }) => (
    <div className={`flex flex-wrap ${compact ? 'mt-1.5 gap-x-3 gap-y-0.5 text-[11.5px]' : 'gap-x-4 gap-y-1.5 text-[12.5px]'} text-slate-500`}>
        {parts.map((p) => (
            <span key={p.key} className="inline-flex items-center gap-1.5 tabular-nums">
                <span className={`${compact ? 'h-1.5 w-1.5' : 'h-2 w-2'} shrink-0 rounded-full ${p.dot}`} aria-hidden="true" />
                <span>{p.label}</span>
                <span className="font-semibold text-slate-800">{p.count}</span>
                {p.when && <span>{p.when}</span>}
            </span>
        ))}
    </div>
);

/* «Кому звонить сейчас» (владелец, 10.12.2026: «Надо в отображении визуально отображать такие моменты»): все, кто ещё в
   обзвоне, по частям — заголовок (есть ли кому звонить и почему нет), полоса и точки. Сервер без разбивки или не
   обзваниваемый месяц — карточки нет. */
const QueueCard = ({ queue, activation = false }) => {
    const q = queueOf(queue);
    const head = queueHeadline(q);
    if (!q || !head) return null;
    const parts = queueParts(q);
    const tone = head.tone === 'blue' ? 'text-sky-700' : head.tone === 'amber' ? 'text-amber-700' : 'text-slate-700';
    return (
        <section className="space-y-1.5">
            <div className="flex items-center gap-1.5 px-1">
                <span className={iosGroupLabel}>Кому звонить сейчас</span>
                <IosHint text={queueHint(activation)} label="Что значит «Кому звонить сейчас»" />
            </div>
            <div className={`${iosCard} space-y-2.5 px-4 py-3`}>
                <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                    <div className={`text-[15px] font-semibold ${tone}`}>{head.title}</div>
                    {q.total > 0 && <div className="text-[12px] tabular-nums text-slate-500">в обзвоне {q.total}</div>}
                </div>
                {head.note && <div className="text-[12.5px] text-slate-600">{head.note}</div>}
                {parts.length > 0 && (
                    <div
                        className="flex h-2 gap-px overflow-hidden rounded-full bg-slate-100"
                        role="img"
                        aria-label={parts.map((p) => `${p.label} ${p.count}`).join(', ')}
                    >
                        {parts.map((p) => (
                            <div key={p.key} className={`h-full min-w-[4px] ${p.bar}`} style={{ width: `${p.share * 100}%` }} />
                        ))}
                    </div>
                )}
                {parts.length > 0 && <QueueLegend parts={parts} />}
            </div>
        </section>
    );
};

/* Строка файла в «Загрузках за месяц» (точечная обработка, владелец 17.11.2026). Слева — кружок отметки «в работе»
   (как выбор в списках iOS: пустой — не отмечен, синий с галочкой — отмечен), справа — сколько водителей файла уже
   обработано. Под названием — что дала загрузка; справа — сколько осталось и цель отдела. Полоса: зелёное — цель,
   синее — остальные обработанные. Пока отмечены другие файлы, неотмеченный приглушён: его водителей операторы не
   получают. Нажатие по всей строке — отметить или снять (только обзваниваемый месяц и с правом правки). */
const BatchRow = ({ batch, isTez, goalText = '', mark, paused, busy, onToggle, always = false }) => {
    const pr = batchProgress(batch);
    // Кому из «осталось» звонить сейчас (10.12.2026, queueState.js): у обзваниваемого месяца — точками под полосой.
    const rest = pr.open > 0 ? queueParts(batch.queue) : [];
    // «Заявки с сайта» (09.12.2026): строки — это заявки, они приходят сами и всегда в работе.
    const upload = [fmtDate(batch.created_at), always ? `заявок ${batch.rows_total ?? 0}` : `строк ${batch.rows_total ?? 0}`];
    if (batch.rows_new) upload.push(`новых ${batch.rows_new}`);
    if (batch.rows_duplicate) upload.push(`повтор ${batch.rows_duplicate}`);
    if (always) upload.push('всегда в работе');
    const problems = [
        batch.rows_bad_iin > 0 ? `без ИИН ${batch.rows_bad_iin}` : '',
        batch.rows_invalid > 0 ? `без номера ${batch.rows_invalid}` : '',
    ].filter(Boolean);
    const body = (
        <>
            {mark !== null && (mark
                ? (
                    <span className="mt-0.5 grid h-[22px] w-[22px] shrink-0 place-items-center rounded-full bg-blue-600 text-white" aria-hidden="true">
                        <Check size={13} strokeWidth={3.2} />
                    </span>
                )
                : <span className="mt-0.5 h-[22px] w-[22px] shrink-0 rounded-full ring-[1.5px] ring-inset ring-slate-300" aria-hidden="true" />)}
            <div className={`min-w-0 flex-1 transition-opacity ${paused ? 'opacity-60' : ''}`}>
                <div className="flex items-baseline justify-between gap-3">
                    <div className="truncate text-[13.5px] font-medium text-slate-800" title={batch.file_name || ''}>{batch.file_name || 'файл'}</div>
                    {pr.total > 0 && <div className="shrink-0 text-[13px] font-semibold tabular-nums text-slate-700">{pr.pct}&nbsp;%</div>}
                </div>
                <div className="mt-0.5 flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5 text-[11.5px] text-slate-500">
                    <span className="tabular-nums">
                        {upload.join(' · ')}
                        {problems.length > 0 && <span className="text-rose-600">{` · ${problems.join(' · ')}`}</span>}
                    </span>
                    {!pr.known ? null : pr.total > 0 ? (
                        <span className="tabular-nums">
                            {`осталось ${pr.open}`}
                            {pr.goal > 0 && <span className="text-emerald-600">{` · ${goalText || goalLabel(isTez)} ${pr.goal}`}</span>}
                        </span>
                    ) : <span>водителей нет</span>}
                </div>
                {pr.total > 0 && (
                    <div className="mt-2 flex h-1.5 overflow-hidden rounded-full bg-slate-100" aria-hidden="true">
                        <div className="h-full bg-emerald-500" style={{ width: `${pr.goalShare * 100}%` }} />
                        <div className="h-full bg-blue-500" style={{ width: `${pr.restShare * 100}%` }} />
                    </div>
                )}
                {rest.length > 0 && <QueueLegend parts={rest} compact />}
            </div>
        </>
    );
    if (!onToggle) return <div className="flex items-start gap-3 px-4 py-3">{body}</div>;
    return (
        <button
            type="button"
            role="checkbox"
            aria-checked={!!mark}
            aria-label={`${batch.file_name || 'файл'}: ${mark ? 'в работе' : 'не в работе'}`}
            disabled={busy}
            onClick={() => onToggle(batch.id)}
            className={`flex w-full items-start gap-3 px-4 py-3 text-left transition active:scale-[0.995] disabled:cursor-wait ${mark ? 'bg-blue-50/50' : 'hover:bg-slate-50'}`}
        >
            {body}
        </button>
    );
};

export const DialListLeadsPanel = ({ apiBaseUrl, authHeaders, departmentId, summary, period = '', onPeriodChange, onChanged, onSummary, canEdit = true, showToast, profile = PROFILE_REMOTE_CC, campaignName = '' }) => {
    // Движок автообзвона — Тез и «Активация водителей» (26.11.2026): у активации свой файл, плитки и проверки.
    const isTez = isAutodialProfile(profile);
    const isActivation = normalizeProfile(profile) === PROFILE_ACTIVATION;
    // Тез КЦ (владелец, 12.12.2026): база одна, к месяцу не привязана — ни выбора месяца, ни «за ноябрь».
    const unbound = normalizeProfile(profile) === PROFILE_TEZ;
    const [uploading, setUploading] = useState(false);
    const [dragOver, setDragOver] = useState(false);
    // Тез: что сказал сервер о последней загрузке (зеркало в базу успешек — вкладку
    // «Успешки», проверка поездок) — живёт до смены отдела, тост пропадает за секунды.
    const [lastUpload, setLastUpload] = useState(null);
    // Тез: до какого момента опрашивать сводку после загрузки — проверка поездок
    // идёт фоном, и плитки «вышли на линию» догоняют её сами, без кнопки «Обновить».
    const [pollUntil, setPollUntil] = useState(0);
    const fileRef = useRef(null);
    // Города по ИИН (19.10.2026): свой файл и своя загрузка, база не трогается.
    const citiesRef = useRef(null);
    const [citiesBusy, setCitiesBusy] = useState(false);
    // Точечная обработка (17.11.2026): отметки, которые сервер сейчас сохраняет (список id — экран показывает их
    // сразу), и идёт ли сохранение: на это время строки не нажимаются, и два нажатия подряд не разойдутся
    // порядком ответов.
    const [focusDraft, setFocusDraft] = useState(null);
    const [focusBusy, setFocusBusy] = useState(false);

    const toast = useCallback((msg, kind = 'success') => {
        if (typeof showToast === 'function') showToast(msg, kind);
    }, [showToast]);
    // onChanged — перечитать отдел (настройки + сводку); в зависимости опроса не кладём.
    const reloadSummary = useStableCallback(() => onChanged?.());

    useEffect(() => { setLastUpload(null); setPollUntil(0); setFocusDraft(null); }, [departmentId]);
    useEffect(() => { setFocusDraft(null); }, [period]);

    const tripRunning = !!(summary?.trip_check?.running || summary?.activation_check?.running);
    useEffect(() => {
        if (!isTez || (!tripRunning && Date.now() > pollUntil)) return undefined;
        const timer = setTimeout(reloadSummary, 5000);
        return () => clearTimeout(timer);
    }, [isTez, tripRunning, pollUntil, summary, reloadSummary]);

    const shownPeriod = unbound ? '' : (period || summary?.period || '');
    const isActive = unbound || (summary ? summary.is_active_period !== false : true);
    const periodOptions = buildPeriodOptions(summary?.periods || [], { includeNext: true, activePeriod: summary?.active_period });

    const upload = async (file) => {
        if (!file || !canEdit) return;
        setUploading(true);
        try {
            const body = new FormData();
            body.append('file', file);
            if (shownPeriod) body.append('period', shownPeriod);
            const resp = await fetch(`${apiBaseUrl}/api/dial_list/departments/${departmentId}/leads/upload`, {
                method: 'POST',
                credentials: 'include',
                headers: authHeaders(),
                body,
            });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(data?.error || `HTTP ${resp.status}`);
            // Не загрузилось ничего из-за ИИН — это ошибка файла, а не успех.
            const failedAll = !data.rows_new && !data.rows_duplicate && (data.rows_bad_iin || data.rows_invalid);
            // Отмечены другие файлы обзваниваемого месяца — новый сам в работу не встаёт: сказать сразу.
            const focusNote = uploadFocusNote(summary, { isActive, failed: Boolean(failedAll) });
            const withFocusNote = (text) => (focusNote ? `${text}. ${focusNote}` : text);
            if (isActivation) {
                const nothing = !data.rows_new && !data.rows_duplicate;
                toast(withFocusNote(activationUploadSummary(data, monthLabel(data.period || shownPeriod))),
                    nothing && (data.rows_bad_id || data.rows_invalid) ? 'error' : 'success');
                setLastUpload({ fileName: file.name, at: new Date().toISOString(), data, mirror: null });
                setPollUntil(Date.now() + 90 * 1000);
            } else if (isTez) {
                toast(withFocusNote(tezUploadSummary(data, unbound ? '' : monthLabel(data.period || shownPeriod))),
                    failedAll ? 'error' : 'success');
                // Сбой зеркала загрузку не валит (контракт §5) — но руководитель должен
                // знать, что во второй базе этого файла нет: отдельным тостом-ошибкой.
                const mirror = mirrorSummary(data.mirror);
                if (mirror && !mirror.ok) toast(mirror.text, 'error');
                setLastUpload({ fileName: file.name, at: new Date().toISOString(), data, mirror });
                setPollUntil(Date.now() + 90 * 1000);
            } else {
                toast(withFocusNote(uploadSummary(data, shownPeriod)), failedAll ? 'error' : 'success');
            }
            onChanged?.();
        } catch (e) {
            toast(e.message || 'Не удалось загрузить список', 'error');
        } finally {
            setUploading(false);
            if (fileRef.current) fileRef.current.value = '';
        }
    };

    // Точечная обработка: ровно эти файлы «в работе» (пусто — вся база). Ответ сервера — свежая сводка: её и
    // показываем (onSummary), без второго запроса. Отказ — сказать почему и перечитать: отметки мог поменять
    // кто-то другой.
    const saveFocus = async (ids) => {
        if (focusBusy || !canEdit) return;
        setFocusDraft(ids);
        setFocusBusy(true);
        try {
            const resp = await fetch(`${apiBaseUrl}/api/dial_list/departments/${departmentId}/batches/focus`, {
                method: 'PUT',
                credentials: 'include',
                headers: authHeaders({ 'Content-Type': 'application/json' }),
                body: JSON.stringify({ batch_ids: ids, ...(shownPeriod ? { period: shownPeriod } : {}) }),
            });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(data?.error || `HTTP ${resp.status}`);
            // Ответ про другой отдел или месяц (их сменили, пока шло сохранение) экран не трогает: там уже
            // грузятся свои данные.
            if (typeof onSummary !== 'function') onChanged?.();
            else onSummary(data);
        } catch (e) {
            toast(focusErrorText(e), 'error');
            onChanged?.();
        } finally {
            setFocusDraft(null);
            setFocusBusy(false);
        }
    };

    const uploadCities = async (file) => {
        if (!file || !canEdit) return;
        setCitiesBusy(true);
        try {
            const body = new FormData();
            body.append('file', file);
            if (shownPeriod) body.append('period', shownPeriod);
            const resp = await fetch(`${apiBaseUrl}/api/dial_list/departments/${departmentId}/leads/cities`, {
                method: 'POST',
                credentials: 'include',
                headers: authHeaders(),
                body,
            });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(data?.error || `HTTP ${resp.status}`);
            // Ни один ИИН списка не нашёлся в базе — скорее всего, не тот месяц или не тот файл.
            toast(citiesSummary(data, monthLabel(data.period || shownPeriod)), data.matched ? 'success' : 'error');
        } catch (e) {
            toast(e.message || 'Не удалось загрузить города', 'error');
        } finally {
            setCitiesBusy(false);
            if (citiesRef.current) citiesRef.current.value = '';
        }
    };

    const onDrop = (e) => {
        e.preventDefault();
        setDragOver(false);
        upload(e.dataTransfer?.files?.[0]);
    };

    // Подписавшие документы — своей плиткой: их больше не обзванивают, и в «Не
    // звонили» / «В работе» они бы врали (сервер их туда и не считает).
    const tiles = isActivation ? activationLeadTiles(summary) : isTez ? tezLeadTiles(summary) : [
        { label: 'Всего', value: summary?.total ?? 0, tone: 'text-slate-900' },
        { label: 'Не звонили', value: summary?.by_status?.new ?? 0, tone: 'text-slate-900' },
        { label: 'В работе', value: summary?.by_status?.in_progress ?? 0, tone: 'text-amber-600' },
        { label: 'Закрыто', value: summary?.by_status?.done ?? 0, tone: 'text-slate-900' },
        { label: 'Подписали', value: summary?.signed ?? 0, tone: 'text-emerald-600' },
        { label: 'Доступно сейчас', value: isActive ? (summary?.pool_available ?? 0) : '—', tone: 'text-blue-600' },
    ];

    // Точечная обработка (17.11.2026): отметки — только у обзваниваемого месяца (из других пул никого не выдаёт)
    // и только у сервера, который о них знает (ключ focus в сводке).
    const batches = withFocusDraft(summary?.batches || [], focusDraft);
    const focusShown = isActive && Boolean(summary?.focus);
    const focusOn = focusShown && batches.some((b) => b.focused);
    const waitingText = focusShown && !focusDraft ? focusWaitingText(summary) : '';

    return (
        <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2 px-1">
                <div className="flex items-center gap-2">
                    <div className={iosGroupLabel}>{unbound ? 'База' : 'База за месяц'}</div>
                    {summary && !unbound && (
                        <IosBadge tone={isActive ? 'green' : 'slate'}>{isActive ? 'обзванивается' : 'не обзванивается'}</IosBadge>
                    )}
                </div>
                <div className="flex w-full flex-wrap items-center justify-end gap-2 sm:w-auto">
                    {/* Водители базы показанного месяца в Excel — «Активация водителей» (владелец 30.11.2026). */}
                    {isActivation && (
                        <DialListBaseExport
                            apiBaseUrl={apiBaseUrl}
                            authHeaders={authHeaders}
                            departmentId={departmentId}
                            period={shownPeriod}
                            name={campaignName}
                        />
                    )}
                    {!unbound && (
                        <CustomSelect
                            value={shownPeriod}
                            onChange={(v) => onPeriodChange?.(v)}
                            options={periodOptions}
                            className="w-full sm:w-72"
                            ariaLabel="Месяц базы"
                        />
                    )}
                </div>
            </div>
            {summary && !isActive && (
                <div className="rounded-xl bg-amber-50 px-3 py-2 text-[12.5px] text-amber-800">
                    Операторы сейчас получают порции из базы за {monthLabel(summary.active_period)}. Чтобы обзванивать этот месяц, переключите его во вкладке «Настройки».
                </div>
            )}
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-6">
                {tiles.map((t) => (
                    <div key={t.label} className={`${iosCard} px-3 py-3`}>
                        <div className={`text-[20px] font-semibold tabular-nums ${t.tone}`}>{t.value}</div>
                        {t.info ? (
                            <div className="flex items-start gap-1 text-[11.5px] text-slate-500">
                                <span className="min-w-0">{t.label}</span>
                                <IosHint text={t.info} label={`Что значит «${t.label}»`} align="right" />
                            </div>
                        ) : (
                            <div className="text-[11.5px] text-slate-500">{t.label}</div>
                        )}
                    </div>
                ))}
            </div>

            {isActive && <QueueCard queue={summary?.queue} activation={isActivation} />}

            {isActivation && <ActivationCheckCard summary={summary} />}
            {isTez && !isActivation && <TripCheckCard check={summary?.trip_check} />}

            {isTez && lastUpload && (
                <section className="space-y-1.5">
                    <div className={iosGroupLabel}>Последняя загрузка</div>
                    <div className={`${iosCard} divide-y divide-slate-100 overflow-hidden`}>
                        <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
                            <div className="min-w-0">
                                <div className="truncate text-[13.5px] font-medium text-slate-800">{lastUpload.fileName}</div>
                                <div className="text-[11.5px] text-slate-500">
                                    {(isActivation ? activationUploadSummary : tezUploadSummary)(lastUpload.data, unbound ? '' : monthLabel(lastUpload.data.period || shownPeriod))}
                                </div>
                            </div>
                            {(lastUpload.data.trip_check === 'queued' || lastUpload.data.activation_check === 'queued') && (
                                <IosBadge tone="blue">проверка поездок поставлена</IosBadge>
                            )}
                        </div>
                        {lastUpload.mirror && (
                            <div className={`px-4 py-3 text-[12.5px] ${lastUpload.mirror.ok ? 'text-slate-600' : 'text-rose-600'}`}>
                                {lastUpload.mirror.text}
                            </div>
                        )}
                    </div>
                </section>
            )}

            {canEdit && (
                <div
                    onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
                    onDragLeave={() => setDragOver(false)}
                    onDrop={onDrop}
                    className={`rounded-2xl border-2 border-dashed px-6 py-8 text-center transition ${
                        dragOver ? 'border-blue-400 bg-blue-50/60' : 'border-slate-200 bg-white'
                    }`}
                >
                    <div className="mx-auto grid h-12 w-12 place-items-center rounded-2xl bg-blue-50 text-blue-600">
                        <FaIcon className={uploading ? 'fas fa-spinner fa-spin' : 'fas fa-file-arrow-up'} style={{ width: 18, height: 18 }} />
                    </div>
                    <div className="mt-3 text-[14px] font-semibold text-slate-800">Загрузить список водителей{shownPeriod && !unbound ? ` за ${monthLabel(shownPeriod)}` : ''}</div>
                    {isActivation ? (
                        <div className="mt-1 text-[12.5px] text-slate-500">
                            Перетащите сюда выгрузку «Новички по поездкам с ЭДО» (Excel или CSV) с колонками <b>ID водителя</b>, <b>ФИО</b>, <b>Телефон</b>, <b>Завершено поездок</b> и <b>Провайдер ЭДО</b>, или выберите файл.{' '}
                            <span className="inline-block align-middle">
                                <IosHint
                                    align="right"
                                    text={isProviderCheck(summary)
                                        ? `ID водителя обязателен: по нему сервер находит в кабинете Fleet его провайдера ЭДО. Читаются все листы файла с такими колонками; водители, у которых в файле уже провайдер ${checkOf(summary).target}, не загружаются. ИИН, «Диспетчерская» и «Дата регистрации» необязательны: город берётся из скобок «Диспетчерской». Провайдер из файла виден, пока сервер его не проверит. Внутри месяца повторные номера и ID не дублируются; в базе другого месяца тот же водитель допускается.`
                                        : `ID водителя обязателен: по нему сервер узнаёт в CRM поездки водителя. Читаются все листы файла с такими колонками; водители, у которых в файле уже ${summary?.trips_goal ?? TRIPS_GOAL_DEFAULT} поездок и больше (цель из «Настроек»), не загружаются. ИИН, «Диспетчерская» и «Дата регистрации» необязательны: город берётся из скобок «Диспетчерской». Поездки из файла видны, пока сервер их не проверит. Внутри месяца повторные номера и ID не дублируются; в базе другого месяца тот же водитель допускается.`}
                                />
                            </span>
                        </div>
                    ) : isTez ? (
                        <div className="mt-1 text-[12.5px] text-slate-500">
                            Перетащите сюда CSV или Excel с колонками <b>fio</b>, <b>phone</b> и, если есть, <b>город</b>, или выберите файл.{' '}
                            <span className="inline-block align-middle">
                                <IosHint
                                    align="right"
                                    text="ИИН не нужен: колонку iin, если она есть, сервер пропустит. Колонка «город» необязательна: город виден в карточке водителя у оператора и в журнале, по нему «Воронка ОП» во вкладке «Аналитика» разбивается по городам; если загрузить тот же файл с городами ещё раз, город проставится и уже загруженным водителям. База одна, без месяца: новые водители добавляются к ней, а кто в ней уже есть — повтор. Повтор, по которому обзвон закончен (итог, кончились попытки или выходил на линию), файл возвращает в обзвон: с пометкой «уже был в базе», если прошлая загрузка была не раньше месяца назад, иначе как нового. Водитель остаётся в обзвоне, пока не выйдет на линию, в каком бы месяце это ни случилось. Тот же файл сам попадает в базу успешек текущего месяца — по ней во вкладке «Успешки» считаются успешки и зарплата ОП; не вышедшие водители базы переходят в каждый следующий месяц сами. Сразу после загрузки сервер проверяет поездки в TEZ APP: кто уже вышел на линию, из обзвона уходит."
                                />
                            </span>
                        </div>
                    ) : (
                        <div className="mt-1 text-[12.5px] text-slate-500">
                            Перетащите сюда CSV или Excel с колонками <b>fio</b>, <b>phone</b> и <b>iin</b>, или выберите файл.{' '}
                            <span className="inline-block align-middle">
                                <IosHint
                                align="right"
                                    text="ИИН обязателен: по нему сервер проверяет в Sapar, подписал ли водитель документы. Строки без ИИН или с ошибкой в нём не загружаются — после загрузки покажем их номера. В Excel задайте колонке iin текстовый формат: иначе длинный ИИН может превратиться в число вида 5,03E+11. Колонка «город» необязательна: по ней строится отчёт «Подписание водителей по городам». Внутри месяца повторные номера и ИИН не дублируются; в базе другого месяца тот же водитель допускается."
                                />
                            </span>
                        </div>
                    )}
                    <input
                        ref={fileRef}
                        type="file"
                        accept=".csv,.xlsx,.xlsm"
                        className="hidden"
                        onChange={(e) => upload(e.target.files?.[0])}
                    />
                    <div className="mt-4 flex flex-wrap items-center justify-center gap-2">
                        <button type="button" onClick={() => fileRef.current?.click()} disabled={uploading} className={iosBtnPrimary}>
                            <FaIcon className="fas fa-folder-open" />
                            Выбрать файл
                        </button>
                        {/* Города по ИИН — у удалённого КЦ: в базе автообзвона Тез ИИН нет. */}
                        {!isTez && (
                            <span className="inline-flex items-center gap-1">
                                <input
                                    ref={citiesRef}
                                    type="file"
                                    accept=".csv,.xlsx,.xlsm"
                                    className="hidden"
                                    onChange={(e) => uploadCities(e.target.files?.[0])}
                                />
                                <button type="button" onClick={() => citiesRef.current?.click()} disabled={citiesBusy} className={iosBtnGhost}>
                                    <FaIcon className={citiesBusy ? 'fas fa-spinner fa-spin' : 'fas fa-building'} />
                                    Города по ИИН
                                </button>
                                <IosHint text={CITIES_HINT} align="right" label="Как загрузить города" />
                            </span>
                        )}
                    </div>
                </div>
            )}

            <section className="space-y-1.5">
                <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 px-1">
                    <div className="flex items-center gap-1.5">
                        <span className={iosGroupLabel}>{unbound ? 'Загрузки' : `Загрузки за ${monthLabel(shownPeriod) || 'месяц'}`}</span>
                        {focusShown && batches.length > 0 && (
                            <IosHint text={focusHint(isTez, isActivation)} label="Как выбрать файлы для обзвона" />
                        )}
                    </div>
                    {focusShown && batches.length > 0 && (
                        <div className="flex items-center gap-1 text-[12px]">
                            <span className={`tabular-nums ${focusOn ? 'font-medium text-blue-600' : 'text-slate-500'}`}>
                                {focusStateText(batches)}
                            </span>
                            {focusOn && canEdit && (
                                <button
                                    type="button"
                                    onClick={() => saveFocus([])}
                                    disabled={focusBusy}
                                    className="rounded-lg px-2 py-1 font-medium text-slate-500 transition hover:bg-slate-100 hover:text-slate-700 active:scale-[0.98] disabled:opacity-50"
                                >
                                    Снять отметки
                                </button>
                            )}
                        </div>
                    )}
                </div>
                {waitingText && (
                    <div className="rounded-xl bg-amber-50 px-3 py-2 text-[12.5px] text-amber-800">{waitingText}</div>
                )}
                <div className={`${iosCard} divide-y divide-slate-100 overflow-hidden`}>
                    {!batches.length ? (
                        <div className="px-4 py-5 text-center text-[13px] text-slate-500">В этот месяц файлов ещё не загружали</div>
                    ) : batches.map((b) => {
                        const row = batchRowState(b, { focusShown, focusOn, canEdit });
                        return (
                            <BatchRow
                                key={b.id}
                                batch={b}
                                isTez={isTez}
                                goalText={isActivation ? (isProviderCheck(summary) ? 'перешли' : 'добрали') : ''}
                                mark={row.mark}
                                paused={row.paused}
                                always={row.always}
                                busy={focusBusy}
                                onToggle={row.toggle ? (id) => saveFocus(toggledFocus(batches, id)) : null}
                            />
                        );
                    })}
                </div>
            </section>
        </div>
    );
};

/**
 * Компактная карточка отдела для окна «Настройки SIP»: настройки и база одним
 * блоком. В разделе «Обзвон из телефона» те же панели разнесены по вкладкам.
 */
export const DialListDepartmentCard = ({ apiBaseUrl, authHeaders, departmentId, canEdit = true, showToast }) => {
    const dept = useDialListDepartment({ apiBaseUrl, authHeaders, departmentId });
    const [tab, setTab] = useState('settings');
    if (dept.forbidden) return null;
    return (
        <section className="space-y-2">
            <div className="flex items-center justify-between gap-3 px-1">
                <div className={iosGroupLabel}>Обзвон из телефона</div>
                {dept.settings && (
                    <IosBadge tone={dept.settings.enabled ? 'green' : 'slate'}>
                        {dept.settings.enabled ? 'Включён' : 'Выключен'}
                    </IosBadge>
                )}
            </div>
            <IosSegmented
                value={tab}
                onChange={setTab}
                stretch
                options={[
                    { value: 'settings', label: 'Настройки' },
                    { value: 'leads', label: 'База водителей', count: dept.summary?.pool_available },
                ]}
                ariaLabel="Обзвон из телефона"
            />
            {dept.error ? (
                <div className={`${iosCard} p-4 text-[13px] text-rose-600`}>{dept.error}</div>
            ) : tab === 'settings' ? (
                <DialListSettingsPanel
                    apiBaseUrl={apiBaseUrl}
                    authHeaders={authHeaders}
                    departmentId={departmentId}
                    settings={dept.settings}
                    onSaved={dept.reload}
                    canEdit={canEdit}
                    showToast={showToast}
                />
            ) : (
                <DialListLeadsPanel
                    apiBaseUrl={apiBaseUrl}
                    authHeaders={authHeaders}
                    departmentId={departmentId}
                    summary={dept.summary}
                    onChanged={dept.reload}
                    onSummary={dept.applySummary}
                    canEdit={canEdit}
                    showToast={showToast}
                />
            )}
        </section>
    );
};

/**
 * Сотрудники отдела с персональным включением обзвора: как у отдела / включён /
 * выключен. Сохраняется сразу. Живёт во вкладке «Настройки» раздела — в
 * «Настройках SIP» этих переключателей нет (решение владельца 23.09.2026).
 */
/* Автообзвон Тез (profile='tez'): вместо «как у отдела / вкл / выкл» — переключатель
   вкл/выкл. Режим отдела у Тез всегда выключен, и «как у отдела» значило бы просто
   «выключен»; включённые лично и есть «операторы под распределение» (контракт §0.2).
   Выключение снимает личную настройку (null), а не пишет false: перейди человек
   потом в отдел, где режим включён целиком, он получит его «как у отдела». Рядом с
   линией — ставка (users.rate), если сервер её отдаёт. */
export const DialListOperatorsPanel = ({ apiBaseUrl, authHeaders, departmentId, departmentEnabled, canEdit = true, showToast, profile = PROFILE_REMOTE_CC }) => {
    // Движок автообзвона — Тез и «Активация водителей»: операторов включают лично.
    const isTez = isAutodialProfile(profile);
    const [users, setUsers] = useState(null);
    const [error, setError] = useState('');
    const [busyId, setBusyId] = useState(null);

    const toast = useCallback((msg, kind = 'success') => {
        if (typeof showToast === 'function') showToast(msg, kind);
    }, [showToast]);

    const load = useCallback(async () => {
        try {
            const resp = await fetch(`${apiBaseUrl}/api/dial_list/departments/${departmentId}/users`, { credentials: 'include', headers: authHeaders() });
            if (!resp.ok) throw new Error(await readError(resp));
            const data = await resp.json();
            setUsers(Array.isArray(data.users) ? data.users : []);
            setError('');
        } catch (e) {
            setError(e.message || 'Не удалось загрузить сотрудников');
        }
    }, [apiBaseUrl, authHeaders, departmentId]);

    useEffect(() => { load(); }, [load]);

    const change = async (user, mode) => {
        if (!canEdit || busyId) return;
        setBusyId(user.id);
        try {
            const resp = await fetch(`${apiBaseUrl}/api/dial_list/operators/${user.id}/settings`, {
                method: 'PUT',
                credentials: 'include',
                headers: authHeaders({ 'Content-Type': 'application/json' }),
                body: JSON.stringify({ enabled: modeTo(mode) }),
            });
            if (!resp.ok) throw new Error(await readError(resp));
            const data = await resp.json();
            setUsers((list) => (list || []).map((u) => (u.id === user.id ? { ...u, dial_list_enabled: data.enabled } : u)));
            toast(data.effective
                ? `${user.name}: обзвон включён, вкладка появится после перезапуска телефона`
                : `${user.name}: обзвон выключен`, 'success');
        } catch (e) {
            toast(e.message || 'Не удалось сохранить', 'error');
        } finally {
            setBusyId(null);
        }
    };

    const effectiveOf = (u) => (u.dial_list_enabled == null ? departmentEnabled : u.dial_list_enabled);
    const enabledCount = (users || []).filter(effectiveOf).length;

    return (
        <section className="space-y-1.5">
            <div className="flex items-center justify-between gap-3 px-1">
                {isTez ? (
                    <div className="flex items-center gap-1.5">
                        <span className={iosGroupLabel}>Сотрудники</span>
                        <IosHint text="Включённые здесь операторы и есть те, кому сервер раздаёт пачки водителей — по очереди, как в удалённом КЦ. У включённого телефон переходит в режим обзвона после перезапуска: в статусе «Активный» звонит сам, в «Исходе» оператор звонит сам из своих списков." />
                    </div>
                ) : (
                    <div className={iosGroupLabel}>Сотрудники</div>
                )}
                <span className="text-[11.5px] text-slate-500">
                    {isTez
                        ? (users ? `В режиме: ${enabledCount} из ${users.length}` : '')
                        : `«Как у отдела» сейчас значит ${departmentEnabled ? 'включён' : 'выключен'}`}
                </span>
            </div>
            <div className={`${iosCard} divide-y divide-slate-100 overflow-hidden`}>
                {error ? (
                    <div className="px-4 py-4 text-[13px] text-rose-600">{error}</div>
                ) : users === null ? (
                    <div className="px-4 py-4 text-[13px] text-slate-500"><FaIcon className="fas fa-spinner fa-spin" /> Загрузка…</div>
                ) : users.length === 0 ? (
                    <div className="px-4 py-5 text-center text-[13px] text-slate-500">В отделе пока нет сотрудников</div>
                ) : users.map((u) => {
                    const effective = effectiveOf(u);
                    const rate = isTez ? rateLabel(u.rate) : '';
                    return (
                        <div key={u.id} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
                            <div className="min-w-0">
                                <div className="flex items-center gap-2">
                                    <span className="truncate text-[13.5px] font-medium text-slate-800">{u.name || `#${u.id}`}</span>
                                    {u.login && <span className="text-[11.5px] text-slate-400">@{u.login}</span>}
                                    {/* Сотрудник другого отдела, посаженный на линию: чей он. */}
                                    {u.guest && u.department_name && (
                                        <span className="truncate text-[11.5px] text-slate-400">· {u.department_name}</span>
                                    )}
                                    <IosBadge tone={effective ? 'green' : 'slate'}>{effective ? 'обзвон' : 'обычный телефон'}</IosBadge>
                                </div>
                                <div className="text-[11.5px] text-slate-500">
                                    {u.sip_number ? `линия ${u.sip_number}` : 'линия не назначена — см. вкладку «Линии»'}
                                    {rate ? ` · ${rate}` : ''}
                                </div>
                            </div>
                            {isTez ? (
                                <IosToggle
                                    checked={!!effective}
                                    disabled={!canEdit || busyId === u.id}
                                    // Выключить: личную настройку снять (null), а если отдел вдруг
                                    // включён целиком — записать «выключен» явно.
                                    onChange={(on) => change(u, on ? 'on' : (departmentEnabled ? 'off' : 'inherit'))}
                                />
                            ) : (
                                <div className={canEdit && busyId !== u.id ? '' : 'pointer-events-none opacity-60'}>
                                    <IosSegmented
                                        value={modeFrom(u.dial_list_enabled)}
                                        options={OPERATOR_MODES}
                                        onChange={(mode) => change(u, mode)}
                                        ariaLabel={`Обзвон: ${u.name}`}
                                    />
                                </div>
                            )}
                        </div>
                    );
                })}
            </div>
        </section>
    );
};

/** Переключатель у одного сотрудника: как у отдела / включён / выключен. Сохраняется сразу. */
export const DialListOperatorToggle = ({ apiBaseUrl, authHeaders, operatorId, canEdit = true, showToast }) => {
    const [state, setState] = useState(null);
    const [saving, setSaving] = useState(false);

    const toast = useCallback((msg, kind = 'success') => {
        if (typeof showToast === 'function') showToast(msg, kind);
    }, [showToast]);

    useEffect(() => {
        let cancelled = false;
        (async () => {
            try {
                const resp = await fetch(`${apiBaseUrl}/api/dial_list/operators/${operatorId}/settings`, { credentials: 'include', headers: authHeaders() });
                if (!resp.ok) throw new Error(await readError(resp));
                const data = await resp.json();
                if (!cancelled) setState(data);
            } catch (e) {
                if (!cancelled) setState({ error: e.message });
            }
        })();
        return () => { cancelled = true; };
    }, [apiBaseUrl, authHeaders, operatorId]);

    const change = async (mode) => {
        if (!canEdit || saving) return;
        setSaving(true);
        try {
            const resp = await fetch(`${apiBaseUrl}/api/dial_list/operators/${operatorId}/settings`, {
                method: 'PUT',
                credentials: 'include',
                headers: authHeaders({ 'Content-Type': 'application/json' }),
                body: JSON.stringify({ enabled: modeTo(mode) }),
            });
            if (!resp.ok) throw new Error(await readError(resp));
            const data = await resp.json();
            setState(data);
            toast(data.effective
                ? 'Обзвон включён: вкладка появится после перезапуска телефона'
                : 'Обзвон выключен для сотрудника', 'success');
        } catch (e) {
            toast(e.message || 'Не удалось сохранить', 'error');
        } finally {
            setSaving(false);
        }
    };

    // Раздел не про этот отдел (403) — переключатель не показываем вовсе.
    if (state?.error) return null;

    return (
        <section className="space-y-1.5">
            <div className={iosGroupLabel}>Обзвон из телефона</div>
            <div className={`${iosCard} space-y-2 p-4`}>
                {!state ? (
                    <div className="text-[13px] text-slate-500"><FaIcon className="fas fa-spinner fa-spin" /> Загрузка…</div>
                ) : (
                    <>
                        <div className={canEdit && !saving ? '' : 'pointer-events-none opacity-60'}>
                            <IosSegmented
                                value={modeFrom(state.enabled)}
                                options={OPERATOR_MODES}
                                onChange={change}
                                stretch
                                ariaLabel="Обзвон из телефона"
                            />
                        </div>
                        <div className="text-[12px] text-slate-500">
                            Сейчас: {state.effective ? 'включён' : 'выключен'}
                            {state.enabled == null ? ` (по отделу: ${state.department_enabled ? 'включён' : 'выключен'})` : ''}.
                            Меняет набор вкладок телефона — применяется после его перезапуска.
                        </div>
                    </>
                )}
            </div>
        </section>
    );
};
