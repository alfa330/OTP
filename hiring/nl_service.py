# -*- coding: utf-8 -*-
"""Операции вкладки «Нелинейные вакансии» (hiring/nonlinear.py): одна операция — одна транзакция.

Сервис живёт при HiringService (его курсор, часы, бакет и адрес портала) — HiringService.nonlinear. Права — у каждой
операции: вкладка открыта HRD, суперадмину и тем, кому они её открыли (access.can_nonlinear); открывать её другим —
HRD и суперадмин (access.can_grant_nonlinear).

Отклики hh.kz закреплённой вакансии приходят сюда из доклада моста (HiringService._hh_take → intake_hh) в той же
транзакции, что и тема hh: тема занята — резюме заведено, и наоборот. Порядок блокировок тот же, что у доклада моста:
сначала строка интеграции hh, потом вакансия — закрепление и снятие связи берут их в этом же порядке.
"""

import logging
import uuid
from datetime import timedelta

from . import access, nl_queries as q, nonlinear as nl, queries
from .nonlinear import NlError

log = logging.getLogger(__name__)

# Уволенные, которых предлагать в «ФИО заменяемого», — ушедшие за этот срок.
FIRED_WINDOW = timedelta(days=400)


def _forbidden(message='Вкладка «Нелинейные вакансии» вам не открыта'):
    return NlError(message, 'HIRING_NL_FORBIDDEN', 403)


def _not_found(what='Вакансия'):
    return NlError('%s не найдена' % what, 'HIRING_NL_NOT_FOUND', 404)


