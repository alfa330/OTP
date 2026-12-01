/*
 * «Посмотреть как» — вкладка, в которой суперадмин видит портал глазами сотрудника (view_as/ на сервере).
 *
 * Владелец 01.12.2026: снимки «Задач» нужны «именно с их аккаунтов, а не с моего». Суперадмин в «Сессиях»
 * берёт одноразовый код, вкладка ?view_as=<код> меняет его на сеанс сотрудника: только чтение, час.
 *
 * Портал держит токены и человека в localStorage, а он у вкладок общий: сеанс сотрудника, записанный туда,
 * выкинул бы суперадмина из его же вкладок. Поэтому модуль грузится ПЕРВЫМ (main.jsx) и до старта портала
 * подменяет вкладке localStorage её собственным хранилищем — ключами в sessionStorage (он у вкладки свой и
 * переживает перезагрузку). Чужие события storage (поворот токенов в соседних вкладках) сюда не доходят.
 * Полоса «Просмотр как …» с кнопкой «Завершить» рисуется вне React, поверх портала.
 */
export const VIEW_AS_PARAM = 'view_as';
export const VIEW_AS_FLAG_KEY = 'otp_view_as';
export const SHIM_PREFIX = 'otp_view_as:';
export const AUTH_KEYS = ['otp_access_token', 'otp_refresh_token', 'otp_auth_transport', 'user'];
const CODE_RE = /^[A-Za-z0-9_-]{32,100}$/;

/** Код из адреса: '' — его нет или он не похож на код. */
export const readViewAsCode = (search) => {
    try {
        const raw = new URLSearchParams(String(search || '')).get(VIEW_AS_PARAM) || '';
        return CODE_RE.test(raw) ? raw : '';
    } catch (error) {
        return '';
    }
};

/** Адрес без кода — для history.replaceState. */
export const stripViewAsParam = (href) => {
    const url = new URL(href);
    url.searchParams.delete(VIEW_AS_PARAM);
    return `${url.pathname}${url.search}${url.hash}`;
};

/** Ссылка на вкладку просмотра — на той же странице портала, без прочих меток. */
export const buildViewAsUrl = (href, code) => {
    const url = new URL(href);
    url.search = '';
    url.hash = '';
    url.searchParams.set(VIEW_AS_PARAM, code);
    return url.toString();
};

/** Хранилище с интерфейсом Storage поверх backing (sessionStorage вкладки), ключи с приставкой. */
export const createScopedStorage = (backing, prefix = SHIM_PREFIX) => {
    const ownKeys = () => {
        const keys = [];
        for (let index = 0; index < backing.length; index += 1) {
            const key = backing.key(index);
            if (key && key.startsWith(prefix)) keys.push(key.slice(prefix.length));
        }
        return keys;
    };
    return {
        getItem: (key) => backing.getItem(prefix + String(key)),
        setItem: (key, value) => backing.setItem(prefix + String(key), String(value)),
        removeItem: (key) => backing.removeItem(prefix + String(key)),
        clear: () => ownKeys().forEach((key) => backing.removeItem(prefix + key)),
        key: (index) => ownKeys()[index] ?? null,
        get length() { return ownKeys().length; },
    };
};

/** Что вкладка знает о своём просмотре: кто смотрит, кого, до какого времени. null — вкладка обычная. */
export const readViewAsFlag = (sessionStore) => {
    try {
        const parsed = JSON.parse(sessionStore.getItem(VIEW_AS_FLAG_KEY) || 'null');
        return parsed && typeof parsed === 'object' ? parsed : null;
    } catch (error) {
        return null;
    }
};

const installStorage = (win) => {
    const shim = createScopedStorage(win.sessionStorage);
    Object.defineProperty(win, 'localStorage', { configurable: true, enumerable: true, get: () => shim });
    // Соседние вкладки поворачивают токены суперадмина — этой вкладке до них дела нет.
    win.addEventListener('storage', (event) => event.stopImmediatePropagation(), true);
    return shim;
};

const forgetViewAs = (win) => {
    try {
        createScopedStorage(win.sessionStorage).clear();
        win.sessionStorage.removeItem(VIEW_AS_FLAG_KEY);
        AUTH_KEYS.forEach((key) => win.sessionStorage.removeItem(key));
    } catch (error) {
        /* хранилище закрыто — забывать нечего */
    }
};

const formatUntil = (iso) => {
    const date = new Date(iso || '');
    if (Number.isNaN(date.getTime())) return '';
    return date.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
};

/** Текст полосы: «Просмотр как: Иванова Айгерим · только просмотр · до 21:40». */
export const bannerText = (flag) => {
    const until = formatUntil(flag?.expires_at);
    return [`Просмотр как: ${flag?.user_name || 'сотрудник'}`, 'только просмотр', until ? `до ${until}` : '']
        .filter(Boolean).join(' · ');
};

