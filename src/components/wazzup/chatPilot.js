import { compareMessageTime } from './messageTime.js';

// Keep loaded history while applying webhook updates, including edits/deletions.
const STATUS_ORDER ={ queued: 0, pending: 0, sent: 1, error: 2, delivered: 3, read: 4 };

// Статус доставки не откатывается: опоздавшее «доставлено» не гасит «прочитано».
export const laterStatus = (current, next) => ((STATUS_ORDER[current] ?? -1) > (STATUS_ORDER[next] ?? -1) ? current : next);

// Каналы, которые обрабатываются отдельно (wazzup/pilot.py EXCLUDED_CHANNELS).
export const GLOBAL_CHANNEL_IDS = new Set([
    '99df6893-fb6b-4e1d-a78e-9e6e6b37abb2',
    'a4bccb5e-5d41-483d-b7c1-a1079685577d',
    // +77008541777 «Департамент»: как Global, отвечает Syntony (владелец, 30.10.2026).
    '33bc674a-727f-4e2d-b350-da1832ecfdd5',
    // +77470943333 iTaxi и +77001551199 Salam Taxi: так же (владелец, 04.11.2026).
    '771c4257-4f8f-45fb-8c6c-08b61ea7e7f5',
    '34da6a88-2b9c-4c5a-be8d-072e89bfd440',
    // Ещё 11 номеров второго списка Syntony (владелец, 04.11.2026): Global …1230, iTaxi …0880,
    // Jana Taxi …1372, Qazaq …9671, Аманат …2629, «Департамент» …7692, Достойный …6032,
    // Ноль …4569, Тенге …9716, «Центр регистрации» …1223, Честный …0602.
    'b88e8d3a-f3f4-4854-bbc8-076a0924d118',
    'ee3372c2-f15f-4ace-8176-dba1a3838bb3',
    '24ea28f0-ba8a-4be7-a9b9-6253ff3d39ef',
    '7fede3da-b56a-4af4-918f-092145066b61',
    '9f6271c6-5ef7-4687-a196-de82a4c2dc8f',
    'e28a8bf4-49e4-46c5-a915-23123439a4fc',
    'e24b4922-14f9-4fa3-8730-e5d804869f7e',
    '56701573-92a4-4121-af25-9be630900778',
    'c0055888-ab4a-4bd1-ab54-44fa8342202b',
    'c4e9f91a-5a3c-4110-8319-345ce0229650',
    'ec4209b1-c0f6-4cdd-9037-9ee18c34206d',
    // JANA TAXI, WABA …3322 (владелец, 05.11.2026).
    '34403077-8ba8-4bb0-8c1e-576c0ce0db8e',
]);

export const pilotChatKey = (account, chat) => chat
    ? JSON.stringify([account, chat.channelId, chat.chatId]) : '';

/* Аккаунты с режимом обработки (wazzup/accounts.py: PROCESSING_ACCOUNTS): «Верификаторы» и
   «Чаты Тез» (ChatApp, 18.12.2026). Писать, «ждут ответа», заметки и «печатает» есть только у них. */
export const PROCESSING_ACCOUNTS = Object.freeze(['op', 'tez']);
export const isProcessingAccount = (account) => PROCESSING_ACCOUNTS.includes(account);

export const pilotDraftStorageKey = (chat, account = 'op') => `icore.wazzup.pilot.draft.${pilotChatKey(account, chat)}`;

export const newClientMessageId = () => {
    if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
    const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = Array.from(bytes, (byte) => byte.toString(16).padStart(2, '0')).join('');
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
};

// Состояние очереди (sendQueue.js) → значок пузыря: до ответа сервера и пока
// Wazzup не сообщил «отправлено» — одни и те же часы, как в WhatsApp.
const OUTBOX_STATUS = { queued: 'queued', sending: 'queued', checking: 'queued', sent: 'pending',
    failed: 'failed', unknown: 'unknown' };

const attachmentType = (mime) => {
    const kind = String(mime || '').split('/')[0];
    return ['image', 'video', 'audio'].includes(kind) ? kind : 'document';
};

