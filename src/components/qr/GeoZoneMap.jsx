import React, { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Loader2, LocateFixed, Minus, Plus } from 'lucide-react';
import {
    MAX_ZOOM, MIN_ZOOM, TILE, clampZoom, distanceM, fitZoom, formatDistance, metersPerPixel, project, snapRadius,
    unproject,
} from './qrZones';

/*
 * Карта зоны: круг на тайлах 2ГИС, который двигают и растягивают пальцем или мышью.
 *
 * Без библиотеки карт — как мини-карта офисов вики (wiki/OfficeMap.jsx): тайлы те же (наш кэширующий
 * прокси, потом 2ГИС напрямую), сверху — свой слой с кругом. Библиотека потянула бы новый пакет и
 * сотни килобайт ради одного круга.
 *
 * Как в iPhone, где место для напоминания задают кругом:
 *   - нажатие на карту ставит центр зоны; центр можно и перетащить;
 *   - белая точка на краю круга меняет радиус (подпись над ней — радиус в метрах);
 *   - карта двигается перетаскиванием, приближается колесом, щипком, двойным нажатием и кнопками.
 * С клавиатуры: стрелки двигают карту, «+» и «−» приближают.
 */

/* ОТКУДА ТАЙЛЫ — СНАЧАЛА 2ГИС НАПРЯМУЮ (владелец 10.12.2026: «нужно ускорить прогрузку самой карты, приходится
   ждать»). Замер в Chrome: 12 тайлов разом через наш прокси — 1,0–1,3 с (он отдаёт их по очереди из базы), напрямую
   у 2ГИС — 0,2–0,5 с. Карта здесь одна и тайлов на ней 10–15 — пачку в десятки картинок, которую 2ГИС режет (из-за
   неё у мини-карт офисов вики первым стоит прокси, wiki/OfficeMap.jsx), она не набирает. Не отдал 2ГИС —
   наш прокси, за ним второй хост 2ГИС. */
const tileSources = (base, z, x, y) => [
    `https://tile${(x + y) % 4}.maps.2gis.com/tiles?x=${x}&y=${y}&z=${z}&v=1`,
    `${base}/map/tile/${z}/${x}/${y}.png`,
    `https://tile${(x + y + 2) % 4}.maps.2gis.com/tiles?x=${x}&y=${y}&z=${z}&v=1`,
];

/* Соединения с четырьмя хостами тайлов открываем заранее, как только модуль карты загружен: первая картинка с
   каждого хоста не ждёт DNS и TLS. */
let preconnected = false;
function preconnectTiles() {
    if (preconnected || typeof document === 'undefined') return;
    preconnected = true;
    for (let i = 0; i < 4; i += 1) {
        const link = document.createElement('link');
        link.rel = 'preconnect';
        link.href = `https://tile${i}.maps.2gis.com`;
        link.crossOrigin = 'anonymous';
        document.head.appendChild(link);
    }
}
preconnectTiles();

/* Тайл проявляется, когда загрузился: при смене зума новые картинки не выскакивают по одной. */
const Tile = memo(({ base, x, y, z, left, top, size = TILE }) => {
    const [attempt, setAttempt] = useState(0);
    const [loaded, setLoaded] = useState(false);
    const sources = tileSources(base, z, x, y);
    if (attempt >= sources.length) return null;
    return (
        <img
            src={sources[attempt]}
            alt=""
            aria-hidden="true"
            draggable={false}
            decoding="async"
            width={size}
            height={size}
            onLoad={() => setLoaded(true)}
            onError={() => setAttempt((n) => n + 1)}
            className="pointer-events-none absolute max-w-none select-none transition-opacity duration-150"
            style={{ left, top, width: size, height: size, opacity: loaded ? 1 : 0 }}
        />
    );
});

/* Сколько держать прежний слой под новым после смены зума: новые тайлы 2ГИС приходят за 0,2–0,5 с. */
const GHOST_MS = 1200;

