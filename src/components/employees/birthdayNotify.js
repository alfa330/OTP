/*
 * Отбивка о днях рождения (задача IC-2): правила панели «Уведомления в Telegram» раздела «Учет сотрудников» без
 * React — их гоняет tests/birthday_notify.test.mjs. Сервер — birthday_notify/ (GET/PUT /api/birthday_notify,
 * GET /api/birthday_notify/chats).
 */

/** Группы по отделам в порядке ответа сервера: [{ key, title, groups }]. */
export const groupsByDepartment = (groups) => {
    const sections = [];
    const index = new Map();
    for (const group of groups || []) {
        if (!group || group.id == null) continue;
        const key = group.department_id == null ? 'none' : String(group.department_id);
        if (!index.has(key)) {
            index.set(key, sections.length);
            sections.push({
                key,
                title: group.department_id == null ? 'Без отдела' : (group.department_name || 'Отдел без названия'),
                groups: [],
            });
        }
        sections[index.get(key)].groups.push(group);
    }
    return sections;
};

/** Варианты селектора групп. Отдел — подписью-разделителем, только когда отделов больше одного: у главы отдела он
 *  один, и подпись повторяла бы сама себя. */
export const groupOptions = (groups) => {
    const sections = groupsByDepartment(groups);
    const titled = sections.length > 1;
    return sections.flatMap((section) => section.groups.map((group) => ({
        value: String(group.id),
        label: group.name || `Группа ${group.id}`,
        ...(titled ? { groupLabel: section.title } : {}),
    })));
};

/** Выбранное в закрытом селекторе: «А, Б, В и ещё 2». */
export const namesSummary = (names, max = 3) => {
    const list = (names || []).filter(Boolean);
    if (list.length <= max) return list.join(', ');
    return `${list.slice(0, max).join(', ')} и ещё ${list.length - max}`;
};

/** Подписи выбранного — в порядке списка, а не щелчков: сервер возвращает выбор по-своему, и строка в кнопке
 *  переставлялась бы после сохранения. */
export const chosenLabels = (options, values) => {
    const chosen = new Set((values || []).map(String));
    return (options || []).filter((option) => chosen.has(String(option.value))).map((option) => option.label);
};

const chatTitle = (chat) => String(chat?.title || '').trim() || 'Группа без названия';

/** Варианты селектора групп Telegram: где есть бот портала и вы (список с сервера), а следом — выбранные, которых в
 *  нём нет, приглушённо и с причиной: их можно только снять. Когда Telegram ответил не про все группы (incomplete),
 *  причину не выдумываем. */
export const chatOptions = (available, chosen, { incomplete = false } = {}) => {
    const options = (available || []).map((chat) => ({ value: String(chat.chat_id), label: chatTitle(chat) }));
    const known = new Set(options.map((option) => option.value));
    for (const chat of chosen || []) {
        const value = String(chat?.chat_id ?? '');
        if (!value || known.has(value)) continue;
        known.add(value);
        let meta = '';
        if (chat.bot_in_chat === false) meta = 'бота нет в группе';
        else if (!incomplete) meta = 'вас нет в группе';
        options.push({ value, label: chatTitle(chat), meta, muted: true });
    }
    return options;
};

