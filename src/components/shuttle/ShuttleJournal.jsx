import React, { useCallback, useEffect, useState } from 'react';
import axios from 'axios';
import { Download, FileSpreadsheet, History, Loader2, Undo2 } from 'lucide-react';
import { IosMenu, iosBtnGhost, iosCard } from '../ui/ios';
import { fmtStamp, ticketsLabel } from './shuttleMeta';
import { EmptyState, SectionTitle } from './shuttleUi';

/*
 * Журнал выгрузок «Шаттла» — только суперадмину: кто, когда и сколько
 * обращений выгрузил, и кто откатил. Строка — как в «Настройках» iOS: плитка
 * значка, заголовок и строка подробностей. Действия — за «···» (файл ещё раз и
 * откат): две кнопки в каждой строке читались бы как шум, а откат — действие
 * редкое и опасное, ему место в меню и за подтверждением.
 *
 * Скачивание и откат живут в разделе (ShuttleView): те же действия стоят в
 * шапке выгрузки на доске, и окно подтверждения у них одно.
 */

const errorOf = (requestError, fallback) => requestError?.response?.data?.error || fallback;

const ShuttleJournal = ({ apiBaseUrl, headers, toast, refreshKey, onDownload, onRollback }) => {
    const [items, setItems] = useState(null);
    const [hasMore, setHasMore] = useState(false);
    const [error, setError] = useState('');
    const [loadingMore, setLoadingMore] = useState(false);

    const load = useCallback(() => {
        setError('');
        return axios.get(`${apiBaseUrl}/api/shuttle/exports`, { headers: headers() })
            .then((response) => {
                setItems(response.data?.items || []);
                setHasMore(Boolean(response.data?.has_more));
            })
            .catch((requestError) => setError(errorOf(requestError, 'Не удалось открыть журнал')));
    }, [apiBaseUrl, headers]);

    useEffect(() => { load(); }, [load, refreshKey]);

    const more = async () => {
        setLoadingMore(true);
        try {
            const response = await axios.get(`${apiBaseUrl}/api/shuttle/exports`, {
                headers: headers(), params: { offset: items.length },
            });
            setItems((current) => [...current, ...(response.data?.items || [])]);
            setHasMore(Boolean(response.data?.has_more));
        } catch (requestError) {
            toast(errorOf(requestError, 'Не удалось загрузить журнал'), 'error');
        } finally {
            setLoadingMore(false);
        }
    };

    if (error) return <div className={`${iosCard} p-6 text-center text-[13.5px] text-slate-600`}>{error}</div>;
    if (!items) {
        return (
            <div className="flex items-center justify-center gap-2 py-16 text-[13px] text-slate-500">
                <Loader2 size={15} className="animate-spin" /> Открываем журнал…
            </div>
        );
    }

    return (
        <section>
            <SectionTitle title="Выгрузки" count={items.length + (hasMore ? '+' : '')} />
            <div className={`${iosCard} overflow-hidden`}>
                {!items.length && (
                    <EmptyState icon={History} title="Выгрузок ещё не было"
                                text="Здесь появится каждое нажатие «Выгрузить»: кто, когда и сколько обращений." />
                )}
                <ul className="divide-y divide-slate-100">
                    {items.map((entry) => {
                        const rolledBack = Boolean(entry.rolled_back_at);
                        return (
                            <li key={entry.id} className="flex items-center gap-3 px-4 py-3">
                                <span className={`grid h-9 w-9 shrink-0 place-items-center rounded-[10px] ${
                                    rolledBack ? 'bg-slate-100 text-slate-400' : 'bg-blue-50 text-blue-600'}`}>
                                    {rolledBack ? <Undo2 size={17} /> : <FileSpreadsheet size={17} />}
                                </span>
                                <div className="min-w-0 grow basis-0">
                                    <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                                        <span className={`text-[14.5px] font-semibold ${rolledBack ? 'text-slate-500' : 'text-slate-900'}`}>
                                            Выгрузка {entry.id}
                                        </span>
                                        <span className="text-[13px] tabular-nums text-slate-500">{ticketsLabel(entry.items_count)}</span>
                                        {rolledBack && (
                                            <span className="rounded-full bg-slate-100 px-2 py-0.5 text-[11.5px] font-medium text-slate-500">
                                                Откатана
                                            </span>
                                        )}
                                    </div>
                                    <div className="mt-0.5 truncate text-[12.5px] text-slate-500">
                                        {fmtStamp(entry.created_at)} · {entry.created_by_name || '—'}
                                    </div>
                                    {rolledBack && (
                                        <div className="truncate text-[12.5px] text-slate-400">
                                            Откат {fmtStamp(entry.rolled_back_at)}
                                            {entry.rolled_back_by_name ? ` · ${entry.rolled_back_by_name}` : ''}
                                        </div>
                                    )}
                                </div>
                                <IosMenu
                                    label={`Выгрузка ${entry.id}`}
                                    items={[
                                        { key: 'file', label: 'Скачать файл', icon: Download, onSelect: () => onDownload(entry.id) },
                                        !rolledBack && {
                                            key: 'rollback', label: 'Откатить выгрузку', icon: Undo2, danger: true,
                                            separatorBefore: true,
                                            onSelect: () => onRollback({ id: entry.id, count: entry.items_count }),
                                        },
                                    ]}
                                />
                            </li>
                        );
                    })}
                </ul>
                {hasMore && (
                    <div className="border-t border-slate-100 p-2 text-center">
                        <button type="button" className={`${iosBtnGhost} !text-blue-600`} disabled={loadingMore} onClick={more}>
                            {loadingMore && <Loader2 size={14} className="animate-spin" />} Показать ещё
                        </button>
                    </div>
                )}
            </div>
        </section>
    );
};

export default ShuttleJournal;
