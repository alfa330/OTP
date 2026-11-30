"""Реплики: подсказки по тексту, проверка дубля, обработка звука и время слов.

Всё из скилла video (vidkit/voice.py), где это проверено на роликах портала 13–30.11.2026:

* подсказки до синтеза ничего не стоят: цифры (голос сам выбирает падеж), латиница (бренды надёжнее
  кириллицей с ударением), тире посреди фразы (долгая пауза — фраза звучит оборванной), длина;
* дубль проверяется бесплатно, без распознавания: у мужского голоса — доля тона ниже 150 Гц (сбой
  «чужим» женским голосом), у всех — темп чистой речи 2,3–9 слога/с (бывает дубль, растянутый вдвое);
* звук: PCM 24 кГц → 48 кГц, atempo (скорость без смены высоты), тишина по краям срезана, громкость
  реплики −19 LUFS; время слов TTS не отдаёт — «часы речи»: слоги делят звучащую часть фразы, фразы
  заякорены на паузы у знаков препинания (ошибка 0,1–0,3 с).
"""
import hashlib
import re

import numpy as np

from . import ff
from .pitch import low_pitch_share

SR = 48000
CLIP_LUFS = -19.0
VOWELS = set('аеёиоуыэюяАЕЁИОУЫЭЮЯaeiouyAEIOUY' + 'әөүұіӘӨҮҰІ')
STRESS = '́'
GLITCH_RATE = (2.3, 9.0)      # вне — сбой дубля, автоповтор
NORMAL_RATE = (3.2, 7.0)      # вне — пометка «послушать» (фразы от 5 слов)
# Порог «мужской голос» (доля тона < 150 Гц): у Charon откалиброван 0,15; у других мужских голосов —
# 0,095, как у ИИ-водителей «Тренажёра» (их сбой «женским голосом» даёт 0–0,09).
MALE_SHARE = {'Charon': 0.15}
MALE_SHARE_DEFAULT = 0.095
GENDERS = {'Charon': 'male', 'Iapetus': 'male', 'Rasalgethi': 'male', 'Sadaltager': 'male',
           'Kore': 'female', 'Erinome': 'female', 'Sulafat': 'female', 'Aoede': 'female'}


def plain(text):
    return str(text or '').replace(STRESS, '')


def syllables(text):
    return sum(ch in VOWELS for ch in plain(text))


def lint(speech):
    """Подсказки до синтеза. Не запрет — решает автор реплики."""
    out = []
    body = str(speech or '').strip()
    if re.search(r'\d', body):
        out.append('цифры — голос сам выбирает падеж и ударение; надёжнее словами')
    if re.search(r'[A-Za-z]', body):
        out.append('латиница — названия надёжнее кириллицей со знаком ударения («Ай-ко́р», «Телегра́м»)')
    if re.search(r'\s[—–]\s', body.rstrip('.!?…')):
        out.append('тире посреди фразы — голос делает долгую паузу, фраза звучит оборванной')
    words = len(body.split())
    if words > 32:
        out.append(f'{words} слов — длинная реплика, лучше разбить на две')
    for m in re.finditer(STRESS, body):
        if m.start() == 0 or body[m.start() - 1] not in VOWELS:
            out.append('знак ударения U+0301 стоит не после гласной')
            break
    return out


def cache_key(model, voice, style, speech, take=1):
    base = f'{model}|{voice}|{style}|{speech}'
    if take and int(take) > 1:
        base += f'|take{int(take)}'
    return hashlib.sha1(base.encode('utf-8')).hexdigest()[:16]


# ── проверка дубля ───────────────────────────────────────────────────────────
def frames_db(x, win=0.01):
    n = int(SR * win)
    k = len(x) // n
    if k == 0:
        return np.array([-120.0])
    return 20 * np.log10(np.sqrt((x[:k * n].reshape(k, n) ** 2).mean(axis=1) + 1e-12))


def _voiced_mask(x):
    db = frames_db(x)
    voiced = db > (db.max() - 38)
    run = 0
    for i in range(len(voiced)):
        if not voiced[i]:
            run += 1
        else:
            if 0 < run < 12:          # провалы короче 120 мс (смычки согласных) — тоже речь
                voiced[i - run:i] = True
            run = 0
    return voiced


def speech_seconds(x):
    return max(float(_voiced_mask(x).sum()) * 0.01, 0.05)


def check_take(pcm, rate, speech, voice, finish_reason=None):
    """(годится?, причина, сводка) — проверки дубля без распознавания."""
    if not pcm:
        return False, 'пустой звук', {}
    pitch = low_pitch_share(pcm, rate)
    natural = ff.pcm16_to_float(pcm, rate, SR)
    rate_nat = syllables(speech) / speech_seconds(natural)
    info = {'pitch': pitch, 'syl_per_s_natural': round(rate_nat, 2)}
    if GENDERS.get(voice) == 'male' and pitch.get('low150') is not None:
        need = MALE_SHARE.get(voice, MALE_SHARE_DEFAULT)
        if pitch['low150'] < need:
            return False, f'голос не мужской (доля тона ниже 150 Гц {pitch["low150"]}) — сбой синтеза', info
    if syllables(speech) >= 6 and not (GLITCH_RATE[0] <= rate_nat <= GLITCH_RATE[1]):
        return False, f'темп синтеза {rate_nat:.1f} слог/с — дубль растянут или скомкан', info
    if finish_reason not in (None, 'STOP'):
        return False, f'синтез оборван ({finish_reason})', info
    return True, '', info


