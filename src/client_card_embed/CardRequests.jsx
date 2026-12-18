/* Запросы в другие отделы прямо в карточке звонка (владелец, 18.12.2026: «почему сразу нельзя отправить
 * запрос? … нужно сделать, чтобы перехода отдельного для составления запроса не нужно было»).
 *
 * Причина, которую решает другой отдел, сама добавляет блок «Запрос в L2 (ООЗ)»: отдел и тип
 * подставлены, поля типа — тут же. Текст запроса — комментарий карточки, второй раз писать не нужно.
 * Уходит запрос главной кнопкой карточки («Отправить и сохранить»): карточка вызывает send() через
 * ref. Предложенный запрос можно убрать, а свой в любой отдел — добавить. Сверху — открытые запросы
 * по этому клиенту (IC-370, п. 10): дополнить вместо второго. Логика — cardRequestDraft.js.
 *
 * Чего не хватает — красным у самого поля (правило портала); комментарий красит карточка
 * (onProblems отдаёт ей ключ body).
 */
import React, { forwardRef, useEffect, useImperativeHandle, useMemo, useRef, useState } from 'react';
import { Paperclip, Plus, Send, X } from 'lucide-react';

import CustomSelect from '../components/ui/CustomSelect';
import IosDatePicker from '../components/ui/DatePicker';
import { IosHint, iosCard, iosGroupLabel, iosInput } from '../components/ui/ios';
import {
    composerProblemOrder, composerProblems, destinationTypes, errorText, fmtWhen, requestDestinations, uploadsProblem,
} from '../components/client_cards/cardRules';
import { draftBlocks, requestFields } from '../components/client_cards/cardRequestDraft';
import { PickedFiles, RequestBadge } from '../components/client_cards/ui';

const ERROR_RING = 'ring-2 ring-rose-300';

const Problem = ({ text }) => (text ? <p className="pl-[7.5rem] text-[12px] text-rose-600">{text}</p> : null);

/* Строка формы, как в «Настройках» iOS: подпись слева, поле справа. */
function Row({ label, optional = false, field, children }) {
    return (
        <div className="flex items-center gap-2" data-field={field}>
            <span className="w-28 shrink-0 text-[12.5px] leading-snug text-slate-500">
                {label}{optional && <span className="block text-[11px] text-slate-400">необязательно</span>}
            </span>
            <div className="min-w-0 flex-1">{children}</div>
        </div>
    );
}

function TypeField({ field, value, onChange, problem }) {
    const ring = problem ? ERROR_RING : '';
    if (field.kind === 'choice') {
        return (
            <CustomSelect variant="ios" value={value || ''} onChange={(next) => onChange(next || '')}
                          options={[{ value: '', label: 'Не выбрано' }, ...(field.options || []).map((option) => ({ value: option, label: option }))]}
                          className={`w-full rounded-xl ${ring}`} ariaLabel={field.label} />
        );
    }
    if (field.kind === 'date') {
        return <IosDatePicker value={value || ''} onChange={(iso) => onChange(iso || '')} allowEmpty placeholder="Выберите дату"
                              ariaLabel={field.label} className={`w-full rounded-xl ${ring}`} />;
    }
    return (
        <input value={value || ''} onChange={(event) => onChange(event.target.value)} maxLength={500}
               inputMode={field.kind === 'number' ? 'decimal' : undefined} placeholder={field.kind === 'number' ? 'Число' : ''}
               aria-label={field.label} className={`${iosInput} py-2 ${ring}`} />
    );
}

