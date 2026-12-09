"""Слой оценки.

Claude вызывается СЫРЫМ HTTP через httpx (как Gemini в проекте) — без anthropic SDK,
чтобы не тянуть pydantic v2 (конфликтует с aiogram 2.x / pydantic v1). Структурный вывод —
через output_config.format (json_schema). ИИ оценивает только критерии source=transcript;
system_api проверяются провайдером данных (пока нет → Pending), manual → Pending.
Возвращает обычный dict (без pydantic): {"per_criterion": [...], "overall_comment": "..."}."""
from __future__ import annotations
import os
import json
from datetime import datetime, timedelta, timezone

from .. import config
from .. import llm
from .. import call_end
from . import criterion_config as cc
from .data_checks import get_data_checker
from ..rag import store

_PROMPT = os.path.join(os.path.dirname(__file__), os.pardir, "prompts", "evaluator_system.md")

# JSON-схема ответа Claude (только transcript-критерии).
_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "per_criterion": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "idx": {"type": "integer"},
                    "verdict": {"type": "string", "enum": ["Correct", "Incorrect", "N/A", "Deficiency"]},
                    "confidence": {"type": "number"},
                    "evidence_quote": {"type": "string"},
                    "comment": {"type": "string"},
                },
                "required": ["idx", "verdict", "confidence", "evidence_quote", "comment"],
                "additionalProperties": False,
            },
        },
        "overall_comment": {"type": "string"},
    },
    "required": ["per_criterion", "overall_comment"],
    "additionalProperties": False,
}


def _criteria_block(criteria: list[dict]) -> str:
    out = []
    for c in criteria:
        crit = " (КРИТИЧЕСКИЙ)" if c.get("is_critical") else ""
        line = f"{c['idx']}. {c['name']}{crit}\n   Требование: {c['description']}"
        deficiency = c.get("deficiency")
        if isinstance(deficiency, dict):
            desc = str(deficiency.get("description") or "").strip()
            line += ("\n   НЕДОЧЁТ ДОПУСТИМ (вердикт Deficiency): "
                     f"{desc or 'частичное выполнение требования'}")
        out.append(line)
    return "\n".join(out)


# Вступление промпта зависит от субъекта. prompt_hash входит в
# evaluation_fingerprint: любая правка текста помечает все сохранённые оценки
# этого субъекта как устаревшие, поэтому текст меняется только осознанно.
_INTRO_CALL ="""Ты — опытный контролёр качества звонков отдела продаж. Оцениваешь звонок оператора с клиентом строго по мониторинговой шкале направления.

ВХОД:
- Транскрипт звонка с разделением на спикеров: [S1]/[S2]. Определи сам, кто оператор (ведёт по скрипту, представляется, предлагает), кто клиент.
- Речь смешанная (казахский + русский) — это норма, оценивай смысл, а не язык.
- Транскрипт получен автоматическим распознаванием и может содержать ошибки. Помеченные как неуверенные фрагменты НЕ используй против оператора.
"""

# Правило про ошибки распознавания в переписке нельзя ни отменить, ни оставить
# как у звонка. Сами сообщения — подлинный набранный текст, и списывать опечатки
# на ASR нельзя: в шкале Верификаторов есть критерий «Грамотность» про орфографию
# и пунктуацию. Но голосовые внутри чата расшифровывает тот же Soniox, поэтому
# ВНУТРИ «[голосовое, расшифровка: …]» ошибки распознавания реальны, и там правило
# звонка остаётся в силе.
_INTRO_WZ_EPISODE = """Ты — опытный контролёр качества переписок отдела продаж. Оцениваешь работу оператора в чате WhatsApp с клиентом строго по мониторинговой шкале направления.

ВХОД:
- Переписка одного эпизода: каждая строка помечена временем и автором — «Оператор (имя)», «Другой сотрудник (имя)», «Рассылка (имя)» или «Клиент». Роли определять не нужно, они уже указаны.
- Оценивай ТОЛЬКО строки оцениваемого оператора (он назван в начале переписки). Реплики других сотрудников, рассылок и клиента — контекст, за них оператор не отвечает.
- Переписка смешанная (казахский + русский) — это норма, оценивай смысл, а не язык. Но если шкала требует отвечать на языке клиента, это требование проверяй.
- Набранные сообщения — подлинный текст, а не распознанная речь: орфография и пунктуация в них полностью на ответственности оператора, списывать их на ошибки распознавания нельзя.
- Содержимое вложений приведено текстом в квадратных скобках: «[фото: …]», «[документ (PDF): …]», «[голосовое, расшифровка: …]».
- ИСКЛЮЧЕНИЕ про распознавание: текст внутри «[голосовое, расшифровка: …]» получен автоматическим распознаванием речи и может содержать ошибки. Оценивай его по смыслу, не придирайся к орфографии и формулировкам в нём и не штрафуй за них — ни оператора, ни понимание запроса клиента.
- Если вложение получить или расшифровать не удалось, это указано явно — не оценивай его содержание и не штрафуй за него.
"""

# Те же два вступления без слов «отдела продаж» — для СЗоВ и Тез КЦ. Отдельные
# тексты, а не подстановка названия отдела: во-первых, название пришлось бы
# склонять («звонков СЗоВ» / «звонков Тез КЦ» читается по-разному), во-вторых
# параметризация задела бы текст варианта ОП, а с ним отпечатки всех его оценок.
_INTRO_CALL_ANY = """Ты — опытный контролёр качества звонков контакт-центра. Оцениваешь звонок оператора с клиентом строго по мониторинговой шкале направления.

ВХОД:
- Транскрипт звонка с разделением на спикеров: [S1]/[S2]. Определи сам, кто оператор (ведёт по скрипту, представляется, предлагает), кто клиент.
- Речь смешанная (казахский + русский) — это норма, оценивай смысл, а не язык.
- Транскрипт получен автоматическим распознаванием и может содержать ошибки. Помеченные как неуверенные фрагменты НЕ используй против оператора.
"""

