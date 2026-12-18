import React from 'react';
import { createPortal } from 'react-dom';
import useIsMobileShell from '../common/useIsMobileShell';
import useScreenBackGesture from '../common/useScreenBackGesture';
import { windowResizeMotion } from '../../utils/windowResize';

/* Сколько экран уезжает вправо при закрытии. Дублируется в mobile-shell.css
   (анимация otp-screen-out) — равенство сторожит тест: разойдясь, они дадут
   либо обрубленную анимацию, либо застывший на кадр пустой экран. */
export const SCREEN_LEAVE_MS = 300;

/* Сколько окно гаснет при закрытии на компьютере — столько же, сколько анимация
   window-out в tailwind.config.cjs (равенство сторожит тест). Мгновенное
   исчезновение читалось как рывок; уход короче прихода, ждать он не заставляет. */
export const WINDOW_LEAVE_MS = 200;

/* «Уменьшить движение» в системе: окно снимается сразу, без анимации ухода. */
export const prefersReducedMotion = () => {
    try {
        return Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);
    } catch {
        return false;
    }
};

/*
 * Общие iOS / macOS примитивы дизайн-системы.
 * Извлечено из SurveysView, чтобы переиспользовать в разделе «Отделы» и далее.
 * Аккуратно, корпоративно: палитра slate, ring-1 бордеры, мягкие тени,
 * backdrop-blur хедеры/футеры модалок, SF Pro.
 */

export const APPLE_FONT =
    '-apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", system-ui, sans-serif';

/* Замер до отрисовки нужен только в браузере, а на сервере useLayoutEffect
   выполниться не может — React пишет об этом предупреждение на КАЖДЫЙ рендер.
   В портале серверного рендера нет, зато есть тесты (react-dom/server), и там
   предупреждение забивало вывод, пряча настоящие ошибки. */
const useIsoLayoutEffect = typeof window === 'undefined' ? React.useEffect : React.useLayoutEffect;

/*
 * Моторика оверлеев портала — единый набор для всех модалок раздела.
 *
 * Тайминги сняты с оригинальной вики (frontend/src/components/search-modal.tsx):
 * панель там въезжала за 0.12 с ease-out, выпадашка — за 0.15 с со сдвигом
 * y:10 и scale 0.99. Кривая 0.16/1/0.3/1 — та самая «.animate-scaleUp» из
 * globals.css оригинала, узаконенная там как кривая раскрытия модалки: быстрый
 * старт, мягкое приземление, характер macOS.
 *
 * Выход короче входа: закрытие не должно заставлять ждать.
 *
 * Затемнение и панель — РАЗНЫЕ слои. Если навесить прозрачность на общий
 * корень, opacity родителя перемножится с потомками и панель будет выцветать
 * вместе с фоном: получится не раскрытие, а общее проявление. В оригинале
 * backdrop тоже отдельный motion-слой.
 */
/* Именованные варианты, а не инлайновые объекты: только с именами
   onAnimationComplete получает строку и вход можно отличить от выхода
   (по завершении входа мы ставим фокус в поле поиска). */
export const IOS_MODAL_MOTION = {
    backdrop: {
        initial: 'hidden',
        animate: 'visible',
        exit: 'hidden',
        variants: {
            hidden: { opacity: 0, transition: { duration: 0.12, ease: 'easeIn' } },
            visible: { opacity: 1, transition: { duration: 0.18, ease: 'easeOut' } },
        },
    },
    panel: {
        initial: 'hidden',
        animate: 'visible',
        exit: 'hidden',
        variants: {
            hidden: {
                opacity: 0, scale: 0.98, y: 8,
                transition: { duration: 0.12, ease: 'easeIn' },
            },
            visible: {
                opacity: 1, scale: 1, y: 0,
                transition: { duration: 0.16, ease: [0.16, 1, 0.3, 1] },
            },
        },
    },
};

/* prefers-reduced-motion: CSS-переходы глушит правило в теме, но framer пишет
   инлайновые стили через rAF и под это правило не подпадает — нужен свой
   набор с нулевой длительностью. Имена вариантов те же, чтобы код компонента
   не разветвлялся. */
export const IOS_MODAL_MOTION_REDUCED = {
    backdrop: {
        initial: 'hidden',
        animate: 'visible',
        exit: 'hidden',
        variants: {
            hidden: { opacity: 0, transition: { duration: 0 } },
            visible: { opacity: 1, transition: { duration: 0 } },
        },
    },
    panel: {
        initial: 'hidden',
        animate: 'visible',
        exit: 'hidden',
        variants: {
            hidden: { opacity: 0, transition: { duration: 0 } },
            visible: { opacity: 1, transition: { duration: 0 } },
        },
    },
};

// Заполненное поле в стиле iOS «grouped form».
export const iosInput =
    'w-full px-3.5 py-2.5 text-[14px] rounded-xl bg-slate-100 border-0 text-slate-900 placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-blue-500/70 focus:bg-white transition';

export const iosCard =
    'rounded-2xl bg-white ring-1 ring-slate-200/70 shadow-[0_1px_2px_rgba(15,23,42,0.04)]';

export const iosGroupLabel =
    'px-1 text-[11px] font-semibold uppercase tracking-wider text-slate-500';

export const iosBtnPrimary =
    'inline-flex items-center justify-center gap-2 rounded-xl bg-blue-600 px-4 py-2.5 text-[13.5px] font-semibold text-white shadow-sm transition-all hover:bg-blue-700 active:scale-[0.98] disabled:opacity-50 disabled:cursor-not-allowed';

export const iosBtnSecondary =
    'inline-flex items-center justify-center gap-2 rounded-xl bg-slate-100 px-4 py-2.5 text-[13.5px] font-semibold text-slate-600 transition-all hover:bg-slate-200 active:scale-[0.98] disabled:opacity-50';

export const iosBtnGhost =
    'inline-flex items-center justify-center gap-1.5 rounded-xl px-3 py-2 text-[13px] font-medium text-slate-500 transition-all hover:bg-slate-100 active:scale-[0.98]';

export const IosToggle = ({ checked, onChange, disabled = false, ariaLabel }) => (
    <button
        type="button"
        role="switch"
        aria-checked={!!checked}
        aria-label={ariaLabel}
        disabled={disabled}
        onClick={() => { if (!disabled) onChange(!checked); }}
        className={`relative inline-flex h-[26px] w-[44px] shrink-0 items-center rounded-full transition-colors duration-200 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/60 ${
            checked ? 'bg-emerald-500' : 'bg-slate-300'
        } ${disabled ? 'opacity-50 cursor-not-allowed' : 'cursor-pointer'}`}
    >
        <span
            className={`inline-block h-[22px] w-[22px] transform rounded-full bg-white shadow-md transition-transform duration-200 ${
                checked ? 'translate-x-[20px]' : 'translate-x-[2px]'
            }`}
        />
    </button>
);

export const IosSection = ({ title, hint, children, right = null }) => (
    <section className="space-y-1.5">
        {(title || right) && (
            <div className="flex items-end justify-between gap-2">
                {title ? <div className={iosGroupLabel}>{title}</div> : <span />}
                {right}
            </div>
        )}
        <div className={`${iosCard} p-4 space-y-3`}>
            {children}
        </div>
        {hint && <div className="px-1 text-[11px] text-slate-500">{hint}</div>}
    </section>
);

