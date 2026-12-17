"""SQL таксопарков и акций.

Фича автономная: к статьям не привязана, живёт своей вкладкой раздела.
В проде вики её данными не пользовались (16 парков — ровно захардкоженный сид,
акций ноль), поэтому переносится механика, а не содержимое.

Парки и акции принадлежат ПРОСТРАНСТВУ (space_id, см. schema.
_scope_directories_to_space), поэтому space_id — обязательный аргумент каждой
функции: у справочника нет второй границы, и забытый параметр показал бы вику
одного клиента сотрудникам другого. То же в wiki/offices.py — офисы и парки
это один справочник с двух сторон.
"""

from . import promotions as wiki_promotions

# Часы базы — одни на все сравнения сроков акций.
_NOW = "(CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')"

# Акция действует сейчас: не в архиве и сегодня внутри её сроков.
_PROMO_RUNNING = ("(pr.status = 'active'"
                  " AND (pr.starts_at IS NULL OR pr.starts_at <= " + _NOW + ")"
                  " AND (pr.ends_at IS NULL OR pr.ends_at >= " + _NOW + "))")

# Акция относится к парку p. Строки wiki_promotion_taxi_parks значат разное в
# зависимости от parks_mode (wiki/schema.py): у «только эти» парк в списке —
# свой, у «все, кроме этих» — исключённый, у «все» строк нет.
_PROMO_FOR_PARK = ("(pr.parks_mode = 'all' OR (pr.parks_mode = 'except') <> EXISTS ("
                   "SELECT 1 FROM wiki_promotion_taxi_parks pp"
                   " WHERE pp.promotion_id = pr.id AND pp.park_id = p.id))")

# Телефона среди полей нет: номера парка живут в wiki_park_phones — по одному
# на точку (офис или «онлайн»), потому что в одном офисе их бывает несколько.
_PARK_KEYS = ('id', 'slug', 'name', 'description', 'city', 'address',
              'website', 'commission', 'logo_file_id', 'logo_frame', 'status',
              'position', 'promotions_count', 'head_office_id', 'head_office_name',
              'head_office_city', 'head_office_address')

# Адрес парка — ссылка на офис, а не текст: свободное поле повторяло адрес,
# который уже записан в справочнике офисов, и повторы расходятся — ровно та
# болезнь, от которой ушла статья «Адреса офисов». Поэтому оба запроса ниже
# джойнят wiki_offices как ho.
#
# Джойнят только ДЕЙСТВУЮЩИЙ офис (решение владельца 09.11.2026): убранный в
# архив офис не должен и дальше называться головным офисом парка — ни на
# странице парка, ни в карточке помощника (park_cards), ни в API партнёров
# (knowledge_api/search.py:park_card). Сама ссылка head_office_id при этом
# остаётся: форма парка отправляет её обратно нетронутой, и вернутый из архива
# офис снова встаёт головным сам — указывать его заново не придётся.
_HEAD_OFFICE_JOIN = """
          LEFT JOIN wiki_offices ho ON ho.id = p.head_office_id
                                   AND ho.space_id = p.space_id
                                   AND ho.status = 'active'
"""


def _park_row(row):
    """Строка парка в словарь.

    Собственный address парка остаётся как след старого свободного поля: его
    показывают, только если офис не выбран, — чтобы введённый ранее текст не
    исчез с экрана молча.
    """
    park = dict(zip(_PARK_KEYS, row))
    park['commission'] = float(park['commission']) if park['commission'] is not None else None
    park['logo_url'] = ('/api/wiki/file/%s' % park['logo_file_id']) if park['logo_file_id'] else None
    # Ракурс без логотипа — мусор от прежней картинки: показывать нечего, и
    # форма, открыв такой парк, предложила бы правку несуществующего кадра.
    if not park['logo_file_id']:
        park['logo_frame'] = None
    name = park.pop('head_office_name', None)
    city = park.pop('head_office_city', None)
    address = park.pop('head_office_address', None)
    # Офис нашёлся джойном — значит, он действующий и свой (название у офиса
    # обязательно). Ссылка на архивный офис head_office не даёт вовсе, иначе
    # пустой объект {'id': …, 'name': None} читался бы как «головной офис есть»;
    # сама ссылка остаётся в head_office_id — её читает форма парка.
    park['head_office'] = ({'id': park['head_office_id'], 'name': name,
                            'city': city, 'address': address}
                           if park['head_office_id'] and name is not None else None)
    return park


