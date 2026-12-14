# -*- coding: utf-8 -*-
"""Записи звонков и голосовые сообщения → расшифровка с ролями «Менеджер / Клиент» (БФТ, ФТ-2).

Запись звонка. Станция отдела продаж своих файлов наружу не отдаёт: запись забирает мост
«Касаний» по заказу в cdr_audio_jobs (тот же путь, что у «Из АТС» и ежедневной выборки ИИ) и
кладёт в облако портала; путь — в cdr_audio_jobs.audio_path. Заказ без строки пула
(imported_call_id = NULL): разбору нецелевых строка журнала не нужна, а повтор заказа сторожит
qa_nt_calls.audio_job_id.

Расшифровка — Soniox (call_qa.asr.soniox), языки kk+ru, с разделением на голоса. Кто из голосов
менеджер, решает call_qa.speaker_roles по самопредставлению («звоню из таксопарка», «меня зовут»),
а без него — кто больше говорит; модель анализа потом уточняет сторону сама (analyze.py), и
карточка показывает её решение.

Голосовое клиента в WhatsApp — файлом из API истории чатов Syntony (ссылка живёт 5 минут и
просится перед скачиванием), тем же Soniox без разделения на голоса.

Звонок короче нормы (настройка «короткий звонок», по умолчанию 10 с) не расшифровывается: это
«недозвон / сброс» по БФТ.
"""

from __future__ import annotations

import logging
import os
import tempfile

from call_qa import speaker_roles

logger = logging.getLogger(__name__)

MAX_AUDIO_BYTES = 60 * 1024 * 1024
ROLE_MANAGER = 'manager'
ROLE_CLIENT = 'client'


# ── Заказ записи мосту ───────────────────────────────────────────────────────

def enqueue_call_audio(cursor, linkedid, recording_url):
    """Заказ мосту на запись разговора → id заказа."""
    cursor.execute("""
        INSERT INTO cdr_audio_jobs (linkedid, recording_url, imported_call_id, requested_by)
        VALUES (%s, %s, NULL, NULL)
        RETURNING id
    """, (str(linkedid)[:64], str(recording_url)[:1000]))
    return int(cursor.fetchone()[0])


def audio_jobs_state(cursor, job_ids):
    """Состояние заказов: {id: (status, audio_path, error)}."""
    ids = [int(job_id) for job_id in job_ids if job_id]
    if not ids:
        return {}
    cursor.execute("""
        SELECT id, status, audio_path, error FROM cdr_audio_jobs WHERE id = ANY(%s)
    """, (ids,))
    return {int(row[0]): (row[1], row[2], row[3]) for row in cursor.fetchall()}


def retry_audio_job(cursor, job_id):
    """Сгоревший заказ — снова в очередь (кнопка «Повторить» в карточке)."""
    cursor.execute("""
        UPDATE cdr_audio_jobs
           SET status = 'pending', attempts = 0, claimed_at = NULL, claimed_by = NULL,
               finished_at = NULL, error = NULL
         WHERE id = %s AND status IN ('error', 'missing')
    """, (int(job_id),))
    return bool(cursor.rowcount)


# ── Облако ───────────────────────────────────────────────────────────────────

def _bucket_blob(audio_path):
    bucket, _, blob = str(audio_path or '').partition('/')
    if not bucket or not blob:
        raise ValueError('путь записи без бакета')
    return bucket, blob


