/*
 * Зоны доступа по месту — чистые функции экрана «Зоны» и карты (их сверяет tests/qr_zones.test.mjs).
 *
 * Сервер — qr_geo/ (правило «самое точное побеждает», вердикт по точке, журнал). Здесь — то, что
 * нужно экрану: карта (проекция Меркатора, метры в пикселях), города, подписи, тело запроса.
 */
import { OPERATING_CITIES } from '../../utils/kazakhstanCities.js';

export const TILE = 256;
// Тайлы 2ГИС через наш прокси отдаются на зумах 10–18 (wiki/offices.py, TILE_MIN/MAX_ZOOM).
export const MIN_ZOOM = 10;
export const MAX_ZOOM = 18;

/* Центры городов присутствия — куда смотрит карта новой зоны, пока точки нет. Точность — до
   километра: это вид карты, а не место зоны. */
export const CITY_CENTERS = {
    'Актау': [43.6481, 51.1722],
    'Актобе': [50.2839, 57.1670],
    'Алматы': [43.2383, 76.9453],
    'Астана': [51.1283, 71.4305],
    'Атырау': [47.1000, 51.9200],
    'Жанаозен': [43.3410, 52.8600],
    'Караганда': [49.8060, 73.0850],
    'Кокшетау': [53.2833, 69.3833],
    'Костанай': [53.2144, 63.6246],
    'Кызылорда': [44.8530, 65.5090],
    'Павлодар': [52.2873, 76.9674],
    'Петропавловск': [54.8653, 69.1350],
    'Семей': [50.4111, 80.2275],
    'Талдыкорган': [45.0156, 78.3739],
    'Тараз': [42.9000, 71.3667],
    'Туркестан': [43.2973, 68.2517],
    'Уральск': [51.2333, 51.3667],
    'Усть-Каменогорск': [49.9480, 82.6280],
    'Шымкент': [42.3170, 69.5960],
    'Экибастуз': [51.7290, 75.3220],
};

export const CITY_NAMES = OPERATING_CITIES;

const EARTH_RADIUS_M = 6371008.8;

/** Расстояние в метрах (гаверсинус) — то же, что qr_geo/geometry.distance_m. */
export function distanceM(lat1, lng1, lat2, lng2) {
    const toRad = (deg) => (deg * Math.PI) / 180;
    const dPhi = toRad(lat2 - lat1);
    const dLambda = toRad(lng2 - lng1);
    const a = Math.sin(dPhi / 2) ** 2
        + Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLambda / 2) ** 2;
    return 2 * EARTH_RADIUS_M * Math.asin(Math.min(1, Math.sqrt(a)));
}

/** Город присутствия, в котором точка (ближайший центр не дальше 60 км), или ''. */
export function nearestCity(lat, lng) {
    let best = '';
    let bestDistance = 60000;
    Object.entries(CITY_CENTERS).forEach(([city, [cityLat, cityLng]]) => {
        const distance = distanceM(lat, lng, cityLat, cityLng);
        if (distance < bestDistance) {
            best = city;
            bestDistance = distance;
        }
    });
    return best;
}

/** Координаты → мировые пиксели проекции Меркатора на зуме. */
export function project(lat, lng, zoom) {
    const scale = TILE * (2 ** zoom);
    const latRad = (Math.max(-85, Math.min(85, lat)) * Math.PI) / 180;
    return {
        x: ((lng + 180) / 360) * scale,
        y: ((1 - Math.log(Math.tan(latRad) + 1 / Math.cos(latRad)) / Math.PI) / 2) * scale,
    };
}

/** Обратно: мировые пиксели → координаты. */
export function unproject(x, y, zoom) {
    const scale = TILE * (2 ** zoom);
    const lng = (x / scale) * 360 - 180;
    const n = Math.PI - (2 * Math.PI * y) / scale;
    const lat = (180 / Math.PI) * Math.atan(0.5 * (Math.exp(n) - Math.exp(-n)));
    return { lat, lng };
}

