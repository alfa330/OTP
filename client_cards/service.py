# -*- coding: utf-8 -*-
"""Сценарии «Карточки клиента»: там, где база встречается с TEZ APP и Telegram.

Порядок работы с соединением везде один, как у «Обращений» (crm/service.py):

    короткий курсор (прочитать) → закрыть → сеть → короткий курсор (записать)

Сеть НИКОГДА не вызывается с открытым курсором: пул соединений общий с колоколом и
табло, а TEZ APP и Telegram думают секундами.
"""

import logging
import threading
from datetime import timedelta

from . import access, files, queries, records, rules, telegram, transport
from .tez import SOURCE_ACCOUNTS, TezAccounts

log = logging.getLogger(__name__)

# Профиль аккаунта у нас считается свежим столько; старше — переспрашиваем TEZ APP при звонке.
ACCOUNT_FRESH_HOURS = 24
# За один звонок обновляем не больше стольких привязанных аккаунтов: запросы идут подряд.
ACCOUNT_REFRESH_LIMIT = 3
# Черновики оператора — незаполненные карточки не старше этого. Неделя: карточку, не
# заполненную перед выходными, оператор дозаполняет, вернувшись на смену (владелец,
# 13.11.2026: незаполненная карточка остаётся в черновиках «для последующего заполнения»).
PENDING_DAYS = 7
HISTORY_PAGE = 30
REQUESTS_PAGE = 40
JOURNAL_PAGE = 50