_INTRO_CHAT_ANY = _INTRO_WZ_EPISODE.replace(
    "контролёр качества переписок отдела продаж",
    "контролёр качества переписок контакт-центра")

_INTRO = {config.SUBJECT_CALL: _INTRO_CALL,
          config.SUBJECT_WZ_EPISODE: _INTRO_WZ_EPISODE,
          config.SUBJECT_IMPORTED_CALL: _INTRO_CALL,
          config.SUBJECT_C2D_SNAPSHOT: _INTRO_CHAT_ANY,
          config.SUBJECT_CA_EPISODE: _INTRO_CHAT_ANY}

# Вступление вне отдела продаж. Ключ — вид субъекта; отсутствие ключа значит
# «у этого субъекта отдел на текст не влияет» (эпизоды Wazzup бывают только у ОП).
_INTRO_OUTSIDE_OP = {config.SUBJECT_CALL: _INTRO_CALL_ANY,
                     config.SUBJECT_IMPORTED_CALL: _INTRO_CALL_ANY}

# Переписка ОП из снимка (эпизоды Syntony с 17.11.2026, IC-362) — тем же вступлением, что эпизод
# Wazzup: это та же работа верификатора, по той же шкале, что оценивалась с июля. Снимок делят ОП
# и СЗоВ, и у СЗоВ (и у ChatApp Тез КЦ) вступление прежнее, «контакт-центра», — байт-в-байт.
_INTRO_CHAT_OF_OP = _INTRO_WZ_EPISODE

# Отделы, которые работают с водителями, а не с пассажирами: владелец назвал СЗоВ
# и ОП (02.10.2026), Тез КЦ — нет. Блок дописывается к вступлению любого субъекта
# этих отделов — и звонка, и переписки.
_DRIVER_DEPARTMENTS = frozenset({config.OP_DEPARTMENT_CODE, config.SZOV_DEPARTMENT_CODE})

_DRIVERS_NOT_PASSENGERS = """
ОТДЕЛ РАБОТАЕТ С ВОДИТЕЛЯМИ, А НЕ С ПАССАЖИРАМИ:
- Если обращается пассажир, а не водитель, оператору достаточно озвучить доступную альтернативу (куда пассажиру обратиться) и не углубляться в дальнейшее решение его вопроса.
- Не снижай оценку за то, что оператор не стал решать вопрос пассажира по существу: требования шкалы, рассчитанные на работу с водителем (идентификация водителя, выявление потребностей, презентация, регистрация и т. п.), в разговоре с пассажиром неприменимы — ставь по ним N/A. Приветствие, вежливость, речь, прощание, грубость, нецензурную лексику и верность озвученной альтернативы оценивай как обычно — по описанию критерия в шкале.
- Звонки пассажиров в оценке качества обычно даже не учитываются. Это пояснение, а не основание для N/A: N/A ставь только по требованиям из предыдущего пункта.
"""

# Переписка сама называет отдел — у каждого источника чатов он ровно один. Без
# этого сбой поиска отдела (пустой код) дописал бы блок и чатам Тез КЦ.
_CHAT_DEPARTMENT = config.DEPARTMENT_BY_CHAT_SUBJECT

# Заголовок блока в пользовательском сообщении — тоже часть промпта.
_TRANSCRIPT_LABEL = {config.SUBJECT_CALL: "ТРАНСКРИПТ ЗВОНКА",
                     config.SUBJECT_WZ_EPISODE: "ПЕРЕПИСКА В ЧАТЕ",
                     config.SUBJECT_IMPORTED_CALL: "ТРАНСКРИПТ ЗВОНКА",
                     config.SUBJECT_C2D_SNAPSHOT: "ПЕРЕПИСКА В ЧАТЕ",
                     config.SUBJECT_CA_EPISODE: "ПЕРЕПИСКА В ЧАТЕ"}


def intro_for(subject_kind: str, department=None) -> str:
    """Вступление промпта. Правка текста меняет prompt_hash, а с ним
    evaluation_fingerprint: все сохранённые оценки становятся устаревшими
    (случайную правку звонка ОП ловит тест с эталонным хэшем в
    tests/test_ai_qa_chat_subject.py). Пустой отдел у звонка — отдел продаж: так
    и вступление выбирается, и блок про пассажиров; у переписки отдел задаёт
    вид субъекта."""
    code = config.normalise_department_code(department)
    if code and code != config.OP_DEPARTMENT_CODE and subject_kind in _INTRO_OUTSIDE_OP:
        intro = _INTRO_OUTSIDE_OP[subject_kind]
    elif code == config.OP_DEPARTMENT_CODE and subject_kind in config.CHAT_SUBJECT_KINDS:
        intro = _INTRO_CHAT_OF_OP
    else:
        intro = _INTRO.get(subject_kind, _INTRO_CALL)
    if (code or _CHAT_DEPARTMENT.get(subject_kind) or config.OP_DEPARTMENT_CODE) in _DRIVER_DEPARTMENTS:
        intro += _DRIVERS_NOT_PASSENGERS
    return intro


