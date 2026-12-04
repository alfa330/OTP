"""Эндпоинты правки статей: создание, обновление, версии, права на статью.

Каждая проверка идёт по ЭФФЕКТИВНЫМ правам на конкретную статью, а не по роли.
В оригинальной вике удаление гейтилось только `requireRole(['Admin','Editor'])`,
причём «Editor» разворачивался в восемь ролей — то есть любой супервайзер мог
снести любую статью, включая чужого отдела.
"""

from flask import jsonify, request

from . import access as wiki_access
from . import articles as wiki_articles
from . import edit as wiki_edit
from . import guests as wiki_guests
from . import history as wiki_history
from . import queries
from .schema import ARTICLE_TYPES, CAPABILITY_TITLES, SUBJECT_TYPES
from .ai import embed as ai_embed
from .ai import index as ai_index
from .routes_structure import PERMISSION_FIELDS, _clean, _int_or_none, _slugify

ARTICLE_STATUSES = ('draft', 'on_approval', 'published', 'requires_verification',
                    'archived', 'expired')


def _body():
    return request.get_json(silent=True) or {}


# Сколько кусков досчитываем векторами прямо в обработчике сохранения. Предел
# есть, и он важен: эмбеддинги считает внешний сервис, а обработчик всё это
# время держит соединение из пула на 40, общего с SSE аукциона и колокола.
# Средняя статья корпуса — 8 кусков, то есть один пакетный вызов на секунду;
# остаток (после массового импорта) досчитает следующее сохранение или ручной
# /ai/embed. Лучше слегка отстающий индекс, чем занятый пул.
_EMBED_ON_SAVE = 32


