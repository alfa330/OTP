import React, { useEffect, useRef, useState } from 'react';

import { Multiselect, SearchSelect, VModal, noNav } from './crmKit';
import { CraftablePager } from './crmRequests';
import { EXECUTORS, OPERATORS, crmDate, leafLabel, requestById } from './crmFeed.js';
import { LEAVES } from './crmCatalog.js';
import { crmFormFields } from './crmModel.js';
import {
    NOTIFICATION_KINDS, TICKET_RESOLUTIONS, TICKET_STATUSES, TICKET_TABS, dayLabel, findTicket, me, noteRequired,
    notifications, relativeTime, rememberTicket, ticketListing, ticketNotePatch, ticketStatusPatch, ticketTabCounts,
    unreadCount,
} from './crmTicketsModel.js';

/* «Тикетная система → Тикеты», страница тикета и «Уведомления».
 *
 * Список и окно «Тикет N» — разметкой рабочей CRM (list-ticket-listing,
 * снято 30.11.2026) строка в строку: вкладки, фильтры, таблица, кнопки по
 * статусу, окно с итогом, комментарием и вставкой картинок. Страница тикета в
 * CRM при съёмке НЕ открывалась (открытие тикета могло отметиться в нём), —
 * здесь та же карточка CRM (breadcrumb, card-header, таблица) с полями
 * тикета, комментариями и историей, а действия — те же, что в списке.
 *
 * «Уведомления» — разметкой notification-listing (своя вёрстка nf-*).
 *
 * Всё учебное: статусы и комментарии живут в попытке и никуда не уходят.
 */

const fmt = (ms) => (ms ? crmDate(ms) : '');

/* Картинки из буфера: как в CRM, «Ctrl+V» в область — превью, крестик убирает.
   Файл никуда не загружается — в попытке живёт ссылка на него в браузере. */
const UploadArea = ({ images, onChange }) => {
    const [active, setActive] = useState(false);
    const ref = useRef(null);
    useEffect(() => {
        if (!active) return undefined;
        const doc = ref.current?.ownerDocument;
        const away = (event) => { if (ref.current && !ref.current.contains(event.target)) setActive(false); };
        doc?.addEventListener('click', away);
        return () => doc?.removeEventListener('click', away);
    }, [active]);
    const take = (files) => {
        const added = [...files].filter((file) => file.type?.startsWith('image/') && file.size <= 2 * 1024 * 1024)
            .map((file) => (typeof URL !== 'undefined' && URL.createObjectURL ? URL.createObjectURL(file) : file.name));
        if (added.length) onChange([...images, ...added]);
    };
    return (
        <div ref={ref} className={`upload-area${active ? ' active' : ''}`}
            onClick={() => setActive(true)}
            onPaste={(event) => take([...(event.clipboardData?.items || [])]
                .filter((item) => item.type.indexOf('image') !== -1).map((item) => item.getAsFile()).filter(Boolean))}
            onDragOver={(event) => event.preventDefault()}
            onDrop={(event) => { event.preventDefault(); take(event.dataTransfer?.files || []); }}>
            <p>Нажмите и вставьте сюда изображения с весом не более 2МБ (Ctrl+V)</p>
            {images.length ? (
                <div className="image-container">
                    {images.map((src, index) => (
                        <div key={src} className="image-preview">
                            <img src={src} alt="Загруженное изображение" />
                            <span className="remove-image" onClick={(event) => {
                                event.stopPropagation();
                                onChange(images.filter((_, at) => at !== index));
                            }}>&#x2716;</span>
                        </div>
                    ))}
                </div>
            ) : null}
        </div>
    );
};

