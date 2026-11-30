# -*- coding: utf-8 -*-
"""Оценки ИИ в качестве оператора (SZOV-7, call_qa/ai_journal.py): итоговые вердикты
строки журнала, её реквизиты, причины пропуска и удаления.

Строка ИИ журнала обязана давать ТОТ ЖЕ балл, что карточка ИИ (api._ai_score), и тот
же ключ журнала, что «Моя оценка» человека по этому разговору: иначе качество
оператора разошлось бы с разделом, а оценка человека не вытеснила бы оценку ИИ."""

import sys
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from call_qa import ai_journal  # noqa: E402
from call_qa import human_review  # noqa: E402

# Шкала: два взвешенных критерия, критический, критерий с недочётом и непроверяемый
# (system_api) — все пути вердиктов.
CRITERIA = [
    {"idx": 0, "name": "Приветствие", "weight": 20, "is_critical": False, "deficiency": None},
    {"idx": 1, "name": "Выявление", "weight": 30, "is_critical": False,
     "deficiency": {"weight": 15}},
    {"idx": 2, "name": "Достоверность", "weight": None, "is_critical": True,
     "deficiency": {"weight": 10}},
    {"idx": 3, "name": "Регистрация", "weight": 30, "is_critical": False, "deficiency": None},
    {"idx": 4, "name": "Прощание", "weight": 20, "is_critical": False, "deficiency": None},
]


def card(idx, ai, *, source="transcript", comment="", evidence=""):
    return {"idx": idx, "name": CRITERIA[idx]["name"], "ai": ai, "source": source,
            "comment": comment, "evidence": evidence}


def full_card(overrides=None):
    rows = {0: card(0, "Correct"), 1: card(1, "Correct"), 2: card(2, "Correct"),
            3: card(3, "Pending", source="system_api"), 4: card(4, "Correct")}
    rows.update(overrides or {})
    return [rows[i] for i in range(5)]


class FinalVerdictsTests(unittest.TestCase):
    def test_ai_verdicts_map_to_journal_buttons(self):
        scores, comments = ai_journal.final_verdicts(CRITERIA, full_card(
            {1: card(1, "Deficiency", comment="Не уточнил город"),
               4: card(4, "Incorrect", comment="Не попрощался", evidence="всё, пока")}))
        # «Ожидает» непроверяемого критерия — «Н/П»: и ИИ, и журнал засчитывают его весом.
        self.assertEqual(scores, ["Correct", "Deficiency", "Correct", "N/A", "Incorrect"])
        self.assertEqual(comments[4], "Не попрощался Цитата: «всё, пока»")
        self.assertEqual(comments[1], "Не уточнил город")

    def test_critical_incorrect_is_critical_error(self):
        scores, _ = ai_journal.final_verdicts(CRITERIA, full_card({2: card(2, "Incorrect")}))
        self.assertEqual(scores[2], "Error")
        self.assertEqual(human_review.score_of(CRITERIA, scores), 0)

    def test_transcript_pending_is_incomplete(self):
        self.assertEqual(ai_journal.final_verdicts(CRITERIA, full_card({0: card(0, "Pending")})),
                         (None, "incomplete"))

    def test_changed_scale_is_not_transferred(self):
        renamed = [dict(c) for c in CRITERIA]
        renamed[3] = {**renamed[3], "name": "Регистрация в CRM"}
        self.assertEqual(ai_journal.final_verdicts(renamed, full_card()), (None, "scale_changed"))
        self.assertEqual(ai_journal.final_verdicts(CRITERIA + [{"idx": 5, "name": "Новый"}],
                                                   full_card()), (None, "scale_changed"))
        self.assertEqual(ai_journal.final_verdicts([], []), (None, "scale_changed"))

    def test_moderator_correction_is_the_final_verdict(self):
        scores, comments = ai_journal.final_verdicts(
            CRITERIA, full_card({4: card(4, "Incorrect", comment="Не попрощался")}),
            {4: ("Correct", "Попрощался в конце, ИИ не расслышал"), 2: ("Incorrect", "")})
        self.assertEqual(scores[4], "Correct")
        self.assertEqual(comments[4], "Исправлено проверяющим: Попрощался в конце, ИИ не расслышал")
        # Исправление по критическому — критическая ошибка, как кнопки журнала.
        self.assertEqual(scores[2], "Error")
        self.assertEqual(comments[2], "Исправлено проверяющим")

    def test_unknown_correction_falls_back_to_ai(self):
        scores, comments = ai_journal.final_verdicts(
            CRITERIA, full_card({0: card(0, "Incorrect", comment="Нет приветствия")}),
            {0: ("что-то странное", "x")})
        self.assertEqual(scores[0], "Incorrect")
        self.assertEqual(comments[0], "Нет приветствия")

    def test_journal_score_equals_ai_score(self):
        """Балл строки ИИ = балл карточки ИИ (api._ai_score) — на всех путях вердиктов."""
        from call_qa import api
        direction = {"criteria": CRITERIA}
        cases = [
            full_card(),
            full_card({1: card(1, "Deficiency")}),
            full_card({2: card(2, "Deficiency")}),
            full_card({2: card(2, "Incorrect")}),
            full_card({0: card(0, "Incorrect"), 4: card(4, "N/A")}),
            full_card({3: card(3, "Pending", source="manual"), 1: card(1, "Incorrect")}),
        ]
        for cards in cases:
            with self.subTest(cards=[c["ai"] for c in cards]):
                result = {"per_criterion": [{"idx": c["idx"], "verdict": c["ai"],
                                             "source": c["source"]} for c in cards]}
                scores, _ = ai_journal.final_verdicts(CRITERIA, cards)
                self.assertEqual(human_review.score_of(CRITERIA, scores),
                                 api._ai_score(direction, result))


