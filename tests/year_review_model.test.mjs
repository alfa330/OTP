// «Итоги года»: модель историй — сезон (общие примеры с сервером), числа по-русски и состав экранов.
// Сервер сверяет tests/test_year_review.py.

import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
    ARCHETYPES, THEMES, activeMonths, archetypeReason, buildSlides, continuousDaysLabel, continuousLabel, continuousUntil,
    dayMonth, daysInYear, formatDecimal, formatDuration, formatInt, monthName, plural, weekdayOf, yearReviewSeason,
} from '../src/components/year_review/yearReviewModel.js';

const FIXTURE = JSON.parse(readFileSync(new URL('./fixtures/year_review_season.json', import.meta.url), 'utf8'));
const NBSP = ' ';

function review(overrides = {}) {
    return {
        year: 2026,
        period: { from: '2026-01-01', to: '2026-12-11' },
        person: { id: 17, name: 'Арманова Айгерим', first_name: 'Айгерим', department: 'СЗоВ', hire_date: '2024-03-12' },
        has_data: true,
        colleagues: 14,
        talk: { minutes: 39633, continuous_days: 27.5, top_percent: 8, avg_call_seconds: 206 },
        calls: { total: 11527, per_shift: 67, per_hour: 8.6, top_percent: 36, busiest_day: { date: '2026-03-09', calls: 213 } },
        shifts: { days: 172, hours: 1348, longest_streak: 14, favorite_weekday: 3, top_percent: 50 },
        months: Array.from({ length: 12 }, (_, index) => ({
            month: `2026-${String(index + 1).padStart(2, '0')}`, calls: index === 6 ? 1394 : 900, talk_minutes: 3000,
        })),
        best_month: { month: '2026-07', calls: 1394, talk_minutes: 4854 },
        quality: { count: 18, avg: 95, top_percent: 8 },
        archetype: { code: 'voice', top_percent: 8 },
        ...overrides,
    };
}

test('сезон совпадает с сервером: декабрь — этот год, январь — прошлый, по Алматы', () => {
    for (const [moment, expected] of FIXTURE.season) {
        assert.equal(yearReviewSeason(Date.parse(moment)), expected, moment);
    }
});

test('русские формы чисел', () => {
    const forms = ['минута', 'минуты', 'минут'];
    assert.equal(plural(1, forms), 'минута');
    assert.equal(plural(21, forms), 'минута');
    assert.equal(plural(3, forms), 'минуты');
    assert.equal(plural(39633, forms), 'минуты');
    assert.equal(plural(11, forms), 'минут');
    assert.equal(plural(14, forms), 'минут');
    assert.equal(plural(112, forms), 'минут');
    assert.equal(plural(4.6, ['день', 'дня', 'дней']), 'дня');
});

test('числа: разряды неразрывным пробелом, дроби запятой, длительность', () => {
    assert.equal(formatInt(38758), `38${NBSP}758`);
    assert.equal(formatInt(1234567), `1${NBSP}234${NBSP}567`);
    assert.equal(formatInt(999), '999');
    assert.equal(formatDecimal(94.2), '94,2');
    assert.equal(formatDecimal(95), '95');
    assert.equal(formatDecimal(12345.6), `12${NBSP}345,6`);
    assert.equal(formatDuration(206), `3${NBSP}мин 26${NBSP}с`);
    assert.equal(formatDuration(45), `45${NBSP}с`);
    assert.equal(formatDuration(120), `2${NBSP}мин`);
});

test('даты: «9 марта», понедельник, месяц, до какого дня шли бы разговоры', () => {
    assert.equal(dayMonth('2026-03-09'), `9${NBSP}марта`);
    assert.equal(weekdayOf('2026-03-09'), 0);
    assert.equal(weekdayOf('2026-12-10'), 3);
    assert.equal(monthName('2026-07'), 'июль');
    assert.equal(continuousUntil(2026, 27.5), `28${NBSP}января`);
    assert.equal(continuousUntil(2026, 40.2), `10${NBSP}февраля`);
    assert.equal(daysInYear(2026), 365);
    assert.equal(daysInYear(2028), 366);
    assert.deepEqual(continuousDaysLabel(4.63), { value: 4.6, text: '4,6', unit: 'дня' });
    assert.deepEqual(continuousDaysLabel(27.5), { value: 28, text: '28', unit: 'дней' });
});

