"""Раздел «ИИ-оценка» на три отдела: ОП, СЗоВ и Тез КЦ.

Стережём то, что при расширении раздела ломается МОЛЧА:

* новый вид субъекта, забытый в одной из карт-регистров или в SQL-склейке
  очереди, проходит все проверки на Python и просто исчезает из очереди ревью и
  списка оценок — ровно так вёл себя `_SUBJECT_EXISTS`;
* промпт звонка отдела продаж входит в evaluation_fingerprint, и любая его
  правка помечает все сохранённые оценки устаревшими;
* граница отделов: подстановка ?department= не должна открывать чужой отдел.
"""
from pathlib import Path
import ast
import re
from types import SimpleNamespace
import unittest

from tests import source_cache

ROOT = Path(__file__).resolve().parents[1]


def _load_function(source, function_name, namespace):
    tree = source_cache.parse(source)
    node = next(
        item for item in tree.body
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
        and item.name == function_name
    )
    module = ast.Module(body=[node], type_ignores=[])
    ast.fix_missing_locations(module)
    exec(compile(module, "<ai-qa-multi-dept>", "exec"), namespace)
    return namespace[function_name]


class SubjectRegistryTests(unittest.TestCase):
    """Каждый вид субъекта заведён ВО ВСЕХ картах, а не в части из них."""

    def setUp(self):
        from call_qa import config
        self.config = config

    def test_five_subject_kinds_split_into_calls_and_chats(self):
        config = self.config
        self.assertEqual(set(config.SUBJECT_KINDS), {
            "call", "wz_episode", "imported_call", "c2d_snapshot", "ca_episode"})
        # Разбиение полное и без пересечений: по нему выбирается и промпт,
        # и вкладка раздела.
        self.assertEqual(set(config.AUDIO_SUBJECT_KINDS) | set(config.CHAT_SUBJECT_KINDS),
                         set(config.SUBJECT_KINDS))
        self.assertFalse(set(config.AUDIO_SUBJECT_KINDS) & set(config.CHAT_SUBJECT_KINDS))

    def test_every_department_has_exactly_one_chat_source(self):
        config = self.config
        self.assertEqual(set(config.DEPARTMENT_CODES), {"op", "szov", "tez"})
        for code in config.DEPARTMENT_CODES:
            with self.subTest(department=code):
                subject = config.chat_subject_kind(code)
                self.assertIn(subject, config.CHAT_SUBJECT_KINDS)
                # Нынешний источник — первым в списке видов отдела.
                self.assertEqual(config.chat_subject_kinds(code)[0], subject)
        # Источник может быть общим только у снимка: СЗоВ и ОП (с 17.11.2026, IC-362) —
        # эпизоды Syntony в c2d_chat_snapshots. Одна переписка не оценивается под двумя
        # отделами потому, что отдел снимка — направление сотрудника, а пул и поиск снимков
        # берут только направления СВОЕГО отдела (см. test_shared_snapshot_is_scoped_by_directions).
        by_kind = {}
        for code in config.DEPARTMENT_CODES:
            by_kind.setdefault(config.chat_subject_kind(code), []).append(code)
        shared = {kind for kind, codes in by_kind.items() if len(codes) > 1}
        self.assertLessEqual(shared, {config.SUBJECT_C2D_SNAPSHOT})

    def test_sales_chats_are_syntony_snapshots_and_wazzup_stays_searchable(self):
        """IC-362: номера Верификаторов переехали из Wazzup в Syntony, и с 27.11.2026 ИИ не
        оценивал ни одного чата ОП. Новая переписка ОП — снимки; прежние эпизоды Wazzup
        остаются видны и ищутся."""
        config = self.config
        self.assertEqual(config.chat_subject_kind("op"), config.SUBJECT_C2D_SNAPSHOT)
        self.assertEqual(config.chat_subject_kinds("op"),
                         (config.SUBJECT_C2D_SNAPSHOT, config.SUBJECT_WZ_EPISODE))
        self.assertEqual(config.chat_subject_kinds("szov"), (config.SUBJECT_C2D_SNAPSHOT,))
        self.assertEqual(config.chat_subject_kinds("tez"), (config.SUBJECT_CA_EPISODE,))
        self.assertEqual(config.chat_subject_kinds("nope"), ())
        # Обратная карта — явная (не «последний выигрывает»): эпизод Wazzup — ОП.
        self.assertEqual(config.DEPARTMENT_BY_CHAT_SUBJECT, {
            config.SUBJECT_WZ_EPISODE: "op", config.SUBJECT_C2D_SNAPSHOT: "szov",
            config.SUBJECT_CA_EPISODE: "tez"})

    def test_sales_chats_roll_back_to_wazzup(self):
        """OP_CHAT_QA_SOURCE=wazzup — прежний источник ОП; то же имя читает заморозка снимков
        ОП (syntony_chats/qa.op_enabled), чтобы откат выключал её вместе с источником."""
        from syntony_chats import qa as syntony_qa
        config = self.config
        self.assertEqual(syntony_qa.OP_ENV_SOURCE, "OP_CHAT_QA_SOURCE")
        self.assertIn('env("OP_CHAT_QA_SOURCE"', (ROOT / "call_qa" / "config.py").read_text(
            encoding="utf-8"))
        self.assertEqual(config.op_chat_subject("wazzup"), config.SUBJECT_WZ_EPISODE)
        self.assertEqual(config.op_chat_subject(" Wazzup "), config.SUBJECT_WZ_EPISODE)
        for value in ("", None, "syntony", "chat2desk"):
            with self.subTest(value=value):
                self.assertEqual(config.op_chat_subject(value), config.SUBJECT_C2D_SNAPSHOT)

    def test_shared_snapshot_is_scoped_by_directions(self):
        """Снимок делят СЗоВ и ОП: каждый отбор снимков сужен направлениями отдела, иначе
        выборка и «Случайный чат» ОП брали бы чаты СЗоВ и наоборот."""
        import inspect
        from call_qa import api, batch_eval
        pool_sql, params = api._c2d_candidates([71])
        self.assertIn("u.direction_id = ANY(%s)", pool_sql)
        self.assertEqual(params[0], [71])
        for source in (inspect.getsource(api._find_c2d_snapshots),
                       inspect.getsource(batch_eval._select_c2d_snapshots)):
            self.assertIn("u.direction_id = ANY(%s)", source)
        counts = inspect.getsource(api._c2d_eligibility_counts)
        self.assertIn("u.direction_id = ANY(%s)", counts)

    def test_every_subject_kind_has_a_loader(self):
        from call_qa import subjects
        self.assertEqual(set(subjects._LOADERS), set(self.config.SUBJECT_KINDS))

    def test_every_subject_kind_has_its_own_advisory_lock_namespace(self):
        """Общий лок заставлял бы разные субъекты с одинаковым id ждать друг друга."""
        from call_qa.evaluation import runtime_store
        classids = runtime_store._LOCK_CLASSID
        self.assertEqual(set(classids), set(self.config.SUBJECT_KINDS))
        self.assertEqual(len(set(classids.values())), len(classids))
        # Звонок исторически 71623 — менять нельзя, иначе на деплое два процесса
        # разойдутся в пространствах локов.
        self.assertEqual(classids[self.config.SUBJECT_CALL], 71623)
        self.assertEqual(classids[self.config.SUBJECT_WZ_EPISODE], 71626)

    def test_unknown_subject_does_not_silently_share_the_call_lock(self):
        from call_qa.evaluation import runtime_store
        with self.assertRaises(ValueError):
            with runtime_store.distributed_call_lock(1, subject_kind="nope"):
                pass

    def test_every_subject_kind_has_a_source_resolver(self):
        from call_qa import api
        self.assertEqual(set(api._SOURCE_RESOLVERS), set(self.config.SUBJECT_KINDS))
        # Звонок из АТС читается тем же путём, что звонок журнала.
        self.assertIs(api._SOURCE_RESOLVERS[self.config.SUBJECT_IMPORTED_CALL],
                      api._SOURCE_RESOLVERS[self.config.SUBJECT_CALL])

    def test_every_subject_kind_knows_where_its_human_review_lives(self):
        """id субъекта НЕ равен calls.id ни у кого, кроме звонка журнала.

        Чтение calls «по id субъекта» показало бы чужой звонок, поэтому у
        каждого вида свой запрос."""
        from call_qa import api
        self.assertEqual(set(api._HUMAN_REVIEW_SQL), set(self.config.SUBJECT_KINDS))
        self.assertIn("imported_call_id", api._HUMAN_REVIEW_SQL[self.config.SUBJECT_IMPORTED_CALL])
        self.assertIn("c2d_snapshot_id", api._HUMAN_REVIEW_SQL[self.config.SUBJECT_C2D_SNAPSHOT])
        self.assertIn("chatapp_episodes", api._HUMAN_REVIEW_SQL[self.config.SUBJECT_CA_EPISODE])

    def test_every_subject_kind_has_a_scope_query(self):
        from call_qa import api
        self.assertEqual(set(api._SCOPE_SQL), set(self.config.SUBJECT_KINDS))

    def test_unknown_subject_is_refused_by_scope_check_not_allowed_through(self):
        """Молчаливое «считаем звонком» здесь = утечка чужого отдела супервайзеру."""
        from call_qa import api
        with self.assertRaises(ValueError):
            api.call_in_scope(1, [1], subject_kind="nope")
        # None-скоуп (неограниченный зритель) проверку не выполняет вовсе.
        self.assertTrue(api.call_in_scope(1, None, subject_kind="nope"))

    def test_every_subject_kind_has_prompt_intro_and_transcript_label(self):
        from call_qa.evaluation import evaluator
        self.assertEqual(set(evaluator._INTRO), set(self.config.SUBJECT_KINDS))
        self.assertEqual(set(evaluator._TRANSCRIPT_LABEL), set(self.config.SUBJECT_KINDS))

    def test_every_subject_kind_has_a_batch_checkpoint_prefix(self):
        from call_qa import batch_eval
        self.assertEqual(set(batch_eval._SUBJECT_PREFIX), set(self.config.SUBJECT_KINDS))
        self.assertEqual(len(set(batch_eval._SUBJECT_PREFIX.values())),
                         len(batch_eval._SUBJECT_PREFIX))


