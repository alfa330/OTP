/*
 * Движение реакций: плеер анимаций и «взрыв» при выборе — как в Telegram, но
 * своими средствами.
 *
 * Плеер — облегчённая сборка lottie-web (SVG, без выражений After Effects —
 * они исполняются через eval; единственная анимация набора с выражениями, 🕊️,
 * запечена скриптом загрузки). И плеер, и файлы анимаций грузятся по первому
 * требованию: человек, который только смотрит доску, их не скачивает.
 *
 * «Взрыв» — то, что Telegram показывает при выборе реакции: крупная анимация
 * над её кнопкой и разлёт маленьких копий. Рисуется прямо в body (не React):
 * слой живёт секунду, переживает перерисовку карточки и не двигает разметку.
 */
import { isAnimated, reactionAnimation, reactionImage } from './reactionCatalog';

export const prefersReducedMotion = () => {
    try {
        return Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);
    } catch {
        return false;
    }
};

let lottiePromise = null;
export const loadLottie = () => {
    if (!lottiePromise) {
        lottiePromise = import('lottie-web/build/player/lottie_light')
            .then((module) => module.default || module)
            .catch((error) => {
                lottiePromise = null;
                throw error;
            });
    }
    return lottiePromise;
};

/* Файл анимации — один раз на страницу. lottie-web дописывает в данные свои
   поля при загрузке, поэтому каждому показу — своя копия. */
const animations = new Map();
const loadData = (code) => {
    if (!animations.has(code)) {
        animations.set(code, fetch(reactionAnimation(code))
            .then((response) => {
                if (!response.ok) throw new Error(`HTTP ${response.status}`);
                return response.text();
            })
            .catch((error) => {
                animations.delete(code);
                throw error;
            }));
    }
    return animations.get(code).then((text) => JSON.parse(text));
};

/* Заранее — плеер и анимации быстрого ряда: панель открывается, и её реакции
   сразу оживают, как у Telegram, а не после загрузки. */
export const warmUp = (codes = []) => {
    loadLottie().catch(() => {});
    codes.filter(isAnimated).forEach((code) => loadData(code).catch(() => {}));
};

/**
 * Проиграть анимацию реакции один раз в container. -> функция «остановить».
 * onStart — первый кадр нарисован (пора прятать картинку под ней), onEnd —
 * анимация кончилась или не загрузилась (пора показать картинку обратно).
 */
export const playOnce = (container, code, { onStart, onEnd } = {}) => {
    let animation = null;
    let stopped = false;
    const finish = () => {
        if (animation) {
            animation.destroy();
            animation = null;
        }
        onEnd?.();
    };
    if (!container || !isAnimated(code) || prefersReducedMotion()) {
        onEnd?.();
        return () => {};
    }
    Promise.all([loadLottie(), loadData(code)]).then(([lottie, data]) => {
        if (stopped || !container.isConnected) return;
        animation = lottie.loadAnimation({
            container, renderer: 'svg', loop: false, autoplay: true, animationData: data,
            rendererSettings: { preserveAspectRatio: 'xMidYMid meet', progressiveLoad: false },
        });
        animation.addEventListener('DOMLoaded', () => onStart?.());
        animation.addEventListener('complete', () => {
            if (!stopped) finish();
        });
    }).catch(() => {
        if (!stopped) onEnd?.();
    });
    return () => {
        if (stopped) return;
        stopped = true;
        finish();
    };
};

// ── «Взрыв» при выборе реакции ─────────────────────────────────────────

const BIG = 92;
const PARTICLES = 9;
const SPRING = 'cubic-bezier(0.34, 1.56, 0.64, 1)';

const place = (node, styles) => Object.assign(node.style, styles);

/* Покачивание картинки без своей анимации (🎄, 🎅, …) — то же движение, что
   .rx-jiggle в reactions.css. */
const JIGGLE = [
    { transform: 'scale(1) rotate(0deg)' },
    { transform: 'scale(1.18) rotate(-10deg)', offset: 0.25 },
    { transform: 'scale(1.12) rotate(9deg)', offset: 0.5 },
    { transform: 'scale(1.06) rotate(-5deg)', offset: 0.72 },
    { transform: 'scale(1) rotate(0deg)' },
];