test('состав историй: главы по порядку, каждая со своей фирменной темой', () => {
    const slides = buildSlides(review());
    assert.deepEqual(slides.map((slide) => slide.id), [
        'hello', 'badge', 'talk-title', 'talk-minutes', 'talk-days', 'calls-title', 'calls-total', 'calls-peak',
        'calls-months', 'shifts', 'quality', 'main-title', 'archetype', 'summary',
    ]);
    slides.forEach((slide) => assert.ok(THEMES[slide.theme], slide.id));
    assert.equal(slides.find((slide) => slide.id === 'badge').gate, true);
    assert.ok(slides.filter((slide) => slide.auto).every((slide) => ['hello', 'talk-title', 'calls-title', 'main-title'].includes(slide.id)));
    const minutes = slides.find((slide) => slide.id === 'talk-minutes');
    assert.equal(minutes.unit, 'минуты');
    assert.match(minutes.note, /топ-8%/);
    const days = slides.find((slide) => slide.id === 'talk-days');
    assert.equal(days.valueText, '28');
    assert.equal(days.filled, 28);
    assert.equal(days.total, 365);
    assert.match(days.note, /по 28 января$/);
    const peak = slides.find((slide) => slide.id === 'calls-peak');
    assert.equal(peak.weekday, 'понедельник');
    assert.match(peak.note, /^213 звонков/);
    const months = slides.find((slide) => slide.id === 'calls-months');
    assert.equal(months.title, 'июль');
    assert.equal(months.best, 6);
    const shifts = slides.find((slide) => slide.id === 'shifts');
    assert.equal(shifts.unit, 'смены');
    assert.equal(shifts.weekdayText, 'Чаще всего — по четвергам');
    assert.equal(slides.find((slide) => slide.id === 'archetype').lead, `Кто вы в${NBSP}2026-м?`);
    const summary = slides.at(-1);
    assert.equal(summary.archetype, 'Голос линии');
    assert.deepEqual(summary.tiles.map((tile) => tile.text), ['минуты на связи', 'звонков', 'смены', 'лучший месяц']);
});

test('без данных — один экран «итоги впереди»; без оценок и без разговоров — без их экранов', () => {
    assert.deepEqual(buildSlides({ year: 2026, has_data: false }).map((slide) => slide.kind), ['empty']);
    const noQuality = buildSlides(review({ quality: null })).map((slide) => slide.id);
    assert.ok(!noQuality.includes('quality'));
    const noTalk = buildSlides(review({ talk: { minutes: 0, continuous_days: 0, top_percent: null, avg_call_seconds: null } }))
        .map((slide) => slide.id);
    assert.ok(!noTalk.includes('talk-minutes') && !noTalk.includes('talk-title'));
    assert.ok(noTalk.includes('calls-total'));
});

test('меньше суток разговоров — экран в часах из 24 кругов', () => {
    const slide = buildSlides(review({ talk: { minutes: 600, continuous_days: 0.4, top_percent: null, avg_call_seconds: 120 } }))
        .find((item) => item.id === 'talk-days');
    assert.equal(slide.valueText, '10');
    assert.equal(slide.unit, 'часов');
    assert.equal(slide.total, 24);
});

test('у каждого образа — название и причина из тех же чисел', () => {
    Object.keys(ARCHETYPES).forEach((code) => {
        const text = archetypeReason(review({ archetype: { code, top_percent: 12 } }));
        assert.ok(text.length > 20, code);
        assert.ok(!text.includes('undefined') && !text.includes('NaN'), `${code}: ${text}`);
    });
    assert.match(archetypeReason(review()), /топ-8% операторов iGroup/);
    assert.match(archetypeReason(review({ archetype: { code: 'rookie', top_percent: null } })), /^Первый год в iGroup — и уже 11 527 звонков/);
    assert.equal(activeMonths(review()), 12);
    assert.match(archetypeReason(review({ archetype: { code: 'steady', top_percent: null } })), /^12 месяцев на линии/);
});

function chatReview(overrides = {}) {
    return {
        kind: 'chat', year: 2026, has_data: true, colleagues: 12,
        person: { id: 41, name: 'Ибраева Жанель', first_name: 'Жанель' },
        chats: { total: 9449, per_shift: 57, top_percent: null, busiest_day: { date: '2026-09-23', chats: 84 } },
        response: { avg_seconds: 24, top_percent: 9 },
        messages: { total: 84213, since: '2026-09-01', per_chat: 9, busiest_day: '2026-10-12' },
        rating: { avg: 4.92, count: 2169, scale: 5, top_percent: 9 },
        shifts: { days: 166, hours: 1288, longest_streak: 2, favorite_weekday: 4, top_percent: 34 },
        months: Array.from({ length: 12 }, (_, index) => ({ month: `2026-${String(index + 1).padStart(2, '0')}`, chats: index === 4 ? 885 : 700 })),
        best_month: { month: '2026-05', chats: 885 },
        archetype: { code: 'lightning', top_percent: 9 },
        ...overrides,
    };
}

