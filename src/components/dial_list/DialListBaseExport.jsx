import React, { useEffect, useRef, useState } from 'react';
import FaIcon from '../common/FaIcon';
import { iosBtnGhost } from '../ui/ios';
import { baseExportFileName, baseExportQuery } from './callsExport';

/*
 * «Выгрузить в Excel» во вкладке «База» раздела «Активация водителей» (владелец, 30.11.2026: «нету выгрузки в excel,
 * тоже нужно добавить» — на вопрос «какая» — «обе»; звонки за период — «Детализация» в шапке раздела): водители базы
 * показанного месяца строкой — этап, поездки, провайдер, последний звонок и итог каждой вкладки, срок, успешки
 * (dial_list/activation_export.py).
 *
 * Пока файл собирается — спиннер на кнопке. «В базе этого месяца водителей нет» и отказ сервера — строкой рядом с
 * кнопкой (у тостов сайта два цвета: «пусто» красным читалось бы как сбой, как у «Детализации»).
 */

const EMPTY_CODE = 'DIAL_LIST_BASE_EXPORT_EMPTY';

const failureText = (status, data) => {
    if (status && status < 500 && data?.error) return data.error;
    return status ? 'Сервер не собрал файл — попробуйте ещё раз' : 'Нет связи с сервером — попробуйте ещё раз';
};

// name — обзвон «Обзвона СЗоК» (05.12.2026): им начинается имя файла («Провайдер — водители базы …»).
const DialListBaseExport = ({ apiBaseUrl, authHeaders, departmentId, period = '', name = '' }) => {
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
            const resp = await fetch(`${apiBaseUrl}/api/dial_list/departments/${departmentId}/leads/export${baseExportQuery(period)}`,
                { credentials: 'include', headers: authHeaders() });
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
            link.download = baseExportFileName(period, name);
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
        <div className="flex min-w-0 items-center gap-2">
            {notice && (
                <span role="status" className={`min-w-0 truncate text-[12px] ${notice.kind === 'empty' ? 'text-amber-600' : 'text-rose-500'}`}>
                    {notice.text}
                </span>
            )}
            <button
                type="button"
                onClick={download}
                disabled={busy}
                title="Водители базы этого месяца в Excel: этап, поездки, провайдер, последний звонок, итоги вкладок, успешки"
                className={`${iosBtnGhost} shrink-0`}
            >
                <FaIcon className={`fas ${busy ? 'fa-spinner fa-spin' : 'fa-file-excel'}`} />
                {busy ? 'Готовим…' : 'Выгрузить в Excel'}
            </button>
        </div>
    );
};

export default DialListBaseExport;
