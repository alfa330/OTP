/* Выбор причины обращения в карточке звонка (владелец, 18.12.2026: «выбор категорий нужно сделать более
 * удобным, … выходит всё сразу, это не так удобно»; из трёх вариантов выбран «Список», «сделай его
 * анимации более плавными»).
 *
 * Как «Настройки» в iOS: на экране один уровень дерева, ветка открывается переходом вглубь. Над уровнем —
 * путь к нему целиком: «Причины › Запрос › L2 (ООЗ)» (владелец, тот же день: «нужно сверху показать путь до
 * данной категории, и чтобы я мог нажать причины и перейти на главный селектор»); любой шаг пути — переход
 * на свой уровень. Переходы — PushView (motion.jsx): уровень въезжает справа, прежний уходит влево, высота
 * меняется плавно. Сверху — поиск по всем уровням сразу: «заверш» — и сразу «Завершение заказа» с веткой.
 * Выбранная причина — голубым с галочкой; после выбора обзор плавно возвращается к началу, а
 * выбранное видно плашками над ним (их рисует карточка). Логика дерева — reasonTree.js.
 */
import React, { useEffect, useMemo, useState } from 'react';
import { Check, ChevronRight, Search, X } from 'lucide-react';

import { iosInput } from '../ui/ios';
import { canAddTopic, countReasons, isTopicPicked, pickedInBranch } from './cardRules';
import { PushView } from './motion';
import { isLeaf, levelAt, livePath, markMatches, nodesAlong, searchLeaves } from './reasonTree';

// С какого числа причин показывать поиск: короткий список видно и так.
const SEARCH_FROM = 9;

function Highlight({ text, query }) {
    return markMatches(text, query).map((part, index) => (
        part.hit
            ? <mark key={index} className="rounded-[3px] bg-transparent font-semibold text-slate-900">{part.text}</mark>
            : <React.Fragment key={index}>{part.text}</React.Fragment>
    ));
}

const PickMark = ({ picked }) => (picked ? <Check size={16} strokeWidth={2.5} className="shrink-0 text-blue-600" aria-hidden="true" /> : null);

const BranchCount = ({ count }) => (count > 0
    ? <span className="rounded-full bg-blue-600 px-1.5 text-[11px] font-semibold tabular-nums text-white">{count}</span>
    : null);

/* Найденные причины — с веткой серым под названием; совпавшее — жирным. */
function SearchResults({ results, query, topics, full, onPick }) {
    if (!results.length) return <p className="px-3 py-3 text-[12.5px] text-slate-500">Такой причины нет.</p>;
    return (
        <ul className="divide-y divide-slate-100">
            {results.map(({ branch, label }) => {
                const node = branch[branch.length - 1];
                const picked = isTopicPicked(topics, branch);
                const parents = branch.slice(0, -1).map((item) => item.title).join(' › ');
                return (
                    <li key={label}>
                        <button type="button" aria-pressed={picked} disabled={!picked && full} onClick={() => onPick(branch)}
                                className={`flex w-full items-center gap-2 px-3 py-2 text-left transition-colors duration-200 disabled:opacity-40 ${
                                    picked ? 'bg-blue-50' : 'hover:bg-slate-50 active:bg-slate-100'}`}>
                            <span className="min-w-0 flex-1">
                                <span className={`block text-[14px] leading-snug ${picked ? 'font-medium text-blue-800' : 'text-slate-800'}`}>
                                    <Highlight text={node.title} query={query} />
                                </span>
                                {parents && (
                                    <span className="block text-[12px] leading-snug text-slate-500"><Highlight text={parents} query={query} /></span>
                                )}
                            </span>
                            <PickMark picked={picked} />
                        </button>
                    </li>
                );
            })}
        </ul>
    );
}

/* Путь к уровню на экране: «Причины» — основные причины, дальше — ветка. Всё, кроме последнего шага, —
   ссылка на свой уровень; длинный путь переносится по шагам (шеврон — вместе со своим шагом), а не режется. */
