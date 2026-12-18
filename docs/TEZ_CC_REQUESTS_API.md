# Запросы из внутреннего чата Тез в iCORE («Запросы КЦ») — API

Версия 1.1 от 18.12.2026. Все ручки — под `/api/cc-requests` (адреса стендов — раздел «Окружения и ключи»).

Оператор Тез КЦ ведёт переписку в вашем внутреннем чате. Когда вопрос не решается в чате
(разморозка баланса, проверка заказа, жалоба), оператор прямо из чата создаёт **запрос** в
iCORE. Запрос попадает в очередь отдела, который его разбирает (L2 / ООЗ, финансы и др.), — тем
же путём, что запросы из карточки звонка. Ход запроса — принят, нужна информация, ответ отдела,
решён или отменён — приходит вам событиями (вебхук) и виден по запросу.

Каждое обращение из чата — и без запроса — тоже передаётся в iCORE (`PUT /contacts/{id}`): с
причинами из того же справочника оно попадает в журнал «Обращения» и в отчёты по причинам.

В iCORE у запроса и обращения из чата источник **«Чат Тез»**: он виден в списке запросов, в окне
запроса (вместе с названием и ссылкой на ваш чат), в журнале обращений, в сообщении
Telegram-группе отдела и в выгрузке.

## Коротко

- **Ключ** — заголовок `X-Api-Key: <ключ>`. Ключ выдаёт iCORE, в нём открыт доступ «Запросы КЦ из
  чата Тез». Хранить только на сервере. На каждое ваше окружение — свой ключ и своя подписка.
- **Тестовый стенд** — `https://dev.icorehub.kz`: тот же API, своя база, тестовые сотрудники.
  Проверочные запросы — только туда: на проде они попадают в настоящую очередь отдела.
- **Справочник** — `GET /catalog`: отделы-получатели, их типы запросов с полями, дерево причин,
  статусы, пределы. По нему вы строите форму запроса у себя в чате.
- **Автор запроса — сотрудник iCORE.** Аккаунт вашего пользователя один раз связывается с его
  учётной записью iCORE по почте: iCORE присылает ему код, он вводит код у вас (раздел «Связь»).
  Дальше в каждом запросе вы передаёте только ID своего пользователя.
- **Запрос** — `POST /requests`; повтор с тем же `external_id` не создаёт второй запрос.
- **Обращение без запроса** — `PUT /contacts/{external_id}`: причины, аккаунт, оператор, чат; попадает
  в журнал «Обращения» и отчёты iCORE. Запрос привязывается к обращению полем `contact_external_id`.
- **Переписка** — `POST /requests/{id}/messages`; **вернуть в работу** — `POST /requests/{id}/reopen`.
- **События** — вебхук с подписью HMAC: создан, принят в работу, статус, ответ отдела, передан в
  другой отдел, изменена причина, связь подтверждена или снята, справочник изменился.
- **Время** — ISO 8601 с поясом Алматы: `2026-12-18T10:15:00+05:00`.
- **Предел** — 120 вызовов в минуту на ключ (`429` и `Retry-After`).

## Окружения и ключи

| Окружение iCORE | Адрес | Для каких ваших окружений |
|---|---|---|
| Прод | `https://api.icorehub.kz/api/cc-requests` | prod — настоящие запросы в очередь отдела |
| Тестовый стенд | `https://dev.icorehub.kz/api/cc-requests` | test, stage — тот же код, своя база |

- **Ключ — на каждое ваше окружение свой** (test, stage, prod): у каждого ключа своя подписка на
  события, свои связи пользователей и свои запросы — окружения не видят друг друга. Ключи прода и
  стенда разные: ключ прода на стенде не действует, и наоборот.
- **На стенде** — справочник как на проде, тестовые оператор и сотрудник ООЗ (логины для входа в
  iCORE стенда даём вместе с ключами): оператором подтверждаете связь в разделе «Запросы КЦ»
  (письма на стенде не уходят), сотрудником ООЗ сами проводите запрос по статусам — принять,
  попросить информацию, ответить, решить, — а события приходят на ваш адрес.
- Стенд обновляется вместе с нашей разработкой (несколько раз в день, перерыв — до минуты).

## Формат ответов и ошибок

Ответы — JSON в UTF-8. Ошибка — `{"error": "текст по-русски", "code": "CC_…"}`; если не так
отдельные поля тела — ещё `"fields": {"поле": "что не так"}`:

```json
{"error": "Заполните отмеченные поля", "code": "CC_INVALID",
 "fields": {"fields.f1": "Заполните поле «Сумма»", "order_number": "Укажите номер заказа"}}
```

Полный список кодов — в разделе «Ошибки».

## Проверка ключа

```http
GET /api/cc-requests/ping
X-Api-Key: <ключ>
```

```json
{"status": "ok", "key": "TEZ APP", "api_version": "1.1",
 "events": ["request.created", "request.status_changed", "request.assigned", "request.transferred",
            "request.reopened", "request.message", "request.reason_changed", "link.confirmed",
            "link.revoked", "catalog.changed"],
 "limits": {"per_minute": 120}, "email_codes": true}
```

`email_codes: false` — отправка писем на стороне iCORE пока не включена: код связи сотрудник
подтверждает в iCORE (см. «Связь»).

## Справочник

```http
GET /api/cc-requests/catalog
X-Api-Key: <ключ>
If-None-Match: "3f1c2a9b8d7e6f50"
```

Ответ — справочник целиком; заголовок `ETag` — его версия. Справочник не менялся — `304` без тела.
Справочник меняет руководитель в iCORE (новый отдел, тип, поле, причина) — вам приходит событие
`catalog.changed` с новым справочником, опрашивать по расписанию не нужно.

