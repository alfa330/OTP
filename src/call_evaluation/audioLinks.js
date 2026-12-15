/* Ссылки на записи звонков в «Журнале оценок».
 *
 * Сервер отдаёт подписанную ссылку облака, и живёт она 15 минут
 * (AUDIO_SIGNED_URL_TTL в bot_schedule2.py). Журнал держат открытым часами, а
 * ссылка раньше лежала в памяти страницы до перезагрузки: через четверть часа
 * плеер молча не играл, и это выглядело как «аудио не подтягивается»
 * (01.12.2026). Правила здесь:
 *  • ссылку из памяти берём, пока ей меньше 10 минут, — запас на прослушку;
 *  • локальный файл (blob:, только что выбранный в форме) не протухает;
 *  • сервер может сказать срок сам (expires_in) — тогда держим не дольше
 *    двух третей его.
 */

export const AUDIO_URL_REUSE_MS = 10 * 60 * 1000;

// Плеер, не сумевший открыть ссылку, берёт свежую сам — но не чаще раза в 5 минут:
// протухшую ссылку это лечит (срок 15 минут), а битый файл не крутит обновления по кругу.
export const AUDIO_AUTO_REFRESH_GAP_MS = 5 * 60 * 1000;

export const shouldAutoRefreshAudio = (lastAutoRefreshAt, now = Date.now()) =>
    !Number(lastAutoRefreshAt) || now - Number(lastAutoRefreshAt) >= AUDIO_AUTO_REFRESH_GAP_MS;

export const isLocalAudioUrl = (url) => /^blob:/i.test(String(url || ''));

export const audioUrlReuseMs = (expiresInSeconds) => {
    const seconds = Number(expiresInSeconds);
    if (!Number.isFinite(seconds) || seconds <= 0) return AUDIO_URL_REUSE_MS;
    return Math.min(AUDIO_URL_REUSE_MS, Math.floor(seconds * 1000 * 2 / 3));
};

/** Ссылка из памяти, если она ещё годится; иначе null — пора спросить сервер. */
export const cachedAudioUrl = (cache, id, now = Date.now()) => {
    const entry = cache?.[id];
    if (!entry || typeof entry !== 'object' || !entry.url) return null;
    if (isLocalAudioUrl(entry.url)) return entry.url;
    const reuseMs = Number.isFinite(entry.reuseMs) ? entry.reuseMs : AUDIO_URL_REUSE_MS;
    return now - Number(entry.at || 0) < reuseMs ? entry.url : null;
};

/* Запись звонка отдела продаж приносит мост по заказу — за несколько секунд (cdr_bridge 1.8.0).
 * Первые двадцать секунд спрашиваем часто, дальше реже; через пять минут перестаём. */
const IMPORTED_AUDIO_FAST_FOR_MS = 20 * 1000;
export const IMPORTED_AUDIO_GIVE_UP_MS = 5 * 60 * 1000;
export const importedAudioDelay = (elapsedMs) => (Number(elapsedMs) < IMPORTED_AUDIO_FAST_FOR_MS ? 1500 : 4000);

/** Ответ ручки о записи неоценённого звонка → { url, pending }.
 *  pending — запись ещё не в облаке: state 'waiting' (едет), 'failed' (АТС не отдала — есть
 *  смысл повторить) или 'missing' (файла нет) и объяснение сервера. Прежний сервер состояния
 *  не называет — выводим его из статуса заказа. */
export const importedAudioView = (data) => {
    if (data?.url) return { url: data.url, pending: null };
    if (data?.status !== 'pending_cloud') return { url: null, pending: null };
    const state = data.state || (data.cloud === 'missing' ? 'missing' : data.cloud === 'error' ? 'failed' : 'waiting');
    const fallback = state === 'missing' ? 'На АТС нет файла этой записи.' : 'Не получилось забрать запись с АТС.';
    return { url: null, pending: { state, message: state === 'waiting' ? '' : (data.message || fallback) } };
};

export const rememberAudioUrl = (cache, id, url, { now = Date.now(), expiresIn } = {}) => {
    if (!cache || !url) return url || null;
    cache[id] = { url, at: now, reuseMs: audioUrlReuseMs(expiresIn) };
    return url;
};
