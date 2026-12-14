# -*- coding: utf-8 -*-
"""Проверка поездок водителей базы автообзвона Тез КЦ (TEZ APP): вышел ли водитель на линию.

Решение владельца 15.10.2026: «цель» лида отдела профиля tez — водитель ВЫШЕЛ НА ЛИНИЮ, то
есть у TEZ APP есть его завершённый заказ (month_first_order_at — первый заказ в месяце выхода).
Хранится в тех же колонках, что «подписал» у удалённого КЦ: signed_at = month_first_order_at,
sign_status = 'online'. Поэтому без правок работают выход из пула (_POOL_SQL), снятие строк со
списков (SignChecker.close_signed_rows), успешка оператору (SignChecker.resolve_successes:
последний разговор ≥10 с ДО signed_at), этап журнала и конверсия. Sapar лидов Тез не видит: у них
нет ИИН.

База Тез к месяцу не привязана (владелец, 12.12.2026: «вообще нужно убрать закрепление базы за какой
либо месяц»; до того поездки спрашивались только за месяц базы, и выход водителя ноябрьской базы в
декабре не видели ни карточка, ни журнал, ни «Аналитика»). Водителя спрашиваем за ТЕКУЩИЙ месяц, пока
он не выйдет на линию, сколько бы месяцев он ни был в базе. Поздний заказ последних дней прошлого
месяца (TEZ APP отдаёт его не сразу) ищем отдельным запросом за прошлый месяц — только у тех, кто был
в базе ещё в прошлом месяце и у кого ответ за текущий показывает заказ в прошлом (late_month_phones).

Устроено по образцу sign_check.py:

  1. Кому пора. Лиды отделов профиля tez, ещё не вышедшие на линию и не исключённые (вся база
     отдела), которых не проверяли дольше RECHECK_MINUTES; сначала никогда не проверенные — свежая
     база проверяется первой. Номера реестра тестовых не спрашиваем.
  2. Пачками по BATCH_SIZE номеров (предел TEZ APP — 100 за запрос). Итог пишется сразу после
     пачки: оборвавшийся прогон уже проверенное не теряет. Сбой пачки — trip_error, время проверки
     не двигается (водитель снова «пора»); MAX_ERRORS_IN_ROW сбоев подряд — TEZ APP лежит, прогон
     прекращается.
  3. Вышедшим — успешка и снятие открытых строк со списков операторов (методы SignChecker —
     правило одно на оба профиля).

Где крутится. Свой поток на ОДНО место: прогон — десятки запросов подряд по 60 с таймаута
каждый, в общем пуле бота он держал бы место. Запросы склеиваются: пока идёт прогон,
следующий лишь просит пройти ещё раз после него. Запускают прогон планировщик раз в 30 минут
и загрузка базы.

Проверка «сейчас» (check_now) — её ждёт человек: перед выдачей пачки (кандидаты пула) и перед
звонком (один водитель). Срок жёсткий, запрос — в своём потоке: не успели — выдача и звонок
идут как раньше, опоздавший ответ не нужен (его догонит прогон). TEZ APP не настроен или лежит
— fail-open: выдаём и звоним, сбой — только в журнал; после сбоя NOW_BACKOFF_SEC не пробуем.

Клиент TEZ APP здесь не импортируется (пакет tez — не зависимость раздела): fetch(phones,
month, timeout=None) → {phone_norm: {'month': datetime|None, 'last_before': datetime|None,
'registered': datetime|None, 'account_known': bool}} передаёт фабрика из bot_schedule2. Номер
водителя отсюда уходит только в этот запрос. registered (создание аккаунта) пишется тем же прогоном
для карточки водителя (владелец 06.11.2026) — только когда TEZ APP прислал это поле (account_known):
пропажа поля из ответа не превращает водителя в «не зарегистрирован».
"""
import logging
import queue
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from psycopg2.extras import execute_values

from common import driver_phones
from test_numbers import keys as test_keys
from . import signing
from .sign_check import SignChecker

