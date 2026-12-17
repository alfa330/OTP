# -*- coding: utf-8 -*-
"""Разбор нецелевых заявок (IC-365): правила без базы — вердикты по приоритету БФТ, факты SLA,
настройки, отбор заявок из API Syntony, лента и дубли номера, разбор ответа модели.

Люди, номера и заявки выдуманы; номера — из учебного блока 7xx555xxxx.
"""

import contextlib
import re
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from call_qa.nontarget import analyze, contacts, notify, pipeline, report, rules, syntony  # noqa: E402
from call_qa.providers import ZaiBalanceError  # noqa: E402

SLA = rules.normalize_settings({})['sla']
SETTINGS = rules.normalize_settings({})
T0 = datetime(2026, 12, 13, 11, 0, 0)


def _facts(calls=(), messages=(), created=T0, closed=None):
    return rules.compute_facts(created=created, closed=closed or created + timedelta(minutes=30),
                               calls=list(calls), messages=list(messages), sla=SLA)


def _call(minutes, direction='out', talk=0, transcribed=False):
    return {'id': 'c%d' % minutes, 'at': T0 + timedelta(minutes=minutes), 'direction': direction,
            'talk_seconds': talk, 'result': 'Разговор' if talk else 'Не ответил', 'transcribed': transcribed}


def _ai(**overrides):
    base = {'client_is_target': 'no', 'actual_reason': 'Нецелевой: Пассажир', 'data_sufficient': True,
            'criteria': [{'code': code, 'status': 'met', 'evidence': 'цитата'} for code in rules.AI_CRITERIA]}
    base.update(overrides)
    return base


def _verdict(facts, ai, reason='Нецелевой: Пассажир'):
    checklist = rules.assemble_checklist(facts, ai, reason, SLA, SETTINGS['reasons'])
    return rules.decide_verdict(facts, ai, checklist, SLA), checklist


# ── Вердикт по приоритету БФТ ────────────────────────────────────────────────

def test_confirmed_when_reason_matches_and_sla_kept():
    facts = _facts([_call(2, talk=95, transcribed=True)])
    verdict, checklist = _verdict(facts, _ai())
    assert verdict == rules.VERDICT_CONFIRMED
    assert [item['n'] for item in checklist] == list(range(1, 11))
    assert {item['code']: item['status'] for item in checklist}['attempts'] == rules.STATUS_NA


def test_target_client_beats_everything():
    facts = _facts([_call(2, talk=95, transcribed=True)])
    ai = _ai(client_is_target='yes', actual_reason='Отказ: Высокая комиссия')
    assert _verdict(facts, ai)[0] == rules.VERDICT_WRONG


def test_target_beats_no_contact_by_priority():
    # Менеджер написал, клиент не ответил (контакта нет), но по заготовке видно, что он целевой.
    messages = [{'id': 'm1', 'at': T0, 'who': 'client', 'kind': 'text', 'text': 'Хочу работать, права есть'},
                {'id': 'm2', 'at': T0 + timedelta(minutes=1), 'who': 'manager', 'kind': 'text', 'text': 'Добрый день'}]
    facts = _facts(messages=messages)
    assert not facts['contact'] and facts['dialogue']
    assert _verdict(facts, _ai(client_is_target='yes'))[0] == rules.VERDICT_WRONG
    assert _verdict(facts, _ai())[0] == rules.VERDICT_NO_CONTACT


def test_no_contact_and_few_attempts_is_red_even_without_model():
    facts = _facts([_call(3), _call(20)])                       # два недозвона, разговора нет
    verdict, checklist = _verdict(facts, None)
    assert verdict == rules.VERDICT_NO_CONTACT
    status = {item['code']: item['status'] for item in checklist}
    assert status['attempts'] == rules.STATUS_VIOLATED
    assert status['profession'] == rules.STATUS_NO_DATA


def test_unknown_phone_is_no_data_not_red():
    facts = rules.compute_facts(created=T0, closed=T0 + timedelta(minutes=30), calls=[], messages=[], sla=SLA,
                                searched=False)
    verdict, checklist = _verdict(facts, None)
    assert verdict == rules.VERDICT_NO_DATA
    status = {item['code']: item['status'] for item in checklist}
    assert status['first_touch'] == status['attempts'] == rules.STATUS_NO_DATA


