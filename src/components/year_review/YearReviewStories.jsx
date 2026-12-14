/* «Итоги года» — истории поверх портала, механикой как «музыкальные итоги» Яндекс Музыки (владелец 11.12.2026):
 * карточка 9:16, сверху полоски экранов, по бокам стрелки, справа вверху звук и «Закрыть». Листание — нажатием
 * (левая треть — назад, остальное — вперёд), стрелками клавиатуры и кнопками; долгое нажатие ставит на паузу.
 * Вступление и заголовки глав листаются сами, экран «2026» ждёт нажатия — «распаковать год»: круги разлетаются,
 * вступает музыка. Смена главы — фирменный паттерн: круги цвета новой главы закрывают карточку волной.
 * Три вида (yearReview.css): телефон — карточка на весь экран, кнопки внутри; окно уже 900 px — карточка 9:16,
 * кнопки вокруг; широкий компьютер — сцена на весь экран, текст слева, картинка справа, стрелки по краям, модели
 * чуть следуют за мышью (владелец 11.12.2026: «адаптив для комп версии… анимации более плавными… модельки»).
 * Вид — брендбук iGroup (yearReview.css), состав экранов — yearReviewModel.js, экраны — YearReviewSlides.jsx. */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { ChevronLeft, ChevronRight, Loader2, Volume2, VolumeX, X } from 'lucide-react';
import './yearReview.css';
import { THEMES, buildSlides } from './yearReviewModel';
import { fetchYearReview, fetchYearReviewMusic } from './yearReviewApi';
import { LOGOS, SlideBody, prefersReducedMotion, u } from './YearReviewSlides';
import { saveSummaryImage } from './shareCard';

// Тайминги сверены с yearReview.css: волна кругов — 600 мс на круг + до 300 мс задержки по диагонали.
const WIPE_COVER_MS = 880;
const WIPE_FADE_MS = 420;
const LEAVE_MS = 480;
const HOLD_MS = 220;
const BURST_MS = 520;
const CLOSE_MS = 260;
const WIDE_QUERY = '(min-width: 900px) and (min-aspect-ratio: 6 / 5)';
const MUSIC_VOLUME = 0.55;
const MUTE_KEY = 'year-review-music-muted';

/* Музыка: фрагмент трека, который отдаёт сервер (yearReviewApi). Громкость — через Web Audio: на iPhone
 * audio.volume только для чтения, а включиться музыка должна мягко, не на полную. Играет с «распаковки»
 * (браузер даёт звук только после нажатия), молчит в свёрнутой вкладке, «Выключить» помнится. */
