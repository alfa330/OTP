# -*- coding: utf-8 -*-
"""Таксопарк и ID водителя у «Удаленного КЦ» — в телефоне оператора (владелец, 15.12.2026: «надо сделать отображение
айди водителя и таксопарк»).

Откуда. Название парка Sapar по API не отдаёт (ни по ИИН, ни списком), а CRM — только по одному водителю и не чаще
45 раз в минуту: база в 40 тыс. водителей — 15 часов. Зато парк и ID стоят в файле месяца, из которого собирают базу
(«Название парка», «ID водителя»). Их берёт загрузка базы, если такие колонки в файле есть, а уже загруженным —
ручка leads/parks: список «ИИН — таксопарк — ID» меняет только эти два поля, без имён, городов, состава отчёта и
нового файла в списке.

Хранение — колонки «Активации водителей», у удалённого КЦ до этого пустые: park_name и driver_id. ID из Sapar
(yandex_driver_ids, driver_ids.py) — запасной, для водителей без ID из файла. Тот же это ID у 99,6 % водителей (сверка
15.12.2026: 38 048 из 38 208), но у 9 % их несколько — аккаунты в разных парках, — и какой из них от показанного парка,
Sapar не говорит.
"""
import collections

from psycopg2.extras import execute_values

from common import leads_file

from . import activation

# Шапки колонок — по старшинству, а не «первая попавшаяся»: в выгрузке услуг Sapar «Таксопарк» — это ТОО, а парк
# стоит в «Название парка»; рядом с «ID водителя» бывает и «Yandex Driver Id».
PARK_HEADERS = ("название_парка", "диспетчерская", "парк", "park_name", "park", "таксопарк")
DRIVER_ID_HEADERS = ("id_водителя", "айди_водителя", "yandex_driver_id", "driver_id", "contractor_id", "account_id")
PARK_MAX = 128                  # dial_list_leads.park_name
WRITE_CHUNK = 500               # строки водителей нужны и звонкам: замок — на порцию, не на всю базу

NO_IIN_COLUMN = "В файле нет колонки «ИИН» — водителей не найти."
NO_INFO_COLUMNS = "В файле нет ни колонки «Таксопарк» (или «Название парка»), ни колонки «ID водителя»."

_WRITE_SQL = """
    UPDATE dial_list_leads l
    SET park_name = CASE WHEN v.park <> '' THEN v.park ELSE l.park_name END,
        driver_id = CASE WHEN v.driver_id <> '' THEN v.driver_id ELSE l.driver_id END
    FROM (VALUES %s) AS v(department_id, period, iin, park, driver_id)
    WHERE l.department_id = v.department_id AND l.period = v.period AND l.iin = v.iin AND l.iin <> ''
      AND ((v.park <> '' AND l.park_name <> v.park) OR (v.driver_id <> '' AND l.driver_id <> v.driver_id))
    RETURNING l.id
"""
# Загрузка базы сменила ИИН у номера: это другой водитель, парк и ID прежнего — не его (import_leads). Подписавшему ИИН
# не меняют — его строку условие l.iin = v.iin не берёт.
RESET_SQL = """
    UPDATE dial_list_leads l SET park_name = '', driver_id = ''
    FROM (VALUES %s) AS v(department_id, period, phone, iin)
    WHERE l.department_id = v.department_id AND l.period = v.period AND l.phone_norm = v.phone AND l.iin = v.iin
      AND (l.park_name <> '' OR l.driver_id <> '')
"""


def _column(header, names):
    return next((header.index(name) for name in names if name in header), None)


def clean_park(value):
    return " ".join(str(value or "").split())[:PARK_MAX]