def test_no_contact_but_enough_attempts_is_no_data():
    facts = _facts([_call(m) for m in (3, 10, 20, 25)])
    assert _verdict(facts, None)[0] == rules.VERDICT_NO_DATA


def test_wrong_reason_is_orange():
    facts = _facts([_call(2, talk=95, transcribed=True)])
    verdict, checklist = _verdict(facts, _ai(actual_reason='Нецелевой: Нет авто'))
    assert verdict == rules.VERDICT_WRONG_REASON
    assert {item['code']: item['status'] for item in checklist}['reason_match'] == rules.STATUS_VIOLATED


def test_sla_violation_is_yellow():
    facts = _facts([_call(2, talk=95, transcribed=True)])
    ai = _ai(criteria=[{'code': 'no_extra_questions', 'status': 'violated', 'evidence': '«Стаж какой?»'}])
    assert _verdict(facts, ai)[0] == rules.VERDICT_SLA


def test_late_first_touch_is_yellow_by_data():
    facts = _facts([_call(25, talk=95, transcribed=True)])     # норма 10 минут днём
    verdict, checklist = _verdict(facts, _ai())
    assert verdict == rules.VERDICT_SLA
    first = checklist[0]
    assert first['code'] == 'first_touch' and first['status'] == rules.STATUS_VIOLATED
    assert '25 мин' in first['evidence']


def test_insufficient_data_from_model_is_gray():
    facts = _facts([_call(2, talk=95, transcribed=True)])
    assert _verdict(facts, _ai(data_sufficient=False))[0] == rules.VERDICT_NO_DATA


def test_unknown_actual_reason_is_not_confirmed():
    facts = _facts([_call(2, talk=95, transcribed=True)])
    verdict, checklist = _verdict(facts, _ai(actual_reason='что-то своё'))
    assert {item['code']: item['status'] for item in checklist}['reason_match'] == rules.STATUS_NO_DATA
    assert verdict == rules.VERDICT_NO_DATA                     # «причина верная» не доказана — не 🟢 и не 🟡
    ai = _ai(actual_reason='unknown', criteria=[{'code': 'reason_confirmed', 'status': 'violated', 'evidence': '—'}])
    assert _verdict(facts, ai)[0] == rules.VERDICT_NO_DATA


def test_reason_compare_ignores_spacing_and_yo():
    assert rules.reason_key('Отправлен в офис(аренда)') == rules.reason_key('отправлен в офис (аренда)')
    assert rules.reason_key('Не прошёл барьер') == rules.reason_key('не прошел барьер')


# ── Факты ────────────────────────────────────────────────────────────────────

def test_night_lead_deadline_is_morning():
    night = datetime(2026, 12, 13, 23, 30)
    assert rules.touch_deadline(night, SLA) == datetime(2026, 12, 14, 10, 0)
    early = datetime(2026, 12, 13, 7, 0)
    assert rules.touch_deadline(early, SLA) == datetime(2026, 12, 13, 10, 0)
    day = datetime(2026, 12, 13, 12, 0)
    assert rules.touch_deadline(day, SLA) == datetime(2026, 12, 13, 12, 10)


def test_answered_inbound_call_counts_as_touch():
    facts = _facts([_call(0, direction='in', talk=40, transcribed=True)])
    assert facts['first_touch'] == T0 and facts['touch_in_time']
    assert facts['attempts'] == 0 and facts['contact']


def test_prefilled_whatsapp_message_is_not_contact():
    messages = [{'id': 'm1', 'at': T0, 'who': 'client', 'kind': 'text', 'text': 'Хочу работать в такси'}]
    assert not _facts(messages=messages)['contact']
    replied = messages + [
        {'id': 'm2', 'at': T0 + timedelta(minutes=1), 'who': 'ai', 'kind': 'text', 'text': 'Здравствуйте!'},
        {'id': 'm3', 'at': T0 + timedelta(minutes=2), 'who': 'client', 'kind': 'text', 'text': 'Я пассажир'},
    ]
    facts = _facts(messages=replied)
    assert facts['contact'] and facts['dialogue']
    assert facts['first_touch'] is None                        # ИИ-агент — не касание менеджера


def test_short_call_is_not_a_talk():
    facts = _facts([_call(2, talk=6)])
    assert facts['talks'] == 0 and facts['short_calls'] == 1 and not facts['contact']