/** Метров в одном пикселе на широте и зуме. */
export function metersPerPixel(lat, zoom) {
    return (2 * Math.PI * EARTH_RADIUS_M * Math.cos((lat * Math.PI) / 180)) / (TILE * (2 ** zoom));
}

/** Наибольший зум, на котором круг радиуса radiusM занимает не больше share меньшей стороны. */
export function fitZoom(radiusM, lat, width, height, share = 0.62) {
    const side = Math.max(1, Math.min(width || 0, height || 0)) * share;
    for (let zoom = MAX_ZOOM; zoom > MIN_ZOOM; zoom -= 1) {
        if ((2 * radiusM) / metersPerPixel(lat, zoom) <= side) return zoom;
    }
    return MIN_ZOOM;
}

export const clampZoom = (zoom) => Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Math.round(zoom)));

/** «150 м», «1,2 км». */
export function formatDistance(meters) {
    const value = Math.max(0, Number(meters) || 0);
    if (value < 1000) return `${Math.round(value)} м`;
    const km = value / 1000;
    return `${(km < 10 ? km.toFixed(1) : String(Math.round(km))).replace('.', ',')} км`;
}

/** Русская форма числительного: plural(3, ['сотрудник', 'сотрудника', 'сотрудников']). */
export function plural(count, forms) {
    const abs = Math.abs(Number(count) || 0) % 100;
    const last = abs % 10;
    if (abs > 10 && abs < 20) return forms[2];
    if (last > 1 && last < 5) return forms[1];
    if (last === 1) return forms[0];
    return forms[2];
}

export const peopleText = (count) => `${count} ${plural(count, ['сотрудник', 'сотрудника', 'сотрудников'])}`;

/* Радиус ползунком: шаг 10 м до 300 м, дальше 50 м — у офиса важны десятки метров, у полугорода нет. */
export function snapRadius(meters, min = 50, max = 3000) {
    const value = Math.max(min, Math.min(max, Number(meters) || min));
    const step = value <= 300 ? 10 : 50;
    return Math.max(min, Math.min(max, Math.round(value / step) * step));
}

/* Ползунок радиуса — не линейный: первые 60 % хода — 50–300 м (офисы), остальное — до 3 км. На
   линейном ползунке весь «офисный» диапазон уместился бы в первые миллиметры. */
const SLIDER_KNEE = 60;
const KNEE_METERS = 300;

export function sliderToMeters(value, min = 50, max = 3000) {
    const v = Math.max(0, Math.min(100, Number(value) || 0));
    const meters = v <= SLIDER_KNEE
        ? min + (v / SLIDER_KNEE) * (KNEE_METERS - min)
        : KNEE_METERS + ((v - SLIDER_KNEE) / (100 - SLIDER_KNEE)) * (max - KNEE_METERS);
    return snapRadius(meters, min, max);
}

export function metersToSlider(meters, min = 50, max = 3000) {
    const m = Math.max(min, Math.min(max, Number(meters) || min));
    return m <= KNEE_METERS
        ? ((m - min) / (KNEE_METERS - min)) * SLIDER_KNEE
        : SLIDER_KNEE + ((m - KNEE_METERS) / (max - KNEE_METERS)) * (100 - SLIDER_KNEE);
}

export const subjectKey = (type, id) => `${type}:${id}`;

export function parseSubjectKey(key) {
    const [type, id] = String(key || '').split(':');
    return { type, id: Number(id) };
}

const TYPE_TITLES = { department: 'Отделы', group: 'Группы', user: 'Сотрудники' };
export const SUBJECT_TYPES = ['department', 'group', 'user'];
export const typeTitle = (type) => TYPE_TITLES[type] || '';

const ROLE_TITLES = {
    operator: 'оператор',
    trainee: 'стажёр',
    accounting_manager: 'бухгалтерия',
    marketing_manager: 'маркетинг',
};
export const roleTitle = (role) => ROLE_TITLES[role] || '';

