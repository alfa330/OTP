# -*- coding: utf-8 -*-
"""Оценённый разговор остаётся на шкале своей оценки и после перевода сотрудника.

Владелец 18.12.2026 (imported_call-23569: ИИ оценил звонок по «Поток», днём оператора
перевели в «Основа ОП», «Моя оценка» падала 409): «Звонок должен открыться с тем
направлением, который был, когда звонок оценивался». Шкала оценённого разговора —
направление его последней оценки ИИ (subjects.evaluated_direction), своя шкала звонка
обзвона главнее, а у не оценённого — по сотруднику, как раньше. Одно правило для
карточки, «Моей оценки», «Переоценить», допуска переписки, пакета и SQL списков.
"""
import unittest
from unittest import mock

from call_qa import api, config, subjects


class _Cursor:
    def __init__(self, conn):
        self.conn = conn
        self._row = None

    def execute(self, sql, params=None):
        self.conn.executed.append((sql, params))
        if "FROM ai_evaluation_runs" in sql:
            if isinstance(self.conn.reply, Exception):
                raise self.conn.reply
            self._row = self.conn.reply

    def fetchone(self):
        return self._row

    def close(self):
        pass


class _Conn:
    def __init__(self, reply):
        self.reply = reply
        self.executed = []
        self.closed = False

    def cursor(self):
        return _Cursor(self)

    def close(self):
        self.closed = True


class _PgError(Exception):
    def __init__(self, pgcode):
        super().__init__(pgcode)
        self.pgcode = pgcode


class ScaleRuleTests(unittest.TestCase):
    def test_evaluated_direction_beats_the_current_direction_of_the_employee(self):
        moved = {"kind": config.SUBJECT_IMPORTED_CALL, "direction_id": 73, "evaluated_direction_id": 74}
        self.assertEqual(subjects.scale_direction_id(moved), 74)

    def test_own_scale_of_the_call_beats_the_evaluation(self):
        marked = {"kind": config.SUBJECT_IMPORTED_CALL, "direction_id": 70, "qa_direction_id": 96,
                  "evaluated_direction_id": 70}
        self.assertEqual(subjects.scale_direction_id(marked), 96)

    def test_not_evaluated_subject_keeps_the_old_rule(self):
        fresh = {"kind": config.SUBJECT_IMPORTED_CALL, "direction_id": 73, "evaluated_direction_id": None}
        self.assertEqual(subjects.scale_direction_id(fresh), 73)
        with mock.patch.dict(config.CHAT_CRITERIA_DIRECTION_MAP, {83: 84}, clear=True):
            chat = {"kind": config.SUBJECT_CA_EPISODE, "direction_id": 83}
            self.assertEqual(subjects.scale_direction_id(chat), 84)
            self.assertEqual(subjects.operator_scale_direction_id(chat), 84)

    def test_label_names_the_evaluated_scale_only_after_a_move(self):
        moved = {"kind": config.SUBJECT_IMPORTED_CALL, "direction_id": 73, "direction": "Основа ОП",
                 "evaluated_direction_id": 74, "evaluated_direction": "Поток"}
        self.assertEqual(subjects.scale_direction_name(moved), "Поток")
        same = dict(moved, direction_id=74, direction="Поток")
        self.assertEqual(subjects.scale_direction_name(same), "Поток")
        # ТЭЗ: оценка по «ТП чат» при сотруднике на «ТП линия» — подпись остаётся линией.
        with mock.patch.dict(config.CHAT_CRITERIA_DIRECTION_MAP, {83: 84}, clear=True):
            tez = {"kind": config.SUBJECT_CA_EPISODE, "direction_id": 83, "direction": "ТП линия",
                   "evaluated_direction_id": 84, "evaluated_direction": "ТП чат"}
            self.assertEqual(subjects.scale_direction_name(tez), "ТП линия")
        marked = dict(moved, qa_direction_id=96, qa_direction="Обзвон — подписание АВР")
        self.assertEqual(subjects.scale_direction_name(marked), "Обзвон — подписание АВР")
        self.assertEqual(subjects.scale_direction_name({"kind": "imported_call", "direction": "Основа"}),
                         "Основа")