class QueueSqlTests(unittest.TestCase):
    """SQL-склейка очереди перечисляет все виды субъектов.

    Вид, забытый в этих строках, проходит весь Python и потом исчезает из
    очереди ревью и списка оценок: его отсекает _SUBJECT_EXISTS.
    """

    def setUp(self):
        from call_qa import api, config
        self.api = api
        self.config = config

    def test_join_covers_every_subject_kind(self):
        for kind in self.config.SUBJECT_KINDS:
            with self.subTest(subject=kind):
                self.assertIn(f"rc.subject_kind = '{kind}'", self.api._SUBJECT_JOIN)

    def test_existence_filter_covers_every_joined_table(self):
        # По одному алиасу на вид субъекта: если у вида нет своего условия
        # существования, его строки отфильтруются как «субъекта нет».
        aliases = re.findall(r"(\w+)\.id IS NOT NULL", self.api._SUBJECT_EXISTS)
        self.assertEqual(len(aliases), len(self.config.SUBJECT_KINDS))
        self.assertEqual(len(set(aliases)), len(aliases))

    def test_direction_operator_and_datetime_fall_back_across_all_kinds(self):
        for expression in (self.api._SUBJECT_DIRECTION, self.api._SUBJECT_OPERATOR,
                           self.api._SUBJECT_DATETIME):
            with self.subTest(expression=expression[:30]):
                self.assertTrue(expression.strip().startswith("COALESCE"))
                # столько источников, сколько видов субъекта
                self.assertGreaterEqual(expression.count(","), len(self.config.SUBJECT_KINDS) - 1)

    def test_human_score_expression_reaches_pools_without_a_journal_row(self):
        """У звонка из АТС и заявки Chat2Desk балл человека лежит не в calls.score."""
        self.assertIn("imported_call_id", self.api._SUBJECT_HUMAN_SCORE)
        self.assertIn("c2d_snapshot_id", self.api._SUBJECT_HUMAN_SCORE)

    def test_group_of_a_subject_is_exactly_one(self):
        """Разрез по группам обязан складываться в целое.

        Пока предикат спрашивал «есть ли у человека членство в этой группе»,
        сотрудник, сменивший группу посреди месяца, попадал в ОБЕ, и один
        разговор считался дважды: на проде у ОП выходило 122 по группам + 375
        без группы = 497 против 490 всех оценок. Берём РОВНО ОДНО членство —
        покрывающее день, иначе ближайшее из пересекающих тот же месяц (правило
        учёта часов, database.MEMBERSHIP_DAY_DISTANCE_SQL)."""
        expression = self.api._SUBJECT_GROUP_ID
        self.assertIn("LIMIT 1", expression)
        self.assertIn("ORDER BY", expression)
        self.assertIn("date_trunc('month'", expression)
        # Ни списки, ни подбор не должны спрашивать «существует ли членство»:
        # такой предикат и давал двойной счёт.
        source = (ROOT / "call_qa" / "api.py").read_text(encoding="utf-8-sig")
        for builder in ("_list_filters_predicate", "_pick_filters_predicate"):
            body = source[source.index(f"def {builder}("):]
            body = body[:body.index("\ndef ", 1)]
            with self.subTest(builder=builder):
                self.assertIn("_SUBJECT_GROUP_ID", body)
                self.assertNotIn("EXISTS (SELECT 1 FROM group_operator_memberships", body)

    def test_direction_picker_offers_only_live_directions(self):
        """В списке направлений — только действующие.

        Семья, по которой режется раздел, включает архивные версии шкалы (оценки
        по прежней редакции обязаны находиться), но ВЫБИРАТЬ их незачем.
        Группировки по каноническому id мало: старый механизм версий заводил
        строку на каждую правку, и у 41 архивной строки СЗоВ canonical_id не
        проставлен — в списке выходил 71 пункт, включая семнадцать «Модераторов»
        подряд у направления без единой действующей строки."""
        source = (ROOT / "call_qa" / "api.py").read_text(encoding="utf-8-sig")
        body = source[source.index("def filter_options("):]
        body = body[:body.index("\ndef ", 1)]
        self.assertIn("d.canonical_id IS NULL", body)
        self.assertIn("COALESCE(d.is_active, TRUE)", body)
        # То же определение «живого», что у админских списков раздела.
        live = source[source.index("def _ai_qa_live_direction_ids("):]
        live = live[:live.index("\ndef ", 1)]
        self.assertIn("d.canonical_id IS NULL", live)
        self.assertIn("COALESCE(d.is_active, TRUE)", live)

    def test_every_moment_on_screen_is_converted_to_almaty(self):
        """Сервер и база живут в UTC, смотрят из Алматы (UTC+5).

        Пока перевода не было, звонок, оценённый восемь минут назад, показывался
        «пять часов назад» — ровно на разницу поясов. Два вида перевода: у
        timestamptz только показ, у наивного времени СТАРЫХ таблиц (calls) в
        колонке лежит UTC, и его надо сперва объявить UTC."""
        self.assertIn("c.created_at AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Almaty'",
                      self.api._SUBJECT_DATETIME)
        self.assertIn("c.created_at AT TIME ZONE 'UTC' AT TIME ZONE 'Asia/Almaty'",
                      self.api._SUBJECT_DAY)
        # Каждый источник времени переведён: сырых TO_CHAR по моменту не осталось.
        for expression in (self.api._SUBJECT_DATETIME, self.api._SUBJECT_DAY):
            with self.subTest(expression=expression[:30]):
                self.assertNotIn("TO_CHAR(c.created_at", expression)
                self.assertNotIn("COALESCE(c.created_at::date", expression)

    def test_no_raw_timestamp_is_printed_anywhere_in_the_section(self):
        """Любой момент, попадающий на экран, обязан быть переведён в Алматы.

        Проверяем ИСХОДНИК, а не одно выражение: мест печати времени в модуле
        пять (очередь, список оценок, режим совместимости, оба пула подбора), и
        забытое отдаёт время на пять часов назад — молча и правдоподобно."""
        source = (ROOT / "call_qa" / "api.py").read_text(encoding="utf-8-sig")
        for raw in ("TO_CHAR(c.created_at,", "TO_CHAR(rc.created_at,"):
            with self.subTest(raw=raw):
                self.assertNotIn(raw, source)


class SubjectFamilyTests(unittest.TestCase):
    """Вкладка спрашивает СЕМЕЙСТВО субъектов, а не одну таблицу.

    «Звонок отдела» — это два вида сразу: у ОП оценивают строки журнала (`call`),
    у СЗоВ и Тез КЦ — подтянутые из АТС записи (`imported_call`). Пока вкладка
    «Оценки» просила один вид `call`, у СЗоВ и Тез КЦ она была ПУСТА при живых
    оценках в базе, и это читалось как «оценки не сохраняются».
    """

    def setUp(self):
        from call_qa import api, config, subjects
        self.api = api
        self.config = config
        self.subjects = subjects

    def test_every_subject_kind_belongs_to_exactly_one_family(self):
        families = [kind for family in self.config.SUBJECT_FAMILIES.values()
                    for kind in family]
        self.assertEqual(sorted(families), sorted(self.config.SUBJECT_KINDS))
        self.assertEqual(len(families), len(set(families)))

    def test_calls_family_carries_the_pbx_pool(self):
        """Без imported_call вкладка «Оценки» у СЗоВ и Тез КЦ пуста."""
        self.assertIn(self.config.SUBJECT_IMPORTED_CALL,
                      self.subjects.normalise_kinds("calls"))
        self.assertIn(self.config.SUBJECT_CALL, self.subjects.normalise_kinds("calls"))

    def test_single_kind_still_works_and_stays_a_list(self):
        self.assertEqual(self.subjects.normalise_kinds("c2d_snapshot"), ["c2d_snapshot"])
        self.assertEqual(self.subjects.normalise_kinds(None), [])
        self.assertEqual(self.subjects.normalise_kinds(""), [])

    def test_unknown_kind_is_refused_not_ignored(self):
        """Молча снятый фильтр показал бы чужие строки как «свои»."""
        with self.assertRaises(ValueError):
            self.subjects.normalise_kinds("bogus")
        with self.assertRaises(ValueError):
            self.subjects.normalise_kinds("call,bogus")

    def test_list_predicate_compares_with_any_not_equals(self):
        """`= %s` пропускал бы ровно один вид — из-за него и была пустая вкладка."""
        sql, params = self.api._subject_kind_predicate("calls")
        self.assertIn("= ANY(%s)", sql)
        self.assertNotIn("= %s", sql)
        self.assertEqual(params, (["call", "imported_call"],))
        self.assertEqual(self.api._subject_kind_predicate(None), ("", ()))

    def test_frontend_mirrors_the_family_names(self):
        """subjects.js — зеркало config.SUBJECT_FAMILIES; вкладка шлёт `calls`."""
        js = (ROOT / "src" / "components" / "call_qa" / "subjects.js").read_text(
            encoding="utf-8")
        for family in self.config.SUBJECT_FAMILIES:
            self.assertIn(f"= '{family}'", js)
        view = (ROOT / "src" / "components" / "call_qa" / "CallQaView.jsx").read_text(
            encoding="utf-8")
        self.assertIn("subject={SUBJECT_FAMILY_CALLS}", view)
        # Именно этот литерал и прятал звонки СЗоВ и Тез КЦ.
        self.assertNotIn('subject="call"', view)

    def test_chat_summary_counts_the_same_pool_the_button_draws_from(self):
        """«Можно оценить» обязано совпадать с пулом «Случайной заявки»: тот
        вычитает заявки, уже оценённые человеком в журнале, а счётчик — нет, и
        сводка обещала больше, чем давала кнопка (1870 против 1708)."""
        source = (ROOT / "call_qa" / "api.py").read_text(encoding="utf-8")
        node = next(item for item in source_cache.parse(source).body
                    if isinstance(item, ast.FunctionDef)
                    and item.name == "_c2d_eligibility_counts")
        counts = ast.get_source_segment(source, node)
        # Оба счётчика пула — и «можно оценить», и «уже оценено ИИ» — с вычетом.
        self.assertEqual(counts.count("AND NOT s.in_journal"), 2)
        pool = ast.get_source_segment(source, next(
            item for item in source_cache.parse(source).body
            if isinstance(item, ast.FunctionDef) and item.name == "_c2d_candidates"))
        self.assertIn("c.c2d_snapshot_id = t.id", pool)

    def test_department_races_are_guarded_on_every_slow_picker(self):
        """Компонент при смене отдела НЕ размонтируется, поэтому поздний ответ
        открыл бы карточку чужого отдела. Сверять надо с отделом, открытым
        СЕЙЧАС: `department` внутри .then — копия из того же замыкания, что
        записана в ref, и прежнее сравнение не срабатывало никогда."""
        evals = (ROOT / "src" / "components" / "call_qa" / "EvaluationsList.jsx").read_text(
            encoding="utf-8")
        chat = (ROOT / "src" / "components" / "call_qa" / "ChatQueue.jsx").read_text(
            encoding="utf-8")
        self.assertIn("departmentRef.current !== pullRequest.current.department", evals)
        self.assertNotIn("pullRequest.current.department !== department", evals)
        for fragment in ("const departmentRef = useRef(department);",
                         "departmentRef.current !== requestedDepartment",
                         "randomRequest.current.controller?.abort()"):
            with self.subTest(fragment=fragment):
                self.assertIn(fragment, chat)

    def test_list_routes_take_the_family_and_the_card_does_not(self):
        """Карточке и разбору нужен РОВНО один вид: там семейство — бессмыслица."""
        source = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")
        for route in ("api_ai_qa_evaluations", "api_ai_qa_review_queue"):
            node = next(item for item in source_cache.parse(source).body
                        if isinstance(item, ast.FunctionDef) and item.name == route)
            with self.subTest(route=route):
                self.assertIn("_ai_qa_subject_filter(", ast.get_source_segment(source, node))
        card = next(item for item in source_cache.parse(source).body
                    if isinstance(item, ast.FunctionDef) and item.name == "api_ai_qa_call")
        card_body = ast.get_source_segment(source, card)
        self.assertIn("_ai_qa_subject_kind(", card_body)
        self.assertNotIn("_ai_qa_subject_filter(", card_body)


