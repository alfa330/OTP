# -*- coding: utf-8 -*-
"""Учётка стажёра (роль trainee): какие разделы и ручки портала ей открыты.

ТЗ IC-355: «Стажёрам должны быть доступны только следующие разделы: Вики — только с возможностью использования
тренажёров; Тренажёр; Списки Байги». Владелец 08.12.2026: «Стажеры попали во все разделы куда только могут попасть
операторы. Надо исправлять. Они сейчас даже в тайном санте есть». Учётки стажёров с 04.12 заводит «Воронка найма» на
время обучения (hiring/accounts.py: до линии человек не сотрудник), а меню и ручки разделов пускали стажёра наравне
с оператором.

Одно правило на весь портал:
- VIEWS — набор разделов «только это» стажёра, если у его отдела нет своего набора для стажёра
  (bot_schedule2.DEPARTMENT_ONLY_VIEWS: удалённый КЦ, отделы-проекты и другие — их решения владельца остаются);
  «Профиль» — личный кабинет. Зеркало — TRAINEE_ONLY_VIEWS в src/utils/departmentViews.js, тест сверяет оба места;
- refusal — ворота ручек: стажёру открыты вход и выход, свой профиль (пароль, логин, фото), колокол, раскладка
  меню, подтверждение по QR и ручки разделов из ТЗ; остальное — 403 TRAINEE_SCOPE. Сами разделы по-прежнему решают,
  пускать ли: «Тренажёр» — тренеру и супер-админу, «Списки Байги» — по выдаче. Доступ по QR от тренера (вторая часть
  IC-355) здесь не сделан.
"""

ROLE = 'trainee'
VIEWS = ('profile', 'wiki', 'voice_trainer', 'baiga')

# Отделы, где для стажёра принято своё решение в карте разделов отдела (src/utils/departmentViews.js,
# DEPARTMENT_VIEW_ALLOWLIST: список стажёра не совпадает со списком оператора) — там набор стажёра по
# умолчанию не действует. Фронт-офисы: «Профиль» и «Мои смены». Там, где стажёру записан тот же список, что
# оператору (ОП, Тез, бухгалтерия, HR, ООЗ), — это и есть «стажёр как оператор», и набор по умолчанию его
# заменяет. Тест сверяет список с картой фронта.
OWN_SET_DEPARTMENTS = ('front_office',)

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
)


def is_trainee(role):
    return str(role or '').strip().lower() == ROLE


def _under(path, prefix):
    return path == prefix or path.startswith(prefix + '/')


def refusal(role, path, views=VIEWS):
    """(код, текст) отказа учётке стажёра или None. Других ролей и путей вне /api/ правило не касается.

    views — набор разделов человека (bot_schedule2._personal_views_for). Ворота — только у стажёра с набором по
    умолчанию (VIEWS): у отдела со своим набором для стажёра (удалённый КЦ, отделы-проекты — там есть «Мои смены»)
    и у личного набора разделы другие, и ручки им решают сами разделы, как до 08.12.2026.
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
