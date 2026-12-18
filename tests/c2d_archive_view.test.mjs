import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
    buildThread, chatPhotos, chatTitle, dayLabel, durationLabel, formatPhone, initials, listDate,
    periodPresets, plural, timeLabel,
} from '../src/components/wazzup/c2dArchive.js';

/**
 * «Чаты ОП» → «Архив Chat2Desk» (C2dArchiveView.jsx): подписи списка и ленты. Время с
 * сервера уже местное, без пояса, — его режут, а не переводят: иначе браузер в другом
 * поясе сдвинул бы переписку.
 */

test('время и даты — как пришли, без перевода поясов', () => {
    assert.equal(timeLabel('2026-11-17T00:03:00'), '00:03');
    assert.equal(listDate('2026-11-17T14:05:09'), '17 нояб. 14:05');
    assert.equal(dayLabel('2026-09-01T08:00:00'), '1 сентября 2026');
    assert.equal(timeLabel(null), '');
});

test('телефон, имя и инициалы', () => {
    assert.equal(formatPhone('77005551234'), '77005551234');          // без пробелов, как в Chat2Desk
    assert.equal(formatPhone('+90 555 000-11-22'), '905550001122');
    assert.equal(chatTitle({ driver_name: '', phone: '77011234567' }), '77011234567');
    assert.equal(chatTitle({}), 'Водитель без имени');
    assert.equal(initials('Айгерим Тестова'), 'АТ');
    assert.equal(initials('+7 701'), '');
});

test('длительность первого ответа', () => {
    assert.equal(durationLabel(47), '47 с');
    assert.equal(durationLabel(827), '13 мин 47 с');
    assert.equal(durationLabel(7500), '2 ч 05 мин');
    assert.equal(durationLabel(null), '');
});

test('лента: день, имя оператора над первым ответом подряд, служебное не сбивает', () => {
    const items = buildThread([
        { id: 1, at: '2026-11-16T23:58:00', kind: 'from_client', text: 'Здравствуйте', files: [] },
        { id: 2, at: '2026-11-16T23:59:00', kind: 'to_client', who: 'Динара', text: 'Слушаю', files: [] },
        { id: 3, at: '2026-11-17T00:00:00', kind: 'to_client', who: 'Динара', text: 'Пришлите фото', files: [] },
        { id: 4, at: '2026-11-17T00:00:05', kind: 'autoreply', text: 'Оператор ответит', files: [] },
        { id: 5, at: '2026-11-17T00:01:00', kind: 'to_client', who: 'Динара', text: 'Спасибо', files: [] },
        { id: 6, at: '2026-11-17T00:02:00', kind: 'comment', who: 'Динара', text: 'проверить', files: [] },
    ]);
    assert.deepEqual(items.map((item) => item.type === 'day' ? item.label : `${item.message.id}${item.showAuthor ? '*' : ''}${item.service ? 's' : ''}`),
        ['16 ноября 2026', '1', '2*', '17 ноября 2026', '3*', '4s', '5', '6*']);
});

test('фото чата по порядку — для листания', () => {
    const photos = chatPhotos([
        { id: 1, files: [{ kind: 'photo', url: 'a' }, { kind: 'audio', url: 'b' }] },
        { id: 2, files: [{ kind: 'photo', url: null }, { kind: 'photo', url: 'c' }] },
    ]);
    assert.deepEqual(photos.map((photo) => photo.url), ['a', 'c']);
});

test('пресеты периода — весь архив и месяцы в его границах', () => {
    const presets = periodPresets('2026-09-01', '2026-11-30');
    assert.deepEqual(presets.map((preset) => preset.label), ['Всё', 'Сентябрь', 'Октябрь', 'Ноябрь']);
    assert.deepEqual(presets[0].range(), { from: '', to: '' });
    assert.deepEqual(presets[3].range(), { from: '2026-11-01', to: '2026-11-30' });
    assert.deepEqual(periodPresets('2026-09-15', '2026-09-20')[1].range(), { from: '2026-09-15', to: '2026-09-20' });
    assert.equal(periodPresets(null, null).length, 1);
});

test('склонение счётчиков', () => {
    assert.equal(plural(1, 'чат', 'чата', 'чатов'), '1 чат');
    assert.equal(plural(3, 'чат', 'чата', 'чатов'), '3 чата');
    assert.equal(plural(12, 'чат', 'чата', 'чатов'), '12 чатов');
    assert.equal(plural(122279, 'чат', 'чата', 'чатов').replace(/\s/g, ' '), '122 279 чатов');
});

