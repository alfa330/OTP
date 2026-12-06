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
        self.queue_items = queue_items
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
