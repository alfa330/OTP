# -*- coding: utf-8 -*-
"""«Аналитика» в «Чатах Syntony» (IC-3, 02.12.2026): показатели менеджеров ОП по переписке Syntony.

Что закреплено:
  * правила «Аналитики» «Чатов ОП»: «Диалоги» — чат × день, где сотрудник писал; «Сообщения» — его
    ответы; время ответа — одно значение на чат за период, засчитано ответившему; ответ без автора
    закрывает ожидание, но никому не засчитан;
  * ИИ Syntony — решения владельца 26.11.2026 по «Табло ОП · Чат»: ответ ИИ закрывает ожидание и
    ничей, передача человеку открывает ожидание заново с момента передачи, «передаю оператору» ИИ
    после передачи ожидание не закрывает, новый диалог водителя ИИ ведёт заново;
  * люди — по ФИО (сопоставление табло) среди операторов ОП, сначала работающие; не сопоставился —
    своя строка «без привязки»;
  * «Отработанные часы» — «Учёт часов» за те же сутки; «Чаты/час» в итоге — только по тем, у кого
    часы есть;
  * период не раньше первых полных суток данных Syntony;
  * ручка — под тем же гардом, что «Аналитика» «Чатов ОП», на номерах «Табло ОП · Чат».
Люди и номера выдуманы.
"""

import re
import unittest
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from syntony_chats import op_analytics as A
from tests import source_cache
from tests.test_szov_wallboard import _load_names

ALMATY = ZoneInfo('Asia/Almaty')
BOT_SOURCE = source_cache.monolith_flat_path().read_text(encoding='utf-8-sig')
CH = 'channel-op-1'


def at(day, hh, mm=0, ss=0):
    return datetime(2026, 11, day, hh, mm, ss, tzinfo=ALMATY)


def ev(kind, moment, author=None, chat='c1', conversation='d1', channel=CH, ident=''):
    return A.Event(chat=(channel, chat), at=moment, kind=kind, author=author, conversation=conversation,
                   id=ident or '%s-%s-%s' % (kind, chat, moment.isoformat()))


NAMES = {11: 'Сейтова Дана', 12: 'Ахметов Ерлан', 13: 'Ким Алия'}


def simple_resolve(author):
    return {'Сейтова Дана': 11, 'Дана Сейтова': 11, 'Ахметов Ерлан': 12, 'Ким Алия': 13}.get(author)


