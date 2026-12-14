/* «Итоги года»: экраны историй. Каждый — одна мысль крупно и одна картинка: пиксельные модели в цветах брендбука
 * (гарнитура, трубка, кубок, круги «2026», шары, облачка чата, секундомер, команда — scripts/year_review/pixel_models.py,
 * 14.12.2026 вместо 3D из Blender: «без 3д с пиксельными моделями») и фирменные круги брендбука
 * (дни года, столбики месяцев, клавиатура телефона, кольцо оценки, кружки команды, звёзды). Раскладка одна на оба
 * вида: в карточке — столбцом по order, на широкой сцене компьютера — текст слева, картинка справа
 * (yearReview.css, .yr-split). Размеры — в --u (.yr-scale), состав и тексты — yearReviewModel.js, проигрыватель —
 * YearReviewStories.jsx. Экраны общие для оператора, чат-менеджера и супервайзера. */
import React, { useEffect, useMemo, useState } from 'react';
import {
    Award, BadgeCheck, Download, GraduationCap, Headphones, Heart, HeartHandshake, MessageCircle, Mic, Mountain,
    Rocket, RotateCcw, ShieldCheck, Sparkles, Star, Users, X, Zap,
} from 'lucide-react';
import logoMain from './assets/igroup-logo.webp';
import logoBlue from './assets/igroup-logo-blue.webp';
import logoOnOrange from './assets/igroup-logo-on-orange.webp';
import logoOnBlue from '../../job/assets/igroup-logo-on-blue.webp';
import logoWhite from '../secret_santa/assets/igroup-white.webp';
import { PixelArt, PixelDisc } from './PixelArt';
import { modelRows, sparkleRows } from './pixelGrid';
import { MONTH_LETTERS, WEEKDAY_SHORT, formatDecimal, formatDuration, formatInt, plural } from './yearReviewModel';

// Знак по фону, как в гайде: на синем — белый с оранжевыми точками, на оранжевом — синий с белыми точками,
// на голубом — белый, на жёлтом — синий, на светлом — основной.
export const LOGOS = { main: logoMain, blue: logoBlue, onOrange: logoOnOrange, onBlue: logoOnBlue, white: logoWhite };

const ARCHETYPE_ICONS = {
    voice: Mic, sprinter: Zap, soul: HeartHandshake, marathon: Mountain, quality: Award, rookie: Sparkles, steady: ShieldCheck,
    chat: MessageCircle, heart: Heart, team: Users, rocket: Rocket, headphones: Headphones, mentor: GraduationCap,
    badge: BadgeCheck, star: Star,
};

/* Размер в единицах экрана: 1 --u — процент ширины карточки (на широкой сцене — от высоты окна). */
export const u = (value) => `calc(var(--u) * ${value})`;

export const prefersReducedMotion = () => (
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches
);

/* Счётчик, который докручивается до числа (как минуты в образце): быстро в начале, мягко в конце. */
export function useCountUp(target, { duration = 2000, delay = 320, active = true } = {}) {
    const [value, setValue] = useState(() => (prefersReducedMotion() ? target : 0));
    useEffect(() => {
        if (!active) return undefined;
        if (prefersReducedMotion()) {
            setValue(target);
            return undefined;
        }
        let frame = 0;
        let startedAt = null;
        const timer = setTimeout(() => {
            const step = (now) => {
                if (startedAt === null) startedAt = now;
                const progress = Math.min(1, (now - startedAt) / duration);
                setValue(target * (1 - Math.pow(1 - progress, 4)));
                if (progress < 1) frame = requestAnimationFrame(step);
            };
            frame = requestAnimationFrame(step);
        }, delay);
        return () => {
            clearTimeout(timer);
            cancelAnimationFrame(frame);
        };
    }, [target, duration, delay, active]);
    return value;
}

function In({ d = 0, order, className = '', style, children, soft = false }) {
    return <div className={`${soft ? 'yr-in-soft' : 'yr-in'} ${className}`} style={{ '--d': `${d}ms`, order, ...style }}>{children}</div>;
}

/* Экран: в карточке — столбец, на широкой сцене (split) — текст слева, картинка справа. */
function Frame({ split = false, children }) {
    return <div className={`yr-frame ${split ? 'yr-split' : ''}`}>{children}</div>;
}

function Text({ children }) {
    return <div className="yr-text">{children}</div>;
}

function Visual({ order, className = '', style, children }) {
    return <div className={`yr-visual ${className}`} style={{ order, ...style }}>{children}</div>;
}

// Искорки у крупной модели: пиксельные «плюсы» вспыхивают по очереди.
const SPARKLES = [{ left: '84%', top: '-2%', d: 0 }, { left: '-8%', top: '36%', d: 1100 }, { left: '94%', top: '62%', d: 2000 }];

/* Пиксельная модель: проступает построчно снизу вверх, въезжает и парит, на широкой сцене чуть следует за мышью;
 * тень — жёсткая, на клетку, как у пиксельной графики. Поворотов нет: повёрнутые клетки перестают быть клетками. */
