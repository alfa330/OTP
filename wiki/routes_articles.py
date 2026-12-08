"""Эндпоинты статей раздела «Вики» (чтение).

Правка статей — этап 4; здесь только читающие пути. Все они без исключения
проходят через articles.visible_article_ids: если хоть один начнёт фильтровать
доступ по-своему, закрытая статья утечёт заголовком через «популярное» или
обратные ссылки.
"""

import logging

from flask import jsonify, redirect, request, send_file

from . import access as wiki_access
from . import article_access as wiki_article_access
from . import articles as wiki_articles
from . import directory as wiki_directory
from . import docx_export as wiki_docx
from . import file_urls as wiki_file_urls
from . import report_kit as wiki_report_kit
from . import guests as wiki_guests
from . import migration as wiki_migration
from . import parks as wiki_parks
from . import perimeter as wiki_perimeter
from . import queries
from . import registration as wiki_registration
from . import schema as wiki_schema
from . import search as wiki_search
from . import structure

logger = logging.getLogger(__name__)


def _int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _bucket():
    """Корзина витрины из запроса: «Статьи», «Черновики» или «Архив».

    Неизвестное значение — как отсутствующее: витрина отдаёт всё, что видно.
    Молчаливый отказ на опечатку в адресе здесь хуже широкой выдачи — периметр
    всё равно считается отдельно и ничего лишнего не пропустит.
    """
    value = (request.args.get('bucket') or '').strip()
    return wiki_schema.ARTICLE_BUCKETS.get(value)


def _section_filter():
    """Раздел из запроса: (section_id, только_без_раздела).

    ?section_id=none — статьи, не привязанные ни к одному разделу. Отдельное
    слово, а не 0 и не пустая строка: 0 неотличим от «не передали», а плитка
    «Без раздела» в каталоге обязана открываться.
    """
    raw = (request.args.get('section_id') or '').strip().lower()
    if raw == 'none':
        return None, True
    return _int_or_none(raw), False


# Потолок на выбор в фильтрах. Не защита, а страховка от адреса, собранного
# руками: сотня id в ANY(...) стоит дороже, чем стоит сам фильтр, а выбрать
# столько людей в списке нельзя — их там меньше.
_MAX_FILTER_VALUES = 50


def _article_types():
    """Типы статьи из запроса — только из белого списка, СПИСКОМ.

    getlist, а не get: фильтр в поиске позволяет отметить сразу несколько типов
    («регламенты и инструкции»), и адрес несёт ?article_type=a&article_type=b.
    Одиночное значение при этом продолжает работать как раньше — getlist вернёт
    список из одного элемента.

    Неизвестные значения гасим молча, а не в 400: фильтр — украшение выдачи, и
    опечатка в адресе не повод отказать человеку в списке статей. Пустой список
    возвращаем как None — «фильтр не задан», а не «ничего не показывать».
    """
    values = [v.strip() for v in request.args.getlist('article_type')]
    wanted = [v for v in values if v in wiki_schema.ARTICLE_TYPES]
    # dict.fromkeys, а не set: порядок значений в адресе сохраняем, иначе
    # одинаковые запросы давали бы разный текст SQL и разный план в кэше.
    return list(dict.fromkeys(wanted))[:_MAX_FILTER_VALUES] or None


def _author_ids():
    """Создатели статьи из запроса: ?author_id=12&author_id=34.

    Проверять принадлежность id периметру не нужно и негде: фильтр СУЖАЕТ уже
    посчитанное множество видимых статей, и чужой id просто не совпадёт ни с
    одной строкой. Утечь через него нечему.
    """
    ids = [_int_or_none(v) for v in request.args.getlist('author_id')]
    return list(dict.fromkeys(i for i in ids if i))[:_MAX_FILTER_VALUES] or None