/**
 * Подсказка «i»: пояснение, которое нужно один раз, а место занимает всегда.
 *
 * Открывается и по наведению, и по клику — не для симметрии: на телефоне
 * наведения не существует вовсе, и подсказка, живущая только на hover, там
 * недоступна. Закрывается по уходу мыши, повторному клику и Escape.
 *
 * Тёмный пузырёк на светлой карточке выбран намеренно: белая подсказка поверх
 * белой карточки читается как часть содержимого, а не как всплывающее пояснение.
 */
/* onDark — «i» на тёмном фоне (видоискатель сканера документа): серый кружок
   светлых карточек там читался как пятно. */
export const IosHint = ({ text, label = 'Подробнее', align = 'left', onDark = false }) => {
    // Наведение и клик — разные состояния, а не одно. Пока они делили один флаг,
    // клик по «i» ГАСИЛ подсказку: мышь уже открыла её наведением, а клик
    // переключал в закрытое. На мыши это выглядело как «кнопка не работает»,
    // на тач-экране подсказка не закреплялась. Теперь клик закрепляет.
    const [hover, setHover] = React.useState(false);
    const [pinned, setPinned] = React.useState(false);
    const [up, setUp] = React.useState(false);
    const [shift, setShift] = React.useState(0);
    const btnRef = React.useRef(null);
    const tipRef = React.useRef(null);
    const open = hover || pinned;

    /* Пузырёк раскрывается ВВЕРХ, когда снизу его нечем показать.
     *
     * Замер в модалке импорта (1280×800, 1366×768, 1024×640): у «i» последней
     * строки формы из 95 пикселей подсказки видно 24 — остальное съедала
     * прокручиваемая область тела модалки. Прокруткой это достаётся, но
     * пояснение, ради которого «i» и заведена, при первом же наведении
     * оказывалось наполовину за краем.
     *
     * Отсчитываем не от окна, а от БЛИЖАЙШЕГО прокручиваемого предка: режет
     * именно он, и на телефоне (390×844) той же строке места хватает — там
     * переворачивать нечего. Меряем настоящую высоту пузырька в
     * useLayoutEffect, то есть до отрисовки: текст у подсказок разной длины, а
     * подстановка «примерно ста пикселей» ошибается ровно на длинных.
     */
    useIsoLayoutEffect(() => {
        if (!open) return;
        const anchor = btnRef.current;
        const tip = tipRef.current;
        if (!anchor || !tip) return;
        let box = anchor.parentElement;
        while (box && !/(auto|scroll)/.test(window.getComputedStyle(box).overflowY)) {
            box = box.parentElement;
        }
        const rect = anchor.getBoundingClientRect();
        const floor = Math.min(window.innerHeight,
                               box ? box.getBoundingClientRect().bottom : Infinity);
        const ceiling = Math.max(0, box ? box.getBoundingClientRect().top : 0);
        const need = tip.offsetHeight + 30;
        setUp(floor - rect.bottom < need && rect.top - ceiling >= need);
        // По горизонтали — тот же предок: пузырёк шириной w-64 у «i» в правой колонке формы вылезал за
        // край модалки, а на телефоне — за край экрана (16.10.2026, «Звонков в минуту» автоинформатора).
        // Сдвигаем внутрь с отступом 8 px; shift — сдвиг прошлого открытия, он уже в разметке — вычитаем.
        const tipRect = tip.getBoundingClientRect();
        const boxRect = box ? box.getBoundingClientRect() : { left: 0, right: window.innerWidth };
        const minX = Math.max(0, boxRect.left) + 8;
        const maxX = Math.min(window.innerWidth, boxRect.right) - 8;
        const left = tipRect.left - shift;
        const right = tipRect.right - shift;
        let dx = 0;
        if (right > maxX) dx = maxX - right;
        if (left + dx < minX) dx = minX - left;
        setShift(Math.round(dx));
    }, [open]);

    return (
        <span
            className="relative inline-flex"
            onMouseEnter={() => setHover(true)}
            onMouseLeave={() => setHover(false)}
        >
            <button
                ref={btnRef}
                type="button"
                aria-label={label}
                aria-expanded={open}
                onClick={(event) => { event.preventDefault(); setPinned((v) => !v); }}
                onKeyDown={(event) => { if (event.key === 'Escape') setPinned(false); }}
                onBlur={() => setPinned(false)}
                className={`grid h-[18px] w-[18px] shrink-0 place-items-center rounded-full text-[11px] font-semibold leading-none transition focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/60 ${
                    onDark
                        ? 'bg-[rgba(255,255,255,0.16)] text-[rgba(255,255,255,0.85)] hover:bg-[rgba(255,255,255,0.28)]'
                        : 'bg-slate-200/70 text-slate-500 hover:bg-slate-300/80 hover:text-slate-700'
                }`}
            >
                i
            </button>
            {open && (
                <span
                    ref={tipRef}
                    role="tooltip"
                    className={`absolute z-30 w-64 rounded-xl bg-slate-900/95 px-3 py-2 text-[11.5px] font-normal leading-snug text-white shadow-lg backdrop-blur ${
                        up ? 'bottom-[24px]' : 'top-[24px]'
                    } ${align === 'right' ? 'right-0' : 'left-0'}`}
                    style={shift ? { transform: `translateX(${shift}px)` } : undefined}
                >
                    {text}
                </span>
            )}
        </span>
    );
};

/**
 * Пейджер: «6–10 из 96» слева, номера страниц справа.
 *
 * Жил внутри карточки сессий и оттуда не экспортировался. Со вторым местом,
 * которому понадобилось листание (таблицы «Аналитики» вики), выбор был из двух:
 * скопировать или вынести. Скопировать значило бы завести два пейджера с
 * одинаковым видом и разной вёрсткой — расходиться они начали бы с первой же
 * правки отступа.
 *
 * Окно из пяти номеров вокруг текущей страницы: десяток кнопок сам по себе шум.
 * Диапазон слева обязателен — без него «страница 3» не говорит, сколько строк
 * уже позади и сколько их всего.
 *
 * `unit` — существительное для screen reader'а («Предыдущие сессии»,
 * «Предыдущие строки»): стрелка без подписи для него просто «кнопка ›».
 */
export const IosPager = ({ page, pageCount, total, from, to, onPage, unit = 'строки' }) => {
    if (pageCount <= 1) return null;
    const numbers = [];
    const first = Math.max(1, Math.min(page - 2, pageCount - 4));
    for (let i = first; i < first + 5 && i <= pageCount; i += 1) numbers.push(i);

    const arrow = (dir, target, disabled) => (
        <button
            type="button"
            onClick={() => onPage(target)}
            disabled={disabled}
            className="grid h-7 w-7 place-items-center rounded-lg text-[15px] leading-none text-slate-500 transition hover:bg-slate-100 disabled:opacity-30"
            aria-label={dir === 'prev' ? `Предыдущие ${unit}` : `Следующие ${unit}`}
        >
            {dir === 'prev' ? '\u2039' : '\u203a'}
        </button>
    );

    return (
        <div className="flex items-center justify-between gap-3 px-1 pb-0.5">
            <span className="text-[12px] tabular-nums text-slate-500">{from}–{to} из {total}</span>
            <div className="flex items-center gap-0.5">
                {arrow('prev', page - 1, page <= 1)}
                {numbers.map((n) => (
                    <button
                        key={n}
                        type="button"
                        onClick={() => onPage(n)}
                        className={`h-7 min-w-[1.75rem] rounded-lg px-2 text-[13px] tabular-nums transition ${
                            n === page
                                ? 'bg-slate-900 font-medium text-white'
                                : 'text-slate-500 hover:bg-slate-100'
                        }`}
                    >
                        {n}
                    </button>
                ))}
                {arrow('next', page + 1, page >= pageCount)}
            </div>
        </div>
    );
};