class EvaluatedDirectionQueryTests(unittest.TestCase):
    def _run(self, reply):
        conn = _Conn(reply)
        with mock.patch.object(subjects.config, "connect_ro", return_value=conn):
            result = subjects.evaluated_direction("imported_call", "23569")
        return result, conn

    def test_latest_succeeded_run_with_existing_direction(self):
        result, conn = self._run((74, "Поток"))
        self.assertEqual(result, (74, "Поток"))
        self.assertTrue(conn.closed)
        sql, params = conn.executed[-1]
        self.assertEqual(params, ("imported_call", 23569))
        for needle in ("JOIN directions d ON d.id = r.direction_id", "r.status = 'succeeded'",
                       "r.run_kind IN ('standard', 'force', 'batch')",
                       "ORDER BY r.created_at DESC, r.id::text DESC"):
            self.assertIn(needle, sql)
        # Направление оценки, которого уже нет в справочнике, не считается: шкала тогда по
        # сотруднику, а не «направление не найдено» при открытии карточки.
        self.assertNotIn("LEFT JOIN directions", sql)

    def test_never_evaluated(self):
        self.assertEqual(self._run(None)[0], (None, None))

    def test_missing_table_means_not_evaluated(self):
        result, conn = self._run(_PgError("42P01"))
        self.assertEqual(result, (None, None))
        self.assertTrue(conn.closed)

    def test_other_database_errors_are_not_swallowed(self):
        # Тихий откат на направление сотрудника вернул бы 409 и «устарела» — пусть видно.
        with self.assertRaises(_PgError):
            self._run(_PgError("57014"))


class LoadTests(unittest.TestCase):
    def test_evaluated_direction_is_attached_to_every_kind_but_journal_calls(self):
        for kind in (config.SUBJECT_IMPORTED_CALL, config.SUBJECT_WZ_EPISODE,
                     config.SUBJECT_C2D_SNAPSHOT, config.SUBJECT_CA_EPISODE):
            with self.subTest(kind=kind):
                loader = mock.Mock(return_value={"kind": kind, "id": 5, "direction_id": 73})
                with mock.patch.dict(subjects._LOADERS, {kind: loader}), \
                        mock.patch.object(subjects, "evaluated_direction",
                                          return_value=(74, "Поток")) as evaluated:
                    subject = subjects.load(kind, 5)
                evaluated.assert_called_once_with(kind, 5)
                self.assertEqual((subject["evaluated_direction_id"], subject["evaluated_direction"]),
                                 (74, "Поток"))
                self.assertEqual(subjects.scale_direction_id(subject), 74)

    def test_journal_call_keeps_its_own_direction(self):
        loader = mock.Mock(return_value={"kind": config.SUBJECT_CALL, "id": 5, "direction_id": 73})
        with mock.patch.dict(subjects._LOADERS, {config.SUBJECT_CALL: loader}), \
                mock.patch.object(subjects, "evaluated_direction") as evaluated:
            subject = subjects.load(config.SUBJECT_CALL, 5)
        evaluated.assert_not_called()
        self.assertNotIn("evaluated_direction_id", subject)


