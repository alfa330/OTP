# -*- coding: utf-8 -*-
"""Мост hh.kz: отклики кабинета работодателя → «Воронка найма» портала.

Зачем
-----
Владелец 23.11.2026: «по данному сайту нужно автоматизировать передачу откликов в icore в воронку найма». До этого
рекрутеры переносили отклики hh в портал руками: ФИО и телефон — набором (184 карточки за 18–20.11). API hh.ru отдаёт
отклики работодателю только с платным доступом к API и приложением, прошедшим модерацию, поэтому мост читает кабинет
так же, как его читает рекрутер на сайте, — под входом владельца (он вошёл в кабинет в браузере, мост живёт его
сессией).

Как устроено
------------
    hh.kz, кабинет работодателя ◄── раз в такт: счётчики откликов каждой вакансии (килобайт)
                                 ├─ счётчик сдвинулся — свежие отклики вакансии (выдача страницы «Отклики»)
                                 └─ новый отклик — его резюме и сопроводительное письмо (страница резюме из отклика)
    мост (VM шлюза) ── POST /api/hiring/hh/agent/push ──► портал: карточки в «Отклики» пула

Паузу до следующего опроса называет портал, и она случайная (владелец 23.11.2026: «добавь случайный тайминг в опросе
лидов а ночью от 45 мин до 2 часов»): днём (8–21 по Алматы) от 2 до 5 минут, ночью от 45 минут до 2 часов — мост
выдерживает её как есть. Раз в час он перечитывает список вакансий кабинета (страница «Вакансии»). В каждый такт — по
одному маленькому запросу счётчиков на вакансию; полную выдачу откликов (сотни килобайт) он берёт, только когда
счётчики сдвинулись. Портал отвечает исходом по каждому отклику и настройками: с какого момента отклики нужны (у
вакансии, которую включили позже, — свой момент) и какие вакансии нужны (остальные мост не читает вовсе).

Резюме и письмо
---------------
Владелец 23.11.2026: «надо бы сделать так что бы все резюме и письмо человека который обратился отобразились сразу в
карточке». Полное резюме (опыт, образование, «о себе») и сопроводительное письмо hh отдаёт только на странице резюме,
открытой из отклика, — и тогда отклик в hh становится «Просмотрен» (кандидат это видит, у рекрутеров в hh пропадает
отметка «новый»). Владелец выбрал это осознанно («Полное резюме и письмо»), поэтому мост открывает каждый новый отклик
один раз — один запрос, как рекрутер, открывший отклик. Контакты (email, адрес, дата рождения) из резюме не берутся:
телефон и так приходит в выдаче.

Два вида выдачи откликов (hh/1.6.0)
-----------------------------------
С вечера 26.11.2026 hh отдаёт выдачу откликов по-новому (вместе с «Воронкой подбора» — своими этапами вакансии):
кандидаты и резюме — словари {"ids": [...], "entities": {номер: запись}}, резюме связано с откликом номером резюме
(resumeId), а не номером темы. Мост hh/1.5.1 понимал только прежний список, видел в новой выдаче ноль откликов и молчал:
с 26.11 18:20 до 27.11 в воронку не пришёл ни один отклик hh (рекрутеры 27.11: «не доходят отклики»). Теперь читаются
оба вида, а незнакомый вид выдачи — беда сайта: портал узнаёт «ошибку», руководителям уходит тревога, а не тихий ноль.
Сменился разбор выдачи (LISTING_VERSION) — отпечатки счётчиков сбрасываются, и первый такт заново смотрит «Отклики» и
непустые этапы: отклики, которые прежний разбор пропустил, находятся сами (отданное помнится, повторы портал отсеет).

Поиск по базе резюме (hh/1.4.0)
-------------------------------
Владелец 25.11.2026: «поиск кандидатов по конкретной вакансии… с помощью ключевых слов с ИИ… обновление резюмешки в
момент просмотра через наш сайт». Портал раздаёт задания (hiring/hh_base.py), мост забирает их длинным опросом
POST /api/hiring/hh/agent/tasks в паузах между тактами — ответ приходит сразу, как появится задание:
  * поиск — страница поиска по базе /search/resume с параметрами портала (ключевые слова, регион, период), несколько
    страниц с паузой человека между ними; из выдачи — краткая карточка резюме (имён и контактов в выдаче нет);
  * резюме — страница резюме /resume/<хеш>: полное резюме без контактов (рекрутер открыл его у нас — свежая версия;
    сильный кандидат — для балла ИИ). После «Взять в работу» — ещё и ФИО, телефон и почта, если рекрутер уже открыл
    контакты на hh: кнопку «Открыть контакты» мост не нажимает никогда — hh подписывает её запрос настоящим щелчком
    мыши, и подделка подписи была бы обходом защиты (решение владельца 25.11.2026 — щелчок рекрутера на hh).

Фильтры поиска (hh/1.7.0)
-------------------------
Владелец 02.12.2026: «добавить возможность поиска по фильтрам как в их поиске». Портал шлёт фильтры вакансии теми же
параметрами, что страница поиска hh (статус поиска, тип занятости, формат работы, общий опыт, образование, возраст,
зарплата, пол, «только с указанным…» — label); у одного фильтра бывает несколько значений («Тип занятости 2»), и мост
передаёт их hh так же, как сама страница поиска, — параметр повторяется: employment_form=FULL&employment_form=PART_TIME.
Мост до 1.7.0 приводил каждое значение к строке и сломал бы такой поиск, поэтому портал шлёт списки только мосту от
1.7.0 (по версии в докладе), прежнему — одиночные значения.

Список вакансий и доступ к ним (hh/1.8.0)
-----------------------------------------
Владелец 04.12.2026: «почему не поступают отклики head hunter и почему не отображаются вакансии head hunter в
интеграции». С вечера 02.12 мост докладывал «вход в порядке, вакансий в опросе 0» и не нёс ни одного отклика. Проба из
контейнера 04.12 показала две причины сразу. Учётке моста в кабинете hh перестали быть видны вакансии компании: открыто
8 (numOfOpenVacancies, их видно и в публичном поиске hh), а у неё в «Моих вакансиях» — ни одной, и счётчики откликов по
ним hh ей отдаёт пустыми (counts: null). И hh сменил вид страницы «Вакансии»: список теперь не в vacanciesGroups.list, а
в группах vacanciesGroups.vacanciesGroupList[].vacanciesList — прежний разбор показал бы ноль и при вернувшемся доступе,
а незнакомый вид он молча принимал за «вакансий нет» (тот же сбой, что 26–27.11 с выдачей откликов).
Теперь читаются оба вида; когда вакансии видны, hh отдаёт один и тот же список в обоих (проба после выдачи доступа
04.12) — вакансия берётся один раз (hh/1.8.1: до этого 1.8.0 читал счётчики каждой дважды). Незнакомый вид списка, записи без номера или названия, «hh насчитал активные вакансии, а
списка нет» — ошибка сайта. «Ни одной видимой при открытых вакансиях компании» — своя беда no_access: портал пишет её в
«Интеграциях» и через 10 минут шлёт тревогу руководителям рекрутинга; мост проверяет снова через 15, потом раз в 30
минут. Доступ к вакансиям даёт тот, кто управляет менеджерами компании на hh. Поиск по базе резюме при этом работает:
ему вакансии не нужны. Порталу мост сообщает и число открытых вакансий компании (account.open_vacancies) — «Интеграции»
показывают, если учётке видна только часть.

Первый взгляд на вакансию
-------------------------
Вакансию, которую мост видит впервые (новую, вернувшуюся после того, как её не было видно, после сброса отпечатков), он
читает до общей отсечки, но отдаёт из неё только отклики не старше FIRST_SIGHT_NEW (6 часов), если ни разу не переносил
её откликов, и не старше FIRST_SIGHT_KNOWN (неделя), если переносил. «Переносил» — номера её откликов встретились в
выдаче, вакансия есть в памяти моста (carried — с 1.8.0) или в списке портала (вакансии, чьи отклики он получал: выдача
hh не показывает отданные отклики, которые рекрутер уже отклонил). Иначе вернувшийся доступ к вакансиям, которых мост
раньше не видел (юрист, сисадмин, маркетинг), высыпал бы в «Отклики» всё, что пришло на них с 23.11, — сотни карточек, —
и мост открыл бы каждое резюме: на hh эти отклики стали бы «Просмотрен» у чужого менеджера. Окно отсчитывается от конца
последнего полного прохода по кабинету (read_ok_at): вакансия, опубликованная, пока мост лежал (вход потерян, защита
сайта, сбой разбора), получает и отклики простоя, как в 1.7.0. Выход из беды «учётке не видно вакансий» (no_access_at,
переживает перезапуск) и запуск без отметки о проходе — окно ещё не переносившихся от «сейчас»: вакансии становятся
видны разом, и новые среди них не отличить от давно чужих. Пропущенное знакомой вакансией за неделю доходит. Отсечка
запоминается у вакансии (cutoffs в состоянии) и только сдвигается вперёд: не отданное при первом взгляде не всплывает и
позже. Что не перенесено, мост пишет в журнал предупреждением.

Автоотклик (hh/1.9.0)
--------------------
Владелец 07.12.2026: «Надо сделать так что бы интеграция передавала признак Автоотклик» — рекрутеры звонили кандидату,
а тот говорил, что не откликался. hh откликается сам за соискателя, который включил у себя автоотклики, если вакансия
их принимает (у «Оператора call-центра» принимает: vacancyFull.autoResponse.acceptAutoResponse). В кабинете работодателя
такой отклик помечен тегом: в выдаче откликов у кандидата tags[].type — AUTO_RESPONSE («Автоотклик») или
AUTO_RESPONSE_HH_PRO (автоотклик подписчика hh PRO, кабинет пишет «Хочет работать у вас»); так их рисует сам интерфейс
hh (код страницы «Отклики», 07.12). Мост отдаёт порталу этот тег полем auto_response, прочие теги (AWAITING_REPLY и
др.) не берёт. Владелец там же: «добавить возможность выключить получение авто откликов в настройках вакансии» — портал
называет такие вакансии (settings.auto_off); их автоотклики мост отдаёт без резюме (страницу не открывает — на hh
отклик остаётся непросмотренным), а портал карточку из них не заводит.

Владелец 11.12.2026: «Надо сделать так что бы у новых вакансий были отключены автоотклики дефолтно» — портал переносит
автоотклики только у вакансий, где руководитель выбрал «Переносить», и с hh/1.11.0 называет именно их (settings.auto_on).
Пока портал этот список присылает, резюме автоотклика мост открывает только у вакансий из него: у новой вакансии, которой
портал ещё не видел, — тоже нет, с первого же взгляда на неё. Прежний портал списка не шлёт — действует auto_off.

Прежние отклики закреплённой вакансии (hh/1.10.0)
--------------------------------------------------
Владелец 07.12.2026: «Нелинейные вакансии» воронки найма закрепляются за вакансией hh, и её отклики, пришедшие до
закрепления, тоже нужны — «И прежние, со дня открытия», но только после подтверждения: «выходило подтверждение с кол-вом
предыдущих откликов до подключения». Поэтому сначала портал даёт заданием count (как задания «Базы hh»): мост считает
по той же выдаче, сколько откликов с названного момента ещё не перенесено, — резюме не открывает. Подтвердили — портал
называет вакансию в ответе (settings.backfill: вакансия → с какого момента). Мост один раз на этот момент проходит её
«Отклики» и непустые папки этапов (отказов — нет) до названного момента, мимо общей отсечки и отсечки первого взгляда,
и отдаёт порталу всё, чего тот ещё не видел; что дочитано — помнит в состоянии (backfilled) и сообщает порталу в каждом
докладе, повторно не листает. Портал назвал момент раньше — мост дочитывает заново до него. Резюме таких откликов
открываются, как у новых: на hh они станут «Просмотрен» (об этом владельцу сказано).

Только включённые вакансии (hh/1.12.0)
--------------------------------------
Владелец 17.12.2026: «новые вакансии не попадали в воронку автоматически а только после включения и выбора вакансии» —
до этого новая вакансия hh шла в воронку сама, и за три дня в «Отклики» пришло больше шестисот водителей. Портал называет
вакансии, чьи отклики нужны (settings.on): мост читает только их. Новая вакансия попадает в список кабинета, который видит
руководитель в «Интеграциях», а её откликов мост не смотрит — ни счётчиков, ни выдачи, ни резюме: на hh они остаются
непросмотренными, пока её не включат. Включили — отклики с этой минуты, прежние — по кнопке (settings.backfill, как у
«Нелинейных вакансий»). Прежний портал списка не шлёт — действует settings.off, как раньше: новая читается сразу.

Что мост НЕ делает
------------------
Ничего не меняет в hh: только GET тех же адресов, что открывает страница рекрутера; кроме отметки «Просмотрен» у нового
отклика отклики остаются как были — неразобранными, на своих этапах. Контакты резюме из базы не открывает. Не ходит в
hh чаще одного запроса за раз, между запросами — случайная пауза 1,5–3,5 с, больше DAILY_REQUEST_CAP запросов в сутки не
делает (предохранитель от ошибки в коде). Переменные HTTPS_PROXY и подобные не читаются: наружу только через прокси из
настроек, как у моста «Касаний».

Что будет, если что-то лежит
----------------------------
  * вход потерян (вместо кабинета — страница входа) — портал узнаёт «нужен вход», руководителям рекрутинга уходит
    тревога, мост проверяет вход раз в полчаса. Лечится новым входом владельца и заменой файла сессии;
  * учётке моста не видно ни одной из открытых вакансий компании — портал узнаёт «нет доступа к вакансиям», та же
    тревога; мост смотрит список снова через 15 минут, дальше раз в полчаса;
  * hh не пускает (защита сайта) — то же, мост отступает на 15 минут, потом на полчаса и на час: стук в закрытую
    дверь — худшее, что можно сделать; прочие сбои hh — паузы 2, 5, 10 минут. Отступ не короче паузы портала: ночью
    hh не опрашивается чаще ночного правила и при сбоях;
  * портал не отвечает — отклики ждут в очереди моста: отданными они считаются только по ответу портала. Пока портал
    не ответил, мост стучится только к нему, hh не читает: в простой портала опрос hh не учащается.

Запуск
------
    python -m cdr_bridge.hh_bridge            рабочий режим (служба hh-bridge)
    python -m cdr_bridge.hh_bridge --once     один такт и выход
    python -m cdr_bridge.hh_bridge --check    проверить вход в hh и подпись на портале; откликов не отправляет

Настройки — окружение (или .env.codex.local при отладке):
    CDR_BRIDGE_PORTAL, CDR_AGENT_KEY_FILE | CDR_AGENT_PRIVATE_KEY, CDR_PORTAL_PROXY,
    CDR_PORTAL_CA_BUNDLE          — как у моста;
    HH_BRIDGE_SESSION_FILE        сессия hh: {"user_agent": "…", "cookies": [{name, value, domain, path, expires}]};
                                  hh обновляет часть cookie в ответах — мост дописывает их в этот же файл
    HH_BRIDGE_STATE_FILE          что мост уже отдал порталу (по умолчанию — рядом с файлом сессии)
    HH_BRIDGE_HOST                кабинет, https://almaty.hh.kz
    HH_BRIDGE_PROXY               прокси к hh.kz (по умолчанию тот же, что к порталу)
    HH_BRIDGE_INTERVAL_SECONDS    пауза, пока портал не назвал свою (180)
    HH_BRIDGE_HEARTBEAT_FILE      файл пульса для проверки живости контейнера (после такта и раз в 5 минут паузы)
    HH_BRIDGE_TASKS               задания поиска по базе резюме в паузах (1 по умолчанию; 0 — выключить)
"""

