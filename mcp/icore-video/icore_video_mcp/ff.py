"""ffmpeg: бинарник из пакета imageio-ffmpeg (ставить ffmpeg в систему не нужно) и общие замеры."""
import os
import re
import shutil
import subprocess

import numpy as np

_CREATE_NO_WINDOW = 0x08000000 if os.name == 'nt' else 0     # без чёрного окна консоли на Windows


def ffmpeg():
    for candidate in (os.environ.get('ICORE_VIDEO_FFMPEG'),):
        if candidate and os.path.exists(candidate):
            return candidate
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:  # noqa: BLE001 — нет пакета или бинарника: системный ffmpeg
        found = shutil.which('ffmpeg')
        if found:
            return found
    raise RuntimeError('не найден ffmpeg (пакет imageio-ffmpeg не установился)')


def _run(args, **kwargs):
    kwargs.setdefault('creationflags', _CREATE_NO_WINDOW)
    return subprocess.run(args, **kwargs)


def run(args, **kwargs):
    kwargs.setdefault('check', True)
    kwargs.setdefault('capture_output', True)
    return _run([ffmpeg(), '-y', '-hide_banner', '-loglevel', 'error', *args], **kwargs)


def stderr_of(args, input_bytes=None):
    return _run([ffmpeg(), '-hide_banner', '-nostats', *args], input=input_bytes,
                capture_output=True).stderr.decode('utf-8', 'replace')


def popen(args):
    return subprocess.Popen([ffmpeg(), '-y', '-hide_banner', '-loglevel', 'error', *args], stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, creationflags=_CREATE_NO_WINDOW)


def loudness(path):
    """(интегральная громкость LUFS, истинный пик dBTP) файла."""
    err = stderr_of(['-i', path, '-map', '0:a:0', '-af', 'ebur128=peak=true:framelog=quiet', '-f', 'null', '-'])
    lufs = re.findall(r'I:\s+(-?[\d.]+) LUFS', err)
    peak = re.findall(r'Peak:\s+(-?[\d.]+|-inf) dBFS', err)
    return (float(lufs[-1]) if lufs else float('nan'),
            float(peak[-1]) if peak and peak[-1] != '-inf' else float('-inf'))


def duration(path):
    err = stderr_of(['-i', path])
    m = re.search(r'Duration:\s+(\d+):(\d+):([\d.]+)', err)
    if not m:
        raise RuntimeError(f'не прочитать длительность {path}')
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def pcm16_to_float(pcm, rate, sr=48000):
    raw = _run([ffmpeg(), '-v', 'error', '-f', 's16le', '-ar', str(rate), '-ac', '1', '-i', '-',
                '-ar', str(sr), '-f', 'f32le', '-'], input=pcm, capture_output=True, check=True).stdout
    return np.frombuffer(raw, '<f4').astype(np.float64)


def atempo(x, factor, sr=48000):
    """Ускорение без смены высоты голоса — как плеер «1,25×»."""
    if abs(factor - 1) < 1e-3:
        return x
    chain, f = [], factor
    while f > 2.0:
        chain.append('atempo=2.0')
        f /= 2.0
    while f < 0.5:
        chain.append('atempo=0.5')
        f /= 0.5
    chain.append(f'atempo={f:.6f}')
    raw = _run([ffmpeg(), '-v', 'error', '-f', 'f32le', '-ar', str(sr), '-ac', '1', '-i', '-',
                '-af', ','.join(chain), '-f', 'f32le', '-'],
               input=x.astype('<f4').tobytes(), capture_output=True, check=True).stdout
    return np.frombuffer(raw, '<f4').astype(np.float64)


def lufs_of(x, sr=48000):
    err = stderr_of(['-f', 'f32le', '-ar', str(sr), '-ac', '1', '-i', 'pipe:0', '-af', 'ebur128=framelog=quiet',
                     '-f', 'null', '-'], input_bytes=x.astype('<f4').tobytes())
    found = re.findall(r'I:\s+(-?[\d.]+) LUFS', err)
    return float(found[-1]) if found else float('nan')
