# -*- coding: utf-8 -*-
"""Сторож очередей станции (cdr_bridge/queue_guard.py и его место в коннекторе) — без станции:
AMI и база станции подменены, события — как у Asterisk 16 на станции.

Что закреплено (06.12.2026: удалённый номер 6764 двое суток забирал входящие у живых операторов):
  * мёртвый участник — номера нет ни в справочнике станции, ни в плане набора (ExtensionState
    `Status: -1` без `Hint`), и так три проверки подряд; устаревшее «свободен» у устройства
    уборке не мешает — именно такой номер очередь и выбирает;
  * не трогаются никогда: внешние номера и чужие интерфейсы, номера очередей, участник в
    разговоре, номер, который есть хоть в одном источнике;
  * предохранители: справочник не прочитан или мал, мёртвых номеров разом больше трёх — ничего не
    убирается, только сообщение (одно, а не каждую минуту);
  * убирает только режим auto, который назвал портал; без него (старый портал) — только сообщает;
    статичного участника не убирает, а просит правку в FreePBX;
  * ручная команда портала убирает только участника, которого коннектор видел в составе очереди;
  * состав уходит порталу при изменении и раз в 5 минут, события — один раз.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cdr_bridge import pbx_connector, queue_guard  # noqa: E402
from tests.test_pbx_connector import FakeAmi, FakeResponse, FakeSession, Clock, PRIVATE_B64  # noqa: E402

# Справочник станции: номера операторов, кроме удалённого 6764 (номер сменили на 6777).
DIRECTORY = {str(n) for n in range(6700, 6800) if n != 6764} | {'333', '6150'}


def member(queue, ext, interface=None, status=1, membership='dynamic', in_call=0, paused=0, name='',
           state_interface=None):
    return {
        'Event': 'QueueMember', 'Queue': queue, 'Name': name or ext,
        'Location': interface or 'Local/%s@from-queue/n' % ext,
        'StateInterface': state_interface if state_interface is not None else 'hint:%s@ext-local' % ext,
        'Membership': membership, 'Penalty': '0', 'CallsTaken': '0', 'LastCall': '0', 'LastPause': '0',
        'InCall': str(in_call), 'Status': str(status), 'Paused': str(paused), 'PausedReason': '',
        'Wrapuptime': '0',
    }


def params(queue, strategy='leastrecent'):
    return {'Event': 'QueueParams', 'Queue': queue, 'Max': '0', 'Strategy': strategy, 'Calls': '1',
            'Holdtime': '5', 'TalkTime': '60', 'Completed': '10', 'Abandoned': '2', 'ServiceLevel': '60',
            'ServicelevelPerf': '90.0', 'Weight': '0'}


# ── разбор ───────────────────────────────────────────────────────────────────

def test_parse_queue_status_reads_members_and_strategies():
    items = [params('3010'), member('3010', '6764', status=4, name='Uchebnyi Operator'),
             member('3010', '6739', paused=1), {'Event': 'QueueEntry', 'Queue': '3010', 'Position': '1'},
             params('3041', 'rrmemory'), member('3041', '6725', in_call=1, status=2)]
    members, queues = queue_guard.parse_queue_status(items)
    assert queues['3010']['strategy'] == 'leastrecent'
    assert queues['3041']['strategy'] == 'rrmemory'
    assert [(m['queue'], m['ext']) for m in members] == [('3010', '6739'), ('3010', '6764'), ('3041', '6725')]
    dead = next(m for m in members if m['ext'] == '6764')
    assert dead['interface'] == 'Local/6764@from-queue/n'
    assert dead['state_interface'] == 'hint:6764@ext-local'
    assert dead['name'] == 'Uchebnyi Operator'
    assert dead['status'] == queue_guard.DEVICE_INVALID
    assert next(m for m in members if m['ext'] == '6739')['paused'] is True
    assert next(m for m in members if m['ext'] == '6725')['in_call'] is True


def test_member_ext_reads_agent_phone_and_hint_forms():
    assert queue_guard.member_ext('Local/6764@from-queue/n') == '6764'
    assert queue_guard.member_ext('PJSIP/6764') == '6764'
    assert queue_guard.member_ext('Local/987654321#@from-queue/n', 'hint:6701@ext-local') == '6701'
    assert queue_guard.member_ext('Local/987654321@from-queue/n') == ''


@pytest.mark.parametrize('reply, expected', [
    ({'Response': 'Success', 'Exten': '6764', 'Context': 'ext-local', 'Hint': '', 'Status': '-1',
      'StatusText': 'Unknown'}, True),
    ({'Response': 'Success', 'Hint': 'PJSIP/6739&Custom:DND6739', 'Status': '0', 'StatusText': 'Idle'}, False),
    ({'Response': 'Success', 'Hint': 'PJSIP/6739', 'Status': '4', 'StatusText': 'Unavailable'}, False),
    ({'Response': 'Error', 'Message': 'Permission denied'}, None),
    ({'Response': 'Success'}, None),
    (None, None),
])
def test_hint_missing_reads_extension_state(reply, expected):
    assert queue_guard.hint_missing(reply) is expected


# ── приговор ─────────────────────────────────────────────────────────────────

def parsed(*items):
    return queue_guard.parse_queue_status(list(items))[0]


def test_dead_number_is_confirmed_on_the_third_check_even_with_a_stale_idle_state():
    guard = queue_guard.Guard()
    members = parsed(member('3010', '6764', status=queue_guard.DEVICE_NOT_INUSE), member('3010', '6739'))
    hints = {'6764': True}
    assert queue_guard.suspects(members, DIRECTORY) == {'6764': 'ext-local'}
    first = guard.review(members, DIRECTORY, hints)
    second = guard.review(members, DIRECTORY, hints)
    assert first['dead'] == [] and [m['ext'] for m in first['watch']] == ['6764']
    assert second['dead'] == []
    third = guard.review(members, DIRECTORY, hints)
    assert [(m['queue'], m['ext']) for m in third['dead']] == [('3010', '6764')]
    assert third['blocked'] == ''


def test_one_good_check_restarts_the_count():
    guard = queue_guard.Guard()
    members = parsed(member('3010', '6764'))
    guard.review(members, DIRECTORY, {'6764': True})
    guard.review(members, DIRECTORY, {'6764': True})
    # Номер завели обратно (или план набора не ответил) — счёт с нуля.
    guard.review(members, DIRECTORY | {'6764'}, {})
    assert guard.review(members, DIRECTORY, {'6764': True})['dead'] == []
    assert guard.review(members, DIRECTORY, {'6764': True})['dead'] == []
    assert len(guard.review(members, DIRECTORY, {'6764': True})['dead']) == 1


@pytest.mark.parametrize('item, hints, directory', [
    (member('3010', '6739'), {'6739': True}, DIRECTORY),                       # есть в справочнике
    (member('3010', '6764'), {'6764': False}, DIRECTORY),                      # есть подсказка в плане набора
    (member('3010', '6764'), {'6764': None}, DIRECTORY),                       # план набора не ответил
    (member('3010', '6764'), {}, DIRECTORY),                                    # не спрашивали
    (member('3010', '6764', in_call=1, status=2), {'6764': True}, DIRECTORY),  # в разговоре
    (member('3010', '4001'), {'4001': True}, DIRECTORY),                       # номер очереди
    (member('3010', '6764', interface='Local/6764@from-internal/n'), {'6764': True}, DIRECTORY),
    (member('3010', '87015550001', interface='Local/87015550001@from-queue/n'), {}, DIRECTORY),
    (member('3010', '6764'), {'6764': True}, None),                            # справочник не прочитан
    (member('3010', '6764'), {'6764': True}, {'6700', '6701'}),               # подозрительно мал
])
def test_never_dead(item, hints, directory):
    guard = queue_guard.Guard(confirm_runs=1)
    members = parsed(item, params('3010'), params('4001'))
    verdict = guard.review(members, directory, hints, queue_names={'3010', '4001'})
    assert verdict['dead'] == []


def test_numbers_vanishing_from_the_directory_at_once_look_like_a_read_failure():
    guard = queue_guard.Guard(confirm_runs=1)
    exts = ('6801', '6802', '6803', '6804')
    members = parsed(*[member('3010', ext) for ext in exts])
    hints = {ext: True for ext in exts}
    assert guard.review(members, DIRECTORY | set(exts), {})['dead'] == [], 'все четверо на станции'
    verdict = guard.review(members, DIRECTORY, hints)
    assert verdict['dead'] == []
    assert 'разом пропали 4 номеров' in verdict['blocked']
    assert guard.streak == {}, 'счёт обнулён: после сбоя нельзя убрать всех разом'
    # Номера и правда удалили пачкой: на следующей проверке они уже не «только что пропавшие».
    verdict = guard.review(members, DIRECTORY, hints)
    assert verdict['blocked'] == '' and sorted(m['ext'] for m in verdict['dead']) == list(exts)


def test_old_garbage_on_the_station_does_not_block_the_guard():
    """06.12.2026 на станции кроме 6764 стояло ещё 11 удалённых номеров (6360, 6525, 6708 на паузе во
    входящих, восемь — в неработающей очереди 7001). Первая версия с порогом «больше трёх мёртвых
    разом» стояла бы из-за них вечно и не защитила бы от следующего 6764."""
    ghosts = ['6360', '6525', '6708', '6144', '6232', '6239', '6252', '6294', '6313', '6324', '6349', '6764']
    directory = DIRECTORY - {'6708'}
    members = parsed(*[member('3010' if ext in ('6360', '6525', '6708', '6764') else '7001', ext,
                              status=4, paused=int(ext != '6764')) for ext in ghosts])
    guard = queue_guard.Guard()
    hints = {ext: True for ext in ghosts}
    for _ in range(queue_guard.CONFIRM_RUNS - 1):
        assert guard.review(members, directory, hints)['blocked'] == ''
    verdict = guard.review(members, directory, hints)
    assert verdict['blocked'] == ''
    assert sorted(m['ext'] for m in verdict['dead']) == sorted(ghosts), 'и на паузе — тоже мусор'


def test_too_many_dead_numbers_is_reported_not_removed():
    guard = queue_guard.Guard(confirm_runs=1)
    exts = [str(n) for n in range(8000, 8000 + queue_guard.MAX_DEAD_NUMBERS + 1)]
    members = parsed(*[member('3010', ext) for ext in exts])
    verdict = guard.review(members, DIRECTORY, {ext: True for ext in exts})
    assert verdict['dead'] == [] and 'так много не бывает' in verdict['blocked']


def test_should_notice_repeats_rarely():
    guard = queue_guard.Guard(repeat_notice_seconds=3600)
    assert guard.should_notice('static', '3010', 'Local/6764@from-queue/n', 1000)
    assert not guard.should_notice('static', '3010', 'Local/6764@from-queue/n', 2000)
    assert guard.should_notice('static', '3001', 'Local/6764@from-queue/n', 2000)
    assert guard.should_notice('static', '3010', 'Local/6764@from-queue/n', 1000 + 3600)


def test_normalize_mode_defaults_to_report():
    assert queue_guard.normalize_mode('auto') == 'auto'
    assert queue_guard.normalize_mode(' OFF ') == 'off'
    assert queue_guard.normalize_mode(None) == 'report'
    assert queue_guard.normalize_mode('remove-all') == 'report'


# ── в коннекторе ─────────────────────────────────────────────────────────────

class GuardAmi(FakeAmi):
    """AMI станции для сторожа: состав очередей, план набора и уборка."""

    def __init__(self, queue_items, missing_hints=()):
        super().__init__()
        # Копия: пауза меняет участников на месте, а наборы участников общие у тестов модуля.
        self.queue_items = [dict(item) for item in queue_items]
        self.missing_hints = set(missing_hints)
        self.removed = []
        self.remove_reply = {'Response': 'Success', 'Message': 'Removed interface from queue'}
        self.queue_status_complete = True

    def action(self, fields, variables=None, timeout=10):
        name = fields.get('Action')
        if name == 'QueueStatus':
            self.actions.append((dict(fields), {}))
            items = [dict(item) for item in self.queue_items
                     if (fields.get('Queue') is None or item.get('Queue') == fields['Queue'])
                     and (item.get('Queue'), item.get('Location')) not in set(self.removed)]
            return {'Response': 'Success', '_items': items, '_complete': self.queue_status_complete}
        if name == 'ExtensionState':
            self.actions.append((dict(fields), {}))
            if fields['Exten'] in self.missing_hints:
                return {'Response': 'Success', 'Exten': fields['Exten'], 'Context': fields['Context'],
                        'Hint': '', 'Status': '-1', 'StatusText': 'Unknown'}
            return {'Response': 'Success', 'Hint': 'PJSIP/%s' % fields['Exten'], 'Status': '0'}
        if name == 'QueueRemove':
            self.actions.append((dict(fields), {}))
            if self.remove_reply.get('Response') == 'Success':
                self.removed.append((fields['Queue'], fields['Interface']))
            return dict(self.remove_reply)
        if name == 'QueuePause':
            # Как у Asterisk: без Queue — во всех очередях интерфейса; станция запоминает причину.
            self.actions.append((dict(fields), {}))
            for item in self.queue_items:
                if (item.get('Event') == 'QueueMember' and item.get('Location') == fields['Interface']
                        and (fields.get('Queue') is None or item.get('Queue') == fields['Queue'])):
                    paused = fields['Paused'] == 'true'
                    item['Paused'] = '1' if paused else '0'
                    item['PausedReason'] = fields.get('Reason', '') if paused else ''
            return {'Response': 'Success', 'Message': 'Interface paused successfully'}
        return super().action(fields, variables, timeout)


def guard_connector(queue_items, missing_hints=('6764',), directory=DIRECTORY, directory_error=''):
    config = {'portal': 'https://portal.example', 'private_key': PRIVATE_B64, 'key_file': '', 'proxy': '',
              'ca_bundle': '', 'ami_host': '192.0.2.1', 'ami_port': 5038, 'ami_user': 'stats',
              'ami_secret': 'x', 'snapshot_seconds': 60.0, 'recording_lookup': True,
              'heartbeat_file': '', 'stream': True, 'queue_guard': True}
    clock = Clock()
    session, stream_session = FakeSession(), FakeSession()
    fake_ami = GuardAmi(queue_items, missing_hints)
    reads = []

    def read_directory(cfg):
        reads.append(clock.now)
        return (None, directory_error) if directory_error else (set(directory), '')

    connector = pbx_connector.Connector(
        config, session=session, stream_session=stream_session, ami_factory=lambda: fake_ami,
        clock=clock, lines_reader=lambda cfg: ({}, ''), directory_reader=read_directory)
    connector.ensure_ami()
    connector.uplink_once(sleep=lambda s: None)
    session.posts.clear()
    return connector, session, fake_ami, clock, reads


INCIDENT = [params('3010'), member('3010', '6764', status=4, name='Uchebnyi Operator'),
            member('3010', '6739'), params('3001'), member('3001', '6764', status=4), member('3001', '6766')]


def run_checks(connector, clock, times):
    for _ in range(times):
        clock.now += queue_guard.CHECK_SECONDS
        connector.maintain_once()


def removals(fake_ami):
    return [(f['Queue'], f['Interface']) for f, _v in fake_ami.actions if f.get('Action') == 'QueueRemove']


def test_auto_mode_removes_the_dead_number_from_every_queue_after_three_checks():
    connector, session, fake_ami, clock, _reads = guard_connector(INCIDENT)
    connector.guard_mode = 'auto'
    run_checks(connector, clock, 2)
    assert removals(fake_ami) == [], 'две проверки — ещё не приговор'
    run_checks(connector, clock, 1)
    assert sorted(removals(fake_ami)) == [('3001', 'Local/6764@from-queue/n'), ('3010', 'Local/6764@from-queue/n')]
    assert [e['action'] for e in connector.queue_events] == ['removed', 'removed']
    assert 'номера 6764 нет на станции' in connector.queue_events[0]['message']
    # Живые участники не тронуты, в составе для портала мёртвого больше нет.
    members = connector.queues_pending['members']
    assert {(m['queue'], m['ext']) for m in members} == {('3010', '6739'), ('3001', '6766')}
    assert all(m['on_station'] for m in members)
    connector.uplink_once(sleep=lambda s: None)
    payload = session.posts[-1][1]
    assert [e['action'] for e in payload['queue_events']] == ['removed', 'removed']
    assert payload['queues']['mode'] == 'auto'
    assert not connector.queue_events, 'события уходят один раз'


def test_report_mode_without_portal_permission_removes_nothing_and_tells_once():
    connector, _session, fake_ami, clock, _reads = guard_connector(INCIDENT)
    assert connector.guard_mode == 'report', 'пока портал не назвал режим — только сообщать'
    run_checks(connector, clock, 5)
    assert removals(fake_ami) == []
    found = [e for e in connector.queue_events if e['action'] == 'found']
    assert sorted(e['queue'] for e in found) == ['3001', '3010'], 'по одному сообщению на участника'


def test_portal_reply_sets_the_mode_and_old_portal_means_report():
    connector, session, _ami, clock, _reads = guard_connector(INCIDENT)
    session.replies.append(FakeResponse(body={'status': 'ok', 'commands': [], 'queue_guard': 'auto'}))
    connector.sync()
    assert connector.guard_mode == 'auto'
    session.replies.append(FakeResponse(body={'status': 'ok', 'commands': []}))
    connector.sync()
    assert connector.guard_mode == 'report'
    session.replies.append(FakeResponse(body={'status': 'ok', 'commands': [], 'queue_guard': 'off'}))
    connector.sync()
    assert connector.guard_mode == 'off'
    calls = len([a for a in _ami.actions if a[0].get('Action') == 'QueueStatus'])
    run_checks(connector, clock, 3)
    assert len([a for a in _ami.actions if a[0].get('Action') == 'QueueStatus']) == calls, 'off — ни одной проверки'


def test_static_member_is_reported_for_freepbx_not_removed():
    items = [params('3010'), member('3010', '6764', membership='static'), member('3010', '6739')]
    connector, _session, fake_ami, clock, _reads = guard_connector(items)
    connector.guard_mode = 'auto'
    run_checks(connector, clock, 6)
    assert removals(fake_ami) == []
    static = [e for e in connector.queue_events if e['action'] == 'static']
    assert len(static) == 1 and 'FreePBX' in static[0]['message']


def test_station_refusal_is_reported_and_retried_quietly():
    connector, _session, fake_ami, clock, _reads = guard_connector(INCIDENT)
    connector.guard_mode = 'auto'
    fake_ami.remove_reply = {'Response': 'Error', 'Message': 'Unable to remove interface: Not there'}
    run_checks(connector, clock, 5)
    failed = [e for e in connector.queue_events if e['action'] == 'failed']
    assert sorted(e['queue'] for e in failed) == ['3001', '3010']
    assert 'Not there' in failed[0]['message']
    assert len(removals(fake_ami)) == 6, 'попытка на каждой проверке, сообщение — одно'


def test_directory_failure_blocks_removal_and_shows_in_the_snapshot():
    connector, _session, fake_ami, clock, _reads = guard_connector(INCIDENT, directory_error='база станции: timeout')
    connector.guard_mode = 'auto'
    run_checks(connector, clock, 5)
    assert removals(fake_ami) == []
    assert [a for a in fake_ami.actions if a[0].get('Action') == 'ExtensionState'] == []
    snapshot = connector.queues_pending
    assert snapshot['directory'] is None and 'timeout' in snapshot['directory_error']
    assert all(m['on_station'] is None for m in snapshot['members'])


def test_suspect_is_judged_by_a_fresh_directory():
    connector, _session, fake_ami, clock, reads = guard_connector(INCIDENT)
    connector.guard_mode = 'auto'
    run_checks(connector, clock, 1)
    first = len(reads)
    run_checks(connector, clock, 1)
    assert len(reads) == first + 1, 'подозреваемый есть, а справочнику минута — перечитать перед приговором'


def test_incomplete_queue_list_judges_nothing():
    connector, _session, fake_ami, clock, _reads = guard_connector(INCIDENT)
    connector.guard_mode = 'auto'
    fake_ami.queue_status_complete = False
    run_checks(connector, clock, 5)
    assert removals(fake_ami) == []
    assert 'не дошёл целиком' in connector.queues_pending['error']


def test_snapshot_goes_on_change_and_every_five_minutes_not_every_minute():
    items = [params('3010'), member('3010', '6739'), member('3010', '6740')]
    connector, session, fake_ami, clock, _reads = guard_connector(items, missing_hints=())
    run_checks(connector, clock, 1)
    assert connector.queues_pending is not None
    connector.uplink_once(sleep=lambda s: None)
    assert 'queues' in session.posts[-1][1]
    assert connector.queues_pending is None
    session.posts.clear()
    # Пауза после разговора — не повод слать весь состав.
    fake_ami.queue_items[1]['Paused'] = '1'
    run_checks(connector, clock, 1)
    assert connector.queues_pending is None
    # Новый участник — повод.
    fake_ami.queue_items.append(member('3010', '6741'))
    run_checks(connector, clock, 1)
    assert [m['ext'] for m in connector.queues_pending['members']] == ['6739', '6740', '6741']
    connector.uplink_once(sleep=lambda s: None)
    run_checks(connector, clock, 4)
    assert connector.queues_pending is None
    run_checks(connector, clock, 1)
    assert connector.queues_pending is not None, 'раз в 5 минут — даже без изменений'


def test_manual_remove_only_for_a_member_the_connector_has_seen():
    connector, _session, fake_ami, clock, _reads = guard_connector(INCIDENT, missing_hints=())
    run_checks(connector, clock, 1)
    connector.execute({'id': 7, 'kind': 'queue_remove', 'queue': '3010', 'interface': 'Local/6739@from-queue/n',
                       'by': 2})
    assert removals(fake_ami) == [('3010', 'Local/6739@from-queue/n')]
    assert connector.results[-1]['status'] == 'done'
    manual = connector.queue_events[-1]
    assert manual['action'] == 'manual' and manual['by'] == 2 and manual['ext'] == '6739'
    connector.execute({'id': 8, 'kind': 'queue_remove', 'queue': '3010', 'interface': 'SIP/evil'})
    assert connector.results[-1]['status'] == 'failed'
    assert removals(fake_ami) == [('3010', 'Local/6739@from-queue/n')], 'незнакомый интерфейс на станцию не ушёл'


# ── пауза по статусу iCORE (2.2.0) ───────────────────────────────────────────
# 07.12.2026: перерыв, нажатый до входа телефона в FOP2, станция не получила — оператор 31 минуту
# стоял в очередях без паузы, а телефон отбивал каждый входящий; «Поток» в «Исходе» для FOP2 «доступен».

def paused_member(queue, ext, reason, **kw):
    item = member(queue, ext, paused=1, **kw)
    item['PausedReason'] = reason
    return item


def plan_of(items, statuses):
    members, _params = queue_guard.parse_queue_status(items)
    return queue_guard.icore_pause_plan(members, statuses)


def test_icore_statuses_are_aged_and_a_silent_portal_is_not_trusted():
    raw = {'6752': ['перерыв', 100], 'bad': ['готов', 1], '6739': ['готов', 'x'], '6740': ['', 3], '6741': ['готов']}
    assert queue_guard.normalize_icore_statuses(raw, 1000.0, 1010.0) == {'6752': ('перерыв', 110.0)}
    assert queue_guard.normalize_icore_statuses(raw, 1000.0, 1000.0 + queue_guard.ICORE_STATUSES_MAX_AGE + 1) == {}
    assert queue_guard.normalize_icore_statuses(None, 1000.0, 1001.0) == {}
    assert queue_guard.normalize_icore_statuses(raw, None, 1001.0) == {}


def test_operator_on_break_left_free_is_paused_in_all_queues_at_once():
    items = [member('3010', '6752'), member('3034', '6752'), member('3010', '6739')]
    plan = plan_of(items, {'6752': ('перерыв', 40), '6739': ('готов', 600)})
    assert [(row['ext'], status) for row, status in plan['pause']] == [('6752', 'перерыв')]
    assert sorted(plan['pause'][0][0]['unpaused']) == ['3010', '3034']
    assert plan['unpause'] == []


@pytest.mark.parametrize('items, statuses', [
    # FOP2 ещё может поставить паузу сам — сторож с ним не гоняется.
    ([member('3010', '6752')], {'6752': ('перерыв', queue_guard.ICORE_PAUSE_GRACE_SECONDS - 1)}),
    # В разговоре или телефон звонит — не пауза.
    ([member('3010', '6752', in_call=1)], {'6752': ('перерыв', 600)}),
    ([member('3010', '6752', status=queue_guard.DEVICE_INUSE)], {'6752': ('тренинг', 600)}),
    ([member('3010', '6752', status=queue_guard.DEVICE_RINGING)], {'6752': ('тренинг', 600)}),
    # Уже на паузе FOP2 — ставить нечего.
    ([paused_member('3010', '6752', 'Break'), paused_member('3034', '6752', 'Break')], {'6752': ('перерыв', 600)}),
    # Статуса нет (нет iCORE Phone) — номер не трогается; «готов», «занят», «соединение» — не повод.
    ([member('3010', '6651')], {}),
    ([member('3010', '6752')], {'6752': ('готов', 600)}),
    ([member('3010', '6752')], {'6752': ('занят', 600)}),
    ([member('3010', '6752')], {'6752': ('соединение', 600)}),
    # Статичный участник (вписан в FreePBX) и чужой интерфейс — не трогаются.
    ([member('3010', '6752', membership='static')], {'6752': ('перерыв', 600)}),
    ([member('3010', '6752', interface='SIP/trunk-6752')], {'6752': ('перерыв', 600)}),
])
def test_never_paused(items, statuses):
    assert plan_of(items, statuses)['pause'] == []


def test_break_that_reached_only_some_queues_is_completed():
    items = [paused_member('3010', '6752', 'Break'), member('3034', '6752')]
    plan = plan_of(items, {'6752': ('перерыв', 600)})
    assert [row['unpaused'] for row, _ in plan['pause']] == [['3034']]


@pytest.mark.parametrize('status', sorted(queue_guard.ICORE_PAUSE_STATUSES))
def test_every_do_not_disturb_status_pauses(status):
    assert len(plan_of([member('3010', '6781')], {'6781': (status, 600)})['pause']) == 1


def test_only_its_own_pause_is_lifted_when_the_phone_is_ready_again():
    ours = queue_guard.icore_pause_reason('перерыв')
    assert ours == 'iCORE: перерыв'
    items = [paused_member('3010', '6752', ours), paused_member('3034', '6752', ours),
             paused_member('3010', '6739', 'Break'), paused_member('3010', '6740', 'Wrapup')]
    statuses = {'6752': ('готов', 60), '6739': ('готов', 600), '6740': ('готов', 600)}
    plan = plan_of(items, statuses)
    assert [row['ext'] for row, _ in plan['unpause']] == ['6752'], 'паузы FOP2 сторож не снимает'
    assert plan['pause'] == []
    early = plan_of(items, {'6752': ('готов', queue_guard.ICORE_UNPAUSE_GRACE_SECONDS - 1)})
    assert early['unpause'] == []
    still_away = plan_of(items, {'6752': ('перерыв', 600)})
    assert still_away == {'pause': [], 'unpause': []}


def test_no_answer_counts_only_full_rings_in_a_row():
    watch = queue_guard.NoAnswerWatch()
    iface = 'Local/6651@from-queue/n'
    for _ in range(5):
        assert watch.ring_no_answer(iface, '6651', 'Eshan Almas', '3010', '0', 100.0) is False, 'отказ «занято» не в счёт'
    assert watch.due(100.0) == []
    assert watch.ring_no_answer(iface, '6651', 'Eshan Almas', '3010', '5000', 101.0) is False
    assert watch.ring_no_answer(iface, '6651', 'Eshan Almas', '3034', '5000', 108.0) is False
    watch.answered(iface)
    assert watch.ring_no_answer(iface, '6651', '', '3010', '5000', 115.0) is False, 'ответил — счёт заново'
    assert watch.ring_no_answer(iface, '6651', '', '3010', '15000', 122.0) is False
    assert watch.ring_no_answer(iface, '6651', '', '3041', '15000', 129.0) is True
    assert watch.due(129.0) == [iface]
    assert watch.info(iface)['queues'] == {'3010', '3041'}
    assert watch.info(iface)['ring_ms'] == 15000
    assert watch.due(129.0 + queue_guard.NOANSWER_RESET_SECONDS + 1) == [], 'давний счёт не в счёт'


def test_no_answer_streak_resets_after_a_long_gap():
    watch = queue_guard.NoAnswerWatch()
    iface = 'Local/6651@from-queue/n'
    watch.ring_no_answer(iface, '6651', '', '3010', '5000', 0.0)
    watch.ring_no_answer(iface, '6651', '', '3010', '5000', 7.0)
    assert watch.ring_no_answer(iface, '6651', '', '3010', '5000', 7.0 + queue_guard.NOANSWER_RESET_SECONDS + 1) is False
    assert watch.info(iface)['count'] == 1


def test_no_answer_removals_are_capped_per_hour():
    watch = queue_guard.NoAnswerWatch(max_per_hour=2)
    watch.done('a', 0.0)
    assert not watch.capped(10.0)
    watch.done('b', 20.0)
    assert watch.capped(30.0)
    assert not watch.capped(3601.0 + 20.0), 'через час предел снова свободен'
    watch.done('c', 4000.0, removed=False)
    assert not watch.capped(4001.0), 'не убранный не в счёт предела'


BREAK_LEFT_FREE = [params('3010'), member('3010', '6752', name='Bayasheva_Yerkenaz'), member('3010', '6739'),
                   params('3034'), member('3034', '6752', name='Bayasheva_Yerkenaz')]


def pauses(fake_ami):
    return [f for f, _v in fake_ami.actions if f.get('Action') == 'QueuePause']


def with_statuses(connector, clock, statuses):
    connector.icore_statuses_raw = {ext: list(value) for ext, value in statuses.items()}
    connector.icore_received_at = clock.now


def checks_with_statuses(connector, clock, times, statuses):
    """Проверки раз в минуту, перед каждой — свежая карта статусов (портал шлёт её в ответе на пачку)."""
    for _ in range(times):
        clock.now += queue_guard.CHECK_SECONDS
        with_statuses(connector, clock, statuses)
        connector.maintain_once()


def test_auto_mode_pauses_an_operator_on_break_the_station_kept_free():
    connector, session, fake_ami, clock, _reads = guard_connector(BREAK_LEFT_FREE)
    connector.guard_mode = 'auto'
    statuses = {'6752': ('перерыв', 120), '6739': ('готов', 300)}
    checks_with_statuses(connector, clock, 1, statuses)
    assert pauses(fake_ami) == [], 'одна проверка — ещё не пауза: карта могла отстать от телефона'
    checks_with_statuses(connector, clock, 1, statuses)
    assert pauses(fake_ami) == [{'Action': 'QueuePause', 'Interface': 'Local/6752@from-queue/n', 'Paused': 'true',
                                 'Reason': 'iCORE: перерыв'}], 'одна пауза на все очереди интерфейса'
    event = next(e for e in connector.queue_events if e['action'] == 'paused')
    assert event['ext'] == '6752' and 'перерыв' in event['message'] and event['name'] == 'Bayasheva_Yerkenaz'
    members = connector.queues_pending['members']
    assert {(m['queue'], m['paused']) for m in members if m['ext'] == '6752'} == {('3010', True), ('3034', True)}
    checks_with_statuses(connector, clock, 3, statuses)
    assert len(pauses(fake_ami)) == 1, 'пауза стоит — второй раз не ставится'


def test_pause_is_lifted_when_the_phone_is_ready_and_fop2_pauses_are_left_alone():
    items = [params('3010'), paused_member('3010', '6752', 'iCORE: перерыв'), paused_member('3010', '6739', 'Break')]
    connector, _session, fake_ami, clock, _reads = guard_connector(items)
    connector.guard_mode = 'auto'
    with_statuses(connector, clock, {'6752': ('готов', 30), '6739': ('готов', 900)})
    run_checks(connector, clock, 1)
    assert pauses(fake_ami) == [{'Action': 'QueuePause', 'Interface': 'Local/6752@from-queue/n', 'Paused': 'false'}]
    assert [e['action'] for e in connector.queue_events] == ['unpaused']


def test_report_mode_only_tells_about_the_break_once():
    connector, _session, fake_ami, clock, _reads = guard_connector(BREAK_LEFT_FREE)
    assert connector.guard_mode == 'report'
    checks_with_statuses(connector, clock, 3, {'6752': ('перерыв', 120)})
    assert pauses(fake_ami) == []
    found = [e for e in connector.queue_events if e['action'] == 'found']
    assert len(found) == 1 and 'только сообщать' in found[0]['message']


def test_stale_statuses_pause_nobody():
    connector, _session, fake_ami, clock, _reads = guard_connector(BREAK_LEFT_FREE)
    connector.guard_mode = 'auto'
    with_statuses(connector, clock, {'6752': ('перерыв', 120)})
    clock.now += queue_guard.ICORE_STATUSES_MAX_AGE
    run_checks(connector, clock, 1)
    assert pauses(fake_ami) == [], 'портал молчит дольше трёх минут — по старой карте не судим'


def test_portal_reply_brings_the_statuses():
    connector, session, _ami, clock, _reads = guard_connector(BREAK_LEFT_FREE)
    session.replies.append(FakeResponse(body={'status': 'ok', 'commands': [], 'queue_guard': 'auto',
                                              'icore': {'statuses': {'6752': ['перерыв', 45]}}}))
    connector.sync()
    assert connector.icore_statuses_raw == {'6752': ['перерыв', 45]}
    assert connector.icore_received_at == clock.now
    session.replies.append(FakeResponse(body={'status': 'ok', 'commands': [], 'queue_guard': 'auto'}))
    connector.sync()
    assert connector.icore_statuses_raw == {'6752': ['перерыв', 45]}, 'карта без статусов не стирает прежнюю'


# 08.12.2026: обе паузы сторожа за первые сутки — операторам, которые 11 и 4 с назад вернулись в «готов»:
# FOP2 снял паузу сразу, а карта статусов от портала была ещё старой («перерыв»).

def test_a_stale_break_right_after_the_return_to_ready_pauses_nobody():
    items = [params('3010'), member('3010', '6726', name='Operator_6726'),
             params('3034'), member('3034', '6726', name='Operator_6726')]
    connector, _session, fake_ami, clock, _reads = guard_connector(items)
    connector.guard_mode = 'auto'
    checks_with_statuses(connector, clock, 1, {'6726': ('перерыв', 52)})
    checks_with_statuses(connector, clock, 3, {'6726': ('готов', 60)})
    assert pauses(fake_ami) == []
    assert [e for e in connector.queue_events if e['action'] in ('paused', 'found', 'blocked')] == []


def test_the_second_check_waits_for_a_map_newer_than_the_first():
    connector, _session, fake_ami, clock, _reads = guard_connector(BREAK_LEFT_FREE)
    connector.guard_mode = 'auto'
    with_statuses(connector, clock, {'6752': ('перерыв', 120)})
    run_checks(connector, clock, 2)
    assert pauses(fake_ami) == [], 'вторая проверка на той же карте — не подтверждение'
    checks_with_statuses(connector, clock, 1, {'6752': ('перерыв', 240)})
    assert len(pauses(fake_ami)) == 1


def test_pause_watch_needs_checks_in_a_row_on_a_fresh_map():
    row = {'interface': 'Local/6752@from-queue/n', 'ext': '6752', 'name': ''}
    planned = [(row, 'перерыв')]
    watch = queue_guard.PauseWatch()
    assert watch.review(planned, 0.0, 60.0)['pause'] == []
    assert watch.review([], 100.0, 120.0) == {'pause': [], 'capped': []}, 'расхождение пропало — счёт заново'
    assert watch.review(planned, 170.0, 180.0)['pause'] == []
    assert watch.review(planned, 200.0, 240.0)['pause'] == [(row, 'перерыв')]
    fresh = queue_guard.ICORE_PAUSE_FRESH_SECONDS
    stale = queue_guard.PauseWatch()
    stale.review(planned, 50.0, 60.0)
    assert stale.review(planned, 60.0 + fresh - 1, 120.0)['pause'] == [], 'карта не новее первой отметки'
    assert stale.review(planned, 60.0 + fresh, 180.0)['pause'] == [(row, 'перерыв')]
    cached = queue_guard.PauseWatch()
    cached.review(planned, 55.0, 60.0)
    assert cached.review(planned, 65.0, 120.0)['pause'] == [], \
        'карта через 5 с после первой отметки могла прийти из кэша портала (10 с) — не новее её'
    silent = queue_guard.PauseWatch()
    silent.review(planned, None, 60.0)
    assert silent.review(planned, None, 120.0)['pause'] == []


def test_a_pause_that_keeps_being_lifted_is_not_fought_over():
    connector, _session, fake_ami, clock, _reads = guard_connector(BREAK_LEFT_FREE)
    connector.guard_mode = 'auto'
    statuses = {'6752': ('перерыв', 120)}
    limit = queue_guard.ICORE_PAUSE_MAX_PER_HOUR

    def phone_lifts_the_pause():
        for item in fake_ami.queue_items:
            if item.get('Location') == 'Local/6752@from-queue/n':
                item['Paused'], item['PausedReason'] = '0', ''

    for number in range(1, limit + 1):
        checks_with_statuses(connector, clock, 1, statuses)
        assert len(pauses(fake_ami)) == number - 1, 'сняли — снова две проверки подряд, а не сразу'
        checks_with_statuses(connector, clock, 1, statuses)
        assert len(pauses(fake_ami)) == number
        phone_lifts_the_pause()
    checks_with_statuses(connector, clock, 4, statuses)
    assert len(pauses(fake_ami)) == limit, 'паузу снимают — больше предела за час не ставит'
    blocked = [e for e in connector.queue_events if e['action'] == 'blocked']
    assert len(blocked) == 1 and blocked[0]['ext'] == '6752' and 'больше не ставлю' in blocked[0]['message']
    assert blocked[0]['name'] == 'Bayasheva_Yerkenaz'
    clock.now += 3600
    checks_with_statuses(connector, clock, 2, statuses)
    assert len(pauses(fake_ami)) == limit + 1, 'через час — снова можно'


def ring_no_answer(connector, ext, queue, ring_ms='5000', name='Eshan Almas'):
    connector.on_event({'Event': 'AgentRingNoAnswer', 'Queue': queue, 'Interface': 'Local/%s@from-queue/n' % ext,
                        'MemberName': name, 'RingTime': str(ring_ms), 'Channel': 'PJSIP/+77475777778-00001',
                        'Uniqueid': '1796629144.1', 'Linkedid': '1796629144.1'})


NO_ANSWER = [params('3010'), member('3010', '6651', name='Eshan Almas'), member('3010', '6741'),
             params('3034'), member('3034', '6651', name='Eshan Almas')]


def test_number_that_rings_and_never_answers_is_removed_from_every_queue():
    connector, session, fake_ami, clock, _reads = guard_connector(NO_ANSWER)
    connector.guard_mode = 'auto'
    run_checks(connector, clock, 1)            # состав очередей известен
    for _ in range(2):
        ring_no_answer(connector, '6651', '3010')
    connector.maintain_once()
    assert removals(fake_ami) == [], 'два раза — ещё не приговор'
    ring_no_answer(connector, '6651', '3010')
    connector.maintain_once()
    assert sorted(removals(fake_ami)) == [('3010', 'Local/6651@from-queue/n'), ('3034', 'Local/6651@from-queue/n')]
    event = next(e for e in connector.queue_events if e['action'] == 'removed')
    assert event['ext'] == '6651' and 'не взял трубку' in event['message'] and event['name'] == 'Eshan Almas'
    kinds = [f.get('Action') for f, _v in fake_ami.actions]
    last_remove = max(i for i, kind in enumerate(kinds) if kind == 'QueueRemove')
    assert 'QueueStatus' in kinds[last_remove:], 'состав пересматривается в том же такте'
    assert {(m['queue'], m['ext']) for m in connector.queues_pending['members']} == {('3010', '6741')}
    connector.maintain_once()
    assert len(removals(fake_ami)) == 2, 'убран один раз'


def test_busy_rejections_and_answers_never_remove():
    connector, _session, fake_ami, clock, _reads = guard_connector(NO_ANSWER)
    connector.guard_mode = 'auto'
    run_checks(connector, clock, 1)
    for _ in range(6):
        ring_no_answer(connector, '6651', '3010', ring_ms='0')
    ring_no_answer(connector, '6651', '3010')
    ring_no_answer(connector, '6651', '3010')
    connector.on_event({'Event': 'AgentConnect', 'Queue': '3010', 'Interface': 'Local/6651@from-queue/n',
                        'MemberName': 'Eshan Almas', 'HoldTime': '3', 'Channel': 'PJSIP/+77475777778-00002',
                        'Uniqueid': '1796629144.2', 'Linkedid': '1796629144.2'})
    ring_no_answer(connector, '6651', '3010')
    connector.maintain_once()
    assert removals(fake_ami) == []


def test_report_mode_and_the_hourly_cap_only_tell():
    connector, _session, fake_ami, clock, _reads = guard_connector(NO_ANSWER)
    run_checks(connector, clock, 1)
    for _ in range(3):
        ring_no_answer(connector, '6651', '3010')
    connector.maintain_once()
    assert removals(fake_ami) == []
    assert [e['action'] for e in connector.queue_events if 'не взял' in e['message']] == ['found']
    connector.guard_mode = 'auto'
    connector.noanswer.removals.extend([clock.now] * queue_guard.NOANSWER_MAX_PER_HOUR)
    for _ in range(3):
        ring_no_answer(connector, '6651', '3010')
    connector.maintain_once()
    assert removals(fake_ami) == []
    blocked = [e for e in connector.queue_events if e['action'] == 'blocked']
    assert blocked and 'похоже на сбой станции' in blocked[0]['message']


# ── входящие очереди — только разрешённым (2.2.0) ───────────────────────────
# Владелец 07.12.2026: «для всех кроме основы рег в очереди входа полностью должен быть закрыт».

ALLOWED = {'exts': ['6725', '6739', '6749', '6750', '6766', '6767', '6661'], 'queues': ['3010', '3034', '3040']}


def test_allow_list_is_trusted_only_fresh_and_plausible():
    assert queue_guard.normalize_queue_allow(ALLOWED, 100.0, 110.0) == {
        'exts': set(ALLOWED['exts']), 'queues': {'3010', '3034', '3040'}}
    assert queue_guard.normalize_queue_allow(ALLOWED, 100.0, 100.0 + queue_guard.ALLOW_MAX_AGE + 1) is None
    assert queue_guard.normalize_queue_allow({'exts': ['6725', '6739'], 'queues': ['3010']}, 100.0, 101.0) is None, \
        'два номера на весь отдел — сбой списка, а не «никому нельзя»'
    assert queue_guard.normalize_queue_allow({'exts': ALLOWED['exts'], 'queues': []}, 100.0, 101.0) is None
    assert queue_guard.normalize_queue_allow({'exts': ['x', 'y', 'z', '6725']}, 100.0, 101.0) is None
    assert queue_guard.normalize_queue_allow(None, 100.0, 101.0) is None


def test_unallowed_are_only_strangers_in_inbound_queues():
    allow = queue_guard.normalize_queue_allow(ALLOWED, 0.0, 0.0)
    members, _params = queue_guard.parse_queue_status([
        member('3010', '6739'), member('3010', '6781'), member('3010', '6360', paused=1),
        member('3034', '6651', in_call=1),                         # в разговоре — не сейчас
        member('7001', '6144'),                                   # не входящая очередь ОП
        member('3010', '6661'),                                   # верификатор с включённым FOP2 — разрешён
        member('3040', '6461', membership='static'),
        member('3010', '9999', interface='SIP/external-trunk'),   # чужая схема — не судим
    ])
    found = queue_guard.unallowed(members, allow, {'3010', '3034', '3040', '7001'})
    assert sorted((m['queue'], m['ext']) for m in found) == [('3010', '6360'), ('3010', '6781'), ('3040', '6461')]
    assert queue_guard.unallowed(members, None) == []


def test_allow_watch_confirms_on_the_second_check_and_caps_mass_removal():
    allow = queue_guard.normalize_queue_allow(ALLOWED, 0.0, 0.0)
    members, _ = queue_guard.parse_queue_status([member('3010', '6781'), member('3034', '6781')])
    watch = queue_guard.AllowWatch()
    found = queue_guard.unallowed(members, allow)
    assert watch.review(found) == {'remove': [], 'blocked': ''}, 'одна проверка — ещё не приговор'
    assert len(watch.review(found)['remove']) == 2
    assert watch.review([]) == {'remove': [], 'blocked': ''} and watch.streak == {}, 'пропал — счёт заново'
    many = queue_guard.parse_queue_status([member('3010', str(6800 + i)) for i in range(queue_guard.ALLOW_MAX_REMOVALS + 1)])[0]
    found = queue_guard.unallowed(many, allow)
    watch.review(found)
    verdict = watch.review(found)
    assert verdict['remove'] == [] and 'сбой списка' in verdict['blocked']


# ── два отдела на станции (2.3.0, перенос СЗоВ с Oktell) ────────────────────

TWO_DEPARTMENTS = dict(ALLOWED, zones=[{'name': 'СЗоВ', 'exts': ['1001', '1002', '1003'], 'queues': ['3101', '3102']}])


def test_each_department_has_its_own_list():
    allow = queue_guard.normalize_queue_allow(TWO_DEPARTMENTS, 0.0, 0.0)
    members, _params = queue_guard.parse_queue_status([
        member('3010', '6739'), member('3101', '1001'),           # оба у себя
        member('3101', '6739'),                                   # продавец в очереди водителей
        member('3010', '1002'),                                   # оператор СЗоВ в очереди ОП
        member('3101', '1099'),                                   # ничей номер
        member('3102', '6725', in_call=1),                        # в разговоре — не сейчас
    ])
    found = queue_guard.unallowed(members, allow, {'3010', '3101', '3102'})
    assert sorted((m['queue'], m['ext'], (m.get('foreign') or {}).get('ext_of')) for m in found) == [
        ('3010', '1002', 'СЗоВ'), ('3101', '1099', None), ('3101', '6739', 'ОП')]
    assert 'отдела «ОП»' in queue_guard.unallowed_reason(next(m for m in found if m['ext'] == '6739'))


def test_broken_zone_is_skipped_and_short_list_judges_only_known_strangers():
    allow = queue_guard.normalize_queue_allow(dict(ALLOWED, zones=[None, {'name': '', 'queues': ['3101']}, {
        'name': 'СЗоВ', 'exts': ['1001'], 'queues': ['3101']}]), 0.0, 0.0)
    assert [zone['name'] for zone in allow['zones']] == ['СЗоВ']
    members, _params = queue_guard.parse_queue_status([member('3101', '1002'), member('3101', '6739')])
    # Номера СЗоВ ещё не раздали (список короче трёх): своих не выгоняем, продавца — да.
    assert [m['ext'] for m in queue_guard.unallowed(members, allow)] == ['6739']


def test_a_crowd_from_the_other_department_is_removed_at_once():
    """Перечитка FOP2 ставит в очереди СЗоВ всю «Основу» разом: предел на десять номеров оставил бы
    водителей продавцам."""
    sellers = [str(6700 + index) for index in range(queue_guard.ALLOW_MAX_REMOVALS + 15)]
    allow = queue_guard.normalize_queue_allow(dict(TWO_DEPARTMENTS, exts=sellers), 0.0, 0.0)
    unknown = [member('3101', str(5800 + index)) for index in range(queue_guard.ALLOW_MAX_REMOVALS + 1)]
    members, _params = queue_guard.parse_queue_status([member('3101', ext) for ext in sellers] + unknown)
    watch = queue_guard.AllowWatch()
    found = queue_guard.unallowed(members, allow)
    watch.review(found)
    verdict = watch.review(found)
    assert sorted(m['ext'] for m in verdict['remove']) == sellers
    assert 'сбой списка' in verdict['blocked'], 'неопознанных больше десяти — их не трогаем'
    assert all(key[1].startswith('Local/67') for key in watch.streak), 'неопознанные считаются заново'


def test_connector_clears_strangers_of_both_departments():
    rows = [params('3010'), member('3010', '6739'), member('3010', '1002', name='Operator_Szov'),
            params('3101'), member('3101', '1001'), member('3101', '6739', name='Seller_Osnova')]
    connector, _session, fake_ami, clock, _reads = guard_connector(rows, missing_hints=())
    connector.guard_mode = 'auto'
    with_allow(connector, clock, TWO_DEPARTMENTS)
    run_checks(connector, clock, 2)
    assert sorted(removals(fake_ami)) == [('3010', 'Local/1002@from-queue/n'), ('3101', 'Local/6739@from-queue/n')]
    removed = {e['ext']: e['message'] for e in connector.queue_events if e['action'] == 'removed'}
    assert 'это номер отдела «СЗоВ», в очередях «ОП» он не принимает' in removed['1002']
    assert 'это номер отдела «ОП», в очередях «СЗоВ» он не принимает' in removed['6739']


STRANGERS = [params('3010'), member('3010', '6739'), member('3010', '6781', name='Yermukhanova_Amina'),
             member('3010', '6360', paused=1, name='d.nagashibaeva'),
             params('3034'), member('3034', '6739'), member('3034', '6781', name='Yermukhanova_Amina'),
             params('3040'), member('3040', '6461', membership='static', name='Temirlan_Rustemkhan'),
             params('7001'), member('7001', '6144')]


def with_allow(connector, clock, allow=ALLOWED):
    connector.allow_raw = dict(allow)
    connector.allow_received_at = clock.now


def test_auto_mode_removes_numbers_icore_does_not_allow_from_inbound_queues():
    connector, session, fake_ami, clock, _reads = guard_connector(STRANGERS, missing_hints=())
    connector.guard_mode = 'auto'
    with_allow(connector, clock)
    run_checks(connector, clock, 1)
    assert removals(fake_ami) == [], 'первая проверка — ещё не приговор'
    run_checks(connector, clock, 1)
    assert sorted(removals(fake_ami)) == [('3010', 'Local/6360@from-queue/n'), ('3010', 'Local/6781@from-queue/n'),
                                          ('3034', 'Local/6781@from-queue/n')]
    removed = {e['ext']: e for e in connector.queue_events if e['action'] == 'removed'}
    assert set(removed) == {'6360', '6781'} and 'разрешает входящие очереди' in removed['6781']['message']
    assert removed['6781']['name'] == 'Yermukhanova_Amina'
    static = [e for e in connector.queue_events if e['action'] == 'static']
    assert [e['ext'] for e in static] == ['6461'] and 'FreePBX' in static[0]['message']
    members = connector.queues_pending['members']
    assert {(m['queue'], m['ext']) for m in members} == {('3010', '6739'), ('3034', '6739'), ('3040', '6461'),
                                                         ('7001', '6144')}, '7001 — не входящая очередь ОП'


def test_report_mode_and_a_silent_portal_remove_nobody():
    connector, _session, fake_ami, clock, _reads = guard_connector(STRANGERS, missing_hints=())
    with_allow(connector, clock)
    run_checks(connector, clock, 3)
    assert removals(fake_ami) == []
    found = [e for e in connector.queue_events if e['action'] == 'found']
    assert sorted(e['ext'] for e in found) == ['6360', '6781'], 'по одному сообщению на номер'
    connector, _session, fake_ami, clock, _reads = guard_connector(STRANGERS, missing_hints=())
    connector.guard_mode = 'auto'
    with_allow(connector, clock)
    clock.now += queue_guard.ALLOW_MAX_AGE
    run_checks(connector, clock, 3)
    assert removals(fake_ami) == [], 'список от портала устарел — не судим'


def test_portal_reply_brings_the_allow_list():
    connector, session, _ami, clock, _reads = guard_connector(STRANGERS, missing_hints=())
    session.replies.append(FakeResponse(body={'status': 'ok', 'commands': [], 'queue_guard': 'auto',
                                              'queue_allow': ALLOWED}))
    connector.sync()
    assert connector.allow_raw == ALLOWED and connector.allow_received_at == clock.now
