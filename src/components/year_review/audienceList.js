/* «Итоги года» → «Кому показываются»: страница списка (владелец 15.12.2026: «пагинацию реализуй тоже» — в СЗоВ и ОП
 * сотни людей). Разделы идут подряд: СЗоВ, ОП, добавленные вручную; внутри раздела — порядок сервера (СВ раньше
 * операторов, по ФИО). */
export const SECTION_ORDER = ['szov', 'op', 'other'];
export const AUDIENCE_PAGE_SIZE = 50;

export function audiencePage(people, page, size = AUDIENCE_PAGE_SIZE) {
    const ordered = SECTION_ORDER.flatMap((code) => (people || []).filter((person) => person.department === code));
    const pageCount = Math.max(1, Math.ceil(ordered.length / size));
    const current = Math.min(Math.max(1, Number(page) || 1), pageCount);
    const from = (current - 1) * size;
    return {
        items: ordered.slice(from, from + size),
        page: current,
        pageCount,
        total: ordered.length,
        from: ordered.length ? from + 1 : 0,
        to: Math.min(from + size, ordered.length),
    };
}
