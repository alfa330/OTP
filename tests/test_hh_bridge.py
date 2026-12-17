# -*- coding: utf-8 -*-
"""Мост hh.kz на VM шлюза (cdr_bridge/hh_bridge.py): кабинет работодателя → «Воронка найма» портала.

Сайт hh — двойник с той же формой ответов, что у живого кабинета 23.11.2026 (страница «Вакансии» с начальным
состоянием HH-Lux-InitialState, счётчики /shards/employer/candidates/counts, выдача
/shards/employer/vacancyresponses/candidates_list). Портал — настоящий Blueprint ручки с поддельным сервисом: подпись
проверяется по-настоящему.

Что закреплено:
  * разбор: кто вошёл и какие вакансии активны; отклик — ФИО, телефон, город, хеш резюме из выдачи, приглашения
    работодателя — мимо; страница входа и чужой тип пользователя — «нужен вход», защита сайта — «не пускает»;
  * первый обмен — за отсечкой: без неё hh не читается; отклики старше отсечки порталу не уходят;
  * полная выдача — только когда сдвинулись счётчики вакансии; выключенную вакансию мост не трогает вовсе;
  * отклик «отдан» только по исходу портала; портал лёг — отклики ждут в очереди, в том числе через перезапуск, а
    hh не читается, пока портал не ответит;
  * пауза — та, что назвал портал (случайная, ночью до двух часов), без своего разброса; беда с hh — свой отступ, но
    не короче паузы портала, и портал о нём знает;
  * hh обновил cookie — они дописаны в файл сессии; пульс — только при живом входе и принятом докладе, в длинной
    паузе — раз в 5 минут.
"""
import html as html_lib
import io
import json
import os
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from flask import Flask

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cdr_bridge import hh_bridge, signing  # noqa: E402
from hiring import routes as hiring_routes  # noqa: E402

PRIVATE_B64, PUBLIC_B64, KEY_ID = signing.generate()
OPERATOR, MARKETER = '139079696', '139508734'


def vacancies_page(user_type='employer', escaped=True):
    state = {'userType': user_type, 'employerId': '10106941', 'employerName': 'Ресурс Плюс KZ',
             'employerManager': {'id': '17061955', 'firstName': 'Руслан', 'lastName': 'Тестов'},
             'managerVacancies': {'vacanciesGroups': {'list': [
                 {'vacancyId': int(OPERATOR), 'name': 'Оператор call-центра', 'area': {'name': 'Алматы'},
                  'status': {'archived': False}, 'negotiations': {'responsesCount': 152}},
                 {'vacancyId': int(MARKETER), 'name': 'Младший маркетолог', 'area': {'name': 'Алматы'},
                  'status': {'archived': False}, 'negotiations': {'responsesCount': 250}},
                 {'vacancyId': 1, 'name': 'Архивная', 'status': {'archived': True}},
             ]}}}
    text = json.dumps(state, ensure_ascii=False)
    if escaped:
        text = html_lib.escape(text)
    return '<html><body><template id="HH-Lux-InitialState">%s</template></body></html>' % text


def vacancy_row(vacancy_id, name, archived=False, responses=None):
    return {'vacancyId': int(vacancy_id), 'name': name, 'area': {'name': 'Алматы'},
            'status': {'archived': archived}, 'negotiations': {'responsesCount': responses}}


def grouped_vacancies_page(rows=None, open_total='8', active=None, groups=None, with_list=False, **extra):
    """Страница «Вакансии» в виде новой вёрстки hh (снята с живого кабинета 04.12.2026): список — в группах
    vacanciesGroups.vacanciesGroupList[{groupId, vacanciesList}], счёт открытых вакансий компании — numOfOpenVacancies
    строкой, видимых учётке активных — activeVacanciesCount. rows=None — как 04.12: учётке не видно ни одной."""
    rows = [] if rows is None else rows
    state = {'userType': 'employer', 'employerId': '10106941', 'employerName': 'Ресурс Плюс KZ',
             'employerManager': {'id': '17061955', 'firstName': 'Руслан', 'lastName': 'Тестов', 'type': 'MANAGER'},
             'numOfOpenVacancies': open_total, 'isUseMagritteLayout': True,
             'vacanciesCount': {'active': {'active': len(rows), 'totalCount': len(rows)}, 'archived': {'totalCount': 0}},
             'managerVacanciesFilteredGroups': [{'groupId': 'all', 'vacanciesCount': len(rows), 'default': True}],
             'managerVacancies': {'vacanciesGroups': {
                 'activeVacanciesCount': len(rows) if active is None else active, 'vacancyOrder': 'BY_CREATION_TIME_DESC',
                 'permissions': {'canViewAllResponsesOfEmployerManager': {'17061955': True}},
                 'shouldShowAiAssistantUXFeedback': False,
                 'vacanciesGroupList': groups if groups is not None else [{'groupId': 'all_vacancies', 'vacanciesList': rows}]}}}
    if open_total is None:
        state.pop('numOfOpenVacancies')
    if with_list:
        # Видны вакансии — hh кладёт тот же список ещё и в прежний vacanciesGroups.list (проба 04.12.2026 после выдачи
        # доступа: 8 и те же 8; без видимых вакансий ключа list нет).
        state['managerVacancies']['vacanciesGroups']['list'] = list(rows)
    state.update(extra)
    return '<html><body><template id="HH-Lux-InitialState">%s</template></body></html>' % html_lib.escape(
        json.dumps(state, ensure_ascii=False))


def raw_page(state):
    return '<html><body><template id="HH-Lux-InitialState">%s</template></body></html>' % html_lib.escape(
        json.dumps(state, ensure_ascii=False))


# Часы такта. Отклики в тестах — 23.11.2026, а правило первого взгляда на вакансию (hh/1.8.0) считает от «сейчас»:
# мост живёт в 23.11 12:30 по Алматы, часы идут.
ALMATY = timezone(timedelta(hours=5))
FIXTURE_NOW = datetime(2026, 11, 23, 12, 30, tzinfo=ALMATY).timestamp()


def fixture_clock(start=FIXTURE_NOW):
    origin = time.time()
    return lambda: start + (time.time() - origin)


def counts(total=31, unread=24):
    return {'counts': {'totalCandidatesByEmployerState': {'RESPONSE': total, 'PHONE_INTERVIEW': 1},
                       'totalUnreadCandidatesByEmployerState': {'RESPONSE': unread}}}


def response(topic, at, phone='+7 (701) 555-00-%02d', invitation=False):
    candidate = {'topicId': topic, 'vacancyId': int(OPERATOR), 'creationTime': at, 'employerState': 'RESPONSE',
                 'initialTopicType': 'INVITATION_BY_EMPLOYER' if invitation else 'RESPONSE_BY_APPLICANT'}
    resume = {'topicId': topic, '_attributes': {'hash': '%038x' % topic},
              'firstName': [{'string': 'Имя%d' % topic}], 'lastName': [{'string': 'Фамилия%d' % topic}],
              'middleName': [{'string': ''}], 'area': [{'string': 160, 'trl': 'Алматы'}],
              'phone': [{'type': 'cell', 'formatted': phone % (topic % 100), 'raw': '7701555', 'verified': True}]}
    return candidate, resume


def page_of_responses_with_phone(formatted):
    """Выдача откликов с одним откликом и заданным показом телефона."""
    candidate, resume = response(5000000901, '2026-11-26T10:00:00+03:00')
    resume['phone'] = [{'type': 'cell', 'formatted': formatted, 'raw': None, 'country': '7', 'city': '776'}]
    return page((candidate, resume))


def page(*rows):
    return {'contactCenterCandidates': {'candidates': [c for c, _r in rows],
                                        'rawEnrichingData': {'resumes': {'resumes': [r for _c, r in rows]}}}}


def response_to(vacancy_id, topic, at):
    """Отклик на заданную вакансию (response() — на оператора)."""
    candidate, resume = response(topic, at)
    candidate['vacancyId'] = int(vacancy_id)
    return candidate, resume


def resume_id_of(topic):
    return 290000000 + topic % 1000000


def page_entities(*rows):
    """Выдача откликов в виде hh с вечера 26.11.2026 (снята с живого кабинета 27.11): кандидаты и резюме — словари
    {"ids", "entities"}, ключи entities — строки, ids кандидатов — числа, а резюме — строки; отклик связан с резюме
    номером резюме (resumeId), у кандидата — этап «Воронки подбора». Номер темы в резюме здесь нарочно убран: связь
    должна держаться на resumeId."""
    candidates, resumes = {'ids': [], 'entities': {}}, {'ids': [], 'entities': {}}
    for candidate, resume in rows:
        resume_id = resume_id_of(candidate['topicId'])
        entity = dict(candidate, resumeId=resume_id, state=candidate['employerState'], archived=False,
                      funnelStage={'funnelStageId': 107152297, 'state': candidate['employerState'],
                                   'name': 'Все неразобранные', 'collectionId': 'response_107152297'})
        candidates['ids'].append(candidate['topicId'])
        candidates['entities'][str(candidate['topicId'])] = entity
        entry = {key: value for key, value in resume.items() if key != 'topicId'}
        entry['_attributes'] = dict(resume['_attributes'], id=str(resume_id))
        resumes['ids'].append(str(resume_id))
        resumes['entities'][str(resume_id)] = entry
    return {'contactCenterCandidates': {
        'candidates': candidates, 'resumes': resumes,
        'rawEnrichingData': {'vacancyById': {OPERATOR: {'vacancyId': int(OPERATOR), 'archived': False}},
                             'testSolutionById': {}, 'lastActivityTime': {}},
        'collection': {'id': 'funnel_137988397_vacancy_%s' % OPERATOR, 'type': 'VACANCY'}}}


def wrapped(value, kind='string'):
    """Поле страницы резюме, как его отдаёт hh: часть полей — в обёртке {value, type, block, _attributes}."""
    return {'value': value, 'type': kind, 'block': None, '_attributes': None}


def resume_page(resume_hash, letter='Здравствуйте!\r\nХочу работать у вас.'):
    """Страница резюме, открытая из отклика: форма — как у живой страницы 23.11.2026 (контакты в ней есть — мост их
    не берёт)."""
    state = {
        'resume': {
            'hash': resume_hash, 'age': 27, 'title': wrapped('Оператор call-центра'),
            'salary': wrapped({'amount': 250000, 'currency': 'KZT'}, 'salary'), 'gender': wrapped('female'),
            'area': wrapped({'id': 160, 'title': 'Алматы'}, 'area'), 'metro': wrapped({'id': 1, 'title': 'Алатау'}, 'metro'),
            'citizenship': wrapped([{'id': 40, 'title': 'Казахстан'}], 'list'),
            'relocation': wrapped('no_relocation'), 'businessTripReadiness': wrapped('never'), 'travelTime': wrapped('any'),
            'employment': wrapped([{'string': 'full'}, {'string': 'part'}], 'list'),
            'workSchedule': wrapped([{'string': 'shift'}], 'list'), 'workFormats': wrapped([{'string': 'ON_SITE'}], 'list'),
            'totalExperience': wrapped({'years': 5, 'months': 10}, 'experience'),
            'experience': wrapped([{'companyName': 'ТОО Ромашка', 'companyAreaTitle': 'Алматы', 'position': 'Оператор',
                                    'startDate': '2020-01-01', 'endDate': None, 'interval': {'years': 5, 'months': 10},
                                    'description': 'Входящие звонки\r\n\r\n\r\n\r\nЧаты   '}], 'list'),
            'educationLevel': wrapped('higher'),
            'primaryEducation': wrapped([{'name': 'КазНУ', 'organization': 'Филологический', 'result': 'Филолог',
                                          'year': 2019}], 'list'),
            'additionalEducation': wrapped([{'name': 'Курсы продаж', 'organization': 'Школа', 'result': None,
                                             'year': 2021}], 'list'),
            'language': wrapped([{'title': 'Русский', 'degree': 'l1', 'id': 1}, {'title': 'Английский', 'degree': 'b1'}], 'list'),
            'keySkills': wrapped([{'string': 'Продажи'}, {'string': 'CRM'}], 'list'),
            'skills': wrapped('Ответственная, люблю общаться.'),
            'driverLicenseTypes': wrapped([{'string': 'B'}], 'list'), 'hasMedicalBook': wrapped(True, 'bool'),
            'email': wrapped('candidate@example.com'), 'phone': wrapped([{'formatted': '+7 701 000 00 00'}], 'list'),
            'birthday': wrapped('1998-01-01'), 'addressCoordinates': wrapped([{'lat': 43.2, 'lng': 76.9}], 'list'),
        },
        'employerNegotiations': {'responseLetters': {resume_hash: letter} if letter else {}},
    }
    return '<html><body><template id="HH-Lux-InitialState">%s</template></body></html>' % html_lib.escape(
        json.dumps(state, ensure_ascii=False))


class FakeResponse:
    def __init__(self, status=200, body=None, url='https://almaty.hh.kz/x', headers=None, text=None, set_cookies=None):
        self.status_code = status
        self._body = body
        self.url = url
        self.headers = headers or {}
        if isinstance(body, bytes):                     # картинка (фото кандидата)
            self.text = text if text is not None else body.decode('latin-1')
            self.content = body
        else:
            self.text = text if text is not None else (body if isinstance(body, str) else json.dumps(body or {}))
            self.content = self.text.encode('utf-8')
        self.set_cookies = set_cookies or {}

    def json(self):
        if isinstance(self._body, (dict, list)):
            return self._body
        raise ValueError('not json')