class SchemaConstraintTests(unittest.TestCase):
    """Значение subject_kind ограничено на каждой таблице, где оно в ключе."""

    @classmethod
    def setUpClass(cls):
        cls.schema = (ROOT / "call_qa" / "rag" / "schema.sql").read_text(encoding="utf-8")

    def test_every_check_lists_every_subject_kind(self):
        from call_qa import config
        checks = re.findall(r"CHECK \(subject_kind IN \(([^)]*)\)\)", self.schema)
        self.assertGreaterEqual(len(checks), 6, "CHECK на каждой таблице с ключом")
        for values in checks:
            with self.subTest(values=values):
                listed = {v.strip().strip("'") for v in values.split(",")}
                self.assertEqual(listed, set(config.SUBJECT_KINDS))

    def test_transcript_cache_key_includes_the_subject(self):
        """Без subject_kind в ключе звонок из АТС делил бы транскрипт со звонком
        журнала: у них ОДИН путь к записи и один провайдер ASR, а совпадение
        числовых id между calls и imported_calls реально (диапазоны перекрыты).
        Читатель фильтрует по subject_kind, поэтому запись «не находилась» бы и
        карточка гоняла бы платный ASR при каждом открытии."""
        self.assertIn("CREATE UNIQUE INDEX IF NOT EXISTS uq_ai_transcript_subject", self.schema)
        index = self.schema[self.schema.index("uq_ai_transcript_subject"):]
        index = index[:index.index(";")]
        self.assertIn("subject_kind", index)
        # Старый ключ снимается по составу колонок: сгенерированное Postgres имя
        # обрезано до 63 символов, угадывать его нельзя.
        self.assertIn("contype = 'u'", self.schema)

    def test_writer_conflict_target_matches_the_new_key(self):
        writer = (ROOT / "call_qa" / "evaluation" / "runtime_store.py").read_text(encoding="utf-8")
        self.assertIn("ON CONFLICT (subject_kind,call_id,audio_fingerprint,asr_provider",
                      writer)
        # Восстановление после гонки читает ту же строку, что и писало.
        self.assertIn("WHERE subject_kind=%s AND call_id=%s AND audio_fingerprint=%s", writer)


class PromptTests(unittest.TestCase):
    """Промпт зависит от субъекта И отдела, а у звонка ОП меняется только осознанно."""

    # Тот же эталон, что в tests/test_ai_qa_chat_subject.py: prompt_hash входит
    # в evaluation_fingerprint, и правка пометила бы все оценки звонков продаж
    # устаревшими — то есть потребовала бы переоценки за деньги.
    CALL_PROMPT_HASH = "820d35a83ef2cabd1431ceb7b7c0cee952ccefb3d009b792d72d922f88bb0778"
    PASSENGER_BLOCK = "ОТДЕЛ РАБОТАЕТ С ВОДИТЕЛЯМИ, А НЕ С ПАССАЖИРАМИ:"

    def setUp(self):
        self.crits = [{"idx": 0, "name": "X", "description": "Y",
                       "is_critical": False, "deficiency": None}]

    def test_sales_call_prompt_is_unchanged_by_the_department_argument(self):
        from call_qa.evaluation import evaluator
        from call_qa.evaluation.fingerprint import content_hash
        for department in (None, "op", "OP", " op "):
            with self.subTest(department=department):
                self.assertEqual(
                    content_hash(evaluator.build_system(self.crits, "call", department)),
                    self.CALL_PROMPT_HASH)

    def test_other_departments_drop_the_sales_wording(self):
        from call_qa.evaluation import evaluator
        for department in ("szov", "tez"):
            for kind in ("call", "imported_call"):
                with self.subTest(department=department, subject=kind):
                    prompt = evaluator.build_system(self.crits, kind, department)
                    self.assertNotIn("отдела продаж", prompt)
                    # остальная часть вступления звонка сохраняется
                    self.assertIn("[S1]/[S2]", prompt)
                    self.assertIn("казахский + русский", prompt)

    def test_chat_prompts_of_new_sources_keep_the_chat_rules(self):
        from call_qa.evaluation import evaluator
        for kind in ("c2d_snapshot", "ca_episode"):
            with self.subTest(subject=kind):
                prompt = evaluator.build_system(self.crits, kind, "szov")
                self.assertNotIn("отдела продаж", prompt)
                self.assertNotIn("[S1]/[S2]", prompt)
                self.assertIn("Роли определять не нужно", prompt)
                # Орфография в набранном тексте — на операторе; поблажка ASR
                # остаётся только для расшифровки голосовых.
                self.assertIn("подлинный текст", prompt)

    def test_verifier_chat_prompt_still_names_the_sales_department(self):
        """Эпизоды Wazzup бывают только у ОП — их промпт менять незачем."""
        from call_qa.evaluation import evaluator
        prompt = evaluator.build_system(self.crits, "wz_episode", "op")
        self.assertIn("переписок отдела продаж", prompt)
        self.assertEqual(prompt, evaluator.build_system(self.crits, "wz_episode"))

    def test_driver_departments_get_the_passenger_block(self):
        """СЗоВ и ОП работают с водителями: блок про пассажиров идёт в промпт
        звонка и переписки этих отделов, а Тез КЦ владелец не называл."""
        from call_qa.evaluation import evaluator
        with_block = [(None, "call"), ("op", "call"), ("op", "imported_call"),
                      ("op", "wz_episode"), ("szov", "call"), ("szov", "imported_call"),
                      ("SZOV", "imported_call"), ("szov", "c2d_snapshot")]
        for department, kind in with_block:
            with self.subTest(department=department, subject=kind):
                prompt = evaluator.build_system(self.crits, kind, department)
                self.assertEqual(prompt.count(self.PASSENGER_BLOCK), 1)
                # блок — часть вступления, до правил и критериев
                self.assertLess(prompt.index(self.PASSENGER_BLOCK), prompt.index("ПРАВИЛА:"))
                self.assertIn("оператору достаточно озвучить доступную альтернативу", prompt)
                self.assertIn("ставь по ним N/A", prompt)
                # Владелец освободил только от решения вопроса пассажира: в A/B
                # без этой фразы модель ставила N/A даже приветствию.
                self.assertIn("Приветствие, вежливость, речь, прощание, грубость, нецензурную "
                              "лексику и верность озвученной альтернативы оценивай как обычно",
                              prompt)
                self.assertIn("обычно даже не учитываются. Это пояснение, а не основание для N/A",
                              prompt)
        # Пустой отдел у переписки ChatApp — всё равно Тез КЦ: сбой поиска отдела
        # не должен дописывать блок чатам, которых владелец не называл.
        without_block = [("tez", "call"), ("tez", "imported_call"), ("tez", "ca_episode"),
                         (None, "ca_episode"), ("", "ca_episode")]
        for department, kind in without_block:
            with self.subTest(department=department, subject=kind):
                prompt = evaluator.build_system(self.crits, kind, department)
                self.assertNotIn(self.PASSENGER_BLOCK, prompt)
                self.assertNotIn("пассажир", prompt.lower())

    def test_profanity_rule_reaches_every_prompt(self):
        """Решение владельца 02.10.2026: замены мата («фигня» и подобные) — та же
        нецензурная лексика, что и мат, а «блин» — только стилистика. Правило в
        общем шаблоне, поэтому оно у всех отделов и у звонков, и у переписки."""
        from call_qa.evaluation import evaluator
        for department in (None, "op", "szov", "tez"):
            for kind in ("call", "imported_call", "wz_episode", "c2d_snapshot", "ca_episode"):
                with self.subTest(department=department, subject=kind):
                    prompt = evaluator.build_system(self.crits, kind, department)
                    rules = prompt[prompt.index("ПРАВИЛА:"):prompt.index("КРИТЕРИИ НАПРАВЛЕНИЯ:")]
                    self.assertIn("6. Нецензурная лексика оператора", rules)
                    self.assertIn("«фигня», «нафиг», «хрен», «капец»", rules)
                    self.assertIn("вердикт Incorrect по критическому критерию шкалы о грубости",
                                  rules)
                    self.assertIn("«Блин» — не нецензурная лексика", rules)
                    # «только минус по Стилистике» — именно минус, а не «учти»: на
                    # шкале без слова «просторечие» модель иначе ставила Correct.
                    self.assertIn("по критерию о стилистике речи (если он есть в шкале) это минус",
                                  rules)
                    self.assertIn("Брань клиента — не нарушение оператора", rules)
                    # в сомнении вердикт назван: без этого модель штрафовала с низкой
                    # уверенностью, и звонок с бранью звонящего получал 0
                    self.assertIn("Incorrect за него не ставь", rules)
                    self.assertIn("confidence не выше 0.5", rules)
                    # правило о форме ответа осталось последним
                    self.assertIn("\n7. Верни строго структуру по схеме", rules)

    def test_fingerprint_uses_the_prompt_that_is_actually_sent(self):
        """prompt_hash считался от промпта ЗВОНКА для любого субъекта — прогон
        переписки был подписан чужим промптом."""
        api_source = (ROOT / "call_qa" / "api.py").read_text(encoding="utf-8")
        # Указания направления — часть системного промпта, и отпечаток считает их от
        # того же словаря направления, что уходит в модель (build_eval_body).
        self.assertIn("prompt_hash=content_hash(evaluator.build_system(\n"
                      "            transcript_criteria, subject_kind, department, "
                      "guidance=direction.get(\"guidance\"),\n"
                      "            wiki=direction.get(\"wiki\")))",
                      api_source)


