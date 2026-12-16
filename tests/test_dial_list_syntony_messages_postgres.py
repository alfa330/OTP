# -*- coding: utf-8 -*-
"""Необязательная проверка настоящим SQL: DIAL_LIST_TEST_PORT — порт локального Postgres.

Сообщение водителю о подписании из телефона «Удаленного КЦ» (владелец, 15.12.2026: «надо добавить кнопку отправки
шаблонного сообщения по подписанию, сообщение можно отправить одному водителю всего раз в течении суток»): настройка
номера и шаблона, кому можно писать, «раз в сутки» на водителя — чей бы оператор ни нажал и в базе какого месяца ни
стоял водитель, повтор без ответа Syntony тем же ключом, что видит телефон и журнал. Syntony — подделка без сети.

Окружение — `hosted` из test_dial_list_activation_postgres.py (удалённый КЦ 1954 и его оператор на линии 901). Запуск:

    DIAL_LIST_TEST_PORT=55493 python -m pytest tests/test_dial_list_syntony_messages_postgres.py

Люди, номера и ИИН выдуманы (учебный блок номеров).
"""
import json
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

import test_dial_list_activation_postgres as act  # noqa: E402
from dial_list import service as dial_service  # noqa: E402
from dial_list import syntony_messages as sm  # noqa: E402

pytestmark = act.pytestmark
hosted = act.hosted
RCC, RCC_OWN = act.RCC, act.RCC_OWN
OTHER = 777                         # второй оператор удалённого КЦ
PHONE = '3.22.81'
SENDER = 77005550100
RU, KK = 'podpisanie/ru', 'podpisanie/kk'
# Как настоящий «smz_avr_taxipro_v2/ru» (Syntony, 16.12.2026): параметров нет, текст — в несколько строк.
AVR, AVR_TEXT = 'smz_avr/ru', 'АВР готов к подписанию.\n1. «Через ЭЦП».\n2. «Через eGov».'


class Syntony:
    """Syntony без сети: ответы на отправку — по очереди (ошибка — исключением), иначе «отправлено»."""

    def __init__(self):
        self.on, self.sent, self.answers = True, [], []
        self.scopes = {sm.SCOPE_SEND, sm.SCOPE_TEMPLATES}
        self.down = None

    def configured(self):
        return self.on

    def connection(self):
        if self.down:
            raise self.down
        return {"scopes": self.scopes, "channels": [
            {"phone": str(SENDER), "transport": 'waba_direct', "active": True},
            {"phone": '77005550200', "transport": 'whatsmeow', "active": True},
            {"phone": '77005550300', "transport": 'waba_direct', "active": False}]}

    def templates(self, phone):
        if self.down:
            raise self.down
        rows = [{"name": 'podpisanie', "language": lang, "status": 'APPROVED', "parameterCount": 1, "sendable": True,
                 "bodyText": '{{1}}, подпишите документы в Sapar'} for lang in ('ru', 'kk')]
        rows.append({"name": 'akciya', "language": 'ru', "status": 'APPROVED', "parameterCount": 0, "sendable": False,
                     "unsendableReason": 'marketing_not_allowed', "bodyText": 'Скидка'})
        rows.append({"name": 'smz_avr', "language": 'ru', "status": 'APPROVED', "parameterCount": 0, "sendable": True,
                     "bodyText": AVR_TEXT})
        return [sm.template_row(r) for r in rows] if phone == str(SENDER) else []

    def send_template(self, to, sender, name, language, parameters, key):
        self.sent.append({"to": to, "sender": sender, "template": f'{name}/{language}', "params": parameters, "key": key})
        answer = self.answers.pop(0) if self.answers else {}
        if isinstance(answer, Exception):
            raise answer
        return dict({"message_id": f'm-{len(self.sent)}', "phone": sender, "duplicate": False, "failed": False}, **answer)


@pytest.fixture()
def wa(hosted):
    hosted.syntony = hosted.svc._syntony = Syntony()
    return hosted


def _drivers(env, count=3, period=None, start=0, iin=lambda i: ''):
    rows = [(i + 2, f'Водитель Айбек {i}', f'7700555{i:04d}', f'7700555{i:04d}', iin(i))
            for i in range(start, start + count)]
    env.svc.import_leads(RCC, 1, 'rcc.xlsx', rows, require_iin=False, period=period)