import argparse
import base64
import html as html_lib
import json
import logging
import os
import platform
import random
import re
import signal
import socket
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from cdr_bridge.agent import Bridge, _env_file_values  # noqa: E402

VERSION = 'hh/1.12.0'
log = logging.getLogger('cdr_bridge.hh_bridge')

PUSH_PATH = '/api/hiring/hh/agent/push'
TASKS_PATH = '/api/hiring/hh/agent/tasks'
# Длинный опрос заданий: портал держит запрос до стольких секунд, пока не появится задание.
TASKS_WAIT_SECONDS = 20.0
TASKS_PER_ROUND = 30
TASKS_BACKOFF_SECONDS = (15, 30, 60, 120, 300)
# Портал не знает заданий (старая версия) — проверить снова через час.
TASKS_MISSING_SECONDS = 3600.0
# Между страницами поиска — пауза человека, листающего выдачу.
SEARCH_PAGE_PAUSE_SECONDS = (4.0, 9.0)
SEARCH_PAGE_SIZE = 20
SEARCH_MAX_PAGES = 5
# Фоновое чтение резюме (для балла ИИ) — с паузой человека перед каждым; резюме, открытое рекрутером, — без неё.
BACKGROUND_RESUME_PAUSE_SECONDS = (6.0, 15.0)
# Фото кандидата (владелец 26.11.2026: «чтобы подтянулась и аватарка»): превью из выдачи поиска — адрес только под
# сессией кабинета (без неё hh отвечает 403, проба 26.11), поэтому его скачивает мост: сразу за страницей, как браузер
# рекрутера грузит картинки выдачи, — короткая пауза, раз на резюме (что уже отдано — в состоянии моста), не больше
# PHOTOS_PER_TASK за поиск. Портал хранит у себя и отдаёт сам.
PHOTO_PAUSE_SECONDS = (0.2, 0.7)
PHOTO_MAX_BYTES = 150 * 1024
PHOTO_TYPES = ('image/jpeg', 'image/png', 'image/webp')
PHOTO_PATH = re.compile(r'^/photo/[A-Za-z0-9_\-/]+\.(?:jpe?g|png|webp)(?:\?[A-Za-z0-9_=&\-.%]*)?$')
PHOTOS_PER_TASK = 100
PHOTOS_LIMIT = 20000
# Параметры страницы поиска, которые мост принимает от портала, — только поля формы поиска hh (фильтры — как на странице
# поиска hh, searchClusters).
SEARCH_PARAMS = ('text', 'area', 'search_period', 'order_by', 'pos', 'logic', 'exp_period', 'relocation', 'currency_code',
                 'ored_clusters', 'job_search_status', 'age_from', 'age_to', 'gender', 'salary_from', 'salary_to',
                 'employment_form', 'work_format', 'experience', 'education_level', 'label')
# Фильтры, у которых бывает несколько значений (hh/1.7.0): портал шлёт список, hh получает параметр несколько раз.
# Значение — код hh (буквы, цифры, «_»), не больше MULTI_VALUES штук: чужое в адрес поиска не попадёт.
MULTI_PARAMS = ('job_search_status', 'employment_form', 'work_format', 'experience', 'education_level', 'label')
MULTI_VALUES = 12
MULTI_VALUE = re.compile(r'^[A-Za-z0-9_]{1,40}$')
PORTAL_TIMEOUT = (10, 30)
SITE_TIMEOUT = (10, 40)
DEFAULT_HOST = 'https://almaty.hh.kz'

# Бережность к hh (владелец 23.11.2026: «максимально безопасно… чтобы не получить банов»). Паузу до следующего опроса
# называет портал, уже случайную: днём 2–5 минут, ночью 45 минут – 2 часа (hiring/rules.hh_poll_seconds) — мост её не
# разбавляет, иначе вышел бы за названные владельцем границы. Чаще минуты hh не опрашиваем, что бы ни назвал портал.
DEFAULT_INTERVAL_SECONDS = 180.0
MIN_INTERVAL_SECONDS = 60.0
MAX_INTERVAL_SECONDS = 3 * 3600.0
# Проверка живости контейнера ждёт пульс не реже раза в 15 минут, а ночная пауза — до двух часов: пока последний такт
# прошёл как надо, пульс обновляется и во время паузы.
HEARTBEAT_SECONDS = 300.0
# Беда с hh — отступить надолго, а не стучать: вход потерян — сам он не вернётся (нужен человек), проверка раз в
# полчаса; учётке не видно вакансий компании — доступ тоже даёт человек: 15 минут, дальше раз в полчаса; защита сайта не
# пускает — 15 минут, потом полчаса и час; прочие сбои hh — 2, 5, 10 минут. Отступ не короче паузы портала: ночное
# правило действует и при сбоях.
TROUBLE_PAUSES = {'login_required': (1800,), 'no_access': (900, 1800), 'blocked': (900, 1800, 3600),
                  'error': (120, 300, 600)}
PORTAL_BACKOFF_SECONDS = (5, 15, 30, 60, 120)
# Пауза между запросами к hh внутри такта — случайная, как у человека, листающего страницы.
REQUEST_PAUSE_SECONDS = (1.5, 3.5)
# Список вакансий кабинета перечитывается раз в час (новая вакансия попадёт в опрос не позже).
CATALOG_SECONDS = 3600
# Предохранитель от ошибки в коде: больше стольких запросов к hh за сутки (Алматы) мост не делает. Обычный день при
# трёх вакансиях — около тысячи маленьких запросов счётчиков.
DAILY_REQUEST_CAP = 3000
# Выдача откликов: 50 на страницу, порядок «по дате»; глубже десяти страниц не листаем.
PAGE_SIZE = 50
MAX_PAGES = 10
# Порядок «по дате» у hh почти строгий: страница, где все отклики старше отсечки на сутки, — последняя нужная.
ORDER_SLACK = timedelta(days=1)
# Отклик с резюме — до десятков килобайт текста: порция поменьше, чтобы доклад порталу оставался коротким.
PUSH_BATCH = 20
# Хеш резюме hh — только шестнадцатеричный: из него собирается адрес страницы, чужие символы в путь не попадают.
RESUME_HASH = re.compile(r'^[0-9a-f]{16,64}$')
# Потолки текста резюме: hh разрешает описание места работы до 4000 знаков; письмо и «о себе» — длиннее не бывает.
TEXT_LIMITS = {'description': 4000, 'about': 6000, 'letter': 10000, 'short': 300}
SEEN_LIMIT = 20000
# Версия разбора выдачи откликов. Другая в состоянии на диске — отпечатки счётчиков сбрасываются: прежний разбор мог
# «увидеть» сдвиг счётчиков, не найдя в выдаче ни одного отклика (так было 26–27.11.2026), и первый такт нового должен
# посмотреть выдачу заново.
LISTING_VERSION = 2
# Рекрутер в hh успевает перевести свежий отклик дальше по этапам («Телефонное интервью» у «Оператора call-центра» —
# 71 из 153 на 23.11.2026) раньше, чем мост его увидит в «Откликах». Поэтому, когда растёт счётчик этапа, мост смотрит
# и первую страницу его папки (имя папки — состояние строчными буквами). Отказы — нет: отклонённый в hh кандидат в
# пул рекрутеров не нужен.
WATCHED_STATES = ('CONSIDER', 'PHONE_INTERVIEW', 'ASSESSMENT', 'INTERVIEW', 'OFFER', 'HIRED')
SUMMARY_SECONDS = 600
CRASH_PAUSE_SECONDS = 30.0
# Первый взгляд на вакансию (см. «Первый взгляд на вакансию»): мост не переносил её откликов — берёт не старше 6 часов
# (новая вакансия попадает в опрос не позже чем через час с небольшим, ночью — до трёх часов), переносил — догоняет
# пропущенное за неделю (простой с 02.12.2026 19:45 — больше суток).
FIRST_SIGHT_NEW = timedelta(hours=6)
FIRST_SIGHT_KNOWN = timedelta(days=7)
CUTOFFS_LIMIT = 500

SESSION_OK, LOGIN_REQUIRED, BLOCKED, SITE_ERROR, NO_ACCESS = 'ok', 'login_required', 'blocked', 'error', 'no_access'


class SiteTrouble(Exception):
    """hh не отдал кабинет: kind — login_required (вход потерян) | blocked (защита сайта) | no_access (учётке не видно
    ни одной из открытых вакансий компании) | error (сбой); status — код ответа hh, если он был (404 у резюме — скрыто
    или удалено)."""

    def __init__(self, kind, message, status=None):
        super().__init__(message)
        self.kind = kind
        self.status = status


def _clamp_interval(value, default=DEFAULT_INTERVAL_SECONDS):
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return float(default)
    if seconds != seconds:  # NaN
        return float(default)
    return max(MIN_INTERVAL_SECONDS, min(MAX_INTERVAL_SECONDS, seconds))


def load_config():
    """Окружение важнее файла: на VM переменные ставит служба, файл нужен только при отладке."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    dev = _env_file_values(os.path.join(root, '.env.codex.local'))

    def value(key, default=''):
        return (os.environ.get(key) or dev.get(key) or default).strip()

    session_file = value('HH_BRIDGE_SESSION_FILE')
    default_state = os.path.join(os.path.dirname(session_file), 'hh-bridge-state.json') if session_file else ''
    return {
        'portal': value('CDR_BRIDGE_PORTAL').rstrip('/'),
        'key_file': value('CDR_AGENT_KEY_FILE'),
        'private_key': value('CDR_AGENT_PRIVATE_KEY'),
        'proxy': value('CDR_PORTAL_PROXY'),
        'ca_bundle': value('CDR_PORTAL_CA_BUNDLE'),
        'session_file': session_file,
        'state_file': value('HH_BRIDGE_STATE_FILE', default_state),
        'host': value('HH_BRIDGE_HOST', DEFAULT_HOST).rstrip('/'),
        'site_proxy': value('HH_BRIDGE_PROXY') or value('CDR_PORTAL_PROXY'),
        'interval': _clamp_interval(value('HH_BRIDGE_INTERVAL_SECONDS', str(DEFAULT_INTERVAL_SECONDS))),
        'heartbeat_file': value('HH_BRIDGE_HEARTBEAT_FILE'),
        'tasks': value('HH_BRIDGE_TASKS', '1').lower() not in ('0', 'false', 'no', 'off'),
    }


def _write_json_atomic(path, data):
    """Файл целиком или прежний: полуфайл после обрыва питания хуже старых данных."""
    tmp = '%s.tmp' % path
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), 'w', encoding='utf-8') as handle:
        json.dump(data, handle, ensure_ascii=False)
    os.replace(tmp, path)


# ─── Разбор того, что отдаёт hh (чистые функции) ──────────────────────────────

_STATE_RE = re.compile(r'<template[^>]*id="HH-Lux-InitialState"[^>]*>(.*?)</template>', re.S)


def initial_state(html_text):
    """Начальное состояние страницы кабинета (шаблон HH-Lux-InitialState) → словарь или None."""
    match = _STATE_RE.search(html_text or '')
    if not match:
        return None
    raw = match.group(1)
    for text in (raw, html_lib.unescape(raw)):
        try:
            state = json.loads(text)
        except ValueError:
            continue
        return state if isinstance(state, dict) else None
    return None


def _count(value):
    """Счёт из начального состояния hh (число или строка цифр: numOfOpenVacancies — '8') → int; иное — None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _vacancy_rows(groups):
    """Записи вакансий страницы «Вакансии» → список (пусто — []), незнакомый вид — None. Два вида: прежний —
    vacanciesGroups.list (записи подряд), с новой вёрсткой hh (проба 04.12.2026) — группы
    vacanciesGroups.vacanciesGroupList: [{"groupId": "all_vacancies", "vacanciesList": [записи]}]. Пустым считается
    только явно пустое (null, []); список другого типа, группа не словарём или без vacanciesList — незнакомый вид."""
    if not isinstance(groups, dict):
        return None
    rows, known = [], False
    if 'list' in groups:
        listing = groups['list']
        if listing is not None and not isinstance(listing, list):
            return None
        rows.extend(listing or [])
        known = True
    if 'vacanciesGroupList' in groups:
        group_list = groups['vacanciesGroupList']
        if group_list is not None and not isinstance(group_list, list):
            return None
        for group in group_list or []:
            if not isinstance(group, dict) or 'vacanciesList' not in group:
                return None
            listing = group['vacanciesList']
            if listing is not None and not isinstance(listing, list):
                return None
            rows.extend(listing or [])
        known = True
    return rows if known else None