# Заголовок блока указаний направления (criteria.load_direction → «guidance»). Текст
# фиксированный: он входит в prompt_hash, и любая его правка пометила бы устаревшими
# все оценки направлений, где указания заданы.
_GUIDANCE_HEADER = ("УКАЗАНИЯ ПО ЭТОМУ НАПРАВЛЕНИЮ (при расхождении с общими ПРАВИЛАМИ "
                    "выше действуют они):")


def _guidance_text(guidance) -> str:
    """Указания направления в том виде, в каком они уходят в промпт: переводы
    строк единые (из textarea приходят и \\r\\n), пустое — значит указаний нет."""
    return str(guidance or "").replace("\r\n", "\n").replace("\r", "\n").strip()


# Заголовок блока статей вики (criteria.load_direction → «wiki»). Текст фиксированный
# по той же причине, что у указаний: он входит в prompt_hash.
_WIKI_HEADER = ("СПРАВКА ИЗ ВИКИ (статьи, на которые ссылаются критерии шкалы или указания "
                "направления; это действующие данные компании — сверяй с ними то, что "
                "сказал или должен был сказать оператор):")


def _wiki_text(criteria: list[dict], wiki) -> str:
    """Статьи вики для ЭТИХ критериев (и указаний направления). Повтор оценки части
    критериев (HARD-модель, недостающие) получает только свои статьи."""
    wanted = {c["idx"] for c in criteria}
    parts = []
    for article in wiki or []:
        idxs = [idx for idx in article.get("criterion_idxs") or [] if idx in wanted]
        if not idxs and not article.get("in_guidance"):
            continue
        where = ([("к критерию " if len(idxs) == 1 else "к критериям ")
                  + ", ".join(str(idx) for idx in idxs)] if idxs else [])
        if article.get("in_guidance"):
            where.append("к указаниям направления")
        updated = str(article.get("updated_at") or "")[:10]
        if len(updated) == 10 and updated[4] == "-":
            where.append("обновлена " + ".".join(reversed(updated.split("-"))))
        parts.append(f"[статья «{article.get('title')}»; {'; '.join(where)}]\n"
                     f"{article.get('text') or ''}")
    return "\n\n".join(parts)


def build_system(criteria: list[dict], subject_kind: str = config.SUBJECT_CALL,
                 department=None, guidance=None, wiki=None) -> str:
    """Системный промпт оценщика: шаблон + вступление субъекта и отдела + критерии.

    guidance — указания направления (правила шкалы, справка по процессу). Блок
    дописывается ПОСЛЕ полного шаблона и только когда указания есть: без них текст
    байт в байт прежний, а значит прежние и prompt_hash, и отпечатки уже сделанных
    оценок всех остальных направлений (эталон звонка ОП — в тестах).

    wiki — статьи вики, на которые ссылаются критерии и указания (direction['wiki']).
    Блок — последним и тоже только когда статьи есть: без ссылок промпт прежний."""
    template = open(_PROMPT, encoding="utf-8").read()
    system = (template
              # rstrip: шаблон уже содержит пустую строку перед «ПРАВИЛА:», и
              # лишний перевод строки изменил бы prompt_hash звонка.
              .replace("{{INTRO}}", intro_for(subject_kind, department).rstrip("\n"))
              .replace("{{CRITERIA}}", _criteria_block(criteria)))
    text = _guidance_text(guidance)
    if text:
        # Прежний текст остаётся префиксом как есть: блок отделён пустой строкой.
        separator = "\n" if system.endswith("\n") else "\n\n"
        system = f"{system}{separator}{_GUIDANCE_HEADER}\n{text}\n"
    articles = _wiki_text(criteria, wiki)
    if articles:
        separator = "\n" if system.endswith("\n") else "\n\n"
        system = f"{system}{separator}{_WIKI_HEADER}\n{articles}\n"
    return system


# Заголовок блока разборов в сообщении оценщику. Правила копятся годами, и один
# модератор со временем меняет решение по той же ситуации: на 23.10.2026 у критерия
# «Информация по акциям» 52 её правила, 20 «ошибка» против 26 «не требовалось».
# Дата у каждого прецедента и это указание дают модели правило выбора — действует
# последнее решение человека. Блок — в сообщении, а не в системном промпте: prompt_hash
# не меняется, а отпечаток оценки меняет версия конвейера поиска (store.PIPELINE_VERSION).
_RAG_HEADER = ("РАЗБОРЫ (согласованные прецеденты; если прецеденты одного критерия "
               "расходятся между собой — действует более поздний по дате):")

# Даты прецедентов — по Алматы, как их видит модератор (UTC+5 круглый год).
_ALMATY = timezone(timedelta(hours=5))


def _rule_date(hit: dict) -> str:
    """Дата версии правила «ДД.ММ.ГГГГ»; нет даты (старая трасса) — пусто."""
    raw = hit.get("created_at")
    if not raw:
        return ""
    try:
        moment = raw if isinstance(raw, datetime) else datetime.fromisoformat(str(raw))
    except ValueError:
        return ""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(_ALMATY).strftime("%d.%m.%Y")


