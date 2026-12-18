import React, { useState } from 'react';
import { Loader2, Minus, Plus } from 'lucide-react';
import { IosModal, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';
import { errorFields, errorText, shortName } from './fixedAssetsMeta';
import { ErrorNote, FIELD, FIELD_INVALID, Field } from './fixedAssetsUi';

/*
 * ТМЗ сотрудника (владелец 18.12.2026: клавиатуры, наушники и прочая мелочь «числятся за сотрудником в числовом
 * значении»): выдать — наименование, сколько штук, примечание; та же строка у человека прирастает количеством.
 * Поменять — новое количество (вернул, досчитали) и причина; 0 — «Снять всё». Ведёт бухгалтерия, история — на сервере.
 */
const COMMON_NAMES = ['Клавиатура', 'Мышь', 'Наушники', 'Камера', 'Коврик для мыши', 'Удлинитель'];
const STEP_BTN = 'grid h-10 w-10 shrink-0 place-items-center rounded-xl bg-slate-100 text-slate-700 transition hover:bg-slate-200 active:scale-[0.96] disabled:opacity-40';

export default function FaTmzForm({ open, person, row = null, api, toast, onClose, onSaved }) {
    const editing = Boolean(row);
    const [name, setName] = useState('');
    const [quantity, setQuantity] = useState(editing ? String(row.quantity) : '1');
    const [note, setNote] = useState(editing ? row.note || '' : '');
    const [reason, setReason] = useState('');
    const [saving, setSaving] = useState('');
    const [error, setError] = useState('');
    const [fields, setFields] = useState({});
    const low = editing ? 0 : 1;
    const amount = Number.parseInt(quantity, 10);
    const step = (delta) => setQuantity(String(Math.max(low, (Number.isFinite(amount) ? amount : low) + delta)));

    const save = async (override = null) => {
        setSaving(override === 0 ? 'clear' : 'save');
        setError('');
        setFields({});
        try {
            const response = editing
                ? await api.patch(`/tmz/${row.id}`, { quantity: override ?? quantity, note, reason })
                : await api.post('/tmz', { user_id: person.id, name, quantity, note });
            toast?.(editing ? (override === 0 || Number(quantity) === 0 ? `${row.name}: снято с сотрудника` : `${row.name}: количество сохранено`)
                : `${name.trim()}: выдано ${quantity} шт.`, 'success');
            onSaved(response.data.items || []);
        } catch (requestError) {
            setError(errorText(requestError, 'Не сохранилось — попробуйте ещё раз'));
            setFields(errorFields(requestError));
        } finally {
            setSaving('');
        }
    };

    return (
        <IosModal
            open={open}
            onClose={onClose}
            title={editing ? row.name : 'Выдать ТМЗ'}
            subtitle={shortName(person?.name) || ''}
            maxWidth="max-w-md"
            footer={(
                <>
                    {editing && (
                        <button type="button" className={`${iosBtnSecondary} mr-auto`} onClick={() => save(0)} disabled={Boolean(saving)}>
                            {saving === 'clear' && <Loader2 size={14} className="animate-spin" />} Снять всё
                        </button>
                    )}
                    <button type="button" className={iosBtnSecondary} onClick={onClose}>Отмена</button>
                    <button type="button" className={iosBtnPrimary} onClick={() => save()} disabled={Boolean(saving) || (!editing && !name.trim())}>
                        {saving === 'save' && <Loader2 size={14} className="animate-spin" />} {editing ? 'Сохранить' : 'Выдать'}
                    </button>
                </>
            )}
        >
            <div className="space-y-4">
                {!editing && (
                    <Field label="Наименование" required error={fields.name}>
                        <input className={`${FIELD} ${fields.name ? FIELD_INVALID : ''}`} value={name} list="tmz-name-options" autoFocus
                               placeholder="Например, Наушники" maxLength={120} onChange={(event) => setName(event.target.value)} />
                        <datalist id="tmz-name-options">
                            {COMMON_NAMES.map((item) => <option key={item} value={item} />)}
                        </datalist>
                    </Field>
                )}
                <Field label={editing ? 'Сейчас за сотрудником, шт.' : 'Сколько выдать, шт.'} required error={fields.quantity}>
                    <div className="grid items-center gap-2" style={{ gridTemplateColumns: 'auto minmax(0, 1fr) auto' }}>
                        <button type="button" className={STEP_BTN} aria-label="Меньше" onClick={() => step(-1)} disabled={!Number.isFinite(amount) || amount <= low}>
                            <Minus size={16} />
                        </button>
                        <input className={`${FIELD} text-center tabular-nums ${fields.quantity ? FIELD_INVALID : ''}`} inputMode="numeric"
                               value={quantity} aria-label="Количество, шт." onChange={(event) => setQuantity(event.target.value.replace(/[^\d]/g, '').slice(0, 4))} />
                        <button type="button" className={STEP_BTN} aria-label="Больше" onClick={() => step(1)}>
                            <Plus size={16} />
                        </button>
                    </div>
                </Field>
                <Field label="Примечание" error={fields.note}>
                    <input className={FIELD} value={note} maxLength={500} placeholder="Модель, цвет" onChange={(event) => setNote(event.target.value)} />
                </Field>
                {editing && (
                    <Field label="Причина">
                        <input className={FIELD} value={reason} maxLength={500} placeholder="Вернул, досчитали, сломались" onChange={(event) => setReason(event.target.value)} />
                    </Field>
                )}
                <ErrorNote text={error} />
            </div>
        </IosModal>
    );
}