class FakeHttp:
    """requests.Session двойник для кабинета hh: ответы по пути, журнал запросов, обновление cookie как Set-Cookie."""

    def __init__(self, routes):
        import requests
        self.routes = routes
        self.cookies = requests.cookies.RequestsCookieJar()
        self.calls = []
        # Параметры как есть — список пар, если мост повторяет параметр (фильтр с несколькими значениями, hh/1.7.0).
        self.raw = []

    def get(self, url, params=None, headers=None, timeout=None, allow_redirects=True):
        path = url.split('hh.kz', 1)[1]
        self.calls.append((path, dict(params or {})))
        self.raw.append((path, list(params) if isinstance(params, list) else params))
        handler = self.routes.get(path)
        if handler is None:                     # маршрут-префикс: '/resume/*' — страница любого резюме
            handler = next((value for key, value in self.routes.items()
                            if key.endswith('*') and path.startswith(key[:-1])), None)
            if callable(handler):
                handler = (lambda inner: lambda params: inner(path, params))(handler)
        result = handler(dict(params or {})) if callable(handler) else handler
        if result is None:
            return FakeResponse(404, {'error': 'нет'})
        if not isinstance(result, FakeResponse):
            result = FakeResponse(200, result, url=url)
        for name, value in result.set_cookies.items():
            self.cookies.set(name, value, domain='.hh.kz', path='/')
        return result


class FakePortal:
    """Портал — настоящая ручка Blueprint с поддельным сервисом: подпись проверяется по-настоящему."""

    def __init__(self, test):
        self.test = test
        self.payloads = []
        self.down = False
        self.off = [MARKETER]
        self.since = '2026-11-23T12:08:00+05:00'
        self.since_by_vacancy = {}
        # Вакансии, чьи отклики портал уже получал (портал с hh/1.8.0); None — прежний портал, поля нет.
        self.carried = None
        # Вакансии, чьи автоотклики портал не переносит (портал с hh/1.9.0); None — прежний портал, поля нет.
        self.auto_off = None
        # Вакансии, чьи автоотклики портал переносит (портал с hh/1.11.0); None — прежний портал, поля нет.
        self.auto_on = None
        # Закреплённые за «Нелинейными вакансиями»: с какого момента дочитать (портал с hh/1.10.0); None — поля нет.
        self.backfill = None
        # Вакансии, чьи отклики порталу нужны (портал с hh/1.12.0); None — прежний портал, поля нет.
        self.on = None
        self.next_poll = 180
        # Задания поиска по базе резюме (hh/1.4.0): обработчик задаёт тест; missing_tasks — портал старой версии.
        self.tasks_handler = None
        self.missing_tasks = False
        service = SimpleNamespace(hh_agent_push=self._push, hh_agent_tasks=self._tasks)
        app = Flask('hh-bridge-test')
        app.register_blueprint(hiring_routes.build_hiring_hh_agent_blueprint(
            service=service, build_cors_preflight_response=lambda: ('', 204)))
        self.client = app.test_client()

    def _push(self, payload):
        self.payloads.append(payload)
        settings = {'since': self.since, 'off': list(self.off), 'since_by_vacancy': dict(self.since_by_vacancy)}
        if self.carried is not None:
            settings['carried'] = list(self.carried)
        if self.auto_off is not None:
            settings['auto_off'] = list(self.auto_off)
        if self.auto_on is not None:
            settings['auto_on'] = list(self.auto_on)
        if self.backfill is not None:
            settings['backfill'] = dict(self.backfill)
        if self.on is not None:
            settings['on'] = list(self.on)
        return {'results': [{'topic_id': item['topic_id'], 'outcome': 'created'} for item in payload['items']],
                'settings': settings, 'next_poll_sec': self.next_poll}

    def _tasks(self, payload):
        if self.tasks_handler is None:
            raise AttributeError('портал без заданий')
        return self.tasks_handler(payload)

    def post(self, url, data=None, timeout=None, headers=None):
        if self.down:
            raise hh_bridge.requests.exceptions.ConnectTimeout('портал лежит')
        path = url.split('portal.test', 1)[1]
        if self.missing_tasks and path.endswith('/tasks'):
            return SimpleNamespace(status_code=404, text='Not Found', json=lambda: {})
        answer = self.client.post(path, data=data, headers=headers, content_type='application/json')
        return SimpleNamespace(status_code=answer.status_code, text=answer.get_data(as_text=True),
                               json=lambda: answer.get_json())


class HhBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.session_file = os.path.join(self.tmp.name, 'session.json')
        with open(self.session_file, 'w', encoding='utf-8') as handle:
            json.dump({'user_agent': 'Mozilla/5.0 (Windows NT 10.0) Chrome/151', 'cookies': [
                {'name': 'hhtoken', 'value': 'secret', 'domain': '.hh.kz', 'path': '/', 'expires': 2000000000,
                 'httpOnly': True, 'secure': True},
                {'name': 'crypted_id', 'value': 'abc', 'domain': '.hh.kz', 'path': '/', 'expires': -1}]}, handle)
        self.heartbeat = os.path.join(self.tmp.name, 'heartbeat')
        self.config = {'portal': 'https://portal.test', 'key_file': '', 'private_key': PRIVATE_B64, 'proxy': '',
                       'ca_bundle': '', 'session_file': self.session_file,
                       'state_file': os.path.join(self.tmp.name, 'state.json'), 'host': 'https://almaty.hh.kz',
                       'site_proxy': '', 'interval': 120.0, 'heartbeat_file': self.heartbeat}
        self.fingerprint = counts()
        self.rows = [response(5000000003, '2026-11-23T10:20:00.5+03:00'),       # 12:20 Алматы — после отсечки 12:08
                     response(5000000002, '2026-11-23T10:09:00+03:00'),         # 12:09 — после
                     response(5000000001, '2026-11-23T10:07:59+03:00'),         # 12:07:59 — до отсечки
                     response(5000000004, '2026-11-23T10:30:00+03:00', invitation=True)]
        # Папки выдачи: «Отклики» (без collection) и этапы, куда рекрутер в hh переводит отклики. Вид выдачи — прежний
        # список (page) или словари с вечера 26.11.2026 (page_entities).
        self.folders = {None: self.rows, 'phone_interview': []}
        self.listing = page
        self.http = FakeHttp({
            '/employer/vacancies': lambda params: FakeResponse(200, vacancies_page(), url='https://almaty.hh.kz/employer/vacancies'),
            '/shards/employer/candidates/counts': lambda params: self.fingerprint,
            '/shards/employer/vacancyresponses/candidates_list': lambda params: (
                self.listing(*self.folders.get(params.get('collection'), [])) if params['page'] == 0 else self.listing()),
            '/resume/*': lambda path, params: FakeResponse(200, resume_page(path.rsplit('/', 1)[1]),
                                                           url='https://almaty.hh.kz' + path),
        })
        os.environ['CDR_AGENT_KEYS'] = PUBLIC_B64
        self.addCleanup(os.environ.pop, 'CDR_AGENT_KEYS', None)
        self.portal = FakePortal(self)
        self.clock = fixture_clock()

    def bridge(self):
        site = hh_bridge.Site(self.config, http=self.http, sleep=lambda _s: None)
        return hh_bridge.HhBridge(self.config, site=site, portal_session=self.portal, clock=lambda: self.clock())

    def calls(self, path):
        return [params for called, params in self.http.calls if called == path]

    # ── разбор ───────────────────────────────────────────────────────────────

    def test_parsing(self):
        for escaped in (True, False):
            account, vacancies = hh_bridge.catalog_from_state(hh_bridge.initial_state(vacancies_page(escaped=escaped)))
            self.assertEqual(account, {'manager': 'Руслан Тестов', 'employer': 'Ресурс Плюс KZ', 'employer_id': '10106941',
                                       'open_vacancies': None})
            self.assertEqual([(v['id'], v['area'], v['responses']) for v in vacancies],
                             [(OPERATOR, 'Алматы', 152), (MARKETER, 'Алматы', 250)])   # архивная — мимо
        with self.assertRaises(hh_bridge.SiteTrouble) as caught:
            hh_bridge.catalog_from_state(hh_bridge.initial_state(vacancies_page(user_type='anonymous')))
        self.assertEqual(caught.exception.kind, 'login_required')
        self.assertIsNone(hh_bridge.initial_state('<html>без состояния</html>'))
        items = hh_bridge.items_from_page(page(*self.rows), {'id': OPERATOR, 'name': 'Оператор call-центра'})
        self.assertEqual([i['topic_id'] for i in items], ['5000000003', '5000000002', '5000000001'])   # без приглашения
        self.assertEqual(items[0], {'topic_id': '5000000003', 'vacancy_id': OPERATOR, 'vacancy_name': 'Оператор call-центра',
                                    'responded_at': '2026-11-23T10:20:00.5+03:00', 'last_name': 'Фамилия5000000003',
                                    'first_name': 'Имя5000000003', 'middle_name': '', 'phone': '+7 (701) 555-00-03',
                                    'city': 'Алматы', 'resume_hash': '%038x' % 5000000003, 'auto_response': None})
        # Отклик без резюме в выдаче (скрытое, удалённое) — уходит без телефона: портал отметит «без телефона».
        lonely = hh_bridge.items_from_page({'contactCenterCandidates': {'candidates': [self.rows[0][0]]}}, {'id': OPERATOR})
        self.assertIsNone(lonely[0]['phone'])
        with self.assertRaises(hh_bridge.SiteTrouble):
            hh_bridge.items_from_page({}, {'id': OPERATOR})
        self.assertNotEqual(hh_bridge.counts_fingerprint(counts(31, 24)), hh_bridge.counts_fingerprint(counts(31, 23)))
        self.assertEqual(hh_bridge.parse_moment('2026-11-23T10:07:59+03:00'), hh_bridge.parse_moment('2026-11-23T12:07:59'))

    def test_listing_of_late_november(self):
        """С вечера 26.11.2026 hh отдаёт выдачу откликов словарями {ids, entities} и связывает резюме с откликом номером
        резюме. Мост hh/1.5.1 видел в ней ноль откликов и молчал (рекрутеры 27.11: «не доходят отклики»): оба вида дают
        одно и то же, а незнакомый вид — беда сайта, а не тихий ноль."""
        vacancy = {'id': OPERATOR, 'name': 'Оператор call-центра'}
        self.assertEqual(hh_bridge.items_from_page(page_entities(*self.rows), vacancy),
                         hh_bridge.items_from_page(page(*self.rows), vacancy))
        # Порядок — по ids, а не по ключам entities.
        shuffled = page_entities(*self.rows)
        listing = shuffled['contactCenterCandidates']['candidates']
        listing['entities'] = dict(reversed(list(listing['entities'].items())))
        self.assertEqual([i['topic_id'] for i in hh_bridge.items_from_page(shuffled, vacancy)],
                         ['5000000003', '5000000002', '5000000001'])
        # Вакансия без откликов — пустая выдача, не беда.
        empty = {'contactCenterCandidates': {'candidates': {'ids': [], 'entities': {}}, 'resumes': {'ids': [], 'entities': {}}}}
        self.assertEqual(hh_bridge.items_from_page(empty, vacancy), [])
        # Резюме одного отклика hh не отдал (скрытое, удалённое) — он без телефона, остальные — с телефоном.
        partial = page_entities(*self.rows)
        partial['contactCenterCandidates']['resumes']['entities'].pop(str(resume_id_of(5000000002)))
        phones = {i['topic_id']: i['phone'] for i in hh_bridge.items_from_page(partial, vacancy)}
        self.assertEqual((phones['5000000003'], phones['5000000002']), ('+7 (701) 555-00-03', None))
        # Незнакомый вид — «ошибка» порталу (и тревога руководителям), а не ноль откликов.
        strange = page_entities(*self.rows)
        strange['contactCenterCandidates']['candidates'] = {'byId': strange['contactCenterCandidates']['candidates']['entities']}
        nameless = page_entities(*self.rows)
        for entity in nameless['contactCenterCandidates']['candidates']['entities'].values():
            entity['id'] = entity.pop('topicId')
        unlinked = page_entities(*self.rows)
        for entity in unlinked['contactCenterCandidates']['candidates']['entities'].values():
            entity['resume'] = entity.pop('resumeId')
        odd_resumes = page_entities(*self.rows)
        odd_resumes['contactCenterCandidates']['resumes'] = 'список'
        for name, broken in (('strange', strange), ('nameless', nameless), ('unlinked', unlinked), ('odd_resumes', odd_resumes)):
            with self.subTest(name), self.assertRaises(hh_bridge.SiteTrouble) as caught:
                hh_bridge.items_from_page(broken, vacancy)
            self.assertEqual(caught.exception.kind, 'error')

    def test_vacancies_page_of_december(self):
        """С декабря 2026 hh отдаёт страницу «Вакансии» новой вёрсткой: список — в группах vacanciesGroupList. Мост
        hh/1.7.0 читал только vacanciesGroups.list, видел ноль вакансий и молчал (владелец 04.12.2026: «почему не
        поступают отклики… не отображаются вакансии»). Оба вида дают одно и то же; незнакомый вид — ошибка сайта, а не
        «вакансий нет»; учётке не видно ни одной из открытых вакансий компании — своя беда no_access."""
        def catalog(text):
            return hh_bridge.catalog_from_state(hh_bridge.initial_state(text))

        rows = [vacancy_row(OPERATOR, 'Оператор call-центра', responses=152),
                vacancy_row(MARKETER, 'Младший маркетолог', responses=250),
                vacancy_row(1, 'Архивная', archived=True)]
        account, vacancies = catalog(grouped_vacancies_page(rows, open_total='8'))
        self.assertEqual(vacancies, catalog(vacancies_page())[1])
        self.assertEqual(account, {'manager': 'Руслан Тестов', 'employer': 'Ресурс Плюс KZ', 'employer_id': '10106941',
                                   'open_vacancies': 8})
        # Группы — несколько (по менеджерам): вакансии всех групп.
        split = [{'groupId': 'a', 'vacanciesList': rows[:1]}, {'groupId': 'b', 'vacanciesList': rows[1:]}]
        self.assertEqual(catalog(grouped_vacancies_page(groups=split, active=2))[1], vacancies)
        # Ровно как на живом кабинете 04.12.2026: открыто 8, учётке не видно ни одной — нужен доступ, а не «пусто».
        with self.assertRaises(hh_bridge.SiteTrouble) as caught:
            catalog(grouped_vacancies_page())
        self.assertEqual(caught.exception.kind, 'no_access')
        self.assertIn('«Руслан Тестов»', str(caught.exception))
        self.assertIn('ни одной из 8 открытых вакансий', str(caught.exception))
        # Открытых у компании нет (или hh этого не сказал) — пусто по-настоящему, без тревоги. Явный null — тоже пусто.
        self.assertEqual(catalog(grouped_vacancies_page(open_total='0'))[1], [])
        self.assertEqual(catalog(grouped_vacancies_page(open_total=None))[1], [])
        self.assertEqual(catalog(grouped_vacancies_page(groups=[{'groupId': 'all_vacancies', 'vacanciesList': None}],
                                                        open_total='0'))[1], [])
        # Видна часть открытых — читаются видимые; сколько открыто, «Интеграции» узнают из входа.
        account, vacancies = catalog(grouped_vacancies_page(rows[:1], open_total='8'))
        self.assertEqual(([v['id'] for v in vacancies], account['open_vacancies']), ([OPERATOR], 8))
        # Незнакомый вид — ошибка сайта (портал узнаёт «ошибку», руководителям — тревога), не ноль вакансий.
        broken_pages = {
            'другой ключ списка': grouped_vacancies_page(groups=None, managerVacancies={'vacanciesGroups': {'items': rows}}),
            'группы не списком': grouped_vacancies_page(groups='все'),
            'группа не словарём': grouped_vacancies_page(groups=[rows]),
            'группа без списка': grouped_vacancies_page(groups=[{'groupId': 'all_vacancies', 'vacancies': rows}]),
            'список не списком': grouped_vacancies_page(groups=[{'groupId': 'all_vacancies', 'vacanciesList': {'1': rows[0]}}]),
            'нет managerVacancies': grouped_vacancies_page(managerVacancies=None),
            'прежний list не списком': raw_page({'userType': 'employer', 'numOfOpenVacancies': '8',
                                                 'managerVacancies': {'vacanciesGroups': {'list': {'x': rows}}}}),
            'записи без номеров': grouped_vacancies_page([{'id': OPERATOR, 'title': 'Оператор'}]),
            'активные есть, списка нет': grouped_vacancies_page(active=3, open_total='8'),
        }
        for name, text in broken_pages.items():
            with self.subTest(name), self.assertRaises(hh_bridge.SiteTrouble) as caught:
                catalog(text)
            self.assertEqual(caught.exception.kind, 'error')
        # Одна странная запись среди знакомых — остальные читаются, о пропуске — в журнал.
        with self.assertLogs('cdr_bridge.hh_bridge', level='WARNING') as logged:
            _account, vacancies = catalog(grouped_vacancies_page(rows + [{'vacancyId': None, 'name': ''}]))
        self.assertEqual([v['id'] for v in vacancies], [OPERATOR, MARKETER])
        self.assertIn('без номера или названия', logged.output[0])

    def test_same_list_under_both_keys_is_read_once(self):
        """Учётке дали доступ (04.12.2026) — hh отдаёт тот же список и в vacanciesGroups.list, и в группах новой вёрстки.
        Мост hh/1.8.0 брал оба: 16 вакансий вместо 8 и счётчики каждой дважды за такт (двойная нагрузка на hh, к вечеру
        — суточный предохранитель). Вакансия — один раз, и запрос её счётчиков за такт — один."""
        rows = [vacancy_row(OPERATOR, 'Оператор call-центра', responses=152), vacancy_row(MARKETER, 'Младший маркетолог')]
        _account, vacancies = hh_bridge.catalog_from_state(hh_bridge.initial_state(grouped_vacancies_page(rows, with_list=True)))
        self.assertEqual([v['id'] for v in vacancies], [OPERATOR, MARKETER])
        self.http.routes['/employer/vacancies'] = lambda params: FakeResponse(
            200, grouped_vacancies_page(rows, with_list=True), url='https://almaty.hh.kz/employer/vacancies')
        self.portal.off = []
        bridge = self.bridge()
        bridge.cycle()
        self.assertEqual(sorted(p['vacancyId'] for p in self.calls('/shards/employer/candidates/counts')), sorted([OPERATOR, MARKETER]))
        self.assertEqual([v['id'] for v in self.portal.payloads[-1]['vacancies']], [OPERATOR, MARKETER])

    def test_site_trouble_kinds(self):
        site = hh_bridge.Site(self.config, http=self.http, sleep=lambda _s: None)
        self.http.routes['/employer/vacancies'] = FakeResponse(200, '<html/>', url='https://almaty.hh.kz/account/login?backurl=x')
        with self.assertRaises(hh_bridge.SiteTrouble) as caught:
            site.catalog()
        self.assertEqual(caught.exception.kind, 'login_required')
        self.http.routes['/shards/employer/candidates/counts'] = FakeResponse(403, 'Checking your browser… DDoS-Guard',
                                                                             headers={'Server': 'ddos-guard'})
        with self.assertRaises(hh_bridge.SiteTrouble) as caught:
            site.counts(OPERATOR)
        self.assertEqual(caught.exception.kind, 'blocked')
        self.http.routes['/shards/employer/candidates/counts'] = FakeResponse(502, 'bad gateway')
        with self.assertRaises(hh_bridge.SiteTrouble) as caught:
            site.counts(OPERATOR)
        self.assertEqual(caught.exception.kind, 'error')
        # Запросы — с браузером, в котором владелец вошёл, и его cookie.
        self.assertEqual(site.user_agent, 'Mozilla/5.0 (Windows NT 10.0) Chrome/151')
        self.assertEqual(site.http.cookies.get('hhtoken', domain='.hh.kz'), 'secret')

    # ── такт ────────────────────────────────────────────────────────────────

    def test_cycle_brings_only_fresh_responses_once(self):
        bridge = self.bridge()
        wait = bridge.cycle()
        self.assertEqual(wait, 180.0)                       # пауза портала — как есть: случайную выбирает портал
        # Первый обмен — за отсечкой, без чтения hh; второй — каталог и отклики после 12:08 Алматы.
        first, second = self.portal.payloads
        self.assertEqual((first['items'], first['vacancies'], first['session']), ([], None, 'ok'))
        self.assertIsNone(second['pause_sec'])                                # кабинет читается — своего отступа нет
        self.assertEqual([i['topic_id'] for i in second['items']], ['5000000003', '5000000002'])
        self.assertEqual([v['id'] for v in second['vacancies']], [OPERATOR, MARKETER])
        self.assertEqual(second['account']['employer'], 'Ресурс Плюс KZ')
        # Маркетолог выключен порталом — ни счётчиков, ни выдачи.
        self.assertEqual([p['vacancyId'] for p in self.calls('/shards/employer/candidates/counts')], [OPERATOR])
        # Первый взгляд: «Отклики» и непустые этапы (там могли оказаться отклики после отсечки).
        self.assertEqual(self.calls('/shards/employer/vacancyresponses/candidates_list'),
                         [{'vacancyId': OPERATOR, 'order': 'DATE', 'page': 0},
                          {'vacancyId': OPERATOR, 'order': 'DATE', 'page': 0, 'collection': 'phone_interview'}])
        self.assertTrue(os.path.exists(self.heartbeat))
        # Счётчики не сдвинулись — выдачу не читаем, порталу — только «я на связи».
        bridge.cycle()
        self.assertEqual(len(self.calls('/shards/employer/vacancyresponses/candidates_list')), 2)
        self.assertEqual(self.portal.payloads[-1]['items'], [])
        self.assertIsNone(self.portal.payloads[-1]['vacancies'])             # каталог свежий — не повторяем
        # Пришёл новый отклик — уходит только он.
        self.rows.insert(0, response(5000000005, '2026-11-23T11:00:00+03:00'))
        self.fingerprint = counts(32, 25)
        bridge.cycle()
        self.assertEqual([i['topic_id'] for i in self.portal.payloads[-1]['items']], ['5000000005'])
        self.assertEqual(self.calls('/shards/employer/vacancyresponses/candidates_list')[-1].get('collection'), None)
        # Рекрутер в hh успел перевести свежий отклик в «Телефонное интервью» до такта моста: в «Откликах» его нет, но
        # счётчик этапа вырос — мост смотрит и эту папку.
        self.folders['phone_interview'] = [response(5000000009, '2026-11-23T11:10:00+03:00')]
        self.fingerprint = {'counts': {'totalCandidatesByEmployerState': {'RESPONSE': 32, 'PHONE_INTERVIEW': 2},
                                       'totalUnreadCandidatesByEmployerState': {'RESPONSE': 25}}}
        bridge.cycle()
        self.assertEqual([i['topic_id'] for i in self.portal.payloads[-1]['items']], ['5000000009'])
        self.assertEqual(self.calls('/shards/employer/vacancyresponses/candidates_list')[-1].get('collection'),
                         'phone_interview')
        # Ночью портал называет паузу до двух часов — мост выдерживает её как есть.
        self.portal.next_poll = 7200
        self.assertEqual(bridge.cycle(), 7200.0)
        # Перезапуск моста: отданное помнится, повторов нет.
        self.fingerprint = counts(32, 24)
        again = self.bridge()
        again.cycle()
        self.assertEqual([p['items'] for p in self.portal.payloads[-2:]], [[], []])

    def test_cycle_on_listing_of_late_november(self):
        """Тот же такт — на выдаче вида hh с вечера 26.11.2026."""
        self.listing = page_entities
        self.test_cycle_brings_only_fresh_responses_once()

    def test_updated_parser_catches_up_what_the_old_one_missed(self):
        """Состояние оставил hh/1.5.1: счётчики «увидены», а отклик, который рекрутер в hh уже перевёл в «Телефонное
        интервью», не отдан — прежний разбор не понял выдачу (так пропали 8 откликов 26–27.11.2026). Обновлённый мост
        первым тактом заново смотрит «Отклики» и непустые этапы и отдаёт пропущенное; отданное раньше не повторяется,
        следующий перезапуск выдачу заново не читает."""
        self.listing = page_entities
        candidate, resume = response(5000000010, '2026-11-26T21:33:07.1+03:00')
        candidate.update(employerState='PHONE_INTERVIEW', initialTopicType='RESPONSE_BY_APPLICANT_WITH_PROFILE')
        self.folders['phone_interview'] = [(candidate, resume)]
        with open(self.config['state_file'], 'w', encoding='utf-8') as handle:
            json.dump({'seen': ['5000000003', '5000000002'], 'pending': [], 'photos': [],
                       'fingerprints': {OPERATOR: hh_bridge.counts_fingerprint(self.fingerprint)}}, handle)
        bridge = self.bridge()
        bridge.cycle()
        self.assertEqual([[i['topic_id'] for i in p['items']] for p in self.portal.payloads], [[], ['5000000010']])
        self.assertEqual(self.portal.payloads[1]['items'][0]['phone'], '+7 (701) 555-00-10')
        self.assertEqual([p.get('collection') for p in self.calls('/shards/employer/vacancyresponses/candidates_list')],
                         [None, 'phone_interview'])
        with open(self.config['state_file'], encoding='utf-8') as handle:
            self.assertEqual(json.load(handle)['listing'], hh_bridge.LISTING_VERSION)
        # Перезапуск на новом состоянии: счётчики не сдвинулись — выдача не читается, отданное не повторяется.
        reads = len(self.calls('/shards/employer/vacancyresponses/candidates_list'))
        self.bridge().cycle()
        self.assertEqual(len(self.calls('/shards/employer/vacancyresponses/candidates_list')), reads)
        self.assertEqual(self.portal.payloads[-1]['items'], [])
        # Новый отклик — уходит, как прежде.
        self.rows.insert(0, response(5000000011, '2026-11-27T10:00:00+03:00'))
        self.fingerprint = counts(32, 25)
        bridge.cycle()
        self.assertEqual([i['topic_id'] for i in self.portal.payloads[-1]['items']], ['5000000011'])

    def test_portal_down_keeps_queue_across_restart(self):
        bridge = self.bridge()
        bridge.cycle()                                                      # отсечка известна, два отклика отданы
        self.rows.insert(0, response(5000000006, '2026-11-23T11:30:00+03:00'))
        self.fingerprint = counts(33, 26)
        self.portal.down = True
        self.assertEqual(bridge.cycle(), 5.0)                               # пауза портала
        self.assertEqual([i['topic_id'] for i in bridge.pending], ['5000000006'])
        # Очередь — на диске: новый процесс отдаёт её первым же обменом, когда портал вернулся, и выдачу заново не
        # читает (счётчики уже сошлись).
        bridge._save_state()
        self.portal.down = False
        restarted = self.bridge()
        self.assertEqual([i['topic_id'] for i in restarted.pending], ['5000000006'])
        reads = len(self.calls('/shards/employer/vacancyresponses/candidates_list'))
        sent = len(self.portal.payloads)
        restarted.cycle()
        self.assertEqual([[i['topic_id'] for i in p['items']] for p in self.portal.payloads[sent:]], [['5000000006'], []])
        self.assertEqual(restarted.pending, [])
        self.assertEqual(len(self.calls('/shards/employer/vacancyresponses/candidates_list')), reads)
        # Портал лёг, а очередь на диск не попала (обмен не дошёл до записи): отпечатки на диске прежние — новый процесс
        # перечитает выдачу и найдёт отклик заново.
        self.rows.insert(0, response(5000000007, '2026-11-23T11:40:00+03:00'))
        self.fingerprint = counts(34, 27)
        self.portal.down = True
        restarted.cycle()
        self.portal.down = False
        fresh = self.bridge()
        self.assertEqual(fresh.pending, [])
        sent = len(self.portal.payloads)
        fresh.cycle()
        self.assertEqual([[i['topic_id'] for i in p['items']] for p in self.portal.payloads[sent:]], [[], ['5000000007']])

    def test_new_response_brings_resume_and_letter_without_contacts(self):
        """Владелец 23.11.2026 выбрал «Полное резюме и письмо»: мост открывает каждый новый отклик один раз — страницу
        резюме из отклика (vacancyId и t) — и отдаёт резюме без контактов и письмо с абзацами."""
        bridge = self.bridge()
        bridge.cycle()
        items = self.portal.payloads[1]['items']
        first = items[0]
        resume = first['resume']
        self.assertEqual(resume['title'], 'Оператор call-центра')
        self.assertEqual(resume['salary'], {'amount': 250000, 'currency': 'KZT'})
        self.assertEqual((resume['age'], resume['gender'], resume['area'], resume['metro'], resume['citizenship']),
                         (27, 'female', 'Алматы', 'Алатау', ['Казахстан']))
        self.assertEqual((resume['relocation'], resume['business_trips'], resume['travel_time']), ('no_relocation', 'never', 'any'))
        self.assertEqual((resume['employment'], resume['schedule'], resume['formats']), (['full', 'part'], ['shift'], ['ON_SITE']))
        self.assertEqual(resume['experience_total'], {'years': 5, 'months': 10})
        self.assertEqual(resume['experience'], [{'company': 'ТОО Ромашка', 'area': 'Алматы', 'position': 'Оператор',
                                                 'start': '2020-01-01', 'end': None, 'years': 5, 'months': 10,
                                                 'description': 'Входящие звонки\n\nЧаты'}])
        self.assertEqual((resume['education_level'], resume['education'][0]['name'], resume['courses'][0]['name']),
                         ('higher', 'КазНУ', 'Курсы продаж'))
        self.assertEqual(resume['languages'], [{'title': 'Русский', 'degree': 'l1'}, {'title': 'Английский', 'degree': 'b1'}])
        self.assertEqual((resume['key_skills'], resume['about']), (['Продажи', 'CRM'], 'Ответственная, люблю общаться.'))
        self.assertEqual((resume['driver_license'], resume['medical_book'], resume['has_vehicle']), (['B'], True, None))
        self.assertEqual(first['letter'], 'Здравствуйте!\nХочу работать у вас.')
        text = json.dumps(items, ensure_ascii=False)
        for secret in ('candidate@example.com', '+7 701 000 00 00', '1998-01-01', '43.2'):
            self.assertNotIn(secret, text)                                   # контактов резюме в докладе нет
        # Страница — из отклика (vacancyId и t), по одной на новый отклик.
        resume_calls = [(path, params) for path, params in self.http.calls if path.startswith('/resume/')]
        self.assertEqual(resume_calls, [('/resume/%038x' % 5000000003, {'vacancyId': OPERATOR, 't': '5000000003'}),
                                        ('/resume/%038x' % 5000000002, {'vacancyId': OPERATOR, 't': '5000000002'})])
        # Следующий такт с теми же откликами страниц резюме больше не открывает.
        self.fingerprint = counts(31, 23)
        bridge.cycle()
        self.assertEqual(len([1 for path, _params in self.http.calls if path.startswith('/resume/')]), 2)

    def test_auto_response_tag_in_both_listings(self):
        """Владелец 07.12.2026: «Надо сделать так что бы интеграция передавала признак Автоотклик». hh помечает автоотклик
        тегом кандидата в выдаче (tags[].type, как рисует его сам кабинет): AUTO_RESPONSE, у подписчика hh PRO —
        AUTO_RESPONSE_HH_PRO (он уточняет обычный). Прочие теги и мусор — не автоотклик; в обоих видах выдачи."""
        auto, auto_resume = response(5000000021, '2026-11-23T10:40:00+03:00')
        auto['tags'] = [{'type': 'AWAITING_REPLY', 'data': {'durationMs': 1}}, {'type': 'AUTO_RESPONSE'}]
        pro, pro_resume = response(5000000022, '2026-11-23T10:41:00+03:00')
        pro['tags'] = [{'type': 'AUTO_RESPONSE'}, {'type': 'AUTO_RESPONSE_HH_PRO'}]
        plain, plain_resume = response(5000000023, '2026-11-23T10:42:00+03:00')
        plain['tags'] = [{'type': 'AWAITING_REPLY'}, 'AUTO_RESPONSE', None, {'type': None}]
        odd, odd_resume = response(5000000024, '2026-11-23T10:43:00+03:00')
        odd['tags'] = {'type': 'AUTO_RESPONSE'}
        vacancy = {'id': OPERATOR, 'name': 'Оператор call-центра'}
        rows = ((auto, auto_resume), (pro, pro_resume), (plain, plain_resume), (odd, odd_resume),
                response(5000000025, '2026-11-23T10:44:00+03:00'))
        for listing in (page, page_entities):
            items = hh_bridge.items_from_page(listing(*rows), vacancy)
            self.assertEqual([(i['topic_id'], i['auto_response']) for i in items], [
                ('5000000021', 'AUTO_RESPONSE'), ('5000000022', 'AUTO_RESPONSE_HH_PRO'), ('5000000023', None),
                ('5000000024', None), ('5000000025', None)], listing.__name__)

    def test_auto_responses_off_go_to_portal_without_opening_the_resume(self):
        """Владелец 07.12.2026: «добавить возможность выключить получение авто откликов в настройках вакансии». Портал
        называет вакансии, чьи автоотклики не переносит (settings.auto_off): мост отдаёт такой отклик с тегом (исход
        ставит портал), но страницу резюме не открывает — на hh отклик остаётся непросмотренным. Обычный отклик той же
        вакансии и автоотклик вакансии без запрета — с резюме, как прежде."""
        self.listing = page_entities
        self.rows[0][0]['tags'] = [{'type': 'AUTO_RESPONSE'}]                 # 5000000003 — автоотклик
        self.portal.auto_off = [OPERATOR]
        bridge = self.bridge()
        bridge.cycle()
        items = {i['topic_id']: i for i in self.portal.payloads[1]['items']}
        self.assertEqual(sorted(items), ['5000000002', '5000000003'])
        self.assertEqual((items['5000000003']['auto_response'], 'resume' in items['5000000003']), ('AUTO_RESPONSE', False))
        self.assertEqual((items['5000000002']['auto_response'], items['5000000002']['resume']['title']), (None, 'Оператор call-центра'))
        self.assertEqual([path for path, _params in self.http.calls if path.startswith('/resume/')], ['/resume/%038x' % 5000000002])
        # Запрет сняли — новый автоотклик снова с резюме.
        self.portal.auto_off = []
        bridge.cycle()                                                      # портал называет пустой список
        candidate, resume = response(5000000006, '2026-11-23T11:30:00+03:00')
        candidate['tags'] = [{'type': 'AUTO_RESPONSE_HH_PRO'}]
        self.rows.insert(0, (candidate, resume))
        self.fingerprint = counts(33, 26)
        bridge.cycle()
        last = self.portal.payloads[-1]['items']
        self.assertEqual([(i['topic_id'], i['auto_response'], bool(i.get('resume'))) for i in last],
                         [('5000000006', 'AUTO_RESPONSE_HH_PRO', True)])

    def test_auto_responses_default_off_from_first_sight(self):
        """Владелец 11.12.2026: «Надо сделать так что бы у новых вакансий были отключены автоотклики дефолтно». Портал
        с hh/1.11.0 называет, где автоотклики переносятся (settings.auto_on): у остальных вакансий — и у новой, которой
        портал ещё не знает и потому не назвал в auto_off, — мост резюме автоотклика не открывает с первого же такта.
        Обычный отклик — с резюме. Вакансия в auto_on — автоотклик с резюме. Прежний портал (auto_on нет) — как раньше:
        не открывается только у вакансий из auto_off."""
        self.listing = page_entities
        self.rows[0][0]['tags'] = [{'type': 'AUTO_RESPONSE'}]                 # 5000000003 — автоотклик
        self.portal.auto_off = []                                            # о новой вакансии портал ещё не знает
        self.portal.auto_on = []
        bridge = self.bridge()
        bridge.cycle()
        self.assertEqual((bridge.auto_on, bridge.auto_off), (set(), set()))
        items = {i['topic_id']: i for i in self.portal.payloads[1]['items']}
        self.assertEqual(sorted(items), ['5000000002', '5000000003'])
        self.assertEqual((items['5000000003']['auto_response'], 'resume' in items['5000000003']), ('AUTO_RESPONSE', False))
        self.assertEqual(items['5000000002']['resume']['title'], 'Оператор call-центра')
        self.assertEqual([path for path, _params in self.http.calls if path.startswith('/resume/')], ['/resume/%038x' % 5000000002])
        # Руководитель выбрал у оператора «Переносить» — новый автоотклик с резюме.
        self.portal.auto_on = [OPERATOR]
        bridge.cycle()                                                      # портал называет оператора
        self.assertEqual(bridge.auto_on, {OPERATOR})
        candidate, resume = response(5000000006, '2026-11-23T11:30:00+03:00')
        candidate['tags'] = [{'type': 'AUTO_RESPONSE_HH_PRO'}]
        self.rows.insert(0, (candidate, resume))
        self.fingerprint = counts(33, 26)
        bridge.cycle()
        self.assertEqual([(i['topic_id'], i['auto_response'], bool(i.get('resume'))) for i in self.portal.payloads[-1]['items']],
                         [('5000000006', 'AUTO_RESPONSE_HH_PRO', True)])
        # Портал откатили на прежний — он списка не шлёт: действует только auto_off, как раньше.
        self.portal.auto_on = None
        bridge.cycle()
        self.assertIsNone(bridge.auto_on)
        self.assertEqual([bridge._auto_off(v) for v in (OPERATOR, MARKETER)], [False, False])

    def test_auto_off_rule(self):
        """Чьи автоотклики мост отдаёт без резюме: из auto_off — всегда; если портал назвал auto_on — всех, кого там нет."""
        bridge = self.bridge()
        bridge.auto_off, bridge.auto_on = {MARKETER}, None
        self.assertEqual([bridge._auto_off(v) for v in (OPERATOR, MARKETER)], [False, True])
        bridge.auto_on = {OPERATOR, MARKETER}
        self.assertEqual([bridge._auto_off(v) for v in (OPERATOR, MARKETER, '1')], [False, True, True])
        bridge.auto_off, bridge.auto_on = set(), set()
        self.assertEqual([bridge._auto_off(v) for v in (OPERATOR, MARKETER)], [True, True])

    def test_resume_page_failure_still_sends_the_response(self):
        """Страница резюме не открылась (hh ответил 500) — отклик всё равно уходит: карточка важнее. Вход слетел на
        странице резюме — такт прерывается, как на любом запросе, и отклик находится снова в следующий."""
        self.http.routes['/resume/*'] = FakeResponse(500, 'сбой')
        bridge = self.bridge()
        bridge.cycle()
        items = self.portal.payloads[1]['items']
        self.assertEqual([i['topic_id'] for i in items], ['5000000003', '5000000002'])
        self.assertTrue(all('resume' not in i and 'letter' not in i for i in items))
        # hh переделал страницу резюме (поле другого вида) — разбор падает, но отклик всё равно уходит.
        broken = html_lib.escape(json.dumps({'resume': {'experience': {'value': 'не список', 'type': 'list'},
                                                        'salary': {'value': [1, 2], 'type': 'salary'},
                                                        'citizenship': {'value': 'строка', 'type': 'list'}}}))
        self.http.routes['/resume/*'] = FakeResponse(200, '<template id="HH-Lux-InitialState">%s</template>' % broken,
                                                     url='https://almaty.hh.kz/resume/x')
        self.rows.insert(0, response(5000000004 + 4, '2026-11-23T10:50:00+03:00'))
        self.fingerprint = counts(31, 25)
        bridge.cycle()
        self.assertEqual([i['topic_id'] for i in self.portal.payloads[-1]['items']], ['5000000008'])
        self.http.routes['/resume/*'] = FakeResponse(200, '<html/>', url='https://almaty.hh.kz/account/login')
        self.rows.insert(0, response(5000000005, '2026-11-23T11:00:00+03:00'))
        self.fingerprint = counts(32, 25)
        bridge.cycle()
        self.assertEqual((self.portal.payloads[-1]['session'], self.portal.payloads[-1]['items']), ('login_required', []))
        self.http.routes['/resume/*'] = lambda path, params: FakeResponse(200, resume_page(path.rsplit('/', 1)[1], letter=None),
                                                                         url='https://almaty.hh.kz' + path)
        bridge.cycle()
        last = self.portal.payloads[-1]
        self.assertEqual(([i['topic_id'] for i in last['items']], last['session']), (['5000000005'], 'ok'))
        self.assertEqual((last['items'][0]['resume']['title'], last['items'][0]['letter']), ('Оператор call-центра', None))

    def test_only_enabled_vacancies_are_read(self):
        """Владелец 17.12.2026: «новые вакансии не попадали в воронку автоматически а только после включения и выбора
        вакансии». Портал с hh/1.12.0 называет нужные вакансии (settings.on): новую, которой там нет, мост показывает
        порталу в списке кабинета, но не читает — ни счётчиков, ни выдачи, ни резюме, и на hh её отклики остаются
        непросмотренными. Включили — отклики с этой минуты; попросили прежние — дочитывает. Прежний портал списка не шлёт
        — читаются все, кроме выключенных, как раньше."""
        self.portal.off, self.portal.on = [], []
        bridge = self.bridge()
        bridge.cycle()
        bridge.cycle()
        self.assertEqual([v['id'] for v in self.portal.payloads[1]['vacancies']], [OPERATOR, MARKETER])   # руководитель видит обе
        self.assertEqual([i for p in self.portal.payloads for i in p['items']], [])
        self.assertEqual({path for path, _params in self.http.calls}, {'/employer/vacancies'})             # больше ничего не открыто
        self.assertEqual(bridge.on, set())
        # Оператора включили в 12:15: отклик 12:20 — да, 12:09 — нет; маркетолога мост по-прежнему не трогает.
        self.portal.on, self.portal.since_by_vacancy = [OPERATOR], {OPERATOR: '2026-11-23T12:15:00+05:00'}
        bridge.cycle()                                                      # портал называет оператора
        bridge.cycle()
        self.assertEqual([i['topic_id'] for p in self.portal.payloads for i in p['items']], ['5000000003'])
        asked = {str(params.get('vacancyId')) for path, params in self.http.calls if path.startswith('/shards/')}
        self.assertEqual(asked, {OPERATOR})
        # «Перенести прежние» — отклики до включения доходят, уже отданное не повторяется.
        self.portal.since_by_vacancy = self.portal.backfill = {OPERATOR: '2026-11-23T12:00:00+05:00'}
        bridge.cycle()
        bridge.cycle()
        self.assertIn('5000000002', [i['topic_id'] for i in self.portal.payloads[-1]['items']])
        self.assertNotIn('5000000003', [i['topic_id'] for i in self.portal.payloads[-1]['items']])
        # Выключенная сильнее списка нужных; портал откатили — списка нет, читаются все, кроме выключенных.
        bridge.off, bridge.on = {OPERATOR}, {OPERATOR, MARKETER}
        self.assertEqual([bridge._tracked(v) for v in (OPERATOR, MARKETER, '1')], [False, True, False])
        self.portal.on = None
        bridge.cycle()
        self.assertIsNone(bridge.on)
        self.assertEqual([bridge._tracked(v) for v in (OPERATOR, MARKETER, '1')], [True, True, True])

    def test_vacancy_tracked_later_brings_only_responses_after_it(self):
        """Вакансию включили в «Настройках» позже общей отсечки — мост отдаёт порталу только её отклики после минуты
        включения: 12:20 — да, 12:09 (после общей отсечки 12:08, но до включения в 12:15) — нет."""
        self.portal.since_by_vacancy = {OPERATOR: '2026-11-23T12:15:00+05:00'}
        bridge = self.bridge()
        bridge.cycle()
        self.assertEqual([i['topic_id'] for p in self.portal.payloads for i in p['items']], ['5000000003'])
        # Включили ещё раз (момент сдвинулся) — уже отданное не повторяется.
        self.portal.since_by_vacancy = {OPERATOR: '2026-11-23T12:30:00+05:00'}
        self.fingerprint = counts(32, 25)
        bridge.cycle()
        self.assertEqual(self.portal.payloads[-1]['items'], [])

    def test_portal_outage_does_not_speed_up_hh(self):
        """Портал лёг — мост стучится только к нему, hh не читает; ответил — очередь дослана, и до следующего чтения hh
        мост выжидает названную паузу: простой портала не учащает опрос hh, ночью тоже."""
        bridge = self.bridge()
        bridge.cycle()
        self.rows.insert(0, response(5000000006, '2026-11-23T11:30:00+03:00'))
        self.fingerprint = counts(33, 26)
        self.portal.down = True
        self.assertEqual(bridge.cycle(), 5.0)                               # отклик прочитан, доклад не дошёл
        read = len(self.http.calls)
        self.assertEqual([bridge.cycle() for _ in range(3)], [15.0, 30.0, 60.0])
        self.assertEqual(len(self.http.calls), read)                        # в hh — ни запроса
        self.portal.down = False
        self.portal.next_poll = 5400
        self.assertEqual(bridge.cycle(), 5400.0)
        self.assertEqual([i['topic_id'] for i in self.portal.payloads[-1]['items']], ['5000000006'])
        self.assertEqual(len(self.http.calls), read)
        bridge.cycle()                                                      # пауза вышла — снова кабинет
        self.assertGreater(len(self.http.calls), read)

    def test_heartbeat_during_long_pause(self):
        """Ночная пауза — до двух часов, а проверка контейнера ждёт пульс не реже раза в 15 минут: пока такт прошёл как
        надо, пульс обновляется и в паузе; при беде — нет."""
        bridge = self.bridge()
        waits = []
        bridge.stop_event = SimpleNamespace(wait=lambda seconds: waits.append(seconds) or False)
        bridge.healthy = True
        self.assertFalse(bridge.rest(700.0))
        self.assertEqual(waits, [300.0, 300.0, 100.0])
        self.assertTrue(os.path.exists(self.heartbeat))
        os.remove(self.heartbeat)
        bridge.healthy = False
        bridge.rest(700.0)
        self.assertFalse(os.path.exists(self.heartbeat))
        bridge.stop_event = SimpleNamespace(wait=lambda seconds: True)       # остановка посреди паузы — сразу
        self.assertTrue(bridge.rest(7200.0))

    def test_lost_login_is_reported_and_polled_rarely(self):
        bridge = self.bridge()
        bridge.cycle()
        os.remove(self.heartbeat)
        bridge.catalog_at = None
        self.http.routes['/employer/vacancies'] = FakeResponse(200, '<html/>', url='https://almaty.hh.kz/account/login')
        self.assertEqual(bridge.cycle(), 1800.0)                            # вход сам не вернётся — раз в полчаса
        last = self.portal.payloads[-1]
        self.assertEqual((last['session'], last['items'], last['vacancies']), ('login_required', [], None))
        self.assertIn('страницу входа', last['detail'])
        self.assertEqual(last['pause_sec'], 1800.0)                         # портал знает отступ — сторож не тревожит
        self.assertFalse(os.path.exists(self.heartbeat))                    # без входа пульса нет
        self.assertEqual(bridge.cycle(), 1800.0)
        self.http.routes['/employer/vacancies'] = lambda params: FakeResponse(200, vacancies_page(),
                                                                              url='https://almaty.hh.kz/employer/vacancies')
        self.assertEqual(bridge.cycle(), 180.0)
        self.assertEqual((self.portal.payloads[-1]['session'], self.portal.payloads[-1]['pause_sec']), ('ok', None))
        # Защита сайта не пускает — отступить надолго и всё дальше: 15 минут, полчаса, час.
        bridge.catalog_at = None
        self.http.routes['/employer/vacancies'] = FakeResponse(403, 'DDoS-Guard', headers={'Server': 'ddos-guard'})
        self.assertEqual([bridge.cycle() for _ in range(4)], [900.0, 1800.0, 3600.0, 3600.0])
        self.assertEqual(self.portal.payloads[-1]['session'], 'blocked')
        # Ночью отступ не короче ночной паузы портала: сбой hh не учащает опрос.
        self.portal.next_poll = 5400
        self.assertEqual(bridge.cycle(), 5400.0)

    def test_no_access_to_vacancies_is_reported_and_polled_rarely(self):
        """Как на живом кабинете 04.12.2026: вход в порядке, а учётке моста не видно ни одной из 8 открытых вакансий
        компании. Мост hh/1.7.0 сутками докладывал «в порядке, вакансий 0»; теперь портал узнаёт «нет доступа к
        вакансиям» с пояснением (и шлёт тревогу руководителям), мост смотрит список снова через 15 минут, дальше раз в
        полчаса. Доступ вернули — вакансии и отклики идут с первого же такта."""
        self.http.routes['/employer/vacancies'] = lambda params: FakeResponse(200, grouped_vacancies_page(),
                                                                              url='https://almaty.hh.kz/employer/vacancies')
        bridge = self.bridge()
        self.assertEqual(bridge.cycle(), 900.0)
        last = self.portal.payloads[-1]
        self.assertEqual((last['session'], last['items'], last['vacancies'], last['pause_sec']), ('no_access', [], None, 900.0))
        self.assertIn('ни одной из 8 открытых вакансий компании', last['detail'])
        self.assertEqual(self.calls('/shards/employer/candidates/counts'), [])          # читать нечего
        self.assertFalse(os.path.exists(self.heartbeat))
        self.assertEqual(bridge.cycle(), 1800.0)
        self.assertEqual(bridge.cycle(), 1800.0)
        self.assertEqual(len(self.calls('/employer/vacancies')), 3)                     # список — каждый раз заново
        # Доступ дали: список новой вёрстки, отклики после отсечки уходят тем же тактом.
        rows = [vacancy_row(OPERATOR, 'Оператор call-центра', responses=152), vacancy_row(MARKETER, 'Младший маркетолог')]
        self.http.routes['/employer/vacancies'] = lambda params: FakeResponse(200, grouped_vacancies_page(rows),
                                                                              url='https://almaty.hh.kz/employer/vacancies')
        self.assertEqual(bridge.cycle(), 180.0)
        last = self.portal.payloads[-1]
        self.assertEqual((last['session'], last['pause_sec']), ('ok', None))
        self.assertEqual([v['id'] for v in last['vacancies']], [OPERATOR, MARKETER])
        self.assertEqual(last['account']['open_vacancies'], 8)
        self.assertEqual([i['topic_id'] for i in last['items']], ['5000000003', '5000000002'])
        self.assertTrue(os.path.exists(self.heartbeat))

    def test_first_sight_of_a_vacancy_the_bridge_never_carried(self):
        """Вернувшийся доступ открывает мосту вакансии, которых он раньше не видел (у компании их 8, а 23.11 он читал
        три). Отклики на них с 23.11 — сотни карточек чужих вакансий, и мост открыл бы каждое резюме (на hh отклик стал
        бы «Просмотрен»). Вакансия, чьих откликов мост ни разу не переносил, — только отклики не старше 6 часов; отсечка
        запоминается: старшие не всплывают ни со следующим откликом, ни после перезапуска, ни когда вакансия пропала из
        списка и вернулась."""
        self.clock = lambda: datetime(2026, 11, 27, 12, 0, tzinfo=ALMATY).timestamp()       # часы стоят: отсечка — до секунды
        old = response(5000000101, '2026-11-27T00:30:00+03:00')         # 02:30 Алматы — старше 6 часов
        mid = response(5000000102, '2026-11-27T05:00:00+03:00')         # 07:00
        new = response(5000000103, '2026-11-27T09:30:00+03:00')         # 11:30
        self.rows[:] = [new, mid, old]
        bridge = self.bridge()
        with self.assertLogs('cdr_bridge.hh_bridge', level='INFO') as logged:
            bridge.cycle()
        self.assertEqual([i['topic_id'] for p in self.portal.payloads for i in p['items']], ['5000000103', '5000000102'])
        self.assertTrue(any('мост видит её впервые' in line and 'старших не переносится 1' in line for line in logged.output))
        opened = [path for path, _params in self.http.calls if path.startswith('/resume/')]
        self.assertEqual(opened, ['/resume/%038x' % 5000000103, '/resume/%038x' % 5000000102])   # старое резюме не открыто
        with open(self.config['state_file'], encoding='utf-8') as handle:
            self.assertEqual(json.load(handle)['cutoffs'], {OPERATOR: '2026-11-27T01:00:00+00:00'})   # 06:00 Алматы
        # Новый отклик — уходит он один: старый за отсечкой не всплывает.
        self.rows.insert(0, response(5000000104, '2026-11-27T09:50:00+03:00'))
        self.fingerprint = counts(32, 25)
        bridge.cycle()
        self.assertEqual([i['topic_id'] for i in self.portal.payloads[-1]['items']], ['5000000104'])
        # Перезапуск — то же.
        self.fingerprint = counts(33, 26)
        self.bridge().cycle()
        self.assertEqual(self.portal.payloads[-1]['items'], [])
        # Вакансия пропала из списка (доступ сняли) и вернулась через двое суток: её отклики мост уже переносил — он
        # догоняет пропущенное, но не раньше прежней отсечки.
        self.clock = lambda: datetime(2026, 11, 29, 12, 0, tzinfo=ALMATY).timestamp()
        self.http.routes['/employer/vacancies'] = lambda params: FakeResponse(
            200, grouped_vacancies_page([vacancy_row(MARKETER, 'Младший маркетолог')]), url='https://almaty.hh.kz/employer/vacancies')
        bridge.catalog_at = None
        bridge.cycle()
        self.assertNotIn(OPERATOR, bridge.state['fingerprints'])
        gap = response(5000000105, '2026-11-28T10:00:00+03:00')         # пришёл, пока вакансии не было видно
        self.rows.insert(0, gap)
        self.http.routes['/employer/vacancies'] = lambda params: FakeResponse(200, vacancies_page(),
                                                                              url='https://almaty.hh.kz/employer/vacancies')
        bridge.catalog_at = None
        bridge.cycle()
        self.assertEqual([i['topic_id'] for i in self.portal.payloads[-1]['items']], ['5000000105'])
        self.assertEqual(bridge.state['cutoffs'][OPERATOR], '2026-11-27T01:00:00+00:00')

    def test_first_sight_of_a_vacancy_the_bridge_carried_before(self):
        """Знакомая вакансия (мост переносил её отклики — их номера есть в выдаче) после простоя доступа: пропущенное
        доходит, но не старше недели — давно ушедших откликов в «Отклики» не высыпать."""
        self.clock = lambda: datetime(2026, 12, 4, 12, 0, tzinfo=ALMATY).timestamp()
        carried = response(5000000201, '2026-11-24T10:00:00+03:00')     # перенесён до простоя
        stale = response(5000000202, '2026-11-26T10:00:00+03:00')       # 26.11 12:00 — старше недели
        missed = response(5000000203, '2026-12-02T20:00:00+03:00')      # простой с 02.12 — доходит
        fresh = response(5000000204, '2026-12-04T09:00:00+03:00')
        self.rows[:] = [fresh, missed, stale, carried]
        with open(self.config['state_file'], 'w', encoding='utf-8') as handle:
            json.dump({'seen': ['5000000201'], 'pending': [], 'photos': [], 'fingerprints': {},
                       'listing': hh_bridge.LISTING_VERSION}, handle)
        bridge = self.bridge()
        with self.assertLogs('cdr_bridge.hh_bridge', level='INFO') as logged:
            bridge.cycle()
        self.assertEqual([i['topic_id'] for p in self.portal.payloads for i in p['items']], ['5000000204', '5000000203'])
        self.assertTrue(any('отклики её мост уже переносил' in line for line in logged.output))
        self.assertEqual(bridge.state['cutoffs'][OPERATOR], '2026-11-27T07:00:00+00:00')          # 27.11 12:00 Алматы

    def test_backfill_brings_earlier_responses_of_a_linked_vacancy_once(self):
        """«Нелинейная вакансия» закреплена за вакансией hh (владелец 07.12.2026: «И прежние, со дня открытия»): портал
        просит дочитать её отклики с 20.11 — мост проходит «Отклики» и непустые папки этапов мимо общей отсечки 23.11 и
        отсечки первого взгляда, один раз; портал назвал момент раньше — дочитывает до него. Отказы не читаются."""
        self.at(2026, 12, 7, 12, 0)
        early = response(5000000301, '2026-11-21T10:00:00+03:00')             # до общей отсечки — дочитывается
        before = response(5000000302, '2026-11-19T10:00:00+03:00')            # до дня открытия — нет
        moved = response(5000000303, '2026-11-22T10:00:00+03:00')             # рекрутер перевёл в «Телефонное интервью»
        fresh = response(5000000304, '2026-12-07T08:00:00+03:00')             # свежий — и при обычном опросе
        self.rows[:] = [fresh, early, before]
        self.folders['phone_interview'] = [moved]
        self.portal.backfill = {OPERATOR: '2026-11-20T00:00:00+05:00'}
        bridge = self.bridge()
        with self.assertLogs('cdr_bridge.hh_bridge', level='INFO') as logged:
            bridge.cycle()
        self.assertEqual(sorted(i['topic_id'] for p in self.portal.payloads for i in p['items']),
                         ['5000000301', '5000000303', '5000000304'])
        self.assertTrue(any('дочитаны отклики с 20.11 00:00: новых для портала 3' in line for line in logged.output))
        folders = {params.get('collection') for params in self.calls('/shards/employer/vacancyresponses/candidates_list')}
        self.assertEqual(folders, {None, 'phone_interview'})                  # отказов — нет
        self.assertEqual(bridge.state['backfilled'], {OPERATOR: '2026-11-19T19:00:00+00:00'})       # 20.11 00:00 Алматы
        # Портал узнаёт, что дочитано: подсказка «переносим» на странице вакансии гаснет.
        bridge.cycle()
        self.assertEqual(self.portal.payloads[-1]['backfilled'], {OPERATOR: '2026-11-19T19:00:00+00:00'})
        # Дочитано — повторно не листает, пока счётчики не сдвинулись.
        listed = len(self.calls('/shards/employer/vacancyresponses/candidates_list'))
        bridge.cycle()
        self.assertEqual(len(self.calls('/shards/employer/vacancyresponses/candidates_list')), listed)
        self.assertEqual(self.portal.payloads[-1]['items'], [])
        # После перезапуска — тоже (отметка в состоянии на диске).
        restarted = self.bridge()
        restarted.cycle()
        self.assertEqual(len(self.calls('/shards/employer/vacancyresponses/candidates_list')), listed)
        # Портал назвал момент раньше (дату открытия поправили) — дочитывается до него, уже отданное не повторяется.
        self.portal.backfill = {OPERATOR: '2026-11-18T00:00:00+05:00'}
        restarted.cycle()                                                     # узнал новый момент
        restarted.cycle()
        self.assertEqual([i['topic_id'] for i in self.portal.payloads[-1]['items']], ['5000000302'])

    def test_count_task_counts_earlier_unsent_responses_without_opening_resumes(self):
        """До подтверждения переноса портал спрашивает число (владелец 07.12.2026: «подтверждение с кол-вом предыдущих
        откликов до подключения»): мост считает по той же выдаче, что дочитывание, — с момента, ещё не отданные, папки
        этапов тоже; резюме не открывает."""
        self.at(2026, 12, 7, 12, 0)
        self.rows[:] = [response(5000000501, '2026-11-21T10:00:00+03:00'), response(5000000502, '2026-11-19T10:00:00+03:00')]
        self.folders['phone_interview'] = [response(5000000503, '2026-11-22T10:00:00+03:00')]
        bridge = self.bridge()
        task = {'id': '77', 'kind': 'count', 'vacancy_id': OPERATOR, 'since': '2026-11-20T00:00:00+05:00'}
        result = bridge.run_task(task)
        self.assertEqual((result['id'], result['ok'], result['kind'], result['count']), ('77', True, 'count', 2))
        self.assertEqual([path for path, _params in self.http.calls if path.startswith('/resume/')], [])
        # Уже отданное порталу не считается.
        bridge._seen.add('5000000501')
        self.assertEqual(bridge.run_task(task)['count'], 1)
        # Задание без вакансии или момента — отказ, мост живёт дальше.
        self.assertFalse(bridge.run_task({'id': '78', 'kind': 'count', 'vacancy_id': 'x'})['ok'])

    def test_backfill_of_a_vacancy_seen_first_keeps_first_sight_cutoff_for_later(self):
        """Вакансию закрепили, когда мост видит её впервые: дочитанное отдаётся целиком, а отсечка первого взгляда
        всё равно записывается — для обычного опроса дальше."""
        self.at(2026, 12, 7, 12, 0)
        self.rows[:] = [response(5000000401, '2026-11-25T10:00:00+03:00')]
        self.folders['phone_interview'] = []
        self.portal.backfill = {OPERATOR: '2026-11-24T00:00:00+05:00'}
        bridge = self.bridge()
        bridge.cycle()
        self.assertEqual([i['topic_id'] for p in self.portal.payloads for i in p['items']], ['5000000401'])
        self.assertEqual(bridge.state['cutoffs'][OPERATOR], '2026-12-07T01:00:00+00:00')        # 06:00 Алматы
        self.portal.backfill = {}                                             # связь сняли — просьбы нет
        self.rows.insert(0, response(5000000402, '2026-11-26T10:00:00+03:00'))
        self.fingerprint = counts(32, 25)
        bridge.cycle()
        self.assertEqual(self.portal.payloads[-1]['items'], [])               # старше отсечки — обычный опрос не берёт

    def at(self, *moment):
        """Часы моста стоят на заданной минуте по Алматы."""
        stamp = datetime(*moment, tzinfo=ALMATY).timestamp()
        self.clock = lambda: stamp

    def by_vacancy(self, listing):
        """Выдача «Откликов» своя у каждой вакансии (listing: id → отклики); папки этапов пусты."""
        self.http.routes['/shards/employer/vacancyresponses/candidates_list'] = lambda params: (
            page(*listing.get(params['vacancyId'], [])) if params['page'] == 0 and not params.get('collection') else page())

    def catalog(self, *rows, open_total='8'):
        self.http.routes['/employer/vacancies'] = lambda params: FakeResponse(
            200, grouped_vacancies_page(list(rows), open_total=open_total), url='https://almaty.hh.kz/employer/vacancies')

    def test_vacancy_published_while_the_bridge_lay_keeps_its_responses(self):
        """Разбор 04.12: окно первого взгляда считалось от «сейчас», и вакансия, опубликованная, пока мост лежал (вход
        потерян на ночь), теряла всё, кроме последних 6 часов, — регресс против 1.7.0. Окно — от конца последнего
        полного прохода по кабинету: отклики простоя доходят все; перенесённая вакансия — в памяти моста."""
        fresh_id = '139990001'
        operator, marketer, fresh = (vacancy_row(OPERATOR, 'Оператор call-центра'), vacancy_row(MARKETER, 'Младший маркетолог'),
                                     vacancy_row(fresh_id, 'Новая вакансия'))
        listing = {OPERATOR: [], fresh_id: []}
        self.by_vacancy(listing)
        self.catalog(operator, marketer, open_total='2')
        self.at(2026, 12, 5, 19, 0)
        bridge = self.bridge()
        bridge.cycle()
        self.assertEqual(bridge.state['read_ok_at'], '2026-12-05T14:00:00+00:00')          # 19:00 Алматы
        # Вход потерян в 20:00 и вернулся (новый процесс с новой сессией) в 10:00; вакансию опубликовали в 21:00.
        self.at(2026, 12, 5, 20, 0)
        self.http.routes['/employer/vacancies'] = FakeResponse(200, '<html/>', url='https://almaty.hh.kz/account/login')
        bridge.catalog_at = None
        bridge.cycle()
        self.assertEqual(self.portal.payloads[-1]['session'], 'login_required')
        listing[fresh_id] = [response_to(fresh_id, 7100000000 + n, at) for n, at in (
            (5, '2026-12-06T07:30:00+03:00'), (4, '2026-12-06T04:00:00+03:00'), (3, '2026-12-06T00:00:00+03:00'),
            (2, '2026-12-05T21:00:00+03:00'), (1, '2026-12-05T19:30:00+03:00'))]          # 21:30 … 09:30 Алматы
        self.catalog(operator, marketer, fresh, open_total='3')
        self.at(2026, 12, 6, 10, 0)
        restarted = self.bridge()
        restarted.cycle()
        self.assertEqual([i['topic_id'] for i in self.portal.payloads[-1]['items']],
                         ['7100000005', '7100000004', '7100000003', '7100000002', '7100000001'])
        self.assertEqual(restarted.state['cutoffs'][fresh_id], '2026-12-05T08:00:00+00:00')   # 19:00 − 6 ч
        self.assertIn(fresh_id, restarted.state['carried'])

    def test_after_hidden_vacancies_the_window_is_from_now_even_across_restart(self):
        """Выход из беды «учётке не видно вакансий»: становятся видны и чужие вакансии — окно ещё не переносившихся от
        «сейчас», хотя последний полный проход был до беды. Отметка о беде переживает перезапуск моста."""
        foreign_id = '139961917'
        listing = {OPERATOR: [], foreign_id: [response_to(foreign_id, 7200000000 + n, at) for n, at in (
            (3, '2026-12-06T03:00:00+03:00'), (2, '2026-12-06T00:00:00+03:00'), (1, '2026-12-05T18:00:00+03:00'))]}
        self.by_vacancy(listing)
        operator = vacancy_row(OPERATOR, 'Оператор call-центра')
        self.catalog(operator, open_total='1')
        self.at(2026, 12, 5, 19, 0)
        bridge = self.bridge()
        bridge.cycle()
        self.at(2026, 12, 5, 20, 0)
        self.catalog()                                                          # учётке не видно ни одной из 8
        bridge.catalog_at = None
        bridge.cycle()
        self.assertEqual(self.portal.payloads[-1]['session'], 'no_access')
        self.assertEqual(bridge.state['no_access_at'], '2026-12-05T15:00:00+00:00')
        self.at(2026, 12, 6, 10, 0)
        self.catalog(operator, vacancy_row(foreign_id, 'Старший системный администратор'))
        restarted = self.bridge()
        restarted.cycle()
        # 05:00 Алматы — да; 02:00 и 20:00 накануне — нет (окно от последнего прохода до беды взяло бы все три).
        self.assertEqual([i['topic_id'] for i in self.portal.payloads[-1]['items']], ['7200000003'])
        self.assertEqual(restarted.state['cutoffs'][foreign_id], '2026-12-05T23:00:00+00:00')        # 10:00 − 6 ч Алматы
        self.assertNotIn('no_access_at', restarted.state)

    def test_carried_vacancy_known_from_portal_and_bridge_memory(self):
        """Разбор 04.12: «переносил ли мост отклики вакансии» угадывалось по выдаче, а отклонённые на hh отклики мост не
        читает — знакомая вакансия, чьи отклики рекрутер отклонил, сочлась бы чужой и потеряла бы пропущенное. Портал
        (с 1.8.0) называет вакансии, чьи отклики получал; мост помнит перенесённые сам."""
        self.at(2026, 11, 27, 12, 0)
        self.rows[:] = [response(5000000301, '2026-11-25T10:00:00+03:00')]       # двое суток назад, номера отданных в выдаче нет
        self.portal.carried = [OPERATOR]
        bridge = self.bridge()
        bridge.cycle()
        self.assertEqual([i['topic_id'] for p in self.portal.payloads for i in p['items']], ['5000000301'])
        self.assertEqual(bridge.state['carried'], [OPERATOR])
        # Прежний портал (поля нет) — помнит сам мост: вакансия пропала из списка и вернулась.
        self.portal.carried = None
        self.catalog(vacancy_row(MARKETER, 'Младший маркетолог'))
        bridge.catalog_at = None
        bridge.cycle()
        self.at(2026, 11, 28, 12, 0)
        self.rows[:] = [response(5000000302, '2026-11-26T10:00:00+03:00')]
        self.http.routes['/employer/vacancies'] = lambda params: FakeResponse(200, vacancies_page(),
                                                                              url='https://almaty.hh.kz/employer/vacancies')
        restarted = self.bridge()
        restarted.cycle()
        self.assertEqual([i['topic_id'] for i in self.portal.payloads[-1]['items']], ['5000000302'])

    def test_unreadable_counts_bring_the_vacancy_list_now(self):
        """Счётчики вакансии не отдались (так hh отвечает, когда доступ сняли: counts: null) — следующий такт начинается с
        нового списка вакансий, а не через час: снятый доступ ко всем — no_access сразу, а не час «ошибки hh»."""
        bridge = self.bridge()
        bridge.cycle()
        self.http.routes['/shards/employer/candidates/counts'] = lambda params: {'counts': None}
        bridge.cycle()
        self.assertEqual(self.portal.payloads[-1]['session'], 'error')
        self.assertIsNone(bridge.catalog_at)
        self.catalog()
        bridge.cycle()
        self.assertEqual(self.portal.payloads[-1]['session'], 'no_access')

    def test_check_reports_missing_access_but_passes_the_install(self):
        """Проверка выкладки: вход и подпись в порядке, а вакансий не видно — громкая строка, но установка проходит
        (прежний мост в том же положении видит тот же ноль; доступ даёт человек в кабинете hh). Незнакомый вид
        страницы — провал проверки."""
        self.http.routes['/employer/vacancies'] = lambda params: FakeResponse(200, grouped_vacancies_page(),
                                                                              url='https://almaty.hh.kz/employer/vacancies')
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(hh_bridge.check(self.bridge()), 0)
        self.assertIn('ВАКАНСИЙ НЕ ВИДНО', out.getvalue())
        self.assertEqual(self.portal.payloads[-1]['session'], 'no_access')
        self.http.routes['/employer/vacancies'] = lambda params: FakeResponse(
            200, grouped_vacancies_page(groups='все'), url='https://almaty.hh.kz/employer/vacancies')
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(hh_bridge.check(self.bridge()), 1)
        self.assertIn('НЕ читается', out.getvalue())

    def test_daily_request_cap(self):
        """Предохранитель от ошибки в коде: за сутки (Алматы) не больше DAILY_REQUEST_CAP запросов к hh."""
        now = [1795400000.0]
        site = hh_bridge.Site(self.config, http=self.http, sleep=lambda _s: None, clock=lambda: now[0])
        site.counts(OPERATOR)
        site.requests_today = hh_bridge.DAILY_REQUEST_CAP
        calls = len(self.http.calls)
        with self.assertRaises(hh_bridge.SiteTrouble) as caught:
            site.counts(OPERATOR)
        self.assertIn('суточный предел', str(caught.exception))
        self.assertEqual(len(self.http.calls), calls)                       # запрос не ушёл
        now[0] += 86400                                                     # новые сутки — снова можно
        site.counts(OPERATOR)
        self.assertEqual(site.requests_today, 1)

    def test_refreshed_cookies_are_written_back(self):
        self.http.routes['/shards/employer/candidates/counts'] = lambda params: FakeResponse(
            200, self.fingerprint, set_cookies={'__ddg9_': 'fresh'})
        bridge = self.bridge()
        bridge.cycle()
        with open(self.session_file, encoding='utf-8') as handle:
            saved = json.load(handle)
        names = {cookie['name']: cookie for cookie in saved['cookies']}
        self.assertEqual(names['__ddg9_']['value'], 'fresh')
        self.assertEqual(names['hhtoken']['value'], 'secret')
        self.assertTrue(names['hhtoken']['httpOnly'])
        self.assertEqual(saved['user_agent'], 'Mozilla/5.0 (Windows NT 10.0) Chrome/151')

    def test_unsigned_or_foreign_key_is_refused(self):
        other_private, _other_public, _kid = signing.generate()
        config = dict(self.config, private_key=other_private)
        site = hh_bridge.Site(config, http=self.http, sleep=lambda _s: None)
        stranger = hh_bridge.HhBridge(config, site=site, portal_session=self.portal)
        with self.assertRaises(RuntimeError) as caught:
            stranger.exchange()
        self.assertIn('не принял подпись', str(caught.exception))
        self.assertEqual(self.portal.payloads, [])


