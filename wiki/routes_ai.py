# -*- coding: utf-8 -*-
"""Служебные эндпоинты ИИ-помощника: состояние, пересборка, витрина выдачи.

Чата здесь ещё нет — это точка, с которой помощника можно проверять на проде:
администратор собирает индекс, любой сотрудник смотрит, что находит поиск в
границах ЕГО прав.

Про права у витрины /ai/search сказано отдельно, потому что тут легко сделать
дыру. Она НЕ закрыта способностью и НЕ имеет глобального режима: периметр всегда
считается для вызывающего. Обратный вариант — «отладочная витрина под
can_manage_structure по всему индексу» — выглядит безопаснее, но им пользуется
глава отдела с ролью OTP 'admin': способность can_manage_structure он получает
(wiki/access.py), а can_manage_access нет, и личный периметр у него на проде 16
статей из 36. Такая витрина отдала бы ему текст чужих отделов, вернув 200 OK и не
оставив следа. Поэтому доступ шире, а видимость строго личная.

Пересборка разделена на два вызова намеренно. Обработчик держит соединение из
пула всё время работы (курсор открывается снаружи обработчика, wiki/routes.py),
а пул на 40 соединений делит с SSE аукциона и колокола. Нарезка кусков — чистая
работа с базой и укладывается в доли секунды, а вот получение векторов идёт во
внешний сервис с паузами против 429: 200 кусков это больше минуты. Держать на неё
соединение значит рисковать ЧУЖИМИ разделами, поэтому векторы досчитываются
порциями, отдельным вызовом.
"""

import logging
from datetime import date

from flask import jsonify, request

from baiga import assistant as baiga_assistant

from . import classifier as wiki_classifier
from . import directory as wiki_directory
from . import park_cards as wiki_park_cards
from . import perimeter as wiki_perimeter
from . import queries
from . import questions as wiki_questions
from . import registration as wiki_registration
from . import schema
from . import structure
from .ai import answer as ai_answer
from .ai import embed as ai_embed
from .ai import index as ai_index
from .ai import providers as ai_providers
from .ai import retrieve as ai_retrieve
from .ai import store as ai_store
from .ai import suggest as ai_suggest


def _int_arg(name, default, low, high):
    try:
        value = int(request.args.get(name, default))
    except (TypeError, ValueError):
        value = default
    return max(low, min(value, high))


def _space_id():
    """Пространство, в котором человек сейчас находится.

    У GET приходит строкой запроса, у POST — телом: помощник спрашивается и
    так, и так, а знать он обязан ровно ту вику, что открыта на экране.

    Это ПРОСЬБА, а не решение: разбор строки и ничего больше. Мусор гасим в
    None, а не в 400 — сюда приезжает запомненное значение из localStorage, и
    отвечать ошибкой на устаревшую память незачем. Что из просьбы выйдет,
    решает effective_space(): раньше None означал «не сужать вовсе», теперь —
    «выбери сам», и разница описана там же.
    """
    raw = request.args.get('space_id')
    if raw is None:
        raw = (request.get_json(silent=True) or {}).get('space_id')
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def assistant_spaces(cursor, ctx):
    """Пространства, в которых этому человеку вообще положен помощник.

    Два условия, и оба обязательны:
      * пространство ему доступно (граница отдела либо гостевая выдача);
      * в нём НЕ выключена вкладка «Помощник» (features.assistant).

    Тумблер здесь не косметика. У клиентской вики (Тез КЦ) помощник выключен
    намеренно — комментарий в schema.py говорит об этом прямо, — и раньше это
    решение держалось одной лишь вкладкой во фронте. Пока помощник жил только
    внутри раздела, этого хватало. Шарику не хватает: он приходит в пространство
    не через вкладку, и выключенный владельцем помощник вернулся бы через окно.

    Порядок — тот же, что в переключателе (sp.position, sp.id): «первое
    доступное» обязано означать одно и то же на всех экранах.
    """
    allowed = set(queries.spaces_for_user(cursor, ctx))
    return [
        {'id': sp['id'], 'name': sp['name']}
        for sp in structure.list_spaces(cursor)
        if sp['id'] in allowed and schema.space_features(sp['features'])['assistant']
    ]


