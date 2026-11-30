"""Основной тон (YIN) — бесплатная проверка, что реплику сказал голос нужного пола.

Charon изредка отвечает чужим (женским) голосом посреди ролика (скилл video, 25.11.2026). Медиана тона не
годится — мужская реплика с высокой интонацией тоже даёт 190+ Гц. Надёжный признак — доля звонких кадров
ниже 150 Гц: у Charon 0,20–0,75, у сбоя 0,07–0,09. Мерить только СЫРОЙ синтез: после atempo и AAC YIN
завышает тон.
"""
import numpy as np


def yin_track(x, sr, fmin=60, fmax=400, win=0.04, hop=0.01, thresh=0.12):
    n, h = int(sr * win), int(sr * hop)
    tau_min, tau_max = int(sr / fmax), int(sr / fmin)
    starts = list(range(0, max(0, len(x) - n - tau_max), h))
    if not starts:
        return np.array([])
    rms = np.array([np.sqrt((x[i:i + n] ** 2).mean()) for i in starts])
    ref = np.percentile(rms, 90)
    out = []
    taus = np.arange(1, tau_max + 1)
    for k, i in enumerate(starts):
        if rms[k] < ref * 0.2:
            out.append(np.nan)
            continue
        frame = x[i:i + n + tau_max]
        base = frame[:n]
        d = np.array([((base - frame[t:t + n]) ** 2).sum() for t in taus])
        cmnd = d * taus / (np.cumsum(d) + 1e-12)
        cand = np.where(cmnd[tau_min - 1:] < thresh)[0]
        if not len(cand):
            out.append(np.nan)
            continue
        t = cand[0] + tau_min - 1
        while t + 1 < len(cmnd) and cmnd[t + 1] < cmnd[t]:
            t += 1
        out.append(sr / (t + 1))
    return np.array(out)


def low_pitch_share(pcm16, rate, low_hz=150.0):
    """Сводка тона сырого PCM 16 бит моно: доля звонких кадров ниже low_hz и медиана."""
    x = np.frombuffer(pcm16, '<i2').astype(np.float64) / 32768.0
    step = max(1, rate // 16000)
    track = yin_track(x[::step], rate // step)
    voiced = track[~np.isnan(track)] if len(track) else track
    if not len(voiced):
        return {'low150': None, 'median_hz': None, 'voiced_frames': 0}
    return {'low150': round(float((voiced < low_hz).mean()), 3), 'median_hz': round(float(np.median(voiced)), 1),
            'voiced_frames': int(len(voiced))}
