# -*- coding: utf-8 -*-
"""Склейка строк CDR в касания: ловушки, которые при правке теряются молча.

Здесь закрыты решения, каждое из которых стоило отдельного разбора на живых
данных и каждое из которых ломается БЕЗ ОШИБКИ — просто цифра в отчёте
становится другой:

  * длительность разговора берётся с плеча АГЕНТА, а не очереди: у плеча очереди
    billsec включает ожидание в очереди и завышает разговор на минуты;
  * `ANSWERED` при `billsec = 0` — это не разговор, а повторный набор
    автодозвонщика: соединение было, говорить не начали;
  * внутренний номер оператора живёт в ИМЕНИ ФАЙЛА записи, а не в src/dst — у
    автодозвона (78% трафика) в этих полях его нет вовсе;
  * время касания — начало вызова, а не момент ответа: у входящего через очередь
    между ними медиана 16 секунд, а бывает и 11 минут;
  * первое число в `in-<did>-<клиент>` — НАШ номер, а не клиента.

Сети и базы здесь нет: модуль `cdr.touches` чистый, на вход список словарей.

Номера клиентов — учебные (7XX555XXXX), настоящих в репозитории быть не должно.
Логика сверена с боевым эталоном отдельно: перенос прогонялся на сутках
24.08.2026 против уже собранного файла «Лиды 24.08 + касания ОП.xlsx» — все 1288
касаний эталона воспроизвелись, расхождений по полям ноль. Тот прогон
воспроизводим только при наличии кэша CDR, поэтому здесь он не живёт.
"""

import copy
import random
import unittest
from datetime import datetime, timedelta

from cdr import report, touches as T


def row(**kwargs):
    """Строка CDR со всеми полями, которые отдаёт станция."""
    base = {
        'calldate': '2026-08-24T09:00:00', 'src': '', 'dst': '', 'clid': '',
        'did': '', 'duration': 0, 'billsec': 0, 'disposition': 'NO ANSWER',
        'dcontext': '', 'uniqueid': '1.1', 'linkedid': '1.1',
        'recordingfile': '', 'recording_url': None, 'channel': '', 'dstchannel': '',
    }
    base.update(kwargs)
    return base


class PhoneTests(unittest.TestCase):
    def test_any_national_form_is_one_client(self):
        for value in ('+77015550001', '87015550001', '77015550001', '7015550001',
                      '+7 (701) 555-00-01'):
            self.assertEqual(T.norm_phone(value), '7015550001', value)

    def test_too_short_is_not_a_client(self):
        for value in ('', None, '6650', '3001', '12345'):
            self.assertEqual(T.norm_phone(value), '')


class ParseRowTests(unittest.TestCase):
    """Кто клиент, кто оператор и куда шёл звонок."""

    def test_operator_comes_from_the_recording_name(self):
        """У автодозвона внутреннего номера нет ни в src, ни в dst."""
        parsed = T.parse_row(row(
            src='+77015550001', dst='4242*77015550001',
            recordingfile='out-4242*+77015550001-6650-20260824-090000-1.1.wav'))
        self.assertEqual(parsed, ('7015550001', 'out', '6650'))

    def test_trunk_prefix_is_not_mistaken_for_the_client(self):
        """`out-3322*<клиент>` — 3322 это транк, он идёт слитно через звёздочку."""
        parsed = T.parse_row(row(
            recordingfile='out-3322*+77015550002-6474-20260824-090000-1.1.wav'))
        self.assertEqual(parsed[0], '7015550002')

    def test_incoming_did_is_ours_not_the_clients(self):
        """В `in-<did>-<клиент>` ПЕРВОЕ число — наш номер. Наивный разбор
        записал бы в карточку наш собственный DID."""
        parsed = T.parse_row(row(
            recordingfile='in-77470957683-+77015550003-20260824-090000-1.1.wav'))
        self.assertEqual(parsed, ('7015550003', 'in', None))

    def test_queue_leg_names_the_queue_not_the_agent(self):
        parsed = T.parse_row(row(
            recordingfile='q-3001-+77015550004-20260824-090000-1.1.wav'))
        self.assertEqual(parsed, ('7015550004', 'in', None))

    def test_external_leg_names_the_agent(self):
        parsed = T.parse_row(row(
            recordingfile='external-6651-+77015550005-20260824-090000-1.1.wav'))
        self.assertEqual(parsed, ('7015550005', 'in', '6651'))

    def test_without_a_recording_the_dialled_numbers_are_read(self):
        out = T.parse_row(row(src='6650', dst='3322*77015550006'))
        self.assertEqual(out[:2], ('7015550006', 'out'))
        incoming = T.parse_row(row(src='+77015550007', dst='3001'))
        self.assertEqual(incoming[:2], ('7015550007', 'in'))

    def test_internal_call_is_not_a_touch(self):
        """Сотрудники звонят друг другу — это половина строк CDR, и клиентом там
        никто не является."""
        self.assertIsNone(T.parse_row(row(src='6650', dst='6651',
                                          dstchannel='PJSIP/6651-0001')))


