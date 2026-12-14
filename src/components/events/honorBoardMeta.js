/*
 * «Доска почёта» во вкладке «Ивентов» (задача #318): справочник и правила.
 *
 * Тот же справочник — на сервере, honor_board/catalog.py; tests/test_honor_board.py
 * сверяет их буквально: доска не должна назвать номинацию иначе, чем её принял
 * сервер. Здесь нет React — только данные и чистые функции (tests/honor_board_meta.test.mjs).
 */

export const MAIN_NOMINATION = 'best_employee';
export const CUSTOM_NOMINATION = 'custom';

// Номинаций на доске вместе с ключевой — у всех трёх направлений.
export const MAX_NOMINATIONS = 8;
export const NAME_MAX = 80;
export const TITLE_MAX = 60;
export const DESCRIPTION_MAX = 600;

export const MAIN_TITLE = 'Лучший сотрудник отдела';
export const MAIN_REASON = 'по итогам месяца, за лучшие показатели по всем ключевым метрикам';
// Корона — только у ключевой номинации (ТЗ: «специальная плашка/корона»).
export const MAIN_ICON = 'Crown';
export const DEFAULT_ICON = 'Award';

/* Значки своих номинаций — имена значков lucide (компоненты подставляет
   honorUi.jsx: модуль остаётся без React и читается тестом). Список закрытый,
   тот же, что у сервера. */
export const HONOR_ICONS = [
    'Award', 'Star', 'Trophy', 'Medal', 'Rocket', 'Target', 'Zap', 'TrendingUp',
    'Flame', 'Gem', 'Sparkles', 'HeartHandshake', 'MessageCircleHeart', 'Headphones', 'BadgeCheck', 'Car',
];

/* presets — номинации ТЗ, которыми открывается первая доска направления
   (дальше каждый месяц берёт названия своего прошлого): code — прежний ключ,
   которым хранились доски до 06.11.2026. genitive — для строки «победителей
   отдела активации клиентов»; серверу не нужен. ОАК и СЗоК — бывшие ОП и СЗоВ
   (владелец 10.12.2026); ключи op и szov прежние. */
export const HONOR_DEPARTMENTS = [
    {
        key: 'op',
        label: 'ОАК',
        title: 'Отдел активации клиентов',
        genitive: 'отдела активации клиентов',
        presets: [
            { code: 'guru_sales', title: 'Гуру продаж', icon: 'TrendingUp', reason: 'за высокие результаты и профессионализм в продажах' },
            { code: 'master_yr', title: 'Мастер ЯР', icon: 'Car', reason: 'за лучшие показатели в группе Яндекс Регистрации' },
            { code: 'best_verifier', title: 'Лучший верификатор', icon: 'BadgeCheck', reason: 'за наибольшее количество регистраций за месяц' },
        ],
    },
    {
        key: 'szov',
        label: 'СЗоК',
        title: 'Служба заботы о клиентах',
        genitive: 'службы заботы о клиентах',
        presets: [
            { code: 'productivity_champion', title: 'Чемпион по продуктивности', icon: 'Zap', reason: 'за высокие результаты и стабильную работу' },
            { code: 'first_class_manager', title: 'Первоклассный менеджер', icon: 'HeartHandshake', reason: 'за качество обслуживания и вовлечённость' },
            { code: 'chat_star', title: 'Звезда чат-направления', icon: 'MessageCircleHeart', reason: 'за эффективность и внимательность в переписке с водителями' },
        ],
    },
    {
        key: 'front_office',
        label: 'Фронт-офис',
        title: 'Фронт-офис',
        genitive: 'фронт-офиса',
        presets: [],
    },
];

export const honorDepartment = (key) => HONOR_DEPARTMENTS.find((item) => item.key === key) || null;

export const iconOrDefault = (icon, fallback = DEFAULT_ICON) => (HONOR_ICONS.includes(icon) ? icon : fallback);

/* Справка о номинации карточки: название из записи (так её объявили), значок —
   из записи; «за что» — у ключевой из ТЗ, у своей — только если её название
   совпадает с номинацией ТЗ этого направления (переименованную тренер
   описывает сам, в описании заслуг). */