test('архив встроен в «Чаты ОП» третьим источником и закрыт верификатору и окну CRM', () => {
    const view = readFileSync(new URL('../src/components/wazzup/WazzupChatsView.jsx', import.meta.url), 'utf8');
    // У раздела со своим аккаунтом («Чаты Тез», 18.12.2026) архива Chat2Desk нет.
    assert.match(view, /const archiveAllowed = !operator && !embed && !scoped && canReadC2dArchive\(user\);/);
    assert.match(view, /data-testid="c2d-archive-switch"/);
    assert.match(view, /<C2dArchiveView apiBaseUrl=\{apiBaseUrl\} headers=\{headers\} \/>/);
    const archive = readFileSync(new URL('../src/components/wazzup/C2dArchiveView.jsx', import.meta.url), 'utf8');
    assert.match(archive, /\/api\/c2d_archive/);
});

test('имя-эмодзи или точка — заголовком номер', () => {
    assert.equal(chatTitle({ driver_name: '😎', phone: '77005559876' }), '77005559876');
    assert.equal(chatTitle({ driver_name: '.', phone: '' }), '.');
    assert.equal(chatTitle({ driver_name: 'Асет 2', phone: '77005559876' }), 'Асет 2');
});

test('список: смена фильтра сбрасывает курсор и счётчик, запоздавшие ответы отброшены', async () => {
    const { LIST_INITIAL, listReducer, wantsMore } = await import('../src/components/wazzup/c2dArchive.js');
    let state = listReducer(LIST_INITIAL, { type: 'reset', request: 1 });
    state = listReducer(state, { type: 'page', request: 1, items: [{ id: 1 }, { id: 2 }], next: 'c1', total: 120 });
    assert.equal(wantsMore(state), true);
    // Человек вводит запрос — новый список с нуля: ни старого курсора, ни «Найдено N».
    state = listReducer(state, { type: 'reset', request: 2 });
    assert.deepEqual([state.items, state.next, state.total], [null, null, null]);
    assert.equal(wantsMore(state), false);
    // Ответ первого запроса пришёл поздно — не дописывается.
    assert.equal(listReducer(state, { type: 'page', request: 1, items: [{ id: 9 }], next: 'x', total: 5 }), state);
    state = listReducer(state, { type: 'page', request: 2, items: [{ id: 3 }], next: 'c3', total: 41 });
    state = listReducer(state, { type: 'moreStart', request: 2 });
    // Страница со старым курсором — мимо; страница по текущему — дописывается без повторов.
    assert.equal(listReducer(state, { type: 'more', request: 2, cursor: 'c1', items: [{ id: 4 }], next: null }), state);
    state = listReducer(state, { type: 'more', request: 2, cursor: 'c3', items: [{ id: 3 }, { id: 4 }], next: null });
    assert.deepEqual(state.items.map((item) => item.id), [3, 4]);
    assert.equal(state.more, 'idle');
    assert.equal(wantsMore(state), false);
});

test('список: упавшая подгрузка не повторяется сама, «Повторить» её возобновляет', async () => {
    const { LIST_INITIAL, listReducer, wantsMore } = await import('../src/components/wazzup/c2dArchive.js');
    let state = listReducer(LIST_INITIAL, { type: 'reset', request: 7 });
    state = listReducer(state, { type: 'page', request: 7, items: [{ id: 1 }], next: 'c1', total: 80 });
    state = listReducer(state, { type: 'moreStart', request: 7 });
    assert.equal(listReducer(state, { type: 'moreStart', request: 7 }), state);   // уже грузится
    state = listReducer(state, { type: 'moreError', request: 7 });
    assert.equal(state.more, 'error');
    assert.equal(wantsMore(state), false);                                        // метки нет — цикла нет
    state = listReducer(state, { type: 'moreStart', request: 7 });               // «Повторить»
    assert.equal(state.more, 'loading');
    state = listReducer(state, { type: 'pageError', request: 7, error: 'Список не загрузился' });
    assert.deepEqual([state.items, state.error], [[], 'Список не загрузился']);
});

