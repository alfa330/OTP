/* Запрос в другой отдел прямо из карточки звонка (задача #335, п. 6–7; IC-370, п. 1 и 10).
 *
 * Оператор выбирает отдел-получатель и тип запроса, заполняет поля этого типа (их заводит
 * руководитель в «Настройках»), при запросе о поездке — номер заказа, пишет, что нужно, и
 * прикладывает фото, видео или документ. Кто звонил, по какому аккаунту, город, автор и время —
 * портал подставляет сам из карточки: об этом одна строка под заголовком, а не поля формы.
 *
 * Отдел и тип окно подставляет само по причине карточки (владелец, 17.12.2026: «сделай выбор
 * категорий более удобным»): руководитель привязывает их к веткам причин в «Настройках», и
 * оператору, выбравшему «Запрос → Фин. отдел → Возврат комиссии», второй раз выбирать не нужно.
 * Под заголовком отдела — по какой ветке подставлено; выбор можно поменять.
 *
 * На каждую причину карточки — свой запрос (владелец, 17.12.2026: «отдельный запрос на каждую
 * причину»): две причины — два блока в окне, у каждого свои отдел, тип, поля и номер заказа;
 * «Что нужно» и файлы — общие. Уходят по очереди одной кнопкой; не ушёл один — отправленные
 * остаются отправленными, в окне остаётся только неотправленное.
 *
 * Сверху — открытые запросы по этому же человеку (п. 10): если вопрос тот же, оператор
 * дополняет существующий («Дополнить» открывает его переписку), а не заводит второй.
 *
 * Чего не хватает — красным у самого поля (правило портала): кнопка «Отправить» нажимается
 * всегда; не хватает — ничего не уходит, окно подводит к первому пустому полю, а внизу
 * «Не хватает: N» со стрелками, если полей несколько. До первой попытки красного нет.
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown, ChevronUp, Loader2, Paperclip, Send } from 'lucide-react';

import InfoHint from '../common/InfoHint';
import CustomSelect from '../ui/CustomSelect';
import IosDatePicker from '../ui/DatePicker';
import { IosModal, iosBtnPrimary, iosBtnSecondary, iosGroupLabel, iosInput } from '../ui/ios';
import {
    accountTitle, composerBlocks, composerProblemOrder, composerProblems, destinationTypes, errorText, fmtWhen,
    pluralReasons, pluralRequests, requestDestinations, topicLabel, uploadsProblem,
} from './cardRules';
import { PickedFiles, RequestBadge } from './ui';

const ERROR_RING = 'ring-2 ring-rose-300';

/* Подпись поля: название, «необязательно» у необязательного, «i» — если есть пояснение. */
const FieldLabel = ({ children, optional = false, hint = '' }) => (
    <div className={`${iosGroupLabel} flex items-center`}>
        <span>{children}</span>
        {optional && <span className="ml-1.5 font-normal normal-case tracking-normal text-slate-400">· необязательно</span>}
        {hint && <InfoHint side="left" className="ml-1.5 align-middle" text={hint} />}
    </div>
);

const Problem = ({ text }) => (text ? <p className="px-1 text-[12px] text-rose-600">{text}</p> : null);

/* Поле типа запроса по его виду: текст, число, дата, выбор из списка. */
function TypeField({ field, value, onChange, problem }) {
    const ring = problem ? ERROR_RING : '';
    if (field.kind === 'choice') {
        return (
            <CustomSelect variant="ios" value={value || ''} onChange={(next) => onChange(next || '')}
                          options={[{ value: '', label: 'Не выбрано' },
                              ...(field.options || []).map((option) => ({ value: option, label: option }))]}
                          className={`w-full rounded-xl ${ring}`} ariaLabel={field.label} />
        );
    }
    if (field.kind === 'date') {
        return (
            <IosDatePicker value={value || ''} onChange={(iso) => onChange(iso || '')} allowEmpty
                           placeholder="Выберите дату" ariaLabel={field.label} className={`w-full rounded-xl ${ring}`} />
        );
    }
    return (
        <input value={value || ''} onChange={(event) => onChange(event.target.value)}
               inputMode={field.kind === 'number' ? 'decimal' : undefined} maxLength={500}
               placeholder={field.kind === 'number' ? 'Число' : ''} aria-label={field.label}
               className={`${iosInput} ${ring}`} />
    );
}

