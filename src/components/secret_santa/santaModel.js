/*
 * «Тайный Санта» — чистые функции без DOM и React: стадии экрана, текст
 * пожелания, хоровод конвертов (раскрутка и торможение), снежная шапка
 * карточки. Их проверяет tests/secret_santa_model.test.mjs.
 *
 * Чистка пожелания — зеркало secret_santa/rules.py (clean_wish): счётчик знаков
 * и кнопка «Отправить» видят тот же текст, что запишет сервер. Тест сверяет
 * результаты обеих сторон на общих примерах.
 */

export const WISH_MAX_LENGTH = 600;

// Управляющее, кроме перевода строки, — в пробел; невидимое — прочь (как _CONTROL
// и _INVISIBLE в rules.py).
const CONTROL = /[\u0000-\u0009\u000b-\u001f\u007f-\u009f]/g;
const INVISIBLE = /[\u200b-\u200f\u202a-\u202e\u2060-\u2064\u2066-\u2069\ufeff]/g;
const SPACES = /[ \u00a0\u2000-\u200a\u202f\u205f\u3000]+/g;

/* Одиночные суррогаты сервер вырезает (иначе запись в UTF-8 падает) — здесь
   так же. Циклом, а не регулярным выражением: lookbehind не разбирает Safari
   до iOS 16.4, и раздел не загрузился бы у старых iPhone целиком. */
const dropLoneSurrogates = (text) => {
    let out = '';
    for (let i = 0; i < text.length; i += 1) {
        const code = text.charCodeAt(i);
        if (code >= 0xd800 && code <= 0xdbff) {
            const next = text.charCodeAt(i + 1);
            if (next >= 0xdc00 && next <= 0xdfff) {
                out += text[i] + text[i + 1];
                i += 1;
            }
        } else if (code < 0xdc00 || code > 0xdfff) {
            out += text[i];
        }
    }
    return out;
};

export const cleanWish = (value) => {
    let text = dropLoneSurrogates(String(value ?? '')).normalize('NFC');
    text = text.replace(/\r\n/g, '\n').replace(/[\r\u2028\u2029]/g, '\n');
    text = text.replace(INVISIBLE, '').replace(CONTROL, ' ');
    text = text.split('\n').map((line) => line.replace(SPACES, ' ').trim()).join('\n');
    return text.replace(/\n{3,}/g, '\n\n').trim();
};

/* Длина как у Python: len() считает кодовые точки, а String.length — UTF-16
   единицы. Эмодзи «🎁» у сервера — один знак, у String.length — два. */
export const wishLength = (value) => Array.from(cleanWish(value)).length;

export const wishProblem = (value, max = WISH_MAX_LENGTH) => {
    const length = wishLength(value);
    if (!length) return 'empty';
    if (length > max) return 'too_long';
    return null;
};

/* Счётчик знаков показываем только у предела: всё остальное время это шум. */
export const counterVisible = (value, max = WISH_MAX_LENGTH) => wishLength(value) >= Math.floor(max * 0.8);

/*
 * Стадия экрана по ответу сервера (ход игры — владелец 02.12.2026).
 *   manage_only — человек ставит сроки или ведёт игру, но сам не играет;
 *   closed      — не вступил, а приём писем уже закрыт;
 *   intro       — не вступил, письма принимаются: письмо прилетает (при каждом входе);
 *   letter      — пишем пожелание (introSeen — после прилёта); отправка — через условия;
 *   waiting     — вступил, жеребьёвка ещё не началась: обратный отсчёт до неё;
 *   draw        — день жеребьёвки настал: можно тянуть;
 *   blocked     — тянуть не из кого (один в отделе / всех разобрали);
 *   result      — подопечный есть (и отсчёт до дня подарков);
 *   gone        — подопечный больше не играет: тянем другое имя;
 *   list        — игра отдела без жеребьёвки (владелец 09.12.2026: «жеребьёвки нет,
 *                 сотрудник будет видеть весь список участвующих и их пожелания»):
 *                 вступил — список участников и отсчёт до дня подарков.
 */