// Насколько сдвинулся палец, чтобы это было перетаскивание, а не нажатие.
const TAP_SLOP = 6;
// Колесо: сколько прокрутки на один шаг зума и пауза между шагами (тачпад шлёт десятки событий).
const WHEEL_STEP = 60;
const WHEEL_PAUSE_MS = 170;

/* Вид, в котором помещаются и круг зоны, и точка устройства (с её точностью, но не шире 500 м). */
function bothInView(center, radius, me, size) {
    const half = distanceM(center.lat, center.lng, me.lat, me.lng) / 2 + Math.max(radius, Math.min(me.accuracy || 0, 500));
    const middle = { lat: (center.lat + me.lat) / 2, lng: (center.lng + me.lng) / 2 };
    return { ...middle, zoom: fitZoom(half, middle.lat, size.w, size.h) };
}

const CONTROL = 'grid h-9 w-9 place-items-center text-slate-700 transition hover:bg-slate-50 active:bg-slate-100 '
    + 'disabled:text-slate-300 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/60';

export default function GeoZoneMap({
    base, center = null, radius = 150, fallback, onCenter = null, onRadius = null,
    limits = { min: 50, max: 3000 }, me = null, onLocate = null, locating = false,
    height = 340, invalid = false, focusKey = '', fitPoint = false,
}) {
    const boxRef = useRef(null);
    const [size, setSize] = useState({ w: 0, h: 0 });
    const [view, setView] = useState(null);
    const viewRef = useRef(view);
    viewRef.current = view;
    const gesture = useRef(null);
    const pointers = useRef(new Map());
    /* Прежний слой тайлов после смены зума — растянутый или сжатый под новый, пока новый грузится: без него карта
       на полсекунды становилась серой (так делают «Карты» iPhone). */
    const [ghost, setGhost] = useState(null);
    const ghostTimer = useRef(null);
    const wheel = useRef({ acc: 0, at: 0 });
    const [dragging, setDragging] = useState('');

    useLayoutEffect(() => {
        const node = boxRef.current;
        if (!node) return undefined;
        const read = () => {
            const rect = node.getBoundingClientRect();
            setSize((prev) => (prev.w === rect.width && prev.h === rect.height ? prev : { w: rect.width, h: rect.height }));
        };
        read();
        if (typeof ResizeObserver !== 'function') return undefined;
        const observer = new ResizeObserver(read);
        observer.observe(node);
        return () => observer.disconnect();
    }, []);

    /* Вид подстраивается под зону, когда её сменили снаружи (другая зона, ссылка 2ГИС, «Моё место»),
       — но не когда центр двигают на самой карте: там вид остаётся, где был. */
    const fitted = useRef('');
    useEffect(() => {
        if (!size.w || !size.h) return;
        const key = `${focusKey}|${size.w > 0}`;
        if (fitted.current === key && viewRef.current) return;
        fitted.current = key;
        const target = center || fallback;
        if (!target) return;
        /* fitPoint — карта «Сессий»: в кадре и круг зоны, и точка устройства, даже если оно в паре километров. */
        if (fitPoint && center && me) {
            setView(bothInView(center, radius, me, size));
            return;
        }
        setView({
            lat: target.lat,
            lng: target.lng,
            zoom: center ? fitZoom(radius, target.lat, size.w, size.h) : 12,
        });
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [focusKey, size.w, size.h]);

    /* Устройство ушло за край кадра (карточка «Сессий» перечитывается сама) — карта подстраивается, чтобы
       были видны и зона, и оно. Пока точка в кадре, вид не трогаем: его могли приблизить руками. */
    useEffect(() => {
        const current = viewRef.current;
        if (!fitPoint || !center || !me || !current || !size.w || !size.h) return;
        const c = project(current.lat, current.lng, current.zoom);
        const p = project(me.lat, me.lng, current.zoom);
        const x = p.x - (c.x - size.w / 2);
        const y = p.y - (c.y - size.h / 2);
        const margin = 28;
        if (x >= margin && x <= size.w - margin && y >= margin && y <= size.h - margin) return;
        setView(bothInView(center, radius, me, size));
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [me?.lat, me?.lng]);

    const topLeft = useMemo(() => {
        if (!view || !size.w) return null;
        const c = project(view.lat, view.lng, view.zoom);
        return { x: c.x - size.w / 2, y: c.y - size.h / 2 };
    }, [view, size]);

    const tiles = useMemo(() => {
        if (!topLeft) return [];
        const limit = 2 ** view.zoom;
        const result = [];
        for (let x = Math.floor(topLeft.x / TILE); x <= Math.floor((topLeft.x + size.w - 1) / TILE); x += 1) {
            for (let y = Math.floor(topLeft.y / TILE); y <= Math.floor((topLeft.y + size.h - 1) / TILE); y += 1) {
                if (y < 0 || y >= limit) continue;
                const wrapped = ((x % limit) + limit) % limit;
                result.push({
                    key: `${view.zoom}:${wrapped}:${y}`,
                    x: wrapped,
                    y,
                    worldX: x,
                    left: Math.round(x * TILE - topLeft.x),
                    top: Math.round(y * TILE - topLeft.y),
                });
            }
        }
        return result;
    }, [topLeft, view, size]);
    const tilesRef = useRef(tiles);
    tilesRef.current = tiles;

    /* Призрак — тайлы прежнего зума в координатах нынешнего: сторона 256·2^(Δz), место — от мирового пикселя. */
    const ghostTiles = useMemo(() => {
        if (!ghost || !topLeft || ghost.zoom === view.zoom) return [];
        const scale = 2 ** (view.zoom - ghost.zoom);
        const side = TILE * scale;
        return ghost.tiles.map((tile) => ({
            ...tile,
            key: `ghost:${tile.key}`,
            z: ghost.zoom,
            size: side,
            left: Math.round(tile.worldX * side - topLeft.x),
            top: Math.round(tile.y * side - topLeft.y),
        })).filter((tile) => tile.left < size.w && tile.top < size.h
            && tile.left + tile.size > 0 && tile.top + tile.size > 0);
    }, [ghost, topLeft, view, size]);

    const toScreen = useCallback((lat, lng) => {
        if (!topLeft) return null;
        const p = project(lat, lng, view.zoom);
        return { x: p.x - topLeft.x, y: p.y - topLeft.y };
    }, [topLeft, view]);

    const toGeo = useCallback((x, y, at = viewRef.current) => {
        const c = project(at.lat, at.lng, at.zoom);
        return unproject(c.x - size.w / 2 + x, c.y - size.h / 2 + y, at.zoom);
    }, [size]);

    const local = (event) => {
        const rect = boxRef.current.getBoundingClientRect();
        return { x: event.clientX - rect.left, y: event.clientY - rect.top };
    };

    /* Приблизить на шаг, оставив точку под курсором (или центр) на месте. Нынешние тайлы остаются призраком под
       новым зумом, пока новые грузятся. */
    const zoomAround = useCallback((delta, point = null) => {
        const current = viewRef.current;
        if (!current) return;
        const zoom = clampZoom(current.zoom + delta);
        if (zoom === current.zoom) return;
        const at = point || { x: size.w / 2, y: size.h / 2 };
        const geo = toGeo(at.x, at.y, current);
        const p = project(geo.lat, geo.lng, zoom);
        const next = unproject(p.x - at.x + size.w / 2, p.y - at.y + size.h / 2, zoom);
        setGhost(tilesRef.current.length ? { zoom: current.zoom, tiles: tilesRef.current } : null);
        if (ghostTimer.current) clearTimeout(ghostTimer.current);
        ghostTimer.current = setTimeout(() => setGhost(null), GHOST_MS);
        setView({ lat: next.lat, lng: next.lng, zoom });
    }, [size, toGeo]);
    useEffect(() => () => { if (ghostTimer.current) clearTimeout(ghostTimer.current); }, []);

    useEffect(() => {
        const node = boxRef.current;
        if (!node) return undefined;
        // Колесо — родным слушателем: у реактовского onWheel нельзя отменить прокрутку страницы.
        const onWheel = (event) => {
            event.preventDefault();
            const now = Date.now();
            wheel.current.acc += event.deltaY;
            if (Math.abs(wheel.current.acc) < WHEEL_STEP || now - wheel.current.at < WHEEL_PAUSE_MS) return;
            const rect = node.getBoundingClientRect();
            zoomAround(wheel.current.acc < 0 ? 1 : -1, { x: event.clientX - rect.left, y: event.clientY - rect.top });
            wheel.current = { acc: 0, at: now };
        };
        node.addEventListener('wheel', onWheel, { passive: false });
        return () => node.removeEventListener('wheel', onWheel);
    }, [zoomAround]);

    const radiusPx = center && view ? radius / metersPerPixel(center.lat, view.zoom) : 0;
    const centerPx = center ? toScreen(center.lat, center.lng) : null;
    const handlePx = centerPx ? { x: centerPx.x + radiusPx, y: centerPx.y } : null;
    const mePx = me ? toScreen(me.lat, me.lng) : null;
    const meAccuracyPx = me && view ? (me.accuracy || 0) / metersPerPixel(me.lat, view.zoom) : 0;

    const onPointerDown = (event) => {
        if (!view || event.button > 0) return;
        const point = local(event);
        pointers.current.set(event.pointerId, point);
        boxRef.current.setPointerCapture?.(event.pointerId);
        if (pointers.current.size === 2) {
            const [a, b] = [...pointers.current.values()];
            gesture.current = { mode: 'pinch', distance: Math.hypot(a.x - b.x, a.y - b.y) || 1 };
            return;
        }
        const handle = event.target.closest?.('[data-map-handle]')?.getAttribute('data-map-handle') || '';
        const mode = (handle === 'radius' && onRadius) || (handle === 'center' && onCenter) ? handle : 'pan';
        gesture.current = { mode, start: point, view, moved: false };
        if (mode !== 'pan') setDragging(mode);
    };

    const onPointerMove = (event) => {
        const state = gesture.current;
        if (!state || !pointers.current.has(event.pointerId)) return;
        const point = local(event);
        pointers.current.set(event.pointerId, point);
        if (state.mode === 'pinch') {
            const [a, b] = [...pointers.current.values()];
            const distance = Math.hypot(a.x - b.x, a.y - b.y);
            const ratio = distance / state.distance;
            if (ratio > 1.6 || ratio < 0.62) {
                zoomAround(ratio > 1 ? 1 : -1, { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 });
                state.distance = distance;
            }
            return;
        }
        const dx = point.x - state.start.x;
        const dy = point.y - state.start.y;
        if (!state.moved && Math.hypot(dx, dy) > TAP_SLOP) state.moved = true;
        if (state.mode === 'pan' && state.moved) {
            const c = project(state.view.lat, state.view.lng, state.view.zoom);
            const next = unproject(c.x - dx, c.y - dy, state.view.zoom);
            setView({ ...state.view, lat: next.lat, lng: next.lng });
        } else if (state.mode === 'center') {
            const geo = toGeo(point.x, point.y);
            onCenter(geo.lat, geo.lng, 'drag');
        } else if (state.mode === 'radius' && centerPx) {
            const meters = Math.hypot(point.x - centerPx.x, point.y - centerPx.y) * metersPerPixel(center.lat, view.zoom);
            onRadius(snapRadius(meters, limits.min, limits.max));
        }
    };

    const onPointerUp = (event) => {
        const state = gesture.current;
        pointers.current.delete(event.pointerId);
        boxRef.current?.releasePointerCapture?.(event.pointerId);
        if (pointers.current.size > 0) {
            // Отпустили один палец из двух — дальше просто ведём карту оставшимся.
            const [rest] = [...pointers.current.values()];
            gesture.current = { mode: 'pan', start: rest, view: viewRef.current, moved: true };
            return;
        }
        gesture.current = null;
        setDragging('');
        if (state?.mode === 'pan' && !state.moved && onCenter && event.type === 'pointerup') {
            const point = local(event);
            const geo = toGeo(point.x, point.y);
            onCenter(geo.lat, geo.lng, 'tap');
        }
    };

    const onKeyDown = (event) => {
        if (!view) return;
        const step = 80;
        const moves = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] };
        if (moves[event.key]) {
            event.preventDefault();
            const c = project(view.lat, view.lng, view.zoom);
            const next = unproject(c.x + moves[event.key][0], c.y + moves[event.key][1], view.zoom);
            setView({ ...view, lat: next.lat, lng: next.lng });
        } else if (event.key === '+' || event.key === '=') {
            event.preventDefault();
            zoomAround(1);
        } else if (event.key === '-' || event.key === '_') {
            event.preventDefault();
            zoomAround(-1);
        }
    };

    const editable = Boolean(onCenter);

    return (
        <div
            ref={boxRef}
            tabIndex={0}
            role="application"
            aria-label="Карта зоны. Нажмите, чтобы поставить центр; стрелки двигают карту, плюс и минус приближают"
            data-qr-zone-map
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerUp}
            onDoubleClick={(event) => { event.preventDefault(); zoomAround(1, local(event)); }}
            onKeyDown={onKeyDown}
            className={`relative select-none overflow-hidden rounded-2xl bg-[#eef0f2] outline-none ring-1 transition-shadow focus-visible:ring-2 focus-visible:ring-blue-500/60 ${
                invalid ? 'ring-2 ring-rose-400/80' : 'ring-slate-200/80'} ${
                dragging ? 'cursor-grabbing' : (editable ? 'cursor-crosshair' : 'cursor-grab')}`}
            style={{ height, touchAction: 'none' }}
        >
            {ghostTiles.map((tile) => (
                <Tile key={tile.key} base={base} x={tile.x} y={tile.y} z={tile.z} left={tile.left} top={tile.top}
                      size={tile.size} />
            ))}
            {tiles.map((tile) => (
                <Tile key={tile.key} base={base} x={tile.x} y={tile.y} z={view.zoom} left={tile.left} top={tile.top} />
            ))}

            <svg className="pointer-events-none absolute inset-0 h-full w-full" aria-hidden="true">
                {mePx && meAccuracyPx > 6 && (
                    <circle cx={mePx.x} cy={mePx.y} r={meAccuracyPx} fill="rgba(10,132,255,0.10)" stroke="rgba(10,132,255,0.25)" />
                )}
                {centerPx && (
                    <circle cx={centerPx.x} cy={centerPx.y} r={Math.max(radiusPx, 1)}
                            fill="rgba(10,132,255,0.16)" stroke="#0a84ff" strokeWidth="2" />
                )}
                {centerPx && handlePx && (
                    <line x1={centerPx.x} y1={centerPx.y} x2={handlePx.x} y2={handlePx.y}
                          stroke="#0a84ff" strokeWidth="1.5" strokeDasharray="4 4" opacity="0.7" />
                )}
            </svg>

            {/* Устройство — как «Я» в Картах iPhone: точка с белым кантом и мягким пульсом вокруг. */}
            {mePx && (
                <span className="pointer-events-none absolute -translate-x-1/2 -translate-y-1/2" style={{ left: mePx.x, top: mePx.y }}
                      data-map-device title="Устройство">
                    <span className="absolute -inset-2.5 rounded-full bg-[#0a84ff]/30 motion-safe:animate-ping" />
                    <span className="relative block h-4 w-4 rounded-full border-[3px] border-white bg-[#0a84ff] shadow-[0_1px_4px_rgba(15,23,42,0.35)]" />
                </span>
            )}

            {/* Центр зоны — только там, где его двигают: на карте просмотра он путался бы с точкой устройства. */}
            {centerPx && onCenter && (
                <span
                    data-map-handle="center"
                    title={onCenter ? 'Перетащите, чтобы сдвинуть зону' : undefined}
                    className={`absolute h-[22px] w-[22px] -translate-x-1/2 -translate-y-1/2 rounded-full border-[3px] border-white bg-[#0a84ff] shadow-[0_2px_6px_rgba(15,23,42,0.35)] transition-transform ${
                        onCenter ? 'cursor-grab active:scale-110' : 'pointer-events-none'}`}
                    style={{ left: centerPx.x, top: centerPx.y }}
                />
            )}

            {handlePx && onRadius && (
                <>
                    <span
                        data-map-handle="radius"
                        title="Потяните, чтобы изменить радиус"
                        className="absolute h-7 w-7 -translate-x-1/2 -translate-y-1/2 cursor-ew-resize rounded-full bg-white shadow-[0_2px_8px_rgba(15,23,42,0.35)] ring-1 ring-slate-900/5 transition-transform active:scale-110"
                        style={{ left: handlePx.x, top: handlePx.y }}
                    />
                    <span className="pointer-events-none absolute -translate-x-1/2 whitespace-nowrap rounded-full bg-white/95 px-2 py-0.5 text-[12px] font-semibold tabular-nums text-slate-800 shadow-[0_1px_4px_rgba(15,23,42,0.18)]"
                          style={{ left: handlePx.x, top: handlePx.y - 34 }}>
                        {formatDistance(radius)}
                    </span>
                </>
            )}

            {!center && editable && view && (
                <div className="pointer-events-none absolute inset-x-0 top-1/2 flex -translate-y-1/2 justify-center px-6">
                    <span className="rounded-full bg-slate-900/70 px-3.5 py-2 text-center text-[13px] font-medium text-white backdrop-blur">
                        Нажмите на карту, чтобы поставить центр зоны
                    </span>
                </div>
            )}

            {/* Управление — в углу, как в «Картах»: столбик приближения и кнопка «Моё место». */}
            <div className="absolute right-3 top-3 flex flex-col gap-2" onPointerDown={(event) => event.stopPropagation()}>
                <div className="flex flex-col overflow-hidden rounded-xl bg-white/95 shadow-[0_2px_10px_rgba(15,23,42,0.18)] ring-1 ring-slate-900/5 backdrop-blur">
                    <button type="button" className={CONTROL} onClick={() => zoomAround(1)}
                            disabled={!view || view.zoom >= MAX_ZOOM} aria-label="Приблизить" title="Приблизить">
                        <Plus size={17} />
                    </button>
                    <span className="h-px bg-slate-200" />
                    <button type="button" className={CONTROL} onClick={() => zoomAround(-1)}
                            disabled={!view || view.zoom <= MIN_ZOOM} aria-label="Отдалить" title="Отдалить">
                        <Minus size={17} />
                    </button>
                </div>
                {onLocate && (
                    <button type="button" onClick={onLocate} disabled={locating}
                            className={`${CONTROL} rounded-xl bg-white/95 text-blue-600 shadow-[0_2px_10px_rgba(15,23,42,0.18)] ring-1 ring-slate-900/5 backdrop-blur`}
                            aria-label="Поставить центр в моё место" title="Поставить центр в моё место">
                        {locating ? <Loader2 size={17} className="animate-spin" /> : <LocateFixed size={17} />}
                    </button>
                )}
            </div>

            <span className="pointer-events-none absolute bottom-1.5 left-2 rounded bg-white/75 px-1 text-[10px] text-slate-500">
                © 2ГИС
            </span>
        </div>
    );
}
