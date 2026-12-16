# -*- coding: utf-8 -*-
"""Сообщение водителю о подписании — шаблон WhatsApp через Syntony, кнопкой в телефоне «Удаленного КЦ».

Владелец, 15.12.2026: «надо добавить кнопку отправки шаблонного сообщения по подписанию, сообщение можно отправить
одному водителю всего раз в течении суток» — и документ «Syntony — партнёрский API для WhatsApp» v1.1.

Здесь — только разговор с Syntony и чистые правила; кому можно писать, предел «раз в сутки» и журнал —
service.DialListService (send_whatsapp, _claim_sign_message). У автообзвона Тез та же кнопка ходит в ChatApp, его путь
прежний.

МЕТОДЫ (ключ — ключ окна Syntony, syntony_window/client.py; свой — SYNTONY_MESSAGES_API_KEY):

    GET  /v1/connection   номера подключения и права ключа (прав не требует)
    GET  /v1/templates    одобренные шаблоны номера                       право templates:read
    POST /v1/messages     отправка шаблона                               право messages:send

ПОВТОР. У каждой отправки свой idempotencyKey — id строки журнала. Отказ с кодом (4xx, 503) значит «не ушло», и ключ
свободен. Обрыв, таймаут, 5xx без кода — «неизвестно»: повторяем ТЕМ ЖЕ ключом, второго сообщения водитель не
получит (Syntony вернёт isDuplicate: true). Поэтому «неизвестно» — отдельный признак ошибки (SyntonyError.unknown).

ДРУГОЙ НОМЕР. У водителя открыт чат на другом нашем номере — Syntony шлёт туда, а не с выбранного (документ, «Возможное
расхождение»). Есть там этот шаблон — сообщение уходит, номер — в ответе. Нет — отказ по шаблону, хотя с выбранного
номера он уходит: это про одного водителя, а не про настройки, и оператору так и говорим (OTHER_NUMBER).

В журнал сервера не пишутся ни ключ, ни тело, ни номер — только коды.
"""
import logging
import os
import re
import time
from datetime import timedelta
from urllib.parse import urlsplit, urlunsplit
from zoneinfo import ZoneInfo

import requests

from syntony_window import client as window_client

log = logging.getLogger(__name__)

ENV_KEY = "SYNTONY_MESSAGES_API_KEY"
SCOPE_SEND = "messages:send"
SCOPE_TEMPLATES = "templates:read"
KEY_PREFIX = "icore-sign-"
# Номера WhatsApp по QR шаблонов не умеют (template_provider_unsupported) — в выборе номера их нет.
TEMPLATELESS_TRANSPORTS = frozenset({"whatsmeow"})
# Отказ по шаблону; OTHER_NUMBER — наш код: с выбранного номера шаблон уходит, отказал чужой (см. «Другой номер»).
TEMPLATE_REFUSALS = frozenset({"template_not_found", "template_not_approved", "template_provider_unsupported"})
OTHER_NUMBER = "other_number"

CONNECT_TIMEOUT_SECONDS = 3
READ_TIMEOUT_SECONDS = 15
RETRY_PAUSE_SECONDS = 1
MAX_REPLY_BYTES = 2 * 1024 * 1024

TEMPLATE_ID_MAX = 300
LOCAL_TZ = ZoneInfo("Asia/Almaty")
# Имя водителя в шаблоне, когда своего нет или в нём «?» вместо казахской буквы (так Sapar отдаёт часть ФИО): пустой
# параметр WhatsApp не принимает, а «Айг?л» водителю показывать нельзя.
NAMELESS = "водитель"

NOT_CONFIGURED = "Syntony не подключена: на сервере нет ключа"
# Имя шаблона для оператора, когда он один: в Syntony имена технические («smz_avr_taxipro_v2»).
MESSAGE_TITLE = "Сообщение о подписании"
# Тексты оператору — в одну строку: строка статуса телефона — около 60 символов, дальше многоточие.
NOT_SET_UP = "Сообщения не настроены — скажите руководителю"
ALREADY_SIGNED = "Водитель уже подписал — сообщение не нужно"
NO_PHONE = "У водителя нет номера"
IN_PROGRESS = "Сообщение уже отправляется — подождите минуту"
NO_ANSWER = "Syntony не ответила — нажмите ещё раз через минуту"

