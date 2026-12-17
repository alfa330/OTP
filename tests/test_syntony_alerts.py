# -*- coding: utf-8 -*-
"""Отказы ИИ Syntony (IC-381) без базы: что означает текст, тема, сообщение в группу, отправка,
команды бота. Полный путь от вебхука до группы — tests/test_syntony_alerts_postgres.py.

Формулировки ИИ и водителей — из живой переписки сети 07.11–07.12.2026; номер заменён учебным,
имена выдуманы.
"""

import asyncio
import sys
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from syntony_alerts import bot, history, judge, phrases, report, rules, service, telegram, voice  # noqa: E402

N = '+7 700 555 01 01'          # номер, куда ИИ отправляет звонить
NOW = datetime(2026, 12, 15, 7, 46, tzinfo=timezone.utc)      # 12:46 по Алматы


# ── Что означает ответ ИИ ─────────────────────────────────────────────────────

@pytest.mark.parametrize('text', [
    'По данному номеру регистрация не идёт.',
    'К сожалению, по данному номеру регистрация не ведётся.',
    'По этому номеру регистрация не проводится.',
    'Регистрация по данному номеру невозможна.',
    'Регистрацию водителей и курьеров в этом чате не оформляем.',
    'Регистрацией новых водителей в этом чате я не занимаюсь — это отдельная линия.',
    'По регистрации: в этом чате мы не регистрируем — этим занимается центр регистрации.',
    'Грузовое такси мы не оформляем, ваш профиль подключу через менеджера.',
    'В Актобе парк iTaxi регистрацию не ведёт.',
    'Онлайн такую регистрацию не делают.',
    'Бұл чатта тіркеу жүргізілмейді.',
    'Тіркелуді осы чатта жүргізбейміз.',
    'Бұл чатта жаңа жүргізуші тіркемейміз.',
    'Курьер аккаунтын осы чатта ашпаймыз.',
    'Бұл нөмір бойынша тіркеу жүргізілмейді.',
    'Мотокурьер профилі стандартты тіркеу арқылы рәсімделмейді.',
    # Так ИИ ещё не говорил: он перефразирует себя каждый раз, и правило обязано держать смысл.
    'По этому номеру мы не регистрируем.', 'Тут не регистрируем.', 'Здесь регистрацию не делаем.',
    'К сожалению, зарегистрировать вас по этому номеру не получится.',
    'Регистрация новых водителей временно приостановлена.', 'Регистрация через этот чат закрыта.',
    'Этот чат не для регистрации.', 'Данный номер не предназначен для регистрации.',
    'Сейчас мы не принимаем заявки на регистрацию.', 'С регистрацией помочь не могу.',
    'Перерегистрировать вас не можем.', 'Восстановить аккаунт в этом чате не могу.', 'Сменить парк через этот чат нельзя.',
    'Сізді тіркей алмаймын.', 'Тіркеу уақытша тоқтатылды.', 'Бұл чат тіркеуге арналмаған.',
    'Тіркелу бойынша көмектесе алмаймын.', 'Осы нөмір арқылы тіркеу мүмкін емес.',
])
def test_refusal_is_recognised(text):
    assert phrases.classify(text) == phrases.Verdict(phrases.REFUSED, True)


@pytest.mark.parametrize('text', [
    'Позвоните по номеру %s — там оформят дистанционно по документам.' % N,
    'Регистрацию новых водителей ведёт отдельная линия — позвоните по номеру %s, там всё оформят.' % N,
    'Регистрацию новых водителей и курьеров оформляют по номеру %s — там всё сделают дистанционно.' % N,
    'Если хотите вернуться в «iTaxi», позвоните по номеру регистрации %s — там оформят подключение.' % N,
    'Регистрация идёт по телефону %s, дистанционно по документам.' % N,
    'Тіркелу үшін %s нөміріне хабарласыңыз — құжаттар бойынша қашықтан рәсімдейді.' % N,
    'Тіркеу орталығына %s нөміріне хабарласыңыз.' % N,
    'Жаңадан тіркелгіңіз келсе, %s нөміріне хабарласыңыз — құжаттар бойынша қашықтан рәсімдейді.' % N,
    'Заявки на регистрацию с этого номера в системе нет. Чтобы оформить регистрацию, позвоните по номеру %s.' % N,
    'Это номер технической поддержки, по вопросам регистрации обратитесь по номеру %s.' % N,
    'По регистрации вам нужно написать на %s.' % N, 'По вопросам подключения к парку звоните на %s.' % N,
    'Тіркеу үшін басқа нөмірге жазыңыз: %s' % N,
])
def test_redirect_to_a_phone_is_a_refusal(text):
    assert phrases.classify(text) == phrases.Verdict(phrases.REDIRECTED, True)


@pytest.mark.parametrize('text, what, certain', [
    ('Но заявку на регистрацию сейчас оформить не удалось, система не приняла её.', phrases.NOT_ACCEPTED, True),
    ('По номеру %s заявка есть, но по ней отказ — система не смогла создать профиль.' % N, phrases.NOT_ACCEPTED, True),
    ('Автоматическая регистрация в Талгар сейчас не настроена.', phrases.NOT_ACCEPTED, True),
    ('С машиной на узбекских номерах автоматически оформить не получится, этот вопрос решает менеджер.',
     phrases.NOT_ACCEPTED, True),
    ('Связаться с менеджером сейчас не получилось, поэтому оформление пока не запущено.', phrases.NO_MANAGER, True),
    ('Данные приняла. Связаться с менеджером пока не получилось — попрошу его написать здесь.', phrases.NO_MANAGER, True),
    ('Деректеріңізді қабылдадым. Менеджермен байланысу әзірге мүмкін болмады.', phrases.NO_MANAGER, True),
    ('Связаться с менеджером прямо сейчас не удалось, попробую ещё раз.', phrases.NO_MANAGER, False),
    ('Менеджермен байланыс әзірге орнамады, қайталап көремін.', phrases.NO_MANAGER, False),
])
def test_failure_is_recognised(text, what, certain):
    assert phrases.classify(text) == phrases.Verdict(what, certain)


@pytest.mark.parametrize('text, certain', [
    ('Передаю ваши данные менеджеру, он напишет здесь.', True),
    ('Данные приняла и передала менеджеру на оформление.', True),
    ('У вас уже есть аккаунт в нашем парке, он в архиве — менеджер его восстановит и напишет здесь.', True),
    ('Сізде біздің паркте аккаунт бұрыннан бар, ол архивте тұр — менеджер оны қалпына келтіріп, осы чатта жазады.', True),
    ('Деректеріңізді қабылдап, рәсімдеу үшін менеджерге жібердім.', True),
    ('Секунду, передаю вас оператору — он поможет с регистрацией.', True),
    ('Передаю ваш вопрос специалисту — он ответит здесь, в чате.', False),
    ('Өтінішіңізді менеджерге жібердім, ол осы чатта жауап береді.', False),
    ('Бір сәт, сізді операторға қосамын.', False),
    ('Секунду, передаю вас оператору.', False),
])
def test_handoff_is_recognised(text, certain):
    assert phrases.classify(text) == phrases.Verdict(phrases.HANDED_OFF, certain)


