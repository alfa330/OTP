/* Страница «Журнал звонков» для iCORE Phone (tez_calls.html) — задача Тез КЦ #469, п. 2.
 *
 * Телефон показывает её во вкладке «Журнал звонков» через WebView2 (DialWebTab, как «Офисы») — операторам ОП и ТП
 * Тез КЦ: все звонки компании Тез, поиск по номеру и ФИО оператора, фильтры, записи разговоров. Экран — общий с
 * сайтом (components/dial_list/TezCallJournal.jsx); номера здесь целиком — ручки оператора (/api/operator/dial_list/
 * calls), которые открыты сотрудникам Тез КЦ.
 *
 * Вход. Токен даёт телефон по мосту WebView2 (src/embed/useHostToken.js); в обычном браузере — токен портала этого же
 * браузера. Данные Тез у оператора закрыты QR (как строки обзвона): сервер ответит 403 qr_locked — страница покажет
 * экран QR (src/embed/QrUnlockPanel.jsx), а после подтверждения перечитает журнал. Обычно сессия телефона уже
 * подтверждена — оператор Тез без неё не работает.
 */
import React, { useCallback, useMemo, useState } from 'react';
import { Loader2, PhoneOff } from 'lucide-react';

import TezCallJournal from '../components/dial_list/TezCallJournal';
import useHostToken from '../embed/useHostToken';
import QrUnlockPanel from '../embed/QrUnlockPanel';
import { sessionKeyOf } from '../embed/embedAccess';
import { ToastStack, useToastStack } from '../offices_embed/ToastStack';

const API_BASE_URL = import.meta.env?.VITE_API_BASE_URL || 'https://api.icorehub.kz';
const LIST_PATH = '/api/operator/dial_list/calls';
const recordingPath = (id) => `/api/operator/dial_list/calls/${encodeURIComponent(id)}/recording`;

const Screen = ({ children }) => (
    <div className="flex min-h-screen items-center justify-center bg-slate-50 p-6">
        <div className="w-full max-w-sm text-center">{children}</div>
    </div>
);

export default function TezCallsEmbed() {
    const { inPhone, token, error, asked } = useHostToken();
    const [locked, setLocked] = useState(false);
    const [reloadKey, setReloadKey] = useState(0);
    const { toasts, push, dismiss } = useToastStack();
    const sessionKey = useMemo(() => sessionKeyOf(token), [token]);

    const authHeaders = useCallback(() => (token ? { Authorization: `Bearer ${token}` } : {}), [token]);
    const onLocked = useCallback(() => setLocked(true), []);
    const onGranted = useCallback(() => {
        setLocked(false);
        setReloadKey((k) => k + 1);
    }, []);

    if (!asked) {
        return (
            <Screen>
                <Loader2 size={22} className="mx-auto animate-spin text-slate-400" />
                <div className="mt-3 text-[13px] text-slate-500">Открываем журнал звонков…</div>
            </Screen>
        );
    }
    if (!token) {
        return (
            <Screen>
                <PhoneOff size={22} className="mx-auto text-slate-400" />
                <div className="mt-3 text-[15px] font-semibold text-slate-900">Нет сессии iCORE</div>
                <p className="mt-1.5 text-[13px] text-slate-500">
                    {inPhone ? (error || 'Войдите в iCORE Phone заново') : 'Войдите в портал в этом браузере и обновите страницу'}
                </p>
            </Screen>
        );
    }
    if (locked) {
        return (
            <div className="min-h-screen bg-slate-50 p-3">
                <QrUnlockPanel
                    key={sessionKey}
                    apiBase={API_BASE_URL}
                    headers={authHeaders()}
                    onGranted={onGranted}
                    title="Журнал звонков откроется после подтверждения"
                    inPhone={inPhone}
                />
            </div>
        );
    }
    return (
        <div className="min-h-screen bg-slate-50 p-3">
            <TezCallJournal
                key={`${sessionKey}:${reloadKey}`}
                apiBaseUrl={API_BASE_URL}
                authHeaders={authHeaders}
                listPath={LIST_PATH}
                recordingPath={recordingPath}
                showToast={push}
                fullNumbers
                onLocked={onLocked}
            />
            <ToastStack toasts={toasts} onDismiss={dismiss} />
        </div>
    );
}
