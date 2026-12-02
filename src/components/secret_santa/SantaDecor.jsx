import React, { forwardRef, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Snowflake } from 'lucide-react';
import { CAP_HEIGHT, snowCapLayout } from './santaModel';

/*
 * Украшения карточек «Тайного Санты» по эскизу владельца (24.11.2026: «сделай
 * в таком стиле»): толстая снежная шапка с подтёками поверх карточки, бледные
 * снежинки внутри неё, блёстки вокруг аватара и на ёлке.
 *
 * Шапка — SVG по настоящей ширине карточки: растянутая готовая картинка на
 * узкой карточке сплющила бы бугры и подтёки. Форма случайная, но своя у каждой
 * карточки и одна и та же от показа к показу (зерно — номер карточки).
 */

const CAP_OVERHANG = 7;     // шапка шире карточки на столько с каждого бока
const CAP_RISE = 17;        // и поднимается над её верхним краем

/* Шапка меряет карточку-родителя: ширина по раскладке (offsetWidth), без
   transform — во время превращения письма в карточку она сжата анимацией. */
function SnowCap({ seed }) {
    const ref = useRef(null);
    const [width, setWidth] = useState(0);
    useLayoutEffect(() => {
        const card = ref.current?.parentElement;
        if (!card) return undefined;
        const measure = () => setWidth(card.offsetWidth);
        measure();
        if (typeof ResizeObserver === 'undefined') return undefined;
        const observer = new ResizeObserver(measure);
        observer.observe(card);
        return () => observer.disconnect();
    }, []);
    const full = width + CAP_OVERHANG * 2;
    const { d } = useMemo(() => snowCapLayout(full, seed), [full, seed]);
    return (
        <span ref={ref} className="santa-cap" aria-hidden="true"
              style={{ left: -CAP_OVERHANG, top: -CAP_RISE, height: CAP_HEIGHT }}>
            {d && (
                <svg width={full} height={CAP_HEIGHT} viewBox={`0 0 ${full} ${CAP_HEIGHT}`}>
                    <path d={d} className="santa-cap-shade" transform="translate(0 2.6)" />
                    <path d={d} className="santa-cap-snow" />
                </svg>
            )}
        </span>
    );
}

/* Бледные снежинки внутри карточки — по краям, под содержимым. */
const FLAKES = [
    { right: 18, top: 26, size: 34, rotate: 12 },
    { right: 64, top: 70, size: 16, rotate: -20 },
    { left: 16, bottom: 18, size: 24, rotate: 25 },
    { right: 26, bottom: 22, size: 20, rotate: 0 },
];

function CardFlakes() {
    return (
        <span className="santa-flakes" aria-hidden="true">
            {FLAKES.map(({ size, rotate, ...place }, index) => (
                <Snowflake key={index} size={size} strokeWidth={1.6}
                           style={{ ...place, transform: `rotate(${rotate}deg)` }} />
            ))}
        </span>
    );
}

/**
 * Карточка раздела: морозная подложка, снежная шапка, снежинки. Содержимое —
 * над украшениями. decor — то, что висит на краях (остролист, подарки).
 */
export const SantaCard = forwardRef(function SantaCard({ as: Tag = 'section', seed = 1, decor = null, className = '', children, ...rest }, ref) {
    return (
        <Tag ref={ref} className={`santa-card ${className}`} {...rest}>
            <CardFlakes />
            <SnowCap seed={seed} />
            {decor}
            <div className="santa-card-body">{children}</div>
        </Tag>
    );
});

/* Блёстка — четырёхлучевая звёздочка; мерцает масштабом и прозрачностью. */
export function Sparkle({ style, className = '' }) {
    return (
        <svg viewBox="0 0 24 24" aria-hidden="true" className={`santa-sparkle ${className}`} style={style}>
            <path d="M12 0 C12.9 7.6 16.4 11.1 24 12 C16.4 12.9 12.9 16.4 12 24 C11.1 16.4 7.6 12.9 0 12 C7.6 11.1 11.1 7.6 12 0 Z" />
        </svg>
    );
}

/** Россыпь блёсток: points — [{ x, y (в % контейнера), size (px), delay (с), color }]. */
export function Sparkles({ points, className = '' }) {
    return (
        <span className={`pointer-events-none absolute inset-0 ${className}`} aria-hidden="true">
            {points.map((point, index) => (
                <Sparkle key={index}
                         style={{
                             left: `${point.x}%`,
                             top: `${point.y}%`,
                             width: point.size,
                             height: point.size,
                             marginLeft: -point.size / 2,
                             marginTop: -point.size / 2,
                             animationDelay: `${point.delay}s`,
                             animationDuration: `${point.duration ?? 2.6}s`,
                             color: point.color,
                         }} />
            ))}
        </span>
    );
}