/* Свои ещё не подтверждённые архивом сообщения — пока не придёт строка архива
   той же отправки. Узнаём её по messageId (после ответа сервера) или по
   clientMessageId (строка может прийти по SSE раньше ответа). Сообщение в пути
   закреплено в конце ленты (pinned): оно новее загруженной истории, и порядок —
   порядок набора, часы браузера не важны. Сбой (failed/unknown) встаёт на своё
   время среди остальных — иначе вчерашний отказ висел бы под сегодняшней
   перепиской. */
export const outboxMessages = (thread, outbox) => {
    if (!thread || !outbox?.length) return [];
    const ids = new Set();
    const clientIds = new Set();
    for (const message of thread) {
        ids.add(message.messageId);
        if (message.clientMessageId) clientIds.add(message.clientMessageId);
    }
    return outbox
        .filter((item) => !clientIds.has(item.clientMessageId) && !(item.messageId && ids.has(item.messageId)))
        .sort((a, b) => String(a.createdAt).localeCompare(String(b.createdAt)))
        .map((item) => ({
            messageId: `local:${item.clientMessageId}`, clientMessageId: item.clientMessageId,
            dt: item.createdAt, isEcho: true, type: item.attachment ? attachmentType(item.attachment.mime) : 'text',
            text: item.displayText || '', authorName: item.authorName || null, authorId: null,
            status: item.state === 'sent' && item.deliveryStatus
                ? item.deliveryStatus : OUTBOX_STATUS[item.state] || 'queued',
            replyToMessageId: item.replyToMessageId || null,
            replyText: item.reply?.text || null, replyAuthorName: item.reply?.authorName || null,
            local: { state: item.state, error: item.error || '', pinned: !['failed', 'unknown'].includes(item.state),
                checkInFlight: Boolean(item.checkInFlight), checkedAt: item.checkedAt,
                candidates: item.candidates || [],
                editable: item.state === 'failed' && !item.attachmentId && item.text === item.displayText },
        }));
};

export const classifyPilotSendFailure = (error) => {
    const response = error?.response;
    const data = response?.data || {};
    // Only an explicit rejection lets the operator edit and start a new send.
    // Timeouts and unknown server results keep the original idempotency key.
    const unknown = data.state === 'unknown' || (data.state !== 'failed'
        && (!response || response.status >= 500 || [408, 409, 425].includes(response.status)));
    return {
        state: unknown ? 'unknown' : 'failed',
        message: typeof data.error === 'string' ? data.error
            : unknown ? 'Ответ сервера не получен. Проверьте отправку, прежде чем писать снова.'
                : 'Сообщение не отправлено. Проверьте текст и попробуйте ещё раз.',
    };
};

export const mergePilotMessages = (previous = [], incoming = []) => {
    const byId = new Map((previous || []).map((message) => [message.messageId, message]));
    for (const message of incoming || []) {
        if (!message?.messageId) continue;
        const old = byId.get(message.messageId);
        const merged = { ...old, ...message };
        // A stale snapshot must not turn a read receipt back into "sent".
        if (old && (STATUS_ORDER[old.status] ?? -1) > (STATUS_ORDER[message.status] ?? -1)) {
            merged.status = old.status;
        }
        byId.set(message.messageId, merged);
    }
    return [...byId.values()].sort(compareMessageTime);
};

// SSE can split a line or a UTF-8 character between network chunks. The caller
// decodes bytes with TextDecoder({stream:true}); this parser retains partial frames.
export const splitPilotEvents = (input) => {
    const frames = [];
    let buffer = input;
    let boundary;
    while ((boundary = /\r?\n\r?\n/.exec(buffer))) {
        const raw = buffer.slice(0, boundary.index);
        buffer = buffer.slice(boundary.index + boundary[0].length);
        let event = 'message';
        let id = null;
        const data = [];
        for (const line of raw.split(/\r?\n/)) {
            if (line.startsWith('event:')) event = line.slice(6).trim();
            else if (line.startsWith('id:')) id = line.slice(3).trim();
            else if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''));
        }
        if (data.length || raw.includes(': connected')) frames.push({ event, id, data: data.join('\n') });
    }
    return { frames, buffer };
};
