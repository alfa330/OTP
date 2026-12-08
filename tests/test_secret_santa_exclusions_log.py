# -*- coding: utf-8 -*-
"""«Тайный Санта»: «убрать из игры» и журнал изменений (владелец 08.12.2026).

«В разделе тайный санта сделать так, чтобы я и Руслан могли удалять некоторых
сотрудников, чтобы в будущем они не участвовали в жеребьёвке и т. д., так же
добавить журнал изменений, что я и Руслан, так же Ару могли всё видеть». Ответы
на вопросы: убран — только в этом году; журнал у Ару — только СЗоВ; в журнале —
всё (действия ведущих и участников). Затем (тот же день): «все что есть у сзов
сделать и у других, доступы будут у руководителей и у нас с русланом» — убирать и
читать журнал своей группы может руководитель любого отдела.

База — та же в памяти, что у tests/test_secret_santa.py (FakeStore): убранный
выпадает из состава так же, как в roster_sql. Настоящий SQL — в
tests/test_secret_santa_postgres.py. Люди выдуманы.
"""
import random
import unittest
import unittest.mock
from datetime import date, datetime

from secret_santa import access, report, routes, service
from tests import test_secret_santa as base

SEASON = base.SEASON
TODAY, DRAW_DAY = base.TODAY, base.DRAW_DAY
OWNER, RUSLAN, ARU = 448, 2, 1

try:
    from flask import Flask
except ImportError:  # pragma: no cover
    Flask = None


def _ctx(user_id, role='operator', **extra):
    ctx = {'user_id': user_id, 'role': role, 'status': 'working', 'department_id': 5, 'department_enabled': True,
           'in_roster': True, 'headed_department_ids': [], 'headed_enabled_ids': [], 'enabled_department_ids': [5]}
    ctx.update(extra)
    return ctx


class ExclusionAccessTests(unittest.TestCase):
    def test_heads_owner_and_ruslan_remove(self):
        self.assertEqual(access.LEAD_USER_IDS, (OWNER, RUSLAN))
        self.assertTrue(access.can_exclude(_ctx(OWNER, 'super_admin'), 5))
        self.assertTrue(access.can_exclude(_ctx(RUSLAN, 'super_admin'), 7))
        # Руководитель — в своей группе (Ару и любой другой), не в чужой.
        for head in (ARU, 40):
            self.assertTrue(access.can_exclude(_ctx(head, 'sv', headed_enabled_ids=[5]), 5))
            self.assertFalse(access.can_exclude(_ctx(head, 'sv', headed_enabled_ids=[5]), 6))
        self.assertFalse(access.can_exclude(_ctx(40, 'sv', headed_department_ids=[5]), 5))     # отдел не в игре
        # Остальные супер-админы и участники — нет.
        self.assertFalse(access.can_exclude(_ctx(50, 'super_admin'), 5))
        self.assertFalse(access.can_exclude(_ctx(3), 5))
        # Номер учётки без открытого учёта отдела права не даёт.
        self.assertFalse(access.can_exclude(_ctx(OWNER, 'operator'), 5))
        self.assertFalse(access.can_exclude(_ctx(OWNER, 'super_admin'), None))
        self.assertFalse(access.can_exclude(None, 5))

    def test_log_owner_and_ruslan_everything_heads_their_group(self):
        self.assertEqual(access.log_department_ids(_ctx(OWNER, 'super_admin')), None)
        self.assertEqual(access.log_department_ids(_ctx(RUSLAN, 'super_admin')), None)
        self.assertEqual(access.log_department_ids(_ctx(ARU, 'sv', headed_enabled_ids=[5])), [5])
        self.assertEqual(access.log_department_ids(_ctx(40, 'sv', headed_enabled_ids=[6, 9])), [6, 9])
        # «Только СЗоВ»: даже будь Ару супер-админом — её группа, а не все отделы.
        self.assertEqual(access.log_department_ids(_ctx(ARU, 'super_admin', headed_enabled_ids=[5])), [5])
        self.assertEqual(access.log_department_ids(_ctx(ARU, 'sv')), [])
        for ctx in (_ctx(50, 'super_admin'), _ctx(40, 'sv', headed_department_ids=[5]), _ctx(3), None):
            self.assertEqual(access.log_department_ids(ctx), [])
            self.assertFalse(access.can_view_log(ctx))
        self.assertTrue(access.can_view_log(_ctx(OWNER, 'super_admin')))
        self.assertTrue(access.can_view_log(_ctx(40, 'sv', headed_enabled_ids=[5])))
        # Владелец портала не супер-админ (так не бывает, но правило не должно открыть всё) — свои отделы.
        self.assertEqual(access.log_department_ids(_ctx(OWNER, 'sv', headed_enabled_ids=[9])), [9])

    def test_preset_lines_only_where_the_viewer_presets(self):
        self.assertEqual(access.log_preset_department_ids(_ctx(OWNER, 'super_admin')), [5])
        self.assertEqual(access.log_preset_department_ids(_ctx(ARU, 'sv', headed_enabled_ids=[5])), [5])
        self.assertEqual(access.log_preset_department_ids(_ctx(40, 'sv', headed_enabled_ids=[5])), [5])
        self.assertEqual(access.log_preset_department_ids(
            _ctx(40, 'sv', headed_enabled_ids=[6], enabled_department_ids=[5, 6])), [6])
        self.assertEqual(access.log_preset_department_ids(_ctx(50, 'super_admin')), [])
        self.assertEqual(access.log_preset_department_ids(_ctx(OWNER, 'super_admin', enabled_department_ids=[])), [])