function useMusic({ apiBaseUrl, headersRef }) {
    const [available, setAvailable] = useState(false);
    const [muted, setMuted] = useState(() => {
        try {
            return window.localStorage.getItem(MUTE_KEY) === '1';
        } catch {
            return false;
        }
    });
    const audioRef = useRef(null);
    const graphRef = useRef(null);
    const wantRef = useRef(false);
    const mutedRef = useRef(muted);
    const stopTimerRef = useRef(0);
    mutedRef.current = muted;

    const ensureGraph = useCallback(() => {
        if (graphRef.current || !audioRef.current) return graphRef.current;
        const AudioContextClass = window.AudioContext || window.webkitAudioContext;
        graphRef.current = { ctx: null, gain: null };
        if (!AudioContextClass) return graphRef.current;
        try {
            const ctx = new AudioContextClass();
            const source = ctx.createMediaElementSource(audioRef.current);
            const gain = ctx.createGain();
            gain.gain.value = 0;
            source.connect(gain);
            gain.connect(ctx.destination);
            graphRef.current = { ctx, gain };
        } catch {
            // Без Web Audio — обычная громкость элемента.
        }
        return graphRef.current;
    }, []);

    const ramp = useCallback((target, ms) => {
        const graph = graphRef.current;
        if (graph?.ctx && graph.gain) {
            const now = graph.ctx.currentTime;
            graph.gain.gain.cancelScheduledValues(now);
            graph.gain.gain.setValueAtTime(graph.gain.gain.value, now);
            graph.gain.gain.linearRampToValueAtTime(target, now + ms / 1000);
        } else if (audioRef.current) {
            audioRef.current.volume = target;
        }
    }, []);

    const play = useCallback(() => {
        const audio = audioRef.current;
        if (!audio) return;
        clearTimeout(stopTimerRef.current);
        const graph = ensureGraph();
        if (graph?.ctx?.state === 'suspended') graph.ctx.resume().catch(() => {});
        const started = audio.play();
        if (started && typeof started.catch === 'function') started.catch(() => {});
        ramp(MUSIC_VOLUME, 1400);
    }, [ensureGraph, ramp]);

    const quiet = useCallback((ms = 300) => {
        const audio = audioRef.current;
        if (!audio || audio.paused) return;
        ramp(0, ms);
        clearTimeout(stopTimerRef.current);
        stopTimerRef.current = setTimeout(() => audio.pause(), ms + 40);
    }, [ramp]);

    useEffect(() => {
        let alive = true;
        fetchYearReviewMusic({ apiBaseUrl, withAccessTokenHeader: () => headersRef.current?.() || {} }).then((url) => {
            if (!alive || !url) return;
            const audio = new Audio();
            audio.src = url;
            audio.loop = true;
            audio.preload = 'auto';
            audioRef.current = audio;
            setAvailable(true);
            if (wantRef.current && !mutedRef.current) play();
        });
        const onVisibility = () => {
            if (document.hidden) quiet(150);
            else if (wantRef.current && !mutedRef.current) play();
        };
        document.addEventListener('visibilitychange', onVisibility);
        return () => {
            alive = false;
            document.removeEventListener('visibilitychange', onVisibility);
            clearTimeout(stopTimerRef.current);
            const audio = audioRef.current;
            if (audio) audio.pause();
            graphRef.current?.ctx?.close?.().catch?.(() => {});
        };
    }, [apiBaseUrl, headersRef, play, quiet]);

    const start = useCallback(() => {
        if (wantRef.current) return;
        wantRef.current = true;
        if (!mutedRef.current) play();
    }, [play]);

    const stop = useCallback(() => {
        wantRef.current = false;
        quiet(CLOSE_MS);
    }, [quiet]);

    const toggle = useCallback(() => {
        const next = !mutedRef.current;
        setMuted(next);
        mutedRef.current = next;
        try {
            window.localStorage.setItem(MUTE_KEY, next ? '1' : '0');
        } catch {
            // Приватный режим — просто не запомним.
        }
        if (next) quiet(250);
        else {
            wantRef.current = true;
            play();
        }
    }, [play, quiet]);

    return { available, muted, start, stop, toggle };
}

/* Смена главы: круги цвета новой главы вырастают волной от нижнего левого угла (паттерн брендбука). Круги —
 * обычные блоки с transform: их анимацию ведёт видеокарта, в отличие от кругов SVG. Сетка — по размеру карточки. */
function Wipe({ wipe }) {
    const width = wipe.w || 400;
    const height = wipe.h || 700;
    const cell = Math.max(width, height) / 7;
    const cols = Math.ceil(width / cell) + 1;
    const rows = Math.ceil(height / cell) + 1;
    const size = cell * 1.5;
    const span = Math.max(1, cols + rows - 2);
    const dots = [];
    for (let row = 0; row < rows; row += 1) {
        for (let col = 0; col < cols; col += 1) {
            const order = col + (rows - 1 - row);
            dots.push(
                <span key={`${row}-${col}`} className="yr-wipe-dot"
                      style={{ left: col * cell + cell / 2 - size / 2, top: row * cell + cell / 2 - size / 2, width: size, height: size,
                               backgroundColor: wipe.color, '--d': `${Math.round((order / span) * 300)}ms` }} />,
            );
        }
    }
    return (
        <div aria-hidden="true" className={`pointer-events-none absolute inset-0 z-[5] overflow-hidden ${wipe.phase === 'out' ? 'yr-wipe-out' : ''}`}>
            {dots}
        </div>
    );
}

