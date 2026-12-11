# -*- coding: utf-8 -*-
"""Анкета кандидата по QR (задача IC-373): правила без базы — поля, пометка «не подходит», задача на вычисление,
отпечатки, и что страница (src/job/jobForm.js), интерфейс воронки и монолит подключены к тем же правилам.

Приём на настоящем Postgres — tests/test_hiring_apply_postgres.py."""

import hashlib
import re
import time
from pathlib import Path

import pytest

from hiring import apply, rules

ROOT = Path(__file__).resolve().parents[1]
KEYS = apply.Keys('s' * 40)
GOOD = {'name': 'Алия', 'phone': '+7 777 123 45 67', 'age': '19', 'languages': 'both', 'shifts': ['evening', 'morning'],
        'consent': True}


def solve(challenge):
    for number in range(challenge['maxnumber'] + 1):
        if hashlib.sha256((challenge['salt'] + str(number)).encode()).hexdigest() == challenge['challenge']:
            return dict(challenge, number=number)
    raise AssertionError('решение не найдено')


def issued(seconds_ago, maxnumber=2000, keys=KEYS):
    return solve(apply.issue_challenge(keys, now=time.time() - seconds_ago, maxnumber=maxnumber))


# ─── Поля ─────────────────────────────────────────────────────────────────────

def test_good_form_is_cleaned():
    form, errors = apply.clean_form(dict(GOOD, name='  Алия   Серикова '))
    assert errors == {}
    assert form == {'name': 'Алия Серикова', 'phone': '+77771234567', 'age': 19, 'languages': 'both',
                    'shifts': ['morning', 'evening'], 'consent': True}


@pytest.mark.parametrize('name', ['Алия', 'Айгерім', 'Әсем Қайратқызы', 'Анна-Мария', "O'Neil", 'А. Серикова', 'Жан.',
                                  'Ұлжан', 'Nurlan'])
def test_names_in_letters_pass(name):
    assert apply.clean_name(name) == name


@pytest.mark.parametrize('name', ['', 'А', '12', 'Алия1', 'http://spam.kz', 'Алия@mail', 'Алия <b>', '—', 'Ⅻ', 'x²',
                                  'А' * 61, '..', 'Алия!!', '​Алия', 123, None])
def test_names_with_anything_but_letters_fail(name):
    assert apply.clean_name(name) is None


@pytest.mark.parametrize('raw, phone', [('+7 777 123 45 67', '+77771234567'), ('87771234567', '+77771234567'),
                                        ('7771234567', '+77771234567'), ('+7 (705) 555-22-33', '+77055552233')])
def test_kazakhstan_numbers_pass(raw, phone):
    assert apply.normalize_phone(raw) == phone


@pytest.mark.parametrize('raw', ['+7 916 123 45 67', '89161234567', '777123456', '+1 777 123 45 67 8', '', 'телефон'])
def test_foreign_and_short_numbers_fail(raw):
    assert apply.normalize_phone(raw) is None


def test_each_field_reports_its_own_error():
    form, errors = apply.clean_form({'name': '1', 'phone': '123', 'age': 'девятнадцать', 'languages': 'en',
                                     'shifts': ['morning', 'lunch'], 'consent': 'yes'})
    assert form == {}
    assert errors == {'name': apply.ERRORS['name'], 'phone': apply.ERRORS['phone'], 'age': apply.ERRORS['age'],
                      'languages': apply.ERRORS['languages'], 'shifts': apply.ERRORS['shifts'],
                      'consent': apply.ERRORS['consent']}
    assert apply.clean_form(dict(GOOD, age='13'))[1] == {'age': apply.ERRORS['age_range']}
    assert apply.clean_form(dict(GOOD, age=81))[1] == {'age': apply.ERRORS['age_range']}
    assert apply.clean_form(dict(GOOD, age=True))[1] == {'age': apply.ERRORS['age']}
    assert apply.clean_form(dict(GOOD, shifts=[]))[1] == {'shifts': apply.ERRORS['shifts']}
    assert apply.clean_form(dict(GOOD, shifts='morning'))[1] == {'shifts': apply.ERRORS['shifts']}
    # «В любое время» покрывает все смены: рядом с ним отдельные не хранятся (владелец 11.12.2026).
    assert apply.clean_form(dict(GOOD, shifts=['any']))[0]['shifts'] == ['any']
    assert apply.clean_form(dict(GOOD, shifts=['night', 'any', 'morning']))[0]['shifts'] == ['any']
    assert apply.clean_form(dict(GOOD, shifts=['any', 'lunch']))[1] == {'shifts': apply.ERRORS['shifts']}
    assert apply.clean_form(dict(GOOD, phone=87771234567))[1] == {'phone': apply.ERRORS['phone']}
    assert apply.clean_form(None)[0] == {}