function Model({ name, size, d = 0, className = '', style, sparkles = true }) {
    const rows = modelRows(name) || modelRows('headset');
    return (
        <div className={`yr-model-in relative ${className}`} style={{ '--d': `${d}ms`, width: u(size), ...style }}>
            <div className="yr-parallax">
                <div className="yr-model yr-hover" style={{ '--d': `${d + 900}ms` }}>
                    <div className="yr-pixel-in" style={{ '--d': `${d}ms` }}><PixelArt rows={rows} /></div>
                </div>
            </div>
            {sparkles && SPARKLES.map((spark) => (
                <div key={spark.left} className="yr-sparkle pointer-events-none absolute"
                     style={{ left: spark.left, top: spark.top, width: '11%', '--d': `${d + 1000 + spark.d}ms` }}>
                    <PixelArt rows={sparkleRows()} />
                </div>
            ))}
        </div>
    );
}

/* Крупное число не вылезает за колонку: шрифт ужимается по длине записи. */
function numberSize(text, max) {
    const chars = Math.max(1, String(text).length);
    return u(Math.min(max, 92 / (chars * 0.68)).toFixed(2));
}

/* Фирменный паттерн — сетка касающихся кругов; край экрана режет её, как на макетах гайда. */
function Pattern({ cols, rows, color, outline = false, animated = false, from = 'bl', baseDelay = 0, style }) {
    const circles = [];
    for (let row = 0; row < rows; row += 1) {
        for (let col = 0; col < cols; col += 1) {
            const order = from === 'bl' ? col + (rows - 1 - row) : (cols - 1 - col) + row;
            circles.push(
                <circle key={`${row}-${col}`} cx={col * 2 + 1} cy={row * 2 + 1} r={outline ? 0.96 : 1}
                        className={animated ? 'yr-pop' : undefined}
                        style={animated ? { '--d': `${baseDelay + order * 90}ms` } : undefined} />,
            );
        }
    }
    return (
        <svg aria-hidden="true" viewBox={`0 0 ${cols * 2} ${rows * 2}`} className="pointer-events-none absolute" style={style}
             fill={outline ? 'none' : color} stroke={outline ? color : 'none'} strokeWidth={outline ? 0.07 : 0}>
            {circles}
        </svg>
    );
}

/* Волны звонка: круги расходятся от центра картинки. */
function CallWaves({ color, size = 90 }) {
    return (
        <svg aria-hidden="true" viewBox="0 0 100 100" className="pointer-events-none absolute left-1/2 top-1/2 -translate-x-1/2 -translate-y-1/2"
             style={{ width: u(size), height: u(size) }}>
            {[0, 1130, 2260].map((delay) => (
                <circle key={delay} cx="50" cy="50" r="24" fill="none" stroke={color} strokeWidth="1.2" className="yr-ring" style={{ '--d': `${delay}ms` }} />
            ))}
        </svg>
    );
}

/* Круг декора, центрированный по горизонтали: место держит обёртка (translate), анимация — у внутреннего круга,
 * иначе ключевые кадры с transform затёрли бы сдвиг. */
function CenterCircle({ size, bottom, top, color, d = 0 }) {
    return (
        <div className="pointer-events-none absolute left-1/2 -translate-x-1/2"
             style={{ width: u(size), height: u(size), bottom: bottom === undefined ? undefined : u(bottom), top }}>
            <div className="yr-in-soft h-full w-full rounded-full" style={{ '--d': `${d}ms`, backgroundColor: color }} />
        </div>
    );
}

function Lead({ theme, d = 0, order, children }) {
    return (
        <In d={d} order={order} className="font-semibold" style={{ color: theme.sub, fontSize: u(4.9), lineHeight: 1.3 }}>
            {children}
        </In>
    );
}

function Note({ theme, d = 0, order, children }) {
    if (!children) return null;
    return (
        <In d={d} order={order} className="yr-note max-w-[92%] font-semibold"
            style={{ backgroundColor: theme.plate, color: theme.fg, fontSize: u(4), lineHeight: 1.35, borderRadius: u(5),
                     padding: `${u(3)} ${u(5)}`, marginTop: u(2) }}>
            {children}
        </In>
    );
}

function HelloSlide({ slide, theme }) {
    return (
        <>
            <Pattern cols={4} rows={2} color={theme.accent} animated baseDelay={500} style={{ width: u(78), right: u(-14), bottom: u(-9) }} />
            <Frame split>
                <Text>
                    {slide.firstName && (
                        <In d={180} order={1} className="font-semibold" style={{ color: theme.sub, fontSize: u(6) }}>{slide.firstName},</In>
                    )}
                    <In d={460} order={2} className="yr-display" style={{ color: theme.fg, fontSize: u(11.5) }}>
                        {slide.firstName ? 'вот это был год!' : 'Вот это был год!'}
                    </In>
                </Text>
                <Visual order={3}>
                    <CallWaves color="rgba(255,255,255,0.4)" size={96} />
                    <Model name={slide.model || 'headset'} size={slide.model === 'spheres' ? 56 : 60} d={380} />
                </Visual>
            </Frame>
        </>
    );
}

