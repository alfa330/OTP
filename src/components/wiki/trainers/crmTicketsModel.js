/* «Тикетная система → Тикеты» и «Уведомления» учебной CRM — правила без React.
 *
 * Владелец, 30.11.2026: стажёр по аккаунту звонка «будет оставлять обращение,
 * заполнять тикеты и т. д.». Обращение с конечной категорией, которая
 * формирует тикет, в рабочей CRM рождает тикет в отделе — он и появляется
 * здесь: в списке «Тикеты», в очереди отдела и в «Уведомлениях». Дальше с ним
 * работают, как на смене: «Взять в работу», «Обработан» с комментарием,
 * «Модерация», «Закрыть» с итогом, «Вернуть на доработку», «Восстановить».
 *
 * Что взято из рабочей CRM (снято 30.11.2026, list-tickets и notifications):
 * статусы и их коды, какие кнопки у тикета в каком статусе, обязательный
 * комментарий (кроме «Взять в работу», «Отложить» и «Модерации»), итог при
 * закрытии, вкладки «Все / Мои в работе / Очередь отдела / Ответ готов /
 * Просроченные», виды уведомлений с их значками.
 *
 * Состояние тикетов — в мире попытки (ticketState): чужие тикеты фона тоже
 * можно взять в работу, и это ничего никуда не отправляет.
 */

import { categoryNode, resolveChain } from './crmCatalog.js';
import { crmFormFields } from './crmModel.js';
import {
    EXECUTORS, TICKET_RESOLUTIONS, TICKET_STATUSES, crmCounters, crmDate, rng, ticketActions, ticketFeed, ticketQueueBase,
    ticketStatus,
} from './crmFeed.js';

const HOUR = 3600 * 1000;

/** «30.11.2026 09:37:02» → миллисекунды (местное время). */
export const parseCrmTime = (text) => {
    const match = /^(\d{2})\.(\d{2})\.(\d{4}) (\d{2}):(\d{2})(?::(\d{2}))?/.exec(String(text || ''));
    if (!match) return null;
    const [, d, m, y, hh, mm, ss] = match;
    return new Date(Number(y), Number(m) - 1, Number(d), Number(hh), Number(mm), Number(ss || 0)).getTime();
};

/** Кто я в CRM: ФИО стажёра из портала или «Стажёр». */
export const me = (world) => world?.operator || 'Стажёр';

/* Тикет с тем, что с ним успели сделать в этой попытке. */
const withState = (ticket, state) => {
    if (!state) return ticket;
    const status = ticketStatus(state.code);
    return {
        ...ticket,
        status,
        user: state.user !== undefined ? state.user : ticket.user,
        operator: state.operator !== undefined ? state.operator : ticket.operator,
        updated_at: state.updated_at || ticket.updated_at,
        solution_time: state.solution_time ?? ticket.solution_time,
        resolution: state.resolution ?? ticket.resolution ?? null,
        notes: [...(ticket.notes || []), ...(state.notes || [])],
        actions: ticketActions(status.code),
        touched: true,
    };
};

/** Тикеты, рождённые обращениями этой попытки: свежие сверху. */
export const ownTickets = (world) => {
    const states = world?.ticketState || {};
    return [...(world?.crmRequests || [])]
        .filter((request) => request.ticketNo && !request.linked)
        .reverse()
        .map((request) => {
            const path = resolveChain(request.cats || []);
            const leaf = path[path.length - 1] || null;
            const parent = path.length > 1 ? path[path.length - 2] : null;
            const created = parseCrmTime(request.at) ?? world.nowMs;
            const comment = String((request.info || {})['Комментарий'] || '').trim();
            /* Срок отдела: «взять за N ч» из справочника категории. */
            const due = leaf?.slaTake ? created + leaf.slaTake * HOUR : null;
            const base = {
                id: request.ticketNo,
                request_id: request.id,
                type_id: leaf?.id || null,
                type: { id: leaf?.id || null, title: leaf?.title || '', parent: parent ? { title: parent.title } : null },
                status: ticketStatus('new'),
                created_at: created,
                updated_at: created,
                request: { phone: request.phone || '', driver_license: request.license || '' },
                author: request.operator || me(world),
                user: null,
                operator: null,
                solution_time: 0,
                sla_due_at: due,
                sla_overdue: Boolean(due && due < Date.now()),
                actions: ticketActions('new'),
                executors: leaf?.executors || [],
                park: request.park || '',
                city: request.city || '',
                fields: crmFormFields(request),
                notes: comment ? [{ at: created, author: request.operator || me(world), text: comment, kind: 'comment' }] : [],
                own: true,
            };
            return withState(base, states[base.id]);
        });
};

