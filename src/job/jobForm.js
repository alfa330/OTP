/* Анкета кандидата по QR (задача IC-373) — правила страницы icorehub.kz/job без React: варианты ответов, проверка
 * полей, маска телефона, тело запроса. Коды, подписи и тексты ошибок — те же, что у сервера (hiring/apply.py);
 * tests/test_hiring_apply.py сверяет их буквально, tests/job_form.test.mjs — поведение. */

// Возраст, с которого кандидат подходит (сервер ставит пометку «младше 18» сам — здесь только для сверки).
export const ADULT_AGE = 18;
export const AGE_MIN = 14;
export const AGE_MAX = 80;
export const NAME_MAX = 60;

export const LANGUAGES = [
    { code: 'both', label: 'Да, на обоих' },
    { code: 'ru', label: 'Только на русском' },
    { code: 'kk', label: 'Только на казахском' },
];

// time — примерное время смены под названием (владелец 11.12.2026: «для каждого выбора добавить примерный вариант
// смены»). Из ТЗ ролика: смены с 10:00 до 21:00 или ночью, от 4 часов в день; точное время скажет рекрутер.
export const SHIFTS = [
    { code: 'morning', label: 'Утро', time: '10:00–14:00' },
    { code: 'day', label: 'День', time: '14:00–18:00' },
    { code: 'evening', label: 'Вечер', time: '17:00–21:00' },
    { code: 'night', label: 'Ночь', time: 'после 21:00' },
    // Владелец 11.12.2026: «нужно добавить вариант времени работы, в любое время». Взаимоисключающий с остальными.
    { code: 'any', label: 'В любое время', time: 'подойдёт любая смена' },
];
export const SHIFT_ANY = 'any';

// Поле-ловушка: человек его не видит, заполняет только бот (сервер отвечает «принято» и ничего не заводит).
export const HONEYPOT_FIELD = 'website';

export const ERRORS = {
    name: 'Напиши имя буквами',
    phone: 'Нужен казахстанский номер: +7 7XX XXX XX XX',
    age: 'Укажи возраст числом',
    age_range: 'Проверь возраст',
    languages: 'Выбери ответ',
    shifts: 'Выбери хотя бы одно время',
    consent: 'Без согласия мы не сможем позвонить',
};

// Порядок полей на странице — к первому полю с ошибкой страница прокручивает сама: сначала три вопроса, потом контакты.
export const FIELD_ORDER = ['age', 'languages', 'shifts', 'name', 'phone', 'consent'];

export const emptyForm = () => ({ name: '', phone: '', age: '', languages: null, shifts: [], consent: false, [HONEYPOT_FIELD]: '' });

/* Цифры номера после +7 (не больше 10). «+7» впереди — код страны, ведущая 8 — междугородний префикс: казахстанские
 * номера после +7 начинаются с 7. 11 цифр с 7 впереди в незаполненное поле — вставили номер с кодом страны; в уже
 * заполненном лишняя цифра просто не встаёт, номер не сдвигается. previous — цифры поля до правки. */
export const phoneDigits = (value, previous = '') => {
    const raw = String(value || '');
    let digits = raw.replace(/\D/g, '');
    if (/^\s*\+\s*7/.test(raw)) digits = digits.slice(1);
    else if (digits.startsWith('8')) digits = digits.slice(1);
    else if (digits.length === 11 && digits.startsWith('7') && String(previous || '').length < 10) digits = digits.slice(1);
    return digits.slice(0, 10);
};

// «777 123 45 67» — так номер читается в поле (+7 стоит перед полем).
export const formatPhone = (digits) => {
    const d = phoneDigits(digits);
    return [d.slice(0, 3), d.slice(3, 6), d.slice(6, 8), d.slice(8, 10)].filter(Boolean).join(' ');
};