/* «Распаковать год»: четыре круга паттерна с цифрами года (пиксельные, любой год); по нажатию разлетаются (bursting). */
function BadgeSlide({ slide, theme, bursting }) {
    const digits = String(slide.year || '').padStart(4, ' ').split('');
    const away = [['-62', '-62', '-24deg'], ['62', '-62', '24deg'], ['-62', '62', '-18deg'], ['62', '62', '18deg']];
    return (
        <Frame split>
            <Text>
                <In d={200} order={1} className="yr-display yr-wide-only" style={{ color: theme.fg, fontSize: u(10.5) }}>
                    Распакуем ваш {slide.year}-й?
                </In>
                <In d={900} order={3} className={`flex items-center font-semibold transition-opacity duration-300 ${bursting ? 'opacity-0' : ''}`}
                    style={{ color: theme.sub, fontSize: u(4.2), gap: u(3), marginTop: u(6) }}>
                    <span className="yr-tap-hint inline-block shrink-0 rounded-full" style={{ width: u(3.2), height: u(3.2), backgroundColor: '#FFFFFF' }} />
                    Нажмите, чтобы распаковать год
                </In>
            </Text>
            <Visual order={2}>
                <In soft d={120} className="grid grid-cols-2" style={{ width: u(68), gap: u(1) }}>
                    {digits.map((digit, index) => (
                        <div key={index} className={bursting ? 'yr-burst' : 'yr-breathe'}
                             style={{ '--d': bursting ? `${index * 50}ms` : `${index * 450}ms`,
                                      '--bx': u(away[index][0]), '--by': u(away[index][1]), '--br': away[index][2] }}>
                            <PixelDisc digit={digit} variant={index === 1 || index === 2 ? 'white' : 'orange'}
                                       label={digit.trim() || undefined} className="yr-model" />
                        </div>
                    ))}
                </In>
            </Visual>
        </Frame>
    );
}

/* Клавиатура телефона из кругов: цифры по очереди «набираются». */
function Keypad({ theme }) {
    const keys = ['1', '2', '3', '4', '5', '6', '7', '8', '9', '*', '0', '#'];
    const dial = [7, 0, 1, 4, 8, 2, 10, 5];
    return (
        <div className="grid grid-cols-3" style={{ gap: u(3) }}>
            {keys.map((key, index) => {
                const step = dial.indexOf(index);
                return (
                    <div key={key} className="yr-pop" style={{ '--d': `${260 + index * 60}ms` }}>
                        <div className="yr-display grid place-items-center rounded-full"
                             style={{ width: u(16), height: u(16), fontSize: u(6), color: theme.fg, backgroundColor: theme.plate,
                                      animation: step >= 0 ? `yr-key 3600ms ease-in-out ${1200 + step * 320}ms infinite` : undefined }}>
                            {key}
                        </div>
                    </div>
                );
            })}
            <style>{`@keyframes yr-key { 0%, 20%, 100% { background-color: ${theme.plate}; color: ${theme.fg}; transform: scale(1); }
                7% { background-color: ${theme.accent}; color: ${theme.bg}; transform: scale(1.08); } }`}</style>
        </div>
    );
}

// Модель главы по её теме: чем занят человек в этой части итогов.
const CHAPTER_MODELS = { rings: 'handset', sunrise: 'trophy', chat: 'chat', team: 'team', headset: 'headset' };

function ChapterSlide({ slide, theme }) {
    const model = CHAPTER_MODELS[slide.decor];
    return (
        <>
            {slide.decor === 'rings' && (
                <Pattern cols={2} rows={3} color="#FFFFFF" outline animated baseDelay={300} from="tr"
                         style={{ width: u(24), right: u(-9), top: u(64), opacity: 0.55 }} />
            )}
            {slide.decor === 'sunrise' && (
                <>
                    <CenterCircle size={110} bottom={-62} color={theme.accent} d={120} />
                    <Pattern cols={6} rows={1} color="rgba(255,255,255,0.22)" animated baseDelay={500} style={{ width: u(42), left: u(6), top: u(22) }} />
                </>
            )}
            {(slide.decor === 'chat' || slide.decor === 'team' || slide.decor === 'headset') && (
                <Pattern cols={3} rows={2} color="rgba(255,255,255,0.28)" outline animated baseDelay={400} style={{ width: u(40), left: u(-10), bottom: u(-6) }} />
            )}
            <Frame split>
                <Text>
                    <In d={260} order={1} className="yr-display" style={{ color: theme.fg, fontSize: slide.title.length > 20 ? u(10) : u(11.5) }}>
                        {slide.title}
                    </In>
                </Text>
                <Visual order={2}>
                    {slide.decor === 'keypad' && <Keypad theme={theme} />}
                    {model && (
                        <>
                            {slide.decor !== 'sunrise' && <CallWaves color="rgba(255,255,255,0.5)" size={100} />}
                            <Model name={model} size={model === 'trophy' ? 56 : 64} d={340} />
                        </>
                    )}
                </Visual>
            </Frame>
        </>
    );
}

function BigNumber({ value, theme, active, max = 18, decimals = 0, suffix = '' }) {
    const current = useCountUp(Number(value) || 0, { active });
    const finalText = decimals ? `${formatDecimal(value, decimals)}${suffix}` : `${formatInt(value)}${suffix}`;
    const text = decimals ? `${formatDecimal(current, decimals)}${suffix}` : `${formatInt(current)}${suffix}`;
    return (
        <span className="yr-display yr-num block whitespace-nowrap" style={{ color: theme.num, fontSize: numberSize(finalText, max) }}>
            {text}
        </span>
    );
}

