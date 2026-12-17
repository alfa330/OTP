/* Акция справочника: черновик формы, тело запроса и подписи в списке.
 *
 * Чистая логика без React — её гоняет tests/wiki_promotion_form.test.mjs. Проверка
 * черновика повторяет серверную (wiki/promotions.py: issue) словами той же формы:
 * кнопка «Сохранить» гаснет с причиной рядом, а не отвечает отказом после нажатия.
 * Последнее слово всё равно за сервером.
 */

export const PARKS_MODES = [
    { value: 'all', label: 'Все' },
    { value: 'except', label: 'Все, кроме' },
    { value: 'only', label: 'Только' },
];

export const emptyPromotion = () => ({
    title: '', condition: '', reward_amount: '', reward_text: '', how_to_join: '',
    description: '', parks_mode: 'all', picked_park_ids: [], city_ids: [],
    audience: [], profiles: [], valid_from: '', valid_to: '', combinable_group: '',
    driver_text_ru: '', driver_text_kk: '', operator_notes: '',
});

/* Запись из справочника → черновик: поля формы не знают слова null. */
export const draftFromPromotion = (promo) => {
    const draft = { id: promo.id };
    Object.entries(emptyPromotion()).forEach(([key, blank]) => {
        draft[key] = Array.isArray(blank) ? [...(promo[key] || [])] : (promo[key] ?? blank);
    });
    draft.reward_amount = promo.reward_amount == null ? '' : String(promo.reward_amount);
    return draft;
};

const text = (value) => String(value ?? '').trim() || null;

export const promotionPayload = (draft) => ({
    title: draft.title.trim(),
    condition: text(draft.condition),
    reward_amount: draft.reward_amount === '' ? null : Number(draft.reward_amount),
    reward_text: text(draft.reward_text),
    how_to_join: text(draft.how_to_join),
    description: text(draft.description),
    parks_mode: draft.parks_mode,
    /* «Все» — без списка: выбранное раньше осталось бы в базе и вернулось бы, когда
       режим переключат обратно, — уже забытым. */
    picked_park_ids: draft.parks_mode === 'all' ? [] : draft.picked_park_ids.map(Number),
    city_ids: draft.city_ids.map(Number),
    audience: draft.audience,
    profiles: draft.profiles,
    starts_at: draft.valid_from || null,
    ends_at: draft.valid_to || null,
    combinable_group: text(draft.combinable_group),
    driver_text_ru: text(draft.driver_text_ru),
    driver_text_kk: text(draft.driver_text_kk),
    operator_notes: text(draft.operator_notes),
});

/* Что мешает сохранить — строкой, как parkDraftIssue. */
export const promotionDraftIssue = (draft) => {
    if (!draft) return null;
    if (!draft.title.trim()) return 'Укажите название';
    if (!draft.condition.trim()) return 'Напишите, что сделать водителю';
    if (draft.reward_amount === '' && !draft.reward_text.trim()) return 'Укажите награду';
    if (draft.parks_mode !== 'all' && draft.picked_park_ids.length === 0) return 'Выберите парки';
    if (draft.valid_from && draft.valid_to && draft.valid_to < draft.valid_from) {
        return 'Окончание раньше начала';
    }
    return null;
};

/* Сумма в поле — цифрами, на глаз — разрядами: «5000» и «50000» путают. */
export const digitsOnly = (value) => String(value ?? '').replace(/\D/g, '').slice(0, 10);
export const withSpaces = (value) => digitsOnly(value).replace(/\B(?=(\d{3})+(?!\d))/g, '\u00a0');

const dmy = (iso) => (iso ? `${iso.slice(8, 10)}.${iso.slice(5, 7)}.${iso.slice(2, 4)}` : null);

export const periodPhrase = (promo) => {
    const from = dmy(promo.valid_from);
    const to = dmy(promo.valid_to);
    if (from && to) return `${from} – ${to}`;
    if (to) return `по ${to}`;
    return from ? `с ${from}` : null;
};

/* Сумма и слова — порознь: сумму в списке выделяют, а длинную награду словами — нет. */
export const rewardParts = (promo) => ({
    amount: promo.reward_amount == null ? null : `${withSpaces(promo.reward_amount)}\u00a0₸`,
    words: promo.reward_text || null,
});

export const rewardPhrase = (promo) => {
    const { amount, words } = rewardParts(promo);
    return [amount, words].filter(Boolean).join(' ');
};

/* Парки одной строкой. Больше трёх названий — числом: «Только 12 парков» читается
   быстрее перечня, а сам перечень есть в форме. */
export const parksPhrase = (promo, names) => {
    const picked = (promo.picked_park_ids || []).map((id) => names[id]).filter(Boolean);
    if (promo.parks_mode === 'all' || (promo.parks_mode === 'except' && !picked.length)) return 'Все парки';
    const listed = picked.length > 3 ? null : picked.join(', ');
    if (promo.parks_mode === 'except') return `Все, кроме ${listed || `${picked.length} парков`}`;
    return picked.length ? `Только ${listed || `${picked.length} парков`}` : 'Парки в архиве';
};

export const whomPhrase = (promo, vocabulary) => {
    const label = (field) => (promo[field] || [])
        .map((code) => (vocabulary?.[field] || []).find((item) => item.value === code)?.label)
        .filter(Boolean).join(', ');
    return [label('audience'), label('profiles')].filter(Boolean).join(' · ');
};

/* Вкладки списка. «Архив» собирает закончившиеся и убранные: для того, кто правит
   справочник, это одно — то, что уже не действует. */
export const promotionTabs = (items, canManage) => {
    const count = (states) => (items || []).filter((item) => states.includes(item.state)).length;
    return [
        { value: 'running', label: 'Действуют', count: count(['running']) },
        { value: 'planned', label: 'Скоро', count: count(['planned']) },
        canManage && { value: 'past', label: 'Архив', count: count(['finished', 'archived']) },
    ].filter(Boolean);
};

export const promotionsOf = (items, tab, query = '') => {
    const states = tab === 'past' ? ['finished', 'archived'] : [tab];
    const needle = query.trim().toLowerCase();
    return (items || []).filter((item) => states.includes(item.state)
        && (!needle || `${item.title} ${item.condition || ''} ${item.reward_text || ''}`
            .toLowerCase().includes(needle)));
};

export const toggled = (list, value) => (list.includes(value)
    ? list.filter((item) => item !== value) : [...list, value]);
