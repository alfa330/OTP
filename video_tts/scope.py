"""Узкая сессия MCP: в её токенах scope video_tts, и сервер пускает с ней только в озвучку роликов.

Тот же приём, что у окна «Чатов ОП» в CRM (wazzup/embed_auth.py): токен MCP лежит на чужом компьютере
в файле, и если он утечёт, то откроет озвучку в пределах потолков, а не весь портал под учёткой
человека. Проверка — в двух местах монолита, как у окна CRM: хук запроса (enforce_embed_session_scope)
и проверка личности в require_auth (_validate_authenticated_identity_header).

Разрешение входа (device/<код>/approve) сессией MCP недоступно — только обычным входом в портал
(routes.py): иначе однажды выданный токен мог бы сам себе выписывать новые.
"""

SCOPE = 'video_tts'
PREFIX = '/api/video-tts/'
ALLOWED_PATHS = frozenset({'/api/auth/refresh', '/api/logout'})
REFUSAL = 'Вход MCP «Видеоролики» открывает только озвучку роликов'


def path_allowed(path):
    path = str(path or '')
    return path.startswith(PREFIX) or path in ALLOWED_PATHS


def scope_refusal(scope, path):
    """Текст отказа или None: сессии MCP нельзя никуда, кроме озвучки и входа-выхода."""
    return REFUSAL if scope == SCOPE and not path_allowed(path) else None
