/*
 * Автообзвон удалённого КЦ (владелец 09.12.2026: «для режима Удаленный КЦ по обзвону подписания тоже нужно добавить
 * автообзвон»; «переключатель сделай и включи всем сам»). В настройках отдела «Удаленный КЦ» — «Автообзвон» (auto_dial),
 * пауза между звонками и постобработка: те же поля сервера, что у Тез и обзвонов СЗоК. Включён — в статусе «Активный»
 * iCORE Phone 3.22.78+ звонит сам, подряд; список, подписание и «Рейтинг» остаются удалённого КЦ. Чистая логика
 * формы, без React; на неё — tests/dial_list_remote_autodial.test.mjs.
 */
import { LIMITS } from './tezAutodial.js';

export const REMOTE_AUTODIAL_PHONE = '3.22.78';

export const REMOTE_AUTODIAL_INFO = 'В статусе «Активный» телефон звонит сам, подряд: после итога и паузы — следующему '
    + 'водителю своей пачки, пачка кончилась — берёт новую. В статусе «Исход» оператор звонит сам, как сейчас. '
    + 'Подписание, вкладки итогов и «Рейтинг» — как были. Нужен iCORE Phone ' + REMOTE_AUTODIAL_PHONE
    + ' или новее: старый телефон звонит вручную, пока не обновится. Выключено — звонки только вручную.';

export const REMOTE_INTERVAL_INFO = 'Сколько секунд телефон ждёт после итога, прежде чем звонить следующему водителю. '
    + 'Слишком короткая пауза упирается в лимит Binotel на число звонков.';

export const REMOTE_WRAPUP_INFO = 'Сколько секунд после разговора у оператора на итог. Не успел — телефон сам ставит '
    + 'статус «Офлайн»; чтобы продолжить, оператор заполняет итог и выбирает «Активный» или «Исход». 0 — без ограничения.';

const toInt = (value) => {
    const text = String(value ?? '').trim();
    return /^-?\d+$/.test(text) ? Number(text) : NaN;
};

/** Поля формы из настроек отдела (GET …/settings): числа — строками полей ввода. */
export const remoteAutodialForm = (settings = {}) => ({
    auto_dial: !!settings?.auto_dial,
    call_interval_sec: String(settings?.call_interval_sec ?? 10),
    wrapup_sec: String(settings?.wrapup_sec ?? 60),
});

/** Ключи PUT …/settings: включён ли автообзвон, пауза и постобработка. */
export const remoteAutodialPayload = (form = {}) => ({
    auto_dial: !!form.auto_dial,
    call_interval_sec: toInt(form.call_interval_sec),
    wrapup_sec: toInt(form.wrapup_sec),
});

/** Текст ошибки до запроса (пределы те же, что у сервера) или ''. */
export const validateRemoteAutodial = (payload = {}) => {
    const [iMin, iMax] = LIMITS.call_interval_sec;
    const interval = payload.call_interval_sec;
    if (!Number.isInteger(interval) || interval < iMin || interval > iMax) {
        return `Пауза между звонками — от ${iMin} до ${iMax} с`;
    }
    const [wMin, wMax] = LIMITS.wrapup_sec;
    const wrapup = payload.wrapup_sec;
    if (!Number.isInteger(wrapup) || (wrapup !== 0 && (wrapup < wMin || wrapup > wMax))) {
        return `Постобработка — 0 (без ограничения) или от ${wMin} до ${wMax} с`;
    }
    return '';
};