function svReview(overrides = {}) {
    return {
        kind: 'sv', sv_kind: 'calls', year: 2026, has_data: true, colleagues: 10,
        person: { id: 31, name: 'Сапарбеков Тимур', first_name: 'Тимур' },
        team: { size: 14, current: 14, minutes: 360740, continuous_days: 250.5, calls: 132278, top_percent: 10,
                contacts_top_percent: 10, initials: ['АА', 'КА', 'ЕБ'] },
        evaluations: { count: 146, avg: 91.6, listened_minutes: 2214, listened_complete: true, longest_minutes: 47, top_percent: 10 },
        feedbacks: { count: 52, minutes: 1765, top_percent: 10 },
        team_quality: { count: 302, avg: 90.5, top_percent: 40 },
        star: { name: 'Арманова Айгерим', first_name: 'Айгерим', metric: 'minutes', value: 39633 },
        months: Array.from({ length: 12 }, (_, index) => ({ month: `2026-${String(index + 1).padStart(2, '0')}`, calls: index === 6 ? 13098 : 10000, talk_minutes: 30000 })),
        best_month: { month: '2026-07', calls: 13098, talk_minutes: 30000 },
        archetype: { code: 'captain', top_percent: 10 },
        ...overrides,
    };
}

test('чат-менеджер: про чаты и отработанные часы — без смен «на линии»', () => {
    const slides = buildSlides(chatReview());
    assert.deepEqual(slides.map((slide) => slide.id), [
        'hello', 'badge', 'chat-title', 'chat-total', 'chat-messages', 'peak', 'months', 'speed', 'rating', 'chat-hours',
        'main-title', 'archetype', 'summary',
    ]);
    const hours = slides.find((slide) => slide.id === 'chat-hours');
    assert.equal(hours.lead, 'За год вы отработали');
    assert.equal(hours.unit, 'часов');
    assert.deepEqual(hours.rows.map((row) => row.text), ['смен в чатах']);
    assert.equal(hours.weekdayText, 'Чаще всего — по пятницам');
    const noHours = buildSlides(chatReview({ shifts: { ...chatReview().shifts, hours: 0 } })).find((slide) => slide.id === 'chat-hours');
    assert.equal(noHours.lead, 'Вы выходили в чаты');
    assert.equal(noHours.unit, 'смен');
    const messages = slides.find((slide) => slide.id === 'chat-messages');
    assert.equal(messages.lead, `С 1${NBSP}сентября в ваших чатах было`);
    assert.equal(messages.unit, 'сообщений');  // 84 213 — на «13»
    assert.deepEqual(messages.chips, ['≈9 в каждом чате']);
    const yearLong = buildSlides(chatReview({ messages: { total: 21, since: '2026-01-03', per_chat: null } })).find((slide) => slide.id === 'chat-messages');
    assert.equal(yearLong.lead, 'За год в ваших чатах было');
    assert.equal(yearLong.unit, 'сообщение');
    slides.forEach((slide) => assert.ok(THEMES[slide.theme], slide.id));
    assert.equal(slides[0].model, 'spheres');
    const total = slides.find((slide) => slide.id === 'chat-total');
    assert.equal(total.lead, 'В этом году вы ответили в');
    assert.equal(total.unit, 'чатах');
    assert.equal(buildSlides(chatReview({ chats: { ...chatReview().chats, total: 21 } })).find((slide) => slide.id === 'chat-total').unit, 'чате');
    assert.match(slides.find((slide) => slide.id === 'peak').note, /^84 чата за одну смену/);
    assert.equal(slides.find((slide) => slide.id === 'months').title, 'май');
    assert.equal(slides.find((slide) => slide.id === 'speed').seconds, 24);
    const rating = slides.find((slide) => slide.id === 'rating');
    assert.equal(rating.countText, `2${NBSP}169 оценок за год`);
    assert.equal(slides.find((slide) => slide.id === 'archetype').title, 'Молния');
    assert.deepEqual(slides.at(-1).tiles.map((tile) => tile.text), ['чатов', 'сообщений', 'часов отработано', 'оценка клиентов из 5']);
    assert.match(archetypeReason(chatReview()), /24\u00A0с\. Быстрее — только у 8% коллег\./);
});

