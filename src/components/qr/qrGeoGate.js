/*
 * Что сказать на экране закрытого раздела, когда держит не QR, а место (зоны доступа).
 *
 * Чистая функция: её сверяет tests/qr_zones.test.mjs, а рисует SensitiveSectionGate. Одна причина —
 * один экран: «разрешите геопозицию», «определяем место», «вы вне зоны», «место неточное».
 */
import { formatDistance } from './qrZones.js';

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
            text: `Доступ по QR действует только ${where}. Разрешите сайту определять место — в Chrome: значок слева от адреса → «Геоданные»; на iPhone: «Настройки» → «Safari» → «Геопозиция». Затем обновите страницу.`,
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