class ComputeTests(unittest.TestCase):
    def test_first_reply_dialogs_and_messages(self):
        rows = A.compute([
            ev(A.CLIENT, at(20, 10, 0)),
            ev(A.CLIENT, at(20, 10, 1)),
            ev(A.HUMAN, at(20, 10, 3), 'Сейтова Дана'),
            ev(A.HUMAN, at(20, 10, 4), 'Сейтова Дана'),
            ev(A.CLIENT, at(20, 10, 10)),
            ev(A.HUMAN, at(20, 10, 12), 'Ахметов Ерлан'),
        ], simple_resolve)
        dana, erlan = rows[('u', 11)], rows[('u', 12)]
        self.assertEqual(dana.messages, 2)
        self.assertEqual(len(dana.dialogs), 1)
        # Одно значение на чат: от ПЕРВОГО сообщения клиента до первого ответа — 3 минуты.
        self.assertEqual(dana.responses, [180.0])
        # Второй ответивший в том же чате — диалог и сообщение, но не первый ответ.
        self.assertEqual(erlan.messages, 1)
        self.assertEqual(len(erlan.dialogs), 1)
        self.assertEqual(erlan.responses, [])
        self.assertEqual(dana.last_at, at(20, 10, 4))

    def test_chat_on_two_days_is_two_dialogs_but_one_first_reply(self):
        rows = A.compute([
            ev(A.CLIENT, at(20, 23, 50)),
            ev(A.HUMAN, at(20, 23, 55), 'Ким Алия'),
            ev(A.CLIENT, at(21, 9, 0)),
            ev(A.HUMAN, at(21, 9, 30), 'Ким Алия'),
        ], simple_resolve)
        alia = rows[('u', 13)]
        self.assertEqual(len(alia.dialogs), 2)
        self.assertEqual(alia.messages, 2)
        self.assertEqual(alia.responses, [300.0])

    def test_day_is_almaty_not_utc(self):
        # 00:30 Алматы — это 19:30 UTC прошлого дня: диалог — сутки Алматы.
        moment = datetime(2026, 11, 20, 19, 30, tzinfo=timezone.utc)
        rows = A.compute([ev(A.CLIENT, moment - timedelta(minutes=1)),
                          ev(A.HUMAN, moment, 'Ким Алия')], simple_resolve)
        self.assertEqual({day for _chat, day in rows[('u', 13)].dialogs}, {date(2026, 11, 21)})

    def test_ai_reply_closes_waiting_and_is_nobodys(self):
        rows = A.compute([
            ev(A.CLIENT, at(20, 10, 0)),
            ev(A.AI, at(20, 10, 0, 5)),
            # Сотрудник вмешался без передачи: клиенту уже ответил ИИ — не первый ответ.
            ev(A.HUMAN, at(20, 10, 20), 'Сейтова Дана'),
            # Клиент снова написал — ждёт ответа с этой реплики.
            ev(A.CLIENT, at(20, 11, 0)),
            ev(A.HUMAN, at(20, 11, 2), 'Ахметов Ерлан'),
        ], simple_resolve)
        self.assertEqual(rows[('u', 11)].responses, [])
        self.assertEqual(rows[('u', 12)].responses, [120.0])
        self.assertEqual(rows[('u', 11)].messages, 1)

    def test_handoff_starts_waiting_and_ai_after_it_does_not_close(self):
        rows = A.compute([
            ev(A.CLIENT, at(20, 10, 0)),
            ev(A.AI, at(20, 10, 0, 5)),
            ev(A.CLIENT, at(20, 10, 3)),
            ev(A.AI, at(20, 10, 3, 5)),
            ev(A.HANDOFF, at(20, 10, 5)),
            # «Передаю оператору» в ту же секунду, что передача, — не ответ.
            ev(A.AI, at(20, 10, 5)),
            ev(A.HUMAN, at(20, 10, 9), 'Сейтова Дана'),
        ], simple_resolve)
        self.assertEqual(rows[('u', 11)].responses, [240.0])

    def test_new_conversation_ai_leads_again(self):
        rows = A.compute([
            ev(A.CLIENT, at(20, 10, 0), conversation='d1'),
            ev(A.HANDOFF, at(20, 10, 1), conversation='d1'),
            # Диалог закрыли без ответа; водитель написал снова — новый диалог, его ведёт ИИ.
            ev(A.CLIENT, at(20, 12, 0), conversation='d2'),
            ev(A.AI, at(20, 12, 0, 5), conversation='d2'),
            ev(A.HUMAN, at(20, 12, 30), 'Ким Алия', conversation='d2'),
        ], simple_resolve)
        self.assertEqual(rows[('u', 13)].responses, [])

    def test_reply_without_author_closes_waiting_for_nobody(self):
        rows = A.compute([
            ev(A.CLIENT, at(20, 10, 0)),
            ev(A.HUMAN, at(20, 10, 1), None),
            ev(A.CLIENT, at(20, 10, 5)),
            ev(A.HUMAN, at(20, 10, 6), 'Ким Алия'),
        ], simple_resolve)
        # Ответ без имени — строкой не стал, и первый ответ чата уже никому не засчитан.
        self.assertEqual(set(rows), {('u', 13)})
        self.assertEqual(rows[('u', 13)].responses, [])
        self.assertEqual(rows[('u', 13)].messages, 1)

    def test_outreach_before_client_is_not_a_reply(self):
        rows = A.compute([
            ev(A.HUMAN, at(20, 9, 0), 'Ким Алия'),
            ev(A.CLIENT, at(20, 9, 30)),
            ev(A.HUMAN, at(20, 9, 31), 'Ким Алия'),
        ], simple_resolve)
        self.assertEqual(rows[('u', 13)].responses, [60.0])
        self.assertEqual(rows[('u', 13)].messages, 2)

    def test_same_moment_client_before_reply(self):
        moment = at(20, 10, 0)
        rows = A.compute([ev(A.HUMAN, moment, 'Ким Алия'), ev(A.CLIENT, moment)], simple_resolve)
        self.assertEqual(rows[('u', 13)].responses, [0.0])

    def test_spellings_of_one_person_merge_and_strangers_stay_by_name(self):
        rows = A.compute([
            ev(A.CLIENT, at(20, 10, 0), chat='c1'),
            ev(A.HUMAN, at(20, 10, 1), 'Сейтова Дана', chat='c1'),
            ev(A.CLIENT, at(20, 11, 0), chat='c2'),
            ev(A.HUMAN, at(20, 11, 2), 'Дана Сейтова', chat='c2'),
            ev(A.CLIENT, at(20, 12, 0), chat='c3'),
            ev(A.HUMAN, at(20, 12, 1), 'Оператор Чужой', chat='c3'),
        ], simple_resolve)
        self.assertEqual(set(rows), {('u', 11), ('a', 'Оператор Чужой')})
        dana = rows[('u', 11)]
        self.assertEqual((dana.messages, len(dana.dialogs), sorted(dana.responses)), (2, 2, [60.0, 120.0]))
        # В выгрузку — последнее написание из Syntony.
        self.assertEqual(dana.author, 'Дана Сейтова')

    def test_chats_are_per_channel(self):
        rows = A.compute([
            ev(A.CLIENT, at(20, 10, 0), channel='n1'),
            ev(A.HUMAN, at(20, 10, 1), 'Ким Алия', channel='n1'),
            ev(A.CLIENT, at(20, 10, 0), channel='n2'),
            ev(A.HUMAN, at(20, 10, 2), 'Ким Алия', channel='n2'),
        ], simple_resolve)
        self.assertEqual(len(rows[('u', 13)].dialogs), 2)
        self.assertEqual(sorted(rows[('u', 13)].responses), [60.0, 120.0])