function PathBar({ nodes, onGo }) {
    const steps = [{ id: 'root', title: 'Причины' }, ...nodes];
    return (
        <nav aria-label="Путь к причине"
             className="flex flex-wrap items-center gap-y-0.5 border-b border-slate-100 bg-slate-50/80 px-1.5 py-1.5 text-[13.5px] leading-snug">
            {steps.map((step, depth) => (
                <span key={step.id} className="inline-flex min-w-0 max-w-full items-center">
                    {depth > 0 && <ChevronRight size={14} className="shrink-0 text-slate-300" aria-hidden="true" />}
                    {depth === steps.length - 1 ? (
                        <span aria-current="location" className="min-w-0 break-words px-1.5 py-1 font-semibold text-slate-900">{step.title}</span>
                    ) : (
                        <button type="button" onClick={() => onGo(depth)}
                                className="min-w-0 break-words rounded-md px-1.5 py-1 text-left font-medium text-blue-600 transition-colors duration-200 hover:bg-blue-50 active:bg-blue-100">
                            {step.title}
                        </button>
                    )}
                </span>
            ))}
        </nav>
    );
}

/* Один уровень дерева, над ним — путь к нему (у основных причин пути нет). */
function Level({ tree, path, setPath, topics, full, onPick }) {
    const nodes = nodesAlong(tree, path);
    const level = levelAt(tree, path);
    return (
        <>
            {nodes.length > 0 && <PathBar nodes={nodes} onGo={(depth) => setPath(path.slice(0, depth), -1)} />}
            <ul className="divide-y divide-slate-100">
                {level.map((node) => {
                    const leaf = isLeaf(node);
                    const branch = [...nodes, node];
                    const picked = leaf && isTopicPicked(topics, branch);
                    return (
                        <li key={node.id}>
                            <button type="button" aria-pressed={leaf ? picked : undefined} disabled={leaf && !picked && full}
                                    onClick={() => (leaf ? onPick(branch) : setPath([...path, node.id], 1))}
                                    className={`flex w-full items-center gap-2 px-3 py-2.5 text-left text-[14px] transition-colors duration-200 disabled:opacity-40 ${
                                        picked ? 'bg-blue-50 font-medium text-blue-800' : 'text-slate-800 hover:bg-slate-50 active:bg-slate-100'}`}>
                                <span className="min-w-0 flex-1 leading-snug">{node.title}</span>
                                {!leaf && <BranchCount count={pickedInBranch(topics, node)} />}
                                {leaf ? <PickMark picked={picked} /> : <ChevronRight size={16} className="shrink-0 text-slate-300" aria-hidden="true" />}
                            </button>
                        </li>
                    );
                })}
            </ul>
        </>
    );
}

export default function ReasonPicker({ reasons, topics, limit = 5, onToggle, resetKey = '' }) {
    const [query, setQuery] = useState('');
    const [path, setPathState] = useState([]);
    const [direction, setDirection] = useState(1);
    // Другой звонящий или другая карточка — обзор с начала.
    useEffect(() => { setPathState([]); setQuery(''); }, [resetKey]);
    const tree = reasons || [];
    const live = livePath(tree, path);
    const full = !canAddTopic(topics, limit);
    const total = countReasons(tree);
    const searching = Boolean(query.trim());
    const results = useMemo(() => searchLeaves(tree, query), [tree, query]);
    const setPath = (next, dir = 1) => { setDirection(dir); setPathState(next); };
    // Причину выбрали — обзор плавно возвращается к началу: выбранное видно плашками над ним.
    const pick = (branch) => { onToggle(branch); setQuery(''); setPath([], -1); };

    return (
        <div className="space-y-2">
            {total >= SEARCH_FROM && (
                <label className="relative block">
                    <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" aria-hidden="true" />
                    <input value={query} onChange={(event) => setQuery(event.target.value)} aria-label="Найти причину"
                           placeholder="Найти причину по всем уровням" className={`${iosInput} py-2 pl-9 pr-9`} />
                    {query && (
                        <button type="button" onClick={() => setQuery('')} aria-label="Очистить поиск"
                                className="absolute right-2 top-1/2 grid h-6 w-6 -translate-y-1/2 place-items-center rounded-full bg-slate-300/70 text-white hover:bg-slate-400">
                            <X size={12} strokeWidth={3} />
                        </button>
                    )}
                </label>
            )}
            <div className="overflow-hidden rounded-xl bg-white ring-1 ring-slate-200/70">
                {/* Поиск ↔ обзор — сменой без сдвига; уровни обзора — переходом, как в iOS. */}
                <PushView viewKey={searching ? 'search' : 'browse'} direction={0}>
                    {searching ? (
                        <SearchResults results={results} query={query} topics={topics} full={full} onPick={pick} />
                    ) : (
                        <PushView viewKey={live.join('.') || 'root'} direction={direction}>
                            <Level tree={tree} path={live} setPath={setPath} topics={topics} full={full} onPick={pick} />
                        </PushView>
                    )}
                </PushView>
            </div>
        </div>
    );
}
