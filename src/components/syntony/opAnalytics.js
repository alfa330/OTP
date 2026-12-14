/*
 * «Аналитика» в «Чатах Syntony» (задача IC-3, 02.12.2026) — чистая логика экрана, без React.
 *
 * Показатели — те же, что у «Аналитики» «Чатов ОП», плюс «Отработанные часы» и «Чаты/час»;
 * считает их сервер (syntony_chats/op_analytics.py, /api/syntony/op_analytics). Итоги групп и
 * всего периода приходят готовыми: среднее и медиану времени ответа нельзя получить из строк
 * таблицы, а «Чаты/час» в итоге — только по тем, у кого есть часы. Поэтому здесь — только
 * формат, отбор, сортировка и выгрузка того, что уже посчитано.
 */

export const ALL_GROUP = 'all';
// Близнец на бэкенде — WAZZUP_UNLINKED_GROUP_KEY (bot_schedule2.py): группы те же, что в «Чатах ОП».
export const UNLINKED_GROUP = 'unlinked';

export const PERIOD_PRESETS = Object.freeze([
    { key: '7', label: '7 дней', days: 7 },
    { key: '30', label: '30 дней', days: 30 },
    { key: 'all', label: 'Всё', days: null },
]);

const two = (value) => String(value).padStart(2, '0');

export const isoDay = (date) => `${date.getFullYear()}-${two(date.getMonth() + 1)}-${two(date.getDate())}`;

/* Период пресета: обе границы включены — «7 дней» это сегодня и шесть дней до него.
   «Всё» — без границ: сервер берёт всё, что есть в базе Syntony (переписка хранится 30 дней). */
export const presetRange = (days, today = new Date()) => {
    if (days === null || days === undefined) return { from: '', to: '' };
    const start = new Date(today.getFullYear(), today.getMonth(), today.getDate() - Math.max(0, days - 1));
    return { from: isoDay(start), to: isoDay(today) };
};

export const activePreset = (from, to, today = new Date()) => PERIOD_PRESETS.find((preset) => {
    const range = presetRange(preset.days, today);
    return range.from === (from || '') && range.to === (to || '');
}) || null;

/* Время ответа: секунды → «45 с» / «5 м 30 с» / «2 ч 15 м» — как в «Чатах ОП». */
export const formatDuration = (secs) => {
    if (secs === null || secs === undefined || !Number.isFinite(Number(secs))) return '—';
    const s = Math.round(Number(secs));
    if (s < 60) return `${s} с`;
    if (s < 3600) {
        const m = Math.floor(s / 60);
        return s % 60 ? `${m} м ${s % 60} с` : `${m} м`;
    }
    const h = Math.floor(s / 3600);
    const m = Math.round((s % 3600) / 60);
    return m ? `${h} ч ${m} м` : `${h} ч`;
};

const RU_HOURS = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 });
const RU_RATE = new Intl.NumberFormat('ru-RU', { minimumFractionDigits: 1, maximumFractionDigits: 1 });

/* Часы — как в «Учёте часов»: до сотых, без лишних нулей. null — часов нет (автор не найден
   среди операторов ОП): прочерк, а не ноль. */
export const formatHours = (hours) => (
    hours === null || hours === undefined || !Number.isFinite(Number(hours)) ? '—' : RU_HOURS.format(Number(hours))
);

export const formatRate = (value) => (
    value === null || value === undefined || !Number.isFinite(Number(value)) ? '—' : RU_RATE.format(Number(value))
);

/* «Сегодня в 14:05» — время, раньше — день и месяц (как список «Чатов ОП»). */
export const formatActivity = (iso, now = new Date()) => {
    if (!iso) return '';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '';
    if (date.toDateString() === now.toDateString()) {
        return date.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
    }
    return date.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit' });
};

/* «17.11.2026» из «2026-11-17». */
export const formatDay = (iso) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ''));
    return match ? `${match[3]}.${match[2]}.${match[1]}` : '';
};

export const plural = (n, one, few, many) => {
    const tail = Math.abs(n) % 100;
    const last = tail % 10;
    if (tail > 10 && tail < 20) return many;
    if (last === 1) return one;
    if (last >= 2 && last <= 4) return few;
    return many;
};

/* «Кто отвечал клиентам» (IC-374, владелец 14.12.2026): чаты номеров по тому, кто ответил клиенту
   за сутки; считает сервер (op_analytics.ai_share). Части — в порядке полосы. «Беда» (ИИ передал, а
   сотрудник не ответил; не ответил никто) видна, только когда она есть: нулевая — не новость, а шум. */
export const AI_SHARE_PARTS = Object.freeze([
    { key: 'aiOnly', label: 'ИИ сам' },
    { key: 'aiAndHuman', label: 'ИИ и сотрудник' },
    { key: 'humanOnly', label: 'Только сотрудник' },
    { key: 'handoffUnanswered', label: 'ИИ передал, нет ответа', problem: true },
    { key: 'unanswered', label: 'Без ответа', problem: true },
]);

