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

/*
 * ОП и чат-менеджеры СЗоВ (владелец 07.12.2026: «разделение ОП и чат менеджеров СЗоВ, чтобы
 * сейчас отображались только чаты чат менеджеров СЗоВ» — у СВ СЗоВ). Какие направления
 * человеку открыты, решает сервер (флаг профиля syntony_inbox_directions: СЗоВ — отделу СЗоВ,
 * ОП — отделу продаж, оба — супер-админу); при двух выбор — подменю пункта сайдбара, и он
 * помнится в этом браузере у каждой учётки.
 */
export const DIRECTIONS = Object.freeze([
    { key: 'op', label: 'ОП', title: 'Чаты отдела продаж' },
    { key: 'szov', label: 'СЗоВ', title: 'Чаты чат-менеджеров СЗоВ' },
]);

export const directionLabel = (key) => DIRECTIONS.find((item) => item.key === key)?.label || '';

/* Направления из профиля — только знакомые, в порядке DIRECTIONS; нет флага — пусто. */
export const cleanDirections = (value) => (Array.isArray(value)
    ? DIRECTIONS.map((item) => item.key).filter((key) => value.includes(key)) : []);

export const pickDirection = (allowed, stored) => (
    allowed.includes(stored) ? stored : (allowed[0] || ''));

export const directionKey = (userId) => `syntony-inbox-direction:${userId ?? 'anon'}`;

export const readDirection = (userId, storage = globalThis.localStorage) => {
    try {
        return storage?.getItem(directionKey(userId)) || '';
    } catch (error) {
        return '';
    }
};

export const writeDirection = (userId, direction, storage = globalThis.localStorage) => {
    try {
        storage?.setItem(directionKey(userId), direction);
    } catch (error) {
        // Без хранилища выбор держится до перезагрузки.
    }
};

/* Отметка «уведомления просмотрены» — у каждой учётки своя, в этом браузере, и у каждого
   направления своя: уведомления у ОП и СЗоВ разные. Отметка до разделения — общая, её
   направление берёт, пока своей нет. */
export const seenKey = (userId, direction = '') => `syntony-inbox-seen:${userId ?? 'anon'}${direction ? `:${direction}` : ''}`;

export const readSeen = (userId, storage = globalThis.localStorage, direction = '') => {
    try {
        const value = storage?.getItem(seenKey(userId, direction))
            || (direction ? storage?.getItem(seenKey(userId)) : '');
        return value && !Number.isNaN(Date.parse(value)) ? value : '';
    } catch (error) {
        return '';
    }
};

export const writeSeen = (userId, iso, storage = globalThis.localStorage, direction = '') => {
    try {
        storage?.setItem(seenKey(userId, direction), iso);
    } catch (error) {
        // Приватный режим без хранилища: счётчик просто не запомнит отметку.
    }
};

/* Адрес списка: вкладка, направление, фильтры, поиск, отметка «просмотрено»; filters=1 —
   подписи фильтров. Направление не знаем (сервер ещё до разделения) — его нет в адресе. */