```json
{
  "api_version": "1.1",
  "version": "3f1c2a9b8d7e6f50",
  "department": {"id": 560, "title": "Тез КЦ"},
  "statuses": [
    {"code": "new", "label": "Новый", "closed": false, "hidden": false},
    {"code": "in_work", "label": "В работе", "closed": false, "hidden": false},
    {"code": "needs_info", "label": "Требуется информация", "closed": false, "hidden": false},
    {"code": "developers", "label": "Передано разработчикам", "closed": false, "hidden": true},
    {"code": "analysts", "label": "Передано аналитикам", "closed": false, "hidden": true},
    {"code": "two_gis", "label": "Передано в 2ГИС", "closed": false, "hidden": true},
    {"code": "cancelled", "label": "Отменён", "closed": true, "hidden": false},
    {"code": "resolved", "label": "Решён", "closed": true, "hidden": false}
  ],
  "audiences": [{"code": "driver", "label": "Водитель"}, {"code": "client", "label": "Клиент"},
                {"code": "third", "label": "Третье лицо"}],
  "reasons": [
    {"id": 1, "title": "Запрос", "audience": "driver", "path": ["Запрос"], "selectable": false, "children": [
      {"id": 12, "title": "L2 (ООЗ)", "audience": "driver", "path": ["Запрос", "L2 (ООЗ)"], "selectable": false,
       "children": [
        {"id": 13, "title": "Финансовые запросы", "audience": "driver",
         "path": ["Запрос", "L2 (ООЗ)", "Финансовые запросы"], "selectable": false, "children": [
          {"id": 14, "title": "Разморозка баланса", "audience": "driver",
           "path": ["Запрос", "L2 (ООЗ)", "Финансовые запросы", "Разморозка баланса"],
           "selectable": true, "children": [],
           "route": {"destination_id": 3, "type_id": 9, "by": "reason"}}
        ]}
      ]}
    ]}
  ],
  "destinations": [
    {"id": 3, "title": "L2 (ООЗ)", "telegram_group": true, "accept_minutes": 15, "resolve_minutes": 240,
     "pause_on_needs_info": true, "reason_ids": [12],
     "types": [
       {"id": 9, "title": "Финансовые запросы", "order_number_required": true, "files_required": false,
        "accept_minutes": null, "resolve_minutes": null, "reason_ids": [13],
        "fields": [
          {"key": "f1", "label": "Сумма", "kind": "number", "required": true, "options": []},
          {"key": "f2", "label": "Способ", "kind": "choice", "required": false, "options": ["Kaspi", "Карта"]}
        ]}
     ]}
  ],
  "settings": {"destination_required": false, "default_destination_id": null},
  "limits": {"text_max": 3500, "message_max": 3000, "files_max": 6, "file_max_bytes": 20971520,
             "files_total_max_bytes": 31457280, "field_value_max": 500, "order_number_max": 64,
             "order_number_pattern": "^[0-9A-Za-zА-Яа-яЁё#/_.\\-]+$", "external_id_max": 128}
}
```

| Поле | Что это |
|---|---|
| `statuses` | статусы запроса по порядку. `closed` — запрос закрыт. `hidden` — отдел этим статусом не пользуется (у старого запроса он всё равно может встретиться). `label` — подпись, которую отдел может поменять |
| `audiences` | ветки причин: чьё обращение — водителя, клиента или третьего лица |
| `reasons` | **весь** справочник причин обращений Тез КЦ — тот же, что у карточки входящего звонка (консультации, жалобы, запросы и др.), а не только причины, ведущие к запросу. Подходит и для обращений без запроса (`PUT /contacts`). Выбирать можно только узел с `selectable: true` (самый глубокий уровень). `audience` — ветка; `path` — путь названиями. У исходящих звонков своё дерево — в этот справочник оно не входит |
| `reasons[].route` | у выбираемой причины: какой отдел и тип iCORE подставит сам, если вы их не передадите. `by: "reason"` — по привязке причины, `"default"` — отдел по умолчанию; `null` — подставить нечего, отдел и тип нужно выбрать |
| `destinations` | отделы-получатели. `telegram_group` — отдел получает запросы ещё и в Telegram-группу. `accept_minutes` / `resolve_minutes` — срок принять в работу и решить (у типа — свой, если задан). `pause_on_needs_info` — пока «Требуется информация», срок решения стоит |
| `destinations[].types` | типы запросов отдела. Если у отдела есть типы — тип обязателен |
| `types[].fields` | поля типа: `key` — ключ, под которым вы передаёте значение; `kind` — `text`, `number`, `date` (`YYYY-MM-DD`), `choice` (одно из `options`); `required` — обязательное |
| `types[].order_number_required` / `files_required` | нужен номер заказа / хотя бы один файл |
| `settings.destination_required` | отдел обязателен, даже если у причины нет подстановки |
| `limits` | пределы длины текста, числа и размера файлов, формат номера заказа |

Какие причины подходят какому аккаунту: водителю — ветки `driver` и `third`, клиенту (пассажиру) —
`client` и `third`, запросу без аккаунта — любые.

К запросу ведут причины с `route.by: "reason"` — у них iCORE сам знает отдел (и тип). Пока у
отдела не заведены отделы-получатели (`destinations` пуст), `route` у всех причин `null`, а запросы
без отдела попадают на общую доску отдела обработки запросов (ООЗ). Отделы и типы появятся в
справочнике, когда их заведёт руководитель, — придёт `catalog.changed`.

## Связь аккаунта Тез с сотрудником iCORE