/* Доли целыми процентами, в сумме ровно 100 — наибольшим остатком: «41 + 45 + 13» не должно давать 99. */
export const aiShareParts = (share) => {
    const total = Math.max(0, Number(share?.chats) || 0);
    const parts = AI_SHARE_PARTS.map((part) => ({ ...part, count: Math.max(0, Number(share?.[part.key]) || 0) }));
    const exact = parts.map((part) => (total ? (part.count * 100) / total : 0));
    const percents = exact.map((value) => Math.floor(value));
    let rest = total ? 100 - percents.reduce((sum, value) => sum + value, 0) : 0;
    exact.map((value, index) => ({ index, remainder: value - percents[index] }))
        .filter(({ index }) => parts[index].count > 0)
        .sort((a, b) => b.remainder - a.remainder || a.index - b.index)
        .forEach(({ index }) => {
            if (rest > 0) {
                percents[index] += 1;
                rest -= 1;
            }
        });
    return parts
        .map((part, index) => ({ ...part, percent: percents[index] }))
        .filter((part) => !part.problem || part.count > 0);
};

/* «46 %», а у редкой, но не нулевой части — «<1 %»: ноль процентов при двух чатах читался бы как «нет». */
export const formatShare = (part) => (part.count > 0 && part.percent === 0 ? '<1 %' : `${part.percent} %`);

/* Доля ответов клиентам, которую написал ИИ, — целым процентом; ответов нет — null. */
export const aiReplyPercent = (share) => {
    const ai = Math.max(0, Number(share?.aiReplies) || 0);
    const total = ai + Math.max(0, Number(share?.humanReplies) || 0);
    return total ? Math.round((ai * 100) / total) : null;
};

const RU_INT = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 0 });

export const formatCount = (n) => RU_INT.format(Math.max(0, Number(n) || 0));

export const chatsLabel = (n) => `${formatCount(n)} ${plural(Math.max(0, Number(n) || 0), 'чат', 'чата', 'чатов')}`;

/* Группы для переключателя: «Все» и то, что прислал сервер. Пустые группы остаются на месте —
   «Поток: 0 диалогов» это ответ, а не поломка (как в «Чатах ОП»). */
export const groupsOf = (data) => ([
    { key: ALL_GROUP, label: 'Все', ...(data?.summary || {}) },
    ...(data?.groups || []),
]);

const isEmpty = (value) => value === null || value === undefined;

/* Строки таблицы: группа, поиск по имени, сортировка. Пустые значения (нет ответов, нет часов) —
   всегда внизу, в какую сторону ни сортируй. */
export const visibleRows = (items, { group = ALL_GROUP, query = '', sort = { key: 'dialogs', dir: 'desc' } } = {}) => {
    const needle = String(query || '').trim().toLowerCase();
    const list = (items || []).filter((row) => (
        (group === ALL_GROUP || row.group === group)
        && (!needle || String(row.name || '').toLowerCase().includes(needle))
    ));
    const { key, dir } = sort || {};
    const mul = dir === 'asc' ? 1 : -1;
    return [...list].sort((a, b) => {
        const av = a[key];
        const bv = b[key];
        if (isEmpty(av)) return isEmpty(bv) ? 0 : 1;
        if (isEmpty(bv)) return -1;
        if (key === 'name') return String(av).localeCompare(String(bv), 'ru') * mul;
        if (key === 'lastMessageAt') return (new Date(av) - new Date(bv)) * mul;
        return (Number(av) - Number(bv)) * mul;
    });
};

export const nextSort = (prev, key) => (
    prev?.key === key
        ? { key, dir: prev.dir === 'asc' ? 'desc' : 'asc' }
        : { key, dir: key === 'name' ? 'asc' : 'desc' }
);

const csvNumber = (value, digits) => (
    isEmpty(value) || !Number.isFinite(Number(value)) ? '' : Number(value).toFixed(digits).replace('.', ',')
);

/* Выгрузка: те же колонки, что у «Чатов ОП», и новые две. Секунды отдельной колонкой —
   по ним считают в Excel. */
export const csvRows = (rows) => ([
    ['Менеджер', 'Направление', 'Автор в Syntony', 'Найден среди операторов ОП', 'Диалоги', 'Сообщения',
        'Первых ответов', 'Ср. время ответа', 'Ср. время ответа, сек', 'Медиана времени ответа', 'Медиана, сек',
        'Отработанные часы', 'Чаты/час', 'Последняя активность'],
    ...(rows || []).map((row) => [
        row.name, row.groupLabel || '', row.authorName || '', row.linked ? 'да' : 'нет',
        row.dialogs, row.messages, row.answeredChats,
        formatDuration(row.avgResponseSecs), isEmpty(row.avgResponseSecs) ? '' : Math.round(row.avgResponseSecs),
        formatDuration(row.medianResponseSecs), isEmpty(row.medianResponseSecs) ? '' : Math.round(row.medianResponseSecs),
        csvNumber(row.workedHours, 2), csvNumber(row.chatsPerHour, 2),
        row.lastMessageAt ? new Date(row.lastMessageAt).toLocaleString('ru-RU') : '',
    ]),
]);

// CSV для Excel: BOM и «;» — русский Excel сам не делит по запятой.
const csvCell = (value) => {
    const text = isEmpty(value) ? '' : String(value);
    return /[";\n\r]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
};

export const csvText = (rows) => `\uFEFF${rows.map((row) => row.map(csvCell).join(';')).join('\r\n')}`;

// Имя файла — ASCII: не все почтовики и диски переживают кириллицу.
export const csvFileName = (group, from, to) => `syntony_op_analytics_${group}_${from || 'all'}_${to || 'now'}.csv`;