# ─── Поиск по базе резюме (hh/1.4.0, владелец 25.11.2026) ─────────────────────

def search_item(n, *, updated=1795550400000, status='DENIED_NO_FA', topic=None, photo=False):
    """Резюме в выдаче поиска по базе — форма как у живой страницы 25.11.2026. У закрытых имени и контактов нет; у
    доступных без списания hh отдаёт и ФИО, и телефон (проба 26.11: 3 из 20). Фото — адреса относительные, с подписью
    t/h (открываются только под сессией кабинета)."""
    free = status == 'AVAILABLE_WITHOUT_SPEND'
    photos = [{'id': 7000 + n, 'state': 'processed', 'title': None,
               'avatar': '/photo/%d.jpeg?t=1795600000&h=avAtar-%d' % (7000 + n, n),
               'preview': '/photo/%d.jpeg?t=1795600000&h=pRev_%d' % (7100 + n, n),
               'big': '/photo/%d.jpeg?t=1795600000&h=b%d' % (7200 + n, n),
               'large': '/photo/%d.jpeg?t=1795600000&h=l%d' % (7300 + n, n)}] if photo else [None]
    return {
        'photoUrls': photos, 'photoAccess': 'visible' if free else 'can_open',
        'firstName': [{'string': 'Айгерим'}] if free else None, 'lastName': [{'string': 'Стендова'}] if free else None,
        'middleName': [None] if free else None,
        'phone': [{'city': '707', 'country': '7', 'formatted': '123-45-67', 'raw': None, 'number': None}] if free else None,
        '_attributes': {'hash': '%038x' % (0xc0000 + n), 'id': str(900000000 + n), 'updated': updated,
                        'permission': 'view_without_contacts'},
        'title': [{'string': 'Оператор call-центра'}], 'age': [{'string': 20 + n}], 'gender': [{'string': 'female'}],
        'area': [{'string': 160, 'trl': 'Алматы'}], 'salary': [{'amount': 200000, 'currency': 'KZT'}],
        'totalExperience': [{'string': 38}],
        'shortExperience': [{'companyName': 'ТОО Ромашка', 'position': 'Продавец-консультант', 'startDate': '2023-09-01',
                             'endDate': '2026-10-01', 'companyId': 38931}],
        'keySkills': [{'string': 'Телефонные переговоры'}, {'string': 'Навыки продаж'}],
        'jobSearchStatus': [{'jobSearchStatus': {'name': 'active_search', 'lastChangeTime': '2026-11-05T14:09:30Z'}}],
        'lastActivityTime': '2026-11-25T09:30:00.500+03:00', 'isOnline': True,
        'resumeContactsOpening': {'throughCiv': True, 'viewStatus': status},
        'lastTopic': [topic] if topic else [], 'phonePreview': [{'city': '707', 'country': '7'}],
    }


