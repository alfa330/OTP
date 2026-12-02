import React, { useEffect, useRef, useState } from 'react';
import { Sparkles } from './SantaDecor';
import bigTreeImage from './assets/bigtree.webp';
import firImage from './assets/fir.webp';
import signImage from './assets/sign.webp';
import presentsLeftImage from './assets/presents-left.webp';
import presentsRightImage from './assets/presents-right.webp';

/*
 * Новогодний фон раздела по эскизу владельца (24.11.2026: «сделай в таком
 * стиле»): ночное небо со звёздами (фон корня — santa.css), снегопад, гирлянда,
 * три гряды снежных холмов с ёлочками, большая ёлка с огоньками справа,
 * табличка «Давай подарим настроение!» и подарки слева. Санты нет — владелец
 * убрал его («сделай предыдущий вариант, только убери санту»). Модели — из
 * Blender (scripts/secret_santa/santa_models.py).
 *
 * Раскладка зависит от ширины самого раздела (container query в santa.css),
 * а не окна: у портала слева сайдбар. Всё здесь — украшение: для читалок скрыто,
 * мышь сквозь него проходит. Двигаются только трансформация и прозрачность —
 * браузер ведёт это без перерисовки; при «уменьшить движение» всё стоит.
 */

const BULB_COLORS = [
    ['#ff5a5f', 'rgba(255, 90, 95, 0.45)'],
    ['#ffd166', 'rgba(255, 209, 102, 0.45)'],
    ['#5ee6a8', 'rgba(94, 230, 168, 0.4)'],
    ['#6ec6ff', 'rgba(110, 198, 255, 0.45)'],
    ['#fff3c4', 'rgba(255, 243, 196, 0.45)'],
    ['#ff8fd0', 'rgba(255, 143, 208, 0.4)'],
];

/* Холмы: контуры в своих viewBox, растягиваются по ширине раздела. Ёлочки
   стоят на гребнях — их места посчитаны по этим же кривым (bottom — высота
   склона в точке x, в % гряды, с запасом, чтобы основание тонуло в снегу). */
const HILL_FAR = 'M0 140 C 60 110 120 95 170 95 C 240 95 300 135 380 140 C 440 144 480 120 520 120 C 580 120 640 150 720 150 C 800 150 860 105 930 105 C 1000 105 1060 140 1130 138 C 1200 136 1240 85 1290 85 C 1350 85 1400 100 1440 110 L 1440 240 L 0 240 Z';
const HILL_MID = 'M0 78 C 140 52 260 56 380 72 C 520 90 640 96 760 92 C 900 88 1000 66 1120 62 C 1260 58 1360 70 1440 76 L 1440 170 L 0 170 Z';
const HILL_NEAR = 'M0 46 C 180 26 340 54 540 50 C 760 46 860 64 1040 54 C 1200 45 1330 30 1440 34 L 1440 100 L 0 100 Z';

const FAR_FIRS = [
    { x: 6.5, bottom: 53, height: 30 },
    { x: 10.2, bottom: 57, height: 42 },
    { x: 13.6, bottom: 56.5, height: 31 },
    { x: 35.4, bottom: 46.5, height: 30, wide: true },
    { x: 37.8, bottom: 46, height: 22, wide: true },
    { x: 63.6, bottom: 52.5, height: 33, wide: true },
    { x: 66.4, bottom: 52, height: 24, wide: true },
    { x: 86.0, bottom: 55, height: 30 },
    { x: 89.2, bottom: 61, height: 42 },
    { x: 92.2, bottom: 60.5, height: 30 },
];

const MID_FIRS = [
    { x: 22, bottom: 58.5, height: 50 },
    { x: 25, bottom: 55.5, height: 36 },
    { x: 74, bottom: 58.5, height: 48 },
    { x: 77, bottom: 60, height: 34 },
];

/* Блёстки на большой ёлке — поверх огоньков картинки, в % её размера. */
const TREE_SPARKLES = [
    { x: 49.5, y: 8.5, size: 30, delay: 0, duration: 3.2, color: '#fff3c4' },
    { x: 42, y: 31, size: 13, delay: -0.6, color: '#fff6d8' },
    { x: 60, y: 37, size: 11, delay: -1.7, color: '#ffd166' },
    { x: 33, y: 49, size: 14, delay: -1.1, color: '#fff6d8' },
    { x: 64, y: 52, size: 12, delay: -2.3, color: '#fff6d8' },
    { x: 49, y: 58, size: 10, delay: -0.3, color: '#ffd166' },
    { x: 25, y: 64, size: 13, delay: -1.9, color: '#fff6d8' },
    { x: 72, y: 67, size: 14, delay: -0.9, color: '#fff6d8' },
    { x: 41, y: 74, size: 11, delay: -2.6, color: '#ffd166' },
    { x: 18, y: 78, size: 12, delay: -1.4, color: '#fff6d8' },
    { x: 80, y: 80, size: 13, delay: -0.1, color: '#fff6d8' },
    { x: 58, y: 83, size: 10, delay: -2.1, color: '#ffd166' },
];

/* Провод гирлянды: дуги между крючками, лампочки — точками на дугах
   (квадратичная кривая Безье: крючок, провис, крючок). */