Запрос в iCORE всегда создаётся от имени сотрудника (оператора Тез КЦ): ему видны его запросы и
ответы, по нему считаются отчёты. Поэтому аккаунт вашего пользователя один раз связывается с
учётной записью iCORE. Связь появляется, только когда один и тот же человек держит и аккаунт Тез,
и почту, записанную в его карточке сотрудника iCORE: вписать в Тез чужую почту можно, а получить
код с неё — нет.

Как это выглядит у вас в чате:

1. Пользователь нажимает «Связать с iCORE». Вы отправляете `POST /links` с его ID и почтой его
   аккаунта Тез.
2. iCORE находит сотрудника отдела Тез КЦ с такой почтой и шлёт ему письмо с кодом из 6 цифр.
   Ещё сотрудник видит эту просьбу в iCORE (раздел «Запросы КЦ») и может подтвердить её там —
   если письмо не дошло.
3. Вы показываете поле «Код из письма» и отправляете код в `POST /links/{id}/confirm`.
   Подтвердил в iCORE — придёт событие `link.confirmed`; без подписки на события проверьте
   `GET /links/{external_user_id}`.
4. Связь действует, пока её не снимут (вы, сотрудник или его руководитель) или пока сотрудник
   работает в Тез КЦ.

### Попросить связь

```http
POST /api/cc-requests/links
X-Api-Key: <ключ>
Content-Type: application/json

{"external_user_id": "u-77", "email": "anna.operator@example.com", "name": "Анна Иванова"}
```

- `external_user_id` — ID пользователя у вас (например, ID сотрудника в вашей админке): строка до
  128 знаков — латиница, цифры и `. _ : @ # / + = -` — или число. В ответах и событиях он всегда
  строкой (`77` → `"77"`).
- `email` — почта его аккаунта Тез. Регистр и пробелы по краям не важны. Она должна совпадать с
  почтой в карточке сотрудника iCORE (рабочей или личной) — иначе `404 CC_EMAIL_NOT_FOUND`. Если у
  ваших аккаунтов другие почты, чем в iCORE, пришлите соответствие — руководитель внесёт их в
  карточки.
- `name` — имя у вас (попадёт в письмо: «связать ваш аккаунт Тез «Анна Иванова»…»), необязательно.

Ответ `201`:

```json
{
  "link": {"id": 15, "external_user_id": "u-77", "external_name": "Анна Иванова",
           "email": "anna.operator@example.com", "status": "pending",
           "created_at": "2026-12-18T10:00:00+05:00", "expires_at": "2026-12-18T10:15:00+05:00",
           "attempts_left": 5, "confirmed_at": null, "closed_at": null, "close_reason": null,
           "operator": null},
  "already_linked": false,
  "delivery": {"email": true, "email_masked": "an***@example.com", "email_error": null, "portal": true}
}
```

- Код живёт **15 минут**, ошибиться можно **5 раз**. Новая просьба для того же пользователя
  отменяет прежний код.
- Просить код для одного пользователя и на одну почту — не чаще 5 раз в час (`429 CC_LINK_TOO_MANY`).
- `delivery.email: false` — письмо не ушло (`email_error`: `not_configured` — у iCORE ещё не
  включена отправка писем; другое — сбой почты). Тогда сотрудник подтверждает связь в iCORE.
- Связь с той же почтой уже действует — ответ `200`, `already_linked: true`, письмо не отправляется.
- Кто за почтой — `operator` — вы узнаёте только после подтверждения.

### Подтвердить кодом

```http
POST /api/cc-requests/links/15/confirm
X-Api-Key: <ключ>
Content-Type: application/json

{"code": "482 913"}
```

Пробелы в коде допустимы. Ответ `200`:

```json
{"link": {"id": 15, "external_user_id": "u-77", "external_name": "Анна Иванова",
          "email": "anna.operator@example.com", "status": "active",
          "created_at": "2026-12-18T10:00:00+05:00", "expires_at": null, "attempts_left": null,
          "confirmed_at": "2026-12-18T10:02:41+05:00", "closed_at": null, "close_reason": null,
          "operator": {"id": 30, "name": "Анна Оператор"}}}
```

Неверный код — `400 CC_LINK_CODE_WRONG` и `attempts_left`; попытки кончились — `410 CC_LINK_ATTEMPTS`;
срок прошёл или код заменён новым — `410 CC_LINK_EXPIRED`; сотрудник нажал в iCORE «Это не я» —
`409 CC_LINK_DECLINED`. Повтор подтверждения уже действующей связи — `200`, та же связь.

Если у пользователя уже была связь с другой почтой (другим сотрудником), новая связь её заменяет.

### Посмотреть и снять

| Ручка | Что делает |
|---|---|
| `GET /api/cc-requests/links` | `{"items": [связь, …]}` — действующие и ждущие кода |
| `GET /api/cc-requests/links/{external_user_id}` | `{"link": связь}` — действующая, иначе последняя; `404 CC_LINK_NOT_FOUND` — связей не было |
| `DELETE /api/cc-requests/links/{external_user_id}` | снять действующую связь (или отменить ждущую) → `{"link": связь}` |

Состояния связи (`status`): `pending` — ждёт кода; `active` — действует; `revoked` — снята
(`close_reason`: `partner` — вами, `employee` — самим сотрудником, `manager` — руководителем,
`relinked` — заменена новой); `declined` — сотрудник ответил «Это не я»; `cancelled` — код
заменён новым; `expired` — срок или попытки кончились.

## Запросы

### Создать запрос

```http
POST /api/cc-requests/requests
X-Api-Key: <ключ>
Content-Type: application/json
```

