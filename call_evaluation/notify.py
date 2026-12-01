"""Фоновая отправка уведомлений журнала оценок в Telegram.

«Запрос на переоценку» и решение по нему («Одобрить» / «Отклонить») слали сообщения
руководителю, супервайзеру и оператору прямо в запросе — по 20 секунд ожидания на
каждого получателя. 30.11.2026 Telegram с прода отвечал с перебоями (таймауты чтения,
«Network is unreachable»), и «Оспорить» висело до двух с лишним минут: 28 ответов 503
(сервер обрывал запрос), 94 обрыва у браузера, повторные нажатия получали 409 «уже
подана». Висящие запросы держали потоки сервера, и у всех остальных журнал грузился
по 15–150 секунд.

Теперь заявка и решение записываются и сразу возвращают ответ, а сообщения уходят
отсюда, своим маленьким пулом: зависший Telegram задерживает только их и не занимает
ни потоки веб-сервера, ни общий пул бота. Сообщение, которое так и не ушло, — строка
ERROR в журнале прода; сама заявка видна в разделе «Запросы на переоценку».
"""
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, wait

_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix='call-eval-notify')
_PENDING = set()
_PENDING_LOCK = threading.Lock()


def _run(fn, args, kwargs):
    try:
        fn(*args, **kwargs)
    except Exception:  # noqa: BLE001 — уведомление не должно ронять ничего вокруг
        logging.exception("Журнал оценок: фоновое уведомление %s не отправлено",
                          getattr(fn, '__name__', repr(fn)))


def submit(fn, *args, **kwargs):
    """Поставить отправку в очередь и вернуться сразу. Ошибки — только в журнал."""
    try:
        future = _POOL.submit(_run, fn, args, kwargs)
    except RuntimeError:
        # Пул закрыт: процесс останавливается. Шлём в своём потоке-демоне, чтобы не
        # задерживать остановку и не терять сообщение без нужды.
        threading.Thread(target=_run, args=(fn, args, kwargs), daemon=True,
                         name='call-eval-notify-late').start()
        return None
    with _PENDING_LOCK:
        _PENDING.add(future)
    future.add_done_callback(_forget)
    return future


def _forget(future):
    with _PENDING_LOCK:
        _PENDING.discard(future)


def drain(timeout=10.0):
    """Дождаться уже поставленных отправок (для тестов и проверки на стенде)."""
    with _PENDING_LOCK:
        pending = list(_PENDING)
    if pending:
        wait(pending, timeout=timeout)
