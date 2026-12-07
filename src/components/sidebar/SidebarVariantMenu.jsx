import React, { forwardRef, useCallback, useEffect, useImperativeHandle, useRef, useState } from 'react';
import FaIcon from '../common/FaIcon';

/*
 * Подменю пункта сайдбара — выбор варианта раздела (отдела, направления), как «Расчет ресурсов →
 * Линия / Чат» и «Аукцион смен → СЗоВ / Тез КЦ» (решение владельца 13.11.2026: выбор варианта —
 * навигация, его место в меню рядом с пунктом, а внутри раздела — только подпись варианта).
 *
 * Вид и поведение — те же, что у тех меню в App.jsx: белая панель сбоку от пункта (в шторке
 * телефона — под ним), едет за пунктом при прокрутке меню и сворачивании сайдбара, 200 мс
 * исчезает (animate-dropdown-reverse), закрывается щелчком мимо, Esc и выбором. Отличие одно:
 * состояние — своё, а не пара флагов в App.jsx, — пункт открывает меню через ref (toggle).
 * Сам пункт (кнопка с подписью .sidebar-text) остаётся в разметке меню: по ней личная
 * раскладка сайдбара узнаёт раздел (sidebarMenuElements.js).
 */

const CLOSE_MS = 200;

const SidebarVariantMenu = forwardRef(function SidebarVariantMenu({
    anchorRef, items, current = '', onPick, isMobileShell = false, label = 'Вариант раздела',
    icon = 'fas fa-building',
}, ref) {
    const [state, setState] = useState('closed');
    const [pos, setPos] = useState({ top: 0, left: 0 });
    const panel = useRef(null);
    const close = useCallback(() => setState((value) => (value === 'open' ? 'closing' : value)), []);

    useImperativeHandle(ref, () => ({
        toggle: () => setState((value) => (value === 'open' ? 'closing' : 'open')),
        close,
    }), [close]);

    useEffect(() => {
        if (state !== 'closing') return undefined;
        const timer = setTimeout(() => setState('closed'), CLOSE_MS);
        return () => clearTimeout(timer);
    }, [state]);

    const shown = state !== 'closed';
    useEffect(() => {
        if (!shown) return undefined;
        let frame = null;
        const update = () => {
            frame = null;
            const rect = anchorRef.current?.getBoundingClientRect();
            if (!rect) return;
            const next = isMobileShell ? { top: rect.bottom + 4, left: rect.left } : { top: rect.top, left: rect.right + 8 };
            setPos((prev) => (prev.top === next.top && prev.left === next.left ? prev : next));
        };
        const schedule = () => { if (frame === null) frame = requestAnimationFrame(update); };
        update();
        // Прокрутка списка разделов и листа шторки — любая прокрутка страницы (capture).
        window.addEventListener('scroll', schedule, true);
        window.addEventListener('resize', schedule);
        const sidebar = anchorRef.current?.closest('.sidebar');
        sidebar?.addEventListener('transitionend', schedule);
        const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(schedule) : null;
        if (anchorRef.current) observer?.observe(anchorRef.current);
        return () => {
            if (frame !== null) cancelAnimationFrame(frame);
            window.removeEventListener('scroll', schedule, true);
            window.removeEventListener('resize', schedule);
            sidebar?.removeEventListener('transitionend', schedule);
            observer?.disconnect();
        };
    }, [shown, anchorRef, isMobileShell]);

    useEffect(() => {
        if (state !== 'open') return undefined;
        const onDown = (event) => {
            if (anchorRef.current?.contains(event.target) || panel.current?.contains(event.target)) return;
            close();
        };
        const onKey = (event) => { if (event.key === 'Escape') close(); };
        document.addEventListener('mousedown', onDown);
        document.addEventListener('keydown', onKey);
        return () => {
            document.removeEventListener('mousedown', onDown);
            document.removeEventListener('keydown', onKey);
        };
    }, [state, close, anchorRef]);

    // Кнопка пункта живёт в разметке меню — открыто ли подменю, ей сообщаем сами.
    useEffect(() => {
        const button = anchorRef.current?.querySelector('button');
        if (button) button.setAttribute('aria-expanded', state === 'open' ? 'true' : 'false');
    }, [state, anchorRef]);

    if (!shown) return null;
    return (
        <div
            ref={panel}
            role="menu"
            aria-label={label}
            className={`origin-top bg-white/95 text-black backdrop-blur-sm rounded-md shadow-lg border border-gray-200
            w-56
            ${state === 'open' ? 'animate-dropdown' : 'animate-dropdown-reverse'}`}
            style={{ position: 'fixed', top: pos.top, left: pos.left, zIndex: 9999 }}
        >
            {items.map((item, index) => (
                <React.Fragment key={item.key}>
                    {index > 0 ? <div className="border-t border-gray-200" /> : null}
                    <button
                        type="button"
                        role="menuitem"
                        title={item.title || undefined}
                        onClick={(event) => {
                            onPick?.(event, item.key);
                            close();
                        }}
                        className={`w-full text-left px-4 py-2 hover:bg-gray-100 text-black ${current === item.key ? 'bg-gray-100 font-medium' : ''}`}
                    >
                        <FaIcon className={`${icon} mr-2`}></FaIcon> {item.label}
                    </button>
                </React.Fragment>
            ))}
        </div>
    );
});

export default SidebarVariantMenu;