export const stageOf = (screen, { introSeen = false } = {}) => {
    if (!screen) return 'loading';
    if (!screen.capabilities?.plays) return 'manage_only';
    if (screen.mode === 'list') {
        if (screen.joined) return 'list';
        if (!screen.can_join) return 'closed';
        return introSeen || screen.wish ? 'letter' : 'intro';
    }
    const pair = screen.pair;
    if (pair?.state === 'active') return 'result';
    if (pair?.state === 'gone') return 'gone';
    if (!screen.joined) {
        if (!screen.can_join) return 'closed';
        // Пожелание уже записано, а условия не приняты (записано до соглашений) —
        // письмо сразу открыто: остаётся только подписать условия.
        return introSeen || screen.wish ? 'letter' : 'intro';
    }
    if (screen.phase !== 'draw') return 'waiting';
    if (screen.draw?.available) return 'draw';
    return 'blocked';
};

/* Стадия после перечитанного экрана (возврат на вкладку, конец отсчёта). Пока
   что-то движется — письмо, отправка, хоровод, — стадию не трогаем: движение
   доиграет само. В покое — пересчёт: подопечный мог уйти («gone»), имена —
   закончиться («blocked»), а отсчёт — дойти до дня жеребьёвки («draw»). */
const MOVING_STAGES = new Set(['intro', 'sending', 'spinning', 'opening']);

export const phaseAfterRefresh = (phase, fresh) => {
    if (!fresh || MOVING_STAGES.has(phase)) return phase;
    return stageOf(fresh, { introSeen: true });
};

export const blockedText = (reason) => {
    if (reason === 'alone') {
        return {
            title: 'Не из кого тянуть',
            text: 'Кроме вас, в игру отдела никто не вступил — жеребьёвка не сложилась.',
        };
    }
    return {
        title: 'Все имена разобраны',
        text: 'Каждый участник вашего отдела уже получил своего Санту.',
    };
};

// ─────────────────────────────────────────────────────────────────────────
// Даты и обратный отсчёт
// ─────────────────────────────────────────────────────────────────────────

const MONTHS_GENITIVE = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа',
    'сентября', 'октября', 'ноября', 'декабря'];

/* «25 декабря» из 'ГГГГ-ММ-ДД'; withYear — «25 декабря 2026». */
export const formatDay = (iso, { withYear = false } = {}) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ''));
    if (!match) return '';
    const [, year, month, day] = match;
    const text = `${Number(day)} ${MONTHS_GENITIVE[Number(month) - 1]}`;
    return withYear ? `${text} ${year}` : text;
};

/* Полночь дня по Алматы (+05:00, без перевода часов) — момент, к которому идёт отсчёт. */
export const almatyMidnight = (iso) => (iso ? Date.parse(`${String(iso).slice(0, 10)}T00:00:00+05:00`) : NaN);

/* Момент по Алматы: день и время «ЧЧ:ММ» (владелец 08.12.2026: «дату и точное время
   нужно задавать»). Время не задано — полночь дня, как было. */
export const almatyMoment = (iso, time = null) => {
    if (!iso) return NaN;
    const hhmm = /^([01]\d|2[0-3]):([0-5]\d)$/.test(String(time || '')) ? time : '00:00';
    return Date.parse(`${String(iso).slice(0, 10)}T${hhmm}:00+05:00`);
};

/* «11 декабря в 15:00» — или «11 декабря», если время не задано. */
export const formatWhen = (iso, time = null, options = {}) => {
    const day = formatDay(iso, options);
    return day && time ? `${day} в ${time}` : day;
};

/* Насколько часы сервера впереди часов браузера: отсчёт идёт по серверу —
   у человека часы могут спешить, а «до жеребьёвки 0 секунд» должно совпасть
   с тем, что сервер уже пускает тянуть. */
export const clockOffset = (serverNow, clientNow = Date.now()) => {
    const server = Date.parse(serverNow || '');
    return Number.isFinite(server) ? server - clientNow : 0;
};

export const countdownParts = (targetMs, nowMs) => {
    const left = Number.isFinite(targetMs) ? Math.max(0, targetMs - nowMs) : 0;
    const total = Math.floor(left / 1000);
    return {
        done: left <= 0,
        days: Math.floor(total / 86400),
        hours: Math.floor(total / 3600) % 24,
        minutes: Math.floor(total / 60) % 60,
        seconds: total % 60,
    };
};