class Chat2DeskEligibilityTests(unittest.TestCase):
    """У заявки Chat2Desk нет доли ответов — честность решает передача чата.

    Проверено на проде 07.09.2026: из 1972 неоценённых заявок с ≥2 ответами
    оператора реально поделены между людьми 131.
    """

    def _subject(self, messages, **over):
        base = {"kind": "c2d_snapshot", "id": 1, "operator_user_id": 5,
                "direction_id": 69, "direction": "Чат менеджер",
                "eligible_direction_ids": [69], "messages": messages}
        base.update(over)
        return base

    @staticmethod
    def _op(text="ответ"):
        return {"type": "to_client", "text": text}

    @staticmethod
    def _client(text="вопрос"):
        return {"type": "from_client", "text": text}

    @staticmethod
    def _transfer(auto=False):
        text = "Чат передан от Алишер к Бокен."
        if auto:
            text += " Причина — автоназначение чата системой."
        return {"type": "system", "text": text}

    def test_single_operator_request_is_evaluable(self):
        from call_qa import subjects
        verdict = subjects.eligibility(self._subject(
            [self._client(), self._op(), self._op()]))
        self.assertTrue(verdict["ok"], verdict.get("message"))

    def test_auto_assignment_at_the_start_is_not_a_transfer(self):
        """Автоназначение — первичная выдача заявки. Считать его передачей
        значило бы отсечь почти весь пул (1690 строк из 1877 на проде)."""
        from call_qa import subjects
        verdict = subjects.eligibility(self._subject(
            [self._client(), self._transfer(auto=True), self._op(), self._op()]))
        self.assertTrue(verdict["ok"], verdict.get("message"))

    def test_transfer_after_operator_replies_is_rejected(self):
        from call_qa import subjects
        verdict = subjects.eligibility(self._subject(
            [self._client(), self._op(), self._transfer(), self._op(), self._op()]))
        self.assertFalse(verdict["ok"])
        self.assertEqual(verdict["reason"], subjects.REASON_SHARE)
        self.assertIn("несколько сотрудников", verdict["message"])

    def test_transfer_before_any_operator_reply_is_allowed(self):
        """Заявку передали до первого ответа — работа целиком одного человека."""
        from call_qa import subjects
        verdict = subjects.eligibility(self._subject(
            [self._client(), self._transfer(), self._op(), self._op()]))
        self.assertTrue(verdict["ok"], verdict.get("message"))

    def test_too_few_operator_replies_is_rejected(self):
        from call_qa import subjects
        verdict = subjects.eligibility(self._subject([self._client(), self._op()]))
        self.assertFalse(verdict["ok"])
        self.assertEqual(verdict["reason"], subjects.REASON_FEW_MESSAGES)

    def test_unattributed_request_is_rejected(self):
        from call_qa import subjects
        verdict = subjects.eligibility(self._subject(
            [self._client(), self._op(), self._op()], operator_user_id=None))
        self.assertFalse(verdict["ok"])
        self.assertEqual(verdict["reason"], subjects.REASON_NO_OPERATOR)

    def test_foreign_direction_is_rejected(self):
        from call_qa import subjects
        verdict = subjects.eligibility(self._subject(
            [self._client(), self._op(), self._op()], direction_id=70, direction="Основа"))
        self.assertFalse(verdict["ok"])
        self.assertEqual(verdict["reason"], subjects.REASON_DIRECTION)

    def test_internal_notes_and_system_lines_are_not_operator_replies(self):
        """`comment` — внутренняя заметка оператора, клиент её не видит."""
        from call_qa import subjects
        messages = [self._client(), {"type": "comment", "text": "обед"},
                    {"type": "system", "text": "Чат закрыт."}, self._op()]
        verdict = subjects.eligibility(self._subject(messages))
        self.assertFalse(verdict["ok"], "один ответ оператора — оценивать нечего")
        self.assertEqual(verdict["detail"]["operator_messages"], 1)

    def test_calls_never_ask_about_attribution(self):
        from call_qa import subjects
        for kind in ("call", "imported_call"):
            with self.subTest(subject=kind):
                self.assertTrue(subjects.eligibility({"kind": kind})["ok"])


class ChatApiThresholdTests(unittest.TestCase):
    def test_chatapp_reuses_the_episode_gate_with_its_own_knobs(self):
        """Эпизоды ChatApp построены тем же билдером, что Wazzup, — порог тот же,
        но своей переменной, чтобы ТЭЗ можно было подкрутить, не задев ОП."""
        from call_qa import config, subjects
        self.assertEqual(config.CA_MIN_OPERATOR_SHARE, config.WZ_MIN_OPERATOR_SHARE)
        subject = {"kind": "ca_episode", "id": 1, "episode_kind": "dialog",
                   "operator_user_id": 7, "direction_id": 83, "direction": "ТП линия",
                   "eligible_direction_ids": [83, 84],
                   "operator_share": config.CA_MIN_OPERATOR_SHARE,
                   "human_outbound_count": config.CA_MIN_OPERATOR_MESSAGES,
                   "authors": []}
        self.assertTrue(subjects.eligibility(subject)["ok"])
        subject["operator_share"] = config.CA_MIN_OPERATOR_SHARE - 0.2
        verdict = subjects.eligibility(subject)
        self.assertFalse(verdict["ok"])
        self.assertEqual(verdict["reason"], subjects.REASON_SHARE)
        # Формулировка отказа у ЧУЖОГО направления не должна поминать Верификаторов.
        subject["operator_share"] = config.CA_MIN_OPERATOR_SHARE
        subject["direction_id"] = 999
        self.assertNotIn("Верификатор", subjects.eligibility(subject)["message"])

    def test_tez_chat_criteria_come_from_the_chat_direction(self):
        """Техменеджеры ТЭЗ числятся на «ТП линия», а шкала чата — «ТП чат»."""
        from call_qa import config, subjects
        self.assertEqual(config.CHAT_CRITERIA_DIRECTION_MAP.get(83), 84)
        self.assertEqual(subjects.criteria_direction_id(83), 84)
        # У остальных направлений подмены нет.
        self.assertEqual(subjects.criteria_direction_id(69), 69)
        self.assertIsNone(subjects.criteria_direction_id(None))

    def test_evaluation_uses_the_criteria_direction_for_chats(self):
        """Шкалу выбирает ОДНА функция — оценка, очередь, «Моя оценка» и пакет."""
        api_source = (ROOT / "call_qa" / "api.py").read_text(encoding="utf-8")
        self.assertIn("direction_id = subjects_mod.scale_direction_id(subject)", api_source)
        from call_qa import config, subjects
        chat = next(iter(config.CHAT_SUBJECT_KINDS))
        # Переписка ТЭЗ — по чатовой карте, как и раньше.
        self.assertEqual(subjects.scale_direction_id({"kind": chat, "direction_id": 83}), 84)
        self.assertEqual(subjects.scale_direction_id({"kind": chat, "direction_id": 69}), 69)
        # Звонок — по направлению; карта на звонки не действует.
        self.assertEqual(subjects.scale_direction_id(
            {"kind": config.SUBJECT_IMPORTED_CALL, "direction_id": 83}), 83)
        # Своя шкала звонка обзвона важнее направления оператора и не зависит от него.
        self.assertEqual(subjects.scale_direction_id(
            {"kind": config.SUBJECT_IMPORTED_CALL, "direction_id": 70, "qa_direction_id": 90}), 90)
        self.assertEqual(subjects.scale_direction_id(
            {"kind": config.SUBJECT_IMPORTED_CALL, "direction_id": None, "qa_direction_id": 90}), 90)
        self.assertIsNone(subjects.scale_direction_id(
            {"kind": config.SUBJECT_IMPORTED_CALL, "direction_id": None}))


