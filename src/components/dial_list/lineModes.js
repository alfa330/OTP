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
 */

export const MODE_HOST = 'host';
export const MODE_ACTIVATION = 'activation';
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

/** Варианты переключателя у линии: своя линия (имя отдела линий) и каждый обзвон. */
export const lineModeOptions = (lineModes) => [
    { value: MODE_HOST, label: hostLabel(lineModes) },
    ...lineUnits(lineModes).map((u) => ({ value: `${UNIT_PREFIX}${u.id}`, label: u.name })),
];

/** Значение переключателя для линии: в каком обзвоне её оператор (mode_unit), иначе своя линия. Старый сервер
 *  присылает только mode 'activation' — это обзвон вкладки. */
export const lineModeValue = (line, lineModes) => {
    if (line?.mode_unit != null) return `${UNIT_PREFIX}${Number(line.mode_unit)}`;
    if (line?.mode === MODE_ACTIVATION) {
        const unit = lineModes?.container?.id ?? lineUnits(lineModes)[0]?.id;
        return unit != null ? `${UNIT_PREFIX}${Number(unit)}` : MODE_HOST;
    }
    return MODE_HOST;
};

/** Тело запроса переключения для варианта: {mode: 'host'} или {mode: 'activation', unit_id}. */
export const modeRequest = (value) => {
    const text = String(value || '');
    if (text.startsWith(UNIT_PREFIX)) return { mode: MODE_ACTIVATION, unit_id: Number(text.slice(UNIT_PREFIX.length)) };
    return { mode: MODE_HOST };
};

/** Кнопки «Всем»: у отдела линий — своя линия и каждый обзвон; во вкладке обзвона — «в этот обзвон» (забирает тех,
 *  кто на своей линии) и «на свои линии» (только операторов этого обзвона) — так считает и сервер. */
export const allModeOptions = (lineModes) => {
    const options = lineModeOptions(lineModes);
    if (!lineModes?.hosted) return options;
    const own = `${UNIT_PREFIX}${Number(lineModes?.container?.id)}`;
    return options.filter((o) => o.value === MODE_HOST || o.value === own);
};

/** Сколько занятых линий и сколько из них в каждом обзвоне: {taken, activation — во всех обзвонах, byUnit}. */
export const modeCounts = (lines = [], lineModes = null) => {
    const taken = (Array.isArray(lines) ? lines : []).filter((l) => l && l.icore_user);
    const byUnit = {};
    let inUnits = 0;
    for (const line of taken) {
        const value = lineModeValue(line, lineModes);
        if (value === MODE_HOST) continue;
        inUnits += 1;
        const id = Number(value.slice(UNIT_PREFIX.length));
        byUnit[id] = (byUnit[id] || 0) + 1;
    }
    return { taken: taken.length, activation: inUnits, byUnit };
};

/** Сводка режима строкой: во вкладке обзвона — «в этом обзвоне N из M» и сколько в других обзвонах (их «Всем» отсюда
 *  не трогает, 09.12.2026), у отдела линий — по каждому обзвону. */
export const modeCountsText = (counts, lineModes) => {
    const units = lineUnits(lineModes);
    if (lineModes?.hosted) {
        const own = counts.byUnit[Number(lineModes?.container?.id)] || 0;
        const others = (counts.activation || 0) - own;
        return `В этом обзвоне — ${own} из ${counts.taken} занятых линий${others > 0 ? ` · в других обзвонах — ${others}` : ''}`;
    }
    const parts = units.map((u) => `«${u.name}» ${counts.byUnit[u.id] || 0}`);
    return `${parts.length ? `В обзвонах: ${parts.join(' · ')}` : 'Обзвонов нет'} — из ${counts.taken} занятых линий`;
};

const modeName = (result, lineModes) => {
    if (result?.mode !== MODE_ACTIVATION) return hostLabel(lineModes);
    const unit = lineUnits(lineModes).find((u) => u.id === Number(result?.unit_id ?? lineModes?.container?.id));
    return unit ? unit.name : 'Обзвон';
};

/** Подпись строки, которую переключат «после итога» (09.12.2026): оператор в разговоре или не поставил итог — сервер
 *  запомнил, куда его перевести, и переключит сам (line.mode_request {unit_id}: обзвон, null — своя линия). Нет
 *  просьбы — ''. */
export const lineModeRequestText = (line, lineModes) => {
    const request = line?.mode_request;
    if (!request || typeof request !== 'object') return '';
    const unitId = request.unit_id;
    const name = unitId == null
        ? hostLabel(lineModes)
        : (lineUnits(lineModes).find((u) => u.id === Number(unitId))?.name || 'обзвон');
    return `Переключится в «${name}», как только освободится`;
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
    const deferred = skipped.length > 0 && skipped.every((s) => s && s.deferred === true);
    const parts = [];
    if (changed) parts.push(`${changed === 1 ? 'Линия переведена' : `Линий переведено: ${changed}`} в режим «${mode}»`);
    else if (!skipped.length) parts.push(others ? 'В этом обзвоне переключать некого' : `Уже в режиме «${mode}»`);
    if (released) parts.push(`водителей вернули в общий список: ${released}`);
    if (skipped.length) {
        const names = skipped.slice(0, 3).map((s) => s.name || `#${s.user_id}`).join(', ');
        const more = skipped.length > 3 ? '…' : '';
        parts.push(deferred
            ? `${skipped.length === 1 ? 'переключится' : 'переключатся'} в «${mode}», как только закончат разговор и поставят итог: ${names}${more}`
            : `не переключены (идёт звонок или не поставлен итог): ${names}${more}`);
    }
    if (others) parts.push(`в других обзвонах остались: ${others} — их переключают во вкладке их обзвона или в «${hostLabel(lineModes)}»`);
    const cap = (t) => (t ? t[0].toUpperCase() + t.slice(1) : t);
    return { text: parts.map(cap).join('. '), kind: skipped.length && !changed && !deferred ? 'error' : 'success' };
};