/* Склонение по числу: plural(5, 'день', 'дня', 'дней') → 'дней'. */
export const plural = (n, one, few, many) => {
    const abs = Math.abs(Number(n) || 0);
    const n10 = abs % 10;
    const n100 = abs % 100;
    if (n10 === 1 && n100 !== 11) return one;
    if (n10 >= 2 && n10 <= 4 && (n100 < 12 || n100 > 14)) return few;
    return many;
};

// ─────────────────────────────────────────────────────────────────────────
// Подпись пёрышком — зеркало rules.validate_signature
// ─────────────────────────────────────────────────────────────────────────

/* Сумма подарка (владелец 03.12.2026: «назначаешь жеребьёвку и нужно вписать
   сумму, после этого его изменить не получится»). Те же границы, что у сервера
   (secret_santa/rules.py: GIFT_LIMIT_MIN/MAX) — тест сверяет. */
export const GIFT_LIMIT_MIN = 100;
export const GIFT_LIMIT_MAX = 10000000;
const NBSP = '\u00a0';

/** Цифры разрядами через неразрывный пробел: «10000» → «10 000». */
export const groupDigits = (value) => String(value ?? '').replace(/\D/g, '').replace(/\B(?=(\d{3})+(?!\d))/g, NBSP);

/** 10000 → «10 000 ₸» — как rules.format_money на сервере. */
export const formatMoney = (amount) => {
    const value = Number(amount);
    if (!Number.isFinite(value) || amount === null || amount === '') return '';
    return `${groupDigits(Math.round(value))}${NBSP}₸`;
};

/** Ввод суммы → целое число или null: пробелы и знак тенге не мешают. */
export const parseMoney = (text) => {
    const digits = String(text ?? '').replace(/[\s\u00a0\u202f\u2009_₸]/g, '');
    return /^\d{1,12}$/.test(digits) ? Number(digits) : null;
};

/** Что не так с суммой: 'required' | 'invalid' | 'range' | null. */
export const giftLimitProblem = (text) => {
    if (!String(text ?? '').trim()) return 'required';
    const value = parseMoney(text);
    if (value === null) return 'invalid';
    if (value < GIFT_LIMIT_MIN || value > GIFT_LIMIT_MAX) return 'range';
    return null;
};

export const SIGNATURE_WIDTH = 1000;
export const SIGNATURE_HEIGHT = 300;
export const SIGNATURE_MIN_LENGTH = 80;
export const SIGNATURE_MAX_STROKES = 120;
export const SIGNATURE_MAX_POINTS = 4000;

const clamp = (value, low, high) => Math.min(Math.max(value, low), high);

/* Штрихи поля на экране (CSS-пиксели) → поле сервера 1000×300, целые точки,
   без повторов подряд. Пустые штрихи выпадают. */
export const normalizeStrokes = (strokes, width, height) => {
    if (!width || !height) return [];
    const out = [];
    for (const stroke of strokes || []) {
        const points = [];
        for (const [x, y] of stroke) {
            const point = [
                Math.round(clamp((x / width) * SIGNATURE_WIDTH, 0, SIGNATURE_WIDTH)),
                Math.round(clamp((y / height) * SIGNATURE_HEIGHT, 0, SIGNATURE_HEIGHT)),
            ];
            const last = points[points.length - 1];
            if (!last || last[0] !== point[0] || last[1] !== point[1]) points.push(point);
        }
        if (points.length) out.push(points);
    }
    return out;
};

/* Длина росписи в поле сервера: короче SIGNATURE_MIN_LENGTH — это точка, не подпись. */
export const strokesLength = (strokes) => {
    let length = 0;
    for (const stroke of strokes || []) {
        for (let i = 1; i < stroke.length; i += 1) {
            length += Math.hypot(stroke[i][0] - stroke[i - 1][0], stroke[i][1] - stroke[i - 1][1]);
        }
    }
    return length;
};

export const signatureReady = (normalized) => strokesLength(normalized) >= SIGNATURE_MIN_LENGTH;

/* Влезает ли подпись в пределы сервера (штрихи и точки). */
export const signatureFits = (normalized) => {
    if (!normalized || normalized.length > SIGNATURE_MAX_STROKES) return false;
    return normalized.reduce((sum, stroke) => sum + stroke.length, 0) <= SIGNATURE_MAX_POINTS;
};