function Chips({ chips, theme, d, order }) {
    if (!chips || !chips.length) return null;
    return (
        <In d={d} order={order} className="yr-chips flex flex-wrap" style={{ gap: u(2.4), marginTop: u(3) }}>
            {chips.map((chip) => (
                <span key={chip} className="rounded-full font-semibold"
                      style={{ backgroundColor: theme.plate, color: theme.fg, fontSize: u(3.8), padding: `${u(2)} ${u(4)}` }}>
                    {chip}
                </span>
            ))}
        </In>
    );
}

/* Крупное число по центру (как минуты в образце) — одинаково в карточке и на широкой сцене. */
function NumberSlide({ slide, theme, active }) {
    return (
        <>
            <CenterCircle size={96} top={`calc(46% - ${u(48)})`} color={theme.plate} d={80} />
            {slide.model || slide.id === 'talk-minutes' || slide.id === 'team-minutes' ? (
                <Model name={slide.model || 'spheres'} size={slide.model ? 34 : 30} d={700} sparkles={false} className="!absolute" style={{ right: u(-3), top: u(15) }} />
            ) : (
                <Pattern cols={2} rows={2} color={theme.num} animated baseDelay={600} from="tr" style={{ width: u(20), right: u(-8), top: u(16), opacity: 0.9 }} />
            )}
            <Frame>
                <Lead theme={theme} d={140} order={1}>{slide.lead}</Lead>
                <In d={300} order={2}><BigNumber value={slide.value} theme={theme} active={active} decimals={Number.isInteger(Number(slide.value)) ? 0 : 1} /></In>
                <In d={480} order={3} className="yr-display" style={{ color: theme.fg, fontSize: u(8) }}>{slide.unit}</In>
                <Chips chips={slide.chips} theme={theme} d={720} order={4} />
                <Note theme={theme} d={920} order={5}>{slide.note}</Note>
            </Frame>
        </>
    );
}

/* Сколько суток шли бы разговоры: круги — дни года, закрашены прожитые на связи. */
function YearDotsSlide({ slide, theme }) {
    const perRow = slide.perRow || 21;
    const rows = Math.ceil(slide.total / perRow);
    const filled = Math.min(slide.filled, slide.total);
    const step = Math.min(40, 1700 / Math.max(1, filled));
    const dots = [];
    for (let index = 0; index < slide.total; index += 1) {
        const on = index < filled;
        dots.push(
            <circle key={index} cx={(index % perRow) + 0.5} cy={Math.floor(index / perRow) + 0.5} r={0.4} fill={on ? theme.num : theme.idle}
                    className={on ? 'yr-pop' : undefined} style={on ? { '--d': `${640 + index * step}ms` } : undefined} />,
        );
    }
    return (
        <Frame split>
            <Text>
                <Lead theme={theme} d={120} order={1}>{slide.lead}</Lead>
                <In d={260} order={2} className="flex items-baseline" style={{ gap: u(2.5) }}>
                    <span className="yr-display yr-num" style={{ color: theme.num, fontSize: u(17) }}>{slide.valueText}</span>
                    <span className="yr-display" style={{ color: theme.fg, fontSize: u(9) }}>{slide.unit}</span>
                </In>
                <In d={400} order={3} className="yr-display" style={{ color: theme.fg, fontSize: u(6.2) }}>{slide.tail}</In>
                <Note theme={theme} d={820} order={5}>{slide.note}</Note>
            </Text>
            <Visual order={4}>
                <In soft d={460}>
                    <svg aria-hidden="true" viewBox={`0 0 ${perRow} ${rows}`} className="block" style={{ width: perRow > 10 ? u(74) : u(56) }}>{dots}</svg>
                </In>
            </Visual>
        </Frame>
    );
}

/* Самый загруженный день — листок отрывного календаря (на оранжевом фоне шапка листка синяя). */
function PeakSlide({ slide, theme }) {
    const [year, month, day] = String(slide.date).split('-').map(Number);
    const monthTitle = new Date(Date.UTC(year, month - 1, 1)).toLocaleString('ru-RU', { month: 'long', timeZone: 'UTC' });
    const band = theme.bg === '#FF8C19' ? '#0C3BA3' : '#FF8C19';
    return (
        <>
            <Pattern cols={3} rows={2} color="#FFFFFF" outline animated baseDelay={700} style={{ width: u(44), left: u(-8), bottom: u(-6), opacity: 0.4 }} />
            <Frame split>
                <Text>
                    <Lead theme={theme} d={120} order={1}>{slide.lead}</Lead>
                    <In d={820} order={3} className="yr-display" style={{ color: theme.fg, fontSize: u(7.4), marginTop: u(2) }}>{slide.dayText}</In>
                    <Note theme={theme} d={980} order={4}>{slide.note}</Note>
                </Text>
                <Visual order={2}>
                    <div className="yr-flip overflow-hidden bg-white text-center shadow-[0_18px_50px_rgba(0,0,0,0.22)]"
                         style={{ '--d': '260ms', width: u(56), borderRadius: u(6) }}>
                        <div className="yr-display" style={{ backgroundColor: band, color: '#FFFFFF', fontSize: u(5.4), padding: `${u(3)} 0` }}>{monthTitle}</div>
                        <div className="yr-display yr-num" style={{ color: '#0C3BA3', fontSize: u(27), lineHeight: 1.12 }}>{day}</div>
                        <div className="font-semibold" style={{ color: '#426DCC', fontSize: u(4.4), paddingBottom: u(4) }}>{slide.weekday}</div>
                    </div>
                </Visual>
            </Frame>
        </>
    );
}