class SummaryTests(unittest.TestCase):
    def test_response_stats_median_like_percentile_cont(self):
        self.assertEqual(A.response_stats([]), (0, None, None))
        self.assertEqual(A.response_stats([10, 20, 60, 70]), (4, 40.0, 40.0))

    def test_chats_per_hour_only_where_hours_exist(self):
        total = A.summarize([
            {'dialogs': 30, 'messages': 90, 'responses': [60.0], 'hours': 10.0},
            # Часов в «Учёте часов» нет — его диалоги в «Чаты/час» итога не идут.
            {'dialogs': 50, 'messages': 70, 'responses': [120.0], 'hours': 0.0},
            {'dialogs': 4, 'messages': 4, 'responses': [], 'hours': None},
        ])
        self.assertEqual(total['chats'], 84)
        self.assertEqual(total['messages'], 164)
        self.assertEqual(total['managers'], 3)
        self.assertEqual(total['answered_chats'], 2)
        self.assertEqual(total['avg_response_secs'], 90.0)
        self.assertEqual(total['worked_hours'], 10.0)
        self.assertEqual(total['chats_per_hour'], 3.0)

    def test_no_hours_at_all(self):
        # «Без привязки»: часов нет вовсе — прочерк.
        total = A.summarize([{'dialogs': 3, 'messages': 3, 'responses': [], 'hours': None}])
        self.assertIsNone(total['worked_hours'])
        self.assertIsNone(total['chats_per_hour'])
        # Сопоставлен, а в «Учёте часов» ноль — ноль, но «Чаты/час» не посчитать.
        zero = A.summarize([{'dialogs': 3, 'messages': 3, 'responses': [], 'hours': 0.0},
                            {'dialogs': 2, 'messages': 2, 'responses': [], 'hours': None}])
        self.assertEqual(zero['worked_hours'], 0.0)
        self.assertIsNone(zero['chats_per_hour'])
        self.assertIsNone(A.chats_per_hour(5, 0))
        self.assertEqual(A.chats_per_hour(9, 4.5), 2.0)


