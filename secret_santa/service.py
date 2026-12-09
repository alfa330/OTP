"""«Тайный Санта»: экран участника, вступление в игру, жеребьёвка, сроки, учёт,
вступление после срока, открытое супер-админом, и контроль игры отдела —
заданные пары, правка пожелания участника, отметки «Принёс подарок», «убрать из
игры» и журнал изменений (у руководителя группы, владельца портала и Руслана —
access.can_control), выгрузка учёта в Excel.

Журнал пишется здесь, той же транзакцией, что само изменение (queries.log_event):
откатилось изменение — нет и строки журнала.

Каждая функция работает одним курсором, который ей дают ручки (routes.py).
Ошибки для человека — SantaError: ручка ловит её СНАРУЖИ `with
db._get_cursor()`, поэтому всё, что функция успела записать до ошибки,
откатывается (курсор коммитит только при выходе без исключения).

Ход игры (владелец 02.12.2026): глава отдела ставит сроки → до срока каждый,
кто хочет играть, подписывает условия и пишет пожелание (один раз) → после
срока вступившие ждут день жеребьёвки с обратным отсчётом → в день жеребьёвки
им приходит уведомление, и они тянут подопечных → у вытянувших — отсчёт до
дня подарков.

Игра без жеребьёвки (владелец 09.12.2026, СЗоВ: «сделай так чтобы сейчас у всех
сбросились выборы тайной санты… в таблице должно остаться сотрудник, вступление,
пожелание и отметка, что человек принёс подарок»; на вопрос — «жеребьёвки нет,
сотрудник будет видеть весь список участвующих и их пожелания», сброс — «один раз
сейчас»): stop_draw стирает пары отдела и ставит отметку у его сроков. Дальше
вступивший видит список всех вступивших с пожеланиями и отсчёт до дня подарков,
имя не тянут, «Принёс подарок» отмечают у самого участника.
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


def _not_in_game(ctx):
    """Почему человеку нельзя вступить или тянуть: его отдел не в игре — или он
    не в составе игры (в СЗоВ играют руководитель, СВ, их операторы и стажёры,
    владелец 07.12.2026; тренер или админ СЗоВ туда не входит)."""
    if ctx and ctx.get('in_roster'):
        return SantaError('Ваш отдел в этом году не участвует', 'SANTA_NOT_IN_GAME')
    return SantaError('Вы не в составе игры этого года', 'SANTA_NOT_IN_GAME')


def _iso_day(day):
    return day.isoformat() if day else None


# Как идёт игра отдела: тянут имена или (09.12.2026) жеребьёвки нет — список.
MODE_DRAW = 'draw'
MODE_LIST = 'list'

NO_DRAW_TEXT = 'В вашем отделе жеребьёвки нет — участники и их пожелания видны списком в разделе'
NO_DRAW_PAIRS_TEXT = 'В этом отделе жеребьёвки нет — пар в игре нет'


def _refuse_without_draw(cursor, season, department_id, text):
    """Отказ, если в отделе жеребьёвки нет (09.12.2026). Звать ПОСЛЕ замка отдела: сброс
    (stop_draw) идёт под тем же замком, и пара, задуманная до него, после него не
    запишется."""
    if rules.no_draw(queries.get_schedule(cursor, season, department_id)):
        raise SantaError(text, 'SANTA_NO_DRAW')


def schedule_view(schedule):
    """Даты отдела для экрана: ISO-дни и кто их поставил."""
    if not schedule:
        return None
    set_at = schedule.get('set_at')
    return {
        'wish_deadline': _iso_day(schedule['wish_deadline']),
        'draw_from': _iso_day(schedule['draw_from']),
        'gift_day': _iso_day(schedule['gift_day']),
        # Точное время (08.12.2026); None — с начала дня.
        'draw_time': rules.format_time(schedule.get('draw_time')) or None,
        'gift_time': rules.format_time(schedule.get('gift_time')) or None,
        'set_at': set_at.isoformat() if isinstance(set_at, datetime) else set_at,
        'set_by_name': schedule.get('set_by_name'),
        'gift_limit': schedule.get('gift_limit'),
        # Игра без жеребьёвки (09.12.2026).
        'no_draw': bool(schedule.get('no_draw')),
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


def settled_pairs(members, pairs):
    """{дарит: получает} — пары, которые жеребьёвка считает состоявшимися (оба ещё в
    игре; как settled в draw_inputs): по ним правило «без 1 ↔ 2» видит цепочки."""
    return {giver: receiver for giver, receiver in pairs if giver in members and receiver in members}


def _availability(members, pairs, giver_id, presets=()):
    """Можно ли тянуть сейчас и почему нет: None, 'alone' или 'no_one_left'.

    Имена, заданные главой другим дарящим, свободными не считаются — как и при
    самой жеребьёвке (rules.draw_for)."""
    others = [uid for uid, m in members.items() if m['joined'] and uid != giver_id]
    if not others:
        return 'alone'
    candidates, givers_left, received = draw_inputs(members, pairs)
    fixed = rules.effective_presets(presets, candidates=candidates, givers_left=givers_left, received=received)
    if giver_id in fixed:
        return None
    giver_key = members[giver_id]['key'] if giver_id in members else None
    allowed = rules.allowed_receivers(giver_id=giver_id, giver_key=giver_key,
                                      candidates=candidates, received=set(received) | set(fixed.values()))
    return None if allowed else 'no_one_left'


# ─────────────────────────────────────────────────────────────────────────────
# Вступление после срока (владелец 07.12.2026: «у девочки не получилось во время
# присоединиться… сделать так, чтобы она смогла сейчас присоединиться, поставить
# подпись и написать желание; так же сделай суперадминам возможность таким
# сотрудникам открывать доступ участвовать в игре»)
# ─────────────────────────────────────────────────────────────────────────────

LATE_OPEN = 'open'              # супер-админ открыл — можно вступить
LATE_NO_PAIR = 'no_one_left'    # открыто, но жеребьёвка без него уже сложилась

_LATE_NO_PAIR_TEXT = ('Все коллеги уже вытянули имена — пары для нового участника не осталось, '
                      'вступить в игру этого года уже нельзя')


def _room_for(cursor, season, department_id, user_id):
    """Есть ли user_id место в идущей жеребьёвке отдела (rules.room_for_newcomer)."""
    members = queries.load_members(cursor, season, department_id)
    if user_id not in members:
        return False
    candidates, givers_left, received = draw_inputs(members, queries.load_pairs(cursor, season, department_id))
    return rules.room_for_newcomer(user_id, user_key=members[user_id]['key'], candidates=candidates,
                                   givers_left=givers_left, received=received,
                                   presets=queries.load_presets(cursor, season, department_id))


def _late_join_state(cursor, season, department_id, user_id, schedule, when):
    """None — вступление после срока не открыто; LATE_OPEN — можно вступить;
    LATE_NO_PAIR — открыто, но жеребьёвка идёт и места для него уже нет.

    Разрешение действует в том отделе, где его открыли: перевели человека —
    в новом отделе его нет. До дня жеребьёвки места хватает всегда: пар ещё нет,
    состав просто становится больше."""
    grant = queries.get_late_join(cursor, season, user_id)
    if not grant or grant['department_id'] != department_id:
        return None
    if _pairs_matter(schedule, when) and not _room_for(cursor, season, department_id, user_id):
        return LATE_NO_PAIR
    return LATE_OPEN


def _pairs_matter(schedule, when):
    """Идёт жеребьёвка: новичку нужно место среди пар. В игре без жеребьёвки
    (09.12.2026) пар нет — место есть всегда."""
    return rules.phase_of(schedule, when) == rules.PHASE_DRAW and not rules.no_draw(schedule)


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
        # В игре ли человек хоть в каком-то отделе, пусть и выключенном: в СЗоВ играет
        # состав (07.12.2026) — супер-админу СЗоВ экран не обещает «включите отдел — и играйте».
        'in_roster': bool(ctx.get('in_roster')),
        'server_now': now.replace(microsecond=0).isoformat() + '+05:00',
        'today': today.isoformat(),
        'schedule_todo': _schedule_todo(cursor, season, capabilities['scheduled_department_ids']),
        'schedule': None,
        'phase': None,
        'can_join': False,
        # Вступление после срока, открытое супер-админом: None / 'open' / 'no_one_left'.
        'late_join': None,
        'joined': False,
        'agreement': None,
        'wish': None,
        'pair': None,
        'draw': {'available': False, 'reason': None},
        # 'list' — игра отдела без жеребьёвки (09.12.2026): вступившему — participants.
        'mode': MODE_DRAW,
    }
    if not capabilities['plays']:
        return payload

    me = ctx['user_id']
    department_id = ctx['department_id']
    schedule = queries.get_schedule(cursor, season, department_id)
    phase = rules.phase_of(schedule, now)
    agreement = queries.get_agreement(cursor, season, me)
    wish = queries.get_wish(cursor, season, me)
    joined = bool(agreement and wish)
    can_join = rules.can_join(schedule, now)
    late = None
    if not joined and not can_join:
        late = _late_join_state(cursor, season, department_id, me, schedule, now)
        can_join = late == LATE_OPEN
    payload.update({
        'schedule': schedule_view(schedule),
        'phase': phase,
        'can_join': can_join,
        'late_join': late,
        'joined': joined,
        'agreement': ({'accepted_at': agreement['accepted_at'], 'signature': agreement['signature']}
                      if agreement else None),
        'wish': wish,
    })
    if rules.no_draw(schedule):
        # Жеребьёвки нет (владелец 09.12.2026: «сотрудник будет видеть весь список
        # участвующих и их пожелания»): вступившему — все вступившие отдела, и он сам.
        payload['mode'] = MODE_LIST
        payload['draw'] = {'available': False, 'reason': 'no_draw' if joined else 'not_joined'}
        if joined:
            payload['participants'] = [
                dict(_card(person, avatar_url_for), wish=person['wish'], me=person['id'] == me)
                for person in queries.participants(cursor, season, department_id)]
        return payload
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
    reason = _availability(members, pairs, me, queries.load_presets(cursor, season, department_id))
    payload['draw'] = {'available': reason is None, 'reason': reason}
    return payload


def join(cursor, ctx, *, season, today, wish, signature_json, now=None):
    """Вступить в игру: принять условия (подпись) и отправить пожелание — одной
    транзакцией. Пожелание пишется один раз: если оно уже есть, присланный текст
    не трогает его (02.12.2026: «само пожелание потом не меняется»).

    wish — сырой текст из запроса (проверяется здесь: при уже записанном
    пожелании он не нужен), signature_json — подпись после rules.validate_signature.

    После срока вступает только тот, кому супер-админ открыл вступление
    (07.12.2026). Если жеребьёвка уже идёт — под замком отдела, тем же, что у
    жеребьёвки: место для новичка проверяется и занимается одной транзакцией, и
    коллега не вытянет в эту секунду последнее свободное имя мимо него.
    """
    if not access.plays(ctx):
        raise _not_in_game(ctx)
    department_id = ctx['department_id']
    schedule = queries.get_schedule(cursor, season, department_id)
    me = ctx['user_id']
    late = not rules.can_join(schedule, now or today)
    if late:
        grant = queries.get_late_join(cursor, season, me)
        if not grant or grant['department_id'] != department_id:
            raise SantaError('Приём писем закрылся %s — вступить в игру этого года уже нельзя'
                             % rules.format_moment(schedule['wish_deadline'],
                                                   schedule.get('draw_time') if schedule['draw_from'] == schedule['wish_deadline']
                                                   else None), 'SANTA_REGISTRATION_CLOSED')
        if _pairs_matter(schedule, now or today):
            queries.lock_department(cursor, department_id)
            if not (queries.get_agreement(cursor, season, me) and queries.get_wish(cursor, season, me)) \
                    and not _room_for(cursor, season, department_id, me):
                raise SantaError(_LATE_NO_PAIR_TEXT, 'SANTA_LATE_NO_PAIR')
    if queries.get_wish(cursor, season, me) is None:
        try:
            text = rules.validate_wish(wish)
        except rules.WishError as exc:
            raise SantaError(exc.message, exc.code, 400) from exc
        queries.insert_wish(cursor, season, me, text)
    if queries.insert_agreement(cursor, season, me, department_id, signature_json):
        queries.log_event(cursor, season, department_id, 'join', actor_id=me, user_id=me,
                          details={'late': True} if late else None)


def draw(cursor, ctx, *, season, today, replace=False, rng=None, now=None):
    """Вытянуть имя. Повторное нажатие отдаёт ту же пару — второй раз не тянут.

    Тянут только вступившие и только с дня жеребьёвки. replace — подопечный
    больше не играет, и человек просит другое имя. Под замком отдела:
    прочитать состав и пары, убрать пары ушедших из игры дарящих, выбрать и
    записать — одной транзакцией.

    Если глава задал человеку подопечного (владелец 04.12.2026), выпадает он;
    для человека это та же жеребьёвка — ответ ручки и экран ничем не отличаются.
    """
    if not access.plays(ctx):
        raise _not_in_game(ctx)
    me = ctx['user_id']
    department_id = ctx['department_id']
    if not (queries.get_agreement(cursor, season, me) and queries.get_wish(cursor, season, me)):
        raise SantaError('Вы не вступили в игру: условия и пожелание не отправлены до срока',
                         'SANTA_NOT_JOINED')
    schedule = queries.get_schedule(cursor, season, department_id)
    if rules.no_draw(schedule):
        raise SantaError(NO_DRAW_TEXT, 'SANTA_NO_DRAW')
    if rules.phase_of(schedule, now or today) != rules.PHASE_DRAW:
        if schedule:
            raise SantaError('Жеребьёвка начнётся %s' % rules.format_moment(schedule['draw_from'],
                                                                           schedule.get('draw_time')),
                             'SANTA_DRAW_NOT_YET')
        raise SantaError('Жеребьёвка начнётся, когда руководитель отдела назначит её день',
                         'SANTA_DRAW_NOT_YET')

    queries.lock_department(cursor, department_id)
    _refuse_without_draw(cursor, season, department_id, NO_DRAW_TEXT)
    members = queries.load_members(cursor, season, department_id)
    if me not in members:
        raise _not_in_game(None)

    pairs = queries.load_pairs(cursor, season, department_id)
    # Пары ушедших из игры дарящих (уволен, переведён, убран из игры) и своя пара в
    # прежнем отделе снимаются здесь — журнал пишет, чья и почему.
    for giver, receiver in queries.delete_pairs_of_givers(cursor, season, department_id,
                                                          [g for g, _r in pairs if g not in members]):
        queries.log_event(cursor, season, department_id, 'pair_cleared', user_id=giver, target_id=receiver,
                          details={'reason': 'left'})
    for old_department, receiver in queries.delete_foreign_pair(cursor, season, me, department_id):
        queries.log_event(cursor, season, old_department, 'pair_cleared', user_id=me, target_id=receiver,
                          details={'reason': 'moved'})
    pairs = [(g, r) for g, r in pairs if g in members]

    mine = next((r for g, r in pairs if g == me), None)
    if mine is not None:
        if mine in members or not replace:
            return {'drawn': False}
        queries.delete_pairs_of_givers(cursor, season, department_id, [me])
        pairs = [(g, r) for g, r in pairs if g != me]

    candidates, givers_left, received = draw_inputs(members, pairs)
    presets = queries.load_presets(cursor, season, department_id)
    # Без «1 дарит 2, а 2 — 1» и с «парень — девушка», пока так складывается (владелец
    # 08.12.2026): правилу нужны вытянутые пары и пол участников.
    receiver_id = rules.draw_for(
        me, giver_key=members[me]['key'], candidates=candidates, givers_left=givers_left, received=received,
        presets=presets, rng=rng or system_rng(), settled=settled_pairs(members, pairs),
        genders={uid: m.get('gender') for uid, m in members.items()})
    if receiver_id is None:
        others = [uid for uid, m in members.items() if m['joined'] and uid != me]
        if not others:
            raise SantaError('В вашем отделе нет других участников игры', 'SANTA_ALONE')
        raise SantaError('Свободных имён в отделе не осталось — все коллеги уже вытянуты',
                         'SANTA_NO_ONE_LEFT')
    queries.insert_pair(cursor, season, department_id, me, receiver_id)
    details = {}
    if mine is not None:
        details.update(replace=True, before_id=mine)
    fixed = rules.effective_presets(presets, candidates=candidates, givers_left=givers_left, received=received)
    if fixed.get(me) == receiver_id:
        details['preset'] = True        # выпала пара, заданная заранее (журнал покажет её только тем, кто задаёт пары)
    queries.log_event(cursor, season, department_id, 'draw', actor_id=me, user_id=me, target_id=receiver_id,
                      details=details or None)
    return {'drawn': True}


# ─────────────────────────────────────────────────────────────────────────────
# Настройки: отделы игры (супер-админ), сроки и учёт (супер-админ и глава)
# ─────────────────────────────────────────────────────────────────────────────

def settings(cursor, ctx, *, season, today, now=None):
    """Отделы для шестерёнки. Супер-админу — все (включает и выключает), главе —
    только свои отделы в игре (ставит сроки)."""
    manage = access.can_manage(ctx)
    only = None if manage else access.scheduled_department_ids(ctx)
    departments = queries.settings_overview(cursor, season, only)
    for department in departments:
        schedule = department['schedule']
        department['phase'] = rules.phase_of(schedule, now or today) if department['enabled'] else None
        department['schedule'] = schedule_view(schedule)
        department['can_schedule'] = department['enabled'] and access.can_schedule(ctx, department['id'])
        # Подсказка экрану: после первой пары сроки приёма и жеребьёвки не двигаются
        # (точно решает set_schedule по самим парам).
        no_draw = rules.no_draw(schedule)
        department['dates_locked'] = department['phase'] == rules.PHASE_DRAW and (department['drawn'] > 0 or no_draw)
        # Игра без жеребьёвки (09.12.2026): вместо «вытянули» — «без жеребьёвки».
        department['no_draw'] = no_draw
    return {
        'season': season,
        'new_year': rules.new_year_of(season),
        'today': today.isoformat(),
        'season_last_day': rules.season_last_day(season).isoformat(),
        'can_manage': manage,
        'departments': departments,
        # Журнал изменений (08.12.2026) — владельцу портала, Руслану и руководителям групп:
        # кнопку рисует этот флаг, его шлёт только сервер, который журнал ведёт.
        'log': access.can_view_log(ctx),
    }


def _department_or_404(cursor, department_id):
    department = queries.department_info(cursor, department_id)
    if not department or not department['active']:
        raise SantaError('Отдел не найден', 'SANTA_DEPARTMENT_NOT_FOUND', 404)
    return department


def set_schedule(cursor, ctx, *, season, today, department_id, raw, now=None):
    """Сроки отдела: глава — своего, супер-админ — любого. Отдел должен быть в игре.
    Время начала жеребьёвки и вручения подарков ставит и меняет супер-админ
    (владелец 08.12.2026: «могут менять суперадмины»); от главы оно не берётся."""
    if not access.can_schedule(ctx, department_id):
        raise SantaError('Сроки игры выставляет руководитель этого отдела', 'SANTA_SCHEDULE_FORBIDDEN', 403)
    _department_or_404(cursor, department_id)
    if not queries.department_enabled(cursor, season, department_id):
        raise SantaError('Отдел не участвует в игре: включить его может супер-админ', 'SANTA_DEPARTMENT_DISABLED')
    current = queries.get_schedule(cursor, season, department_id)
    # Блокирует только идущая жеребьёвка: её день по срокам настал и имена уже
    # тянут. Пары, вытянутые до того, как даты вообще появились (стенды, первые
    # дни раздела), сроки поставить и поправить не мешают.
    # Игра без жеребьёвки (09.12.2026) после её дня — так же: сроки уже сложились, а пар
    # больше нет.
    locked = (current is not None and rules.phase_of(current, now or today) == rules.PHASE_DRAW
              and (rules.no_draw(current) or queries.department_has_pairs(cursor, season, department_id)))
    try:
        days = rules.validate_schedule(raw, today=today, season=season, current=current, locked=locked, now=now,
                                       can_time=access.can_manage(ctx))
    except rules.ScheduleError as exc:
        raise SantaError(exc.message, exc.code, 400) from exc
    queries.save_schedule(cursor, season, department_id, days, ctx['user_id'])
    before = _schedule_values(current)
    # Записанная сумма не перезаписывается (queries.save_schedule) — в журнал идёт та, что осталась.
    after = _schedule_values(dict(days, gift_limit=(before or {}).get('gift_limit') or days.get('gift_limit')))
    if after != before:
        queries.log_event(cursor, season, department_id, 'schedule', actor_id=ctx['user_id'],
                          details={'before': before, 'after': after})


def _schedule_values(schedule):
    """Сроки и сумма для журнала: ISO-дни, время «ЧЧ:ММ» (не задано — None), без того,
    кто и когда их поставил."""
    if not schedule:
        return None
    values = {key: _iso_day(schedule.get(key)) for key in rules.SCHEDULE_FIELDS}
    for key in rules.TIME_FIELDS:
        values[key] = rules.format_time(schedule.get(key)) or None
    values['gift_limit'] = schedule.get('gift_limit')
    return values


def department_people(cursor, ctx, *, season, department_id, today=None, now=None):
    """Учёт сотрудников отдела (владелец 24.11.2026: «учёт всех сотрудников по
    каждому отделу»): кто в игре отдела (в СЗоВ — руководитель, СВ, их операторы и
    стажёры, 07.12.2026) и отметки каждого. Супер-админу — любой отдел, главе — свой.

    И супер-админу, и главе своей группы — с парами, пожеланиями и подписями
    (владелец 03.12.2026: «игру нужно контролировать», «у руководителей будет
    админ панель своей группы… видеть какой участник кому попался») —
    access.can_see_pairs. Участникам учёт закрыт.

    Руководителю группы, владельцу портала и Руслану — ещё заданные пары (владелец
    04.12.2026 — в СЗоВ, с 08.12.2026 во всех отделах; access.can_preset): у каждого —
    кого ему задали и выпадет ли это имя, и блок presets с тем, можно ли их сейчас
    менять. Больше их не видит никто.
    """
    if not access.can_schedule(ctx, department_id):
        raise SantaError('Учёт отдела видят его руководитель и супер-админ', 'SANTA_SCHEDULE_FORBIDDEN', 403)
    department = _department_or_404(cursor, department_id)
    details = access.can_see_pairs(ctx, department_id)
    schedule = queries.get_schedule(cursor, season, department_id)
    no_draw = rules.no_draw(schedule)
    people = queries.department_people(cursor, season, department_id, details=details, no_draw=no_draw)
    # Кому открыто вступление после срока (07.12.2026): видно всем, кто ведёт игру
    # группы; открывать и закрывать — только супер-админу (блок late_join ниже).
    late_ids = queries.late_join_ids(cursor, season, department_id)
    for person in people:
        person['late_join'] = person['id'] in late_ids
    joined = [p for p in people if p['joined']]
    payload = {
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
    if no_draw:
        # Игра без жеребьёвки (владелец 09.12.2026: «в таблице должно остаться сотрудник,
        # вступление, пожелание и отметка, что человек принёс подарок»): пар и заданных пар
        # нет — экран рисует четыре колонки.
        payload['no_draw'] = True
    elif access.can_preset(ctx, department_id):
        payload['presets'] = _preset_view(cursor, season, department_id, now or today or queries.now_almaty(), people)
    if access.can_open_late_join(ctx):
        # Кнопка «Открыть» у не вступивших — когда приём писем уже закрыт: до срока
        # человек вступает сам.
        phase = rules.phase_of(schedule, now or today or queries.now_almaty())
        payload['late_join'] = {'can_open': phase in (rules.PHASE_WAITING, rules.PHASE_DRAW)}
    if access.can_edit_wish(ctx, department_id):
        # Правка пожелания — у руководителя группы, владельца портала и Руслана (08.12.2026):
        # экран рисует её по этому флагу (его шлёт только сервер, который правку умеет).
        payload['wish_edit'] = True
    if details and access.can_see_gifts(ctx, department):
        # Колонка «Принёс подарок» — галочки у руководителя группы, владельца портала и
        # Руслана, отметки без правки у остальных супер-админов — и выгрузка в Excel
        # (07.12.2026 в СЗоВ, с 08.12.2026 во всех отделах). Блок и флаг шлёт только
        # сервер, который это умеет (фронт выкладывается раньше бэкенда).
        payload['gifts'] = {'can_mark': access.can_mark_gift(ctx, department)}
        payload['export'] = True
    # Убранные из игры этого года (08.12.2026) — отдельным списком «Убраны»: кто и когда
    # убрал. Видят все, кому открыт учёт; убирать и возвращать — руководителю группы,
    # владельцу портала и Руслану (флаг exclude: экран рисует кнопки по нему, его шлёт
    # только сервер, который это умеет).
    payload['removed'] = queries.removed_people(cursor, season, department_id)
    if access.can_exclude(ctx, department_id):
        payload['exclude'] = True
    return payload


def mark_gift(cursor, ctx, *, season, department_id, user_id, brought):
    """Отметить, что сотрудник принёс подарок своему подопечному (brought=True),
    или снять отметку — руководитель группы, владелец портала и Руслан (владелец
    07.12.2026: «рукводитель сзов могла отмечать в доп колонке галочкой принесли
    этот человек своему подопечному подарок»; «галочку могут ставить, аур, я и руслан»;
    08.12.2026 — во всех отделах, access.can_mark_gift).

    Только тому, кто в игре отдела и уже вытянул имя: отметка живёт на его паре.
    Ответ — строка учёта: {'id', 'gift'}; учёт целиком не пересылается — галочки
    ставят подряд, и ответ на раннее нажатие не должен откатить на экране позднее.
    """
    department = _department_or_404(cursor, department_id)
    if not access.can_mark_gift(ctx, department):
        raise SantaError('Подарки отмечают руководитель группы, владелец портала и Руслан', 'SANTA_GIFT_FORBIDDEN', 403)
    if not queries.in_department_roster(cursor, season, user_id, department_id):
        raise SantaError('Сотрудник не в игре этого отдела', 'SANTA_GIFT_NOT_MEMBER', 404)
    if rules.no_draw(queries.get_schedule(cursor, season, department_id)):
        # Без жеребьёвки (09.12.2026) пар нет — отметка у самого участника, если он вступил.
        if not (queries.get_agreement(cursor, season, user_id) and queries.get_wish(cursor, season, user_id)):
            raise SantaError('Сотрудник не вступил в игру — отмечать нечего', 'SANTA_GIFT_NOT_JOINED')
        result = queries.mark_wish_gift(cursor, season, user_id, brought, ctx['user_id'])
        if result['changed']:
            queries.log_event(cursor, season, department_id, 'gift_mark' if brought else 'gift_unmark',
                              actor_id=ctx['user_id'], user_id=user_id)
        return {'id': int(user_id), 'gift': result['gift']}
    result = queries.mark_gift(cursor, season, department_id, user_id, brought, ctx['user_id'])
    if result is False:
        raise SantaError('Сотрудник ещё не вытянул подопечного — отмечать нечего', 'SANTA_GIFT_NO_PAIR')
    if result['changed']:
        queries.log_event(cursor, season, department_id, 'gift_mark' if brought else 'gift_unmark',
                          actor_id=ctx['user_id'], user_id=user_id, target_id=result['receiver_id'])
    return {'id': int(user_id), 'gift': result['gift']}


def export_people(cursor, ctx, *, season, department_id):
    """Учёт отдела для выгрузки в Excel (владелец 07.12.2026: «кнопку выгрузки для
    сзов… все колонки которые сейчас есть»; затем — «нужно сделать так чтобы в
    выгрузке были все вне зависимости участвует он или нет»; 08.12.2026 — во всех
    отделах): те же строки и колонки, что видят в учёте руководитель и супер-админы,
    — все, кто в учёте отдела, вступили они или нет; кому открыто вступление после
    срока — помечено.

    Заданных главой пар в файле нет: файл уходит дальше экрана, а они — тайна
    даже от остальных супер-админов; в «Дарит подарок» — кого человек вытянул.

    Убранные из игры (08.12.2026) — в конце файла с пометкой «Убран(а) из игры»:
    в выгрузке все, участвует человек или нет."""
    department = _department_or_404(cursor, department_id)
    if not access.can_see_gifts(ctx, department):
        raise SantaError('Выгрузка учёта — у руководителя группы и супер-админов', 'SANTA_EXPORT_FORBIDDEN', 403)
    no_draw = rules.no_draw(queries.get_schedule(cursor, season, department_id))
    people = queries.department_people(cursor, season, department_id, details=True, no_draw=no_draw)
    late_ids = queries.late_join_ids(cursor, season, department_id)
    for person in people:
        person['late_join'] = person['id'] in late_ids
    people.extend(queries.removed_people(cursor, season, department_id))
    # Игра без жеребьёвки (09.12.2026): в файле те же четыре колонки, что в учёте.
    return {'season': season, 'department': {'id': department['id'], 'name': department['name']},
            'people': people, 'no_draw': no_draw}


def edit_wish(cursor, ctx, *, season, department_id, user_id, wish):
    """Поменять пожелание участника — владелец портала и Руслан (владелец
    07.12.2026: «нужно сделать такую возможность, чтобы я и Руслан могли поменять
    пожелание человека»), с 08.12.2026 и руководитель группы (сначала Ару — «открой
    доступ для Ару», затем все руководители; access.can_edit_wish). В любой день
    игры: Санта, который уже вытянул этого человека, увидит новое пожелание в
    карточке подопечного.

    Только у того, кто в игре отдела и уже написал пожелание: за человека без
    пожелания его не пишут — вступает он сам, подписью и пожеланием. Проверки —
    как у самого участника (rules.validate_wish). Тот же текст — ничего не пишем:
    иначе пожелание выглядело бы поменянным, хотя осталось прежним.
    """
    if not access.can_edit_wish(ctx, department_id):
        raise SantaError('Менять пожелания участников вам не открыто', 'SANTA_WISH_EDIT_FORBIDDEN', 403)
    _department_or_404(cursor, department_id)
    if not queries.in_department_roster(cursor, season, user_id, department_id):
        raise SantaError('Сотрудник не в игре этого отдела', 'SANTA_WISH_NOT_MEMBER', 404)
    current = queries.get_wish(cursor, season, user_id)
    if current is None:
        raise SantaError('Сотрудник ещё не написал пожелание', 'SANTA_WISH_NOT_FOUND', 404)
    try:
        text = rules.validate_wish(wish)
    except rules.WishError as exc:
        raise SantaError(exc.message, exc.code, 400) from exc
    if text != current['text']:
        queries.update_wish(cursor, season, user_id, text, ctx['user_id'])
        queries.log_event(cursor, season, department_id, 'wish_edit', actor_id=ctx['user_id'], user_id=user_id,
                          details={'before': current['text'], 'after': text})


def set_late_join(cursor, ctx, *, season, today, department_id, user_id, opened, now=None):
    """Открыть сотруднику вступление после срока (opened=True) или закрыть его.

    Только супер-админ, только тому, кто в игре отдела (queries.roster_sql), который
    ещё не вступил, и только когда приём писем закрыт. Если жеребьёвка уже идёт
    и все коллеги вытянули имена — не открываем: вступив, человек остался бы без
    пары (чужие, уже открытые пары не переписываем). Под замком отдела, как
    жеребьёвка и вступление.
    """
    if not access.can_open_late_join(ctx):
        raise SantaError('Вступление после срока открывает супер-админ', 'SANTA_LATE_FORBIDDEN', 403)
    _department_or_404(cursor, department_id)
    if not queries.department_enabled(cursor, season, department_id):
        raise SantaError('Отдел не участвует в игре: включить его может супер-админ', 'SANTA_DEPARTMENT_DISABLED')
    queries.lock_department(cursor, department_id)
    person = queries.load_members(cursor, season, department_id).get(user_id)
    if not person:
        raise SantaError('Сотрудник не в игре этого отдела', 'SANTA_LATE_NOT_MEMBER', 404)
    if person['joined']:
        raise SantaError('Сотрудник уже вступил в игру', 'SANTA_LATE_ALREADY_JOINED')
    if not opened:
        if queries.delete_late_join(cursor, season, user_id):
            queries.log_event(cursor, season, department_id, 'late_close', actor_id=ctx['user_id'], user_id=user_id)
        return
    schedule = queries.get_schedule(cursor, season, department_id)
    if rules.can_join(schedule, now or today):
        raise SantaError('Приём писем ещё идёт — сотрудник может вступить сам', 'SANTA_LATE_NOT_NEEDED')
    if _pairs_matter(schedule, now or today) and not _room_for(cursor, season, department_id, user_id):
        raise SantaError('Все коллеги уже вытянули имена — вступив, сотрудник остался бы без пары',
                         'SANTA_LATE_NO_PAIR')
    grant = queries.get_late_join(cursor, season, user_id)
    queries.save_late_join(cursor, season, user_id, department_id, ctx['user_id'])
    if not grant or grant['department_id'] != department_id:
        queries.log_event(cursor, season, department_id, 'late_open', actor_id=ctx['user_id'], user_id=user_id)


# ─────────────────────────────────────────────────────────────────────────────
# Заданные пары: глава СЗоВ (владелец 04.12.2026), с 08.12.2026 — руководитель любой
# группы, владелец портала и Руслан (access.can_preset)
# ─────────────────────────────────────────────────────────────────────────────

PRESET_WORKS = 'works'      # выпадет, когда дарящий потянет конверт
PRESET_DONE = 'done'        # дарящий уже вытянул именно это имя
PRESET_OFF = 'off'          # не выпадет — дарящий вытянет случайное имя (или уже вытянул другое)

_PRESET_NO_LONGER = 'Коллега больше не в игре — имя выпадет случайно'
_PRESET_TAKEN = 'Это имя уже вытянули — выпадет случайное'


def _stuck_name(members, fixed, candidates, givers_left, received):
    """Кто остался бы без пары при заданных fixed — имя для объяснения, или ''."""
    key = rules.preset_gap(fixed, candidates=candidates, givers_left=givers_left, received=received)
    if not key:
        return ''
    stuck = sorted((members[uid]['name'] or '', uid) for uid, k in givers_left.items()
                   if k == key and uid not in fixed and uid in members)
    return stuck[0][0] if stuck else ''


def _dead_end_text(name, *, now=True):
    """«Так не сложится: Иванов Иван останется без пары» — ему досталось бы
    только своё имя (или имя своей второй учётки)."""
    head = 'Так не сложится' if now else 'Сейчас не сложится'
    return '%s: %s останется без пары' % (head, name) if name else '%s: кому-то не хватит имени' % head


def preset_states(members, pairs, presets):
    """Что будет с каждой заданной парой: {дарящий: (состояние, пояснение)}.

    Пояснение — только у тех, что не выпадут и при этом дарящий ещё не тянул:
    глава видит, почему его выбор не сработает (коллега ушёл, имя уже вытянули,
    после неё кому-то не останется пары)."""
    candidates, givers_left, received = draw_inputs(members, pairs)
    fixed = rules.effective_presets(presets, candidates=candidates, givers_left=givers_left, received=received)
    settled = {giver: receiver for giver, receiver in pairs if giver in members and receiver in members}
    states = {}
    for giver, receiver in presets:
        if fixed.get(giver) == receiver:
            states[giver] = (PRESET_WORKS, None)
        elif settled.get(giver) == receiver:
            states[giver] = (PRESET_DONE, None)
        elif giver not in givers_left:
            states[giver] = (PRESET_OFF, None)          # уже вытянул другое имя или сам не в игре
        elif receiver not in candidates:
            states[giver] = (PRESET_OFF, _PRESET_NO_LONGER)
        elif receiver in received:
            states[giver] = (PRESET_OFF, _PRESET_TAKEN)
        else:
            trial = dict(fixed)
            trial[giver] = receiver
            name = _stuck_name(members, trial, candidates, givers_left, received)
            states[giver] = (PRESET_OFF, _dead_end_text(name, now=False) + ' — имя выпадет случайно')
    return states


def _preset_view(cursor, season, department_id, when, people):
    """Заданные пары в учёте главы: у дарящего — кого ему задали (preset), у
    подопечного — кто его Санта по заданию (preset_santa). Возвращает блок
    presets ответа: mode — можно ли их сейчас менять (rules.presets_window)."""
    schedule = queries.get_schedule(cursor, season, department_id)
    presets = queries.load_presets(cursor, season, department_id)
    names = {person['id']: person['name'] for person in people}
    missing = {uid for pair in presets for uid in pair if uid not in names}
    if missing:
        names.update(queries.user_names(cursor, missing))
    states = preset_states(queries.load_members(cursor, season, department_id),
                           queries.load_pairs(cursor, season, department_id), presets)
    by_giver, by_receiver = {}, {}
    for giver, receiver in presets:
        state, note = states[giver]
        by_giver[giver] = {'id': receiver, 'name': names.get(receiver, ''), 'state': state, 'note': note}
        if state in (PRESET_WORKS, PRESET_DONE):
            by_receiver[receiver] = {'id': giver, 'name': names.get(giver, '')}
    for person in people:
        person['preset'] = by_giver.get(person['id'])
        person['preset_santa'] = by_receiver.get(person['id'])
    return {'mode': rules.presets_window(schedule, when), 'count': len(presets)}


def set_preset(cursor, ctx, *, season, today, department_id, giver_id, receiver_id, now=None):
    """Задать дарящему подопечного (receiver_id) или вернуть «Случайно» (None).

    Только руководитель группы, владелец портала и Руслан (access.can_preset), только после
    сроков и суммы, только среди вступивших в игру и только тому, кто ещё не тянул: до
    жеребьёвки — всем, с её начала — не вытянувшим (владелец 08.12.2026: «даже после
    жеребьёвки можно было поменять людей»; вытянувшим меняют подопечного — change_pair).
    Под тем же замком отдела, что и жеребьёвка: пара не меняется посреди чужого
    вытягивания, и две вкладки главы не зададут одно имя двоим. Пару, после которой
    кому-то не останется имени, не записываем — объясняем, кто остался бы без пары.
    """
    if not access.can_preset(ctx, department_id):
        raise SantaError('Задавать, кому кто попадётся, могут руководитель группы, владелец портала и Руслан',
                         'SANTA_PRESET_FORBIDDEN', 403)
    _department_or_404(cursor, department_id)
    window = rules.presets_window(queries.get_schedule(cursor, season, department_id), now or today)
    if window == rules.PRESETS_NOT_YET:
        raise SantaError('Сначала назначьте сроки и сумму подарка — потом можно задавать пары',
                         'SANTA_PRESET_NOT_YET')

    queries.lock_department(cursor, department_id)
    _refuse_without_draw(cursor, season, department_id, NO_DRAW_PAIRS_TEXT)
    members = queries.load_members(cursor, season, department_id)
    giver = members.get(giver_id)
    if not giver or not giver['joined']:
        raise SantaError('Сотрудник не вступил в игру — пару ему не задать', 'SANTA_PRESET_NOT_JOINED')
    all_presets = queries.load_presets(cursor, season, department_id)
    previous = next((r for g, r in all_presets if g == giver_id), None)
    presets = [(g, r) for g, r in all_presets if g != giver_id]
    if receiver_id is None:
        queries.delete_preset(cursor, season, department_id, giver_id)
        if previous is not None:
            queries.log_event(cursor, season, department_id, 'preset_clear', actor_id=ctx['user_id'],
                              user_id=giver_id, details={'before_id': previous})
        return
    receiver = members.get(receiver_id)
    if receiver_id == giver_id:
        raise SantaError('Себе подарок не дарят — выберите другого коллегу', 'SANTA_PRESET_SELF', 400)
    if not receiver or not receiver['joined']:
        raise SantaError('Этот коллега не вступил в игру — его имя не выпадет', 'SANTA_PRESET_NOT_JOINED')
    if receiver['key'] == giver['key']:
        raise SantaError('Это то же ФИО — похоже, вторая учётка того же человека', 'SANTA_PRESET_SAME_PERSON', 400)
    other = next((g for g, r in presets if r == receiver_id), None)
    if other is not None:
        raise SantaError('Это имя уже задано в строке «%s» — сначала поставьте там «Случайно»'
                         % (members[other]['name'] if other in members else 'другого сотрудника'),
                         'SANTA_PRESET_TAKEN')

    pairs = queries.load_pairs(cursor, season, department_id)
    candidates, givers_left, received = draw_inputs(members, pairs)
    if giver_id not in givers_left:
        raise SantaError('Сотрудник уже вытянул имя — поменяйте ему подопечного', 'SANTA_PRESET_DRAWN')
    if receiver_id in received:
        raise SantaError('Это имя уже вытянули', 'SANTA_PRESET_TAKEN')
    trial = presets + [(giver_id, receiver_id)]
    fixed = rules.effective_presets(trial, candidates=candidates, givers_left=givers_left, received=received)
    if fixed.get(giver_id) != receiver_id:
        with_new = dict(fixed)
        with_new[giver_id] = receiver_id
        name = _stuck_name(members, with_new, candidates, givers_left, received)
        raise SantaError(_dead_end_text(name) + '. Оставьте «Случайно» ещё кому-нибудь', 'SANTA_PRESET_DEAD_END')
    queries.save_preset(cursor, season, department_id, giver_id, receiver_id, ctx['user_id'])
    if previous != receiver_id:
        queries.log_event(cursor, season, department_id, 'preset_set', actor_id=ctx['user_id'], user_id=giver_id,
                          target_id=receiver_id, details={'before_id': previous} if previous is not None else None)


def _person_name(members, user_id):
    return (members.get(user_id) or {}).get('name') or 'сотрудник'


def change_pair(cursor, ctx, *, season, today, department_id, giver_id, receiver_id, now=None):
    """Поменять подопечного тому, кто уже вытянул имя (владелец 08.12.2026: «даже после
    жеребьёвки можно было поменять людей»): руководитель группы, владелец портала и
    Руслан (access.can_preset), с начала жеребьёвки.

    Новое имя уже вытянул другой Санта — они меняются подопечными: дарящий получает
    это имя, тот Санта — прежнего подопечного дарящего; у обоих по-прежнему по одному
    подопечному, у каждого подопечного — один Санта. Имя ещё свободно — дарящий получает
    его, а прежний подопечный снова выпадет в жеребьёвке; так — только если она после
    этого складывается, и не имя, заданное заранее тому, кто ещё не тянул.

    Время, когда человек вытянул имя, остаётся прежним; отметка «Принёс подарок» на
    поменянной паре снимается — пара новая (в журнале это видно). «1 дарит 2, а 2 — 1»
    ведущий может поставить сам: это правило — для случайной жеребьёвки, как и с парами,
    заданными заранее. Под замком отдела, как жеребьёвка. Возвращает поменянные пары
    {дарящий: (было, стало)}.
    """
    if not access.can_preset(ctx, department_id):
        raise SantaError('Менять пары могут руководитель группы, владелец портала и Руслан',
                         'SANTA_PAIR_FORBIDDEN', 403)
    _department_or_404(cursor, department_id)
    window = rules.presets_window(queries.get_schedule(cursor, season, department_id), now or today)
    if window != rules.PRESETS_DRAW:
        raise SantaError('Жеребьёвка ещё не началась — задайте пару заранее', 'SANTA_PAIR_NOT_YET')

    queries.lock_department(cursor, department_id)
    _refuse_without_draw(cursor, season, department_id, NO_DRAW_PAIRS_TEXT)
    members = queries.load_members(cursor, season, department_id)
    pairs = queries.load_pairs(cursor, season, department_id)
    settled = settled_pairs(members, pairs)
    giver = members.get(giver_id)
    before = settled.get(giver_id)
    if not giver or before is None:
        raise SantaError('Сотрудник ещё не вытянул имя — задайте ему пару заранее', 'SANTA_PAIR_NOT_DRAWN')
    if receiver_id == before:
        return {}
    receiver = members.get(receiver_id)
    if receiver_id == giver_id:
        raise SantaError('Себе подарок не дарят — выберите другого коллегу', 'SANTA_PAIR_SELF', 400)
    if not receiver or not receiver['joined']:
        raise SantaError('Этот коллега не в игре — подарить ему нельзя', 'SANTA_PAIR_NOT_JOINED')
    if receiver['key'] == giver['key']:
        raise SantaError('Это то же ФИО — похоже, вторая учётка того же человека', 'SANTA_PAIR_SAME_PERSON', 400)

    changes = {giver_id: receiver_id}
    other = next((g for g, r in settled.items() if r == receiver_id), None)
    if other is not None:
        # Меняются подопечными: тот Санта получает прежнего подопечного дарящего.
        if before == other or members[before]['key'] == members[other]['key']:
            raise SantaError('%s сейчас подопечный(ая) у %s — поменявшись, дарил(а) бы подарок сам(а) себе. '
                             'Выберите другого коллегу' % (_person_name(members, other), giver['name']),
                             'SANTA_PAIR_SELF_SWAP')
        changes[other] = before
    else:
        presets = queries.load_presets(cursor, season, department_id)
        candidates, givers_left, received = draw_inputs(members, pairs)
        fixed = rules.effective_presets(presets, candidates=candidates, givers_left=givers_left, received=received)
        reserved = next((g for g, r in fixed.items() if r == receiver_id), None)
        if reserved is not None:
            raise SantaError('Это имя задано заранее в строке «%s» — сначала поставьте там «Случайно»'
                             % _person_name(members, reserved), 'SANTA_PAIR_TAKEN')
        trial = [(g, receiver_id if g == giver_id else r) for g, r in pairs]
        if _draw_gap(members, pairs, presets) is None and _draw_gap(members, trial, presets) is not None:
            t_candidates, t_left, t_received = draw_inputs(members, trial)
            t_fixed = rules.effective_presets(presets, candidates=t_candidates, givers_left=t_left,
                                              received=t_received)
            name = _stuck_name(members, t_fixed, t_candidates, t_left, t_received)
            raise SantaError(_dead_end_text(name) + ' — выберите другого коллегу', 'SANTA_PAIR_DEAD_END')

    # Пары ушедших из игры дарящих держат имена (одно имя — один Санта): снимаем, как жеребьёвка.
    for left_giver, left_receiver in queries.delete_pairs_of_givers(
            cursor, season, department_id, [g for g, _r in pairs if g not in members]):
        queries.log_event(cursor, season, department_id, 'pair_cleared', user_id=left_giver,
                          target_id=left_receiver, details={'reason': 'left'})
    marked = queries.rewrite_pairs(cursor, season, department_id, changes)
    result = {}
    for changed_giver, new_receiver in changes.items():
        was = settled[changed_giver]
        result[changed_giver] = (was, new_receiver)
        details = {'before_id': was}
        partner = next((g for g in changes if g != changed_giver), None)
        if partner is not None:
            details['swap_id'] = partner
        if marked.get(changed_giver):
            details['gift_cleared'] = True
        queries.log_event(cursor, season, department_id, 'pair_change', actor_id=ctx['user_id'],
                          user_id=changed_giver, target_id=new_receiver, details=details)
    return result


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
    if queries.set_department_enabled(cursor, season, department_id, bool(enabled), ctx['user_id']):
        queries.log_event(cursor, season, department_id, 'department_on' if enabled else 'department_off',
                          actor_id=ctx['user_id'])


def stop_draw(cursor, ctx, *, season, department_id):
    """Игра отдела без жеребьёвки (владелец 09.12.2026, СЗоВ: «сделай так чтобы сейчас у
    всех сбросились выборы тайной санты»; на вопрос — «жеребьёвки нет, сотрудник будет
    видеть весь список участвующих и их пожелания», сброс — «один раз сейчас», без кнопки):
    вытянутые и заданные заранее пары отдела стираются, отметки «Принёс подарок» переходят
    на самих дарящих, у сроков ставится отметка — дальше имя в отделе не тянут.

    Вступления, подписи, пожелания (и их правки), убранные из игры, вступление после срока,
    сроки и сумма — на месте. Владелец портала и Руслан (access.can_stop_draw); отдел в
    игре и со сроками. Под замком отдела, как жеребьёвка. В журнал — одна строка: сколько
    пар стёрто. Повторно — ничего не меняет. Возвращает {'pairs', 'presets', 'gifts'} —
    сколько стёрто и перенесено."""
    if not access.can_stop_draw(ctx, department_id):
        raise SantaError('Убрать жеребьёвку отдела могут владелец портала и Руслан', 'SANTA_STOP_DRAW_FORBIDDEN', 403)
    _department_or_404(cursor, department_id)
    if not queries.department_enabled(cursor, season, department_id):
        raise SantaError('Отдел не участвует в игре: включить его может супер-админ', 'SANTA_DEPARTMENT_DISABLED')
    queries.lock_department(cursor, department_id)
    result = queries.stop_draw(cursor, season, department_id)
    if result is None:
        raise SantaError('У отдела ещё нет сроков игры', 'SANTA_STOP_DRAW_NO_SCHEDULE')
    summary = {'pairs': len(result['pairs']), 'presets': len(result['presets']), 'gifts': result['gifts']}
    if result['changed'] or result['pairs'] or result['presets']:
        queries.log_event(cursor, season, department_id, 'draw_off', actor_id=ctx['user_id'], details=summary)
    return summary


# ─────────────────────────────────────────────────────────────────────────────
# Убрать из игры (владелец 08.12.2026: «чтобы я и Руслан могли удалять некоторых
# сотрудников, чтобы в будущем они не участвовали в жеребьёвке и т. д.»)
# ─────────────────────────────────────────────────────────────────────────────

def _draw_gap(members, pairs, presets):
    """Сложится ли жеребьёвка отдела до конца: None — да (тем, кто ещё тянет,
    хватит свободных имён, rules.preset_gap), иначе — нет."""
    candidates, givers_left, received = draw_inputs(members, pairs)
    fixed = rules.effective_presets(presets, candidates=candidates, givers_left=givers_left, received=received)
    return rules.preset_gap(fixed, candidates=candidates, givers_left=givers_left, received=received)


def set_excluded(cursor, ctx, *, season, today, department_id, user_id, excluded, now=None):
    """Убрать сотрудника из игры этого года (excluded=True) или вернуть его —
    руководитель группы, владелец портала и Руслан (access.can_exclude; «только этот
    год» — ответ владельца на вопрос, с 1 февраля сезон новый).

    Убранного нет в составе игры (queries.roster_sql): он не вступает и не тянет,
    его имя не выпадает, учёт, колокол и рассылка его не видят. Что уже было — как
    при уходе из отдела: его пару (кого он вытянул) снимет следующая жеребьёвка
    отдела, и подопечный снова свободен; кто вытянул его самого — вытянет другое
    имя. Вернули до того — всё на месте.

    Вернуть во время жеребьёвки можно, пока она после этого складывается: иначе он
    остался бы без пары, а чужие пары не переписываем (как вступление после срока).
    Под замком отдела, как жеребьёвка: возврат не разминётся с чужим вытягиванием.
    """
    if not access.can_exclude(ctx, department_id):
        raise SantaError('Убирать сотрудников из игры могут руководитель группы, владелец портала и Руслан',
                         'SANTA_EXCLUDE_FORBIDDEN', 403)
    _department_or_404(cursor, department_id)
    queries.lock_department(cursor, department_id)
    actor = ctx['user_id']
    if excluded:
        members = queries.load_members(cursor, season, department_id)
        person = members.get(user_id)
        if not person:
            raise SantaError('Сотрудник не в игре этого отдела', 'SANTA_EXCLUDE_NOT_MEMBER', 404)
        pairs = queries.load_pairs(cursor, season, department_id)
        details = {'joined': person['joined']}
        receiver = next((r for g, r in pairs if g == user_id), None)
        santa = next((g for g, r in pairs if r == user_id and g in members), None)
        if receiver is not None:
            details['receiver_id'] = receiver
        if santa is not None:
            details['santa_id'] = santa
        queries.exclude_user(cursor, season, user_id, department_id, actor)
        queries.log_event(cursor, season, department_id, 'exclude', actor_id=actor, user_id=user_id, details=details)
        return
    if not queries.removed_from_department(cursor, season, user_id, department_id):
        raise SantaError('Сотрудник не убран из игры этого отдела', 'SANTA_EXCLUDE_NOT_REMOVED', 404)
    draw_going = _pairs_matter(queries.get_schedule(cursor, season, department_id), now or today)
    if draw_going:
        presets = queries.load_presets(cursor, season, department_id)
        pairs = queries.load_pairs(cursor, season, department_id)
        gap_before = _draw_gap(queries.load_members(cursor, season, department_id), pairs, presets)
    queries.restore_user(cursor, season, user_id)
    if draw_going and gap_before is None \
            and _draw_gap(queries.load_members(cursor, season, department_id), pairs, presets) is not None:
        # Исключение откатит и возврат: ручка ловит его снаружи курсора.
        raise SantaError('Все коллеги уже вытянули имена — вернувшись, сотрудник остался бы без пары',
                         'SANTA_RESTORE_NO_PAIR')
    queries.log_event(cursor, season, department_id, 'restore', actor_id=actor, user_id=user_id)


# ─────────────────────────────────────────────────────────────────────────────
# Журнал изменений (владелец 08.12.2026: «журнал изменений, что я и Руслан, так же
# Ару могли всё видеть»; на вопрос — «всё»: действия ведущих и участников; затем —
# у всех руководителей, каждому своя группа)
# ─────────────────────────────────────────────────────────────────────────────

LOG_PAGE = 100
LOG_KINDS = ('all', 'leaders', 'players')


def change_log(cursor, ctx, *, season, department_id=None, kind='all', before=None, limit=LOG_PAGE):
    """Страница журнала от новых записей к старым: владельцу портала и Руслану — всех
    отделов, руководителю — своей группы (access.log_department_ids).

    Имена людей и отделов — словарями рядом со строками (people, departments): в
    строке только номера, одно имя не повторяется сотню раз. Строки заданных пар —
    только там, где человек сам задаёт пары (тайна даже от остальных супер-админов);
    там же — пометка, что вытянутое имя было задано заранее."""
    scope = access.log_department_ids(ctx)
    if scope is not None and not scope:
        raise SantaError('Журнал видят руководители групп, владелец портала и Руслан', 'SANTA_LOG_FORBIDDEN', 403)
    if department_id is not None and scope is not None and int(department_id) not in scope:
        raise SantaError('Журнал этого отдела вам не открыт', 'SANTA_LOG_FORBIDDEN', 403)
    preset_ok = access.log_preset_department_ids(ctx)
    entries, more = queries.read_log(
        cursor, season, department_ids=scope, preset_department_ids=preset_ok, department_id=department_id,
        kind=kind if kind in ('leaders', 'players') else None, before=before, limit=limit)
    ids = set()
    for entry in entries:
        details = entry['details']
        if entry['action'] == 'draw' and entry['department_id'] not in preset_ok:
            details.pop('preset', None)
        ids.update(x for x in (entry['actor_id'], entry['user_id'], entry['target_id']) if x is not None)
        ids.update(int(details[key]) for key in ('before_id', 'receiver_id', 'santa_id')
                   if isinstance(details.get(key), int))
    overview = queries.log_overview(cursor, season, department_ids=scope, preset_department_ids=preset_ok)
    return {
        'season': season,
        'entries': entries,
        'next_before': entries[-1]['id'] if more and entries else None,
        'people': {str(uid): name for uid, name in queries.user_names(cursor, ids).items()},
        # Отделы, по которым в журнале есть записи: фильтр и подпись отдела у строки.
        'departments': overview['departments'],
        'restored_until': overview['restored_until'],
    }


# ─────────────────────────────────────────────────────────────────────────────
# Колокол: «пора выбрать подопечного»
# ─────────────────────────────────────────────────────────────────────────────

def bell_reminder(cursor, user_id, *, today, now=None):
    """Состояние для строки колокола (её собирает notifications/sources.py):
    {'season', 'draw_from', 'gift_day', 'gift_time', 'gift_limit'} — у вступившего в
    игру, когда жеребьёвка открылась, а имя ещё не вытянуто; иначе None.

    Не запись в таблицу, а состояние: строка появляется в начале жеребьёвки — в
    полночь её дня или в заданное время (колокол просыпается к этому моменту —
    queries.next_draw_day_sql) и уходит,
    как только человек вытянул имя (запись пары будит колокол триггером схемы).
    """
    if not schema.schema_is_ready(cursor):
        return None
    season = rules.season_for(today)
    state = queries.draw_reminder_state(cursor, season, user_id)
    if not state or state['drawn'] or not rules.draw_open(state, now or today):
        return None
    return {'season': season, 'draw_from': state['draw_from'], 'gift_day': state['gift_day'],
            'gift_time': state.get('gift_time'), 'gift_limit': state.get('gift_limit')}