/**
 * Сегментный контрол iOS: выбор одного из нескольких режимов.
 *
 * size='lg' — когда контрол работает панелью вкладок и должен читаться как
 * навигация, а не как мелкая настройка рядом с содержимым. Именно на этом
 * спотыкались в «Опросах»: вкладки были размером с подпись, и человек не
 * понимал, что по ним надо нажимать.
 *
 * options: [{ value, label, icon?, count? }]
 */
/* size: 'xs' — компактный переключатель режима в строке подписи поля (как
   маленький NSSegmentedControl в настройках macOS), 'md' — обычный, 'lg' — крупный.
   Именно 'xs', а не 'sm': 'sm' уже передают OLX, «Воронка ОП» и «Тренажёр», и
   раньше он рисовался как 'md' — занять его значило бы уменьшить их переключатели.

   slide — выбранный сегмент не перекрашивается на месте, а переезжает: белая
   плашка скользит от прежнего сегмента к новому, как у UISegmentedControl.
   Включается по месту (просьба владельца 13.10.2026 о переключателях статуса в
   окне заявки «Оплаты счетов» — «аккуратно и удобно, в стиле ios/macos»);
   остальные переключатели портала рисуются как раньше. Плашка — отдельный слой
   под кнопками; где встать, она узнаёт замером выбранной кнопки. До первого
   замера (и на сервере) выбранный сегмент красит себя сам, как без slide, —
   поэтому первого кадра «без выбора» не бывает. */
export const IosSegmented = ({ value, options = [], onChange, size = 'md', stretch = false, className = '', ariaLabel, slide = false }) => {
    const large = size === 'lg';
    const small = size === 'xs';
    const wide = stretch || large;
    const listRef = React.useRef(null);
    const [thumb, setThumb] = React.useState(null);
    const count = options.filter(Boolean).length;
    useIsoLayoutEffect(() => {
        const list = listRef.current;
        if (!slide || !list) return undefined;
        const read = () => {
            const active = list.querySelector('[aria-selected="true"]');
            setThumb((prev) => {
                if (!active) return null;
                const next = { left: active.offsetLeft, top: active.offsetTop, width: active.offsetWidth, height: active.offsetHeight };
                return prev && prev.left === next.left && prev.top === next.top && prev.width === next.width && prev.height === next.height
                    ? prev : next;
            });
        };
        read();
        if (typeof ResizeObserver !== 'function') return undefined;
        // Ширина сегментов меняется вместе с контролом: окно, шрифт, счётчик в подписи.
        const observer = new ResizeObserver(read);
        observer.observe(list);
        return () => observer.disconnect();
    }, [slide, value, count]);
    const sliding = slide && Boolean(thumb);
    const radius = large ? 'rounded-[9px]' : small ? 'rounded-[6px]' : 'rounded-[8px]';
    return (
        <div
            ref={listRef}
            role="tablist"
            aria-label={ariaLabel}
            className={`${wide ? 'flex w-full' : 'inline-flex'} ${slide ? 'relative ' : ''}${large ? 'gap-1 rounded-[12px] p-[4px]' : small ? 'rounded-[8px] p-[2px]' : 'rounded-[10px] p-[3px]'} bg-slate-100 ${className}`}
        >
            {sliding && (
                <span
                    aria-hidden="true"
                    data-segment-thumb
                    className={`pointer-events-none absolute left-0 top-0 ${radius} bg-white shadow-[0_1px_3px_rgba(15,23,42,0.10)] transition-[transform,width] duration-200 ease-[cubic-bezier(0.4,0,0.2,1)] motion-reduce:transition-none`}
                    style={{ width: thumb.width, height: thumb.height, transform: `translate(${thumb.left}px, ${thumb.top}px)` }}
                />
            )}
            {options.filter(Boolean).map((option) => {
                const active = option.value === value;
                return (
                    <button
                        key={option.value}
                        type="button"
                        role="tab"
                        aria-selected={active}
                        onClick={() => onChange?.(option.value)}
                        className={`relative inline-flex items-center justify-center gap-1.5 whitespace-nowrap transition-all active:scale-[0.98] ${
                            wide ? 'flex-1' : ''
                        } ${
                            large
                                ? 'rounded-[9px] px-3.5 py-2 text-[13.5px] font-semibold'
                                : small
                                    ? 'rounded-[6px] px-2 py-[3px] text-[11.5px] font-medium'
                                    : 'rounded-[8px] px-3 py-[5px] text-[12.5px] font-medium'
                        } ${
                            active
                                ? (sliding ? 'text-slate-900' : 'bg-white text-slate-900 shadow-[0_1px_3px_rgba(15,23,42,0.10)]')
                                : 'text-slate-500 hover:text-slate-800'
                        }`}
                    >
                        {option.icon}
                        <span>{option.label}</span>
                        {Number.isFinite(option.count) && option.count > 0 && (
                            <span className={`text-[11.5px] tabular-nums ${active ? 'text-slate-400' : 'text-slate-400'}`}>
                                {option.count}
                            </span>
                        )}
                    </button>
                );
            })}
        </div>
    );
};

const BADGE_TONES = {
    slate: 'bg-slate-100 text-slate-600',
    green: 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-100',
    red: 'bg-rose-50 text-rose-600 ring-1 ring-rose-100',
    blue: 'bg-blue-50 text-blue-700 ring-1 ring-blue-100',
    amber: 'bg-amber-50 text-amber-700 ring-1 ring-amber-100',
};

/** Балл 0..100 → тон бейджа: один и тот же порог в очереди и в карточке ревью. */
export const scoreTone = (value) => (
    value == null ? 'slate' : value >= 70 ? 'green' : value >= 50 ? 'amber' : 'red');

export const IosBadge = ({ tone = 'slate', children, className = '', ...props }) => (
    <span {...props} className={`inline-flex items-center gap-1 rounded-full px-2.5 py-1 text-[11.5px] font-medium ${BADGE_TONES[tone] || BADGE_TONES.slate} ${className}`}>
        {children}
    </span>
);

/**
 * iOS-модалка: затемнение + backdrop-blur, закруглённый контейнер,
 * хедер и (опц.) футер по краям прокручиваемого тела.
 *
 * `onBack` — второй уровень ВНУТРИ окна, как в «Настройках» iOS: шеврон слева
 * от заголовка вместо второй модалки поверх первой. Вложенная модалка на этом
 * же примитиве кладёт второе затемнение на первое (`bg-slate-900/40` дважды) и
 * второй `backdrop-blur`: фон уходит почти в чёрный, а нижнее окно остаётся
 * призраком по краям. Раздел, которому нужен второй экран, меняет заголовок,
 * подвал и содержимое, а окно остаётся одно.
 */
/* bodyClassName — своё тело окна вместо стандартного «прокрутка + поля»: нужно
   окнам с несколькими колонками, где прокручивается каждая колонка отдельно
   (карточка водителя «Обзвона»). Не передано — всё как было. */
const MODAL_BODY_CLASS = 'thin-scroll flex-1 overflow-y-auto overflow-x-hidden overscroll-contain px-4 py-4 sm:px-5';