@pytest.mark.parametrize('text', [
    '', None, '5',
    # Анкета и воронка — ИИ как раз регистрирует.
    'Записала: регистрируем на номер %s.' % N,
    '1. Профиль: водитель\n2. Город: Алматы\n3. Номер регистрации: %s. Всё верно?' % N,
    'Тіркелу нөмірі: %s. Деректер дұрыс па?' % N,
    'В Астане оформляем вас в парк Global.',
    'Для регистрации нужны удостоверение личности, права и техпаспорт.',
    'Поздравляем! Вы успешно зарегистрированы в парке «Jana Taxi».',
    # Условие и просьба к водителю.
    'Пришлите фото техпаспорта — без него заявку на регистрацию отправить нельзя.',
    'Регистрацию пока отправить не смогли: не хватает фото лицевой стороны техпаспорта.',
    'Пока регистрацию не оформляю, как вы просили.',
    'Если при смене парка что-то не получится, напишите здесь — помогу.',
    'Если не получится, напишите — передадим ваш вопрос специалисту.',
    'Аккаунт в другом парке не мешает регистрации у нас.',
    # Не про регистрацию водителя.
    'Точный срок назвать не могу: заявка на регистрацию ещё на проверке.',
    'Здесь Центр регистрации водителей и курьеров — поездки не оформляем.',
    'По «Яндекс Еде»: мы в ней не регистрируем.',
    'Медицинскую страховку водителям мы не оформляем.',
    'Чтобы оформить аренду, позвоните по номеру %s — там всё подскажут и помогут оформить.' % N,
    'Позвоните в голосовую поддержку курьеров: %s — только с номера регистрации и при активном заказе.' % N,
    'Позвоните, пожалуйста, в поддержку нашего парка: %s.' % N,
    'Басқа адамның атынан тіркеу мүмкін емес.',
    'Тіркелген қалаңызды жазып өтуіңізді сұраймыз.',
    'Жіберілген тіркемені ашу мүмкін емес.',
    'Голосовое сообщение не удалось разобрать — напишите, пожалуйста, текстом.',
    'Возможно, регистрация была в другом парке или заявка уже закрыта.',
    'По техническим вопросам звоните по номеру %s.' % N,
    # 15.12.2026, 18:08: ИИ переспросил номер, который назвал сам водитель, а в группу ушёл «отказ».
    # «Нөмірге қандай жазылым» — подписка, а не «нөмірге жазыңыз»; «рәсімделді» — уже оформлена.
    'Айтқаныңызды толық түсінбедім. Қай нөмірге қандай жазылым рәсімделді — %s нөміріне ме? Осы нөмір сіздің '
    'тіркелген нөміріңіз бе? Нақтылап жазсаңыз, тез арада көмектесемін.' % N,
    'Вам на какой номер оформить регистрацию — позвонить по номеру %s?' % N,
    'Осы нөмірге қандай жазылым тіркеу керегін көріп тұрмын: %s.' % N,
    'Сізге %s нөмірінен хабарластық, аккаунт рәсімделді.' % N,
    # 15.12.2026, 18:30: поддержка курьеров зафиксирует случай — «тіркетіңіз», а не «зарегистрируйтесь».
    'Күту уақытыңыз босқа кетпейді, бірақ нақты соманы тек қолдау қызметі растай алады. Қазір 18:30, курьерлер '
    'қолдауы 22:00-ге дейін жұмыс істейді — %s нөміріне қоңырау шалып, жағдайды тіркетіңіз.' % N,
    'Позвоните в поддержку по номеру %s — там зарегистрируют ваше обращение.' % N,
    # 15.12.2026, 19:20: ВНЖ не занимаемся, а регистрацию как раз оформляем.
    'Сопровождением по миграционным документам, ВНЖ и курсами мы не занимаемся: мы оформляем только регистрацию '
    'водителей и курьеров в таксопарке. По документам для самой регистрации подскажу на следующем шаге.',
    # 15.12.2026, весь день целиком: чужие сервисы и удаление аккаунта.
    'Kaspi курьері ретінде біз тіркемейміз: Kaspi біздің паркке кірмейтін бөлек сервис.',
    'Біз жүргізушілер мен курьерлерді тіркеу орталығымыз. «Яндекс Посылка» бөлек платформа, онда тіркелуді біз жүргізбейміз.',
    'Сізді тек курьер ретінде тіркейміз, такси жүргізушісі ретінде рәсімдемейміз.',
    # 16–17.12.2026: чужая площадка и прописка.
    'Здравствуйте! В «Choco Рядом» мы регистрацию не оформляем — это отдельная площадка, не наш таксопарк.',
    'Паспортную регистрацию таксопарк не оформляет — мы занимаемся только регистрацией водителей в Яндекс Про.',
    # Вычитано из ответов ИИ за 07.11–07.12: слова отказа есть, а отказа нет.
    'В Актобе регистрация идёт в парк Jana Taxi — в iTaxi в Актобе мы не оформляем. Согласны на регистрацию в Jana Taxi?',
    'Термокороб мы выдаём только автокурьерам. Пешим курьерам он не оформляется — подключить его вам я не могу.',
    'Регистрация самозанятого проходит только в офисе. Онлайн такую регистрацию не делают.',
    'Вы обратились в Центр регистрации водителей и курьеров — дозвониться можно по номеру %s.' % N,
    'Тексергіңіз келсе, өз паркіңіздің қолдау қызметіне %s нөміріне қоңырау шалып, тіркеу орталығы туралы біле аласыз.' % N,
    'Вольт — бөлек таксопарк, біз оған тіркемейміз: мен сізді Жана такси таксопаркіне тіркеймін.',
    'Біз тек өз таксопаркімізге тіркейміз, басқа парктерге тіркеу жүргізбейміз.',
    'Жоқ, басқа нөмірмен қайта тіркелу Комфорт тарифтерін ашпайды.',
    'Тек ол өз құжаттарымен тіркелуі керек, сіздің аккаунтыңызға қатысы болмайды.',
    'Көлікті парк жүйесіне тіркегеннен кейін ресми тіркелімдерде жазба автоматты түрде пайда болмайды.',
    'Салық тіркеліміндегі мәртебені толық өшіру таксопарк арқылы жасалмайды.',
    'Таксиде өзін-өзі жұмыспен қамтыған мәртебесінсіз немесе жеке кәсіпкер ретінде тіркелмей жұмыс істеуге болмайды.',
    'Аккаунтты ашып, таксиге шығуға болмайды — бұл туралы менеджер осы чатта жауап берді.',
    'Отдельная регистрация только на кузов «М» невозможна — «М» и «S» оформляются вместе.',
    'Есть второй путь: позвонить с привязанного номера на %s либо прислать фото прав и город регистрации.' % N,
    'Поддержка: %s — можно позвонить или написать в WhatsApp с номера, на который оформляется регистрация.' % N,
])
def test_ordinary_answers_are_not_cases(text):
    assert phrases.classify(text) == phrases.NOTHING


@pytest.mark.parametrize('text, what', [
    # Назван другой предмет, но отказ регистрировать всё равно прямой.
    ('Регистрацию водителей в этом чате не оформляем. Позвоните по номеру %s: там оформят дистанционно по документам '
     'и подскажут, как работать без ИП и самозанятости.' % N, phrases.REFUSED),
    ('Нужна регистрация в парке и подключение тарифа «Энитайм». Это оформляют по телефону регистрации: %s.' % N,
     phrases.REDIRECTED),
    ('Электровелосипедіңіз болса, аренда қажет емес. Тіркелу үшін %s нөміріне хабарласыңыз.' % N, phrases.REDIRECTED),
    ('Термокороб бесплатный. Регистрацию курьеров в этом чате не оформляем.', phrases.REFUSED),
    # «Бұл жағдайда» — «в таком случае», а не «зафиксируйте случай».
    ('Бұл жағдайда тіркелуді қашықтан рәсімдеуге болады: %s нөміріне хабарласыңыз.' % N, phrases.REDIRECTED),
])
def test_direct_refusal_stays_next_to_another_subject(text, what):
    assert phrases.classify(text) == phrases.Verdict(what, True)


INDIRECT = 'Әзірге ашылмайды: өтініш әлі бекітілмеген, такси бойынша жауап осы чатта келеді.'


def test_indirect_refusal_is_decided_by_the_conversation():
    """Слова отказа без самой регистрации: случай, только если о ней просил водитель или её вёл ИИ."""
    assert phrases.classify(INDIRECT) == phrases.Verdict(phrases.REFUSED, False)
    case = {'kind': rules.KIND_REFUSAL, 'detail': phrases.REFUSED, 'certain': False, 'ai_text': INDIRECT,
            'summary': None, 'reason': None, 'event_at': NOW}
    assert service.describe(case, {}, [msg('Күткен уақытым зая кетеді ме')]) is None
    assert service.describe(case, {}, [msg('Мені тіркеп беріңізші')])['topic'] == rules.TOPIC_REGISTRATION
    assert service.describe(case, {}, [msg(ASKS_TO_REGISTER, 'ai'), msg('Мото')])['topic'] == rules.TOPIC_REGISTRATION


