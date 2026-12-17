# -*- coding: utf-8 -*-
"""Проход дня разбора нецелевых: выгрузка → материалы → расшифровка → анализ (БФТ, раздел 3).

Проход идемпотентный и повторяемый: всё сделанное лежит в таблицах, и следующий проход того же
дня берёт только незаконченное. Так устроено расписание (bot_schedule2, nontarget_tick_job):
в 06:00 — выгрузка вчерашнего дня и заказ записей, дальше каждые 10 минут — расшифровка того, что
мост уже принёс, и анализ готовых заявок. Запись, которой нет дольше AUDIO_WAIT_LIMIT, не держит
заявку: она разбирается без неё (в ленте видно «запись не пришла»).

Замок прохода — сессионный advisory-лок на своём соединении (как у ежедневной выборки ИИ): при
выкладке живут два экземпляра, и второй проход в это время пропускается. Транзакций на время
внешних вызовов (Syntony, станция, Soniox, модель) не держим: каждая запись — своя короткая.

Сбой шага по заявке не роняет проход: ошибка пишется в строку, заявка пробуется следующим проходом,
после MAX_ATTEMPTS — «не разобрана», и сводка отправится с пометкой о необработанных (НФТ).
"""

from __future__ import annotations

import logging
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta

from call_qa.providers import ZaiBalanceError

from . import analyze as nt_analyze
from . import contacts, media, report, rules, store, syntony
from .syntony import ALMATY

logger = logging.getLogger(__name__)

PASS_LOCK = (71631, 1)          # 71630 — ежедневная выборка ИИ-оценки
AUDIO_WAIT_LIMIT = timedelta(minutes=90)
# Сбой модели или Soniox — повтор следующим тиком (через 10 минут); пять попыток — около часа.
MAX_ATTEMPTS = 5
WORKERS = 3                     # расшифровки записей параллельно
# Заявки параллельно: модель (GLM через Z.ai) отвечает 429 уже при ~6 одновременных запросах, а в
# 05:10 и 08:10 рядом идёт ежедневная выборка ИИ-оценки — двух потоков хватает, чтобы ~100
# разговоров дня разобрать за час-полтора, и Z.ai не захлёбывается.
LEAD_WORKERS = 2
PASS_BUDGET_SECONDS = 25 * 60
MAX_FETCH_BACK = timedelta(days=7)
VOICE_CONTENT = ('audio', 'voice', 'ptt')


class Deps:
    """Внешний мир прохода — подменяется в тестах."""

    def __init__(self, **overrides):
        from syntony_leads import client as leads_client
        self.fetch = leads_client.fetch
        self.transcribe_call = media.transcribe_call
        self.transcribe_voice = media.transcribe_voice
        self.fetch_voice = media.fetch_voice
        self.download = media.download
        self.analyze = nt_analyze.analyze
        self.now = lambda: datetime.now(ALMATY)
        self.lock = _pass_lock
        self.directory = _load_directory
        for key, value in overrides.items():
            setattr(self, key, value)


@contextmanager
def _pass_lock():
    from call_qa import config
    conn = config.connect_rw()
    try:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s, %s)", PASS_LOCK)
            acquired = bool(cur.fetchone()[0])
        yield acquired
    finally:
        conn.close()


def _load_directory(cursor):
    from cdr import queries as cdr_queries
    try:
        return cdr_queries.load_directory(cursor)
    except Exception:  # noqa: BLE001 — справочник нужен только для подписи и поиска номера
        logger.warning('nontarget: справочник внутренних номеров не прочитан', exc_info=True)
        return {}


def _resolver(directory):
    from cdr import directory as cdr_directory
    return cdr_directory.resolver(directory) if directory else None


# ── 1. Выгрузка ──────────────────────────────────────────────────────────────

