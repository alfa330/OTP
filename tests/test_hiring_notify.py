# -*- coding: utf-8 -*-
"""Отбивка о новом отклике в Telegram (задача IC-373): тексты hiring/notices.py и имя бота для ссылки — без базы.

Кому и когда она уходит — tests/test_hiring_notify_postgres.py. Люди выдуманы.
"""

import json
import os
import re

from hiring import notices, routes

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

FORM_CARD = {'id': 7, 'candidate_no': None, 'full_name': 'Алия Серикова', 'source_name': 'QR-анкета',
             'vacancy_text': 'Оператор контакт-центра', 'city': None, 'phone': '+77771234567',
             'form_answers': {'age': 17, 'languages': 'ru', 'shifts': ['morning', 'evening'], 'unfit': ['age', 'no_kk']}}
HH_CARD = {'id': 8, 'candidate_no': None, 'full_name': 'Ерлан <Тест> & Ко', 'source_name': 'HeadHunter',
           'vacancy_name': 'Оператор колл-центра', 'vacancy_text': 'Оператор (hh)', 'city': 'Алматы',
           'phone': '+77015550000', 'form_answers': None}


def test_age_takes_the_right_word():
    words = {age: notices.form_answers_line({'age': age}) for age in (1, 2, 5, 11, 14, 17, 18, 21, 22, 25, 101, 111)}
    assert words == {1: '1 год', 2: '2 года', 5: '5 лет', 11: '11 лет', 14: '14 лет', 17: '17 лет', 18: '18 лет',
                     21: '21 год', 22: '22 года', 25: '25 лет', 101: '101 год', 111: '111 лет'}


def test_answers_line_reads_like_the_card():
    answers = {'age': 19, 'languages': 'both', 'shifts': ['morning', 'night'], 'unfit': []}
    assert notices.form_answers_line(answers) == '19 лет · казахский и русский · утро, ночь'
    assert notices.form_answers_line({'age': 30, 'languages': 'kk', 'shifts': ['any']}) == '30 лет · только казахский · в любое время'
    # Мусор в ответах (код, которого нет, возраст строкой) молча пропускается — карточка его тоже не рисует.
    assert notices.form_answers_line({'age': '19', 'languages': 'de', 'shifts': ['siesta']}) == ''
    assert notices.form_answers_line(None) == '' and notices.form_unfit_line(None) == ''
    assert notices.form_unfit_line({'unfit': ['age', 'no_ru', 'nope']}) == 'не подходит: младше 18, нет русского'


def test_form_card_is_a_new_application_with_answers_and_no_phone():
    text = notices.new_response_html(FORM_CARD)
    assert text.split('\n') == [
        '🆕 <b>Новая анкета</b> · QR-анкета',
        '<b>Алия Серикова</b>',
        '17 лет · только русский · утро, вечер',
        '⚠️ Не подходит: младше 18, нет казахского',
    ]
    assert '777' not in text and '+7' not in text


def test_remote_recruiter_gets_no_age_but_keeps_the_unfit_mark():
    """Удалённому рекрутеру возраст из анкеты в пуле не положен (routes.public_card), пометка «младше 18» — да."""
    text = notices.new_response_html(FORM_CARD, show_age=False)
    assert '17' not in text and 'лет' not in text
    assert 'только русский · утро, вечер' in text and 'младше 18' in text


def test_other_sources_are_a_new_response_with_vacancy_and_city_escaped():
    text = notices.new_response_html(HH_CARD)
    assert text.split('\n') == [
        '🆕 <b>Новый отклик</b> · HeadHunter',
        '<b>Ерлан &lt;Тест&gt; &amp; Ко</b>',
        'Оператор колл-центра · Алматы',
    ]
    bare = notices.new_response_html({'id': 9, 'full_name': '', 'source_name': None})
    assert bare == '🆕 <b>Новый отклик</b>\n<b>Без имени</b>'


def test_digest_counts_by_source_and_links_to_the_board():
    text = notices.news_digest_html([('HeadHunter', 9), ('QR-анкета', 3), (None, 1)])
    assert text.split('\n') == ['🆕 <b>Новых откликов: 13</b>', 'HeadHunter — 9', 'QR-анкета — 3', 'Без источника — 1']
    link = notices.board_link('https://portal.test/')
    assert link == 'https://portal.test/?view=hiring'
    assert notices.board_markup(link) == {'inline_keyboard': [[{'text': 'Открыть воронку', 'url': link}]]}
    assert notices.board_link('') is None and notices.board_markup(None) is None