const CardRequests = forwardRef(function CardRequests({
    api, card, topics, categories, destinations, destinationRequired = false, defaultDestinationId = null,
    limits, comment, requests, onOpenRequest = null, onPending = null, onProblems = null,
}, ref) {
    const [dismissed, setDismissed] = useState([]);
    const [manual, setManual] = useState([]);
    const [edits, setEdits] = useState({});
    const [files, setFiles] = useState([]);
    const [tried, setTried] = useState(false);
    const [serverProblems, setServerProblems] = useState({});
    const [fileProblem, setFileProblem] = useState('');
    const [openRequests, setOpenRequests] = useState([]);
    // Блоки, где оператор открыл «Изменить»: отдел и тип подставлены по причине и скрыты, пока их не меняют.
    const [changing, setChanging] = useState([]);
    const fileRef = useRef(null);
    const sectionRef = useRef(null);

    // Другая карточка — свой черновик запросов и свои открытые запросы клиента.
    useEffect(() => {
        setDismissed([]); setManual([]); setEdits({}); setFiles([]); setTried(false); setServerProblems({}); setFileProblem('');
        setChanging([]);
        setOpenRequests([]);
        let alive = true;
        if (card?.id && api.cardOpenRequests) {
            api.cardOpenRequests(card.id)
                .then(({ data }) => { if (alive) setOpenRequests(Array.isArray(data.items) ? data.items : []); })
                .catch(() => {});
        }
        return () => { alive = false; };
    }, [card?.id, api]);

    const active = useMemo(() => requestDestinations(destinations), [destinations]);
    const blocks = useMemo(() => draftBlocks({
        topics, categories, destinations: active, requests, dismissed, manual, edits, defaultDestinationId,
    }), [topics, categories, active, requests, dismissed, manual, edits, defaultDestinationId]);
    // Открытые запросы клиента — кроме ушедших из этой же карточки (они и так в списке над блоком).
    const others = useMemo(() => {
        const own = new Set((requests || []).map((item) => item.id));
        return openRequests.filter((item) => !own.has(item.id));
    }, [openRequests, requests]);

    const live = tried ? composerProblems({ blocks, destinations: active, destinationRequired, files, body: comment }) : {};
    const shown = useMemo(() => (tried ? { ...serverProblems, ...live } : {}),
        // eslint-disable-next-line react-hooks/exhaustive-deps
        [tried, serverProblems, JSON.stringify(live)]);

    useEffect(() => { onPending?.(blocks); }, [blocks, onPending]);
    useEffect(() => { onProblems?.(shown); }, [shown, onProblems]);

    const edit = (key, patch) => setEdits((prev) => ({ ...prev, [key]: { ...(prev[key] || {}), ...patch } }));
    const forget = (...keys) => setServerProblems((prev) => {
        const next = { ...prev };
        keys.forEach((key) => delete next[key]);
        return next;
    });
    const focus = (key) => {
        const node = document.querySelector(`[data-field="${key}"]`);
        if (!node) return;
        node.scrollIntoView({ block: 'center', behavior: 'smooth' });
        node.animate?.([{ opacity: 0.55 }, { opacity: 1 }], { duration: 450 });
    };

    const pickFiles = (event) => {
        const next = [...files, ...Array.from(event.target.files || [])];
        event.target.value = '';
        const issue = uploadsProblem(next, limits);
        if (issue) { setFileProblem(issue); return; }
        setFileProblem('');
        setFiles(next);
        forget('files');
    };

    useImperativeHandle(ref, () => ({
        /* Отправить все запросы карточки. Не хватает чего-то — ничего не уходит, поля краснеют,
           экран подводит к первому. Отправленное остаётся отправленным: из ушедшей причины блок
           уходит сам (карточка перечитает запросы), добавленный вручную — убирается здесь. */
        async send() {
            const found = composerProblems({ blocks, destinations: active, destinationRequired, files, body: comment });
            if (Object.keys(found).length) {
                setTried(true);
                setServerProblems({});
                focus(composerProblemOrder(blocks, active, found)[0]);
                return { ok: false, created: [] };
            }
            const created = [];
            for (const [index, block] of blocks.entries()) {
                const type = destinationTypes(active.find((item) => item.id === block.destinationId))
                    .find((item) => item.id === block.typeId) || null;
                try {
                    // eslint-disable-next-line no-await-in-loop
                    const { data } = await api.createRequest(requestFields(block, { cardId: card.id, comment, type }), files);
                    created.push(data);
                    if (!block.topic) setDismissed((prev) => [...prev, block.key]);
                } catch (error) {
                    const fields = error?.response?.data?.fields;
                    if (fields && typeof fields === 'object') {
                        const prefixed = Object.fromEntries(Object.entries(fields).map(([key, message]) => (
                            key === 'body' || key === 'files' ? [key, message] : [`${index}:${key}`, message])));
                        setTried(true);
                        setServerProblems(prefixed);
                        focus(composerProblemOrder(blocks, active, prefixed)[0]);
                        return { ok: false, created };
                    }
                    return { ok: false, created, error: errorText(error, 'Запрос не отправился') };
                }
            }
            setFiles([]);
            setTried(false);
            setServerProblems({});
            return { ok: true, created };
        },
    }), [blocks, active, destinationRequired, files, comment, api, card?.id]);

    const addManual = () => setManual((prev) => [...prev, `manual:${Date.now()}`]);

    return (
        <section ref={sectionRef} className="space-y-1.5">
            {(blocks.length > 0 || others.length > 0) && (
                <div className="flex items-center justify-between">
                    <div className={iosGroupLabel}>{blocks.length > 1 ? `Запросы в отделы: ${blocks.length}` : 'Запрос в отдел'}</div>
                    {blocks.length > 0 && (
                        <IosHint align="right" label="Как уходит запрос"
                                 text="Отдел и тип подставлены по причине — их можно сменить. Текст запроса — комментарий карточки. Запрос уходит кнопкой «Отправить и сохранить» внизу." />
                    )}
                </div>
            )}

            {others.length > 0 && (
                <ul className="space-y-1">
                    {others.map((item) => (
                        <li key={item.id} className={`${iosCard} flex items-center gap-2 px-3 py-2`}>
                            <span className="min-w-0 flex-1 text-[12.5px] leading-snug text-slate-700">
                                <span className="font-semibold text-slate-900">Уже открыт №{item.id}</span>
                                {[item.destination_title, item.type_title].filter(Boolean).map((part) => ` · ${part}`).join('')}
                                <span className="block text-[11.5px] text-slate-400">
                                    {[item.created_by_name, fmtWhen(item.created_at)].filter(Boolean).join(' · ')}
                                </span>
                            </span>
                            <RequestBadge request={item} className="shrink-0" />
                            {onOpenRequest && (
                                <button type="button" onClick={() => onOpenRequest(item.id)}
                                        className="shrink-0 rounded-lg px-2 py-1 text-[12.5px] font-semibold text-blue-600 hover:bg-blue-50">
                                    Дополнить
                                </button>
                            )}
                        </li>
                    ))}
                </ul>
            )}

            {blocks.length > 0 && (
                <div className={`${iosCard} space-y-3 p-3`}>
                    {blocks.map((block, index) => {
                        const destination = active.find((item) => item.id === block.destinationId) || null;
                        const types = destinationTypes(destination);
                        const type = types.find((item) => item.id === block.typeId) || null;
                        const at = (key) => `${index}:${key}`;
                        // Отдел и тип на виду, только если их нет, они с ошибкой или оператор нажал «Изменить».
                        const open = changing.includes(block.key) || !block.destinationId || (types.length > 0 && !type)
                            || Boolean(shown[at('destination')] || shown[at('type')]);
                        return (
                            <div key={block.key} className={`space-y-2 ${index > 0 ? 'border-t border-slate-100 pt-3' : ''}`}>
                                <div className="flex items-start gap-2.5">
                                    <span className="mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded-full bg-blue-600 text-white">
                                        <Send size={13} />
                                    </span>
                                    <div className="min-w-0 flex-1">
                                        <div className="text-[14px] font-semibold leading-snug text-slate-900">
                                            {destination ? `Запрос в ${destination.title}` : 'Запрос в другой отдел'}
                                        </div>
                                        <div className="text-[12px] leading-snug text-slate-500">
                                            {type ? type.title : block.routedBy ? `по причине «${block.routedBy}»` : 'выберите отдел'}
                                            {!open && (
                                                <button type="button" onClick={() => setChanging((prev) => [...prev, block.key])}
                                                        className="ml-1.5 font-medium text-blue-600 hover:underline">Изменить</button>
                                            )}
                                        </div>
                                    </div>
                                    <button type="button" onClick={() => setDismissed((prev) => [...prev, block.key])}
                                            aria-label="Не отправлять этот запрос" title="Не отправлять"
                                            className="grid h-7 w-7 shrink-0 place-items-center rounded-lg text-slate-400 hover:bg-slate-100 hover:text-slate-600">
                                        <X size={15} />
                                    </button>
                                </div>
                                {open && (
                                <>
                                <Row label="Отдел" field={at('destination')}>
                                    <CustomSelect variant="ios" value={block.destinationId ? String(block.destinationId) : ''}
                                                  placeholder="Выберите отдел"
                                                  onChange={(value) => {
                                                      edit(block.key, { destinationId: value ? Number(value) : null, typeId: null, values: {}, routedBy: '' });
                                                      forget(at('destination'), at('type'));
                                                  }}
                                                  options={active.map((item) => ({ value: String(item.id), label: item.title }))}
                                                  className={`w-full rounded-xl ${shown[at('destination')] ? ERROR_RING : ''}`} ariaLabel="Отдел запроса" />
                                </Row>
                                <Problem text={shown[at('destination')]} />
                                {types.length > 0 && (
                                    <>
                                        <Row label="Тип" field={at('type')}>
                                            <CustomSelect variant="ios" value={block.typeId ? String(block.typeId) : ''} placeholder="Выберите тип"
                                                          onChange={(value) => {
                                                              edit(block.key, { typeId: value ? Number(value) : null, values: {}, routedBy: '' });
                                                              forget(at('type'));
                                                          }}
                                                          options={types.map((item) => ({ value: String(item.id), label: item.title }))}
                                                          className={`w-full rounded-xl ${shown[at('type')] ? ERROR_RING : ''}`} ariaLabel="Тип запроса" />
                                        </Row>
                                        <Problem text={shown[at('type')]} />
                                    </>
                                )}
                                </>
                                )}
                                {(type?.fields || []).map((field) => (
                                    <React.Fragment key={field.key}>
                                        <Row label={field.label} optional={!field.required} field={at(`field:${field.key}`)}>
                                            <TypeField field={field} value={block.values?.[field.key]} problem={shown[at(`field:${field.key}`)]}
                                                       onChange={(value) => { edit(block.key, { values: { ...(block.values || {}), [field.key]: value } }); forget(at(`field:${field.key}`)); }} />
                                        </Row>
                                        <Problem text={shown[at(`field:${field.key}`)]} />
                                    </React.Fragment>
                                ))}
                                <Row label="Номер заказа" optional={!type?.order_required} field={at('order_number')}>
                                    <input value={block.orderNumber || ''} maxLength={limits?.order_number || 64} placeholder="Например, 4815162342"
                                           onChange={(event) => { edit(block.key, { orderNumber: event.target.value }); forget(at('order_number')); }}
                                           aria-label="Номер заказа" className={`${iosInput} py-2 ${shown[at('order_number')] ? ERROR_RING : ''}`} />
                                </Row>
                                <Problem text={shown[at('order_number')]} />
                            </div>
                        );
                    })}
                    <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 pt-2.5" data-field="files">
                        <input ref={fileRef} type="file" multiple className="hidden" onChange={pickFiles}
                               accept="image/*,video/*,.pdf,.doc,.docx,.xls,.xlsx,.txt,.zip" />
                        <button type="button" onClick={() => fileRef.current?.click()}
                                className={`inline-flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-[12.5px] font-medium text-blue-600 hover:bg-blue-50 ${shown.files ? ERROR_RING : ''}`}>
                            <Paperclip size={14} /> Фото, видео или файл
                        </button>
                        <span className="text-[12px] text-slate-400">текст запроса — комментарий выше</span>
                        <div className="w-full"><PickedFiles files={files} onRemove={(index) => setFiles(files.filter((_, i) => i !== index))} /></div>
                        {(shown.files || fileProblem) && <p className="w-full text-[12px] text-rose-600">{shown.files || fileProblem}</p>}
                    </div>
                </div>
            )}

            <button type="button" onClick={addManual}
                    className="inline-flex items-center gap-1.5 rounded-lg px-2 py-1.5 text-[12.5px] font-medium text-blue-600 hover:bg-blue-50">
                <Plus size={14} /> {blocks.length ? 'Ещё запрос в другой отдел' : 'Запрос в другой отдел'}
            </button>
        </section>
    );
});

export default CardRequests;
