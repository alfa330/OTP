/* Подписи окна «Очереди станции» (кнопка «Очереди» в панели «Сейчас на линии» раздела «Касания»).
 *
 * Чистые функции без React: их проверяет tests/pbx_queues_meta.test.mjs. Данные — ответ
 * GET /api/pbx/queues (pbx/routes.py): участники очередей станции по последнему отчёту сторожа
 * очередей коннектора и журнал сторожа. Время журнала — местное время станции «YYYY-MM-DDTHH:MM:SS».
 */

export const GUARD_MODES = [
    { value: 'auto', label: 'Убирать сам' },
    { value: 'report', label: 'Только сообщать' },
    { value: 'off', label: 'Выключен' },
];

export const GUARD_HINT = {
    intro: 'Раз в минуту сторож сверяет участников очередей с номерами станции и статусами iCORE Phone. '
        + 'Номер, который очередь выбирает, а он не отвечает, держит звонки — и до операторов они не доходят.',
    options: [
        ['Убирать сам', 'во входящих очередях ОП держит только тех, кому iCORE их разрешает (по умолчанию — «Основа»), '
            + 'остальных убирает; убирает номер, которого нет на АТС, и номер, который 3 раза подряд звонил и '
            + 'не взял трубку; ставит паузу тому, у кого в iCORE перерыв, а станция держит его свободным, — '
            + 'и снимает её, когда он снова «готов». Всё — в журнале'],
        ['Только сообщать', 'то же попадает в журнал без действий, убрать номер можно кнопкой'],
        ['Выключен', 'сторож не проверяет очереди'],
    ],
    outro: 'Паузы FOP2 (перерыв, тренинг, после звонка) сторож не снимает — только свои.',
};

export const GUARD_STATE_LABEL = {
    auto: 'убирает лишние номера и ставит паузу по iCORE',
    report: 'только сообщает',
    off: 'выключен',
};

export const ACTION_LABEL = {
    removed: 'Убран сторожем',
    manual: 'Убран вручную',
    failed: 'Не убрался',
    static: 'Нужна правка в FreePBX',
    found: 'Нет на АТС',
    blocked: 'Сторож остановился',
    paused: 'Пауза по iCORE',
    unpaused: 'Пауза снята',
};

const ACTION_TONE = {
    removed: 'green', manual: 'blue', failed: 'red', static: 'amber', found: 'amber', blocked: 'amber',
    paused: 'blue', unpaused: 'green',
};

export const actionTone = (action) => ACTION_TONE[action] || 'slate';

/* Стратегии очереди станции словами: как очередь выбирает, кому звонить. */
const STRATEGY_LABEL = {
    ringall: 'звонит всем сразу',
    leastrecent: 'дольше всех без звонка',
    fewestcalls: 'меньше всех звонков',
    random: 'наугад',
    rrmemory: 'по кругу',
    rrordered: 'по кругу',
    linear: 'по порядку',
    wrandom: 'наугад с весом',
};

export const strategyLabel = (strategy) => STRATEGY_LABEL[String(strategy || '').toLowerCase()] || (strategy || '');

/* Короткое имя очереди: подпись парка, иначе номер. «очередь 3016» → «3016». */
export const queueName = (queue, label) => {
    const text = String(label || '').trim();
    if (!text || text === `очередь ${queue}`) return String(queue || '');
    return text;
};

/* Кто это: оператор по справочнику, иначе имя на станции, иначе номер. */
export const memberTitle = (member) => {
    const operator = String(member?.operator || '').trim();
    if (operator && !operator.startsWith('Неизвестный номер')) return operator;
    const name = String(member?.name || '').trim();
    if (name && name !== member?.ext) return name;
    return operator || (member?.ext ? `Номер ${member.ext}` : member?.interface || '');
};

/* Состояние участника одной фразой и тоном: самое важное первым. */
export const memberState = (member) => {
    if (member?.missing) return { label: 'номера нет на АТС', tone: 'red' };
    if (member?.in_call) return { label: 'в разговоре', tone: 'green' };
    if (member?.paused) {
        const reason = String(member.paused_reason || '').trim();
        return { label: reason ? `пауза: ${reason}` : 'на паузе', tone: 'slate' };
    }
    if (member?.phone_online === false) return { label: 'телефон не в сети', tone: 'slate' };
    if (member?.phone_online) return { label: 'ждёт звонка', tone: 'blue' };
    return { label: '', tone: 'slate' };
};