export const nominationMeta = (departmentKey, nomination, storedTitle = '', storedIcon = '') => {
    const main = nomination === MAIN_NOMINATION;
    if (main) {
        return { title: storedTitle || MAIN_TITLE, reason: MAIN_REASON, icon: MAIN_ICON, main: true };
    }
    const preset = honorDepartment(departmentKey)?.presets.find((item) => item.title === storedTitle);
    return {
        title: storedTitle || '',
        reason: preset?.reason || '',
        icon: iconOrDefault(storedIcon),
        main: false,
    };
};

/* Кто ведёт доску — то же правило, что у сервера (honor_board/routes.py:
   MANAGER_ROLES и HEAD_MANAGED_DEPARTMENTS; тест сверяет). Здесь это только
   догадка для первого кадра — ставить ли место под «Заполнить итоги», пока не
   пришёл ответ; решает всё равно сервер (manage_departments). */
export const HONOR_MANAGER_ROLES = ['trainer', 'super_admin'];
export const HONOR_HEAD_MANAGED_CODES = ['front_office'];

export const managesHonorBoard = (user) => {
    const role = String(user?.role || '').trim().toLowerCase().replace(/[\s-]/g, '_');
    if (HONOR_MANAGER_ROLES.includes(role === 'superadmin' ? 'super_admin' : role)) return true;
    const codes = [
        ...(Array.isArray(user?.headed_department_codes) ? user.headed_department_codes : []),
        ...(Array.isArray(user?.headedDepartmentCodes) ? user.headedDepartmentCodes : []),
        user?.headed_department_code, user?.headedDepartmentCode,
    ].map((code) => String(code || '').trim().toLowerCase());
    return codes.some((code) => HONOR_HEAD_MANAGED_CODES.includes(code));
};

/* Отделу Тез КЦ доска не показывается — ни вкладки в «Ивентах», ни зова колокола
   (владелец 01.12.2026: «закрой доступ к доске почёта в ивентах» Тез КЦ). Отдел —
   свой или возглавляемый: у главы Тез КЦ две учётки. Тренер и супер-админ доску
   ведут и видят всегда. То же правило на сервере — honor_board/routes.py: hidden_for. */
export const HONOR_HIDDEN_DEPARTMENT_CODES = ['tez'];

export const honorBoardHiddenFor = (user) => {
    const role = String(user?.role || '').trim().toLowerCase().replace(/[\s-]/g, '_');
    if (HONOR_MANAGER_ROLES.includes(role === 'superadmin' ? 'super_admin' : role)) return false;
    const codes = [
        user?.department_code, user?.departmentCode,
        ...(Array.isArray(user?.headed_department_codes) ? user.headed_department_codes : []),
        ...(Array.isArray(user?.headedDepartmentCodes) ? user.headedDepartmentCodes : []),
        user?.headed_department_code, user?.headedDepartmentCode,
    ].map((code) => String(code || '').trim().toLowerCase());
    return codes.some((code) => HONOR_HIDDEN_DEPARTMENT_CODES.includes(code));
};

/* Какое направление показать после захода или зова колокола.
   wanted — направления, о которых звал колокол (вышли и не просмотрены):
   выбранное (своё) — если оно среди них, иначе первое из них с доской.
   Без зова — выбранное, если у него есть доска за месяц, иначе первое с доской. */
export const pickDepartment = (current, boards, wanted = []) => {
    const has = (key) => Boolean(boards?.[key]);
    const called = (wanted || []).filter(has);
    if (called.length) return called.includes(current) ? current : called[0];
    if (has(current)) return current;
    return HONOR_DEPARTMENTS.find((item) => has(item.key))?.key || current;
};

/* Направление, которое доска открывает первым: своё, если человек из ОАК, СЗоК
   или Фронт-офиса, иначе — первое по списку. */
export const defaultDepartmentKey = (user) => {
    const code = String(user?.department_code ?? user?.departmentCode ?? '').trim().toLowerCase();
    return honorDepartment(code) ? code : HONOR_DEPARTMENTS[0].key;
};

// ── Месяц ──────────────────────────────────────────────────────────────

const MONTHS = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь',
    'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'];