# ── Настройки ────────────────────────────────────────────────────────────────

def test_settings_fall_back_on_garbage():
    clean = rules.normalize_settings({'sla': {'first_touch_minutes': 'abc', 'work_start': '25:00',
                                              'min_attempts': 0, 'short_call_seconds': 5},
                                      'notify': {'chat_id': 'not-a-number', 'send_time': '9:05'},
                                      'reasons': [{'name': ''}, {'name': 'Нецелевой: Нет прав', 'group': '??'}],
                                      'syntony_note': {'enabled': True}})
    assert clean['sla']['first_touch_minutes'] == 10
    assert clean['sla']['work_start'] == '09:00'
    assert clean['sla']['min_attempts'] == 4
    assert clean['sla']['short_call_seconds'] == 5
    assert clean['notify']['chat_id'] is None and clean['notify']['send_time'] == '09:05'
    assert clean['reasons'] == [{'group': 'Нецелевой', 'name': 'Нецелевой: Нет прав', 'hint': ''}]
    assert clean['syntony_note']['enabled'] is False          # без учётки комментарий не включается
    assert clean['retention_days'] == 90
    assert rules.normalize_settings({'retention_days': 3})['retention_days'] == 90
    assert rules.normalize_settings({'retention_days': 30})['retention_days'] == 30


def test_defaults_are_not_mutated():
    clean = rules.normalize_settings(None)
    clean['sla']['min_attempts'] = 99
    clean['reasons'].append({'name': 'x'})
    assert rules.DEFAULT_SETTINGS['sla']['min_attempts'] == 4
    assert len(rules.normalize_settings(None)['reasons']) == len(rules.DEFAULT_REASONS)


def test_scope_is_whole_category_plus_extra():
    assert rules.is_in_scope('non_target', 'Нецелевой: Пассажир', [])
    assert rules.is_in_scope('no_answer', 'Недозвон: Неправильный номер', ['Недозвон: Неправильный номер'])
    assert not rules.is_in_scope('refused', 'Отказ: Высокая комиссия', ['Недозвон: Неправильный номер'])


# ── Защита данных в отбивках ─────────────────────────────────────────────────

def test_phone_mask():
    assert rules.mask_phone('77015551234') == '+7 7** *** 12 34'
    assert rules.mask_phone('7015551234') == '+7 7** *** 12 34'
    assert rules.mask_phone(None, '+7 (***) ***-**-34') == '+7 *** *** ** 34'
    assert rules.mask_phone(None, '***') == ''


def test_direction_and_city_from_marks():
    assert rules.lead_direction('forma_itaxi_arenda', None) == rules.DIRECTION_RENT
    assert rules.lead_direction('call_kurer_almaty') == rules.DIRECTION_COURIER
    assert rules.lead_direction('call_itaxi') == rules.DIRECTION_TAXI
    assert rules.lead_city('iTaxi / Аренда авто / Алматы') == 'Алматы'
    assert rules.lead_city('promo_astana') == 'Астана'
    assert rules.lead_city('ads_promo') is None


# ── API Syntony → строка ─────────────────────────────────────────────────────

UTC = timezone.utc


def _item(**over):
    item = {
        'id': 'a1b2c3d4-0000-4000-8000-000000000001',
        'createdAt': '2026-12-13T05:10:00Z', 'updatedAt': '2026-12-13T06:00:00Z',
        'park': {'id': 'p1', 'name': 'Парк Тест'}, 'pipeline': {'id': 'pl', 'name': 'Продажи', 'kind': 'sales'},
        'stage': {'name': 'Закрыт / не состоялся', 'code': 'closed_lost', 'stageType': 'lost',
                  'enteredAt': '2026-12-13T05:40:00Z', 'movedBy': 'human'},
        'phoneMasked': '+7 (***) ***-**-34', 'source': 'phone', 'createdByChannel': 'phone',
        'assignedUser': {'id': 'u1', 'fullName': 'Тестова Айгерим'},
        'tags': [{'id': 't', 'name': 'call_itaxi_almaty'}], 'attribution': None,
        'stagesReached': [{'code': 'calls', 'stageType': 'new', 'at': '2026-12-13T05:10:00Z'}],
        'driverRegistered': False, 'driverFirstRide': False, 'statusCategory': 'non_target',
        'statusName': 'Нецелевой: Пассажир', 'isActive': False, 'lostReason': 'Нецелевой: Пассажир',
    }
    item.update(over)
    return item