def test_unfit_mark_is_age_under_18_and_missing_language():
    def unfit(**changes):
        return apply.unfit_reasons(apply.clean_form(dict(GOOD, **changes))[0])
    assert unfit() == []
    assert unfit(age='17') == ['age']
    assert unfit(age='18') == []
    assert unfit(languages='ru') == ['no_kk']
    assert unfit(languages='kk') == ['no_ru']
    assert unfit(age='16', languages='ru') == ['age', 'no_kk']
    answers = apply.card_answers(apply.clean_form(dict(GOOD, age='17'))[0])
    # Имя и телефон — в своих колонках карточки, в ответах их нет.
    assert answers == {'age': 17, 'languages': 'both', 'shifts': ['morning', 'evening'], 'unfit': ['age']}


# ─── Задача на вычисление ─────────────────────────────────────────────────────

def test_solved_challenge_is_accepted_once_old_enough():
    proof = issued(10)
    verdict, nonce, expires = apply.check_solution(KEYS, proof, now=time.time())
    assert verdict == 'ok' and nonce == proof['challenge']
    assert expires == int(proof['salt'].split('.')[1]) + apply.CHALLENGE_TTL


def test_too_fast_and_expired_and_from_the_future():
    assert apply.check_solution(KEYS, issued(0), now=time.time())[0] == 'too_fast'
    assert apply.check_solution(KEYS, issued(apply.CHALLENGE_TTL + 5), now=time.time())[0] == 'expired'
    assert apply.check_solution(KEYS, issued(-60), now=time.time())[0] == 'bad'


def test_forged_and_tampered_solutions_are_bad():
    proof = issued(10)
    now = time.time()
    assert apply.check_solution(KEYS, dict(proof, number=proof['number'] + 1), now=now)[0] == 'bad'
    assert apply.check_solution(KEYS, dict(proof, signature='0' * 64), now=now)[0] == 'bad'
    # Другой ключ сервера — чужая задача.
    assert apply.check_solution(apply.Keys('o' * 40), proof, now=now)[0] == 'bad'
    # Сложность и время выдачи не подменить: они в соли, а соль — в хеше под подписью.
    salt_parts = proof['salt'].split('.')
    easier = '.'.join([salt_parts[0], salt_parts[1], '1', ''])
    assert apply.check_solution(KEYS, dict(proof, salt=easier), now=now)[0] == 'bad'
    # Сдвинуть границу соли и числа нельзя: соль кончается точкой, число — только цифры.
    shifted = dict(proof, salt=proof['salt'] + str(proof['number'])[:1], number=int(str(proof['number'])[1:] or 0))
    assert apply.check_solution(KEYS, shifted, now=now)[0] == 'bad'
    for broken in (None, 'x', {}, dict(proof, number='1'), dict(proof, number=True), dict(proof, number=-1),
                   dict(proof, number=proof['maxnumber'] + 1), dict(proof, challenge=proof['challenge'].upper()),
                   dict(proof, salt=proof['salt'][:-1])):
        assert apply.check_solution(KEYS, broken, now=now)[0] == 'bad'


def test_the_same_secret_on_another_api_copy_accepts_the_challenge():
    proof = issued(10, keys=apply.Keys('s' * 40))
    assert apply.check_solution(apply.Keys('s' * 40), proof, now=time.time())[0] == 'ok'
    with pytest.raises(ValueError):
        apply.Keys('short')


def test_difficulty_grows_with_the_flow():
    base = apply.BASE_MAXNUMBER
    assert [apply.maxnumber_for(n) for n in (0, 19, 20, 59, 60, 149, 150, 10_000)] == [
        base, base, base * 2, base * 2, base * 8, base * 8, base * 32, base * 32]
    # Самая трудная задача — ещё одним блоком SHA-256 и в формате соли (до 9 цифр).
    challenge = apply.issue_challenge(KEYS, now=time.time(), maxnumber=apply.maxnumber_for(10_000))
    assert len(challenge['salt']) + len(str(challenge['maxnumber'])) <= 55
    assert re.match(r'^[0-9a-f]{24}\.\d{10}\.\d{1,9}\.$', challenge['salt'])


def test_difficulty_takes_the_stricter_of_the_flow_and_the_pressure():
    base = apply.BASE_MAXNUMBER
    assert [apply.maxnumber_for(0, n) for n in (0, 59, 60, 179, 180, 599, 600)] == [
        base, base, base * 2, base * 2, base * 8, base * 8, base * 32]
    assert apply.maxnumber_for(60, 60) == base * 8 and apply.maxnumber_for(20, 600) == base * 32


