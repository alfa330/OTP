import React, { useEffect, useRef, useState } from 'react';
import FaIcon from '../components/common/FaIcon';
import { isLocalAudioUrl, shouldAutoRefreshAudio } from './audioLinks';

/* Плеер записи звонка в «Журнале оценок».
 *
 * Подписанная ссылка облака живёт 15 минут, а журнал и окно переоценки держат открытыми
 * подолгу. Если плеер не смог открыть ссылку (срок вышел, пауза дольше срока), он сам берёт
 * свежую через refresh и продолжает с той же секунды — не чаще раза в 5 минут (правило —
 * ./audioLinks.js). Не вышло — пишет об этом и даёт повторить кнопкой.
 *
 * Раньше в журнале стоял <audio><source>: ошибку источника видно только у <source>, и плеер
 * молча оставался пустым — «аудио иногда не подтягивается» (01.12.2026).
 */
const EvaluationAudio = ({ src, refresh, style, className }) => {
    const audioRef = useRef(null);
    const lastAutoRefreshRef = useRef(0);
    const resumeRef = useRef(null);
    const [currentSrc, setCurrentSrc] = useState(src || null);
    const [failed, setFailed] = useState(false);
    const [retrying, setRetrying] = useState(false);
    const canRefresh = typeof refresh === 'function' && !isLocalAudioUrl(currentSrc);

    useEffect(() => {
        setCurrentSrc(src || null);
        setFailed(false);
        lastAutoRefreshRef.current = 0;
        resumeRef.current = null;
    }, [src]);

    const reload = async (manual) => {
        if (!canRefresh) { setFailed(true); return; }
        const el = audioRef.current;
        resumeRef.current = el ? { at: el.currentTime || 0, play: manual || !el.paused } : null;
        setRetrying(true);
        let next = null;
        try { next = await refresh(); } catch { next = null; }
        setRetrying(false);
        if (!next) { setFailed(true); return; }
        setFailed(false);
        if (next === currentSrc) audioRef.current?.load?.();
        else setCurrentSrc(next);
    };

    const handleError = () => {
        const now = Date.now();
        if (!shouldAutoRefreshAudio(lastAutoRefreshRef.current, now)) { setFailed(true); return; }
        lastAutoRefreshRef.current = now;
        reload(false);
    };

    const handleLoadedMetadata = () => {
        const resume = resumeRef.current;
        const el = audioRef.current;
        if (!resume || !el) return;
        resumeRef.current = null;
        if (resume.at > 0) { try { el.currentTime = resume.at; } catch { /* позиция вне записи */ } }
        if (resume.play) el.play?.().catch(() => {});
    };

    if (!currentSrc) return null;
    return (
        <>
            <audio
                ref={audioRef}
                className={className}
                controls
                preload="metadata"
                style={style}
                src={currentSrc}
                onError={handleError}
                onLoadedMetadata={handleLoadedMetadata}
            />
            {(failed || retrying) && (
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 6, fontSize: 12, color: 'var(--text-3)' }}>
                    {retrying ? 'Обновляю ссылку на запись…' : 'Запись не загрузилась.'}
                    {failed && !retrying && canRefresh && (
                        <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            onClick={() => { lastAutoRefreshRef.current = Date.now(); reload(true); }}
                        >
                            <FaIcon className="fas fa-redo" /> Повторить
                        </button>
                    )}
                </div>
            )}
        </>
    );
};

export default EvaluationAudio;