def _js_object(source, name):
    """Объект-словарь «export const NAME = { key: 'value', … };» из hiringMeta.js."""
    match = re.search(r'export const %s = (\{[^}]*\});' % name, source)
    assert match, name
    return json.loads(re.sub(r"(\w+):\s*'([^']*)'", r'"\1": "\2"', match.group(1)))


def test_answer_words_are_the_same_as_in_the_card():
    """Подписи ответов анкеты в отбивке — те же, что в карточке кандидата (hiringMeta.js): одно слово в двух местах."""
    with open(os.path.join(ROOT, 'src', 'components', 'hiring', 'hiringMeta.js'), encoding='utf-8') as handle:
        source = handle.read()
    assert _js_object(source, 'FORM_LANGUAGE_LABELS') == notices.FORM_LANGUAGE_LABELS
    assert _js_object(source, 'FORM_SHIFT_LABELS') == notices.FORM_SHIFT_LABELS
    assert _js_object(source, 'FORM_UNFIT_LABELS') == notices.FORM_UNFIT_LABELS


def test_bot_name_is_asked_once_and_retried_only_after_a_pause(monkeypatch):
    calls = []
    clock = {'now': 1000.0}
    monkeypatch.setattr(routes.time, 'time', lambda: clock['now'])

    def fetch():
        calls.append(clock['now'])
        if len(calls) == 1:
            raise RuntimeError('Telegram недоступен')
        return '@icore_test_bot'

    name = routes.BotName(fetch)
    assert name.get() is None and len(calls) == 1          # сбой — без имени, экран не падает
    clock['now'] += 60
    assert name.get() is None and len(calls) == 1          # не дёргаем Telegram на каждом открытии
    clock['now'] += routes.BotName.RETRY_SECONDS
    assert name.get() == 'icore_test_bot' and len(calls) == 2   # «@» отрезан: ссылка — t.me/<имя>
    clock['now'] += 10 * routes.BotName.RETRY_SECONDS
    assert name.get() == 'icore_test_bot' and len(calls) == 2   # узнали — больше не спрашиваем


def test_bot_name_from_env_needs_a_token(monkeypatch):
    monkeypatch.delenv('BOT_TOKEN', raising=False)
    assert routes.bot_username_from_env() is None


def _source(*parts):
    with open(os.path.join(ROOT, *parts), encoding='utf-8') as handle:
        return handle.read()


def test_interface_button_panel_and_qr_downloads():
    """Шапка раздела: кнопка «Уведомлений» — тем, кто видит пул (как и ручка /notify), нажата — вкладки не выбраны и на
    их месте панель; панель читает и меняет настройку одной ручкой; QR анкеты — четыре картинки и скачивание с именем."""
    view = _source('src', 'components', 'hiring', 'HiringView.jsx')
    assert 'const canNotify = Boolean(caps.pool);' in view
    assert 'const active = showNotify ? null : (tabs.includes(tab) ? tab : tabs[0]);' in view
    assert 'aria-pressed={showNotify} data-hiring-notify-button' in view
    assert '{showNotify && <NotifyPanel api={api} toast={toast} boot={boot} />}' in view
    assert "{canNotify && notifyButton('grid sm:hidden')}" in view and "{canNotify && notifyButton('hidden sm:grid')}" in view
    panel = _source('src', 'components', 'hiring', 'NotifyPanel.jsx')
    assert "api.get('/notify')" in panel
    assert "api.put('/notify', { source_id: source.id, enabled })" in panel
    assert 'notifySourceChoices(boot?.dictionaries?.sources)' in panel
    for name in ('anketa-card-ru', 'anketa-card-kk', 'anketa-qr-ru', 'anketa-qr-kk'):
        assert "from './qr/%s.png';" % name in panel
        assert os.path.getsize(os.path.join(ROOT, 'src', 'components', 'hiring', 'qr', name + '.png')) < 120 * 1024
    assert '<a href={src} download={file}' in panel
    assert 'window.open' not in panel
