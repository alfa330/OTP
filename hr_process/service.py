"""Операции HR-процесса (очередь 1): одна операция — одна транзакция.

Сюда приходит контекст человека («Воронка найма»: hiring/queries.load_access_context) и просьба; здесь
решается, можно ли (access + rules), и делается всё разом: заявка, журнал, штатные единицы, план найма,
колокол. Ручки (routes.py) только разбирают запрос и отдают ответ.

Файл мониторинга уходит в бакет ДО транзакции записи (сеть не держит соединение с базой); запись не
удалась — загруженное стирается.
"""

import logging
import mimetypes
import uuid
from datetime import date, datetime, timedelta

from . import access, queries, rules
from .rules import HrpError

log = logging.getLogger(__name__)

MAX_FILE_BYTES = 20 * 1024 * 1024
FILE_KIND_MONITORING = 'monitoring'
# Сколько раз за прогон перенос догоняет пропущенные месяцы (сервер стоял — задача не шла).
CARRY_MAX_ROUNDS = 24


def _now_almaty():
    from hiring import rules as hiring_rules
    return hiring_rules.now_almaty()


def _forbidden(message='Это действие вам не доступно'):
    return HrpError(message, code='HRP_FORBIDDEN', status=403)


def _not_found():
    return HrpError('Заявка не найдена', code='HRP_NOT_FOUND', status=404)


def _short(text, limit=60):
    text = str(text or '').strip()
    return text if len(text) <= limit else text[:limit - 1] + '…'


def request_title(request):
    """«Оператор тех. поддержки · СЗоВ» — как заявку называют в колоколе и журнале."""
    parts = [request.get('vacancy_name') or 'Заявка на найм', request.get('department_name')]
    return ' · '.join(_short(part, 48) for part in parts if part)


