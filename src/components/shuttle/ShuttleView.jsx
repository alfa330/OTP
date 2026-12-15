import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import {
    BusFront, CheckCircle2, ChevronRight, Download, FileSpreadsheet, Inbox, Loader2, SearchX, Undo2,
} from 'lucide-react';
import { APPLE_FONT, IosMenu, IosSegmented, iosBtnGhost, iosCard } from '../ui/ios';
import ShuttleJournal from './ShuttleJournal';
import ShuttleTicketSheet from './ShuttleTicketSheet';
import {
    blobErrorOf, exportCaption, fileNameFromDisposition, fmtShort, fmtStamp, groupByExport, shortDriverId,
    ticketsLabel,
} from './shuttleMeta';
import {
    ConfirmSheet, CopyValue, EmptyState, NewDot, SearchField, SectionTitle, TOOLBAR_BTN_PRIMARY, saveBlob,
} from './shuttleUi';

/*
 * Раздел «Шаттл» — доска СЗоК для регистраций водителей в тарифе «Шаттл»
 * (владелец, 15.12.2026; «аккуратно и удобно в стиле iOS/macOS» — он же).
 *
 * Обращение заводят в «Обращениях» (тематика «Регистрация в тарифе «Шаттл»»),
 * оттуда оно уходит в группу Telegram и попадает сюда. СВ ведут учёт: сначала
 * новые, ниже обработанные. «Выгрузить» отдаёт все новые файлом тому, кто
 * нажал, и переводит их в обработанные — одним действием на сервере, поэтому
 * два СВ, нажавшие разом, одно обращение не получат оба.
 *
 * Как это выглядит и почему:
 * • Список — как Mail в macOS: у нового синяя точка и полужирное имя, у
 *   обработанного — обычное. Цвет ничего больше не значит.
 * • Обработанные — группами по выгрузке: шапка группы говорит «когда, кто и
 *   сколько» один раз, а не в каждой строке.
 * • Строка открывает карточку водителя — там всё целиком и копируется по
 *   нажатию; в самой строке копируются driver_id, ВУ и телефон.
 * • Подтверждения — окном, как системный alert: выгрузку вернёт только
 *   суперадмин, а откат меняет то, что СВ уже отдали в работу.
 * • Суперадмину — «Доска | Журнал» и «···» в шапке каждой выгрузки: файл ещё
 *   раз и откат.
 */

const errorOf = (requestError, fallback) => requestError?.response?.data?.error || fallback;
const SEARCH_DEBOUNCE_MS = 300;

/* Сетка колонок у «Новых» и «Обработанных» ОДНА (table-fixed + общие ширины):
   таблицы стоят друг под другом, и колонки обязаны совпадать. Порядок — как
   у владельца (водитель, driver_id, ВУ, машина, парк, телефон), затем когда и
   кем заведено, последней — шеврон, как у строки списка iOS. */
const COLUMNS = [
    { label: 'Водитель', width: '21%' },
    { label: 'driver_id', width: '12%' },
    { label: 'Номер ВУ', width: '10%' },
    { label: 'Машина', width: '18%' },
    { label: 'Таксопарк', width: '11%' },
    { label: 'Телефон', width: '12%' },
    { label: 'Поступило', width: '13%' },
    { label: '', width: '3%' },
];
const TH = 'truncate px-3 py-2 text-left text-[12px] font-medium text-slate-500';
const TD = 'truncate px-3 py-3 align-middle';

const Header = ({ actions }) => (
    <header className="mb-4 flex flex-wrap items-center justify-between gap-x-4 gap-y-3">
        <div className="flex min-w-0 items-center gap-3">
            <span className="grid h-12 w-12 shrink-0 place-items-center rounded-[14px] bg-gradient-to-br from-sky-400 to-blue-600 text-white shadow-[0_6px_16px_rgba(37,99,235,0.28)]">
                <BusFront size={24} strokeWidth={2} />
            </span>
            <div className="min-w-0 grow basis-0">
                <h1 className="text-[22px] font-bold leading-tight tracking-tight text-slate-900">Шаттл</h1>
                <p className="mt-0.5 text-[13px] text-slate-500">Регистрации водителей в тарифе «Шаттл» из «Обращений»</p>
            </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">{actions}</div>
    </header>
);

