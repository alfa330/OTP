/* «Итоги года»: запросы. Ответ кэшируется на сессию страницы — баннер и истории берут один и тот же,
 * второго запроса при открытии нет. Музыка — файлом за авторизацией портала (заголовком, поэтому не src),
 * один раз на сессию; нет файла на сервере — истории идут без звука, кнопки звука нет.
 *
 * Кэш — только того, кто вошёл (viewerId — id учётки). Выход из портала страницу не перезагружает: 14.12.2026
 * на стенде владелец вышел из супервайзера линии, вошёл супервайзером чатников — и увидел чужие итоги про
 * звонки, ключ «me:2026» был общим на всех. Другой вошедший — кэш прошлого стирается целиком; без id —
 * запрос каждый раз, без кэша. */
import axios from 'axios';

const reviews = new Map();
let reviewsViewer = null;
let music = null;

function headersOf(withAccessTokenHeader) {
    return typeof withAccessTokenHeader === 'function' ? withAccessTokenHeader() : {};
}

function requestYearReview({ apiBaseUrl, withAccessTokenHeader, operatorId, year }) {
    const params = {};
    if (operatorId) params.operator_id = operatorId;
    if (year) params.year = year;
    return axios
        .get(`${apiBaseUrl}/api/year_review`, { params, headers: headersOf(withAccessTokenHeader) })
        .then((response) => response.data);
}

export function fetchYearReview({ apiBaseUrl, withAccessTokenHeader, viewerId = null, operatorId = null, year = null }) {
    const viewer = viewerId === null || viewerId === undefined || viewerId === '' ? null : String(viewerId);
    if (viewer === null) return requestYearReview({ apiBaseUrl, withAccessTokenHeader, operatorId, year });
    if (viewer !== reviewsViewer) {
        reviews.clear();
        reviewsViewer = viewer;
    }
    const key = `${operatorId || 'me'}:${year || ''}`;
    if (!reviews.has(key)) {
        // Ошибка не кэшируется; запрос прошлого вошедшего, упавший уже после смены, не трогает запрос нового.
        // Кроме «итогов для вас нет» (YEAR_REVIEW_NOT_AVAILABLE, 14.12.2026): ответ не изменится до перезагрузки, а
        // баннер стоит в «Моих часах» и «Профиле» — иначе каждый заход в них спрашивал бы сервер заново.
        const request = requestYearReview({ apiBaseUrl, withAccessTokenHeader, operatorId, year }).catch((error) => {
            const notAvailable = error?.response?.status === 404 && error?.response?.data?.code === 'YEAR_REVIEW_NOT_AVAILABLE';
            if (!notAvailable && reviews.get(key) === request) reviews.delete(key);
            throw error;
        });
        reviews.set(key, request);
    }
    return reviews.get(key);
}

/* Ссылка blob: на фрагмент трека или null. */
export function fetchYearReviewMusic({ apiBaseUrl, withAccessTokenHeader }) {
    if (!music) {
        music = axios
            .get(`${apiBaseUrl}/api/year_review/music`, { headers: headersOf(withAccessTokenHeader), responseType: 'blob' })
            .then((response) => (response.data && response.data.size > 0 ? URL.createObjectURL(response.data) : null))
            .catch(() => null);
    }
    return music;
}

/* «Кому показываются» (Ивенты → Итоги года, только админы): список по правилу, показ сезона и скрытые. */
export function fetchYearReviewAudience({ apiBaseUrl, withAccessTokenHeader }) {
    return axios
        .get(`${apiBaseUrl}/api/year_review/audience`, { headers: headersOf(withAccessTokenHeader) })
        .then((response) => response.data);
}

export function saveYearReviewShow({ apiBaseUrl, withAccessTokenHeader, enabled }) {
    return axios
        .post(`${apiBaseUrl}/api/year_review/audience/settings`, { enabled: Boolean(enabled) },
            { headers: headersOf(withAccessTokenHeader) })
        .then((response) => response.data);
}

/* Переключатель у человека: из правила — скрыть/вернуть, не из правила — включить вручную/убрать (сервер решает сам).
 * hidden — для сервера до 15.12, который знал только скрытие. */
export function saveYearReviewPerson({ apiBaseUrl, withAccessTokenHeader, personId, show }) {
    return axios
        .post(`${apiBaseUrl}/api/year_review/audience/${Number(personId)}`, { show: Boolean(show), hidden: !show },
            { headers: headersOf(withAccessTokenHeader) })
        .then((response) => response.data);
}

/* Люди не из списка по части ФИО — с причиной, почему правило их не берёт (владелец 15.12.2026). */
export function lookupYearReviewPeople({ apiBaseUrl, withAccessTokenHeader, query }) {
    return axios
        .get(`${apiBaseUrl}/api/year_review/audience/lookup`, { params: { q: query }, headers: headersOf(withAccessTokenHeader) })
        .then((response) => response.data?.people || []);
}

/* Музыка историй — админ кладёт фрагмент трека (m4a или mp3) во вкладке; сервер пишет его в своё хранилище. */
export function uploadYearReviewMusic({ apiBaseUrl, withAccessTokenHeader, file }) {
    const form = new FormData();
    form.append('file', file);
    return axios
        .post(`${apiBaseUrl}/api/year_review/music`, form, { headers: headersOf(withAccessTokenHeader) })
        .then((response) => response.data);
}