/** Тикет по номеру: свой, тронутый в попытке или фона. */
export const findTicket = (world, id) => {
    const number = Number(id);
    const own = ownTickets(world).find((ticket) => ticket.id === number);
    if (own) return own;
    const shown = (world?.ticketCache || {})[number];
    return shown ? withState(shown, (world.ticketState || {})[number]) : null;
};

/* Вкладки списка — как в рабочей CRM. */
export const TICKET_TABS = [
    ['', 'Все'],
    ['mine', 'Мои в работе'],
    ['queue', 'Очередь отдела'],
    ['review', 'Ответ готов'],
    ['overdue', 'Просроченные'],
];

/* Все тикеты, которые попытка «знает»: свои и тронутые чужие (с их видом). */
const knownTickets = (world) => {
    const cache = world?.ticketCache || {};
    const states = world?.ticketState || {};
    const own = ownTickets(world);
    const ownIds = new Set(own.map((ticket) => ticket.id));
    const touched = Object.keys(states).map(Number).filter((id) => !ownIds.has(id) && cache[id])
        .map((id) => withState(cache[id], states[id]));
    return [...own, ...touched];
};

const mine = (world, ticket) => ticket.user && ticket.user.full_name === me(world);

/** Числа на вкладках. «Очередь отдела» — новые тикеты отдела, среди них свои. */
export const ticketTabCounts = (world) => {
    const known = knownTickets(world);
    const taken = known.filter((ticket) => !ticket.own && ticket.status.code !== 'new').length;
    const ownNew = known.filter((ticket) => ticket.own && ticket.status.code === 'new').length;
    return {
        '': crmCounters(world.nowMs).ticketTotal + ownTickets(world).length,
        mine: known.filter((ticket) => ticket.status.code === 'in_progress' && mine(world, ticket)).length,
        queue: Math.max(0, ticketQueueBase(world.nowMs) + ownNew - taken),
        review: known.filter((ticket) => ticket.status.code === 'waiting_response' && mine(world, ticket)).length,
        overdue: known.filter((ticket) => ticket.sla_overdue).length,
    };
};

/** Плашка у пункта меню «Тикеты»: очередь отдела и мои в работе. */
export const ticketBadge = (world) => {
    const counts = ticketTabCounts(world);
    return counts.queue + counts.mine;
};

const inRange = (ms, from, to) => {
    if (from) {
        const start = new Date(`${from}T00:00:00`).getTime();
        if (Number.isFinite(start) && ms < start) return false;
    }
    if (to) {
        const end = new Date(`${to}T23:59:59`).getTime();
        if (Number.isFinite(end) && ms > end) return false;
    }
    return true;
};

const passes = (ticket, filters = {}) => {
    const needle = String(filters.search || '').replace(/\s+/g, '').toLowerCase();
    if (needle && ![ticket.request.phone, ticket.request.driver_license, ticket.id, ticket.request_id]
        .some((value) => String(value || '').replace(/\s+/g, '').toLowerCase().includes(needle))) return false;
    if (filters.status_id && ticket.status.id !== Number(filters.status_id)) return false;
    if (filters.type_id && ticket.type_id !== Number(filters.type_id)) return false;
    if (filters.owner && (ticket.user?.full_name || '') !== filters.owner) return false;
    if (!inRange(ticket.updated_at, filters.period_from, filters.period_to)) return false;
    return true;
};

/**
 * Страница списка «Тикеты». Без поиска и фильтров — лента: свои сверху, под
 * ними фон отдела. С поиском или фильтрами — только то, что попытка знает
 * (свои и тронутые), плюс фон текущей страницы, если он подходит.
 */
