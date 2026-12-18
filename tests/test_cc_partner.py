# -*- coding: utf-8 -*-
"""«Запросы КЦ» для чата Тез без базы: правила (client_cards/rules.py), разбор тела партнёра
(client_cards/partner.py) и отправка писем (common/mailer.py). Сценарии на настоящем Postgres —
tests/test_cc_partner_postgres.py."""

import base64
import smtplib
from datetime import datetime, timedelta

import pytest

from client_cards import partner, rules
from client_cards.partner import PartnerError
from client_cards.service import CardError
from common import mailer
from partner_keys import scopes as partner_scopes


# ─── Почта и идентификаторы ──────────────────────────────────────────────────

def test_email_is_compared_without_case_and_spaces():
    assert rules.normalize_email('  Anna.Op@Example.COM ') == 'anna.op@example.com'
    for bad in ('', 'anna', 'anna@', '@example.com', 'a b@example.com', 'anna@example', 'x' * 250 + '@ex.com'):
        with pytest.raises(ValueError):
            rules.normalize_email(bad)


def test_masked_email_shows_where_the_code_went_but_not_the_address():
    assert rules.mask_email('anna.op@example.com') == 'an***@example.com'
    assert rules.mask_email('ab@x.kz') == 'a***@x.kz'
    assert rules.mask_email('broken') == ''


def test_external_ids_are_ascii_without_spaces():
    assert rules.clean_external_id(' tez-u-1 ') == 'tez-u-1'
    assert rules.clean_external_id(12345) == '12345'
    assert rules.clean_external_id(None) is None and rules.clean_external_id('') is None
    assert rules.clean_external_id('chat:991/msg#7') == 'chat:991/msg#7'
    for bad in ('с пробелом', 'кириллица', 'x' * 129, True):
        if bad is True:
            assert rules.clean_external_id(bad) is None
            continue
        with pytest.raises(ValueError):
            rules.clean_external_id(bad)


# ─── Чат Тез и аккаунт ───────────────────────────────────────────────────────

def test_chat_link_only_to_tez_hosts():
    ref = rules.normalize_chat_ref({'id': 'chat-1', 'title': '  Чат с водителем ', 'channel': 'Поддержка',
                                    'url': 'https://tez-admin.tezapp.org/#/chats/1', 'extra': 'игнор'})
    assert ref == {'id': 'chat-1', 'title': 'Чат с водителем', 'channel': 'Поддержка',
                   'url': 'https://tez-admin.tezapp.org/#/chats/1'}
    assert rules.normalize_chat_ref(None) is None and rules.normalize_chat_ref({}) is None
    for url in ('http://tez-admin.tezapp.org/x', 'https://evil.example/x', 'https://tezapp.org.evil.example/x',
                'https://user:pass@tez-admin.tezapp.org/x', 'javascript:alert(1)'):
        with pytest.raises(ValueError):
            rules.normalize_chat_ref({'url': url})
    # Свой список доменов — из настройки.
    hosts = rules.chat_host_suffixes(' chat.tez.kz , tezapp.org ')
    assert hosts == ('chat.tez.kz', 'tezapp.org')
    assert rules.normalize_chat_ref({'url': 'https://chat.tez.kz/1'}, host_suffixes=hosts)['url']
    assert rules.chat_host_suffixes('') == rules.CHAT_HOST_SUFFIXES
    # Экран показывает ссылку, только если она и сейчас на домене Тез.
    assert rules.chat_link({'url': 'https://tez-admin.tezapp.org/#/chats/1'}) == 'https://tez-admin.tezapp.org/#/chats/1'
    assert rules.chat_link({'url': 'https://evil.example/x'}) is None


def test_partner_account_understands_passenger():
    assert rules.partner_account({'kind': 'passenger', 'id': '300001', 'name': ' Иван ', 'phone': '8 701 555 12 34'}) == {
        'kind': rules.KIND_CLIENT, 'tez_id': 300001, 'full_name': 'Иван', 'phone': '77015551234', 'city': None}
    assert rules.partner_account({'kind': 'none'}) is None and rules.partner_account(None) is None
    for bad in ({'kind': 'courier', 'id': 1}, {'kind': 'driver', 'id': 'x'}, {'kind': 'driver', 'id': 0}, 'driver'):
        with pytest.raises(ValueError):
            rules.partner_account(bad)


# ─── Маршрут по причине ──────────────────────────────────────────────────────

def test_request_route_walks_up_and_prefers_type():
    index = {1: {'parent_id': None}, 2: {'parent_id': 1}, 3: {'parent_id': 2}, 4: {'parent_id': 2}}
    destinations = [{'id': 10, 'category_ids': [2]}, {'id': 11, 'category_ids': [4]}]
    types = [{'id': 20, 'destination_id': 10, 'category_ids': [3]}]
    destination, request_type = rules.request_route(index, destinations, types, 3)
    assert (destination['id'], request_type['id']) == (10, 20)
    destination, request_type = rules.request_route(index, destinations, types, 4)
    assert (destination['id'], request_type) == (11, None)
    assert rules.request_route(index, destinations, types, 1) == (None, None)
    # Петля в дереве не вешает обход.
    assert rules.request_route({5: {'parent_id': 6}, 6: {'parent_id': 5}}, destinations, types, 5) == (None, None)


# ─── Код связи ───────────────────────────────────────────────────────────────

def test_link_code_is_six_digits_and_hashed_with_link_id():
    codes = {rules.generate_link_code() for _ in range(50)}
    assert all(len(code) == 6 and code.isdigit() for code in codes) and len(codes) > 40
    assert rules.link_code_hash(1, '123456') == rules.link_code_hash(1, '123 456')
    assert rules.link_code_hash(1, '123456') != rules.link_code_hash(2, '123456')
    assert rules.format_link_code('123456') == '123 456'


