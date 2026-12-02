import React, { useEffect, useState } from 'react';
import { Check, ThumbsDown, ThumbsUp } from 'lucide-react';
import { IosModal, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';
import { FIELD, Label } from './hiringUi';
import { hhBaseName, hhRatingBody, hhRatingChoices, hhRatingIssue, hhRatingNeedsWords } from './hiringMeta';

/*
 * Оценка рекрутера в «Базе hh» (задача IC-5, 01.12.2026: «Добавить возможность оценки каждого отобранного резюме:
 * Подходит; Не подходит — с обязательным полем для указания причины отклонения»; владелец: «лайк и дизлайк с
 * описанием, это нужно потому что бот все ещё иногда может давать высокий балл не подходящим кандидатам»).
 *
 * «Подходит» — одним нажатием (повторное снимает), комментарий к нему — по желанию, в окне резюме. «Не подходит» —
 * окно с причинами: хотя бы одна из списка или своими словами, «Другое» — только словами. Причины — профессиональные,
 * справочник приходит с сервера (feedback обзора «Базы hh»). По оценкам бот уточняет критерии отбора вакансии.
 */

const CHIP = 'inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-[13px] font-medium ring-1 transition active:scale-[0.98]';
const CHIP_OFF = 'bg-white text-slate-700 ring-slate-200 hover:bg-slate-50';
const CHIP_ON = 'bg-blue-50 text-blue-700 ring-blue-200';

/** Окно оценки: mode unfit — причины и слова (обязательно), fit — комментарий к «Подходит» (по желанию). onSubmit(тело) —
 *  промис; окно закрывается после успешного ответа. */
export const RateDialog = ({ open, mode = 'unfit', item, feedback, onClose, onSubmit }) => {
    const [reasons, setReasons] = useState([]);
    const [comment, setComment] = useState('');
    const [busy, setBusy] = useState(false);
    useEffect(() => {
        if (!open) return;
        const same = item?.rating === mode;
        setReasons(same && mode === 'unfit' ? item.rating_reasons || [] : []);
        setComment(same ? item.rating_comment || '' : '');
    }, [open, mode, item]);
    const unfit = mode === 'unfit';
    const issue = unfit ? hhRatingIssue({ reasons, comment }, feedback) : '';
    // Список — из «Настройки → Причины»: включённые и уже стоящие у этой оценки.
    const choices = unfit ? hhRatingChoices(feedback, open && item?.rating === 'unfit' ? item.rating_reasons : []) : [];
    const toggle = (code) => setReasons((list) => (list.includes(code) ? list.filter((x) => x !== code) : [...list, code]));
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

const BTN = 'inline-flex items-center gap-1.5 rounded-xl px-4 py-2.5 text-[14px] font-medium transition disabled:opacity-60';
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
