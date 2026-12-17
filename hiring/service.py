# -*- coding: utf-8 -*-
"""Операции раздела «Воронка найма»: одна операция — одна транзакция.

Сюда приходит контекст человека (queries.load_access_context) и просьба; здесь решается,
можно ли (access + rules), и делается всё разом: карточка, вход в этап, касание, история
закреплений, мотивация, уведомления. Ручки (routes.py) только разбирают запрос и отдают ответ.

Приём контактов и откликов из всех источников идёт через одну точку — `_intake_one`: именно
там правила дублей ТЗ 5.3 (телефон сотрудника, открытая карточка, завершённая карточка).
"""

import contextlib
import logging
import threading
import time
import uuid
from datetime import datetime, timedelta

import psycopg2
from psycopg2.extras import Json

from . import access, accounts, apply, calls, hh, hh_ai, hh_base, notices, queries, rules, upload, wa_chat, wa_media, whatsapp
from . import nonlinear as nl
from .nl_service import NonlinearService

log = logging.getLogger(__name__)

UPLOAD_CHUNK = 500


class HiringError(Exception):
    """Отказ по делу: code — для ответа ручки, message — человеку, status — HTTP."""

    def __init__(self, code, message, status=400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _forbidden(message='Это действие вам не доступно'):
    return HiringError('HIRING_FORBIDDEN', message, 403)


READ_ONLY_MESSAGE = 'Карточка открыта вам только для чтения'

# Карточка уходит в пул или начинает новый круг: назначенные встречи (визит в офис, собеседование онлайн), отметка «Пришел» и
# итог остаются прошлому кругу — в строках hiring_interviews и в ленте, а с самой карточки снимаются.
_MEETING_RESET = {'office_visit_at': None, 'online_at': None, 'online_notified': None, 'interview_id': None,
                  'interview_at': None, 'interview_result': None}
# О начале собеседования онлайн напоминаем, пока оно «только что»: после простоя портала о вчерашнем уже не будим.
ONLINE_DUE_WINDOW = timedelta(hours=6)


def _parse_moment(value, field='дата'):
    """ISO-строка ('2026-10-30T14:00' / '2026-10-30 14:00' / '2026-10-30') → наивное время Алматы."""
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=None)
    text = str(value).strip().replace('Z', '')
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        raise HiringError('HIRING_BAD_DATE', 'Не разобрать %s: %s' % (field, text[:40]))
    if moment.tzinfo is not None:
        moment = moment.astimezone(rules.ALMATY).replace(tzinfo=None)
    return moment


def _parse_date(value, field='дата'):
    moment = _parse_moment(value, field)
    return moment.date() if moment else None


def _int(value):
    if value is None or value == '' or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _text(value, limit):
    text = str(value or '').strip()
    return text[:limit] if text else None


def _spawn_thread(target, *args):
    """Фоновая работа своим потоком, а не в общем пуле бота (4 места на всё; распознавание — до минуты)."""
    threading.Thread(target=target, args=args, name='hiring-wa-media', daemon=True).start()