def test_every_outcome_has_a_kind_a_title_and_a_label():
    assert set(rules.DETAIL_KIND) == set(rules.DETAIL_LABELS)
    assert set(rules.DETAIL_KIND.values()) == set(rules.KINDS) == set(rules.KIND_TITLES) == set(rules.KIND_LABELS)
    assert rules.classify('Бұл чатта тіркеу жүргізілмейді.') == (rules.KIND_REFUSAL, phrases.REFUSED, True)
    assert rules.classify('Здравствуйте!') is None


# ── Просит ли водитель зарегистрировать ───────────────────────────────────────

@pytest.mark.parametrize('text', [
    'Хочу зарегистрироваться у вас', 'Регестрация', 'перерегистрация !', 'Нужна перерегистрация на грузовой',
    'Здравствуйте, хотел подключиться к вашему таксопарку', 'Хотел бы стать водителем', 'Таксовать,работать',
    'можно на работу устроиться', 'Хотел бы поменять таксопарк на ваш', 'зарегистрируите',
    'Тіркеп бере аласызба?', 'тыркеп бересиздерма', 'тиркелейн деп едим', 'Сіздің паркке тыркелмекшы едым',
    'Такси парк тіркелу керек еді', 'акаунт ашайн деп едым', 'Мото аккаунт ашасыздарма', 'Регистрация керек еди',
    'Такса парк қосылайын деген едім', 'Маган сиздерге ауысу керек еди', 'Курьерге кирейн деп едим',
])
def test_driver_asks_to_register(text):
    assert phrases.wants_registration(text)


@pytest.mark.parametrize('text', [
    '', None, 'Здравствуйте', 'Номер регистрации: %s' % N, 'Тіркелген номер %s' % N, 'Осы номерге тіркелгенмін',
    'Я у вас уже зарегистрирован', 'Я зарегистрировался курьером. Подскажите как оплату получать',
    'Брендинг қосылмады', 'Подключите тариф комфорт', 'Бонус за первые 20 заказов при регистрации сразу падает?',
    'Как можно зарегистрироваться в розыгрыше айфон', 'Регистрация прошла', 'Я не хочу работать через ИП',
    'Баланс шықпай тұр', 'Мен сиздерден аккаунт ашып едм соны удалить еткенмин',
])
def test_driver_talks_about_something_else(text):
    assert not phrases.wants_registration(text)


@pytest.mark.parametrize('text', [
    'Тіркеп бересізбе', 'Хочу зарегистрироваться у вас', 'Перерегистрация', 'Перерегистрация аккаунта на грузовой тариф',
    'хотел подключиться к вашему таксопарку', 'Пеши курьер ашып бере аласыздарма',
    'Мені жүк көлігімен тіркеп бересіз бе', 'Хочу зарегистрировать авто',
])
def test_direct_request_counts_on_a_support_line_too(text):
    assert phrases.wants_registration(text, support=True)


@pytest.mark.parametrize('text', [
    'Грузовои тариф тыркеп бересзба', 'М кузовқа тіркеу керек 2 грузчик', 'Осы өлшемдерді тіркеп берсеңіз',
    'Я хотел регистрироваться как ип. Что нужно сделать?', 'Хочу работать на комфорте', 'Можно работать без тарифа курьер?',
    'Я перерегистрировался', 'Хотел зарегистрировать транзитный номер', 'Адванс проға тіркеле алмадым, сілтемесі ашылмайды',
])
def test_service_request_of_an_acting_driver_is_not_registration(text):
    """На номера техподдержки пишут те, кто уже ездит: «тіркеп беріңіз» там — это и тариф, и кузов."""
    assert not phrases.wants_registration(text, support=True)


@pytest.mark.parametrize('text', [
    'Водитель из Шымкента хотел перерегистрироваться с легкового такси на грузовой, но оператор не смог решить это.',
    'Водитель хочет зарегистрироваться пешим курьером в Астане, прислал удостоверение',
    'Новый водитель, документы собраны, нужно оформить заявку вручную',
    'Водитель хочет перейти в наш парк из другого таксопарка', 'Аккаунт водителя в архиве, нужно восстановить',
    'Заявка на регистрацию не прошла, права привязаны к другому профилю', 'Водитель спрашивает статус регистрации',
    'Клиент хочет работать водителем, есть своя машина', 'Жүргізуші паркке тіркелгісі келеді, құжаттарын жіберді',
    'Водитель не прошёл регистрацию, система отклонила заявку', 'Просит удалить аккаунт и зарегистрировать заново',
    'Водитель просит перерегистрацию на грузовой тариф', 'Водитель просит перевести его в наш парк',
    'Нужна регистрация курьером на авто', 'Хочет пройти регистрацию, отправил номер телефона и фото удостоверения',
    'Водитель просит зарегистрировать номер супруга курьером',
])
def test_summary_about_registration(text):
    assert phrases.summary_about_registration(text)


@pytest.mark.parametrize('text', [
    'Водитель просит подключить тариф «Грузовой» к аккаунту, указал размеры кузова',
    'Водитель зарегистрирован в парке, не приходят заказы', 'Город регистрации — Алматы, не может войти в приложение',
    'Номер регистрации указан, просит подключить брендинг', 'Почему не начислен бонус после регистрации друга',
    'Водитель просит удалить аккаунт, прислал селфи с удостоверением', 'Водитель хочет сменить номер телефона в профиле',
    'Водитель просит перевести аккаунт на самозанятость', 'Водитель зарегистрировался сам, но заказов нет',
    'Водитель хочет работать на двух тарифах одновременно', 'Тіркелген нөмірі бойынша баланс шықпай тұр', '', None,
    'Водитель прошёл регистрацию, но не видит заказы', 'Регистрационный номер автомобиля указан, просит Комфорт',
    'Прислал свидетельство о регистрации ТС, просит сменить автомобиль', 'Просит зарегистрировать термокороб',
    'Водитель просит зарегистрировать грузовой тариф', 'Водитель парка Центр регистрации просит вывести деньги',
    'Водитель просит зарегистрировать новую машину вместо старой', 'Нужна регистрация брендинга, фото отправлены',
])
def test_summary_about_something_else(text):
    assert not phrases.summary_about_registration(text)


@pytest.mark.parametrize('text, expected', [
    ('Спасибо большое!', True), ('рахмет', True), ('ок 👍', True), ('5 ⭐⭐⭐⭐⭐', True), ('Жақсы, рақмет', True),
    ('👍', True), ('Да', False), ('иә', False), ('Астана', False), ('А когда ответят?', False),
])
def test_ack(text, expected):
    assert phrases.is_ack(text) is expected


# ── Тема случая ───────────────────────────────────────────────────────────────

def msg(text, who='contact', *, kind='text', mid='m'):
    return {'id': mid, 'direction': 'inbound' if who == 'contact' else 'outbound', 'sender_type': who,
            'content_type': kind, 'text': text, 'created_at': NOW}


ASKS_TO_REGISTER = 'Здравствуйте! Просим уточнить, вы хотите зарегистрироваться в качестве водителя или курьера?'


def test_topic_comes_from_the_answer_the_summary_the_driver_or_the_funnel():
    assert rules.topic([], certain=True) == rules.TOPIC_REGISTRATION
    assert rules.topic([], summary='Водитель хочет зарегистрироваться пешим курьером в Астане') == rules.TOPIC_REGISTRATION
    assert rules.topic([msg('Тіркеп беріңізші')]) == rules.TOPIC_REGISTRATION
    assert rules.topic([msg(ASKS_TO_REGISTER, 'ai'), msg('Водителя')]) == rules.TOPIC_REGISTRATION


def test_topic_is_none_for_other_questions():
    assert rules.topic([msg('Почему заблокировали вывод?')], summary='Водитель спрашивает про штраф') is None
    assert rules.topic([msg('Тіркелген нөмірім осы'), msg('Баланс шықпай тұр')]) is None
    # Слова сотрудника тему не решают: он мог ответить про регистрацию другому вопросу.
    assert rules.topic([msg(ASKS_TO_REGISTER, 'human'), msg('Баланс')]) is None


