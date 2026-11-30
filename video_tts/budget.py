"""Деньги озвучки: худший случай до запроса, настоящая цена после, лимиты.

Тариф — vertex_budget.prices (тот же, по которому сторож дневного лимита Vertex считает день; у TTS
1 $ за 1 млн токенов текста и 20 $ за 1 млн токенов звука, сверено со счётом Google 23.11.2026).

Худший случай — как в скилле video (vidkit/voice.py), откуда пришёл опыт: модель озвучки не принимает
maxOutputTokens (400 и при 645, и при 8192 — проверено 25.11.2026), поэтому длину ответа ограничить
нечем, кроме длины текста. Ожидаемая длительность — по слогам (с запасом: 4 слога в секунду, обычный
Charon говорит 3,5–5,5) и не короче, чем по знакам; худший ответ — вчетверо длиннее ожидаемого. Цифры
и латиница слогов не дают, а звучат долго: цифра считается за два слога.
"""
from datetime import datetime, timedelta, timezone

from vertex_budget import prices

TOK_PER_S = 25                 # токенов звука на секунду речи (Gemini TTS)
WORST_FACTOR = 4
VOWELS = set('аеёиоуыэюяАЕЁИОУЫЭЮЯaeiouyAEIOUY' + 'әөүұіӘӨҮҰІ')
STRESS = '́'

# Владелец 30.11.2026: сначала «лимит в 1 доллар для создания ролика», в тот же день уточнил — «лимит 1 доллар
# это в день». На человека: доступ выдаётся каждому отдельно (панель суперадмина), и лимит — его.
DEFAULT_USER_DAILY_USD = 1.0
ALMATY = timezone(timedelta(hours=5))   # день человека — по Алматы, с полуночи
MAX_CHARS = 600                # одна реплика; обычная — 1–2 предложения (~150 знаков)


def plain(text):
    return str(text or '').replace(STRESS, '')


def syllables(text):
    body = plain(text)
    return sum(ch in VOWELS for ch in body) + 2 * sum(ch.isdigit() for ch in body)


def expected_seconds(text):
    body = plain(text).strip()
    return max(syllables(body) / 4.0, len(body) / 14.0) + 1.5


def prompt_tokens(prompt_text):
    return len(prompt_text) // 2 + 50


def worst_case(prompt_text, text, model):
    """(токенов звука в худшем случае, $ худшего случая)."""
    (price_in, price_out), _known = prices.price_for(model)
    audio_tokens = int(expected_seconds(text) * TOK_PER_S * WORST_FACTOR)
    usd = audio_tokens * price_out / 1e6 + prompt_tokens(prompt_text) * price_in / 1e6
    return audio_tokens, round(usd, 6)


def usage_tokens(usage):
    """(токены звука, токены текста) из usageMetadata ответа Vertex."""
    usage = usage or {}
    audio = 0
    details = usage.get('candidatesTokensDetails') or []
    for detail in details:
        if str(detail.get('modality') or '').upper() == 'AUDIO':
            audio += int(detail.get('tokenCount') or 0)
    if not details:
        audio = int(usage.get('candidatesTokenCount') or 0)
    return audio, int(usage.get('promptTokenCount') or 0)


def actual_cost(usage, model, audio_seconds=0.0):
    """($, токены звука, токены текста). Без usageMetadata — по длительности звука (25 токенов в секунду)."""
    (price_in, price_out), _known = prices.price_for(model)
    audio, text = usage_tokens(usage)
    if not audio and audio_seconds:
        audio = int(round(audio_seconds * TOK_PER_S))
    return round(audio * price_out / 1e6 + text * price_in / 1e6, 6), audio, text


def day_bounds(now=None):
    """(начало, конец) суток по Алматы — aware datetime для сравнения с TIMESTAMPTZ."""
    now = now or datetime.now(ALMATY)
    local = now.astimezone(ALMATY)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return start, start + timedelta(days=1)


def limit_from_env(env, key, default):
    try:
        value = float(str(env(key) or '').replace(',', '.'))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default
