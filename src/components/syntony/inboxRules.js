/*
 * «Чаты Syntony» своим экраном (IC-358) — чистая логика экрана, без React: вкладки, подписи,
 * время строк, ссылки на вложения, отметка «уведомления просмотрены».
 *
 * Вкладки и их порядок — как у оператора в Syntony (скриншот постановки): «ИИ ведёт»,
 * «У оператора», «Вернули ИИ», «Ждут ответа» первой строкой, «Мои», «Коллеги», «Завершены»
 * второй, и наша «Уведомления» (передачи от ИИ и ошибки доставки). Что в какой вкладке —
 * решает сервер (syntony_inbox/rules.py); экран только показывает.
 *
 * Цвет — только у того, что требует действия: «Ждут ответа» и новые «Уведомления» красным,
 * когда не ноль. Остальные числа нейтральные (правило владельца: шум — брак).
 *
 * Проверяется `node --test` (tests/syntony_inbox.test.mjs).
 */

export const TABS = Object.freeze([
    { key: 'ai', label: 'ИИ ведёт' },
    { key: 'operator', label: 'У оператора' },
    { key: 'returned', label: 'Вернули ИИ' },
    { key: 'waiting', label: 'Ждут ответа', alert: true },
    { key: 'mine', label: 'Мои' },
    { key: 'colleagues', label: 'Коллеги' },
    { key: 'closed', label: 'Завершены' },
    { key: 'notifications', label: 'Уведомления', alert: true },
]);

export const TAB_KEYS = Object.freeze(TABS.map((tab) => tab.key));
export const DEFAULT_TAB = 'ai';
export const NOTIFICATIONS_TAB = 'notifications';

export const POLL_MS = 15000;
export const SEARCH_DEBOUNCE_MS = 350;

const EMPTY_TEXTS = Object.freeze({
    ai: 'ИИ сейчас не ведёт ни одного чата',
    operator: 'У сотрудников сейчас нет чатов',
    returned: 'За сутки чаты ИИ не возвращали',
    waiting: 'Никто не ждёт ответа',
    mine: 'У вас нет чатов в работе',
    colleagues: 'У коллег нет чатов в работе',
    closed: 'Сегодня чаты ещё не завершали',
    notifications: 'Уведомлений за сутки нет',
});

export const emptyText = (tab, searching = false) => (
    searching ? 'В этой вкладке ничего не нашлось' : (EMPTY_TEXTS[tab] || 'Здесь пусто'));

export const cleanTab = (value) => (TAB_KEYS.includes(value) ? value : DEFAULT_TAB);

/* Число вкладки красным — только когда оно требует действия и не ноль. */
export const tabAlert = (tab, count) => Boolean(TABS.find((item) => item.key === tab)?.alert) && Number(count) > 0;

const pad = (value) => String(value).padStart(2, '0');

/* «2026-12-04T18:12:05» (стенные часы Алматы без пояса) → { y, m, d, hh, mm } или null. */
export const parseLocal = (iso) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(String(iso ?? ''));
    if (!match) return null;
    return { y: +match[1], m: +match[2], d: +match[3], hh: +match[4], mm: +match[5] };
};

const dayNumber = (parts) => Date.UTC(parts.y, parts.m - 1, parts.d) / 86400000;

/* Время строки списка: сегодня — «18:12», вчера — «вчера», раньше — «02.12».
   now — те же стенные часы Алматы (generated_at сервера), а не часы компьютера. */
export const listTime = (iso, nowIso) => {
    const at = parseLocal(iso);
    if (!at) return '';
    const now = parseLocal(nowIso);
    if (now) {
        const days = dayNumber(now) - dayNumber(at);
        if (days === 1) return 'вчера';
        if (days !== 0) return `${pad(at.d)}.${pad(at.m)}`;
    }
    return `${pad(at.hh)}:${pad(at.mm)}`;
};

export const clockTime = (iso) => {
    const at = parseLocal(iso);
    return at ? `${pad(at.hh)}:${pad(at.mm)}` : '';
};

/* Сколько человек в статусе: «12 мин», «1 ч 05 мин». */
export const sinceText = (iso, nowIso) => {
    const at = parseLocal(iso);
    const now = parseLocal(nowIso);
    if (!at || !now) return '';
    const minutes = Math.max(0, Math.round(
        (Date.UTC(now.y, now.m - 1, now.d, now.hh, now.mm) - Date.UTC(at.y, at.m - 1, at.d, at.hh, at.mm)) / 60000));
    if (minutes < 60) return `${minutes} мин`;
    const hours = Math.floor(minutes / 60);
    return `${hours} ч ${pad(minutes % 60)} мин`;
};

export const initials = (name) => {
    const words = String(name ?? '').replace(/[^\p{L}\p{N}\s]/gu, ' ').split(/\s+/).filter(Boolean);
    if (!words.length) return '?';
    const letters = words.length === 1 ? Array.from(words[0]).slice(0, 2) : [Array.from(words[0])[0], Array.from(words[1])[0]];
    return letters.join('').toUpperCase();
};