class ChatGateTests(unittest.TestCase):
    """Переписка сотрудника, переведённого из чатового направления в звонковое:
    оценённая — открывается (на проде 18.12 так не открывались 246 карточек), новая — нет."""

    def _wz(self, **over):
        base = {"kind": config.SUBJECT_WZ_EPISODE, "id": 89811, "episode_kind": "dialog",
                "operator_user_id": 7, "operator_share": 1.0, "human_outbound_count": 5,
                "authors": [], "direction_id": 73, "direction": "Основа ОП",
                "eligible_direction_ids": [71]}
        base.update(over)
        return base

    def _c2d(self, **over):
        base = {"kind": config.SUBJECT_C2D_SNAPSHOT, "id": 15795, "source": "chat2desk",
                "operator_user_id": 7, "messages": [{"type": "to_client"}] * 5,
                "direction_id": 70, "direction": "Основа", "eligible_direction_ids": [69]}
        base.update(over)
        return base

    def test_evaluated_episode_of_a_moved_verifier_opens(self):
        self.assertTrue(subjects.eligibility(self._wz(evaluated_direction_id=71))["ok"])

    def test_new_episode_of_a_moved_verifier_is_still_refused(self):
        verdict = subjects.eligibility(self._wz(evaluated_direction_id=None))
        self.assertFalse(verdict["ok"])
        self.assertEqual(verdict["reason"], subjects.REASON_DIRECTION)

    def test_evaluated_chat_of_a_moved_chat_manager_opens(self):
        self.assertTrue(subjects.eligibility(self._c2d(evaluated_direction_id=69))["ok"])
        refused = subjects.eligibility(self._c2d())
        self.assertEqual(refused["reason"], subjects.REASON_DIRECTION)
        self.assertIn("Основа", refused["message"])

    def test_evaluation_on_a_foreign_scale_does_not_open_the_gate(self):
        verdict = subjects.eligibility(self._wz(evaluated_direction_id=74))
        self.assertEqual(verdict["reason"], subjects.REASON_DIRECTION)

    def test_employee_without_direction_but_with_evaluation(self):
        verdict = subjects.eligibility(self._wz(direction_id=None, direction=None, evaluated_direction_id=71))
        self.assertTrue(verdict["ok"])
        verdict = subjects.eligibility(self._wz(direction_id=None, direction=None))
        self.assertEqual(verdict["reason"], subjects.REASON_NO_DIRECTION)


class CardScaleTests(unittest.TestCase):
    def _loaded_scale(self, subject):
        class _Stop(Exception):
            pass

        seen = {}

        def load_direction(direction_id):
            seen["direction_id"] = direction_id
            raise _Stop()

        resolver = mock.Mock(return_value={"duration_ms": 60000, "asm": {"text": "x"}, "lines": [],
                                           "transcript_cache_id": None, "transcript_hash": "h"})
        with mock.patch.object(api.subjects_mod, "load", return_value=subject), \
                mock.patch.object(api.subjects_mod, "require_evaluable"), \
                mock.patch.object(api.subjects_mod, "require_recording_length"), \
                mock.patch.dict(api._SOURCE_RESOLVERS, {config.SUBJECT_IMPORTED_CALL: resolver}), \
                mock.patch.object(api.criteria_mod, "load_direction", side_effect=load_direction):
            with self.assertRaises(_Stop):
                api._evaluate_and_cache(23569, "m", False, subject_kind=config.SUBJECT_IMPORTED_CALL)
        return seen["direction_id"]

    def test_card_of_a_moved_employee_opens_on_the_evaluated_scale(self):
        subject = {"kind": config.SUBJECT_IMPORTED_CALL, "id": 23569, "direction_id": 73,
                   "evaluated_direction_id": 74, "audio_path": "b/x.mp3"}
        self.assertEqual(self._loaded_scale(subject), 74)

    def test_own_scale_of_the_call_still_wins(self):
        subject = {"kind": config.SUBJECT_IMPORTED_CALL, "id": 5, "direction_id": 70,
                   "qa_direction_id": 90, "evaluated_direction_id": 70, "audio_path": "b/x.mp3"}
        self.assertEqual(self._loaded_scale(subject), 90)

    def test_fresh_card_is_labelled_by_the_scale_rule(self):
        import inspect
        source = inspect.getsource(api._evaluate_and_cache)
        self.assertIn('"direction": subjects_mod.scale_direction_name(subject)', source)


