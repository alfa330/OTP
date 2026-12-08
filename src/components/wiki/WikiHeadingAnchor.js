/* Якорь заголовка в редакторе вики — расширение TipTap и запись якорей перед
 * сохранением. Отдельным модулем, а не внутри WikiEditor.jsx, ради проверки в
 * node на настоящей схеме ProseMirror (tests/wiki_heading_anchor.test.mjs):
 * само правило якорей — в headingAnchor.js.
 *
 * Extension — из @tiptap/react, как mergeAttributes в редакторе: @tiptap/core
 * стоит транзитивно и в package.json не заявлен.
 */
import { Extension } from '@tiptap/react';

import { headingIdEdits, normalizeHeadingId } from './headingAnchor.js';

/* Якорь заголовка (08.12.2026): ссылка «на заголовок» другой статьи ведёт по
 * нему (headingAnchor.js). Без атрибута в схеме TipTap выбрасывал id заголовка
 * при первом же открытии статьи в редакторе — то есть каждое сохранение
 * обрывало бы все ссылки на её заголовки.
 *
 * Глобальный атрибут, а не своя копия Heading: тот же приём, что у TextAlign,
 * и не нужен транзитивный @tiptap/extension-heading. keepOnSplit: false —
 * Enter посреди заголовка не должен раздать один якорь двум заголовкам; якорь
 * остаётся у первой половины, вторая получит свой при сохранении.
 */
export const WikiHeadingAnchor = Extension.create({
    name: 'wikiHeadingAnchor',
    addGlobalAttributes() {
        return [{
            types: ['heading'],
            attributes: {
                id: {
                    default: null,
                    keepOnSplit: false,
                    parseHTML: (element) => normalizeHeadingId(element.getAttribute('id')) || null,
                    renderHTML: (attributes) => (attributes.id ? { id: attributes.id } : {}),
                },
            },
        }];
    },
});

/* Метка транзакции, которая только ставит якоря: правкой текста она не
   считается — редактор по ней не помечает статью несохранённой. */
export const HEADING_ANCHOR_META = 'wikiHeadingAnchors';

/* Якоря заголовков — в документ редактора (правило — в headingAnchor.js).
 *
 * Зовётся ДВАЖДЫ, и первый раз — главный: СРАЗУ при открытии статьи, до
 * любой правки. Заголовок без якоря получает тот, что ему уже дала витрина
 * (выведенный из текста), и дальше якорь едет с заголовком: переименуй его в
 * этой же правке — якорь останется прежним, и ссылки, поставленные до неё, не
 * оборвутся. Ставь якоря только при сохранении — переименованный старый
 * заголовок получил бы якорь уже из нового текста (так и было на стенде
 * 08.12.2026: «Частые вопросы» → «Вопросы и ответы», ссылка вела в начало).
 * Второй раз — перед сохранением: заголовкам, появившимся по ходу правки.
 *
 * Мимо истории правок (⌘Z не снимает якоря) и с меткой HEADING_ANCHOR_META.
 */
export const stampHeadingIds = (editor) => {
    const edits = headingIdEdits(editor?.state?.doc);
    if (!edits.length) return;
    const { tr } = editor.state;
    edits.forEach(({ pos, id }) => tr.setNodeAttribute(pos, 'id', id));
    tr.setMeta('addToHistory', false);
    tr.setMeta(HEADING_ANCHOR_META, true);
    editor.view.dispatch(tr);
};