test('диалог как в Chat2Desk: день, «Обращение начато», реплики, «Обращение завершено»', async () => {
    const { buildDialogThread } = await import('../src/components/wazzup/c2dArchive.js');
    const requests = [
        { chat_id: 10, started_at: '2026-09-02T08:59:00', ended_at: '2026-09-02T09:01:00' },
        { chat_id: 20, started_at: '2026-10-05T09:00:00', ended_at: '2026-10-05T09:00:00' },
    ];
    const messages = [
        { id: 1, chat_id: 10, at: '2026-09-02T09:00:00', direction: 'in' },
        { id: 2, chat_id: 10, at: '2026-09-02T09:01:00', direction: 'out' },
        { id: 4, chat_id: 30, at: '2026-09-20T08:00:00', direction: 'system' },   // отметка без обращения
        { id: 3, chat_id: 20, at: '2026-10-05T09:00:00', direction: 'in' },
    ];
    const items = buildDialogThread(messages, requests);
    assert.deepEqual(items.map((item) => (item.type === 'message' ? `m${item.message.id}` : item.type === 'day' ? item.label
        : `${item.type}${item.request.chat_id}`)),
    ['2 сентября 2026', 'start10', 'm1', 'm2', 'end10', '20 сентября 2026', 'm4', '5 октября 2026', 'start20', 'm3', 'end20']);
    assert.equal(new Set(items.map((item) => item.key)).size, items.length);
});

test('строка списка, мессенджер, подписи и значок файла', async () => {
    const { authorNote, fileBadge, listStamp, messengerOf } = await import('../src/components/wazzup/c2dArchive.js');
    assert.equal(listStamp('2026-11-17T18:01:44'), '17.11.26 18:01');
    assert.deepEqual(['wa_dialog', 'whatsapp', 'wa_gupshup', 'tg_user', 'widget', ''].map(messengerOf),
        ['whatsapp', 'whatsapp', 'whatsapp', 'telegram', 'other', null]);
    assert.equal(authorNote({ kind: 'to_client', direction: 'out', who: 'Айгерим' }), 'Айгерим');
    assert.equal(authorNote({ kind: 'comment', direction: 'out', who: 'Айгерим' }), 'Комментарий · Айгерим');
    assert.equal(authorNote({ kind: 'autoreply', direction: 'out' }), 'Автоответ');
    assert.equal(authorNote({ kind: 'survey', direction: 'out' }), 'Опрос оценки');
    assert.equal(authorNote({ kind: 'survey', direction: 'in' }), '');
    assert.equal(authorNote({ kind: 'from_client', direction: 'in', who: null }), '');
    assert.equal(fileBadge('665107231.jpg'), 'JPG');
    assert.equal(fileBadge('отчёт.docx'), 'DOCX');
    assert.equal(fileBadge('без_расширения'), 'FILE');
});

test('иконки таксопарков: каналы Chat2Desk находят свой парк в «Вики»', async () => {
    const { matchChannelPark } = await import('../src/components/wazzup/chatChannelParks.js');
    // Названия парков «Вики» → «Таксопарки» на проде (01.12.2026) и каналов Chat2Desk архива.
    const parks = ['2dongelek', 'Global', 'Hokage (Wolt)', 'Jana такси', 'Qazaq', 'Salam такси', 'Taxi24', 'iPartner',
        'iTaxi', 'iTaxi VIP', 'Аманат', 'Бизнес Партнер', 'Департамент', 'Ноль такси', 'Стабильный', 'Тенге Такси', 'Халык',
        'Центр Регистраций (Регионы)', 'Честный'].map((name, id) => ({ id, name, status: 'active' }));
    const found = (name) => matchChannelPark({ name }, parks)?.name || null;
    assert.deepEqual(['Техподдержка iTaxi', 'Бизнес Партнер', 'Честный', 'iPartner', 'Халык', 'Такси24(Нуртакси) ', 'QAZAQ',
        'Аманат', 'Стабильный', 'Jana Taxi', 'Tenge Taxi', 'Ноль такси', 'Salam taxi', 'Ноль такси 2'].map(found),
    ['iTaxi', 'Бизнес Партнер', 'Честный', 'iPartner', 'Халык', 'Taxi24', 'Qazaq', 'Аманат', 'Стабильный',
        'Jana такси', 'Тенге Такси', 'Ноль такси', 'Salam такси', 'Ноль такси']);
    // Своего парка в «Вики» нет — кружок с буквами, а не чужой логотип.
    assert.equal(found('Достойный'), null);
    assert.equal(found('Центр регистрации'), null);
});