DAY = date(2026, 12, 13)


def test_map_closure_takes_manager_nontarget_of_the_day():
    row, why = syntony.map_closure(_item(), DAY, [])
    assert why is None
    assert row['report_day'] == DAY and row['reason'] == 'Нецелевой: Пассажир'
    assert row['closed_at'] == datetime(2026, 12, 13, 5, 40, tzinfo=UTC)
    assert row['city'] == 'Алматы' and row['direction'] == rules.DIRECTION_TAXI
    assert row['phone'] is None and row['phone_masked'].endswith('34')


def test_map_closure_rejects_other_cases():
    assert syntony.map_closure(_item(stage={'stageType': 'in_progress'}), DAY, [])[1] == 'not_lost'
    other_day = dict(_item()['stage'], enteredAt='2026-12-13T19:30:00Z')       # 00:30 14.12 по Алматы
    assert syntony.map_closure(_item(stage=other_day), DAY, [])[1] == 'other_day'
    assert syntony.map_closure(_item(statusCategory='refused', lostReason='Отказ: Высокая комиссия'),
                               DAY, [])[1] == 'out_of_scope'
    ai_closed = dict(_item()['stage'], movedBy='ai_agent')
    assert syntony.map_closure(_item(stage=ai_closed), DAY, [])[1] == 'not_human'


def test_day_boundary_is_almaty():
    late = dict(_item()['stage'], enteredAt='2026-12-12T19:05:00Z')            # 00:05 13.12 по Алматы
    row, _why = syntony.map_closure(_item(stage=late), DAY, [])
    assert row is not None


def test_full_phone_taken_if_api_gives_it():
    row, _why = syntony.map_closure(_item(phone='+7 701 555 12 34'), DAY, [])
    assert row['phone'] == '77015551234' and row['phone_source'] == 'api'


def test_day_totals_denominator_includes_won():
    won = _item(id='w1', stage={'stageType': 'won', 'enteredAt': '2026-12-13T08:00:00Z'},
                statusCategory='agreed', createdByChannel='web_form')
    totals = report.day_totals([_item(), won], DAY, syntony.closed_any_moment, syntony.dimension_row)
    assert totals[('all', 'all')] == 2
    assert totals[('channel', 'phone')] == 1 and totals[('channel', 'web_form')] == 1


# ── Лента, номер, дубли ──────────────────────────────────────────────────────

def test_dedupe_keeps_last_closure_per_phone():
    leads = [
        {'lead_id': 'a', 'phone': '77015550001', 'closed_at': T0},
        {'lead_id': 'b', 'phone': '7015550001', 'closed_at': T0 + timedelta(hours=1)},
        {'lead_id': 'c', 'phone': None, 'closed_at': T0},
        {'lead_id': 'd', 'phone': '77015550002', 'closed_at': T0},
    ]
    assert contacts.dedupe_by_phone(leads) == {'a': 'b'}


def test_names_match_tolerates_kazakh_spelling():
    assert contacts.names_match('Максуткызы Акниет', 'Махсұтқызы Ақниет Ерланқызы')
    assert contacts.names_match('Сауырбай Дана', 'Саурбай Дана')
    assert not contacts.names_match('Иванова Анна', 'Петрова Мария')
    assert not contacts.names_match('Анна', 'Анна')


def test_timeline_orders_and_numbers_calls():
    calls = [{'linkedid': 'L2', 'phone': '7015550001', 'started_at': T0 + timedelta(minutes=5), 'direction': 'out',
              'result': 'Разговор', 'talk_seconds': 60, 'ext': '6701', 'operator_name': 'Тестова А.'},
             {'linkedid': 'L1', 'phone': '7015550001', 'started_at': T0, 'direction': 'in',
              'result': 'Не ответил', 'talk_seconds': 0, 'ext': '', 'operator_name': None}]
    messages = [{'id': 'm1', 'at': T0 + timedelta(minutes=2), 'who': 'client', 'author': None,
                 'content': 'audio', 'text': ''}]
    rows = {'L2': {'state': 'done', 'transcript': [{'spk': '1', 'role': 'manager', 'start_ms': 0, 'text': 'Здравствуйте'}],
                   'audio_path': 'b/x.wav'}}
    timeline = contacts.build_timeline(calls, messages, rows, {'m1': 'я пассажир'})
    assert [item['id'] for item in timeline] == ['L1', 'm1', 'L2']
    assert [item.get('n') for item in timeline] == [1, None, 2]
    assert timeline[1]['voice_text'] == 'я пассажир'
    calls_in, messages_in = contacts.facts_inputs(timeline)
    assert calls_in[1]['transcribed'] and not calls_in[0]['transcribed']
    assert messages_in[0]['text'] == 'я пассажир'


