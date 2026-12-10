# -*- coding: utf-8 -*-
"""Заявки водителей с сайта (Тильда, tez-driver.kz) → база автообзвона Тез КЦ, первыми в очереди (09.12.2026).

Владелец: «нужно сделать так что бы лиды падали оттуда к нам а не в битрикс и сделать возможность их обработки как
базы тез кц приоритетом»; «Отдельно пока что снимать битрикс не нужно, просто делай подключение».

Без базы: разбор заявки Тильды (форма и JSON, «FORM TYPE» и form_type, служебные поля и ключи доступа не хранятся),
подписи карточки и журнала, текст «горячей» заявки, ручка /api/dial_list/external/tilda с подменёнными ключом и
приёмом (проверочный test=test без ключа, 401/403/429, сбой записи — 500, номеров нет в журнале вызовов), проводка в
сервисе и монолите. На настоящем Postgres — test_dial_list_site_leads_postgres.py.

Номера — учебный блок 7xx555xxxx, имена выдуманы.
"""
import inspect
import os
import re
import sys
import unittest
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from flask import Flask  # noqa: E402
from werkzeug.datastructures import MultiDict  # noqa: E402

from dial_list import schema as dial_schema  # noqa: E402
from dial_list import service as S  # noqa: E402
from dial_list import site_leads as SL  # noqa: E402
from partner_keys import scopes as partner_scopes  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALMATY = timezone(timedelta(hours=5))

# Заявка анкеты «Комфорт» так, как её шлёт приёмщик Webhook формой. Имена полей — как в разметке формы comfort-ru
# (09.12.2026): скрытое «FORM TYPE:» — с двоеточием, служебные tildaspec-* и ловушка для ботов form-spec-comments.
TILDA_FORM = MultiDict([
    ('tildaspec-elemid', '1725440456871'), ('FORM TYPE:', 'Заявка на тариф Комфорт'), ('LANG', 'KAZ'),
    ('status', 'Мен жаңа жүргізушімін'), ('Name', 'Дархан'), ('tildaspec-phone-part[]-iso', 'KZ'),
    ('tildaspec-phone-part[]', '(777) 555-01-01'), ('Phone', '+7 (777) 555-01-01'), ('form-spec-comments', ''),
    ('tranid', '6903456:1234567890'), ('formid', 'form793934103'),
    ('COOKIES', '_ga=GA1.2.1; TILDAUTM=utm_source%3Dig'),
])