/* Строка таблицы (компьютер). Нажатие или Enter — карточка водителя. */
const DesktopRow = ({ item, fresh, onOpen }) => (
    <tr
        tabIndex={0}
        onClick={() => onOpen(item)}
        onKeyDown={(event) => { if (event.key === 'Enter') onOpen(item); }}
        className="group cursor-pointer outline-none transition hover:bg-slate-50 focus-visible:bg-blue-50/60"
    >
        <td className={TD}>
            <span className="flex min-w-0 items-center gap-2.5">
                <NewDot on={fresh} />
                <span className={`truncate ${fresh ? 'font-semibold text-slate-900' : 'text-slate-700'}`}
                      title={item.driver_name}>
                    {item.driver_name || '—'}
                </span>
                {item.cancelled && (
                    <span className="shrink-0 rounded-full bg-slate-100 px-2 py-0.5 text-[11px] text-slate-500">Отменено</span>
                )}
            </span>
        </td>
        <td className={`${TD} font-mono text-[12.5px] text-slate-600`}>
            <CopyValue value={item.driver_id} title={`Скопировать driver_id: ${item.driver_id}`}>
                {shortDriverId(item.driver_id)}
            </CopyValue>
        </td>
        <td className={`${TD} tabular-nums text-slate-700`}><CopyValue value={item.driver_licence} /></td>
        <td className={`${TD} text-slate-700`} title={item.driver_car}>{item.driver_car || '—'}</td>
        <td className={`${TD} text-slate-700`} title={item.driver_park}>{item.driver_park || '—'}</td>
        <td className={`${TD} tabular-nums text-slate-700`}><CopyValue value={item.driver_phone} /></td>
        <td className={`${TD} text-[12.5px] text-slate-500`}>
            <span className="block truncate tabular-nums" title={fmtStamp(item.created_at)}>{fmtShort(item.created_at)}</span>
            <span className="block truncate text-[12px] text-slate-400" title={item.created_by_name}>{item.created_by_name}</span>
        </td>
        <td className="px-1 py-3 align-middle">
            <ChevronRight size={16} className="text-slate-300 transition group-hover:text-slate-500" />
        </td>
    </tr>
);

/* Строка списка (телефон) — ячейка iOS: имя и время, ниже телефон и машина.
   !flex-nowrap: оболочка телефона переносит любой ряд с gap-* (mobile-shell.css),
   и время уезжало бы под имя. Точка — на уровне имени, а не по центру ячейки. */
const PhoneRow = ({ item, fresh, onOpen }) => (
    <li>
        <button type="button" onClick={() => onOpen(item)}
                className="flex w-full !flex-nowrap items-center gap-3 px-4 py-3 text-left transition active:bg-slate-100">
            <span className="mt-[7px] self-start"><NewDot on={fresh} /></span>
            <span className="min-w-0 grow basis-0">
                <span className="flex !flex-nowrap items-baseline justify-between gap-3">
                    <span className={`truncate text-[15px] ${fresh ? 'font-semibold text-slate-900' : 'text-slate-800'}`}>
                        {item.driver_name || '—'}
                    </span>
                    <span className="shrink-0 text-[12px] tabular-nums text-slate-400">{fmtShort(item.created_at)}</span>
                </span>
                <span className="mt-0.5 block truncate text-[13px] tabular-nums text-slate-600">{item.driver_phone || '—'}</span>
                <span className="block truncate text-[12.5px] text-slate-400">
                    {[item.driver_car, item.driver_park].filter(Boolean).join(' · ') || '—'}
                </span>
            </span>
            <ChevronRight size={16} className="shrink-0 text-slate-300" />
        </button>
    </li>
);

/* Шапка выгрузки внутри «Обработанных»: «Выгрузка 3 · сегодня, 17:17 ·
   Светлана · 7 обращений» и «···» суперадмина. */
const ExportBand = ({ group, actions }) => (
    <div className="flex min-h-[36px] !flex-nowrap items-center gap-2.5 bg-slate-50/90 px-4 py-1.5">
        <FileSpreadsheet size={14} className="shrink-0 text-slate-400" />
        <span className="min-w-0 grow basis-0 truncate text-[12.5px] text-slate-500">
            <span className="font-semibold text-slate-700">Выгрузка {group.exportId}</span>
            {' · '}{exportCaption(group)}
        </span>
        {actions}
    </div>
);

