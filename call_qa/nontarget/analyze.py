# -*- coding: utf-8 -*-
"""ИИ-анализ заявки по регламенту SLA отдела продаж (БФТ, ФТ-3).

Модель получает поля заявки из Syntony, факты, посчитанные кодом (первое касание, попытки,
контакт), единую ленту (звонки с расшифровкой и переписка по времени) и регламент из настроек.
Отвечает JSON: кто в каждом звонке менеджер, целевой ли клиент, фактическая причина по
справочнику, пункты чек-листа, которые видны только из разговора, и короткий вывод. Вердикт из
этого считает код (rules.decide_verdict) — по приоритету БФТ, одинаково для одинаковых ответов.

Модель — та же, что у оценки звонков раздела (AI_QA_MODEL_HARD, сейчас GLM через Z.ai), и тем
же вызовом call_qa.llm; своя переменная AI_QA_NONTARGET_MODEL — чтобы сменить её здесь, не трогая
оценку звонков. Схема ответа у Z.ai в запрос не уходит — поэтому она описана в системном промпте.
"""

from __future__ import annotations

import json
import os
import time

from . import rules

PROMPT_VERSION = 'nt-v2'
MAX_TRANSCRIPT_CHARS = 24000
MAX_MESSAGE_CHARS = 1200

CHANNEL_LABELS = {
    'phone': 'звонок на линию', 'web_form': 'форма на сайте', 'lead_ads': 'лид-форма рекламы',
    'mcp': 'WhatsApp', 'yandex_garage': 'Яндекс Гараж', 'olx': 'OLX', 'ui': 'вручную в CRM',
    'cron': 'рассылка по базе',
}


def model_name():
    from call_qa import config
    return (os.getenv('AI_QA_NONTARGET_MODEL') or '').strip() or config.CLAUDE_MODEL_HARD


def _criteria_block():
    lines = []
    for item in rules.CRITERIA:
        if item['code'] not in rules.AI_CRITERIA:
            continue
        lines.append('- %s — %s' % (item['code'], _AI_CRITERIA_HELP[item['code']]))
    return '\n'.join(lines)


_AI_CRITERIA_HELP = {
    'profession': 'менеджер выяснил, кем клиент хочет работать: такси, курьер или аренда авто. '
                  'na — клиент сам сразу сказал, что он пассажир или звонит не по работе.',
    'reason_confirmed': 'в разговоре есть явное основание для причины закрытия — слова клиента '
                        '(«я пассажир», «машины нет», «мне 17»). violated — причина поставлена без '
                        'такого основания.',
    'alternative': 'клиенту предложили подходящий вариант, если он был: нет авто → аренда; другой '
                   'город → парк сети в этом городе; не подходит такси → курьер. na — альтернатива '
                   'невозможна по смыслу (пассажир, нет 18 лет, не оставлял заявку).',
    'no_extra_questions': 'менеджер не задавал запрещённых регламентом вопросов (например, о стаже '
                          'вождения). violated — задавал; процитируй вопрос.',
    'documents': 'у клиента, который подходит, запросили документы для регистрации. na — клиент '
                 'не подходит.',
    'communication': 'вежливо, без грубости и давления, на языке клиента (русский или казахский).',
    'promotions': 'если клиент целевой — менеджер рассказал действующие акции и не исказил их. '
                  'na — клиент нецелевой и до акций разговор не дошёл.',
}


def _reasons_block(reasons):
    out = []
    for group in rules.REASON_GROUPS:
        items = [item for item in reasons if item.get('group') == group]
        if not items:
            continue
        out.append('%s:' % group)
        for item in items:
            hint = (' — ' + item['hint']) if item.get('hint') else ''
            out.append('  «%s»%s' % (item['name'], hint))
    return '\n'.join(out)