# ── обработка ────────────────────────────────────────────────────────────────
def edges(x, below_peak_db=50.0):
    db = frames_db(x)
    loud = np.where(db > db.max() - below_peak_db)[0]
    if not len(loud):
        return 0, len(x)
    n = int(SR * 0.01)
    return loud[0] * n, min(len(x), (loud[-1] + 1) * n)


def process(raw_pcm, rate, tempo):
    """Сырой синтез → обработанная реплика (float64, 48 кГц) и длительность чистой речи до ускорения."""
    natural = ff.pcm16_to_float(raw_pcm, rate, SR)
    natural_s = speech_seconds(natural)
    x = ff.atempo(natural, tempo, SR)
    start, end = edges(x)
    start = max(0, start - int(0.06 * SR))
    end = min(len(x), end + int(0.15 * SR))
    x = x[start:end].copy()
    fade_in, fade_out = int(0.01 * SR), int(0.04 * SR)
    if len(x) > fade_in + fade_out:
        x[:fade_in] *= np.linspace(0, 1, fade_in)
        x[-fade_out:] *= np.linspace(1, 0, fade_out)
    level = ff.lufs_of(x, SR)
    if np.isfinite(level) and level > -70:
        x = x * 10 ** ((CLIP_LUFS - level) / 20)
    return x, natural_s


def write_wav(path, x):
    import wave
    peak = float(np.abs(x).max()) if len(x) else 0.0
    y = x / peak * 0.89 if peak > 0.89 else x
    data = (np.clip(y, -1, 1) * 32767).astype('<i2')
    with wave.open(path, 'wb') as fh:
        fh.setnchannels(1)
        fh.setsampwidth(2)
        fh.setframerate(SR)
        fh.writeframes(data.tobytes())


BREAK_AFTER = re.compile(r'[.,:;!?…»)]$')
DASHES = {'—', '–', '-'}


def word_times(text, x):
    """Начала и концы слов по «часам речи», заякоренным на паузы у знаков препинания и тире."""
    voiced = _voiced_mask(x)
    idx = np.where(voiced)[0]
    if not len(idx):
        return []
    first, last = idx[0], idx[-1] + 1
    gaps, run = [], 0
    for i in range(first, last):
        if not voiced[i]:
            run += 1
        else:
            if run >= 15:
                gaps.append((i - run, i))
            run = 0
    tokens, breaks = [], []
    for tok in [t for t in plain(text).split() if t]:
        if tok in DASHES:
            if breaks:
                breaks[-1] = True
            continue
        tokens.append(tok)
        breaks.append(bool(BREAK_AFTER.search(tok)))
    if not tokens:
        return []
    breaks[-1] = False
    weights = [max(syllables(t), 0.35) for t in tokens]
    total_w = sum(weights)
    clock = np.cumsum(voiced[first:last])
    total_v = clock[-1]
    cum = np.cumsum(weights)
    bounds = [i for i, b in enumerate(breaks) if b]
    est = {i: first + int(np.searchsorted(clock, cum[i] / total_w * total_v)) for i in bounds}
    assigned = {}
    for g0, g1 in sorted(gaps, key=lambda g: g[0] - g[1]):          # длинные паузы — первыми
        free = [i for i in bounds if i not in assigned]
        if not free:
            break
        near = min(free, key=lambda i: abs(est[i] - (g0 + g1) / 2))
        if abs(est[near] - (g0 + g1) / 2) <= 100:                     # не дальше 1 с
            assigned[near] = (g0, g1)
    ordered, last_g = {}, -1
    for i in sorted(assigned):
        if assigned[i][0] > last_g:
            ordered[i] = assigned[i]
            last_g = assigned[i][1]
    segments, start_tok, seg_start = [], 0, first
    for i in sorted(ordered):
        g0, g1 = ordered[i]
        segments.append((start_tok, i + 1, seg_start, g0))
        start_tok, seg_start = i + 1, g1
    segments.append((start_tok, len(tokens), seg_start, last))
    out = []
    for t0, t1, f0, f1 in segments:
        seg_voiced = voiced[f0:f1]
        if not len(seg_voiced):
            continue
        sclock = np.cumsum(seg_voiced)
        stotal = max(sclock[-1], 1)
        w = weights[t0:t1]
        wsum = max(sum(w), 1e-9)
        acc = 0.0
        for k, tok in enumerate(tokens[t0:t1]):
            a = acc / wsum * stotal
            b = (acc + w[k]) / wsum * stotal
            fa = f0 + min(int(np.searchsorted(sclock, a + 0.5)), len(sclock) - 1)
            fb = f0 + min(int(np.searchsorted(sclock, b - 0.5)), len(sclock) - 1)
            acc += w[k]
            word = re.sub(r'[^\wА-Яа-яЁё\-]', '', tok)
            out.append({'w': word, 't': round(fa * 0.01, 3), 'e': round(fb * 0.01 + 0.01, 3)})
    return out


def find_word(words, needle, after=0.0):
    """Время начала слова (без учёта регистра и ударения; можно начало слова: «логин» найдёт «логином»)."""
    want = plain(needle).strip().lower().strip('«»"\'.,:;!?')
    if not want:
        return None
    first_word = want.split()[0]
    for item in words:
        if item['t'] + 1e-6 < after:
            continue
        if item['w'].lower().startswith(first_word):
            return item['t']
    return None
