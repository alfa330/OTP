/* Выбор статьи для внутренней ссылки.
 *
 * Зачем отдельное окно. До сих пор ссылка в редакторе ставилась через
 * window.prompt('Адрес ссылки') — то есть человек, желавший сослаться на
 * «Тарифы», должен был выйти из редактора, найти статью, скопировать адрес и
 * вернуться. Практически это значило, что внутренних ссылок никто не ставил.
 *
 * Откуда список. Из УЖЕ ЗАГРУЖЕННОГО оглавления витрины (WikiLibrary.index):
 * оно приезжает при открытии вики одним разбитым на страницы запросом и живёт,
 * пока открыт редактор, — редактор монтируется ранним возвратом внутри того же
 * компонента. Значит пикер стоит НОЛЬ запросов и ноль байт.
 *
 * Почему не /api/wiki/search и не /api/wiki/suggest:
 *   * /search пишет КАЖДЫЙ запрос в wiki_search_log, а из этого журнала
 *     собирается отчёт «что ищут» на вкладке «Аналитика». Пикер с подсказкой на
 *     каждое нажатие засыпал бы отчёт обрывками названий статей;
 *   * /suggest отдаёт жёстко 5 строк (limit в роуте не читается) — для выбора
 *     статьи из трёх сотен этого мало.
 * Оба, вдобавок, стоят пересчёта периметра на каждое нажатие.
 *
 * Границу пространства пикер получает даром: index грузится с space_id, то есть
 * это ровно тот периметр витрины, в котором человек и работает. Предложить
 * статью соседней вики он не может — а именно так выглядел дефект справочника
 * офисов, который уже чинили.
 *
 * ЗАГОЛОВКИ СТАТЬИ (08.12.2026, «как в гугл доксах»): стрелка справа у строки
 * раскрывает заголовки статьи, и ссылка встаёт прямо на выбранный. Нажатие на
 * саму строку по-прежнему ставит ссылку на статью целиком — главный случай не
 * спрятан за лишним шагом. Заголовков в оглавлении нет, поэтому раскрытие стоит
 * одного запроса статьи (loadHeadings у редактора), и только по нажатию.
 * Якоря — по тому же правилу, что на витрине (headingAnchor.js), и из того же
 * очищенного DOMPurify текста: санитайзер снимает id, совпадающие с полями
 * document, и окно не должно предложить якорь, которого на витрине не будет.
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import DOMPurify from 'dompurify';
import { ChevronRight, FileText, Hash, Loader2, Search } from 'lucide-react';

import { IosBadge, IosModal, iosInput } from '../ui/ios.jsx';
import { typeBadge } from './articleTypes.js';
import { collectAnchorHeadings } from './headingAnchor.js';
import { LINK_TARGET_LIMIT, linkTargetRows } from './linkTargets.js';

/** Заголовки статьи с якорями: [{ id, text, level }] — по телу статьи. */
export const articleOutline = (html) => {
    if (!html || typeof DOMParser === 'undefined') return [];
    const clean = DOMPurify.sanitize(String(html));
    const doc = new DOMParser().parseFromString(`<!DOCTYPE html><body>${clean}</body>`, 'text/html');
    return collectAnchorHeadings(doc.body).map(({ id, text, level }) => ({ id, text, level }));
};

