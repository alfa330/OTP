# -*- coding: utf-8 -*-
"""Закрытые нецелевые заявки из API заявок Syntony (только чтение, ключ сети).

Отбор (БФТ 4.2): заявка, у которой этап «закрыт / не состоялся» наступил в отчётные сутки по
Алматы, с причиной категории «Нецелевой» (все подпричины) или из дополнительных причин настроек, —
независимо от даты создания. Закрыл заявку менеджер (movedBy = human): так в БФТ определён
нецелевой лид — «заявка, закрытая менеджером ОП». Закрытое ИИ-агентом и автоматикой («Не прошёл
барьер 4 звонков») в разбор не идёт и считается в журнале прохода отдельно.

Что даёт API (проверено на выгрузках 03–14.12.2026): `stage.enteredAt` — момент входа в этап (у
закрытой — момент закрытия), `stage.movedBy`, `statusCategory` (non_target / refused / no_answer
…), `lostReason` = `statusName` («Нецелевой: Пассажир»), `assignedUser {id, fullName}`, `park`,
`attribution` (utm, форма), `stagesReached` (путь по этапам), `driverRegistered`, `isActive`.
Полного номера клиента API НЕ отдаёт — только маску «+7 (***) ***-**-12»; номер находит
contacts.py. Если однажды придёт поле с полным номером (phone / phoneNumber), оно возьмётся.

Одна выгрузка «изменённое с начала суток» служит двум целям: новые закрытия дня и свежее
состояние уже разобранных заявок (вернули ли в работу, дошёл ли водитель до регистрации) — у
заявки, которую тронули, меняется updatedAt.
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from . import rules

ALMATY = timezone(timedelta(hours=5))
_FULL_PHONE_KEYS = ('phone', 'phoneNumber', 'phoneE164')


def _text(value, limit=500):
    text = '' if value is None else str(value).strip()
    return text[:limit] or None


def _when(value):
    text = _text(value, 64)
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def day_bounds(day):
    """Сутки по Алматы → [начало, конец) с поясом."""
    start = datetime(day.year, day.month, day.day, tzinfo=ALMATY)
    return start, start + timedelta(days=1)


def full_phone(item):
    """Полный номер, если API его отдал (11 цифр, 7…); маска не годится."""
    for key in _FULL_PHONE_KEYS:
        digits = re.sub(r'\D', '', str(item.get(key) or ''))
        if len(digits) == 10:
            digits = '7' + digits
        if len(digits) == 11 and digits[0] in '78':
            return '7' + digits[1:]
    return None


def _stage(item):
    return item.get('stage') if isinstance(item.get('stage'), dict) else {}


def closed_moment(item):
    """Момент закрытия: вход в этап типа lost. None — заявка сейчас не закрыта."""
    stage = _stage(item)
    if str(stage.get('stageType') or '').lower() != 'lost':
        return None
    return _when(stage.get('enteredAt'))


def closed_any_moment(item):
    """Момент любого закрытия — проигрыш или выигрыш: знаменатель долей сводки (все исходы дня)."""
    stage = _stage(item)
    if str(stage.get('stageType') or '').lower() not in ('lost', 'won'):
        return None
    return _when(stage.get('enteredAt'))


def dimension_row(item):
    """Поля заявки, по которым сводка считает доли (report.closure_dimensions)."""
    park = item.get('park') if isinstance(item.get('park'), dict) else {}
    attribution = item.get('attribution') if isinstance(item.get('attribution'), dict) else {}
    assigned = item.get('assignedUser') if isinstance(item.get('assignedUser'), dict) else {}
    return {'channel': _text(item.get('createdByChannel'), 60), 'source': _text(item.get('source'), 60),
            'utm_source': _text(attribution.get('utmSource'), 200),
            'utm_campaign': _text(attribution.get('utmCampaign'), 300),
            'park_name': _text(park.get('name'), 200), 'assigned_name': _text(assigned.get('fullName'), 200)}


def state_fields(item):
    """Текущее состояние заявки — для уже разобранных строк (возврат в работу, регистрация)."""
    stage = _stage(item)
    return {
        'is_active': bool(item.get('isActive')) if item.get('isActive') is not None else None,
        'current_stage': _text(stage.get('name'), 120),
        'current_reason': _text(item.get('lostReason'), 200),
        'driver_registered': (bool(item.get('driverRegistered'))
                              if item.get('driverRegistered') is not None else None),
        'driver_first_ride': (bool(item.get('driverFirstRide'))
                              if item.get('driverFirstRide') is not None else None),
    }


def map_closure(item, day, extra_reasons):
    """Заявка API → строка qa_nt_leads, если она закрыта менеджером в эти сутки нецелевой.

    Возвращает (строка | None, почему не взята | None). Причина отказа — для журнала прохода:
    'not_lost', 'other_day', 'out_of_scope', 'not_human'."""
    if not isinstance(item, dict) or not _text(item.get('id')):
        return None, 'bad'
    closed = closed_moment(item)
    if closed is None:
        return None, 'not_lost'
    start, end = day_bounds(day)
    if not (start <= closed < end):
        return None, 'other_day'
    reason = _text(item.get('lostReason'), 200) or _text(item.get('statusName'), 200)
    category = _text(item.get('statusCategory'), 40)
    if not rules.is_in_scope(category, reason, extra_reasons):
        return None, 'out_of_scope'
    stage = _stage(item)
    moved_by = str(stage.get('movedBy') or '').strip().lower() or None
    if moved_by != 'human':
        return None, 'not_human'
    created = _when(item.get('createdAt'))
    if created is None:
        return None, 'bad'

    park = item.get('park') if isinstance(item.get('park'), dict) else {}
    pipeline = item.get('pipeline') if isinstance(item.get('pipeline'), dict) else {}
    attribution = item.get('attribution') if isinstance(item.get('attribution'), dict) else {}
    form = attribution.get('form') if isinstance(attribution.get('form'), dict) else {}
    assigned = item.get('assignedUser') if isinstance(item.get('assignedUser'), dict) else {}
    tags = [_text(tag.get('name'), 120) for tag in (item.get('tags') or []) if isinstance(tag, dict)]
    tags = [tag for tag in tags if tag]
    stages = []
    for step in item.get('stagesReached') or []:
        if isinstance(step, dict):
            stages.append({'code': _text(step.get('code'), 60), 'type': _text(step.get('stageType'), 30),
                           'at': _text(step.get('at'), 40)})
    utm_campaign = _text(attribution.get('utmCampaign'), 300)
    form_name = _text(form.get('name'), 300)
    phone = full_phone(item)
    row = {
        'lead_id': _text(item.get('id'), 64),
        'report_day': day,
        'created_at': created,
        'closed_at': closed,
        'reason': reason,
        'status_category': category,
        'closed_by': moved_by,
        'park_id': _text(park.get('id'), 64),
        'park_name': _text(park.get('name'), 200),
        'pipeline_name': _text(pipeline.get('name'), 200),
        'source': _text(item.get('source'), 60),
        'channel': _text(item.get('createdByChannel'), 60),
        'tags': ', '.join(tags) or None,
        'utm_source': _text(attribution.get('utmSource'), 200),
        'utm_medium': _text(attribution.get('utmMedium'), 200),
        'utm_campaign': utm_campaign,
        'utm_content': _text(attribution.get('utmContent'), 300),
        'form_name': form_name,
        'direction': rules.lead_direction(' '.join(tags), utm_campaign, form_name,
                                          _text(pipeline.get('name'))),
        'city': rules.lead_city(' '.join(tags), utm_campaign, form_name,
                                _text(attribution.get('landingUrl'), 300)),
        'assigned_id': _text(assigned.get('id'), 64),
        'assigned_name': _text(assigned.get('fullName'), 200),
        'phone_masked': _text(item.get('phoneMasked'), 40),
        'phone': phone,
        'phone_source': 'api' if phone else None,
        'stages': stages,
    }
    row.update(state_fields(item))
    return row, None


def collect(items, day, extra_reasons):
    """Все заявки выгрузки → (строки дня, счётчики отбора для журнала)."""
    rows, counts = {}, {'fetched': len(items or [])}
    for item in items or []:
        row, why = map_closure(item, day, extra_reasons)
        if row:
            rows[row['lead_id']] = row
        elif why in ('out_of_scope', 'not_human', 'bad'):
            counts[why] = counts.get(why, 0) + 1
    counts['in_scope'] = len(rows)
    return list(rows.values()), counts
