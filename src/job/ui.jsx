/* Анкета по QR (IC-373): общие детали вида по брендбуку iGroup — цвета, паттерн из кругов, отметка-круг,
 * переключатель iOS, поле-ловушка для ботов. Страница — src/job/JobPage.jsx. */
import React, { createContext, useContext, useLayoutEffect, useRef, useState } from 'react';

// Брендбук: основные цвета — синий и оранжевый, фон светлых страниц — #FAFAFA; дополнительная палитра — оттенки синего.
export const BRAND = {
    blue: '#0C3BA3',
    orange: '#FF8C19',
    page: '#FAFAFA',
    blue200: '#C1D3FA',
    blue50: '#EEF3FC',
    ink: '#1C1C1E',
    error: '#D70015',
};

/* Фирменный паттерн — сетка касающихся кругов (гайд, «Паттерн»): сплошных или контурных. Вид режет её краем блока. */
export function PatternGrid({ rows = 3, cols = 3, color = BRAND.orange, outline = false, animated = false, className, style }) {
    // animated — круги появляются волной от угла (экран «Спасибо»).
    const circles = [];
    for (let row = 0; row < rows; row += 1) {
        for (let col = 0; col < cols; col += 1) {
            circles.push(<circle key={`${row}-${col}`} cx={col * 2 + 1} cy={row * 2 + 1} r={outline ? 0.97 : 1}
                                 className={animated ? 'job-dot-in' : undefined}
                                 style={animated ? { animationDelay: `${120 + (row + cols - 1 - col) * 70}ms` } : undefined} />);
        }
    }
    return (
        <svg aria-hidden="true" className={className} style={style} viewBox={`0 0 ${cols * 2} ${rows * 2}`}
             fill={outline ? 'none' : color} stroke={outline ? color : 'none'} strokeWidth={outline ? 0.06 : 0}>
            {circles}
        </svg>
    );
}

/* Галочка штрихом: при появлении прорисовывается (job.css .job-tick); className — размер и анимация. */
export function Tick({ className = 'job-tick', size = 16, width = 3 }) {
    return (
        <svg aria-hidden="true" viewBox="0 0 24 24" width={size} height={size} fill="none">
            <path d="M5 12.5l4.6 4.6L19 7.6" pathLength="1" className={className} stroke="#fff" strokeWidth={width}
                  strokeLinecap="round" strokeLinejoin="round" />
        </svg>
    );
}

/* Отметка ответа — круг, как в паттерне: контурный, пока не выбран; выбран — заливается с лёгким «щелчком», галочка
 * прорисовывается. */
export function BrandDot({ selected, color = BRAND.blue, idle = BRAND.blue200, size = 24 }) {
    return (
        <span aria-hidden="true" className={`grid shrink-0 place-items-center rounded-full transition-[background-color,box-shadow] duration-200 ${selected ? 'job-pop' : ''}`}
              style={{ width: size, height: size, backgroundColor: selected ? color : 'transparent',
                       boxShadow: selected ? 'none' : `inset 0 0 0 1.5px ${idle}` }}>
            {selected && <Tick size={Math.round(size * 0.7)} />}
        </span>
    );
}

/* Отметка экрана «Спасибо»: оранжевый круг выскакивает, от него расходится кольцо, галочка прорисовывается. */
export function DoneMark({ size = 64 }) {
    return (
        <span aria-hidden="true" className="relative grid place-items-center" style={{ width: size, height: size }}>
            <span className="job-done-halo absolute inset-0 rounded-full" style={{ boxShadow: `0 0 0 3px ${BRAND.orange}` }} />
            <span className="job-done-ring grid h-full w-full place-items-center rounded-full" style={{ backgroundColor: BRAND.orange }}>
                <Tick className="job-done-tick" size={Math.round(size * 0.58)} width={2.6} />
            </span>
        </span>
    );
}

// Переключатель iOS; цвет включённого — фирменный.
export function Switch({ checked, onToggle, buttonRef, labelledBy, describedBy, color = BRAND.blue }) {
    return (
        <button type="button" role="switch" ref={buttonRef} aria-checked={checked} aria-labelledby={labelledBy}
                aria-describedby={describedBy} onClick={onToggle}
                className="relative h-[31px] w-[51px] shrink-0 rounded-full transition-colors duration-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2"
                style={{ backgroundColor: checked ? color : '#E9E9EB', outlineColor: color }}>
            <span className="absolute left-0 top-[2px] h-[27px] w-[27px] rounded-full bg-white shadow-[0_3px_8px_rgba(0,0,0,0.15),0_1px_1px_rgba(0,0,0,0.16)] transition-transform duration-200"
                  style={{ transform: `translateX(${checked ? 22 : 2}px)` }} />
        </button>
    );
}