def download(audio_path):
    """Запись из облака портала → байты."""
    from common.gcs_client import thread_client
    bucket, blob = _bucket_blob(audio_path)
    data = thread_client().bucket(bucket).blob(blob).download_as_bytes(timeout=(10, 120))
    if len(data) > MAX_AUDIO_BYTES:
        raise ValueError('запись больше %d МБ' % (MAX_AUDIO_BYTES // (1024 * 1024)))
    return data


def _response_type(blob):
    lowered = str(blob or '').lower()
    if lowered.endswith('.wav'):
        return 'audio/wav'
    if lowered.endswith(('.ogg', '.oga')):
        return 'audio/ogg'
    if lowered.endswith('.gsm'):
        return 'audio/gsm'
    return 'audio/mpeg'


def signed_url(audio_path, minutes=60):
    """Подписанная ссылка для плеера карточки; None — не вышло (карточка покажет без плеера)."""
    if not audio_path:
        return None
    try:
        from datetime import timedelta
        from common.gcs_client import thread_client
        bucket, blob = _bucket_blob(audio_path)
        return thread_client().bucket(bucket).blob(blob).generate_signed_url(
            version='v4', expiration=timedelta(minutes=minutes), method='GET',
            response_type=_response_type(blob))
    except Exception:  # noqa: BLE001 — без плеера карточка всё равно открывается
        logger.warning('nontarget: подписанная ссылка на запись не получена', exc_info=True)
        return None


# ── Расшифровка ──────────────────────────────────────────────────────────────

def lines_from_tokens(tokens):
    """Токены Soniox → реплики {spk, start_ms, end_ms, seg: [{t}]} — форма call_qa.speaker_roles."""
    lines, current, speaker = [], None, object()
    for token in tokens or []:
        if not isinstance(token, dict):
            continue
        text = str(token.get('text') or '')
        voice = token.get('speaker')
        voice = None if voice is None else str(voice)
        if current is None or voice != speaker:
            if current and ''.join(seg['t'] for seg in current['seg']).strip():
                lines.append(current)
            speaker = voice
            current = {'spk': voice, 'start_ms': token.get('start_time_ms'),
                       'end_ms': token.get('end_time_ms'), 'seg': [{'t': text}]}
        else:
            current['seg'][-1]['t'] += text
            if token.get('end_time_ms') is not None:
                current['end_ms'] = token.get('end_time_ms')
    if current and ''.join(seg['t'] for seg in current['seg']).strip():
        lines.append(current)
    return lines


def assign_roles(lines, manager_voices=None):
    """Реплики → [{spk, role, start_ms, end_ms, text}]. manager_voices — решение модели;
    без него — правила speaker_roles (самопредставление, затем доля речи)."""
    if manager_voices:
        roles = {'operator': [str(voice) for voice in manager_voices], 'method': 'model'}
    else:
        roles = speaker_roles.resolve(lines) or {'operator': [], 'method': 'unknown'}
    operators = {str(voice) for voice in roles.get('operator') or []}
    out = []
    for line in lines or []:
        text = ''.join(seg.get('t') or '' for seg in line.get('seg') or []).strip()
        if not text:
            continue
        voice = line.get('spk')
        out.append({'spk': voice, 'role': ROLE_MANAGER if voice in operators else ROLE_CLIENT,
                    'start_ms': line.get('start_ms'), 'end_ms': line.get('end_ms'), 'text': text})
    return out, roles.get('method')


def relabel(transcript, manager_voices):
    """Готовую расшифровку — под решение модели, кто менеджер (без повторного ASR)."""
    voices = {str(voice) for voice in manager_voices or []}
    if not voices:
        return transcript
    return [dict(line, role=ROLE_MANAGER if str(line.get('spk')) in voices else ROLE_CLIENT)
            for line in transcript or []]


def _transcribe_file(data, suffix, diarize):
    from call_qa.asr import soniox
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, 'audio' + suffix)
        with open(path, 'wb') as handle:
            handle.write(data)
        return soniox.transcribe_file_full(path, diarize=diarize)


def transcribe_call(data, suffix='.wav'):
    """Запись звонка → {transcript, roles_method, meta}."""
    got = _transcribe_file(data, suffix, diarize=True)
    lines = lines_from_tokens(got.get('tokens'))
    transcript, method = assign_roles(lines)
    meta = dict(got.get('meta') or {})
    meta['roles_method'] = method
    return {'transcript': transcript, 'meta': meta}


def transcribe_voice(data, suffix='.ogg'):
    """Голосовое сообщение → (текст, длительность мс)."""
    got = _transcribe_file(data, suffix, diarize=False)
    text = ''.join(str(token.get('text') or '') for token in got.get('tokens') or []
                   if isinstance(token, dict)).strip()
    return text, (got.get('meta') or {}).get('audio_duration_ms')


def suffix_for(path_or_mime):
    value = str(path_or_mime or '').lower()
    for mark, suffix in (('wav', '.wav'), ('mpeg', '.mp3'), ('mp3', '.mp3'), ('ogg', '.ogg'),
                         ('opus', '.ogg'), ('m4a', '.m4a'), ('mp4', '.m4a'), ('aac', '.aac'),
                         ('webm', '.webm'), ('gsm', '.gsm')):
        if mark in value:
            return suffix
    return '.wav'


def fetch_voice(message_id):
    """Голосовое из Syntony: ссылка (5 минут) → байты, тип."""
    import requests
    from syntony_chats import client as chats_client
    config = chats_client.load_config()
    if config is None:
        raise RuntimeError('нет ключа истории чатов Syntony')
    link = chats_client.file_link(config, message_id)
    response = requests.get(link['url'], timeout=(5, 60), allow_redirects=False)
    if response.status_code != 200:
        raise RuntimeError('файл голосового: HTTP %s' % response.status_code)
    data = response.content or b''
    if not data or len(data) > MAX_AUDIO_BYTES:
        raise RuntimeError('файл голосового пустой или слишком большой')
    return data, link.get('mimeType') or link.get('fileName') or ''
