import React, { useMemo, useState } from 'react';
import { ChevronRight } from 'lucide-react';
import { iosGroupLabel, iosInput, IosHint, IosSegmented } from '../ui/ios';
import CustomSelect from '../ui/CustomSelect';
import IosDatePicker from '../ui/DatePicker';
import { Field } from './formField';
import { PARKS_MODES, digitsOnly, toggled, withSpaces } from './promotionForm';

/* Форма акции: что дают, где и кому, срок, дополнительно.
 *
 * Порядок — как акцию называют вслух: «за 20 поездок — 5 000, подключает оператор»,
 * и только потом оговорки. Поля «Дополнительно» свёрнуты: готовый текст и заметка
 * нужны не каждой акции, а раскрытыми они растягивали бы форму вдвое.
 */

/* Кнопка списка ростом с поле ввода — та же геометрия, что у «Города» в formField. */
const selectTrigger = '[&>button]:bg-slate-100 [&>button]:px-3.5 [&>button]:py-2.5 '
    + '[&>button]:text-[14px] [&>button]:font-normal [&>button]:text-slate-900 '
    + '[&>button:hover]:bg-slate-200/70';

const chipClass = (on) => `rounded-xl px-3 py-1.5 text-[12.5px] font-medium transition active:scale-[0.98] ${
    on ? 'bg-blue-600 text-white shadow-sm' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'}`;

const Chips = ({ label, options, value, onChange }) => (
    <div role="group" aria-label={label} className="flex flex-wrap gap-1.5">
        {(options || []).map((option) => {
            const on = value.includes(option.value);
            return (
                <button
                    key={option.value}
                    type="button"
                    aria-pressed={on}
                    className={chipClass(on)}
                    onClick={() => onChange(toggled(value, option.value))}
                >
                    {option.label}
                </button>
            );
        })}
    </div>
);

const Labelled = ({ children, hint }) => (
    <span className="inline-flex items-center gap-1.5">
        {children}
        <IosHint text={hint} label={`Подробнее: ${children}`} />
    </span>
);

/* Несколько записей справочника: названия выбранных — в самой кнопке. */
const ManySelect = ({ value, items, onChange, placeholder, label, searchPlaceholder }) => {
    const options = useMemo(() => items.map((item) => ({ value: item.id, label: item.name })), [items]);
    const names = useMemo(() => new Map(items.map((item) => [String(item.id), item.name])), [items]);
    return (
        <CustomSelect
            variant="ios"
            multiple
            className={`min-w-0 ${selectTrigger}`}
            value={value}
            options={options}
            onChange={onChange}
            placeholder={placeholder}
            renderValue={(picked) => picked.map((id) => names.get(String(id))).filter(Boolean).join(', ')
                || placeholder}
            searchable={items.length > 12}
            searchPlaceholder={searchPlaceholder}
            ariaLabel={label}
        />
    );
};

