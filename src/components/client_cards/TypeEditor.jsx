/* Тип запроса отдела-получателя (IC-370, п. 1 и 7): название, свои поля, обязателен ли номер
 * заказа и файл, свой срок вместо срока отдела.
 *
 * ТЗ: «для каждого типа запроса необходимо настроить свои обязательные поля, чтобы получающий
 * отдел сразу получал необходимые данные». Поле — подпись, вид (текст, число, дата, выбор из
 * списка) и «обязательное»; у выбора — варианты, по строке на вариант. Ключ поля хранит
 * сервер: переименованное поле остаётся тем же полем у старых запросов.
 *
 * Чего не хватает — красным у поля; кнопка «Сохранить» нажимается всегда.
 */
import React, { useEffect, useMemo, useState } from 'react';
import { ArrowDown, ArrowUp, Loader2, Plus, Trash2 } from 'lucide-react';

import InfoHint from '../common/InfoHint';
import CustomSelect from '../ui/CustomSelect';
import { IosModal, IosToggle, iosBtnPrimary, iosBtnSecondary, iosGroupLabel, iosInput } from '../ui/ios';
import { SLA_UNITS, errorText, joinMinutes, pickedNames, splitMinutes } from './cardRules';

const ERROR_RING = 'ring-2 ring-rose-300';

/* Срок числом и единицей; пусто — без своего срока. */
export function SlaInput({ minutes, onChange, placeholder = 'без срока', ariaLabel }) {
    const [value, setValue] = useState(() => splitMinutes(minutes).value);
    const [unit, setUnit] = useState(() => splitMinutes(minutes).unit);
    const [seen, setSeen] = useState(minutes);
    if (seen !== minutes) {
        setSeen(minutes);
        const next = splitMinutes(minutes);
        setValue(next.value);
        setUnit(next.unit);
    }
    const commit = (nextValue, nextUnit) => {
        const total = joinMinutes(nextValue, nextUnit);
        if (total !== (minutes || null)) onChange(total);
    };
    return (
        <span className="flex items-center gap-1.5">
            <input value={value} inputMode="decimal" placeholder={placeholder} aria-label={ariaLabel}
                   onChange={(event) => setValue(event.target.value)} onBlur={() => commit(value, unit)}
                   onKeyDown={(event) => { if (event.key === 'Enter') event.currentTarget.blur(); }}
                   className={`${iosInput} w-24 py-1.5 text-right tabular-nums`} />
            <CustomSelect variant="ios" value={unit} options={SLA_UNITS.map((item) => ({ value: item.value, label: item.label }))}
                          onChange={(next) => { setUnit(next); if (value) commit(value, next); }} className="w-20"
                          ariaLabel={`${ariaLabel}: единица`} />
        </span>
    );
}

const emptyField = () => ({ key: '', label: '', kind: 'text', required: false, options: [] });

