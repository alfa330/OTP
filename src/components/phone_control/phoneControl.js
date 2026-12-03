/*
 * Удалённое управление iCORE Phone (phone_control/ на сервере, владелец 03.12.2026: «добавь возможность
 * удаленно менять статусы операторов и разлогиневать их»). Здесь — чистая логика меню руководителя: какие
 * пункты показать, что сказать о телефоне и чем кончилась команда. Разметка — в PhoneControlMenu.jsx.
 *
 * Телефон держит живой канал с сервером: команда будит его сразу, и итог приходит за секунды. Меню отдаёт
 * команду и закрывается, итог догоняет короткий опрос этой одной команды и показывает уведомлением. Телефон,
 * у которого канал не держится (прокси), сверяется сам раз в poll_s — тогда итог дольше, и меню так и говорит.
 */

export const PHONE_CONTROL_OPERATORS_PATH = '/api/phone_control/operators';
export const PHONE_CONTROL_COMMANDS_PATH = '/api/phone_control/commands';

// Чем кончилась команда: дальше опрашивать нечего.
export const PHONE_CONTROL_DONE_STATES = new Set(['ok', 'rejected', 'expired', 'cancelled', 'superseded']);
// Опрос итога: раз в 2 секунды, но не дольше срока жизни команды на сервере (2 минуты) с запасом.
export const PHONE_CONTROL_POLL_MS = 2000;
export const PHONE_CONTROL_POLL_LIMIT_MS = 180000;

const FALLBACK_STATUSES = [
    { code: 'active', label: 'Активный' },
    { code: 'outbound', label: 'Исход' },
    { code: 'break', label: 'Перерыв' },
    { code: 'training', label: 'Тренинг' },
    { code: 'tech_break', label: 'Технический перерыв' },
    { code: 'offline', label: 'Офлайн' },
];

/** «5 с», «3 мин», «2 ч», «3 дн» — давность последней связи. */
export function agoLabel(seconds) {
    if (seconds === null || seconds === undefined || seconds === '') return '';
    const value = Number(seconds);
    if (!Number.isFinite(value) || value < 0) return '';
    if (value < 60) return `${Math.round(value)} с`;
    if (value < 3600) return `${Math.floor(value / 60)} мин`;
    if (value < 86400) return `${Math.floor(value / 3600)} ч`;
    return `${Math.floor(value / 86400)} дн`;
}

/** Можно ли отдать команду: рабочий компьютер оператора на связи. */
export function canCommand(info) {
    const device = info?.device;
    return Boolean(device && device.active && device.online);
}

/**
 * Строка о телефоне в шапке меню: { title, hint, reason }. Меню узкое (232 px): слева — только имя компьютера
 * (значок монитора уже говорит, что это он), состояние — короткой подсказкой справа; reason — полная фраза.
 */
export function deviceLine(info) {
    const device = info?.device;
    if (!device) {
        // Сервер помнит компьютеры за 30 дней: здесь — телефон, который ни разу за месяц не выходил на связь с
        // новой версией. Чаще всего это старая версия (обновится сама), реже — оператор не работал.
        return {
            title: 'Телефон',
            hint: 'не на связи',
            reason: 'iCORE Phone оператора не выходил на связь: старая версия (обновится сама при входе) или выключен.',
        };
    }
    const machine = device.machine || 'Компьютер';
    if (!device.active) {
        return {
            title: machine,
            hint: device.logged_out ? 'вышел' : 'вытеснен',
            reason: device.logged_out
                ? 'Оператор вышел из iCORE Phone.'
                : `Оператор открыл iCORE Phone на другом компьютере${device.superseded_by ? ` (${device.superseded_by})` : ''}.`,
        };
    }
    if (!device.online) {
        const ago = agoLabel(device.last_seen_s);
        return {
            title: machine,
            hint: ago ? `нет связи ${ago}` : 'нет связи',
            reason: 'Телефон оператора сейчас не на связи — команда не дойдёт.',
        };
    }
    return { title: machine, hint: 'на связи', reason: '' };
}

/**
 * Статусы для меню: из набора самого оператора (что он видит у себя в меню), «Офлайн» — всегда (это «не
 * работает», выйти из него оператор может сам). Телефон не прислал набор — общий список сервера.
 * Текущий статус не отмечается: телефон не шлёт его по кругу, а снимок последней сверки врал бы и гасил бы
 * нужный пункт. Настоящий статус руководитель видит на самом табло, рядом с меню.
 * → [{ code, label }]
 */
export function statusItems(info, serverStatuses) {
    const known = (Array.isArray(serverStatuses) && serverStatuses.length) ? serverStatuses : FALLBACK_STATUSES;
    const device = info?.device;
    const own = Array.isArray(device?.statuses) ? device.statuses : [];
    const picked = own.length
        ? known.filter((item) => own.includes(item.code) || item.code === 'offline')
        : known;
    return picked.map((item) => ({ code: item.code, label: item.label }));
}

/** Итог команды для уведомления: { text, tone } или null, пока команда в пути. */
export function resultMessage(command, operatorName) {
    if (!command) return null;
    const who = operatorName ? ` — ${operatorName}` : '';
    const label = command.label || 'Команда';
    switch (command.state) {
        case 'ok':
            return {
                text: command.kind === 'logout' ? `Телефон вышел из аккаунта${who}` : `${label} поставлен${who}`,
                tone: 'success',
            };
        case 'rejected':
            return { text: `Телефон отказал: ${command.text || label}${who}`, tone: 'error' };
        case 'expired':
            return { text: `${command.text || 'Телефон не ответил'}: ${label.toLowerCase()}${who}`, tone: 'error' };
        case 'cancelled':
            return { text: `Команда заменена новой${who}`, tone: 'info' };
        case 'superseded':
            return { text: `Команда отменена: оператор заново вошёл в телефон${who}`, tone: 'info' };
        default:
            return null;
    }
}

/**
 * Что сказать сразу после отправки. device.live — канал телефона открыт: команда дойдёт за секунды; иначе
 * телефон сверяется сам раз в pollSec.
 */
export function sentMessage(command, operatorName, device, pollSec) {
    const who = operatorName ? ` — ${operatorName}` : '';
    const label = command?.label || 'команда';
    const head = `Отправлено: ${label.charAt(0).toLowerCase()}${label.slice(1)}${who}.`;
    if (device?.live) return `${head} Телефон применит через пару секунд`;
    const seconds = Number(pollSec) > 0 ? Number(pollSec) : 60;
    return `${head} Телефон применит в течение ~${seconds} с`;
}
