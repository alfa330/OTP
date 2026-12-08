/* Какие статьи предлагает окно «Ссылка на статью» (ArticlePicker.jsx).
 *
 * Только опубликованные. Владелец 08.12.2026: «черновики и архивные не
 * показывать». Слова — по корзинам самой вики (wiki/schema.py,
 * ARTICLE_BUCKETS): «Черновики» — это draft, on_approval и
 * requires_verification, «Архив» — archived и expired; ссылка остаётся на то,
 * что лежит в корзине «Статьи», то есть published. Смысл тот же, что у
 * читателя: черновик он открыть не может (ссылка дала бы «Статья не найдена»),
 * архивная статья из витрины убрана. Раньше окно показывало всё с плашкой
 * статуса — и предлагало ссылку, которая у читателя не открылась бы.
 *
 * Уже стоящие в текстах ссылки на черновики правило не трогает: оно решает,
 * что ПРЕДЛОЖИТЬ, а не что разрешено хранить.
 *
 * Чистый модуль без React — правило проверяется в node
 * (tests/wiki_heading_anchor.test.mjs).
 */
import { normalizeText } from './searchText.js';

// Потолок списка: больше полусотни строк окно не рисует — уточняют запрос.
export const LINK_TARGET_LIMIT = 50;

/** Можно ли предложить ссылку на статью. Саму правимую — нет: ссылка статьи
 *  на себя не значит ничего ни в «Связанных материалах», ни в обратных
 *  ссылках, и сервер её отбросит (edit.link_content_articles). */
export const isLinkTarget = (row, currentId = null) => (
    !!row?.slug && row.status === 'published' && row.id !== currentId);

/* Поиск по названию и по слагу — по слагу потому, что статьи из старой вики
   люди помнят именно по нему. */
const matches = (row, needle) => normalizeText(`${row.title} ${row.slug}`).includes(needle);

/** Строки окна по запросу: { rows, onlyHidden }.
 *
 * onlyHidden — по запросу нашлись ТОЛЬКО скрытые статьи (черновик, архив).
 * Тогда окно говорит «среди опубликованных ничего», а не просто «ничего не
 * нашлось»: автор, набравший название своего черновика, иначе решил бы, что
 * поиск сломан.
 */
export const linkTargetRows = (articles, currentId = null, query = '', limit = LINK_TARGET_LIMIT) => {
    const list = Array.isArray(articles) ? articles : [];
    const pool = list.filter((row) => isLinkTarget(row, currentId));
    const needle = normalizeText(query).trim();
    if (!needle) return { rows: pool.slice(0, limit), onlyHidden: false };
    const rows = pool.filter((row) => matches(row, needle)).slice(0, limit);
    const onlyHidden = !rows.length && list.some((row) => (
        row?.slug && row.id !== currentId && !isLinkTarget(row, currentId) && matches(row, needle)));
    return { rows, onlyHidden };
};