/** Вторая строка адресата: «СЗоВ · 40 сотрудников», «9 сотрудников, здесь 5», «стажёр · Тез КЦ». */
export function memberMeta(member) {
    if (!member) return '';
    if (member.type === 'user') return [roleTitle(member.role), member.detail].filter(Boolean).join(' · ');
    let people = member.people == null ? '' : peopleText(member.people);
    // Часть людей адресата проверяется по более точному правилу (своя группа, поимённо) — сказать сколько.
    if (people && member.here != null && member.here < member.people) people += `, здесь ${member.here}`;
    return [member.detail, people].filter(Boolean).join(' · ');
}

/* Где адресат сейчас — справа в строке выбора, как сочетание клавиш в меню macOS. У сотрудника —
   где он проверяется по правилу (с учётом отдела и группы), у отдела и группы — куда добавлены сами. */
function whereNow(item, kind, zoneNames) {
    const names = (ids) => ids.map((id) => zoneNames.get(id)).filter(Boolean);
    if (kind === 'user') {
        const effective = item.effective || [];
        if (effective.length === 1 && effective[0] === null) return 'без проверки';
        return names(effective).join(', ');
    }
    if (item.free) return 'без проверки';
    return names(item.zones || []).join(', ');
}

/** Варианты для выбора «кого проверять» (CustomSelect: groupLabel — заголовок раздела списка). */
export function memberOptions(catalog = {}, zones = []) {
    const zoneNames = new Map(zones.map((zone) => [zone.id, zone.name]));
    const out = [];
    SUBJECT_TYPES.forEach((kind) => {
        (catalog[kind] || []).forEach((item) => {
            const detail = kind === 'user'
                ? [roleTitle(item.role), item.detail].filter(Boolean).join(' · ')
                : [item.detail, item.people == null ? '' : `${item.people} чел.`].filter(Boolean).join(' · ');
            out.push({
                value: subjectKey(kind, item.id),
                label: detail ? `${item.name} · ${detail}` : item.name,
                groupLabel: typeTitle(kind),
                meta: whereNow(item, kind, zoneNames),
            });
        });
    });
    return out;
}

/** Адресат из справочника по ключу — для строки только что выбранного (до сохранения). */
export function catalogMember(catalog = {}, key) {
    const { type, id } = parseSubjectKey(key);
    const item = (catalog[type] || []).find((row) => row.id === id);
    if (!item) return null;
    return { type, id, label: item.name, detail: item.detail || '', role: item.role, people: item.people, active: true };
}

/** Зоны по городам: [{city, zones}] в порядке А–Я, зоны внутри — по названию. */
export function zonesByCity(zones = []) {
    const groups = new Map();
    [...zones]
        .sort((a, b) => a.city.localeCompare(b.city, 'ru') || a.name.localeCompare(b.name, 'ru'))
        .forEach((zone) => {
            if (!groups.has(zone.city)) groups.set(zone.city, []);
            groups.get(zone.city).push(zone);
        });
    return [...groups.entries()].map(([city, list]) => ({ city, zones: list }));
}

/** Сводка над списком: «3 зоны в 2 городах», «Зон пока нет — доступ по QR действует везде». */
export function zonesSummary(zones = []) {
    if (!zones.length) return 'Зон пока нет — доступ по QR действует везде';
    const cities = new Set(zones.map((zone) => zone.city)).size;
    return `${zones.length} ${plural(zones.length, ['зона', 'зоны', 'зон'])} в ${cities} ${plural(cities, ['городе', 'городах', 'городах'])}`;
}

const PILOT_ROLE_WORDS = { trainee: 'всех стажёров' };

/** Строка «Пилот» над списком зон: у кого место проверяется сейчас (qr_geo/gate.PILOT_USER_IDS и PILOT_ROLES). */
export function pilotText(people = [], roles = []) {
    const parts = roles.map((role) => PILOT_ROLE_WORDS[role] || role);
    if (people.length) {
        const who = people.map((item) => item.name).join(', ');
        parts.push(people.length === 1 ? `сотрудника ${who}` : `сотрудников: ${who}`);
    }
    const list = parts.length > 1 ? `${parts.slice(0, -1).join(', ')} и ${parts[parts.length - 1]}` : parts[0];
    return `Пилот: место сейчас проверяется только у ${list} — если они в зоне. Остальным в зонах, как и раньше, хватает QR.`;
}