const TicketList = ({ groups, fresh = false, onOpen, bandActions }) => (
    <>
        <div className="hidden overflow-x-auto md:block">
            <table className="w-full min-w-[960px] table-fixed text-[13.5px]">
                <colgroup>
                    {COLUMNS.map((column, index) => <col key={index} style={{ width: column.width }} />)}
                </colgroup>
                <thead className="border-b border-slate-100">
                    <tr>
                        {COLUMNS.map((column, index) => (
                            <th key={index} className={`${TH} ${index === 0 ? 'pl-[30px]' : ''}`}>{column.label}</th>
                        ))}
                    </tr>
                </thead>
                {groups.map((group) => (
                    <tbody key={group.exportId ?? 'new'} className="divide-y divide-slate-100 border-t border-slate-100 first-of-type:border-t-0">
                        {group.exportId != null && (
                            <tr>
                                <td colSpan={COLUMNS.length} className="p-0">
                                    <ExportBand group={group} actions={bandActions?.(group)} />
                                </td>
                            </tr>
                        )}
                        {group.items.map((item) => (
                            <DesktopRow key={item.id} item={item} fresh={fresh} onOpen={onOpen} />
                        ))}
                    </tbody>
                ))}
            </table>
        </div>
        <div className="md:hidden">
            {groups.map((group) => (
                <div key={group.exportId ?? 'new'} className="border-t border-slate-100 first:border-t-0">
                    {group.exportId != null && <ExportBand group={group} actions={bandActions?.(group)} />}
                    <ul className="divide-y divide-slate-100">
                        {group.items.map((item) => <PhoneRow key={item.id} item={item} fresh={fresh} onOpen={onOpen} />)}
                    </ul>
                </div>
            ))}
        </div>
    </>
);