export const errorText = (error, fallback = 'Не получилось — попробуйте ещё раз') => {
    const data = error?.response?.data;
    if (data && typeof data === 'object' && data.error) return data.error;
    if (error?.response) return fallback;
    return 'Нет связи с сервером — проверьте интернет и попробуйте ещё раз';
};

/* Ошибка запроса файла (responseType 'blob'): сервер ответил JSON-ом, а пришёл
   Blob — разворачиваем, иначе в тост уехало бы «[object Blob]». */
export const blobErrorText = async (error, fallback = 'Не получилось — попробуйте ещё раз') => {
    const data = error?.response?.data;
    if (data && typeof data.text === 'function') {
        try {
            const parsed = JSON.parse(await data.text());
            if (parsed && parsed.error) return String(parsed.error);
        } catch (_) { /* не JSON — общая фраза */ }
        return fallback;
    }
    return errorText(error, fallback);
};

// ─────────────────────────────────────────────────────────────────────────
// «Принёс подарок» и выгрузка учёта в Excel (владелец 07.12.2026 — СЗоВ, с 08.12.2026 — все отделы)
// ─────────────────────────────────────────────────────────────────────────

/* Сколько вытянувших принесли подарок: of — у кого есть подопечный (отметка
   живёт на паре, без неё отмечать нечего), brought — у кого отмечено. В игре без
   жеребьёвки (09.12.2026) пар нет — of — вступившие, отметка у самого участника. */
export const giftCounts = (people = [], { noDraw = false } = {}) => people.reduce((acc, person) => {
    if (noDraw ? !person?.joined : !person?.receiver) return acc;
    return { brought: acc.brought + (person.gift ? 1 : 0), of: acc.of + 1 };
}, { brought: 0, of: 0 });

/* Список участника в игре без жеребьёвки: он сам — первым (видно, что его пожелание
   в списке), дальше — по ФИО, как прислал сервер; query — поиск по ФИО и пожеланию. */
export const participantsView = (people = [], query = '') => {
    const needle = String(query || '').trim().toLocaleLowerCase('ru');
    const ordered = [...people.filter((person) => person?.me), ...people.filter((person) => !person?.me)];
    if (!needle) return ordered;
    return ordered.filter((person) => `${person?.name || ''}\n${person?.wish || ''}`.toLocaleLowerCase('ru').includes(needle));
};

/* Имя файла выгрузки — как у сервера (report_filename в secret_santa/report.py):
   «Тайный Санта 2026 — СЗоВ — 07.12.2026.xlsx». Знаки, которых не любят
   файловые системы, — пробелом. */