export default function ArticlePicker({ open, articles = [], currentId = null,
                                        onPick, onClose, loadHeadings = null }) {
    const [query, setQuery] = useState('');
    const inputRef = useRef(null);
    // Раскрытая статья (слаг) и её заголовки: {status: loading|ready|error, items}.
    const [expanded, setExpanded] = useState(null);
    const [outlines, setOutlines] = useState({});

    // Открыли окно — курсор сразу в поиске: выбор статьи начинается с набора
    // названия, и лишний клик здесь ничем не оправдан.
    useEffect(() => {
        if (!open) return undefined;
        setQuery('');
        // Заголовки — заново при каждом открытии: статью могли поправить.
        setExpanded(null);
        setOutlines({});
        const timer = setTimeout(() => inputRef.current?.focus(), 60);
        return () => clearTimeout(timer);
    }, [open]);

    /* Только опубликованные и не сама правимая статья — правило и его причины
       в linkTargets.js («черновики и архивные не показывать», 08.12.2026). */
    const { rows, onlyHidden } = useMemo(
        () => linkTargetRows(articles, currentId, query), [articles, currentId, query]);

    const toggleOutline = (row) => {
        if (expanded === row.slug) {
            setExpanded(null);
            return;
        }
        setExpanded(row.slug);
        const known = outlines[row.slug];
        if (known && known.status !== 'error') return;
        setOutlines((prev) => ({ ...prev, [row.slug]: { status: 'loading', items: [] } }));
        Promise.resolve(loadHeadings(row))
            .then((items) => setOutlines((prev) => ({
                ...prev, [row.slug]: { status: 'ready', items: Array.isArray(items) ? items : [] },
            })))
            .catch(() => setOutlines((prev) => ({
                ...prev, [row.slug]: { status: 'error', items: [] },
            })));
    };

    return (
        <IosModal
            open={open}
            onClose={onClose}
            title="Ссылка на статью"
            subtitle={loadHeadings
                ? 'Статья или её заголовок — по стрелке справа'
                : 'Выберите статью — в текст встанет ссылка на неё'}
            maxWidth="max-w-xl"
        >
            <div className="space-y-3">
                <div className="relative">
                    <Search size={15} className="absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                    <input
                        ref={inputRef}
                        value={query}
                        onChange={(e) => setQuery(e.target.value)}
                        placeholder="Название или адрес статьи"
                        className={`${iosInput} pl-9`}
                    />
                </div>

                {rows.length === 0 ? (
                    <p className="px-1 py-6 text-center text-[13px] text-slate-500">
                        {articles.length === 0
                            ? 'Оглавление ещё загружается'
                            : onlyHidden
                                // Нашлись только черновики и архив — их окно не
                                // предлагает (linkTargets.js), и это говорится.
                                ? 'Среди опубликованных статей ничего не нашлось'
                                : 'Ничего не нашлось'}
                    </p>
                ) : (
                    <div className="overflow-hidden rounded-2xl ring-1 ring-slate-200/70">
                        {rows.map((row, i) => {
                            const type = typeBadge(row.article_type);
                            const isOpen = expanded === row.slug;
                            const outline = outlines[row.slug];
                            return (
                                <div key={row.id} className={i ? 'border-t border-slate-100' : ''}>
                                    <div className="flex items-stretch bg-white">
                                        <button
                                            type="button"
                                            onClick={() => onPick?.(row)}
                                            className="flex min-w-0 flex-1 items-center gap-2.5 py-2.5 pl-3.5 pr-2 text-left
                                                       transition hover:bg-slate-50 active:bg-slate-100"
                                        >
                                            <FileText size={15} className="shrink-0 text-slate-400" />
                                            <span className="min-w-0 flex-1">
                                                <span className="block truncate text-[13.5px] font-medium text-slate-900">
                                                    {row.title}
                                                </span>
                                                <span className="block truncate text-[11.5px] text-slate-500">
                                                    {row.slug}
                                                </span>
                                            </span>
                                            {type?.label && (
                                                <IosBadge tone={type.tone || 'slate'}>{type.label}</IosBadge>
                                            )}
                                        </button>
                                        {loadHeadings && (
                                            <button
                                                type="button"
                                                onClick={() => toggleOutline(row)}
                                                aria-expanded={isOpen}
                                                aria-label={`Заголовки статьи «${row.title}»`}
                                                title="Заголовки статьи"
                                                className="grid w-11 shrink-0 place-items-center text-slate-400 transition
                                                           hover:bg-slate-50 hover:text-slate-700 active:bg-slate-100"
                                            >
                                                <ChevronRight
                                                    size={16}
                                                    className={`transition-transform duration-200 ${isOpen ? 'rotate-90' : ''}`}
                                                />
                                            </button>
                                        )}
                                    </div>
                                    {isOpen && (
                                        <div className="border-t border-slate-100 bg-slate-50/70 px-2 py-1.5">
                                            {(!outline || outline.status === 'loading') && (
                                                <p className="flex items-center gap-2 px-2 py-1.5 text-[12.5px] text-slate-500">
                                                    <Loader2 size={13} className="animate-spin" /> Загружаем заголовки…
                                                </p>
                                            )}
                                            {outline?.status === 'error' && (
                                                <p className="px-2 py-1.5 text-[12.5px] text-slate-500">
                                                    Не удалось загрузить заголовки — нажмите стрелку ещё раз
                                                </p>
                                            )}
                                            {outline?.status === 'ready' && outline.items.length === 0 && (
                                                <p className="px-2 py-1.5 text-[12.5px] text-slate-500">
                                                    В статье нет заголовков
                                                </p>
                                            )}
                                            {outline?.status === 'ready' && outline.items.map((heading) => (
                                                <button
                                                    key={heading.id}
                                                    type="button"
                                                    onClick={() => onPick?.(row, heading)}
                                                    className="flex w-full items-center gap-2 rounded-lg py-1.5 pr-2 text-left
                                                               text-[13px] text-slate-700 transition hover:bg-white hover:text-slate-900
                                                               active:bg-slate-100"
                                                    style={{ paddingLeft: `${8 + (heading.level - 1) * 14}px` }}
                                                >
                                                    <Hash size={12} className="shrink-0 text-slate-400" />
                                                    <span className="min-w-0 flex-1 truncate">{heading.text}</span>
                                                </button>
                                            ))}
                                        </div>
                                    )}
                                </div>
                            );
                        })}
                    </div>
                )}

                {/* Оговорка стоит У СПИСКА, а не подвалом: обрез в 50 строк
                    иначе читается как «статей всего столько». */}
                {rows.length >= LINK_TARGET_LIMIT && (
                    <p className="px-1 text-[11.5px] text-slate-500">
                        Показаны первые {LINK_TARGET_LIMIT} — уточните запрос.
                    </p>
                )}
            </div>
        </IosModal>
    );
}