# Отказ, с которым оператору всё ясно самому.
_OPERATOR_TEXT = {
    "contact_blocked": "Водитель отписался от сообщений WhatsApp",
    "invalid_number": "У этого номера нет WhatsApp",
    "quiet_hours": "Сейчас тихие часы — сообщения не уходят",
    "rate_limited": "Много сообщений сразу — попробуйте через минуту",
    # Не только «временно недоступен»: так Syntony отвечает и на номер, которого WhatsApp не знает (проба 16.12.2026).
    "provider_unavailable": "WhatsApp не принял сообщение — попробуйте позже",
    "unreachable": "Syntony не отвечает — попробуйте через пару минут",
    OTHER_NUMBER: "Не ушло: у водителя открыт чат на другом нашем номере",
}
# Отказ, который чинит руководитель или Syntony: что случилось — словами.
_MANAGER_TEXT = {
    "template_not_found": "шаблона нет в Syntony",
    "template_not_approved": "шаблон не одобрен WhatsApp",
    "template_provider_unsupported": "номер не шлёт шаблоны",
    "marketing_not_allowed": "шаблон рекламный",
    "channel_not_found": "номер отключён в Syntony",
    "no_whatsapp_channel": "в Syntony нет номера",
    "insufficient_scope": "у ключа Syntony нет прав",
    "invalid_key": "ключ Syntony не действует",
    "key_revoked": "ключ Syntony отозван",
    "key_expired": "срок ключа Syntony вышел",
    "connection_inactive": "Syntony отключила iCORE",
    "delivery_failed": "WhatsApp не доставил",
    OTHER_NUMBER: "у водителя открыт чат на другом номере, этого шаблона там нет",
}
_VARIABLE_RE = re.compile(r"\{\{\s*(\d{1,2})\s*\}\}")
_LANGUAGES = {"ru": "рус.", "kk": "каз.", "kz": "каз.", "en": "англ."}


class SyntonyError(Exception):
    """Syntony отказала или не ответила. code — её код ошибки (или unreachable); unknown — сообщение могло и уйти:
    повторять только тем же ключом; retry_after — через сколько секунд можно, если она сказала."""

    def __init__(self, code, unknown=False, retry_after=None):
        super().__init__(code)
        self.code = str(code or "")
        self.unknown = bool(unknown)
        self.retry_after = retry_after


def load_config(environ=None):
    """Ключ для сообщений: свой (SYNTONY_MESSAGES_API_KEY), а нет его — ключ окна. None — не настроено."""
    environ = os.environ if environ is None else environ
    own = str(environ.get(ENV_KEY) or "").strip()
    return window_client.load_config(dict(environ, **{window_client.ENV_KEY: own}) if own else environ)


def _retry_after(response, payload):
    details = payload.get("details") if isinstance(payload, dict) else None
    for value in ((details or {}).get("retryAfter") if isinstance(details, dict) else None,
                  payload.get("retryAfter") if isinstance(payload, dict) else None,
                  (getattr(response, "headers", None) or {}).get("Retry-After")):
        try:
            seconds = int(float(value))
        except (TypeError, ValueError):
            continue
        if 0 < seconds <= 7 * 24 * 3600:
            return seconds
    return None