# ─── Поток запросов ───────────────────────────────────────────────────────────

class _Ticks:
    def __init__(self):
        self.now = 50.0

    def __call__(self):
        return self.now


def test_flood_guard_bucket_spends_burst_then_refills_at_its_rate():
    ticks = _Ticks()
    guard = apply.FloodGuard(get=(2, 3), post=(1, 1), clock=ticks)
    assert [guard.allow('get') for _ in range(4)] == [True, True, True, False]
    ticks.now += 0.5                       # 2 в секунду — за полсекунды один токен
    assert [guard.allow('get') for _ in range(2)] == [True, False]
    ticks.now += 100                       # долгая тишина копит не больше ёмкости
    assert [guard.allow('get') for _ in range(4)] == [True, True, True, False]
    # Вёдра раздельные: поток задач не съедает места анкетам.
    assert guard.allow('post') is True and guard.allow('post') is False


def test_flood_guard_counts_issued_challenges_for_the_last_minute():
    ticks = _Ticks()
    guard = apply.FloodGuard(clock=ticks)
    assert [guard.issued() for _ in range(3)] == [1, 2, 3]
    ticks.now += 59
    assert guard.issued() == 4
    ticks.now += 2                         # первые три старше минуты
    assert guard.issued() == 2


def test_flood_guard_database_places_are_limited_and_freed():
    guard = apply.FloodGuard(db_slots=2)
    with guard.db_slot() as first, guard.db_slot() as second:
        with guard.db_slot() as third:
            assert (first, second, third) == (True, True, False)
    with guard.db_slot() as again:
        assert again is True
    with pytest.raises(RuntimeError):      # ошибка внутри — место всё равно освобождается
        with guard.db_slot():
            raise RuntimeError('сбой базы')
    with guard.db_slot() as a, guard.db_slot() as b:
        assert (a, b) == (True, True)


def test_flood_guard_reports_rejections_once_a_minute():
    ticks = _Ticks()
    guard = apply.FloodGuard(clock=ticks)
    assert [guard.rejected('get') for _ in range(3)] == [1, 0, 0]
    assert guard.rejected('post') == 1     # у каждого вида — своя строка
    ticks.now += 60
    assert guard.rejected('get') == 3      # две отбитых без строки + эта


# ─── Отпечатки ────────────────────────────────────────────────────────────────

def test_fingerprints_hide_the_number_and_the_address():
    key = apply.phone_key(KEYS, '+77771234567')
    assert key == apply.phone_key(KEYS, '+77771234567') and len(key) == 32
    assert '7771234567' not in key and key != apply.phone_key(apply.Keys('o' * 40), '+77771234567')
    assert key != apply.phone_key(KEYS, '+77771234568')


@pytest.mark.parametrize('address', ['10.42.1.7', '172.16.0.3', '192.168.1.1', '127.0.0.1', '100.64.3.2', '::1',
                                     'fd00::1', 'fe80::1', '', None, 'проксик'])
def test_internal_addresses_give_no_client_fingerprint(address):
    # За шлюзом прода приложение видит внутренний адрес шлюза — счёт по нему стал бы общим на всех.
    assert apply.client_key(KEYS, address) is None


def test_public_addresses_and_ipv6_networks():
    assert apply.client_key(KEYS, '95.56.12.4') != apply.client_key(KEYS, '95.56.12.5')
    assert apply.client_key(KEYS, '2a02:6b8:1:2::1') == apply.client_key(KEYS, '2a02:6b8:1:2:ffff::9')
    assert apply.client_key(KEYS, '2a02:6b8:1:2::1') != apply.client_key(KEYS, '2a02:6b8:1:3::1')


# ─── Страница и интерфейс говорят то же, что сервер ───────────────────────────

def _js(path):
    return (ROOT / path).read_text(encoding='utf-8')


def test_page_options_and_errors_match_the_server():
    page = _js('src/job/jobForm.js')
    languages = page.split('export const LANGUAGES')[1].split('];')[0]
    assert re.findall(r"\{ code: '(\w+)', label: '([^']+)' \}", languages) == list(apply.LANGUAGES)
    shifts = page.split('export const SHIFTS')[1].split('];')[0]
    # time — только подпись на странице (примерное время смены), серверу не уходит.
    assert re.findall(r"\{ code: '(\w+)', label: '([^']+)', time: '[^']+' \}", shifts) == list(apply.SHIFTS)
    errors = dict(re.findall(r"^\s+(\w+): '([^']+)',$", page.split('export const ERRORS = {')[1].split('};')[0], re.M))
    assert errors == apply.ERRORS
    assert "export const HONEYPOT_FIELD = '%s';" % apply.HONEYPOT_FIELD in page
    assert 'export const ADULT_AGE = %d;' % apply.ADULT_AGE in page
    assert 'export const AGE_MIN = %d;' % apply.AGE_MIN in page and 'export const AGE_MAX = %d;' % apply.AGE_MAX in page
    assert 'export const NAME_MAX = %d;' % apply.NAME_MAX in page


