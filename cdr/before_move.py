# -*- coding: utf-8 -*-
"""Записи ОП до переезда АТС (11.12.2026 04:19): из архива в облаке — сразу, без моста.

18.12.2026, отдел продаж: в «Журнале оценок» не открывались звонки за 7.12 и другие дни. Записи 1–8 и
10.12 лежат в архиве в облаке (cdr/archive.py), но портал брал их оттуда только тогда, когда мост,
сходив на станцию, отвечал «файла нет». В тот день мост завис (связь шлюза со станцией), и заказы
старых записей ждали его без конца, хотя станция их не отдаст всё равно: до переезда она их не
писала. Заодно стояли заказы, сгоревшие на ошибках моста 11–15.12: «файла нет» от него не пришло, и
в архив за ними никто не заглянул.

Теперь запись до переезда портал берёт сам: есть в архиве — «Касаниям» ссылка на архивный объект,
журналу — копия, сделанная облаком; нет — сразу честное «осталась на старом хранилище». Мост нужен
только записям новой станции. Не ответил архив — всё как раньше: заказ ждёт моста.

Здесь — решение и запись итога в заказ. В облако ходят функции монолита (archived_audio,
copy_archived_audio — bot_schedule2): у раздела своего хранилища нет.
"""

from . import recordings

FOUND = 'found'              # взята из архива, заказ закрыт
ABSENT = 'absent'            # в архиве её нет
UNKNOWN = 'unknown'          # архив не ответил или копировать нечем — решить нельзя
COPY_FAILED = 'copy_failed'  # в архиве есть, копия для журнала не вышла

# Причина в заказе. Человеку её не показывают: экран объясняет отказ сам (recordings.message_of).
NOT_IN_ARCHIVE = 'запись до переезда АТС: в архиве в облаке её нет'


def is_before_move(recording_url):
    """Сделана ли запись на старой станции — по времени из имени файла (recordings.recorded_at)."""
    made = recordings.recorded_at(recording_url)
    return made is not None and made < recordings.STATION_MOVED_AT


def take_from_archive(db, queries, job, archived_audio, copy_archived_audio, log):
    """Запись заказа из архива → (итог, audio_path, причина).

    «Касаниям» и разбору «Маркетинга» годится сама архивная запись: плеер получит подписанную
    ссылку прямо на неё. Строке журнала — только копия у записей портала: строку удаляют вместе с
    файлом, и путь в архив стёр бы саму архивную запись. Наружу не бросает: архив — запасной путь."""
    if archived_audio is None:
        return UNKNOWN, None, None
    try:
        found = archived_audio(job['recording_url'])
    except Exception:  # noqa: BLE001 — недоступный архив не должен ронять ни ручку, ни приём отказа
        log.warning('Касания: архив записей не ответил по %s', job['linkedid'], exc_info=True)
        return UNKNOWN, None, None
    if not found:
        return ABSENT, None, None
    audio_path, size = found
    imported_call_id = job.get('imported_call_id')
    if imported_call_id is not None:
        if copy_archived_audio is None:
            return UNKNOWN, None, None
        try:
            audio_path = copy_archived_audio(audio_path, job['linkedid'], imported_call_id)
        except Exception as exc:  # noqa: BLE001
            log.warning('Касания: запись %s из архива не скопировалась: %s', job['linkedid'], exc)
            return COPY_FAILED, None, 'портал: запись из архива не сохранилась: %s' % str(exc)[:300]
    with db._get_cursor() as cursor:
        queries.mark_audio_done(cursor, job['id'], audio_path, size)
    log.info('Касания: запись %s взята из архива, %d байт, %s', job['linkedid'], int(size or 0),
             'копия для журнала' if imported_call_id is not None else 'без копии')
    return FOUND, audio_path, None


def settle(db, queries, job, archived_audio, copy_archived_audio, log):
    """Запись до переезда — без моста. → ('done', audio_path), ('missing', None) или (None, None),
    если правило не про эту запись (новая станция, уже готова, не похожа на запись станции) или
    архив сейчас ответить не смог: тогда заказ живёт как раньше и ждёт моста."""
    if not job or (job.get('status') == 'done' and job.get('audio_path')):
        return None, None
    if not is_before_move(job.get('recording_url')):
        return None, None
    outcome, audio_path, _reason = take_from_archive(db, queries, job, archived_audio,
                                                     copy_archived_audio, log)
    if outcome == FOUND:
        return 'done', audio_path
    if outcome == ABSENT:
        if job.get('status') != 'missing':
            with db._get_cursor() as cursor:
                queries.mark_audio_failed(cursor, job['id'], NOT_IN_ARCHIVE, missing=True)
            log.info('Касания: запись %s сделана до переезда АТС, в архиве её нет — отказ без моста',
                     job['linkedid'])
        return 'missing', None
    return None, None
