import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Check, ChevronDown, ChevronRight, Plus, X } from 'lucide-react';
import {
    acceptsArticles, selectableSections, sectionAncestors, sectionPathLabel, sectionTreeRows,
} from './sectionPicker';

/* Выбор раздела деревом: родитель раскрывается, а не лежит в общем списке.
 *
 * Плоский список здесь не работает по устройству самой структуры: у СЗоВ и у ОП
 * ветки называются одинаково — «Руководитель группы», «Супервайзер», «Оператор».
 * В одной выпадашке это шесть строк, из которых три пары неразличимы, и статья
 * уезжает не в ту ветку; заметно это становится только когда её перестают
 * видеть нужные люди.
 *
 * Поведение: нажатие на родителя выбирает его И раскрывает, список остаётся
 * открытым — «положить в ОП целиком» тоже допустимо. Нажатие на конечную ветку
 * выбирает и закрывает. Шеврон раскрывает, ничего не выбирая.
 *
 * Позиционирование и закрытие повторяют CustomSelect (портал + fixed): список
 * обязан переживать overflow модалки редактора, а скролл внутри него самого не
 * должен его закрывать.
 *
 * multiple — статья в нескольких разделах сразу. value тогда массив, нажатие
 * на строку ставит или снимает галочку и список не закрывает, а выбранные
 * разделы стоят над кнопкой плашками с крестиком. Это ОДНА статья в нескольких
 * местах, а не копии: у текста один источник. locked — разделы, из которых
 * человек убирать статью не вправе (сервер спросит can_create и откажет):
 * их плашка без крестика, строка в списке не снимается.
 *
 * forArticles — список выбирает, КУДА положить статью. Тогда ветка отдела с
 * тумблером «Публиковать только в подразделы» остаётся в дереве (под ней её
 * подразделы, и без неё одноимённые «Оператор» СЗоВ и ОП снова неразличимы),
 * но не выбирается: нажатие её раскрывает, подпись говорит почему. Статью, уже
 * лежащую в такой ветке, оттуда снять можно — правило про то, куда кладут.
 * Выбору раздела для доступа (гостевой) правило не нужно — там prop не ставят.
 */

/* Почему строку не выбрать — словами и вплотную к названию, как «уже там» в
   панели переноса: бледная строка без объяснения читается как «сломалось». */
const CLOSED_TITLE = 'Сюда статьи не публикуют — выберите подраздел';
const ClosedMark = () => (
    <span className="shrink-0 text-[10.5px] font-normal text-slate-400">только в подразделы</span>
);