def catalog_from_state(state):
    """Страница «Вакансии» → (кто вошёл, активные вакансии). Во «входе» — и сколько вакансий у компании открыто
    (open_vacancies, None — hh не сказал). SiteTrouble: это не кабинет работодателя (login_required); список в
    незнакомом виде (error) — тихий ноль хуже тревоги; учётке не видно ни одной из открытых вакансий компании
    (no_access) — доступ к ним даётся в кабинете hh."""
    if not isinstance(state, dict):
        raise SiteTrouble(SITE_ERROR, 'страница вакансий без начального состояния')
    if state.get('userType') != 'employer':
        raise SiteTrouble(LOGIN_REQUIRED, 'hh открыл страницу не работодателю (userType=%s)' % state.get('userType'))
    manager = state.get('employerManager') if isinstance(state.get('employerManager'), dict) else {}
    open_total = _count(state.get('numOfOpenVacancies'))
    account = {'manager': ' '.join(str(manager.get(key) or '').strip() for key in ('firstName', 'lastName')).strip() or None,
               'employer': state.get('employerName') or None,
               'employer_id': str(state.get('employerId') or '') or None,
               'open_vacancies': open_total}
    managed = state.get('managerVacancies')
    groups = managed.get('vacanciesGroups') if isinstance(managed, dict) else None
    rows = _vacancy_rows(groups)
    if rows is None:
        raise SiteTrouble(SITE_ERROR, 'список вакансий в незнакомом виде — hh поменял страницу «Вакансии»')
    # Видны вакансии — hh отдаёт один и тот же список дважды: в прежнем vacanciesGroups.list и в группах новой вёрстки
    # (проба 04.12.2026 после выдачи доступа: 8 и те же 8). Вакансия — один раз, иначе мост читал бы её счётчики дважды
    # за такт и к вечеру упирался бы в суточный предохранитель запросов к hh.
    vacancies, broken, numbered = [], 0, set()
    for item in rows:
        vacancy_id = _scalar(item.get('vacancyId')) if isinstance(item, dict) else None
        name = item.get('name') if isinstance(item, dict) else None
        if not vacancy_id or not vacancy_id.isdigit() or not isinstance(name, str) or not name.strip():
            broken += 1
            continue
        if vacancy_id in numbered:
            continue
        numbered.add(vacancy_id)
        status = item.get('status') if isinstance(item.get('status'), dict) else {}
        if status.get('archived') or status.get('disabled'):
            continue
        area = item.get('area') if isinstance(item.get('area'), dict) else {}
        negotiations = item.get('negotiations') if isinstance(item.get('negotiations'), dict) else {}
        vacancies.append({'id': vacancy_id, 'name': name.strip()[:200], 'area': area.get('name'),
                          'area_id': area.get('id'), 'responses': negotiations.get('responsesCount')})
    if broken and broken == len(rows):
        raise SiteTrouble(SITE_ERROR, 'в списке вакансий ни у одной записи нет номера и названия — hh поменял страницу '
                                      '«Вакансии»')
    if broken:
        # Остальные вакансии читаются; пропущенную «Интеграции» покажут сами: открытых у компании больше, чем видно.
        log.warning('в списке вакансий %d из %d записей без номера или названия — пропущены', broken, len(rows))
    active = _count(groups.get('activeVacanciesCount'))
    if active and not rows:
        raise SiteTrouble(SITE_ERROR, 'hh насчитал активных вакансий %d, а списка на странице нет — hh поменял страницу '
                                      '«Вакансии»' % active)
    if active and active > len(numbered):
        log.warning('в списке вакансий %d, а активных hh насчитал %d — список неполный', len(numbered), active)
    if not vacancies and open_total:
        raise SiteTrouble(NO_ACCESS, 'учётке «%s» на hh не видно ни одной из %d открытых вакансий компании — нужен доступ '
                                     'к ним в кабинете hh' % (account['manager'] or 'моста', open_total))
    return account, vacancies


def counts_fingerprint(payload):
    """Счётчики откликов вакансии по состояниям → строка: сдвинулась — пора читать выдачу. Учтены и непрочитанные."""
    counts = (payload or {}).get('counts') if isinstance(payload, dict) else None
    if not isinstance(counts, dict):
        raise SiteTrouble(SITE_ERROR, 'счётчики откликов без поля counts')
    return json.dumps({'total': counts.get('totalCandidatesByEmployerState'),
                       'unread': counts.get('totalUnreadCandidatesByEmployerState')}, sort_keys=True)


def _digits(value):
    return re.sub(r'\D', '', str(value)) if isinstance(value, (str, int)) and not isinstance(value, bool) else ''


def phone_masked(item):
    """Номер на hh спрятан: показ урезан («+7 776 622-», «…», звёздочки), а полного — ни в number, ни в raw. Так hh отдаёт
    телефон, пока контакты в этом кабинете не открыты — и у «без списания» тоже (проба 26.11: «+d ddd ddd-»)."""
    if not isinstance(item, dict):
        return False
    shown = item.get('formatted')
    return (isinstance(shown, str) and bool(shown.strip()) and len(_digits(shown)) < 10
            and len(_digits(item.get('number'))) < 5 and len(_digits(item.get('raw'))) < 10)


def phone_text(item):
    """Телефон hh → полный номер строкой или None. Целиком — в formatted или raw («+7 (701) 234-56-78», выдача откликов)
    либо кодом страны и города с местной частью в number. Урезанный показ («+7 776 622-») — НЕ номер: 26.11 мост hh/1.4.1
    склеивал из него код страны, код города и эти 7 цифр, и в карточки уходили чужие номера («+7 776 7776622»)."""
    if not isinstance(item, dict):
        return None
    for key in ('formatted', 'raw'):
        value = item.get(key)
        if isinstance(value, str) and len(_digits(value)) >= 10 and not re.search(r'[*•…xXхХ]|[-–]\s*$', value):
            return _clip(value, 40)
    local = _digits(item.get('number'))
    digits = _digits(item.get('country')) + _digits(item.get('city')) + local
    return '+' + digits if len(local) >= 5 and 10 <= len(digits) <= 15 else None


def _first(resume, field):
    """Поле резюме из выдачи откликов: [{"string": "…"}] → значение."""
    values = resume.get(field)
    if isinstance(values, list):
        values = values[0] if values else None
    if isinstance(values, dict):
        return values.get('string')
    return values


def _entries(value):
    """Записи выдачи hh в её порядке → [(номер или None, запись)]. Прежний вид — список; с 26.11.2026 —
    {"ids": [...], "entities": {номер: запись}} (порядок — по ids, записи, которых в ids нет, — следом). Пусто — [];
    незнакомый вид — None."""
    if value is None or value == [] or value == {}:
        return []
    if isinstance(value, list):
        return [(None, item) for item in value if isinstance(item, dict)]
    if isinstance(value, dict) and isinstance(value.get('entities'), dict):
        entities = {str(key): item for key, item in value['entities'].items() if isinstance(item, dict)}
        order = [str(key) for key in value['ids']] if isinstance(value.get('ids'), list) else []
        keys = list(dict.fromkeys([key for key in order if key in entities] + list(entities)))
        return [(key, entities[key]) for key in keys]
    return None