class CardError(Exception):
    """Действие выполнить нельзя. message — человеку, code — экрану, status — HTTP.

    fields — что не так с какими полями формы ({поле: текст}): экран красит их у самого поля
    (правило портала «чего не хватает — красным у поля»).
    """

    def __init__(self, message, code='CARD_ERROR', status=400, fields=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status
        self.fields = fields or None


def _spawn_thread(work):
    threading.Thread(target=work, name='client-cards', daemon=True).start()


class ClientCardsService:

    def __init__(self, *, cursor_factory, tez=None, gcs=None, now=rules.now_almaty, spawn=_spawn_thread,
                 migrate_chat=None, record_sources=None, on_request_change=None):
        self._cursor = cursor_factory
        self._tez = tez or TezAccounts()
        # Откуда брать записи разговоров: {код отдела: источник} (records.py).
        self._records = records.default_sources() if record_sources is None else record_sources
        self._gcs = gcs or {}
        self._now = now
        self._spawn = spawn
        # db.migrate_telegram_chat_id: группа стала супергруппой — перенести всё, что портал о ней помнит.
        self._migrate_chat = migrate_chat
        # Запрос изменился и изменение уже записано (18.12.2026): внешний вход для чата Тез
        # отправляет партнёру событие вебхуком (partner.PartnerRequests.emit_request).
        self._on_request_change = on_request_change

    def set_request_change_hook(self, hook):
        """Кого звать после записи изменения запроса: callable(request_id) или None."""
        self._on_request_change = hook

    def _changed(self, request_id):
        """Изменение запроса записано — сказать подписчику. Его сбой действию не мешает: событие
        доберёт сторож (partner.PartnerRequests.sweep)."""
        hook = self._on_request_change
        if hook is None or not request_id:
            return
        try:
            hook(int(request_id))
        except Exception:  # noqa: BLE001 — событие партнёру не должно стоить действия
            log.exception('client_cards: событие по запросу %s не отправлено — доберёт сторож', request_id)

    # ─── Контекст ────────────────────────────────────────────────────────────

    def context(self, user_id):
        with self._cursor() as cursor:
            return queries.load_access_context(cursor, user_id)

    def phone_settings(self, user_id):
        """Блок client_card для /api/operator/sip_settings: открывать ли телефону карточку
        и сколько секунд длится постобработка."""
        with self._cursor() as cursor:
            ctx = queries.load_access_context(cursor, user_id)
            if not ctx or not access.phone_card_enabled(ctx):
                return {'enabled': False}
            settings = queries.get_settings(cursor, access.card_department_id(ctx))
        return {'enabled': True, 'wrapup_sec': settings['wrapup_sec']}

    def admin_url(self):
        return self._tez.admin_url()

    def tez_source(self):
        return self._tez.source()

    # ─── Карточка звонка ─────────────────────────────────────────────────────

    def _require_card(self, ctx):
        department_id = access.card_department_id(ctx)
        if department_id is None or not access.phone_card_enabled(ctx):
            raise CardError('Карточка клиента вам не включена', 'CARD_DISABLED', 403)
        return department_id

    def open_call(self, ctx, *, phone, direction, call_key):
        """Начался звонок — завести (или найти) его карточку и отдать то, что уже привязано
        к номеру у нас. TEZ APP спрашивается отдельным заходом (lookup): карточка не должна
        ждать чужой сервер."""
        department_id = self._require_card(ctx)
        key = rules.phone_key(phone)
        if not key:
            raise CardError('По этому номеру карточка не заводится', 'CARD_BAD_PHONE')
        direction = direction if direction in rules.CALL_DIRECTIONS else rules.DIRECTION_IN
        call_key = rules.clean_text(call_key, 160) or None
        now = self._now()
        with self._cursor() as cursor:
            settings = queries.get_settings(cursor, department_id)
            card_id, _created = queries.open_card(
                cursor, department_id=department_id, operator_id=ctx['user_id'], operator_name=ctx['name'],
                phone=key, direction=direction, call_key=call_key, wrapup_sec=settings['wrapup_sec'], now=now)
            return self._bundle(cursor, card_id)

    def open_chat(self, ctx, *, phone, chat_key):
        """Оператор открыл чат «Чатов Тез» — карточка обращения по этой переписке: незаконченная
        прежняя или новая. Пустые карточки других его чатов при этом «не состоялись»
        (queries.void_untouched_chat_cards) — в журнал и отчёт идёт только то, что оператор начал
        заполнять. TEZ APP, как и у звонка, спрашивается отдельным заходом (lookup).

        Отдел карточки — отдел переписки (Тез КЦ), а не тот, где человек числится: так её заводят
        и супер-админ, и глава отдела (access.chat_card_enabled)."""
        department_id = access.chat_department_id(ctx)
        if not access.chat_card_enabled(ctx, department_id):
            raise CardError('Карточка клиента вам не включена', 'CARD_DISABLED', 403)
        key = rules.phone_key(phone)
        if not key:
            raise CardError('По этому номеру карточка не заводится', 'CARD_BAD_PHONE')
        prefix = rules.chat_key_prefix(chat_key)
        if not prefix:
            raise CardError('Не указан чат', 'CARD_BAD_CHAT')
        now = self._now()
        with self._cursor() as cursor:
            queries.void_untouched_chat_cards(cursor, ctx['user_id'], keep_prefix=prefix, now=now)
            card_id = queries.open_chat_card_id(cursor, ctx['user_id'], prefix)
            if card_id is None:
                card_id, _created = queries.open_card(
                    cursor, department_id=department_id, operator_id=ctx['user_id'], operator_name=ctx['name'],
                    phone=key, direction=rules.DIRECTION_CHAT,
                    call_key=prefix + now.strftime('%Y%m%d%H%M%S%f'), wrapup_sec=0, now=now)
                # Переписка уже идёт: карточка «живая» с открытия (answered_at), конца у неё нет.
                queries.update_card(cursor, card_id, {'answered_at': now}, now=now)
            return self._bundle(cursor, card_id)

    def _bundle(self, cursor, card_id):
        """Карточка со всем, что нужно её экрану: аккаунты номера, выбранный аккаунт, запросы."""
        card = queries.get_card(cursor, card_id)
        accounts = queries.phone_accounts(cursor, card['phone'])
        account = None
        if card['account_id']:
            account = next((item for item in accounts if item['id'] == card['account_id']), None) \
                or queries.get_account(cursor, card['account_id'])
        requests = queries.card_requests(cursor, [card_id]).get(card_id, [])
        return {'card': card, 'accounts': accounts, 'account': account, 'requests': requests}

    def _card_for(self, cursor, ctx, card_id, *, edit, for_update=False, live=False):
        """Карточка с проверкой права. live — её собираются заполнять: звонок, который не
        состоялся, заполнять нечем."""
        card = queries.get_card(cursor, card_id, for_update=for_update)
        if not card:
            raise CardError('Карточка не найдена', 'CARD_NOT_FOUND', 404)
        allowed = access.can_edit_card(ctx, card) if edit else access.can_view_card(ctx, card)
        if not allowed:
            raise CardError('Эта карточка вам не открыта', 'CARD_FORBIDDEN', 403)
        if live and card['status'] == rules.STATUS_VOID:
            raise CardError('Звонок не состоялся — карточка не заполняется', 'CARD_VOID', 409)
        return card

    def bundle(self, ctx, card_id):
        with self._cursor() as cursor:
            self._card_for(cursor, ctx, card_id, edit=False)
            return self._bundle(cursor, card_id)

    def call_event(self, ctx, card_id, event):
        """Телефон сообщил о звонке: answered — ответили, ended — звонок кончился.

        Время — серверное: часы компьютера оператора бывают впереди и позади на минуты,
        а по этим отметкам считается срок постобработки. Конец звонка без разговора и
        без единой записи в карточке — карточка не состоялась (rules.void_on_end).
        """
        if event not in ('answered', 'ended'):
            raise CardError('Неизвестное событие звонка', 'CARD_BAD_EVENT')
        now = self._now()
        with self._cursor() as cursor:
            card = self._card_for(cursor, ctx, card_id, edit=True, for_update=True)
            if int(card['operator_id']) != int(ctx['user_id']):
                raise CardError('Звонок ведёт другой оператор', 'CARD_FORBIDDEN', 403)
            if card['direction'] == rules.DIRECTION_CHAT:
                # У переписки нет звонка: «конец звонка» не должен сделать её «не состоявшейся».
                raise CardError('Это обращение по переписке, не звонок', 'CARD_BAD_EVENT')
            fields = {}
            if event == 'answered' and not card['answered_at'] and not card['ended_at']:
                fields['answered_at'] = now
            if event == 'ended' and not card['ended_at']:
                fields['ended_at'] = now
                # Срок постобработки — тот, что действует к концу звонка: руководитель мог
                # поменять его, пока шёл разговор.
                settings = queries.get_settings(cursor, card['department_id'])
                fields['wrapup_sec'] = settings['wrapup_sec'] if settings else card['wrapup_sec']
                if card['status'] == rules.STATUS_OPEN and rules.void_on_end(card):
                    fields['status'] = rules.STATUS_VOID
            if fields:
                queries.update_card(cursor, card_id, fields, now=now)
            return self._bundle(cursor, card_id)

    def lookup(self, ctx, card_id):
        """Спросить TEZ APP о номере карточки и закрепить найденные аккаунты за номером.

        Возвращает карточку и то, что ответил TEZ APP: {'source', 'ok', 'error',
        'driver_hint'}. TEZ APP молчит — карточка остаётся на привязках, которые уже есть.
        """
        with self._cursor() as cursor:
            card = self._card_for(cursor, ctx, card_id, edit=False)
            linked = queries.phone_accounts(cursor, card['phone'])
        found = self._tez.by_phone(card['phone'])
        gone = self._gone_links(linked, found)
        # Освежаем и то, что Тез по номеру больше не нашёл: привязку, которую держит карточка,
        # снятие не тронет — пусть хотя бы профиль (номер, статус) будет нынешним.
        refreshed = self._refresh_stale(linked, found)
        now = self._now()
        with self._cursor() as cursor:
            # Найденное по номеру — закрепляем за номером; обновлённые профили — только обновляем.
            for account in found['accounts']:
                account_id = queries.upsert_account(cursor, account, by=ctx['user_id'], now=now, fetched=True)
                queries.link_phone(cursor, card['phone'], account_id, origin='tez',
                                   by=ctx['user_id'], by_name=ctx['name'], now=now)
            for account in refreshed:
                queries.upsert_account(cursor, account, by=ctx['user_id'], now=now, fetched=True)
            queries.unlink_unconfirmed(cursor, gone, open_after=now - timedelta(days=PENDING_DAYS))
            bundle = self._bundle(cursor, card_id)
            # Город в карточке — снимок: профиль выбранного аккаунта только что обновился.
            account = bundle['account']
            if account and account.get('city') and not bundle['card'].get('city') \
                    and bundle['card']['status'] != rules.STATUS_VOID:
                queries.update_card(cursor, card_id, {'city': account['city']}, now=now)
                bundle['card']['city'] = account['city']
        bundle['tez'] = {'source': found['source'], 'ok': found['ok'], 'error': found['error'],
                         'driver_hint': found['driver_hint']}
        return bundle

    @staticmethod
    def _gone_links(linked, found):
        """Привязки, которые поставил поиск TEZ APP и которые он больше не подтверждает.

        Аккаунт перестал находиться по номеру: клиент сменил номер (историю номеров
        клиентов TEZ APP не хранит) или номер из профиля убрали. Привязка, по которой с
        этого номера не обращались, держалась только на слове TEZ APP — снимаем её, иначе
        чужой аккаунт остался бы на номере навсегда: руками такую привязку не снять.
        Обращались по аккаунту с этого номера или он выбран в карточке, которую ещё
        заполняют, — остаётся (это уже знание оператора, как привязка ссылкой): за этим
        следит сам запрос снятия, queries.unlink_unconfirmed. Только по ответу поиска
        аккаунтов: при выключенном поиске пустой список ничего не значит.
        """
        if found['source'] != SOURCE_ACCOUNTS or not found['ok']:
            return set()
        seen = {(item['kind'], item['tez_id']) for item in found['accounts']}
        return {item['link']['id'] for item in linked
                if item['link']['origin'] == 'tez' and (item['kind'], item['tez_id']) not in seen
                and item['last_used_at'] is None}

    def _refresh_stale(self, linked, found):
        """Профили привязанных аккаунтов, которые TEZ APP давно (или никогда) не отдавал.

        Только при включённом поиске аккаунтов и только те, что не пришли этим же
        запросом по номеру: человек звонит с чужого номера, а аккаунт у него на своём.
        """
        if found['source'] != SOURCE_ACCOUNTS or not found['ok']:
            return []
        fresh_after = self._now() - timedelta(hours=ACCOUNT_FRESH_HOURS)
        seen = {(item['kind'], item['tez_id']) for item in found['accounts']}
        stale = [item for item in linked
                 if (item['kind'], item['tez_id']) not in seen
                 and (item['fetched_at'] is None or item['fetched_at'] < fresh_after)]
        refreshed = []
        for item in stale[:ACCOUNT_REFRESH_LIMIT]:
            reply = self._tez.by_id(item['kind'], item['tez_id'])
            if reply['ok'] and reply['account']:
                refreshed.append(reply['account'])
        return refreshed

    def choose_account(self, ctx, card_id, account_id, *, auto=False):
        """Оператор выбрал аккаунт из привязанных к номеру (или снял выбор: account_id None).

        auto — единственный аккаунт номера подставила сама страница. Тогда только в пустую
        открытую карточку: оператор мог выбрать аккаунт или отметить «Аккаунта нет», пока
        страница ждала ответа Тез, и его выбор подстановка не перебивает.
        """
        now = self._now()
        with self._cursor() as cursor:
            card = self._card_for(cursor, ctx, card_id, edit=True, for_update=True, live=True)
            if auto and (account_id is None or card['status'] != rules.STATUS_OPEN or card['account_id']
                         or card['account_kind'] == rules.KIND_NONE):
                return self._bundle(cursor, card_id)
            if account_id is None:
                # Заполненная карточка без аккаунта и без отметки «Аккаунта нет» выпала бы из
                # отчёта: заполненные = водители + клиенты + без аккаунта.
                if card['status'] == rules.STATUS_DONE:
                    raise CardError('У заполненной карточки должен остаться аккаунт или отметка «Аккаунта нет»',
                                    'CARD_INCOMPLETE')
                queries.update_card(cursor, card_id, {'account_id': None, 'account_kind': None, 'city': None},
                                    now=now)
                return self._bundle(cursor, card_id)
            account = next((item for item in queries.phone_accounts(cursor, card['phone'])
                            if item['id'] == int(account_id)), None)
            if not account:
                raise CardError('Этот аккаунт не привязан к номеру — приложите ссылку на него',
                                'CARD_ACCOUNT_NOT_LINKED')
            queries.update_card(cursor, card_id, {
                'account_id': account['id'], 'account_kind': account['kind'], 'city': account.get('city')},
                now=now)
            self._fit_topics(cursor, card, account['kind'], now)
            return self._bundle(cursor, card_id)

    def _fit_topics(self, cursor, card, kind, now):
        """У карточки теперь аккаунт вида kind — причины из чужой ветки с неё уходят.

        У водителей и клиентов свои причины (rules.AUDIENCES): причина водителя в карточке
        клиента попала бы в отчёт не той ветки. Причины «Третьего лица» остаются — они
        подходят любому аккаунту. Если причин не осталось, сохранённая карточка снова
        «не заполнена» — оператор выбирает причину из ветки нового аккаунта.
        """
        topics = card.get('topics') or []
        audiences = rules.account_audiences(kind)
        if not topics or not audiences:
            return
        kept = rules.topics_of_audiences(topics, queries.category_index(cursor, card['department_id']), audiences)
        if len(kept) == len(topics):
            return
        queries.set_topics(cursor, card['id'], kept)
        if not kept and card['status'] == rules.STATUS_DONE:
            queries.update_card(cursor, card['id'], {'status': rules.STATUS_OPEN, 'completed_at': None}, now=now)

    def mark_no_account(self, ctx, card_id):
        """Оператор отметил: у звонившего нет аккаунта в Тез (решение владельца 12.11.2026).

        Такую карточку можно сохранить без аккаунта — причина всё равно выбирается, а в
        отчёте эти обращения идут отдельной строкой. Выбранный до этого аккаунт снимается:
        «нет» и «вот этот» вместе не бывают. Привязки номера остаются как были — отметка
        говорит об этом звонке, а не о номере.
        """
        now = self._now()
        with self._cursor() as cursor:
            self._card_for(cursor, ctx, card_id, edit=True, for_update=True, live=True)
            queries.update_card(cursor, card_id, {
                'account_id': None, 'account_kind': rules.KIND_NONE, 'city': None}, now=now)
            return self._bundle(cursor, card_id)

    def attach_link(self, ctx, card_id, link):
        """Оператор приложил ссылку на аккаунт из админки Тез.

        Ссылка закрепляется за номером звонка: при следующем звонке с него аккаунт
        подтянется сам (задача #335, п. 2 — человек зарегистрирован на один номер, а
        звонит с другого). TEZ APP сказал, что такого аккаунта нет, — не закрепляем:
        привязка к несуществующему ID пережила бы опечатку навсегда.
        """
        try:
            kind, tez_id = rules.parse_account_link(link)
        except rules.LinkError as error:
            raise CardError(str(error), 'CARD_BAD_LINK')
        with self._cursor() as cursor:
            card = self._card_for(cursor, ctx, card_id, edit=True, live=True)
        reply = self._tez.by_id(kind, tez_id)
        if reply['ok'] and reply['account'] is None:
            raise CardError('В Тез нет %s с ID %d — проверьте ссылку'
                            % ('водителя' if kind == rules.KIND_DRIVER else 'клиента', tez_id),
                            'CARD_ACCOUNT_NOT_FOUND', 404)
        account = reply['account'] or {'kind': kind, 'tez_id': tez_id}
        now = self._now()
        with self._cursor() as cursor:
            account_id = queries.upsert_account(cursor, account, by=ctx['user_id'], now=now,
                                                fetched=bool(reply['account']))
            queries.link_phone(cursor, card['phone'], account_id, origin='manual',
                               by=ctx['user_id'], by_name=ctx['name'], now=now)
            saved = queries.get_account(cursor, account_id)
            queries.update_card(cursor, card_id, {
                'account_id': account_id, 'account_kind': saved['kind'], 'city': saved.get('city')}, now=now)
            self._fit_topics(cursor, queries.get_card(cursor, card_id, for_update=True), saved['kind'], now)
            bundle = self._bundle(cursor, card_id)
        self._tez.forget(card['phone'])
        return bundle

    def unlink(self, ctx, card_id, link_id):
        """Снять ошибочную привязку аккаунта к номеру карточки."""
        now = self._now()
        with self._cursor() as cursor:
            card = self._card_for(cursor, ctx, card_id, edit=True, for_update=True)
            link = queries.get_link(cursor, link_id)
            if not link or link['phone'] != card['phone']:
                raise CardError('Привязка не найдена', 'CARD_LINK_NOT_FOUND', 404)
            if not access.can_unlink(ctx, link, card['department_id']):
                raise CardError('Снять привязку может тот, кто её поставил, или руководитель',
                                'CARD_FORBIDDEN', 403)
            queries.unlink_phone(cursor, link_id)
            if card['account_id'] == link['account_id'] and card['status'] != rules.STATUS_DONE:
                queries.update_card(cursor, card_id, {'account_id': None, 'account_kind': None, 'city': None},
                                    now=now)
            bundle = self._bundle(cursor, card_id)
        self._tez.forget(card['phone'])
        return bundle

    def save_card(self, ctx, card_id, data):
        """Сохранить то, что оператор внёс: причины, комментарий, «продолжение обращения»,
        город аккаунта (пока TEZ APP его не отдаёт — см. _set_city)."""
        now = self._now()
        with self._cursor() as cursor:
            card = self._card_for(cursor, ctx, card_id, edit=True, for_update=True, live=True)
            fields = {}
            if 'comment' in data:
                fields['comment'] = rules.clean_text(data.get('comment'), rules.COMMENT_LIMIT) or None
            if 'parent_id' in data:
                fields['parent_id'] = self._parent_id(cursor, card, data.get('parent_id'))
            if 'city' in data:
                fields.update(self._set_city(cursor, card, data.get('city'), now))
            topics = None
            if 'topics' in data:
                try:
                    topics = rules.normalize_topics(data.get('topics'),
                                                    queries.category_index(cursor, card['department_id']),
                                                    audiences=rules.card_audiences(card))
                except ValueError as error:
                    raise CardError(str(error), 'CARD_BAD_TOPICS')
                if card['status'] == rules.STATUS_DONE and not topics:
                    raise CardError('У заполненной карточки должна остаться причина обращения',
                                    'CARD_INCOMPLETE')
            if fields:
                queries.update_card(cursor, card_id, fields, now=now)
            if topics is not None:
                queries.set_topics(cursor, card_id, topics)
            return self._bundle(cursor, card_id)

    def _parent_id(self, cursor, card, raw):
        """«Продолжение обращения»: прошлое обращение того же отдела. None — снять связь."""
        if raw in (None, '', 0):
            return None
        try:
            parent_id = int(raw)
        except (TypeError, ValueError):
            raise CardError('Обращение для продолжения указано неверно', 'CARD_BAD_PARENT')
        parent = queries.get_card(cursor, parent_id)
        if (not parent or parent['id'] == card['id'] or parent['department_id'] != card['department_id']
                or parent['status'] == rules.STATUS_VOID):
            raise CardError('Обращение для продолжения не найдено', 'CARD_BAD_PARENT', 404)
        return parent_id

    def _set_city(self, cursor, card, raw, now):
        """Город аккаунта, указанный оператором.

        Отчёт по городам (п. 11) строится по городу аккаунта. Пока TEZ APP профиль не
        отдаёт, город называет оператор — один раз на аккаунт: он пишется в сам аккаунт и
        дальше подставляется сам. Город, который отдал TEZ APP, руками не меняется.
        """
        city = rules.clean_text(raw, 120) or None
        if not card['account_id']:
            raise CardError('Сначала выберите аккаунт', 'CARD_INCOMPLETE')
        account = queries.get_account(cursor, card['account_id'])
        # Город отдал сам Тез — он и верный. Тез ответил без города — город оператора, и
        # ошибку в нём оператор исправит.
        if account and account.get('city_from_tez') and account.get('city'):
            return {'city': account['city']}
        queries.set_account_city(cursor, card['account_id'], city)
        return {'city': city}

    def complete_card(self, ctx, card_id):
        """«Сохранить»: карточка заполнена. Проверка — на сервере: кнопку можно нажать и
        скриптом. Заполненная карточка — повод проверить, не растут ли обращения по причине."""
        now = self._now()
        with self._cursor() as cursor:
            card = self._card_for(cursor, ctx, card_id, edit=True, for_update=True, live=True)
            problem = rules.completion_error(card)
            if problem:
                raise CardError(problem, 'CARD_INCOMPLETE')
            if card['status'] != rules.STATUS_DONE:
                queries.update_card(cursor, card_id, {'status': rules.STATUS_DONE, 'completed_at': now}, now=now)
            # Статус аккаунта в Тез на момент сохранения — для окна обращения.
            queries.snapshot_account_status(cursor, card_id)
            bundle = self._bundle(cursor, card_id)
        department_id = card['department_id']
        self._spawn(lambda: self.check_alerts(department_id))
        return bundle

    def has_records(self, department_code):
        """Подключены ли записи разговоров отделу — показывать ли проигрыватель в карточке."""
        return str(department_code or '').lower() in self._records

    def card_record(self, ctx, card_id):
        """Запись разговора карточки — ссылка для проигрывателя (подписанная, живёт недолго).

        Владелец, 13.11.2026: карточка, которую оператор не успел заполнить, остаётся в
        черновиках «вместе с аудио» — он слушает разговор и дозаполняет причину. Слушать
        может оператор звонка и руководитель отдела: это запись чужого разговора, история
        обращений её остальным операторам не открывает.

        Звонок у АТС ищется один раз (records.py) и запоминается в карточке; ссылка
        берётся заново при каждом прослушивании. К АТС ходим без открытого соединения с базой.
        """
        with self._cursor() as cursor:
            card = self._card_for(cursor, ctx, card_id, edit=True)
            source = self._records.get(queries.department_code(cursor, card['department_id']))
            sip = card.get('operator_sip') or queries.operator_sip(cursor, card['operator_id'])
        if source is None:
            raise CardError('Записи разговоров этому отделу не подключены', 'RECORD_UNSUPPORTED', 404)
        now = self._now()
        problem = rules.record_problem(card, now)
        if problem:
            raise CardError(problem, 'RECORD_NONE', 404)
        call_id = card.get('record_call_id')
        try:
            if not call_id:
                if not sip:
                    raise CardError('У оператора не указан внутренний номер — запись не найти',
                                    'RECORD_NO_SIP', 409)
                call_id = source.find(sip=sip, phone=card['phone'], started_at=card['created_at'],
                                      answered_at=card['answered_at'], ended_at=rules.call_end(card, now))
                if not call_id:
                    raise CardError('АТС пока не показывает этот звонок. Попробуйте через минуту',
                                    'RECORD_NOT_READY', 404)
                with self._cursor() as cursor:
                    queries.set_record_call(cursor, card_id, call_id)
            url = source.url(call_id)
        except records.RecordError as error:
            raise CardError(str(error), error.code, error.status)
        if not url:
            raise CardError('Запись ещё не готова у АТС. Попробуйте через минуту', 'RECORD_NOT_READY', 404)
        return {'card_id': card['id'], 'url': url}

    def pending(self, ctx):
        """Черновики оператора: карточки, которые он ещё не заполнил."""
        since = self._now() - timedelta(days=PENDING_DAYS)
        with self._cursor() as cursor:
            cards = queries.operator_pending(cursor, ctx['user_id'], since=since)
            names = queries.account_names(cursor, [card['account_id'] for card in cards])
        return cards, names

    def history(self, ctx, *, card_id=None, account_id=None, phone=None, search=None, scope='person',
                before_id=None):
        """Обращения человека (scope='person') или всего отдела (scope='all') для вкладки
        «Обращения» карточки. Отдел — тот, в котором оператор работает с карточкой."""
        department_id = None if card_id else self._require_card(ctx)
        with self._cursor() as cursor:
            if card_id:
                card = self._card_for(cursor, ctx, card_id, edit=False)
                department_id = card['department_id']
                account_id = account_id or card['account_id']
                phone = phone or card['phone']
            if scope == 'all':
                account_id, phone = None, None
            elif not account_id and not phone:
                return [], False, {}, {}
            cards, has_more = queries.history(
                cursor, department_id, account_id=account_id, phone=rules.phone_key(phone) if phone else None,
                search=search, exclude_id=card_id, before_id=before_id, limit=HISTORY_PAGE)
            names = queries.account_names(cursor, [card['account_id'] for card in cards])
            requests = queries.card_requests(cursor, [card['id'] for card in cards])
        return cards, has_more, names, requests

    def card_detail(self, ctx, card_id):
        """Обращение целиком: карточка, аккаунт, запросы — открыть из истории или журнала.

        Карточку клиента открывает и тот, кто разбирает запрос из неё (IC-370, п. 3: «из списка
        должна открываться карточка запроса с возможностью перейти в карточку клиента»), даже
        если он из другого отдела портала: видит запрос — видит и звонок, из которого он создан.
        """
        with self._cursor() as cursor:
            try:
                card = self._card_for(cursor, ctx, card_id, edit=False)
            except CardError as error:
                if error.status != 403:
                    raise
                card = queries.get_card(cursor, card_id)
                if not any(access.can_view_request(ctx, item) for item in queries.requests_of_card(cursor, card_id)):
                    raise
            account = queries.get_account(cursor, card['account_id']) if card['account_id'] else None
            requests = queries.card_requests(cursor, [card_id]).get(card_id, [])
            parent = queries.get_card(cursor, card['parent_id']) if card['parent_id'] else None
            code = queries.department_code(cursor, card['department_id'])
        can_edit = access.can_edit_card(ctx, card)
        return {'card': card, 'account': account, 'requests': requests, 'parent': parent,
                'can_edit': can_edit,
                # Запись разговора слушают оператор звонка и руководитель (см. card_record).
                'can_listen': (can_edit and self.has_records(code)
                               and rules.record_problem(card, self._now()) is None)}

    # ─── Запросы в другие отделы ─────────────────────────────────────────────

    def _check_uploads(self, uploads):
        uploads = [item for item in (uploads or []) if item and item.get('data')]
        if len(uploads) > rules.REQUEST_FILES_LIMIT:
            raise CardError('К запросу можно приложить не больше %d файлов' % rules.REQUEST_FILES_LIMIT,
                            'REQUEST_TOO_MANY_FILES')
        for item in uploads:
            if len(item['data']) > rules.REQUEST_FILE_MAX_BYTES:
                raise CardError('Файл «%s» больше 50 МБ — Telegram такой не примет'
                                % files.safe_name(item.get('name')), 'REQUEST_FILE_TOO_LARGE', 413)
        return uploads

    def _store_uploads(self, uploads):
        """Файлы — в хранилище; возвращает описания для строк переписки. Фото хранятся в WebP с размерами
        (files.to_webp): переписка показывает их сразу и без скачков вёрстки."""
        stored = []
        try:
            for item in uploads:
                name = files.safe_name(item.get('name'))
                data, mime, width, height = item['data'], item.get('mime'), None, None
                photo = files.to_webp(data, name, mime)
                if photo:
                    data, name, mime = photo['data'], photo['name'], photo['mime']
                    width, height = photo['width'], photo['height']
                ref = files.store(self._gcs, data=data, filename=name, content_type=mime)
                stored.append({'ref': ref, 'name': name, 'mime': mime, 'size': len(data),
                               'kind': files.file_kind(name, mime), 'width': width, 'height': height})
        except files.StorageError as error:
            files.drop(self._gcs, [item['ref'] for item in stored])
            raise CardError('%s — запрос не отправлен' % error, 'REQUEST_STORAGE', 503)
        return stored

    def _request_form(self, cursor, card, *, destination_id, type_id, field_values, order_number, body, uploads):
        """Проверка формы запроса (п. 1 ТЗ IC-370) — всё сразу, чтобы экран показал красным
        каждое незаполненное поле, а не одно за другим.

        Возвращает (отдел, тип, снимок полей, номер заказа). CardError с fields — что не так.
        Отдел обязателен, если так решил руководитель (destination_required); у отдела с
        типами запросов тип обязателен; у типа — свои обязательные поля, номер заказа и файл.
        """
        problems = {}
        text = rules.clean_text(body, rules.REQUEST_BODY_LIMIT)
        if len(text) < 3:
            problems['body'] = 'Напишите, что нужно от отдела'
        settings = queries.get_settings(cursor, card['department_id']) or {}
        destination = None
        if destination_id:
            destination = queries.get_destination(cursor, destination_id)
            if (not destination or destination['department_id'] != card['department_id']
                    or not destination['is_active']):
                raise CardError('Такого отдела для запросов нет — выберите другой', 'REQUEST_BAD_DESTINATION',
                                fields={'destination': 'Выберите отдел из списка'})
        elif settings.get('destination_required'):
            active = queries.destinations(cursor, card['department_id'])
            if active:
                problems['destination'] = 'Выберите отдел, которому адресован запрос'
        request_type = None
        types = queries.request_types(cursor, [destination['id']]) if destination else []
        if type_id:
            request_type = next((item for item in types if item['id'] == int(type_id)), None)
            if request_type is None:
                raise CardError('Такого типа запроса у отдела нет — выберите другой', 'REQUEST_BAD_TYPE',
                                fields={'type': 'Выберите тип из списка'})
        elif types:
            problems['type'] = 'Выберите тип запроса'
        snapshot = []
        if request_type:
            snapshot, field_problems = rules.request_field_values(request_type['fields'], field_values)
            for key, message in field_problems.items():
                problems['field:%s' % key] = message
        try:
            order = rules.clean_order_number(order_number)
        except ValueError as error:
            order = None
            problems['order_number'] = str(error)
        if request_type and request_type['order_required'] and not order and 'order_number' not in problems:
            problems['order_number'] = 'Укажите номер заказа'
        if request_type and request_type['files_required'] and not uploads:
            problems['files'] = 'Приложите файл или скриншот'
        if problems:
            # Одна причина — её текстом (и прежним кодом у пустого текста); несколько — общий отказ.
            first = next(iter(problems.values()))
            code = 'REQUEST_EMPTY' if list(problems) == ['body'] else 'REQUEST_INVALID'
            message = first if len(problems) == 1 else 'Заполните отмеченные поля'
            raise CardError(message, code, fields=problems)
        return destination, request_type, snapshot, order

    def create_request(self, ctx, *, card_id, destination_id=None, body, uploads=None, type_id=None,
                       field_values=None, order_number=None, topic=None):
        """Запрос в другой отдел прямо из карточки (задача #335, п. 6–7; IC-370, п. 1).

        Запрос встаёт в очередь отдела-получателя — в «Новый»; дальше его принимают в работу
        люди отдела (владелец, 19.11.2026 и IC-370). Данные клиента, номер, город, автор и время
        берутся из карточки сами; оператор выбирает отдел и тип, заполняет поля типа и, если
        запрос о поездке, номер заказа. У отдела есть Telegram-группа — туда ещё уходит сообщение
        с причиной, аккаунтом, номером и текстом оператора; файлы — следом реплаями на него.
        Возвращает (запрос, ошибка доставки): Telegram недоступен — запрос сохранён и
        отправляется повторно кнопкой.
        """
        uploads = self._check_uploads(uploads)
        text = rules.clean_text(body, rules.REQUEST_BODY_LIMIT)
        with self._cursor() as cursor:
            card = self._card_for(cursor, ctx, card_id, edit=True, live=True)
            destination, request_type, snapshot, order = self._request_form(
                cursor, card, destination_id=destination_id, type_id=type_id, field_values=field_values,
                order_number=order_number, body=body, uploads=uploads)
            account = queries.get_account(cursor, card['account_id']) if card['account_id'] else None
        # Запрос — о своей причине карточки (владелец, 17.12.2026: «отдельный запрос на каждую
        # причину»): topic — какая из причин; без неё — первая, как до этого.
        topic = self._card_topic(card, topic)
        stored = self._store_uploads(uploads)
        now = self._now()
        # Причина в запросе — полным путём: «Запрос → Проблема с заказом → Не может завершить заказ».
        topic_title = (rules.topic_path_text(topic['path']) or None) if topic else None
        accept_min, resolve_min = rules.effective_sla(destination, request_type)
        city = card.get('city') or (account or {}).get('city') or None
        try:
            with self._cursor() as cursor:
                request_id = queries.create_request(
                    cursor, department_id=card['department_id'], card_id=card['id'], destination=destination,
                    body=text, account_id=card['account_id'], phone=card['phone'], topic_title=topic_title,
                    by=ctx['user_id'], by_name=ctx['name'], now=now, request_type=request_type, fields=snapshot,
                    order_number=order, city=city, accept_due_at=rules.due_at(now, accept_min),
                    resolve_due_at=rules.due_at(now, resolve_min), topic=topic,
                    direction=rules.request_direction(card.get('direction')))
                # Первая строка переписки — сам запрос: он виден в нити и до доставки, а после
                # неё получает номер сообщения в группе (по нему находится ответ).
                queries.add_message(cursor, request_id=request_id, direction='out', now=now, body=text,
                                    author_user_id=ctx['user_id'], author_name=ctx['name'])
                for item in stored:
                    queries.add_message(cursor, request_id=request_id, direction='out', now=now,
                                        author_user_id=ctx['user_id'], author_name=ctx['name'], file=item)
                # Новый запрос — всем людям отдела-получателя (п. 6: «при поступлении нового запроса»);
                # без отдела — тем, кто ведёт доску отдела поимённо (ООЗ): его некому больше заметить.
                people = (queries.queue_people(cursor, destination['id']) if destination
                          else self._board_people(cursor, card['department_id']))
                queries.add_notices(cursor, request_id, people, rules.NOTICE_NEW, now=now, exclude=ctx['user_id'])
        except Exception:
            files.drop(self._gcs, [item['ref'] for item in stored])
            raise
        error = self.deliver_request(request_id)[1] if destination and destination.get('chat_id') else None
        return self.request_detail(ctx, request_id), error

    def create_partner_request(self, ctx, *, department_id, body, destination_id=None, type_id=None,
                               field_values=None, order_number=None, uploads=None, account=None, phone=None,
                               city=None, topic=None, partner_key_id, external_id=None, source_ref=None,
                               source=rules.SOURCE_TEZ_CHAT, card_id=None):
        """Запрос из чата Тез через API партнёра (18.12.2026) — без карточки звонка.

        Всё, что у запроса из карточки берётся из звонка, здесь присылает партнёр: аккаунт Тез,
        номер, город и причину (topic — {category_id, subcategory_id, path}, проверена partner.py).
        Форма проверяется той же _request_form, что у карточки: отдел, тип, обязательные поля,
        номер заказа и файлы. Автор — сотрудник iCORE, с которым связан аккаунт Тез (ctx). Дальше
        запрос живёт как любой другой: очередь отдела, уведомления, Telegram-группа, сроки.
        Строки переписки, которые пишет сам партнёр, помечены via — ему они не возвращаются.
        Возвращает (id запроса, ошибка доставки в группу).
        """
        uploads = self._check_uploads(uploads)
        text = rules.clean_text(body, rules.REQUEST_BODY_LIMIT)
        with self._cursor() as cursor:
            destination, request_type, snapshot, order = self._request_form(
                cursor, {'department_id': int(department_id)}, destination_id=destination_id, type_id=type_id,
                field_values=field_values, order_number=order_number, body=body, uploads=uploads)
        stored = self._store_uploads(uploads)
        now = self._now()
        topic_title = (rules.topic_path_text(topic['path']) or None) if topic else None
        accept_min, resolve_min = rules.effective_sla(destination, request_type)
        try:
            with self._cursor() as cursor:
                account_id = None
                if account:
                    from . import partner_queries

                    account_id = partner_queries.upsert_partner_account(cursor, account, by=ctx['user_id'], now=now)
                # card_id — обращение из того же чата (PUT /contacts партнёра), если запрос к нему привязан:
                # в журнале запрос стоит под обращением, как запрос карточки звонка.
                request_id = queries.create_request(
                    cursor, department_id=int(department_id), card_id=card_id, destination=destination, body=text,
                    account_id=account_id, phone=phone, topic_title=topic_title, by=ctx['user_id'],
                    by_name=ctx['name'], now=now, request_type=request_type, fields=snapshot, order_number=order,
                    city=city, accept_due_at=rules.due_at(now, accept_min),
                    resolve_due_at=rules.due_at(now, resolve_min), topic=topic, source=source,
                    partner_key_id=partner_key_id, external_id=external_id, source_ref=source_ref)
                queries.add_message(cursor, request_id=request_id, direction='out', now=now, body=text,
                                    author_user_id=ctx['user_id'], author_name=ctx['name'], via=rules.VIA_PARTNER)
                for item in stored:
                    queries.add_message(cursor, request_id=request_id, direction='out', now=now,
                                        author_user_id=ctx['user_id'], author_name=ctx['name'], file=item,
                                        via=rules.VIA_PARTNER)
                people = (queries.queue_people(cursor, destination['id']) if destination
                          else self._board_people(cursor, int(department_id)))
                queries.add_notices(cursor, request_id, people, rules.NOTICE_NEW, now=now, exclude=ctx['user_id'])
        except Exception:
            files.drop(self._gcs, [item['ref'] for item in stored])
            raise
        error = self.deliver_request(request_id)[1] if destination and destination.get('chat_id') else None
        return request_id, error

    @staticmethod
    def _card_topic(card, wanted):
        """Причина карточки, о которой запрос: wanted {category_id, subcategory_id} — одна из причин
        карточки (иначе CardError), None — первая причина или None, если причин нет."""
        topics = card.get('topics') or []
        if not wanted:
            return topics[0] if topics else None
        try:
            category_id = int(wanted.get('category_id'))
            raw_sub = wanted.get('subcategory_id')
            subcategory_id = int(raw_sub) if raw_sub not in (None, '') else None
        except (TypeError, ValueError, AttributeError):
            raise CardError('Причина запроса указана неверно', 'REQUEST_BAD_TOPIC')
        for item in topics:
            if item['category_id'] == category_id and item.get('subcategory_id') == subcategory_id:
                return item
        raise CardError('Этой причины нет в карточке — сохраните карточку и откройте окно заново',
                        'REQUEST_BAD_TOPIC')

    @staticmethod
    def _board_people(cursor, department_id):
        """Кто ведёт доску отдела поимённо (access.BOARD_USER_IDS) и работает: им — новые запросы
        без отдела-получателя."""
        code = queries.department_code(cursor, department_id)
        ids = access.BOARD_USER_IDS.get(code, ())
        return sorted(queries.existing_user_ids(cursor, list(ids))) if ids else []

    @staticmethod
    def _notify_participants(cursor, request, *, now, exclude):
        """Новое в запросе — присоединившимся (NOTICE_UPDATE): кроме того, кто это сделал, автора
        (у него своё «непрочитано») и ответственного (ему — свои уведомления)."""
        skip = {int(x) for x in (exclude, request.get('created_by'), request.get('assignee_id')) if x}
        people = [int(x) for x in (request.get('participant_ids') or ()) if x and int(x) not in skip]
        if people:
            queries.add_notices(cursor, request['id'], people, rules.NOTICE_UPDATE, now=now)

    def _send_following(self, chat_id, send):
        """Отправка с переездом группы: (result, error, чат, в который ушло).

        Группа стала супергруппой — её id сменился навсегда. Переносим адресата (и всё,
        что портал помнит об этом чате) на новый id и повторяем туда же.
        """
        result, error = send(chat_id)
        new_chat_id = getattr(error, 'migrate_to', None) if result is None else None
        if not new_chat_id:
            return result, error, chat_id
        log.warning('client_cards: группа %s стала супергруппой %s — адресаты перенесены', chat_id, new_chat_id)
        try:
            with self._cursor() as cursor:
                queries.move_chat(cursor, chat_id, new_chat_id, now=self._now())
            if self._migrate_chat:
                self._migrate_chat(chat_id, new_chat_id)
        except Exception:  # noqa: BLE001 — перенос не должен стоить самого сообщения
            log.exception('client_cards: перенос чата %s → %s не записан', chat_id, new_chat_id)
        result, error = send(new_chat_id)
        return result, error, new_chat_id

    def deliver_request(self, request_id):
        """Отправить запрос в группу: текст, за ним файлы. Возвращает (ok, ошибка).

        Повтор безопасен: что уже ушло (есть номер сообщения в группе), второй раз не
        уходит — «Отправить ещё раз» досылает только недостающее.
        """
        with self._cursor() as cursor:
            request = queries.get_request(cursor, request_id)
            if not request:
                return False, 'Запрос не найден'
            # Запрос только в портале: в Telegram ему уходить некуда, и это не сбой.
            if request['delivery_status'] == rules.DELIVERY_NONE:
                return True, None
            destination = queries.get_destination(cursor, request['destination_id']) \
                if request['destination_id'] else None
            account = queries.get_account(cursor, request['account_id']) if request['account_id'] else None
            messages = queries.request_messages(cursor, request_id)
            # Вид карточки запроса: из переписки «Чатов Тез» — источник «WhatsApp» в сообщении группе.
            card_direction = queries.card_directions(cursor, [request.get('card_id')]).get(request.get('card_id'))
        chat_id = request['tg_chat_id'] or (destination or {}).get('chat_id')
        if not chat_id:
            return False, 'У отдела не привязана Telegram-группа'
        root_id = request['tg_message_id'] if request['delivery_status'] == 'sent' else None

        if not root_id:
            from wiki import offices as wiki_offices

            mentions = [{'username': name} for name in
                        wiki_offices.split_telegram_usernames((destination or {}).get('mention_usernames'))]
            # Запрос не из звонка (из чата Тез или из переписки WhatsApp «Чатов Тез») — так и сказано в
            # группе: отдел видит, откуда он.
            source = request.get('source') or rules.SOURCE_CARD
            chat_title = ((request.get('source_ref') or {}).get('title') or '') if source != rules.SOURCE_CARD else ''
            text = telegram.build_request_message(
                request_id=request_id, destination_title=request['destination_title'], body=request['body'],
                account=account, phone=request['phone'], topic_title=request['topic_title'],
                author_name=request['created_by_name'], mentions=mentions, admin_url=self._tez.admin_url(),
                type_title=request.get('type_title'), fields=request.get('fields'),
                order_number=request.get('order_number'),
                source_label=(' · '.join(part for part in (rules.source_label(source, card_direction), chat_title)
                                         if part)
                              if source != rules.SOURCE_CARD or card_direction == rules.DIRECTION_CHAT else None),
                direction=request.get('direction'))
            result, error, chat_id = self._send_following(
                chat_id, lambda target: transport.send_message(target, text))
            now = self._now()
            if result is None:
                with self._cursor() as cursor:
                    queries.set_delivery(cursor, request_id, status='failed', error=str(error), now=now)
                return False, str(error)
            root_id = result.get('message_id')
            # Строка, по которой ответ группы найдёт запрос, — сам запрос (первое сообщение нити).
            # Он уже уходил в группу другого отдела (запрос передали) — прежнюю связь не трогаем:
            # ответ в старой группе тоже найдёт запрос; новую группу помнит строка истории.
            root_row = next((item for item in messages if item['direction'] == 'out' and not item['file_ref']),
                            None)
            with self._cursor() as cursor:
                queries.set_delivery(cursor, request_id, status='sent', chat_id=chat_id, message_id=root_id,
                                     error=None, now=now)
                if root_row and not root_row['tg_message_id']:
                    queries.set_message_tg(cursor, root_row['id'], chat_id=chat_id, tg_message_id=root_id)
                else:
                    queries.add_message(cursor, request_id=request_id, direction=rules.MESSAGE_EVENT, now=now,
                                        body=rules.EVENT_SENT, note=request.get('tg_chat_title'),
                                        tg_chat_id=chat_id, tg_message_id=root_id)

        failed = self._send_files(request_id, chat_id, root_id,
                                  [item for item in messages
                                   if item['direction'] == 'out' and item['file_ref'] and not item['tg_message_id']])
        return (not failed), (failed or None)

    def _send_files(self, request_id, chat_id, reply_to, messages):
        """Файлы переписки — в группу реплаем. Возвращает текст первой ошибки или None.

        Отказ файла запрос не отменяет: текст уже у отдела, а файл остаётся у нас и
        открывается из карточки; досылается повторной отправкой.
        """
        first_error = None
        for item in messages:
            if not files.is_stored(item['file_ref']):
                continue
            data = files.load(self._gcs, item['file_ref'])
            if data is None:
                first_error = first_error or 'Файл «%s» не найден в хранилище' % (item['file_name'] or '')
                continue
            result, error, chat_id = self._send_following(
                chat_id, lambda target, item=item, data=data: transport.send_file(
                    target, name=item['file_name'] or 'file', data=data, mime=item['file_mime'],
                    kind=item['file_kind'], reply_to_message_id=reply_to,
                    caption=telegram.file_caption(request_id)))
            if result is None:
                log.warning('client_cards: файл запроса %s не ушёл: %s', request_id, error)
                first_error = first_error or 'Файл «%s» не ушёл в группу: %s' % (item['file_name'] or '', error)
                continue
            with self._cursor() as cursor:
                queries.set_message_tg(cursor, item['id'], chat_id=chat_id, tg_message_id=result.get('message_id'))
        return first_error

    def _request_for(self, cursor, ctx, request_id, *, act=False, for_update=False):
        request = queries.get_request(cursor, request_id, for_update=for_update)
        if not request:
            raise CardError('Запрос не найден', 'REQUEST_NOT_FOUND', 404)
        allowed = access.can_act_on_request(ctx, request) if act else access.can_view_request(ctx, request)
        if not allowed:
            raise CardError('Этот запрос вам не открыт', 'REQUEST_FORBIDDEN', 403)
        return request

    def request_detail(self, ctx, request_id, *, seen=True):
        """Запрос с перепиской и тем, что человек может с ним сделать.

        Открыв запрос, автор гасит своё «непрочитано», а получатель — свои уведомления по нему.
        """
        now = self._now()
        with self._cursor() as cursor:
            request = self._request_for(cursor, ctx, request_id)
            if seen and request['created_by'] == ctx['user_id'] and request['author_unread_count']:
                queries.mark_seen(cursor, request_id, ctx['user_id'], now=now)
                request['author_unread_count'] = 0
            if seen:
                queries.mark_notices_seen(cursor, request_id, ctx['user_id'], now=now)
            messages = queries.request_messages(cursor, request_id)
            # Внутренние комментарии (18.12.2026) — только тем, кому они открыты: оператору их нет.
            can_note = access.can_see_notes(ctx, request['department_id'])
            if not can_note:
                messages = [item for item in messages if item.get('direction') != rules.MESSAGE_NOTE]
            account = queries.get_account(cursor, request['account_id']) if request['account_id'] else None
            settings = queries.get_settings(cursor, request['department_id']) or {}
            can_assign = access.can_assign(ctx, request)
            can_transfer = access.can_transfer(ctx, request)
            # Кого можно назначить — работающие люди отдела-получателя; куда передать — другие
            # отделы того же раздела, которые операторам предлагаются.
            members = []
            if can_assign and request['destination_id']:
                people = queries.destination_members(cursor, [request['destination_id']]).get(
                    request['destination_id'], [])
                members = [item for item in people if item['working']]
            targets = []
            if can_transfer:
                targets = [item for item in queries.destinations(cursor, request['department_id'])
                           if item['id'] != request['destination_id']]
            participants = queries.request_participants(cursor, request_id)
        return {'request': request, 'messages': messages, 'account': account,
                'can_act': access.can_act_on_request(ctx, request),
                'can_move': access.can_move_request(ctx, request),
                'can_take': access.can_take(ctx, request),
                'can_assign': can_assign, 'can_transfer': can_transfer,
                'can_reopen': access.can_reopen(ctx, request),
                # Присоединиться к запросу и исправить его причину (17.12.2026).
                'participants': participants, 'joined': access.is_participant(ctx, request),
                'can_join': access.can_join(ctx, request),
                'can_correct_topic': access.can_correct_topic(ctx, request),
                'can_note': can_note,
                'members': members, 'targets': targets,
                'labels': settings.get('stage_labels') or {}, 'hidden': settings.get('stages_hidden') or []}

    def add_note(self, ctx, request_id, *, body):
        """Внутренний комментарий в переписке запроса (владелец, 18.12.2026: «как в чат2деск, его не видят
        операторы»). Пишут те, кому комментарии открыты (access.can_see_notes), и в закрытом запросе тоже.
        Только строка переписки: в Telegram-группу и партнёру не уходит, «непрочитанное» автора, свежесть
        запроса и уведомления не трогает — иначе оператор увидел бы точку «есть новое» без нового."""
        text = rules.clean_text(body, rules.REQUEST_BODY_LIMIT)
        if not text:
            raise CardError('Напишите комментарий', 'REQUEST_NOTE_EMPTY', fields={'body': 'Напишите комментарий'})
        now = self._now()
        with self._cursor() as cursor:
            request = self._request_for(cursor, ctx, request_id)
            if not access.can_see_notes(ctx, request['department_id']):
                raise CardError('Внутренние комментарии вам не открыты', 'REQUEST_NOTE_FORBIDDEN', 403)
            queries.add_message(cursor, request_id=request_id, direction=rules.MESSAGE_NOTE, now=now, body=text,
                                author_user_id=ctx['user_id'], author_name=ctx['name'])
        return self.request_detail(ctx, request_id, seen=False)

    def join_request(self, ctx, request_id):
        """«Присоединиться к запросу» (владелец, 17.12.2026): следить за ним — уведомления о новом,
        писать в общую переписку. Строкой истории — кто присоединился."""
        now = self._now()
        with self._cursor() as cursor:
            request = self._request_for(cursor, ctx, request_id)
            if not access.can_join(ctx, request):
                if access.is_participant(ctx, request):
                    return self.request_detail(ctx, request_id, seen=False)
                raise CardError('Присоединиться к этому запросу нельзя', 'REQUEST_JOIN_FORBIDDEN', 403)
            if queries.add_participant(cursor, request_id, ctx['user_id'], now=now):
                self._event(cursor, ctx, request_id, rules.EVENT_JOINED, now=now)
        return self.request_detail(ctx, request_id)

    def leave_request(self, ctx, request_id):
        """Перестать следить за запросом. Видеть его человек может и дальше, если видел до этого."""
        now = self._now()
        with self._cursor() as cursor:
            request = self._request_for(cursor, ctx, request_id)
            if queries.remove_participant(cursor, request_id, ctx['user_id']):
                self._event(cursor, ctx, request_id, rules.EVENT_LEFT, now=now)
                queries.mark_notices_seen(cursor, request_id, ctx['user_id'], now=now)
        try:
            return self.request_detail(ctx, request_id)
        except CardError as failure:
            if failure.status != 403:
                raise
        # Без участия запрос ему больше не виден — экран закрывает окно.
        return {'request': request, 'messages': [], 'account': None, 'left': True}

    def correct_topic(self, ctx, request_id, *, category_id, subcategory_id=None):
        """Исправить причину (категорию) пришедшего запроса (владелец, 17.12.2026: «для ООЗ —
        редактирования категорий после выбора опера»).

        Причина запроса и обращения, по которому он создан, становится новой: отчёты по причинам
        считают исправленное. Ошибка оператора — строкой в отчёт «Ошибки в категориях» (Анель
        проводит тренинг) и в историю запроса. Причина проверяется как в карточке: самый
        глубокий уровень, видимая, из ветки того, кто звонил.
        """
        now = self._now()
        with self._cursor() as cursor:
            request = self._request_for(cursor, ctx, request_id, for_update=True)
            if not access.can_correct_topic(ctx, request):
                raise CardError('Исправлять причину этого запроса вам нельзя', 'REQUEST_TOPIC_FORBIDDEN', 403)
            index = queries.category_index(cursor, request['department_id'])
            card = queries.get_card(cursor, request['card_id']) if request.get('card_id') else None
            try:
                picked = rules.normalize_topics([{'category_id': category_id, 'subcategory_id': subcategory_id}],
                                                index, audiences=rules.card_audiences(card) if card else None)
            except ValueError as error:
                raise CardError(str(error), 'REQUEST_BAD_TOPIC', fields={'topic': str(error)})
            new = picked[0]
            old = (request.get('topic_category_id'), request.get('topic_subcategory_id'))
            if new == old:
                return self.request_detail(ctx, request_id, seen=False)
            node = new[1] if new[1] is not None else new[0]
            new_title = rules.topic_path_text([index[item]['title'] for item in rules.category_path(index, node)])
            old_title = request.get('topic_title') or ''
            queries.update_request(cursor, request_id, {
                'topic_title': new_title, 'topic_category_id': new[0], 'topic_subcategory_id': new[1],
                'last_message_at': now}, now=now)
            if card:
                queries.replace_card_topic(cursor, card['id'], old if old[0] is not None else None, new)
            queries.add_correction(cursor, request=request, operator_name=request.get('created_by_name'),
                                   from_topic=old, from_title=old_title, to_topic=new, to_title=new_title,
                                   by=ctx['user_id'], by_name=ctx['name'], now=now)
            self._event(cursor, ctx, request_id, rules.EVENT_TOPIC_CORRECTED, now=now,
                        note='«%s» → «%s»' % (old_title or 'без причины', new_title))
            self._notify_participants(cursor, request, now=now, exclude=ctx['user_id'])
        self._changed(request_id)
        return self.request_detail(ctx, request_id)

    def _request_scope(self, ctx, department_id=None):
        """Что человек видит в списке: {department_ids — отделы целиком (ведёт все их запросы или
        он оператор этой линии — видит все запросы отдела), queue_ids — его отделы-получатели,
        viewer_id — он сам (свои и где он ответственный)}."""
        departments = access.section_department_ids(ctx)
        if department_id is not None:
            departments = [dep for dep in departments if dep == int(department_id)]
        whole = [dep for dep in departments if access.sees_department_requests(ctx, dep)]
        queues = [queue_id for queue_id, item in (ctx.get('queues') or {}).items()
                  if int(item['department_id']) in departments and int(item['department_id']) not in whole]
        return {'department_ids': whole, 'queue_ids': sorted(int(x) for x in queues),
                'viewer_id': ctx['user_id'] if departments else None}

    def list_requests(self, ctx, *, department_id=None, mine=False, status=None, stage=None, search=None,
                      before=None, filters=None, sort=None):
        """Запросы раздела: тем, кто ведёт доску отдела, и операторам его линии — все запросы
        отдела, людям отдела-получателя — запросы их отдела, остальным — свои. (строки, есть ли
        ещё, аккаунты строк)."""
        page = self.requests_page(ctx, department_id=department_id, mine=mine, status=status, stage=stage,
                                  search=search, before=before, filters=filters, sort=sort)
        return page['rows'], page['has_more'], page['names']

    def requests_page(self, ctx, *, department_id=None, mine=False, status=None, stage=None, search=None,
                      before=None, filters=None, sort=None, summary=False):
        """Порция списка «Запросы» с фильтрами (владелец, 07.12.2026: «в формате строк… с
        фильтрацией всей нужной»; IC-370, п. 8 — ещё тип, город, исполнитель, просрочка).

        filters — фильтры списка (queries._requests_where); category_id в них — причина любого
        уровня: в список попадают и запросы по её подтемам. «Автор» (created_by) — только у
        тех, кто видит чужие запросы: оператору и так видны лишь свои. assignee 'me' — «мои».

        summary — заодно то, что нужно строке статусов и фильтрам: counts — сколько запросов
        в каждой стадии при тех же фильтрах и поиске, authors, assignees и cities — варианты
        фильтров. Всё одним соединением с базой.
        """
        scope = self._request_scope(ctx, department_id)
        result = {'rows': [], 'has_more': False, 'names': {}, 'labels': {}}
        if summary:
            result.update(counts={stage: 0 for stage in rules.REQUEST_STAGES}, authors=[], assignees=[],
                          cities=[])
        if not (scope['department_ids'] or scope['queue_ids'] or scope['viewer_id']):
            return result
        sees_others = bool(scope['department_ids'] or scope['queue_ids'])
        own = ctx['user_id'] if (mine or not sees_others) else None
        filters = dict(filters or {})
        if own:
            filters.pop('created_by', None)
        if filters.get('assignee') == 'me':
            filters['assignee'] = ctx['user_id']
        category_id = filters.pop('category_id', None)
        now = self._now()
        with self._cursor() as cursor:
            if category_id:
                filters['category_nodes'] = queries.category_subtree_ids(cursor, category_id)
            rows, has_more = queries.list_requests(
                cursor, scope['department_ids'], author_id=own, status=status, stage=stage, search=search,
                before=before, limit=REQUESTS_PAGE, filters=filters, sort=sort or rules.REQUEST_SORT_UPDATED,
                queue_ids=scope['queue_ids'], viewer_id=scope['viewer_id'], now=now)
            result.update(rows=rows, has_more=has_more,
                          names=queries.account_names(cursor, [row['account_id'] for row in rows]),
                          labels=queries.department_settings_labels(cursor, {row['department_id'] for row in rows}))
            if summary:
                visible = dict(queue_ids=scope['queue_ids'], viewer_id=scope['viewer_id'])
                result['counts'] = queries.request_counts(cursor, scope['department_ids'], author_id=own,
                                                          search=search, filters=filters, now=now, **visible)
                if sees_others and not own:
                    result['authors'] = queries.request_authors(cursor, scope['department_ids'], **visible)
                    result['assignees'] = queries.request_assignees(cursor, scope['department_ids'], **visible)
                result['cities'] = queries.request_cities(cursor, scope['department_ids'], **visible)
        return result

    def _handler_targets(self, cursor, request):
        """Кому из получателей сказать о новом в запросе: ответственному, а без него — людям
        отдела-получателя."""
        if request.get('assignee_id'):
            return [request['assignee_id']]
        return queries.queue_people(cursor, request.get('destination_id'))

    def reply(self, ctx, request_id, *, body, uploads=None, reply_to=None, via=None):
        """Пишут в открытую нить запроса. via — rules.VIA_PARTNER: пишет сотрудник из чата Тез
        через API партнёра (строка помечается, партнёру она не возвращается).

        Запрос с Telegram-группой: текст и файлы уходят в группу реплаем. reply_to — строка
        переписки, на которую отвечают; номер сообщения в группе берётся из базы и только в
        пределах этого запроса — номером с клиента бота можно было бы заставить ответить на
        любое сообщение рабочей группы.

        Запрос только в портале: переписка остаётся в портале — автор спрашивает и отвечает,
        получатели отвечают ему и просят недостающее (их сообщение автору — «непрочитано»,
        сообщение автора — уведомление ответственному).
        """
        text = rules.clean_text(body, 3000)
        uploads = self._check_uploads(uploads)
        if not text and not uploads:
            raise CardError('Напишите сообщение или приложите файл', 'REQUEST_EMPTY')
        with self._cursor() as cursor:
            request = self._request_for(cursor, ctx, request_id, act=True)
            if request['stage'] in rules.REQUEST_STAGES_CLOSED:
                raise CardError('Запрос закрыт — написать в него можно, когда его вернут в работу',
                                'REQUEST_CLOSED', 409)
            board_only = request['delivery_status'] == rules.DELIVERY_NONE
            if not board_only and (request['delivery_status'] != 'sent' or not request['tg_message_id']):
                raise CardError('Запрос ещё не доставлен в группу — отправьте его ещё раз',
                                'REQUEST_NOT_DELIVERED', 409)
            target = queries.get_message(cursor, request_id, reply_to) if reply_to else None
            # У запроса без группы отвечать «реплаем» не на что: номеров сообщений Telegram нет.
            if reply_to and (board_only or not (target and target['tg_message_id'])):
                raise CardError('Сообщение, на которое отвечаете, не найдено', 'REQUEST_BAD_REPLY', 404)
        if board_only:
            detail = self._reply_on_board(ctx, request, text, uploads, via=via)
            self._changed(request_id)
            return detail, None
        stored = self._store_uploads(uploads)
        chat_id = request['tg_chat_id']
        anchor = (target or {}).get('tg_message_id') or request['tg_message_id']
        now = self._now()
        handler = access.handles_request(ctx, request)
        if text:
            message = telegram.build_reply_message(request_id=request_id, author_name=ctx['name'], body=text)
            result, error, chat_id = self._send_following(
                chat_id, lambda dest: transport.send_message(dest, message, reply_to_message_id=anchor))
            if result is None:
                files.drop(self._gcs, [item['ref'] for item in stored])
                raise CardError('Сообщение не ушло в группу: %s' % error, 'REQUEST_SEND_FAILED', 502)
            with self._cursor() as cursor:
                queries.add_message(cursor, request_id=request_id, direction='out', now=now, body=text,
                                    author_user_id=ctx['user_id'], author_name=ctx['name'],
                                    tg_chat_id=chat_id, tg_message_id=result.get('message_id'),
                                    reply_to_tg_message_id=anchor, via=via)
                if handler and request['created_by'] != ctx['user_id']:
                    # Получатель ответил из портала — для автора это ответ, как из самой группы.
                    queries.touch_inbound(cursor, request_id, now=now)
                    queries.queue_author_answer_copy(cursor, request_id, now=now, exclude=ctx['user_id'])
                else:
                    queries.touch_outbound(cursor, request_id, now=now)
                    queries.add_notices(cursor, request_id, self._assignee_only(request), rules.NOTICE_REPLY,
                                        now=now, exclude=ctx['user_id'])
                self._notify_participants(cursor, request, now=now, exclude=ctx['user_id'])
            anchor = result.get('message_id')
        error = None
        if stored:
            with self._cursor() as cursor:
                rows = []
                for item in stored:
                    message_id = queries.add_message(
                        cursor, request_id=request_id, direction='out', now=now,
                        author_user_id=ctx['user_id'], author_name=ctx['name'], file=item, via=via)
                    rows.append({'id': message_id, 'file_ref': item['ref'], 'file_name': item['name'],
                                 'file_mime': item['mime'], 'file_kind': item['kind'], 'tg_message_id': None,
                                 'direction': 'out'})
                queries.touch_outbound(cursor, request_id, now=now)
            error = self._send_files(request_id, chat_id, anchor, rows)
        self._changed(request_id)
        return self.request_detail(ctx, request_id), error

    @staticmethod
    def _assignee_only(request):
        """Автор написал — уведомление ответственному; запрос ещё не приняли — его и так видят
        в очереди «Новый», и будить весь отдел каждым сообщением автора было бы шумом."""
        return [request['assignee_id']] if request.get('assignee_id') else []

    def _reply_on_board(self, ctx, request, text, uploads, via=None):
        """Сообщение в переписку запроса без группы: остаётся в портале.

        Пишет тот, кто ведёт запрос (ответственный, руководитель отдела-получателя, ведущий
        все запросы) — строка in: это ответ автору, у автора загорается «непрочитано». Пишет
        автор или его коллега по линии — строка out: вопрос получателям, ответственному
        приходит уведомление.
        """
        request_id = request['id']
        stored = self._store_uploads(uploads)
        handler = access.handles_request(ctx, request) and not (
            request['created_by'] is not None and int(request['created_by']) == int(ctx['user_id']))
        direction = 'in' if handler else 'out'
        now = self._now()
        try:
            with self._cursor() as cursor:
                if text:
                    queries.add_message(cursor, request_id=request_id, direction=direction, now=now, body=text,
                                        author_user_id=ctx['user_id'], author_name=ctx['name'], via=via)
                for item in stored:
                    queries.add_message(cursor, request_id=request_id, direction=direction, now=now,
                                        author_user_id=ctx['user_id'], author_name=ctx['name'], file=item,
                                        via=via)
                if handler:
                    queries.touch_inbound(cursor, request_id, now=now)
                    queries.queue_author_answer_copy(cursor, request_id, now=now, exclude=ctx['user_id'])
                else:
                    queries.touch_outbound(cursor, request_id, now=now)
                    queries.add_notices(cursor, request_id, self._assignee_only(request), rules.NOTICE_REPLY,
                                        now=now, exclude=ctx['user_id'])
                self._notify_participants(cursor, request, now=now, exclude=ctx['user_id'])
        except Exception:
            files.drop(self._gcs, [item['ref'] for item in stored])
            raise
        return self.request_detail(ctx, request_id)

    def _event(self, cursor, ctx, request_id, event, *, now, note=None, via=None):
        """Строка истории запроса (п. 9 ТЗ): кто и что сделал, с подробностью."""
        queries.add_message(cursor, request_id=request_id, direction=rules.MESSAGE_EVENT, now=now, body=event,
                            author_user_id=ctx['user_id'], author_name=ctx['name'],
                            note=rules.clean_text(note, rules.NOTE_LIMIT) or None, via=via)

    def take_request(self, ctx, request_id):
        """«Принять в работу» (п. 4 ТЗ): человек становится ответственным за запрос.

        Двое нажали одновременно — запрос достаётся одному, второй узнаёт, кто его взял.
        Остальным людям отдела уведомление «новый запрос» больше ни к чему — гасим его.
        """
        now = self._now()
        with self._cursor() as cursor:
            request = self._request_for(cursor, ctx, request_id)
            if not access.can_take(ctx, request):
                if request.get('assignee_name') and access.is_open(request):
                    raise CardError('Запрос уже принял(а) %s' % request['assignee_name'], 'REQUEST_TAKEN', 409)
                raise CardError('Принять этот запрос в работу нельзя', 'REQUEST_TAKE_FORBIDDEN', 403)
            if not queries.take_request(cursor, request_id, user_id=ctx['user_id'], user_name=ctx['name'], now=now):
                taken = queries.get_request(cursor, request_id)
                raise CardError('Запрос уже принял(а) %s' % ((taken or {}).get('assignee_name') or 'коллега'),
                                'REQUEST_TAKEN', 409)
            self._event(cursor, ctx, request_id, rules.EVENT_TAKEN, now=now)
            queries.clear_notices(cursor, request_id, rules.NOTICE_NEW, now=now)
            self._notify_participants(cursor, request, now=now, exclude=ctx['user_id'])
        self._changed(request_id)
        return self.request_detail(ctx, request_id)

    def assign_request(self, ctx, request_id, user_id):
        """Назначить ответственного или передать запрос коллеге (п. 4 ТЗ: «переназначение
        исполнителя»). Ответственным может быть только работающий человек отдела-получателя."""
        try:
            user_id = int(user_id)
        except (TypeError, ValueError):
            raise CardError('Выберите, кому назначить запрос', 'REQUEST_BAD_ASSIGNEE',
                            fields={'assignee': 'Выберите сотрудника'})
        now = self._now()
        with self._cursor() as cursor:
            request = self._request_for(cursor, ctx, request_id, for_update=True)
            if not access.can_assign(ctx, request):
                raise CardError('Назначать ответственного по этому запросу вам нельзя', 'REQUEST_ASSIGN_FORBIDDEN',
                                403)
            people = {item['user_id']: item for item in queries.destination_members(
                cursor, [request['destination_id']]).get(request['destination_id'], []) if item['working']}
            person = people.get(user_id)
            if person is None:
                raise CardError('Назначить можно только сотрудника отдела «%s»'
                                % (request['destination_title'] or 'получателя'), 'REQUEST_BAD_ASSIGNEE',
                                fields={'assignee': 'Выберите сотрудника отдела'})
            if request['assignee_id'] == user_id:
                return self.request_detail(ctx, request_id)
            fields = {'assignee_id': user_id, 'assignee_name': person['name'], 'assigned_at': now,
                      'accepted_at': request['accepted_at'] or now, 'last_message_at': now}
            if request['stage'] == rules.STAGE_NEW:
                fields.update(stage=rules.STAGE_IN_WORK, stage_changed_at=now, stage_changed_by=ctx['user_id'],
                              stage_changed_by_name=ctx['name'])
            queries.update_request(cursor, request_id, fields, now=now)
            self._event(cursor, ctx, request_id, rules.EVENT_ASSIGNED, now=now, note=person['name'])
            queries.clear_notices(cursor, request_id, rules.NOTICE_NEW, now=now)
            queries.add_notices(cursor, request_id, [user_id], rules.NOTICE_ASSIGNED, now=now,
                                exclude=ctx['user_id'])
            self._notify_participants(cursor, request, now=now, exclude=ctx['user_id'])
        self._changed(request_id)
        return self.request_detail(ctx, request_id)

    def transfer_request(self, ctx, request_id, destination_id, note=None):
        """Передать запрос другому отделу (п. 4 ТЗ: «если изначально выбран неверный
        получатель. История обработки при этом сохраняется»).

        Запрос встаёт в очередь нового отдела — «Новый», без ответственного; сроки считаются
        заново по новому отделу (и типу, если он из этого отдела). Переписка, история и прежние
        сообщения в группе остаются при запросе. У нового отдела есть Telegram-группа — запрос
        уходит и туда.
        """
        now = self._now()
        with self._cursor() as cursor:
            request = self._request_for(cursor, ctx, request_id, for_update=True)
            if not access.can_transfer(ctx, request):
                raise CardError('Передать этот запрос вам нельзя', 'REQUEST_TRANSFER_FORBIDDEN', 403)
            target = queries.get_destination(cursor, destination_id) if destination_id else None
            if (not target or target['department_id'] != request['department_id'] or not target['is_active']
                    or target['id'] == request['destination_id']):
                raise CardError('Выберите другой отдел из списка', 'REQUEST_BAD_DESTINATION',
                                fields={'destination': 'Выберите отдел'})
            request_type = queries.get_request_type(cursor, request['type_id']) if request['type_id'] else None
            if request_type and request_type['destination_id'] != target['id']:
                request_type = None
            accept_min, resolve_min = rules.effective_sla(target, request_type)
            fields = {
                'destination_id': target['id'], 'destination_title': target['title'],
                'assignee_id': None, 'assignee_name': None, 'assigned_at': None,
                'stage': rules.STAGE_NEW, 'stage_changed_at': now, 'stage_changed_by': ctx['user_id'],
                'stage_changed_by_name': ctx['name'], 'paused_at': None,
                'accept_due_at': rules.due_at(now, accept_min), 'resolve_due_at': rules.due_at(now, resolve_min),
                'accepted_at': None, 'accept_overdue_at': None, 'resolve_overdue_at': None,
                'tg_chat_id': target.get('chat_id'), 'tg_chat_title': target.get('chat_title'),
                'tg_message_id': None,
                'delivery_status': rules.DELIVERY_PENDING if target.get('chat_id') else rules.DELIVERY_NONE,
                'delivery_error': None, 'last_message_at': now,
            }
            queries.update_request(cursor, request_id, fields, now=now)
            route = '%s → %s' % (request['destination_title'] or 'Без отдела', target['title'])
            comment = rules.clean_text(note, rules.NOTE_LIMIT)
            self._event(cursor, ctx, request_id, rules.EVENT_TRANSFERRED, now=now,
                        note=route + ('\n' + comment if comment else ''))
            queries.clear_notices(cursor, request_id, None, now=now)
            queries.add_notices(cursor, request_id, queries.queue_people(cursor, target['id']), rules.NOTICE_NEW,
                                now=now, exclude=ctx['user_id'])
            self._notify_participants(cursor, request, now=now, exclude=ctx['user_id'])
        error = self.deliver_request(request_id)[1] if target.get('chat_id') else None
        self._changed(request_id)
        try:
            return self.request_detail(ctx, request_id), error
        except CardError as failure:
            if failure.status != 403:
                raise
        # Передал в отдел, где его нет, — запрос ему больше не виден: в ответе только то, что
        # передача состоялась (экран закрывает окно и называет новый отдел), без переписки.
        with self._cursor() as cursor:
            request = queries.get_request(cursor, request_id)
        return {'request': request, 'messages': [], 'account': None, 'can_act': False, 'can_move': False,
                'can_take': False, 'can_assign': False, 'can_transfer': False, 'can_reopen': False,
                'participants': [], 'joined': False, 'can_join': False, 'can_correct_topic': False,
                'members': [], 'targets': [], 'labels': {}, 'hidden': [], 'left': True}, error

    def set_request_stage(self, ctx, request_id, stage, resolution=None):
        """Сменить статус запроса — в любую стадию, в том числе обратно в работу.

        Меняют те, кто ведёт запрос (access.can_move_request). Решён и Отменён — только с
        итогом или причиной (п. 5 ТЗ): их видит автор. «Новый» возвращает запрос в очередь
        отдела без ответственного; любая другая стадия без ответственного делает им того, кто перенёс
        или закрыл.
        «Требуется информация» в отделе с паузой срока останавливает срок решения, выход из
        неё сдвигает срок на длину паузы (п. 7). Возврат закрытого — «возврат в работу» в
        аналитике (п. 9). Перенос остаётся строкой в переписке; закрытие уходит короткой
        отбивкой в Telegram-группу запроса, иначе там продолжат разбираться.
        """
        if stage not in rules.REQUEST_STAGES:
            raise CardError('Такой стадии на доске нет', 'REQUEST_BAD_STAGE')
        resolution_text = rules.clean_text(resolution, rules.RESOLUTION_LIMIT) or None
        now = self._now()
        changed = False
        with self._cursor() as cursor:
            request = self._request_for(cursor, ctx, request_id, for_update=True)
            if not access.can_move_request(ctx, request):
                raise CardError('Менять статус запроса могут те, кто его ведёт', 'REQUEST_MOVE_FORBIDDEN', 403)
            settings = queries.get_settings(cursor, request['department_id']) or {}
            if stage != request['stage'] and stage in (settings.get('stages_hidden') or ()):
                raise CardError('Этот статус у отдела скрыт', 'REQUEST_BAD_STAGE')
            problem = rules.resolution_problem(stage, resolution) if stage != request['stage'] else None
            if problem:
                raise CardError(problem, 'REQUEST_RESOLUTION_REQUIRED', fields={'resolution': problem})
            resolution = resolution_text
            if stage != request['stage']:
                fields = self._stage_fields(ctx, request, stage, resolution, self._request_sla(cursor, request), now)
                notify = stage in rules.REQUEST_STAGES_NOTIFY_AUTHOR
                queries.update_request(cursor, request_id, fields, now=now, notify_author=notify,
                                       author_exclude=ctx['user_id'])
                queries.add_message(cursor, request_id=request_id, direction=rules.MESSAGE_STAGE, now=now,
                                    body=stage, author_user_id=ctx['user_id'], author_name=ctx['name'],
                                    note=resolution if stage in rules.STAGES_NEED_RESOLUTION else None)
                if notify:
                    queries.queue_author_answer_copy(cursor, request_id, now=now, exclude=ctx['user_id'])
                if stage in rules.REQUEST_STAGES_CLOSED:
                    queries.clear_notices(cursor, request_id, None, now=now)
                elif stage == rules.STAGE_NEW:
                    # Вернули в очередь — отдел снова должен его увидеть.
                    queries.add_notices(cursor, request_id, queries.queue_people(cursor, request['destination_id']),
                                        rules.NOTICE_NEW, now=now, exclude=ctx['user_id'])
                elif fields.get('assignee_id') and not request['assignee_id']:
                    queries.clear_notices(cursor, request_id, rules.NOTICE_NEW, now=now)
                self._notify_participants(cursor, request, now=now, exclude=ctx['user_id'])
                changed = True
        if changed:
            self._changed(request_id)
        if (changed and stage in rules.REQUEST_STAGES_CLOSED and request['tg_chat_id']
                and request['tg_message_id']):
            notice = telegram.build_stage_notice(request_id=request_id, stage=stage, actor_name=ctx['name'],
                                                 label=rules.stage_label(stage, settings.get('stage_labels')),
                                                 resolution=resolution)
            self._send_following(request['tg_chat_id'], lambda dest: transport.send_message(
                dest, notice, reply_to_message_id=request['tg_message_id']))
        return self.request_detail(ctx, request_id)

    @staticmethod
    def _request_sla(cursor, request):
        """(минут на принятие, минут на решение, пауза на «Требуется информация») запроса:
        срок отдела-получателя, а у типа из этого отдела — его собственный."""
        destination = queries.get_destination(cursor, request['destination_id']) \
            if request.get('destination_id') else None
        request_type = queries.get_request_type(cursor, request['type_id']) if request.get('type_id') else None
        if request_type and destination and request_type['destination_id'] != destination['id']:
            request_type = None
        accept_min, resolve_min = rules.effective_sla(destination, request_type)
        return accept_min, resolve_min, bool((destination or {}).get('pause_on_info'))

    @staticmethod
    def _stage_fields(ctx, request, stage, resolution, sla, now):
        """Что меняется в запросе вместе со стадией (см. set_request_stage). sla — _request_sla."""
        _accept_min, resolve_min, pause_on_info = sla
        closing = stage in rules.REQUEST_STAGES_CLOSED
        was_closed = request['stage'] in rules.REQUEST_STAGES_CLOSED
        answered = request.get('last_inbound_at') is not None
        fields = {
            'stage': stage, 'stage_changed_at': now, 'stage_changed_by': ctx['user_id'],
            'stage_changed_by_name': ctx['name'], 'last_message_at': now,
            'status': rules.closed_status_for_stage(stage) or (
                rules.REQUEST_ANSWERED if answered else rules.REQUEST_OPEN),
        }
        due = request.get('resolve_due_at')
        if request.get('paused_at'):
            due = rules.resume_due(due, request['paused_at'], now)
            fields.update(resolve_due_at=due, paused_at=None)
        if stage == rules.STAGE_NEEDS_INFO and due and pause_on_info and not closing:
            fields['paused_at'] = now
        if closing:
            fields.update(resolved_at=now, resolved_by=ctx['user_id'], resolved_by_name=ctx['name'],
                          resolution=resolution)
        else:
            fields.update(resolved_at=None, resolved_by=None, resolved_by_name=None)
            if was_closed:
                # Возврат в работу (п. 9 — «количество возвратов»): новый срок решения от
                # возврата, если срок у отдела или типа есть.
                fields.update(resolution=None, reopen_count=int(request.get('reopen_count') or 0) + 1,
                              resolve_overdue_at=None, resolve_due_at=rules.due_at(now, resolve_min))
        if stage == rules.STAGE_NEW:
            fields.update(assignee_id=None, assignee_name=None, assigned_at=None)
        elif not request.get('assignee_id'):
            # Запрос без ответственного берёт тот, кто его перенёс или закрыл: он его и разобрал. Раньше
            # закрытый сразу из «Нового» (минуя «Принять в работу») оставался без ответственного — владелец,
            # 18.12.2026: «почему-то по первому и по 7 запросу не имеется исполнителей».
            fields.update(assignee_id=ctx['user_id'], assignee_name=ctx['name'], assigned_at=now,
                          accepted_at=request.get('accepted_at') or now)
        return fields

    def reopen_request(self, ctx, request_id, note=None, via=None):
        """«Вернуть в работу» — автору, если вопрос остался нерешённым (п. 5 ТЗ).

        С ответственным запрос встаёт «В работу» к нему же, без — «Новым» в очередь отдела.
        Почему вернули — строкой истории; ответственному (или отделу) — уведомление. via —
        rules.VIA_PARTNER: вернули из чата Тез через API партнёра.
        """
        now = self._now()
        with self._cursor() as cursor:
            request = self._request_for(cursor, ctx, request_id, for_update=True)
            if not access.can_reopen(ctx, request):
                raise CardError('Вернуть в работу можно свой закрытый запрос', 'REQUEST_REOPEN_FORBIDDEN', 403)
            # С ответственным — к нему «В работу»; без — «Новым» в очередь (автор ответственным не
            # становится: у «Нового» ответственного нет).
            stage = rules.STAGE_IN_WORK if request['assignee_id'] else rules.STAGE_NEW
            fields = self._stage_fields(ctx, request, stage, None, self._request_sla(cursor, request), now)
            queries.update_request(cursor, request_id, fields, now=now)
            self._event(cursor, ctx, request_id, rules.EVENT_REOPENED, now=now, note=note, via=via)
            kind = rules.NOTICE_REPLY if request['assignee_id'] else rules.NOTICE_NEW
            targets = [request['assignee_id']] if request['assignee_id'] else \
                queries.queue_people(cursor, request['destination_id'])
            queries.add_notices(cursor, request_id, targets, kind, now=now, exclude=ctx['user_id'])
            self._notify_participants(cursor, request, now=now, exclude=ctx['user_id'])
        self._changed(request_id)
        return self.request_detail(ctx, request_id)

    def retry_delivery(self, ctx, request_id):
        with self._cursor() as cursor:
            self._request_for(cursor, ctx, request_id, act=True)
        _ok, error = self.deliver_request(request_id)
        return self.request_detail(ctx, request_id), error

    def open_requests_for_card(self, ctx, card_id):
        """Открытые запросы по человеку из карточки (п. 10 ТЗ): показываются, когда оператор
        создаёт запрос, — дополнить существующий вместо второго по тому же вопросу."""
        with self._cursor() as cursor:
            card = self._card_for(cursor, ctx, card_id, edit=True)
            rows = queries.client_open_requests(cursor, card['department_id'], account_id=card['account_id'],
                                                phone=card['phone'])
            names = queries.account_names(cursor, [row['account_id'] for row in rows])
            labels = queries.department_settings_labels(cursor, [card['department_id']])
        return rows, names, labels

    def request_file(self, ctx, request_id, message_id, download=False):
        """Вложение переписки: {'url'} — ссылка на наш файл, {'data', 'mime', 'name'} — файл из
        Telegram (его прислали в группу, у нас его нет). download — ссылка, которая отдаёт файл
        скачиванием («Скачать» в просмотре фото)."""
        with self._cursor() as cursor:
            self._request_for(cursor, ctx, request_id)
            message = queries.get_message(cursor, request_id, message_id)
        if not message or not message['file_ref']:
            raise CardError('Файл не найден', 'REQUEST_FILE_NOT_FOUND', 404)
        if files.is_stored(message['file_ref']):
            url = files.signed_url(self._gcs, message['file_ref'], content_type=message['file_mime'],
                                   filename=message['file_name'], download=download)
            if not url:
                raise CardError('Файл сейчас не открыть — хранилище не ответило', 'REQUEST_STORAGE', 503)
            return {'url': url}
        data, error = transport.fetch_file(message['file_ref'])
        if data is None:
            raise CardError('Telegram не отдал файл: %s' % error, 'REQUEST_FILE_UNAVAILABLE', 502)
        return {'data': data, 'mime': message['file_mime'], 'name': message['file_name']}

    def photo_urls(self, messages):
        """Временные ссылки на наши фото переписки — одним проходом для всей нити: {id строки: ссылка}.
        Переписка показывает фото сразу, без запроса за каждым (владелец, 18.12.2026: «чтобы они были
        видны без самого нажатия»). Фото из Telegram (их у нас нет) экран дозапрашивает сам."""
        urls = {}
        for message in messages or ():
            if message.get('file_kind') != files.KIND_PHOTO or not files.is_stored(message.get('file_ref')):
                continue
            url = files.signed_url(self._gcs, message['file_ref'], content_type=message.get('file_mime'),
                                   filename=message.get('file_name'))
            if url:
                urls[message['id']] = url
        return urls

    def ingest_group_reply(self, *, chat_id, reply_to_message_id, message):
        """Ответ сотрудника в группе → строка переписки запроса и «непрочитано» автору.

        Возвращает {'request_id'} либо None — ответили не на запрос (реплай на сообщение
        другого раздела): не ошибка, просто не наше.
        """
        body = telegram.message_text(message)
        attachment = telegram.extract_attachment(message)
        if not body and not attachment:
            return None
        from_user = message.get('from') if isinstance(message, dict) else getattr(message, 'from_user', None)
        get = (from_user.get if isinstance(from_user, dict)
               else (lambda key, default=None: getattr(from_user, key, default)))
        message_id = (message.get('message_id') if isinstance(message, dict)
                      else getattr(message, 'message_id', None))
        file = None
        if attachment:
            kind = attachment['kind']
            file = {'ref': attachment['file_id'], 'name': attachment.get('name'), 'mime': attachment.get('mime'),
                    'size': attachment.get('size'),
                    'kind': (files.KIND_PHOTO if kind == 'photo'
                             else files.KIND_VIDEO if kind in ('video', 'video_note', 'animation')
                             else files.KIND_DOCUMENT)}
        now = self._now()
        with self._cursor() as cursor:
            request_id = queries.find_request_by_tg_message(cursor, chat_id, reply_to_message_id)
            if not request_id:
                return None
            added = queries.add_message(
                cursor, request_id=request_id, direction='in', now=now, body=body,
                author_name=telegram.sender_name(from_user), tg_chat_id=chat_id, tg_message_id=message_id,
                tg_from_id=get('id') if from_user is not None else None,
                tg_username=get('username') if from_user is not None else None,
                reply_to_tg_message_id=reply_to_message_id, file=file)
            # Повтор апдейта Telegram: ответ уже в нити, второй раз автора не тревожим.
            if added is not None:
                queries.touch_inbound(cursor, request_id, now=now)
                queries.queue_author_answer_copy(cursor, request_id, now=now)
                request = queries.get_request(cursor, request_id)
                if request:
                    self._notify_participants(cursor, request, now=now, exclude=None)
        if added is not None:
            self._changed(request_id)
        return {'request_id': request_id}

    # ─── Уведомления и просрочка (IC-370, п. 6–7) ────────────────────────────

    def watch(self, *, send=None, limit=50):
        """Раз в минуту (планировщик бота): отметить просроченные запросы и разослать копии
        уведомлений в Telegram тем, кто их включил.

        Просрочка (п. 7: «ответственному сотруднику и руководителю поступает уведомление»):
        ответственному и руководителям отдела-получателя; у отдела без руководителей и у
        непринятого запроса без ответственного — людям отдела, иначе не узнает никто.
        Каждый срок отмечается один раз: повторно о той же просрочке не пишем.

        send(chat_id, text) — отправка в Telegram (по умолчанию transport.send_message).
        Сеть — без открытого курсора: строки сначала забираются (sending), потом отправляются.
        Возвращает {'overdue': n, 'sent': n, 'failed': n}.
        """
        now = self._now()
        stats = {'overdue': 0, 'sent': 0, 'failed': 0}
        with self._cursor() as cursor:
            for item in queries.due_requests(cursor, now):
                queries.mark_overdue(cursor, item['id'], accept=item['accept'], resolve=item['resolve'], now=now)
                targets = []
                if item['assignee_id']:
                    targets.append(item['assignee_id'])
                leads = queries.queue_people(cursor, item['destination_id'], (rules.MEMBER_LEAD,))
                targets.extend(leads)
                if not leads and not item['assignee_id']:
                    targets.extend(queries.queue_people(cursor, item['destination_id']))
                queries.add_notices(cursor, item['id'], targets, rules.NOTICE_OVERDUE, now=now)
                stats['overdue'] += 1
            pending = queries.pending_telegram_notices(cursor, limit)
            queries.mark_telegram_notices(cursor, [item['id'] for item in pending], 'sending')
            labels = queries.department_settings_labels(cursor, {item['department_id'] for item in pending})
        send = send or (lambda chat_id, text: transport.send_message(chat_id, text))
        sent, failed = [], []
        for item in pending:
            text = telegram.build_notice_message(item, labels=labels.get(item['department_id']))
            result, error = send(item['telegram_id'], text)
            if result is None:
                log.warning('client_cards: уведомление %s не ушло в Telegram: %s', item['id'], error)
                failed.append(item['id'])
            else:
                sent.append(item['id'])
        if sent or failed:
            with self._cursor() as cursor:
                queries.mark_telegram_notices(cursor, sent, 'sent')
                queries.mark_telegram_notices(cursor, failed, 'failed')
        stats.update(sent=len(sent), failed=len(failed))
        return stats

    def notify_settings(self, ctx):
        """Что человек получает в Telegram и что ему вообще можно включить: тем, кто разбирает
        запросы, — о запросах их отделов, автору (оператору с карточкой) — ответы по своим
        запросам, любому в разделе — новое в запросах, к которым он присоединился. Копия в
        Telegram — только после тумблера (владелец, 17.12.2026: «они переключают тумблер, только
        после этого они отправляются в тг»). Звук и мелодия — там же (sound)."""
        with self._cursor() as cursor:
            kinds, has_telegram = queries.notify_prefs(cursor, ctx['user_id'])
            sound_enabled, sound_name = queries.sound_prefs(cursor, ctx['user_id'])
        available = []
        if access.queue_ids(ctx) or access.board_department_ids(ctx) or access.managed_department_ids(ctx):
            available.extend(rules.HANDLER_NOTICE_KINDS)
        if access.phone_card_enabled(ctx) or access.managed_department_ids(ctx):
            available.append(rules.TG_ANSWER)
        if access.can_open_section(ctx):
            available.append(rules.NOTICE_UPDATE)
        return {'kinds': [kind for kind in kinds if kind in available], 'has_telegram': has_telegram,
                'available': [{'value': kind, 'label': rules.TELEGRAM_KIND_LABELS[kind]} for kind in available],
                'sound': {'enabled': sound_enabled, 'name': sound_name,
                          'options': [{'value': name, 'label': rules.SOUND_LABELS[name]} for name in rules.SOUND_NAMES]}}

    def save_notify_settings(self, ctx, kinds=None, sound=None):
        """kinds — что слать в Telegram (None — не менять); sound — {enabled, name} (None — не менять)."""
        now = self._now()
        if sound is not None:
            current = self.notify_settings(ctx)['sound']
            enabled = bool(sound.get('enabled', current['enabled'])) if isinstance(sound, dict) else current['enabled']
            raw_name = sound.get('name', current['name']) if isinstance(sound, dict) else current['name']
            try:
                name = rules.normalize_sound_name(raw_name)
            except ValueError as error:
                raise CardError(str(error), 'NOTIFY_BAD_SOUND')
            with self._cursor() as cursor:
                queries.save_sound_prefs(cursor, ctx['user_id'], enabled=enabled, name=name, now=now)
        if kinds is not None:
            allowed = {item['value'] for item in self.notify_settings(ctx)['available']}
            picked = [kind for kind in rules.normalize_telegram_kinds(kinds) if kind in allowed]
            with self._cursor() as cursor:
                queries.save_notify_prefs(cursor, ctx['user_id'], picked, now=now)
        return self.notify_settings(ctx)

    # ─── Аналитика (IC-370, п. 9) ────────────────────────────────────────────

    def analytics(self, ctx, department_id, *, date_from, date_to, direction=None):
        """Аналитика запросов отдела за период: тем, кто ведёт все его запросы, — по всему
        отделу; руководителю отдела-получателя — по его отделам-получателям. direction — только
        входящие или только исходящие (18.12.2026)."""
        if access.works_board(ctx, department_id):
            scope = {'department_ids': [int(department_id)], 'queue_ids': None}
        else:
            leads = [queue_id for queue_id in access.lead_queue_ids(ctx)
                     if int(ctx['queues'][queue_id]['department_id']) == int(department_id)]
            if not leads:
                raise CardError('Аналитика по запросам вам не открыта', 'REQUEST_ANALYTICS_FORBIDDEN', 403)
            scope = {'department_ids': [], 'queue_ids': leads}
        with self._cursor() as cursor:
            return queries.requests_analytics(cursor, scope['department_ids'], queue_ids=scope['queue_ids'],
                                              date_from=date_from, date_to=date_to, now=self._now(),
                                              direction=direction)

    # ─── Отчёты (17.12.2026) ─────────────────────────────────────────────────

    def topics_by_city(self, ctx, department_id, *, date_from, date_to, direction=None, channel=None):
        """«Тематика по городам» — обращения и запросы (для главы Тез КЦ): руководителю отдела."""
        if not access.can_manage(ctx, department_id):
            raise CardError('Отчёт отдела вам не открыт', 'CLIENT_CARDS_FORBIDDEN', 403)
        with self._cursor() as cursor:
            return queries.topics_by_city(cursor, department_id, date_from=date_from, date_to=date_to,
                                          direction=direction, channel=channel)

    def corrections(self, ctx, department_id, *, date_from, date_to, direction=None, channel=None):
        """«Ошибки в категориях» — что ООЗ исправила за операторами (тренинг): руководителю отдела."""
        if not access.can_manage(ctx, department_id):
            raise CardError('Отчёт отдела вам не открыт', 'CLIENT_CARDS_FORBIDDEN', 403)
        with self._cursor() as cursor:
            return queries.corrections_report(cursor, department_id, date_from=date_from, date_to=date_to,
                                              direction=direction, channel=channel)

    def requests_registry(self, ctx, department_id, *, search=None, stage=None, status=None, filters=None,
                          sort=None, limit=rules.REGISTRY_LIMIT):
        """«Реестр запросов» (владелец, 18.12.2026, отчёт для главы ООЗ: «айди вод/пасс, категория,
        тематика; от опера — описание, статус сделки и номер, город; дата и время обращения
        отдельно»): строка на запрос, rules.registry_row. Отчёт за период и выгрузка списка
        «Запросы» с его фильтрами — одни и те же строки. (строки, обрезан ли список пределом)."""
        rows, names, labels, more = self.export_requests(ctx, department_id, search=search, stage=stage, status=status,
                                                         filters=filters, sort=sort, limit=limit)
        admin_url = self.admin_url()
        return [rules.registry_row(row, names.get(row.get('account_id')), labels.get(row.get('department_id')),
                                   admin_url) for row in rows], more

    def export_requests(self, ctx, department_id, *, search=None, stage=None, status=None, filters=None,
                        sort=None, limit=rules.REGISTRY_LIMIT):
        """Запросы для реестра (requests_registry) — с теми же фильтрами, что на экране. Тем, кто
        ведёт все запросы отдела или руководит отделом-получателем (ему — его отделы): операторам
        линии реестр не нужен. (строки, аккаунты, подписи статусов, есть ли ещё)."""
        if department_id is None or not (access.works_board(ctx, department_id) or access.lead_queue_ids(ctx)):
            raise CardError('Реестр запросов вам не открыт', 'REQUEST_EXPORT_FORBIDDEN', 403)
        scope = self._request_scope(ctx, department_id)
        if not access.works_board(ctx, department_id):
            scope = dict(scope, queue_ids=[queue_id for queue_id in access.lead_queue_ids(ctx)
                                           if int(ctx['queues'][queue_id]['department_id']) == int(department_id)])
        filters = dict(filters or {})
        if filters.get('assignee') == 'me':
            filters['assignee'] = ctx['user_id']
        category_id = filters.pop('category_id', None)
        now = self._now()
        with self._cursor() as cursor:
            if category_id:
                filters['category_nodes'] = queries.category_subtree_ids(cursor, category_id)
            rows, more = queries.list_requests(
                cursor, scope['department_ids'], status=status, stage=stage, search=search, limit=limit,
                filters=filters, sort=sort or rules.REQUEST_SORT_CREATED, queue_ids=scope['queue_ids'],
                viewer_id=None, now=now)
            names = queries.account_names(cursor, [row['account_id'] for row in rows])
            labels = queries.department_settings_labels(cursor, {row['department_id'] for row in rows})
            # Источник в реестре: запрос из карточки переписки «Чатов Тез» — «WhatsApp», не «Звонок».
            directions = queries.card_directions(cursor, [row.get('card_id') for row in rows])
        for row in rows:
            row['card_direction'] = directions.get(row.get('card_id'))
        return rows, names, labels, more

    # ─── Алерты о росте обращений ────────────────────────────────────────────

    def check_alerts(self, department_id):
        """Проверить, не выросли ли обращения по какой-то причине, и написать руководителю.

        Зовётся после каждой заполненной карточки. Решение и запись в журнал — одной
        транзакцией под замком отдела: вторая проверка в ту же секунду увидит уже
        записанный алерт и промолчит. Telegram — после фиксации.
        """
        try:
            now = self._now()
            with self._cursor() as cursor:
                settings = queries.get_settings(cursor, department_id)
                if not settings or not settings['alerts']['enabled']:
                    return []
                queries.lock_alerts(cursor, department_id)
                picked = self._pick_alerts(cursor, department_id, settings['alerts'], now)
                if not picked:
                    return []
                window = settings['alerts']['window_min']
                since = now - timedelta(minutes=window)
                index = queries.category_index(cursor, department_id)
                for node in picked:
                    details = queries.alert_breakdown(cursor, department_id, node['id'], index,
                                                      since=since, until=now)
                    node.update(details)
                    node['alert_id'] = queries.insert_alert(cursor, department_id, node, window_min=window,
                                                            details=details, now=now)
                recipients = queries.alert_recipients(cursor, department_id)
                names = queries.departments(cursor, [department_id])
            text = telegram.build_alert_message(
                department_name=names[0]['name'] if names else None, items=picked, window_min=window)
            delivered = False
            for recipient in recipients:
                result, error, _chat = self._send_following(
                    recipient['chat_id'], lambda dest: transport.send_message(dest, text))
                if result is None:
                    log.warning('client_cards: алерт не дошёл (%s): %s', recipient['label'], error)
                else:
                    delivered = True
            if not recipients:
                log.warning('client_cards: алерту отдела %s некуда уйти — у главы нет Telegram и '
                            'группа не выбрана', department_id)
            if delivered:
                with self._cursor() as cursor:
                    queries.mark_alerts_delivered(cursor, [node['alert_id'] for node in picked])
            return picked
        except Exception:  # noqa: BLE001 — фоновая проверка: сбой не должен ничего ронять
            log.exception('client_cards: проверка алертов отдела %s упала', department_id)
            return []

    def _pick_alerts(self, cursor, department_id, alerts, now):
        window = alerts['window_min']
        since = now - timedelta(minutes=window)
        index = queries.category_index(cursor, department_id)
        counts = queries.alert_counts(cursor, department_id, index, since=since, until=now)
        if not counts:
            return []
        baseline = queries.alert_baseline(
            cursor, department_id, index, until=now, window_min=window, days=rules.ALERT_BASELINE_DAYS)
        last = queries.last_alerts(cursor, department_id,
                                   day_start=now.replace(hour=0, minute=0, second=0, microsecond=0))
        nodes = []
        # Узлы — причины всех уровней: подтема, причина над ней и так до основной. Внутри
        # уровня — от большей волны к меньшей: так они и встанут в сообщении.
        for node_id, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
            path = rules.category_path(index, node_id)
            if not path:
                continue
            titles = rules.category_titles(index, node_id)
            previous = last.get(node_id) or {}
            nodes.append({
                'id': node_id, 'parent_id': index[node_id]['parent_id'], 'ancestors': path[-2::-1],
                'count': count, 'baseline': baseline.get(node_id, 0.0),
                'title': titles[-1], 'parent_title': rules.PATH_SEPARATOR.join(titles[:-1]) or None,
                'audience': index[node_id].get('audience'),
                'last': {'at': previous.get('at'), 'count': previous.get('count')} if previous else None,
                'sent_today': previous.get('sent_today') or 0})
        return rules.pick_alerts(nodes, now=now, settings=alerts)

    def send_test_alert(self, ctx, department_id):
        """Проверочное сообщение по адресам алертов: дошло ли оно — руководитель видит сам."""
        if not access.can_edit_settings(ctx, department_id):
            raise CardError('Настройки раздела вам не открыты', 'CARD_FORBIDDEN', 403)
        with self._cursor() as cursor:
            recipients = queries.alert_recipients(cursor, department_id)
        if not recipients:
            raise CardError('Алерту некуда уйти: у главы отдела не подключён Telegram и группа не выбрана',
                            'ALERT_NO_RECIPIENTS', 409)
        text = ('✅ <b>Проверка алертов «Карточки клиента»</b>\n'
                'Сюда придёт сообщение, когда обращений по какой-то причине станет заметно больше обычного.')
        sent, errors = [], []
        for recipient in recipients:
            result, error, _chat = self._send_following(
                recipient['chat_id'], lambda dest: transport.send_message(dest, text))
            (sent if result is not None else errors).append(
                recipient['label'] if result is not None else '%s: %s' % (recipient['label'], error))
        return {'sent': sent, 'errors': errors}