export default function TypeEditor({
    open, onClose, api, destination, type = null, kinds = [], onSaved, toast, reasonOptions = [],
}) {
    const [title, setTitle] = useState('');
    const [fields, setFields] = useState([]);
    const [orderRequired, setOrderRequired] = useState(false);
    const [filesRequired, setFilesRequired] = useState(false);
    const [acceptMin, setAcceptMin] = useState(null);
    const [resolveMin, setResolveMin] = useState(null);
    const [categoryIds, setCategoryIds] = useState([]);
    const reasonNames = useMemo(() => Object.fromEntries(reasonOptions.map((option) => [option.value, option.name])), [reasonOptions]);
    const [busy, setBusy] = useState(false);
    const [tried, setTried] = useState(false);
    const [serverProblem, setServerProblem] = useState('');

    useEffect(() => {
        if (!open) return;
        setTitle(type?.title || '');
        setFields((type?.fields || []).map((field) => ({ ...field, optionsText: (field.options || []).join('\n') })));
        setOrderRequired(Boolean(type?.order_required));
        setFilesRequired(Boolean(type?.files_required));
        setAcceptMin(type?.accept_min || null);
        setResolveMin(type?.resolve_min || null);
        setCategoryIds((type?.category_ids || []).map(String));
        setTried(false);
        setServerProblem('');
    }, [open, type]);

    const setField = (index, patch) => setFields((prev) => prev.map((item, i) => (i === index ? { ...item, ...patch } : item)));
    const moveField = (index, delta) => setFields((prev) => {
        const next = [...prev];
        const target = index + delta;
        if (target < 0 || target >= next.length) return prev;
        [next[index], next[target]] = [next[target], next[index]];
        return next;
    });

    // То же, что проверит сервер (client_cards/rules.py: normalize_type_fields), — чтобы покрасить сразу.
    const problems = {};
    if (!title.trim()) problems.title = 'Напишите название типа';
    const seenLabels = new Set();
    fields.forEach((field, index) => {
        const label = field.label.trim().toLowerCase();
        if (!label) problems[`field:${index}`] = 'Напишите название поля';
        else if (seenLabels.has(label)) problems[`field:${index}`] = 'Такое поле уже есть';
        seenLabels.add(label);
        if (field.kind === 'choice') {
            const options = String(field.optionsText || '').split(/\r?\n/).map((item) => item.trim()).filter(Boolean);
            if (new Set(options.map((item) => item.toLowerCase())).size < 2) problems[`options:${index}`] = 'Нужно хотя бы два варианта';
        }
    });
    const shown = tried ? problems : {};
    const missing = Object.keys(shown).length;

    const save = async () => {
        setTried(true);
        if (Object.keys(problems).length || busy) return;
        setBusy(true);
        setServerProblem('');
        const body = {
            title: title.trim(),
            fields: fields.map((field) => ({
                key: field.key || undefined, label: field.label.trim(), kind: field.kind, required: Boolean(field.required),
                options: field.kind === 'choice'
                    ? String(field.optionsText || '').split(/\r?\n/).map((item) => item.trim()).filter(Boolean) : [],
            })),
            order_required: orderRequired, files_required: filesRequired,
            accept_min: acceptMin, resolve_min: resolveMin,
            category_ids: categoryIds.map(Number),
        };
        try {
            const { data } = type
                ? await api.updateType(type.id, body)
                : await api.createType({ ...body, destination_id: destination.id });
            toast(type ? 'Тип запроса сохранён' : 'Тип запроса добавлен', 'success');
            onSaved(data);
            onClose();
        } catch (error) {
            setServerProblem(errorText(error, 'Тип не сохранился'));
        } finally {
            setBusy(false);
        }
    };

    const kindOptions = kinds.length ? kinds : [{ value: 'text', label: 'Текст' }];
    return (
        <IosModal open={open} onClose={busy ? () => {} : onClose} maxWidth="max-w-2xl"
                  title={type ? `Тип запроса «${type.title}»` : 'Новый тип запроса'}
                  subtitle={destination ? `Отдел «${destination.title}»` : ''}
                  footer={(
                      <div className="flex items-center justify-end gap-2">
                          {missing > 0 && <span className="mr-auto text-[12.5px] font-medium text-rose-600">Не хватает: {missing}</span>}
                          <button type="button" onClick={onClose} disabled={busy} className={iosBtnSecondary}>Отмена</button>
                          <button type="button" onClick={save} disabled={busy} className={iosBtnPrimary}>
                              {busy && <Loader2 size={15} className="animate-spin" />} Сохранить
                          </button>
                      </div>
                  )}>
            <div className="space-y-5">
                <div className="space-y-1.5">
                    <div className={iosGroupLabel}>Название</div>
                    <input value={title} onChange={(event) => setTitle(event.target.value)} maxLength={160} autoFocus
                           placeholder="Например, «Возврат средств»" className={`${iosInput} ${shown.title ? ERROR_RING : ''}`} />
                    {shown.title && <p className="px-1 text-[12px] text-rose-600">{shown.title}</p>}
                </div>

                <div className="space-y-1.5">
                    <div className={`${iosGroupLabel} flex items-center`}>
                        <span>Поля запроса</span>
                        <InfoHint side="left" className="ml-1.5 align-middle"
                                  text="Что оператор заполняет при этом типе запроса. Обязательное поле не даст отправить запрос пустым. Клиент, телефон, город, автор и время подставляются сами — их заводить не нужно." />
                    </div>
                    {fields.length > 0 && (
                        <div className="space-y-2">
                            {fields.map((field, index) => (
                                <div key={field.key || `new-${index}`} className="space-y-1.5 rounded-xl bg-slate-50 p-2.5 ring-1 ring-slate-200/70">
                                    <div className="flex flex-wrap items-center gap-2">
                                        <input value={field.label} onChange={(event) => setField(index, { label: event.target.value })}
                                               maxLength={80} placeholder="Название поля" aria-label="Название поля"
                                               className={`${iosInput} min-w-0 flex-1 bg-white py-1.5 ${shown[`field:${index}`] ? ERROR_RING : ''}`} />
                                        <CustomSelect variant="ios" value={field.kind} options={kindOptions} className="w-44"
                                                      onChange={(kind) => setField(index, { kind })} ariaLabel="Вид поля" />
                                        <label className="flex items-center gap-2 text-[12.5px] text-slate-600">
                                            <IosToggle checked={Boolean(field.required)} ariaLabel="Обязательное поле"
                                                       onChange={(required) => setField(index, { required })} />
                                            Обязательное
                                        </label>
                                        <span className="flex items-center">
                                            <button type="button" disabled={index === 0} onClick={() => moveField(index, -1)} aria-label="Выше"
                                                    className="grid h-7 w-7 place-items-center rounded-lg text-slate-400 hover:bg-white disabled:opacity-30"><ArrowUp size={14} /></button>
                                            <button type="button" disabled={index === fields.length - 1} onClick={() => moveField(index, 1)} aria-label="Ниже"
                                                    className="grid h-7 w-7 place-items-center rounded-lg text-slate-400 hover:bg-white disabled:opacity-30"><ArrowDown size={14} /></button>
                                            <button type="button" onClick={() => setFields((prev) => prev.filter((_, i) => i !== index))}
                                                    aria-label={`Убрать поле «${field.label || 'без названия'}»`}
                                                    className="grid h-7 w-7 place-items-center rounded-lg text-slate-400 hover:bg-rose-50 hover:text-rose-600"><Trash2 size={13} /></button>
                                        </span>
                                    </div>
                                    {shown[`field:${index}`] && <p className="px-1 text-[12px] text-rose-600">{shown[`field:${index}`]}</p>}
                                    {field.kind === 'choice' && (
                                        <>
                                            <textarea value={field.optionsText || ''} rows={3} aria-label="Варианты выбора"
                                                      onChange={(event) => setField(index, { optionsText: event.target.value })}
                                                      placeholder="Варианты — по строке на вариант"
                                                      className={`${iosInput} resize-y bg-white py-1.5 ${shown[`options:${index}`] ? ERROR_RING : ''}`} />
                                            {shown[`options:${index}`] && <p className="px-1 text-[12px] text-rose-600">{shown[`options:${index}`]}</p>}
                                        </>
                                    )}
                                </div>
                            ))}
                        </div>
                    )}
                    <button type="button" onClick={() => setFields((prev) => [...prev, emptyField()])} className={iosBtnSecondary}>
                        <Plus size={14} /> Поле
                    </button>
                </div>

                <div className="space-y-1.5">
                    <div className={`${iosGroupLabel} flex items-center`}>
                        <span>Ветки причин</span>
                        <InfoHint side="left" className="ml-1.5 align-middle"
                                  text="Оператор выбрал в карточке звонка причину из этой ветки — окно запроса само выберет этот тип и его отдел. Например, «Запрос → L2 (ООЗ) → Финансовые запросы»." />
                    </div>
                    <CustomSelect variant="ios" multiple searchable value={categoryIds} options={reasonOptions}
                                  renderValue={(values) => pickedNames(values, reasonOptions, reasonNames) || 'Не выбраны'}
                                  placeholder="Не выбраны" disabled={busy || !reasonOptions.length}
                                  onChange={(ids) => setCategoryIds(ids.map(String))} ariaLabel="Ветки причин типа" />
                </div>

                <div className="space-y-2">
                    <div className={iosGroupLabel}>Ещё обязательно</div>
                    <label className="flex items-center justify-between gap-3 text-[13.5px] text-slate-800">
                        <span>Номер заказа</span>
                        <IosToggle checked={orderRequired} onChange={setOrderRequired} ariaLabel="Номер заказа обязателен" />
                    </label>
                    <label className="flex items-center justify-between gap-3 text-[13.5px] text-slate-800">
                        <span>Файл или скриншот</span>
                        <IosToggle checked={filesRequired} onChange={setFilesRequired} ariaLabel="Файл обязателен" />
                    </label>
                </div>

                <div className="space-y-2">
                    <div className={`${iosGroupLabel} flex items-center`}>
                        <span>Свой срок</span>
                        <InfoHint side="left" className="ml-1.5 align-middle"
                                  text="Пусто — как у отдела. Заполненный срок заменяет срок отдела для запросов этого типа." />
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-3 text-[13.5px] text-slate-800">
                        <span>Принять в работу за</span>
                        <SlaInput minutes={acceptMin} onChange={setAcceptMin} placeholder="как у отдела" ariaLabel="Принять за" />
                    </div>
                    <div className="flex flex-wrap items-center justify-between gap-3 text-[13.5px] text-slate-800">
                        <span>Решить за</span>
                        <SlaInput minutes={resolveMin} onChange={setResolveMin} placeholder="как у отдела" ariaLabel="Решить за" />
                    </div>
                </div>
                {serverProblem && <div className="rounded-xl bg-rose-50 px-3 py-2 text-[12.5px] text-rose-700 ring-1 ring-rose-100">{serverProblem}</div>}
            </div>
        </IosModal>
    );
}
