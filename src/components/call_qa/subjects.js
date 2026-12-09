/* Субъекты оценки на фронте — одно место вместо литералов в каждом файле.
 *
 * Зеркало call_qa/config.py (SUBJECT_*, CHAT_SUBJECT_BY_DEPARTMENT). Раньше
 * строка 'wz_episode' была вписана в четырёх компонентах, и с появлением
 * переписки СЗоВ и Тез КЦ каждая из них по-своему решала бы, чат перед ней или
 * звонок: карточка чата открывалась бы как звонок, а «Случайный чат» тянул бы
 * чужой источник. Здесь же лежит и подпись источника — она нужна там, где в
 * одном списке встречаются переписки из трёх систем.
 */

export const SUBJECT_CALL = 'call';
export const SUBJECT_IMPORTED_CALL = 'imported_call';
export const SUBJECT_WZ_EPISODE = 'wz_episode';
export const SUBJECT_C2D_SNAPSHOT = 'c2d_snapshot';
export const SUBJECT_CA_EPISODE = 'ca_episode';

export const CHAT_SUBJECTS = [SUBJECT_WZ_EPISODE, SUBJECT_C2D_SNAPSHOT, SUBJECT_CA_EPISODE];
export const CALL_SUBJECTS = [SUBJECT_CALL, SUBJECT_IMPORTED_CALL];

/* Семейство субъектов — то, что спрашивает ВКЛАДКА, а не одна таблица. Вкладка
 * «Оценки» показывает телефонию отдела, но «звонок отдела» — это сразу два вида:
 * у ОП оценивают строки журнала (`call`), у СЗоВ и Тез КЦ — подтянутые из АТС
 * записи без оценки в журнале (`imported_call`), и в одном отделе встречаются
 * оба. Пока вкладка просила один вид `call`, у СЗоВ и Тез КЦ она была пуста при
 * живых оценках в базе — это и выглядело как «оценки не сохраняются».
 * Зеркало call_qa/config.py SUBJECT_FAMILIES. */
export const SUBJECT_FAMILY_CALLS = 'calls';
export const SUBJECT_FAMILY_CHATS = 'chats';

/** Источник НОВОЙ переписки у отдела (выборка, «Оценить случайный чат»). Пусто — у отдела
 * нет чатов в разделе. ОП с 17.11.2026 — снимки эпизодов Syntony, как у СЗоВ (IC-362): номера
 * Верификаторов переехали туда из Wazzup. Прежние оценки ОП по Wazzup остаются во вкладке
 * «Чаты» — она просит всё семейство чатов отдела (SUBJECT_FAMILY_CHATS), а не один вид. */
export const CHAT_SUBJECT_BY_DEPARTMENT = {
    op: SUBJECT_C2D_SNAPSHOT,
    szov: SUBJECT_C2D_SNAPSHOT,
    tez: SUBJECT_CA_EPISODE,
};

export const chatSubjectOf = (department) => (
    CHAT_SUBJECT_BY_DEPARTMENT[String(department || '').toLowerCase()] || SUBJECT_C2D_SNAPSHOT
);

/** Откуда переписка отдела — подпись над счётчиками вкладки «Чаты». Снимок у СЗоВ — это и
 * заявки Chat2Desk (до 20.11.2026), и эпизоды Syntony; у ОП — только Syntony. */
const CHAT_SOURCE_LABEL_BY_DEPARTMENT = {
    op: 'Syntony',
    szov: 'Chat2Desk · Syntony',
    tez: 'ChatApp',
};

export const chatSourceLabel = (department, subject) => (
    CHAT_SOURCE_LABEL_BY_DEPARTMENT[String(department || '').toLowerCase()]
    || SOURCE_LABEL[subject] || 'Переписка'
);

export const isChat = (subject) => (
    CHAT_SUBJECTS.includes(subject) || subject === SUBJECT_FAMILY_CHATS
);

/** Единица оценки словами — она разная, и в подписях это видно. Переписка СЗоВ с
 * 20.11.2026 — эпизоды Syntony (SZOV-9), у них заявок нет: и у снимка Chat2Desk, и у
 * эпизода Syntony единица — чат. */
export const subjectUnit = (subject) => {
    if (isChat(subject)) return 'чат';
    return 'звонок';
};

export const subjectTitle = (subject, id) => (
    isChat(subject) ? `Чат #${id}` : `Звонок #${id}`
);

/** Откуда взялся субъект — показываем там, где отделы могут смешаться. */
export const SOURCE_LABEL = {
    [SUBJECT_CALL]: 'Журнал оценок',
    [SUBJECT_IMPORTED_CALL]: 'Из АТС, без оценки в журнале',
    [SUBJECT_WZ_EPISODE]: 'Wazzup',
    [SUBJECT_C2D_SNAPSHOT]: 'Chat2Desk · Syntony',
    [SUBJECT_CA_EPISODE]: 'ChatApp',
};

/** Отделы, куда звонок можно подтянуть прямо из АТС: СЗоВ — Oktell, Тез КЦ —
 * Binotel, отдел продаж — свои касания CDR (запись приносит мост по заказу). */
export const PULL_CALL_DEPARTMENTS = ['op', 'szov', 'tez'];
export const canPullCalls = (department) => (
    PULL_CALL_DEPARTMENTS.includes(String(department || '').toLowerCase())
);
