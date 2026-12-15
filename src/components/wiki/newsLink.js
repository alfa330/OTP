/*
 * Адрес новости во вкладке «Новости» вики.
 *
 * Просьба владельца 15.12.2026: «сделать ссылки на каждую новость». До этого
 * открытая новость жила состоянием React, и супервайзер, который хотел напомнить
 * группе про объявление, мог прислать только «зайдите в вики → Новости → найдите
 * сами».
 *
 * Адрес — ?view=wiki&tab=news&news=<id>, поверх ТЕКУЩЕГО адреса портала, как у
 * статьи и вкладки (articleLink.js, tabLink.js): фронт живёт на GitHub Pages с
 * базовым путём, и собранный руками '/?view=wiki' увёл бы на корень домена.
 * Метку пространства (space=…) берём из текущего адреса как есть: её ставит
 * раздел, когда пространств больше одного, и новость Тез открывается в Тез.
 *
 * Кто что увидит по ссылке, решает СЕРВЕР, а не адрес: редактору — карточка
 * из его периметра (/api/news/posts/<id>), сотруднику — новость из его ленты
 * (/api/news/feed/<id>), то есть только адресованная ему и опубликованная.
 * Номер новости в адресе ничего не открывает сам по себе.
 */
import { stripTechnicalQueryParams } from '../../utils/urlHygiene.js';
/* Имена меток — из tabLink.js: метка новости живёт только вместе с вкладкой
   «Новости», и снимает её при уходе с вкладки тот же syncWikiTabLink. Вторая
   копия строки 'news' разъехалась бы с ним молча. */
import {
    APP_VIEW_QUERY_PARAM, WIKI_NEWS_QUERY_PARAM, WIKI_NEWS_TAB, WIKI_TAB_QUERY_PARAM, WIKI_VIEW,
} from './tabLink.js';
/* Копирование в буфер — общее с ссылкой на оценку «ИИ-оценки»: тот же запасной
   путь через textarea для браузеров без navigator.clipboard. */
import { copyText } from '../call_qa/evalLink.js';
/* Метки витрины статей. В ссылке на новость их быть не должно: ссылка на
   статью сильнее ссылки на вкладку (WikiView: requestedTab), и забытый в
   адресе article= увёл бы человека в статью вместо новости. */
const ARTICLE_MARKS = ['article', 'heading'];

/** Номер новости из адреса. 0 — метки нет или она битая.
 *
 * Только цифры: значение уходит в путь запроса /api/news/…/<id>, и «5/report»
 * или «5?x» не должны доезжать до него даже теоретически. */
export const normalizeNewsId = (value) => {
    const raw = String(value ?? '').trim();
    if (!/^\d{1,10}$/.test(raw)) return 0;
    const id = Number(raw);
    return Number.isSafeInteger(id) && id > 0 ? id : 0;
};

/** Новость из строки запроса. Нужна вкладке при входе по присланной ссылке. */
export const readNewsIdFromSearch = (search) => {
    try {
        const params = new URLSearchParams(String(search || ''));
        return normalizeNewsId(params.get(WIKI_NEWS_QUERY_PARAM));
    } catch (error) {
        return 0;
    }
};

/** Полный адрес новости — тот же, что встаёт в адресную строку при открытии.
 * '' — номер битый или адресная строка недоступна. */
export const buildNewsLink = (newsId) => {
    if (typeof window === 'undefined') return '';
    const id = normalizeNewsId(newsId);
    if (!id) return '';
    try {
        const url = new URL(window.location.href);
        // Метки перезагрузки в ссылку не переносим — см. utils/urlHygiene.js.
        stripTechnicalQueryParams(url);
        ARTICLE_MARKS.forEach((name) => url.searchParams.delete(name));
        url.searchParams.set(APP_VIEW_QUERY_PARAM, WIKI_VIEW);
        url.searchParams.set(WIKI_TAB_QUERY_PARAM, WIKI_NEWS_TAB);
        url.searchParams.set(WIKI_NEWS_QUERY_PARAM, String(id));
        return url.toString();
    } catch (error) {
        return '';
    }
};

/** Открытая новость в адресной строке. Пустой номер — новость закрыли, метку убираем.
 *
 * replaceState, а не pushState — то же решение, что у статьи и вкладки: «назад»
 * в браузере уводит туда, откуда человек пришёл в портал, а не отматывает
 * открытые новости по одной. Вкладку и пространство не трогаем: их пишет сам
 * раздел (syncWikiTabLink), и он же снимает метку новости при уходе с вкладки.
 */
export const syncNewsDeepLink = (newsId) => {
    if (typeof window === 'undefined') return;
    try {
        const url = new URL(window.location.href);
        stripTechnicalQueryParams(url);
        const id = normalizeNewsId(newsId);
        if (id) url.searchParams.set(WIKI_NEWS_QUERY_PARAM, String(id));
        else url.searchParams.delete(WIKI_NEWS_QUERY_PARAM);
        const next = `${url.pathname}${url.search}${url.hash}`;
        const current = `${window.location.pathname}${window.location.search}${window.location.hash || ''}`;
        // Адрес не изменился — историю не трогаем: лишний replaceState на каждом
        // рендере ничего не меняет, но мешает отладке переходов.
        if (next === current) return;
        window.history.replaceState(window.history.state, '', next);
    } catch (error) {
        // В урезанных браузерных контекстах адресная строка недоступна — не беда.
    }
};

/** Обычный щелчок по ссылке — открыть новость окном на месте. Ctrl/⌘/Shift-щелчок
 * и средняя кнопка — дело браузера: новая вкладка или окно по тому же адресу. */
export const isPlainClick = (event) => !(
    event?.defaultPrevented
    || (typeof event?.button === 'number' && event.button !== 0)
    || event?.metaKey || event?.ctrlKey || event?.shiftKey || event?.altKey
);

/** Скопировать адрес новости. true — адрес в буфере. */
export const copyNewsLink = async (newsId) => {
    const link = buildNewsLink(newsId);
    if (!link) return false;
    return copyText(link);
};
