"""«Тайный Санта»: экран участника, вступление в игру, жеребьёвка, сроки и учёт.

Каждая функция работает одним курсором, который ей дают ручки (routes.py).
Ошибки для человека — SantaError: ручка ловит её СНАРУЖИ `with
db._get_cursor()`, поэтому всё, что функция успела записать до ошибки,
откатывается (курсор коммитит только при выходе без исключения).

Ход игры (владелец 02.12.2026): глава отдела ставит сроки → до срока каждый,
кто хочет играть, подписывает условия и пишет пожелание (один раз) → после
срока вступившие ждут день жеребьёвки с обратным отсчётом → в день жеребьёвки
им приходит уведомление, и они тянут подопечных → у вытянувших — отсчёт до
дня подарков.
"""

import secrets
from datetime import datetime

from . import access, queries, rules, schema


class SantaError(Exception):
    def __init__(self, message, code, status=409):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status


def system_rng():
    """Источник случайности жеребьёвки: криптографический, чтобы имя нельзя
    было «предсказать» по времени нажатия."""
    return secrets.SystemRandom()


def _card(person, avatar_url_for):
    """Человек для экрана: имя и фото, ничего лишнего."""
    avatar = None
    if avatar_url_for and person.get('avatar_bucket') and person.get('avatar_blob_path'):
        try:
            avatar = avatar_url_for(person['avatar_bucket'], person['avatar_blob_path'])
        except Exception:  # noqa: BLE001 — без фото карточка рисует инициалы
            avatar = None
    return {'id': person['id'], 'name': person.get('name') or '', 'avatar_url': avatar}


def _iso_day(day):
    return day.isoformat() if day else None


def schedule_view(schedule):
    """Даты отдела для экрана: ISO-дни и кто их поставил."""
    if not schedule:
        return None
    set_at = schedule.get('set_at')
    return {
        'wish_deadline': _iso_day(schedule['wish_deadline']),
        'draw_from': _iso_day(schedule['draw_from']),
        'gift_day': _iso_day(schedule['gift_day']),
        'set_at': set_at.isoformat() if isinstance(set_at, datetime) else set_at,
        'set_by_name': schedule.get('set_by_name'),
        'gift_limit': schedule.get('gift_limit'),
    }


def draw_inputs(members, pairs):
    """Из состава отдела и пар — то, что нужно rules.choose_receiver.

    В хоровод попадают только вступившие (приняли условия и написали пожелание
    до срока). Пары, чей дарящий ушёл из игры (уволен, переведён, «Б/С»), не
    считаются: его подопечный снова свободен, иначе остался бы без подарка.

    Пара, чей ПОДОПЕЧНЫЙ ушёл, тоже не считается: её дарящему ещё тянуть
    («Вытянуть другое имя»), и правило против тупика обязано оставить имя и для
    него. Посчитай его «уже вытянувшим» — коллеги разобрали бы имена так, что ему
    не досталось бы ничего, хотя цепочка могла замкнуться (разбор 24.11.2026).
    """
    settled = [(giver, receiver) for giver, receiver in pairs if giver in members and receiver in members]
    candidates = {uid: m['key'] for uid, m in members.items() if m['joined']}
    drawn = {giver for giver, _receiver in settled}
    givers_left = {uid: key for uid, key in candidates.items() if uid not in drawn}
    received = {receiver for _giver, receiver in settled}
    return candidates, givers_left, received


def _availability(members, pairs, giver_id):
    """Можно ли тянуть сейчас и почему нет: None, 'alone' или 'no_one_left'."""
    others = [uid for uid, m in members.items() if m['joined'] and uid != giver_id]
    if not others:
        return 'alone'
    candidates, _left, received = draw_inputs(members, pairs)
    giver_key = members[giver_id]['key'] if giver_id in members else None
    allowed = rules.allowed_receivers(giver_id=giver_id, giver_key=giver_key,
                                      candidates=candidates, received=received)
    return None if allowed else 'no_one_left'


def _pair_view(cursor, season, department_id, own, avatar_url_for):
    """Кому человек дарит: карточка подопечного и на месте ли он.

    'gone' — подопечный больше не играет (уволен, переведён в другой отдел,
    ушёл в «Б/С»): дарящему предлагают вытянуть другое имя.
    """
    receiver = queries.load_receiver(cursor, season, own['receiver_id'])
    if not receiver:
        return None
    in_game = (receiver['department_id'] == department_id
               and rules.is_playing_status(receiver['status']))
    card = _card(receiver, avatar_url_for)
    card['wish'] = receiver['wish'] if in_game else None
    return {'state': 'active' if in_game else 'gone', 'drawn_at': own['drawn_at'], 'receiver': card}


