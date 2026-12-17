import React, { useMemo, useState } from 'react';
import axios from 'axios';
import {
    Archive, ArchiveRestore, Building2, CalendarClock, ChevronDown, Loader2, MapPin, Pencil,
    Plus, Tag, Users,
} from 'lucide-react';
import {
    iosCard, iosBtnPrimary, iosBtnSecondary, IosBadge, IosModal, IosSegmented,
} from '../ui/ios';
import PromotionEditor from './PromotionEditor';
import {
    draftFromPromotion, emptyPromotion, parksPhrase, periodPhrase, promotionDraftIssue,
    promotionPayload, promotionTabs, promotionsOf, rewardParts, whomPhrase,
} from './promotionForm';

/* Справочник акций: что действует, что начнётся, что было.
 *
 * Отсюда акции берут страница парка, помощник вики и партнёрский ИИ, поэтому
 * запись здесь — единственное место, где условие и срок правят. Закончившаяся
 * акция уходит в «Архив» сама, по дате: убирать её руками не нужно.
 */

const errText = (e, fallback) => e?.response?.data?.error || e?.message || fallback;

const Fact = ({ icon: Icon, children }) => (children ? (
    <span className="inline-flex min-w-0 items-center gap-1">
        <Icon size={11} className="shrink-0" /> <span className="min-w-0 break-words">{children}</span>
    </span>
) : null);

/* Сумма — то, что ищут глазами в списке; награда словами бывает в строку длиной, и
   выделенная она перекричала бы название. */
export const Reward = ({ promo }) => {
    const { amount, words } = rewardParts(promo);
    return (
        <>
            {amount && <span className="text-[13.5px] font-semibold tabular-nums text-blue-700">{amount}</span>}
            {words && <span className="text-[13px] text-slate-600">{words}</span>}
        </>
    );
};

const Detail = ({ label, children }) => (children ? (
    <div>
        <div className="text-[11px] font-medium uppercase tracking-[0.04em] text-slate-400">{label}</div>
        <p className="mt-0.5 whitespace-pre-line break-words text-[12.5px] leading-relaxed text-slate-600">{children}</p>
    </div>
) : null);

const IconButton = ({ label, onClick, tone, disabled, expanded, children }) => (
    <button type="button" aria-label={label} title={label} onClick={onClick} disabled={disabled}
            aria-expanded={expanded}
            className={`grid h-8 w-8 place-items-center rounded-full text-slate-400 transition disabled:opacity-50 ${tone}`}>
        {children}
    </button>
);

const PromotionRow = ({ promo, names, vocabulary, canManage, busy, onEdit, onArchive, onRestore }) => {
    const [open, setOpen] = useState(false);
    const { amount, words } = rewardParts(promo);
    const details = [promo.how_to_join, promo.description, promo.operator_notes,
                     promo.driver_text_ru, promo.driver_text_kk].some(Boolean);
    const toggle = details ? () => setOpen((value) => !value) : undefined;
    return (
        <div className="px-4 py-3.5">
            {/* Кнопки — в одной строке только с названием: на телефоне рядом с текстом
                они сжимали бы условие в колонку шириной в полэкрана. */}
            <div className="flex items-start gap-3">
                <div onClick={toggle}
                     className={`flex min-w-0 flex-1 flex-wrap items-baseline gap-x-2.5 gap-y-0.5 pt-1 ${details ? 'cursor-pointer' : ''}`}>
                    <span className="text-[14.5px] font-semibold leading-snug text-slate-900">{promo.title}</span>
                    {amount && <Reward promo={promo} />}
                    {promo.state === 'finished' && <IosBadge tone="slate">Закончилась</IosBadge>}
                    {promo.state === 'archived' && <IosBadge tone="amber">В архиве</IosBadge>}
                </div>
                <div className="flex shrink-0 items-center gap-1">
                    {canManage && (
                        <IconButton label="Изменить акцию" onClick={() => onEdit(promo)}
                                    tone="hover:bg-blue-50 hover:text-blue-600">
                            <Pencil size={14} />
                        </IconButton>
                    )}
                    {canManage && promo.state !== 'archived' && (
                        <IconButton label="Убрать в архив" onClick={() => onArchive(promo)} disabled={busy}
                                    tone="hover:bg-amber-50 hover:text-amber-600">
                            <Archive size={14} />
                        </IconButton>
                    )}
                    {canManage && promo.state === 'archived' && (
                        <IconButton label="Вернуть из архива" onClick={() => onRestore(promo)} disabled={busy}
                                    tone="hover:bg-emerald-50 hover:text-emerald-600">
                            <ArchiveRestore size={14} />
                        </IconButton>
                    )}
                    {details && (
                        <IconButton label={open ? 'Свернуть' : 'Подробнее'} expanded={open} onClick={toggle}
                                    tone="hover:bg-slate-100 hover:text-slate-600">
                            <ChevronDown size={15} className={`transition-transform ${open ? 'rotate-180' : ''}`} />
                        </IconButton>
                    )}
                </div>
            </div>
            {/* Нажатие на название и текст раскрывает то же, что стрелка; с клавиатуры — стрелка. */}
            <div className={details ? 'cursor-pointer' : ''} onClick={toggle}>
                {promo.condition && (
                    <p className="text-[13px] leading-relaxed text-slate-600">{promo.condition}</p>
                )}
                {/* Без суммы награда — фраза: отдельной строкой с подписью, а не в шапке. */}
                {words && !amount && (
                    <p className="text-[13px] leading-relaxed text-slate-600">
                        <span className="text-slate-400">Награда:</span> {words}
                    </p>
                )}
                <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-slate-500">
                    <Fact icon={Building2}>{parksPhrase(promo, names)}</Fact>
                    <Fact icon={MapPin}>{(promo.cities || []).join(', ')}</Fact>
                    <Fact icon={Users}>{whomPhrase(promo, vocabulary)}</Fact>
                    <Fact icon={CalendarClock}>{periodPhrase(promo)}</Fact>
                </div>
            </div>
            {open && (
                <div className="mt-3 space-y-2.5 border-t border-slate-100 pt-3">
                    <Detail label="Как подключиться">{promo.how_to_join}</Detail>
                    <Detail label="Важно">{promo.description}</Detail>
                    <Detail label="Оператору">{promo.operator_notes}</Detail>
                    <Detail label="Текст для водителя">{promo.driver_text_ru}</Detail>
                    <Detail label="На казахском">{promo.driver_text_kk}</Detail>
                </div>
            )}
        </div>
    );
};

