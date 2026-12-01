/* Часы дня, введённые вручную (01.12.2026).

   СВ вписывает «Отработано» в окне ячейки «Учёта часов», когда автоподсчёт по статусам
   не видит работу (так было с чатниками СЗоВ 18–20.11: работали в Syntony, а статусы шли
   из Chat2Desk). Раньше любой пересчёт дня — правка смены, «Подтвердить» в «Контроле»,
   загрузка статусов — молча возвращал автоподсчёт. Теперь ручное число пересчёт не
   трогает; сервер помечает такой день (work_time_manual) и помнит, что насчитал бы сам
   (work_time_auto). Здесь — общие для компьютера и телефона подписи этой пометки. */

export const MANUAL_WORK_TIME_HINT = 'Число, введённое вручную, автопересчёт по статусам больше не меняет — '
    + 'ни правка смены, ни «Контроль», ни загрузка статусов. «Вернуть авто» снимает ручное число '
    + 'и пересчитывает день по статусам.';

export const isManualWorkTime = (entry) => entry?.work_time_manual === true;

/* «2026-12-01T15:40» → «01.12 15:40» (неразрывный пробел: дата и время не расходятся по строкам);
   непонятное — пусто. */
export const formatManualWorkTimeAt = (value) => {
    const match = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})/.exec(String(value || ''));
    return match ? `${match[3]}.${match[2]}\u00A0${match[4]}:${match[5]}` : '';
};

const formatHours = (value) => `${Number(value).toFixed(2).replace('.', ',')}\u00A0ч`;

/* Строка под полем «Отработано»: кто и когда ввёл и сколько насчитал бы автоподсчёт. */
export const manualWorkTimeNote = (entry) => {
    const by = String(entry?.work_time_manual_by || '').trim();
    const at = formatManualWorkTimeAt(entry?.work_time_manual_at);
    const who = [by, at].filter(Boolean).join(', ');
    const auto = entry?.work_time_auto;
    const autoText = auto === null || auto === undefined || auto === '' || !Number.isFinite(Number(auto))
        ? ''
        : `авто\u00A0${formatHours(auto)}`;
    return ['Вручную', who, autoText].filter(Boolean).join(' · ');
};

/* Подсказка у точки-пометки в ячейке месяца. */
export const manualWorkTimeMarkerTitle = (entry) => `${manualWorkTimeNote(entry)} — автопересчёт эти часы не меняет`;
