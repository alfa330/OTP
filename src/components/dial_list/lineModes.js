/*
 * Режим линий (владелец 26.11.2026): «в удалённом КЦ уже есть линии — надо добавить возможность просто
 * переключать для них режимы… не меняя сотрудника: линии общие, а что отображается в iCORE Phone, зависит от
 * включённого режима». С 05.12.2026 обзвонов на линиях может быть несколько («Активация», «Провайдер» и новые —
 * владелец: «легко туда подключать операторов»): режим линии — своя линия или один из обзвонов. Чистая логика
 * вкладки «Линии», без React; на неё — tests/dial_list_line_modes.test.mjs.
 *
 * Сервер (GET …/lines) присылает line_modes: {host: {id, name}, container: {id, name}, hosted, modes, units:
 * [{id, name}], unit_modes: {user_id: unit_id}} и у каждой занятой линии mode ('activation' | 'host' | 'other') и
 * mode_unit (id обзвона или null). Переключение — POST …/lines/mode {mode: 'host'} или {mode: 'activation',
 * unit_id}, плюс user_ids | all: true. Сервер до обзвонов (без units) — один обзвон «Активация», как было.
 *
 * Режим «Вход» (владелец 18.12.2026: «переключение режимов, чтобы они на линии могли принимать вход»): линия обзвона
 * остаётся за человеком, а телефон принимает звонки на АТС его отдела (СЗоВ — FreePBX). line_modes.inbound — {name, users,
 * ready: {user_id: номер}}; включить можно тому, у кого номер есть (line.inbound_ready). Запрос — {mode: 'inbound'}.
 */

export const MODE_HOST = 'host';
export const MODE_ACTIVATION = 'activation';
export const MODE_INBOUND = 'inbound';
const UNIT_PREFIX = 'unit:';

/** Обзвоны этих линий: [{id, name}]; сервер до обзвонов — один, обзвон вкладки (container). */
export const lineUnits = (lineModes) => {
    const units = Array.isArray(lineModes?.units) ? lineModes.units.filter((u) => u && u.id != null) : null;
    if (units && units.length) return units.map((u) => ({ id: Number(u.id), name: u.name || `Обзвон ${u.id}` }));
    if (lineModes?.container?.id != null) {
        return [{ id: Number(lineModes.container.id), name: lineModes.container.name || 'Активация' }];
    }
    return [];
};

const hostLabel = (lineModes) => lineModes?.host?.name || 'Удаленный КЦ';

const inboundLabel = (lineModes) => lineModes?.inbound?.name || 'Вход';

/** Варианты переключателя: своя линия (имя отдела линий), каждый обзвон и «Вход» — если его есть кому включить. */
export const lineModeOptions = (lineModes) => [
    { value: MODE_HOST, label: hostLabel(lineModes) },
    ...lineUnits(lineModes).map((u) => ({ value: `${UNIT_PREFIX}${u.id}`, label: u.name })),
    ...(Object.keys(lineModes?.inbound?.ready || {}).length
        ? [{ value: MODE_INBOUND, label: inboundLabel(lineModes) }] : []),
];

/** Те же варианты у одной линии: «Вход» — только тому, у кого есть номер на АТС своего отдела. */
export const lineOptions = (line, lineModes) => lineModeOptions(lineModes)
    .filter((o) => o.value !== MODE_INBOUND || line?.inbound_ready === true || line?.mode === MODE_INBOUND);

/** Значение переключателя для линии: в каком обзвоне её оператор (mode_unit), иначе своя линия. Старый сервер
 *  присылает только mode 'activation' — это обзвон вкладки. */
export const lineModeValue = (line, lineModes) => {
    if (line?.mode === MODE_INBOUND) return MODE_INBOUND;
    if (line?.mode_unit != null) return `${UNIT_PREFIX}${Number(line.mode_unit)}`;
    if (line?.mode === MODE_ACTIVATION) {
        const unit = lineModes?.container?.id ?? lineUnits(lineModes)[0]?.id;
        return unit != null ? `${UNIT_PREFIX}${Number(unit)}` : MODE_HOST;
    }
    return MODE_HOST;
};

/** Тело запроса переключения для варианта: {mode: 'host' | 'inbound'} или {mode: 'activation', unit_id}. */
export const modeRequest = (value) => {
    const text = String(value || '');
    if (text === MODE_INBOUND) return { mode: MODE_INBOUND };
    if (text.startsWith(UNIT_PREFIX)) return { mode: MODE_ACTIVATION, unit_id: Number(text.slice(UNIT_PREFIX.length)) };
    return { mode: MODE_HOST };
};

/** Кнопки «Всем»: у отдела линий — своя линия, каждый обзвон и «Вход»; во вкладке обзвона — «в этот обзвон» (забирает
 *  тех, кто на своей линии), «на свои линии» и «Вход» (только операторов этого обзвона) — так считает и сервер. */
export const allModeOptions = (lineModes) => {
    const options = lineModeOptions(lineModes);
    if (!lineModes?.hosted) return options;
    const own = `${UNIT_PREFIX}${Number(lineModes?.container?.id)}`;
    return options.filter((o) => o.value === MODE_HOST || o.value === MODE_INBOUND || o.value === own);
};

/** Сколько занятых линий и сколько из них в каждом обзвоне: {taken, activation — во всех обзвонах, byUnit, inbound}. */
export const modeCounts = (lines = [], lineModes = null) => {
    const taken = (Array.isArray(lines) ? lines : []).filter((l) => l && l.icore_user);
    const byUnit = {};
    let inUnits = 0;
    let inbound = 0;
    for (const line of taken) {
        const value = lineModeValue(line, lineModes);
        if (value === MODE_HOST) continue;
        if (value === MODE_INBOUND) { inbound += 1; continue; }
        inUnits += 1;
        const id = Number(value.slice(UNIT_PREFIX.length));
        byUnit[id] = (byUnit[id] || 0) + 1;
    }
    return { taken: taken.length, activation: inUnits, byUnit, inbound };
};

