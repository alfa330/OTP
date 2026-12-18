/* «Итоги года» оператора (владелец 11.12.2026: «итоги года как в Яндекс Музыке», сначала для операторов).
 *
 * Здесь всё без React: сезон, форматирование чисел по-русски и состав историй из ответа
 * GET /api/year_review (year_review/rules.py). Тексты экранов — только здесь: сервер отдаёт числа
 * и код образа. Сторожит tests/year_review_model.test.mjs. */

const NBSP = ' ';
const ALMATY_OFFSET_MS = 5 * 60 * 60 * 1000;

const MONTHS = ['январь', 'февраль', 'март', 'апрель', 'май', 'июнь', 'июль', 'август', 'сентябрь', 'октябрь', 'ноябрь', 'декабрь'];
const MONTHS_GENITIVE = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'];
export const MONTH_LETTERS = ['Я', 'Ф', 'М', 'А', 'М', 'И', 'И', 'А', 'С', 'О', 'Н', 'Д'];
const WEEKDAYS = ['понедельник', 'вторник', 'среда', 'четверг', 'пятница', 'суббота', 'воскресенье'];
const WEEKDAYS_PLURAL = ['понедельникам', 'вторникам', 'средам', 'четвергам', 'пятницам', 'субботам', 'воскресеньям'];
export const WEEKDAY_SHORT = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];

/* Сегодня по Алматы: сдвигом (+5, одна зона без перевода часов с 01.03.2024), как на сервере. */
export function almatyToday(nowMs = Date.now()) {
    const shifted = new Date(nowMs + ALMATY_OFFSET_MS);
    return { year: shifted.getUTCFullYear(), month: shifted.getUTCMonth() + 1, day: shifted.getUTCDate() };
}

/* Год, итоги которого открыты баннером: в декабре — текущий, в январе — прошлый; иначе null.
 * То же правило — rules.season_year на сервере (тест сверяет). */
export function yearReviewSeason(nowMs = Date.now()) {
    const today = almatyToday(nowMs);
    if (today.month === 12) return today.year;
    if (today.month === 1) return today.year - 1;
    return null;
}

/* Русские формы: plural(5, ['минута', 'минуты', 'минут']) → 'минут'. Дробное — всегда вторая форма. */
export function plural(value, forms) {
    const number = Math.abs(Number(value) || 0);
    if (!Number.isInteger(number)) return forms[1];
    const mod10 = number % 10;
    const mod100 = number % 100;
    if (mod10 === 1 && mod100 !== 11) return forms[0];
    if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return forms[1];
    return forms[2];
}

/* 38758 → «38 758» (неразрывный пробел: число не рвётся на строки; тонкого пробела в фирменном шрифте нет). */
export function formatInt(value) {
    const number = Math.round(Number(value) || 0);
    return (number < 0 ? '−' : '') + String(Math.abs(number)).replace(/\B(?=(\d{3})+(?!\d))/g, NBSP);
}

/* 94.2 → «94,2»; целое — без запятой. */
export function formatDecimal(value, digits = 1) {
    const number = Number(value) || 0;
    const fixed = number.toFixed(digits).replace(/\.?0+$/, '');
    const [whole, fraction] = fixed.split('.');
    return fraction ? `${formatInt(Number(whole))},${fraction}` : formatInt(Number(whole));
}

/* 192 → «3 мин 12 с»; меньше минуты — «45 с». */
export function formatDuration(seconds) {
    const total = Math.max(0, Math.round(Number(seconds) || 0));
    const minutes = Math.floor(total / 60);
    const rest = total % 60;
    if (!minutes) return `${rest}${NBSP}с`;
    return rest ? `${minutes}${NBSP}мин ${rest}${NBSP}с` : `${minutes}${NBSP}мин`;
}

function parseIsoDate(iso) {
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ''));
    if (!match) return null;
    return { year: Number(match[1]), month: Number(match[2]), day: Number(match[3]) };
}

/* «2026-02-14» → «14 февраля». */
export function dayMonth(iso) {
    const date = parseIsoDate(iso);
    return date ? `${date.day}${NBSP}${MONTHS_GENITIVE[date.month - 1]}` : '';
}

/* День недели даты (0 — понедельник), без часовых поясов. */
export function weekdayOf(iso) {
    const date = parseIsoDate(iso);
    if (!date) return null;
    return (new Date(Date.UTC(date.year, date.month - 1, date.day)).getUTCDay() + 6) % 7;
}

export function monthName(monthKey) {
    const index = Number(String(monthKey || '').slice(5, 7)) - 1;
    return MONTHS[index] || '';
}

/* Сколько суток шли бы разговоры подряд: до 10 — с десятыми, дальше — целыми. */
export function continuousDaysLabel(days) {
    const value = Number(days) || 0;
    const shown = value < 10 ? Math.round(value * 10) / 10 : Math.round(value);
    return { value: shown, text: formatDecimal(shown), unit: plural(shown, ['день', 'дня', 'дней']) };
}

/* Последний день, до которого шли бы разговоры, начнись они 1 января: 26,9 суток → «27 января». */
export function continuousUntil(year, days) {
    const whole = Math.max(1, Math.ceil(Number(days) || 0));
    const date = new Date(Date.UTC(year, 0, whole));
    return `${date.getUTCDate()}${NBSP}${MONTHS_GENITIVE[date.getUTCMonth()]}`;
}

/* То же, но разговоры начались не 1 января, а в день since (звонки ОП — из «Касаний» с 01.10): 3,2 суток с
 * 1 октября → «4 октября». */
export function continuousFrom(sinceIso, days) {
    const since = parseIsoDate(sinceIso);
    if (!since) return '';
    const whole = Math.max(1, Math.ceil(Number(days) || 0));
    const date = new Date(Date.UTC(since.year, since.month - 1, since.day + whole - 1));
    return `${date.getUTCDate()}${NBSP}${MONTHS_GENITIVE[date.getUTCMonth()]}`;
}

/* «Без пауз с … по …»: с 1 января — по году, со дня since — с него (звонки известны не за весь год). */
function continuousSpan(year, sinceIso, days) {
    return sinceIso
        ? `с ${dayMonth(sinceIso)} по ${continuousFrom(sinceIso, days)}`
        : `с 1${NBSP}января по ${continuousUntil(year, days)}`;
}

export function daysInYear(year) {
    return (year % 4 === 0 && year % 100 !== 0) || year % 400 === 0 ? 366 : 365;
}