class DepartmentScopeTests(unittest.TestCase):
    """Граница отделов: ?department= не должен открывать чужой отдел."""

    @classmethod
    def setUpClass(cls):
        cls.api_source = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")

    def _namespace(self, *, role, user_id, headed_codes=(), department_code="",
                   marketing_observer=False):
        from call_qa import config as qa_config

        namespace = {
            "call_qa_config": qa_config,
            "AI_QA_EXTRA_ACCESS_USER_IDS": {183},
            "AI_QA_OP_DEPARTMENT_ID": 367,
            "AI_QA_SUBJECT_DEPARTMENT_CODES": frozenset({"op", "szov", "tez"}),
            "AI_QA_OBSERVER_DEPARTMENT_CODES": frozenset({"marketing"}),
            "AI_QA_OBSERVER_SCOPE_DEPARTMENTS": ("op",),
            "AI_QA_HEAD_DEPARTMENT_CODES": frozenset({"op", "szov", "tez", "marketing"}),
            "db": SimpleNamespace(get_user=lambda id=None: (id, None, "X", role)),
            "jsonify": lambda payload: payload,
            "logging": SimpleNamespace(exception=lambda *a, **k: None),
            "request": SimpleNamespace(args={}, method="GET"),
            "_normalize_user_role": lambda value: value,
            "_is_global_admin_requester": lambda r, uid=None: r in ("super_admin",)
                or (r == "admin" and not headed_codes),
            "_is_marketing_observer": lambda uid, r=None: marketing_observer,
            "_headed_department_codes": lambda uid: list(headed_codes),
            "_department_code_of_user": lambda uid: department_code,
        }
        _load_function(self.api_source, "_ai_qa_department_scope", namespace)
        _load_function(self.api_source, "_ai_qa_requested_department", namespace)
        return namespace

    def test_global_admin_and_super_admin_see_every_department(self):
        for role in ("super_admin", "admin"):
            with self.subTest(role=role):
                ns = self._namespace(role=role, user_id=1)
                self.assertIsNone(ns["_ai_qa_department_scope"](1))

    def test_department_head_sees_only_own_department(self):
        ns = self._namespace(role="admin", user_id=4, headed_codes=("szov",))
        self.assertEqual(ns["_ai_qa_department_scope"](4), ["szov"])

    def test_tez_head_is_admitted(self):
        ns = self._namespace(role="admin", user_id=5, headed_codes=("tez",))
        self.assertEqual(ns["_ai_qa_department_scope"](5), ["tez"])

    def test_supervisor_sees_only_own_department(self):
        for code in ("op", "szov", "tez"):
            with self.subTest(department=code):
                ns = self._namespace(role="sv", user_id=6, department_code=code)
                self.assertEqual(ns["_ai_qa_department_scope"](6), [code])

    def test_supervisor_of_a_department_outside_the_section_gets_nothing(self):
        ns = self._namespace(role="sv", user_id=6, department_code="front_office")
        self.assertEqual(ns["_ai_qa_department_scope"](6), [])

    def test_marketing_observer_keeps_exactly_the_sales_window(self):
        """Периметр наблюдателя не расширяем вместе с разделом — это отдельное
        решение владельца, а не следствие открытия СЗоВ и Тез КЦ."""
        ns = self._namespace(role="marketing_manager", user_id=8,
                             marketing_observer=True)
        self.assertEqual(ns["_ai_qa_department_scope"](8), ["op"])

    def test_foreign_department_in_the_query_is_refused(self):
        ns = self._namespace(role="admin", user_id=4, headed_codes=("szov",))
        department, err = ns["_ai_qa_requested_department"](4, "tez")
        self.assertIsNone(department)
        self.assertIsNotNone(err, "подстановка чужого отдела должна отказывать")
        self.assertEqual(err[1], 403)

    def test_own_department_in_the_query_is_accepted(self):
        ns = self._namespace(role="admin", user_id=4, headed_codes=("szov",))
        self.assertEqual(ns["_ai_qa_requested_department"](4, "SZoV"), ("szov", None))

    def test_unknown_department_is_a_bad_request_not_a_silent_default(self):
        ns = self._namespace(role="super_admin", user_id=1)
        department, err = ns["_ai_qa_requested_department"](1, "hr")
        self.assertIsNone(department)
        self.assertEqual(err[1], 400)

    def test_single_department_viewer_needs_no_explicit_parameter(self):
        ns = self._namespace(role="sv", user_id=6, department_code="tez")
        self.assertEqual(ns["_ai_qa_requested_department"](6, None), ("tez", None))

    def test_supervisor_scope_follows_his_own_department(self):
        """Раньше здесь стоял литерал отдела продаж, и СВ другого отдела получал
        пустой список — то есть пустой раздел вместо отказа."""
        self.assertIn("dept_id = db.get_user_department_id(requester_id)", self.api_source)
        self.assertIn("db.get_supervisor_direction_ids(requester_id, department_id=int(dept_id))",
                      self.api_source)
        self.assertNotIn("get_supervisor_direction_ids(requester_id, department_id=AI_QA_OP_DEPARTMENT_ID)",
                         self.api_source)


class RoutesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.api_source = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")

    def test_dead_binotel_route_is_gone(self):
        """Ручка импортировала call_qa.api.random_binotel_call, которой в
        репозитории никогда не было, и на каждый вызов отдавала 500."""
        self.assertNotIn("from call_qa.api import random_binotel_call", self.api_source)
        self.assertNotIn("'/api/ai-qa/random-binotel-call'", self.api_source)

    def test_pull_call_route_exists_and_reuses_the_journal_machinery(self):
        """Подтяжка из АТС не должна быть второй копией логики Oktell/Binotel:
        у Oktell там ловушка с путём к записи, из-за которой исходящие молча
        терялись."""
        self.assertIn("@app.route('/api/ai-qa/pull-call'", self.api_source)
        node = next(item for item in source_cache.parse(self.api_source).body
                    if isinstance(item, ast.FunctionDef) and item.name == "api_ai_qa_pull_call")
        body = ast.get_source_segment(self.api_source, node)
        self.assertIn("_oktell_random_call(", body)
        self.assertIn("_binotel_random_call(", body)
        self.assertIn("_ai_qa_guard()", body)

    def test_departments_route_feeds_the_selector(self):
        self.assertIn("@app.route('/api/ai-qa/departments'", self.api_source)

    def test_every_scoped_route_resolves_the_department(self):
        """Ручка, забывшая отдел, показала бы главе СЗоВ данные всех отделов."""
        scoped = {
            "api_ai_qa_review_queue", "api_ai_qa_evaluations", "api_ai_qa_stats",
            "api_ai_qa_random_call", "api_ai_qa_random_chat", "api_ai_qa_chat_overview",
            # Справочник фильтров тоже показывает людей отдела: забыв здесь
            # department, он предложил бы главе СЗоВ выбрать сотрудника Тез КЦ.
            "api_ai_qa_filter_options",
            # Точечный подбор ищет по данным отдела: журнал, пул АТС, переписка.
            "api_ai_qa_find",
        }
        functions = {
            node.name: ast.get_source_segment(self.api_source, node)
            for node in source_cache.parse(self.api_source).body
            if isinstance(node, ast.FunctionDef) and node.name in scoped
        }
        self.assertEqual(set(functions), scoped, "ручки раздела переименованы?")
        for name, body in functions.items():
            with self.subTest(route=name):
                self.assertIn("_ai_qa_requested_department(requester_id)", body)
                self.assertIn("department=department", body)


class WritePathDepartmentTests(unittest.TestCase):
    """У главы отдела ось направлений НЕ ограничена (None = весь свой отдел),
    поэтому на записи отдел надо сверять отдельно — иначе глава СЗоВ правил бы
    шкалу и разборы Тез КЦ, передав чужой direction_id."""

    @classmethod
    def setUpClass(cls):
        cls.api_source = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")

    def _guard(self, allowed, direction_department):
        namespace = {
            "logging": SimpleNamespace(exception=lambda *a, **k: None),
            "call_qa_config": SimpleNamespace(connect_ro=lambda: None),
            "_ai_qa_department_scope": lambda uid: allowed,
            "_ai_qa_direction_department_code": lambda did: direction_department,
        }
        return _load_function(self.api_source, "_ai_qa_direction_department_allowed",
                              namespace)

    def test_unrestricted_viewer_passes(self):
        self.assertTrue(self._guard(None, "tez")(1, 84))

    def test_own_department_direction_passes(self):
        self.assertTrue(self._guard(["szov"], "szov")(4, 69))

    def test_foreign_department_direction_is_refused(self):
        self.assertFalse(self._guard(["szov"], "tez")(4, 84))

    def test_direction_without_a_department_is_refused(self):
        """Пустой код отдела — не «разрешить на всякий случай»."""
        self.assertFalse(self._guard(["szov"], "")(4, 999))
        self.assertFalse(self._guard(["szov"], "szov")(4, None))

    def test_viewer_without_departments_is_refused(self):
        self.assertFalse(self._guard([], "szov")(9, 69))

    def test_write_routes_apply_the_guard(self):
        routes = ("api_ai_qa_criteria_config", "api_ai_qa_adjudicate")
        functions = {
            node.name: ast.get_source_segment(self.api_source, node)
            for node in source_cache.parse(self.api_source).body
            if isinstance(node, ast.FunctionDef) and node.name in routes
        }
        self.assertEqual(set(functions), set(routes))
        for name, body in functions.items():
            with self.subTest(route=name):
                self.assertIn("_ai_qa_direction_department_allowed(requester_id", body)

    def test_direction_department_resolves_through_the_live_row(self):
        """Архивная версия шкалы отдел не хранит отдельно — сводим к живой строке."""
        self.assertIn("live.id = COALESCE(d.canonical_id, d.id)", self.api_source)