class _Base(base.StoreTestCase):
    """Отдел 5 — СЗоВ: 1–4 участники (1 — Ару, она же глава отдела), 448 — владелец
    портала, 50 — другой супер-админ, 41 — глава отдела 6."""

    def setUp(self):
        super().setUp()
        self.store.departments[5]['code'] = 'szov'
        self.store.departments[5]['head'] = ARU
        self.store.add(OWNER, department_id=None, role='super_admin', name='Владелец Портала')
        self.store.add(50, department_id=None, role='super_admin', name='Другой Админ')
        self.store.add(41, department_id=6, role='sv', name='Глава Шестого')
        self.store.departments[6]['head'] = 41
        self.store.enabled.add((SEASON, 6))
        self.store.schedules[(SEASON, 5)]['gift_limit'] = 5000

    def exclude(self, user_id, excluded=True, who=OWNER, today=TODAY, department_id=5):
        return service.set_excluded(None, self.me(who), season=SEASON, today=today, department_id=department_id,
                                    user_id=user_id, excluded=excluded)

    def refused(self, call, code, status=409):
        with self.assertRaises(service.SantaError) as error:
            call()
        self.assertEqual((error.exception.code, error.exception.status), (code, status))

    def people(self, who=OWNER, today=TODAY, department_id=5):
        return service.department_people(None, self.me(who), season=SEASON, department_id=department_id, today=today)