def test_topic_forgets_what_was_before_a_successful_registration():
    done = msg('Құттықтаймыз! Сіз «Jana Taxi Алматы» паркіне сәтті тіркелдіңіз.', 'system')
    before = [msg('Хочу зарегистрироваться'), msg(ASKS_TO_REGISTER, 'ai'), done]
    assert rules.topic(before + [msg('Как вывести деньги?')]) is None
    assert rules.topic(before + [msg('Нужна перерегистрация на грузовой')]) == rules.TOPIC_REREGISTRATION


def test_request_is_found_in_the_saved_words_of_the_driver():
    words = rules.client_words([msg('Мені тіркеп беріңізші'), msg('Алматы'), dict(msg('Камри 50'), voice=True)])
    assert words == 'Мені тіркеп беріңізші / Алматы / голосовое: Камри 50'
    assert rules.asked_in(words, support=True) and rules.asked_in('голосовое: Тіркеп беріңізші', support=True)
    assert rules.asked_in('Хочу работать на комфорте') and not rules.asked_in('Хочу работать на комфорте', support=True)
    assert not rules.asked_in('Алматы / фото', support=True) and not rules.asked_in(None)


def test_support_line_needs_a_direct_request():
    """«Хочу работать на комфорте» и «грузовой тариф тіркеп беріңіз» на номере техподдержки — не
    регистрация. А если её вёл сам ИИ — да: за месяц там таких чатов семь, и почти все о ней."""
    words = [msg('Хочу работать на комфорте')]
    assert rules.topic(words) == rules.TOPIC_REGISTRATION and rules.topic(words, support=True) is None
    assert rules.topic([msg(ASKS_TO_REGISTER, 'ai'), msg('Алматы')], support=True) == rules.TOPIC_REGISTRATION
    assert rules.topic([msg('Грузовой тариф тіркеп беріңізші')], support=True) is None
    assert rules.topic([msg('Мені тіркеп беріңізші')], support=True) == rules.TOPIC_REGISTRATION
    assert rules.topic([], certain=True, support=True) == rules.TOPIC_REGISTRATION
    assert rules.is_support('b40df588-75cc-4562-be29-b1e73580fd49') and not rules.is_support('op') and not rules.is_support(None)


@pytest.mark.parametrize('messages, ai_text, summary', [
    ([msg('Нужна перерегистрация')], '', ''),
    ([msg('Хочу работать'), msg('Я раньше работал у вас')], '', ''),
    ([], 'У вас уже есть аккаунт в нашем парке, он в архиве — менеджер его восстановит.', ''),
    ([], '', 'Водитель хочет вернуться в парк, просит восстановить аккаунт'),
    ([msg('Кайта тиркеп бересиз бе')], '', ''),
])
def test_reregistration(messages, ai_text, summary):
    assert rules.topic(messages, certain=True, ai_text=ai_text, summary=summary) == rules.TOPIC_REREGISTRATION


# ── Молчание ИИ ───────────────────────────────────────────────────────────────

@pytest.mark.parametrize('messages, expected', [
    ([msg('Хочу зарегистрироваться')], True),
    ([msg('Хочу зарегистрироваться'), msg('Пришлите документы', 'ai')], False),
    ([msg(ASKS_TO_REGISTER, 'ai'), msg('Водителя')], True),
    ([msg(ASKS_TO_REGISTER, 'ai'), msg('', kind='image')], True),
    ([msg(ASKS_TO_REGISTER, 'ai'), msg('Спасибо')], False),
    ([msg(ASKS_TO_REGISTER, 'ai'), msg('', kind='sticker')], False),
    ([msg('Чем могу помочь?', 'ai'), msg('Почему нет заказов?')], False),
    ([msg('', kind='audio')], True),
    # Опрос об оценке — автоматика, а не ответ: вопрос водителя всё ещё ждёт.
    ([msg('Хочу зарегистрироваться'), msg('Оцените качество обслуживания', 'system')], True),
    ([], False),
])
def test_silent_needs_reply(messages, expected):
    assert rules.silent_needs_reply(messages) is expected


def test_client_words_keep_the_request_and_the_last_messages():
    messages = [msg('Здравствуйте'), msg('Хочу зарегистрироваться'), msg('Какой город?', 'ai'), msg('Астана'),
                msg('', kind='image'), msg('', kind='image'), msg('Да')]
    assert rules.client_words(messages) == 'Хочу зарегистрироваться / фото / Да'
    heard = dict(msg('Мені тіркеп беріңізші', kind='audio'), voice=True)
    assert rules.client_words([heard]) == 'голосовое: Мені тіркеп беріңізші'
    assert rules.client_words([]) == ''
    done = msg('Вы успешно зарегистрированы в парке «Jana Taxi».', 'system')
    assert rules.client_words([msg('Хочу зарегистрироваться'), done, msg('Как выйти на линию?')]) == 'Как выйти на линию?'
    assert len(rules.client_words([msg('а' * 900)], limit=100)) == 100


# ── Сообщение в группу ────────────────────────────────────────────────────────

def alert(**fields):
    base = {'id': 7, 'conversation_id': 'c3d9a1e7-0000-4000-8000-000000000001', 'kind': rules.KIND_REFUSAL,
            'detail': phrases.REDIRECTED, 'topic': rules.TOPIC_REGISTRATION, 'park': 'iTaxi', 'phone': '77005550202',
            'contact_name': 'Тестовый Водитель', 'client_text': 'Хочу зарегистрировать',
            'ai_text': 'Регистрацию в этом чате не оформляем. Позвоните по номеру %s.' % N, 'summary': None,
            'reason': None, 'event_at': NOW, 'repeats': 0, 'human_reply_at': None, 'human_name': None,
            'channel_phone': '77005550101'}
    return dict(base, **fields)


def test_render_refusal():
    assert rules.render(alert(), 12) == '\n'.join((
        '<b>ИИ отказался регистрировать</b> — отправил звонить по номеру',
        'Регистрация · iTaxi',
        '',
        'Водитель: +7 700 555 02 02, Тестовый Водитель',
        'Писал: «Хочу зарегистрировать»',
        'Ответ ИИ: «Регистрацию в этом чате не оформляем. Позвоните по номеру %s.»' % N,
        '',
        '15.12.2026, 12:46 · 12-й такой чат за сегодня',
        '<a href="https://icorehub.kz/?view=syntony_chats&amp;syntony_chat=c3d9a1e7-0000-4000-8000-000000000001">Открыть чат</a>',
        '<a href="https://app.syntony.kz/ru/chats/c3d9a1e7-0000-4000-8000-000000000001">В самой Syntony</a>'
        ' — выберите там парк «iTaxi»'))


def test_links_open_the_chat_whatever_park_is_chosen_in_syntony(monkeypatch):
    """15.12.2026, владелец: «переход не работает, чат по номеру не находится» — в Syntony был выбран другой
    парк. Портал открывает переписку по водителю в любом парке; телефона в ссылке нет."""
    monkeypatch.setenv('TASK_WEB_APP_BASE_URL', 'https://portal.example/ ')
    assert rules.portal_chat_url(alert()) == ('https://portal.example/?view=syntony_chats&syntony_chat='
                                              'c3d9a1e7-0000-4000-8000-000000000001')
    assert '7005550202' not in rules.portal_chat_url(alert())
    # Чат OLX: номера водителя нет — остаётся прямая ссылка.
    for phone in (None, '', 'olx-42', '123456789'):
        text = rules.render(alert(phone=phone, park=None))
        assert rules.portal_chat_url(alert(phone=phone)) == ''
        assert text.endswith('>Открыть чат в Syntony</a>') and 'view=syntony_chats' not in text
    assert 'парк «&lt;b&gt;»' in rules.render(alert(park='<b>'))


def test_render_handoff_names_the_reason_and_the_summary_instead_of_the_stock_phrase():
    text = rules.render(alert(kind=rules.KIND_HANDOFF, detail=phrases.HANDED_OFF, reason='ИИ не уверен в ответе',
                              ai_text='Передаю ваши данные менеджеру.', summary='Хочет в грузовое такси',
                              topic=rules.TOPIC_REREGISTRATION))
    assert text.startswith('<b>ИИ передал чат оператору</b> — ИИ не уверен в ответе\nПеререгистрация · iTaxi')
    assert 'Кратко от ИИ: Хочет в грузовое такси' in text
    assert 'Ответ ИИ' not in text and 'за сегодня' not in text
    assert rules.render(alert(kind=rules.KIND_HANDOFF, detail=phrases.HANDED_OFF)).startswith(
        '<b>ИИ передал чат оператору</b>\nРегистрация')


