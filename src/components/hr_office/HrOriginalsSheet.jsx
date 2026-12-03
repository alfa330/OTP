import React, { useState } from 'react';
import { Loader2 } from 'lucide-react';
import { IosModal } from '../ui/ios';
import { errorText, periodText, plural } from './hrOffice';
import { Empty, OriginalSource } from './hrUi';

/*
 * «Ждут оригинала заявления» (порядок HR, 03.12.2026): Б/С и приостановления, которые поставил не
 * отдел кадров — СВ, глава или утверждение заявки сотрудника. Заявление сотрудник пишет от руки на
 * листе А4 и несёт в отдел кадров; кадровик отмечает «Оригинал получен» — и в табеле за эти дни
 * встаёт «А». До отметки дни пустые, и закрыть месяц с ними нельзя.
 */
const MARK_BTN =
    'inline-flex h-8 shrink-0 items-center gap-1.5 rounded-lg bg-blue-600 px-3 text-[12.5px] font-semibold text-white transition hover:bg-blue-700 active:scale-[0.98] disabled:opacity-50';

export default function HrOriginalsSheet({ open = true, api, toast, items, onClose, onChanged }) {
    const [busyId, setBusyId] = useState(null);
    const mark = async (item) => {
        setBusyId(item.period_id);
        try {
            await api.post(`/originals/${item.period_id}`, { received: true });
            toast?.(`Оригинал получен: ${item.name}`, 'success');
            onChanged();
        } catch (requestError) {
            toast?.(errorText(requestError, 'Не получилось'), 'error');
        } finally {
            setBusyId(null);
        }
    };
    const count = items.length;
    return (
        <IosModal open={open} onClose={onClose} maxWidth="max-w-xl" title="Ждут оригинала заявления"
                  subtitle={count ? `${count} ${plural(count, ['период', 'периода', 'периодов'])} Б/С и приостановления` : undefined}>
            {count === 0 ? <Empty>Все оригиналы получены</Empty> : (
                <div className="-my-1 divide-y divide-slate-100">
                    {items.map((item) => (
                        <div key={item.period_id} className="flex items-center gap-3 py-2.5">
                            <div className="min-w-0 grow basis-0">
                                <div className="flex min-w-0 items-baseline gap-2">
                                    <span className="max-w-full shrink-0 truncate text-[14px] font-medium text-slate-900">{item.name}</span>
                                    {item.fired && <span className="shrink-0 text-[12px] text-slate-400">уволен(а)</span>}
                                    {item.department && <span className="min-w-0 truncate text-[12px] text-slate-400">{item.department}</span>}
                                </div>
                                <div className="text-[12.5px] tabular-nums text-slate-600">{item.label} · {periodText(item.start, item.end)}</div>
                                <OriginalSource item={item} className="text-[12px] text-slate-400" />
                            </div>
                            <button type="button" className={MARK_BTN} disabled={busyId !== null} onClick={() => mark(item)}>
                                {busyId === item.period_id && <Loader2 size={13} className="animate-spin" />}
                                Оригинал получен
                            </button>
                        </div>
                    ))}
                </div>
            )}
        </IosModal>
    );
}