const NAME_RE = /^[\p{L}]+(?:(?:[-'’ʼ.] ?| )[\p{L}]+)*\.?$/u;

export const cleanName = (value) => String(value || '').normalize('NFC').replace(/\s+/g, ' ').trim();

export const ageValue = (value) => String(value || '').replace(/\D/g, '').slice(0, 2);

/* Ошибки по полям: { поле: текст }. Пусто — можно отправлять. Те же проверки повторяет сервер. */
export const validateForm = (form) => {
    const errors = {};
    const name = cleanName(form.name);
    const letters = [...name].filter((char) => /\p{L}/u.test(char)).length;
    if (name.length < 2 || name.length > NAME_MAX || !NAME_RE.test(name) || letters < 2) errors.name = ERRORS.name;
    const digits = phoneDigits(form.phone);
    if (digits.length !== 10 || !digits.startsWith('7')) errors.phone = ERRORS.phone;
    const age = String(form.age || '').trim();
    if (!/^\d{1,3}$/.test(age)) errors.age = ERRORS.age;
    else if (Number(age) < AGE_MIN || Number(age) > AGE_MAX) errors.age = ERRORS.age_range;
    if (!LANGUAGES.some((item) => item.code === form.languages)) errors.languages = ERRORS.languages;
    if (!Array.isArray(form.shifts) || !form.shifts.length) errors.shifts = ERRORS.shifts;
    if (form.consent !== true) errors.consent = ERRORS.consent;
    return errors;
};

export const firstErrorField = (errors) => FIELD_ORDER.find((field) => errors[field]) || null;

// Выбор времени смен: нажатие добавляет или снимает, порядок — как на странице. «В любое время» снимает отдельные
// смены, отдельная смена — «В любое время» (сервер так же оставляет одно «в любое время»).
export const toggleShift = (shifts, code) => {
    const picked = new Set(shifts || []);
    if (picked.has(code)) picked.delete(code);
    else if (code === SHIFT_ANY) return [SHIFT_ANY];
    else { picked.delete(SHIFT_ANY); picked.add(code); }
    return SHIFTS.map((item) => item.code).filter((item) => picked.has(item));
};

// Одна анкета с устройства (владелец 11.12.2026: «чтобы заполнение было 1 раз с одного устройства, а то можно по
// нескольку раз заполнять»): после отправки браузер помнит её APPLIED_DAYS дней и вместо формы показывает «анкета уже у
// нас». Обойти можно (очистить данные сайта, другой браузер) — это от повторов людьми; повтор с того же телефона сервер и
// так не множит. Запись — время отправки и имя для текста экрана.
export const APPLIED_KEY = 'igroup-job-applied';
export const APPLIED_DAYS = 30;
const DAY_MS = 24 * 60 * 60 * 1000;
export const appliedRecord = (name, now) => JSON.stringify({ at: now, name: String(name || '').slice(0, 40) });
export const appliedFrom = (raw, now) => {
    let data;
    try {
        data = JSON.parse(raw);
    } catch {
        return null;
    }
    const at = Number(data?.at);
    // Запись из будущего (часы переводили) — не верим ей, иначе она держала бы форму закрытой сколько угодно.
    if (!Number.isFinite(at) || at > now + DAY_MS || now - at > APPLIED_DAYS * DAY_MS) return null;
    return { name: typeof data.name === 'string' ? data.name.slice(0, 40) : '' };
};

// Тело POST /api/hiring/apply: ответы анкеты и решение задачи на вычисление.
export const payloadOf = (form, proof) => ({
    form: {
        name: cleanName(form.name),
        phone: `+7${phoneDigits(form.phone)}`,
        age: String(form.age || '').trim(),
        languages: form.languages,
        shifts: [...(form.shifts || [])],
        consent: form.consent === true,
        [HONEYPOT_FIELD]: String(form[HONEYPOT_FIELD] || ''),
    },
    proof,
});

// Первое слово имени — для «Спасибо, Алия!».
export const firstName = (name) => cleanName(name).split(' ')[0] || '';
