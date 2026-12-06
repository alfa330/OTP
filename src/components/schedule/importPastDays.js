/*
 * Импорт графика из Excel, задевающий прошедшие дни, — только после подтверждения.
 *
 * 05.12.2026 файл графика на 07–13.12 с ноябрьскими датами в шапке молча переписал
 * 07–13.11 у 70 операторов «Основы» и пересчитал по чужим сменам их часы, опоздания
 * и штрафы. Теперь сервер (bot_schedule2.import_work_schedules_excel) на такой файл
 * ничего не пишет и отвечает 409 с кодом ниже и периодом прошедших дней. Окно
 * подтверждения называет этот период и 5 секунд не даёт нажать «Принять» — чтобы
 * его прочитали, а не прокликали; после «Принять» файл уходит ещё раз с
 * confirm_past_days=1.
 */

export const IMPORT_PAST_DAYS_CONFIRM_CODE = 'IMPORT_PAST_DAYS_CONFIRM_REQUIRED';
export const IMPORT_PAST_DAYS_READ_SECONDS = 5;

export const isImportPastDaysConfirmResponse = (status, payload) => (
    Number(status) === 409
    && payload?.code === IMPORT_PAST_DAYS_CONFIRM_CODE
    && !!payload?.past_days
);

/* Сколько целых секунд осталось до «Принять»: 5, 4, 3, 2, 1, затем 0 — кнопка
   доступна ровно через total секунд после открытия окна, не раньше. */
export const readSecondsLeft = (openedAtMs, nowMs, total = IMPORT_PAST_DAYS_READ_SECONDS) => {
    const elapsedMs = Math.max(0, Number(nowMs) - Number(openedAtMs));
    return Math.max(0, Math.ceil(Number(total) - elapsedMs / 1000));
};

export const plural = (n, one, few, many) => {
    const value = Math.abs(Number(n) || 0) % 100;
    const last = value % 10;
    if (value > 10 && value < 20) return many;
    if (last === 1) return one;
    if (last >= 2 && last <= 4) return few;
    return many;
};

// 'YYYY-MM-DD' → 'ДД.ММ.ГГГГ'; чужой вид отдаём как пришёл.
export const formatImportDate = (value) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(value || ''));
    return match ? `${match[3]}.${match[2]}.${match[1]}` : String(value || '');
};

export const formatImportPeriod = (start, end) => {
    if (!start && !end) return '';
    if (!end || start === end) return formatImportDate(start || end);
    return `${formatImportDate(start)} — ${formatImportDate(end)}`;
};

/* Что показать в окне по ответу сервера. filePeriod — только если даты файла шире
   прошедшей части: тогда видно, что вместе с ней загрузятся и остальные дни. */
export const importPastDaysSummary = (payload) => {
    const past = payload?.past_days || {};
    const file = payload?.file_period || {};
    const days = Number(past.days) || 0;
    const employees = Number(past.employees) || 0;
    const period = formatImportPeriod(past.start_date, past.end_date);
    const filePeriod = formatImportPeriod(file.start_date, file.end_date);
    return {
        period,
        countsLine: [
            days ? `${days} ${plural(days, 'день', 'дня', 'дней')}` : '',
            employees ? `${employees} ${plural(employees, 'сотрудник', 'сотрудника', 'сотрудников')}` : '',
        ].filter(Boolean).join(' · '),
        filePeriod: filePeriod && filePeriod !== period ? filePeriod : '',
    };
};
