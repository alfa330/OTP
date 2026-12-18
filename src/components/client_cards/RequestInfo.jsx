/* Справа от переписки запроса — вся информация о нём (владелец, 18.12.2026: «при нажатии на сам запрос в данной
 * части экрана открывается сама задача и чат с перепиской, так же с правой стороны вся информация»).
 *
 * Группы, как в «Настройках» iOS: статус и сроки, клиент, сам запрос, кто им занимается, действия. Подписи
 * слева серым, значения справа тёмным; пустое не выводится (шум). Что менять и кому — решает сервер (флаги
 * can_* в ответе); панель только рисует и зовёт обработчики Thread.
 */
import React, { useState } from 'react';
import {
    ChevronDown, ExternalLink, IdCard, Link2, Loader2, MessagesSquare, Shuffle, Tag, Timer, UserCheck, UserMinus, UserPlus,
} from 'lucide-react';

import CustomSelect from '../ui/CustomSelect';
import { iosBtnPrimary, iosCard, iosGroupLabel } from '../ui/ios';
import { CardDetailContent, useCardDetail } from './CardDetail';
import { fieldValueText, fmtWhen } from './cardRules';
import { Disclosure } from './motion';
import { OutgoingMark, RequestBadge } from './ui';

const TIMER_TONES = { red: 'bg-rose-50 text-rose-700', amber: 'bg-amber-50 text-amber-800', '': 'bg-slate-100 text-slate-600' };
const DUE_TONES = { red: 'font-medium text-rose-600', amber: 'text-amber-700', '': 'text-slate-500' };

/* Строка группы: подпись и значение; значение переносится, а не режется. */
const Row = ({ label, children }) => (
    <div className="flex items-start justify-between gap-3 px-4 py-2.5 text-[13px]">
        <span className="shrink-0 text-slate-500">{label}</span>
        <span className="min-w-0 break-words text-right text-slate-900">{children}</span>
    </div>
);

const Group = ({ title, children }) => {
    const rows = React.Children.toArray(children).filter(Boolean);
    if (!rows.length) return null;
    return (
        <section className="space-y-1.5">
            {title && <div className={iosGroupLabel}>{title}</div>}
            <div className={`${iosCard} divide-y divide-slate-100 overflow-hidden`}>{rows}</div>
        </section>
    );
};

/* Кнопка-строка группы «Действия»: значок и подпись, как пункт списка iOS. */
const Action = ({ icon: Icon, children, onClick, disabled = false, tone = 'text-blue-600', title = undefined }) => (
    <button type="button" onClick={onClick} disabled={disabled} title={title}
            className={`flex w-full items-center gap-2.5 px-4 py-2.5 text-left text-[13.5px] font-medium transition hover:bg-slate-50 active:bg-slate-100 disabled:opacity-50 ${tone}`}>
        <Icon size={16} className="shrink-0" aria-hidden="true" />
        <span className="min-w-0 flex-1">{children}</span>
    </button>
);

/* Обращение, из которого создан запрос, — раскрытием под строкой «Карточка клиента» (владелец, 18.12.2026: «при
   нажатии на карточку клиента не модальное окно, а просто раскрытие»). Читается при первом раскрытии и потом
   не перечитывается: свернули и раскрыли снова — на месте сразу. */
function ClientCard({ api, cardId, onOpenRequest = null }) {
    const [open, setOpen] = useState(false);
    const [asked, setAsked] = useState(false);
    const { detail, failed } = useCardDetail(api, asked ? cardId : null);
    const card = detail?.card;
    const toggle = () => {
        setAsked(true);
        setOpen((value) => !value);
    };
    return (
        <div data-client-card={cardId}>
            <button type="button" onClick={toggle} aria-expanded={open}
                    className="flex w-full items-center gap-2.5 px-4 py-2.5 text-left text-[13.5px] font-medium text-blue-600 transition hover:bg-slate-50 active:bg-slate-100">
                <IdCard size={16} className="shrink-0" aria-hidden="true" />
                <span className="min-w-0 flex-1">Карточка клиента</span>
                <ChevronDown size={16} aria-hidden="true"
                             className={`shrink-0 text-slate-400 transition-transform duration-300 ${open ? 'rotate-180' : ''}`} />
            </button>
            <Disclosure open={open}>
                <div className="border-t border-slate-100 px-4 pb-3.5 pt-3">
                    {card && (
                        <div className="mb-2 text-[12px] text-slate-500">
                            Обращение №{card.id} · {fmtWhen(card.created_at)}{card.operator_name ? ` · ${card.operator_name}` : ''}
                        </div>
                    )}
                    <CardDetailContent api={api} detail={detail} failed={failed} onOpenRequest={onOpenRequest} />
                </div>
            </Disclosure>
        </div>
    );
}