const endViewAs = async (win, apiBase, shim) => {
    const token = shim.getItem('otp_access_token') || '';
    try {
        await win.fetch(`${apiBase}/api/auth/view_as/end`, {
            method: 'POST',
            credentials: 'omit',
            headers: { 'Content-Type': 'application/json', 'X-Auth-Transport': 'bearer', Authorization: `Bearer ${token}` },
            body: '{}',
        });
    } catch (error) {
        /* сеанс и так погаснет через час */
    }
    forgetViewAs(win);
    win.close();
    // Вкладку открыли не скриптом — закрыть её браузер не даст: уходим на обычный портал.
    win.setTimeout(() => win.location.replace(stripViewAsParam(win.location.href).split('?')[0] || '/'), 300);
};

const mountBanner = (win, flag, apiBase, shim) => {
    const doc = win.document;
    const bar = doc.createElement('div');
    bar.setAttribute('data-view-as-banner', '');
    bar.setAttribute('role', 'status');
    bar.style.cssText = [
        'position:fixed', 'left:50%', 'bottom:14px', 'transform:translateX(-50%)', 'z-index:2147483000',
        'display:flex', 'align-items:center', 'gap:10px', 'padding:6px 6px 6px 14px', 'border-radius:999px',
        'background:rgba(15,23,42,0.92)', 'color:#fff', 'font:500 13px/1.2 -apple-system,BlinkMacSystemFont,"SF Pro Text","Segoe UI",Roboto,sans-serif',
        'box-shadow:0 8px 24px rgba(15,23,42,0.25)', 'backdrop-filter:saturate(180%) blur(12px)', 'white-space:nowrap',
    ].join(';');
    const dot = doc.createElement('span');
    dot.style.cssText = 'width:8px;height:8px;border-radius:50%;background:#60a5fa;flex:none';
    const label = doc.createElement('span');
    label.textContent = bannerText(flag);
    const button = doc.createElement('button');
    button.type = 'button';
    button.textContent = 'Завершить';
    button.style.cssText = 'border:0;border-radius:999px;padding:6px 12px;background:#fff;color:#0f172a;font:600 12px/1 inherit;cursor:pointer';
    button.addEventListener('click', () => {
        button.disabled = true;
        endViewAs(win, apiBase, shim);
    });
    bar.append(dot, label, button);
    const attach = () => doc.body.appendChild(bar);
    if (doc.body) attach();
    else doc.addEventListener('DOMContentLoaded', attach, { once: true });
};

const renderFailure = (win, message) => {
    const doc = win.document;
    const show = () => {
        const root = doc.getElementById('root') || doc.body;
        root.innerHTML = '';
        const box = doc.createElement('div');
        box.style.cssText = 'min-height:100vh;display:flex;align-items:center;justify-content:center;padding:24px;'
            + 'font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;color:#334155;text-align:center';
        box.textContent = message;
        root.appendChild(box);
    };
    if (doc.body) show();
    else doc.addEventListener('DOMContentLoaded', show, { once: true });
};

/**
 * Запуск до портала. → { active, halt }: halt — портал не рисовать (ссылка не сработала или вкладка
 * уже перезагружается в обычный портал).
 */
export const runViewAsBoot = async (win, apiBase) => {
    const code = readViewAsCode(win.location.search);
    let flag = readViewAsFlag(win.sessionStorage);
    if (!code && !flag) return { active: false, halt: false };

    const shim = installStorage(win);
    if (code) {
        // Новая ссылка: всё, что вкладка помнила (и что браузер скопировал из вкладки суперадмина), — прочь.
        forgetViewAs(win);
        win.history.replaceState(win.history.state, '', stripViewAsParam(win.location.href));
        let data = null;
        let ok = false;
        try {
            const response = await win.fetch(`${apiBase}/api/auth/view_as/exchange`, {
                method: 'POST',
                credentials: 'omit',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ code }),
            });
            data = await response.json().catch(() => null);
            ok = response.ok && Boolean(data?.access_token && data?.refresh_token);
        } catch (error) {
            data = null;
        }
        if (!ok) {
            renderFailure(win, data?.error || 'Не удалось открыть просмотр — попробуйте ещё раз из «Сессий»');
            return { active: true, halt: true };
        }
        shim.setItem('otp_access_token', data.access_token);
        shim.setItem('otp_refresh_token', data.refresh_token);
        shim.setItem('otp_auth_transport', 'bearer');
        if (data.user) shim.setItem('user', JSON.stringify(data.user));
        flag = { ...(data.view_as || {}), user_name: data.view_as?.user_name || data.user?.name || '' };
        win.sessionStorage.setItem(VIEW_AS_FLAG_KEY, JSON.stringify(flag));
    } else if (!shim.getItem('otp_access_token')) {
        // Сеанс кончился (час прошёл, «Выйти», «Выйти везде») — вкладка становится обычным порталом.
        forgetViewAs(win);
        win.location.replace(stripViewAsParam(win.location.href));
        return { active: true, halt: true };
    }
    mountBanner(win, flag, apiBase, shim);
    return { active: true, halt: false };
};