/* Год по месяцам: столбики из кругов, лучший месяц — цветом акцента. */
function MonthsSlide({ slide, theme }) {
    const levels = 8;
    const max = Math.max(1, ...slide.months);
    return (
        <Frame split>
            <Text>
                <Lead theme={theme} d={120} order={1}>{slide.lead}</Lead>
                <In d={260} order={2} className="yr-display" style={{ color: theme.accent, fontSize: u(15) }}>{slide.title}</In>
                <Note theme={theme} d={1400} order={4}>{slide.note}</Note>
            </Text>
            <Visual order={3}>
                <div className="flex items-end justify-center" style={{ gap: u(1.6), marginTop: u(3) }}>
                    {slide.months.map((value, month) => {
                        const lit = value > 0 ? Math.max(1, Math.round((value / max) * levels)) : 0;
                        const best = month === slide.best;
                        return (
                            <div key={month} className="flex flex-col items-center" style={{ gap: u(1.2) }}>
                                <svg aria-hidden="true" viewBox={`0 0 2 ${levels * 2.3}`} style={{ width: u(5.6) }}>
                                    {Array.from({ length: levels }, (_, level) => {
                                        const on = level < lit;
                                        return (
                                            <circle key={level} cx="1" cy={(levels - 1 - level) * 2.3 + 1} r="1"
                                                    fill={on ? (best ? theme.accent : '#FFFFFF') : theme.idle}
                                                    className={on ? 'yr-rise' : undefined}
                                                    style={on ? { '--d': `${480 + month * 80 + level * 55}ms` } : undefined} />
                                        );
                                    })}
                                </svg>
                                <span className="font-semibold" style={{ color: best ? theme.accent : theme.sub, fontSize: u(3.4) }}>{MONTH_LETTERS[month]}</span>
                            </div>
                        );
                    })}
                </div>
            </Visual>
        </Frame>
    );
}

function ShiftsSlide({ slide, theme, active }) {
    return (
        <>
            <Pattern cols={4} rows={1} color="rgba(255,255,255,0.5)" animated baseDelay={1000} style={{ width: u(52), right: u(-8), bottom: u(-7) }} />
            <Frame split>
                <Text>
                    <Lead theme={theme} d={120} order={1}>{slide.lead}</Lead>
                    <In d={260} order={2} className="flex items-baseline" style={{ gap: u(2.5) }}>
                        <BigNumber value={slide.value} theme={theme} active={active} max={17} />
                        <span className="yr-display" style={{ color: theme.fg, fontSize: u(9) }}>{slide.unit}</span>
                    </In>
                    {slide.note && <In d={400} order={3} className="font-semibold" style={{ color: theme.sub, fontSize: u(4) }}>{slide.note}</In>}
                </Text>
                <Visual order={4} className="flex-col" style={{ width: '100%' }}>
                    <div className="flex w-full flex-col" style={{ gap: u(2.4) }}>
                        {slide.rows.map((row, index) => (
                            <In key={row.text} d={560 + index * 140} className="flex items-center text-left"
                                style={{ backgroundColor: theme.plate, gap: u(3.4), borderRadius: u(5), padding: `${u(3)} ${u(4.5)}` }}>
                                <span className="yr-display yr-num shrink-0" style={{ color: theme.num, fontSize: u(7) }}>{row.value}</span>
                                <span className="font-semibold" style={{ color: theme.fg, fontSize: u(3.9), lineHeight: 1.25 }}>{row.text}</span>
                            </In>
                        ))}
                    </div>
                    {slide.weekday !== null && slide.weekday !== undefined && (
                        <>
                            <div className="flex justify-center" style={{ gap: u(2), marginTop: u(6) }}>
                                {WEEKDAY_SHORT.map((label, index) => {
                                    const favorite = index === slide.weekday;
                                    return (
                                        <div key={label} className="yr-pop" style={{ '--d': `${900 + index * 70}ms` }}>
                                            <div className={`grid place-items-center rounded-full font-semibold ${favorite ? 'yr-breathe' : ''}`}
                                                 style={{ width: u(10.4), height: u(10.4), fontSize: u(3.5),
                                                          backgroundColor: favorite ? theme.num : 'transparent',
                                                          color: favorite ? '#FFFFFF' : theme.fg,
                                                          boxShadow: favorite ? 'none' : `inset 0 0 0 ${u(0.45)} ${theme.idle}` }}>
                                                {label}
                                            </div>
                                        </div>
                                    );
                                })}
                            </div>
                            <In d={1400} className="font-semibold" style={{ color: theme.fg, fontSize: u(4.2), marginTop: u(3) }}>{slide.weekdayText}</In>
                        </>
                    )}
                </Visual>
            </Frame>
        </>
    );
}

function Ring({ theme, active, value, max = 100, children, size = 62 }) {
    const [drawn, setDrawn] = useState(false);
    useEffect(() => {
        if (!active) return undefined;
        const timer = setTimeout(() => setDrawn(true), 420);
        return () => clearTimeout(timer);
    }, [active]);
    const radius = 42;
    const length = 2 * Math.PI * radius;
    const share = Math.max(0, Math.min(max, Number(value) || 0)) / max;
    return (
        <In soft d={340} className="relative" style={{ width: u(size), height: u(size) }}>
            <svg aria-hidden="true" viewBox="0 0 100 100" className="absolute inset-0 -rotate-90">
                <circle cx="50" cy="50" r={radius} fill="none" stroke={theme.idle} strokeWidth="8" />
                <circle cx="50" cy="50" r={radius} fill="none" stroke={theme.accent} strokeWidth="8" strokeLinecap="round"
                        className="yr-ring-draw" strokeDasharray={length} strokeDashoffset={drawn ? length * (1 - share) : length} />
            </svg>
            <div className="absolute inset-0 flex flex-col items-center justify-center">{children}</div>
        </In>
    );
}

