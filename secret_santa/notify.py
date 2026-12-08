"""«Тайный Санта»: сообщение в Telegram в день жеребьёвки.

Владелец 02.12.2026: «Когда приходит стадия выбора подопечного должно
отправиться уведомление об этом». В портале это строка колокола (она
появляется сама в полночь дня жеребьёвки — service.bell_item), а тем, у кого
портал закрыт, пишет бот: раз в 10 минут фоновое задание (bot_schedule2,
secret_santa_draw_announce_job) ищет отделы, у которых жеребьёвка открылась
(день, а с 08.12.2026 и заданное время, настали), и пишет вступившим в игру.

Не раньше ANNOUNCE_HOUR по Алматы: в полночь будить людей незачем. Отдел
помечается «сообщено» тем же запросом, что его выбирает, и до отправки:
упади отправка на середине — повторной рассылки по тем, кому уже ушло, не
будет (лишнее сообщение хуже пропущенного: о жеребьёвке напомнит колокол).
"""

import html
import logging

from . import queries, rules, schema

log = logging.getLogger(__name__)

ANNOUNCE_HOUR = 10


def announcement_text(department_name, gift_day, gift_limit=None, gift_time=None):
    lines = [
        '<b>Тайный Санта</b>',
        'В отделе «%s» открыта жеребьёвка: зайдите в раздел «Тайный Санта» на портале '
        'и вытяните имя подопечного.' % html.escape(department_name or ''),
    ]
    if gift_day:
        lines.append('День подарков — %s.' % rules.format_moment(gift_day, gift_time))
    if gift_limit:
        lines.append('Сумма подарка — до %s.' % rules.format_money(gift_limit))
    return '\n'.join(lines)


def announce_draws(db, send, *, now=None):
    """Разослать «жеребьёвка открыта» отделам, у которых она настала. Возвращает
    (отделов, отправлено сообщений). send(chat_id, text) — отправка ботом."""
    now = now or queries.now_almaty()
    if now.hour < ANNOUNCE_HOUR:
        return 0, 0
    today = now.date()
    season = rules.season_for(today)
    with db._get_cursor() as cursor:
        if not schema.schema_is_ready(cursor):
            return 0, 0
        claimed = queries.claim_draw_announcements(cursor, season, now)
        recipients = (queries.draw_announcement_recipients(cursor, season, [c['department_id'] for c in claimed])
                      if claimed else [])
    departments = {c['department_id']: c for c in claimed}
    sent = 0
    for person in recipients:
        department = departments.get(person['department_id'])
        if not department:
            continue
        try:
            chat_id = int(str(person['telegram_id']).strip())
        except (TypeError, ValueError):
            continue
        try:
            response = send(chat_id, announcement_text(department['department_name'], department['gift_day'],
                                                       department.get('gift_limit'), department.get('gift_time')))
            if getattr(response, 'ok', True):
                sent += 1
            else:
                log.warning('Тайный Санта: бот не доставил сообщение пользователю %s (HTTP %s)',
                            person['user_id'], getattr(response, 'status_code', '?'))
        except Exception:  # noqa: BLE001 — один недоставленный не останавливает остальных
            log.exception('Тайный Санта: не отправлено сообщение пользователю %s', person['user_id'])
    if claimed:
        log.info('Тайный Санта: жеребьёвка открыта в %d отд., сообщений %d из %d',
                 len(claimed), sent, len(recipients))
    return len(claimed), sent