def search_page(items, total=6472, user_type='employer'):
    state = {'userType': user_type, 'resumeSearchResult': {'resumes': items, 'stats': {'totalResults': total}}}
    return '<html><body><template id="HH-Lux-InitialState">%s</template></body></html>' % html_lib.escape(
        json.dumps(state, ensure_ascii=False))


def base_resume_page(resume_hash, opened=False, masked=False):
    """Страница резюме из базы: без открытых контактов имя, телефон и почта пустые (value: null), как на hh. masked —
    «без списания», но в этом кабинете номер не показан (живая страница 26.11): имя видно, телефон — урезанный показ
    «+7 707 123-», number и raw пустые."""
    named = opened or masked
    phone = {'city': '707', 'raw': None, 'type': 'cell', 'number': None, 'comment': None, 'country': '7', 'verified': True,
             'formatted': '+7 707 123-45-67', 'needVerification': None, 'canVerify': False}
    if masked:
        phone = dict(phone, formatted='+7 707 123-')
    state = {'resume': {
        'hash': resume_hash, 'title': wrapped('Оператор call-центра'), 'age': 26,
        'language': wrapped([{'title': 'Казахский', 'degree': 'b2'}], 'list'),
        'openedContacts': opened, 'permission': 'view' if named else 'view_without_contacts',
        'resumeContactsOpening': {'canOpenContactsThroughCIV': not named,
                                  'viewStatus': 'OPENED' if opened else 'AVAILABLE_WITHOUT_SPEND' if masked else 'DENIED_NO_FA'},
        'firstName': wrapped('Анна' if named else None, 'field'), 'lastName': wrapped('Иванова' if named else None, 'field'),
        'middleName': wrapped(None, 'field'),
        'phone': wrapped([phone] if named else None, 'field'),
        'email': wrapped('anna@example.kz' if named else None, 'field'),
        'birthday': wrapped('1999-12-17', 'field'),
    }}
    return '<html><body><template id="HH-Lux-InitialState">%s</template></body></html>' % html_lib.escape(
        json.dumps(state, ensure_ascii=False))