class ExclusionTests(_Base):
    def test_removed_person_is_out_of_the_game(self):
        self.join_all(1, 2, 3, 4)
        self.exclude(4)
        self.assertNotIn(4, self.store.load_members(None, SEASON, 5))
        me = self.me(4)
        self.assertFalse(me['department_enabled'] or me['in_roster'])
        self.assertFalse(access.can_open_section(me))
        self.refused(lambda: self.join(4), 'SANTA_NOT_IN_GAME')
        self.refused(lambda: self.draw(4), 'SANTA_NOT_IN_GAME')
        view = self.people()
        self.assertEqual([p['id'] for p in view['people']], [1, 2, 3])
        self.assertEqual(view['counts']['joined'], 3)
        self.assertEqual([(p['id'], p['removed']['by_name']) for p in view['removed']], [(4, 'Владелец Портала')])
        self.assertIs(view['exclude'], True)
        self.assertEqual(self.store.actions(), [('exclude', OWNER, 4, None, {'joined': True})])
        # Колокол и рассылка дня жеребьёвки его не видят.
        self.assertIsNone(self.store.draw_reminder_state(None, SEASON, 4))
        self.store.users[4]['telegram_id'] = 9004
        self.assertNotIn(4, [r['user_id'] for r in self.store.draw_announcement_recipients(None, SEASON, [5])])

    def test_his_name_never_drops_and_his_santa_draws_another(self):
        self.join_all(1, 2, 3, 4)
        self.store.pairs = [[SEASON, 5, 1, 2], [SEASON, 5, 2, 4], [SEASON, 5, 3, 1]]
        self.exclude(4)
        self.assertEqual(self.store.actions('exclude'), [('exclude', OWNER, 4, None, {'joined': True, 'santa_id': 2})])
        self.assertEqual(self.screen(2, today=DRAW_DAY)['pair']['state'], 'gone')
        row = {p['id']: p for p in self.people(today=DRAW_DAY)['people']}[2]
        self.assertEqual((row['pair'], row['receiver']['in_game']), ('gone', False))
        self.assertEqual(self.draw(2, replace=True), {'drawn': True})
        self.assertEqual(sorted(map(tuple, self.store.pairs)), [(SEASON, 5, 1, 2), (SEASON, 5, 2, 3), (SEASON, 5, 3, 1)])
        self.assertEqual(self.store.actions('draw'), [('draw', 2, 2, 3, {'replace': True, 'before_id': 4})])

    def test_his_own_pair_is_cleared_at_the_next_draw(self):
        self.join_all(1, 2, 3, 4)
        self.store.pairs = [[SEASON, 5, 4, 1]]
        self.exclude(4)
        self.assertEqual(self.store.actions('exclude')[0][4], {'joined': True, 'receiver_id': 1})
        row = {p['id']: p for p in self.people(today=DRAW_DAY)['people']}[1]
        self.assertEqual((row['has_santa'], row['santa']['in_game']), (False, False))
        self.draw(2, seed=1)
        self.assertNotIn([SEASON, 5, 4, 1], self.store.pairs)
        self.assertEqual(self.store.actions('pair_cleared'), [('pair_cleared', None, 4, 1, {'reason': 'left'})])

    def test_restore_before_anything_happened_keeps_everything(self):
        self.join_all(1, 2, 3, 4)
        self.store.pairs = [[SEASON, 5, 4, 1], [SEASON, 5, 1, 4]]
        self.exclude(4)
        self.exclude(4, excluded=False)
        self.assertIn(4, self.store.load_members(None, SEASON, 5))
        self.assertEqual(len(self.store.pairs), 2)
        self.assertEqual(self.people(today=DRAW_DAY)['removed'], [])
        self.assertEqual([a[0] for a in self.store.actions()], ['exclude', 'restore'])

    def test_restore_during_the_draw_needs_room(self):
        self.join_all(1, 2, 3, 4)
        self.exclude(4, today=DRAW_DAY)
        for uid in (1, 2, 3):
            self.draw(uid, seed=uid)
        # Все уже вытянули: вернувшись, он остался бы без Санты и без подопечного.
        self.refused(lambda: self.exclude(4, excluded=False, today=DRAW_DAY), 'SANTA_RESTORE_NO_PAIR')

    def test_restore_during_the_draw_while_someone_still_draws(self):
        self.join_all(1, 2, 3, 4)
        self.exclude(4, today=DRAW_DAY)
        self.draw(1, seed=1)
        self.exclude(4, excluded=False, today=DRAW_DAY)
        for uid in (2, 3, 4):
            self.assertEqual(self.draw(uid, seed=uid), {'drawn': True})
        pairs = dict((g, r) for _s, _d, g, r in self.store.pairs)
        self.assertEqual(sorted(pairs), [1, 2, 3, 4])
        self.assertEqual(sorted(pairs.values()), [1, 2, 3, 4])

    def test_not_joined_person_comes_back_any_day(self):
        self.join_all(1, 2, 3)
        self.exclude(4, today=DRAW_DAY)
        for uid in (1, 2, 3):
            self.draw(uid, seed=uid)
        self.exclude(4, excluded=False, today=DRAW_DAY)
        self.assertIn(4, self.store.load_members(None, SEASON, 5))

    def test_rights_and_wrong_people(self):
        self.join_all(1, 2, 3)
        for who in (50, 41, 3):                     # другой супер-админ, глава другого отдела, участник
            self.refused(lambda: self.exclude(3, who=who), 'SANTA_EXCLUDE_FORBIDDEN', 403)
        self.refused(lambda: self.exclude(41), 'SANTA_EXCLUDE_NOT_MEMBER', 404)          # не из отдела 5
        self.refused(lambda: self.exclude(3, excluded=False), 'SANTA_EXCLUDE_NOT_REMOVED', 404)
        self.exclude(3)
        self.refused(lambda: self.exclude(3, excluded=False, department_id=6), 'SANTA_EXCLUDE_NOT_REMOVED', 404)
        self.refused(lambda: self.exclude(3), 'SANTA_EXCLUDE_NOT_MEMBER', 404)            # уже убран
        self.assertEqual(len(self.store.actions()), 1)

    def test_heads_remove_in_their_group_other_admins_only_see(self):
        """08.12.2026 «доступы будут у руководителей»: Ару убирает и возвращает в своей
        группе, глава отдела 6 — в своей; другой супер-админ только видит, кого убрали."""
        self.join_all(1, 2, 3)
        self.exclude(3, who=ARU)
        view = self.people(who=ARU)
        self.assertEqual(([p['id'] for p in view['removed']], view['exclude']), ([3], True))
        self.assertEqual(view['removed'][0]['removed']['by_name'], 'Сотрудник 1')
        view = self.people(who=50)
        self.assertEqual([p['id'] for p in view['removed']], [3])
        self.assertNotIn('exclude', view)
        self.exclude(3, excluded=False, who=ARU)
        self.assertEqual(self.store.actions(), [('exclude', ARU, 3, None, {'joined': True}),
                                                ('restore', ARU, 3, None, None)])
        self.store.add(7, department_id=6)
        self.exclude(7, who=41, department_id=6)
        self.assertEqual([p['id'] for p in self.people(who=41, department_id=6)['removed']], [7])
        self.refused(lambda: self.exclude(7, excluded=False, who=ARU, department_id=6), 'SANTA_EXCLUDE_FORBIDDEN', 403)

    def test_export_lists_removed_at_the_end(self):
        self.join_all(1, 2, 3, 4)
        self.exclude(2)
        data = service.export_people(None, self.me(OWNER), season=SEASON, department_id=5)
        self.assertEqual([p['id'] for p in data['people']], [1, 3, 4, 2])
        self.assertEqual(report.row_values(data['people'][-1]),
                         ['Сотрудник 2', 'Убран(а) из игры', '—', '—', '—', '—'])
        self.assertEqual(report.row_values(data['people'][0])[1], date(2026, 12, 2))   # вступил — днём


