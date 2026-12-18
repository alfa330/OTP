/* Плавные переходы карточки звонка, как в iOS (владелец, 18.12.2026: «сделай его анимации более плавными»).
 *
 * PushView — смена уровня, как переход между экранами iOS: вглубь новый уровень въезжает справа поверх
 * прежнего, а прежний уходит влево с затемнением; назад — наоборот. Высота блока при этом меняется
 * плавно, а не скачком (скачок высоты владелец называет «пролагом»). direction 0 — простая смена
 * без сдвига (поиск ↔ обзор).
 *
 * AutoHeight — плавная высота блока, у которого меняется содержимое: появилась плашка причины,
 * появился блок запроса. Режет он только на время анимации и только снизу: рамка и тень карточек
 * внутри не мигают, а всплывающие списки (CustomSelect, даты, «i») рисуются в портале.
 *
 * Высота обоих блоков закреплена числом и меняется только анимацией (usePinnedHeight), а то, что
 * выросло внутри, обрезано по краю блока (overflow: clip). Иначе браузер успевает учесть новую высоту
 * до начала анимации и «подправляет» прокрутку карточки — страница прыгает (замер кадров 18.12:
 * +43 px за один кадр при выборе причины внизу карточки).
 *
 * useAppear — мягкое появление элемента (плашка выбранной причины), без сдвига соседей.
 *
 * Кривая и длительность — как у переходов iOS; при «Уменьшить движение» в системе — без анимации.
 */
import React, { useLayoutEffect, useRef, useState } from 'react';

export const IOS_EASE = 'cubic-bezier(0.32, 0.72, 0, 1)';
export const IOS_DURATION = 380;

const reducedMotion = () => Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);
const EDGE_SHADOW = '-10px 0 18px -14px rgba(15, 23, 42, 0.28)';
// Срез на время анимации высоты: снизу — ровно по высоте блока (запас 8 px не выглядывает), с боков
// и сверху — с запасом под рамку и тень.
const HEIGHT_CLIP = 'inset(-6px -16px 0 -16px)';

/* Высота box закреплена (style.height) и следует за высотой content только анимацией. ResizeObserver
   срабатывает до отрисовки кадра, поэтому кадра с новой высотой без анимации не бывает. Ширина
   сменилась (окно тянут, появилась полоса прокрутки) — высота встаёт сразу. Внутри уже едет высота
   вложенного блока (уровни внутри «поиск ↔ обзор») — внешний следует за ним кадр в кадр, а не
   догоняет своей анимацией. */
function usePinnedHeight(boxRef, contentRef, { clip = false } = {}) {
    useLayoutEffect(() => {
        const box = boxRef.current;
        const content = contentRef.current;
        if (!box || !content || typeof ResizeObserver === 'undefined') return undefined;
        const size = () => content.getBoundingClientRect();
        let width = size().width;
        let run = null;
        const settle = () => {
            if (clip) box.style.clipPath = '';
            delete box.dataset.heightMoving;
        };
        box.style.height = `${size().height}px`;
        const observer = new ResizeObserver(() => {
            const next = size();
            const to = next.height;
            // Откуда ехать — от того, что видно сейчас: закреплённая высота или середина идущей анимации.
            const from = box.getBoundingClientRect().height;
            const sameWidth = Math.abs(next.width - width) < 1;
            width = next.width;
            box.style.height = `${to}px`;
            const moving = run;
            run = null;
            moving?.cancel();
            if (Math.abs(from - to) < 0.5 || !sameWidth || reducedMotion() || !box.animate
                || content.querySelector('[data-height-moving]')) { settle(); return; }
            if (clip) box.style.clipPath = HEIGHT_CLIP;
            box.dataset.heightMoving = '1';
            const mine = box.animate([{ height: `${from}px` }, { height: `${to}px` }], { duration: IOS_DURATION, easing: IOS_EASE });
            mine.onfinish = () => { if (run === mine) { run = null; settle(); } };
            run = mine;
        });
        observer.observe(content);
        return () => {
            observer.disconnect();
            run?.cancel();
            box.style.height = '';
            settle();
        };
    }, [boxRef, contentRef, clip]);
}