log = logging.getLogger(__name__)

PROFILE_TEZ = "tez"
# sign_status лида, вышедшего на линию: не статус Sapar, а пометка, откуда signed_at.
ONLINE_STATUS = "online"
# Не вышедшего водителя переспрашиваем не чаще раза в час: поездка — событие дня, а не минуты.
RECHECK_MINUTES = 60
RUN_BUDGET_SEC = 25 * 60
RUN_MAX_LEADS = 20000
# Предел эндпоинта TEZ APP — 100 водителей за запрос.
BATCH_SIZE = 100
BATCH_PAUSE_SEC = 0.3
MAX_ERRORS_IN_ROW = 5
WRITE_CHUNK = 200
# Проверка «сейчас»: после сбоя TEZ APP столько секунд её не пробуем; одновременно — не больше
# стольких (без ожидания места: занято — выдаём и звоним без неё).
NOW_BACKOFF_SEC = 30
NOW_CONCURRENT = 4
# Подвисших «вышел, а решение по успешке не принято» (звонок шёл) добираем за прогон не больше.
PENDING_SUCCESS_LIMIT = 5000

PERIOD_TZ = signing.PERIOD_TZ


def _utcnow():
    return datetime.now(timezone.utc)


def month_key(period):
    """Месяц (date любого его дня) → 'YYYY-MM' для запроса в TEZ APP."""
    return f"{period.year:04d}-{period.month:02d}"


def late_month_phones(chunk, answer, month_start):
    """Номера пачки, о которых надо спросить TEZ APP ещё и за прошлый месяц: заказ в прошлом месяце мог прийти
    поздно, а водитель тогда уже был в базе. chunk — [(lead_id, номер, created_at)]; answer — ответ за текущий месяц
    (month_start — его первый день, date). Берём тех, кто загружен до начала текущего месяца, без заказа в текущем и
    с последним заказом до него — в прошлом месяце. Заказ прошлого месяца у загруженного в этом месяце — до загрузки:
    это не выход на линию после разговора, его не ищем."""
    start = datetime.combine(month_start, datetime.min.time(), tzinfo=PERIOD_TZ)
    previous = datetime.combine(signing.shift_month(month_start, -1), datetime.min.time(), tzinfo=PERIOD_TZ)
    phones = []
    for _lead_id, phone, created_at in chunk:
        if created_at is None:
            continue
        created = created_at if created_at.tzinfo is not None else created_at.replace(tzinfo=timezone.utc)
        if created >= start:
            continue
        info = answer.get(phone) if isinstance(answer, dict) else None
        info = info if isinstance(info, dict) else {}
        if _moment(info.get("month")) is not None:
            continue
        last_before = _moment(info.get("last_before"))
        if last_before is not None and last_before >= previous:
            phones.append(phone)
    return phones


def _moment(value):
    """Дата из ответа TEZ APP → datetime с поясом или None. Клиент отдаёт datetime; строка —
    ISO (подменённый fetch), без пояса — время Алматы, как у TEZ APP."""
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=PERIOD_TZ)
    text = str(value or "").strip()
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=PERIOD_TZ)


def is_due(checked_at, trip_error, now, fresh_minutes):
    """Спросить ли TEZ APP о водителе сейчас: не проверяли, проверка старше fresh_minutes или
    кончилась ошибкой."""
    if checked_at is None or str(trip_error or "").strip():
        return True
    if checked_at.tzinfo is None:
        checked_at = checked_at.replace(tzinfo=timezone.utc)
    return checked_at < now - timedelta(minutes=fresh_minutes)