class ParseTests(unittest.TestCase):
    def test_form_of_the_comfort_page(self):
        lead = SL.parse(TILDA_FORM, referer='https://tez-driver.kz/comfort-kk?fbclid=abc#form')
        self.assertEqual(lead['tranid'], '6903456:1234567890')
        self.assertEqual(lead['form_id'], 'form793934103')
        self.assertEqual(lead['name'], 'Дархан')
        self.assertEqual(lead['phone_norm'], '77775550101')
        self.assertEqual(lead['page'], 'tez-driver.kz/comfort-kk')
        self.assertEqual(lead['info'], 'тариф Комфорт, новый водитель, каз.')
        self.assertFalse(lead['test'])
        # Поля анкеты — без служебных полей Тильды (номер заявки, блок, cookies, tildaspec-*, ловушка для ботов).
        self.assertEqual(set(lead['fields']), {'name', 'phone', 'form_type', 'lang', 'status'})
        self.assertEqual(SL.norm_key('FORM TYPE:'), 'form_type')
        self.assertEqual(SL.norm_key('  tildaspec-phone-part[]-iso '), 'tildaspec_phone_part_iso')
        # Ловушку заполнил бот — значение всё равно не хранится.
        bot = SL.parse(MultiDict([('Phone', '+77775550101'), ('form-spec-comments', 'http://spam')]))
        self.assertNotIn('form_spec_comments', bot['fields'])

    def test_invite_a_friend_form(self):
        # «Пригласите друзей»: телефон — номер друга, которого зовут в водители; REF_* — того, кто пригласил.
        lead = SL.parse(MultiDict([('REF_Name', 'Асхат'), ('REF_Phone', '+7 (701) 555-05-05'), ('Phone', '+77475550606'),
                                   ('LANG', 'RUS'), ('tranid', '1:9'), ('formid', 'form878941312')]),
                        referer='https://tez-driver.kz/registraciya-voditeley-tez-taxi#form')
        self.assertEqual((lead['phone_norm'], lead['name']), ('77475550606', ''))
        self.assertEqual(lead['info'], 'приглашение друга, рус.')
        self.assertEqual(lead['fields']['ref_name'], 'Асхат')

    def test_json_and_other_spellings(self):
        lead = SL.parse({'name': 'Ruslan', 'phone': '8 701 555 02 02', 'form_type': 'Заявка на тариф Комфорт',
                         'lang': 'RUS', 'status': 'Я уже зарегистрирован в TezDriver', 'tranid': '1:2',
                         'checkbox': ['a', 'b'], 'X-Api-Key': 'otpk_secret_value_never_stored_1234567890'})
        self.assertEqual(lead['phone_norm'], '77015550202')
        self.assertEqual(lead['info'], 'тариф Комфорт, уже в TezDriver, рус.')
        self.assertEqual(lead['fields']['checkbox'], 'a, b')
        # Ключ «методом POST» не хранится нигде.
        self.assertNotIn('x_api_key', lead['fields'])
        self.assertNotIn('otpk_', repr(lead))

    def test_promo_form_without_questionnaire(self):
        lead = SL.parse({'Name': 'Талгат', 'Phone': '+77075550303', 'City': 'Туркестан', 'tag': 'Adil 10.11 ru'},
                        referer='https://tez-driver.kz/voditel-tez-taxi-turkestan-zarabotok')
        self.assertEqual((lead['phone_norm'], lead['city'], lead['info']), ('77075550303', 'Туркестан', ''))
        self.assertEqual(SL.site_label(datetime(2026, 12, 9, 10, 58, tzinfo=timezone.utc), lead['info'],
                                       date(2026, 12, 9)), 'Заявка с сайта сегодня, 15:58')

    def test_bad_phone_and_unknown_answers(self):
        lead = SL.parse({'Name': 'mohamed', 'Phone': '+998 50 555 56 46', 'status': 'Другой ответ',
                         'FORM TYPE': 'Обратный звонок'})
        self.assertIsNone(lead['phone_norm'])
        self.assertEqual(lead['info'], 'Обратный звонок, Другой ответ')
        # Номер в поле с другим именем — тоже найдётся.
        self.assertEqual(SL.parse({'your_phone_number': '87475550404'})['phone_norm'], '77475550404')

    def test_connection_check_is_recognised(self):
        self.assertTrue(SL.parse(MultiDict([('test', 'test')]))['test'])
        self.assertTrue(SL.parse({'test': 'test'})['test'])
        # «test» среди полей настоящей заявки — это заявка.
        self.assertFalse(SL.parse({'test': 'test', 'Phone': '+77775550101'})['test'])

    def test_values_are_bounded(self):
        many = {f'field{i}': 'x' * 900 for i in range(80)}
        lead = SL.parse({**many, 'Phone': '+77775550101'})
        self.assertLessEqual(len(lead['fields']), SL.MAX_FIELDS)
        self.assertTrue(all(len(v) <= SL.MAX_VALUE for v in lead['fields'].values()))


class LabelTests(unittest.TestCase):
    def test_when_label_by_almaty_day(self):
        today = date(2026, 12, 9)
        self.assertEqual(SL.when_label(datetime(2026, 12, 9, 18, 30, tzinfo=timezone.utc), today), 'сегодня, 23:30')
        self.assertEqual(SL.when_label(datetime(2026, 12, 8, 20, 0, tzinfo=timezone.utc), today), 'сегодня, 01:00')
        self.assertEqual(SL.when_label(datetime(2026, 12, 8, 10, 0, tzinfo=timezone.utc), today), 'вчера, 15:00')
        self.assertEqual(SL.when_label(datetime(2026, 12, 5, 5, 13, tzinfo=timezone.utc), today), '05.12, 10:13')

    def test_site_label_and_event_note(self):
        at = datetime(2026, 12, 9, 10, 58, tzinfo=timezone.utc)
        self.assertEqual(SL.site_label(at, 'тариф Комфорт, новый водитель, каз.', date(2026, 12, 9)),
                         'Заявка с сайта сегодня, 15:58 · тариф Комфорт, новый водитель, каз.')
        self.assertEqual(SL.event_note('тариф Комфорт', 'tez-driver.kz/comfort-ru'),
                         'тариф Комфорт · tez-driver.kz/comfort-ru')
        self.assertEqual(SL.event_note('', ''), '')
        self.assertEqual(SL.short_page('http://www.tez-driver.kz/comfort-ru/?utm_source=ig'),
                         'tez-driver.kz/comfort-ru')
        self.assertEqual(SL.short_page(''), '')