class PeriodTests(unittest.TestCase):
    EARLIEST = datetime(2026, 11, 16, 19, 5, tzinfo=timezone.utc)  # 17.11 00:05 Алматы

    def test_first_covered_day(self):
        self.assertEqual(A.first_covered_day(self.EARLIEST), date(2026, 11, 17))
        # Чистка за 30 дней срезала начало суток — первые полные сутки следующие.
        late = datetime(2026, 11, 17, 9, 0, tzinfo=ALMATY)
        self.assertEqual(A.first_covered_day(late), date(2026, 11, 18))
        self.assertIsNone(A.first_covered_day(None))

    def test_period_defaults_and_clamp(self):
        today = date(2026, 12, 2)
        first, last, start, end, clamped = A.period(None, None, today=today, earliest=self.EARLIEST)
        self.assertEqual((first, last, clamped), (date(2026, 11, 17), today, False))
        self.assertEqual(start, datetime(2026, 11, 17, tzinfo=ALMATY))
        self.assertEqual(end, datetime(2026, 12, 3, tzinfo=ALMATY))
        first, last, _start, _end, clamped = A.period(date(2026, 11, 3), date(2026, 12, 2),
                                                      today=today, earliest=self.EARLIEST)
        self.assertEqual((first, last, clamped), (date(2026, 11, 17), date(2026, 12, 2), True))
        # Будущее — по сегодня.
        self.assertEqual(A.period(date(2026, 12, 1), date(2026, 12, 9), today=today,
                                  earliest=self.EARLIEST)[1], today)

    def test_period_not_before_op_moved_to_syntony(self):
        # В базе сеть есть с 10.11, а переписка ОП в Syntony — с 17.11 (до того — Wazzup).
        earliest = datetime(2026, 11, 10, tzinfo=ALMATY)
        first, _last, _start, _end, clamped = A.period(None, None, today=date(2026, 12, 2), earliest=earliest,
                                                       not_before=date(2026, 11, 17))
        self.assertEqual((first, clamped), (date(2026, 11, 17), False))
        first, _last, _start, _end, clamped = A.period(date(2026, 11, 12), date(2026, 11, 20),
                                                       today=date(2026, 12, 2), earliest=earliest,
                                                       not_before=date(2026, 11, 17))
        self.assertEqual((first, clamped), (date(2026, 11, 17), True))
        self.assertEqual(A.data_start(earliest, date(2026, 11, 17)), date(2026, 11, 17))
        self.assertEqual(A.data_start(earliest), date(2026, 11, 10))
        self.assertIsNone(A.data_start(None, date(2026, 11, 17)))

    def test_period_before_data_or_without_data(self):
        today = date(2026, 12, 2)
        self.assertIsNone(A.period(date(2026, 11, 1), date(2026, 11, 10), today=today, earliest=self.EARLIEST))
        self.assertIsNone(A.period(None, None, today=today, earliest=None))


class ResolverTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ns = _load_names(BOT_SOURCE, {
            '_op_chat_syntony_matcher', '_status_import_operator_name_variants',
            '_status_import_resolve_operator_matches', '_status_import_normalize_operator_name',
            '_status_import_dedupe_operator_infos', '_operator_name_strip_vendor_mark',
            'OPERATOR_NAME_VENDOR_MARK_RE', '_KZ_TO_RU_FOLD',
        }, {'re': re}, label='<op-analytics-resolver>')

    def test_working_operator_wins_over_fired_namesake(self):
        people = {
            21: {'name': 'Ким Алия', 'working': True, 'direction_id': 71, 'direction_name': 'Верификатор'},
            22: {'name': 'Ким Алия', 'working': False, 'direction_id': 73, 'direction_name': 'Основа ОП'},
            23: {'name': 'Тлеуқабыл Әсем Маратқызы', 'working': False, 'direction_id': 71,
                 'direction_name': 'Верификатор'},
        }
        resolve = A.make_resolver(people, self.ns['_op_chat_syntony_matcher'])
        self.assertEqual(resolve('Ким Алия'), 21)
        # Уволенная — тоже её ответы: за прошлые дни строка должна быть её, а не «без привязки».
        self.assertEqual(resolve('Тлеукабыл Асем'), 23)
        self.assertIsNone(resolve('Совсем Другой'))
        self.assertIsNone(resolve(None))