/* «Кто вы в этом году»: код образа приходит с сервера (rules.pick_archetype), слова — здесь. */
export const ARCHETYPES = {
    voice: { title: 'Голос линии', icon: 'voice' },
    sprinter: { title: 'Спринтер', icon: 'sprinter' },
    soul: { title: 'Душевный собеседник', icon: 'soul' },
    marathon: { title: 'Марафонец', icon: 'marathon' },
    quality: { title: 'Эталон качества', icon: 'quality' },
    rookie: { title: 'Новая звезда', icon: 'rookie' },
    steady: { title: 'Надёжное плечо', icon: 'steady' },
    // Чат-менеджер (владелец 13.12.2026: «теперь для чат-менеджеров и супервайзеров»).
    chat_master: { title: 'Мастер переписки', icon: 'chat' },
    lightning: { title: 'Молния', icon: 'sprinter' },
    favorite: { title: 'Любимец клиентов', icon: 'heart' },
    // Супервайзер.
    captain: { title: 'Капитан команды', icon: 'team' },
    engine: { title: 'Мотор команды', icon: 'rocket' },
    listener: { title: 'Чуткое ухо', icon: 'headphones' },
    mentor: { title: 'Наставник', icon: 'mentor' },
    keeper: { title: 'Хранитель качества', icon: 'quality' },
    pillar: { title: 'Опора отдела', icon: 'steady' },
    // Руководитель СЗоВ или ОП (владелец 15.12.2026): образ по своим числам — сравнивать не с кем.
    dept_captain: { title: 'Капитан отдела', icon: 'team' },
    dept_growth: { title: 'Архитектор роста', icon: 'rocket' },
    dept_quality: { title: 'Гарант качества', icon: 'badge' },
};

/* Оператор, у которого за год только чаты: верификатор ОП без звонков (владелец 18.12.2026 — в итогах верификатора
 * не было его чатов). Оценивали его чаты, а не разговоры. */
function chatsOnly(review) {
    return (review?.chats?.total || 0) > 0 && !((review?.calls?.total || 0) > 0) && !((review?.talk?.minutes || 0) > 0);
}

/* Почему именно этот образ — одной фразой из тех же чисел, что на экранах. */
export function archetypeReason(review) {
    const code = review?.archetype?.code;
    const top = review?.archetype?.top_percent;
    const talk = review?.talk || {};
    const calls = review?.calls || {};
    const shifts = review?.shifts || {};
    switch (code) {
        case 'voice':
            return `Вас слышали чаще всех: по времени разговоров вы в топ-${top}% операторов iGroup.`;
        case 'sprinter':
            return `Звонок за звонком — ${formatDecimal(calls.per_hour)} в час. По темпу вы в топ-${top}%.`;
        case 'soul':
            return `Вы не торопите людей: средний разговор — ${formatDuration(talk.avg_call_seconds)}. Топ-${top}% по вниманию к собеседнику.`;
        case 'marathon': {
            const count = `${formatInt(shifts.days)} ${plural(shifts.days, ['смена', 'смены', 'смен'])}`;
            return lateSince(review, shifts.since)
                ? `С ${dayMonth(shifts.since)} — ${count}: топ-${top}% по выходам на линию.`
                : `${count} за год — топ-${top}% по выходам на линию.`;
        }
        case 'quality':
            return `Средняя оценка ваших ${chatsOnly(review) ? 'чатов' : 'разговоров'} — ${formatDecimal(review?.quality?.avg)}%. Это топ-${top}% операторов.`;
        case 'rookie': {
            if ((calls.total || 0) > 0) {
                return `Первый год в iGroup — и уже ${formatInt(calls.total)} ${plural(calls.total, ['звонок', 'звонка', 'звонков'])} на вашем счету.`;
            }
            // Чатнику и верификатору — его чаты, СВ — его команда: «0 минут на связи» у них не про работу.
            const chats = review?.chats?.total || 0;
            if (chats > 0) {
                return `Первый год в iGroup — и уже ${formatInt(chats)} ${plural(chats, ['чат', 'чата', 'чатов'])} на вашем счету.`;
            }
            const team = review?.team?.size || 0;
            if (review?.kind === 'sv' && team > 0) {
                return `Первый год в iGroup — и уже команда из ${formatInt(team)} ${plural(team, ['человека', 'человек', 'человек'])}.`;
            }
            return `Первый год в iGroup — и уже ${formatInt(talk.minutes)} ${plural(talk.minutes, ['минута', 'минуты', 'минут'])} на связи.`;
        }
        case 'chat_master': {
            const chats = review.chats?.total;
            // Верификатор ОП: чаты в портале — с 1 сентября («Воронка ОП»), а не за весь год.
            return lateSince(review, review.chats?.since)
                ? `С ${dayMonth(review.chats.since)} вы ответили в ${formatInt(chats)} ${inChats(chats)} — по числу чатов это топ-${top}%.`
                : `${formatInt(chats)} ${plural(chats, ['чат', 'чата', 'чатов'])} за год — по числу чатов вы в топ-${top}%.`;
        }
        case 'lightning':
            return `Клиенты ждали вашего ответа в среднем ${formatDuration(review.response?.avg_seconds)}. Быстрее — только у ${Math.max(0, top - 1)}% коллег.`;
        case 'favorite':
            return `Клиенты ставили вам в среднем ${formatDecimal(review.rating?.avg, 2)} из ${review.rating?.scale || 5}. Это топ-${top}% чат-менеджеров.`;
        case 'captain':
            return `${formatInt(review.team?.size)} ${plural(review.team?.size, ['оператор', 'оператора', 'операторов'])} в команде за год — одна из самых больших команд iGroup.`;
        case 'engine':
            return review.sv_kind === 'chats'
                ? `Ваша команда — в топ-${top}% по числу чатов: клиенты не ждали.`
                : `Ваша команда — в топ-${top}% по числу звонков: линия не умолкала.`;
        case 'listener':
            return review.sv_kind === 'chats'
                ? `${formatInt(review.evaluations?.count)} ${plural(review.evaluations?.count, ['чат', 'чата', 'чатов'])} вы прочитали и оценили сами — топ-${top}% супервайзеров.`
                : `${formatInt(review.evaluations?.count)} ${plural(review.evaluations?.count, ['звонок', 'звонка', 'звонков'])} вы прослушали и оценили сами — топ-${top}% супервайзеров.`;
        case 'mentor':
            return `${formatInt(review.feedbacks?.count)} ${plural(review.feedbacks?.count, ['разбор', 'разбора', 'разборов'])} с операторами за год — вы растите команду.`;
        case 'keeper':
            return `Средняя оценка вашей команды — ${formatDecimal(review.team_quality?.avg)}%. Это топ-${top}% команд iGroup.`;
        case 'pillar': {
            const size = review.team?.size || 0;
            return size ? `Целый год вы вели команду из ${formatInt(size)} ${plural(size, ['человека', 'человек', 'человек'])} — на вас держится отдел.` : 'Целый год вы держали отдел — на вас можно положиться.';
        }
        case 'dept_captain': {
            const people = review.team?.people || 0;
            return `Целый год вы вели ${review.department_label || 'отдел'}: ${formatInt(people)} ${plural(people, ['человек', 'человека', 'человек'])} — и всё держится на вас.`;
        }
        case 'dept_growth': {
            const newcomers = review.team?.newcomers || 0;
            return `В этом году к вам пришли ${formatInt(newcomers)} ${plural(newcomers, ['новичок', 'новичка', 'новичков'])} — ${review.department_label || 'отдел'} растёт вместе с вами.`;
        }
        case 'dept_quality':
            return `Средний балл отдела — ${formatDecimal(review.quality?.avg)}% по ${formatInt(review.quality?.count)} ${plural(review.quality?.count, ['оценке', 'оценкам', 'оценкам'])}. Качество — ваша подпись.`;
        case 'steady':
        default: {
            const months = activeMonths(review);
            // Месяцы считаются по звонкам и чатам; у ОП звонки — только с 01.10 («Касания»), у верификатора их нет
            // вовсе — тогда по сменам, иначе «3 месяца на линии» у человека, отработавшего весь год.
            const shifts = review.shifts?.days || 0;
            if (shifts && (months === 0 || lateSince(review, review.calls?.since))) {
                return `${formatInt(shifts)} ${plural(shifts, ['смена', 'смены', 'смен'])} на линии — на вас можно положиться.`;
            }
            return `${months} ${plural(months, ['месяц', 'месяца', 'месяцев'])} на линии — на вас можно положиться.`;
        }
    }
}

