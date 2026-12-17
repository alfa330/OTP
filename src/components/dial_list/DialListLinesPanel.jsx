import React, { useCallback, useEffect, useMemo, useState } from 'react';
import FaIcon from '../common/FaIcon';
import {
    iosCard, iosGroupLabel, iosBtnPrimary, iosBtnSecondary, iosBtnGhost, iosInput, IosBadge, IosHint, IosSegmented,
} from '../ui/ios';
import CustomSelect from '../ui/CustomSelect';
import { assignedToast, buildLinePickerOptions, canAssignLine, canReleaseHolder, defaultPickedUser, isRobotLine, releasedToast } from './linePicker';
import {
    MODE_HOST, MODE_INBOUND, allModeOptions, lineModeOptions, lineModeRequestText, lineModeValue, lineOptions, modeCounts,
    modeCountsText, modeRequest, modeResultToast,
} from './lineModes';
import { ALL_DEPARTMENTS, departmentOptions, filterActive, filterLines, shownOperatorIds } from './linesFilter';

/*
 * Линии Binotel отдела: какие внутренние номера есть у компании, кто из них
 * онлайн, кто из сотрудников iCORE на какой линии сидит, и кнопка «Назначить».
 *
 * Назначение — одна кнопка: сервер сам связывает линию с сотрудником, дальше тот
 * входит в iCORE Phone логином iCORE и регистрируется на этой линии.
 *
 * Сидеть на линии может сотрудник любого отдела: глава и СВ СЗоВ и суперадмины выбирают
 * его по ФИО из всей компании (право и список считает сервер — can_seat_anyone,
 * candidates), остальные руководители раздела — только из сотрудников отдела линии.
 * Что кому предлагать — в linePicker.js.
 *
 * Режим линий (владелец 26.11.2026: «линии общие, а что отображается в iCORE Phone, зависит от включённого
 * режима»): когда к линиям удалённого КЦ подключена «Активация водителей», у каждой занятой линии — переключатель
 * «Удалённый КЦ / Активация», а над списком — «всем сразу». Сотрудник и линия при этом не меняются. В разделе
 * «Активация водителей» (hosted) — те же линии, но только с режимом: сажают и снимают в «Удаленном КЦ».
 * Логика подписей — lineModes.js.
 *
 * Поиск и фильтр по отделам (владелец 05.12.2026): поиск — по номеру линии, ФИО, логину, Binotel и отделу; фильтр —
 * отдел сотрудника на линии или «Свободные линии». Пока они включены, «Всем» в режиме линий становится «Показанным»
 * и переключает только операторов показанных линий. Правила — linesFilter.js.
 */

const readError = async (resp) => {
    const data = await resp.json().catch(() => ({}));
    return data?.error || `HTTP ${resp.status}`;
};

const fmtAgo = (unix) => {
    if (!unix) return '';
    const sec = Math.max(0, Math.floor(Date.now() / 1000) - Number(unix));
    if (sec < 90) return 'только что';
    if (sec < 3600) return `${Math.floor(sec / 60)} мин назад`;
    if (sec < 86400) return `${Math.floor(sec / 3600)} ч назад`;
    return `${Math.floor(sec / 86400)} дн назад`;
};