def registration_rows(cursor, ctx, question, space_id, search_query=None, park=None):
    """«Куда регистрировать водителя» — город и диспетчерская (wiki/registration.py).

    Своим савпоинтом, а не общим со справочником: сбой одного не должен
    отнимать у оператора адрес офиса или комиссию из другого. park — парк,
    известный заранее (ручка знаний, см. directory_rows).
    """
    cursor.execute('SAVEPOINT wiki_ai_registration')
    try:
        rows = wiki_registration.ai_rows(cursor, ctx, question, space_id=space_id,
                                         search_query=search_query, park=park)
    except Exception:                                    # noqa: BLE001
        cursor.execute('ROLLBACK TO SAVEPOINT wiki_ai_registration')
        logging.exception('Помощник: справочник регистрации не ответил')
        return []
    cursor.execute('RELEASE SAVEPOINT wiki_ai_registration')
    return rows


def park_rows(cursor, ctx, question, space_id, search_query=None, answered=(), history=None,
              park=None, promotions=True):
    """Карточки «Парков» к вопросу (wiki/park_cards.py) — или [].

    answered — source_kind строк, уже собранных регистрацией и справочником:
    на «куда регистрировать» и «адрес в Шымкенте» отвечают они, и карточка
    нужна, только если о парке спросили что-то ещё. history — прошлые реплики
    разговора: продолжение «а номер?» берёт парк из последней. park — парк,
    известный заранее (ручка знаний, см. directory_rows).

    Своим савпоинтом, как регистрация: сбой карточек не должен отнимать у
    оператора адрес офиса или комиссию из соседних справочников.
    """
    cursor.execute('SAVEPOINT wiki_ai_parks')
    try:
        rows = wiki_park_cards.ai_rows(cursor, ctx, question, space_id=space_id,
                                       search_query=search_query, answered=answered,
                                       history=history, park=park, promotions=promotions)
    except Exception:                                    # noqa: BLE001
        cursor.execute('ROLLBACK TO SAVEPOINT wiki_ai_parks')
        logging.exception('Помощник: справочник парков не ответил')
        return []
    cursor.execute('RELEASE SAVEPOINT wiki_ai_parks')
    return rows


def directory_rows(cursor, ctx, question, space_id, search_query=None, history=None, *,
                   park=None, narrow=None, promotions=True):
    """Записи «Офисов», «Городов» и «Парков» к вопросу — или [].

    Регистрация водителей — первой: на «куда зарегистрировать» отвечает она, а
    офис и комиссия того же города — соседние сведения. Карточки парков —
    последними: офис и комиссия названного города точнее общей карточки.

    Под савпоинтом: справочник — приставка к ответу, и его сбой не должен
    отнимать у оператора ответ по статьям.

    Эту же сборку зовёт ручка знаний для партнёрского ИИ (knowledge_api/search.py):
    владелец 19.11.2026 — материал «как у помощника в роли оператора». Ей парк
    известен заранее (park — {'id', 'name'}): регистрация отвечает за его
    диспетчерскую, офисы сужаются до него, карточка — его, а сводки всех парков
    нет. narrow(rows) — её сито офисов чужих парков: стоит ДО решения «на
    вопрос уже ответили офисы», иначе выброшенный чужой офис снимал бы карточку
    парка и партнёр оставался бы ни с тем, ни с другим. promotions=False — карточка
    без акций: ей они приходят отдельными фрагментами.
    """
    registration = registration_rows(cursor, ctx, question, space_id, search_query, park=park)
    cursor.execute('SAVEPOINT wiki_ai_directory')
    try:
        rows = wiki_directory.ai_rows(cursor, ctx, question, space_id=space_id,
                                      search_query=search_query, park=park)
    except Exception:                                    # noqa: BLE001
        cursor.execute('ROLLBACK TO SAVEPOINT wiki_ai_directory')
        logging.exception('Помощник: справочник не ответил')
        rows = []
    else:
        cursor.execute('RELEASE SAVEPOINT wiki_ai_directory')
    found = registration + rows
    if narrow is not None:
        found = narrow(found)
    return found + park_rows(cursor, ctx, question, space_id, search_query,
                             answered={row.get('source_kind') for row in found},
                             history=history, park=park, promotions=promotions)


def classifier_rows(cursor, question, article_ids, search_query=None, *, history=None):
    """Годы «Классификатора авто» к вопросу (wiki/classifier.py) — или [].

    article_ids — периметр помощника: классификатор читается, только пока его
    статья в нём лежит. Под савпоинтом, как справочник: это приставка к ответу,
    и её сбой не должен отнимать у оператора ответ по статьям.
    """
    cursor.execute('SAVEPOINT wiki_ai_classifier')
    try:
        rows = wiki_classifier.ai_rows(cursor, question, article_ids=article_ids,
                                       search_query=search_query, history=history)
    except Exception:                                    # noqa: BLE001
        cursor.execute('ROLLBACK TO SAVEPOINT wiki_ai_classifier')
        logging.exception('Помощник: классификатор авто не ответил')
        return []
    cursor.execute('RELEASE SAVEPOINT wiki_ai_classifier')
    return rows


