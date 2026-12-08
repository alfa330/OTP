/*
 * Якорь заголовка статьи вики — то, на что ведёт ссылка «на заголовок».
 *
 * Владелец 08.12.2026: «ссылка на определённый заголовок в разделе вики, как в
 * гугл доксах — чтобы можно было указывать ссылку на заголовок другой статьи».
 *
 * Как в Google Docs: у заголовка ПОСТОЯННЫЙ якорь (у них #heading=h.4f8k2), он
 * живёт в самом тексте статьи (<h2 id="h-1x9k3">) и переживает переименование
 * заголовка — ссылки, разосланные вчера, не ломаются от правки текста сегодня.
 * Ссылка: ?view=wiki&article=<слаг>&heading=<якорь> (articleLink.js).
 *
 * Откуда якорь у заголовка, которому его ещё не дали. Статьи до этой правки (и
 * всё, что пишется мимо редактора: импорт, помощник, откат версии) заголовки
 * без id. Им якорь ВЫВОДИТСЯ из текста — коротким хешем, одинаково на витрине,
 * в окне выбора ссылки и в редакторе. Редактор при сохранении записывает в тело
 * тот же самый выведенный якорь, поэтому ссылка, поставленная на заголовок ДО
 * первого сохранения статьи, продолжает вести на него и ПОСЛЕ — а с этого
 * момента якорь уже постоянный и от текста не зависит.
 *
 * Правило — одно на три стороны, и расходиться им нельзя: витрина ищет
 * заголовок по якорю, который ей дал выбор ссылки, а редактор фиксирует тот,
 * что видела витрина. Поэтому всё правило здесь, а стороны дают только список
 * заголовков в порядке документа:
 *   * какие заголовки: h1–h4 (уровни редактора), с текстом, НЕ в ячейке
 *     таблицы — заголовок в ячейке это оформление ячейки, а не раздел статьи
 *     (так же его не берёт «Содержание»);
 *   * свой якорь у заголовка остаётся, если он годный и не занят заголовком
 *     ВЫШЕ; занятый или негодный — выводится из текста;
 *   * выведенный якорь не может отнять чужой: сначала резервируются все свои,
 *     потом раздаются выведенные (иначе скопированный выше заголовок с тем же
 *     текстом увёл бы якорь у оригинала, и ссылки на оригинал повели бы на копию).
 *
 * Модуль без импортов и без DOM в чистой части — правило проверяется в node
 * (tests/wiki_heading_anchor.test.mjs).
 */

/* Годный якорь: буквы любого алфавита, цифры, дефис, подчёркивание, точка и
   двоеточие — до 100 знаков. Широко намеренно: статьи, перенесённые из старой
   вики, могли прийти со своими id у заголовков, и на них уже могут вести
   ссылки внутри страницы. Пробелы, кавычки, '&', '#', '/' — нет: якорь уходит в
   адрес и в атрибут. */
export const normalizeHeadingId = (value) => {
    const id = String(value || '').trim();
    return /^[\p{L}\p{N}_.:-]{1,100}$/u.test(id) ? id : '';
};

/* Текст заголовка для хеша: регистр и пробелы не в счёт — «Тарифы  » и
   «тарифы» один и тот же раздел, а лишний пробел, попавший при наборе, не
   должен давать новый якорь. */
const foldHeadingText = (text) => String(text || '').replace(/\s+/g, ' ').trim().toLowerCase();

/* FNV-1a, 32 бита, по кодовым единицам UTF-16 — одинаково в любом браузере и в
   node, без Web Crypto (он асинхронный и не везде есть в http). Коллизия двух
   заголовков ОДНОЙ статьи — 1 к 4 млрд; на неё всё равно есть суффикс -2. */
const fnv1a = (text) => {
    let hash = 0x811c9dc5;
    for (let i = 0; i < text.length; i += 1) {
        hash ^= text.charCodeAt(i);
        hash = Math.imul(hash, 0x01000193);
    }
    return (hash >>> 0).toString(36);
};