class SubjectByIdTests(unittest.TestCase):
    """Открытие карточки ПО ID — вторая ось доступа обязательна.

    У главы отдела скоуп по направлениям не ограничен (None), и call_in_scope при
    None пропускает всё: без проверки отдела глава СЗоВ открывал бы карточку
    Тез КЦ, подставив её id в адрес.
    """

    @classmethod
    def setUpClass(cls):
        cls.api_source = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")

    def test_card_route_checks_the_department(self):
        node = next(item for item in source_cache.parse(self.api_source).body
                    if isinstance(item, ast.FunctionDef) and item.name == "api_ai_qa_call")
        body = ast.get_source_segment(self.api_source, node)
        self.assertIn("call_in_scope(call_id, scope, subject)", body)
        self.assertIn("_ai_qa_direction_department_allowed(", body)
        self.assertIn("subject_direction_id(call_id, subject)", body)

    def test_subject_direction_is_resolved_per_kind(self):
        from call_qa import api, config
        # Функция обязана уметь все виды: иначе карточка нового вида падала бы
        # на проверке отдела, а не открывалась.
        for kind in config.SUBJECT_KINDS:
            with self.subTest(subject=kind):
                self.assertIn(kind, api._SCOPE_SQL)
        with self.assertRaises(ValueError):
            api.subject_direction_id(1, "nope")


class VerifierChatsPerimeterTests(unittest.TestCase):
    """«Чаты Верификаторов» — раздел ОТДЕЛА ПРОДАЖ, и его периметр не выводится
    из аудитории «ИИ-оценки».

    Вывод был верен, пока в «ИИ-оценке» жил один отдел продаж. С расширением на
    СЗоВ и Тез КЦ он молча отдал бы переписку Wazzup главе Тез КЦ и
    супервайзерам СЗоВ/Тез — у них своя переписка в других разделах.
    """

    @classmethod
    def setUpClass(cls):
        cls.api_source = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")
        cls.app = (ROOT / "src" / "App.jsx").read_text(encoding="utf-8-sig")

    def test_backend_guard_lists_its_own_perimeter(self):
        node = next(item for item in source_cache.parse(self.api_source).body
                    if isinstance(item, ast.FunctionDef)
                    and item.name == "_verifier_chats_guard")
        body = ast.get_source_segment(self.api_source, node)
        self.assertNotIn("return _ai_qa_guard()", body)
        self.assertIn("VERIFIER_CHATS_HEAD_DEPARTMENT_CODES", body)
        self.assertIn("_department_code_of_user(requester_id) == 'op'", body)

    def test_wazzup_episode_routes_require_the_sales_department(self):
        """Эпизоды Верификаторов — данные ОП, и по отделу эти ручки не
        фильтруют вовсе. Гарда «ИИ-оценки» после расширения раздела на СЗоВ и
        Тез КЦ туда пропускает их главу и СВ."""
        routes = ("api_wazzup_episodes", "api_wazzup_episode",
                  "api_wazzup_episodes_rebuild")
        functions = {
            node.name: ast.get_source_segment(self.api_source, node)
            for node in source_cache.parse(self.api_source).body
            if isinstance(node, ast.FunctionDef) and node.name in routes
        }
        self.assertEqual(set(functions), set(routes))
        for name, body in functions.items():
            with self.subTest(route=name):
                self.assertIn("_op_episodes_guard()", body)
                self.assertNotIn("_ai_qa_guard()", body)
        guard = next(node for node in source_cache.parse(self.api_source).body
                     if isinstance(node, ast.FunctionDef)
                     and node.name == "_op_episodes_guard")
        guard_body = ast.get_source_segment(self.api_source, guard)
        self.assertIn("_ai_qa_department_scope(requester_id)", guard_body)
        self.assertIn("OP_DEPARTMENT_CODE not in allowed", guard_body)

    def test_perimeter_excludes_tez_on_both_sides(self):
        """Тез КЦ в переписку Верификаторов не входит, маркетинг — входит.

        Глава маркетинга читал её и до правки: это разборы звонков ОП, а он их
        наблюдатель. Рядовой наблюдатель «Маркетинга» вычитается отдельно."""
        self.assertIn(
            "VERIFIER_CHATS_HEAD_DEPARTMENT_CODES = frozenset({'op', 'szov', 'marketing'})",
            self.api_source)
        self.assertIn(
            "const VERIFIER_CHATS_HEAD_DEPARTMENT_CODES = new Set(['op', 'szov', 'marketing']);",
            self.app)
        # Сверяем именно ПРИСВАИВАНИЕ, а не первое упоминание имени: выше него
        # стоит пояснение, в котором Тез КЦ назван законно.
        for source in (self.api_source, self.app):
            marker = "VERIFIER_CHATS_HEAD_DEPARTMENT_CODES = "
            listing = source[source.index(marker):]
            listing = listing[:listing.index(")")]
            self.assertNotIn("tez", listing)


