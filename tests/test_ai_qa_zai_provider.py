"""Контракт третьего провайдера оценки — Z.ai (GLM), штатного с 28.08.2026.

Проверяется ровно то, на чём этот путь может сломаться МОЛЧА, и каждый случай здесь —
не гипотеза, а поведение, снятое запросами на 140 звонках Основа ОП:

* выбор провайдера по имени модели и подпись составного тега `bulk+hard`;
* уровень рассуждений уходит в КАЖДЫЙ запрос (у GLM «мышление» не отключается вовсе,
  а вендорское умолчание `max` — худшее по качеству и в пять раз дороже);
* строгая JSON-схема в запрос НЕ уходит: Z.ai её принимает, но не соблюдает, и ответ
  приезжает обёрнутым в markdown-ограду;
* пустой content — это НЕУДАЧА, а не пустая оценка: молча вернув {}, мы записали бы
  звонку зачёт по всем критериям;
* токены рассуждений УЖЕ включены в completion_tokens — прибавлять их значило бы
  удвоить счёт;
* себестоимость считается по префиксу ZAI_, а не по ставкам Claude (разница в 100 раз
  по выходному токену).
"""
import ast
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from call_qa import api, config, llm, providers
from call_qa.evaluation import runtime_store
from tests import source_cache


SCHEMA = {
    "type": "object",
    "properties": {
        "per_criterion": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "idx": {"type": "integer"},
                "verdict": {"type": "string",
                            "enum": ["Correct", "Incorrect", "N/A", "Deficiency"]},
            },
            "required": ["idx", "verdict"],
            "additionalProperties": False,
        }},
    },
    "required": ["per_criterion"],
    "additionalProperties": False,
}


class ProviderSelectionTests(unittest.TestCase):
    def test_glm_goes_to_zai(self):
        self.assertEqual(providers.provider_for("glm-5.3-flash"), providers.ZAI)
        self.assertEqual(providers.provider_for("gemini-3.7-flash"), providers.VERTEX)
        self.assertEqual(providers.provider_for("claude-opus-4-8"), providers.ANTHROPIC)
        self.assertEqual(providers.provider_for(""), providers.ANTHROPIC)

    def test_composite_tag_is_resolved(self):
        """В базе модель лежит тегом bulk+hard, и подпись прогона обязана совпасть
        с тем, кто на самом деле считал."""
        self.assertEqual(
            providers.provider_for_tag("glm-5.3-flash+glm-5.3-flash"), providers.ZAI)

    def test_mixed_tag_counts_as_anthropic(self):
        # Смешанная пара — не штатный режим; подписываем прежним провайдером, а не
        # объявляем прогон целиком чужим. Заодно страховка от «эскалация ушла в
        # Anthropic, а журнал говорит zai».
        self.assertEqual(
            providers.provider_for_tag("glm-5.3-flash+claude-opus-4-8"), providers.ANTHROPIC)
        self.assertEqual(
            providers.provider_for_tag("glm-5.3-flash+gemini-3.7-flash"), providers.ANTHROPIC)


