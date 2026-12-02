/* «Работа в CRM» — разбор того, что стажёр сделал в учебной CRM за звонок.
 *
 * Владелец, 30.11.2026: по случайному аккаунту звонка «обучающийся будет
 * оставлять обращение, заполнять тикеты и т. д.». Разговор разбирает ИИ по
 * стенограмме, а CRM — этот модуль, без ИИ и без денег: здесь только ФАКТЫ,
 * которые сверяются с аккаунтом водителя один к одному.
 *   — нашёл ли водителя в «Учетных записях» (поиск, который его находит);
 *   — открыл ли его карточку;
 *   — оформил ли обращение на ЭТОГО водителя: источник «Звонок», его номер,
 *     его В/У, его парк и город, ветка категорий по типу сотрудничества
 *     (физлицо — «Обычный водитель», самозанятый — «Самозанятый водитель»),
 *     заполнен ли «Комментарий», ушёл ли тикет;
 *   — что сделано с тикетами и написано ли в поддержку Яндекса.
 * Какая категория «правильная» для жалобы водителя — вопрос регламента, а
 * не факта: её разбор показывает, но не оценивает.
 *
 * Чистый модуль без React — его гоняют тесты обычным node.
 */

import { resolveChain } from './crmCatalog.js';
import { categoryBranch, crmFormFields, digits, findCrmAccounts, normalizePhone } from './crmModel.js';
import { formComment } from './crmChecks.js';
import { yaParkFor } from './crmYandex.js';
import { ownTickets } from './crmTicketsModel.js';

const flat = (value) => String(value || '').replace(/\s+/g, '').toUpperCase();

/* Тема сохранённого обращения в Яндекс — в path (yaAppealFrom); topics — у формы. */
const appealTopics = (appeal) => (appeal?.path || appeal?.topics || []).join(' › ');

/* Последнее обращение на водителя звонка (по номеру). */
const heroRequest = (world) => {
    const heroPhone = normalizePhone(world?.case?.contractor?.phone);
    const requests = (world?.crmRequests || []).filter((request) => normalizePhone(request.phone) === heroPhone);
    return requests.length ? requests[requests.length - 1] : null;
};

/**
 * Пункты разбора: [{ title, ok, detail }]. ok: true — сделано верно, false —
 * ошибка или не сделано, null — сведения без оценки.
 */