class ReportTests(unittest.TestCase):
    """Ответ ручки: строки, группы «Чатов ОП» (названные — всегда) и итог."""

    @classmethod
    def setUpClass(cls):
        class _Db:
            WAZZUP_ANALYTICS_DIRECTIONS = (
                {'direction_id': 71, 'key': 'verifier', 'label': 'Верификаторы'},
                {'direction_id': 74, 'key': 'potok', 'label': 'Поток'},
            )
        cls.ns = _load_names(BOT_SOURCE, {
            '_wazzup_group_meta', '_wazzup_group_key', '_wazzup_group_label', '_wazzup_direction_groups',
            'WAZZUP_UNLINKED_GROUP_KEY', 'WAZZUP_UNLINKED_GROUP_LABEL',
        }, {'db': _Db()}, label='<op-analytics-groups>')

    def report(self, rows, people, hours):
        return A.report(rows, people, hours, group_key=self.ns['_wazzup_group_key'],
                        group_label=self.ns['_wazzup_group_label'],
                        direction_groups=self.ns['_wazzup_direction_groups'])

    def test_rows_groups_and_totals(self):
        rows = A.compute([
            ev(A.CLIENT, at(20, 10, 0), chat='c1'), ev(A.HUMAN, at(20, 10, 2), 'Сейтова Дана', chat='c1'),
            ev(A.CLIENT, at(20, 11, 0), chat='c2'), ev(A.HUMAN, at(20, 11, 4), 'Сейтова Дана', chat='c2'),
            ev(A.CLIENT, at(20, 12, 0), chat='c3'), ev(A.HUMAN, at(20, 12, 1), 'Ахметов Ерлан', chat='c3'),
            ev(A.CLIENT, at(20, 13, 0), chat='c4'), ev(A.HUMAN, at(20, 13, 3), 'Оператор Чужой', chat='c4'),
        ], simple_resolve)
        people = {
            11: {'name': 'Сейтова Дана', 'working': True, 'direction_id': 71, 'direction_name': 'Верификатор'},
            12: {'name': 'Ахметов Ерлан', 'working': True, 'direction_id': 73, 'direction_name': 'Основа ОП'},
        }
        items, summary, groups = self.report(rows, people, {11: 4.0})
        # По диалогам, при равенстве — по сообщениям и имени.
        self.assertEqual([item['key'] for item in items], ['u:11', 'u:12', 'a:Оператор Чужой'])
        dana = items[0]
        self.assertEqual((dana['dialogs'], dana['answeredChats'], dana['avgResponseSecs']), (2, 2, 180.0))
        self.assertEqual((dana['workedHours'], dana['chatsPerHour'], dana['group']), (4.0, 0.5, 'verifier'))
        self.assertEqual(dana['lastMessageAt'], '2026-11-20T11:04:00+05:00')
        stranger = items[2]
        self.assertEqual((stranger['linked'], stranger['workedHours'], stranger['group'], stranger['groupLabel']),
                         (False, None, 'unlinked', 'Без привязки'))
        # Сопоставлен, а часов в «Учёте часов» нет — ноль, «Чаты/час» не посчитать.
        self.assertEqual((items[1]['workedHours'], items[1]['chatsPerHour'], items[1]['group']), (0.0, None, 'dir73'))
        # Группы — как в «Чатах ОП»: «Поток» есть и пустой, «Без привязки» — последней.
        self.assertEqual([group['key'] for group in groups], ['verifier', 'potok', 'dir73', 'unlinked'])
        by_key = {group['key']: group for group in groups}
        self.assertEqual((by_key['potok']['chats'], by_key['potok']['workedHours']), (0, None))
        self.assertEqual((by_key['verifier']['workedHours'], by_key['verifier']['chatsPerHour']), (4.0, 0.5))
        self.assertEqual((by_key['dir73']['workedHours'], by_key['dir73']['chatsPerHour']), (0.0, None))
        self.assertEqual((by_key['unlinked']['workedHours'], by_key['unlinked']['chatsPerHour']), (None, None))
        # Итог: «Чаты/час» — только по тем, у кого есть часы (2 диалога за 4 часа).
        self.assertEqual((summary['chats'], summary['managers'], summary['answeredChats']), (4, 3, 4))
        self.assertEqual((summary['workedHours'], summary['chatsPerHour']), (4.0, 0.5))

    def test_empty_period(self):
        items, summary, groups = self.report({}, {}, {})
        self.assertEqual(items, [])
        self.assertEqual((summary['chats'], summary['workedHours'], summary['chatsPerHour']), (0, None, None))
        self.assertEqual([group['key'] for group in groups], ['verifier', 'potok'])