export const listQuery = ({ tab, direction, park, operator, search, seen, withFilters }) => {
    const params = new URLSearchParams();
    params.set('tab', cleanTab(tab));
    if (direction) params.set('direction', direction);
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

/*
 * Лента переписки в виде «Архивных чатов» (SyntonyThread.jsx; владелец 07.12.2026: «сделай чат
 * в таком стиле»). Сообщения приходят формой общей ленты портала (syntony_chats/thread.py):
 * from_client — водитель слева; to_client — сотрудник справа, author — его имя; autoreply —
 * ИИ-агент (label) и прочая автоматика, тоже справа; system — строка по центру.
 */

const MONTHS = Object.freeze(['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа',
    'сентября', 'октября', 'ноября', 'декабря']);

/* Плашка дня — как в «Архивных чатах»: «7 декабря 2026 г.». Время ленты — стенные часы Алматы. */
export const dayLabel = (iso) => {
    const at = parseLocal(iso);
    return at ? `${at.d} ${MONTHS[at.m - 1]} ${at.y} г.` : '';
};

const DELIVERY = new Set(['sent', 'delivered', 'read', 'failed', 'unknown']);

/* Статус доставки Syntony → значок в пузыре (MessageDeliveryStatus «Архивных чатов»).
   pending Syntony — одна серая галочка «Отправляется»: подпись «Принято Wazzup» была бы неправдой. */
export const deliveryStatus = (status) => {
    const value = String(status ?? '').toLowerCase();
    if (value === 'pending') return 'queued';
    return DELIVERY.has(value) ? value : null;
};

export const AUTO_AUTHOR = 'Автоответ';
// Отметка недоставки от сервера (syntony_inbox/routes.py): id «failed-<id сообщения>».
const FAILED_PREFIX = 'failed-';

/* Сообщения → строки ленты: { kind: 'day' | 'system' | 'message', key, … }.
   Подпись над своим пузырём — у первого в серии того же автора (имя сотрудника, «ИИ-агент»);
   новый день и строка по центру серию прерывают. «Не доставлено» встаёт строкой под своим
   пузырём (failure), а не отдельной плашкой; нет пузыря в ленте — остаётся плашкой. */
export const threadItems = (messages) => {
    const list = (Array.isArray(messages) ? messages : []).filter(Boolean);
    const ids = new Set(list.filter((m) => m.type !== 'system').map((m) => String(m.id ?? '')));
    const failures = new Map();
    list.forEach((m) => {
        const id = String(m.id ?? '');
        const target = id.slice(FAILED_PREFIX.length);
        if (m.type === 'system' && id.startsWith(FAILED_PREFIX) && ids.has(target)) {
            failures.set(target, m.text || 'Не доставлено');
        }
    });
    const items = [];
    let lastDay = '';
    let previous = null;
    list.forEach((m, index) => {
        const id = String(m.id ?? '');
        if (m.type === 'system' && id.startsWith(FAILED_PREFIX) && failures.has(id.slice(FAILED_PREFIX.length))) return;
        const at = parseLocal(m.created);
        const day = at ? `${at.y}-${pad(at.m)}-${pad(at.d)}` : '';
        if (day && day !== lastDay) {
            items.push({ kind: 'day', key: `day-${day}`, label: dayLabel(m.created) });
            lastDay = day;
            previous = null;
        }
        const time = clockTime(m.created);
        if (m.type === 'system') {
            items.push({ kind: 'system', key: `system-${id || index}`, text: m.text || 'Системное сообщение', time });
            previous = null;
            return;
        }
        const out = m.type !== 'from_client';
        const auto = out && m.type !== 'to_client';
        const author = auto ? (String(m.label || '').trim() || AUTO_AUTHOR)
            : out ? (String(m.author || '').trim() || null) : null;
        const item = {
            kind: 'message',
            key: id || `message-${index}`,
            id,
            out,
            auto,
            author,
            showAuthor: Boolean(out && author) && !(previous && previous.out && previous.author === author),
            text: m.text || '',
            time,
            created: m.created || '',
            status: out ? deliveryStatus(m.status) : null,
            photo: m.photo || null,
            video: m.video || null,
            audio: m.audio || null,
            pdf: m.pdf || null,
            attachments: (Array.isArray(m.attachments) ? m.attachments : []).filter((att) => att && att.link),
            failure: failures.get(id) || '',
        };
        items.push(item);
        previous = item;
    });
    return items;
};

/*
 * Статус чат-менеджера на кнопке слева вверху раздела (владелец 08.12.2026: «он будет в левом
 * верхнем углу на сайте, а не в окне Syntony»). Ставится в iCORE и уходит в Syntony
 * (syntony_inbox/status.py); сервер отдаёт последний поставленный здесь — с моментом и
 * прошедшими секундами. Поменяли статус в самом окне Syntony позже — показываем тот: его приносит
 * список (me.status: ключ и «с какого момента», стенные часы Алматы).
 */
const minutesOf = (iso) => {
    const at = parseLocal(iso);
    return at ? Date.UTC(at.y, at.m - 1, at.d, at.hh, at.mm) / 60000 : null;
};

export const shiftView = ({ ours = null, syntony = null, syntonyAt = '', statuses = [] } = {}) => {
    const known = (key) => statuses.find((item) => item.key === key);
    let fromSyntony = null;
    if (syntony && syntony.key && syntony.since) {
        const start = minutesOf(syntony.since);
        const now = minutesOf(syntonyAt);
        fromSyntony = {
            key: syntony.key,
            label: known(syntony.key)?.label || syntony.label || syntony.key,
            tone: known(syntony.key)?.tone || 'other',
            since: syntony.since,
            elapsedSeconds: start !== null && now !== null ? Math.max(0, (now - start) * 60) : null,
            fromSyntony: true,
        };
    }
    if (ours && (!fromSyntony || String(ours.since || '') >= String(fromSyntony.since))) return ours;
    return fromSyntony || ours || null;
};

/* На смене — есть статус и он не «Не в сети». */
export const onShift = (current, offlineKey = 'offline') => Boolean(current && current.key && current.key !== offlineKey);
