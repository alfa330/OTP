# -*- coding: utf-8 -*-
"""Чистая логика журнала телефона: ни базы, ни Flask — модуль импортируют ручки, скрипт и тесты.

Строка журнала (ICoreDiag.cpp, Emit):
    2026-11-29 14:06:50.185 [call] ОТКАЗ входящему 486 Busy: …
Дампы SIP идут продолжением — строками без метки под строкой «[pjsip] …». Такая строка принадлежит
последней строке с меткой: её время и её тег.
"""
import base64
import binascii
import gzip
import re
from datetime import date, datetime, time, timedelta

# Сырой кусок за один запрос. Телефон шлёт до 384 КБ (в base64 это ~512 КБ — под потолок тела
# запроса у входа кластера); запас — на случай, если частоту и размер когда-то поменяют на сервере.
MAX_CHUNK_BYTES = 768 * 1024
UTF8_BOM = b'\xef\xbb\xbf'

# Поля, которые приходят от телефона текстом, — с потолком длины: журнал не место для мусора.
META_LIMITS = {'machine': 64, 'win_user': 64, 'version': 32, 'file': 64, 'file_id': 80}

_STAMP = re.compile(r'^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) \[([A-Za-z0-9_-]{1,16})\]')
# BOM впереди — первая строка файла: её метка тоже метка.
_STAMP_BYTES = re.compile(rb'^(?:\xef\xbb\xbf)?(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) \[', re.M)
_CONTROL = re.compile(r'[\x00-\x1f\x7f]')

# «Без SIP»: дампы и сводки pjsip — 97 % объёма журнала (замер 01.12.2026 на журнале 6766: 1,89 из 1,94 МБ),
# а решения телефона (статусы, отказы, регистрация, отчёты) — в остальных трёх процентах.
SIP_TAGS = frozenset({'pjsip'})


class ChunkError(ValueError):
    """Кусок не принят: текст ошибки уходит телефону в ответе 400/413."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def clean_meta(value, limit):
    """Текстовое поле от телефона: без управляющих символов, обрезано по длине."""
    text = _CONTROL.sub('', str(value or '')).strip()
    return text[:limit]


def decode_chunk(data_b64):
    """base64 из запроса → сырые байты куска. Пусто, не base64, больше потолка — ChunkError."""
    if not isinstance(data_b64, str) or not data_b64.strip():
        raise ChunkError('Нет данных журнала (data)')
    # Длина base64 известна до декодирования: огромное тело не раскладываем в память зря.
    if len(data_b64) > (MAX_CHUNK_BYTES * 4) // 3 + 8:
        raise ChunkError('Кусок журнала больше %d КБ' % (MAX_CHUNK_BYTES // 1024), status=413)
    try:
        raw = base64.b64decode(data_b64.strip(), validate=True)
    except (binascii.Error, ValueError):
        raise ChunkError('data — не base64')
    if not raw:
        raise ChunkError('Нет данных журнала (data)')
    if len(raw) > MAX_CHUNK_BYTES:
        raise ChunkError('Кусок журнала больше %d КБ' % (MAX_CHUNK_BYTES // 1024), status=413)
    return raw


def strip_bom(raw):
    """Первый кусок файла начинается с BOM (журнал открывают «Блокнотом») — в склейке он лишний."""
    return raw[len(UTF8_BOM):] if raw.startswith(UTF8_BOM) else raw


def parse_stamp(text):
    """'2026-11-29 14:06:50.185' → datetime; не метка — None."""
    try:
        return datetime.strptime(text, '%Y-%m-%d %H:%M:%S.%f')
    except (TypeError, ValueError):
        return None


def line_span(raw):
    """Время первой и последней строки куска (часы компьютера оператора, без пояса) или (None, None)."""
    first = last = None
    for match in _STAMP_BYTES.finditer(raw):
        moment = parse_stamp(match.group(1).decode('ascii'))
        if moment is None:
            continue
        if first is None:
            first = moment
        last = moment
    return first, last


def split_by_day(raw):
    """Границы частей куска по дням: [(начало, конец)] в байтах raw, части идут подряд и покрывают всё.

    Кусок переходит через полночь, когда телефон закрыли до выгрузки и остаток уехал вместе с началом
    следующего дня: целиком он лёг бы днём последней строки, и первый день показал бы конец раньше
    настоящего. Строки-продолжения остаются со своей строкой с меткой — граница всегда перед меткой."""
    bounds = []
    start = 0
    current = None
    for match in _STAMP_BYTES.finditer(raw):
        day = match.group(1)[:10]
        if current is not None and day != current:
            bounds.append((start, match.start()))
            start = match.start()
        current = day
    bounds.append((start, len(raw)))
    return bounds


def gzip_bytes(raw):
    # mtime=0: одинаковый кусок — одинаковые байты (повтор отсекает индекс, но и тест сравнивает побайтово).
    return gzip.compress(raw, compresslevel=6, mtime=0)


def gunzip_bytes(body):
    return gzip.decompress(bytes(body))


def day_window(day, start_hm=None, end_hm=None):
    """День и необязательные «с»/«по» (ЧЧ:ММ) → [начало, конец). «по» включает свою минуту целиком."""
    if isinstance(day, str):
        day = date.fromisoformat(day.strip())
    start = datetime.combine(day, time.min)
    end = start + timedelta(days=1)
    if start_hm:
        start = datetime.combine(day, _parse_hm(start_hm))
    if end_hm:
        end = datetime.combine(day, _parse_hm(end_hm)) + timedelta(minutes=1)
    if end <= start:
        raise ValueError('«по» раньше «с»')
    return start, end


def _parse_hm(value):
    text = str(value).strip()
    try:
        return datetime.strptime(text, '%H:%M').time()
    except ValueError:
        raise ValueError('Время — ЧЧ:ММ, например 14:05')


class LineFilter:
    """Отбор строк по времени и тегу через несколько кусков подряд.

    Состояние (время и тег последней строки с меткой) переходит из куска в кусок: дамп SIP, разрезанный
    границей куска, достаётся той же строке, что и его начало."""

    def __init__(self, start=None, end=None, drop_tags=frozenset()):
        self.start = start
        self.end = end
        self.drop_tags = frozenset(drop_tags or ())
        self.moment = None
        self.tag = None
        self.kept_lines = 0

    def reset(self):
        """Новый файл или новая машина: продолжение прошлого куска сюда не относится."""
        self.moment = None
        self.tag = None

    def feed(self, text):
        out = []
        for line in text.splitlines(keepends=True):
            match = _STAMP.match(line)
            if match:
                self.moment = parse_stamp(match.group(1))
                self.tag = match.group(2)
            if self._keep():
                out.append(line)
        self.kept_lines += len(out)
        return ''.join(out)

    def _keep(self):
        if self.moment is None:
            # Хвост чужого куска без своей метки: в окно по времени он не попадает, а без окна — берём.
            return self.start is None and self.end is None and self.tag not in self.drop_tags
        if self.tag in self.drop_tags:
            return False
        if self.start is not None and self.moment < self.start:
            return False
        if self.end is not None and self.moment >= self.end:
            return False
        return True


def human_bytes(count):
    count = int(count or 0)
    if count < 1024:
        return '%d Б' % count
    if count < 1024 * 1024:
        return '%.0f КБ' % (count / 1024)
    return ('%.1f МБ' % (count / 1024 / 1024)).replace('.', ',')