def list_parks(cursor, include_archived=False, query=None, *, space_id):
    cursor.execute(
        """
        SELECT p.id, p.slug, p.name, p.description, p.city, p.address,
               p.website, p.commission, p.logo_file_id, p.logo_frame,
               p.status, p.position,
               (SELECT count(*) FROM wiki_promotions pr
                 WHERE pr.space_id = p.space_id
                   AND """ + _PROMO_RUNNING + " AND " + _PROMO_FOR_PARK + """),
               p.head_office_id, ho.name, ho.city, ho.address
          FROM wiki_taxi_parks p
          -- Адрес головного офиса — только свой: связь границу не пересекает,
          -- но условие тут стоит дешевле, чем доверие к тому, что не пересечёт.
        """ + _HEAD_OFFICE_JOIN + """
         WHERE p.space_id = %(space)s
           AND (%(archived)s OR p.status = 'active')
           AND (%(query)s::text IS NULL
                OR p.name ILIKE '%%' || %(query)s::text || '%%'
                OR p.city ILIKE '%%' || %(query)s::text || '%%')
         ORDER BY p.position, p.name
        """,
        {'archived': include_archived, 'query': query or None, 'space': space_id},
    )
    return [_park_row(row) for row in cursor.fetchall()]


def get_park(cursor, slug, *, space_id):
    """Парк по слагу В ПРОСТРАНСТВЕ: слаг уникален там же (см. схему)."""
    cursor.execute(
        """
        SELECT p.id, p.slug, p.name, p.description, p.city, p.address,
               p.website, p.commission, p.logo_file_id, p.logo_frame,
               p.status, p.position, 0,
               p.head_office_id, ho.name, ho.city, ho.address
          FROM wiki_taxi_parks p
        """ + _HEAD_OFFICE_JOIN + """
         WHERE p.slug = %s AND p.space_id = %s
        """,
        (slug, space_id),
    )
    row = cursor.fetchone()
    if not row:
        return None
    park = _park_row(row)
    park['promotions'] = [promo for promo in list_promotions(cursor, space_id=space_id)
                          if promo['is_running'] and park['id'] in promo['park_ids']]
    return park


def create_park(cursor, *, slug, name, fields, created_by, space_id):
    cursor.execute(
        """
        INSERT INTO wiki_taxi_parks (space_id, slug, name, description, city, address,
                                     website, commission, logo_file_id, logo_frame,
                                     head_office_id, position, created_by)
        VALUES (%(space)s, %(slug)s, %(name)s, %(description)s, %(city)s, %(address)s,
                %(website)s, %(commission)s, %(logo)s, %(frame)s, %(head_office)s,
                -- Позиция — внутри пространства: общий max сдвигал бы первый
                -- парк новой вики за все чужие.
                COALESCE((SELECT max(position) + 1 FROM wiki_taxi_parks
                           WHERE space_id = %(space)s), 0), %(by)s)
        RETURNING id
        """,
        {'slug': slug, 'name': name, 'by': created_by, 'space': space_id,
         'description': fields.get('description'), 'city': fields.get('city'),
         'address': fields.get('address'),
         'website': fields.get('website'), 'commission': fields.get('commission'),
         'logo': fields.get('logo_file_id'), 'frame': fields.get('logo_frame'),
         'head_office': fields.get('head_office_id')},
    )
    return cursor.fetchone()[0]


_PARK_UPDATABLE = ('name', 'description', 'city', 'address', 'website',
                   'commission', 'logo_file_id', 'logo_frame', 'status',
                   'position', 'slug', 'head_office_id')


def update_park(cursor, park_id, fields, *, space_id):
    """False — парка нет ИЛИ он из другого пространства. Разницы нет намеренно:
    роут отвечает «Парк не найден», и для чужого парка это правда."""
    sets, values = [], []
    for key in _PARK_UPDATABLE:
        if key in fields:
            sets.append(key + ' = %s')
            values.append(fields[key])
    if not sets:
        return False
    sets.append("updated_at = (CURRENT_TIMESTAMP AT TIME ZONE 'Asia/Almaty')")
    values.extend((park_id, space_id))
    cursor.execute('UPDATE wiki_taxi_parks SET ' + ', '.join(sets) +
                   ' WHERE id = %s AND space_id = %s', values)
    return cursor.rowcount > 0


_PROMO_KEYS = ('id', 'title', 'description', 'content', 'banner_file_id',
               'starts_at', 'ends_at', 'status', 'parks_mode', 'picked_park_ids',
               'park_ids', 'city_ids', 'cities', 'audience', 'profiles', 'condition',
               'reward_amount', 'reward_text', 'how_to_join', 'combinable_group',
               'driver_text_ru', 'driver_text_kk', 'operator_notes', 'updated_at',
               'updated_by_name', 'state')

# Состояние — по датам, а не правкой: закончившаяся акция перестаёт действовать в
# полночь сама. Имена состояний — wiki/promotions.py (STATES).
_PROMO_STATE = ("CASE WHEN pr.status <> 'active' THEN 'archived'"
                " WHEN pr.ends_at < " + _NOW + " THEN 'finished'"
                " WHEN pr.starts_at > " + _NOW + " THEN 'planned' ELSE 'running' END")


