# -*- coding: utf-8 -*-
"""Пульс iCORE Phone — чистые правила (phone_control/rules.py): ни базы, ни сети."""
from datetime import datetime, timedelta, timezone

from phone_control import rules

T0 = datetime(2026, 12, 3, 7, 0, 0, tzinfo=timezone.utc)


def _device(**kw):
    base = {'device_id': 'A' * 16, 'claimed_at': T0, 'superseded_at': None, 'logged_out_at': None,
            'last_seen_at': T0}
    base.update(kw)
    return base


def test_device_id_accepts_guid_and_rejects_garbage():
    assert rules.clean_device_id('{3F2504E0-4F89-11D3-9A0C-0305E82C3301}') == '{3F2504E0-4F89-11D3-9A0C-0305E82C3301}'
    assert rules.clean_device_id('  3F2504E04F8911D39A0C0305E82C3301 ') == '3F2504E04F8911D39A0C0305E82C3301'
    for bad in (None, '', 'short', 'x' * 65, "1' OR '1'='1", 'abc def ghi jkl'):
        assert rules.clean_device_id(bad) is None


def test_clean_text_drops_control_chars_and_truncates():
    assert rules.clean_text('RM\x0087\r\n', 64) == 'RM87'
    assert rules.clean_text('a' * 100, 10) == 'a' * 10
    assert rules.clean_text(None, 10) == ''


def test_claim_values():
    assert rules.clean_claim('open') == rules.CLAIM_OPEN
    assert rules.clean_claim('RESUME') == rules.CLAIM_RESUME
    assert rules.clean_claim(True) == rules.CLAIM_OPEN
    for value in (None, False, '', 'steal', 1):
        assert rules.clean_claim(value) is None


def test_statuses_known_codes_in_menu_order():
    assert rules.clean_statuses(['break', 'outbound', 'active', 'nope', 'break']) == ['active', 'outbound', 'break']
    assert rules.clean_statuses('active') == []
    assert rules.clean_status('Outbound') == 'outbound'
    assert rules.clean_status('исход') is None
    # Автодозвон телефон показывает, но удалённо его не ставят: это смена SIP-номера.
    assert 'autodial' in rules.STATUS_LABELS and 'autodial' not in rules.COMMANDABLE
    assert 'offline' in rules.COMMANDABLE


def test_heartbeat_and_ttl_are_clamped():
    assert rules.heartbeat_seconds(None) == rules.HEARTBEAT_DEFAULT_SEC
    assert rules.heartbeat_seconds('1') == rules.HEARTBEAT_MIN_SEC
    assert rules.heartbeat_seconds('100000') == rules.HEARTBEAT_MAX_SEC
    assert rules.heartbeat_seconds('мусор') == rules.HEARTBEAT_DEFAULT_SEC
    assert rules.command_ttl_seconds('5') == rules.COMMAND_TTL_MIN_SEC
    assert rules.command_ttl_seconds(None) == rules.COMMAND_TTL_DEFAULT_SEC


def test_online_window_tolerates_two_missed_beats():
    assert rules.online_window_seconds(10) == 30
    assert rules.online_window_seconds(20) == 60
    assert rules.is_online(T0 - timedelta(seconds=29), T0, 10)
    assert not rules.is_online(T0 - timedelta(seconds=31), T0, 10)
    assert not rules.is_online(None, T0, 10)


def test_active_device():
    assert rules.is_active(_device())
    assert not rules.is_active(_device(claimed_at=None))
    assert not rules.is_active(_device(superseded_at=T0))
    assert not rules.is_active(_device(logged_out_at=T0))
    assert not rules.is_active(None)


def test_pick_device_prefers_active_online_then_active_then_latest():
    old_active = _device(device_id='OLDACTIVE01', last_seen_at=T0 - timedelta(hours=1))
    fresh_superseded = _device(device_id='FRESHSUPER1', superseded_at=T0, last_seen_at=T0)
    assert rules.pick_device([fresh_superseded, old_active], T0, 10)['device_id'] == 'OLDACTIVE01'
    live = _device(device_id='LIVEACTIVE1', last_seen_at=T0 - timedelta(seconds=5))
    assert rules.pick_device([old_active, live, fresh_superseded], T0, 10)['device_id'] == 'LIVEACTIVE1'
    assert rules.pick_device([fresh_superseded], T0, 10)['device_id'] == 'FRESHSUPER1'
    assert rules.pick_device([], T0, 10) is None


def test_event_gate_lets_old_phones_and_history_through():
    # Пульса не было (телефон до 3.22.73 или первый запрос после запуска) — пускаем, как раньше.
    assert rules.event_allowed(None, T0)
    # Рабочий компьютер — пускаем всё.
    assert rules.event_allowed(_device(), T0 + timedelta(hours=1))
    superseded = _device(superseded_at=T0)
    # Очередь на диске досылает то, что случилось ДО вытеснения, — это его история.
    assert rules.event_allowed(superseded, T0 - timedelta(seconds=1))
    # После вытеснения — уже не его: статус ведёт другой компьютер.
    assert not rules.event_allowed(superseded, T0)
    assert not rules.event_allowed(superseded, T0 + timedelta(minutes=5))
    # Не событие (настройки) с вытесненного — нет.
    assert not rules.event_allowed(superseded, None)


def test_command_state():
    pending = {'result': '', 'expires_at': T0 + timedelta(minutes=2), 'delivered_at': None}
    assert rules.command_state(pending, T0) == 'pending'
    assert rules.command_state(dict(pending, delivered_at=T0), T0) == 'delivered'
    assert rules.command_state(pending, T0 + timedelta(minutes=2)) == rules.RESULT_EXPIRED
    assert rules.command_state(dict(pending, result='ok'), T0 + timedelta(hours=1)) == 'ok'


def test_parse_acks_skips_garbage():
    acks = rules.parse_acks([{'id': 5, 'ok': True}, {'id': '7', 'ok': 0, 'text': 'нет статуса\n'},
                             {'id': 'x'}, {'id': -1}, 'мусор', {'ok': True}])
    assert acks == [(5, True, ''), (7, False, 'нет статуса')]
    assert rules.parse_acks('нет') == []
    assert len(rules.parse_acks([{'id': i + 1, 'ok': True} for i in range(50)])) == 20


def test_describe_command():
    assert rules.describe_command('logout', None) == 'Выйти из iCORE Phone'
    assert rules.describe_command('set_status', 'break') == 'Статус «Перерыв»'
