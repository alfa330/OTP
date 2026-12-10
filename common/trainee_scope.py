# -*- coding: utf-8 -*-
"""Учётка стажёра (роль trainee): какие разделы и ручки портала ей открыты.

ТЗ IC-355: «Стажёрам должны быть доступны только следующие разделы: Вики — только с возможностью использования
тренажёров; Тренажёр; Списки Байги». Владелец 08.12.2026: «Стажеры попали во все разделы куда только могут попасть
операторы. Надо исправлять. Они сейчас даже в тайном санте есть». Учётки стажёров с 04.12 заводит «Воронка найма» на
время обучения (hiring/accounts.py: до линии человек не сотрудник), а меню и ручки разделов пускали стажёра наравне
с оператором.

Владелец 08.12.2026 о том же ТЗ: «на данный момент сделай чтобы у стажерского аккаунта были разделы: Вики — только
с возможностью использования тренажёров, Тренажёр, Списки Байги, Термокороб; должен быть ограничитель кюар который
будет открыть тренер»; «оставь разделы которые говорил я и все». При совмещении двух версий (эта — 5072f357) он выбрал
«Ваши 4 раздела»: без «Профиля» и для стажёров всех отделов одинаково.

Одно правило на весь портал:
- VIEWS — набор разделов «только это» стажёра (не главы отдела) в любом отделе. Зеркало — TRAINEE_ONLY_VIEWS в
  src/utils/departmentViews.js, тест сверяет оба места;
- refusal — ворота ручек: стажёру открыты вход и выход, свой профиль (пароль, логин, фото), колокол, раскладка
  меню, подтверждение по QR и ручки его четырёх разделов; остальное — 403 TRAINEE_SCOPE. Сами разделы по-прежнему
  решают, пускать ли и что показать: вики — только витрина тренажёров (wiki/access.py: TRAINERS_ONLY_ROUTES),
  «Тренажёр» — стажёру за QR, «Списки Байги» — строкой стажёров круга, «Термокороба» — должностью. Все четыре —
  за QR, который открывает тренер (bot_schedule2._sensitive_access_approval_error).
"""

ROLE = 'trainee'
VIEWS = ('wiki', 'voice_trainer', 'baiga', 'thermoboxes')

CODE = 'TRAINEE_SCOPE'
REFUSAL = 'Стажёру этот раздел закрыт'

# Ручки целиком.
EXACT_PATHS = frozenset({
    '/api/login',
    '/api/logout',
    '/api/user/profile',
    '/api/user/avatar',
    '/api/user/change_login',
    '/api/user/change_password',
    '/api/sidebar_layout',
})

# Ручки с хвостом: сам путь и всё под ним.
PREFIXES = (
    '/api/auth',               # me, обновление сессии
    '/api/notifications',      # колокол и его поток
    '/api/sensitive-access',   # подтверждение по QR: статус и запрос
    '/api/wiki',               # «Вики» и её тренажёры
    '/api/trainer',            # «Тренажёр» (voice_trainer/routes.py)
    '/api/baiga',              # «Списки Байги»
    '/api/thermoboxes',        # «Термокороба»
)


def is_trainee(role):
    return str(role or '').strip().lower() == ROLE


def _under(path, prefix):
    return path == prefix or path.startswith(prefix + '/')


def refusal(role, path, views=VIEWS):
    """(код, текст) отказа учётке стажёра или None. Других ролей и путей вне /api/ правило не касается.

    views — набор разделов человека (bot_schedule2._personal_views_for). Ворота — только у стажёра с набором VIEWS;
    глава отдела с должностью стажёра набора не получает, и ручки ему решают сами разделы.
    """
    if not is_trainee(role):
        return None
    if views is None or tuple(views) != VIEWS:
        return None
    path = str(path or '')
    if not path.startswith('/api/'):
        return None
    if path in EXACT_PATHS or any(_under(path, prefix) for prefix in PREFIXES):
        return None
    return CODE, REFUSAL