def list_promotions(cursor, include_archived=False, *, space_id, promotion_id=None):
    """Акции пространства: действующие, потом запланированные.

    include_archived — ещё закончившиеся и убранные в архив: их видит тот, кто
    справочник правит. promotion_id — одна запись, в любом состоянии.

    park_ids — парки, к которым акция относится НА САМОМ ДЕЛЕ (режим раскрыт по
    действующим паркам); picked_park_ids — что выбрано в форме вместе с
    parks_mode: для «все, кроме» это исключённые."""
    cursor.execute(
        """
        SELECT * FROM (
            SELECT pr.id, pr.title, pr.description, pr.content, pr.banner_file_id,
                   pr.starts_at, pr.ends_at, pr.status, pr.parks_mode,
                   ARRAY(SELECT pp.park_id FROM wiki_promotion_taxi_parks pp
                          WHERE pp.promotion_id = pr.id ORDER BY pp.park_id),
                   ARRAY(SELECT p.id FROM wiki_taxi_parks p
                          WHERE p.space_id = pr.space_id AND p.status = 'active'
                            AND """ + _PROMO_FOR_PARK + """
                          ORDER BY p.position, p.id),
                   ARRAY(SELECT c.id FROM wiki_promotion_cities pc
                           JOIN wiki_cities c ON c.id = pc.city_id AND c.space_id = pr.space_id
                          WHERE pc.promotion_id = pr.id ORDER BY c.position, c.name),
                   ARRAY(SELECT c.name FROM wiki_promotion_cities pc
                           JOIN wiki_cities c ON c.id = pc.city_id AND c.space_id = pr.space_id
                          WHERE pc.promotion_id = pr.id ORDER BY c.position, c.name),
                   pr.audience, pr.profiles, pr.condition, pr.reward_amount, pr.reward_text,
                   pr.how_to_join, pr.combinable_group, pr.driver_text_ru, pr.driver_text_kk,
                   pr.operator_notes, pr.updated_at,
                   (SELECT u.name FROM users u WHERE u.id = COALESCE(pr.updated_by, pr.created_by)),
                   """ + _PROMO_STATE + """ AS state
              FROM wiki_promotions pr
             WHERE pr.space_id = %(space)s
               AND (%(id)s::int IS NULL OR pr.id = %(id)s::int)
        ) found
         WHERE %(archived)s OR %(id)s::int IS NOT NULL OR found.state IN ('running', 'planned')
         ORDER BY array_position(ARRAY['running', 'planned', 'finished', 'archived'], found.state),
                  found.ends_at NULLS LAST, found.id
        """,
        {'space': space_id, 'archived': bool(include_archived), 'id': promotion_id},
    )
    rows = []
    for row in cursor.fetchall():
        item = dict(zip(_PROMO_KEYS, row))
        for key in ('park_ids', 'picked_park_ids', 'city_ids', 'cities', 'audience', 'profiles'):
            item[key] = list(item[key] or [])
        item['is_running'] = item['state'] == wiki_promotions.RUNNING
        item['summary'] = wiki_promotions.summary(item)
        # Дни — строками ГГГГ-ММ-ДД: момент «30.12 23:59:59» уходит в JSON с пометкой
        # GMT, и браузер в Алматы показал бы 31 декабря.
        for day_key, key in (('valid_from', 'starts_at'), ('valid_to', 'ends_at'),
                             ('updated_on', 'updated_at')):
            found_day = wiki_promotions.day(item[key])
            item[day_key] = found_day.isoformat() if found_day else None
        item['banner_url'] = ('/api/wiki/file/%s' % item['banner_file_id']) if item['banner_file_id'] else None
        rows.append(item)
    return rows


def promotion_title_taken(cursor, title, *, space_id, exclude_id=None):
    """Есть ли в пространстве другая акция с этим названием (не в архиве).

    Название — то, по чему акцию различают водитель и ИИ: две «Быстрый старт» с
    разными условиями читались бы как одна."""
    cursor.execute(
        "SELECT 1 FROM wiki_promotions"
        " WHERE space_id = %s AND status = 'active' AND lower(title) = lower(%s)"
        "   AND (%s::int IS NULL OR id <> %s::int)",
        (space_id, title, exclude_id, exclude_id),
    )
    return cursor.fetchone() is not None


# Колонки, которые пишет форма. Порядок — для INSERT и UPDATE один.
_PROMO_UPDATABLE = ('title', 'description', 'content', 'banner_file_id',
                    'starts_at', 'ends_at', 'status', 'parks_mode', 'audience', 'profiles',
                    'condition', 'reward_amount', 'reward_text', 'how_to_join',
                    'combinable_group', 'driver_text_ru', 'driver_text_kk', 'operator_notes')