def _render_rag_context(criteria: list[dict], hits_by_idx: dict, status: str) -> tuple[str, dict]:
    """Render one frozen retrieval result globally and per criterion.

    Правила из разборов САМОГО оцениваемого разговора (own_rule) сюда не входят:
    это не прецеденты из других разговоров, а решения по этому, и они идут
    отдельным блоком (_render_own_decisions)."""
    fallback = ("(retrieval недоступен; не применяй никакие правила из памяти)"
                if status == "degraded" else
                "(подходящих правил выше порога релевантности нет)")
    all_chunks, by_criterion = [], {}
    for criterion in criteria:
        chunks = []
        for hit in hits_by_idx.get(criterion["idx"]) or []:
            if hit.get("own_rule"):
                continue
            date = _rule_date(hit)
            chunk = (f"[критерий {criterion['idx']}; правило {hit.get('rule_id')}; "
                     f"сходство {float(hit.get('similarity') or 0):.3f}"
                     + (f"; от {date}" if date else "") + "]\n"
                     f"ситуация применения: {hit.get('situation') or hit.get('excerpt') or '—'}")
            if hit.get("situation") and hit.get("excerpt"):
                chunk += ("\n  исторический фрагмент источника (НЕ является доказательством "
                          f"в текущем звонке): «{hit['excerpt']}»")
            chunk += f"\n  правильно: {hit['correct_verdict']} — потому что: {hit['reason']}"
            if hit.get("not_covered"):
                chunk += f"\n  правило НЕ оправдывает: {hit['not_covered']}"
            chunks.append(chunk)
        by_criterion[str(criterion["idx"])] = "\n\n".join(chunks) if chunks else fallback
        all_chunks.extend(chunks)
    return ("\n\n".join(all_chunks) if all_chunks else fallback), by_criterion


# Решения модератора по самому оцениваемому разговору — правила, сделанные из его же
# разборов (store._OWN_RULES_SQL). Среди прецедентов РАЗБОРЫ они проигрывали: правило
# промпта «прецедент — ТОЛЬКО к его критерию» и справка из вики («действующие данные»)
# весили для модели больше короткой фразы модератора без пометки, что она про этот
# самый разговор. Звонок imported_call-15650 (13.11.2026): модератор трижды подтвердила,
# что продиктованный номер — номер техподдержки «Ноль такси», а ИИ на каждой
# переоценке снимал штраф с исправленного критерия и ставил то же замечание по номеру
# («не совпадает с вики») в соседний — 17 → 15 → 17 → 15. Поэтому решения — отдельным
# блоком после разговора, по всем критериям сразу (факт, подтверждённый по одному
# критерию, верен и для остальных). Блок — в сообщении, а не в системном промпте:
# prompt_hash не меняется, отпечаток оценки меняет версия конвейера (store.PIPELINE_VERSION).
_OWN_HEADER = (
    "РЕШЕНИЯ МОДЕРАТОРА ПО ЭТОМУ РАЗГОВОРУ (человек уже проверил именно этот разговор и "
    "исправил оценку ИИ; это не прецеденты из других разговоров, а окончательные решения "
    "по этому). По названному критерию ставь вердикт, который решил модератор. То, что "
    "модератор подтвердил о разговоре (например, что продиктованный номер или озвученная "
    "информация верны), считай установленным фактом для ВСЕХ критериев: не опровергай его "
    "выдержками из вики, разборами или своим прочтением транскрипта и не переноси то же "
    "замечание в другой критерий. Если решения по одному критерию расходятся — действует "
    "более позднее:")


def _render_own_decisions(criteria: list[dict], hits_by_idx: dict) -> str:
    """Решения модератора по этому разговору (хиты с own_rule) — по всем критериям
    оценки одним текстом; пусто — разборов этого разговора нет. Без «правило НЕ
    оправдывает»: те границы пишутся для чужих разговоров, а по этому модератор уже
    решил — сомнение «а вдруг здесь как раз исключение» и было бы спором с решением."""
    chunks = []
    for criterion in criteria:
        for hit in hits_by_idx.get(criterion["idx"]) or []:
            if not hit.get("own_rule"):
                continue
            label = f"критерий {criterion['idx']}"
            name = str(criterion.get("name") or hit.get("criterion_name") or "").strip()
            if name:
                label += f" «{name}»"
            date = _rule_date(hit)
            if date:
                label += f"; решение от {date}"
            reason = str(hit.get("reason") or "").strip()
            chunk = f"[{label}]\nправильно: {hit['correct_verdict']} — потому что: {reason or '—'}"
            situation = str(hit.get("situation") or "").strip()
            if situation and situation != reason:
                chunk += f"\n  ситуация: {situation}"
            excerpt = str(hit.get("excerpt") or "").strip()
            if excerpt:
                chunk += f"\n  фрагмент разговора, на который сослался модератор: «{excerpt}»"
            chunks.append(chunk)
    return "\n\n".join(chunks)


def _prepare_rag(direction_id: int, criteria: list[dict], transcript: str,
                 *, knowledge_snapshot_id=None, subject_kind=None,
                 subject_id=None) -> tuple[str, dict, dict]:
    """Retrieve once for the entire evaluation and build a safe prompt block.

    subject_kind/subject_id — оцениваемый разговор: правила из его же разборов
    поиск отдаёт всегда (store._OWN_RULES_SQL)."""
    query_batch = store.embed_query_chunks(transcript, return_batch=True)
    retrieved = store.retrieve_for_criteria_batch(
        direction_id=direction_id, criteria=criteria, query_batch=query_batch,
        knowledge_snapshot_id=knowledge_snapshot_id, query_text=transcript,
        subject_kind=subject_kind, subject_id=subject_id,
    )
    hits_by_idx = retrieved["hits_by_criterion"]
    used_ids = []
    for c in criteria:
        for h in hits_by_idx.get(c["idx"]) or []:
            used_ids.append(h["id"])
    # Compatibility metric for unmigrated numeric rows.  Canonical exposure
    # counters are derived from qa_retrieval_hits after the run is persisted.
    store.bump_use_count(used_ids)
    block, _ = _render_rag_context(criteria, hits_by_idx, retrieved["status"])
    return block, retrieved["trace"], hits_by_idx


