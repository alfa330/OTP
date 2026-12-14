/*
 * Отбивка о днях рождения (задача IC-2): правила панели «Уведомления в Telegram» раздела «Учет сотрудников» без
 * React — их гоняет tests/birthday_notify.test.mjs. Сервер — birthday_notify/ (GET/PUT /api/birthday_notify).
 */

/** Группы по отделам в порядке ответа сервера: [{ key, title, groups }]. Подпись отдела экран рисует, только когда
 *  отделов больше одного: у главы отдела он один, и подпись повторяла бы сама себя. */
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

/** Выбранные группы после щелчка тумблера — сразу, до ответа сервера; ответ потом кладёт настоящее состояние. */
export const toggleChosen = (chosen, groupId, enabled) => {
    const rest = (chosen || []).filter((id) => Number(id) !== Number(groupId));
    return enabled ? [...rest, Number(groupId)] : rest;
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

/** Предупреждение над списком: без Telegram отбивки не придут; Telegram отказал в последний раз — тоже. null — всё
 *  в порядке. */
export const telegramNotice = (state) => {
    if (!state) return null;
    if (!state.telegram_linked) {
        return {
            title: 'Telegram не привязан — отбивки не придут',
            text: 'Откройте бота портала и войдите своим логином и паролем — после этого отбивки начнут приходить.',
        };
    }
    if (state.telegram_error) {
        const reason = telegramErrorText(state.telegram_error);
        return {
            title: 'Бот не смог вам написать',
            text: `Причина: ${reason}. Откройте бота портала и войдите заново — следующая отбивка придёт.`,
        };
    }
    return null;
};