def collect(db, day, settings, deps, triggered_by):
    """Закрытия дня из Syntony → qa_nt_leads; заодно свежее состояние уже разобранных заявок."""
    start, _end = syntony.day_bounds(day)
    with db._get_cursor() as cursor:
        mark = store.last_fetch_ok(cursor)
        run_id = store.run_start(cursor, day, 'collect', triggered_by)
    since = start
    now = deps.now()
    if mark is not None and mark < start:
        since = max(mark - timedelta(minutes=5), now - MAX_FETCH_BACK)
    try:
        items = deps.fetch(updated_since=since - timedelta(minutes=1))
    except Exception as exc:  # noqa: BLE001 — ошибка в журнал прохода, без ключа и адреса
        with db._get_cursor() as cursor:
            store.run_finish(cursor, run_id, 'error', {'since': since.isoformat()},
                             [{'step': 'collect', 'error': str(exc)[:300]}])
        raise
    rows, counts = syntony.collect(items, day, settings['extra_reasons'])
    states = {str(item.get('id')): syntony.state_fields(item) for item in items
              if isinstance(item, dict) and item.get('id')}
    totals = report.day_totals(items, day, syntony.closed_any_moment, syntony.dimension_row)
    counts['closed_total'] = totals.get(('all', 'all'), 0)
    with db._get_cursor() as cursor:
        created, reopened = store.upsert_leads(cursor, rows)
        refreshed = store.refresh_states(cursor, states)
        store.replace_day_totals(cursor, day, totals)
        counts.update({'new': created, 'reclosed': reopened, 'refreshed': refreshed,
                       'since': since.isoformat()})
        store.run_finish(cursor, run_id, 'ok', counts)
    return counts


# ── 2. Материалы ─────────────────────────────────────────────────────────────

def _operator_id(cursor, assigned_id):
    """Сотрудник портала по id сотрудника Syntony: окно чатов передаёт Syntony id учётки iCORE
    (partner_user_ids), и он возвращается в статусах операторов — без сверки ФИО."""
    if not assigned_id:
        return None
    try:
        cursor.execute("""
            SELECT partner_user_ids FROM syntony_operator_statuses
             WHERE operator_id = %s AND partner_user_ids IS NOT NULL
             ORDER BY started_at DESC LIMIT 1
        """, (assigned_id,))
        row = cursor.fetchone()
    except Exception:  # noqa: BLE001 — таблицы может не быть на стенде
        return None
    for value in (row[0] if row else None) or []:
        try:
            return int(str(value).strip())
        except ValueError:
            continue
    return None


def _resolve_phones(db, day, leads, directory, sla=None):
    for lead in leads:
        if lead.get('phone') and lead.get('operator_id'):
            continue
        with db._get_cursor() as cursor:
            if not lead.get('phone'):
                phone, source = contacts.resolve_phone(cursor, lead, directory, sla)
                if phone:
                    store.set_phone(cursor, lead['lead_id'], phone, source)
                    lead['phone'], lead['phone_source'] = phone, source
            if not lead.get('operator_id'):
                operator = _operator_id(cursor, lead.get('assigned_id'))
                if operator:
                    store.set_operator(cursor, lead['lead_id'], operator)
                    lead['operator_id'] = operator
    with db._get_cursor() as cursor:
        day_leads = store.leads_for_day(cursor, day)
        merged = contacts.dedupe_by_phone(day_leads)
        store.mark_merged(cursor, merged)
    return merged, day_leads


def _window(lead, merged, day_leads):
    """Окно заявки; у той, к которой сведены дубли номера, — от создания самого раннего."""
    group = [item for item in day_leads if merged.get(item['lead_id']) == lead['lead_id']]
    created = min([lead['created_at']] + [item['created_at'] for item in group])
    return dict(lead, created_at=created), [item['lead_id'] for item in group]


