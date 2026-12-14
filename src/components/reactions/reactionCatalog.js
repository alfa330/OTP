/*
 * Реакции «как в Telegram» (владелец 14.12.2026: «возможность как в телеграмме
 * ставить реакции … все реакции, которые можно ставить, и сделать их такими же
 * анимированными») — справочник и правила без React.
 *
 * Набор — стандартные реакции Telegram в порядке его панели, кроме 🖕.
 * Картинки и анимации — открытый набор Google Noto Emoji в public/reactions
 * (лицензии — public/reactions/LICENSE.txt); анимации Telegram — его
 * собственность, их здесь нет.
 *
 * Тот же список — на сервере, honor_board/reactions.py; tests/test_honor_board.py
 * сверяет их буквально. Правила — tests/reactions.test.mjs.
 */

/* code — имя картинки и анимации (кодовые точки через «_», как у Noto) и то,
   что хранит база; label — для читалки и подсказки в панели. */
export const REACTIONS = [
    { code: '1f44d', emoji: '👍', label: 'Нравится' },
    { code: '1f44e', emoji: '👎', label: 'Не нравится' },
    { code: '2764_fe0f', emoji: '❤️', label: 'Сердце' },
    { code: '1f525', emoji: '🔥', label: 'Огонь' },
    { code: '1f970', emoji: '🥰', label: 'Влюблённая улыбка' },
    { code: '1f44f', emoji: '👏', label: 'Аплодисменты' },
    { code: '1f601', emoji: '😁', label: 'Широкая улыбка' },
    { code: '1f914', emoji: '🤔', label: 'Задумался' },
    { code: '1f92f', emoji: '🤯', label: 'Взрыв мозга' },
    { code: '1f631', emoji: '😱', label: 'Ужас' },
    { code: '1f92c', emoji: '🤬', label: 'Ругается' },
    { code: '1f622', emoji: '😢', label: 'Слеза' },
    { code: '1f389', emoji: '🎉', label: 'Хлопушка' },
    { code: '1f929', emoji: '🤩', label: 'Восторг' },
    { code: '1f92e', emoji: '🤮', label: 'Тошнит' },
    { code: '1f4a9', emoji: '💩', label: 'Какашка' },
    { code: '1f64f', emoji: '🙏', label: 'Спасибо' },
    { code: '1f44c', emoji: '👌', label: 'Окей' },
    { code: '1f54a_fe0f', emoji: '🕊️', label: 'Голубь' },
    { code: '1f921', emoji: '🤡', label: 'Клоун' },
    { code: '1f971', emoji: '🥱', label: 'Зевает' },
    { code: '1f974', emoji: '🥴', label: 'Захмелел' },
    { code: '1f60d', emoji: '😍', label: 'Глаза-сердечки' },
    { code: '1f433', emoji: '🐳', label: 'Кит' },
    { code: '2764_fe0f_200d_1f525', emoji: '❤️‍🔥', label: 'Пылающее сердце' },
    { code: '1f31a', emoji: '🌚', label: 'Тёмная луна' },
    { code: '1f32d', emoji: '🌭', label: 'Хот-дог' },
    { code: '1f4af', emoji: '💯', label: 'Сто баллов' },
    { code: '1f923', emoji: '🤣', label: 'Катаюсь от смеха' },
    { code: '26a1', emoji: '⚡', label: 'Молния' },
    { code: '1f34c', emoji: '🍌', label: 'Банан' },
    { code: '1f3c6', emoji: '🏆', label: 'Кубок' },
    { code: '1f494', emoji: '💔', label: 'Разбитое сердце' },
    { code: '1f928', emoji: '🤨', label: 'Сомневаюсь' },
    { code: '1f610', emoji: '😐', label: 'Без эмоций' },
    { code: '1f353', emoji: '🍓', label: 'Клубника' },
    { code: '1f37e', emoji: '🍾', label: 'Шампанское' },
    { code: '1f48b', emoji: '💋', label: 'Поцелуй' },
    { code: '1f608', emoji: '😈', label: 'Чертёнок' },
    { code: '1f634', emoji: '😴', label: 'Сплю' },
    { code: '1f62d', emoji: '😭', label: 'Рыдаю' },
    { code: '1f913', emoji: '🤓', label: 'Ботаник' },
    { code: '1f47b', emoji: '👻', label: 'Привидение' },
    { code: '1f468_200d_1f4bb', emoji: '👨‍💻', label: 'Айтишник' },
    { code: '1f440', emoji: '👀', label: 'Глаза' },
    { code: '1f383', emoji: '🎃', label: 'Тыква' },
    { code: '1f648', emoji: '🙈', label: 'Не вижу' },
    { code: '1f607', emoji: '😇', label: 'Ангел' },
    { code: '1f628', emoji: '😨', label: 'Испуг' },
    { code: '1f91d', emoji: '🤝', label: 'Рукопожатие' },
    { code: '270d_fe0f', emoji: '✍️', label: 'Записываю' },
    { code: '1f917', emoji: '🤗', label: 'Обнимаю' },
    { code: '1fae1', emoji: '🫡', label: 'Есть!' },
    { code: '1f385', emoji: '🎅', label: 'Дед Мороз' },
    { code: '1f384', emoji: '🎄', label: 'Ёлка' },
    { code: '2603_fe0f', emoji: '☃️', label: 'Снеговик' },
    { code: '1f485', emoji: '💅', label: 'Маникюр' },
    { code: '1f92a', emoji: '🤪', label: 'Дурачусь' },
    { code: '1f5ff', emoji: '🗿', label: 'Моаи' },
    { code: '1f192', emoji: '🆒', label: 'Круто' },
    { code: '1f498', emoji: '💘', label: 'Сердце со стрелой' },
    { code: '1f649', emoji: '🙉', label: 'Не слышу' },
    { code: '1f984', emoji: '🦄', label: 'Единорог' },
    { code: '1f618', emoji: '😘', label: 'Воздушный поцелуй' },
    { code: '1f48a', emoji: '💊', label: 'Таблетка' },
    { code: '1f64a', emoji: '🙊', label: 'Молчу' },
    { code: '1f60e', emoji: '😎', label: 'Крутой' },
    { code: '1f47e', emoji: '👾', label: 'Пришелец' },
    { code: '1f937_200d_2642_fe0f', emoji: '🤷‍♂️', label: 'Пожимает плечами' },
    { code: '1f937', emoji: '🤷', label: 'Кто знает' },
    { code: '1f937_200d_2640_fe0f', emoji: '🤷‍♀️', label: 'Пожимает плечами' },
    { code: '1f621', emoji: '😡', label: 'Злюсь' },
];

