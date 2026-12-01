import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronRight, FileText, Folder, FolderOpen, Layers, Loader2, Search } from 'lucide-react';
import { iosCard } from '../ui/ios';
import { getScrollContainer } from './scrollContainer';
import { groupByType } from './articleTypes';

/* Правая колонка витрины — оглавление раздела: дерево «отдел → раздел → статьи».
 *
 * Статьи ЛЕЖАТ ВНУТРИ своих разделов и раскрываются по нажатию, как в исходной
 * вике. Плоский список всех статей под деревом, который был здесь сначала, на
 * реальном содержимом (36 статей) превращал панель в бесконечную ленту и рвал
 * связь статьи с разделом: человек видел «Оператор (14)», а ниже — те же
 * четырнадцать вперемешку с чужими.
 *
 * По умолчанию раскрыты только отделы, разделы свёрнуты: свёрнутое дерево
 * целиком помещается в панель, и прокручивать ничего не нужно.
 *
 * Поиск здесь — фильтр по оглавлению (по названиям, на клиенте), в отличие от
 * полнотекстового поиска в центре: тот ищет ПО ТЕКСТУ статей и отвечает
 * карточками со сниппетами. Пока они делают разное, два поля рядом оправданы.
 */

// Ключ свёрнутости для группы «Без раздела»: id пространств — числа, строка с
// ними не пересечётся.
const ORPHANS = 'orphans';

const DESKTOP = '(min-width: 1024px)';
const GAP = 16;             // тот же отступ, что и sticky top-4
const MIN_HEIGHT = 240;     // ниже этого панель бесполезна, лучше дать ей вылезти

/* Панель обязана помещаться в экран, а не быть высотой 100vh.
 *
 * Липкая панель начинается НИЖЕ шапки раздела и вкладок, поэтому max-height в
 * 100vh уводил её низ за нижний край окна: у человека появлялись две полосы
 * прокрутки сразу — своя у панели и общая у страницы, и чтобы добраться до дна
 * списка, приходилось сперва прокрутить сайт. Считаем высоту от фактического
 * расстояния до низа окна.
 *
 * Стиль пишем прямо в DOM, без useState: пересчёт идёт на каждый кадр прокрутки,
 * а перерисовывать из-за него всё дерево панели незачем.
 */
function useFitToViewport(ref) {
    useEffect(() => {
        const el = ref.current;
        if (!el) return undefined;

        const desktop = window.matchMedia(DESKTOP);
        const apply = () => {
            if (!desktop.matches) { el.style.maxHeight = ''; return; }
            const top = el.getBoundingClientRect().top;
            el.style.maxHeight = `${Math.max(MIN_HEIGHT, window.innerHeight - top - GAP)}px`;
        };

        apply();
        // Прокручивается .main-content портала; window — только запасной путь,
        // если раздел когда-нибудь окажется вне этого каркаса.
        const scroller = getScrollContainer(el) || window;
        scroller.addEventListener('scroll', apply, { passive: true });
        window.addEventListener('resize', apply);
        desktop.addEventListener('change', apply);
        return () => {
            scroller.removeEventListener('scroll', apply);
            window.removeEventListener('resize', apply);
            desktop.removeEventListener('change', apply);
        };
    }, [ref]);
}

const rowBase = 'flex w-full items-center gap-1.5 rounded-lg py-1.5 pr-2.5 text-left text-[12.5px] transition';

/* Полоска между типами статей внутри раздела: подпись и волосяная линия.
 *
 * Намеренно НЕ кнопка и не сворачивается. Раздел уже раскрывается нажатием, и
 * вторая раскрывашка внутри него дала бы два уровня, которые надо открывать
 * подряд, чтобы дойти до статьи. Здесь нужно только разделить: где кончаются
 * должностные инструкции и начинаются обычные статьи. */
const TypeStrip = ({ label, depth }) => (
    <div
        style={{ paddingLeft: `${18 + depth * 12}px` }}
        className="flex items-center gap-2 pb-0.5 pr-2.5 pt-2 first:pt-0.5"
    >
        <span className="shrink-0 text-[9.5px] font-bold uppercase tracking-[0.07em] text-slate-400">
            {label}
        </span>
        <span className="h-px min-w-0 flex-1 bg-slate-200" />
    </div>
);