export const crmWorkReport = (world) => {
    const hero = world?.case || {};
    const person = hero.contractor || {};
    const park = hero.park || {};
    const items = [];
    const heroId = person.id;
    const heroPhone = normalizePhone(person.phone);

    /* 1. Нашёл ли водителя: хоть один поиск в «Учетных записях водителей»
          находит именно его. */
    const searches = world?.drvHistory || [];
    const hit = searches.find((item) => findCrmAccounts(world, item.search).some((acc) => acc.accountId === heroId));
    items.push(hit
        ? { key: 'driver_found', title: 'Нашёл водителя в «Учетных записях водителей»', ok: true, detail: `поиск «${hit.search}»` }
        : {
            key: 'driver_found',
            title: 'Нашёл водителя в «Учетных записях водителей»',
            ok: false,
            detail: searches.length
                ? `искали «${searches.map((item) => item.search).slice(0, 3).join('», «')}» — водитель звонка так не находится`
                : `поиска не было; номер звонка — ${person.phone_pretty || person.phone || '—'}`,
        });

    /* 2. Открыл ли его карточку. */
    const seen = (world?.drvSeen || []).includes(heroId) || world?.drvOpenId === heroId;
    items.push({ key: 'card_opened', title: 'Открыл карточку водителя', ok: seen, detail: seen ? '' : 'кнопка «Подробнее» в строке учётной записи' });

    /* 3. Обращение на этого водителя. */
    const requests = (world?.crmRequests || []).filter((request) => normalizePhone(request.phone) === heroPhone);
    const others = (world?.crmRequests || []).filter((request) => normalizePhone(request.phone) !== heroPhone);
    if (!requests.length) {
        items.push({
            key: 'request',
            title: 'Оформил обращение по звонку',
            ok: false,
            detail: others.length
                ? `обращение сохранено с номером ${others[others.length - 1].phone || '—'}, а звонил ${person.phone_pretty || person.phone}`
                : 'обращение не сохранено: «Тикетная система» → «Обращения» → «Создать обращение»',
        });
    } else {
        const request = requests[requests.length - 1];
        const path = resolveChain(request.cats || []);
        const leaf = path[path.length - 1] || null;
        items.push({
            key: 'request',
            title: 'Оформил обращение по звонку',
            ok: true,
            detail: `№${request.id}${requests.length > 1 ? ` (всего по водителю: ${requests.length})` : ''}`,
        });
        items.push(request.source === 'Звонок'
            ? { key: 'source', title: '«Звонок/Чат» — «Звонок»', ok: true, detail: '' }
            : { key: 'source', title: '«Звонок/Чат» — «Звонок»', ok: false, detail: `стоит «${request.source || '—'}», а водитель позвонил` });
        const license = flat(request.license);
        items.push(license && license === flat(person.license)
            ? { key: 'license', title: 'Номер В/У — водителя', ok: true, detail: person.license }
            : {
                key: 'license',
                title: 'Номер В/У — водителя',
                ok: false,
                detail: license ? `«${request.license}», а у водителя ${person.license}` : `не заполнен; в карточке — ${person.license}`,
            });
        const parkOk = request.park === park.name;
        const cityOk = request.city === park.city;
        items.push({
            key: 'park_city',
            title: 'Таксопарк и город — из карточки водителя',
            ok: parkOk && cityOk,
            detail: parkOk && cityOk ? `${park.name}, ${park.city}`
                : `в обращении «${request.park || '—'}, ${request.city || '—'}», а водитель — ${park.name}, ${park.city}`,
        });
        const branch = categoryBranch(hero);
        items.push(!leaf
            ? { key: 'category', title: 'Категория', ok: false, detail: 'конечная категория не выбрана' }
            : path[1]?.title && path[0]?.title === 'Водитель' && path[1].title !== branch
                ? {
                    key: 'category',
                    title: 'Ветка категорий — по типу сотрудничества',
                    ok: false,
                    detail: `выбрана «${path[1].title}», а водитель — ${branch === 'Самозанятый водитель' ? 'самозанятый (СМЗ)' : 'физлицо'}: «${branch}»`,
                }
                : { key: 'category', title: 'Категория', ok: null, detail: path.map((node) => node.title).join(' › ') });
        if (leaf && (leaf.fields || []).some((field) => (Array.isArray(field) ? field[0] : field?.title) === 'Комментарий')) {
            const comment = formComment(request);
            items.push({ key: 'comment', title: '«Комментарий» заполнен', ok: Boolean(comment), detail: comment ? `«${comment.slice(0, 80)}${comment.length > 80 ? '…' : ''}»` : 'поле пустое — отдел не узнает, что случилось' });
        }
        if (leaf?.ticket) {
            items.push(request.ticketNo
                ? { key: 'ticket', title: 'Тикет', ok: null, detail: `№${request.ticketNo}${request.linked ? ' (присоединён к открытому)' : ''} → ${(leaf.executors || []).join(', ') || 'отдел категории'}` }
                : { key: 'ticket', title: 'Тикет', ok: null, detail: 'категория формирует тикет, но он не сформирован' });
        }
    }

    /* 4. Тикеты, которые стажёр вёл сам. */
    const states = world?.ticketState || {};
    const handled = Object.keys(states).length;
    if (handled) {
        const own = ownTickets(world).filter((ticket) => states[ticket.id]);
        items.push({
            key: 'tickets',
            title: 'Работа с тикетами',
            ok: null,
            detail: `изменено тикетов: ${handled}${own.length ? `, из них своих: ${own.map((t) => `№${t.id} — ${t.status.title}`).join(', ')}` : ''}`,
        });
    }

    /* 5. Обращение в поддержку Яндекса. */
    const appeals = world?.yaAppeals || [];
    if (appeals.length) {
        const expected = yaParkFor(park.name, park.city);
        const appeal = appeals[appeals.length - 1];
        items.push(appeal.park === expected || !expected
            ? { key: 'yandex', title: 'Обращение в Яндекс', ok: null, detail: `${appealTopics(appeal) || 'тема не выбрана'} · ${appeal.park}` }
            : { key: 'yandex', title: 'Обращение в Яндекс — от парка водителя', ok: false, detail: `отправлено от «${appeal.park}», а водитель в «${expected}»` });
    }
    return items;
};

/** Сколько пунктов с оценкой выполнено: «5 из 7». */
export const crmWorkScore = (items) => {
    const rated = (items || []).filter((item) => item.ok !== null && item.ok !== undefined);
    return { done: rated.filter((item) => item.ok).length, total: rated.length };
};

/**
 * Тело POST /api/trainer/sessions/<id>/crm — те же пункты, что видел стажёр:
 * окно разбора закроется, а тренеру результат нужен потом, в «Журнале».
 * Счёт сервер пересчитывает сам.
 *
 * С миром попытки (world) — ещё и само обращение, как его заполнил стажёр, и
 * последний запрос в Яндекс: по ним сервер проверяет моделью то, что фактом не
 * проверить, — категорию, комментарий и текст запроса (оценка CRM, 02.12.2026).
 */
export const crmWorkPayload = (items, world = null) => {
    const body = {
        items: (items || []).map((item) => ({
            ...(item.key ? { key: item.key } : {}),
            title: item.title,
            ok: typeof item.ok === 'boolean' ? item.ok : null,
            detail: item.detail || '',
        })),
    };
    const request = world ? heroRequest(world) : null;
    if (request) body.form = crmFormFields(request).map(([label, value]) => [String(label), String(value)]);
    const appeal = (world?.yaAppeals || []).slice(-1)[0];
    if (appeal) {
        body.yandex = {
            topics: appealTopics(appeal),
            park: appeal.park || '',
            text: appeal.text || '',
            fields: Object.entries(appeal.values || {})
                .filter(([name, value]) => name !== 'message' && value)
                .map(([name, value]) => [name, String(value)]),
        };
    }
    return body;
};

export { digits };
