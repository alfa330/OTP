// Шаблоны поставщика: WABA Wazzup («Верификаторы») и одобренные шаблоны линии ChatApp («Чаты Тез»).
const VENDOR_SOURCES = new Set(['wazzup', 'chatapp']);

export function prepareTemplate(item, values = {}) {
    if (!VENDOR_SOURCES.has(item.source) || item.kind === 'text') return { text: item.text, preview: '' };
    if (!item.supported || !item.templateCode) throw new Error(item.unsupportedReason || 'Этот шаблон пока не поддерживается');
    let text = item.templateCode;
    let preview = item.text;
    for (const key of item.variables || []) {
        const value = String(values[key] || '').trim();
        if (!value || /[\[\]\r\n]/.test(value)) throw new Error('Заполните переменные без квадратных скобок и переноса строки');
        text = text.split(`[[${key}]]`).join(`[[${value}]]`);
        const number = key.match(/bodyVar(\d+)/)?.[1];
        if (number) preview = preview.split(`{{${number}}}`).join(value);
    }
    return { text, preview: preview || item.title };
}

/* Знак в начале поля, который открывает окно шаблонов: «/» — везде, «-» — ещё и в «Чатах Тез»
   (владелец 18.12.2026: «использование шаблонов через -»; «/» в русской раскладке — через Shift,
   «-» под рукой в любой). → { char, search } — знак и поиск после него; null — поле окно не вызывает
   (знака в начале нет или текст уже в несколько строк). */
const TRIGGERS = Object.freeze({ tez: '-/' });

export function templateTrigger(text, account = 'op') {
    if (typeof text !== 'string' || !text || text.includes('\n')) return null;
    const char = text[0];
    return (TRIGGERS[account] || '/').includes(char) ? { char, search: text.slice(1) } : null;
}

export const templateTriggerHint = (account = 'op') => account === 'tez' ? '«-» или «/»' : '/';

/* Поиск шаблона: каждое слово запроса — начало какого-нибудь слова названия или раздела, регистр
   и «ё» не важны. По началу слова, а не по куску внутри: «- да» не должно найти «Передано…» —
   иначе Enter вставил бы шаблон вместо обычного сообщения, начатого с «-». */
const words = (value) => String(value || '').toLowerCase().replace(/ё/g, 'е').split(/[^\p{L}\p{N}]+/u).filter(Boolean);

export function templateMatches(item, query) {
    const wanted = words(query);
    if (!wanted.length) return true;
    const known = words(`${item.group || ''} ${item.title || ''}`);
    return wanted.every((part) => known.some((word) => word.startsWith(part)));
}