class HrProcessService:
    def __init__(self, cursor_factory, *, storage=None, send_telegram=None, web_app_base_url=None, now=None):
        self._cursor = cursor_factory
        self._storage = storage
        self._send_telegram = send_telegram
        self._base_url = str(web_app_base_url or '').strip().rstrip('/')
        self._now = now or _now_almaty

    # ─── Общее ───────────────────────────────────────────────────────────────

    def _link(self, request_id):
        return '%s/?view=hiring&request=%s' % (self._base_url, int(request_id)) if self._base_url else None

    def _telegram(self, cursor, user_ids, html_text, link=None):
        """Telegram — только нарушения сроков (ТЗ 6): просрочка SLA. Ошибка отправки процесс не роняет."""
        if not self._send_telegram:
            return 0
        sent = 0
        markup = {'inline_keyboard': [[{'text': 'Открыть в iCore', 'url': link}]]} if link else None
        for user_id, chat_id in queries.telegram_chats(cursor, user_ids).items():
            try:
                response = self._send_telegram(chat_id, html_text, markup)
                if getattr(response, 'status_code', 200) == 200:
                    sent += 1
            except Exception:  # noqa: BLE001
                log.exception('HR-процесс: Telegram не отправлен (%s)', user_id)
        return sent

    @staticmethod
    def _actor(ctx):
        return ctx['user_id'], ctx.get('name') or ''

    def _approver_map(self, cursor, request, settings=None, route_map=None):
        settings = settings or queries.load_settings(cursor)
        route_map = route_map if route_map is not None else queries.routes(cursor)
        return {step: queries.approver_for(settings, route_map, request, step)
                for step in (rules.STEP_DEPARTMENT, rules.STEP_INDIVIDUAL)}

    def _current_approver(self, cursor, request, settings=None, route_map=None):
        step = request.get('approval_step')
        if request.get('status') != rules.R_APPROVAL or step not in (rules.STEP_DEPARTMENT, rules.STEP_INDIVIDUAL):
            return None
        return self._approver_map(cursor, request, settings, route_map).get(step)

    def _load(self, cursor, ctx, request_id, *, for_update=False):
        request = queries.get_request(cursor, request_id, for_update=for_update)
        if not request:
            raise _not_found()
        approver_ids = [value for value in (request.get('step_approvers') or {}).values() if value]
        current = self._current_approver(cursor, request)
        if current:
            approver_ids.append(current)
        if not access.can_view(ctx, request, approver_ids=approver_ids):
            raise _not_found()
        return request, current

    # ─── Экран вкладки ───────────────────────────────────────────────────────

    def is_approver(self, user_id):
        with self._cursor() as cursor:
            return queries.is_any_approver(cursor, user_id)

    def capabilities(self, ctx, cursor=None):
        if cursor is None:
            with self._cursor() as own:
                return self.capabilities(ctx, own)
        approver = queries.is_any_approver(cursor, ctx['user_id']) if ctx else False
        return access.capabilities(ctx, approver=approver)

    def meta(self, ctx):
        """Справочники вкладки «Заявки»: отделы, должности, компании, типы договоров, SLA."""
        with self._cursor() as cursor:
            caps = self.capabilities(ctx, cursor)
            if not caps['requests']:
                raise _forbidden('Заявки на найм вам не открыты')
            departments = queries.departments(cursor)
            creatable = set(access.creatable_department_ids(ctx, [d['id'] for d in departments]))
            settings = queries.load_settings(cursor)
            positions = queries.positions(cursor, active_only=True)
            return {
                'capabilities': caps,
                'departments': [dict(d, can_create=d['id'] in creatable) for d in departments],
                'positions': positions,
                'companies': queries.companies(cursor),
                'contract_types': [{'code': code, 'short': short, 'name': name}
                                   for code, short, name in rules.DEFAULT_CONTRACT_TYPES],
                'sla_days': settings['sla_days'],
                'hrd_id': queries.hrd_user_id(cursor),
                'me': {'id': ctx['user_id'], 'name': ctx.get('name') or ''},
            }

    def people(self, ctx):
        with self._cursor() as cursor:
            if not self.capabilities(ctx, cursor)['requests']:
                raise _forbidden()
            return queries.people(cursor)

    # ─── Список ──────────────────────────────────────────────────────────────

    STATUS_GROUPS = {
        'draft': (rules.R_DRAFT,),
        'approval': (rules.R_APPROVAL,),
        'work': (rules.R_APPROVED, rules.R_IN_WORK),
        'done': (rules.R_CLOSED, rules.R_CANCELLED),
    }

    def list(self, ctx, *, group=None, department_id=None, search=None):
        """Заявки для вкладки и счётчики плиток. group: waiting / draft / approval / work / done."""
        with self._cursor() as cursor:
            caps = self.capabilities(ctx, cursor)
            if not caps['requests']:
                raise _forbidden('Заявки на найм вам не открыты')
            settings = queries.load_settings(cursor)
            scope = {
                'all': access.sees_all(ctx), 'user_id': ctx['user_id'],
                'headed_ids': sorted(access.headed_ids(ctx)), 'recruiter': access.is_recruiter(ctx),
            }
            rows = queries.list_requests(cursor, settings, scope, department_id=department_id, search=search, limit=500)
        counts = {key: 0 for key in ('waiting', 'draft', 'approval', 'work', 'done')}
        items = []
        for row in rows:
            row['waiting'] = access.waits_for(ctx, row, row.get('current_approver_id'))
            for key, statuses in self.STATUS_GROUPS.items():
                if row['status'] in statuses:
                    counts[key] += 1
            if row['waiting']:
                counts['waiting'] += 1
            if group == 'waiting':
                keep = row['waiting']
            elif group in self.STATUS_GROUPS:
                keep = row['status'] in self.STATUS_GROUPS[group]
            else:
                keep = True
            if keep:
                items.append(self._list_item(row))
        return {'items': items, 'counts': counts}

    @staticmethod
    def _list_item(row):
        return {
            'id': row['id'], 'reason': row['reason'], 'status': row['status'], 'approval_step': row['approval_step'],
            'staff_type': row['staff_type'], 'department_id': row['department_id'],
            'department_name': row['department_name'], 'vacancy_id': row['vacancy_id'],
            'vacancy_name': row['vacancy_name'], 'city': row['city'], 'fte_count': row['fte_count'],
            'manager_id': row['manager_id'], 'manager_name': row['manager_name'], 'created_at': row['created_at'],
            'submitted_at': row['submitted_at'], 'approved_at': row['approved_at'], 'plan_date': row['plan_date'],
            'desired_start': row['desired_start'], 'individual_conditions': row['individual_conditions'],
            'plan_recruiter_name': row['plan_recruiter_name'], 'company_name': row['company_name'],
            'updated_at': row['updated_at'], 'waiting': row['waiting'],
        }

    def waiting_count(self, ctx):
        """Сколько заявок ждут человека — счётчик на вкладке «Заявки»."""
        try:
            return self.list(ctx, group='waiting')['counts']['waiting']
        except HrpError:
            return 0

    # ─── Карточка ────────────────────────────────────────────────────────────

    def card(self, ctx, request_id, *, mark_seen=True):
        with self._cursor() as cursor:
            request, current = self._load(cursor, ctx, request_id)
            if mark_seen:
                queries.mark_request_seen(cursor, ctx['user_id'], request_id, self._now())
            return self._card(cursor, ctx, request, current)

    def _card(self, cursor, ctx, request, current):
        settings = queries.load_settings(cursor)
        approvers = self._approver_map(cursor, request, settings)
        names = queries.user_names(cursor, list(approvers.values()) + list((request.get('step_approvers') or {}).values())
                                   + list(request.get('observer_ids') or []) + [request.get('monitoring_hr_id'),
                                                                               request.get('replaced_user_id')])
        steps = []
        for step in rules.approval_steps(request):
            decided = (request.get('step_approvers') or {}).get(step)
            approver_id = decided or approvers.get(step)
            if step == rules.STEP_MONITORING:
                approver_id = request.get('monitoring_hr_id')
            steps.append({'code': step, 'label': rules.STEP_LABELS[step], 'user_id': approver_id,
                          'user_name': names.get(int(approver_id)) if approver_id else None,
                          'done': bool(decided) or (step == rules.STEP_MONITORING and bool(request.get('monitoring_done_at')))})
        monitoring_file = None
        if request.get('monitoring_file_id'):
            monitoring_file = queries.get_file(cursor, request['monitoring_file_id'])
        plan = None
        if request.get('plan_id'):
            plan_row = queries.plan(cursor, request['plan_id'])
            if plan_row:
                numbers = rules.monthly_numbers(queries.plan_items(cursor, [plan_row['id']]).get(plan_row['id'], []),
                                                queries.plan_fact(cursor, plan_row))
                plan = {
                    'id': plan_row['id'], 'month': plan_row['month'], 'recruiter_id': plan_row['recruiter_id'],
                    'recruiter_name': plan_row['recruiter_name'], 'status': plan_row['status'] or rules.M_OPEN,
                    'planned_date': plan_row['planned_date'], 'plan_fte': plan_row['plan_fte'],
                    'fact': numbers['fact'], 'structure': numbers['structure'],
                    'remainder': max(float(plan_row['plan_fte'] or 0) - numbers['fact'], 0),
                }
        events = queries.events(cursor, request['id'])
        for event in events:
            event['label'] = rules.event_label(event['kind'])
        actions = access.allowed_actions(ctx, request, current)
        view = dict(request)
        view.update({
            'actions': actions,
            'waiting': access.waits_for(ctx, request, current),
            'current_approver_id': current,
            'current_approver_name': names.get(int(current)) if current else None,
            'steps': steps,
            'track': rules.track(request),
            'events': events,
            'fte': queries.fte_of_request(cursor, request['id']),
            'plan': plan,
            'monitoring_file': monitoring_file and {
                'id': monitoring_file['id'], 'file_name': monitoring_file['file_name'],
                'size_bytes': monitoring_file['size_bytes'], 'uploaded_at': monitoring_file['uploaded_at'],
            },
            'monitoring_hr_name': names.get(int(request['monitoring_hr_id'])) if request.get('monitoring_hr_id') else None,
            'salary_check': rules.salary_vs_range(request),
            'observers': [{'id': user_id, 'name': names.get(int(user_id), '')} for user_id in request.get('observer_ids') or []],
            'problems': rules.submit_problems(request) if request['status'] == rules.R_DRAFT else {},
        })
        return view

    # ─── Создание и правка ───────────────────────────────────────────────────

    def _apply_form(self, cursor, ctx, form, *, department_id, current=None):
        """Поля формы → поля заявки: проверка отдела и должности, умолчания должности (ФТ-2),
        руководитель из оргструктуры, HRD в наблюдателях."""
        fields = dict(form)
        vacancy = queries.position(cursor, fields.get('vacancy_id')) if fields.get('vacancy_id') else None
        if fields.get('vacancy_id') and not vacancy:
            raise HrpError('Должность не найдена', code='HRP_BAD_POSITION', fields={'vacancy_id': 'Выберите должность'})
        if vacancy and vacancy.get('department_id') and department_id and int(vacancy['department_id']) != int(department_id):
            raise HrpError('Должность из другого отдела', code='HRP_BAD_POSITION',
                           fields={'vacancy_id': 'Должность другого отдела'})
        changed_position = vacancy and (current is None or current.get('vacancy_id') != vacancy['id'])
        if changed_position:
            for key, value in rules.position_defaults(vacancy).items():
                if fields.get(key) is None or fields.get(key) == '' or fields.get(key) == {}:
                    fields[key] = value
        if not fields.get('staff_type') and vacancy and vacancy.get('staff_type'):
            fields['staff_type'] = vacancy['staff_type']
        head = queries.department_head(cursor, department_id)
        manager_id = fields.get('manager_id')
        if not access.can_change_manager(ctx) or not manager_id:
            manager_id = (current or {}).get('manager_id') if current and current.get('department_id') == department_id else None
            manager_id = manager_id or head or ctx['user_id']
        fields['manager_id'] = manager_id
        hrd = queries.hrd_user_id(cursor)
        observers = list(fields.get('observer_ids') or [])
        if hrd and hrd not in observers:
            observers.insert(0, hrd)
        fields['observer_ids'] = observers[:rules.MAX_OBSERVERS]
        fields['department_id'] = department_id
        return fields

    def create(self, ctx, data, *, submit=False):
        if not access.can_create(ctx):
            raise _forbidden('Заявку на найм заводит руководитель отдела')
        form = rules.clean_request_form(data)
        department_id = form.get('department_id')
        if not department_id:
            raise HrpError('Выберите отдел', code='HRP_FIELD_REQUIRED', fields={'department_id': 'Выберите отдел'})
        if not access.can_create_for(ctx, department_id):
            raise _forbidden('Заявку заводит руководитель этого отдела')
        now = self._now()
        actor_id, actor_name = self._actor(ctx)
        with self._cursor() as cursor:
            fields = self._apply_form(cursor, ctx, form, department_id=department_id)
            fields.update({'reason': rules.REASON_GROWTH, 'status': rules.R_DRAFT})
            request_id = queries.insert_request(cursor, fields, actor_id, now)
            queries.add_event(cursor, request_id, 'request_created', actor_id, actor_name, now)
            request = queries.get_request(cursor, request_id, for_update=True)
            if submit:
                self._submit(cursor, ctx, request, now)
                request = queries.get_request(cursor, request_id)
            current = self._current_approver(cursor, request)
            return self._card(cursor, ctx, request, current)

    def save(self, ctx, request_id, data, *, submit=False):
        form = rules.clean_request_form(data)
        now = self._now()
        actor_id, actor_name = self._actor(ctx)
        with self._cursor() as cursor:
            request, _current = self._load(cursor, ctx, request_id, for_update=True)
            if not access.can_edit(ctx, request):
                raise HrpError('Заявку уже отправили — правится только черновик', code='HRP_NOT_DRAFT', status=409)
            department_id = form.get('department_id') or request.get('department_id')
            if department_id != request.get('department_id') and not access.can_create_for(ctx, department_id) \
                    and not access.sees_all(ctx):
                raise _forbidden('Перенести заявку можно только в свой отдел')
            fields = self._apply_form(cursor, ctx, form, department_id=department_id, current=request)
            changes = _diff(request, fields)
            fields['updated_at'] = now
            queries.update_request(cursor, request_id, fields)
            if changes:
                queries.add_event(cursor, request_id, 'request_saved', actor_id, actor_name, now,
                                  payload={'changes': changes})
            request = queries.get_request(cursor, request_id, for_update=True)
            if submit:
                self._submit(cursor, ctx, request, now)
                request = queries.get_request(cursor, request_id)
            current = self._current_approver(cursor, request)
            return self._card(cursor, ctx, request, current)

    def submit(self, ctx, request_id):
        now = self._now()
        with self._cursor() as cursor:
            request, _current = self._load(cursor, ctx, request_id, for_update=True)
            self._submit(cursor, ctx, request, now)
            request = queries.get_request(cursor, request_id)
            return self._card(cursor, ctx, request, self._current_approver(cursor, request))

    def _submit(self, cursor, ctx, request, now):
        """Черновик → «На согласовании» (ФТ-3), для нелинейного — сначала «Мониторинг ЗП» (ФТ-41)."""
        if not access.can_submit(ctx, request):
            raise HrpError('Отправить можно только черновик заявки на рост', code='HRP_NOT_DRAFT', status=409)
        problems = rules.submit_problems(request)
        if problems:
            raise HrpError('Заполните отмеченные поля', code='HRP_INCOMPLETE', fields=problems)
        vacancy = queries.position(cursor, request['vacancy_id'])
        if not vacancy or not vacancy.get('is_active'):
            raise HrpError('Должность больше не действует — выберите другую', code='HRP_BAD_POSITION',
                           fields={'vacancy_id': 'Должность снята'})
        settings = queries.load_settings(cursor)
        route_map = queries.routes(cursor)
        approvers = {step: queries.approver_for(settings, route_map, request, step)
                     for step in (rules.STEP_DEPARTMENT, rules.STEP_INDIVIDUAL)}
        needed = [approvers[step] for step in rules.approval_steps(request) if step in approvers]
        working = queries.working_user_ids(cursor, needed)
        if any(not approver or int(approver) not in working for approver in needed):
            raise HrpError('Для отдела не назначен согласующий — HR задаёт его в «Настройки → Согласование»',
                           code='HRP_NO_APPROVER', status=409)
        first = rules.next_step(request, None, approvers=approvers)
        actor_id, actor_name = self._actor(ctx)
        fields = {'status': rules.R_APPROVAL, 'approval_step': first, 'submitted_at': now, 'updated_at': now,
                  'step_approvers': {}}
        if first == rules.STEP_MONITORING:
            hrd = queries.hrd_user_id(cursor)
            fields.update({
                'monitoring_hr_id': request.get('monitoring_hr_id') or hrd,
                'monitoring_due': now.date() + timedelta(days=int(settings['monitoring_days'])),
            })
        queries.update_request(cursor, request['id'], fields)
        queries.add_event(cursor, request['id'], 'request_submitted', actor_id, actor_name, now,
                          payload={'step': first})
        merged = dict(request, **fields)
        self._notify_step(cursor, merged, approvers, now)

    def _notify_step(self, cursor, request, approvers, now):
        """Колокол тому, кого заявка ждёт: согласующему (А-1) или ответственному HR за мониторинг (ФТ-41)."""
        step = request.get('approval_step')
        title = request_title(request) if request.get('vacancy_name') else None
        if not title:
            full = queries.get_request(cursor, request['id'])
            title = request_title(full or request)
        if step == rules.STEP_MONITORING:
            target = request.get('monitoring_hr_id')
            recipients = [target] if target else queries.hr_user_ids(cursor)
            queries.push(cursor, recipients, 'hrp_monitoring', 'Мониторинг ЗП: %s' % title,
                         'Приложите итоговый файл и рекомендованный диапазон', request['id'], now,
                         dedupe_key='hrp:%s:monitoring:%s' % (request['id'], (request.get('submitted_at') or now).isoformat()))
        elif step in (rules.STEP_DEPARTMENT, rules.STEP_INDIVIDUAL):
            approver = approvers.get(step)
            if approver:
                label = 'Согласование: %s' if step == rules.STEP_DEPARTMENT else 'Индивидуальные условия: %s'
                queries.push(cursor, [approver], 'hrp_approval', label % title,
                             'Заявка на найм ждёт вашего решения', request['id'], now,
                             dedupe_key='hrp:%s:%s:%s' % (request['id'], step, now.isoformat()))

    # ─── Мониторинг ЗП (ФТ-41) ───────────────────────────────────────────────

    def attach_monitoring(self, ctx, request_id, data, upload):
        """HR прикладывает итоговый файл и рекомендованный диапазон; заявка идёт к согласующему."""
        monitoring = rules.clean_monitoring(data)
        if upload is None:
            raise HrpError('Приложите итоговый файл мониторинга', code='HRP_MONITORING_FILE',
                           fields={'monitoring_file': 'Без файла мониторинг не закрывается'})
        name, content, ctype = upload
        if not content:
            raise HrpError('Файл пустой', code='HRP_MONITORING_FILE', fields={'monitoring_file': 'Файл пустой'})
        if len(content) > MAX_FILE_BYTES:
            raise HrpError('Файл больше 20 МБ', code='HRP_FILE_TOO_BIG', fields={'monitoring_file': 'Больше 20 МБ'})
        # Проверка прав до загрузки: чужой не положит файл в бакет даже на секунду.
        with self._cursor() as cursor:
            request, _current = self._load(cursor, ctx, request_id)
            if not access.can_attach_monitoring(ctx, request):
                raise HrpError('Мониторинг ЗП прикладывает HR, пока заявка на этом шаге', code='HRP_NOT_MONITORING',
                               status=409)
        if self._storage is None or not self._storage.available():
            raise HrpError('Хранилище файлов не настроено', code='HRP_STORAGE', status=503)
        safe_name = _safe_file_name(name)
        blob_path = 'hr_process/requests/%s/%s-%s' % (int(request_id), uuid.uuid4().hex[:12], safe_name)
        ctype = ctype or mimetypes.guess_type(safe_name)[0] or 'application/octet-stream'
        self._storage.upload(blob_path, content, ctype)
        try:
            now = self._now()
            actor_id, actor_name = self._actor(ctx)
            with self._cursor() as cursor:
                request, _current = self._load(cursor, ctx, request_id, for_update=True)
                if not access.can_attach_monitoring(ctx, request):
                    raise HrpError('Заявка уже ушла с шага мониторинга', code='HRP_NOT_MONITORING', status=409)
                file_id = queries.add_file(cursor, request_id, FILE_KIND_MONITORING, blob_path, safe_name, ctype,
                                           len(content), actor_id, now)
                settings = queries.load_settings(cursor)
                route_map = queries.routes(cursor)
                approvers = {step: queries.approver_for(settings, route_map, request, step)
                             for step in (rules.STEP_DEPARTMENT, rules.STEP_INDIVIDUAL)}
                nxt = rules.next_step(request, rules.STEP_MONITORING, approvers=approvers)
                fields = dict(monitoring)
                fields.update({'monitoring_file_id': file_id, 'monitoring_done_at': now, 'approval_step': nxt,
                               'monitoring_hr_id': request.get('monitoring_hr_id') or actor_id, 'updated_at': now})
                if nxt is None:
                    fields['approval_step'] = None
                queries.update_request(cursor, request_id, fields)
                merged = dict(request, **fields)
                queries.add_event(cursor, request_id, 'monitoring_attached', actor_id, actor_name, now,
                                  comment=monitoring.get('monitoring_comment'),
                                  payload={'min': monitoring['monitoring_min'], 'max': monitoring['monitoring_max'],
                                           'file': safe_name, 'salary_check': rules.salary_vs_range(merged)})
                # «Руководитель и наблюдатели получают уведомление» (ФТ-41).
                watchers = [merged.get('manager_id'), merged.get('created_by')] + list(merged.get('observer_ids') or [])
                watchers = [user_id for user_id in watchers if user_id and int(user_id) != int(actor_id)]
                queries.push(cursor, watchers, 'hrp_monitoring_done', 'Мониторинг ЗП готов: %s' % request_title(request),
                             _range_text(monitoring['monitoring_min'], monitoring['monitoring_max']), request_id, now,
                             dedupe_key='hrp:%s:monitoring_done:%s' % (request_id, file_id))
                if nxt is None:
                    self._finish_approval(cursor, ctx, merged, now)
                else:
                    self._notify_step(cursor, merged, approvers, now)
                request = queries.get_request(cursor, request_id)
                return self._card(cursor, ctx, request, self._current_approver(cursor, request))
        except Exception:
            try:
                self._storage.delete(blob_path)
            except Exception:  # noqa: BLE001
                log.warning('HR-процесс: не стёрт файл несостоявшейся записи %s', blob_path)
            raise

    def file(self, ctx, request_id, file_id):
        with self._cursor() as cursor:
            self._load(cursor, ctx, request_id)
            row = queries.get_file(cursor, file_id)
        if not row or int(row['request_id']) != int(request_id):
            raise HrpError('Файл не найден', code='HRP_NOT_FOUND', status=404)
        if self._storage is None:
            raise HrpError('Хранилище файлов не настроено', code='HRP_STORAGE', status=503)
        return self._storage.download(row['blob_path']), row['file_name'], row['content_type']

    # ─── Решение согласующего (ФТ-3) ─────────────────────────────────────────

    def decide(self, ctx, request_id, decision, comment=None):
        if decision not in rules.DECISIONS:
            raise HrpError('Неизвестное решение', code='HRP_BAD_DECISION')
        comment = rules.clean_text(comment, 2000, label='Комментарий')
        if decision in (rules.DECISION_RETURN, rules.DECISION_REJECT) and not comment:
            raise HrpError('Напишите комментарий — без него вернуть или отклонить нельзя', code='HRP_COMMENT_REQUIRED',
                           fields={'comment': 'Комментарий обязателен'})
        now = self._now()
        actor_id, actor_name = self._actor(ctx)
        with self._cursor() as cursor:
            request, current = self._load(cursor, ctx, request_id, for_update=True)
            if not access.can_decide(ctx, request, current):
                raise HrpError('Решение по этой заявке сейчас не за вами', code='HRP_NOT_YOUR_STEP', status=409)
            step = request['approval_step']
            author_side = [request.get('created_by'), request.get('manager_id')]
            title = request_title(request)
            if decision == rules.DECISION_APPROVE:
                step_approvers = dict(request.get('step_approvers') or {})
                step_approvers[step] = actor_id
                approvers = self._approver_map(cursor, request)
                approvers[step] = actor_id
                nxt = rules.next_step(request, step, approvers=approvers)
                queries.add_event(cursor, request_id, 'step_approved', actor_id, actor_name, now, comment=comment,
                                  payload={'step': step})
                fields = {'step_approvers': step_approvers, 'approval_step': nxt, 'updated_at': now}
                queries.update_request(cursor, request_id, fields)
                merged = dict(request, **fields)
                if nxt:
                    self._notify_step(cursor, merged, approvers, now)
                else:
                    self._finish_approval(cursor, ctx, merged, now)
            elif decision == rules.DECISION_RETURN:
                # Возврат на доработку: новый круг — все шаги заново (ТЗ раздел 4: «На согласовании → Черновик»).
                fields = {'status': rules.R_DRAFT, 'approval_step': None, 'step_approvers': {}, 'updated_at': now,
                          'monitoring_done_at': None}
                queries.update_request(cursor, request_id, fields)
                queries.add_event(cursor, request_id, 'request_returned', actor_id, actor_name, now, comment=comment,
                                  payload={'step': step})
                queries.push(cursor, author_side, 'hrp_returned', 'Заявка возвращена: %s' % title, _short(comment, 180),
                             request_id, now, tone='warning', dedupe_key='hrp:%s:returned:%s' % (request_id, now.isoformat()))
            else:
                fields = {'status': rules.R_CANCELLED, 'approval_step': None, 'cancelled_at': now, 'cancelled_by': actor_id,
                          'cancel_reason': comment, 'cancelled_from': step, 'updated_at': now}
                queries.update_request(cursor, request_id, fields)
                queries.add_event(cursor, request_id, 'request_rejected', actor_id, actor_name, now, comment=comment,
                                  payload={'step': step})
                queries.push(cursor, author_side, 'hrp_rejected', 'Заявка отклонена: %s' % title, _short(comment, 180),
                             request_id, now, tone='warning', dedupe_key='hrp:%s:rejected' % request_id)
            request = queries.get_request(cursor, request_id)
            return self._card(cursor, ctx, request, self._current_approver(cursor, request))

    def _finish_approval(self, cursor, ctx, request, now):
        """Согласование пройдено → «Утверждена»: SLA и месяц плана (ФТ-5), штатные единицы, строка в месячной
        задаче (ФТ-6); назначен рекрутер — сразу «В работе» (раздел 4)."""
        actor_id, actor_name = self._actor(ctx)
        settings = queries.load_settings(cursor)
        sla_days = rules.sla_days_for(request.get('staff_type'), settings['sla_days'])
        created_day = request['created_at'].date() if isinstance(request.get('created_at'), datetime) else now.date()
        plan_date = rules.plan_close_date(created_day, sla_days)
        month = rules.plan_month(plan_date)
        fields = {'status': rules.R_APPROVED, 'approval_step': None, 'approved_at': now, 'sla_days': sla_days,
                  'plan_date': plan_date, 'plan_month': month, 'updated_at': now}
        queries.update_request(cursor, request['id'], fields)
        queries.add_event(cursor, request['id'], 'request_approved', actor_id, actor_name, now,
                          payload={'sla_days': sla_days, 'plan_date': plan_date, 'plan_month': month})
        fte_count = int(request.get('fte_count') or 0)
        if request.get('reason') == rules.REASON_GROWTH and fte_count:
            fte_ids = queries.create_fte(cursor, request, fte_count, rules.FTE_OPEN, now)
            queries.add_event(cursor, request['id'], 'fte_created', None, 'Система', now, payload={'fte_ids': fte_ids})
        plan_row, created = queries.plan_for_key(cursor, month, request['vacancy_id'], request['department_id'],
                                                 actor_id, now)
        kind = rules.ITEM_REPLACEMENT if request.get('reason') == rules.REASON_REPLACEMENT else rules.ITEM_GROWTH
        queries.add_plan_item(cursor, plan_row['id'], request['id'], kind, fte_count, plan_date, now)
        queries.update_request(cursor, request['id'], {'plan_id': plan_row['id']})
        queries.add_event(cursor, request['id'], 'monthly_created' if created else 'monthly_added', None, 'Система', now,
                          payload={'plan_id': plan_row['id'], 'month': month, 'fte': fte_count})
        title = request_title(request)
        recipients = [request.get('created_by'), request.get('manager_id')] + list(request.get('observer_ids') or [])
        recruiter_id = plan_row.get('recruiter_id')
        if recruiter_id and (plan_row.get('status') or rules.M_OPEN) in rules.ACTIVE_MONTHLY_STATUSES:
            queries.update_request(cursor, request['id'], {'status': rules.R_IN_WORK, 'in_work_at': now})
            queries.add_event(cursor, request['id'], 'request_in_work', None, 'Система', now,
                              payload={'recruiter_id': recruiter_id})
            recipients.append(recruiter_id)
        recipients = [user_id for user_id in recipients if user_id and int(user_id) != int(actor_id)]
        queries.push(cursor, recipients, 'hrp_approved', 'Заявка утверждена: %s' % title,
                     'План найма — %s, до %s' % (_month_text(month), plan_date.strftime('%d.%m.%Y')), request['id'], now,
                     dedupe_key='hrp:%s:approved' % request['id'])

    # ─── Отмена ──────────────────────────────────────────────────────────────

    def cancel(self, ctx, request_id, reason):
        reason = rules.clean_text(reason, 2000, label='Причина')
        if not reason:
            raise HrpError('Укажите причину отмены', code='HRP_REASON_REQUIRED', fields={'reason': 'Причина обязательна'})
        now = self._now()
        actor_id, actor_name = self._actor(ctx)
        with self._cursor() as cursor:
            request, _current = self._load(cursor, ctx, request_id, for_update=True)
            if not access.can_cancel(ctx, request):
                raise HrpError('Отменить заявку в этом статусе вы не можете', code='HRP_CANNOT_CANCEL', status=409)
            stopped_at = request.get('approval_step') if request['status'] == rules.R_APPROVAL else request['status']
            fields = {'status': rules.R_CANCELLED, 'approval_step': None, 'cancelled_at': now, 'cancelled_by': actor_id,
                      'cancel_reason': reason, 'cancelled_from': stopped_at, 'updated_at': now}
            queries.update_request(cursor, request_id, fields)
            removed = queries.cancel_plan_items(cursor, request_id, now)
            closed_fte = queries.set_fte_status_for_request(cursor, request_id, rules.FTE_CLOSED, now,
                                                            only_statuses=(rules.FTE_PLANNED, rules.FTE_OPEN))
            queries.add_event(cursor, request_id, 'request_cancelled', actor_id, actor_name, now, comment=reason,
                              payload={'from': stopped_at, 'plan_items': removed, 'fte_closed': closed_fte})
            recipients = [request.get('created_by'), request.get('manager_id')] + list(request.get('observer_ids') or [])
            recipients = [user_id for user_id in recipients if user_id and int(user_id) != int(actor_id)]
            if request['status'] != rules.R_DRAFT:
                queries.push(cursor, recipients, 'hrp_cancelled', 'Заявка отменена: %s' % request_title(request),
                             _short(reason, 180), request_id, now, tone='warning',
                             dedupe_key='hrp:%s:cancelled' % request_id)
            request = queries.get_request(cursor, request_id)
            return self._card(cursor, ctx, request, None)

    # ─── Справочники: должности, сроки, маршрут ──────────────────────────────

    def positions(self, ctx):
        with self._cursor() as cursor:
            if not access.can_manage_settings(ctx):
                raise _forbidden('Справочники ведёт HR')
            return queries.positions(cursor)

    def save_position(self, ctx, vacancy_id, data):
        if not access.can_manage_settings(ctx):
            raise _forbidden('Справочники ведёт HR')
        fields = rules.clean_position(data)
        now = self._now()
        with self._cursor() as cursor:
            if vacancy_id:
                if not queries.position(cursor, vacancy_id):
                    raise HrpError('Должность не найдена', code='HRP_NOT_FOUND', status=404)
                queries.update_position(cursor, vacancy_id, fields, now)
            else:
                vacancy_id = queries.create_position(cursor, fields, ctx['user_id'], now)
            return queries.position(cursor, vacancy_id)

    def settings(self, ctx):
        with self._cursor() as cursor:
            if not access.can_manage_settings(ctx):
                raise _forbidden('Справочники ведёт HR')
            settings = queries.load_settings(cursor)
            route_map = queries.routes(cursor)
            names = queries.user_names(cursor, list(route_map.values()) + [settings.get('default_approver_id'),
                                                                          settings.get('individual_approver_id')])
            departments = queries.departments(cursor)
            return {
                'settings': settings,
                'default_approver_name': names.get(settings.get('default_approver_id') or 0),
                'individual_approver_name': names.get(settings.get('individual_approver_id') or 0),
                'routes': [{
                    'department_id': d['id'], 'department_name': d['name'], 'head_name': d['head_name'],
                    'approver_id': route_map.get(d['id']),
                    'approver_name': names.get(route_map.get(d['id']) or 0),
                } for d in departments],
                'hrd_id': queries.hrd_user_id(cursor),
            }

    def save_settings(self, ctx, data):
        if not access.can_manage_settings(ctx):
            raise _forbidden('Справочники ведёт HR')
        data = data if isinstance(data, dict) else {}
        now = self._now()
        with self._cursor() as cursor:
            if 'sla_days' in data:
                queries.save_setting(cursor, 'sla_days', rules.clean_sla_days(data.get('sla_days')), ctx['user_id'], now)
            if 'monitoring_days' in data:
                days = rules.clean_int(data.get('monitoring_days'), label='Срок мониторинга, дней', required=True,
                                       maximum=60)
                queries.save_setting(cursor, 'monitoring_days', days, ctx['user_id'], now)
            for key, label in (('default_approver_id', 'Согласующий по умолчанию'),
                               ('individual_approver_id', 'Согласующий индивидуальных условий')):
                if key in data:
                    user_id = rules.clean_int(data.get(key), label=label)
                    if user_id and user_id not in queries.working_user_ids(cursor, [user_id]):
                        raise HrpError('%s: сотрудник не найден или уволен' % label, code='HRP_BAD_APPROVER')
                    queries.save_setting(cursor, key, user_id, ctx['user_id'], now)
            if 'routes' in data:
                rows = data.get('routes') if isinstance(data.get('routes'), list) else []
                approver_ids = [rules.clean_int((row or {}).get('approver_id'), label='Согласующий') for row in rows]
                working = queries.working_user_ids(cursor, approver_ids)
                for row, approver_id in zip(rows, approver_ids):
                    department_id = rules.clean_int((row or {}).get('department_id'), label='Отдел', required=True)
                    if approver_id and approver_id not in working:
                        raise HrpError('Согласующий не найден или уволен', code='HRP_BAD_APPROVER')
                    queries.save_route(cursor, department_id, approver_id, ctx['user_id'], now)
        return self.settings(ctx)

    # ─── Месячная задача (план найма) ────────────────────────────────────────

    def plan_card(self, ctx, plan_id):
        with self._cursor() as cursor:
            row = queries.plan(cursor, plan_id)
            if not row:
                raise HrpError('План не найден', code='HRP_NOT_FOUND', status=404)
            if not (access.is_hr(ctx) or (row.get('recruiter_id') and int(row['recruiter_id']) == int(ctx['user_id']))):
                raise _forbidden()
            items = queries.plan_items(cursor, [row['id']]).get(row['id'], [])
            fact = queries.plan_fact(cursor, row)
            numbers = rules.monthly_numbers(items, fact)
            status = row['status'] or rules.M_OPEN
            moves = [target for target in rules.MONTHLY_STATUSES
                     if target != status and access.can_move_plan(ctx, row, target)]
            return dict(row, status=status, items=items, fact=fact, structure=numbers['structure'],
                        remainder=max(float(row['plan_fte'] or 0) - fact, 0),
                        overdue=rules.monthly_overdue(dict(row, status=status), self._now().date())
                        and float(row['plan_fte'] or 0) > fact,
                        requests=queries.plan_requests(cursor, row['id']), moves=moves)

    def move_plan(self, ctx, plan_id, target, reason=None):
        """Статус месячной задачи: рекрутер ведёт подбор, HR приостанавливает и отменяет с причиной."""
        if target not in rules.MONTHLY_STATUSES:
            raise HrpError('Неизвестный статус', code='HRP_BAD_STATUS')
        reason = rules.clean_text(reason, 1000, label='Причина')
        now = self._now()
        with self._cursor() as cursor:
            row = queries.plan(cursor, plan_id, for_update=True)
            if not row:
                raise HrpError('План не найден', code='HRP_NOT_FOUND', status=404)
            row['status'] = row['status'] or rules.M_OPEN
            if not access.can_move_plan(ctx, row, target):
                raise HrpError('Такой переход задачи вам не доступен', code='HRP_BAD_MOVE', status=409)
            if target in (rules.M_PAUSED, rules.M_CANCELLED) and not reason:
                raise HrpError('Укажите причину', code='HRP_REASON_REQUIRED', fields={'reason': 'Причина обязательна'})
            queries.set_plan_status(cursor, plan_id, target, reason, ctx['user_id'], now)
            for request in queries.plan_requests(cursor, plan_id):
                queries.add_event(cursor, request['id'], 'monthly_status', ctx['user_id'], ctx.get('name'), now,
                                  comment=reason, payload={'plan_id': plan_id, 'from': row['status'], 'to': target})
        return self.plan_card(ctx, plan_id)

    def on_recruiter_set(self, cursor, plan_id, actor_id, actor_name, now):
        """HR назначил рекрутера на месячную задачу (настройки воронки): её утверждённые заявки — «В работе»
        (раздел 4: «Утверждена → В работе: привязана к месячной задаче, назначен рекрутер»)."""
        row = queries.plan(cursor, plan_id)
        if not row or not row.get('recruiter_id'):
            return 0
        if (row.get('status') or rules.M_OPEN) not in rules.ACTIVE_MONTHLY_STATUSES:
            return 0
        moved = 0
        for request_id in queries.approved_requests_of_plan(cursor, plan_id):
            queries.update_request(cursor, request_id, {'status': rules.R_IN_WORK, 'in_work_at': now, 'updated_at': now})
            queries.add_event(cursor, request_id, 'request_in_work', actor_id, actor_name, now,
                              payload={'recruiter_id': row['recruiter_id'], 'plan_id': plan_id})
            moved += 1
        if row['recruiter_id'] != actor_id:
            requests = queries.plan_requests(cursor, plan_id)
            if requests:
                queries.push(cursor, [row['recruiter_id']], 'hrp_recruiter', 'Вам месячная задача: %s' % ' · '.join(
                    part for part in (row.get('vacancy_name'), row.get('department_name')) if part),
                    'План %s FTE до %s' % (_fte_text(row['plan_fte']), row['planned_date'].strftime('%d.%m.%Y')
                                           if row.get('planned_date') else '—'),
                    requests[0]['id'], now, dedupe_key='hrp:plan:%s:recruiter:%s' % (plan_id, row['recruiter_id']))
        return moved

    def plan_guard(self, cursor, plan_id, body):
        """Правка плана руками (настройки воронки) не ломает план из заявок: ключ задачи не меняется,
        план не меньше суммы заявок, а удалить можно только план без заявок."""
        items = queries.plan_items(cursor, [plan_id]).get(int(plan_id), [])
        if not items:
            return
        if body is None:
            raise HrpError('В плане есть заявки на найм — удалить его нельзя. Отмените задачу статусом «Отменена»',
                           code='HRP_PLAN_HAS_REQUESTS', status=409)
        for key in ('vacancy_id', 'department_id'):
            if key in body:
                row = queries.plan(cursor, plan_id)
                if row and str(row.get(key) or '') != str(body.get(key) or ''):
                    raise HrpError('План собран из заявок: должность и отдел у него не меняются',
                                   code='HRP_PLAN_KEY_LOCKED', status=409)
        if 'plan_fte' in body:
            total = sum(float(item['fte'] or 0) for item in items)
            try:
                value = float(body.get('plan_fte'))
            except (TypeError, ValueError):
                return
            if value < total:
                raise HrpError('План не может быть меньше суммы заявок (%s FTE)' % _fte_text(total),
                               code='HRP_PLAN_BELOW_REQUESTS', status=409)

    # ─── Фоновые задачи ──────────────────────────────────────────────────────

    def carry_over(self, now=None):
        """ФТ-7 (А-3): незакрытые FTE месячных задач прошлых месяцев переносятся в задачу следующего месяца
        с пометкой «Перенос»; закрытые полностью — закрываются вместе с их заявками. Идемпотентно: задача,
        у которой остаток уже перенесён, второй раз не берётся (carried_to)."""
        now = now or self._now()
        current = rules.month_start(now.date())
        carried = []
        rounds = 0
        while rounds < CARRY_MAX_ROUNDS:
            rounds += 1
            with self._cursor() as cursor:
                plan_ids = queries.plans_to_carry(cursor, current)
            if not plan_ids:
                break
            for plan_id in plan_ids:
                try:
                    with self._cursor() as cursor:
                        result = self._carry_one(cursor, plan_id, now)
                    if result:
                        carried.append(result)
                except Exception:  # noqa: BLE001
                    log.exception('HR-процесс: перенос плана %s не удался', plan_id)
                    return carried
        moved = [item for item in carried if item.get('fte')]
        if moved:
            with self._cursor() as cursor:
                hrd = queries.hrd_user_id(cursor)
                if hrd:
                    total = sum(item['fte'] for item in moved)
                    queries.push(cursor, [hrd], 'hrp_carry', 'Перенос найма: %s задач, %s FTE' % (len(moved), _fte_text(total)),
                                 'Незакрытые FTE перенесены в следующий месяц', moved[0].get('request_id'), now,
                                 dedupe_key='hrp:carry:%s' % current.isoformat())
        return carried

    def _carry_one(self, cursor, plan_id, now):
        row = queries.plan(cursor, plan_id, for_update=True)
        if not row or row.get('carried_to') or (row.get('status') or rules.M_OPEN) not in rules.ACTIVE_MONTHLY_STATUSES:
            return None
        fact = queries.plan_fact(cursor, row)
        remainder = float(row['plan_fte'] or 0) - fact
        requests = queries.plan_requests(cursor, plan_id)
        if remainder <= 0:
            queries.set_plan_status(cursor, plan_id, rules.M_CLOSED, None, None, now)
            for request in requests:
                if request['status'] in (rules.R_APPROVED, rules.R_IN_WORK):
                    queries.update_request(cursor, request['id'], {'status': rules.R_CLOSED, 'closed_at': now,
                                                                   'updated_at': now})
                    queries.add_event(cursor, request['id'], 'request_closed', None, 'Система', now,
                                      payload={'plan_id': plan_id, 'fact': fact})
            return {'plan_id': plan_id, 'fte': 0}
        target_month = rules.next_month(row['month'])
        new_plan, _created = queries.plan_for_key(cursor, target_month, row['vacancy_id'], row['department_id'], None, now)
        if row.get('recruiter_id') and not new_plan.get('recruiter_id'):
            cursor.execute("UPDATE hiring_plans SET recruiter_id = %s WHERE id = %s", (row['recruiter_id'], new_plan['id']))
        queries.add_plan_item(cursor, new_plan['id'], None, rules.ITEM_CARRY, remainder, row.get('planned_date'), now,
                              from_plan_id=plan_id)
        queries.set_plan_carried(cursor, plan_id, new_plan['id'], None, now)
        for request in requests:
            if request['status'] in (rules.R_APPROVED, rules.R_IN_WORK):
                queries.update_request(cursor, request['id'], {'plan_id': new_plan['id'], 'updated_at': now})
                queries.add_event(cursor, request['id'], 'monthly_carried', None, 'Система', now,
                                  payload={'from_plan_id': plan_id, 'to_plan_id': new_plan['id'], 'fte': remainder,
                                           'month': target_month})
        return {'plan_id': plan_id, 'to_plan_id': new_plan['id'], 'fte': remainder,
                'request_id': requests[0]['id'] if requests else None}

    def sla_overdue(self, now=None):
        """А-4: просрочка SLA месячной задачи — колокол и Telegram рекрутеру и HRD (нарушение срока, ТЗ 6).
        Один раз на задачу (sla_notified_at)."""
        now = now or self._now()
        today = now.date()
        sent = 0
        with self._cursor() as cursor:
            plan_ids = queries.plans_sla_overdue(cursor, today)
        for plan_id in plan_ids:
            try:
                with self._cursor() as cursor:
                    row = queries.plan(cursor, plan_id, for_update=True)
                    if not row or row.get('sla_notified_at'):
                        continue
                    queries.mark_plan_sla_notified(cursor, plan_id, now)
                    fact = queries.plan_fact(cursor, row)
                    if float(row['plan_fte'] or 0) <= fact:
                        continue
                    requests = queries.plan_requests(cursor, plan_id)
                    recipients = [row.get('recruiter_id'), queries.hrd_user_id(cursor)]
                    recipients = [user_id for user_id in recipients if user_id]
                    title = ' · '.join(part for part in (row.get('vacancy_name'), row.get('department_name')) if part)
                    body = 'План %s FTE, закрыто %s, срок был %s' % (
                        _fte_text(row['plan_fte']), fact, row['planned_date'].strftime('%d.%m.%Y'))
                    request_id = requests[0]['id'] if requests else None
                    queries.push(cursor, recipients, 'hrp_sla', 'Просрочен SLA: %s' % title, body, request_id, now,
                                 tone='warning', dedupe_key='hrp:plan:%s:sla' % plan_id)
                    for request in requests:
                        queries.add_event(cursor, request['id'], 'sla_overdue', None, 'Система', now,
                                          payload={'plan_id': plan_id, 'fact': fact})
                    link = self._link(request_id) if request_id else None
                    sent += self._telegram(cursor, recipients, '<b>Просрочен срок найма</b>\n%s\n%s' % (
                        _html(title), _html(body)), link)
            except Exception:  # noqa: BLE001
                log.exception('HR-процесс: просрочка SLA плана %s не обработана', plan_id)
        return sent