def register(bp, wiki_route, db, log_ip, session_id_provider):
    """session_id_provider — _current_session_id_from_access_token из bot_schedule2."""

    def _sync_ai_index(cursor, article_id):
        """Обновить индекс помощника под только что сохранённую статью.

        До этого индекс не обновлялся НИКОГДА и наполнялся вручную: владелец
        опубликовал статью «Реестр акций таксопарка iGroup» — она попала в
        периметр помощника, но кусков у неё было ноль, и помощник её не видел.
        Со стороны это выглядит как «ИИ игнорирует статью», хотя дело в том, что
        её просто нет в индексе.

        Ошибка индексации НЕ роняет сохранение: статья уже записана, и потерять
        правку из-за недоступного эмбеддера было бы худшим обменом. Помощник
        подхватит её при следующем сохранении или ручной пересборке.
        """
        result = {'action': 'skipped'}
        try:
            result = ai_index.reindex_article(cursor, article_id)
        except Exception as error:                       # noqa: BLE001
            return {'action': 'failed', 'error': str(error)[:200]}
        if result.get('action') != 'indexed':
            return result
        try:
            result['embedded'] = ai_embed.embed_missing(
                cursor, limit=_EMBED_ON_SAVE).get('embedded', 0)
        except Exception as error:                       # noqa: BLE001
            # Без векторов помощник ищет лексикой — хуже, но не слепой.
            result['embed_error'] = str(error)[:200]
        return result

    def _session_id():
        try:
            return session_id_provider() if session_id_provider else None
        except Exception:
            return None

    def _perimeter(cursor, ctx):
        subjects = ctx['subjects']
        sections = queries.allowed_section_ids(cursor, ctx, subjects)
        visible = wiki_articles.visible_article_ids(cursor, ctx, subjects, sections)
        return subjects, sections, visible

    def _section_space(cursor, section_id):
        """Пространство раздела. Нужно журналу — см. запись о создании статьи."""
        if not section_id:
            return None
        cursor.execute('SELECT space_id FROM wiki_sections WHERE id = %s',
                       (int(section_id),))
        row = cursor.fetchone()
        return row[0] if row else None

    def _forbidden_sections(cursor, ctx, section_ids):
        """Разделы из списка, куда этот человек класть статьи не вправе.

        Возвращает их НАЗВАНИЯ — отказ обязан говорить, какой именно раздел
        закрыт: список приходит из формы, где разделов может быть несколько.

        Право то же, что и у создания, — can_create в правиле раздела. Проверять
        надо КАЖДЫЙ раздел, а не «хоть один»: set_sections кладёт статью во все
        переданные разом (wiki/edit.py), и проверка any() пропускала статью в
        соседнюю ветку заодно с разрешённой. Пока правку раздела получал только
        супервайзер и выше, у которых правило есть на всю свою ветку, это не
        стреляло; с 21.08.2026 право выписывают поимённо на один раздел.
        """
        wanted = sorted({int(s) for s in (section_ids or ()) if _int_or_none(s)})
        if not wanted or ctx['capabilities'].get('can_manage_access'):
            return []
        rules = queries.section_rules_for_user(cursor, wanted, ctx['subjects'],
                                               ctx['user_id'])
        denied = [sid for sid in wanted
                  if not any(rule.get('can_create') for rule in rules.get(sid, ()))]
        if not denied:
            return []
        cursor.execute('SELECT id, name FROM wiki_sections WHERE id = ANY(%s)',
                       (denied,))
        names = dict(cursor.fetchall())
        return [names.get(sid) or ('раздел %d' % sid) for sid in denied]

    def _section_forbidden(names, verb='добавлять статьи в'):
        return jsonify({
            "error": "Нет права %s %s" % (
                verb, ', '.join('«%s»' % name for name in names)),
            "code": "WIKI_SECTION_FORBIDDEN",
        }), 403

    def _subsections_only(cursor, section_ids):
        """Отказ, если статью кладут в ветку «только в подразделы», иначе None.

        Спрашивать только про разделы, КУДА статью кладут, — не про те, откуда
        её вынимают (см. wiki_edit.subsections_only_names). Звать ДО первой
        записи: ответ 4xx транзакцию не откатывает.
        """
        names = wiki_edit.subsections_only_names(cursor, section_ids)
        if not names:
            return None
        listed = ', '.join('«%s»' % name for name in names)
        return jsonify({
            "error": ("В раздел %s публиковать нельзя — выберите его подраздел" % listed
                      if len(names) == 1 else
                      "В разделы %s публиковать нельзя — выберите их подразделы" % listed),
            "code": "WIKI_SECTION_SUBSECTIONS_ONLY",
        }), 400

    def _load_with_permissions(cursor, ctx, article_id):
        """Статья + эффективные права. Возвращает (article, permissions, error)."""
        subjects, sections, visible = _perimeter(cursor, ctx)
        article = wiki_articles.get_article(cursor, article_id=article_id)
        if not article or article['id'] not in visible:
            # 404, а не 403: «нет доступа» само по себе раскрывает существование.
            return None, None, (jsonify({"error": "Статья не найдена"}), 404)
        permissions = wiki_articles.effective_permissions(
            cursor, ctx, article, subjects, sections, queries.section_rules_for_user)
        return article, permissions, None

    # ── Перенос статьи между ветками отделов ─────────────────────────────
    #
    # Два действия, а не одно. «Подключить» оставляет один источник истины:
    # статья лежит в обеих ветках, правит её владелец, у заимствующего она
    # всегда свежая. «Копия» отвязывает текст: дальше отделы правят каждый своё.
    # Третьего действия — «забрать себе» — здесь намеренно нет: оно молча
    # оставило бы соседний отдел без регламента.

    def _target_section(cursor, ctx, section_id):
        """Проверка, что в этот раздел человек вправе класть статьи.

        Возвращает (раздел, ошибка). Право берём то же самое, что и у создания
        статьи, — can_create в конкретном разделе, а не роль: супервайзер вправе
        наполнять ветку СВОЕГО отдела и не вправе — соседнего.
        """
        if not section_id:
            return None, (jsonify({"error": "Не выбран раздел"}), 400)
        cursor.execute(
            "SELECT id, name, department_id FROM wiki_sections "
            "WHERE id = %s AND status = 'active'",
            (section_id,),
        )
        row = cursor.fetchone()
        if not row:
            return None, (jsonify({"error": "Раздел не найден"}), 404)

        subjects, _sections, _visible = _perimeter(cursor, ctx)
        rules = queries.section_rules_for_user(cursor, [section_id], subjects, ctx['user_id'])
        allowed = any(rule.get('can_create')
                      for section_rules in rules.values() for rule in section_rules)
        if not allowed and not ctx['capabilities'].get('can_manage_access'):
            return None, (jsonify({
                "error": "Нет права добавлять статьи в этот раздел",
                "code": "WIKI_SECTION_FORBIDDEN",
            }), 403)
        # Сюда ведут «Добавить в раздел», копия и перенос — все три КЛАДУТ
        # статью в раздел, и ветка «только в подразделы» её не принимает.
        refusal = _subsections_only(cursor, [row[0]])
        if refusal:
            return None, refusal
        return {'id': row[0], 'name': row[1], 'department_id': row[2]}, None

    def _may_borrow(article, ctx):
        """Можно ли заимствовать эту статью в другой отдел.

        cross_department=FALSE — владелец закрыл статью от соседей. Мастер-ключ
        не в счёт: закрытость статьи это решение её владельца, а не вопрос
        полномочий администратора структуры.
        """
        if article.get('cross_department') is False:
            return False
        return True

    @wiki_route('/articles/<int:article_id>/adopt', methods=('POST',))
    def wiki_article_adopt(cursor, ctx, article_id):
        """Подключить статью к своему разделу. Источник истины остаётся один."""
        article, _permissions, error = _load_with_permissions(cursor, ctx, article_id)
        if error:
            return error
        if not _may_borrow(article, ctx):
            return jsonify({
                "error": "Статья закрыта от других отделов",
                "code": "WIKI_ARTICLE_NOT_SHARED",
            }), 403

        section, error = _target_section(cursor, ctx, _int_or_none(_body().get('section_id')))
        if error:
            return error

        added = wiki_edit.attach_section(cursor, article_id, section['id'])
        # Индекс помощника зависит от разделов статьи так же, как при переносе:
        # раздел решает, кому её показывают и не попадает ли она под отказ от ИИ.
        indexed = _sync_ai_index(cursor, article_id) if added else {}
        queries.log_action(cursor, actor_id=ctx['user_id'], action='article.adopt',
                           entity_type='article', entity_id=article_id,
                           details={'title': article['title'],
                                    'section_id': section['id'],
                                    'section_name': section['name'],
                                    'already_there': not added,
                                    'ai_index': indexed.get('action')},
                           ip_address=log_ip())
        return jsonify({"id": article_id, "section_id": section['id'],
                        "section_name": section['name'], "added": added})

    # Обратное подключению: статья перестаёт показываться в одном разделе и
    # остаётся во всех прочих. Сама статья не трогается — ни текст, ни статус.
    #
    # Право — то же, что у подключения: can_create в ЭТОМ разделе, то есть
    # право распоряжаться его содержимым. Правка статьи не нужна намеренно:
    # подключить чужую статью к своей ветке можно без неё (/adopt), и без неё же
    # обязано быть можно подключение отменить — иначе ошибку исправлял бы
    # только владелец статьи.
    #
    # Последний раздел не снимается: статья без раздела не видна никому, кроме
    # автора. Для «убрать отовсюду» есть архив, для «положить в другое место» —
    # перенос.
    @wiki_route('/articles/<int:article_id>/detach', methods=('POST',))
    def wiki_article_detach(cursor, ctx, article_id):
        """Убрать статью из одного её раздела, оставив в остальных."""
        article, _permissions, error = _load_with_permissions(cursor, ctx, article_id)
        if error:
            return error

        section_id = _int_or_none(_body().get('section_id'))
        if not section_id:
            return jsonify({"error": "Не выбран раздел"}), 400

        current = [int(s) for s in (article.get('section_ids') or ())]
        # Статью уже убрали отсюда, пока человек смотрел на список. Честный
        # ответ — «обновите список», а не молчаливое «готово».
        if section_id not in current:
            return jsonify({
                "error": "Статьи уже нет в этом разделе — обновите список",
                "code": "WIKI_SOURCE_CHANGED",
            }), 409

        denied = _forbidden_sections(cursor, ctx, [section_id])
        if denied:
            return _section_forbidden(denied, 'убирать статьи из')

        if len(current) < 2 or not wiki_edit.detach_section(cursor, article_id, section_id):
            return jsonify({
                "error": "Это единственный раздел статьи. Перенесите её в другой "
                         "раздел или уберите в архив",
                "code": "WIKI_LAST_SECTION",
            }), 409

        cursor.execute('SELECT name FROM wiki_sections WHERE id = %s', (section_id,))
        row = cursor.fetchone()
        section_name = row[0] if row else None
        indexed = _sync_ai_index(cursor, article_id)
        queries.log_action(cursor, actor_id=ctx['user_id'], action='article.detach',
                           entity_type='article', entity_id=article_id,
                           details={'title': article['title'],
                                    'section_id': section_id,
                                    'section_name': section_name,
                                    'ai_index': indexed.get('action')},
                           ip_address=log_ip())
        return jsonify({"status": "detached", "id": article_id,
                        "section_id": section_id, "section_name": section_name})

    @wiki_route('/articles/<int:article_id>/fork', methods=('POST',))
    def wiki_article_fork(cursor, ctx, article_id):
        """Сделать свою копию чужой статьи. Копия создаётся черновиком."""
        article, _permissions, error = _load_with_permissions(cursor, ctx, article_id)
        if error:
            return error
        if not _may_borrow(article, ctx):
            return jsonify({
                "error": "Статья закрыта от других отделов",
                "code": "WIKI_ARTICLE_NOT_SHARED",
            }), 403

        data = _body()
        section, error = _target_section(cursor, ctx, _int_or_none(data.get('section_id')))
        if error:
            return error

        title = _clean(data.get('title')) or article['title']
        slug = _slugify(title)
        base_slug, suffix = slug, 2
        while not wiki_edit.slug_is_free(cursor, slug):
            slug = '%s-%d' % (base_slug, suffix)
            suffix += 1

        new_id = wiki_edit.fork_article(
            cursor, article_id, section_id=section['id'],
            author_id=ctx['user_id'], slug=slug, title=title)
        if not new_id:
            return jsonify({"error": "Статья не найдена"}), 404

        _sync_ai_index(cursor, new_id)
        queries.log_action(cursor, actor_id=ctx['user_id'], action='article.fork',
                           entity_type='article', entity_id=new_id,
                           details={'source_article_id': article_id,
                                    'section_id': section['id'],
                                    'section_name': section['name']},
                           ip_address=log_ip())
        return jsonify({"id": new_id, "slug": slug, "source_article_id": article_id}), 201

    # ── Перенос статьи между разделами ───────────────────────────────────
    #
    # Отдельная дверь рядом с PATCH /articles/<id>, и не ради удобства.
    #
    # PATCH принимает ВЕСЬ набор разделов статьи, то есть заставляет клиента
    # посчитать его самому: «взять текущие, убрать один, добавить другой».
    # Список на экране к этому моменту успевает устареть — wiki_article_sections
    # правят и заимствование (adopt), и редактор, и импорт, — и статья, которую
    # коллега минуту назад подключил к своей ветке, отвязалась бы заодно, молча
    # и без следа в журнале. Здесь клиент называет только ДВА раздела, а набор
    # считает сервер по своей же строке (wiki_edit.move_section).
    #
    # Второе, что даёт отдельная дверь, — журнал. PATCH пишет
    # article.update с перечнем ИЗМЕНЁННЫХ ПОЛЕЙ, а при переносе не меняется ни
    # одно: запись выходила «Изменена статья» без единой подробности, и на
    # вопрос «кто увёз регламент из моего раздела» журнал молчал.
    @wiki_route('/articles/<int:article_id>/move', methods=('POST',))
    def wiki_article_move(cursor, ctx, article_id):
        """Переложить статью из одного её раздела в другой.

        Права спрашиваются на ОБА раздела, и это не перестраховка: забрать
        статью из чужой ветки — то же распоряжение её содержимым, что и
        положить. Ровно так же считает PATCH (симметричная разность в
        _forbidden_sections), и расходиться этим двум дверям нельзя.
        """
        article, permissions, error = _load_with_permissions(cursor, ctx, article_id)
        if error:
            return error
        if not permissions.get('can_edit'):
            return jsonify({
                "error": "Нет права править эту статью",
                "code": "WIKI_FORBIDDEN", "required": "can_edit",
            }), 403

        data = _body()
        target, error = _target_section(cursor, ctx, _int_or_none(data.get('to_section_id')))
        if error:
            return error

        current = [int(s) for s in (article.get('section_ids') or ())]
        source_id = _int_or_none(data.get('from_section_id'))

        # Статья уже там. 409, а не молчаливое «ок»: перенос в раздел, где
        # статья и так лежит, — это НЕ перенос, а отвязка от источника, и
        # выполнить его под видом переноса значило бы сделать не то, о чём
        # просили.
        if target['id'] in current:
            return jsonify({
                "error": "Статья уже лежит в разделе «%s»" % target['name'],
                "code": "WIKI_ALREADY_THERE",
            }), 409

        # Источник обязан совпадать с тем, что в базе СЕЙЧАС. Разошлись —
        # значит статью уже переложили, пока человек смотрел на список, и
        # честный ответ «обновите список», а не перенос по устаревшей картинке.
        if source_id is None:
            if current:
                return jsonify({
                    "error": "Статья уже привязана к разделу — обновите список",
                    "code": "WIKI_SOURCE_CHANGED",
                }), 409
        elif source_id not in current:
            return jsonify({
                "error": "Статья больше не лежит в том разделе, из которого её переносят",
                "code": "WIKI_SOURCE_CHANGED",
            }), 409

        source_name = None
        if source_id is not None:
            denied = _forbidden_sections(cursor, ctx, [source_id])
            if denied:
                return _section_forbidden(denied, 'забирать статьи из')
            cursor.execute('SELECT name FROM wiki_sections WHERE id = %s', (source_id,))
            row = cursor.fetchone()
            source_name = row[0] if row else None

        wiki_edit.move_section(cursor, article_id,
                               from_section_id=source_id, to_section_id=target['id'])
        # Индекс помощника зависит от разделов статьи: раздел решает, попадает
        # ли она под отказ от ИИ и кому её вообще показывают (wiki/ai/index.py).
        indexed = _sync_ai_index(cursor, article_id)
        queries.log_action(cursor, actor_id=ctx['user_id'], action='article.move',
                           entity_type='article', entity_id=article_id,
                           details={'title': article['title'],
                                    'from_section_id': source_id,
                                    'from_section_name': source_name,
                                    'section_id': target['id'],
                                    'section_name': target['name'],
                                    'ai_index': indexed.get('action')},
                           ip_address=log_ip())
        return jsonify({"status": "moved", "id": article_id,
                        "from_section_id": source_id,
                        "section_id": target['id'],
                        "section_name": target['name']})

    # ── Создание ─────────────────────────────────────────────────────────
    @wiki_route('/articles', methods=('POST',), capability='can_create')
    def wiki_article_create(cursor, ctx):
        data = _body()
        title = _clean(data.get('title'))
        section_ids = [s for s in (data.get('section_ids') or []) if _int_or_none(s)]
        if not title:
            return jsonify({"error": "Укажите название статьи"}), 400

        subjects, sections, _visible = _perimeter(cursor, ctx)
        # Создавать можно только в разделах, где есть право на создание —
        # в КАЖДОМ выбранном, см. _forbidden_sections.
        #
        # Пустой список раздела не отменяет: статья без разделов не видна никому,
        # поэтому она падает в запасной «Общий сотрудник» (wiki/edit.py:
        # default_section_id). Спрашивать право надо и на него — иначе не
        # выбрать раздел вовсе становится способом положить статью туда, куда
        # человека не пускали.
        targets = list(section_ids)
        if not targets:
            fallback = wiki_edit.default_section_id(
                cursor,
                # Запасной раздел ищем только в СВОИХ пространствах: гостевое
                # человеку открыли на чтение, и складывать туда новые статьи
                # он не должен даже случайно (queries.spaces_for_user).
                queries.spaces_for_user(cursor, ctx, include_guest=False))
            targets = [fallback] if fallback else []
        # Ни выбранного раздела, ни запасного — значит класть статью НЕКУДА, и
        # заводить её нельзя. Раньше она заводилась: пустой список разделов
        # проходил _forbidden_sections насквозь (запрещать нечего), и на свет
        # появлялась статья без раздела — та самая «ловушка, а не свобода» из
        # шапки wiki_edit.default_section_id: наследовать права ей не от чего,
        # и не видит её НИКТО, кроме автора. На проде так залипли три штуки.
        #
        # Запасной раздел не находится ровно у того, у кого нет ни одного
        # СВОЕГО пространства, — и с 25.08.2026 таких людей стало больше:
        # гостевой доступ пускает в вики сотрудника, которому пространство не
        # выдавали вовсе. Права писать у него нет ни на один раздел, а кнопка
        # «Новая статья» приходит от должности и отдела не знает.
        if not targets:
            return jsonify({
                "error": "Статью некуда положить: у вас нет ни одного раздела, "
                         "в который вы вправе писать",
                "code": "WIKI_NO_TARGET_SECTION",
            }), 403

        denied = _forbidden_sections(cursor, ctx, targets)
        if denied:
            return _section_forbidden(denied, 'создавать статьи в')
        refusal = _subsections_only(cursor, targets)
        if refusal:
            return refusal

        slug = _clean(data.get('slug'), 200) or _slugify(title)
        base_slug, suffix = slug, 2
        while not wiki_edit.slug_is_free(cursor, slug):
            slug = '%s-%d' % (base_slug, suffix)
            suffix += 1

        article_type = data.get('article_type')
        if article_type not in ARTICLE_TYPES:
            article_type = 'general'

        article_id = wiki_edit.create_article(
            cursor, slug=slug, title=title,
            summary=_clean(data.get('summary'), 2000),
            content=data.get('content') or '',
            article_type=article_type,
            section_ids=section_ids, tags=data.get('tags') or [],
            author_id=ctx['user_id'],
            visibility_mode=('restricted' if data.get('visibility_mode') == 'restricted'
                             else 'inherit'),
            strict_mode=bool(data.get('strict_mode')),
            # «Поддержка ИИ» приходит от редактора как ai_support, а в базе живёт
            # обратным флагом-рубильником. Инверсия делается здесь, в одном месте:
            # положительная формулировка нужна человеку («ИИ помогает с этой
            # статьёй»), отрицательная — периметру, где по умолчанию разрешено.
            ai_opt_out=(not data['ai_support']) if 'ai_support' in data
                       else bool(data.get('ai_opt_out')),
            # «Защита от копирования» ставится ПРИ СОЗДАНИИ, а не только правкой
            # потом: тумблер стоит в форме новой статьи, и приди он сюда мимо
            # INSERT'а — статья открылась бы читателям незащищённой до первого
            # сохранения. Ровно этой ложью про применённое решение когда-то
            # отличался статус (см. ниже).
            copy_protected=bool(data.get('copy_protected')),
            # «Сведения не действуют» — по той же причине, что и защита от
            # копирования: тумблер стоит в форме новой статьи, и приди он мимо
            # INSERT'а, справка о прошлых акциях открылась бы помощнику как
            # действующая — ровно инцидент 27.08.2026.
            historical=bool(data.get('historical')),
            # Запасной раздел ищется только в пространствах автора: без этой
            # границы статья без раздела уехала бы в «Общий сотрудник» чужого
            # пространства (см. wiki_edit.default_section_id).
            space_ids=queries.spaces_for_user(cursor, ctx, include_guest=False),
        )
        # СТАТУС ПРИ СОЗДАНИИ. Раньше он игнорировался молча: create_article
        # всегда пишет 'draft', а кнопка «Опубликовать» в редакторе присылала
        # status='published' — статья оставалась черновиком, но интерфейс
        # рапортовал «Статья опубликована». Ложный успех хуже отказа: человек
        # уходит уверенным, что дело сделано, и узнаёт правду случайно.
        #
        # Публикуем вторым шагом, а не параметром INSERT, ради права: can_publish
        # считается по ЭФФЕКТИВНЫМ правам на конкретную статью, а их нельзя
        # посчитать, пока статьи нет.
        status = data.get('status')
        if status == 'published':
            _article, permissions, error = _load_with_permissions(cursor, ctx, article_id)
            if error:
                return error
            if permissions.get('can_publish'):
                wiki_edit.update_article(
                    cursor, article_id, {'status': 'published'},
                    editor_id=ctx['user_id'], session_id=_session_id(),
                    comment='Публикация при создании')
                status = 'published'
            else:
                status = 'draft'

        indexed = _sync_ai_index(cursor, article_id)

        # Пространство записи называем ЯВНО, разделом, в который статья и легла.
        # Без этого оно выводится по связи статьи с разделом
        # (schema.AUDIT_SPACE_SQL), а на боевой базе три записи о создании
        # остались без пространства — и «ничья» запись показывается в журнале
        # ОБОИХ пространств сразу (structure._audit_filters). Так журнал Теза и
        # оказался в «Таксопарках». Раздел здесь уже известен и проверен на
        # право писать, второй раз спрашивать базу незачем.
        queries.log_action(cursor, actor_id=ctx['user_id'], action='article.create',
                           entity_type='article', entity_id=article_id,
                           details={'title': title, 'slug': slug,
                                    'status': status or 'draft',
                                    'ai_index': indexed.get('action')},
                           space_id=_section_space(cursor, targets[0]),
                           ip_address=log_ip())
        # Статус возвращается ВСЕГДА: интерфейс должен говорить о том, что
        # получилось, а не о том, что просили.
        return jsonify({"id": article_id, "slug": slug,
                        "status": status or 'draft',
                        "ai_index": indexed}), 201

    # ── Обновление и архивирование ───────────────────────────────────────
    @wiki_route('/articles/<int:article_id>', methods=('PATCH', 'DELETE'))
    def wiki_article_edit(cursor, ctx, article_id):
        article, permissions, error = _load_with_permissions(cursor, ctx, article_id)
        if error:
            return error

        if request.method == 'DELETE':
            if not permissions.get('can_delete'):
                return jsonify({
                    "error": "Нет права удалять эту статью",
                    "code": "WIKI_FORBIDDEN", "required": "can_delete",
                }), 403
            wiki_edit.delete_article(cursor, article_id)
            # Снятая с публикации статья не должна кормить ответы помощника.
            _sync_ai_index(cursor, article_id)
            queries.log_action(cursor, actor_id=ctx['user_id'], action='article.archive',
                               entity_type='article', entity_id=article_id,
                               details={'title': article['title']}, ip_address=log_ip())
            return jsonify({"status": "archived"})

        if not permissions.get('can_edit'):
            return jsonify({
                "error": "Нет права править эту статью",
                "code": "WIKI_FORBIDDEN", "required": "can_edit",
            }), 403

        data = _body()
        fields = {}
        for key in ('title', 'summary'):
            if key in data:
                fields[key] = _clean(data[key], 2000 if key == 'summary' else 255)
        if 'content' in data:
            fields['content'] = data['content'] or ''
        if data.get('article_type') in ARTICLE_TYPES:
            fields['article_type'] = data['article_type']
        # Поддержка ИИ — право того, кто правит статью, а не администратора
        # доступов: она не расширяет чтение, а только решает, уходит ли текст в
        # индекс помощника. По умолчанию она и так включена, так что запрет здесь
        # означал бы «выключить нельзя», а это ровно наоборот тому, зачем
        # рубильник заводился.
        if 'ai_support' in data:
            fields['ai_opt_out'] = not data['ai_support']
        elif 'ai_opt_out' in data:
            fields['ai_opt_out'] = bool(data['ai_opt_out'])
        if 'owner_user_id' in data:
            fields['owner_user_id'] = _int_or_none(data['owner_user_id'])

        # Публикация — отдельное право, а не частный случай правки.
        if data.get('status') in ARTICLE_STATUSES:
            new_status = data['status']
            if new_status == 'published' and not permissions.get('can_publish'):
                return jsonify({
                    "error": "Нет права публиковать эту статью",
                    "code": "WIKI_FORBIDDEN", "required": "can_publish",
                }), 403
            fields['status'] = new_status

        # Режим видимости и строгий режим меняет только тот, кто раздаёт доступы.
        for key in ('visibility_mode', 'strict_mode'):
            if key in data:
                if not ctx['capabilities'].get('can_manage_access'):
                    return jsonify({
                        "error": "Режим доступа статьи меняет администратор доступов",
                        "code": "WIKI_FORBIDDEN", "required": "can_manage_access",
                    }), 403
                fields[key] = (data[key] == 'restricted' if key == 'visibility_mode'
                               else bool(data[key]))

        # «Показывать статью соседним отделам» — решение ВЛАДЕЛЬЦА статьи, а не
        # администратора доступов: закрывает он свой регламент, и права на
        # правку статьи для этого достаточно.
        if 'cross_department' in data:
            if not permissions.get('can_edit'):
                return jsonify({
                    "error": "Нет права править эту статью",
                    "code": "WIKI_FORBIDDEN", "required": "can_edit",
                }), 403
            fields['cross_department'] = bool(data['cross_department'])

        # «Защита от копирования» — тоже решение владельца статьи, и права
        # править её достаточно: запрет ничего не открывает и не закрывает в
        # доступе, он лишь мешает унести текст из витрины. Требовать здесь
        # администратора доступов значило бы, что автор не может защитить
        # собственный регламент, не сходив к нему.
        if 'copy_protected' in data:
            if not permissions.get('can_edit'):
                return jsonify({
                    "error": "Нет права править эту статью",
                    "code": "WIKI_FORBIDDEN", "required": "can_edit",
                }), 403
            fields['copy_protected'] = bool(data['copy_protected'])

        # «Сведения не действуют» — тоже решение того, кто ведёт статью, и права
        # править достаточно. Пометка ничего не закрывает: статья остаётся в
        # витрине, в поиске и в ответах помощника, у неё лишь появляется
        # оговорка (wiki/ai/currency.py). Требовать под это администратора
        # доступов значило бы, что автор не может честно подписать собственную
        # справку о прошлом, не сходив к нему.
        if 'historical' in data:
            if not permissions.get('can_edit'):
                return jsonify({
                    "error": "Нет права править эту статью",
                    "code": "WIKI_FORBIDDEN", "required": "can_edit",
                }), 403
            fields['historical'] = bool(data['historical'])

        if 'section_ids' in data:
            # Перенос статьи — распоряжение содержимым ДВУХ разделов: того,
            # откуда её забирают, и того, куда кладут. Права не спрашивали
            # вовсе, и статью можно было молча увезти в раздел, куда автор не
            # ходит (числилось известным дефектом с 19.08.2026). Поэтому
            # проверяем симметричную разность: убрать статью из чужого раздела —
            # то же перемещение, только в другую сторону.
            #
            # Обе проверки — ДО записи статьи: ответ 4xx транзакцию не
            # откатывает, и текст, сохранённый перед отказом по разделам,
            # оставался бы в базе при ответе «нельзя».
            wanted = {int(s) for s in (data['section_ids'] or []) if _int_or_none(s)}
            current = {int(s) for s in (article.get('section_ids') or ())}
            denied = _forbidden_sections(cursor, ctx, sorted(wanted ^ current))
            if denied:
                return _section_forbidden(denied, 'переносить статьи в')
            # «Только в подразделы» — лишь про НОВЫЕ разделы: статья, которая
            # уже лежит в такой ветке, сохраняется как прежде, а снять её
            # оттуда можно всегда.
            refusal = _subsections_only(cursor, sorted(wanted - current))
            if refusal:
                return refusal

        changed = wiki_edit.update_article(
            cursor, article_id, fields, editor_id=ctx['user_id'],
            session_id=_session_id(), comment=_clean(data.get('comment'), 500))

        if 'section_ids' in data:
            wiki_edit.set_sections(cursor, article_id, data['section_ids'],
                                   queries.spaces_for_user(cursor, ctx,
                                                           include_guest=False))
            changed = True
        if 'tags' in data:
            wiki_edit.set_tags(cursor, article_id, data['tags'])
            changed = True

        if not changed:
            return jsonify({"error": "Нечего обновлять"}), 400

        # Вышла новая версия — прежние незакрытые назначения устаревают.
        # Подтверждённые не трогаем: они свидетельство, что человек читал
        # именно ту редакцию.
        if 'content' in fields:
            from . import ack as wiki_ack
            wiki_ack.supersede_older_versions(cursor, article_id)

        # Индекс трогаем на ЛЮБОЙ правке: текст меняет куски, статус и рубильник
        # решают, быть им вообще, а разделы — попадает ли статья под отказ раздела.
        indexed = _sync_ai_index(cursor, article_id)

        queries.log_action(cursor, actor_id=ctx['user_id'], action='article.update',
                           entity_type='article', entity_id=article_id,
                           details={'fields': sorted(fields.keys()),
                                    'title': article['title'],
                                    'ai_index': indexed.get('action')},
                           ip_address=log_ip())
        # Снимок, записанный этим сохранением, — статья ДО правки. Редактор
        # отдаёт его «Разослать новостью»: новость о правке собирается из
        # разницы с ним, а не из статьи целиком (wiki/routes_news.py).
        version_id = (wiki_edit.latest_version_id(cursor, article_id)
                      if 'content' in fields else None)
        return jsonify({"status": "ok", "ai_index": indexed, "version_id": version_id})

    # ── Версии ───────────────────────────────────────────────────────────
    @wiki_route('/articles/<int:article_id>/versions')
    def wiki_article_versions(cursor, ctx, article_id):
        _article, _permissions, error = _load_with_permissions(cursor, ctx, article_id)
        if error:
            return error
        return jsonify({"items": wiki_edit.list_versions(cursor, article_id)})

    @wiki_route('/articles/<int:article_id>/versions/<int:version_id>')
    def wiki_article_version(cursor, ctx, article_id, version_id):
        _article, _permissions, error = _load_with_permissions(cursor, ctx, article_id)
        if error:
            return error
        version = wiki_edit.get_version(cursor, article_id, version_id)
        if not version:
            return jsonify({"error": "Версия не найдена"}), 404
        return jsonify(version)

    @wiki_route('/articles/<int:article_id>/versions/<int:version_id>/restore',
                methods=('POST',))
    def wiki_article_restore(cursor, ctx, article_id, version_id):
        _article, permissions, error = _load_with_permissions(cursor, ctx, article_id)
        if error:
            return error
        if not permissions.get('can_edit'):
            return jsonify({"error": "Нет права править эту статью",
                            "code": "WIKI_FORBIDDEN"}), 403
        if not wiki_edit.restore_version(cursor, article_id, version_id,
                                         editor_id=ctx['user_id'],
                                         session_id=_session_id()):
            return jsonify({"error": "Версия не найдена"}), 404
        queries.log_action(cursor, actor_id=ctx['user_id'], action='article.restore',
                           entity_type='article', entity_id=article_id,
                           details={'version_id': version_id}, ip_address=log_ip())
        return jsonify({"status": "restored"})

    # ── История версий ───────────────────────────────────────────────────
    #
    # Отдельная дверь рядом с /versions, а не замена ей: /versions отдаёт строки
    # таблицы как есть, и на них держатся сторонние вызовы. Здесь же строки
    # превращаются в РЕДАКЦИИ — с правильным авторством и без повторов (почему
    # это не одно и то же, разобрано в шапке wiki/history.py).

    def _history_denied(cursor, ctx, article, permissions):
        """Гостю история не показывается.

        Гостевой доступ выдаётся человеку со стороны и на один раздел
        (wiki/guests.py). Статью он читать вправе, а прошлые редакции — нет: в
        них лежит ровно то, что из статьи УБРАЛИ, и «две недели на один раздел»
        такого не обещали.

        Условие дословно совпадает с тем, по которому витрина рисует бейдж
        «Гостевой доступ до …» (routes_articles): выдача на эту статью есть, а
        другого основания читать нет. Совпадение обязательно — человек с
        бейджем не должен получать историю, а человек без бейджа не должен
        получать отказ.

        Проверять `permissions['_reason'] == 'гостевой доступ'` здесь НЕЛЬЗЯ,
        хотя на витрине признак именно такой: сюда права приходят из
        effective_permissions, а он считает их БЕЗ гостевой поправки
        (permissions_for_articles не передаёт guest_allows_read), и такое
        основание тут не появляется никогда. Проверено на стенде: гость получал
        полную историю статьи, к которой у него доступ на неделю.
        """
        guest_until = wiki_guests.article_grant_expiry(
            cursor, ctx['user_id'], article['id'], article.get('section_ids') or [])
        if not guest_until or permissions.get('can_read'):
            return None
        return jsonify({"error": "История версий гостевым доступом не открывается",
                        "code": "WIKI_FORBIDDEN"}), 403

    @wiki_route('/articles/<int:article_id>/history')
    def wiki_article_history(cursor, ctx, article_id):
        article, permissions, error = _load_with_permissions(cursor, ctx, article_id)
        if error:
            return error
        denied = _history_denied(cursor, ctx, article, permissions)
        if denied:
            return denied
        items = wiki_history.build_history(
            wiki_edit.version_headers(cursor, article_id),
            wiki_edit.current_state(cursor, article_id))
        # can_restore рядом со списком, а не отдельным запросом: кнопка отката
        # решается тем же правом, что и правка, и спрашивать его вторым кругом
        # значило бы второй раз считать периметр.
        return jsonify({"items": items,
                        "can_restore": bool(permissions.get('can_edit'))})

    def _history_state(cursor, article, key):
        """Состояние по ключу из истории: «current» — тело статьи, иначе версия."""
        if key == 'current':
            return {'key': 'current', 'title': article['title'],
                    'summary': article['summary'], 'status': article['status'],
                    'content': article['content']}
        version_id = _int_or_none(key)
        if not version_id:
            return None
        version = wiki_edit.get_version(cursor, article['id'], version_id)
        if not version:
            return None
        version['key'] = 'v%s' % version['id']
        return version

    @wiki_route('/articles/<int:article_id>/history/diff')
    def wiki_article_history_diff(cursor, ctx, article_id):
        article, permissions, error = _load_with_permissions(cursor, ctx, article_id)
        if error:
            return error
        denied = _history_denied(cursor, ctx, article, permissions)
        if denied:
            return denied

        before = _history_state(cursor, article, str(request.args.get('from') or ''))
        after = _history_state(cursor, article, str(request.args.get('to') or 'current'))
        if not before or not after:
            return jsonify({"error": "Версия не найдена"}), 404
        # Сравнение считает СЕРВЕР, а не браузер. Тело самой большой статьи
        # прода — 90 КБ, и отдавать два таких ради разницы в одну строку значило
        # бы гонять по сети в тысячу раз больше, чем показываем.
        diff = wiki_history.diff_states(before, after)
        diff['from'] = {'key': before['key'], 'title': before['title'],
                        'created_at': (before.get('created_at').isoformat()
                                       if before.get('created_at') else None)}
        diff['to'] = {'key': after['key'], 'title': after['title'],
                      'created_at': (after.get('created_at').isoformat()
                                     if after.get('created_at') else None)}
        return jsonify(diff)

    # ── Права на конкретную статью ───────────────────────────────────────
    @wiki_route('/articles/<int:article_id>/access-rules', methods=('GET', 'POST'),
                capability='can_manage_access')
    def wiki_article_rules(cursor, ctx, article_id):
        if request.method == 'GET':
            return jsonify({"items": wiki_edit.list_article_rules(cursor, article_id)})

        data = _body()
        subject_type = data.get('subject_type')
        if subject_type not in SUBJECT_TYPES:
            return jsonify({"error": "Не выбран субъект правила"}), 400

        subject_id, subject_role = None, None
        if subject_type == 'otp_role':
            subject_role = str(data.get('subject_role') or '').strip()
            if subject_role not in wiki_access.ROLE_LEVELS and subject_role != 'supervisor':
                return jsonify({"error": "Неизвестная роль"}), 400
        else:
            subject_id = _int_or_none(data.get('subject_id'))
            if not subject_id:
                return jsonify({"error": "Не выбран субъект"}), 400

        mode = 'deny' if data.get('mode') == 'deny' else 'grant'
        permissions = {key: bool(data.get(key)) for key in PERMISSION_FIELDS}
        if mode == 'deny':
            # Запрет читать закрывает и всё остальное — править невидимое нельзя.
            if permissions['can_read']:
                permissions = {key: True for key in PERMISSION_FIELDS}
        elif any(permissions[k] for k in PERMISSION_FIELDS[1:]):
            permissions['can_read'] = True

        # ── Выписать можно только то, что умеешь сам ─────────────────
        #
        # До 21.08.2026 эта граница держалась случайно: право, выписанное сверх
        # способностей раздающего, всё равно гасло у адресата (wiki/access.py),
        # и проверять было нечего. Теперь выписанное право работает — значит
        # «супервайзер выдал оператору удаление, которого у самого супервайзера
        # нет» стало бы настоящей выдачей, причём мимо лестницы GRANT_CEILING.
        #
        # Сверяемся со способностями ДОЛЖНОСТИ, а не с итоговыми: право,
        # полученное самим раздающим из правила, дальше не передаётся. Иначе
        # одна выдача сверху делает человека раздающим то же право по всему
        # своему отделу — мимо лестницы GRANT_CEILING.
        #
        # Отказ называет право поимённо: молчаливо снять галочку и сохранить
        # правило урезанным — тот же класс отказа, от которого чинили сам
        # инцидент, только с обратной стороны стола. Форма о границе знает
        # заранее: набор доступных галочек едет в GET /access/section-rules
        # полем grantable.
        # Запрета это не касается: mode='deny' ничего не выдаёт, и требовать
        # права ради того, чтобы его отобрать, было бы наоборот.
        beyond = [] if mode == 'deny' else [
            key for key in PERMISSION_FIELDS
            if permissions[key] and not ctx['role_capabilities'].get(key)]
        if beyond:
            return jsonify({
                "error": "Нельзя выдать право, которого нет у вас самих: %s" % ', '.join(
                    CAPABILITY_TITLES.get(key, key) for key in beyond),
                "code": "WIKI_GRANT_BEYOND_SELF",
                "required": beyond,
            }), 403

        rule_id = wiki_edit.upsert_article_rule(
            cursor, article_id=article_id, subject_type=subject_type,
            subject_id=subject_id, subject_role=subject_role, mode=mode,
            permissions=permissions, created_by=ctx['user_id'])
        queries.log_action(cursor, actor_id=ctx['user_id'],
                           action='article_rule.%s' % mode,
                           entity_type='article', entity_id=article_id,
                           target_user_id=subject_id if subject_type == 'user' else None,
                           details={'rule_id': rule_id, 'subject_type': subject_type,
                                    'subject_id': subject_id,
                                    'subject_role': subject_role, **permissions},
                           ip_address=log_ip())
        return jsonify({"id": rule_id}), 201

    @wiki_route('/access/article-rules/<int:rule_id>', methods=('DELETE',),
                capability='can_manage_access')
    def wiki_article_rule_item(cursor, ctx, rule_id):
        # Субъект и права читаем ДО удаления: после DELETE в журнал попал бы
        # один rule_id, и запись «Право на статью отозвано» не сказала бы, у
        # кого именно и какое. Тот же приём, что у правил раздела.
        cursor.execute(
            'SELECT subject_type, subject_id, subject_role, mode, '
            + ', '.join(PERMISSION_FIELDS)
            + ' FROM wiki_article_access_rules WHERE id = %s', (rule_id,))
        rule = cursor.fetchone()
        removed = {'rule_id': rule_id}
        if rule:
            removed.update({'subject_type': rule[0], 'subject_id': rule[1],
                            'subject_role': rule[2], 'mode': rule[3]})
            removed.update(dict(zip(PERMISSION_FIELDS, rule[4:])))

        article_id = wiki_edit.delete_article_rule(cursor, rule_id)
        if article_id is None:
            return jsonify({"error": "Правило не найдено"}), 404
        queries.log_action(cursor, actor_id=ctx['user_id'], action='article_rule.delete',
                           entity_type='article', entity_id=article_id,
                           target_user_id=(removed.get('subject_id')
                                           if removed.get('subject_type') == 'user' else None),
                           details=removed, ip_address=log_ip())
        return jsonify({"status": "deleted"})

    # Общие для роутов статьи помощники — наружу, а не копией.
    #
    # Перенос из внешней вики (routes_migration.py) делает ровно то же, что
    # создание и правка: проверяет право на КОНКРЕТНУЮ статью, спрашивает право
    # на раздел и синхронизирует индекс помощника. Все три — замыкания: они
    # держат session_id_provider и log_ip, которые приходят аргументами в этот
    # register. Второй набор таких же в соседнем модуле однажды разошёлся бы с
    # этим — а расходиться им нельзя, это проверки доступа.
    return {
        'load_with_permissions': _load_with_permissions,
        'forbidden_sections': _forbidden_sections,
        'section_forbidden': _section_forbidden,
        'subsections_only': _subsections_only,
        'sync_ai_index': _sync_ai_index,
        'perimeter': _perimeter,
    }
