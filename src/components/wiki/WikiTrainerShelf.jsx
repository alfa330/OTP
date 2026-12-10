import React, { Suspense, useLayoutEffect, useRef, useState } from 'react';
import { Loader2 } from 'lucide-react';

import lazyWithRetry from '../../utils/lazyWithRetry';
import { TRAINERS } from './trainers/registry';
import TrainerLaunchCard from './trainers/TrainerLaunchCard';
import { SHELF_GAP, shelfCardWidth, shelfLayout } from './trainers/shelfLayout';

const TrainerModal = lazyWithRetry(() => import('./trainers/TrainerPlayer'));

/* Вики стажёра — одни тренажёры: описание и запуск (владелец 10.12.2026: «в вики
 * заходят, а там только тренажёры, описание и запуск»).
 *
 * Статей, разделов, поиска, избранного здесь нет: тренажёры живут в коде
 * (registry.js), и витрина берёт их оттуда, а не из статей. Сервер стажёру в вики
 * открывает только /ping, /me и запись прохождений (wiki/access.py:
 * TRAINERS_ONLY_ROUTES) — ни одна дверь ниже другой не нужна.
 *
 * Попытки пишутся так же, как из вкладки «Тренажёры» у редактора (source
 * 'catalog'): статистика тренажёра увидит и стажёров. */
export default function WikiTrainerShelf({ base, headers }) {
    const boxRef = useRef(null);
    const [width, setWidth] = useState(0);
    const [open, setOpen] = useState(null);

    /* Ширину меряем до первой отрисовки (useLayoutEffect): иначе первый кадр
       встал бы одной колонкой и тут же перестроился. */
    useLayoutEffect(() => {
        const node = boxRef.current;
        if (!node) return undefined;
        const measure = () => setWidth(node.clientWidth);
        measure();
        if (typeof ResizeObserver === 'undefined') return undefined;
        const observer = new ResizeObserver(measure);
        observer.observe(node);
        return () => observer.disconnect();
    }, []);

    const { columns, rows } = shelfLayout(TRAINERS.length, width);
    const cardWidth = shelfCardWidth(columns);
    let next = 0;

    return (
        <div ref={boxRef} className="flex flex-col" style={{ gap: SHELF_GAP }}>
            {width > 0 && rows.map((size, rowIndex) => {
                const items = TRAINERS.slice(next, next + size);
                next += size;
                return (
                    <div key={rowIndex} className="flex justify-center" style={{ gap: SHELF_GAP }}>
                        {items.map((scenario) => (
                            <div key={scenario.key} className="flex min-w-0" style={{ width: cardWidth }}>
                                <TrainerLaunchCard scenario={scenario} onOpen={setOpen} className="w-full" />
                            </div>
                        ))}
                    </div>
                );
            })}

            {open && (
                <Suspense fallback={(
                    <div className="fixed inset-0 z-[95] flex items-center justify-center gap-2
                                    bg-slate-900/40 text-white backdrop-blur-md">
                        <Loader2 size={18} className="animate-spin" />
                        <span className="text-[13px]">Готовим тренажёр…</span>
                    </div>
                )}>
                    <TrainerModal
                        scenario={open}
                        onClose={() => setOpen(null)}
                        record={{ base, headers, articleId: null, source: 'catalog' }}
                    />
                </Suspense>
            )}
        </div>
    );
}