class AiShareTests(unittest.TestCase):
    """«Кто отвечал клиентам» (IC-374, владелец 14.12.2026): чат × сутки, где писал клиент, по тому,
    кто ему ответил."""

    def test_kind_of_chat_day(self):
        cases = [
            # (ИИ, сотрудник, передача) → вид
            ((3, 0, False), A.AI_ONLY),
            ((2, 1, False), A.AI_AND_HUMAN),        # отвечали вместе, передачи нет
            ((1, 2, True), A.AI_AND_HUMAN),         # ИИ передал — сотрудник ответил
            ((0, 2, True), A.AI_AND_HUMAN),         # передача без реплики ИИ в эти сутки
            ((0, 4, False), A.HUMAN_ONLY),
            ((2, 0, True), A.HANDOFF_UNANSWERED),   # передал, а сотрудник в эти сутки не ответил
            ((0, 0, True), A.HANDOFF_UNANSWERED),
            ((0, 0, False), A.UNANSWERED),
        ]
        for (ai, human, handoff), kind in cases:
            with self.subTest(ai=ai, human=human, handoff=handoff):
                self.assertEqual(A.chat_kind(ai, human, handoff), kind)

    def test_share_counts_only_days_where_client_wrote(self):
        d20, d21 = date(2026, 11, 20), date(2026, 11, 21)
        share = A.ai_share([
            A.ChatDay(chat=(CH, 'c1'), day=d20, client=2, ai=3),
            A.ChatDay(chat=(CH, 'c1'), day=d21, client=1, ai=1, human=2, handoff=True),
            A.ChatDay(chat=(CH, 'c2'), day=d20, client=1, human=1),
            A.ChatDay(chat=(CH, 'c3'), day=d20, client=4, ai=1, handoff=True),
            A.ChatDay(chat=(CH, 'c4'), day=d20, client=1),
            # Рассылка или ответ на вчерашнее: клиент в эти сутки не писал — не в счёт вовсе.
            A.ChatDay(chat=(CH, 'c5'), day=d20, client=0, human=5),
            A.ChatDay(chat=(CH, 'c6'), day=d20, client=0, ai=2),
        ])
        self.assertEqual(share, {
            'chats': 5, 'aiOnly': 1, 'aiAndHuman': 1, 'humanOnly': 1, 'handoffUnanswered': 1, 'unanswered': 1,
            # Ответы — только в тех чатах, где клиент писал: 3 + 1 + 1 от ИИ, 2 + 1 от сотрудников.
            'aiReplies': 5, 'humanReplies': 3,
        })

    def test_days_add_up_to_the_period(self):
        days = [A.ChatDay(chat=(CH, 'c%s' % n), day=date(2026, 11, 20 + n % 3), client=1, ai=n % 2, human=n % 3)
                for n in range(12)]
        whole = A.ai_share(days)
        by_day = [A.ai_share([row for row in days if row.day == day]) for day in sorted({row.day for row in days})]
        for key, value in whole.items():
            self.assertEqual(sum(part[key] for part in by_day), value, key)

    def test_empty(self):
        self.assertEqual(A.ai_share([]), {'chats': 0, 'aiOnly': 0, 'aiAndHuman': 0, 'humanOnly': 0,
                                          'handoffUnanswered': 0, 'unanswered': 0, 'aiReplies': 0,
                                          'humanReplies': 0})
        self.assertEqual(A.AI_SHARE_KINDS, (A.AI_ONLY, A.AI_AND_HUMAN, A.HUMAN_ONLY, A.HANDOFF_UNANSWERED,
                                            A.UNANSWERED))