export function activeMonths(review) {
    return (review?.months || []).filter((item) => (item.calls || 0) > 0 || (item.talk_minutes || 0) > 0 || (item.chats || 0) > 0).length;
}

/* «в 1 чате», «в 12 чатах». */
function inChats(value) {
    const number = Math.abs(Number(value) || 0);
    return number % 10 === 1 && number % 100 !== 11 ? 'чате' : 'чатах';
}

/* Сутки или годы непрерывного разговора — у команды СВ разговоров бывает больше, чем на год. */
export function continuousLabel(days) {
    const value = Number(days) || 0;
    if (value >= 365) {
        const years = Math.round((value / 365) * 10) / 10;
        return { value: years, text: formatDecimal(years), unit: plural(years, ['год', 'года', 'лет']), years: true };
    }
    return { ...continuousDaysLabel(value), years: false };
}

/* Цвета глав — из брендбука iGroup: синий #0C3BA3, оранжевый #FF8C19 и дополнительная палитра (стр. 17).
 * На оранжевом заголовки белые, а знак — синий с белыми точками (гайд, стр. 6). */
// num — цвет больших чисел, plate — подложка подписей и плашек.
export const THEMES = {
    blue: { bg: '#0C3BA3', fg: '#FFFFFF', sub: 'rgba(255,255,255,0.8)', num: '#FFFFFF', accent: '#FF8C19', idle: 'rgba(255,255,255,0.2)', plate: 'rgba(255,255,255,0.12)', logo: 'onBlue', track: 'rgba(255,255,255,0.32)' },
    orange: { bg: '#FF8C19', fg: '#FFFFFF', sub: 'rgba(255,255,255,0.94)', num: '#0C3BA3', accent: '#0C3BA3', idle: 'rgba(255,255,255,0.42)', plate: 'rgba(255,255,255,0.2)', logo: 'onOrange', track: 'rgba(255,255,255,0.45)' },
    sky: { bg: '#1D81C4', fg: '#FFFFFF', sub: 'rgba(255,255,255,0.86)', num: '#FFFFFF', accent: '#FFE299', idle: 'rgba(255,255,255,0.22)', plate: 'rgba(255,255,255,0.16)', logo: 'white', track: 'rgba(255,255,255,0.34)' },
    yellow: { bg: '#FFB700', fg: '#0C3BA3', sub: 'rgba(12,59,163,0.86)', num: '#0C3BA3', accent: '#0C3BA3', idle: 'rgba(12,59,163,0.16)', plate: 'rgba(255,255,255,0.4)', logo: 'blue', track: 'rgba(12,59,163,0.25)' },
    light: { bg: '#FAFAFA', fg: '#0C3BA3', sub: '#426DCC', num: '#0C3BA3', accent: '#FF8C19', idle: '#D9E2F7', plate: '#E9EEFB', logo: 'main', track: 'rgba(12,59,163,0.18)' },
};

/* Состав историй. Главы: вступление (синий) → «на связи» (оранжевый) → звонки (голубой) → смены (жёлтый)
 * → оценки (светлый, если есть) → главное (синий). auto — экран листается сам через столько мс;
 * gate — ждёт нажатия («распаковать»). Экран без чисел не показывается. */
export function buildSlides(review) {
    if (!review || !review.has_data) {
        return [{ id: 'empty', theme: 'blue', kind: 'empty', year: review?.year }];
    }
    if (review.kind === 'chat') return buildChatSlides(review);
    if (review.kind === 'sv') return buildSvSlides(review);
    if (review.kind === 'head') return buildHeadSlides(review);
    return buildOperatorSlides(review);
}

function opening(review) {
    const lineOperator = (review.kind === 'operator' || !review.kind) && !chatsOnly(review);
    return [
        // Гарнитура — у оператора линии; чат-менеджеру, верификатору без звонков и СВ — фирменные шары (их модели — в
        // главах дальше).
        { id: 'hello', theme: 'blue', kind: 'hello', auto: 3800, firstName: review.person?.first_name || '',
          model: lineOperator ? 'headset' : 'spheres' },
        { id: 'badge', theme: 'blue', kind: 'badge', gate: true, year: review.year },
    ];
}

function finale(review, tiles) {
    const archetype = ARCHETYPES[review.archetype?.code] || ARCHETYPES.steady;
    return [
        { id: 'main-title', theme: 'blue', kind: 'chapter', auto: 3200, title: 'А теперь — к самому главному', decor: 'sunrise' },
        { id: 'archetype', theme: 'blue', kind: 'archetype', lead: `Кто вы в${NBSP}${review.year}-м?`, title: archetype.title, icon: archetype.icon, reason: archetypeReason(review) },
        { id: 'summary', theme: 'blue', kind: 'summary', year: review.year, archetype: archetype.title, name: review.person?.name || '', tiles: tiles.filter(Boolean).slice(0, 4) },
    ];
}

function peakSlide(theme, busiest, forms, tail) {
    if (!busiest) return null;
    const weekday = weekdayOf(busiest.date);
    const value = busiest.calls ?? busiest.chats ?? 0;
    return {
        id: 'peak', theme, kind: 'peak', lead: 'Самый жаркий день', date: busiest.date, dayText: dayMonth(busiest.date),
        weekday: weekday === null ? '' : WEEKDAYS[weekday],
        note: `${formatInt(value)} ${plural(value, forms)} ${tail}`,
    };
}

