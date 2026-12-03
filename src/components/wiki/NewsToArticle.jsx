import React, { useEffect, useRef, useState } from 'react';
import axios from 'axios';
import {
    AlertTriangle, Check, FilePlus2, FileText, Loader2, RotateCw, Sparkles,
} from 'lucide-react';
import { iosBtnPrimary, iosBtnSecondary, iosGroupLabel, IosModal } from '../ui/ios';
import {
    CREATE, candidateWhere, checkSummary, chosenCandidate, closenessLabel, initialChoice,
    primaryLabel, targetsUnavailable,
} from './newsArticle';

/* «Сохранить в вики» — шаг после публикации новости (просьба владельца
 * 03.12.2026): «должна быть подсказка, что можно опубликовать данную
 * информацию в виде статьи, но перед этим ИИ должен по статьям проверить, есть
 * ли похожая по смыслу, — и два варианта: обновить существующую или
 * опубликовать новую статью».
 *
 * ЭКРАН, А НЕ ВТОРОЕ ОКНО. После «Опубликовать» форма новости не закрывается,
 * а сдвигом переходит сюда — как второй уровень «Настроек». Окно поверх окна
 * дало бы двойное затемнение и два «закрыть» об одном деле. Отдельным окном
 * (NewsArticleOffer) экран открывается только там, где формы нет вовсе, —
 * после «Опубликовать» из меню черновика.
 *
 * ИИ ЗДЕСЬ ТОЛЬКО ИЩЕТ. Правку статьи или новую статью он готовит уже в
 * редакторе (WikiAiDraft.jsx), и сохраняет её человек: здесь он лишь выбирает,
 * куда записать новость. Ничего не публикуется само.
 *
 * Без «i»: в окне новости уже стоят серые IosHint, а второй вид значка в
 * одном окне — шум. Всё, что надо знать, сказано строкой на месте.
 */

const errText = (e, fallback) => e?.response?.data?.error || e?.message || fallback;

/* Похожие статьи для новости. Спрашиваем один раз на новость и только пока
 * экран открыт; ответ, пришедший после ухода с экрана, отбрасываем. */
