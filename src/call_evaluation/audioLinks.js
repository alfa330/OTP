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

export const rememberAudioUrl = (cache, id, url, { now = Date.now(), expiresIn } = {}) => {
    if (!cache || !url) return url || null;
    cache[id] = { url, at: now, reuseMs: audioUrlReuseMs(expiresIn) };
    return url;
};