function monthsSlide(theme, review, field, forms) {
    const values = (review.months || []).map((item) => (field === 'contacts' ? (item.calls || 0) + (item.chats || 0) : item[field] || 0));
    const bestIndex = review.best_month ? Number(review.best_month.month.slice(5, 7)) - 1 : -1;
    const best = bestIndex >= 0 ? values[bestIndex] : 0;
    if (!best) return null;
    return {
        id: 'months', theme, kind: 'months', lead: 'Ваш месяц —', title: monthName(review.best_month.month), months: values, best: bestIndex,
        note: `${formatInt(best)} ${plural(best, forms)} — больше, чем в любом другом месяце`,
    };
}

function shiftsSlide(shifts) {
    if (!(shifts?.days > 0)) return null;
    const rows = [];
    if (shifts.hours) rows.push({ value: formatInt(shifts.hours), text: `${plural(shifts.hours, ['час', 'часа', 'часов'])} на линии` });
    if ((shifts.longest_streak || 0) >= 3) {
        rows.push({ value: formatInt(shifts.longest_streak), text: `${plural(shifts.longest_streak, ['день', 'дня', 'дней'])} подряд — самая длинная серия` });
    }
    return {
        id: 'shifts', theme: 'yellow', kind: 'shifts', lead: 'Вы выходили на линию', value: shifts.days,
        unit: plural(shifts.days, ['смена', 'смены', 'смен']), rows, weekday: shifts.favorite_weekday,
        weekdayText: shifts.favorite_weekday === null || shifts.favorite_weekday === undefined
            ? '' : `Чаще всего — по ${WEEKDAYS_PLURAL[shifts.favorite_weekday]}`,
        note: shifts.top_percent ? `Топ-${shifts.top_percent}% по числу смен` : '',
    };
}

/* Чат-менеджер: чаты → скорость ответа → оценки клиентов → смены → образ. */
function buildChatSlides(review) {
    const chats = review.chats || {};
    const slides = [...opening(review)];
    slides.push(
        { id: 'chat-title', theme: 'orange', kind: 'chapter', auto: 3200, title: 'Чат за чатом', decor: 'chat' },
        {
            id: 'chat-total', theme: 'orange', kind: 'number', lead: 'В этом году вы ответили в', value: chats.total, unit: inChats(chats.total),
            chips: chats.per_shift ? [`≈${formatInt(chats.per_shift)} за смену`] : [],
            note: chats.top_percent ? `Вы в топ-${chats.top_percent}% чат-менеджеров по числу чатов` : '', decor: 'chat',
        },
        messagesSlide(review),
        peakSlide('orange', chats.busiest_day, ['чат', 'чата', 'чатов'], 'за одну смену — ваш рекорд года'),
        monthsSlide('orange', review, 'chats', ['чат', 'чата', 'чатов']),
    );
    if (review.response?.avg_seconds) {
        slides.push({
            id: 'speed', theme: 'sky', kind: 'speed', lead: 'Клиенты ждали вашего ответа в среднем', seconds: review.response.avg_seconds,
            note: review.response.top_percent ? `Вы в топ-${review.response.top_percent}% самых быстрых чат-менеджеров` : '',
        });
    }
    if (review.rating) {
        slides.push({
            id: 'rating', theme: 'light', kind: 'rating', lead: 'Клиенты оценили ваши чаты', value: review.rating.avg, scale: review.rating.scale || 5,
            countText: `${formatInt(review.rating.count)} ${plural(review.rating.count, ['оценка', 'оценки', 'оценок'])} за год`,
            note: review.rating.top_percent ? `Это топ-${review.rating.top_percent}% чат-менеджеров iGroup` : '',
        });
    }
    // Про чаты (владелец 13.12.2026: «у чат-менеджера должно быть про чаты»), но с отработанными часами
    // («им нужно добавить в статистику и отработанные часы») — смены здесь «в чатах», а не «на линии».
    slides.push(chatHoursSlide(review.shifts));
    const hours = review.shifts?.hours || 0;
    slides.push(...finale(review, [
        (chats.total || 0) > 0 && { value: formatInt(chats.total), text: plural(chats.total, ['чат', 'чата', 'чатов']) },
        review.messages && { value: formatInt(review.messages.total), text: plural(review.messages.total, ['сообщение', 'сообщения', 'сообщений']) },
        hours > 0
            ? { value: formatInt(hours), text: `${plural(hours, ['час', 'часа', 'часов'])} отработано` }
            : review.response?.avg_seconds && { value: formatDuration(review.response.avg_seconds), text: 'среднее время ответа' },
        review.rating && { value: `${formatDecimal(review.rating.avg, 2)}`, text: `оценка клиентов из ${review.rating.scale || 5}` },
    ]));
    return slides.filter(Boolean);
}

function chatHoursSlide(shifts) {
    if (!shifts || !((shifts.hours || 0) > 0 || (shifts.days || 0) > 0)) return null;
    const rows = [];
    const byHours = (shifts.hours || 0) > 0;
    if (byHours && shifts.days) rows.push({ value: formatInt(shifts.days), text: `${plural(shifts.days, ['смена', 'смены', 'смен'])} в чатах` });
    if ((shifts.longest_streak || 0) >= 3) {
        rows.push({ value: formatInt(shifts.longest_streak), text: `${plural(shifts.longest_streak, ['день', 'дня', 'дней'])} подряд — самая длинная серия` });
    }
    return {
        id: 'chat-hours', theme: 'yellow', kind: 'shifts',
        lead: byHours ? 'За год вы отработали' : 'Вы выходили в чаты', value: byHours ? shifts.hours : shifts.days,
        unit: byHours ? plural(shifts.hours, ['час', 'часа', 'часов']) : plural(shifts.days, ['смена', 'смены', 'смен']),
        rows, weekday: shifts.favorite_weekday,
        weekdayText: shifts.favorite_weekday === null || shifts.favorite_weekday === undefined
            ? '' : `Чаще всего — по ${WEEKDAYS_PLURAL[shifts.favorite_weekday]}`,
        note: shifts.top_percent ? `Топ-${shifts.top_percent}% по числу смен` : '',
    };
}

/* «С какого дня»: архив Chat2Desk и Syntony у сообщений, «Касания» у звонков ОП — не за весь год. С середины
 * января — «за год». */
function lateSince(review, iso) {
    const date = String(iso || '');
    return Boolean(date) && date > `${review.year}-01-15`;
}

function sinceLead(review, iso, yearLead, sinceWord) {
    return lateSince(review, iso) ? `С ${dayMonth(iso)} ${sinceWord}` : yearLead;
}

function messagesSlide(review) {
    const messages = review.messages;
    if (!messages || !(messages.total > 0)) return null;
    return {
        id: 'chat-messages', theme: 'orange', kind: 'number', model: 'chat',
        lead: sinceLead(review, messages.since, 'За год в ваших чатах было', 'в ваших чатах было'),
        value: messages.total, unit: plural(messages.total, ['сообщение', 'сообщения', 'сообщений']),
        chips: messages.per_chat ? [`≈${formatInt(messages.per_chat)} в каждом чате`] : [],
        note: '',
    };
}

