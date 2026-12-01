import { normalizeRole } from '../../utils/roles.js';

/* Архив Chat2Desk в «Чатах ОП» — чистые функции вида (C2dArchiveView.jsx).
 * Сервер — c2d_archive/ (/api/c2d_archive/*): время в ответах уже местное (Алматы)
 * без пояса, поэтому здесь его только режем, а не переводим. */

const MONTHS_GENITIVE = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа',
    'сентября', 'октября', 'ноября', 'декабря'];
const MONTHS_SHORT = ['янв.', 'февр.', 'мар.', 'апр.', 'мая', 'июн.', 'июл.', 'авг.', 'сент.', 'окт.',
    'нояб.', 'дек.'];
const MONTHS_NOMINATIVE = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь', 'Июль', 'Август',
    'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'];

export const SERVICE_KINDS = new Set(['system', 'autoreply', 'survey']);
export const SERVICE_LABELS = { autoreply: 'Автоответ', survey: 'Опрос оценки', system: '' };

const parts = (iso) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}):(\d{2}))?/.exec(String(iso || ''));
    if (!match) return null;
    return { y: Number(match[1]), m: Number(match[2]), d: Number(match[3]), hh: match[4] || '00', mm: match[5] || '00' };
};

export const timeLabel = (iso) => {
    const p = parts(iso);
    return p ? `${p.hh}:${p.mm}` : '';
};

export const dayKey = (iso) => String(iso || '').slice(0, 10);

export const dayLabel = (iso) => {
    const p = parts(iso);
    return p ? `${p.d} ${MONTHS_GENITIVE[p.m - 1]} ${p.y}` : '';
};

/** «17 нояб. 14:05» — строка списка; год у архива один, он виден в периоде. */
export const listDate = (iso) => {
    const p = parts(iso);
    return p ? `${p.d} ${MONTHS_SHORT[p.m - 1]} ${p.hh}:${p.mm}` : '';
};

/** Номер одной строкой цифр, как в Chat2Desk («77001234567»): без пробелов его удобно
 *  копировать в поиск (владелец 01.12.2026: «пробелы лишние и для поиска неудобные»). */
export const formatPhone = (digits) => String(digits || '').replace(/\D/g, '');

/** Имя из мессенджера бывает одним эмодзи или точкой — тогда заголовок чата номер. */
export const meaningfulName = (name) => (/[\p{L}\p{N}]/u.test(String(name || '')) ? String(name).trim() : '');

export const chatTitle = (chat) => (meaningfulName(chat?.driver_name) || formatPhone(chat?.phone)
    || chat?.driver_name || 'Водитель без имени');

export const initials = (name) => {
    const words = String(name || '').replace(/[^\p{L}\s]/gu, ' ').trim().split(/\s+/).filter(Boolean);
    if (!words.length) return '';
    return (words[0][0] + (words[1]?.[0] || '')).toUpperCase();
};

/** Секунды → «47 с», «13 мин 47 с», «2 ч 05 мин». */
export const durationLabel = (seconds) => {
    if (seconds === null || seconds === undefined || seconds === '') return '';
    const total = Math.round(Number(seconds));
    if (!Number.isFinite(total) || total < 0) return '';
    if (total < 60) return `${total} с`;
    const minutes = Math.floor(total / 60);
    if (minutes < 60) return `${minutes} мин${total % 60 ? ` ${total % 60} с` : ''}`;
    return `${Math.floor(minutes / 60)} ч ${String(minutes % 60).padStart(2, '0')} мин`;
};

/** Лента: разделитель дня + сообщения; имя оператора — над первым его сообщением подряд. */
export const buildThread = (messages) => {
    const items = [];
    let day = null;
    let lastAuthor = null;
    for (const message of messages || []) {
        const key = dayKey(message.at);
        if (key && key !== day) {
            day = key;
            lastAuthor = null;
            items.push({ type: 'day', key: `day-${key}`, label: dayLabel(message.at) });
        }
        const service = SERVICE_KINDS.has(message.kind);
        const author = message.kind === 'to_client' || message.kind === 'comment'
            ? `${message.kind}:${message.who || ''}` : (service ? lastAuthor : null);
        items.push({
            type: 'message', key: `m-${message.id}`, message, service,
            showAuthor: !service && author !== null && author !== lastAuthor,
        });
        if (!service) lastAuthor = author;
    }
    return items;
};

/** Фото чата по порядку — для листания в просмотре. */
export const chatPhotos = (messages) => (messages || []).flatMap((message) => (message.files || [])
    .filter((file) => file.kind === 'photo' && file.url)
    .map((file) => ({ url: file.url, messageId: message.id, at: message.at })));