def _setup(env, *templates):
    return env.svc.save_whatsapp(RCC, {"license_id": SENDER, "allowed": [
        {"id": t, "params": ['{first_name}']} for t in (templates or (RU,))]}, changed_by=1)


def _queue(env, user=RCC_OWN):
    state = env.svc.issue_next_portion(user, phone_version=PHONE)
    return {i["full_name"].split()[-1]: i for i in state["portion"]["items"]}


def _second_operator(env):
    env.q("""INSERT INTO users (id, name, login, role, status, department_id, sip_number)
             SELECT %s, 'Второй Оператор', 'second', role, status, department_id, '902' FROM users WHERE id = %s""",
          (OTHER, RCC_OWN))


def _rows(env):
    return env.q("SELECT status, operator_id, template_id, channel, provider_message_id, error, sent_at IS NOT NULL "
                 "FROM dial_list_wa_messages ORDER BY created_at")


def _age(env, hours=0, minutes=0):
    env.q("UPDATE dial_list_wa_messages SET created_at = created_at - make_interval(hours => %s, mins => %s), "
          "sent_at = sent_at - make_interval(hours => %s, mins => %s)", (hours, minutes) * 2)


def test_button_appears_only_after_the_manager_chose_the_number_and_the_template(wa):
    env, svc = wa, wa.svc
    _drivers(env)
    assert "whatsapp" not in svc.get_state(RCC_OWN, phone_version=PHONE)
    page = svc.whatsapp_settings(RCC)
    # Номер по QR шаблонов не умеет, выключенный не отправляет — в выборе только официальный рабочий.
    assert (page["provider"], page["license_id"], page["licenses"], page["templates"], page["error"]) == (
        'syntony', None, [{"id": SENDER, "name": '+7 700 555 01 00', "type": 'waba_direct'}], [], '')
    # Сначала номер — тогда видны его шаблоны; без шаблона кнопки ещё нет.
    page = svc.save_whatsapp(RCC, {"license_id": SENDER, "allowed": []}, changed_by=1)
    assert {t["id"]: t["supported"] for t in page["templates"]} == {RU: True, KK: True, AVR: True, 'akciya/ru': False}
    assert "whatsapp" not in svc.get_state(RCC_OWN, phone_version=PHONE)
    page = _setup(env)
    assert [(t["id"], t["params"]) for t in page["allowed"]] == [(RU, ['{first_name}'])]
    assert svc.get_state(RCC_OWN, phone_version=PHONE)["whatsapp"] == {"enabled": True, "templates": [
        {"id": RU, "title": sm.MESSAGE_TITLE, "text": '[имя водителя], подпишите документы в Sapar'}]}
    # Два языка — оператор выбирает, какой.
    _setup(env, RU, KK)
    assert [t["title"] for t in svc.get_state(RCC_OWN, phone_version=PHONE)["whatsapp"]["templates"]] == [
        'podpisanie · рус.', 'podpisanie · каз.']
    # Выключили — кнопки нет, шаблоны на месте; ключ пропал — тоже нет.
    page = svc.save_whatsapp(RCC, {"license_id": None, "allowed": []}, changed_by=1)
    assert (page["license_id"], len(page["allowed"])) == (None, 2)
    assert "whatsapp" not in svc.get_state(RCC_OWN, phone_version=PHONE)
    _setup(env)
    env.syntony.on = False
    assert "whatsapp" not in svc.get_state(RCC_OWN, phone_version=PHONE)
    assert svc.whatsapp_settings(RCC)["error"] == sm.NOT_CONFIGURED


