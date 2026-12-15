/* Запись звонка в «Касаниях»: правила ожидания и подписи — без React, чтобы проверять тестом
 * (tests/cdr_recording_rules.test.mjs).
 *
 * Запись лежит на АТС, а портал до неё не дотягивается: нажатие ставит срочный заказ мосту, и
 * файл доезжает за несколько секунд (cdr/recordings.py). Сервер называет состояние словом:
 * waiting — едет, ready — вот ссылка, failed — не отдали (есть смысл повторить), missing —
 * файла нет нигде.
 */

/** Метка ссылки на одну запись: `?view=touches&rec=<linkedid>` — так ведут ссылки из файлов
 *  Excel. Двойник cdr/recordings.py:portal_link. */
export const RECORDING_PARAM = 'rec';

const SECOND = 1000;
/* Обычно запись приезжает за 3–6 секунд — первые двадцать спрашиваем раз в секунду. Не успела —
   значит, мост занят или молчит: спрашиваем реже, чтобы не стучать впустую. */
export const POLL_FAST_MS = SECOND;
export const POLL_SLOW_MS = 3 * SECOND;
export const FAST_FOR_MS = 20 * SECOND;
export const SLOW_AFTER_MS = 15 * SECOND;
export const GIVE_UP_AFTER_MS = 5 * 60 * SECOND;
/* Ссылка на запись живёт 15 минут. Плеер не открыл её раньше — дело не в сроке: файла в облаке
   нет (его удалили вместе со строкой журнала оценок), и запись надо везти с АТС заново. */
export const LINK_FRESH_MS = 12 * 60 * SECOND;

export const pollDelay = (elapsed) => (elapsed < FAST_FOR_MS ? POLL_FAST_MS : POLL_SLOW_MS);

/** Подпись, пока запись едет. offline — мост не на связи с порталом: ждать можно долго, и
 *  молчать об этом нельзя. */
export const waitingText = ({ elapsed = 0, offline = false } = {}) => {
    if (offline) return 'Связи с АТС сейчас нет — запись откроется, когда связь вернётся.';
    return elapsed >= SLOW_AFTER_MS ? 'Забираем запись с АТС — дольше обычного…' : 'Забираем запись с АТС…';
};

export const GIVE_UP_TEXT = 'АТС не ответила за пять минут.';
export const BROKEN_TEXT = 'Запись не открылась.';

/** Отказ запроса словами. Сервер свой отказ называет сам; нет ответа вовсе — сеть или портал
 *  в эту минуту обновляется. */
export const requestErrorText = (error) => (
    error?.response?.data?.error
    || (error?.response ? 'Сервер не отдал запись — попробуйте ещё раз.' : 'Сервер не ответил — попробуйте через минуту.'));

/** Опрос сорвался: ждать дальше (сеть моргнула, портал перезапускается) или сдаться — сервер
 *  ответил отказом, который от повтора не изменится. */
export const pollErrorIsFinal = (error) => {
    const status = error?.response?.status;
    return status >= 400 && status < 500 && status !== 408 && status !== 429;
};

/** Что делать, когда плеер не смог открыть ссылку:
 *  'relink' — вышел срок, нужна новая ссылка на тот же файл;
 *  'refetch' — ссылка свежая, а файла нет: забрать с АТС заново;
 *  'fail' — уже забирали, не помогло. */
export const brokenLinkStep = ({ at = 0, refetched = false, now = Date.now() }) => {
    if (at && now - at > LINK_FRESH_MS) return 'relink';
    return refetched ? 'fail' : 'refetch';
};

/** linkedid из адреса страницы: `1797256431.151727`. Чужое значение — пусто. */
export const recordingFromSearch = (search) => {
    try {
        const value = new URLSearchParams(search || '').get(RECORDING_PARAM) || '';
        return /^[0-9A-Za-z._-]{3,64}$/.test(value) ? value : '';
    } catch {
        return '';
    }
};