def create_promotion(cursor, *, fields, park_ids, city_ids, created_by, space_id):
    names = [key for key in _PROMO_UPDATABLE if key in fields]
    cursor.execute(
        'INSERT INTO wiki_promotions (space_id, created_by, updated_by, ' + ', '.join(names) + ')'
        ' VALUES (%s, %s, %s, ' + ', '.join(['%s'] * len(names)) + ') RETURNING id',
        [space_id, created_by, created_by] + [fields[key] for key in names],
    )
    promotion_id = cursor.fetchone()[0]
    set_promotion_parks(cursor, promotion_id, park_ids, space_id=space_id)
    set_promotion_cities(cursor, promotion_id, city_ids, space_id=space_id)
    return promotion_id


def update_promotion(cursor, promotion_id, fields, *, space_id, updated_by=None):
    """Правка записи. Пустые fields — только отметить, кто и когда правил: парки и
    города лежат в своих таблицах, и без отметки их правка осталась бы без даты."""
    sets, values = [], []
    for key in _PROMO_UPDATABLE:
        if key in fields:
            sets.append(key + ' = %s')
            values.append(fields[key])
    sets.append('updated_by = COALESCE(%s::int, updated_by)')
    sets.append('updated_at = ' + _NOW)
    values.extend((updated_by, promotion_id, space_id))
    cursor.execute('UPDATE wiki_promotions SET ' + ', '.join(sets) +
                   ' WHERE id = %s AND space_id = %s', values)
    return cursor.rowcount > 0


def set_promotion_cities(cursor, promotion_id, city_ids, *, space_id):
    """Города акции. Чужой город связи не создаёт — как и чужой парк ниже."""
    cursor.execute('DELETE FROM wiki_promotion_cities WHERE promotion_id = %s', (promotion_id,))
    ids = sorted({int(value) for value in (city_ids or []) if value})
    if not ids:
        return
    cursor.execute(
        """
        INSERT INTO wiki_promotion_cities (promotion_id, city_id)
        SELECT pr.id, c.id
          FROM wiki_promotions pr
          JOIN wiki_cities c ON c.space_id = pr.space_id
         WHERE pr.id = %s AND c.id = ANY(%s) AND pr.space_id = %s
        ON CONFLICT DO NOTHING
        """,
        (promotion_id, ids, space_id),
    )


def set_promotion_parks(cursor, promotion_id, park_ids, *, space_id):
    """Парки акции. Чужой park_id в теле запроса связи не создаёт.

    Парк выбирается запросом, а не подставляется значением: акция пространства
    «Тез», привязанная к парку Таксопарков, показала бы этот парк в её карточке
    — то есть утечка в обход самой вкладки «Парки».
    """
    cursor.execute('DELETE FROM wiki_promotion_taxi_parks WHERE promotion_id = %s',
                   (promotion_id,))
    for park_id in sorted({int(p) for p in (park_ids or []) if p}):
        cursor.execute(
            """
            INSERT INTO wiki_promotion_taxi_parks (promotion_id, park_id)
            SELECT pr.id, p.id
              FROM wiki_promotions pr
              JOIN wiki_taxi_parks p ON p.space_id = pr.space_id
             WHERE pr.id = %s AND p.id = %s AND pr.space_id = %s
            ON CONFLICT DO NOTHING
            """,
            (promotion_id, park_id, space_id),
        )


def logo_space_ids(cursor, file_id):
    """Пространства, в которых этот файл — логотип парка или баннер акции.

    Пусто — файл справочнику не принадлежит.

    Единственная функция модуля без аргумента space_id, и это не забывчивость:
    пространство здесь ОТВЕТ, а не условие выборки. Спрашивают ровно затем,
    чтобы роут /file/<id> сверил его с пространствами читателя. Без этого
    логотип видел бы один загрузивший: непривязанный к статье файл роут отдаёт
    только автору загрузки, и в рельсе витрины у всех остальных стояла бы
    битая картинка.

    Баннер акции здесь же, хотя грузить его пока неоткуда: колонка
    banner_file_id живёт в схеме с самого начала, и первая же форма для неё
    наступила бы на ту же яму.
    """
    cursor.execute(
        """
        SELECT space_id FROM wiki_taxi_parks WHERE logo_file_id = %(file)s
         UNION
        SELECT space_id FROM wiki_promotions WHERE banner_file_id = %(file)s
        """,
        {'file': file_id},
    )
    return {row[0] for row in cursor.fetchall()}


def slug_is_free(cursor, slug, exclude_id=None, *, space_id):
    """Свободен ли слаг В ЭТОМ пространстве (уникальность там же — см. схему)."""
    cursor.execute(
        'SELECT 1 FROM wiki_taxi_parks '
        ' WHERE space_id = %s AND slug = %s AND (%s::int IS NULL OR id <> %s::int)',
        (space_id, slug, exclude_id, exclude_id),
    )
    return cursor.fetchone() is None
