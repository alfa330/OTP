"""Кто читает архив Chat2Desk.

Владелец 01.12.2026: «сделай чтобы доступы были у Ару Омаровой и у суперадминов». Значит:
супер-админы и поимённо id 1 — Омарова Ару, глава СЗоВ (её вторая учётка, id 205, — уволенная
и без единого входа, в список не входит). Остальной аудитории «Чатов ОП» (админы, главы ОП и
маркетинга, СВ отдела продаж) архив закрыт: в нём переписка водителей с фото документов.

Сессии с ограниченной областью (окно CRM, MCP «Видеоролики») архив не открывают — только
обычный вход в портал. Загружает архив только супер-админ (routes.archive_import).

Та же граница на фронте — C2D_ARCHIVE_USER_IDS и canReadC2dArchive в
src/components/wazzup/c2dArchive.js; тест сверяет списки.
"""

READER_USER_IDS = frozenset({1})


def may_read(user_id, is_super_admin, scope=None):
    """True — человеку архив открыт. is_super_admin(user_id) → bool — роль из базы."""
    if user_id is None or scope:
        return False
    try:
        user_id = int(user_id)
    except (TypeError, ValueError):
        return False
    return user_id in READER_USER_IDS or bool(is_super_admin(user_id))