def system_prompt(settings):
    return (
        'Ты — контролёр качества отдела продаж сети таксопарков в Казахстане. Отдел продаж '
        'регистрирует водителей такси и курьеров. Менеджер закрыл заявку кандидата в CRM Syntony '
        'с причиной «нецелевой». Тебе дают поля заявки, факты, уже посчитанные по данным, и всё '
        'общение с клиентом: звонки (расшифровка по голосам [S1], [S2] — кто из них менеджер, '
        'определи сам) и переписку WhatsApp. Голосовые сообщения уже расшифрованы.\n\n'
        'Проверь, обоснованно ли закрытие и соблюдён ли регламент. Оценивай только то, что есть в '
        'материалах: чего нет — так и отвечай (no_data). Не пересчитывай факты из блока «ФАКТЫ».\n\n'
        'РЕГЛАМЕНТ ОТДЕЛА ПРОДАЖ (от заказчика):\n%s\n\n'
        'СПРАВОЧНИК ФАКТИЧЕСКИХ ПРИЧИН (называй причину ТОЧНО как в кавычках):\n%s\n\n'
        'ПУНКТЫ ЧЕК-ЛИСТА, которые проверяешь ты (status: met — выполнен, violated — нарушен, '
        'na — не применимо, no_data — нет данных):\n%s\n\n'
        'client_is_target — закрыли ли зря клиента, который мог стать водителем или курьером:\n'
        '  "yes" — клиент целевой или потенциально целевой: подходит по требованиям (18+, есть права или '
        'готов получить, есть авто или ему подходит аренда, в его городе есть парк сети) ИЛИ в материалах нет '
        'ничего, что его исключает; он проявил интерес к работе — и при этом причину закрытия не подтвердили '
        'его слова либо ему не предложили подходящую альтернативу (аренда, парк в его городе, курьер). '
        'Клиент просил зарегистрировать его, а заявку закрыли без единого слова менеджера — это "yes".\n'
        '  "no" — по материалам клиент действительно не подходит или сам отказался, в том числе после '
        'предложенных альтернатив; молчание клиента после того, как ему предложили подходящие варианты, — '
        'тоже "no".\n'
        '  "unknown" — материалов не хватает, чтобы понять.\n'
        'actual_reason — причина по материалам, как её поставил бы внимательный менеджер; "unknown" — только '
        'если причину по материалам назвать нельзя совсем.\n'
        'data_sufficient: false — разговора нет, запись непонятна или обрывается так, что вывод '
        'сделать нельзя.\n\n'
        'Ответь ОДНИМ JSON-объектом, без пояснений вокруг:\n'
        '{"manager_voices": {"<номер звонка>": ["1"]}, '
        '"client_is_target": "yes|no|unknown", "target_evidence": "цитата или пояснение", '
        '"actual_reason": "<причина из справочника или unknown>", "reason_evidence": "цитата клиента", '
        '"data_sufficient": true, '
        '"criteria": [{"code": "profession", "status": "met", "evidence": "цитата [мм:сс] или пояснение"}], '
        '"summary": "1–2 предложения: что произошло на самом деле", '
        '"action": "что сделать отделу продаж; пусто, если ничего"}\n'
        'В criteria — все коды: %s. Цитаты — дословно из материалов, с таймкодом звонка [мм:сс] '
        'или временем сообщения. Пиши по-русски.'
    ) % (settings.get('guidance') or '—', _reasons_block(settings.get('reasons') or []),
         _criteria_block(), ', '.join(rules.AI_CRITERIA))