class TpFormsTests(unittest.TestCase):
    """Формы тарифа «Комфорт» (comfort-kk, comfort-ru) — запросы для ТП (IC-368), не для базы Тез КЦ. Владелец 10.12.2026:
    «нужно что бы им не поступали все кроме этих форм, по ним есть отдельная задача»."""

    def test_page_slug(self):
        self.assertEqual(SL.page_slug('https://tez-driver.kz/comfort-kk?fbclid=abc#form'), 'comfort-kk')
        self.assertEqual(SL.page_slug('http://www.tez-driver.kz/Comfort-RU/'), 'comfort-ru')
        self.assertEqual(SL.page_slug('tez-driver.kz/page54042157.html'), 'page54042157.html')
        self.assertEqual(SL.page_slug('https://tez-driver.kz/'), '')
        self.assertEqual(SL.page_slug(''), '')

    def test_comfort_pages_and_their_forms_are_for_tp(self):
        for url in ('https://tez-driver.kz/comfort-kk#form', 'https://tez-driver.kz/comfort-ru',
                    'https://tez-driver.tilda.ws/comfort-ru?utm_source=ig', 'http://www.tez-driver.kz/COMFORT-KK/',
                    'https://tez-driver.kz/page54042157.html', 'https://tez-driver.kz/page55065213.html'):
            self.assertTrue(SL.for_tp(url, ''), url)
        # Адреса нет (Referer не пришёл) — решает номер формы: у страниц comfort их по две.
        for form_id in ('form793934103', 'form793934201', 'form799817288', 'form799817295'):
            self.assertTrue(SL.for_tp('', form_id), form_id)

    def test_forms_of_the_other_pages_go_to_the_base(self):
        # Опубликованные формы остальных страниц «Tez Driver» (разметка 10.12.2026) — в базу Тез КЦ.
        pages = {'registraciya-voditeley-tez-taxi': ('form878941300', 'form878941312'),
                 'voditel-tez-taxi-turkestan-zarabotok': ('form904591414',),
                 'voditel-tez-taxi-zarabotok-kk': ('form1042049041',),
                 'voditel-tez-taxi-zarabotok-ru': ('form1042048841',),
                 'atyrau': ('form770530174', 'form772220756'), 'page143526893.html': ('form2299548963',)}
        for alias, forms in pages.items():
            for form_id in forms:
                self.assertFalse(SL.for_tp('https://tez-driver.kz/' + alias + '#form', form_id), (alias, form_id))
                self.assertFalse(SL.for_tp('', form_id), form_id)
        self.assertFalse(SL.for_tp('https://tez-driver.kz/comfort-ru-old', ''))     # только точное имя страницы
        self.assertFalse(SL.for_tp('', ''))


class HotSqlTests(unittest.TestCase):
    def test_hot_is_no_talk_after_the_application(self):
        sql = SL.hot_sql('l')
        self.assertIn("sha.result = 'answered' AND sha.done_at >= sh.site_lead_at", sql)
        # Подзапрос без связи со строкой (хэш один раз) и без «%» и скобок формата — он внутри _POOL_SQL.
        self.assertNotIn('l.', SL.hot_ids_sql())
        for bad in ('%', '{', '}'):
            self.assertNotIn(bad, sql)

    def test_pool_and_autocycle_wiring(self):
        D = S.DialListService
        order = D._POOL_SQL.split('ORDER BY', 1)[1]
        self.assertLess(order.index('pinned_operator_id = %s'), order.index(SL.hot_sql('l')))
        self.assertLess(order.index(SL.hot_sql('l')), order.index('l.attempts_total ASC'))
        hot = D._AUTO_SITE_HOT_SQL
        self.assertIn(SL.free_or_mine_sql('l', '%(me)s'), hot)
        self.assertIn('FOR UPDATE OF l SKIP LOCKED', hot)
        self.assertNotIn('focused', hot)            # отметки файлов заявку не держат
        auto = inspect.getsource(D.auto_next)
        own, site, queue = (auto.index('self._AUTO_OWN_DUE_SQL'), auto.index('self._AUTO_SITE_HOT_SQL'),
                            auto.index('self._AUTO_ROWS_SQL'))
        self.assertLess(own, site)                  # свои наступившие сроки — раньше заявки
        self.assertLess(site, queue)                # заявка — раньше строк открытой пачки
        self.assertIn('is_tez(settings)', auto[own:queue])
        self.assertIn('key=lambda r: not (len(r) > 6 and r[6])', auto)

    def test_phone_label_does_not_override_own_due(self):
        src = inspect.getsource(S.DialListService._attach_site_labels)
        self.assertIn('if label and not item.get("due_label")', src)
        state = inspect.getsource(S.DialListService.get_state)
        self.assertEqual(state.count('self._attach_site_labels('), 2)