class PullCallTests(unittest.TestCase):
    """Подтяжка звонка из АТС: та же машинерия, что у журнала, но своё окно."""

    @classmethod
    def setUpClass(cls):
        cls.api_source = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")
        cls.node = next(item for item in source_cache.parse(cls.api_source).body
                        if isinstance(item, ast.FunctionDef)
                        and item.name == "api_ai_qa_pull_call")
        cls.body = ast.get_source_segment(cls.api_source, cls.node)

    def test_period_has_a_default(self):
        """Обе АТС требуют период, а раздел его не спрашивает: без умолчания
        кнопка отвечала бы «Укажите период» ВСЕГДА."""
        self.assertIn("AI_QA_PULL_CALL_DAYS", self.body)
        self.assertIn("ZoneInfo('Asia/Almaty')", self.body)
        self.assertIn("AI_QA_PULL_CALL_DAYS = _env_int('AI_QA_PULL_CALL_DAYS', 7",
                      self.api_source)

    def test_pbx_is_chosen_by_the_operators_own_department(self):
        """Журнал выбирает АТС по оператору; пара «отдел из запроса + чужой
        оператор» ушла бы не в ту АТС."""
        self.assertIn("db.get_user_department(operator_id)", self.body)
        self.assertIn("Оператор не из выбранного отдела", self.body)

    def test_binotel_gets_a_duration_window(self):
        """У Oktell окно берётся из настроек «Деления звонков», у Binotel такого
        источника нет — без умолчания в пул уезжал бы односекундный звонок."""
        self.assertIn("db.get_call_distribution_settings()", self.body)
        self.assertIn("min_duration_sec", self.body)

    def test_operator_pick_skips_chat_only_directions(self):
        node = next(item for item in source_cache.parse(self.api_source).body
                    if isinstance(item, ast.FunctionDef)
                    and item.name == "_ai_qa_department_operator_candidates")
        body = ast.get_source_segment(self.api_source, node)
        # По МОДЕЛИ, а не по «чатовой семье»: у Тез КЦ «ТП линия» входит в семью
        # (её чат оценивается по шкале «ТП чат»), но её операторы и звонят —
        # вычитание по семье убрало бы 11 из 18 действующих операторов ТЭЗ.
        self.assertIn("<> 'chat_manager'", body)
        # Именно ВЫЗОВА быть не должно — в пояснении имя упоминается законно.
        self.assertNotIn("chat_direction_family(cur", body)
        self.assertIn("NOT IN ('fired', 'dismissal')", body)

    def test_directory_failure_is_not_reported_as_no_operators(self):
        self.assertIn("Справочник сотрудников недоступен", self.body)
        self.assertIn("503", self.body)

    def test_auto_pick_tries_more_than_one_operator(self):
        """У трети кандидатов СЗоВ в семидневном окне записей нет вовсе, и одна
        попытка делала кнопку рулеткой: «Из АТС» срабатывала через раз."""
        self.assertIn("_ai_qa_department_operator_candidates(", self.body)
        self.assertIn("AI_QA_PULL_CALL_MAX_OPERATORS", self.body)
        self.assertIn("AI_QA_PULL_CALL_MAX_OPERATORS = _env_int(", self.api_source)
        # Перебор — это цикл по кандидатам, а не повтор одного и того же.
        node = next(item for item in ast.walk(self.node) if isinstance(item, ast.For))
        self.assertEqual(node.target.id, "operator_id")

    def test_only_an_empty_window_moves_on_to_the_next_operator(self):
        """404 — «у этого пусто», её лечит следующий человек. 502/503 — авария
        самой АТС, и перебор превратил бы один сбой в десять запросов к ней."""
        self.assertIn("status != 404", self.body)
        self.assertIn("explicit_operator", self.body)
        # Авария АТС кандидатом не лечится: пропускаемых кодов ровно один.
        self.assertIn("AI_QA_PULL_SKIPPABLE_CODES = frozenset({'no_sip'})", self.api_source)

    def test_unusable_operator_is_skipped_instead_of_aborting_the_sweep(self):
        """Сотрудник без внутреннего номера — не авария, а «этот не годится».

        Пока перебор выходил на ЛЮБОМ не-404, один такой человек в случайной
        выборке обрывал всё: кнопка отвечала «У оператора не указан внутренний
        номер» про того, кого никто не выбирал."""
        self.assertIn("AI_QA_PULL_SKIPPABLE_CODES", self.body)
        self.assertIn("_ai_qa_pull_response_code(response)", self.body)
        self.assertIn('"code": "no_sip"', self.api_source)

    def test_pull_takes_the_hangup_side_only_for_the_chosen_day(self):
        """Сторона завершения разговора берётся логином в кабинет Binotel и двумя
        CSV-экспортами. Экспорт всего периода на каждого проверяемого кандидата и
        делал «Из АТС» у Тез КЦ висящей кнопкой, а без стороны ИИ не знает, кто
        положил трубку. Поэтому раздел берёт её за ДЕНЬ выбранного звонка."""
        self.assertIn("fetch_end_parties=False", self.body)
        self.assertIn("fetch_end_parties=True", self.api_source)
        node = next(item for item in source_cache.parse(self.api_source).body
                    if isinstance(item, ast.FunctionDef) and item.name == "_binotel_random_call")
        random_call = ast.get_source_segment(self.api_source, node)
        self.assertIn("if party == 'unknown' and not fetch_end_parties:", random_call)
        # с потолком ожидания, и один промолчавший кабинет больше не ждём
        self.assertIn("_binotel_panel_day_end_parties(\n                    day_iso, BINOTEL_PANEL_WAIT_PULL_S)",
                      random_call)
        self.assertIn("None not in day_parties.values()", random_call)

    def test_cdr_pulls_carry_the_queue_hangup_side(self):
        """У ОП сторона лежит в касании (журнал очереди станции, у входящих) —
        каждая подтяжка CDR кладёт её в пул, а не 'unknown' наглухо."""
        for name in ("_cdr_import_touch", "_cdr_random_call", "_ai_qa_sample_cdr_import"):
            node = next(item for item in source_cache.parse(self.api_source).body
                        if isinstance(item, ast.FunctionDef) and item.name == name)
            body = ast.get_source_segment(self.api_source, node)
            with self.subTest(name=name):
                self.assertIn(".get('hangup_side') or 'unknown'", body)
                self.assertNotIn("call_end_party='unknown'", body)

    def test_empty_window_and_exhausted_pool_are_told_apart(self):
        """«Звонков нет» лечится периодом пошире, «все уже подтянуты» — нет."""
        self.assertIn('"code": "pool_exhausted"', self.body)
        self.assertIn('"code": "empty_window"', self.body)

    def test_explicit_operator_is_never_silently_replaced(self):
        """Назвали человека — отвечаем про НЕГО, а не подсовываем соседа."""
        self.assertIn("explicit_operator", self.body)
        for refusal in ("Оператор не найден", "Оператор не из выбранного отдела",
                        "Этот оператор вне ваших направлений",
                        "Нет доступа к этому оператору"):
            with self.subTest(refusal=refusal):
                self.assertIn(refusal, self.body)

    def test_exhausted_pool_says_how_many_were_checked(self):
        """Голое «звонков нет» читалось как случайный сбой кнопки."""
        self.assertIn("проверенных операторов", self.body)
        self.assertIn("{date_from} — {date_to}", self.body)

    def test_default_window_fits_the_binotel_limit(self):
        """Окно включает ОБА крайних дня. `today - 7` — это восемь суток, а
        Binotel сверяет секунды с MAX_WINDOW_DAYS * 86400: 691199 против 604800,
        то есть КАЖДЫЙ клик «Из АТС» у Тез КЦ упирался в безусловный 400."""
        self.assertIn("timedelta(days=window_days - 1)", self.body)
        self.assertIn("tez_binotel_calls.MAX_WINDOW_DAYS", self.body)
        self.assertNotIn("timedelta(days=AI_QA_PULL_CALL_DAYS)", self.body)

    def test_default_window_arithmetic_matches_the_guard(self):
        """Считаем ровно то же, что считает _binotel_random_call."""
        from tez import binotel_calls as tez_binotel_calls
        from datetime import date, timedelta
        window_days = min(7, tez_binotel_calls.MAX_WINDOW_DAYS)
        today = date(2026, 9, 8)
        start, stop = tez_binotel_calls._day_bounds_unix(
            (today - timedelta(days=window_days - 1)).strftime("%Y-%m-%d"),
            today.strftime("%Y-%m-%d"), "Asia/Almaty")
        self.assertLessEqual(stop - start,
                             tez_binotel_calls.MAX_WINDOW_DAYS * 86400)
        # А прежнее умолчание границу пробивало — сторожим, чтобы не вернули.
        old_start, old_stop = tez_binotel_calls._day_bounds_unix(
            (today - timedelta(days=7)).strftime("%Y-%m-%d"),
            today.strftime("%Y-%m-%d"), "Asia/Almaty")
        self.assertGreater(old_stop - old_start,
                           tez_binotel_calls.MAX_WINDOW_DAYS * 86400)

    def test_candidates_match_the_pbx_resolver_and_exclude_absentees(self):
        """Круг кандидатов обязан совпадать с тем, из которого строится lookup
        АТС (`db.get_all_operators()` → `WHERE u.role = 'operator'`), иначе СВ,
        выросший из оператора, даёт «звонков нет» при живых звонках. И «не
        уволен» — ещё не «работает»: bs/больничный/отпуск тратили жребий зря."""
        node = next(item for item in source_cache.parse(self.api_source).body
                    if isinstance(item, ast.FunctionDef)
                    and item.name == "_ai_qa_department_operator_candidates")
        body = ast.get_source_segment(self.api_source, node)
        self.assertIn("COALESCE(u.role, '') = 'operator'", body)
        self.assertIn("COALESCE(u.status, '') IN ('working', '')", body)

    def test_candidate_query_is_ordered_randomly_and_limited(self):
        node = next(item for item in source_cache.parse(self.api_source).body
                    if isinstance(item, ast.FunctionDef)
                    and item.name == "_ai_qa_department_operator_candidates")
        body = ast.get_source_segment(self.api_source, node)
        self.assertIn("ORDER BY random() LIMIT %s", body)
        # Порядок именно случайный: LIMIT по id всегда давал бы одних и тех же.
        self.assertNotIn("ORDER BY random() LIMIT 1", body)

    def test_section_pulls_are_distinguishable_in_the_pool(self):
        """Журнальная кнопка и раздел пишут в ОДИН пул imported_calls."""
        self.assertIn("AI_QA_PULL_CALL_SOURCE = 'aiqa'", self.api_source)
        self.assertIn("source=AI_QA_PULL_CALL_SOURCE", self.body)
        self.assertIn('notes=f"{source}:{requester_id}:oktell"', self.api_source)
        self.assertIn('notes=f"{source}:{requester_id}:binotel"', self.api_source)

    def test_journal_endpoint_still_uses_the_extracted_helper(self):
        """Ветку Oktell вынесли из журнальной ручки — она обязана её вызывать."""
        node = next(item for item in source_cache.parse(self.api_source).body
                    if isinstance(item, ast.FunctionDef)
                    and item.name == "fetch_random_evaluation_call")
        body = ast.get_source_segment(self.api_source, node)
        self.assertIn("_oktell_random_call(", body)
        self.assertIn("_binotel_random_call(", body)
        # Журнал не должен задавать маркер раздела.
        self.assertNotIn("AI_QA_PULL_CALL_SOURCE", body)

    def test_extracted_helper_has_no_free_variables_from_its_old_caller(self):
        """Вырезанное тело не должно опираться на локальные переменные ручки."""
        node = next(item for item in source_cache.parse(self.api_source).body
                    if isinstance(item, ast.FunctionDef)
                    and item.name == "_oktell_random_call")
        body = ast.get_source_segment(self.api_source, node)
        for leaked in ("data.get(", "requester["):
            with self.subTest(name=leaked):
                self.assertNotIn(leaked, body)


class DeleteGuardTests(unittest.TestCase):
    """Удаление звонка из пула не должно уносить субъект оценки ИИ."""

    @classmethod
    def setUpClass(cls):
        cls.api_source = (source_cache.monolith_flat_path()).read_text(encoding="utf-8-sig")

    def test_ai_evaluated_imported_call_cannot_be_deleted(self):
        node = next(item for item in source_cache.parse(self.api_source).body
                    if isinstance(item, ast.FunctionDef)
                    and item.name == "delete_draft_evaluation")
        body = ast.get_source_segment(self.api_source, node)
        self.assertIn("ai_review_cache", body)
        self.assertIn("ai_evaluation_runs", body)
        self.assertIn("'imported_call'", body)
        self.assertIn("Звонок оценён ИИ", body)


class ExpiredChatTests(unittest.TestCase):
    """Оценённая переписка обязана открываться и после ретеншна сообщений.

    У эпизода Wazzup есть заморожённый транскрипт, у ChatApp и Chat2Desk — нет.
    Без запаса УЖЕ ОЦЕНЁННАЯ карточка перестала бы открываться навсегда.
    """

    def test_frozen_transcript_is_consulted_before_refusing(self):
        api_source = (ROOT / "call_qa" / "api.py").read_text(encoding="utf-8")
        node = next(item for item in source_cache.parse(api_source).body
                    if isinstance(item, ast.FunctionDef)
                    and item.name == "_resolve_wz_episode_source")
        body = ast.get_source_segment(api_source, node)
        self.assertIn("except subjects_mod.SubjectNotEvaluable:", body)
        self.assertIn("runtime_store.get_latest_transcript(", body)
        # Ничего не нашли — отказ остаётся отказом, а не пустой оценкой.
        self.assertIn("raise", body)


class RollingDeployTests(unittest.TestCase):
    def test_conflict_target_mismatch_counts_as_schema_compat(self):
        """Окно раскатки: новый инстанс сменил ключ ai_transcript_cache, старый
        ещё делает ON CONFLICT по прежнему составу колонок -> 42P10. Без этого
        кода запись падала бы 500-й ПОСЛЕ уже оплаченного распознавания."""
        from call_qa.evaluation import runtime_store

        class _Exc(Exception):
            pgcode = "42P10"

        self.assertTrue(runtime_store.is_schema_compat_error(_Exc()))


