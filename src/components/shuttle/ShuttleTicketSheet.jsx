import React, { useEffect, useRef, useState } from 'react';
import { Check, Copy, MessageSquareText } from 'lucide-react';
import { IosModal, iosBtnSecondary } from '../ui/ios';
import { fmtStamp } from './shuttleMeta';

/*
 * Карточка обращения «Шаттла»: всё о водителе одним экраном, как «Контакт» в
 * iOS. Строки сгруппированы («Водитель», «Обращение»), нажатие на строку
 * копирует значение — регистрируют, перенося поля по одному. В таблице доски
 * машина и парк обрезаются по ширине колонки, здесь они целиком.
 *
 * «Открыть в «Обращениях»» — переписка с группой по этому водителю (ответ
 * «зарегистрирован» приходит туда). На телефоне окно — экран с шевроном
 * «назад», как все окна портала.
 */

const CopyRow = ({ label, value, mono = false }) => {
    const [done, setDone] = useState(false);
    const timer = useRef(null);
    useEffect(() => () => clearTimeout(timer.current), []);
    const copy = async () => {
        if (!value) return;
        try {
            await navigator.clipboard.writeText(String(value));
            setDone(true);
            clearTimeout(timer.current);
            timer.current = setTimeout(() => setDone(false), 1200);
        } catch (error) { /* буфер закрыт браузером */ }
    };
    return (
        <button type="button" onClick={copy} disabled={!value}
                className="group flex w-full items-center gap-3 px-4 py-3 text-left transition hover:bg-slate-50 active:bg-slate-100 disabled:cursor-default disabled:hover:bg-transparent">
            <span className="w-[108px] shrink-0 text-[13px] text-slate-500">{label}</span>
            <span className={`min-w-0 grow basis-0 break-words text-[14px] text-slate-900 ${mono ? 'font-mono text-[13px]' : ''}`}>
                {value || <span className="text-slate-300">—</span>}
            </span>
            {value && (done
                ? <Check size={15} className="shrink-0 text-emerald-500" />
                : <Copy size={14} className="shrink-0 text-slate-300 transition group-hover:text-slate-500" />)}
        </button>
    );
};

const InfoRow = ({ label, children }) => (
    <div className="flex items-center gap-3 px-4 py-3">
        <span className="w-[108px] shrink-0 text-[13px] text-slate-500">{label}</span>
        <span className="min-w-0 grow basis-0 text-[14px] text-slate-900">{children}</span>
    </div>
);

const Group = ({ title, children }) => (
    <section>
        <div className="mb-1.5 px-1 text-[12px] font-medium text-slate-500">{title}</div>
        <div className="divide-y divide-slate-100 overflow-hidden rounded-2xl bg-white ring-1 ring-slate-200/70">
            {children}
        </div>
    </section>
);

const StatusPill = ({ item }) => {
    if (item.cancelled) {
        return <span className="rounded-full bg-slate-100 px-2.5 py-1 text-[12px] font-medium text-slate-500">Отменено оператором</span>;
    }
    if (item.export_id) {
        return <span className="rounded-full bg-slate-100 px-2.5 py-1 text-[12px] font-medium text-slate-600">Обработано</span>;
    }
    return (
        <span className="inline-flex items-center gap-1.5 rounded-full bg-blue-50 px-2.5 py-1 text-[12px] font-semibold text-blue-700">
            <span className="h-1.5 w-1.5 rounded-full bg-blue-500" /> Новое
        </span>
    );
};

const ShuttleTicketSheet = ({ item, onClose, onOpenTicket }) => {
    // Окно живёт и пока уезжает: держим последнюю карточку, а не пустоту.
    const [shown, setShown] = useState(item);
    useEffect(() => { if (item) setShown(item); }, [item]);
    const data = item || shown;
    return (
        <IosModal
            open={Boolean(item)}
            onClose={onClose}
            title={data?.driver_name || 'Обращение'}
            subtitle={data ? `Обращение № ${data.id}` : ''}
            maxWidth="max-w-lg"
            // Подложка «сгруппированного» списка iOS: белые группы на сером.
            bodyClassName="thin-scroll flex-1 overflow-y-auto overflow-x-hidden overscroll-contain bg-slate-50/80 px-4 py-4 sm:px-5"
            footer={data && onOpenTicket ? (
                <button type="button" className={iosBtnSecondary} onClick={() => onOpenTicket(data.id)}>
                    <MessageSquareText size={15} /> Открыть в «Обращениях»
                </button>
            ) : null}
        >
            {data && (
                <div className="space-y-5">
                    <div><StatusPill item={data} /></div>
                    <Group title="Водитель">
                        <CopyRow label="ФИО" value={data.driver_name} />
                        <CopyRow label="driver_id" value={data.driver_id} mono />
                        <CopyRow label="Номер ВУ" value={data.driver_licence} />
                        <CopyRow label="Машина" value={data.driver_car} />
                        <CopyRow label="Таксопарк" value={data.driver_park} />
                        <CopyRow label="Телефон" value={data.driver_phone} />
                    </Group>
                    <Group title="Обращение">
                        <InfoRow label="Поступило">{fmtStamp(data.created_at) || '—'}</InfoRow>
                        <InfoRow label="Завёл">{data.created_by_name || '—'}</InfoRow>
                        {data.export_id && (
                            <InfoRow label="Выгружено">
                                {fmtStamp(data.exported_at)}
                                <span className="block text-[12.5px] text-slate-500">
                                    Выгрузка {data.export_id}{data.exported_by_name ? ` · ${data.exported_by_name}` : ''}
                                </span>
                            </InfoRow>
                        )}
                    </Group>
                </div>
            )}
        </IosModal>
    );
};

export default ShuttleTicketSheet;