function QualitySlide({ slide, theme, active }) {
    return (
        <>
            <Pattern cols={3} rows={2} color={theme.idle} animated baseDelay={600} style={{ width: u(50), right: u(-12), bottom: u(-8) }} />
            <Frame split>
                <Text>
                    <Lead theme={theme} d={120} order={1}>{slide.lead}</Lead>
                    <In d={240} order={2} className="yr-display" style={{ color: theme.fg, fontSize: u(10) }}>{slide.countText}</In>
                    <Note theme={theme} d={1000} order={4}>{slide.note}</Note>
                </Text>
                <Visual order={3}>
                    <Ring theme={theme} active={active} value={slide.value}>
                        <BigNumber value={slide.value} theme={theme} active={active} max={14} decimals={1} suffix="%" />
                        <span className="font-semibold" style={{ color: theme.sub, fontSize: u(3.8) }}>средняя оценка</span>
                    </Ring>
                </Visual>
            </Frame>
        </>
    );
}

/* Скорость ответа чат-менеджера: секундомер (пиксельный) и само время крупно. */
function SpeedSlide({ slide, theme, active }) {
    const seconds = Number(slide.seconds) || 0;
    const current = useCountUp(seconds, { active, duration: 1600 });
    const big = seconds < 60 ? formatInt(current) : formatDuration(current);
    const unit = seconds < 60 ? plural(seconds, ['секунду', 'секунды', 'секунд']) : '';
    return (
        <>
            <Pattern cols={2} rows={2} color="rgba(255,255,255,0.3)" outline animated baseDelay={600} from="tr" style={{ width: u(26), right: u(-8), top: u(18) }} />
            <Frame split>
                <Text>
                    <Lead theme={theme} d={120} order={1}>{slide.lead}</Lead>
                    <In d={280} order={2} className="flex items-baseline" style={{ gap: u(2.5) }}>
                        <span className="yr-display yr-num whitespace-nowrap" style={{ color: theme.num, fontSize: seconds < 60 ? u(19) : u(13) }}>{big}</span>
                        {unit && <span className="yr-display" style={{ color: theme.fg, fontSize: u(8) }}>{unit}</span>}
                    </In>
                    <Note theme={theme} d={900} order={4}>{slide.note}</Note>
                </Text>
                <Visual order={3}>
                    <CallWaves color="rgba(255,255,255,0.45)" size={92} />
                    <Model name="stopwatch" size={52} d={360} />
                </Visual>
            </Frame>
        </>
    );
}

/* Оценка клиентов: пять звёзд заполняются по очереди, последняя — долей. */
function StarShape({ fill, empty, share, delay, size }) {
    const id = useMemo(() => `yr-star-${Math.random().toString(36).slice(2, 9)}`, []);
    const path = 'M12 1.8l3.1 6.6 7.1.9-5.2 4.9 1.3 7.1L12 17.9l-6.3 3.4 1.3-7.1L1.8 9.3l7.1-.9z';
    return (
        <svg viewBox="0 0 24 24" aria-hidden="true" className="yr-pop" style={{ width: u(size), height: u(size), '--d': `${delay}ms` }}>
            <defs>
                <linearGradient id={id}>
                    <stop offset={`${share * 100}%`} stopColor={fill} />
                    <stop offset={`${share * 100}%`} stopColor={empty} />
                </linearGradient>
            </defs>
            <path d={path} fill={`url(#${id})`} strokeLinejoin="round" />
        </svg>
    );
}

function RatingSlide({ slide, theme, active }) {
    const scale = slide.scale || 5;
    const stars = scale === 5 ? Number(slide.value) || 0 : ((Number(slide.value) || 0) / scale) * 5;
    return (
        <>
            <Pattern cols={3} rows={2} color={theme.idle} animated baseDelay={600} style={{ width: u(50), left: u(-12), bottom: u(-8) }} />
            <Frame split>
                <Text>
                    <Lead theme={theme} d={120} order={1}>{slide.lead}</Lead>
                    <In d={260} order={2} className="flex items-baseline" style={{ gap: u(2.5) }}>
                        <BigNumber value={slide.value} theme={theme} active={active} max={19} decimals={scale === 5 ? 2 : 1} />
                        <span className="yr-display" style={{ color: theme.fg, fontSize: u(8) }}>из {scale}</span>
                    </In>
                    <In d={400} order={3} className="font-semibold" style={{ color: theme.sub, fontSize: u(4.2) }}>{slide.countText}</In>
                    <Note theme={theme} d={1200} order={5}>{slide.note}</Note>
                </Text>
                <Visual order={4}>
                    <div className="flex" style={{ gap: u(1.6) }}>
                        {[0, 1, 2, 3, 4].map((index) => (
                            <StarShape key={index} fill={theme.accent} empty={theme.idle} size={14.5}
                                       share={Math.max(0, Math.min(1, stars - index))} delay={500 + index * 160} />
                        ))}
                    </div>
                </Visual>
            </Frame>
        </>
    );
}