def gather(db, lead, settings, deps, resolver):
    """Звонки и переписка заявки; записи заказаны, голосовые расшифрованы. → (лента, ждём ли записи)."""
    short = settings['sla']['short_call_seconds']
    with db._get_cursor() as cursor:
        calls = contacts.lead_calls(cursor, lead, lead['phone'], resolver) if lead.get('phone') else []
        messages = contacts.lead_messages(cursor, lead, lead.get('phone'))
        store.upsert_calls(cursor, calls)
        rows = store.calls_by_keys(cursor, [(c['linkedid'], c['phone']) for c in calls])
        for call in calls:
            row = rows.get(call['linkedid']) or {}
            if row.get('state') not in (None, 'new'):
                continue
            needs, why = contacts.call_needs_audio(call, short)
            if not needs:
                store.set_call_state(cursor, call['linkedid'], call['phone'], why)
                row['state'] = why
            else:
                job_id = media.enqueue_call_audio(cursor, call['linkedid'], call['recording_url'])
                store.set_call_state(cursor, call['linkedid'], call['phone'], 'waiting', audio_job_id=job_id)
                row.update(state='waiting', audio_job_id=job_id)
            rows[call['linkedid']] = row
        voice_ids = [m['id'] for m in messages if m['content'] in VOICE_CONTENT and m['who'] in ('client', 'manager')]
        known = store.voices(cursor, voice_ids)
    for message_id in voice_ids:
        if message_id in known:
            continue
        try:
            data, kind = deps.fetch_voice(message_id)
            text, duration = deps.transcribe_voice(data, media.suffix_for(kind))
            error = None
        except Exception as exc:  # noqa: BLE001 — голосовое не должно ронять заявку
            text, duration, error = None, None, str(exc)[:300]
        with db._get_cursor() as cursor:
            store.save_voice(cursor, message_id, text, duration, error)
        known[message_id] = {'text': text, 'state': 'error' if error else 'done'}
    voices = {key: value['text'] for key, value in known.items() if value.get('text')}
    timeline = contacts.build_timeline(calls, messages, rows, voices)
    waiting = any((rows.get(c['linkedid']) or {}).get('state') == 'waiting' for c in calls)
    return timeline, waiting, calls


# ── 3. Записи ────────────────────────────────────────────────────────────────

def _transcribe_one(db, deps, call):
    try:
        data = deps.download(call['audio_path'])
        result = deps.transcribe_call(data, media.suffix_for(call['audio_path']))
    except Exception as exc:  # noqa: BLE001
        logger.warning('nontarget: расшифровка звонка %s не удалась: %s', call['linkedid'], exc)
        with db._get_cursor() as cursor:
            store.set_call_state(cursor, call['linkedid'], call['phone'], 'error', error=str(exc)[:300])
        return False
    with db._get_cursor() as cursor:
        store.save_transcript(cursor, call['linkedid'], call['phone'], result['transcript'], result['meta'])
    return True


def settle_audio(db, deps, call_keys, pool):
    """Звонки в ожидании записи: пришла — расшифровать, сгорела у моста — «записи нет»."""
    with db._get_cursor() as cursor:
        rows = store.calls_by_keys(cursor, call_keys)
        waiting = [row for row in rows.values() if row.get('state') in ('waiting', 'ready')]
        states = media.audio_jobs_state(cursor, [row.get('audio_job_id') for row in waiting])
        ready = []
        for row in waiting:
            status, path, error = states.get(int(row.get('audio_job_id') or 0), (None, None, None))
            if status == 'done' and path:
                store.set_call_state(cursor, row['linkedid'], row['phone'], 'ready', audio_path=path)
                ready.append(dict(row, audio_path=path))
            elif status in ('missing', 'error'):
                store.set_call_state(cursor, row['linkedid'], row['phone'], 'missing', error=error)
            elif status is None:
                store.set_call_state(cursor, row['linkedid'], row['phone'], 'missing',
                                     error='заказ записи не найден')
    done = sum(1 for ok in pool.map(lambda call: _transcribe_one(db, deps, call), ready) if ok)
    return {'ready': len(ready), 'transcribed': done}


# ── 4. Анализ ────────────────────────────────────────────────────────────────

def _as_local(moment):
    return contacts.local_naive(moment)