class SchemaTests(unittest.TestCase):
    def test_tables_columns_and_indexes(self):
        ddl = '\n'.join(dial_schema.DDL)
        self.assertIn('CREATE TABLE IF NOT EXISTS dial_list_site_leads', ddl)
        for piece in ('ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS site_lead_at',
                      'ALTER TABLE dial_list_leads ADD COLUMN IF NOT EXISTS site_info',
                      'ALTER TABLE dial_list_lead_batches ADD COLUMN IF NOT EXISTS source',
                      "uq_dial_list_site_leads_tranid ON dial_list_site_leads(source, tranid) WHERE tranid <> ''",
                      "uq_dial_list_lead_batches_site ON dial_list_lead_batches(department_id, period) WHERE source = 'site'"):
            self.assertIn(piece, ddl)
        # Таблица — до своих индексов, колонки — до индекса по ним.
        self.assertLess(ddl.index('CREATE TABLE IF NOT EXISTS dial_list_site_leads'),
                        ddl.index('uq_dial_list_site_leads_tranid'))
        self.assertLess(ddl.index('ADD COLUMN IF NOT EXISTS site_lead_at'), ddl.index('idx_dial_list_leads_site'))

    def test_partner_scope(self):
        scope = partner_scopes.BY_CODE[partner_scopes.SITE_LEADS]
        self.assertEqual(scope.endpoints, ('POST /api/dial_list/external/tilda',))
        self.assertEqual(scope.header, 'X-Api-Key')

    def test_monolith_wiring(self):
        with open(os.path.join(ROOT, 'bot_schedule2.py'), encoding='utf-8') as fh:
            text = fh.read()
        self.assertIn('_dial_list_service.site_leads = SiteLeadsIntake(_dial_list_service, mirror=_dial_list_tez_site_mirror)',
                      text)
        self.assertIn('app.register_blueprint(build_site_leads_blueprint(', text)
        self.assertIn("id='dial_list_site_leads'", text)
        self.assertIn('return db.add_tez_site_lead(department_id, year, month, phone_norm, full_name=full_name, city=city)',
                      text)
        # Блок ручки — после подключения раздела (ему нужен _dial_list_service).
        self.assertLess(text.index('_dial_list_service = _dial_list_bp.service'),
                        text.index('_dial_list_service.site_leads = SiteLeadsIntake('))


class _Auth:
    OK, NOT_READY, UNKNOWN, REVOKED, NO_SCOPE, ERROR = 'ok', 'not_ready', 'unknown', 'revoked', 'no_scope', 'error'

    def __init__(self, status='ok'):
        self.status = status
        self.seen = []

    @staticmethod
    def presented_from(headers, bearer=False):
        return headers.get('X-Api-Key')

    def lookup(self, db, presented, scope):
        self.seen.append((presented, scope))
        key = {'id': 7, 'name': 'Тильда', 'department_id': 560}
        return (self.status, key if self.status in (self.OK, self.NO_SCOPE) else None)


class _Journal:
    def __init__(self):
        self.calls = []

    def record(self, db, key, **fields):
        self.calls.append(fields)


class _Limiter:
    def __init__(self, allow=True):
        self.ok = allow

    def allow(self, key_id):
        return (self.ok, 0 if self.ok else 17)


class _Intake:
    def __init__(self, status='loaded', boom=False):
        self.status, self.boom = status, boom
        self.leads = []

    def receive(self, lead, key=None):
        if self.boom:
            raise RuntimeError('база легла')
        self.leads.append((lead, key))
        return {'id': 11, 'status': self.status}