def _schedule_todo(cursor, season, department_ids):
    """Отделы главы, где сроков ещё нет: на экране — просьба их выставить."""
    todo = []
    for department_id in department_ids:
        if queries.get_schedule(cursor, season, department_id) is None:
            info = queries.department_info(cursor, department_id)
            if info and info['active']:
                todo.append({'id': info['id'], 'name': info['name']})
    return todo


def screen(cursor, ctx, *, season, today, now, avatar_url_for=None):
    """Всё, что нужно экрану участника, одним ответом. Ничего не пишет.

    Имён коллег здесь нет: жеребьёвка — разноцветные конверты (владелец
    24.11.2026: «в рандомайзере были не видны имена»), и списку имён отдела
    незачем уходить в браузер. Имя — только своего подопечного, в паре.

    server_now — часы сервера (Алматы, +05:00): по ним клиент ведёт обратный
    отсчёт, а не по своим часам, которые могут спешить.
    """
    capabilities = access.capabilities(ctx)
    payload = {
        'season': season,
        'new_year': rules.new_year_of(season),
        'capabilities': capabilities,
        'wish_max_length': rules.WISH_MAX_LENGTH,
        'me': {'name': ctx.get('name') or ''},
        'department': ({'id': ctx['department_id'], 'name': ctx.get('department_name') or ''}
                       if ctx.get('department_id') else None),
        'server_now': now.replace(microsecond=0).isoformat() + '+05:00',
        'today': today.isoformat(),
        'schedule_todo': _schedule_todo(cursor, season, capabilities['scheduled_department_ids']),
        'schedule': None,
        'phase': None,
        'can_join': False,
        'joined': False,
        'agreement': None,
        'wish': None,
        'pair': None,
        'draw': {'available': False, 'reason': None},
    }
    if not capabilities['plays']:
        return payload

    me = ctx['user_id']
    department_id = ctx['department_id']
    schedule = queries.get_schedule(cursor, season, department_id)
    phase = rules.phase_of(schedule, today)
    agreement = queries.get_agreement(cursor, season, me)
    wish = queries.get_wish(cursor, season, me)
    joined = bool(agreement and wish)
    payload.update({
        'schedule': schedule_view(schedule),
        'phase': phase,
        'can_join': rules.can_join(schedule, today),
        'joined': joined,
        'agreement': ({'accepted_at': agreement['accepted_at'], 'signature': agreement['signature']}
                      if agreement else None),
        'wish': wish,
    })
    if not joined:
        payload['draw'] = {'available': False, 'reason': 'not_joined'}
        return payload

    own = queries.own_pair(cursor, season, me)
    if own and own['department_id'] == department_id:
        payload['pair'] = _pair_view(cursor, season, department_id, own, avatar_url_for)
    if payload['pair'] and payload['pair']['state'] == 'active':
        return payload
    if phase != rules.PHASE_DRAW:
        payload['draw'] = {'available': False, 'reason': 'not_yet'}
        return payload

    members = queries.load_members(cursor, season, department_id)
    pairs = [pair for pair in queries.load_pairs(cursor, season, department_id) if pair[0] != me]
    reason = _availability(members, pairs, me)
    payload['draw'] = {'available': reason is None, 'reason': reason}
    return payload


def join(cursor, ctx, *, season, today, wish, signature_json):
    """Вступить в игру: принять условия (подпись) и отправить пожелание — одной
    транзакцией. Пожелание пишется один раз: если оно уже есть, присланный текст
    не трогает его (02.12.2026: «само пожелание потом не меняется»).

    wish — сырой текст из запроса (проверяется здесь: при уже записанном
    пожелании он не нужен), signature_json — подпись после rules.validate_signature.
    """
    if not access.plays(ctx):
        raise SantaError('Ваш отдел в этом году не участвует', 'SANTA_NOT_IN_GAME')
    department_id = ctx['department_id']
    schedule = queries.get_schedule(cursor, season, department_id)
    if not rules.can_join(schedule, today):
        raise SantaError('Приём писем закрылся %s — вступить в игру этого года уже нельзя'
                         % rules.format_day(schedule['wish_deadline']), 'SANTA_REGISTRATION_CLOSED')
    me = ctx['user_id']
    if queries.get_wish(cursor, season, me) is None:
        try:
            text = rules.validate_wish(wish)
        except rules.WishError as exc:
            raise SantaError(exc.message, exc.code, 400) from exc
        queries.insert_wish(cursor, season, me, text)
    queries.insert_agreement(cursor, season, me, department_id, signature_json)


