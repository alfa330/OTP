import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Eraser, Feather, Gift, Lock, Undo2, X } from 'lucide-react';
import { prefersReducedMotion } from '../ui/ios';
import { holdPageScroll } from '../../utils/pageScrollLock';
import {
    SIGNATURE_HEIGHT, SIGNATURE_WIDTH, formatDay, formatMoney, formatWhen, normalizeStrokes, signatureFits, signatureReady,
} from './santaModel';
import fawnImage from './assets/fawn.webp';
import fawnBlinkImage from './assets/fawn-blink.webp';

/*
 * Условия участия (владелец 02.12.2026): «перед отправкой письма красивым
 * образом выходил оленёнок с письмом — Вы принимаете условие о том, что будете
 * участвовать и при участии соблюдёте правила… Внизу отсчёт от 5 секунд и
 * кнопка „Принять условия“. И курсором можно подписать соглашение пёрышком и
 * нажать принять, Ctrl+Z должно быть тоже».
 *
 * Оленёнок выезжает снизу и держит письмо копытцами за верхний край; письмо
 * разворачивается. Правило 1 — крупно и красным. Подпись — пёрышком прямо на
 * письме (мышь, палец, стилус); Ctrl+Z / ⌘Z отменяет последний штрих (по коду
 * клавиши — и в русской раскладке). Кнопка «Принять условия» оживает через пять
 * секунд — чтобы условия прочли; без подписи нажатие подсвечивает поле подписи
 * красным, а не молчит серой кнопкой.
 *
 * Слой — в портале на body: внутри раздела fixed встал бы относительно его корня
 * (container query даёт корню свой блок), а не окна.
 *
 * mode='view' — уже подписанное соглашение: та же бумага с подписью человека.
 * Супер-админ открывает так условия любого сотрудника отдела (контроль игры,
 * 03.12.2026) — тогда в письме ещё имя подписавшего и его пожелание.
 *
 * Сумма подарка (giftLimit) — во втором ряду главного правила, рядом с днём
 * подарков: «принесите подарок вовремя» и «не дороже суммы» — одно правило.
 */

const READ_SECONDS = 5;
const RISE_MS = 820;
const IS_MAC = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/i.test(navigator.platform || navigator.userAgent || '');
// Палец, а не мышь (телефон, планшет): клавиш Ctrl+Z нет — и в подсказке их нет.
const COARSE = typeof window !== 'undefined' && Boolean(window.matchMedia?.('(pointer: coarse)').matches);
const INK = '#1d2b6b';

/* Штрих гладкой кривой: через середины соседних точек (квадратичные Безье). */
function strokePath(ctx, points) {
    if (points.length === 1) {
        const [x, y] = points[0];
        ctx.beginPath();
        ctx.arc(x, y, ctx.lineWidth / 2, 0, Math.PI * 2);
        ctx.fillStyle = INK;
        ctx.fill();
        return;
    }
    ctx.beginPath();
    ctx.moveTo(points[0][0], points[0][1]);
    for (let i = 1; i < points.length - 1; i += 1) {
        const midX = (points[i][0] + points[i + 1][0]) / 2;
        const midY = (points[i][1] + points[i + 1][1]) / 2;
        ctx.quadraticCurveTo(points[i][0], points[i][1], midX, midY);
    }
    const last = points[points.length - 1];
    ctx.lineTo(last[0], last[1]);
    ctx.stroke();
}

/* Поле подписи. Точки хранятся долями поля (0…1): поле меняет размер (поворот
   телефона, окно) — подпись не съезжает. */