class RouteTests(unittest.TestCase):
    def build(self, auth=None, intake=None, limiter=None):
        self.auth, self.intake, self.journal = auth or _Auth(), intake or _Intake(), _Journal()
        app = Flask(__name__)
        app.register_blueprint(SL.build_site_leads_blueprint(
            db=object(), intake=self.intake, partner_auth=self.auth, partner_scopes=partner_scopes,
            partner_journal=self.journal, rate_limiter=limiter or _Limiter()))
        return app.test_client()

    def post(self, client, data=None, json=None, key='otpk_test_key_for_site_leads_0123456789abcd'):
        headers = {'Referer': 'https://tez-driver.kz/comfort-kk'}
        if key:
            headers['X-Api-Key'] = key
        return client.post('/api/dial_list/external/tilda', data=data, json=json, headers=headers)

    def test_connection_check_needs_no_key_and_writes_nothing(self):
        client = self.build()
        response = self.post(client, data={'test': 'test'}, key=None)
        self.assertEqual((response.status_code, response.get_data(as_text=True)), (200, 'ok'))
        self.assertEqual((self.auth.seen, self.intake.leads, self.journal.calls), ([], [], []))
        self.assertEqual(client.get('/api/dial_list/external/tilda').status_code, 200)

    def test_lead_goes_to_intake_and_journal_without_phone(self):
        client = self.build()
        response = self.post(client, data=TILDA_FORM)
        self.assertEqual((response.status_code, response.get_data(as_text=True)), (200, 'ok'))
        (lead, key), = self.intake.leads
        self.assertEqual((lead['phone_norm'], lead['page'], key['id']), ('77775550101', 'tez-driver.kz/comfort-kk', 7))
        self.assertEqual(self.auth.seen[0][1], partner_scopes.SITE_LEADS)
        (call,) = self.journal.calls
        self.assertEqual((call['outcome'], call['http_status'], call['endpoint']), ('ok', 200, SL.ENDPOINT))
        self.assertEqual(call['details']['status'], 'loaded')
        # Ни номера, ни имени — в журнале вызовов ключа.
        dump = repr(call)
        self.assertNotIn('555', dump)
        self.assertNotIn('Дархан', dump)

    def test_json_body(self):
        client = self.build()
        response = self.post(client, json={'Name': 'Ruslan', 'Phone': '+7 701 555 02 02', 'tranid': '1:3'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.intake.leads[0][0]['phone_norm'], '77015550202')

    def test_refusals(self):
        for status, code in (('unknown', 401), ('revoked', 401), ('not_ready', 503), ('error', 503)):
            client = self.build(auth=_Auth(status))
            self.assertEqual(self.post(client, data=TILDA_FORM).status_code, code, status)
            self.assertEqual(self.intake.leads, [])
        client = self.build(auth=_Auth('no_scope'))
        self.assertEqual(self.post(client, data=TILDA_FORM).status_code, 403)
        self.assertEqual(self.journal.calls[0]['outcome'], 'forbidden')
        client = self.build(limiter=_Limiter(False))
        response = self.post(client, data=TILDA_FORM)
        self.assertEqual((response.status_code, response.headers.get('Retry-After')), (429, '17'))
        self.assertEqual(self.intake.leads, [])

    def test_not_written_is_500_so_tilda_retries(self):
        client = self.build(intake=_Intake(boom=True))
        self.assertEqual(self.post(client, data=TILDA_FORM).status_code, 500)
        self.assertEqual(self.journal.calls[0]['outcome'], 'error')

    def test_placed_but_not_sorted_is_still_200(self):
        # Записана, разложится добором — Тильде 200, повтор ей не нужен.
        client = self.build(intake=_Intake(status='error'))
        self.assertEqual(self.post(client, data=TILDA_FORM).status_code, 200)
        self.assertEqual(self.journal.calls[0]['outcome'], 'error')
        client = self.build(intake=_Intake(status='duplicate'))
        self.assertEqual(self.post(client, data=TILDA_FORM).status_code, 200)
        self.assertEqual(self.journal.calls[0]['summary'], 'повтор отправки · tez-driver.kz/comfort-kk')

    def test_comfort_form_left_for_tp_is_ok_in_the_key_journal(self):
        # Заявка с формы «Комфорт» записана и осознанно не разложена — это не сбой: Тильде 200, в журнале ключа «ok».
        client = self.build(intake=_Intake(status=SL.SKIPPED))
        self.assertEqual(self.post(client, data=TILDA_FORM).status_code, 200)
        (call,) = self.journal.calls
        self.assertEqual((call['outcome'], call['details']['status']), ('ok', 'skipped'))
        self.assertEqual(call['summary'], 'форма «Комфорт» — для ТП, в базу Тез КЦ не кладём · tez-driver.kz/comfort-kk')

    def test_body_limit(self):
        client = self.build()
        response = self.post(client, data={'Phone': '+77775550101', 'big': 'x' * (SL.MAX_BODY_BYTES + 10)})
        self.assertEqual(response.status_code, 413)
        self.assertEqual(self.intake.leads, [])


class NoRealNumbersTests(unittest.TestCase):
    def test_numbers_here_are_from_the_learning_block(self):
        with open(__file__, encoding='utf-8') as fh:
            text = fh.read()
        for digits in re.findall(r'(?<!\d)7\d{10}(?!\d)', text):
            self.assertEqual(digits[4:7], '555', digits)


if __name__ == '__main__':
    unittest.main()