const EMPTY = {
    running: ['Сейчас акций нет', 'Действующие акции появятся здесь.'],
    planned: ['Запланированных нет', 'Сюда попадают акции с датой начала впереди.'],
    past: ['Архив пуст', 'Закончившиеся акции придут сюда сами.'],
};

export default function WikiPromotions({ base, req, toast, items, parks, cities, vocabulary, canManage,
                                         query = '', onChanged }) {
    const [tab, setTab] = useState('running');
    const [draft, setDraft] = useState(null);
    const [busy, setBusy] = useState(false);
    const names = useMemo(() => Object.fromEntries(parks.map((park) => [park.id, park.name])), [parks]);
    const active = useMemo(() => parks.filter((park) => park.status !== 'archived'), [parks]);
    const shown = useMemo(() => promotionsOf(items, tab, query), [items, tab, query]);
    const issue = promotionDraftIssue(draft);

    const send = (request, done, failed) => {
        setBusy(true);
        return request
            .then(() => { toast(done, 'success'); setDraft(null); onChanged(); })
            .catch((e) => toast(errText(e, failed), 'error'))
            .finally(() => setBusy(false));
    };
    const save = () => send(
        draft.id ? axios.patch(`${base}/promotions/${draft.id}`, promotionPayload(draft), req)
                 : axios.post(`${base}/promotions`, promotionPayload(draft), req),
        draft.id ? 'Акция обновлена' : 'Акция добавлена', 'Не удалось сохранить');
    const archive = (promo) => send(axios.delete(`${base}/promotions/${promo.id}`, req),
                                    'Акция убрана в архив', 'Не удалось убрать');
    const restore = (promo) => send(axios.patch(`${base}/promotions/${promo.id}`, { status: 'active' }, req),
                                    'Акция возвращена', 'Не удалось вернуть');
    const [title, hint] = query ? ['Ничего не найдено', 'Попробуйте изменить запрос.'] : EMPTY[tab];

    return (
        <section className="space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
                <IosSegmented ariaLabel="Какие акции показать" value={tab} onChange={setTab}
                              options={promotionTabs(items, canManage)} slide />
                {canManage && (
                    <button type="button" className={iosBtnPrimary} onClick={() => setDraft(emptyPromotion())}>
                        <Plus size={15} /> Акция
                    </button>
                )}
            </div>

            {shown.length > 0 ? (
                <div className={`${iosCard} divide-y divide-slate-100`}>
                    {shown.map((promo) => (
                        <PromotionRow key={promo.id} promo={promo} names={names} vocabulary={vocabulary}
                                      canManage={canManage} busy={busy} onArchive={archive} onRestore={restore}
                                      onEdit={(item) => setDraft(draftFromPromotion(item))} />
                    ))}
                </div>
            ) : (
                <div className={`${iosCard} flex flex-col items-center gap-2 px-6 py-14 text-center`}>
                    <div className="grid h-12 w-12 place-items-center rounded-2xl bg-slate-100 text-slate-400">
                        <Tag size={22} />
                    </div>
                    <div className="text-[15px] font-semibold text-slate-900">{title}</div>
                    <p className="max-w-sm text-[13px] leading-relaxed text-slate-500">{hint}</p>
                </div>
            )}

            <IosModal
                open={!!draft}
                onClose={() => setDraft(null)}
                title={draft?.id ? 'Изменить акцию' : 'Новая акция'}
                maxWidth="max-w-xl"
                footer={(
                    <>
                        {issue && (
                            <span className="mr-auto max-w-[55%] text-left text-[11.5px] leading-snug text-amber-600">
                                {issue}
                            </span>
                        )}
                        <button type="button" className={iosBtnSecondary} onClick={() => setDraft(null)}>
                            Отмена
                        </button>
                        <button type="button" className={iosBtnPrimary} disabled={busy || !!issue} onClick={save}>
                            {busy && <Loader2 size={14} className="animate-spin" />} Сохранить
                        </button>
                    </>
                )}
            >
                {draft && (
                    <PromotionEditor draft={draft} setDraft={setDraft} parks={active} cities={cities}
                                     vocabulary={vocabulary} />
                )}
            </IosModal>
        </section>
    );
}