/** Форма зоны из сохранённой (или пустая для новой). */
export function zoneForm(zone, defaults = {}) {
    if (!zone) {
        return {
            name: '',
            city: defaults.city || '',
            lat: null,
            lng: null,
            radius_m: defaults.radius || 150,
            members: [],
        };
    }
    return {
        name: zone.name || '',
        city: zone.city || '',
        lat: zone.lat,
        lng: zone.lng,
        radius_m: zone.radius_m,
        members: (zone.members || []).map((member) => subjectKey(member.type, member.id)),
    };
}

/** Правка та же, если совпадает по смыслу: порядок адресатов и пробелы в названии не в счёт. */
export function comparableZone(form) {
    return JSON.stringify({
        name: String(form.name || '').trim().replace(/\s+/g, ' '),
        city: form.city || '',
        lat: form.lat == null ? null : Number(Number(form.lat).toFixed(6)),
        lng: form.lng == null ? null : Number(Number(form.lng).toFixed(6)),
        radius_m: Number(form.radius_m) || 0,
        members: [...(form.members || [])].sort(),
    });
}

export const comparableMembers = (keys = []) => JSON.stringify([...keys].sort());

/** Тело запроса зоны — его ждёт qr_geo/routes.py (save_zone). */
export function zoneBody(form) {
    return {
        name: String(form.name || '').trim(),
        city: form.city || '',
        lat: form.lat,
        lng: form.lng,
        radius_m: Number(form.radius_m),
        members: (form.members || []).map(parseSubjectKey),
    };
}

export const membersBody = (keys = []) => ({ members: keys.map(parseSubjectKey) });

/** Строки журнала: {title, lines} по виду события (qr_geo/routes.py пишет details). */
export function eventText(event) {
    const details = event?.details || {};
    const list = (label, items) => (items && items.length ? [`${label}: ${items.join(', ')}`] : []);
    const zone = event?.zone_name ? `«${event.zone_name}»` : '';
    switch (event?.kind) {
        case 'zone_created':
            return {
                title: `Создана зона ${zone}`,
                lines: [
                    [details.city, details.radius_m ? `радиус ${details.radius_m} м` : ''].filter(Boolean).join(', '),
                    ...list('Добавлены', details.added),
                    ...list('Убраны из «Без проверки места»', details.from_free),
                ].filter(Boolean),
            };
        case 'zone_updated':
            return {
                title: `Изменена зона ${zone}`,
                lines: [
                    ...(details.changes || []).map((change) => change.charAt(0).toUpperCase() + change.slice(1)),
                    ...list('Добавлены', details.added),
                    ...list('Убраны', details.removed),
                    ...list('Убраны из «Без проверки места»', details.from_free),
                ],
            };
        case 'zone_deleted':
            return { title: `Удалена зона ${zone}`, lines: list('В ней были', details.removed) };
        case 'free_updated':
            return {
                title: 'Изменён список «Без проверки места»',
                lines: [
                    ...list('Добавлены', details.added),
                    ...list('Убраны', details.removed),
                    ...list('Убраны из зон', details.from_zones),
                ],
            };
        case 'left_zone':
            return {
                title: `${event.user_name || 'Сотрудник'} — вне зоны ${zone}, доступ по QR закрыт`,
                lines: [[
                    details.edge_m != null ? `${formatDistance(details.edge_m)} от границы` : '',
                    details.accuracy_m != null ? `точность ±${formatDistance(details.accuracy_m)}` : '',
                ].filter(Boolean).join(', ')].filter(Boolean),
            };
        default:
            return { title: event?.kind || 'Событие', lines: [] };
    }
}