def _scalar(value):
    """Номер из выдачи (число или строка) → строка; всё остальное — None."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    return str(value).strip() or None


# Теги автоотклика у кандидата в выдаче (см. «Автоотклик»): подписка hh PRO — первой, она уточняет обычный автоотклик.
AUTO_RESPONSE_TAGS = ('AUTO_RESPONSE_HH_PRO', 'AUTO_RESPONSE')


def auto_response_of(candidate):
    """Тег автоотклика кандидата выдачи (tags[].type) или None: hh откликнулся за соискателя."""
    tags = candidate.get('tags') if isinstance(candidate, dict) else None
    types = {str(tag.get('type')) for tag in tags if isinstance(tag, dict)} if isinstance(tags, list) else set()
    return next((tag for tag in AUTO_RESPONSE_TAGS if tag in types), None)


def items_from_page(payload, vacancy):
    """Страница выдачи откликов → отклики для портала. Только отклики кандидатов (не наши приглашения). Выдача — в
    одном из двух видов (см. «Два вида выдачи откликов»): резюме находится по номеру темы (прежний вид) или по номеру
    резюме (новый). Незнакомый вид — SiteTrouble: тихий ноль откликов хуже тревоги."""
    block = (payload or {}).get('contactCenterCandidates') if isinstance(payload, dict) else None
    if not isinstance(block, dict):
        raise SiteTrouble(SITE_ERROR, 'выдача откликов без contactCenterCandidates')
    enriching = block.get('rawEnrichingData') if isinstance(block.get('rawEnrichingData'), dict) else {}
    old_resumes = enriching.get('resumes') if isinstance(enriching.get('resumes'), dict) else {}
    candidates = _entries(block.get('candidates'))
    listings = (_entries(old_resumes.get('resumes')), _entries(block.get('resumes')))
    if candidates is None or None in listings:
        raise SiteTrouble(SITE_ERROR, 'выдача откликов в незнакомом виде — hh поменял страницу «Отклики»')
    by_topic, by_resume = {}, {}
    for key, resume in listings[0] + listings[1]:
        topic = _scalar(resume.get('topicId'))
        if topic:
            by_topic[topic] = resume
        attributes = resume.get('_attributes') if isinstance(resume.get('_attributes'), dict) else {}
        for resume_id in {key, _scalar(attributes.get('id'))} - {None}:
            by_resume[resume_id] = resume

    def resume_of(candidate):
        return by_topic.get(_scalar(candidate['topicId'])) or by_resume.get(_scalar(candidate.get('resumeId')) or '')

    numbered = [candidate for _key, candidate in candidates if _scalar(candidate.get('topicId'))]
    if candidates and not numbered:
        raise SiteTrouble(SITE_ERROR, 'в выдаче откликов нет номеров тем — hh поменял страницу «Отклики»')
    if numbered and (by_topic or by_resume) and not any(resume_of(candidate) for candidate in numbered):
        raise SiteTrouble(SITE_ERROR, 'резюме в выдаче откликов не связываются с откликами — hh поменял страницу «Отклики»')
    items = []
    for candidate in numbered:
        if not str(candidate.get('initialTopicType') or 'RESPONSE').startswith('RESPONSE'):
            continue
        topic = _scalar(candidate['topicId'])
        resume = resume_of(candidate) or {}
        phone = resume.get('phone') if isinstance(resume.get('phone'), list) else []
        phone = phone[0] if phone and isinstance(phone[0], dict) else {}
        area = resume.get('area') if isinstance(resume.get('area'), list) else []
        area = area[0] if area and isinstance(area[0], dict) else {}
        attributes = resume.get('_attributes') if isinstance(resume.get('_attributes'), dict) else {}
        items.append({
            'topic_id': topic,
            'vacancy_id': str(candidate.get('vacancyId') or vacancy['id']),
            'vacancy_name': vacancy.get('name'),
            'responded_at': candidate.get('creationTime'),
            'last_name': _first(resume, 'lastName'),
            'first_name': _first(resume, 'firstName'),
            'middle_name': _first(resume, 'middleName'),
            'phone': phone_text(phone),
            'city': area.get('trl') or None,
            'resume_hash': attributes.get('hash'),
            'auto_response': auto_response_of(candidate),
        })
    return items


def _value(field):
    """Поле страницы резюме: часть полей обёрнута в {value, type, block, _attributes}, часть — нет."""
    if isinstance(field, dict) and 'value' in field and 'type' in field:
        return field['value']
    return field


def _clip(value, limit):
    """Текст резюме: строки и переносы сохраняются, края и пустые хвосты строк — нет; длиннее limit — обрезается."""
    if value is None or isinstance(value, (dict, list, bool)):
        return None
    text = '\n'.join(line.rstrip() for line in str(value).replace('\r\n', '\n').replace('\r', '\n').split('\n')).strip()
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text[:limit] or None


def _strings(value):
    """[{"string": "full"}, …] или ["full", …] → ["full", …]."""
    out = []
    for item in value if isinstance(value, list) else []:
        text = item.get('string') or item.get('id') if isinstance(item, dict) else item
        if isinstance(text, (str, int)) and str(text).strip():
            out.append(str(text).strip()[:TEXT_LIMITS['short']])
    return out


def _education(items):
    short = TEXT_LIMITS['short']
    out = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict):
            year = item.get('year')
            out.append({'name': _clip(item.get('name'), short), 'organization': _clip(item.get('organization'), short),
                        'result': _clip(item.get('result'), short),
                        'year': year if isinstance(year, int) and not isinstance(year, bool) else None})
    return [item for item in out if item['name'] or item['organization'] or item['result']]


def resume_from_state(state, resume_hash):
    """Страница резюме, открытая из отклика → (резюме без контактов, сопроводительное письмо или None). Коды hh
    (занятость, переезд, уровень языка) уходят как есть — подписи им даёт портал."""
    resume = (state or {}).get('resume') if isinstance(state, dict) else None
    if not isinstance(resume, dict):
        raise SiteTrouble(SITE_ERROR, 'страница резюме без резюме')
    short = TEXT_LIMITS['short']

    def field(name):
        return _value(resume.get(name))

    def title_of(name):
        value = field(name)
        return _clip(value.get('title') or value.get('trl'), short) if isinstance(value, dict) else None

    salary = field('salary')
    total = field('totalExperience')
    experience = []
    for item in field('experience') or []:
        if not isinstance(item, dict):
            continue
        interval = item.get('interval') if isinstance(item.get('interval'), dict) else {}
        experience.append({
            'company': _clip(item.get('companyName'), short), 'area': _clip(item.get('companyAreaTitle'), short),
            'position': _clip(item.get('position'), short), 'start': _clip(item.get('startDate'), 10),
            'end': _clip(item.get('endDate'), 10), 'description': _clip(item.get('description'), TEXT_LIMITS['description']),
            'years': interval.get('years'), 'months': interval.get('months')})
    languages = [{'title': _clip(item.get('title'), short), 'degree': _clip(item.get('degree'), 20)}
                 for item in field('language') or [] if isinstance(item, dict) and item.get('title')]
    skills = _strings(field('keySkills')) or [str(item.get('name')).strip()[:short] for item in field('advancedKeySkills') or []
                                               if isinstance(item, dict) and item.get('name')]
    age = field('age')
    out = {
        'title': _clip(field('title'), short),
        'salary': ({'amount': salary.get('amount'), 'currency': _clip(salary.get('currency'), 8)}
                   if isinstance(salary, dict) and isinstance(salary.get('amount'), int) else None),
        'age': age if isinstance(age, int) and not isinstance(age, bool) else None,
        'gender': _clip(field('gender'), 20),
        'area': title_of('area'),
        'metro': title_of('metro'),
        'citizenship': [_clip(item.get('title'), short) for item in field('citizenship') or []
                        if isinstance(item, dict) and item.get('title')],
        'relocation': _clip(field('relocation'), 40),
        'business_trips': _clip(field('businessTripReadiness'), 40),
        'travel_time': _clip(field('travelTime'), 40),
        'employment': _strings(field('employment')),
        'schedule': _strings(field('workSchedule')),
        'formats': _strings(field('workFormats')),
        'experience_total': ({'years': total.get('years'), 'months': total.get('months')} if isinstance(total, dict) else None),
        'experience': experience[:30],
        'education_level': _clip(field('educationLevel'), 40),
        'education': _education(field('primaryEducation'))[:15],
        'courses': (_education(field('additionalEducation')) + _education(field('attestationEducation')))[:30],
        'languages': languages[:10],
        'key_skills': skills[:60],
        'about': _clip(field('skills'), TEXT_LIMITS['about']),
        'driver_license': _strings(field('driverLicenseTypes')),
        'has_vehicle': field('hasVehicle') if isinstance(field('hasVehicle'), bool) else None,
        'medical_book': field('hasMedicalBook') if isinstance(field('hasMedicalBook'), bool) else None,
    }
    letters = ((state.get('employerNegotiations') or {}).get('responseLetters') or {}) \
        if isinstance(state.get('employerNegotiations'), dict) else {}
    letter = letters.get(resume_hash) if isinstance(letters, dict) else None
    if letter is None and isinstance(letters, dict) and len(letters) == 1:
        letter = next(iter(letters.values()))
    return out, _clip(letter, TEXT_LIMITS['letter'])


def _from_list(raw, field):
    """Поле краткой карточки поиска: [{"string": …}] → значение (как _first у выдачи откликов)."""
    values = raw.get(field)
    value = values[0] if isinstance(values, list) and values else None
    return value.get('string') if isinstance(value, dict) else value


def _epoch_ms(value):
    """Миллисекунды эпохи hh → ISO UTC; мусор — None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    try:
        return datetime.fromtimestamp(value / 1000.0, timezone.utc).isoformat(timespec='seconds')
    except (OverflowError, OSError, ValueError):
        return None


def _access(status, opened=False):
    """Контакты резюме для работодателя: opened — уже открыты, free — доступны без списания (кандидат общался с
    компанией), closed — откроются только за контакт из доступа к базе."""
    status = str(status or '').upper()
    if opened:
        return 'opened'
    if status == 'AVAILABLE_WITHOUT_SPEND':
        return 'free'
    if status.startswith('DENIED'):
        return 'closed'
    if 'OPEN' in status:
        return 'opened'
    return None


def _search_name(raw):
    """Имя кандидата из выдачи поиска: hh показывает его только у резюме, чьи контакты доступны без списания или уже
    открыты (проба 26.11: 3 из 20, у закрытых — пусто). → {last_name, first_name, middle_name} или None."""
    names = {key: _clip(_from_list(raw, field), 80)
             for key, field in (('last_name', 'lastName'), ('first_name', 'firstName'), ('middle_name', 'middleName'))}
    return names if names['last_name'] or names['first_name'] else None


def photo_path(photo_urls):
    """Превью фото из photoUrls выдачи или страницы резюме ([{avatar, preview, big, large, …}]) → путь на hh или None.
    Превью (не 40-пиксельный avatar) — чтобы на карточке и на экранах с плотными пикселями фото не мылилось."""
    for entry in photo_urls if isinstance(photo_urls, list) else []:
        if not isinstance(entry, dict):
            continue
        for key in ('preview', 'avatar'):
            value = entry.get(key)
            if isinstance(value, str) and PHOTO_PATH.match(value):
                return value
    return None


def names_only(contacts):
    """Из разобранных контактов — только ФИО (телефон и почта порталу нужны лишь после «Взять в работу»)."""
    if not isinstance(contacts, dict):
        return None
    names = {key: contacts.get(key) for key in ('last_name', 'first_name', 'middle_name')}
    return names if names['last_name'] or names['first_name'] else None


def found_from_search(raw):
    """Резюме из выдачи поиска по базе → краткая карточка для портала или None. Контактов в выдаче портал не берёт; имя —
    если hh его показал (владелец 26.11.2026: «чтобы в карточках отображались имена кандидатов, а не вакансия»)."""
    if not isinstance(raw, dict):
        return None
    attributes = raw.get('_attributes') if isinstance(raw.get('_attributes'), dict) else {}
    resume_hash = str(attributes.get('hash') or '')
    if not RESUME_HASH.match(resume_hash):
        return None
    short = TEXT_LIMITS['short']
    area = raw.get('area') if isinstance(raw.get('area'), list) else []
    area = area[0] if area and isinstance(area[0], dict) else {}
    salary = raw.get('salary') if isinstance(raw.get('salary'), list) else []
    salary = salary[0] if salary and isinstance(salary[0], dict) else {}
    experience = []
    for item in (raw.get('shortExperience') if isinstance(raw.get('shortExperience'), list) else [])[:8]:
        if isinstance(item, dict):
            experience.append({'company': _clip(item.get('companyName'), short), 'position': _clip(item.get('position'), short),
                               'start': _clip(item.get('startDate'), 10), 'end': _clip(item.get('endDate'), 10)})
    status = raw.get('jobSearchStatus') if isinstance(raw.get('jobSearchStatus'), list) else []
    status = ((status[0] or {}).get('jobSearchStatus') or {}) if status and isinstance(status[0], dict) else {}
    topics = raw.get('lastTopic') if isinstance(raw.get('lastTopic'), list) else []
    topic = topics[0] if topics and isinstance(topics[0], dict) else None
    opening = raw.get('resumeContactsOpening') if isinstance(raw.get('resumeContactsOpening'), dict) else {}
    total = _from_list(raw, 'totalExperience')
    age = _from_list(raw, 'age')
    return {
        'hash': resume_hash, 'resume_id': str(attributes.get('id') or '') or None,
        'title': _clip(_from_list(raw, 'title'), short),
        'age': age if isinstance(age, int) and not isinstance(age, bool) else None,
        'gender': _clip(_from_list(raw, 'gender'), 20),
        'area': _clip(area.get('trl'), short),
        'salary': ({'amount': salary.get('amount'), 'currency': _clip(salary.get('currency'), 8)}
                   if isinstance(salary.get('amount'), int) else None),
        'experience_months': total if isinstance(total, int) and not isinstance(total, bool) else None,
        'experience': experience,
        'skills': _strings(raw.get('keySkills'))[:40],
        'job_status': _clip(status.get('name'), 40),
        'online': raw.get('isOnline') is True,
        'last_activity_at': _clip(raw.get('lastActivityTime'), 40),
        'updated_at': _epoch_ms(attributes.get('updated') or attributes.get('lastEditTime')),
        'access': _access(opening.get('viewStatus')),
        'topic': ({'vacancy_id': str(topic.get('vacancyId') or ''), 'topic_id': str(topic.get('topicId') or ''),
                   'type': _clip(topic.get('initialTopicType'), 40), 'at': _clip(topic.get('creationTime'), 40)}
                  if topic else None),
        'name': _search_name(raw),
        # Адрес превью фото — мосту, чтобы скачать картинку; порталу уходят уже байты (photo), сам адрес — нет.
        'photo_path': photo_path(raw.get('photoUrls')),
    }


def search_from_state(state):
    """Страница поиска по базе резюме → (резюме выдачи, всего найдено hh). SiteTrouble — не поиск работодателя."""
    if not isinstance(state, dict):
        raise SiteTrouble(SITE_ERROR, 'страница поиска без начального состояния')
    if state.get('userType') != 'employer':
        raise SiteTrouble(LOGIN_REQUIRED, 'hh открыл поиск не работодателю (userType=%s)' % state.get('userType'))
    result = state.get('resumeSearchResult')
    if not isinstance(result, dict):
        raise SiteTrouble(SITE_ERROR, 'страница поиска без resumeSearchResult')
    total = (result.get('stats') or {}).get('totalResults') if isinstance(result.get('stats'), dict) else None
    items = [item for item in (found_from_search(raw) for raw in result.get('resumes') or []) if item]
    return items, (total if isinstance(total, int) and not isinstance(total, bool) else None)


def contacts_from_state(state):
    """ФИО, телефоны и почта со страницы резюме — только если hh их показал (контакты открыты или кандидат общался с
    компанией). Иначе None."""
    resume = (state or {}).get('resume') if isinstance(state, dict) else None
    if not isinstance(resume, dict):
        return None
    def name(field):
        value = _value(resume.get(field))
        if isinstance(value, list):   # в JSON резюме (/shards/resume) имя — [{"string": "…"}]
            value = _strings(value)[0] if _strings(value) else None
        return _clip(value, 80)

    names = {key: name(field) for key, field in (('last_name', 'lastName'), ('first_name', 'firstName'),
                                                  ('middle_name', 'middleName'))}
    phones, hidden = [], False
    for item in _value(resume.get('phone')) or []:
        text = phone_text(item)
        if text and text not in phones:
            phones.append(text)
        hidden = hidden or phone_masked(item)
    email = _value(resume.get('email'))
    email = _clip(email, 120) if isinstance(email, str) and '@' in email else None
    if not (any(names.values()) or phones or email):
        return None
    # phones_hidden — номер есть, но в этом кабинете hh его не показывает: рекрутер вставит его в iCORE сам.
    return dict(names, phones=phones[:5], email=email, phones_hidden=hidden and not phones)


def access_from_state(state):
    resume = (state or {}).get('resume') if isinstance(state, dict) else None
    if not isinstance(resume, dict):
        return None
    opening = resume.get('resumeContactsOpening') if isinstance(resume.get('resumeContactsOpening'), dict) else {}
    return _access(opening.get('viewStatus'), opened=resume.get('openedContacts') is True)


def parse_moment(value):
    """ISO-время hh или портала → aware datetime (UTC) или None."""
    text = str(value or '').strip()
    if not text:
        return None
    if len(text) >= 5 and text[-5] in '+-' and text[-3] != ':':
        text = text[:-2] + ':' + text[-2:]
    try:
        moment = datetime.fromisoformat(text.replace('Z', '+00:00'))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone(timedelta(hours=5)))   # без пояса — время Алматы, как у портала
    return moment.astimezone(timezone.utc)


# ─── Кабинет hh ───────────────────────────────────────────────────────────────

