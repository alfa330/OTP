"""Ручки справочников раздела: /api/payments/dictionaries, /roles, /settings, /templates.

ТЗ «Закуп и оплата», п. 13. Справочники ведёт администратор раздела; карты —
финансовый отдел (в них полные номера), категории имущества — ответственный за
учёт (payments/access.can_save_dictionary). Читает справочники любой участник
раздела, кроме карт: их список с номерами открывается только ведущим.

Подключается из routes.build_payments_blueprint через `register(api)`.
"""

from io import BytesIO

from flask import request, send_file

from . import access, audit, cards, directory, files, fixed, mail, queries, requisites_mail, schema, workflow
from .web import (ApiError, XLSX_MIME, actor as _actor, as_bool, as_choice, as_date, as_doc_number, as_int,
                  as_money, as_text, digits, jsonify, party_kind, payload as _payload)

# Справочник → как его читать списком.
_READERS = {
    # «Проекты и отделы» (16.11.2026): у проекта — его отделы, экран рисует их деревом.
    'projects': lambda cursor, args: directory.list_projects(cursor, include_inactive=True, with_departments=True),
    'project_departments': lambda cursor, args: directory.list_project_departments(
        cursor, include_inactive=True, project_id=as_int(args.get('project_id'))),
    'categories': lambda cursor, args: directory.list_categories(cursor, include_inactive=True),
    'asset_categories': lambda cursor, args: directory.list_asset_categories(cursor, include_inactive=True),
    'legal_entities': lambda cursor, args: directory.list_legal_entities(cursor, include_inactive=True),
    'counterparties': lambda cursor, args: directory.list_counterparties(
        cursor, include_inactive=True, query=args.get('q')),
    'counterparty_accounts': lambda cursor, args: directory.list_accounts(
        cursor, counterparty_id=as_int(args.get('counterparty_id')), include_inactive=True),
    'contracts': lambda cursor, args: directory.list_contracts(
        cursor, counterparty_id=as_int(args.get('counterparty_id'))),
    'cards': lambda cursor, args: directory.list_cards(cursor, include_inactive=True),
    'limits': lambda cursor, args: directory.list_limits(cursor),
    'routes': lambda cursor, args: directory.list_routes(cursor),
    'counterparty_emails': lambda cursor, args: directory.list_counterparty_emails(
        cursor, counterparty_id=as_int(args.get('counterparty_id')), query=args.get('q')),
}


def _iban(value, *, required=False):
    """ИИК (IBAN): латиница и цифры без пробелов. Длину не проверяем — счёт
    может быть и зарубежным."""
    text = ''.join(str(value or '').upper().split())
    if not text:
        if required:
            raise ApiError('Укажите ИИК (номер счёта)')
        return None
    if not text.isalnum() or len(text) > 34:
        raise ApiError('ИИК: только латинские буквы и цифры, до 34 знаков')
    return text


def _emails(value):
    """Почта поставщика: адреса через запятую. Не похожее на адрес — отказ с
    названием адреса: письмо о реквизитах не должно уходить на опечатку."""
    try:
        return mail.parse_emails(value)
    except mail.EmailError as exc:
        raise ApiError('Почта: %s' % exc, code='PAYMENTS_EMAIL_INVALID', extra={'field': 'emails'})


def _mail_info(recipients):
    """Письма поставщикам: сколько адресов получат письмо и у кого почты нет."""
    return {'recipients': recipients}


def _letters_email(data, current=None):
    """«Почта для писем» компании из формы: (адрес, какая это почта) или ('', None) —
    поле стёрли; None — окно открыто до появления поля и его не прислало. Какая почта
    у своего домена — по MX (до двух запросов DNS по HTTPS). Адрес прежний и почта уже
    известна (`current` — строка компании) — DNS не спрашиваем: его сбой при правке
    примечания превратил бы Gmail компании в «почтовую программу»."""
    if 'letters_email' not in data:
        return None
    if not str(data.get('letters_email') or '').strip():
        return '', None
    try:
        email = mail.one_email(data.get('letters_email'))
    except mail.EmailError as exc:
        raise ApiError('Почта для писем: %s' % exc, code='PAYMENTS_EMAIL_INVALID', extra={'field': 'letters_email'})
    if current and email == current.get('letters_email') and current.get('letters_provider'):
        return email, current['letters_provider']
    return email, mail.provider_of(email)


def _sender(entity, name=None):
    """От кого письмо поставщикам: название компании, её «Почта для писем» и какая это
    почта — по ней кнопка «Отправить письмо» решает, что открыть."""
    entity = entity or {}
    return {'name': ' '.join(str(name or entity.get('name') or '').split()),
            'address': entity.get('letters_email'), 'provider': entity.get('letters_provider')}


def _user(cursor, value, field):
    """Сотрудник справочника (согласующий, ответственный). Уволенного не выбрать:
    заявка, ушедшая ему, не дошла бы ни до кого."""
    user_id = as_int(value, field)
    if user_id:
        person = queries.user_brief(cursor, user_id)
        if not person or person['fired']:
            raise ApiError('%s: сотрудник не найден или уволен' % field, status=404)
    return user_id