class LogTests(_Base):
    def preset(self, giver, receiver, who=OWNER):
        service.set_preset(None, self.me(who), season=SEASON, today=TODAY, department_id=5,
                           giver_id=giver, receiver_id=receiver)

    def log(self, who=OWNER, **kwargs):
        return service.change_log(None, self.me(who), season=SEASON, **kwargs)

    def test_every_change_once_with_before_and_after(self):
        me = self.me(OWNER)
        service.set_department(None, me, season=SEASON, department_id=6, enabled=False)
        service.set_department(None, me, season=SEASON, department_id=6, enabled=False)     # так уже — не пишем
        service.set_department(None, me, season=SEASON, department_id=6, enabled=True)
        raw = {'wish_deadline': '2026-12-10', 'draw_from': '2026-12-15', 'gift_day': '2026-12-26'}
        service.set_schedule(None, me, season=SEASON, today=TODAY, department_id=5, raw=raw)
        service.set_schedule(None, me, season=SEASON, today=TODAY, department_id=5, raw=raw)  # то же — не пишем
        # Время вручения подарков (08.12.2026, ставит супер-админ) — тоже изменение сроков.
        service.set_schedule(None, me, season=SEASON, today=TODAY, department_id=5, raw=dict(raw, gift_time='17:30'))
        for uid in (1, 2, 3):
            self.join(uid, wish='Книга %d' % uid)
        service.edit_wish(None, me, season=SEASON, department_id=5, user_id=2, wish='Плед')
        service.edit_wish(None, me, season=SEASON, department_id=5, user_id=2, wish=' Плед ')  # тот же текст
        self.preset(1, 2)
        self.preset(1, 3)
        self.preset(1, 3)                                                                    # то же — не пишем
        self.preset(1, None)
        self.preset(1, None)                                                                 # уже «Случайно»
        self.preset(3, 1)
        service.set_late_join(None, me, season=SEASON, today=base.AFTER_DEADLINE, department_id=5, user_id=4,
                              opened=True)
        service.set_late_join(None, me, season=SEASON, today=base.AFTER_DEADLINE, department_id=5, user_id=4,
                              opened=True)                                                   # уже открыто
        service.set_late_join(None, me, season=SEASON, today=base.AFTER_DEADLINE, department_id=5, user_id=4,
                              opened=False)
        service.set_late_join(None, me, season=SEASON, today=base.AFTER_DEADLINE, department_id=5, user_id=4,
                              opened=True)
        self.join(4, wish='Чай', today=base.AFTER_DEADLINE)
        self.draw(3)
        self.draw(1, seed=2)
        for flag in (True, True, False, False):
            service.mark_gift(None, me, season=SEASON, department_id=5, user_id=3, brought=flag)
        got = self.store.actions()
        self.assertEqual(got, [
            ('department_off', OWNER, None, None, None),
            ('department_on', OWNER, None, None, None),
            ('schedule', OWNER, None, None, {
                'before': {'wish_deadline': '2026-12-10', 'draw_from': '2026-12-15', 'gift_day': '2026-12-25',
                           'draw_time': None, 'gift_time': None, 'gift_limit': 5000},
                'after': {'wish_deadline': '2026-12-10', 'draw_from': '2026-12-15', 'gift_day': '2026-12-26',
                          'draw_time': None, 'gift_time': None, 'gift_limit': 5000}}),
            ('schedule', OWNER, None, None, {
                'before': {'wish_deadline': '2026-12-10', 'draw_from': '2026-12-15', 'gift_day': '2026-12-26',
                           'draw_time': None, 'gift_time': None, 'gift_limit': 5000},
                'after': {'wish_deadline': '2026-12-10', 'draw_from': '2026-12-15', 'gift_day': '2026-12-26',
                          'draw_time': None, 'gift_time': '17:30', 'gift_limit': 5000}}),
            ('join', 1, 1, None, None), ('join', 2, 2, None, None), ('join', 3, 3, None, None),
            ('wish_edit', OWNER, 2, None, {'before': 'Книга 2', 'after': 'Плед'}),
            ('preset_set', OWNER, 1, 2, None),
            ('preset_set', OWNER, 1, 3, {'before_id': 2}),
            ('preset_clear', OWNER, 1, None, {'before_id': 3}),
            ('preset_set', OWNER, 3, 1, None),
            ('late_open', OWNER, 4, None, None),
            ('late_close', OWNER, 4, None, None),
            ('late_open', OWNER, 4, None, None),
            ('join', 4, 4, None, {'late': True}),
            ('draw', 3, 3, 1, {'preset': True}),
            ('draw', 1, 1, got[-3][3], None),
            ('gift_mark', OWNER, 3, 1, None),
            ('gift_unmark', OWNER, 3, 1, None),
        ])
        self.assertTrue(all(row['season'] == SEASON for row in self.store.log))
        self.assertEqual({row['department_id'] for row in self.store.log}, {5, 6})

    def test_moved_giver_pair_is_logged_in_the_old_department(self):
        self.join_all(1, 2, 3)
        self.store.add(7, department_id=6)
        self.store.schedule(department_id=6)
        self.store.join(7)
        self.store.add(8, department_id=6)
        self.store.join(8)
        self.store.pairs = [[SEASON, 5, 1, 2]]
        self.store.users[1]['department_id'] = 6
        self.draw(1, seed=3)
        self.assertEqual(self.store.actions('pair_cleared'), [('pair_cleared', None, 1, 2, {'reason': 'moved'})])
        self.assertEqual(self.store.log[0]['department_id'], 5)
        self.assertEqual(self.store.log[1]['department_id'], 6)

    def test_scope_filters_and_names(self):
        self.join_all(1, 2, 3)
        me = self.me(OWNER)
        service.edit_wish(None, me, season=SEASON, department_id=5, user_id=2, wish='Плед')
        self.exclude(3)
        service.set_department(None, me, season=SEASON, department_id=6, enabled=False)
        page = self.log()
        self.assertEqual([e['action'] for e in page['entries']], ['department_off', 'exclude', 'wish_edit'])
        self.assertEqual(page['people'], {str(OWNER): 'Владелец Портала', '2': 'Сотрудник 2', '3': 'Сотрудник 3'})
        self.assertEqual(page['departments'], [{'id': 5, 'name': 'Отдел 5'}, {'id': 6, 'name': 'Отдел 6'}])
        self.assertIsNone(page['next_before'])
        # Ару (глава отдела 5) — только своя группа; другой супер-админ — нет журнала; глава
        # отдела 6 — журнал своей группы, пока она в игре (здесь её только что выключили).
        self.assertEqual([e['action'] for e in self.log(who=ARU)['entries']], ['exclude', 'wish_edit'])
        for who in (50, 41):
            self.refused(lambda: self.log(who=who), 'SANTA_LOG_FORBIDDEN', 403)
        self.refused(lambda: self.log(who=ARU, department_id=6), 'SANTA_LOG_FORBIDDEN', 403)
        service.set_department(None, me, season=SEASON, department_id=6, enabled=True)
        head_of_six = self.log(who=41)
        self.assertEqual([e['action'] for e in head_of_six['entries']], ['department_on', 'department_off'])
        self.assertEqual(head_of_six['departments'], [{'id': 6, 'name': 'Отдел 6'}])
        self.refused(lambda: self.log(who=41, department_id=5), 'SANTA_LOG_FORBIDDEN', 403)
        # Фильтры: отдел, ведущие и участники, страницы.
        self.assertEqual([e['action'] for e in self.log(department_id=6)['entries']], ['department_on', 'department_off'])
        self.draw(1, today=DRAW_DAY)
        self.assertEqual([e['action'] for e in self.log(kind='players')['entries']], ['draw'])
        self.assertNotIn('draw', [e['action'] for e in self.log(kind='leaders')['entries']])
        first = self.log(limit=2)
        self.assertEqual(len(first['entries']), 2)
        rest = self.log(before=first['next_before'])
        self.assertEqual([e['id'] for e in first['entries'] + rest['entries']],
                         [e['id'] for e in self.log()['entries']])

    def test_pairs_set_in_advance_stay_secret(self):
        """Строки заданных пар и пометку «выпала заданная» видит только тот, кто сам
        задаёт пары в отделе: глава отдела и владелец портала — да, другой глава этих
        строк в своём журнале не получит; в отделе вне игры их не покажут никому."""
        self.store.log_event(None, SEASON, 6, 'preset_set', actor_id=41, user_id=7, target_id=8)
        self.store.log_event(None, SEASON, 6, 'draw', actor_id=7, user_id=7, target_id=8, details={'preset': True})
        for who in (OWNER, 41):
            entries = self.log(who=who)['entries']
            self.assertEqual([(e['action'], e['details']) for e in entries],
                             [('draw', {'preset': True}), ('preset_set', {})], who)
        self.assertEqual(self.log(who=ARU)['entries'], [])                   # её группа — отдел 5
        self.store.enabled.discard((SEASON, 6))
        entries = self.log()['entries']
        self.assertEqual([(e['action'], e['details']) for e in entries], [('draw', {})])


