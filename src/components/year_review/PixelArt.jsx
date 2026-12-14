/* «Итоги года»: пиксельная картинка из сетки (pixelGrid.js). SVG с crispEdges — клетки остаются квадратами на любом
 * размере, без размытия; ширину задаёт обёртка, высота — по пропорциям сетки. Общая для историй и баннера. */
import React from 'react';
import { discRows, pixelPaths } from './pixelGrid';

export function PixelArt({ rows, label, className = '', style }) {
    if (!rows || !rows.length) return null;
    const { width, height, paths } = pixelPaths(rows);
    return (
        <svg viewBox={`0 0 ${width} ${height}`} shapeRendering="crispEdges" role={label ? 'img' : undefined}
             aria-label={label || undefined} aria-hidden={label ? undefined : 'true'} focusable="false"
             className={`block h-auto w-full select-none ${className}`} style={style}>
            {paths.map((path) => <path key={path.fill} d={path.d} fill={path.fill} />)}
        </svg>
    );
}

/* Круг года с цифрой: оранжевый или белый, как круги паттерна брендбука. */
export function PixelDisc({ digit, variant = 'orange', label, className = '', style }) {
    return <PixelArt rows={discRows(digit, variant)} label={label} className={className} style={style} />;
}