class Site:
    """Кабинет работодателя hh.kz под сессией владельца. Только GET и только по одному запросу за раз."""

    def __init__(self, config, http=None, sleep=time.sleep, clock=time.time):
        self.host = config['host']
        self.session_file = config['session_file']
        self.http = http or self._build_http(config)
        self.sleep = sleep
        self.clock = clock
        self.user_agent = ''
        self._cookie_marks = None
        self._day = None
        self.requests_today = 0
        self.load_session()

    def _count_request(self):
        """Суточный предохранитель (DAILY_REQUEST_CAP): сутки — по Алматы."""
        day = datetime.fromtimestamp(self.clock(), timezone(timedelta(hours=5))).date()
        if day != self._day:
            self._day, self.requests_today = day, 0
        if self.requests_today >= DAILY_REQUEST_CAP:
            raise SiteTrouble(SITE_ERROR, 'суточный предел запросов к hh (%d) исчерпан — продолжу завтра'
                              % DAILY_REQUEST_CAP)
        self.requests_today += 1

    @staticmethod
    def _build_http(config):
        http = requests.Session()
        http.trust_env = False
        if config.get('site_proxy'):
            http.proxies = {'http': config['site_proxy'], 'https': config['site_proxy']}
        return http

    def load_session(self):
        """Cookie и браузер, в котором владелец вошёл в кабинет. Без файла сессии мост не стартует."""
        if not self.session_file:
            raise ValueError('не задан файл сессии hh (HH_BRIDGE_SESSION_FILE)')
        try:
            with open(self.session_file, encoding='utf-8') as handle:
                data = json.load(handle)
        except (OSError, ValueError) as exc:
            raise ValueError('файл сессии hh %s не читается: %s' % (self.session_file, exc))
        cookies = data.get('cookies') if isinstance(data, dict) else None
        if not cookies:
            raise ValueError('в файле сессии hh нет cookie')
        self.user_agent = str(data.get('user_agent') or '').strip() or 'Mozilla/5.0'
        self.http.cookies.clear()
        for cookie in cookies:
            if not isinstance(cookie, dict) or not cookie.get('name'):
                continue
            expires = cookie.get('expires')
            self.http.cookies.set(cookie['name'], str(cookie.get('value') or ''), domain=cookie.get('domain') or '',
                                  path=cookie.get('path') or '/', secure=bool(cookie.get('secure', True)),
                                  expires=int(expires) if isinstance(expires, (int, float)) and expires > 0 else None,
                                  rest={'HttpOnly': None} if cookie.get('httpOnly') else {})
        self._cookie_marks = self._marks()

    def _marks(self):
        return sorted((c.name, c.domain, c.path, c.value) for c in self.http.cookies)

    def save_session(self):
        """hh обновляет часть cookie в ответах (защита сайта, _xsrf): дописать их в файл, чтобы перезапуск не терял."""
        marks = self._marks()
        if marks == self._cookie_marks:
            return False
        cookies = [{'name': c.name, 'value': c.value, 'domain': c.domain, 'path': c.path, 'secure': bool(c.secure),
                    'expires': c.expires, 'httpOnly': c.has_nonstandard_attr('HttpOnly')} for c in self.http.cookies]
        _write_json_atomic(self.session_file, {'user_agent': self.user_agent, 'cookies': cookies,
                                               'saved_at': datetime.now(timezone.utc).isoformat(timespec='seconds')})
        self._cookie_marks = marks
        return True

    def _get(self, path, params=None, json_body=True, referer=None):
        headers = {'User-Agent': self.user_agent, 'Accept-Language': 'ru-RU,ru;q=0.9',
                   'Referer': referer or (self.host + '/employer/vacancies')}
        if json_body:
            headers.update({'Accept': 'application/json', 'X-Requested-With': 'XMLHttpRequest'})
        else:
            headers['Accept'] = 'text/html,application/xhtml+xml'
        self._count_request()
        try:
            response = self.http.get(self.host + path, params=params or {}, headers=headers, timeout=SITE_TIMEOUT,
                                     allow_redirects=True)
        except requests.RequestException as exc:
            raise SiteTrouble(SITE_ERROR, 'hh не ответил: %s' % type(exc).__name__)
        finally:
            self.sleep(random.uniform(*REQUEST_PAUSE_SECONDS))
        final = urlsplit(response.url or '').path
        if final.startswith('/account/login') or final.startswith('/auth'):
            raise SiteTrouble(LOGIN_REQUIRED, 'hh отправил на страницу входа')
        server = (response.headers.get('Server') or '').lower()
        if response.status_code in (401, 403, 429, 503) and ('ddos-guard' in server or 'ddos-guard' in (response.text or '')[:3000].lower()):
            raise SiteTrouble(BLOCKED, 'защита hh не пускает (%d)' % response.status_code)
        if response.status_code in (401, 403):
            raise SiteTrouble(LOGIN_REQUIRED, 'hh ответил %d — кабинет закрыт' % response.status_code)
        if response.status_code != 200:
            raise SiteTrouble(SITE_ERROR, 'hh ответил %d на %s' % (response.status_code, path), status=response.status_code)
        if not json_body:
            return response.text
        try:
            return response.json()
        except ValueError:
            raise SiteTrouble(SITE_ERROR, 'hh вернул не JSON на %s' % path)

    def catalog(self):
        """(кто вошёл, активные вакансии) — страница «Вакансии» кабинета."""
        return catalog_from_state(initial_state(self._get('/employer/vacancies', json_body=False)))

    def counts(self, vacancy_id):
        return counts_fingerprint(self._get('/shards/employer/candidates/counts', {'vacancyId': vacancy_id}))

    def responses(self, vacancy, page, collection=None):
        """Страница выдачи «по дате»: без collection — папка «Отклики», иначе папка этапа (phone_interview и т. п.)."""
        params = {'vacancyId': vacancy['id'], 'order': 'DATE', 'page': page}
        if collection:
            params['collection'] = collection
        return items_from_page(self._get('/shards/employer/vacancyresponses/candidates_list', params), vacancy)

    def resume(self, item):
        """Резюме и письмо отклика — страница резюме, открытая из отклика (в hh он после этого «Просмотрен»)."""
        resume_hash = str(item.get('resume_hash') or '')
        if not RESUME_HASH.match(resume_hash):
            raise SiteTrouble(SITE_ERROR, 'у отклика нет хеша резюме')
        page = self._get('/resume/%s' % resume_hash, {'vacancyId': item['vacancy_id'], 't': item['topic_id']},
                         json_body=False)
        return resume_from_state(initial_state(page), resume_hash)

    def search(self, params, page):
        """Страница поиска по базе резюме (как её открывает рекрутер) → (резюме выдачи, всего найдено). Фильтр с
        несколькими значениями — повтором параметра, как у самой страницы поиска hh."""
        query = []
        for key in SEARCH_PARAMS:
            value = params.get(key)
            if isinstance(value, list):
                query.extend((key, item) for item in value)
            elif value not in (None, ''):
                query.append((key, value))
        if page:
            query.append(('page', page))
        referer = self.host + '/search/resume' if page else self.host + '/employer/vacancies'
        return search_from_state(initial_state(self._get('/search/resume', query, json_body=False, referer=referer)))

    def base_resume(self, resume_hash):
        """Резюме из базы — страница резюме, открытая из поиска → (резюме без контактов, контакты-или-None, доступ к
        контактам, путь превью фото-или-None). Контакты hh показывает только открытые: кнопку «Открыть контакты» мост не
        трогает."""
        if not RESUME_HASH.match(str(resume_hash or '')):
            raise SiteTrouble(SITE_ERROR, 'неверный хеш резюме')
        state = initial_state(self._get('/resume/%s' % resume_hash, {'hhtmFrom': 'resume_search_result'},
                                        json_body=False, referer=self.host + '/search/resume'))
        resume, _letter = resume_from_state(state, resume_hash)
        page = (state or {}).get('resume') if isinstance(state, dict) else None
        photo = photo_path(_value(page.get('photoUrls'))) if isinstance(page, dict) else None
        return resume, contacts_from_state(state), access_from_state(state), photo

    def photo(self, path, referer=None):
        """Превью фото кандидата → (тип, байты) или None. Не страница: беда с картинкой (не тот ответ, обрыв) — просто
        без фото, мост не отступает. Пауза — короткая, как у браузера, грузящего картинки выдачи."""
        if not PHOTO_PATH.match(str(path or '')):
            return None
        self._count_request()
        try:
            response = self.http.get(self.host + path, headers={
                'User-Agent': self.user_agent, 'Accept-Language': 'ru-RU,ru;q=0.9',
                'Accept': 'image/avif,image/webp,image/apng,image/*,*/*;q=0.8',
                'Referer': referer or (self.host + '/search/resume')}, timeout=SITE_TIMEOUT, allow_redirects=False)
        except requests.RequestException:
            return None
        finally:
            self.sleep(random.uniform(*PHOTO_PAUSE_SECONDS))
        content_type = str(response.headers.get('Content-Type') or '').split(';')[0].strip().lower()
        data = response.content or b''
        if response.status_code != 200 or content_type not in PHOTO_TYPES or not 0 < len(data) <= PHOTO_MAX_BYTES:
            return None
        return content_type, data


def grown_states(previous, current):
    """Этапы из WATCHED_STATES, у которых счётчик вырос (previous None — первый взгляд: все непустые)."""
    now_total = (json.loads(current).get('total') or {}) if current else {}
    before_total = (json.loads(previous).get('total') or {}) if previous else None
    grown = []
    for state in WATCHED_STATES:
        count = now_total.get(state) or 0
        if count and (before_total is None or count > (before_total.get(state) or 0)):
            grown.append(state)
    return grown


# ─── Мост ─────────────────────────────────────────────────────────────────────