def _rag_block(direction_id: int, criteria: list[dict], transcript: str) -> str:
    """Compatibility wrapper used by older callers/tests."""
    return _prepare_rag(direction_id, criteria, transcript)[0]


def prepare_rag_context(direction: dict, criteria: list[dict], transcript: str, *,
                        use_rag: bool = True, knowledge_snapshot_id=None,
                        subject_kind=None, subject_id=None) -> dict:
    """Freeze the retrieval result so online and Batch retries use one snapshot.

    The returned object is JSON-serialisable and can therefore be stored in a
    durable Batch manifest.  Historical hits are represented by their criterion
    ids only; the prompt text and normalized trace already contain the complete
    auditable retrieval result.
    """
    if use_rag and criteria:
        rag_text, trace, hits_by_idx = _prepare_rag(
            direction["id"], criteria, transcript,
            knowledge_snapshot_id=knowledge_snapshot_id,
            subject_kind=subject_kind, subject_id=subject_id,
        )
        matched = sorted(int(idx) for idx, hits in hits_by_idx.items() if hits)
        _, rag_text_by_criterion = _render_rag_context(
            criteria, hits_by_idx, trace.get("status") or "ok")
        own_text = _render_own_decisions(criteria, hits_by_idx)
    else:
        rag_text = "(RAG отключён для этого варианта оценки)"
        trace = {
            "status": "disabled", "config": {"enabled": False}, "embedding": None,
            "query": {"chunks": [], "embedding_requests": 0, "sql_queries": 0},
            "criteria": [{"criterion_id": c.get("criterion_id"),
                          "criterion_idx": c["idx"], "retrieved_count": 0,
                          "included_count": 0} for c in criteria],
            "candidates": [], "errors": [], "latency_ms": 0,
        }
        matched = []
        rag_text_by_criterion = {
            str(c["idx"]): "(RAG отключён для этого варианта оценки)" for c in criteria
        }
        own_text = ""
    # own_text — решения модератора по этому разговору (_OWN_HEADER). Повтор части
    # критериев (недостающие, HARD-модель) получает его ЦЕЛИКОМ, а не срез по своим
    # критериям: подтверждённый модератором факт касается всех критериев.
    return {"rag_text": rag_text, "retrieval_trace": trace,
            "matched_criterion_idxs": matched,
            "rag_text_by_criterion": rag_text_by_criterion,
            "own_text": own_text}


def _subset_rag_text(prepared_rag: dict | None, criteria: list[dict], fallback: str) -> str:
    """Reuse only policy chunks belonging to the criteria in a retry/HARD call."""
    by_criterion = (prepared_rag or {}).get("rag_text_by_criterion")
    if not isinstance(by_criterion, dict):
        return fallback  # compatibility with already persisted Batch manifests
    parts = [by_criterion.get(str(c["idx"])) for c in criteria]
    return "\n\n".join(part for part in parts if part) or fallback


# Заголовок блока выдержек из вики, которые оценщик нашёл сам (wiki_lookup):
# в сообщении, а не в системном блоке — это данные конкретной оценки, как разборы.
_WIKI_SEARCH_HEADER = (
    "ВЫДЕРЖКИ ИЗ ВИКИ (найдены по твоим запросам в базе знаний компании; это действующие "
    "данные — сверяй с ними то, что сказал или должен был сказать оператор; если выдержки "
    "из разных статей расходятся — верь более свежей; на вопрос, которого выдержки не "
    "закрывают, не додумывай ответ; выдержка с пометкой «АРХИВ» или «СРОК ИСТЁК» уже не "
    "действует):")


def prepare_wiki_context(direction: dict, criteria: list[dict], transcript: str, *,
                         subject_kind=config.SUBJECT_CALL, department=None,
                         model=None) -> dict:
    """Справка из вики для оценки: модель решает, что искать, сервер ищет
    (wiki_lookup.prepare). Возвращает {wiki_text, trace, sources} — JSON-сериализуемо,
    поэтому уходит и в манифест пакета, и в payload прогона."""
    from . import wiki_lookup
    return wiki_lookup.prepare(
        criteria=criteria, transcript=transcript, subject_kind=subject_kind,
        department=department, model=model or config.CLAUDE_MODEL_BULK)


