/* Запрос прямо в карточке звонка — чистая логика без React (владелец, 18.12.2026: «почему сразу нельзя
 * отправить запрос? нужно нажать запрос в L2 и дополнительно ещё что-то писать … нужно сделать, чтобы
 * перехода отдельного для составления запроса не нужно было»).
 *
 * Отдельного окна нет. Причина, которую решает другой отдел (ветка причин привязана к отделу в
 * «Настройках»), сама добавляет в карточку блок запроса: отдел и тип подставлены, поля типа — тут же.
 * Текст запроса — комментарий карточки, второй раз писать не нужно. Уходит запрос главной кнопкой
 * карточки вместе с сохранением. По причине, по которой из этой карточки запрос уже ушёл, второй
 * не предлагается. Оператор может убрать предложенный запрос и добавить свой в любой отдел.
 */
import { composerStart, saveLabel } from './cardRules.js';

export const topicKey = (topic) => `${topic.category_id}:${topic.subcategory_id ?? 0}`;

/** Причины, по которым из карточки запрос уже ушёл: ключи «основная:подтема». */
export const requestedTopicKeys = (requests = []) => new Set((requests || [])
    .filter((item) => item?.topic_category_id)
    .map((item) => `${item.topic_category_id}:${item.topic_subcategory_id ?? 0}`));

const EMPTY = { values: {}, orderNumber: '' };

/** Блоки запросов карточки: по причине, которую решает другой отдел, — если по ней запрос ещё не
 *  уходил и оператор его не убрал; потом добавленные вручную. edits — правки оператора по ключу блока
 *  (другой отдел, тип, поля, номер заказа): справочник перечитывается в фоне, правки не теряются. */
export const draftBlocks = ({
    topics = [], categories = [], destinations = [], requests = [], dismissed = [], manual = [], edits = {},
    defaultDestinationId = null,
} = {}) => {
    const done = requestedTopicKeys(requests);
    const skip = new Set(dismissed || []);
    const routed = (topics || []).flatMap((topic) => {
        const key = topicKey(topic);
        if (done.has(key) || skip.has(key)) return [];
        const start = composerStart({ destinations, topics: [topic], categories });
        if (!start.destinationId) return [];
        return [{
            key, topic, destinationId: start.destinationId, typeId: start.typeId, routedBy: start.routedBy,
            ...EMPTY, ...(edits[key] || {}),
        }];
    });
    const extra = (manual || []).filter((key) => !skip.has(key)).map((key) => ({
        key, topic: null, destinationId: defaultDestinationId ?? null, typeId: null, routedBy: '',
        ...EMPTY, ...(edits[key] || {}),
    }));
    return [...routed, ...extra];
};

/** Подпись главной кнопки карточки: есть что отправить — «Отправить и сохранить». */
export const mainButtonLabel = (blocks, card) => ((blocks || []).length ? 'Отправить и сохранить' : saveLabel(card));

/** Что уходит серверу по блоку: текст — комментарий карточки, причина — та, по которой блок. */
export const requestFields = (block, { cardId, comment, type }) => ({
    card_id: cardId,
    destination_id: block.destinationId,
    type_id: block.typeId,
    body: String(comment || '').trim(),
    order_number: String(block.orderNumber || '').trim(),
    fields: type ? JSON.stringify(block.values || {}) : '',
    topic: block.topic ? JSON.stringify({ category_id: block.topic.category_id, subcategory_id: block.topic.subcategory_id ?? null }) : '',
});