/* У этих в открытом наборе есть только картинка: оживляет её своё движение
   (reactions.css: .rx-jiggle). То же множество — на сервере (STATIC_ONLY). */
export const STATIC_ONLY = [
    '1f34c', '1f468_200d_1f4bb', '1f385', '1f384', '1f48a',
    '1f937_200d_2642_fe0f', '1f937', '1f937_200d_2640_fe0f',
];

/* Быстрый ряд — как у Telegram, семь реакций и стрелка «все»: для доски
   почёта — поздравления. Свои недавние встают в начало ряда (как «частые» у
   Telegram), остальное — отсюда. */
export const QUICK_REACTIONS = ['1f44f', '2764_fe0f', '1f525', '1f3c6', '1f389', '1f44d', '1f970'];
export const QUICK_COUNT = 7;
// Сколько своих недавних ставить в начало быстрого ряда.
const RECENT_IN_QUICK = 3;
const RECENT_MAX = 12;
const RECENT_KEY = 'otp.reactions.recent';

const BY_CODE = new Map(REACTIONS.map((item) => [item.code, item]));

export const reactionOf = (code) => BY_CODE.get(code) || null;
export const isReaction = (code) => BY_CODE.has(code);
export const isAnimated = (code) => BY_CODE.has(code) && !STATIC_ONLY.includes(code);

/* Файлы лежат в public: на GitHub Pages портал живёт под /OTP/, на своём
   домене — под /, поэтому путь — от базы сборки. */
const baseUrl = () => {
    try {
        return import.meta.env?.BASE_URL || '/';
    } catch {
        return '/';
    }
};
export const reactionImage = (code) => `${baseUrl()}reactions/${code}.svg`;
export const reactionAnimation = (code) => `${baseUrl()}reactions/${code}.json`;