test('чат-менеджер без оценок, времени ответа и сообщений — без их экранов', () => {
    const ids = buildSlides(chatReview({ rating: null, response: null, messages: null })).map((slide) => slide.id);
    assert.ok(!ids.includes('rating') && !ids.includes('speed') && !ids.includes('chat-messages'));
});

test('супервайзер по звонкам: команда → разговоры → оценки звонков и прослушка → качество → звезда — без чатов', () => {
    const slides = buildSlides(svReview());
    assert.deepEqual(slides.map((slide) => slide.id), [
        'hello', 'badge', 'team-title', 'team-size', 'team-minutes', 'team-days', 'months', 'mentor-title', 'evaluations',
        'listened', 'feedbacks', 'team-quality', 'star', 'main-title', 'archetype', 'summary',
    ]);
    const evaluations = slides.find((slide) => slide.id === 'evaluations');
    assert.equal(evaluations.lead, 'За год вы оценили');
    assert.equal(evaluations.unit, 'звонков');
    assert.deepEqual(evaluations.chips, ['средний балл — 91,6%']);
    assert.equal(slides.find((slide) => slide.id === 'team-quality').lead, 'Звонки вашей команды оценили');
    assert.ok(!JSON.stringify(slides).includes('чат'), 'у СВ по звонкам чатов нет');
    const listened = slides.find((slide) => slide.id === 'listened');
    assert.equal(listened.lead, 'Вы прослушали');
    assert.equal(listened.valueText, '37');
    assert.equal(listened.unit, 'часов разговоров');
    assert.deepEqual(listened.chips, [`самый долгий — 47${NBSP}мин`, 'это 4 рабочие смены']);
    const partial = buildSlides(svReview({ evaluations: { ...svReview().evaluations, listened_complete: false, listened_minutes: 90 } }))
        .find((slide) => slide.id === 'listened');
    assert.equal(partial.lead, 'Вы прослушали не меньше');
    assert.equal(partial.valueText, '1,5');
    assert.equal(partial.unit, 'часа разговоров');

    slides.forEach((slide) => assert.ok(THEMES[slide.theme], slide.id));
    assert.equal(slides.find((slide) => slide.id === 'team-title').theme, 'sky');   // оранжевая фишка СВ видна на голубом
    assert.equal(slides.find((slide) => slide.id === 'mentor-title').theme, 'orange');
    const size = slides.find((slide) => slide.id === 'team-size');
    assert.equal(size.unit, 'операторов');
    assert.equal(size.note, 'Сейчас с вами — 14 человек');
    const days = slides.find((slide) => slide.id === 'team-days');
    assert.equal(days.valueText, '251');
    assert.equal(days.unit, 'день');
    assert.match(days.note, /по 8\u00A0сентября$/);
    assert.equal(slides.find((slide) => slide.id === 'feedbacks').unit, 'разборов с операторами'.replace('разборов', 'разбора'));
    assert.deepEqual(slides.find((slide) => slide.id === 'feedbacks').chips, [`≈29 часов обратной связи`]);
    assert.equal(slides.find((slide) => slide.id === 'star').reason, `39${NBSP}633 минуты на связи — больше всех в команде`);
    assert.equal(slides.find((slide) => slide.id === 'months').note, `13${NBSP}098 звонков — больше, чем в любом другом месяце`);
    assert.deepEqual(slides.at(-1).tiles.map((tile) => tile.text), ['операторов в команде', 'минут команды на связи', 'оценок', 'часов прослушки']);
});

test('команда, разговаривавшая больше года, — в годах; команда чатов — в чатах', () => {
    assert.deepEqual(continuousLabel(511), { value: 1.4, text: '1,4', unit: 'года', years: true });
    assert.equal(continuousLabel(27.5).years, false);
    const years = buildSlides(svReview({ team: { ...svReview().team, minutes: 735840, continuous_days: 511 } }))
        .find((slide) => slide.id === 'team-days');
    assert.equal(years.unit, 'года');
    assert.equal(years.filled, 365);
});