/* Номер Syntony (цифры целиком, 77001234567) → «+7 700 123 45 67». Чужой формат — как есть. */
export const phoneText = (value) => {
    const digits = String(value ?? '').replace(/\D/g, '');
    if (digits.length === 11 && (digits[0] === '7' || digits[0] === '8')) {
        return `+7 ${digits.slice(1, 4)} ${digits.slice(4, 7)} ${digits.slice(7, 9)} ${digits.slice(9)}`;
    }
    return digits ? `+${digits}` : '';
};

/* Кто ведёт чат — подпись под строкой списка. */
export const ownerLabel = (chat, myIds = []) => {
    if (!chat) return '';
    if (chat.status === 'closed') return chat.closed_reason ? `Завершён · ${chat.closed_reason}` : 'Завершён';
    if (chat.kind === 'user') {
        if (chat.operator_id && myIds.includes(chat.operator_id)) return 'Вы';
        return chat.operator || 'Сотрудник';
    }
    if (chat.handoff === 'open') return 'Ждёт оператора';
    return 'ИИ';
};

/* Тон точки статуса Syntony: онлайн — зелёный, закрытие чатов — янтарный, остальное — серый. */
export const statusTone = (key) => {
    if (key === 'available') return 'bg-emerald-500';
    if (key === 'busy') return 'bg-amber-400';
    if (!key) return 'bg-slate-300';
    return 'bg-slate-400';
};

/* Полоса состояния над перепиской: кто ведёт чат и что от оператора нужно. */
export const chatBanner = (card, myIds = []) => {
    if (!card) return null;
    if (card.status === 'closed') {
        return { tone: 'slate', text: card.closed_reason ? `Чат завершён — ${card.closed_reason}` : 'Чат завершён', action: false };
    }
    if (card.kind === 'user') {
        const mine = Boolean(card.operator_id) && myIds.includes(card.operator_id);
        return { tone: 'slate', text: mine ? 'Чат ведёте вы' : `Чат ведёт ${card.operator || 'сотрудник'}`, action: false };
    }
    if (card.handoff?.state === 'open') {
        return {
            tone: 'amber',
            text: card.handoff.reason ? `ИИ передал чат оператору — ${card.handoff.reason}` : 'ИИ передал чат оператору',
            summary: card.handoff.summary || '',
            action: true,
        };
    }
    return { tone: 'slate', text: 'Чат ведёт ИИ', action: true };
};

const MEDIA_PREFIX = '/api/syntony/inbox/media/';

function withBase(link, apiBaseUrl) {
    if (typeof link !== 'string' || !link.startsWith(MEDIA_PREFIX)) return link;
    return `${String(apiBaseUrl || '').replace(/\/+$/, '')}${link}`;
}

/* Ссылки на вложения приходят адресом нашей ручки — дописываем адрес API (сайт и API на
   разных адресах). Объекты не мутируем. */
export const absolutizeMessages = (messages, apiBaseUrl) => (messages || []).map((message) => {
    const next = { ...message };
    ['photo', 'video', 'audio', 'pdf'].forEach((field) => {
        if (next[field]) next[field] = withBase(next[field], apiBaseUrl);
    });
    if (Array.isArray(next.attachments)) {
        next.attachments = next.attachments.map((att) => (att && att.link ? { ...att, link: withBase(att.link, apiBaseUrl) } : att));
    }
    return next;
});

/* Отметка «уведомления просмотрены» — у каждой учётки своя, в этом браузере. */
export const seenKey = (userId) => `syntony-inbox-seen:${userId ?? 'anon'}`;

export const readSeen = (userId, storage = globalThis.localStorage) => {
    try {
        const value = storage?.getItem(seenKey(userId));
        return value && !Number.isNaN(Date.parse(value)) ? value : '';
    } catch (error) {
        return '';
    }
};

export const writeSeen = (userId, iso, storage = globalThis.localStorage) => {
    try {
        storage?.setItem(seenKey(userId), iso);
    } catch (error) {
        // Приватный режим без хранилища: счётчик просто не запомнит отметку.
    }
};

/* Адрес списка: вкладка, фильтры, поиск, отметка «просмотрено»; filters=1 — подписи фильтров. */
export const listQuery = ({ tab, park, operator, search, seen, withFilters }) => {
    const params = new URLSearchParams();
    params.set('tab', cleanTab(tab));
    if (park) params.set('park', park);
    if (operator) params.set('operator', operator);
    const query = String(search ?? '').trim();
    if (query) params.set('q', query.slice(0, 100));
    if (seen) params.set('seen', seen);
    if (withFilters) params.set('filters', '1');
    return params.toString();
};

/* Номера для окна ответа: номер чата. Нет номера (OLX, чат приложения) — окно «Чаты» целиком. */
export const replyPhones = (card) => {
    const digits = String(card?.phone ?? '').replace(/\D/g, '');
    return digits.length >= 10 && digits.length <= 15 ? [digits] : [];
};