/* Команда СВ: кружки с инициалами — каждый человек, кто был в команде за год. */
function TeamSlide({ slide, theme, active }) {
    const people = slide.initials || [];
    const cols = people.length > 24 ? 8 : people.length > 12 ? 6 : 4;
    return (
        <Frame split>
            <Text>
                <Lead theme={theme} d={120} order={1}>{slide.lead}</Lead>
                <In d={260} order={2} className="flex items-baseline" style={{ gap: u(2.5) }}>
                    <BigNumber value={slide.value} theme={theme} active={active} max={19} />
                    <span className="yr-display" style={{ color: theme.fg, fontSize: u(8) }}>{slide.unit}</span>
                </In>
                <Note theme={theme} d={1100} order={4}>{slide.note}</Note>
            </Text>
            <Visual order={3}>
                <div className="grid" style={{ gridTemplateColumns: `repeat(${cols}, 1fr)`, gap: u(1.8), width: u(Math.min(88, cols * 13)) }}>
                    {people.map((letters, index) => (
                        <div key={`${letters}-${index}`} className="yr-pop" style={{ '--d': `${420 + index * Math.min(60, 1400 / Math.max(1, people.length))}ms` }}>
                            <div className="yr-display grid aspect-square place-items-center rounded-full"
                                 style={{ backgroundColor: index % 3 === 0 ? theme.accent : '#FFFFFF',
                                          color: index % 3 === 0 && theme.accent === '#0C3BA3' ? '#FFFFFF' : '#0C3BA3', fontSize: u(cols > 6 ? 3.4 : 4.2) }}>
                                {letters}
                            </div>
                        </div>
                    ))}
                </div>
            </Visual>
        </Frame>
    );
}

/* Звезда команды СВ: оранжевый круг со звездой, конфетти и имя. */
function StarSlide({ slide, theme }) {
    return (
        <Frame split>
            <Text>
                <In d={120} order={1} className="yr-display" style={{ color: theme.fg, fontSize: u(8.4) }}>{slide.lead}</In>
                <In d={1000} order={3} className="yr-display" style={{ color: theme.accent, fontSize: slide.title.length > 18 ? u(8.4) : u(10), marginTop: u(3) }}>{slide.title}</In>
                <In d={1200} order={4} className="font-semibold" style={{ color: theme.sub, fontSize: u(4.3), lineHeight: 1.4 }}>{slide.reason}</In>
            </Text>
            <Visual order={2} style={{ margin: `${u(4)} 0` }}>
                <Medal theme={theme} Icon={Star} />
            </Visual>
        </Frame>
    );
}

/* Конфетти из кругов фирменных цветов — расходятся от образа. Разброс детерминированный: без Math.random,
 * чтобы перерисовка не меняла картинку. */
function Confetti() {
    const pieces = useMemo(() => {
        const colors = ['#FF8C19', '#FFFFFF', '#82A6F6', '#FFE299', '#FEB076'];
        return Array.from({ length: 30 }, (_, index) => {
            const angle = (index / 30) * Math.PI * 2 + (index % 3) * 0.21;
            const distance = 34 + ((index * 37) % 26);
            return {
                key: index, color: colors[index % colors.length], size: 1.6 + ((index * 13) % 5) * 0.6,
                x: u((Math.cos(angle) * distance).toFixed(1)), y: u((Math.sin(angle) * distance).toFixed(1)),
                delay: 760 + (index % 6) * 40,
            };
        });
    }, []);
    return (
        <div aria-hidden="true" className="pointer-events-none absolute left-1/2 top-1/2">
            {pieces.map((piece) => (
                <span key={piece.key} className="yr-confetti absolute rounded-full"
                      style={{ width: u(piece.size), height: u(piece.size), marginLeft: u(-piece.size / 2), marginTop: u(-piece.size / 2),
                               backgroundColor: piece.color, '--cx': piece.x, '--cy': piece.y, '--d': `${piece.delay}ms` }} />
            ))}
        </div>
    );
}

function Medal({ theme, Icon }) {
    return (
        <div className="relative grid place-items-center" style={{ width: u(58), height: u(58) }}>
            <CallWaves color="rgba(255,255,255,0.5)" size={104} />
            <div className="yr-pop grid place-items-center rounded-full shadow-[0_24px_60px_rgba(0,0,0,0.25)]"
                 style={{ '--d': '600ms', width: u(50), height: u(50), backgroundColor: theme.accent }}>
                <Icon aria-hidden="true" strokeWidth={1.8} color="#FFFFFF" style={{ width: u(24), height: u(24) }} />
            </div>
            <Confetti />
        </div>
    );
}