def test_link_state_expires_by_time_and_attempts():
    now = datetime(2026, 12, 18, 10, 0)
    link = {'status': rules.LINK_PENDING, 'code_expires_at': now + timedelta(minutes=1), 'attempts': 0}
    assert rules.link_state(link, now) == rules.LINK_PENDING
    assert rules.link_state(link, now + timedelta(minutes=2)) == rules.LINK_EXPIRED
    assert rules.link_state(dict(link, attempts=rules.LINK_CODE_ATTEMPTS), now) == rules.LINK_EXPIRED
    assert rules.link_state(dict(link, status=rules.LINK_ACTIVE), now + timedelta(days=9)) == rules.LINK_ACTIVE


# ─── Тело партнёра ───────────────────────────────────────────────────────────

def test_files_from_base64_and_data_url():
    raw = base64.b64encode(b'hello').decode('ascii')
    decoded = partner.decode_files([{'name': '../screen.png', 'content_base64': raw},
                                    {'name': 'b.jpg', 'content_base64': 'data:image/jpeg;base64,' + raw}])
    assert [item['data'] for item in decoded] == [b'hello', b'hello']
    assert decoded[1]['mime'] == 'image/jpeg' and '/' not in decoded[0]['name']
    with pytest.raises(PartnerError) as error:
        partner.decode_files([{'name': 'x', 'content_base64': 'не base64'}])
    assert error.value.code == 'CC_INVALID'
    with pytest.raises(PartnerError):
        partner.decode_files([{}] * (rules.REQUEST_FILES_LIMIT + 1))
    big = base64.b64encode(b'x' * (partner.FILE_MAX_BYTES + 1)).decode('ascii')
    with pytest.raises(PartnerError) as error:
        partner.decode_files([{'name': 'big.bin', 'content_base64': big}])
    assert error.value.status == 413


def test_card_errors_become_partner_errors_with_api_field_names():
    error = PartnerError.from_card(CardError('Заполните отмеченные поля', 'REQUEST_INVALID', fields={
        'body': 'Напишите', 'field:f1': 'Заполните «Сумма»', 'type': 'Выберите тип', 'order_number': 'Укажите'}))
    assert error.code == 'CC_INVALID' and error.status == 400
    assert error.fields == {'text': 'Напишите', 'fields.f1': 'Заполните «Сумма»', 'type_id': 'Выберите тип',
                            'order_number': 'Укажите'}
    assert PartnerError.from_card(CardError('x', 'REQUEST_CLOSED', 409)).code == 'CC_REQUEST_CLOSED'
    assert PartnerError.from_card(CardError('x', 'SOMETHING', 500)).code == 'CC_FAILED'


def test_partner_statuses_hide_the_bitrix_word():
    assert partner.partner_status(rules.STAGE_FAILED) == 'cancelled'
    assert partner.stage_of('cancelled') == rules.STAGE_FAILED and partner.stage_of('new') == rules.STAGE_NEW
    assert partner.stage_of('failed') == rules.STAGE_FAILED and partner.stage_of('nope') is None
    assert 'failed' not in partner.PARTNER_STATUSES and 'cancelled' in partner.PARTNER_STATUSES


def test_scope_is_registered_and_fits_the_column():
    assert partner.SCOPE in partner_scopes.BY_CODE and len(partner.SCOPE) <= 32
    assert len(set(partner.EVENTS)) == len(partner.EVENTS)
    assert all(len(event) <= 64 for event in partner.EVENTS)


# ─── Письма ──────────────────────────────────────────────────────────────────

class _Smtp:
    def __init__(self, fail=None):
        self.fail, self.logins, self.sent = fail, [], []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def login(self, user, password):
        if self.fail == 'auth':
            raise smtplib.SMTPAuthenticationError(535, b'bad')
        self.logins.append(user)

    def send_message(self, message):
        if self.fail == 'refused':
            raise smtplib.SMTPRecipientsRefused({'x@example.com': (550, b'no')})
        self.sent.append(message)


def test_mailer_reports_not_configured_without_host():
    assert mailer.configured({}) is False
    assert mailer.send('x@example.com', 'Тема', 'Текст', environ={}) == (False, mailer.NOT_CONFIGURED)


def test_mailer_sends_with_login_and_reports_failures_by_word():
    env = {'SMTP_HOST': 'smtp.example.com', 'SMTP_PORT': '587', 'SMTP_USER': 'robot@example.com',
           'SMTP_PASSWORD': 'secret', 'SMTP_FROM_NAME': 'iCORE'}
    assert mailer.configured(env) is True
    smtp = _Smtp()
    assert mailer.send('anna@example.com', 'Код: 123 456', 'Код', '<b>Код</b>', environ=env,
                       smtp_factory=lambda settings: smtp) == (True, None)
    message = smtp.sent[0]
    assert smtp.logins == ['robot@example.com'] and message['To'] == 'anna@example.com'
    assert 'iCORE' in message['From'] and message['Subject'] == 'Код: 123 456'
    assert mailer.send('anna@example.com', 's', 't', environ=env,
                       smtp_factory=lambda settings: _Smtp('auth')) == (False, 'auth_failed')
    assert mailer.send('anna@example.com', 's', 't', environ=env,
                       smtp_factory=lambda settings: _Smtp('refused')) == (False, 'recipient_refused')
    assert mailer.send('not an address', 's', 't', environ=env, smtp_factory=lambda settings: smtp)[0] is False
