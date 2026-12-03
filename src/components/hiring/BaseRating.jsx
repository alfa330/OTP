import React, { useEffect, useState } from 'react';
import { Check, Pencil, Plus, ThumbsDown, ThumbsUp, X } from 'lucide-react';
import { IosHint, IosModal, iosBtnGhost, iosBtnPrimary, iosBtnSecondary, iosGroupLabel, iosInput } from '../ui/ios';
import { FIELD, Label } from './hiringUi';
import { hhBaseName, hhRatingBody, hhRatingChoices, hhRatingIssue, hhRatingNeedsWords, hhReasonGroups } from './hiringMeta';

/*
 * Оценка рекрутера в «Базе hh» (задача IC-5, 01.12.2026: «Добавить возможность оценки каждого отобранного резюме:
 * Подходит; Не подходит — с обязательным полем для указания причины отклонения»; владелец: «лайк и дизлайк с
 * описанием, это нужно потому что бот все ещё иногда может давать высокий балл не подходящим кандидатам»).
 *
 * «Подходит» — одним нажатием (повторное снимает), комментарий к нему — по желанию, в окне резюме. «Не подходит» —
 * окно с причинами: одна или несколько из списка или своими словами, «Другое» — только словами. Список — у каждой
 * вакансии свой (владелец 03.12.2026: «Почему в причине не подходит нельзя указать каждой вакансии свои? Потому что
 * сейчас это делается через настройки что не удобно, так же там нельзя задать свои про возраст но это важная часть +
 * можно ли выбрать сразу несколько видов не подходит?»): руководитель добавляет причину прямо в окне («+ Своя
 * причина») и правит список вакансии в окне «Причины» — свои переименовать или убрать, общие из «Настройки → Причины»
 * скрыть у этой вакансии. Причины о возрасте и поле можно; бот на них не учится (задача IC-5), они — для статистики.
 */

const CHIP_SHAPE = 'inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-[13px] font-medium transition active:scale-[0.98]';
const CHIP = `${CHIP_SHAPE} ring-1`;
const CHIP_OFF = 'bg-white text-slate-700 ring-slate-200 hover:bg-slate-50';
const CHIP_ON = 'bg-blue-50 text-blue-700 ring-blue-200';
// «+ Своя причина» — пунктиром, без ring у CHIP: две ring-* у одного элемента спорят порядком в CSS.
const CHIP_ADD = `${CHIP_SHAPE} border border-dashed border-slate-300 bg-white py-[7px] text-slate-500 hover:border-blue-300 hover:text-blue-700`;

export const PERSONAL_HINT = 'Причины про возраст и пол видны в «Статистике», но бот на них не учится — он уточняет отбор '
    + 'только по профессиональным. Возраст и пол кандидатов, которых ищет hh, задают фильтры поиска.';

/** Строка «новая причина»: поле и «Добавить»; onAdd(текст) — промис, после успеха поле пустеет. */
const AddReason = ({ onAdd, max = 80, autoFocus = false, onCancel = null }) => {
    const [text, setText] = useState('');
    const [busy, setBusy] = useState(false);
    const add = async () => {
        if (busy || text.trim().length < 2) return;
        setBusy(true);
        try {
            await onAdd(text.trim());
            setText('');
        } catch (error) {
            // Ошибку показывает вызывающий; введённое остаётся.
        } finally {
            setBusy(false);
        }
    };
    return (
        <div className="grid items-center gap-2" style={{ gridTemplateColumns: onCancel ? 'minmax(0, 1fr) auto auto' : 'minmax(0, 1fr) auto' }}>
            <input className={iosInput} value={text} maxLength={max} autoFocus={autoFocus} aria-label="Новая причина"
                   placeholder="Например: Старше 26 лет"
                   onChange={(event) => setText(event.target.value)}
                   onKeyDown={(event) => {
                       if (event.key === 'Enter') { event.preventDefault(); add(); }
                       if (event.key === 'Escape' && onCancel) { event.stopPropagation(); onCancel(); }
                   }} />
            <button type="button" className={iosBtnPrimary} disabled={busy || text.trim().length < 2} onClick={add}>Добавить</button>
            {onCancel && <button type="button" className={iosBtnGhost} onClick={onCancel} aria-label="Не добавлять"><X size={15} /></button>}
        </div>
    );
};

/** Окно оценки: mode unfit — причины и слова (обязательно), fit — комментарий к «Подходит» (по желанию). onSubmit(тело) —
 *  промис; окно закрывается после успешного ответа. onAddReason(текст) → промис с кодом новой причины (она сразу
 *  отмечается) и onEditReasons() — только у руководителя, когда сервер умеет причины вакансии. */