def baiga_rows(cursor, ctx, question, space_id, prior, sensitive_access_granted):
    """Строки «Списков Байги» к вопросу (baiga/assistant.py) — или [].

    Кому и где они положены, решает сам раздел: его два гейта (раздел открыт,
    сессия подтверждена QR) и пространство не «Тез КЦ». Сюда передаётся только
    ключ подтверждения сессии — тот же, которым закрыта вика.

    prior — прошлые вопросы человека в этом разговоре, от старого к новому
    (store.recent_questions): разделу они нужны по одному и по порядку («а приз
    какой?» — про водителя прошлого вопроса), а не склейкой двух последних,
    которой довольствуется поиск по статьям (answer.enrich_query).

    Под савпоинтом, как справочник: списки — приставка к ответу, и их сбой не
    должен отнимать у оператора ответ по статьям. RELEASE — внутри try: ключ QR
    глотает ошибку своего запроса (bot_schedule2._is_sensitive_access_unlocked),
    и транзакция бывает оборвана, хотя исключения нет, — тогда падает уже сам
    RELEASE, и откат к савпоинту её возвращает.
    """
    cursor.execute('SAVEPOINT wiki_ai_baiga')
    try:
        rows = baiga_assistant.ai_rows(
            cursor, user_id=ctx['user_id'], question=question, space_id=space_id,
            prior=list(prior or ()), sensitive_access_granted=sensitive_access_granted)
        cursor.execute('RELEASE SAVEPOINT wiki_ai_baiga')
    except Exception:                                    # noqa: BLE001
        cursor.execute('ROLLBACK TO SAVEPOINT wiki_ai_baiga')
        logging.exception('Помощник: «Списки Байги» не ответили')
        return []
    return rows


def baiga_access_now(cursor, ctx, sensitive_access_granted):
    """Открыты ли человеку «Списки Байги» СЕЙЧАС — для источников в истории
    (wiki/ai/store.py): цитата со строкой водителя показывается, только пока
    раздел открыт и сессия подтверждена. Сбой проверки — «закрыто»."""
    cursor.execute('SAVEPOINT wiki_ai_baiga_access')
    try:
        opened = baiga_assistant.reader_context(
            cursor, ctx['user_id'], sensitive_access_granted=sensitive_access_granted) is not None
        cursor.execute('RELEASE SAVEPOINT wiki_ai_baiga_access')
    except Exception:                                    # noqa: BLE001
        cursor.execute('ROLLBACK TO SAVEPOINT wiki_ai_baiga_access')
        logging.exception('Помощник: доступ к «Спискам Байги» не проверен')
        return False
    return opened


def effective_space(cursor, ctx, requested):
    """Пространство, по которому помощник будет отвечать НА САМОМ ДЕЛЕ.

    Раньше сюда приходило то, что прислал фронт, и не проверялось ничем. Пока
    спрашивали из вкладки, это было безопасно: переключатель присылал только то
    пространство, которое сам же и открыл. Шарик живёт вне вики и берёт
    последнее выбранное из localStorage — значение, которое человек может
    поменять руками, а может просто унести с собой из пространства, доступ к
    которому у него уже отозвали.

    Отсюда два правила.

    ЧУЖОЕ ИЛИ УСТАРЕВШЕЕ ЗНАЧЕНИЕ НЕ ВЕДЁТ К None. Соблазн «не понял — не
    сужаю» выглядит безобидно, но None означает «отвечать по ОБЪЕДИНЕНИЮ всех
    пространств» (perimeter.read_perimeter), и человек, спросив про «Тез»,
    получил бы абзац из «Таксопарков» без всякого признака, что база знаний
    другая. Прав это не расширяет — границу отдела периметр держит и без нас, —
    но ответ портит именно там, где ему верят. Поэтому непонятное значение
    заменяется первым доступным, а не пустотой.

    None остаётся ровно для одного случая — доступных пространств нет вовсе.
    Тогда сужать нечем, и периметр всё равно окажется пустым.
    """
    spaces = assistant_spaces(cursor, ctx)
    if not spaces:
        return None
    if requested and any(sp['id'] == requested for sp in spaces):
        return requested
    return spaces[0]['id']