class SyntonyMessages:
    """Партнёрский API Syntony: номера, шаблоны, отправка. Сбой и отказ — SyntonyError."""

    def __init__(self, config_loader=load_config, request=None, sleep=time.sleep):
        self._config_loader = config_loader
        self._request = request
        self._sleep = sleep

    def configured(self):
        return self._config_loader() is not None

    def _call(self, method, path, params=None, body=None):
        config = self._config_loader()
        if config is None:
            raise SyntonyError("invalid_key")
        parts = urlsplit(config.url)
        url = urlunsplit((parts.scheme, parts.netloc, "/v1/" + path, "", ""))
        # Запрос без тела ничего не меняет: «неизвестно, ушло ли» бывает только у отправки.
        sending = body is not None
        try:
            response = (self._request or requests.request)(
                method, url, params=params, json=body, headers={"Authorization": "Bearer " + config.key},
                timeout=(CONNECT_TIMEOUT_SECONDS, READ_TIMEOUT_SECONDS),
                # Ключ не должен уйти по редиректу на другой адрес.
                allow_redirects=False)
        except requests.ConnectTimeout:
            raise SyntonyError("unreachable") from None
        except requests.RequestException as exc:
            log.warning("Сообщение через Syntony: %s — нет ответа (%s)", path, type(exc).__name__)
            raise SyntonyError("unreachable", unknown=sending) from None
        status = int(getattr(response, "status_code", 0) or 0)
        try:
            reply = response.json() if len(getattr(response, "content", b"") or b"") <= MAX_REPLY_BYTES else None
        except ValueError:
            reply = None
        if status == 200 and isinstance(reply, dict):
            return reply
        error = reply.get("error") if isinstance(reply, dict) else None
        code = str((error.get("code") if isinstance(error, dict) else "") or "").strip()[:64]
        log.warning("Сообщение через Syntony: %s — HTTP %s %s", path, status, code or "-")
        # Отказ с кодом (4xx и 503) — до отправки, ключ повтора свободен; остальное могло и уйти.
        refused = 400 <= status < 500 or (status == 503 and bool(code)) or 300 <= status < 400
        raise SyntonyError(code or "unreachable", unknown=sending and not refused,
                           retry_after=_retry_after(response, error))

    def connection(self):
        """{scopes: {…}, channels: [{phone, transport, active}]} — чем и с каких номеров можно писать."""
        reply = self._call("GET", "connection")
        channels = []
        for raw in reply.get("channels") or []:
            phone = digits(raw.get("phoneNumber")) if isinstance(raw, dict) else ""
            if phone:
                channels.append({"phone": phone, "transport": str(raw.get("transport") or ""),
                                 "active": raw.get("status") == "active"})
        return {"scopes": {str(scope) for scope in reply.get("scopes") or []}, "channels": channels}

    def templates(self, phone):
        """Одобренные шаблоны номера — строками template_row."""
        reply = self._call("GET", "templates", params={"phoneNumber": phone})
        rows = [template_row(raw) for raw in reply.get("templates") or [] if isinstance(raw, dict) and raw.get("name")]
        return sorted(rows, key=lambda row: (not row["supported"], row["title"].lower(), row["language"]))

    def _leaves_from(self, phone, name, language):
        """Уходит ли шаблон с этого номера. Syntony не ответила — не знаем, остаётся её отказ как есть."""
        try:
            return any(row["supported"] and (row["name"], row["language"]) == (name, language)
                       for row in self.templates(phone))
        except SyntonyError:
            return False

    def send_template(self, to, sender, name, language, parameters, key):
        """Отправить шаблон. → {message_id, phone, duplicate, failed}; phone — номер, с которого ушло на деле (живой
        диалог на другом номере Syntony не разрывает). «Неизвестно» — ещё одна попытка тем же ключом."""
        body = {"to": to, "channel": {"phoneNumber": sender},
                "template": {"name": name, "language": language, "parameters": list(parameters)},
                "idempotencyKey": key}
        for last in (False, True):
            try:
                reply = self._call("POST", "messages", body=body)
                message_id = str(reply.get("messageId") or "").strip()[:128]
                if not message_id:
                    raise SyntonyError("unreachable", unknown=True)
                return {"message_id": message_id, "phone": digits(reply.get("phoneNumber")) or sender,
                        "duplicate": bool(reply.get("isDuplicate")), "failed": reply.get("status") == "failed"}
            except SyntonyError as exc:
                if exc.code in TEMPLATE_REFUSALS and self._leaves_from(sender, name, language):
                    raise SyntonyError(OTHER_NUMBER) from None
                if last or not exc.unknown:
                    raise
                self._sleep(RETRY_PAUSE_SECONDS)


# ------------------------------------------------------------ правила

def digits(value):
    return "".join(ch for ch in str(value or "") if ch.isdigit())[:15]