class BatchScaleTests(unittest.TestCase):
    """Пакетный прогон выбирает шкалу тем же правилом, что карточка."""

    def _scale_of(self, subject, evaluated):
        import tempfile
        from call_qa import batch_eval

        class _Stop(Exception):
            pass

        seen = {}

        def get_dir(direction_id):
            seen["direction_id"] = direction_id
            raise _Stop()

        transcripts = {batch_eval._subject_key(subject): {"asm": {"text": "x"}}}
        with tempfile.TemporaryDirectory() as workdir, \
                mock.patch.object(batch_eval.subjects_mod, "evaluated_direction",
                                  return_value=evaluated) as lookup:
            with self.assertRaises(_Stop):
                batch_eval.submit_batch([subject], transcripts, workdir, get_dir)
        return seen["direction_id"], lookup

    def test_evaluated_episode_of_a_moved_verifier_keeps_its_scale(self):
        episode = {"id": 89811, "subject_kind": config.SUBJECT_WZ_EPISODE, "direction_id": 73,
                   "direction": "Основа ОП", "operator": "—", "datetime": None}
        direction_id, lookup = self._scale_of(episode, (71, "Верификатор"))
        self.assertEqual(direction_id, 71)
        lookup.assert_called_once_with(config.SUBJECT_WZ_EPISODE, 89811)

    def test_not_evaluated_episode_goes_by_the_employee(self):
        episode = {"id": 5, "subject_kind": config.SUBJECT_WZ_EPISODE, "direction_id": 71,
                   "direction": "Верификатор", "operator": "—", "datetime": None}
        self.assertEqual(self._scale_of(episode, (None, None))[0], 71)

    def test_journal_call_does_not_look_for_an_evaluation(self):
        call = {"id": 5, "direction_id": 70, "direction": "Основа", "operator": "—", "datetime": None}
        direction_id, lookup = self._scale_of(call, (74, "Поток"))
        self.assertEqual(direction_id, 70)
        lookup.assert_not_called()


class ListSqlTests(unittest.TestCase):
    """SQL списков (фильтр «Направление», подпись строки, «устарела» в очереди) — то же
    правило. На данных прода 18.12 (только чтение) поменялись ровно 915 строк
    переведённых сотрудников, у переписки ТЭЗ и звонков журнала — ни одной."""

    def test_scale_order_is_own_scale_then_moved_evaluation_then_employee(self):
        sql = api._SUBJECT_SCALE_DIRECTION
        self.assertTrue(sql.startswith("COALESCE(ic.qa_direction_id, (CASE WHEN "))
        self.assertLess(sql.index(api._SUBJECT_MOVED_DIRECTION), sql.index(" c.direction_id, ue.direction_id"))
        self.assertIn(api._SUBJECT_MOVED_DIRECTION, api._SUBJECT_DIRECTION_NAME)
        self.assertTrue(api._SUBJECT_DIRECTION_NAME.startswith("COALESCE(dq.name, "))
        self.assertTrue(api._SUBJECT_DIRECTION_NAME.endswith(", d.name)"))

    def test_evaluation_is_taken_only_when_it_moved_away_from_the_employee(self):
        moved = api._SUBJECT_MOVED_DIRECTION
        self.assertIn(f"{api._SUBJECT_EVALUATED_DIRECTION} IS DISTINCT FROM", moved)
        self.assertIn("rc.subject_kind <> 'call'", api._SUBJECT_EVALUATED_DIRECTION)
        self.assertIn("jsonb_typeof(rc.payload->'direction_id') = 'number'", api._SUBJECT_EVALUATED_DIRECTION)

    def test_chat_map_in_sql(self):
        with mock.patch.dict(config.CHAT_CRITERIA_DIRECTION_MAP, {83: 84}, clear=True):
            sql = api._chat_map_sql("X")
        self.assertEqual(sql, "(CASE WHEN rc.subject_kind IN ('wz_episode', 'c2d_snapshot', 'ca_episode')"
                              " THEN (CASE X WHEN 83 THEN 84 ELSE X END) ELSE X END)")
        with mock.patch.dict(config.CHAT_CRITERIA_DIRECTION_MAP, {}, clear=True):
            self.assertEqual(api._chat_map_sql("X"), "X")

    def test_subject_join_stays_free_of_the_payload(self):
        # _SUBJECT_JOIN стоит и над разборами (rc — подзапрос без payload).
        self.assertNotIn("payload", api._SUBJECT_JOIN)


if __name__ == "__main__":
    unittest.main()