/** Пресеты периода: весь архив и каждый его месяц. */
export const periodPresets = (from, to) => {
    const presets = [{ label: 'Всё', range: () => ({ from: '', to: '' }) }];
    const start = parts(from);
    const end = parts(to);
    if (!start || !end) return presets;
    for (let y = start.y, m = start.m; y < end.y || (y === end.y && m <= end.m);) {
        const first = `${y}-${String(m).padStart(2, '0')}-01`;
        const lastDay = new Date(y, m, 0).getDate();
        const last = `${y}-${String(m).padStart(2, '0')}-${String(lastDay).padStart(2, '0')}`;
        presets.push({
            label: MONTHS_NOMINATIVE[m - 1],
            range: () => ({ from: first < from ? from : first, to: last > to ? to : last }),
        });
        m += 1;
        if (m > 12) { m = 1; y += 1; }
    }
    return presets;
};

/** «12 345 чатов» — склонение по последним цифрам. */
export const plural = (count, one, few, many) => {
    const n = Math.abs(Number(count)) % 100;
    const last = n % 10;
    const word = n > 10 && n < 20 ? many : last === 1 ? one : last >= 2 && last <= 4 ? few : many;
    return `${Number(count).toLocaleString('ru-RU')} ${word}`;
};

/* ── Список чатов: состояние постраничной загрузки ──────────────────────────
 * Каждая смена поиска или фильтров — новый запрос со своим номером (reset): ответы
 * прежних запросов и страницы со старым курсором отбрасываются, а не дописываются
 * в новый список. Упавшая подгрузка страницы ставит more='error' — автоподгрузка
 * останавливается до «Повторить», иначе метка внизу списка дёргала бы сервер без
 * конца. */
export const LIST_INITIAL = { request: 0, items: null, next: null, total: null, error: '', more: 'idle', facets: null };

export function listReducer(state, action) {
    // Числа у фильтров остаются прежними, пока грузится новый список, — без мигания.
    if (action.type === 'reset') return { ...LIST_INITIAL, request: action.request, facets: state.facets };
    if (action.request !== state.request) return state;
    switch (action.type) {
    case 'page':
        return { ...state, items: action.items || [], next: action.next || null,
            total: action.total ?? null, error: '', more: 'idle', facets: action.facets || state.facets };
    case 'pageError':
        return { ...state, items: [], next: null, total: null, error: action.error, more: 'idle' };
    case 'moreStart':
        if (!state.next || state.items === null || state.more === 'loading') return state;
        return { ...state, more: 'loading' };
    case 'more': {
        if (action.cursor !== state.next) return state;
        const seen = new Set((state.items || []).map((item) => item.id));
        const fresh = (action.items || []).filter((item) => !seen.has(item.id));
        return { ...state, items: [...(state.items || []), ...fresh], next: action.next || null, more: 'idle' };
    }
    case 'moreError':
        return state.more === 'loading' ? { ...state, more: 'error' } : state;
    default:
        return state;
    }
}

/** Метка автоподгрузки нужна, когда есть следующая страница и последняя не упала. */
export const wantsMore = (state) => Boolean(state.items && state.next && state.more === 'idle');

/* ── Диалог Chat2Desk ────────────────────────────────────────────────────────
 * Диалог — вся история водителя в одном канале: обращения идут по порядку, между
 * ними — полосы «Обращение начато / завершено», как в самом Chat2Desk. */

/** «17.11.26 18:01» — время строки списка диалогов. */
export const listStamp = (iso) => {
    const p = parts(iso);
    return p ? `${String(p.d).padStart(2, '0')}.${String(p.m).padStart(2, '0')}.${String(p.y).slice(2)} ${p.hh}:${p.mm}` : '';
};

/** Мессенджер по transport Chat2Desk: wa_dialog, whatsapp, wa_gupshup — WhatsApp; tg_* — Telegram. */
export const messengerOf = (transport) => {
    const value = String(transport || '').toLowerCase();
    if (value.startsWith('tg') || value.includes('telegram')) return 'telegram';
    if (value.startsWith('wa') || value.includes('whatsapp')) return 'whatsapp';
    return value ? 'other' : null;
};

/** Лента диалога: [{type: 'day' | 'start' | 'message' | 'end', key, …}]. Отметки без
 *  обращения (например «Новый оператор чата») стоят на своём месте по времени. */
export function buildDialogThread(messages, requests) {
    const list = messages || [];
    const byChat = new Map((requests || []).map((request) => [request.chat_id, request]));
    const lastIndex = new Map();
    list.forEach((message, index) => { if (byChat.has(message.chat_id)) lastIndex.set(message.chat_id, index); });
    const started = new Set();
    const items = [];
    let day = null;
    list.forEach((message, index) => {
        const key = dayKey(message.at);
        if (key && key !== day) {
            day = key;
            items.push({ type: 'day', key: `day-${key}-${index}`, label: dayLabel(message.at) });
        }
        const request = byChat.get(message.chat_id);
        if (request && !started.has(message.chat_id)) {
            started.add(message.chat_id);
            items.push({ type: 'start', key: `start-${message.chat_id}`, request });
        }
        items.push({ type: 'message', key: `m-${message.chat_id}-${message.id}`, message });
        if (request && lastIndex.get(message.chat_id) === index) {
            items.push({ type: 'end', key: `end-${message.chat_id}`, request });
        }
    });
    return items;
}

