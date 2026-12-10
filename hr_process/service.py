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
        return '%s/?view=hiring&hr_request=%s' % (self._base_url, int(request_id)) if self._base_url else None

    def _telegram(self, chats, html_text, link=None):
        """Telegram — только нарушения сроков (ТЗ 6): просрочка SLA, мониторинга ЗП, согласования и подзадач. chats — {user_id: chat_id},
        собранные в транзакции; шлётся ПОСЛЕ коммита: сеть не держит соединение с базой и замок строки плана.
        Отправка прода — _send_telegram_text_message(chat_id, text, parse_mode='HTML', reply_markup=None): только
        ключами, иначе кнопка уйдёт в parse_mode и Telegram ответит 400. Ошибка отправки процесс не роняет."""
        if not self._send_telegram:
            return 0
        sent = 0
        markup = {'inline_keyboard': [[{'text': 'Открыть в iCore', 'url': link}]]} if link else None
        for user_id, chat_id in (chats or {}).items():
            try:
                response = self._send_telegram(chat_id, html_text, parse_mode='HTML', reply_markup=markup)
                status = getattr(response, 'status_code', 200)
                if status == 200:
                    sent += 1
                else:
                    log.warning('HR-процесс: Telegram %s ответил %s', user_id, status)
            except Exception:  # noqa: BLE001
                log.exception('HR-процесс: Telegram не отправлен (%s)', user_id)
        return sent

    @staticmethod
    def _actor(ctx):
        return ctx['user_id'], ctx.get('name') or ''

    @staticmethod
    def _reachable(cursor, user_ids):
        """Кому уведомление дойдёт по делу: только работающим (уволенному ссылка не откроется, а сведения о найме ему не
        положены); пока идёт пилот (access.PILOT), ещё и только суперадминам и HR."""
        ids = [user_id for user_id in (user_ids or ()) if user_id]
        if not ids:
            return ids
        if access.PILOT:
            return queries.pilot_user_ids(cursor, ids)
        working = queries.working_user_ids(cursor, ids)
        return [user_id for user_id in ids if int(user_id) in working]

    def _push(self, cursor, user_ids, kind, title, body, request_id, now, **kwargs):
        return queries.push(cursor, self._reachable(cursor, user_ids), kind, title, body, request_id, now, **kwargs)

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

    def opens_section(self, ctx):
        """После пилота раздел открывается и участнику заявок без ролей воронки: согласующему маршрута,
        наблюдателю, тому, кто решал по заявке. Карточки воронки ему не видны (scope_clause: ничего).
        Сбой — раздел не открывается, как и без HR-процесса."""
        if access.PILOT or not access.is_working(ctx):
            return False
        try:
            with self._cursor() as cursor:
                return queries.is_request_participant(cursor, ctx['user_id'])
        except Exception:  # noqa: BLE001
            log.exception('HR-процесс: не проверено участие в заявках (%s)', ctx.get('user_id'))
            return False

    def capabilities(self, ctx, cursor=None):
        if cursor is None:
            with self._cursor() as own:
                return self.capabilities(ctx, own)
        # Участник (согласующий, наблюдатель, решавший) — только после пилота и только если иначе вкладки нет.
        participant = False
        if ctx and not access.PILOT and not access.sees_all(ctx):
            participant = queries.is_request_participant(cursor, ctx['user_id'])
        return access.capabilities(ctx, approver=participant)

    def meta(self, ctx):
        """Справочники вкладки «Заявки»: отделы, должности, компании, типы договоров, SLA."""
        with self._cursor() as cursor:
            caps = self.capabilities(ctx, cursor)
            if not caps['requests']:
                raise _forbidden('Заявки на найм вам не открыты')
            departments = queries.departments(cursor)
            creatable = set(access.creatable_department_ids(ctx, [d['id'] for d in departments]))
            settings = queries.load_settings(cursor)
            # Оклады и мотивация должностей чужих отделов руководителю не нужны: ему — свои отделы и общие.
            positions = queries.positions(cursor, active_only=True,
                                          department_ids=None if access.sees_all(ctx) else sorted(creatable))
            return {
                'capabilities': caps,
                'departments': [dict(d, can_create=d['id'] in creatable) for d in departments],
                'positions': positions,
                'companies': queries.companies(cursor),
                # Типы договоров — справочник HR (ТЗ 3.1); выключенные — только для подписи старых заявок.
                'contract_types': queries.contract_types(cursor),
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
            'returned': row['status'] == rules.R_DRAFT and bool(row.get('returned_at')),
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
        fte = queries.fte_of_request(cursor, request['id'])
        closures = queries.request_closures(cursor, request['id'])
        for closure in closures:
            closure['variant_label'] = rules.CLOSURE_LABELS.get(closure['variant'], closure['variant'])
            # Отменить можно только закрытие текущей задачи: прошлый месяц — в итогах переноса.
            closure['undoable'] = (not closure['cancelled_at'] and closure.get('plan_id') == request.get('plan_id')
                                   and 'undo_internal' in actions)
        # Закрыть сотрудником — пока есть свободная штатная единица; отменять — есть что.
        if not any(row['status'] in (rules.FTE_PLANNED, rules.FTE_OPEN) for row in fte):
            actions = [action for action in actions if action != 'close_internal']
        if not any(closure['undoable'] for closure in closures):
            actions = [action for action in actions if action != 'undo_internal']
        # Шаг согласующего: с какого дня ждёт и до какого дня решение в срок (ТЗ 6: просрочка согласования).
        approval_since = approval_due = None
        if request['status'] == rules.R_APPROVAL and request.get('approval_step') in (rules.STEP_DEPARTMENT,
                                                                                     rules.STEP_INDIVIDUAL):
            started = request.get('step_at') or request.get('monitoring_done_at') or request.get('submitted_at')
            if isinstance(started, datetime):
                approval_since = started.date()
                approval_due = approval_since + timedelta(days=int(settings['approval_days']))
        view = dict(request)
        view.update({
            'actions': actions,
            'waiting': access.waits_for(ctx, request, current),
            'current_approver_id': current,
            'current_approver_name': names.get(int(current)) if current else None,
            'steps': steps,
            'track': rules.track(request),
            'events': events,
            'fte': fte,
            'closures': closures,
            'plan': plan,
            'monitoring_file': monitoring_file and {
                'id': monitoring_file['id'], 'file_name': monitoring_file['file_name'],
                'size_bytes': monitoring_file['size_bytes'], 'uploaded_at': monitoring_file['uploaded_at'],
            },
            'monitoring_hr_name': names.get(int(request['monitoring_hr_id'])) if request.get('monitoring_hr_id') else None,
            'salary_check': rules.salary_vs_range(request),
            'observers': [{'id': user_id, 'name': names.get(int(user_id), '')} for user_id in request.get('observer_ids') or []],
            'problems': rules.submit_problems(request) if request['status'] == rules.R_DRAFT else {},
            'approval_since': approval_since,
            'approval_due': approval_due,
            'approval_overdue': bool(approval_due and approval_due < self._now().date()),
            # Кого можно назначить ответственным за мониторинг — только тому, кто назначает.
            'monitoring_people': queries.hr_people(cursor) if 'assign_monitoring' in actions else [],
            # ФТ-2: чек-лист приёма приходит из должности — что получат отделы, когда кандидат выйдет (очередь 2).
            'hire_checklist': [dict(item, offset_text=rules.offset_text(item['offset_days'])) for item in
                               queries.position_checklists(cursor, [request.get('vacancy_id')]).get(
                                   int(request['vacancy_id']), {}).get('hire', [])] if request.get('vacancy_id') else [],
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
        if vacancy and vacancy.get('staff_type'):
            # Тип персонала задаёт должность: от него SLA и мониторинг ЗП — заявитель его не переписывает.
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
        vacancy = queries.position(cursor, request['vacancy_id']) if request.get('vacancy_id') else None
        if vacancy and vacancy.get('staff_type') and vacancy['staff_type'] != request.get('staff_type'):
            # Должности сменили тип после сохранения черновика — маршрут и SLA идут по должности.
            request = dict(request, staff_type=vacancy['staff_type'])
        problems = rules.submit_problems(request)
        if problems:
            raise HrpError('Заполните отмеченные поля', code='HRP_INCOMPLETE', fields=problems)
        if not vacancy or not vacancy.get('is_active'):
            raise HrpError('Должность больше не действует — выберите другую', code='HRP_BAD_POSITION',
                           fields={'vacancy_id': 'Должность снята'})
        active_contracts = {row['code'] for row in queries.contract_types(cursor) if row['is_active']}
        if request.get('contract_type') not in active_contracts:
            raise HrpError('Такого типа договора в справочнике нет — выберите другой', code='HRP_INCOMPLETE',
                           fields={'contract_type': 'Выберите тип договора'})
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
                  'step_approvers': {}, 'staff_type': request.get('staff_type'),
                  # Новый круг: отметка «Вернули» снята, срок мониторинга и отсчёт шага — свои.
                  'returned_at': None, 'returned_by': None, 'returned_comment': None, 'monitoring_notified_at': None,
                  'step_at': now, 'step_notified_at': None}
        if first == rules.STEP_MONITORING:
            fields.update({
                'monitoring_hr_id': self._monitoring_responsible(cursor, request, settings),
                'monitoring_due': now.date() + timedelta(days=int(settings['monitoring_days'])),
            })
        queries.update_request(cursor, request['id'], fields)
        queries.add_event(cursor, request['id'], 'request_submitted', actor_id, actor_name, now,
                          payload={'step': first})
        merged = dict(request, **fields)
        self._notify_step(cursor, merged, approvers, now)

    @staticmethod
    def _monitoring_responsible(cursor, request, settings):
        """ТЗ 3.3: «Ответственный HR — назначается при создании подзадачи», заполняет HRD или система. Система берёт
        прежнего ответственного заявки (новый круг после возврата), иначе ответственного по умолчанию из «Настроек»,
        иначе HRD — того, кто ещё работает в HR. HR потом может назначить другого (assign_monitoring)."""
        hr_ids = set(queries.hr_user_ids(cursor))
        for candidate in (request.get('monitoring_hr_id'), settings.get('monitoring_hr_id'), queries.hrd_user_id(cursor)):
            if candidate and int(candidate) in hr_ids:
                return int(candidate)
        return None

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
            self._push(cursor, recipients, 'hrp_monitoring', 'Мониторинг ЗП: %s' % title,
                         'Приложите итоговый файл и рекомендованный диапазон', request['id'], now,
                         dedupe_key='hrp:%s:monitoring:%s' % (request['id'], (request.get('submitted_at') or now).isoformat()))
        elif step in (rules.STEP_DEPARTMENT, rules.STEP_INDIVIDUAL):
            approver = approvers.get(step)
            if approver:
                label = 'Согласование: %s' if step == rules.STEP_DEPARTMENT else 'Индивидуальные условия: %s'
                self._push(cursor, [approver], 'hrp_approval', label % title,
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
                               'monitoring_hr_id': request.get('monitoring_hr_id') or actor_id, 'updated_at': now,
                               'participant_ids': _with_participant(request, actor_id),
                               'step_at': now, 'step_notified_at': None})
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
                self._push(cursor, watchers, 'hrp_monitoring_done', 'Мониторинг ЗП готов: %s' % request_title(request),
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

    def assign_monitoring(self, ctx, request_id, user_id):
        """ТЗ 3.3: HR назначает ответственного за мониторинг ЗП — другого сотрудника HR. Новому — колокол, в журнал —
        кто кого сменил. Срок мониторинга тот же: он у подзадачи, не у человека."""
        user_id = rules.clean_int(user_id, label='Ответственный HR', required=True)
        now = self._now()
        actor_id, actor_name = self._actor(ctx)
        with self._cursor() as cursor:
            request, _current = self._load(cursor, ctx, request_id, for_update=True)
            if not access.can_assign_monitoring(ctx, request):
                raise HrpError('Ответственного за мониторинг назначает HR, пока заявка на этом шаге',
                               code='HRP_NOT_MONITORING', status=409)
            if user_id not in queries.hr_user_ids(cursor):
                raise HrpError('Ответственным может быть только сотрудник HR', code='HRP_BAD_RESPONSIBLE',
                               fields={'user_id': 'Выберите сотрудника HR'})
            previous = request.get('monitoring_hr_id')
            if not previous or int(previous) != user_id:
                queries.update_request(cursor, request_id, {'monitoring_hr_id': user_id, 'updated_at': now})
                names = queries.user_names(cursor, [previous, user_id])
                queries.add_event(cursor, request_id, 'monitoring_assigned', actor_id, actor_name, now,
                                  payload={'from': previous, 'from_name': names.get(int(previous)) if previous else None,
                                           'to': user_id, 'to_name': names.get(user_id)})
                if user_id != int(actor_id):
                    due = request.get('monitoring_due')
                    self._push(cursor, [user_id], 'hrp_monitoring', 'Мониторинг ЗП: %s' % request_title(request),
                               'Вас назначили ответственным' + (', срок — %s' % due.strftime('%d.%m.%Y') if due else ''),
                               request_id, now, dedupe_key='hrp:%s:monitoring_to:%s:%s' % (request_id, user_id, now.isoformat()))
            request = queries.get_request(cursor, request_id)
            return self._card(cursor, ctx, request, self._current_approver(cursor, request))

    # ─── Закрытие без нового кандидата (ФТ-47) ───────────────────────────────

    def employees(self, ctx, query, variant, request_id=None):
        """Поиск сотрудника «по первым буквам ФИО» для закрытия FTE конкретной заявки: искать может только тот, кто вправе
        её закрыть (HR, рекрутер её задачи) — иначе это был бы список штата и уволенных для любого рекрутера.
        Внутренний ресурс — работающие, бывший — любые."""
        if not request_id:
            raise HrpError('Не указана заявка', code='HRP_BAD_REQUEST')
        words = rules.employee_search_words(query)
        with self._cursor() as cursor:
            request, _current = self._load(cursor, ctx, request_id)
            if not access.can_close_internally(ctx, request):
                raise _forbidden()
            return queries.employees_search(cursor, words, working_only=variant != rules.CLOSE_FORMER)

    def _lock_request_with_plan(self, cursor, ctx, request_id):
        """Замки в порядке ночной сверки и решения по заявке: заявки задачи, потом сама задача — без взаимных блокировок."""
        peek = queries.get_request(cursor, request_id)
        if not peek:
            raise _not_found()
        if peek.get('plan_id'):
            queries.lock_plan_requests(cursor, peek['plan_id'])
        request, current = self._load(cursor, ctx, request_id, for_update=True)
        if request.get('plan_id') != peek.get('plan_id'):
            raise HrpError('Заявку только что перенесли в другую задачу — откройте её заново', code='HRP_RETRY', status=409)
        plan_row = queries.plan(cursor, request['plan_id'], for_update=True) if request.get('plan_id') else None
        return request, current, plan_row

    def close_internally(self, ctx, request_id, data):
        """ФТ-47: FTE заявки закрыта внутренним ресурсом или бывшим сотрудником — «вместо добавления нового кандидата».
        Свободная штатная единица — «Занята» этим сотрудником, закрытие — в факте месячной задачи; сверка сразу: все FTE
        закрыты — заявка «Закрыта», план выполнен — задача тоже."""
        data = data if isinstance(data, dict) else {}
        variant = rules.clean_choice(data.get('variant'), rules.CLOSURE_VARIANTS, label='Вариант')
        if not variant:
            raise HrpError('Выберите: внутренний ресурс или бывший сотрудник', code='HRP_FIELD_REQUIRED',
                           fields={'variant': 'Выберите вариант'})
        if not data.get('employee_id'):
            raise HrpError('Выберите сотрудника', code='HRP_FIELD_REQUIRED', fields={'employee_id': 'Выберите сотрудника'})
        employee_id = rules.clean_int(data.get('employee_id'), label='Сотрудник', required=True)
        comment = rules.clean_text(data.get('comment'), 1000, label='Комментарий')
        now = self._now()
        actor_id, actor_name = self._actor(ctx)
        with self._cursor() as cursor:
            request, _current, plan_row = self._lock_request_with_plan(cursor, ctx, request_id)
            if not access.can_close_internally(ctx, request):
                raise HrpError('Закрыть FTE сотрудником могут HR и рекрутер задачи, пока заявка в работе',
                               code='HRP_CANNOT_CLOSE', status=409)
            person = queries.employee(cursor, employee_id)
            if not person:
                raise HrpError('Сотрудник не найден', code='HRP_BAD_EMPLOYEE', fields={'employee_id': 'Не найден'})
            if variant == rules.CLOSE_INTERNAL and person['fired']:
                raise HrpError('Сотрудник уволен — отметьте его как бывшего сотрудника', code='HRP_BAD_EMPLOYEE',
                               fields={'employee_id': 'Уволен'})
            # Один человек — одно место: уже закрыл FTE в этой задаче (любой её заявки) или в другой действующей заявке —
            # второе закрытие задвоило бы факт задачи.
            if queries.employee_closes_active(cursor, request.get('plan_id'), employee_id):
                raise HrpError('Этот сотрудник уже закрыл место в этой или другой действующей заявке', code='HRP_DUPLICATE',
                               status=409, fields={'employee_id': 'Уже закрыл место'})
            fte_id = queries.take_open_fte(cursor, request_id, employee_id, now)
            if not fte_id:
                raise HrpError('Свободных штатных единиц у заявки нет', code='HRP_NO_OPEN_FTE', status=409)
            plan_id = request.get('plan_id')
            queries.add_internal_closure(cursor, request_id, plan_id, fte_id, variant, employee_id, comment, actor_id, now)
            queries.update_request(cursor, request_id, {'updated_at': now})
            queries.add_event(cursor, request_id, 'internal_closed', actor_id, actor_name, now, comment=comment,
                              payload={'variant': variant, 'employee_id': employee_id, 'employee_name': person['name'],
                                       'fte_id': fte_id})
            if plan_row and not plan_row.get('carried_to') and \
                    (plan_row.get('status') or rules.M_OPEN) in rules.ACTIVE_MONTHLY_STATUSES:
                self._settle_one(cursor, plan_id, now)
            request = queries.get_request(cursor, request_id)
            return self._card(cursor, ctx, request, self._current_approver(cursor, request))

    def undo_internal(self, ctx, request_id, closure_id, reason):
        """Ошибочное закрытие сотрудником: HR отменяет с причиной, штатная единица снова «Открыта». Строка остаётся в
        истории (ТЗ 8.2). Закрытие прошлого месяца — уже в итогах переноса, его не трогаем."""
        reason = rules.clean_text(reason, 1000, label='Причина')
        if not reason:
            raise HrpError('Укажите причину', code='HRP_REASON_REQUIRED', fields={'reason': 'Причина обязательна'})
        now = self._now()
        actor_id, actor_name = self._actor(ctx)
        with self._cursor() as cursor:
            request, _current, _plan_row = self._lock_request_with_plan(cursor, ctx, request_id)
            if not access.can_undo_internal(ctx, request):
                raise HrpError('Отменить закрытие может HR, пока заявка в работе', code='HRP_CANNOT_UNDO', status=409)
            closure = queries.internal_closure(cursor, closure_id, for_update=True)
            if not closure or int(closure['request_id']) != int(request_id) or closure.get('cancelled_at'):
                raise HrpError('Закрытие не найдено', code='HRP_NOT_FOUND', status=404)
            if closure.get('plan_id') != request.get('plan_id'):
                raise HrpError('Это закрытие прошлого месяца — оно уже в итогах', code='HRP_CANNOT_UNDO', status=409)
            queries.cancel_internal_closure(cursor, closure_id, actor_id, reason, now)
            if closure.get('fte_id'):
                queries.free_fte(cursor, closure['fte_id'], closure['employee_user_id'], now)
            names = queries.user_names(cursor, [closure['employee_user_id']])
            queries.update_request(cursor, request_id, {'updated_at': now})
            queries.add_event(cursor, request_id, 'internal_undone', actor_id, actor_name, now, comment=reason,
                              payload={'variant': closure['variant'], 'employee_id': closure['employee_user_id'],
                                       'employee_name': names.get(int(closure['employee_user_id']))})
            request = queries.get_request(cursor, request_id)
            return self._card(cursor, ctx, request, self._current_approver(cursor, request))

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
            # Решавший видит заявку и после: возврат снимает его с шага, отказ закрывает заявку.
            participants = _with_participant(request, actor_id)
            if decision == rules.DECISION_APPROVE:
                step_approvers = dict(request.get('step_approvers') or {})
                step_approvers[step] = actor_id
                approvers = self._approver_map(cursor, request)
                approvers[step] = actor_id
                nxt = rules.next_step(request, step, approvers=approvers)
                queries.add_event(cursor, request_id, 'step_approved', actor_id, actor_name, now, comment=comment,
                                  payload={'step': step})
                fields = {'step_approvers': step_approvers, 'approval_step': nxt, 'updated_at': now,
                          'participant_ids': participants, 'step_at': now, 'step_notified_at': None}
                queries.update_request(cursor, request_id, fields)
                merged = dict(request, **fields)
                if nxt:
                    self._notify_step(cursor, merged, approvers, now)
                else:
                    self._finish_approval(cursor, ctx, merged, now)
            elif decision == rules.DECISION_RETURN:
                # Возврат на доработку: новый круг — все шаги заново (ТЗ раздел 4: «На согласовании → Черновик»).
                fields = {'status': rules.R_DRAFT, 'approval_step': None, 'step_approvers': {}, 'updated_at': now,
                          'monitoring_done_at': None, 'participant_ids': participants,
                          'returned_at': now, 'returned_by': actor_id, 'returned_comment': comment}
                queries.update_request(cursor, request_id, fields)
                queries.add_event(cursor, request_id, 'request_returned', actor_id, actor_name, now, comment=comment,
                                  payload={'step': step})
                self._push(cursor, author_side, 'hrp_returned', 'Заявка возвращена: %s' % title, _short(comment, 180),
                             request_id, now, tone='warning', dedupe_key='hrp:%s:returned:%s' % (request_id, now.isoformat()))
            else:
                fields = {'status': rules.R_CANCELLED, 'approval_step': None, 'cancelled_at': now, 'cancelled_by': actor_id,
                          'cancel_reason': comment, 'cancelled_from': step, 'updated_at': now,
                          'participant_ids': participants}
                queries.update_request(cursor, request_id, fields)
                queries.add_event(cursor, request_id, 'request_rejected', actor_id, actor_name, now, comment=comment,
                                  payload={'step': step})
                self._push(cursor, author_side, 'hrp_rejected', 'Заявка отклонена: %s' % title, _short(comment, 180),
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
        # Согласовали позже месяца SLA — задача текущего месяца: прошедший месяц уже не план, а история.
        month = max(rules.plan_month(plan_date), rules.month_start(now.date()))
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
        self._push(cursor, recipients, 'hrp_approved', 'Заявка утверждена: %s' % title,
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
            # Сколько FTE заявки уже закрыл факт найма живой задачи — считаем ДО отмены, пока заявка действующая.
            need, kept = self._coverage_in_live_plan(cursor, request)
            fields = {'status': rules.R_CANCELLED, 'approval_step': None, 'cancelled_at': now, 'cancelled_by': actor_id,
                      'cancel_reason': reason, 'cancelled_from': stopped_at, 'updated_at': now}
            queries.update_request(cursor, request_id, fields)
            removed = queries.cancel_plan_items(cursor, request_id, now, keep=kept)
            if kept:
                # Вышедшие люди остаются на своих штатных единицах; гаснут только незанятые.
                queries.occupy_fte(cursor, request_id, int(request.get('fte_count') or 0) - need + kept, now)
            closed_fte = queries.set_fte_status_for_request(cursor, request_id, rules.FTE_CLOSED, now,
                                                            only_statuses=(rules.FTE_PLANNED, rules.FTE_OPEN))
            queries.add_event(cursor, request_id, 'request_cancelled', actor_id, actor_name, now, comment=reason,
                              payload={'from': stopped_at, 'plan_items': removed, 'fte_closed': closed_fte,
                                       'fte_kept': kept})
            recipients = [request.get('created_by'), request.get('manager_id')] + list(request.get('observer_ids') or [])
            recipients = [user_id for user_id in recipients if user_id and int(user_id) != int(actor_id)]
            if request['status'] != rules.R_DRAFT:
                self._push(cursor, recipients, 'hrp_cancelled', 'Заявка отменена: %s' % request_title(request),
                             _short(reason, 180), request_id, now, tone='warning',
                             dedupe_key='hrp:%s:cancelled' % request_id)
            request = queries.get_request(cursor, request_id)
            return self._card(cursor, ctx, request, None)

    def _coverage_in_live_plan(self, cursor, request):
        """(FTE заявки в живой задаче, сколько из них закрыл факт найма) — для отмены действующей заявки."""
        plan_id = request.get('plan_id')
        if not plan_id or request.get('status') not in (rules.R_APPROVED, rules.R_IN_WORK):
            return 0.0, 0.0
        row = queries.plan(cursor, plan_id, for_update=True)
        if not row or row.get('carried_to') or (row.get('status') or rules.M_OPEN) == rules.M_CLOSED:
            return 0.0, 0.0
        fact = queries.plan_fact(cursor, row)
        _requests, need, covered = self._allocation(cursor, plan_id, fact)
        request_id = int(request['id'])
        return need.get(request_id, 0.0), covered.get(request_id, 0.0)

    # ─── Справочники: должности, сроки, маршрут ──────────────────────────────

    def positions(self, ctx):
        with self._cursor() as cursor:
            if not access.can_manage_settings(ctx):
                raise _forbidden('Справочники ведёт HR')
            rows = queries.positions(cursor)
            checklists = queries.position_checklists(cursor, [row['id'] for row in rows])
            empty = {code: [] for code in rules.CHECKLIST_EVENT_CODES}
            for row in rows:
                row['checklists'] = checklists.get(int(row['id']), empty)
            return rows

    def save_position(self, ctx, vacancy_id, data):
        if not access.can_manage_settings(ctx):
            raise _forbidden('Справочники ведёт HR')
        fields = rules.clean_position(data)
        # Шаблон портрета ведут и главы отделов («Шаблоны портретов»): форма HR, где портрет не трогали, шлёт его с
        # portrait_changed = false — сохранение не откатывает то, что глава сохранил, пока у HR было открыто окно. Сам
        # портрет форма шлёт всегда: прежний сервер без него записал бы пустой шаблон.
        if vacancy_id and isinstance(data, dict) and ('portrait' not in data or data.get('portrait_changed') is False):
            fields.pop('portrait', None)
        # Ролевой чек-лист должности (ТЗ 3.1) — если форма его прислала; иначе прежний остаётся.
        checklists = rules.clean_checklists(data.get('checklists')) if isinstance(data, dict) and 'checklists' in data else None
        now = self._now()
        with self._cursor() as cursor:
            before = None
            if vacancy_id:
                before = queries.position(cursor, vacancy_id)
                if not before:
                    raise HrpError('Должность не найдена', code='HRP_NOT_FOUND', status=404)
                queries.update_position(cursor, vacancy_id, fields, now)
            else:
                vacancy_id = queries.create_position(cursor, fields, ctx['user_id'], now)
            old_checklists = queries.position_checklists(cursor, [vacancy_id]).get(int(vacancy_id), {})
            if checklists is not None:
                queries.replace_position_checklists(cursor, vacancy_id, checklists)
            after = queries.position(cursor, vacancy_id)
            new_checklists = queries.position_checklists(cursor, [vacancy_id]).get(int(vacancy_id), {})
            after['checklists'] = new_checklists or {code: [] for code in rules.CHECKLIST_EVENT_CODES}
            # ТЗ 8.2: журнал справочника — кто, когда, было → стало.
            changes = _changes(before or {}, after, _POSITION_TRACKED)
            if queries.plain(old_checklists) != queries.plain(new_checklists):
                changes.append({'field': 'checklists', 'old': queries.plain(old_checklists),
                                'new': queries.plain(new_checklists)})
            if changes or before is None:
                queries.add_audit(cursor, 'position', vacancy_id, 'created' if before is None else 'saved',
                                  ctx['user_id'], ctx.get('name'), {'changes': changes}, now)
            return after

    # ─── Шаблоны портретов (ТЗ 3.1: ведут руководители отделов по своим должностям) ──

    @staticmethod
    def _portrait_item(row):
        return {'id': row['id'], 'name': row['name'], 'department_id': row.get('department_id'),
                'department_name': row.get('department_name'), 'staff_type': row.get('staff_type'),
                'portrait': row.get('portrait') or {}}

    def portraits(self, ctx):
        """Должности, чей шаблон портрета человек ведёт: HR — все действующие, глава отдела — своих отделов. Нелинейные —
        нет: у них портрет заполняет руководитель в самой заявке (ТЗ 3.3, «Шаблон портрета — линейный»)."""
        if not access.can_edit_portraits(ctx):
            raise _forbidden('Шаблоны портретов ведут руководители отделов и HR')
        with self._cursor() as cursor:
            rows = queries.positions(cursor, active_only=True,
                                     department_ids=None if access.is_hr(ctx) else sorted(access.headed_ids(ctx)))
        return [self._portrait_item(row) for row in rows
                if row.get('staff_type') != rules.STAFF_NONLINEAR and access.can_edit_portrait(ctx, row)]

    def save_portrait(self, ctx, vacancy_id, data):
        """Шаблон портрета должности: только портрет — условия, договор и отбор остаются за HR."""
        portrait = rules.clean_portrait((data if isinstance(data, dict) else {}).get('portrait'))
        now = self._now()
        with self._cursor() as cursor:
            before = queries.position(cursor, vacancy_id)
            if not before:
                raise HrpError('Должность не найдена', code='HRP_NOT_FOUND', status=404)
            if not access.can_edit_portrait(ctx, before):
                raise _forbidden('Шаблон портрета этой должности ведут её отдел и HR')
            queries.update_position(cursor, vacancy_id, {'portrait': portrait}, now)
            after = queries.position(cursor, vacancy_id)
            changes = _changes(before, after, ('portrait',))
            if changes:
                queries.add_audit(cursor, 'position', vacancy_id, 'portrait_saved', ctx['user_id'], ctx.get('name'),
                                  {'changes': changes}, now)
            return self._portrait_item(after)

    # ─── Справочники ТЗ 3.1: договоры, сроки и причины увольнения ────────────

    def directories(self, ctx):
        if not access.can_manage_settings(ctx):
            raise _forbidden('Справочники ведёт HR')
        with self._cursor() as cursor:
            steps = queries.offboarding_steps(cursor)
            for step in steps:
                step['offset_text'] = rules.offset_text(step['offset_days'])
            return {
                'contract_types': queries.contract_types(cursor),
                'offboarding_steps': steps,
                'dismissal_reasons': queries.dismissal_reasons(cursor),
                'departments': [{'id': row['id'], 'name': row['name']} for row in queries.departments(cursor)],
            }

    def save_contract_type(self, ctx, code, data):
        if not access.can_manage_settings(ctx):
            raise _forbidden('Справочники ведёт HR')
        now = self._now()
        with self._cursor() as cursor:
            existing = {row['code']: row for row in queries.contract_types(cursor)}
            if code and code not in existing:
                raise HrpError('Тип договора не найден', code='HRP_NOT_FOUND', status=404)
            fields = rules.clean_contract_type(data, existing_code=code)
            if not fields['code']:
                fields['code'] = 'c%d' % (len(existing) + 1)
                while fields['code'] in existing:
                    fields['code'] += '_'
            elif not code and fields['code'] in existing:
                raise HrpError('Такой код уже есть', code='HRP_CODE_TAKEN', fields={'code': 'Код занят'})
            queries.save_contract_type(cursor, fields, ctx['user_id'], now)
            before = existing.get(fields['code']) or {}
            queries.add_audit(cursor, 'contract_type', None, 'saved' if before else 'created', ctx['user_id'],
                              ctx.get('name'), {'code': fields['code'], 'changes': _changes(
                                  {'short_name': before.get('short'), 'name': before.get('name'),
                                   'is_active': before.get('is_active')}, fields, ('short_name', 'name', 'is_active'))}, now)
        return self.directories(ctx)

    def save_offboarding_step(self, ctx, step_id, data):
        if not access.can_manage_settings(ctx):
            raise _forbidden('Справочники ведёт HR')
        fields = rules.clean_offboarding_step(data)
        now = self._now()
        with self._cursor() as cursor:
            known = {row['code'] for row in queries.contract_types(cursor)}
            unknown = [code for code in fields['contract_types'] if code not in known]
            if unknown:
                raise HrpError('Неизвестный тип договора', code='HRP_BAD_CONTRACT', fields={'contract_types': 'Нет в справочнике'})
            before = queries.offboarding_step(cursor, step_id) if step_id else None
            if step_id and not before:
                raise HrpError('Шаг не найден', code='HRP_NOT_FOUND', status=404)
            if before:
                # Договоры шага — множество: порядок в базе не «изменение» для неизменяемого журнала.
                before = dict(before, contract_types=sorted(before.get('contract_types') or []))
            saved_id = queries.save_offboarding_step(cursor, step_id, fields, ctx['user_id'], now)
            queries.add_audit(cursor, 'offboarding_step', saved_id, 'saved' if before else 'created', ctx['user_id'],
                              ctx.get('name'), {'changes': _changes(before or {}, fields, tuple(fields))}, now)
        return self.directories(ctx)

    def save_dismissal_reason(self, ctx, reason_id, data):
        if not access.can_manage_settings(ctx):
            raise _forbidden('Справочники ведёт HR')
        fields = rules.clean_dismissal_reason(data)
        now = self._now()
        with self._cursor() as cursor:
            before = queries.dismissal_reason(cursor, reason_id) if reason_id else None
            if reason_id and not before:
                raise HrpError('Причина не найдена', code='HRP_NOT_FOUND', status=404)
            saved_id = queries.save_dismissal_reason(cursor, reason_id, fields, ctx['user_id'], now)
            queries.add_audit(cursor, 'dismissal_reason', saved_id, 'saved' if before else 'created', ctx['user_id'],
                              ctx.get('name'), {'changes': _changes(before or {}, fields, tuple(fields))}, now)
        return self.directories(ctx)

    def settings(self, ctx):
        with self._cursor() as cursor:
            if not access.can_manage_settings(ctx):
                raise _forbidden('Справочники ведёт HR')
            settings = queries.load_settings(cursor)
            route_map = queries.routes(cursor)
            names = queries.user_names(cursor, list(route_map.values()) + [settings.get('default_approver_id'),
                                                                          settings.get('individual_approver_id'),
                                                                          settings.get('monitoring_hr_id')])
            departments = queries.departments(cursor)
            return {
                'settings': settings,
                'default_approver_name': names.get(settings.get('default_approver_id') or 0),
                'individual_approver_name': names.get(settings.get('individual_approver_id') or 0),
                'monitoring_hr_name': names.get(settings.get('monitoring_hr_id') or 0),
                'hr_people': queries.hr_people(cursor),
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
            settings_before = queries.load_settings(cursor)
            routes_before = queries.routes(cursor)
            if 'sla_days' in data:
                queries.save_setting(cursor, 'sla_days', rules.clean_sla_days(data.get('sla_days')), ctx['user_id'], now)
            if 'monitoring_days' in data:
                days = rules.clean_int(data.get('monitoring_days'), label='Срок мониторинга, дней', required=True,
                                       maximum=60)
                queries.save_setting(cursor, 'monitoring_days', days, ctx['user_id'], now)
            if 'approval_days' in data:
                days = rules.clean_int(data.get('approval_days'), label='Решение согласующего, дней', required=True,
                                       maximum=rules.MAX_APPROVAL_DAYS)
                queries.save_setting(cursor, 'approval_days', days, ctx['user_id'], now)
            if 'monitoring_hr_id' in data:
                # Пусто — ответственным за мониторинг система ставит HRD (ТЗ 3.3). Проверяем только новый выбор: прежний
                # ответственный мог уйти из HR — сохранение сроков и маршрута из-за него не должно падать (система его и так
                # пропускает: _monitoring_responsible берёт только работающих в HR).
                user_id = rules.clean_int(data.get('monitoring_hr_id'), label='Ответственный за мониторинг ЗП')
                if user_id != settings_before.get('monitoring_hr_id'):
                    if user_id and user_id not in queries.hr_user_ids(cursor):
                        raise HrpError('Ответственным за мониторинг ЗП может быть только сотрудник HR',
                                       code='HRP_BAD_RESPONSIBLE', fields={'monitoring_hr_id': 'Выберите сотрудника HR'})
                    queries.save_setting(cursor, 'monitoring_hr_id', user_id, ctx['user_id'], now)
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
            self._audit_settings(cursor, ctx, settings_before, routes_before, now)
        return self.settings(ctx)

    def _audit_settings(self, cursor, ctx, settings_before, routes_before, now):
        """Журнал справочника (ТЗ 8.2) и колокол новому согласующему: заявка, которая уже ждёт решения на шаге,
        после смены маршрута ждёт другого человека — он должен об этом узнать."""
        settings_after = queries.load_settings(cursor)
        routes_after = queries.routes(cursor)
        for key in queries.SETTING_KEYS:
            if queries.plain(settings_before.get(key)) != queries.plain(settings_after.get(key)):
                queries.add_audit(cursor, 'setting', None, key, ctx['user_id'], ctx.get('name'),
                                  {'old': settings_before.get(key), 'new': settings_after.get(key)}, now)
        for department_id in sorted(set(routes_before) | set(routes_after)):
            if routes_before.get(department_id) != routes_after.get(department_id):
                queries.add_audit(cursor, 'route', department_id, 'approver', ctx['user_id'], ctx.get('name'),
                                  {'old': routes_before.get(department_id), 'new': routes_after.get(department_id)}, now)
        for request in queries.pending_approvals(cursor):
            step = request['approval_step']
            old = queries.approver_for(settings_before, routes_before, request, step)
            new = queries.approver_for(settings_after, routes_after, request, step)
            if not new or old == new:
                continue
            # Новый согласующий только что получил заявку: срок решения считается от сегодня.
            queries.update_request(cursor, request['id'], {'step_at': now, 'step_notified_at': None})
            queries.add_event(cursor, request['id'], 'approver_changed', ctx['user_id'], ctx.get('name'), now,
                              payload={'step': step, 'from': old, 'to': new})
            self._notify_step(cursor, request, {step: new}, now)

    # ─── Месячная задача (план найма) ────────────────────────────────────────

    def plan_card(self, ctx, plan_id):
        with self._cursor() as cursor:
            row = queries.plan(cursor, plan_id)
            if not row:
                raise HrpError('План не найден', code='HRP_NOT_FOUND', status=404)
            # Задачу открывают HR, её рекрутер и тот, кому поручена её подзадача (ФТ-8).
            if not (access.is_hr(ctx) or (row.get('recruiter_id') and int(row['recruiter_id']) == int(ctx['user_id']))
                    or queries.is_plan_subtask_assignee(cursor, plan_id, ctx['user_id'])):
                raise _forbidden()
            subtasks = self._subtasks_view(cursor, ctx, row)
            manage_subtasks = access.can_manage_subtasks(ctx, row)
            items = queries.plan_items(cursor, [row['id']]).get(row['id'], [])
            fact = queries.plan_fact(cursor, row)
            numbers = rules.monthly_numbers(items, fact)
            status = row['status'] or rules.M_OPEN
            moves = [target for target in rules.MONTHLY_STATUSES
                     if target != status and access.can_move_plan(ctx, row, target)]
            return dict(row, status=status, items=items, fact=fact, structure=numbers['structure'],
                        internal_closed=sum(queries.internal_closures_by_request(cursor, row['id']).values()),
                        remainder=max(float(row['plan_fte'] or 0) - fact, 0),
                        overdue=rules.monthly_overdue(dict(row, status=status), self._now().date())
                        and float(row['plan_fte'] or 0) > fact,
                        requests=queries.plan_requests(cursor, row['id']), moves=moves,
                        subtasks=subtasks, can_manage_subtasks=manage_subtasks and status not in (rules.M_CLOSED,
                                                                                                  rules.M_CANCELLED),
                        subtask_people=queries.subtask_people(cursor, row.get('recruiter_id')) if manage_subtasks else [])

    def move_plan(self, ctx, plan_id, target, reason=None):
        """Статус месячной задачи: рекрутер ведёт подбор, HR приостанавливает и отменяет с причиной."""
        if target not in rules.MONTHLY_STATUSES:
            raise HrpError('Неизвестный статус', code='HRP_BAD_STATUS')
        reason = rules.clean_text(reason, 1000, label='Причина')
        now = self._now()
        with self._cursor() as cursor:
            queries.lock_plan_requests(cursor, plan_id)
            row = queries.plan(cursor, plan_id, for_update=True)
            if not row:
                raise HrpError('План не найден', code='HRP_NOT_FOUND', status=404)
            row['status'] = row['status'] or rules.M_OPEN
            if not access.can_move_plan(ctx, row, target):
                raise HrpError('Такой переход задачи вам не доступен', code='HRP_BAD_MOVE', status=409)
            if target in (rules.M_PAUSED, rules.M_CANCELLED) and not reason:
                raise HrpError('Укажите причину', code='HRP_REASON_REQUIRED', fields={'reason': 'Причина обязательна'})
            queries.set_plan_status(cursor, plan_id, target, reason, ctx['user_id'], now)
            for request in queries.plan_requests(cursor, plan_id, active_only=True):
                queries.add_event(cursor, request['id'], 'monthly_status', ctx['user_id'], ctx.get('name'), now,
                                  comment=reason, payload={'plan_id': plan_id, 'from': row['status'], 'to': target})
            if target in rules.ACTIVE_MONTHLY_STATUSES:
                # Возобновили задачу с рекрутером — её утверждённые заявки «В работе» (как при назначении).
                self._promote(cursor, dict(row, status=target), ctx['user_id'], ctx.get('name'), now)
        return self.plan_card(ctx, plan_id)

    # ─── Подзадачи месячной задачи (ФТ-8) ────────────────────────────────────

    @staticmethod
    def _plan_title(row):
        return ' · '.join(part for part in (row.get('vacancy_name'), row.get('department_name')) if part) or 'План найма'

    @staticmethod
    def _plan_request_id(cursor, plan_id):
        """Куда ведёт колокол о подзадаче: действующая заявка задачи (у ручной задачи заявок нет — в раздел)."""
        requests = queries.plan_requests(cursor, plan_id, active_only=True)
        return requests[0]['id'] if requests else None

    def _subtasks_view(self, cursor, ctx, row):
        today = self._now().date()
        items = queries.plan_subtasks(cursor, row['id'])
        for item in items:
            item['kind_label'] = rules.SUBTASK_KIND_LABELS.get(item['kind'], item['kind'])
            item['overdue'] = bool(item['status'] == rules.SUB_OPEN and item.get('due_date') and item['due_date'] < today)
            item['can_toggle'] = item['status'] != rules.SUB_CANCELLED and access.can_toggle_subtask(ctx, row, item)
        return items

    def _check_assignee(self, cursor, row, user_id, actor_id):
        if user_id and int(user_id) != int(actor_id) and \
                int(user_id) not in {person['id'] for person in queries.subtask_people(cursor, row.get('recruiter_id'))}:
            raise HrpError('Поручить подзадачу можно рекрутеру задачи или сотруднику HR', code='HRP_BAD_ASSIGNEE',
                           fields={'assignee_id': 'Выберите рекрутера задачи или HR'})

    def _notify_subtask(self, cursor, row, subtask_id, title, due, assignee_id, actor_id, now):
        if not assignee_id or int(assignee_id) == int(actor_id):
            return
        body = self._plan_title(row) + (' · до %s' % due.strftime('%d.%m.%Y') if due else '')
        self._push(cursor, [assignee_id], 'hrp_subtask', 'Подзадача: %s' % title, body,
                   self._plan_request_id(cursor, row['id']), now,
                   dedupe_key='hrp:subtask:%s:to:%s:%s' % (subtask_id, assignee_id, now.isoformat()))

    def add_subtask(self, ctx, plan_id, data):
        """ФТ-8: подзадача месячной задачи — поиск, собеседования, оффер или своя. Срок по умолчанию — срок задачи,
        исполнитель — рекрутер задачи; поручили другому — ему колокол."""
        now = self._now()
        today = now.date()
        with self._cursor() as cursor:
            row = queries.plan(cursor, plan_id, for_update=True)
            if not row:
                raise HrpError('План не найден', code='HRP_NOT_FOUND', status=404)
            if not access.can_manage_subtasks(ctx, row):
                raise _forbidden('Подзадачи ведут рекрутер задачи и HR')
            if (row.get('status') or rules.M_OPEN) in (rules.M_CLOSED, rules.M_CANCELLED):
                raise HrpError('Задача закрыта — подзадачи в неё не добавить', code='HRP_PLAN_CLOSED', status=409)
            if queries.count_subtasks(cursor, plan_id) >= rules.MAX_SUBTASKS:
                raise HrpError('Подзадач у задачи — не больше %d' % rules.MAX_SUBTASKS, code='HRP_TOO_MANY')
            planned = row.get('planned_date')
            fields = rules.clean_subtask(data, today=today, default_due=planned if planned and planned >= today else None)
            fields['assignee_id'] = fields.get('assignee_id') or row.get('recruiter_id') or ctx['user_id']
            self._check_assignee(cursor, row, fields['assignee_id'], ctx['user_id'])
            subtask_id = queries.add_subtask(cursor, plan_id, fields, ctx['user_id'], now)
            queries.add_audit(cursor, 'plan_subtask', subtask_id, 'created', ctx['user_id'], ctx.get('name'),
                              {'plan_id': plan_id, 'title': fields['title'], 'assignee_id': fields['assignee_id'],
                               'due_date': fields['due_date']}, now)
            self._notify_subtask(cursor, row, subtask_id, fields['title'], fields['due_date'], fields['assignee_id'],
                                 ctx['user_id'], now)
        return self.plan_card(ctx, plan_id)

    def update_subtask(self, ctx, plan_id, subtask_id, data):
        """Отметить выполненной или вернуть (исполнитель, рекрутер, HR), отменить, сменить срок, исполнителя или название
        (рекрутер, HR). Каждое изменение — в журнал справочников (ТЗ 8.2: создание и закрытие подзадач)."""
        data = data if isinstance(data, dict) else {}
        now = self._now()
        today = now.date()
        with self._cursor() as cursor:
            row = queries.plan(cursor, plan_id)
            subtask = queries.plan_subtask(cursor, subtask_id, for_update=True)
            if not row or not subtask or int(subtask['plan_id']) != int(plan_id):
                raise HrpError('Подзадача не найдена', code='HRP_NOT_FOUND', status=404)
            manage = access.can_manage_subtasks(ctx, row)
            fields = {}
            if 'status' in data:
                status = rules.clean_choice(data.get('status'), rules.SUBTASK_STATUSES, label='Статус')
                allowed = manage if status == rules.SUB_CANCELLED else access.can_toggle_subtask(ctx, row, subtask)
                if not status or not allowed:
                    raise _forbidden('Отметить подзадачу может её исполнитель, рекрутер задачи или HR')
                if subtask['status'] == rules.SUB_CANCELLED and status != rules.SUB_CANCELLED:
                    raise HrpError('Подзадача отменена', code='HRP_SUBTASK_CANCELLED', status=409)
                if status != subtask['status']:
                    fields.update({'status': status, 'done_at': now if status == rules.SUB_DONE else None,
                                   'done_by': ctx['user_id'] if status == rules.SUB_DONE else None})
            edits = [key for key in ('title', 'due_date', 'assignee_id') if key in data]
            if edits:
                if not manage:
                    raise _forbidden('Срок и исполнителя подзадачи меняют рекрутер задачи и HR')
                if subtask['status'] != rules.SUB_OPEN:
                    raise HrpError('Править можно открытую подзадачу', code='HRP_SUBTASK_CLOSED', status=409)
            if 'title' in data:
                fields['title'] = rules.clean_text(data.get('title'), 200, label='Название', required=True)
            if 'due_date' in data:
                due = rules.clean_date(data.get('due_date'), label='срок подзадачи')
                if due != subtask.get('due_date'):
                    if due and due < today:
                        raise HrpError('Срок подзадачи уже прошёл', code='HRP_BAD_DATE',
                                       fields={'due_date': 'Не раньше сегодня'})
                    fields.update({'due_date': due, 'overdue_notified_at': None})
            if 'assignee_id' in data:
                assignee = rules.clean_int(data.get('assignee_id'), label='Исполнитель', required=True)
                if assignee != subtask.get('assignee_id'):
                    self._check_assignee(cursor, row, assignee, ctx['user_id'])
                    fields.update({'assignee_id': assignee, 'overdue_notified_at': None})
            if fields:
                fields['updated_at'] = now
                queries.update_subtask(cursor, subtask_id, fields)
                changes = _changes(subtask, dict(subtask, **fields), ('title', 'due_date', 'assignee_id', 'status'))
                kind = {rules.SUB_DONE: 'done', rules.SUB_OPEN: 'reopened', rules.SUB_CANCELLED: 'cancelled'}.get(
                    fields.get('status'), 'saved')
                queries.add_audit(cursor, 'plan_subtask', subtask_id, kind, ctx['user_id'], ctx.get('name'),
                                  {'plan_id': plan_id, 'changes': changes}, now)
                if 'assignee_id' in fields:
                    self._notify_subtask(cursor, row, subtask_id, fields.get('title') or subtask['title'],
                                         fields.get('due_date', subtask.get('due_date')), fields['assignee_id'],
                                         ctx['user_id'], now)
        return self.plan_card(ctx, plan_id)

    def _subtasks_overdue(self, today, now):
        """ТЗ 6: просрочка подзадачи — колокол и Telegram её исполнителю, один раз на срок (новый срок снимает отметку).
        Подзадачи закрытой или отменённой задачи не тревожат."""
        outbox = []
        with self._cursor() as cursor:
            subtask_ids = queries.subtasks_overdue(cursor, today)
        for subtask_id in subtask_ids:
            try:
                with self._cursor() as cursor:
                    subtask = queries.plan_subtask(cursor, subtask_id, for_update=True)
                    if not subtask or subtask['status'] != rules.SUB_OPEN or subtask.get('overdue_notified_at'):
                        continue
                    # Срок могли перенести, пока шёл прогон, — о новом сроке рано.
                    if not subtask.get('due_date') or subtask['due_date'] >= today:
                        continue
                    queries.update_subtask(cursor, subtask_id, {'overdue_notified_at': now})
                    row = queries.plan(cursor, subtask['plan_id'])
                    if not row or (row.get('status') or rules.M_OPEN) in (rules.M_CLOSED, rules.M_CANCELLED):
                        continue
                    recipients = self._reachable(cursor, [subtask['assignee_id']])
                    request_id = self._plan_request_id(cursor, row['id'])
                    title = self._plan_title(row)
                    body = '«%s» — срок был %s' % (subtask['title'], subtask['due_date'].strftime('%d.%m.%Y'))
                    queries.push(cursor, recipients, 'hrp_subtask_overdue', 'Просрочена подзадача: %s' % title, body,
                                 request_id, now, tone='warning',
                                 dedupe_key='hrp:subtask:%s:overdue:%s' % (subtask_id, subtask['due_date'].isoformat()))
                    outbox.append((queries.telegram_chats(cursor, recipients),
                                   '<b>Просрочена подзадача найма</b>\n%s\n%s' % (_html(title), _html(body)),
                                   self._link(request_id) if request_id else None))
            except Exception:  # noqa: BLE001
                log.exception('HR-процесс: просрочка подзадачи %s не обработана', subtask_id)
        return outbox

    def on_recruiter_set(self, cursor, plan_id, actor_id, actor_name, now, previous_recruiter_id=None):
        """HR назначил рекрутера на месячную задачу (настройки воронки): смена — в журнал каждой действующей
        заявки задачи, утверждённые — «В работе» (раздел 4: «Утверждена → В работе: привязана к месячной
        задаче, назначен рекрутер»)."""
        row = queries.plan(cursor, plan_id)
        if not row or not row.get('recruiter_id'):
            return 0
        if previous_recruiter_id and int(previous_recruiter_id) != int(row['recruiter_id']):
            # ФТ-8: исполнитель подзадач — рекрутер задачи; прежний её больше не откроет, его открытые шаги — новому.
            queries.reassign_open_subtasks(cursor, plan_id, previous_recruiter_id, row['recruiter_id'], now)
        if int(previous_recruiter_id or 0) != int(row['recruiter_id']):
            for request in queries.plan_requests(cursor, plan_id, active_only=True):
                queries.add_event(cursor, request['id'], 'recruiter_set', actor_id, actor_name, now,
                                  payload={'plan_id': plan_id, 'recruiter_id': row['recruiter_id'],
                                           'recruiter_name': row.get('recruiter_name'),
                                           'previous_id': previous_recruiter_id})
        return self._promote(cursor, row, actor_id, actor_name, now)

    def _promote(self, cursor, row, actor_id, actor_name, now):
        plan_id = row['id']
        if not row.get('recruiter_id') or (row.get('status') or rules.M_OPEN) not in rules.ACTIVE_MONTHLY_STATUSES:
            return 0
        moved = 0
        for request_id in queries.approved_requests_of_plan(cursor, plan_id):
            queries.update_request(cursor, request_id, {'status': rules.R_IN_WORK, 'in_work_at': now, 'updated_at': now})
            queries.add_event(cursor, request_id, 'request_in_work', actor_id, actor_name, now,
                              payload={'recruiter_id': row['recruiter_id'], 'plan_id': plan_id})
            moved += 1
        if row['recruiter_id'] != actor_id:
            # Ссылка колокола — на действующую заявку задачи, не на отменённую или закрытую.
            requests = queries.plan_requests(cursor, plan_id, active_only=True)
            if requests:
                self._push(cursor, [row['recruiter_id']], 'hrp_recruiter', 'Вам месячная задача: %s' % ' · '.join(
                    part for part in (row.get('vacancy_name'), row.get('department_name')) if part),
                    'План %s FTE до %s' % (_fte_text(row['plan_fte']), row['planned_date'].strftime('%d.%m.%Y')
                                           if row.get('planned_date') else '—'),
                    requests[0]['id'], now, dedupe_key='hrp:plan:%s:recruiter:%s' % (plan_id, row['recruiter_id']))
        return moved

    def plan_guard(self, cursor, plan_id, body):
        """Правка плана руками (настройки воронки) не ломает план из заявок: у такой задачи ключ, FTE и срок
        считаются по заявкам (утверждение, отмена, перенос), руками там меняют только рекрутера и комментарий.
        Удалить нельзя задачу, у которой хоть когда-то были заявки: пропала бы их история."""
        if body is None:
            if queries.plan_has_items(cursor, plan_id):
                raise HrpError('В плане есть заявки на найм — удалить его нельзя. Отмените задачу статусом «Отменена»',
                               code='HRP_PLAN_HAS_REQUESTS', status=409)
            return
        row = queries.plan(cursor, plan_id)
        if not row:
            return
        items = queries.plan_items(cursor, [plan_id]).get(int(plan_id), [])
        if not items:
            # Ручная задача: сменили должность или отдел — на новый ключ не должна лечь вторая задача к заявкам.
            if 'vacancy_id' in body or 'department_id' in body:
                self.plan_add_guard(cursor, row['month'], body.get('vacancy_id', row.get('vacancy_id')),
                                    body.get('department_id', row.get('department_id')), except_id=plan_id)
            return
        for key in ('vacancy_id', 'department_id'):
            if key in body and str(row.get(key) or '') != str(body.get(key) or ''):
                raise HrpError('План собран из заявок: должность и отдел у него не меняются',
                               code='HRP_PLAN_KEY_LOCKED', status=409)
        if 'plan_fte' in body and _number(body.get('plan_fte')) != _number(row.get('plan_fte')):
            # ТЗ 3.4: план задачи — сумма FTE её заявок. Поднять руками нельзя; опустить до суммы заявок можно —
            # так снимается ручная добавка старой задачи, к которой пришли заявки.
            value = _number(body.get('plan_fte'))
            if value is None or value > (_number(row.get('plan_fte')) or 0):
                raise HrpError('План собран из заявок: FTE считаются по заявкам — меняйте заявки',
                               code='HRP_PLAN_FTE_LOCKED', status=409)
            total = queries.request_items_fte(cursor, plan_id)
            if value < total:
                raise HrpError('План не может быть меньше суммы заявок (%s FTE)' % _fte_text(total),
                               code='HRP_PLAN_BELOW_REQUESTS', status=409)
        if 'planned_date' in body and str(body.get('planned_date') or '')[:10] != (
                row['planned_date'].isoformat() if row.get('planned_date') else ''):
            raise HrpError('План собран из заявок: срок — самая ранняя дата его заявок',
                           code='HRP_PLAN_DATE_LOCKED', status=409)

    @staticmethod
    def lock_plan(cursor, plan_id):
        """Правка задачи в настройках воронки берёт замки в том же порядке, что решение по заявке: заявки, потом задача."""
        queries.lock_plan_requests(cursor, plan_id)

    def plan_add_guard(self, cursor, month, vacancy_id, department_id, except_id=None):
        """Руками задачу на ключ задачи из заявок не заводят: факт найма у двух задач был бы общий (ТЗ 3.4: на
        «должность + отдел + месяц» — одна месячная задача). Ручные задачи без заявок — как раньше."""
        if not vacancy_id or not department_id:
            return
        existing = queries.live_request_plan(cursor, month, vacancy_id, department_id)
        if existing and int(existing) != int(except_id or 0):
            raise HrpError('На этот месяц по должности и отделу уже есть задача из заявок — измените её',
                           code='HRP_PLAN_EXISTS', status=409)

    # ─── Фоновые задачи ──────────────────────────────────────────────────────

    def carry_over(self, now=None):
        """ФТ-7 (А-3): незакрытые FTE месячных задач прошлых месяцев переносятся в задачу следующего месяца
        с пометкой «Перенос» — каждая заявка своим остатком; закрытые фактом заявки закрываются. Идемпотентно:
        задача, у которой остаток уже перенесён, второй раз не берётся (carried_to). Затем — сверка живых
        задач с фактом (settle_plans)."""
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
                    self.settle_plans(now)
                    return carried
        moved = [item for item in carried if item.get('fte')]
        if moved:
            with self._cursor() as cursor:
                hrd = queries.hrd_user_id(cursor)
                if hrd:
                    total = sum(item['fte'] for item in moved)
                    self._push(cursor, [hrd], 'hrp_carry', 'Перенос найма: %s задач, %s FTE' % (len(moved), _fte_text(total)),
                                 'Незакрытые FTE перенесены в следующий месяц', moved[0].get('request_id'), now,
                                 dedupe_key='hrp:carry:%s' % current.isoformat())
        self.settle_plans(now)
        return carried

    def settle_plans(self, now=None):
        """Каждую ночь: заявка, чьи FTE закрыты фактом найма задачи (по очереди плановой даты), — «Закрыта», её
        штатные единицы — «Занята»; задача, план которой закрыт фактом целиком, — «Закрыта», не ждёт конца месяца."""
        now = now or self._now()
        with self._cursor() as cursor:
            plan_ids = queries.active_request_plans(cursor)
        closed = 0
        for plan_id in plan_ids:
            try:
                with self._cursor() as cursor:
                    closed += self._settle_one(cursor, plan_id, now)
            except Exception:  # noqa: BLE001
                log.exception('HR-процесс: сверка плана %s с фактом не удалась', plan_id)
        return closed

    @staticmethod
    def _allocation(cursor, plan_id, fact):
        """Заявки задачи, их FTE в задаче и сколько из них закрыл факт. Закрытые (и отменённые после найма) заявки
        свой найм уже получили — их строки забирают факт первыми; действующие делят остаток: раньше срок — раньше
        закрывается. Иначе один вышедший человек закрыл бы и старую заявку, и новую с более ранним сроком."""
        requests = queries.plan_requests(cursor, plan_id)
        per_request, _loose = queries.request_plan_items(cursor, plan_id)
        need = {int(request['id']): per_request.get(int(request['id']), 0.0) for request in requests}
        # ФТ-47: FTE, закрытые сотрудником, — факт именно своей заявки; найм из воронки делят остальные потребности.
        internal = queries.internal_closures_by_request(cursor, plan_id)
        own = {request_id: min(value, float(internal.get(request_id, 0))) for request_id, value in need.items()}
        hires = max(float(fact or 0) - sum(internal.values()), 0.0)
        active = (rules.R_APPROVED, rules.R_IN_WORK)
        order = sorted(requests, key=lambda request: request['status'] in active)   # устойчиво: срок внутри групп
        rest = rules.allocate_fact([(int(request['id']), need[int(request['id'])] - own[int(request['id'])])
                                    for request in order], hires)
        covered = {request_id: own[request_id] + rest.get(request_id, 0.0) for request_id in need}
        return requests, need, covered

    def _settle_one(self, cursor, plan_id, now):
        queries.lock_plan_requests(cursor, plan_id)
        row = queries.plan(cursor, plan_id, for_update=True)
        if not row or row.get('carried_to') or (row.get('status') or rules.M_OPEN) not in rules.ACTIVE_MONTHLY_STATUSES:
            return 0
        fact = queries.plan_fact(cursor, row)
        if fact <= 0:
            return 0
        requests, need, covered = self._allocation(cursor, plan_id, fact)
        closed = 0
        for request in requests:
            if request['status'] not in (rules.R_APPROVED, rules.R_IN_WORK):
                continue
            request_id = int(request['id'])
            left = need[request_id] - covered.get(request_id, 0.0)
            queries.occupy_fte(cursor, request_id, int(request.get('fte_count') or 0) - left, now)
            if need[request_id] > 0 and left <= 0:
                self._close_request(cursor, request, plan_id, fact, now)
                closed += 1
        if fact >= float(row['plan_fte'] or 0):
            queries.set_plan_status(cursor, plan_id, rules.M_CLOSED, 'План выполнен', None, now)
        return closed

    def _close_request(self, cursor, request, plan_id, fact, now):
        """Заявка закрыта фактом найма: все её FTE заняты, заявителю и наблюдателям — колокол."""
        queries.update_request(cursor, request['id'], {'status': rules.R_CLOSED, 'closed_at': now, 'updated_at': now})
        queries.occupy_fte(cursor, request['id'], int(request.get('fte_count') or 0), now)
        queries.add_event(cursor, request['id'], 'request_closed', None, 'Система', now,
                          payload={'plan_id': plan_id, 'fact': fact})
        recipients = [request.get('created_by'), request.get('manager_id')] + list(request.get('observer_ids') or [])
        self._push(cursor, recipients, 'hrp_closed', 'Заявка закрыта: %s' % request_title(request),
                   'Найм по заявке выполнен: %s FTE' % _fte_text(request.get('fte_count')), request['id'], now,
                   dedupe_key='hrp:%s:closed' % request['id'])

    def _carry_one(self, cursor, plan_id, now):
        queries.lock_plan_requests(cursor, plan_id)
        row = queries.plan(cursor, plan_id, for_update=True)
        if not row or row.get('carried_to') or (row.get('status') or rules.M_OPEN) not in rules.ACTIVE_MONTHLY_STATUSES:
            return None
        fact = queries.plan_fact(cursor, row)
        remainder = float(row['plan_fte'] or 0) - fact
        requests, need, covered = self._allocation(cursor, plan_id, fact)
        active = [request for request in requests if request['status'] in (rules.R_APPROVED, rules.R_IN_WORK)]
        if remainder <= 0:
            queries.set_plan_status(cursor, plan_id, rules.M_CLOSED, None, None, now)
            for request in active:
                self._close_request(cursor, request, plan_id, fact, now)
            return {'plan_id': plan_id, 'fte': 0}
        # Задачу возобновили спустя месяцы — остаток едет в текущий месяц: прошедшие уже подведены, их факт посчитан.
        target_month = max(rules.next_month(row['month']), rules.month_start(now.date()))
        new_plan, _created = queries.plan_for_key(cursor, target_month, row['vacancy_id'], row['department_id'], None, now)
        if row.get('recruiter_id') and not new_plan.get('recruiter_id'):
            cursor.execute("UPDATE hiring_plans SET recruiter_id = %s WHERE id = %s", (row['recruiter_id'], new_plan['id']))
        # Каждая заявка переносится своим остатком и своим сроком: закрытая фактом — закрывается, а не едет
        # в следующий месяц вместе с остальными.
        carried_requests = 0.0
        first_request = None
        for request in active:
            request_id = int(request['id'])
            left = need[request_id] - covered.get(request_id, 0.0)
            queries.occupy_fte(cursor, request_id, int(request.get('fte_count') or 0) - left, now)
            if left <= 0:
                self._close_request(cursor, request, plan_id, fact, now)
                continue
            queries.add_plan_item(cursor, new_plan['id'], request_id, rules.ITEM_CARRY, left, request.get('plan_date'),
                                  now, from_plan_id=plan_id)
            carried_requests += left
            first_request = first_request or request_id
            queries.update_request(cursor, request_id, {'plan_id': new_plan['id'], 'updated_at': now})
            queries.add_event(cursor, request_id, 'monthly_carried', None, 'Система', now,
                              payload={'from_plan_id': plan_id, 'to_plan_id': new_plan['id'], 'fte': left,
                                       'month': target_month})
        # Открытые подзадачи едут с остатком: в закрытой задаче их не поменять и о просрочке никто бы не узнал.
        queries.move_open_subtasks(cursor, plan_id, new_plan['id'], now)
        rest = remainder - carried_requests
        if rest > 0:
            # Остаток без заявки (перенос прошлых месяцев, задача руками) — одной строкой.
            queries.add_plan_item(cursor, new_plan['id'], None, rules.ITEM_CARRY, rest, row.get('planned_date'), now,
                                  from_plan_id=plan_id)
        queries.set_plan_carried(cursor, plan_id, new_plan['id'], None, now)
        return {'plan_id': plan_id, 'to_plan_id': new_plan['id'], 'fte': remainder, 'request_id': first_request}

    def sla_overdue(self, now=None):
        """А-4: просрочка SLA месячной задачи — колокол и Telegram рекрутеру и HRD (нарушение срока, ТЗ 6).
        Один раз на задачу (sla_notified_at)."""
        now = now or self._now()
        today = now.date()
        outbox = []
        with self._cursor() as cursor:
            plan_ids = queries.plans_sla_overdue(cursor, today)
        for plan_id in plan_ids:
            try:
                with self._cursor() as cursor:
                    queries.lock_plan_requests(cursor, plan_id)
                    row = queries.plan(cursor, plan_id, for_update=True)
                    if not row or row.get('sla_notified_at'):
                        continue
                    queries.mark_plan_sla_notified(cursor, plan_id, now)
                    fact = queries.plan_fact(cursor, row)
                    if float(row['plan_fte'] or 0) <= fact:
                        continue
                    requests = queries.plan_requests(cursor, plan_id, active_only=True)
                    recipients = self._reachable(cursor, [row.get('recruiter_id'), queries.hrd_user_id(cursor)])
                    title = ' · '.join(part for part in (row.get('vacancy_name'), row.get('department_name')) if part)
                    body = 'План %s FTE, закрыто %s, срок был %s' % (
                        _fte_text(row['plan_fte']), fact, row['planned_date'].strftime('%d.%m.%Y'))
                    request_id = requests[0]['id'] if requests else None
                    self._push(cursor, recipients, 'hrp_sla', 'Просрочен SLA: %s' % title, body, request_id, now,
                                 tone='warning', dedupe_key='hrp:plan:%s:sla' % plan_id)
                    for request in requests:
                        queries.add_event(cursor, request['id'], 'sla_overdue', None, 'Система', now,
                                          payload={'plan_id': plan_id, 'fact': fact})
                    outbox.append((queries.telegram_chats(cursor, recipients),
                                   '<b>Просрочен срок найма</b>\n%s\n%s' % (_html(title), _html(body)),
                                   self._link(request_id) if request_id else None))
            except Exception:  # noqa: BLE001
                log.exception('HR-процесс: просрочка SLA плана %s не обработана', plan_id)
        outbox.extend(self._monitoring_overdue(today, now))
        outbox.extend(self._approval_overdue(today, now))
        outbox.extend(self._subtasks_overdue(today, now))
        # Telegram — после коммита каждой задачи: сеть не держит соединение с базой и замок строки плана.
        return sum(self._telegram(chats, text, link) for chats, text, link in outbox)

    def _approval_overdue(self, today, now):
        """ТЗ 6: затянулось согласование — шаг согласующего ждёт дольше срока из «Настроек» (approval_days): колокол и
        Telegram согласующему шага и HRD, один раз на шаг (step_notified_at; следующий шаг, новый круг и смена
        согласующего начинают отсчёт заново)."""
        outbox = []
        with self._cursor() as cursor:
            days = int(queries.load_settings(cursor)['approval_days'])
            cutoff = datetime.combine(today - timedelta(days=days), datetime.min.time())
            request_ids = queries.approval_overdue(cursor, cutoff)
        for request_id in request_ids:
            try:
                with self._cursor() as cursor:
                    request = queries.get_request(cursor, request_id, for_update=True)
                    step = (request or {}).get('approval_step')
                    if (not request or request['status'] != rules.R_APPROVAL
                            or step not in (rules.STEP_DEPARTMENT, rules.STEP_INDIVIDUAL)
                            or request.get('step_notified_at')):
                        continue
                    approver = self._current_approver(cursor, request)
                    started = request.get('step_at') or request.get('monitoring_done_at') or request.get('submitted_at')
                    # Между выборкой и замком шаг могли утвердить — у нового шага свой отсчёт, о нём рано.
                    if not started or started >= cutoff:
                        continue
                    queries.update_request(cursor, request_id, {'step_notified_at': now})
                    recipients = self._reachable(cursor, [approver, queries.hrd_user_id(cursor)])
                    title = request_title(request)
                    body = '%s ждёт решения с %s (срок — %s дн.)' % (rules.STEP_LABELS[step], started.strftime('%d.%m.%Y'), days)
                    queries.push(cursor, recipients, 'hrp_approval_overdue', 'Затянулось согласование: %s' % title, body,
                                 request_id, now, tone='warning',
                                 dedupe_key='hrp:%s:approval_overdue:%s:%s' % (request_id, step, started.isoformat()))
                    queries.add_event(cursor, request_id, 'approval_overdue', None, 'Система', now,
                                      payload={'step': step, 'approver_id': approver, 'since': started})
                    outbox.append((queries.telegram_chats(cursor, recipients),
                                   '<b>Затянулось согласование заявки на найм</b>\n%s\n%s' % (_html(title), _html(body)),
                                   self._link(request_id)))
            except Exception:  # noqa: BLE001
                log.exception('HR-процесс: затянувшееся согласование заявки %s не обработано', request_id)
        return outbox

    def _monitoring_overdue(self, today, now):
        """ТЗ 6: просрочен срок мониторинга ЗП — колокол и Telegram ответственному HR (нет его — HR отдела) и HRD,
        один раз на круг согласования (monitoring_notified_at; новая отправка снимает отметку)."""
        outbox = []
        with self._cursor() as cursor:
            request_ids = queries.monitoring_overdue(cursor, today)
        for request_id in request_ids:
            try:
                with self._cursor() as cursor:
                    request = queries.get_request(cursor, request_id, for_update=True)
                    if (not request or request['status'] != rules.R_APPROVAL
                            or request.get('approval_step') != rules.STEP_MONITORING
                            or request.get('monitoring_notified_at')):
                        continue
                    queries.update_request(cursor, request_id, {'monitoring_notified_at': now})
                    recipients = ([request['monitoring_hr_id']] if request.get('monitoring_hr_id')
                                  else queries.hr_user_ids(cursor)) + [queries.hrd_user_id(cursor)]
                    recipients = self._reachable(cursor, recipients)
                    title = request_title(request)
                    body = 'Срок мониторинга был %s' % request['monitoring_due'].strftime('%d.%m.%Y')
                    queries.push(cursor, recipients, 'hrp_monitoring_overdue', 'Просрочен мониторинг ЗП: %s' % title,
                                 body, request_id, now, tone='warning',
                                 dedupe_key='hrp:%s:monitoring_overdue:%s' % (request_id, request['monitoring_due'].isoformat()))
                    queries.add_event(cursor, request_id, 'monitoring_overdue', None, 'Система', now,
                                      payload={'due': request['monitoring_due']})
                    outbox.append((queries.telegram_chats(cursor, recipients),
                                   '<b>Просрочен мониторинг ЗП</b>\n%s\n%s' % (_html(title), _html(body)),
                                   self._link(request_id)))
            except Exception:  # noqa: BLE001
                log.exception('HR-процесс: просрочка мониторинга заявки %s не обработана', request_id)
        return outbox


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


_POSITION_TRACKED = ('name', 'department_id', 'is_active') + queries.POSITION_COLUMNS


def _changes(before, after, keys):
    """«Было → стало» по списку полей (журнал справочника)."""
    result = []
    for key in keys:
        old, new = queries.plain(before.get(key)), queries.plain(after.get(key))
        if old in (None, '', {}, []) and new in (None, '', {}, []):
            continue
        if old != new:
            result.append({'field': key, 'old': old, 'new': new})
    return result


def _with_participant(request, user_id):
    """Участники заявки с этим человеком: кто решал и прикладывал мониторинг — видит её и после."""
    ids = {int(value) for value in (request.get('participant_ids') or ()) if value}
    if user_id:
        ids.add(int(user_id))
    return sorted(ids)


def _number(value):
    try:
        return round(float(str(value).replace(',', '.')), 4)
    except (TypeError, ValueError):
        return None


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