function Progress({ slides, index, theme }) {
    return (
        <div className="absolute z-[4] flex" style={{ left: u(5), right: u(5), top: u(3.4), gap: u(1) }} aria-hidden="true">
            {slides.map((item, position) => {
                const running = position === index && item.auto;
                const full = position < index || (position === index && !item.auto);
                return (
                    <div key={item.id} className="min-h-[2px] flex-1 overflow-hidden rounded-full" style={{ height: u(0.75), backgroundColor: theme.track }}>
                        <div key={running ? `run-${index}` : 'still'}
                             className={`yr-seg-fill h-full w-full rounded-full ${running ? 'yr-seg-run' : ''}`}
                             style={{ backgroundColor: theme.fg, '--dur': `${item.auto || 0}ms`,
                                      transform: running ? undefined : `scaleX(${full ? 1 : 0})` }} />
                    </div>
                );
            })}
        </div>
    );
}

function ChromeButton({ label, onClick, children, className = '', disabled = false, style }) {
    return (
        <button type="button" data-yr-control aria-label={label} title={label} onClick={onClick} disabled={disabled} style={style}
                className={`yr-chrome-btn grid place-items-center rounded-full bg-white/10 text-white backdrop-blur disabled:pointer-events-none disabled:opacity-0 ${className}`}>
            {children}
        </button>
    );
}

