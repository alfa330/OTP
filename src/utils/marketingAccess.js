/* Разделы «Маркетинга» по должностям — таблица владельца 08.12.2026 («Доступ
   маркетинга к разделам iCORE»: руководитель, SMM-менеджер, видеограф,
   таргетолог, контекстолог). Модуль только ДОБАВЛЯЕТ разделы: всё, что у людей
   уже было по роли, отделу или поимённо, остаётся как было.

   Должность портал не считает: её определяет сервер (common/marketing_access.py —
   глава отдела 'marketing' или «Должность» в карточке marketing_manager) и
   присылает в профиле готовый список ключей разделов — marketing_grants. Здесь
   только чтение списка: сменили человеку должность — после входа меню соберётся
   по новой, без правки кода.

   Ключи — те же, что SECTION_POSITIONS на сервере; тест сверяет оба места.
   Уровень внутри раздела решает сам раздел (сервер): «Графики работы» рядовым —
   своя сетка отдела на просмотр, «Отметки» — главе отдел, сотруднику свои,
   «Воронка ОП», «Обзвон СЗоК», «Чаты ChatApp» — просмотр. */
export const MARKETING_GRANT_SECTIONS = Object.freeze([
    'chatapp',
    'driver_activation',
    'group_late_bot',
    'op_funnel',
    'profile',
    'syntony',
    'touches',
    'work_schedules',
]);

// Выдан ли раздел section человеку по должности в «Маркетинге». Профиль без поля
// (старый кэш на устройстве) — не доступ.
export const marketingGrantAllows = (userLike, section) => {
    const grants = userLike?.marketing_grants ?? userLike?.marketingGrants;
    return Array.isArray(grants) && grants.includes(section);
};