def test_message_sides():
    assert contacts.message_who('inbound', 'contact') == 'client'
    assert contacts.message_who('outbound', 'human') == 'manager'
    assert contacts.message_who('outbound', 'ai') == 'ai'
    assert contacts.message_who('outbound', 'system') == 'system'


# ── Ответ модели ─────────────────────────────────────────────────────────────

def test_parse_answer_drops_garbage():
    raw = {'manager_voices': {'1': ['S2'], '9': ['1']}, 'client_is_target': 'maybe',
           'actual_reason': 'нецелевой: пассажир', 'data_sufficient': 'true',
           'criteria': [{'code': 'profession', 'status': 'MET', 'evidence': 'x'},
                        {'code': 'first_touch', 'status': 'violated'}, 'junk']}
    parsed = analyze.parse_answer(raw, {'1'}, SETTINGS['reasons'])
    assert parsed['manager_voices'] == {'1': ['2']}
    assert parsed['client_is_target'] == 'unknown'
    assert parsed['actual_reason'] == 'Нецелевой: Пассажир'
    assert parsed['data_sufficient'] is True
    assert parsed['criteria'] == [{'code': 'profession', 'status': 'met', 'evidence': 'x'}]


def test_prompt_carries_dictionary_guidance_and_facts():
    system = analyze.system_prompt(SETTINGS)
    for item in SETTINGS['reasons']:
        assert '«%s»' % item['name'] in system
    assert 'стаж' in system
    for code in rules.AI_CRITERIA:
        assert code in system
    lead = {'park_name': 'Парк Тест', 'direction': 'taxi', 'channel': 'phone', 'reason': 'Нецелевой: Пассажир',
            'assigned_name': 'Тестова Айгерим'}
    facts = _facts([_call(2, talk=95, transcribed=True)])
    facts.update(created_text='13.12 11:00', closed_text='13.12 11:30')
    timeline = [{'kind': 'call', 'n': 1, 'id': 'L1', 'at': '2026-12-13T11:02:00', 'direction': 'out',
                 'talk_seconds': 95, 'transcript': [{'spk': '1', 'start_ms': 61000, 'text': 'Алло'}]}]
    user = analyze.user_prompt(lead, facts, timeline, SETTINGS)
    assert '«Нецелевой: Пассажир»' in user and 'через 2 мин' in user and '[S1 01:01] Алло' in user


def test_analyze_uses_injected_post():
    seen = {}

    def post(body, timeout, include_meta):
        seen['body'] = body
        return {'client_is_target': 'no', 'actual_reason': 'Нецелевой: Пассажир', 'data_sufficient': True,
                'criteria': [], 'summary': 'ok', 'action': '', '_llm_meta': {'model': 'm', 'usage': {}}}

    lead = {'park_name': 'П', 'channel': 'phone', 'reason': 'Нецелевой: Пассажир'}
    facts = _facts([_call(2, talk=95, transcribed=True)])
    ai, meta = analyze.analyze(lead, facts, [], SETTINGS, post=post)
    assert ai['summary'] == 'ok' and meta['prompt_version'] == analyze.PROMPT_VERSION
    assert seen['body']


# ── Фронт и сервер — одни коды ───────────────────────────────────────────────

def test_front_codes_match_server():
    text = (ROOT / 'src' / 'components' / 'call_qa' / 'nontarget' / 'ntRules.js').read_text(encoding='utf-8')
    order = re.search(r"export const VERDICT_ORDER = \[([^\]]+)\]", text).group(1)
    assert re.findall(r"'([a-z_]+)'", order) == list(rules.VERDICT_ORDER)
    criteria = re.search(r"export const CRITERIA_CODES = \[([^\]]+)\]", text).group(1)
    assert re.findall(r"'([a-z_]+)'", criteria) == [item['code'] for item in rules.CRITERIA]
    for code, info in rules.VERDICTS.items():
        assert "label: '%s'" % info['label'] in text, code


