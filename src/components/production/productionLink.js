/*
 * Адрес раздела «Продакшн» — чтобы ссылку можно было отправить (просьба владельца
 * 15.12.2026: «реализуй ссылки по данному разделу, чтобы можно было отправлять их
 * кому-то»). Адрес повторяет то, что открыто:
 *
 *   ?view=production                                  — «Доска»;
 *   ?view=production&prod_tab=done                    — «Готовое»;
 *   ?view=production&prod_tab=media&prod_cat=reels    — «Медиатека», категория;
 *   …&prod_file=<uuid>                                — файл «Медиатеки» в просмотре;
 *   …&prod_task=35                                    — карточка задачи поверх любой вкладки.
 *
 * Метки свои, а не `tab` вики: её `tab` портал снимает при уходе из вики. Свои метки
 * при уходе отсюда снимает App.jsx (stripProductionParams). Кому раздел закрыт, ссылка
 * на задачу открывает ту же задачу в «Задачах» (App.jsx).
 *
 * replaceState, а не pushState: вкладки и окна — не история браузера, как у «Оплаты
 * счетов» (paymentsLink.js); на телефоне окна закрывает жест «назад» своим стеком.
 */
import copyText from '../../embed/copyText.js';
import { stripTechnicalQueryParams } from '../../utils/urlHygiene.js';

export const PRODUCTION_VIEW = 'production';
export const APP_VIEW_QUERY_PARAM = 'view';
export const PRODUCTION_TAB_QUERY_PARAM = 'prod_tab';
export const PRODUCTION_TASK_QUERY_PARAM = 'prod_task';
export const PRODUCTION_CATEGORY_QUERY_PARAM = 'prod_cat';
export const PRODUCTION_FILE_QUERY_PARAM = 'prod_file';
// В этом порядке метки и стоят в адресе.
export const PRODUCTION_QUERY_PARAMS = [
    PRODUCTION_TAB_QUERY_PARAM, PRODUCTION_CATEGORY_QUERY_PARAM, PRODUCTION_FILE_QUERY_PARAM, PRODUCTION_TASK_QUERY_PARAM,
];

/* Вкладки раздела (ProductionView.jsx). Набор закрытый: из адреса приезжает что угодно. */
export const PRODUCTION_DEFAULT_TAB = 'board';
export const PRODUCTION_TABS = [PRODUCTION_DEFAULT_TAB, 'done', 'media'];

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

export const normalizeTab = (value) => {
    const key = String(value ?? '').trim();
    return PRODUCTION_TABS.includes(key) ? key : PRODUCTION_DEFAULT_TAB;
};

/** Номер задачи: только цифры, 0 и мусор — null. */
export const normalizeTaskId = (value) => {
    const text = String(value ?? '').trim();
    if (!/^\d{1,9}$/.test(text)) return null;
    const id = Number(text);
    return id > 0 ? id : null;
};

/** Код категории «Медиатеки»: латиница и подчёркивание (список сверяет сам раздел). */
export const normalizeCategory = (value) => {
    const text = String(value ?? '').trim().toLowerCase();
    return /^[a-z_]{1,16}$/.test(text) ? text : '';
};

export const normalizeFileId = (value) => {
    const text = String(value ?? '').trim().toLowerCase();
    return UUID_RE.test(text) ? text : '';
};

const EMPTY_LINK = Object.freeze({ tab: PRODUCTION_DEFAULT_TAB, task: null, category: '', file: '' });

/** Что открыть по адресу: { tab, task, category, file }. Адрес чужого раздела — пусто.
    Категория и файл — только при вкладке «Медиатека»: без неё метка не наша. */
export const readProductionLink = (search) => {
    try {
        const params = new URLSearchParams(String(search ?? ''));
        if (params.get(APP_VIEW_QUERY_PARAM) !== PRODUCTION_VIEW) return { ...EMPTY_LINK };
        const tab = normalizeTab(params.get(PRODUCTION_TAB_QUERY_PARAM));
        const media = tab === 'media';
        return {
            tab,
            task: normalizeTaskId(params.get(PRODUCTION_TASK_QUERY_PARAM)),
            category: media ? normalizeCategory(params.get(PRODUCTION_CATEGORY_QUERY_PARAM)) : '',
            file: media ? normalizeFileId(params.get(PRODUCTION_FILE_QUERY_PARAM)) : '',
        };
    } catch (error) {
        return { ...EMPTY_LINK };
    }
};

