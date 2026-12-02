import React, { forwardRef, useCallback, useEffect, useImperativeHandle, useRef } from 'react';
import {
    LETTER_COLORS, RING_MIN_SPIN_MS, RING_SPEED, RING_SPIN_UP_MS, planStop, ringFront, spinDistance, stopPosition,
} from './santaModel';
import letterRed from './assets/envelope-red.webp';
import letterGreen from './assets/envelope-green.webp';
import letterBlue from './assets/envelope-blue.webp';
import letterPurple from './assets/envelope-purple.webp';
import letterOrange from './assets/envelope-orange.webp';
import letterPink from './assets/envelope-pink.webp';

/*
 * Хоровод конвертов без WebGL (старая видеокарта, удалённый рабочий стол):
 * те же разноцветные конверты картинками на CSS-кольце (rotateY), та же
 * раскрутка и торможение ровно на конверте (santaModel: spinDistance,
 * planStop). Кадры пишут прямо в стиль кольца — React на каждый кадр не
 * перерисовывается. Выбранный конверт крупнеет, остальные гаснут; дальше
 * карточка подопечного появляется сама.
 *
 * Управление через ref: spin(), stop() → Promise (когда встал), reveal() →
 * Promise (конверт вышел вперёд), reset().
 */

const IMAGES = {
    red: letterRed, green: letterGreen, blue: letterBlue,
    purple: letterPurple, orange: letterOrange, pink: letterPink,
};
const STEP_DEG = 360 / LETTER_COLORS.length;
// В покое покачивается вокруг конверта напротив — он всегда по центру.
const IDLE_SWAY = 0.16;
const IDLE_FULL_MS = 9000;

const RingFallback = forwardRef(function RingFallback({ reducedMotion = false }, ref) {
    const ringRef = useRef(null);
    const itemsRef = useRef([]);
    const motion = useRef({
        mode: 'idle', pos: 0, rest: 0, from: 0, startedAt: 0, bornAt: 0, plan: null, planStart: 0,
        pending: false, resolve: null, raf: 0,
    });

    const paint = useCallback(() => {
        const m = motion.current;
        if (ringRef.current) ringRef.current.style.transform = `translateZ(calc(var(--ring-r) * -1)) rotateY(${-m.pos * STEP_DEG}deg)`;
    }, []);

    const frame = useCallback((now) => {
        const m = motion.current;
        m.raf = 0;
        if (m.mode === 'idle') {
            const t = (now - m.bornAt) / 1000;
            m.pos = now - m.bornAt < IDLE_FULL_MS ? m.rest + Math.sin(t * 1.15) * IDLE_SWAY * Math.min(1, t * 1.5) : m.rest;
        } else if (m.mode === 'spinning') {
            const elapsed = now - m.startedAt;
            m.pos = m.from + spinDistance(elapsed);
            if (m.pending && elapsed >= RING_MIN_SPIN_MS) {
                const speed = RING_SPEED * Math.min(1, elapsed / RING_SPIN_UP_MS);
                m.plan = planStop({ position: m.pos, speed });
                m.pending = false;
                m.mode = 'stopping';
                m.planStart = now;
            }
        } else if (m.mode === 'stopping') {
            const elapsed = now - m.planStart;
            m.pos = stopPosition(m.plan, elapsed);
            if (elapsed >= m.plan.durationMs) {
                m.pos = m.plan.index;
                m.mode = 'stopped';
                const done = m.resolve;
                m.resolve = null;
                done?.();
            }
        }
        paint();
        const moving = m.mode === 'spinning' || m.mode === 'stopping' || (m.mode === 'idle' && now - m.bornAt < IDLE_FULL_MS);
        if (moving && !reducedMotion) m.raf = requestAnimationFrame(frame);
    }, [paint, reducedMotion]);

    const run = useCallback(() => {
        const m = motion.current;
        if (!m.raf) m.raf = requestAnimationFrame(frame);
    }, [frame]);

    useImperativeHandle(ref, () => ({
        spin() {
            const m = motion.current;
            if (reducedMotion) return;
            m.mode = 'spinning';
            m.from = m.pos;
            m.startedAt = performance.now();
            m.pending = false;
            run();
        },
        stop() {
            const m = motion.current;
            return new Promise((resolve) => {
                if (reducedMotion || m.mode !== 'spinning') {
                    m.pos = Math.round(m.pos);
                    m.mode = 'stopped';
                    paint();
                    resolve();
                    return;
                }
                m.pending = true;
                m.resolve = resolve;
                run();
            });
        },
        reveal() {
            const front = ringFront(motion.current.pos);
            itemsRef.current.forEach((el, index) => {
                if (el) el.dataset.state = index === front ? 'chosen' : 'away';
            });
            return new Promise((resolve) => { setTimeout(resolve, reducedMotion ? 0 : 620); });
        },
        reset() {
            const m = motion.current;
            if (m.raf) cancelAnimationFrame(m.raf);
            m.raf = 0;
            m.mode = 'idle';
            m.pos = Math.round(m.pos);
            m.rest = m.pos;
            m.bornAt = performance.now();
            const done = m.resolve;
            m.resolve = null;
            done?.();
            itemsRef.current.forEach((el) => { if (el) el.dataset.state = ''; });
            paint();
            run();
        },
    }), [paint, reducedMotion, run]);

    useEffect(() => {
        const m = motion.current;
        m.bornAt = performance.now();
        paint();
        if (!reducedMotion) run();
        return () => {
            if (m.raf) cancelAnimationFrame(m.raf);
            m.raf = 0;
        };
    }, [paint, reducedMotion, run]);

    return (
        <div className="santa-ring-fallback" aria-hidden="true">
            <div ref={ringRef} className="santa-ring-fallback-spin">
                {LETTER_COLORS.map((color, index) => (
                    <img key={color.key} ref={(el) => { itemsRef.current[index] = el; }} src={IMAGES[color.key]} alt=""
                         draggable="false" className="santa-ring-fallback-item"
                         style={{ transform: `rotateY(${index * STEP_DEG}deg) translateZ(var(--ring-r))` }} />
                ))}
            </div>
        </div>
    );
});

export default RingFallback;