// viewerId — id вошедшего: итоги кэшируются только его (yearReviewApi), чужие после смены учётки не покажутся.
export default function YearReviewStories({ apiBaseUrl, withAccessTokenHeader, viewerId, operatorId = null, onClose }) {
    const [load, setLoad] = useState({ status: 'loading', review: null, error: '' });
    const [index, setIndex] = useState(0);
    const [leaving, setLeaving] = useState(null);
    const [wipe, setWipe] = useState(null);
    const [bursting, setBursting] = useState(false);
    const [paused, setPaused] = useState(false);
    const [saving, setSaving] = useState(false);
    const [closing, setClosing] = useState(false);
    // Функция заголовков из App может быть новой на каждом рендере — держим её в ref, запросы идут по разу.
    const headersRef = useRef(withAccessTokenHeader);
    headersRef.current = withAccessTokenHeader;
    const music = useMusic({ apiBaseUrl, headersRef });
    const dialogRef = useRef(null);
    const cardRef = useRef(null);
    const busyRef = useRef(false);
    const pressRef = useRef(null);
    const elapsedRef = useRef(0);
    const timersRef = useRef([]);
    const parallaxRef = useRef(0);
    const wideRef = useRef(null);

    const later = useCallback((fn, ms) => {
        const timer = setTimeout(fn, ms);
        timersRef.current.push(timer);
        return timer;
    }, []);
    useEffect(() => () => timersRef.current.forEach(clearTimeout), []);

    // Модели — пиксельные, рисуются кодом (pixelGrid.js): качать заранее нечего.
    useEffect(() => {
        wideRef.current = typeof window.matchMedia === 'function' ? window.matchMedia(WIDE_QUERY) : null;
        return () => cancelAnimationFrame(parallaxRef.current);
    }, []);

    useEffect(() => {
        let alive = true;
        fetchYearReview({ apiBaseUrl, withAccessTokenHeader: () => headersRef.current?.() || {}, viewerId, operatorId }).then(
            (review) => alive && setLoad({ status: 'ready', review, error: '' }),
            (error) => alive && setLoad({
                status: 'error', review: null,
                error: error?.response?.data?.error || 'Не удалось загрузить итоги — попробуйте позже',
            }),
        );
        return () => {
            alive = false;
        };
    }, [apiBaseUrl, viewerId, operatorId]);

    const slides = useMemo(() => (load.review ? buildSlides(load.review) : []), [load.review]);
    const slide = slides[index] || null;
    const theme = THEMES[slide?.theme || 'blue'];
    const year = load.review?.year || '';

    // Прокрутка портала под историями стоит; фокус — в окне, после закрытия возвращается.
    useEffect(() => {
        const previousOverflow = document.body.style.overflow;
        const previousFocus = document.activeElement;
        document.body.style.overflow = 'hidden';
        dialogRef.current?.focus();
        return () => {
            document.body.style.overflow = previousOverflow;
            if (previousFocus && typeof previousFocus.focus === 'function') previousFocus.focus();
        };
    }, []);

    const close = useCallback(() => {
        if (closing) return;
        setClosing(true);
        music.stop();
        later(() => onClose?.(), CLOSE_MS);
    }, [closing, later, music, onClose]);

    const goTo = useCallback((to) => {
        if (busyRef.current || to < 0 || to >= slides.length || to === index) return;
        const from = slides[index];
        const target = slides[to];
        if (prefersReducedMotion() || !from) {
            setIndex(to);
            setBursting(false);
            return;
        }
        if (from.theme !== target.theme) {
            busyRef.current = true;
            const rect = cardRef.current?.getBoundingClientRect();
            setWipe({ color: THEMES[target.theme].bg, key: Date.now(), phase: 'in', w: rect?.width, h: rect?.height });
            later(() => {
                setIndex(to);
                setBursting(false);
                setLeaving(null);
                setWipe((current) => (current ? { ...current, phase: 'out' } : current));
            }, WIPE_COVER_MS);
            later(() => {
                setWipe(null);
                busyRef.current = false;
            }, WIPE_COVER_MS + WIPE_FADE_MS);
            return;
        }
        setLeaving({ slide: from });
        setIndex(to);
        setBursting(false);
        later(() => setLeaving((current) => (current && current.slide.id === from.id ? null : current)), LEAVE_MS);
    }, [index, later, slides]);

    const next = useCallback(() => {
        music.start();
        if (!slide || busyRef.current) return;
        if (slide.gate && !bursting) {
            setBursting(true);
            later(() => goTo(index + 1), BURST_MS);
            return;
        }
        goTo(index + 1);
    }, [bursting, goTo, index, later, music, slide]);

    const prev = useCallback(() => {
        music.start();
        goTo(index - 1);
    }, [goTo, index, music]);

    // Вступление и заголовки глав листаются сами; пауза (долгое нажатие) останавливает отсчёт, а не сбрасывает.
    useEffect(() => {
        elapsedRef.current = 0;
    }, [index]);
    useEffect(() => {
        if (!slide?.auto || paused || wipe || load.status !== 'ready') return undefined;
        const startedAt = performance.now();
        const timer = setTimeout(() => goTo(index + 1), Math.max(0, slide.auto - elapsedRef.current));
        return () => {
            clearTimeout(timer);
            elapsedRef.current += performance.now() - startedAt;
        };
    }, [goTo, index, load.status, paused, slide, wipe]);

    useEffect(() => {
        const onKey = (event) => {
            if (event.key === 'Escape') {
                event.preventDefault();
                close();
                return;
            }
            const onButton = event.target?.closest?.('button');
            if (['ArrowRight', 'ArrowDown', 'PageDown'].includes(event.key) || (!onButton && [' ', 'Enter'].includes(event.key))) {
                event.preventDefault();
                next();
            } else if (['ArrowLeft', 'ArrowUp', 'PageUp'].includes(event.key)) {
                event.preventDefault();
                prev();
            }
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [close, next, prev]);

    const onPointerDown = (event) => {
        if (event.button !== 0 || event.target.closest('[data-yr-control]')) return;
        const holdTimer = setTimeout(() => setPaused(true), HOLD_MS);
        pressRef.current = { startedAt: performance.now(), holdTimer };
    };
    const releasePress = () => {
        const press = pressRef.current;
        pressRef.current = null;
        if (press) clearTimeout(press.holdTimer);
        setPaused(false);
        return press;
    };
    const onPointerUp = (event) => {
        const press = releasePress();
        if (!press || performance.now() - press.startedAt >= HOLD_MS) return;
        const rect = cardRef.current?.getBoundingClientRect();
        if (rect && !slide?.gate && event.clientX - rect.left < rect.width * 0.3) prev();
        else next();
    };

    // Широкая сцена: модели чуть сдвигаются вслед за мышью (--px/--py, без перерисовки React).
    const onPointerMove = (event) => {
        const card = cardRef.current;
        if (!card || !wideRef.current?.matches || event.pointerType === 'touch') return;
        const rect = card.getBoundingClientRect();
        const px = ((event.clientX - rect.left) / rect.width - 0.5) * 2;
        const py = ((event.clientY - rect.top) / rect.height - 0.5) * 2;
        cancelAnimationFrame(parallaxRef.current);
        parallaxRef.current = requestAnimationFrame(() => {
            card.style.setProperty('--px', px.toFixed(3));
            card.style.setProperty('--py', py.toFixed(3));
        });
    };

    const onSave = async () => {
        if (!slide || saving) return;
        setSaving(true);
        try {
            await saveSummaryImage(slide);
        } catch {
            // Картинка не собралась — истории продолжают работать.
        } finally {
            setSaving(false);
        }
    };

    const layers = leaving && slide && leaving.slide.id !== slide.id ? [leaving.slide, slide] : (slide ? [slide] : []);

    return createPortal(
        <div ref={dialogRef} role="dialog" aria-modal="true" aria-label={`Итоги ${year}`} tabIndex={-1}
             className={`yr-root fixed inset-0 z-[100000] outline-none ${closing ? 'yr-closing' : ''} ${paused ? 'yr-paused' : ''}`}>
            <div className="yr-backdrop absolute inset-0 bg-black" />
            <div aria-hidden="true" className="yr-glow pointer-events-none absolute left-1/2 top-1/2 h-[72vh] w-[72vh] -translate-x-1/2 -translate-y-1/2 rounded-full"
                 style={{ backgroundColor: theme.bg }} />

            <div className="yr-out-chrome absolute right-5 top-5 z-[3] items-center gap-3">
                {music.available && (
                    <ChromeButton label={music.muted ? 'Включить музыку' : 'Выключить музыку'} onClick={music.toggle} className="h-12 w-12">
                        {music.muted ? <VolumeX className="h-5 w-5" aria-hidden="true" /> : <Volume2 className="h-5 w-5" aria-hidden="true" />}
                    </ChromeButton>
                )}
                <ChromeButton label="Закрыть" onClick={close} className="h-12 w-12">
                    <X className="h-6 w-6" aria-hidden="true" />
                </ChromeButton>
            </div>

            <div className="pointer-events-none relative z-[2] flex h-full w-full items-center justify-center sm:gap-7">
                <ChromeButton label="Назад" onClick={prev} disabled={index === 0 || load.status !== 'ready'} className="yr-out-chrome pointer-events-auto h-12 w-12 items-center justify-center">
                    <ChevronLeft className="h-6 w-6" aria-hidden="true" />
                </ChromeButton>

                <div ref={cardRef} className="yr-card pointer-events-auto relative select-none overflow-hidden touch-manipulation"
                     style={{ backgroundColor: theme.bg }}
                     onPointerDown={onPointerDown} onPointerUp={onPointerUp} onPointerCancel={releasePress} onPointerLeave={() => pressRef.current && releasePress()}
                     onPointerMove={onPointerMove} onContextMenu={(event) => event.preventDefault()}>
                    <div className="yr-scale absolute inset-0">
                    {load.status === 'ready' && <Progress slides={slides} index={index} theme={theme} />}
                    {/* Знак и «Итоги 2026»: слева (справа кнопки), у карточки 9:16 — по центру (.yr-header). */}
                    <div className="yr-header pointer-events-none absolute z-[4] flex items-center"
                         style={{ left: u(5), right: u(27), top: u(7.6), gap: u(2.4) }}>
                        <img src={LOGOS[theme.logo]} alt="iGroup" draggable={false} style={{ height: u(5.6) }} />
                        <span aria-hidden="true" style={{ width: u(0.35), height: u(4.6), backgroundColor: theme.fg, opacity: 0.35 }} />
                        <span className="yr-display" style={{ color: theme.fg, fontSize: u(4.6) }}>Итоги {year}</span>
                    </div>
                    <div className="yr-in-chrome absolute z-[6] flex" style={{ right: u(3.5), top: u(6), gap: u(2) }}>
                        {music.available && (
                            <ChromeButton label={music.muted ? 'Включить музыку' : 'Выключить музыку'} onClick={music.toggle} className="shrink-0" style={{ width: u(10), height: u(10) }}>
                                {music.muted ? <VolumeX aria-hidden="true" style={{ width: u(5), height: u(5) }} /> : <Volume2 aria-hidden="true" style={{ width: u(5), height: u(5) }} />}
                            </ChromeButton>
                        )}
                        <ChromeButton label="Закрыть" onClick={close} className="shrink-0" style={{ width: u(10), height: u(10) }}>
                            <X aria-hidden="true" style={{ width: u(5.6), height: u(5.6) }} />
                        </ChromeButton>
                    </div>
                    {/* Широкая сцена: стрелки по краям экрана. */}
                    <ChromeButton label="Назад" onClick={prev} disabled={index === 0 || load.status !== 'ready'} className="yr-in-arrows absolute top-1/2 z-[6] -translate-y-1/2"
                                  style={{ left: u(3), width: u(9), height: u(9) }}>
                        <ChevronLeft aria-hidden="true" style={{ width: u(4.6), height: u(4.6) }} />
                    </ChromeButton>
                    <ChromeButton label="Дальше" onClick={next} disabled={index >= slides.length - 1 || load.status !== 'ready'} className="yr-in-arrows absolute top-1/2 z-[6] -translate-y-1/2"
                                  style={{ right: u(3), width: u(9), height: u(9) }}>
                        <ChevronRight aria-hidden="true" style={{ width: u(4.6), height: u(4.6) }} />
                    </ChromeButton>

                    {load.status === 'loading' && (
                        <div className="absolute inset-0 grid place-items-center text-white">
                            <Loader2 className="h-10 w-10 animate-spin opacity-80" aria-label="Загрузка итогов" />
                        </div>
                    )}
                    {load.status === 'error' && (
                        <div className="absolute inset-0 flex flex-col items-center justify-center text-center text-white" style={{ gap: u(5), padding: `0 ${u(10)}` }}>
                            <div className="yr-display" style={{ fontSize: u(7) }}>Итоги не загрузились</div>
                            <div className="font-semibold opacity-80" style={{ fontSize: u(4.2) }}>{load.error}</div>
                            <button type="button" data-yr-control onClick={close}
                                    className="yr-chrome-btn rounded-full bg-white font-semibold" style={{ color: theme.bg, fontSize: u(4.2), padding: `${u(3.4)} ${u(7)}` }}>
                                Закрыть
                            </button>
                        </div>
                    )}

                    <div className="absolute inset-0" aria-live="polite">
                        {layers.map((item) => {
                            const isLeaving = item !== slide;
                            return (
                                <div key={item.id} data-slide={isLeaving ? undefined : item.id}
                                     className={`absolute inset-0 ${isLeaving ? 'yr-leave' : ''}`} aria-hidden={isLeaving || undefined}>
                                    <SlideBody slide={item} theme={THEMES[item.theme]} active={!isLeaving}
                                               bursting={item.id === slide?.id && bursting}
                                               saving={saving} onSave={onSave} onReplay={() => goTo(0)} onClose={close} />
                                </div>
                            );
                        })}
                    </div>

                    {wipe && <Wipe key={wipe.key} wipe={wipe} />}
                    </div>
                </div>

                <ChromeButton label="Дальше" onClick={next} disabled={index >= slides.length - 1 || load.status !== 'ready'} className="yr-out-chrome pointer-events-auto h-12 w-12 items-center justify-center">
                    <ChevronRight className="h-6 w-6" aria-hidden="true" />
                </ChromeButton>
            </div>
        </div>,
        document.body,
    );
}
