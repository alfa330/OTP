import React, { useEffect, useRef, useState } from 'react';
import { isAnimated, reactionImage } from './reactionCatalog';
import { playOnce, prefersReducedMotion } from './reactionMotion';
import './reactions.css';

/*
 * Реакция картинкой: в покое — SVG (лёгкая, их на доске десятки), по сигналу
 * play — её анимация один раз поверх картинки, как у Telegram при наведении и
 * открытии панели. play — счётчик: каждое новое значение проигрывает заново.
 *
 * Картинку под анимацией прячем только после первого кадра анимации: пока
 * плеер и файл грузятся, реакция стоит картинкой, а не пустым местом.
 * У реакций без своей анимации (🎄, 🎅, …) — покачивание (reactions.css).
 */
export default function ReactionEmoji({ code, size = 24, play = 0, lazy = false, className = '' }) {
    const stageRef = useRef(null);
    const [playing, setPlaying] = useState(false);
    const [jiggle, setJiggle] = useState(0);

    useEffect(() => {
        if (!play || prefersReducedMotion()) return undefined;
        if (!isAnimated(code)) {
            setJiggle(play);
            return undefined;
        }
        const stop = playOnce(stageRef.current, code, {
            onStart: () => setPlaying(true),
            onEnd: () => setPlaying(false),
        });
        return () => {
            stop();
            setPlaying(false);
        };
    }, [code, play]);

    return (
        <span
            data-reaction-icon=""
            aria-hidden="true"
            className={`relative inline-block shrink-0 ${className}`}
            style={{ width: size, height: size }}
        >
            <img
                key={jiggle}
                src={reactionImage(code)}
                alt=""
                width={size}
                height={size}
                loading={lazy ? 'lazy' : undefined}
                decoding="async"
                draggable={false}
                // Картинка не ловит касания: долгое нажатие на телефоне — жест кнопки
                // реакции, а не «Сохранить изображение».
                className={`pointer-events-none block h-full w-full select-none [-webkit-touch-callout:none] ${jiggle ? 'rx-jiggle' : ''}`}
                style={playing ? { visibility: 'hidden' } : undefined}
            />
            <span ref={stageRef} className="pointer-events-none absolute inset-0" />
        </span>
    );
}
