# -*- coding: utf-8 -*-
"""Полный проход по суткам смены станции не стирает касания, которые знала только старая.

11.12.2026 АТС ОП переехала в облако: копию базы сняли около 00:54, старая станция работала до
03:53, новая приняла первый звонок в 04:20. Ночные касания 00:56–03:46 привёз мост со старой
станции, в новой базе их нет — полный проход по 11.12 (ночной в 01:05 или кнопка «Обновить»)
прежде снёс бы их вместе со всеми сутками.
"""

import unittest
from datetime import date, datetime

from cdr import queries


class RecordingCursor:
    """Курсор, который только запоминает запросы: проверяем, что именно сносится."""

    def __init__(self):
        self.calls = []

    def execute(self, sql, params=None):
        self.calls.append((' '.join(sql.split()), params))


class StationSwitchDayTest(unittest.TestCase):
    def test_ordinary_day_is_replaced_whole(self):
        cursor = RecordingCursor()
        day = date(2026, 12, 10)
        self.assertEqual(queries.replace_day_touches(cursor, day, []), 0)
        self.assertEqual(cursor.calls, [('DELETE FROM cdr_touches WHERE call_day = %s', (day,))])

    def test_switch_day_is_replaced_only_from_the_switch(self):
        """До 04:19 касания не сносятся: присланные новой станцией обновит INSERT … ON CONFLICT,
        а ночные, которых в её базе нет, останутся."""
        cursor = RecordingCursor()
        day = date(2026, 12, 11)
        self.assertEqual(queries.replace_day_touches(cursor, day, []), 0)
        self.assertEqual(cursor.calls, [(
            'DELETE FROM cdr_touches WHERE call_day = %s AND started_at >= %s',
            (day, datetime(2026, 12, 11, 4, 19)),
        )])

    def test_switch_moment_is_the_phones_move_to_the_new_station(self):
        self.assertEqual(queries.STATION_SWITCHES, {date(2026, 12, 11): datetime(2026, 12, 11, 4, 19)})

    def test_full_pass_still_updates_rows_sent_again(self):
        """Касания до смены, которые новая станция прислала заново, обновляются, а не дублируются."""
        import inspect
        source = ' '.join(inspect.getsource(queries.replace_day_touches).split())
        self.assertIn('ON CONFLICT (linkedid, phone) DO UPDATE SET', source)


if __name__ == '__main__':
    unittest.main()