class TargetFromFieldsTests(unittest.TestCase):
    def test_imported_call_takes_pbx_key(self):
        target = ai_journal.target_from_fields("imported_call", {
            "id": 77, "operator_id": 5, "month": "2026-11", "appeal_date": "2026-11-20T10:15:00",
            "phone_number": "", "audio_path": "bucket/a.mp3", "call_end_party": "client"})
        self.assertEqual(target, {"operator_id": 5, "phone_number": "—", "month": "2026-11",
                                  "appeal_date": "2026-11-20T10:15:00", "audio_path": "bucket/a.mp3",
                                  "call_end_party": "client", "imported_call_id": 77,
                                  "c2d_snapshot_id": None})

    def test_chat_appeal_is_episode_start_in_almaty(self):
        target = ai_journal.target_from_fields("c2d_snapshot", {
            "id": 9, "operator_id": 3, "snapshot_id": 9,
            "started_at": datetime(2026, 11, 30, 20, 30, tzinfo=timezone.utc),
            "contact_phone": "", "contact_name": "Айдос", "key": 9})
        # 20:30 UTC = 01:30 следующего дня по Алматы — месяц тоже следующий день.
        self.assertEqual(target["appeal_date"], "2026-12-01T01:30:00")
        self.assertEqual(target["month"], "2026-12")
        self.assertEqual(target["phone_number"], "Айдос")
        self.assertEqual(target["c2d_snapshot_id"], 9)

    def test_chat_falls_back_to_request_start_then_day(self):
        with_request = ai_journal.target_from_fields("c2d_snapshot", {
            "id": 4, "operator_id": 3, "snapshot_id": 4, "started_at": None,
            "request_start": datetime(2026, 11, 17, 9, 0), "day": date(2026, 11, 17),
            "key": 555})
        self.assertEqual(with_request["appeal_date"], "2026-11-17T09:00:00")
        self.assertEqual(with_request["phone_number"], "chat_555")
        day_only = ai_journal.target_from_fields("c2d_snapshot", {
            "id": 4, "operator_id": 3, "snapshot_id": 4, "day": date(2026, 11, 17)})
        self.assertEqual(day_only["appeal_date"], "2026-11-17T00:00:00")

    def test_refuses_what_cannot_be_a_journal_row(self):
        with self.assertRaises(ValueError):
            ai_journal.target_from_fields("imported_call", {"id": 1, "operator_id": None})
        with self.assertRaises(ValueError):
            ai_journal.target_from_fields("c2d_snapshot", {"id": 1, "operator_id": 2})
        with self.assertRaises(ValueError):
            ai_journal.target_from_fields("call", {"id": 1, "operator_id": 2})


def candidate(**overrides):
    row = {"subject_kind": "imported_call", "call_id": 101, "evaluated_at": datetime(2026, 11, 21, 0, 10),
           "criteria": full_card(), "ai_score": "100", "direction_id": "7", "run_id": "run-1",
           "operator_id": 5, "day": date(2026, 11, 20), "trigger_pick": False, "human_link": False,
           "ic_month": "2026-11", "ic_appeal": "2026-11-20T10:15:00", "ic_phone": "77001112233",
           "ic_audio": "bucket/a.mp3", "ic_end_party": "client",
           "snapshot_id": None, "supervisor_id": 40, "operator_head_id": 41}
    row.update(overrides)
    return row


SCALES = {7: {"active": True, "criteria": CRITERIA}}