class TripChecker:
    """Проверка поездок для всего раздела (лиды отделов профиля tez). fetch и configured —
    из bot_schedule2 (в тестах — подделки); successes — у кого брать resolve_successes и
    close_signed_rows (по умолчанию SignChecker этой же базы: правило успешки одно)."""

    def __init__(self, db, fetch=None, configured=None, sleep=time.sleep, successes=None):
        self.db = db
        self._fetch = fetch
        self._configured = configured
        self._sleep = sleep
        self._successes = successes
        self._executor = None
        self._lock = threading.Lock()
        self._running = False
        self._again = False
        self.last_run = None
        self._now_backoff_until = 0.0
        self._now_slots = threading.BoundedSemaphore(NOW_CONCURRENT)

    # Дополнительные номера водителей (задача #469, п. 5): основной → [доп.] у отделов Тез; номер, который в базе отдела
    # сам стоит отдельным водителем, не берём — его поездки остаются его строке, дублей нет. База Тез к месяцу не
    # привязана (12.12.2026) — смотрим всю базу отдела.
    _EXTRA_PHONES_SQL = """
        SELECT e.phone_norm, e.extra_phone
        FROM dial_list_driver_phones e
        JOIN dial_list_department_settings s ON s.department_id = e.department_id AND s.profile = %(profile)s
        WHERE e.phone_norm = ANY(%(phones)s)
          AND NOT EXISTS (SELECT 1 FROM dial_list_leads x
                          WHERE x.department_id = e.department_id AND x.phone_norm = e.extra_phone)
        ORDER BY e.phone_norm, e.id
    """

    def _extra_phones(self, phones):
        """{основной номер: [дополнительные]} для этих номеров базы. Сбой — без них."""
        if not phones:
            return {}
        try:
            with self.db._get_cursor() as cur:
                cur.execute(self._EXTRA_PHONES_SQL, {"profile": PROFILE_TEZ, "phones": list(phones)})
                rows = cur.fetchall()
        except Exception:
            log.exception("dial_list: дополнительные номера водителей не прочитаны — сверка по основным")
            return {}
        extras = {}
        for main, extra in rows:
            extras.setdefault(str(main), []).append(str(extra))
        return extras

    def _fetch_merged(self, phones, month, timeout=None):
        """Поездки водителей по всем их номерам (common/driver_phones.py): основной и дополнительные — одним ответом
        на основной номер. Пачки — не больше BATCH_SIZE номеров (предел TEZ APP)."""
        extras = self._extra_phones(phones)
        asked = driver_phones.phones_with_extras(phones, extras)
        answers = {}
        for start in range(0, len(asked), BATCH_SIZE):
            part = asked[start:start + BATCH_SIZE]
            answer = (self._fetch(part, month, timeout=timeout) if timeout is not None
                      else self._fetch(part, month))
            answers.update(answer or {})
        return driver_phones.merge_answers(answers, extras) if extras else answers

    def _ask(self, chunk, today, timeout=None):
        """Поездки пачки водителей (chunk — [(lead_id, номер, created_at)]) на сегодня (date по Алматы): ответ за текущий
        месяц, а у кого заказ мог прийти поздно в прошлом (late_month_phones) — ответ за прошлый, если в нём есть заказ
        месяца: водитель вышел на линию тогда. Вид ответа — как у fetch, по основному номеру."""
        current = signing.month_start(today)
        answer = dict(self._fetch_merged([phone for _, phone, _ in chunk], month_key(current), timeout=timeout) or {})
        late = late_month_phones(chunk, answer, current)
        if late:
            earlier = self._fetch_merged(late, month_key(signing.shift_month(current, -1)), timeout=timeout) or {}
            for phone in late:
                info = earlier.get(phone) if isinstance(earlier, dict) else None
                if isinstance(info, dict) and _moment(info.get("month")) is not None:
                    merged = dict(answer.get(phone) or {})
                    merged.update({"month": info.get("month"), "last_before": info.get("last_before")})
                    answer[phone] = merged
        return answer

    def recheck_leads_soon(self, lead_ids):
        """Новый номер водителя (#469, п. 5): его заказ мог уже быть — отметку проверки сбрасываем, прогон спросит TEZ APP
        первым делом (их сортировка — «не проверяли» сначала) и сразу ставится в очередь."""
        ids = [str(x) for x in (lead_ids or []) if x]
        if not ids:
            return False
        with self.db._get_cursor() as cur:
            cur.execute("UPDATE dial_list_leads SET trip_checked_at = NULL WHERE id = ANY(%s::uuid[]) AND signed_at IS NULL",
                        (ids,))
        return self.request("новый номер водителя") if self.configured() else False

    def configured(self):
        """Есть ли доступ к TEZ APP (фабрика передана и говорит, что токен задан)."""
        if self._fetch is None:
            return False
        if self._configured is None:
            return True
        try:
            return bool(self._configured())
        except Exception:
            log.exception("dial_list: не удалось узнать, настроен ли TEZ APP")
            return False

    @property
    def running(self):
        return self._running

    def _outcomes(self):
        if self._successes is None:
            self._successes = SignChecker(self.db)
        return self._successes

    # ------------------------------------------------------------ очередь
    def request(self, reason=""):
        """Поставить прогон в свой поток, не дожидаясь его. Идёт прогон — после него пройти
        ещё раз (база, загруженная посреди прогона, не ждёт полчаса)."""
        with self._lock:
            if self._running:
                self._again = True
                return False
            self._running = True
            if self._executor is None:
                self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dial-trips")
        self._executor.submit(self._loop, reason)
        return True

    def _loop(self, reason):
        while True:
            try:
                self.run(reason=reason)
            except Exception:
                log.exception("dial_list: проверка поездок упала (%s)", reason)
            with self._lock:
                if not self._again:
                    self._running = False
                    return
                self._again = False
            reason = "повтор после прогона"

    # ------------------------------------------------------------ прогон
    # Кому пора: лиды отделов tez, не вышедшие и не исключённые, — вся база отдела (к месяцу не привязана,
    # 12.12.2026), проверка старше RECHECK_MINUTES или её не было.
    _DUE_SQL = """
        SELECT l.id, l.phone_norm, COALESCE(l.returned_at, l.created_at)
        FROM dial_list_leads l
        JOIN dial_list_department_settings s ON s.department_id = l.department_id
        WHERE s.profile = %(profile)s
          AND l.signed_at IS NULL AND l.status <> 'excluded'
          AND (l.trip_checked_at IS NULL OR l.trip_checked_at < %(due_before)s)
          AND """ + test_keys.DIAL_LIST_LEAD_NOT_TEST_SQL + """
        ORDER BY l.trip_checked_at ASC NULLS FIRST, l.created_at ASC
        LIMIT %(limit)s
    """
    # Вышедшие, по кому решение об успешке отложено (шёл звонок, начатый до выхода на линию):
    # прогон Sapar их тоже доберёт, но без Sapar они висели бы.
    _PENDING_SUCCESS_SQL = """
        SELECT l.id FROM dial_list_leads l
        JOIN dial_list_department_settings s ON s.department_id = l.department_id
        WHERE s.profile = %s AND l.signed_at IS NOT NULL AND l.success_resolved_at IS NULL
        LIMIT %s
    """
    # «Вышел на линию» по заказу ДО месяца, в котором водителя загрузили, — след месячной привязки базы (до 12.12.2026):
    # файлы декабря ложились в ноябрьскую базу, о них спрашивали ноябрь, и водитель, ездивший в ноябре, выпадал из
    # обзвона как «уже работал при загрузке» (11.12.2026 таких 139 из 3 512). Новой проверкой так не бывает: о
    # загруженном спрашиваем месяц загрузки и позже. Такому водителю возвращаем «не проверен» — прогон спросит текущий
    # месяц; успешки у таких нет (звонков до заказа не было), а со строкой успешки не трогаем.
    _STALE_ONLINE_SQL = """
        UPDATE dial_list_leads l
        SET signed_at = NULL, signed_detected_at = NULL, sign_status = '', month_first_order_at = NULL,
            trip_checked_at = NULL, success_resolved_at = NULL, success_operator_id = NULL,
            updated_at = CURRENT_TIMESTAMP
        FROM dial_list_department_settings s
        WHERE s.department_id = l.department_id AND s.profile = %(profile)s
          AND l.sign_status = %(online)s AND l.signed_at IS NOT NULL AND l.success_attempt_id IS NULL
          AND l.signed_at < (date_trunc('month', COALESCE(l.returned_at, l.created_at) AT TIME ZONE 'Asia/Almaty')
                             AT TIME ZONE 'Asia/Almaty')
        RETURNING l.id
    """

    def reopen_stale_online(self):
        """Вернуть в обзвон водителей, «вышедших» по заказу до месяца загрузки (_STALE_ONLINE_SQL). Сколько вернули."""
        with self.db._get_cursor() as cur:
            cur.execute(self._STALE_ONLINE_SQL, {"profile": PROFILE_TEZ, "online": ONLINE_STATUS})
            reopened = len(cur.fetchall())
        if reopened:
            log.info("dial_list: проверка поездок — вернули в обзвон %d водителей, «вышедших» по заказу до месяца "
                     "загрузки (база к месяцу не привязана)", reopened)
        return reopened

    def run(self, reason="", now=None, budget_sec=RUN_BUDGET_SEC):
        """Проверить всех, кому пора. Возвращает сводку прогона (она же — last_run)."""
        summary = {"reason": reason, "checked": 0, "online": 0, "errors": 0, "stopped": "",
                   "successes": 0, "closed_rows": 0, "at": None}
        if not self.configured():
            log.warning("dial_list: проверка поездок пропущена — TEZ APP не настроен (TEZ_DRIVERS_API_TOKEN)")
            summary["stopped"] = "not_configured"
            self.last_run = summary
            return summary
        now = now or _utcnow()
        summary["at"] = now.isoformat()
        today = now.astimezone(PERIOD_TZ).date()
        summary["reopened"] = self.reopen_stale_online()
        params = {"profile": PROFILE_TEZ, "limit": RUN_MAX_LEADS,
                  "due_before": now - timedelta(minutes=RECHECK_MINUTES)}
        with self.db._get_cursor() as cur:
            cur.execute(self._DUE_SQL, params)
            due = cur.fetchall()
        # [(id, номер, загружен)]: окно TEZ APP месячное — спрашиваем за текущий месяц (_ask). «Загружен» — начало круга:
        # возврат в обзвон повторной загрузкой (returned_at, 14.12.2026) или первая загрузка.
        leads = [(str(lead_id), str(phone or ""), created_at) for lead_id, phone, created_at in due]
        started = time.monotonic()
        newly_online, errors_in_row, first = [], 0, True
        for start in range(0, len(leads), BATCH_SIZE):
            if time.monotonic() - started > budget_sec:
                summary["stopped"] = "budget"
                break
            if not first and BATCH_PAUSE_SEC:
                self._sleep(BATCH_PAUSE_SEC)
            first = False
            chunk = leads[start:start + BATCH_SIZE]
            try:
                answer = self._ask(chunk, today)
            except Exception as exc:
                summary["errors"] += len(chunk)
                errors_in_row += 1
                log.warning("dial_list: TEZ APP не ответил по пачке %d номеров за %s: %s", len(chunk),
                            month_key(today), str(exc)[:300])
                self._write_error([lead_id for lead_id, _, _ in chunk], str(exc))
                if errors_in_row >= MAX_ERRORS_IN_ROW:
                    summary["stopped"] = "tez_app_unavailable"
                    break
                continue
            errors_in_row = 0
            newly_online.extend(self._write(chunk, answer or {}, now))
            summary["checked"] += len(chunk)
        summary["online"] = len(newly_online)
        outcomes = self._outcomes()
        if newly_online:
            summary["closed_rows"] = outcomes.close_signed_rows(newly_online)
        with self.db._get_cursor() as cur:
            cur.execute(self._PENDING_SUCCESS_SQL, (PROFILE_TEZ, PENDING_SUCCESS_LIMIT))
            pending = [str(r[0]) for r in cur.fetchall()]
        if pending:
            summary["successes"] = outcomes.resolve_successes(now, lead_ids=pending)
        summary["elapsed_sec"] = round(time.monotonic() - started, 1)
        if due or summary["stopped"]:
            log.info("dial_list: проверка поездок (%s): к проверке %d, проверено %d, вышли на линию %d, успешек %d, "
                     "снято со списков %d, ошибок %d%s", reason, len(due), summary["checked"], summary["online"],
                     summary["successes"], summary["closed_rows"], summary["errors"],
                     f", остановлена: {summary['stopped']}" if summary["stopped"] else "")
        self.last_run = summary
        return summary

    # ------------------------------------------------------------ проверка «сейчас»
    _NOW_LEADS_SQL = """
        SELECT l.id, l.phone_norm, COALESCE(l.returned_at, l.created_at), l.trip_checked_at, l.trip_error
        FROM dial_list_leads l
        WHERE l.id = ANY(%s::uuid[]) AND l.signed_at IS NULL
          AND """ + test_keys.DIAL_LIST_LEAD_NOT_TEST_SQL + """
    """

    def check_now(self, lead_ids, *, fresh_minutes, timeout, budget_sec, now=None):
        """Проверить этих водителей сразу — их ждёт оператор. Спрашиваем только тех, чья проверка
        старше fresh_minutes или с ошибкой; запрос — в своём потоке, ждём не дольше budget_sec
        (timeout — на HTTP-запрос клиента). Итог пишется как у прогона; вышедшим — успешка.
        Строки со списков здесь не снимаются: это решает вызывающий (пул, звонок).

        Возвращает сводку: checked, online — id вышедших, errors, stopped — '' | not_configured |
        backoff | busy | budget | tez_app_unavailable, elapsed_sec."""
        summary = {"checked": 0, "online": [], "errors": 0, "stopped": "", "elapsed_sec": 0.0}
        ids = [str(x) for x in (lead_ids or []) if x]
        if not ids:
            return summary
        if not self.configured():
            summary["stopped"] = "not_configured"
            return summary
        if time.monotonic() < self._now_backoff_until:
            summary["stopped"] = "backoff"
            return summary
        now = now or _utcnow()
        today = now.astimezone(PERIOD_TZ).date()
        with self.db._get_cursor() as cur:
            cur.execute(self._NOW_LEADS_SQL, (ids,))
            rows = cur.fetchall()
        leads = [(str(lead_id), str(phone), created_at)
                 for lead_id, phone, created_at, checked_at, trip_error in rows
                 if phone and is_due(checked_at, trip_error, now, fresh_minutes)]
        if not leads:
            return summary
        if not self._now_slots.acquire(blocking=False):
            summary["stopped"] = "busy"
            return summary
        started = time.monotonic()
        work = [leads[i:i + BATCH_SIZE] for i in range(0, len(leads), BATCH_SIZE)]
        answers = queue.Queue()

        def lane():
            try:
                for chunk in work:
                    try:
                        result = self._ask(chunk, today, timeout=timeout)
                    except Exception as exc:
                        answers.put((chunk, exc))
                        return
                    answers.put((chunk, result))
            finally:
                self._now_slots.release()

        executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="dial-trips-now")
        try:
            executor.submit(lane)
        except Exception:
            self._now_slots.release()
            raise
        finally:
            # Поток не ждём: запрос, переживший срок, доработает сам — его ответ уже не нужен.
            executor.shutdown(wait=False)
        for _ in work:
            left = max(0.0, budget_sec - (time.monotonic() - started))
            try:
                chunk, result = answers.get(timeout=left)
            except queue.Empty:
                summary["stopped"] = "budget"
                break
            if isinstance(result, Exception):
                summary["errors"] += len(chunk)
                summary["stopped"] = "tez_app_unavailable"
                self._write_error([lead_id for lead_id, _, _ in chunk], str(result))
                break
            summary["checked"] += len(chunk)
            summary["online"].extend(self._write(chunk, result or {}, now))
        if summary["stopped"] in ("budget", "tez_app_unavailable"):
            self._now_backoff_until = time.monotonic() + NOW_BACKOFF_SEC
        if summary["online"]:
            summary["successes"] = self._outcomes().resolve_successes(now, lead_ids=summary["online"])
        summary["elapsed_sec"] = round(time.monotonic() - started, 1)
        return summary

    # ------------------------------------------------------------ запись
    def _write(self, chunk, answer, now):
        """Ответ TEZ APP по пачке (chunk — [(lead_id, номер, created_at)]) → строки лидов: даты заказов, время
        проверки, ошибка пуста. Заказ в месяце ответа (_ask: текущий или поздний прошлого) — вышел на линию:
        signed_at = month_first_order_at (только у ещё не вышедших); нет заказа — month_first_order_at пуст, а
        last_order_before_at — последний заказ до текущего месяца (карточка: «Отток», «Заказов не было»). Номера,
        которого нет в ответе, у TEZ APP нет — проверен, заказов нет. Аккаунт (account_*) — только по строке ответа с
        полем registered_at: его нет — прежнее значение остаётся. Возвращает id тех, кто вышел на линию этой записью."""
        values = []
        for lead_id, phone, _created_at in chunk:
            info = answer.get(phone) if isinstance(answer, dict) else None
            info = info if isinstance(info, dict) else {}
            values.append((lead_id, _moment(info.get("month")), _moment(info.get("last_before")),
                           _moment(info.get("registered")), info.get("account_known") is True, now))
        if not values:
            return []
        # sign_status — текстом в запросе: у execute_values единственный %s — список VALUES.
        with self.db._get_cursor() as cur:
            rows = execute_values(cur, """
                UPDATE dial_list_leads l
                SET month_first_order_at = v.month_first,
                    last_order_before_at = v.last_before,
                    account_registered_at = CASE WHEN v.account_known THEN v.registered
                                                 ELSE l.account_registered_at END,
                    account_checked_at = CASE WHEN v.account_known THEN v.now ELSE l.account_checked_at END,
                    trip_checked_at = v.now,
                    trip_error = '',
                    signed_at = v.month_first,
                    signed_detected_at = CASE WHEN v.month_first IS NOT NULL THEN v.now END,
                    sign_status = CASE WHEN v.month_first IS NOT NULL THEN '""" + ONLINE_STATUS + """'
                                       ELSE l.sign_status END,
                    updated_at = CASE WHEN v.month_first IS NOT NULL THEN CURRENT_TIMESTAMP ELSE l.updated_at END
                FROM (VALUES %s) AS v(id, month_first, last_before, registered, account_known, now)
                WHERE l.id = v.id AND l.signed_at IS NULL
                RETURNING l.id, l.signed_at IS NOT NULL
            """, values, template="(%s::uuid, %s::timestamptz, %s::timestamptz, %s::timestamptz, %s::boolean,"
                                  " %s::timestamptz)",
                page_size=WRITE_CHUNK, fetch=True)
        return [str(r[0]) for r in (rows or []) if r[1]]

    def _write_error(self, lead_ids, error):
        """Сбой TEZ APP по пачке: ошибку — в лиды, время проверки не двигаем (снова «пора»)."""
        if not lead_ids:
            return
        with self.db._get_cursor() as cur:
            cur.execute("""
                UPDATE dial_list_leads SET trip_error = %s
                WHERE id = ANY(%s::uuid[]) AND signed_at IS NULL
            """, (str(error or "TEZ APP не ответил")[:300], [str(x) for x in lead_ids]))

    def state(self):
        """Для сводки базы руководителя: настроен ли, идёт ли прогон, последний прогон."""
        last = self.last_run or {}
        return {"configured": self.configured(), "running": bool(self._running),
                "last_run": ({key: last.get(key) for key in ("at", "reason", "checked", "online", "errors", "stopped")}
                             if last else None)}
