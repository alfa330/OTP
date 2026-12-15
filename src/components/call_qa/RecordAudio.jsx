import React, { useEffect, useRef, useState } from 'react';
import { RotateCcw } from 'lucide-react';

/* Запись звонка в карточке ИИ-оценки и в заявке «Маркетинга».
 *
 * Голый <audio> об ошибке молчит: 15.12.2026 в офисе отдела продаж запись не загружалась, а на
 * карточке так и стояло «0:00 / 1:16» — без слова почему. Здесь это написано, и рядом кнопка:
 * «Повторить» грузит запись заново и продолжает с той же секунды.
 *
 * audioRef — плеер нужен и карточке: нажатие на реплику перематывает запись.
 */
export default function RecordAudio({ src, label, audioRef, className = '' }) {
    const own = useRef(null);
    const audio = audioRef || own;
    const resumeAt = useRef(0);
    const [failed, setFailed] = useState(false);

    useEffect(() => {
        setFailed(false);
        resumeAt.current = 0;
    }, [src]);

    const retry = () => {
        const el = audio.current;
        if (!el) return;
        resumeAt.current = el.currentTime || 0;
        setFailed(false);
        el.load();
        el.play()?.catch(() => { /* не вышло — скажет onError */ });
    };

    const restore = () => {
        if (resumeAt.current > 0) {
            try { audio.current.currentTime = resumeAt.current; } catch { /* позиция вне записи */ }
        }
        resumeAt.current = 0;
    };

    return (
        <>
            <audio ref={audio} controls preload="none" src={src} className={className} aria-label={label}
                   onError={() => setFailed(true)} onLoadedMetadata={restore} />
            {failed && (
                <div role="status" className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1.5 text-[12.5px] text-slate-600">
                    Запись не загрузилась.
                    <button type="button" onClick={retry}
                            className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-3 py-1.5 font-medium text-slate-700 transition hover:bg-slate-200 active:scale-[0.98]">
                        <RotateCcw size={13} /> Повторить
                    </button>
                </div>
            )}
        </>
    );
}