class HhBaseBridgeTests(unittest.TestCase):
    """Задания поиска по базе: поиск страницами с паузой человека, резюме, контакты только после «Взять в работу» и
    только уже открытые; беда со входом — hh не трогается; портал без заданий — мост их не долбит."""

    calls = HhBridgeTests.calls

    def setUp(self):
        HhBridgeTests.setUp(self)
        self.config['tasks'] = True
        self.pages = {0: [search_item(n) for n in range(20)], 1: [search_item(20 + n) for n in range(20)],
                      2: [search_item(40 + n, updated=1700000000000) for n in range(20)]}
        self.opened = set()
        self.http.routes['/search/resume'] = lambda params: FakeResponse(
            200, search_page(self.pages.get(int(params.get('page', 0)), [])))
        self.http.routes['/resume/*'] = lambda path, params: FakeResponse(
            200, base_resume_page(path.rsplit('/', 1)[1], opened=path.rsplit('/', 1)[1] in self.opened))
        self.portal.tasks = []
        self.portal.task_payloads = []
        self.portal.tasks_handler = self._tasks

    def _tasks(self, payload):
        self.portal.task_payloads.append(payload)
        tasks = self.portal.tasks if payload.get('take') is not False else []
        self.portal.tasks = []
        return {'accepted': [item.get('id') for item in payload.get('done') or []], 'tasks': tasks, 'wait_sec': 20}

    bridge = HhBridgeTests.bridge

    def test_parsing_search_and_resume_pages(self):
        found = hh_bridge.found_from_search(search_item(1, status='AVAILABLE_WITHOUT_SPEND', topic={
            'vacancyId': 138923446, 'topicId': 5000000777, 'initialTopicType': 'INVITATION_BY_EMPLOYER',
            'creationTime': '2026-11-25T09:40:00.100+03:00'}))
        self.assertEqual(found, {
            'hash': '%038x' % 0xc0001, 'resume_id': '900000001', 'title': 'Оператор call-центра', 'age': 21,
            'gender': 'female', 'area': 'Алматы', 'salary': {'amount': 200000, 'currency': 'KZT'}, 'experience_months': 38,
            'experience': [{'company': 'ТОО Ромашка', 'position': 'Продавец-консультант', 'start': '2023-09-01', 'end': '2026-10-01'}],
            'skills': ['Телефонные переговоры', 'Навыки продаж'], 'job_status': 'active_search', 'online': True,
            'last_activity_at': '2026-11-25T09:30:00.500+03:00', 'updated_at': '2026-11-24T20:00:00+00:00', 'access': 'free',
            'topic': {'vacancy_id': '138923446', 'topic_id': '5000000777', 'type': 'INVITATION_BY_EMPLOYER',
                      'at': '2026-11-25T09:40:00.100+03:00'},
            # Имя — раз hh его показал (контакты без списания); телефона в краткой карточке для портала нет.
            'name': {'last_name': 'Стендова', 'first_name': 'Айгерим', 'middle_name': None},
            'photo_path': None})                                     # фото нет; путь — только мосту, порталу не уходит
        self.assertEqual(hh_bridge.found_from_search(search_item(5, photo=True))['photo_path'],
                         '/photo/7105.jpeg?t=1795600000&h=pRev_5')
        self.assertIsNone(hh_bridge.photo_path([{'preview': 'https://evil.example/photo/1.jpeg', 'avatar': '/photo/../x'}]))
        self.assertIsNone(hh_bridge.found_from_search(search_item(2))['name'])       # закрытые — имени нет
        self.assertIsNone(hh_bridge.found_from_search({'_attributes': {'hash': 'чужой'}}))
        items, total = hh_bridge.search_from_state(hh_bridge.initial_state(search_page([search_item(2), {'x': 1}])))
        self.assertEqual((len(items), total, items[0]['access']), (1, 6472, 'closed'))
        with self.assertRaises(hh_bridge.SiteTrouble) as caught:
            hh_bridge.search_from_state(hh_bridge.initial_state(search_page([], user_type='anonymous')))
        self.assertEqual(caught.exception.kind, 'login_required')
        closed = hh_bridge.initial_state(base_resume_page('d' * 38))
        self.assertIsNone(hh_bridge.contacts_from_state(closed))
        self.assertEqual(hh_bridge.access_from_state(closed), 'closed')
        opened = hh_bridge.initial_state(base_resume_page('d' * 38, opened=True))
        self.assertEqual(hh_bridge.contacts_from_state(opened), {'last_name': 'Иванова', 'first_name': 'Анна',
                                                                 'middle_name': None, 'phones': ['+7 707 123-45-67'],
                                                                 'email': 'anna@example.kz', 'phones_hidden': False})
        self.assertEqual(hh_bridge.access_from_state(opened), 'opened')

    def test_masked_phone_is_never_a_number(self):
        """Живой случай 26.11: у «без списания» hh показывает в этом кабинете урезанный номер «+7 776 622-» (код страны,
        код оператора и три цифры), number и raw пусты. Мост hh/1.4.1 склеивал из этого «+7 776 7776622» — в карточки
        ушли чужие номера, рекрутеры видели на hh один номер, а в карточке другой. Урезанный показ — не номер: телефона
        нет, phones_hidden — и рекрутер вставит номер с hh сам. Полный — в formatted/raw или местная часть в number."""
        phone, masked = hh_bridge.phone_text, hh_bridge.phone_masked
        for shown in ('+7 776 622-', '+7 776 622…', '+7 (776) 622-**-**', '+7 776 622 XX XX', '776622'):
            item = {'country': '7', 'city': '776', 'formatted': shown, 'number': None, 'raw': None}
            self.assertIsNone(phone(item), shown)
            self.assertTrue(masked(item), shown)
        self.assertEqual(phone({'country': '7', 'city': '701', 'number': '1234567', 'formatted': '+7 701 123-'}), '+77011234567')
        self.assertEqual(phone({'formatted': '+7 (701) 555-00-01', 'raw': '7701555'}), '+7 (701) 555-00-01')
        self.assertEqual(phone({'raw': '77015550001'}), '77015550001')
        self.assertFalse(masked({'formatted': '+7 (701) 555-00-01'}))
        for bad in ({'country': '7', 'city': None, 'formatted': None}, {'formatted': '12-34'}, None, 'строка',
                    {'country': True, 'city': '707', 'number': '123'}):
            self.assertIsNone(phone(bad), bad)
        page = hh_bridge.initial_state(base_resume_page('e' * 38, masked=True))
        contacts = hh_bridge.contacts_from_state(page)
        self.assertEqual((contacts['first_name'], contacts['phones'], contacts['phones_hidden']), ('Анна', [], True))
        self.assertEqual(hh_bridge.access_from_state(page), 'free')
        # Выдача откликов: урезанного номера там не бывает, но и он не превратится в чужой.
        self.assertIsNone(hh_bridge.items_from_page(page_of_responses_with_phone('+7 776 622-'), {'id': OPERATOR})[0]['phone'])

    def test_tasks_search_resume_and_contacts(self):
        bridge = self.bridge()
        taken, viewed = '%038x' % 0xc0001, '%038x' % 0xc0002
        self.opened.add(taken)
        self.portal.tasks = [
            {'id': '1', 'kind': 'search', 'vacancy_id': OPERATOR, 'pages': 9,
             'params': {'text': 'оператор', 'area': '160', 'search_period': '3', 'order_by': 'publication_time',
                        'hhtmFrom': 'чужое', 'page': 7}, 'stop_before': '2026-11-24T00:00:00+05:00'},
            {'id': '2', 'kind': 'resume', 'hash': taken, 'reason': 'contacts'},
            {'id': '3', 'kind': 'resume', 'hash': viewed, 'reason': 'view'},
            {'id': '4', 'kind': 'resume', 'hash': '../../account', 'reason': 'view'},
        ]
        self.assertEqual(bridge.tasks_round(0), 4)
        searches = self.calls('/search/resume')
        # Третья страница — старше прошлого поиска: дальше не листаем; чужие параметры не уходят на hh.
        self.assertEqual([params.get('page') for params in searches], [None, 1, 2])
        self.assertEqual(searches[0], {'text': 'оператор', 'area': '160', 'search_period': '3', 'order_by': 'publication_time'})
        done = {item['id']: item for payload in self.portal.task_payloads for item in payload['done']}
        self.assertEqual((done['1']['ok'], done['1']['total'], done['1']['pages'], len(done['1']['items'])), (True, 6472, 3, 60))
        self.assertEqual(done['2']['contacts']['phones'], ['+7 707 123-45-67'])
        self.assertEqual((done['2']['access'], done['2']['reason']), ('opened', 'contacts'))
        self.assertEqual(done['2']['name'], {'last_name': 'Иванова', 'first_name': 'Анна', 'middle_name': None})
        self.assertNotIn('contacts', done['3'])                      # при просмотре контакты не берутся
        self.assertNotIn('name', done['3'])                          # контакты закрыты — hh имени не показал
        self.assertEqual(done['3']['resume']['languages'], [{'title': 'Казахский', 'degree': 'b2'}])
        self.assertEqual((done['4']['ok'], done['4']['error']), (False, 'неверный хеш резюме'))
        resumes = [path for path, _params in self.http.calls if path.startswith('/resume/')]
        self.assertEqual(resumes, ['/resume/' + taken, '/resume/' + viewed])
        self.assertEqual(self.portal.task_payloads[0]['done'], [])       # первым заходом — просто ждать заданий
        self.assertEqual(self.portal.task_payloads[0]['wait'], 0)

    def test_search_filters_go_to_hh_like_the_search_page(self):
        """Фильтры поиска (hh/1.7.0, владелец 02.12.2026: «поиск по фильтрам как в их поиске»): несколько значений одного
        фильтра уходят на hh повтором параметра — как у самой страницы поиска hh («Тип занятости 2»); не код hh и список у
        параметра, который не бывает списком, на hh не уходят. Портал шлёт списки только мосту от 1.7.0."""
        import requests
        from hiring import hh_base
        self.assertTrue(hh_base.bridge_multi(hh_bridge.VERSION))                  # 1.7.0 и новее
        self.assertFalse(hh_base.bridge_multi('hh/1.6.0/3.12.14'))
        bridge = self.bridge()
        self.portal.tasks = [{'id': '1', 'kind': 'search', 'vacancy_id': OPERATOR, 'pages': 1, 'params': {
            'text': 'оператор', 'area': '160', 'order_by': ['relevance'], 'job_search_status': ['active_search'],
            'employment_form': ['FULL', 'PART_TIME'], 'work_format': ['ON_SITE'],
            'experience': ['noExperience', 'between1And3', 'between3And6'], 'salary_to': '500000', 'age_from': '16',
            'age_to': '26', 'label': ['only_with_age', 'only_with_gender', '../account', 5, None, True]}}]
        self.assertEqual(bridge.tasks_round(0), 1)
        raw = [params for path, params in self.http.raw if path == '/search/resume']
        self.assertEqual(raw, [[
            ('text', 'оператор'), ('area', '160'), ('job_search_status', 'active_search'), ('age_from', '16'),
            ('age_to', '26'), ('salary_to', '500000'), ('employment_form', 'FULL'), ('employment_form', 'PART_TIME'),
            ('work_format', 'ON_SITE'), ('experience', 'noExperience'), ('experience', 'between1And3'),
            ('experience', 'between3And6'), ('label', 'only_with_age'), ('label', 'only_with_gender')]])
        url = requests.Request('GET', 'https://almaty.hh.kz/search/resume', params=raw[0]).prepare().url
        self.assertIn('employment_form=FULL&employment_form=PART_TIME', url)
        self.assertIn('label=only_with_age&label=only_with_gender', url)
        self.assertNotIn('%5B', url)                                  # ни одного «[» — список не ушёл строкой
        done = next(item for payload in self.portal.task_payloads for item in payload['done'] if item['id'] == '1')
        self.assertIs(done['ok'], True)

    def test_search_brings_photos_once_and_only_to_a_portal_that_takes_them(self):
        """Фото кандидата (владелец 26.11.2026: «чтобы подтянулась и аватарка»): превью из выдачи мост скачивает сразу за
        страницей и отдаёт порталу байтами; адрес картинки порталу не уходит. Прежний портал (без photos в задании) — ни
        одной картинки; уже отданное фото повторно не качается; hh ответил не картинкой — просто без фото."""
        import base64
        jpeg = b'\xff\xd8\xff\xe0' + b'\x10' * 64
        self.pages = {0: [search_item(n, photo=n % 2 == 0) for n in range(20)]}
        self.http.routes['/photo/*'] = lambda path, params: FakeResponse(200, jpeg, headers={'Content-Type': 'image/jpeg'})
        bridge = self.bridge()
        task = {'kind': 'search', 'vacancy_id': OPERATOR, 'pages': 1, 'params': {'text': 'оператор'}}

        def photo_calls():
            return [path for path, _params in self.http.calls if path.startswith('/photo/')]

        def done(task_id):
            return next(item for payload in self.portal.task_payloads for item in payload['done'] if item['id'] == task_id)

        self.portal.tasks = [dict(task, id='1')]
        bridge.tasks_round(0)
        self.assertEqual(photo_calls(), [])
        self.assertFalse(any('photo' in item or 'photo_path' in item for item in done('1')['items']))
        self.portal.tasks = [dict(task, id='2', photos=True)]
        bridge.tasks_round(0)
        self.assertEqual(len(photo_calls()), 10)
        self.assertTrue(all(path.startswith('/photo/71') for path in photo_calls()))          # превью, не 40-пиксельный avatar
        items = done('2')['items']
        with_photo = [item for item in items if 'photo' in item]
        self.assertEqual(len(with_photo), 10)
        self.assertEqual(with_photo[0]['photo'], {'type': 'image/jpeg', 'data': base64.b64encode(jpeg).decode('ascii')})
        self.assertFalse(any('photo_path' in item for item in items))
        # Тот же поиск ещё раз — картинки уже отданы порталу.
        self.portal.tasks = [dict(task, id='3', photos=True)]
        bridge.tasks_round(0)
        self.assertEqual(len(photo_calls()), 10)
        self.assertFalse(any('photo' in item for item in done('3')['items']))
        # Новые резюме, а hh вместо картинки отдал страницу — без фото, мост живёт как жил.
        self.pages = {0: [search_item(100 + n, photo=True) for n in range(3)]}
        self.http.routes['/photo/*'] = lambda path, params: FakeResponse(403, 'нельзя', headers={'Content-Type': 'text/html'})
        self.portal.tasks = [dict(task, id='4', photos=True)]
        bridge.tasks_round(0)
        self.assertEqual(done('4')['ok'], True)
        self.assertFalse(any('photo' in item for item in done('4')['items']))
        self.assertIsNone(bridge.trouble)

    def test_view_of_open_resume_sends_name_but_no_phone(self):
        """Рекрутер открыл резюме, чьи контакты hh уже показывает: порталу уходит имя (подпись карточки), но не телефон
        и не почта — они нужны только после «Взять в работу»."""
        bridge = self.bridge()
        seen = '%038x' % 0xc0005
        self.opened.add(seen)
        self.portal.tasks = [{'id': '7', 'kind': 'resume', 'hash': seen, 'reason': 'view'}]
        self.assertEqual(bridge.tasks_round(0), 1)
        done = {item['id']: item for payload in self.portal.task_payloads for item in payload['done']}
        self.assertEqual(done['7']['name'], {'last_name': 'Иванова', 'first_name': 'Анна', 'middle_name': None})
        self.assertNotIn('contacts', done['7'])
        self.assertNotIn('123-45-67', json.dumps(done['7'], ensure_ascii=False))
        self.assertNotIn('anna@example.kz', json.dumps(done['7'], ensure_ascii=False))

    def test_tasks_run_while_vacancies_are_hidden(self):
        """Учётке не видно вакансий (no_access) — поиск по базе резюме работает: ему вакансии не нужны, а вход жив."""
        bridge = self.bridge()
        bridge.trouble = ('no_access', 'учётке не видно ни одной из 8 открытых вакансий компании')
        self.portal.tasks = [{'id': '1', 'kind': 'search', 'params': {'text': 'оператор'}, 'pages': 1}]
        bridge.tasks_round(0)
        done = self.portal.task_payloads[-1]['done']
        self.assertEqual((done[0]['id'], done[0]['ok']), ('1', True))
        self.assertEqual(len(self.calls('/search/resume')), 1)

    def test_tasks_not_run_while_login_lost_and_gone_resume(self):
        bridge = self.bridge()
        bridge.trouble = ('login_required', 'hh отправил на страницу входа')
        self.portal.tasks = [{'id': '1', 'kind': 'search', 'params': {'text': 'оператор'}, 'pages': 1}]
        bridge.tasks_round(0)
        done = self.portal.task_payloads[-1]['done']
        self.assertEqual((done[0]['ok'], done[0]['trouble']), (False, 'login_required'))
        self.assertEqual(self.calls('/search/resume'), [])
        bridge.trouble = None
        self.http.routes['/resume/*'] = lambda path, params: None            # 404 — резюме скрыто или удалено
        self.portal.tasks = [{'id': '2', 'kind': 'resume', 'hash': 'e' * 38, 'reason': 'view'}]
        bridge.tasks_round(0)
        done = self.portal.task_payloads[-1]['done']
        self.assertEqual((done[0]['ok'], done[0]['gone'], done[0]['trouble']), (False, True, 'error'))

    def test_rest_polls_tasks_and_backs_off_without_them(self):
        now = [1000.0]
        bridge = self.bridge()
        bridge.clock = lambda: now[0]
        waits = []

        def wait(seconds):
            waits.append(seconds)
            now[0] += seconds
            return False
        bridge.stop_event = SimpleNamespace(wait=wait, is_set=lambda: False)
        held = []

        def round_(hold):
            held.append(hold)
            now[0] += hold
            return 0
        bridge.tasks_round = round_
        self.assertFalse(bridge.rest(45.0))
        self.assertEqual(held, [20.0, 20.0, 5.0])                    # пауза — длинным опросом заданий
        # Портал не знает заданий (старая версия) — час их не спрашиваем, пауза как прежде.
        bridge.tasks_round = hh_bridge.HhBridge.tasks_round.__get__(bridge)
        self.portal.missing_tasks = True
        waits.clear()
        self.assertFalse(bridge.rest(700.0))
        self.assertEqual(waits, [300.0, 300.0, 100.0])
        self.assertGreater(bridge.tasks_resume_at, now[0])


if __name__ == '__main__':
    unittest.main()