export function useNewsArticleTargets({ base, headers, news, spaceId, active }) {
    const [state, setState] = useState(
        { loading: false, data: null, error: '', unavailable: false });
    const [choice, setChoice] = useState(CREATE);
    const [attempt, setAttempt] = useState(0);
    /* headers приходят новым объектом на чужих рендерах — держим ссылкой, а
       не зависимостью, иначе поиск уходил бы заново на каждый рендер. */
    const headersRef = useRef(headers);
    useEffect(() => { headersRef.current = headers; }, [headers]);
    const key = news ? JSON.stringify([news.id || null, news.title, news.body]) : '';

    useEffect(() => {
        if (!active || !key || !base) return undefined;
        let alive = true;
        setState({ loading: true, data: null, error: '', unavailable: false });
        setChoice(CREATE);
        axios.post(`${base}/articles/from-news/targets`, {
            title: news.title, body: news.body, space_id: spaceId || undefined,
        }, { headers: headersRef.current })
            .then((r) => {
                if (!alive) return;
                setState({ loading: false, data: r.data || {}, error: '', unavailable: false });
                setChoice(initialChoice(r.data));
            })
            .catch((e) => {
                if (!alive) return;
                // Сервер без этих дверей — экрана нет вовсе (newsArticle.targetsUnavailable).
                setState(targetsUnavailable(e)
                    ? { loading: false, data: null, error: '', unavailable: true }
                    : { loading: false, data: null, unavailable: false,
                        error: errText(e, 'Не удалось проверить статьи') });
            });
        return () => { alive = false; };
        // news читается через key: тот же текст — тот же поиск.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [active, key, base, spaceId, attempt]);

    return { ...state, choice, setChoice, retry: () => setAttempt((n) => n + 1) };
}

/* Строка выбора — как у «Вопросов операторов» (WikiQuestions: TargetOption):
   выбранное — мягкой голубой заливкой с галочкой, а не чёрным. */
function Option({ icon: Icon, selected, disabled, onSelect, title, hint }) {
    return (
        <button
            type="button"
            role="radio"
            aria-checked={selected}
            disabled={disabled}
            onClick={onSelect}
            className={`flex w-full items-start gap-2.5 border-b border-slate-100 px-3.5 py-3 text-left transition last:border-b-0 disabled:cursor-not-allowed disabled:opacity-50 ${
                selected ? 'bg-blue-50/70' : 'bg-white hover:bg-slate-50'}`}
        >
            <Icon size={16} className={`mt-[2px] shrink-0 ${selected ? 'text-blue-600' : 'text-slate-400'}`} />
            <span className="min-w-0 flex-1">
                <span className="block break-words text-[14px] text-slate-900">{title}</span>
                {hint && <span className="mt-0.5 block truncate text-[12px] text-slate-500">{hint}</span>}
            </span>
            {selected && <Check size={16} className="mt-[2px] shrink-0 text-blue-600" />}
        </button>
    );
}

/* Тело экрана. Что новость вышла, говорит заголовок окна («Новость
   опубликована»): окно не закрылось, и без этого не видно, что она ушла.
   Строкой в теле это было бы вторым «опубликовано» подряд. */
export function NewsArticleChoice({ targets, news }) {
    const { loading, data, error, choice, setChoice, retry } = targets;
    const candidates = data?.candidates || [];
    const summary = data ? checkSummary(data) : '';
    const photos = Number(news?.photoCount) || 0;
    const chosen = chosenCandidate(data, choice);

    return (
        <div className="space-y-4">
            <div className="flex items-start gap-3 rounded-2xl bg-slate-50 px-4 py-3.5 ring-1 ring-slate-200/60">
                <span className="mt-[1px] grid h-8 w-8 shrink-0 place-items-center rounded-xl bg-white text-indigo-500 shadow-sm ring-1 ring-slate-200/70">
                    <Sparkles size={16} />
                </span>
                <div className="min-w-0">
                    <p className="text-[14.5px] font-semibold text-slate-900">Сохранить и в вики?</p>
                    <p className="mt-0.5 text-[13px] leading-relaxed text-slate-500">
                        Эти сведения можно оформить статьёй: она останется в базе знаний,
                        её найдут поиском, и по ней ответит помощник.
                    </p>
                </div>
            </div>

            {loading && (
                <div className="flex items-center gap-2 px-1 text-[13px] text-slate-600" role="status">
                    <Loader2 size={15} className="animate-spin text-slate-400" />
                    ИИ ищет похожие статьи…
                </div>
            )}

            {error && (
                <div className="flex flex-wrap items-center gap-2 px-1 text-[13px] text-rose-600">
                    <AlertTriangle size={15} className="shrink-0" />
                    <span>{error}</span>
                    <button
                        type="button"
                        onClick={retry}
                        className="inline-flex items-center gap-1 rounded-lg px-2 py-1 text-[12.5px] font-medium text-blue-600 transition hover:bg-blue-50"
                    >
                        <RotateCw size={13} /> Повторить
                    </button>
                </div>
            )}

            {data && !candidates.length && (
                <div className="flex items-center gap-2 px-1 text-[13px] text-slate-600">
                    {data.degraded
                        ? <AlertTriangle size={15} className="shrink-0 text-amber-500" />
                        : <Check size={15} className="shrink-0 text-emerald-600" />}
                    {summary}
                </div>
            )}

            {data && candidates.length > 0 && (
                <div className="space-y-1.5">
                    <p className={iosGroupLabel}>Куда сохранить</p>
                    <div className="overflow-hidden rounded-xl ring-1 ring-slate-200/70" role="radiogroup"
                         aria-label="Куда сохранить новость">
                        {candidates.map((item) => (
                            <Option
                                key={item.article_id}
                                icon={FileText}
                                selected={choice === item.article_id}
                                disabled={!item.can_edit}
                                onSelect={() => setChoice(item.article_id)}
                                title={`Обновить «${item.title}»`}
                                hint={item.can_edit
                                    ? [closenessLabel(item.similarity), candidateWhere(item)]
                                        .filter(Boolean).join(' · ')
                                    : 'нет права править эту статью'}
                            />
                        ))}
                        <Option
                            icon={FilePlus2}
                            selected={choice === CREATE}
                            onSelect={() => setChoice(CREATE)}
                            title="Новая статья"
                            hint={photos ? 'ИИ соберёт её из текста и фото новости'
                                : 'ИИ соберёт её из текста новости'}
                        />
                    </div>
                    {summary && <p className="px-1 text-[12px] leading-snug text-slate-500">{summary}</p>}
                    {chosen && photos > 0 && (
                        <p className="px-1 text-[12px] leading-snug text-slate-500">
                            Фото из новости в эту статью не переносятся — нужные добавьте в редакторе.
                        </p>
                    )}
                </div>
            )}
        </div>
    );
}

/* Кнопки экрана. Главная называет действие («Обновить статью»), а не «Далее»:
   нажимают то, что произойдёт. Пока ИИ ищет или поиск не удался, она серая —
   проверка, которую обещали «перед этим», должна случиться до выбора. */
export function NewsArticleButtons({ targets, news, onSkip, onChoose }) {
    const ready = !!targets.data && !targets.loading;
    const choose = () => {
        if (!ready) return;
        const article = chosenCandidate(targets.data, targets.choice);
        onChoose?.({ mode: article ? 'update' : 'create', article, news,
                     spaceId: targets.data?.space_id || null });
    };
    return (
        <>
            <button type="button" className={iosBtnSecondary} onClick={onSkip}>Не сейчас</button>
            <button type="button" className={iosBtnPrimary} disabled={!ready} onClick={choose}>
                {targets.loading && <Loader2 className="mr-1.5 inline h-4 w-4 animate-spin" />}
                {primaryLabel(targets.choice)}
            </button>
        </>
    );
}

/* Тот же экран отдельным окном — после «Опубликовать» из меню черновика,
   где формы новости нет. */
export function NewsArticleOffer({ open, news, base, headers, spaceId, onClose, onChoose }) {
    const targets = useNewsArticleTargets({ base, headers, news, spaceId, active: open && !!news });
    /* Сервер этих дверей не знает — окно закрывается: тост о выпуске меню уже
       показало, а экран с ошибкой о том, чего на сервере нет, — шум. */
    const unavailable = !!targets.unavailable;
    useEffect(() => {
        if (open && unavailable) onClose?.();
        // onClose — новая стрелка на каждом рендере родителя.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [open, unavailable]);
    return (
        <IosModal
            open={open}
            onClose={onClose}
            title="Новость опубликована"
            maxWidth="max-w-lg"
            footer={(
                <NewsArticleButtons
                    targets={targets}
                    news={news}
                    onSkip={onClose}
                    onChoose={(request) => { onClose?.(); onChoose?.(request); }}
                />
            )}
        >
            <NewsArticleChoice targets={targets} news={news} />
        </IosModal>
    );
}