export const RateDialog = ({ open, mode = 'unfit', item, feedback, onClose, onSubmit, onAddReason = null, onEditReasons = null }) => {
    const [reasons, setReasons] = useState([]);
    const [comment, setComment] = useState('');
    const [busy, setBusy] = useState(false);
    const [adding, setAdding] = useState(false);
    useEffect(() => {
        if (!open) return;
        const same = item?.rating === mode;
        setReasons(same && mode === 'unfit' ? item.rating_reasons || [] : []);
        setComment(same ? item.rating_comment || '' : '');
        setAdding(false);
    }, [open, mode, item]);
    const unfit = mode === 'unfit';
    const issue = unfit ? hhRatingIssue({ reasons, comment }, feedback) : '';
    // Список — причины этой вакансии: свои и общие, включённые и уже стоящие у этой оценки.
    const choices = unfit ? hhRatingChoices(feedback, open && item?.rating === 'unfit' ? item.rating_reasons : []) : [];
    const toggle = (code) => setReasons((list) => (list.includes(code) ? list.filter((x) => x !== code) : [...list, code]));
    const addReason = (label) => onAddReason(label).then((code) => {
        if (code) setReasons((list) => (list.includes(code) ? list : [...list, code]));
        setAdding(false);
    });
    const submit = async () => {
        if (issue || busy) return;
        setBusy(true);
        try {
            await onSubmit(hhRatingBody(mode, reasons, comment));
            onClose();
        } catch (error) {
            // Ошибку показывает вызывающий (всплывашкой); окно остаётся с введённым.
        } finally {
            setBusy(false);
        }
    };
    const name = item ? hhBaseName(item) : null;
    return (
        <IosModal open={open} onClose={busy ? () => {} : onClose} maxWidth="max-w-lg"
                  title={unfit ? 'Почему не подходит?' : 'Комментарий к «Подходит»'}
                  subtitle={name ? [name.hidden ? '' : name.text, item?.title].filter(Boolean).join(' · ') : ''}
                  footer={(
                      <div className="flex justify-end gap-2">
                          <button type="button" className={iosBtnSecondary} onClick={onClose} disabled={busy}>Отмена</button>
                          <button type="button" className={iosBtnPrimary} onClick={submit} disabled={busy || Boolean(issue)}
                                  title={issue || undefined}>
                              {unfit ? 'Не подходит' : 'Сохранить'}
                          </button>
                      </div>
                  )}>
            <div className="space-y-4">
                {unfit && (
                    <div className="space-y-2">
                        {/* Сеткой: оболочка телефона ставит flex-ряды столбиком. */}
                        <div className="grid items-center gap-2" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
                            <div className="text-[12.5px] text-slate-500">Можно отметить несколько</div>
                            {onEditReasons && (
                                <button type="button" className={iosBtnGhost} onClick={onEditReasons}>Причины вакансии</button>
                            )}
                        </div>
                        <div className="flex flex-wrap gap-1.5" role="group" aria-label="Причины">
                            {choices.map((reason) => {
                                const on = reasons.includes(reason.code);
                                return (
                                    <button key={reason.code} type="button" aria-pressed={on} onClick={() => toggle(reason.code)}
                                            className={`${CHIP} ${on ? CHIP_ON : CHIP_OFF}`}>
                                        {on && <Check size={14} aria-hidden="true" />}
                                        {reason.label}
                                    </button>
                                );
                            })}
                            {onAddReason && !adding && (
                                <button type="button" onClick={() => setAdding(true)} className={CHIP_ADD}
                                        title="Новая причина — только у этой вакансии">
                                    <Plus size={14} aria-hidden="true" /> Своя причина
                                </button>
                            )}
                        </div>
                        {onAddReason && adding && (
                            <AddReason onAdd={addReason} max={feedback?.label_max || 80} autoFocus onCancel={() => setAdding(false)} />
                        )}
                    </div>
                )}
                <div>
                    <Label htmlFor="hh-rate-comment" required={unfit && hhRatingNeedsWords(reasons, feedback)}>
                        {unfit ? 'Своими словами' : 'Комментарий'}
                    </Label>
                    <textarea id="hh-rate-comment" className={`${FIELD} min-h-[84px] resize-y`} value={comment}
                              maxLength={feedback?.comment_max || 500} onChange={(event) => setComment(event.target.value)}
                              placeholder={unfit ? 'Что именно не так — бот учтёт это в следующих оценках'
                                  : 'Чем кандидат хорош — бот учтёт это в следующих оценках'} />
                    {unfit && issue && <div className="mt-1.5 text-[12px] text-slate-500">{issue}</div>}
                </div>
            </div>
        </IosModal>
    );
};