def register(bp, wiki_route, db, log_ip, gcs):
    """gcs — словарь с ключами signed_url и bucket_name (внедряются из bot_schedule2)."""

    # Цепочка «субъекты → разделы → статьи» живёт в wiki/perimeter.py: её же
    # считает ИИ-помощник, и второй реализации быть не должно — именно на таком
    # раздвоении сломалась исходная вика (см. шапку wiki/perimeter.py).
    _perimeter = wiki_perimeter.read_perimeter

    def _browse(cursor, ctx):
        """Периметр ВИТРИНЫ: список, поиск, подсказки, главная раздела.

        По умолчанию личный — человек видит то, к чему имеет отношение.
        Администратор доступов может попросить показать всё содержимое портала
        (?scope=all, переключатель в интерфейсе): без этого он не найдёт статью,
        которую его же попросили починить. Просьба явная и от постороннего
        ничего не открывает — способность проверяется здесь же.
        """
        wants_all = (str(request.args.get('scope') or '').strip().lower() == 'all'
                     and bool(ctx['capabilities'].get('can_manage_access')))
        # Пространство, выбранное переключателем в шапке. Сужает витрину до
        # одной вики: у супер-админа их несколько, а на экране живёт одна.
        # Проверять принадлежность параметра не нужно — сужаем УЖЕ посчитанный
        # периметр, и чужого пространства в нём нет по построению.
        return _perimeter(cursor, ctx, master_key=wants_all,
                          space_id=_int_or_none(request.args.get('space_id')))

    # ── Список ───────────────────────────────────────────────────────────
    @wiki_route('/articles')
    def wiki_articles_list(cursor, ctx):
        subjects, sections, visible = _browse(cursor, ctx)
        limit = min(max(_int_or_none(request.args.get('limit')) or 50, 1), 200)
        offset = max(_int_or_none(request.args.get('offset')) or 0, 0)
        section_id, orphans_only = _section_filter()
        items = wiki_articles.list_articles(
            cursor, visible,
            section_id=section_id,
            orphans_only=orphans_only,
            status=(request.args.get('status') or None),
            statuses=_bucket(),
            article_types=_article_types(),
            query=(request.args.get('q') or None),
            limit=limit, offset=offset,
        )
        # Что человек вправе СДЕЛАТЬ с каждой статьёй — в самой выдаче: меню
        # действий в каталоге иначе предлагало бы «Редактировать» на статье,
        # которую сервер тут же откажется править. Роль такого ответа не даёт —
        # у статьи есть свои правила доступа, и знать про них может только тот,
        # кто их считает. Расчёт стоит два запроса на весь список, независимо от
        # его длины (permissions_for_articles).
        rights = wiki_articles.permissions_for_articles(
            cursor, ctx, items, subjects, sections, queries.section_rules_for_user)
        # Та же метка, что в выдаче поиска: «Все статьи» — вторая дверь, через
        # которую старая вики встаёт рядом с живыми статьями.
        closed = wiki_perimeter.ai_closed_names(cursor, [item['id'] for item in items])
        for item in items:
            item['permissions'] = wiki_access.permissions_only(rights[item['id']])
            item['ai_closed_in'] = closed.get(item['id'])
        return jsonify({"items": items, "total_visible": len(visible)})

    # ── Каталог по разделам ──────────────────────────────────────────────
    @wiki_route('/catalog')
    def wiki_catalog(cursor, ctx):
        """Плитки вкладки «Статьи»: разделы периметра и число статей в каждом.

        Периметр тот же ЛИЧНЫЙ, что у списка и поиска (_browse): плитка обязана
        открываться тем же содержимым, которое отдаст /articles по этому разделу.
        Считай их разные периметры — и раздел показывал бы «12 статей», а внутри
        лежало три.

        Архивные разделы и пространства отсеяны: архивируют обычно дубль с тем
        же именем, и в сетке плиток он неотличим от живого (см. sectionPicker.js
        во фронте — там та же причина).

        totals отдаём отдельно от суммы по разделам: статья лежит сразу в
        нескольких разделах, и сумма плиток её посчитала бы дважды. Именно
        totals стоит на счётчиках главной, поэтому «29 статей» и список за
        плиткой берутся из одного числа.
        """
        # Каталог — инструмент того, кто ВЕДЁТ базу знаний: он выкладывает разом
        # черновики, архив и объём каждого раздела. По решению владельца
        # читателю его не показывают, и гейт стоит здесь, а не только в меню:
        # гард во фронте отсекает вкладку, но не запрос по прямому адресу.
        caps = ctx['capabilities']
        if not (caps.get('can_create') or caps.get('can_edit') or caps.get('can_publish')):
            return jsonify({
                "error": "Каталог статей доступен редакторам вики",
                "code": "WIKI_EDITOR_ONLY",
            }), 403

        _subjects, allowed, visible = _browse(cursor, ctx)
        counts = wiki_articles.catalog_counts(cursor, visible)

        sections = [
            {
                'id': section['id'],
                'space_id': section['space_id'],
                'parent_section_id': section['parent_section_id'],
                'name': section['name'],
                'icon': section['icon'],
                'department_name': section['department_name'],
                'counts': counts['sections'].get(section['id'],
                                                 {k: 0 for k in wiki_schema.ARTICLE_BUCKETS}),
            }
            for section in structure.list_sections(cursor, include_archived=False)
            if section['id'] in allowed
        ]
        used_spaces = {s['space_id'] for s in sections}
        spaces = [
            {'id': sp['id'], 'name': sp['name'], 'icon': sp['icon']}
            for sp in structure.list_spaces(cursor, include_archived=False)
            if sp['id'] in used_spaces
        ]
        return jsonify({
            "spaces": spaces,
            "sections": sections,
            # Наследие импорта: статья без единого раздела. Плитку рисуем только
            # когда такие статьи есть — пустая строка «Без раздела» в каталоге
            # была бы вопросом без ответа.
            "orphans": counts['orphans'],
            "totals": counts['totals'],
            "sections_total": len(sections),
            # Остаток работы по переносу из внешней вики. Здесь, а не отдельным
            # запросом: периметр уже посчитан, и второй его расчёт ради одного
            # счётчика был бы платой ни за что. Из этого числа интерфейс решает,
            # показывать ли половину «Перенос», поэтому периметр обязан быть тот
            # же, что у очереди за ней.
            "migration": wiki_migration.totals_for(cursor, visible),
        })

    # ── Тренажёры ────────────────────────────────────────────────────────
    @wiki_route('/trainers')
    def wiki_trainers(cursor, ctx):
        """Где какой тренажёр вставлен — для вкладки «Тренажёры».

        Сами сценарии сервер не знает и знать не должен: они собраны во фронте
        (src/components/wiki/trainers), потому что тренажёр — это экраны и
        реплики помощника, а не данные. Сервер отвечает на единственный вопрос,
        который во фронте не выяснить: в каких статьях кнопка уже стоит.

        Гейт тот же, что у каталога, и по той же причине: вкладка принадлежит
        тому, кто ведёт базу знаний, а гард во фронте не защищает прямой запрос.
        """
        caps = ctx['capabilities']
        if not (caps.get('can_create') or caps.get('can_edit') or caps.get('can_publish')):
            return jsonify({
                "error": "Тренажёры доступны редакторам вики",
                "code": "WIKI_EDITOR_ONLY",
            }), 403

        _subjects, _allowed, visible = _browse(cursor, ctx)
        return jsonify({"usages": wiki_articles.trainer_usages(cursor, visible)})

    # ── Поиск ────────────────────────────────────────────────────────────
    @wiki_route('/search')
    def wiki_search_articles(cursor, ctx):
        """Полнотекстовый поиск в границах периметра.

        Выдача пересекается с visible_article_ids так же, как список: подсказки
        поиска — это читающий путь, и без фильтра закрытая статья утекла бы
        заголовком и сниппетом.

        Фильтры (тип документа, создатель, область поиска) СУЖАЮТ выдачу и
        никогда её не расширяют: периметр считается до них и от них не зависит.
        Поэтому проверять значения фильтров на принадлежность человеку не нужно
        — чужой автор или тип просто не совпадёт ни с одной видимой статьёй.
        """
        query = (request.args.get('q') or '').strip()
        if len(query) < 2:
            return jsonify({"items": [], "query": query, "directory": []})

        _subjects, _sections, visible = _browse(cursor, ctx)
        limit = min(max(_int_or_none(request.args.get('limit')) or 20, 1), 50)
        # Область поиска приходит в ?match=, а НЕ в ?scope=: ?scope=all уже
        # занят переключателем периметра «показать весь портал» (_browse), и
        # второе значение в том же параметре тихо ломало бы одно из двух.
        scope = wiki_search.normalize_scope(request.args.get('match'))
        article_types = _article_types()
        author_ids = _author_ids()
        section_id = _int_or_none(request.args.get('section_id'))
        items = wiki_search.search(
            cursor, visible, query,
            section_id=section_id,
            article_types=article_types,
            author_ids=author_ids,
            scope=scope,
            limit=limit,
            with_trigram=wiki_schema.trigram_available(cursor),
        )
        # Метка «из закрытого от помощника раздела» — именем этого раздела, одним
        # запросом на всю выдачу. Без неё статья «Старой вики» стоит в поиске рядом
        # с живым двойником и от него неотличима (решение владельца 04.11.2026).
        closed = wiki_perimeter.ai_closed_names(cursor, [item['id'] for item in items])
        for item in items:
            item['ai_closed_in'] = closed.get(item['id'])

        # Адреса офисов и комиссии Яндекса живут во вкладках «Офисы» и «Города»,
        # а не в статьях (wiki/directory.py). Отдельным полем, а не в items:
        # items читают как статьи (карточки витрины, открытие по slug).
        # Фильтры — про статьи (вид, создатель, «только в названии», раздел):
        # при них справочник молчит. Его сбой поиск не роняет — под савпоинтом,
        # как журнал ниже.
        directory = []
        if not (article_types or author_ids or section_id or scope != wiki_search.MATCH_ALL):
            requested = _int_or_none(request.args.get('space_id'))
            # «Рудный регистрация» — сначала город, куда регистрировать
            # (wiki/registration.py), потом офисы и комиссии города. Своим
            # савпоинтом: сбой регистрации не должен отнимать адрес офиса.
            registration = []
            cursor.execute('SAVEPOINT wiki_search_registration')
            try:
                registration = wiki_registration.search(cursor, ctx, query,
                                                        requested_space=requested)
            except Exception:
                cursor.execute('ROLLBACK TO SAVEPOINT wiki_search_registration')
                logger.exception('wiki: регистрация в поиске не ответила')
                registration = []
            else:
                cursor.execute('RELEASE SAVEPOINT wiki_search_registration')
            cursor.execute('SAVEPOINT wiki_search_directory')
            try:
                directory = wiki_directory.search(cursor, ctx, query, requested_space=requested)
            except Exception:
                cursor.execute('ROLLBACK TO SAVEPOINT wiki_search_directory')
                logger.exception('wiki: справочник в поиске не ответил')
                directory = []
            else:
                cursor.execute('RELEASE SAVEPOINT wiki_search_directory')
            directory = registration + directory

        # Запрос — в журнал. Под савпоинтом: поиск и запись идут в ОДНОЙ
        # транзакции, и падение INSERT'а иначе превратило бы рабочую выдачу в
        # 500 «Внутренняя ошибка раздела». Журнал — приставка к поиску, и цена
        # его поломки не должна быть выше цены самой поломки.
        #
        # Размер периметра пишется рядом с числом находок намеренно: ноль
        # находок при периметре в три статьи и при периметре в тридцать шесть —
        # разные диагнозы, и лечатся они по-разному (написать статью против
        # выдать доступ).
        cursor.execute('SAVEPOINT wiki_search_log')
        try:
            wiki_search.log_query(
                cursor,
                user_id=ctx['user_id'],
                query=query,
                # Справочник — тоже ответ: «офис алматы» с адресом из вкладки
                # не дыра в базе знаний, и отчёт «искали и не нашли» не должен
                # звать писать о нём статью.
                results_count=len(items) + len(directory),
                perimeter_size=len(visible),
                department_id=ctx.get('department_id'),
                space_id=_int_or_none(request.args.get('space_id')),
                # Ноль находок при заданном фильтре — не дыра в базе знаний, а
                # «статья не того вида». Отчёт «искали и не нашли» такие строки
                # пропускает (wiki/analytics.py), и отличить их можно только
                # здесь — на выходе из поиска фильтров уже не видно.
                filtered=bool(article_types or author_ids
                              or scope != wiki_search.MATCH_ALL),
            )
        except Exception:
            cursor.execute('ROLLBACK TO SAVEPOINT wiki_search_log')
        else:
            cursor.execute('RELEASE SAVEPOINT wiki_search_log')

        return jsonify({"items": items, "query": query, "directory": directory})

    @wiki_route('/search/authors')
    def wiki_search_authors(cursor, ctx):
        """Кем написаны статьи периметра — для фильтра «создатель».

        Периметр тот же ВИТРИННЫЙ (_browse), что у самого поиска: список авторов
        обязан совпадать с тем, чьи статьи человек в этой выдаче встретит.
        Посчитай мы его по полному периметру или по таблице users — в фильтре
        появились бы люди, по которым поиск всегда возвращает пусто.
        """
        _subjects, _sections, visible = _browse(cursor, ctx)
        return jsonify({"items": wiki_articles.authors_of(cursor, visible)})

    @wiki_route('/suggest')
    def wiki_suggest(cursor, ctx):
        """Подсказки по мере ввода — с двух символов, как в оригинале."""
        query = (request.args.get('q') or '').strip()
        if len(query) < 2:
            return jsonify({"items": []})
        _subjects, _sections, visible = _browse(cursor, ctx)
        return jsonify({"items": wiki_search.suggest(
            cursor, visible, query,
            with_trigram=wiki_schema.trigram_available(cursor))})

    # ── Главная раздела ──────────────────────────────────────────────────
    @wiki_route('/home')
    def wiki_home(cursor, ctx):
        """Недавнее, популярное и избранное — строго в границах периметра."""
        _subjects, _sections, visible = _browse(cursor, ctx)
        return jsonify(wiki_articles.recent_and_popular(cursor, visible, ctx['user_id']))

    # ── Статья ───────────────────────────────────────────────────────────
    @wiki_route('/articles/<slug>')
    def wiki_article_by_slug(cursor, ctx, slug):
        subjects, sections, visible = _perimeter(cursor, ctx)

        article = wiki_articles.get_article(cursor, slug=slug)
        if not article:
            return jsonify({"error": "Статья не найдена"}), 404

        # 404, а не 403: сообщение «нет доступа» само по себе раскрывает, что
        # статья с таким адресом существует. Для строгого режима это важно.
        if article['id'] not in visible:
            return jsonify({"error": "Статья не найдена"}), 404

        section_rules = queries.section_rules_for_user(
            cursor, [s for s in article['section_ids'] if s in sections],
            subjects, ctx['user_id'])
        flat_section_rules = [rule for rules in section_rules.values() for rule in rules]
        article_rules = wiki_articles.article_rules_for_user(
            cursor, [article['id']], subjects, ctx['user_id']).get(article['id'], [])

        # Гостевая выдача: до какого срока статья открыта этому человеку.
        # Считается ДО прав, потому что она и есть основание читать, когда
        # других оснований нет: правил на человека не выписано, автором он не
        # является, и без этой строки resolve_article_permissions вернул бы
        # can_read=False на статье, которую витрина ему уже показала (гость
        # попадает в _VISIBLE_ARTICLES_SQL своей веткой). Расхождение витрины и
        # прав читалось бы как «статья открылась пустой».
        guest_until = wiki_guests.article_grant_expiry(
            cursor, ctx['user_id'], article['id'], article['section_ids'])

        permissions = wiki_access.resolve_article_permissions(
            capabilities=ctx['capabilities'],
            visibility_mode=article['visibility_mode'],
            strict_mode=article['strict_mode'],
            section_rules=flat_section_rules,
            article_rules=article_rules,
            otp_role=ctx['otp_role'],
            is_article_owner=(article['author_id'] == ctx['user_id']
                              or article['owner_user_id'] == ctx['user_id']),
            guest_allows_read=bool(guest_until),
        )

        # Обход строгого режима обязан попасть в журнал: это и есть смысл режима.
        if permissions.get('_bypassed_restriction') and article['strict_mode']:
            queries.log_action(
                cursor, actor_id=ctx['user_id'], action='article.strict_bypass',
                entity_type='article', entity_id=article['id'],
                details={'slug': article['slug'], 'reason': permissions['_reason']},
                ip_address=log_ip())

        # purpose=link — окно «Ссылка на статью» в редакторе берёт тело ради
        # списка заголовков (08.12.2026). Это не чтение: засчитай его — у
        # статьи рос бы счётчик просмотров, а у автора ссылки в «Недавнем» на
        # главной оседали бы статьи, которых он не открывал. Права и периметр
        # те же: признак снимает только учёт просмотра.
        if request.args.get('purpose') != 'link':
            wiki_articles.register_view(cursor, article['id'], ctx['user_id'], log_ip(),
                                        department_id=ctx.get('department_id'),
                                        role=ctx.get('otp_role'))

        article['permissions'] = wiki_access.permissions_only(permissions)
        article['why'] = permissions['_reason']
        # Срок кладём в ответ, только если гостевая выдача и ЕСТЬ основание
        # читать (reason сказал именно это). У человека, которому статья открыта
        # и правилом тоже, подпись «доступ до 5 сентября» была бы неправдой:
        # пятого он её увидит как обычно, и предупреждение об исчезновении
        # доступа читалось бы как сбой.
        #
        # Бессрочная выдача поле не снимает: по нему экран прячет «Историю»
        # (гостю её не отдаёт и сервер — routes_edit._history_denied). Даты в
        # нём тогда нет, и подписи срока экран не рисует (permanent).
        article['guest_access'] = (
            wiki_guests.expiry_payload(guest_until, wiki_guests.now_almaty())
            if guest_until and permissions['_reason'] == 'гостевой доступ' else None)
        article['backlinks'] = wiki_articles.backlinks(cursor, article['id'], visible)
        # «Связанные материалы» считаются из ТЕЛА, которое уже здесь, а не из
        # таблицы связей: блок обязан совпадать с тем, что человек видит в
        # тексте. Отдельного роута нет намеренно — периметр в этом обработчике
        # уже посчитан, и вторая дверь стоила бы второго его расчёта и второго
        # места, где правило «404 вместо 403» пришлось бы повторить руками.
        article['related'] = wiki_articles.related_articles(
            cursor, article.get('content'), article['id'], visible)
        article['is_favorite'] = wiki_articles.is_favorite(
            cursor, ctx['user_id'], article['id'])
        # Получит ли человек список «кому открыта статья» (только супер-админ).
        # Признак считает сервер и отдаёт готовым: по нему страница называет
        # кнопку справки — «Доступ» или «Расположение», — а вторая формула во
        # фронте однажды разошлась бы с дверью /articles/<id>/access.
        article['can_view_readers'] = wiki_article_access.sees_readers(ctx)
        # Скачает ли человек статью файлом Word (администратор и выше). Признак
        # тоже считает сервер: кнопка «Скачать» рисуется по нему, а дверь
        # /articles/<id>/docx проверяет ту же формулу — кнопка не появится у
        # того, кому дверь ответит отказом.
        article['can_download'] = wiki_access.may_export(ctx['otp_role'])
        # «История» — не стажёру: в вики у него только тренажёры (08.12.2026), и
        # дверь истории ему закрыта (access.TRAINERS_ONLY_ROUTES). Кнопка
        # рисуется по этому признаку — иначе она отвечала бы отказом.
        article['can_view_history'] = not wiki_access.trainers_only(
            ctx['otp_role'], is_department_head=bool(ctx['headed_department_ids']))
        article['file_urls'] = _display_urls(cursor, ctx, article, visible)
        return jsonify(article)

    # ── Избранное ────────────────────────────────────────────────────────
    @wiki_route('/articles/<int:article_id>/favorite', methods=('POST', 'DELETE'))
    def wiki_article_favorite(cursor, ctx, article_id):
        _subjects, _sections, visible = _perimeter(cursor, ctx)
        if article_id not in visible:
            return jsonify({"error": "Статья не найдена"}), 404
        favorite = request.method == 'POST'
        wiki_articles.set_favorite(cursor, ctx['user_id'], article_id, favorite)
        # Возвращаем состояние, а не голое «ok»: интерфейс рисует звезду по
        # ответу сервера, и договариваться о нём догадками не должен.
        return jsonify({"status": "ok", "is_favorite": favorite})

    # ── Где лежит статья и кому она открыта ──────────────────────────────
    #
    # Дверь ТОЛЬКО НА ЧТЕНИЕ, и отвечает она на два вопроса разным людям
    # (решение владельца 06.10.2026: «кому открыт — у суперадмина, а где
    # находится сама статья — редакторам и выше»):
    #
    #   * где лежит — тому, кто вправе статью править. Гейт — то же эффективное
    #     право can_edit, по которому на странице стоит кнопка «Править» и по
    #     которому сервер принимает правку: считается одной функцией, чтобы
    #     кнопка не появлялась у того, кому эта дверь ответит отказом;
    #   * кому открыта (поимённый список) — только супер-админу. Он же входит и
    #     без права правки: роль вики, назначенная руками, способности у него
    #     отнять может, а «выше редактора» он остаётся.
    #
    # Лестница выдачи (GRANT_CEILING) сюда не относится: она про то, кто доступ
    # РАЗДАЁТ. Узнать, где лежит его текст, вправе и тот, кому раздавать не по
    # чину, — например тренер или автор статьи.
    @wiki_route('/articles/<int:article_id>/access')
    def wiki_article_access_view(cursor, ctx, article_id):
        subjects, sections, visible = _perimeter(cursor, ctx)
        # 404, а не 403: как и у самой статьи, «нет доступа» раскрыло бы, что
        # статья с таким номером существует.
        if article_id not in visible:
            return jsonify({"error": "Статья не найдена"}), 404
        # Карточкой из списка, без тела: справке оно не нужно, а у больших
        # статей это сотни килобайт на каждое открытие окна.
        rows = wiki_articles.list_articles(cursor, [article_id], limit=1)
        if not rows:
            return jsonify({"error": "Статья не найдена"}), 404
        article = rows[0]

        with_people = wiki_article_access.sees_readers(ctx)
        if not with_people:
            permissions = wiki_articles.effective_permissions(
                cursor, ctx, article, subjects, sections, queries.section_rules_for_user)
            if not permissions.get('can_edit'):
                return jsonify({
                    "error": "Расположение статьи видит тот, кто вправе её править",
                    "code": "WIKI_FORBIDDEN",
                }), 403

        return jsonify(wiki_article_access.describe(
            cursor, ctx, article, sections, with_people=with_people))

    def _readable_files(cursor, ctx, article, visible):
        """Строки файлов, на которые ссылается тело статьи и которые читателю можно отдать.

        ПРАВИЛО ДОСТУПА ЗДЕСЬ ТО ЖЕ, ЧТО У РУЧКИ /file/<id> НИЖЕ, и повторено
        оно намеренно: тело статьи вправе ссылаться на файл, скопированный из
        ЧУЖОЙ статьи — картинку вместе с разметкой переносят копированием, — и
        выдача «на всё, что упомянуто в тексте» раздавала бы файлы из статей,
        которых читателю не видно. Одна функция на обе двери — подпись для
        витрины (_display_urls) и картинки в файле Word (/articles/<id>/docx):
        второй экземпляр правила разошёлся бы с первым молча.
        """
        ids = wiki_file_urls.ids_in(article.get('content'))
        if not ids:
            return []
        allowed = []
        for row in wiki_articles.files_for_display(cursor, ids):
            owner_article = row.get('article_id')
            if owner_article:
                if owner_article in visible:
                    allowed.append(row)
            elif row.get('uploaded_by') == ctx['user_id']:
                # Файл, ещё не привязанный к статье: так выглядит картинка,
                # загруженная в редакторе до первого сохранения.
                allowed.append(row)
        return allowed

    def _display_urls(cursor, ctx, article, visible):
        """{id файла: подписанный адрес} для картинок ТЕЛА статьи.

        Зачем это в ответе отдельным полем, а не подстановкой прямо в content:
        то же тело уезжает в РЕДАКТОР, а он сохраняет то, что ему показали.
        Подписанный адрес, попавший в базу, через три часа стал бы битой
        картинкой навсегда, а файл с таким адресом перестал бы привязываться к
        статье (wiki/edit.py: link_content_files ищет /api/wiki/file/<id>) — то
        есть был бы виден одному загрузившему. Поэтому в теле остаётся
        постоянный адрес, а подстановка живёт на витрине (WikiArticle.jsx).

        Кому какой файл можно, решает _readable_files. Подписи не досталось —
        витрина покажет прежний адрес ручки, то есть ровно то, что было до
        этой правки.
        """
        allowed = _readable_files(cursor, ctx, article, visible)
        if not allowed:
            return {}
        return wiki_file_urls.sign_files(gcs, allowed)

    # ── Статья файлом Word ───────────────────────────────────────────────
    # Стоит ПОСЛЕ _display_urls намеренно: страж tests/test_wiki_article_access.py
    # (test_door_does_not_write) читает исходник от двери /access до
    # _display_urls и требует, чтобы та дверь ничего не писала. Эта дверь
    # пишет в журнал — и должна, — поэтому живёт ниже границы стража.
    @wiki_route('/articles/<int:article_id>/docx')
    def wiki_article_docx(cursor, ctx, article_id):
        """Статья файлом .docx — администратору и выше (access.may_export).

        Порядок проверок: сначала должность, потом периметр. Отказ по должности
        один на все номера статей, поэтому существования статьи он не
        раскрывает; а невидимая статья отвечает 404, как и сама статья по
        слагу — «нет доступа» раскрыло бы, что статья с таким номером есть.

        Картинки тела идут в файл по тому же правилу, что подписи для витрины
        (_readable_files): кадр из чужой статьи, скопированный вместе с
        разметкой, в документ не попадает — на его месте пометка.

        Запись в журнал обязательна: файл — ещё одна дверь, через которую текст
        покидает портал (как история версий и поиск), и вопрос «кто унёс
        регламент» журнал обязан отвечать.
        """
        if not wiki_access.may_export(ctx['otp_role']):
            return jsonify({
                "error": "Скачивать статьи файлом могут администраторы и выше",
                "code": "WIKI_FORBIDDEN",
                "required": "admin",
            }), 403
        if not wiki_docx.available():
            return jsonify({"error": "Выгрузка в Word на сервере не настроена"}), 503

        _subjects, _sections, visible = _perimeter(cursor, ctx)
        if article_id not in visible:
            return jsonify({"error": "Статья не найдена"}), 404
        article = wiki_articles.get_article(cursor, article_id=article_id)
        if not article:
            return jsonify({"error": "Статья не найдена"}), 404

        files = {str(row['id']).lower(): row
                 for row in _readable_files(cursor, ctx, article, visible)}
        client = gcs.get('client') if gcs else None

        def fetch_image(file_id):
            row = files.get(str(file_id).lower())
            if not row or not client:
                return None
            blob = client().bucket(row['bucket']).blob(row['blob_path'])
            return blob.download_as_bytes(), row.get('content_type') or ''

        stream, stats = wiki_docx.build_document(
            article,
            section_paths=_section_paths(cursor, article['section_ids']),
            # Адрес портала для внутренних ссылок присылает интерфейс: сервер
            # его не знает (фронт живёт на GitHub Pages с базовым путём).
            # Чужое значение отбрасывается — ссылки остаются текстом.
            portal_url=wiki_docx.portal_address(request.args.get('portal')),
            fetch_image=fetch_image,
            exported_at=wiki_report_kit.now_almaty(),
        )
        queries.log_action(
            cursor, actor_id=ctx['user_id'], action='article.export',
            entity_type='article', entity_id=article['id'],
            details={'slug': article['slug'], 'format': 'docx', 'images': stats['images']},
            ip_address=log_ip())
        return send_file(
            stream,
            mimetype=wiki_docx.DOCX_MIME,
            as_attachment=True,
            download_name=wiki_docx.file_name(article['title']),
        )

    def _section_paths(cursor, section_ids):
        """[[«Пространство», «Раздел», «Подраздел»], …] — где лежит статья.

        Путь — тот же, что в окне «Расположение» (article_access.display_path):
        живой раздел под архивным родителем показывается от корня пространства,
        и документ не должен называть место иначе, чем экран.
        """
        chains = wiki_article_access.section_chains(cursor, section_ids)
        if not chains:
            return []
        space_ids = sorted({chain[0]['space_id'] for chain in chains.values()
                            if chain and chain[0].get('space_id')})
        spaces = {}
        if space_ids:
            cursor.execute('SELECT id, name FROM wiki_spaces WHERE id = ANY(%s)',
                           (space_ids,))
            spaces = {row[0]: row[1] for row in (cursor.fetchall() or [])}
        paths = []
        for section_id in sorted(chains):
            chain = chains[section_id]
            path = wiki_article_access.display_path(chain)
            if not path:
                continue
            space = spaces.get(chain[0].get('space_id'))
            paths.append(([space] if space else []) + [node['name'] for node in path])
        return paths

    # ── Файлы ────────────────────────────────────────────────────────────
    def _file_record_for(cursor, ctx, file_id):
        """Строка файла, если человеку его можно отдать, иначе None.

        Одно правило на обе двери — редирект /file/<id> и свежую подпись
        /file/<id>/url: вторая копия разошлась бы с первой молча.
        """
        record = wiki_articles.get_file(cursor, file_id)
        if not record:
            return None
        # Ролик, который ещё едет в бакет (wiki/videos.py), не отдаём никому —
        # даже загрузившему: объекта под строкой ещё нет или он неполный.
        if record.get('upload_state'):
            return None

        if record['article_id']:
            _subjects, _sections, visible = _perimeter(cursor, ctx)
            if record['article_id'] not in visible:
                return None
        elif record.get('uploaded_by') != ctx['user_id']:
            # Файл ещё не привязан к статье (загружен в редактор или пришёл из
            # импорта). Пока привязки нет, проверять нечего — значит доступ
            # только у того, кто его загрузил.
            #
            # Кроме одного случая: файл может быть картинкой СПРАВОЧНИКА —
            # логотипом парка. Статьи у него нет и не будет, а видеть его
            # обязаны все, кому видно само пространство: иначе аватарка парка
            # открывалась бы у одного загрузившего, а у остальных в рельсе
            # витрины стояла бы битая картинка. Границей служит то же
            # пространство, что и у самого справочника.
            spaces = wiki_parks.logo_space_ids(cursor, record['id'])
            # include_guest=False: логотип парка — часть СПРАВОЧНИКА, а его
            # гостю не открывают (routes_structure.request_space). Границей
            # служит то же пространство и то же правило, что у справочника.
            if not spaces or not (spaces & set(queries.spaces_for_user(
                    cursor, ctx, include_guest=False))):
                return None
        return record

    @wiki_route('/file/<file_id>')
    def wiki_file(cursor, ctx, file_id):
        """Стабильная ссылка на файл статьи.

        Почему не signed URL прямо в HTML, как это делает LMS: подписанная
        ссылка живёт 240 минут, а тело статьи хранится годами — все картинки
        протухли бы. Здесь адрес постоянный, а подпись выдаётся на каждый
        запрос, и только после проверки доступа к статье-владельцу.
        """
        record = _file_record_for(cursor, ctx, file_id)
        if not record:
            return jsonify({"error": "Файл не найден"}), 404

        url = gcs['signed_url'](
            record['bucket'], record['blob_path'],
            expires_minutes=60,
            response_disposition='inline',
            response_type=record['content_type'] or None,
        )
        if not url:
            return jsonify({"error": "Файл временно недоступен"}), 503
        return redirect(url, code=302)

    @wiki_route('/file/<file_id>/url')
    def wiki_file_url(cursor, ctx, file_id):
        """Свежая подпись файла — ответом, а не редиректом.

        Нужна ролику на витрине. Подпись в теле статьи (file_urls) живёт три
        часа, а ролик перематывают и досматривают позже: каждый запрос перемотки
        идёт по той же ссылке, и истёкшая подпись выглядит как «плеер сломался».
        Редирект /file/<id> на телефоне не поможет — тег <video> не несёт ни
        заголовка, ни (с Lax) куки, — поэтому плеер спрашивает подпись сам,
        запросом с заголовком, и подменяет адрес (WikiArticle.jsx).
        """
        record = _file_record_for(cursor, ctx, file_id)
        if not record:
            return jsonify({"error": "Файл не найден"}), 404
        urls = wiki_file_urls.sign_files(gcs, [record])
        url = urls.get(str(record['id']).lower())
        if not url:
            return jsonify({"error": "Файл временно недоступен"}), 503
        return jsonify({"url": url})