const ShuttleView = ({ apiBaseUrl, withAccessTokenHeader, showToast, onOpenTicket }) => {
    const headers = useCallback(
        () => (withAccessTokenHeader ? withAccessTokenHeader() : {}),
        [withAccessTokenHeader],
    );
    const toast = useCallback((message, type = 'info') => showToast?.(message, type), [showToast]);

    const [board, setBoard] = useState(null);
    const [error, setError] = useState('');
    const [done, setDone] = useState([]);
    const [doneHasMore, setDoneHasMore] = useState(false);
    const [loadingMore, setLoadingMore] = useState(false);
    const [tab, setTab] = useState('board');
    const [journalKey, setJournalKey] = useState(0);
    const [query, setQuery] = useState('');
    const [searchQuery, setSearchQuery] = useState('');
    const [openItem, setOpenItem] = useState(null);
    const [confirmExport, setConfirmExport] = useState(false);
    const [exporting, setExporting] = useState(false);
    const [rollbackOf, setRollbackOf] = useState(null);
    const [rollingBack, setRollingBack] = useState(false);
    const requestSeq = useRef(0);

    // Поиск — после паузы в наборе, а не на каждую букву.
    useEffect(() => {
        const timer = setTimeout(() => setSearchQuery(query.trim()), SEARCH_DEBOUNCE_MS);
        return () => clearTimeout(timer);
    }, [query]);

    const load = useCallback(() => {
        // Ответ на устаревший поиск не должен перезаписать свежий.
        const seq = ++requestSeq.current;
        return axios.get(`${apiBaseUrl}/api/shuttle/board`, {
            headers: headers(), params: searchQuery ? { q: searchQuery } : {},
        })
            .then((response) => {
                if (seq !== requestSeq.current) return;
                setBoard(response.data);
                setDone(response.data?.done || []);
                setDoneHasMore(Boolean(response.data?.done_has_more));
                setError('');
            })
            .catch((requestError) => {
                if (seq === requestSeq.current) setError(errorOf(requestError, 'Не удалось открыть доску «Шаттла»'));
            });
    }, [apiBaseUrl, headers, searchQuery]);

    useEffect(() => { load(); }, [load]);

    // Новые приходят из «Обращений» в любой момент: при возврате на вкладку
    // доска перечитывается, чтобы СВ не выгружал по устаревшему счётчику.
    useEffect(() => {
        const onVisible = () => { if (document.visibilityState === 'visible') load(); };
        document.addEventListener('visibilitychange', onVisible);
        return () => document.removeEventListener('visibilitychange', onVisible);
    }, [load]);

    const capabilities = board?.capabilities || {};
    const totalNew = board?.counters?.new || 0;
    const shown = board?.matched || board?.counters || { new: 0, done: 0 };
    const searching = Boolean(searchQuery);
    const newItems = useMemo(() => board?.new || [], [board]);
    const newGroups = useMemo(() => (newItems.length ? [{ exportId: null, items: newItems }] : []), [newItems]);
    const doneGroups = useMemo(() => groupByExport(done), [done]);

    const moreDone = async () => {
        setLoadingMore(true);
        try {
            const response = await axios.get(`${apiBaseUrl}/api/shuttle/done`, {
                headers: headers(), params: { offset: done.length, ...(searchQuery ? { q: searchQuery } : {}) },
            });
            setDone((current) => [...current, ...(response.data?.items || [])]);
            setDoneHasMore(Boolean(response.data?.has_more));
        } catch (requestError) {
            toast(errorOf(requestError, 'Не удалось загрузить обработанные'), 'error');
        } finally {
            setLoadingMore(false);
        }
    };

    const runExport = async () => {
        setExporting(true);
        try {
            const response = await axios.post(`${apiBaseUrl}/api/shuttle/exports`, {}, {
                headers: headers(), responseType: 'blob',
            });
            const count = Number(response.headers?.['x-shuttle-export-count']) || 0;
            saveBlob(response.data, fileNameFromDisposition(response.headers?.['content-disposition'],
                'Шаттл — выгрузка.xlsx'));
            toast(count ? `Выгружено: ${ticketsLabel(count)}. Файл — в «Загрузках»` : 'Файл готов', 'success');
            setJournalKey((key) => key + 1);
        } catch (requestError) {
            toast(await blobErrorOf(requestError, 'Не удалось выгрузить'), 'error');
        } finally {
            setExporting(false);
            setConfirmExport(false);
            load();
        }
    };

    const downloadExport = useCallback(async (exportId) => {
        try {
            const response = await axios.get(`${apiBaseUrl}/api/shuttle/exports/${exportId}/file`, {
                headers: headers(), responseType: 'blob',
            });
            saveBlob(response.data, fileNameFromDisposition(response.headers?.['content-disposition'],
                `Шаттл — выгрузка ${exportId}.xlsx`));
        } catch (requestError) {
            toast(await blobErrorOf(requestError, 'Не удалось скачать файл'), 'error');
        }
    }, [apiBaseUrl, headers, toast]);

    const runRollback = async () => {
        if (!rollbackOf) return;
        setRollingBack(true);
        try {
            const response = await axios.post(`${apiBaseUrl}/api/shuttle/exports/${rollbackOf.id}/rollback`, {},
                { headers: headers() });
            const returned = Number(response.data?.returned) || 0;
            toast(returned ? `${ticketsLabel(returned)} снова в новых` : 'Выгрузка откатана', 'success');
            setRollbackOf(null);
            setJournalKey((key) => key + 1);
            load();
        } catch (requestError) {
            toast(errorOf(requestError, 'Не удалось откатить выгрузку'), 'error');
        } finally {
            setRollingBack(false);
        }
    };

    const openTicket = onOpenTicket ? (ticketId) => { setOpenItem(null); onOpenTicket(ticketId); } : null;

    // «···» в шапке выгрузки — суперадмину: те же действия, что в журнале.
    const bandActions = capabilities.rollback ? (group) => (
        <IosMenu
            label={`Выгрузка ${group.exportId}`}
            items={[
                { key: 'file', label: 'Скачать файл', icon: Download, onSelect: () => downloadExport(group.exportId) },
                {
                    key: 'rollback', label: 'Откатить выгрузку', icon: Undo2, danger: true, separatorBefore: true,
                    onSelect: () => setRollbackOf({ id: group.exportId, count: group.count }),
                },
            ]}
        />
    ) : null;

    const one = totalNew === 1;
    const shell = (children) => (
        <div className="relative mx-auto min-h-screen w-full max-w-[1600px] bg-gray-50 px-3 py-4 sm:px-5 sm:py-6 md:min-h-0"
             style={{ fontFamily: APPLE_FONT }}>
            {children}
            <ShuttleTicketSheet item={openItem} onClose={() => setOpenItem(null)} onOpenTicket={openTicket} />
            <ConfirmSheet
                open={confirmExport}
                onClose={() => setConfirmExport(false)}
                title={`Выгрузить ${ticketsLabel(totalNew)}?`}
                text={`Файл Excel скачается вам, а ${one ? 'обращение перейдёт' : 'обращения перейдут'} в «Обработанные». `
                    + `Вернуть ${one ? 'его' : 'их'} в новые сможет только суперадмин.`}
                confirmLabel={exporting ? 'Готовим файл…' : 'Выгрузить'}
                icon={exporting ? Loader2 : Download}
                busy={exporting}
                onConfirm={runExport}
            />
            <ConfirmSheet
                open={Boolean(rollbackOf)}
                onClose={() => setRollbackOf(null)}
                title={rollbackOf ? `Откатить выгрузку ${rollbackOf.id}?` : ''}
                text={rollbackOf
                    ? `${ticketsLabel(rollbackOf.count)} снова станут новыми и уйдут в следующую выгрузку. `
                        + 'Файл этой выгрузки останется в журнале.'
                    : ''}
                confirmLabel="Откатить"
                icon={rollingBack ? Loader2 : Undo2}
                danger
                busy={rollingBack}
                onConfirm={runRollback}
            />
        </div>
    );

    const header = (
        <Header actions={(
            <>
                {capabilities.journal && (
                    <IosSegmented
                        value={tab}
                        onChange={setTab}
                        options={[{ value: 'board', label: 'Доска' }, { value: 'journal', label: 'Журнал' }]}
                        ariaLabel="Раздел"
                    />
                )}
                {capabilities.export && tab === 'board' && (
                    <button type="button" className={TOOLBAR_BTN_PRIMARY} disabled={!totalNew}
                            title={totalNew ? 'Все новые — в файл и в обработанные' : 'Новых обращений нет'}
                            onClick={() => setConfirmExport(true)}>
                        <Download size={15} />
                        Выгрузить
                        {totalNew > 0 && (
                            <span className="ml-0.5 inline-flex min-w-[20px] items-center justify-center rounded-full bg-white/25 px-1.5 text-[12px] font-semibold tabular-nums">
                                {totalNew}
                            </span>
                        )}
                    </button>
                )}
            </>
        )} />
    );

    if (error && !board) {
        return shell(<>{header}<div className={`${iosCard} p-6 text-center text-[13.5px] text-slate-600`}>{error}</div></>);
    }
    if (!board) {
        return shell(
            <div className="flex items-center justify-center gap-2 py-16 text-[13px] text-slate-500">
                <Loader2 size={15} className="animate-spin" /> Открываем доску…
            </div>,
        );
    }

    if (tab === 'journal' && capabilities.journal) {
        return shell(
            <>
                {header}
                <ShuttleJournal apiBaseUrl={apiBaseUrl} headers={headers} toast={toast} refreshKey={journalKey}
                                onDownload={downloadExport} onRollback={setRollbackOf} />
            </>,
        );
    }

    const nothingFound = searching && !shown.new && !shown.done;

    return shell(
        <>
            {header}
            <div className="mb-5">
                <SearchField value={query} onChange={setQuery} className="w-full sm:max-w-[380px]"
                             placeholder="Поиск: ФИО, телефон, driver_id, ВУ" />
            </div>

            {nothingFound ? (
                <div className={iosCard}>
                    <EmptyState icon={SearchX} title="Ничего не нашлось"
                                text="Ищем по ФИО, телефону, driver_id, номеру ВУ, машине и таксопарку." />
                </div>
            ) : (
                <div className="space-y-7">
                    <section>
                        <SectionTitle
                            title="Новые"
                            count={shown.new}
                            accent={!searching}
                            right={board.new_truncated && (
                                <span className="text-[12px] text-slate-400">Показаны последние {newItems.length} — в файл уйдут все</span>
                            )}
                        />
                        <div className={`${iosCard} overflow-hidden`}>
                            {newItems.length
                                ? <TicketList groups={newGroups} fresh onOpen={setOpenItem} />
                                : (searching
                                    ? <p className="px-4 py-4 text-center text-[13px] text-slate-400">Среди новых не нашлось</p>
                                    : <EmptyState icon={CheckCircle2} tone="green" title="Новых обращений нет"
                                                  text="Регистрации появятся здесь, как только оператор отправит их из «Обращений»." />)}
                        </div>
                    </section>

                    <section>
                        <SectionTitle title="Обработанные" count={shown.done} />
                        <div className={`${iosCard} overflow-hidden`}>
                            {done.length
                                ? <TicketList groups={doneGroups} onOpen={setOpenItem} bandActions={bandActions} />
                                : (searching
                                    ? <p className="px-4 py-4 text-center text-[13px] text-slate-400">Среди обработанных не нашлось</p>
                                    : <EmptyState icon={Inbox} title="Выгрузок ещё не было"
                                                  text="После «Выгрузить» обращения переходят сюда — группами по выгрузке." />)}
                            {doneHasMore && (
                                <div className="border-t border-slate-100 p-2 text-center">
                                    <button type="button" className={`${iosBtnGhost} !text-blue-600`} disabled={loadingMore} onClick={moreDone}>
                                        {loadingMore && <Loader2 size={14} className="animate-spin" />} Показать ещё
                                    </button>
                                </div>
                            )}
                        </div>
                    </section>
                </div>
            )}
        </>,
    );
};

export default ShuttleView;