// ── Недавние (быстрый ряд) ─────────────────────────────────────────────

const storage = () => {
    try {
        return typeof window !== 'undefined' ? window.localStorage : null;
    } catch {
        return null;
    }
};

export const readRecent = () => {
    try {
        const value = JSON.parse(storage()?.getItem(RECENT_KEY) || '[]');
        return Array.isArray(value) ? value.filter(isReaction).slice(0, RECENT_MAX) : [];
    } catch {
        return [];
    }
};

export const rememberReaction = (code) => {
    if (!isReaction(code)) return;
    try {
        storage()?.setItem(RECENT_KEY, JSON.stringify([code, ...readRecent().filter((item) => item !== code)]
            .slice(0, RECENT_MAX)));
    } catch {
        /* приватное окно — ряд просто останется по умолчанию */
    }
};

/** Быстрый ряд: до трёх своих недавних, дальше — поздравительные по умолчанию. */
export const quickReactions = (recent = []) => {
    const result = [];
    for (const code of [...(recent || []).slice(0, RECENT_IN_QUICK), ...QUICK_REACTIONS]) {
        if (isReaction(code) && !result.includes(code)) result.push(code);
        if (result.length === QUICK_COUNT) break;
    }
    return result;
};

// ── Реакции карточки ───────────────────────────────────────────────────

/** Своя реакция карточки или null. */
export const myReaction = (list) => (list || []).find((item) => item.mine)?.reaction || null;

/* Реакции карточки после своего выбора — сразу, не дожидаясь сервера, как в
   Telegram: та же, что стоит, — снять; другая — заменить (одна на человека).
   Новая встаёт в конец ряда — так же упорядочивает и сервер (по появлению).
   -> {reactions, sent}: sent — что уходит на сервер (null — снять). */
export const applyReaction = (list, code) => {
    const current = myReaction(list);
    const sent = current === code ? null : code;
    let reactions = (list || [])
        .map((item) => (item.mine ? { ...item, count: item.count - 1, mine: false } : item))
        .filter((item) => item.count > 0);
    if (sent) {
        reactions = reactions.some((item) => item.reaction === sent)
            ? reactions.map((item) => (item.reaction === sent ? { ...item, count: item.count + 1, mine: true } : item))
            : [...reactions, { reaction: sent, count: 1, mine: true }];
    }
    return { reactions, sent };
};

/** «12», «1,2 тыс.» — как у счётчиков Telegram, по-русски. */
export const formatCount = (value) => {
    const count = Math.max(0, Number(value) || 0);
    if (count < 1000) return String(count);
    const thousands = Math.floor(count / 100) / 10;
    return `${String(thousands).replace('.', ',')} тыс.`;
};

// ── Панель на телефоне ─────────────────────────────────────────────────

const PICKER_MARGIN = 8;
const PICKER_CELL = 40;
const PICKER_MIN_CELL = 32;
const PICKER_COLUMNS = 8;
const PICKER_MIN_COLUMNS = 6;
// Поля быстрого ряда (по 6 px с двух сторон) и стрелка «все» (36 px) с отступом 2 px; поля сетки — по 8 px.
const BAR_CHROME = 12 + 36 + 2;
const GRID_CHROME = 16;

const clampTo = (value, low, high) => Math.min(Math.max(value, low), Math.max(low, high));

/* Клетка реакции и столбцы сетки — от ширины экрана: быстрый ряд из семи и
   стрелка должны влезть целиком (на 360 px — впритык, на 320 px клетка ужимается
   до 32 px), сетка «все реакции» — от шести до восьми столбцов. */
export const pickerSizing = (viewportWidth, quickCount = QUICK_COUNT) => {
    const room = Math.max(0, Number(viewportWidth) || 0) - PICKER_MARGIN * 2;
    const cell = clampTo(Math.floor((room - BAR_CHROME) / Math.max(1, quickCount)), PICKER_MIN_CELL, PICKER_CELL);
    const columns = clampTo(Math.floor((room - GRID_CHROME) / cell), PICKER_MIN_COLUMNS, PICKER_COLUMNS);
    return { cell, columns, emoji: Math.round(cell * 0.75), more: Math.min(36, cell - 4) };
};