/* Строка, которую нашли по нажатию на звено пути в шапке статьи, на миг
   подсвечивается мягким голубым — тем же, что выбор в остальном разделе, —
   чтобы глаз нашёл её в дереве. Дольше держать незачем: это указатель, а не
   выбранное состояние, и через пару секунд строка снова обычная. */
const REVEAL_MS = 1800;
const revealedRow = 'bg-blue-50 ring-1 ring-blue-200/80';

/* Верхний уровень оглавления — отдел (или «Без раздела»). Карточка, а не мелкая
   надпись: в исходной вике это самая заметная строка списка, по ней человек и
   находит свою ветку. */
const GroupCard = ({ title, closed, onToggle, children, revealKey = null, revealed = false }) => (
    <div className="mb-1.5">
        <button
            type="button"
            aria-expanded={!closed}
            onClick={onToggle}
            data-reveal={revealKey || undefined}
            className={`flex w-full items-center gap-2 rounded-xl px-2.5 py-2 text-left shadow-sm ring-1 transition hover:ring-slate-300 ${
                revealed ? 'bg-blue-50 ring-blue-200/80' : 'bg-white ring-slate-200/70'
            }`}
        >
            <Layers size={14} className="shrink-0 text-indigo-500" />
            <span className="min-w-0 flex-1 truncate text-[12.5px] font-bold tracking-[-0.01em] text-slate-900">
                {title}
            </span>
            <ChevronRight
                size={13}
                className={`shrink-0 text-slate-400 transition-transform ${closed ? '' : 'rotate-90'}`}
            />
        </button>
        {!closed && <div className="mt-0.5 pl-1.5">{children}</div>}
    </div>
);

const toggled = (set, key) => {
    const next = new Set(set);
    if (next.has(key)) next.delete(key); else next.add(key);
    return next;
};

