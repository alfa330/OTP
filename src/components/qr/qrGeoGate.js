/*
 * Что сказать на экране закрытого раздела, когда держит не QR, а место (зоны доступа).
 *
 * Чистая функция: её сверяет tests/qr_zones.test.mjs, а рисует SensitiveSectionGate. Одна причина —
 * один экран: «разрешите геопозицию», «определяем место», «вы вне зоны», «место неточное».
 */
import { distanceM, formatDistance } from './qrZones.js';

/* Как часто телефон сообщает место. Пока «в зоне» не подтверждено (только что открыли QR, первая точка грубая,
   человек вне зоны) — часто: раздел должен открыться сам, как только место подтвердится, а не через минуту или
   после перезагрузки (владелец 10.12.2026: «каждый раз перезагружать нужно чтобы открыть раздел»). Подтверждено —
   раз в минуту: свежесть на сервере — 3 минуты. */
export const FIX_TIMING = {
    settledGapMs: 50000,   // «в зоне» — не чаще раза в 50 с, если человек стоит
    fastGapMs: 4000,       // пока не подтверждено — каждые 4 с
    moveM: 40,             // сдвинулся на 40 м — сразу
    settledBeatMs: 55000,  // сердцебиение «в зоне»: watchPosition молчит, пока человек стоит
    fastBeatMs: 8000,      // сердцебиение, пока не подтверждено
};

/** Слать ли новую точку. prev — {at, lat, lng, accuracy, verdict} последней отправленной; fix — {lat, lng, accuracy}. */
export function shouldSendFix(prev, fix, now, force = false) {
    if (force || !prev || !prev.at) return true;
    const settled = prev.verdict === 'inside';
    if (now - prev.at >= (settled ? FIX_TIMING.settledGapMs : FIX_TIMING.fastGapMs)) return true;
    const moved = prev.lat == null ? Infinity : distanceM(prev.lat, prev.lng, fix.lat, fix.lng);
    if (moved >= FIX_TIMING.moveM) return true;
    // GPS уточнился после первой грубой точки — не ждать даже 4 с.
    return !settled && prev.accuracy != null && fix.accuracy < prev.accuracy * 0.75 && now - prev.at >= 1000;
}

/** Через сколько спросить место снова, если watchPosition молчит. */
export const beatDelay = (verdict) => (verdict === 'inside' ? FIX_TIMING.settledBeatMs : FIX_TIMING.fastBeatMs);

export function zonesPhrase(zones = []) {
    const names = zones.map((zone) => `«${zone.name}»`);
    if (!names.length) return 'в своей зоне';
    if (names.length === 1) return `в зоне ${names[0]}`;
    return `в зонах ${names.slice(0, -1).join(', ')} и ${names[names.length - 1]}`;
}

/**
 * kind: 'ask' | 'denied' | 'unsupported' | 'locating' | 'no_fix' | 'outside' | 'uncertain' | null.
 * null — место не держит (не проверяется, или в зоне): экран раздела решает сам, как раньше.
 */
export function geoGateState({ geo, qrGranted, granted, permission, watching, error }) {
    if (!geo?.required || !qrGranted || granted) return null;
    const where = zonesPhrase(geo.zones);
    if (permission === 'unsupported') {
        return {
            kind: 'unsupported',
            title: 'Браузер не определяет место',
            text: `Доступ по QR действует только ${where}, а этот браузер не умеет определять место. Откройте портал с телефона.`,
        };
    }
    if (permission === 'denied') {
        return {
            kind: 'denied',
            title: 'Геопозиция запрещена',
            text: `Доступ по QR действует только ${where}. Разрешите сайту определять место — в Chrome: значок слева от адреса → «Геоданные»; на iPhone: «Настройки» → «Safari» → «Геопозиция». Раздел откроется сам.`,
            action: 'Проверить снова',
        };
    }
    if (!watching && permission !== 'granted') {
        return {
            kind: 'ask',
            title: 'Нужна геопозиция',
            text: `Доступ по QR открыт и действует только ${where}. Разрешите браузеру определить, где вы, — раздел откроется сам.`,
            action: 'Разрешить геопозицию',
        };
    }
    const state = geo.state;
    if (state?.fresh && state.verdict === 'outside') {
        const far = state.edge_m ? ` — до границы ${formatDistance(state.edge_m)}` : '';
        return {
            kind: 'outside',
            title: 'Вы вне зоны',
            text: `Раздел открывается только ${where}${far}. Вернитесь: если пробыть вне зоны дольше полуминуты, доступ по QR закроется и его придётся подтверждать заново.`,
        };
    }
    if (state?.fresh && state.verdict === 'uncertain') {
        const accuracy = state.accuracy_m ? `Точность ±${formatDistance(state.accuracy_m)} — ` : '';
        return {
            kind: 'uncertain',
            title: 'Место определено неточно',
            text: `${accuracy}мало, чтобы подтвердить, что вы ${where}. Включите Wi-Fi и геолокацию; на компьютере без Wi-Fi лучше открыть раздел с телефона.`,
        };
    }
    if (error) {
        return {
            kind: 'no_fix',
            title: 'Не удаётся определить место',
            text: 'Включите геолокацию в настройках телефона и Wi-Fi — в здании так точнее. Раздел откроется, как только место определится.',
        };
    }
    return {
        kind: 'locating',
        title: 'Проверяем, что вы в зоне…',
        text: `Доступ по QR действует только ${where}. Определяем место — обычно это пара секунд.`,
    };
}