function SignaturePad({ strokes, onStrokesChange, readOnly, invalid }) {
    const canvasRef = useRef(null);
    const sizeRef = useRef({ w: 0, h: 0 });
    const liveRef = useRef(null);
    const frameRef = useRef(0);

    const paint = useCallback(() => {
        const canvas = canvasRef.current;
        if (!canvas) return;
        const { w, h } = sizeRef.current;
        if (!w || !h) return;
        const dpr = window.devicePixelRatio || 1;
        const ctx = canvas.getContext('2d');
        ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
        ctx.clearRect(0, 0, w, h);
        ctx.lineCap = 'round';
        ctx.lineJoin = 'round';
        ctx.strokeStyle = INK;
        ctx.lineWidth = Math.max(2, Math.min(3.2, w / 220));
        const all = liveRef.current ? [...strokes, liveRef.current] : strokes;
        for (const stroke of all) strokePath(ctx, stroke.map(([x, y]) => [x * w, y * h]));
    }, [strokes]);

    useLayoutEffect(() => {
        const canvas = canvasRef.current;
        if (!canvas) return undefined;
        const fit = () => {
            const rect = canvas.getBoundingClientRect();
            const dpr = window.devicePixelRatio || 1;
            sizeRef.current = { w: rect.width, h: rect.height };
            canvas.width = Math.round(rect.width * dpr);
            canvas.height = Math.round(rect.height * dpr);
            paint();
        };
        fit();
        if (typeof ResizeObserver === 'undefined') return undefined;
        const observer = new ResizeObserver(fit);
        observer.observe(canvas);
        return () => observer.disconnect();
    }, [paint]);

    useEffect(() => { paint(); }, [paint]);
    useEffect(() => () => window.cancelAnimationFrame(frameRef.current), []);

    const pointOf = (event) => {
        const rect = canvasRef.current.getBoundingClientRect();
        return [
            Math.min(Math.max((event.clientX - rect.left) / rect.width, 0), 1),
            Math.min(Math.max((event.clientY - rect.top) / rect.height, 0), 1),
        ];
    };

    const schedulePaint = () => {
        window.cancelAnimationFrame(frameRef.current);
        frameRef.current = window.requestAnimationFrame(paint);
    };

    const onPointerDown = (event) => {
        if (readOnly || event.button > 0) return;
        event.preventDefault();
        canvasRef.current.setPointerCapture?.(event.pointerId);
        liveRef.current = [pointOf(event)];
        schedulePaint();
    };
    const onPointerMove = (event) => {
        const live = liveRef.current;
        if (!live) return;
        const { w, h } = sizeRef.current;
        const events = event.nativeEvent.getCoalescedEvents?.() || [event];
        for (const item of events) {
            const point = pointOf(item);
            const last = live[live.length - 1];
            // Ближе полутора пикселей — та же точка: подпись не разбухает тысячами точек.
            if (Math.hypot((point[0] - last[0]) * w, (point[1] - last[1]) * h) >= 1.5) live.push(point);
        }
        schedulePaint();
    };
    const finish = () => {
        const live = liveRef.current;
        liveRef.current = null;
        if (live) onStrokesChange([...strokes, live]);
    };

    return (
        <canvas ref={canvasRef}
                className={`santa-sign-canvas ${readOnly ? 'is-readonly' : ''} ${invalid ? 'is-invalid' : ''}`}
                aria-label={readOnly ? 'Ваша подпись' : 'Поле подписи: распишитесь пёрышком'}
                onPointerDown={onPointerDown} onPointerMove={onPointerMove}
                onPointerUp={finish} onPointerCancel={finish} />
    );
}

/* «Подарки дарим 25 декабря в 17:30 · сумма до 10 000 ₸» — что известно из сроков. */
function giftTerms(giftDay, giftLimit, giftTime = null) {
    const parts = [];
    if (giftDay) parts.push(`подарки дарим ${formatWhen(giftDay, giftTime)}`);
    if (giftLimit) parts.push(`сумма до ${formatMoney(giftLimit)}`);
    const text = parts.join(' · ');
    return text ? text.charAt(0).toUpperCase() + text.slice(1) : '';
}

/* «Подписано 2 декабря 2026» — или «Иванова Анна · подписано 2 декабря 2026». */
function signedLine(signerName, acceptedAt) {
    const when = acceptedAt ? `подписано ${formatDay(String(acceptedAt).slice(0, 10), { withYear: true })}` : 'подписано';
    return signerName ? `${signerName} · ${when}` : when.charAt(0).toUpperCase() + when.slice(1);
}