def register(bp, wiki_route, db, log_ip, sensitive_access_granted):
    """sensitive_access_granted — (user_id, cursor=...) -> bool, ключ QR-подтверждения
    сессии (wiki/routes.py). Без значения по умолчанию: «Списки Байги» помощник
    читает только за этим ключом, и забытая зависимость обязана уронить сборку
    блюпринта на старте, а не открыть строки водителей без подтверждения."""
    @wiki_route('/ai/status')
    def wiki_ai_status(cursor, ctx):
        """Готов ли помощник и что он знает про этого человека.

        Отдаёт ещё и РАЗРЕШЁННОЕ пространство со списком доступных. Нужно
        шарику: он живёт вне вики, помнит последний выбор в localStorage и
        обязан узнать от сервера, что этот выбор всё ещё действителен — а если
        нет, то каким он стал. Пустой список означает «помощника здесь нет»:
        либо пространств не выдано, либо во всех выключен тумблер.
        """
        spaces = assistant_spaces(cursor, ctx)
        space_id = effective_space(cursor, ctx, _space_id())
        scope = wiki_perimeter.assistant_perimeter(cursor, ctx, space_id)
        payload = {
            'space_id': space_id,
            'spaces': spaces,
            # Кнопка «Отправить супервайзеру» под ответом (задача #321). Решает
            # сервер, чтобы лестница ролей не жила второй копией во фронте.
            'can_escalate': (wiki_questions.may_escalate_by_hand(ctx['otp_role'])
                             and wiki_questions.table_ready(cursor)),
            # Подсказки считаются ТОЛЬКО по просьбе. Этот же роут дёргает шарик
            # на каждой загрузке портала, чтобы решить, показываться ли ему, и
            # платить за них лишним запросом там незачем: пустой экран чата он
            # не рисует. Просит их тот, кто его рисует.
            'suggestions': (ai_suggest.build(
                cursor, scope['article_ids'],
                # Один набор на человека на день: подсказки, меняющиеся в момент
                # закрытия панели, читаются как случайные и доверия не вызывают.
                seed=ctx['user_id'] * 1000 + date.today().timetuple().tm_yday)
                if str(request.args.get('suggest') or '') in ('1', 'true') else []),
            'perimeter': {
                'articles_for_ai': len(scope['article_ids']),
                'articles_readable': scope['read_count'],
                'hash': scope['hash'][:12],
            },
        }
        try:
            payload['index'] = ai_index.index_status(cursor)
        except Exception as error:            # таблиц ещё нет — до деплоя схемы
            payload['index'] = {'error': str(error).splitlines()[0][:160]}
        try:
            payload['embeddings'] = ai_embed.embedding_status(cursor)
        except Exception as error:
            payload['embeddings'] = {'error': str(error).splitlines()[0][:160]}
        return jsonify(payload)

    @wiki_route('/ai/reindex', methods=('POST',), capability='can_manage_structure')
    def wiki_ai_reindex(cursor, ctx):
        """Пересобрать куски. Только база, без внешних вызовов."""
        article_id = request.args.get('article_id')
        force = str(request.args.get('force') or '').strip() in ('1', 'true', 'yes')
        if article_id:
            try:
                target = int(article_id)
            except ValueError:
                return jsonify({'error': 'article_id должен быть числом'}), 400
            result = ai_index.reindex_article(cursor, target, force=force)
        else:
            result = ai_index.reindex_all(cursor, force=force)
        return jsonify({'result': result, 'index': ai_index.index_status(cursor)})

    @wiki_route('/ai/embed', methods=('POST',), capability='can_manage_structure')
    def wiki_ai_embed(cursor, ctx):
        """Досчитать векторы порцией. Вызывать повторно, пока pending_after > 0."""
        limit = _int_arg('limit', 25, 1, 100)
        try:
            result = ai_embed.embed_missing(cursor, limit=limit)
        except Exception as error:
            # Провайдер недоступен — это не ошибка раздела: помощник умеет
            # работать на одной лексике, и администратор должен увидеть причину.
            return jsonify({'error': 'провайдер векторов недоступен',
                            'detail': str(error).splitlines()[0][:200]}), 503
        return jsonify(result)

    @wiki_route('/ai/search')
    def wiki_ai_search(cursor, ctx):
        """Что найдёт помощник по этому вопросу в границах прав вызывающего."""
        query = (request.args.get('q') or '').strip()
        if not query:
            return jsonify({'error': 'нужен параметр q'}), 400
        limit = _int_arg('limit', 8, 1, 30)
        per_article = _int_arg('per_article', 3, 1, 10)

        space_id = effective_space(cursor, ctx, _space_id())
        scope = wiki_perimeter.assistant_perimeter(cursor, ctx, space_id)
        article_ids = scope['article_ids']

        query_vector = None
        vector_error = None
        if str(request.args.get('lexical_only') or '').strip() not in ('1', 'true'):
            try:
                query_vector = ai_embed.embed_query(query)
            except Exception as error:
                vector_error = str(error).splitlines()[0][:200]

        found = ai_retrieve.search_hybrid(
            cursor, article_ids=article_ids, query=query,
            query_vector=query_vector, limit=limit, per_article=per_article)
        # Ровно то, что получит /ask: строки «Списков Байги», записи
        # справочника и годы классификатора авто впереди статей.
        baiga = baiga_rows(cursor, ctx, query, space_id, (), sensitive_access_granted)
        directory = directory_rows(cursor, ctx, query, space_id)
        cars = classifier_rows(cursor, query, article_ids)
        rows = baiga + directory + cars + found['rows']

        return jsonify({
            'query': query,
            'perimeter_articles': len(article_ids),
            'branches': {**found['branches'], 'directory': len(directory),
                         'baiga': len(baiga), 'classifier': len(cars)},
            'degraded': found['degraded'],
            'vector_error': vector_error,
            # Поля берутся только те, что реально возвращает fuse(). Раньше здесь
            # стоял row['rrf'] — остаток от слияния по RRF, от которого отказались
            # по замеру; ключа в строках больше нет, и витрина падала с 500.
            # Регрессию закрывает тест на контракт строки (test_wiki_ai_fusion).
            'results': [{
                'rank': position,
                'chunk_id': row['chunk_id'],
                'article_id': row['article_id'],
                'title': row['title'],
                'slug': row['slug'],
                'heading_path': row['heading_path'],
                'requires_ack': row['requires_ack'],
                'score': row.get('score'),
                'similarity': row.get('similarity'),
                'found_by': row['found_by'],
                'preview': row['text'][:400],
                'source_kind': row.get('source_kind') or 'article',
                'tab': row.get('tab'),
                'ref_id': row.get('ref_id'),
            } for position, row in enumerate(rows, start=1)],
        })

    # ── Чат ──────────────────────────────────────────────────────────────────
    #
    # Про удержание соединения из пула. Обработчик держит курсор всё время
    # работы, включая вызов модели. Посчитано, а не отложено: основной провайдер
    # отвечает 0,5-1,1 с, а его же минутный лимит (12 000 токенов на всю
    # организацию, около 5 вопросов в минуту) ограничивает поток сверху. Пять
    # вопросов по две секунды — это 10 секунд занятости соединения на минуту,
    # то есть в среднем 0,17 соединения из 40. Даже десятикратный запас не
    # приближается к пулу. Опасный сценарий из разведки («десять одновременных
    # вопросов по 15 секунд») лимитами провайдера физически исключён. Пересмотреть
    # придётся на этапе 7 вместе со стримингом: там вызов живёт дольше и роут
    # надо будет объявлять вручную, вне wiki_route.

    @wiki_route('/ai/chats')
    def wiki_ai_chats(cursor, ctx):
        limit = _int_arg('limit', 30, 1, 100)
        offset = _int_arg('offset', 0, 0, 10000)
        return jsonify({'chats': ai_store.list_chats(cursor, ctx['user_id'],
                                                     limit=limit, offset=offset)})

    @wiki_route('/ai/chats', methods=('POST',))
    def wiki_ai_chat_create(cursor, ctx):
        # Пространство фронт присылал телом и раньше — просто никто его не
        # читал. Ответу оно и не нужно (периметр сужается на каждом вопросе),
        # а вот отчёту «о чём спрашивают, а в вике нет» без него не отличить
        # вопрос к «Тез» от вопроса к «Таксопаркам».
        return jsonify({'chat': ai_store.create_chat(
            cursor, ctx['user_id'],
            space_id=effective_space(cursor, ctx, _space_id()))})

    @wiki_route('/ai/chats/<int:chat_id>')
    def wiki_ai_chat_read(cursor, ctx, chat_id):
        chat = ai_store.owned_chat(cursor, ctx['user_id'], chat_id)
        if not chat:
            return jsonify({'error': 'чат не найден'}), 404
        scope = wiki_perimeter.assistant_perimeter(
            cursor, ctx, effective_space(cursor, ctx, _space_id()))
        messages = ai_store.chat_messages(
            cursor, chat_id, visible_article_ids=scope['article_ids'],
            # Источник-справочник — по доступу к вкладке СЕЙЧАС, как и статья.
            directory_access=wiki_directory.access_map(cursor, ctx),
            # Источник «Списки Байги» — по доступу к разделу СЕЙЧАС. Функцией:
            # проверка стоит запроса, а таких источников в большинстве чатов нет.
            baiga_access=lambda: baiga_access_now(cursor, ctx, sensitive_access_granted))
        # Вопросы, переданные супервайзеру (wiki/questions.py): отказ получает
        # состояние передачи, ответ — имя супервайзера. Открыл разговор — значит
        # увидел ответ, и уведомление о нём гаснет.
        if wiki_questions.table_ready(cursor):
            wiki_questions.decorate_messages(
                messages, wiki_questions.chat_marks(cursor, chat_id))
            wiki_questions.mark_answers_seen(cursor, asker_id=ctx['user_id'],
                                             chat_id=chat_id)
        return jsonify({'chat': chat, 'messages': messages})

    @wiki_route('/ai/chats/<int:chat_id>', methods=('PATCH',))
    def wiki_ai_chat_rename(cursor, ctx, chat_id):
        payload = request.get_json(silent=True) or {}
        title = str(payload.get('title') or '').strip()
        if not title:
            return jsonify({'error': 'нужно название'}), 400
        if not ai_store.rename_chat(cursor, ctx['user_id'], chat_id, title[:120]):
            return jsonify({'error': 'чат не найден'}), 404
        return jsonify({'ok': True, 'title': title[:120]})

    @wiki_route('/ai/chats/<int:chat_id>', methods=('DELETE',))
    def wiki_ai_chat_delete(cursor, ctx, chat_id):
        # Идемпотентно: повторный вызов тоже 200. Двойной клик не должен
        # выглядеть ошибкой — та же логика, что в разборах ИИ после фикса.
        ai_store.delete_chat(cursor, ctx['user_id'], chat_id)
        return jsonify({'ok': True})

    @wiki_route('/ai/chats/<int:chat_id>/ask', methods=('POST',))
    def wiki_ai_ask(cursor, ctx, chat_id):
        payload = request.get_json(silent=True) or {}
        question = str(payload.get('question') or '').strip()
        if not question:
            return jsonify({'error': 'нужен вопрос'}), 400
        if len(question) > 1000:
            return jsonify({'error': 'вопрос слишком длинный'}), 400

        chat = ai_store.owned_chat(cursor, ctx['user_id'], chat_id)
        if not chat:
            return jsonify({'error': 'чат не найден'}), 404

        space_id = effective_space(cursor, ctx, _space_id())
        scope = wiki_perimeter.assistant_perimeter(cursor, ctx, space_id)
        if not scope['article_ids']:
            return jsonify({'error': 'нет доступных статей',
                            'detail': 'помощнику не выдан доступ ни к одной статье'
                                      ' — обратитесь к администратору вики'}), 409

        # История берётся ДО записи нового вопроса, иначе он попал бы в контекст
        # дважды — и как история, и как сам вопрос.
        history = ai_store.recent_turns(cursor, chat_id, limit=6)
        after_clarify = bool(history) and history[-1].get('kind') == 'clarify'

        # ПОИСК идёт по обогащённому запросу: короткая реплика вроде «Taxi24» или
        # «отправь ссылку» сама по себе не содержит темы. Правило целиком живёт в
        # слое ответа — там же, где его замер и тесты.
        search_query = ai_answer.enrich_query(question, history)

        query_vector = None
        try:
            query_vector = ai_embed.embed_query(search_query)
        except Exception:
            query_vector = None      # деградация до лексики, не отказ

        found = ai_retrieve.search_hybrid(
            cursor, article_ids=scope['article_ids'], query=search_query,
            query_vector=query_vector, limit=8, per_article=3)
        # Итоги недели Байги по названному водителю — из раздела «Списки Байги»,
        # тем, кому он открыт (baiga/assistant.py). Первыми: на вопрос о месте и
        # призе водителя отвечают они, а статьи об условиях акции — фон.
        #
        # Адреса офисов и комиссии Яндекса — из вкладок «Офисы» и «Города»,
        # живыми данными на сегодня (wiki/directory.py), карточки парков — из
        # вкладки «Парки» (wiki/park_cards.py). Впереди статей: при равной опоре
        # источником становится справочник, а в промпте у него своя подпись и
        # правило «при расхождении верен справочник».
        #
        # С какого года модель берут в тариф — из «Классификатора авто»
        # (wiki/classifier.py): годы по городам считает код, а не модель.
        lists = baiga_rows(
            cursor, ctx, question, space_id,
            # Разговор о водителе длиннее трёх реплик, которые помнит модель:
            # «какое место» → «сколько заработал» → «а на прошлой неделе» → «какой
            # приз». Вопросы берутся ДО записи нового — как и история выше.
            ai_store.recent_questions(cursor, chat_id, limit=baiga_assistant.PRIOR_TURNS),
            sensitive_access_granted)
        rows = (lists + directory_rows(cursor, ctx, question, space_id, search_query, history=history)
                + classifier_rows(cursor, question, scope['article_ids'], search_query, history=history)
                + found['rows'])

        asked = ai_store.append_message(cursor, chat_id, role='user', kind='question',
                                        text=question)
        try:
            result = ai_answer.compose(
                question, rows, ai_providers.generate,
                history=history,
                # Переспрашивать можно только у ХОЛОДНОГО короткого вопроса.
                # Два случая, когда нельзя:
                #   * предыдущая реплика помощника сама была уточнением — иначе
                #     разговор ходит по кругу;
                #   * вопрос короткий, но это продолжение темы (запрос обогащён
                #     предыдущим). Гейт видит только длину текущей реплики и
                #     считал двусмысленным «а для новичков» после ответа про
                #     байги, хотя контекст его однозначно определяет.
                allow_clarify=not after_clarify and search_query == question)
        except ai_providers.ProviderError as error:
            return jsonify({'error': 'ИИ недоступен',
                            'detail': str(error)[:300]}), 503

        meta = result.get('meta') or {}
        usage = meta.get('usage') or {}
        # Ответ, собранный со строками «Списков Байги», живёт за гейтами раздела:
        # в нём ФИО, номер ВУ и доход водителя. В разговоре автора он остаётся, а
        # за его пределы — в очередь «Вопросы операторов», которую читают и те,
        # кому раздел закрыт (админ, не возглавляющий отдел, администратор вики), —
        # не уходит ни сам, ни по кнопке (wiki/questions.py). Отказ строк не
        # содержит и передаётся как обычно: это настоящий пробел в базе знаний.
        gated_by = baiga_assistant.SOURCE_KIND if (lists and result['kind'] == 'answer') else None
        stored = ai_store.append_message(
            cursor, chat_id, role='assistant', kind=result['kind'],
            text=result['text'], provider=meta.get('provider'),
            model=meta.get('model'),
            elapsed_ms=int((meta.get('elapsed') or 0) * 1000) or None,
            input_tokens=usage.get('prompt_tokens'),
            output_tokens=usage.get('completion_tokens'),
            sources=result.get('sources') or (), gated_by=gated_by)
        ai_store.touch_chat(cursor, ctx['user_id'], chat_id,
                            first_question=question)

        # Отказ оператору — и ответ, признавший, что спрошенного в статьях нет, —
        # уходит супервайзеру его отдела (задача #321, wiki/questions.py). Под
        # савпоинтом: передача — продолжение ответа, а не его условие, и
        # сломавшаяся очередь не должна отнимать у оператора сам ответ.
        escalation = None
        # Ответ справочника регистрации («у парка диспетчерской для Рудного нет»)
        # — сведение, а не пробел в базе знаний: супервайзеру его не передаём.
        if (not gated_by
                and wiki_questions.should_escalate(ctx['otp_role'], result['kind'], result['text'])
                and not ai_answer.registration_answer(result)
                and wiki_questions.table_ready(cursor)):
            cursor.execute('SAVEPOINT wiki_question_escalate')
            try:
                escalation = wiki_questions.escalate(
                    cursor, asker_id=ctx['user_id'],
                    department_id=ctx['department_id'], space_id=space_id,
                    chat_id=chat_id, question_message_id=asked['id'],
                    refusal_message_id=stored['id'], question=question)
            except Exception:                            # noqa: BLE001
                cursor.execute('ROLLBACK TO SAVEPOINT wiki_question_escalate')
                logging.exception('Помощник: отказ не передан супервайзеру')
            else:
                cursor.execute('RELEASE SAVEPOINT wiki_question_escalate')

        return jsonify({
            'message_id': stored['id'],
            'kind': result['kind'],
            # Передан ли отказ супервайзеру. Витрина рисует по нему строку под
            # пузырём и начинает ждать ответа (assistant/useSupervisorReply.js).
            'escalation': escalation,
            # Ответ за гейтами раздела супервайзеру не передают — кнопки под ним нет.
            'gated_by': gated_by,
            'text': result['text'],
            'notes': result.get('notes') or [],
            'sources': [{
                'ord': position,
                'article_id': source.get('article_id'),
                'title': source.get('title'),
                'slug': source.get('slug'),
                'heading_path': source.get('heading_path'),
                'quote': source.get('quote'),
                # Цитату извлекает сервер, поэтому она дословна всегда, и флага
                # «подтверждена» больше нет. Отдаём другое: указала ли фрагмент
                # сама модель или сервер сопоставил его по пересечению с ответом.
                'attributed': bool(source.get('attributed')),
                'requires_ack': bool(source.get('requires_ack')),
                # Свежесть источника: архив или истёкший срок. Витрина рисует по
                # ней бейдж и оговорку — и рисует ИЗ ИСТОЧНИКОВ, а не из notes,
                # чтобы при перезагрузке истории пометка не пропадала (там же,
                # где приписка об ознакомлении, WikiAssistant.jsx).
                'stale': bool(source.get('stale')),
                'stale_note': source.get('stale_note') or '',
                'stale_kind': source.get('stale_kind') or '',
                # Справочник: чип открывает вкладку «Офисы»/«Города» на записи,
                # а не статью (статьи у него нет).
                'source_kind': source.get('source_kind') or 'article',
                'tab': source.get('tab'),
                'ref_id': source.get('ref_id'),
                'ref_city': source.get('ref_city'),
                # «Списки Байги»: чип открывает раздел на неделе (ref_id) и
                # водителе (ref_key — номер ВУ).
                'ref_key': source.get('ref_key'),
                'space_id': source.get('space_id'),
            } for position, source in enumerate(result.get('sources') or [])],
            'provider': meta.get('provider'),
            'model': meta.get('model'),
            'elapsed': meta.get('elapsed'),
            'degraded_search': found['degraded'],
        })

    @wiki_route('/ai/messages/<int:message_id>/feedback', methods=('POST',))
    def wiki_ai_feedback(cursor, ctx, message_id):
        payload = request.get_json(silent=True) or {}
        raw = payload.get('feedback')
        if raw not in (1, -1, 0, '1', '-1', '0'):
            return jsonify({'error': 'feedback должен быть 1, -1 или 0'}), 400
        if not ai_store.set_feedback(cursor, ctx['user_id'], message_id, int(raw)):
            return jsonify({'error': 'реплика не найдена'}), 404
        return jsonify({'ok': True})

    @wiki_route('/ai/messages/<int:message_id>/escalate', methods=('POST',))
    def wiki_ai_escalate(cursor, ctx, message_id):
        """«Отправить супервайзеру»: ответ помощника оператора не устроил (задача #321).

        Та же очередь, что у автоматической передачи отказа: вопрос уходит
        супервайзеру отдела, ответ приходит в этот же разговор. Отдел обязателен —
        без него вопрос лёг бы в очередь, которую не видит ни один супервайзер, и
        оператор ждал бы ответа, которого не будет.
        """
        if not wiki_questions.may_escalate_by_hand(ctx['otp_role']):
            return jsonify({'error': 'Передать вопрос супервайзеру может оператор или стажёр',
                            'code': 'WIKI_ESCALATE_FORBIDDEN'}), 403
        if not wiki_questions.table_ready(cursor):
            return jsonify({'error': 'Передача вопросов ещё разворачивается — попробуйте позже',
                            'code': 'WIKI_QUESTIONS_NOT_READY'}), 503
        if not ctx.get('department_id'):
            return jsonify({'error': 'У вас не указан отдел — вопрос некому передать',
                            'code': 'WIKI_ESCALATE_NO_DEPARTMENT'}), 409
        escalation, refusal = wiki_questions.escalate_by_asker(
            cursor, asker_id=ctx['user_id'], department_id=ctx['department_id'],
            space_id=effective_space(cursor, ctx, _space_id()), message_id=message_id)
        if refusal == 'not_found':
            return jsonify({'error': 'реплика не найдена'}), 404
        if refusal == 'gated':
            return jsonify({'error': 'Этот ответ собран по разделу «Списки Байги» — супервайзеру '
                                     'он не передаётся. Проверьте водителя в самом разделе',
                            'code': 'WIKI_ESCALATE_GATED'}), 409
        if refusal:
            return jsonify({'error': 'Супервайзеру передаётся ответ помощника',
                            'code': 'WIKI_ESCALATE_NOT_ANSWER'}), 409
        return jsonify({'escalation': escalation})
