import assert from 'node:assert/strict';
import test from 'node:test';
import { mkdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { buildSync } from 'esbuild';

import {
    OPERATORS, EXECUTORS, craftablePages, crmCounters, dayIndex, laravelPages, requestById, requestFeed, ticketFeed,
    ticketFromRequestRow, yaFeed,
} from '../src/components/wiki/trainers/crmFeed.js';
import {
    findTicket, notifications, ownTickets, ticketBadge, ticketListing, ticketNotePatch, ticketStatusPatch,
    ticketTabCounts, unreadCount,
} from '../src/components/wiki/trainers/crmTicketsModel.js';
import { crmWorkReport, crmWorkScore } from '../src/components/wiki/trainers/crmWork.js';
import { createDeskWorld } from '../src/components/wiki/trainers/deskWorld.js';
import { crmAccount, findCrmAccounts } from '../src/components/wiki/trainers/crmModel.js';
import { chainIds, nodeAtPath } from '../src/components/wiki/trainers/crmCatalog.js';
import { prepareCase } from '../src/components/wiki/trainers/caseData.js';

/* Учебная CRM смены (владелец, 30.11.2026): «скопировать точь в точь», по
 * случайному аккаунту звонка «оставлять обращение, заполнять тикеты и т. д.».
 * Здесь — то, на чём это держится:
 *   — фон списков похож на смену и не выдаёт настоящих людей;
 *   — обращение с тикетом рождает тикет, с ним работают по правилам CRM;
 *   — уведомления и счётчики меню считаются из попытки;
 *   — разбор «Работа в CRM» сверяет обращение с аккаунтом звонка.
 */

const loadPages = () => {
    const dir = join(process.cwd(), 'node_modules', '.cache', 'otp-tests');
    mkdirSync(dir, { recursive: true });
    const outfile = join(dir, `trainer-crm-tickets-${process.pid}.mjs`);
    buildSync({
        stdin: {
            contents: [
                "export { requestListing, ownRequestRows, RequestList } from './crmRequests.jsx';",
                "export { TicketList, TicketShow, NotificationsPage } from './crmTickets.jsx';",
                "export { YaList } from './crmYandexAppeals.jsx';",
                "export { makeUi, crmTitle } from './screensCrm.jsx';",
                "export { syncedLabel, parkCars, AccountCard } from './crmDrivers.jsx';",
                "export { nextZoom, zoomKey } from './crmFrame.jsx';",
                "export { operatorInitials } from './crmShell.jsx';",
            ].join('\n'),
            resolveDir: fileURLToPath(new URL('../src/components/wiki/trainers/', import.meta.url)),
            loader: 'jsx',
        },
        bundle: true, format: 'esm', platform: 'node', target: 'node18', outfile,
        packages: 'external', loader: { '.js': 'jsx', '.jsx': 'jsx', '.css': 'empty' },
        logLevel: 'silent',
    });
    return import(pathToFileURL(outfile));
};
const P = await loadPages();

const TODAY = { year: 2026, month: 11, day: 30 };
const voiceCase = (key) => {
    const raw = JSON.parse(readFileSync(new URL(`../voice_trainer/cases/${key}.json`, import.meta.url), 'utf8'));
    return { key: raw.key, version: raw.version, ...raw.public };
};

/* Мир смены: дело payout_angry, ФИО стажёра. */
const deskWorld = () => createDeskWorld({ today: TODAY, caseData: voiceCase('payout_angry'), operator: 'Тестов Стажёр' });

/* Обращение по водителю звонка — как его сохраняет страница «Создать обращение». */
const PHONE_CHANGE = chainIds(nodeAtPath(['Водитель', 'Обычный водитель', 'Запрос', 'Таксопарк', 'Обработка запросов/ООЗ', 'Смена номера']));
const two = (n) => String(n).padStart(2, '0');
/* Время сохранения — минута после начала смены (страница пишет «сейчас»). */
const savedAt = (world) => {
    const at = new Date(world.nowMs + 60000);
    return `${two(at.getDate())}.${two(at.getMonth() + 1)}.${at.getFullYear()} ${two(at.getHours())}:${two(at.getMinutes())}:00`;
};
const savedRequest = (world, overrides = {}) => {
    const person = world.case.contractor;
    const top = crmCounters(world.nowMs);
    return {
        source: 'Звонок', phone: person.phone_pretty, license: person.license, park: world.case.park.name,
        city: world.case.park.city, cats: PHONE_CHANGE, info: { Комментарий: 'Сменил номер, просим обновить реквизиты' },
        id: top.requestId + 1, at: savedAt(world), operator: world.operator, ticketNo: top.ticketId + 1,
        ...overrides,
    };
};

test('фон: номера и «всего» растут с днём и часом, а до дня снимков — меньше', () => {
    const morning = new Date(2026, 10, 30, 9, 0).getTime();
    const noon = new Date(2026, 10, 30, 12, 0).getTime();
    const later = new Date(2026, 11, 7, 9, 0).getTime();
    const before = new Date(2026, 10, 25, 9, 0).getTime();
    assert.ok(crmCounters(noon).requestId > crmCounters(morning).requestId);
    assert.ok(crmCounters(later).ticketTotal > crmCounters(noon).ticketTotal);
    assert.ok(crmCounters(before).requestId < crmCounters(morning).requestId, 'история дела — с номерами больше сегодняшних');
    assert.equal(dayIndex(before), -5);
    const c = crmCounters(new Date(2026, 10, 30, 9, 37).getTime());
    assert.ok(c.requestTotal > 1_790_000 && c.ticketTotal > 540_000 && c.yaTotal > 17_000, 'числа как у рабочей CRM');
});

test('фон: одинаковый при перерисовке, номера уникальны и идут вниз, людей и номеров настоящих нет', () => {
    const now = new Date(2026, 10, 30, 10, 15).getTime();
    assert.deepEqual(requestFeed(now, 2, 10), requestFeed(now, 2, 10));
    const rows = [...requestFeed(now, 1, 10), ...requestFeed(now, 2, 10)];
    assert.equal(new Set(rows.map((r) => r.id)).size, 20);
    rows.forEach((row, index) => { if (index) assert.ok(row.id < rows[index - 1].id); });
    /* Люди фона — только из своих вымышленных списков (их и проверяет разбор
       персональных данных): других имён в строках быть не может. */
    const people = new Set([...OPERATORS, ...EXECUTORS]);
    assert.ok(rows.every((row) => people.has(row.operator)));
    for (const row of [...rows, ...ticketFeed(now, 1, 10).map((t) => ({ phone: t.request.phone }))]) {
        assert.match(row.phone, /^77\d{2}555[2-9]\d{3}$/, 'телефон фона — не учебного диапазона');
    }
    for (const row of yaFeed(now, 1, 25)) {
        assert.ok(OPERATORS.includes(row.author));
        assert.ok(!/\d{10}/.test(row.text), 'в тексте обращения номер');
    }
});

test('пагинация: Craftable — семь номеров вокруг, Laravel — 1…10, «…», две последние', () => {
    assert.deepEqual(craftablePages(1, 179_000), [1, 2, 3, 4, 5, 6, 7]);
    assert.deepEqual(craftablePages(10, 179_000), [7, 8, 9, 10, 11, 12, 13]);
    assert.deepEqual(craftablePages(2, 3), [1, 2, 3]);
    assert.deepEqual(laravelPages(1, 695), [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, null, 694, 695]);
    assert.deepEqual(laravelPages(3, 5), [1, 2, 3, 4, 5]);
});

test('«Обращения»: свои сверху под ФИО стажёра, всего — как в CRM; поиск по номеру — только найденное', () => {
    const world = deskWorld();
    const w = { ...world, crmRequests: [savedRequest(world)] };
    const empty = { source: '', ticket: '', search: '', park: null, city: null, creator: null };
    const first = P.requestListing(w, empty, 1, 10);
    assert.equal(first.rows.length, 10);
    assert.equal(first.rows[0].operator, 'Тестов Стажёр');
    assert.ok(first.rows[0].own);
    assert.equal(first.total, crmCounters(w.nowMs).requestTotal + 1);
    const second = P.requestListing(w, empty, 2, 10);
    assert.ok(second.rows.every((row) => !row.own));
    assert.ok(!second.rows.some((row) => first.rows.some((r) => r.id === row.id)), 'страницы повторяются');

    const found = P.requestListing(w, { ...empty, search: world.case.contractor.phone }, 1, 10);
    assert.ok(found.rows.length >= 2, 'своё обращение и история водителя из его дела');
    assert.ok(found.rows.every((row) => String(row.phone).replace(/\D/g, '').endsWith(world.case.contractor.phone.slice(-7))));
    assert.equal(found.total, found.rows.length);
});

test('тикет рождается обращением: «Новый», в очереди отдела, первым в списке и в уведомлениях', () => {
    const world = deskWorld();
    const before = ticketTabCounts(world);
    const w = { ...world, crmRequests: [savedRequest(world)] };
    const [ticket] = ownTickets(w);
    assert.equal(ticket.status.code, 'new');
    assert.equal(ticket.type.title, 'Смена номера');
    assert.equal(ticket.request.phone, world.case.contractor.phone_pretty);
    assert.deepEqual(ticket.executors, ['Отдел обработки запросов']);
    assert.equal(ticket.notes[0].text, 'Сменил номер, просим обновить реквизиты', 'комментарий обращения — первая запись тикета');
    assert.equal(ticketTabCounts(w).queue, before.queue + 1);
    assert.equal(ticketListing(w).rows[0].id, ticket.id);
    assert.equal(ticketListing(w, { tab: 'queue' }).rows[0].id, ticket.id);
    assert.equal(notifications(w)[0].ticketId, ticket.id);
    assert.equal(unreadCount(w), unreadCount(world) + 1);
    assert.equal(ticketBadge(w), ticketBadge(world) + 1);
    // Присоединённое к открытому тикету обращение нового тикета не рождает.
    assert.equal(ownTickets({ ...world, crmRequests: [savedRequest(world, { linked: 41255, ticketNo: 41255 })] }).length, 0);
});

test('тикет по правилам CRM: взять — без комментария, «Обработан» и «Закрыть» — с комментарием и итогом', () => {
    const world = deskWorld();
    let w = { ...world, crmRequests: [savedRequest(world)] };
    const id = ownTickets(w)[0].id;
    w = { ...w, ...ticketStatusPatch(w, findTicket(w, id), 'in_progress').patch };
    assert.equal(findTicket(w, id).status.code, 'in_progress');
    assert.equal(findTicket(w, id).user.full_name, 'Тестов Стажёр');
    assert.equal(ticketTabCounts(w).mine, 1);
    assert.deepEqual(findTicket(w, id).actions, ['process', 'transfer', 'note']);

    assert.equal(ticketStatusPatch(w, findTicket(w, id), 'waiting_response', { note: '  ' }).error, 'Добавьте комментарий!');
    w = { ...w, ...ticketStatusPatch(w, findTicket(w, id), 'waiting_response', { note: 'Номер обновлён' }).patch };
    assert.equal(ticketTabCounts(w).review, 1);
    assert.equal(ticketListing(w, { tab: 'review' }).rows[0].id, id);

    assert.equal(ticketStatusPatch(w, findTicket(w, id), 'closed', { note: 'Готово' }).error, 'Выберите итог тикета.');
    w = { ...w, ...ticketStatusPatch(w, findTicket(w, id), 'closed', { note: 'Готово', resolution: 'feedback_outcome' }).patch };
    const closed = findTicket(w, id);
    assert.equal(closed.status.title, 'Закрыт');
    assert.equal(closed.operator.full_name, 'Тестов Стажёр');
    assert.equal(closed.resolution, 'feedback_outcome');
    assert.deepEqual(closed.actions, ['restore']);
    assert.ok(closed.solution_time >= 1);
    // Комментарий без смены статуса.
    assert.equal(ticketNotePatch(w, closed, '').error, 'Добавьте комментарий!');
    w = { ...w, ...ticketNotePatch(w, closed, 'Водитель доволен').patch };
    assert.equal(findTicket(w, id).notes.filter((n) => n.kind === 'comment').length, 2);
});

test('чужой тикет фона берут в работу — он запоминается и открывается по номеру, комментарии не задваиваются', () => {
    const world = deskWorld();
    const row = ticketListing(world).rows.find((ticket) => ticket.status.code === 'new');
    let w = { ...world, ...ticketStatusPatch(world, row, 'in_progress').patch };
    w = { ...w, ...ticketNotePatch(w, findTicket(w, row.id), 'Звонила водителю').patch };
    w = { ...w, ...ticketNotePatch(w, findTicket(w, row.id), 'Ещё раз').patch };
    const ticket = findTicket(w, row.id);
    assert.equal(ticket.status.code, 'in_progress');
    assert.equal(ticket.notes.length, 3, 'смена статуса и два комментария');
    assert.equal(ticketTabCounts(w).queue, ticketTabCounts(world).queue - 1);
    assert.equal(ticketListing(w, { tab: 'mine' }).rows[0].id, row.id);
});

test('тикет из строки чужого обращения открывается с её данными', () => {
    const now = new Date(2026, 10, 30, 12, 0).getTime();
    const row = requestFeed(now, 1, 40).find((item) => item.ticket);
    assert.ok(row, 'в фоне нет обращений с тикетом');
    const ticket = ticketFromRequestRow(row, now);
    assert.equal(ticket.id, row.ticket);
    assert.equal(ticket.request_id, row.id);
    assert.equal(ticket.request.phone, row.phone);
    assert.ok(ticket.type.title);
    // И обратно: тикет фона ведёт на то же обращение — номер, телефон, категория сходятся.
    for (const item of ticketFeed(now, 1, 10)) {
        const request = requestById(now, item.request_id);
        assert.equal(request.ticket, item.id);
        assert.equal(request.phone, item.request.phone);
        assert.equal(request.leafId, item.type_id);
    }
    // Номера тикетов фона — ниже своих: своё «следующее» никогда не совпадёт с чужим.
    const top = crmCounters(now).ticketId;
    assert.ok(requestFeed(now, 1, 80).every((r) => !r.ticket || r.ticket <= top));
});

test('страницы рисуются разметкой рабочей CRM: вкладки, колонки, кнопки по статусу', () => {
    const world = deskWorld();
    const w = { ...world, crmRequests: [savedRequest(world)] };
    const ui = P.makeUi({ world: w, browse: () => {}, emit: null, target: null });
    const list = renderToStaticMarkup(React.createElement(P.TicketList, { ui }));
    for (const text of ['Все', 'Мои в работе', 'Очередь отдела', 'Ответ готов', 'Просроченные', 'Номер обращения',
        'ФИО исполнителя', 'Среднее время решения (секунд)', 'Оператор закрывший тикет', 'Взять в работу',
        'Номер В/У, телефон...', 'Время обновления с', 'of total']) {
        assert.ok(list.includes(text), `в «Тикетах» нет «${text}»`);
    }
    const show = renderToStaticMarkup(React.createElement(P.TicketShow, { ui: { ...ui, world: { ...w, ticketOpen: ownTickets(w)[0].id } } }));
    assert.ok(show.includes(`Тикет №${ownTickets(w)[0].id}`));
    assert.ok(show.includes('Сменил номер, просим обновить реквизиты'));
    const nt = renderToStaticMarkup(React.createElement(P.NotificationsPage, { ui }));
    assert.ok(nt.includes('Непрочитанных:') && nt.includes('Новый тикет') && nt.includes('Сегодня'));
    const ya = renderToStaticMarkup(React.createElement(P.YaList, { ui }));
    assert.match(ya, /Всего: 1\d{4}/);
    assert.ok(ya.includes('page-link'), 'нет пагинации');
    assert.equal(P.crmTitle({ ...w, crmView: 'tickets' }), 'Тикеты - ITaxi');
});

test('шапка CRM — ФИО стажёра; учётная запись — номера и парк из аккаунта звонка', () => {
    assert.equal(P.operatorInitials('Хайрихан Шерзад'), 'ХШ');
    assert.equal(P.operatorInitials(''), 'СТ');
    const world = deskWorld();
    const person = {
        ...world.case.contractor, crm_id: 5300123, driver_no: 1150456, synced_minutes_ago: 90,
    };
    const caseData = { ...world.case, contractor: person, park: { ...world.case.park, fleet_name: 'Jana Taxi Алматы' } };
    const account = crmAccount(caseData, 0);
    assert.equal(account.id, 5300123);
    assert.equal(account.driverId, 1150456);
    assert.equal(account.park, 'Jana Taxi Алматы', 'в списке учётных записей — парк Диспетчерской');
    const label = P.syncedLabel({ ...world, nowMs: new Date(2026, 10, 30, 12, 0).getTime() }, account);
    assert.equal(label, '30.11.2026 10:30');
});

test('масштаб CRM — шагами Chrome; Ctrl −/+/0', () => {
    assert.equal(P.nextZoom(0.8, '+'), 0.9);
    assert.equal(P.nextZoom(0.8, '-'), 0.75);
    assert.equal(P.nextZoom(0.8, '0'), 1);
    assert.equal(P.nextZoom(0.5, '-'), 0.5);
    assert.equal(P.zoomKey({ ctrlKey: true, key: '-' }), '-');
    assert.equal(P.zoomKey({ metaKey: true, key: '=' }), '+');
    assert.equal(P.zoomKey({ ctrlKey: true, key: '0' }), '0');
    assert.equal(P.zoomKey({ key: '-' }), null, 'без Ctrl — просто ввод');
});

test('«Работа в CRM»: верное обращение — всё зелёное, чужой номер, парк и ветка — красным', () => {
    const world = deskWorld();
    const person = world.case.contractor;
    const found = {
        ...world,
        drvHistory: [{ search: person.phone, found: true }],
        drvSeen: [person.id],
        crmRequests: [savedRequest(world)],
    };
    const good = crmWorkReport(found);
    const score = crmWorkScore(good);
    assert.equal(score.done, score.total, JSON.stringify(good.filter((item) => item.ok === false)));
    assert.ok(good.some((item) => item.title === 'Тикет' && /Отдел обработки запросов/.test(item.detail)));

    const wrong = crmWorkReport({
        ...found,
        crmRequests: [savedRequest(world, {
            source: 'Whatsapp', license: '', park: 'iTaxi', city: 'Астана', info: {},
            cats: chainIds(nodeAtPath(['Водитель', 'Самозанятый водитель', 'Запрос', 'Таксопарк', 'Обработка запросов/ООЗ', 'Смена номера'])),
        })],
    });
    const bad = wrong.filter((item) => item.ok === false).map((item) => item.title);
    for (const title of ['«Звонок/Чат» — «Звонок»', 'Номер В/У — водителя', 'Таксопарк и город — из карточки водителя',
        'Ветка категорий — по типу сотрудничества', '«Комментарий» заполнен']) {
        assert.ok(bad.includes(title), `не отмечено: ${title}`);
    }

    const nothing = crmWorkReport(world);
    assert.deepEqual(nothing.filter((item) => item.ok === false).map((item) => item.title),
        ['Нашёл водителя в «Учетных записях водителей»', 'Открыл карточку водителя', 'Оформил обращение по звонку']);
    const otherPhone = crmWorkReport({ ...world, crmRequests: [savedRequest(world, { phone: '+7 777 000 00 00' })] });
    assert.match(otherPhone.find((item) => item.title === 'Оформил обращение по звонку').detail, /\+7 777 000 00 00/);
});

test('оценка CRM: пункты с ключами, обращение и запрос в Яндекс уходят серверу так, как заполнены', async () => {
    const { crmWorkPayload } = await import('../src/components/wiki/trainers/crmWork.js');
    const { yaParkFor } = await import('../src/components/wiki/trainers/crmYandex.js');
    const world = deskWorld();
    const person = world.case.contractor;
    const yaPark = yaParkFor(world.case.park.name, world.case.park.city);
    const filled = {
        ...world,
        drvHistory: [{ search: person.phone, found: true }],
        drvSeen: [person.id],
        crmRequests: [savedRequest(world)],
        // Так обращение в Яндекс сохраняет страница (yaAppealFrom): тема — в path.
        yaAppeals: [{ id: 14831, topic: ['Выплаты', 'Не пришли'], path: ['Выплаты', 'Не пришли'], park: yaPark,
            text: 'Водитель не получил выплату', values: { message: 'Водитель не получил выплату', order: '11837902' } }],
    };
    const items = crmWorkReport(filled);
    const keys = items.map((item) => item.key);
    for (const key of ['driver_found', 'card_opened', 'request', 'source', 'license', 'park_city', 'category', 'comment', 'yandex']) {
        assert.ok(keys.includes(key), `у пункта нет ключа ${key}: ${JSON.stringify(keys)}`);
    }
    assert.match(items.find((item) => item.key === 'yandex').detail, /Выплаты › Не пришли/,
        'тема обращения в Яндекс показывалась как «тема не выбрана»');

    const body = crmWorkPayload(items, filled);
    const form = Object.fromEntries(body.form);
    assert.equal(form['Звонок/Чат'], 'Звонок');
    assert.match(form['Категория'], /Смена номера/);
    assert.equal(form['Комментарий'], 'Сменил номер, просим обновить реквизиты');
    assert.deepEqual(body.yandex, {
        topics: 'Выплаты › Не пришли', park: yaPark, text: 'Водитель не получил выплату', fields: [['order', '11837902']],
    });
    assert.ok(body.items.every((item) => item.key), 'ключи пунктов не ушли серверу');
    // Без мира попытки — как прежде: только пункты.
    assert.deepEqual(Object.keys(crmWorkPayload(items)), ['items']);
    // Обращения на водителя звонка нет — формы нет: проверять модели нечего.
    assert.equal(crmWorkPayload(crmWorkReport(world), world).form, undefined);
});

test('история дела голосового тренажёра — номерами CRM на день обращения', () => {
    const prepared = prepareCase(voiceCase('payout_angry'), TODAY);
    const [request] = prepared.crm.history.requests;
    const day = new Date(request.at).getTime();
    assert.equal(request.id, crmCounters(day).requestId);
    assert.ok(request.id < crmCounters(new Date(2026, 10, 30, 9, 0).getTime()).requestId);
    assert.equal(request.auto, undefined);
});

test('поиск учётки находит аккаунт звонка по ИИН из карточки', () => {
    const world = deskWorld();
    const caseData = { ...world.case, contractor: { ...world.case.contractor, iin: '850208347628' } };
    const w = { ...world, case: caseData, crmCases: [caseData, ...world.crmCases.slice(1)] };
    assert.equal(findCrmAccounts(w, '850208347628').length, 1);
    assert.equal(findCrmAccounts(w, '85020834762').length, 0, 'обрывок ИИН не находит');
});

test('дела голосовых водителей говорят словами CRM: «СМЗ», «Свободен», ветка самозанятого', async () => {
    const { categoryBranch, crmOnline } = await import('../src/components/wiki/trainers/crmModel.js');
    const calm = createDeskWorld({ today: TODAY, caseData: voiceCase('cancel_calm'), environment: 'windows' });
    const account = crmAccount(calm.case, 0);
    assert.equal(account.employmentShort, 'СМЗ', 'в списке учётных записей «Нет данных» вместо СМЗ');
    assert.equal(account.online, 'Свободен');
    assert.equal(categoryBranch(calm.case), 'Самозанятый водитель');
    assert.equal(crmOnline('Занят'), 'Занят');
    assert.equal(crmOnline(''), 'Офлайн');
    // Разбор видит, что самозанятому завели обращение по ветке физлица.
    const person = calm.case.contractor;
    const wrongBranch = crmWorkReport({
        ...calm,
        crmRequests: [savedRequest(calm, { phone: person.phone_pretty, license: person.license })],
    });
    assert.ok(wrongBranch.some((item) => item.title === 'Ветка категорий — по типу сотрудничества' && item.ok === false));
});

test('карточка водителя: «Проверить водителя» и «Сменить или отвязать» — окна рабочей CRM, а не заглушки', () => {
    const world = createDeskWorld({ today: TODAY, caseData: voiceCase('payout_angry'), environment: 'windows' });
    const account = crmAccount(world.case, 0);
    const cars = P.parkCars(world.case, account);
    assert.equal(cars[0].isCurrent, true, 'своя машина — первой и «Привязан»');
    assert.equal(cars[0].number, account.car.plate.replace(/\s+/g, ''));
    assert.ok(cars.length >= 2, 'машин парка из дела нет');
    const base = { ...world, crmView: 'account', drvOpenId: account.accountId, drvOpenNumber: account.id };
    const render = (modal) => renderToStaticMarkup(React.createElement(P.AccountCard, {
        ui: P.makeUi({ world: { ...base, drvModal: modal }, browse: () => {}, emit: null, target: null }),
    }));
    const registrations = render('park-registrations');
    assert.ok(registrations.includes('Регистрации водителя в парках'));
    assert.ok(registrations.includes('Других регистраций не найдено: водитель заведён только в этом парке.'));
    const binding = render('car-binding');
    for (const text of ['Привязка автомобиля', 'Сейчас привязан:', 'Отвязать', 'Найти автомобиль в парке — по номеру, VIN или марке',
        'Привязка новой машины заменит текущую.']) {
        assert.ok(binding.includes(text), `в окне привязки нет «${text}»`);
    }
});