def draw(cursor, ctx, *, season, today, replace=False, rng=None):
    """Вытянуть имя. Повторное нажатие отдаёт ту же пару — второй раз не тянут.

    Тянут только вступившие и только с дня жеребьёвки. replace — подопечный
    больше не играет, и человек просит другое имя. Под замком отдела:
    прочитать состав и пары, убрать пары ушедших из игры дарящих, выбрать и
    записать — одной транзакцией.
    """
    if not access.plays(ctx):
        raise SantaError('Ваш отдел в этом году не участвует', 'SANTA_NOT_IN_GAME')
    me = ctx['user_id']
    department_id = ctx['department_id']
    if not (queries.get_agreement(cursor, season, me) and queries.get_wish(cursor, season, me)):
        raise SantaError('Вы не вступили в игру: условия и пожелание не отправлены до срока',
                         'SANTA_NOT_JOINED')
    schedule = queries.get_schedule(cursor, season, department_id)
    if rules.phase_of(schedule, today) != rules.PHASE_DRAW:
        if schedule:
            raise SantaError('Жеребьёвка начнётся %s' % rules.format_day(schedule['draw_from']),
                             'SANTA_DRAW_NOT_YET')
        raise SantaError('Жеребьёвка начнётся, когда руководитель отдела назначит её день',
                         'SANTA_DRAW_NOT_YET')

    queries.lock_department(cursor, department_id)
    members = queries.load_members(cursor, season, department_id)
    if me not in members:
        raise SantaError('Ваш отдел в этом году не участвует', 'SANTA_NOT_IN_GAME')

    pairs = queries.load_pairs(cursor, season, department_id)
    queries.delete_pairs_of_givers(cursor, season, department_id, [g for g, _r in pairs if g not in members])
    queries.delete_foreign_pair(cursor, season, me, department_id)
    pairs = [(g, r) for g, r in pairs if g in members]

    mine = next((r for g, r in pairs if g == me), None)
    if mine is not None:
        if mine in members or not replace:
            return {'drawn': False}
        queries.delete_pairs_of_givers(cursor, season, department_id, [me])
        pairs = [(g, r) for g, r in pairs if g != me]

    candidates, givers_left, received = draw_inputs(members, pairs)
    receiver_id = rules.choose_receiver(
        giver_id=me, giver_key=members[me]['key'], candidates=candidates,
        givers_left=givers_left, received=received, rng=rng or system_rng())
    if receiver_id is None:
        others = [uid for uid, m in members.items() if m['joined'] and uid != me]
        if not others:
            raise SantaError('В вашем отделе нет других участников игры', 'SANTA_ALONE')
        raise SantaError('Свободных имён в отделе не осталось — все коллеги уже вытянуты',
                         'SANTA_NO_ONE_LEFT')
    queries.insert_pair(cursor, season, department_id, me, receiver_id)
    return {'drawn': True}


# ─────────────────────────────────────────────────────────────────────────────
# Настройки: отделы игры (супер-админ), сроки и учёт (супер-админ и глава)
# ─────────────────────────────────────────────────────────────────────────────

def settings(cursor, ctx, *, season, today):
    """Отделы для шестерёнки. Супер-админу — все (включает и выключает), главе —
    только свои отделы в игре (ставит сроки)."""
    manage = access.can_manage(ctx)
    only = None if manage else access.scheduled_department_ids(ctx)
    departments = queries.settings_overview(cursor, season, only)
    for department in departments:
        schedule = department['schedule']
        department['phase'] = rules.phase_of(schedule, today) if department['enabled'] else None
        department['schedule'] = schedule_view(schedule)
        department['can_schedule'] = department['enabled'] and access.can_schedule(ctx, department['id'])
        # Подсказка экрану: после первой пары сроки приёма и жеребьёвки не двигаются
        # (точно решает set_schedule по самим парам).
        department['dates_locked'] = department['phase'] == rules.PHASE_DRAW and department['drawn'] > 0
    return {
        'season': season,
        'new_year': rules.new_year_of(season),
        'today': today.isoformat(),
        'season_last_day': rules.season_last_day(season).isoformat(),
        'can_manage': manage,
        'departments': departments,
    }


def _department_or_404(cursor, department_id):
    department = queries.department_info(cursor, department_id)
    if not department or not department['active']:
        raise SantaError('Отдел не найден', 'SANTA_DEPARTMENT_NOT_FOUND', 404)
    return department