def finish(db, lead, timeline, settings, deps):
    """Факты, модель (если был разговор), чек-лист и вердикт → строка заявки."""
    sla = settings['sla']
    calls, messages = contacts.facts_inputs(timeline)
    facts = rules.compute_facts(created=_as_local(lead['created_at']), closed=_as_local(lead['closed_at']),
                                calls=calls, messages=messages, sla=sla, searched=bool(lead.get('phone')))
    ai, ai_meta = None, None
    if facts['dialogue']:
        facts_for_prompt = dict(facts, created_text=_as_local(lead['created_at']).strftime('%d.%m %H:%M'),
                                closed_text=_as_local(lead['closed_at']).strftime('%d.%m %H:%M'))
        ai, ai_meta = deps.analyze(lead, facts_for_prompt, timeline, settings)
        numbers = {str(item.get('n')): item['id'] for item in timeline if item.get('kind') == 'call'}
        for number, voices in (ai.get('manager_voices') or {}).items():
            linkedid = numbers.get(number)
            for item in timeline:
                if item.get('kind') == 'call' and item['id'] == linkedid and item.get('transcript'):
                    item['transcript'] = media.relabel(item['transcript'], voices)
                    with db._get_cursor() as cursor:
                        store.relabel_call(cursor, linkedid, item['transcript'])
    checklist = rules.assemble_checklist(facts, ai, lead.get('reason'), sla, settings['reasons'])
    verdict = rules.decide_verdict(facts, ai, checklist, sla)
    with db._get_cursor() as cursor:
        store.save_result(cursor, lead['lead_id'], timeline=timeline, facts=_facts_json(facts),
                          checklist=checklist, verdict=verdict, ai=ai, ai_meta=ai_meta)
    return verdict


def _facts_json(facts):
    out = {}
    for key, value in facts.items():
        if isinstance(value, datetime):
            value = value.strftime('%Y-%m-%dT%H:%M:%S')
        elif isinstance(value, float):
            value = round(value, 1)          # минуты — до десятых, 17 знаков дроби экрану не нужны
        out[key] = value
    return out


def _process(db, lead, settings, deps, resolver, merged, day_leads, pool):
    """Одна заявка: материалы → (ждём записи | анализ). → 'waiting' | вердикт."""
    windowed, _group = _window(lead, merged, day_leads)
    timeline, waiting, calls = gather(db, windowed, settings, deps, resolver)
    if waiting:
        settle_audio(db, deps, [(c['linkedid'], c['phone']) for c in calls], pool)
        timeline, waiting, calls = gather(db, windowed, settings, deps, resolver)
    since = lead.get('waiting_since')
    if waiting and (since is None or deps.now() - since < AUDIO_WAIT_LIMIT):
        with db._get_cursor() as cursor:
            store.set_waiting(cursor, lead['lead_id'], timeline, None)
        return 'waiting'
    return finish(db, windowed, timeline, settings, deps)


