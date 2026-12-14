import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { ChevronDown } from 'lucide-react';
import ReactionEmoji from './ReactionEmoji';
import { REACTIONS, pickerSizing, quickReactions, reactionOf, readRecent } from './reactionCatalog';
import { warmUp } from './reactionMotion';

/*
 * Панель реакций — как в Telegram (снимки панели с Мака владельца 14.12.2026):
 * сначала быстрый ряд из семи реакций и стрелка, по стрелке — все реакции
 * сеткой по восемь. Реакции быстрого ряда при открытии оживают по одной,
 * любая — при наведении; выбранная сейчас — в голубом кружке.
 *
 * Панель — порталом в body над кнопкой (или над точкой правого щелчка и
 * долгого нажатия), под кнопкой — если сверху нет места; всегда целиком в
 * пределах экрана. Закрывается щелчком мимо, Escape, прокруткой страницы и
 * выбором.
 *
 * Телефон: ряд из семи и стрелка должны влезть в ширину экрана — на узком
 * экране клетка реакции ужимается с 40 до 32 px, а сетка «все реакции» берёт
 * столько столбцов, сколько помещается (от шести до восьми).
 *
 * anchor — прямоугольник {left, top, width, height} в координатах окна;
 * owner — кнопка, открывшая панель (её щелчок панель закрывает сам);
 * keyboard — панель открыли с клавиатуры: фокус сразу на реакции, стрелки ходят
 * по ним. Открыли мышью — фокус не трогаем (рамка фокуса там лишняя).
 */

const MARGIN = 8;
const GAP = 8;

const clamp = (value, low, high) => Math.min(Math.max(value, low), Math.max(low, high));

const placeFor = (anchor, size, side = null) => {
    const width = window.innerWidth;
    const height = window.innerHeight;
    const roomAbove = anchor.top - MARGIN - GAP;
    const roomBelow = height - (anchor.top + anchor.height) - MARGIN - GAP;
    const above = side ? side === 'above' : (roomAbove >= size.height || roomAbove > roomBelow);
    const top = above ? anchor.top - GAP - size.height : anchor.top + anchor.height + GAP;
    return {
        left: clamp(anchor.left + anchor.width / 2 - size.width / 2, MARGIN, width - size.width - MARGIN),
        top: clamp(top, MARGIN, height - size.height - MARGIN),
        side: above ? 'above' : 'below',
    };
};

