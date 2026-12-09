/* Что на экране «Чатов водителей» зависит от источника переписки (25.11.2026).
 *
 * С 16–23.11.2026 чаты СЗоВ — в Syntony, и раздел читает их оттуда (driver_chats/syntony.py).
 * Отличий для экрана три:
 *
 * * вложения приходят адресом НАШЕЙ ручки (/api/driver_chats/media/…, подписанным): адрес
 *   API к нему дописывает экран — сайт и API живут на разных адресах;
 * * водитель у Syntony — номер, а не клиент Chat2Desk (client_id пуст): свою только что
 *   поставленную отметку «Передан» экран привязывает к номеру, иначе она показалась бы в чате
 *   следующего найденного водителя того же парка;
 * * «Передан» у Syntony с 09.12.2026 уходит в сам чат внутренним комментарием (метод Syntony
 *   /v1/notes, driver_chats/syntony_notes.py), если на сервере есть ключ окна; иначе — только
 *   отметкой в журнале и ленте раздела. Что обещать, экран узнаёт из handoff_to_chat в /context,
 *   а что вышло — из ответа «Передан» (handoffToast).
 *
 * Без React — чтобы правила проверялись `node --test` (tests/driver_chats_source.test.mjs).
 */

const MEDIA_PREFIX = '/api/driver_chats/media/';
const MEDIA_FIELDS = ['photo', 'video', 'audio', 'pdf'];

function withBase(link, apiBaseUrl) {
    if (typeof link !== 'string' || !link.startsWith(MEDIA_PREFIX)) return link;
    return `${String(apiBaseUrl || '').replace(/\/+$/, '')}${link}`;
}

/* Адрес API — к ссылкам на вложения из ручки /media. Остальные ссылки (Chat2Desk отдаёт
   полный адрес своего хранилища) не трогаем. Объекты не мутируем: ответ сервера живёт и в
   других местах экрана. */
export function absolutizeMediaLinks(chats, apiBaseUrl) {
    return (chats || []).map((chat) => ({
        ...chat,
        messages: (chat.messages || []).map((message) => {
            const next = { ...message };
            MEDIA_FIELDS.forEach((field) => {
                if (next[field]) next[field] = withBase(next[field], apiBaseUrl);
            });
            if (Array.isArray(next.attachments)) {
                next.attachments = next.attachments.map((att) => (
                    att && att.link ? { ...att, link: withBase(att.link, apiBaseUrl) } : att));
            }
            return next;
        }),
    }));
}

/* Кто перед нами: клиент Chat2Desk, а если его нет (Syntony) — номер водителя. */
export function driverKeyOf(result) {
    if (result && result.clientId !== null && result.clientId !== undefined) {
        return `c${result.clientId}`;
    }
    return result && result.phone ? `p${result.phone}` : null;
}

/* Тексты про «Передан» — по тому, уходит ли отметка в сам чат (handoff_to_chat из /context).
   Пока /context не ответил, говорим осторожно — как без отправки: пообещать заметку в чате,
   которой не будет, хуже, чем не пообещать. */
export function handoffTexts(handoffToChat) {
    if (handoffToChat === true) {
        return {
            subtitle: 'В чат уйдёт внутренний комментарий. Водитель его не увидит',
            sent: 'Комментарий отправлен — он уже в ленте',
            failed: 'Не удалось отправить комментарий',
        };
    }
    return {
        subtitle: 'Отметка сохранится в журнале раздела. Водитель её не увидит',
        sent: 'Отметка «Передан» сохранена — она уже в ленте',
        failed: 'Не удалось сохранить отметку',
    };
}

/* Тост после «Передан» — по ответу сервера. У Syntony отметка в журнале есть всегда, а
   комментарий в чате — нет: учётка оператора может быть не связана с сотрудником Syntony, а
   сама Syntony — не отвечать. Не встал (failed) — красным: чат-менеджер комментарий не получит;
   ждёт повтора (pending) — синим: сервер дошлёт сам, оператору делать ничего не нужно. Текст —
   от сервера (syntony.message). Жёлтого тоста у портала нет (ToastContainer: success, info,
   error). Chat2Desk поля syntony не присылает: у него «Передан» без заметки в чате не бывает. */
export function handoffToast(data, handoffToChat) {
    const syntony = data && data.syntony;
    if (syntony && syntony.state !== 'delivered') {
        return {
            text: syntony.message || handoffTexts(false).sent,
            kind: syntony.state === 'pending' ? 'info' : 'error',
        };
    }
    const toChat = data && typeof data.delivered_to_chat === 'boolean'
        ? data.delivered_to_chat
        : handoffToChat === true;
    return { text: handoffTexts(toChat).sent, kind: 'success' };
}