/** Якорь, выведенный из текста заголовка: 'h-' + хеш. */
export const headingIdFromText = (text) => `h-${fnv1a(foldHeadingText(text))}`;

/** Якоря для заголовков статьи — в порядке документа.
 *
 * items: [{ id, text }] — свой id заголовка (может быть пустым) и его текст.
 * Возвращает массив якорей той же длины. Заголовки без текста сюда не
 * передают: у них нет ни пункта в «Содержании», ни якоря.
 */
export const assignHeadingIds = (items) => {
    const list = Array.isArray(items) ? items : [];
    const used = new Set();
    // Сначала — свои якоря: первый заголовок с данным id его и держит.
    const ids = list.map((item) => {
        const own = normalizeHeadingId(item?.id);
        if (!own || used.has(own)) return '';
        used.add(own);
        return own;
    });
    // Потом — выведенные, в обход занятых.
    return ids.map((own, index) => {
        if (own) return own;
        const base = headingIdFromText(list[index]?.text);
        let next = base;
        for (let n = 2; used.has(next); n += 1) next = `${base}-${n}`;
        used.add(next);
        return next;
    });
};

/* Какие заголовки получают якорь. h1–h4 — уровни редактора
   (StarterKit heading.levels); «Содержание» из них показывает h1–h3. */
export const ANCHOR_HEADING_SELECTOR = 'h1, h2, h3, h4';
const ANCHOR_LEVELS = new Set([1, 2, 3, 4]);

/** Заголовки готового DOM статьи с якорями: [{ node, id, text, level }].
 *
 * Узлам id НЕ ставит — это делает вызывающий (витрине надо, окну выбора ссылки
 * нет: оно разбирает чужую статью в отсоединённом документе).
 */
export const collectAnchorHeadings = (root) => {
    if (!root || typeof root.querySelectorAll !== 'function') return [];
    const found = [];
    root.querySelectorAll(ANCHOR_HEADING_SELECTOR).forEach((node) => {
        const text = String(node.textContent || '').trim();
        if (!text) return;
        if (node.closest && node.closest('td, th')) return;
        found.push({ node, text, level: Number(String(node.tagName || '').slice(1)) || 1 });
    });
    const ids = assignHeadingIds(found.map(({ node, text }) => ({
        id: node.getAttribute ? node.getAttribute('id') : '', text,
    })));
    return found.map((entry, index) => ({ ...entry, id: ids[index] }));
};

/** Якоря заголовков в документе редактора (ProseMirror) — ПЕРЕД сохранением.
 *
 * Возвращает правки [{ pos, id }] — каким заголовкам какой id записать
 * (null — снять: у пустого заголовка якоря нет, а старый id остался бы в
 * разметке дублем). Пусто — всё уже как надо. Сама транзакция — у редактора:
 * модуль не тянет за собой ProseMirror.
 *
 * Ячейки таблицы обходятся стороной — ровно как на витрине (td, th).
 */
export const headingIdEdits = (doc) => {
    if (!doc || typeof doc.descendants !== 'function') return [];
    const headings = [];
    const empty = [];
    doc.descendants((node, pos) => {
        const name = node?.type?.name;
        if (name === 'tableCell' || name === 'tableHeader') return false;
        if (name !== 'heading') return true;
        if (!ANCHOR_LEVELS.has(Number(node.attrs?.level))) return false;
        const text = String(node.textContent || '').trim();
        if (text) headings.push({ pos, node, text });
        else if (node.attrs?.id) empty.push(pos);
        return false;
    });
    const ids = assignHeadingIds(headings.map(({ node, text }) => ({ id: node.attrs?.id, text })));
    const edits = [];
    headings.forEach(({ pos, node }, index) => {
        if ((node.attrs?.id || null) !== ids[index]) edits.push({ pos, id: ids[index] });
    });
    empty.forEach((pos) => edits.push({ pos, id: null }));
    return edits.sort((a, b) => a.pos - b.pos);
};