def test_render_survives_markup_in_the_text_and_missing_fields():
    text = rules.render(alert(client_text='<b>взлом</b> & "кавычки"', contact_name='<i>', phone=None, park=None))
    assert '&lt;b&gt;взлом&lt;/b&gt; &amp; "кавычки"' in text
    assert 'Водитель: &lt;i&gt;' in text
    assert 'Водитель: номер не виден' in rules.render(alert(phone=None, contact_name=None))


def test_render_fits_telegram_with_the_longest_texts():
    long = 'я' * 5000
    assert len(rules.render(alert(client_text=long, ai_text=long, summary=long, contact_name=long))) < 4096


@pytest.mark.parametrize('phone, shown', [
    ('77005550202', '+7 700 555 02 02'), ('87005550202', '+7 700 555 02 02'), ('olx-42', 'olx-42'),
    (None, ''), ('998901234567', '+998901234567'), ('48555010102', '+48555010102'),
])
def test_phone_text(phone, shown):
    assert rules.phone_text(phone) == shown


def test_handoff_reason_uses_the_words_of_syntony():
    assert rules.handoff_reason({'source': 'ai_initiated', 'reason': 'low_confidence'}) == 'ИИ не уверен в ответе'
    assert rules.handoff_reason({'source': 'client_phrase', 'reason': 'explicit_request'}) == 'водитель попросил человека'
    assert rules.handoff_reason({'reason': 'unspecified'}) == '' == rules.handoff_reason(None)


# ── Запись случая вместе с перепиской ─────────────────────────────────────────

class Cursor:
    """Курсор, который помнит запросы; fail — на каком запросе упасть."""

    def __init__(self, fail=None):
        self.sql, self.fail, self.rowcount = [], fail, 1

    def execute(self, sql, params=None):
        head = ' '.join(sql.split())
        self.sql.append((head, params))
        if self.fail and head.startswith(self.fail):
            raise RuntimeError('переписка водителя в тексте ошибки')


def stored(text='Бұл чатта тіркеу жүргізілмейді.', **fields):
    return dict({'id': 'm-1', 'conversation_id': 'c-1', 'direction': 'outbound', 'sender_type': 'ai', 'text': text,
                 'created_at': NOW, 'delete_scope': None}, **fields)


def test_capture_writes_a_case_inside_its_own_savepoint():
    cursor = Cursor()
    assert service.capture(cursor, message=stored(), now=NOW) is True
    assert [sql.split(' (')[0] for sql, _ in cursor.sql] == [
        'SAVEPOINT syntony_ai_alert', 'INSERT INTO syntony_ai_alerts', 'RELEASE SAVEPOINT syntony_ai_alert']
    params = cursor.sql[1][1]
    assert (params['source_key'], params['kind'], params['detail'], params['certain']) == (
        'msg:m-1', 'refusal', 'refused', True)


@pytest.mark.parametrize('row', [
    stored('Здравствуйте! Чем могу помочь?'),
    stored(sender_type='human'), stored(sender_type='system'), stored(direction='inbound', sender_type='contact'),
    stored(delete_scope='unsent'), stored(created_at=NOW - timedelta(days=3)), stored(created_at=None), stored(text=None),
    stored(conversation_id=None),
])
def test_capture_ignores_everything_but_fresh_answers_of_the_ai(row):
    cursor = Cursor()
    assert service.capture(cursor, message=row, now=NOW) is False
    assert cursor.sql == []


def test_capture_takes_the_handoff_from_the_conversation_snapshot():
    cursor = Cursor()
    handoff = {'requestedAt': '2026-12-15T07:40:00Z', 'reason': 'low_confidence', 'summary': 'Хочет\n в грузовой'}
    assert service.capture(cursor, conversation={'id': 'c-1', 'handoff': handoff}, now=NOW)
    params = cursor.sql[1][1]
    assert params['source_key'] == 'handoff:c-1:2026-12-15T07:40:00+00:00'
    assert (params['reason'], params['summary']) == ('ИИ не уверен в ответе', 'Хочет в грузовой')
    for stale in (None, {}, {'requestedAt': None}, {'requestedAt': '2026-12-10T07:40:00Z'}):
        assert not service.capture(Cursor(), conversation={'id': 'c-1', 'handoff': stale}, now=NOW)


def test_capture_never_breaks_the_message_and_hides_the_text(caplog):
    cursor = Cursor(fail='INSERT INTO syntony_ai_alerts')
    assert service.capture(cursor, message=stored(), now=NOW) is False
    assert cursor.sql[-1][0] == 'ROLLBACK TO SAVEPOINT syntony_ai_alert'
    assert 'случай не записан' in caplog.text and 'переписка' not in caplog.text


def test_switch_off(monkeypatch):
    monkeypatch.setenv(service.ENV_ENABLED, 'false')
    assert service.capture(Cursor(), message=stored(), now=NOW) is False
    assert service.start_worker(object(), watch=True) is None


# ── Отправка ──────────────────────────────────────────────────────────────────

class Post:
    """Telegram: отвечает по очереди из списка — словарём ответа или исключением."""

    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    def __call__(self, url, json, timeout):
        self.sent.append(json)
        answer = self.answers.pop(0) if self.answers else {'ok': True, 'result': {'message_id': len(self.sent)}}
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(json=lambda: answer, status_code=200 if answer.get('ok') else 400)


@pytest.fixture(autouse=True)
def token(monkeypatch):
    monkeypatch.setenv('BOT_TOKEN', '000:test')


def test_send_ok():
    post = Post()
    result = telegram.send(-100, '<b>x</b>', post=post)
    assert result.ok and result.message_id == 1
    assert post.sent[0] == {'chat_id': -100, 'text': '<b>x</b>', 'parse_mode': 'HTML', 'disable_web_page_preview': True}


def test_send_refusals():
    wait = telegram.send(1, 'x', post=Post({'ok': False, 'description': 'Too Many Requests: retry after 7',
                                            'parameters': {'retry_after': 7}}))
    assert (wait.ok, wait.retry_after, wait.permanent) == (False, 7, False)
    moved = telegram.send(1, 'x', post=Post({'ok': False, 'description': 'group chat was upgraded to a supergroup chat',
                                             'parameters': {'migrate_to_chat_id': -1001}}))
    assert moved.migrate_to == -1001
    for text in ('Forbidden: bot was kicked from the supergroup chat', 'Bad Request: chat not found',
                 'Bad Request: not enough rights to send text messages to the chat'):
        assert telegram.send(1, 'x', post=Post({'ok': False, 'description': text})).permanent


def test_send_hides_the_token_in_network_errors():
    result = telegram.send(1, 'x', post=Post(ConnectionError('https://api.telegram.org/bot000:test/sendMessage')))
    assert result.error == 'Telegram не ответил (ConnectionError)' and not result.permanent


def test_send_falls_back_to_plain_text_and_keeps_the_link():
    post = Post({'ok': False, 'description': "Bad Request: can't parse entities: unclosed tag"})
    assert telegram.send(1, '<b>Тема</b> &lt;1&gt;\n<a href="https://x/1">Открыть</a>', post=post).ok
    assert post.sent[1]['text'] == 'Тема <1>\nОткрыть: https://x/1' and 'parse_mode' not in post.sent[1]


# ── Голосовые ─────────────────────────────────────────────────────────────────

def test_voice_is_heard_only_when_the_request_is_not_in_text():
    asked = []

    def recognize(message_id):
        asked.append(message_id)
        return {'v2': 'Тіркелейін деп едім'}.get(message_id)

    spoken = [msg('Здравствуйте'), msg('', kind='audio', mid='v1'), msg('', kind='audio', mid='v2')]
    filled = voice.fill(spoken, recognize)
    assert asked == ['v1', 'v2'] and spoken[2]['text'] == ''
    assert (filled[1]['text'], filled[2]['text'], filled[2]['voice']) == ('', 'Тіркелейін деп едім', True)
    asked.clear()
    written = [msg('Хочу зарегистрироваться'), msg('', kind='audio', mid='v1')]
    assert voice.fill(written, recognize) is written and asked == []