```json
{
  "external_id": "chat-991-msg-5501",
  "author": {"external_user_id": "u-77"},
  "reason_id": 14,
  "text": "Водителю нужно разморозить баланс, деньги списаны дважды",
  "order_number": "A-1001",
  "fields": {"f1": "5000", "f2": "Kaspi"},
  "account": {"kind": "driver", "id": 70001, "name": "Сериков Ерлан", "phone": "+7 701 555 12 34",
              "city": "Алматы"},
  "chat": {"id": "991", "message_id": "5501", "title": "Сериков Ерлан — поддержка",
           "channel": "Поддержка в приложении", "url": "https://tez-admin.tezapp.org/#/chats/991"},
  "files": [{"name": "screen.png", "mime": "image/png", "content_base64": "iVBORw0KGgoAAAANSUhEUgAA…"}]
}
```

| Поле | Обязательно | Что это |
|---|---|---|
| `external_id` | очень желательно | ваш номер этого запроса (например, ID сообщения в чате), до 128 знаков. Повтор `POST` с тем же `external_id` возвращает уже созданный запрос — так безопасно повторять после таймаута |
| `author.external_user_id` | да | кто создаёт — пользователь с действующей связью |
| `reason_id` | да | причина — узел справочника с `selectable: true` из ветки, подходящей аккаунту |
| `destination_id`, `type_id` | нет | отдел и тип. Не переданы — iCORE подставит их по причине (`route` в справочнике). Передан только `type_id` — отдел берётся у типа |
| `text` | да | что нужно от отдела, 3–3500 знаков |
| `fields` | по типу | значения полей типа: `{"ключ": "значение"}` (можно и `[{"key": "f1", "value": "5000"}]`). Число — `5000` или `"5 000,50"`; дата — `"2026-12-18"`; выбор — одно из `options` |
| `order_number` | по типу | номер заказа: буквы, цифры и `# / _ . -`, до 64 знаков |
| `account` | нет | о ком запрос: `kind` — `driver`, `client` (или `passenger`), `none`; `id` — ID аккаунта в Тез; `name`, `phone`, `city` — что знаете |
| `phone`, `city` | нет | номер и город обратившегося, если отличаются от аккаунта |
| `chat` | нет | ваш чат: `id`, `message_id`, `title`, `channel`, `url`. Ссылка — только `https://` на домене `tezapp.org`: её видят сотрудники iCORE |
| `contact_external_id` | нет | номер обращения (`PUT /contacts/{external_id}`), по которому создаётся запрос: в журнале iCORE запрос стоит под этим обращением. Обращение должно быть уже передано и не удалено |
| `files` | по типу | до 6 файлов, каждый до 20 МБ, все вместе до 30 МБ: `name`, `mime`, `content_base64` (чистый base64 или `data:…;base64,…`) |

Файлы можно передать и **multipart/form-data**: поле `payload` — тот же JSON без `files`, файлы —
частями с именем `files`.

Ответ `201` (повтор того же `external_id` — `200` и `"duplicate": true`):

```json
{
  "duplicate": false,
  "request": {
    "id": 1234,
    "external_id": "chat-991-msg-5501",
    "source": "tez_chat",
    "source_label": "Чат Тез",
    "status": "new",
    "status_label": "Новый",
    "closed": false,
    "answered": false,
    "resolution": null,
    "destination": {"id": 3, "title": "L2 (ООЗ)"},
    "type": {"id": 9, "title": "Финансовые запросы"},
    "reason": {"id": 14, "title": "Запрос → L2 (ООЗ) → Финансовые запросы → Разморозка баланса"},
    "fields": [{"key": "f1", "label": "Сумма", "kind": "number", "value": "5000"},
               {"key": "f2", "label": "Способ", "kind": "choice", "value": "Kaspi"}],
    "order_number": "A-1001",
    "city": "Алматы",
    "phone": "+7 701 555-12-34",
    "account": {"kind": "driver", "id": 70001, "name": "Сериков Ерлан",
                "url": "https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A70001&view=overview"},
    "text": "Водителю нужно разморозить баланс, деньги списаны дважды",
    "author": {"operator_id": 30, "name": "Анна Оператор", "external_user_id": "u-77"},
    "assignee": null,
    "chat": {"id": "991", "message_id": "5501", "title": "Сериков Ерлан — поддержка",
             "channel": "Поддержка в приложении", "url": "https://tez-admin.tezapp.org/#/chats/991"},
    "due": {"accept_by": "2026-12-18T10:15:00+05:00", "resolve_by": "2026-12-18T14:00:00+05:00",
            "paused": false, "overdue": null},
    "reopen_count": 0,
    "url": "https://icorehub.kz/?view=client_cards&cc_request=1234",
    "created_at": "2026-12-18T10:00:00+05:00",
    "accepted_at": null,
    "first_reply_at": null,
    "resolved_at": null,
    "updated_at": "2026-12-18T10:00:00+05:00",
    "version": 98231,
    "messages": [
      {"id": 98230, "type": "message", "side": "operator", "author_name": "Анна Оператор",
       "text": "Водителю нужно разморозить баланс, деньги списаны дважды", "via_api": true,
       "at": "2026-12-18T10:00:00+05:00"},
      {"id": 98231, "type": "message", "side": "operator", "author_name": "Анна Оператор", "text": "",
       "file": {"message_id": 98231, "name": "screen.png", "mime": "image/png", "size": 182344, "kind": "photo"},
       "via_api": true, "at": "2026-12-18T10:00:00+05:00"}
    ]
  }
}
```

`delivery_error` в ответе — запрос создан, но не дошёл до Telegram-группы отдела (отдел всё равно
видит его в iCORE, iCORE дошлёт сам).

### Документ запроса