export function PushView({ viewKey, direction = 1, children, className = '' }) {
    const box = useRef(null);
    const current = useRef(null);
    const old = useRef(null);
    const shownKey = useRef(viewKey);
    const lastNode = useRef(children);
    const [leaving, setLeaving] = useState(null);
    usePinnedHeight(box, current);

    // Ключ сменился: уходящий слой — последняя отрисовка прежнего уровня.
    useLayoutEffect(() => {
        if (shownKey.current !== viewKey) {
            shownKey.current = viewKey;
            if (!reducedMotion() && box.current?.animate) {
                setLeaving({ node: lastNode.current, direction, id: `${viewKey}:${Date.now()}` });
            }
        }
        lastNode.current = children;
    });

    useLayoutEffect(() => {
        if (!leaving || !current.current || !old.current) return undefined;
        const options = { duration: IOS_DURATION, easing: IOS_EASE };
        const forward = leaving.direction > 0;
        const runs = [];
        if (leaving.direction === 0) {
            runs.push(current.current.animate([{ opacity: 0 }, { opacity: 1 }], options));
            runs.push(old.current.animate([{ opacity: 1 }, { opacity: 0 }], { ...options, fill: 'forwards' }));
        } else {
            runs.push(current.current.animate(forward
                ? [{ transform: 'translateX(100%)', boxShadow: EDGE_SHADOW }, { transform: 'translateX(0)', boxShadow: EDGE_SHADOW }]
                : [{ transform: 'translateX(-28%)', opacity: 0.55 }, { transform: 'translateX(0)', opacity: 1 }], options));
            runs.push(old.current.animate(forward
                ? [{ transform: 'translateX(0)', opacity: 1 }, { transform: 'translateX(-28%)', opacity: 0.55 }]
                : [{ transform: 'translateX(0)', boxShadow: EDGE_SHADOW }, { transform: 'translateX(100%)', boxShadow: EDGE_SHADOW }],
            { ...options, fill: 'forwards' }));
        }
        runs[runs.length - 1].onfinish = () => setLeaving((now) => (now?.id === leaving.id ? null : now));
        // Нажали ещё раз посреди перехода — прежний обрывается, следующий начинается сразу.
        return () => runs.forEach((run) => run.cancel());
    }, [leaving]);

    const forward = leaving ? leaving.direction > 0 : true;
    return (
        <div ref={box} className={`relative overflow-hidden ${className}`} style={{ overflowAnchor: 'none' }}>
            <div ref={current} className="relative flow-root bg-white" style={{ zIndex: forward ? 2 : 1 }}>{children}</div>
            {leaving && (
                <div ref={old} aria-hidden="true" className="pointer-events-none absolute inset-x-0 top-0 bg-white"
                     style={{ zIndex: forward ? 1 : 2 }}>
                    {leaving.node}
                </div>
            )}
        </div>
    );
}

// Обрезка по краю с запасом 8 px под рамку и тень карточек внутри; якорем прокрутки блок не бывает.
const AUTO_HEIGHT_STYLE = { overflow: 'clip', overflowClipMargin: '8px', overflowAnchor: 'none' };

export function AutoHeight({ children, className = '' }) {
    const outer = useRef(null);
    const inner = useRef(null);
    usePinnedHeight(outer, inner, { clip: true });
    return (
        <div ref={outer} className={className} style={AUTO_HEIGHT_STYLE}>
            <div ref={inner} className="flow-root">{children}</div>
        </div>
    );
}

/** Ref для элемента, который должен появиться мягко: проявляется и чуть подрастает, соседей не двигает. */
export function useAppear() {
    const ref = useRef(null);
    useLayoutEffect(() => {
        const node = ref.current;
        if (!node?.animate || reducedMotion()) return;
        node.animate([{ opacity: 0, transform: 'scale(0.94)' }, { opacity: 1, transform: 'scale(1)' }],
            { duration: 260, easing: IOS_EASE });
    }, []);
    return ref;
}