def register(api):
    route, db, gcs = api.route, api.db, api.gcs

    # ═══════════════════════════════════════════════════════════════════════
    # Форма заявки: всё нужное одним запросом
    # ═══════════════════════════════════════════════════════════════════════

    @route('/dictionaries')
    def dictionaries(ctx):
        with db._get_cursor() as cursor:
            bundle = {
                'projects': directory.list_projects(cursor),
                # Отделы проекта для формы заявки и фильтров реестра — действующие (16.11.2026).
                'project_departments': directory.list_project_departments(cursor),
                'categories': directory.list_categories(cursor),
                'asset_categories': directory.list_asset_categories(cursor),
                'legal_entities': directory.list_legal_entities(cursor),
                'counterparties': directory.list_counterparties(cursor),
                'counterparty_accounts': directory.list_accounts(cursor),
                'contracts': directory.list_contracts(cursor),
                'templates': [item for item in directory.list_templates(cursor, include_inactive=False)],
                'departments': directory.list_departments(cursor),
                'manager': queries.resolve_manager(cursor, ctx['user_id']),
                'settings': directory.get_settings(cursor),
            }
        for entity in bundle['legal_entities']:
            entity['requisites_text'] = directory.requisites_text(entity)
        return jsonify(bundle)

    @route('/cards/options')
    def card_options(ctx):
        """Сохранённые карты получателя для формы заявки — только маски.
        Выбрать карту может любой инициатор; увидеть номер — нет."""
        owner_kind = as_choice(request.args.get('owner_kind'), schema.CARD_OWNER_KINDS, 'Получатель не из списка')
        user_id = as_int(request.args.get('user_id'))
        counterparty_id = as_int(request.args.get('counterparty_id'))
        if not owner_kind or not (user_id or counterparty_id):
            return jsonify({'items': []})
        with db._get_cursor() as cursor:
            items = directory.list_cards(cursor, owner_kind=owner_kind, user_id=user_id,
                                         counterparty_id=counterparty_id)
        return jsonify({'items': items})

    # ═══════════════════════════════════════════════════════════════════════
    # Справочники: список, запись, удаление
    # ═══════════════════════════════════════════════════════════════════════

    @route('/dictionaries/<name>')
    def dictionary_full(ctx, name):
        if name not in _READERS:
            raise ApiError('Нет такого справочника', status=404)
        if not access.can_view_dictionary(ctx, name, ctx['roles']):
            raise ApiError('Этот справочник ведёт финансовый отдел', code='PAYMENTS_FORBIDDEN', status=403)
        with db._get_cursor() as cursor:
            rows = _READERS[name](cursor, request.args)
            can_edit = access.can_save_dictionary(ctx, name, row_id=1, roles=ctx['roles'])
            # Письма поставщикам о смене реквизитов видит тот, кто реквизиты правит.
            mailing = (requisites_mail.states(cursor), requisites_mail.recipients_overview(cursor)) \
                if name == 'legal_entities' and can_edit else None
        body = {'items': rows, 'can_edit': can_edit}
        if name == 'legal_entities':
            for entity in rows:
                entity['requisites_text'] = directory.requisites_text(entity)
                if mailing:
                    (latest, counts), _recipients = mailing
                    entity['mailing'] = latest.get(entity['id'])
                    entity['mailings_count'] = counts.get(entity['id'], 0)
            if mailing:
                body['mail'] = _mail_info(mailing[1])
        return jsonify(body)

    def _save_named(cursor, name, data, row_id, ctx):
        title = as_text(data.get('name'), 'Название', required=True, limit=200)
        active = as_bool(data.get('is_active', True))
        if name == 'projects':
            return directory.upsert_project(cursor, project_id=row_id, name=title, is_active=active,
                                            actor_id=ctx['user_id'])
        if name == 'asset_categories':
            return directory.upsert_asset_category(cursor, category_id=row_id, name=title, is_active=active,
                                                   actor_id=ctx['user_id'])
        # «Helpdesk IT» у категории (04.11.2026): прислали — записываем, не прислали — не трогаем.
        return directory.upsert_category(
            cursor, category_id=row_id, parent_id=as_int(data.get('parent_id'), 'parent_id'), name=title,
            position=as_int(data.get('position'), 'position') or 0, is_active=active,
            via_helpdesk=as_bool(data.get('via_helpdesk')) if 'via_helpdesk' in data else None,
            actor_id=ctx['user_id'])

    def _save_legal_entity(cursor, data, row_id, ctx, letters=None, current=None):
        if letters is None:
            # Окно, открытое до появления поля «Почта для писем», его не присылает — и не стирает.
            letters = ((current or {}).get('letters_email'), (current or {}).get('letters_provider'))
        return directory.upsert_legal_entity(cursor, entity_id=row_id, fields={
            'name': as_text(data.get('name'), 'Название', required=True, limit=200),
            'bin': digits(data.get('bin')) or None,
            'kind': party_kind(data.get('kind')),
            'vat_payer': as_bool(data.get('vat_payer')),
            'legal_address': as_text(data.get('legal_address'), 'Юридический адрес', limit=1000),
            'bank_name': as_text(data.get('bank_name'), 'Банк', limit=200),
            'iik': _iban(data.get('iik')),
            'bik': as_text(data.get('bik'), 'БИК', limit=16),
            'kbe': as_text(data.get('kbe'), 'КБЕ', limit=4),
            'requisites': as_text(data.get('requisites'), 'Прочие реквизиты', limit=4000),
            'note': as_text(data.get('note'), 'Примечание', limit=2000),
            'is_active': as_bool(data.get('is_active', True)),
            'letters_email': letters[0] or None,
            'letters_provider': letters[1] if letters[0] else None,
        }, actor_id=ctx['user_id'])

    def _counterparty_vat(cursor, data, row_id):
        """НДС поставщика — три состояния (п. 8, 09.11.2026): с НДС, без НДС и «не указан»
        (пусто) — у поставщика, вписанного в заявку названием, его никто не проверял. Окно,
        открытое до выкладки (без метки `vat_tristate`), «не указан» не знает: у него «без
        НДС» стояло выбранным и тогда, когда никто ничего не выбирал, — такой false не
        затирает «не указан» у уже заведённого поставщика."""
        vat = None if data.get('vat_payer') in (None, '') else as_bool(data.get('vat_payer'))
        if row_id and vat is False and not as_bool(data.get('vat_tristate')):
            current = directory.read_counterparty(cursor, row_id)
            if current and current.get('vat_payer') is None:
                return None
        return vat

    def _save_counterparty(cursor, data, row_id, ctx):
        category_id = as_int(data.get('category_id'), 'category_id')
        # Окно, открытое до появления поля «Почта» (старая вкладка браузера), почту не
        # присылает — и не должно стирать её записью карточки.
        emails = _emails(data.get('emails')) if 'emails' in data or not row_id else None
        saved = directory.upsert_counterparty(cursor, counterparty_id=row_id, fields={
            'name': as_text(data.get('name'), 'Наименование', required=True, limit=200),
            'legal_name': as_text(data.get('legal_name'), 'Юридическое наименование', limit=300),
            'bin': digits(data.get('bin')) or None,
            'kind': party_kind(data.get('kind')),
            'vat_payer': _counterparty_vat(cursor, data, row_id),
            'requisites': as_text(data.get('requisites'), 'Прочие реквизиты', limit=4000),
            'contact': as_text(data.get('contact'), 'Контакт', limit=1000),
            'category_id': category_id,
            'responsible_user_id': _user(cursor, data.get('responsible_user_id'), 'Ответственный'),
            # П. 13.1 и п. 6: согласующий поставщика и лимит, в пределах
            # которого заявка уходит ему сама.
            'approver_user_id': _user(cursor, data.get('approver_user_id'), 'Согласующий'),
            'approval_limit': as_money(data.get('approval_limit'), 'Лимит согласования'),
            'note': as_text(data.get('note'), 'Примечание', limit=2000),
            'is_active': as_bool(data.get('is_active', True)),
        }, actor_id=ctx['user_id'])
        if saved and emails is not None:
            # Поле «Почта» — те же адреса, что в «Почте поставщиков»: список целиком.
            directory.replace_counterparty_emails(cursor, saved, emails, actor_id=ctx['user_id'])
        return saved

    def _save_counterparty_email(cursor, data, row_id, ctx):
        """Строка «Почты поставщиков»: поставщик, адрес, контактное лицо."""
        counterparty_id = as_int(data.get('counterparty_id'), 'counterparty_id')
        if not counterparty_id or not directory.read_counterparty(cursor, counterparty_id):
            raise ApiError('Выберите поставщика, чей это адрес', extra={'field': 'counterparty_id'})
        try:
            email = mail.one_email(data.get('email'))
        except mail.EmailError as exc:
            raise ApiError('Адрес: %s' % exc, code='PAYMENTS_EMAIL_INVALID', extra={'field': 'email'})
        if directory.find_counterparty_email(cursor, counterparty_id, email, exclude_id=row_id):
            raise ApiError('Этот адрес у поставщика уже есть', code='PAYMENTS_DUPLICATE', status=409,
                           extra={'field': 'email'})
        if directory.count_counterparty_emails(cursor, counterparty_id, exclude_id=row_id) >= mail.MAX_EMAILS:
            raise ApiError('У поставщика уже %s адресов — больше не нужно: письмо и так дойдёт' % mail.MAX_EMAILS,
                           code='PAYMENTS_EMAIL_INVALID', extra={'field': 'email'})
        return directory.upsert_counterparty_email(cursor, email_id=row_id, fields={
            'counterparty_id': counterparty_id,
            'email': email,
            'contact_name': as_text(data.get('contact_name'), 'Контактное лицо', limit=200),
            'note': as_text(data.get('note'), 'Примечание', limit=1000),
        }, actor_id=ctx['user_id'])

    def _save_account(cursor, data, row_id, ctx):
        counterparty_id = as_int(data.get('counterparty_id'), 'counterparty_id')
        if not counterparty_id or not directory.read_counterparty(cursor, counterparty_id):
            raise ApiError('Укажите поставщика, чьи это реквизиты')
        return directory.upsert_account(cursor, account_id=row_id, fields={
            'counterparty_id': counterparty_id,
            'bank_name': as_text(data.get('bank_name'), 'Банк', limit=200),
            'iik': _iban(data.get('iik'), required=True),
            'bik': as_text(data.get('bik'), 'БИК', limit=16),
            'kbe': as_text(data.get('kbe'), 'КБЕ', limit=4),
            'note': as_text(data.get('note'), 'Примечание', limit=2000),
            'is_default': as_bool(data.get('is_default')),
            'is_active': as_bool(data.get('is_active', True)),
        }, actor_id=ctx['user_id'])

    def _save_contract(cursor, data, row_id, ctx):
        status = as_choice(data.get('status') or 'active', schema.CONTRACT_STATUSES, 'Статус договора не из списка')
        counterparty_id = as_int(data.get('counterparty_id'), 'counterparty_id')
        if not counterparty_id:
            raise ApiError('Укажите поставщика договора')
        starts_on, ends_on = as_date(data.get('starts_on'), 'starts_on'), as_date(data.get('ends_on'), 'ends_on')
        if starts_on and ends_on and ends_on < starts_on:
            raise ApiError('Дата окончания договора раньше даты начала')
        # Проверка поставщика по БИН (владелец 17.11.2026, п. 8: «при поступлении договора по БИН
        # проверить все нужные данные — с НДС / без НДС, СНР, ОУР»). У нового договора НДС и режим
        # обязательны; у заведённого раньше — правятся, когда их прислали.
        current = directory.read_contract(cursor, row_id) if row_id else None
        if row_id and not current:
            raise ApiError('Договор не найден', status=404)
        tax_sent = 'tax_vat' in data or 'tax_regime' in data
        tax_vat = None if data.get('tax_vat') in (None, '') else as_bool(data.get('tax_vat'))
        tax_regime = as_choice(data.get('tax_regime') or None, tuple(workflow.TAX_REGIME_LABELS),
                               'Режим налогообложения: ОУР или СНР')
        missing = []
        if not row_id or tax_sent:
            if tax_vat is None:
                missing.append(('tax_vat', 'Проверьте поставщика по БИН: с НДС или без НДС'))
            if not tax_regime:
                missing.append(('tax_regime', 'Проверьте поставщика по БИН: ОУР или СНР'))
        if missing:
            raise ApiError('; '.join(text for _field, text in missing), code='PAYMENTS_TAX_CHECK_MISSING',
                           extra={'field': missing[0][0], 'fields': [field for field, _text in missing]})
        saved = directory.upsert_contract(cursor, contract_id=row_id, fields={
            'counterparty_id': counterparty_id,
            'legal_entity_id': as_int(data.get('legal_entity_id'), 'legal_entity_id'),
            'number': as_doc_number(data.get('number'), 'Номер договора', required=True),
            'signed_on': as_date(data.get('signed_on'), 'signed_on'),
            'starts_on': starts_on, 'ends_on': ends_on, 'status': status,
            'subject': as_text(data.get('subject'), 'Предмет', limit=2000),
            'amount': as_money(data.get('amount'), 'Сумма договора'),
            'amount_limit': as_money(data.get('amount_limit'), 'Лимит'),
            'periodicity': as_choice(data.get('periodicity'), schema.PERIODICITIES, 'Периодичность не из списка'),
            'responsible_user_id': _user(cursor, data.get('responsible_user_id'), 'Ответственный'),
            'note': as_text(data.get('note'), 'Примечание', limit=2000),
        }, actor_id=ctx['user_id'])
        if saved and (not row_id or tax_sent):
            note = as_text(data.get('tax_regime_note'), 'Вид СНР', limit=200) if tax_regime == 'snr' else None
            source = 'kgd' if str(data.get('tax_source') or '') == 'kgd' else 'manual'
            changed = (not current or current.get('tax_vat') != tax_vat or current.get('tax_regime') != tax_regime
                       or (current.get('tax_regime_note') or None) != note or current.get('tax_source') != source
                       or not current.get('tax_checked_at'))
            if changed:
                # Кто и когда проверил — только при новой проверке: пересохранение договора с теми же
                # данными её дату не сдвигает.
                directory.set_contract_tax(cursor, saved, vat=tax_vat, regime=tax_regime, note=note,
                                           source=source, actor=_actor(ctx))
        return saved

    def _save_card(cursor, data, row_id, ctx):
        owner_kind = as_choice(data.get('owner_kind'), schema.CARD_OWNER_KINDS,
                               'Чья карта: сотрудника или поставщика')
        if not owner_kind:
            raise ApiError('Выберите, чья карта: сотрудника или поставщика')
        user_id = counterparty_id = None
        holder = as_text(data.get('holder_name'), 'Владелец карты', limit=200)
        if owner_kind == 'employee':
            user_id = as_int(data.get('user_id'), 'user_id')
            owner = queries.user_brief(cursor, user_id) if user_id else None
            if not owner or owner['fired']:
                raise ApiError('Выберите сотрудника — владельца карты')
            holder = holder or owner['name']
        else:
            counterparty_id = as_int(data.get('counterparty_id'), 'counterparty_id')
            if not counterparty_id or not directory.read_counterparty(cursor, counterparty_id):
                raise ApiError('Выберите поставщика — владельца карты')
            if not holder:
                raise ApiError('Укажите ФИО владельца карты')
        number = cards.digits(data.get('card_number'))
        if number or not row_id:
            problem = cards.problem(number)
            if problem:
                raise ApiError(problem)
            # Та же карта того же владельца второй строкой — дубль: в форме заявки
            # появились бы два неразличимых варианта «•••• 1234».
            for other in directory.list_cards(cursor, owner_kind=owner_kind, user_id=user_id,
                                              counterparty_id=counterparty_id, include_inactive=True):
                if other['id'] == row_id or other.get('card_last4') != cards.last4(number):
                    continue
                saved = directory.read_card(cursor, other['id']) or {}
                if cards.decrypt(saved.get('card_number_enc')) == number:
                    raise ApiError('Эта карта уже есть в справочнике', code='PAYMENTS_DUPLICATE', status=409,
                                   extra={'id': other['id']})
        return directory.upsert_card(cursor, card_id=row_id, number=number or None, fields={
            'owner_kind': owner_kind, 'user_id': user_id, 'counterparty_id': counterparty_id,
            'holder_name': holder, 'note': as_text(data.get('note'), 'Примечание', limit=2000),
            'is_active': as_bool(data.get('is_active', True)),
        }, actor_id=ctx['user_id'])

    def _save_limit(cursor, data, row_id, ctx):
        """Лимит согласования (п. 6): кто, до какой суммы и по каким поставщикам
        согласует. Номер и дата Приказа — необязательное основание."""
        status = as_choice(data.get('status') or 'active', schema.ORDER_STATUSES,
                           'Статус лимита: действующий или отменён')
        delegate_id = as_int(data.get('delegate_user_id'), 'delegate_user_id')
        delegate = queries.user_brief(cursor, delegate_id) if delegate_id else None
        if not delegate:
            raise ApiError('Укажите согласующего')
        if delegate['fired'] and status == 'active':
            # Отменить лимит уволенного можно, оставить действующим — нет: заявка ушла бы ему.
            raise ApiError('Согласующий уволен — выберите другого или отмените лимит')
        issued_on = as_date(data.get('issued_on'), 'issued_on')
        starts_on = as_date(data.get('starts_on'), 'starts_on') or issued_on
        ends_on = as_date(data.get('ends_on'), 'ends_on')
        if starts_on and ends_on and ends_on < starts_on:
            raise ApiError('Дата окончания раньше даты начала')
        project_ids = [as_int(x) for x in (data.get('project_ids') or []) if as_int(x)]
        counterparty_ids = [as_int(x) for x in (data.get('counterparty_ids') or []) if as_int(x)]
        # Пустой перечень означает «все»: лимит без названных поставщиков
        # действует на любого, а не ни на кого.
        all_projects = as_bool(data.get('all_projects')) or not project_ids
        all_counterparties = as_bool(data.get('all_counterparties')) or not counterparty_ids
        return directory.upsert_limit(cursor, limit_id=row_id, fields={
            'number': as_doc_number(data.get('number'), 'Номер Приказа'),
            'issued_on': issued_on, 'starts_on': starts_on, 'ends_on': ends_on, 'status': status,
            'replaces_role': workflow.ROLE_APPROVER, 'delegate_user_id': delegate_id,
            'amount_limit': as_money(data.get('amount_limit'), 'Лимит суммы'),
            'all_projects': all_projects, 'all_counterparties': all_counterparties,
            'legal_entity_id': as_int(data.get('legal_entity_id'), 'legal_entity_id'),
            'department_id': as_int(data.get('department_id'), 'department_id'),
            'category_id': as_int(data.get('category_id'), 'category_id'),
            'payment_method': as_choice(data.get('payment_method'), schema.PAYMENT_METHODS,
                                        'Тип платежа не из списка'),
            'request_kind': as_choice(data.get('request_kind'), schema.REQUEST_KINDS,
                                      'Регулярность не из списка'),
            'note': as_text(data.get('note'), 'Примечание', limit=2000),
        }, project_ids=[] if all_projects else project_ids,
            counterparty_ids=[] if all_counterparties else counterparty_ids, actor_id=ctx['user_id'])

    def _save_route(cursor, data, row_id, ctx):
        amount_from = as_money(data.get('amount_from'), 'Сумма от')
        amount_to = as_money(data.get('amount_to'), 'Сумма до')
        if amount_from is not None and amount_to is not None and amount_to < amount_from:
            raise ApiError('«Сумма до» меньше «Суммы от»')
        mode = as_choice(data.get('manager_step') or 'auto', schema.MANAGER_STEP_MODES,
                         'Этап руководителя: по умолчанию, обязателен или не нужен')
        return directory.upsert_route(cursor, route_id=row_id, fields={
            'name': as_text(data.get('name'), 'Название', required=True, limit=200),
            'position': as_int(data.get('position'), 'position') or 0,
            'legal_entity_id': as_int(data.get('legal_entity_id'), 'legal_entity_id'),
            'department_id': as_int(data.get('department_id'), 'department_id'),
            'category_id': as_int(data.get('category_id'), 'category_id'),
            'payment_method': as_choice(data.get('payment_method'), schema.PAYMENT_METHODS,
                                        'Тип платежа не из списка'),
            'request_kind': as_choice(data.get('request_kind'), schema.REQUEST_KINDS, 'Регулярность не из списка'),
            'amount_from': amount_from, 'amount_to': amount_to, 'manager_step': mode,
            'approver_user_id': _user(cursor, data.get('approver_user_id'), 'Утверждающий'),
            'is_active': as_bool(data.get('is_active', True)),
            'note': as_text(data.get('note'), 'Примечание', limit=2000),
        }, actor_id=ctx['user_id'])

    def _save_project_department(cursor, data, row_id, ctx):
        """Отдел внутри проекта (владелец 16.11.2026): проект и название."""
        project_id = as_int(data.get('project_id'), 'project_id')
        if not project_id or not any(item['id'] == project_id
                                     for item in directory.list_projects(cursor, include_inactive=True)):
            raise ApiError('Выберите проект, в котором этот отдел', extra={'field': 'project_id'})
        if row_id:
            current = directory.read_project_department(cursor, row_id)
            if not current:
                raise ApiError('Отдел не найден', status=404)
            # Проект у отдела не меняется: отдел уже бывает в заявках своего проекта, и перенос дал бы
            # им пару «проект А → отдел проекта Б» — в карточке, реестре, отборе и Excel (разбор 16.11.2026).
            if int(current['project_id']) != project_id:
                raise ApiError('Проект у отдела не меняется — заведите отдел в нужном проекте, а этот скройте',
                               code='PAYMENTS_DEPARTMENT_PROJECT_FIXED', status=409, extra={'field': 'project_id'})
        return directory.upsert_project_department(
            cursor, department_id=row_id, project_id=project_id,
            name=as_text(data.get('name'), 'Название', required=True, limit=200),
            is_active=as_bool(data.get('is_active', True)), actor_id=ctx['user_id'])

    _SAVERS = {
        'project_departments': _save_project_department,
        'counterparties': _save_counterparty,
        'counterparty_accounts': _save_account, 'contracts': _save_contract, 'cards': _save_card,
        'limits': _save_limit, 'routes': _save_route, 'counterparty_emails': _save_counterparty_email,
    }

    @route('/dictionaries/<name>', methods=('POST',))
    def dictionary_save(ctx, name):
        if name not in _READERS:
            raise ApiError('Нет такого справочника', status=404)
        data = _payload()
        row_id = as_int(data.get('id'), 'id')
        if not access.can_save_dictionary(ctx, name, row_id, ctx['roles']):
            raise ApiError('Это действие доступно администратору раздела', code='PAYMENTS_ADMIN_ONLY', status=403)
        letters = None
        if name == 'legal_entities':
            # Какая почта у компании — по сети: до транзакции, строку компании сеть не держит.
            current = None
            if row_id and str(data.get('letters_email') or '').strip():
                with db._get_cursor() as cursor:
                    current = directory.read_legal_entity(cursor, row_id)
            letters = _letters_email(data, current)
        with db._get_cursor() as cursor:
            duplicate = directory.find_duplicate_name(
                cursor, str(data.get('name') or '').strip(), dictionary=name, row_id=row_id,
                parent_id=as_int(data.get('project_id' if name == 'project_departments' else 'parent_id'),
                                 'parent_id'))
            if duplicate:
                raise ApiError('«%s» уже есть в справочнике' % duplicate[1],
                               code='PAYMENTS_DUPLICATE', status=409, extra={'id': duplicate[0]})
            # Реквизиты нашей компании «как было» — до записи и под блокировкой
            # строки: изменились — поставщикам уйдёт письмо (requisites_mail).
            before = directory.read_legal_entity(cursor, row_id, lock=True) \
                if name == 'legal_entities' and row_id else None
            # Журнал раздела (17.11.2026, п. 10): строка справочника целиком до и после записи.
            entity = audit.DICTIONARY_ENTITY.get(name)
            was = audit.snapshot(cursor, entity, row_id) if row_id else None
            if name == 'legal_entities':
                saved = _save_legal_entity(cursor, data, row_id, ctx, letters=letters, current=before)
            elif name in _SAVERS:
                saved = _SAVERS[name](cursor, data, row_id, ctx)
            else:
                saved = _save_named(cursor, name, data, row_id, ctx)
            mailing = requisites_mail.after_entity_saved(
                cursor, saved, before, directory.read_legal_entity(cursor, saved), _actor(ctx)) \
                if before and saved else None
            if saved and entity:
                audit.record_change(cursor, _actor(ctx), entity, saved, was, audit.snapshot(cursor, entity, saved))
        if not saved:
            raise ApiError('Запись не найдена', status=404)
        body = {'status': 'success', 'id': saved}
        if mailing:
            body['mailing'] = mailing
        return jsonify(body)

    @route('/dictionaries/<name>/<int:row_id>', methods=('DELETE',))
    def dictionary_delete(ctx, name, row_id):
        if name not in directory.DICTIONARIES:
            raise ApiError('Нет такого справочника', status=404)
        if not access.can_save_dictionary(ctx, name, row_id, ctx['roles']):
            raise ApiError('Это действие доступно администратору раздела', code='PAYMENTS_ADMIN_ONLY', status=403)
        stale_file = None
        with db._get_cursor() as cursor:
            # Удаляется только то, на что ничто не ссылается: используемую запись скрывают.
            used = directory.usage(cursor, name, row_id)
            if used:
                raise ApiError('Удалить нельзя — запись используется: %s. Скройте её вместо удаления'
                               % ', '.join('%s — %s' % item for item in used),
                               code='PAYMENTS_IN_USE', status=409, extra={'usage': dict(used)})
            if name == 'contracts':
                stale_file = directory.contract_file(cursor, row_id)
            entity = audit.DICTIONARY_ENTITY.get(name)
            was = audit.snapshot(cursor, entity, row_id)
            deleted = directory.delete_row(cursor, name, row_id)
            if deleted and entity:
                audit.record_change(cursor, _actor(ctx), entity, row_id, was, None)
        if not deleted:
            raise ApiError('Запись не найдена', status=404)
        if stale_file and gcs.get('client'):
            files.drop(gcs, [(stale_file['bucket'], stale_file['blob_path'])])
        return jsonify({'status': 'success'})

    # ── Файл договора (п. 13.2) ─────────────────────────────────────────────

    @route('/dictionaries/contracts/<int:contract_id>/file', methods=('POST',))
    def contract_file_upload(ctx, contract_id):
        if not access.can_save_dictionary(ctx, 'contracts', contract_id, ctx['roles']):
            raise ApiError('Это действие доступно администратору раздела', code='PAYMENTS_ADMIN_ONLY', status=403)
        storage = request.files.get('file')
        if not storage or not storage.filename:
            raise ApiError('Приложите файл договора', code='PAYMENT_FILES_MISSING')
        data = storage.read() or b''
        files.check_file(filename=storage.filename, content_type=storage.mimetype, size=len(data))
        with db._get_cursor() as cursor:
            if not directory.read_contract(cursor, contract_id):
                raise ApiError('Договор не найден', status=404)
            bucket, blob_path = files.upload(gcs, data=data, filename=storage.filename,
                                             content_type=storage.mimetype)
            previous = directory.set_contract_file(
                cursor, contract_id, file_name=files.safe_name(storage.filename),
                file_type=storage.mimetype or 'application/octet-stream', file_size=len(data),
                bucket=bucket, blob_path=blob_path)
            audit.record(cursor, _actor(ctx), 'update', 'contract', contract_id, title='Файл договора',
                         changes={'file_name': [(previous or {}).get('file_name'), files.safe_name(storage.filename)]})
            contract = directory.read_contract(cursor, contract_id)
        if previous and gcs.get('client'):
            files.drop(gcs, [(previous['bucket'], previous['blob_path'])])
        return jsonify({'status': 'success', 'item': contract})

    @route('/dictionaries/contracts/<int:contract_id>/file', methods=('DELETE',))
    def contract_file_remove(ctx, contract_id):
        if not access.can_save_dictionary(ctx, 'contracts', contract_id, ctx['roles']):
            raise ApiError('Это действие доступно администратору раздела', code='PAYMENTS_ADMIN_ONLY', status=403)
        with db._get_cursor() as cursor:
            previous = directory.set_contract_file(cursor, contract_id)
            if previous:
                audit.record(cursor, _actor(ctx), 'update', 'contract', contract_id, title='Файл договора снят',
                             changes={'file_name': [previous.get('file_name'), None]})
        if previous and gcs.get('client'):
            files.drop(gcs, [(previous['bucket'], previous['blob_path'])])
        return jsonify({'status': 'success'})

    @route('/dictionaries/contracts/<int:contract_id>/file')
    def contract_file_download(ctx, contract_id):
        with db._get_cursor() as cursor:
            item = directory.contract_file(cursor, contract_id)
            if item:
                audit.record(cursor, _actor(ctx), 'download', 'contract', contract_id,
                             title='Файл договора «%s»' % item['file_name'])
        if not item:
            raise ApiError('К договору файл не приложен', status=404)
        if not gcs.get('client'):
            raise ApiError('Хранилище файлов не настроено', code='PAYMENT_STORAGE_OFF', status=503)
        data = files.download(gcs, item['bucket'], item['blob_path'])
        if data is None:
            raise ApiError('Файла нет в хранилище', status=404)
        return send_file(BytesIO(data), as_attachment=not as_bool(request.args.get('inline')),
                         download_name=item['file_name'],
                         mimetype=item.get('file_type') or 'application/octet-stream')

    # ── Выписка КГД к проверке договора по БИН (17.11.2026, п. 8) ───────────

    @route('/dictionaries/contracts/<int:contract_id>/tax-file', methods=('POST',))
    def contract_tax_file_upload(ctx, contract_id):
        if not access.can_save_dictionary(ctx, 'contracts', contract_id, ctx['roles']):
            raise ApiError('Это действие доступно администратору раздела', code='PAYMENTS_ADMIN_ONLY', status=403)
        storage = request.files.get('file')
        if not storage or not storage.filename:
            raise ApiError('Приложите выписку КГД', code='PAYMENT_FILES_MISSING')
        data = storage.read() or b''
        files.check_file(filename=storage.filename, content_type=storage.mimetype, size=len(data))
        with db._get_cursor() as cursor:
            if not directory.read_contract(cursor, contract_id):
                raise ApiError('Договор не найден', status=404)
            bucket, blob_path = files.upload(gcs, data=data, filename=storage.filename,
                                             content_type=storage.mimetype)
            previous = directory.set_contract_tax_file(
                cursor, contract_id, file_name=files.safe_name(storage.filename),
                file_type=storage.mimetype or 'application/octet-stream', file_size=len(data),
                bucket=bucket, blob_path=blob_path)
            audit.record(cursor, _actor(ctx), 'update', 'contract', contract_id,
                         title='Выписка КГД приложена к проверке по БИН',
                         changes={'tax_file_name': [(previous or {}).get('file_name'), files.safe_name(storage.filename)]})
            contract = directory.read_contract(cursor, contract_id)
        if previous and gcs.get('client'):
            files.drop(gcs, [(previous['bucket'], previous['blob_path'])])
        return jsonify({'status': 'success', 'item': contract})

    @route('/dictionaries/contracts/<int:contract_id>/tax-file')
    def contract_tax_file_download(ctx, contract_id):
        with db._get_cursor() as cursor:
            item = directory.contract_tax_file(cursor, contract_id)
            if item:
                audit.record(cursor, _actor(ctx), 'download', 'contract', contract_id,
                             title='Выписка КГД «%s»' % item['file_name'])
        if not item:
            raise ApiError('Выписка КГД к договору не приложена', status=404)
        if not gcs.get('client'):
            raise ApiError('Хранилище файлов не настроено', code='PAYMENT_STORAGE_OFF', status=503)
        data = files.download(gcs, item['bucket'], item['blob_path'])
        if data is None:
            raise ApiError('Файла нет в хранилище', status=404)
        return send_file(BytesIO(data), as_attachment=not as_bool(request.args.get('inline')),
                         download_name=item['file_name'],
                         mimetype=item.get('file_type') or 'application/octet-stream')

    # ── Письма поставщикам о смене реквизитов компании ──────────────────────

    def _mailing_guard(ctx):
        if not access.can_save_dictionary(ctx, 'legal_entities', 1, ctx['roles']):
            raise ApiError('Письма поставщикам ведёт администратор раздела', code='PAYMENTS_ADMIN_ONLY', status=403)

    def _mailing_reply(cursor, entity_id):
        items, total = requisites_mail.history(cursor, entity_id)
        entity = directory.read_legal_entity(cursor, entity_id)
        return {'items': items, 'total': total,
                # С чем форма сверяет правку: реквизиты, которые знают поставщики.
                'known': requisites_mail.known_now(cursor, entity_id, entity),
                'sender': _sender(entity),
                'mail': _mail_info(requisites_mail.recipients_overview(cursor))}

    @route('/dictionaries/legal_entities/<int:entity_id>/mailings')
    def entity_mailings(ctx, entity_id):
        _mailing_guard(ctx)
        with db._get_cursor() as cursor:
            if not directory.read_legal_entity(cursor, entity_id):
                raise ApiError('Компания не найдена', status=404)
            return jsonify(_mailing_reply(cursor, entity_id))

    def _mailing_action(ctx, entity_id, mailing_id, action, title):
        _mailing_guard(ctx)
        with db._get_cursor() as cursor:
            try:
                done = action(cursor, entity_id, mailing_id, _actor(ctx))
            except requisites_mail.MailingError as exc:
                raise ApiError(str(exc), code=exc.code, status=exc.status)
            audit.record(cursor, _actor(ctx), 'update', 'mailing', mailing_id, title=title,
                         meta={'legal_entity_id': entity_id, 'payload': _payload()})
            body = _mailing_reply(cursor, entity_id)
        if isinstance(done, dict):
            body.update(done)
        return jsonify(dict(body, status='success'))

    @route('/dictionaries/legal_entities/<int:entity_id>/mailings/<int:mailing_id>/cancel', methods=('POST',))
    def entity_mailing_cancel(ctx, entity_id, mailing_id):
        return _mailing_action(ctx, entity_id, mailing_id, requisites_mail.cancel, 'Письмо поставщикам отменено')

    @route('/dictionaries/legal_entities/<int:entity_id>/mailings/<int:mailing_id>/open', methods=('POST',))
    def entity_mailing_open(ctx, entity_id, mailing_id):
        """«Отправить письмо»: письмо открыли в почте компании, отправит его человек сам
        (решение владельца 27.10.2026). `addresses` — что кнопка вставила в «Скрытую копию»."""
        addresses = _payload().get('addresses')
        if addresses is not None and not isinstance(addresses, list):
            raise ApiError('Адреса письма — списком')
        return _mailing_action(ctx, entity_id, mailing_id, lambda cursor, entity, mailing, actor: (
            requisites_mail.open_in_mail(cursor, entity, mailing, actor, addresses)), 'Письмо поставщикам открыто в почте')

    @route('/dictionaries/legal_entities/<int:entity_id>/mailings/<int:mailing_id>/recipients', methods=('POST',))
    def entity_mailing_recipients(ctx, entity_id, mailing_id):
        """Галочки «Кому» у ждущего письма: `excluded` — поставщики, которым его не отправлять."""
        excluded = _payload().get('excluded')
        if excluded is None:
            excluded = []
        if not isinstance(excluded, list):
            raise ApiError('Кому не отправлять — списком поставщиков')
        ids = [as_int(item, 'Поставщик') for item in excluded]
        return _mailing_action(ctx, entity_id, mailing_id, lambda cursor, entity, mailing, actor: (
            requisites_mail.set_recipients(cursor, entity, mailing, actor, [item for item in ids if item])),
            'Получатели письма поставщикам')

    # ── «Письма поставщикам»: все письма раздела и одно письмо целиком ──────

    @route('/mailings')
    def mailings_journal(ctx):
        _mailing_guard(ctx)
        limit = min(max(as_int(request.args.get('limit'), 'limit') or 20, 1), 100)
        offset = max(as_int(request.args.get('offset'), 'offset') or 0, 0)
        with db._get_cursor() as cursor:
            items, total = requisites_mail.journal(cursor, limit=limit, offset=offset)
        return jsonify({'items': items, 'total': total, 'limit': limit, 'offset': offset})

    @route('/mailings/<int:mailing_id>')
    def mailing_detail(ctx, mailing_id):
        _mailing_guard(ctx)
        with db._get_cursor() as cursor:
            try:
                item = requisites_mail.detail(cursor, mailing_id)
            except requisites_mail.MailingError as exc:
                raise ApiError(str(exc), code=exc.code, status=exc.status)
            entity = directory.read_legal_entity(cursor, item['legal_entity_id'])
        return jsonify({'item': item, 'sender': _sender(entity, item.get('legal_entity_name'))})

    @route('/dictionaries/cards/<int:card_id>/number')
    def card_number(ctx, card_id):
        """Полный номер карты из справочника — тем, кто его ведёт (п. 13)."""
        if not access.can_manage_cards(ctx, ctx['roles']):
            raise ApiError('Полный номер карты доступен финансовому отделу', code='PAYMENTS_FORBIDDEN', status=403)
        with db._get_cursor() as cursor:
            item = directory.read_card(cursor, card_id)
            if item:
                # Кто открывал полный номер карты справочника (п. 10) — сам номер в журнал не идёт.
                audit.record(cursor, _actor(ctx), 'view', 'card', card_id,
                             title='Полный номер карты •••• %s' % (item.get('card_last4') or ''))
        number = cards.decrypt((item or {}).get('card_number_enc'))
        if not number:
            raise ApiError('Номер карты не сохранён или не читается', code='PAYMENT_CARD_MISSING', status=404)
        return jsonify({'number': number, 'pretty': cards.pretty(number)})

    # ═══════════════════════════════════════════════════════════════════════
    # Настройки процесса
    # ═══════════════════════════════════════════════════════════════════════

    @route('/settings')
    def settings_read(ctx):
        with db._get_cursor() as cursor:
            values = directory.get_settings(cursor)
        return jsonify({'settings': values, 'limits': workflow.SETTINGS_LIMITS})

    @route('/settings', methods=('POST',), admin=True)
    def settings_save(ctx):
        data = _payload()
        with db._get_cursor() as cursor:
            was = directory.get_settings(cursor)
            for key, (low, high) in workflow.SETTINGS_LIMITS.items():
                if key not in data:
                    continue
                value = as_int(data.get(key), key)
                if value is None or not low <= value <= high:
                    raise ApiError('Значение от %s до %s' % (low, high), code='PAYMENT_SETTING_INVALID')
                directory.save_setting(cursor, key, value, ctx['user_id'])
            values = directory.get_settings(cursor)
            audit.record(cursor, _actor(ctx), 'update', 'settings', changes=audit.diff(was, values))
        return jsonify({'status': 'success', 'settings': values})

    # ═══════════════════════════════════════════════════════════════════════
    # Участники ролей
    # ═══════════════════════════════════════════════════════════════════════

    # Поимённый состав ролей видит только администратор раздела: остальным
    # незачем знать, кто в бухгалтерии и финансовом отделе (п. 9 ТЗ).
    @route('/roles', admin=True)
    def roles(ctx):
        with db._get_cursor() as cursor:
            members = access.mark_section_access(queries.role_members(cursor))
        return jsonify({'roles': members, 'labels': {k: workflow.ROLE_LABELS[k] for k in schema.MEMBER_ROLES}})

    @route('/roles', methods=('POST',), admin=True)
    def roles_add(ctx):
        data = _payload()
        role_code = str(data.get('role_code') or '').strip()
        user_id = as_int(data.get('user_id'), 'user_id')
        if role_code not in schema.MEMBER_ROLES or not user_id:
            raise ApiError('Нужны роль и сотрудник')
        with db._get_cursor() as cursor:
            person = queries.user_brief(cursor, user_id)
            if not person or person['fired']:
                raise ApiError('Сотрудник не найден или уволен', status=404)
            queries.add_role_member(cursor, role_code, user_id, ctx['user_id'])
            audit.record(cursor, _actor(ctx), 'add', 'role', user_id,
                         title='%s → «%s»' % (person['name'], workflow.ROLE_LABELS[role_code]),
                         meta={'role_code': role_code, 'user_id': user_id})
            members = access.mark_section_access(queries.role_members(cursor))
        return jsonify({'status': 'success', 'roles': members})

    @route('/roles/<role_code>/<int:user_id>', methods=('DELETE',), admin=True)
    def roles_remove(ctx, role_code, user_id):
        if role_code not in schema.MEMBER_ROLES:
            raise ApiError('Нет такой роли', status=404)
        with db._get_cursor() as cursor:
            # Последнего участника роли не убирают, пока за ролью есть заявки в
            # работе: их задачи не увидел бы никто (п. 1 ТЗ — «исключить потерю заявок»).
            left = queries.role_member_ids(cursor).get(role_code, set()) - {user_id}
            waiting = 0 if left else queries.role_backlog(cursor, role_code)
            if waiting:
                raise ApiError('Это последний участник роли «%s», а за ней %s в работе. Сначала добавьте '
                               'другого участника' % (workflow.ROLE_LABELS[role_code],
                                                      workflow._plural(waiting, ('заявка', 'заявки', 'заявок'))),
                               code='PAYMENTS_ROLE_IN_USE', status=409)
            queries.remove_role_member(cursor, role_code, user_id)
            person = queries.user_brief(cursor, user_id) or {}
            audit.record(cursor, _actor(ctx), 'remove', 'role', user_id,
                         title='%s ← «%s»' % (person.get('name') or '№%s' % user_id, workflow.ROLE_LABELS[role_code]),
                         meta={'role_code': role_code, 'user_id': user_id})
            members = access.mark_section_access(queries.role_members(cursor))
        return jsonify({'status': 'success', 'roles': members})

    # ═══════════════════════════════════════════════════════════════════════
    # Регулярные платежи (п. 4.4, п. 13)
    # ═══════════════════════════════════════════════════════════════════════

    @route('/templates')
    def templates_list(ctx):
        admin = access.is_section_admin(ctx)
        with db._get_cursor() as cursor:
            rows = directory.list_templates(cursor)
            # Кого можно назначить проверяющим (17.11.2026, п. 7) — участники бухгалтерии. Поимённый
            # состав роли видит только администратор раздела (п. 9 ТЗ), он же правит платежи.
            checkers = [{'id': person['user_id'], 'name': person['name']}
                        for person in queries.role_members(cursor).get(workflow.ROLE_ACCOUNTING) or []
                        if not person.get('fired')] if admin else []
        today = queries.today_almaty()
        for row in rows:
            due = workflow._as_date(row.get('next_due_on'))
            row['generate_on'] = fixed.generate_on(due, row['periodicity'], row.get('lead_days')) if due else None
            row['is_due'] = fixed.is_due(row, today)
            row['periodicity_label'] = fixed.PERIOD_LABELS.get(row['periodicity'], row['periodicity'])
            if not admin:
                row.pop('checker_name', None)
        return jsonify({'items': rows, 'checkers': checkers})

    def _validate_template(cursor, data):
        periodicity = as_choice(data.get('periodicity') or 'monthly', schema.PERIODICITIES,
                                'Периодичность не из списка')
        interval_days = as_int(data.get('interval_days'), 'interval_days')
        if periodicity == 'custom' and not (interval_days and interval_days > 0):
            raise ApiError('Для своего интервала укажите число дней')
        amount = workflow.to_decimal(data.get('amount'))
        if amount <= 0:
            raise ApiError('Сумма платежа должна быть больше нуля')
        next_due_on = as_date(data.get('next_due_on'), 'next_due_on')
        if not next_due_on:
            raise ApiError('Укажите ближайшую дату оплаты')
        responsible_id = as_int(data.get('responsible_user_id'), 'responsible_user_id')
        responsible = queries.user_brief(cursor, responsible_id) if responsible_id else None
        if not responsible or responsible['fired']:
            raise ApiError('Укажите ответственного за платёж')
        object_type = as_choice(data.get('object_type') or 'service', schema.OBJECT_TYPES,
                                'Тип объекта: товар или услуга')
        accounting_category = as_choice(data.get('accounting_category'), schema.ACCOUNTING_CATEGORIES,
                                        'Категория учёта: расходный материал или имущество')
        if object_type == workflow.OBJECT_GOODS and not accounting_category:
            # П. 10: у товара категория учёта обязательна; заявка берёт её отсюда (п. 4.4).
            raise ApiError('Для товара выберите категорию учёта: расходный материал или имущество')
        lead_days = as_int(data.get('lead_days'), 'lead_days')
        counterparty_id = as_int(data.get('counterparty_id'), 'counterparty_id')
        contract_id = as_int(data.get('contract_id'), 'contract_id')
        account_id = as_int(data.get('counterparty_account_id'), 'counterparty_account_id')
        if contract_id:
            contract = directory.read_contract(cursor, contract_id)
            if not contract or (counterparty_id and contract['counterparty_id'] != counterparty_id):
                raise ApiError('Договор заключён с другим поставщиком')
        if account_id:
            account = directory.read_account(cursor, account_id)
            if not account or (counterparty_id and account['counterparty_id'] != counterparty_id):
                raise ApiError('Банковские реквизиты принадлежат другому поставщику')
        template_id = as_int(data.get('id'), 'id')
        current = directory.read_template(cursor, template_id) if template_id else None
        if 'no_contract' in data:
            no_contract = as_bool(data.get('no_contract'))
        else:
            # Окно справочника из прежней сборки отметки «Без договора» не знает и не шлёт:
            # его сохранение не должно её стирать (как НДС «не указан» — `vat_tristate`).
            no_contract = bool((current or {}).get('no_contract'))
        # «Со счётом / без счёта» и проверяющий (владелец 17.11.2026, пп. 1, 7): окно прежней сборки
        # их не шлёт — тогда остаётся, что было (у нового платежа — «счёт нужен», без проверяющего).
        invoice_required = (as_bool(data.get('invoice_required')) if 'invoice_required' in data
                            else (current or {}).get('invoice_required') is not False)
        if 'checker_user_id' in data:
            checker_id = _user(cursor, data.get('checker_user_id'), 'Проверяющий')
            if checker_id and checker_id not in {int(x) for x in queries.role_member_ids(cursor).get(
                    workflow.ROLE_ACCOUNTING) or ()}:
                raise ApiError('Проверяющий — сотрудник бухгалтерии: выберите из участников роли «Бухгалтерия»',
                               code='PAYMENTS_CHECKER_NOT_ACCOUNTING', extra={'field': 'checker_user_id'})
        else:
            checker_id = (current or {}).get('checker_user_id')
        return {
            'name': as_text(data.get('name'), 'Наименование', required=True, limit=300),
            'amount': amount, 'periodicity': periodicity,
            'interval_days': interval_days if periodicity == 'custom' else None,
            'next_due_on': next_due_on,
            'lead_days': 7 if lead_days is None else max(0, lead_days),
            'project_id': as_int(data.get('project_id'), 'project_id'),
            'branch': as_text(data.get('branch'), 'branch'),
            'responsible_user_id': responsible_id,
            'category_id': as_int(data.get('category_id'), 'category_id'),
            'subcategory_id': as_int(data.get('subcategory_id'), 'subcategory_id'),
            'counterparty_id': counterparty_id,
            'legal_entity_id': as_int(data.get('legal_entity_id'), 'legal_entity_id'),
            'contract_id': contract_id,
            # «Без договора» — осознанный выбор (10.11.2026); рядом с договором не ставится.
            'no_contract': no_contract and not contract_id,
            'counterparty_account_id': account_id,
            'payment_purpose': as_text(data.get('payment_purpose'), 'payment_purpose'),
            'amount_limit': as_money(data.get('amount_limit'), 'Лимит'),
            'approver_user_id': _user(cursor, data.get('approver_user_id'), 'Согласующий'),
            'object_type': object_type,
            'accounting_category': accounting_category if object_type == workflow.OBJECT_GOODS else None,
            'due_day': fixed.due_day_of(next_due_on, periodicity),
            'auto_create': as_bool(data.get('auto_create', True)),
            'invoice_required': invoice_required,
            'checker_user_id': checker_id,
            'note': as_text(data.get('note'), 'notes'),
            'is_active': as_bool(data.get('is_active', True)),
        }

    @route('/templates', methods=('POST',), admin=True)
    def templates_save(ctx):
        data = _payload()
        with db._get_cursor() as cursor:
            fields = _validate_template(cursor, data)
            row_id = as_int(data.get('id'), 'id')
            was = audit.snapshot(cursor, 'template', row_id) if row_id else None
            template_id = directory.upsert_template(cursor, template_id=row_id,
                                                    fields=fields, actor_id=ctx['user_id'])
            audit.record_change(cursor, _actor(ctx), 'template', template_id, was,
                                audit.snapshot(cursor, 'template', template_id))
            row = directory.read_template(cursor, template_id)
        return jsonify({'status': 'success', 'item': row})

    @route('/templates/<int:template_id>', methods=('DELETE',), admin=True)
    def templates_delete(ctx, template_id):
        with db._get_cursor() as cursor:
            # Платёж, по которому уже есть заявки, приостанавливают: удаление
            # оторвало бы их от справочника (в карточке пропал бы «Регулярный платёж»).
            used = directory.template_requests(cursor, template_id)
            if used:
                raise ApiError('По платежу есть %s — приостановите его вместо удаления'
                               % workflow._plural(used, ('заявка', 'заявки', 'заявок')),
                               code='PAYMENTS_IN_USE', status=409)
            was = audit.snapshot(cursor, 'template', template_id)
            deleted = directory.delete_template(cursor, template_id)
            if deleted:
                audit.record_change(cursor, _actor(ctx), 'template', template_id, was, None)
        if not deleted:
            raise ApiError('Платёж не найден', status=404)
        return jsonify({'status': 'success'})

    @route('/templates/generate', methods=('POST',), admin=True)
    def templates_generate(ctx):
        """Ручной запуск того же, что делает ночной планировщик."""
        with db._get_cursor() as cursor:
            created, outbox = fixed.generate(cursor, actor=_actor(ctx), base_url=api.base_url)
            audit.record(cursor, _actor(ctx), 'run', 'template', title='Календарь регулярных платежей запущен вручную',
                         meta={'created': created})
        return jsonify({'status': 'success', 'created': created, 'warnings': api.flush(outbox)})

    @route('/templates/<int:template_id>/generate', methods=('POST',), admin=True)
    def template_generate_now(ctx, template_id):
        """Создать заявку по платежу сейчас, не дожидаясь начала периода."""
        with db._get_cursor() as cursor:
            template = directory.read_template(cursor, template_id, lock=True)
            if not template:
                raise ApiError('Платёж не найден', status=404)
            outbox = []
            try:
                request_id = fixed.create_from_template(cursor, template, actor=_actor(ctx),
                                                        today=queries.today_almaty(), outbox=outbox,
                                                        base_url=api.base_url)
            except ValueError as exc:
                raise ApiError(str(exc), code='PAYMENT_TEMPLATE_INCOMPLETE', status=409)
        return jsonify({'status': 'success', 'request_id': request_id, 'warnings': api.flush(outbox)})

    @route('/templates/import', methods=('POST',), admin=True)
    def templates_import_preview(ctx):
        storage = request.files.get('file')
        if not storage or not storage.filename:
            raise ApiError('Приложите файл xlsx', code='PAYMENT_FILES_MISSING')
        data = storage.read() or b''
        if len(data) > files.MAX_BYTES:
            raise files.FileError('Файл больше 10 МБ', code='PAYMENT_FILE_TOO_LARGE')
        try:
            rows = fixed.parse_workbook(data)
        except ValueError as exc:
            raise ApiError(str(exc), code='PAYMENT_IMPORT_INVALID')
        except Exception:  # noqa: BLE001
            raise ApiError('Не удалось прочитать файл: нужен xlsx', code='PAYMENT_IMPORT_INVALID')
        with db._get_cursor() as cursor:
            rows = fixed.resolve_import(cursor, rows, ctx['user_id'])
        return jsonify({'rows': rows, 'ready': sum(1 for r in rows if not r['errors']),
                        'failed': sum(1 for r in rows if r['errors'])})

    @route('/templates/import/confirm', methods=('POST',), admin=True)
    def templates_import_confirm(ctx):
        data = _payload()
        rows = data.get('rows') or []
        if not isinstance(rows, list) or not rows:
            raise ApiError('Нет строк для импорта')
        for row in rows:
            row['errors'] = list(row.get('errors') or [])
            row['amount'] = workflow.to_decimal(row.get('amount'))
            row['next_due_on'] = workflow._as_date(row.get('next_due_on'))
            if not row.get('name'):
                row['errors'].append('нет наименования')
            if row['amount'] <= 0:
                row['errors'].append('сумма не разобрана')
            if not row['next_due_on']:
                row['errors'].append('дата оплаты не разобрана')
            if row.get('periodicity') not in schema.PERIODICITIES:
                row['periodicity'] = 'monthly'
            interval_days = as_int(row.get('interval_days'))
            row['interval_days'] = interval_days if row['periodicity'] == 'custom' else None
            if row['periodicity'] == 'custom' and not (interval_days and interval_days > 0):
                # Без числа дней календарь не знал бы, когда создавать заявку.
                row['errors'].append('для своего интервала нужно число дней')
            if not as_int(row.get('responsible_user_id')):
                row['errors'].append('не определён ответственный')
        with db._get_cursor() as cursor:
            created = fixed.commit_import(cursor, rows, ctx['user_id'])
            audit.record(cursor, _actor(ctx), 'import', 'template',
                         title='Регулярные платежи из Excel: заведено %s' % len(created),
                         meta={'created': created, 'rows': len(rows)})
        return jsonify({'status': 'success', 'created': len(created),
                        'existing': sum(1 for r in rows if r.get('exists') and not r.get('errors')),
                        'skipped': sum(1 for r in rows if r.get('errors'))})

    @route('/templates/sample')
    def templates_sample(ctx):
        from openpyxl import Workbook
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = 'Регулярные платежи'
        for row in fixed.template_sample_rows():
            sheet.append(list(row))
        for column, width in zip('ABCDEFGHIJK', (32, 12, 16, 14, 22, 24, 16, 16, 24, 16, 24)):
            sheet.column_dimensions[column].width = width
        stream = BytesIO()
        workbook.save(stream)
        stream.seek(0)
        return send_file(stream, as_attachment=True, download_name='Регулярные платежи.xlsx',
                         mimetype=XLSX_MIME)

    return api
