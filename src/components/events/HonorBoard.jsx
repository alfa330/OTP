import React, { Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { Pencil, Trophy } from 'lucide-react';
import CustomSelect from '../ui/CustomSelect';
import { IosSegmented, iosBtnPrimary, iosBtnSecondary, iosCard } from '../ui/ios';
import lazyWithRetry from '../../utils/lazyWithRetry';
import ReactionBar from '../reactions/ReactionBar';
import { applyReaction } from '../reactions/reactionCatalog';
import { HonorMainCard, HonorTile } from './honorUi';
import {
    DENSE_TILE, HONOR_DEPARTMENTS, defaultDepartmentKey, entryPhoto, honorDepartment, managesHonorBoard, nominationMeta,
    boardLayout, periodLabel, periodPhrase, pickDepartment, splitBoard, tileLayout, toneOf,
} from './honorBoardMeta';

/*
 * «Доска почёта» — вкладка раздела «Ивенты» (задача #318).
 *
 * Лучшие сотрудники месяца по трём направлениям: ОАК, СЗоК и Фронт-офис —
 * переключателем, как просит ТЗ. Месяц — выпадающим списком «Месяц / Год»:
 * в нём только те месяцы, за которые итоги опубликованы, пустых месяцев
 * человек не листает. Доска одна для всех сотрудников.
 *
 * Вид — по образцу к доработке 06.11.2026 («немного добавить цветов и
 * использовать всё пространство»): ключевая номинация «Лучший сотрудник
 * отдела» — широкой золотой карточкой со свечением и короной, остальные —
 * цветными плитками, где человек (лучше всего — на фото без фона, которое
 * загрузил тренер) стоит на нижнем крае. Плитки встают рядами по центру:
 * две номинации не жмутся к левому краю пустой сетки.
 *
 * Итоги ведёт тренер (сервер решает can_manage): кнопка «Заполнить итоги»
 * открывает окно ввода. Окно грузится отдельным чанком — остальным
 * сотрудникам его код не нужен.
 *
 * Владелец 14.12.2026: «собирание» номинаций — у второй и следующей такой же
 * номинации человека «×2» с подсказкой (honorUi.jsx: CollectedMark), и
 * реакции «как в Telegram» под каждой карточкой (src/components/reactions).
 * Своя реакция встаёт сразу, запрос уходит следом; запросы одной карточки —
 * по очереди, чтобы быстрые «поставил — передумал» дошли до сервера в том же
 * порядке.
 */

const HonorBoardEditor = lazyWithRetry(() => import('./HonorBoardEditor'));

// Долгое нажатие на карточку (телефон): сколько держать и на сколько можно сдвинуть палец.
const LONG_PRESS_MS = 450;
const PRESS_SLOP = 10;

/* Память страницы: последний ответ по каждому месяцу. Повторный заход во
   вкладку рисуется сразу готовым, запрос обновляет его фоном. В хранилище
   браузера не кладём — там имена. */
const memory = new Map();
const memoryKey = (userId, period) => `${userId || 0}|${period || ''}`;

/* «Оболочка» вкладки в хранилище браузера: есть ли опубликованные месяцы и
   ведёт ли человек доску — без имён и итогов. По ней первый кадр сразу ставит
   ряд «месяц / Заполнить итоги» на место, а не вставляет его с ответом
   сервера, сдвигая доску вниз (на телефоне ряд стоит отдельной строкой).
   Самый первый заход с устройства решает по роли из профиля (managesHonorBoard). */
const SHELL_KEY = 'otp.honorBoard.shell';
const readShell = (userId) => {
    try {
        const value = JSON.parse(window.localStorage.getItem(`${SHELL_KEY}:${userId || 0}`) || 'null');
        return value && typeof value === 'object' ? value : null;
    } catch {
        return null;
    }
};
const writeShell = (userId, shell) => {
    try {
        window.localStorage.setItem(`${SHELL_KEY}:${userId || 0}`, JSON.stringify(shell));
    } catch {
        /* приватное окно — заготовка просто будет по умолчанию */
    }
};

const DEPARTMENT_OPTIONS = HONOR_DEPARTMENTS.map((item) => ({ value: item.key, label: item.label }));

/* Ширина плитки — доля ряда (tileLayout в honorBoardMeta.js): ряд идёт ровно
   по краям золотой карточки, неполный последний ряд — по центру (flex-wrap). */
const tileStyle = (layout) => ({
    width: layout.columns > 1 ? `calc((100% - ${layout.gap * (layout.columns - 1)}px) / ${layout.columns})` : '100%',
});

/* Место под доску: ширина в px (колонки считаются от неё, а не от ширины
   экрана — сайдбар бывает раскрыт и свёрнут) и где доска начинается на
   странице (сколько экрана над ней занято шапкой). До отрисовки
   (useLayoutEffect), чтобы первый кадр не встал в чужую сетку и не
   перестроился. Скрытая вкладка даёт 0 — его не берём. */
const useBoardBox = () => {
    const ref = useRef(null);
    const [box, setBox] = useState({ width: 0, top: 0 });
    useLayoutEffect(() => {
        const node = ref.current;
        if (!node) return undefined;
        const update = () => {
            const width = node.clientWidth;
            if (!(width > 0)) return;
            const top = Math.round(node.getBoundingClientRect().top + (window.scrollY || 0));
            setBox((prev) => (Math.abs(prev.width - width) >= 1 || Math.abs(prev.top - top) >= 4 ? { width, top } : prev));
        };
        update();
        window.addEventListener('resize', update);
        if (typeof ResizeObserver !== 'function') return () => window.removeEventListener('resize', update);
        const observer = new ResizeObserver(update);
        observer.observe(node);
        return () => {
            observer.disconnect();
            window.removeEventListener('resize', update);
        };
    }, []);
    return [ref, box];
};

/* Высота экрана устройства (окна браузера): по ней плитки не вырастают выше,
   чем помещается на экране. Меняется с размером окна и поворотом телефона. */
const useViewportHeight = () => {
    const read = () => (typeof window === 'undefined' ? 0 : window.innerHeight || 0);
    const [height, setHeight] = useState(read);
    useEffect(() => {
        const update = () => setHeight((prev) => {
            const next = read();
            return Math.abs(prev - next) >= 1 ? next : prev;
        });
        window.addEventListener('resize', update);
        window.addEventListener('orientationchange', update);
        return () => {
            window.removeEventListener('resize', update);
            window.removeEventListener('orientationchange', update);
        };
    }, []);
    return height;
};

/* Естественная высота блока текста — без растяжки сеткой: поля, строки и
   промежутки между ними. */
const naturalHeight = (node) => {
    const style = window.getComputedStyle(node);
    const kids = [...node.children];
    const gap = parseFloat(style.rowGap) || 0;
    return kids.reduce((sum, kid) => sum + kid.getBoundingClientRect().height, 0)
        + gap * Math.max(0, kids.length - 1)
        + (parseFloat(style.paddingTop) || 0) + (parseFloat(style.paddingBottom) || 0);
};

/* Замер текста, от которого зависит, уместится ли доска на экране: самое
   длинное описание под плитками первого ряда и текст золотой карточки (она не
   ниже своего текста). После каждой отрисовки, до показа кадра. Текст
   переносится по ширине плиток, а ширину замер не меняет (honorBoardMeta.js:
   maxTileFor) — после замера доска не перестраивается по кругу. */
const useBoardText = (ref) => {
    const [text, setText] = useState({ caption: null, main: null });
    useLayoutEffect(() => {
        const node = ref.current;
        if (!node || !(node.clientWidth > 0)) return;
        const tiles = [...node.querySelectorAll('[data-honor-card=""]')];
        let caption = null;
        if (tiles.length) {
            const tops = tiles.map((tile) => tile.getBoundingClientRect().top);
            const first = Math.min(...tops);
            caption = Math.ceil(Math.max(0, ...tiles
                .filter((_, index) => tops[index] - first < 2)
                .map((tile) => tile.querySelector('[data-honor-caption]')?.getBoundingClientRect().height || 0)));
        }
        const mainText = node.querySelector('[data-honor-main-text]');
        const main = mainText ? Math.ceil(naturalHeight(mainText)) : null;
        setText((prev) => (prev.caption === caption && prev.main === main ? prev : { caption, main }));
    });
    return text;
};

const Bone = ({ className = '' }) => <span className={`block animate-pulse rounded-full bg-slate-200/70 ${className}`} />;

/* Заготовка — те же карточки и в тот же рост, что у настоящей доски: вкладка
   не прыгает, когда приходит ответ. */
const BoardSkeleton = ({ layout }) => (
    <div className="space-y-5" aria-busy="true" aria-label="Загрузка">
        <div className="overflow-hidden rounded-[32px] bg-white ring-1 ring-slate-200/70">
            <div className="grid" style={mainGridStyle(layout)}>
                <span className="block animate-pulse bg-slate-200/60" style={{ minHeight: layout.height }} />
                <div className="flex flex-col justify-center gap-4 px-6 py-7 sm:px-10 sm:py-10">
                    <Bone className="h-7 w-56" />
                    <Bone className="h-9 w-72 max-w-full" />
                    <Bone className="h-4 w-full max-w-lg" />
                    <Bone className="h-4 w-3/4 max-w-md" />
                </div>
            </div>
        </div>
        <div className="flex flex-wrap justify-center" style={{ gap: layout.gap }}>
            {Array.from({ length: layout.columns }).map((_, index) => (
                <div key={index} className="overflow-hidden rounded-[28px] bg-white ring-1 ring-slate-200/70" style={tileStyle(layout)}>
                    <span className="block animate-pulse bg-slate-200/60" style={{ height: layout.height }} />
                    <div className="space-y-2.5 px-5 pb-5 pt-4">
                        <Bone className="h-4 w-full" />
                        <Bone className="h-4 w-2/3" />
                    </div>
                </div>
            ))}
        </div>
    </div>
);

/* Золотая карточка: фото шириной в одну плитку ряда, текст — справа.
   Узкая доска — фото над текстом. */
const mainGridStyle = (layout) => (layout.mainPhotoWidth
    ? { gridTemplateColumns: `${Math.round(layout.mainPhotoWidth)}px minmax(0, 1fr)` }
    : { gridTemplateColumns: 'minmax(0, 1fr)' });

const EmptyCard = ({ title, text, action = null }) => (
    <div className={`${iosCard} flex flex-col items-center px-6 py-14 text-center`}>
        <span className="grid h-16 w-16 place-items-center rounded-[20px] bg-amber-100 text-amber-600">
            <Trophy size={30} strokeWidth={2} aria-hidden="true" />
        </span>
        <h3 className="mt-4 text-[18px] font-semibold text-slate-900">{title}</h3>
        <p className="mt-1.5 max-w-md text-[14.5px] leading-relaxed text-slate-500">{text}</p>
        {action}
    </div>
);

/* focus — {period, nonce}: колокол позвал на доску конкретного месяца. */
export default function HonorBoard({ user, apiRoot, authHeaders, notify, focus = null }) {
    const userId = user?.id;
    // Первый кадр — сразу тот месяц и то направление, куда звал колокол (из
    // памяти страницы, если месяц уже открывали): без мелькания прошлого.
    const initialPeriod = focus?.period || '';
    const [data, setData] = useState(() => memory.get(memoryKey(userId, initialPeriod)) || null);
    const [loading, setLoading] = useState(() => !memory.has(memoryKey(userId, initialPeriod)));
    const [error, setError] = useState('');
    const [departmentKey, setDepartmentKey] = useState(() => {
        const own = defaultDepartmentKey(user);
        const cached = memory.get(memoryKey(userId, initialPeriod));
        return cached ? pickDepartment(own, cached.boards, focus?.departments) : own;
    });
    const [editorOpen, setEditorOpen] = useState(false);
    // Что окно редактирует. Не сбрасывается при закрытии: окно уходит анимацией
    // и до конца ухода показывает ту же доску.
    const [editorTarget, setEditorTarget] = useState(null);
    const [shell] = useState(() => readShell(userId));
    const [boardRef, boardBox] = useBoardBox();
    const viewportHeight = useViewportHeight();
    const boardText = useBoardText(boardRef);
    const ticket = useRef(0);
    // Реакции: очередь запросов и номер последнего своего выбора по каждой
    // карточке, ряды реакций — для правого щелчка по карточке.
    const reactQueues = useRef(new Map());
    const reactVersions = useRef(new Map());
    const reactionBars = useRef(new Map());
    // Показанный месяц — для ответов на реакции, пришедших после переключения месяца.
    const shownPeriod = useRef('');

    /* Вышедшие доски видны — колокол больше не зовёт сюда. Только когда сервер
       сказал, что гасить есть что: заход во вкладку не пишет в базу зря. */
    const markSeen = useCallback(() => {
        axios.post(`${apiRoot}/api/events/honor_board/seen`, {}, { headers: authHeaders() }).catch(() => {});
    }, [apiRoot, authHeaders]);

    /* pick — заход во вкладку и зов колокола: показываем направление, о котором
       звал колокол (своё, если оно среди вышедших), а если у выбранного
       направления доски за месяц нет, а у другого есть, — то, где есть, а не
       пустую заглушку. Направление, выбранное руками, не трогаем. */
    const load = useCallback(async (period = '', { pick = false, wanted = [] } = {}) => {
        const mine = ticket.current + 1;
        ticket.current = mine;
        const cached = memory.get(memoryKey(userId, period));
        if (cached) {
            setData(cached);
            setError('');
            if (pick) setDepartmentKey((current) => pickDepartment(current, cached.boards, wanted));
        }
        setLoading(true);
        try {
            const response = await axios.get(`${apiRoot}/api/events/honor_board`, {
                headers: authHeaders(),
                params: period ? { period } : {},
            });
            if (mine !== ticket.current) return;
            const next = response?.data || {};
            if (next.unseen) markSeen();
            const remembered = { ...next, unseen: false };
            memory.set(memoryKey(userId, period), remembered);
            if (next.period) memory.set(memoryKey(userId, next.period), remembered);
            writeShell(userId, {
                months: Array.isArray(next.periods) && next.periods.length > 0,
                manage: Array.isArray(next.manage_departments) && next.manage_departments.length > 0,
            });
            setData(remembered);
            setError('');
            if (pick) {
                setDepartmentKey((current) => pickDepartment(current, next.boards, wanted));
            }
        } catch (requestError) {
            if (mine !== ticket.current) return;
            if (cached) notify?.('Не удалось обновить доску почёта', 'error');
            else setError(requestError?.response?.data?.error || 'Не удалось загрузить доску почёта');
        } finally {
            if (mine === ticket.current) setLoading(false);
        }
    }, [apiRoot, authHeaders, markSeen, notify, userId]);

    const loadRef = useRef(load);
    loadRef.current = load;
    const focusNonce = focus?.nonce || 0;
    const focusRef = useRef(focus);
    focusRef.current = focus;
    useEffect(() => {
        // Первый заход и каждый новый зов колокола: месяц из уведомления.
        loadRef.current(focusRef.current?.period || '', { pick: true, wanted: focusRef.current?.departments || [] });
    }, [focusNonce]);

    const period = data?.period || '';
    shownPeriod.current = period;
    const periods = useMemo(() => (Array.isArray(data?.periods) ? data.periods : []), [data]);
    const periodOptions = useMemo(() => periods.map((value) => ({ value, label: periodLabel(value) })), [periods]);
    // Направления, которые человек ведёт: тренер — все, глава Фронт-офиса — своё.
    const manageDepartments = useMemo(() => (Array.isArray(data?.manage_departments)
        ? data.manage_departments : []), [data]);
    const department = honorDepartment(departmentKey) || HONOR_DEPARTMENTS[0];
    const board = data?.boards?.[department.key] || null;
    const { main, others } = useMemo(() => splitBoard(board), [board]);
    const avatars = data?.photos || {};
    const honorPhotos = data?.honor_photos || {};

    const openEditor = useCallback(() => {
        // Направление на экране, если человек его ведёт, иначе первое своё.
        // Опубликованная доска на экране — её и правим; пусто — итоги прошлого
        // месяца, их и подводят (день по Алматы знает сервер).
        const key = manageDepartments.includes(department.key) ? department.key : manageDepartments[0];
        if (!key) return;
        setEditorTarget({
            period: data?.boards?.[key] ? period : (data?.default_period || period),
            department: key,
        });
        setEditorOpen(true);
    }, [data, department.key, manageDepartments, period]);

    /* Реакции карточки месяца — в памяти страницы (под обоими ключами месяца:
       и «последний», и сам месяц) и на экране, если показан тот же месяц: у
       того же человека с той же номинацией в другом месяце — своя карточка. */
    const patchReactions = useCallback((periodKey, departmentKey, card, reactions) => {
        const patch = (value) => {
            const board = value?.boards?.[departmentKey];
            if (!board) return value;
            return {
                ...value,
                boards: {
                    ...value.boards,
                    [departmentKey]: {
                        ...board,
                        entries: board.entries.map((entry) => (entry.card === card ? { ...entry, reactions } : entry)),
                    },
                },
            };
        };
        for (const [key, value] of memory) {
            if (value?.period === periodKey) memory.set(key, patch(value));
        }
        setData((prev) => (prev?.period === periodKey ? patch(prev) : prev));
    }, []);

    const react = useCallback((departmentKey, entry, code) => {
        const card = entry?.card;
        if (!card || !period) return;
        const { reactions, sent } = applyReaction(entry.reactions, code);
        patchReactions(period, departmentKey, card, reactions);
        const key = `${period}|${departmentKey}|${card}`;
        const version = (reactVersions.current.get(key) || 0) + 1;
        reactVersions.current.set(key, version);
        const previous = reactQueues.current.get(key) || Promise.resolve();
        const run = previous.catch(() => {}).then(() => axios.post(
            `${apiRoot}/api/events/honor_board/react`,
            { period, department: departmentKey, card, reaction: sent },
            { headers: authHeaders() },
        )).then((response) => {
            // Ответ на устаревший выбор не перебивает более свежий, ещё не отправленный.
            if (reactVersions.current.get(key) === version) {
                patchReactions(period, departmentKey, card,
                    Array.isArray(response?.data?.reactions) ? response.data.reactions : []);
            }
        }).catch((requestError) => {
            if (reactVersions.current.get(key) !== version) return;
            notify?.(requestError?.response?.data?.error || 'Не удалось поставить реакцию', 'error');
            // Правду знает сервер: месяц перечитывается, если он на экране, иначе — при заходе.
            for (const [memoryKeyOf, value] of memory) {
                if (value?.period === period) memory.delete(memoryKeyOf);
            }
            if (shownPeriod.current === period) loadRef.current(period);
        });
        reactQueues.current.set(key, run);
    }, [apiRoot, authHeaders, notify, patchReactions, period]);

    const loadReactors = useCallback((departmentKey, entry, code) => axios.get(
        `${apiRoot}/api/events/honor_board/reactors`,
        { headers: authHeaders(), params: { period, department: departmentKey, card: entry.card, reaction: code } },
    ).then((response) => response?.data || {}), [apiRoot, authHeaders, period]);

    /* Карточка открывает панель реакций там, где её коснулись, — как
       сообщение в Telegram:
         правый щелчок мышью — у курсора (выделенный текст — меню браузера:
           человек хочет копировать);
         долгое нажатие пальцем (телефон) — у пальца; сдвинул палец — это
           прокрутка, а не нажатие. Кнопки внутри карточки («×2», реакции)
           держат своё долгое нажатие сами. */
    const press = useRef(null);
    const cancelPress = () => {
        if (press.current) window.clearTimeout(press.current.timer);
        press.current = null;
    };
    useEffect(() => cancelPress, []);
    const cardEvents = (card) => (card ? {
        onContextMenu: (event) => {
            // Долгое нажатие на Android присылает и contextmenu — его панель уже открыло само нажатие.
            if (event.nativeEvent?.pointerType && event.nativeEvent.pointerType !== 'mouse') {
                event.preventDefault();
                return;
            }
            const bar = reactionBars.current.get(card);
            const selection = typeof window.getSelection === 'function' ? window.getSelection() : null;
            if (!bar || (selection && !selection.isCollapsed)) return;
            event.preventDefault();
            bar.openAt(event.clientX, event.clientY);
        },
        onPointerDown: (event) => {
            if (event.pointerType === 'mouse' || event.target.closest?.('button, a, input, textarea')) return;
            cancelPress();
            const { clientX: x, clientY: y } = event;
            press.current = {
                x,
                y,
                timer: window.setTimeout(() => {
                    press.current = null;
                    const bar = reactionBars.current.get(card);
                    if (!bar) return;
                    navigator.vibrate?.(8);
                    bar.openAt(x, y);
                }, LONG_PRESS_MS),
            };
        },
        onPointerMove: (event) => {
            const start = press.current;
            if (start && Math.hypot(event.clientX - start.x, event.clientY - start.y) > PRESS_SLOP) cancelPress();
        },
        onPointerUp: cancelPress,
        onPointerCancel: cancelPress,
    } : null);

    // key — месяц и карточка: плитка того же места в другом месяце — другой ряд
    // (свой кэш «кто поставил», своя панель), а не тот же с чужими данными.
    const reactionsOf = (entry, dense = false) => (entry?.card ? (
        <ReactionBar
            key={`${period}|${department.key}|${entry.card}`}
            ref={(node) => {
                if (node) reactionBars.current.set(entry.card, node);
                else reactionBars.current.delete(entry.card);
            }}
            reactions={Array.isArray(entry.reactions) ? entry.reactions : []}
            onToggle={(code) => react(department.key, entry, code)}
            loadReactors={(code) => loadReactors(department.key, entry, code)}
            dense={dense}
        />
    ) : null);

    /* Окно опубликовало, сняло или откатило доску — вкладка показывает
       её же: тот месяц и то направление, что в окне. */
    const handleBoardChanged = useCallback(({ period: changedPeriod, department: changedDepartment }) => {
        memory.clear();
        if (changedDepartment) setDepartmentKey(changedDepartment);
        loadRef.current(changedPeriod || '');
    }, []);

    // Без ключевой — только ряды плиток; с ней — раскладка всей доски.
    const screen = { viewport: viewportHeight, top: boardBox.top, caption: boardText.caption, main: boardText.main };
    const layout = main
        ? boardLayout(boardBox.width, others.length, screen)
        : { ...tileLayout(boardBox.width, others.length, screen), inline: false };
    // Доска уже места под неё (плитки не шире maxTile) — стоит по центру.
    const frame = (value) => (value.boardWidth > 0 ? { maxWidth: value.boardWidth, marginInline: 'auto' } : undefined);

    let content;
    if (!data && loading) {
        const skeleton = boardLayout(boardBox.width, 3, { viewport: viewportHeight, top: boardBox.top });
        content = <div style={frame(skeleton)}><BoardSkeleton layout={skeleton} /></div>;
    } else if (!data && error) {
        content = (
            <EmptyCard
                title="Доска почёта не загрузилась"
                text={error}
                action={(
                    <button type="button" className={`${iosBtnSecondary} mt-5`} onClick={() => load(period)}>
                        Повторить
                    </button>
                )}
            />
        );
    } else if (!board) {
        content = periods.length === 0 ? (
            <EmptyCard
                title="Доска почёта пока пуста"
                text="Каждый месяц здесь появляются лучшие сотрудники ОАК, СЗоК и Фронт-офиса"
            />
        ) : (
            <EmptyCard
                title={`Итоги ${periodPhrase(period)} ещё не опубликованы`}
                text={`Как только тренер объявит победителей ${department.genitive}, они появятся здесь`}
            />
        );
    } else {
        const mainCard = main && (
            <HonorMainCard
                entry={main}
                meta={nominationMeta(department.key, main.nomination, main.title, main.icon)}
                tone={toneOf(main, 0)}
                photo={entryPhoto(main, honorPhotos, avatars)}
                gridStyle={mainGridStyle(layout)}
                height={layout.height}
                className={layout.inline ? 'h-full' : ''}
                footer={reactionsOf(main)}
                cardProps={cardEvents(main.card)}
            />
        );
        const tiles = others.map((entry, index) => {
            const dense = layout.tileWidth > 0 && layout.tileWidth < DENSE_TILE;
            return (
                <HonorTile
                    key={`${entry.nomination}-${entry.title}-${index}`}
                    style={layout.inline ? { width: layout.tileWidth } : tileStyle(layout)}
                    className={layout.inline ? 'shrink-0' : ''}
                    height={layout.height}
                    dense={dense}
                    entry={entry}
                    meta={nominationMeta(department.key, entry.nomination, entry.title, entry.icon)}
                    tone={toneOf(entry, index)}
                    photo={entryPhoto(entry, honorPhotos, avatars)}
                    footer={reactionsOf(entry, dense)}
                    cardProps={cardEvents(entry.card)}
                />
            );
        });
        content = layout.inline ? (
            // Одна-две свои номинации: золотая карточка и плитки — одним рядом.
            <div className="flex items-stretch" style={{ gap: layout.gap, ...frame(layout) }} data-honor-layout="row">
                <div className="min-w-0" style={{ width: layout.mainWidth }}>{mainCard}</div>
                {tiles}
            </div>
        ) : (
            <div className="flex flex-col" style={{ gap: layout.gap, ...frame(layout) }} data-honor-layout="stack">
                {mainCard}
                {others.length > 0 && <div className="flex flex-wrap justify-center" style={{ gap: layout.gap }}>{tiles}</div>}
            </div>
        );
    }

    /* Столбик — на gap, а не space-y: окно тренера лежит в нём же, и отступ
       space-y сдвинул бы его затемнение на 16 px ниже края экрана. */
    return (
        <div className="flex flex-col gap-5">
            <div className="flex flex-col gap-2 sm:flex-row sm:items-center">
                <IosSegmented
                    value={department.key}
                    options={DEPARTMENT_OPTIONS}
                    onChange={setDepartmentKey}
                    ariaLabel="Направление"
                    className="w-full sm:w-auto"
                    stretch
                    slide
                />
                <div className="flex items-center gap-2 sm:ml-auto">
                    {/* До ответа сервера — те же элементы того же роста (по
                        оболочке): ряд не появляется с ответом и не сдвигает доску. */}
                    {(data ? periodOptions.length > 0 : shell?.months !== false) && (
                        <CustomSelect
                            className="min-w-0 flex-1 sm:w-[200px] sm:flex-none"
                            variant="ios"
                            value={data ? period : ''}
                            onChange={(value) => load(value)}
                            options={periodOptions}
                            placeholder="Месяц"
                            disabled={!data}
                            ariaLabel="Месяц"
                        />
                    )}
                    {/* Одна кнопка с постоянной подписью: и «заполнить новый
                        месяц», и «поправить показанный» — одно окно. Подпись,
                        меняющаяся по направлению, сдвигала бы список месяцев. */}
                    {(data ? manageDepartments.length > 0 : (shell?.manage ?? managesHonorBoard(user))) && (
                        <button
                            type="button"
                            className={`${iosBtnPrimary} shrink-0`}
                            onClick={openEditor}
                            disabled={!data}
                        >
                            <Pencil size={15} aria-hidden="true" />
                            Заполнить итоги
                        </button>
                    )}
                </div>
            </div>

            <div
                ref={boardRef}
                aria-busy={loading || undefined}
                className={`transition-opacity duration-200 ${data && loading ? 'opacity-60' : ''}`}
            >
                {content}
            </div>

            {editorTarget && (
                <Suspense fallback={null}>
                    <HonorBoardEditor
                        open={editorOpen}
                        target={editorTarget}
                        departments={manageDepartments}
                        apiRoot={apiRoot}
                        authHeaders={authHeaders}
                        notify={notify}
                        onClose={() => setEditorOpen(false)}
                        onBoardChanged={handleBoardChanged}
                    />
                </Suspense>
            )}
        </div>
    );
}