export default function SantaAgreement({
    open, mode = 'sign', giftDay = null, giftTime = null, deadline = null, deadlineTime = null, giftLimit = null, acceptedAt = null,
    savedSignature = null,
    signerName = '', signerWish = '', busy = false, onAccept, onClose,
}) {
    const readOnly = mode === 'view';
    const reduced = useMemo(() => prefersReducedMotion(), []);
    const [strokes, setStrokes] = useState([]);
    const [left, setLeft] = useState(READ_SECONDS);
    const [signError, setSignError] = useState('');
    const [blink, setBlink] = useState(false);
    const dialogRef = useRef(null);
    const signRef = useRef(null);

    // Сохранённая подпись (поле сервера 1000×300) → доли поля.
    const shownStrokes = useMemo(() => {
        if (!readOnly) return strokes;
        return (savedSignature || []).map((stroke) => stroke.map(([x, y]) => [x / SIGNATURE_WIDTH, y / SIGNATURE_HEIGHT]));
    }, [readOnly, strokes, savedSignature]);

    useEffect(() => holdPageScroll(open), [open]);

    // Каждое открытие — чистый лист и полные пять секунд, начиная с конца выезда.
    useEffect(() => {
        if (!open) return undefined;
        setStrokes([]);
        setSignError('');
        if (readOnly) {
            setLeft(0);
            return undefined;
        }
        setLeft(READ_SECONDS);
        let tick = 0;
        const start = window.setTimeout(() => {
            tick = window.setInterval(() => {
                setLeft((value) => {
                    if (value <= 1) {
                        window.clearInterval(tick);
                        return 0;
                    }
                    return value - 1;
                });
            }, 1000);
        }, reduced ? 0 : RISE_MS);
        dialogRef.current?.focus({ preventScroll: true });
        return () => {
            window.clearTimeout(start);
            window.clearInterval(tick);
        };
    }, [open, readOnly, reduced]);

    // Оленёнок моргает.
    useEffect(() => {
        if (!open || reduced) return undefined;
        let off = 0;
        const timer = window.setInterval(() => {
            setBlink(true);
            off = window.setTimeout(() => setBlink(false), 150);
        }, 3600);
        return () => {
            window.clearInterval(timer);
            window.clearTimeout(off);
        };
    }, [open, reduced]);

    const undo = useCallback(() => {
        setStrokes((prev) => prev.slice(0, -1));
        setSignError('');
    }, []);
    const clear = () => {
        setStrokes([]);
        setSignError('');
    };

    useEffect(() => {
        if (!open) return undefined;
        const onKey = (event) => {
            if (event.key === 'Escape' && !busy) {
                event.preventDefault();
                onClose?.();
                return;
            }
            // По коду клавиши: в русской раскладке event.key — «я», а не «z».
            if (!readOnly && (event.ctrlKey || event.metaKey) && !event.shiftKey && !event.altKey
                && (event.code === 'KeyZ' || event.key === 'z' || event.key === 'Z')) {
                event.preventDefault();
                undo();
            }
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [open, readOnly, busy, onClose, undo]);

    // Чего не хватает — красным у поля, и поле подписи — в кадр письма.
    const showSignError = (text) => {
        setSignError(text);
        window.requestAnimationFrame(() => signRef.current?.scrollIntoView({
            block: 'nearest', behavior: reduced ? 'auto' : 'smooth',
        }));
    };

    const accept = () => {
        if (left > 0 || busy) return;
        // Точки — доли поля: поле «1×1» переводит их в поле сервера 1000×300.
        const signature = normalizeStrokes(strokes, 1, 1);
        if (!signatureReady(signature)) {
            showSignError(strokes.length ? 'Это точка, а не подпись — распишитесь пёрышком' : 'Распишитесь пёрышком — без подписи условия не принять');
            return;
        }
        if (!signatureFits(signature)) {
            showSignError('Подпись слишком сложная — сотрите и распишитесь проще');
            return;
        }
        onAccept?.(signature);
    };

    if (!open) return null;

    return createPortal(
        <div className={`santa-agree ${reduced ? 'is-reduced' : ''}`} role="dialog" aria-modal="true"
             aria-labelledby="santa-agree-title" ref={dialogRef} tabIndex={-1}>
            <div className="santa-agree-backdrop" onClick={() => { if (!busy) onClose?.(); }} />
            <div className="santa-agree-stage">
                <div className="santa-agree-fawn" aria-hidden="true">
                    <img src={fawnImage} alt="" className="santa-agree-fawn-img" draggable="false" />
                    <img src={fawnBlinkImage} alt="" draggable="false"
                         className={`santa-agree-fawn-img santa-agree-fawn-blink ${blink ? 'is-on' : ''}`} />
                </div>
                <div className="santa-agree-letter">
                    <div className="santa-agree-stripe" aria-hidden="true" />
                    <button type="button" className="santa-agree-close" aria-label="Закрыть" onClick={onClose} disabled={busy}>
                        <X size={18} strokeWidth={2.4} />
                    </button>
                    <div className="santa-agree-body">
                        <div className="santa-agree-kicker">Условия участия</div>
                        <h2 id="santa-agree-title" className="santa-agree-title">Соглашение Тайного Санты</h2>
                        <p className="santa-agree-lead">
                            Вы принимаете условие о том, что будете участвовать и при участии соблюдёте правила:
                        </p>
                        <ol className="santa-agree-rules">
                            <li className="santa-agree-rule santa-agree-rule-main">
                                <span className="santa-agree-num">1</span>
                                <span>
                                    <span className="santa-agree-rule-title">Не обижайте подопечного и принесите подарок вовремя</span>
                                    {giftTerms(giftDay, giftLimit, giftTime) && <span className="santa-agree-rule-sub">{giftTerms(giftDay, giftLimit, giftTime)}</span>}
                                </span>
                            </li>
                            <li className="santa-agree-rule">
                                <span className="santa-agree-num">2</span>
                                <span>Проведите Новый год от души</span>
                            </li>
                            <li className="santa-agree-rule">
                                <span className="santa-agree-num">3</span>
                                <span>Храните тайну Санты до самого праздника</span>
                            </li>
                        </ol>
                        <p className="santa-agree-note">
                            <Lock size={15} strokeWidth={2.4} aria-hidden="true" />
                            <span>
                                Пожелание отправляется вместе с подписью — <b>изменить его потом нельзя</b>.
                                {deadline && ` Принять условия и написать пожелание можно до ${deadlineTime ? formatWhen(deadline, deadlineTime) : `${formatDay(deadline)} включительно`}.`}
                            </span>
                        </p>

                        {readOnly && signerWish && (
                            <p className="santa-agree-wish">
                                <Gift size={15} strokeWidth={2.3} aria-hidden="true" />
                                <span><b>Пожелание:</b> {signerWish}</span>
                            </p>
                        )}

                        <div className="santa-agree-sign" ref={signRef}>
                            <div className="santa-agree-sign-head">
                                <span className="santa-agree-sign-label"><Feather size={15} strokeWidth={2.2} aria-hidden="true" /> Подпись</span>
                                {readOnly ? (
                                    <span className="santa-agree-sign-hint">
                                        {signedLine(signerName, acceptedAt)}
                                    </span>
                                ) : (
                                    <span className="santa-agree-sign-hint">
                                        {COARSE ? 'распишитесь пальцем' : `распишитесь пёрышком · ${IS_MAC ? '⌘Z' : 'Ctrl+Z'} — отменить штрих`}
                                    </span>
                                )}
                            </div>
                            <div className="santa-agree-sign-field">
                                <SignaturePad strokes={shownStrokes} readOnly={readOnly} invalid={Boolean(signError)}
                                              onStrokesChange={(next) => { setStrokes(next); setSignError(''); }} />
                                <div className="santa-agree-sign-line" aria-hidden="true" />
                            </div>
                            {!readOnly && (
                                <div className="santa-agree-sign-tools">
                                    <button type="button" className="santa-agree-tool" onClick={undo} disabled={!strokes.length || busy}>
                                        <Undo2 size={14} strokeWidth={2.4} aria-hidden="true" /> Отменить
                                    </button>
                                    <button type="button" className="santa-agree-tool" onClick={clear} disabled={!strokes.length || busy}>
                                        <Eraser size={14} strokeWidth={2.4} aria-hidden="true" /> Стереть
                                    </button>
                                </div>
                            )}
                            {signError && <div className="santa-agree-sign-error" role="alert">{signError}</div>}
                        </div>
                    </div>
                    <div className="santa-agree-footer">
                        {readOnly ? (
                            <button type="button" className="santa-btn" onClick={onClose}>Закрыть</button>
                        ) : (
                            <>
                                <button type="button" className="santa-btn-secondary" onClick={onClose} disabled={busy}>Не сейчас</button>
                                <button type="button" className={`santa-btn santa-agree-accept ${left > 0 ? 'is-waiting' : ''}`}
                                        disabled={left > 0 || busy} onClick={accept}
                                        aria-label={left > 0 ? `Принять условия — через ${left} с` : 'Принять условия'}>
                                    {left > 0 && (
                                        <span className="santa-agree-timer" aria-hidden="true"
                                              style={{ '--santa-timer-share': (READ_SECONDS - left) / READ_SECONDS }}>
                                            <span>{left}</span>
                                        </span>
                                    )}
                                    {left === 0 && !busy && <Feather size={17} strokeWidth={2.2} aria-hidden="true" />}
                                    {busy ? 'Отправляем…' : 'Принять условия'}
                                </button>
                            </>
                        )}
                    </div>
                </div>
            </div>
        </div>,
        document.body,
    );
}