export default function ReactionPicker({ anchor, owner = null, current = null, keyboard = false, onPick, onClose }) {
    const panelRef = useRef(null);
    const [expanded, setExpanded] = useState(false);
    const [pos, setPos] = useState(null);
    const [plays, setPlays] = useState({});
    const quick = useMemo(() => quickReactions(readRecent()), []);
    const sizing = useMemo(() => pickerSizing(window.innerWidth, quick.length), [quick.length]);
    const timers = useRef([]);

    const bump = useCallback((code) => setPlays((prev) => ({ ...prev, [code]: (prev[code] || 0) + 1 })), []);

    // Место — по настоящему размеру панели, до показа кадра; при раскрытии
    // сторона (над кнопкой или под ней) остаётся прежней: панель растёт от ряда.
    // Размер — offsetWidth/offsetHeight, а не getBoundingClientRect: панель
    // появляется из масштаба 0,82, и рамка с учётом трансформации была бы на
    // пятую часть меньше — на телефоне ряд уезжал за правый край экрана.
    useLayoutEffect(() => {
        const node = panelRef.current;
        if (!node || !anchor) return;
        setPos((prev) => placeFor(anchor, { width: node.offsetWidth, height: node.offsetHeight }, prev?.side || null));
    }, [anchor, expanded]);

    // Быстрый ряд оживает по одной реакции, как у Telegram.
    useEffect(() => {
        warmUp(quick);
        timers.current = quick.map((code, index) => window.setTimeout(() => bump(code), 90 + index * 70));
        return () => timers.current.forEach((timer) => window.clearTimeout(timer));
    }, [bump, quick]);

    useEffect(() => {
        // Нажатие на саму кнопку «поставить реакцию» закрывает панель её щелчком,
        // а не здесь: иначе щелчок тут же открыл бы панель снова.
        const onDown = (event) => {
            if (panelRef.current?.contains(event.target) || owner?.contains(event.target)) return;
            onClose(false);
        };
        const onKey = (event) => {
            if (event.key !== 'Escape') return;
            event.stopPropagation();
            onClose(true);
        };
        const onScroll = (event) => {
            if (panelRef.current?.contains(event.target)) return;
            onClose(false);
        };
        // На телефоне при прокрутке прячется и появляется строка адреса — высота
        // окна меняется. Закрываем только при смене ширины (поворот экрана).
        const width = window.innerWidth;
        const onResize = () => {
            if (Math.abs(window.innerWidth - width) > 1) onClose(false);
        };
        document.addEventListener('pointerdown', onDown, true);
        document.addEventListener('keydown', onKey, true);
        window.addEventListener('scroll', onScroll, true);
        window.addEventListener('resize', onResize);
        return () => {
            document.removeEventListener('pointerdown', onDown, true);
            document.removeEventListener('keydown', onKey, true);
            window.removeEventListener('scroll', onScroll, true);
            window.removeEventListener('resize', onResize);
        };
    }, [onClose, owner]);

    // С клавиатуры: фокус на выбранную (или первую) реакцию, стрелки ходят по ряду и сетке.
    useEffect(() => {
        if (!pos || !keyboard) return;
        const buttons = [...(panelRef.current?.querySelectorAll('[data-reaction-code]') || [])];
        const target = buttons.find((button) => button.dataset.reactionCode === current) || buttons[0];
        target?.focus({ preventScroll: true });
    }, [Boolean(pos), expanded]); // eslint-disable-line react-hooks/exhaustive-deps

    const onKeyDown = (event) => {
        const buttons = [...(panelRef.current?.querySelectorAll('[data-reaction-code], [data-reaction-more]') || [])];
        const index = buttons.indexOf(document.activeElement);
        const row = expanded ? sizing.columns : 1;
        const steps = { ArrowRight: 1, ArrowLeft: -1, ArrowDown: row, ArrowUp: -row };
        if (!(event.key in steps) || index < 0) return;
        event.preventDefault();
        buttons[clamp(index + steps[event.key], 0, buttons.length - 1)]?.focus();
    };

    const item = (code, index, size) => {
        const reaction = reactionOf(code);
        const selected = code === current;
        return (
            <button
                key={code}
                type="button"
                role="menuitemradio"
                aria-checked={selected}
                aria-label={reaction?.label || code}
                title={reaction?.label}
                data-reaction-code={code}
                onClick={() => onPick(code)}
                onPointerEnter={(event) => { if (event.pointerType === 'mouse') bump(code); }}
                onFocus={(event) => { if (event.target.matches(':focus-visible')) bump(code); }}
                className={`grid shrink-0 place-items-center rounded-full outline-none transition-transform duration-150 ease-out hover:scale-[1.22] focus-visible:scale-[1.22] focus-visible:ring-2 focus-visible:ring-blue-400/70 active:scale-95 ${
                    expanded ? '' : 'rx-item-in'} ${selected ? 'bg-blue-50 ring-1 ring-blue-200' : ''}`}
                style={{ width: sizing.cell, height: sizing.cell, '--rx-i': index }}
            >
                <ReactionEmoji code={code} size={size} play={plays[code] || 0} lazy={expanded} />
            </button>
        );
    };

    return createPortal(
        <div
            ref={panelRef}
            role="menu"
            aria-label="Реакции"
            onKeyDown={onKeyDown}
            className={`fixed z-[4400] bg-white shadow-[0_18px_50px_-12px_rgba(15,23,42,0.35)] ring-1 ring-slate-200/80 ${
                expanded ? 'rounded-[22px] p-2' : 'rounded-full p-1.5 rx-panel-in'}`}
            style={{
                left: pos?.left ?? 0,
                top: pos?.top ?? 0,
                visibility: pos ? 'visible' : 'hidden',
                transformOrigin: pos?.side === 'below' ? 'top center' : 'bottom center',
            }}
        >
            {expanded ? (
                <div
                    className="rx-grid-in grid overflow-y-auto overscroll-contain"
                    style={{
                        gridTemplateColumns: `repeat(${sizing.columns}, ${sizing.cell}px)`,
                        maxHeight: `min(${Math.ceil(REACTIONS.length / sizing.columns) * sizing.cell}px, calc(100vh - ${MARGIN * 2 + 16}px))`,
                        '--rx-from': pos?.side === 'below' ? '-8px' : '8px',
                    }}
                >
                    {REACTIONS.map((reaction, index) => item(reaction.code, index, sizing.emoji))}
                </div>
            ) : (
                <div className="flex items-center">
                    {quick.map((code, index) => item(code, index, sizing.emoji))}
                    <button
                        type="button"
                        data-reaction-more=""
                        aria-label="Все реакции"
                        aria-expanded={false}
                        title="Все реакции"
                        onClick={() => setExpanded(true)}
                        className="rx-item-in ml-0.5 grid shrink-0 place-items-center rounded-full bg-slate-100 text-slate-500 outline-none transition hover:bg-slate-200 hover:text-slate-700 focus-visible:ring-2 focus-visible:ring-blue-400/70 active:scale-95"
                        style={{ width: sizing.more, height: sizing.more, '--rx-i': quick.length }}
                    >
                        <ChevronDown size={18} strokeWidth={2.4} aria-hidden="true" />
                    </button>
                </div>
            )}
        </div>,
        document.body,
    );
}