function ArchetypeSlide({ slide, theme }) {
    const Icon = ARCHETYPE_ICONS[slide.icon] || ShieldCheck;
    const cut = slide.lead.lastIndexOf(' ');
    return (
        <Frame split>
            <Text>
                {/* «Кто вы / в 2026-м?» — хвост с годом не рвётся (на дефисе браузер перенёс бы «м?» отдельно). */}
                <In d={120} order={1} className="yr-display" style={{ color: theme.fg, fontSize: u(8.4) }}>
                    {slide.lead.slice(0, cut)}{' '}
                    <span className="whitespace-nowrap">{slide.lead.slice(cut + 1)}</span>
                </In>
                <In d={1050} order={3} className="yr-display" style={{ color: theme.fg, fontSize: slide.title.length > 14 ? u(9) : u(11), marginTop: u(3) }}>
                    {slide.title}
                </In>
                <In d={1250} order={4} className="font-semibold" style={{ color: theme.sub, fontSize: u(4.3), lineHeight: 1.4 }}>{slide.reason}</In>
            </Text>
            <Visual order={2} style={{ margin: `${u(4)} 0` }}>
                <Medal theme={theme} Icon={Icon} />
            </Visual>
        </Frame>
    );
}

function SummarySlide({ slide, theme, onSave, onReplay, saving }) {
    return (
        <>
            <Pattern cols={6} rows={1} color={theme.accent} animated baseDelay={800} style={{ width: u(150), left: u(-6), bottom: u(-12) }} />
            <Frame split>
                <Text>
                    <In d={120} order={1} className="font-semibold" style={{ color: theme.sub, fontSize: u(4.4) }}>В {slide.year} году вы:</In>
                    <In d={240} order={2} className="yr-display" style={{ color: theme.accent, fontSize: slide.archetype.length > 14 ? u(9) : u(11) }}>{slide.archetype}</In>
                    {slide.name && <In d={360} order={3} className="font-semibold" style={{ color: theme.sub, fontSize: u(4) }}>{slide.name}</In>}
                    <In d={1000} order={5} className="flex w-full flex-col" style={{ gap: u(2.6), marginTop: u(3), maxWidth: u(86) }}>
                        <button type="button" data-yr-control onClick={onSave} disabled={saving}
                                className="yr-chrome-btn flex items-center justify-center rounded-full bg-white font-semibold disabled:opacity-70"
                                style={{ color: theme.bg, fontSize: u(4.2), gap: u(2), padding: `${u(3.6)} ${u(6)}` }}>
                            <Download aria-hidden="true" style={{ width: u(5), height: u(5) }} />
                            {saving ? 'Готовим картинку…' : 'Сохранить картинку'}
                        </button>
                        <button type="button" data-yr-control onClick={onReplay}
                                className="yr-chrome-btn flex items-center justify-center rounded-full font-semibold"
                                style={{ color: theme.fg, fontSize: u(4), gap: u(2), backgroundColor: theme.plate, padding: `${u(3.2)} ${u(6)}` }}>
                            <RotateCcw aria-hidden="true" style={{ width: u(4.4), height: u(4.4) }} />
                            Смотреть сначала
                        </button>
                    </In>
                </Text>
                <Visual order={4} className="w-full">
                    <div className="grid w-full grid-cols-2" style={{ gap: u(2.6), maxWidth: u(96) }}>
                        {slide.tiles.map((tile, index) => (
                            <In key={tile.text} d={480 + index * 110} className="text-left" style={{ backgroundColor: theme.plate, borderRadius: u(5), padding: `${u(3.6)} ${u(4)}` }}>
                                <div className="yr-display yr-num whitespace-nowrap" style={{ color: theme.fg, fontSize: tile.value.length > 8 ? u(5.2) : tile.value.length > 6 ? u(6.2) : u(7.6) }}>{tile.value}</div>
                                <div className="font-semibold" style={{ color: theme.sub, fontSize: u(3.5), lineHeight: 1.25, marginTop: u(1) }}>{tile.text}</div>
                            </In>
                        ))}
                    </div>
                </Visual>
            </Frame>
        </>
    );
}

function EmptySlide({ slide, theme, onClose }) {
    return (
        <>
            <Pattern cols={4} rows={2} color={theme.accent} animated style={{ width: u(78), right: u(-14), bottom: u(-9) }} />
            <Frame>
                <In d={120} className="yr-display" style={{ color: theme.fg, fontSize: u(9) }}>Итоги {slide.year || ''} ещё впереди</In>
                <In d={260} className="font-semibold" style={{ color: theme.sub, fontSize: u(4.4), lineHeight: 1.4 }}>
                    Они появятся, когда в «Учёте часов» наберётся ваша работа за год.
                </In>
                <In d={400} style={{ marginTop: u(5) }}>
                    <button type="button" data-yr-control onClick={onClose}
                            className="yr-chrome-btn flex items-center rounded-full bg-white font-semibold"
                            style={{ color: theme.bg, fontSize: u(4.2), gap: u(2), padding: `${u(3.4)} ${u(7)}` }}>
                        <X aria-hidden="true" style={{ width: u(4.6), height: u(4.6) }} />
                        Закрыть
                    </button>
                </In>
            </Frame>
        </>
    );
}

const SLIDES = {
    hello: HelloSlide, badge: BadgeSlide, chapter: ChapterSlide, number: NumberSlide, yearDots: YearDotsSlide,
    peak: PeakSlide, months: MonthsSlide, shifts: ShiftsSlide, quality: QualitySlide, archetype: ArchetypeSlide,
    summary: SummarySlide, empty: EmptySlide, speed: SpeedSlide, rating: RatingSlide, team: TeamSlide, star: StarSlide,
};

export function SlideBody(props) {
    const Component = SLIDES[props.slide.kind];
    return Component ? <Component {...props} /> : null;
}