def build_eval_body(transcript, direction, criteria, *, asr_low_spans=None, use_rag=True, model,
                    rag_text=None, knowledge_snapshot_id=None, retrieval_trace_out=None,
                    subject_kind=config.SUBJECT_CALL, cache_ttl=None,
                    department=None, call_end_party=None, subject_id=None,
                    wiki_text=None, call_end_timeline=None, own_text=None) -> dict:
    """Тело запроса оценки (для синхронного вызова и для Batch API).

    cache_ttl прокидывается в prompt-cache системного блока. Интерактивная оценка
    (открытие карточки) оставляет дефолт: одиночный вызов не окупает удвоенную
    запись. Пакетный прогон передаёт config.CLAUDE_CACHE_TTL_BATCH.

    call_end_party — кто завершил звонок по данным телефонии (call_end.py). Идёт в
    ПОЛЬЗОВАТЕЛЬСКОЕ сообщение рядом с транскриптом, а не в системный блок: это
    данные звонка, а системный промпт закреплён эталонным хэшем и кэшируется.
    call_end_timeline — последние реплики и время от каждой до отбоя
    (call_end.timeline): по нему модель видит, успевал ли оператор что-то сказать.

    wiki_text — выдержки из вики, найденные по запросам оценщика (prepare_wiki_context);
    пусто — блока нет, сообщение прежнее.

    own_text — решения модератора по этому разговору (prepare_rag_context → own_text):
    блок после разговора, перед просьбой оценить. Пусто — блока нет, сообщение прежнее
    байт в байт. Когда разборы ищутся здесь же (rag_text не передан), блок собирается
    из того же поиска."""
    if use_rag and rag_text is None:
        rag, trace, hits_by_idx = _prepare_rag(direction["id"], criteria, transcript,
                                               knowledge_snapshot_id=knowledge_snapshot_id,
                                               subject_kind=subject_kind, subject_id=subject_id)
        own_text = _render_own_decisions(criteria, hits_by_idx)
        if retrieval_trace_out is not None:
            retrieval_trace_out.update(trace)
    else:
        rag = rag_text if use_rag else "(RAG отключён для этого варианта оценки)"
    low = ("\nНЕУВЕРЕННЫЕ ФРАГМЕНТЫ РАСПОЗНАВАНИЯ (не штрафовать):\n"
           + json.dumps(asr_low_spans, ensure_ascii=False)) if asr_low_spans else ""
    # У переписки трубку не кладут; неизвестная сторона даёт '' — вход прежний.
    end = (call_end.prompt_block(call_end_party, call_end_timeline)
           if subject_kind in config.AUDIO_SUBJECT_KINDS else "")
    wiki = f"{_WIKI_SEARCH_HEADER}\n{wiki_text}\n\n" if str(wiki_text or "").strip() else ""
    # Без RAG разборов нет вовсе — и решений по разговору тоже (вариант «без базы»).
    own = (f"\n\n{_OWN_HEADER}\n{own_text}"
           if use_rag and str(own_text or "").strip() else "")
    user = (f"{_RAG_HEADER}\n{rag}\n\n{wiki}"
            f"{_TRANSCRIPT_LABEL.get(subject_kind, 'ТРАНСКРИПТ ЗВОНКА')}:\n{transcript}{low}{end}{own}\n\nОцени по всем перечисленным критериям.")
    # Указания направления — в системный блок, как и критерии: это правила шкалы, а не
    # данные звонка, и GLM кэширует системный блок сам. Тот же текст обязан получить
    # отпечаток (api._evaluation_identity), иначе каждая такая оценка — «устарела».
    return llm.build_body(model=model,
                          system=build_system(criteria, subject_kind, department,
                                              guidance=(direction or {}).get("guidance"),
                                              wiki=(direction or {}).get("wiki")),
                          user=user,
                          schema=_OUTPUT_SCHEMA, max_tokens=8000, cache_system=True,
                          cache_ttl=cache_ttl)


def _claude_eval(transcript, direction, criteria, *, asr_low_spans, use_rag, model,
                 rag_text=None, stage="primary", subject_kind=config.SUBJECT_CALL,
                 department=None, call_end_party=None, wiki_text=None,
                 call_end_timeline=None, own_text=None) -> dict:
    """Оценка подмножества (transcript) критериев моделью `model`."""
    body = build_eval_body(transcript, direction, criteria, asr_low_spans=asr_low_spans,
                           use_rag=use_rag, model=model, rag_text=rag_text,
                           subject_kind=subject_kind, department=department,
                           call_end_party=call_end_party, wiki_text=wiki_text,
                           call_end_timeline=call_end_timeline, own_text=own_text)
    result = llm.post_body(body, timeout=120.0, include_meta=True)
    if result.get("_llm_meta") is not None:
        result["_llm_meta"]["stage"] = stage
        result["_llm_meta"]["criterion_idxs"] = [c["idx"] for c in criteria]
    return result


def _needs_escalation(v: dict, crit: dict) -> bool:
    """На HARD-модель уходит: ЛЮБОЙ штрафующий вердикт (Incorrect/Deficiency — высокая цена
    ошибки: не штрафуем оператора без второго мнения сильной модели; там же применяются
    разборы), ИЛИ низкая уверенность модели (порог включительно: ровно 0.6 — тоже сомнение)."""
    if v.get("verdict") in ("Incorrect", "Deficiency"):
        return True
    conf = v.get("confidence")
    if conf is not None and conf <= config.ESCALATE_CONF:
        return True
    return False


# Схему ответа соблюдают не все провайдеры: GLM (zai) время от времени пишет «Error» —
# так названы критические критерии шкалы («…_Error с точки зрения бизнеса»). Такой
# вердикт проходил в карточку как есть: кнопки его не знали, а балл ИИ не обнулялся
# (у ИИ критическое нарушение — это Incorrect по критическому критерию, так считают
# _ai_score и карточка). Регистр и пробелы — тоже не повод терять вердикт. Всё прочее
# вне схемы не угадываем: критерий считается невернувшимся и уходит на повтор.
_MODEL_VERDICTS = {
    "correct": "Correct", "incorrect": "Incorrect", "n/a": "N/A", "na": "N/A",
    "deficiency": "Deficiency",
    "error": "Incorrect", "critical": "Incorrect", "critical error": "Incorrect",
}


def _model_verdict(value) -> str | None:
    return _MODEL_VERDICTS.get(str(value or "").strip().lower())