class SnapshotNormaliserTests(unittest.TestCase):
    """Снапшот и сырые сообщения одного источника обязаны давать одно и то же.

    Иначе ретеншн сообщений сам по себе менял бы транскрипт и балл.
    """

    def _subject(self):
        return {"kind": "ca_episode", "id": 1, "license_id": 72861,
                "messenger_type": "whatsapp", "chat_id": "77001112233",
                "channel_id": "72861:whatsapp", "operator": "Иванов Иван",
                "operator_user_id": 42, "contact_name": "Клиент",
                "messages": [
                    {"id": "m1", "type": "from_client", "text": "вопрос",
                     "created": "2026-09-01T10:00:00"},
                    {"id": "m2", "type": "to_client", "text": "ответ",
                     "created": "2026-09-01T10:01:00", "author": "Иванов Иван"},
                    {"id": "m3", "type": "to_client", "text": "чужая реплика",
                     "created": "2026-09-01T10:02:00", "author": "Петров Пётр"},
                ]}

    def test_chatapp_snapshot_keeps_the_per_message_author(self):
        """Порог атрибуции допускает до 10% ответов ДРУГОГО сотрудника, и без
        автора его реплики подписались бы оцениваемым оператором."""
        from call_qa import subjects

        subject = self._subject()
        messages = subjects._snapshot_messages(
            subject, prefix="ca:72861:whatsapp:77001112233:",
            channel_id=subject["channel_id"], chat_id=subject["chat_id"], authored=True)
        own = [m for m in messages if m["user_id"] == 42]
        foreign = [m for m in messages if m["is_echo"] and m["user_id"] is None]
        self.assertEqual(len(own), 1, "свой ответ ровно один")
        self.assertEqual(len(foreign), 1, "реплика другого сотрудника не своя")
        self.assertEqual(foreign[0]["matched_name"], "Петров Пётр")

    def test_chatapp_snapshot_uses_the_same_attachment_namespace_as_raw(self):
        """Иначе одно вложение расшифровывалось бы дважды, под двумя ключами."""
        from call_qa import subjects

        subject = self._subject()
        messages = subjects._snapshot_messages(
            subject, prefix="ca:72861:whatsapp:77001112233:",
            channel_id=subject["channel_id"], chat_id=subject["chat_id"], authored=True)
        for message in messages:
            with self.subTest(message_id=message["message_id"]):
                self.assertTrue(message["message_id"].startswith("ca:72861:whatsapp:"))

    def test_chat2desk_has_no_author_and_attributes_every_reply_to_the_request_owner(self):
        from call_qa import subjects

        subject = {"kind": "c2d_snapshot", "id": 7, "request_id": 99,
                   "operator": "Сидоров", "operator_user_id": 5,
                   "channel_name": "WhatsApp", "contact_name": "Клиент",
                   "messages": [{"id": 1, "type": "to_client", "text": "ответ",
                                 "created": "2026-09-01T10:00:00"}]}
        messages = subjects._c2d_snapshot_messages(subject)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["user_id"], 5)
        self.assertTrue(messages[0]["message_id"].startswith("c2d:"))


class BatchChatStageTests(unittest.TestCase):
    """Пакетный прогон переписки не должен быть «только Wazzup»."""

    @classmethod
    def setUpClass(cls):
        cls.source = (ROOT / "call_qa" / "batch_eval.py").read_text(encoding="utf-8")

    def test_chat_stages_take_the_subject_kind(self):
        import inspect

        from call_qa import batch_eval

        for name in ("media_batch_stage", "episode_transcript_stage"):
            with self.subTest(function=name):
                signature = inspect.signature(getattr(batch_eval, name))
                self.assertIn("subject_kind", signature.parameters)
        # Диспетчер отправляет ВСЕ виды переписки в эпизодную стадию: у заявок
        # Chat2Desk и эпизодов ChatApp audio_path=None, и аудио-стадия свалилась
        # бы на скачивании записи.
        self.assertIn("if subject_kind in config.CHAT_SUBJECT_KINDS:", self.source)

    def test_batch_fingerprint_carries_subject_and_department(self):
        """Иначе прогон СЗоВ подписан промптом ЗВОНКА ОТДЕЛА ПРОДАЖ, и открытие
        карточки не нашло бы его — оценило бы заново за деньги."""
        self.assertIn("department_code = _direction_department_code(", self.source)
        self.assertIn("subject_kind=subject_kind,\n"
                      "                department=department_code,", self.source)

    def test_batch_sends_the_prompt_it_signed(self):
        """Отпечаток считался с отделом, а тело запроса уходило БЕЗ него: подпись
        обещала контакт-центр, а модель получала «контролёр качества звонков
        отдела продаж». Отдел обязан дойти и до первого прохода, и до добивки."""
        self.assertIn("subject_kind=subject_kind, department=department_code,",
                      self.source)
        self.assertIn('department=entry.get("department")', self.source)

    def test_batch_takes_the_chat_scale_from_the_criteria_direction(self):
        """У ТЭЗ оператор числится на «ТП линия», а чат оценивается по «ТП чат».
        Без подмены батч подписывал прогон шкалой линии, а карточка считала
        отпечаток по шкале чата — совпасть они не могли никогда."""
        self.assertIn('criteria_direction_id = subjects_mod.scale_direction_id({**call, "kind": subject_kind})',
                      self.source)
        self.assertIn("info = get_dir(criteria_direction_id)", self.source)

    def test_imported_call_is_refused_rather_than_silently_wrong(self):
        self.assertIn("пакетная оценка звонков из АТС (imported_call) не поддержана",
                      self.source)


class RetentionTests(unittest.TestCase):
    """Ретеншн не должен уносить субъект уже сделанной оценки ИИ."""

    @classmethod
    def setUpClass(cls):
        cls.database_source = (source_cache.database_flat_path()).read_text(encoding="utf-8-sig")

    def test_ai_evaluated_chat2desk_snapshot_survives_retention(self):
        """Для переписки СЗоВ снапшот — САМ субъект оценки. Его удаление не
        обнулило бы ссылку, как у человеческой оценки, а увело бы оценку из
        очереди и списка целиком: выборки соединяются с таблицей субъекта."""
        node = next(item for item in source_cache.parse(self.database_source).body
                    if isinstance(item, ast.ClassDef))
        cleanup = next(item for item in node.body
                       if isinstance(item, ast.FunctionDef)
                       and item.name == "cleanup_c2d_eval_data")
        body = ast.get_source_segment(self.database_source, cleanup)
        self.assertIn("DELETE FROM c2d_chat_snapshots s", body)
        for table in ("ai_evaluation_runs", "ai_evaluation_meta", "ai_review_cache"):
            with self.subTest(table=table):
                self.assertIn(table, body)
                self.assertIn("'c2d_snapshot'", body)


class BatchSelectionTests(unittest.TestCase):
    """Пакетный прогон — платный, поэтому новый отдел включается ЯВНО."""

    @classmethod
    def setUpClass(cls):
        cls.source = (ROOT / "call_qa" / "batch_eval.py").read_text(encoding="utf-8")

    def test_department_defaults_to_sales(self):
        from call_qa import batch_eval, config
        import inspect

        for name in ("select_calls", "select_episodes"):
            with self.subTest(function=name):
                signature = inspect.signature(getattr(batch_eval, name))
                self.assertEqual(signature.parameters["department"].default,
                                 config.OP_DEPARTMENT_CODE)
        self.assertIn('default=config.OP_DEPARTMENT_CODE', self.source)

    def test_chat_selection_is_per_source_not_always_wazzup(self):
        """Раньше выборка всегда читала wazzup_episodes, и для СЗоВ и Тез КЦ
        отдавала бы 0 строк — молча, как «нечего оценивать»."""
        self.assertIn("_select_c2d_snapshots", self.source)
        self.assertIn("chatapp_episodes", self.source)
        self.assertIn("config.chat_subject_kind(department)", self.source)

    def test_subject_and_department_must_agree(self):
        self.assertIn("ap.error(f\"у отдела «{department}» источник переписки —", self.source)


class FrontendTests(unittest.TestCase):
    """Фронт узнаёт чат по общему модулю, а не по литералу 'wz_episode'."""

    @classmethod
    def setUpClass(cls):
        cls.dir = ROOT / "src" / "components" / "call_qa"
        cls.app = (ROOT / "src" / "App.jsx").read_text(encoding="utf-8-sig")

    def test_shared_module_lists_every_chat_source(self):
        source = (self.dir / "subjects.js").read_text(encoding="utf-8")
        for kind in ("wz_episode", "c2d_snapshot", "ca_episode"):
            self.assertIn(kind, source)
        for department in ("op", "szov", "tez"):
            self.assertIn(f"{department}:", source)

    def test_no_component_compares_against_a_bare_chat_literal(self):
        """Сравнение с одной строкой открывало бы заявку СЗоВ как звонок."""
        for path in sorted(self.dir.glob("*.jsx")):
            source = path.read_text(encoding="utf-8")
            with self.subTest(component=path.name):
                self.assertNotIn("= 'wz_episode'", source)
                self.assertNotIn('subject="wz_episode"', source)

    def test_selector_is_rendered_only_when_more_than_one_department_is_open(self):
        source = (self.dir / "CallQaView.jsx").read_text(encoding="utf-8")
        self.assertIn("/api/ai-qa/departments", source)
        self.assertIn("canSwitchDepartment", source)
        self.assertIn("departmentOptions.length > 1", source)
        # Открытая карточка принадлежит прежнему отделу — её надо закрыть.
        self.assertIn("const changeDepartment", source)

    def test_every_section_request_carries_the_department(self):
        for name in ("CallQaView.jsx", "ChatQueue.jsx", "EvaluationsList.jsx",
                     "QaDashboard.jsx"):
            source = (self.dir / name).read_text(encoding="utf-8")
            with self.subTest(component=name):
                self.assertIn("department ? { department } : {}", source)

    def test_frontend_perimeter_mirrors_the_backend(self):
        self.assertIn("const AI_QA_SUBJECT_DEPARTMENT_CODES = new Set(['op', 'szov', 'tez'])",
                      self.app)
        # СВ трёх отделов — отдельный предикат: исходный переиспользован
        # в «Настройках SIP» и «Касаниях», расширять его нельзя.
        self.assertIn("const isAiQaSupervisor", self.app)
        self.assertIn("isAiQaSupervisor(userLike) ||", self.app)
        # Глобальный админ — ради него и добавлен селектор.
        self.assertIn("(normalizeRole(userLike?.role) === 'admin' && !isDepartmentHead(userLike)) ||",
                      self.app)

    def test_sidebar_item_reaches_supervisors_of_the_new_departments(self):
        """Пункт продублирован в трёх ветвях сайдбара; в «менеджерской» стоит
        сырое условие, а не общий предикат, поэтому СВ СЗоВ и Тез КЦ не увидел
        бы пункта вовсе — только по URL."""
        self.assertGreaterEqual(self.app.count("handleSidebarViewNavigation(e, 'ai_qa')"), 3)
        self.assertIn("(isAiQaDepartmentHead(user) || isAiQaSupervisor(user)) && (", self.app)

    def test_verifier_chats_stay_a_sales_section(self):
        """«Чаты Верификаторов» — переписка Wazzup отдела продаж; СВ СЗоВ и
        Тез КЦ она не нужна, у них свои разделы."""
        self.assertIn("(isAiQaDepartmentHead(user) || isOpSalesSupervisorForAiQa(user)) && (",
                      self.app)


if __name__ == "__main__":
    unittest.main()