| Поле | Что это |
|---|---|
| `id` | номер запроса в iCORE (№1234) |
| `contact_external_id` | номер обращения из чата, к которому привязан запрос, или `null` |
| `external_id` | ваш номер запроса |
| `source`, `source_label` | откуда запрос: `tez_chat` «Чат Тез» (из звонка — `card` «Звонок») |
| `status`, `status_label`, `closed` | статус из справочника и его подпись; `closed` — решён или отменён |
| `answered` | отдел уже отвечал |
| `resolution` | итог решения (у `resolved`) или причина отмены (у `cancelled`) |
| `destination`, `type`, `reason` | отдел, тип и причина. Отдел может смениться — запрос передали в другой отдел; причину может исправить ООЗ |
| `fields`, `order_number`, `city`, `phone`, `account`, `text`, `chat` | то, с чем создан запрос (`fields` — заполненные поля с подписями на момент создания) |
| `author` | сотрудник iCORE (`operator_id`, `name`) и ваш пользователь (`external_user_id`) |
| `assignee` | кто ведёт запрос в отделе (`name`, `assigned_at`); `null` — ещё не принят |
| `due` | `accept_by` — принять до (пусто, если уже принят); `resolve_by` — решить до; `paused` — срок стоит («Требуется информация»); `overdue` — просрочка сейчас: `accept`, `resolve` или `null` |
| `reopen_count` | сколько раз возвращали в работу |
| `url` | ссылка на запрос в iCORE (для сотрудников iCORE) |
| `created_at`, `accepted_at`, `first_reply_at`, `resolved_at`, `updated_at` | время создания, принятия, первого ответа отдела, закрытия, последнего изменения |
| `version` | версия запроса: растёт с каждым изменением. По ней отбрасывайте опоздавшие события |
| `messages` | переписка и история (только в ответах о самом запросе, в списках её нет) |

Строки `messages`:

| `type` | Поля | Что это |
|---|---|---|
| `message` | `side`, `author_name`, `text`, `file?`, `via_api` | сообщение. `side: "operator"` — автор запроса (из вашего чата или из iCORE), `"department"` — отдел. `via_api: true` — пришло от вас через API. `file` — вложение: скачать — `GET …/files/{file.message_id}` |
| `status` | `status`, `status_label`, `note`, `author_name` | смена статуса; `note` — итог или причина отмены |
| `event` | `event`, `label`, `note`, `author_name` | событие: `taken` — принял(а) в работу, `assigned` — назначен ответственный (`note` — кто), `transferred` — передан в другой отдел (`note` — «откуда → куда» и комментарий), `reopened` — возвращён в работу (`note` — почему), `topic` — исправлена причина (`note` — «было → стало») |

### Получить запрос

| Ручка | Ответ |
|---|---|
| `GET /api/cc-requests/requests/{id}` | `{"request": документ с перепиской}` |
| `GET /api/cc-requests/requests/external/{external_id}` | то же — по вашему номеру |

Видны только запросы, созданные вашим ключом; чужой номер — `404 CC_NOT_FOUND`.

### Список запросов

```http
GET /api/cc-requests/requests?status=open&limit=50
X-Api-Key: <ключ>
```

```json
{"items": [документ без messages, …], "next_cursor": "MjAyNi0xMi0xOFQxMDowMDowMHwxMjM0"}
```

Запросы вашего ключа, сначала недавно изменённые. Параметры (все необязательны):

| Параметр | Что это |
|---|---|
| `status` | `open` — открытые, `closed` — решённые и отменённые, или код статуса из справочника |
| `author_external_user_id` | запросы этого вашего пользователя |
| `chat_id` | запросы из этого чата (`chat.id`) |
| `updated_since` | изменённые не раньше этого момента (ISO 8601) |
| `limit` | 1–100, по умолчанию 50 |
| `cursor` | `next_cursor` из прошлого ответа — следующая страница; `null` — страниц больше нет |

### Открытые запросы по водителю или клиенту

```http
GET /api/cc-requests/accounts/driver/70001/requests
X-Api-Key: <ключ>
```

`{"items": [документ без messages, …]}` — открытые запросы отдела по этому аккаунту, и из чата, и
из звонков. Покажите их оператору перед созданием нового: может быть, достаточно дописать в
существующий. У запросов не вашего ключа `external_id`, `chat` и `author.external_user_id` пусты.
Вид аккаунта: `driver`, `client` (или `passenger`).

### Написать в запрос

```http
POST /api/cc-requests/requests/1234/messages
X-Api-Key: <ключ>
Content-Type: application/json

{"author": {"external_user_id": "u-77"}, "external_id": "chat-991-msg-5507",
 "text": "Скрин баланса прикладываю", "files": [{"name": "balance.jpg", "content_base64": "…"}]}
```

- Пишет автор запроса (или другой оператор той же линии, если ему это разрешено в iCORE).
- `text` до 3000 знаков и/или файлы (те же пределы). Файлы — и multipart, как у создания.
- `external_id` — ваш номер сообщения: повтор с ним не пишет сообщение второй раз (`200` и
  `"duplicate": true`).
- Ответ `201`: `{"request": документ с перепиской, "duplicate": false}`.
- В закрытый запрос писать нельзя — `409 CC_REQUEST_CLOSED`: сначала вернуть в работу.

### Вернуть в работу

```http
POST /api/cc-requests/requests/1234/reopen
X-Api-Key: <ключ>
Content-Type: application/json

{"author": {"external_user_id": "u-77"}, "reason": "Баланс снова заморожен"}
```

Только автор и только закрытый запрос (иначе `403 CC_REOPEN_FORBIDDEN`). Запрос возвращается к
прежнему ответственному со статусом `in_work`, без ответственного — в очередь отдела (`new`).
Ответ `200`: `{"request": документ с перепиской}`.