// Ловушка для ботов: вне экрана, без фокуса и автозаполнения — человек её не видит.
export function Honeypot({ value, onChange }) {
    // Ключ в анкете — HONEYPOT_FIELD («website»), а у самого поля имя ни о чём и без подписи: с именем «website» и
    // подписью «Сайт» автозаполнение контакта (Safari) могло вписать туда адрес сайта, и живую анкету сервер молча счёл
    // бы ботом. Бота, который заполняет все поля подряд, поле ловит по-прежнему.
    return (
        <div aria-hidden="true" className="pointer-events-none absolute -left-[9999px] top-0 h-px w-px overflow-hidden">
            <input id="job-hp" name="job-hp" tabIndex={-1} autoComplete="off" data-1p-ignore="true" data-lpignore="true"
                   data-form-type="other" value={value} onChange={(event) => onChange(event.target.value)} />
        </div>
    );
}



/* Цвет страницы: фон body (виден при «отскоке» прокрутки на iPhone) и цвет строки браузера. */
export function usePageColors(page) {
    React.useEffect(() => {
        const meta = document.querySelector('meta[name="theme-color"]');
        const before = { body: document.body.style.backgroundColor, meta: meta?.getAttribute('content') };
        document.body.style.backgroundColor = page;
        meta?.setAttribute('content', page);
        return () => {
            document.body.style.backgroundColor = before.body;
            if (meta && before.meta) meta.setAttribute('content', before.meta);
        };
    }, [page]);
}

// Системная настройка «уменьшить движение»: анимации выключены, всё меняется сразу.
export const reducedMotion = () => typeof window !== 'undefined'
    && Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);

/* Смена языка «как по волшебству» (владелец 11.12.2026: «более плавное переключение, типо магия, что на кз текст перевод
 * делается»): по экрану по диагонали проходит световая волна (.job-magic-sweep), и каждый текст, когда она до него
 * дошла, растворяется в дымке и проявляется уже на другом языке. Задержка — от места текста на экране: слева сверху
 * раньше, справа снизу позже, — потому и выглядит волной. */
export const MAGIC_SPREAD = 460;   // мс: насколько позже меняется текст в правом нижнем углу, чем в левом верхнем
const MAGIC_OUT = 170;
const MAGIC_IN = 340;

// Язык, на котором написаны тексты страницы, — Morph помечает им свой текст (lang), когда тот сменился: шрифт заголовка
// (на казахском — IBM Plex, job.css) меняется вместе с текстом, а не раньше него.
export const TextLang = createContext('ru');

export function Morph({ text, as: Tag = 'span', className = '', style }) {
    const lang = useContext(TextLang);
    const ref = useRef(null);
    const [shown, setShown] = useState({ text, lang });
    const [phase, setPhase] = useState('');
    useLayoutEffect(() => {
        if (text === shown.text) {
            // Текст тот же («Телефон», время смены) или прежний язык вернули, пока текст не сменился, — без превращения.
            if (lang !== shown.lang) setShown({ text, lang });
            setPhase('');
            return undefined;
        }
        const node = ref.current;
        if (!node || reducedMotion()) {
            setShown({ text, lang });
            setPhase('');
            return undefined;
        }
        const rect = node.getBoundingClientRect();
        const share = (rect.left / Math.max(1, window.innerWidth) + rect.top / Math.max(1, window.innerHeight)) / 2;
        const delay = Math.round(Math.min(1, Math.max(0, share)) * MAGIC_SPREAD);
        node.style.setProperty('--magic-delay', `${delay}ms`);
        setPhase('out');
        const swap = window.setTimeout(() => {
            setShown({ text, lang });
            setPhase('in');
        }, delay + MAGIC_OUT);
        const settle = window.setTimeout(() => setPhase(''), delay + MAGIC_OUT + MAGIC_IN);
        return () => {
            window.clearTimeout(swap);
            window.clearTimeout(settle);
        };
    }, [text, lang]); // eslint-disable-line react-hooks/exhaustive-deps
    return (
        <Tag ref={ref} lang={shown.lang} className={`${className} ${phase ? `job-magic-${phase}` : ''}`.trim() || undefined} style={style}>
            {shown.text}
        </Tag>
    );
}

/* Высота, которая меняется плавно: текст на другом языке длиннее (заголовок в три строки вместо двух) — блок не
 * прыгает, а растёт; всё, что ниже, съезжает следом. Вокруг синей карточки — с её скруглением и цветом: пока растёт,
 * она выглядит целой, а не обрезанной снизу. */
export function AutoHeight({ children, className, style }) {
    const inner = useRef(null);
    const [height, setHeight] = useState(null);
    useLayoutEffect(() => {
        const node = inner.current;
        if (!node || typeof ResizeObserver === 'undefined') return undefined;
        const observer = new ResizeObserver(() => setHeight(node.offsetHeight));
        observer.observe(node);
        return () => observer.disconnect();
    }, []);
    const animate = height !== null && !reducedMotion();
    return (
        <div className={className} style={{ ...style, height: height ?? 'auto', overflow: 'hidden',
                                             transition: animate ? 'height 520ms cubic-bezier(0.45, 0, 0.25, 1)' : undefined }}>
            <div ref={inner}>{children}</div>
        </div>
    );
}

