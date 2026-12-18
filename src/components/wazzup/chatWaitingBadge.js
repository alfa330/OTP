import { useSyncExternalStore } from 'react';

/* Счётчик «Чатов ОП» в боковой панели портала: сколько ЧАТОВ ждут ответа
 * команды (просьба владельца 18.10.2026: «до 9+», и именно чаты, а не
 * сообщения). Источник — тот же общий счётчик, что у «Ожидают ответа · N» в
 * разделе; там по-прежнему сообщения.
 *
 * Источник у числа один из двух, и одновременно они не работают:
 *   * открыт раздел на вкладке «Чаты» — считает он сам (useSharedChatUnread
 *     поверх своего живого потока) и только сообщает число сюда;
 *   * раздела нет — WazzupWaitingKeeper на весь портал держит свой поток,
 *     только событий счётчика (?only=unread), и пишет число сюда.
 * Второго потока при открытом разделе нет: сторож молчит, пока раздел
 * «держит» счётчик (claimSectionWaiting).
 *
 * Модуль — синглтон без React-состояния: подписка через useSyncExternalStore,
 * как у workspaceStore.js. */

/* Свой счётчик у каждого аккаунта обработки: «Архивные чаты» ('op') и «Чаты Тез» ('tez', 18.12.2026) —
   у пунктов меню свои числа. Аккаунт по умолчанию — 'op': так зовут вкладки и тесты до «Чатов Тез». */
const counts = new Map();   // аккаунт → последнее известное число; 0 — нет (или не положено)
const claims = new Map();   // аккаунт → сколько раз раздел открыт на «Чатах» и считает сам
const listeners = new Set();

const emit = () => listeners.forEach((listener) => listener());
const subscribe = (listener) => {
    listeners.add(listener);
    return () => listeners.delete(listener);
};

/* Раздел взялся считать сам. Возвращает отказ — на размонтирование, смену
   аккаунта или уход с вкладки «Чаты». Число при этом остаётся прежним: сторож
   подхватит с него, без мигания нулём. */
export function claimSectionWaiting(account = 'op') {
    claims.set(account, (claims.get(account) || 0) + 1);
    emit();
    let released = false;
    return () => {
        if (released) return;
        released = true;
        claims.set(account, Math.max(0, (claims.get(account) || 0) - 1));
        emit();
    };
}

// from — 'section' или 'keeper': сторож не перебивает раздел, пока тот считает.
// null — числа нет (обработка не открыта): бейдж прячется, как при нуле.
export function publishWaiting(value, from = 'section', account = 'op') {
    if (from === 'keeper' && (claims.get(account) || 0) > 0) return;
    const next = Number.isFinite(value) && value > 0 ? Math.floor(value) : 0;
    if (next === (counts.get(account) || 0)) return;
    counts.set(account, next);
    emit();
}

export const sectionCountsWaiting = (account = 'op') => (claims.get(account) || 0) > 0;
export const currentWaiting = (account = 'op') => counts.get(account) || 0;

export const useChatWaitingCount = (account = 'op') => {
    const read = () => currentWaiting(account);
    return useSyncExternalStore(subscribe, read, read);
};
export const useSectionCountsWaiting = (account = 'op') => {
    const read = () => sectionCountsWaiting(account);
    return useSyncExternalStore(subscribe, read, read);
};

// В боковой панели — не больше одной цифры: дальше «9+».
export const waitingBadgeLabel = (value) => (value > 9 ? '9+' : String(value));

// Для тестов и смены учётки: всё с нуля.
export function resetWaiting() {
    counts.clear();
    claims.clear();
    emit();
}