### Скачать вложение

```http
GET /api/cc-requests/requests/1234/files/98231
X-Api-Key: <ключ>
```

Наш файл — переадресация `302` на временную ссылку хранилища (действует 10 минут); файл, который
прислали в Telegram-группу отдела, — сам файл в ответе.

## Обращения из чата (без запроса)

Каждое обращение в чат — и то, что решилось в самом чате, — передаётся в iCORE: с причинами оно
попадает в журнал «Обращения» и в отчёты по причинам вместе со звонками, с подписью «Чат Тез».
Забирать данные у вас iCORE не будет — обращение присылаете вы.

### Передать или обновить обращение

```http
PUT /api/cc-requests/contacts/chat-991
X-Api-Key: <ключ>
Content-Type: application/json
```

```json
{
  "author": {"external_user_id": "u-77"},
  "reasons": [14, 27],
  "account": {"kind": "driver", "id": 70001, "name": "Сериков Ерлан", "phone": "+7 701 555 12 34",
              "city": "Алматы"},
  "comment": "Спросил, когда разморозят баланс",
  "chat": {"id": "991", "title": "Сериков Ерлан — поддержка", "url": "https://tez-admin.tezapp.org/#/chats/991"},
  "started_at": "2026-12-18T09:50:00+05:00",
  "closed_at": "2026-12-18T09:58:00+05:00"
}
```

- `{external_id}` в адресе — ваш номер обращения (например, ID диалога), до 128 знаков. По нему
  обращение и находится: **повтор `PUT` с тем же номером обновляет обращение**, а не заводит второе
  (продолжился чат, добавилась причина, обращение передали другому оператору). Ответ `201` — новое,
  `200` — обновлено; в теле `{"contact": обращение, "created": true|false}`.
- `author.external_user_id` — кто ведёт обращение (пользователь с действующей связью, как у запроса).
  При обновлении можно передать другого — обращение перейдёт к нему.
- `reasons` — 1–5 причин из справочника (`selectable: true`, ветка по аккаунту — как у запроса).
  При обновлении список заменяется целиком.
- `phone` или `account.phone` — обязательно: по номеру iCORE собирает историю обращений человека.
  `account` — как у запроса (`kind: "none"` — без аккаунта, тогда подходят причины любой ветки).
- `comment` — суть обращения, до 4000 знаков; `city` — город, если не из аккаунта.
- `started_at` — когда началось (по умолчанию — время первого `PUT`); `closed_at` — когда закончилось.
  Время в будущем не принимается.

Обращение в ответе:

```json
{"contact": {
  "external_id": "chat-991", "id": 5321, "status": "saved",
  "reasons": [{"id": 14, "title": "Запрос → L2 (ООЗ) → Финансовые запросы → Разморозка баланса"},
              {"id": 27, "title": "Консультация → Баланс"}],
  "account": {"kind": "driver", "id": 70001, "name": "Сериков Ерлан", "url": "https://tez-admin.tezapp.org/#/show-driver?detail=driver%3A70001&view=overview"},
  "phone": "+7 701 555-12-34", "city": "Алматы", "comment": "Спросил, когда разморозят баланс",
  "author": {"operator_id": 30, "name": "Анна Оператор", "external_user_id": "u-77"},
  "chat": {"id": "991", "title": "Сериков Ерлан — поддержка", "url": "https://tez-admin.tezapp.org/#/chats/991"},
  "started_at": "2026-12-18T09:50:00+05:00", "closed_at": "2026-12-18T09:58:00+05:00",
  "requests": [{"id": 1234, "status": "in_work"}]
}, "created": true}
```

`status`: `saved` — в журнале и отчётах, `deleted` — удалено. `requests` — запросы вашего ключа,
привязанные к обращению (`contact_external_id` при создании запроса).

### Прочитать и удалить

| Ручка | Что делает |
|---|---|
| `GET /api/cc-requests/contacts/{external_id}` | `{"contact": обращение}`; нет такого — `404 CC_NOT_FOUND` |
| `DELETE /api/cc-requests/contacts/{external_id}` | обращение заведено по ошибке — уходит из журнала и отчётов (`status: "deleted"`). Запросы по нему остаются. Повторный `PUT` возвращает обращение |

Как связать с запросом: сначала `PUT /contacts/{id}`, потом `POST /requests` с
`"contact_external_id": "<тот же id>"`. Обращение — то, о чём человек писал; запрос — задача отделу,
которая из него выросла.

## События (вебхук)

### Подписка

```http
PUT /api/cc-requests/webhook
X-Api-Key: <ключ>
Content-Type: application/json

{"url": "https://api.tez.example/icore/cc-requests", "secret": "<16–200 знаков ASCII>",
 "events": ["request.status_changed", "request.message"]}
```

- `url` — только `https://`, без логина и пароля в адресе; редиректы не выполняются.
- `secret` — ваш секрет для подписи. Не прислали — iCORE выпустит свой и вернёт **один раз** в
  ответе (`secret`).
- `events` — нужные события; не передали — все.

Ответ:

```json
{"status": "saved",
 "subscription": {"url": "https://api.tez.example/icore/cc-requests",
                  "events": ["request.status_changed", "request.message"], "enabled": true,
                  "created_at": "2026-12-18T15:20:01.528301", "updated_at": "2026-12-18T15:20:01.528301",
                  "last_delivered_at": null, "last_error": null, "last_error_at": null, "failures_in_row": 0},
 "signature": {"header": "X-Partner-Signature", "timestamp_header": "X-Partner-Timestamp",
               "scheme": "sha256=hex(hmac_sha256(secret, timestamp + \".\" + body))",
               "event_header": "X-Partner-Event", "delivery_header": "X-Partner-Delivery"},
 "secret": "<только если секрет выпустил iCORE>"}
```