const STATE_RANK = { red: 0, green: 1, blue: 2, slate: 3 };

/* Участники по номерам: номер → в каких очередях стоит. Номера, которых нет на АТС, — первыми. */
export const groupByNumber = (members) => {
    const groups = new Map();
    for (const member of members || []) {
        const key = member.ext || member.interface;
        if (!groups.has(key)) {
            groups.set(key, { key, ext: member.ext, title: memberTitle(member), direction: member.direction || '',
                              missing: false, members: [] });
        }
        const group = groups.get(key);
        group.members.push(member);
        group.missing = group.missing || Boolean(member.missing);
    }
    const out = [...groups.values()].map((group) => {
        const states = group.members.map(memberState);
        const top = states.reduce((best, state) => (
            STATE_RANK[state.tone] < STATE_RANK[best.tone] ? state : best), states[0] || { label: '', tone: 'slate' });
        return { ...group, state: top };
    });
    out.sort((a, b) => (Number(b.missing) - Number(a.missing)) || String(a.ext || a.key).localeCompare(String(b.ext || b.key), 'ru', { numeric: true }));
    return out;
};

/* Журнал сторожа: события одного действия над одним номером в одну минуту — одной строкой
   («убран из 11 очередей»), а не одиннадцатью. */
export const groupLog = (rows) => {
    const out = [];
    for (const row of rows || []) {
        const minute = String(row.at || '').slice(0, 16);
        const last = out[out.length - 1];
        if (last && last.action === row.action && last.ext === row.ext && last.minute === minute
            && (last.by || '') === (row.by || '') && row.action !== 'blocked') {
            last.queues.push(queueName(row.queue, row.label));
            continue;
        }
        out.push({
            key: row.id ?? `${row.action}-${row.ext}-${row.at}`,
            action: row.action, ext: row.ext || '', minute, at: row.at || '',
            who: row.ext ? (row.operator && !String(row.operator).startsWith('Неизвестный номер')
                ? `${row.ext} · ${row.operator}` : (row.name && row.name !== row.ext ? `${row.ext} · ${row.name}` : row.ext)) : '',
            queues: row.queue ? [queueName(row.queue, row.label)] : [],
            message: row.message || '', by: row.by || '',
        });
    }
    return out;
};

/* «из очереди Центр регистрации» / «из 11 очередей». */
export const queuesPhrase = (queues) => {
    const list = queues || [];
    if (!list.length) return '';
    if (list.length === 1) return `из очереди ${list[0]}`;
    const n = list.length;
    const word = (n % 10 === 1 && n % 100 !== 11) ? 'очереди'
        : 'очередей';
    return `из ${n} ${word}`;
};

/* Отметка сервера с поясом (TIMESTAMPTZ, «…+00:00») → «ЧЧ:ММ» по Алматы, как время станции. */
export const almatyClock = (iso) => {
    const stamp = Date.parse(String(iso || ''));
    if (Number.isNaN(stamp)) return '';
    const local = new Date(stamp + 5 * 3600 * 1000).toISOString();
    return local.slice(11, 16);
};

/* То же, но с датой, если не сегодня по станции. */
export const almatyStamp = (iso, now) => {
    const stamp = Date.parse(String(iso || ''));
    if (Number.isNaN(stamp)) return '';
    return shortStamp(new Date(stamp + 5 * 3600 * 1000).toISOString().slice(0, 19), now);
};

/* «12:05» сегодня, «07.12 12:05» в другие дни. now — время станции тем же форматом. */
export const shortStamp = (value, now) => {
    const text = String(value || '');
    if (text.length < 16) return '';
    const time = text.slice(11, 16);
    if (String(now || '').slice(0, 10) === text.slice(0, 10)) return time;
    return `${text.slice(8, 10)}.${text.slice(5, 7)} ${time}`;
};
