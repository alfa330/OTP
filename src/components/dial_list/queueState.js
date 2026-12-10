/*
 * Кому звонить сейчас (владелец, 10.12.2026: «Надо в отображении визуально отображать такие моменты. Исправь во всех
 * разделах которые занимаются обзвоном этот момент»): у файла было «осталось 372», а телефоны операторов писали, что
 * звонить некому — весь остаток ждал третьего звонка по интервалу повтора. Сервер (leads/summary → queue у сводки и у
 * каждого файла, dial_list/service.py: _QUEUE_LEADS_SQL) раскладывает всех, кто ещё в обзвоне, по тем же правилам, что у
 * выдачи. Здесь — чистая логика экрана «База водителей» во всех разделах обзвона (Удаленный КЦ, Тез КЦ, Обзвон СЗоК):
 * части полосы, подписи и время, заголовок карточки, строка шапки и пустой вкладки «Операторы».
 *
 * Слова — как у этапов журнала там, где смысл тот же («У операторов», «Ждут повтора», «Перезвон назначен», «База на
 * паузе»), цвета ожидания, перезвона и паузы — тоже. «Можно звонить» — не «В очереди» журнала: сюда входят и перезвоны,
 * срок которых уже наступил. «Можно звонить» и «У операторов» — не синие, как в журнале: рядом с ними у файла синяя
 * полоса обработанных, и синий цвет путался бы с ней.
 */
import { plural } from './batchFocus.js';

/** Части остатка в порядке полосы. from — ключ времени: с какого момента первые из части станут «можно звонить». */
export const QUEUE_PARTS = Object.freeze([
    { key: 'now', label: 'Можно звонить', bar: 'bg-sky-500', dot: 'bg-sky-500' },
    { key: 'in_lists', label: 'У операторов', bar: 'bg-indigo-400', dot: 'bg-indigo-400' },
    { key: 'waiting', label: 'Ждут повтора', bar: 'bg-amber-400', dot: 'bg-amber-400', from: 'waiting_from' },
    { key: 'callbacks', label: 'Перезвон назначен', bar: 'bg-orange-400', dot: 'bg-orange-400', from: 'callbacks_from' },
    // «Без проверки ЭДО», а не «Ждут проверки»: сюда входят и те, кого проверить не вышло, — у плиток обзвона «провайдер»
    // это две разные плитки («Ждут проверки ЭДО» и «Не проверить ЭДО»), и одно имя на сумму с ними спорило бы.
    { key: 'checking', label: 'Без проверки ЭДО', bar: 'bg-slate-400', dot: 'bg-slate-400' },
    { key: 'paused', label: 'База на паузе', bar: 'bg-slate-200', dot: 'bg-white ring-1 ring-inset ring-slate-400' },
]);

const count = (value) => {
    const n = Math.floor(Number(value));
    return Number.isFinite(n) && n > 0 ? n : 0;
};

const toDate = (value) => {
    if (!value) return null;
    const d = value instanceof Date ? value : new Date(value);
    return Number.isNaN(d.getTime()) ? null : d;
};

const pad2 = (n) => String(n).padStart(2, '0');
const startOfDay = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();

/**
 * queue сервера → числа и время. Не пришёл (старый сервер, пока выкладка не догнала сайт, или не обзваниваемый месяц)
 * — null: разбивку экран не рисует. total — все, кто ещё в обзвоне (у файла — его «осталось»).
 */
export const queueOf = (raw) => {
    if (!raw || typeof raw !== 'object') return null;
    const q = {};
    for (const part of QUEUE_PARTS) q[part.key] = count(raw[part.key]);
    q.waiting_from = toDate(raw.waiting_from);
    q.callbacks_from = toDate(raw.callbacks_from);
    q.total = QUEUE_PARTS.reduce((sum, part) => sum + q[part.key], 0);
    return q;
};