def test_settings_say_what_is_missing_and_never_save_an_unknown_template(wa):
    env, svc = wa, wa.svc
    env.syntony.scopes = {'iframe:create'}
    assert svc.whatsapp_settings(RCC)["error"] == ('у ключа iCORE нет прав messages:send и templates:read — их включает '
                                                   'Syntony')
    env.syntony.scopes = {sm.SCOPE_SEND, sm.SCOPE_TEMPLATES}
    for payload, words in (
            ({"license_id": SENDER, "allowed": [{"id": 'net/ru', "params": []}]}, 'net/ru'),
            ({"license_id": SENDER, "allowed": [{"id": 'akciya/ru', "params": []}]}, 'akciya'),
            ({"license_id": SENDER, "allowed": [{"id": RU, "params": []}]}, 'заполните все параметры'),
            ({"license_id": SENDER, "allowed": [{"id": RU, "params": ['{phone}']}]}, '{phone}'),
            ({"license_id": SENDER, "allowed": [{"id": RU, "params": ['x' * 201]}]}, 'длиннее'),
            ({"license_id": SENDER, "allowed": [{"id": RU, "params": ['a']}, {"id": RU, "params": ['b']}]}, 'дважды'),
            ({"license_id": 'мусор', "allowed": []}, 'номер отправки')):
        message, status, _ = env.refused(svc.save_whatsapp, RCC, payload, changed_by=1)
        assert status == 400 and words in message, message
    env.syntony.down = sm.SyntonyError('key_expired')
    assert svc.whatsapp_settings(RCC)["error"] == 'срок ключа Syntony вышел'
    assert env.refused(svc.save_whatsapp, RCC, {"license_id": SENDER, "allowed": [{"id": RU, "params": ['a']}]},
                       changed_by=1)[1] == 502
    assert env.one("SELECT wa_channel, wa_templates FROM dial_list_department_settings WHERE department_id = %s",
                   (RCC,)) == ('', [])


def test_one_message_a_day_whoever_presses(wa):
    env, svc = wa, wa.svc
    _drivers(env)
    _second_operator(env)
    _setup(env)
    lead = _queue(env)['0']["lead_id"]
    # Чужому водителю не пишем, шаблон — только из разрешённых.
    assert env.refused(svc.send_whatsapp, OTHER, lead, RU)[1] == 403
    assert env.refused(svc.send_whatsapp, RCC_OWN, lead, KK)[1] == 400
    assert env.refused(svc.send_whatsapp, RCC_OWN, 'мусор', RU)[1] == 404
    assert env.syntony.sent == []

    result = svc.send_whatsapp(RCC_OWN, lead, RU)
    assert (result["sent"], result["lead_id"], result["template_title"]) == (True, lead, sm.MESSAGE_TITLE)
    assert result["message_sent"]["label"].startswith('Отправлено сегодня в ')
    assert '7700555' not in json.dumps(result, ensure_ascii=False)
    sent = env.syntony.sent[0]
    assert (sent["to"], sent["sender"], sent["template"], sent["params"]) == (
        '77005550000', str(SENDER), RU, ['Айбек'])
    assert sent["key"].startswith('icore-sign-') and len(sent["key"]) <= 128
    assert _rows(env) == [('sent', RCC_OWN, RU, str(SENDER), 'm-1', '', True)]

    # Второй раз — отказ со временем; другому водителю — можно.
    message, status, _ = env.refused(svc.send_whatsapp, RCC_OWN, lead, RU)
    assert status == 409 and message.startswith('Отправлено сегодня в ') and 'снова можно завтра' in message
    # Водитель ушёл к другому оператору — предел тот же.
    env.q("UPDATE dial_list_assignments SET operator_id = %s WHERE lead_id = %s", (OTHER, lead))
    assert env.refused(svc.send_whatsapp, OTHER, lead, RU)[1] == 409
    svc.send_whatsapp(RCC_OWN, _queue_lead(env, 1), RU)
    assert len(env.syntony.sent) == 2
    # 23 часа — ещё рано, сутки прошли — можно.
    _age(env, hours=23)
    assert env.refused(svc.send_whatsapp, OTHER, lead, RU)[1] == 409
    _age(env, hours=1, minutes=1)
    assert svc.send_whatsapp(OTHER, lead, RU)["sent"] is True
    assert len({s["key"] for s in env.syntony.sent}) == 3


def _queue_lead(env, n):
    return str(env.one("SELECT id FROM dial_list_leads WHERE phone_norm = %s ORDER BY period DESC LIMIT 1",
                       (f'7700555{n:04d}',))[0])


def test_the_same_driver_in_the_next_month_base_is_the_same_driver(wa):
    env, svc = wa, wa.svc
    base = svc.department_settings(RCC)["_period"]
    other = date(base.year + 1, 1, 1)
    _drivers(env, count=1)
    _drivers(env, count=1, period=other)
    _setup(env)
    svc.send_whatsapp(RCC_OWN, _queue(env)['0']["lead_id"], RU)
    svc.save_department_settings(RCC, {"active_period": other.isoformat()}, changed_by=1)
    env.q("UPDATE dial_list_portions SET closed_at = CURRENT_TIMESTAMP")
    env.q("UPDATE dial_list_assignments SET state = 'done', done_at = CURRENT_TIMESTAMP")
    again = str(env.one("SELECT id FROM dial_list_leads WHERE period = %s", (other,))[0])
    env.q("UPDATE dial_list_assignments SET lead_id = %s, state = 'issued'", (again,))
    message, status, _ = env.refused(svc.send_whatsapp, RCC_OWN, again, RU)
    assert status == 409 and message.startswith('Отправлено сегодня в ')
    assert len(env.syntony.sent) == 1


