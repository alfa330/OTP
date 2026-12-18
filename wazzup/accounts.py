"""Реестр аккаунтов Wazzup отдела продаж.

Единственное место, где перечислены аккаунты и их отличия. Бэкенд валидирует
параметр `account` по этому реестру, фронт получает ярлыки и воркспейсы из
`/api/wazzup/accounts` — константы в компоненте не дублируются.

Ключи API и токены вебхуков здесь НЕ лежат: только имена переменных
окружения, значения читаются в момент обращения.
"""
import hmac
import os
import uuid

DEFAULT_ACCOUNT = 'op'

# Порядок — порядок в переключателе раздела.
ACCOUNTS = {
    'op': {
        'key': 'op',
        'label': 'Верификаторы',
        # воркспейс веб-приложения Wazzup: ссылки «В Wazzup» ведут в него
        'workspace': '6757-7677',
        'api_key_env': 'WAZZUP_OP_API_KEY',
        'webhook_token_env': 'WAZZUP_WEBHOOK_TOKEN',
        # сообщения приходят вебхуком Wazzup на наш приёмник
        'source': 'webhook',
    },
    'potok': {
        'key': 'potok',
        'label': 'Поток',
        'workspace': '2682-1109',
        'account_id': '26821109',
        'api_key_env': 'WAZZUP_OP_POTOK_API_KEY',
        'webhook_token_env': 'WAZZUP_POTOK_WEBHOOK_TOKEN',
        # вебхук аккаунта занят backend.yataxi.kz — переписку забираем сами
        # внутренним API окна чатов (potok_sync), вебхук принимаем как
        # дополнительный источник, если его нам когда-нибудь пересылать начнут
        'source': 'pull',
        # пользователь Wazzup, от имени которого выписывается окно чатов:
        # у него должен быть доступ ко ВСЕМ чатам канала (у части людей список
        # урезан — см. potok_client)
        'viewer_user_env': 'WAZZUP_OP_POTOK_VIEWER_USER_ID',
        'viewer_user_default': '166',
    },
}
ORDER = ('op', 'potok')

# «Чаты Тез» (владелец, 18.12.2026): переписка ChatApp отдела Тез КЦ в тех же таблицах, аккаунт 'tez'.
# Это не аккаунт Wazzup: ни ключа v3, ни воркспейса, ни вебхука Wazzup — переписку приносит
# пакет tez_chats (вебхук ChatApp и сторож), отправка идёт в API ChatApp. В переключатель «Архивных
# чатов» (ORDER, public_accounts) он не входит: у Тез свой пункт меню.
TEZ = 'tez'
ACCOUNTS[TEZ] = {
    'key': TEZ,
    'label': 'Тез',
    'workspace': None,
    'api_key_env': None,
    'webhook_token_env': None,
    'source': 'chatapp',
}
# Аккаунты, у которых есть режим обработки (писать клиентам из iCORE): «Верификаторы» и «Тез».
PROCESSING_ACCOUNTS = ('op', TEZ)
# Аккаунты Wazzup — их принимает приёмник вебхука Wazzup и спрашивает его API.
WAZZUP_ACCOUNTS = ORDER


def is_chatapp(account):
    return (ACCOUNTS.get(account) or {}).get('source') == 'chatapp'


def clean_channel_id(account, value):
    """Канал в форме своего аккаунта: UUID у Wazzup, линия ChatApp 'ca-<id>-<тип>' у «Тез».
    None — не канал этого аккаунта (ручка отвечает 400)."""
    if not isinstance(value, str) or not value or len(value) > 100:
        return None
    if is_chatapp(account):
        from tez_chats.bridge import is_channel
        return value if is_channel(value) else None
    try:
        return str(uuid.UUID(value))
    except (ValueError, TypeError, AttributeError):
        return None


def normalize_account(value, default=DEFAULT_ACCOUNT):
    """Ключ аккаунта из параметра запроса; пусто → аккаунт по умолчанию,
    незнакомое значение → None (маршрут отвечает 400)."""
    key = str(value or '').strip().lower()
    if not key:
        return default
    return key if key in ACCOUNTS else None


def api_key(account):
    """Ключ пользовательского API v3 аккаунта из окружения ('' — не задан; у «Тез» ключа Wazzup нет)."""
    meta = ACCOUNTS[account]
    if not meta.get('api_key_env'):
        return ''
    return (os.getenv(meta['api_key_env']) or '').strip()


def webhook_token(account):
    meta = ACCOUNTS[account]
    if not meta.get('webhook_token_env'):
        return ''
    return (os.getenv(meta['webhook_token_env']) or '').strip()


def account_by_webhook_token(token):
    """Аккаунт по секретному сегменту пути вебхука; None — токен никому не
    принадлежит. Сравнение постоянное по времени, как и раньше в приёмнике."""
    token = str(token or '')
    for key in WAZZUP_ACCOUNTS:
        expected = webhook_token(key)
        if expected and hmac.compare_digest(token, expected):
            return key
    return None


def viewer_user_id(account):
    meta = ACCOUNTS[account]
    env_name = meta.get('viewer_user_env')
    value = (os.getenv(env_name) or '').strip() if env_name else ''
    return value or meta.get('viewer_user_default') or ''


def public_accounts():
    """То, что уходит на фронт: без имён переменных окружения."""
    return [{'key': ACCOUNTS[k]['key'], 'label': ACCOUNTS[k]['label'],
             'workspace': ACCOUNTS[k]['workspace'], 'source': ACCOUNTS[k]['source']}
            for k in ORDER]