test('супервайзер чатников и верификаторов: всё про чаты, звонков нет', () => {
    const review = svReview({
        sv_kind: 'chats',
        team: { size: 12, current: 12, chats: 9500, top_percent: null, contacts_top_percent: null, initials: ['ЖИ', 'АС'],
                messages: { total: 282507, since: '2026-09-01' }, rating: { avg: 4.81, count: 21480, scale: 5 }, response_seconds: 41 },
        evaluations: { count: 64, avg: 88.2, chat_messages: 1310, top_percent: null },
        star: { name: 'Ибраева Жанель', first_name: 'Жанель', metric: 'chats', value: 9449 },
        months: Array.from({ length: 12 }, (_, index) => ({ month: `2026-${String(index + 1).padStart(2, '0')}`, chats: index === 4 ? 9000 : 7000 })),
        best_month: { month: '2026-05', chats: 9000 },
        archetype: { code: 'pillar', top_percent: null },
    });
    const slides = buildSlides(review);
    assert.deepEqual(slides.map((slide) => slide.id), [
        'hello', 'badge', 'team-title', 'team-size', 'team-chats', 'team-messages', 'months', 'team-speed', 'team-rating',
        'mentor-title', 'evaluations', 'evaluated-chats', 'feedbacks', 'team-quality', 'star', 'main-title', 'archetype', 'summary',
    ]);
    assert.equal(slides.find((slide) => slide.id === 'team-chats').unit, 'чатах');
    assert.equal(slides.find((slide) => slide.id === 'team-messages').lead, `С 1${NBSP}сентября в чатах команды было`);
    assert.equal(slides.find((slide) => slide.id === 'evaluations').unit, 'чата');
    assert.equal(slides.find((slide) => slide.id === 'mentor-title').decor, 'chat');
    assert.equal(slides.find((slide) => slide.id === 'team-quality').lead, 'Чаты вашей команды оценили');
    assert.equal(slides.find((slide) => slide.id === 'star').reason, `9${NBSP}449 чатов — больше всех в команде`);
    assert.deepEqual(slides.at(-1).tiles.map((tile) => tile.text), ['операторов в команде', 'чатов команды', 'оценки', 'сообщений прочитано']);
    const text = JSON.stringify(slides);
    assert.ok(!/звон|разговарива|прослуш/.test(text), 'у СВ чатников звонков нет');
});

test('каждый образ всех трёх ролей — с названием и причиной без пустот', () => {
    const reviews = { chat_master: chatReview, lightning: chatReview, favorite: chatReview,
        captain: svReview, engine: svReview, listener: svReview, mentor: svReview, keeper: svReview, pillar: svReview };
    Object.entries(reviews).forEach(([code, make]) => {
        assert.ok(ARCHETYPES[code], code);
        const text = archetypeReason(make({ archetype: { code, top_percent: 12 } }));
        assert.ok(text.length > 20 && !text.includes('undefined') && !text.includes('NaN'), `${code}: ${text}`);
    });
});


test('ОП: звонки из «Касаний» с 1 октября — подписи «с 1 октября», без «вашего месяца» (владелец 14.12.2026)', () => {
    const since = '2026-10-01';
    const slides = buildSlides(review({
        talk: { minutes: 9000, continuous_days: 6.25, top_percent: null, avg_call_seconds: 150, since },
        calls: { total: 3600, per_shift: 60, per_hour: 7.5, top_percent: null, since, busiest_day: { date: '2026-11-03', calls: 120 } },
    }));
    const byId = Object.fromEntries(slides.map((slide) => [slide.id, slide]));
    assert.equal(byId['talk-minutes'].lead, `С 1${NBSP}октября вы разговаривали`);
    assert.equal(byId['talk-days'].note, `Если сложить все разговоры, они шли бы без пауз с 1${NBSP}октября по 7${NBSP}октября`);
    assert.equal(byId['calls-total'].lead, `С 1${NBSP}октября на вашем счету`);
    assert.match(byId['calls-peak'].note, new RegExp(`ваш рекорд с 1${NBSP}октября$`));
    assert.equal(byId['calls-months'], undefined);
    const summary = slides.find((slide) => slide.id === 'summary');
    assert.ok(!JSON.stringify(summary).includes('лучший месяц'));
    // «Надёжное плечо» — по сменам года, а не «3 месяца» звонков из «Касаний».
    const steady = review({
        calls: { total: 3600, since, busiest_day: null }, talk: { minutes: 9000, continuous_days: 6.25, since },
        months: Array.from({ length: 12 }, (_, index) => ({ month: `2026-${String(index + 1).padStart(2, '0')}`, calls: index >= 9 ? 1200 : 0, talk_minutes: 0 })),
        archetype: { code: 'steady', top_percent: null },
    });
    assert.equal(archetypeReason(steady), '172 смены на линии — на вас можно положиться.');
    // Весь год — по-прежнему «В этом году» и «ваш рекорд года».
    const year = Object.fromEntries(buildSlides(review()).map((slide) => [slide.id, slide]));
    assert.equal(year['talk-minutes'].lead, 'В этом году вы разговаривали');
    assert.match(year['calls-peak'].note, /ваш рекорд года$/);
    assert.ok(year['calls-months']);
});

