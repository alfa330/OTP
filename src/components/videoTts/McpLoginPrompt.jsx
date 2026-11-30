import React, { useCallback, useEffect, useState } from 'react';
import axios from 'axios';
import { IosModal, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';
import { API_BASE_URL } from '../../utils/apiBase';
import { parseUserAgent } from '../sessions/userAgent';
import { MCP_LOGIN_QUERY_PARAM, readMcpLoginCode } from './mcpLoginCode';

/**
 * «Разрешить вход» для MCP «Видеоролики iCORE» (video_tts/, владелец 30.11.2026: «через логин в свой
 * аккаунт использовать генерацию аудио безопасно»).
 *
 * MCP на компьютере сотрудника открывает портал адресом ?mcp_login=КОД. Человек уже вошёл в портал
 * своим обычным входом — здесь он только сверяет код с тем, что показал Claude, и жмёт «Разрешить»:
 * пароль не проходит ни через MCP, ни через чат с ИИ. Сессия MCP узкая — только озвучка роликов.
 *
 * Окно само читает метку из адреса и само её снимает (в ссылки, которыми делятся, она не уезжает).
 */

const dropCodeFromAddress = () => {
    try {
        const url = new URL(window.location.href);
        if (!url.searchParams.has(MCP_LOGIN_QUERY_PARAM)) return;
        url.searchParams.delete(MCP_LOGIN_QUERY_PARAM);
        window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`);
    } catch {
        // Адресная строка недоступна — метка просто останется.
    }
};

const errText = (e, fallback) => e?.response?.data?.error || fallback;

/* «$1», «$0,50» — как пишут суммы в портале. */
const usd = (value) => {
    const amount = Number(value) || 1;
    return Number.isInteger(amount) ? `$${amount}` : `$${amount.toFixed(2).replace('.', ',')}`;
};

const deviceLine = (info) => {
    const parsed = parseUserAgent(info?.client || '');
    const time = info?.created_at
        ? new Date(info.created_at).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })
        : '';
    return [parsed.os !== '—' ? parsed.os : null, info?.client_ip, time].filter(Boolean).join(' · ');
};

export default function McpLoginPrompt() {
    const [code] = useState(readMcpLoginCode);
    const [stage, setStage] = useState(code ? 'loading' : 'closed');   // loading | ask | approved | denied | error | closed
    const [info, setInfo] = useState(null);
    const [error, setError] = useState('');
    const [busy, setBusy] = useState(false);

    useEffect(() => {
        if (!code) return undefined;
        let alive = true;
        axios.get(`${API_BASE_URL}/api/video-tts/device/${encodeURIComponent(code)}`)
            .then((res) => { if (alive) { setInfo(res.data); setStage('ask'); } })
            .catch((e) => {
                if (!alive) return;
                dropCodeFromAddress();
                setError(errText(e, 'Не удалось проверить код входа'));
                setStage('error');
            });
        return () => { alive = false; };
    }, [code]);

    const decide = useCallback(async (action) => {
        setBusy(true);
        try {
            await axios.post(`${API_BASE_URL}/api/video-tts/device/${encodeURIComponent(code)}/${action}`);
            setStage(action === 'approve' ? 'approved' : 'denied');
        } catch (e) {
            setError(errText(e, 'Не удалось сохранить ответ'));
            setStage('error');
        } finally {
            dropCodeFromAddress();
            setBusy(false);
        }
    }, [code]);

    const close = useCallback(() => {
        if (busy) return;
        dropCodeFromAddress();
        setStage('closed');
    }, [busy]);

    if (!code) return null;

    const asking = stage === 'ask' || stage === 'loading';
    const footer = asking ? (
        <div className="flex justify-end gap-2">
            <button type="button" onClick={() => decide('deny')} className={iosBtnSecondary} disabled={busy || stage !== 'ask'}>
                Отклонить
            </button>
            <button type="button" onClick={() => decide('approve')} className={iosBtnPrimary} disabled={busy || stage !== 'ask'}>
                Разрешить
            </button>
        </div>
    ) : (
        <div className="flex justify-end">
            <button type="button" onClick={close} className={iosBtnSecondary}>Закрыть</button>
        </div>
    );

    return (
        <IosModal
            open={stage !== 'closed'}
            onClose={close}
            title={stage === 'approved' ? 'Вход разрешён' : 'Вход в Claude'}
            subtitle="Видеоролики iCORE"
            maxWidth="max-w-md"
            sizeKey={stage}
            footer={footer}
        >
            {asking && (
                <div className="space-y-4">
                    <div className="rounded-2xl bg-slate-100 px-4 py-4 text-center">
                        <div className="font-mono text-[28px] font-semibold tracking-[0.18em] text-slate-900">{code}</div>
                        <div className="mt-1 text-[12.5px] text-slate-500">Сверьте с кодом в Claude</div>
                    </div>
                    <p className="text-[13.5px] leading-relaxed text-slate-600">
                        Claude сможет озвучивать обучающие ролики от вашего имени — до {usd(info?.daily_limit_usd)} в день.
                        Больше ничего в портале ему не откроется.
                    </p>
                    {info && <p className="text-[12.5px] text-slate-400">{deviceLine(info)}</p>}
                </div>
            )}
            {stage === 'approved' && (
                <p className="text-[13.5px] leading-relaxed text-slate-600">Вернитесь в Claude — он продолжит сам.</p>
            )}
            {stage === 'denied' && (
                <p className="text-[13.5px] leading-relaxed text-slate-600">Вход отклонён.</p>
            )}
            {stage === 'error' && (
                <p className="text-[13.5px] leading-relaxed text-rose-600">{error}</p>
            )}
        </IosModal>
    );
}
