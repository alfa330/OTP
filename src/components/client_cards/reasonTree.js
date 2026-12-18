/* Дерево причин для выбора в карточке звонка — чистая логика без React (владелец, 18.12.2026: «выбор
 * категорий нужно сделать более удобным, … выходит всё сразу, это не так удобно»). Дерево не
 * раскрывается целиком: на экране один уровень, остальное — по нажатию или поиском по всем уровням
 * сразу.
 *
 * Узел — { id, title, children }. Путь — id узлов от основной причины вниз. Выбирается самый
 * глубокий уровень ветки — как и раньше (cardRules.toggleTopic получает ветку узлов).
 */
import { PATH_SEPARATOR } from './cardRules.js';

export const childrenOf = (node) => (Array.isArray(node?.children) ? node.children : []);
export const isLeaf = (node) => childrenOf(node).length === 0;

/** Узлы вдоль пути от корня: [основная, подтема, …]. Обрывается на первом id, которого уже нет в дереве. */
export const nodesAlong = (tree, ids = []) => {
    const out = [];
    let level = tree || [];
    for (const id of ids || []) {
        const node = level.find((item) => Number(item.id) === Number(id));
        if (!node) break;
        out.push(node);
        level = childrenOf(node);
    }
    return out;
};

/** Путь, который ещё есть в дереве (справочник перечитывается в фоне — ветку могли скрыть). */
export const livePath = (tree, ids = []) => nodesAlong(tree, ids).map((node) => node.id);

/** Уровень на экране: подтемы последнего узла пути, в начале — основные причины. */
export const levelAt = (tree, ids = []) => {
    const nodes = nodesAlong(tree, ids);
    return nodes.length ? childrenOf(nodes[nodes.length - 1]) : (tree || []);
};

/** Все причины, которые выбираются, с веткой: [{ branch: [узлы], label: «А → Б → В» }]. */
export const leavesOf = (tree, parents = []) => (tree || []).flatMap((node) => {
    const branch = [...parents, node];
    return isLeaf(node)
        ? [{ branch, label: branch.map((item) => item.title).join(PATH_SEPARATOR) }]
        : leavesOf(childrenOf(node), branch);
});

const words = (query) => String(query || '').toLowerCase().replace(/ё/g, 'е').split(/\s+/).filter(Boolean);
const plain = (text) => String(text || '').toLowerCase().replace(/ё/g, 'е');

/** Поиск по всем уровням: причина подходит, если каждое слово есть где-то в её ветке. Сначала —
 *  где слова в названии самой причины, потом — где только в ветке; внутри — по алфавиту. */
export const searchLeaves = (tree, query, limit = 30) => {
    const needles = words(query);
    if (!needles.length) return [];
    return leavesOf(tree)
        .map((item) => {
            const path = plain(item.label);
            if (!needles.every((needle) => path.includes(needle))) return null;
            const own = plain(item.branch[item.branch.length - 1].title);
            return { ...item, own: needles.every((needle) => own.includes(needle)) };
        })
        .filter(Boolean)
        .sort((a, b) => Number(b.own) - Number(a.own) || a.label.localeCompare(b.label, 'ru'))
        .slice(0, limit);
};

/** Куски строки с отметкой совпадения — подсветить найденное: [{ text, hit }]. */
export const markMatches = (text, query) => {
    const source = String(text || '');
    const needles = words(query);
    if (!needles.length || !source) return [{ text: source, hit: false }];
    const lower = plain(source);
    const hits = new Array(source.length).fill(false);
    needles.forEach((needle) => {
        let at = lower.indexOf(needle);
        while (at !== -1) {
            for (let i = at; i < at + needle.length; i += 1) hits[i] = true;
            at = lower.indexOf(needle, at + needle.length);
        }
    });
    const parts = [];
    for (let i = 0; i < source.length; i += 1) {
        const last = parts[parts.length - 1];
        if (last && last.hit === hits[i]) last.text += source[i];
        else parts.push({ text: source[i], hit: hits[i] });
    }
    return parts;
};