@unittest.skipIf(Flask is None, 'нет Flask')
class RouteTests(unittest.TestCase):
    def setUp(self):
        self.store = base.FakeStore()
        for uid in (1, 2, 3, 4):
            self.store.add(uid)
            self.store.join(uid)
        self.store.add(OWNER, department_id=None, role='super_admin', name='Владелец Портала')
        self.store.add(50, department_id=None, role='super_admin')
        self.store.enabled.add((SEASON, 5))
        self.store.schedule()
        self.viewer = OWNER
        self.now = datetime(2026, 12, 2, 12, 0)
        self.db = base.FakeDb(self.store)
        app = Flask(__name__)
        app.register_blueprint(routes.build_secret_santa_blueprint(
            db=self.db, require_api_key=lambda f: f, build_cors_preflight_response=lambda: ('', 204),
            resolve_requester=lambda: (self.viewer, None, None), clock=lambda: self.now,
            rng_factory=lambda: random.Random(4)))
        self.client = app.test_client()
        self.patch = self.store.patched()
        self.patch.__enter__()
        self.addCleanup(self.patch.__exit__, None, None, None)

    def put(self, user_id, body):
        return self.client.put('/api/secret_santa/settings/departments/5/people/%d/excluded' % user_id, json=body)

    def test_remove_and_restore_return_the_people(self):
        response = self.put(4, {'excluded': True})
        self.assertEqual(response.status_code, 200)
        data = response.get_json()
        self.assertEqual(([p['id'] for p in data['people']], [p['id'] for p in data['removed']]), ([1, 2, 3], [4]))
        self.assertIs(data['exclude'], True)
        data = self.put(4, {'excluded': False}).get_json()
        self.assertEqual((len(data['people']), data['removed']), (4, []))
        log = self.client.get('/api/secret_santa/settings/log').get_json()
        self.assertEqual([e['action'] for e in log['entries']], ['restore', 'exclude'])
        self.assertIs(self.client.get('/api/secret_santa/settings').get_json()['log'], True)

    def test_bad_body_rights_and_rollback(self):
        for body in ({}, {'excluded': 'yes'}, {'excluded': 1}):
            response = self.put(4, body)
            self.assertEqual((response.status_code, response.get_json()['code']), (400, 'SANTA_EXCLUDE_INVALID'))
        self.viewer = 50
        self.assertEqual(self.put(4, {'excluded': True}).get_json()['code'], 'SANTA_EXCLUDE_FORBIDDEN')
        self.assertIs(self.client.get('/api/secret_santa/settings').get_json()['log'], False)
        self.assertEqual(self.client.get('/api/secret_santa/settings/log').status_code, 403)
        self.viewer = 3
        self.assertEqual(self.put(4, {'excluded': True}).get_json()['code'], 'SANTA_SETTINGS_FORBIDDEN')
        # Вернуть во время жеребьёвки без места — отказ, и возврат откатывается вместе со строкой журнала.
        self.viewer = OWNER
        self.now = datetime(2026, 12, 15, 12, 0)
        self.put(4, {'excluded': True})
        self.store.pairs = [[SEASON, 5, 1, 2], [SEASON, 5, 2, 3], [SEASON, 5, 3, 1]]
        before = self.store.snapshot()
        response = self.put(4, {'excluded': False})
        self.assertEqual((response.status_code, response.get_json()['code']), (409, 'SANTA_RESTORE_NO_PAIR'))
        self.assertEqual(self.store.snapshot(), before)
        self.assertIn((SEASON, 4), self.store.excluded)

    def test_log_filters_are_checked(self):
        for query in ('?kind=all', '?kind=leaders', '?kind=players', '?department_id=5', '?before=10', ''):
            self.assertEqual(self.client.get('/api/secret_santa/settings/log' + query).status_code, 200, query)
        for query in ('?kind=mine', '?department_id=x', '?before=1.5'):
            response = self.client.get('/api/secret_santa/settings/log' + query)
            self.assertEqual((response.status_code, response.get_json()['code']), (400, 'SANTA_LOG_INVALID'), query)


