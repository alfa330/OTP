/* Запросы «Карточки клиента» к порталу — одни и те же у страницы телефона и раздела.
 *
 * getHeaders — функция, а не объект: токен обновляется в фоне, и собранные один раз
 * заголовки ушли бы в запрос протухшими. На странице телефона заголовки подставляет
 * перехватчик axios (ClientCardEmbed.jsx) — там getHeaders не передают вовсе.
 */
import axios from 'axios';

export const createCardsApi = (apiBaseUrl, getHeaders = null) => {
    const url = (path) => `${apiBaseUrl}/api/client_cards${path}`;
    const config = (extra) => ({ headers: getHeaders ? getHeaders() : {}, ...extra });
    const form = (fields, files) => {
        const data = new FormData();
        Object.entries(fields).forEach(([key, value]) => {
            if (value !== null && value !== undefined && value !== '') data.append(key, String(value));
        });
        Array.from(files || []).forEach((file) => data.append('files', file, file.name));
        return data;
    };
    return {
        url,
        // Экран раздела и настройки
        screen: (departmentId) => axios.get(url(''), config({ params: departmentId ? { department_id: departmentId } : {} })),
        saveSettings: (body) => axios.put(url('/settings'), body, config()),
        provideDepartment: (departmentId) => axios.post(url('/departments'), { department_id: departmentId }, config()),
        createCategory: (body) => axios.post(url('/categories'), body, config()),
        updateCategory: (id, body) => axios.patch(url(`/categories/${id}`), body, config()),
        deleteCategory: (id) => axios.delete(url(`/categories/${id}`), config()),
        reorderCategories: (body) => axios.post(url('/categories/reorder'), body, config()),
        createDestination: (body) => axios.post(url('/destinations'), body, config()),
        updateDestination: (id, body) => axios.patch(url(`/destinations/${id}`), body, config()),
        deleteDestination: (id) => axios.delete(url(`/destinations/${id}`), config()),
        testAlert: (departmentId) => axios.post(url('/alerts/test'), { department_id: departmentId }, config()),
        journal: (params) => axios.get(url('/journal'), config({ params })),
        report: (params) => axios.get(url('/report'), config({ params })),
        reportExport: (params) => axios.get(url('/report/export'), config({ params, responseType: 'blob' })),
        // Отчёты 17.12.2026: «Тематика по городам» и «Ошибки в категориях» — с выгрузкой в Excel.
        reportCities: (params) => axios.get(url('/report/cities'), config({ params })),
        reportCitiesExport: (params) => axios.get(url('/report/cities/export'), config({ params, responseType: 'blob' })),
        reportCorrections: (params) => axios.get(url('/report/corrections'), config({ params })),
        reportCorrectionsExport: (params) => axios.get(url('/report/corrections/export'),
            config({ params, responseType: 'blob' })),
        // «Реестр запросов» (18.12.2026, для главы ООЗ) — строка на запрос, с выгрузкой в Excel.
        reportRequests: (params) => axios.get(url('/report/requests'), config({ params })),
        reportRequestsExport: (params) => axios.get(url('/report/requests/export'), config({ params, responseType: 'blob' })),
        // Карточка звонка
        // params.chat — панель карточки «Чатов Тез»: причины и адресаты отдела переписки (Тез КЦ).
        phoneState: (params) => axios.get(url('/phone/state'), config(params ? { params } : {})),
        openCall: (body) => axios.post(url('/phone/calls'), body, config()),
        // «Чаты Тез» (18.12.2026): обращение по переписке — {phone, chat_key}.
        openChatCard: (body) => axios.post(url('/phone/chats'), body, config()),
        callEvent: (cardId, event) => axios.post(url(`/cards/${cardId}/event`), { event }, config()),
        lookup: (cardId) => axios.post(url(`/cards/${cardId}/lookup`), {}, config()),
        // extra.auto — аккаунт подставила страница: сервер ставит его только в пустую карточку.
        chooseAccount: (cardId, accountId, extra = {}) => axios.post(url(`/cards/${cardId}/account`), { account_id: accountId, ...extra }, config()),
        attachLink: (cardId, link) => axios.post(url(`/cards/${cardId}/account`), { link }, config()),
        // «Аккаунта нет»: звонивший не зарегистрирован в Тез. Снимается выбором аккаунта.
        noAccount: (cardId) => axios.post(url(`/cards/${cardId}/account`), { none: true }, config()),
        unlink: (cardId, linkId) => axios.delete(url(`/cards/${cardId}/links/${linkId}`), config()),
        saveCard: (cardId, body) => axios.patch(url(`/cards/${cardId}`), body, config()),
        completeCard: (cardId) => axios.post(url(`/cards/${cardId}/complete`), {}, config()),
        card: (cardId) => axios.get(url(`/cards/${cardId}`), config()),
        // Запись разговора: ссылка для проигрывателя (подписанная, живёт недолго).
        cardRecord: (cardId) => axios.get(url(`/cards/${cardId}/record`), config()),
        cardBundle: (cardId) => axios.get(url(`/cards/${cardId}`), config({ params: { bundle: 1 } })),
        history: (params) => axios.get(url('/history'), config({ params })),
        // Запросы в другие отделы — вкладка «Запросы» (список строками) и список в телефоне
        requests: (params) => axios.get(url('/requests'), config({ params })),
        request: (id) => axios.get(url(`/requests/${id}`), config()),
        createRequest: (fields, files) => axios.post(url('/requests'), form(fields, files), config()),
        replyRequest: (id, fields, files) => axios.post(url(`/requests/${id}/reply`), form(fields, files), config()),
        // resolution — итог или причина отмены: без него «Решён» и «Отменён» сервер не примет (IC-370).
        setRequestStage: (id, stage, resolution = undefined) => axios.post(
            url(`/requests/${id}/stage`), resolution === undefined ? { stage } : { stage, resolution }, config()),
        retryRequest: (id) => axios.post(url(`/requests/${id}/retry`), {}, config()),
        // Запросы между отделами (IC-370): принять, назначить, передать, вернуть в работу.
        takeRequest: (id) => axios.post(url(`/requests/${id}/take`), {}, config()),
        assignRequest: (id, userId) => axios.post(url(`/requests/${id}/assign`), { user_id: userId }, config()),
        transferRequest: (id, destinationId, note = '') => axios.post(
            url(`/requests/${id}/transfer`), { destination_id: destinationId, note }, config()),
        reopenRequest: (id, note = '') => axios.post(url(`/requests/${id}/reopen`), { note }, config()),
        // 17.12.2026: присоединиться к запросу и выйти; исправить причину; выгрузка списка в Excel.
        joinRequest: (id) => axios.post(url(`/requests/${id}/join`), {}, config()),
        leaveRequest: (id) => axios.delete(url(`/requests/${id}/join`), config()),
        correctTopic: (id, topic) => axios.post(url(`/requests/${id}/topic`), topic, config()),
        exportRequests: (params) => axios.get(url('/requests/export'), config({ params, responseType: 'blob' })),
        // Открытые запросы по человеку из карточки — дополнить вместо второго (п. 10).
        cardOpenRequests: (cardId) => axios.get(url(`/cards/${cardId}/open_requests`), config()),
        // Настройки отделов-получателей: люди, типы запросов.
        people: () => axios.get(url('/people'), config()),
        createType: (body) => axios.post(url('/types'), body, config()),
        updateType: (id, body) => axios.patch(url(`/types/${id}`), body, config()),
        deleteType: (id) => axios.delete(url(`/types/${id}`), config()),
        reorderTypes: (body) => axios.post(url('/types/reorder'), body, config()),
        // Уведомления в Telegram — каждый включает себе сам; аналитика по запросам.
        notify: () => axios.get(url('/notify'), config()),
        saveNotify: (kinds) => axios.put(url('/notify'), { kinds }, config()),
        // Звук уведомлений: {enabled, name} — мелодия из списка сервера.
        saveSound: (sound) => axios.put(url('/notify'), { sound }, config()),
        analytics: (params) => axios.get(url('/analytics'), config({ params })),
        // params.download = 1 — ссылка, которая отдаёт файл скачиванием («Скачать» в просмотре фото).
        requestFileJson: (id, messageId, params = {}) => axios.get(url(`/requests/${id}/files/${messageId}`),
            config({ params, responseType: 'blob' })),
        // Внутренний комментарий (18.12.2026): видят суперадмины, руководитель и ООЗ, оператор нет.
        addNote: (id, body) => axios.post(url(`/requests/${id}/note`), { body }, config()),
        // Связь аккаунтов Тез с учётками (18.12.2026): свои связи и просьбы Тез, связи отдела руководителю.
        partnerLinks: (departmentId) => axios.get(url('/partner/links'),
            config({ params: departmentId ? { department_id: departmentId } : {} })),
        confirmPartnerLink: (id) => axios.post(url(`/partner/links/${id}/confirm`), {}, config()),
        declinePartnerLink: (id) => axios.post(url(`/partner/links/${id}/decline`), {}, config()),
        revokePartnerLink: (id) => axios.post(url(`/partner/links/${id}/revoke`), {}, config()),
    };
};

/* Вложение переписки. Наш файл сервер отдаёт JSON со ссылкой на хранилище, файл из
   Telegram — самим содержимым. Запрос один (blob), а что пришло — видно по типу ответа.
   Возвращает { url, revoke } — revoke обязателен для адреса из памяти. */
export const resolveRequestFile = async (api, requestId, messageId) => {
    const { data, headers } = await api.requestFileJson(requestId, messageId);
    const type = String(headers?.['content-type'] || data?.type || '');
    if (type.includes('application/json')) {
        const parsed = JSON.parse(await data.text());
        return { url: parsed.url, revoke: () => {} };
    }
    const objectUrl = URL.createObjectURL(data);
    return { url: objectUrl, revoke: () => URL.revokeObjectURL(objectUrl) };
};