| Поле `subscription` | Что это |
|---|---|
| `url` | адрес вашего приёмника |
| `events` | на какие события подписка; подписались на все (`events` не передавали) — здесь весь список |
| `enabled` | доставка включена. Выключается, если ключ отозвали или закрыли ему «Запросы КЦ» |
| `created_at`, `updated_at` | когда подписка создана и когда последний раз менялась (`PUT`); время Алматы без пояса |
| `last_delivered_at` | последняя успешная доставка (ваш `2xx`); `null` — ещё не было |
| `last_error`, `last_error_at` | последняя ошибка доставки и её время: `http_500` — ваш код ответа, `transport_error: …` — не достучались (таймаут, TLS, DNS) |
| `failures_in_row` | сбоев подряд; сбрасывается в 0 первой успешной доставкой и новым `PUT` |
| `deliveries` | только в `GET /webhook`: `{ready, done, failed}` — сколько событий ждут доставки, доставлено и не доставлено за 30 попыток |

Строка `GET /webhook/deliveries`: `id`, `event`, `event_id` (= `Idempotency-Key`), `state` (`ready` —
ждёт попытки, `done` — доставлено, `failed` — попытки кончились), `attempts`, `created_at`,
`next_attempt_at`, `delivered_at`, `completed_at`, `last_status` (ваш HTTP-код), `last_error`.

| Ручка | Что делает |
|---|---|
| `GET /api/cc-requests/webhook` | подписка и счётчики доставок (`deliveries: {ready, done, failed}`) |
| `POST /api/cc-requests/webhook/test` | прислать событие `ping` |
| `GET /api/cc-requests/webhook/deliveries?limit=50` | последние доставки: код ответа, ошибка, попытки |
| `DELETE /api/cc-requests/webhook` | снять подписку. Повторный `PUT` меняет адрес и секрет |

После `PUT` в течение минуты приходит `catalog.changed` с текущим справочником.

### Как приходит событие

```http
POST <ваш url>
Content-Type: application/json
X-Partner-Event: request.status_changed
X-Partner-Delivery: 6d6c61be-0356-4d6f-8e8a-f901ccf7aa7e
Idempotency-Key: 6d6c61be-0356-4d6f-8e8a-f901ccf7aa7e
X-Partner-Timestamp: 1797573600
X-Partner-Signature: sha256=…
```

```json
{"event": "request.status_changed", "id": "6d6c61be-0356-4d6f-8e8a-f901ccf7aa7e",
 "created_at": "2026-12-18T05:20:00.412871+00:00",
 "data": {"request": {документ без messages},
          "change": {"status": "resolved", "status_label": "Решён", "closed": true,
                     "resolution": "Баланс разморожен, деньги вернутся в течение суток",
                     "by": {"name": "Исполнитель L2"}, "at": "2026-12-18T10:20:00+05:00"}}}
```

В `data.request` — запрос целиком на момент отправки (без переписки), в остальных полях — что
именно произошло:

| Событие | Когда | Поля `data` кроме `request` |
|---|---|---|
| `request.created` | запрос создан вашим ключом | — |
| `request.assigned` | запрос приняли в работу или сменили ответственного | `change`: `kind` (`taken` — принял сам, `assigned` — назначили), `assignee.name`, `by.name`, `at` |
| `request.status_changed` | сменился статус (в том числе «Требуется информация», «Решён», «Отменён») | `change`: `status`, `status_label`, `closed`, `resolution` (итог или причина отмены), `by.name`, `at` |
| `request.message` | новое сообщение в переписке: ответ отдела или сообщение автора, написанное в iCORE | `message` — строка переписки (как в `messages`) |
| `request.transferred` | запрос передали в другой отдел; он снова «Новый» | `change`: `route` («откуда → куда»), `comment`, `by.name`, `at` |
| `request.reopened` | автор вернул запрос в работу из iCORE | `change`: `reason`, `by.name`, `at` |
| `request.reason_changed` | ООЗ исправил(а) причину запроса | `change`: `note` («было → стало»), `by.name`, `at` |
| `link.confirmed` | связь подтверждена (кодом или в iCORE) | `link` — связь |
| `link.revoked` | связь снял сотрудник или его руководитель в iCORE | `link` — связь |
| `catalog.changed` | изменился справочник | `version`, `catalog` — справочник целиком |
| `ping` | по `POST /webhook/test` | `note`, `events` |

- События приходят только по запросам, созданным вашим ключом.
- То, что вы сделали сами через API (сообщение, возврат в работу, снятие связи), событием не
  возвращается — результат уже в ответе на ваш вызов.
- «Принят в работу» приходит событием `request.assigned` — статус в его `request` уже `in_work`.
- Запрос «Решён» или «Отменён» — `request.status_changed` с `closed: true` и `resolution`.

### Как обрабатывать

1. Проверить подпись и сразу ответить `2xx`; обработку делать после ответа.
2. Каждое событие — один раз: по `id` (он же `Idempotency-Key`) отбрасывать уже обработанные.
3. Снимок `data.request` сохранять, только если его `version` не меньше сохранённого: порядок
   доставки не гарантирован, а повтор старого события не должен вернуть запрос в прошлое.

Подпись: `sha256=hex(HMAC-SHA256(secret, timestamp + "." + body))`, где `body` — байты тела как
есть (до разбора JSON), `timestamp` — значение `X-Partner-Timestamp`. Отбрасывайте события с
меткой времени старше 5 минут.