def test_template_without_parameters(wa):
    """Шаблон об АВР: заполнять в настройках нечего, оператор видит ровно тот текст, что получит водитель."""
    env, svc = wa, wa.svc
    _drivers(env)
    page = svc.save_whatsapp(RCC, {"license_id": SENDER, "allowed": [{"id": AVR, "params": []}]}, changed_by=1)
    assert [(t["id"], t["params"]) for t in page["allowed"]] == [(AVR, [])]
    lead = _queue(env)['0']["lead_id"]
    assert svc.get_state(RCC_OWN, phone_version=PHONE)["whatsapp"]["templates"] == [
        {"id": AVR, "title": sm.MESSAGE_TITLE, "text": AVR_TEXT}]
    assert svc.send_whatsapp(RCC_OWN, lead, AVR)["sent"] is True
    assert [(s["template"], s["params"]) for s in env.syntony.sent] == [(AVR, [])]


def test_signed_driver_gets_no_reminder(wa):
    env, svc = wa, wa.svc
    _drivers(env)
    _setup(env)
    queue = _queue(env)
    env.q("UPDATE dial_list_leads SET signed_at = CURRENT_TIMESTAMP WHERE id = %s", (queue['0']["lead_id"],))
    env.q("UPDATE dial_list_leads SET sign_status = 'processing' WHERE id = %s", (queue['1']["lead_id"],))
    for n in ('0', '1'):
        assert env.refused(svc.send_whatsapp, RCC_OWN, queue[n]["lead_id"], RU)[:2] == (sm.ALREADY_SIGNED, 409)
    env.q("UPDATE dial_list_leads SET phone_norm = 'iin:1' WHERE id = %s", (queue['2']["lead_id"],))
    assert env.refused(svc.send_whatsapp, RCC_OWN, queue['2']["lead_id"], RU)[:2] == (sm.NO_PHONE, 409)
    assert env.syntony.sent == [] and _rows(env) == []


def test_refusal_does_not_spend_the_day(wa):
    env, svc = wa, wa.svc
    _drivers(env)
    _setup(env)
    lead = _queue(env)['0']["lead_id"]
    env.syntony.answers = [sm.SyntonyError('invalid_number'), sm.SyntonyError(sm.OTHER_NUMBER), {"failed": True}]
    assert env.refused(svc.send_whatsapp, RCC_OWN, lead, RU)[:2] == ('У этого номера нет WhatsApp', 502)
    assert env.refused(svc.send_whatsapp, RCC_OWN, lead, RU)[:2] == (
        'Не ушло: у водителя открыт чат на другом нашем номере', 502)
    assert env.refused(svc.send_whatsapp, RCC_OWN, lead, RU)[1] == 502
    assert svc.send_whatsapp(RCC_OWN, lead, RU)["sent"] is True
    assert [(r[0], r[5]) for r in _rows(env)] == [
        ('failed', 'У этого номера нет WhatsApp'),
        ('failed', 'у водителя открыт чат на другом номере, этого шаблона там нет'),
        ('failed', 'WhatsApp не доставил'), ('sent', '')]
    assert len({s["key"] for s in env.syntony.sent}) == 4