class TalkTimeTests(unittest.TestCase):
    """Самая дорогая ловушка: billsec плеча очереди — не разговор."""

    def _incoming_call(self):
        """Входящий через очередь: две неудачные попытки, ответившее плечо
        очереди с раздутым billsec и настоящее плечо агента."""
        return [
            row(calldate='2026-08-24T10:00:00', src='+77015550010', dst='3001',
                disposition='BUSY', duration=5, billsec=0,
                dstchannel='Local/6651@from-queue-0001;1'),
            row(calldate='2026-08-24T10:00:05', src='+77015550010', dst='3001',
                disposition='BUSY', duration=5, billsec=0,
                dstchannel='Local/6652@from-queue-0002;1'),
            # Плечо очереди: ANSWERED, но billsec = ожидание 180 с + разговор.
            row(calldate='2026-08-24T10:00:00', src='+77015550010', dst='3001',
                disposition='ANSWERED', duration=222, billsec=222,
                dstchannel='Local/6653@from-queue-0003;1'),
            # Плечо самого агента: честные 42 секунды разговора.
            row(calldate='2026-08-24T10:03:00', src='+77015550010', dst='6653',
                disposition='ANSWERED', duration=42, billsec=42,
                dstchannel='PJSIP/6653-0004',
                recordingfile='external-6653-+77015550010-20260824-100300-1.1.wav'),
        ]

    def test_talk_time_comes_from_the_agent_leg(self):
        touch = T.build_touches(self._incoming_call())[0]
        self.assertEqual(touch['talk_seconds'], 42,
                         'взяли billsec плеча очереди — в нём ожидание в очереди')
        self.assertEqual(touch['ext'], '6653')
        self.assertEqual(touch['call_type'], T.TYPE_IN)
        self.assertEqual(touch['result'], T.RESULT_TALK)

    def test_touch_time_is_the_start_not_the_answer(self):
        touch = T.build_touches(self._incoming_call())[0]
        self.assertEqual(touch['started_at'], '2026-08-24 10:00:00')
        self.assertEqual(touch['answered_at'], '2026-08-24 10:03:00',
                         'момент ответа обязан быть виден отдельно от начала')

    def test_all_legs_collapse_into_one_touch(self):
        touches = T.build_touches(self._incoming_call())
        self.assertEqual(len(touches), 1, 'четыре строки CDR — это один звонок')
        self.assertEqual(touches[0]['legs'], 4)

    def test_queue_leg_alone_still_names_the_agent(self):
        """Если плеча агента в CDR не оказалось, оператора всё равно называем —
        но это единственный случай, когда billsec берётся с очереди."""
        legs = [leg for leg in self._incoming_call()
                if 'external-' not in leg['recordingfile']]
        touch = T.build_touches(legs)[0]
        self.assertEqual(touch['ext'], '6653')
        self.assertEqual(touch['talk_seconds'], 222)


class ResultTests(unittest.TestCase):
    def test_answered_with_zero_billsec_is_not_a_conversation(self):
        """Повторный набор автодозвонщика: соединение было, разговора нет."""
        touch = T.build_touches([row(
            calldate='2026-08-24T11:00:00', src='6650', dst='4242*77015550020',
            disposition='ANSWERED', duration=3, billsec=0)])[0]
        self.assertEqual(touch['result'], T.RESULT_DROPPED)
        self.assertEqual(touch['talk_seconds'], 0)

    def test_outgoing_stays_outgoing_even_unanswered(self):
        touch = T.build_touches([row(
            src='6650', dst='4242*77015550021', disposition='NO ANSWER', duration=20)])[0]
        self.assertEqual(touch['call_type'], T.TYPE_OUT)
        self.assertEqual(touch['result'], T.RESULT_NO_ANSWER)

    def test_unanswered_incoming_is_marked_separately(self):
        """«Входящий (не приняли)» — отдельный тип, а не результат: по нему
        считают пропущенные, и смешивать его с исходящими нельзя."""
        touch = T.build_touches([row(
            src='+77015550022', dst='3001', disposition='NO ANSWER', duration=30)])[0]
        self.assertEqual(touch['call_type'], T.TYPE_IN_MISSED)

    def test_busy_is_reported_as_busy(self):
        touch = T.build_touches([row(
            src='6650', dst='4242*77015550023', disposition='BUSY')])[0]
        self.assertEqual(touch['result'], T.RESULT_BUSY)


class GroupingTests(unittest.TestCase):
    def test_two_clients_on_one_linkedid_are_two_touches(self):
        """Перевод звонка: один linkedid, два разных клиента. Это честно два
        касания, поэтому ключ составной."""
        touches = T.build_touches([
            row(linkedid='7.7', src='6650', dst='4242*77015550030'),
            row(linkedid='7.7', src='6650', dst='4242*77015550031'),
        ])
        self.assertEqual(len(touches), 2)
        self.assertEqual({t['phone'] for t in touches},
                         {'7015550030', '7015550031'})

    def test_touches_come_back_in_time_order(self):
        touches = T.build_touches([
            row(linkedid='2.2', calldate='2026-08-24T15:00:00',
                src='6650', dst='4242*77015550041'),
            row(linkedid='1.1', calldate='2026-08-24T09:00:00',
                src='6650', dst='4242*77015550040'),
        ])
        self.assertEqual([t['phone'] for t in touches],
                         ['7015550040', '7015550041'])

    def test_only_requested_phones_are_kept_when_asked(self):
        """Режим, которым офлайн-сборка оставляла касания по лидам amoCRM."""
        rows = [row(linkedid='1.1', src='6650', dst='4242*77015550050'),
                row(linkedid='2.2', src='6650', dst='4242*77015550051')]
        touches = T.build_touches(rows, phones={'7015550050'})
        self.assertEqual([t['phone'] for t in touches], ['7015550050'])


