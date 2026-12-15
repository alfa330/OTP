"""Команды бота для отбивки «ИИ Syntony не зарегистрировал водителя». Все — только супер-админу.

    /otkazy_subscribe     в группе: присылать такие чаты сюда; кнопками — какие виды случаев
    /otkazy_unsubscribe   в группе: перестать присылать
    /otkazy [с] [по]      таблица за период, без дат — за сегодня

Привязывается ГРУППА, а не человек, и только из неё самой: так не ошибиться чатом. В личке
команда показывает, какие группы уже привязаны.

Кто пишет, узнаём по Telegram его учётки в портале. Администратор, который пишет «от имени
группы», для бота — сама группа: роль у неё не проверить, поэтому просим снять анонимность.
"""

import asyncio
import functools
import html
import logging
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from io import BytesIO

from . import history, report, rules, store

logger = logging.getLogger(__name__)

CALLBACK_PREFIX = 'aialert:'
MAX_PERIOD_DAYS = 366

# Свой пул: таблица за месяц не должна занимать места общего пула бота.
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='ai-alerts-bot')

TEXT_NOT_FOUND = 'Не нашёл вас в системе. Войдите в бота через «Вход».'
TEXT_ONLY_SUPER_ADMIN = 'Отказами ИИ Syntony управляет только супер-админ.'
TEXT_ANONYMOUS = ('Telegram не показал, кто пишет: в группе включена анонимность администраторов. '
                  'Отключите её для себя и повторите команду.')
TEXT_PERIOD = 'Формат: /otkazy — за сегодня, /otkazy 14.12 — за день, /otkazy 01.12 14.12 — за период.'


def parse_period(argument, today):
    """«», «14.12», «01.12 14.12», «01.12.2026 - 14.12.2026» → (с, по) или None.

    День без года, который ещё не наступил, — прошлогодний: в январе «20.12» — это декабрь."""
    chunks = re.findall(r'[^\s,–—-]+', str(argument or ''))
    if not chunks:
        return today, today
    if len(chunks) > 2:
        return None
    days = []
    for chunk in chunks:
        match = re.fullmatch(r'(\d{1,2})\.(\d{1,2})(?:\.(\d{4}|\d{2}))?', chunk)
        if not match:
            return None
        year = int(match.group(3)) if match.group(3) else today.year
        try:
            day = datetime(year + 2000 if year < 100 else year, int(match.group(2)), int(match.group(1))).date()
            if not match.group(3) and day > today:
                day = day.replace(year=day.year - 1)
        except ValueError:
            return None
        days.append(day)
    return min(days), max(days)


def keyboard_rows(kinds):
    """Кнопки видов: [(подпись, callback_data)] — что приходит в группу, отмечено галочкой."""
    return [(('✓ %s' if kind in kinds else '%s — выключено') % rules.KIND_LABELS[kind], CALLBACK_PREFIX + kind)
            for kind in rules.KINDS]


def subscribed_text(is_new):
    return ('%s\n\nСюда сразу приходят чаты Syntony, где водитель хотел зарегистрироваться, а ИИ этого не сделал: '
            'номер, что произошло и ссылка на чат.\nЛишнее можно выключить кнопками.'
            % ('<b>Группа привязана</b>' if is_new else '<b>Группа уже привязана</b>'))


def chats_text(chats):
    """Ответ в личке: как привязать и что уже привязано."""
    lines = ['Отправьте /otkazy_subscribe в той группе, куда присылать отказы ИИ Syntony. Бот должен в ней состоять.']
    if chats:
        lines += ['', '<b>Уже приходят:</b>']
        for chat in chats:
            line = html.escape(chat.get('title') or str(chat['chat_id']), quote=False)
            if chat.get('last_error'):
                line += ' — не доходит с %s: %s' % (rules.local(chat['last_error_at']).strftime('%d.%m, %H:%M'),
                                                    html.escape(chat['last_error'], quote=False))
            lines.append(line)
    return '\n'.join(lines)