class BodyTests(unittest.TestCase):
    def _body(self, **kw):
        return llm.build_body(model="glm-5.3-flash", system="СИСТЕМА",
                              user="ТЕКСТ", schema=SCHEMA, **kw)

    def test_llm_dispatches_to_zai_by_model_name(self):
        self.assertEqual(self._body()["_provider"], providers.ZAI)

    def test_reasoning_effort_is_always_sent(self):
        """У GLM-5.3-Flash «мышление» не отключается (400, код 1210), а умолчание
        вендора `max` даёт 388 с и 18 626 выходных токенов на звонок при худшем
        качестве. Уровень обязан уходить в каждый запрос явно."""
        payload = self._body()["payload"]
        self.assertEqual(payload["reasoning_effort"], config.ZAI_REASONING_EFFORT)
        self.assertIn(config.ZAI_REASONING_EFFORT, ("low", "high", "max"))

    def test_reasoning_effort_can_be_overridden_per_call(self):
        self.assertEqual(self._body(thinking="low")["payload"]["reasoning_effort"], "low")

    def test_foreign_thinking_values_fall_back_to_config(self):
        """`thinking` у Vertex — число (бюджет токенов), у media.py — словарь
        {'type': 'disabled'}. Без фильтра сюда приехала бы строка «{'type':
        'disabled'}», Z.ai ответил бы 400 кодом 1210, и выглядело бы это как
        поломка модели, а не как чужой параметр не в том поле."""
        for foreign in (0, 1024, {"type": "disabled"}, "medium", "none", ""):
            with self.subTest(foreign=foreign):
                self.assertEqual(self._body(thinking=foreign)["payload"]["reasoning_effort"],
                                 config.ZAI_REASONING_EFFORT)

    def test_strict_schema_is_not_sent(self):
        """Z.ai принимает json_schema+strict, но не соблюдает: ответ приезжает в
        ```json-ограде и разбор падает. Работает только json_object, а сама схема
        описана в системном промпте оценщика."""
        payload = self._body()["payload"]
        self.assertEqual(payload["response_format"], {"type": "json_object"})
        self.assertNotIn("json_schema", json.dumps(payload))

    def test_system_goes_into_messages(self):
        payload = self._body()["payload"]
        self.assertEqual(payload["messages"][0], {"role": "system", "content": "СИСТЕМА"})
        self.assertEqual(payload["messages"][1], {"role": "user", "content": "ТЕКСТ"})

    def test_cache_flags_are_ignored(self):
        """Кеш промпта у Z.ai автоматический (попадание в 90 % запросов на прогоне
        140 звонков) — настраивать нечего, и лишних ключей в теле быть не должно."""
        body = self._body(cache_system=True, cache_ttl="1h")
        self.assertNotIn("_cache_ttl_s", body)
        self.assertNotIn("cache_control", json.dumps(body["payload"]))

    def test_max_tokens_is_answer_budget_plus_reasoning_reserve(self):
        """Рассуждения GLM списываются из max_tokens, а лимиты вызывающих писались под
        Claude без мышления. Оценке давали 8 000 на всё — на длинных разговорах
        рассуждения их съедали, и за неделю 60 оценок оборвались посреди JSON
        (звонку 14722 не хватило 43 токенов). Лимит вызывающего — бюджет ответа."""
        payload = self._body(max_tokens=8000)["payload"]
        self.assertEqual(payload["max_tokens"], 8000 + config.ZAI_REASONING_TOKENS)
        self.assertGreaterEqual(config.ZAI_REASONING_TOKENS, 8000)

    def test_timeout_covers_the_whole_evaluation_limit(self):
        """Без потока ответ приходит целиком в конце, так что таймаут — потолок времени
        генерации. Полный лимит оценки на самой медленной замеренной скорости (43 ток/с,
        p10 за 03–09.11.2026) обязан в него помещаться: иначе длинный, но успешный
        ответ превратится в обрыв соединения, а запас — в пустой звук."""
        self.assertGreaterEqual(config.ZAI_TIMEOUT, (8000 + config.ZAI_REASONING_TOKENS) / 43)

class UsageTests(unittest.TestCase):
    def test_reasoning_already_inside_completion_tokens(self):
        """Замер: completion_tokens 49, из них reasoning_tokens 27. Прибавить их к
        выходу ещё раз значило бы удвоить счёт — в отличие от Vertex, где мысли
        приходят отдельным счётчиком."""
        usage = providers._zai_usage({"usage": {
            "prompt_tokens": 5511, "completion_tokens": 3956,
            "completion_tokens_details": {"reasoning_tokens": 1500},
            "prompt_tokens_details": {"cached_tokens": 4015},
        }})
        self.assertEqual(usage["input_tokens"], 5511 - 4015)
        self.assertEqual(usage["output_tokens"], 3956)
        self.assertEqual(usage["cache_read_input_tokens"], 4015)
        self.assertEqual(usage["thoughts_tokens"], 1500)