test('ОП: верификатор без звонков — итоги из смен', () => {
    const ids = buildSlides(review({
        talk: { minutes: 0, continuous_days: 0, top_percent: null, avg_call_seconds: null, since: null },
        calls: { total: 0, per_shift: null, per_hour: null, top_percent: null, since: null, busiest_day: null },
        months: [], best_month: null, quality: null, archetype: { code: 'steady', top_percent: null },
    })).map((slide) => slide.id);
    assert.ok(ids.includes('shifts'));
    assert.ok(!ids.some((id) => id.startsWith('talk') || id.startsWith('calls')));
});

test('СВ ОП: разговоры команды с 1 октября — без «вашего месяца»', () => {
    const slides = buildSlides(svReview({
        team: { ...svReview().team, minutes: 4320, continuous_days: 3, since: '2026-10-01' },
    }));
    const byId = Object.fromEntries(slides.map((slide) => [slide.id, slide]));
    assert.equal(byId['team-minutes'].lead, `С 1${NBSP}октября ваша команда разговаривала`);
    assert.match(byId['team-days'].note, new RegExp(`с 1${NBSP}октября по 3${NBSP}октября$`));
    assert.equal(byId.months, undefined);
    assert.ok(Object.fromEntries(buildSlides(svReview()).map((slide) => [slide.id, slide])).months);
});

function headReview(overrides = {}) {
    return {
        kind: 'head', year: 2026, has_data: true, department_label: 'СЗоВ',
        person: { id: 70, name: 'Ару Руководитель', first_name: 'Ару' },
        team: { people: 140, current: 120, newcomers: 38, supervisors: 9, initials: ['АА', 'КА'] },
        talk: { minutes: 360740, continuous_days: 250.5, since: null },
        calls: { total: 132278, since: null },
        chats: { total: 52000, rating: { avg: 4.86, count: 3200, scale: 5 }, response_seconds: 41 },
        hours: { total: 182000, shifts: 23000 },
        busiest_day: { date: '2026-03-09', contacts: 1200, calls: 900, chats: 300 },
        months: Array.from({ length: 12 }, (_, index) => ({ month: `2026-${String(index + 1).padStart(2, '0')}`, calls: 10000, chats: index === 6 ? 6000 : 4000, talk_minutes: 30000 })),
        best_month: { month: '2026-07', calls: 10000, chats: 6000, talk_minutes: 30000 },
        quality: { count: 3020, avg: 90.5 }, feedbacks: { count: 520, minutes: 17650 },
        star: { name: 'Арманова Айгерим', first_name: 'Айгерим', metric: 'minutes', value: 39633 },
        chat_star: { name: 'Ибраева Жанель', first_name: 'Жанель', metric: 'chats', value: 9449 },
        best_team: { name: 'Сапарбеков Тимур', first_name: 'Тимур', avg: 93.1, count: 410 },
        archetype: { code: 'dept_quality', top_percent: null },
        ...overrides,
    };
}

test('руководитель: отдел → на связи → чаты → день → часы → качество → звёзды → образ (владелец 15.12.2026)', () => {
    const slides = buildSlides(headReview());
    assert.deepEqual(slides.map((slide) => slide.id), [
        'hello', 'badge', 'dept-title', 'dept-team', 'dept-newcomers', 'dept-talk-title', 'dept-minutes', 'dept-days',
        'dept-calls', 'dept-chats', 'dept-speed', 'dept-rating', 'peak', 'months', 'dept-hours', 'dept-quality-title',
        'dept-quality', 'dept-feedbacks', 'dept-best-team', 'star', 'chat-star', 'main-title', 'archetype', 'summary',
    ]);
    const byId = Object.fromEntries(slides.map((slide) => [slide.id, slide]));
    assert.equal(byId['dept-team'].lead, 'За год в СЗоВ работали');
    assert.equal(byId['dept-team'].note, 'Сейчас — 120, 9 супервайзеров');
    assert.equal(byId.peak.note, `1${NBSP}200 обращений за один день — рекорд года`);
    assert.equal(byId.archetype.title, 'Гарант качества');
    assert.equal(byId.archetype.reason, 'Средний балл отдела — 90,5% по 3 020 оценкам. Качество — ваша подпись.'.replace(' 020', `${NBSP}020`));
    assert.equal(byId.summary.tiles.length, 4);
});

