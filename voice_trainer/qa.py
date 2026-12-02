"""ИИ-оценка звонка тренажёра — по шкале «ИИ-оценки», тем же движком, что и звонки линии.

Владелец, 02.12.2026: «в разделе тренажёр добавить ИИ-оценку после завершения
тестирования стажёром» — по шкале отдела, чтобы тренер видел, как этот звонок
оценили бы на линии. Поэтому здесь нет своей шкалы и своего промпта: критерии
берутся из мониторинговой шкалы направления (directions.criteria), оценивает
call_qa.evaluation.evaluator.evaluate — тот же вызов, что у звонка из АТС, с теми
же указаниями направления, справкой из вики и разборами (если они включены для
этого направления на линии), а балл считает call_qa.api._ai_score — та же
формула, что у карточки «ИИ-оценки» (критическая ошибка → 0, недочёт — частичный
зачёт, непроверяемое ИИ — в пользу оператора).

Чем звонок тренажёра отличается от звонка линии — и почему это не ломает оценку:
  — записи нет: стенограмма собирается из реплик сессии, ровно в том виде, в
    каком её отдаёт распознавание звонка ([S1]/[S2] по порядку голосов). Реплика
    водителя берётся только в прозвучавшей части: чего стажёр не слышал, того и
    в записи звонка не было бы;
  — кэша, отпечатков и очереди ревью «ИИ-оценки» здесь нет намеренно: учебный
    звонок не должен попадать в показатели отдела;
  — кто положил трубку, знает iCORE Phone учебного места (ended_by) — как
    телефония знает это о звонке линии.

Шкала — СЗоВ «Основа» (id 70): звонки тренажёра — это входящие водителей в
поддержку, то есть ровно линия СЗоВ. Другая шкала задаётся переменной
TRAINER_QA_DIRECTION_ID без правки кода; архивный id сам уводится на живую
строку направления (load_direction).
"""
from __future__ import annotations

import time

DEFAULT_DIRECTION_ID = 70

# Оценка идёт в фоне: модель «ИИ-оценки» отвечает за десятки секунд. Если под
# упал посреди оценки, строка так и осталась бы «считается» — после этого срока
# она читается как прерванная, и её можно запустить заново.
STALE_AFTER_S = 600

# Кто положил трубку — в словаре телефонии «ИИ-оценки» (call_qa.call_end).
END_PARTIES = ('operator', 'client', 'transfer')

_TEXT_LIMIT = 600


def direction_id(env) -> int:
    """Шкала оценки: TRAINER_QA_DIRECTION_ID или СЗоВ «Основа»."""
    raw = str(env('TRAINER_QA_DIRECTION_ID', '') or '').strip()
    return int(raw) if raw.isdigit() and int(raw) > 0 else DEFAULT_DIRECTION_ID


def end_party(value) -> str | None:
    value = str(value or '').strip().lower()
    return value if value in END_PARTIES else None


def transcript_lines(history) -> list[dict]:
    """Разговор так, как его записала бы линия: кто что сказал ВСЛУХ.

    Реплика водителя — только прозвучавшая часть (heard): оборванный хвост и
    ответ, отменённый потому, что стажёр продолжил говорить, стажёр не слышал.
    Пустые реплики (водитель молча ждёт) в записи не видны вовсе. Две реплики
    одной стороны подряд — одна строка, как у распознавания с разделением голосов.
    """
    lines: list[dict] = []
    speakers: dict[str, int] = {}
    for turn in history or []:
        role = turn.get('role')
        if role not in ('trainee', 'driver'):
            continue
        text = ' '.join(str(turn.get('heard', turn.get('text')) or '').split())
        if not text:
            continue
        who = 'operator' if role == 'trainee' else 'client'
        if lines and lines[-1]['who'] == who:
            lines[-1]['text'] = f"{lines[-1]['text']} {text}"
            continue
        speaker = speakers.setdefault(who, len(speakers) + 1)
        lines.append({'speaker': speaker, 'who': who, 'text': text})
    return lines


def transcript_text(lines) -> str:
    return '\n'.join(f"[S{line['speaker']}] {line['text']}" for line in lines)