def test_hiring_interface_knows_every_answer_code():
    meta = _js('src/components/hiring/hiringMeta.js')

    def labels(name):
        block = re.search(r'export const %s = \{([^}]*)\};' % name, meta).group(1)
        return set(re.findall(r'(\w+): ', block))
    assert labels('FORM_LANGUAGE_LABELS') == {code for code, _label in apply.LANGUAGES}
    assert labels('FORM_SHIFT_LABELS') == {code for code, _label in apply.SHIFTS}
    assert labels('FORM_UNFIT_LABELS') == set(apply.UNFIT_CODES)
    assert "age: 'младше %d'" % apply.ADULT_AGE in meta
    assert "form: 'анкета по QR'" in _js('src/components/hiring/SettingsTab.jsx')


def test_source_is_seeded_after_launch_and_partners_cannot_write_as_the_form():
    assert ('qr_form', 'QR-анкета', rules.SOURCE_RESPONSES, 'form') in rules.LATE_SOURCES
    assert rules.SOURCE_QR_FORM == 'qr_form' and rules.LATE_SOURCE_COLORS['qr_form'] in rules.SOURCE_COLORS
    # Внешний вход откликов пускает только источники без площадки или с вебхуком — от имени анкеты партнёр не пишет.
    service = _js('hiring/service.py')
    assert "or source.get('platform') not in (None, 'webhook')):" in service


def test_monolith_wires_the_page_the_blueprint_and_the_nightly_cleanup():
    bot = _js('bot_schedule2.py')
    assert 'app.register_blueprint(build_hiring_apply_blueprint(' in bot
    assert 'service=_HIRING[\'service\'], secret=JWT_SECRET, is_allowed_origin=_is_allowed_origin,' in bot
    # Сбой анкеты не должен оставить без мостов WhatsApp и hh, которые подключаются в том же блоке ниже.
    wiring = bot.split('build_hiring_apply_blueprint', 1)[1].split('build_hiring_wa_agent_blueprint', 1)[0]
    assert 'except Exception:' in wiring and 'анкета по QR (/api/hiring/apply) НЕ подключена' in wiring
    assert "if name == 'apply_cleanup':\n            return service.apply_cleanup()" in bot
    assert "('apply_cleanup', CronTrigger(hour=3, minute=40" in bot
    vite = _js('vite.config.mjs')
    assert "job: resolve(rootDir, 'job.html')" in vite
    assert "'./job.html'" in _js('tailwind.config.cjs')
    html = _js('job.html')
    assert 'src="/src/job/main.jsx"' in html and 'noindex' in html
    # Ни счётчиков, ни сторонних скриптов на публичной странице.
    assert 'gtag' not in html and 'googletagmanager' not in html and html.count('<script') == 1
    # Воркер портала не кладёт анкету в кэш вместо оболочки портала.
    sw = _js('public/sw.js')
    assert "if (url.pathname === SCOPE_PATH + 'job' || url.pathname === SCOPE_PATH + 'job.html') return;" in sw


def test_brand_fonts_are_shipped_with_their_license_and_renamed():
    # Брендбук iGroup (владелец 10.12.2026): заголовки — Bounded, текст — IBM Plex Sans, оба под SIL OFL 1.1. Подмножество —
    # изменённая версия: лицензия лежит рядом, а зарезервированное имя «Plex» семейству не достаётся.
    fonts = ROOT / 'src' / 'job' / 'fonts'
    license_text = (fonts / 'OFL.txt').read_text(encoding='utf-8')
    for needle in ('SIL OPEN FONT LICENSE Version 1.1', 'IBM Plex Sans', 'Reserved Font Name "Plex"', 'Bounded'):
        assert needle in license_text
    css = _js('src/job/job.css')
    for name in ('igroup-text-400.woff2', 'igroup-text-600.woff2', 'igroup-display-700.woff2'):
        assert (fonts / name).is_file() and ("url('./fonts/%s')" % name) in css
    assert css.count('font-display: swap;') == 3
    ttlib = pytest.importorskip('fontTools.ttLib')
    for name in ('igroup-text-400.woff2', 'igroup-text-600.woff2', 'igroup-display-700.woff2'):
        family = ttlib.TTFont(str(fonts / name))['name'].getDebugName(1)
        assert family in ('iGroup Text', 'iGroup Display') and 'Plex' not in family