/** Снять метки раздела. Возвращает тот же объект URL. */
export const stripProductionParams = (url) => {
    PRODUCTION_QUERY_PARAMS.forEach((name) => url.searchParams.delete(name));
    return url;
};

/** Метки открытого на готовом URL. Возвращает тот же объект. */
export const applyProductionMarks = (url, { tab, task = null, category = '', file = '' } = {}) => {
    url.searchParams.set(APP_VIEW_QUERY_PARAM, PRODUCTION_VIEW);
    // Сначала снимаем все, потом ставим по порядку: у одного и того же адрес всегда один.
    stripProductionParams(url);
    const activeTab = normalizeTab(tab);
    if (activeTab !== PRODUCTION_DEFAULT_TAB) url.searchParams.set(PRODUCTION_TAB_QUERY_PARAM, activeTab);
    if (activeTab === 'media') {
        const code = normalizeCategory(category);
        if (code) url.searchParams.set(PRODUCTION_CATEGORY_QUERY_PARAM, code);
        const fileId = normalizeFileId(file);
        if (fileId) url.searchParams.set(PRODUCTION_FILE_QUERY_PARAM, fileId);
    }
    const taskId = normalizeTaskId(task);
    if (taskId) url.searchParams.set(PRODUCTION_TASK_QUERY_PARAM, String(taskId));
    return url;
};

/** Открытое в разделе — в адресную строку, только пока в ней адрес раздела: при входе
    из меню портал переписывает адрес после отрисовки, а уход в другой раздел метки уже
    снял. Тот же адрес второй раз не пишется: Safari разрешает не больше сотни
    replaceState за 30 секунд. */
export const syncProductionLink = (marks) => {
    if (typeof window === 'undefined') return;
    try {
        const url = new URL(window.location.href);
        if (url.searchParams.get(APP_VIEW_QUERY_PARAM) !== PRODUCTION_VIEW) return;
        stripTechnicalQueryParams(url);
        applyProductionMarks(url, marks);
        const next = `${url.pathname}${url.search}${url.hash}`;
        const current = `${window.location.pathname}${window.location.search}${window.location.hash}`;
        if (next !== current) window.history.replaceState(window.history.state, '', next);
    } catch (error) {
        // В урезанных браузерных контекстах адресная строка недоступна — не беда.
    }
};

/** Полная ссылка для отправки: только раздел и его метки — без чужих меток адреса. */
export const productionLinkUrl = (marks, href = typeof window === 'undefined' ? '' : window.location.href) => {
    const url = new URL(href);
    url.search = '';
    url.hash = '';
    return applyProductionMarks(url, marks).toString();
};

/** Отправить ссылку: на телефоне — системное «Поделиться» (Telegram, WhatsApp…), на
    компьютере — в буфер обмена. 'shared' | 'copied' | 'canceled' | 'failed'. */
export const shareProductionLink = async ({ url, title = '' }, env = typeof window === 'undefined' ? null : window) => {
    const nav = env?.navigator;
    const touch = Boolean(env?.matchMedia && env.matchMedia('(pointer: coarse)').matches);
    if (touch && typeof nav?.share === 'function') {
        try {
            await nav.share(title ? { title, url } : { url });
            return 'shared';
        } catch (error) {
            // Человек закрыл окно «Поделиться» — это не ошибка и не повод копировать молча.
            if (error?.name === 'AbortError') return 'canceled';
        }
    }
    return (await copyText(url)) ? 'copied' : 'failed';
};

/** Тост по итогу отправки ссылки (или null — ничего не показывать). */
export const shareToast = (outcome) => {
    if (outcome === 'copied') return ['Ссылка скопирована', 'success'];
    if (outcome === 'failed') return ['Не удалось скопировать ссылку', 'error'];
    return null;
};