def test_voice_failure_is_silent_and_the_daily_limit_holds(monkeypatch, caplog):
    def broken(message_id):
        raise RuntimeError('https://app.syntony.kz/minio/secret-link')

    monkeypatch.setattr(voice, '_download', broken)
    monkeypatch.setattr(voice, '_spent', {'day': None, 'count': 0})
    assert voice.transcribe('v1') is None
    assert caplog.text.count('голосовое не расшифровано (RuntimeError)') == 1 and 'secret-link' not in caplog.text
    monkeypatch.setattr(voice, 'DAILY_LIMIT', 1)
    assert voice._take_slot() is False


def test_voice_is_asked_again_after_a_broken_connection(monkeypatch, caplog):
    """16.12.2026: раз в час голосовое терялось — токен Google просили по уснувшему соединению."""
    from wazzup import voice_asr
    monkeypatch.setattr(voice, '_spent', {'day': None, 'count': 0})
    monkeypatch.setattr(voice, '_download', lambda message_id: (b'x', 'audio/mpeg'))
    script = [ConnectionError(), {'text': 'Мені тіркеп беріңізші'}]

    def transcribe(raw, mime):
        step = script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step

    monkeypatch.setattr(voice_asr, 'transcribe', transcribe)
    assert voice.transcribe('v1') == 'Мені тіркеп беріңізші' and caplog.text == ''
    script[:] = [voice_asr.VoiceError('слишком длинное', 'skipped'), {'text': 'x'}]
    assert voice.transcribe('v1') is None and len(script) == 1, 'такое повтор не исправит'


def test_google_token_is_asked_over_a_new_connection(monkeypatch):
    from google.oauth2 import service_account
    from call_qa import config, providers
    from common.gcs_client import FreshTokenRequest
    monkeypatch.setattr(config, 'google_sa_info', lambda: {'project_id': 'p'})
    monkeypatch.setattr(service_account.Credentials, 'from_service_account_info', lambda *args, **kwargs: SimpleNamespace())
    vertex = providers._Vertex()
    vertex._ensure_creds()
    assert isinstance(vertex._authreq, FreshTokenRequest) and vertex._project == 'p'


# ── Второе мнение модели об отказе ────────────────────────────────────────────

def answer(refused=False, why='ИИ переспросил номер', **extra):
    import json
    return dict({'candidates': [{'content': {'parts': [{'text': json.dumps({'why': why, 'refused': refused})}]}}]}, **extra)


def test_judge_sees_the_conversation_without_phone_numbers():
    """Модели важно, чей номер, а не какой: номер водителя назван прямо, остальные — метками."""
    asks = 'Қай нөмірге — %s нөміріне ме? Әлде 8 (700) 555-02-02?' % N
    talk = [msg('Осы номер %s' % N), msg('', kind='audio'), msg('Секунду', 'human'), msg('Оцените нас', 'system'), msg(asks, 'ai')]
    text = judge.prompt(asks, talk, phone='77005550202')
    assert text == ('Переписка:\nВодитель: Осы номер <номер 2>\nВодитель: [голосовое без текста]\nСотрудник: Секунду\n'
                    'Автоматика: Оцените нас\n\nПроверяемый ответ ИИ:\nҚай нөмірге — <номер 2> нөміріне ме? Әлде <номер водителя>?')
    # Переписку уже убрали — остаются слова водителя, записанные в случае.
    assert judge.prompt('Не оформляем', [], client_text='Хочу зарегистрироваться') == (
        'Переписка:\nВодитель: Хочу зарегистрироваться\n\nПроверяемый ответ ИИ:\nНе оформляем')
    assert '(до этого ответа сообщений нет)' in judge.prompt('Не оформляем', [])
    long = judge.prompt('я' * 9000, [msg('а' * 9000)] * 60)
    assert len(long) < judge.MESSAGES * (judge.TEXT_LIMIT + 12) + 2100


def test_judge_answers_in_one_form(monkeypatch):
    sent = []

    def generate(model, payload):
        sent.append((model, payload))
        return answer()

    monkeypatch.setattr(judge, '_spent', {'day': None, 'count': 0})
    assert judge.check('Не оформляем', [msg('Хочу зарегистрироваться')], generate=generate) == judge.Verdict(False, 'ИИ переспросил номер')
    model, payload = sent[0]
    assert model == judge.MODEL and payload['generationConfig']['responseSchema'] == judge.SCHEMA
    assert payload['generationConfig']['temperature'] == 0 and 'Хочу зарегистрироваться' in payload['contents'][0]['parts'][0]['text']
    monkeypatch.setenv(judge.ENV_MODEL, 'gemini-other')
    assert judge.check('x', [], generate=lambda model, payload: answer(model == 'gemini-other')).refused is True


def test_judge_failure_never_loses_the_case(monkeypatch, caplog):
    monkeypatch.setattr(judge, '_spent', {'day': None, 'count': 0})

    def broken(model, payload):
        raise RuntimeError('переписка водителя в тексте ошибки')

    for generate in (broken, lambda *args: {}, lambda *args: {'candidates': [{'content': {'parts': [{'text': '[]'}]}}]},
                     lambda *args: {'candidates': [{'content': {'parts': [{'text': '{"refused": "нет", "why": ""}'}]}}]}):
        assert judge.check('Не оформляем', [], generate=generate) is None
    assert 'отказ не перепроверен (RuntimeError' in caplog.text and 'переписка' not in caplog.text
    monkeypatch.setattr(judge, 'DAILY_LIMIT', 4)
    assert judge.check('Не оформляем', [], generate=lambda *args: answer()) is None, 'предел суток'
    monkeypatch.setattr(judge, 'DAILY_LIMIT', 400)
    monkeypatch.setenv(judge.ENV_ENABLED, 'false')
    assert judge.check('Не оформляем', [], generate=lambda *args: answer()) is None
    monkeypatch.delenv(judge.ENV_ENABLED)
    monkeypatch.setattr(judge, 'is_configured', lambda: False)
    assert judge.check('Не оформляем', []) is None, 'на стенде без ключа проверки просто нет'


def test_judge_asks_again_when_the_model_hangs_or_is_busy(monkeypatch):
    import httpx
    from call_qa import providers
    monkeypatch.setattr(judge.time, 'sleep', lambda seconds: None)
    calls = []

    def replies(*script):
        queue = list(script)

        def vertex_generate(model, payload, *, timeout, tries, region):
            calls.append(('thinkingConfig' in payload['generationConfig'], timeout, tries, region, model))
            step = queue.pop(0)
            if isinstance(step, Exception):
                raise step
            return step
        calls.clear()
        monkeypatch.setattr(providers, 'vertex_generate', vertex_generate)
        return {'generationConfig': {'thinkingConfig': {'thinkingBudget': 0}}}

    from google.auth.exceptions import TransportError
    for broken in (TransportError('токен'), httpx.RemoteProtocolError('обрыв'), httpx.ConnectError('сеть')):
        assert judge._generate('m', replies(broken, answer())) == answer() and len(calls) == 2
    slow, busy, refused = httpx.ReadTimeout('x'), providers.VertexError(429, 'x'), providers.VertexError(403, 'x')
    assert judge._generate('m', replies(slow, busy, answer())) == answer() and len(calls) == 3
    assert calls[0] == (True, judge.TIMEOUT, 1, 'global', 'm')
    assert [call[4] for call in calls] == ['m', 'm', judge.FALLBACK], 'последняя попытка — другой моделью'
    # Размышления у этой модели не выключаются: то же самое без поля.
    assert judge._generate('m', replies(providers.VertexError(400, 'thinking'), answer())) == answer()
    assert [call[0] for call in calls] == [True, False]
    gone = providers.VertexError(404, 'x')
    assert judge._generate('m', replies(gone, gone, answer())) == answer(), 'модель сняли — отвечает запасная'
    for script, error, asked in (((slow,) * 3, httpx.ReadTimeout, 3), ((busy,) * 3, providers.VertexError, 3), ((refused,), providers.VertexError, 1)):
        with pytest.raises(error):
            judge._generate('m', replies(*script))
        assert len(calls) == asked


# ── Таблица за период ─────────────────────────────────────────────────────────