test('руководитель ОП: звонки из «Касаний» с 1 октября, без чатов и «вашего месяца»', () => {
    const since = '2026-10-01';
    const slides = buildSlides(headReview({
        department_label: 'ОП', chats: null, chat_star: null, best_month: null,
        talk: { minutes: 13595, continuous_days: 9.4, since }, calls: { total: 3616, since },
        busiest_day: { date: '2026-10-30', contacts: 120, calls: 120, chats: 0 },
        archetype: { code: 'dept_growth', top_percent: null },
    }));
    const byId = Object.fromEntries(slides.map((slide) => [slide.id, slide]));
    assert.equal(byId['dept-minutes'].lead, `С 1${NBSP}октября отдел разговаривал`);
    assert.equal(byId['dept-calls'].lead, `С 1${NBSP}октября в отделе было`);
    assert.equal(byId.peak.note, `120 звонков за один день — рекорд с 1${NBSP}октября`);
    assert.equal(byId.months, undefined);
    assert.equal(byId['dept-chats'], undefined);
    assert.equal(byId.archetype.reason, 'В этом году к вам пришли 38 новичков — ОП растёт вместе с вами.');
});

/* Верификатор ОП (владелец 18.12.2026: у верификатора в итогах «не все данные … проверь по сообщениям»): его чаты —
 * из «Воронки ОП» и «Учёта часов», в портале с 1 сентября. */
function verifierReview(overrides = {}) {
    return review({
        person: { id: 241, name: 'Верификаторова Адия', first_name: 'Адия', department: 'Отдел продаж', hire_date: '2026-02-11' },
        talk: { minutes: 0, continuous_days: 0, top_percent: null, avg_call_seconds: null, since: '2026-03-01' },
        calls: { total: 0, per_shift: null, per_hour: null, top_percent: null, since: '2026-03-01', busiest_day: null },
        chats: { total: 2522, since: '2026-09-01', per_shift: 49, top_percent: null, busiest_day: { date: '2026-10-14', chats: 120 } },
        shifts: { days: 52, hours: 282, longest_streak: 9, favorite_weekday: 0, top_percent: 25, since: '2026-09-01' },
        months: Array.from({ length: 12 }, (_, index) => ({ month: `2026-${String(index + 1).padStart(2, '0')}`, calls: 0, talk_minutes: 0 })),
        best_month: null,
        quality: { count: 50, avg: 95.9, top_percent: 21 },
        archetype: { code: 'quality', top_percent: 21 },
        ...overrides,
    });
}

test('верификатор: чаты с 1 сентября, смены «с 1 сентября», оценки чатов — без звонков и разговоров', () => {
    const slides = buildSlides(verifierReview());
    assert.deepEqual(slides.map((slide) => slide.id), [
        'hello', 'badge', 'chat-title', 'chat-total', 'chat-peak', 'shifts', 'quality', 'main-title', 'archetype', 'summary',
    ]);
    slides.forEach((slide) => assert.ok(THEMES[slide.theme], slide.id));
    const byId = Object.fromEntries(slides.map((slide) => [slide.id, slide]));
    assert.equal(byId.hello.model, 'spheres');  // гарнитура — у тех, кто звонит
    assert.equal(byId['chat-total'].lead, `С 1${NBSP}сентября вы ответили в`);
    assert.equal(byId['chat-total'].value, 2522);
    assert.equal(byId['chat-total'].unit, 'чатах');
    assert.deepEqual(byId['chat-total'].chips, ['≈49 за смену']);
    assert.equal(byId['chat-peak'].note, `120 чатов за одну смену — ваш рекорд с 1${NBSP}сентября`);
    assert.equal(byId['chat-peak'].weekday, 'среда');
    assert.equal(byId.shifts.lead, `С 1${NBSP}сентября вы выходили на линию`);
    assert.equal(byId.quality.lead, 'Ваши чаты оценили');
    assert.equal(byId.archetype.reason, 'Средняя оценка ваших чатов — 95,9%. Это топ-21% операторов.');
    assert.deepEqual(byId.summary.tiles.map((tile) => tile.text), ['чата', 'смены']);
    assert.equal(byId.summary.tiles[0].value, `2${NBSP}522`);
    assert.ok(!/звон|разговарива/.test(JSON.stringify(slides.filter((slide) => slide.id !== 'quality'))), 'звонков у верификатора нет');
    // Место среди верификаторов — в подписи под числом.
    const top = buildSlides(verifierReview({ chats: { ...verifierReview().chats, top_percent: 7 } })).find((slide) => slide.id === 'chat-total');
    assert.equal(top.note, 'Вы в топ-7% верификаторов по числу чатов');
});