export const ticketListing = (world, { tab = '', filters = {}, page = 1, perPage = 10 } = {}) => {
    const states = world?.ticketState || {};
    const known = knownTickets(world);
    const ownCount = ownTickets(world).length;
    const narrowed = Boolean(filters.search || filters.status_id || filters.type_id || filters.owner
        || filters.period_from || filters.period_to);
    const knownIds = new Set(known.map((ticket) => ticket.id));
    const background = (count, skip) => ticketFeed(world.nowMs, page, count, skip)
        .filter((ticket) => !knownIds.has(ticket.id))
        .map((ticket) => withState(ticket, states[ticket.id]));

    if (tab === 'mine' || tab === 'review' || tab === 'overdue') {
        const code = { mine: 'in_progress', review: 'waiting_response' }[tab];
        const list = known.filter((ticket) => (tab === 'overdue' ? ticket.sla_overdue
            : ticket.status.code === code && mine(world, ticket)) && passes(ticket, filters));
        return { rows: list.slice((page - 1) * perPage, page * perPage), total: list.length };
    }
    if (tab === 'queue') {
        const ownNew = known.filter((ticket) => ticket.own && ticket.status.code === 'new');
        const head = page === 1 ? ownNew : [];
        const rows = [...head, ...background(Math.max(0, perPage - head.length), page === 1 ? 0 : ownNew.length)
            .filter((ticket) => ticket.status.code === 'new')]
            .filter((ticket) => passes(ticket, filters)).slice(0, perPage);
        return { rows, total: narrowed ? rows.length : ticketTabCounts(world).queue };
    }
    if (narrowed) {
        const list = [...known, ...background(perPage, 0)].filter((ticket) => passes(ticket, filters));
        return { rows: list.slice(0, perPage), total: list.length };
    }
    const own = known.filter((ticket) => ticket.own);
    const head = page === 1 ? own : [];
    const rows = [...head, ...background(Math.max(0, perPage - head.length), page === 1 ? 0 : ownCount)].slice(0, perPage);
    return { rows, total: crmCounters(world.nowMs).ticketTotal + ownCount };
};

/* Статусы, для которых CRM требует комментарий: всё, кроме взятия в работу,
   отложенного и модерации (updateStatus в admin.js). */
export const noteRequired = (code) => !['in_progress', 'postponed', 'moderation'].includes(code);

/**
 * Смена статуса тикета — что записать в мир, или { error } как в CRM
 * («Добавьте комментарий!»). Закрытие без итога CRM тоже не принимает.
 */
export const ticketStatusPatch = (world, ticket, code, { note = '', resolution = '', images = [] } = {}) => {
    const text = String(note || '').trim();
    if (noteRequired(code) && !text) return { error: 'Добавьте комментарий!' };
    if (code === 'closed' && !resolution) return { error: 'Выберите итог тикета.' };
    const now = Date.now();
    const states = { ...(world.ticketState || {}) };
    const prev = states[ticket.id] || {};
    const who = me(world);
    const entry = {
        at: now, author: who, kind: 'status', from: ticket.status.code, to: code, text,
        resolution: resolution || null, images,
    };
    const next = {
        ...prev,
        code,
        updated_at: now,
        notes: [...(prev.notes || []), entry],
    };
    if (code === 'in_progress') next.user = { full_name: who };
    if (code === 'new') { next.user = null; next.operator = null; }
    if (code === 'closed') {
        next.operator = { full_name: who };
        next.resolution = resolution;
        next.solution_time = Math.max(1, Math.round((now - ticket.created_at) / 1000));
    }
    states[ticket.id] = next;
    return { patch: { ticketState: states, ticketCache: cacheWith(world, ticket) } };
};

/** Комментарий к тикету без смены статуса (кнопка «Комментарий» на странице тикета). */
export const ticketNotePatch = (world, ticket, note, images = []) => {
    const text = String(note || '').trim();
    if (!text && !images.length) return { error: 'Добавьте комментарий!' };
    const states = { ...(world.ticketState || {}) };
    const prev = states[ticket.id] || { code: ticket.status.code };
    states[ticket.id] = {
        ...prev,
        code: prev.code || ticket.status.code,
        updated_at: Date.now(),
        notes: [...(prev.notes || []), { at: Date.now(), author: me(world), kind: 'comment', text, images }],
    };
    return { patch: { ticketState: states, ticketCache: cacheWith(world, ticket) } };
};

/* Тикет фона запоминается в мире при первом касании — в том виде, в каком
   его дал фон (нетронутый тикет состояния не несёт). Дальше его вид — кэш
   плюс ticketState: так комментарии не задваиваются. */
const cacheWith = (world, ticket) => {
    const cache = world?.ticketCache || {};
    return ticket.own || cache[ticket.id] ? cache : { ...cache, [ticket.id]: ticket };
};

/** Запомнить тикет фона, открытый из списка: страница тикета откроется по номеру. */
export const rememberTicket = (world, ticket) => ({ ticketCache: cacheWith(world, ticket) });