/** Своя причина в окне «Причины»: название, «Изменить» (поле на месте) и «Убрать». */
const OwnReasonRow = ({ reason, busy, max, onRename, onRemove }) => {
    const [editing, setEditing] = useState(false);
    const [text, setText] = useState(reason.label);
    useEffect(() => { if (!editing) setText(reason.label); }, [reason.label, editing]);
    const save = () => {
        const next = text.trim();
        if (next.length < 2 || next === reason.label) {
            setEditing(false);
            return;
        }
        onRename(reason, next).then(() => setEditing(false)).catch(() => {});
    };
    return (
        <li className="grid items-center gap-2 py-1.5" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
            {editing ? (
                <input className={iosInput} value={text} maxLength={max} autoFocus aria-label={`Новое название «${reason.label}»`}
                       onChange={(event) => setText(event.target.value)} onBlur={save}
                       onKeyDown={(event) => {
                           if (event.key === 'Enter') { event.preventDefault(); save(); }
                           if (event.key === 'Escape') { event.stopPropagation(); setEditing(false); }
                       }} />
            ) : (
                <span className="min-w-0 break-words text-[14px] text-slate-900">
                    {reason.label}
                    {reason.personal && <span className="ml-1.5 text-[12px] text-slate-400">· бот не учится</span>}
                </span>
            )}
            <span className="flex items-center gap-1">
                {!editing && (
                    <button type="button" className={iosBtnGhost} disabled={busy} onClick={() => setEditing(true)}
                            aria-label={`Переименовать «${reason.label}»`} title="Переименовать — старые оценки подпишутся новым названием">
                        <Pencil size={14} />
                    </button>
                )}
                <button type="button" className={iosBtnGhost} disabled={busy} onClick={() => onRemove(reason)}
                        aria-label={`Убрать «${reason.label}»`} title="Убрать из окна «Не подходит» — старые оценки останутся с ней">
                    <X size={15} />
                </button>
            </span>
        </li>
    );
};

/** Окно «Причины» вакансии (руководитель): свои — добавить, переименовать, убрать; общие из «Настройки → Причины» —
 *  показывать у этой вакансии или нет. Каждое действие сохраняется сразу (onAdd, onRename, onRemove, onHide — промисы). */
export const ReasonsSheet = ({ open, vacancy, max = 80, busy, onClose, onAdd, onRename, onRemove, onHide }) => {
    const { own, common } = hhReasonGroups(vacancy?.reasons);
    return (
        <IosModal open={open} onClose={onClose} maxWidth="max-w-lg" title="Причины «Не подходит»" subtitle={vacancy?.name || ''}
                  footer={<div className="flex justify-end"><button type="button" className={iosBtnPrimary} onClick={onClose}>Готово</button></div>}>
            <div className="space-y-5">
                <div className="space-y-1.5">
                    <div className="flex items-center gap-1.5">
                        <span className={iosGroupLabel}>Только у этой вакансии</span>
                        <IosHint text={PERSONAL_HINT} />
                    </div>
                    {own.length > 0 && (
                        <ul className="divide-y divide-slate-100">
                            {own.map((reason) => (
                                <OwnReasonRow key={reason.code} reason={reason} busy={busy} max={max} onRename={onRename} onRemove={onRemove} />
                            ))}
                        </ul>
                    )}
                    <AddReason onAdd={onAdd} max={max} />
                </div>
                {common.length > 0 && (
                    <div className="space-y-1.5">
                        <div className={iosGroupLabel}>Общие — отмеченные видны у этой вакансии</div>
                        <div className="flex flex-wrap gap-1.5" role="group" aria-label="Общие причины">
                            {common.map((reason) => {
                                const on = !reason.hidden;
                                return (
                                    <button key={reason.code} type="button" aria-pressed={on} disabled={busy}
                                            onClick={() => onHide(reason, on)}
                                            className={`${CHIP} ${on ? CHIP_ON : CHIP_OFF} disabled:opacity-60`}>
                                        {on && <Check size={14} aria-hidden="true" />}
                                        {reason.label}
                                    </button>
                                );
                            })}
                        </div>
                        <div className="text-[12px] text-slate-500">Сам общий список — в «Настройки → Причины».</div>
                    </div>
                )}
            </div>
        </IosModal>
    );
};

const BTN ='inline-flex items-center gap-1.5 rounded-xl px-4 py-2.5 text-[14px] font-medium transition disabled:opacity-60';
const BTN_IDLE = 'bg-slate-100 text-slate-800 hover:bg-slate-200';
const BTN_FIT = 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200 hover:bg-emerald-100';

/** Кнопки на карточке кандидата: «Подходит» (нажато — зелёная; чужое «Подходит» подписано именем) и «Не подходит». */
export const RatingButtons = ({ item, meId, canLike = true, canReject = true, busy, onLike, onReject }) => {
    const liked = item?.rating === 'fit';
    const mine = liked && meId != null && Number(item.rating_by) === Number(meId);
    const label = liked ? (mine || !item.rating_by_name ? 'Подходит' : `Подходит · ${item.rating_by_name}`) : 'Подходит';
    return (
        <>
            {canLike && (
                <button type="button" disabled={busy} aria-pressed={liked}
                        title={liked ? 'Снять отметку «Подходит»' : 'Отметить «Подходит» — бот учтёт это в следующих оценках'}
                        onClick={(event) => { event.stopPropagation(); onLike(item); }}
                        className={`${BTN} ${liked ? BTN_FIT : BTN_IDLE}`}>
                    {liked ? <Check size={15} aria-hidden="true" /> : <ThumbsUp size={15} aria-hidden="true" />}
                    {label}
                </button>
            )}
            {canReject && (
                <button type="button" disabled={busy} title="Отметить «Не подходит» с причиной"
                        onClick={(event) => { event.stopPropagation(); onReject(item); }}
                        className={`${BTN} ${BTN_IDLE}`}>
                    <ThumbsDown size={15} aria-hidden="true" />
                    Не подходит
                </button>
            )}
        </>
    );
};