/* sizeKey — окно сменило содержимое разом (догрузилась запись, открылся второй
   шаг формы) и от этого стало другого роста. Без него рамка перескакивает на
   новую высоту за один кадр (жалоба владельца 12.10.2026: «мини карточка
   загрузка и резко она увеличивается»); с ним — доезжает до неё. Хозяин окна
   меняет значение ровно тогда, когда меняет содержимое: 'loading' → 'ready',
   'view' → 'edit'. Не передано — всё как было. */
export const IosModal = ({ open, onClose, onBack = null, title, subtitle, children, footer = null, maxWidth = 'max-w-lg', bodyClassName = MODAL_BODY_CLASS,
    embedded = false, headerActions = null, sizeKey }) => {
    /* НА ТЕЛЕФОНЕ ЭТО НЕ ОКНО, А ЭКРАН. Решение владельца 10.09.2026: «убрать
       все модалки и вместо них сделать плавное переключение 1 в 1 как в
       телеграмме — модалка на мобильном выглядит не очень». Карточка посреди
       затемнённого экрана — приём настольный: на телефоне она всё равно
       занимает весь экран, а затемнение по краям и тень читаются как мусор.
       Поэтому там окно въезжает справа во весь экран, без затемнения, и
       уезжает обратно — как переход между экранами в мессенджере.
       Вся разница живёт в стилях (mobile-shell.css, .otp-modal-root), здесь —
       только две вещи, которых стилями не сделать: задержка размонтирования
       под анимацию ухода и шеврон «назад» вместо крестика.

       На компьютере окно тоже не выскакивает и не пропадает рывком (просьба
       владельца 09.10.2026: «слишком резкое закрытие и открытие»): затемнение
       проявляется, панель приподнимается по кривой macOS, при закрытии —
       обратное движение короче (window-* в tailwind.config.cjs). При «Уменьшить
       движение» в системе — как раньше, мгновенно. */
    const mobileShell = useIsMobileShell();
    // A detached document has its own window frame. Keep the same React tree
    // while removing the overlay and the main page's mobile navigation.
    const isNarrow = mobileShell && !embedded;
    /* Системное «назад» (свайп от края в iOS, кнопка в Android) закрывает
       экран. Только на телефоне: на компьютере «назад» означает «предыдущая
       страница», и закрывать им окно значило бы менять поведение браузера. */
    useScreenBackGesture(isNarrow && open, onClose);
    /* Пока идёт анимация ухода, разметка обязана оставаться в дереве — иначе
       анимировать нечего. В отдельном окне затемнения и анимации ухода нет. */
    const [leavingState, setLeaving] = React.useState(false);
    const wasOpen = React.useRef(open);
    // Телефон — уход экраном (SCREEN_LEAVE_MS), компьютер — угасание окна.
    const delay = embedded ? 0 : (isNarrow ? SCREEN_LEAVE_MS : (prefersReducedMotion() ? 0 : WINDOW_LEAVE_MS));
    React.useEffect(() => {
        if (open) { wasOpen.current = true; setLeaving(false); return undefined; }
        if (!wasOpen.current || !delay) { wasOpen.current = false; setLeaving(false); return undefined; }
        wasOpen.current = false;
        setLeaving(true);
        const timer = setTimeout(() => setLeaving(false), delay);
        return () => clearTimeout(timer);
    }, [open, delay]);
    /* В такт закрытия окно уже «уходит», хотя эффект ещё не успел это записать:
       иначе эта отрисовка вернула бы null, React снял бы окно и следующим кадром
       нарисовал заново — на компьютере мигание, на телефоне оболочка провожала бы
       снятый узел вторым уезжающим экраном (mobileScreenExit.js). */
    const leaving = leavingState || (!open && wasOpen.current && delay > 0);

    /* Пока окно уходит, в нём остаётся то, что было в момент закрытия: хозяин окна
       к этому времени обычно уже сбросил данные (закрыл заявку), и иначе гасло бы
       пустое окно с одной шапкой. */
    const kept = React.useRef(null);
    if (open) kept.current = { title, subtitle, children, footer, onBack };
    const shown = !open && kept.current ? kept.current : { title, subtitle, children, footer, onBack };

    /* Смена высоты по sizeKey. Только на компьютере: на телефоне окно — экран
       во всю высоту, расти ему некуда. Высоту «было» берём при отрисовке, пока
       React ещё не подменил содержимое; «стало» — сразу после подмены, до
       показа кадра, иначе окно успело бы мигнуть в новом росте. offsetHeight, а
       не рамка на экране: появление окна идёт с масштабом, и он бы исказил замер.

       ОТПРАВНАЯ ВЫСОТА — ТОЛЬКО ТА, ЧТО ПОБЫЛА НА ЭКРАНЕ. Окно часто заполняет
       себя эффектом уже после первого кадра (форма заявки подставляет заявку),
       и на этот кадр в нём стоит прежний шаг. Человек его не видит, а окно при
       каждом открытии «подрастало» бы из него. Отметка «показано» встаёт через
       два кадра после подмены; движение, которое уже идёт, показано заведомо. */
    const panelRef = React.useRef(null);
    const bodyRef = React.useRef(null);
    const sizeKeySeen = React.useRef(sizeKey);
    const sizeShown = React.useRef(false);
    const sizeFrom = React.useRef(null);
    const resizing = React.useRef(null);
    if (sizeKeySeen.current !== sizeKey) {
        sizeKeySeen.current = sizeKey;
        sizeFrom.current = panelRef.current && (sizeShown.current || resizing.current) ? panelRef.current.offsetHeight : null;
    }
    useIsoLayoutEffect(() => {
        // Замер «было» одноразовый: забываем его сразу, чтобы высота закрывшегося
        // окна не стала отправной точкой при следующем открытии.
        const from = sizeFrom.current;
        sizeFrom.current = null;
        sizeShown.current = false;
        // Окну без sizeKey отметка «показано» не нужна: оно свою высоту не двигает.
        if (!open || sizeKey === undefined) return undefined;
        let second = 0;
        const first = requestAnimationFrame(() => { second = requestAnimationFrame(() => { sizeShown.current = true; }); });
        const forget = () => { cancelAnimationFrame(first); cancelAnimationFrame(second); };

        const panel = panelRef.current;
        if (!from || !panel || isNarrow || embedded || prefersReducedMotion() || typeof panel.animate !== 'function') return forget;
        // Прежнее движение ещё шло — новое начинается с высоты, на которой оно застало окно.
        if (resizing.current) resizing.current.cancel();
        const motion = windowResizeMotion(from, panel.offsetHeight);
        if (!motion) return forget;
        /* Пока рамка едет, тело окна короче содержимого: без этого на время
           движения мелькала бы полоса прокрутки, которой в итоге может и не быть. */
        const body = bodyRef.current;
        if (body) body.style.overflowY = 'hidden';
        const animation = panel.animate(motion.frames, { duration: motion.duration, easing: motion.easing });
        resizing.current = animation;
        const settle = () => {
            if (resizing.current !== animation) return;
            resizing.current = null;
            if (body) body.style.overflowY = '';
        };
        animation.onfinish = settle;
        animation.oncancel = settle;
        return forget;
    }, [sizeKey, open]);
    React.useEffect(() => () => { if (resizing.current) resizing.current.cancel(); }, []);

    if (embedded && !open) return null;
    if (!open && !leaving) return null;
    /* Движение окна — только на компьютере: на телефоне окно едет экраном
       (mobile-shell.css), и второе движение полотна внутри него — дёрганость. */
    const dimMotion = isNarrow ? '' : (leaving ? ' pointer-events-none motion-safe:animate-window-dim-out' : ' motion-safe:animate-window-dim-in');
    const panelMotion = isNarrow ? '' : (leaving ? ' motion-safe:animate-window-out' : ' motion-safe:animate-window-in');
    return (
        <div
            /* otp-modal-root — метка для мобильной оболочки: по ней окно
               поднимается над баром разделов и угловым колоколом, колокол
               на это время прячется, а само окно превращается в экран
               (см. mobile-shell.css). */
            className={embedded ? 'flex h-full min-h-0 w-full flex-col overflow-hidden'
                : `otp-modal-root otp-modal-dim fixed inset-0 z-[90] flex items-stretch justify-center bg-slate-900/40 backdrop-blur-md sm:items-center sm:p-6${leaving ? ' is-leaving' : ''}${dimMotion}`}
            style={{ fontFamily: APPLE_FONT }}
            onMouseDown={(e) => { if (!embedded && !leaving && e.target === e.currentTarget) onClose?.(); }}
        >
            <div ref={panelRef} className={embedded ? 'flex h-full min-h-0 w-full flex-1 flex-col overflow-hidden bg-slate-50'
                : `otp-modal-panel flex w-full ${maxWidth} flex-col overflow-hidden bg-slate-50 shadow-2xl ring-1 ring-slate-900/10 sm:max-h-[92vh] sm:rounded-3xl${panelMotion}`}>
                {/* Шапка и подвал — без backdrop-blur: тело окна прокручивается
                    МЕЖДУ ними, под ними только своё же полотно, и размывать
                    нечего. Размытие же у скруглённых углов захватывало то, что
                    снаружи окна, — затемнённую страницу, — и в углах шапки и
                    подвала проступали бледные дуги (скриншот владельца
                    22.10.2026, «Дисциплина»). Цвет прежний: белый 80 % поверх
                    полотна. */}
                <div className={embedded ? 'relative flex shrink-0 items-center gap-2 border-b border-slate-200/70 bg-white/80 px-3 py-2'
                    : 'otp-modal-head relative flex items-center gap-2 border-b border-slate-200/70 bg-white/80 px-4 py-3 sm:px-5 sm:py-3.5'}>
                    {/* Шеврон «назад» слева — на телефоне он и закрывает экран:
                        крестик в правом углу читается как «отменить», а уход с
                        экрана в мессенджере делают именно им. Внутренний onBack
                        (второй уровень ВНУТРИ окна) старше: пока он есть, шеврон
                        ведёт на предыдущий уровень, а не наружу. */}
                    {(shown.onBack || isNarrow) && (
                        <button
                            type="button"
                            onClick={shown.onBack || onClose}
                            className={shown.onBack || !isNarrow
                                ? 'grid h-8 w-8 shrink-0 place-items-center rounded-full bg-slate-100 text-slate-500 transition hover:bg-slate-200 active:scale-95'
                                : 'otp-modal-back grid h-9 w-9 shrink-0 place-items-center text-blue-600 active:opacity-60'}
                            aria-label="Назад"
                        >
                            {/* Одна стрелка, без подписи (решение владельца
                                10.09.2026): слово «Назад» рядом с шевроном — это
                                вторая подпись к тому же действию, а место в шапке
                                телефона дороже всего. Имя действия остаётся в
                                aria-label, читалке оно по-прежнему слышно. */}
                            <svg width="17" height="17" viewBox="0 0 16 16" fill="none"><path d="M10 2.5L4.5 8l5.5 5.5" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round"/></svg>
                        </button>
                    )}
                    <div className="min-w-0 flex-1">
                        <h3 className="truncate text-[15px] font-semibold text-slate-900">{shown.title}</h3>
                        {shown.subtitle && <p className="truncate text-[12px] text-slate-500">{shown.subtitle}</p>}
                    </div>
                    {headerActions}
                    {/* Крестик на телефоне не нужен: уход с экрана уже сделан
                        шевроном слева, а две кнопки «закрыть» в одной шапке —
                        лишний шум ровно там, где место дороже всего. */}
                    {!isNarrow && (
                    <button
                        type="button"
                        onClick={onClose}
                        className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-slate-100 text-slate-500 transition hover:bg-slate-200 active:scale-95"
                        aria-label="Закрыть"
                    >
                        <svg width="14" height="14" viewBox="0 0 14 14" fill="none"><path d="M1 1l12 12M13 1L1 13" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round"/></svg>
                    </button>
                    )}
                </div>
                {/* overflow-x-hidden: экраны второго уровня въезжают сдвигом по
                    горизонтали, и без этого сдвиг на 16px давал бы полосу
                    прокрутки внизу окна на всё время перехода.
                    thin-scroll: полоса в 3 px, как у остальных тонких скроллов
                    портала (styles.css), а не системная в ~15 px вдоль окна. */}
                <div ref={bodyRef} className={bodyClassName}>
                    {shown.children}
                </div>
                {/* flex-wrap в подвале: там бывает не только «Отмена/Сохранить»,
                    но и ряд действий над записью — на телефоне он не влезал в
                    строку и выдавливал главную кнопку за край. */}
                {shown.footer && (
                    <div className="flex flex-wrap items-center justify-end gap-2 border-t border-slate-200/70 bg-white/80 px-4 py-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] sm:px-5">
                        {shown.footer}
                    </div>
                )}
            </div>
        </div>
    );
};


