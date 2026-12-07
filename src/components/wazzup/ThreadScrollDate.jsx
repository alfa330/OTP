import React, { useEffect, useState } from 'react';
import { firstVisibleMessage } from './threadPresentation';

/* Плашка даты над лентой, пока её прокручивают, — как в мессенджерах: «Архивные чаты»
 * (WazzupChatsView.jsx) и «Чаты Syntony» (syntony/SyntonyThread.jsx).
 *
 * Своё состояние: прокрутка не перерисовывает ни ленту, ни поле ввода. Строки ленты
 * несут data-message-date (ISO), box — прокручиваемый блок ленты, первый ребёнок
 * которого — колонка со строками. */

const fmtDay = (iso) => {
    if (!iso) return '';
    return new Date(iso).toLocaleDateString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' });
};

export default function ThreadScrollDate({ box, chatKey }) {
    const [date, setDate] = useState('');
    const [visible, setVisible] = useState(false);
    useEffect(() => {
        const element = box.current;
        if (!element) return undefined;
        let nodes = null;
        const observer = new MutationObserver(() => { nodes = null; });
        observer.observe(element.firstElementChild || element, { childList: true });
        let frame = null;
        let hide = setTimeout(() => setVisible(false), 900);
        const scrolled = () => {
            clearTimeout(hide);
            hide = setTimeout(() => setVisible(false), 900);
            if (frame !== null) return;
            frame = requestAnimationFrame(() => {
                frame = null;
                if (!nodes) nodes = [...element.querySelectorAll('[data-message-date]')];
                const row = firstVisibleMessage(nodes, element.getBoundingClientRect().top + 8);
                const value = row?.dataset.messageDate;
                if (!value) return;
                setDate(fmtDay(value));
                setVisible(true);
            });
        };
        element.addEventListener('scroll', scrolled, { passive: true });
        return () => {
            element.removeEventListener('scroll', scrolled);
            observer.disconnect();
            if (frame !== null) cancelAnimationFrame(frame);
            clearTimeout(hide);
        };
    }, [box, chatKey]);
    useEffect(() => { setVisible(false); setDate(''); }, [chatKey]);
    return <div aria-hidden="true"
        className={`pointer-events-none absolute inset-x-0 top-3 z-10 flex justify-center transition-opacity duration-200 motion-reduce:transition-none ${visible ? 'opacity-100' : 'opacity-0'}`}>
        {date && <span className="wz-day-pill rounded-full bg-white/95 px-3 py-1 text-[12px] font-medium text-slate-600 shadow-sm ring-1 ring-slate-200/80 backdrop-blur-sm">{date}</span>}
    </div>;
}