class HhBridge:
    def __init__(self, config, site=None, portal_session=None, clock=time.time):
        self.config = config
        self.portal = config['portal']
        self.session = portal_session or Bridge._build_session(config)
        self.signer = Bridge._build_signer(config)
        self.site = site if site is not None else Site(config)
        self.clock = clock
        self.agent_id = '%s-%d' % (socket.gethostname()[:60], os.getpid())
        self.interval = _clamp_interval(config.get('interval'))
        self.stop_event = threading.Event()
        # Что сказал портал: с какого момента отклики нужны и какие вакансии выключены. Пока не спросили — None.
        self.since = None
        self.vacancy_since = {}        # вакансии, включённые позже общей отсечки: id → с какого момента
        self.off = set()
        self.on = None                 # вакансии, чьи отклики портал ждёт (портал с hh/1.12.0); None — не сказал
        self.auto_off = set()          # вакансии, чьи автоотклики портал не переносит (портал с hh/1.9.0)
        self.auto_on = None            # вакансии, чьи автоотклики портал переносит (портал с hh/1.11.0); None — не сказал
        self.portal_carried = set()    # вакансии, чьи отклики портал от моста уже получал (портал с hh/1.8.0)
        self.backfill = {}             # вакансия → с какого момента дочитать её прежние отклики (портал с hh/1.10.0)
        self.account = None
        self.vacancies = None
        self.catalog_at = None
        self.catalog_unsent = False    # список вакансий перечитан, а портал его ещё не получил
        self.trouble = None            # (kind, текст) — беда со входом или сайтом
        self.trouble_count = 0
        self.portal_failures = 0
        self.healthy = False           # последний такт прошёл как надо — пульс можно обновлять и в паузе
        self.pending = []              # отклики, которые портал ещё не подтвердил
        self.state = self._load_state()
        self._summary_at = None
        self._sent = 0
        self._outcomes = {}
        # Задания поиска по базе резюме (hh/1.4.0): забираются длинным опросом в паузах; результаты — очередью до ответа
        # портала.
        self.tasks_enabled = bool(config.get('tasks'))
        self.done_queue = []
        self.tasks_failures = 0
        self.tasks_resume_at = 0.0
        self._tasks_done = 0

    # ── состояние на диске ───────────────────────────────────────────────────

    def _load_state(self):
        """Что уже отдано порталу, отпечатки счётчиков вакансий и очередь, которую портал ещё не подтвердил: очередь
        на диске — иначе перезапуск между чтением выдачи и ответом портала терял бы отклики (счётчики-то уже сошлись)."""
        path = self.config.get('state_file')
        state = {'seen': [], 'fingerprints': {}, 'photos': [], 'listing': LISTING_VERSION, 'cutoffs': {}, 'backfilled': {}}
        if path and os.path.exists(path):
            try:
                with open(path, encoding='utf-8') as handle:
                    loaded = json.load(handle)
                if isinstance(loaded, dict):
                    state['seen'] = [str(x) for x in loaded.get('seen') or []][-SEEN_LIMIT:]
                    state['fingerprints'] = {str(k): str(v) for k, v in (loaded.get('fingerprints') or {}).items()}
                    # Первый взгляд на вакансию (hh/1.8.0): отсечки (вакансия → не раньше этого момента), вакансии,
                    # чьи отклики мост переносил, конец последнего полного прохода по кабинету и начало беды «учётке
                    # не видно вакансий».
                    cutoffs = loaded.get('cutoffs') if isinstance(loaded.get('cutoffs'), dict) else {}
                    state['cutoffs'] = {str(k): str(v) for k, v in cutoffs.items() if parse_moment(v) is not None}
                    carried = loaded.get('carried') if isinstance(loaded.get('carried'), list) else []
                    state['carried'] = list(dict.fromkeys(str(x) for x in carried))
                    # Дочитанные по просьбе портала вакансии (hh/1.10.0): вакансия → до какого момента дочитана.
                    backfilled = loaded.get('backfilled') if isinstance(loaded.get('backfilled'), dict) else {}
                    state['backfilled'] = {str(k): str(v) for k, v in backfilled.items() if parse_moment(v) is not None}
                    for key in ('read_ok_at', 'no_access_at'):
                        if parse_moment(loaded.get(key)) is not None:
                            state[key] = str(loaded[key])
                    if state['fingerprints'] and loaded.get('listing') != LISTING_VERSION:
                        # Отпечатки записал прежний разбор выдачи: он мог принять сдвиг счётчиков, не найдя откликов.
                        log.info('разбор выдачи откликов обновлён (%s) — первый такт заново посмотрит «Отклики» и '
                                 'непустые этапы вакансий', VERSION)
                        state['fingerprints'] = {}
                    # Резюме, чьё фото уже отдано порталу (хеши): повторно картинку не качаем.
                    state['photos'] = [str(x) for x in loaded.get('photos') or []][-PHOTOS_LIMIT:]
                    self.pending = [item for item in loaded.get('pending') or []
                                    if isinstance(item, dict) and item.get('topic_id')]
            except (OSError, ValueError) as exc:
                log.warning('состояние моста не прочиталось (%s) — начинаю с чистого: повторы отсеет портал', exc)
        self._seen = set(state['seen'])
        self._photos = set(state['photos'])
        return state

    def _save_state(self):
        path = self.config.get('state_file')
        if not path:
            return
        self.state['seen'] = self.state['seen'][-SEEN_LIMIT:]
        self.state['photos'] = self.state.get('photos', [])[-PHOTOS_LIMIT:]
        cutoffs = self.state.get('cutoffs') or {}
        if len(cutoffs) > CUTOFFS_LIMIT:
            # Вакансий за жизнь моста — десятки; предел — от ошибки. Остаются самые поздние отсечки.
            cutoffs = dict(sorted(cutoffs.items(), key=lambda pair: parse_moment(pair[1]))[-CUTOFFS_LIMIT:])
        self.state['cutoffs'] = cutoffs
        self.state['carried'] = (self.state.get('carried') or [])[-CUTOFFS_LIMIT:]
        backfilled = self.state.get('backfilled') or {}
        if len(backfilled) > CUTOFFS_LIMIT:
            backfilled = dict(list(backfilled.items())[-CUTOFFS_LIMIT:])
        self.state['backfilled'] = backfilled
        self.state['pending'] = self.pending
        self._seen = set(self.state['seen'])
        self._photos = set(self.state['photos'])
        try:
            _write_json_atomic(path, self.state)
        except OSError as exc:
            log.warning('состояние моста не записалось: %s', exc)

    def _heartbeat(self):
        """Пульс — только после обмена, который портал принял, и при живом входе в hh."""
        path = self.config.get('heartbeat_file')
        if not path:
            return
        try:
            with open(path, 'w', encoding='utf-8') as handle:
                handle.write(str(int(self.clock())))
        except OSError as exc:
            log.warning('пульс не записался: %s', exc)

    # ── портал ───────────────────────────────────────────────────────────────

    def _post(self, payload, path=PUSH_PATH, timeout=PORTAL_TIMEOUT):
        if self.signer is None:
            raise RuntimeError('у моста нет ключа подписи (CDR_AGENT_KEY_FILE)')
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')

        def send():
            headers = {'Content-Type': 'application/json'}
            headers.update(self.signer.headers('POST', path, body))
            return self.session.post(self.portal + path, data=body, timeout=timeout, headers=headers)

        try:
            response = send()
        except requests.exceptions.ConnectionError as exc:
            if isinstance(exc, requests.exceptions.Timeout):
                raise
            response = send()          # протухшее соединение из пула — один повтор по новому
        if response.status_code == 401:
            raise RuntimeError('портал не принял подпись: ключ %s не внесён в CDR_AGENT_KEYS или разошлись часы'
                               % self.signer.key_id)
        if response.status_code in (404, 405) and path != PUSH_PATH:
            raise LookupError('портал не знает %s (%d)' % (path, response.status_code))
        if response.status_code != 200:
            raise RuntimeError('портал ответил %d: %s' % (response.status_code, (response.text or '')[:200]))
        try:
            reply = response.json()
        except ValueError as exc:
            raise RuntimeError('портал вернул не JSON: %s' % (response.text or '')[:200]) from exc
        if not isinstance(reply, dict):
            raise RuntimeError('портал вернул не объект')
        return reply

    def _payload(self, items, with_catalog):
        session, detail = (SESSION_OK, None) if self.trouble is None else self.trouble
        # backfilled — какие вакансии мост уже дочитал и с какого момента (hh/1.10.0): портал по нему пишет «перенесено».
        return {'version': '%s/%s' % (VERSION, platform.python_version()), 'agent_id': self.agent_id,
                'session': session, 'detail': detail, 'pause_sec': self._trouble_pause(), 'account': self.account,
                'vacancies': self.vacancies if with_catalog else None, 'items': items,
                'backfilled': dict(self.state.get('backfilled') or {})}

    def _apply_reply(self, reply):
        settings = reply.get('settings') if isinstance(reply.get('settings'), dict) else {}
        since = parse_moment(settings.get('since'))
        if since is not None:
            if self.since != since:
                log.info('портал: отклики нужны с %s', since.astimezone(timezone(timedelta(hours=5))).strftime('%d.%m %H:%M'))
            self.since = since
        off = settings.get('off')
        if isinstance(off, list):
            off = {str(x) for x in off}
            if off != self.off:
                log.info('портал: выключены вакансии %s', ', '.join(sorted(off)) or '—')
            self.off = off
        # Чьи отклики нужны (портал с hh/1.12.0, владелец 17.12.2026: новые вакансии — «только после включения и выбора
        # вакансии»): остальные, и новую с первого же взгляда на кабинет, мост не читает.
        on = settings.get('on')
        if isinstance(on, list):
            on = {str(x) for x in on}
            if on != self.on:
                log.info('портал: нужны отклики вакансий %s', ', '.join(sorted(on)) or '—')
            self.on = on
        elif settings and self.on is not None:
            # Портал ответил настройками без списка — он старше hh/1.12.0 (откат): читаются все, кроме выключенных.
            log.info('портал не называет нужные вакансии — читаются все, кроме выключенных')
            self.on = None
        by_vacancy = settings.get('since_by_vacancy')
        if isinstance(by_vacancy, dict):
            parsed = {str(key): moment for key, moment in ((key, parse_moment(value)) for key, value in by_vacancy.items())
                      if moment is not None}
            for key in sorted(key for key in parsed if parsed[key] != self.vacancy_since.get(key)):
                log.info('портал: вакансия %s — отклики с %s', key,
                         parsed[key].astimezone(timezone(timedelta(hours=5))).strftime('%d.%m %H:%M'))
            self.vacancy_since = parsed
        carried = settings.get('carried')
        if isinstance(carried, list):
            self.portal_carried = {str(x) for x in carried}
        # Закреплённые за «Нелинейными вакансиями» вакансии hh (портал с hh/1.10.0): с какого момента дочитать их отклики.
        backfill = settings.get('backfill')
        if isinstance(backfill, dict):
            parsed = {str(key): moment for key, moment in ((key, parse_moment(value)) for key, value in backfill.items())
                      if moment is not None}
            for key in sorted(key for key in parsed if parsed[key] != self.backfill.get(key)):
                log.info('портал: вакансия %s — дочитать отклики с %s', key,
                         parsed[key].astimezone(timezone(timedelta(hours=5))).strftime('%d.%m %H:%M'))
            self.backfill = parsed
        # Вакансии, чьи автоотклики руководитель не переносит (портал с hh/1.9.0, владелец 07.12.2026): их резюме мост
        # не открывает — на hh такой отклик остаётся непросмотренным; сам отклик уходит порталу, исход ставит он.
        auto_off = settings.get('auto_off')
        if isinstance(auto_off, list):
            auto_off = {str(x) for x in auto_off}
            if auto_off != self.auto_off:
                log.info('портал: автоотклики не переносятся у вакансий %s', ', '.join(sorted(auto_off)) or '—')
            self.auto_off = auto_off
        # Где автоотклики переносятся (портал с hh/1.11.0, владелец 11.12.2026: «у новых вакансий были отключены
        # автоотклики дефолтно»): у всех остальных, и у новой вакансии, резюме автоотклика мост не открывает.
        auto_on = settings.get('auto_on')
        if isinstance(auto_on, list):
            auto_on = {str(x) for x in auto_on}
            if auto_on != self.auto_on:
                log.info('портал: автоотклики переносятся только у вакансий %s', ', '.join(sorted(auto_on)) or '—')
            self.auto_on = auto_on
        elif settings and self.auto_on is not None:
            # Портал ответил настройками без списка — он старше hh/1.11.0 (откат): автоотклики не переносятся только у
            # вакансий из auto_off, как раньше.
            log.info('портал не называет, где автоотклики переносятся, — действует только auto_off')
            self.auto_on = None
        if 'next_poll_sec' in reply:
            self.interval = _clamp_interval(reply.get('next_poll_sec'), self.interval)
        for row in reply.get('results') or []:
            if isinstance(row, dict) and row.get('topic_id'):
                outcome = str(row.get('outcome') or '?')
                self._outcomes[outcome] = self._outcomes.get(outcome, 0) + 1

    def exchange(self):
        """Отдать порталу очередь порциями и состояние; отклик с исходом портала — «отдан», без исхода остаётся в
        очереди до следующего такта. Пустая очередь — один доклад «я на связи». Перечитанный список вакансий едет с
        первой порцией — и со следующим обменом, если этот не дошёл."""
        batches = [self.pending[start:start + PUSH_BATCH] for start in range(0, len(self.pending), PUSH_BATCH)] or [[]]
        for index, batch in enumerate(batches):
            reply = self._post(self._payload(batch, self.catalog_unsent and index == 0))
            self.catalog_unsent = False
            self._apply_reply(reply)
            done = {str(row.get('topic_id')) for row in reply.get('results') or [] if isinstance(row, dict)}
            carried = self.state.setdefault('carried', [])
            for item in batch:
                if item['topic_id'] in done and item['topic_id'] not in self._seen:
                    self.state['seen'].append(item['topic_id'])
                    self._seen.add(item['topic_id'])
                if item['topic_id'] in done and str(item.get('vacancy_id') or '') not in ('', *carried):
                    carried.append(str(item['vacancy_id']))
            self._sent += sum(1 for item in batch if item['topic_id'] in done)
            self.pending = [item for item in self.pending if item['topic_id'] not in done]
            if batch and not done:
                raise RuntimeError('портал не вернул исходов по откликам')
        self._save_state()

    def _portal_failed(self, exc):
        self.portal_failures += 1
        self.healthy = False
        pause = PORTAL_BACKOFF_SECONDS[min(self.portal_failures, len(PORTAL_BACKOFF_SECONDS)) - 1]
        if self.portal_failures in (1, 5) or self.portal_failures % 20 == 0:
            log.warning('портал недоступен (%s), повтор через %d с', exc, pause)
        return float(pause)

    # ── hh ──────────────────────────────────────────────────────────────────

    def _vacancy_floor(self, vacancy_id):
        """С какого момента нужны отклики вакансии: общая отсечка, своя у вакансии, которую включили позже, или
        отсечка первого взгляда (hh/1.8.0) — самая поздняя из них."""
        since = self.since
        for own in (self.vacancy_since.get(vacancy_id), parse_moment((self.state.get('cutoffs') or {}).get(vacancy_id))):
            if own is not None and (since is None or own > since):
                since = own
        return since

    def _scan(self, vacancy, collection=None, floor=None):
        """Свежие отклики вакансии, которых портал ещё не видел, и сколько уже отданных встретилось в выдаче. Выдача
        «по дате»: следующая страница нужна, только если на этой все отклики ещё новее отсечки (с запасом в сутки —
        порядок у hh почти, а не строго, по дате). Отсечка — общая, своя у вакансии, которую включили позже, или
        отсечка первого взгляда: прежние отклики порталу не нужны. floor — своя отсечка дочитывания по просьбе портала
        (hh/1.10.0): вместо всех этих."""
        since = floor if floor is not None else self._vacancy_floor(vacancy['id'])
        horizon = (since - ORDER_SLACK) if since else None
        fresh, delivered = [], 0
        for page in range(MAX_PAGES):
            items = self.site.responses(vacancy, page, collection)
            reached_old = False
            for item in items:
                moment = parse_moment(item.get('responded_at'))
                if moment is not None and horizon is not None and moment < horizon:
                    reached_old = True
                if item['topic_id'] in self._seen:
                    delivered += 1
                    continue
                if moment is None or (since is not None and moment < since):
                    continue
                fresh.append(item)
            if len(items) < PAGE_SIZE or reached_old:
                break
        return fresh, delivered

    def _backfill_due(self, vacancy_id):
        """Момент, до которого портал просит дочитать отклики вакансии, — если на него она ещё не дочитана; иначе None."""
        wanted = self.backfill.get(vacancy_id)
        if wanted is None:
            return None
        done = parse_moment((self.state.get('backfilled') or {}).get(vacancy_id))
        return None if done == wanted else wanted

    def _first_sight(self, vacancy, found, delivered, now):
        """Первый взгляд на вакансию — нет отпечатка её счётчиков: новая, вернулась после того, как её не было видно,
        сброс отпечатков. Отклики отдаются не старше FIRST_SIGHT_KNOWN, если мост её отклики уже переносил (их номера
        встретились в выдаче, вакансия есть в его памяти carried или в списке портала), и не старше FIRST_SIGHT_NEW,
        если нет. Окно отсчитывается от конца последнего полного прохода по кабинету (read_ok_at): вакансия, которую
        опубликовали, пока мост лежал (вход потерян, защита сайта, сбой разбора), получает и отклики простоя — как в
        hh/1.7.0. Кроме выхода из беды «учётке не видно вакансий» (no_access_at) и запуска без отметки о проходе: тогда
        вакансии становятся видны разом, и окно ещё не переносившихся — от «сейчас». Отсечка запоминается у вакансии:
        отклики старше неё не всплывут и в следующих тактах; прежняя отсечка, если она позже, остаётся — иначе чужая
        вакансия, из которой уже отдано окно, при следующем первом взгляде высыпала бы неделю."""
        cutoffs = self.state.setdefault('cutoffs', {})
        moment = datetime.fromtimestamp(now, timezone.utc)
        read_ok = parse_moment(self.state.get('read_ok_at'))
        carried = (bool(delivered) or vacancy['id'] in self.portal_carried
                   or vacancy['id'] in (self.state.get('carried') or []))
        if carried:
            cutoff = (min(moment, read_ok) if read_ok else moment) - FIRST_SIGHT_KNOWN
        else:
            hidden = bool(self.state.get('no_access_at'))
            cutoff = (min(moment, read_ok) if read_ok and not hidden else moment) - FIRST_SIGHT_NEW
        before = parse_moment(cutoffs.get(vacancy['id']))
        if before is not None and before > cutoff:
            cutoff = before
        cutoffs[vacancy['id']] = cutoff.isoformat(timespec='seconds')
        kept = [item for item in found if (parse_moment(item.get('responded_at')) or cutoff) >= cutoff]
        if len(kept) < len(found):
            log.warning('вакансия %s «%s» — %s: отклики с %s, старших не переносится %d', vacancy['id'],
                        vacancy.get('name'), 'отклики её мост уже переносил' if carried else 'мост видит её впервые',
                        cutoff.astimezone(timezone(timedelta(hours=5))).strftime('%d.%m %H:%M'), len(found) - len(kept))
        return kept

    def read_site(self):
        """Один проход по кабинету: список вакансий (раз в час), счётчики, выдача сдвинувшихся."""
        now = self.clock()
        if self.vacancies is None or self.catalog_at is None or now - self.catalog_at >= CATALOG_SECONDS:
            try:
                self.account, self.vacancies = self.site.catalog()
            except SiteTrouble as exc:
                if exc.kind == NO_ACCESS and not self.state.get('no_access_at'):
                    # Пока учётке не видно вакансий, мост не знает, какие из тех, что станут видны, — новые, а какие
                    # давно чужие: первый взгляд после этой беды — только последние часы (_first_sight).
                    self.state['no_access_at'] = datetime.fromtimestamp(now, timezone.utc).isoformat(timespec='seconds')
                raise
            self.catalog_at = now
            self.catalog_unsent = True
        queued = {item['topic_id'] for item in self.pending}
        fingerprints = self.state['fingerprints']
        for vacancy in self.vacancies:
            if not self._tracked(vacancy['id']):
                continue
            try:
                mark = self.site.counts(vacancy['id'])
            except SiteTrouble as exc:
                if exc.kind == SITE_ERROR:
                    # Счётчики вакансии не отдались (так hh отвечает, когда доступ к ней сняли, — counts: null):
                    # следующий такт начнётся с нового списка вакансий, а не через час. Снят доступ ко всем — беда
                    # no_access с первого же такта, а не час «ошибки hh» с тревогой о другом.
                    self.catalog_at = None
                raise
            previous = fingerprints.get(vacancy['id'])
            backfill = self._backfill_due(vacancy['id'])
            if previous == mark and backfill is None:
                continue
            found, delivered = [], 0
            if backfill is not None:
                # Дочитать прежние отклики по просьбе портала (hh/1.10.0): «Отклики» и все непустые папки этапов — до
                # названного момента, мимо общей отсечки и отсечки первого взгляда.
                for collection in [None] + [state.lower() for state in grown_states(None, mark)]:
                    fresh, hits = self._scan(vacancy, collection, floor=backfill)
                    found.extend(fresh)
                    delivered += hits
                if previous is None:
                    # Отсечка первого взгляда — для обычного опроса дальше; дочитанное она не режет.
                    self._first_sight(vacancy, [], delivered, now)
                self.state.setdefault('backfilled', {})[vacancy['id']] = backfill.isoformat(timespec='seconds')
                log.info('вакансия %s «%s» — дочитаны отклики с %s: новых для портала %d', vacancy['id'],
                         vacancy.get('name'), backfill.astimezone(timezone(timedelta(hours=5))).strftime('%d.%m %H:%M'),
                         len(found))
            else:
                # «Отклики» — всегда; этапы, где прибавилось, — тоже: свежий отклик могли успеть перевести туда.
                for collection in [None] + [state.lower() for state in grown_states(previous, mark)]:
                    fresh, hits = self._scan(vacancy, collection)
                    found.extend(fresh)
                    delivered += hits
                if previous is None:
                    found = self._first_sight(vacancy, found, delivered, now)
            for item in found:
                if item['topic_id'] not in queued:
                    # Автоотклик вакансии, где их не переносят, в воронку не пойдёт — его резюме не открываем, чтобы на hh
                    # отклик остался непросмотренным.
                    if not (item.get('auto_response') and self._auto_off(vacancy['id'])):
                        self._attach_resume(item)
                    self.pending.append(item)
                    queued.add(item['topic_id'])
            fingerprints[vacancy['id']] = mark
        live = {vacancy['id'] for vacancy in self.vacancies}
        for key in [key for key in fingerprints if key not in live]:
            fingerprints.pop(key)
        # Проход по кабинету полный: от него считается окно первого взгляда в следующих (_first_sight).
        self.state['read_ok_at'] = datetime.fromtimestamp(now, timezone.utc).isoformat(timespec='seconds')
        self.state.pop('no_access_at', None)
        self.site.save_session()

    def _tracked(self, vacancy_id):
        """Читать ли отклики вакансии: не выключена и — если портал назвал нужные (settings.on, портал с hh/1.12.0) —
        есть среди них."""
        return vacancy_id not in self.off and (self.on is None or vacancy_id in self.on)

    def _auto_off(self, vacancy_id):
        """Автоотклики вакансии портал не переносит: она в его списке auto_off или — если портал называет, где они
        переносятся (auto_on, портал с hh/1.11.0), — её в этом списке нет."""
        return vacancy_id in self.auto_off or (self.auto_on is not None and vacancy_id not in self.auto_on)

    def _attach_resume(self, item):
        """Резюме и письмо нового отклика (владелец 23.11.2026 выбрал «Полное резюме и письмо»). Страница не открылась —
        отклик всё равно уходит порталу: карточка важнее, резюме остаётся ссылкой на hh. Вход потерян или защита сайта —
        такт прерывается, как на любом запросе (отклик найдётся снова: счётчики вакансии ещё не записаны)."""
        try:
            item['resume'], item['letter'] = self.site.resume(item)
        except SiteTrouble as exc:
            if exc.kind != SITE_ERROR:
                raise
            log.warning('резюме отклика %s не открылось: %s — отклик уйдёт без него', item['topic_id'], exc)
        except Exception:  # noqa: BLE001 — hh поменял страницу резюме: перенос откликов из-за этого не встаёт
            item.pop('resume', None)
            item.pop('letter', None)
            log.exception('резюме отклика %s не разобралось — отклик уйдёт без него', item['topic_id'])

    def _trouble_pause(self):
        """Свой отступ моста, пока кабинет hh не читается; без беды — None."""
        if self.trouble is None:
            return None
        pauses = TROUBLE_PAUSES.get(self.trouble[0]) or TROUBLE_PAUSES['error']
        return float(pauses[min(max(self.trouble_count, 1), len(pauses)) - 1])

    def _next_wait(self):
        """Пауза до следующего чтения hh — та, что назвал портал; кабинет не читается — свой отступ, но не короче
        паузы портала. Пульс — только при живом входе и принятом докладе."""
        pause = self._trouble_pause()
        self.healthy = pause is None
        if pause is None:
            self._heartbeat()
            return self.interval
        return max(pause, self.interval)

    def cycle(self):
        """Один такт. Возвращает паузу до следующего."""
        first = self.since is None
        if first or self.portal_failures:
            # Первый обмен — за настройками: без отсечки мост hh не читает, чтобы не нести порталу всю историю. Прошлый
            # доклад не дошёл — сначала дослать его, а hh не читать, пока портал не ответит: иначе в простой портала
            # мост опрашивал бы hh каждые пару минут, и ночью тоже.
            try:
                self.exchange()
            except Exception as exc:  # noqa: BLE001
                return self._portal_failed(exc)
            if self.portal_failures:
                log.info('портал снова отвечает (после %d отказов)', self.portal_failures)
            self.portal_failures = 0
            if not first:
                return self._next_wait()
        try:
            self.read_site()
            if self.trouble is not None:
                log.info('кабинет hh снова читается (после %d неудачных попыток)', self.trouble_count)
            self.trouble, self.trouble_count = None, 0
        except SiteTrouble as exc:
            self.trouble_count += 1
            if self.trouble is None or self.trouble[0] != exc.kind or self.trouble_count in (5, 20):
                log.warning('кабинет hh: %s', exc)
            self.trouble = (exc.kind, str(exc)[:300])
        try:
            self.exchange()
        except Exception as exc:  # noqa: BLE001
            return self._portal_failed(exc)
        return self._next_wait()

    def _summary(self):
        now = self.clock()
        if self._summary_at is None:
            self._summary_at = now
            return
        if now - self._summary_at < SUMMARY_SECONDS:
            return
        open_total = (self.account or {}).get('open_vacancies')
        log.info('за %d мин: отдано откликов %d, исходы %s, вход %s, вакансий в опросе %d (видно %d, открыто у компании '
                 '%s), заданий базы резюме %d, запросов к hh за сутки %d',
                 int((now - self._summary_at) // 60), self._sent, self._outcomes or '—',
                 'в порядке' if self.trouble is None else self.trouble[0],
                 len([v for v in self.vacancies or [] if self._tracked(v['id'])]), len(self.vacancies or []),
                 '?' if open_total is None else open_total, self._tasks_done, getattr(self.site, 'requests_today', 0))
        self._summary_at, self._sent, self._outcomes, self._tasks_done = now, 0, {}, 0

    # ── задания поиска по базе резюме (hh/1.4.0) ─────────────────────────────

    def _tasks_post(self, wait, take=True):
        """Отдать порталу готовые результаты и подождать заданий до wait секунд. Отданными результаты считаются по
        ответу портала: не дошли — уйдут со следующим опросом."""
        done = self.done_queue[:50]
        payload = {'version': '%s/%s' % (VERSION, platform.python_version()), 'agent_id': self.agent_id,
                   'done': done, 'wait': round(max(0.0, wait), 1), 'take': take}
        reply = self._post(payload, path=TASKS_PATH, timeout=(PORTAL_TIMEOUT[0], PORTAL_TIMEOUT[1] + max(0.0, wait)))
        self.done_queue = self.done_queue[len(done):]
        tasks = reply.get('tasks') if isinstance(reply.get('tasks'), list) else []
        return [task for task in tasks if isinstance(task, dict)]

    def tasks_round(self, hold):
        """Один заход: ждать заданий до hold секунд; пришли — выполнить по одному и сразу отдать результаты (рекрутер
        ждёт свежее резюме или контакты), забрав то, что успело появиться. → сколько заданий выполнено."""
        handled = 0
        tasks = self._tasks_post(hold)
        while tasks:
            for task in tasks[:10]:
                if self.stop_event.is_set():
                    break
                self.done_queue.append(self.run_task(task))
                handled += 1
            more = handled < TASKS_PER_ROUND and not self.stop_event.is_set()
            tasks = self._tasks_post(0, take=more)
            if not more:
                break
        self._tasks_done += handled
        return handled

    def run_task(self, task):
        """Одно задание портала → результат. Вход в hh потерян или сайт не пускает — задание не выполняется (портал
        отложит его): стучаться в закрытую дверь из-за кнопки рекрутера нельзя так же, как из-за опроса."""
        task_id = str(task.get('id') or '')
        if self.trouble is not None and self.trouble[0] in (LOGIN_REQUIRED, BLOCKED):
            return {'id': task_id, 'ok': False, 'trouble': self.trouble[0], 'error': self.trouble[1]}
        try:
            if task.get('kind') == 'search':
                return dict(self._run_search(task), id=task_id, ok=True)
            if task.get('kind') == 'resume':
                return dict(self._run_resume(task), id=task_id, ok=True)
            if task.get('kind') == 'count':
                return dict(self._run_count(task), id=task_id, ok=True)
            return {'id': task_id, 'ok': False, 'error': 'неизвестное задание: %s' % str(task.get('kind'))[:40]}
        except SiteTrouble as exc:
            if exc.kind != SITE_ERROR:
                self.trouble, self.trouble_count = (exc.kind, str(exc)[:300]), max(self.trouble_count, 1)
            return {'id': task_id, 'ok': False, 'trouble': exc.kind, 'error': str(exc)[:300],
                    'gone': exc.status in (403, 404) and task.get('kind') == 'resume' and exc.kind == SITE_ERROR}
        except Exception:  # noqa: BLE001 — hh поменял страницу: задание не выполнено, мост живёт дальше
            log.exception('задание %s (%s) упало', task_id, task.get('kind'))
            return {'id': task_id, 'ok': False, 'error': 'разбор страницы hh упал'}

    def _run_count(self, task):
        """Сколько откликов вакансии пришло с момента since и ещё не отдано порталу (hh/1.10.0, владелец 07.12.2026:
        «выходило подтверждение с кол-вом предыдущих откликов до подключения»): та же выдача, что у дочитывания, —
        «Отклики» и непустые папки этапов, отказы — нет; резюме не открываются, на hh ничего не меняется."""
        vacancy_id = str(task.get('vacancy_id') or '')
        since = parse_moment(task.get('since'))
        if not vacancy_id.isdigit() or since is None:
            raise ValueError('задание счёта без вакансии или момента')
        vacancy = next((item for item in self.vacancies or [] if item['id'] == vacancy_id), None) or {'id': vacancy_id, 'name': ''}
        mark = self.site.counts(vacancy_id)
        count = 0
        for collection in [None] + [state.lower() for state in grown_states(None, mark)]:
            fresh, _delivered = self._scan(vacancy, collection, floor=since)
            count += len(fresh)
        log.info('вакансия %s — прежних откликов с %s, ещё не перенесённых: %d', vacancy_id,
                 since.astimezone(timezone(timedelta(hours=5))).strftime('%d.%m %H:%M'), count)
        return {'kind': 'count', 'vacancy_id': vacancy_id, 'count': count}

    def _run_search(self, task):
        raw = task.get('params') if isinstance(task.get('params'), dict) else {}
        params = {}
        for key in SEARCH_PARAMS:
            value = raw.get(key)
            if isinstance(value, list):
                # Несколько значений фильтра (hh/1.7.0) — только коды hh; список у прочих параметров — не поиск hh.
                values = [item for item in value if isinstance(item, str) and MULTI_VALUE.match(item)][:MULTI_VALUES]
                if key in MULTI_PARAMS and values:
                    params[key] = values
            elif value not in (None, ''):
                params[key] = str(value)[:500]
        if not params.get('text'):
            raise SiteTrouble(SITE_ERROR, 'поиск без ключевых слов')
        try:
            pages = max(1, min(int(task.get('pages') or 1), SEARCH_MAX_PAGES))
        except (TypeError, ValueError):
            pages = 1
        stop_before = parse_moment(task.get('stop_before'))
        # Фото — только если портал их принимает (photos в задании, с hh/1.5): прежний портал их бы молча выбросил.
        photos_left = PHOTOS_PER_TASK if task.get('photos') is True else 0
        items, seen, total, read = [], set(), None, 0
        for number in range(pages):
            if number:
                self.site.sleep(random.uniform(*SEARCH_PAGE_PAUSE_SECONDS))
            found, page_total = self.site.search(params, number)
            read += 1
            total = page_total if total is None else total
            for item in found:
                path = item.pop('photo_path', None)
                if item['hash'] not in seen:
                    seen.add(item['hash'])
                    if photos_left > 0:
                        photo = self._photo_payload(item['hash'], path)
                        if photo:
                            item['photo'] = photo
                            photos_left -= 1
                    items.append(item)
            if len(found) < SEARCH_PAGE_SIZE:
                break
            # Выдача «по дате обновления»: страница, где все резюме старше прошлого поиска, — последняя нужная.
            moments = [parse_moment(item.get('updated_at')) for item in found]
            if stop_before and moments and all(moment is not None and moment < stop_before for moment in moments):
                break
        log.info('поиск по базе (вакансия %s): найдено hh %s, прочитано страниц %d, резюме %d',
                 task.get('vacancy_id'), total, read, len(items))
        return {'kind': 'search', 'total': total, 'pages': read, 'items': items}

    def _run_resume(self, task):
        if task.get('reason') in ('score', 'name'):
            # Фоновое чтение (для балла ИИ, за именем) — не залпом: пауза человека, переходящего к следующему резюме.
            self.site.sleep(random.uniform(*BACKGROUND_RESUME_PAUSE_SECONDS))
        resume, contacts, access, path = self.site.base_resume(task.get('hash'))
        result = {'kind': 'resume', 'hash': task.get('hash'), 'reason': task.get('reason'), 'resume': resume,
                  'access': access}
        # Фото — найденным до hh/1.5 (в поиске их ещё не брали): страница резюме и так открыта.
        if task.get('photos') is True:
            photo = self._photo_payload(task.get('hash'), path,
                                        referer='%s/resume/%s' % (self.site.host, task.get('hash')))
            if photo:
                result['photo'] = photo
        # Имя — при любом чтении, если hh его показал: карточка «Базы hh» подписывается именем (владелец 26.11.2026).
        name = names_only(contacts)
        if name:
            result['name'] = name
        # Телефон и почта — только когда их ждут после «Взять в работу»: в остальных случаях они порталу не нужны.
        if task.get('reason') == 'contacts':
            result['contacts'] = contacts
        return result

    def _photo_payload(self, resume_hash, path, referer=None):
        """Фото резюме для портала — {type, data (base64)} — если его ещё не отдавали и hh его отдал; иначе None."""
        if not path or not RESUME_HASH.match(str(resume_hash or '')) or resume_hash in self._photos:
            return None
        got = self.site.photo(path, referer=referer)
        if not got:
            return None
        self._photos.add(resume_hash)
        self.state.setdefault('photos', []).append(resume_hash)
        return {'type': got[0], 'data': base64.b64encode(got[1]).decode('ascii')}

    def _sleep(self, wait):
        """Пауза без заданий: пока последний такт прошёл как надо, пульс обновляется раз в HEARTBEAT_SECONDS."""
        left = wait
        while left > 0:
            step = min(left, HEARTBEAT_SECONDS)
            if self.stop_event.wait(step):
                return True
            left -= step
            if left > 0 and self.healthy:
                self._heartbeat()
        return False

    def _tasks_failed(self, exc):
        self.tasks_failures += 1
        if isinstance(exc, LookupError):
            pause = TASKS_MISSING_SECONDS
        else:
            pause = TASKS_BACKOFF_SECONDS[min(self.tasks_failures, len(TASKS_BACKOFF_SECONDS)) - 1]
        if self.tasks_failures in (1, 5) or self.tasks_failures % 20 == 0:
            log.warning('задания портала не забираются (%s), повтор через %d с', exc, pause)
        self.tasks_resume_at = self.clock() + pause

    def rest(self, wait):
        """Пауза до следующего такта. С заданиями — длинным опросом портала: задание (поиск, резюме, контакты) берётся
        сразу, а не после паузы. Портал недоступен — пауза как прежде, опрос заданий отступает. True — мост
        останавливают."""
        if not self.tasks_enabled:
            return self._sleep(wait)
        deadline = self.clock() + wait
        beat = self.clock()
        while True:
            now = self.clock()
            left = deadline - now
            if left <= 0:
                return False
            if self.stop_event.is_set():
                return True
            if self.portal_failures or now < self.tasks_resume_at:
                step = min(left, HEARTBEAT_SECONDS, max(1.0, self.tasks_resume_at - now))
                if self.stop_event.wait(step):
                    return True
            else:
                started = self.clock()
                try:
                    handled = self.tasks_round(min(left, TASKS_WAIT_SECONDS))
                    self.tasks_failures = 0
                except Exception as exc:  # noqa: BLE001
                    handled = 0
                    self._tasks_failed(exc)
                # Портал ответил мгновенно и пусто (не держит опрос) — не долбить его: короткая пауза.
                if not handled and self.clock() - started < 1.0 and self.tasks_failures == 0:
                    if self.stop_event.wait(min(max(0.0, deadline - self.clock()), 5.0)):
                        return True
            if self.healthy and self.clock() - beat >= HEARTBEAT_SECONDS:
                self._heartbeat()
                beat = self.clock()

    def run(self):
        log.info('Мост hh %s запущен. Портал: %s (ключ %s), кабинет: %s, id: %s', VERSION, self.portal,
                 self.signer.key_id if self.signer else '—', self.config['host'], self.agent_id)
        while not self.stop_event.is_set():
            try:
                wait = self.cycle()
            except Exception:  # noqa: BLE001
                log.exception('такт упал')
                # Упал разбор кабинета — следующая попытка не раньше обычной паузы: ошибка в коде не должна учащать
                # опрос hh.
                self.healthy = False
                wait = max(CRASH_PAUSE_SECONDS, self.interval)
            self._summary()
            if self.rest(max(1.0, wait)):
                break
        log.info('Мост hh остановлен')
        return 0

    def stop(self, *_args):
        self.stop_event.set()


def check(bridge):
    """Проверка установки: сессия открывает кабинет, вакансии видны, выдача откликов читается, портал принимает
    подпись. Отклики порталу не отправляются — уходит только «я на связи» со списком вакансий. Персональных данных
    кандидатов на экран не выводит: только счёт."""
    ok = True
    print('ключ     %s' % (bridge.signer.key_id if bridge.signer else 'НЕ ЗАДАН'))
    try:
        bridge.account, bridge.vacancies = bridge.site.catalog()
        bridge.catalog_at = bridge.clock()
        account = bridge.account or {}
        print('кабинет  %s — вход: %s, работодатель %s (%s), видно вакансий %d из открытых у компании %s'
              % (bridge.config['host'], account.get('manager'), account.get('employer'), account.get('employer_id'),
                 len(bridge.vacancies), account.get('open_vacancies') if account.get('open_vacancies') is not None else '?'))
        for vacancy in bridge.vacancies:
            mark = json.loads(bridge.site.counts(vacancy['id']))
            items = bridge.site.responses(vacancy, 0)
            with_phone = sum(1 for item in items if item.get('phone'))
            print('вакансия %s «%s» (%s): откликов %s, по состояниям %s; первая страница — %d, с телефоном %d'
                  % (vacancy['id'], vacancy['name'], vacancy.get('area'), vacancy.get('responses'),
                     json.dumps(mark['total'], ensure_ascii=False, sort_keys=True), len(items), with_phone))
        bridge.site.save_session()
    except SiteTrouble as exc:
        bridge.trouble = (exc.kind, str(exc))
        if exc.kind == NO_ACCESS:
            # Вход и сайт в порядке, установка тоже: учётке не дали доступ к вакансиям — это решает человек в кабинете
            # hh, а прежний мост в том же положении видит те же ноль вакансий. Портал узнает об этом с первым докладом.
            print('кабинет  %s — вход в порядке, но ВАКАНСИЙ НЕ ВИДНО: %s' % (bridge.config['host'], exc))
        else:
            ok = False
            print('кабинет  %s — НЕ читается: %s (%s)' % (bridge.config['host'], exc, exc.kind))
    if not bridge.portal:
        print('портал   не задан (CDR_BRIDGE_PORTAL) — пропущен')
        return 0 if ok else 1
    try:
        reply = bridge._post(bridge._payload([], with_catalog=bridge.vacancies is not None))
        settings = reply.get('settings') or {}
        print('портал   %s — принял: отклики с %s, выключены вакансии %s, пауза до опроса %s с'
              % (bridge.portal, settings.get('since'), ', '.join(settings.get('off') or []) or '—', reply.get('next_poll_sec')))
    except Exception as exc:  # noqa: BLE001
        ok = False
        print('портал   %s — НЕ принял: %s' % (bridge.portal, exc))
    return 0 if ok else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description='Мост hh.kz: отклики кабинета работодателя → «Воронка найма» портала')
    parser.add_argument('--once', action='store_true', help='один такт и выход')
    parser.add_argument('--check', action='store_true', help='проверить кабинет hh и портал, отклики не отправлять')
    parser.add_argument('--verbose', action='store_true')
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format='%(asctime)s %(levelname)-7s %(message)s', datefmt='%Y-%m-%d %H:%M:%S')
    logging.getLogger('urllib3').setLevel(logging.WARNING)

    config = load_config()
    if not config['session_file']:
        print('Не задано: HH_BRIDGE_SESSION_FILE')
        return 2
    if not args.check and not config['portal']:
        print('Не задано: CDR_BRIDGE_PORTAL')
        return 2
    if not args.check and not (config['key_file'] or config['private_key']):
        print('Не задан ключ подписи (CDR_AGENT_KEY_FILE)')
        return 2
    try:
        bridge = HhBridge(config)
    except ValueError as exc:
        print('Мост не запущен: %s' % exc)
        return 2
    if args.check:
        return check(bridge)
    if args.once:
        wait = bridge.cycle()
        print('такт выполнен, следующий через %.0f с' % wait)
        return 0
    signal.signal(signal.SIGTERM, bridge.stop)
    try:
        return bridge.run()
    except KeyboardInterrupt:
        log.info('Остановлен с клавиатуры')
        return 0


if __name__ == '__main__':
    sys.exit(main())