export const exportFileName = (season, departmentName, day = new Date()) => {
    const name = Array.from(String(departmentName || ''))
        .map((ch) => (ch.codePointAt(0) < 32 ? '|' : ch))
        .join('')
        .replace(/[\\/:*?"<>|]+/g, ' ')
        .replace(/\s+/g, ' ')
        .trim() || 'отдел';
    const pad = (n) => String(n).padStart(2, '0');
    const stamp = `${pad(day.getDate())}.${pad(day.getMonth() + 1)}.${day.getFullYear()}`;
    return `Тайный Санта ${season} — ${name} — ${stamp}.xlsx`;
};

// ─────────────────────────────────────────────────────────────────────────
// «Убрать из игры» и журнал изменений (владелец 08.12.2026)
// ─────────────────────────────────────────────────────────────────────────

/* Что случится, если убрать человека из игры, — строки окна подтверждения по его
   строке учёта: кого он уже вытянул (коллеге имя выпадет заново) и кто вытянул
   его (вытянет другое имя). Ушедших из игры не упоминаем — их пары и так не в счёт. */
export const removalNotes = (person) => {
    const notes = [];
    const receiver = person?.receiver;
    const santa = person?.santa;
    if (receiver && receiver.in_game !== false) {
        notes.push(`Уже вытянул(а) ${receiver.name} — это имя снова выпадет в жеребьёвке.`);
    }
    if (santa && santa.in_game !== false) {
        notes.push(`${santa.name} уже вытянул(а) его (её) — вытянет другое имя.`);
    }
    if (!notes.length && person?.joined) notes.push('Уже вступил(а) в игру: подпись и пожелание сохранятся — если вернуть, он(а) снова в игре.');
    return notes;
};

/* Время записи журнала «14:30»: сервер пишет время Алматы без пояса. */
export const logTime = (at) => /T(\d{2}:\d{2})/.exec(String(at || ''))?.[1] || '';

/* Сроки строкой для журнала: «письма до 10 декабря · жеребьёвка 15 декабря в 15:00 ·
   подарки 25 декабря · сумма до 5 000 ₸» (время — если задано, 08.12.2026); only —
   только эти части (что поменялось). Часть — поля, которые она показывает. */
const SCHEDULE_PARTS = [
    [['wish_deadline'], (v) => `письма до ${formatDay(v.wish_deadline)}`],
    [['draw_from', 'draw_time'], (v) => `жеребьёвка ${formatWhen(v.draw_from, v.draw_time)}`],
    [['gift_day', 'gift_time'], (v) => `подарки ${formatWhen(v.gift_day, v.gift_time)}`],
    [['gift_limit'], (v) => `сумма до ${formatMoney(v.gift_limit)}`],
];

export const scheduleText = (values, only = null) => SCHEDULE_PARTS
    .filter(([keys]) => values && values[keys[0]] !== null && values[keys[0]] !== undefined
        && (!only || only.includes(keys[0])))
    .map(([, show]) => show(values))
    .join(' · ');

/* Какие части сроков поменялись (по первому полю части): время — вместе со своим днём. */
const changedScheduleParts = (before, after) => SCHEDULE_PARTS
    .filter(([keys]) => keys.some((key) => (before?.[key] ?? null) !== (after?.[key] ?? null)))
    .map(([keys]) => keys[0]);

/*
 * Что случится, если поменять подопечного у того, кто уже вытянул имя (владелец
 * 08.12.2026: «даже после жеребьёвки можно было поменять людей»), — для строки
 * подтверждения в учёте. Как у сервера (service.change_pair): новое имя у другого
 * Санты — они меняются подопечными; свободное — прежний подопечный снова выпадет в
 * жеребьёвке. blocked — так нельзя: другой Санта стал бы дарить сам себе (он сейчас
 * подопечный этого сотрудника). Решает всё равно сервер — это подсказка до нажатия.
 */
export const pairChangeNotes = (people = [], giverId, receiverId) => {
    const byId = new Map(people.map((person) => [person.id, person]));
    const giver = byId.get(giverId);
    const target = byId.get(receiverId);
    const before = giver?.receiver;
    if (!giver || !target || !before) return { notes: [], blocked: '', swapWith: null };
    const other = people.find((person) => person.id !== giverId && person.receiver?.in_game
        && person.receiver.id === receiverId) || null;
    const notes = [`${giver.name} будет дарить подарок: ${target.name} (сейчас — ${before.name}).`];
    let blocked = '';
    if (other) {
        if (other.id === before.id) {
            blocked = `${other.name} — подопечный(ая) у ${giver.name}: поменявшись, дарил(а) бы подарок сам(а) себе. Выберите другого коллегу.`;
        } else {
            notes.push(`${other.name} будет дарить подарок: ${before.name} (сейчас — ${target.name}).`);
        }
    } else {
        notes.push(`${before.name} снова выпадет в жеребьёвке.`);
    }
    if (target.receiver?.in_game && target.receiver.id === giverId) {
        notes.push(`Получится пара «друг другу»: ${giver.name} и ${target.name}.`);
    }
    const beforePerson = byId.get(before.id);
    if (other && !blocked && beforePerson?.receiver?.in_game && beforePerson.receiver.id === other.id) {
        notes.push(`Получится пара «друг другу»: ${other.name} и ${before.name}.`);
    }
    [giver, other].filter((person) => person && person.gift && !blocked).forEach((person) => {
        notes.push(`Отметка «Принёс подарок» у ${person.name} снимется — пара новая.`);
    });
    if (!blocked) notes.push('Каждый увидит нового подопечного в своей карточке; кто чей Санта — по-прежнему тайна.');
    return { notes, blocked, swapWith: blocked ? null : other };
};

/* Действия участников; остальное — действия ведущих (как LOG_PLAYER_ACTIONS сервера). */
export const LOG_PLAYER_ACTIONS = ['join', 'draw', 'pair_cleared'];

/*
 * Строка журнала для экрана: line — куски предложения ({ text } — обычный, { name } —
 * имя жирным), detail — бледная строка под ним, pin — пара была задана заранее.
 * «Кто сделал» — первым: «Руслан убрал(а) из игры: Иванов Иван» — имя после
 * двоеточия не надо склонять. Сами участники (вступил, вытянул) — без «кто сделал»,
 * пара, снятая жеребьёвкой, — «Пара снята»: её никто не снимал руками.
 */
export const logEntryView = (entry, people = {}) => {
    const name = (id) => (id === null || id === undefined ? '' : (people[String(id)] || 'сотрудник'));
    const details = entry?.details || {};
    const actor = entry?.actor_id === null || entry?.actor_id === undefined ? 'Ведущий игры' : name(entry.actor_id);
    const user = name(entry?.user_id);
    const target = name(entry?.target_id);
    const by = (verb, ...rest) => [{ text: `${actor} ${verb}` }, ...rest];
    const pair = (from, to) => [{ name: from }, { text: ' → ' }, { name: to }];
    let line;
    let detail = '';
    let pin = false;
    switch (entry?.action) {
    case 'exclude': {
        line = by('убрал(а) из игры: ', { name: user });
        const notes = [];
        if (details.receiver_id !== undefined) notes.push(`уже вытянул(а): ${name(details.receiver_id)}`);
        if (details.santa_id !== undefined) notes.push(`его (её) Санта: ${name(details.santa_id)} — вытянет другое имя`);
        if (!notes.length && details.joined) notes.push('уже вступил(а) в игру');
        detail = notes.join(' · ');
        break;
    }
    case 'restore':
        line = by('вернул(а) в игру: ', { name: user });
        break;
    case 'wish_edit':
        line = by('изменил(а) пожелание: ', { name: user });
        detail = details.before ? `«${details.before}» → «${details.after || ''}»` : `«${details.after || ''}»`;
        break;
    case 'preset_set':
        line = by('задал(а) пару: ', ...pair(user, target));
        pin = true;
        detail = details.before_id !== undefined ? `было: ${name(details.before_id)}` : '';
        break;
    case 'preset_clear':
        line = by('снял(а) заданную пару: ', { name: user }, { text: ' — теперь «Случайно»' });
        detail = details.before_id !== undefined ? `было: ${name(details.before_id)}` : '';
        break;
    case 'late_open':
        line = by('открыл(а) вступление после срока: ', { name: user });
        break;
    case 'late_close':
        line = by('закрыл(а) вступление после срока: ', { name: user });
        break;
    // Без жеребьёвки (09.12.2026) пар нет — отметка у человека, без «кому».
    case 'gift_mark':
        line = by('отметил(а) «Принёс подарок»: ', ...(entry?.target_id == null ? [{ name: user }] : pair(user, target)));
        break;
    case 'gift_unmark':
        line = by('снял(а) отметку «Принёс подарок»: ', ...(entry?.target_id == null ? [{ name: user }] : pair(user, target)));
        break;
    case 'draw_off': {
        // Владелец 09.12.2026 (СЗоВ): «сделай так чтобы сейчас у всех сбросились выборы тайной санты».
        line = by('убрал(а) жеребьёвку: пары сброшены, участники видят список пожеланий');
        const notes = [`сброшено пар: ${details.pairs ?? 0}`];
        if (details.presets) notes.push(`заданных заранее: ${details.presets}`);
        if (details.gifts) notes.push(`отметки «Принёс подарок» остались у участников: ${details.gifts}`);
        detail = notes.join(' · ');
        break;
    }
    case 'schedule': {
        line = by(details.before ? 'изменил(а) сроки игры' : 'назначил(а) сроки игры');
        detail = scheduleText(details.after);
        if (details.before) {
            const was = scheduleText(details.before, changedScheduleParts(details.before, details.after));
            if (was) detail += ` (было: ${was})`;
        }
        break;
    }
    case 'department_on':
        line = by('включил(а) отдел в игру');
        break;
    case 'department_off':
        line = by('выключил(а) отдел из игры');
        break;
    case 'join':
        line = [{ name: user }, { text: ' вступил(а) в игру' }];
        detail = details.late ? 'после срока — вступление открыл ведущий' : '';
        break;
    case 'draw':
        line = [{ name: user }, { text: details.replace ? ' вытянул(а) другое имя: ' : ' вытянул(а) имя: ' }, { name: target }];
        pin = Boolean(details.preset);
        detail = details.replace && details.before_id !== undefined ? `прежний подопечный выбыл: ${name(details.before_id)}` : '';
        break;
    case 'pair_change': {
        line = by('поменял(а) подопечного: ', ...pair(user, target));
        const notes = [];
        if (details.before_id !== undefined) notes.push(`было: ${name(details.before_id)}`);
        if (details.swap_id !== undefined) notes.push(`поменялся(ась) подопечными с ${name(details.swap_id)}`);
        if (details.gift_cleared) notes.push('отметка «Принёс подарок» снята');
        detail = notes.join(' · ');
        break;
    }
    case 'pair_cleared':
        line = [{ text: 'Пара снята: ' }, ...pair(user, target)];
        detail = details.reason === 'moved' ? 'дарящий переведён(а) в другой отдел' : 'дарящий больше не в игре';
        break;
    default:
        line = [{ text: String(entry?.action || '') }];
    }
    return { line, detail, pin, text: line.map((part) => part.text ?? part.name).join('') };
};

/* Записи журнала по дням (от новых к старым, как пришли): [{ day, entries }]. */
export const groupLogByDay = (entries = []) => entries.reduce((groups, entry) => {
    const day = String(entry?.at || '').slice(0, 10);
    const last = groups[groups.length - 1];
    if (last && last.day === day) last.entries.push(entry);
    else groups.push({ day, entries: [entry] });
    return groups;
}, []);

// ─────────────────────────────────────────────────────────────────────────
// Хоровод конвертов — рандомайзер
// ─────────────────────────────────────────────────────────────────────────

/* Рандомайзер — хоровод разноцветных конвертов (владелец 24.11.2026: «сделай
   более удобный и красивый рандомайзер… и после выбора чтобы данный конверт
   открывался»). Имён в нём нет — кого вытянули, показывает только письмо из
   открытого конверта, а имён отдела сервер и не отдаёт. Цвет — украшение, на
   жеребьёвку не влияет. Те же цвета — в santa_models.py (LETTER_COLORS;
   tests/test_secret_santa.py сверяет): из них картинки для компьютеров без WebGL. */
export const LETTER_COLORS = [
    { key: 'red', hex: '#cc2136', name: 'Красный' },
    { key: 'green', hex: '#16804f', name: 'Зелёный' },
    { key: 'blue', hex: '#2459c2', name: 'Синий' },
    { key: 'purple', hex: '#7a44c6', name: 'Фиолетовый' },
    { key: 'orange', hex: '#e57a1c', name: 'Оранжевый' },
    { key: 'pink', hex: '#d93a78', name: 'Розовый' },
];

/* Хоровод крутится в «местах»: целое число — какой конверт напротив зрителя.
   Скорость на ходу, разгон, сколько крутится минимум и сколько тормозит. */
export const RING_SPEED = 6;
export const RING_SPIN_UP_MS = 520;
export const RING_MIN_SPIN_MS = 1100;
export const RING_BRAKE_MS = 2400;

/* Какой конверт напротив зрителя, если хоровод стоит на месте pos. */
export const ringFront = (pos, size = LETTER_COLORS.length) => {
    const index = Math.round(pos) % size;
    return index < 0 ? index + size : index;
};

/* Торможение: позиция с той скоростью, что у хоровода сейчас, плавно приходит
   в целое место не ближе brakeMs при этой скорости.
   pos(t) = p0 + D·(1 − (1 − t/τ)³): начальная скорость 3D/τ равна текущей —
   рывка в момент, когда сервер ответил, нет. */
export const planStop = ({ position, speed = RING_SPEED, brakeMs = RING_BRAKE_MS }) => {
    const minDistance = (speed * brakeMs) / 1000 / 3;
    const index = Math.ceil(position + minDistance);
    const distance = index - position;
    const durationMs = (3 * distance * 1000) / speed;
    return { from: position, index, distance, durationMs };
};

export const easeOutCubic = (t) => 1 - (1 - Math.min(1, Math.max(0, t))) ** 3;

export const stopPosition = (plan, elapsedMs) => {
    if (!plan || plan.durationMs <= 0) return plan?.index ?? 0;
    return plan.from + plan.distance * easeOutCubic(elapsedMs / plan.durationMs);
};

/* Разгон: скорость растёт от нуля до speed за spinUpMs, дальше ровная.
   Возвращает пройденное расстояние за elapsedMs. */
export const spinDistance = (elapsedMs, speed = RING_SPEED, spinUpMs = RING_SPIN_UP_MS) => {
    const t = Math.max(0, elapsedMs) / 1000;
    const ramp = spinUpMs / 1000;
    if (t <= ramp) return (speed * t * t) / (2 * ramp);
    return (speed * ramp) / 2 + speed * (t - ramp);
};

/* ── Снежная шапка карточки (эскиз владельца 24.11.2026) ─────────────────── */

/* Простой воспроизводимый генератор (mulberry32): одно зерно — одна форма. */
function seeded(seed) {
    let a = (seed >>> 0) || 1;
    return () => {
        a = (a + 0x6d2b79f5) >>> 0;
        let t = a;
        t = Math.imul(t ^ (t >>> 15), t | 1);
        t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
}

const r1 = (value) => Math.round(value * 10) / 10;

/** Высота SVG снежной шапки карточки (SantaDecor.jsx). */
export const CAP_HEIGHT = 50;

/**
 * Контур снежной шапки шириной width: бугристый верх, скруглённые концы и
 * нижний край с подтёками-каплями. Координаты — пиксели SVG высотой CAP_HEIGHT;
 * верхний край карточки — на 17 px от верха SVG (CAP_RISE в SantaDecor.jsx).
 * Форма случайная, но одна и та же для одного зерна: у каждой карточки своя.
 */
export function snowCapLayout(width, seed = 1) {
    if (!(width > 40)) return { d: '', drips: 0 };
    const rnd = seeded(seed);
    const top = 10;          // основание бугров
    const bottom = 31;       // нижний край шапки (на 14 px ниже края карточки)
    const parts = [`M 0 ${bottom - 5}`, `C 0 ${top + 3} 3 ${top} 12 ${top}`];
    let x = 12;
    while (x < width - 12) {
        const left = width - 12 - x;
        const step = left < 46 ? left : 26 + rnd() * 30;
        const lift = 4 + rnd() * 6;      // опорные точки бугров не выше верха SVG
        parts.push(`C ${r1(x + step * 0.18)} ${r1(top - lift)} ${r1(x + step * 0.82)} ${r1(top - lift)} ${r1(x + step)} ${top}`);
        x += step;
    }
    parts.push(`C ${width - 3} ${top} ${width} ${top + 3} ${width} ${bottom - 5}`);
    parts.push(`C ${width} ${bottom - 1} ${width - 3} ${bottom} ${width - 9} ${bottom}`);
    // Нижний край справа налево: лёгкая волна и подтёки.
    x = width - 9;
    let drips = 0;
    while (x > 30) {
        const gap = 22 + rnd() * 46;
        const next = Math.max(24, x - gap);
        let pen = x;
        if (rnd() < 0.62 && x - next > 20) {
            const center = next + (x - next) / 2;
            const half = 4.5 + rnd() * 4;
            const depth = 5 + rnd() * 10;
            parts.push(`L ${r1(center + half)} ${bottom}`);
            parts.push(`C ${r1(center + half - 0.5)} ${r1(bottom + depth * 0.55)} ${r1(center + half * 0.55)} ${r1(bottom + depth)} ${r1(center)} ${r1(bottom + depth)}`);
            parts.push(`C ${r1(center - half * 0.55)} ${r1(bottom + depth)} ${r1(center - half + 0.5)} ${r1(bottom + depth * 0.55)} ${r1(center - half)} ${bottom}`);
            drips += 1;
            pen = center - half;
        }
        // Волна — от того места, где остановилось перо (после подтёка — левее).
        parts.push(`Q ${r1((pen + next) / 2)} ${r1(bottom + 1.6)} ${r1(next)} ${bottom}`);
        x = next;
    }
    parts.push(`L 9 ${bottom}`, `C 3 ${bottom} 0 ${bottom - 1} 0 ${bottom - 5}`, 'Z');
    return { d: parts.join(' '), drips };
}
