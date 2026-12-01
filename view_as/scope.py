"""Что можно сеансу «Посмотреть как» (scope view_as). Устройство режима — __init__.py.

Правила чистые: их зовёт монолит — хук запроса, проверка личности и выбор токена (bot_schedule2.py) —
и модуль базы (db/core.py) через проверку, которую ему ставит приложение.
"""

SCOPE = 'view_as'
SESSION_MINUTES = 60            # сеанс просмотра живёт час и не продлевается
LAUNCH_SECONDS = 120            # одноразовая ссылка на вкладку просмотра

READ_METHODS = frozenset({'GET', 'HEAD', 'OPTIONS'})
EXCHANGE_PATH = '/api/auth/view_as/exchange'
END_PATH = '/api/auth/view_as/end'
# Пишут в базу и в сеансе просмотра: выход портала, «Завершить» на полосе и сама выдача сеанса по коду.
WRITE_PATHS = frozenset({'/api/logout', END_PATH, EXCHANGE_PATH})
# Личное сотрудника закрыто и в просмотре: заметки «Задач» и переписка с ИИ-помощником вики.
PRIVATE_PREFIXES = ('/api/tasks/notes', '/api/wiki/ai/chats')

READ_ONLY_CODE = 'VIEW_AS_READ_ONLY'
PRIVATE_CODE = 'VIEW_AS_PRIVATE'
READ_ONLY_REFUSAL = 'Режим просмотра: изменения недоступны'
PRIVATE_REFUSAL = 'Режим просмотра: личные данные сотрудника закрыты'

# Метка в user_agent сессии: по ней «Сессии» подписывают её «Просмотр суперадмином».
SESSION_LABEL_MARK = 'icore-view-as'


def _under(path, prefix):
    return path == prefix or path.startswith(prefix + '/')


def refusal(scope, method, path):
    """(код, текст) отказа сеансу просмотра или None. Остальные сеансы правило не трогает."""
    if scope != SCOPE:
        return None
    method = str(method or '').upper()
    path = str(path or '')
    if method == 'OPTIONS':
        return None
    if any(_under(path, prefix) for prefix in PRIVATE_PREFIXES):
        return PRIVATE_CODE, PRIVATE_REFUSAL
    if method in READ_METHODS or path in WRITE_PATHS:
        return None
    return READ_ONLY_CODE, READ_ONLY_REFUSAL


def database_read_only(scope, path):
    """Идёт ли запрос в базу транзакцией только для чтения: да у сеанса просмотра, кроме выхода."""
    return scope == SCOPE and str(path or '') not in WRITE_PATHS


def only_view_as_tokens(tokens, scope_of):
    """Какими токенами подтверждать запрос. Есть среди них токен просмотра — только такими.

    Запрос несёт и куки, и заголовок: у суперадмина в том же браузере может лежать кука своего входа.
    Монолит перебирает токены, пока какой-нибудь не подойдёт, — и истёкший или отозванный токен
    просмотра без этого правила уступил бы куке: вкладка просмотра молча заработала бы под суперадмином.
    scope_of(token) → scp токена с проверенной подписью (срок не важен) или None.
    """
    tokens = list(tokens or ())
    marked = [token for token in tokens if scope_of(token) == SCOPE]
    return marked or tokens


def session_label(admin_name, user_agent):
    """Подпись сессии в «Сессиях»: кто смотрит и с какого браузера."""
    name = ' '.join(str(admin_name or '').split())[:120] or 'суперадмин'
    return f'{SESSION_LABEL_MARK} ({name}) {str(user_agent or "")[:400]}'.strip()
