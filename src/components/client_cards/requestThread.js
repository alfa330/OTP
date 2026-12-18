/* Переписка запроса — чистая логика без React (владелец, 18.12.2026: «фотки… чтобы они были видны без самого
 * нажатия дополнительного, при нажатии открывается модальное окно»; «внутренний комментарий как в чат2деск»).
 *
 * threadItems — строки нити в том виде, в каком их рисует экран: служебная строка истории, внутренний
 * комментарий, сообщение и альбом — несколько фото, которые один автор прислал подряд (как в «Сообщениях»
 * iOS: три скриншота — одна плашка с сеткой, а не три плашки с именами файлов).
 * threadPhotos — все фото нити по порядку: просмотр листает их стрелками.
 * fitPhoto — размер превью одного фото по его сторонам: место под фото держится до загрузки, переписка не прыгает.
 */

export const MESSAGE_NOTE = 'note';
const LINE_DIRECTIONS = new Set(['stage', 'event']);
// Фото одного автора с паузой не больше этой — один альбом.
export const ALBUM_GAP_MS = 2 * 60 * 1000;

export const isPhotoMessage = (message) => message?.file?.kind === 'photo';
const photoOnly = (message) => isPhotoMessage(message) && !String(message.body || '').trim()
    && !message.reply_to_tg_message_id;
const authorKey = (message) => [message.direction, message.author_user_id ?? '', message.tg_from_id ?? '',
    message.author_name ?? ''].join('|');
const timeOf = (message) => {
    const value = Date.parse(message?.created_at || '');
    return Number.isFinite(value) ? value : 0;
};

/** [{type: 'line' | 'note' | 'message' | 'album', key, message, messages?}] — по порядку нити. */
export const threadItems = (messages = []) => {
    const items = [];
    (messages || []).forEach((message) => {
        if (LINE_DIRECTIONS.has(message.direction)) {
            items.push({ type: 'line', key: `m${message.id}`, message });
            return;
        }
        if (message.direction === MESSAGE_NOTE) {
            items.push({ type: 'note', key: `m${message.id}`, message });
            return;
        }
        const last = items[items.length - 1];
        if (photoOnly(message) && last && (last.type === 'album' || (last.type === 'message' && photoOnly(last.message)))
            && authorKey(last.message) === authorKey(message)
            && timeOf(message) - timeOf(last.messages ? last.messages[last.messages.length - 1] : last.message) <= ALBUM_GAP_MS) {
            if (last.type === 'message') {
                items[items.length - 1] = { type: 'album', key: last.key, message: last.message, messages: [last.message, message] };
            } else {
                last.messages.push(message);
            }
            return;
        }
        items.push({ type: 'message', key: `m${message.id}`, message });
    });
    return items;
};

/** Фото нити по порядку — для листания в просмотре. */
export const threadPhotos = (messages = []) => (messages || []).filter(isPhotoMessage);

/** Размер превью фото: вписать width×height в maxWidth×maxHeight, не увеличивая. Без размеров — 4:3. */
export const fitPhoto = (width, height, maxWidth = 280, maxHeight = 240) => {
    const w = Number(width) > 0 ? Number(width) : 4;
    const h = Number(height) > 0 ? Number(height) : 3;
    const known = Number(width) > 0 && Number(height) > 0;
    const scale = Math.min(maxWidth / w, maxHeight / h, known ? 1 : Infinity);
    return { width: Math.max(1, Math.round(w * scale)), height: Math.max(1, Math.round(h * scale)) };
};

/** Колонки сетки альбома: два фото — по два в ряд, три — три в ряд, четыре — 2×2, больше — по три. */
export const albumColumns = (count) => (count <= 1 ? 1 : count === 2 || count === 4 ? 2 : 3);

const MONTHS = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября',
    'ноября', 'декабря'];
const dayOf = (message) => String(message?.created_at || '').slice(0, 10);
const shiftDay = (iso, days) => {
    const [year, month, day] = String(iso).split('-').map(Number);
    const date = new Date(Date.UTC(year, month - 1, day + days));
    return date.toISOString().slice(0, 10);
};

/** Подпись дня в переписке, как в чатах ChatApp: «Сегодня», «Вчера», «16 декабря», в прошлом году — с годом. */
export const dayLabel = (iso, todayIso) => {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(String(iso || ''))) return '';
    if (iso === todayIso) return 'Сегодня';
    if (iso === shiftDay(todayIso, -1)) return 'Вчера';
    const [year, month, day] = iso.split('-').map(Number);
    return `${day} ${MONTHS[month - 1]}${String(year) === String(todayIso).slice(0, 4) ? '' : ` ${year}`}`;
};

/** Строки нити с разделителями дней и пометкой, показывать ли автора над плашкой: имя — один раз на серию
 *  сообщений одного автора подряд (как в ChatApp), заново — после смены автора, строки истории или дня. */
export const threadWithDays = (items, todayIso) => {
    const result = [];
    let day = '';
    let previousAuthor = null;
    (items || []).forEach((item) => {
        const itemDay = dayOf(item.message);
        if (itemDay && itemDay !== day) {
            day = itemDay;
            previousAuthor = null;
            result.push({ type: 'day', key: `d${itemDay}`, label: dayLabel(itemDay, todayIso) });
        }
        if (item.type === 'message' || item.type === 'album') {
            const author = authorKey(item.message);
            result.push({ ...item, showAuthor: author !== previousAuthor });
            previousAuthor = author;
            return;
        }
        previousAuthor = null;
        result.push(item);
    });
    return result;
};
