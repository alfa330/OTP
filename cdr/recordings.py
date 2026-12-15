# -*- coding: utf-8 -*-
"""Запись звонка для человека: в каком она состоянии и что ему сказать.

15.12.2026, отдел продаж: «при нажатии на звонок для прослушивания запись не открывается на
сайте http://192.168.88.251/». До этого дня «Касания» отдавали ссылку станции как есть — адрес
внутренней сети, открывался он только из офиса. 11.12.2026 АТС переехала в облако, старую машину
выключили, и ссылки умерли все разом, вместе с сегодняшними. Новая станция пускает к записям
только адрес шлюза, поэтому переписать хост в ссылке мало: с половины рабочих мест она всё
равно не открылась бы.

Теперь запись приезжает в сам раздел. Человек нажимает — портал ставит срочный заказ мосту
(`cdr_audio_jobs`), мост скачивает файл и присылает, портал кладёт его в облако и отдаёт
подписанную ссылку плееру. Второй раз та же запись открывается сразу.

Здесь только правила — ни базы, ни Flask: состояние заказа словами экрана и объяснение отказа.
Тем же правилом пользуется «Журнал оценок» (bot_schedule2, `_cdr_pending_recording`).
"""

import re
from datetime import datetime
from urllib.parse import quote

from . import archive

# Состояния для экрана. «Ждём» — заказ в очереди или у моста; остальные — конец ожидания.
WAITING = 'waiting'
READY = 'ready'
FAILED = 'failed'      # станция или мост не отдали — повтор имеет смысл
MISSING = 'missing'    # файла нет нигде — повтор не поможет

# Записи до этого момента остались на офисном хранилище старой станции: ни новой станции, ни
# порталу их не достать, кроме дней, залитых в архив в облаке (cdr/archive.py). Тот же момент,
# что у queries.STATION_SWITCHES, — тест сверяет.
STATION_MOVED_AT = datetime(2026, 12, 11, 4, 19)

TEXT_NO_TALK = 'Разговора не было — слушать нечего.'
TEXT_OLD_STATION = ('Запись сделана до переезда АТС 11.12.2026 и осталась на старом хранилище — '
                    'здесь её нет.')
TEXT_MISSING = 'На АТС нет файла этой записи.'
TEXT_FAILED = 'Не получилось забрать запись с АТС.'

# Станция пишет момент начала записи в имя файла: `…-20261215-141132-1797256431.151727.wav`.
_STAMP_RE = re.compile(r'-(\d{8})-(\d{6})-')


def portal_link(portal_url, linkedid):
    """Ссылка на запись для файла и для старых вкладок: раздел «Касания» с плеером этого звонка.
    Адрес станции наружу больше не уходит — он открывался не у всех и умер вместе с переездом."""
    return '%s/?view=touches&rec=%s' % (str(portal_url).rstrip('/'), quote(str(linkedid), safe='.'))


def recorded_at(recording_url):
    """Когда сделана запись — по имени файла, а нет в нём времени — по папке дня. None, если
    ссылка не похожа на запись станции."""
    name = archive.object_name(recording_url)
    if not name:
        return None
    stamp = _STAMP_RE.search(name)
    try:
        if stamp:
            return datetime.strptime(''.join(stamp.groups()), '%Y%m%d%H%M%S')
        return datetime.strptime(name[:10], '%Y/%m/%d')
    except ValueError:
        return None


def state_of(job):
    """Строка заказа (status, error, audio_path) → состояние для экрана.

    Заказ, который после отказа ждёт повтора, в очереди числится «pending» — для человека это
    не «едет»: до повтора минуты, и честнее сказать об отказе и дать нажать ещё раз."""
    status = str((job or {}).get('status') or '')
    if status == 'done':
        return READY if job.get('audio_path') else FAILED
    if status == 'missing':
        return MISSING
    if status == 'error' or (status == 'pending' and job.get('error')):
        return FAILED
    return WAITING


def message_of(job, state=None):
    """Что сказать человеку, когда записи не будет. Пусто — ждём или готово."""
    state = state or state_of(job)
    if state == MISSING:
        made = recorded_at((job or {}).get('recording_url'))
        return TEXT_OLD_STATION if made is not None and made < STATION_MOVED_AT else TEXT_MISSING
    return TEXT_FAILED if state == FAILED else ''