class BuildRowTests(unittest.TestCase):
    def test_row_carries_final_score_and_supervisor(self):
        row, reason = ai_journal.build_row(candidate(), SCALES, {})
        self.assertIsNone(reason)
        self.assertEqual(row["score"], 100.0)
        self.assertEqual(row["evaluator_id"], 40)
        self.assertEqual(row["direction_id"], 7)
        self.assertEqual((row["subject_kind"], row["subject_id"]), ("imported_call", 101))
        self.assertEqual(row["imported_call_id"], 101)
        self.assertEqual(row["evaluated_at"], datetime(2026, 11, 21, 0, 10))

    def test_score_is_the_ai_score_without_corrections(self):
        # Поправили в шкале только веса — прошлая оценка ИИ в журнале не пересчитывается,
        # как и оценка человека: балл тот, что ИИ поставил при оценке (он же в карточке).
        reweighted = [dict(c) for c in CRITERIA]
        reweighted[0] = {**reweighted[0], "weight": 5}
        row, _ = ai_journal.build_row(candidate(criteria=full_card({0: card(0, "Incorrect")}),
                                                ai_score="80"),
                                      {7: {"active": True, "criteria": reweighted}}, {})
        self.assertEqual(row["score"], 80.0)

    def test_moderator_corrections_change_the_score(self):
        cards = full_card({0: card(0, "Incorrect")})
        row, _ = ai_journal.build_row(candidate(criteria=cards, ai_score="80"), SCALES,
                                      {"run-1": {0: ("Correct", "Поздоровался")}})
        self.assertEqual(row["score"], 100.0)

    def test_evaluator_fallbacks(self):
        row, _ = ai_journal.build_row(candidate(supervisor_id=None), SCALES, {})
        self.assertEqual(row["evaluator_id"], 41)
        row, _ = ai_journal.build_row(candidate(supervisor_id=None, operator_head_id=None),
                                      SCALES, {}, fallback_evaluator=42)
        self.assertEqual(row["evaluator_id"], 42)
        self.assertEqual(ai_journal.build_row(candidate(supervisor_id=None, operator_head_id=None),
                                              SCALES, {}), (None, "no_evaluator"))

    def test_policy_reasons(self):
        self.assertEqual(ai_journal.build_row(candidate(trigger_pick=True), SCALES, {}),
                         (None, "trigger_pick"))
        self.assertEqual(ai_journal.build_row(candidate(human_link=True), SCALES, {}), (None, "human"))
        self.assertEqual(ai_journal.build_row(candidate(operator_id=None), SCALES, {}),
                         (None, "no_operator"))
        self.assertEqual(ai_journal.build_row(candidate(subject_kind="call"), SCALES, {}),
                         (None, "journal_call"))
        for reason in ("trigger_pick", "human", "no_operator", "journal_call"):
            self.assertIn(reason, ai_journal.POLICY_REASONS)

    def test_data_reasons_keep_an_existing_row(self):
        self.assertEqual(ai_journal.build_row(candidate(ai_score=None), SCALES, {}),
                         (None, "incomplete"))
        self.assertEqual(ai_journal.build_row(candidate(direction_id="8"), SCALES, {}),
                         (None, "scale_changed"))
        inactive = {7: {"active": False, "criteria": CRITERIA}}
        self.assertEqual(ai_journal.build_row(candidate(), inactive, {}), (None, "scale_changed"))
        self.assertEqual(ai_journal.build_row(candidate(direction_id=None), SCALES, {}),
                         (None, "no_scale"))
        for reason in ("incomplete", "scale_changed", "no_scale", "no_evaluator", "no_snapshot"):
            self.assertIn(reason, ai_journal.DATA_REASONS)
            self.assertNotIn(reason, ai_journal.POLICY_REASONS)

    def test_episode_without_snapshot_needs_a_resolver(self):
        episode = candidate(subject_kind="wz_episode", e_started=datetime(2026, 11, 20, 5, tzinfo=timezone.utc),
                            e_phone="7700", e_name="", e_chat="chat-1")
        previous = ai_journal._snapshot_resolver
        ai_journal.set_snapshot_resolver(None)
        try:
            self.assertEqual(ai_journal.build_row(episode, SCALES, {}), (None, "no_snapshot"))
        finally:
            ai_journal.set_snapshot_resolver(previous)
        resolved = {}

        def resolver(subject):
            resolved["kind"] = subject["kind"]
            return 314

        original = ai_journal.subjects_mod.load
        ai_journal.subjects_mod.load = lambda kind, sid: {"kind": kind, "id": sid}
        try:
            row, reason = ai_journal.build_row(episode, SCALES, {}, snapshot_resolver=resolver)
        finally:
            ai_journal.subjects_mod.load = original
        self.assertIsNone(reason)
        self.assertEqual(row["c2d_snapshot_id"], 314)
        self.assertEqual(row["appeal_date"], "2026-11-20T10:00:00")
        self.assertEqual(resolved["kind"], "wz_episode")