# ─── Помощники ───────────────────────────────────────────────────────────────

_TRACKED = ('staff_type', 'company_id', 'department_id', 'vacancy_id', 'city', 'subdivision', 'manager_id', 'fte_count',
            'desired_start', 'contract_type', 'salary', 'salary_min', 'salary_max', 'variable_part', 'motivation',
            'schedule', 'work_format', 'work_address', 'probation', 'probation_days', 'probation_terms', 'benefits',
            'individual_conditions', 'portrait', 'selection', 'observer_ids')


def _diff(before, after):
    """«Было → стало» для журнала (ТЗ 8.2): только изменившиеся поля."""
    changes = []
    for key in _TRACKED:
        if key not in after:
            continue
        old, new = before.get(key), after.get(key)
        if queries.plain(old) in (None, '', {}, []) and queries.plain(new) in (None, '', {}, []):
            continue
        if queries.plain(old) != queries.plain(new):
            changes.append({'field': key, 'old': queries.plain(old), 'new': queries.plain(new)})
    return changes


def _safe_file_name(name):
    text = str(name or 'file').replace('\\', '/').rsplit('/', 1)[-1].strip() or 'file'
    text = ''.join(ch if ch.isalnum() or ch in '._- ()' else '_' for ch in text)
    return text[:120] or 'file'


def _fte_text(value):
    try:
        number = float(value or 0)
    except (TypeError, ValueError):
        return str(value)
    return str(int(number)) if number == int(number) else ('%.2f' % number).rstrip('0').rstrip('.')


_MONTHS = ('январь', 'февраль', 'март', 'апрель', 'май', 'июнь', 'июль', 'август', 'сентябрь', 'октябрь', 'ноябрь',
           'декабрь')


def _month_text(day):
    return '%s %s' % (_MONTHS[day.month - 1], day.year)


def _range_text(low, high):
    return 'Рекомендованный диапазон: %s – %s' % (_money(low), _money(high))


def _money(value):
    try:
        return '{:,.0f}'.format(float(value)).replace(',', ' ')
    except (TypeError, ValueError):
        return str(value)


def _html(text):
    import html
    return html.escape(str(text or ''), quote=False)


def today_almaty():
    now = _now_almaty()
    return date(now.year, now.month, now.day)