/* Пункты меню — общие у IosMenu и IosMenuPopover: один вид на весь портал.
   disabled — пункт виден, но погашен (например, «Переместить вверх» у первой
   строки таблицы): спрятанный пункт заставляет искать, куда он делся.
   keepFocus — нажатие не уводит фокус с того, что было в фокусе до меню:
   меню у таблицы в редакторе работает с выделением в тексте, и потерять
   фокус значило бы потерять это выделение до того, как пункт сработает. */
export const IosMenuItems = ({ items, onPick, keepFocus = false, activeKey = null }) => items.map((item) => {
    const { key, label: text, icon: Icon, danger, hint, separatorBefore, checked, disabled, segments } = item;
    const active = activeKey != null && key === activeKey;
    /* Пункт-ряд: подпись слева, справа несколько кнопок-значков (segments:
       [{ key, label, icon, onSelect, checked?, disabled? }]). Для связанных
       действий, которые иначе заняли бы по строке каждое: «Переместить ↑ ↓»,
       «Положение ⫷ ≡ ⫸». Выбранная кнопка — голубая, как выбор на всём сайте. */
    if (segments) {
        return (
            <React.Fragment key={key}>
                {separatorBefore && <div className="my-1.5 h-px bg-slate-200/70" />}
                <div className="flex w-full items-center gap-2.5 rounded-xl px-2.5 py-1 text-left text-[13.5px] text-slate-800">
                    {Icon && <Icon size={15} className="text-slate-400" />}
                    <span className="min-w-0 flex-1 truncate">{text}</span>
                    <div className="flex shrink-0 items-center gap-0.5">
                        {segments.map((segment) => {
                            const SegmentIcon = segment.icon;
                            return (
                                <button
                                    key={segment.key}
                                    type="button"
                                    title={segment.label}
                                    aria-label={segment.label}
                                    aria-pressed={segment.checked === undefined ? undefined : Boolean(segment.checked)}
                                    disabled={segment.disabled}
                                    onMouseDown={keepFocus ? (e) => e.preventDefault() : undefined}
                                    onClick={() => onPick(segment)}
                                    className={`grid h-7 w-7 place-items-center rounded-lg transition disabled:pointer-events-none disabled:opacity-30 ${
                                        segment.checked ? 'bg-blue-50 text-blue-600' : 'text-slate-500 hover:bg-slate-100 hover:text-slate-800'
                                    }`}
                                >
                                    {SegmentIcon && <SegmentIcon size={15} />}
                                </button>
                            );
                        })}
                    </div>
                </div>
            </React.Fragment>
        );
    }
    return (
        <React.Fragment key={key}>
            {separatorBefore && <div className="my-1.5 h-px bg-slate-200/70" />}
            <button
                type="button"
                role={checked === undefined ? 'menuitem' : 'menuitemradio'}
                aria-checked={checked === undefined ? undefined : checked}
                disabled={disabled}
                onMouseDown={keepFocus ? (e) => e.preventDefault() : undefined}
                onClick={() => onPick(item)}
                className={`flex w-full items-center gap-2.5 rounded-xl px-2.5 py-2 text-left text-[13.5px] transition disabled:pointer-events-none disabled:opacity-40 ${
                    danger
                        ? `text-rose-600 hover:bg-rose-50${active ? ' bg-rose-50' : ''}`
                        : `text-slate-800 hover:bg-slate-100${active ? ' bg-slate-100' : ''}`
                }`}
            >
                {Icon && <Icon size={15} className={danger ? 'text-rose-500' : 'text-slate-400'} />}
                <span className="min-w-0 flex-1 truncate">{text}</span>
                {hint && <span className="shrink-0 text-[11.5px] text-slate-400">{hint}</span>}
                {checked && (
                    <svg width="15" height="15" viewBox="0 0 20 20" fill="none" aria-hidden="true" className="shrink-0 text-blue-600">
                        <path d="M5 10l3 3 7-7" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                )}
            </button>
        </React.Fragment>
    );
});

