import React, { useEffect, useRef, useState } from 'react';
import FaIcon from '../common/FaIcon';
import { iosBtnGhost } from '../ui/ios';
import { baseExportQuery, signExportFileName } from './callsExport';

/*
 * «Скачать детальный отчёт» внизу блока «Документы за …» вкладки «Аналитика» удалённого КЦ (владелец, 11.12.2026: «под
 * аналитикой подписания нужно добавить скачивание детального отчёта по подписанию»). Excel по месяцу базы, который
 * показан на вкладке: каждый водитель — статус документов, как строки блока, документы Sapar, когда подписал, кому
 * успешка, звонки; лист «По городам» — как отчёт в Telegram (dial_list/sign_export.py).
 *
 * Пока файл собирается — спиннер на кнопке (база месяца — десятки тысяч водителей, это секунды). «Водителей нет» и отказ
 * сервера — строкой рядом с кнопкой: у тостов сайта два цвета, «пусто» красным читалось бы как сбой (как у «Детализации»).
 */

const EMPTY_CODE = 'DIAL_LIST_SIGN_EXPORT_EMPTY';
const NOTICE_TONE = { empty: 'text-amber-600', error: 'text-rose-500' };

const failureText = (status, data) => {
    if (status && status < 500 && data?.error) return data.error;
    return status ? 'Сервер не собрал файл — попробуйте ещё раз' : 'Нет связи с сервером — попробуйте ещё раз';
};

const DialListSignExport = ({ apiBaseUrl, authHeaders, departmentId, period = '' }) => {
    const [busy, setBusy] = useState(false);
    const [notice, setNotice] = useState(null); // { kind: 'empty' | 'error', text }
    const mounted = useRef(true);
    useEffect(() => () => { mounted.current = false; }, []);
    // Другой месяц или отдел — прежняя строка о нём уже неправда.
    useEffect(() => { setNotice(null); }, [period, departmentId]);

    const download = async () => {
        setNotice(null);
        setBusy(true);
        try {
            const resp = await fetch(
                `${apiBaseUrl}/api/dial_list/departments/${departmentId}/sign_report/export${baseExportQuery(period)}`,
                { credentials: 'include', headers: authHeaders() },
            );
            if (!resp.ok) {
                const data = await resp.json().catch(() => ({}));
                if (mounted.current) {
                    setNotice(data?.code === EMPTY_CODE
                        ? { kind: 'empty', text: data.error || 'В базе этого месяца водителей нет' }
                        : { kind: 'error', text: failureText(resp.status, data) });
                }
                return;
            }
            const blob = await resp.blob();
            const url = URL.createObjectURL(blob);
            const link = document.createElement('a');
            link.href = url;
            link.download = signExportFileName(period);
            document.body.appendChild(link);
            link.click();
            link.remove();
            setTimeout(() => URL.revokeObjectURL(url), 1000);
        } catch {
            if (mounted.current) setNotice({ kind: 'error', text: failureText(0) });
        } finally {
            if (mounted.current) setBusy(false);
        }
    };

    return (
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
            {/* -ml-3: значок встаёт по левому краю строк блока, как их цветные метки. */}
            <button
                type="button"
                onClick={download}
                disabled={busy}
                title="Каждый водитель базы месяца в Excel: статус документов, когда подписал, кому успешка, звонки; лист «По городам» — как отчёт в Telegram"
                className={`${iosBtnGhost} -ml-3 shrink-0`}
            >
                <FaIcon className={`fas ${busy ? 'fa-spinner fa-spin' : 'fa-file-excel'}`} />
                {busy ? 'Готовим файл…' : 'Скачать детальный отчёт'}
            </button>
            {notice && (
                <span role="status" className={`min-w-0 text-[12px] ${NOTICE_TONE[notice.kind]}`}>{notice.text}</span>
            )}
        </div>
    );
};

export default DialListSignExport;