// Отказы Telegram, которые бывают у личного чата с ботом, — по-русски: экран не показывает английский ответ Bot API.
const TELEGRAM_ERRORS = [
    [/chat not found/i, 'чат с ботом не найден'],
    [/blocked by the user/i, 'бот заблокирован'],
    [/user is deactivated/i, 'аккаунт Telegram удалён'],
    [/can't initiate conversation|can.t initiate conversation/i, 'вы ещё не писали боту'],
];

export const telegramErrorText = (raw) => {
    const text = String(raw || '');
    const known = TELEGRAM_ERRORS.find(([pattern]) => pattern.test(text));
    return known ? known[1] : 'Telegram не принял сообщение';
};

// То же для группы Telegram.
const CHAT_ERRORS = [
    [/kicked/i, 'бота удалили из группы'],
    [/not a member/i, 'бота нет в группе'],
    [/chat not found/i, 'группа не найдена'],
    [/not enough rights|have no rights|write_forbidden|administrator rights/i, 'боту запрещено писать в группу'],
    [/upgraded to a supergroup/i, 'группа стала супергруппой'],
];

export const chatErrorText = (raw) => {
    const text = String(raw || '');
    const known = CHAT_ERRORS.find(([pattern]) => pattern.test(text));
    return known ? known[1] : 'Telegram не принял сообщение';
};

/** Что не так с выбранными группами Telegram: Telegram отказал в последний раз или бота из группы убрали.
 *  [{ chatId, title, reason }] — строками под селектором. */
export const chatIssues = (chosenChats) => (chosenChats || []).flatMap((chat) => {
    if (!chat) return [];
    if (chat.error) return [{ chatId: chat.chat_id, title: chatTitle(chat), reason: chatErrorText(chat.error) }];
    if (chat.bot_in_chat === false) return [{ chatId: chat.chat_id, title: chatTitle(chat), reason: 'бота нет в группе' }];
    return [];
});

/** Предупреждение над настройками: без Telegram личные отбивки не придут и групп Telegram не выбрать; Telegram
 *  отказал в последний раз — тоже (только когда личные включены). null — всё в порядке. */
export const telegramNotice = (state, personal = true) => {
    if (!state) return null;
    if (!state.telegram_linked) {
        return {
            title: 'Telegram не привязан',
            text: 'Откройте бота портала и войдите своим логином и паролем — тогда отбивки начнут приходить вам, '
                + 'а в списке появятся ваши группы Telegram.',
        };
    }
    if (state.telegram_error && personal) {
        const reason = telegramErrorText(state.telegram_error);
        return {
            title: 'Бот не смог вам написать',
            text: `Причина: ${reason}. Откройте бота портала и войдите заново — следующая отбивка придёт.`,
        };
    }
    return null;
};

/** Сервер умеет «лично» и группы Telegram: до выкладки API новый экран говорит со старым сервером, и тот понимает
 *  только тумблер одной группы. */
export const supportsDelivery = (state) => Boolean(state && Object.prototype.hasOwnProperty.call(state, 'personal'));

/** Выбор на экране из ответа сервера: { groups, personal, chats } — id числами. */
export const draftFrom = (state) => ({
    groups: (state?.chosen || []).map(Number),
    personal: state?.personal !== false,
    chats: (state?.chosen_chats || []).map((chat) => Number(chat.chat_id)),
});

const sameSet = (left, right) => left.length === right.length && left.every((item) => right.includes(item));

/** Что отправить, чтобы сервер пришёл к выбору на экране, или null — уже совпадает. Новый сервер берёт поменявшиеся
 *  поля одним запросом; старый — по одному тумблеру группы за раз. */
export const nextSave = (confirmed, desired, delivery = supportsDelivery(confirmed)) => {
    const have = draftFrom(confirmed);
    if (!delivery) {
        const add = desired.groups.find((id) => !have.groups.includes(id));
        if (add != null) return { group_id: add, enabled: true };
        const drop = have.groups.find((id) => !desired.groups.includes(id));
        return drop != null ? { group_id: drop, enabled: false } : null;
    }
    const body = {};
    if (!sameSet(have.groups, desired.groups)) body.group_ids = desired.groups;
    if (have.personal !== desired.personal) body.personal = desired.personal;
    if (!sameSet(have.chats, desired.chats)) body.chat_ids = desired.chats;
    return Object.keys(body).length ? body : null;
};

/** Группы выбраны, а отбивка никуда не уходит: лично выключено и групп Telegram нет. */
export const nowhereToSend = (draft) => Boolean(draft && draft.groups.length > 0 && !draft.personal
    && draft.chats.length === 0);
