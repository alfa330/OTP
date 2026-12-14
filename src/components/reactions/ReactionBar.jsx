import React, { forwardRef, useCallback, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { SmilePlus } from 'lucide-react';
import ReactionEmoji from './ReactionEmoji';
import ReactionPicker from './ReactionPicker';
import { formatCount, myReaction, quickReactions, reactionOf, readRecent, rememberReaction } from './reactionCatalog';
import { burst, warmUp } from './reactionMotion';
import { hoverOpensHint } from '../common/infoHintPress';

/*
 * Ряд реакций под карточкой — как под сообщением в Telegram: кнопки «реакция ·
 * сколько», своя — голубой (выбранное в портале — мягкий голубой, не чёрный),
 * и кружок «поставить реакцию». Нажатие на чужую реакцию ставит такую же себе,
 * на свою — снимает. Наведение (на телефоне — долгое нажатие) показывает, кто
 * поставил. Выбор — с «взрывом» над кнопкой (reactionMotion.js: burst).
 *
 * reactions — [{reaction, count, mine}] с сервера; onToggle(code) — свой выбор
 * (что уйдёт на сервер, решает родитель через applyReaction);
 * loadReactors(code) -> Promise<{total, people: [{id, name, photo_url}]}>.
 * Через ref: openAt(x, y) — открыть панель у точки (правый щелчок по карточке).
 */

const HOVER_DELAY = 450;
const LONG_PRESS = 480;

const initials = (name) => {
    const parts = String(name || '').trim().split(/\s+/).filter(Boolean);
    return ((parts[0]?.[0] || '') + (parts[1]?.[0] || '')).toUpperCase() || '?';
};

const Avatar = ({ person }) => {
    const [broken, setBroken] = useState(false);
    return (
        <span className="grid h-7 w-7 shrink-0 place-items-center overflow-hidden rounded-full bg-slate-100 text-[11px] font-semibold text-slate-500">
            {person.photo_url && !broken ? (
                <img src={person.photo_url} alt="" className="h-full w-full object-cover" loading="lazy" decoding="async"
                    onError={() => setBroken(true)} />
            ) : initials(person.name)}
        </span>
    );
};

/* Кто поставил реакцию — пузырь над кнопкой, порталом в body. */
const ReactorsPopover = ({ anchor, code, state, onEnter, onLeave }) => {
    const ref = useRef(null);
    const [pos, setPos] = useState(null);
    useLayoutEffect(() => {
        const node = ref.current;
        if (!node || !anchor) return;
        const box = node.getBoundingClientRect();
        const left = Math.min(Math.max(8, anchor.left + anchor.width / 2 - box.width / 2), window.innerWidth - box.width - 8);
        const above = anchor.top - box.height - 8 >= 8;
        setPos({ left, top: above ? anchor.top - box.height - 8 : anchor.bottom + 8 });
    }, [anchor, state]);
    const label = reactionOf(code)?.label || '';
    const people = state?.people || [];
    const more = Math.max(0, (state?.total || 0) - people.length);
    return createPortal(
        <div
            ref={ref}
            role="tooltip"
            onMouseEnter={onEnter}
            onMouseLeave={onLeave}
            className="fixed z-[4300] w-[248px] rounded-2xl border border-slate-200/80 bg-white/95 p-2 text-left shadow-xl ring-1 ring-black/5 backdrop-blur motion-safe:animate-popover-in"
            style={{ left: pos?.left ?? 0, top: pos?.top ?? 0, visibility: pos ? 'visible' : 'hidden' }}
        >
            <div className="flex items-center gap-2 px-1.5 pb-1.5 pt-0.5 text-[12px] font-medium text-slate-500">
                <ReactionEmoji code={code} size={16} />
                <span className="min-w-0 truncate">{label}</span>
                {state?.total > 0 && <span className="ml-auto tabular-nums">{formatCount(state.total)}</span>}
            </div>
            {state?.error ? (
                <p className="px-1.5 pb-1 text-[13px] text-slate-500">Не удалось загрузить</p>
            ) : !state?.people ? (
                <div className="space-y-2 px-1.5 py-1" aria-label="Загрузка">
                    {[0, 1].map((index) => (
                        <div key={index} className="flex items-center gap-2">
                            <span className="h-7 w-7 animate-pulse rounded-full bg-slate-100" />
                            <span className="h-3 w-32 animate-pulse rounded-full bg-slate-100" />
                        </div>
                    ))}
                </div>
            ) : (
                <ul className="max-h-[240px] overflow-y-auto overscroll-contain">
                    {people.map((person) => (
                        <li key={person.id} className="flex items-center gap-2.5 rounded-xl px-1.5 py-1">
                            <Avatar person={person} />
                            <span className="min-w-0 truncate text-[13.5px] text-slate-800">{person.name}</span>
                        </li>
                    ))}
                    {more > 0 && <li className="px-1.5 pb-0.5 pt-1 text-[12.5px] text-slate-500">и ещё {formatCount(more)}</li>}
                </ul>
            )}
        </div>,
        document.body,
    );
};

const ReactionBar = forwardRef(function ReactionBar(
    { reactions = [], onToggle, loadReactors = null, disabled = false, dense = false, className = '' },
    ref,
) {
    const [picker, setPicker] = useState(null);
    const [who, setWho] = useState(null);
    const addRef = useRef(null);
    const pills = useRef(new Map());
    const cache = useRef(new Map());
    const timers = useRef({ show: 0, hide: 0, press: 0 });
    const pressed = useRef(false);
    const mine = myReaction(reactions);

    useEffect(() => () => {
        window.clearTimeout(timers.current.show);
        window.clearTimeout(timers.current.hide);
        window.clearTimeout(timers.current.press);
    }, []);
    useImperativeHandle(ref, () => ({
        openAt: (x, y) => {
            if (disabled) return;
            setWho(null);
            setPicker({ anchor: { left: x, top: y, width: 0, height: 0, bottom: y }, point: true });
        },
    }), [disabled]);

    const pick = useCallback((code) => {
        setPicker(null);
        setWho(null);
        if (disabled) return;
        const adding = mine !== code;
        onToggle?.(code);
        if (!adding) return;
        rememberReaction(code);
        // Кнопка новой реакции появляется этой же перерисовкой — «взрыв» над ней в следующем кадре.
        window.requestAnimationFrame(() => burst(pills.current.get(code), code));
    }, [disabled, mine, onToggle]);

    const closePicker = useCallback((refocus) => {
        setPicker(null);
        if (refocus) addRef.current?.focus();
    }, []);

    // ── Кто поставил ──
    const showWho = useCallback((code, node) => {
        if (!loadReactors || !node) return;
        const item = reactions.find((entry) => entry.reaction === code);
        const key = `${code}:${item?.count || 0}:${item?.mine ? 1 : 0}`;
        const anchor = node.getBoundingClientRect();
        const cached = cache.current.get(key);
        setWho({ code, anchor, state: cached || null });
        if (cached) return;
        loadReactors(code).then((data) => {
            const state = { total: Number(data?.total) || 0, people: Array.isArray(data?.people) ? data.people : [] };
            cache.current.set(key, state);
            setWho((current) => (current?.code === code ? { ...current, state } : current));
        }).catch(() => {
            setWho((current) => (current?.code === code ? { ...current, state: { error: true } } : current));
        });
    }, [loadReactors, reactions]);

    const hideSoon = () => {
        window.clearTimeout(timers.current.show);
        window.clearTimeout(timers.current.hide);
        timers.current.hide = window.setTimeout(() => setWho(null), 160);
    };
    const keepWho = () => window.clearTimeout(timers.current.hide);

    const pillHandlers = (code) => ({
        onPointerEnter: (event) => {
            if (!hoverOpensHint(event.pointerType) || picker) return;
            const node = event.currentTarget;
            window.clearTimeout(timers.current.hide);
            window.clearTimeout(timers.current.show);
            timers.current.show = window.setTimeout(() => showWho(code, node), HOVER_DELAY);
        },
        onPointerLeave: (event) => {
            if (hoverOpensHint(event.pointerType)) hideSoon();
        },
        // Телефон: долгое нажатие — кто поставил (как в Telegram), короткое — реакция.
        onPointerDown: (event) => {
            if (event.pointerType === 'mouse') return;
            pressed.current = false;
            const node = event.currentTarget;
            window.clearTimeout(timers.current.press);
            timers.current.press = window.setTimeout(() => {
                pressed.current = true;
                showWho(code, node);
            }, LONG_PRESS);
        },
        onPointerUp: () => window.clearTimeout(timers.current.press),
        onPointerCancel: () => window.clearTimeout(timers.current.press),
        onContextMenu: (event) => {
            if (event.nativeEvent?.pointerType !== 'mouse' && pressed.current) event.preventDefault();
        },
        onClick: (event) => {
            if (pressed.current) {
                pressed.current = false;
                event.preventDefault();
                return;
            }
            pick(code);
        },
    });

    // Касание мимо пузыря «кто поставил» на телефоне закрывает его.
    useEffect(() => {
        if (!who) return undefined;
        const onDown = (event) => {
            if (event.pointerType === 'mouse') return;
            if (pills.current.get(who.code)?.contains(event.target)) return;
            setWho(null);
        };
        const onScroll = () => setWho(null);
        document.addEventListener('pointerdown', onDown, true);
        window.addEventListener('scroll', onScroll, true);
        return () => {
            document.removeEventListener('pointerdown', onDown, true);
            window.removeEventListener('scroll', onScroll, true);
        };
    }, [who]);

    // dense — узкая плитка (две в ряд на телефоне): кнопки компактнее, чтобы в
    // ряд вставало больше реакций и ряд реже переносился.
    const size = dense ? 16 : 19;
    return (
        <div className={`flex flex-wrap items-center ${dense ? 'gap-1' : 'gap-1.5'} ${className}`} data-reaction-bar="">
            {reactions.map((item) => {
                const label = reactionOf(item.reaction)?.label || item.reaction;
                return (
                    <button
                        key={item.reaction}
                        ref={(node) => {
                            if (node) pills.current.set(item.reaction, node);
                            else pills.current.delete(item.reaction);
                        }}
                        type="button"
                        disabled={disabled}
                        aria-pressed={item.mine}
                        aria-label={`${label}: ${item.count}${item.mine ? ', ваша реакция — нажмите, чтобы снять' : ''}`}
                        // Долгое нажатие на телефоне — «кто поставил»: без выделения текста и
                        // без системного меню картинки (iPhone).
                        className={`inline-flex select-none items-center rounded-full font-semibold tabular-nums transition-colors duration-150 [-webkit-touch-callout:none] active:scale-95 disabled:opacity-60 ${
                            dense ? 'h-7 gap-0.5 pl-1 pr-1.5 text-[12px]' : 'h-8 gap-1 pl-2 pr-2.5 text-[13.5px]'} ${
                            item.mine
                                ? 'bg-blue-50 text-blue-700 ring-1 ring-blue-200 hover:bg-blue-100'
                                : 'bg-slate-100 text-slate-600 hover:bg-slate-200'}`}
                        {...pillHandlers(item.reaction)}
                    >
                        <ReactionEmoji code={item.reaction} size={size} />
                        <span>{formatCount(item.count)}</span>
                    </button>
                );
            })}
            <button
                ref={addRef}
                type="button"
                disabled={disabled}
                aria-label="Поставить реакцию"
                aria-haspopup="menu"
                aria-expanded={Boolean(picker)}
                title="Поставить реакцию"
                onPointerEnter={() => warmUp(quickReactions(readRecent()))}
                onClick={(event) => {
                    setWho(null);
                    // detail 0 — нажали с клавиатуры (Enter, пробел): фокус уйдёт в панель.
                    const keyboard = event.detail === 0;
                    setPicker((current) => (current ? null : { anchor: addRef.current.getBoundingClientRect(), keyboard }));
                }}
                className={`grid shrink-0 place-items-center rounded-full transition hover:bg-slate-100 hover:text-slate-600 active:scale-95 disabled:opacity-50 ${
                    picker ? 'bg-slate-100 text-slate-600' : 'text-slate-400'} ${dense ? 'h-7 w-7' : 'h-8 w-8'}`}
            >
                <SmilePlus size={dense ? 16 : 18} strokeWidth={2} aria-hidden="true" />
            </button>
            {picker && (
                <ReactionPicker anchor={picker.anchor} owner={picker.point ? null : addRef.current} current={mine}
                    keyboard={Boolean(picker.keyboard)} onPick={pick} onClose={closePicker} />
            )}
            {who && !picker && (
                <ReactorsPopover anchor={who.anchor} code={who.code} state={who.state} onEnter={keepWho} onLeave={hideSoon} />
            )}
        </div>
    );
});

export default ReactionBar;