/** Окно «Тикет N» — смена статуса с комментарием (ticket-modal рабочей CRM). */
const TicketModal = ({ ui, ticket, status, onClose }) => {
    const [note, setNote] = useState('');
    const [resolution, setResolution] = useState('');
    const [images, setImages] = useState([]);
    const submit = () => {
        const result = ticketStatusPatch(ui.world, ticket, status, { note, resolution, images });
        if (result.error) {
            ui.set({ crmNote: { title: 'Ошибка', text: result.error, type: 'error' } });
            return;
        }
        ui.act(`lt_status_${status}`, result.patch, { ticket: ticket.id, status, note });
        if (ui.emit) ui.emit('crm.ticket_status', { ticket: ticket.id, status, own: Boolean(ticket.own) });
        onClose();
    };
    return (
        <VModal name="ticket-modal" width={1000} scrollable onClose={onClose}>
            <h4 className="modal-title">Тикет {ticket.id}</h4>
            <div className="text-center">
                <form onSubmit={(event) => { event.preventDefault(); submit(); }}>
                    {status === 'closed' ? (
                        <div className="form-group">
                            <div className="row col-md-12">
                                <div className="col-md-3 text-md-right">
                                    <label htmlFor="resolution" className="col-form-label text-md-right">Итог</label>
                                </div>
                                <div className="col-md-9 text-left">
                                    <select name="resolution" id="resolution" className="form-control" required value={resolution}
                                        onChange={(event) => setResolution(event.target.value)}>
                                        <option value="" disabled hidden />
                                        {TICKET_RESOLUTIONS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                                    </select>
                                </div>
                            </div>
                        </div>
                    ) : null}
                    <div className="form-group">
                        <div className="row col-md-12">
                            <div className="col-md-3 text-md-right">
                                <label htmlFor="note" className="col-form-label text-md-right">Комментарий</label>
                            </div>
                            <div className="col-md-9 text-left">
                                <textarea className={`form-control${ui.t('lt_note')}`} name="note" required={noteRequired(status)} value={note}
                                    placeholder="Нажмите Shift + Enter для новой строки"
                                    onChange={(event) => setNote(event.target.value)}
                                    onKeyDown={(event) => {
                                        /* Как в CRM: Enter отправляет, Shift+Enter — новая строка. */
                                        if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); submit(); }
                                    }} />
                            </div>
                        </div>
                    </div>
                    <div className="form-group">
                        <div className="row col-md-12">
                            <div className="col-md-3 text-md-right">
                                <label htmlFor="image" className="col-form-label text-md-right" />
                            </div>
                            <div className="col-md-9 text-left">
                                <UploadArea images={images} onChange={setImages} />
                            </div>
                        </div>
                    </div>
                    <button type="submit" className={`btn btn-sm btn-primary${ui.t('lt_modal_send')}`}>Отправить</button>
                </form>
            </div>
        </VModal>
    );
};

/* Кнопки тикета по его статусу — те же, что в списке рабочей CRM. */
const TicketButtons = ({ ui, ticket, onModal, inline = false }) => {
    const take = () => {
        const result = ticketStatusPatch(ui.world, ticket, 'in_progress');
        ui.act('lt_take', result.patch, { ticket: ticket.id });
        if (ui.emit) ui.emit('crm.ticket_status', { ticket: ticket.id, status: 'in_progress', own: Boolean(ticket.own) });
    };
    const moderate = () => {
        const result = ticketStatusPatch(ui.world, ticket, 'moderation');
        ui.act('lt_moderate', result.patch, { ticket: ticket.id });
    };
    const wrap = inline ? 'col-auto mr-1 mb-1' : 'col-auto';
    return (
        <>
            {ticket.actions.includes('take_on') ? (
                <div className={wrap}>
                    <form onSubmit={(event) => { event.preventDefault(); take(); }}>
                        <button type="submit" className={`btn btn-sm btn-success${ui.t('lt_take')}`}> Взять в работу </button>
                    </form>
                </div>
            ) : null}
            {ticket.actions.includes('process') ? (
                <div className={wrap}>
                    <form onSubmit={(event) => { event.preventDefault(); onModal(ticket, 'waiting_response'); }}>
                        <button type="submit" className={`btn btn-sm btn-primary${ui.t('lt_process')}`}> Обработан </button>
                    </form>
                </div>
            ) : null}
            {ticket.actions.includes('moderate') ? (
                <div className={`${wrap} mb-1`}>
                    <button type="button" onClick={moderate} className="btn btn-sm btn-primary">Модерация</button>
                </div>
            ) : null}
            {ticket.actions.includes('return_back') || ticket.actions.includes('close') ? (
                <div className={`d-flex ${wrap} mb-1`}>
                    {ticket.actions.includes('return_back') ? (
                        <button type="button" onClick={() => onModal(ticket, 'new')} className="btn btn-sm btn-warning">Вернуть на доработку</button>
                    ) : null}
                    {ticket.actions.includes('close') ? (
                        <button type="button" onClick={() => onModal(ticket, 'closed')} className={`btn btn-sm btn-danger${ui.t('lt_close')}`}>Закрыть</button>
                    ) : null}
                </div>
            ) : null}
            {ticket.actions.includes('restore') ? (
                <div className={wrap}>
                    <button type="button" onClick={() => onModal(ticket, 'new')} className="btn btn-sm btn-success">Восстановить</button>
                </div>
            ) : null}
        </>
    );
};