/** Сводка режима строкой: во вкладке обзвона — «в этом обзвоне N из M» и сколько в других обзвонах (их «Всем» отсюда
 *  не трогает, 09.12.2026), у отдела линий — по каждому обзвону. */
export const modeCountsText = (counts, lineModes) => {
    const units = lineUnits(lineModes);
    const inbound = counts.inbound ? ` · «${inboundLabel(lineModes)}» ${counts.inbound}` : '';
    if (lineModes?.hosted) {
        const own = counts.byUnit[Number(lineModes?.container?.id)] || 0;
        const others = (counts.activation || 0) - own;
        return `В этом обзвоне — ${own} из ${counts.taken} занятых линий${others > 0 ? ` · в других обзвонах — ${others}` : ''}${inbound}`;
    }
    const parts = units.map((u) => `«${u.name}» ${counts.byUnit[u.id] || 0}`);
    return `${parts.length ? `В обзвонах: ${parts.join(' · ')}` : 'Обзвонов нет'}${inbound} — из ${counts.taken} занятых линий`;
};

const modeName = (result, lineModes) => {
    if (result?.mode === MODE_INBOUND) return inboundLabel(lineModes);
    if (result?.mode !== MODE_ACTIVATION) return hostLabel(lineModes);
    const unit = lineUnits(lineModes).find((u) => u.id === Number(result?.unit_id ?? lineModes?.container?.id));
    return unit ? unit.name : 'Обзвон';
};

/** Подпись строки, которую переключат «после итога» (09.12.2026): оператор в разговоре или не поставил итог — сервер
 *  запомнил, куда его перевести, и переключит сам (line.mode_request {unit_id}: обзвон, 0 — «Вход», null — своя
 *  линия). Нет просьбы — ''. */
export const lineModeRequestText = (line, lineModes) => {
    const request = line?.mode_request;
    if (!request || typeof request !== 'object') return '';
    const unitId = request.unit_id;
    const name = unitId === 0
        ? inboundLabel(lineModes)
        : unitId == null
        ? hostLabel(lineModes)
        : (lineUnits(lineModes).find((u) => u.id === Number(unitId))?.name || 'обзвон');
    return `Переключится в «${name}», как только освободится`;
};

/** Что с телефонами тех, кому сменили АТС (result.phones): новый телефон переходит сам, прежний просит войти заново. */
const phonesText = (phones) => {
    const states = Object.values(phones || {});
    const count = (...keys) => states.filter((s) => keys.includes(s)).length;
    const login = count('logout', 'session');
    const busy = count('busy');
    const later = count('later');
    const parts = [];
    if (login) parts.push(login === 1 && states.length === 1 ? 'телефон попросит войти заново' : `телефон попросит войти заново: ${login}`);
    if (busy) parts.push(busy === 1 && states.length === 1 ? 'сотрудник в разговоре — после звонка пусть выйдет из аккаунта в телефоне и войдёт снова' : `в разговоре, после звонка войти в телефон заново: ${busy}`);
    if (later) parts.push(later === 1 && states.length === 1 ? 'телефон выключен — перейдёт при запуске' : `телефон выключен, перейдёт при запуске: ${later}`);
    return parts;
};

/** Тост по ответу переключения: сколько переключено и куда, кого переключат после разговора или итога (deferred,
 *  сервер 09.12.2026; старый — «не переключены»), сколько строк вернули, сколько осталось в других обзвонах (others_kept:
 *  «Всем» во вкладке обзвона их не трогает). */
export const modeResultToast = (result, lineModes) => {
    const mode = modeName(result, lineModes);
    const changed = Number(result?.changed) || 0;
    const skipped = Array.isArray(result?.skipped) ? result.skipped : [];
    const released = Number(result?.released_rows) || 0;
    const others = Number(result?.others_kept) || 0;
    const noStation = skipped.filter((s) => s && s.deferred === false);
    const waiting = skipped.filter((s) => !noStation.includes(s));
    const deferred = waiting.length > 0 && waiting.every((s) => s && s.deferred === true);
    const parts = [];
    if (changed) parts.push(`${changed === 1 ? 'Линия переведена' : `Линий переведено: ${changed}`} в режим «${mode}»`);
    else if (!skipped.length) parts.push(others ? 'В этом обзвоне переключать некого' : `Уже в режиме «${mode}»`);
    if (released) parts.push(`водителей вернули в общий список: ${released}`);
    parts.push(...phonesText(result?.phones));
    if (noStation.length) parts.push(`без номера на АТС своего отдела, вход принимать негде: ${noStation.map((s) => s.name || `#${s.user_id}`).slice(0, 3).join(', ')}${noStation.length > 3 ? '…' : ''}`);
    if (waiting.length) {
        const names = waiting.slice(0, 3).map((s) => s.name || `#${s.user_id}`).join(', ');
        const more = waiting.length > 3 ? '…' : '';
        parts.push(deferred
            ? `${waiting.length === 1 ? 'переключится' : 'переключатся'} в «${mode}», как только закончат разговор и поставят итог: ${names}${more}`
            : `не переключены (идёт звонок или не поставлен итог): ${names}${more}`);
    }
    if (others) parts.push(`в других обзвонах остались: ${others} — их переключают во вкладке их обзвона или в «${hostLabel(lineModes)}»`);
    const cap = (t) => (t ? t[0].toUpperCase() + t.slice(1) : t);
    return { text: parts.map(cap).join('. '), kind: skipped.length && !changed && !deferred ? 'error' : 'success' };
};