export function garlandLayout(width) {
    if (!(width > 0)) return { path: '', bulbs: [] };
    const compact = width < 640;
    const span = compact ? 150 : 230;
    const sag = compact ? 20 : 30;
    const top = 6;
    const count = Math.max(2, Math.round(width / span));
    const step = width / count;
    let path = `M 0 ${top}`;
    const bulbs = [];
    const perSpan = compact ? 3 : 4;
    for (let i = 0; i < count; i += 1) {
        const x0 = i * step;
        const cx = x0 + step / 2;
        const x1 = x0 + step;
        path += ` Q ${cx} ${top + sag * 2} ${x1} ${top}`;
        for (let k = 1; k <= perSpan; k += 1) {
            const t = k / (perSpan + 1);
            const x = (1 - t) ** 2 * x0 + 2 * (1 - t) * t * cx + t * t * x1;
            const y = (1 - t) ** 2 * top + 2 * (1 - t) * t * (top + sag * 2) + t * t * top;
            const slope = (2 * (1 - t) * (top + sag * 2 - top) + 2 * t * (top - (top + sag * 2))) / step;
            bulbs.push({ x, y, angle: Math.atan(slope) * (180 / Math.PI) * 0.6, index: bulbs.length });
        }
    }
    return { path, bulbs };
}

function Garland() {
    const ref = useRef(null);
    const [width, setWidth] = useState(0);
    useEffect(() => {
        const el = ref.current;
        if (!el) return undefined;
        const measure = () => setWidth(el.clientWidth);
        measure();
        if (typeof ResizeObserver === 'undefined') return undefined;
        const observer = new ResizeObserver(measure);
        observer.observe(el);
        return () => observer.disconnect();
    }, []);
    const { path, bulbs } = garlandLayout(width);
    return (
        <div ref={ref} className="absolute inset-x-0 top-0 h-24">
            {width > 0 && (
                <svg width={width} height={90} className="absolute left-0 top-0">
                    <path d={path} className="santa-garland-wire" />
                </svg>
            )}
            {bulbs.map((bulb) => {
                const [color, glow] = BULB_COLORS[bulb.index % BULB_COLORS.length];
                return (
                    <span key={bulb.index} className="santa-bulb"
                          style={{
                              left: bulb.x,
                              top: bulb.y + 2,
                              transform: `rotate(${bulb.angle}deg)`,
                              '--bulb': color,
                              '--bulb-glow': glow,
                              '--delay': `${(bulb.index % 7) * -0.45}s`,
                              '--twinkle': `${2.6 + (bulb.index % 5) * 0.35}s`,
                          }} />
                );
            })}
        </div>
    );
}

function Hills({ className, viewBox, path, gradient, stops, firs = [], firClass }) {
    return (
        <div className={`santa-hills ${className}`}>
            <svg viewBox={viewBox} preserveAspectRatio="none" className="absolute inset-0 h-full w-full">
                <defs>
                    <linearGradient id={gradient} x1="0" y1="0" x2="0" y2="1">
                        {stops.map(([offset, color]) => <stop key={offset} offset={offset} stopColor={color} />)}
                    </linearGradient>
                </defs>
                <path d={path} fill={`url(#${gradient})`} />
            </svg>
            {firs.map((fir) => (
                <img key={fir.x} src={firImage} alt="" draggable="false"
                     className={`santa-fir ${firClass} ${fir.wide ? 'santa-only-wide' : ''}`}
                     style={{ left: `${fir.x}%`, bottom: `${fir.bottom}%`, height: `${fir.height}%` }} />
            ))}
        </div>
    );
}

export default function SantaBackdrop() {
    return (
        <div className="santa-backdrop pointer-events-none absolute inset-0 z-0 overflow-hidden" aria-hidden="true">
            <div className="santa-stars absolute inset-0" />
            <div className="santa-snow santa-snow-far" />
            <div className="santa-snow santa-snow-mid" />
            <Garland />
            <Hills className="santa-hills-far" viewBox="0 0 1440 240" path={HILL_FAR} gradient="santa-hill-far"
                   stops={[['0', '#a9bfe0'], ['1', '#7f99c4']]} firs={FAR_FIRS} firClass="santa-fir-far" />
            <Hills className="santa-hills-mid" viewBox="0 0 1440 170" path={HILL_MID} gradient="santa-hill-mid"
                   stops={[['0', '#dce7f6'], ['1', '#b8cbe6']]} firs={MID_FIRS} firClass="santa-fir-mid" />
            <Hills className="santa-hills-near" viewBox="0 0 1440 100" path={HILL_NEAR} gradient="santa-hill-near"
                   stops={[['0', '#ffffff'], ['1', '#e4edf9']]} />
            <img src={signImage} alt="" draggable="false" className="santa-sign" />
            <img src={presentsLeftImage} alt="" draggable="false" className="santa-presents santa-presents-left" />
            <div className="santa-bigtree">
                <img src={bigTreeImage} alt="" draggable="false" className="block h-full w-auto" />
                <Sparkles points={TREE_SPARKLES} />
            </div>
            <img src={presentsRightImage} alt="" draggable="false" className="santa-presents santa-presents-right" />
            <div className="santa-snow santa-snow-near" />
        </div>
    );
}