export default function SectionTreeSelect({
    sections = [], spaces = [], value, onChange, disabled = false,
    multiple = false, locked = null, forArticles = false,
}) {
    const [open, setOpen] = useState(false);
    const [coords, setCoords] = useState(null);
    const [query, setQuery] = useState('');
    const [expanded, setExpanded] = useState(() => new Set());
    const btnRef = useRef(null);
    const popRef = useRef(null);
    const searchRef = useRef(null);

    const liveSpaces = useMemo(
        () => (spaces || []).filter((sp) => sp.status !== 'archived'), [spaces]);

    const path = useMemo(
        () => (multiple ? [] : sectionAncestors(sections, value)), [multiple, sections, value]);

    /* Выбор одним списком строк-идентификаторов в обоих режимах: сравнивать
       строками, как и раньше, — API и форма отдают то числа, то строки. */
    const chosen = useMemo(() => {
        if (!multiple) return value === null || value === undefined ? [] : [String(value)];
        return (value || []).map(String);
    }, [multiple, value]);
    const isChosen = (id) => chosen.includes(String(id));
    const isLocked = (id) => !!locked && locked.map(String).includes(String(id));
    const isClosed = (section) => forArticles && !acceptsArticles(section);
    /* Закрытую ветку выбрать нельзя, а уже выбранную (статья там лежит) —
       снять можно, поэтому «нельзя нажать» — это закрытая И не выбранная. */
    const isShut = (section) => isClosed(section) && !isChosen(section.id);

    // Ветка выбранного раздела раскрыта всегда: открыв список, человек обязан
    // увидеть, где стоит текущий выбор, а не искать его по свёрнутым узлам.
    useEffect(() => {
        const next = chosen.flatMap((id) => sectionAncestors(sections, id).slice(0, -1));
        if (!next.length) return;
        setExpanded((prev) => {
            const merged = new Set(prev);
            next.forEach((s) => merged.add(s.id));
            return merged;
        });
    }, [value]);   // eslint-disable-line react-hooks/exhaustive-deps

    const recompute = () => {
        const el = btnRef.current;
        if (!el) return;
        const r = el.getBoundingClientRect();
        const spaceBelow = window.innerHeight - r.bottom;
        const openUp = spaceBelow < 260 && r.top > spaceBelow;
        setCoords({
            left: Math.round(r.left),
            width: Math.round(r.width),
            top: openUp ? undefined : Math.round(r.bottom + 4),
            bottom: openUp ? Math.round(window.innerHeight - r.top + 4) : undefined,
            maxHeight: Math.max(200, Math.round((openUp ? r.top : spaceBelow) - 16)),
        });
    };

    useLayoutEffect(() => { if (open) recompute(); }, [open]);   // eslint-disable-line react-hooks/exhaustive-deps

    useEffect(() => {
        if (!open) { setQuery(''); return undefined; }
        const id = requestAnimationFrame(() => searchRef.current?.focus());
        return () => cancelAnimationFrame(id);
    }, [open]);

    useEffect(() => {
        if (!open) return undefined;
        const onDoc = (e) => {
            if (btnRef.current?.contains(e.target) || popRef.current?.contains(e.target)) return;
            setOpen(false);
        };
        const onScroll = (e) => {
            if (popRef.current && (popRef.current === e.target || popRef.current.contains(e.target))) return;
            recompute();
        };
        const onKey = (e) => {
            if (e.key !== 'Escape') return;
            setOpen(false);
            requestAnimationFrame(() => btnRef.current?.focus());
        };
        document.addEventListener('mousedown', onDoc);
        window.addEventListener('scroll', onScroll, true);
        window.addEventListener('resize', recompute);
        document.addEventListener('keydown', onKey);
        return () => {
            document.removeEventListener('mousedown', onDoc);
            window.removeEventListener('scroll', onScroll, true);
            window.removeEventListener('resize', recompute);
            document.removeEventListener('keydown', onKey);
        };
    }, [open]);

    // Поиск разворачивает дерево в плоский список, но подпись несёт весь путь —
    // иначе в результатах снова окажутся три неразличимых «Супервайзера».
    const searchHits = useMemo(() => {
        const q = query.trim().toLowerCase();
        if (!q) return null;
        return selectableSections(sections)
            .filter((s) => sectionPathLabel(sections, s.id).toLowerCase().includes(q))
            .slice(0, 40);
    }, [sections, query]);

    const toggle = (id) => setExpanded((prev) => {
        const next = new Set(prev);
        if (next.has(id)) next.delete(id); else next.add(id);
        return next;
    });

    /* В режиме нескольких разделов нажатие ставит или снимает галочку и список
       не закрывает: раскладывают статью обычно сразу по двум-трём веткам. */
    const toggleChosen = (section) => {
        if (isChosen(section.id)) {
            if (isLocked(section.id)) return;
            onChange?.((value || []).filter((id) => String(id) !== String(section.id)));
        } else {
            onChange?.([...(value || []), section.id]);
        }
    };

    const choose = (section, hasChildren) => {
        // Ветка «только в подразделы» не выбирается — нажатие ведёт внутрь.
        if (isShut(section)) {
            if (hasChildren) toggle(section.id);
            return;
        }
        if (multiple) {
            toggleChosen(section);
            if (hasChildren) setExpanded((prev) => new Set(prev).add(section.id));
            return;
        }
        onChange?.(section.id);
        if (!hasChildren) {
            setOpen(false);
            requestAnimationFrame(() => btnRef.current?.focus());
            return;
        }
        // У родителя нажатие ещё и раскрывает: чаще всего цель — ветка внутри.
        setExpanded((prev) => new Set(prev).add(section.id));
    };

    const label = multiple
        ? (chosen.length ? 'Добавить раздел' : 'Выберите…')
        : path.length
            ? path.map((s) => s.name).join(' › ')
            : 'Выберите…';

    /* Выбранные разделы, которых нет в списке, — закрытые от этого человека
       ветки или соседняя вика. Назвать их нельзя (рассказали бы о чужом
       разделе), промолчать тоже: он должен знать, что статья лежит где-то ещё
       и что сохранение эти привязки не тронет. */
    const known = useMemo(() => new Set((sections || []).map((s) => String(s.id))), [sections]);
    const chips = multiple ? chosen.filter((id) => known.has(id)) : [];
    const hiddenCount = multiple ? chosen.length - chips.length : 0;

    return (
        <div>
            {chips.length > 0 && (
                <div className="mb-1.5 flex flex-wrap gap-1.5">
                    {chips.map((id) => (
                        <span
                            key={id}
                            className="inline-flex min-w-0 max-w-full items-center gap-1 rounded-lg bg-blue-50 py-1 pl-2.5 pr-1 text-[12px] font-medium text-blue-700 ring-1 ring-blue-100"
                        >
                            <span className="truncate">{sectionPathLabel(sections, id)}</span>
                            {isLocked(id) ? (
                                <span className="w-1" />
                            ) : (
                                <button
                                    type="button"
                                    disabled={disabled}
                                    onClick={() => onChange?.((value || []).filter(
                                        (x) => String(x) !== id))}
                                    aria-label={`Убрать из раздела «${sectionPathLabel(sections, id)}»`}
                                    className="grid h-5 w-5 shrink-0 place-items-center rounded-md text-blue-400 transition hover:bg-blue-100 hover:text-blue-700"
                                >
                                    <X size={12} />
                                </button>
                            )}
                        </span>
                    ))}
                </div>
            )}
            <button
                ref={btnRef}
                type="button"
                disabled={disabled}
                aria-haspopup="tree"
                aria-expanded={open}
                aria-label={multiple ? 'Разделы статьи' : 'Раздел статьи'}
                onClick={() => { if (!disabled) setOpen((v) => !v); }}
                className={`flex w-full items-center justify-between gap-2 rounded-xl bg-white px-3 py-2 text-left text-[12.5px] font-medium ring-1 transition-all ${
                    disabled
                        ? 'cursor-not-allowed text-slate-400 ring-slate-200/70'
                        : 'text-slate-700 ring-slate-200 hover:ring-slate-300'
                }`}
            >
                <span className={`flex min-w-0 items-center gap-1.5 truncate ${
                    path.length ? '' : multiple && chosen.length ? 'text-blue-600' : 'text-slate-400'
                }`}>
                    {multiple && chosen.length > 0 && <Plus size={13} className="shrink-0" />}
                    <span className="truncate">{label}</span>
                </span>
                <ChevronDown size={14} className={`shrink-0 text-slate-400 transition ${open ? 'rotate-180' : ''}`} />
            </button>

            {open && coords && createPortal(
                <div
                    ref={popRef}
                    style={{
                        position: 'fixed',
                        left: coords.left,
                        width: coords.width,
                        top: coords.top,
                        bottom: coords.bottom,
                        maxHeight: coords.maxHeight,
                        zIndex: 9999,
                    }}
                    className="flex flex-col overflow-hidden rounded-xl bg-white shadow-xl ring-1 ring-slate-200"
                >
                    <div className="border-b border-slate-100 p-2">
                        <input
                            ref={searchRef}
                            value={query}
                            onChange={(e) => setQuery(e.target.value)}
                            placeholder="Поиск раздела…"
                            className="w-full rounded-lg bg-slate-50 px-2.5 py-1.5 text-[12.5px] text-slate-700 outline-none ring-1 ring-transparent focus:ring-blue-200"
                        />
                    </div>

                    <div className="min-h-0 flex-1 overflow-y-auto py-1">
                        {searchHits ? (
                            searchHits.length === 0 ? (
                                <div className="px-3 py-6 text-center text-[12.5px] text-slate-400">
                                    Ничего не нашлось
                                </div>
                            ) : searchHits.map((section) => (
                                <button
                                    key={section.id}
                                    type="button"
                                    aria-disabled={isShut(section) || undefined}
                                    title={isShut(section) ? CLOSED_TITLE : undefined}
                                    onClick={() => {
                                        if (isShut(section)) return;
                                        if (multiple) { toggleChosen(section); return; }
                                        onChange?.(section.id);
                                        setOpen(false);
                                    }}
                                    className={`flex w-full items-center gap-2 px-3 py-2 text-left text-[12.5px] transition ${
                                        isShut(section)
                                            ? 'cursor-default text-slate-400'
                                            : `hover:bg-slate-50 ${isChosen(section.id) ? 'text-blue-600' : 'text-slate-700'}`
                                    }`}
                                >
                                    <span className="min-w-0 flex-1 truncate">
                                        {sectionPathLabel(sections, section.id)}
                                    </span>
                                    {isClosed(section) && <ClosedMark />}
                                    {multiple && isChosen(section.id) && (
                                        <Check size={13} className="shrink-0 text-blue-600" />
                                    )}
                                </button>
                            ))
                        ) : liveSpaces.map((space) => {
                            const rows = sectionTreeRows(sections, space.id, expanded);
                            if (!rows.length) return null;
                            return (
                                <div key={space.id}>
                                    {liveSpaces.length > 1 && (
                                        <div className="px-3 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-wide text-slate-400">
                                            {space.name}
                                        </div>
                                    )}
                                    {rows.map(({ section, depth, hasChildren, isOpen }) => (
                                        <div
                                            key={section.id}
                                            className={`flex items-center gap-1 pr-2 transition hover:bg-slate-50 ${
                                                isChosen(section.id) ? 'bg-blue-50/60' : ''
                                            }`}
                                            style={{ paddingLeft: `${8 + depth * 16}px` }}
                                        >
                                            {hasChildren ? (
                                                <button
                                                    type="button"
                                                    // Шеврон раскрывает, НИЧЕГО не выбирая: иначе нельзя
                                                    // заглянуть в ветку, не сменив текущий выбор.
                                                    onClick={(e) => { e.stopPropagation(); toggle(section.id); }}
                                                    className="grid h-6 w-6 shrink-0 place-items-center rounded text-slate-400 hover:bg-slate-100 hover:text-slate-600"
                                                    aria-label={isOpen ? 'Свернуть' : 'Раскрыть'}
                                                >
                                                    {isOpen ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                                                </button>
                                            ) : (
                                                <span className="h-6 w-6 shrink-0" />
                                            )}
                                            <button
                                                type="button"
                                                onClick={() => choose(section, hasChildren)}
                                                aria-disabled={isShut(section) || undefined}
                                                title={multiple && isChosen(section.id) && isLocked(section.id)
                                                    ? 'Убирать статьи из этого раздела вам нельзя'
                                                    : isShut(section) ? CLOSED_TITLE : undefined}
                                                className={`flex min-w-0 flex-1 items-center gap-1.5 py-1.5 text-left text-[12.5px] ${
                                                    isChosen(section.id)
                                                        ? 'font-medium text-blue-600'
                                                        : isShut(section) ? 'text-slate-400' : 'text-slate-700'
                                                }`}
                                            >
                                                <span className="truncate">{section.name}</span>
                                                {isClosed(section) && <ClosedMark />}
                                            </button>
                                            {multiple && isChosen(section.id) && (
                                                <Check size={13} className="shrink-0 text-blue-600" />
                                            )}
                                        </div>
                                    ))}
                                </div>
                            );
                        })}
                    </div>
                </div>,
                document.body,
            )}

            {path.length > 0 && (
                <div className="mt-1 px-1 text-[11.5px] text-slate-400">
                    Статья ляжет в: {path.map((s) => s.name).join(' › ')}
                </div>
            )}
            {/* Главное, что надо сказать про несколько разделов: это не копии.
                Иначе статью «на всякий случай» правят в каждом месте отдельно. */}
            {multiple && chosen.length > 1 && (
                <div className="mt-1 px-1 text-[11.5px] leading-relaxed text-slate-400">
                    Одна статья в {chosen.length} разделах, без копий: правка видна везде.
                </div>
            )}
            {hiddenCount > 0 && (
                <div className="mt-0.5 px-1 text-[11.5px] leading-relaxed text-slate-400">
                    {hiddenCount === 1
                        ? 'Ещё в одном разделе, которого нет в этом списке, — он сохранится.'
                        : `Ещё в ${hiddenCount} разделах, которых нет в этом списке, — они сохранятся.`}
                </div>
            )}
        </div>
    );
}