const MENU_WIDTH = 232;
const menuHeight = (count, separators) => count * 40 + separators * 13 + 12;

/* То же меню, но открытое от любого элемента на странице, а не от своей
 * кнопки «···». Нужно там, где точку входа рисует не React: ручки строк и
 * столбцов таблицы в редакторе статьи — это виджеты ProseMirror внутри ячеек.
 *
 * anchor — элемент, от которого меню открывается; меню встаёт под ним (или
 * над ним, если снизу не хватает места). Закрывается как IosMenu: щелчком
 * мимо, Escape, прокруткой и сменой размера окна — «приклеенное» меню над
 * уехавшей строкой показывало бы на чужую строку. */
export const IosMenuPopover = ({ open, anchor, items = [], onClose, label = 'Действия', align = 'left', side = 'bottom', keepFocus = false }) => {
    const [coords, setCoords] = React.useState(null);
    // Пункт, выбранный стрелками (ключ), — фокус при keepFocus остаётся там,
    // откуда меню открыли, поэтому «выбранный» пункт меню держит само.
    const [activeKey, setActiveKey] = React.useState(null);
    const popRef = React.useRef(null);
    const shown = items.filter(Boolean);
    const separators = shown.filter((item) => item.separatorBefore).length;
    const shownRef = React.useRef(shown);
    shownRef.current = shown;
    const activeRef = React.useRef(activeKey);
    activeRef.current = activeKey;

    React.useEffect(() => { setActiveKey(null); }, [open, anchor]);

    const recompute = React.useCallback(() => {
        const r = anchor?.getBoundingClientRect?.();
        if (!r || (!r.width && !r.height)) {
            setCoords(null);
            return;
        }
        const height = menuHeight(shown.length, separators);
        /* side="right" — сбоку от точки, как контекстное меню: для ручки строки
           меню над ней или под ней закрывало бы соседние строки и панель
           инструментов, а сбоку ложится на саму таблицу. */
        if (side === 'right') {
            setCoords({
                width: MENU_WIDTH,
                left: Math.max(8, Math.min(window.innerWidth - MENU_WIDTH - 8, Math.round(r.right + 6))),
                top: Math.max(8, Math.min(window.innerHeight - height - 8, Math.round(r.top - 6))),
                bottom: undefined,
            });
            return;
        }
        const spaceBelow = window.innerHeight - r.bottom;
        const openUp = spaceBelow < height + 16 && r.top > spaceBelow;
        setCoords({
            width: MENU_WIDTH,
            left: align === 'right'
                ? Math.max(8, Math.round(r.right - MENU_WIDTH))
                : Math.max(8, Math.min(window.innerWidth - MENU_WIDTH - 8, Math.round(r.left))),
            top: openUp ? undefined : Math.round(r.bottom + 6),
            bottom: openUp ? Math.round(window.innerHeight - r.top + 6) : undefined,
        });
    }, [anchor, align, side, shown.length, separators]);

    useIsoLayoutEffect(() => {
        if (open) recompute();
        else setCoords(null);
    }, [open, recompute]);

    /* onClose(reason, event): 'pick' — выбран пункт, 'escape', 'key' — нажата
       другая клавиша (только при keepFocus), 'outside' — щелчок мимо,
       'scroll'. Причина нужна тому, кто открыл меню от выделения: закрыть
       его щелчком по другому месту и закрыть клавишей — разные намерения. */
    React.useEffect(() => {
        if (!open) return undefined;
        const onDoc = (e) => {
            if (popRef.current?.contains(e.target) || anchor?.contains?.(e.target)) return;
            onClose?.('outside', e);
        };
        const onKey = (e) => {
            if (e.key === 'Escape') {
                e.preventDefault();
                e.stopPropagation();
                onClose?.('escape', e);
                return;
            }
            /* Стрелки — по пунктам, Enter или пробел — нажать выбранный. Без
               выбранного пункта Enter меню просто закрывает: при keepFocus он
               иначе ушёл бы в редактор и разрезал абзац под меню. */
            if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                e.preventDefault();
                e.stopPropagation();
                // Пункты-ряды (segments) — только мышью: у них не одно действие.
                const enabled = shownRef.current.filter((item) => !item.disabled && !item.segments);
                if (!enabled.length) return;
                const at = enabled.findIndex((item) => item.key === activeRef.current);
                const step = e.key === 'ArrowDown' ? 1 : -1;
                const next = at < 0 ? (step > 0 ? 0 : enabled.length - 1) : (at + step + enabled.length) % enabled.length;
                setActiveKey(enabled[next].key);
                return;
            }
            if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                e.stopPropagation();
                const item = shownRef.current.find((entry) => entry.key === activeRef.current
                    && !entry.disabled && !entry.segments);
                if (!item) {
                    onClose?.('escape', e);
                    return;
                }
                onClose?.('pick', e);
                item.onSelect?.();
                return;
            }
            /* При keepFocus клавиши уходят не в меню, а туда, где остался
               фокус (в редактор), — и печатать «сквозь» открытое меню нельзя:
               меню осталось бы висеть над уже изменённым текстом. */
            if (keepFocus && !['Shift', 'Control', 'Alt', 'Meta', 'CapsLock'].includes(e.key)) onClose?.('key', e);
        };
        const onScroll = (e) => {
            if (popRef.current?.contains(e.target)) return;
            onClose?.('scroll', e);
        };
        const onResize = (e) => onClose?.('scroll', e);
        document.addEventListener('mousedown', onDoc);
        document.addEventListener('keydown', onKey, true);
        window.addEventListener('scroll', onScroll, true);
        window.addEventListener('resize', onResize);
        return () => {
            document.removeEventListener('mousedown', onDoc);
            document.removeEventListener('keydown', onKey, true);
            window.removeEventListener('scroll', onScroll, true);
            window.removeEventListener('resize', onResize);
        };
    }, [open, anchor, onClose, keepFocus]);

    if (!open || !coords || !shown.length) return null;

    return createPortal(
        <div
            ref={popRef}
            role="menu"
            aria-label={label}
            style={{
                position: 'fixed',
                left: coords.left,
                width: coords.width,
                top: coords.top,
                bottom: coords.bottom,
                zIndex: 99999,
                fontFamily: APPLE_FONT,
            }}
            className="overflow-hidden rounded-2xl bg-white/95 p-1.5 shadow-[0_14px_40px_rgba(15,23,42,0.18)] ring-1 ring-slate-200/80 backdrop-blur-xl motion-safe:animate-popover-in"
        >
            <IosMenuItems
                items={shown}
                keepFocus={keepFocus}
                activeKey={activeKey}
                onPick={(item) => { onClose?.('pick'); item.onSelect?.(); }}
            />
        </div>,
        document.body,
    );
};