# Таблица полная с 14.12, отбивка включена 15.12 — раньше молчание ИИ не отслеживалось.
COVERED = history.Coverage(datetime(2026, 12, 13, 22, 11, tzinfo=timezone.utc), datetime(2026, 12, 15, 9, 39, tzinfo=timezone.utc))
ALL_COVERED = history.Coverage(datetime(2026, 11, 1, tzinfo=timezone.utc), datetime(2026, 11, 1, tzinfo=timezone.utc))


def test_report_book_and_caption():
    answered = alert(human_reply_at=NOW + timedelta(minutes=17), human_name='Тестовый Оператор', repeats=2)
    lost = alert(kind=rules.KIND_HANDOFF, detail=phrases.HANDED_OFF, client_text='=1+1', event_at=NOW - timedelta(days=1),
                 phone='olx-42')
    start, end = date(2026, 12, 13), date(2026, 12, 15)
    book = load_workbook(BytesIO(report.build([lost, answered], start, end, ALL_COVERED)))
    rows = list(book['Чаты'].iter_rows(values_only=True))
    assert rows[0][0] == 'Дата и время' and len(rows) == 3
    assert rows[1][8] == "'=1+1", 'слова водителя не должны стать формулой'
    assert rows[1][12:15] == ('не ответил', None, None)
    assert rows[2][:6] == (datetime(2026, 12, 15, 12, 46), '+7 700 555 02 02', 'Тестовый Водитель', 'Регистрация',
                           'Отказался регистрировать', 'отправил звонить по номеру')
    assert rows[2][11:15] == (2, datetime(2026, 12, 15, 13, 3), 17, 'Тестовый Оператор')
    assert rows[0][15:] == ('Чат', 'В самой Syntony') and rows[2][15:] == ('Открыть', 'Открыть')
    assert book['Чаты'].cell(row=3, column=16).hyperlink.target == rules.portal_chat_url(answered)
    assert book['Чаты'].cell(row=3, column=17).hyperlink.target == rules.chat_url(answered['conversation_id'])
    assert (rows[1][15], rows[1][16]) == (None, 'Открыть'), 'у чата без номера — только прямая ссылка'
    days = [row[1:] for row in book['По дням'].iter_rows(min_row=2, values_only=True)]
    assert days == [(0, 0, 0, 0, 0, 0), (0, 0, 1, 0, 1, 1), (1, 0, 0, 0, 1, 0)]
    caption = report.caption([lost, answered], start, end, ALL_COVERED)
    assert '13.12.2026 — 15.12.2026' in caption and 'Чатов: 2' in caption
    assert caption.endswith('Оператор так и не ответил: 1 из 2')
    assert report.caption([], end, end, ALL_COVERED).endswith('За этот период таких чатов нет.')
    assert report.file_name(end, end) == 'Отказы ИИ Syntony 15.12.2026.xlsx'


def test_days_without_data_are_blank_and_not_zero():
    """15.12.2026: за 1–14 декабря бот ответил «таких чатов нет», хотя данных за эти дни у него не было."""
    case = alert(event_at=datetime(2026, 12, 14, 8, 0, tzinfo=timezone.utc))
    book = load_workbook(BytesIO(report.build([case], date(2026, 12, 12), date(2026, 12, 16), COVERED)))
    days = [row[1:] for row in book['По дням'].iter_rows(min_row=2, values_only=True)]
    assert days == [(None,) * 6, (None,) * 6, (1, 0, 0, None, 1, 1), (0, 0, 0, 0, 0, 0), (0, 0, 0, 0, 0, 0)]


@pytest.mark.parametrize('start, end, covered, expected', [
    (date(2026, 12, 1), date(2026, 12, 10), COVERED,
     ['За эти дни данных нет: переписка Syntony хранится у нас с 14.12.2026.']),
    (date(2026, 12, 1), date(2026, 12, 14), COVERED,
     ['За этот период таких чатов нет.', 'Данные есть с 14.12.2026: более ранней переписки Syntony у нас нет.',
      '«Не ответил» считается с 15.12.2026.']),
    (date(2026, 12, 14), date(2026, 12, 14), COVERED,
     ['За этот период таких чатов нет.', '«Не ответил» считается с 15.12.2026.']),
    (date(2026, 12, 15), date(2026, 12, 15), COVERED, ['За этот период таких чатов нет.']),
    (date(2026, 12, 1), date(2026, 12, 14), history.Coverage(None, None),
     ['Прошлые дни ещё загружаются — повторите через несколько минут.']),
])
def test_empty_answer_says_whether_there_is_data(start, end, covered, expected):
    assert report.caption([], start, end, covered).split('\n\n', 1)[1].split('\n') == expected


def test_caption_with_cases_names_what_is_missing():
    text = report.caption([alert()], date(2026, 12, 1), date(2026, 12, 15), COVERED)
    assert text.endswith('Оператор так и не ответил: 1 из 1\n\n'
                         'Данные есть с 14.12.2026: более ранней переписки Syntony у нас нет.\n'
                         '«Не ответил» считается с 15.12.2026.')


# ── Команды бота ──────────────────────────────────────────────────────────────

TODAY = date(2026, 12, 15)


@pytest.mark.parametrize('argument, expected', [
    ('', (TODAY, TODAY)), ('14.12', (date(2026, 12, 14),) * 2),
    ('01.12 14.12', (date(2026, 12, 1), date(2026, 12, 14))),
    ('14.12.2026-01.12.2026', (date(2026, 12, 1), date(2026, 12, 14))),
    ('01.12 — 14.12', (date(2026, 12, 1), date(2026, 12, 14))),
    ('20.12', (date(2025, 12, 20),) * 2), ('01.12.26', (date(2026, 12, 1),) * 2),
    ('вчера', None), ('32.12', None), ('1 2 3', None), ('01.12 02.12 03.12', None),
])
def test_parse_period(argument, expected):
    assert bot.parse_period(argument, TODAY) == expected


class Markup:
    def __init__(self, row_width=1):
        self.rows = []

    def add(self, button):
        self.rows.append(button)


TYPES = SimpleNamespace(InlineKeyboardMarkup=Markup,
                        InlineKeyboardButton=lambda label, callback_data: (label, callback_data),
                        InputFile=lambda stream, filename: (stream.read(), filename))


class Dispatcher:
    def __init__(self):
        self.commands, self.callback = {}, None

    def message_handler(self, commands, state):
        assert state == '*'
        return lambda func: self.commands.setdefault(commands[0], func)

    def callback_query_handler(self, match, state):
        def wrap(func):
            self.callback = (match, func)
            return func
        return wrap


class Message:
    def __init__(self, chat_type='supergroup', args='', sender_chat=None, user=1):
        self.chat = SimpleNamespace(id=-100500, title='Отказы ИИ', type=chat_type)
        self.from_user = SimpleNamespace(id=user)
        self.sender_chat, self.args, self.replies, self.files, self.markup = sender_chat, args, [], [], None

    def get_args(self):
        return self.args

    async def reply(self, text, parse_mode=None, reply_markup=None):
        self.replies.append(text)
        self.markup = reply_markup

    async def reply_document(self, document, caption, parse_mode):
        self.files.append((document, caption))

    async def edit_reply_markup(self, reply_markup):
        self.markup = reply_markup


class BotDb:
    """База для команд: учётки по Telegram и «таблицы» в памяти."""

    roles = {1: 'super_admin', 2: 'admin', 3: 'operator'}

    def __init__(self):
        self.chats = {}

    def get_user(self, telegram_id):
        role = self.roles.get(telegram_id)
        return (telegram_id * 10, 'login', 'Имя', role) if role else None

    def _get_cursor(self):
        db = self

        class _Ctx:
            def __enter__(self):
                return db

            def __exit__(self, *exc):
                return False
        return _Ctx()