def set_schedule(cursor, ctx, *, season, today, department_id, raw):
    """Сроки отдела: глава — своего, супер-админ — любого. Отдел должен быть в игре."""
    if not access.can_schedule(ctx, department_id):
        raise SantaError('Сроки игры выставляет руководитель этого отдела', 'SANTA_SCHEDULE_FORBIDDEN', 403)
    _department_or_404(cursor, department_id)
    if not queries.department_enabled(cursor, season, department_id):
        raise SantaError('Отдел не участвует в игре: включить его может супер-админ', 'SANTA_DEPARTMENT_DISABLED')
    current = queries.get_schedule(cursor, season, department_id)
    # Блокирует только идущая жеребьёвка: её день по срокам настал и имена уже
    # тянут. Пары, вытянутые до того, как даты вообще появились (стенды, первые
    # дни раздела), сроки поставить и поправить не мешают.
    locked = (current is not None and rules.phase_of(current, today) == rules.PHASE_DRAW
              and queries.department_has_pairs(cursor, season, department_id))
    try:
        days = rules.validate_schedule(raw, today=today, season=season, current=current, locked=locked)
    except rules.ScheduleError as exc:
        raise SantaError(exc.message, exc.code, 400) from exc
    queries.save_schedule(cursor, season, department_id, days, ctx['user_id'])


def department_people(cursor, ctx, *, season, department_id):
    """Учёт сотрудников отдела (владелец 24.11.2026: «учёт всех сотрудников по
    каждому отделу»): каждый работающий сотрудник и его отметки. Супер-админу —
    любой отдел, главе — свой.

    И супер-админу, и главе своей группы — с парами, пожеланиями и подписями
    (владелец 03.12.2026: «игру нужно контролировать», «у руководителей будет
    админ панель своей группы… видеть какой участник кому попался») —
    access.can_see_pairs. Участникам учёт закрыт.
    """
    if not access.can_schedule(ctx, department_id):
        raise SantaError('Учёт отдела видят его руководитель и супер-админ', 'SANTA_SCHEDULE_FORBIDDEN', 403)
    department = _department_or_404(cursor, department_id)
    details = access.can_see_pairs(ctx, department_id)
    people = queries.department_people(cursor, season, department_id, details=details)
    joined = [p for p in people if p['joined']]
    return {
        'season': season,
        'department': {'id': department['id'], 'name': department['name']},
        'details': details,
        'people': people,
        'counts': {
            'people': len(people),
            'joined': len(joined),
            'drawn': sum(1 for p in people if p['pair'] == 'active'),
            'with_santa': sum(1 for p in joined if p['has_santa']),
        },
    }


def member_agreement(cursor, ctx, *, season, department_id, user_id):
    """Подписанные условия сотрудника — супер-админу и главе его группы (контроль игры)."""
    if not access.can_see_pairs(ctx, department_id):
        raise SantaError('Подписанные условия видят руководитель группы и супер-админ', 'SANTA_SCHEDULE_FORBIDDEN', 403)
    _department_or_404(cursor, department_id)
    agreement = queries.member_agreement(cursor, season, department_id, user_id)
    if not agreement:
        raise SantaError('Сотрудник не принимал условия в этом сезоне', 'SANTA_AGREEMENT_NOT_FOUND', 404)
    schedule = queries.get_schedule(cursor, season, department_id)
    agreement['schedule'] = schedule_view(schedule)
    return agreement


def set_department(cursor, ctx, *, season, department_id, enabled):
    _department_or_404(cursor, department_id)
    queries.set_department_enabled(cursor, season, department_id, bool(enabled), ctx['user_id'])


# ─────────────────────────────────────────────────────────────────────────────
# Колокол: «пора выбрать подопечного»
# ─────────────────────────────────────────────────────────────────────────────

def bell_reminder(cursor, user_id, *, today):
    """Состояние для строки колокола (её собирает notifications/sources.py):
    {'season', 'draw_from', 'gift_day', 'gift_limit'} — у вступившего в игру, когда день
    жеребьёвки настал, а имя ещё не вытянуто; иначе None.

    Не запись в таблицу, а состояние: строка появляется в полночь дня жеребьёвки
    (колокол просыпается к этому моменту — queries.next_draw_day_sql) и уходит,
    как только человек вытянул имя (запись пары будит колокол триггером схемы).
    """
    if not schema.schema_is_ready(cursor):
        return None
    season = rules.season_for(today)
    state = queries.draw_reminder_state(cursor, season, user_id)
    if not state or state['drawn'] or today < state['draw_from']:
        return None
    return {'season': season, 'draw_from': state['draw_from'], 'gift_day': state['gift_day'],
            'gift_limit': state.get('gift_limit')}