def _usage(result: dict) -> dict:
    calls = ((result or {}).get('_llm_meta') or {}).get('calls') or []
    tokens_in = sum(int((call.get('usage') or {}).get('input_tokens') or 0) for call in calls)
    tokens_out = sum(int((call.get('usage') or {}).get('output_tokens') or 0) for call in calls)
    models = sorted({str(call.get('model')) for call in calls if call.get('model')})
    return {'calls': len(calls), 'in': tokens_in, 'out': tokens_out, 'models': models}


def shape(direction: dict, result: dict, score, *, department, use_rag: bool,
          elapsed_ms: int) -> dict:
    """Ответ оценщика → запись для trainer_sessions.qa (и для экрана)."""
    by_idx = {c['idx']: c for c in direction.get('criteria') or []}
    rows = []
    for item in (result or {}).get('per_criterion') or []:
        criterion = by_idx.get(item.get('idx')) or {}
        rows.append({
            'idx': item.get('idx'),
            'name': str(item.get('name') or criterion.get('name') or '')[:200],
            'verdict': item.get('verdict'),
            'source': item.get('source'),
            'comment': str(item.get('comment') or '').strip()[:_TEXT_LIMIT],
            'quote': str(item.get('evidence_quote') or '').strip()[:300],
            'weight': criterion.get('weight'),
            'critical': bool(criterion.get('is_critical')),
        })
    usage = _usage(result)
    return {
        'score': score,
        'scale': {'id': int(direction['id']), 'name': direction.get('name'),
                  'department': department},
        'criteria': rows,
        'overall': str((result or {}).get('overall_comment') or '').strip()[:2000],
        'models': usage['models'],
        'tokens': {'in': usage['in'], 'out': usage['out']},
        'llm_calls': usage['calls'],
        'rag': bool(use_rag),
        'elapsed_ms': int(elapsed_ms),
    }


def evaluate(history, *, scale_id: int, session_id: int | None = None,
             ended_by: str | None = None) -> dict:
    """Оценка звонка по шкале направления scale_id → запись для trainer_sessions.qa.

    Бросает исключение, если оценивать нечего или движок отказал: фоновая задача
    пишет причину в строку сессии, и тренер видит её вместо балла.
    """
    from call_qa import api as qa_api
    from call_qa import config as qa_config
    from call_qa.evaluation import criteria as criteria_mod
    from call_qa.evaluation import criterion_config as cc
    from call_qa.evaluation import evaluator

    lines = transcript_lines(history)
    if not any(line['who'] == 'operator' for line in lines):
        raise ValueError('стажёр не сказал ни слова — оценивать нечего')
    started = time.perf_counter()

    direction = criteria_mod.load_direction(int(scale_id))
    cc.apply_to_direction(direction)
    canonical = int(direction['id'])
    department = (qa_api._direction_department_code(canonical)
                  or qa_config.SZOV_DEPARTMENT_CODE)
    # Звонок линии СЗоВ — это звонок из АТС; тот же вид субъекта даёт то же
    # вступление промпта и тот же блок «отдел работает с водителями».
    subject_kind = qa_config.SUBJECT_IMPORTED_CALL
    # Разборы модераторов — ровно как у звонков этого направления на линии:
    # включены там — включены и здесь, в тени или выключены — нет.
    rollout = qa_api._rag_rollout(canonical, int(session_id or 0), subject_kind)
    use_rag = bool(rollout.get('rag_enabled'))
    snapshot_id = None
    if use_rag:
        from call_qa.rag import knowledge
        conn = qa_config.connect_rw()
        try:
            with conn:
                context = knowledge.ensure_knowledge_context(conn, direction=direction)
            snapshot_id = context['snapshot']['id']
        finally:
            conn.close()

    result = evaluator.evaluate(
        transcript_text(lines), direction, use_rag=use_rag,
        knowledge_snapshot_id=snapshot_id, subject_kind=subject_kind,
        department=department, call_end_party=end_party(ended_by))
    score = qa_api._ai_score(direction, result)
    return shape(direction, result, score, department=department, use_rag=use_rag,
                 elapsed_ms=int((time.perf_counter() - started) * 1000))