class NonlinearService:
    def __init__(self, owner):
        self._owner = owner

    # ─── Общее ───────────────────────────────────────────────────────────────

    def _cursor(self):
        return self._owner._cursor()

    def _now(self):
        return self._owner._now()

    @property
    def base_url(self):
        return getattr(self._owner, '_base_url', None)

    @staticmethod
    def _require(ctx):
        if not access.can_nonlinear(ctx):
            raise _forbidden()

    @staticmethod
    def _require_grant(ctx):
        if not access.can_grant_nonlinear(ctx):
            raise NlError('Открывать вкладку другим может HRD или суперадмин', 'HIRING_NL_FORBIDDEN', 403)

    @staticmethod
    def _event(cursor, ctx, vacancy_id, candidate_id, kind, body, now, meta=None):
        q.add_event(cursor, vacancy_id, candidate_id, kind, body, ctx.get('user_id') if ctx else None,
                    (ctx or {}).get('name') or 'Система', now, meta)

    # ─── Справочники ─────────────────────────────────────────────────────────

    def meta(self, ctx):
        """Всё, что нужно формам вкладки: списки, люди для «Ответственного», вакансии hh, которые видит мост."""
        self._require(ctx)
        with self._cursor() as cursor:
            responsible = set(q.granted_ids(cursor)) | set(q.hrd_user_ids(cursor)) | {int(ctx['user_id'])}
            hh_row = queries.get_integration(cursor, 'hh') or {}
            links = q.hh_links(cursor)
            payload = {
                'companies': q.companies(cursor),
                'departments': queries.departments(cursor),
                'recruiters': q.access_candidates(cursor, responsible),
                'plan_days': q.default_plan_days(cursor),
            }
        catalog = ((hh_row.get('cursor') or {}).get('vacancies') or []) if isinstance(hh_row.get('cursor'), dict) else []
        payload['hh_vacancies'] = [
            dict(item, linked=({'id': links[str(item['id'])]['id'], 'title': links[str(item['id'])]['title']}
                               if str(item.get('id')) in links else None))
            for item in catalog if isinstance(item, dict) and item.get('id')
        ]
        payload.update({
            'statuses': [{'code': code, 'label': nl.STATUS_LABELS[code]} for code in nl.STATUSES],
            'kinds': [{'code': code, 'label': label} for code, label in nl.KINDS],
            'categories': [{'code': code, 'label': label} for code, label in nl.CATEGORIES],
            'leave_reasons': [{'code': code, 'label': label} for code, label in nl.LEAVE_REASONS],
            'sources': [{'code': code, 'label': label} for code, label in nl.SOURCES],
            'stages': [{'code': code, 'label': label, 'advance': nl.ADVANCE_LABELS.get(code)} for code, label in nl.STAGES],
            'reject_sides': [{'code': code, 'label': label} for code, label in nl.REJECT_SIDES],
            'reject_reasons': {side: [{'code': code, 'label': label} for code, label in items]
                               for side, items in nl.REJECT_REASONS.items()},
            'probation_results': [{'code': code, 'label': label} for code, label in nl.PROBATION_RESULTS],
            'probation_months': nl.DEFAULT_PROBATION_MONTHS,
            'file_max_bytes': nl.FILE_MAX_BYTES,
            'file_types': sorted(nl.FILE_TYPES),
            'can_grant': access.can_grant_nonlinear(ctx),
        })
        return payload

    def people(self, ctx):
        """Сотрудники для выбора: работающие и уволенные за последний год с датой ухода (для «Замены»)."""
        self._require(ctx)
        with self._cursor() as cursor:
            return q.people(cursor, fired_since=self._now().date() - FIRED_WINDOW)

    # ─── Вакансии ────────────────────────────────────────────────────────────

    def _numbers(self, vacancy, counts, accepted, today):
        days = nl.days_in_work(vacancy, today)
        started = [person for person in accepted if person.get('start_date')]
        return {
            'funnel': [{'code': code, 'label': label, 'count': count} for code, label, count in nl.funnel(counts)],
            'unseen': int((counts or {}).get('unseen') or 0),
            'active': int((counts or {}).get('active') or 0),
            'days_in_work': days,
            'plan_ratio': nl.plan_ratio(vacancy.get('plan_days'), days),
            'overdue': nl.is_overdue(vacancy, today),
            'days_absent': nl.days_absent(vacancy, started, today),
            'close_month': nl.close_month(vacancy.get('closed_at')) if vacancy.get('status') == nl.CLOSED else None,
            'accepted': [self._accepted_view(person) for person in accepted],
        }

    @staticmethod
    def _accepted_view(person):
        return {'id': person['id'], 'full_name': person.get('full_name'),
                'source': nl.source_label(person.get('source'), person.get('source_note')),
                'start_date': person.get('start_date'), 'probation_end': person.get('probation_end'),
                'probation_result': person.get('probation_result')}

    def _vacancy_view(self, vacancy):
        view = dict(vacancy)
        view.update({
            'status_label': nl.STATUS_LABELS.get(vacancy.get('status')),
            'kind_label': nl.KIND_LABELS.get(vacancy.get('kind')),
            'category_label': nl.CATEGORY_LABELS.get(vacancy.get('category')),
            'leave_text': nl.leave_text(vacancy) if vacancy.get('kind') == nl.KIND_REPLACEMENT else None,
            'hh_url': nl.hh_vacancy_url(vacancy.get('hh_vacancy_id')),
            'hh_vacancy_id': str(vacancy['hh_vacancy_id']) if vacancy.get('hh_vacancy_id') else None,
        })
        return view

    def list(self, ctx, filters):
        self._require(ctx)
        today = self._now().date()
        with self._cursor() as cursor:
            rows, tiles = q.list_vacancies(cursor, filters, today)
            ids = [row['id'] for row in rows]
            counts = q.counts(cursor, ids)
            accepted = q.accepted(cursor, ids)
        items = []
        for row in rows:
            view = self._vacancy_view(row)
            for key in ('description', 'portrait', 'requirements', 'close_comment', 'leave_note'):
                view.pop(key, None)
            view['numbers'] = self._numbers(row, counts.get(row['id']), accepted.get(row['id'], []), today)
            items.append(view)
        return {'items': items, 'counts': tiles, 'today': today}

    def get(self, ctx, vacancy_id):
        self._require(ctx)
        today = self._now().date()
        with self._cursor() as cursor:
            vacancy = q.get_vacancy(cursor, vacancy_id)
            if not vacancy:
                raise _not_found()
            counts = q.counts(cursor, [vacancy_id]).get(int(vacancy_id))
            accepted = q.accepted(cursor, [vacancy_id]).get(int(vacancy_id), [])
            candidates = q.candidates(cursor, vacancy_id)
            events = q.events(cursor, vacancy_id=vacancy_id, limit=100)
        view = self._vacancy_view(vacancy)
        view['numbers'] = self._numbers(vacancy, counts, accepted, today)
        return {'vacancy': view, 'candidates': [self.candidate_view(row) for row in candidates], 'events': events,
                'today': today}

    def _check_refs(self, cursor, fields):
        """Люди, отдел и компания из формы — существующие; иначе вакансия ссылалась бы на пустоту."""
        for key, label in (('manager_id', 'Линейный руководитель'), ('recruiter_id', 'Ответственный'),
                           ('replaced_user_id', 'Заменяемый')):
            if fields.get(key) and not q.user_exists(cursor, fields[key]):
                raise NlError('%s: такого сотрудника нет' % label, fields={key: 'Нет такого сотрудника'})
        if fields.get('department_id') and not q.department_exists(cursor, fields['department_id']):
            raise NlError('Такого департамента нет', fields={'department_id': 'Нет такого'})
        if fields.get('company_id') and not q.company_exists(cursor, fields['company_id']):
            raise NlError('Такой компании нет', fields={'company_id': 'Нет такой'})

    @staticmethod
    def _hh_choice(payload):
        """Вакансия hh из формы: (присланы ли, номер или None). Пустое — «не закреплять»."""
        if 'hh_vacancy_id' not in (payload or {}):
            return False, None
        value = payload.get('hh_vacancy_id')
        if value in (None, '', 0, '0'):
            return True, None
        text = str(value).strip()
        if not text.isdigit() or len(text) > 18:
            raise NlError('Вакансия hh указана неверно', fields={'hh_vacancy_id': 'Неверно'})
        return True, int(text)

    def create(self, ctx, payload):
        self._require(ctx)
        fields = nl.clean_vacancy(payload)
        hh_given, hh_id = self._hh_choice(payload)
        now = self._now()
        if fields.get('kind') != nl.KIND_REPLACEMENT:
            fields = nl.replacement_fields_off(fields)
        fields.update({'status': nl.IN_WORK, 'created_by': ctx['user_id'], 'created_at': now, 'updated_at': now})
        with self._cursor() as cursor:
            self._check_refs(cursor, fields)
            row = queries.hh_lock_integration(cursor, now) if hh_given and hh_id else None
            vacancy_id = q.insert_vacancy(cursor, fields)
            self._event(cursor, ctx, vacancy_id, None, 'created', 'Вакансия заведена', now)
            if hh_id:
                self._link_hh(cursor, ctx, row, {'id': vacancy_id, 'hh_vacancy_id': None}, hh_id, now)
        return self.get(ctx, vacancy_id)

    def update(self, ctx, vacancy_id, payload):
        self._require(ctx)
        fields = nl.clean_vacancy(payload, partial=True)
        hh_given, hh_id = self._hh_choice(payload)
        now = self._now()
        with self._cursor() as cursor:
            # Связь с hh меняется под замком интеграции — тем же порядком, что доклад моста (интеграция → вакансия).
            row = queries.hh_lock_integration(cursor, now) if hh_given else None
            vacancy = q.get_vacancy(cursor, vacancy_id, lock=True)
            if not vacancy:
                raise _not_found()
            kind = fields.get('kind', vacancy.get('kind'))
            if kind != nl.KIND_REPLACEMENT:
                fields = nl.replacement_fields_off(fields)
            self._check_refs(cursor, fields)
            changed = {key: value for key, value in fields.items() if vacancy.get(key) != value}
            if changed:
                changed['updated_at'] = now
                q.update_vacancy(cursor, vacancy_id, changed)
                labels = [key for key in changed if key != 'updated_at']
                self._event(cursor, ctx, vacancy_id, None, 'edited', 'Вакансия изменена', now, {'fields': labels})
            current = vacancy.get('hh_vacancy_id')
            if hh_given and (int(current) if current else None) != hh_id:
                if current:
                    self._unlink_hh(cursor, ctx, row, vacancy, now)
                if hh_id:
                    self._link_hh(cursor, ctx, row, vacancy, hh_id, now)
        return self.get(ctx, vacancy_id)

    def set_status(self, ctx, vacancy_id, action, payload=None):
        """Отложить / возобновить / закрыть / открыть снова. Закрывает только кнопка (владелец 07.12.2026: «Только
        кнопкой «Закрыть»») — с датой закрытия (по умолчанию сегодня) и комментарием."""
        self._require(ctx)
        payload = payload or {}
        rule = nl.STATUS_ACTIONS.get(str(action or ''))
        if not rule:
            raise NlError('Неизвестное действие со статусом')
        allowed_from, target = rule
        now = self._now()
        with self._cursor() as cursor:
            vacancy = q.get_vacancy(cursor, vacancy_id, lock=True)
            if not vacancy:
                raise _not_found()
            if vacancy['status'] not in allowed_from:
                raise NlError('Вакансия уже «%s»' % nl.STATUS_LABELS[vacancy['status']], 'HIRING_NL_STATUS', 409)
            changes = {'status': target, 'updated_at': now}
            body = {'pause': 'Вакансия отложена', 'resume': 'Вакансия снова в работе',
                    'reopen': 'Вакансия открыта снова'}.get(action)
            if action == 'close':
                closed = nl.clean_date(payload.get('closed_at'), label='дата закрытия', field='closed_at') or now.date()
                if closed < vacancy['opened_at']:
                    raise NlError('Дата закрытия раньше открытия', fields={'closed_at': 'Раньше открытия'})
                if closed > now.date():
                    raise NlError('Дата закрытия ещё не наступила', fields={'closed_at': 'Ещё не наступила'})
                comment = nl.clean_text(payload.get('comment'), nl.TEXT_LIMITS['close_comment'], label='Комментарий')
                changes.update({'closed_at': closed, 'close_comment': comment})
                body = 'Вакансия закрыта %s' % closed.strftime('%d.%m.%Y') + (' — %s' % comment if comment else '')
            elif action == 'reopen':
                changes.update({'closed_at': None, 'close_comment': None})
            q.update_vacancy(cursor, vacancy_id, changes)
            self._event(cursor, ctx, vacancy_id, None, 'status', body, now, {'action': action})
        return self.get(ctx, vacancy_id)

    # ─── Связь с вакансией hh ────────────────────────────────────────────────

    def _link_hh(self, cursor, ctx, row, vacancy, hh_id, now):
        """Закрепить за вакансией hh: она отслеживается (включённая после выключения — с этой минуты), её отклики идут
        в эту вакансию, прежние — со дня открытия: мост дочитает их по просьбе портала (backfill)."""
        catalog = {str(item.get('id')): item for item in ((row.get('cursor') or {}).get('vacancies') or [])
                   if isinstance(item, dict)}
        item = catalog.get(str(hh_id))
        if item is None:
            raise NlError('Мосту hh.kz эта вакансия не видна — выберите из списка', 'HIRING_NL_HH_UNKNOWN',
                          fields={'hh_vacancy_id': 'Нет в списке моста'})
        other = q.vacancy_by_hh(cursor, hh_id, lock=True)
        if other and int(other['id']) != int(vacancy['id']):
            raise NlError('Эта вакансия hh уже закреплена за «%s»' % other['title'], 'HIRING_NL_HH_TAKEN', 409,
                          fields={'hh_vacancy_id': 'Уже закреплена'})
        rule = self._hh_rule(row, hh_id)
        if rule.get('on') is False:
            rule['since'] = now.isoformat(timespec='seconds')
        rule['on'] = True
        self._save_hh_rule(cursor, row, hh_id, rule, now)
        q.update_vacancy(cursor, vacancy['id'], {'hh_vacancy_id': hh_id, 'hh_vacancy_name': item.get('name'),
                                                 'hh_linked_at': now, 'updated_at': now})
        self._event(cursor, ctx, vacancy['id'], None, 'hh_link', 'Закреплена за вакансией hh «%s»' % (item.get('name') or hh_id),
                    now, {'hh_vacancy_id': str(hh_id)})

    def _unlink_hh(self, cursor, ctx, row, vacancy, now):
        """Снять связь: вакансия hh больше не отслеживается — иначе её отклики пошли бы в общий пул массового найма.
        Включить её для массового найма — тумблер в «Настройки → Интеграции»."""
        hh_id = int(vacancy['hh_vacancy_id'])
        rule = self._hh_rule(row, hh_id)
        rule['on'] = False
        rule.pop('since', None)
        self._save_hh_rule(cursor, row, hh_id, rule, now)
        q.update_vacancy(cursor, vacancy['id'], {'hh_vacancy_id': None, 'hh_vacancy_name': None, 'hh_linked_at': None,
                                                 'updated_at': now})
        self._event(cursor, ctx, vacancy['id'], None, 'hh_unlink',
                    'Связь с вакансией hh «%s» снята' % (vacancy.get('hh_vacancy_name') or hh_id), now,
                    {'hh_vacancy_id': str(hh_id)})

    @staticmethod
    def _hh_rule(row, hh_id):
        return dict(((row.get('settings') or {}).get('vacancies') or {}).get(str(hh_id)) or {})

    @staticmethod
    def _save_hh_rule(cursor, row, hh_id, rule, now):
        """Правило одной вакансии hh — в настройки интеграции. Снимок строки (row) обновляется тут же: снять старую связь
        и закрепить новую — две записи подряд, и вторая не должна затереть первую."""
        settings = dict(row.get('settings') or {})
        rules_by_id = dict(settings.get('vacancies') or {})
        rules_by_id[str(hh_id)] = rule
        settings['vacancies'] = rules_by_id
        row['settings'] = settings
        queries.hh_save_settings(cursor, now, rules_by_id)

    @staticmethod
    def hh_links(cursor):
        return q.hh_links(cursor)

    @staticmethod
    def backfill(links):
        """Мосту: с какого момента дочитать отклики закреплённых вакансий hh — со дня открытия вакансии (владелец
        07.12.2026: «И прежние, со дня открытия»). Мост hh/1.10.0 делает это один раз на момент."""
        out = {}
        for key, vacancy in (links or {}).items():
            floor = nl.hh_floor(vacancy)
            if floor is not None:
                out[str(key)] = floor
        return out

    def intake_hh(self, cursor, vacancy, item, now):
        """Отклик закреплённой вакансии hh → резюме в ней. Тот же телефон уже есть в вакансии — повторный отклик (резюме
        не заводится второй раз). Телефон сотрудника не помеха: на нелинейную вакансию бывает и перевод. Возвращает
        (исход темы, id резюме)."""
        key = nl.phone_key(item.get('phone'))
        existing = q.candidate_by_phone(cursor, vacancy['id'], key)
        if existing:
            q.add_event(cursor, vacancy['id'], existing['id'], 'repeat', 'Повторный отклик на hh.kz', None, 'HeadHunter',
                        now, {'topic_id': str(item['topic_id'])})
            q.update_candidate(cursor, existing['id'], {'updated_at': now})
            return 'nl_repeat', existing['id']
        candidate_id = q.insert_candidate(cursor, {
            'vacancy_id': vacancy['id'], 'full_name': (item.get('full_name') or '')[:200],
            'phone': item.get('phone'), 'phone_key': key, 'city': item.get('city'), 'source': nl.SOURCE_HH,
            'resume_url': item.get('resume_url'), 'hh_topic_id': int(item['topic_id']),
            'received_at': item.get('responded_at') or now, 'stage': nl.NEW, 'created_at': now, 'updated_at': now,
        })
        q.add_event(cursor, vacancy['id'], candidate_id, 'received', 'Отклик на hh.kz', None, 'HeadHunter', now,
                    {'topic_id': str(item['topic_id'])})
        return 'nl_created', candidate_id

    # ─── Резюме (кандидаты) ──────────────────────────────────────────────────

    def candidate_view(self, row):
        view = dict(row)
        view.pop('file_path', None)
        view.update({
            'stage_label': nl.STAGE_LABELS.get(row.get('stage')),
            'source_label': nl.source_label(row.get('source'), row.get('source_note')),
            'reject_label': nl.reject_label(row),
            'actions': nl.actions(row),
            'next_label': nl.ADVANCE_LABELS.get(row.get('stage')) if 'advance' in nl.actions(row) else None,
            'file': ({'name': row.get('file_name'), 'size': row.get('file_size'), 'type': row.get('file_type')}
                     if row.get('file_path') else None),
        })
        return view

    def _load_candidate(self, cursor, candidate_id, lock=False):
        row = q.get_candidate(cursor, candidate_id, lock=lock)
        if not row:
            raise _not_found('Резюме')
        return row

    def add_candidate(self, ctx, vacancy_id, payload, file=None):
        """Резюме вручную: источник обязателен, ссылка на резюме или файл — тоже (владелец 07.12.2026: «у каждого резюме
        должна быть ссылка»). Тот же телефон уже есть в вакансии — 409 с номером резюме, экран предложит открыть его."""
        self._require(ctx)
        fields = nl.clean_candidate(payload)
        if not fields.get('resume_url') and file is None:
            raise NlError('Добавьте ссылку на резюме или файл', 'HIRING_NL_NEED_RESUME',
                          fields={'resume_url': 'Ссылка или файл'})
        upload = self._prepare_file(file) if file is not None else None
        now = self._now()
        fields.update({'vacancy_id': int(vacancy_id), 'stage': nl.NEW, 'received_at': fields.get('received_at') or now,
                       'created_by': ctx['user_id'], 'created_at': now, 'updated_at': now, 'seen_at': now})
        with self._cursor() as cursor:
            if not q.get_vacancy(cursor, vacancy_id):
                raise _not_found()
            twin = q.candidate_by_phone(cursor, vacancy_id, fields.get('phone_key'))
        if twin:
            raise NlError('Этот кандидат уже есть в вакансии: %s' % (twin['full_name'] or 'без имени'),
                          'HIRING_NL_DUPLICATE', 409, fields={'phone': 'Уже есть в вакансии'})
        # Файл — в бакет до записи: соединение с базой не держится открытым, пока идёт загрузка. Запись не удалась —
        # файл стирается.
        stored = self._store_file(upload) if upload else {}
        try:
            with self._cursor() as cursor:
                if not q.get_vacancy(cursor, vacancy_id, lock=True):
                    raise _not_found()
                if q.candidate_by_phone(cursor, vacancy_id, fields.get('phone_key')):
                    raise NlError('Этот кандидат уже есть в вакансии', 'HIRING_NL_DUPLICATE', 409,
                                  fields={'phone': 'Уже есть в вакансии'})
                candidate_id = q.insert_candidate(cursor, dict(fields, **stored))
                self._event(cursor, ctx, vacancy_id, candidate_id, 'added',
                            'Резюме добавлено · %s' % nl.source_label(fields.get('source'), fields.get('source_note')), now)
                row = q.get_candidate(cursor, candidate_id)
        except Exception:
            self._drop_blob(stored.get('file_path'))
            raise
        return self.candidate_view(row)

    def update_candidate(self, ctx, candidate_id, payload):
        self._require(ctx)
        fields = nl.clean_candidate(payload, partial=True)
        now = self._now()
        with self._cursor() as cursor:
            row = self._load_candidate(cursor, candidate_id, lock=True)
            if row.get('hh_topic_id') and 'source' in fields and fields['source'] != nl.SOURCE_HH:
                raise NlError('Источник отклика с hh.kz не меняется', fields={'source': 'Отклик с hh'})
            if 'phone_key' in fields:
                twin = q.candidate_by_phone(cursor, row['vacancy_id'], fields['phone_key'], exclude_id=candidate_id)
                if twin:
                    raise NlError('Этот телефон уже у другого резюме вакансии: %s' % (twin['full_name'] or 'без имени'),
                                  'HIRING_NL_DUPLICATE', 409, fields={'phone': 'Уже есть в вакансии'})
            merged = dict(row, **fields)
            if not merged.get('resume_url') and not merged.get('file_path') and not merged.get('hh_topic_id'):
                raise NlError('Нужна ссылка на резюме или файл', 'HIRING_NL_NEED_RESUME',
                              fields={'resume_url': 'Ссылка или файл'})
            changed = {key: value for key, value in fields.items() if row.get(key) != value}
            if changed:
                changed['updated_at'] = now
                q.update_candidate(cursor, candidate_id, changed)
                self._event(cursor, ctx, row['vacancy_id'], candidate_id, 'edited', 'Резюме изменено', now,
                            {'fields': [key for key in changed if key not in ('updated_at', 'phone_key')]})
            row = q.get_candidate(cursor, candidate_id)
        return self.candidate_view(row)

    def candidate(self, ctx, candidate_id):
        """Резюме целиком: поля, отклики hh (письмо и резюме), история. Открыли — «новое» гаснет."""
        self._require(ctx)
        now = self._now()
        with self._cursor() as cursor:
            row = self._load_candidate(cursor, candidate_id)
            if row.get('seen_at') is None:
                q.mark_seen(cursor, candidate_id, now)
                row['seen_at'] = now
            vacancy = q.get_vacancy(cursor, row['vacancy_id'])
            topics = q.hh_topics(cursor, candidate_id)
            history = q.events(cursor, candidate_id=candidate_id, limit=100)
        view = self.candidate_view(row)
        view['hh'] = topics
        view['history'] = history
        view['vacancy'] = {'id': vacancy['id'], 'title': vacancy['title'], 'status': vacancy['status'],
                           'probation_months': vacancy.get('probation_months')} if vacancy else None
        return view

    def step(self, ctx, candidate_id, action, payload=None):
        """Кнопка пути кандидата: следующий шаг, шаг назад, ответ на предложение, отказ и возврат, итог ИС."""
        self._require(ctx)
        payload = payload or {}
        action = str(action or '')
        now = self._now()
        with self._cursor() as cursor:
            row = self._load_candidate(cursor, candidate_id, lock=True)
            allowed = nl.actions(row)
            probation_actions = {'probation_passed': nl.PROBATION_PASSED, 'probation_failed': nl.PROBATION_FAILED,
                                 'probation_reset': None}
            if action not in allowed:
                raise NlError('Сейчас это действие недоступно — обновите страницу', 'HIRING_NL_STALE', 409)
            if action == 'advance':
                vacancy = q.get_vacancy(cursor, row['vacancy_id'])
                start = None
                if row.get('stage') == nl.OFFER:
                    start = nl.clean_date(payload.get('start_date'), label='дата выхода', required=True, field='start_date')
                    if start > now.date() + timedelta(days=1):
                        raise NlError('Выход на работу ещё не наступил — отметьте в день выхода',
                                      fields={'start_date': 'Ещё не наступил'})
                changes, kind, body = nl.advance_changes(row, now, start_date=start,
                                                         probation_months=(vacancy or {}).get('probation_months'))
            elif action == 'back':
                changes, kind, body = nl.back_changes(row, now)
            elif action in ('offer_accepted', 'offer_declined'):
                answer = nl.OFFER_ACCEPTED if action == 'offer_accepted' else nl.OFFER_DECLINED
                changes, kind, body = nl.offer_answer_changes(row, answer, now)
            elif action == 'reject':
                changes, kind, body = nl.reject_changes(row, payload.get('side'), payload.get('reason'),
                                                        payload.get('note'), now)
            elif action == 'restore':
                changes, kind, body = nl.restore_changes(row, now)
            elif action in probation_actions:
                changes, kind, body = nl.probation_changes(row, probation_actions[action], now)
            else:
                raise NlError('Неизвестное действие')
            if action == 'advance' and row.get('stage') == nl.OFFER and payload.get('probation_end'):
                end = nl.clean_date(payload.get('probation_end'), label='конец испытательного срока', field='probation_end')
                if end and end < changes['start_date']:
                    raise NlError('Конец испытательного срока раньше выхода', fields={'probation_end': 'Раньше выхода'})
                changes['probation_end'] = end
            changes['seen_at'] = row.get('seen_at') or now
            q.update_candidate(cursor, candidate_id, changes)
            self._event(cursor, ctx, row['vacancy_id'], candidate_id, kind, body, now, {'action': action})
            row = q.get_candidate(cursor, candidate_id)
        return self.candidate_view(row)

    def set_probation_end(self, ctx, candidate_id, value):
        self._require(ctx)
        now = self._now()
        with self._cursor() as cursor:
            row = self._load_candidate(cursor, candidate_id, lock=True)
            if row.get('stage') != nl.HIRED:
                raise NlError('Испытательный срок — у вышедших на работу', 'HIRING_NL_NOT_HIRED', 409)
            end = nl.clean_date(value, label='конец испытательного срока', field='probation_end')
            if end and row.get('start_date') and end < row['start_date']:
                raise NlError('Конец испытательного срока раньше выхода', fields={'probation_end': 'Раньше выхода'})
            q.update_candidate(cursor, candidate_id, {'probation_end': end, 'updated_at': now})
            self._event(cursor, ctx, row['vacancy_id'], candidate_id, 'probation',
                        'Испытательный срок до %s' % end.strftime('%d.%m.%Y') if end else 'Срок ИС снят', now)
            row = q.get_candidate(cursor, candidate_id)
        return self.candidate_view(row)

    # ─── Файл резюме ─────────────────────────────────────────────────────────

    def _storage(self):
        storage = getattr(self._owner, '_storage', None)
        if storage is None or not storage.available():
            raise NlError('Хранилище файлов не настроено — добавьте ссылку на резюме', 'HIRING_NL_NO_STORAGE', 503)
        return storage

    def _prepare_file(self, file):
        raw, name = file
        ctype = nl.file_kind(name)
        if not ctype:
            raise NlError('Такой файл не подойдёт: нужен PDF, Word, RTF, ODT, TXT или фото', 'HIRING_NL_FILE_TYPE',
                          fields={'file': 'PDF, Word или фото'})
        if not raw:
            raise NlError('Файл пустой', 'HIRING_NL_FILE_EMPTY', fields={'file': 'Пустой файл'})
        if len(raw) > nl.FILE_MAX_BYTES:
            raise NlError('Файл больше %d МБ' % (nl.FILE_MAX_BYTES // (1024 * 1024)), 'HIRING_NL_FILE_BIG',
                          fields={'file': 'Слишком большой'})
        self._storage()
        return {'raw': raw, 'name': nl.safe_file_name(name), 'type': ctype}

    def _store_file(self, upload):
        """Файл — в бакет найма под случайным именем (имя файла человека — только в конце пути)."""
        path = 'hiring/nonlinear/%s-%s' % (uuid.uuid4().hex, upload['name'])
        self._storage().upload(path, upload['raw'], upload['type'])
        return {'file_path': path, 'file_name': upload['name'], 'file_type': upload['type'], 'file_size': len(upload['raw'])}

    def attach_file(self, ctx, candidate_id, file):
        self._require(ctx)
        upload = self._prepare_file(file)
        now = self._now()
        with self._cursor() as cursor:
            self._load_candidate(cursor, candidate_id)
        stored = self._store_file(upload)
        try:
            with self._cursor() as cursor:
                row = self._load_candidate(cursor, candidate_id, lock=True)
                q.update_candidate(cursor, candidate_id, dict(stored, updated_at=now))
                self._event(cursor, ctx, row['vacancy_id'], candidate_id, 'file', 'Файл резюме: %s' % upload['name'], now)
                old = row.get('file_path')
                row = q.get_candidate(cursor, candidate_id)
        except Exception:
            self._drop_blob(stored['file_path'])
            raise
        self._drop_blob(old)
        return self.candidate_view(row)

    def remove_file(self, ctx, candidate_id):
        self._require(ctx)
        now = self._now()
        with self._cursor() as cursor:
            row = self._load_candidate(cursor, candidate_id, lock=True)
            if not row.get('file_path'):
                return self.candidate_view(row)
            if not row.get('resume_url') and not row.get('hh_topic_id'):
                raise NlError('Без файла у резюме не останется ссылки — сначала добавьте ссылку', 'HIRING_NL_NEED_RESUME', 409)
            q.update_candidate(cursor, candidate_id, {'file_path': None, 'file_name': None, 'file_type': None,
                                                      'file_size': None, 'updated_at': now})
            self._event(cursor, ctx, row['vacancy_id'], candidate_id, 'file', 'Файл резюме убран', now)
            old = row.get('file_path')
            row = q.get_candidate(cursor, candidate_id)
        self._drop_blob(old)
        return self.candidate_view(row)

    def _drop_blob(self, path):
        if not path:
            return
        try:
            self._storage().delete(path)
        except Exception:  # noqa: BLE001 — запись уже без файла; осиротевший файл в бакете не мешает работе
            log.warning('нелинейные вакансии: не удалился файл %s', path)

    def file(self, ctx, candidate_id):
        self._require(ctx)
        with self._cursor() as cursor:
            row = self._load_candidate(cursor, candidate_id)
        if not row.get('file_path'):
            raise _not_found('Файл')
        return self._storage().download(row['file_path']), row.get('file_name') or 'resume', row.get('file_type')

    # ─── Доступ ──────────────────────────────────────────────────────────────

    def access_list(self, ctx):
        self._require_grant(ctx)
        with self._cursor() as cursor:
            return {'items': q.access_people(cursor), 'hrd': q.access_candidates(cursor, q.hrd_user_ids(cursor))}

    def grant(self, ctx, user_id):
        self._require_grant(ctx)
        now = self._now()
        with self._cursor() as cursor:
            if not q.working_user(cursor, user_id):
                raise NlError('Такого работающего сотрудника нет', 'HIRING_NL_NO_USER', 404)
            q.grant(cursor, user_id, ctx['user_id'], now)
            items = q.access_people(cursor)
        log.info('нелинейные вакансии: %s открыл вкладку сотруднику %s', ctx.get('user_id'), user_id)
        return {'items': items}

    def revoke(self, ctx, user_id):
        self._require_grant(ctx)
        with self._cursor() as cursor:
            q.revoke(cursor, user_id)
            items = q.access_people(cursor)
        log.info('нелинейные вакансии: %s закрыл вкладку сотруднику %s', ctx.get('user_id'), user_id)
        return {'items': items}

    # ─── Выгрузки ────────────────────────────────────────────────────────────

    def export_all(self, ctx, filters):
        """Все вакансии по отбору — строкой каждая, в колонках файла владельца."""
        self._require(ctx)
        from . import nl_export
        today = self._now().date()
        with self._cursor() as cursor:
            rows, _tiles = q.list_vacancies(cursor, filters, today)
            ids = [row['id'] for row in rows]
            counts = q.counts(cursor, ids)
            accepted = q.accepted(cursor, ids)
        lines = [nl.export_row(row, counts.get(row['id']), accepted.get(row['id'], []), today) for row in rows]
        return nl_export.vacancies_book(lines, generated_by=ctx.get('name'), now=self._now())

    def export_one(self, ctx, vacancy_id):
        """Одна вакансия: её строка в колонках файла, резюме кандидатов и описание."""
        self._require(ctx)
        from . import nl_export
        today = self._now().date()
        with self._cursor() as cursor:
            vacancy = q.get_vacancy(cursor, vacancy_id)
            if not vacancy:
                raise _not_found()
            counts = q.counts(cursor, [vacancy_id]).get(int(vacancy_id))
            accepted = q.accepted(cursor, [vacancy_id]).get(int(vacancy_id), [])
            # В таблице — по дате отклика, как приходили (на экране — по шагу пути).
            candidates = q.all_candidates(cursor, [vacancy_id])
        line = nl.export_row(vacancy, counts, accepted, today)
        rows = [nl.candidate_export_row(row, self.base_url) for row in candidates]
        return nl_export.vacancy_book(vacancy, line, rows, generated_by=ctx.get('name'), now=self._now()), vacancy['title']