class MidnightTests(unittest.TestCase):
    """Звонок через полночь. Сутки читаются с часовым хвостом, поэтому плечи
    собираются целиком, а лишние сутки отсекает уже портал по началу вызова."""

    def test_legs_across_midnight_stay_one_touch(self):
        touches = T.build_touches([
            row(linkedid='9.9', calldate='2026-08-24T23:59:50',
                src='+77015550060', dst='3001', disposition='BUSY',
                dstchannel='Local/6653@from-queue-0001;1'),
            row(linkedid='9.9', calldate='2026-08-25T00:00:30',
                src='+77015550060', dst='6653', disposition='ANSWERED',
                duration=200, billsec=200, dstchannel='PJSIP/6653-0002',
                recordingfile='external-6653-+77015550060-20260824-235950-9.9.wav'),
        ])
        self.assertEqual(len(touches), 1)
        self.assertEqual(touches[0]['started_at'], '2026-08-24 23:59:50',
                         'касание принадлежит суткам, в которые звонок НАЧАЛСЯ')
        self.assertEqual(touches[0]['talk_seconds'], 200)


class RawLegsTests(unittest.TestCase):
    """С 1.5.0 мост читает сырые плечи из базы станции, а не строку на звонок от
    надстройки. Сверка 22–29.09.2026 (15 834 касания) против боевых касаний из надстройки
    совпала по составу и типам звонков один в один — после правил, закреплённых здесь.
    Каждое ломается без ошибки: просто цифра на табло или сделка в amoCRM становится другой.
    """

    def _autodial(self, client_disposition='NO ANSWER', client_billsec=0, agent_billsec=1):
        """Заявка автообзвона: очередь соединяет оператора (его телефон снимает трубку сам),
        потом станция набирает клиента через транк."""
        return [
            row(calldate='2026-09-29T00:01:36', src='77475555578', dst='7778*77015550090',
                dcontext='outbound-allroutes', channel='Local/3016@ext-to-queue-0005e9af;1',
                dstchannel='PJSIP/+77475555578-0006ce0d', duration=3,
                billsec=client_billsec, disposition=client_disposition,
                uniqueid='9.1', linkedid='9.1',
                recordingfile='out-7778*77015550090-6699-20260929-000138-9.1.wav'),
            row(calldate='2026-09-29T00:01:36', src='7778*77015550090', dst='6699',
                dcontext='from-internal', channel='Local/6699@from-queue-0005e9b0;2',
                dstchannel='PJSIP/6699-0006ce0c', duration=3, billsec=agent_billsec,
                disposition='ANSWERED', uniqueid='9.3', linkedid='9.1'),
        ]

    def test_autodial_answered_only_by_the_agent_is_not_a_conversation(self):
        """Клиент не ответил, а плечо оператора ANSWERED с секундой: это не «Разговор».
        Иначе робот пропущенных принял бы такой перезвон за дозвон и не завёл бы сделку."""
        touch = T.build_touches(self._autodial())[0]
        self.assertEqual(touch['call_type'], T.TYPE_OUT)
        self.assertEqual(touch['result'], T.RESULT_NO_ANSWER)
        self.assertEqual(touch['talk_seconds'], 0)
        self.assertEqual(touch['ext'], '6699')
        self.assertTrue(touch['recording_url'].endswith(
            'out-7778*77015550090-6699-20260929-000138-9.1.wav'),
            'запись — с плеча клиента, у плеча оператора файла нет')

    def test_autodial_talk_is_the_clients_leg(self):
        touch = T.build_touches(self._autodial('ANSWERED', 40, 42))[0]
        self.assertEqual(touch['result'], T.RESULT_TALK)
        self.assertEqual(touch['talk_seconds'], 40, 'разговор — по плечу клиента')

    def test_dialer_service_row_is_not_the_client_answering(self):
        """Congestion/Playback на канале дозвонщика без канала назначения — служебная строка:
        её ANSWERED на две секунды — не ответ клиента (23.09.2026, 1790152281.1154981)."""
        legs = self._autodial(agent_billsec=48)
        legs.append(row(calldate='2026-09-29T00:01:39', src='77475555578', dst='7778*77015550090',
                        dcontext='outbound-allroutes', channel='Local/3016@ext-to-queue-0005e9af;1',
                        dstchannel='', duration=2, billsec=2, disposition='ANSWERED',
                        uniqueid='9.1', linkedid='9.1',
                        recordingfile='out-7778*77015550090-6699-20260929-000138-9.1.wav'))
        touch = T.build_touches(legs)[0]
        self.assertEqual((touch['result'], touch['talk_seconds']), (T.RESULT_NO_ANSWER, 0))

    def test_autodial_answer_moment_is_left_empty(self):
        """На канале дозвонщика CDR отмечает ответ, когда трубку снял оператор — с этой
        секунды набирают клиента. Ответа клиента там нет, и выдумывать его нельзя."""
        touch = T.build_touches(self._autodial('ANSWERED', 40, 42))[0]
        self.assertEqual(touch['answered_at'], '')

    def test_manual_call_answer_moment_is_the_clients(self):
        touch = T.build_touches([row(
            calldate='2026-09-29T10:00:00', src='6650', dst='4242*77015550098',
            channel='PJSIP/6650-0006ce10', dstchannel='PJSIP/+77475555578-0006ce11',
            disposition='ANSWERED', duration=50, billsec=40,
            recordingfile='out-4242*77015550098-6650-20260929-100000-3.1.wav')])[0]
        self.assertEqual(touch['answered_at'], '2026-09-29 10:00:10')
        self.assertEqual(touch['talk_seconds'], 40)

    def test_autodial_talk_without_a_recording_keeps_talk_and_operator(self):
        """Оператора на строке транка называет только имя файла записи. Записи нет — разговор
        и оператор всё равно есть: оператор — тот, кто снял трубку на заявку. Иначе робот
        пропущенных завёл бы сделку клиенту, с которым только что поговорили."""
        legs = [
            row(calldate='2026-09-29T10:00:00', src='77475555578', dst='7778*77015550099',
                dcontext='outbound-allroutes', channel='Local/3016@ext-to-queue-0005f001;1',
                dstchannel='PJSIP/+77475555578-0006d001', duration=45, billsec=40,
                disposition='ANSWERED', uniqueid='2.1', linkedid='2.1'),
            row(calldate='2026-09-29T10:00:00', src='7778*77015550099', dst='6651',
                dcontext='from-internal', channel='Local/6651@from-queue-0005f002;2',
                dstchannel='PJSIP/6651-0006d002', disposition='BUSY',
                uniqueid='2.2', linkedid='2.1'),
            row(calldate='2026-09-29T10:00:00', src='7778*77015550099', dst='6699',
                dcontext='from-internal', channel='Local/6699@from-queue-0005f003;2',
                dstchannel='PJSIP/6699-0006d003', duration=58, billsec=56,
                disposition='ANSWERED', uniqueid='2.3', linkedid='2.1'),
        ]
        touch = T.build_touches(legs)[0]
        self.assertEqual((touch['result'], touch['talk_seconds'], touch['ext']),
                         (T.RESULT_TALK, 40, '6699'))

    def test_callback_order_without_dialing_the_client_is_not_a_talk(self):
        """Заказ перезвона (AGI на канале дозвонщика) взял оператор, но клиента так и не
        набрали: строки к клиенту нет — разговора с ним не было."""
        legs = [
            row(calldate='2026-09-29T11:09:06', src='6229', dst='7778*77015550100',
                dcontext='client-out', channel='Local/3016@ext-to-queue-0005ecb5;1',
                dstchannel='', duration=3, billsec=3, disposition='ANSWERED',
                uniqueid='1.5', linkedid='1.5'),
            row(calldate='2026-09-29T11:09:06', src='+77015550100', dst='6229',
                dcontext='from-internal', channel='Local/6229@from-queue-0005ecb9;2',
                dstchannel='PJSIP/6229-0006d13e', duration=5, billsec=4,
                disposition='ANSWERED', uniqueid='1.6', linkedid='1.5'),
        ]
        touch = T.build_touches(legs)[0]
        self.assertEqual(touch['call_type'], T.TYPE_OUT)
        self.assertEqual((touch['talk_seconds'], touch['result']), (0, T.RESULT_DROPPED))
        self.assertEqual(touch['ext'], '6229')

    def test_callback_order_belongs_to_whom_ordered_it_not_to_a_busy_colleague(self):
        """При равных секундах последним плечом сортируется чужое «Занято»; звонок принадлежит
        тому, кто заказал перезвон (его номер в src строки заказа) — 24.09.2026, 57 звонков."""
        legs = [
            row(calldate='2026-09-24T11:06:12', src='6672', dst='7778*77015550101',
                dcontext='client-out', channel='Local/3016@ext-to-queue-0005ae4c;1',
                dstchannel='', duration=1, billsec=0, disposition='ANSWERED',
                uniqueid='1.7', linkedid='1.7'),
            row(calldate='2026-09-24T11:06:12', src='+77015550101', dst='6723',
                dcontext='from-internal', channel='Local/6723@from-queue-0005ae4d;2',
                dstchannel='PJSIP/6723-00067cab', disposition='BUSY',
                uniqueid='1.8', linkedid='1.7'),
            row(calldate='2026-09-24T11:06:12', src='+77015550101', dst='6672',
                dcontext='from-internal', channel='Local/6672@from-queue-0005ae4f;2',
                dstchannel='PJSIP/6672-00067cac', duration=1, billsec=0,
                disposition='ANSWERED', uniqueid='1.9', linkedid='1.7'),
        ]
        self.assertEqual(T.build_touches(legs)[0]['ext'], '6672')

    def _missed_ring_all(self):
        """Очередь звонит двоим по очереди, оба заняты, клиент кладёт трубку."""
        legs = []
        for index, (at, ext) in enumerate((('10:00:00', '6651'), ('10:00:05', '6652'),
                                           ('10:00:10', '6651'), ('10:00:15', '6652'))):
            legs.append(row(calldate='2026-09-29T' + at, src='+77015550091', dst='3010',
                            dcontext='ext-queues', channel='PJSIP/+77475555578-0006d35f',
                            dstchannel='Local/%s@from-queue-0005ee%02x;1' % (ext, index),
                            duration=5 if index == 0 else 0, disposition='BUSY',
                            uniqueid='8.1', linkedid='8.1', did='7475555578'))
        return legs

    def test_missed_call_has_no_answer_moment(self):
        """На пустом `answered_at` у непринятого держится «принят / потерян» на портале."""
        touch = T.build_touches(self._missed_ring_all())[0]
        self.assertEqual(touch['call_type'], T.TYPE_IN_MISSED)
        self.assertEqual(touch['answered_at'], '')

    def test_missed_call_belongs_to_whom_the_queue_rang_last(self):
        """Иначе потерянный ушёл бы хозяину очереди, а не человеку, и пропал бы сигнал
        «человек без группы сидит в очередях» (разница «Все» и групп на табло)."""
        touch = T.build_touches(self._missed_ring_all())[0]
        self.assertEqual(touch['ext'], '6652')

    def test_call_length_spans_all_legs(self):
        """Каждая попытка очереди — своё плечо в секунды; звонок длиннее любого из них."""
        touch = T.build_touches(self._missed_ring_all())[0]
        self.assertEqual(touch['dial_seconds'], 15)

    def test_dialer_request_nobody_took_is_not_a_call(self):
        """Заявка автообзвона висит в очереди до четверти часа, и в CDR от неё остаются
        только попытки очереди `Local/<ext>@from-queue…;2` — строки самой заявки нет."""
        attempts = [
            row(calldate='2026-09-28T09:49:36', src='+77015550092', dst='6728',
                dcontext='from-internal', channel='Local/6728@from-queue-0005dc4a;2',
                dstchannel='PJSIP/6728-0006ba15', disposition='BUSY',
                uniqueid='7.2', linkedid='7.1'),
            row(calldate='2026-09-28T09:49:37', src='+77015550092', dst='6726',
                dcontext='from-internal', channel='Local/6726@from-queue-0005dc4b;2',
                dstchannel='PJSIP/6726-0006ba16', disposition='BUSY',
                uniqueid='7.3', linkedid='7.1'),
        ]
        self.assertEqual(T.build_touches(attempts), [])
        # Есть строка самого звонка в очереди — это настоящий входящий.
        attempts.append(row(calldate='2026-09-28T09:49:30', src='+77015550092', dst='3034',
                            dcontext='ext-queues', channel='PJSIP/+77475555578-0006ba10',
                            dstchannel='Local/6728@from-queue-0005dc4a;1', disposition='BUSY',
                            uniqueid='7.1', linkedid='7.1', did='7475555578'))
        touches = T.build_touches(attempts)
        self.assertEqual(len(touches), 1)
        self.assertEqual(touches[0]['call_type'], T.TYPE_IN_MISSED)

    def test_dialer_request_somebody_took_stays(self):
        attempts = [row(calldate='2026-09-28T09:49:36', src='+77015550093', dst='6728',
                        dcontext='from-internal', channel='Local/6728@from-queue-0005dc4a;2',
                        dstchannel='PJSIP/6728-0006ba15', disposition='ANSWERED',
                        duration=35, billsec=30, uniqueid='7.2', linkedid='7.1')]
        self.assertEqual(len(T.build_touches(attempts)), 1)

    def test_answer_moment_is_the_start_of_the_leg_plus_its_ringing(self):
        touch = T.build_touches([
            row(calldate='2026-09-29T10:00:00', src='+77015550094', dst='3001',
                disposition='ANSWERED', duration=50, billsec=50,
                dstchannel='Local/6653@from-queue-0001;1', uniqueid='6.1', linkedid='6.1'),
            row(calldate='2026-09-29T10:00:06', src='+77015550094', dst='6653',
                disposition='ANSWERED', duration=44, billsec=40, dstchannel='PJSIP/6653-0002',
                uniqueid='6.2', linkedid='6.1',
                recordingfile='external-6653-+77015550094-20260929-100006-6.2.wav'),
        ])[0]
        self.assertEqual(touch['answered_at'], '2026-09-29 10:00:10')
        self.assertEqual(touch['talk_seconds'], 40)

    def test_recording_comes_from_the_same_operator_on_another_leg(self):
        """Оператор снял трубку и сразу положил (у его плеча billsec 0), разговор взят с
        плеча очереди — а файл лежит на плече оператора."""
        touch = T.build_touches([
            row(calldate='2026-09-29T01:11:23', src='+77015550095', dst='3010',
                disposition='ANSWERED', duration=9, billsec=9,
                dstchannel='Local/6699@from-queue-0005e9cf;1', uniqueid='5.1', linkedid='5.1'),
            row(calldate='2026-09-29T01:11:30', src='+77015550095', dst='6699',
                disposition='ANSWERED', duration=2, billsec=0, dstchannel='PJSIP/6699-0006ce50',
                uniqueid='5.2', linkedid='5.1',
                recordingfile='external-6699-+77015550095-20260929-011130-5.2.wav'),
        ])[0]
        self.assertEqual(touch['ext'], '6699')
        self.assertTrue(touch['recording_url'].endswith(
            'external-6699-+77015550095-20260929-011130-5.2.wav'))

    def test_another_operators_recording_is_never_taken(self):
        touch = T.build_touches([
            row(calldate='2026-09-29T01:11:23', src='+77015550096', dst='3010',
                disposition='ANSWERED', duration=9, billsec=9,
                dstchannel='Local/6699@from-queue-0005e9cf;1', uniqueid='4.1', linkedid='4.1'),
            row(calldate='2026-09-29T01:11:23', src='+77015550096', dst='6700',
                disposition='BUSY', dstchannel='PJSIP/6700-0006ce51',
                uniqueid='4.2', linkedid='4.1',
                recordingfile='external-6700-+77015550096-20260929-011123-4.2.wav'),
        ])[0]
        self.assertEqual(touch['ext'], '6699')
        self.assertEqual(touch['recording_url'], '',
                         'файл 6700 — запись другого оператора, слушать её как этот звонок нельзя')

    def test_one_row_per_call_is_read_as_before(self):
        """Строка на звонок от надстройки (локальная отладка без базы) склеивается как раньше:
        новые правила касаются только многоплечевых звонков."""
        touch = T.build_touches([row(
            calldate='2026-09-29T11:00:00', src='+77015550097', dst='3001',
            disposition='ANSWERED', duration=30, billsec=30,
            dstchannel='Local/6653@from-queue-0001;1')])[0]
        self.assertEqual(touch['answered_at'], '')
        self.assertEqual(touch['dial_seconds'], 30)
        self.assertEqual(touch['ext'], '6653')