/**
 * target — кнопка реакции под карточкой: над ней крупная анимация, вокруг
 * разлёт копий, сама кнопка «подпрыгивает». Без движения (настройка системы
 * «уменьшить движение») — ничего, реакция просто встаёт.
 */
export const burst = (target, code) => {
    if (!target || typeof document === 'undefined' || prefersReducedMotion()) return;
    const rect = target.getBoundingClientRect();
    if (!(rect.width > 0)) return;
    const icon = target.querySelector('[data-reaction-icon]')?.getBoundingClientRect() || rect;
    const x = icon.left + icon.width / 2;
    const y = icon.top + icon.height / 2;

    const layer = document.createElement('div');
    layer.setAttribute('aria-hidden', 'true');
    place(layer, { position: 'fixed', left: `${x}px`, top: `${y}px`, width: '0', height: '0', zIndex: '4500',
        pointerEvents: 'none' });
    document.body.appendChild(layer);
    const cleanup = window.setTimeout(() => layer.remove(), 2600);

    // Разлёт маленьких копий — по кругу, с лёгким падением в конце.
    for (let index = 0; index < PARTICLES; index += 1) {
        const particle = document.createElement('img');
        particle.src = reactionImage(code);
        particle.alt = '';
        const size = 14 + Math.round(Math.random() * 8);
        place(particle, { position: 'absolute', left: `${-size / 2}px`, top: `${-size / 2}px`, width: `${size}px`,
            height: `${size}px`, opacity: '0' });
        layer.appendChild(particle);
        const angle = (index / PARTICLES) * Math.PI * 2 + (Math.random() - 0.5) * 0.5;
        const distance = 46 + Math.random() * 30;
        const dx = Math.cos(angle) * distance;
        const dy = Math.sin(angle) * distance;
        particle.animate([
            { transform: 'translate(0, 0) scale(0.3)', opacity: 0 },
            { transform: `translate(${dx * 0.7}px, ${dy * 0.7}px) scale(1)`, opacity: 1, offset: 0.35 },
            { transform: `translate(${dx}px, ${dy + 16}px) scale(0.5) rotate(${dx > 0 ? 25 : -25}deg)`, opacity: 0 },
        ], { duration: 850 + Math.random() * 300, delay: 140, easing: 'cubic-bezier(0.2, 0.7, 0.3, 1)', fill: 'both' });
    }

    // Крупная реакция над кнопкой: выпрыгивает, играет, уходит в кнопку.
    const big = document.createElement('div');
    place(big, { position: 'absolute', left: `${-BIG / 2}px`, top: `${-BIG / 2 - 34}px`, width: `${BIG}px`,
        height: `${BIG}px` });
    layer.appendChild(big);
    const still = document.createElement('img');
    still.src = reactionImage(code);
    still.alt = '';
    place(still, { position: 'absolute', inset: '0', width: '100%', height: '100%' });
    big.appendChild(still);
    const stage = document.createElement('div');
    place(stage, { position: 'absolute', inset: '0' });
    big.appendChild(stage);

    big.animate([
        { transform: 'translateY(34px) scale(0.25)', opacity: 0 },
        { transform: 'translateY(0) scale(1)', opacity: 1 },
    ], { duration: 320, easing: SPRING, fill: 'both' });

    const leave = () => {
        const done = big.animate([
            { transform: 'translateY(0) scale(1)', opacity: 1 },
            { transform: 'translateY(34px) scale(0.2)', opacity: 0 },
        ], { duration: 260, easing: 'cubic-bezier(0.4, 0, 1, 1)', fill: 'both' });
        done.onfinish = () => {
            window.clearTimeout(cleanup);
            layer.remove();
        };
    };
    if (isAnimated(code)) {
        // Последний кадр анимации совпадает с картинкой: в кнопку уходит она.
        playOnce(stage, code, {
            onStart: () => { still.style.visibility = 'hidden'; },
            onEnd: () => {
                still.style.visibility = '';
                leave();
            },
        });
    } else {
        still.animate(JIGGLE, { duration: 900, easing: 'ease-in-out' }).onfinish = leave;
    }

    target.animate([
        { transform: 'scale(1)' },
        { transform: 'scale(1.16)', offset: 0.45 },
        { transform: 'scale(1)' },
    ], { duration: 420, delay: 160, easing: SPRING });
};
