/* Анкета по QR (IC-373): тексты страницы на русском и казахском (владелец 11.12.2026: «на самой анкете сделай
 * переключение языков рус/кз»). Русские варианты ответов и ошибки — те же, что у сервера (jobForm.js, тест сверяет), их
 * здесь не повторяем. Ошибку поля сервер присылает по-русски — страница узнаёт её по тексту (errorKey) и показывает на
 * выбранном языке. Казахский текст — перевод страницы; поправки носителя языка вносить сюда.
 * Язык: из адреса (?lang=kk — QR на казахской карточке), иначе выбранный раньше (localStorage), иначе казахский, если он
 * первый в настройках телефона, иначе русский. */
// С расширением: модуль без React, его гоняют тесты node (tests/job_i18n.test.mjs).
import { ERRORS, LANGUAGES, SHIFTS } from './jobForm.js';

export const LANGS = ['ru', 'kk'];
export const LANG_KEY = 'igroup-job-lang';
export const LANG_LABELS = { ru: 'Рус', kk: 'Қаз' };

const NB = '\u00A0';    // неразрывный пробел: короткое слово не висит в конце строки

export const TEXTS = {
    ru: {
        documentTitle: 'Анкета — оператор контакт-центра iGroup',
        switchLabel: 'Язык анкеты',
        coverTitle: ['Оператор', 'контакт-центра'],
        coverLead: '3 вопроса — 1 минута',
        pills: ['Опыт не нужен', 'Обучение 3 дня', 'Собеседование онлайн или в офисе'],
        steps: [
            { title: 'Сколько тебе лет?' },
            { title: 'Свободно говоришь на казахском и русском?' },
            { title: 'Когда удобно работать?', hint: 'Можно выбрать несколько. Время примерное — точное скажет рекрутер.' },
            { title: 'Куда позвонить?', hint: 'Рекрутер позвонит и позовёт на собеседование — онлайн или в офис.' },
        ],
        progress: (step, total) => `Шаг ${step} из ${total}`,
        ageLabel: 'Возраст',
        ageUnit: 'лет',
        languages: Object.fromEntries(LANGUAGES.map((item) => [item.code, item.label])),
        shifts: Object.fromEntries(SHIFTS.map((item) => [item.code, { label: item.label, time: item.time }])),
        nameLabel: 'Имя',
        namePlaceholder: 'Как тебя зовут',
        phoneLabel: 'Телефон',
        consentLabel: 'Согласие на обработку данных',
        consentNote: 'Чтобы iGroup связалась с тобой по вакансии.',
        back: 'Назад',
        next: 'Далее',
        send: 'Отправить анкету',
        sending: 'Отправляем…',
        thanks: 'Спасибо',
        done: (already) => `Анкета ${already ? 'уже ' : ''}у нас. iGroup свяжется с${NB}тобой и${NB}позовёт на${NB}собеседование${NB}— онлайн или в${NB}офис.`,
        closedTitle: 'Приём анкет закрыт',
        closedText: 'Сейчас мы не набираем по этой анкете. Загляни позже.',
        errors: { ...ERRORS },
        notices: {
            busy: 'Сейчас очень много анкет — попробуй через 10 минут',
            offline: 'Нет связи — проверь интернет и нажми ещё раз',
            failed: 'Не получилось отправить — обнови страницу и попробуй ещё раз',
        },
    },
    kk: {
        documentTitle: 'Анкета — iGroup байланыс орталығының операторы',
        switchLabel: 'Анкета тілі',
        coverTitle: ['Байланыс орталығының', 'операторы'],
        coverLead: '3 сұрақ — 1 минут',
        pills: ['Тәжірибе қажет емес', 'Оқыту — 3 күн', 'Сұхбат онлайн немесе кеңседе'],
        steps: [
            { title: 'Жасың нешеде?' },
            { title: 'Қазақша және орысша еркін сөйлейсің бе?' },
            { title: 'Қай уақытта жұмыс істеу ыңғайлы?', hint: 'Бірнешеуін таңдауға болады. Уақыт шамамен — нақтысын рекрутер айтады.' },
            { title: 'Қай нөмірге хабарласайық?', hint: 'Рекрутер қоңырау шалып, сұхбатқа шақырады — онлайн немесе кеңсеге.' },
        ],
        progress: (step, total) => `${total} қадамның ${step}-қадамы`,
        ageLabel: 'Жасы',
        ageUnit: 'жас',
        languages: { both: 'Иә, екеуінде де', ru: 'Тек орысша', kk: 'Тек қазақша' },
        shifts: {
            morning: { label: 'Таңертең', time: '10:00–14:00' },
            day: { label: 'Күндіз', time: '14:00–18:00' },
            evening: { label: 'Кешке', time: '17:00–21:00' },
            night: { label: 'Түнде', time: '21:00-ден кейін' },
            any: { label: 'Кез келген уақытта', time: 'кез келген ауысым жарайды' },
        },
        nameLabel: 'Аты',
        namePlaceholder: 'Атың кім',
        phoneLabel: 'Телефон',
        consentLabel: 'Деректерді өңдеуге келісім',
        consentNote: 'iGroup саған вакансия бойынша хабарласуы үшін.',
        back: 'Артқа',
        next: 'Әрі қарай',
        send: 'Анкетаны жіберу',
        sending: 'Жіберілуде…',
        thanks: 'Рахмет',
        done: (already) => `Анкетаң бізге ${already ? 'бұрын жеткен' : 'жетті'}. iGroup саған хабарласып, сұхбатқа шақырады${NB}— онлайн немесе кеңсеге.`,
        closedTitle: 'Анкета қабылдау жабық',
        closedText: 'Қазір бұл анкета бойынша қабылдау жоқ. Кейінірек қарап көр.',
        errors: {
            name: 'Атыңды әріппен жаз',
            phone: 'Қазақстандық нөмір керек: +7 7XX XXX XX XX',
            age: 'Жасыңды санмен жаз',
            age_range: 'Жасыңды тексер',
            languages: 'Жауапты таңда',
            shifts: 'Кемінде бір уақытты таңда',
            consent: 'Келісімсіз саған қоңырау шала алмаймыз',
        },
        notices: {
            busy: 'Қазір анкета өте көп — 10 минуттан кейін қайталап көр',
            offline: 'Байланыс жоқ — интернетті тексеріп, қайта бас',
            failed: 'Жіберу сәтсіз аяқталды — бетті жаңартып, қайталап көр',
        },
    },
};

// Текст ошибки (русский — от проверки страницы или от сервера) → ключ ERRORS; незнакомый — как есть.
const ERROR_KEYS = Object.fromEntries(Object.entries(ERRORS).map(([key, text]) => [text, key]));
export const errorText = (lang, text) => TEXTS[lang]?.errors[ERROR_KEYS[text]] ?? text;

// Язык из адреса; иначе выбранный раньше; иначе — по настройкам телефона: казахский первым среди языков → казахский.
export const langFrom = (stored, preferred = [], fromUrl = null) => {
    if (LANGS.includes(fromUrl)) return fromUrl;
    if (LANGS.includes(stored)) return stored;
    const first = preferred.map((item) => String(item || '').toLowerCase()).find(Boolean) || '';
    return first.startsWith('kk') ? 'kk' : 'ru';
};
