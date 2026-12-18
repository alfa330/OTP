# -*- coding: utf-8 -*-
"""Отправка писем по SMTP — для кодов подтверждения и служебных уведомлений.

До 18.12.2026 портал писем не слал вовсе: на домене icorehub.kz почты нет (SPF «-all»), учётки
SMTP в окружении не было. Первое письмо — код связи аккаунта Тез с учёткой iCORE
(client_cards/partner.py). Ящик отправителя задаёт окружение, код от провайдера не зависит:

    SMTP_HOST        сервер (smtp.gmail.com, smtp.yandex.ru, postbox.cloud.yandex.net …)
    SMTP_PORT        465 — сразу TLS; 587 — STARTTLS; по умолчанию 465
    SMTP_USER        логин; пусто — без входа (свой релей)
    SMTP_PASSWORD    пароль приложения или ключ
    SMTP_FROM        адрес отправителя; по умолчанию SMTP_USER
    SMTP_FROM_NAME   имя отправителя; по умолчанию «iCORE»
    SMTP_SECURITY    ssl | starttls — если порт нестандартный
    SMTP_TIMEOUT     секунд на соединение и ответ; по умолчанию 10

Без SMTP_HOST отправка не настроена: send() отвечает (False, 'not_configured'), ничего не
бросая, — вызывающий решает сам, чем заменить письмо. Соединение — на одно письмо: исходящие
соединения прода гаснут в простое, держать их открытыми незачем.
"""

import logging
import os
import smtplib
import ssl
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

log = logging.getLogger(__name__)

NOT_CONFIGURED = 'not_configured'


def _settings(environ=None):
    env = environ if environ is not None else os.environ
    host = str(env.get('SMTP_HOST') or '').strip()
    if not host:
        return None
    try:
        port = int(str(env.get('SMTP_PORT') or '465').strip())
    except ValueError:
        port = 465
    security = str(env.get('SMTP_SECURITY') or '').strip().lower()
    if security not in ('ssl', 'starttls', 'none'):
        security = 'ssl' if port == 465 else 'starttls'
    user = str(env.get('SMTP_USER') or '').strip()
    sender = str(env.get('SMTP_FROM') or user).strip()
    try:
        timeout = max(2.0, min(float(str(env.get('SMTP_TIMEOUT') or '10').strip()), 60.0))
    except ValueError:
        timeout = 10.0
    return {'host': host, 'port': port, 'security': security, 'user': user,
            'password': str(env.get('SMTP_PASSWORD') or ''), 'sender': sender,
            'sender_name': str(env.get('SMTP_FROM_NAME') or 'iCORE').strip() or 'iCORE', 'timeout': timeout}


def configured(environ=None):
    """Настроена ли отправка: есть сервер и адрес отправителя."""
    settings = _settings(environ)
    return bool(settings and settings['sender'])


def build_message(*, sender, sender_name, to, subject, text, html=None):
    message = EmailMessage()
    message['From'] = formataddr((sender_name, sender))
    message['To'] = str(Address(addr_spec=to))
    message['Subject'] = subject
    message['Message-ID'] = make_msgid(domain=sender.partition('@')[2] or None)
    message.set_content(text)
    if html:
        message.add_alternative(html, subtype='html')
    return message


def send(to, subject, text, html=None, *, environ=None, smtp_factory=None):
    """(отправлено?, ошибка). Исключений не выпускает. Ошибка — короткое слово без адресов и
    паролей: она уходит в базу и в журнал партнёра."""
    settings = _settings(environ)
    if not settings or not settings['sender']:
        return False, NOT_CONFIGURED
    try:
        message = build_message(sender=settings['sender'], sender_name=settings['sender_name'], to=to,
                                subject=subject, text=text, html=html)
    except (ValueError, TypeError, IndexError):
        return False, 'bad_address'
    context = ssl.create_default_context()
    try:
        if smtp_factory is not None:
            client = smtp_factory(settings)
        elif settings['security'] == 'ssl':
            client = smtplib.SMTP_SSL(settings['host'], settings['port'], timeout=settings['timeout'],
                                      context=context)
        else:
            client = smtplib.SMTP(settings['host'], settings['port'], timeout=settings['timeout'])
        with client:
            if smtp_factory is None and settings['security'] == 'starttls':
                client.starttls(context=context)
            if settings['user']:
                client.login(settings['user'], settings['password'])
            client.send_message(message)
        return True, None
    except smtplib.SMTPAuthenticationError:
        log.warning('mailer: SMTP отказал во входе (%s)', settings['host'])
        return False, 'auth_failed'
    except smtplib.SMTPRecipientsRefused:
        return False, 'recipient_refused'
    except smtplib.SMTPException as error:
        log.warning('mailer: письмо не ушло: %s', type(error).__name__)
        return False, 'smtp_%s' % type(error).__name__
    except (OSError, ValueError) as error:
        log.warning('mailer: SMTP недоступен: %s', type(error).__name__)
        return False, 'connection_%s' % type(error).__name__