class RemovalReasonTests(unittest.TestCase):
    SETTINGS = {("szov", "calls"): ("all", date(2026, 11, 16)),
                ("szov", "chats"): ("none", date(2026, 11, 16))}
    DEPARTMENTS = {7: "szov", 8: "szov"}

    def item(self, **overrides):
        row = {"kind": "imported_call", "direction_id": 7, "day": date(2026, 11, 20),
               "excluded": False, "trigger_pick": False, "human": False}
        row.update(overrides)
        return row

    def test_policy_removes(self):
        reason = ai_journal.removal_reason
        self.assertEqual(reason(self.item(excluded=True), self.SETTINGS, self.DEPARTMENTS), "excluded")
        self.assertEqual(reason(self.item(trigger_pick=True), self.SETTINGS, self.DEPARTMENTS),
                         "trigger_pick")
        self.assertEqual(reason(self.item(human=True), self.SETTINGS, self.DEPARTMENTS), "human")
        self.assertEqual(reason(self.item(kind="c2d_snapshot"), self.SETTINGS, self.DEPARTMENTS),
                         "disabled")
        self.assertEqual(reason(self.item(day=date(2026, 11, 15)), self.SETTINGS, self.DEPARTMENTS),
                         "before_since")
        self.assertEqual(reason(self.item(), {}, self.DEPARTMENTS), "disabled")

    def test_unknown_department_is_kept(self):
        # Направление ушло из разделов ИИ-оценки (сотрудника перевели) — качество за
        # прошлые дни само по себе не меняется.
        self.assertIsNone(ai_journal.removal_reason(self.item(direction_id=99), self.SETTINGS,
                                                    self.DEPARTMENTS))
        self.assertIsNone(ai_journal.removal_reason(self.item(), self.SETTINGS, self.DEPARTMENTS))


class SettingsValidationTests(unittest.TestCase):
    def test_family_and_mode(self):
        self.assertEqual(ai_journal.family_of("imported_call"), "calls")
        self.assertEqual(ai_journal.family_of("c2d_snapshot"), "chats")
        self.assertIsNone(ai_journal.family_of("nonsense"))
        with self.assertRaises(ValueError):
            ai_journal.normalise_family("audio")
        with self.assertRaises(ValueError):
            ai_journal.normalise_mode("part")
        with self.assertRaises(ValueError):
            ai_journal._parse_date("16.11.2026")
        self.assertEqual(ai_journal._parse_date("2026-11-16"), date(2026, 11, 16))

    def test_label_is_shared_with_the_journal(self):
        source = (ROOT / "database.py").read_text(encoding="utf-8")
        self.assertIn(f"AI_EVALUATOR_LABEL = '{ai_journal.AI_EVALUATOR_LABEL}'", source)


class SchemaTests(unittest.TestCase):
    def test_owner_decision_is_seeded(self):
        schema = (ROOT / "call_qa" / "rag" / "schema.sql").read_text(encoding="utf-8")
        self.assertIn("CREATE TABLE IF NOT EXISTS ai_qa_quality_settings", schema)
        self.assertIn("('szov', 'calls', 'all', DATE '2026-11-16')", schema)
        self.assertIn("('szov', 'chats', 'all', DATE '2026-11-16')", schema)
        # Повторное применение схемы не перетирает настройку, поменянную в разделе.
        self.assertIn("ON CONFLICT (department_code, family) DO NOTHING", schema)

    def test_journal_marker_columns(self):
        schema = (ROOT / "db" / "schema.py").read_text(encoding="utf-8")
        self.assertIn("ADD COLUMN IF NOT EXISTS ai_subject_kind TEXT", schema)
        self.assertIn("ADD COLUMN IF NOT EXISTS ai_subject_id BIGINT", schema)
        self.assertIn("CREATE UNIQUE INDEX IF NOT EXISTS uq_calls_ai_subject", schema)
        # Колонки добавляются раньше стартовых UPDATE, которые на них ссылаются.
        self.assertLess(schema.index("ADD COLUMN IF NOT EXISTS ai_subject_kind TEXT"),
                        schema.index("AND c.ai_subject_kind IS NULL\n                  AND 1 = ("))


if __name__ == "__main__":
    unittest.main()