export default function WikiIndexPanel({
    tree, articles: perimeter, onOpen, loading,
    /* Раскрытые разделы и свёрнутые отделы — по желанию СНАРУЖИ. Панель
       размонтируется, пока открыта статья (витрина показывает статью вместо
       себя), и своё состояние теряла: человек открывал статью из глубокой
       ветки, жал «К списку» — и находил дерево свёрнутым. Витрина держит его у
       себя (WikiLibrary), а сюда отдаёт вместе с сеттерами useState —
       функциональные обновления панель зовёт и у них. Не переданы — панель
       хранит всё сама, как раньше. */
    openSections: openSectionsProp = null, onOpenSectionsChange = null,
    closedSpaces: closedSpacesProp = null, onClosedSpacesChange = null,
    /* Просьба показать строку: { sectionId | spaceId, nonce } — нажали звено
       пути в шапке статьи. Ветка к этому моменту уже раскрыта витриной;
       панель докручивает до строки и на миг её подсвечивает. */
    reveal = null,
}) {
    /* Оглавление показывает ТОЛЬКО опубликованное.
     *
     * Черновик и архив живут на вкладке «Статьи»: там под них заведены корзины
     * (ARTICLE_BUCKETS на сервере), там же в меню строки стоят «Отправить в
     * черновик» и «Убрать в архив» — то есть там их и разбирают. Здесь они были
     * шумом ровно в той пропорции, в какой ведётся работа: в пространстве
     * «Таксопарки» на 51 опубликованную статью приходится 239 черновиков и 25
     * архивных, и дерево витрины на 84 % состояло из чужой незаконченной
     * работы. Архивные при этом не отличались от живых ничем — плашка была
     * только у черновика.
     *
     * Отсев ЗДЕСЬ, а не в запросе: тот же список уезжает в пикер внутренних
     * ссылок редактора (WikiLibrary: articles={index}), а там цели как раз
     * почти все черновые — фильтр на сервере выключил бы пикер.
     */
    const articles = useMemo(
        () => perimeter.filter((a) => a.status === 'published'),
        [perimeter],
    );
    const [filter, setFilter] = useState('');
    const [ownOpenSections, setOwnOpenSections] = useState(() => new Set());
    const [ownClosedSpaces, setOwnClosedSpaces] = useState(() => new Set());
    const openSections = openSectionsProp || ownOpenSections;
    const setOpenSections = onOpenSectionsChange || setOwnOpenSections;
    const closedSpaces = closedSpacesProp || ownClosedSpaces;
    const setClosedSpaces = onClosedSpacesChange || setOwnClosedSpaces;
    // Ключ строки, подсвеченной по просьбе reveal: `s-<раздел>` или `sp-<отдел>`.
    const [revealed, setRevealed] = useState(null);

    const needle = filter.trim().toLowerCase();
    const match = (text) => !needle || String(text || '').toLowerCase().includes(needle);

    /* Статья может лежать в нескольких разделах — тогда она и в дереве видна в
       каждом из них. Это не дубль: в обоих местах её действительно ищут. */
    const bySection = useMemo(() => {
        const map = new Map();
        articles.forEach((article) => {
            (article.section_ids || []).forEach((id) => {
                if (!map.has(id)) map.set(id, []);
                map.get(id).push(article);
            });
        });
        return map;
    }, [articles]);

    /* Статьи в разделе ЗА ПЕРИМЕТРОМ (например, открытые персональным правилом)
       иначе исчезли бы из оглавления совсем — а открыть их можно, и они есть в
       поиске. Статей совсем без раздела здесь больше не бывает: сервер кладёт
       такую в общий отдел при сохранении (wiki/edit.py: set_sections). */
    const orphans = useMemo(() => {
        const known = new Set();
        tree.forEach(({ rows }) => rows.forEach(({ section }) => known.add(section.id)));
        return articles.filter((a) => !(a.section_ids || []).some((id) => known.has(id)));
    }, [tree, articles]);

    const boxRef = useRef(null);
    useFitToViewport(boxRef);

    /* Звено пути в шапке статьи: докрутить до строки и подсветить её.
       Прокрутка — кадром позже: панель монтируется тем же коммитом, которым
       закрылась статья, и витрина этим же коммитом возвращает страницу наверх
       (WikiLibrary: scrollPortalTo) — её эффект идёт ПОСЛЕ эффектов панели и
       иначе отменил бы нашу прокрутку. На компьютере панель липкая и уже в
       экране, поэтому `nearest` двигает только её собственный список; на
       телефоне оглавление стоит под подборками, и строку ставим в середину
       экрана — у нижнего края её закрыл бы бар. */
    const revealKey = reveal
        ? (reveal.sectionId ? `s-${reveal.sectionId}` : `sp-${reveal.spaceId}`) : null;
    useEffect(() => {
        if (!revealKey) return undefined;
        setRevealed(revealKey);
        const frame = requestAnimationFrame(() => {
            const row = boxRef.current?.querySelector(`[data-reveal="${revealKey}"]`);
            if (!row) return;
            const desktop = window.matchMedia(DESKTOP).matches;
            row.scrollIntoView({ block: desktop ? 'nearest' : 'center', behavior: 'smooth' });
        });
        const timer = setTimeout(() => setRevealed(null), REVEAL_MS);
        return () => { cancelAnimationFrame(frame); clearTimeout(timer); };
    }, [revealKey, reveal?.nonce]);

    const articlesOf = (id) => (bySection.get(id) || []).filter(
        (a) => match(a.title) || match(a.summary));

    /* Кого показывать при фильтрации. Раздел виден, если совпал сам, совпала
       его статья ИЛИ совпал кто-то из потомков — иначе найденный подраздел
       пропадал бы вместе с несовпавшим родителем.
       Строки идут в порядке обхода дерева, поэтому считаем с конца: к моменту
       встречи родителя все его потомки уже посчитаны. */
    const visibleSections = useMemo(() => {
        if (!needle) return null;
        const visible = new Set();
        tree.forEach(({ rows }) => {
            const childHit = [];
            for (let i = rows.length - 1; i >= 0; i -= 1) {
                const { section, depth } = rows[i];
                const own = (bySection.get(section.id) || []).some(
                    (a) => match(a.title) || match(a.summary));
                if (match(section.name) || own || childHit[depth + 1]) {
                    visible.add(section.id);
                    childHit[depth] = true;
                }
                childHit[depth + 1] = false;
            }
        });
        return visible;
    }, [tree, bySection, needle]);

    /* Во время фильтрации раскрываем всё, где есть совпадения: искать в
       свёрнутом дереве бессмысленно. */
    const isOpen = (section) => (needle
        ? visibleSections.has(section.id)
        : openSections.has(section.id));

    /* sectionId — раздел, в чьей ветке нажали статью: витрина запомнит его, и
       путь в шапке статьи пойдёт через него, даже если статья лежит ещё и в
       других разделах («как мы сюда попали»). У группы «Без раздела» его нет. */
    const renderArticle = (article, depth, sectionId = null) => (
        <button
            key={`${article.id}-${depth}`}
            type="button"
            onClick={() => onOpen(article.slug, sectionId)}
            style={{ paddingLeft: `${18 + depth * 12}px` }}
            className={`${rowBase} text-slate-600 hover:bg-white hover:shadow-sm hover:ring-1 hover:ring-slate-200/70`}
        >
            <FileText size={13} className="shrink-0 text-slate-400" />
            <span className="min-w-0 flex-1 truncate">{article.title}</span>
        </button>
    );

    /* Список статей одной ветки: либо плоско, либо с полосками по типам.
       Одна точка на оглавление и на группу «Без раздела» — правило «полоска
       появляется от второго типа» должно быть одним и тем же в обоих местах. */
    const renderArticles = (items, depth, keyPrefix, sectionId = null) => {
        const groups = groupByType(items);
        if (!groups) return items.map((article) => renderArticle(article, depth, sectionId));
        return groups.flatMap((group) => [
            <TypeStrip key={`${keyPrefix}-${group.key}`} label={group.label} depth={depth} />,
            ...group.items.map((article) => renderArticle(article, depth, sectionId)),
        ]);
    };

    const renderSpace = ({ space, rows }) => {
        const spaceClosed = !needle && closedSpaces.has(space.id);

        /* Строки приходят в порядке обхода дерева, поэтому свёрнутую ветку
           отсекаем курсором глубины: всё, что глубже свёрнутого раздела, —
           его потомки. Отдельная рекурсивная структура ради этого не нужна. */
        let hideDeeperThan = null;
        const body = [];

        rows.forEach(({ section, depth }) => {
            if (hideDeeperThan !== null && depth > hideDeeperThan) return;
            hideDeeperThan = null;

            const own = articlesOf(section.id);
            const open = isOpen(section);

            // При фильтрации прячем ветки, где ничего не нашлось ни у самого
            // раздела, ни у его потомков.
            if (needle && !visibleSections.has(section.id)) { hideDeeperThan = depth; return; }

            /* Считаем ТОЛЬКО загруженные статьи раздела. Запасной
               section.readable_count отсюда убран: он приходит с сервера по
               всему периметру и потому не знал про обрезанное оглавление —
               раздел показывал «(29)» и раскрывался пустым. Пока цифра
               считается по тому же списку, который раскрывается, разойтись
               им негде. */
            const count = own.length;

            /* Нажатие ТОЛЬКО раскрывает раздел. Фильтровать им главный экран
               было ошибкой: человек искал, какие статьи ему подходят, а вместо
               списка получал перерисованный центр с теми же статьями. */
            body.push(
                <button
                    key={section.id}
                    type="button"
                    aria-expanded={open}
                    onClick={() => setOpenSections((prev) => toggled(prev, section.id))}
                    data-reveal={`s-${section.id}`}
                    style={{ paddingLeft: `${6 + depth * 12}px` }}
                    className={`${rowBase} font-semibold text-slate-800 ${
                        revealed === `s-${section.id}`
                            ? revealedRow
                            : 'hover:bg-white hover:shadow-sm hover:ring-1 hover:ring-slate-200/70'
                    }`}
                >
                    <ChevronRight
                        size={12}
                        className={`shrink-0 text-slate-400 transition-transform ${open ? 'rotate-90' : ''}`}
                    />
                    {open
                        ? <FolderOpen size={14} className="shrink-0 text-amber-500" />
                        : <Folder size={14} className="shrink-0 text-amber-500" />}
                    <span className="min-w-0 flex-1 truncate">{section.name}</span>
                    {/* Счётчик — по видимым статьям: цифра рядом с названием
                        обязана совпасть с тем, что раскроется по нажатию, и
                        считается ровно из них (см. count выше). */}
                    {count > 0 && (
                        <span className="shrink-0 text-[11px] font-medium tabular-nums text-slate-400">({count})</span>
                    )}
                </button>,
            );

            if (open) body.push(...renderArticles(own, depth + 1, `t-${section.id}`, section.id));
            else hideDeeperThan = depth;
        });

        if (body.length === 0) return null;

        return (
            <GroupCard
                key={space.id}
                title={space.name}
                closed={spaceClosed}
                onToggle={() => setClosedSpaces((prev) => toggled(prev, space.id))}
                revealKey={`sp-${space.id}`}
                revealed={revealed === `sp-${space.id}`}
            >
                {body}
            </GroupCard>
        );
    };

    const spaces = tree.map(renderSpace).filter(Boolean);
    const shownOrphans = orphans.filter((a) => match(a.title) || match(a.summary));
    const nothingFound = needle && spaces.length === 0 && shownOrphans.length === 0;

    return (
        /* self-stretch: без него колонка высотой в саму панель, и sticky
           «отлипает», как только её низ уходит вверх. Растянутая на всю строку,
           она даёт панели ездить до конца центральной колонки. */
        <aside className="wiki-m-index lg:w-[272px] lg:shrink-0 lg:self-stretch 2xl:w-[306px]">
            <div
                ref={boxRef}
                className={`${iosCard} flex flex-col overflow-hidden lg:sticky lg:top-4 lg:max-h-[calc(100vh-2.5rem)]`}
            >
                <div className="flex items-center justify-between gap-2 px-3 pb-1 pt-2.5">
                    <span className="flex items-center gap-1.5 text-[10px] font-semibold uppercase tracking-[0.08em] text-slate-500">
                        <Layers size={11} /> Разделы и статьи
                    </span>
                    {/* Число — после ответа: «0» на время загрузки было бы
                        утверждением, которое через полсекунды сменится верным. */}
                    {!loading && (
                        <span className="shrink-0 rounded-full bg-indigo-50 px-1.5 py-0.5 text-[9.5px] font-bold text-indigo-600 tabular-nums">
                            {articles.length}
                        </span>
                    )}
                </div>

                <div className="mx-2.5 mb-1.5 flex items-center gap-1.5 rounded-lg bg-slate-100 px-2.5 py-1.5">
                    <Search size={12} className="shrink-0 text-slate-400" />
                    <input
                        value={filter}
                        onChange={(e) => setFilter(e.target.value)}
                        placeholder="Поиск по оглавлению"
                        className="w-full min-w-0 bg-transparent text-[12px] text-slate-800 placeholder-slate-400 focus:outline-none"
                    />
                </div>

                {/* Серый фон, чтобы карточки отделов читались карточками. */}
                <div className="min-h-0 flex-1 overflow-y-auto bg-slate-50/70 px-1.5 py-1.5">
                    {loading && (
                        <div className="flex items-center justify-center gap-2 py-6 text-slate-400">
                            <Loader2 size={14} className="animate-spin" />
                            <span className="text-[12px]">Загружаем…</span>
                        </div>
                    )}

                    {!loading && spaces}

                    {/* Статьи, не попавшие ни в один ДОСТУПНЫЙ раздел, — своей
                        группой того же вида: иначе они висели бы без заголовка,
                        как будто принадлежат последнему отделу в списке. */}
                    {!loading && shownOrphans.length > 0 && (
                        <GroupCard
                            title="Без раздела"
                            closed={!needle && closedSpaces.has(ORPHANS)}
                            onToggle={() => setClosedSpaces((prev) => toggled(prev, ORPHANS))}
                        >
                            {renderArticles(shownOrphans, 0, 't-orphans')}
                        </GroupCard>
                    )}

                    {!loading && nothingFound && (
                        <div className="px-3 py-5 text-center text-[12px] text-slate-400">
                            В оглавлении ничего не нашлось
                        </div>
                    )}

                    {!loading && !needle && spaces.length === 0 && shownOrphans.length === 0 && (
                        <div className="px-3 py-5 text-center text-[12px] text-slate-400">
                            Статей здесь пока нет
                        </div>
                    )}
                </div>
            </div>
        </aside>
    );
}