def _clock(ms):
    if ms is None:
        return '--:--'
    seconds = int(ms) // 1000
    return '%02d:%02d' % (seconds // 60, seconds % 60)


def _dur(seconds):
    seconds = int(seconds or 0)
    if seconds < 60:
        return '%d с' % seconds
    return '%d мин %d с' % (seconds // 60, seconds % 60)


def _local(value):
    """'2026-12-13T10:42:05' → '13.12 10:42:05'."""
    text = str(value or '')
    if len(text) >= 19 and text[4] == '-' and text[10] in 'T ':
        return '%s.%s %s' % (text[8:10], text[5:7], text[11:19])
    return text


WHO_LABELS = {'client': 'клиент', 'manager': 'менеджер', 'ai': 'ИИ-агент Syntony', 'system': 'система'}


def timeline_text(timeline, budget=MAX_TRANSCRIPT_CHARS):
    """Лента для модели: звонки с расшифровкой по голосам и сообщения по времени."""
    out = []
    used = 0
    for item in timeline or []:
        if item.get('kind') == 'call':
            head = '[%s] Звонок %s №%s, %s%s' % (
                _local(item.get('at')), 'исходящий' if item.get('direction') == 'out' else 'входящий',
                item.get('n') or '?',
                ('разговор ' + _dur(item.get('talk_seconds'))) if int(item.get('talk_seconds') or 0) > 0
                else (item.get('result') or 'без разговора'),
                (', сотрудник ' + item['operator']) if item.get('operator') else '')
            out.append(head)
            transcript = item.get('transcript') or []
            if not transcript:
                note = {'short': 'короткий — недозвон / сброс, не расшифровывался',
                        'no_record': 'записи нет', 'missing': 'запись не нашлась на станции',
                        'error': 'расшифровать не удалось'}.get(item.get('state'))
                if note and int(item.get('talk_seconds') or 0) > 0:
                    out.append('  (%s)' % note)
            for line in transcript:
                text = '  [S%s %s] %s' % (line.get('spk') or '?', _clock(line.get('start_ms')),
                                          str(line.get('text') or '').strip())
                used += len(text)
                if used > budget:
                    out.append('  … (расшифровка обрезана)')
                    break
                out.append(text)
        elif item.get('kind') == 'message':
            who = WHO_LABELS.get(item.get('who'), item.get('who') or '')
            author = (' (%s)' % item['author']) if item.get('author') and item.get('who') == 'manager' else ''
            body = str(item.get('text') or '').strip()
            if item.get('voice_text'):
                body = ('голосовое: «%s»' % item['voice_text']) + (' ' + body if body else '')
            elif not body:
                body = {'audio': 'голосовое (не расшифровано)', 'image': 'фото', 'video': 'видео',
                        'document': 'файл', 'call': 'звонок'}.get(item.get('content'), item.get('content') or '—')
            body = body[:MAX_MESSAGE_CHARS]
            used += len(body)
            out.append('[%s] WhatsApp, %s%s: %s' % (_local(item.get('at')), who, author, body))
    return '\n'.join(out) if out else '(ни звонков, ни переписки по заявке не найдено)'


def _minutes(value):
    if value is None:
        return '—'
    return rules._fmt_minutes(value)


def user_prompt(lead, facts, timeline, settings):
    sla = settings['sla']
    channel = lead.get('channel') or ''
    rows = [
        'ЗАЯВКА',
        'Парк: %s; направление по меткам: %s; город: %s' % (
            lead.get('park_name') or '—', rules.DIRECTION_LABELS.get(lead.get('direction'), '—'),
            lead.get('city') or 'не указан'),
        'Канал создания: %s; источник: %s; кампания: %s; форма: %s' % (
            CHANNEL_LABELS.get(channel, channel or '—'), lead.get('utm_source') or lead.get('source') or '—',
            lead.get('utm_campaign') or '—', lead.get('form_name') or '—'),
        'Создана: %s; закрыта: %s; ответственный: %s' % (
            facts.get('created_text') or '—', facts.get('closed_text') or '—', lead.get('assigned_name') or '—'),
        'Причина закрытия в Syntony: «%s»' % (lead.get('reason') or '—'),
        '',
        'ФАКТЫ (посчитаны по данным станции и Syntony):',
        '- первое касание: %s; норма — %s' % (
            ('через ' + _minutes(facts.get('first_touch_minutes'))) if facts.get('first_touch') else 'не было',
            ('до %s (ночная заявка)' % sla['night_deadline']) if facts.get('night')
            else '%d мин' % int(sla['first_touch_minutes'])),
        '- звонков: %d, из них исходящих попыток: %d, с разговором: %d' % (
            facts.get('calls') or 0, facts.get('attempts') or 0, facts.get('talks') or 0),
        '- сообщений: %d (клиент — %d, менеджер — %d)' % (
            facts.get('messages') or 0, facts.get('client_messages') or 0, facts.get('manager_messages') or 0),
        '- контакт с клиентом: %s' % ('был' if facts.get('contact') else 'не было'),
        '',
        'ЛЕНТА ОБЩЕНИЯ (по времени):',
        timeline_text(timeline),
    ]
    return '\n'.join(rows)


def _str(value, limit=600):
    return str(value or '').strip()[:limit]


def parse_answer(raw, call_numbers, reasons):
    """Ответ модели → проверенный словарь. Незнакомое отбрасывается, а не падает."""
    raw = raw if isinstance(raw, dict) else {}
    voices = {}
    given = raw.get('manager_voices') if isinstance(raw.get('manager_voices'), dict) else {}
    for key, value in given.items():
        number = str(key).strip().lstrip('№#')
        if number not in call_numbers:
            continue
        items = value if isinstance(value, list) else [value]
        cleaned = [str(v).strip().upper().lstrip('S') for v in items if str(v).strip()]
        if cleaned:
            voices[number] = cleaned[:3]
    target = str(raw.get('client_is_target') or '').strip().lower()
    if target not in ('yes', 'no', 'unknown'):
        target = 'unknown'
    criteria = []
    for item in raw.get('criteria') or []:
        if not isinstance(item, dict):
            continue
        code = str(item.get('code') or '').strip()
        status = str(item.get('status') or '').strip().lower()
        if code in rules.AI_CRITERIA:
            criteria.append({'code': code,
                             'status': status if status in rules.STATUSES else rules.STATUS_NO_DATA,
                             'evidence': _str(item.get('evidence'))})
    sufficient = raw.get('data_sufficient')
    if isinstance(sufficient, str):
        sufficient = sufficient.strip().lower() in ('true', 'yes', 'да', '1')
    return {
        'manager_voices': voices,
        'client_is_target': target,
        'target_evidence': _str(raw.get('target_evidence')),
        'actual_reason': rules.known_reason(raw.get('actual_reason'), reasons),
        'reason_evidence': _str(raw.get('reason_evidence')),
        'data_sufficient': bool(sufficient),
        'criteria': criteria,
        'summary': _str(raw.get('summary'), 800),
        'action': _str(raw.get('action'), 400),
    }


def analyze(lead, facts, timeline, settings, *, post=None):
    """Один вызов модели → (ответ, мета). post — подмена вызова в тестах."""
    from call_qa import llm
    model = model_name()
    system = system_prompt(settings)
    user = user_prompt(lead, facts, timeline, settings)
    body = llm.build_body(model=model, system=system, user=user, schema=ANSWER_SCHEMA, max_tokens=6000)
    started = time.perf_counter()
    raw = (post or llm.post_body)(body, timeout=600, include_meta=True)
    meta = dict(raw.pop('_llm_meta', None) or {}) if isinstance(raw, dict) else {}
    meta.update({'prompt_version': PROMPT_VERSION, 'model': meta.get('model') or model,
                 'elapsed_ms': round((time.perf_counter() - started) * 1000),
                 'prompt_chars': len(system) + len(user)})
    numbers = {str(item.get('n')) for item in timeline or [] if item.get('kind') == 'call' and item.get('n')}
    return parse_answer(raw, numbers, settings.get('reasons') or []), meta


# Схема ответа — для провайдеров, которые принимают её в запросе (Claude, Gemini). Z.ai схему не
# принимает, ему хватает описания в системном промпте.
ANSWER_SCHEMA = {
    'type': 'object',
    'properties': {
        'manager_voices': {'type': 'object', 'additionalProperties': {'type': 'array', 'items': {'type': 'string'}}},
        'client_is_target': {'type': 'string', 'enum': ['yes', 'no', 'unknown']},
        'target_evidence': {'type': 'string'},
        'actual_reason': {'type': 'string'},
        'reason_evidence': {'type': 'string'},
        'data_sufficient': {'type': 'boolean'},
        'criteria': {'type': 'array', 'items': {
            'type': 'object',
            'properties': {'code': {'type': 'string', 'enum': list(rules.AI_CRITERIA)},
                           'status': {'type': 'string', 'enum': list(rules.STATUSES)},
                           'evidence': {'type': 'string'}},
            'required': ['code', 'status', 'evidence'], 'additionalProperties': False}},
        'summary': {'type': 'string'},
        'action': {'type': 'string'},
    },
    'required': ['client_is_target', 'actual_reason', 'data_sufficient', 'criteria', 'summary', 'action'],
    'additionalProperties': False,
}


def dumps(value):
    return json.dumps(value, ensure_ascii=False, default=str)