test('верификатор: образы — про чаты и смены «с 1 сентября»', () => {
    assert.equal(archetypeReason(verifierReview({ archetype: { code: 'chat_master', top_percent: 7 } })),
        `С 1${NBSP}сентября вы ответили в 2${NBSP}522 чатах — по числу чатов это топ-7%.`);
    assert.equal(archetypeReason(verifierReview({ archetype: { code: 'marathon', top_percent: 25 } })),
        `С 1${NBSP}сентября — 52 смены: топ-25% по выходам на линию.`);
    assert.equal(archetypeReason(verifierReview({ archetype: { code: 'rookie', top_percent: null } })),
        `Первый год в iGroup — и уже 2${NBSP}522 чата на вашем счету.`);
    assert.equal(archetypeReason(verifierReview({ archetype: { code: 'steady', top_percent: null } })),
        '52 смены на линии — на вас можно положиться.');
    // Чат-менеджер и СВ-новички — тоже не «0 минут на связи».
    assert.equal(archetypeReason(chatReview({ archetype: { code: 'rookie', top_percent: null } })),
        `Первый год в iGroup — и уже 9${NBSP}449 чатов на вашем счету.`);
    assert.equal(archetypeReason(svReview({ archetype: { code: 'rookie', top_percent: null } })),
        'Первый год в iGroup — и уже команда из 14 человек.');
    // Без подписи «с …» — прежние тексты «за год».
    assert.equal(archetypeReason(chatReview({ archetype: { code: 'chat_master', top_percent: 9 } })),
        `9${NBSP}449 чатов за год — по числу чатов вы в топ-9%.`);
    assert.equal(archetypeReason(review({ archetype: { code: 'marathon', top_percent: 50 } })),
        '172 смены за год — топ-50% по выходам на линию.');
    assert.equal(archetypeReason(review({ archetype: { code: 'quality', top_percent: 8 } })),
        'Средняя оценка ваших разговоров — 95%. Это топ-8% операторов.');
});

test('верификатор со звонками: и звонки, и чаты; гарнитура и «разговоры» остаются', () => {
    const slides = buildSlides(verifierReview({
        talk: { minutes: 663, continuous_days: 0.5, top_percent: null, avg_call_seconds: 92, since: '2026-03-01' },
        calls: { total: 431, per_shift: 4, per_hour: null, top_percent: null, since: '2026-03-01', busiest_day: { date: '2026-11-03', calls: 40 } },
        archetype: { code: 'chat_master', top_percent: 7 },
    }));
    const ids = slides.map((slide) => slide.id);
    assert.deepEqual(ids.slice(2, 11), ['talk-title', 'talk-minutes', 'talk-days', 'calls-title', 'calls-total', 'calls-peak',
        'chat-title', 'chat-total', 'chat-peak']);
    assert.equal(new Set(ids).size, ids.length, 'id экранов не повторяются');
    const byId = Object.fromEntries(slides.map((slide) => [slide.id, slide]));
    assert.equal(byId.hello.model, 'headset');
    assert.equal(byId.quality.lead, 'Ваши разговоры оценили');
    assert.deepEqual(byId.summary.tiles.map((tile) => tile.text), ['минуты на связи', 'звонок', 'чата', 'смены']);
});

test('руководитель ОП: чаты верификаторов — «с 1 сентября»', () => {
    const slides = buildSlides(headReview({
        department_label: 'ОП', best_month: null,
        talk: { minutes: 13595, continuous_days: 9.4, since: '2026-03-01' }, calls: { total: 3616, since: '2026-03-01' },
        chats: { total: 57210, since: '2026-09-01', rating: null, response_seconds: null },
    }));
    const byId = Object.fromEntries(slides.map((slide) => [slide.id, slide]));
    assert.equal(byId['dept-chats'].lead, `С 1${NBSP}сентября отдел ответил в`);
    assert.equal(byId['dept-chats'].unit, 'чатах');
    assert.equal(byId['dept-speed'], undefined);
    assert.equal(byId['dept-rating'], undefined);
    // СЗоВ — чаты за год, как раньше.
    assert.equal(Object.fromEntries(buildSlides(headReview()).map((slide) => [slide.id, slide]))['dept-chats'].lead, 'Отдел ответил в');
});
