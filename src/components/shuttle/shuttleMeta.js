/*
 * Чистые помощники раздела «Шаттл»: склонения, даты, группы выгрузок, имя
 * файла. Без React и без сети — их проверяет tests/shuttle_meta.test.mjs.
 */

export const plural = (n, one, few, many) => {
    const mod10 = Math.abs(n) % 10;
    const mod100 = Math.abs(n) % 100;
    if (mod10 === 1 && mod100 !== 11) return one;
    if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return few;
    return many;
};

/** «3 обращения», «1 обращение», «11 обращений». */
export const ticketsLabel = (n) => `${n} ${plural(n, 'обращение', 'обращения', 'обращений')}`;

/** «2026-12-15T16:40:00» → «15.12.2026, 16:40». Время сервер отдаёт уже по
 *  Алматы и без пояса — переводить нечего, только переставить. */
export const fmtStamp = (value) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(String(value || ''));
    if (!match) return '';
    return `${match[3]}.${match[2]}.${match[1]}, ${match[4]}:${match[5]}`;
};

/** Короткая отметка для строки списка: сегодня — только время, этот год —
 *  без года. Полная — во всплывающей подсказке. */
export const fmtShort = (value, now = new Date()) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(String(value || ''));
    if (!match) return '';
    const [, year, month, day, hour, minute] = match;
    const sameDay = Number(year) === now.getFullYear() && Number(month) === now.getMonth() + 1
        && Number(day) === now.getDate();
    if (sameDay) return `сегодня, ${hour}:${minute}`;
    if (Number(year) === now.getFullYear()) return `${day}.${month}, ${hour}:${minute}`;
    return `${day}.${month}.${year}, ${hour}:${minute}`;
};

/** driver_id в строке: начало и конец, середина — многоточием. Целиком — в
 *  подсказке и в буфере обмена. */
export const shortDriverId = (value) => {
    const text = String(value || '');
    return text.length > 14 ? `${text.slice(0, 6)}…${text.slice(-4)}` : text;
};

/** Имя файла из Content-Disposition (filename*=UTF-8''…), иначе запасное. */
export const fileNameFromDisposition = (header, fallback) => {
    const text = String(header || '');
    const star = /filename\*\s*=\s*UTF-8''([^;]+)/i.exec(text);
    if (star) {
        try { return decodeURIComponent(star[1].trim().replace(/^"|"$/g, '')); } catch (error) { /* ниже */ }
    }
    const plain = /filename\s*=\s*"?([^";]+)"?/i.exec(text);
    return plain ? plain[1].trim() : fallback;
};

/** Ошибка запроса с responseType: 'blob' приходит Blob'ом — текст достаём сами. */
export const blobErrorOf = async (requestError, fallback) => {
    const data = requestError?.response?.data;
    if (data && typeof data.text === 'function') {
        try {
            return JSON.parse(await data.text())?.error || fallback;
        } catch (error) {
            return fallback;
        }
    }
    return requestError?.response?.data?.error || fallback;
};

/** Обработанные — группами по выгрузке, в том порядке, в каком пришли с сервера
 *  (он держит строки одной выгрузки подряд). Догруженная порция продолжает
 *  последнюю группу, а не открывает вторую с той же шапкой. */
export const groupByExport = (items) => {
    const groups = [];
    for (const item of items || []) {
        const last = groups[groups.length - 1];
        if (last && last.exportId === item.export_id) {
            last.items.push(item);
            continue;
        }
        groups.push({
            exportId: item.export_id,
            exportedAt: item.exported_at,
            exportedBy: item.exported_by_name || '',
            count: Number(item.export_count) || 0,
            items: [item],
        });
    }
    return groups;
};

/** Подпись группы: «сегодня, 17:17 · Супервайзерова Светлана · 7 обращений». */
export const exportCaption = (group, now = new Date()) => [
    fmtShort(group.exportedAt, now),
    group.exportedBy,
    group.count ? ticketsLabel(group.count) : '',
].filter(Boolean).join(' · ');