def run_day(db, day, *, triggered_by='scheduler', do_collect=True, deps=None, budget=PASS_BUDGET_SECONDS):
    """Проход дня. → {'status', 'counts', 'errors'}."""
    deps = deps or Deps()
    started = time.monotonic()
    with deps.lock() as acquired:
        if not acquired:
            logger.info('nontarget: другой проход ещё идёт — пропускаю (%s)', triggered_by)
            return {'status': 'busy'}
        with db._get_cursor() as cursor:
            settings, _meta = store.load_settings(cursor)
        counts, errors = {}, []
        if do_collect:
            try:
                counts['collect'] = collect(db, day, settings, deps, triggered_by)
            except Exception as exc:  # noqa: BLE001
                logger.exception('nontarget: выгрузка из Syntony за %s не удалась', day)
                errors.append({'step': 'collect', 'error': str(exc)[:300]})
        with db._get_cursor() as cursor:
            leads = store.leads_to_process(cursor, day)
            if not leads:
                # Разбирать нечего — в журнал не пишем: тик раз в 10 минут засыпал бы его пустыми строками.
                return {'status': 'success' if not errors else 'partial', 'counts': counts, 'errors': errors}
            run_id = store.run_start(cursor, day, 'analyze', triggered_by)
            directory = deps.directory(cursor)
        resolver = _resolver(directory)
        tally = {'leads': len(leads), 'done': 0, 'waiting': 0, 'failed': 0, 'merged': 0}
        try:
            merged, day_leads = _resolve_phones(db, day, leads, directory, settings['sla'])
            tally['merged'] = len(merged)
            todo = [lead for lead in leads if lead['lead_id'] not in merged]

            def one(lead):
                if time.monotonic() - started > budget:
                    return 'skipped', None
                try:
                    return 'ok', _process(db, lead, settings, deps, resolver, merged, day_leads, pool)
                except ZaiBalanceError:
                    # Отказал счёт модели, а не заявка: попытку не тратим — иначе пять тиков без
                    # денег закрывают день как «не разобрана» (17.12.2026 — 93 заявки). Проход не
                    # останавливаем: заявкам без разговоров модель не нужна, а записи — закажутся.
                    return 'no_money', None
                except Exception as exc:  # noqa: BLE001 — одна заявка не роняет проход
                    logger.exception('nontarget: заявка %s не разобрана', lead['lead_id'])
                    give_up = int(lead.get('attempts') or 0) + 1 >= MAX_ATTEMPTS
                    with db._get_cursor() as cursor:
                        store.save_error(cursor, lead['lead_id'], exc, give_up)
                    return 'failed', str(exc)[:300]

            with ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix='nt-asr') as pool, \
                    ThreadPoolExecutor(max_workers=LEAD_WORKERS, thread_name_prefix='nt-lead') as leads_pool:
                for lead, (kind, result) in zip(todo, leads_pool.map(one, todo)):
                    if kind in ('skipped', 'no_money'):
                        tally[kind] = tally.get(kind, 0) + 1
                    elif kind == 'failed':
                        tally['failed'] += 1
                        errors.append({'step': 'lead', 'lead_id': lead['lead_id'], 'error': result})
                    elif result == 'waiting':
                        tally['waiting'] += 1
                    else:
                        tally['done'] += 1
                        tally[result] = tally.get(result, 0) + 1
            if tally.get('skipped'):
                errors.append({'step': 'analyze', 'error': 'время прохода вышло — %d заявок разберёт следующий'
                               % tally['skipped']})
            if tally.get('no_money'):
                logger.error('nontarget: на счёте Z.ai кончились деньги, за %s ждут пополнения заявок: %d',
                             day, tally['no_money'])
                errors.append({'step': 'analyze', 'error': 'на счёте Z.ai кончились деньги, ждут '
                               'пополнения заявок: %d' % tally['no_money']})
        finally:
            status = 'ok' if not errors else ('partial' if tally['done'] or counts else 'error')
            with db._get_cursor() as cursor:
                store.run_finish(cursor, run_id, status, tally, errors)
        counts['analyze'] = tally
        return {'status': 'success' if not errors else 'partial', 'counts': counts, 'errors': errors}


def collect_day(db, day, *, triggered_by='scheduler', deps=None):
    """Только выгрузка дня (сегодняшние закрытия по часу) — под тем же замком, что проход."""
    deps = deps or Deps()
    with deps.lock() as acquired:
        if not acquired:
            return {'status': 'busy'}
        with db._get_cursor() as cursor:
            settings, _meta = store.load_settings(cursor)
        return {'status': 'success', 'counts': collect(db, day, settings, deps, triggered_by)}


def reanalyze(db, lead_id, *, deps=None):
    """«Переразобрать» из карточки: материалы заново (новые звонки и переписка), запись — что есть."""
    deps = deps or Deps()
    with db._get_cursor() as cursor:
        settings, _meta = store.load_settings(cursor)
        lead = store.get_lead(cursor, lead_id)
        if lead is None:
            raise LookupError('Заявка не найдена')
        directory = deps.directory(cursor)
        day_leads = store.leads_for_day(cursor, lead['report_day'])
    merged = contacts.dedupe_by_phone(day_leads)
    keeper = merged.get(lead_id)
    if keeper:
        raise LookupError('Заявка сведена к последнему закрытию того же номера — разбор там')
    windowed, _group = _window(lead, merged, day_leads)
    resolver = _resolver(directory)
    with ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix='nt-asr') as pool:
        timeline, waiting, calls = gather(db, windowed, settings, deps, resolver)
        if waiting:
            settle_audio(db, deps, [(c['linkedid'], c['phone']) for c in calls], pool)
            timeline, waiting, calls = gather(db, windowed, settings, deps, resolver)
    return finish(db, windowed, timeline, settings, deps)