class RosterExtraTests(unittest.TestCase):
    def test_two_recruiters_join_szov_by_account(self):
        """«Двух рекрутеров нужно добавить в тайную санту — Айсулу и Дамели» (08.12.2026)."""
        from secret_santa import queries, rules
        self.assertEqual(rules.ROSTER_EXTRA_MEMBERS, (('szov', 543), ('szov', 521)))
        sql = queries.roster_sql()
        self.assertIn("(VALUES ('szov', 543), ('szov', 521)) AS xm(code, user_id)", sql)
        self.assertLess(sql.index('(c.kind = 4) DESC'), sql.index('(c.department_id = u.department_id) DESC'))
        for bad in ((("szov'; --", 1),), (('szov', '1'),), (('szov', True),)):
            with unittest.mock.patch.object(rules, 'ROSTER_EXTRA_MEMBERS', bad):
                with self.assertRaises(ValueError):
                    queries.roster_sql()
        with unittest.mock.patch.object(rules, 'ROSTER_EXTRA_MEMBERS', ()):
            self.assertNotIn('xm.user_id', queries.roster_sql())


class WiringTests(unittest.TestCase):
    def test_screen_draws_buttons_and_log_by_server_flags(self):
        settings = base._read(base.ROOT / 'src' / 'components' / 'secret_santa' / 'SantaSettings.jsx')
        self.assertIn('const canExclude = details && data.exclude === true;', settings)
        self.assertIn("api.put(`/settings/departments/${departmentId}/people/${person.id}/excluded`", settings)
        self.assertIn('{data.log === true && (', settings)
        log = base._read(base.ROOT / 'src' / 'components' / 'secret_santa' / 'SantaLog.jsx')
        self.assertIn("api.get(`/settings/log${query}`)", log)


if __name__ == '__main__':
    unittest.main()
