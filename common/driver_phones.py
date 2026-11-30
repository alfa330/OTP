# -*- coding: utf-8 -*-
"""Дополнительные номера водителя (задача Тез КЦ #469, п. 5) — общее правило объединения ответов TEZ APP.

Просьба: «Предусмотреть возможность добавления нескольких контактных номеров в одну карточку водителя. Все номера
должны быть привязаны к одному аккаунту водителя. Система должна учитывать каждый из указанных номеров при сверке с
админ-панелью. Если водитель выполняет заказы с любого из привязанных номеров, результат должен засчитываться
оператору в успешные сделки. Исключить дублирование успешных сделок при наличии нескольких номеров одного водителя».

Номера хранит раздел обзвона (dial_list_driver_phones: отдел, основной номер водителя в базе отдела, дополнительный).
TEZ APP знает поездки по номеру профиля, поэтому про водителя спрашиваем все его номера, а ответ сводим в один — на
основной номер, по которому живут строки баз (лид автообзвона, лид базы успешек): водитель остаётся одной строкой, и
успешка у него одна, как и раньше (по строке, не по номеру).

Как сводим даты (одна строка на водителя):
  month       первый заказ в месяце     — самый ранний из номеров: водитель вышел на линию, как только поехал хоть с одного
  prev        первый заказ прошлого     — самый ранний (поле осталось у старых ответов)
  last_before последний заказ до месяца — самый поздний: работал до месяца хоть с одного номера — значит, работал
                                          (правило «спал 30 дней» не должно засчитать работавшего с другого номера)
  registered  создание аккаунта         — самое раннее
  last_order  последняя поездка         — самая поздняя
  account_known — ответ про аккаунт был хоть по одному номеру
Номер, по которому TEZ APP не ответил, в сводку не входит; не ответил ни по одному — водителя в сводке нет (как и
раньше: «не знаем», а не «не ездил»).
"""

EARLIEST = ("month", "prev", "registered")
LATEST = ("last_before", "last_order")
MAX_EXTRA_PHONES = 5


def _pick(values, latest):
    known = [v for v in values if v is not None]
    if not known:
        return None
    try:
        return max(known) if latest else min(known)
    except TypeError:
        # Разные типы дат (с поясом и без) — берём первый известный: сравнение вслепую хуже честного «как есть».
        return known[0]


def merge_answers(answers, extras_by_main):
    """Ответ TEZ APP {номер: {...}} → тот же вид, но по основным номерам водителей с учётом дополнительных.

    extras_by_main — {основной номер: [дополнительные]}. Номера, которых нет ни основными, ни дополнительными, идут
    как есть. Дополнительный номер в ответе отдельной строкой не остаётся."""
    answers = answers or {}
    extras_by_main = extras_by_main or {}
    extra_set = {extra for extras in extras_by_main.values() for extra in extras}
    merged = {phone: dict(value or {}) for phone, value in answers.items() if phone not in extra_set}
    for main, extras in extras_by_main.items():
        parts = [answers[p] for p in [main] + list(extras or []) if p in answers and answers[p] is not None]
        if not parts:
            continue
        combined = dict(answers.get(main) or {})
        for key in EARLIEST:
            if any(key in part for part in parts):
                combined[key] = _pick([part.get(key) for part in parts], latest=False)
        for key in LATEST:
            if any(key in part for part in parts):
                combined[key] = _pick([part.get(key) for part in parts], latest=True)
        if any("account_known" in part for part in parts):
            combined["account_known"] = any(bool(part.get("account_known")) for part in parts)
        # Какой номер дал первый заказ месяца — для журнала и отладки (основной или дополнительный).
        month = combined.get("month")
        if month is not None:
            source = next((p for p in [main] + list(extras or [])
                           if p in answers and (answers[p] or {}).get("month") == month), main)
            if source != main:
                combined["month_phone"] = source
        merged[main] = combined
    return merged


def phones_with_extras(phones, extras_by_main):
    """Номера для запроса в TEZ APP: основные и их дополнительные, без повторов, в порядке."""
    out, seen = [], set()
    for phone in phones or []:
        for p in [phone] + list((extras_by_main or {}).get(phone) or []):
            if p and p not in seen:
                seen.add(p)
                out.append(p)
    return out
