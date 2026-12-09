"""Конфигурация call_qa. Секреты берём из окружения (Render) или из .env.codex.local (dev).
Ничего секретного в коде не храним."""
import os
import json
import functools

_ENV_FILE = os.path.join(os.path.dirname(__file__), os.pardir, ".env.codex.local")


@functools.lru_cache(maxsize=1)
def _dev_env() -> dict:
    """Парсит .env.codex.local (только для локальной разработки).

    Значение может занимать НЕСКОЛЬКО СТРОК: JSON сервисного аккаунта в файле лежит
    с переносами, и построчный разбор давал по ключу
    GOOGLE_APPLICATION_CREDENTIALS_CONTENT ровно один символ «{». Из-за этого Vertex
    (эмбеддинги вики и разбора звонков, теперь ещё и оценка на Gemini) с машины
    разработчика не работал вовсе, а выглядело это как «провайдер молча отвалился».
    Поэтому у значения, начинающегося с «{», собираем строки, пока JSON не закроется.
    """
    out = {}
    try:
        with open(_ENV_FILE, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return out
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        i += 1
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        if value.startswith("{"):
            buffer = value
            while i < len(lines):
                try:
                    json.loads(buffer)
                    break
                except ValueError:
                    buffer += "\n" + lines[i]
                    i += 1
            value = buffer
        out[key.strip()] = value
    return out


def env(key: str, default=None):
    """os.environ имеет приоритет; иначе — dev-файл."""
    return os.environ.get(key) or _dev_env().get(key) or default


def google_sa_info() -> dict | None:
    """Сервис-аккаунт GCP из GOOGLE_APPLICATION_CREDENTIALS_CONTENT (один JSON-объект)."""
    raw = env("GOOGLE_APPLICATION_CREDENTIALS_CONTENT")
    if not raw:
        return None
    raw = raw.lstrip()
    if raw[:1] in ("'", '"'):
        raw = raw[1:]
    return json.JSONDecoder().raw_decode(raw[raw.find("{"):])[0]


# --- Отделы, которые оценивает ИИ ---
# Раздел начинался с одного отдела продаж, поэтому отдел был литералом 367.
# Оцениваются три отдела, и ключом взят КОД отдела (departments.code), а не id:
# id у отделов разные и в коде их пришлось бы перечислять, а код стабилен и уже
# служит ключом в остальных местах портала (OKTELL_CALL_DISTRIBUTION_DEPARTMENT_CODE,
# CHATAPP_DEPARTMENT_CODE, AI_QA_HEAD_DEPARTMENT_CODES). Переименование отдела
# кода не меняет — см. [[direction-rename-detaches-operators]].
OP_DEPARTMENT_CODE = "op"        # Отдел продаж
SZOV_DEPARTMENT_CODE = "szov"    # СЗоВ — Служба заботы о водителях
TEZ_DEPARTMENT_CODE = "tez"      # Тез КЦ
DEPARTMENT_CODES = tuple(
    code for code in (
        part.strip().lower()
        for part in str(env("AI_QA_DEPARTMENT_CODES",
                            f"{OP_DEPARTMENT_CODE},{SZOV_DEPARTMENT_CODE},"
                            f"{TEZ_DEPARTMENT_CODE}")).split(","))
    if code)

OP_DEPARTMENT_ID = 367
# Канонические (стабильные) id направлений: живая строка направления держит id
# навсегда (переименования и правки критериев его не меняют — см. save_directions).
OP_DIRECTION_IDS = [72, 73, 74]  # Яндекс Регистрация / Основа / Поток


def normalise_department_code(value) -> str:
    return str(value or "").strip().lower()


def department_ids_by_code(cur, codes) -> dict:
    """{код отдела: id} по справочнику departments (только запрошенные коды)."""
    wanted = [normalise_department_code(c) for c in (codes or []) if str(c or "").strip()]
    if not wanted:
        return {}
    cur.execute(
        "SELECT lower(COALESCE(code, '')), id FROM departments WHERE lower(COALESCE(code, '')) = ANY(%s)",
        (wanted,))
    return {row[0]: int(row[1]) for row in cur.fetchall()}


def direction_id_family(cur, department_ids) -> list[int]:
    """Все направления отделов: живые строки + архивные версии шкалы.

    Исторические оценки (calls) при смене критериев перевешиваются на архивные
    строки directions (canonical_id -> живая строка), поэтому выборки должны
    фильтровать по всей семье id, а не только по каноническим."""
    ids = [int(x) for x in (department_ids or [])]
    if not ids:
        return []
    cur.execute(
        """SELECT d.id FROM directions d
            WHERE d.department_id = ANY(%s)
               OR d.canonical_id IN (SELECT id FROM directions
                                      WHERE department_id = ANY(%s))""",
        (ids, ids))
    return [int(r[0]) for r in cur.fetchall()]


def department_direction_id_family(cur, department_code) -> list[int]:
    """Семья направлений одного отдела по его коду.

    Для отдела продаж сохранено аварийное значение OP_DIRECTION_IDS: раздел
    начинался с него, и пустой ответ там означал бы «оценивать нечего» вместо
    «справочник отделов недоступен». Остальным отделам такой подпорки не даём —
    выдуманный список направлений хуже честного пустого ответа."""
    code = normalise_department_code(department_code)
    try:
        found = department_ids_by_code(cur, [code])
        ids = direction_id_family(cur, [found[code]]) if code in found else []
    except Exception:
        ids = []
    if ids:
        return ids
    if code != OP_DEPARTMENT_CODE:
        return []
    cur.execute(
        "SELECT id FROM directions WHERE id = ANY(%s) OR canonical_id = ANY(%s)",
        (OP_DIRECTION_IDS, OP_DIRECTION_IDS))
    ids = [int(r[0]) for r in cur.fetchall()]
    return ids or list(OP_DIRECTION_IDS)


def op_direction_id_family(cur) -> list[int]:
    """Все направления отдела продаж (историческая подпись; см.
    department_direction_id_family)."""
    return department_direction_id_family(cur, OP_DEPARTMENT_CODE)


def ai_qa_direction_id_family(cur, department_codes=None) -> list[int]:
    """Семья направлений ВСЕХ оцениваемых отделов (или перечисленных)."""
    codes = [normalise_department_code(c) for c in (department_codes or DEPARTMENT_CODES)]
    codes = [c for c in codes if c]
    if not codes:
        return []
    if len(codes) == 1:
        return department_direction_id_family(cur, codes[0])
    seen, out = set(), []
    for code in codes:
        for direction_id in department_direction_id_family(cur, code):
            if direction_id not in seen:
                seen.add(direction_id)
                out.append(direction_id)
    return out

# --- ASR (Soniox) ---
SONIOX_BASE = "https://api.soniox.com"
SONIOX_MODEL = "stt-async-v5"
SONIOX_LANGS = ["kk", "ru"]
ASR_CONF_SOFT = 0.70   # подсветка неуверенного токена
ASR_CONF_HARD = 0.50   # «реальный» неуверенный спан

# --- Повторное распознавание слабых записей (Gemini через Vertex) ---
# Soniox распознаёт каждый звонок и сам говорит, насколько уверен. Если средняя
# уверенность ниже порога, запись повторно распознаёт Gemini, и оценка идёт по её
# расшифровке (call_qa/asr/second_pass.py). Повод — звонок 7060 от 04.10.2026: на
# плохой связи Soniox услышал чужое имя вместо имени оператора, несуществующий город
# и «такси привезло внука» вместо вопроса водителя о таксопарке; ИИ приняла водителя
# за пассажира и поставила критическую ошибку (0 баллов). На расшифровке Gemini со
# сверкой двух проходов тот же оценщик даёт 92–98 без критической ошибки.
#
# Порог 0,90 — решение владельца 05.10.2026. Под него попадает ~12 % звонков (191 из
# 1 565 расшифровок), около 32 в день; они короткие — ~24 минуты записи в сутки, это
# ≈ $10 в месяц на gemini-3.8-flash ($0,76–0,86 за час звука против $0,13 у Soniox).
# Всё подряд через Gemini стоило бы ≈ $164 в месяц и не нужно: где Soniox уверен, он
# не хуже (замер 30.09.2026 на 106 звонках), а Gemini от прогона к прогону слышит
# неразборчивое по-разному — поэтому реплики, где два прохода разошлись, идут
# оценщику как неуверенные («не штрафовать»), а не как факт (second_pass.py).
# ASR_SECOND_PASS_BELOW=0 выключает повторное распознавание.
ASR_SECOND_PASS_BELOW = float(env("ASR_SECOND_PASS_BELOW", "0.90"))
ASR_SECOND_PASS_MODEL = env("ASR_SECOND_PASS_MODEL", "gemini-3.8-flash")
ASR_SECOND_PASS_TIMEOUT = float(env("ASR_SECOND_PASS_TIMEOUT", "180"))
# Запись уходит в запрос целиком (base64, +33 %), а у Vertex потолок запроса 20 МБ.
# 14 МБ — это 14,5 минуты WAV АТС (8 кГц, моно) или больше часа MP3; длиннее — редкость
# среди слабых звонков, и такой звонок остаётся на расшифровке Soniox.
ASR_SECOND_PASS_MAX_BYTES = int(env("ASR_SECOND_PASS_MAX_BYTES", str(14 * 1024 * 1024)))

# --- Слишком короткая запись ---
# Запись короче этого — не разговор: её не оценивает ИИ (subjects.require_recording_length)
# и не распознаёт повторно Gemini (asr/second_pass.py). Повод — звонок 7528 от 06.10.2026:
# оператор снял трубку и через секунду положил, в записи 0,8 с и одно слово «Жоқ». Soniox
# услышал его неуверенно, запись ушла во второй проход, и Gemini на этой секунде звука
# написала разговор в 17 реплик на 49 секунд про магазин шин — оценщик поставил за него 94.
# Пять секунд — нижняя граница ежедневной выборки (AI_QA_DAILY_SAMPLE_MIN_DURATION_S):
# оценки по записям короче владелец 07.10.2026 велел убрать. 0 выключает правило.
AI_QA_MIN_RECORDING_S = max(0.0, float(env("AI_QA_MIN_RECORDING_S", "5")))

# --- Эмбеддинги / retrieval ---
EMBEDDINGS_PROVIDER = str(env("EMBEDDINGS_PROVIDER", "vertex")).strip().lower()  # vertex | selfhost
VERTEX_REGION = env("VERTEX_REGION", "asia-southeast1")
VERTEX_EMBED_MODEL = env("VERTEX_EMBED_MODEL", "text-multilingual-embedding-002")
SELFHOST_EMBED_MODEL = env("SELFHOST_EMBED_MODEL", "intfloat/multilingual-e5-small")
# Размерность является частью контракта индекса. Провайдер с другой размерностью
# отклоняется до обращения к pgvector, а не даёт позднюю/непонятную ошибку БД.
EMBED_DIM = int(env("EMBED_DIM", "768"))

# Транскрипт режется перекрывающимися окнами. При очень длинном звонке окна
# выбираются равномерно по всей временной оси (начало/середина/конец), а не только
# из головы и хвоста.
EMBED_CHUNK_CHARS = int(env("EMBED_CHUNK_CHARS", "3200"))
EMBED_CHUNK_OVERLAP = int(env("EMBED_CHUNK_OVERLAP", "480"))
EMBED_MAX_CHUNKS = int(env("EMBED_MAX_CHUNKS", "16"))

# --- LLM (Claude). По умолчанию одна модель (Opus) на всё: бенч 2026-07-07 показал,
# что Opus точнее Sonnet в разы (MAE 5 vs 18-24), а двухуровневая схема с разборами
# эскалирует ~все звонки и выходит ДОРОЖЕ чистого Opus. Механизм эскалации сохранён:
# задайте CLAUDE_MODEL_BULK дешевле HARD — и двухуровневость включится сама. ---
#
# Провайдер выбирается ПО ИМЕНИ МОДЕЛИ (см. call_qa/providers.py): «gemini*» уходит в
# Vertex, «glm*» — в Z.ai, остальное — в Anthropic. Отдельного переключателя нет
# намеренно: модель уже входит в evaluation_fingerprint и в ai_review_cache, и второй
# независимый флаг означал бы оценки, подписанные не тем провайдером.
# Имена AI_QA_MODEL_* — основные; CLAUDE_MODEL_* оставлены как совместимость, потому
# что они уже заданы на Render и в скриптах. ---
#
# Умолчание — `glm-5.3-flash`. Замер 28.08.2026 на 140 звонках Основа ОП (2 520
# критериев, тем же промптом и той же схемой, эталон — сохранённые оценки Opus 4.8):
#
#   модель                штрафов  совпало  точность  полнота  медиана  выход
#   Opus 4.8 (эталон)         554        —         —        —        —  1 977
#   glm-5.3-flash (high)      476    79,5 %    67,4 %   57,9 %     91 с  3 956
#   gemini-3.7-flash          500    79,6 %    64,8 %   58,5 %     16 с  1 675
#
# GLM обходит Gemini по точности при равной полноте — то есть реже штрафует зря, а
# ложный штраф дороже пропуска: он попадает в карточку оператора и создаёт СВ работу,
# которую тот всё равно отменит. Плюс только на нём схема соблюдена на ВСЕХ 140
# звонках (у Gemini и у Claude — на 139). Месяц Основа ОП: 10 435 ₸ против 34 600 ₸.
# Оговорка, которую нельзя терять: Opus он НЕ повторяет, как и Gemini, — около трети
# его штрафов пропускает и примерно столько же ставит своих.
# Откат — одна переменная: AI_QA_MODEL_BULK=gemini-3.7-flash (и HARD), или
# claude-opus-4-8 для возврата на Anthropic.
CLAUDE_MODEL_BULK = env("AI_QA_MODEL_BULK") or env("CLAUDE_MODEL_BULK", "glm-5.3-flash")
CLAUDE_MODEL_HARD = env("AI_QA_MODEL_HARD") or env("CLAUDE_MODEL_HARD", "glm-5.3-flash")
ESCALATE_CONF = float(env("CLAUDE_ESCALATE_CONF", "0.6"))          # не выше порога — критерий уходит на HARD-модель
# Тег для кэша/меты (при смене моделей меняется → старые кэш-оценки не подмешиваются).
CLAUDE_MODEL = env("CLAUDE_MODEL", f"{CLAUDE_MODEL_BULK}+{CLAUDE_MODEL_HARD}")
CLAUDE_EFFORT = env("CLAUDE_EFFORT", "high")
# TTL prompt-кеша системного блока (промпт оценщика + критерии, 4.6-6.3 тыс токенов).
# Пакетный прогон держит запись час: Batch API не гарантирует порядок обработки, и при
# дефолтных 5 минутах запись протухает раньше следующего звонка того же направления —
# замер 2026-08 дал 25% попаданий (27 записей на 9 чтений) и +35% к счёту.
# Запись по 1h стоит 2x против 1.25x, но происходит раз в час на направление.
# Пустое значение возвращает дефолтные 5 минут (для интерактивной оценки так и надо:
# одиночный вызов не окупает удвоенную запись).
CLAUDE_CACHE_TTL_BATCH = env("CLAUDE_CACHE_TTL_BATCH", "1h") or None

# --- LLM (Vertex / Gemini). Значения по умолчанию — из замера 24.08.2026 на 24 звонках
# Основа ОП тем же промптом и той же схемой, что у Claude. ---
# Регион: модели 3.x отдаются только в `global` и `us-central1`; во Франкфурте (там прод)
# доступны лишь 2.5.x. `global` маршрутизирует сам и принимает пакетные задания на 3.x,
# тогда как us-central1 отклоняет их с MODEL_NOT_SUPPORTED_FOR_BATCH.
VERTEX_LLM_REGION = env("VERTEX_LLM_REGION", "global")
VERTEX_TEMPERATURE = float(env("VERTEX_TEMPERATURE", "0.1"))
VERTEX_TIMEOUT = float(env("VERTEX_TIMEOUT", "180"))
VERTEX_TRIES = int(env("VERTEX_TRIES", "5"))
VERTEX_RETRY_BASE_S = float(env("VERTEX_RETRY_BASE_S", "8"))
# «Мышление» тарифицируется как выход. На 3.5-flash гашение даёт ровный ноль, у
# 3.7-flash протекает ~178 токенов, у 3.1-pro не работает вовсе (3 510 токенов и 60 с
# на звонок). Пустое значение = не трогать параметр.
_VERTEX_THINKING_RAW = env("VERTEX_THINKING_BUDGET", "0")
VERTEX_THINKING_BUDGET = (int(_VERTEX_THINKING_RAW)
                          if str(_VERTEX_THINKING_RAW).strip() != "" else None)
# Неявный кеш промпта у Vertex срабатывает через раз (3 попадания из 9, включая промах
# на двух ОДИНАКОВЫХ запросах подряд), поэтому системный блок кешируется явно через
# cachedContents: замер даёт попадание 4 155 токенов из ~5 250 на каждом запросе.
# В деньгах на месяц Основа ОП это 49 тыс ₸ против 62 тыс.
VERTEX_EXPLICIT_CACHE = str(env("VERTEX_EXPLICIT_CACHE", "1")).strip().lower() in {
    "1", "true", "yes", "on",
}
VERTEX_CACHE_TTL_S = int(env("VERTEX_CACHE_TTL_S", "3600"))
# У Vertex пакетный режим — задание с файлом на GCS, а не один HTTP-запрос, как у
# Anthropic. Пока он не написан, ночной прогон на Gemini идёт последовательными
# вызовами в несколько потоков: это дороже ровно вдвое (нет скидки батча), но работает
# без нового хранилища. Потолок скромный: у Vertex общая квота на модель, и плотный
# прогон отвечает 429.
VERTEX_LOCAL_BATCH_WORKERS = int(env("VERTEX_LOCAL_BATCH_WORKERS", "4"))

# --- LLM (Z.ai / GLM). Значения по умолчанию — из замера 28.08.2026 на 140 звонках
# Основа ОП тем же промптом и той же схемой, что у Claude и Gemini. ---
ZAI_URL = env("ZAI_URL", "https://api.z.ai/api/paas/v4/chat/completions")
# Диапазон temperature у Z.ai полуоткрытый — (0, 1); ноль формально вне его, хотя на
# практике принимается. Держим то же значение, что у Vertex, чтобы прогоны сравнивались.
ZAI_TEMPERATURE = float(env("ZAI_TEMPERATURE", "0.1"))
# «Мышление» у GLM-5.3-Flash не отключается вовсе: thinking={'type':'disabled'} даёт
# 400 с кодом 1210 и подсказкой «please use low, high, or max». Ступеней ровно три —
# medium/minimal/none отвергаются тем же кодом. Умолчание вендора max ХУДШЕЕ по всем
# статьям: 388 с и 18 626 выходных токенов против 89 с и 3 956 у high, при полноте
# 47 % против 55 %. Уровень поэтому задаётся явно и НИКОГДА не остаётся вендорским.
ZAI_REASONING_EFFORT = env("ZAI_REASONING_EFFORT", "high")
# Запас на рассуждения СВЕРХ лимита ответа, который просит вызывающий код
# (providers._zai_build_body). Рассуждения у GLM не отключаются и списываются из того же
# max_tokens, а лимиты вызывающих писались под Claude, где мышления нет: оценке давали
# 8 000 на всё. На длинных разговорах рассуждения их съедали, ответ обрывался посреди
# JSON — за 03–09.11.2026 так упало 60 оценок из 1 785 (карточка отвечала «внутренняя
# ошибка ИИ-оценки», ночная выборка теряла длинные разговоры). Успешные первые проходы
# тратили p50 4 397 токенов, p99 7 766, из них рассуждений до 5 625; звонку 14722 не
# хватило 43 токенов (8 043). Запас — потолок, а не расход: платится только написанное.
ZAI_REASONING_TOKENS = int(env("ZAI_REASONING_TOKENS", "16000"))
# Оценка на high идёт около 91 с при p90 116 с — таймаут Vertex (180 с) здесь мал
# на длинных звонках, берём с запасом. Уменьшать нельзя: сверх лимита конкурентности
# Z.ai не отказывает, а ставит в очередь, и на 52 параллельных запросах самый долгий
# ответ пришёл ровно на 300-й секунде (замер 28.08.2026). Ответ без потока приходит
# целиком в конце, так что таймаут — это потолок времени генерации: полный лимит оценки
# (8 000 + ZAI_REASONING_TOKENS) на самой медленной замеренной скорости, 43 ток/с
# (p10 первых проходов 03–09.11.2026), пишется ~560 с. Меньший таймаут превратил бы
# длинный, но успешный ответ в обрыв соединения.
ZAI_TIMEOUT = float(env("ZAI_TIMEOUT", "600"))
ZAI_TRIES = int(env("ZAI_TRIES", "4"))
ZAI_RETRY_BASE_S = float(env("ZAI_RETRY_BASE_S", "8"))
# Пакетного API у glm-5.3-flash нет (проверено: /files с purpose=batch отвечает 400 со
# списком, где самая свежая модель — glm-5.1), поэтому ночной прогон идёт тем же
# локальным путём, что у Vertex.
#
# Лимит аккаунта — по КОНКУРЕНТНОСТИ, а не по токенам: 50 одновременных запросов на
# GLM-5.3-Flash (кабинет Z.ai, 28.08.2026). Замер настоящими телами оценки в тот же день:
#
#   потоков   успешно   медиана   максимум   оценок/час
#        16     16/16      84 с     116 с           495
#        32     32/32     126 с     181 с           637
#        52     52/52     166 с     300 с           624
#
# Два вывода, которых не было в документации. Первый: сверх лимита Z.ai не отказывает,
# а СТАВИТ В ОЧЕРЕДЬ — 52 запроса при лимите 50 прошли все до одного, просто медленнее.
# Значит защищаться надо не от ошибки 1302, а от роста задержки. Второй: пропускная
# способность упирается в ~630 оценок/час около 32 потоков и дальше не растёт вовсе,
# зато задержка продолжает удваиваться.
#
# Отсюда 16: это 495 оценок/час (ночной прогон 660 звонков за 1,3 часа вместо 4,2),
# запас до таймаута в 2,6 раза и 34 свободных слота аккаунта. Слоты нужны: карточка
# оценки у супервайзера ходит в тот же пул, и на 52 потоках она ждала бы пять минут.
ZAI_LOCAL_BATCH_WORKERS = int(env("ZAI_LOCAL_BATCH_WORKERS", "16"))


def anthropic_key():
    """Принимаем оба имени: ANTHROPIC_API_KEY или CLAUDE_API_KEY."""
    return env("ANTHROPIC_API_KEY") or env("CLAUDE_API_KEY")


def zai_key():
    return env("ZAI_API_KEY")

# --- Субъекты оценки ---
# Раздел начинался со звонков; у Верификаторов ОП единица оценки — эпизод
# переписки Wazzup. Значения совпадают с колонкой subject_kind в schema.sql.
#
# Субъект — это ТАБЛИЦА-ИСТОЧНИК, а не «звонок или чат»: id у calls,
# imported_calls, wazzup_episodes, c2d_chat_snapshots и chatapp_episodes — это
# независимые последовательности, и они численно пересекаются. Один общий вид
# «звонок» подставил бы в оценку чужого оператора (тот же разбор, что привёл к
# появлению subject_kind у эпизодов Wazzup).
SUBJECT_CALL = "call"                    # calls — звонок, уже оценённый человеком
SUBJECT_WZ_EPISODE = "wz_episode"        # wazzup_episodes — переписка Верификаторов ОП
SUBJECT_IMPORTED_CALL = "imported_call"  # imported_calls — звонок из АТС БЕЗ оценки в журнале
SUBJECT_C2D_SNAPSHOT = "c2d_snapshot"    # c2d_chat_snapshots (chat2desk / syntony) — переписка СЗоВ и ОП
SUBJECT_CA_EPISODE = "ca_episode"        # chatapp_episodes — переписка Тез КЦ
SUBJECT_KINDS = (SUBJECT_CALL, SUBJECT_WZ_EPISODE, SUBJECT_IMPORTED_CALL,
                 SUBJECT_C2D_SNAPSHOT, SUBJECT_CA_EPISODE)
# Телефония против переписки. Разделение нужно и промпту (у звонка транскрипт
# распознан, у чата набран руками), и вкладкам раздела.
AUDIO_SUBJECT_KINDS = (SUBJECT_CALL, SUBJECT_IMPORTED_CALL)
CHAT_SUBJECT_KINDS = (SUBJECT_WZ_EPISODE, SUBJECT_C2D_SNAPSHOT, SUBJECT_CA_EPISODE)
# Семейство субъектов — то, что спрашивает ВКЛАДКА раздела, а не одна таблица.
# Вкладка «Оценки» показывает телефонию отдела, но «звонок отдела» — это сразу
# два вида: у ОП оценивают строки журнала (`call`), у СЗоВ и Тез КЦ — подтянутые
# из АТС записи без оценки в журнале (`imported_call`), и в одном отделе
# встречаются оба (см. random_call: пул 1 — imported_calls, пул 2 — calls).
# Список одним видом молча прятал БЫ половину, а у СЗоВ и Тез КЦ — вообще всё:
# их оценки существуют, а вкладка писала «Пока ни один звонок не оценён ИИ».
SUBJECT_FAMILIES = {"calls": AUDIO_SUBJECT_KINDS, "chats": CHAT_SUBJECT_KINDS}

# Источник переписки у отдела — откуда берётся НОВАЯ переписка на оценку (выборка дня,
# «Оценить случайный чат», пакетный прогон). У каждого отдела он ровно один: СЗоВ — снимки
# (Chat2Desk, с 20.11.2026 — эпизоды Syntony), Тез КЦ — ChatApp, ОП — с 17.11.2026 тоже снимки
# эпизодов Syntony (IC-362: номера Верификаторов переехали туда из Wazzup, и ИИ с 27.11 не
# оценивал ни одного чата ОП). Откат ОП на Wazzup — OP_CHAT_QA_SOURCE=wazzup (тогда и
# syntony_chats/qa.py снимков ОП не пишет).
def op_chat_subject(source) -> str:
    """Вид переписки ОП по значению OP_CHAT_QA_SOURCE: 'wazzup' — откат на эпизоды Wazzup."""
    return (SUBJECT_WZ_EPISODE if str(source or "").strip().lower() == "wazzup"
            else SUBJECT_C2D_SNAPSHOT)


OP_CHAT_SUBJECT = op_chat_subject(env("OP_CHAT_QA_SOURCE", ""))
CHAT_SUBJECT_BY_DEPARTMENT = {
    OP_DEPARTMENT_CODE: OP_CHAT_SUBJECT,
    SZOV_DEPARTMENT_CODE: SUBJECT_C2D_SNAPSHOT,
    TEZ_DEPARTMENT_CODE: SUBJECT_CA_EPISODE,
}
# Все виды переписки отдела — новые и прежние: прежняя переписка ОП (эпизоды Wazzup до
# ноября 2026) остаётся в оценках и ищется «Найти чат», хотя на оценку больше не подбирается.
CHAT_SUBJECTS_OF_DEPARTMENT = {
    OP_DEPARTMENT_CODE: tuple(dict.fromkeys((OP_CHAT_SUBJECT, SUBJECT_WZ_EPISODE))),
    SZOV_DEPARTMENT_CODE: (SUBJECT_C2D_SNAPSHOT,),
    TEZ_DEPARTMENT_CODE: (SUBJECT_CA_EPISODE,),
}
# Отдел по виду переписки — запасной ответ, когда отдел разговора не нашёлся (у оператора нет
# направления): блок «водители, а не пассажиры» промпта. Снимок делят СЗоВ и ОП — у обоих блок
# один и тот же, поэтому снимку назван СЗоВ; эпизод Wazzup бывает только у ОП, ChatApp — у Тез КЦ.
DEPARTMENT_BY_CHAT_SUBJECT = {
    SUBJECT_WZ_EPISODE: OP_DEPARTMENT_CODE,
    SUBJECT_C2D_SNAPSHOT: SZOV_DEPARTMENT_CODE,
    SUBJECT_CA_EPISODE: TEZ_DEPARTMENT_CODE,
}


def chat_subject_kind(department_code) -> str | None:
    return CHAT_SUBJECT_BY_DEPARTMENT.get(normalise_department_code(department_code))


def chat_subject_kinds(department_code) -> tuple:
    """Все виды переписки отдела: нынешний источник первым, прежние — за ним."""
    return CHAT_SUBJECTS_OF_DEPARTMENT.get(normalise_department_code(department_code), ())


# Направление, из которого берутся КРИТЕРИИ для переписки, когда оператор
# числится на другом направлении. Техменеджеры ТЭЗ сидят на «ТП линия» (83), а
# чат положено оценивать по шкале «ТП чат» (84) — та же карта, что у кнопки
# «Случайный чат» в журнале (CHATAPP_CHAT_DIRECTION_MAP в bot_schedule2.py).
# Задана id, а не именами, намеренно — см. [[direction-rename-detaches-operators]].
def _parse_direction_map(raw) -> dict:
    out = {}
    for chunk in str(raw or "").replace(";", ",").split(","):
        chunk = chunk.strip()
        if not chunk or ":" not in chunk:
            continue
        left, right = chunk.split(":", 1)
        try:
            out[int(left)] = int(right)
        except ValueError:
            continue
    return out


CHAT_CRITERIA_DIRECTION_MAP = _parse_direction_map(
    env("AI_QA_CHAT_CRITERIA_MAP", "83:84"))

# --- Эпизоды чатов Wazzup (Верификаторы) ---
# Направления Верификаторов не хардкодятся: как и кнопка «Случайный чат», они
# определяются кодом отдела + маркером в названии направления, поэтому новое или
# переименованное направление подхватывается без правки кода.
WZ_DEPARTMENT_CODE = str(env("WZ_RANDOM_CHAT_DEPARTMENT_CODE", "op")).strip().lower()
WZ_DIRECTION_MARKER = str(env("WZ_RANDOM_CHAT_DIRECTION_MARKER", "верификатор")).strip().lower()
# Порог атрибуции: в одном эпизоде могут отвечать несколько операторов, и оценка
# «в одни руки» тогда несправедлива. Оцениваем только если доля ответов
# доминирующего оператора не ниже порога (см. wazzup_episodes.operator_share).
WZ_MIN_OPERATOR_SHARE = float(env("WZ_MIN_OPERATOR_SHARE", "0.9"))
# Минимум сообщений оператора: два «ок» невозможно оценить по 15 критериям.
WZ_MIN_OPERATOR_MESSAGES = int(env("WZ_MIN_OPERATOR_MESSAGES", "2"))

# --- Эпизоды чатов ChatApp (Тез КЦ) ---
# chatapp_episodes построены тем же ночным билдером, что и wazzup_episodes
# (нарезка по паузе, kind/operator_share/human_outbound_count те же колонки),
# поэтому порог атрибуции по умолчанию тот же. Отдельные переменные заведены не
# ради другого числа, а чтобы ТЭЗ можно было подкрутить, не задев Верификаторов.
CA_MIN_OPERATOR_SHARE = float(env("CA_MIN_OPERATOR_SHARE", str(WZ_MIN_OPERATOR_SHARE)))
CA_MIN_OPERATOR_MESSAGES = int(env("CA_MIN_OPERATOR_MESSAGES", str(WZ_MIN_OPERATOR_MESSAGES)))
CA_SOURCE_PROVIDER = "chatapp-episode"

# --- Переписка Chat2Desk (СЗоВ) ---
# Здесь единица другая: у Chat2Desk нет эпизодов, единица — ЗАЯВКА (request), и
# заявка по построению закреплена за одним оператором (c2d_requests.operator_id),
# поэтому порога доли ответов нет и быть не может. Ограничение только по объёму:
# заявка из одного «ок» не оценивается по 16 критериям.
#
# Сырых сообщений Chat2Desk локально НЕТ вовсе (таблицы c2d_messages не
# существует) — единственная местная копия переписки это c2d_chat_snapshots.
# messages, поэтому субъектом взят СНАПШОТ, а не заявка: пул уже скачанных
# переписок оценивается без обращения к API, чья месячная квота почти выедена.
C2D_MIN_OPERATOR_MESSAGES = int(env("C2D_MIN_OPERATOR_MESSAGES",
                                    str(WZ_MIN_OPERATOR_MESSAGES)))
C2D_SOURCE_PROVIDER = "chat2desk-snapshot"

# --- Переписка Syntony (СЗоВ с 20.11.2026, SZOV-9; ОП с 17.11.2026, IC-362) ---
# Номера СЗоВ переехали из Chat2Desk в Syntony, номера Верификаторов ОП — из Wazzup. Субъект —
# снимок переписки (c2d_chat_snapshots, source='syntony', их замораживает syntony_chats/qa.py):
# журнал и ИИ-оценка делят один снимок, как у Chat2Desk. Отдел снимка — по направлению
# сотрудника, как у всех субъектов (номера СЗоВ и ОП в Syntony не пересекаются). Единица здесь —
# ЭПИЗОД с автором у каждого ответа, поэтому гейт честной оценки — доля ответов оператора, как у
# Wazzup; порог объёма — тот же, что у Chat2Desk.
SYN_SNAPSHOT_SOURCE = "syntony"
C2D_SNAPSHOT_SOURCES = ("chat2desk", SYN_SNAPSHOT_SOURCE)
# Тот же порог читает «Случайный чат» журнала (syntony_chats.qa.min_operator_share): чат, где
# никто не дал 90 % ответов, не берётся в проверку вовсе — ни человеком, ни ИИ.
SYN_MIN_OPERATOR_SHARE = float(env("SYN_MIN_OPERATOR_SHARE", "0.9"))
SYN_SOURCE_PROVIDER = "syntony-snapshot"
CHAT_SOURCE_MODEL = "episode-transcript-v1"

# --- Вложения чатов: изображения (Claude vision) и голосовые (Soniox) ---
# Транскрипт эпизода содержит только заглушки ([фото], [голосовое]); без их
# содержания оценка слепа. Описание считается один раз и хранится в
# wz_media_annotations (переживает 45-дневный ретеншн сырых сообщений).
# Умолчание — `glm-5.3-flash`: модель нативно мультимодальна и читает то, чего
# Claude здесь не читал вовсе. Проверено запросами 28.08.2026 на живом API:
# картинка (чек Kaspi) — 5,5 с и 444 входных токена, PDF — 11 с, пятисекундное
# видео — 6 с и 1 581 токен, все пять кадров перечислены верно. Вернуться на
# Claude — одна переменная AI_QA_MODEL_VISION=claude-sonnet-5.
# Имя AI_QA_MODEL_VISION основное; CLAUDE_MODEL_VISION оставлено как совместимость.
CLAUDE_MODEL_VISION = env("AI_QA_MODEL_VISION") or env("CLAUDE_MODEL_VISION", "glm-5.3-flash")
# У GLM это уровень рассуждений (low/high/max). Для вложений хватает low: описание
# картинки — не рассуждение, а чтение, и high удвоил бы и время, и выход.
CLAUDE_VISION_EFFORT = env("CLAUDE_VISION_EFFORT", "low")
# Плотный документ (паспорт, договор) не должен обрезаться на середине: обрезанный
# ответ считается неудачей и повторяется, поэтому лимит взят с запасом.
VISION_MAX_TOKENS = int(env("CLAUDE_VISION_MAX_TOKENS", "2500"))
# Anthropic принимает изображения до 5 МБ на картинку; крупнее не тянем вовсе,
# чтобы не ловить 413 после платной загрузки.
MEDIA_MAX_BYTES = int(env("WZ_MEDIA_MAX_BYTES", str(5 * 1024 * 1024)))
MEDIA_HTTP_TIMEOUT = float(env("WZ_MEDIA_HTTP_TIMEOUT", "30"))
MEDIA_IMAGE_TYPES = ("image",)
MEDIA_AUDIO_TYPES = ("audio",)
MEDIA_DOCUMENT_TYPES = ("document",)
# PDF уходит в запрос целиком. Предел запроса Anthropic — 32 МБ, поэтому сырой
# файл ограничиваем с запасом на base64 (+33%). Ограничение по страницам (600)
# проверяет сама модель — считать их локально нечем (PDF-библиотек в проекте нет),
# и отказ придёт понятной ошибкой, а не молчанием.
MEDIA_PDF_MAX_BYTES = int(env("WZ_MEDIA_PDF_MAX_BYTES", str(16 * 1024 * 1024)))
# Документ длиннее картинки: ответ должен помещаться целиком (обрезанный = неудача).
DOCUMENT_MAX_TOKENS = int(env("CLAUDE_DOCUMENT_MAX_TOKENS", "3000"))
# Сколько вложений максимум расшифровываем на один эпизод (страховка от чата,
# где клиент прислал 200 фото: и по деньгам, и по времени открытия карточки).
MEDIA_MAX_PER_EPISODE = int(env("WZ_MEDIA_MAX_PER_EPISODE", "24"))
# --- Видео ---
# Claude видео не читал вовсе, поэтому оно молча выпадало из транскрипта эпизода:
# сообщение с роликом выглядело как пустое. GLM-5.3-Flash его читает.
# Вендорский предел — 200 МБ на ролик, но 20 МБ здесь НАШ и намеренно ниже: файл
# уезжает в тело запроса как base64, то есть плюс треть веса, и двухсотмегабайтный
# ролик означал бы запрос на четверть гигабайта. Цену всё равно задаёт не вес, а
# длительность: модель разбирает видео на 2 кадра в секунду (fps=2 в конфигурации
# видеопроцессора), и пятисекундный ролик весом 5,9 КБ стоил 1 581 входной токен.
# Длительность вендор не ограничивает нигде в документации — предел ставит контекст.
MEDIA_VIDEO_MAX_BYTES = int(env("WZ_MEDIA_VIDEO_MAX_BYTES", str(20 * 1024 * 1024)))
MEDIA_VIDEO_TYPES = ("video",)
# Ролик описывается тем же коротким JSON, что и картинка, но кадров в нём больше.
VIDEO_MAX_TOKENS = int(env("WZ_VIDEO_MAX_TOKENS", "3000"))
# Бюджет ОТКРЫТИЯ КАРТОЧКИ: расшифровать 24 вложения по очереди — это минуты
# ожидания в одном HTTP-запросе. Остальное доберёт ночной пакетный прогон.
MEDIA_MAX_INTERACTIVE = int(env("WZ_MEDIA_MAX_INTERACTIVE", "8"))
# Batch API ограничивает размер запроса; картинка в base64 весит мегабайты,
# поэтому «весь месяц одним POST» упёрся бы в предел и в память процесса.
# Массовое описание вложений у провайдера БЕЗ пакетного режима (Z.ai): считаем сами
# в несколько потоков. Потоков меньше, чем у оценки звонков: вложение — это ещё и
# скачивание файла, и лимит конкурентности аккаунта общий с ночным прогоном оценок.
MEDIA_LOCAL_WORKERS = int(env("WZ_MEDIA_LOCAL_WORKERS", "8"))
# Видео читается дольше картинки, а качается ещё дольше.
MEDIA_LOCAL_TIMEOUT = float(env("WZ_MEDIA_LOCAL_TIMEOUT", "300"))

MEDIA_BATCH_MAX_BYTES = int(env("WZ_MEDIA_BATCH_MAX_BYTES", str(64 * 1024 * 1024)))
MEDIA_BATCH_MAX_ITEMS = int(env("WZ_MEDIA_BATCH_MAX_ITEMS", "200"))
# Предел ожидания батча: без него подвисший батч молча вешал бы ночной прогон.
MEDIA_BATCH_DEADLINE_S = int(env("WZ_MEDIA_BATCH_DEADLINE_S", str(6 * 3600)))

# --- Ежедневная выборка на ИИ-оценку (call_qa.daily_sample) ---
# Решение владельца 30.09.2026: каждую ночь по каждому направлению каждого отдела
# оценивать до N случайных звонков и до N переписок вчерашнего дня; оценки
# ложатся в «Очередь ревью» на свой день, и там их проверяют супервайзеры.
# Выключатель нужен без выкладки: выборка тратит деньги каждую ночь.
AI_QA_DAILY_SAMPLE_ENABLED = str(env("AI_QA_DAILY_SAMPLE_ENABLED", "1")).strip().lower() in {
    "1", "true", "yes", "on",
}
AI_QA_DAILY_SAMPLE_SIZE = max(1, min(200, int(env("AI_QA_DAILY_SAMPLE_SIZE", "30"))))
# Потоков оценки. Четыре, а не шестнадцать, как у пакетного прогона: выборка идёт
# ночью, двести семьдесят оценок укладываются в пару часов и так, а у аккаунта
# Z.ai остаются слоты теневым прогонам (RAG_SHADOW_WORKERS) и карточкам. Теневой
# прогон — вторая оценка того же разговора с RAG — идёт у каждого направления в
# режиме shadow (у звонков ОП 72/73/74 режим active, теней нет), то есть вызовов
# модели за ночь примерно в 1,7 раза больше числа оценок; по деньгам это копейки.
AI_QA_DAILY_SAMPLE_WORKERS = max(1, min(16, int(env("AI_QA_DAILY_SAMPLE_WORKERS", "4"))))
# Сколько раз пробуем оценить разговор выборки, прежде чем заменить его другим.
# Попытка — это один проход: запись моста, которая не доехала к концу прохода,
# тоже тратит попытку, иначе сгоревший заказ держал бы место в выборке вечно.
AI_QA_DAILY_SAMPLE_MAX_ATTEMPTS = max(1, int(env("AI_QA_DAILY_SAMPLE_MAX_ATTEMPTS", "3")))
# Сколько проход ждёт записи, которые везёт мост отдела продаж (обычно минуты).
AI_QA_DAILY_SAMPLE_AUDIO_WAIT_S = max(0, int(env("AI_QA_DAILY_SAMPLE_AUDIO_WAIT_S", "1800")))
# Длительность звонков выборки — СВОЯ, а не окно «Деления звонков» (решение владельца
# 01.10.2026): от 5 секунд и без верхней границы. Окно «Деления» (60–300 с) подобрано под
# ручную прослушку, а у «ОП линии» Тез КЦ две трети разговоров короче минуты — с ним
# выборка набирала 15–24 звонка вместо 30. Верхняя граница 0 — без предела.
AI_QA_DAILY_SAMPLE_MIN_DURATION_S = max(0, int(env("AI_QA_DAILY_SAMPLE_MIN_DURATION_S", "5")))
AI_QA_DAILY_SAMPLE_MAX_DURATION_S = max(0, int(env("AI_QA_DAILY_SAMPLE_MAX_DURATION_S", "0")))
# Чаты СЗоВ выборка скачивает сама через API Chat2Desk (около трёх запросов на чат):
# готовых снапшотов за день — 5–30, а нужно 30. На той же месячной квоте (~100 тыс.)
# живёт суточный синк статистики, поэтому при остатке ниже этого запаса выборка API
# не трогает и берёт только готовые снапшоты.
AI_QA_DAILY_SAMPLE_C2D_QUOTA_RESERVE = max(0, int(env("AI_QA_DAILY_SAMPLE_C2D_QUOTA_RESERVE", "15000")))
# Предел одного прохода: недоделанное подхватит следующий проход того же дня.
# Два с половиной часа, а не три: проходы стоят в 05:10 и 08:10, и начатые к
# пределу оценки ещё доделываются (до нескольких минут каждая) — с тремя часами
# первый проход всегда залезал бы на время второго.
AI_QA_DAILY_SAMPLE_BUDGET_S = max(60, int(env("AI_QA_DAILY_SAMPLE_BUDGET_S", str(9000))))
# --- Звонки удалённого КЦ и поиск фрода (задача SZOV-2, владелец 10.11.2026) ---
# Звонки базы удалённого КЦ (раздел «Удаленный КЦ», dial_list) оцениваются через
# направление «Обзвон — подписание АВР» отдела СЗоВ — кто бы ни звонил: фронт-офисы,
# удалённые операторы, СЗоВ. Направление — канонический id живой строки шкалы (id
# держится при правках критериев, см. save_directions); 0 — звонки удалённого КЦ не
# оцениваются вовсе (выключатель без выкладки).
REMOTE_CC_DEPARTMENT_CODE = "remote_cc"
REMOTE_CC_QA_DIRECTION_ID = max(0, int(env("AI_QA_REMOTE_CC_DIRECTION_ID", "96")))
# Звонки под триггерами фрода оцениваются СВЕРХ случайной выборки (владелец выбрал
# «Да, сверх 30 случайных»). Потолок — страховка от дня, когда триггеры сработают
# на сотни звонков: в октябре их было 5–40 в день. Отброшенное пишется в лог.
AI_QA_FRAUD_TRIGGER_DAILY_CAP = max(0, int(env("AI_QA_FRAUD_TRIGGER_DAILY_CAP", "120")))
# Сводка дня (call_qa.digest) после каждого прохода выборки. Выключатель — на случай,
# если генерацию надо остановить без выкладки: она тоже тратит деньги каждую ночь
# (около $0,1 на отдел). Вручную, кнопкой в разделе, сводка пишется и при выключенном.
AI_QA_DIGEST_ENABLED = str(env("AI_QA_DIGEST_ENABLED", "1")).strip().lower() in {
    "1", "true", "yes", "on",
}

# --- Хранилища ---
GCS_BUCKET = env("GCS_BUCKET", "my-app-audio-uploads")


def _pg_kwargs():
    """Параметры подключения, как у приложения (POSTGRES_*). None — если не заданы."""
    host = env("POSTGRES_HOST")
    if not host:
        return None
    return dict(dbname=env("POSTGRES_DB"), user=env("POSTGRES_USER"),
                password=env("POSTGRES_PASSWORD"), host=host, port=env("POSTGRES_PORT", 5432))


def _connect_pg():
    import psycopg2
    from common.pg_session import UtcConnection
    kw = _pg_kwargs()
    if not kw:
        raise RuntimeError("нет настроек БД: задайте POSTGRES_* (как в приложении) или DATABASE_URL(_READONLY)")
    # Сессия в UTC, как у пула приложения (common/pg_session.py): даты оценок и окна «за сутки»
    # считаются в SQL, а у Managed PostgreSQL в Yandex Cloud пояс по умолчанию — Europe/Moscow.
    return psycopg2.connect(connection_factory=UtcConnection, **kw)


def connect_ro():
    """Чтение: локально DATABASE_URL_READONLY, на проде POSTGRES_* (полный доступ, сессия read-only)."""
    import psycopg2
    from common.pg_session import UtcConnection
    url = env("DATABASE_URL_READONLY")
    conn = psycopg2.connect(url, connection_factory=UtcConnection) if url else _connect_pg()
    conn.set_session(readonly=True, autocommit=True)
    return conn


def connect_rw():
    """Запись: DATABASE_URL или POSTGRES_* (полный доступ). Локально (только RO) бросит ошибку."""
    import psycopg2
    from common.pg_session import UtcConnection
    url = env("DATABASE_URL")
    return psycopg2.connect(url, connection_factory=UtcConnection) if url else _connect_pg()

# --- Ревью ---
REVIEW_MODEL_CONF = 0.60   # ниже — на ревью
RETRIEVAL_TOP_K = int(env("RETRIEVAL_TOP_K", "3"))
# Ноль подходящих правил — штатный результат. Ближайший вектор ниже порога в
# промпт не попадает.
RETRIEVAL_MIN_SIMILARITY = float(env("RETRIEVAL_MIN_SIMILARITY", "0.68"))
# Для наблюдаемости сохраняем несколько кандидатов за пределами итогового top-k.
RETRIEVAL_CANDIDATE_MULTIPLIER = int(env("RETRIEVAL_CANDIDATE_MULTIPLIER", "4"))
RETRIEVAL_LEXICAL_MIN_SCORE = float(env("RETRIEVAL_LEXICAL_MIN_SCORE", "0.05"))
# Lexical match only rescues a dense candidate close to the semantic gate; it
# cannot inject an unrelated rule solely because a common word matched.
RETRIEVAL_LEXICAL_DENSE_MARGIN = float(env("RETRIEVAL_LEXICAL_DENSE_MARGIN", "0.08"))

# Controlled production rollout.  ``shadow`` keeps the user-facing verdict on
# the no-RAG path while collecting a paired RAG run; canary selection is stable
# by call ID.  Set ``active`` only after the benchmark gates are met.
RAG_MODE = str(env("RAG_MODE", "shadow")).strip().lower()
RAG_CANARY_PERCENT = max(0, min(100, int(env("RAG_CANARY_PERCENT", "10"))))
RAG_TRACE_REQUIRED = str(env("RAG_TRACE_REQUIRED", "true")).strip().lower() in {
    "1", "true", "yes", "on",
}
RAG_REINDEX_MAX_ATTEMPTS = max(1, int(env("RAG_REINDEX_MAX_ATTEMPTS", "5")))
EVALUATOR_CODE_VERSION = str(env("AI_QA_CODE_VERSION", "ai-qa-2026-07-v3"))  # v3: вердикт Deficiency («Недочёт»)
