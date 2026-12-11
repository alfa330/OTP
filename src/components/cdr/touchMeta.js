/* Подписи и форматы раздела «Касания».
 *
 * Вынесено из TouchesView отдельным модулем не ради красоты: часть этих правил
 * ОБЯЗАНА совпадать с сервером, и совпадение проверяется тестом
 * (tests/cdr_touch_meta.test.mjs + tests/test_cdr_touches.py). Расхождение между
 * экраном и выгрузкой — самый дорогой сорт расхождения: его замечают уже в
 * переписке с заказчиком, и объяснить его нечем.
 *
 * Конкретно `hms` — двойник `cdr/report.py:hms`. Если один покажет «0:42», а
 * второй «42 с», человек решит, что перед ним разные цифры.
 */

export const TYPE_OUT = 'Исходящий';
export const TYPE_IN = 'Входящий';
export const TYPE_IN_MISSED = 'Входящий (не приняли)';
/* Клиент положил трубку на приветствии — до очереди и оператора звонок не дошёл.
   Строкой в таблице виден, в итоги не входит (cdr/touches.py, cdr/queries.py). */
export const TYPE_IN_BEFORE_QUEUE = 'Входящий (не дошёл до очереди)';
/* Короткий сброс (IC-377): клиент дошёл до очереди и положил трубку, прождав меньше 5 секунд.
   Непринятым не считается и в итоги не входит — как и на «Табло ОП». Такого типа в базе нет:
   сервер называет так строку при чтении (cdr/queries.py: CALL_TYPE_SQL, cdr/touches.py:
   TYPE_IN_SHORT_DROP — тест сверяет строки). */
export const TYPE_IN_SHORT_DROP = 'Входящий (сброс до 5 с)';

export const RESULT_TALK = 'Разговор';
export const RESULT_DROPPED = 'Сброс без разговора';
export const RESULT_NO_ANSWER = 'Не ответил';
export const RESULT_BUSY = 'Занято';
export const RESULT_FAILED = 'Не соединился';
export const RESULT_BEFORE_QUEUE = 'Сброс до очереди';
/* Клиент положил трубку, пока звонил телефон оператора (журнал очередей станции,
   cdr/queue_facts.py). Не «Не ответил»: снять трубку оператор не успевал. */
export const RESULT_CLIENT_HUNG_UP = 'Клиент сбросил';

/* Тон плашки результата. «Сброс без разговора» жёлтый, а не серый: это не
   «не дозвонились», а «дозвонились и бросили», и разница видна руководителю. */
export const RESULT_TONE = {
    [RESULT_TALK]: 'bg-emerald-50 text-emerald-700 ring-emerald-100',
    [RESULT_DROPPED]: 'bg-amber-50 text-amber-700 ring-amber-100',
    [RESULT_NO_ANSWER]: 'bg-slate-100 text-slate-600 ring-slate-200/70',
    [RESULT_BUSY]: 'bg-slate-100 text-slate-600 ring-slate-200/70',
    [RESULT_FAILED]: 'bg-rose-50 text-rose-600 ring-rose-100',
    [RESULT_BEFORE_QUEUE]: 'bg-slate-100 text-slate-500 ring-slate-200/70',
    [RESULT_CLIENT_HUNG_UP]: 'bg-slate-100 text-slate-500 ring-slate-200/70',
};

export const resultTone = (result) => RESULT_TONE[result] || RESULT_TONE[RESULT_NO_ANSWER];

/** Сколько звонил телефон, когда клиент положил трубку: мс → «1,3 с», пусто — звона нет.
 *
 *  С десятыми, в отличие от остальных секунд раздела: у двух третей таких звонков звон
 *  короче секунды, и целые секунды показали бы «0 с». Двойник cdr/report.py:ring_seconds. */
export const ringSeconds = (ms) => {
    if (ms === null || ms === undefined || ms === '') return '';
    const value = Number(ms);
    if (!Number.isFinite(value) || value < 0) return '';
    const tenths = Math.round(value / 100);
    if (tenths === 0) return 'меньше 0,1 с';
    return `${(tenths / 10).toFixed(1).replace('.', ',')} с`;
};

/** Секунды → «7:12» или «1:04:30». Двойник cdr/report.py:hms.
 *
 *  Ноль — прочерк, а не «0:00»: «0:00» читается как «разговор был и длился
 *  ноль секунд», а его не было вовсе. */