/** Когда освободятся первые: «с 19:35», «завтра с 09:00», «с 12.12, 14:07». Уже наступило или неизвестно — ''. */
export const fromText = (value, now = new Date()) => {
    const d = toDate(value);
    if (!d || d <= now) return '';
    const clock = `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
    const days = Math.round((startOfDay(d) - startOfDay(now)) / 86400000);
    if (days === 0) return `с ${clock}`;
    if (days === 1) return `завтра с ${clock}`;
    return `с ${pad2(d.getDate())}.${pad2(d.getMonth() + 1)}, ${clock}`;
};

/** Части для полосы и легенды: только непустые, в порядке QUEUE_PARTS; share — доля от всех в обзвоне. */
export const queueParts = (raw, now = new Date()) => {
    const q = queueOf(raw);
    if (!q || !q.total) return [];
    return QUEUE_PARTS.filter((part) => q[part.key] > 0).map((part) => ({
        ...part,
        count: q[part.key],
        share: q[part.key] / q.total,
        when: part.from ? fromText(q[part.from], now) : '',
    }));
};

const drivers = (n) => `${n} ${plural(n, 'водитель', 'водителя', 'водителей')}`;

/**
 * Почему звонить некому, одной фразой: что держит остаток и когда появятся первые. Пусто — если звонить есть кому
 * или в обзвоне никого.
 */
export const queueReason = (raw, now = new Date()) => {
    const q = queueOf(raw);
    if (!q || !q.total || q.now > 0) return '';
    const parts = [];
    if (q.waiting) {
        const when = fromText(q.waiting_from, now);
        parts.push(`${drivers(q.waiting)} ${plural(q.waiting, 'ждёт', 'ждут', 'ждут')} повторного звонка${when ? ` — первые ${when}` : ''}`);
    }
    if (q.callbacks) {
        const when = fromText(q.callbacks_from, now);
        parts.push(`${q.callbacks} — перезвон назначен на время${when ? `, ближайший ${when}` : ''}`);
    }
    if (q.in_lists) parts.push(`${q.in_lists} — в списках у операторов`);
    if (q.checking) parts.push(`${q.checking} — без проверки ЭДО: карточка Fleet ещё не показала провайдера`);
    if (q.paused) parts.push(`${q.paused} — в файлах на паузе: отметьте их «в работу» или снимите отметки`);
    return parts.join('; ');
};

/**
 * Заголовок карточки «Кому звонить сейчас»: tone — blue (есть кому), amber (некому, но остаток есть), slate (в обзвоне
 * никого). null — сервер разбивку не прислал.
 */
export const queueHeadline = (raw, now = new Date()) => {
    const q = queueOf(raw);
    if (!q) return null;
    if (!q.total) return { tone: 'slate', title: 'В обзвоне никого', note: 'Все водители базы месяца обработаны — для новых звонков нужен новый список.' };
    if (q.now > 0) return { tone: 'blue', title: `Можно звонить сейчас: ${q.now}`, note: '' };
    return { tone: 'amber', title: 'Сейчас звонить некому', note: queueReason(q, now) };
};

/**
 * Дописка к строке шапки раздела, когда звонить некому: «ждут повтора 461 с 19:35» (или что держит остаток). У
 * сервера без разбивки и когда звонить есть кому — ''.
 */
export const queueSubtitleNote = (summary, now = new Date()) => {
    const q = queueOf(summary?.queue);
    if (!q || !q.total || q.now > 0) return '';
    if (q.waiting) {
        const when = fromText(q.waiting_from, now);
        return `ждут повтора ${q.waiting}${when ? ` ${when}` : ''}`;
    }
    if (q.callbacks) return `перезвонов назначено ${q.callbacks}`;
    if (q.in_lists) return `все оставшиеся у операторов (${q.in_lists})`;
    if (q.checking) return `без проверки ЭДО ${q.checking}`;
    return '';
};

/** Пустая вкладка «Операторы» при пустом пуле: почему звонить некому — или '', если остатка нет (пусть скажет экран). */
export const queueEmptyText = (summary, now = new Date()) => {
    const reason = queueReason(summary?.queue, now);
    return reason ? `Сейчас звонить некому: ${reason}.` : '';
};

/** Пояснение под «i» карточки. activation — у «Активации» недозвоны выдаются раньше срока. */
export const queueHint = (activation = false) => [
    'Все водители, которые ещё в обзвоне, — по тем же правилам, что у выдачи.',
    '«Можно звонить» — следующий свободный оператор получит его сейчас, или наступил назначенный перезвон.',
    '«У операторов» — уже в списках, их звонят.',
    '«Ждут повтора» — не дозвонились: следующий звонок не раньше интервала повтора из «Настроек»; время — когда освободятся первые.',
    '«Перезвон назначен» — с водителем говорили, оператор назначил время, и оно ещё не наступило (наступившие — в «Можно звонить»).',
    '«Без проверки ЭДО» — провайдера ещё не показала карточка Fleet: ждут проверки или проверить не вышло.',
    '«База на паузе» — файл водителя не отмечен «в работу».',
    activation ? 'У этого обзвона недозвоны выдаются и раньше срока, если новых не хватает, — не раньше 30 минут после звонка.' : '',
].filter(Boolean).join(' ');
