/* «Итоги года»: баннер-вход в истории («Кто вы в 2026-м?» — как на главной Яндекс Музыки) в фирменном синем,
 * справа — пиксельные круги паттерна с цифрами года (PixelArt.jsx, любой год). Показывается в сезон (yearReviewSeason) оператору, чат-менеджеру и
 * супервайзеру — и только если за год есть что показать: ответ ручки кэшируется, истории откроются без второго запроса. */
import React, { useEffect, useRef, useState } from 'react';
import './yearReview.css';
import { fetchYearReview } from './yearReviewApi';
import { PixelDisc } from './PixelArt';

// Те же пиксельные круги, что в историях: оранжевый, белый, белый, оранжевый.
const discVariant = (index) => (index === 1 || index === 2 ? 'white' : 'orange');

/* strip — узкая полоса над «Журналом оценок» (главная страница супервайзера, iframe на всю высоту): onShown
 * сообщает App, что полоса показана, — iframe становится ниже на её высоту, и страница не прокручивается. */
/* viewerId — id вошедшего: итоги кэшируются только его (yearReviewApi), другой вошедший — новый запрос. */
export default function YearReviewBanner({ apiBaseUrl, withAccessTokenHeader, viewerId, onOpen, compact = false, strip = false, onShown }) {
    const headersRef = useRef(withAccessTokenHeader);
    headersRef.current = withAccessTokenHeader;
    const [review, setReview] = useState(null);

    useEffect(() => {
        let alive = true;
        setReview(null);
        fetchYearReview({ apiBaseUrl, withAccessTokenHeader: () => headersRef.current?.() || {}, viewerId })
            .then((data) => alive && setReview(data))
            .catch(() => {});
        return () => {
            alive = false;
        };
    }, [apiBaseUrl, viewerId]);

    const visible = Boolean(review && review.has_data);
    useEffect(() => {
        if (onShown) onShown(visible);
    }, [onShown, visible]);
    if (!visible) return null;
    const digits = String(review.year).split('');

    if (strip) {
        return (
            <section aria-label={`Итоги ${review.year}`}
                     className="yr-root yr-in relative mb-3 flex h-16 items-center gap-4 overflow-hidden rounded-[18px] bg-[#0C3BA3] px-4 text-white shadow-[0_8px_24px_rgba(12,59,163,0.22)]">
                <div aria-hidden="true" className="flex shrink-0 -space-x-1.5">
                    {digits.map((digit, index) => (
                        <div key={index} className="yr-breathe w-9" style={{ '--d': `${index * 450}ms` }}>
                            <PixelDisc digit={digit} variant={discVariant(index)} />
                        </div>
                    ))}
                </div>
                <div className="min-w-0 flex-1">
                    <div className="yr-display truncate text-[18px]">Кто вы в {review.year}-м?</div>
                    <div className="truncate text-[13px] font-semibold text-white/75">Итоги года вашей команды готовы</div>
                </div>
                <button type="button" onClick={onOpen}
                        className="yr-chrome-btn shrink-0 rounded-full bg-white px-5 py-2 text-[14px] font-semibold text-[#0C3BA3] hover:bg-[#EEF3FC] active:scale-[0.97]">
                    Узнать
                </button>
            </section>
        );
    }

    return (
        <section aria-label={`Итоги ${review.year}`}
                 className={`yr-root yr-in relative mb-6 overflow-hidden rounded-[22px] bg-[#0C3BA3] text-white shadow-[0_10px_30px_rgba(12,59,163,0.25)] ${compact ? 'mx-4 mt-3 p-5' : 'p-6 sm:p-8'}`}>
            <svg aria-hidden="true" viewBox="0 0 10 2" className="pointer-events-none absolute -bottom-6 right-[-28px] w-[300px] opacity-[0.14]" fill="#FFFFFF">
                {[0, 1, 2, 3, 4].map((col) => <circle key={col} cx={col * 2 + 1} cy="1" r="1" />)}
            </svg>
            <div className="relative flex items-center justify-between gap-5">
                <div className="min-w-0">
                    <h2 className={`yr-display ${compact ? 'text-[22px]' : 'text-[24px] sm:text-[30px]'}`}>Кто вы в {review.year}-м?</h2>
                    <p className={`mt-2 font-semibold text-white/80 ${compact ? 'text-[14px]' : 'text-[15px] sm:text-[17px]'}`}>
                        Узнайте в своих итогах года
                    </p>
                    <button type="button" onClick={onOpen}
                            className={`yr-chrome-btn mt-4 rounded-full bg-white font-semibold text-[#0C3BA3] shadow-sm hover:bg-[#EEF3FC] active:scale-[0.97] ${compact ? 'px-5 py-2 text-[14px]' : 'px-6 py-2.5 text-[15px]'}`}>
                        Узнать
                    </button>
                </div>
                <div aria-hidden="true" className={`grid shrink-0 grid-cols-2 ${compact ? 'w-[92px]' : 'w-[104px] sm:w-[128px]'}`}>
                    {digits.map((digit, index) => (
                        <div key={index} className="yr-breathe" style={{ '--d': `${index * 450}ms` }}>
                            <PixelDisc digit={digit} variant={discVariant(index)} className="drop-shadow-[3px_3px_0_rgba(4,20,70,0.3)]" />
                        </div>
                    ))}
                </div>
            </div>
        </section>
    );
}