const MONTHS_SHORT = ['янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];

const parsePeriod = (key) => {
    const match = /^(\d{4})-(\d{2})$/.exec(String(key || ''));
    if (!match) return null;
    const month = Number(match[2]);
    return month >= 1 && month <= 12 ? { year: Number(match[1]), month } : null;
};

export const isPeriodKey = (key) => parsePeriod(key) !== null;

/** '2026-10' → «Октябрь 2026». */
export const periodLabel = (key) => {
    const parsed = parsePeriod(key);
    return parsed ? `${MONTHS[parsed.month - 1]} ${parsed.year}` : '';
};

/** «за октябрь 2026» — для строк вида «Итоги за … ещё не опубликованы». */
export const periodPhrase = (key) => {
    const label = periodLabel(key);
    return label ? `за ${label.charAt(0).toLowerCase()}${label.slice(1)}` : '';
};

/* Время с сервера — Алматы без пояса (как у ленты «Ивентов»): читаем как местное. */
export const formatMoment = (iso, now = new Date()) => {
    if (!iso) return '';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '';
    const hhmm = `${String(date.getHours()).padStart(2, '0')}:${String(date.getMinutes()).padStart(2, '0')}`;
    const sameDay = date.getFullYear() === now.getFullYear()
        && date.getMonth() === now.getMonth() && date.getDate() === now.getDate();
    if (sameDay) return `сегодня в ${hhmm}`;
    const year = date.getFullYear() === now.getFullYear() ? '' : ` ${date.getFullYear()}`;
    return `${date.getDate()} ${MONTHS_SHORT[date.getMonth()]}${year} в ${hhmm}`;
};

// ── Имя на карточке ────────────────────────────────────────────────────

/* Отчество — третье слово с окончанием отчества: русские -вич/-вна/-чна/-ична,
   казахские -улы/-ұлы/-кызы/-қызы, тюркские -оглы/-кызы. Двойную фамилию или
   имя из трёх слов без такого окончания не трогаем. */
const PATRONYMIC = /(вич|вна|ична|чна|улы|ұлы|уулу|кызы|қызы|оглы|оглу|гызы)$/i;
// Отчество в два слова: «Рашид оглы», «Нурлан улы» — частица пишется отдельно.
const PATRONYMIC_PARTICLES = new Set(['улы', 'ұлы', 'уулу', 'кызы', 'қызы', 'оглы', 'оглу', 'гызы']);

/** «Рамазан Алдияр Кажымулы» → «Рамазан Алдияр»: ТЗ просит на карточке имя и
    фамилию. Это только подстановка в поле — тренер может её поправить. */
export const honorDisplayName = (fullName) => {
    const words = String(fullName || '').trim().split(/\s+/).filter(Boolean);
    const last = String(words[words.length - 1] || '').toLowerCase();
    if (words.length >= 4 && PATRONYMIC_PARTICLES.has(last)) words.splice(-2);
    else if (words.length >= 3 && PATRONYMIC.test(last)) words.pop();
    return words.join(' ').slice(0, NAME_MAX);
};

/** Инициалы для кружка без фото: «Анна Иванова» → «АИ». */
export const initialsOf = (name) => {
    const parts = String(name || '').trim().split(/\s+/).filter(Boolean);
    if (!parts.length) return '?';
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return (parts[0][0] + parts[1][0]).toUpperCase();
};

// ── Строки доски в окне тренера ────────────────────────────────────────

export const blankEntry = (nomination, title = '', icon = null) => ({
    nomination,
    title,
    icon: icon || (nomination === MAIN_NOMINATION ? MAIN_ICON : DEFAULT_ICON),
    user_id: null,
    name: '',
    description: '',
    photo_id: null,
});

/* Строка, в которой тренер что-то начал; название своей номинации само по
   себе не в счёт (оно остаётся с прошлого месяца) — как на сервере. */
export const entryHasContent = (entry) => Boolean(entry?.user_id || String(entry?.name || '').trim()
    || String(entry?.description || '').trim());

/* Чего не хватает для публикации — те же правила и тексты, что у сервера
   (honor_board/catalog.py: publish_issues): окно краснеет сразу, не дожидаясь
   ответа. [{index, field, message}] */
export const publishIssues = (entries) => {
    const issues = [];
    let filled = 0;
    (entries || []).forEach((entry, index) => {
        if (!entryHasContent(entry)) return;
        filled += 1;
        if (entry.nomination === CUSTOM_NOMINATION && !String(entry.title || '').trim()) {
            issues.push({ index, field: 'title', message: 'Назовите номинацию' });
        }
        if (!entry.user_id) issues.push({ index, field: 'user', message: 'Выберите сотрудника' });
        if (!String(entry.name || '').trim()) issues.push({ index, field: 'name', message: 'Впишите имя и фамилию' });
        if (!String(entry.description || '').trim()) issues.push({ index, field: 'description', message: 'Опишите заслуги' });
    });
    if (!filled) issues.push({ index: null, field: null, message: 'Выберите хотя бы одного победителя' });
    return issues;
};

/** Сколько своих номинаций ещё можно добавить. */
export const nominationSlotsLeft = (entries) => Math.max(0, MAX_NOMINATIONS - (entries || []).length);

/* Что уходит на сервер: только поля записи. Пустые строки — тоже: пустая своя
   номинация — место, которое тренер только что добавил, или название с
   прошлого месяца, которое ждёт победителя. */
export const serializeEntries = (entries) => (entries || []).map((entry) => {
    const main = entry.nomination === MAIN_NOMINATION;
    return {
        nomination: entry.nomination,
        title: main ? '' : String(entry.title || ''),
        icon: main ? MAIN_ICON : iconOrDefault(entry.icon),
        user_id: entry.user_id || null,
        name: String(entry.name || ''),
        description: String(entry.description || ''),
        photo_id: entry.user_id ? (entry.photo_id || null) : null,
    };
});

// ── Доска для сотрудников ──────────────────────────────────────────────

/* Карточки направления: ключевая отдельно (её доска выделяет), остальные — в
   порядке публикации. */
export const splitBoard = (board) => {
    const entries = Array.isArray(board?.entries) ? board.entries : [];
    const main = entries.find((entry) => entry.nomination === MAIN_NOMINATION) || null;
    return { main, others: entries.filter((entry) => entry !== main) };
};

/* Пастельные плитки доски — «немного цветов», как на образце: у каждой
   карточки свой оттенок по её месту на доске, у ключевой — золотой. Утилиты
   Tailwind, а не свои цвета: тёмный слой портала (theme-dark.css) перекрашивает
   их сам. */
export const HONOR_TONES = [
    { key: 'green', tile: 'bg-emerald-100', ink: 'text-emerald-700' },
    { key: 'blue', tile: 'bg-sky-100', ink: 'text-sky-700' },
    { key: 'peach', tile: 'bg-orange-100', ink: 'text-orange-700' },
    { key: 'lilac', tile: 'bg-fuchsia-100', ink: 'text-fuchsia-700' },
    { key: 'teal', tile: 'bg-teal-100', ink: 'text-teal-700' },
    { key: 'rose', tile: 'bg-rose-100', ink: 'text-rose-700' },
    { key: 'violet', tile: 'bg-violet-100', ink: 'text-violet-700' },
];
export const MAIN_TONE = { key: 'gold', tile: 'bg-amber-100', ink: 'text-amber-700' };

/** Оттенок карточки: ключевая — золото, остальные — по кругу по месту на доске. */
export const toneOf = (entry, index) => (entry?.nomination === MAIN_NOMINATION
    ? MAIN_TONE : HONOR_TONES[Math.max(0, Number(index) || 0) % HONOR_TONES.length]);

/* Место строки черновика среди плиток доски: на доску выходят только
   заполненные номинации, поэтому окно тренера красит строку тем же цветом,
   что получит её плитка, — считая только заполненные строки перед ней. */
export const boardPlace = (entries, index) => (entries || []).slice(0, Math.max(0, index))
    .filter((entry) => entry?.nomination !== MAIN_NOMINATION && entryHasContent(entry)).length;

/* Раскладка доски по ширине места под неё и по высоте экрана устройства.
   Просьбы владельца 06.11.2026:
     «чтобы всё отображалось симметрично» — ряд плиток идёт ровно по краям
       золотой карточки, ряды выровнены (5 номинаций — 3 + 2, а не 4 + 1);
     «минимум две плиты на одной строке» — ни одна плитка не шире половины ряда;
     «карточки слишком массивные, края не видны — адаптив для экрана
       устройства» — на компьютере рост плиток такой, чтобы золотая карточка и
       первый ряд плиток с описанием целиком уместились на экране, а плитка
       не шире 1,4 своего роста; доска уже места под неё — по центру.
   width — ширина места в px, count — сколько плиток (без ключевой),
   screen — {viewport, top, caption, main}: высота экрана (окна браузера), где
   на странице начинается доска, рост самого длинного описания под плитками
   первого ряда и текста золотой карточки (замеры страницы). Чего нет — берётся
   среднее; viewport 0 — рост только от ширины. */
export const TILE_GAP = 20;
// На узкой доске (телефон) промежуток меньше: две плитки в ряд — по ~180 px.
const NARROW_GAP = 12;
const NARROW_BOARD = 600;
const MIN_TILE = 260;
const MAX_TILE = 400;
const TILE_RATIO = 1.4;
const MIN_COLUMNS = 2;
const MAX_COLUMNS = 4;
// Рост цветной части плитки: ниже — фото негде встать.
const MIN_HEIGHT = 200;
const MAX_HEIGHT = 380;
// Пока страница не замерена: сколько экрана над доской (шапка раздела,
// вкладки, ряд «направление · месяц») и рост описания под плиткой.
const CHROME_ABOVE = 240;
const CAPTION = 110;
// Поле между карточками и нижним краем экрана.
const SCREEN_MARGIN = 16;
// Доска уже этого — телефон: фото золотой карточки над текстом, а рост
// плиток — от их ширины (экран всё равно листают).
const WIDE_BOARD = 640;
// Плитка уже этого — компактная подпись (меньше шрифт и поля).
export const DENSE_TILE = 240;

const clamp = (value, low, high) => Math.min(high, Math.max(low, value));
const gapFor = (room) => (room < NARROW_BOARD ? NARROW_GAP : TILE_GAP);
const fitColumns = (room, gap) => Math.max(MIN_COLUMNS, Math.min(MAX_COLUMNS, Math.floor((room + gap) / (MIN_TILE + gap))));
const rowWidth = (tileWidth, columns, gap) => tileWidth * columns + gap * (columns - 1);
const viewportOf = (screen) => Number(screen?.viewport) || 0;
const measured = (value, fallback) => (Number.isFinite(value) && value >= 0 ? value : fallback);

/* Рост цветной части плиток, при котором на экране целиком:
     rows 2 — золотая карточка (не ниже своего текста), промежуток и первый
              ряд плиток с описанием;
     rows 1 — один ряд плиток с описанием (золотая карточка в том же ряду
              или её нет). */
const screenHeight = (screen, rows) => {
    const viewport = viewportOf(screen);
    if (!(viewport > 0)) return Infinity;
    const top = Number(screen.top) > 0 ? Number(screen.top) : CHROME_ABOVE;
    const room = viewport - top - SCREEN_MARGIN - measured(screen.caption, CAPTION);
    if (rows < 2) return room;
    const rest = room - TILE_GAP;
    return Math.min(rest / 2, rest - measured(screen.main, 0));
};

/* Самая широкая плитка — не шире 1,4 своего роста: не «массивная» лента.
   Считается без замеров текста: текст переносится по ширине, и если бы
   ширина зависела от него, доска после замера перестраивалась бы снова. */
const maxTileFor = (room, screen, rows) => {
    const viewport = viewportOf(screen);
    if (room < WIDE_BOARD || !(viewport > 0)) return MAX_TILE;
    const height = clamp(screenHeight({ viewport, top: screen.top }, rows), MIN_HEIGHT, MAX_HEIGHT);
    return clamp(Math.round(height * TILE_RATIO), MIN_TILE, MAX_TILE);
};

/* Рост: узкая плитка выше своей ширины (портрет), широкая ниже; на компьютере —
   и не выше, чем позволяет экран. */
const heightFor = (tileWidth, room, screen, rows) => {
    const byWidth = 170 + tileWidth * 0.45;
    if (room < WIDE_BOARD || !(viewportOf(screen) > 0)) return Math.round(clamp(byWidth, 220, MAX_HEIGHT));
    return Math.round(clamp(Math.min(byWidth, screenHeight(screen, rows)), MIN_HEIGHT, MAX_HEIGHT));
};

const tileRows = (room, total, screen, rows) => {
    const gap = gapFor(room);
    const fit = fitColumns(room, gap);
    const lines = Math.ceil(total / fit);
    const columns = Math.max(MIN_COLUMNS, Math.min(fit, Math.ceil(total / lines)));
    const tileWidth = Math.min((room - gap * (columns - 1)) / columns, maxTileFor(room, screen, rows));
    return { columns, tileWidth, height: heightFor(tileWidth, room, screen, rows), gap,
        boardWidth: rowWidth(tileWidth, columns, gap) };
};

/** Доска без ключевой номинации — только ряды плиток. */
export const tileLayout = (width, count, screen = {}) => {
    const total = Math.max(1, Number(count) || 0);
    const room = Number(width) || 0;
    if (room <= 0) {
        return { columns: Math.min(Math.max(total, MIN_COLUMNS), 3), tileWidth: 0, height: 320, gap: TILE_GAP, boardWidth: 0 };
    }
    return tileRows(room, total, screen, 1);
};

/* Раскладка всей доски: золотая карточка и плитки.
     inline  — одна-две свои номинации, если влезают: золотая карточка (две
               колонки: фото и текст) и плитки встают ОДНИМ рядом равных колонок.
     иначе   — золотая карточка во всю ширину доски, плитки рядами под ней;
               фото карточки — шириной в одну плитку ряда, на узкой доске — над
               текстом.
   boardWidth — ширина самой доски (≤ width): доска стоит по центру места.
   mainPhotoWidth — ширина фото в золотой карточке (0 — фото над текстом). */
export const boardLayout = (width, count, screen = {}) => {
    const total = Math.max(0, Number(count) || 0);
    const room = Number(width) || 0;
    if (room <= 0) {
        return { inline: false, columns: Math.min(Math.max(total, MIN_COLUMNS), 3), tileWidth: 0, mainWidth: 0,
            mainPhotoWidth: 0, height: 320, gap: TILE_GAP, boardWidth: 0 };
    }
    const gap = gapFor(room);
    const fit = fitColumns(room, gap);
    if (total >= 1 && total + 2 <= fit) {
        const columns = total + 2;
        const cell = Math.min((room - gap * (columns - 1)) / columns, maxTileFor(room, screen, 1));
        return { inline: true, columns, tileWidth: cell, mainWidth: cell * 2 + gap, mainPhotoWidth: cell,
            height: heightFor(cell, room, screen, 1), gap, boardWidth: rowWidth(cell, columns, gap) };
    }
    const tiles = tileRows(room, total || 3, screen, 2);
    // Рядом с фото тексту нужно место: на узкой доске фото — над текстом.
    const mainPhotoWidth = room >= WIDE_BOARD ? tiles.tileWidth : 0;
    return { inline: false, columns: tiles.columns, tileWidth: tiles.tileWidth, mainWidth: tiles.boardWidth,
        mainPhotoWidth, height: tiles.height, gap, boardWidth: tiles.boardWidth };
};

/* Какое фото у карточки:
     'cutout'   — фото для доски без фона: фигура стоит на цветной плитке;
     'photo'    — фото для доски с фоном: портретная рамка в пропорциях снимка;
     'avatar'   — фото из профиля: кружок;
     'initials' — ничего нет.
   honorPhotos — {id: {url, cutout}} из ответа, avatars — {user_id: url}. */
export const entryPhoto = (entry, honorPhotos = {}, avatars = {}) => {
    const honor = entry?.photo_id ? honorPhotos?.[String(entry.photo_id)] : null;
    if (honor?.url) {
        // Пропорции снимка — фото с фоном встаёт рамкой своей формы, а не
        // полосой во всю плитку, где от лица остаётся макушка.
        const ratio = Number(honor.width) > 0 && Number(honor.height) > 0 ? Number(honor.width) / Number(honor.height) : 0;
        return { kind: honor.cutout ? 'cutout' : 'photo', url: honor.url, ratio };
    }
    const avatar = entry?.user_id ? avatars?.[String(entry.user_id)] : null;
    if (avatar) return { kind: 'avatar', url: avatar };
    return { kind: 'initials', url: '' };
};

// ── «Собирание» номинаций (владелец 14.12.2026) ────────────────────────
/* «У одного сотрудника две номинации — при наведении показывать, что у него
   это уже вторая такая номинация». Счёт ведёт сервер (honor_board/catalog.py:
   collected): {count, periods} у карточки — которая это по счёту такая
   номинация и в каких месяцах. */

const ORDINALS = ['первая', 'вторая', 'третья', 'четвёртая', 'пятая', 'шестая', 'седьмая', 'восьмая',
    'девятая', 'десятая', 'одиннадцатая', 'двенадцатая'];

/** 2 → «вторая», 15 → «15-я». */
export const ordinalFeminine = (count) => ORDINALS[(Number(count) || 0) - 1] || `${Number(count) || 0}-я`;

const joinRu = (items) => (items.length > 1
    ? `${items.slice(0, -1).join(', ')} и ${items[items.length - 1]}`
    : items[0] || '');

/** ['2025-12', '2026-08', '2026-10'] → «декабрь 2025, август и октябрь 2026». */
export const monthsPhrase = (periods) => {
    const groups = [];
    for (const key of periods || []) {
        const parsed = parsePeriod(key);
        if (!parsed) continue;
        const month = MONTHS[parsed.month - 1].toLowerCase();
        const last = groups[groups.length - 1];
        if (last && last.year === parsed.year) last.months.push(month);
        else groups.push({ year: parsed.year, months: [month] });
    }
    return groups.map((group) => `${joinRu(group.months)} ${group.year}`).join(', ');
};

/* Подсказка у «×2»: {title: «Уже вторая номинация «Гуру продаж»», months: «Август и октябрь 2026»}
   или null — номинация у человека первая, показывать нечего. */
export const collectedHint = (collected, title) => {
    const count = Number(collected?.count) || 0;
    if (count < 2) return null;
    const months = monthsPhrase(collected.periods);
    return {
        count,
        title: `Уже ${ordinalFeminine(count)} номинация «${title}»`,
        months: months ? months.charAt(0).toUpperCase() + months.slice(1) : '',
    };
};

/* Номинации человека в «Профиле»: месяц последней победы — по нему плитка
   открывает доску почёта того месяца. */
export const lastWin = (nomination) => {
    const wins = Array.isArray(nomination?.wins) ? nomination.wins : [];
    return wins[wins.length - 1] || null;
};

/* Отметка месяца в окне тренера (состояние доски направления). */
export const BOARD_STATE_LABELS = {
    draft: 'черновик',
    published: 'опубликовано',
    changed: 'есть правки',
};

/* Список людей в окне — по алфавиту по-русски. Порядок базы зависит от её
   правил сравнения строк (на локальном кластере под macOS кириллица идёт
   вразнобой), поэтому окно упорядочивает список само. */
const RU = typeof Intl !== 'undefined' ? new Intl.Collator('ru', { sensitivity: 'base' }) : null;

export const sortPeople = (people) => [...(people || [])].sort((a, b) => (
    RU ? RU.compare(String(a.name || ''), String(b.name || '')) : String(a.name || '').localeCompare(String(b.name || ''))
) || (Number(a.id) || 0) - (Number(b.id) || 0));

/* Поиск сотрудника: регистр и «ё» не важны, слова — в любом порядке. */
const fold = (value) => String(value || '').toLowerCase().replace(/ё/g, 'е');

export const filterPeople = (people, query) => {
    const words = fold(query).split(/\s+/).filter(Boolean);
    if (!words.length) return people || [];
    return (people || []).filter((person) => {
        const haystack = fold(`${person.name} ${person.direction || ''}`);
        return words.every((word) => haystack.includes(word));
    });
};

export const ROLE_LABELS = {
    sv: 'СВ',
    trainee: 'стажёр',
    trainer: 'тренер',
    admin: 'руководитель',
};