/* ── Уведомления ─────────────────────────────────────────────────────────
   Виды и значки — из рабочей CRM (notification-listing, admin.js). */
export const NOTIFICATION_KINDS = {
    created: { label: 'Новый тикет', icon: 'fa-plus' },
    comment: { label: 'Комментарий', icon: 'fa-comment-o' },
    assigned: { label: 'Назначен вам', icon: 'fa-user-plus' },
    processed: { label: 'Обработан', icon: 'fa-check' },
    returned: { label: 'На доработку', icon: 'fa-undo' },
    restored: { label: 'Восстановлен', icon: 'fa-refresh' },
    resumed: { label: 'Снова в работе', icon: 'fa-play' },
    overdue: { label: 'Просрочен', icon: 'fa-clock-o' },
    promotion: { label: 'Акции', icon: 'fa-gift' },
    other: { label: 'Уведомление', icon: 'fa-bell-o' },
};

/* Фон уведомлений: пять непрочитанных — как на снимке, — и вчерашние. */
const backgroundNotifications = (world) => {
    const random = rng(Math.floor((world.nowMs || 0) / (24 * HOUR)) + 17);
    const feed = ticketFeed(world.nowMs, 1, 12);
    const kinds = ['created', 'created', 'processed', 'comment', 'created', 'returned', 'created', 'processed',
        'promotion', 'created', 'comment', 'overdue'];
    return kinds.map((kind, index) => {
        const ticket = feed[index];
        const at = world.nowMs - (index < 5 ? (index + 1) * 7 * 60000 : (index - 3) * 3 * HOUR)
            - Math.floor(random() * 120000);
        const category = ticket.type.parent ? `${ticket.type.parent.title} - ${ticket.type.title}` : ticket.type.title;
        return {
            id: `bg${index}`,
            kind,
            title: kind === 'promotion' ? 'Акция «Бонус за первые заказы»: новый участник'
                : `Тикет №${ticket.id} · ${ticket.type.title}`,
            category: kind === 'promotion' ? '' : category,
            created_at: at,
            unread: index < 5,
            ticketId: kind === 'promotion' ? null : ticket.id,
            ticket: kind === 'promotion' ? null : ticket,
        };
    });
};

/** Уведомления попытки: свои («Новый тикет» по каждому своему тикету) и фон. */
export const notifications = (world) => {
    const read = new Set(world?.ntRead || []);
    const own = ownTickets(world).map((ticket) => ({
        id: `own${ticket.id}`,
        kind: 'created',
        title: `Тикет №${ticket.id} · ${ticket.type.title}`,
        category: ticket.type.parent ? `${ticket.type.parent.title} - ${ticket.type.title}` : ticket.type.title,
        created_at: ticket.created_at,
        unread: true,
        ticketId: ticket.id,
    }));
    return [...own, ...backgroundNotifications(world)]
        .map((item) => ({ ...item, unread: item.unread && !read.has(item.id) && !world?.ntAllRead }))
        .sort((a, b) => b.created_at - a.created_at);
};

export const unreadCount = (world) => notifications(world).filter((item) => item.unread).length;

/* «Сегодня» / «Вчера» / «28 ноября» — подпись дня, как в CRM. */
const MONTHS = ['января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября', 'октября', 'ноября', 'декабря'];
export const dayLabel = (ms, nowMs) => {
    const at = new Date(ms);
    const today = new Date(nowMs);
    const day = (d) => `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
    const yesterday = new Date(today.getFullYear(), today.getMonth(), today.getDate() - 1);
    if (day(at) === day(today)) return 'Сегодня';
    if (day(at) === day(yesterday)) return 'Вчера';
    return `${at.getDate()} ${MONTHS[at.getMonth()]}${at.getFullYear() !== today.getFullYear() ? ` ${at.getFullYear()}` : ''}`;
};

/* «только что» / «12 мин назад» / «3 ч назад» / «30.11.2026 09:37». */
export const relativeTime = (ms, nowMs) => {
    const minutes = Math.floor((nowMs - ms) / 60000);
    if (minutes < 1) return 'только что';
    if (minutes < 60) return `${minutes} мин назад`;
    if (minutes < 720) return `${Math.floor(minutes / 60)} ч назад`;
    return crmDate(ms);
};

export { TICKET_RESOLUTIONS, TICKET_STATUSES, EXECUTORS, categoryNode };