```python
import hmac, hashlib, time

def verify(secret, timestamp, body: bytes, signature):
    if abs(time.time() - int(timestamp)) > 300:
        return False
    expected = 'sha256=' + hmac.new(secret.encode(), f'{timestamp}.'.encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
```

- **Повторы.** Не-`2xx` и таймаут (3 с на соединение, 10 с на ответ) повторяются через 5, 10, 20,
  40 секунд и т. д. с удвоением до часа, до 30 попыток — около 20 часов; `Retry-After` при
  `429`/`503` уважается.
- **Доставка «как минимум один раз»:** одно событие может прийти дважды.
- Приёмник лежал дольше суток — сверьтесь списком: `GET /requests?updated_since=…`.

## Ошибки

| HTTP | `code` | Что значит |
|---|---|---|
| 400 | `CC_BAD_REQUEST` | тело не JSON-объект; неверный адрес или секрет подписки |
| 400 | `CC_INVALID` | не так поля тела — подробности в `fields` (`text`, `reason_id`, `destination_id`, `type_id`, `fields.<ключ>`, `order_number`, `files`, `account`, `chat`, `email`, `code` …) |
| 400 | `CC_LINK_CODE_WRONG` | код связи неверный; `attempts_left` — сколько попыток осталось |
| 401 | `CC_UNAUTHORIZED` | ключа нет, он неверный или отозван |
| 403 | `CC_FORBIDDEN` | ключ настоящий, но «Запросы КЦ» ему не открыты — напишите нам |
| 403 | `CC_AUTHOR_NOT_LINKED` | у пользователя нет действующей связи с сотрудником iCORE — `POST /links` |
| 403 | `CC_AUTHOR_INACTIVE` | сотрудник, с которым связан пользователь, уволен |
| 403 | `CC_AUTHOR_NOT_ALLOWED` | сотрудник больше не в Тез КЦ или ему нельзя писать в этот запрос |
| 403 | `CC_REOPEN_FORBIDDEN` | вернуть в работу может только автор и только закрытый запрос |
| 404 | `CC_NOT_FOUND` | запроса (или файла) нет среди запросов вашего ключа |
| 404 | `CC_LINK_NOT_FOUND` | связи нет |
| 404 | `CC_EMAIL_NOT_FOUND` | в Тез КЦ нет работающего сотрудника с такой почтой в карточке iCORE — руководитель вносит почту в карточку сотрудника |
| 404 | `CC_NO_SUBSCRIPTION` | подписки нет — `PUT /webhook` |
| 409 | `CC_EMAIL_AMBIGUOUS` | эта почта записана у нескольких сотрудников — напишите нам |
| 409 | `CC_LINK_DECLINED` | сотрудник ответил в iCORE «Это не я» |
| 409 | `CC_REQUEST_CLOSED` | запрос закрыт — сначала вернуть в работу |
| 409 / 502 | `CC_NOT_DELIVERED` | сообщение не ушло в Telegram-группу отдела — повторите позже |
| 409 | `CC_SUBSCRIPTION_DISABLED` | проверочное событие не отправлено: подписка выключена |
| 410 | `CC_LINK_EXPIRED` | код больше не действует (15 минут прошли или его заменил новый) — попросите новый |
| 410 | `CC_LINK_ATTEMPTS` | неверный код 5 раз — попросите новый |
| 413 | `CC_FILE_TOO_LARGE` | файл больше 20 МБ или все вместе больше 30 МБ |
| 429 | `CC_LIMIT` | больше 120 вызовов в минуту — подождать `Retry-After` секунд |
| 429 | `CC_LINK_TOO_MANY` | код для этого пользователя или почты просили 5 раз за час |
| 500 | `CC_FAILED` | внутренняя ошибка — повторить позже |
| 502 / 503 | `CC_STORAGE_UNAVAILABLE` | хранилище файлов или Telegram сейчас не ответили — повторить позже |
| 503 | `CC_NOT_CONFIGURED` | доступ по ключу или раздел на сервере не настроен — напишите нам |
| 503 | `CC_UNAVAILABLE` | сервер сейчас не может проверить ключ — повторить позже |

Каждый вызов ключа iCORE записывает в журнал (что спрошено, ответ, время). Доставки событий
хранятся 7 дней после доставки, недоставленные — 30 дней.

## Чек-лист запуска

1. `GET /ping` → `200`.
2. `GET /catalog` → построить форму: причины с `selectable: true`, отдел и тип из `route`, поля типа.
3. Приёмник событий с проверкой подписи; `PUT /webhook` → сохранить `secret`, если его выпустили мы;
   `POST /webhook/test` → пришёл `ping`.
4. Связать тестового оператора: `POST /links` → код из письма → `POST /links/{id}/confirm` →
   `status: active`.
5. `POST /requests` с `external_id` → `201`; тот же запрос ещё раз → `200`, `duplicate: true`.
   В iCORE запрос виден в «Запросах КЦ» с источником «Чат Тез».
6. Попросить сотрудника L2 принять запрос, поставить «Требуется информация», ответить и закрыть →
   пришли `request.assigned`, `request.status_changed`, `request.message`, `request.status_changed`
   (`closed: true`).
7. `POST /requests/{id}/messages` и `POST /requests/{id}/reopen` от имени автора.

## Изменения

- 18.12.2026 — версия 1.1: тестовый стенд `https://dev.icorehub.kz` и ключ на каждое окружение;
  обращения из чата без запроса (`PUT|GET|DELETE /contacts/{external_id}`) и привязка запроса к
  обращению (`contact_external_id`); в справочнике — весь справочник причин входящих обращений;
  поля объекта подписки; `external_user_id` можно передавать числом.
- 18.12.2026 — версия 1.0.
