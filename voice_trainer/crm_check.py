"""Оценка оформления в CRM после звонка тренажёра (владелец, 02.12.2026: «добавь
просто оценку, насколько правильно заполнил CRM»).

Пункты «Работы в CRM» считает браузер (src/components/wiki/trainers/crmWork.js):
нашёл ли водителя, открыл ли карточку, оформил ли обращение на него, верны ли
«Звонок/Чат», В/У, парк и город — это факты, они сверяются с карточкой один к
одному. Три пункта фактом не проверить: подходит ли категория к вопросу водителя,
поймёт ли отдел комментарий, по делу ли обращение в Яндекс. Их проверяет модель
(routes._crm_review), и её вердикт ложится на тот же пункт.

Оценка — доля верных пунктов из 100. Обращение на водителя звонка не оформлено —
0: «насколько правильно заполнил» без заполнения не бывает, а доля по двум
оставшимся пунктам («нашёл», «открыл») дала бы незаработанные 67.
"""
from __future__ import annotations

# Пункты, которые проверяет модель. Ключи — те же, что у пунктов crmWork.js.
AI_KEYS = ('category', 'comment', 'yandex')

# Название пункта, когда его проверила модель: «Комментарий заполнен ✕» у
# заполненного комментария читалось бы как ошибка правила, а не как оценка сути.
AI_TITLES = {
    'category': 'Категория — по вопросу водителя',
    'comment': '«Комментарий» — понятен отделу',
    'yandex': 'Обращение в Яндекс — по делу',
}

_WHY_LIMIT = 300


def _items(record) -> list[dict]:
    return list((record or {}).get('items') or [])


def _by_key(items) -> dict:
    return {item.get('key'): item for item in items if item.get('key')}


def needs_check(record) -> bool:
    """Есть ли что проверять модели: обращение оформлено, и хоть один из её
    пунктов не решён правилом заранее (неверная ветка, пустой комментарий,
    чужой парк у обращения в Яндекс — уже ошибки, спрашивать незачем)."""
    by_key = _by_key(_items(record))
    if (by_key.get('request') or {}).get('ok') is not True:
        return False
    return any(key in by_key and by_key[key].get('ok') is not False
               for key in AI_KEYS)


def verdicts_from(raw) -> dict:
    """Ответ модели → {ключ: {ok, why}} только по её пунктам и только годное."""
    out = {}
    for key in AI_KEYS:
        value = (raw or {}).get(key)
        if isinstance(value, dict) and isinstance(value.get('ok'), bool):
            out[key] = {'ok': value['ok'],
                        'why': ' '.join(str(value.get('why') or '').split())[:_WHY_LIMIT]}
    return out


def merge(record) -> list[dict]:
    """Пункты с вердиктами модели. Ошибка, найденная правилом, остаётся ошибкой:
    модель её не отменяет."""
    verdicts = ((record or {}).get('check') or {}).get('verdicts') or {}
    out = []
    for item in _items(record):
        verdict = verdicts.get(item.get('key'))
        if verdict is None or item.get('ok') is False:
            out.append(item)
            continue
        merged = {**item, 'ok': verdict['ok'], 'by_ai': True,
                  'title': AI_TITLES.get(item.get('key'), item.get('title'))}
        # Неверно — показываем, что не так; верно — оставляем то, что заполнено.
        if not verdict['ok'] and verdict.get('why'):
            merged['detail'] = verdict['why']
        out.append(merged)
    return out


def score(record) -> int | None:
    """Оценка из 100. None — оценивать пока нечего (или проверка модели не прошла)."""
    items = merge(record)
    if not items:
        return None
    if (_by_key(items).get('request') or {}).get('ok') is False:
        return 0
    status = ((record or {}).get('check') or {}).get('status')
    if needs_check(record) and status != 'done':
        return None
    rated = [item for item in items if isinstance(item.get('ok'), bool)]
    if not rated:
        return None
    return round(100 * sum(1 for item in rated if item['ok']) / len(rated))


def form_text(record) -> str:
    """Обращение и запрос в Яндекс так, как их заполнил стажёр, — для модели."""
    lines = ['ОБРАЩЕНИЕ, КАК ЕГО ЗАПОЛНИЛ СТАЖЁР:']
    form = (record or {}).get('form') or []
    lines += [f'{label}: {value}' for label, value in form] or ['(полей нет)']
    yandex = (record or {}).get('yandex')
    lines.append('')
    lines.append('ОБРАЩЕНИЕ В ПОДДЕРЖКУ ЯНДЕКСА:')
    if yandex:
        lines.append(f"Тема: {yandex.get('topics') or 'не выбрана'}")
        lines.append(f"Таксопарк: {yandex.get('park') or '—'}")
        lines += [f'{label}: {value}' for label, value in yandex.get('fields') or []]
        lines.append(f"Текст: {yandex.get('text') or '(пусто)'}")
    else:
        lines.append('не писал')
    return '\n'.join(lines)


def view(record) -> dict | None:
    """crm_work сессии → то, что видят окно разбора и журнал."""
    if not record:
        return None
    check = record.get('check') or {}
    items = merge(record)
    rated = [item for item in items if isinstance(item.get('ok'), bool)]
    return {
        'items': items,
        # С вердиктами модели счёт пересчитывается по пунктам; запись без
        # пунктов (старая или усечённая) отдаёт то, что в ней сохранено.
        'done': sum(1 for item in rated if item['ok']) if items else record.get('done'),
        'total': len(rated) if items else record.get('total'),
        'score': score(record),
        'at': record.get('at'),
        'check': ({'status': check.get('status'), 'summary': check.get('summary') or '',
                   'error': check.get('error'), 'model': check.get('model')}
                  if check else None),
    }