export default function PromotionEditor({ draft, setDraft, parks, cities, vocabulary }) {
    const patch = (fields) => setDraft((prev) => ({ ...prev, ...fields }));
    const set = (key) => (event) => patch({ [key]: event.target.value });
    const [more, setMore] = useState(() => Boolean(draft.combinable_group || draft.driver_text_ru
        || draft.driver_text_kk || draft.operator_notes));

    return (
        <div className="space-y-5">
            <section className="space-y-3">
                <div className={iosGroupLabel}>Что дают</div>
                <Field label="Название">
                    <input className={iosInput} autoFocus maxLength={255} value={draft.title}
                           placeholder="Быстрый старт (новички)" onChange={set('title')} />
                </Field>
                <Field label="Условие">
                    <input className={iosInput} maxLength={500} value={draft.condition}
                           placeholder="Первые 20 поездок за 3 дня от подключения к акции"
                           onChange={set('condition')} />
                </Field>
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-[150px_1fr]">
                    <Field label="Сумма">
                        <div className="relative">
                            <input className={`${iosInput} pr-8 tabular-nums`} inputMode="numeric"
                                   value={withSpaces(draft.reward_amount)} placeholder="5 000"
                                   onChange={(event) => patch({ reward_amount: digitsOnly(event.target.value) })} />
                            <span className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 text-[13px] text-slate-400">₸</span>
                        </div>
                    </Field>
                    <Field label="Или словами">
                        <input className={iosInput} maxLength={500} value={draft.reward_text}
                               placeholder="7 дней без комиссии парка" onChange={set('reward_text')} />
                    </Field>
                </div>
                <Field label="Как подключиться">
                    <input className={iosInput} maxLength={500} value={draft.how_to_join}
                           placeholder="Подключает оператор парка" onChange={set('how_to_join')} />
                </Field>
                <Field label="Важно">
                    <textarea className={`${iosInput} min-h-[72px] resize-y`} maxLength={2000}
                              value={draft.description}
                              placeholder="С чем не действует, когда придут деньги"
                              onChange={set('description')} />
                </Field>
            </section>

            <section className="space-y-3">
                <div className={iosGroupLabel}>Где и кому</div>
                <Field label={<Labelled hint="«Все, кроме» — новый парк попадёт в акцию сам. «Только» — акция остаётся у выбранных.">Парки</Labelled>}>
                    <div className="space-y-2">
                        <IosSegmented ariaLabel="Парки акции" options={PARKS_MODES} value={draft.parks_mode}
                                      onChange={(parks_mode) => patch({ parks_mode })} stretch slide />
                        {draft.parks_mode !== 'all' && (
                            <ManySelect value={draft.picked_park_ids} items={parks}
                                        onChange={(picked_park_ids) => patch({ picked_park_ids })}
                                        placeholder="Выберите парки" label="Парки"
                                        searchPlaceholder="Поиск по парку…" />
                        )}
                    </div>
                </Field>
                <Field label="Города">
                    <ManySelect value={draft.city_ids} items={cities}
                                onChange={(city_ids) => patch({ city_ids })}
                                placeholder="Все города" label="Города" searchPlaceholder="Поиск по городу…" />
                </Field>
                <Field label={<Labelled hint="Ничего не выбрано — акция для всех.">Кому</Labelled>}>
                    <div className="space-y-2">
                        <Chips label="Когда пришёл водитель" options={vocabulary?.audience}
                               value={draft.audience} onChange={(audience) => patch({ audience })} />
                        <Chips label="Кто участвует" options={vocabulary?.profiles}
                               value={draft.profiles} onChange={(profiles) => patch({ profiles })} />
                    </div>
                </Field>
            </section>

            <section className="space-y-3">
                <div className={iosGroupLabel}>Срок</div>
                <div className="grid grid-cols-2 gap-3">
                    <Field label="С">
                        <IosDatePicker value={draft.valid_from} max={draft.valid_to || undefined} allowEmpty
                                       placeholder="Не указано" ariaLabel="Начало акции" className="w-full"
                                       onChange={(valid_from) => patch({ valid_from })} />
                    </Field>
                    <Field label="По">
                        <IosDatePicker value={draft.valid_to} min={draft.valid_from || undefined} allowEmpty
                                       placeholder="Без срока" ariaLabel="Окончание акции" className="w-full"
                                       onChange={(valid_to) => patch({ valid_to })} />
                    </Field>
                </div>
            </section>

            <section className="space-y-3">
                <button type="button" aria-expanded={more} onClick={() => setMore((open) => !open)}
                        className={`${iosGroupLabel} inline-flex items-center gap-1 transition hover:text-slate-700`}>
                    <ChevronRight size={13} className={`transition-transform ${more ? 'rotate-90' : ''}`} />
                    Дополнительно
                </button>
                {more && (
                    <>
                        <Field label={<Labelled hint="Акции с одинаковым словом в этом поле вместе не действуют.">Группа</Labelled>}>
                            <input className={iosInput} maxLength={64} value={draft.combinable_group}
                                   placeholder="новичок" onChange={set('combinable_group')} />
                        </Field>
                        <Field label="Текст для водителя">
                            <textarea className={`${iosInput} min-h-[72px] resize-y`} maxLength={2000}
                                      value={draft.driver_text_ru} onChange={set('driver_text_ru')} />
                        </Field>
                        <Field label="Он же на казахском">
                            <textarea className={`${iosInput} min-h-[72px] resize-y`} maxLength={2000}
                                      value={draft.driver_text_kk} onChange={set('driver_text_kk')} />
                        </Field>
                        <Field label={<Labelled hint="Видят только сотрудники. Партнёрам не отправляется.">Заметка оператору</Labelled>}>
                            <textarea className={`${iosInput} min-h-[56px] resize-y`} maxLength={2000}
                                      value={draft.operator_notes} placeholder="Где подключить в CRM"
                                      onChange={set('operator_notes')} />
                        </Field>
                    </>
                )}
            </section>
        </div>
    );
}
