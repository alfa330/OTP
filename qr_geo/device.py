"""Подпись устройства сессии: «Samsung SM-A546E · Android 14 · Chrome», «iPhone · iOS 18.2 · Safari».

Откуда что берётся (и почему не всегда всё):
- модель телефона на Android браузер отдаёт только через подсказки клиента
  (navigator.userAgentData.getHighEntropyValues(['model'])) — в самой строке User-Agent Chrome её
  с 2023 года прячет (там «K»). Подсказки есть у Chrome, Edge, Opera, Яндекс Браузера, Samsung
  Internet; у Firefox их нет — тогда модель только если она осталась в строке;
- iPhone свою модель не сообщает никакому сайту — только «iPhone» и версию iOS;
- на компьютере модели нет вовсе — система и браузер.

Подпись модели — КОД, как его показывает телефон («Настройки → О телефоне → Модель»): по нему
тренер сверит телефон в руке. Марку дописываем только там, где код однозначен (SM- — Samsung,
RMX — realme); перевод кода в торговое название («Galaxy A54») требовал бы справочника на десятки
тысяч строк, а угаданное название хуже честного кода.
"""
import re

_MAX_FIELD = 80
_SAFE = re.compile(r'[^0-9A-Za-zА-Яа-яЁё ._()+\-/]')

_BRAND_BY_PREFIX = (('SM-', 'Samsung'), ('RMX', 'realme'))
# Слова-заглушки вместо модели: «K» — урезанная строка Chrome, остальное — вебвью и прочие пустышки.
_NOT_A_MODEL = {'k', 'wv', 'mobile', 'linux', 'u', 'android'}


def _clean(value, limit=_MAX_FIELD):
    text = _SAFE.sub('', str(value or '')).strip()
    return re.sub(r'\s+', ' ', text)[:limit]


def sanitize(payload):
    """Что прислал браузер о себе → поля для записи (или None, если прислал пустоту)."""
    if not isinstance(payload, dict):
        return None
    info = {
        'model': _clean(payload.get('model')),
        'platform': _clean(payload.get('platform'), 40),
        'platform_version': _clean(payload.get('platformVersion') or payload.get('platform_version'), 40),
        'mobile': payload.get('mobile') if isinstance(payload.get('mobile'), bool) else None,
    }
    if info['model'].lower() in _NOT_A_MODEL:
        info['model'] = ''
    if not (info['model'] or info['platform'] or info['platform_version']) and info['mobile'] is None:
        return None
    return info


def _android_model_from_ua(ua):
    found = re.search(r'Android [\d.]+;\s*([^;)]+)', ua)
    if not found:
        return ''
    model = found.group(1).strip()
    # «SAMSUNG SM-A546E» у старых Samsung Internet; «Build/…» у вебвью.
    model = re.sub(r'\s+Build/.*$', '', model)
    model = re.sub(r'^SAMSUNG\s+', '', model, flags=re.I)
    return '' if model.lower() in _NOT_A_MODEL else _clean(model)


def _browser(ua):
    checks = (
        ('YaBrowser', 'Яндекс Браузер'), ('SamsungBrowser', 'Samsung Internet'), ('Edg', 'Edge'),
        ('OPR/', 'Opera'), ('FxiOS', 'Firefox'), ('Firefox/', 'Firefox'), ('CriOS', 'Chrome'),
        ('Chrome/', 'Chrome'), ('Safari/', 'Safari'),
    )
    for marker, name in checks:
        if marker in ua:
            return name
    return ''


def _major(version):
    found = re.match(r'(\d+)', str(version or ''))
    return int(found.group(1)) if found else None


def _short_version(version):
    """«14.0.0» → «14», «17.5.1» → «17.5»."""
    parts = [part for part in re.split(r'[._]', str(version or '')) if part.isdigit()]
    if not parts:
        return ''
    if len(parts) == 1 or parts[1] == '0':
        return parts[0]
    return f'{parts[0]}.{parts[1]}'


def _model_label(model):
    for prefix, brand in _BRAND_BY_PREFIX:
        if model.upper().startswith(prefix):
            return f'{brand} {model}'
    if model.lower().startswith('pixel'):
        return f'Google {model}'
    return model


def describe(info, user_agent=''):
    """Подпись устройства из того, что прислал браузер, и строки User-Agent. Пусто — не знаем ничего."""
    info = info or {}
    ua = str(user_agent or '')
    model = info.get('model') or ''
    platform = (info.get('platform') or '').strip()
    platform_version = info.get('platform_version') or ''

    device = ''
    system = ''
    apple = re.search(r'\b(iPhone|iPad|iPod)\b.*?OS (\d+)[_.](\d+)', ua)
    if apple:
        device = apple.group(1)
        system = f"{'iPadOS' if device == 'iPad' else 'iOS'} {apple.group(2)}" + (
            f'.{apple.group(3)}' if apple.group(3) != '0' else '')
    elif 'Android' in ua or platform.lower() == 'android':
        model = model or _android_model_from_ua(ua)
        # Модели нет (Firefox, вебвью) — подпись начинается с системы; планшет назван словом.
        device = _model_label(model) if model else ('Планшет' if info.get('mobile') is False else '')
        ua_version = re.search(r'Android ([\d.]+)', ua)
        version = _short_version(platform_version) or _short_version(ua_version.group(1) if ua_version else '')
        system = f'Android {version}' if version else 'Android'
    elif 'Windows' in ua or platform.lower() == 'windows':
        major = _major(platform_version)
        # Подсказка клиента: 13 и выше — Windows 11, 1–10 — Windows 10 (так их нумерует Chrome).
        system = 'Windows 11' if major and major >= 13 else ('Windows 10' if major else 'Windows')
    elif 'Macintosh' in ua or platform.lower() == 'macos':
        device = 'Mac'
        major = _major(platform_version)
        system = f'macOS {major}' if major and major >= 11 else 'macOS'
    elif 'CrOS' in ua or platform.lower() == 'chrome os':
        system = 'ChromeOS'
    elif 'Linux' in ua or platform.lower() == 'linux':
        system = 'Linux'

    parts = [part for part in (device, system, _browser(ua)) if part]
    return ' · '.join(parts)
