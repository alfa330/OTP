import React, { useEffect, useMemo, useRef, useState } from 'react';
import { almatyMoment, clockOffset, countdownParts, plural } from './santaModel';

/*
 * Обратный отсчёт до дня игры (владелец 02.12.2026: «у тех кто всё заполнил
 * красивый обратный отсчёт»; «после выбора подопечного можно отобразить отсчёт
 * до дня дарения подарков»).
 *
 * Четыре плитки — дни, часы, минуты, секунды; цифра, которая сменилась,
 * перелистывается (santa-flip). Идёт по часам СЕРВЕРА (serverNow из экрана):
 * у человека часы могут спешить, а ноль на плитках должен совпасть с тем, что
 * сервер уже открыл жеребьёвку. Дошёл до нуля — onDone (экран перечитывается).
 * При «уменьшить движение» цифры меняются без перелистывания (CSS).
 */

const pad2 = (n) => String(n).padStart(2, '0');

function Tile({ value, label }) {
    return (
        <div className="santa-tick">
            <div className="santa-tick-face">
                {/* key — по значению: новая цифра монтируется заново и проигрывает переворот. */}
                <span key={value} className="santa-tick-digits">{value}</span>
            </div>
            <div className="santa-tick-label">{label}</div>
        </div>
    );
}

export default function SantaCountdown({ day, time = null, serverNow, title, caption = null, onDone }) {
    const offset = useMemo(() => clockOffset(serverNow), [serverNow]);
    // До дня и точного времени (08.12.2026); время не задано — до полуночи дня.
    const target = useMemo(() => almatyMoment(day, time), [day, time]);
    const [now, setNow] = useState(() => Date.now() + offset);
    const doneRef = useRef(false);

    useEffect(() => {
        setNow(Date.now() + offset);
        const timer = window.setInterval(() => setNow(Date.now() + offset), 1000);
        return () => window.clearInterval(timer);
    }, [offset]);

    const parts = countdownParts(target, now);
    useEffect(() => {
        if (parts.done && !doneRef.current) {
            doneRef.current = true;
            onDone?.();
        }
        if (!parts.done) doneRef.current = false;
    }, [parts.done, onDone]);

    return (
        <div className="santa-countdown" role="timer" aria-live="off"
             aria-label={`${title}: ${parts.days} ${plural(parts.days, 'день', 'дня', 'дней')}, ${parts.hours} ч, ${parts.minutes} мин`}>
            {title && <div className="santa-countdown-title">{title}</div>}
            <div className="santa-countdown-row">
                <Tile value={parts.days} label={plural(parts.days, 'день', 'дня', 'дней')} />
                <Tile value={pad2(parts.hours)} label={plural(parts.hours, 'час', 'часа', 'часов')} />
                <Tile value={pad2(parts.minutes)} label={plural(parts.minutes, 'минута', 'минуты', 'минут')} />
                <Tile value={pad2(parts.seconds)} label={plural(parts.seconds, 'секунда', 'секунды', 'секунд')} />
            </div>
            {caption && <div className="santa-countdown-caption">{caption}</div>}
        </div>
    );
}