/**
 * Меню действий за «тремя точками» — как в macOS/iOS.
 *
 * Зачем оно вместо ряда иконок: в строке списка четыре круглые кнопки читаются
 * как украшение, а не как действия. Что делает каждая — понятно только по
 * наведению, на телефоне наведения нет вовсе, и мишени 32×32 стоят вплотную,
 * так что «в архив» ловится вместо «изменить». Одна точка входа и подписанные
 * пункты снимают всё это разом.
 *
 * Меню рендерится в ПОРТАЛ с fixed-позицией: строки списков лежат в карточке
 * с overflow-hidden, и вложенное меню она бы обрезала. Механика позиционирования
 * повторяет CustomSelect — общий приём раздела, а не второй способ делать то же.
 *
 * items: [{ key, label, icon, onSelect, danger?, hint?, separatorBefore?, checked?, disabled?, segments? }]
 *
 * checked — меню выбора одного из нескольких (тема чатов): у пунктов с этим
 * полем роль menuitemradio, у выбранного синяя галочка справа.
 */
/* trigger — необязательная видимая подпись кнопки ({ icon, text, className? }):
   рядом с другими кнопками два одинаковых «···» не различить («Пресеты» и
   «Выгрузить» в панели фильтров). Без неё — прежняя круглая кнопка «···».
   className — вид кнопки вместо iosBtnSecondary, когда она стоит в ряду
   кнопок другого вида (iosBtnGhost в шапке раздела). */
export const IosMenu = ({ items = [], label = 'Действия', align = 'right', disabled = false, trigger = null }) => {
    const [open, setOpen] = React.useState(false);
    const [coords, setCoords] = React.useState(null);
    const btnRef = React.useRef(null);
    const popRef = React.useRef(null);

    // Пункты бывают условными (`cond && {...}`), и когда доступных не осталось,
    // кнопка не должна оставаться пустой заглушкой — её просто нет.
    const shown = items.filter(Boolean);

    const recompute = React.useCallback(() => {
        const el = btnRef.current;
        if (!el) return;
        const r = el.getBoundingClientRect();
        const width = 232;
        // Высота меню известна заранее: пункты одинаковые. Считать по факту
        // нельзя — на первом кадре меню ещё не отрисовано.
        const height = shown.length * 40 + 12;
        const spaceBelow = window.innerHeight - r.bottom;
        const openUp = spaceBelow < height + 16 && r.top > spaceBelow;
        setCoords({
            width,
            left: align === 'right'
                ? Math.max(8, Math.round(r.right - width))
                : Math.min(window.innerWidth - width - 8, Math.round(r.left)),
            top: openUp ? undefined : Math.round(r.bottom + 6),
            bottom: openUp ? Math.round(window.innerHeight - r.top + 6) : undefined,
        });
    }, [align, shown.length]);

    useIsoLayoutEffect(() => { if (open) recompute(); }, [open, recompute]);

    React.useEffect(() => {
        if (!open) return undefined;
        const onDoc = (e) => {
            if (btnRef.current?.contains(e.target) || popRef.current?.contains(e.target)) return;
            setOpen(false);
        };
        const onKey = (e) => {
            if (e.key !== 'Escape') return;
            setOpen(false);
            requestAnimationFrame(() => btnRef.current?.focus());
        };
        // Прокрутка закрывает, а не тащит меню за собой: строка списка уезжает
        // из-под пальца, и «приклеенное» меню оказалось бы над чужой строкой.
        // Обработчик именованный: снять слушатель можно только по той же ссылке,
        // а стрелка в removeEventListener создала бы новую и слушатель остался бы.
        const onScroll = () => setOpen(false);
        document.addEventListener('mousedown', onDoc);
        document.addEventListener('keydown', onKey);
        window.addEventListener('scroll', onScroll, true);
        window.addEventListener('resize', recompute);
        return () => {
            document.removeEventListener('mousedown', onDoc);
            document.removeEventListener('keydown', onKey);
            window.removeEventListener('scroll', onScroll, true);
            window.removeEventListener('resize', recompute);
        };
    }, [open, recompute]);

    if (!shown.length) return null;

    return (
        <>
            <button
                ref={btnRef}
                type="button"
                disabled={disabled}
                aria-label={label}
                aria-haspopup="menu"
                aria-expanded={open}
                onClick={() => setOpen((v) => !v)}
                className={trigger
                    ? (trigger.className
                        ? `${trigger.className} shrink-0 ${open ? 'bg-slate-100 text-slate-900' : ''}`
                        : `${iosBtnSecondary} shrink-0 ${open ? '!bg-slate-200' : ''}`)
                    : `grid h-8 w-8 shrink-0 place-items-center rounded-full transition active:scale-95 disabled:opacity-40 ${
                        open ? 'bg-slate-200 text-slate-700' : 'text-slate-400 hover:bg-slate-100 hover:text-slate-700'
                    }`}
            >
                {trigger ? (
                    <>
                        {trigger.icon}
                        {trigger.text}
                    </>
                ) : (
                    <svg width="16" height="16" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true">
                        <circle cx="3" cy="8" r="1.5" /><circle cx="8" cy="8" r="1.5" /><circle cx="13" cy="8" r="1.5" />
                    </svg>
                )}
            </button>

            {open && coords && createPortal(
                <div
                    ref={popRef}
                    role="menu"
                    style={{
                        position: 'fixed',
                        left: coords.left,
                        width: coords.width,
                        top: coords.top,
                        bottom: coords.bottom,
                        zIndex: 99999,
                        fontFamily: APPLE_FONT,
                    }}
                    className="overflow-hidden rounded-2xl bg-white/95 p-1.5 shadow-[0_14px_40px_rgba(15,23,42,0.18)] ring-1 ring-slate-200/80 backdrop-blur-xl motion-safe:animate-popover-in"
                >
                    <IosMenuItems items={shown} onPick={(item) => { setOpen(false); item.onSelect?.(); }} />
                </div>,
                document.body,
            )}
        </>
    );
};