test('поиск виден: слова как на сервере, подсветка по началу слова, совпадения диалога', async () => {
    const { findMatches, highlightRanges, monthName, monthRange, searchWords, splitByRanges } =
        await import('../src/components/wazzup/c2dArchive.js');
    assert.deepEqual(searchWords('  Справка, «ДОХОДЫ» №48213 справка Ёлка '), ['справка', 'доходы', '48213', 'елка']);
    assert.deepEqual(searchWords('!!'), []);
    const text = 'Нужна СПРАВКА о доходах — «справки» готовы? №48213, ёлка';
    const ranges = highlightRanges(text, searchWords('справк доход 48213 елк'));
    assert.deepEqual(ranges.map(([a, b]) => text.slice(a, b)), ['СПРАВК', 'доход', 'справк', '48213', 'ёлк']);
    assert.deepEqual(highlightRanges('псевдосправка', ['справк']), []);          // только начало слова
    assert.deepEqual(splitByRanges('ab cd', [[3, 5]]), [{ text: 'ab ', mark: false }, { text: 'cd', mark: true }]);
    assert.deepEqual(splitByRanges('ab', []), [{ text: 'ab', mark: false }]);
    const messages = [
        { id: 1, text: 'Справка нужна' }, { id: 2, text: 'О доходах' }, { id: 3, text: 'Справка о доходах' }, { id: 4, text: '' },
    ];
    assert.deepEqual(findMatches(messages, ['справк', 'доход']), [3]);                // все слова в одном сообщении
    assert.deepEqual(findMatches(messages.slice(0, 2), ['справк', 'доход']), [1, 2]); // иначе — хоть одно
    assert.deepEqual(findMatches(messages, []), []);
    assert.equal(monthName('2026-09'), 'Сентябрь');
    assert.deepEqual(monthRange('2026-09', '2026-09-01', '2026-11-30'), { from: '2026-09-01', to: '2026-09-30' });
    assert.deepEqual(monthRange('2026-11', '2026-09-15', '2026-11-20'), { from: '2026-11-01', to: '2026-11-20' });
});

test('числа у фильтров не мигают: новый запрос держит прежние, пока не придут свежие', async () => {
    const { LIST_INITIAL, listReducer } = await import('../src/components/wazzup/c2dArchive.js');
    let state = listReducer(LIST_INITIAL, { type: 'reset', request: 1 });
    state = listReducer(state, { type: 'page', request: 1, items: [], next: null, total: 0, facets: { parks: [1] } });
    state = listReducer(state, { type: 'reset', request: 2 });
    assert.deepEqual(state.facets, { parks: [1] });
    state = listReducer(state, { type: 'page', request: 2, items: [], next: null, total: 0, facets: { parks: [2] } });
    assert.deepEqual(state.facets, { parks: [2] });
});

test('архив открыт супер-админам и Омаровой Ару — тот же список, что на сервере', async () => {
    const { C2D_ARCHIVE_USER_IDS, canReadC2dArchive } = await import('../src/components/wazzup/c2dArchive.js');
    const py = readFileSync(new URL('../c2d_archive/access.py', import.meta.url), 'utf8');
    const server = py.match(/^READER_USER_IDS = frozenset\(\{([^}]*)\}\)/m)[1].split(',').map((v) => Number(v.trim()));
    assert.deepEqual([...C2D_ARCHIVE_USER_IDS].sort(), server.sort());
    assert.equal(canReadC2dArchive({ id: 7, role: 'super_admin' }), true);
    assert.equal(canReadC2dArchive({ id: 7, role: 'SuperAdmin' }), true);
    assert.equal(canReadC2dArchive({ id: 1, role: 'admin' }), true);                    // Омарова Ару
    assert.equal(canReadC2dArchive({ id: 205, role: 'sv' }), false);                    // её уволенный дубль
    assert.equal(canReadC2dArchive({ id: 9, role: 'admin' }), false);
    assert.equal(canReadC2dArchive(null), false);
    const view = readFileSync(new URL('../src/components/wazzup/WazzupChatsView.jsx', import.meta.url), 'utf8');
    // У раздела со своим аккаунтом («Чаты Тез», 18.12.2026) архива Chat2Desk нет.
    assert.match(view, /const archiveAllowed = !operator && !embed && !scoped && canReadC2dArchive\(user\);/);
});