/** Подпись в подвале пузыря: кто написал (оператор, автоответ, опрос, заметка). */
export const authorNote = (message) => {
    if (message.kind === 'autoreply') return 'Автоответ';
    if (message.kind === 'survey') return message.direction === 'in' ? '' : 'Опрос оценки';
    if (message.kind === 'comment') return `Комментарий${message.who ? ` · ${message.who}` : ''}`;
    return message.direction === 'out' ? (message.who || '') : '';
};

/** Значок файла в пузыре: расширение прописными (как «JPG» у Chat2Desk). */
export const fileBadge = (name) => {
    const ext = String(name || '').split('.').pop();
    return ext && ext !== name ? ext.slice(0, 4).toUpperCase() : 'FILE';
};

/* ── Поиск: найденное — на виду ──────────────────────────────────────────────
 * Слова — как на сервере (c2d_archive/store.search_words): буквы и цифры, регистр
 * сложен, «ё» — «е», слово сообщения совпадает, если начинается с искомого. */
const WORD_RE = /[\p{L}\p{N}]+/gu;
const fold = (text) => String(text || '').toLowerCase().replace(/ё/g, 'е');

export const searchWords = (query) => [...new Set((fold(query).match(WORD_RE) || []).map((word) => word.slice(0, 40)))]
    .slice(0, 8);

/** [[начало, конец]] искомых слов в тексте — для подсветки. */
export function highlightRanges(text, words) {
    const source = String(text || '');
    const folded = fold(source);
    // Смена длины при сложении регистра (редкие символы) сбила бы позиции — тогда без подсветки.
    if (!words?.length || folded.length !== source.length) return [];
    const longestFirst = [...words].sort((a, b) => b.length - a.length);
    const ranges = [];
    for (const match of folded.matchAll(WORD_RE)) {
        const word = longestFirst.find((candidate) => match[0].startsWith(candidate));
        if (word) ranges.push([match.index, match.index + word.length]);
    }
    return ranges;
}

/** Текст кусками [{text, mark}] по диапазонам подсветки. */
export function splitByRanges(text, ranges) {
    const source = String(text || '');
    if (!ranges?.length) return source ? [{ text: source, mark: false }] : [];
    const parts = [];
    let cursor = 0;
    for (const [start, end] of ranges) {
        if (start > cursor) parts.push({ text: source.slice(cursor, start), mark: false });
        parts.push({ text: source.slice(start, end), mark: true });
        cursor = end;
    }
    if (cursor < source.length) parts.push({ text: source.slice(cursor), mark: false });
    return parts;
}

const hasWords = (text, words, every) => {
    const tokens = fold(text).match(WORD_RE) || [];
    const test = (word) => tokens.some((token) => token.startsWith(word));
    return every ? words.every(test) : words.some(test);
};

/** id сообщений диалога с найденным: где есть все слова, а если таких нет — хоть одно. */
export function findMatches(messages, words) {
    if (!words?.length) return [];
    const withText = (messages || []).filter((message) => message.text);
    const all = withText.filter((message) => hasWords(message.text, words, true));
    return (all.length ? all : withText.filter((message) => hasWords(message.text, words, false)))
        .map((message) => message.id);
}

/** Подпись быстрого периода: «Сентябрь» по ключу месяца «2026-09». */
export const monthName = (key) => {
    const p = parts(`${key}-01`);
    return p ? MONTHS_NOMINATIVE[p.m - 1] : key;
};

/** Границы месяца в пределах архива: {from, to} в ГГГГ-ММ-ДД. */
export const monthRange = (key, archiveFrom, archiveTo) => {
    const p = parts(`${key}-01`);
    if (!p) return { from: '', to: '' };
    const last = new Date(p.y, p.m, 0).getDate();
    const from = `${key}-01`;
    const to = `${key}-${String(last).padStart(2, '0')}`;
    return { from: archiveFrom && from < archiveFrom ? archiveFrom : from, to: archiveTo && to > archiveTo ? archiveTo : to };
};

/* ── Доступ ──────────────────────────────────────────────────────────────────
 * Архив открыт супер-админам и поимённо id 1 — Омарова Ару, глава СЗоВ (владелец 01.12.2026:
 * «сделай чтобы доступы были у Ару Омаровой и у суперадминов»). Та же граница на сервере —
 * READER_USER_IDS в c2d_archive/access.py; тест сверяет списки. */
export const C2D_ARCHIVE_USER_IDS = new Set([1]);

export const canReadC2dArchive = (user) => normalizeRole(user?.role) === 'super_admin'
    || C2D_ARCHIVE_USER_IDS.has(Number(user?.id));