/* Часы прослушки СВ: до 10 часов — с десятыми, дальше — целыми; меньше часа — в минутах. */
function listenedValue(minutes) {
    const value = Number(minutes) || 0;
    if (value < 60) return { value, text: formatInt(value), unit: plural(value, ['минуту', 'минуты', 'минут']), hours: value / 60 };
    const hours = value / 60;
    const shown = hours < 10 ? Math.round(hours * 10) / 10 : Math.round(hours);
    return { value: shown, text: formatDecimal(shown), unit: plural(shown, ['час', 'часа', 'часов']), hours };
}

/* Супервайзер: команда → её работа → его оценки и разборы → качество команды → звезда команды → образ.
 * sv_kind (сервер, rules.compose_sv): 'chats' — в его группах только чатники и верификаторы, всё про чаты;
 * 'calls' — остальные, всё про звонки, чатов нет (владелец 13.12.2026). */
function buildSvSlides(review) {
    const team = review.team || {};
    const chatsMode = review.sv_kind === 'chats';
    const slides = [...opening(review)];
    if ((team.size || 0) > 0) {
        slides.push(
            { id: 'team-title', theme: 'sky', kind: 'chapter', auto: 3200, title: 'Ваша команда', decor: 'team' },
            {
                id: 'team-size', theme: 'sky', kind: 'team', lead: 'За год в вашей команде было', value: team.size,
                unit: plural(team.size, ['оператор', 'оператора', 'операторов']), initials: team.initials || [],
                note: team.current ? `Сейчас с вами — ${formatInt(team.current)} ${plural(team.current, ['человек', 'человека', 'человек'])}` : '',
            },
        );
        if (chatsMode) {
            if ((team.chats || 0) > 0) {
                slides.push({
                    id: 'team-chats', theme: 'sky', kind: 'number', model: 'chat', lead: 'Вместе ваша команда ответила в', value: team.chats,
                    unit: inChats(team.chats),
                    note: team.contacts_top_percent ? `По числу чатов ваша команда в топ-${team.contacts_top_percent}% iGroup` : '',
                });
            }
            if (team.messages && team.messages.total > 0) {
                slides.push({
                    id: 'team-messages', theme: 'sky', kind: 'number', model: 'spheres',
                    lead: sinceLead(review, team.messages.since, 'За год в чатах команды было', 'в чатах команды было'),
                    value: team.messages.total, unit: plural(team.messages.total, ['сообщение', 'сообщения', 'сообщений']), note: '',
                });
            }
            slides.push(monthsSlide('sky', review, 'chats', ['чат', 'чата', 'чатов']));
            if (team.response_seconds) {
                slides.push({ id: 'team-speed', theme: 'sky', kind: 'speed', lead: 'Клиенты ждали ответа вашей команды в среднем', seconds: team.response_seconds, note: '' });
            }
            if (team.rating) {
                slides.push({
                    id: 'team-rating', theme: 'light', kind: 'rating', lead: 'Клиенты оценили чаты вашей команды', value: team.rating.avg,
                    scale: team.rating.scale || 5,
                    countText: `${formatInt(team.rating.count)} ${plural(team.rating.count, ['оценка', 'оценки', 'оценок'])} за год`, note: '',
                });
            }
        } else {
            if ((team.minutes || 0) > 0) {
                const label = continuousLabel(team.continuous_days);
                slides.push(
                    {
                        id: 'team-minutes', theme: 'sky', kind: 'number',
                        lead: sinceLead(review, team.since, 'Вместе ваша команда разговаривала', 'ваша команда разговаривала'),
                        value: team.minutes,
                        unit: plural(team.minutes, ['минуту', 'минуты', 'минут']),
                        note: team.contacts_top_percent ? `По числу звонков ваша команда в топ-${team.contacts_top_percent}% iGroup` : '',
                    },
                    {
                        id: 'team-days', theme: 'sky', kind: 'yearDots', lead: 'Это', value: label.value, valueText: label.text, unit: label.unit,
                        tail: 'непрерывного разговора', filled: label.years ? daysInYear(review.year) : Math.max(1, Math.round(label.value)),
                        total: daysInYear(review.year),
                        note: label.years
                            ? 'Если сложить все разговоры команды, они шли бы без пауз больше года'
                            : `Если сложить все разговоры команды, они шли бы без пауз ${continuousSpan(review.year, team.since, team.continuous_days)}`,
                    },
                );
            }
            if (!lateSince(review, team.since)) slides.push(monthsSlide('sky', review, 'calls', ['звонок', 'звонка', 'звонков']));
        }
    }
    const ev = review.evaluations;
    if (ev || review.feedbacks) {
        slides.push({ id: 'mentor-title', theme: 'orange', kind: 'chapter', auto: 3200, title: 'Вы — наставник', decor: chatsMode ? 'chat' : 'headset' });
        if (ev) {
            slides.push({
                id: 'evaluations', theme: 'orange', kind: 'number', lead: 'За год вы оценили', value: ev.count,
                unit: chatsMode ? plural(ev.count, ['чат', 'чата', 'чатов']) : plural(ev.count, ['звонок', 'звонка', 'звонков']),
                chips: ev.avg !== null && ev.avg !== undefined ? [`средний балл — ${formatDecimal(ev.avg)}%`] : [],
                note: ev.top_percent ? `Вы в топ-${ev.top_percent}% супервайзеров по числу оценок` : '',
            });
            if (!chatsMode && ev.listened_minutes > 0) {
                const listened = listenedValue(ev.listened_minutes);
                const shifts = Math.floor(listened.hours / 8);
                slides.push({
                    id: 'listened', theme: 'orange', kind: 'number', model: 'headset',
                    lead: ev.listened_complete ? 'Вы прослушали' : 'Вы прослушали не меньше', value: listened.value, valueText: listened.text,
                    unit: `${listened.unit} разговоров`,
                    chips: [
                        ev.longest_minutes && `самый долгий — ${formatInt(ev.longest_minutes)}${NBSP}мин`,
                        shifts >= 1 && `это ${formatInt(shifts)} ${plural(shifts, ['рабочая смена', 'рабочие смены', 'рабочих смен'])}`,
                    ].filter(Boolean),
                    note: '',
                });
            }
            if (chatsMode && ev.chat_messages > 0) {
                slides.push({
                    id: 'evaluated-chats', theme: 'orange', kind: 'number', model: 'chat', lead: 'В оценённых чатах вы прочитали',
                    value: ev.chat_messages, unit: plural(ev.chat_messages, ['сообщение', 'сообщения', 'сообщений']), note: '',
                });
            }
        }
        if (review.feedbacks) {
            const hours = Math.round((review.feedbacks.minutes || 0) / 60);
            slides.push({
                id: 'feedbacks', theme: 'orange', kind: 'number', lead: 'Вы провели', value: review.feedbacks.count,
                unit: plural(review.feedbacks.count, ['разбор', 'разбора', 'разборов']) + ' с операторами',
                chips: hours > 0 ? [`≈${formatInt(hours)} ${plural(hours, ['час', 'часа', 'часов'])} обратной связи`] : [],
                note: review.feedbacks.top_percent ? `Вы в топ-${review.feedbacks.top_percent}% наставников iGroup` : '',
            });
        }
    }
    if (review.team_quality) {
        slides.push({
            id: 'team-quality', theme: 'light', kind: 'quality',
            lead: chatsMode ? 'Чаты вашей команды оценили' : 'Звонки вашей команды оценили',
            countText: `${formatInt(review.team_quality.count)} ${plural(review.team_quality.count, ['раз', 'раза', 'раз'])}`,
            value: review.team_quality.avg,
            note: review.team_quality.top_percent ? `Это топ-${review.team_quality.top_percent}% команд iGroup` : '',
        });
    }
    if (review.star) {
        const forms = { minutes: ['минута', 'минуты', 'минут'], chats: ['чат', 'чата', 'чатов'], calls: ['звонок', 'звонка', 'звонков'] }[review.star.metric];
        const tail = review.star.metric === 'minutes' ? ' на связи' : '';
        slides.push({
            id: 'star', theme: 'blue', kind: 'star', lead: 'Звезда вашей команды', title: review.star.name,
            reason: `${formatInt(review.star.value)} ${plural(review.star.value, forms)}${tail} — больше всех в команде`,
        });
    }
    const evTile = ev && { value: formatInt(ev.count), text: plural(ev.count, ['оценка', 'оценки', 'оценок']) };
    slides.push(...finale(review, chatsMode ? [
        (team.size || 0) > 0 && { value: formatInt(team.size), text: `${plural(team.size, ['оператор', 'оператора', 'операторов'])} в команде` },
        (team.chats || 0) > 0 && { value: formatInt(team.chats), text: `${plural(team.chats, ['чат', 'чата', 'чатов'])} команды` },
        evTile,
        ev?.chat_messages > 0
            ? { value: formatInt(ev.chat_messages), text: `${plural(ev.chat_messages, ['сообщение', 'сообщения', 'сообщений'])} прочитано` }
            : review.feedbacks && { value: formatInt(review.feedbacks.count), text: plural(review.feedbacks.count, ['разбор', 'разбора', 'разборов']) },
    ] : [
        (team.size || 0) > 0 && { value: formatInt(team.size), text: `${plural(team.size, ['оператор', 'оператора', 'операторов'])} в команде` },
        (team.minutes || 0) > 0 && { value: formatInt(team.minutes), text: `${plural(team.minutes, ['минута', 'минуты', 'минут'])} команды на связи` },
        evTile,
        ev?.listened_minutes > 0
            ? { value: listenedValue(ev.listened_minutes).text, text: `${listenedValue(ev.listened_minutes).unit} прослушки` }
            : review.feedbacks && { value: formatInt(review.feedbacks.count), text: plural(review.feedbacks.count, ['разбор', 'разбора', 'разборов']) },
    ]));
    return slides.filter(Boolean);
}