export default function RequestInfo({
    api = null, request, detail, timers = [], due = null, source = null, stageOptions = [], memberOptions = [], busy = '',
    canCorrectTopic = false, onStage, onTake, onAssign, onTransfer, onTopic, onJoin, onLeave, onCopyLink,
    onOpenRequest = null,
}) {
    const closed = Boolean(request.closed);
    const account = request.account;
    const participants = detail.participants || [];
    return (
        <div className="space-y-4" data-request-info>
            <Group title="Статус">
                <div className="space-y-2.5 px-4 py-3">
                    {detail.can_move ? (
                        <CustomSelect variant="ios" value={request.stage} options={stageOptions} className="w-full"
                                      ariaLabel="Статус запроса" disabled={Boolean(busy)} onChange={onStage} />
                    ) : (
                        <RequestBadge request={request} />
                    )}
                    {timers.length > 0 && (
                        <div className="flex flex-wrap items-center gap-1.5" data-request-timers>
                            <Timer size={13} className="text-slate-400" aria-hidden="true" />
                            {timers.map((item) => (
                                <span key={item.key} title={item.key === 'due' ? (due?.text || '') : ''}
                                      className={`inline-flex items-center gap-1 rounded-lg px-2 py-0.5 text-[12px] tabular-nums ${TIMER_TONES[item.tone] || TIMER_TONES['']}`}>
                                    <span className="text-slate-400">{item.label}</span> {item.text}
                                </span>
                            ))}
                        </div>
                    )}
                    {due && !timers.some((item) => item.key === 'due') && (
                        <div className={`text-[12.5px] ${DUE_TONES[due.tone] || DUE_TONES['']}`}>{due.text}</div>
                    )}
                    {detail.can_take && !closed && (
                        <button type="button" disabled={Boolean(busy)} onClick={onTake} className={`${iosBtnPrimary} w-full`}>
                            {busy === 'take' ? <Loader2 size={15} className="animate-spin" /> : <UserCheck size={15} />} Принять в работу
                        </button>
                    )}
                </div>
                {closed && (request.resolution || request.resolved_by_name) && (
                    <div className="px-4 py-3 text-[13px]">
                        <div className="text-slate-500">
                            {request.stage_label}{request.resolved_by_name ? ` · ${request.resolved_by_name}` : ''}
                            {request.resolved_at ? ` · ${fmtWhen(request.resolved_at)}` : ''}
                        </div>
                        {request.resolution && <div className="mt-0.5 whitespace-pre-wrap break-words text-slate-800">{request.resolution}</div>}
                    </div>
                )}
            </Group>

            <Group title="Клиент">
                {account && (
                    <div className="px-4 py-2.5 text-[13px]">
                        <a href={account.url} target="_blank" rel="noopener noreferrer"
                           className="inline-flex max-w-full items-start gap-1 font-medium text-blue-600 hover:underline">
                            <span className="min-w-0 break-words">{account.full_name || `${account.kind_label} · ID ${account.tez_id}`}</span>
                            <ExternalLink size={12} className="mt-[3px] shrink-0" aria-hidden="true" />
                        </a>
                        <div className="text-[12px] text-slate-500">{account.kind_label} · ID {account.tez_id}</div>
                    </div>
                )}
                {request.phone_text && <Row label="Телефон"><span className="tabular-nums">{request.phone_text}</span></Row>}
                {request.city && <Row label="Город">{request.city}</Row>}
                {api && request.card_id && <ClientCard api={api} cardId={request.card_id} onOpenRequest={onOpenRequest} />}
            </Group>

            <Group title="Запрос">
                {/* Путь причины уже стоит под заголовком запроса; здесь он — только если заголовок занят типом. */}
                {request.type_title && request.topic_title && <Row label="Причина">{request.topic_title}</Row>}
                {request.destination_title && <Row label="Отдел">{request.destination_title}</Row>}
                {request.order_number && <Row label="Заказ"><span className="tabular-nums">{request.order_number}</span></Row>}
                {(request.fields || []).map((field) => (
                    <Row key={field.label} label={field.label}>{fieldValueText(field)}</Row>
                ))}
                {source && (
                    <Row label="Источник">
                        <span className="inline-flex items-center gap-1" data-request-source={request.source}>
                            <MessagesSquare size={12} className="shrink-0 text-slate-400" aria-hidden="true" />
                            {source.url ? (
                                <a href={source.url} target="_blank" rel="noopener noreferrer" className="text-blue-600 hover:underline">
                                    {source.title ? `${source.label} · ${source.title}` : source.label}
                                </a>
                            ) : (source.title ? `${source.label} · ${source.title}` : source.label)}
                        </span>
                    </Row>
                )}
                {request.direction === 'out' && <Row label="Звонок"><OutgoingMark /></Row>}
                <Row label="Создал">
                    {request.created_by_name || '—'}
                    <span className="block text-[12px] text-slate-500">{fmtWhen(request.created_at)}</span>
                </Row>
            </Group>

            <Group title="Кто занимается">
                {detail.can_assign && memberOptions.length > 0 && !closed ? (
                    <div className="space-y-1 px-4 py-3">
                        <div className="text-[12px] text-slate-500">Ответственный</div>
                        <CustomSelect variant="ios" searchable value={request.assignee_id ? String(request.assignee_id) : ''}
                                      placeholder="Не назначен" options={memberOptions} className="w-full" disabled={Boolean(busy)}
                                      ariaLabel="Ответственный за запрос" onChange={onAssign} />
                    </div>
                ) : (
                    <Row label="Ответственный">{request.assignee_name || <span className="text-slate-400">ещё не принят</span>}</Row>
                )}
                {participants.length > 0 && (
                    <Row label="Участники">{participants.map((item) => item.name).join(', ')}</Row>
                )}
                {detail.can_join && <Action icon={UserPlus} onClick={onJoin} disabled={Boolean(busy)}>Присоединиться</Action>}
                {detail.joined && (
                    <Action icon={UserMinus} onClick={onLeave} disabled={Boolean(busy)} tone="text-slate-600"
                            title="Перестать следить за запросом">Отписаться</Action>
                )}
            </Group>

            <Group title="Действия">
                {canCorrectTopic && <Action icon={Tag} onClick={onTopic} disabled={Boolean(busy)}>Исправить причину</Action>}
                {detail.can_transfer && (detail.targets || []).length > 0 && !closed && (
                    <Action icon={Shuffle} onClick={onTransfer} disabled={Boolean(busy)}>Передать в другой отдел</Action>
                )}
                <Action icon={Link2} onClick={onCopyLink} title="Скопировать ссылку на запрос">Скопировать ссылку</Action>
            </Group>
        </div>
    );
}
