/*
 * Что браузер может сказать о своём устройстве — для подписи сессии («Samsung SM-A546E · Android 14»).
 *
 * Модель телефона на Android есть только в подсказках клиента (userAgentData.getHighEntropyValues):
 * в строке User-Agent Chrome её прячет («K»). Подсказки есть у Chrome, Edge, Opera, Яндекс Браузера,
 * Samsung Internet; у Safari и Firefox их нет — там сервер обойдётся строкой User-Agent
 * (qr_geo/device.py). iPhone свою модель не называет никому.
 *
 * Спрашиваем один раз за загрузку страницы: ответ не меняется, а запрос асинхронный.
 */
let cached = null;

export function collectDeviceInfo() {
    if (cached) return cached;
    cached = (async () => {
        const data = typeof navigator !== 'undefined' ? navigator.userAgentData : null;
        if (!data) return null;
        const info = { mobile: Boolean(data.mobile), platform: data.platform || '' };
        try {
            const high = await data.getHighEntropyValues(['model', 'platformVersion']);
            info.model = high.model || '';
            info.platformVersion = high.platformVersion || '';
        } catch (error) {
            // Браузер отказал в подробностях — хватит того, что есть.
        }
        return info;
    })();
    return cached;
}