const DialListLinesPanel = ({ apiBaseUrl, authHeaders, departmentId, departmentName = '', canEdit = true, showToast }) => {
    const [data, setData] = useState(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState('');
    const [picking, setPicking] = useState(null);   // номер линии, для которой открыт выбор
    const [pickedUser, setPickedUser] = useState('');
    const [busyLine, setBusyLine] = useState(null);
    // Режим линий: какая строка переключается (номер линии) или 'all' — все сразу.
    const [modeBusy, setModeBusy] = useState(null);
    // Поиск и отдел (05.12.2026): живут до смены отдела раздела.
    const [query, setQuery] = useState('');
    const [department, setDepartment] = useState(ALL_DEPARTMENTS);
    useEffect(() => { setQuery(''); setDepartment(ALL_DEPARTMENTS); }, [departmentId]);

    const toast = useCallback((msg, kind = 'success') => {
        if (typeof showToast === 'function') showToast(msg, kind);
    }, [showToast]);

    const load = useCallback(async () => {
        setLoading(true);
        setError('');
        try {
            const resp = await fetch(`${apiBaseUrl}/api/dial_list/departments/${departmentId}/lines`, { credentials: 'include', headers: authHeaders() });
            if (!resp.ok) throw new Error(await readError(resp));
            setData(await resp.json());
        } catch (e) {
            setError(e.message || 'Не удалось загрузить линии');
        } finally {
            setLoading(false);
        }
    }, [apiBaseUrl, authHeaders, departmentId]);

    useEffect(() => { load(); }, [load]);

    const post = async (path, body) => {
        const resp = await fetch(`${apiBaseUrl}/api/dial_list/departments/${departmentId}/lines/${path}`, {
            method: 'POST',
            credentials: 'include',
            headers: authHeaders({ 'Content-Type': 'application/json' }),
            body: JSON.stringify(body),
        });
        if (!resp.ok) throw new Error(await readError(resp));
        return resp.json();
    };

    const assign = async (line) => {
        if (!pickedUser) return;
        setBusyLine(line.internal_number);
        try {
            const name = pickerOptions.find((o) => o.value === String(pickedUser))?.name || '';
            const result = await post('assign', { user_id: Number(pickedUser), internal_number: line.internal_number });
            // guest — сервер посадил сотрудника другого отдела (см. assignedToast).
            toast(assignedToast(line.internal_number, name, result?.guest === true, result?.phone), 'success');
            setPicking(null);
            setPickedUser('');
            await load();
        } catch (e) {
            toast(e.message || 'Не удалось назначить линию', 'error');
        } finally {
            setBusyLine(null);
        }
    };

    const switchMode = async (body, busyKey) => {
        setModeBusy(busyKey);
        try {
            const result = await post('mode', body);
            const { text, kind } = modeResultToast(result, data?.line_modes);
            toast(text, kind);
            await load();
        } catch (e) {
            toast(e.message || 'Не удалось переключить режим', 'error');
        } finally {
            setModeBusy(null);
        }
    };

    const switchAll = (value) => {
        const modes = data?.line_modes;
        const option = lineModeOptions(modes).find((o) => o.value === value);
        const name = option?.label || modes?.host?.name || 'Удаленный КЦ';
        // Включены поиск или отдел — только показанные: их операторов сервер переключит поимённо, в том числе из
        // других обзвонов (их видно в строках).
        if (narrowed) {
            if (!shownIds.length) return;
            if (!window.confirm(`Перевести показанные линии (${shownIds.length}) в режим «${name}»? Переключатся операторы этих линий, в том числе из других обзвонов. Кто сейчас в разговоре или не поставил итог, переключится сам, как только освободится.`)) return;
            switchMode({ ...modeRequest(value), user_ids: shownIds }, 'all');
            return;
        }
        // Во вкладке обзвона «все в обзвон» забирает только тех, кто на своей линии, а «на свои линии» — только его
        // операторов (обзвоны, 05.12.2026): чужой обзвон отсюда не трогаем.
        const scope = modes?.hosted
            ? (value === MODE_HOST ? 'Операторы этого обзвона вернутся на свои линии.' : 'Переключатся те, кто сейчас на своей линии; операторы других обзвонов останутся там.')
            : value === MODE_INBOUND ? 'Переключатся все, у кого есть номер на АТС своего отдела.' : 'Переключатся все занятые линии.';
        if (!window.confirm(`Перевести линии в режим «${name}»? ${scope} Кто сейчас в разговоре или не поставил итог, переключится сам, как только освободится.`)) return;
        switchMode({ ...modeRequest(value), all: true }, 'all');
    };

    const release = async (line) => {
        if (!line.icore_user) return;
        setBusyLine(line.internal_number);
        try {
            const result = await post('release', { user_id: line.icore_user.id });
            toast(releasedToast(line.internal_number, result?.phone), 'success');
            await load();
        } catch (e) {
            toast(e.message || 'Не удалось снять линию', 'error');
        } finally {
            setBusyLine(null);
        }
    };

    const users = data?.users || [];
    // Сажать на линию сотрудника другого отдела — глава и СВ СЗоВ и суперадмины; признак
    // и список таких сотрудников (candidates) приходят с сервера.
    const canSeatAnyone = data?.can_seat_anyone === true;
    // Посадить человека на линию робота — только суперадмин (признак с сервера, см. canAssignLine).
    const canSeatRobot = data?.can_seat_robot === true;
    const pickerOptions = useMemo(() => buildLinePickerOptions({
        users: data?.users, candidates: data?.candidates, canSeatAnyone, departmentName,
    }), [data, canSeatAnyone, departmentName]);
    const lines = data?.lines || [];
    const online = lines.filter((l) => l.online).length;
    const lineModes = data?.line_modes || null;
    // Вкладка «Активации» без своих линий: сажать и снимать здесь нельзя — только режим.
    const hosted = Boolean(lineModes?.hosted);
    const seatEdit = canEdit && !hosted;
    const counts = modeCounts(lines, lineModes);
    // Поиск и фильтр по отделам: отдел, которого после обновления не стало, — снова «Все отделы». ownDepartment —
    // отдел-хозяин линий: свой сотрудник у сервера до 05.12.2026 приходит без отдела.
    const ownDepartment = hosted ? (lineModes?.host?.name || '') : departmentName;
    const deptOptions = useMemo(() => departmentOptions(lines, ownDepartment), [lines, ownDepartment]);
    const deptValue = deptOptions.some((o) => o.value === department) ? department : ALL_DEPARTMENTS;
    const filters = { query, department: deptValue, ownDepartment };
    const narrowed = filterActive(filters);
    const shown = narrowed ? filterLines(lines, filters) : lines;
    const shownIds = shownOperatorIds(shown);
    const bulkCount = narrowed ? shownIds.length : counts.taken;

    return (
        <div className="space-y-4">
            {data && !data.sip_server && (
                <div className="flex items-start gap-3 rounded-2xl bg-amber-50 px-4 py-3 text-[13px] text-amber-800 ring-1 ring-amber-100">
                    <FaIcon className="fas fa-triangle-exclamation mt-0.5" />
                    <div>
                        <div className="font-semibold">У отдела не задан SIP-сервер Binotel</div>
                        <div className="text-[12.5px]">
                            Откройте «Настройки SIP» → отдел и впишите сервер (например <span className="font-mono">sip52.binotel.com</span>),
                            иначе телефон не сможет зарегистрироваться на линии.
                        </div>
                    </div>
                </div>
            )}

            {lineModes && (
                <section className="space-y-1.5">
                    <div className="flex items-center gap-1.5 px-1">
                        <span className={iosGroupLabel}>Режим линий</span>
                        <IosHint text={`Линии общие: сотрудник и линия остаются прежними, меняется только то, что он видит в iCORE Phone. «${lineModes.host?.name || 'Удаленный КЦ'}» — обзвон удалённого КЦ, остальные — обзвоны раздела «Обзвон СЗоК» со своей базой и проверкой. Телефон переключится сам со следующим обновлением списка; автообзвон в «Активном» — в течение 10 минут или после перезапуска. ${lineModes.inbound ? `«${lineModes.inbound.name || 'Вход'}» — принимать входящие на линии своего отдела: линия обзвона остаётся за человеком, а телефон переходит на АТС отдела. ` : ''}Кто сейчас в разговоре или не поставил итог прошлого разговора, переключится сам, как только освободится: у его линии видно, куда. Выданные в прежнем режиме водители, которым ещё не звонили, возвращаются в общий список.`} />
                    </div>
                    <div className={`${iosCard} flex flex-wrap items-center justify-between gap-3 px-4 py-3`}>
                        <div className="text-[13px] text-slate-600">
                            <span className="tabular-nums">{modeCountsText(counts, lineModes)}</span>
                            {hosted && (
                                <div className="text-[12px] text-slate-500">
                                    Это линии отдела «{lineModes.host?.name || 'Удаленный КЦ'}»: сажают на них и снимают в его разделе.
                                </div>
                            )}
                        </div>
                        {canEdit && bulkCount > 0 && (
                            <div className="flex flex-wrap items-center gap-2">
                                <span className="text-[12.5px] text-slate-500">{narrowed ? `Показанным (${bulkCount}):` : 'Всем:'}</span>
                                {allModeOptions(lineModes).map((o) => (
                                    <button
                                        key={o.value}
                                        type="button"
                                        onClick={() => switchAll(o.value)}
                                        disabled={modeBusy !== null}
                                        className={iosBtnSecondary}
                                    >
                                        {modeBusy === 'all' ? <FaIcon className="fas fa-spinner fa-spin" /> : null}
                                        {o.label}
                                    </button>
                                ))}
                            </div>
                        )}
                    </div>
                </section>
            )}

            <section className="space-y-1.5">
                <div className="flex items-center justify-between gap-3 px-1">
                    <div className={iosGroupLabel}>Линии компании Binotel</div>
                    <div className="flex items-center gap-2 text-[12px] text-slate-500">
                        {data?.sip_server && <span className="font-mono">{data.sip_server}</span>}
                        {lines.length > 0 && <IosBadge tone="slate">онлайн {online} из {lines.length}</IosBadge>}
                        <button type="button" onClick={load} disabled={loading} className={`${iosBtnGhost} py-1`} title="Обновить">
                            <FaIcon className={loading ? 'fas fa-spinner fa-spin' : 'fas fa-rotate'} />
                        </button>
                    </div>
                </div>
                {lines.length > 0 && (
                    <div className="flex flex-wrap items-center gap-2 px-1">
                        <div className="relative">
                            <FaIcon className="fas fa-search pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" style={{ width: 13, height: 13 }} />
                            <input
                                type="text"
                                value={query}
                                onChange={(e) => setQuery(e.target.value)}
                                placeholder="ФИО, логин, номер линии…"
                                aria-label="Поиск по линиям"
                                className={`${iosInput} w-64 max-w-full py-2 pl-9 text-[13.5px]`}
                            />
                        </div>
                        {deptOptions.length > 2 && (
                            <CustomSelect
                                className="w-64 max-w-full"
                                variant="ios"
                                value={deptValue}
                                onChange={(v) => setDepartment(String(v))}
                                options={deptOptions}
                                ariaLabel="Отдел"
                                searchable={deptOptions.length > 8}
                                searchPlaceholder="Поиск отдела"
                            />
                        )}
                        {narrowed && (
                            <>
                                <span className="text-[12px] text-slate-500 tabular-nums">показано {shown.length} из {lines.length}</span>
                                <button
                                    type="button"
                                    onClick={() => { setQuery(''); setDepartment(ALL_DEPARTMENTS); }}
                                    className={`${iosBtnGhost} py-1 text-[12.5px]`}
                                >
                                    Сбросить
                                </button>
                            </>
                        )}
                    </div>
                )}
                <div className={`${iosCard} divide-y divide-slate-100 overflow-hidden`}>
                    {error ? (
                        <div className="px-4 py-5 text-[13px] text-rose-600">{error}</div>
                    ) : loading && !data ? (
                        <div className="px-4 py-6 text-center text-[13px] text-slate-500"><FaIcon className="fas fa-spinner fa-spin" /> Загрузка…</div>
                    ) : lines.length === 0 ? (
                        <div className="px-4 py-6 text-center text-[13px] text-slate-500">Binotel не вернул ни одной линии</div>
                    ) : shown.length === 0 ? (
                        <div className="px-4 py-6 text-center text-[13px] text-slate-500">Ничего не нашлось — измените поиск или отдел</div>
                    ) : shown.map((line) => {
                        const isPicking = picking === line.internal_number;
                        const busy = busyLine === line.internal_number;
                        // С линии звонит автоинформатор: строка серая, «Назначить» нет (см. isRobotLine).
                        const robot = isRobotLine(line);
                        const modeOptions = lineOptions(line, lineModes);
                        return (
                            <div key={line.internal_number} className={`px-4 py-3 ${robot ? 'bg-slate-50' : ''}`}>
                                <div className="flex items-center gap-3">
                                    <div className={`grid h-9 w-14 shrink-0 place-items-center rounded-xl font-mono text-[14px] font-semibold ${
                                        robot ? 'bg-slate-200/70 text-slate-400'
                                            : line.online ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-600'
                                    }`}>
                                        {line.internal_number}
                                    </div>
                                    <div className="min-w-0 flex-1">
                                        <div className="flex flex-wrap items-center gap-1.5">
                                            {robot ? (
                                                /* Робот на линии не регистрируется: «офлайн» и имя из Binotel здесь ничего не значат. */
                                                <IosBadge tone="slate"><FaIcon className="fas fa-robot" />автоинформатор</IosBadge>
                                            ) : (
                                                <>
                                                    <IosBadge tone={line.online ? 'green' : 'slate'}>{line.online ? 'онлайн' : 'офлайн'}</IosBadge>
                                                    {line.tls && <IosBadge tone="blue">TLS</IosBadge>}
                                                    {line.binotel_employee?.name && (
                                                        <span className="text-[12px] text-slate-500">в Binotel: {line.binotel_employee.name}</span>
                                                    )}
                                                    {!line.online && line.was_online_at && (
                                                        <span className="text-[11.5px] text-slate-400">был онлайн {fmtAgo(line.was_online_at)}</span>
                                                    )}
                                                </>
                                            )}
                                        </div>
                                        <div className="mt-0.5 text-[13.5px]">
                                            {robot && !line.icore_user ? (
                                                <span className="text-slate-400">{canSeatRobot ? 'звонит робот' : 'звонит робот — назначить нельзя'}</span>
                                            ) : line.icore_user ? (
                                                <span className="font-medium text-slate-800">
                                                    {line.icore_user.name}
                                                    {line.icore_user.login && <span className="ml-1 text-[12px] font-normal text-slate-400">@{line.icore_user.login}</span>}
                                                    {/* Сотрудник другого отдела: чей он, видно сразу. */}
                                                    {line.icore_user.guest && line.icore_user.department_name && (
                                                        <span className="ml-1 text-[12px] font-normal text-slate-400">· {line.icore_user.department_name}</span>
                                                    )}
                                                </span>
                                            ) : (
                                                <span className="text-slate-400">никому в iCORE не назначена</span>
                                            )}
                                        </div>
                                        {/* Занят разговором или итогом — сервер переключит сам, когда освободится (09.12.2026). */}
                                        {lineModes && line.icore_user && lineModeRequestText(line, lineModes) && (
                                            <div className="mt-0.5 flex items-center gap-1 text-[12px] text-amber-700">
                                                <FaIcon className="fas fa-hourglass-half" />
                                                {lineModeRequestText(line, lineModes)}
                                            </div>
                                        )}
                                    </div>
                                    {lineModes && line.icore_user && (modeOptions.length <= 3 ? (
                                        <IosSegmented
                                            value={lineModeValue(line, lineModes)}
                                            onChange={(value) => {
                                                if (!canEdit || modeBusy !== null || value === lineModeValue(line, lineModes)) return;
                                                switchMode({ ...modeRequest(value), user_ids: [line.icore_user.id] }, line.internal_number);
                                            }}
                                            options={modeOptions}
                                            size="xs"
                                            ariaLabel={`Режим линии ${line.internal_number}`}
                                        />
                                    ) : (
                                        /* Обзвонов много — списком: сегменты не помещаются в строку линии. */
                                        <CustomSelect
                                            className="w-48"
                                            variant="ios"
                                            value={lineModeValue(line, lineModes)}
                                            disabled={!canEdit || modeBusy !== null}
                                            onChange={(value) => {
                                                if (value === lineModeValue(line, lineModes)) return;
                                                switchMode({ ...modeRequest(value), user_ids: [line.icore_user.id] }, line.internal_number);
                                            }}
                                            options={modeOptions}
                                            ariaLabel={`Режим линии ${line.internal_number}`}
                                        />
                                    ))}
                                    {seatEdit && !isPicking && (
                                        line.icore_user ? (
                                            /* Сотрудника другого отдела снимает тот же, кто вправе его сажать. */
                                            canReleaseHolder(line.icore_user, canSeatAnyone) && (
                                                <button type="button" onClick={() => release(line)} disabled={busy} className={iosBtnGhost}>
                                                    <FaIcon className={busy ? 'fas fa-spinner fa-spin' : 'fas fa-link-slash'} />
                                                    Снять
                                                </button>
                                            )
                                        ) : canAssignLine(line, canSeatRobot) && (
                                            <button
                                                type="button"
                                                onClick={() => { setPicking(line.internal_number); setPickedUser(defaultPickedUser(users)); }}
                                                disabled={busy}
                                                className={iosBtnSecondary}
                                            >
                                                <FaIcon className="fas fa-user-plus" />
                                                Назначить
                                            </button>
                                        )
                                    )}
                                </div>
                                {isPicking && (
                                    <div className="mt-3 flex flex-wrap items-center gap-2 rounded-xl bg-slate-50 px-3 py-2.5">
                                        <span className="flex items-center gap-1 text-[12.5px] text-slate-600">
                                            Кому:
                                            {canSeatAnyone && (
                                                <IosHint text={`Можно выбрать сотрудника любого отдела. Он остаётся в своём отделе: пока сидит на линии, его iCORE Phone работает на ней и показывает вкладку «Обзвон», а после «Снять» возвращается к настройкам своего отдела. Показатели считаются как у сотрудников удалённого КЦ.${isRobotLine(line) ? ' С этой линии звонит автоинформатор: пока на ней сидит человек, робот с неё не звонит, а после «Снять» линия снова его.' : ''}`} />
                                            )}
                                        </span>
                                        <CustomSelect
                                            className="w-80 max-w-full"
                                            variant="ios"
                                            value={pickedUser}
                                            onChange={(v) => setPickedUser(String(v))}
                                            ariaLabel="Сотрудник"
                                            placeholder={pickerOptions.length === 0 ? 'В отделе нет сотрудников' : 'Выберите сотрудника'}
                                            disabled={pickerOptions.length === 0}
                                            searchable={pickerOptions.length > 8}
                                            searchPlaceholder="Поиск по ФИО"
                                            options={pickerOptions}
                                        />
                                        <button type="button" onClick={() => assign(line)} disabled={busy || !pickedUser} className={iosBtnPrimary}>
                                            <FaIcon className={busy ? 'fas fa-spinner fa-spin' : 'fas fa-check'} />
                                            Назначить
                                        </button>
                                        <button type="button" onClick={() => { setPicking(null); setPickedUser(''); }} className={iosBtnGhost}>Отмена</button>
                                    </div>
                                )}
                            </div>
                        );
                    })}
                </div>
                {!hosted && (
                    <p className="px-1 text-[11.5px] leading-relaxed text-slate-500">
                        Сотрудник входит в iCORE Phone своим логином iCORE и оказывается на назначенной линии.
                        Один сотрудник — одна линия.
                    </p>
                )}
            </section>
        </div>
    );
};

export default DialListLinesPanel;