def _collect_verdicts(items) -> dict:
    """per_criterion → {idx: verdict}. Дубли одного idx: одинаковый вердикт — берём с большей
    уверенностью; ПРОТИВОРЕЧАЩИЕ вердикты — не доверяем ни одному (критерий пойдёт на повтор).
    Сбой формата не должен превращаться в зачёт или штраф."""
    by, conflicted = {}, set()
    for v in items or []:
        idx = v.get("idx")
        if idx is None or idx in conflicted:
            continue
        verdict = _model_verdict(v.get("verdict"))
        if verdict is None:
            continue
        if verdict != v.get("verdict"):
            v = {**v, "verdict": verdict}
        cur = by.get(idx)
        if cur is None:
            by[idx] = v
        elif cur.get("verdict") == v.get("verdict"):
            if (v.get("confidence") or 0) > (cur.get("confidence") or 0):
                by[idx] = v
        else:
            conflicted.add(idx)
            by.pop(idx, None)
    return by


def evaluate(transcript: str, direction: dict, *, asr_low_spans=None, use_rag=True,
             call_context=None, knowledge_snapshot_id=None, prepared_rag=None,
             primary_result=None, primary_llm_meta=None,
             subject_kind=config.SUBJECT_CALL, department=None,
             call_end_party=None, subject_id=None, prepared_wiki=None,
             use_wiki=True, call_end_timeline=None) -> dict:
    """Полная оценка. Двухуровнево: массовая модель (BULK) первым проходом, затем спорные/
    критические критерии переоцениваются HARD-моделью. Плюс маршрутизация по источнику.

    subject_id — id оцениваемого разговора (вместе с subject_kind): правила из его же
    разборов идут в промпт всегда.

    prepared_wiki — готовая справка из вики (prepare_wiki_context) — пакет готовит её при
    отправке, чтобы добивка HARD-моделью читала те же выдержки; None — собрать здесь.
    use_wiki=False — оценка без поиска по вики (теневой вариант без базы, тесты).

    call_end_timeline — последние реплики и время до отбоя (call_end.timeline): все
    проходы видят его вместе со стороной завершения."""
    cc.apply_to_direction(direction)
    crit_by_idx = {c["idx"]: c for c in direction["criteria"]}
    t_crits = [c for c in direction["criteria"] if c["eval_source"] == cc.TRANSCRIPT]

    if prepared_wiki is None:
        prepared_wiki = (prepare_wiki_context(direction, t_crits, transcript,
                                              subject_kind=subject_kind, department=department)
                         if use_wiki and t_crits else
                         {"wiki_text": "", "trace": {"status": "disabled"}, "sources": []})
    wiki_text = prepared_wiki.get("wiki_text") or ""

    if prepared_rag is not None:
        rag_text = prepared_rag["rag_text"]
        retrieval_trace = prepared_rag.get("retrieval_trace") or {}
        hits_by_idx = {int(idx): [{}]
                       for idx in prepared_rag.get("matched_criterion_idxs") or []}
    elif use_rag and t_crits:
        prepared_rag = prepare_rag_context(
            direction, t_crits, transcript, use_rag=True,
            knowledge_snapshot_id=knowledge_snapshot_id,
            subject_kind=subject_kind, subject_id=subject_id,
        )
        rag_text = prepared_rag["rag_text"]
        retrieval_trace = prepared_rag["retrieval_trace"]
        hits_by_idx = {int(idx): [{}]
                       for idx in prepared_rag.get("matched_criterion_idxs") or []}
    else:
        rag_text, hits_by_idx = "(RAG отключён для этого варианта оценки)", {}
        retrieval_trace = {
            "status": "disabled", "config": {"enabled": False}, "embedding": None,
            "query": {"chunks": [], "embedding_requests": 0, "sql_queries": 0},
            "criteria": [{"criterion_id": c.get("criterion_id"), "criterion_idx": c["idx"],
                          "retrieved_count": 0, "included_count": 0} for c in t_crits],
            "candidates": [], "errors": [], "latency_ms": 0,
        }
    # Решения модератора по этому разговору — во ВСЕ проходы целиком (prepare_rag_context).
    # У манифеста пакета, собранного до этого поля, его нет — блока нет и в добивке.
    own_text = (prepared_rag or {}).get("own_text") or ""
    llm_calls = []

    # 1) первый проход
    ai = (primary_result if primary_result is not None else
          (_claude_eval(transcript, direction, t_crits, asr_low_spans=asr_low_spans,
                        use_rag=use_rag, model=config.CLAUDE_MODEL_BULK,
                        rag_text=rag_text, stage="bulk", subject_kind=subject_kind, department=department,
                        call_end_party=call_end_party, wiki_text=wiki_text,
                        call_end_timeline=call_end_timeline, own_text=own_text)
           if t_crits else {"per_criterion": [], "overall_comment": ""}))
    if primary_llm_meta and not ai.get("_llm_meta"):
        llm_calls.append(primary_llm_meta)
    if ai.get("_llm_meta"):
        llm_calls.append(ai["_llm_meta"])
    by_idx = _collect_verdicts(ai.get("per_criterion"))
    model_by_idx = {idx: config.CLAUDE_MODEL_BULK for idx in by_idx}

    # 1.1) обрыв/дубли ответа: невозвращённые критерии повторяем один раз той же моделью —
    #      иначе сбой формата молча оставил бы критерии без оценки.
    missing = [c for c in t_crits if c["idx"] not in by_idx]
    if missing:
        retry_rag_text = _subset_rag_text(prepared_rag, missing, rag_text)
        retry = _claude_eval(transcript, direction, missing, asr_low_spans=asr_low_spans,
                             use_rag=use_rag, model=config.CLAUDE_MODEL_BULK,
                             rag_text=retry_rag_text, stage="bulk_retry", subject_kind=subject_kind, department=department,
                             call_end_party=call_end_party, wiki_text=wiki_text,
                             call_end_timeline=call_end_timeline, own_text=own_text)
        if retry.get("_llm_meta"):
            llm_calls.append(retry["_llm_meta"])
        for idx, v in _collect_verdicts(retry.get("per_criterion")).items():
            if idx not in by_idx:
                by_idx[idx] = v
                model_by_idx[idx] = config.CLAUDE_MODEL_BULK

    # 2) эскалация на HARD-модель (только если она отличается от BULK): спорные /
    #    не вернувшиеся вердикты + КРИТЕРИИ С РАЗБОРОМ — по ним решение принимает
    #    сильная модель, даже если BULK уверенно поставил Correct.
    two_tier = bool(config.CLAUDE_MODEL_HARD) and config.CLAUDE_MODEL_HARD != config.CLAUDE_MODEL_BULK
    if two_tier:
        adj_criteria = {idx for idx, criterion_hits in hits_by_idx.items() if criterion_hits}
        escalate = [c for c in t_crits
                    if c["idx"] not in by_idx
                    or _needs_escalation(by_idx[c["idx"]], crit_by_idx[c["idx"]])
                    or c["idx"] in adj_criteria]
        if escalate:
            hard_rag_text = _subset_rag_text(prepared_rag, escalate, rag_text)
            ai2 = _claude_eval(transcript, direction, escalate, asr_low_spans=asr_low_spans,
                               use_rag=use_rag, model=config.CLAUDE_MODEL_HARD,
                               rag_text=hard_rag_text, stage="hard", subject_kind=subject_kind, department=department,
                               call_end_party=call_end_party, wiki_text=wiki_text,
                               call_end_timeline=call_end_timeline, own_text=own_text)
            if ai2.get("_llm_meta"):
                llm_calls.append(ai2["_llm_meta"])
            for idx, v in _collect_verdicts(ai2.get("per_criterion")).items():
                by_idx[idx] = v
                model_by_idx[idx] = config.CLAUDE_MODEL_HARD

    result = assemble_results(direction, by_idx, model_by_idx,
                              call_context=call_context, overall_comment=ai.get("overall_comment", ""))
    result["retrieval_trace"] = retrieval_trace
    result["wiki_trace"] = prepared_wiki.get("trace") or {}
    result["wiki_sources"] = prepared_wiki.get("sources") or []
    result["_llm_meta"] = {
        "calls": llm_calls,
        "total_calls": len(llm_calls),
        "total_latency_ms": sum(int(call.get("latency_ms") or 0) for call in llm_calls),
    }
    return result