const EMPTY = { period_from: '', period_to: '', search: '', owner: '', status_id: '', type_id: null };

/** Страница «Тикеты» — список. */
export const TicketList = ({ ui }) => {
    const { world } = ui;
    const [tab, setTab] = useState(world.ticketTab || '');
    const [draft, setDraft] = useState(EMPTY);
    const [filters, setFilters] = useState(EMPTY);
    const [page, setPage] = useState(1);
    const [perPage, setPerPage] = useState(10);
    const [modal, setModal] = useState(null);

    const { rows, total } = ticketListing(world, { tab, filters, page, perPage });
    const counts = ticketTabCounts(world);
    const lastPage = Math.max(1, Math.ceil(total / perPage));
    const from = total ? (page - 1) * perPage + 1 : 0;
    const to = Math.min(total, from + rows.length - 1);
    const operators = [...new Set([me(world), ...EXECUTORS, ...OPERATORS])].map((name) => ({ value: name, label: name }));
    const types = LEAVES.filter((leaf) => leaf.ticket).map((leaf) => ({ value: leaf.id, label: leafLabel(leaf.id) || leaf.title }));
    const apply = () => { setFilters(draft); setPage(1); ui.pick('lt_filter_apply', null, { filters: draft }); };
    const open = (ticket) => ui.go('ticket_show', { ticketOpen: ticket.id, ...rememberTicket(world, ticket) }, 'lt_row_show',
        { ticket: ticket.id, own: Boolean(ticket.own) });

    return (
        <div className="row">
            <div className="col">
                <div className="card">
                    <nav aria-label="breadcrumb">
                        <ol className="breadcrumb">
                            <li className="breadcrumb-item"><a href="#" onClick={(e) => { noNav(e); ui.crumb('home'); }}>Главная</a></li>
                            <li className="breadcrumb-item active" aria-current="page">Тикеты</li>
                        </ol>
                    </nav>
                    <div className="card-header">
                        <i className="fa fa-align-justify" /> Тикеты
                    </div>
                    <ul className="nav nav-tabs px-3 pt-2">
                        {TICKET_TABS.map(([key, title]) => (
                            <li key={key || 'all'} className="nav-item">
                                <a href="#" className={`nav-link${tab === key ? ' active' : ''}${ui.t(`lt_tab_${key || 'all'}`)}`}
                                    onClick={(e) => {
                                        noNav(e);
                                        setTab(key);
                                        setPage(1);
                                        ui.touch(`lt_tab_${key || 'all'}`, { ticketTab: key });
                                    }}>
                                    {title}
                                    {key ? <>{' '}<span className="badge badge-secondary">{counts[key]}</span></> : null}
                                </a>
                            </li>
                        ))}
                    </ul>
                    <div className="card-body">
                        <div className="card-block">
                            <form onSubmit={(event) => { event.preventDefault(); apply(); }}>
                                <div className="row mb-2">
                                    <div className="col-md-2 form-group">
                                        <label className="small">Время обновления с</label>
                                        <input type="date" className="form-control form-control-sm" value={draft.period_from}
                                            onChange={(event) => setDraft({ ...draft, period_from: event.target.value })} />
                                    </div>
                                    <div className="col-md-2 form-group">
                                        <label className="small">Время обновления по</label>
                                        <input type="date" className="form-control form-control-sm" value={draft.period_to}
                                            onChange={(event) => setDraft({ ...draft, period_to: event.target.value })} />
                                    </div>
                                    <div className="col-md-2 form-group">
                                        <label className="small">Поиск</label>
                                        <div className="input-group input-group-sm">
                                            <input className={`form-control${ui.t('lt_search')}`} placeholder="Номер В/У, телефон..." value={draft.search}
                                                onChange={(event) => {
                                                    setDraft({ ...draft, search: event.target.value });
                                                    ui.touch('lt_search', null, { search: event.target.value });
                                                }}
                                                onKeyUp={(event) => { if (event.key === 'Enter') apply(); }} />
                                            <span className="input-group-append">
                                                <button type="button" className={`btn btn-primary${ui.t('lt_filter_apply')}`} onClick={apply}><i className="fa fa-search" /></button>
                                            </span>
                                        </div>
                                    </div>
                                    <div className="col-md-3 form-group">
                                        <label className="small">Оператор</label>
                                        <SearchSelect id="lt-owner" small value={draft.owner} options={operators} emptyLabel="—"
                                            onSelect={(owner) => setDraft({ ...draft, owner: owner || '' })} />
                                    </div>
                                    <div className="col-md-2 form-group">
                                        <label className="small">Статус</label>
                                        <select className="form-control form-control-sm" value={draft.status_id}
                                            onChange={(event) => setDraft({ ...draft, status_id: event.target.value })}>
                                            <option value="">—</option>
                                            {TICKET_STATUSES.map((status) => <option key={status.id} value={status.id}>{status.title}</option>)}
                                        </select>
                                    </div>
                                    <div className="col-md-3 form-group">
                                        <label className="small">Тип обращения</label>
                                        <Multiselect id="lt-type" small value={draft.type_id} placeholder="Тип обращения" options={types}
                                            onSelect={(typeId) => setDraft({ ...draft, type_id: typeId })} />
                                    </div>
                                    <div className="col-md-1 form-group">
                                        <label className="small">На стр.</label>
                                        <select className="form-control form-control-sm" value={String(perPage)}
                                            onChange={(event) => { setPerPage(Number(event.target.value)); setPage(1); }}>
                                            {[10, 25, 50, 100, 250, 500].map((n) => <option key={n} value={n}>{n}</option>)}
                                        </select>
                                    </div>
                                </div>
                                <div className="row">
                                    <div className="col form-group">
                                        <button type="submit" className="btn btn-sm btn-primary ml-2"><i className="fa fa-filter" /> Применить</button>
                                        <button type="button" className="btn btn-sm btn-outline-secondary ml-2"
                                            onClick={() => { setDraft(EMPTY); setFilters(EMPTY); setPage(1); }}>Сбросить</button>
                                    </div>
                                </div>
                            </form>
                            {/* Шире окна тренажёра — прокрутка вбок (wt-scroll-x, crmFrame.jsx). */}
                            <div className="wt-scroll-x wt-scroll-x--actions">
                                <table className="table table-hover table-listing">
                                    <thead>
                                        <tr>
                                            <th><a><span className="fa fa-sort-amount-desc" /> ID</a></th>
                                            <th><a><span className="fa" /> Номер обращения</a></th>
                                            <th>Тип обращения</th>
                                            <th>Номер телефона</th>
                                            <th>Номер В/У</th>
                                            <th><a><span className="fa" /> ФИО исполнителя</a></th>
                                            <th><a><span className="fa" /> Статус</a></th>
                                            <th><a><span className="fa" /> Создан</a></th>
                                            <th><a><span className="fa" /> Время обновления</a></th>
                                            <th>Среднее время решения (секунд)</th>
                                            <th>Оператор закрывший тикет</th>
                                            <th />
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {rows.map((ticket) => (
                                            <tr key={ticket.id}>
                                                <td>{ticket.id}</td>
                                                <td>
                                                    <a href="#" onClick={(e) => {
                                                        noNav(e);
                                                        /* «Номер обращения» — ссылка на обращение: своё — из
                                                           попытки, чужое — то же обращение фона. */
                                                        const own = ticket.own
                                                            ? (world.crmRequests || []).find((item) => item.id === ticket.request_id) : null;
                                                        const shown = own ? ownShown(world, own) : requestById(world.nowMs, ticket.request_id);
                                                        if (shown) ui.go('request_show', { crmShown: shown }, 'lt_request', { id: ticket.request_id });
                                                    }}>{ticket.request_id}</a>
                                                </td>
                                                <td>{ticket.type.parent ? `${ticket.type.parent.title} - ` : ''}{ticket.type.title}</td>
                                                <td>{ticket.request.phone}</td>
                                                <td>{ticket.request.driver_license ?? ''}</td>
                                                <td>{ticket.user ? ticket.user.full_name : 'Не указан'}</td>
                                                <td>
                                                    {ticket.status.title}
                                                    {ticket.sla_due_at && ['new', 'in_progress'].includes(ticket.status.code) ? (
                                                        <div className={`small ${ticket.sla_overdue ? 'text-danger font-weight-bold' : 'text-muted'}`}>
                                                            {ticket.sla_overdue ? 'просрочен' : 'срок'}: {fmt(ticket.sla_due_at)}
                                                        </div>
                                                    ) : null}
                                                </td>
                                                <td>{fmt(ticket.created_at)}</td>
                                                <td>{fmt(ticket.updated_at)}</td>
                                                <td>{ticket.status.code === 'closed' ? <span>{ticket.solution_time}</span> : null}</td>
                                                <td>{ticket.status.code === 'closed' ? <span>{ticket.operator ? ticket.operator.full_name : ''}</span> : null}</td>
                                                <td className="d-table-cell">
                                                    <div className="row no-gutters">
                                                        <TicketButtons ui={ui} ticket={ticket} onModal={(item, status) => setModal({ ticket: item, status })} />
                                                        <div className="col-auto">
                                                            <a className={`btn btn-sm btn-spinner btn-info${ui.t('lt_row_show')}`} href="#" title="Показать" role="button"
                                                                onClick={(e) => { noNav(e); open(ticket); }}>
                                                                <i className="fa fa-eye" />
                                                            </a>
                                                        </div>
                                                        <div className="col-auto">
                                                            <a className="btn btn-sm btn-spinner btn-info" href="#" title="Правка" role="button"
                                                                onClick={(e) => { noNav(e); open(ticket); }}>
                                                                <i className="fa fa-edit" />
                                                            </a>
                                                        </div>
                                                    </div>
                                                </td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                            {modal ? <TicketModal ui={ui} ticket={modal.ticket} status={modal.status} onClose={() => setModal(null)} /> : null}
                            {total > 0 ? (
                                <div className="row">
                                    <div className="col-sm">
                                        <span className="pagination-caption"> {from} to {to} of total {total} items.</span>
                                    </div>
                                    <div className="col-sm-auto">
                                        <CraftablePager page={page} last={lastPage} onGo={(next) => setPage(Math.min(lastPage, Math.max(1, next)))} />
                                    </div>
                                </div>
                            ) : null}
                            {!rows.length ? (
                                <div className="no-items-found">
                                    <i className="icon-magnifier" />
                                    <h3>Не найдено</h3>
                                    <p>Попробуйте изменить ключевые слова или ввести новые</p>
                                </div>
                            ) : null}
                        </div>
                    </div>
                </div>
            </div>
        </div>
    );
};

/* Своё обращение — строкой для страницы «Обращение» (та же, что из списка). */
const ownShown = (world, request) => ({
    id: request.id,
    at: request.at,
    operator: request.operator || me(world),
    fields: crmFormFields(request),
    ticket: request.ticketNo,
});

const STATUS_BADGE = {
    new: 'badge-info', in_progress: 'badge-primary', waiting_response: 'badge-warning',
    closed: 'badge-secondary', postponed: 'badge-light', moderation: 'badge-dark',
};

const resolutionTitle = (code) => (TICKET_RESOLUTIONS.find(([value]) => value === code) || [])[1] || '';

/** Страница тикета: поля, кнопки по статусу, комментарии и история. */
export const TicketShow = ({ ui }) => {
    const { world } = ui;
    const ticket = findTicket(world, world.ticketOpen);
    const [tab, setTab] = useState('notes');
    const [note, setNote] = useState('');
    const [images, setImages] = useState([]);
    const [modal, setModal] = useState(null);
    if (!ticket) {
        return (
            <div className="container-xl"><div className="card"><div className="card-body">
                <div className="alert alert-secondary mb-0">Тикет не найден.</div>
            </div></div></div>
        );
    }
    const comments = ticket.notes.filter((item) => item.kind === 'comment' || item.text);
    const history = ticket.notes.filter((item) => item.kind === 'status');
    const send = () => {
        const result = ticketNotePatch(world, ticket, note, images);
        if (result.error) { ui.set({ crmNote: { title: 'Ошибка', text: result.error, type: 'error' } }); return; }
        ui.act('lt_comment', result.patch, { ticket: ticket.id });
        if (ui.emit) ui.emit('crm.ticket_comment', { ticket: ticket.id, own: Boolean(ticket.own) });
        setNote('');
        setImages([]);
    };
    const statusLabel = (code) => (TICKET_STATUSES.find((item) => item.code === code) || {}).title || code;
    return (
        <div className="container-xl">
            <div className="card">
                <nav aria-label="breadcrumb">
                    <ol className="breadcrumb">
                        <li className="breadcrumb-item"><a href="#" onClick={(e) => { noNav(e); ui.crumb('home'); }}>Главная</a></li>
                        <li className="breadcrumb-item"><a href="#" onClick={(e) => { noNav(e); ui.go('tickets', {}, 'crumb_tickets'); }}>Тикеты</a></li>
                        <li className="breadcrumb-item active" aria-current="page">Тикет №{ticket.id}</li>
                    </ol>
                </nav>
                <div className="card-header d-flex justify-content-between align-items-center">
                    <div><i className="fa fa-ticket" /> Тикет №{ticket.id}{' '}
                        <span className={`badge ${STATUS_BADGE[ticket.status.code] || 'badge-secondary'}`}>{ticket.status.title}</span>
                    </div>
                    <div className="row no-gutters">
                        <TicketButtons ui={ui} ticket={ticket} inline onModal={(item, status) => setModal({ ticket: item, status })} />
                    </div>
                </div>
                <div className="card-body">
                    <div className="row">
                        <div className="col-md-6">
                            <table className="table table-sm mb-3">
                                <tbody>
                                    <tr><th style={{ width: '45%' }}>Номер обращения</th><td>{ticket.request_id}</td></tr>
                                    <tr><th>Тип обращения</th><td>{ticket.type.parent ? `${ticket.type.parent.title} - ` : ''}{ticket.type.title}</td></tr>
                                    <tr><th>Номер телефона</th><td>{ticket.request.phone}</td></tr>
                                    <tr><th>Номер В/У</th><td>{ticket.request.driver_license || ''}</td></tr>
                                    {ticket.park ? <tr><th>Таксопарк</th><td>{ticket.park}{ticket.city ? `, ${ticket.city}` : ''}</td></tr> : null}
                                    {ticket.executors?.length ? <tr><th>Отдел</th><td>{ticket.executors.join(', ')}</td></tr> : null}
                                </tbody>
                            </table>
                        </div>
                        <div className="col-md-6">
                            <table className="table table-sm mb-3">
                                <tbody>
                                    <tr><th style={{ width: '45%' }}>Статус</th><td>{ticket.status.title}</td></tr>
                                    <tr><th>ФИО исполнителя</th><td>{ticket.user ? ticket.user.full_name : 'Не указан'}</td></tr>
                                    <tr><th>Создан</th><td>{fmt(ticket.created_at)}</td></tr>
                                    <tr><th>Время обновления</th><td>{fmt(ticket.updated_at)}</td></tr>
                                    {ticket.sla_due_at ? <tr><th>Срок</th><td className={ticket.sla_overdue ? 'text-danger' : ''}>{fmt(ticket.sla_due_at)}</td></tr> : null}
                                    {ticket.resolution ? <tr><th>Итог</th><td>{resolutionTitle(ticket.resolution)}</td></tr> : null}
                                </tbody>
                            </table>
                        </div>
                    </div>

                    <ul className="nav nav-tabs">
                        <li className="nav-item">
                            <a href="#" className={`nav-link${tab === 'notes' ? ' active' : ''}`} onClick={(e) => { noNav(e); setTab('notes'); }}>
                                Комментарии {comments.length ? <span className="badge badge-secondary">{comments.length}</span> : null}
                            </a>
                        </li>
                        <li className="nav-item">
                            <a href="#" className={`nav-link${tab === 'history' ? ' active' : ''}`} onClick={(e) => { noNav(e); setTab('history'); }}>История</a>
                        </li>
                    </ul>
                    <div className="border border-top-0 p-3">
                        {tab === 'notes' ? (
                            <>
                                {comments.length ? comments.map((item, index) => (
                                    <div key={index} className="mb-3">
                                        <div className="small text-muted">
                                            <strong className="text-body">{item.author}</strong> · {fmt(item.at)}
                                            {item.kind === 'status' ? <> · {statusLabel(item.from)} → {statusLabel(item.to)}</> : null}
                                            {item.resolution ? <> · {resolutionTitle(item.resolution)}</> : null}
                                        </div>
                                        <div style={{ whiteSpace: 'pre-wrap' }}>{item.text}</div>
                                        {(item.images || []).length ? (
                                            <div className="image-container">
                                                {item.images.map((src) => <div key={src} className="image-preview"><img src={src} alt="" /></div>)}
                                            </div>
                                        ) : null}
                                    </div>
                                )) : <p className="text-muted mb-3">Комментариев пока нет.</p>}
                                <form onSubmit={(event) => { event.preventDefault(); send(); }}>
                                    <textarea className={`form-control mb-2${ui.t('lt_comment_text')}`} rows={3} value={note}
                                        placeholder="Комментарий. Нажмите Shift + Enter для новой строки"
                                        onChange={(event) => setNote(event.target.value)}
                                        onKeyDown={(event) => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); send(); } }} />
                                    <UploadArea images={images} onChange={setImages} />
                                    <button type="submit" className={`btn btn-sm btn-primary mt-2${ui.t('lt_comment')}`}>
                                        <i className="fa fa-comment-o" /> Добавить комментарий
                                    </button>
                                </form>
                            </>
                        ) : (
                            <table className="table table-sm mb-0">
                                <thead><tr><th>Когда</th><th>Кто</th><th>Статус</th><th>Комментарий</th></tr></thead>
                                <tbody>
                                    <tr><td>{fmt(ticket.created_at)}</td><td>{ticket.author || '—'}</td><td>Новый</td><td>Тикет создан из обращения №{ticket.request_id}</td></tr>
                                    {history.map((item, index) => (
                                        <tr key={index}>
                                            <td>{fmt(item.at)}</td>
                                            <td>{item.author}</td>
                                            <td>{statusLabel(item.from)} → {statusLabel(item.to)}</td>
                                            <td style={{ whiteSpace: 'pre-wrap' }}>{item.text}{item.resolution ? ` (${resolutionTitle(item.resolution)})` : ''}</td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        )}
                    </div>
                </div>
            </div>
            {modal ? <TicketModal ui={ui} ticket={modal.ticket} status={modal.status} onClose={() => setModal(null)} /> : null}
        </div>
    );
};

/** «Уведомления» — разметкой notification-listing рабочей CRM. */
export const NotificationsPage = ({ ui }) => {
    const { world } = ui;
    const [status, setStatus] = useState('all');
    const [search, setSearch] = useState('');
    const [searched, setSearched] = useState('');
    const all = notifications(world);
    const unread = unreadCount(world);
    const needle = searched.trim().toLowerCase();
    const items = all.filter((item) => (status === 'unread' ? item.unread : true)
        && (!needle || `${item.title} ${item.category}`.toLowerCase().includes(needle)));
    const groups = [];
    for (const item of items) {
        const label = dayLabel(item.created_at, world.nowMs);
        const last = groups[groups.length - 1];
        if (last && last.label === label) last.items.push(item);
        else groups.push({ label, items: [item] });
    }
    const markRead = (ids) => ui.set({ ntRead: [...new Set([...(world.ntRead || []), ...ids])] });
    const openItem = (item) => {
        markRead([item.id]);
        if (!item.ticketId) return;
        const patch = item.ticket ? rememberTicket(world, item.ticket) : {};
        ui.go('ticket_show', { ticketOpen: item.ticketId, ...patch }, 'nt_open', { ticket: item.ticketId });
    };
    return (
        <div className="nf">
            <div className="nf-card">
                <div className="nf-head">
                    <div>
                        <h1>Уведомления</h1>
                        <div className="nf-sub">
                            {unread > 0 ? <span>Непрочитанных: {unread}</span> : <span>Все уведомления прочитаны</span>}
                        </div>
                    </div>
                    {unread > 0 ? (
                        <button type="button" className="btn btn-outline-primary btn-sm"
                            onClick={() => markRead(all.map((item) => item.id))}>
                            <i className="fa fa-check-square-o" />&nbsp; Прочитать все
                        </button>
                    ) : null}
                </div>
                <div className="nf-toolbar">
                    <div className="nf-tabs">
                        <button type="button" className={status === 'all' ? 'active' : ''} onClick={() => setStatus('all')}>Все</button>
                        <button type="button" className={status === 'unread' ? 'active' : ''} onClick={() => setStatus('unread')}>
                            Непрочитанные {unread > 0 ? <span className="nf-count">{unread}</span> : null}
                        </button>
                    </div>
                    <form className="nf-search" onSubmit={(event) => { event.preventDefault(); setSearched(search); }}>
                        <i className="fa fa-search" />
                        <input className="form-control form-control-sm" placeholder="Поиск по тексту, номеру тикета, ФИО"
                            value={search} onChange={(event) => setSearch(event.target.value)} />
                        {search ? (
                            <button type="button" className="nf-clear" title="Очистить" onClick={() => { setSearch(''); setSearched(''); }}>
                                <i className="fa fa-times" />
                            </button>
                        ) : null}
                    </form>
                    <select className="form-control form-control-sm nf-per-page" defaultValue="25" title="Сколько показывать на странице">
                        <option value="10">по 10</option>
                        <option value="25">по 25</option>
                        <option value="50">по 50</option>
                        <option value="100">по 100</option>
                    </select>
                </div>
                <div className="nf-list">
                    {groups.map((group) => (
                        <React.Fragment key={group.label}>
                            <div className="nf-day">{group.label}</div>
                            {group.items.map((item) => {
                                const kind = NOTIFICATION_KINDS[item.kind] || NOTIFICATION_KINDS.other;
                                return (
                                    <div key={item.id} className={`nf-item nf-kind-${item.kind}${item.unread ? ' unread' : ''}`}>
                                        <div className="nf-icon"><i className={`fa ${kind.icon}`} /></div>
                                        <div className="nf-body">
                                            {item.ticketId ? (
                                                <a href="#" className={`nf-title d-block${ui.t('nt_open')}`} onClick={(e) => { noNav(e); openItem(item); }}>{item.title}</a>
                                            ) : <div className="nf-title">{item.title}</div>}
                                            <div className="nf-meta">
                                                <span className="nf-tag">{kind.label}</span>
                                                {item.category ? <span className="nf-category">{item.category}</span> : null}
                                            </div>
                                        </div>
                                        <div className="nf-side">
                                            <span className="nf-time" title={crmDate(item.created_at)}>{relativeTime(item.created_at, world.nowMs)}</span>
                                        </div>
                                    </div>
                                );
                            })}
                        </React.Fragment>
                    ))}
                    {!items.length ? (
                        <div className="nf-empty">
                            <div><i className={`fa ${searched ? 'fa-search' : 'fa-bell-slash-o'}`} /></div>
                            {searched ? <h3>Ничего не нашлось</h3> : status === 'unread' ? <h3>Непрочитанных нет</h3> : <h3>Уведомлений нет</h3>}
                            {status === 'unread' && !searched ? <div>Здесь появятся новые уведомления о тикетах и акциях</div> : null}
                        </div>
                    ) : null}
                </div>
                {items.length ? (
                    <div className="nf-foot">
                        <span>1–{items.length} из {items.length}</span>
                    </div>
                ) : null}
            </div>
        </div>
    );
};