class PostBodyTests(unittest.TestCase):
    """Границу «сеть + ключ» подменяем целиком: проверяем поведение адаптера, а не
    наличие ключа в окружении (в CI его нет)."""

    def setUp(self):
        key = mock.patch.object(config, "zai_key", return_value="test-key")
        key.start()
        self.addCleanup(key.stop)

    def _response(self, status=200, content='{"per_criterion": []}', reasoning="", finish="stop"):
        answer = {
            "id": "req-1", "model": "glm-5.3-flash",
            "choices": [{"finish_reason": finish,
                         "message": {"content": content, "reasoning_content": reasoning}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 2},
        }
        response = mock.Mock()
        response.status_code = status
        response.json.return_value = answer
        response.text = json.dumps(answer)
        return response

    def _post(self, response):
        client = mock.Mock()
        client.post.return_value = response
        return mock.patch.object(providers, "_zai_http", return_value=client), client

    def _body(self):
        return llm.build_body(model="glm-5.3-flash", system="s", user="u", schema=SCHEMA)

    def test_parses_answer_and_reports_meta(self):
        patch, client = self._post(self._response())
        with patch:
            parsed = llm.post_body(self._body(), include_meta=True)
        self.assertEqual(parsed["per_criterion"], [])
        meta = parsed["_llm_meta"]
        self.assertEqual(meta["provider"], providers.ZAI)
        self.assertEqual(meta["reasoning_effort"], config.ZAI_REASONING_EFFORT)
        self.assertEqual(client.post.call_args.args[0], config.ZAI_URL)

    def test_empty_content_is_a_failure_not_an_empty_evaluation(self):
        """На reasoning_effort=max модель отдаёт HTTP 200 с нулём символов, потратив
        весь лимит на рассуждения. Вернув {}, мы поставили бы звонку зачёт по всем
        критериям — ровно тот режим отказа, что ловили в голосовом тренажёре."""
        patch, _ = self._post(self._response(content="", reasoning="х" * 3200,
                                             finish="length"))
        with patch, self.assertRaises(providers.ZaiError) as ctx:
            llm.post_body(self._body())
        self.assertIn("пустой ответ", str(ctx.exception))

    def test_markdown_fence_is_a_failure_not_silent_garbage(self):
        patch, _ = self._post(self._response(content='```json\n{"per_criterion": []}\n```'))
        with patch, self.assertRaises(providers.ZaiError) as ctx:
            llm.post_body(self._body())
        self.assertIn("не JSON", str(ctx.exception))

    def test_answer_cut_by_the_limit_is_named_so(self):
        """Ответ, оборванный лимитом, приходит с HTTP 200 и finish_reason=length. Раньше
        в журнале это читалось как «ответ не JSON (Unterminated string …)» — и искали
        сбой формата, а не съеденный рассуждениями запас."""
        response = self._response(content='{"per_criterion": [{"idx": 0, "evidence_quote": "Сәлем',
                                  finish="length")
        response.json.return_value["usage"] = {
            "prompt_tokens": 10, "completion_tokens": 24000,
            "completion_tokens_details": {"reasoning_tokens": 21000}}
        patch, client = self._post(response)
        with patch, self.assertRaises(providers.ZaiError) as ctx:
            llm.post_body(self._body())
        message = str(ctx.exception)
        self.assertIn("оборван лимитом", message)
        self.assertIn(f"max_tokens={client.post.call_args.kwargs['json']['max_tokens']}", message)
        self.assertIn("рассуждения 21000 из 24000", message)
        self.assertNotIn("не JSON", message)

    def test_caller_timeout_is_a_floor_not_a_ceiling(self):
        """Интерактивная оценка зашивает 120 с (evaluator.py:230) — они калибровались
        под Claude и Gemini, где звонок считается за 16-45 с. У GLM на high медиана
        91 с, p90 116 с, максимум 155 с: с чужим лимитом карточка отваливалась бы по
        таймауту на каждом десятом длинном разговоре."""
        patch, client = self._post(self._response())
        with patch:
            llm.post_body(self._body(), timeout=120.0)
        self.assertEqual(client.post.call_args.kwargs["timeout"], config.ZAI_TIMEOUT)
        self.assertGreater(config.ZAI_TIMEOUT, 120.0)

    def test_longer_caller_timeout_is_respected(self):
        patch, client = self._post(self._response())
        with patch:
            llm.post_body(self._body(), timeout=config.ZAI_TIMEOUT + 60)
        self.assertEqual(client.post.call_args.kwargs["timeout"], config.ZAI_TIMEOUT + 60)

    def test_retries_on_rate_limit_then_succeeds(self):
        """1302 «rate limit» и 1305 «сервис перегружен» приходят по HTTP 429."""
        client = mock.Mock()
        client.post.side_effect = [self._response(status=429), self._response()]
        with mock.patch.object(providers, "_zai_http", return_value=client), \
                mock.patch.object(config, "ZAI_RETRY_BASE_S", 0):
            parsed = llm.post_body(self._body())
        self.assertEqual(parsed["per_criterion"], [])
        self.assertEqual(client.post.call_count, 2)

    def _refusal(self, code, message, status=429):
        """Отказ Z.ai в том виде, в каком он пришёл 17.12.2026."""
        answer = {"error": {"code": code, "message": message}}
        response = mock.Mock(status_code=status, text=json.dumps(answer))
        response.json.return_value = answer
        return response

    def test_empty_balance_is_named_and_not_retried(self):
        """1113 приходит тем же HTTP 429, что и «слишком часто», но паузами не лечится:
        до 17.12.2026 карточка по 105 секунд повторяла запрос на пустом счёте."""
        client = mock.Mock()
        client.post.return_value = self._refusal(
            "1113", "Insufficient balance or no resource package. Please recharge.")
        with mock.patch.object(providers, "_zai_http", return_value=client), \
                mock.patch.object(providers.time, "sleep") as sleep, \
                self.assertRaises(providers.ZaiBalanceError) as ctx:
            llm.post_body(self._body())
        self.assertEqual(client.post.call_count, 1)
        sleep.assert_not_called()
        self.assertEqual(ctx.exception.status, 429)
        self.assertIn("Please recharge", str(ctx.exception))

    def test_other_429_is_still_a_passing_overload(self):
        """Соседние коды того же 429 — «слишком часто» и «перегружен» — временные: их
        повторяем, и пустым счётом не называем."""
        for code in ("1302", "1305"):
            with self.subTest(code=code):
                client = mock.Mock()
                client.post.return_value = self._refusal(code, "try again later")
                with mock.patch.object(providers, "_zai_http", return_value=client), \
                        mock.patch.object(providers.time, "sleep"), \
                        self.assertRaises(providers.ZaiError) as ctx:
                    llm.post_body(self._body())
                self.assertEqual(client.post.call_count, config.ZAI_TRIES)
                self.assertNotIsInstance(ctx.exception, providers.ZaiBalanceError)

    def test_refusal_without_a_readable_code_keeps_the_old_path(self):
        """Шлюз перед Z.ai отвечает не JSON, а JSON бывает и не объектом, и без «error»:
        разбор кода не должен подменить настоящий отказ своей ошибкой."""
        bodies = {"не JSON": ValueError("Expecting value"), "список": ["x"],
                  "без error": {"detail": "x"}, "error строкой": {"error": "x"}}
        for name, body in bodies.items():
            with self.subTest(body=name):
                response = mock.Mock(status_code=400, text="<html>bad</html>")
                if isinstance(body, Exception):
                    response.json.side_effect = body
                else:
                    response.json.return_value = body
                patch, client = self._post(response)
                with patch, self.assertRaises(providers.ZaiError) as ctx:
                    llm.post_body(self._body())
                self.assertEqual(client.post.call_count, 1)
                self.assertEqual(ctx.exception.status, 400)
                self.assertNotIsInstance(ctx.exception, providers.ZaiBalanceError)


class CardAnswerTests(unittest.TestCase):
    """Что карточка отвечает на отказ модели — настоящей функцией ручки."""

    @classmethod
    def setUpClass(cls):
        node = source_cache.function_copy(source_cache.monolith_flat_path(), "api_ai_qa_call")
        node.decorator_list = []
        cls.log = mock.Mock()
        namespace = {
            "request": SimpleNamespace(method="GET", args={"refresh": "1", "subject": "imported_call"}),
            "jsonify": lambda body: body, "logging": cls.log,
            "_ai_qa_guard": lambda: (5, None), "_ai_qa_direction_scope": lambda uid: None,
            "_ai_qa_subject_kind": lambda value, default=None: value or default,
            "_ai_qa_direction_department_allowed": lambda uid, direction: True,
            "_ensure_imported_call_audio": lambda call_id: True,
        }
        exec(compile(ast.Module(body=[node], type_ignores=[]), "<card>", "exec"), namespace)
        cls.card = staticmethod(namespace["api_ai_qa_call"])

    def _answer(self, error):
        self.log.reset_mock()
        with mock.patch.object(api, "call_in_scope", return_value=True), \
                mock.patch.object(api, "subject_direction_id", return_value=73), \
                mock.patch.object(api, "review_payload", side_effect=error):
            return self.card(24470)

    def test_empty_balance_is_told_to_the_reviewer(self):
        """17.12.2026 проверяющие видели «внутренняя ошибка ИИ-оценки (детали в логах
        сервера)» — а лечилось это пополнением счёта, а не разработчиком."""
        body, status = self._answer(providers.ZaiBalanceError(429, "Please recharge"))
        self.assertEqual(status, 503)
        self.assertEqual(body["reason"], "ai_balance")
        self.assertIn("закончились деньги", body["error"])
        self.assertIn("Z.ai", body["error"])
        self.assertNotIn("логах сервера", body["error"])
        self.log.error.assert_called_once()

    def test_other_model_failures_stay_internal(self):
        body, status = self._answer(providers.ZaiError(429, "rate limit"))
        self.assertEqual(status, 500)
        self.assertIn("внутренняя ошибка ИИ-оценки", body["error"])
        self.log.exception.assert_called_once()


class MediaBlockTests(unittest.TestCase):
    """Вложения. Форма каждого блока проверена запросами на живом API 28.08.2026;
    ошибиться в ней тихо нельзя — Z.ai отвечает 400 с разными кодами на каждый
    неверный вариант, и выглядит это как «модель не читает файлы»."""

    def _blocks(self, user):
        body = llm.build_body(model="glm-5.3-flash", system="s", user=user, schema=SCHEMA)
        return body["payload"]["messages"][1]["content"]

    def test_image_becomes_image_url_object(self):
        blocks = self._blocks([
            {"type": "image", "source": {"type": "base64", "media_type": "image/png",
                                         "data": "QUJD"}},
            {"type": "text", "text": "опиши"}])
        self.assertEqual(blocks[0], {"type": "image_url",
                                     "image_url": {"url": "data:image/png;base64,QUJD"}})
        self.assertEqual(blocks[1], {"type": "text", "text": "опиши"})

    def test_pdf_becomes_file_url_not_image(self):
        blocks = self._blocks([{"type": "document",
                                "source": {"type": "base64",
                                           "media_type": "application/pdf", "data": "QUJD"}}])
        self.assertEqual(blocks[0]["type"], "file_url")
        self.assertNotIn("image_url", blocks[0])

    def test_video_becomes_video_url(self):
        blocks = self._blocks([{"type": "video",
                                "source": {"type": "base64", "media_type": "video/mp4",
                                           "data": "QUJD"}}])
        self.assertEqual(blocks[0], {"type": "video_url",
                                     "video_url": {"url": "data:video/mp4;base64,QUJD"}})

    def test_plain_text_user_is_left_alone(self):
        body = llm.build_body(model="glm-5.3-flash", system="s", user="просто текст",
                              schema=SCHEMA)
        self.assertEqual(body["payload"]["messages"][1]["content"], "просто текст")

    def test_unknown_block_is_refused_loudly(self):
        with self.assertRaises(NotImplementedError):
            self._blocks([{"type": "audio", "source": {"type": "base64", "data": "QUJD"}}])

    def test_non_base64_source_is_refused_loudly(self):
        with self.assertRaises(NotImplementedError):
            self._blocks([{"type": "image", "source": {"type": "url",
                                                       "url": "https://s/a.jpg"}}])


class CostTests(unittest.TestCase):
    def test_zai_priced_by_its_own_prefix(self):
        """Выходной токен GLM в 100 раз дешевле Opus. Посчитать его по CLAUDE_*
        значило бы показать в журнале прогонов чужой счёт."""
        prices = {
            "ZAI_INPUT_USD_PER_MTOK": "0.075", "ZAI_OUTPUT_USD_PER_MTOK": "0.25",
            "ZAI_CACHE_READ_USD_PER_MTOK": "0.015", "ZAI_CACHE_WRITE_USD_PER_MTOK": "0",
        }
        usage = {"input_tokens": 1_000_000, "output_tokens": 1_000_000,
                 "cache_read_tokens": 1_000_000, "cache_write_tokens": 0}
        with mock.patch.object(config, "env", side_effect=lambda k, d=None: prices.get(k, d)):
            cost = runtime_store._estimate_cost(usage, "glm-5.3-flash+glm-5.3-flash")
        self.assertAlmostEqual(cost, 0.075 + 0.25 + 0.015, places=6)

    def test_missing_prices_leave_cost_empty(self):
        with mock.patch.object(config, "env", side_effect=lambda k, d=None: None):
            self.assertIsNone(runtime_store._estimate_cost(
                {"input_tokens": 1, "output_tokens": 1,
                 "cache_read_tokens": 0, "cache_write_tokens": 0}, "glm-5.3-flash"))


if __name__ == "__main__":
    unittest.main()