def parse(raw_bytes, file_ext, clean_iin, required=True, max_rows=None):
    """Файл → {ИИН: (таксопарк, ID водителя)}. clean_iin — проверка ИИН раздела (service.clean_iin).
    required=False — файл базы: колонок парка и ID в нём может не быть, тогда {}.

    Строк на водителя бывает несколько (в выгрузке услуг строка — акт): берётся самая частая пара «парк — ID»
    целиком, чтобы ID был от того же парка. Чего нет — ''; водитель без парка и без ID не попадает. ValueError — файл
    не читается, нет колонки ИИН или обеих колонок парка и ID, строк больше предела."""
    limit = int(max_rows) if max_rows is not None else leads_file.MAX_LEAD_ROWS
    raw_rows = leads_file._read_rows(raw_bytes, file_ext)
    header = [leads_file._norm_header(cell) for cell in raw_rows[0]]
    iin_idx = _column(header, sorted(leads_file.IIN_HEADERS))
    park_idx, id_idx = _column(header, PARK_HEADERS), _column(header, DRIVER_ID_HEADERS)
    if iin_idx is None or (park_idx is None and id_idx is None):
        if not required:
            return {}
        raise ValueError(NO_IIN_COLUMN if iin_idx is None else NO_INFO_COLUMNS)
    if len(raw_rows) - 1 > limit:
        raise ValueError(f"В файле больше {limit} строк с данными. Разделите его на несколько файлов.")

    def cell(row, idx):
        return row[idx] if idx is not None and idx < len(row) else None

    pairs = {}
    for row in raw_rows[1:]:
        iin = clean_iin(leads_file._iin_cell(cell(row, iin_idx)))
        pair = (clean_park(cell(row, park_idx)), activation.clean_account_id(cell(row, id_idx)))
        if iin and any(pair):
            pairs.setdefault(iin, collections.Counter())[pair] += 1
    return {iin: counted.most_common(1)[0][0] for iin, counted in pairs.items()}


def save(db, department_id, period, info):
    """Записать водителям базы месяца парк и ID по ИИН, порциями своих транзакций. info — из parse. Пустое прежнее не
    затирает, строка без изменений не переписывается, updated_at не трогается: парк — не событие журнала.
    → {"drivers": водителей в файле, "matched": из них в базе, "updated": записано строк}."""
    counts = {"drivers": len(info), "matched": 0, "updated": 0}
    values = [(int(department_id), period, iin, park, driver_id) for iin, (park, driver_id) in info.items()]
    for start in range(0, len(values), WRITE_CHUNK):
        chunk = values[start:start + WRITE_CHUNK]
        with db._get_cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM dial_list_leads WHERE department_id = %s AND period = %s AND iin = ANY(%s)",
                        (int(department_id), period, [row[2] for row in chunk]))
            counts["matched"] += int(cur.fetchone()[0])
            counts["updated"] += len(execute_values(cur, _WRITE_SQL, chunk, page_size=WRITE_CHUNK, fetch=True,
                                                    template="(%s::integer, %s::date, %s, %s, %s)"))
    return counts


def shown_id(driver_id, yandex_driver_ids):
    """ID водителя для показа: из файла, иначе первый из Sapar; нет — ''."""
    return (activation.clean_account_id(driver_id)
            or activation.clean_account_id(str(yandex_driver_ids or "").split(",")[0]))


def driver_block(park, driver_id, yandex_driver_ids, city=""):
    """Блок driver телефону удалённого КЦ или None — показать нечего.

    label — вторая строка водителя в очереди: её рисует и нынешний телефон, вместо «Ещё не звонили». Парк — первым:
    длинную строку телефон режет с конца. park и driver_id — отдельно, для карточки звонка и окна итога. Ссылок и
    поездок, как у Тез, здесь нет; номера тоже."""
    park, shown = clean_park(park), shown_id(driver_id, yandex_driver_ids)
    if not park and not shown:
        return None
    return {"label": " · ".join(part for part in (f"Парк: {park}" if park else "", f"ID: {shown}" if shown else "")
                                if part),
            "park": park, "driver_id": shown, "city": str(city or "").strip(), "profile_url": "",
            "registered": None, "registration_label": ""}