/* Оператор линии: разговоры → звонки → чаты → смены → оценки → образ (первый вариант, 11.12.2026). Чаты — у верификатора
 * ОП (владелец 18.12.2026): в портале они с 1 сентября («Воронка ОП», потом Syntony) — подписи «с 1 сентября». */
function buildOperatorSlides(review) {
    const year = review.year;
    const talk = review.talk || {};
    const calls = review.calls || {};
    const chats = review.chats || {};
    const shifts = review.shifts || {};
    const slides = [...opening(review)];
    if ((talk.minutes || 0) > 0) {
        const days = continuousDaysLabel(talk.continuous_days);
        slides.push(
            { id: 'talk-title', theme: 'orange', kind: 'chapter', auto: 3200, title: 'Вы были на связи', decor: 'rings' },
            {
                id: 'talk-minutes', theme: 'orange', kind: 'number',
                lead: sinceLead(review, talk.since, 'В этом году вы разговаривали', 'вы разговаривали'),
                value: talk.minutes, unit: plural(talk.minutes, ['минуту', 'минуты', 'минут']),
                note: talk.top_percent ? `Вы в топ-${talk.top_percent}% самых разговорчивых операторов iGroup` : '',
            },
            (talk.minutes >= 24 * 60)
                ? {
                    id: 'talk-days', theme: 'orange', kind: 'yearDots', lead: 'Это', value: days.value, valueText: days.text,
                    unit: days.unit, tail: 'непрерывного разговора', filled: Math.max(1, Math.round(days.value)),
                    total: daysInYear(year),
                    note: `Если сложить все разговоры, они шли бы без пауз ${continuousSpan(year, talk.since, talk.continuous_days)}`,
                }
                : {
                    id: 'talk-days', theme: 'orange', kind: 'yearDots', lead: 'Это', value: Math.round(talk.minutes / 60),
                    valueText: formatInt(Math.round(talk.minutes / 60)),
                    unit: plural(Math.round(talk.minutes / 60), ['час', 'часа', 'часов']), tail: 'непрерывного разговора',
                    filled: Math.max(1, Math.round(talk.minutes / 60)), total: 24, perRow: 6,
                    note: 'Круги — 24 часа одних суток',
                },
        );
    }
    if ((calls.total || 0) > 0) {
        const chips = [];
        if (calls.per_shift) chips.push(`≈${formatInt(calls.per_shift)} за смену`);
        if (talk.avg_call_seconds) chips.push(`${formatDuration(talk.avg_call_seconds)} — средний разговор`);
        slides.push(
            { id: 'calls-title', theme: 'sky', kind: 'chapter', auto: 3200, title: 'Звонок за звонком', decor: 'keypad' },
            {
                id: 'calls-total', theme: 'sky', kind: 'number', lead: sinceLead(review, calls.since, 'На вашем счету', 'на вашем счету'),
                value: calls.total,
                unit: plural(calls.total, ['звонок', 'звонка', 'звонков']), chips,
                note: calls.top_percent ? `Вы в топ-${calls.top_percent}% по числу звонков` : '',
            },
        );
        if (calls.busiest_day) {
            const weekday = weekdayOf(calls.busiest_day.date);
            slides.push({
                id: 'calls-peak', theme: 'sky', kind: 'peak', lead: 'Самый жаркий день',
                date: calls.busiest_day.date, dayText: dayMonth(calls.busiest_day.date),
                weekday: weekday === null ? '' : WEEKDAYS[weekday],
                note: `${formatInt(calls.busiest_day.calls)} ${plural(calls.busiest_day.calls, ['звонок', 'звонка', 'звонков'])} за одну смену — ${
                    lateSince(review, calls.since) ? `ваш рекорд с ${dayMonth(calls.since)}` : 'ваш рекорд года'}`,
            });
        }
        // Звонки известны не за весь год (ОП — «Касания» с 01.10) — «ваш месяц» среди трёх не итог года.
        if (!lateSince(review, calls.since) && review.best_month && (review.best_month.calls || 0) > 0) {
            slides.push({
                id: 'calls-months', theme: 'sky', kind: 'months', lead: 'Ваш месяц —', title: monthName(review.best_month.month),
                months: (review.months || []).map((item) => item.calls || 0), best: Number(review.best_month.month.slice(5, 7)) - 1,
                note: `${formatInt(review.best_month.calls)} ${plural(review.best_month.calls, ['звонок', 'звонка', 'звонков'])} — больше, чем в любом другом месяце`,
            });
        }
    }
    if ((chats.total || 0) > 0) {
        slides.push(
            { id: 'chat-title', theme: 'orange', kind: 'chapter', auto: 3200, title: 'Чат за чатом', decor: 'chat' },
            {
                id: 'chat-total', theme: 'orange', kind: 'number', lead: sinceLead(review, chats.since, 'В этом году вы ответили в', 'вы ответили в'),
                value: chats.total, unit: inChats(chats.total),
                chips: chats.per_shift ? [`≈${formatInt(chats.per_shift)} за смену`] : [],
                note: chats.top_percent ? `Вы в топ-${chats.top_percent}% верификаторов по числу чатов` : '', decor: 'chat',
            },
        );
        const peak = peakSlide('orange', chats.busiest_day, ['чат', 'чата', 'чатов'],
            `за одну смену — ${lateSince(review, chats.since) ? `ваш рекорд с ${dayMonth(chats.since)}` : 'ваш рекорд года'}`);
        if (peak) slides.push({ ...peak, id: 'chat-peak' });
    }
    if ((shifts.days || 0) > 0) {
        const rows = [];
        if (shifts.hours) rows.push({ value: formatInt(shifts.hours), text: `${plural(shifts.hours, ['час', 'часа', 'часов'])} на линии` });
        if ((shifts.longest_streak || 0) >= 3) {
            rows.push({ value: formatInt(shifts.longest_streak), text: `${plural(shifts.longest_streak, ['день', 'дня', 'дней'])} подряд — самая длинная серия` });
        }
        slides.push({
            // Смены верификатора, у которого раньше чатов ни одной смены нет (часы тоже пишутся с осени), — «с …».
            id: 'shifts', theme: 'yellow', kind: 'shifts', lead: sinceLead(review, shifts.since, 'Вы выходили на линию', 'вы выходили на линию'),
            value: shifts.days, unit: plural(shifts.days, ['смена', 'смены', 'смен']), rows,
            weekday: shifts.favorite_weekday,
            weekdayText: shifts.favorite_weekday === null || shifts.favorite_weekday === undefined
                ? '' : `Чаще всего — по ${WEEKDAYS_PLURAL[shifts.favorite_weekday]}`,
            note: shifts.top_percent ? `Топ-${shifts.top_percent}% по числу смен` : '',
        });
    }
    if (review.quality) {
        slides.push({
            id: 'quality', theme: 'light', kind: 'quality', lead: chatsOnly(review) ? 'Ваши чаты оценили' : 'Ваши разговоры оценили',
            countText: `${formatInt(review.quality.count)} ${plural(review.quality.count, ['раз', 'раза', 'раз'])}`,
            value: review.quality.avg,
            note: review.quality.top_percent ? `Это топ-${review.quality.top_percent}% операторов iGroup` : '',
        });
    }
    slides.push(...finale(review, [
        (talk.minutes || 0) > 0 && { value: formatInt(talk.minutes), text: `${plural(talk.minutes, ['минута', 'минуты', 'минут'])} на связи` },
        (calls.total || 0) > 0 && { value: formatInt(calls.total), text: plural(calls.total, ['звонок', 'звонка', 'звонков']) },
        (chats.total || 0) > 0 && { value: formatInt(chats.total), text: plural(chats.total, ['чат', 'чата', 'чатов']) },
        (shifts.days || 0) > 0 && { value: formatInt(shifts.days), text: plural(shifts.days, ['смена', 'смены', 'смен']) },
        !lateSince(review, calls.since) && review.best_month && (review.best_month.calls || 0) > 0
            && { value: monthName(review.best_month.month), text: 'лучший месяц' },
    ]));
    return slides;
}