/* Просмотр картинки во весь экран.
 *
 * Общий примитив, а не третья приватная копия: свои просмотрщики уже живут в
 * ChatThread («Обоснованность оценок») и в main.jsx «Журнала оценок», оба без
 * export и один вообще в чужом бандле без Tailwind. Четвёртая копия разошлась
 * бы с остальными на первой же правке.
 *
 * ПОРТАЛ ОБЯЗАТЕЛЕН, и не ради удобства. Корень IosModal несёт backdrop-blur,
 * а непустой backdrop-filter делает элемент containing block для потомков с
 * position: fixed и заводит свой контекст наложения. Отрисованный внутри
 * карточки просмотрщик отсчитывался бы от этого div'а, и никакой z-index не
 * поднял бы его над слоем модалки. Сейчас это замаскировано тем, что размеры
 * совпадают, — сломается при первой же правке модалки.
 *
 * ESCAPE ЛОВИМ В ФАЗЕ ЗАХВАТА И ГАСИМ ДАЛЬШЕ. Иначе одно нажатие закрыло бы и
 * просмотр, и карточку под ним: обработчик модалки висит на том же window.
 * Стрелки ←/→ — по той же причине и так же.
 *
 * НЕСКОЛЬКО КАДРОВ И «СКАЧАТЬ» — необязательные, без них просмотр прежний.
 * onPrev/onNext и counter дают капсулу «‹ 2 из 5 ›» внизу, как у Quick Look и
 * «Фото»: стрелки по бокам ложились бы на сам снимок. Нет onPrev — первая
 * кнопка серая, листание не закольцовано: на последнем кадре «вперёд» не
 * должно молча вернуть к первому. onDownload — кнопка справа сверху: в
 * «Задачах» просмотр заменил собой щелчок «скачать файл», и сохранить снимок
 * должно остаться в одно касание.
 *
 * «НАЗАД» НА ТЕЛЕФОНЕ закрывает снимок, а не экран под ним — как у IosModal.
 * Без своей записи в истории жест закрывал бы карточку, в которой снимок
 * открыт, и человек терял бы и то и другое.
 *
 * ФОКУС ПЕРЕХОДИТ В ПРОСМОТР и возвращается туда, откуда его открыли. Иначе он
 * оставался на плитке под затемнением: пробел или Enter снова «нажимали» её и
 * перекидывали на первый снимок, а Tab водил по скрытым кнопкам карточки.
 * Tab ходит по кругу внутри просмотра.
 */
const LightboxGlyph = ({ d }) => (
    <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor"
        strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
        <path d={d} />
    </svg>
);

const lightboxRoundBtn = 'grid h-8 w-8 place-items-center rounded-full text-white transition '
    + 'hover:bg-white/15 active:scale-95 disabled:pointer-events-none disabled:opacity-35';

export const IosLightbox = ({
    url, alt = '', onClose, onPrev, onNext, counter = '', onDownload, onError,
}) => {
    const isNarrow = useIsMobileShell();
    const open = Boolean(url);
    const rootRef = React.useRef(null);
    useScreenBackGesture(isNarrow && open, onClose);

    // Своя зависимость — только «открыт ли»: обработчики листания приходят
    // новыми на каждом рендере карточки, и фокус не должен прыгать вместе с ними.
    React.useEffect(() => {
        if (!open) return undefined;
        const opener = document.activeElement;
        rootRef.current?.focus({ preventScroll: true });
        return () => {
            if (opener && typeof opener.focus === 'function' && document.contains(opener)) {
                opener.focus({ preventScroll: true });
            }
        };
    }, [open]);

    React.useEffect(() => {
        if (!url) return undefined;
        const onKey = (event) => {
            if (event.key === 'Tab') {
                const root = rootRef.current;
                const items = root ? [...root.querySelectorAll('button:not([disabled])')] : [];
                const at = items.indexOf(document.activeElement);
                event.preventDefault();
                if (!items.length) return;
                const next = event.shiftKey
                    ? items[at <= 0 ? items.length - 1 : at - 1]
                    : items[at < 0 || at === items.length - 1 ? 0 : at + 1];
                next.focus();
                return;
            }
            const action = event.key === 'Escape' ? onClose
                : event.key === 'ArrowLeft' ? onPrev
                    : event.key === 'ArrowRight' ? onNext
                        : null;
            if (!action) return;
            event.preventDefault();
            event.stopImmediatePropagation();
            action();
        };
        window.addEventListener('keydown', onKey, true);
        return () => window.removeEventListener('keydown', onKey, true);
    }, [onClose, onNext, onPrev, url]);

    if (!url || typeof document === 'undefined') return null;
    const paged = Boolean(onPrev || onNext || counter);
    const press = (action) => (event) => {
        event.stopPropagation();
        action?.();
    };
    return createPortal(
        <div
            ref={rootRef}
            className="otp-lightbox-in fixed inset-0 z-[300] flex cursor-zoom-out items-center justify-center bg-slate-900/85 p-4 outline-none"
            style={{ fontFamily: APPLE_FONT }}
            onClick={onClose}
            role="dialog"
            aria-modal="true"
            aria-label={alt || 'Просмотр фотографии'}
            tabIndex={-1}
        >
            <img
                /* Новое фото при листании — новый элемент: оно мягко проявляется, а не подменяется скачком. */
                key={url}
                src={url}
                alt={alt}
                onError={onError}
                /* Щелчок по самой картинке не закрывает: её разглядывают,
                   а промах по ней — обычное дело на телефоне. */
                onClick={(event) => event.stopPropagation()}
                className={`otp-lightbox-img-in ${paged || onDownload ? 'max-h-[calc(100dvh-144px)]' : 'max-h-[86vh]'} w-auto max-w-[94vw] cursor-default rounded-2xl object-contain shadow-2xl`}
            />
            {onDownload && (
                <button
                    type="button"
                    onClick={press(onDownload)}
                    className="absolute right-4 top-[max(16px,env(safe-area-inset-top))] inline-flex h-9 items-center gap-1.5 rounded-full bg-white/15 px-3.5 text-[13px] font-medium text-white backdrop-blur-md transition hover:bg-white/25 active:scale-[.97]"
                >
                    <LightboxGlyph d="M12 4v11m0 0-4.5-4.5M12 15l4.5-4.5M5 19h14" />
                    Скачать
                </button>
            )}
            {paged && (
                <div
                    className="absolute bottom-[max(20px,env(safe-area-inset-bottom))] left-1/2 flex -translate-x-1/2 cursor-default items-center gap-1 rounded-full bg-white/15 p-1 text-white backdrop-blur-md"
                    onClick={(event) => event.stopPropagation()}
                    role="group"
                    aria-label="Листать фотографии"
                >
                    <button type="button" className={lightboxRoundBtn} disabled={!onPrev}
                        aria-label="Предыдущая фотография" onClick={press(onPrev)}>
                        <LightboxGlyph d="M15 18l-6-6 6-6" />
                    </button>
                    {counter && (
                        <span className="min-w-[56px] px-1 text-center text-[13px] font-medium tabular-nums text-white/85">
                            {counter}
                        </span>
                    )}
                    <button type="button" className={lightboxRoundBtn} disabled={!onNext}
                        aria-label="Следующая фотография" onClick={press(onNext)}>
                        <LightboxGlyph d="M9 18l6-6-6-6" />
                    </button>
                </div>
            )}
        </div>,
        document.body,
    );
};