def register(dp, db, types_module, is_super_admin):
    """Подключить команды к диспетчеру. is_super_admin(роль) → bool — правило портала приходит
    аргументом: bot_schedule2 сам подключает этот модуль, обратный импорт был бы циклом."""

    async def _run(func, *args, **kwargs):
        return await asyncio.get_event_loop().run_in_executor(_pool, functools.partial(func, *args, **kwargs))

    def _with_cursor(func, *args, **kwargs):
        with db._get_cursor() as cursor:
            return func(cursor, *args, **kwargs)

    async def _super_admin(message):
        """Учётка супер-админа, написавшего команду, или None — тогда он уже получил ответ."""
        if getattr(message, 'sender_chat', None) is not None:
            await message.reply(TEXT_ANONYMOUS)
            return None
        user = await _run(db.get_user, telegram_id=message.from_user.id)
        if not user:
            await message.reply(TEXT_NOT_FOUND)
            return None
        if not is_super_admin(user[3]):
            await message.reply(TEXT_ONLY_SUPER_ADMIN)
            return None
        return user

    def _keyboard(kinds):
        markup = types_module.InlineKeyboardMarkup(row_width=1)
        for label, data in keyboard_rows(kinds):
            markup.add(types_module.InlineKeyboardButton(label, callback_data=data))
        return markup

    @dp.message_handler(commands=['otkazy_subscribe'], state='*')
    async def otkazy_subscribe(message):
        user = await _super_admin(message)
        if user is None:
            return
        if message.chat.type not in ('group', 'supergroup'):
            await message.reply(chats_text(await _run(_with_cursor, store.list_chats)), parse_mode='HTML')
            return

        def _bind(cursor):
            is_new = store.add_chat(cursor, message.chat.id, message.chat.title, user[0])
            return is_new, store.get_chat(cursor, message.chat.id)['kinds']

        try:
            is_new, kinds = await _run(_with_cursor, _bind)
        except Exception:
            logger.exception('Отказы ИИ Syntony: группа не привязана')
            await message.reply('Не получилось привязать группу, попробуйте ещё раз.')
            return
        logger.info('Отказы ИИ Syntony: группа %s привязана, учётка %s', message.chat.id, user[0])
        text, markup = subscribed_text(is_new), _keyboard(kinds)
        try:
            await message.reply(text, parse_mode='HTML', reply_markup=markup)
        except Exception as exc:
            # Только что созданная группа становится супергруппой, когда боту дают права: id меняется
            # между командой и ответом (так и вышло 15.12.2026). Привязку — на новый id, ответ — туда.
            moved_to = getattr(exc, 'migrate_to_chat_id', None)
            if moved_to is None:
                raise
            await _run(db.migrate_telegram_chat_id, message.chat.id, moved_to)
            await message.bot.send_message(moved_to, text, parse_mode='HTML', reply_markup=markup)

    @dp.message_handler(commands=['otkazy_unsubscribe'], state='*')
    async def otkazy_unsubscribe(message):
        user = await _super_admin(message)
        if user is None:
            return
        removed = await _run(_with_cursor, store.remove_chat, message.chat.id)
        logger.info('Отказы ИИ Syntony: группа %s отвязана, учётка %s', message.chat.id, user[0])
        await message.reply('Группа отвязана: отказы ИИ сюда больше не приходят.' if removed
                            else 'Эта группа и не была привязана.')

    @dp.message_handler(commands=['otkazy'], state='*')
    async def otkazy_report(message):
        if await _super_admin(message) is None:
            return
        period = parse_period(message.get_args(), datetime.now(rules.LOCAL_TZ).date())
        if period is None:
            await message.reply(TEXT_PERIOD)
            return
        start, end = period
        if (end - start).days >= MAX_PERIOD_DAYS:
            await message.reply('Период слишком длинный: не больше года.')
            return

        def _build():
            since = datetime(start.year, start.month, start.day, tzinfo=rules.LOCAL_TZ)
            until = datetime(end.year, end.month, end.day, tzinfo=rules.LOCAL_TZ) + timedelta(days=1)
            items, covered = _with_cursor(store.load_report, since, until), _with_cursor(history.coverage)
            return (report.caption(items, start, end, covered),
                    report.build(items, start, end, covered) if items else None)

        try:
            caption, content = await _run(_build)
        except Exception:
            logger.exception('Отказы ИИ Syntony: таблица не собралась')
            await message.reply('Не получилось собрать таблицу, попробуйте ещё раз.')
            return
        if content is None:
            await message.reply(caption, parse_mode='HTML')
            return
        await message.reply_document(
            types_module.InputFile(BytesIO(content), filename=report.file_name(start, end)),
            caption=caption, parse_mode='HTML')

    @dp.callback_query_handler(lambda c: str(c.data or '').startswith(CALLBACK_PREFIX), state='*')
    async def otkazy_kind(callback):
        kind = callback.data[len(CALLBACK_PREFIX):]
        user = await _run(db.get_user, telegram_id=callback.from_user.id)
        if not user or not is_super_admin(user[3]):
            await callback.answer(TEXT_ONLY_SUPER_ADMIN, show_alert=True)
            return
        if kind not in rules.KINDS or callback.message is None:
            await callback.answer()
            return
        kinds = await _run(_with_cursor, store.toggle_kind, callback.message.chat.id, kind)
        if kinds is None:
            await callback.answer('Группа уже отвязана.', show_alert=True)
            return
        await callback.answer('%s — %s' % (rules.KIND_LABELS[kind], 'включено' if kind in kinds else 'выключено'))
        try:
            await callback.message.edit_reply_markup(reply_markup=_keyboard(kinds))
        except Exception:  # noqa: BLE001 — два нажатия подряд: «message is not modified»
            logger.debug('Отказы ИИ Syntony: кнопки не обновились', exc_info=True)

    logger.info('Отказы ИИ Syntony: команды бота подключены')