/* Руководитель СЗоВ или ОП (владелец 15.12.2026: «такие же итоги для руководителя сзов и оп», вариант А): отдел →
 * на связи (звонки, чаты) → самый жаркий день → часы → качество и разборы → лучшая команда и звёзды → образ.
 * У ОП звонки — из «Касаний» с 1 октября: подписи «с 1 октября», без «вашего месяца»; чаты — верификаторов, с 1 сентября. */
function buildHeadSlides(review) {
    const team = review.team || {};
    const talk = review.talk || {};
    const calls = review.calls || {};
    const chats = review.chats;
    const hours = review.hours || {};
    const label = review.department_label || 'отделе';
    const slides = [...opening(review)];
    if ((team.people || 0) > 0) {
        const notes = [];
        if (team.current) notes.push(`сейчас — ${formatInt(team.current)}`);
        if (team.supervisors) notes.push(`${formatInt(team.supervisors)} ${plural(team.supervisors, ['супервайзер', 'супервайзера', 'супервайзеров'])}`);
        slides.push(
            { id: 'dept-title', theme: 'sky', kind: 'chapter', auto: 3200, title: 'Ваш отдел', decor: 'team' },
            {
                id: 'dept-team', theme: 'sky', kind: 'team', lead: `За год в ${label} работали`, value: team.people,
                unit: plural(team.people, ['человек', 'человека', 'человек']), initials: team.initials || [],
                note: notes.length ? notes.join(', ').replace(/^./, (letter) => letter.toUpperCase()) : '',
            },
        );
        if ((team.newcomers || 0) > 0) {
            slides.push({
                id: 'dept-newcomers', theme: 'sky', kind: 'number', model: 'spheres', lead: 'В этом году в отдел пришли',
                value: team.newcomers, unit: plural(team.newcomers, ['новичок', 'новичка', 'новичков']), note: '',
            });
        }
    }
    if ((talk.minutes || 0) > 0 || (calls.total || 0) > 0 || (chats?.total || 0) > 0) {
        slides.push({ id: 'dept-talk-title', theme: 'orange', kind: 'chapter', auto: 3200, title: 'Отдел на связи', decor: 'rings' });
    }
    if ((talk.minutes || 0) > 0) {
        const span = continuousLabel(talk.continuous_days);
        slides.push(
            {
                id: 'dept-minutes', theme: 'orange', kind: 'number',
                lead: sinceLead(review, talk.since, 'Вместе отдел разговаривал', 'отдел разговаривал'),
                value: talk.minutes, unit: plural(talk.minutes, ['минуту', 'минуты', 'минут']), note: '',
            },
            {
                id: 'dept-days', theme: 'orange', kind: 'yearDots', lead: 'Это', value: span.value, valueText: span.text, unit: span.unit,
                tail: 'непрерывного разговора', filled: span.years ? daysInYear(review.year) : Math.max(1, Math.round(span.value)),
                total: daysInYear(review.year),
                note: span.years
                    ? 'Если сложить все разговоры отдела, они шли бы без пауз больше года'
                    : `Если сложить все разговоры отдела, они шли бы без пауз ${continuousSpan(review.year, talk.since, talk.continuous_days)}`,
            },
        );
    }
    if ((calls.total || 0) > 0) {
        slides.push({
            id: 'dept-calls', theme: 'sky', kind: 'number', model: 'handset',
            lead: sinceLead(review, calls.since, 'За год в отделе было', 'в отделе было'),
            value: calls.total, unit: plural(calls.total, ['звонок', 'звонка', 'звонков']), note: '',
        });
    }
    if (chats && chats.total > 0) {
        // У ОП чаты — верификаторов, в портале с 1 сентября (владелец 18.12.2026).
        slides.push({
            id: 'dept-chats', theme: 'sky', kind: 'number', model: 'chat', lead: sinceLead(review, chats.since, 'Отдел ответил в', 'отдел ответил в'),
            value: chats.total, unit: inChats(chats.total), note: '',
        });
        if (chats.response_seconds) {
            slides.push({ id: 'dept-speed', theme: 'sky', kind: 'speed', lead: 'Клиенты ждали ответа в среднем', seconds: chats.response_seconds, note: '' });
        }
        if (chats.rating) {
            slides.push({
                id: 'dept-rating', theme: 'light', kind: 'rating', lead: 'Клиенты оценили чаты отдела', value: chats.rating.avg,
                scale: chats.rating.scale || 5,
                countText: `${formatInt(chats.rating.count)} ${plural(chats.rating.count, ['оценка', 'оценки', 'оценок'])} за год`, note: '',
            });
        }
    }
    const busiest = review.busiest_day;
    if (busiest) {
        const both = (busiest.calls || 0) > 0 && (busiest.chats || 0) > 0;
        const forms = both ? ['обращение', 'обращения', 'обращений'] : (busiest.chats ? ['чат', 'чата', 'чатов'] : ['звонок', 'звонка', 'звонков']);
        const weekday = weekdayOf(busiest.date);
        slides.push({
            id: 'peak', theme: 'sky', kind: 'peak', lead: 'Самый жаркий день отдела', date: busiest.date, dayText: dayMonth(busiest.date),
            weekday: weekday === null ? '' : WEEKDAYS[weekday],
            note: `${formatInt(busiest.contacts)} ${plural(busiest.contacts, forms)} за один день — ${lateSince(review, calls.since) ? `рекорд с ${dayMonth(calls.since)}` : 'рекорд года'}`,
        });
    }
    if (!lateSince(review, calls.since)) slides.push(monthsSlide('sky', review, 'contacts', ['обращение', 'обращения', 'обращений']));
    if ((hours.total || 0) > 0) {
        slides.push({
            id: 'dept-hours', theme: 'yellow', kind: 'number', lead: 'Все вместе вы отработали', value: hours.total,
            unit: plural(hours.total, ['час', 'часа', 'часов']),
            chips: hours.shifts ? [`${formatInt(hours.shifts)} ${plural(hours.shifts, ['смена', 'смены', 'смен'])}`] : [], note: '',
        });
    }
    if (review.quality || review.feedbacks || review.best_team) {
        slides.push({ id: 'dept-quality-title', theme: 'orange', kind: 'chapter', auto: 3200, title: 'Качество отдела', decor: 'headset' });
        if (review.quality) {
            slides.push({
                id: 'dept-quality', theme: 'light', kind: 'quality', lead: 'Работу отдела оценили',
                countText: `${formatInt(review.quality.count)} ${plural(review.quality.count, ['раз', 'раза', 'раз'])}`,
                value: review.quality.avg, note: '',
            });
        }
        if (review.feedbacks) {
            const feedbackHours = Math.round((review.feedbacks.minutes || 0) / 60);
            slides.push({
                id: 'dept-feedbacks', theme: 'orange', kind: 'number', lead: 'Супервайзеры провели', value: review.feedbacks.count,
                unit: `${plural(review.feedbacks.count, ['разбор', 'разбора', 'разборов'])} с операторами`,
                chips: feedbackHours > 0 ? [`≈${formatInt(feedbackHours)} ${plural(feedbackHours, ['час', 'часа', 'часов'])} обратной связи`] : [],
                note: '',
            });
        }
        if (review.best_team) {
            slides.push({
                id: 'dept-best-team', theme: 'blue', kind: 'star', lead: 'Лучшая команда отдела', title: review.best_team.name,
                reason: `Средняя оценка команды — ${formatDecimal(review.best_team.avg)}% по ${formatInt(review.best_team.count)} ${plural(review.best_team.count, ['оценке', 'оценкам', 'оценкам'])}`,
            });
        }
    }
    const starForms = { minutes: ['минута', 'минуты', 'минут'], calls: ['звонок', 'звонка', 'звонков'], chats: ['чат', 'чата', 'чатов'] };
    if (review.star) {
        slides.push({
            id: 'star', theme: 'blue', kind: 'star', lead: 'Звезда отдела', title: review.star.name,
            reason: `${formatInt(review.star.value)} ${plural(review.star.value, starForms[review.star.metric])}${review.star.metric === 'minutes' ? ' на связи' : ''} — больше всех в отделе`,
        });
    }
    if (review.chat_star) {
        slides.push({
            id: 'chat-star', theme: 'blue', kind: 'star', lead: 'Мастер переписки отдела', title: review.chat_star.name,
            reason: `${formatInt(review.chat_star.value)} ${plural(review.chat_star.value, starForms.chats)} — больше всех в отделе`,
        });
    }
    slides.push(...finale(review, [
        (team.people || 0) > 0 && { value: formatInt(team.people), text: `${plural(team.people, ['человек', 'человека', 'человек'])} в отделе` },
        (talk.minutes || 0) > 0 && { value: formatInt(talk.minutes), text: `${plural(talk.minutes, ['минута', 'минуты', 'минут'])} на связи` },
        (chats?.total || 0) > 0 && { value: formatInt(chats.total), text: plural(chats.total, ['чат', 'чата', 'чатов']) },
        (hours.total || 0) > 0 && { value: formatInt(hours.total), text: `${plural(hours.total, ['час', 'часа', 'часов'])} работы` },
        review.quality && { value: `${formatDecimal(review.quality.avg)}%`, text: 'средний балл' },
    ]));
    return slides.filter(Boolean);
}