class WiringTests(unittest.TestCase):
    def route_source(self):
        start = BOT_SOURCE.index("@app.route('/api/syntony/op_analytics'")
        end = BOT_SOURCE.index('\n@app.route(', start + 10)
        return BOT_SOURCE[start:end]

    def test_route_uses_op_chats_analytics_guard_and_wallboard_numbers(self):
        source = self.route_source()
        # Круг — как у «Аналитики» «Чатов ОП» (владелец 02.12.2026).
        self.assertIn('_, err = _verifier_chats_guard()', source)
        self.assertIn('channels=syntony_verifiers.channel_ids()', source)
        self.assertIn('is_test_sql=_op_chat_test_is_test_sql', source)
        self.assertIn('make_resolver(people, _op_chat_syntony_matcher)', source)
        self.assertIn('load_people(cursor, AI_QA_OP_DEPARTMENT_ID)', source)
        self.assertIn('not_before = syntony_verifiers.first_day()', source)
        self.assertIn('direction_groups=_wazzup_direction_groups', source)

    def test_wazzup_analytics_guard_is_the_same(self):
        start = BOT_SOURCE.index("@app.route('/api/wazzup/analytics'")
        end = BOT_SOURCE.index('\n@app.route(', start + 10)
        # «Чаты Тез» (18.12.2026): ручка зовёт гард аккаунта, а он для прежних аккаунтов — тот же
        # _verifier_chats_guard(), не его копия.
        self.assertIn('_, err = _wazzup_full_guard(account)', BOT_SOURCE[start:end])
        guard = BOT_SOURCE[BOT_SOURCE.index('def _wazzup_full_guard('):]
        guard = guard[:guard.index('\ndef ', 10)]
        self.assertIn('return _verifier_chats_guard()', guard)

    def test_hours_come_from_hours_accounting(self):
        self.assertIn('SUM(work_time)', A._HOURS_SQL)
        self.assertIn('FROM daily_hours', A._HOURS_SQL)

    def test_events_exclude_unsent_and_test_numbers(self):
        self.assertIn("m.delete_scope IS DISTINCT FROM 'unsent'", A._EVENTS_SQL)
        self.assertIn('AND NOT {is_test}', A._EVENTS_SQL)
        self.assertIn('c.channel_id = ANY(%(channels)s)', A._EVENTS_SQL)

    def test_ai_share_on_the_same_numbers_and_window(self):
        # «Кто отвечал клиентам» — те же номера, тот же реестр тестовых и то же окно, что у строк.
        source = self.route_source()
        call = source[source.index('load_chat_days('):]
        call = call[:call.index(')\n') + 1]
        self.assertIn('start=window[2], end=window[3]', call)
        self.assertIn('channels=syntony_verifiers.channel_ids()', call)
        self.assertIn('is_test_sql=_op_chat_test_is_test_sql', call)
        self.assertIn('"aiShare": syntony_op_analytics.ai_share(chat_days)', source)
        self.assertIn("m.delete_scope IS DISTINCT FROM 'unsent'", A._CHAT_DAYS_SQL)
        self.assertIn('AND NOT {is_test}', A._CHAT_DAYS_SQL)
        self.assertIn('c.channel_id = ANY(%(channels)s)', A._CHAT_DAYS_SQL)


if __name__ == '__main__':
    unittest.main()