class HiringService:
    def __init__(self, cursor_factory, *, send_telegram=None, web_app_base_url=None, now=None,
                 dial_list=None, storage=None, transcriber=None, spawn=None, hh_scorer=None, hh_learner=None,
                 trainee_accounts=None):
        """dial_list — () -> сервис «Удаленного КЦ» или None: клиент Binotel отдела для истории звонков
        линии рекрутера и ссылки на запись разговора. storage — бакет файлов WhatsApp найма
        (wa_media.Storage), transcriber — (байты, тип) -> расшифровка голосового, spawn — запуск фоновой
        работы (по умолчанию свой поток; тесты делают её сразу). trainee_accounts — учётки портала для стажёров
        (accounts.TraineeAccounts) или None: без них карточка учётку не заводит."""
        # Курсор сервиса — транзакция базы плюс отбивки новых откликов в Telegram, которые уходят после её коммита
        # (_transaction). Все методы берут его как раньше: with self._cursor() as cursor.
        self._db_cursor = cursor_factory
        self._cursor = self._transaction
        self._news = threading.local()
        self._accounts = trainee_accounts
        self._send_telegram = send_telegram
        self._base_url = web_app_base_url
        self._now = now or rules.now_almaty
        self._dial_list = dial_list
        self._storage = storage
        self._transcriber = transcriber
        self._spawn = spawn or _spawn_thread
        self._pull_lock = threading.Lock()
        self._calls_lock = threading.Lock()
        # Анкета по QR: открыта ли и сколько анкет за 10 минут — кэш процесса на apply.STATE_CACHE_SECONDS, чтобы поток
        # запросов задач не ходил в базу (apply_state).
        self._apply_lock = threading.Lock()
        self._apply_cache = None
        # Когда последний раз открывали окно «Чаты»: пока в нём работают, шлюз опрашивает чаще (ответ уходит за
        # секунды, а не за 10 с опроса). В памяти процесса — подсказка скорости, не состояние.
        self._wa_ui_seen = 0.0
        # Поиск по базе hh: длинный опрос моста ждёт задания на этом условии — новое задание будит его сразу (в другом
        # процессе — не позже HH_TASKS_RECHECK секунд, по базе); балл ИИ ставит один поток за раз.
        self._hh_cond = threading.Condition()
        self._hh_score_lock = threading.Lock()
        self._hh_scheduled_at = None
        # (вакансия, портрет, [(id, текст резюме)], lessons=[уточнения]) -> ({id: балл}, сведения о вызове); по умолчанию —
        # Gemini (hh_ai). Дообучение по оценкам рекрутеров (задача IC-5): (вакансия, портрет, примеры, уточнения сейчас,
        # убранные руководителем) -> (уточнения, «что изменилось», сведения о вызове); одна вакансия учится за раз.
        self._hh_scorer = hh_scorer
        self._hh_learner = hh_learner
        self._hh_learn_lock = threading.Lock()
        # «Нелинейные вакансии» (hiring/nl_service.py): тот же курсор, часы, бакет и адрес портала.
        self.nonlinear = NonlinearService(self)

    def _dial_list_service(self):
        try:
            return self._dial_list() if callable(self._dial_list) else self._dial_list
        except Exception:  # noqa: BLE001
            return None

    # ─── Контекст ────────────────────────────────────────────────────────────

    def context(self, user_id):
        with self._cursor() as cursor:
            return queries.load_access_context(cursor, user_id)

    @contextlib.contextmanager
    def _transaction(self):
        """Транзакция сервиса. Новые отклики, о которых кто-то просил отбивку в Telegram (_intake_one), копятся при
        курсоре и уходят одним фоновым заходом ПОСЛЕ коммита: запись уже видна всем, а ответ анкеты, моста hh или вебхука
        не ждёт Telegram. Откат — отклика не было, не будет и отбивки. Своя очередь у каждого курсора: вложенная
        транзакция коммитится сама по себе, и её отклики не ждут внешнюю."""
        news = []
        with self._db_cursor() as cursor:
            pending = self._news.__dict__.setdefault('by_cursor', {})
            pending[id(cursor)] = news
            try:
                yield cursor
            finally:
                pending.pop(id(cursor), None)
        if news:
            try:
                self._spawn(self._send_news, news)
            except Exception:  # noqa: BLE001 — отбивка не должна ронять уже записанный отклик
                log.exception('hiring: отбивки о новых откликах не запущены')

    def _queue_news(self, cursor, card, source_id, by):
        """Новый отклик в пуле — в очередь отбивок транзакции этого курсора, если по его источнику их кто-то включил
        (queries.notify_recipients; свой отклик — завёл сам — себе не шлём). Получатели решаются здесь, в той же
        транзакции, одним запросом по индексу: никому не нужно — фоновой отправки нет вовсе. Курсор не из _transaction
        (чужая транзакция) — отбивки нет: без коммита сервиса её не к чему привязать."""
        pending = getattr(self._news, 'by_cursor', None) or {}
        queue = pending.get(id(cursor))
        if queue is None:
            return
        recipients = [person for person in queries.notify_recipients(cursor, [source_id]).get(int(source_id), ())
                      if not (by and person[0] == int(by))]
        if recipients:
            queue.append((card, recipients))

    def _send_news(self, news):
        """Отбивки о новых откликах после коммита, своим потоком: news — [(карточка, [(user_id, chat_id, remote)])].
        Больше notices.NEWS_ONE_BY_ONE одному человеку за раз — одна сводка по источникам. В базу не ходит."""
        per_user = {}
        for card, recipients in news:
            for user_id, chat_id, remote in recipients:
                per_user.setdefault((user_id, chat_id, remote), []).append(card)
        sent = 0
        for (_user_id, chat_id, remote), items in per_user.items():
            if len(items) > notices.NEWS_ONE_BY_ONE:
                counts = {}
                for card in items:
                    counts[card.get('source_name')] = counts.get(card.get('source_name'), 0) + 1
                link = notices.board_link(self._base_url)
                sent += bool(self._telegram(chat_id, notices.news_digest_html(list(counts.items())),
                                            notices.board_markup(link)))
                continue
            for card in items:
                link = notices.card_link(self._base_url, card['id'])
                sent += bool(self._telegram(chat_id, notices.new_response_html(card, show_age=not remote),
                                            notices.reply_markup(link)))
        return sent

    # ─── Отбивка о новых откликах: настройки человека ─────────────────────────

    def notify_settings(self, ctx):
        """«Уведомления» в шапке раздела: по каким источникам откликов человеку уходит отбивка в Telegram и привязан ли
        Telegram — без него отбивки не дойдут. Источники рисует экран из справочника раздела."""
        self._notify_allowed(ctx)
        with self._cursor() as cursor:
            return {'sources': queries.notify_source_ids(cursor, ctx['user_id']),
                    'telegram_linked': queries.telegram_linked(cursor, ctx['user_id'])}

    def set_notify(self, ctx, payload):
        """Включить или выключить отбивку по одному источнику откликов. → notify_settings."""
        self._notify_allowed(ctx)
        source_id = _int(payload.get('source_id'))
        enabled = payload.get('enabled')
        if not source_id or not isinstance(enabled, bool):
            raise HiringError('HIRING_BAD_NOTIFY', 'Нужны источник и «включить» или «выключить»')
        with self._cursor() as cursor:
            source = queries.get_source(cursor, source_id)
            if not source or source['kind'] != rules.SOURCE_RESPONSES:
                raise HiringError('HIRING_BAD_SOURCE', 'Отбивка бывает только по источнику откликов')
            queries.set_notify_source(cursor, ctx['user_id'], source_id, enabled, self._now())
        return self.notify_settings(ctx)

    @staticmethod
    def _notify_allowed(ctx):
        """Отбивку о новых откликах в пуле включает тот, кто пул видит: рекрутер и руководитель рекрутинга."""
        if not access.can_see_pool(ctx):
            raise _forbidden('Отбивки о новых откликах — для рекрутеров')

    @staticmethod
    def _caps(ctx):
        return access.capabilities(ctx)

    @staticmethod
    def visible(ctx, card):
        """Видит ли человек карточку — то же правило, что queries.scope_clause. Тренер по роли видит все карточки,
        но только читает (владелец 19.11.2026): кто вправе что-то в карточке делать — HiringService.involved."""
        return access.can_read_all(ctx) or HiringService.involved(ctx, card)

    @staticmethod
    def involved(ctx, card):
        """Карточка «своя» — человек в ней действует, а не только читает: руководитель, рекрутер в пуле и в своих,
        тренер в своих группах с приглашения на обучение, глава отдела найма."""
        caps = access.capabilities(ctx)
        if caps['lead']:
            return True
        if caps['recruiter'] and (card['stage'] in rules.POOL_STAGES and not card['is_closed']):
            return True
        # Владелец — только действующий рекрутер: снятая выдача снимает и права на свои карточки
        # (в списках их уже нет — queries.scope_clause, и по card_id не должно быть).
        if caps['recruiter'] and card.get('recruiter_id') and int(card['recruiter_id']) == int(ctx['user_id']):
            return True
        if (card.get('group_id') and int(card['group_id']) in set(caps['trainer_group_ids'])
                and card.get('stage') not in rules.TRAINER_HIDDEN_STAGES):
            return True
        if card.get('department_id') and int(card['department_id']) in set(caps['headed_ids']):
            return True
        return False

    def _load_visible(self, cursor, ctx, card_id, lock=False):
        card = queries.get_card(cursor, card_id, lock=lock)
        if not card or not self.visible(ctx, card):
            raise HiringError('HIRING_NOT_FOUND', 'Карточка не найдена', 404)
        return card

    @staticmethod
    def _wa_contact_since(cursor, card):
        """С какого момента наше сообщение в WhatsApp засчитывается связью с кандидатом: с начала нынешнего
        круга карточки. Круг начинается с поступления — ответ с телефона, пока карточка ждала в пуле, тоже
        связь (так рекрутер и работает), а переписка до отклика — нет, как и при взятии в работу ответом с
        телефона. Заново круг начинается с возврата в пул и с повторной активации: переписка прошлого
        закрепления новому рекрутеру не засчитывается, как и его звонки (касания считаются от taken_at)."""
        restart = queries.last_cycle_restart(cursor, card['id'])
        moments = [moment for moment in (card.get('received_at'), restart) if moment]
        return max(moments) if moments else None

    @staticmethod
    def _is_owner_or_lead(ctx, card):
        caps = access.capabilities(ctx)
        return caps['lead'] or (caps['recruiter'] and card.get('recruiter_id') and int(card['recruiter_id']) == int(ctx['user_id']))

    # ─── Приём контактов и откликов ──────────────────────────────────────────

    def _intake_one(self, cursor, *, phone, kind, source, now, by=None, by_name=None, full_name='', city=None,
                    vacancy_id=None, vacancy_text=None, platform_ref=None, campaign=None, referred_by=None,
                    received_at=None, comment=None, batch_id=None, whatsapp=None, notify=True, form=None):
        """Одна запись из любого источника. Возвращает (исход, card_id):
        created — новая карточка в пуле; repeat — повторный отклик по открытой карточке;
        employee — телефон действующего сотрудника, карточки нет (ТЗ 5.3).
        Источник решает вызывающий: отклик WhatsApp по рекламе приходит уже «Таргетом» (_wa_message).
        form — ответы анкеты по QR (apply.card_answers): в новую карточку, а у открытой заменяют прежние."""
        employee = queries.employee_by_phone_key(cursor, phone[-10:])
        if employee and str(employee['status'] or '').lower() not in ('fired', 'dismissal'):
            return 'employee', None
        open_card = queries.open_card_by_phone(cursor, phone, lock=True)
        if open_card:
            self._repeat(cursor, open_card, source, received_at or now, now, platform_ref, vacancy_text, form)
            self._target_over_plain_source(cursor, open_card, source)
            return 'repeat', open_card['id']
        closed = queries.last_closed_card_by_phone(cursor, phone)
        fields = {
            'kind': kind, 'full_name': _text(full_name, 200) or '', 'phone': phone,
            'whatsapp': rules.normalize_phone(whatsapp) if whatsapp else None, 'city': _text(city, 120),
            'vacancy_id': vacancy_id, 'vacancy_text': _text(vacancy_text, 200), 'source_id': source['id'],
            'batch_id': batch_id, 'platform_ref': _text(platform_ref, 2000), 'campaign': _text(campaign, 200),
            'referred_by': _text(referred_by, 200), 'received_at': received_at or now,
            'stage': rules.pool_stage_for(kind), 'repeat_of_card_id': closed['id'] if closed else None,
            'comment': _text(comment, 4000), 'created_by': by, 'created_at': now, 'updated_at': now,
            'form_answers': Json(form) if form else None,
        }
        cursor.execute("SAVEPOINT hiring_intake")
        try:
            card_id = queries.insert_card(cursor, fields)
        except psycopg2.errors.UniqueViolation:
            cursor.execute("ROLLBACK TO SAVEPOINT hiring_intake")
            open_card = queries.open_card_by_phone(cursor, phone, lock=True)
            if open_card:
                self._repeat(cursor, open_card, source, received_at or now, now, platform_ref, vacancy_text, form)
                self._target_over_plain_source(cursor, open_card, source)
                return 'repeat', open_card['id']
            raise
        cursor.execute("RELEASE SAVEPOINT hiring_intake")
        queries.add_stage(cursor, card_id, fields['stage'], None, by, by_name, now)
        if closed:
            queries.add_touch(cursor, card_id, rules.TOUCH_SYSTEM, 'repeat_of', 'Повторное обращение: есть завершённая карточка №%s'
                              % (closed.get('candidate_no') or closed['id']), by, by_name, now,
                              meta={'repeat_of_card_id': closed['id']})
        elif employee:
            queries.add_touch(cursor, card_id, rules.TOUCH_SYSTEM, 'former_employee',
                              'Повторное обращение: бывший сотрудник', by, by_name, now,
                              meta={'former_employee_id': employee['id']})
        if notify and kind == rules.KIND_RESPONSE:
            card = queries.get_card(cursor, card_id)
            notices.new_response(cursor, card, now)
            self._queue_news(cursor, card, source['id'], by)
        return 'created', card_id

    @staticmethod
    def _target_over_plain_source(cursor, card, source):
        """Повторный отклик с «Таргета» (WhatsApp по рекламе или вебхук с источником target) у открытой карточки,
        пришедшей в WhatsApp без рекламы или заведённой руками, делает её «Таргетом» (владелец 09.11.2026: «те что
        пришли с таргета нужно автоматом отмечать как Таргет»; с 20.11.2026 это источник, а не метка-канал). Источник
        площадки (hh, OLX, Kaspi) и «Приведи друга» не трогается — это уже канал (rules.SOURCES_WITHOUT_CHANNEL)."""
        if (source or {}).get('code') != rules.SOURCE_TARGET or card.get('source_code') not in rules.SOURCES_WITHOUT_CHANNEL:
            return 0
        return queries.switch_card_source(cursor, card['id'], card['source_id'], source['id'])

    def _repeat(self, cursor, card, source, received_at, now, platform_ref=None, vacancy_text=None, form=None):
        body = 'Повторный отклик · %s' % (source.get('name') or '')
        if vacancy_text:
            body += ' · ' + str(vacancy_text)[:120]
        queries.add_touch(cursor, card['id'], rules.TOUCH_REPEAT, source.get('code'), body, None, None, now,
                          meta={'source_id': source['id'], 'received_at': received_at.isoformat(timespec='minutes'),
                                'platform_ref': platform_ref})
        # Анкета по QR заменяет ответы прежней (или ставит их карточке из другого источника): последние ответы — самые
        # точные, рекрутер видит их в карточке.
        queries.update_card(cursor, card['id'], updated_at=now, **({'form_answers': Json(form)} if form else {}))
        if card.get('stage') == rules.NO_RESPONSE:
            # Молчавший кандидат откликнулся снова — он на связи: снова «В работе» (владелец 20.11.2026). Отклик пришёл
            # сообщением на номер найма (wa:…) — значит, переписка.
            by_whatsapp = str(platform_ref or '').startswith('wa:')
            self._back_to_work(cursor, card, 'whatsapp' if by_whatsapp else None,
                               'Кандидат написал в WhatsApp' if by_whatsapp else 'Повторный отклик', now)
        notices.repeat_response(cursor, card, source.get('name'), now)

    @staticmethod
    def _back_to_work(cursor, card, substage, reason, now):
        """Из «Не отвечает звонок/чат» — снова «В работе» у того же рекрутера: кандидат ответил (дозвон, сообщение в
        WhatsApp, повторный отклик). Вход в «В работе» начинает круг заново: 72 часа молчания считаются с него."""
        queries.update_card(cursor, card['id'], stage=rules.IN_WORK, substage=substage, no_answer_streak=0, updated_at=now)
        queries.add_stage(cursor, card['id'], rules.IN_WORK, substage, None, 'Система', now)
        queries.add_touch(cursor, card['id'], rules.TOUCH_SYSTEM, 'back_to_work', '%s — снова «В работе»' % reason,
                          None, 'Система', now)

    def archive_silent(self, now=None):
        """Сторож «Не отвечает звонок/чат» (владелец 20.11.2026: «те, кто в работе, не отвечают ни на звонок, ни на
        ватсап в течение 72 часов, уходили в «Не отвечает звонок/чат». Это отдельный список, как архив. И сразу тех,
        кто подходит, отправить туда»; срок с 04.12.2026 — 48 часов, rules.NO_RESPONSE_HOURS): столько с первой попытки
        связаться без единого ответа — карточка уходит из «В работе» и остаётся за рекрутером. Правило перепроверяется
        под блокировкой карточки: ответ, пришедший во время прогона, её оставляет. Возвращает, сколько карточек ушло."""
        now = now or self._now()
        deadline = now - timedelta(hours=rules.NO_RESPONSE_HOURS)
        moved = 0
        with self._cursor() as cursor:
            for card_id in queries.silent_cards(cursor, deadline):
                card = queries.get_card(cursor, card_id, lock=True)
                if not card or card['is_closed'] or card['stage'] != rules.IN_WORK:
                    continue
                if not queries.silent_cards(cursor, deadline, card_id=card_id):
                    continue
                queries.update_card(cursor, card_id, stage=rules.NO_RESPONSE, substage=None, updated_at=now)
                queries.add_stage(cursor, card_id, rules.NO_RESPONSE, None, None, 'Система', now)
                queries.add_touch(cursor, card_id, rules.TOUCH_SYSTEM, 'no_response',
                                  'Не отвечает на звонки и WhatsApp %s — в «%s»'
                                  % (rules.hours_text(rules.NO_RESPONSE_HOURS), rules.STAGE_LABELS[rules.NO_RESPONSE]),
                                  None, 'Система', now)
                moved += 1
        if moved:
            log.info('Воронка найма: в «%s» ушло карточек: %d', rules.STAGE_LABELS[rules.NO_RESPONSE], moved)
        return moved

    def upload_contacts(self, ctx, raw, file_name, source_id):
        """Загрузка базы (ТЗ 5.1): файл → партия → карточки в «Контакты». Итог: загружено, дублей, ошибок."""
        if not access.can_upload(ctx):
            raise _forbidden('Загружать базы может руководитель рекрутинга')
        now = self._now()
        with self._cursor() as cursor:
            source = queries.get_source(cursor, source_id) if source_id else None
        if not source or not source['is_active'] or source['kind'] != rules.SOURCE_CONTACTS:
            raise HiringError('HIRING_NEED_SOURCE', 'Выберите источник контактов — он один на весь файл')
        if source.get('platform'):
            # «База HeadHunter» приходит сама (поиск по базе hh) — файлом под её именем ничего не загрузить.
            raise HiringError('HIRING_NEED_SOURCE', 'Источник «%s» заполняется сам — выберите другой' % source['name'])
        try:
            contacts, errors, total = upload.parse(raw, file_name)
        except upload.UploadError as exc:
            raise HiringError('HIRING_BAD_FILE', str(exc))
        if not contacts and not errors:
            raise HiringError('HIRING_EMPTY_FILE', 'В файле не нашлось ни одной строки с телефоном')
        with self._cursor() as cursor:
            batch_id = queries.create_batch(cursor, source['id'], _text(file_name, 255), ctx['user_id'], ctx['name'], now)
        loaded = duplicates = 0
        skipped = []
        try:
            # Порциями по UPLOAD_CHUNK строк — своей транзакцией каждая: длинная открытая транзакция на
            # тысячи строк держала бы деплой; сбой посреди файла оставляет уже записанные порции.
            for start in range(0, len(contacts), UPLOAD_CHUNK):
                chunk_loaded = chunk_duplicates = 0
                chunk_skipped = []
                with self._cursor() as cursor:
                    for item in contacts[start:start + UPLOAD_CHUNK]:
                        outcome, _card_id = self._intake_one(
                            cursor, phone=item['phone'], kind=rules.KIND_CONTACT, source=source, now=now,
                            by=ctx['user_id'], by_name=ctx['name'], full_name=item['full_name'], city=item['city'],
                            comment=item['comment'], batch_id=batch_id, notify=False)
                        if outcome == 'created':
                            chunk_loaded += 1
                        elif outcome == 'repeat':
                            chunk_duplicates += 1
                        else:
                            chunk_skipped.append({'row': item['row'], 'value': item['phone'], 'error': 'Телефон действующего сотрудника'})
                # Счётчики — только за записанную порцию: откатившаяся порция в итог не попадает.
                loaded += chunk_loaded
                duplicates += chunk_duplicates
                skipped.extend(chunk_skipped)
        finally:
            all_errors = sorted(errors + skipped, key=lambda row: row['row'])
            with self._cursor() as cursor:
                queries.finish_batch(cursor, batch_id, total, loaded, duplicates, len(all_errors), all_errors)
        with self._cursor() as cursor:
            batch = queries.get_batch(cursor, batch_id)
        return batch

    def add_response(self, ctx, payload):
        """Отклик вручную (ТЗ 5.2): ФИО, телефон, город, вакансия, источник — источник обязателен."""
        if not access.can_add_response(ctx):
            raise _forbidden()
        payload = payload or {}
        phone = rules.normalize_phone(payload.get('phone'))
        if not phone:
            raise HiringError('HIRING_BAD_PHONE', 'Телефон должен быть казахстанским номером из 10 цифр')
        now = self._now()
        with self._cursor() as cursor:
            source = queries.get_source(cursor, payload.get('source_id')) if _int(payload.get('source_id')) else None
            if not source or not source['is_active']:
                raise HiringError('HIRING_NEED_SOURCE', 'Укажите источник отклика')
            vacancy_id = _int(payload.get('vacancy_id'))
            if vacancy_id and not queries.get_vacancy(cursor, vacancy_id):
                raise HiringError('HIRING_BAD_VACANCY', 'Такой вакансии нет')
            outcome, card_id = self._intake_one(
                cursor, phone=phone, kind=rules.KIND_RESPONSE, source=source, now=now, by=ctx['user_id'],
                by_name=ctx['name'], full_name=payload.get('full_name'), city=payload.get('city'),
                vacancy_id=vacancy_id, vacancy_text=payload.get('vacancy_text'), referred_by=payload.get('referred_by'),
                comment=payload.get('comment'), whatsapp=payload.get('whatsapp'))
            if outcome == 'employee':
                raise HiringError('HIRING_EMPLOYEE_PHONE', 'Это телефон действующего сотрудника — карточка не создаётся', 409)
            card = queries.get_card(cursor, card_id)
        return outcome, card

    def external_intake(self, items, *, source_code, actor_label):
        """Вебхук площадок (Kaspi, таргет и любой интегратор): список откликов → исход по каждому."""
        now = self._now()
        results = []
        with self._cursor() as cursor:
            source = queries.source_by_code(cursor, source_code)
            # Партнёру открыты только источники откликов без своего опроса (Kaspi, таргет, свои):
            # писать от имени HeadHunter, OLX или загруженной базы он не может — иначе отчёт по
            # источникам перестал бы отличать, откуда пришёл отклик.
            if (not source or not source['is_active'] or source['kind'] != rules.SOURCE_RESPONSES
                    or source.get('platform') not in (None, 'webhook')):
                raise HiringError('HIRING_BAD_SOURCE', 'Неизвестный источник: %s' % str(source_code)[:40])
            for item in items:
                item = item if isinstance(item, dict) else {}
                phone = rules.normalize_phone(item.get('phone'))
                if not phone:
                    results.append({'status': 'invalid', 'phone': str(item.get('phone') or '')[:32]})
                    continue
                outcome, card_id = self._intake_one(
                    cursor, phone=phone, kind=rules.KIND_RESPONSE, source=source, now=now, by=None,
                    by_name=actor_label, full_name=item.get('full_name') or item.get('name'), city=item.get('city'),
                    vacancy_text=item.get('vacancy'), platform_ref=item.get('ref') or item.get('url'),
                    campaign=item.get('campaign'), received_at=_safe_moment(item.get('received_at')) or now,
                    comment=item.get('comment'))
                results.append({'status': outcome, 'phone': phone, 'card_id': card_id})
            queries.set_integration(cursor, 'webhook', now, state='ok', ok=True, error=None,
                                    received=sum(1 for r in results if r['status'] in ('created', 'repeat')))
        return results

    # ─── Анкета по QR (задача IC-373, hiring/apply.py) ───────────────────────

    def apply_state(self):
        """{'open': источник «QR-анкета» включён, 'recent': анкет за 10 минут — по нему сложность задачи}. Кэш процесса
        на apply.STATE_CACHE_SECONDS: страница берёт задачу при каждом открытии, а база от этого не должна зависеть."""
        moment = time.monotonic()
        with self._apply_lock:
            if self._apply_cache and self._apply_cache[0] > moment:
                return self._apply_cache[1]
        with self._cursor() as cursor:
            source = queries.source_by_code(cursor, rules.SOURCE_QR_FORM)
            state = {'open': bool(source and source['is_active']), 'recent': apply.recent_count(cursor, self._now())}
        with self._apply_lock:
            self._apply_cache = (moment + apply.STATE_CACHE_SECONDS, state)
        return state

    def apply_form(self, form, *, phone_key, client_key, nonce, expires):
        """Анкета, прошедшая проверки страницы (apply.check_solution, ловушка, apply.clean_form), — одной транзакцией:
        одноразовость задачи, потолки, телефон за сутки, приём в пул. → (исход, card_id): created / repeat / employee —
        как у любого отклика; quiet — с этого телефона анкету за сутки уже приняли, карточку и рекрутера не трогаем;
        replay — решение этой задачи уже приносили; closed — источник выключен; limited — общий потолок или потолок адреса.
        Наружу ручка отвечает одинаково на всё, кроме closed и limited."""
        now = self._now()
        with self._cursor() as cursor:
            source = queries.source_by_code(cursor, rules.SOURCE_QR_FORM)
            if not source or not source['is_active']:
                return 'closed', None
            # Один телефон — по очереди: две одновременные анкеты с одного номера не проскочат проверку «за сутки» обе.
            cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ('hiring_apply:' + phone_key,))
            # Потолок — до отметки задачи: на потолке база не пишет ничего, а решение годно, когда приём откроется.
            if apply.over_limit(cursor, now, client_key):
                return 'limited', None
            if not apply.claim_nonce(cursor, nonce, expires):
                return 'replay', None
            if apply.phone_recent(cursor, phone_key, now):
                apply.journal(cursor, now, 'quiet', phone_key, client_key, None)
                return 'quiet', None
            outcome, card_id = self._intake_one(
                cursor, phone=form['phone'], kind=rules.KIND_RESPONSE, source=source, now=now, by=None,
                by_name=apply.ACTOR, full_name=form['name'], vacancy_text=apply.VACANCY_TEXT,
                form=apply.card_answers(form))
            apply.journal(cursor, now, outcome, phone_key, client_key, card_id)
        return outcome, card_id

    def apply_cleanup(self):
        """Ночью: журнал анкет старше apply.LOG_KEEP_DAYS и отжившие задачи. → (строк журнала, задач)."""
        with self._cursor() as cursor:
            return apply.cleanup(cursor, self._now(), time.time())

    # ─── Опрос площадок (планировщик) ────────────────────────────────────────

    def pull_olx(self):
        """Отклики OLX из журнала робота (olx_amo): после закладки, только с номером и только из
        кабинетов «для найма» (настройка руководителя). Кабинеты, подключённые к лидам OLX, —
        таксопарки, их чаты к рекрутерам не попадают (владелец 30.10.2026). Пока список пуст,
        опрос только двигает закладку: включили кабинет — история прошлых недель в пул не льётся."""
        if not self._pull_lock.acquire(blocking=False):
            return None
        try:
            now = self._now()
            with self._cursor() as cursor:
                if not queries.olx_tables_exist(cursor):
                    queries.set_integration(cursor, 'olx', now, state='not_configured', error='Робот OLX не развёрнут')
                    return 0
                state = queries.get_integration(cursor, 'olx') or {}
                cabinets = [str(code) for code in ((state.get('settings') or {}).get('cabinets') or []) if code]
                bookmark = (state.get('cursor') or {}).get('journal_id')
                if bookmark is None or not cabinets:
                    queries.set_integration(
                        cursor, 'olx', now, state='ok' if cabinets else 'not_configured', ok=bool(cabinets),
                        error=None if cabinets else 'Кабинеты OLX для найма не выбраны — чаты кабинетов лидов в воронку не идут',
                        cursor_value={'journal_id': queries.olx_journal_max_id(cursor)})
                    return 0
                source = queries.source_by_code(cursor, 'olx')
                rows = queries.olx_responses_since(cursor, bookmark, cabinets)
                received = 0
                for row in rows:
                    phone = rules.normalize_phone(row['phone_normalized'])
                    if not phone:
                        continue
                    outcome, _card_id = self._intake_one(
                        cursor, phone=phone, kind=rules.KIND_RESPONSE, source=source, now=now,
                        by_name='Робот OLX', full_name=row.get('interlocutor_name') or '',
                        vacancy_text=row.get('advert_title'),
                        platform_ref='olx:%s:%s' % (row['cabinet_code'], row['thread_id']),
                        received_at=row.get('message_at') or row.get('created_at') or now)
                    if outcome in ('created', 'repeat'):
                        received += 1
                    bookmark = row['id']
                queries.set_integration(cursor, 'olx', now, state='ok', ok=True, error=None,
                                        cursor_value={'journal_id': bookmark}, received=received)
                return received
        except Exception as exc:  # noqa: BLE001
            log.exception('hiring: опрос OLX упал')
            try:
                with self._cursor() as cursor:
                    queries.set_integration(cursor, 'olx', self._now(), state='error', error=str(exc)[:500])
            except Exception:  # noqa: BLE001
                pass
            return None
        finally:
            self._pull_lock.release()

    # ─── Мост hh.kz на шлюзе (hiring/hh.py, cdr_bridge/hh_bridge.py) ─────────

    # Паузу моста до следующего опроса называет портал (rules.hh_poll_seconds), случайную: днём 2–5 минут, ночью
    # 45 минут – 2 часа — hh видит по маленькому запросу счётчиков на вакансию, не чаще, чем смотрел бы рекрутер.
    # Сбой входа или сайта дольше этого — тревога руководителям; короткий сбой (hh ответил 502 один раз) — тишина.
    HH_PROBLEM_ALERT_AFTER = timedelta(minutes=10)

    def hh_agent_push(self, payload):
        """Доклад моста hh.kz (владелец 23.11.2026: «по данному сайту нужно автоматизировать передачу откликов в icore
        в воронку найма»): вход в кабинет, вакансии и новые отклики. Отклик принимается, как отклики всех площадок, через
        _intake_one: карточка в «Отклики» пула с источником HeadHunter, телефон открытой карточки — повторный отклик. Тема
        hh принимается один раз (hiring_hh_topics). В ответ — исход по каждой теме и настройки: с какого момента отклики
        нужны, какие вакансии нужны (владелец 17.12.2026: новые — только после включения и выбора вакансии iCORE) и какие
        выключены."""
        payload = payload if isinstance(payload, dict) else {}
        session, detail = hh.clean_session(payload)
        raw_items = payload.get('items') if isinstance(payload.get('items'), list) else []
        if len(raw_items) > hh.MAX_ITEMS:
            raise HiringError('HIRING_HH_TOO_MANY', 'Не больше %d откликов за раз' % hh.MAX_ITEMS)
        vacancies = hh.clean_vacancies(payload.get('vacancies'))
        now = self._now()
        results, counts = [], {}
        with self._cursor() as cursor:
            row = queries.hh_lock_integration(cursor, now)
            settings = row.get('settings') or {}
            previous = row.get('cursor') or {}
            since = hh.since(settings)
            source = queries.source_by_code(cursor, rules.SOURCE_HH)
            if not source:
                raise HiringError('HIRING_HH_NO_SOURCE', 'В справочнике нет источника HeadHunter', 503)
            icore_vacancies = queries.hh_vacancy_ids(cursor)
            # Вакансии hh, закреплённые за нелинейными вакансиями: их отклики идут туда, а не в общий пул.
            nl_links = self.nonlinear.hh_links(cursor)
            # «Перенести прежние»: мост сообщил, что дочитал, — «переносим» в «Интеграциях» становится «перенесены».
            brought = hh.previous_done(settings, payload.get('backfilled'))
            if brought is not None:
                queries.hh_save_settings(cursor, now, brought)
                settings = dict(settings, vacancies=brought)
            for raw in raw_items:
                item = hh.clean_item(raw)
                if item is None:
                    topic = str(raw.get('topic_id') or '')[:20] if isinstance(raw, dict) else ''
                    results.append({'topic_id': topic, 'outcome': 'invalid'})
                    counts['invalid'] = counts.get('invalid', 0) + 1
                    continue
                outcome = self._hh_take(cursor, item, settings, since, source, icore_vacancies, now, nl_links)
                results.append({'topic_id': str(item['topic_id']), 'outcome': outcome})
                counts[outcome] = counts.get(outcome, 0) + 1
            ok = session == hh.SESSION_OK
            # Кабинет не читается — мост отступает на свою паузу, если она длиннее названной: сторож ждёт его не
            # раньше большей из двух.
            next_poll = rules.hh_poll_seconds(now)
            bridge = {'version': str(payload.get('version') or '')[:40] or None, 'session': session, 'detail': detail,
                      'seen_at': now.isoformat(timespec='seconds'), 'expect_sec': max(next_poll, hh.clean_pause(payload))}
            # Начало беды со входом — чтобы тревога была одна на случай, а короткий сбой не будил никого.
            problem_since = None if ok else ((previous.get('bridge') or {}).get('problem_since')
                                             if (previous.get('bridge') or {}).get('session') == session else None)
            if not ok:
                bridge['problem_since'] = problem_since or bridge['seen_at']
            account = hh.clean_account(payload.get('account'))
            report = {'bridge': bridge,
                      'account': account if any(account.values()) else (previous.get('account') or {}),
                      'vacancies': vacancies if vacancies is not None else (previous.get('vacancies') or [])}
            error = None if ok else hh.SESSION_TEXTS[session] + (' (%s)' % detail if detail else '')
            queries.hh_save_report(cursor, now, state='ok' if ok else 'error', error=error, report=report,
                                   received=sum(counts.get(key, 0) for key in ('created', 'repeat', 'nl_created', 'nl_repeat')),
                                   ok=ok)
            if ok:
                queries.wa_alerts_read(cursor, now, kind=notices.KIND_HH)
            else:
                started = hh.parse_moment(bridge['problem_since']) or now
                if now - started >= self.HH_PROBLEM_ALERT_AFTER:
                    notices.hh_alert(cursor, ('hh:%s:%s' % (session, started.isoformat(timespec='minutes')),
                                              'HeadHunter: новые отклики не приходят', error), now)
            # Вакансии, чьи отклики мост уже приносил: мост hh/1.8.0 при первом взгляде на такую вакансию догоняет
            # пропущенное, а впервые увиденную чужую не высыпает (cdr_bridge/hh_bridge.py, «Первый взгляд на вакансию»).
            carried = queries.hh_carried_vacancy_ids(cursor)
            # Мост hh/1.10.0 сообщает, какие закреплённые вакансии он дочитал: подсказка «переносим» гаснет.
            self.nonlinear.backfill_report(cursor, nl_links, payload.get('backfilled'), now)
        taken = {key: value for key, value in counts.items() if key != 'known'}
        if taken:
            log.info('Воронка найма: мост hh принёс откликов %s', taken)
        seen_ids = [item.get('id') for item in report['vacancies'] if isinstance(item, dict)]
        # Чьи прежние отклики мосту дочитать: у «Нелинейных вакансий» — со дня открытия, у остальных — по «Перенести прежние».
        backfill = dict(hh.backfill(settings), **self.nonlinear.backfill(nl_links))
        return {'results': results,
                'settings': {'since': since.replace(tzinfo=rules.ALMATY).isoformat(timespec='seconds'),
                             # Только их мост hh/1.12.0 и читает: новая вакансия, пока её не включили, остаётся нетронутой и
                             # на hh (отклики не становятся «Просмотрен»). Прежний мост ключ не знает — ему список off.
                             'on': hh.tracked_ids(settings, nl_links),
                             'off': hh.off_ids(settings, seen_ids, nl_links),
                             # Вакансии, чьи автоотклики не переносятся: мост hh/1.9.0 не открывает их резюме. С
                             # 11.12.2026 не переносятся по умолчанию — в списке и вакансии кабинета, которых руководитель
                             # ещё не трогал (владелец: «у новых вакансий были отключены автоотклики дефолтно»).
                             'auto_off': hh.auto_off_ids(settings, seen_ids),
                             # Где автоотклики переносятся — только здесь: мост hh/1.11.0 у остальных, и у новой вакансии
                             # с первого же взгляда, резюме автоотклика не открывает. Прежний мост ключ не читает.
                             'auto_on': hh.auto_on_ids(settings),
                             'since_by_vacancy': {key: moment.replace(tzinfo=rules.ALMATY).isoformat(timespec='seconds')
                                                  for key, moment in hh.since_by_vacancy(settings).items()},
                             'carried': carried,
                             # С какого момента мосту дочитать прежние отклики: закреплённых за нелинейными вакансиями —
                             # со дня открытия вакансии (владелец 07.12.2026: «И прежние, со дня открытия»), включённых —
                             # по кнопке «Перенести прежние». Мост hh/1.10.0 проходит их рабочие папки один раз на момент;
                             # прежний мост ключ не читает.
                             'backfill': {key: moment.replace(tzinfo=rules.ALMATY).isoformat(timespec='seconds')
                                          for key, moment in backfill.items()}},
                'next_poll_sec': next_poll}

    def _hh_take(self, cursor, item, settings, since, source, icore_vacancies, now, nl_links=None):
        """Одна тема hh → исход. Тема занимается первой: повтор той же темы — «known», без второй карточки. Отклик
        вакансии hh, закреплённой за нелинейной вакансией, становится резюме в ней (_hh_take_nonlinear)."""
        if not queries.hh_claim_topic(cursor, item, now):
            return 'known'
        rule = hh.vacancy_rule(settings, item['vacancy_id'])
        linked = (nl_links or {}).get(str(item['vacancy_id']))
        if linked:
            return self._hh_take_nonlinear(cursor, item, rule, linked, now)
        card_id = None
        phone = rules.normalize_phone(item['phone'])
        if not rule['active']:
            # Вакансию не включили или не выбрали ей вакансию iCORE (владелец 17.12.2026) — карточки нет.
            outcome = 'vacancy_off'
        elif item['responded_at'] < (rule['since'] or since):
            outcome = 'before_since'
        elif item.get('auto_response') and not rule['auto_responses']:
            # Автоотклик вакансии, где руководитель их не переносит (владелец 07.12.2026: «добавить возможность выключить
            # получение авто откликов в настройках вакансии»), — и по умолчанию, пока не выбрано «Переносить» (владелец
            # 11.12.2026: «у новых вакансий были отключены автоотклики дефолтно»): карточки нет, ни новой, ни повторного.
            outcome = 'auto_off'
        elif not phone:
            outcome = 'no_phone'
        else:
            outcome, card_id = self._intake_one(
                cursor, phone=phone, kind=rules.KIND_RESPONSE, source=source, now=now, by_name='HeadHunter',
                full_name=item['full_name'], city=item['city'],
                vacancy_id=rule['vacancy_id'] if rule['vacancy_id'] in icore_vacancies else None,
                vacancy_text=item['vacancy_name'], platform_ref=item['resume_url'] or 'hh:topic:%s' % item['topic_id'],
                received_at=item['responded_at'])
        # Резюме и письмо — к карточке (вкладка «Резюме»), в том числе к открытой карточке повторного отклика.
        queries.hh_finish_topic(cursor, item['topic_id'], outcome, card_id, item)
        return outcome

    def _hh_take_nonlinear(self, cursor, item, rule, vacancy, now):
        """Отклик вакансии hh, закреплённой за нелинейной вакансией: резюме в ней (nl_service.intake_hh). Отсечка — день
        открытия нелинейной вакансии, а не общая «с какого момента» моста (владелец 07.12.2026: «И прежние, со дня
        открытия»); выключенная в «Интеграциях» вакансия и выключенные автоотклики действуют, как у остальных. Телефон
        не обязателен и телефон сотрудника не помеха — на нелинейную вакансию бывает перевод."""
        candidate_id = None
        floor = vacancy.get('hh_backlog_since') or nl.hh_floor(vacancy)
        # Пришедшие до закрепления — только после подтверждения «Перенести» (владелец 07.12.2026: «только после
        # подтверждения получить предыдущие»); мост приносит их лишь по просьбе дочитать, а это — страховка.
        before_link = (not vacancy.get('hh_backfill_at') and vacancy.get('hh_linked_at')
                       and item['responded_at'] < vacancy['hh_linked_at'])
        if not rule['on']:
            outcome = 'vacancy_off'
        elif (floor is not None and item['responded_at'] < floor) or before_link:
            outcome = 'before_since'
        elif item.get('auto_response') and not rule['auto_responses']:
            outcome = 'auto_off'
        else:
            outcome, candidate_id = self.nonlinear.intake_hh(cursor, vacancy, item, now)
        queries.hh_finish_topic(cursor, item['topic_id'], outcome, None, item, nl_candidate_id=candidate_id)
        return outcome

    def hh_watchdog(self):
        """Сторож моста hh.kz (раз в 5 минут): мост молчит дольше, чем положено при названной ему паузе
        (rules.hh_silent_after: днём 20 минут, ночью — полторы паузы), — «не на связи» и одна тревога руководителям
        рекрутинга. Снова на связи — тревоги гасит его же доклад. Мост ни разу не приходил — молчим: интеграция
        «не настроена», а не сломана."""
        now = self._now()
        with self._cursor() as cursor:
            row = queries.hh_lock_integration(cursor, now)
            bridge = (row.get('cursor') or {}).get('bridge') or {}
            seen_at = hh.parse_moment(bridge.get('seen_at'))
            queries.wa_alerts_read(cursor, now, kind=notices.KIND_HH, not_users=queries.alert_user_ids(cursor))
            if seen_at is None or now - seen_at <= rules.hh_silent_after(bridge.get('expect_sec')):
                return None
            text = ('Мост hh.kz на шлюзе не выходит на связь с %s — новые отклики не приходят'
                    % seen_at.strftime('%d.%m %H:%M'))
            queries.hh_mark_state(cursor, now, 'error', text)
            key = 'hh:silent:%s' % seen_at.isoformat(timespec='minutes')
            notices.hh_alert(cursor, (key, 'HeadHunter: мост не на связи', text), now)
            return key

    def hh_settings(self, vacancies_raw):
        """Правка руководителя: какие вакансии hh отслеживать и с какой вакансией iCORE (права проверяет ручка).
        Пошла — с этой минуты (hh.merge_vacancy_settings)."""
        now = self._now()
        with self._cursor() as cursor:
            row = queries.hh_lock_integration(cursor, now)
            try:
                vacancies = hh.clean_vacancy_settings(vacancies_raw, queries.hh_vacancy_ids(cursor))
            except ValueError as exc:
                raise HiringError('HIRING_BAD_SETTINGS', str(exc))
            vacancies = hh.merge_vacancy_settings((row.get('settings') or {}).get('vacancies'), vacancies, now)
            queries.hh_save_settings(cursor, now, vacancies)
        return vacancies

    def hh_previous(self, ctx, hh_vacancy_id):
        """«Перенести прежние» у включённой вакансии: отклики, которые пришли на hh до включения (не старше
        hh.PREVIOUS_DAYS дней), мост дочитает при следующем опросе."""
        if not access.can_manage(ctx):
            raise _forbidden('Интеграции ведёт руководитель рекрутинга')
        key = self._hh_vacancy_key(hh_vacancy_id)
        now = self._now()
        with self._cursor() as cursor:
            row = queries.hh_lock_integration(cursor, now)
            vacancies = hh.ask_previous(row.get('settings') or {}, key, now)
            if vacancies is None:
                raise HiringError('HIRING_HH_NO_PREVIOUS', 'Прежние отклики этой вакансии уже переносятся, или она выключена — '
                                                           'обновите страницу', 409)
            queries.hh_save_settings(cursor, now, vacancies)
        return vacancies

    def hh_clear_pool(self, ctx, hh_vacancy_id):
        """«Убрать» у выключенной вакансии hh: карточки её откликов, которые лежат в «Откликах» и никому не понадобились,
        удаляются (владелец 17.12.2026: «то что по водителю и маркетинг менеджеру упало в воронку надо убрать»).
        Остаются те, кто откликался ещё куда-то или с кем уже работали (queries.hh_cards_in_use). Удалённое лежит в
        резерве. Вакансия ещё идёт — отказ: её отклики вернулись бы новыми карточками. → {'removed', 'kept'}."""
        if not access.can_manage(ctx):
            raise _forbidden('Интеграции ведёт руководитель рекрутинга')
        key = self._hh_vacancy_key(hh_vacancy_id)
        now = self._now()
        with self._cursor() as cursor:
            row = queries.hh_lock_integration(cursor, now)
            if key in hh.tracked_ids(row.get('settings') or {}, self.nonlinear.hh_links(cursor)):
                raise HiringError('HIRING_HH_STILL_ON', 'Сначала выключите вакансию — иначе её отклики придут снова', 409)
            found = queries.hh_pool_lock(cursor, key)
            used = queries.hh_cards_in_use(cursor, found, key)
            removed = queries.hh_purge_cards(cursor, [card_id for card_id in found if card_id not in used],
                                             'hh %s: убрано из «Откликов» — %s (id %s)' % (key, ctx['name'], ctx['user_id']))
        log.info('Воронка найма: вакансия hh %s — из «Откликов» убрано карточек %d, оставлено %d', key, removed, len(used))
        return {'removed': removed, 'kept': len(used)}

    # ─── Поиск по базе резюме hh.kz (hiring/hh_base.py, hh_ai.py) ────────────

    HH_TASKS_WAIT_MAX = 20.0
    HH_TASKS_RECHECK = 5.0
    HH_DONE_MAX = 50
    HH_SCORE_PER_RUN = 48
    # Предел баллов в сутки — со запасом под оценку заново после новых уточнений (IC-5); её отдельный предел —
    # HH_RESCORE_PER_DAY, чтобы новые резюме вечером не остались без балла. Балл одного резюме — меньше 0,1 цента.
    HH_SCORE_PER_DAY = 900
    HH_RESCORE_PER_DAY = 300
    HH_SCORE_CLAIM = timedelta(minutes=5)
    # Статистика вакансии: за 7 дней, 30 дней или всё время (0).
    HH_STATS_PERIODS = (7, 30, 0)
    # «Обновить сейчас» руководителем — когда отметок хотя бы столько: из двух-трёх правило не вывести.
    HH_LEARN_MANUAL_MIN = 5

    @staticmethod
    def _hh_reader(ctx):
        if not (access.can_take(ctx) or access.can_manage(ctx)):
            raise _forbidden('Базу резюме hh видят рекрутеры и руководитель рекрутинга')

    @staticmethod
    def _hh_viewer(ctx):
        """Чьи «берут» и «взятые» видны в списках: рекрутеру — только свои (владелец 26.11.2026: «если какую то карточку
        в разделе взял в работу другой рекрутер у другого эта карточка исчезала»), руководителю — все (None)."""
        return None if access.can_manage(ctx) else ctx['user_id']

    @staticmethod
    def _hh_vacancy_key(value):
        key = str(value or '').strip()
        if not key.isdigit() or len(key) > 18:
            raise HiringError('HIRING_NOT_FOUND', 'Такой вакансии hh нет', 404)
        return key

    def _hh_kick(self):
        """Новое задание — разбудить длинный опрос моста в этом процессе (после фиксации транзакции)."""
        with self._hh_cond:
            self._hh_cond.notify_all()

    @staticmethod
    def _hh_catalog(cursor):
        """Вакансии кабинета hh из последнего доклада моста: {id: {id, name, area, area_id}} и сам мост."""
        row = queries.get_integration(cursor, 'hh') or {}
        report = row.get('cursor') or {}
        catalog = {str(item.get('id')): item for item in report.get('vacancies') or [] if isinstance(item, dict) and item.get('id')}
        return catalog, report.get('bridge') or {}

    def hh_base_overview(self, ctx):
        """Вкладка «База hh»: вакансии кабинета с настройками поиска, счёт резюме и состояние моста."""
        self._hh_reader(ctx)
        now = self._now()
        with self._cursor() as cursor:
            catalog, bridge = self._hh_catalog(cursor)
            searches = {str(row['hh_vacancy_id']): row for row in queries.hh_search_list(cursor)}
            counts = queries.hh_resume_counts(cursor, viewer_id=self._hh_viewer(ctx))
            reasons = queries.hh_reason_catalog(cursor) or hh_base.default_catalog()
            running = {}
            for key in set(catalog) | set(searches):
                task = queries.hh_task_open(cursor, 'search', hh_vacancy_id=key)
                if task:
                    running[key] = task
        manage = access.can_manage(ctx)
        vacancies = []
        for key in sorted(set(catalog) | set(searches), key=lambda k: ((searches.get(k) or {}).get('enabled') is not True,
                                                                         str((catalog.get(k) or searches.get(k) or {}).get('name')
                                                                             or (searches.get(k) or {}).get('vacancy_name') or ''))):
            search = searches.get(key) or {}
            item = catalog.get(key) or {}
            enabled = search.get('enabled') is True
            if not enabled and not manage and not counts.get(key):
                continue
            last = search.get('last_run_at')
            due = None
            if enabled and last:
                due = last + hh_base.SEARCH_EVERY
            vacancies.append({
                'hh_vacancy_id': key, 'name': item.get('name') or search.get('vacancy_name') or ('Вакансия %s' % key),
                'area': item.get('area'), 'in_cabinet': key in catalog, 'enabled': enabled,
                'portrait': search.get('portrait') if manage else None, 'keywords': search.get('keywords') or [],
                'has_portrait': bool(search.get('portrait')),
                'last_run_at': last, 'last_total': search.get('last_total'), 'last_found': search.get('last_found'),
                'last_new': search.get('last_new'), 'last_error': search.get('last_error'),
                'running': bool(running.get(key)), 'next_run_at': due,
                'can_run_now': enabled and hh_base.run_now_allowed(search, now) and not running.get(key),
                'counts': counts.get(key) or {'new': 0, 'taking': 0, 'taken': 0, 'rejected': 0, 'strong': 0,
                                              'screened': 0},
                'updated_by_name': search.get('updated_by_name'), 'updated_at': search.get('updated_at'),
                'lessons_count': len(search.get('lessons') or []),
                # Фильтры поиска как на hh (владелец 02.12.2026) — уходят в поиск на hh, ставят рекрутеры и руководитель;
                # у вакансии с ними «Новые» — карточки, которые вернул поиск с ними. has_search — у вакансии есть
                # настройка поиска (фильтры ставятся к ней).
                'has_search': bool(search), 'filters': search.get('filters') or {},
                'auto_screen': search.get('auto_screen') is not False, 'screen_floor': search.get('screen_floor'),
                # Причины «Не подходит» этой вакансии (владелец 03.12.2026: «каждой вакансии свои»): свои, общие (скрытые
                # у неё — hidden), «Другое» последним; personal — о личном (бот на ней не учится).
                'reasons': hh_base.vacancy_catalog(reasons, search.get('reasons'), search.get('reasons_hidden'))
                if search else None,
            })
        seen_at = hh.parse_moment(bridge.get('seen_at'))
        return {'vacancies': vacancies, 'can_manage': manage, 'can_take': access.can_take(ctx),
                'bridge': {'seen_at': seen_at, 'session': bridge.get('session'), 'version': bridge.get('version'),
                           'ready': hh_base.bridge_ready(bridge.get('version')),
                           'silent': bool(seen_at and now - seen_at > rules.hh_silent_after(bridge.get('expect_sec')))},
                'access_labels': hh_base.ACCESS_LABELS,
                # Оценка рекрутера (задача IC-5): есть в ответе — интерфейс показывает «Подходит / Не подходит» с причиной и
                # статистику; без неё (сервер ещё прежний) — прежняя кнопка «Не подходит». Причины — справочник «Настройки →
                # Причины» (02.12.2026): выключенные тоже здесь (active false) — ими подписаны старые оценки, но в окне
                # выбора их нет; requires_comment — причина только со своими словами.
                'feedback': {'reasons': hh_base.vacancy_catalog(reasons),
                             # Свои причины у вакансии правит руководитель прямо из окна «Не подходит» (03.12.2026).
                             'vacancy_reasons': True, 'label_max': hh_base.REASON_LABEL_MAX,
                             # «Другое» — для вкладок, открытых до 02.12 (они знали только его как «своими словами»).
                             'other': hh_base.OTHER_REASON,
                             'comment_min': hh_base.COMMENT_MIN, 'comment_max': hh_base.COMMENT_MAX,
                             'selected_min': hh_base.SELECTED_MIN, 'target': hh_base.RELEVANCE_TARGET},
                # Фильтры как на hh и «Отсеяно» (владелец 02.12.2026): есть в ответе — интерфейс показывает фильтры
                # вакансии, окно «Фильтры» и сегмент «Отсеяно»; нет (сервер прежний) — вкладка как раньше. multi — мост
                # передаёт hh несколько значений одного фильтра (hh/1.7); прежний — только одиночные (single), остальное
                # отсеивает портал.
                'screening': {
                    'groups': [{'key': key, 'title': title,
                                'options': [{'value': code, 'label': label} for code, label in options]}
                               for key, title, options in hh_base.FILTER_GROUPS],
                    'genders': [{'value': code, 'label': label} for code, label in hh_base.GENDERS],
                    'age_limits': list(hh_base.AGE_LIMITS), 'salary_limit': hh_base.SALARY_LIMIT,
                    'multi': hh_base.bridge_multi(bridge.get('version')), 'single': list(hh_base.SINGLE_PARAMS),
                }}

    def hh_search_save(self, ctx, hh_vacancy_id, payload):
        """Поиск вакансии в базе hh — руководитель (владелец 25.11.2026: «для которой включен такой поиск»): тумблер,
        портрет сотрудника, ключевые слова. Сменились слова (или поиск включили заново) — следующий поиск «первый»."""
        if not access.can_manage(ctx):
            raise _forbidden('Поиск по базе hh настраивает руководитель рекрутинга')
        key = self._hh_vacancy_key(hh_vacancy_id)
        try:
            profile = hh_base.clean_profile(payload)
        except hh_base.ProfileError as exc:
            raise HiringError('HIRING_HH_BAD_SEARCH', str(exc))
        now = self._now()
        with self._cursor() as cursor:
            catalog, _bridge = self._hh_catalog(cursor)
            existing = queries.hh_search_get(cursor, key, lock=True)
            vacancy = catalog.get(key)
            if vacancy is None and existing is None:
                raise HiringError('HIRING_NOT_FOUND', 'Такой вакансии нет в кабинете hh', 404)
            area_id = (vacancy or {}).get('area_id') or (existing or {}).get('area_id')
            reset = (existing is None or (existing.get('keywords') or []) != profile['keywords']
                     or (area_id and area_id != existing.get('area_id'))
                     or (profile['enabled'] and not existing.get('enabled')))
            queries.hh_search_save(cursor, key, vacancy_name=(vacancy or {}).get('name'), enabled=profile['enabled'],
                                   portrait=profile['portrait'], keywords=profile['keywords'], area_id=area_id,
                                   reset_runs=reset, by=ctx['user_id'], by_name=ctx['name'], now=now)
            if profile['enabled']:
                self._hh_schedule(cursor, now)
        self._hh_kick()
        if profile['portrait']:
            # Портрет сменился — найденным раньше балл ставится заново (новый портрет — новая мерка).
            with self._cursor() as cursor:
                cursor.execute("UPDATE hiring_hh_resumes SET score = NULL, score_tries = 0 WHERE hh_vacancy_id = %s "
                               "AND status IN ('new', 'taking') AND (%s OR score IS NULL)",
                               (int(key), bool(existing and (existing.get('portrait') or '') != profile['portrait'])))
            self._spawn(self.hh_base_score_pending)
        return self.hh_base_overview(ctx)

    def hh_search_keywords(self, ctx, hh_vacancy_id, payload):
        """«Подобрать с ИИ»: ключевые слова по портрету (ещё не сохранённому — из окна настройки)."""
        if not access.can_manage(ctx):
            raise _forbidden('Поиск по базе hh настраивает руководитель рекрутинга')
        key = self._hh_vacancy_key(hh_vacancy_id)
        with self._cursor() as cursor:
            catalog, _bridge = self._hh_catalog(cursor)
            existing = queries.hh_search_get(cursor, key) or {}
        portrait = (payload or {}).get('portrait')
        portrait = portrait if isinstance(portrait, str) and portrait.strip() else existing.get('portrait')
        name = (catalog.get(key) or {}).get('name') or existing.get('vacancy_name')
        try:
            return hh_ai.suggest_keywords(name, portrait)
        except hh_ai.HhAiError as exc:
            raise HiringError('HIRING_HH_AI', str(exc), exc.status)

    def hh_search_run_now(self, ctx, hh_vacancy_id):
        """«Искать сейчас» — рекрутер или руководитель; не чаще раза в 10 минут на вакансию."""
        self._hh_reader(ctx)
        key = self._hh_vacancy_key(hh_vacancy_id)
        now = self._now()
        with self._cursor() as cursor:
            search = queries.hh_search_get(cursor, key, lock=True)
            if not search or not search.get('enabled'):
                raise HiringError('HIRING_HH_SEARCH_OFF', 'Поиск по базе для этой вакансии не включён', 409)
            if queries.hh_task_open(cursor, 'search', hh_vacancy_id=key):
                raise HiringError('HIRING_HH_SEARCH_RUNNING', 'Поиск уже идёт — результаты появятся через минуту-две', 409)
            if not hh_base.run_now_allowed(search, now):
                raise HiringError('HIRING_HH_SEARCH_SOON', 'Искали только что — следующий поиск можно через 10 минут', 409)
            catalog, bridge = self._hh_catalog(cursor)
            self._hh_search_task(cursor, search, catalog, now, manual=True, by=ctx['user_id'], bridge=bridge)
            queries.hh_search_requested(cursor, key, now)
        self._hh_kick()
        return self.hh_base_overview(ctx)

    def hh_search_filters(self, ctx, hh_vacancy_id, payload):
        """Фильтры поиска вакансии, как на hh (владелец 02.12.2026: «добавить возможность поиска по фильтрам как в их
        поиске»; уточнение: «Фильтровать могут рекрутеры и мне нужно что бы фильтровались не карточки у нас а фильтр
        применялся к hh и они могли воспользоваться их поиском прямо у нас»). Ставят рекрутеры и руководитель; «бот
        отсеивает сам» — только руководитель. Фильтры сменились: поиск снова «первый» (за 30 дней по релевантности — уже
        с ними), ещё не отданный мосту поиск со старыми снимается, «Новые» ждут карточек, которые вернёт поиск с новыми
        фильтрами (балл ИИ — только им). Бот заново выводит порог отсева и уточнения — на тех, кто фильтры проходит.
        {"filters": {...}, "auto_screen": true} → обзор вкладки."""
        self._hh_reader(ctx)
        key = self._hh_vacancy_key(hh_vacancy_id)
        payload = payload if isinstance(payload, dict) else {}
        try:
            filters = hh_base.clean_filters(payload.get('filters'))
        except hh_base.FilterError as exc:
            raise HiringError('HIRING_HH_BAD_FILTERS', str(exc))
        now = self._now()
        with self._cursor() as cursor:
            search = queries.hh_search_get(cursor, key, lock=True)
            if not search:
                raise HiringError('HIRING_HH_SEARCH_OFF', 'Сначала настройте поиск по базе для этой вакансии', 409)
            auto = payload.get('auto_screen')
            if not isinstance(auto, bool) or not access.can_manage(ctx):
                auto = search.get('auto_screen') is not False      # отсев ботом включает и выключает руководитель
            changed = filters != (search.get('filters') or {})
            queries.hh_search_filters_save(cursor, key, filters, auto, reset=changed, by=ctx['user_id'],
                                           by_name=ctx['name'], now=now)
            if changed:
                task = queries.hh_task_open(cursor, 'search', hh_vacancy_id=key)
                if task and task['dispatched_at'] is None:
                    queries.hh_task_finish(cursor, task['id'], now, 'cancelled', 'фильтры поиска сменились')
                if search.get('enabled'):
                    self._hh_schedule(cursor, now)
        if changed:
            self._hh_kick()
        self._hh_screen_vacancy(key, now)
        if changed:
            # Фильтры сняли — в «Новые» вернулись карточки, которым балл не ставился (не из фильтра): ставим сразу.
            self._spawn(self.hh_base_score_pending)
        rated_total = 0
        if changed and search.get('enabled') and search.get('portrait'):
            with self._cursor() as cursor:
                rated_total, _fit = queries.hh_feedback_total(cursor, key)
        if rated_total >= hh_base.LEARN_MIN:
            # Примеры дообучения — только прошедшие фильтры: отказы, которые объясняет фильтр, больше не учат бота.
            self._spawn(self.hh_base_learn, key)
        overview = self.hh_base_overview(ctx)
        # Что сказать человеку: сменились ли фильтры (порядок отметок в окне — не смена) и пойдёт ли поиск на hh заново
        # (у выключенного поиска — нет).
        overview['saved'] = {'changed': changed, 'restart': bool(changed and search.get('enabled'))}
        return overview

    # ─── Причины «Не подходит» у вакансии (владелец 03.12.2026) ─────────────────
    #
    # «Почему в причине не подходит нельзя указать каждой вакансии свои? Потому что сейчас это делается через настройки что
    # не удобно, так же там нельзя задать свои про возраст но это важная часть». Общие причины — по-прежнему в «Настройки →
    # Причины»; у вакансии — свои и скрытые у неё общие, правит руководитель прямо из окна «Не подходит». О личном
    # (возраст) — можно; бот на таких не учится (задача IC-5), в «Статистике» они видны.

    @staticmethod
    def _hh_reasons(cursor, hh_vacancy_id, search=None):
        """Причины «Не подходит» вакансии (hh_base.vacancy_catalog): свои, общие, «Другое» последним."""
        common = queries.hh_reason_catalog(cursor) or hh_base.default_catalog()
        search = search if search is not None else (queries.hh_search_get(cursor, hh_vacancy_id) or {})
        return hh_base.vacancy_catalog(common, search.get('reasons'), search.get('reasons_hidden'))

    def _hh_reasons_edit(self, ctx, hh_vacancy_id, change):
        """Правка причин вакансии под замком её строки поиска: change(own, hidden, common) → код затронутой причины.
        → обзор вкладки и code."""
        if not access.can_manage(ctx):
            raise _forbidden('Причины «Не подходит» вакансии правит руководитель рекрутинга')
        key = self._hh_vacancy_key(hh_vacancy_id)
        with self._cursor() as cursor:
            search = queries.hh_search_get(cursor, key, lock=True)
            if not search:
                raise HiringError('HIRING_HH_SEARCH_OFF', 'Сначала настройте поиск по базе для этой вакансии', 409)
            own = hh_base.own_reasons(search.get('reasons'))
            hidden = set(search.get('reasons_hidden') or [])
            common = queries.hh_reason_catalog(cursor) or hh_base.default_catalog()
            try:
                code = change(own, hidden, common)
            except hh_base.ReasonError as exc:
                raise HiringError('HIRING_BAD_REASON', str(exc))
            queries.hh_search_reasons_save(cursor, key, own, hidden, by=ctx['user_id'], by_name=ctx['name'],
                                           now=self._now())
        overview = self.hh_base_overview(ctx)
        overview['code'] = code
        return overview

    @staticmethod
    def _hh_reason_taken(label, own, hidden, common, skip=None):
        """Такая причина у вакансии уже видна (своя действующая или общая не скрытая) — та же, без учёта регистра."""
        key = label.casefold()
        for item in own:
            if item['code'] != skip and item['active'] and item['label'].casefold() == key:
                return True
        return any(item.get('active') is not False and item['code'] not in hidden and item['label'].casefold() == key
                   for item in common)

    def hh_reason_add(self, ctx, hh_vacancy_id, payload):
        """Своя причина вакансии: {"label": "Старше 26 лет"} → обзор и code новой причины (окно «Не подходит» сразу её
        отмечает). Такая уже была и её убрали — возвращается прежняя (тот же код: ею подписаны старые оценки); общая с
        таким названием скрыта у вакансии — снова показывается."""
        label = (payload or {}).get('label') if isinstance(payload, dict) else None

        def change(own, hidden, common):
            name = hh_base.clean_reason_label(label)
            if self._hh_reason_taken(name, own, hidden, common):
                raise hh_base.ReasonError('Такая причина у этой вакансии уже есть')
            shared = next((item for item in common if item['label'].casefold() == name.casefold()
                           and item.get('active') is not False), None)
            if shared:
                hidden.discard(shared['code'])
                return shared['code']
            back = next((item for item in own if item['label'].casefold() == name.casefold()), None)
            if back:
                back['active'] = True
                return back['code']
            if sum(1 for item in own if item['active']) >= hh_base.OWN_REASONS_MAX:
                raise hh_base.ReasonError('У вакансии уже %d своих причин — уберите лишние' % hh_base.OWN_REASONS_MAX)
            item = {'code': hh_base.next_own_code(own), 'label': name, 'active': True}
            own.append(item)
            return item['code']

        return self._hh_reasons_edit(ctx, hh_vacancy_id, change)

    def hh_reason_edit(self, ctx, hh_vacancy_id, code, payload):
        """Правка причины у вакансии: своя — {"label": "…"} переименовать, {"active": false} убрать (старые оценки
        остаются подписаны ею); общая — {"hidden": true|false} скрыть у этой вакансии или показать снова (общий список в
        «Настройки → Причины» не меняется). → обзор и code."""
        payload = payload if isinstance(payload, dict) else {}
        code = str(code or '')

        def change(own, hidden, common):
            mine = next((item for item in own if item['code'] == code), None)
            if mine is not None:
                if 'label' in payload:
                    name = hh_base.clean_reason_label(payload.get('label'))
                    if self._hh_reason_taken(name, own, hidden, common, skip=code):
                        raise hh_base.ReasonError('Такая причина у этой вакансии уже есть')
                    mine['label'] = name
                if isinstance(payload.get('active'), bool):
                    mine['active'] = payload['active']
                return code
            if not any(item['code'] == code for item in common):
                raise HiringError('HIRING_NOT_FOUND', 'Такой причины нет', 404)
            if isinstance(payload.get('hidden'), bool):
                if payload['hidden']:
                    hidden.add(code)
                else:
                    hidden.discard(code)
            return code

        return self._hh_reasons_edit(ctx, hh_vacancy_id, change)

    @staticmethod
    def _hh_search_task(cursor, search, catalog, now, *, manual=False, by=None, bridge=None):
        key = str(search['hh_vacancy_id'])
        profile = dict(search, area_id=search.get('area_id') or (catalog.get(key) or {}).get('area_id'))
        task = hh_base.search_task(profile, now, manual=manual,
                                   multi=hh_base.bridge_multi((bridge or {}).get('version')))
        return queries.hh_task_add(cursor, 'search', task['reason'], now, priority=hh_base.PRIORITY[task['reason']],
                                   hh_vacancy_id=key, params=task, by=by)

    def _hh_schedule(self, cursor, now):
        """Плановые задания: автопоиск вакансий, которым пора, и полные резюме сильных кандидатов (не больше
        hh_base.AUTO_FULL_PER_DAY за сутки, только в рабочее время). Возвращает, сколько заданий добавлено."""
        added = 0
        catalog = bridge = None
        for search in queries.hh_search_list(cursor):
            if not hh_base.search_due(search, now):
                continue
            if queries.hh_task_open(cursor, 'search', hh_vacancy_id=search['hh_vacancy_id']):
                continue
            if catalog is None:
                catalog, bridge = self._hh_catalog(cursor)
            self._hh_search_task(cursor, search, catalog, now, bridge=bridge)
            added += 1
        start, end = hh_base.SEARCH_HOURS
        if start <= now.hour < end:
            midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
            left = hh_base.AUTO_FULL_PER_DAY - queries.hh_tasks_created_since(cursor, 'score', midnight)
            if left > 0:
                # Не больше трёх за проход (раз в минуту): сильных кандидатов мост дочитывает понемногу, а не залпом.
                for row in queries.hh_resumes_strong_without_full(cursor, hh_base.AUTO_FULL_MIN_SCORE, min(left, 3)):
                    queries.hh_task_add(cursor, 'resume', 'score', now, priority=hh_base.PRIORITY['score'],
                                        resume_hash=row['resume_hash'])
                    added += 1
            # Имя у найденных до hh/1.4.2, чьё имя hh показывает (контакты без списания или открыты), — тем же темпом.
            names_left = hh_base.AUTO_NAME_PER_DAY - queries.hh_tasks_created_since(cursor, 'name', midnight)
            if names_left > 0:
                for row in queries.hh_resumes_unnamed_open(cursor, min(names_left, 3), now - hh_base.NAME_RETRY):
                    queries.hh_task_add(cursor, 'resume', 'name', now, priority=hh_base.PRIORITY['name'],
                                        resume_hash=row['resume_hash'])
                    added += 1
        return added

    @staticmethod
    def _hh_task_payload(task):
        if task['kind'] == 'count':
            # Счёт прежних откликов вакансии hh («Нелинейные вакансии», мост hh/1.10.0): с какого момента — в params.
            return {'id': str(task['id']), 'kind': 'count', 'vacancy_id': str(task['hh_vacancy_id']),
                    'since': (task.get('params') or {}).get('since')}
        if task['kind'] == 'search':
            params = task.get('params') or {}
            # photos — портал принимает фото кандидатов (мост с hh/1.5 приносит превью из выдачи).
            return {'id': str(task['id']), 'kind': 'search', 'vacancy_id': str(task['hh_vacancy_id']),
                    'params': params.get('params') or {}, 'pages': params.get('pages') or hh_base.NEXT_PAGES,
                    'stop_before': params.get('stop_before'), 'photos': True}
        return {'id': str(task['id']), 'kind': 'resume', 'hash': task['resume_hash'], 'reason': task['reason'],
                'photos': True}

    def hh_agent_tasks(self, payload, sleep=None, clock=time.monotonic):
        """Длинный опрос моста (POST /api/hiring/hh/agent/tasks): приносит результаты прошлых заданий и ждёт новых до
        wait секунд (не больше HH_TASKS_WAIT_MAX). Задания: поиск вакансии в базе, перечитать резюме (рекрутер
        открыл, ждём контакты после «Взять в работу», полное резюме для балла)."""
        payload = payload if isinstance(payload, dict) else {}
        done = payload.get('done') if isinstance(payload.get('done'), list) else []
        if len(done) > self.HH_DONE_MAX:
            raise HiringError('HIRING_HH_TOO_MANY', 'Не больше %d результатов за раз' % self.HH_DONE_MAX)
        try:
            wait = float(payload.get('wait') or 0)
        except (TypeError, ValueError):
            wait = 0.0
        wait = max(0.0, min(wait if wait == wait else 0.0, self.HH_TASKS_WAIT_MAX))
        # take = false — мост только отдаёт результаты (у него закончился заход): новых заданий не выдавать, иначе они
        # провисят выданными до TASK_LEASE.
        take = payload.get('take') is not False
        now = self._now()
        accepted, rescore = [], False
        for result in done:
            if not isinstance(result, dict):
                continue
            with self._cursor() as cursor:
                outcome = self._hh_task_done(cursor, result, now)
            if outcome:
                accepted.append(str(result.get('id')))
                rescore = rescore or outcome in ('found', 'resume')
        if rescore:
            self._spawn(self.hh_base_score_pending)
        if not take:
            return {'accepted': accepted, 'tasks': [], 'wait_sec': self.HH_TASKS_WAIT_MAX}
        with self._cursor() as cursor:
            # Плановые задания — не чаще раза в минуту: опрос приходит каждые 20 секунд, а расписание — часы; результаты
            # заданий проход не ускоряют, иначе фоновые чтения резюме для балла шли бы залпом (по три за каждый ответ).
            if self._hh_scheduled_at is None or not timedelta(0) <= now - self._hh_scheduled_at < timedelta(minutes=1):
                self._hh_scheduled_at = now
                self._hh_schedule(cursor, now)
            tasks = queries.hh_tasks_take(cursor, now, hh_base.TASK_LEASE)
        deadline = clock() + wait
        while not tasks:
            left = deadline - clock()
            if left <= 0:
                break
            if sleep is not None:
                sleep(min(left, self.HH_TASKS_RECHECK))
            else:
                with self._hh_cond:
                    self._hh_cond.wait(min(left, self.HH_TASKS_RECHECK))
            now = self._now()
            with self._cursor() as cursor:
                if queries.hh_tasks_due(cursor, now, hh_base.TASK_LEASE):
                    tasks = queries.hh_tasks_take(cursor, now, hh_base.TASK_LEASE)
        return {'accepted': accepted, 'tasks': [self._hh_task_payload(task) for task in tasks],
                'wait_sec': self.HH_TASKS_WAIT_MAX}

    def _hh_task_done(self, cursor, result, now):
        """Результат одного задания моста. Неудача из-за входа или защиты сайта — задание ждёт и уйдёт снова; прочие
        сбои — до hh_base.TASK_ATTEMPTS попыток. → исход для подсчёта или None (такого задания нет / уже закрыто)."""
        task_id = str(result.get('id') or '')
        if not task_id.isdigit():
            return None
        task = queries.hh_task_get(cursor, task_id, lock=True)
        if not task or task['done_at'] is not None:
            return None
        if result.get('ok') is not True:
            error = hh._text(result.get('error'), 300) or 'мост не выполнил задание'
            if result.get('gone') is True and task['kind'] == 'resume':
                queries.hh_task_finish(cursor, task_id, now, 'gone', error)
                for row in queries.hh_resumes_by_hash(cursor, task['resume_hash']):
                    if row['status'] in ('new', 'taking'):
                        queries.hh_resume_note(cursor, row['id'], 'Резюме скрыто или удалено на hh')
                return 'gone'
            trouble = result.get('trouble') in ('login_required', 'blocked')
            if task['attempts'] >= hh_base.TASK_ATTEMPTS and not trouble:
                queries.hh_task_finish(cursor, task_id, now, 'failed', error)
                if task['kind'] == 'search':
                    queries.hh_search_finished(cursor, task['hh_vacancy_id'], now, total=None, found=None, new=None,
                                               error=error)
                if task['kind'] == 'count':
                    self.nonlinear.backlog_failed(cursor, task, error)
            else:
                queries.hh_task_later(cursor, task_id, now + (timedelta(minutes=15) if trouble else timedelta(minutes=2)), error)
            return 'failed'
        if task['kind'] == 'count':
            return self.nonlinear.backlog_done(cursor, task, result, now)
        if task['kind'] == 'search':
            return self._hh_search_done(cursor, task, result, now)
        return self._hh_resume_done(cursor, task, result, now)

    def _hh_search_done(self, cursor, task, result, now):
        items = result.get('items') if isinstance(result.get('items'), list) else []
        found = new = 0
        hits = []
        for raw in items[:hh_base.FIRST_PAGES * hh_base.PAGE_SIZE * 2]:
            item = hh_base.clean_found(raw)
            if item is None:
                continue
            row_id, inserted = queries.hh_resume_save_found(cursor, task['hh_vacancy_id'], item, now)
            hits.append(row_id)
            found += 1
            new += 1 if inserted else 0
            # Фото кандидата (владелец 26.11.2026: «чтобы подтянулась и аватарка») — мост приносит превью из выдачи.
            photo = hh_base.clean_photo(raw.get('photo'))
            if photo:
                queries.hh_photo_save(cursor, item['hash'], photo[0], photo[1], now)
        total = result.get('total')
        total = total if isinstance(total, int) and not isinstance(total, bool) and total >= 0 else None
        search = queries.hh_search_get(cursor, task['hh_vacancy_id'])
        # Поиск ушёл мосту до смены слов или фильтров (reset_at): найденное принято, но «первым» он не был — следующий
        # пойдёт снова как первый, уже с новыми.
        stale = bool(search and search.get('reset_at') and task.get('created_at')
                     and task['created_at'] < search['reset_at'])
        queries.hh_search_finished(cursor, task['hh_vacancy_id'], now, total=total, found=found, new=new, error=None,
                                   stale=stale)
        queries.hh_task_finish(cursor, task['id'], now, 'ok')
        if search and not stale:
            # Найденное — «из этого фильтра» (владелец 02.12.2026: «ии давала скоринг уже по карточкам которые вышли с
            # этого фильтра»): у вакансии с фильтрами в «Новых» и под баллом ИИ — только такие. Устаревший поиск (старые
            # фильтры) — не результат нынешних.
            queries.hh_resumes_mark_hits(cursor, hits, search.get('filter_epoch') or 0)
        if new:
            log.info('Воронка найма: поиск по базе hh (вакансия %s) — найдено %d, новых %d', task['hh_vacancy_id'], found, new)
        return 'found'

    def _hh_resume_done(self, cursor, task, result, now):
        """Страница резюме: полное резюме — во все строки этого резюме; ждём контакты после «Взять в работу» — заводим
        карточку, контакты ещё не открыты — следующая проверка по hh_base.CONTACTS_WATCH_SECONDS."""
        resume_hash = task['resume_hash']
        resume = hh.clean_resume(result.get('resume'))
        access_state = result.get('access') if result.get('access') in hh_base.ACCESS else None
        # Имя — если hh его показал (мост с hh/1.4.2 шлёт его при любом чтении; раньше — только в контактах).
        name = hh_base.clean_name(result.get('name')) or (hh_base.clean_name(result.get('contacts'))
                                                          if task['reason'] == 'contacts' else None)
        queries.hh_resume_save_full(cursor, resume_hash, resume, access_state, now, full_name=name)
        photo = hh_base.clean_photo(result.get('photo'))
        if photo:
            queries.hh_photo_save(cursor, resume_hash, photo[0], photo[1], now)
        if result.get('reason') not in (None, task['reason']):
            # Мост читал резюме по прежней причине (для балла), а задание тем временем стало срочнее («Взять в работу») и
            # ушло ему снова: резюме берём, а задание закроет результат с нынешней причиной.
            return 'resume'
        queries.hh_task_finish(cursor, task['id'], now, 'ok')
        taking = [row for row in queries.hh_resumes_by_hash(cursor, resume_hash, lock=True) if row['status'] == 'taking']
        if not taking:
            return 'resume'
        row = taking[0]
        contacts = hh_base.clean_contacts(result.get('contacts')) if task['reason'] == 'contacts' else None
        if contacts and contacts.get('phone'):
            self._hh_base_card(cursor, row, contacts, now)
            for other in taking[1:]:
                queries.hh_resume_status(cursor, other['id'], 'new', now, note=None)
            return 'resume'
        # Номер не казахстанский — только когда hh показал его целиком; урезанный показ (мост с hh/1.5.1 — phones_hidden) и
        # закрытые контакты — «ещё не открыты»: рекрутер откроет их на hh и вставит номер сам.
        if contacts and contacts.get('phone_raw'):
            note = 'На hh у кандидата нет казахстанского телефона — свяжитесь с ним через hh'
        else:
            note = 'Контакты на hh ещё не открыты'
            moment = hh_base.contacts_next_check(row['status_at'] or now, now)
            if moment:
                queries.hh_task_add(cursor, 'resume', 'contacts', now, priority=hh_base.PRIORITY['contacts'],
                                    resume_hash=resume_hash, not_before=moment, by=row.get('status_by'))
        queries.hh_resume_note(cursor, row['id'], note)
        return 'resume'

    def _hh_base_card(self, cursor, row, contacts, now):
        """Контакты пришли — карточка с источником «База HeadHunter» сразу «В работе» у того, кто нажал «Взять в работу»
        (владелец 25.11.2026). Телефон уже в открытой карточке — повторное обращение в ней, новой не будет."""
        source = queries.source_by_code(cursor, rules.SOURCE_HH_BASE)
        if not source:
            queries.hh_resume_note(cursor, row['id'], 'В справочнике нет источника «База HeadHunter»')
            return None
        settings = (queries.get_integration(cursor, 'hh') or {}).get('settings') or {}
        rule = hh.vacancy_rule(settings, row['hh_vacancy_id'])
        search = queries.hh_search_get(cursor, row['hh_vacancy_id']) or {}
        recruiter_id, recruiter_name = row.get('status_by'), row.get('status_by_name')
        snippet = row.get('snippet') or {}
        vacancy_id = rule['vacancy_id'] if rule['vacancy_id'] in queries.hh_vacancy_ids(cursor) else None
        outcome, card_id = self._intake_one(
            cursor, phone=contacts['phone'], kind=rules.KIND_CONTACT, source=source, now=now, by=recruiter_id,
            by_name=recruiter_name, full_name=contacts['full_name'], city=snippet.get('area'), vacancy_id=vacancy_id,
            vacancy_text=search.get('vacancy_name'), platform_ref=hh_base.resume_url(row['resume_hash']),
            comment=('Почта с hh: %s' % contacts['email']) if contacts.get('email') else None, notify=False)
        if outcome == 'employee':
            queries.hh_resume_status(cursor, row['id'], 'taken', now, by=recruiter_id, by_name=recruiter_name,
                                     take_outcome='employee', note='Это телефон действующего сотрудника — карточки нет')
            return None
        note = None
        if outcome == 'created' and recruiter_id and queries.claim_card(cursor, card_id, recruiter_id, now):
            queries.add_stage(cursor, card_id, rules.IN_WORK, None, recruiter_id, recruiter_name, now)
            queries.add_assignment(cursor, card_id, recruiter_id, 'take', recruiter_id, recruiter_name, now)
            queries.mark_card_seen(cursor, recruiter_id, card_id, now)
            data = row.get('score_data') or {}
            body = 'Взят из базы hh%s' % ((' · балл ИИ %s' % row['score']) if row.get('score') is not None else '')
            if data.get('verdict'):
                body += '\n' + data['verdict']
            queries.add_touch(cursor, card_id, rules.TOUCH_SYSTEM, 'hh_base', body, recruiter_id, recruiter_name, now,
                              meta={'resume_hash': row['resume_hash'], 'score': row.get('score')})
        elif outcome == 'repeat':
            card = queries.get_card(cursor, card_id) or {}
            note = 'Кандидат уже в воронке: карточка №%s' % (card.get('candidate_no') or card_id)
        queries.hh_resume_status(cursor, row['id'], 'taken', now, by=recruiter_id, by_name=recruiter_name, card_id=card_id,
                                 take_outcome=outcome, note=note)
        card = queries.get_card(cursor, card_id)
        if card and recruiter_id:
            notices.hh_base_contacts(cursor, card, recruiter_id, outcome, now)
        return card_id

    def _hh_known(self, cursor, rows):
        return queries.hh_known_cards(cursor, [row['resume_hash'] for row in rows])

    @staticmethod
    def _hh_base_item(row, known=None, *, full=False, refreshing=False):
        """Резюме для вкладки «База hh»: краткая карточка, балл ИИ и что с ним делали. Полное резюме — только в окне."""
        snippet = row.get('snippet') or {}
        data = row.get('score_data') or {}
        topic = row.get('topic') or None
        item = {
            'id': row['id'], 'hh_vacancy_id': str(row['hh_vacancy_id']), 'hash': row['resume_hash'],
            'url': hh_base.resume_url(row['resume_hash']),
            # Подпись карточки (владелец 26.11.2026): имя с hh, а кандидат уже в воронке — из его карточки; None — hh
            # прячет имя до открытия контактов.
            'name': row.get('full_name') or (known or {}).get('full_name') or None,
            # Фото с hh есть — картинку отдаёт /hh/base/photo/<хеш> (владелец 26.11.2026: «чтобы подтянулась и аватарка»).
            'photo': bool(row.get('has_photo')),
            'title': snippet.get('title'), 'age': snippet.get('age'), 'gender': snippet.get('gender'),
            'area': snippet.get('area'), 'salary': snippet.get('salary'),
            'experience_text': hh_base.experience_text(snippet.get('experience_months'))
            if snippet.get('experience_months') else ('без опыта' if snippet.get('experience_months') == 0 else None),
            'experience': (snippet.get('experience') or [])[:3], 'skills': (snippet.get('skills') or [])[:8],
            'job_status': snippet.get('job_status'),
            'job_status_label': hh_base.JOB_STATUS_LABELS.get(snippet.get('job_status')),
            'online': snippet.get('online') is True,
            'last_activity_at': row.get('last_activity_at'), 'hh_updated_at': row.get('hh_updated_at'),
            'access': row.get('access'), 'access_label': hh_base.ACCESS_LABELS.get(row.get('access')),
            'topic': ({'label': hh_base.TOPIC_LABELS.get(topic.get('type'), 'переписка'), 'at': topic.get('at')}
                      if topic else None),
            'score': row.get('score'), 'score_basis': row.get('score_basis'), 'verdict': data.get('verdict'),
            'pros': data.get('pros') or [], 'cons': data.get('cons') or [],
            'scoring': row.get('score') is None and (row.get('score_tries') or 0) < 3,
            'score_error': row.get('score_error') if (row.get('score_tries') or 0) >= 3 else None,
            'status': row['status'], 'status_by': row.get('status_by'), 'status_by_name': row.get('status_by_name'),
            'status_at': row.get('status_at'), 'card_id': row.get('card_id'), 'take_outcome': row.get('take_outcome'),
            'contacts_note': row.get('contacts_note'), 'has_full': row.get('resume') is not None,
            'resume_at': row.get('resume_at'), 'found_at': row.get('found_at'),
            # Оценка рекрутера (задача IC-5): fit | unfit | None, причины кодами (подписи — в feedback обзора), свои слова,
            # кто и когда; source take — «Подходит» поставило «Взять в работу».
            'rating': row.get('rating'), 'rating_reasons': row.get('rating_reasons') or [],
            'rating_comment': row.get('rating_comment'), 'rating_by': row.get('rating_by'),
            'rating_by_name': row.get('rating_by_name'), 'rating_at': row.get('rating_at'),
            'rating_source': row.get('rating_source'),
            # Отсев (владелец 02.12.2026): floor — балл ниже порога, который бот вывел из оценок рекрутеров; screen_note —
            # почему, словами («балл 12 — ниже порога 30»). Такой кандидат — в «Отсеяно», не в «Новых».
            'screened': row.get('screened'), 'screen_note': row.get('screen_note'),
            # Телефон карточки наружу не уходит (в «Новых» видны и чужие карточки) — только признак: номер собран мостом
            # hh/1.4.1–1.5.0 из урезанного показа hh, рекрутер заменяет его номером с hh.
            'known': {key: value for key, value in known.items() if key != 'phone'} if known else None,
            'card_phone_suspect': bool(known and known.get('how') == 'base' and hh_base.phone_suspect(known.get('phone'))),
        }
        if full:
            item['resume'] = row.get('resume') or hh_base.snippet_resume(snippet)
            item['refreshing'] = refreshing
        return item

    def hh_base_list(self, ctx, hh_vacancy_id, view='new', order='score', page=1):
        """Список «База hh» вакансии: new — ждут рекрутера (и те, кого берут прямо сейчас), кроме отсеянных; screened —
        «Отсеяно» (балл ниже порога бота); taken — взятые, rejected — «Не подходит». У вакансии с фильтрами «новые» —
        только те, что вернул hh на поиск с ними (владелец 02.12.2026: «ии давала скоринг уже по карточкам которые
        вышли с этого фильтра»); найденные раньше остаются в базе, но здесь не показываются."""
        self._hh_reader(ctx)
        key = self._hh_vacancy_key(hh_vacancy_id)
        page = max(1, _int(page) or 1)
        size = 30
        if view not in ('new', 'screened', 'taken', 'rejected'):
            view = 'new'
        statuses = {'new': ('new', 'taking'), 'screened': ('new',), 'taken': ('taken',),
                    'rejected': ('rejected',)}[view]
        screened = {'new': False, 'screened': True}.get(view)
        # У взятых вторая сортировка — «Новые» (владелец 26.11.2026: «фильтр назывался не свежие а новые где фильтровать
        # надо по времени взятия в работу»): кто взят последним — сверху.
        if view == 'taken' and order in ('fresh', 'taken'):
            order = 'taken'
        with self._cursor() as cursor:
            search = queries.hh_search_get(cursor, key) or {}
            epoch = (search.get('filter_epoch') or 0) if search.get('filters') else None
            total, rows = queries.hh_resume_list(cursor, key, statuses, order, size, (page - 1) * size,
                                                 viewer_id=self._hh_viewer(ctx), screened=screened, epoch=epoch)
            known = self._hh_known(cursor, rows)
        return {'total': total, 'page': page, 'pages': max(1, -(-total // size)),
                'items': [self._hh_base_item(row, known.get(row['resume_hash'])) for row in rows]}

    def hh_base_get(self, ctx, row_id, refresh=False):
        """Резюме целиком. refresh — рекрутер открыл окно (владелец 25.11.2026: «обновление резюмешки в момент просмотра
        через наш сайт»): мост перечитывает страницу резюме на hh, если прошлое чтение старше hh_base.VIEW_FRESH."""
        self._hh_reader(ctx)
        now = self._now()
        kicked = False
        with self._cursor() as cursor:
            row = queries.hh_resume_get(cursor, row_id)
            if not row:
                raise HiringError('HIRING_NOT_FOUND', 'Резюме не найдено', 404)
            if refresh and (row.get('resume_at') is None or now - row['resume_at'] > hh_base.VIEW_FRESH):
                queries.hh_task_add(cursor, 'resume', 'view', now, priority=hh_base.PRIORITY['view'],
                                    resume_hash=row['resume_hash'], by=ctx['user_id'])
                kicked = True
            open_task = queries.hh_task_open(cursor, 'resume', resume_hash=row['resume_hash'])
            known = self._hh_known(cursor, [row]).get(row['resume_hash'])
        if kicked:
            self._hh_kick()
        # «Обновляем с hh» — только когда мост читает резюме сейчас; следующая проверка контактов через минуту — не оно.
        return self._hh_base_item(row, known, full=True,
                                  refreshing=bool(open_task and open_task['not_before'] <= now))

    def hh_base_live_check(self, ctx):
        """Живой канал вкладки «База hh» (wa_live.py) — тем же, кому открыта вкладка."""
        self._hh_reader(ctx)

    def hh_base_photo(self, ctx, resume_hash):
        """Фото кандидата «Базы hh» — тем же, кому открыта вкладка. → (тип, байты, когда пришло); нет — 404."""
        self._hh_reader(ctx)
        if not hh_base.is_hash(str(resume_hash or '')):
            raise HiringError('HIRING_NOT_FOUND', 'Фото нет', 404)
        with self._cursor() as cursor:
            photo = queries.hh_photo_get(cursor, str(resume_hash))
        if not photo:
            raise HiringError('HIRING_NOT_FOUND', 'Фото нет', 404)
        return photo

    def hh_base_take(self, ctx, row_id):
        """«Взять в работу» (владелец 25.11.2026): кандидат закрепляется за рекрутером, мост ждёт, когда тот откроет
        контакты на hh (окно с резюме на hh открывает сам интерфейс), и заводит карточку «В работе»."""
        if not access.can_take(ctx):
            raise _forbidden('Брать кандидатов в работу могут рекрутеры')
        now = self._now()
        with self._cursor() as cursor:
            row = queries.hh_resume_get(cursor, row_id)
            if not row:
                raise HiringError('HIRING_NOT_FOUND', 'Резюме не найдено', 404)
            # Под замок — все строки этого резюме разом, по порядку id (владелец 26.11.2026: «пару рекрутеров могут брать
            # в работу то что другой уже взял»): один кандидат бывает найден поиском двух вакансий, и два рекрутера,
            # нажавшие «Взять» в разных вакансиях одновременно, иначе оба прошли бы проверку ниже.
            rows = queries.hh_resumes_by_hash(cursor, row['resume_hash'], lock=True)
            row = next((item for item in rows if item['id'] == row['id']), None)
            if not row:
                raise HiringError('HIRING_NOT_FOUND', 'Резюме не найдено', 404)
            known = self._hh_known(cursor, [row]).get(row['resume_hash'])
            if known and not known['is_closed']:
                raise HiringError('HIRING_HH_IN_FUNNEL', 'Кандидат уже в воронке: карточка №%s%s' % (
                    known.get('candidate_no') or known['card_id'],
                    (' у %s' % known['recruiter_name']) if known.get('recruiter_name') else ''), 409)
            if row['status'] == 'taken':
                raise HiringError('HIRING_ALREADY_TAKEN', 'Кандидата уже взяли в работу', 409)
            others = [other for other in rows
                      if other['status'] == 'taking' and other['status_by'] != ctx['user_id']
                      and other.get('status_at') and now - other['status_at'] < hh_base.TAKING_STALE]
            if others:
                raise HiringError('HIRING_ALREADY_TAKEN', 'Кандидата уже берёт %s' % (others[0].get('status_by_name') or 'другой рекрутер'), 409)
            queries.hh_resume_status(cursor, row['id'], 'taking', now, by=ctx['user_id'], by_name=ctx['name'])
            # Берут в работу — по резюме кандидат подходит (задача IC-5): это и есть оценка «Подходит», второй раз её
            # ставить не нужно. Отмеченный раньше «Подходит» остаётся своим — с комментарием рекрутера.
            if row.get('rating') != 'fit':
                queries.hh_resume_rate(cursor, row['id'], 'fit', now, by=ctx['user_id'], by_name=ctx['name'],
                                          source='take', score=row.get('score'), basis=row.get('score_basis'))
            # Контакты уже открыты в кабинете моста — мост прочитает их сразу. Остальные, и «без списания» тоже, рекрутер
            # открывает на hh сам: пока не открыты, hh показывает урезанный номер «+7 776 622-» (проба 26.11) — сразу
            # смотреть незачем; первая проверка через hh_base.CONTACTS_FIRST_CHECK или раньше, когда рекрутер вернётся во
            # вкладку iCORE. Открытый под своей учёткой hh номер мост не видит — рекрутер вставит его сам (hh_base_set_phone).
            free = row.get('access') == 'opened'
            queries.hh_task_add(cursor, 'resume', 'contacts', now, priority=hh_base.PRIORITY['contacts'],
                                resume_hash=row['resume_hash'], by=ctx['user_id'],
                                not_before=now if free else now + hh_base.CONTACTS_FIRST_CHECK)
            row = queries.hh_resume_get(cursor, row['id'])
        self._hh_kick()
        return self._hh_base_item(row, None, full=True, refreshing=free)

    def hh_base_check(self, ctx, row_id):
        """«Проверить контакты» (и сам интерфейс, когда рекрутер вернулся во вкладку iCORE): мост перечитывает резюме
        сейчас."""
        if not access.can_take(ctx):
            raise _forbidden('Брать кандидатов в работу могут рекрутеры')
        now = self._now()
        with self._cursor() as cursor:
            row = queries.hh_resume_get(cursor, row_id, lock=True)
            if not row:
                raise HiringError('HIRING_NOT_FOUND', 'Резюме не найдено', 404)
            if row['status'] != 'taking':
                return self._hh_base_item(row, self._hh_known(cursor, [row]).get(row['resume_hash']), full=True)
            if row.get('status_by') != ctx['user_id'] and not access.can_manage(ctx):
                raise _forbidden('Кандидата берёт %s' % (row.get('status_by_name') or 'другой рекрутер'))
            queries.hh_task_add(cursor, 'resume', 'contacts', now, priority=hh_base.PRIORITY['contacts'],
                                resume_hash=row['resume_hash'], by=ctx['user_id'])
            queries.hh_resume_note(cursor, row['id'], None)
            row = queries.hh_resume_get(cursor, row['id'])
        self._hh_kick()
        return self._hh_base_item(row, None, full=True, refreshing=True)

    def hh_base_set_phone(self, ctx, row_id, payload):
        """Номер с hh вручную (владелец 26.11.2026: «в хед хантере указан один номер а в карточки передается другой
        номер»). Мост видит номер, только если контакты открыты в его кабинете hh; открытый рекрутером под своей учёткой —
        нет (там урезанный показ «+7 776 622-»). Поэтому рекрутер вставляет номер с hh сам: у «берут» — карточка «В
        работе» заводится с ним; у взятого, чей номер собран мостом hh/1.4.1–1.5.0 из урезанного показа, — номер в
        карточке заменяется (с записью в ленте)."""
        if not access.can_take(ctx):
            raise _forbidden('Брать кандидатов в работу могут рекрутеры')
        phone = rules.normalize_phone((payload or {}).get('phone'))
        if not phone:
            raise HiringError('HIRING_BAD_PHONE', 'Номер — казахстанский: +7 и 10 цифр, как на hh')
        now = self._now()
        with self._cursor() as cursor:
            row = queries.hh_resume_get(cursor, row_id, lock=True)
            if not row:
                raise HiringError('HIRING_NOT_FOUND', 'Резюме не найдено', 404)
            if row.get('status_by') != ctx['user_id'] and not access.can_manage(ctx):
                raise _forbidden('Кандидата берёт %s' % (row.get('status_by_name') or 'другой рекрутер'))
            if row['status'] == 'taking':
                contacts = {'full_name': row.get('full_name') or '', 'phone': phone, 'email': None}
                self._hh_base_card(cursor, row, contacts, now)
                task = queries.hh_task_open(cursor, 'resume', resume_hash=row['resume_hash'])
                if task and task['reason'] == 'contacts':
                    queries.hh_task_finish(cursor, task['id'], now, 'manual')
            elif row['status'] == 'taken' and row.get('card_id') and row.get('take_outcome') == 'created':
                card = queries.get_card(cursor, row['card_id'], lock=True)
                if not card:
                    raise HiringError('HIRING_NOT_FOUND', 'Карточки нет', 404)
                if card['phone'] != phone:
                    other = queries.open_card_by_phone(cursor, phone)
                    if other and other['id'] != card['id']:
                        raise HiringError('HIRING_PHONE_TAKEN', 'Этот номер уже в карточке №%s' % (
                            other.get('candidate_no') or other['id']), 409)
                    queries.card_set_phone(cursor, card['id'], phone, now)
                    queries.add_touch(cursor, card['id'], rules.TOUCH_SYSTEM, 'hh_base_phone',
                                      'Телефон исправлен по hh: был %s, стал %s' % (rules.pretty_phone(card['phone']),
                                                                                     rules.pretty_phone(phone)),
                                      ctx['user_id'], ctx['name'], now, meta={'before': card['phone'], 'after': phone})
                queries.hh_resume_note(cursor, row['id'], None)
            else:
                raise HiringError('HIRING_BAD_STATUS', 'Номер вставляется, когда кандидата берут в работу', 409)
            row = queries.hh_resume_get(cursor, row['id'])
            known = self._hh_known(cursor, [row]).get(row['resume_hash'])
        return self._hh_base_item(row, known, full=True)

    def hh_base_status(self, ctx, row_id, status):
        """«Не подходит» (rejected), вернуть в список (new) или отменить «Взять в работу» (тоже new). С IC-5 «Не подходит»
        с причиной ставит hh_base_rate; сюда приходит вкладка, открытая до неё, — оценка без причины (quick). Вернули в
        список — оценка снимается, отменили «Взять» — снимается «Подходит», которое поставило само взятие."""
        self._hh_reader(ctx)
        if status not in ('new', 'rejected'):
            raise HiringError('HIRING_BAD_STATUS', 'Такого действия нет')
        now = self._now()
        with self._cursor() as cursor:
            row = queries.hh_resume_get(cursor, row_id, lock=True)
            if not row:
                raise HiringError('HIRING_NOT_FOUND', 'Резюме не найдено', 404)
            if row['status'] == 'taken':
                raise HiringError('HIRING_ALREADY_TAKEN', 'Кандидат уже в воронке — карточку ведут там', 409)
            if row['status'] == 'taking' and row.get('status_by') != ctx['user_id'] and not access.can_manage(ctx):
                raise _forbidden('Кандидата берёт %s' % (row.get('status_by_name') or 'другой рекрутер'))
            self._hh_set_status(cursor, row, status, ctx, now)
            if status == 'rejected' and row.get('rating') != 'unfit':
                queries.hh_resume_rate(cursor, row['id'], 'unfit', now, by=ctx['user_id'], by_name=ctx['name'],
                                          source='quick', score=row.get('score'), basis=row.get('score_basis'))
            elif status == 'new' and (row['status'] == 'rejected' or row.get('rating_source') == 'take'):
                queries.hh_resume_rate(cursor, row['id'], None, now)
            row = queries.hh_resume_get(cursor, row['id'])
            known = self._hh_known(cursor, [row]).get(row['resume_hash'])
        return self._hh_base_item(row, known, full=True)

    @staticmethod
    def _hh_set_status(cursor, row, status, ctx, now):
        """Новый статус строки; уходит из «берут» — ожидание контактов на hh снимается. Вернул в список человек — бот
        этого кандидата больше не отсеивает (решение человека важнее порога)."""
        queries.hh_resume_status(cursor, row['id'], status, now, by=ctx['user_id'], by_name=ctx['name'],
                                 keep=status == 'new')
        if row['status'] == 'taking':
            task = queries.hh_task_open(cursor, 'resume', resume_hash=row['resume_hash'])
            if task and task['reason'] == 'contacts':
                queries.hh_task_finish(cursor, task['id'], now, 'cancelled')

    def hh_base_keep(self, ctx, row_id):
        """«Вернуть в список» из «Отсеяно» (владелец 02.12.2026: бот «отсекал заведомо не подходящие карточки»; если он
        ошибся — кандидата возвращает рекрутер): кандидат снова в «Новых», бот его больше не отсеивает."""
        self._hh_reader(ctx)
        with self._cursor() as cursor:
            row = queries.hh_resume_get(cursor, row_id, lock=True)
            if not row:
                raise HiringError('HIRING_NOT_FOUND', 'Резюме не найдено', 404)
            if row['status'] != 'new':
                raise HiringError('HIRING_BAD_STATUS', 'Кандидат уже не в списке «Новые»', 409)
            queries.hh_resume_keep(cursor, row['id'])
            row = queries.hh_resume_get(cursor, row['id'])
            known = self._hh_known(cursor, [row]).get(row['resume_hash'])
        if row.get('score') is None:
            # Вернулся без балла (hh обновил резюме, балл сброшен) — ставим сразу, а не через 5 минут сторожем.
            self._spawn(self.hh_base_score_pending)
        return self._hh_base_item(row, known, full=True)

    # ─── Оценка рекрутера и дообучение балла (задача IC-5, 01.12.2026) ───────

    def hh_base_rate(self, ctx, row_id, payload):
        """«Подходит» / «Не подходит» с причиной (задача IC-5: «Добавить возможность оценки каждого отобранного резюме…
        Не подходит — с обязательным полем для указания причины отклонения»; владелец 01.12.2026: «лайк и дизлайк с
        описанием»). «Не подходит» уводит кандидата в «Не подошли» (у «берут» — снимает ожидание контактов); «Подходит»
        оставляет его на месте, у отклонённого — возвращает в список; пустая оценка снимает отметку, отклонённый
        возвращается в список. У взятого в работу оценка — «Подходит», дописать к ней можно только комментарий. Оценки
        копятся по вакансии — по ним бот уточняет критерии отбора (hh_base_learn)."""
        self._hh_reader(ctx)
        now = self._now()
        with self._cursor() as cursor:
            row = queries.hh_resume_get(cursor, row_id, lock=True)
            if not row:
                raise HiringError('HIRING_NOT_FOUND', 'Резюме не найдено', 404)
            # Причины — этой вакансии: свои у неё и общие (владелец 03.12.2026: «каждой вакансии свои»).
            try:
                feedback = hh_base.clean_feedback(payload, self._hh_reasons(cursor, row['hh_vacancy_id']))
            except hh_base.FeedbackError as exc:
                raise HiringError('HIRING_HH_BAD_FEEDBACK', str(exc))
            rating = feedback['rating']
            if row['status'] == 'taking' and row.get('status_by') != ctx['user_id'] and not access.can_manage(ctx):
                raise _forbidden('Кандидата берёт %s' % (row.get('status_by_name') or 'другой рекрутер'))
            # Взятого ведут в воронке — у него только «Подходит» (дописать комментарий). У «берут» можно «Не подходит» (как
            # прежде: ожидание контактов снимается), а снять «Подходит» — только вместе с «Отменить».
            if (row['status'] == 'taken' and rating != 'fit') or (row['status'] == 'taking' and rating is None):
                raise HiringError('HIRING_ALREADY_TAKEN', 'Кандидата уже взяли в работу — его ведут в воронке', 409)
            if rating == 'unfit':
                if row['status'] in ('new', 'taking'):
                    self._hh_set_status(cursor, row, 'rejected', ctx, now)
                source = 'reject'
            elif rating == 'fit':
                if row['status'] == 'rejected':
                    self._hh_set_status(cursor, row, 'new', ctx, now)
                # Комментарий к «Подходит», которое поставило взятие в работу, — та же оценка, а не новый «лайк».
                source = 'take' if row['status'] in ('taking', 'taken') and row.get('rating_source') == 'take' else 'like'
            else:
                source = None
                if row['status'] == 'rejected':
                    self._hh_set_status(cursor, row, 'new', ctx, now)
            queries.hh_resume_rate(cursor, row['id'], rating, now, reasons=feedback['reasons'],
                                      comment=feedback['comment'], by=ctx['user_id'], by_name=ctx['name'], source=source,
                                      score=row.get('score'), basis=row.get('score_basis'))
            row = queries.hh_resume_get(cursor, row['id'])
            known = self._hh_known(cursor, [row]).get(row['resume_hash'])
        return self._hh_base_item(row, known, full=True)

    def hh_base_stats(self, ctx, hh_vacancy_id, days=30):
        """Статистика вакансии (задача IC-5: «кол-во отобранных, оценённых, подходящих и неподходящих резюме, %
        релевантности, динамика показателя и основные причины отклонения») — по резюме, найденным за период: найдено,
        отобрано ботом (балл от hh_base.SELECTED_MIN), оценено рекрутерами, подошли и не подошли, релевантность отбора —
        подошли ÷ оценено среди отобранных (цель hh_base.RELEVANCE_TARGET), её ход по дням поиска; ниже порога —
        оценено и «Подходит» (их бот недооценил); причины «Не подходит»; уточнения, которым бот научился, и их история."""
        self._hh_reader(ctx)
        key = self._hh_vacancy_key(hh_vacancy_id)
        days = _int(days)
        if days not in self.HH_STATS_PERIODS:
            days = 30
        now = self._now()
        since = (now - timedelta(days=days - 1)).replace(hour=0, minute=0, second=0, microsecond=0) if days else None
        with self._cursor() as cursor:
            search = queries.hh_search_get(cursor, key) or {}
            raw = queries.hh_feedback_stats(cursor, key, since, hh_base.SELECTED_MIN)
            history = queries.hh_lessons_log(cursor, key, since)
            rated_total, _fit_total = queries.hh_feedback_total(cursor, key)
            # Подписи — из причин этой вакансии: свои у неё и общие (переименованная подписывает и старые оценки).
            catalog = self._hh_reasons(cursor, key, search=search)
            labels = hh_base.catalog_labels(catalog)
            personal = {item['code'] for item in catalog if item['personal']}
            screen_counts = queries.hh_screen_counts(cursor, key)
        series, step = hh_base.stats_series(raw['days'], since.date() if since else None, now.date())
        totals = {name: sum(int(row[name] or 0) for row in raw['days'])
                  for name in ('found', 'selected', 'rated', 'fit', 'low_rated', 'low_fit')}
        meta = search.get('lessons_meta') or {}
        learning_at = search.get('learning_at')
        # personal — причина о личном (возраст, пол): видна здесь, но бот на ней не учится.
        reasons = [{'code': row['reason'], 'label': labels.get(row['reason'], row['reason']),
                    'count': int(row['count']), 'selected': int(row['selected']), 'personal': row['reason'] in personal}
                   for row in raw['reasons']]
        return {
            'days': days, 'step': step, 'threshold': hh_base.SELECTED_MIN, 'target': hh_base.RELEVANCE_TARGET,
            'found': totals['found'], 'selected': totals['selected'], 'rated': totals['rated'], 'fit': totals['fit'],
            'unfit': totals['rated'] - totals['fit'], 'relevance': hh_base.relevance(totals['fit'], totals['rated']),
            'low_rated': totals['low_rated'], 'low_fit': totals['low_fit'],
            'series': [{'day': bucket['day'], 'days': bucket['days'], 'selected': bucket['selected'],
                        'rated': bucket['rated'], 'fit': bucket['fit'], 'unfit': bucket['rated'] - bucket['fit'],
                        'relevance': bucket['relevance']} for bucket in series],
            'reasons': reasons, 'worded': raw['worded'], 'unexplained': raw['unexplained'],
            'lessons': search.get('lessons') or [], 'lessons_version': search.get('lessons_version') or 0,
            'lessons_at': search.get('lessons_at'), 'lessons_note': meta.get('note'), 'lessons_rated': meta.get('rated'),
            'learn_error': meta.get('error'),
            'learning': bool(learning_at and now - learning_at < hh_base.LEARN_STALE),
            'history': [{'version': row['version'], 'kind': row['kind'], 'count': row['count'], 'at': row['created_at'],
                         'by': row.get('created_by_name'), 'note': (row.get('meta') or {}).get('note'),
                         'removed': (row.get('meta') or {}).get('removed')} for row in history],
            'rated_total': rated_total, 'learn_min': hh_base.LEARN_MIN, 'learn_manual_min': self.HH_LEARN_MANUAL_MIN,
            'can_manage': access.can_manage(ctx),
            # Отсев «Новых» сейчас (владелец 02.12.2026): сколько не прошли фильтры, сколько бот отсеял по порогу,
            # сколько кандидатов рекрутеры вернули в список (и сколько из них потом подошли); порог и на чём он выведен
            # (calibration — без него порога нет: оценок мало или низкий балл ещё не надёжен).
            'screening': dict(screen_counts, floor=search.get('screen_floor'),
                              auto=search.get('auto_screen') is not False, calibration=search.get('screen_meta') or None, has_filters=bool(search.get('filters')),
                              min_below=hh_base.FLOOR_MIN_BELOW, max_fit=int(hh_base.FLOOR_MAX_FIT * 100)),
        }

    def hh_base_learn_now(self, ctx, hh_vacancy_id, days=30):
        """«Обновить сейчас» (руководитель рекрутинга): уточнить критерии по оценкам, не дожидаясь сторожа. → статистика."""
        if not access.can_manage(ctx):
            raise _forbidden('Критерии отбора обновляет руководитель рекрутинга')
        key = self._hh_vacancy_key(hh_vacancy_id)
        with self._cursor() as cursor:
            search = queries.hh_search_get(cursor, key)
            rated_total, _fit = queries.hh_feedback_total(cursor, key)
        if not search or not search.get('portrait'):
            raise HiringError('HIRING_HH_SEARCH_OFF', 'Сначала опишите портрет сотрудника — бот уточняет его', 409)
        if rated_total < self.HH_LEARN_MANUAL_MIN:
            raise HiringError('HIRING_HH_FEW_RATINGS', 'Отметок пока %d — нужно хотя бы %d, чтобы было из чего выводить правила'
                              % (rated_total, self.HH_LEARN_MANUAL_MIN), 409)
        result = self.hh_base_learn(key, kind='manual', ctx=ctx)
        if result.get('busy'):
            raise HiringError('HIRING_HH_LEARNING', 'Бот уже обновляет критерии — через минуту всё будет', 409)
        if not result.get('ok'):
            raise HiringError('HIRING_HH_AI', result.get('error') or 'ИИ сейчас недоступен, попробуйте ещё раз', 502)
        return self.hh_base_stats(ctx, key, days)

    def hh_lessons_remove(self, ctx, hh_vacancy_id, payload):
        """Руководитель убирает уточнение («так не надо»): оно уходит из запроса балла и в список убранных — ИИ его больше
        не предложит; верх «Новых» оценивается заново. {"text": "…", "days": 30} → статистика."""
        if not access.can_manage(ctx):
            raise _forbidden('Критерии отбора правит руководитель рекрутинга')
        key = self._hh_vacancy_key(hh_vacancy_id)
        payload = payload if isinstance(payload, dict) else {}
        text = str(payload.get('text') or '').strip()
        if not text:
            raise HiringError('HIRING_HH_BAD_LESSON', 'Не указано, какое уточнение убрать')
        now = self._now()
        with self._cursor() as cursor:
            search = queries.hh_search_get(cursor, key, lock=True)
            if not search:
                raise HiringError('HIRING_NOT_FOUND', 'Такой вакансии hh нет', 404)
            kept, removed = hh_base.without_lesson(search.get('lessons') or [], text)
            if removed is None:
                raise HiringError('HIRING_NOT_FOUND', 'Этого уточнения уже нет — обновите страницу', 404)
            blocked = list(search.get('lessons_blocked') or []) + [
                {'kind': removed['kind'], 'text': removed['text'], 'by': ctx['name'], 'at': now.isoformat(timespec='minutes')}]
            meta = dict(search.get('lessons_meta') or {}, edited_by=ctx['name'], edited_at=now.isoformat(timespec='minutes'))
            version = queries.hh_search_lessons_save(cursor, key, kept, search.get('lessons_at') or now, meta=meta,
                                                     blocked=blocked[-50:], release=False)
            queries.hh_lessons_log_add(cursor, key, version, 'edit', kept, {'removed': removed['text']}, now,
                                       by=ctx['user_id'], by_name=ctx['name'])
            marked = queries.hh_resumes_mark_rescore(cursor, key, hh_base.RESCORE_MIN, hh_base.RESCORE_TOP)
        if marked:
            self._spawn(self.hh_base_score_pending)
        return self.hh_base_stats(ctx, key, payload.get('days'))

    def hh_base_learn(self, hh_vacancy_id, *, kind='auto', ctx=None, learn_fn=None):
        """Дообучение вакансии (задача IC-5: «на основании обратной связи автоматически корректировать критерии отбора»):
        ИИ сравнивает оценки рекрутеров со своими баллами и пишет уточнения к портрету — только профессиональные; новые
        уточнения идут в запрос балла, верх «Новых» оценивается заново. Вакансию учит один процесс; ИИ не ответил —
        ошибка в lessons_meta, сторож попробует не раньше hh_base.LEARN_GAP. Запросы к базе — короткими транзакциями,
        ИИ — вне их. → {ok, version, lessons, note, rescore} или {ok: False, error[, busy]}."""
        learner = learn_fn or self._hh_learner or hh_ai.learn_lessons
        key = int(hh_vacancy_id)
        now = self._now()
        with self._cursor() as cursor:
            search = queries.hh_search_learning_claim(cursor, key, now, now - hh_base.LEARN_STALE)
        if search is None:
            return {'ok': False, 'busy': True, 'error': 'Бот уже обновляет критерии этой вакансии'}
        try:
            with self._cursor() as cursor:
                rows = queries.hh_feedback_examples(cursor, key, hh_base.LEARN_RECENT)
                rated_total, fit_total = queries.hh_feedback_total(cursor, key)
                # Причины — названиями этой вакансии (свои и общие): переименованную ИИ читает по-новому.
                catalog = self._hh_reasons(cursor, key, search=search)
                labels = hh_base.catalog_labels(catalog)
            # Только профессиональное (задача IC-5): отказ только по причине о личном (возраст, пол — владелец 03.12.2026
            # разрешил такие причины) в примеры не идёт, у остальных такие причины снимаются.
            fetched = len(rows)
            rows = hh_base.learning_rows(rows, {item['code'] for item in catalog if item['personal']})
            personal_cut = len(rows) < fetched
            # Только прошедшие фильтры руководителя (владелец 02.12.2026): отказ, который объясняет фильтр (возраст вне
            # диапазона), — не профессиональная закономерность, и бот не должен выводить из него правило.
            filters = search.get('filters') or {}
            if filters:
                rows = [row for row in rows if not hh_base.screen_reason(row.get('snippet'), filters)]
            if (filters or personal_cut) and len(rows) < hh_base.LEARN_MIN:
                # Учиться по двум-трём примерам — переписать уточнения наугад: ждём, пока наберётся LEARN_MIN оценённых
                # с профессиональной причиной под фильтры (сторож попробует снова не раньше hh_base.LEARN_GAP).
                raise hh_ai.HhAiError(
                    ('Оценённых кандидатов, подходящих под фильтры поиска, пока %d' if filters else
                     'Оценённых кандидатов без отказа только по личной причине (возраст, пол) пока %d')
                    % len(rows) + ' — бот начнёт уточнять отбор, когда их будет хотя бы %d' % hh_base.LEARN_MIN, 400)
            examples = hh_base.pick_examples(rows)
            lessons, note, meta = learner(search.get('vacancy_name'), search.get('portrait'), examples,
                                          search.get('lessons') or [], search.get('lessons_blocked') or [],
                                          labels=labels)
        except hh_ai.HhAiError as exc:
            with self._cursor() as cursor:
                queries.hh_search_learning_failed(cursor, key, self._now(), str(exc))
            log.warning('Воронка найма: уточнения отбора вакансии hh %s не обновлены — %s', key, exc)
            return {'ok': False, 'error': str(exc)}
        except Exception:  # noqa: BLE001 — вакансию не держать занятой из-за сбоя кода
            log.exception('Воронка найма: дообучение вакансии hh %s упало', key)
            with self._cursor() as cursor:
                queries.hh_search_learning_failed(cursor, key, self._now(), 'внутренняя ошибка')
            return {'ok': False, 'error': 'Не получилось обновить критерии — ошибка записана в журнал'}
        info = {'kind': kind, 'note': note, 'rated': rated_total, 'fit': fit_total, 'unfit': rated_total - fit_total,
                'examples': len(examples), 'model': (meta or {}).get('model'), 'ms': (meta or {}).get('ms'),
                'tokens_in': (meta or {}).get('tokens_in'), 'tokens_out': (meta or {}).get('tokens_out')}
        saved_at = self._now()
        with self._cursor() as cursor:
            fresh = queries.hh_search_get(cursor, key, lock=True) or {}
            # Руководитель мог убрать уточнение, пока ИИ думал: убранное не возвращается.
            lessons = hh_base.clean_lessons(lessons, fresh.get('lessons_blocked') or [])
            before = [(item.get('kind'), item.get('text')) for item in fresh.get('lessons') or []]
            changed = [(item['kind'], item['text']) for item in lessons] != before
            # Уточнения — по оценкам на момент чтения (now — взяли вакансию): оценки, пришедшие, пока ИИ думал, — новые.
            version = queries.hh_search_lessons_save(cursor, key, lessons, now, meta=info, bump=changed)
            marked = 0
            if changed:
                queries.hh_lessons_log_add(cursor, key, version, kind, lessons, info, saved_at,
                                           by=(ctx or {}).get('user_id'), by_name=(ctx or {}).get('name'))
                marked = queries.hh_resumes_mark_rescore(cursor, key, hh_base.RESCORE_MIN, hh_base.RESCORE_TOP)
        log.info('Воронка найма: уточнения отбора вакансии hh %s — %d (по %d оценкам, %s)%s', key, len(lessons), rated_total,
                 kind, ', заново оценим %d' % marked if marked else ', без изменений' if not changed else '')
        if marked:
            self._spawn(self.hh_base_score_pending)
        return {'ok': True, 'version': version, 'lessons': lessons, 'note': note, 'rescore': marked, 'changed': changed}

    def hh_base_learn_due(self):
        """Сторож дообучения (раз в 5 минут, своим потоком): решения до IC-5 и из старых вкладок — оценками; вакансии с
        включённым поиском, где набрались новые оценки, — учить (hh_base.learn_due). → сколько вакансий обучено."""
        if not self._hh_learn_lock.acquire(blocking=False):
            return 0
        try:
            now = self._now()
            with self._cursor() as cursor:
                filled = queries.hh_feedback_backfill(cursor)
                counts = queries.hh_feedback_counts(cursor)
            if filled:
                log.info('Воронка найма: решения по базе hh без оценки — оценками: %d', filled)
            learned = 0
            for row in counts:
                meta = row.get('lessons_meta') or {}
                try:
                    failed_at = _parse_moment(meta.get('failed_at')) if meta.get('error') else None
                except HiringError:
                    failed_at = None
                if hh_base.learn_due(int(row['rated_total']), int(row['rated_new']), row.get('lessons_at'), failed_at, now):
                    learned += 1 if self.hh_base_learn(row['hh_vacancy_id']).get('ok') else 0
            return learned
        finally:
            self._hh_learn_lock.release()

    def hh_base_sweep(self):
        """Сторож моста (раз в 5 минут): резюме без балла — балл ИИ своим потоком (ИИ отвечает до минуты, задачи
        планировщика ждать его не должны); вакансии, где набрались оценки рекрутеров, — дообучение (IC-5), тоже своим
        потоком; отсев «Новых» — порог из свежих оценок и фильтры (владелец 02.12.2026)."""
        self._spawn(self.hh_base_score_pending)
        self._spawn(self.hh_base_learn_due)
        self._spawn(self.hh_base_screen)

    def hh_base_screen(self, hh_vacancy_id=None):
        """Отсев «Новых» (владелец 02.12.2026: «сам выводил закономерность и отсекал заведомо не подходящие карточки что
        бы рекрутерам не приходилось постоянно вручную чистить»): у каждой вакансии (или у названной) — порог балла
        заново из оценок рекрутеров и каждая строка «Новых» по нему. Фильтры поиска карточек не прячут — только задают,
        чьи оценки учитывать. → сколько строк поменялось."""
        now = self._now()
        with self._cursor() as cursor:
            keys = ([int(hh_vacancy_id)] if hh_vacancy_id is not None
                    else [row['hh_vacancy_id'] for row in queries.hh_search_list(cursor)])
        changed = 0
        for key in keys:
            try:
                changed += self._hh_screen_vacancy(key, now)
            except Exception:  # noqa: BLE001 — одна вакансия не держит отсев остальных
                log.exception('Воронка найма: отсев «Новых» вакансии hh %s упал', key)
        return changed

    def _hh_screen_vacancy(self, hh_vacancy_id, now, *, calibrate=True):
        """Отсев «Новых» одной вакансии (hh_base.screen_state). calibrate — заново вывести порог из оценок рекрутеров среди
        прошедших фильтры (сторож, смена фильтров); иначе — уже выведенный (новые баллы). Бот отсеивает сам, только у
        вакансии с фильтрами поиска и пока руководитель не выключил это (auto_screen). Вакансию отсеивает один процесс за
        раз: занято — проход пропускается. Меняются только строки, чей отсев изменился. → сколько строк поменялось.

        Двумя короткими транзакциями: строки резюме (занятые кем-то — пропустить, SKIP LOCKED), потом порог в строку
        поиска. Держать одно и ждать другое нельзя: приём выдачи моста запирает строки резюме, потом поиск, дообучение —
        наоборот, и встречное ожидание — дедлок (алерт PostgresDeadlocks)."""
        saving = None
        with self._cursor() as cursor:
            if not queries.hh_screen_lock(cursor, hh_vacancy_id):
                return 0
            search = queries.hh_search_get(cursor, hh_vacancy_id)
            if not search:
                return 0
            filters = search.get('filters') or {}
            # Порог — только у вакансии с фильтрами (владелец 02.12.2026: «ии давала скоринг уже по карточкам которые
            # вышли с этого фильтра»): без них в оценках смешаны отказы «по возрасту», и порог по всем оценкам прятал бы
            # хороших — на проде 02.12 без фильтров порог 50 убрал бы 359 «Новых» из 373, с фильтром 16–26 лет — порог 30.
            auto = search.get('auto_screen') is not False and bool(filters)
            floor = search.get('screen_floor') if auto else None
            if calibrate:
                calibration, meta = {}, {}
                if filters:
                    rated = [row for row in queries.hh_rated_for_floor(cursor, hh_vacancy_id)
                             if not hh_base.screen_reason(row.get('snippet'), filters)]
                    calibration = hh_base.screen_floor(rated)
                    meta = hh_base.floor_meta(calibration)
                floor = calibration.get('floor') if auto else None
                if floor != search.get('screen_floor') or meta != (search.get('screen_meta') or {}):
                    saving = (floor, meta, calibration, search.get('screen_floor'))
            changes = []
            for row in queries.hh_screen_rows(cursor, hh_vacancy_id):
                kind, note = hh_base.screen_state(row, floor)
                if kind != row.get('screened') or note != row.get('screen_note'):
                    changes.append((row['id'], kind, note))
            changed = queries.hh_screen_apply(cursor, changes, now)
        if saving:
            with self._cursor() as cursor:
                queries.hh_search_floor_save(cursor, hh_vacancy_id, saving[0], saving[1])
            if saving[0] != saving[3]:
                log.info('Воронка найма: порог отсева вакансии hh %s — %s (ниже оценено %s, подошли %s)',
                         hh_vacancy_id, saving[0], saving[2].get('below'), saving[2].get('fit'))
        return changed

    def hh_base_score_pending(self, limit=None, score_fn=None):
        """Балл ИИ найденным резюме по портрету вакансии (владелец 25.11.2026: «чтобы ИИ могла по портрету сотрудника
        определять и давать скорбалл кандидату»). Пачками по hh_ai.BATCH; ИИ недоступен — до следующего раза (сторож
        раз в 5 минут и каждый приход новых резюме). Не больше HH_SCORE_PER_DAY резюме за сутки. → сколько оценено."""
        if not self._hh_score_lock.acquire(blocking=False):
            return None
        scorer = score_fn or self._hh_scorer or hh_ai.score_candidates
        vacancies = set()
        try:
            limit = limit or self.HH_SCORE_PER_RUN
            scored = 0
            while scored < limit:
                now = self._now()
                with self._cursor() as cursor:
                    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
                    cursor.execute("SELECT COUNT(*) FROM hiring_hh_resumes WHERE scored_at >= %s", (midnight,))
                    if int(cursor.fetchone()[0]) >= self.HH_SCORE_PER_DAY:
                        log.warning('Воронка найма: балл ИИ базы hh — дневной предел %d исчерпан', self.HH_SCORE_PER_DAY)
                        break
                    # Оценка заново после новых уточнений — своим пределом: новые резюме без балла не остаются.
                    rescore = queries.hh_rescored_since(cursor, midnight) < self.HH_RESCORE_PER_DAY
                    # Взять на оценку — с отметкой: другие копии портала (в облаке их несколько) эти строки пропустят.
                    rows = queries.hh_resumes_claim_for_score(cursor, hh_ai.BATCH * 3, now, now - self.HH_SCORE_CLAIM,
                                                              rescore=rescore)
                if not rows:
                    break
                # Пачки — по одной вакансии (портрет в запросе один на пачку), не больше hh_ai.BATCH.
                batches = []
                for row in rows:
                    if (batches and batches[-1][0]['hh_vacancy_id'] == row['hh_vacancy_id']
                            and len(batches[-1]) < hh_ai.BATCH):
                        batches[-1].append(row)
                    else:
                        batches.append([row])
                for number, batch in enumerate(batches):
                    candidates = [(str(row['id']), hh_base.candidate_text(row['snippet'], row['resume'])) for row in batch]
                    try:
                        # Уточнения рекрутеров к портрету (IC-5) — следом за ним, одни на пачку: она из одной вакансии.
                        results, meta = scorer(batch[0]['vacancy_name'], batch[0]['portrait'], candidates,
                                               lessons=batch[0].get('lessons') or [])
                    except hh_ai.HhAiError as exc:
                        with self._cursor() as cursor:
                            queries.hh_resume_score_failed(cursor, [row['id'] for row in batch], str(exc))
                            queries.hh_resume_score_release(
                                cursor, [row['id'] for later in batches[number + 1:] for row in later])
                        log.warning('Воронка найма: балл ИИ базы hh не поставлен — %s', exc)
                        return scored
                    now = self._now()
                    with self._cursor() as cursor:
                        missed = []
                        for row in batch:
                            result = results.get(str(row['id']))
                            if not result:
                                missed.append(row['id'])
                                continue
                            # lv — номер уточнений, с которыми поставлен балл; again — оценка заново после их смены.
                            data = dict(result, model=meta.get('model'), ms=meta.get('ms'), batch=len(batch),
                                        tokens_in=meta.get('tokens_in'), tokens_out=meta.get('tokens_out'),
                                        lv=int(row.get('lessons_version') or 0), again=bool(row.get('again')))
                            queries.hh_resume_scored(cursor, row['id'], result['score'],
                                                     'full' if row['resume'] else 'snippet', data, now)
                            vacancies.add(row['hh_vacancy_id'])
                        if missed:
                            queries.hh_resume_score_failed(cursor, missed, 'ИИ не ответил по кандидату')
                    scored += len(batch)
            return scored
        finally:
            self._hh_score_lock.release()
            # Новые баллы — отсев по порогу бота сразу, не дожидаясь сторожа (порог — уже выведенный).
            for key in sorted(vacancies):
                try:
                    self._hh_screen_vacancy(key, self._now(), calibrate=False)
                except Exception:  # noqa: BLE001
                    log.exception('Воронка найма: отсев «Новых» вакансии hh %s после балла упал', key)

    # ─── Работа с карточкой ──────────────────────────────────────────────────

    def take(self, ctx, card_id):
        """«Взять в работу» (ТЗ 7.1): закрепление мгновенное, второй получает «Уже в работе»."""
        if not access.can_take(ctx):
            raise _forbidden('Брать карточки в работу могут рекрутеры')
        now = self._now()
        with self._cursor() as cursor:
            card = queries.get_card(cursor, card_id)
            if not card or card['is_closed'] or card['stage'] not in rules.POOL_STAGES:
                if card and card.get('recruiter_id'):
                    raise HiringError('HIRING_ALREADY_TAKEN', 'Уже в работе', 409)
                raise HiringError('HIRING_NOT_IN_POOL', 'Карточка не в общем пуле', 409)
            taken = queries.claim_card(cursor, card_id, ctx['user_id'], now)
            if not taken:
                raise HiringError('HIRING_ALREADY_TAKEN', 'Уже в работе', 409)
            queries.add_stage(cursor, card_id, rules.IN_WORK, None, ctx['user_id'], ctx['name'], now)
            queries.add_assignment(cursor, card_id, ctx['user_id'], 'take', ctx['user_id'], ctx['name'], now)
            queries.mark_card_seen(cursor, ctx['user_id'], card_id, now)
            return queries.get_card(cursor, card_id)

    def touch(self, ctx, card_id, payload):
        """Касание (ТЗ 5.4, 6.1): звонок, WhatsApp, комментарий; подстатус — сам.

        Звонок без результата — «Позвонить» нажато, исход ждём из телефонии (владелец 30.10.2026:
        исход подтягивается сам, рекрутер дописывает недостающее): подстатус и серия недозвонов
        меняются, когда исход придёт (on_binotel_call) или его поставят руками (edit_touch)."""
        payload = payload or {}
        kind = str(payload.get('kind') or '').strip()
        if kind not in rules.HUMAN_TOUCHES:
            raise HiringError('HIRING_BAD_TOUCH', 'Касание бывает звонком, сообщением в WhatsApp или комментарием')
        result = str(payload.get('result') or '').strip() or None
        if kind == rules.TOUCH_CALL and result is not None and result not in rules.CALL_RESULT_CODES:
            raise HiringError('HIRING_BAD_CALL_RESULT', 'Результат звонка — дозвон или недозвон')
        body = _text(payload.get('body'), 4000)
        if kind == rules.TOUCH_COMMENT and not body:
            raise HiringError('HIRING_EMPTY_COMMENT', 'Комментарий пустой')
        next_contact_at = _parse_moment(payload.get('next_contact_at'), 'дату следующего контакта')
        now = self._now()
        with self._cursor() as cursor:
            card = self._load_visible(cursor, ctx, card_id, lock=True)
            if not self.involved(ctx, card):
                raise _forbidden(READ_ONLY_MESSAGE)
            if card['is_closed'] and kind != rules.TOUCH_COMMENT:
                raise HiringError('HIRING_CLOSED', 'Карточка завершена — только комментарий', 409)
            if card['stage'] in rules.POOL_STAGES and not access.is_lead(ctx):
                raise HiringError('HIRING_NOT_TAKEN', 'Сначала возьмите карточку в работу', 409)
            if kind != rules.TOUCH_COMMENT and not self._is_owner_or_lead(ctx, card):
                raise _forbidden('Звонки и переписку фиксирует закреплённый рекрутер')
            queries.add_touch(cursor, card_id, kind, result, body, ctx['user_id'], ctx['name'], now,
                              duration_sec=_int(payload.get('duration_sec')))
            fields = {'last_touch_at': now, 'updated_at': now}
            if next_contact_at is not None:
                fields['next_contact_at'] = next_contact_at
                fields['next_contact_notified'] = None
            if card['stage'] == rules.IN_WORK:
                if kind == rules.TOUCH_CALL and result:
                    fields['substage'] = rules.call_substage(card.get('substage'), result == 'dial')
                    fields['no_answer_streak'] = 0 if result == 'dial' else int(card['no_answer_streak'] or 0) + 1
                elif kind == rules.TOUCH_WHATSAPP:
                    # Наше сообщение — ещё не ответ (владелец 09.11.2026: «Недозвон / не ответил» — не ответил ни
                    # на звонок, ни на WhatsApp): статус снимает ответ кандидата (_wa_candidate_answered). «Думает»
                    # остаётся: решение за кандидатом.
                    fields['substage'] = rules.our_message_substage(card.get('substage'))
            queries.update_card(cursor, card_id, **fields)
            if card['stage'] == rules.NO_RESPONSE and kind == rules.TOUCH_CALL and result == 'dial':
                self._back_to_work(cursor, card, 'dial', 'Дозвонились', now)
            return queries.get_card(cursor, card_id)

    def edit_touch(self, ctx, card_id, touch_id, payload):
        """Дописать касание (владелец 30.10.2026): комментарий и следующий контакт к звонку; у звонка,
        который телефония не увидела (рекрутер не на линии), — исход руками. Исход, пришедший из
        телефонии, не переписывается."""
        payload = payload or {}
        now = self._now()
        with self._cursor() as cursor:
            card = self._load_visible(cursor, ctx, card_id, lock=True)
            touch = queries.get_touch(cursor, touch_id)
            if not touch or int(touch['card_id']) != int(card_id):
                raise HiringError('HIRING_NOT_FOUND', 'Касание не найдено', 404)
            if not self._is_owner_or_lead(ctx, card):
                raise _forbidden('Касания дописывает закреплённый рекрутер')
            fields = {}
            card_fields = {'updated_at': now}
            if 'body' in payload:
                fields['body'] = _text(payload.get('body'), 4000)
            if 'next_contact_at' in payload:
                card_fields['next_contact_at'] = _parse_moment(payload.get('next_contact_at'), 'дату следующего контакта')
                card_fields['next_contact_notified'] = None
            result = str(payload.get('result') or '').strip() or None
            if result is not None:
                if touch['kind'] != rules.TOUCH_CALL:
                    raise HiringError('HIRING_BAD_TOUCH', 'Исход бывает только у звонка')
                if result not in rules.CALL_RESULT_CODES:
                    raise HiringError('HIRING_BAD_CALL_RESULT', 'Результат звонка — дозвон или недозвон')
                if touch.get('call_id'):
                    raise HiringError('HIRING_TOUCH_FROM_PBX', 'Исход этого звонка пришёл из телефонии — его не переписать', 409)
                fields['result'] = result
                if card['stage'] == rules.IN_WORK and not card['is_closed']:
                    card_fields['substage'] = rules.call_substage(card.get('substage'), result == 'dial')
                    card_fields['no_answer_streak'] = 0 if result == 'dial' else int(card['no_answer_streak'] or 0) + 1
            if fields:
                queries.update_touch(cursor, touch_id, **fields)
            queries.update_card(cursor, card_id, **card_fields)
            if card['stage'] == rules.NO_RESPONSE and not card['is_closed'] and result == 'dial':
                self._back_to_work(cursor, card, 'dial', 'Дозвонились', now)
            return queries.get_card(cursor, card_id)

    def set_substage(self, ctx, card_id, substage):
        """Подстатус рукой рекрутера — кнопки цепочки карточки (схема владельца 04.12.2026).

        «В работе»: «Дозвон», «Переписка в WhatsApp», «Недозвон / не ответил» — кандидату звонили или писали мимо
        портала (со звонка с линии и из окна «Чаты» статус ставится сам). Отметка — строка ленты: «Недозвон» — попытка
        связаться, с неё идёт срок до «Не отвечает звонок/чат»; остальные — ответ кандидата.
        «Приглашен в офис»: «Пришел» — собеседование состоялось (строка hiring_interviews, по ней отчёты считают
        проведённые собеседования); любой другой подстатус снимает «Пришел», поставленный по ошибке.
        «Приглашен в офис» и «Собеседование онлайн»: «Думает» (владелец 07.12.2026: «после собеседования, потому что
        оператор обдумывает решение после собеса») — после итога собеседования; снятая отметка возвращает «Пришел» /
        «Проведено» (_thinking)."""
        now = self._now()
        with self._cursor() as cursor:
            card = self._load_visible(cursor, ctx, card_id, lock=True)
            if not self._is_owner_or_lead(ctx, card):
                raise _forbidden()
            stage = card['stage']
            if stage not in (rules.IN_WORK,) + rules.THINKING_STAGES or not rules.substage_allowed(stage, substage):
                raise HiringError('HIRING_BAD_SUBSTAGE', 'Такого подстатуса у этапа нет')
            if card['is_closed']:
                raise HiringError('HIRING_CLOSED', 'Карточка завершена', 409)
            if substage == card.get('substage'):
                return card
            fields = {'substage': substage, 'updated_at': now}
            if stage in rules.THINKING_STAGES and rules.THINKING in (substage, card.get('substage')):
                fields.update(self._thinking(cursor, ctx, card, substage, now))
            elif stage == rules.ONLINE_INTERVIEW:
                # Остальное у собеседования онлайн отмечает сам ход дела: «Ожидается» — приглашение и перенос времени,
                # «Проведено» — записанный итог.
                raise HiringError('HIRING_BAD_SUBSTAGE', 'Собеседование онлайн отмечается проведённым записью итога', 409)
            elif stage == rules.IN_WORK:
                if substage:
                    queries.add_touch(cursor, card_id, rules.TOUCH_SYSTEM, rules.TOUCH_MARKS[substage],
                                      'Отмечено: %s' % rules.SUBSTAGE_LABELS[rules.IN_WORK][substage],
                                      ctx['user_id'], ctx['name'], now, meta={'substage': substage})
                    fields['last_touch_at'] = now
                    fields['no_answer_streak'] = int(card['no_answer_streak'] or 0) + 1 if substage == 'no_answer' else 0
            elif substage == 'came':
                fields.update(self._interview_held(cursor, ctx, card, rules.INTERVIEW_OFFICE, now))
                queries.add_touch(cursor, card_id, rules.TOUCH_SYSTEM, rules.TOUCH_CAME, 'Пришёл на собеседование в офис',
                                  ctx['user_id'], ctx['name'], now)
            elif card.get('substage') == 'came':
                fields.update(self._interview_undone(cursor, card))
                queries.add_touch(cursor, card_id, rules.TOUCH_SYSTEM, rules.TOUCH_CAME_UNDONE, 'Отметка «Пришел» снята',
                                  ctx['user_id'], ctx['name'], now)
            queries.update_card(cursor, card_id, **fields)
            return queries.get_card(cursor, card_id)

    @staticmethod
    def _thinking(cursor, ctx, card, substage, now):
        """«Думает» после собеседования (владелец 07.12.2026): отметить — когда собеседование состоялось и итог записан
        (rules.thinking_problem); снять — только обратно в «Пришел» / «Проведено»: собеседование и итог остаются, а снять
        «Пришел» у думающего нельзя — сначала снимают «Думает». Отметка — касание кандидата (срок без касаний считается
        от неё); и она, и снятие — строкой ленты. Возвращает поля карточки."""
        if substage == rules.THINKING:
            problem = rules.thinking_problem(card)
            if problem:
                raise HiringError('HIRING_THINKING_EARLY', problem, 409)
            queries.add_touch(cursor, card['id'], rules.TOUCH_SYSTEM, rules.TOUCH_THINKING, 'Кандидат думает после собеседования',
                              ctx['user_id'], ctx['name'], now)
            return {'last_touch_at': now}
        if substage != rules.HELD_SUBSTAGE[card['stage']]:
            raise HiringError('HIRING_BAD_SUBSTAGE', 'Сначала снимите отметку «Думает»', 409)
        queries.add_touch(cursor, card['id'], rules.TOUCH_SYSTEM, rules.TOUCH_THINKING_UNDONE, 'Отметка «Думает» снята',
                          ctx['user_id'], ctx['name'], now)
        return {}

    # ─── Собеседование в офисе и онлайн: «Пришел» и итог (схема владельца 04.12.2026) ─────
    # Проведённое собеседование — строка hiring_interviews: когда прошло и за кем засчитано. По ней, а не по дате
    # назначенного визита и нынешнему подстатусу, отчёты считают «Провели собеседование» — кандидат, которому после
    # собеседования отказали, из счёта больше не выпадает. Итог — обязательный шаг перед приглашением на обучение.

    @staticmethod
    def _interview_held(cursor, ctx, card, kind, now, result=None):
        """Собеседование в офисе (kind office) или собеседование онлайн (online) состоялось. Засчитывается закреплённому
        рекрутеру (отметку мог поставить и руководитель); время — назначенное, если оно уже наступило, иначе сейчас
        (rules.interview_moment). Возвращает поля карточки."""
        planned = card.get('office_visit_at') if kind == rules.INTERVIEW_OFFICE else card.get('online_at')
        held_at = rules.interview_moment(planned, now)
        interview_id = queries.insert_interview(cursor, card['id'], kind, planned, held_at,
                                                card.get('recruiter_id') or ctx['user_id'], ctx['user_id'], ctx['name'], now,
                                                result=result)
        return {'interview_id': interview_id, 'interview_at': held_at, 'interview_result': result}

    @staticmethod
    def _interview_undone(cursor, card):
        """Отметку «Пришел» сняли: собеседования не было — его строка убирается, итог тоже."""
        if card.get('interview_id'):
            queries.delete_interview(cursor, card['interview_id'])
        return {'interview_id': None, 'interview_at': None, 'interview_result': None}

    def interview_result(self, ctx, card_id, payload):
        """«Написать итог»: итог собеседования в офисе — после «Пришел»; итог собеседования онлайн — когда оно прошло (запись
        итога и отмечает его проведённым). Без итога на обучение не пригласить. Итог можно поправить, пока карточка на
        этом этапе; каждая запись — строкой в ленте."""
        text = _text((payload or {}).get('result'), rules.INTERVIEW_RESULT_MAX)
        if not text:
            raise HiringError('HIRING_NEED_RESULT', 'Напишите итог')
        now = self._now()
        with self._cursor() as cursor:
            card = self._load_visible(cursor, ctx, card_id, lock=True)
            if not self._is_owner_or_lead(ctx, card):
                raise _forbidden('Итог пишет закреплённый рекрутер или руководитель')
            if card['is_closed']:
                raise HiringError('HIRING_CLOSED', 'Карточка завершена', 409)
            # Итог правят и у думающего после собеседования: отметка «Думает» при этом остаётся.
            if card['stage'] == rules.INVITED_OFFICE:
                if card.get('substage') not in ('came', rules.THINKING):
                    raise HiringError('HIRING_NOT_CAME', 'Сначала отметьте «Пришел»', 409)
                kind, fields, title = rules.INTERVIEW_OFFICE, {}, 'Итог собеседования'
            elif card['stage'] == rules.ONLINE_INTERVIEW:
                kind, title = rules.INTERVIEW_ONLINE, 'Итог собеседования онлайн'
                fields = {} if card.get('substage') == rules.THINKING else {'substage': 'done'}
            else:
                raise HiringError('HIRING_NO_INTERVIEW', 'Итог пишут после визита в офис или собеседования онлайн', 409)
            if card.get('interview_id'):
                queries.update_interview(cursor, card['interview_id'], text, ctx['user_id'], now)
                fields['interview_result'] = text
            else:
                # Собеседование онлайн проведено этой записью; «Пришел», поставленный до 04.12.2026, строки ещё не имеет.
                fields.update(self._interview_held(cursor, ctx, card, kind, now, result=text))
            queries.add_touch(cursor, card_id, rules.TOUCH_SYSTEM, rules.TOUCH_RESULT, '%s: %s' % (title, text),
                              ctx['user_id'], ctx['name'], now, meta={'kind': kind})
            queries.update_card(cursor, card_id, updated_at=now, last_touch_at=now, **fields)
            return queries.get_card(cursor, card_id)

    def edit_card(self, ctx, card_id, payload):
        """Поля карточки: ФИО, WhatsApp, город, вакансия, «кто привёл», комментарий, дата следующего контакта,
        источник."""
        payload = payload or {}
        now = self._now()
        with self._cursor() as cursor:
            card = self._load_visible(cursor, ctx, card_id, lock=True)
            if not self._is_owner_or_lead(ctx, card):
                raise _forbidden('Карточку правит закреплённый рекрутер или руководитель')
            fields = {'updated_at': now}
            if 'full_name' in payload:
                fields['full_name'] = _text(payload.get('full_name'), 200) or ''
                # ФИО стажёра меняют только на полное — фамилия и имя. Имя, с которым карточку пригласили на обучение до
                # этого правила, остаётся как есть, пока его не трогают: окно правки присылает все поля разом, и чужая
                # правка (город, комментарий) не должна упираться в старое имя.
                if card['stage'] in rules.TRAINEE_STAGES and fields['full_name'].split() != str(card.get('full_name') or '').split():
                    fields['full_name'] = rules.trainee_name(fields['full_name'])
                    if not fields['full_name']:
                        raise HiringError('HIRING_NEED_TRAINEE_NAME', 'У стажёра ФИО — фамилия и имя')
            if 'whatsapp' in payload:
                value = payload.get('whatsapp')
                fields['whatsapp'] = rules.normalize_phone(value) if value else None
                if value and not fields['whatsapp']:
                    raise HiringError('HIRING_BAD_PHONE', 'Номер WhatsApp должен быть казахстанским номером из 10 цифр')
            if 'city' in payload:
                fields['city'] = _text(payload.get('city'), 120)
            if 'vacancy_id' in payload:
                vacancy_id = _int(payload.get('vacancy_id'))
                if vacancy_id and not queries.get_vacancy(cursor, vacancy_id):
                    raise HiringError('HIRING_BAD_VACANCY', 'Такой вакансии нет')
                fields['vacancy_id'] = vacancy_id
                if card['stage'] in rules.TRAINEE_STAGES and vacancy_id and vacancy_id != _int(card.get('vacancy_id')):
                    # У стажёра смена вакансии — строка ленты и отдел учётки (владелец 17.12.2026), как у тренера.
                    self._vacancy_note(cursor, ctx, card, queries.get_vacancy(cursor, vacancy_id), now)
            if 'referred_by' in payload:
                fields['referred_by'] = _text(payload.get('referred_by'), 200)
            if 'comment' in payload:
                fields['comment'] = _text(payload.get('comment'), 4000)
            if 'birth_date' in payload:
                # Дата рождения: её спрашивает перевод на обучение (с 07.12.2026 — необязательно). У стажёра вписанную дату
                # можно исправить, но не стереть; у стажёра без даты её правят как раньше, с пустой датой.
                birth_date = rules.parse_birth_date(payload.get('birth_date'))
                if birth_date is None and payload.get('birth_date') not in (None, ''):
                    raise HiringError('HIRING_BAD_BIRTH_DATE', 'Не разобрать дату рождения')
                if birth_date is None and card.get('birth_date') and card['stage'] in rules.TRAINEE_STAGES:
                    raise HiringError('HIRING_BAD_BIRTH_DATE', 'Дату рождения стажёра можно исправить, но не стереть')
                if birth_date is not None:
                    problem = rules.birth_date_problem(birth_date, now.date())
                    if problem:
                        raise HiringError('HIRING_BAD_BIRTH_DATE', problem)
                fields['birth_date'] = birth_date
            if 'next_contact_at' in payload:
                fields['next_contact_at'] = _parse_moment(payload.get('next_contact_at'), 'дату следующего контакта')
                fields['next_contact_notified'] = None
            if 'office_visit_at' in payload and card['stage'] == rules.INVITED_OFFICE:
                # Дату визита меняет только перенос с причиной (владелец 24.11.2026) — reschedule. Та же дата (форма прежней
                # страницы присылала её при любой правке) — не правка и подстатус «Пришел» больше не сбрасывает.
                if _parse_moment(payload.get('office_visit_at'), 'дату визита') != card.get('office_visit_at'):
                    raise HiringError('HIRING_USE_RESCHEDULE', 'Дату визита меняют кнопкой «Перенести визит» — с причиной переноса', 409)
            if 'source_id' in payload:
                source_id = self._card_source(cursor, card, payload.get('source_id'))
                if source_id != card.get('source_id'):
                    # Источник — разрез отчёта «Источники»: у завершённой карточки его правит только руководитель, а
                    # смена видна в ленте карточки — кто и с какого на какой (разбор 20.11.2026).
                    if card['is_closed'] and not access.capabilities(ctx)['lead']:
                        raise _forbidden('Источник завершённой карточки меняет руководитель рекрутинга')
                    fields['source_id'] = source_id
                    queries.add_touch(cursor, card_id, rules.TOUCH_SYSTEM, 'source_changed', 'Источник: %s → %s' % (
                        card.get('source_name') or '—', queries.get_source(cursor, source_id)['name']),
                        ctx['user_id'], ctx['name'], now, meta={'from_source_id': card.get('source_id'), 'to_source_id': source_id})
            if self._accounts is not None and card.get('employee_user_id') and card['stage'] in rules.TRAINEE_STAGES \
                    and (fields.get('full_name') or fields.get('birth_date')):
                # ФИО и дата рождения стажёрской учётки идут за карточкой; учётку сотрудника правка карточки не трогает.
                try:
                    self._accounts.sync(card['employee_user_id'], full_name=fields.get('full_name') or None,
                                        birth_date=fields.get('birth_date'), by=ctx['user_id'])
                except accounts.AccountError as exc:
                    raise HiringError(exc.code, exc.message, 409)
            queries.update_card(cursor, card_id, **fields)
            edited = queries.get_card(cursor, card_id)
        self._account_department_after(ctx, card, edited, now)
        return edited

    def reschedule(self, ctx, card_id, payload):
        """Перенести дату приглашения (владелец 24.11.2026: «в колонках Приглашен в офис и Приглашен в обучение возможность
        менять дату приглашения с указанием причины в категориях — форс-мажор, поменялись планы, учёба, другое с
        комментом»). when — новые дата и время визита или новая дата обучения; reason — код rules.RESCHEDULE_REASONS,
        у «Другое» обязателен comment. Визит: подстатус снова «Ожидается». Обучение: group_id — другая группа (владелец
        05.12.2026: «при переносе кандидата хотелось бы иметь возможность открыть доступные группы и самостоятельно выбрать
        нужную дату, время и направление, в которое мы его перезаписываем»): карточка переходит в неё, если там есть место,
        дата — старт новой группы (или своя, если пришла when); без другой группы — своя дата кандидата (training_date) в
        прежней группе. Прежняя дата, новая (с группами, если группа сменилась) и причина — строкой в ленте карточки."""
        payload = payload or {}
        now = self._now()
        reason = str(payload.get('reason') or '')
        comment = _text(payload.get('comment'), 2000)
        with self._cursor() as cursor:
            card = self._load_visible(cursor, ctx, card_id, lock=True)
            if not self._is_owner_or_lead(ctx, card):
                raise _forbidden('Дату переносит закреплённый рекрутер или руководитель')
            if card['is_closed'] or card['stage'] not in rules.DATED_STAGES:
                raise HiringError('HIRING_NOT_RESCHEDULABLE', 'Перенести можно только визит в офис или обучение', 409)
            # Собеседованию онлайн время назначают и после приглашения («время будет указано позднее», схема 04.12.2026) —
            # это ещё не перенос, причина не нужна; сменить уже назначенное время — перенос, как у визита.
            first_time = card['stage'] == rules.ONLINE_INTERVIEW and not card.get('online_at')
            if first_time:
                reason = ''
            elif reason not in rules.RESCHEDULE_LABELS:
                raise HiringError('HIRING_NEED_RESCHEDULE_REASON', 'Укажите причину переноса')
            if reason in rules.RESCHEDULE_NEEDS_COMMENT and not comment:
                raise HiringError('HIRING_NEED_COMMENT', 'Для «Другое» нужен комментарий')
            if card['stage'] != rules.INVITED_TRAINING and card.get('interview_id'):
                # Собеседование уже отмечено состоявшимся («Пришел», итог собеседования онлайн) — переносить нечего.
                # Дату обучения у приглашённого в группу переносят как раньше: его собеседование осталось позади.
                raise HiringError('HIRING_ALREADY_HELD', 'Собеседование уже состоялось — перенести его нельзя', 409)
            group = None
            if card['stage'] == rules.INVITED_OFFICE:
                before = card.get('office_visit_at')
                after = _parse_moment(payload.get('when'), 'дату визита')
                if not after:
                    raise HiringError('HIRING_NEED_OFFICE_DATE', 'Укажите новые дату и время визита')
                fields = {'office_visit_at': after, 'substage': 'expected'}
            elif card['stage'] == rules.ONLINE_INTERVIEW:
                before = card.get('online_at')
                after = _parse_moment(payload.get('when'), 'время собеседования онлайн')
                if not after:
                    raise HiringError('HIRING_NEED_ONLINE_TIME', 'Укажите дату и время собеседования онлайн')
                # Новое время — новое напоминание рекрутеру.
                fields = {'online_at': after, 'online_notified': None, 'substage': 'expected'}
            else:
                before = card.get('training_date') or card.get('group_start_date')
                group_id = _int(payload.get('group_id'))
                group = (self._training_group(cursor, group_id, card_id)
                         if group_id and group_id != _int(card.get('group_id')) else None)
                start = group['start_date'] if group else card.get('group_start_date')
                # В другую группу без своей даты — со старта новой группы.
                after = _parse_date(payload.get('when'), 'дату обучения') or (start if group else None)
                if not after:
                    raise HiringError('HIRING_NEED_TRAINING_DATE', 'Укажите новую дату обучения')
                # Дата на старте группы — снова «как у группы» (NULL), а не своя дата, равная ему: сдвинет тренер старт —
                # кандидат поедет вместе с группой (разбор 24.11.2026).
                fields = {'training_date': None if after == start else after}
                if group:
                    fields['group_id'] = group['id']
                    # Как при приглашении: вакансию группа ставит только карточке без вакансии.
                    if not card.get('vacancy_id') and group.get('vacancy_id'):
                        fields['vacancy_id'] = group['vacancy_id']
                    # Отметки журнала — вместе со стажёром, в журнал новой группы (владелец 07.12.2026: «перевести его со
                    # всеми отметками»).
                    moved_marks = queries.move_attendance(cursor, card_id, group['id'])
            if after == before and not group:
                raise HiringError('HIRING_SAME_DATE', 'Это та же группа и дата — выберите другую' if card['stage'] == rules.INVITED_TRAINING
                                  else 'Это та же дата — выберите новую', 409)
            moved_groups = (card.get('group_name'), group['name']) if group else None
            queries.update_card(cursor, card_id, updated_at=now, **fields)
            meta = {'stage': card['stage'], 'from': before.isoformat() if before else None,
                    'to': after.isoformat(), 'reason': reason or None, 'comment': comment}
            if group:
                meta.update(group_from=card.get('group_id'), group_to=group['id'], marks=moved_marks)
            queries.add_touch(cursor, card_id, rules.TOUCH_SYSTEM, rules.TOUCH_RESCHEDULED,
                              rules.reschedule_text(card['stage'], before, after, reason or None, comment, groups=moved_groups),
                              ctx['user_id'], ctx['name'], now, meta=meta)
            moved = queries.get_card(cursor, card_id)
        self._account_department_after(ctx, card, moved, now)
        return moved

    @staticmethod
    def _card_source(cursor, card, raw):
        """Источник карточки (владелец 20.11.2026: каналы слиты с источниками — то, что рекрутер ставил меткой-каналом,
        теперь источник). Источник обязателен и того же вида, что карточка: отклику — источник откликов, контакту —
        база. Выключенный руководителем источник не выбирается, а у карточки, где он уже стоит, остаётся."""
        source_id = _int(raw)
        if source_id and card.get('source_id') and source_id == int(card['source_id']):
            return source_id
        source = queries.get_source(cursor, source_id) if source_id else None
        if not source:
            raise HiringError('HIRING_BAD_SOURCE', 'Такого источника нет в справочнике')
        kind = rules.SOURCE_CONTACTS if card.get('kind') == rules.KIND_CONTACT else rules.SOURCE_RESPONSES
        if source['kind'] != kind:
            raise HiringError('HIRING_BAD_SOURCE', 'Отклику подходит источник откликов, контакту — база контактов'
                              if kind == rules.SOURCE_RESPONSES else 'Контакту подходит только база контактов')
        if not source['is_active']:
            raise HiringError('HIRING_BAD_SOURCE', 'Источник «%s» выключен руководителем — выберите другой' % source['name'])
        return source_id

    # ─── Источники (владелец 20.11.2026: каналы слиты с источниками, цвет — у источника) ─────

    @staticmethod
    def _source_fields(payload, *, partial):
        """Имя, вид и цвет источника из запроса: имя — до SOURCE_NAME_MAX знаков без лишних пробелов, вид — отклики или
        контакты, цвет — из палитры (пусто — серый)."""
        fields = {}
        if not partial or 'name' in payload:
            name = ' '.join(str(payload.get('name') or '').split())
            if not name:
                raise HiringError('HIRING_BAD_SOURCE', 'Название источника пустое')
            if len(name) > rules.SOURCE_NAME_MAX:
                raise HiringError('HIRING_BAD_SOURCE', 'Название источника — не длиннее %d знаков' % rules.SOURCE_NAME_MAX)
            fields['name'] = name
        if not partial:
            kind = str(payload.get('kind') or '').strip()
            if kind not in (rules.SOURCE_CONTACTS, rules.SOURCE_RESPONSES):
                raise HiringError('HIRING_BAD_SOURCE', 'Укажите вид источника: отклики или контакты')
            fields['kind'] = kind
        if 'color' in payload:
            color = str(payload.get('color') or '').strip() or None
            if color is not None and color not in rules.SOURCE_COLORS:
                raise HiringError('HIRING_BAD_SOURCE', 'Цвет источника — один из палитры')
            fields['color'] = color
        if partial and 'is_active' in payload:
            fields['is_active'] = bool(payload.get('is_active'))
        return fields

    def add_source(self, ctx, payload):
        """Новый источник руководителя. Имя, которое у источника того же вида уже есть (без учёта регистра), второй
        строкой не заводится: выключенный такой — включается заново с новым цветом."""
        if not access.can_manage(ctx):
            raise _forbidden('Справочники ведёт руководитель рекрутинга')
        fields = self._source_fields(payload or {}, partial=False)
        now = self._now()
        with self._cursor() as cursor:
            cursor.execute("LOCK TABLE hiring_sources IN SHARE ROW EXCLUSIVE MODE")
            same = queries.source_by_name(cursor, fields['name'], fields['kind'])
            if same and same['is_active']:
                raise HiringError('HIRING_DUPLICATE', 'Источник «%s» уже есть' % same['name'], 409)
            if same:
                queries.update_source(cursor, same['id'], name=fields['name'], is_active=True,
                                      **({'color': fields['color']} if 'color' in fields else {}))
            else:
                # Код — для вебхука площадок (source в теле запроса партнёра); свой источник руководителя — без кода.
                code = str((payload or {}).get('code') or '').strip().lower()[:40] or 'custom_%s' % uuid.uuid4().hex[:12]
                if queries.source_by_code(cursor, code):
                    raise HiringError('HIRING_DUPLICATE', 'Источник с таким кодом уже есть', 409)
                queries.create_source(cursor, code, fields['name'], fields['kind'], now, fields.get('color'))
            return queries.list_sources(cursor)

    def edit_source(self, ctx, source_id, payload):
        """Имя, цвет или «выключен». Карточки видят новое имя и цвет сразу — источник у них ссылкой."""
        if not access.can_manage(ctx):
            raise _forbidden('Справочники ведёт руководитель рекрутинга')
        fields = self._source_fields(payload or {}, partial=True)
        with self._cursor() as cursor:
            cursor.execute("LOCK TABLE hiring_sources IN SHARE ROW EXCLUSIVE MODE")
            source = queries.get_source(cursor, source_id)
            if not source:
                raise HiringError('HIRING_NOT_FOUND', 'Источник не найден', 404)
            if 'name' in fields:
                same = queries.source_by_name(cursor, fields['name'], source['kind'], exclude_id=source_id)
                if same:
                    raise HiringError('HIRING_DUPLICATE', 'Источник «%s» уже есть' % same['name'], 409)
            if fields:
                queries.update_source(cursor, source_id, **fields)
            return queries.list_sources(cursor)

    # ─── Группы на обучение (владелец 18.11.2026) ───────────────────────────
    # Группу заводит тренер — сам, без руководителя — и задаёт её вместимость; руководитель рекрутинга
    # ведёт любые группы. Рекрутер, приглашая на обучение, видит свободные места, а в полную группу
    # пригласить нельзя: место считает move() под блокировкой строки группы.

    @staticmethod
    def _groups_of(cursor, ctx):
        """Группы, которые человек ведёт: руководитель — все, тренер — свои, остальным — действующие."""
        if access.is_lead(ctx):
            return queries.list_groups(cursor)
        if access.is_trainer(ctx):
            return queries.list_groups(cursor, trainer_id=ctx['user_id'])
        return queries.list_groups(cursor, active_only=True)

    def groups(self, ctx, pick=False):
        """pick — выбор группы при приглашении на обучение: действующие группы всех тренеров с местами,
        сначала предстоящие (ближний старт сверху), уже начавшиеся — ниже."""
        with self._cursor() as cursor:
            if pick:
                return queries.list_groups(cursor, active_only=True, soonest_first=True, today=self._now().date())
            return self._groups_of(cursor, ctx)

    def _group_fields(self, cursor, ctx, payload, *, creating):
        """Поля группы из формы. Тренера и отдел группы назначает руководитель рекрутинга; тренер заводит
        группы на себя и правит название, старт, вместимость, вакансию и «завершена»."""
        lead = access.is_lead(ctx)
        fields = {}
        if creating or 'name' in payload:
            fields['name'] = _text(payload.get('name'), 120)
            if not fields['name']:
                raise HiringError('HIRING_BAD_GROUP', 'Название группы пустое')
        if creating or 'start_date' in payload:
            fields['start_date'] = _parse_date(payload.get('start_date'), 'дату старта')
            if not fields['start_date']:
                raise HiringError('HIRING_BAD_GROUP', 'Укажите дату старта группы')
        if creating or 'capacity' in payload:
            fields['capacity'] = rules.parse_capacity(payload.get('capacity'))
            if fields['capacity'] is None:
                raise HiringError('HIRING_BAD_CAPACITY', 'Вместимость — целое число от 1 до %d' % rules.GROUP_CAPACITY_MAX)
        if 'vacancy_id' in payload or (creating and not lead):
            fields['vacancy_id'] = _int(payload.get('vacancy_id'))
            if fields['vacancy_id'] and not queries.get_vacancy(cursor, fields['vacancy_id']):
                raise HiringError('HIRING_NOT_FOUND', 'Вакансия не найдена', 404)
            # Группе тренера вакансия обязательна: отдел группе назначает только руководитель, и кандидат без своей
            # вакансии берёт её от группы, а с ней — отдел, чей руководитель подтверждает «Отработал 7 дней».
            # Без неё подтвердить найм было бы некому (разбор 18.11.2026).
            if not fields['vacancy_id'] and not lead:
                raise HiringError('HIRING_NEED_VACANCY', 'Укажите вакансию группы — по ней кандидат попадёт в отдел найма')
        if not creating and 'status' in payload:
            if payload.get('status') not in ('active', 'done'):
                raise HiringError('HIRING_BAD_GROUP', 'Группа бывает только «идёт» или «завершена»')
            fields['status'] = payload['status']
        for key in ('trainer_id', 'department_id'):
            if key not in payload:
                continue
            value = _int(payload.get(key))
            if not lead:
                if key == 'trainer_id' and value == int(ctx['user_id']):
                    continue
                raise _forbidden('Тренера и отдел группы назначает руководитель рекрутинга')
            if key == 'trainer_id' and value and not queries.user_name(cursor, value):
                raise HiringError('HIRING_NOT_FOUND', 'Тренер не найден', 404)
            fields[key] = value
        return fields

    def create_group(self, ctx, payload):
        """Новая группа: название, старт, вместимость (обязательно), вакансия (тренеру обязательна). Тренер заводит
        группу на себя."""
        if not access.can_create_groups(ctx):
            raise _forbidden('Группы заводят тренер и руководитель рекрутинга')
        now = self._now()
        with self._cursor() as cursor:
            fields = self._group_fields(cursor, ctx, payload or {}, creating=True)
            trainer_id = fields.get('trainer_id') if access.is_lead(ctx) else int(ctx['user_id'])
            queries.create_group(cursor, fields['name'], fields['start_date'], trainer_id, fields.get('department_id'),
                                 fields.get('vacancy_id'), ctx['user_id'], now, capacity=fields['capacity'])
            return self._groups_of(cursor, ctx)

    def edit_group(self, ctx, group_id, payload):
        """Правка группы — руководитель любую, тренер свою. Вместимость не меньше занятых мест: уменьшить можно
        до числа кандидатов в группе."""
        now = self._now()
        with self._cursor() as cursor:
            group = queries.get_group(cursor, group_id, lock=True)
            if not group:
                raise HiringError('HIRING_NOT_FOUND', 'Группа не найдена', 404)
            if not access.can_edit_group(ctx, group):
                raise _forbidden('Эту группу ведёт другой тренер')
            fields = self._group_fields(cursor, ctx, payload or {}, creating=False)
            if 'capacity' in fields:
                taken = queries.group_seats_taken(cursor, group['id'])
                if fields['capacity'] < taken:
                    raise HiringError('HIRING_CAPACITY_BELOW_TAKEN',
                                      'В группе уже %d — вместимость не может быть меньше' % taken, 409)
            if fields:
                queries.update_group(cursor, group['id'], now, **fields)
            return self._groups_of(cursor, ctx)

    # ─── Журнал группы: дни обучения и присутствие ───────────────────────────
    # Владелец 04.12.2026: «тренер своей группе отмечает дни обучения (каждой группе) и когда эти стажеры приходят он
    # должен у себя отмечать присутсвие». Журнал ведут тренер группы и руководитель рекрутинга. Первый «Был» — это и
    # есть выход на обучение: карточку руками переводить не нужно. «Не был» у приглашённого рекрутер видит на рабочем
    # столе («Не пришли на обучение») и в карточке — без рассылок: ошибочная отметка снимается без следов.

    def _journal_group(self, cursor, ctx, group_id, lock=False):
        group = queries.get_group(cursor, group_id, lock=lock)
        if not group:
            raise HiringError('HIRING_NOT_FOUND', 'Группа не найдена', 404)
        if not access.can_edit_group(ctx, group):
            raise _forbidden('Журнал группы ведут её тренер и руководитель рекрутинга')
        return group

    @staticmethod
    def _journal(cursor, group, today, ctx):
        """Журнал группы: дни обучения по порядку и стажёры с отметками. Телефон и WhatsApp стажёра — для поиска в журнале
        (владелец 07.12.2026: «добавить возможность Поиска в плашке отметок по номеру телефона, по фио»); их видит тот,
        кому телефон карточки виден и в ней самой (access.sees_phone)."""
        marks = queries.group_attendance(cursor, group['id'])
        days = rules.group_days(group['start_date'], queries.group_stored_days(cursor, group['id']),
                                [day for _card_id, day, _present in marks])
        by_card = {}
        for card_id, day, present in marks:
            by_card.setdefault(card_id, {})[day.isoformat()] = present
        return {
            'group': {key: group[key] for key in ('id', 'name', 'start_date', 'status', 'vacancy_id')},
            'today': today,
            # Сервер переводит стажёров между группами из журнала (07.12.2026): страница без этой отметки кнопки не рисует.
            'transfer': True,
            # И ищет стажёров по другим группам — для «Перевести сюда» (07.12.2026).
            'search_elsewhere': True,
            # ФИО стажёра меняет и тренер группы — «Изменить ФИО» в строке (07.12.2026).
            'rename': True,
            # Отметка аттестации «Сдал / Не сдал» (10.12.2026): страница без этой отметки плашку «Аттестация» не рисует.
            'attestation': True,
            # «Удалить учётку» стажёра в строке (10.12.2026) — тренер группы и руководитель.
            'account_delete': True,
            # «Сменить вакансию» в строке (17.12.2026) — и вакансия группы: кто учится не по своей, виден сразу.
            'vacancy': True,
            'days': [{'day': day, 'start': day == group['start_date'],
                      'present': sum(1 for _c, at, present in marks if at == day and present),
                      'absent': sum(1 for _c, at, present in marks if at == day and not present)} for day in days],
            'rows': [{'card_id': card['id'], 'candidate_no': card['candidate_no'], 'full_name': card['full_name'],
                      'stage': card['stage'], 'is_closed': bool(card['is_closed']),
                      # Выбывшему (отказ, отсев) и перенесённому в другую группу отметки здесь не меняют — его строка в
                      # журнале только для истории; moved_to — куда перенесли. С 07.12.2026 перевод увозит отметки с собой,
                      # и такие строки остаются только от переносов 05–07.12.
                      'markable': card['stage'] in rules.SEAT_STAGES and card['group_id'] == group['id'],
                      'moved_to': card['group_name'] if card['group_id'] != group['id'] else None,
                      'marks': by_card.get(card['id'], {}),
                      'vacancy_id': card.get('vacancy_id'), 'vacancy_name': card.get('vacancy_name'),
                      'vacancy_chosen': bool(card.get('vacancy_chosen')),
                      # Аттестацию отмечают в группе, где стажёр сейчас, и только вышедшему на обучение.
                      'attestation': card.get('attestation'),
                      'attestable': card['stage'] in rules.ATTESTATION_STAGES and card['group_id'] == group['id'],
                      # Состояние прикреплённой учётки (accounts.state): trainee — стажёрская, её можно удалить; closed —
                      # вход закрыт; operator / other — учётка сотрудника. Нет учётки — None.
                      'account': HiringService._journal_account(card),
                      **HiringService._journal_phones(card, ctx)}
                     for card in queries.group_trainees(cursor, group['id'], rules.SEAT_STAGES)],
        }

    @staticmethod
    def _journal_account(card):
        if not card.get('employee_user_id'):
            return None
        return accounts.state({'role': card.get('account_role') or '', 'status': card.get('account_status') or 'working'})

    @staticmethod
    def _journal_phones(card, ctx):
        """Телефон и WhatsApp строки журнала: как в карточке — скрытый телефон скрыт и здесь."""
        if not access.sees_phone(ctx, card):
            return {'phone': None, 'whatsapp': None, 'phone_pretty': None}
        return {'phone': card.get('phone'), 'whatsapp': card.get('whatsapp'),
                'phone_pretty': rules.pretty_phone(card.get('phone')) if card.get('phone') else None}

    def group_journal(self, ctx, group_id):
        with self._cursor() as cursor:
            return self._journal(cursor, self._journal_group(cursor, ctx, group_id), self._now().date(), ctx)

    def add_group_day(self, ctx, group_id, payload):
        """Добавить группе день обучения — после старта, не дальше rules.GROUP_DAYS_SPAN дней от него."""
        day = _parse_date((payload or {}).get('day'), 'день обучения')
        now = self._now()
        with self._cursor() as cursor:
            group = self._journal_group(cursor, ctx, group_id, lock=True)
            journal = self._journal(cursor, group, now.date(), ctx)
            problem = rules.group_day_problem(day, group['start_date'], [item['day'] for item in journal['days']])
            if problem:
                raise HiringError('HIRING_BAD_DAY', problem, 409)
            queries.add_group_day(cursor, group['id'], day, ctx['user_id'], now)
            return self._journal(cursor, group, now.date(), ctx)

    def remove_group_day(self, ctx, group_id, day, force=False):
        """Убрать день обучения. Старт группы не убирают — его меняют в настройках группы. За день стоят отметки —
        только с force: они снимаются вместе с днём (и со всеми следствиями снятой отметки)."""
        day = _parse_date(day, 'день обучения')
        now = self._now()
        with self._cursor() as cursor:
            group = self._journal_group(cursor, ctx, group_id, lock=True)
            if day == group['start_date']:
                raise HiringError('HIRING_DAY_IS_START', 'Это старт группы — его меняют в настройках группы', 409)
            marked = [card_id for card_id, at, _present in queries.group_attendance(cursor, group['id']) if at == day]
            if marked and not force:
                raise HiringError('HIRING_DAY_HAS_MARKS', 'За этот день стоят отметки: %d' % len(marked), 409)
            for card_id in marked:
                card = queries.get_card(cursor, card_id, lock=True)
                if card:
                    self._mark(cursor, ctx, group, card, day, None, now)
            queries.delete_group_day_attendance(cursor, group['id'], day)
            queries.delete_group_day(cursor, group['id'], day)
            return self._journal(cursor, group, now.date(), ctx)

    def mark_attendance(self, ctx, group_id, payload):
        """Отметка дня у стажёра: present True — был, False — не был, None — снять отметку. Только за сегодня и
        прошедшие дни обучения группы. all — «Все были»: «Был» каждому стажёру группы, у кого этот день ещё не отмечен
        (уже стоящие отметки не трогает). Возвращает журнал."""
        payload = payload or {}
        everyone = payload.get('all') is True
        present = True if everyone else payload.get('present')
        if present not in (True, False, None):
            raise HiringError('HIRING_BAD_MARK', 'Отметка — «был», «не был» или пусто')
        day = _parse_date(payload.get('day'), 'день обучения')
        now = self._now()
        with self._cursor() as cursor:
            group = self._journal_group(cursor, ctx, group_id)
            journal = self._journal(cursor, group, now.date(), ctx)
            if everyone:
                self._check_mark_day(day, journal, now)
                if not rules.day_open_for(day, group['start_date'], False):
                    return journal
                for row in journal['rows']:
                    if not row['markable'] or day.isoformat() in row['marks']:
                        continue
                    # Карточки берутся по одной и в порядке журнала: два «Все были» разом не встают в тупик.
                    card = queries.get_card(cursor, row['card_id'], lock=True)
                    if card and card.get('group_id') == group['id'] and card['stage'] in rules.SEAT_STAGES:
                        self._mark(cursor, ctx, group, card, day, True, now)
                return self._journal(cursor, group, now.date(), ctx)
            card = queries.get_card(cursor, _int(payload.get('card_id')) or 0, lock=True)
            if not card or card.get('group_id') != group['id']:
                raise HiringError('HIRING_NOT_FOUND', 'Стажёра нет в этой группе', 404)
            self._check_mark_day(day, journal, now)
            if card['stage'] not in rules.SEAT_STAGES:
                raise HiringError('HIRING_ATTENDANCE_CLOSED', 'Стажёр выбыл из группы — его отметки не меняют', 409)
            if not rules.day_open_for(day, group['start_date'], queries.get_attendance(cursor, card['id'], day) is not None):
                raise HiringError('HIRING_DAY_BEFORE_START', 'Это день до старта группы: отметки в нём есть только у переведённых '
                                                             'из другой группы', 409)
            self._mark(cursor, ctx, group, card, day, present, now)
            return self._journal(cursor, group, now.date(), ctx)

    def set_attestation(self, ctx, group_id, payload):
        """Отметка аттестации стажёра в журнале группы (владелец 10.12.2026: «отметить сдал не сдал (с возможностью в
        дальнейшем поменять)»): result — rules.ATTESTATION_PASSED / ATTESTATION_FAILED, None — снять. Ставят тренер группы
        и руководитель рекрутинга, стажёру этой группы, который вышел на обучение (rules.ATTESTATION_STAGES); поменять или
        снять можно в любой момент, в том числе после выхода на линию или отсева. Смена — строка ленты карточки; та же
        отметка ничего не пишет. Карточку отметка никуда не переводит. Возвращает журнал."""
        payload = payload or {}
        result = self._attestation_result(payload)
        now = self._now()
        with self._cursor() as cursor:
            group = self._journal_group(cursor, ctx, group_id)
            card = queries.get_card(cursor, _int(payload.get('card_id')) or 0, lock=True)
            if not card or card.get('group_id') != group['id']:
                raise HiringError('HIRING_NOT_FOUND', 'Стажёра нет в этой группе', 404)
            self._attest(cursor, ctx, card, result, now)
            return self._journal(cursor, group, now.date(), ctx)

    def card_attestation(self, ctx, card_id, payload):
        """«Сдал аттестацию» в карточке (владелец 17.12.2026: «Вышел на линию нужно поменять на сдал аттестацию») — та же
        отметка, что в журнале группы: этим тренер заканчивает обучение, дальше СВ оформляет аккаунт. Нажимают те же, кто
        нажимал «Вышел на линию»: тренер группы, закреплённый рекрутер и руководитель. Возвращает карточку."""
        result = self._attestation_result(payload or {})
        now = self._now()
        with self._cursor() as cursor:
            card = self._load_visible(cursor, ctx, card_id, lock=True)
            kinds = rules.actor_kinds(self._caps(ctx), card, ctx['user_id'], ctx.get('trainer_group_ids') or ())
            if not kinds & {'owner', 'lead', 'trainer'}:
                raise _forbidden('Аттестацию отмечают тренер группы, закреплённый рекрутер и руководитель')
            self._attest(cursor, ctx, card, result, now)
            return queries.get_card(cursor, card['id'])

    @staticmethod
    def _attestation_result(payload):
        result = payload.get('result')
        if result not in (rules.ATTESTATION_PASSED, rules.ATTESTATION_FAILED, None):
            raise HiringError('HIRING_BAD_ATTESTATION', 'Отметка аттестации — «сдал», «не сдал» или пусто')
        return result

    @staticmethod
    def _attest(cursor, ctx, card, result, now):
        """Записать отметку аттестации: поле карточки и строка ленты. Прежняя отметка ничего не пишет."""
        if card['stage'] not in rules.ATTESTATION_STAGES:
            raise HiringError('HIRING_ATTESTATION_EARLY', 'Аттестацию отмечают стажёру, который вышел на обучение', 409)
        before = card.get('attestation')
        if before == result:
            return
        queries.update_card(cursor, card['id'], attestation=result, attestation_at=now if result else None,
                            attestation_by=ctx['user_id'] if result else None, updated_at=now)
        queries.add_touch(cursor, card['id'], rules.TOUCH_SYSTEM, rules.TOUCH_ATTESTATION, rules.attestation_text(before, result),
                          ctx['user_id'], ctx['name'], now, meta={'from': before, 'to': result, 'group_id': card.get('group_id')})

    def rename_trainee(self, ctx, card_id, payload):
        """ФИО стажёра — и тренеру его группы (владелец 07.12.2026: «у Тренера должна быть возможность поменять фио стажера
        (поскольку до обновления все стажеры записались как кандидат просто)»; IC-341: «Предоставить тренеру доступ к
        редактированию информации (Фамилия Имя)»). Меняют тренер группы карточки, закреплённый рекрутер и руководитель —
        только стажёру: приглашённому на обучение и дальше. ФИО — фамилия и имя (rules.trainee_name); стажёрская учётка
        идёт следом (учётку сотрудника правка не трогает); строка ленты «ФИО: «…» → «…»». Возвращает карточку."""
        name = rules.trainee_name((payload or {}).get('full_name'))
        if not name:
            raise HiringError('HIRING_NEED_TRAINEE_NAME', 'Укажите ФИО стажёра: фамилию и имя')
        now = self._now()
        with self._cursor() as cursor:
            card = self._load_visible(cursor, ctx, card_id, lock=True)
            kinds = rules.actor_kinds(self._caps(ctx), card, ctx['user_id'], ctx.get('trainer_group_ids') or ())
            if not kinds & {'owner', 'lead', 'trainer'}:
                raise _forbidden('ФИО стажёра меняют тренер его группы, закреплённый рекрутер и руководитель')
            if card['stage'] not in rules.TRAINEE_STAGES:
                raise HiringError('HIRING_NOT_TRAINEE', 'ФИО здесь меняют стажёрам — приглашённым на обучение и дальше', 409)
            before = ' '.join(str(card.get('full_name') or '').split())
            if name == before:
                return queries.get_card(cursor, card_id)
            if self._accounts is not None and card.get('employee_user_id'):
                try:
                    self._accounts.sync(card['employee_user_id'], full_name=name, by=ctx['user_id'])
                except accounts.AccountError as exc:
                    raise HiringError(exc.code, exc.message, 409)
            queries.update_card(cursor, card_id, full_name=name, updated_at=now)
            queries.add_touch(cursor, card_id, rules.TOUCH_SYSTEM, rules.TOUCH_RENAMED, 'ФИО: «%s» → «%s»' % (before or '—', name),
                              ctx['user_id'], ctx['name'], now, meta={'from': before, 'to': name})
            return queries.get_card(cursor, card_id)

    def change_vacancy(self, ctx, card_id, payload):
        """Вакансия стажёра — и тренеру его группы (владелец 17.12.2026: «бывают моменты когда стажер пришел по вакансии тех
        поддержки но ушел в отдел продаж, тренеру нужно добавить возможность поменять вакансию на отдел в который стажер
        устроился»). Меняют тренер группы карточки, закреплённый рекрутер и руководитель — приглашённому на обучение,
        учащемуся и вышедшему на линию, на действующую вакансию. Учётка, которую СВ ещё не оформил, идёт в отдел вакансии;
        группа обучения остаётся. Возвращает карточку."""
        vacancy_id = _int((payload or {}).get('vacancy_id'))
        now = self._now()
        with self._cursor() as cursor:
            card = self._load_visible(cursor, ctx, card_id, lock=True)
            kinds = rules.actor_kinds(self._caps(ctx), card, ctx['user_id'], ctx.get('trainer_group_ids') or ())
            if not kinds & {'owner', 'lead', 'trainer'}:
                raise _forbidden('Вакансию стажёра меняют тренер его группы, закреплённый рекрутер и руководитель')
            if card['stage'] not in rules.VACANCY_STAGES or card['is_closed']:
                raise HiringError('HIRING_NOT_TRAINEE', 'Вакансию здесь меняют стажёрам — с приглашения на обучение до «Отработал 7 дней»',
                                  409)
            vacancy = queries.get_vacancy(cursor, vacancy_id or 0)
            if not vacancy or not vacancy['is_active']:
                raise HiringError('HIRING_BAD_VACANCY', 'Выберите вакансию из списка')
            if vacancy['id'] == _int(card.get('vacancy_id')):
                return card
            queries.update_card(cursor, card_id, vacancy_id=vacancy['id'], updated_at=now)
            self._vacancy_note(cursor, ctx, card, vacancy, now)
            changed = queries.get_card(cursor, card_id)
        self._account_department_after(ctx, card, changed, now)
        return changed

    @staticmethod
    def _vacancy_note(cursor, ctx, card, vacancy, now):
        """Строка ленты о смене вакансии стажёра: с какой на какую и чей это отдел."""
        department = next((row['name'] for row in queries.departments(cursor) if row['id'] == vacancy.get('department_id')), None)
        queries.add_touch(cursor, card['id'], rules.TOUCH_SYSTEM, rules.TOUCH_VACANCY,
                          rules.vacancy_changed_text(card.get('vacancy_name'), vacancy['name'], department),
                          ctx['user_id'], ctx['name'], now, meta={'from': card.get('vacancy_id'), 'to': vacancy['id']})

    def _account_department_after(self, ctx, before, after, now):
        """Отдел карточки сменился вместе с вакансией — учётка стажёра идёт следом (accounts.move_department). После
        записанной правки: сбой учётки её не отменяет, причина остаётся строкой ленты."""
        if self._accounts is None or not after.get('employee_user_id') or after['stage'] not in rules.TRAINEE_STAGES:
            return
        if not after.get('department_id') or after['department_id'] == before.get('department_id'):
            return
        try:
            self._accounts.move_department(after['employee_user_id'], after['department_id'], ctx['user_id'])
        except Exception:  # noqa: BLE001
            log.exception('hiring: отдел учётки карточки %s за вакансией не сменился', after['id'])
            self._account_note(after['id'], ctx, 'Отдел учётки не сменился — поправьте его в «Учёте сотрудников»', now)

    def journal_search(self, ctx, group_id, query):
        """Поиск стажёра из журнала группы — по другим группам (владелец 07.12.2026: «если стажера поиск нашел в другой
        группе то будет кнопка перевести его в эту»): кто приглашён на обучение или учится в другой группе и подходит под
        запрос (rules.trainee_matches). Журнал открывают тренер группы и руководитель; телефон — тому, кому он виден и в
        карточке. Возвращает {'items', 'more'}: не больше rules.JOURNAL_SEARCH_LIMIT человек, more — нашлось больше."""
        text = ' '.join(str(query or '').split())[:100]
        with self._cursor() as cursor:
            group = self._journal_group(cursor, ctx, group_id)
            if not rules.journal_search_ready(text):
                return {'items': [], 'more': False}
            found = [row for row in queries.trainees_in_other_groups(cursor, group['id'], rules.TRANSFER_STAGES)
                     if rules.trainee_matches(row, text)]
        items = [{'card_id': row['id'], 'candidate_no': row['candidate_no'], 'full_name': row['full_name'], 'stage': row['stage'],
                  'group_id': row['group_id'], 'group_name': row['group_name'], 'group_start_date': row['group_start_date'],
                  'trainer_name': row['trainer_name'], 'vacancy_id': row['vacancy_id'],
                  'marks_total': int(row['marks_total'] or 0), 'marks_present': int(row['marks_present'] or 0),
                  **self._journal_phones(row, ctx)}
                 for row in found[:rules.JOURNAL_SEARCH_LIMIT]]
        return {'items': items, 'more': len(found) > rules.JOURNAL_SEARCH_LIMIT}

    def transfer_trainee(self, ctx, group_id, payload):
        """Перевести стажёра в другую группу из журнала группы group_id (владелец 07.12.2026: «если стажера поиск нашел в
        другой группе то будет кнопка перевести его в эту что бы перевести его со всеми отметками»; «в самих группах
        добавить возможность удобно переводить стажеров между группами»). to_group_id — эта же группа (забрать стажёра из
        другой) или другая (отдать своего); без него — эта. Переводят тренер этой группы и руководитель рекрутинга: свою
        группу журнал открывает, чужую — нет, поэтому одна из двух групп — его. Место в группе назначения проверяется, как
        при приглашении; причина не нужна. Отметки журнала едут вместе со стажёром, дата обучения — старт новой группы.
        Возвращает журнал группы group_id."""
        payload = payload or {}
        card_id = _int(payload.get('card_id'))
        now = self._now()
        with self._cursor() as cursor:
            journal_group = self._journal_group(cursor, ctx, group_id)
            to_group_id = _int(payload.get('to_group_id')) or journal_group['id']
            card = queries.get_card(cursor, card_id or 0, lock=True)
            if not card:
                raise HiringError('HIRING_NOT_FOUND', 'Стажёр не найден', 404)
            if card['is_closed'] or card['stage'] not in rules.TRANSFER_STAGES or not card.get('group_id'):
                raise HiringError('HIRING_NOT_TRANSFERABLE', 'Переводят стажёров, которые приглашены на обучение или уже учатся', 409)
            from_id = int(card['group_id'])
            if journal_group['id'] not in (from_id, to_group_id):
                raise _forbidden('Стажёра переводят из своей группы или в свою')
            if to_group_id == from_id:
                raise HiringError('HIRING_SAME_GROUP', 'Стажёр уже в этой группе', 409)
            target = self._training_group(cursor, to_group_id, card['id'])
            source = queries.get_group(cursor, from_id)
            fields = {'group_id': target['id'], 'training_date': None, 'updated_at': now}
            # Как при приглашении: вакансию группа ставит только карточке без вакансии.
            if not card.get('vacancy_id') and target.get('vacancy_id'):
                fields['vacancy_id'] = target['vacancy_id']
            queries.update_card(cursor, card['id'], **fields)
            marks = queries.move_attendance(cursor, card['id'], target['id'])
            queries.add_touch(cursor, card['id'], rules.TOUCH_SYSTEM, rules.TOUCH_GROUP_MOVED,
                              rules.group_moved_text(source['name'] if source else None, target['name'], marks),
                              ctx['user_id'], ctx['name'], now,
                              meta={'group_from': from_id, 'group_to': target['id'], 'marks': marks})
            moved = queries.get_card(cursor, card['id'])
            journal = self._journal(cursor, journal_group, now.date(), ctx)
        self._account_department_after(ctx, card, moved, now)
        return journal

    @staticmethod
    def _check_mark_day(day, journal, now):
        if day not in [item['day'] for item in journal['days']]:
            raise HiringError('HIRING_BAD_DAY', 'Такого дня обучения у группы нет', 409)
        if day > now.date():
            raise HiringError('HIRING_DAY_AHEAD', 'Отметить можно сегодняшний или прошедший день', 409)

    def _mark(self, cursor, ctx, group, card, day, present, now):
        """Записать отметку и её следствие для этапа карточки. Первый «Был» у приглашённого — выход на обучение с этого
        дня (training_by_journal: переход сделал журнал). Сняли «Был» с первого дня обучения — первым становится
        следующий день, где стажёр был; такого нет и на обучение его вывел журнал — отметка была ошибкой: карточка
        снова «Приглашен на обучение», строки об ошибочном выходе в истории не остаётся. Выход, отмеченный кнопкой в
        карточке, журнал назад не возвращает."""
        before = queries.get_attendance(cursor, card['id'], day)
        if before == present:
            return
        queries.set_attendance(cursor, group['id'], card['id'], day, present, ctx['user_id'], ctx['name'], now)
        card_id = card['id']
        started = card.get('training_started_at')
        if present:
            if card['stage'] == rules.INVITED_TRAINING:
                fields = {'stage': rules.ON_TRAINING, 'substage': None, 'training_started_at': day, 'training_by_journal': True,
                          'updated_at': now}
                queries.update_card(cursor, card_id, **fields)
                queries.add_stage(cursor, card_id, rules.ON_TRAINING, None, ctx['user_id'], ctx['name'], now)
                self._after_move(cursor, card, rules.ON_TRAINING, fields, ctx, now)
            elif card['stage'] == rules.ON_TRAINING and (started is None or day < started):
                queries.update_card(cursor, card_id, training_started_at=day, updated_at=now)
            return
        if not before or card['stage'] != rules.ON_TRAINING or started != day:
            return
        attended = [at for at, was in queries.card_attendance(cursor, card_id) if was]
        if attended:
            queries.update_card(cursor, card_id, training_started_at=min(attended), updated_at=now)
        elif card.get('training_by_journal'):
            queries.update_card(cursor, card_id, stage=rules.INVITED_TRAINING, substage=None, training_started_at=None,
                                training_by_journal=False, updated_at=now)
            if not queries.drop_last_stage(cursor, card_id, rules.ON_TRAINING):
                queries.add_stage(cursor, card_id, rules.INVITED_TRAINING, None, ctx['user_id'], ctx['name'], now)

    @staticmethod
    def _training_group(cursor, group_id, card_id):
        """Группа на обучение для приглашения или переноса в неё. Строка группы — под блокировкой: два рекрутера, занимающие
        последнее место, идут по очереди, и второй видит его уже занятым (владелец 18.11.2026: полная группа не принимает).
        Место самой карточки не считается."""
        group = queries.get_group(cursor, group_id or 0, lock=True)
        if not group or group['status'] != 'active':
            raise HiringError('HIRING_BAD_GROUP', 'Такой группы на обучение нет')
        if group.get('capacity') is not None:
            taken = queries.group_seats_taken(cursor, group['id'], exclude_card_id=card_id)
            if taken >= int(group['capacity']):
                raise HiringError('HIRING_GROUP_FULL', 'В группе «%s» мест нет — занято %d из %d. Выберите другую группу' % (
                    group['name'], taken, int(group['capacity'])), 409)
        return group

    def move(self, ctx, card_id, target, payload):
        """Переход по этапам (ТЗ 4.2) со всеми следствиями."""
        payload = payload or {}
        if target not in rules.STAGE_CODES:
            raise HiringError('HIRING_BAD_STAGE', 'Такого этапа нет')
        if target == rules.HIRED:
            # «Отработал 7 дней» ставит сама система на седьмой смене из статусов работы (SZOV-10, 23.11.2026: «проверку
            # смен надо сделать автоматической») — в карточке подтверждать нечего.
            raise HiringError('HIRING_HIRED_AUTO', '«Отработал 7 дней» ставится сам — на седьмой смене по статусам работы', 409)
        if target == rules.IN_WORK:
            # Из пула в работу — только атомарным «Взять в работу» (claim_card): по ЭТАПУ карточки, а не по
            # флагу из тела, иначе любой рекрутер переводил бы чужие контакты в «В работе» без закрепления.
            # Из «Отказа» / «Отсева» — повторная активация (правило с reactivate, только руководитель).
            with self._cursor() as cursor:
                current = self._load_visible(cursor, ctx, card_id)
            if current['stage'] in rules.POOL_STAGES:
                return self.take(ctx, card_id)
        now = self._now()
        caps = self._caps(ctx)
        with self._cursor() as cursor:
            card = self._load_visible(cursor, ctx, card_id, lock=True)
            kinds = rules.actor_kinds(caps, card, ctx['user_id'], ctx.get('trainer_group_ids') or ())
            checked = card
            if rules.TRANSITIONS.get((card['stage'], target), {}).get('contact') and not card.get('substage'):
                # Статус связи ещё не стоит, а с номера WhatsApp найма кандидату уже писали в этом круге — это переписка
                # (владелец 09.11.2026). Отмеченный «Недозвон / не ответил» так не снимается: его снимает ответ кандидата.
                if queries.wa_our_message(cursor, [card.get('phone'), card.get('whatsapp')],
                                          self._wa_contact_since(cursor, card), whatsapp.AUTO_REPLY_GAP):
                    checked = dict(card, substage='whatsapp')
            if rules.TRANSITIONS.get((card['stage'], target), {}).get('operator'):
                checked = dict(checked, has_operator=self.has_operator(card))
            try:
                rule = rules.check_transition(checked, target, kinds, payload=payload, today=now.date())
            except rules.TransitionError as exc:
                raise HiringError(exc.code, exc.message, 403 if exc.code == 'HIRING_FORBIDDEN' else 409)
            fields = {'stage': target, 'substage': None, 'updated_at': now}
            if target in (rules.INVITED_OFFICE, rules.ONLINE_INTERVIEW):
                # Новая встреча — прежние «Пришел» и итог (прошлый круг карточки) к ней не относятся.
                fields.update(substage='expected', interview_id=None, interview_at=None, interview_result=None)
                if target == rules.INVITED_OFFICE:
                    fields['office_visit_at'] = _parse_moment(payload.get('office_visit_at'), 'дату визита')
                else:
                    # Время собеседования онлайн — сразу или позже (reschedule); к назначенному времени — напоминание.
                    fields['online_at'] = _parse_moment(payload.get('online_at'), 'время собеседования онлайн')
                    fields['online_notified'] = None
            elif target == rules.INVITED_TRAINING:
                group = self._training_group(cursor, _int(payload.get('group_id')), card_id)
                fields['group_id'] = group['id']
                # Новое приглашение — дата обучения снова по старту группы: прежний перенос к ней не относится.
                fields['training_date'] = None
                fields['training_by_journal'] = False
                # ФИО и дата рождения стажёра — их спрашивает окно перевода до выбора группы (проверены правилом перехода).
                # Дата необязательна (владелец 07.12.2026): не вписали — остаётся та, что уже есть в карточке.
                full_name, birth_date = rules.trainee_fields(payload, now.date())
                fields['full_name'], fields['birth_date'] = full_name, birth_date or card.get('birth_date')
                if not card.get('vacancy_id') and group.get('vacancy_id'):
                    fields['vacancy_id'] = group['vacancy_id']
            elif target == rules.ON_TRAINING:
                fields['training_started_at'] = (_parse_date(payload.get('training_started_at')) or card.get('training_date')
                                                 or card.get('group_start_date') or now.date())
            elif target == rules.ON_LINE:
                fields['line_started_at'] = _parse_date(payload.get('line_started_at'), 'дату выхода на линию')
            elif target in (rules.REFUSED, rules.DROPPED):
                fields.update(self._closing_fields(cursor, card, target, payload, now))
            if rule.get('reactivate'):
                fields.update(self._reactivation_fields(cursor, ctx, card, payload, now))
            cursor.execute("SAVEPOINT hiring_move")
            try:
                queries.update_card(cursor, card_id, **fields)
            except psycopg2.errors.UniqueViolation:
                cursor.execute("ROLLBACK TO SAVEPOINT hiring_move")
                raise HiringError('HIRING_PHONE_OPEN', 'По этому телефону уже есть открытая карточка', 409)
            cursor.execute("RELEASE SAVEPOINT hiring_move")
            queries.add_stage(cursor, card_id, target, fields.get('substage'), ctx['user_id'], ctx['name'], now)
            if target == rules.NO_RESPONSE:
                # «Не пришел» (схема 04.12.2026): в «Не отвечает звонок/чат» до активности кандидата — сообщение в
                # WhatsApp, дозвон или повторный отклик вернут карточку «В работу» (_back_to_work).
                visit = card.get('office_visit_at')
                queries.add_touch(cursor, card_id, rules.TOUCH_SYSTEM, rules.TOUCH_NO_SHOW,
                                  'Не пришёл в офис%s — в «%s»' % (visit.strftime(' %d.%m %H:%M') if visit else '',
                                                                 rules.STAGE_LABELS[rules.NO_RESPONSE]),
                                  ctx['user_id'], ctx['name'], now)
            self._after_move(cursor, card, target, fields, ctx, now)
            issued = self._attach_account(cursor, ctx, card, fields, now) if target == rules.INVITED_TRAINING else None
            moved = queries.get_card(cursor, card_id)
        self._account_after(ctx, moved, target, now)
        if issued and issued.get('password'):
            # Логин и пароль только что созданной учётки — их показывают один раз, в ответе на перевод.
            moved['account_issued'] = {'login': issued['login'], 'password': issued['password']}
        return moved

    # ─── Стажёрская учётка карточки (accounts.py) ─────────────────────────────
    # Владелец 04.12.2026: при переводе на обучение «стажеру должен создаться стажерский аккаунт… и прикрепиться»;
    # срок — «пока идёт обучение»; «должна быть возможность их перевести на обычный операторский аккаунт что бы привязка
    # к расчет кол-во отработанных дней была правильная». Операторской её делает СВ (17.12.2026, trainee_settled): до
    # этого воронка превращала её в операторскую сама, и оставались операторы без группы, супервайзера и SIP.

    def has_accounts(self):
        return self._accounts is not None

    def has_operator(self, card):
        """Есть ли у кандидата действующий аккаунт сотрудника — прикреплённый к карточке или заведённый отдельно с тем же
        телефоном. Без него на линию не выходят (rules.TRANSITIONS). Воронка без учёток не знает — не мешает."""
        if self._accounts is None:
            return True
        own = accounts.state(self._accounts.get(card.get('employee_user_id')))
        if own in ('operator', 'other'):
            return True
        return self._accounts.find_employee_by_phone(rules.phone_key(card.get('phone')),
                                                     exclude_id=card.get('employee_user_id')) is not None

    def _attach_account(self, cursor, ctx, card, fields, now):
        """Учётка стажёра карточки, приглашённой на обучение: создать (или открыть прежнюю) и прикрепить к карточке.
        Вызывается последним шагом перехода: отказ учётки (ФИО занято) отменяет весь переход."""
        if self._accounts is None:
            return None
        name = fields['full_name']
        # Два перевода с одним ФИО разом идут по очереди: второй увидит учётку первого, а не заведёт её дважды.
        cursor.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ('hiring:trainee:' + ' '.join(name.lower().split()),))
        moved = queries.get_card(cursor, card['id'])
        try:
            account = self._accounts.ensure(
                account_id=card.get('employee_user_id'), full_name=name, birth_date=fields['birth_date'],
                department_id=moved.get('department_id'), hire_date=moved.get('group_start_date') or now.date(), by=ctx['user_id'],
                in_use=lambda user_id: queries.card_of_employee(cursor, user_id, exclude_card_id=card['id']) is not None)
        except accounts.AccountError as exc:
            raise HiringError(exc.code, exc.message, 409)
        if account['id'] != card.get('employee_user_id'):
            queries.update_card(cursor, card['id'], employee_user_id=account['id'])
        text = ('Создана учётка стажёра: %s' if account['created'] else
                'Прикреплена учётка стажёра, заведённая раньше: %s' if account.get('adopted') else
                'Вход стажёрской учётки открыт снова: %s' if account['reopened'] else None)
        if text:
            queries.add_touch(cursor, card['id'], rules.TOUCH_SYSTEM, rules.TOUCH_ACCOUNT, text % account['login'],
                              ctx['user_id'], ctx['name'], now)
        return account

    def _account_note(self, card_id, ctx, text, now):
        with self._cursor() as cursor:
            queries.add_touch(cursor, card_id, rules.TOUCH_SYSTEM, rules.TOUCH_ACCOUNT, text, ctx['user_id'], ctx['name'], now)

    def _account_after(self, ctx, card, target, now):
        """Учётка после записанного перехода карточки: отказ, отсев и возврат в пул закрывают вход стажёра; на линию
        карточку руками переводят тому, кому аккаунт уже завели отдельно, — она переходит на него. Сбой учётки переход не
        отменяет — причина остаётся строкой в ленте карточки."""
        user_id = card.get('employee_user_id')
        if self._accounts is None or not user_id:
            return
        try:
            if target in (rules.REFUSED, rules.DROPPED) or target in rules.POOL_STAGES:
                if self._accounts.close(user_id, ctx['user_id']):
                    self._account_note(card['id'], ctx, 'Вход стажёрской учётки закрыт', now)
            elif target == rules.ON_LINE:
                # Учётку сотрудника этому человеку уже завели вручную (тот же телефон): смены считаются по ней, вторая
                # учётка ему не нужна — стажёрская закрывается.
                own = self._accounts.get(user_id)
                employee = self._accounts.find_employee_by_phone(rules.phone_key(card.get('phone')), exclude_id=user_id)
                if employee and own and own['role'] == accounts.ROLE_TRAINEE:
                    with self._cursor() as cursor:
                        queries.update_card(cursor, card['id'], employee_user_id=employee['id'])
                    self._accounts.close(user_id, ctx['user_id'])
                    self._account_note(card['id'], ctx, 'У кандидата уже есть учётка сотрудника %s — смены считаются по ней, '
                                                        'стажёрская учётка закрыта' % employee['login'], now)
        except accounts.AccountError as exc:
            self._account_note(card['id'], ctx, exc.message, now)
        except Exception:  # noqa: BLE001
            log.exception('hiring: учётка карточки %s после перехода в %s не обновилась', card['id'], target)
            self._account_note(card['id'], ctx, 'Учётка стажёра не обновилась — проверьте её в карточке', now)

    def _manages_account(self, ctx, card):
        """Учёткой стажёра распоряжаются закреплённый рекрутер, руководитель и тренер группы карточки."""
        kinds = rules.actor_kinds(self._caps(ctx), card, ctx['user_id'], ctx.get('trainer_group_ids') or ())
        return bool(kinds & {'owner', 'lead', 'trainer'})

    def account_brief(self, ctx, card):
        """Учётка карточки для экрана: {'login', 'state', 'can_password', 'can_delete'} или None — учётки нет либо
        человек ею не распоряжается. state: trainee — стажёрская, operator — операторская, closed — вход закрыт."""
        if self._accounts is None or not card.get('employee_user_id') or not self._manages_account(ctx, card):
            return None
        account = self._accounts.get(card['employee_user_id'])
        state = accounts.state(account)
        if not state:
            return None
        trainee = state == 'trainee' and not card.get('is_closed')
        return {'login': account['login'], 'state': state, 'can_password': trainee,
                'can_delete': state == 'trainee' and self._deletes_account(ctx, card)}

    def _deletes_account(self, ctx, card):
        """Удалить учётку стажёра могут тренер группы карточки и руководитель рекрутинга (владелец 10.12.2026: «у тренера
        должна быть возможность…»)."""
        kinds = rules.actor_kinds(self._caps(ctx), card, ctx['user_id'], ctx.get('trainer_group_ids') or ())
        return bool(kinds & {'lead', 'trainer'})

    def delete_trainee_account(self, ctx, card_id):
        """Удалить учётку стажёра (владелец 10.12.2026: «у тренера должна быть возможность в любой момент удалить аккаунт
        стажера деактивировав его (обязательно с подтверждением с ожиданием 5 сек)»; подтверждение с ожиданием — на
        экране). Учётка деактивируется: вход закрыт, открытые входы гаснут, в «Учёте сотрудников» её больше нет среди
        действующих. Запись учётки с её историей остаётся, карточка кандидата, группа и отметки журнала не меняются;
        повторное приглашение на обучение откроет вход снова, как после отказа. Удаляют тренер группы
        карточки и руководитель — на любом этапе, только стажёрскую учётку: операторскую ведут в «Учёте сотрудников».
        Возвращает карточку."""
        now = self._now()
        with self._cursor() as cursor:
            card = self._load_visible(cursor, ctx, card_id)
        if not self._deletes_account(ctx, card):
            raise _forbidden('Учётку стажёра удаляют тренер его группы и руководитель рекрутинга')
        if self._accounts is None or not card.get('employee_user_id'):
            raise HiringError('HIRING_NO_ACCOUNT', 'У карточки нет стажёрской учётки', 409)
        account = self._accounts.get(card['employee_user_id'])
        state = accounts.state(account)
        if state == 'closed':
            raise HiringError('HIRING_ACCOUNT_CLOSED', 'Учётка уже удалена — вход закрыт', 409)
        if state != 'trainee':
            raise HiringError('HIRING_ACCOUNT_NOT_TRAINEE', 'Учётка уже не стажёрская — её ведут в «Учёте сотрудников»', 409)
        if self._accounts.close(account['id'], ctx['user_id']):
            self._account_note(card['id'], ctx, 'Учётка стажёра удалена: %s — вход закрыт' % account['login'], now)
        with self._cursor() as cursor:
            return queries.get_card(cursor, card['id'])

    def _account_card(self, ctx, card_id):
        with self._cursor() as cursor:
            card = self._load_visible(cursor, ctx, card_id)
        if self._accounts is None or not card.get('employee_user_id'):
            raise HiringError('HIRING_NO_ACCOUNT', 'У карточки нет стажёрской учётки', 409)
        if not self._manages_account(ctx, card):
            raise _forbidden('Учёткой стажёра распоряжаются закреплённый рекрутер, руководитель и тренер группы')
        if card['is_closed']:
            raise HiringError('HIRING_CLOSED', 'Карточка завершена', 409)
        return card

    def account_password(self, ctx, card_id):
        """Новый пароль стажёрской учётки карточки — прежний перестаёт действовать. Отдаёт {'login', 'password'}."""
        card = self._account_card(ctx, card_id)
        try:
            issued = self._accounts.issue_password(card['employee_user_id'])
        except accounts.AccountError as exc:
            raise HiringError(exc.code, exc.message, 409)
        self._account_note(card['id'], ctx, 'Выдан новый пароль учётки стажёра', self._now())
        return issued

    # ─── Стажёра оформили оператором в «Учёте сотрудников» ────────────────────
    # Владелец 17.12.2026: СВ, добавляя оператора, выбирает стажёра, дозаполняет данные и переводит его учётку в
    # операторскую (employees/trainees.py, db.promote_trainee_to_operator). Карточка кандидата идёт следом — сама, без
    # тренера: «Вышел на линию» — это и есть операторский аккаунт, раньше него на линию не выходят.

    def trainee_settled(self, user_id, *, line_date, department_id, by, by_name, employee=None, group_name=None):
        """Стажёра с учёткой user_id оформили сотрудником: его карточка — «Вышел на линию» с line_date (дата найма из
        формы). Приглашённый, которого тренер ещё не отметил в журнале, проходит и «Вышел на обучение» — иначе отчёт
        показал бы на линии больше, чем училось. Уже вышедший на линию этап и дату не меняет. department_id — отдел, куда
        оформили: вакансия карточки была другого отдела — становится вакансией этого (_vacancy_for). employee — {'id',
        'login'}: у человека уже была учётка сотрудника, карточка переходит на неё, а лишняя закрывается.
        Возвращает {'card_id', 'moved'} или None — карточки у учётки нет."""
        now = self._now()
        ctx = {'user_id': by, 'name': by_name}
        with self._cursor() as cursor:
            card_id = queries.card_of_trainee(cursor, user_id)
            card = queries.get_card(cursor, card_id, lock=True) if card_id else None
            if card:
                if employee:
                    queries.update_card(cursor, card_id, employee_user_id=employee['id'], updated_at=now)
                vacancy = self._vacancy_for(cursor, card, department_id)
                if vacancy:
                    queries.update_card(cursor, card_id, vacancy_id=vacancy['id'], updated_at=now)
                    self._vacancy_note(cursor, ctx, card, vacancy, now)
                where = ', группа «%s»' % group_name if group_name else ''
                text = ('Уже работает под учёткой %s%s — смены считаются по ней, стажёрская закрыта' % (employee['login'], where) if employee
                        else 'Оформлен оператором%s' % where)
                queries.add_touch(cursor, card_id, rules.TOUCH_SYSTEM, rules.TOUCH_ACCOUNT, text, by, by_name, now)
                moved = card['stage'] in (rules.INVITED_TRAINING, rules.ON_TRAINING)
                if card['stage'] == rules.INVITED_TRAINING:
                    started = min(day for day in (card.get('training_date') or card.get('group_start_date'), line_date) if day)
                    queries.update_card(cursor, card_id, stage=rules.ON_TRAINING, substage=None, training_started_at=started)
                    queries.add_stage(cursor, card_id, rules.ON_TRAINING, None, by, by_name, now)
                if moved:
                    fields = {'stage': rules.ON_LINE, 'substage': None, 'line_started_at': line_date, 'updated_at': now}
                    queries.update_card(cursor, card_id, **fields)
                    queries.add_stage(cursor, card_id, rules.ON_LINE, None, by, by_name, now)
                    self._after_move(cursor, card, rules.ON_LINE, fields, ctx, now)
                elif employee and self._counts_shifts(card):
                    self._sync_card_shifts(cursor, queries.get_card(cursor, card_id), now)
        if employee and self._accounts is not None:
            self._accounts.retire(user_id, by)
        return {'card_id': card_id, 'moved': moved} if card else None

    @staticmethod
    def _vacancy_for(cursor, card, department_id):
        """Вакансия отдела, в который оформили стажёра, если нынешняя — другого: вакансия группы, где он учился, либо
        единственная действующая вакансия этого отдела. Не из чего выбрать — None, вакансия карточки остаётся."""
        if not department_id or card.get('department_id') == int(department_id) or card['stage'] not in rules.VACANCY_STAGES:
            return None
        group = queries.get_group(cursor, card['group_id']) if card.get('group_id') else None
        own = [row for row in queries.list_vacancies(cursor, active_only=True) if row['department_id'] == int(department_id)]
        by_group = [row for row in own if group and row['id'] == group.get('vacancy_id')]
        return (by_group or (own if len(own) == 1 else [None]))[0]

    def _closing_fields(self, cursor, card, target, payload, now):
        initiator = payload.get('initiator')
        reason = queries.get_reason(cursor, _int(payload.get('reason_id')) or 0)
        wanted_kind = rules.REASON_KIND_FOR.get((target, initiator))
        if not reason or reason['kind'] != wanted_kind:
            raise HiringError('HIRING_BAD_REASON', 'Причина не из списка этого инициатора')
        comment = _text(payload.get('comment'), 4000)
        if reason['requires_comment'] and not comment:
            raise HiringError('HIRING_NEED_COMMENT', 'Для «Другое» нужен комментарий')
        fields = {
            'substage': initiator, 'close_initiator': initiator, 'close_reason_id': reason['id'],
            'close_reason_text': reason['name'], 'close_comment': comment, 'is_closed': True, 'closed_at': now,
            'next_contact_at': None,
        }
        if target == rules.DROPPED:
            fields['close_stage'] = rules.drop_stage_for(card['stage'])
            fields['close_day'] = _int(payload.get('day'))
        return fields

    def _reactivation_fields(self, cursor, ctx, card, payload, now):
        """Повторная активация (ТЗ 4.2): закрепление сохраняется или назначается заново."""
        recruiter_id = _int(payload.get('recruiter_id')) or card.get('recruiter_id')
        if not recruiter_id:
            raise HiringError('HIRING_NEED_RECRUITER', 'Укажите рекрутера, за которым закрепить карточку')
        # Та же проверка, что у reassign: закрепить можно только за действующим рекрутером или руководителем.
        if recruiter_id not in set(queries.recruiter_user_ids(cursor)) | set(queries.lead_user_ids(cursor)):
            raise HiringError('HIRING_BAD_RECRUITER', 'Этот человек не рекрутер')
        return {
            'recruiter_id': recruiter_id, 'is_closed': False, 'closed_at': None, 'close_initiator': None,
            'close_reason_id': None, 'close_reason_text': None, 'close_stage': None, 'close_day': None,
            'close_comment': None, 'hired_at': None, 'hired_by': None, 'reactivations': int(card['reactivations'] or 0) + 1,
            'taken_at': now, 'no_answer_streak': 0, 'last_touch_at': None,
            # Новый круг: встречи прошлого (визит, собеседование онлайн, итог) к нему не относятся.
            **_MEETING_RESET,
        }

    def _after_move(self, cursor, card, target, fields, ctx, now):
        card_id = card['id']
        if target == rules.ON_LINE:
            queries.upsert_motivation(cursor, card_id, card.get('recruiter_id'), rules.MOTIVATION_PENDING, now)
            fresh = queries.get_card(cursor, card_id)
            notices.on_line(cursor, fresh, now)
            # Учётка сотрудника и смены по статусам — сразу, не дожидаясь джобы.
            self._sync_card_shifts(cursor, fresh, now)
        elif target == rules.DROPPED:
            if queries.get_motivation(cursor, card_id):
                queries.set_motivation(cursor, card_id, now, status=rules.MOTIVATION_CANCELLED,
                                       cancel_reason='Отсев до 7 смен', cancelled_at=now, cancelled_by=ctx['user_id'])
        if target == rules.IN_WORK and fields.get('recruiter_id'):
            queries.release_assignments(cursor, card_id, now)
            queries.add_assignment(cursor, card_id, fields['recruiter_id'], 'reactivate', ctx['user_id'], ctx['name'], now)
            if queries.get_motivation(cursor, card_id):
                queries.set_motivation(cursor, card_id, now, status=rules.MOTIVATION_PENDING, cancel_reason=None,
                                       cancelled_at=None, cancelled_by=None, confirmed_at=None, confirmed_by=None)

    def reassign(self, ctx, card_id, recruiter_id, comment=None):
        """Переназначить или вернуть в пул — руководитель рекрутинга, с причиной (ТЗ 7.1)."""
        if not access.can_manage(ctx):
            raise _forbidden('Переназначает руководитель рекрутинга')
        comment = _text(comment, 1000)
        if not comment:
            raise HiringError('HIRING_NEED_COMMENT', 'Укажите причину')
        now = self._now()
        with self._cursor() as cursor:
            card = queries.get_card(cursor, card_id, lock=True)
            if not card:
                raise HiringError('HIRING_NOT_FOUND', 'Карточка не найдена', 404)
            if card['is_closed']:
                raise HiringError('HIRING_CLOSED', 'Карточка завершена', 409)
            old = card.get('recruiter_id')
            new = _int(recruiter_id)
            if new and new not in set(queries.recruiter_user_ids(cursor)) | set(queries.lead_user_ids(cursor)):
                raise HiringError('HIRING_BAD_RECRUITER', 'Этот человек не рекрутер')
            queries.release_assignments(cursor, card_id, now)
            if new:
                fields = {'recruiter_id': new, 'updated_at': now}
                if card['stage'] in rules.POOL_STAGES:
                    fields.update({'stage': rules.IN_WORK, 'substage': None, 'taken_at': now})
                    queries.add_stage(cursor, card_id, rules.IN_WORK, None, ctx['user_id'], ctx['name'], now)
                    cursor.execute("UPDATE hiring_cards SET candidate_no = COALESCE(candidate_no, nextval('hiring_candidate_no_seq')) WHERE id = %s",
                                   (int(card_id),))
                queries.update_card(cursor, card_id, **fields)
                queries.add_assignment(cursor, card_id, new, 'reassign', ctx['user_id'], ctx['name'], now, comment)
                # Ожидающее начисление (кандидат на линии) переезжает к новому рекрутеру — мотивация
                # засчитывается тому, за кем карточка закреплена в момент подтверждения 7 смен (ТЗ 7.2).
                motivation = queries.get_motivation(cursor, card_id)
                if motivation and motivation['status'] == rules.MOTIVATION_PENDING:
                    queries.set_motivation(cursor, card_id, now, recruiter_id=new)
            else:
                if card['stage'] not in rules.RELEASABLE_STAGES:
                    raise HiringError('HIRING_NOT_RETURNABLE', 'В пул возвращаются карточки до выхода на обучение', 409)
                pool = rules.pool_stage_for(card['kind'])
                queries.update_card(cursor, card_id, stage=pool, substage=None, recruiter_id=None, next_contact_at=None,
                                    group_id=None, training_date=None, updated_at=now, **_MEETING_RESET)
                queries.add_stage(cursor, card_id, pool, None, ctx['user_id'], ctx['name'], now)
                queries.add_assignment(cursor, card_id, None, 'release', ctx['user_id'], ctx['name'], now, comment)
            notices.reassigned(cursor, card, old, new, now, comment)
            moved = queries.get_card(cursor, card_id)
        if not new:
            self._account_after(ctx, moved, moved['stage'], now)
        return moved

    # ─── Смены на линии — из статусов работы (владелец 30.10.2026) ───────────
    # Руками смены не ведутся: кандидат, вышедший на линию, — это сотрудник в «Учете сотрудников»
    # с тем же телефоном, а его дни по статусам работы считает «Учет часов» (daily_hours.work_time).
    # День, где отработано не меньше SHIFT_MIN_HOURS, — смена. Седьмая сама ставит «Отработал 7 дней» (рекрутеру),
    # десятая — «Отработал 10 дней» (тренеру): без подтверждения в карточке (SZOV-10, 23.11.2026).

    def _employee_for_card(self, cursor, card):
        """Учётка сотрудника, в которого превратился кандидат, — по телефону; найденная запоминается."""
        if card.get('employee_user_id'):
            return int(card['employee_user_id'])
        key = rules.phone_key(card.get('phone'))
        employee = queries.employee_by_phone_key(cursor, key) if key else None
        if not employee:
            return None
        queries.update_card(cursor, card['id'], employee_user_id=employee['id'])
        return int(employee['id'])

    def _sync_card_shifts(self, cursor, card, now):
        """Смены одной карточки из daily_hours её сотрудника и зачёт категорий по ним. Возвращает (сотрудник найден,
        смен, засчитанные категории)."""
        employee_id = self._employee_for_card(cursor, card)
        before = int(card.get('shifts_done') or 0)
        if not employee_id or not queries.daily_hours_table_exists(cursor):
            return bool(employee_id), before, []
        since = card.get('line_started_at') or (card['taken_at'].date() if card.get('taken_at') else now.date())
        days = queries.worked_days(cursor, employee_id, since, now.date(), rules.SHIFT_MIN_HOURS)
        total = queries.replace_auto_shifts(cursor, card['id'], days, now)
        if total != before:
            queries.update_card(cursor, card['id'], shifts_done=total, updated_at=now)
        return True, total, self._credit_shifts(cursor, card, total, now)

    def _credit_shifts(self, cursor, card, total, now):
        """«Отработал 7 дней» и «Отработал 10 дней» — одной функцией и одной транзакцией по фактическому числу смен
        (SZOV-10: «одна функция, которая выполняется как единый процесс»). Седьмая смена закрывает найм и засчитывает
        мотивацию закреплённому рекрутеру, десятая отмечает категорию тренера группы. Восемь-девять смен — рекрутеру 7
        засчитаны, тренеру 10 нет; не дошёл до десяти — ничего не отклоняется. Возвращает засчитанные категории."""
        credits = rules.shift_credits(card['stage'], card.get('hired10_at'), total)
        card_id = card['id']
        if rules.HIRED in credits:
            queries.update_card(cursor, card_id, stage=rules.HIRED, substage=None, hired_at=now, hired_by=None,
                                is_closed=True, closed_at=now, updated_at=now)
            queries.add_stage(cursor, card_id, rules.HIRED, None, None, 'Система', now)
            queries.upsert_motivation(cursor, card_id, card.get('recruiter_id'), rules.MOTIVATION_COUNTED, now)
            queries.set_motivation(cursor, card_id, now, confirmed_at=now, confirmed_by=None, status=rules.MOTIVATION_COUNTED)
            notices.motivation_counted(cursor, card, card.get('recruiter_id'), now)
        if rules.HIRED_10 in credits:
            queries.update_card(cursor, card_id, hired10_at=now, updated_at=now)
            queries.add_stage(cursor, card_id, rules.HIRED_10, None, None, 'Система', now)
            notices.trainer_counted(cursor, card, now)
        if credits:
            log.info('hiring: карточка %s, смен %s — засчитано: %s', card_id, total, ', '.join(credits))
        return credits

    def sync_shifts(self, now=None):
        """Джоба раз в полчаса: смены карточек на линии и «Отработал 7 дней» до десятой — из статусов работы, с зачётом
        категорий. Сводка: карточек, с учёткой, смен, засчитано «7 дней» и «10 дней»."""
        now = now or self._now()
        summary = {'cards': 0, 'matched': 0, 'shifts': 0, 'hired': 0, 'hired_10': 0}
        with self._cursor() as cursor:
            cards = queries.shift_cards(cursor)
        for card in cards:
            with self._cursor() as cursor:
                fresh = queries.get_card(cursor, card['id'], lock=True)
                if not fresh or not self._counts_shifts(fresh):
                    continue
                matched, total, credits = self._sync_card_shifts(cursor, fresh, now)
            summary['cards'] += 1
            summary['matched'] += int(matched)
            summary['shifts'] += total
            summary['hired'] += int(rules.HIRED in credits)
            summary['hired_10'] += int(rules.HIRED_10 in credits)
        return summary

    @staticmethod
    def _counts_shifts(card):
        """Карточке ещё считаются смены: на линии — до «7 дней», в «7 днях» — до «10 дней»."""
        if card['stage'] == rules.ON_LINE:
            return not card['is_closed']
        return card['stage'] == rules.HIRED and not card.get('hired10_at')

    # ─── Звонки из телефонии Binotel (владелец 30.10.2026) ───────────────────

    def on_binotel_call(self, fields, matched=False):
        """Наблюдатель вебхука «API Call Completed» раздела «Удаленный КЦ»: звонок с линии рекрутера
        (или входящий на неё) ложится в карточку кандидата с исходом, длительностью и записью.
        Звонки обзвона (matched) — не наши."""
        if matched:
            return None
        call = calls.from_webhook(fields)
        if not call:
            return None
        with self._calls_lock:
            with self._cursor() as cursor:
                call_id, _created = self._record_call(cursor, call, source='webhook', now=self._now())
                return call_id

    def _record_call(self, cursor, call, *, source, now):
        """Один звонок → строка hiring_calls и касание в ленте карточки. Возвращает (id звонка, новый ли);
        (None, False) — звонок не к нам: линия не рекрутера, номер без карточки, звонок ещё идёт."""
        if not call.get('external_phone'):
            return None, False
        result = calls.map_result(call.get('disposition'))
        if not result:
            return None, False
        seat = queries.recruiter_by_line(cursor, call['internal_number'])
        if not seat:
            return None, False
        known = queries.get_call_by_general_id(cursor, call['general_call_id'])
        recording = calls.recording_state(call)
        if known:
            # Вебхук дошёл после истории (или наоборот): исход тот же, длительность — большая.
            if known['result'] != result or int(call['billsec']) > int(known['billsec'] or 0):
                queries.update_call_outcome(cursor, known['id'], call['disposition'], result, call['billsec'],
                                            call['waitsec'], recording, now)
                if known.get('touch_id'):
                    queries.update_touch(cursor, known['touch_id'], result=calls.touch_result(call),
                                         body=calls.touch_body(call), duration_sec=int(call['billsec']))
            return known['id'], False
        card = queries.card_for_call(cursor, call['external_phone'], seat['user_id'])
        if not card:
            return None, False
        call_id = queries.insert_call(cursor, call, card['id'], seat['user_id'], seat['department_id'], result, recording,
                                      source, now)
        if not call_id:
            return None, False
        started = call.get('started_at') or now
        meta = {'general_call_id': call['general_call_id'], 'direction': call['direction'], 'line': call['internal_number'],
                'disposition': call['disposition'], 'result': result, 'waitsec': call['waitsec'], 'recording': recording,
                'source': source}
        # Ручная отметка после «Позвонить» рядом по времени — тот же звонок: дописываем её, а не дублируем.
        manual = queries.manual_call_touch(cursor, card['id'], seat['user_id'], started, calls.MERGE_WINDOW_MINUTES)
        if manual:
            body = calls.touch_body(call) + (('\n' + manual['body']) if manual.get('body') else '')
            queries.update_touch(cursor, manual['id'], result=calls.touch_result(call), body=body,
                                 duration_sec=int(call['billsec']), meta=meta)
            touch_id = manual['id']
        else:
            touch_id = queries.add_touch(cursor, card['id'], rules.TOUCH_CALL, calls.touch_result(call),
                                         calls.touch_body(call), seat['user_id'], queries.user_name(cursor, seat['user_id']),
                                         started, duration_sec=int(call['billsec']), meta=meta)
        queries.link_call_touch(cursor, call_id, touch_id)
        fields = {'updated_at': now}
        if not card['is_closed']:
            fields['last_touch_at'] = max(started, card.get('last_touch_at') or started)
            # Ручная отметка с исходом уже решила подстатус; отметка «ждём телефонию» (без исхода) — нет.
            if card['stage'] == rules.IN_WORK and (not manual or not manual.get('result')):
                talked = calls.talked(call)
                fields['substage'] = rules.call_substage(card.get('substage'), talked)
                fields['no_answer_streak'] = 0 if talked else int(card['no_answer_streak'] or 0) + 1
        queries.update_card(cursor, card['id'], **fields)
        if card['stage'] == rules.NO_RESPONSE and not card['is_closed'] and calls.talked(call):
            self._back_to_work(cursor, card, 'dial', 'Дозвонились', now)
        return call_id, True

    @staticmethod
    def _keep_recruiter_phones_regular(dial_list, lines):
        """Рекрутер на линии удалённого КЦ — обычная учётка iCore Phone, не обзвон (владелец
        30.10.2026): отдел линии включает режим обзвона всем своим, а персональное «выключено»
        сильнее отдела. Ставится при посадке; здесь — страховка для посаженных раньше."""
        for line in lines:
            try:
                if dial_list.user_setting(line['user_id']) is not False:
                    dial_list.save_user_setting(line['user_id'], False)
                    log.info('hiring: у рекрутера %s на линии %s выключен режим обзвона телефона',
                             line['user_id'], line['internal_number'])
            except Exception:  # noqa: BLE001
                log.exception('hiring: не удалось выключить обзвон рекрутеру %s', line['user_id'])

    def adopt_orphan_pending_calls(self, now=None):
        """Касания «ждём исход», мимо которых телефония завела свою запись (так было до правки слияния
        30.10.2026: искали только отметки рекрутера линии): звонок переезжает в ожидание — исход,
        длительность, запись, комментарий сохраняются, лишняя запись удаляется. Возвращает число."""
        now = now or self._now()
        adopted = 0
        with self._calls_lock:
            with self._cursor() as cursor:
                for row in queries.orphan_pending_calls(cursor, now - timedelta(minutes=2), calls.MERGE_WINDOW_MINUTES):
                    body = (row['body'] or '') + (('\n' + row['pending_body']) if row.get('pending_body') else '')
                    queries.update_touch(cursor, row['pending_id'], result=row['result'], body=body,
                                         duration_sec=row['duration_sec'], meta=row['meta'])
                    queries.link_call_touch(cursor, row['call_id'], row['pending_id'])
                    queries.delete_touch(cursor, row['touch_id'])
                    adopted += 1
        if adopted:
            log.info('hiring: %d ожидающих касаний получили исход из записей телефонии', adopted)
        return adopted

    def sync_call_history(self, now=None):
        """Добор звонков по линиям рекрутеров из истории Binotel (вебхук мог не дойти). Раз в десять
        минут, окно с перекрытием; первый раз — сутки. Возвращает число записанных звонков."""
        now = now or self._now()
        self.adopt_orphan_pending_calls(now)
        dial_list = self._dial_list_service()
        if dial_list is None:
            return 0
        with self._cursor() as cursor:
            lines = queries.recruiter_lines(cursor)
            state = queries.get_integration(cursor, 'binotel') or {}
        if not lines:
            return 0
        self._keep_recruiter_phones_regular(dial_list, lines)
        last = (state.get('cursor') or {}).get('synced_at')
        since = datetime.fromisoformat(last) - timedelta(minutes=calls.HISTORY_OVERLAP_MINUTES) if last \
            else now - timedelta(hours=calls.HISTORY_FIRST_HOURS)
        tz = rules.ALMATY
        start_ts = int(since.replace(tzinfo=tz).timestamp())
        stop_ts = int(now.replace(tzinfo=tz).timestamp())
        recorded = 0
        problems = []
        for line in lines:
            try:
                client = dial_list.client_for_department(line['department_id'])
                history = client.list_calls_by_internal_number(line['internal_number'], start_ts, stop_ts)
            except Exception as exc:  # noqa: BLE001
                problems.append('линия %s: %s' % (line['internal_number'], str(exc)[:120]))
                continue
            with self._calls_lock:
                with self._cursor() as cursor:
                    for raw in history:
                        call = calls.from_history(raw)
                        if call and self._record_call(cursor, call, source='history', now=now)[1]:
                            recorded += 1
        with self._cursor() as cursor:
            queries.set_integration(cursor, 'binotel', now, state='ok' if not problems else 'error', ok=not problems,
                                    error=('; '.join(problems)[:500] or None),
                                    cursor_value={'synced_at': now.isoformat(timespec='seconds')}, received=recorded)
        return recorded

    def recording_url(self, ctx, call_id):
        """Ссылка на запись разговора у Binotel (подписанная, живёт около часа) — тому, кто видит карточку."""
        with self._cursor() as cursor:
            call = queries.get_call(cursor, call_id)
            if not call:
                raise HiringError('HIRING_NOT_FOUND', 'Звонок не найден', 404)
            self._load_visible(cursor, ctx, call['card_id'])
        if call['result'] != 'answered' or int(call['billsec'] or 0) <= 0:
            raise HiringError('HIRING_NO_RECORDING', 'Разговора не было — записи нет', 404)
        dial_list = self._dial_list_service()
        if dial_list is None or not call.get('department_id'):
            raise HiringError('HIRING_LINES_OFF', 'Записи недоступны: раздел «Удаленный КЦ» не подключён', 503)
        try:
            url = dial_list.client_for_department(call['department_id']).get_call_record_url(call['general_call_id'])
        except Exception as exc:  # noqa: BLE001
            log.warning('hiring: запись %s недоступна: %s', call['general_call_id'], exc)
            raise HiringError('HIRING_RECORDING_UNAVAILABLE', 'АТС не отдала запись. Попробуйте позже', 502)
        if not url:
            raise HiringError('HIRING_RECORDING_NOT_READY', 'Запись ещё не готова у АТС. Попробуйте через минуту', 404)
        return {'call_id': call['id'], 'url': url, 'billsec': int(call['billsec'] or 0)}

    def set_motivation(self, ctx, card_id, status, reason=None):
        """Выплачено / отмена с причиной — руководитель рекрутинга."""
        if not access.can_manage(ctx):
            raise _forbidden()
        now = self._now()
        with self._cursor() as cursor:
            row = queries.get_motivation(cursor, card_id)
            if not row:
                raise HiringError('HIRING_NOT_FOUND', 'Начисления по карточке нет', 404)
            if status == rules.MOTIVATION_PAID:
                if row['status'] != rules.MOTIVATION_COUNTED:
                    raise HiringError('HIRING_BAD_MOTIVATION', 'Выплачивается только засчитанное', 409)
                queries.set_motivation(cursor, card_id, now, status=status, paid_at=now, paid_by=ctx['user_id'])
            elif status == rules.MOTIVATION_CANCELLED:
                reason = _text(reason, 500)
                if not reason:
                    raise HiringError('HIRING_NEED_COMMENT', 'Отмена — с причиной')
                queries.set_motivation(cursor, card_id, now, status=status, cancel_reason=reason, cancelled_at=now,
                                       cancelled_by=ctx['user_id'])
            else:
                raise HiringError('HIRING_BAD_MOTIVATION', 'Статус меняется только на «Выплачено» или «Отменено»')
            return queries.get_motivation(cursor, card_id)

    def deactivate_person(self, ctx, user_id):
        """Отключить рекрутера: его открытые карточки — в пул (ТЗ 7.1)."""
        if not access.can_manage(ctx):
            raise _forbidden()
        now = self._now()
        returned = 0
        with self._cursor() as cursor:
            queries.deactivate_person(cursor, user_id, now)
            for card in queries.cards_of_recruiter_open(cursor, user_id):
                pool = rules.pool_stage_for(card['kind'])
                queries.release_assignments(cursor, card['id'], now)
                queries.update_card(cursor, card['id'], stage=pool, substage=None, recruiter_id=None, next_contact_at=None,
                                    group_id=None, training_date=None, updated_at=now, **_MEETING_RESET)
                queries.add_stage(cursor, card['id'], pool, None, ctx['user_id'], ctx['name'], now)
                queries.add_assignment(cursor, card['id'], None, 'recruiter_off', ctx['user_id'], ctx['name'], now)
                returned += 1
        return returned

    # ─── Планировщик ─────────────────────────────────────────────────────────

    def auto_return(self, now=None):
        """Без касаний месяц — карточка сама возвращается в пул, рекрутер и руководитель узнают (ТЗ 7.1, 8.3)."""
        now = now or self._now()
        deadline = rules.idle_deadline(now)
        telegram = []
        returned = 0
        with self._cursor() as cursor:
            for card in queries.idle_cards(cursor, deadline):
                pool = rules.pool_stage_for(card['kind'])
                recruiter_id = card.get('recruiter_id')
                queries.release_assignments(cursor, card['id'], now)
                queries.update_card(cursor, card['id'], stage=pool, substage=None, recruiter_id=None, next_contact_at=None,
                                    updated_at=now, **_MEETING_RESET)
                queries.add_stage(cursor, card['id'], pool, None, None, 'Система', now)
                queries.add_assignment(cursor, card['id'], None, 'auto_timeout', None, 'Система', now,
                                       'Без касаний %s дней' % rules.IDLE_RETURN_DAYS)
                notices.returned_to_pool(cursor, card, recruiter_id, now)
                returned += 1
                if recruiter_id:
                    telegram.append((recruiter_id, card))
            chats = queries.telegram_chats(cursor, [recruiter_id for recruiter_id, _ in telegram])
        for recruiter_id, card in telegram:
            chat_id = chats.get(int(recruiter_id))
            if chat_id:
                link = notices.card_link(self._base_url, card['id'])
                self._telegram(chat_id, notices.returned_html(card, link), notices.reply_markup(link))
        return returned

    def notify_online_due(self, now=None):
        """Время собеседования онлайн пришло — колокол закреплённому рекрутеру (схема владельца 04.12.2026: «В момент когда
        время приходит, ответственному рекрутеру приходит уведомление о начале»). Одно на назначенное время:
        перенесли — напомнит к новому. Возвращает, сколько напоминаний ушло."""
        now = now or self._now()
        sent = 0
        with self._cursor() as cursor:
            for card in queries.due_online(cursor, now, now - ONLINE_DUE_WINDOW):
                notices.online_due(cursor, card, now)
                queries.update_card(cursor, card['id'], online_notified=now)
                sent += 1
        return sent

    def notify_next_contacts(self, now=None):
        """Наступила дата следующего контакта — колокол рекрутеру (ТЗ 8.3)."""
        now = now or self._now()
        sent = 0
        with self._cursor() as cursor:
            for card in queries.due_next_contacts(cursor, now):
                notices.next_contact(cursor, card, now)
                queries.update_card(cursor, card['id'], next_contact_notified=now)
                sent += 1
        return sent

    def overdue_digest(self, now=None):
        """Утренняя сводка в Telegram о просроченных задачах — только нарушения сроков (ТЗ 8.3)."""
        now = now or self._now()
        today = datetime(now.year, now.month, now.day)
        with self._cursor() as cursor:
            counts = queries.overdue_cards_by_recruiter(cursor, today)
            chats = queries.telegram_chats(cursor, counts.keys())
        sent = 0
        for recruiter_id, count in counts.items():
            chat_id = chats.get(int(recruiter_id))
            if chat_id and self._telegram(chat_id, notices.overdue_digest_html(count, self._base_url), None):
                sent += 1
        return sent

    # ─── Номер WhatsApp найма (сервис на шлюзе, hiring/whatsapp.py) ──────────

    def wa_poll(self, payload):
        """Опрос сервиса шлюза: его состояние → строка интеграции; в ответ — команда человека.

        Команда держится, пока сервис не подтвердит её номером (ack): потерянный ответ не теряет
        «Подключить». Тревога руководителям — на входе в «Остановлен» и на возврате после него.
        Подключённому сервису, который это умеет (features), — сообщения без файла: попросить телефон
        прислать их заново (wa_media, файлы старых сообщений)."""
        payload = payload if isinstance(payload, dict) else {}
        state = str(payload.get('state') or '').strip()
        if state not in whatsapp.BRIDGE_STATES:
            raise HiringError('HIRING_WA_BAD_STATE', 'Неизвестное состояние сервиса')
        detail = whatsapp.clean_detail(payload.get('detail'))
        ack = str(payload.get('ack') or '').strip() or None
        features = payload.get('features') if isinstance(payload.get('features'), list) else []
        # Что умеет эта версия сервиса — окно «Чаты» принимает ответы, только если шлюз умеет их отправлять.
        detail['features'] = sorted({str(item) for item in features if str(item) in whatsapp.BRIDGE_FEATURES})
        now = self._now()
        with self._cursor() as cursor:
            row = queries.wa_lock_integration(cursor, now)
            before = whatsapp.view(row, now)['state']
            if state == whatsapp.PAIRING and detail.get('qr'):
                previous = row.get('cursor') or {}
                same = previous.get('qr') == detail['qr'] and previous.get('qr_at')
                detail['qr_at'] = previous['qr_at'] if same else now.isoformat(timespec='seconds')
            queries.wa_save_state(cursor, state, detail, whatsapp.park_text(detail) if state == whatsapp.PARKED else None,
                                  now, ok=state == whatsapp.CONNECTED)
            command = (row.get('settings') or {}).get('command') or None
            if command and ack and command.get('id') == ack:
                queries.wa_set_command(cursor, None, now)
                command = None
            alert = whatsapp.alert_for(before, state, detail)
            recipients = notices.whatsapp_alert(cursor, alert, now, tone='default' if state == whatsapp.CONNECTED else 'warning') \
                if alert else []
            chats = queries.telegram_chats(cursor, recipients) if alert and state == whatsapp.PARKED else {}
        send, outbox_busy = [], False
        try:
            with self._cursor() as cursor:
                send, outbox_busy = self._wa_send_batch(cursor, now, state == whatsapp.CONNECTED and 'send' in features)
        except Exception:  # noqa: BLE001 — состояние и команды сервиса важнее очереди отправки
            log.exception('WhatsApp найма: очередь отправки не выдана шлюзу')
        resend = []
        if state == whatsapp.CONNECTED and 'resend' in features:
            try:
                with self._cursor() as cursor:
                    resend = self._wa_resend_batch(cursor, now)
            except Exception:  # noqa: BLE001 — состояние, команды и пульс сервиса важнее докачки файлов
                log.exception('WhatsApp найма: файлы старых сообщений не выданы шлюзу')
                resend = []
        for chat_id in chats.values():
            self._telegram(chat_id, notices.whatsapp_alert_html(alert[1], alert[2], self._base_url), None)
        busy = command or state in (whatsapp.PAIRING, whatsapp.CONNECTING) or outbox_busy
        reply = {'command': {'id': command['id'], 'action': command['action']} if command else None,
                 'next_poll_sec': 2 if busy else (3 if self._wa_ui_active() else 10)}
        if resend:
            reply['resend'] = resend
        if send:
            reply['send'] = send
        return reply

    def _wa_resend_batch(self, cursor, now):
        """Файлы старых сообщений: что попросить у телефона заново в этом опросе. Попытка засчитывается
        при выдаче: потерянный ответ опроса — та же пауза до следующей просьбы."""
        retry_before = (now - wa_media.RESEND_RETRY).isoformat(timespec='seconds')
        queries.wa_media_resend_exhausted(cursor, retry_before, wa_media.RESEND_ATTEMPTS, now)
        rows = queries.wa_media_resend_due(cursor, wa_media.MAX_BYTES, retry_before, now - wa_media.FETCH_STALE,
                                           wa_media.RESEND_ATTEMPTS, wa_media.RESEND_BATCH)
        queries.wa_media_resend_mark(cursor, [row['id'] for row in rows], now.isoformat(timespec='seconds'))
        items = []
        for row in rows:
            item = {'id': row['wa_id'], 'chat': wa_media.resend_chat(row['jid'], row['phone'], row['lid'], row['attempts']),
                    'from_me': bool(row['from_me'])}
            # Сначала — просьба прислать само сообщение (проверено на проде); не помогла — история чата.
            anchor = wa_media.resend_anchor(row['anchor_id'], row['anchor_from_me'], row['anchor_at'], rules.ALMATY) \
                if row['attempts'] >= wa_media.RESEND_HISTORY_FROM else None
            if anchor:
                item['anchor'] = anchor
            items.append(item)
        return items

    def wa_events(self, payload):
        """Сообщения личных чатов номера от сервиса. Первое входящее чата — отклик в пуле; дальше
        чат пишется в переписку карточки, пока она открыта. Повтор пачки безопасен."""
        events = payload.get('events') if isinstance(payload, dict) else None
        if not isinstance(events, list) or not events or len(events) > whatsapp.EVENTS_MAX:
            raise HiringError('HIRING_WA_BAD_EVENTS', 'Ожидается список событий (1–%d)' % whatsapp.EVENTS_MAX)
        messages = [message for message in (whatsapp.parse_message(item) for item in events) if message]
        failures = [failure for failure in (whatsapp.parse_media_failure(item) for item in events) if failure]
        sent = [event for event in (wa_chat.parse_sent(item) for item in events) if event]
        not_sent = [event for event in (wa_chat.parse_send_failed(item) for item in events) if event]
        receipts = [event for event in (wa_chat.parse_receipt(item) for item in events) if event]
        now = self._now()
        outcomes = {}
        trash = []

        def count(outcome):
            outcomes[outcome] = outcomes.get(outcome, 0) + 1

        with self._cursor() as cursor:
            source = queries.source_by_code(cursor, whatsapp.SOURCE_CODE)
            target = queries.source_by_code(cursor, rules.SOURCE_TARGET)
            for message in messages:
                count(self._wa_message(cursor, message, source, now, trash, target=target))
            for failure in failures:
                if queries.wa_media_failed(cursor, failure['id'], failure['reason'], now):
                    count('media_failed')
            # Отправленное из портала — после сообщений пачки, отметки доставки — после отправленного: отметка может
            # прийти в той же пачке, что и сам ответ.
            for event in sent:
                count(self._wa_sent(cursor, event, now))
            for event in not_sent:
                if self._wa_send_failed(cursor, event, now):
                    count('send_failed')
            for event in receipts:
                if queries.wa_apply_receipt(cursor, event['ids'], event['status']):
                    count('receipt')
            queries.wa_add_received(cursor, outcomes.get('created', 0), now)
        self._wa_drop_files(trash)
        return {'accepted': len(events), 'outcomes': outcomes}

    def _wa_message(self, cursor, message, source, now, trash=None, target=None):
        """Сообщение номера найма. source — источник «WhatsApp»: выключен руководителем — переписка пишется, а карточки
        не заводятся. target — источник «Таргет»: отклик по рекламе приходит с ним (владелец 09.11.2026 «те что пришли
        с таргета — Таргет», 20.11.2026 каналы слиты с источниками); выключен «Таргет» — отклик остаётся «WhatsApp»."""
        key = message['key']
        if message['revoke_of']:
            count, objects = queries.wa_revoke_message(cursor, key, message['revoke_of'], now)
            if trash is not None:
                trash.extend(objects)
            if count:
                queries.wa_recount_outbound(cursor, key, whatsapp.AUTO_REPLY_GAP)
            return 'revoked' if count else 'missing'
        if message['edit_of']:
            return 'edited' if queries.wa_edit_message(cursor, key, message['edit_of'], message['text'], now) else 'missing'
        if queries.wa_insert_message(cursor, key, message, now) is None:
            return 'duplicate'
        inbound = not message['from_me']
        phone = message['phone'] or (('+' + message['phone_digits'])[:16] if message['phone_digits'] else None)
        chat = queries.wa_touch_chat(cursor, key, message['chat'], phone, message['lid'], message['push_name'],
                                     message['at'] or now, inbound, now)
        # Номер стал известен — чат «только LID» доклеивается к ключу номера вместе с перепиской.
        if message['lid'] and not key.startswith('lid:') and queries.wa_chat_by_lid(cursor, message['lid'], lock=True):
            queries.wa_move_chat(cursor, 'lid:' + message['lid'], key, now)
            chat = queries.wa_get_chat(cursor, key)
        if not inbound:
            # «Ждут ответа» гасит наш ответ с телефона — не автоответ WhatsApp Business (окно «Чаты», wa_chat.py).
            at = message['at'] or now
            last_in = queries.wa_last_inbound(cursor, key, at)
            if last_in is None or at - last_in >= whatsapp.AUTO_REPLY_GAP:
                queries.wa_mark_outbound(cursor, key, at)
            return self._wa_phone_reply(cursor, chat, message, now) if chat.get('card_id') else 'stored'
        queries.wa_recount_waiting(cursor, key)
        if not message['phone'] or not source or not source['is_active']:
            self._wa_candidate_answered(cursor, chat.get('card_id'), message, now)
            return 'stored'
        if chat.get('card_id'):
            card = queries.get_card(cursor, chat['card_id'])
            if card and not card['is_closed']:
                self._wa_candidate_answered(cursor, card['id'], message, now)
                return 'stored'
        # Пишет кандидат, чью карточку недавно закрыли (владелец 23.11.2026: «чтобы не было повтора, если даже будет —
        # только если кандидат обратно напишет через 72 ч»): раньше 72 часов после закрытия новой карточки «повторно» нет,
        # сообщение остаётся в чате закрытой — там его видно («Ждут ответа») и оттуда отвечают. Открытая карточка номера
        # (пришла с другой площадки) — как раньше: сообщение — повторный отклик в неё (_intake_one).
        if not queries.open_card_by_phone(cursor, message['phone']):
            closed = self._wa_recently_closed(cursor, chat, message['phone'], message['at'] or now)
            if closed:
                if chat.get('card_id') != closed['id']:
                    queries.wa_set_chat_card(cursor, key, closed['id'], now)
                return 'closed_recent'
        intake_source = target if target and target['is_active'] and whatsapp.from_ads(message['ad']) else source
        outcome, card_id = self._intake_one(
            cursor, phone=message['phone'], kind=rules.KIND_RESPONSE, source=intake_source, now=now, by_name='WhatsApp',
            full_name=chat.get('push_name') or '', platform_ref='wa:%s' % message['id'],
            campaign=whatsapp.campaign_of(message['ad']), received_at=message['at'] or now,
            comment=whatsapp.first_message_comment(message))
        if card_id:
            queries.wa_set_chat_card(cursor, key, card_id, now)
        if outcome == 'repeat':
            self._wa_candidate_answered(cursor, card_id, message, now)
        return outcome

    @staticmethod
    def _wa_recently_closed(cursor, chat, phone, at):
        """Закрытая карточка номера, после закрытия которой не прошло 72 часа к моменту сообщения, — иначе None.
        Последняя закрытая: карточка чата или последняя закрытая по номеру — что закрыто позже."""
        cards = [queries.get_card(cursor, chat['card_id']) if chat.get('card_id') else None,
                 queries.last_closed_card_by_phone(cursor, phone)]
        closed = [card for card in cards if card and card['is_closed'] and card.get('closed_at')]
        if not closed:
            return None
        card = max(closed, key=lambda item: item['closed_at'])
        return None if rules.wa_repeat_allowed(card['closed_at'], at) else card

    def _wa_candidate_answered(self, cursor, card_id, message, now):
        """Кандидат написал на номер найма — «Недозвон / не ответил» к нему больше не относится (владелец
        09.11.2026: статус — «не ответил ни на звонок, ни на сообщение в WhatsApp»): подстатус «Переписка в
        WhatsApp», серия недозвонов — с нуля. Сообщение старше нашей последней попытки связаться (шлюз дослал
        его после простоя) статус не снимает: на ту попытку кандидат ещё не ответил."""
        if not card_id:
            return
        card = queries.get_card(cursor, card_id, lock=True)
        if card and not card['is_closed'] and card['stage'] == rules.NO_RESPONSE:
            # Молчавший кандидат написал — снова «В работе» у того же рекрутера (владелец 20.11.2026). Сообщение
            # из прошлого круга (до взятия) — не ответ на наши попытки.
            if not card.get('taken_at') or (message['at'] or now) >= card['taken_at']:
                self._back_to_work(cursor, card, 'whatsapp', 'Кандидат написал в WhatsApp', now)
            return
        if not card or card['is_closed'] or card['stage'] != rules.IN_WORK or card.get('substage') != 'no_answer':
            return
        at = message['at'] or now
        if card.get('last_touch_at') and at < card['last_touch_at']:
            return
        queries.update_card(cursor, card['id'], substage='whatsapp', no_answer_streak=0, updated_at=now)

    def _wa_phone_reply(self, cursor, chat, message, now):
        """Ответ с телефона найма в чате карточки (владелец 09.11.2026: 58 из 59 откликов WhatsApp висели
        в «Откликах», хотя переписка уже шла). Первый ответ берёт карточку из пула в работу к тому, кто
        отвечает с телефона (настройка номера), — со временем ответа; дальше каждый день переписки —
        касание WhatsApp закреплённого рекрутера. Автоответ WhatsApp Business не считается."""
        at = message['at'] or now
        last_in = queries.wa_last_inbound(cursor, chat['key'], at)
        if last_in is not None and at - last_in < whatsapp.AUTO_REPLY_GAP:
            return 'auto_reply'
        card = queries.get_card(cursor, chat['card_id'], lock=True)
        # Наше сообщение раньше отклика (напоминание тому, кто писал до подключения номера) — не ответ
        # по этой карточке: при прогоне задним числом взяло бы её в работу раньше, чем она появилась.
        if not card or card['is_closed'] or (card.get('received_at') and at < card['received_at']):
            return 'stored'
        outcome = 'stored'
        if card['stage'] in rules.POOL_STAGES:
            recruiter = self._wa_phone_recruiter(cursor)
            if not recruiter or not queries.claim_card(cursor, card['id'], recruiter['id'], at):
                return 'stored'
            queries.add_stage(cursor, card['id'], rules.IN_WORK, None, recruiter['id'], recruiter['name'], at)
            queries.add_assignment(cursor, card['id'], recruiter['id'], 'take', recruiter['id'], recruiter['name'], at,
                                   'Ответ с телефона найма')
            card = queries.get_card(cursor, card['id'])
            outcome = 'taken'
        if not card.get('recruiter_id'):
            return outcome
        day_start = datetime.combine(at.date(), datetime.min.time())
        if queries.wa_whatsapp_touched(cursor, card['id'], day_start, day_start + timedelta(days=1)):
            return outcome
        author = int(card['recruiter_id'])
        queries.add_touch(cursor, card['id'], rules.TOUCH_WHATSAPP, None, whatsapp.phone_reply_text(message), author,
                          queries.user_name(cursor, author), at, meta={'source': whatsapp.PHONE_TOUCH, 'wa_id': message['id']})
        fields = {'updated_at': now}
        if not card.get('last_touch_at') or card['last_touch_at'] < at:
            fields['last_touch_at'] = at
        if card['stage'] == rules.IN_WORK and not card.get('substage'):
            fields['substage'] = 'whatsapp'
        queries.update_card(cursor, card['id'], **fields)
        return outcome if outcome == 'taken' else 'touched'

    def _wa_phone_recruiter(self, cursor):
        """Кто отвечает с телефона найма — если выбран и ещё может вести карточки."""
        row = queries.get_integration(cursor, whatsapp.INTEGRATION) or {}
        user_id = _int((row.get('settings') or {}).get('phone_recruiter_id'))
        if not user_id:
            return None
        names = {int(option['id']): option['name'] for option in queries.wa_recruiter_options(cursor)}
        return {'id': user_id, 'name': names[user_id]} if user_id in names else None

    def wa_settings(self, ctx, payload):
        """«Отвечает с телефона». Выбор применяется и к уже идущей переписке: ответы с телефона
        прогоняются по тем же правилам, как если бы настройка стояла с самого начала (уже отвеченные
        карточки уходят в работу со временем ответа, касания — по дням)."""
        if not access.can_manage(ctx):
            raise _forbidden('Подключение WhatsApp ведёт руководитель рекрутинга')
        raw = (payload or {}).get('phone_recruiter_id')
        user_id = None if raw in (None, '') else _int(raw)
        if raw not in (None, '') and not user_id:
            raise HiringError('HIRING_BAD_RECRUITER', 'Этот человек не рекрутер')
        now = self._now()
        applied = 0
        with self._cursor() as cursor:
            queries.wa_lock_integration(cursor, now)
            if user_id and user_id not in {int(option['id']) for option in queries.wa_recruiter_options(cursor)}:
                raise HiringError('HIRING_BAD_RECRUITER', 'Этот человек не рекрутер')
            queries.wa_save_settings(cursor, {'phone_recruiter_id': user_id}, now)
            if user_id:
                for reply in queries.wa_phone_replies(cursor):
                    message = {'id': reply['wa_id'], 'at': reply['sent_at'], 'kind': reply['kind'], 'text': reply['body']}
                    chat = {'key': reply['chat_key'], 'card_id': reply['card_id']}
                    if self._wa_phone_reply(cursor, chat, message, now) == 'taken':
                        applied += 1
        data = self.wa_status(ctx)
        data['applied'] = applied
        return data

    def wa_status(self, ctx):
        if not access.can_manage(ctx):
            raise _forbidden('Подключение WhatsApp ведёт руководитель рекрутинга')
        now = self._now()
        with self._cursor() as cursor:
            row = queries.get_integration(cursor, whatsapp.INTEGRATION)
            unmatched = queries.wa_unmatched(cursor)
            options = queries.wa_recruiter_options(cursor)
        data = whatsapp.view(row, now)
        data['unmatched'] = unmatched
        data['recruiter_options'] = options
        return data

    def wa_command(self, ctx, action):
        """«Подключить» (QR), «Возобновить» после остановки, «Отвязать» — команда сервису на шлюзе."""
        if not access.can_manage(ctx):
            raise _forbidden('Подключение WhatsApp ведёт руководитель рекрутинга')
        action = str(action or '').strip()
        now = self._now()
        with self._cursor() as cursor:
            row = queries.wa_lock_integration(cursor, now)
            allowed, reason = whatsapp.can_command(action, whatsapp.view(row, now)['state'], row.get('cursor') or {})
            if not allowed:
                raise HiringError('HIRING_WA_COMMAND', reason, 409)
            queries.wa_set_command(cursor, {'id': uuid.uuid4().hex[:16], 'action': action,
                                            'at': now.isoformat(timespec='seconds'), 'by': ctx['user_id']}, now)
        return self.wa_status(ctx)

    def card_whatsapp(self, ctx, card_id):
        """Переписка карточки с номером найма: чаты по телефону и WhatsApp карточки. Удалённому рекрутеру —
        только в своих карточках, как и сам телефон (ТЗ 2)."""
        with self._cursor() as cursor:
            card = self._load_visible(cursor, ctx, card_id)
            if not access.sees_phone(ctx, card):
                raise HiringError('HIRING_PHONE_HIDDEN', 'Переписка откроется, когда возьмёте карточку в работу', 403)
            chats = queries.wa_chats_for_phones(cursor, [card.get('phone'), card.get('whatsapp')])
            messages = queries.wa_messages(cursor, [chat['key'] for chat in chats])
        sign = self._storage.sign if self._storage is not None else None
        for message in messages:
            if message.get('ad'):
                message['ad_label'] = whatsapp.campaign_of(message['ad'])
            if message['kind'] != 'text' and not message.get('deleted_at'):
                message['media'] = wa_media.public_view(message['kind'], message.get('media'), sign)
        return {'chats': chats, 'messages': messages}

    # ─── Окно «Чаты»: переписка из портала (владелец 19.11.2026, wa_chat.py) ──
    # Рекрутер отвечает кандидату прямо в разделе: сообщение встаёт в очередь (hiring_wa_outbox), сервис шлюза
    # забирает его в ответе на опрос и отправляет связанным устройством номера найма, а портал узнаёт итог
    # событием (sent / send_failed) и отметки доставки (receipt). Писать можно только в свою карточку: отклик из
    # пула сначала берут в работу. Чат, куда кандидат ещё не писал, открывает кнопка «WhatsApp» карточки
    # (wa_open_card_chat, владелец 20.11.2026) — первое сообщение тогда наше.

    WA_UI_ACTIVE_SEC = 90
    WA_CHAT_PAGE = 50
    WA_THREAD_PAGE = 60

    def _wa_ui_touch(self):
        self._wa_ui_seen = time.monotonic()

    def wa_live_check(self, ctx):
        """Живой канал окна «Чаты» (wa_live.py) — тем же, кому открыт список чатов."""
        self._wa_chat_reader(ctx)
        self._wa_ui_touch()

    def wa_live_beat(self):
        """Открытое окно держит шлюз в частом опросе — как его запросы списка и ленты."""
        self._wa_ui_touch()

    def _wa_ui_active(self):
        return time.monotonic() - self._wa_ui_seen < self.WA_UI_ACTIVE_SEC

    @staticmethod
    def _wa_connection(cursor, now):
        view = whatsapp.view(queries.get_integration(cursor, whatsapp.INTEGRATION), now)
        return {'state': view['state'], 'label': view['label'], 'tone': view['tone'],
                'connected': view['state'] == whatsapp.CONNECTED, 'send_ready': view['send_ready'],
                'reachout_lock': view['reachout_lock']}

    @staticmethod
    def _wa_chat_reader(ctx):
        caps = access.capabilities(ctx)
        if not (caps['lead'] or caps['recruiter'] or caps['read_all'] or caps['trainer_group_ids'] or caps['headed_ids']):
            raise _forbidden('Переписка с кандидатами открыта рекрутерам и руководителю рекрутинга')
        return caps

    def _wa_chat_access(self, cursor, ctx, key, lock=False):
        """Чат и его карточка, если человеку можно их видеть. Чат без карточки — только руководителю. Адрес — ключ
        чата или 'card:<id>' (у того, кому номер не виден, ключ-номер наружу не уходит)."""
        card_id = wa_chat.card_ref(key)
        if card_id:
            chat = queries.wa_chat_by_card(cursor, card_id, lock=lock)
        else:
            chat = queries.wa_get_chat(cursor, str(key or '')[:48], lock=lock)
        if not chat:
            raise HiringError('HIRING_NOT_FOUND', 'Чат не найден', 404)
        card = queries.get_card(cursor, chat['card_id'], lock=lock) if chat.get('card_id') else None
        if card is None:
            if not access.is_lead(ctx):
                raise HiringError('HIRING_NOT_FOUND', 'Чат не найден', 404)
        elif not self.visible(ctx, card):
            raise HiringError('HIRING_NOT_FOUND', 'Чат не найден', 404)
        return chat, card

    def _wa_send_block(self, ctx, card):
        return wa_chat.send_block(card, involved=bool(card) and self.involved(ctx, card),
                                  owner_or_lead=bool(card) and bool(self._is_owner_or_lead(ctx, card)),
                                  can_take=access.can_take(ctx), connected=True)

    def _wa_write_block(self, ctx, chat, card, connection):
        """Почему в чат сейчас нельзя написать (None — можно): правила карточки, старый сервис на шлюзе, запрет
        WhatsApp писать первым незнакомым — в чат, куда кандидат ещё не писал (открыт из карточки)."""
        block = self._wa_send_block(ctx, card)
        if block is None and not connection['send_ready']:
            block = 'bridge'
        if block is None and not chat.get('last_inbound_at') and connection.get('reachout_lock'):
            block = 'first_lock'
        return block

    @staticmethod
    def _wa_block_text(block, connection):
        if block == 'first_lock' and connection.get('reachout_lock'):
            return connection['reachout_lock'] + ' — кандидат вам ещё не писал, написать первым пока нельзя'
        return wa_chat.SEND_BLOCK_TEXTS.get(block)

    @staticmethod
    def _wa_chat_row(ctx, row):
        hidden = bool(row.get('card_id')) and not access.sees_phone(ctx, row)
        return {
            'key': wa_chat.chat_ref(row, hidden), 'title': wa_chat.chat_title(row, hidden),
            'phone': None if hidden else row.get('phone'),
            'phone_pretty': None if hidden or not row.get('phone') else rules.pretty_phone(row.get('phone')),
            'card_id': row.get('card_id'), 'candidate_no': row.get('candidate_no'), 'stage': row.get('stage'),
            'stage_label': rules.STAGE_LABELS.get(row.get('stage')) if row.get('stage') else None,
            'substage': row.get('substage'), 'recruiter_id': row.get('recruiter_id'),
            'recruiter_name': row.get('recruiter_name'), 'is_closed': bool(row.get('is_closed')),
            'waiting': int(row.get('waiting') or 0), 'waiting_since': row.get('waiting_since'),
            'last_at': row.get('last_at'),
            'last': {'from_me': bool(row.get('last_from_me')), 'kind': row.get('last_kind'),
                     'text': wa_chat.preview(row.get('last_kind'), None if hidden else row.get('last_body'),
                                             bool(row.get('last_deleted'))),
                     'status': row.get('last_status'), 'author': row.get('last_author')},
        }

    def wa_chats(self, ctx, params):
        """Список чатов окна «Чаты»: в пределах видимости карточек, ждущие ответа сверху."""
        caps = self._wa_chat_reader(ctx)
        params = params or {}
        mode = params.get('mode') if params.get('mode') in ('all', 'mine', 'pool') else 'all'
        waiting_only = str(params.get('waiting') or '').strip().lower() in ('1', 'true', 'yes')
        search = str(params.get('q') or '')[:80]
        offset = max(0, _int(params.get('offset')) or 0)
        # Отбор по статусам кандидата (23.11.2026): коды этапов через запятую; незнакомые отбрасываются.
        stages = [code for code in dict.fromkeys(str(params.get('stages') or '').split(',')) if code in rules.STAGE_CODES]
        scope_sql, scope_params = queries.scope_clause(caps, ctx['user_id'])
        remote = access.is_remote(ctx)
        now = self._now()
        with self._cursor() as cursor:
            rows = queries.wa_chat_list(cursor, scope_sql, scope_params, lead=caps['lead'], user_id=ctx['user_id'],
                                        mode=mode, waiting_only=waiting_only, search=search,
                                        limit=self.WA_CHAT_PAGE, offset=offset, phone_own_only=remote, stages=stages)
            totals = queries.wa_chat_totals(cursor, scope_sql, scope_params, lead=caps['lead'], user_id=ctx['user_id'],
                                            mode=mode, search=search, phone_own_only=remote, stages=stages)
            connection = self._wa_connection(cursor, now)
        self._wa_ui_touch()
        return {'items': [self._wa_chat_row(ctx, row) for row in rows], 'totals': totals, 'connection': connection,
                'has_more': len(rows) >= self.WA_CHAT_PAGE, 'offset': offset}

    def wa_chat_summary(self, ctx):
        """Счётчик «ждут ответа» для вкладки раздела — по всем видимым чатам."""
        caps = access.capabilities(ctx)
        if not (caps['lead'] or caps['recruiter'] or caps['read_all'] or caps['trainer_group_ids'] or caps['headed_ids']):
            return {'waiting_chats': 0, 'waiting_messages': 0, 'total': 0}
        scope_sql, scope_params = queries.scope_clause(caps, ctx['user_id'])
        with self._cursor() as cursor:
            return queries.wa_chat_totals(cursor, scope_sql, scope_params, lead=caps['lead'], user_id=ctx['user_id'])

    def wa_open_card_chat(self, ctx, card_id):
        """Кнопка «WhatsApp» карточки — переписка в окне «Чаты» (владелец 20.11.2026: «при нажатии на ватсап … полноценный
        чат, мб просто переход на чаты»). Чат карточки; иначе чат её номера (WhatsApp, потом телефон): ничей или
        завершённой карточки этого номера переходит к открытой — как при новом сообщении кандидата; иначе пустой чат —
        кандидату можно написать первым с номера найма (владелец 20.11.2026). Пустой чат в списке не появляется, пока в
        нём нет сообщений. Возвращает адрес чата для окна."""
        self._wa_chat_reader(ctx)
        now = self._now()
        created = False
        with self._cursor() as cursor:
            card = self._load_visible(cursor, ctx, card_id)
            if not access.sees_phone(ctx, card):
                raise HiringError('HIRING_PHONE_HIDDEN', 'Переписка откроется, когда возьмёте карточку в работу', 403)
            chat = queries.wa_chat_by_card(cursor, card['id'])
            numbers = [number for number in dict.fromkeys((card.get('whatsapp'), card.get('phone'))) if number]
            keys = [key for key in dict.fromkeys(whatsapp.chat_key(number, None) for number in numbers) if key]
            for key in keys if chat is None else ():
                found = queries.wa_get_chat(cursor, key, lock=True)
                if found is None:
                    continue
                owner = queries.get_card(cursor, found['card_id']) if found.get('card_id') else None
                if owner is None or (owner['is_closed'] and not card['is_closed']):
                    queries.wa_set_chat_card(cursor, key, card['id'], now)
                    chat = dict(found, card_id=card['id'])
                    break
                if owner['is_closed'] and self.visible(ctx, owner):
                    chat = found
                    break
                raise HiringError('HIRING_WA_OTHER_CARD', 'Переписка с этим номером — в карточке кандидата №%s'
                                  % (owner.get('candidate_no') or owner['id']), 409)
            if chat is None:
                if not keys:
                    raise HiringError('HIRING_WA_NO_PHONE', 'У карточки нет номера для WhatsApp', 409)
                key = keys[0]
                digits = ''.join(ch for ch in key if ch.isdigit())
                chat = queries.wa_create_chat(cursor, key, digits + '@s.whatsapp.net', key, card['id'], now)
                if chat is None:
                    # Второе нажатие (или первое сообщение кандидата) в ту же секунду уже завело чат — открыть его.
                    chat = queries.wa_get_chat(cursor, key, lock=True)
                    if not chat.get('card_id'):
                        queries.wa_set_chat_card(cursor, key, card['id'], now)
                        chat = dict(chat, card_id=card['id'])
                created = True
        self._wa_ui_touch()
        return {'key': wa_chat.chat_ref(chat, False), 'created': created}

    def _wa_message_view(self, message, sign):
        media = None
        if message['kind'] != 'text' and not message.get('deleted_at'):
            media = wa_media.public_view(message['kind'], message.get('media'), sign)
        return {
            'id': message['id'], 'wa_id': message['wa_id'], 'from_me': bool(message['from_me']),
            'at': message['sent_at'], 'kind': message['kind'],
            'text': None if message.get('deleted_at') else message.get('body'), 'media': media,
            'deleted': bool(message.get('deleted_at')), 'edited': bool(message.get('edited_at')),
            'author': message.get('author_name'), 'status': message.get('status') if message['from_me'] else None,
            'quote_id': message.get('quote_wa_id'),
            'ad_label': whatsapp.campaign_of(message['ad']) if message.get('ad') else None,
        }

    @staticmethod
    def _wa_pending_view(row, ctx=None):
        media = row.get('media') or {}
        mine = bool(ctx) and (int(row.get('author_id') or 0) == int(ctx['user_id']) or access.is_lead(ctx))
        return {'outbox_id': row['id'], 'client_id': row.get('client_id'), 'status': row['status'], 'mine': mine,
                'kind': row['kind'], 'text': row.get('body'), 'quote_id': row.get('quote_wa_id'),
                'file_name': media.get('file_name'), 'size': media.get('size'), 'author': row.get('author_name'),
                'author_id': row.get('author_id'), 'error': row.get('error'), 'at': row.get('created_at')}

    def wa_thread(self, ctx, key, params):
        """Лента открытого чата: сообщения (страницами), ждущие отправки из портала, можно ли писать и почему нет."""
        self._wa_chat_reader(ctx)
        params = params or {}
        before_id, after_id = _int(params.get('before_id')), _int(params.get('after_id'))
        now = self._now()
        hidden = False
        with self._cursor() as cursor:
            chat, card = self._wa_chat_access(cursor, ctx, key)
            if card is not None and not access.sees_phone(ctx, card):
                # Удалённому рекрутеру переписка отклика из пула — после «Взять в работу», как и телефон (ТЗ 2).
                hidden, rows, extra, pending = True, [], [], []
            else:
                rows = queries.wa_thread(cursor, chat['key'], before_id=before_id, after_id=after_id,
                                         limit=self.WA_THREAD_PAGE)
                pending = queries.wa_outbox_pending(cursor, chat['key']) if not before_id else []
                known = {row['wa_id'] for row in rows}
                missing = [row['quote_wa_id'] for row in rows if row.get('quote_wa_id') and row['quote_wa_id'] not in known]
                missing += [row['quote_wa_id'] for row in pending if row.get('quote_wa_id') and row['quote_wa_id'] not in known]
                extra = queries.wa_messages_by_wa_ids(cursor, chat['key'], missing)
            connection = self._wa_connection(cursor, now)
        has_more = False
        if not after_id and len(rows) > self.WA_THREAD_PAGE:
            rows, has_more = rows[1:], True
        sign = self._storage.sign if self._storage is not None else None
        quotes = {row['wa_id']: {'from_me': bool(row['from_me']), 'author': row.get('author_name'),
                                 'text': 'Сообщение удалено' if row.get('deleted') else wa_chat.preview(row['kind'], row.get('body'))}
                  for row in extra}
        for row in rows:
            quotes.setdefault(row['wa_id'], {'from_me': bool(row['from_me']), 'author': row.get('author_name'),
                                             'text': 'Сообщение удалено' if row.get('deleted_at')
                                             else wa_chat.preview(row['kind'], row.get('body'))})
        block = self._wa_write_block(ctx, chat, card, connection)
        if hidden:
            block = 'take' if access.can_take(ctx) else 'read_only'
        self._wa_ui_touch()
        used = {row.get('quote_wa_id') for row in rows} | {row.get('quote_wa_id') for row in pending}
        titled = dict(chat, full_name=(card or {}).get('full_name'), candidate_no=(card or {}).get('candidate_no'))
        waiting = int(chat.get('waiting') or 0)
        return {
            'chat': {'key': wa_chat.chat_ref(titled, hidden), 'title': wa_chat.chat_title(titled, hidden),
                     'push_name': None if hidden else chat.get('push_name'), 'waiting': waiting,
                     'last_inbound_at': chat.get('last_inbound_at')},
            'card': card, 'hidden': hidden,
            'messages': [self._wa_message_view(row, sign) for row in rows],
            'pending': [self._wa_pending_view(row, ctx) for row in pending],
            'quotes': {wa_id: value for wa_id, value in quotes.items() if wa_id in used},
            'has_more': has_more, 'block': block, 'block_text': self._wa_block_text(block, connection),
            # Кандидат в этот чат ещё не писал (открыт из карточки): первое сообщение — наше.
            'first_contact': not hidden and not chat.get('last_inbound_at'),
            'can_handle': wa_chat.can_handle(block, lead=access.is_lead(ctx), hidden=hidden, waiting=waiting),
            'connection': connection,
        }

    def wa_send(self, ctx, key, payload, upload=None):
        """Ответ кандидату из окна «Чаты» — в очередь отправки. upload — (байты, тип, имя файла) или None.
        Файл — в бакет до транзакции (долгая загрузка не держит соединение с базой)."""
        self._wa_chat_reader(ctx)
        payload = payload or {}
        text = wa_chat.clean_text(payload.get('text'))
        if len(text) > wa_chat.MAX_TEXT:
            raise HiringError('HIRING_WA_TOO_LONG', 'Сообщение длиннее %d знаков' % wa_chat.MAX_TEXT)
        client_id = wa_chat.valid_client_id(payload.get('client_id'))
        quote_id = whatsapp.clean_message_id(payload.get('quote_id'))
        if not text and not upload:
            raise HiringError('HIRING_WA_EMPTY', 'Пустое сообщение')
        now = self._now()
        media, kind = None, 'text'
        if upload:
            data, mime, file_name = upload
            if not data:
                raise HiringError('HIRING_WA_EMPTY', 'Пустой файл')
            if len(data) > wa_chat.MAX_FILE:
                raise HiringError('HIRING_WA_FILE_TOO_LARGE', 'Файл больше 16 МБ', 413)
            if self._storage is None or not self._storage.available():
                raise HiringError('HIRING_WA_NO_STORAGE', 'Хранилище файлов не настроено', 503)
            ctype = wa_media.content_type(mime)
            kind = wa_chat.send_kind(ctype)
            if kind == 'audio' and text:
                kind = 'document'      # у аудио в WhatsApp нет подписи — с текстом уходит документом
            name = ' '.join(str(file_name or '').split())[:200] or None
            path = wa_media.object_path(0, ctype, name, now).replace(wa_media.PREFIX + '/', wa_media.PREFIX + '/out/', 1)
            self._storage.upload(path, data, ctype)
            media = {'object': path, 'mime': ctype, 'stored_type': ctype, 'size': len(data), 'stored_size': len(data),
                     'file_name': name}
        try:
            with self._cursor() as cursor:
                chat, card = self._wa_chat_access(cursor, ctx, key, lock=True)
                if card is not None and not access.sees_phone(ctx, card):
                    raise HiringError('HIRING_WA_SEND_BLOCKED', wa_chat.SEND_BLOCK_TEXTS['take'], 409)
                connection = self._wa_connection(cursor, now)
                block = self._wa_write_block(ctx, chat, card, connection)
                if block:
                    raise HiringError('HIRING_WA_SEND_BLOCKED', self._wa_block_text(block, connection),
                                      409 if block in ('take', 'bridge', 'first_lock') else 403)
                if quote_id and not queries.wa_messages_by_wa_ids(cursor, chat['key'], [quote_id]):
                    quote_id = None
                row, fresh = queries.wa_outbox_insert(cursor, {
                    'client_id': client_id, 'chat_key': chat['key'], 'card_id': card['id'], 'author_id': ctx['user_id'],
                    'author_name': ctx.get('name') or '', 'kind': kind, 'body': text or None, 'quote_wa_id': quote_id,
                    'media': media, 'now': now})
        except Exception:
            if media:
                self._wa_drop_files([media['object']])
            raise
        if media and not fresh:
            self._wa_drop_files([media['object']])
        self._wa_ui_touch()
        return {'item': self._wa_pending_view(row, ctx)}

    def _wa_own_outbox(self, cursor, ctx, outbox_id):
        row = queries.wa_outbox_get(cursor, outbox_id, lock=True)
        if not row or (int(row['author_id']) != int(ctx['user_id']) and not access.is_lead(ctx)):
            raise HiringError('HIRING_NOT_FOUND', 'Сообщение не найдено', 404)
        return row

    def wa_outbox_retry(self, ctx, outbox_id):
        """«Повторить» у неотправленного: снова в очередь, если писать в этот чат по-прежнему можно. Отказ, о котором
        сообщил шлюз, — новой строкой (этот номер шлюз закрыл); просрочку и «не подтверждено» — тем же номером: если
        шлюз его всё же держит, второй раз не отправит."""
        now = self._now()
        with self._cursor() as cursor:
            row = self._wa_own_outbox(cursor, ctx, outbox_id)
            if row['status'] != wa_chat.FAILED:
                raise HiringError('HIRING_WA_NOT_FAILED', 'Сообщение не в ошибке', 409)
            chat, card = self._wa_chat_access(cursor, ctx, row['chat_key'], lock=True)
            connection = self._wa_connection(cursor, now)
            block = self._wa_write_block(ctx, chat, card, connection)
            if block:
                raise HiringError('HIRING_WA_SEND_BLOCKED', self._wa_block_text(block, connection), 403)
            if row.get('fail_reason'):
                client_id = row.get('client_id')
                queries.wa_outbox_update(cursor, row['id'], status=wa_chat.DISCARDED, client_id=None, updated_at=now)
                new_id = queries.wa_outbox_clone(cursor, dict(row), now)
                if client_id:
                    queries.wa_outbox_update(cursor, new_id, client_id=client_id)
                row = queries.wa_outbox_get(cursor, new_id)
            else:
                queries.wa_outbox_update(cursor, row['id'], status=wa_chat.QUEUED, attempts=0, handed_at=None, error=None,
                                         created_at=now, updated_at=now)
                row = queries.wa_outbox_get(cursor, row['id'])
        self._wa_ui_touch()
        return {'item': self._wa_pending_view(row, ctx)}

    def wa_outbox_discard(self, ctx, outbox_id):
        """«Убрать» неотправленное. Сообщение, которое шлюз уже взял, не убрать: оно может уйти. Строка остаётся
        (скрытой): если шлюз всё же сообщит, что отправил, сообщение ляжет в переписку."""
        now = self._now()
        with self._cursor() as cursor:
            row = self._wa_own_outbox(cursor, ctx, outbox_id)
            if row['status'] not in (wa_chat.FAILED, wa_chat.QUEUED):
                raise HiringError('HIRING_WA_HANDED', 'Сообщение уже отправляется — убрать его нельзя', 409)
            queries.wa_outbox_update(cursor, row['id'], status=wa_chat.DISCARDED, client_id=None, updated_at=now)
        return {'deleted': True}

    def wa_handled(self, ctx, key):
        """«Ответ не нужен»: чат перестаёт ждать ответа, пока кандидат не напишет снова."""
        self._wa_chat_reader(ctx)
        now = self._now()
        with self._cursor() as cursor:
            chat, card = self._wa_chat_access(cursor, ctx, key, lock=True)
            if card is None and not access.is_lead(ctx):
                raise _forbidden()
            if card is not None and not access.sees_phone(ctx, card):
                raise _forbidden('Отметить чат можно, когда возьмёте отклик в работу')
            if card is not None and self._wa_send_block(ctx, card) not in (None, 'take'):
                raise _forbidden('Отметить чат может закреплённый рекрутер')
            queries.wa_mark_handled(cursor, chat['key'], ctx['user_id'], now)
            chat = queries.wa_get_chat(cursor, chat['key'])
        return {'waiting': int(chat.get('waiting') or 0)}

    def _wa_send_batch(self, cursor, now, can_send):
        """Очередь отправки в ответе на опрос шлюза: просроченное — в «Не отправлено», новое — шлюзу. Возвращает
        (что отдать, есть ли ещё что отправлять — тогда опрос чаще)."""
        queries.wa_outbox_expire(cursor, now - wa_chat.SEND_EXPIRE, now - wa_chat.HANDED_EXPIRE, now,
                                 wa_chat.failure_text('expired'))
        queries.wa_outbox_unconfirmed(cursor, now - wa_chat.HAND_RETRY, wa_chat.HAND_ATTEMPTS, now,
                                      wa_chat.failure_text('unconfirmed'))
        if not can_send:
            return [], False
        rows = queries.wa_outbox_due(cursor, now - wa_chat.HAND_RETRY, wa_chat.HAND_ATTEMPTS, wa_chat.HAND_BATCH)
        queries.wa_outbox_handed(cursor, [row['id'] for row in rows], now)
        return [wa_chat.bridge_item(row, now) for row in rows], bool(rows) or queries.wa_outbox_busy(cursor)

    def _wa_sent(self, cursor, event, now):
        """Шлюз отправил сообщение из портала: в переписку с автором, касание WhatsApp карточке (одно в день), чат
        больше не ждёт ответа."""
        outbox = queries.wa_outbox_get(cursor, event['outbox'], lock=True)
        if not outbox:
            return 'sent_unknown'
        if outbox['status'] == wa_chat.SENT:
            return 'sent_duplicate'
        at = event['at'] or now
        chat = queries.wa_get_chat(cursor, outbox['chat_key'], lock=True)
        _message_id, inserted = queries.wa_insert_outbound(cursor, outbox['chat_key'], event['wa_id'], at, outbox, now)
        queries.wa_outbox_update(cursor, outbox['id'], status=wa_chat.SENT, wa_id=event['wa_id'], sent_at=at, error=None,
                                 updated_at=now)
        if chat and inserted:
            queries.wa_touch_chat(cursor, chat['key'], chat['jid'], chat.get('phone'), chat.get('lid'), None, at, False, now)
        if chat:
            queries.wa_mark_outbound(cursor, chat['key'], at)
        card_id = outbox.get('card_id') or (chat or {}).get('card_id')
        card = queries.get_card(cursor, card_id, lock=True) if card_id else None
        if card and not card['is_closed']:
            start, end = wa_chat.day_bounds(at)
            if not queries.wa_whatsapp_touched(cursor, card['id'], start, end):
                queries.add_touch(cursor, card['id'], rules.TOUCH_WHATSAPP, None,
                                  wa_chat.touch_text(outbox['kind'], outbox.get('body')), outbox['author_id'],
                                  outbox.get('author_name'), at,
                                  meta={'source': wa_chat.PORTAL_TOUCH, 'wa_id': event['wa_id'], 'outbox': outbox['id']})
            fields = {'updated_at': now}
            if not card.get('last_touch_at') or card['last_touch_at'] < at:
                fields['last_touch_at'] = at
            # Как у касания «Написать в WhatsApp»: наше сообщение — переписка, но «не ответил» снимает только ответ
            # кандидата (владелец 09.11.2026), а «Думает» — его решение.
            if card['stage'] == rules.IN_WORK and not card['is_closed']:
                fields['substage'] = rules.our_message_substage(card.get('substage'))
            queries.update_card(cursor, card['id'], **fields)
        return 'sent'

    @staticmethod
    def _wa_send_failed(cursor, event, now):
        outbox = queries.wa_outbox_get(cursor, event['outbox'], lock=True)
        if not outbox or outbox['status'] in (wa_chat.SENT, wa_chat.DISCARDED):
            return False
        queries.wa_outbox_update(cursor, outbox['id'], status=wa_chat.FAILED, fail_reason=event['reason'],
                                 error=wa_chat.failure_text(event['reason'], event.get('error')), updated_at=now)
        return True

    def wa_outbox_file(self, outbox_id):
        """Файл исходящего сообщения — шлюзу, чтобы отправить его кандидату."""
        if self._storage is None or not self._storage.available():
            raise HiringError('HIRING_WA_NO_STORAGE', 'Хранилище файлов не настроено', 503)
        with self._cursor() as cursor:
            row = queries.wa_outbox_get(cursor, outbox_id)
        media = (row or {}).get('media') or {}
        if not row or not media.get('object'):
            raise HiringError('HIRING_NOT_FOUND', 'Файла нет', 404)
        return self._storage.download(media['object']), media.get('stored_type') or media.get('mime') or 'application/octet-stream'

    # Шаблоны ответов — общие для команды найма.

    def wa_templates_list(self, ctx):
        self._wa_chat_reader(ctx)
        with self._cursor() as cursor:
            return {'items': queries.wa_templates(cursor)}

    @staticmethod
    def _wa_template_editor(ctx):
        if not (access.can_take(ctx) or access.can_manage(ctx)):
            raise _forbidden('Шаблоны ведут рекрутеры и руководитель рекрутинга')

    def wa_template_save(self, ctx, template_id, payload):
        self._wa_template_editor(ctx)
        try:
            clean = wa_chat.clean_template(payload)
        except ValueError as exc:
            raise HiringError('HIRING_WA_TEMPLATE', str(exc))
        now = self._now()
        with self._cursor() as cursor:
            if template_id:
                if not queries.wa_template_update(cursor, template_id, clean['title'], clean['body'], now):
                    raise HiringError('HIRING_NOT_FOUND', 'Шаблон не найден', 404)
            else:
                queries.wa_template_insert(cursor, clean['title'], clean['body'], ctx['user_id'], ctx.get('name') or '', now)
            return {'items': queries.wa_templates(cursor)}

    def wa_template_delete(self, ctx, template_id):
        self._wa_template_editor(ctx)
        now = self._now()
        with self._cursor() as cursor:
            if not queries.wa_template_delete(cursor, template_id, now):
                raise HiringError('HIRING_NOT_FOUND', 'Шаблон не найден', 404)
            return {'items': queries.wa_templates(cursor)}

    # ─── Файлы сообщений и расшифровка голосовых (владелец 09.11.2026) ───────

    def wa_media(self, wa_id, data):
        """Файл сообщения от шлюза: в бакет, путь — в сообщение; голосовое и аудио — в расшифровку.
        Сообщение ещё не дошло событием — 404, шлюз повторит. Повтор файла безопасен. Бакет — без открытой
        транзакции: долгая загрузка не держит соединение с базой (выкладка ждала бы её на DDL)."""
        wa_id = whatsapp.clean_message_id(wa_id)
        if not wa_id:
            raise HiringError('HIRING_WA_BAD_MEDIA', 'Неверный id сообщения')
        if not data:
            raise HiringError('HIRING_WA_BAD_MEDIA', 'Пустой файл')
        if len(data) > wa_media.MAX_BYTES:
            raise HiringError('HIRING_WA_MEDIA_TOO_LARGE', 'Файл больше 25 МБ', 413)
        if self._storage is None or not self._storage.available():
            raise HiringError('HIRING_WA_NO_STORAGE', 'Хранилище файлов не настроено', 503)
        with self._cursor() as cursor:
            rows = queries.wa_messages_by_id(cursor, wa_id)
        if not rows:
            raise HiringError('HIRING_WA_MEDIA_UNKNOWN', 'Сообщение ещё не пришло', 404)
        targets = [row for row in rows if row['kind'] in wa_media.DOWNLOADABLE and not row.get('deleted_at')
                   and not (row.get('media') or {}).get('object')]
        if not targets:
            return {'stored': False, 'reason': 'already' if any((r.get('media') or {}).get('object') for r in rows) else 'skipped'}
        now = self._now()
        first = targets[0]
        media = first.get('media') or {}
        ctype = wa_media.content_type(media.get('mime'))
        path = wa_media.object_path(first['id'], ctype, media.get('file_name'), now)
        self._storage.upload(path, data, ctype)
        stored = {'object': path, 'stored_type': ctype, 'stored_size': len(data), 'stored_at': now.isoformat(timespec='seconds')}
        transcribe = first['kind'] in wa_media.TRANSCRIBED and self._transcriber is not None
        if transcribe:
            stored['transcript'] = {'status': 'pending', 'attempts': 0}
        saved = []
        with self._cursor() as cursor:
            for target in targets:
                if queries.wa_media_stored(cursor, target['id'], stored):
                    saved.append(target['id'])
        if not saved:
            # Пока файл ехал в бакет, его положил другой запрос или сообщение удалили — копия лишняя.
            self._wa_drop_files([path])
            return {'stored': False, 'reason': 'already'}
        if transcribe:
            for message_id in saved:
                self._spawn(self._wa_transcribe, message_id)
        return {'stored': True}

    def _wa_drop_files(self, paths):
        for path in paths or ():
            try:
                self._storage.delete(path)
            except Exception:  # noqa: BLE001
                log.warning('WhatsApp найма: файл не удалён из бакета', exc_info=True)

    TRANSCRIPT_ATTEMPTS = 3
    TRANSCRIPT_RETRY = timedelta(minutes=2)
    TRANSCRIPT_STALE = timedelta(minutes=15)

    def _wa_transcribe(self, message_id):
        """Расшифровка голосового — своим потоком. Захват строки в базе: два процесса выкладки одно и то же
        не распознают. Файл и запрос к модели — без открытой транзакции."""
        now = self._now()
        stamp = now.isoformat(timespec='seconds')
        try:
            with self._cursor() as cursor:
                row = queries.wa_claim_transcript(cursor, message_id, stamp,
                                                  (now - self.TRANSCRIPT_STALE).isoformat(timespec='seconds'))
        except Exception:  # noqa: BLE001
            log.exception('WhatsApp найма: голосовое %s не взято в расшифровку', message_id)
            return None
        if not row:
            return None
        media = row.get('media') or {}
        attempts = int((media.get('transcript') or {}).get('attempts') or 0) + 1
        try:
            raw = self._storage.download(media['object'])
            record = wa_media.transcript_record(
                self._transcriber(raw, media.get('stored_type') or media.get('mime') or ''), self._now())
        except Exception as exc:  # noqa: BLE001 — VoiceError и сбои бакета: повтор, пока есть попытки
            retry = getattr(exc, 'kind', 'retry') == 'retry' and attempts < self.TRANSCRIPT_ATTEMPTS
            record = {'status': 'pending' if retry else 'failed', 'error': str(exc)[:200], 'attempts': attempts,
                      'next_at': (self._now() + self.TRANSCRIPT_RETRY).isoformat(timespec='seconds')}
            if not retry:
                log.warning('WhatsApp найма: голосовое %s не расшифровано: %s', message_id, str(exc)[:200])
        record['attempts'] = attempts
        with self._cursor() as cursor:
            queries.wa_save_transcript(cursor, message_id, record)
        return record['status']

    def _wa_sweep_transcripts(self, now):
        """Сторож: голосовые, чья расшифровка ждёт повтора или зависла на упавшем процессе."""
        if self._transcriber is None or self._storage is None:
            return 0
        with self._cursor() as cursor:
            due = queries.wa_transcripts_due(cursor, now.isoformat(timespec='seconds'),
                                             (now - self.TRANSCRIPT_STALE).isoformat(timespec='seconds'))
        for message_id in due:
            self._spawn(self._wa_transcribe, message_id)
        return len(due)

    def wa_watchdog(self):
        """Сторож (раз в минуту): сервис замолчал — «не на связи» и тревога; телефон с номером давно не
        выходил в WhatsApp — тревога раз в сутки (через 14 дней привязка слетает).

        Он же гасит тревоги, которые больше не про сейчас (владелец 20.11.2026: уведомления «не исчезают» — у тревог
        нет карточки, открытием которой гаснет остальное): номер на связи — «остановлен» и «не на связи» (после новой
        привязки по QR «снова подключён» не приходит), телефон снова в сети — «давно не в сети», «снова подключён» —
        через сутки, у тех, кому тревоги больше не положены (супер-админы без выдачи), — все."""
        now = self._now()
        alert, chats = None, {}
        with self._cursor() as cursor:
            row = queries.wa_lock_integration(cursor, now)
            detail = row.get('cursor') or {}
            last_run = row.get('last_run_at')
            if row.get('state') in whatsapp.BRIDGE_STATES and last_run and now - last_run > whatsapp.OFFLINE_AFTER:
                queries.wa_save_state(cursor, whatsapp.OFFLINE, detail, 'Сервис на шлюзе не выходит на связь', now,
                                      heartbeat=False)
                alert = ('wa:offline:%s' % last_run.isoformat(timespec='minutes'),
                         'WhatsApp найма: сервис на шлюзе не на связи',
                         'С %s новые сообщения в воронку не попадают' % last_run.strftime('%d.%m %H:%M'))
                chats = queries.telegram_chats(cursor, notices.whatsapp_alert(cursor, alert, now))
            elif row.get('state') == whatsapp.CONNECTED:
                queries.wa_alerts_read(cursor, now, prefixes=('wa:park:', 'wa:offline:'))
                days = whatsapp.phone_seen_days(detail, now)
                if days is not None and days >= whatsapp.PHONE_ALERT_DAYS:
                    alert = ('wa:phone:%s' % now.date().isoformat(), 'WhatsApp найма: телефон давно не в сети',
                             'Телефон с номером не выходил в WhatsApp %d дн. Откройте на нём WhatsApp Business — '
                             'через 14 дней без телефона привязка слетает' % days)
                    chats = queries.telegram_chats(cursor, notices.whatsapp_alert(cursor, alert, now))
                else:
                    queries.wa_alerts_read(cursor, now, prefixes=('wa:phone:',))
            queries.wa_alerts_read(cursor, now, prefixes=('wa:back:',), before=now - timedelta(days=1))
            queries.wa_alerts_read(cursor, now, not_users=queries.alert_user_ids(cursor))
        for chat_id in chats.values():
            self._telegram(chat_id, notices.whatsapp_alert_html(alert[1], alert[2], self._base_url), None)
        try:
            self._wa_sweep_transcripts(now)
        except Exception:  # noqa: BLE001 — сторож состояния важнее повтора расшифровки
            log.exception('WhatsApp найма: повтор расшифровок не запустился')
        try:
            with self._cursor() as cursor:
                queries.wa_recount_recent(cursor, now - timedelta(minutes=10))
        except Exception:  # noqa: BLE001
            log.exception('WhatsApp найма: «ждут ответа» не пересчитаны')
        return alert[0] if alert else None

    def _telegram(self, chat_id, html_text, reply_markup):
        if not self._send_telegram:
            return False
        try:
            # Отправка прода — _send_telegram_text_message(chat_id, text, parse_mode='HTML', reply_markup=None): только
            # ключами. Позиционно кнопка уходила в parse_mode — Telegram отвечал 400, а без кнопки теги шли сырыми.
            response = self._send_telegram(chat_id, html_text, parse_mode='HTML', reply_markup=reply_markup)
            status = getattr(response, 'status_code', 200)
            if status != 200:
                log.warning('hiring: Telegram %s ответил %s', chat_id, status)
                return False
            return True
        except Exception:  # noqa: BLE001
            log.exception('hiring: Telegram не отправлен (%s)', chat_id)
            return False


def _safe_moment(value):
    try:
        return _parse_moment(value)
    except HiringError:
        return None