export default function RequestComposer({
    open, onClose, api, card, account, destinations, destinationRequired = false, limits, toast, onCreated,
    onOpenRequest = null, defaultDestinationId = null, comment = '', categories = [],
}) {
    // По блоку на причину карточки: { key, topic, destinationId, typeId, values, orderNumber, routedBy }.
    const [blocks, setBlocks] = useState([]);
    const [text, setText] = useState('');
    const [files, setFiles] = useState([]);
    const [busy, setBusy] = useState(false);
    const [problem, setProblem] = useState('');
    const [problems, setProblems] = useState({});
    const [tried, setTried] = useState(false);
    const [cursor, setCursor] = useState(0);
    const [openRequests, setOpenRequests] = useState(null);
    const fileRef = useRef(null);
    const bodyRef = useRef(null);

    useEffect(() => {
        if (!open) return undefined;
        // Запрос собирается сразу (владелец, 17.12.2026): отдел и тип — по причине карточки, иначе
        // отдел по умолчанию из настроек; «Что нужно» — комментарий карточки. Тип без привязки к
        // причине — выбор оператора: «не выбрано» ≠ «нет».
        setBlocks(composerBlocks({ destinations, defaultDestinationId, topics: card?.topics, categories }));
        setText(String(comment || '').trim());
        setFiles([]);
        setProblem('');
        setProblems({});
        setTried(false);
        setCursor(0);
        setOpenRequests(null);
        let alive = true;
        if (card?.id && api.cardOpenRequests) {
            api.cardOpenRequests(card.id)
                .then(({ data }) => { if (alive) setOpenRequests(Array.isArray(data.items) ? data.items : []); })
                .catch(() => { if (alive) setOpenRequests([]); });
        }
        return () => { alive = false; };
        // Отдел и текст берутся в момент открытия: правка комментария при открытом окне его не трогает.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [open, card?.id, api]);

    const active = useMemo(() => requestDestinations(destinations), [destinations]);
    const many = blocks.length > 1;

    // После первой попытки красное снимается, как только поле заполнили, — проверка на месте.
    // problems — то, что нашёл сервер (и чего экран сам не проверяет): гаснет правкой поля.
    const live = tried ? composerProblems({ blocks, destinations: active, destinationRequired, files, body: text }) : {};
    const shown = tried ? { ...problems, ...live } : {};
    const order = composerProblemOrder(blocks, active, shown);
    const missing = order;
    const forget = (...keys) => setProblems((prev) => {
        const next = { ...prev };
        Object.keys(next).forEach((key) => {
            if (keys.some((name) => (name.endsWith('*') ? key.startsWith(name.slice(0, -1)) : key === name))) delete next[key];
        });
        return next;
    });

    const focusField = (key) => {
        const node = bodyRef.current?.closest('[role="dialog"]')?.querySelector(`[data-field="${key}"]`)
            || document.querySelector(`[data-field="${key}"]`);
        if (!node) return;
        node.scrollIntoView({ block: 'center', behavior: 'smooth' });
        node.animate?.([{ opacity: 0.55 }, { opacity: 1 }], { duration: 450 });
    };
    const step = (delta) => {
        if (!order.length) return;
        const next = (cursor + delta + order.length) % order.length;
        setCursor(next);
        focusField(order[next]);
    };

    const pickFiles = (event) => {
        const next = [...files, ...Array.from(event.target.files || [])];
        event.target.value = '';
        const issue = uploadsProblem(next, limits);
        if (issue) { setProblem(issue); return; }
        setProblem('');
        setFiles(next);
        forget('files');
    };

    const patchBlock = (index, patch) => setBlocks((prev) => prev.map((item, i) => (i === index ? { ...item, ...patch } : item)));
    const chooseDestination = (index, id) => {
        const block = blocks[index];
        // Тип и его поля — у каждого отдела свои.
        patchBlock(index, { destinationId: id === block.destinationId ? null : id, typeId: null, values: {}, routedBy: '' });
        forget(`${index}:*`, 'files');
    };

    const send = async () => {
        if (busy) return;
        const found = composerProblems({ blocks, destinations: active, destinationRequired, files, body: text });
        if (Object.keys(found).length) {
            setTried(true);
            setProblems({});
            setCursor(0);
            focusField(composerProblemOrder(blocks, active, found)[0]);
            return;
        }
        setBusy(true);
        setProblem('');
        const created = [];
        let left = [...blocks];
        try {
            for (const block of blocks) {
                const type = destinationTypes(active.find((item) => item.id === block.destinationId)).find((item) => item.id === block.typeId);
                // eslint-disable-next-line no-await-in-loop
                const { data } = await api.createRequest({
                    card_id: card.id, destination_id: block.destinationId, type_id: block.typeId, body: text.trim(),
                    order_number: block.orderNumber.trim(), fields: type ? JSON.stringify(block.values) : '',
                    topic: block.topic ? JSON.stringify({ category_id: block.topic.category_id,
                        subcategory_id: block.topic.subcategory_id ?? null }) : '',
                }, files);
                created.push(data);
                left = left.filter((item) => item.key !== block.key);
            }
        } catch (error) {
            // Отправленное остаётся отправленным: в окне — только то, что не ушло.
            setBlocks(left);
            const fields = error?.response?.data?.fields;
            if (fields && typeof fields === 'object') {
                const prefixed = Object.fromEntries(Object.entries(fields).map(([key, message]) => (
                    key === 'body' || key === 'files' ? [key, message] : [`0:${key}`, message])));
                setTried(true);
                setProblems(prefixed);
                focusField(composerProblemOrder(left, active, prefixed)[0]);
            } else {
                setProblem(errorText(error, 'Запрос не отправился'));
            }
        } finally {
            setBusy(false);
        }
        if (created.length) {
            const named = created.map(({ request }) => `№${request.id}${request.destination_title ? ` в «${request.destination_title}»` : ''}`);
            const failed = created.filter((item) => item.delivery_error);
            if (failed.length) {
                toast(`${named.join(', ')} — создано, но не дошло до Telegram-группы: ${failed[0].delivery_error}. Отправьте ещё раз во вкладке «Запросы».`, 'error');
            } else {
                toast(created.length > 1 ? `Отправлено запросов: ${created.length} — ${named.join(', ')}` : `Запрос ${named[0]} отправлен`, 'success');
            }
            onCreated(created[created.length - 1]);
            if (left.length === 0) onClose();
        }
    };

    const summary = [
        account ? `${account.kind_label}: ${accountTitle(account)}` : null,
        card?.phone_text,
        card?.city,
        !many && blocks[0]?.topic ? topicLabel(blocks[0].topic) : null,
    ].filter(Boolean).join(' · ');

    const renderBlock = (block, index) => {
        const destination = active.find((item) => item.id === block.destinationId) || null;
        const types = destinationTypes(destination);
        const type = types.find((item) => item.id === block.typeId) || null;
        const at = (key) => `${index}:${key}`;
        return (
            <div key={block.key} className={many ? 'space-y-3 rounded-2xl bg-white p-3 ring-1 ring-slate-200/70' : 'space-y-4'}>
                {many && (
                    <div className="flex items-baseline gap-2 text-[12.5px]">
                        <span className="shrink-0 font-semibold text-slate-800">Запрос {index + 1} из {blocks.length}</span>
                        <span className="min-w-0 break-words text-slate-500">{block.topic ? topicLabel(block.topic) : 'без причины'}</span>
                    </div>
                )}
                {active.length > 0 && (
                    <div className="space-y-1.5" data-field={at('destination')}>
                        <FieldLabel optional={!destinationRequired}
                                    hint={destinationRequired ? 'Запрос уходит в очередь выбранного отдела: его там примут в работу и ответят в переписке.'
                                        : 'Запрос уходит в очередь выбранного отдела. Не выбрали — он остаётся на общей доске «Запросы».'}>
                            Отдел
                        </FieldLabel>
                        <div className={`flex flex-wrap gap-1.5 rounded-xl ${shown[at('destination')] ? `${ERROR_RING} p-1` : ''}`}>
                            {active.map((item) => {
                                const picked = item.id === block.destinationId;
                                return (
                                    <button key={item.id} type="button" onClick={() => chooseDestination(index, item.id)}
                                            aria-pressed={picked} title={item.chat_title ? `Ещё уходит в Telegram-группу «${item.chat_title}»` : ''}
                                            className={`inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-[13px] font-medium ring-1 ring-inset transition active:scale-[0.98] ${
                                                picked ? 'bg-blue-50 text-blue-700 ring-blue-200' : 'bg-slate-100 text-slate-700 ring-transparent hover:bg-slate-200'}`}>
                                        {picked && <Check size={14} aria-hidden="true" />}
                                        {item.title}
                                    </button>
                                );
                            })}
                        </div>
                        {block.routedBy && block.destinationId && (
                            <p className="px-1 text-[12px] text-slate-500">
                                {block.typeId ? 'Отдел и тип подставлены' : 'Отдел подставлен'} по причине «{block.routedBy}» — можно выбрать другой.
                            </p>
                        )}
                        <Problem text={shown[at('destination')]} />
                    </div>
                )}

                {types.length > 0 && (
                    <div className="space-y-1.5" data-field={at('type')}>
                        <FieldLabel>Тип запроса</FieldLabel>
                        <CustomSelect variant="ios" value={block.typeId ? String(block.typeId) : ''} placeholder="Выберите тип"
                                      onChange={(value) => {
                                          patchBlock(index, { typeId: value ? Number(value) : null, routedBy: '', values: {} });
                                          forget(at('type'), at('field:*'), at('order_number'), 'files');
                                      }}
                                      options={types.map((item) => ({ value: String(item.id), label: item.title }))}
                                      className={`w-full rounded-xl ${shown[at('type')] ? ERROR_RING : ''}`} ariaLabel="Тип запроса" />
                        <Problem text={shown[at('type')]} />
                    </div>
                )}

                {(type?.fields || []).map((field) => (
                    <div key={field.key} className="space-y-1.5" data-field={at(`field:${field.key}`)}>
                        <FieldLabel optional={!field.required}>{field.label}</FieldLabel>
                        <TypeField field={field} value={block.values[field.key]} problem={shown[at(`field:${field.key}`)]}
                                   onChange={(value) => {
                                       patchBlock(index, { values: { ...block.values, [field.key]: value } });
                                       forget(at(`field:${field.key}`));
                                   }} />
                        <Problem text={shown[at(`field:${field.key}`)]} />
                    </div>
                ))}

                <div className="space-y-1.5" data-field={at('order_number')}>
                    <FieldLabel optional={!type?.order_required} hint="Номер заказа из админки Тез, если запрос о конкретной поездке. По нему запрос найдётся поиском.">
                        Номер заказа
                    </FieldLabel>
                    <input value={block.orderNumber} onChange={(event) => { patchBlock(index, { orderNumber: event.target.value }); forget(at('order_number')); }}
                           maxLength={limits?.order_number || 64} inputMode="text" placeholder="Например, 4815162342"
                           className={`${iosInput} ${shown[at('order_number')] ? ERROR_RING : ''}`} aria-label="Номер заказа" />
                    <Problem text={shown[at('order_number')]} />
                </div>
            </div>
        );
    };

    return (
        <IosModal
            open={open}
            onClose={busy ? () => {} : onClose}
            title={many ? `Запросы в отделы: ${blocks.length}` : 'Запрос в другой отдел'}
            subtitle={summary ? `В запрос попадут: ${summary}` : 'Аккаунт и причина попадут в запрос из карточки'}
            maxWidth="max-w-lg"
            footer={(
                <div className="flex items-center justify-end gap-2">
                    {missing.length > 0 && (
                        <span className="mr-auto flex items-center gap-1 text-[12.5px] font-medium text-rose-600">
                            Не хватает: {missing.length}
                            {missing.length > 1 && (
                                <>
                                    <button type="button" onClick={() => step(-1)} aria-label="К предыдущему полю"
                                            className="grid h-6 w-6 place-items-center rounded-md hover:bg-rose-50"><ChevronUp size={14} /></button>
                                    <button type="button" onClick={() => step(1)} aria-label="К следующему полю"
                                            className="grid h-6 w-6 place-items-center rounded-md hover:bg-rose-50"><ChevronDown size={14} /></button>
                                </>
                            )}
                        </span>
                    )}
                    <button type="button" onClick={onClose} disabled={busy} className={iosBtnSecondary}>Отмена</button>
                    <button type="button" onClick={send} disabled={busy} className={iosBtnPrimary}>
                        {busy ? <Loader2 size={15} className="animate-spin" /> : <Send size={15} />}
                        {many ? ` Отправить ${blocks.length} ${pluralRequests(blocks.length)}` : ' Отправить'}
                    </button>
                </div>
            )}
        >
            <div ref={bodyRef} className="space-y-4">
                {/* ── Открытые запросы по этому человеку (п. 10): дополнить вместо второго ── */}
                {openRequests?.length > 0 && (
                    <div className="space-y-1.5">
                        <FieldLabel hint="Если вопрос тот же — дополните существующий запрос: напишите в его переписку. Новый создавайте, если вопрос другой.">
                            Уже открыты по клиенту
                        </FieldLabel>
                        <ul className="space-y-1">
                            {openRequests.map((item) => (
                                <li key={item.id} className="flex items-center gap-2 rounded-xl bg-slate-50 px-3 py-2 ring-1 ring-slate-200/70">
                                    <div className="min-w-0 flex-1">
                                        <div className="truncate text-[13px] font-medium text-slate-900">
                                            №{item.id}{item.destination_title ? ` · ${item.destination_title}` : ''}
                                            {item.type_title ? ` · ${item.type_title}` : ''}
                                        </div>
                                        <div className="truncate text-[12px] text-slate-500">
                                            {[item.assignee_name, item.created_by_name, fmtWhen(item.created_at)].filter(Boolean).join(' · ')}
                                        </div>
                                    </div>
                                    <RequestBadge request={item} className="shrink-0" />
                                    {onOpenRequest && (
                                        <button type="button" onClick={() => { onClose(); onOpenRequest(item.id); }}
                                                className="shrink-0 rounded-lg px-2 py-1 text-[12.5px] font-semibold text-blue-600 hover:bg-blue-50">
                                            Дополнить
                                        </button>
                                    )}
                                </li>
                            ))}
                        </ul>
                    </div>
                )}

                {many && (
                    <p className="rounded-xl bg-blue-50/70 px-3 py-2 text-[12.5px] text-slate-700 ring-1 ring-blue-100">
                        В карточке {blocks.length} {pluralReasons(blocks.length)} — по каждой уйдёт свой запрос. Отдел и тип у каждого свои,
                        «Что нужно» и файлы — общие.
                    </p>
                )}
                {blocks.map(renderBlock)}

                <div className="space-y-1.5" data-field="body">
                    <FieldLabel>Что нужно</FieldLabel>
                    <textarea value={text} onChange={(event) => { setText(event.target.value); setProblem(''); forget('body'); }}
                              rows={5} maxLength={limits?.request_body || 3500}
                              placeholder="Опишите вопрос; ссылку можно вставить прямо в текст"
                              className={`${iosInput} resize-y ${shown.body ? ERROR_RING : ''}`} />
                    <Problem text={shown.body} />
                </div>
                <div className="space-y-2" data-field="files">
                    <input ref={fileRef} type="file" multiple className="hidden" onChange={pickFiles}
                           accept="image/*,video/*,.pdf,.doc,.docx,.xls,.xlsx,.txt,.zip" />
                    <button type="button" onClick={() => fileRef.current?.click()}
                            className={`${iosBtnSecondary} ${shown.files ? ERROR_RING : ''}`}>
                        <Paperclip size={14} /> Фото, видео или файл
                    </button>
                    <PickedFiles files={files} onRemove={(index) => setFiles(files.filter((_, i) => i !== index))} />
                    <Problem text={shown.files} />
                </div>
                {problem && <div className="rounded-xl bg-rose-50 px-3 py-2 text-[12.5px] text-rose-700 ring-1 ring-rose-100">{problem}</div>}
            </div>
        </IosModal>
    );
}
