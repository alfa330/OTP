/* Путь статьи над её заголовком: «Таксопарки › Общий отдел › Общий сотрудник».
 *
 * Просьба владельца 01.12.2026: «нужно сделать так, чтобы был виден путь к
 * файлу, то есть как мы сюда попали». До этого шапка статьи говорила только
 * статус и тип, а где статья лежит, знало одно окно «Расположение» — и то
 * редакторам.
 *
 * Путь строится по ДЕРЕВУ ВИТРИНЫ — тем же разделам, из которых собрано
 * оглавление справа на главной: живые и открытые этому человеку. Это не
 * ограничение ради простоты, а граница. «Где лежит статья целиком» — сведение
 * для редакторов (решение 06.10.2026, окно «Расположение»), а путь в шапке
 * видит каждый читатель, поэтому называет он только то, что этот читатель и так
 * видит в своём оглавлении. Чужой раздел, где статья лежит заодно, в путь не
 * попадёт никогда. И второе следствие: каждое звено пути есть в оглавлении, так
 * что нажатие на звено находит раздел там (WikiLibrary: revealSection).
 *
 * Статья бывает в нескольких разделах сразу. Тогда путь — тот, КАКИМ ПРИШЛИ:
 * раздел, из которого статью открыли в оглавлении или в каталоге (via). Нет
 * его — открыли поиском, ссылкой, с полки «Недавнее», — первый раздел в
 * порядке оглавления, чтобы у одной статьи путь не прыгал от захода к заходу.
 *
 * Модуль чистый и без React: правила проверяются тестом без браузера
 * (tests/wiki_article_place.test.mjs).
 */
import { sectionAncestors } from './sectionPicker.js';

/* Место раздела в оглавлении — номера звеньев его пути в списке. Список
   приходит в порядке «пространство, место в ветке» (wiki/structure.py:
   list_sections), а оглавление обходит ветку за веткой в том же порядке
   (WikiLibrary: tree), поэтому сравнение таких ключей слева направо и есть
   порядок строк оглавления. Пространство — первым звеном: у витрины без
   выбранного пространства в одном списке их несколько. */
const orderKey = (list, spaces, chain) => {
    const space = spaces.findIndex((sp) => sp.id === chain[0].space_id);
    return [space === -1 ? spaces.length : space, ...chain.map((s) => list.indexOf(s))];
};

const compareKeys = (a, b) => {
    for (let i = 0; i < Math.min(a.length, b.length); i += 1) {
        if (a[i] !== b[i]) return a[i] - b[i];
    }
    return a.length - b.length;
};

/**
 * Путь статьи: { space, sections } или null.
 *
 * sectionIds — разделы статьи (article.section_ids);
 * sections   — дерево витрины (живые разделы, открытые этому человеку);
 * spaces     — пространства того же ответа /structure;
 * via        — раздел, через который статью открыли, если он известен.
 *
 * sections пути идут от верхнего раздела к разделу статьи. Раздел, чей родитель
 * человеку не виден, начинает путь сам — ровно так он стоит и в оглавлении
 * (там такой раздел поднимается в корень пространства). null — ни один раздел
 * статьи в дереве витрины не виден: статья открыта персональным правилом,
 * гостевой выдачей или лежит в соседнем пространстве. Тогда пути нет вовсе —
 * придуманный путь хуже никакого.
 */
export function articlePlace(sectionIds, sections, spaces = [], via = null) {
    const list = sections || [];
    const own = new Set((sectionIds || []).map(String));
    const candidates = list.filter((s) => own.has(String(s.id)));
    if (!candidates.length) return null;

    const preferred = via === null || via === undefined ? null
        : candidates.find((s) => String(s.id) === String(via));
    const spaceList = spaces || [];
    const chain = preferred
        ? sectionAncestors(list, preferred.id)
        : candidates
            .map((s) => sectionAncestors(list, s.id))
            .sort((a, b) => compareKeys(orderKey(list, spaceList, a),
                                        orderKey(list, spaceList, b)))[0];
    if (!chain.length) return null;
    return {
        space: spaceList.find((sp) => sp.id === chain[0].space_id) || null,
        sections: chain,
    };
}

/** Звенья пути для экрана: пространство, затем разделы. Пространство без
 *  имени (ответ /structure ещё не пришёл целиком) звеном не становится. */
export function placeCrumbs(place) {
    if (!place) return [];
    return [
        ...(place.space?.name
            ? [{ key: `space-${place.space.id}`, label: place.space.name, spaceId: place.space.id, sectionId: null }]
            : []),
        ...place.sections.map((section) => ({
            key: `section-${section.id}`,
            label: section.name,
            spaceId: section.space_id,
            sectionId: section.id,
        })),
    ];
}