/** Строка над замком QR, когда доступ закрылся из-за выхода из зоны. */
export function closedNotice(geo) {
    const closed = geo?.closed;
    if (!closed) return '';
    const at = closed.at ? new Date(closed.at) : null;
    const time = at && !Number.isNaN(at.getTime())
        ? ` в ${at.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })}` : '';
    const zone = closed.zone_name ? ` «${closed.zone_name}»` : '';
    return `Доступ закрылся${time}: вы вышли из зоны${zone}. Вернитесь в зону и покажите QR снова.`;
}

/** «только что», «5 мин назад», «в 14:32» — когда пришла точка. */
export function agoText(iso, now = Date.now()) {
    const at = iso ? new Date(iso) : null;
    if (!at || Number.isNaN(at.getTime())) return '';
    const seconds = Math.max(0, Math.round((now - at.getTime()) / 1000));
    if (seconds < 60) return 'только что';
    if (seconds < 3600) return `${Math.floor(seconds / 60)} мин назад`;
    return `в ${at.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })}`;
}

/**
 * Карточка «Сессий» (владелец 10.12.2026: «видеть где он и открыт ли доступ»): где устройство и пускает ли его.
 * geo — с сервера (qr_geo/gate.session_geo_states), unlocked — подтверждён ли QR у сессии.
 * Возвращает { place: {tone, text}, detail, access: {tone, text}, zone } — zone: зона для круга на карте.
 * tone: 'green' | 'amber' | 'red' | 'slate'.
 */
export function sessionGeoSummary(geo, unlocked, now = Date.now()) {
    if (!geo) return null;
    const point = geo.point;
    const zones = geo.zones || [];
    const zone = (point && zones.find((item) => item.id === point.zone_id)) || zones[0] || null;
    let place;
    let detail = '';
    if (!geo.checked) {
        place = { tone: 'slate', text: 'iCORE Phone — место не проверяется' };
    } else if (!point) {
        place = { tone: 'slate', text: 'Место ещё не присылал' };
    } else {
        const where = point.zone_name ? `«${point.zone_name}»` : (zone ? `«${zone.name}»` : '');
        if (point.verdict === 'inside') place = { tone: 'green', text: `В зоне ${where}`.trim() };
        else if (point.verdict === 'outside') {
            place = { tone: 'amber', text: `Вне зоны ${where}${point.edge_m ? ` — ${formatDistance(point.edge_m)} от границы` : ''}`.trim() };
        } else place = { tone: 'slate', text: 'Место определено неточно' };
        if (!point.fresh) place = { ...place, tone: 'slate' };
        detail = [point.accuracy_m != null ? `±${formatDistance(point.accuracy_m)}` : '', agoText(point.checked_at, now)]
            .filter(Boolean).join(' · ');
    }
    let access;
    if (!unlocked) {
        if (geo.closed) {
            const at = agoText(geo.closed.at, now);
            access = { tone: 'red', text: `Закрыт ${at.startsWith('в ') ? at : `(${at})`} — вышел из зоны${geo.closed.zone_name ? ` «${geo.closed.zone_name}»` : ''}` };
        } else access = { tone: 'slate', text: 'Закрыт — QR не подтверждён' };
    } else if (!geo.checked || geo.ok) {
        access = { tone: 'green', text: 'Открыт' };
    } else if (point && point.fresh && point.verdict === 'outside') {
        access = { tone: 'amber', text: 'Закрыт — вне зоны' };
    } else {
        access = { tone: 'amber', text: 'Закрыт — нет свежей точки в зоне' };
    }
    return { place, detail, access, zone };
}