def test_no_answer_is_repeated_with_the_same_key(wa):
    env, svc = wa, wa.svc
    _drivers(env)
    _second_operator(env)
    _setup(env, RU, KK)
    lead = _queue(env)['0']["lead_id"]
    lost = sm.SyntonyError('unreachable', unknown=True)
    env.syntony.answers = [lost]
    assert env.refused(svc.send_whatsapp, RCC_OWN, lead, RU)[:2] == (sm.NO_ANSWER, 502)
    assert _rows(env)[0][0] == 'sending'
    # Сразу второй раз — «отправляется»; телефону водитель ещё не «отправлено».
    assert env.refused(svc.send_whatsapp, RCC_OWN, lead, RU)[:2] == (sm.IN_PROGRESS, 409)
    assert all("message_sent" not in i for i in svc.get_state(RCC_OWN, phone_version=PHONE)["portion"]["items"])
    _age(env, minutes=2)
    before = env.one("SELECT created_at FROM dial_list_wa_messages")[0]
    # Тот же ключ: Syntony отвечает дублем — сообщение дошло ещё тогда; строка одна, автор и шаблон прежние.
    env.q("UPDATE dial_list_assignments SET operator_id = %s WHERE lead_id = %s", (OTHER, lead))
    env.syntony.answers = [{"duplicate": True}]
    assert svc.send_whatsapp(OTHER, lead, KK)["sent"] is True
    assert len({s["key"] for s in env.syntony.sent}) == 1
    assert [r[:3] for r in _rows(env)] == [('sent', RCC_OWN, RU)]
    assert env.one("SELECT sent_at FROM dial_list_wa_messages")[0] == before
    assert env.refused(svc.send_whatsapp, OTHER, lead, RU)[1] == 409


def test_lost_request_is_sent_by_the_next_press(wa):
    """Первая попытка до Syntony не дошла: повтор тем же ключом — уже настоящая отправка, и она того, кто нажал."""
    env, svc = wa, wa.svc
    _drivers(env)
    _second_operator(env)
    _setup(env, RU, KK)
    lead = _queue(env)['0']["lead_id"]
    env.syntony.answers = [sm.SyntonyError('unreachable', unknown=True)]
    env.refused(svc.send_whatsapp, RCC_OWN, lead, RU)
    _age(env, hours=3)
    env.q("UPDATE dial_list_assignments SET operator_id = %s WHERE lead_id = %s", (OTHER, lead))
    result = svc.send_whatsapp(OTHER, lead, KK)
    assert [r[:3] for r in _rows(env)] == [('sent', OTHER, KK)]
    # Сутки — от настоящей отправки, а не от первого нажатия.
    assert env.one("SELECT sent_at - created_at > interval '2 hours' FROM dial_list_wa_messages")[0] is True
    assert result["message_sent"]["label"].startswith('Отправлено сегодня в ')


def test_phone_and_journal_see_the_sent_message(wa):
    env, svc = wa, wa.svc
    _drivers(env)
    _setup(env)
    queue = _queue(env)
    lead = queue['0']["lead_id"]
    env.syntony.answers = [{"phone": '77005550200'}]
    label = svc.send_whatsapp(RCC_OWN, lead, RU)["message_sent"]["label"]
    items = {i["lead_id"]: i for i in svc.get_state(RCC_OWN, phone_version=PHONE)["portion"]["items"]}
    assert [k for k, i in items.items() if "message_sent" in i] == [lead]
    assert items[lead]["message_sent"]["label"] == label
    # Идущий звонок и вкладка итогов — тоже.
    attempt = svc.start_call(RCC_OWN, queue['0']["assignment_id"])
    assert svc.get_state(RCC_OWN, phone_version=PHONE)["active_attempt"]["message_sent"]["label"] == label
    env.binotel.live[attempt["general_call_id"]] = {"disposition": 'NOANSWER', "billsec": 0, "waitsec": 25}
    svc.phone_event(RCC_OWN, attempt["attempt_id"], 'ended', by_operator=False, leg_sec=25, talk_detected=False,
                    phone_version=act.GUARDED)
    env.poll_now()
    svc.get_state(RCC_OWN, phone_version=PHONE)
    worked = [i for i in svc.operator_worked(RCC_OWN, phone_version=PHONE)["items"] if i["lead_id"] == lead]
    assert worked and worked[0]["message_sent"]["label"] == label
    # Последним звонил он — писать можно и со вкладки; сутки не вышли — отказ тем же текстом.
    assert env.refused(svc.send_whatsapp, RCC_OWN, lead, RU)[1] == 409
    # Журнал руководителя: кто и когда; номера отправки и водителя в нём нет.
    card = svc.lead_card(lead)
    assert [(m["template_title"], m["status"], m["error"]) for m in card["wa_messages"]] == [('podpisanie', 'sent', '')]
    # Ушло с другого нашего номера (живой диалог) — в журнале отправок записан настоящий.
    assert _rows(env)[0][3] == '77005550200'


def test_tez_departments_still_go_to_chatapp(wa):
    env = wa
    act._enroll_szov(env)
    assert "provider" not in env.svc.whatsapp_settings(act.SZOV)
    assert dial_service.is_autodial(env.svc.department_settings(act.SZOV))