@pytest.fixture()
def commands(monkeypatch):
    db, dispatcher = BotDb(), Dispatcher()

    def add_chat(cursor, chat_id, title, user_id):
        new = chat_id not in cursor.chats
        cursor.chats.setdefault(chat_id, {'chat_id': chat_id, 'title': title, 'kinds': list(rules.KINDS),
                                          'last_error': None, 'by': user_id})
        return new

    def toggle(cursor, chat_id, kind):
        chat = cursor.chats.get(chat_id)
        if chat is None:
            return None
        chat['kinds'] = [item for item in chat['kinds'] if item != kind] if kind in chat['kinds'] else chat['kinds'] + [kind]
        return chat['kinds']

    monkeypatch.setattr(bot.store, 'add_chat', add_chat)
    monkeypatch.setattr(bot.store, 'get_chat', lambda cursor, chat_id: cursor.chats[chat_id])
    monkeypatch.setattr(bot.store, 'list_chats', lambda cursor: list(cursor.chats.values()))
    monkeypatch.setattr(bot.store, 'remove_chat', lambda cursor, chat_id: cursor.chats.pop(chat_id, None) is not None)
    monkeypatch.setattr(bot.store, 'toggle_kind', toggle)
    monkeypatch.setattr(bot.store, 'load_report', lambda cursor, start, end: [alert()] if end > NOW >= start else [])
    monkeypatch.setattr(bot.history, 'coverage', lambda cursor: ALL_COVERED)
    bot.register(dispatcher, db, TYPES, lambda role: role == 'super_admin')
    return SimpleNamespace(db=db, run=lambda name, message: asyncio.run(dispatcher.commands[name](message)),
                           press=lambda callback: asyncio.run(dispatcher.callback[1](callback)),
                           match=dispatcher.callback[0], names=set(dispatcher.commands))


def test_only_a_super_admin_may_use_the_commands(commands):
    assert commands.names == {'otkazy', 'otkazy_subscribe', 'otkazy_unsubscribe'}
    for name in commands.names:
        for user, answer in ((2, bot.TEXT_ONLY_SUPER_ADMIN), (3, bot.TEXT_ONLY_SUPER_ADMIN), (9, bot.TEXT_NOT_FOUND)):
            message = Message(user=user)
            commands.run(name, message)
            assert message.replies == [answer] and not message.files
    assert commands.db.chats == {}


def test_anonymous_group_admin_is_asked_to_show_up(commands):
    message = Message(sender_chat=SimpleNamespace(id=-100500))
    commands.run('otkazy_subscribe', message)
    assert message.replies == [bot.TEXT_ANONYMOUS] and commands.db.chats == {}


def test_subscribe_binds_the_group_and_shows_the_kinds(commands):
    message = Message()
    commands.run('otkazy_subscribe', message)
    assert 'Группа привязана' in message.replies[0]
    assert [label for label, _ in message.markup.rows] == ['✓ ' + rules.KIND_LABELS[kind] for kind in rules.KINDS]
    assert commands.db.chats[-100500]['by'] == 10
    again = Message()
    commands.run('otkazy_subscribe', again)
    assert 'Группа уже привязана' in again.replies[0]


def test_group_that_is_upgraded_while_being_bound_still_gets_the_answer(commands):
    """15.12.2026: только что созданная группа стала супергруппой между командой и ответом бота."""
    moved, sent = [], []

    class MigrateToChat(Exception):
        migrate_to_chat_id = -100777

    class Upgraded(Message):
        bot = None

        async def reply(self, text, parse_mode=None, reply_markup=None):
            raise MigrateToChat()

    async def send_message(chat_id, text, parse_mode, reply_markup):
        sent.append((chat_id, text))

    commands.db.migrate_telegram_chat_id = lambda old, new: moved.append((old, new))
    message = Upgraded()
    message.bot = SimpleNamespace(send_message=send_message)
    commands.run('otkazy_subscribe', message)
    assert moved == [(-100500, -100777)] and sent[0][0] == -100777 and 'Группа привязана' in sent[0][1]


def test_other_telegram_failure_is_not_taken_for_an_upgrade(commands):
    class Broken(Message):
        async def reply(self, text, parse_mode=None, reply_markup=None):
            raise ConnectionError()

    with pytest.raises(ConnectionError):
        commands.run('otkazy_subscribe', Broken())


def test_private_chat_is_never_bound(commands):
    commands.run('otkazy_subscribe', Message())
    message = Message(chat_type='private')
    commands.run('otkazy_subscribe', message)
    assert 'Отправьте /otkazy_subscribe в той группе' in message.replies[0] and 'Отказы ИИ' in message.replies[0]
    assert list(commands.db.chats) == [-100500]


def test_unsubscribe(commands):
    commands.run('otkazy_subscribe', Message())
    for expected in ('Группа отвязана', 'не была привязана'):
        message = Message()
        commands.run('otkazy_unsubscribe', message)
        assert expected in message.replies[0]


def _press(kind, message, user=1):
    answers = []

    async def answer(text=None, show_alert=False):
        answers.append(text)
    return SimpleNamespace(data=bot.CALLBACK_PREFIX + kind, message=message,
                           from_user=SimpleNamespace(id=user), answer=answer), answers


def test_kind_buttons_toggle_only_for_a_super_admin(commands):
    message = Message()
    commands.run('otkazy_subscribe', message)
    callback, answers = _press('handoff', message, user=2)
    commands.press(callback)
    assert answers == [bot.TEXT_ONLY_SUPER_ADMIN] and 'handoff' in commands.db.chats[-100500]['kinds']
    callback, answers = _press('handoff', message)
    assert commands.match(callback) and not commands.match(SimpleNamespace(data='ntl:r:1'))
    commands.press(callback)
    assert answers == ['Передал оператору — выключено'] and 'handoff' not in commands.db.chats[-100500]['kinds']
    assert ('Передал оператору — выключено', 'aialert:handoff') in message.markup.rows
    commands.db.chats.clear()
    callback, answers = _press('handoff', message)
    commands.press(callback)
    assert answers == ['Группа уже отвязана.']


def test_report_command(commands):
    message = Message(args='15.12.2026')
    commands.run('otkazy', message)
    (content, name), caption = message.files[0]
    assert name == 'Отказы ИИ Syntony 15.12.2026.xlsx' and content[:2] == b'PK' and 'Чатов: 1' in caption
    empty = Message(args='01.12.2026')
    commands.run('otkazy', empty)
    assert 'таких чатов нет' in empty.replies[0] and not empty.files
    wrong = Message(args='вчера')
    commands.run('otkazy', wrong)
    assert wrong.replies == [bot.TEXT_PERIOD]
    long = Message(args='01.12.2024 01.12.2026')
    commands.run('otkazy', long)
    assert 'слишком длинный' in long.replies[0]


def test_private_list_names_a_group_that_does_not_receive(commands):
    commands.run('otkazy_subscribe', Message())
    commands.db.chats[-100500].update(last_error='Forbidden: bot was kicked', last_error_at=NOW)
    message = Message(chat_type='private')
    commands.run('otkazy_subscribe', message)
    assert 'не доходит с 15.12, 12:46: Forbidden: bot was kicked' in message.replies[0]


# ── Связка в приложении ───────────────────────────────────────────────────────

def test_monolith_wires_the_alerts():
    """Слушатель переписки ставится всем ролям, поток — фоновым, молчание ИИ ищет только та, где бот;
    вебхук будит поток, а команды зовут правило супер-админа портала."""
    source = (ROOT / 'bot_schedule2.py').read_text(encoding='utf-8-sig')
    listener = source.index('syntony_chats_store.set_listener(syntony_alerts.capture)')
    blueprint = source.index('build_syntony_chats_blueprint(db=db, on_message=_syntony_alerts_kick)')
    assert listener < blueprint < source.index('syntony_chats_sync.start_worker(db)')
    assert 'if ROLE_RUNS_BACKGROUND and syntony_alerts.start_worker(db, watch=ROLE_RUNS_BOT):' in source
    # Прошлые дни заполняет один процесс — тот, где бот.
    history_at = source.index('syntony_alerts_history.start(db)')
    assert source.rindex('if ROLE_RUNS_BOT:', 0, history_at) > listener
    assert 'syntony_alerts_bot.register(dp, db, types, lambda role: _is_super_admin_role(role))' in source
    assert source.index('syntony_alerts_bot.register(') < source.index("@dp.message_handler(commands=['help']")
    schema_source = (ROOT / 'db' / 'schema.py').read_text(encoding='utf-8-sig')
    assert schema_source.index('self._init_syntony_chats_schema_tx(cursor)') \
        < schema_source.index('self._init_syntony_alerts_schema_tx(cursor)')