class CollapseTests(unittest.TestCase):
    """Мост 1.9.0 сворачивает повторы попыток очереди при чтении (RepeatCollapser). 18.12.2026,
    когда на станцию переехала СЗоВ, сутки выросли с 6 тыс. строк до 83 тыс., и мост упал на
    потолке. Правило свёртки обязано не менять ни одного поля касания — сверено на тех сутках
    (82 944 → 9 648 строк, 3 246 касаний поле в поле); здесь закреплено на учебных номерах."""

    @staticmethod
    def _attempt(at, ext, counter, client='+77015550081', queue='3105', disposition='BUSY',
                 duration=0, linkedid='8.1', recordingfile=''):
        return row(calldate=at, src=client, dst=queue, dcontext='ext-queues',
                   channel='PJSIP/+77475555579-0006d0aa',
                   dstchannel='Local/%s@from-queue-%08x;1' % (ext, counter),
                   disposition=disposition, duration=duration, billsec=duration,
                   uniqueid=linkedid, linkedid=linkedid, did='7475555579',
                   recordingfile=recordingfile)

    def _flood(self):
        rows = []
        # Непринятый: минута в очереди, очередь пробует трёх занятых и одного недоступного.
        for n in range(240):
            ext, disposition = (('974', 'BUSY'), ('977', 'BUSY'), ('997', 'BUSY'),
                                ('1001', 'FAILED'))[n % 4]
            rows.append(self._attempt('2026-12-18T09:%02d:%02d' % (10 + n // 60, n % 60), ext,
                                      0x12000 + n, disposition=disposition, duration=n % 5))
        # Принятый: попытки, затем ответ оператора и его плечо с записью.
        for n in range(60):
            rows.append(self._attempt('2026-12-18T09:20:%02d' % n, ('974', '977')[n % 2],
                                      0x13000 + n, client='+77015550082', linkedid='8.2',
                                      recordingfile='q-3105-+77015550082-20261218-092000-8.2.wav'))
        rows.append(row(calldate='2026-12-18T09:21:00', src='+77015550082', dst='3105',
                        dstchannel='Local/968@from-queue-00013100;1', disposition='ANSWERED',
                        duration=80, billsec=80, uniqueid='8.2', linkedid='8.2', did='7475555579'))
        rows.append(row(calldate='2026-12-18T09:21:00', src='+77015550082', dst='968',
                        channel='Local/968@from-queue-00013100;2', dstchannel='PJSIP/968-00002a00',
                        disposition='ANSWERED', duration=79, billsec=74, uniqueid='8.3',
                        linkedid='8.2',
                        recordingfile='external-968-+77015550082-20261218-092100-8.3.wav'))
        # Заявка автообзвона, которую никто не взял: одни попытки на стороне оператора.
        for n in range(30):
            ext = ('6728', '6726')[n % 2]
            rows.append(row(calldate='2026-12-18T09:30:%02d' % n, src='+77015550083', dst=ext,
                            dcontext='from-internal',
                            channel='Local/%s@from-queue-%08x;2' % (ext, 0x14000 + n),
                            dstchannel='PJSIP/%s-%08x' % (ext, 0x2b00 + n), disposition='BUSY',
                            uniqueid='9.%d' % n, linkedid='9.0'))
        return rows

    def test_touches_do_not_change(self):
        rows = self._flood()
        every = T.build_touches(copy.deepcopy(rows))
        kept = T.collapse_repeats(copy.deepcopy(rows))
        self.assertLess(len(kept), len(rows) // 10)
        self.assertEqual(T.build_touches(kept), every)
        missed = next(t for t in every if t['linkedid'] == '8.1')
        self.assertEqual(missed['legs'], 240, '«Плеч в CDR» — вместе со свёрнутыми')
        self.assertEqual(missed['ext'], '1001', 'кому очередь звонила последним')

    def test_collapsing_twice_changes_nothing(self):
        kept = T.collapse_repeats(copy.deepcopy(self._flood()))
        again = T.collapse_repeats(copy.deepcopy(kept))
        self.assertEqual(len(again), len(kept))
        self.assertEqual(T.build_touches(again), T.build_touches(kept))

    def test_answered_and_dial_prefix_rows_stay(self):
        """По ответившему плечу — разговор и момент ответа; по числу строк с префиксом набора
        выбирается линия заявки автообзвона (learn_prefix_lines)."""
        rows = [row(calldate='2026-12-18T10:00:%02d' % n, src='6650', dst='4242*77015550084',
                    channel='PJSIP/6650-%08x' % n, dstchannel='PJSIP/+77475555578-%08x' % n,
                    disposition='NO ANSWER', uniqueid='3.%d' % n, linkedid='3.1')
                for n in range(5)]
        rows += [self._attempt('2026-12-18T10:01:%02d' % n, '974', 0x15000 + n,
                               disposition='ANSWERED', duration=3, linkedid='3.2')
                 for n in range(5)]
        self.assertEqual(len(T.collapse_repeats(copy.deepcopy(rows))), len(rows))

    def test_random_series_keep_every_field(self):
        """Случайные серии: ничьи по секундам, переход через полночь, записи очереди,
        ответ в середине, разные очереди у одного звонка."""
        rng = random.Random(20261218)
        for case in range(60):
            rows = []
            moment = datetime(2026, 12, 18, 23, 58, 0)
            for call in range(rng.randint(1, 4)):
                linkedid = '%d.%d' % (case, call)
                client = '+770155501%02d' % rng.randint(0, 99)
                for n in range(rng.randint(1, 80)):
                    moment += timedelta(seconds=rng.choice((0, 0, 1, 2, 5)))
                    disposition = rng.choice(('BUSY', 'BUSY', 'FAILED', 'NO ANSWER', 'ANSWERED'))
                    ext = rng.choice(('974', '977', '997', '1001'))
                    recording = rng.choice(('', '', 'q-%s-%s-x-%s.wav' % ('3105', client, linkedid)))
                    duration = rng.randint(0, 40)
                    rows.append(self._attempt(moment.strftime('%Y-%m-%dT%H:%M:%S'), ext,
                                              rng.randint(0, 0xffffff), client=client,
                                              queue=rng.choice(('3105', '3105', '3109')),
                                              disposition=disposition, duration=duration,
                                              linkedid=linkedid, recordingfile=recording))
            every = T.build_touches(copy.deepcopy(rows))
            self.assertEqual(T.build_touches(T.collapse_repeats(copy.deepcopy(rows))), every,
                             'случай %d' % case)


class RecordingTests(unittest.TestCase):
    def test_ready_url_is_preferred(self):
        touch = T.build_touches([row(
            src='6650', dst='4242*77015550070', recording_url='http://rec/a.wav',
            disposition='ANSWERED', billsec=42, duration=50,
            recordingfile='out-4242*+77015550070-6650-20260824-090000-1.1.wav')])[0]
        self.assertEqual(touch['recording_url'], 'http://rec/a.wav')
        self.assertTrue(touch['has_recording'])

    def test_call_without_talk_has_nothing_to_listen_to(self):
        """Файл станция заводит на каждый набор, а звука в нём без разговора нет — 44 байта
        (15.12.2026: 30 из 30). Ссылка остаётся (в «Сделках» по ней считают попытки), но
        записью для прослушивания это не называется — ни в строке, ни в итогах."""
        touch = T.build_touches([row(
            src='6650', dst='4242*77015550074', recording_url='http://rec/empty.wav',
            recordingfile='out-4242*+77015550074-6650-20260824-090000-1.1.wav')])[0]
        self.assertEqual((touch['recording_url'], touch['talk_seconds']), ('http://rec/empty.wav', 0))
        self.assertFalse(touch['has_recording'])
        self.assertFalse(T.has_recording(touch))
        talked = dict(touch, talk_seconds=5, phone='7015550075')
        self.assertTrue(T.has_recording(talked))
        self.assertFalse(T.has_recording(dict(talked, recording_url='')))
        self.assertFalse(T.has_recording({'recording_url': None, 'talk_seconds': None}))
        self.assertEqual(T.summarize([touch, talked])['with_recording'], 1)

    def test_url_is_assembled_from_the_date_when_absent(self):
        touch = T.build_touches([row(
            calldate='2026-08-24T09:00:00', src='6650', dst='4242*77015550071',
            recordingfile='out-4242*+77015550071-6650-20260824-090000-1.1.wav')])[0]
        self.assertEqual(
            touch['recording_url'],
            T.RECORDINGS_BASE + '/2026/08/24/'
            'out-4242*+77015550071-6650-20260824-090000-1.1.wav')

    def test_no_recording_is_stated_honestly(self):
        touch = T.build_touches([row(src='6650', dst='4242*77015550072')])[0]
        self.assertEqual(touch['recording_url'], '')
        self.assertFalse(touch['has_recording'])

    def test_missed_incoming_has_no_recording(self):
        """Плечо оператора, который так и не ответил, станция записывает — но только пока
        звонок соединён, и файл выходит пустым WAV в 44 байта (03.10.2026: все 23 ссылки
        непринятых за день). Ссылка на тишину — шум."""
        touch = T.build_touches([
            row(calldate='2026-10-03T19:00:15', src='+77015550073', dst='3010',
                dcontext='ext-queues', disposition='NO ANSWER', duration=8, billsec=8,
                dstchannel='Local/6669@from-queue-00062972;1', uniqueid='7.1', linkedid='7.1'),
            row(calldate='2026-10-03T19:00:22', src='+77015550073', dst='6669',
                disposition='NO ANSWER', duration=1, dstchannel='PJSIP/6669-00071052',
                channel='Local/6669@from-queue-00062972;2', uniqueid='7.2', linkedid='7.1',
                recordingfile='external-6669-+77015550073-20261003-190022-7.2.wav'),
        ])[0]
        self.assertEqual((touch['call_type'], touch['ext']), (T.TYPE_IN_MISSED, '6669'))
        self.assertEqual(touch['recording_url'], '')
        self.assertFalse(touch['has_recording'])

    def test_answered_incoming_keeps_its_recording(self):
        touch = T.build_touches([
            row(calldate='2026-10-03T19:00:15', src='+77015550074', dst='3010',
                disposition='ANSWERED', duration=40, billsec=40,
                dstchannel='Local/6669@from-queue-00062972;1', uniqueid='8.1', linkedid='8.1'),
            row(calldate='2026-10-03T19:00:22', src='+77015550074', dst='6669',
                disposition='ANSWERED', duration=33, billsec=31, dstchannel='PJSIP/6669-00071052',
                uniqueid='8.2', linkedid='8.1',
                recordingfile='external-6669-+77015550074-20261003-190022-8.2.wav'),
        ])[0]
        self.assertEqual(touch['call_type'], T.TYPE_IN)
        self.assertTrue(touch['recording_url'].endswith(
            'external-6669-+77015550074-20261003-190022-8.2.wav'))


class SummaryTests(unittest.TestCase):
    def test_summary_counts_each_type_separately(self):
        touches = T.build_touches([
            row(linkedid='1.1', src='6650', dst='4242*77015550080',
                disposition='ANSWERED', billsec=10, duration=10),
            row(linkedid='2.2', src='+77015550081', dst='3001',
                disposition='NO ANSWER'),
            row(linkedid='3.3', src='+77015550082', dst='6653',
                disposition='ANSWERED', billsec=30, duration=30,
                dstchannel='PJSIP/6653-0001'),
        ])
        summary = T.summarize(touches)
        self.assertEqual(summary['total'], 3)
        self.assertEqual(summary['talks'], 2)
        self.assertEqual(summary['outgoing'], 1)
        self.assertEqual(summary['incoming'], 1)
        self.assertEqual(summary['incoming_missed'], 1)
        self.assertEqual(summary['talk_seconds'], 40)
        self.assertEqual(summary['phones'], 3)


class DurationLabelTests(unittest.TestCase):
    """Двойник `hms` из tests/cdr_touch_meta.test.mjs.

    Экран и выгрузка показывают одни и те же звонки. Если один напишет «0:42», а
    второй «42 с», человек решит, что перед ним разные цифры, — поэтому набор
    случаев здесь и в mjs-тесте связан. Правя один, правьте второй.
    """

    def test_zero_is_a_dash_not_zero_zero(self):
        for value in (0, None, -5):
            self.assertEqual(report.hms(value), '—', repr(value))

    def test_minutes_and_seconds(self):
        self.assertEqual(report.hms(42), '0:42')
        self.assertEqual(report.hms(60), '1:00')
        self.assertEqual(report.hms(432), '7:12')
        self.assertEqual(report.hms(3599), '59:59')

    def test_hours_appear_from_an_hour(self):
        self.assertEqual(report.hms(3600), '1:00:00')
        self.assertEqual(report.hms(3870), '1:04:30')
        self.assertEqual(report.hms(419947), '116:39:07')


if __name__ == '__main__':
    unittest.main()