def sender_phone(value):
    """Номер отправки из запроса руководителя: 11 цифр казахстанского номера; пусто — None (выключено).
    ValueError — не номер."""
    if value in (None, "", 0, False):
        return None
    phone = digits(value)
    if len(phone) != 11 or not phone.startswith("7"):
        raise ValueError("Выберите номер отправки из списка")
    return phone


def template_row(raw):
    """Шаблон Syntony → строка настроек (ключи — как у шаблонов ChatApp, их рисует та же панель)."""
    name, language = str(raw.get("name") or "").strip(), str(raw.get("language") or "").strip()
    text = str(raw.get("bodyText") or "")
    count = raw.get("parameterCount")
    reason = str(raw.get("unsendableReason") or "")
    sendable = bool(raw.get("sendable", True))
    return {"id": f"{name}/{language}"[:TEMPLATE_ID_MAX], "name": name, "language": language, "title": name, "text": text,
            "status": str(raw.get("status") or "").upper(), "type": "TEXT",
            "params_count": count if isinstance(count, int) and not isinstance(count, bool) else variables_count(text),
            "supported": sendable,
            "block_reason": "" if sendable else ("рекламный — Syntony не разрешила" if reason == "marketing_not_allowed"
                                                 else "Syntony не отправляет")}


def variables_count(text):
    return len({match.group(1) for match in _VARIABLE_RE.finditer(str(text or ""))})


def phone_title(template, several):
    """Имя шаблона для оператора: один — MESSAGE_TITLE; несколько — выбор по имени и языку («podpisanie dokumentov ·
    каз.»): один и тот же текст бывает по-русски и по-казахски."""
    if not several:
        return MESSAGE_TITLE
    title = " ".join(str(template.get("title") or template.get("id") or "").replace("_", " ").split())
    language = str(template.get("language") or "").lower()
    return f"{title} · {_LANGUAGES.get(language.split('_')[0], language)}" if language else title


def parameters(values, full_name, first_name, operator):
    """Параметры шаблона: подстановки {name}, {first_name}, {operator} и без переводов строк — их WhatsApp не примет.
    Имени нет или в нём «?» — NAMELESS."""
    def person(value):
        text = str(value or "").strip()
        return text if text and "?" not in text else NAMELESS
    known = {"{name}": person(full_name), "{first_name}": person(first_name), "{operator}": str(operator or "").strip()}
    out = []
    for value in values or []:
        text = str(value or "")
        for key, replacement in known.items():
            text = text.replace(key, replacement)
        out.append(" ".join(text.split()))
    return out


def day_label(moment, now):
    """«сегодня в 14:05» / «вчера в 18:40» / «завтра в 09:12» / «24.12 в 10:00» по Алматы."""
    local, today = moment.astimezone(LOCAL_TZ), now.astimezone(LOCAL_TZ).date()
    day = {-1: "вчера", 0: "сегодня", 1: "завтра"}.get((local.date() - today).days) or f"{local:%d.%m}"
    return f"{day} в {local:%H:%M}"


def sent_label(sent_at, hours, now):
    """«Отправлено сегодня в 14:05, снова можно завтра в 14:05» — и подсказка погашенной кнопки, и отказ."""
    return f"Отправлено {day_label(sent_at, now)}, снова можно {day_label(sent_at + timedelta(hours=hours), now)}"


def error_text(exc, now=None):
    """Отказ Syntony словами оператора."""
    if exc.code in _OPERATOR_TEXT:
        text = _OPERATOR_TEXT[exc.code]
        if exc.code == "quiet_hours" and exc.retry_after and now is not None:
            text += f", можно {day_label(now + timedelta(seconds=exc.retry_after), now)}"
        return text
    return f"Не ушло: {manager_text(exc)}. Скажите руководителю"


def manager_text(exc):
    """Отказ Syntony словами руководителя (настройки и журнал)."""
    if exc.code in _MANAGER_TEXT:
        return _MANAGER_TEXT[exc.code]
    if exc.code in _OPERATOR_TEXT:
        return _OPERATOR_TEXT[exc.code]
    return f"Syntony отказала ({exc.code})"