def assemble_results(direction: dict, by_idx: dict, model_by_idx: dict, *,
                     call_context=None, overall_comment="") -> dict:
    """Вердикты модели + маршрутизация по источнику критерия → итоговая структура оценки.
    Используется и синхронным evaluate(), и пакетной оценкой (batch_eval)."""
    checker = get_data_checker()
    results = []
    for c in direction["criteria"]:
        base = {"idx": c["idx"], "criterion_id": c.get("criterion_id"),
                "name": c["name"], "source": c["eval_source"]}
        src = c["eval_source"]
        if src == cc.TRANSCRIPT:
            v = by_idx.get(c["idx"])
            if v:
                verdict = v.get("verdict", "N/A")
                comment = v.get("comment", "")
                # «Недочёт» существует только у критериев с настроенным deficiency в шкале.
                # Если модель поставила его там, где недочёт не предусмотрен, — это штраф
                # без частичного зачёта, т.е. Incorrect (иначе скоринг дал бы 0 молча).
                if verdict == "Deficiency" and not c.get("deficiency"):
                    verdict = "Incorrect"
                    note = "(ИИ предложил «Недочёт», но для критерия недочёт не предусмотрен — учтено как ошибка)"
                    comment = f"{comment} {note}".strip()
                results.append({**base, "verdict": verdict, "confidence": v.get("confidence"),
                                "evidence_quote": v.get("evidence_quote", ""), "comment": comment,
                                "model": model_by_idx.get(c["idx"])})
            else:
                results.append({**base, "verdict": "Pending", "confidence": None,
                                "evidence_quote": "", "comment": "ИИ не вернул вердикт", "model": None})
        elif src == cc.SYSTEM_API:
            if checker.supports(c) and call_context:
                rr = checker.check(c, call_context)
                results.append({**base, "verdict": rr.get("verdict", "Pending"), "confidence": rr.get("confidence"),
                                "evidence_quote": rr.get("evidence", ""), "comment": rr.get("comment", "проверка данных в ПО"), "model": None})
            elif c.get("default_verdict"):
                results.append({**base, "verdict": c["default_verdict"], "confidence": None,
                                "evidence_quote": "", "comment": "по умолчанию (нет API проверки данных)", "model": None})
            else:
                results.append({**base, "verdict": "Pending", "confidence": None,
                                "evidence_quote": "", "comment": "нужна проверка данных в ПО (API пока нет)", "model": None})
        else:
            results.append({**base, "verdict": "Pending", "confidence": None,
                            "evidence_quote": "", "comment": "ручная проверка", "model": None})

    return {"per_criterion": results, "overall_comment": overall_comment}
