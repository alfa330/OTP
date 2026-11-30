"""Голоса и манеры озвучки роликов.

Голоса — готовые голоса Gemini TTS (те же имена у Vertex и AI Studio). Список закрытый: MCP выбирает
только из него. Описания — характеристики Google в переводе, без своих догадок; пол — по справочнику
голосов Google (Chirp 3 HD — те же имена). Charon — по умолчанию: им озвучены ролики портала
(скилл video, 26.11.2026).

Манеры — строки стиля из скилла video (lesson — диктор видеоинструкции, promo — презентация); своя манера
— до STYLE_MAX символов. Манера стоит ПЕРЕД командой «произнеси ровно»: если команда не последняя строка,
модель зачитывает стиль вслух (voice_trainer/routes.py, _tts_vertex).
"""

DEFAULT_VOICE = 'Charon'

# (имя, пол, характер) — порядок = порядок в списке MCP.
VOICES = (
    ('Charon', 'male', 'информативный — голос роликов портала'),
    ('Iapetus', 'male', 'чёткий'),
    ('Rasalgethi', 'male', 'информативный'),
    ('Sadaltager', 'male', 'знающий'),
    ('Kore', 'female', 'твёрдый'),
    ('Erinome', 'female', 'чёткий'),
    ('Sulafat', 'female', 'тёплый'),
    ('Aoede', 'female', 'лёгкий'),
)
VOICE_NAMES = {name.lower(): name for name, _gender, _note in VOICES}

STYLES = {
    'lesson': ('Говори как диктор короткой обучающей видеоинструкции для сотрудников: голос спокойный, '
               'доброжелательный и уверенный. Дикция чёткая, окончания не проглатывай, темп ровный, без спешки. '
               'Ударения — по нормам русского литературного языка.'),
    'promo': ('Говори как диктор презентационного ролика компании: голос уверенный, живой и тёплый, с лёгкой '
              'улыбкой в интонации. Дикция чёткая, окончания не проглатывай, без спешки и без пафоса. '
              'Ударения — по нормам русского литературного языка.'),
}
DEFAULT_STYLE = 'lesson'
STYLE_MAX = 300
SAY_EXACTLY = 'Произнеси ровно этот текст и ничего больше, без комментариев:\n\n'


def voice_name(raw):
    """Имя голоса из списка (регистр не важен) или None."""
    return VOICE_NAMES.get(str(raw or '').strip().lower())


def style_text(raw):
    """(текст манеры, ключ для журнала) или (None, None) — пустая или слишком длинная своя манера."""
    value = str(raw or DEFAULT_STYLE).strip()
    if value in STYLES:
        return STYLES[value], value
    if not value or len(value) > STYLE_MAX:
        return None, None
    return value, 'custom'


def prompt(style, text):
    return f'{style}\n\n{SAY_EXACTLY}{text}'


def catalog():
    return [{'name': name, 'gender': gender, 'note': note, 'default': name == DEFAULT_VOICE}
            for name, gender, note in VOICES]