export const hms = (seconds) => {
    const total = Math.trunc(Number(seconds) || 0);
    if (total <= 0) return '—';
    const h = Math.floor(total / 3600);
    const m = Math.floor((total % 3600) / 60);
    const s = total % 60;
    const pad = (n) => String(n).padStart(2, '0');
    return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
};

/** Секунды ожидания или приветствия: «26 с», «1:05» от минуты, прочерк — если НЕИЗВЕСТНО.
 *
 *  Отличается от `hms` ровно в одном месте, и оно важное: ноль здесь настоящее значение
 *  («ответили в ту же секунду», «приветствия нет»), а прочерк ставится только тому, чего
 *  станция не сказала. Поэтому null и число различаются, а не сливаются в «—». */
export const seconds = (value) => {
    if (value === null || value === undefined || value === '') return '—';
    const total = Math.trunc(Number(value));
    if (!Number.isFinite(total) || total < 0) return '—';
    if (total < 60) return `${total} с`;
    return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, '0')}`;
};

/** Секунды → часы с одним знаком. Тем же способом, что на листе «Операторы». */
export const hours = (seconds) => Math.round(((Number(seconds) || 0) / 3600) * 10) / 10;

/** Доля в процентах с одним знаком. Ноль знаменателя — ноль, а не NaN. */
export const percent = (part, whole) => (
    whole ? Math.round((1000 * (Number(part) || 0)) / whole) / 10 : 0);

/** Телефон показываем как его набирают, а не как он лежит в базе (десять цифр).
 *  Не десять цифр — отдаём как есть: выдумывать формат для непонятного значения
 *  хуже, чем показать его сырым. */
export const prettyPhone = (value) => {
    const digits = String(value || '').replace(/\D/g, '');
    if (digits.length !== 10) return value || '—';
    return `+7 ${digits.slice(0, 3)} ${digits.slice(3, 6)} ${digits.slice(6, 8)} ${digits.slice(8)}`;
};

/** Подпись под номером линии: парк и очередь, куда пришёл звонок.
 *
 *  Парк сервер выводит по номеру (cdr/lines.py); очередь — та, что у самого звонка.
 *  Они разные у заявки автообзвона: номер «Центра регистрации», а очередь кампании.
 *  Парк без подписи сервер называет «очередь 3016» — тогда не повторяем её дважды. */
export const lineCaption = (park, queue) => {
    const name = String(park || '').trim();
    const line = String(queue || '').split(',').filter(Boolean).join(', ');
    if (!name) return line ? `очередь ${line}` : '';
    if (name.startsWith('очередь ')) return line ? `очередь ${line}` : name;
    return line ? `${name} · ${line}` : name;
};

/** Подпись второй строкой под оператором в таблице: внутренний номер, а у входящего, которого
 *  оператору не предлагали, — почему (сервер, cdr/no_operator.py: «Положил трубку на
 *  приветствии, 9 с», «Некого было звать — свободных операторов не было, ждал 58 с»).
 *
 *  Раньше у непринятого без оператора здесь стояло «номер не определён» — будто не узнали,
 *  чей номер, а станция на самом деле не звонила никому (владелец 09.12.2026: «пропущенные
 *  без получателя»). Со строчной буквы — как остальные подписи ячейки. */
export const operatorNote = (touch) => {
    const reason = String(touch?.no_operator_reason || '').trim();
    if (reason) return reason.charAt(0).toLowerCase() + reason.slice(1);
    if (touch?.call_type === TYPE_IN_BEFORE_QUEUE) return 'оператору не поступал';
    if (touch?.ext) return `вн. ${touch.ext}`;
    return 'номер не определён';
};

/** «Входящий (не дошёл до очереди)» → { base: 'Входящий', note: 'не дошёл до очереди' }.
 *
 *  Уточнение идёт в ячейке второй строкой: одной строкой тип «не дошёл до очереди» был
 *  шириной 244px и один выталкивал таблицу за край раздела. */
export const splitCallType = (value) => {
    const text = String(value || '').trim();
    const matched = text.match(/^(.*?)\s*\((.+)\)$/);
    return matched ? { base: matched[1], note: matched[2] } : { base: text, note: '' };
};

/** В какую CRM робот пропущенных передавал звонок: «Syntony» с переадресации (SALES-4),
 *  иначе «amoCRM» — так и у строк до неё, где сервер CRM не называет. */
export const missedCrmName = (touch) => (touch?.missed_crm === 'syntony' ? 'Syntony' : 'amoCRM');

/** Метка робота пропущенных (задача #291, SALES-4) под результатом звонка — или null.
 *
 *  Сервер отдаёт у касания `amo_state` и `missed_crm` (cdr/queries.py:_missed_view):
 *    sent     — сделка на перезвон в amoCRM есть: заведена по этому звонку или раньше по
 *               тому же клиенту (перезвонил и снова не дозвонился) — метка-ссылка на неё;
 *               в Syntony — передан: Syntony заводит новую заявку (ответственного у формы нет —
 *               общая очередь «Продажи → Новая заявка») или, если у номера уже есть открытая,
 *               дописывает текст в неё комментарием; тег «Пропущенный входящий» форма ставит в
 *               обоих случаях (ответ Syntony 26.11.2026). Что именно случилось, она не сообщает,
 *               номера заявки не отдаёт — поэтому метка без ссылки и подсказка не обещает
 *               «заявку»;
 *    error    — передать не вышло: метка видна, чтобы клиенту перезвонили руками;
 *    answered — клиент дозвонился, передавать было нечего: метки НЕТ, причина уходит
 *               в подсказку плашки результата (amoAnsweredNote) — шум на каждой строке
 *               «не передан» не нужен никому;
 *    ''       — робот звонок не разбирал: не пропущенный или ещё идёт минута ожидания. */
export const amoMark = (touch) => {
    const state = touch?.amo_state || '';
    const crm = missedCrmName(touch);
    if (state === 'sent' && crm === 'Syntony') {
        const lead = 'Передан в Syntony с тегом «Пропущенный входящий» — новой заявкой в очередь '
            + '«Продажи → Новая заявка» или комментарием в открытую заявку этого номера';
        return {
            kind: 'sent',
            label: 'в Syntony',
            href: '',
            title: touch.amo_note ? `${lead}. ${touch.amo_note}` : lead,
        };
    }
    if (state === 'sent' && touch.amo_url) {
        const lead = touch.amo_lead_id ? `Сделка ${touch.amo_lead_id} в amoCRM` : 'Сделка в amoCRM';
        return {
            kind: 'sent',
            label: 'в amoCRM',
            href: touch.amo_url,
            title: touch.amo_note ? `${lead}. ${touch.amo_note}` : lead,
        };
    }
    if (state === 'error') {
        return {
            kind: 'error',
            label: `не передан в ${crm}`,
            href: '',
            title: touch.amo_note || (crm === 'Syntony'
                ? 'Syntony не приняла заявку — перезвоните клиенту вручную'
                : 'amoCRM не приняла сделку — перезвоните клиенту вручную'),
        };
    }
    return null;
};

/** Почему пропущенный звонок НЕ ушёл в CRM — для подсказки плашки результата. */
export const amoAnsweredNote = (touch) => (
    touch?.amo_state === 'answered' && touch.amo_note
        ? `В ${missedCrmName(touch)} не передан: ${touch.amo_note.charAt(0).toLowerCase()}${touch.amo_note.slice(1)}`
        : '');

/** Подпись под «Входящих»: сколько не приняли, сколько сбросили до 5 с (IC-377: это не
 *  «не приняли», но на перезвон робот передаёт и их) и сколько ушло на перезвон в CRM.
 *  В периоде, захватившем переезд в Syntony (SALES-4), бывают обе CRM — тогда обе. */
export const missedHint = (summary) => {
    const parts = [`не приняли ${(summary?.incoming_missed || 0).toLocaleString('ru-RU')}`];
    if (summary?.short_drops) {
        parts.push(`до 5 с сбросили ${summary.short_drops.toLocaleString('ru-RU')}`);
    }
    if (summary?.syntony_transferred) {
        parts.push(`в Syntony ${summary.syntony_transferred.toLocaleString('ru-RU')}`);
    }
    if (summary?.amo_transferred) {
        parts.push(`в amoCRM ${summary.amo_transferred.toLocaleString('ru-RU')}`);
    }
    return parts.join(' · ');
};

/** Показывать ли фильтр «Только переданные в CRM» — только там, где он может что-то найти:
 *  робот включён или переданные за период уже есть, в какой бы CRM они ни были (amoCRM до
 *  переадресации в Syntony, Syntony после). Иначе это обещание пустой таблицы. */
export const missedFilterShown = (meta, summary, filters) => Boolean(
    meta?.missed_amo?.enabled || summary?.amo_transferred || summary?.syntony_transferred
    || filters?.amoOnly);

/** «2026-08-24 09:00:00» → «09:00:00». */
export const shortTime = (value) => (value ? String(value).slice(11, 19) : '—');

/** «2026-08-24» → «24.08». Год в таблице не нужен: он есть в шапке периода. */
export const shortDay = (value) => {
    const parts = String(value || '').slice(0, 10).split('-');
    return parts.length === 3 && parts[0] ? `${parts[2]}.${parts[1]}` : '—';
};

/** Сколько молчит мост: «12 мин» / «3 ч» / «2 сут».
 *
 *  Точное число минут на третьи сутки молчания ничего не сообщает — важен
 *  порядок величины, а не цифра. */
export const silence = (minutes) => {
    const value = Math.max(0, Math.trunc(Number(minutes) || 0));
    if (value < 60) return `${value} мин`;
    if (value < 60 * 24) return `${Math.floor(value / 60)} ч`;
    return `${Math.floor(value / 1440)} сут`;
};

/** «2026-08-24» → «24.08.2026». С годом — для имени файла. */
export const fullDay = (value) => {
    const parts = String(value || '').slice(0, 10).split('-');
    return parts.length === 3 && parts[0] ? `${parts[2]}.${parts[1]}.${parts[0]}` : '';
};

/** Имя файла выгрузки. Собирает ФРОНТ, а не сервер: Content-Disposition через
 *  CORS до нас не доходит (фронт живёт на другом origin).
 *
 *  С ГОДОМ, в отличие от подписей в таблице: файл живёт в «Загрузках» месяцами и
 *  сравнивается с прошлогодним, а «Касания 01.08—31.08.xlsx» от такого же файла
 *  за прошлый год не отличить. Совпадает с серверным report_filename. */
export const exportFileName = (from, to) => (
    from === to ? `Касания ${fullDay(from)}.xlsx`
        : `Касания ${fullDay(from)} — ${fullDay(to)}.xlsx`);

/** Имя файла «Отчёта по входу» — по тому же правилу; совпадает с серверным
 *  cdr/inbound_report.py:report_filename. */
export const inboundReportFileName = (from, to) => (
    from === to ? `Отчёт по входу ${fullDay(from)}.xlsx`
        : `Отчёт по входу ${fullDay(from)} — ${fullDay(to)}.xlsx`);

/* Отчёты раздела — окно за кнопкой «Отчёты». У каждого описание: по названию
 * «Отчёт по входу» не понять, что в нём считается и чем он отличается от
 * построчной выгрузки. `filtered` — действуют ли на отчёт фильтры раздела:
 * «Касания» выгружают то, что на экране, а «Отчёт по входу» — срез линии целиком
 * (суженный по оператору или результату он считал бы AR и SL по обрывку). */
export const REPORTS = [
    {
        key: 'touches',
        title: 'Касания',
        text: 'Все звонки периода построчно, с учётом фильтров раздела: кто звонил, чем '
            + 'закончилось, сколько говорили и ждали, линия и запись. Отдельными листами — '
            + 'операторы, дни и сводка.',
        path: '/export',
        filtered: true,
        fileName: exportFileName,
    },
    {
        key: 'inbound',
        title: 'Отчёт по входу',
        text: 'Входящая линия по дням и очередям: план и факт звонков, принято, потеряно, AR, '
            + 'сбросы на ожидании до и от 5 секунд, AHT и SL за 20 секунд; за день — ОСС, факт часов и CR% '
            + '(смены «Основы» по графику против времени на линии). Считаются звонки клиентов, '
            + 'дошедшие до очереди, — без автообзвона и без сбросов до 5 секунд. План часов '
            + 'вписывается в файл вручную.',
        path: '/reports/inbound',
        filtered: false,
        fileName: inboundReportFileName,
    },
];

/** Что сказать под отчётом и можно ли его скачать — только когда есть что сказать:
 *  подпись под каждым отчётом всегда была бы шумом.
 *    total         сколько касаний под фильтрами раздела сейчас
 *    filtersCount  сколько фильтров включено */
export const reportState = (report, { total = 0, filtersCount = 0 } = {}) => {
    if (report.filtered) {
        return total > 0 ? { disabled: false, note: '' }
            : { disabled: true, note: 'За этот период под фильтры ничего не попало.' };
    }
    return { disabled: false, note: filtersCount ? 'Фильтры раздела на этот отчёт не действуют.' : '' };
};

/** Параметры запроса отчёта: отчёту с фильтрами — весь запрос раздела без страницы,
 *  остальным — только период. */
export const reportParams = (report, query) => {
    const { page: _page, page_size: _size, ...rest } = query || {};
    return report.filtered ? rest : { date_from: rest.date_from, date_to: rest.date_to };
};