def test_section_ui_has_no_emoji():
    """Во вкладке «Маркетинг» статус — точкой тона или плашкой со значком lucide, как во всём
    портале. Эмодзи-кружки (🔴🟠🟡🟢⚪, ✅, ⚖️) владелец снял 14.12.2026: «маркеры в виде эмодзи…
    выбиваются из общего стиля». Они остаются только в отбивках Telegram — их задал БФТ."""
    emoji = re.compile('[\U0001F300-\U0001FAFF☀-➿⬀-⯿️]')
    folder = ROOT / 'src' / 'components' / 'call_qa' / 'nontarget'
    found = []
    for path in sorted(folder.glob('*.js*')):
        for number, line in enumerate(path.read_text(encoding='utf-8').splitlines(), 1):
            if emoji.search(line):
                found.append('%s:%d' % (path.name, number))
    assert not found, found


# ── Пустой счёт модели ───────────────────────────────────────────────────────

def test_empty_balance_spends_no_attempts_and_holds_nobody():
    """17.12.2026 на счёте Z.ai кончились деньги: пять тиков по 10 минут — и 93 заявки дня закрылись
    как «не разобрана». Отказ счёта — не попытка заявки; соседние заявки проход доделывает."""
    answers = {'no-money-1': ZaiBalanceError(429, 'Please recharge'), 'broken': RuntimeError('сбой'),
               'no-money-2': ZaiBalanceError(429, 'Please recharge'), 'done': rules.VERDICT_NO_CONTACT}
    leads = [{'lead_id': lead_id, 'attempts': pipeline.MAX_ATTEMPTS - 1} for lead_id in answers]

    def process(_db, lead, *_args):
        answer = answers[lead['lead_id']]
        if isinstance(answer, Exception):
            raise answer
        return answer

    db = mock.Mock()
    db._get_cursor = lambda: contextlib.nullcontext(mock.Mock())
    deps = mock.Mock(lock=lambda: contextlib.nullcontext(True), directory=lambda cursor: {})
    with mock.patch.object(pipeline, 'store') as store, \
            mock.patch.object(pipeline, '_resolve_phones', return_value=({}, leads)), \
            mock.patch.object(pipeline, '_resolver'), \
            mock.patch.object(pipeline, '_process', side_effect=process):
        store.load_settings.return_value = (SETTINGS, {})
        store.leads_to_process.return_value = leads
        out = pipeline.run_day(db, date(2026, 12, 16), do_collect=False, deps=deps)
    # В «ошибки» с последней попыткой ушла только сломанная заявка.
    assert [(call.args[1], call.args[3]) for call in store.save_error.call_args_list] == [('broken', True)]
    tally = out['counts']['analyze']
    assert (tally['done'], tally['failed'], tally['no_money']) == (1, 1, 2)
    assert out['status'] == 'partial'
    assert [item['error'] for item in out['errors'] if item['step'] == 'analyze'] == [
        'на счёте Z.ai кончились деньги, ждут пополнения заявок: 2']


# ── Когда уходит сводка ──────────────────────────────────────────────────────

def test_summary_due_next_day_and_weekend_hold():
    alm = timezone(timedelta(hours=5))
    plain = rules.normalize_settings({'notify': {'send_time': '10:00'}})
    held = rules.normalize_settings({'notify': {'send_time': '09:30', 'weekend_hold': True}})
    friday, saturday, sunday = date(2026, 12, 11), date(2026, 12, 12), date(2026, 12, 13)
    assert notify.summary_due_at(friday, plain) == datetime(2026, 12, 12, 10, 0, tzinfo=alm)
    assert notify.summary_due_at(saturday, plain) == datetime(2026, 12, 13, 10, 0, tzinfo=alm)
    assert notify.summary_due_at(friday, held) == datetime(2026, 12, 14, 9, 30, tzinfo=alm)
    assert notify.summary_due_at(saturday, held) == datetime(2026, 12, 14, 9, 30, tzinfo=alm)
    assert notify.summary_due_at(sunday, held) == datetime(2026, 12, 14, 9, 30, tzinfo=alm)
    assert notify.summary_due_at(date(2026, 12, 14), held) == datetime(2026, 12, 15, 9, 30, tzinfo=alm)
