import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
    Check, ExternalLink, Link2, Loader2, Plus, RefreshCw, Search, Settings2, SlidersHorizontal, Sparkles, UserRound, X,
} from 'lucide-react';
import {
    IosHint, IosModal, IosPager, IosSegmented, iosBtnGhost, iosBtnPrimary, iosBtnSecondary, iosCard, iosGroupLabel, iosInput,
} from '../ui/ios';
import { copyText } from '../call_qa/evalLink';
import { runSseStream } from '../common/sseClient';
import { RateDialog, RatingButtons, ReasonsSheet } from './BaseRating';
import BaseStats from './BaseStats';
import { HhResume } from './HhResume';
import { ConfirmDialog, Empty, Loading, Notice } from './hiringUi';
import {
    errorOf, hhAddKeywords, hhBaseCanReject, hhBaseLastJob, hhBaseName, hhBaseNeedsHh, hhBaseSearchLine,
    hhBaseState, hhBaseSubline, hhBaseTags, hhBaseTone, hhFilterChips, hhFilterDraft, hhFiltersBody, hhFiltersSavedText,
    hhMoney, hhRatingLine, hhRatingReasons, hhResumeLink, hhScreenLine, hhSearchBody, hhUpdatedLabel, hhVacancyFeedback,
    hhWithoutFilter, initials, longTime, plural,
} from './hiringMeta';

const HIDDEN_NAME_HINT = 'hh покажет имя вместе с контактами';

/*
 * «База hh» — поиск кандидатов в базе резюме hh.kz (владелец 25.11.2026: «поиск кандидатов по конкретной вакансии (для
 * которой включен такой поиск) с помощью ключевых слов с ИИ… чтобы ИИ могла по портрету сотрудника определять и давать
 * скорбалл кандидату… кнопка взять в работу… с источником База HeadHunter… обновление резюмешки в момент просмотра»).
 *
 * Вакансии с включённым поиском — плитками; кандидаты вакансии — карточками по баллу ИИ. Окно резюме при открытии
 * просит мост перечитать резюме на hh. «Взять в работу» открывает резюме на hh в новой вкладке: «Открыть контакты» там
 * жмёт сам рекрутер (hh подписывает эту кнопку настоящим щелчком — решение владельца 25.11.2026), а ФИО и телефон мост
 * переносит в карточку «В работе» сам; вернулся во вкладку iCORE — проверка сразу. Портрет, ключевые слова и тумблер
 * поиска — у руководителя рекрутинга (кнопка «Настроить»).
 *
 * У каждого резюме своя ссылка (владелец 26.11.2026): открытое окно — в адресе ?view=hiring&hh_resume=<номер>
 * (метку ведёт HiringView), кнопка «Ссылка» в шапке окна копирует её для коллеги.
 *
 * Оценка рекрутера (задача IC-5, 01.12.2026; владелец: «лайк и дизлайк с описанием… бот все ещё иногда может давать
 * высокий балл не подходящим кандидатам»): на карточке и в окне — «Подходит» и «Не подходит» с обязательной причиной
 * (BaseRating.jsx); «Взять в работу» — тоже «Подходит». По оценкам бот сам уточняет критерии отбора, а сегмент
 * «Статистика» (BaseStats.jsx) показывает релевантность отбора, её ход, причины и то, чему бот научился. Сервер без
 * оценок (feedback нет в обзоре) — прежняя кнопка «Не подходит» без причины.
 *
 * Фильтры поиска как на hh и «Отсеяно» (владелец 02.12.2026: «добавить возможность поиска по фильтрам как в их поиске…
 * отсекал заведомо не подходящие карточки что бы рекрутерам не приходилось постоянно вручную чистить»; уточнение:
 * «Фильтровать могут рекрутеры и мне нужно что бы фильтровались не карточки у нас а фильтр применялся к hh и они могли
 * воспользоваться их поиском прямо у нас»; «для вакансии можно было выставить конкретные фильтры из head hunter а ии
 * давала скоринг уже по карточкам которые вышли с этого фильтра»): над «Новыми» — плашки фильтров, как над выдачей hh;
 * у вакансии с фильтрами «Новые» — карточки, которые hh вернул на поиск с ними, с баллом ИИ. Фильтры ставят рекрутеры и
 * руководитель: крестик снимает плашку, «Сбросить» — все, «Фильтры» — окно со всеми; сменились — поиск на hh идёт
 * заново. Кандидаты, чей балл ниже порога, выведенного ботом из оценок рекрутеров, — в «Отсеяно» с причиной; «Вернуть в
 * список» — кандидат снова в «Новых», бот его больше не отсеивает. Сервер без фильтров (screening нет в обзоре) —
 * вкладка как раньше.
 *
 * В реальном времени (владелец 26.11.2026: «то что берут в работу и т.д другие операции были в реальном времени потому
 * что пару рекрутеров могут брать в работу то что другой уже взял»): живой канал /hh/base/stream (hiring/wa_live.py)
 * тычет «изменились кандидаты вакансии …» — плитки, список и открытое резюме перечитываются сразу, и у второго
 * рекрутера «Взять в работу» пропадает, едва первый его нажал. Опрос — страховка: редкий, пока канал жив, и каждые
 * 10 секунд, когда его нет.
 */

const VACANCY_KEY = 'hiring.base.vacancy';
const LIST_POLL_MS = 10000;
const LIVE_POLL_MS = 60000;
const PULSE_COALESCE_MS = 200;
const PAGE_SIZE = 30;

const VIEWS = [
    { value: 'new', label: 'Новые' },
    { value: 'taken', label: 'Взятые' },
    { value: 'rejected', label: 'Не подошли' },
];
// «Отсеяно» — только когда сервер умеет фильтры и отсев (screening в обзоре).
const SCREENED_VIEW = { value: 'screened', label: 'Отсеяно' };
const ORDERS = [
    { value: 'score', label: 'По баллу' },
    { value: 'fresh', label: 'Свежие' },
];
// У взятых вторая сортировка — «Новые»: по времени взятия в работу (владелец 26.11.2026); сервер сам понимает её так.
const TAKEN_ORDERS = [
    { value: 'score', label: 'По баллу' },
    { value: 'fresh', label: 'Новые' },
];
const DOTS = { green: 'bg-emerald-500', blue: 'bg-blue-500', amber: 'bg-amber-500', red: 'bg-rose-500', slate: 'bg-slate-400' };
// «Кружок + текст» рядом и на телефоне: сетка с колонками в style (mobile-shell.css не трогает её, в отличие от flex).
const ROW = { gridTemplateColumns: 'auto minmax(0, 1fr)' };
const RINGS = {
    green: 'bg-emerald-50 text-emerald-700 ring-emerald-200',
    amber: 'bg-amber-50 text-amber-700 ring-amber-200',
    red: 'bg-rose-50 text-rose-700 ring-rose-200',
    slate: 'bg-slate-100 text-slate-500 ring-slate-200',
};

const readStored = () => {
    try {
        return window.localStorage.getItem(VACANCY_KEY) || '';
    } catch (error) {
        return '';
    }
};

const storeVacancy = (value) => {
    try {
        window.localStorage.setItem(VACANCY_KEY, value);
    } catch (error) {
        // Приватное окно: выбор просто не запомнится.
    }
};

const visible = () => typeof document === 'undefined' || document.visibilityState !== 'hidden';

/* Живой канал вкладки: {live, pulse}. pulse меняется на каждый тычок ({n, vacancies}: номера вакансий hh, null —
   перечитать всё); подключился (и переподключился после обрыва) — тоже «перечитать всё»: пока канала не было, тычки не
   копились. Скрытая вкладка соединение рвёт — место под поток держит только видимая. */
const useBasePulse = (api) => {
    const [live, setLive] = useState(false);
    const [pulse, setPulse] = useState(null);
    useEffect(() => {
        if (!api.streamUrl || typeof document === 'undefined') return undefined;
        let stream = null;
        let n = 0;
        let wasLive = false;
        const bump = (payload) => {
            n += 1;
            setPulse({ n, vacancies: payload?.all || !Array.isArray(payload?.v) ? null : payload.v.map(String) });
        };
        const open = () => {
            if (stream || !visible()) return;
            stream = runSseStream({
                url: api.streamUrl('/hh/base/stream'),
                getHeaders: api.headers,
                onEvent: (event, payload) => { if (event === 'base') bump(payload); },
                onState: (state) => {
                    const now = state === 'live';
                    if (now && !wasLive) bump({ all: 1 });
                    wasLive = now;
                    setLive(now);
                },
            });
        };
        const close = () => {
            stream?.close();
            stream = null;
            wasLive = false;
            setLive(false);
        };
        const onVisibility = () => (visible() ? open() : close());
        open();
        document.addEventListener('visibilitychange', onVisibility);
        return () => {
            document.removeEventListener('visibilitychange', onVisibility);
            close();
        };
    }, [api]);
    return { live, pulse };
};

/** Балл ИИ кружком: цвет — по порогам; ещё не оценён — ИИ думает. */
const ScoreRing = ({ item, size = 'md' }) => {
    const big = size === 'lg';
    const box = big ? 'h-14 w-14 text-[20px]' : 'h-11 w-11 text-[16px]';
    if (item.score == null) {
        return (
            <span className={`grid shrink-0 place-items-center rounded-full ring-1 ${RINGS.slate} ${box}`}
                  title={item.scoring ? 'ИИ ставит балл' : (item.score_error || 'Балла нет')}>
                {item.scoring ? <Loader2 size={big ? 20 : 16} className="animate-spin" /> : '—'}
            </span>
        );
    }
    return (
        <span className={`grid shrink-0 place-items-center rounded-full font-semibold tabular-nums ring-1 ${RINGS[hhBaseTone(item.score)]} ${box}`}
              title={item.score_basis === 'full' ? 'Балл ИИ по полному резюме' : 'Балл ИИ по краткой карточке из поиска'}>
            {item.score}
        </span>
    );
};

const StateDot = ({ state }) => (state ? (
    <span className="inline-flex items-center gap-1.5 text-[12px] text-slate-600">
        <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${DOTS[state.tone] || DOTS.slate}`} />
        {state.text}
    </span>
) : null);

const VacancyTile = ({ vacancy, active, onClick }) => {
    const counts = vacancy.counts || {};
    const fresh = (counts.new || 0) + (counts.taking || 0);
    return (
        <button type="button" onClick={onClick}
                className={`min-w-0 rounded-2xl px-4 py-3 text-left ring-1 transition ${active
                    ? 'bg-blue-50 ring-blue-200' : 'bg-white ring-slate-200/70 hover:ring-slate-300'}`}>
            <div className="grid items-center gap-2.5" style={ROW}>
                <span className={`grid h-8 w-8 shrink-0 place-items-center rounded-full ${vacancy.enabled ? 'bg-blue-600 text-white' : 'bg-slate-200 text-slate-500'}`}>
                    <Search size={15} strokeWidth={2.2} />
                </span>
                <div className="min-w-0">
                    <div className="truncate text-[14px] font-semibold text-slate-900">{vacancy.name}</div>
                    <div className="truncate text-[12px] text-slate-500">
                        {vacancy.running ? 'Ищем на hh…' : `${fresh} ${plural(fresh, 'новый', 'новых', 'новых')}${counts.strong ? ` · ${counts.strong} от 70` : ''}`}
                        {!vacancy.enabled && ' · поиск выключен'}
                    </div>
                </div>
            </div>
        </button>
    );
};

/* Фото кандидата (владелец 26.11.2026: «чтобы подтянулась и аватарка»): на hh превью открывается только под сессией
   кабинета — его приносит мост, отдаёт портал (/hh/base/photo/<хеш>, со входом — поэтому через api, а не адресом в img).
   Загруженное помнится до перезагрузки страницы: список перечитывается живым каналом, картинки — нет. Фото нет — серый
   квадрат с буквами имени, как пустое фото на hh; зелёная точка — кандидат сейчас на hh. */
const photoCache = new Map();

const HhPhoto = ({ api, item, size = 'md' }) => {
    const [src, setSrc] = useState(() => (item.photo ? photoCache.get(item.hash) || null : null));
    useEffect(() => {
        if (!item.photo) {
            setSrc(null);
            return undefined;
        }
        if (photoCache.has(item.hash)) {
            setSrc(photoCache.get(item.hash));
            return undefined;
        }
        let alive = true;
        api.blob(`/hh/base/photo/${item.hash}`)
            .then(({ data }) => {
                const url = URL.createObjectURL(data);
                photoCache.set(item.hash, url);
                if (alive) setSrc(url);
            })
            .catch(() => { photoCache.set(item.hash, null); });
        return () => { alive = false; };
    }, [api, item.hash, item.photo]);
    const box = size === 'lg' ? 'h-20 w-20 rounded-[20px]' : 'h-14 w-14 rounded-2xl sm:h-[88px] sm:w-[88px] sm:rounded-[22px]';
    const letters = item.name ? initials(item.name) : '';
    return (
        <span className={`relative block shrink-0 ${box}`}>
            {src ? <img src={src} alt="" className={`h-full w-full object-cover ${box}`} />
                : (
                    <span className={`grid h-full w-full place-items-center bg-slate-100 text-slate-400 ${box}`}>
                        {letters ? <span className="text-[18px] font-medium text-slate-500">{letters}</span> : <UserRound size={size === 'lg' ? 28 : 26} />}
                    </span>
                )}
            {item.online && (
                <span className="absolute -bottom-0.5 -right-0.5 h-3.5 w-3.5 rounded-full bg-emerald-500 ring-[3px] ring-white" title="Сейчас на hh" />
            )}
        </span>
    );
};

/** «Взять в работу» (и с карточки, и из окна): вкладку hh — сразу в щелчке, пустую (иначе браузер её заблокирует), адрес
 *  резюме — когда сервер закрепил кандидата; отказ (другой рекрутер успел раньше) — вкладка закрывается. */
const takeResume = (api, item) => {
    const needsHh = hhBaseNeedsHh(item);
    let win = null;
    if (needsHh) {
        try {
            win = window.open('about:blank', '_blank');
            if (win) win.opener = null;
        } catch (error) {
            win = null;
        }
    }
    return api.post(`/hh/base/resume/${item.id}/take`)
        .then(({ data }) => {
            if (win && !win.closed) win.location.replace(item.url);
            return { data, needsHh };
        })
        .catch((error) => {
            if (win && !win.closed) win.close();
            throw error;
        });
};

const TAG_TONES = {
    green: 'bg-emerald-50 text-emerald-700',
    slate: 'bg-slate-100 text-slate-600',
};

/* Номер с hh вручную: у «берут» — заводит карточку, у взятого с неверным номером — заменяет его. Поле и кнопка — сеткой
   (оболочка телефона ставит flex-ряды столбиком). */
const PhoneFromHh = ({ api, toast, item, action, onSaved }) => {
    const [value, setValue] = useState('');
    const [saving, setSaving] = useState(false);
    const save = (event) => {
        event.preventDefault();
        if (!value.trim() || saving) return;
        setSaving(true);
        api.post(`/hh/base/resume/${item.id}/phone`, { phone: value })
            .then(({ data }) => {
                setValue('');
                onSaved(data);
                toast(item.status === 'taken' ? 'Номер в карточке исправлен' : 'Карточка «В работе» заведена', 'success');
            })
            .catch((error) => toast(errorOf(error, 'Номер не сохранился'), 'error'))
            .finally(() => setSaving(false));
    };
    return (
        <form onSubmit={save} className="grid items-center gap-2" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
            <input className={iosInput} inputMode="tel" autoComplete="off" placeholder="+7 7__ ___ __ __" value={value}
                   aria-label="Номер с hh" onChange={(event) => setValue(event.target.value)} />
            <button type="submit" className={iosBtnPrimary} disabled={saving || !value.trim()}>{action}</button>
        </form>
    );
};

/* Строка «подпись — значение», как в выдаче hh: подпись серым слева, на телефоне — над значением. */
const FactRow = ({ label, children }) => (
    <div className="grid gap-x-6 gap-y-0.5 border-t border-slate-100 py-3 sm:grid-cols-[150px_minmax(0,1fr)]">
        <div className="text-[13px] text-slate-400">{label}</div>
        <div className="min-w-0 text-[13.5px] leading-snug text-slate-800">{children}</div>
    </div>
);

/* Карточка кандидата в духе выдачи hh (владелец 26.11.2026: «в целом стиль надо сделать похожим на сам HeadHunter»):
   фото слева, имя ссылкой (у закрытых hh его прячет — «Имя скрыто»), должность, «26 лет • Обновлено вчера», зарплата,
   зелёные метки; строки «Опыт», «Последнее место работы», «Где живёт», вывод ИИ; внизу — действия, как «Открыть
   контакты» на hh: «Взять в работу» и «Не подходит». Щелчок по карточке — окно резюме. */
const ResumeCard = ({ api, item, meId, caps, busy, feedback, onOpen, onTake, onReject, onLike, onKeep }) => {
    const name = hhBaseName(item);
    const tags = hhBaseTags(item);
    const lastJob = hhBaseLastJob(item);
    const inFunnel = Boolean(item.known && !item.known.is_closed);
    // Отсеянный (владелец 02.12.2026) — одна кнопка «Вернуть в список»: взять или оценить его можно из окна резюме.
    const screened = Boolean(item.screened);
    // Точка состояния — только когда есть что сказать (берут, взят, уже в воронке, не подошёл): у нового «ищет работу» и
    // «контакты без списания» уже стоят метками выше.
    // У отклонённого с оценкой (IC-5) «Не подошёл» уже сказано строкой «Почему не подходит» — точка не дублирует.
    const rated = Boolean(feedback && item.status === 'rejected' && item.rating);
    const state = item.card_phone_suspect
        ? { tone: 'red', text: 'Номер в карточке неверный — откройте и вставьте номер с hh' }
        : ((item.status !== 'new' || inFunnel) && !rated ? hhBaseState(item, meId) : null);
    const canTake = item.status === 'new' && caps.take && !inFunnel;
    const experience = item.experience_text === 'без опыта' ? 'Без опыта' : item.experience_text;
    const canReject = hhBaseCanReject(item, meId, caps.manage);
    const meta = [item.age ? `${item.age} ${plural(item.age, 'год', 'года', 'лет')}` : '', hhUpdatedLabel(item.hh_updated_at)]
        .filter(Boolean);
    const open = () => onOpen(item.id);
    return (
        // Без role="button": внутри — свои кнопки («Взять в работу», «Не подходит»), а кнопка в кнопке — неверная разметка.
        <article tabIndex={0} onClick={open} aria-label={`${name.text}${item.title ? `, ${item.title}` : ''}`}
                 onKeyDown={(event) => { if (event.key === 'Enter' && event.target === event.currentTarget) open(); }}
                 className="min-w-0 cursor-pointer rounded-3xl bg-white p-4 ring-1 ring-slate-200/80 transition hover:ring-slate-300 sm:p-6">
            {/* Фото и шапка — сеткой: на телефоне оболочка ставит «flex items-start» с flex-1 столбиком. */}
            <div className="grid items-start gap-4 sm:gap-6" style={ROW}>
                <HhPhoto api={api} item={item} />
                <div className="min-w-0">
                    <div className="grid items-start gap-3" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
                        <div className="min-w-0">
                            <div className={`break-words text-[17px] font-medium leading-snug sm:text-[19px] ${name.hidden ? 'text-slate-400' : 'text-blue-600'}`}
                                 title={name.hidden ? HIDDEN_NAME_HINT : undefined}>{name.text}</div>
                            {item.title && <div className="mt-0.5 break-words text-[14px] text-slate-900">{item.title}</div>}
                        </div>
                        <ScoreRing item={item} />
                    </div>
                    {meta.length > 0 && (
                        <div className="mt-1.5 text-[13.5px] text-slate-700">
                            {meta.map((part, index) => (
                                <React.Fragment key={part}>
                                    {index > 0 && <span className="mx-1.5 text-slate-300">•</span>}
                                    <span className={part.startsWith('Обновлено') ? 'text-emerald-600' : ''}>{part}</span>
                                </React.Fragment>
                            ))}
                        </div>
                    )}
                    {item.salary && <div className="mt-0.5 text-[14px] font-medium text-slate-900">{hhMoney(item.salary)}</div>}
                    {tags.length > 0 && (
                        <div className="mt-2 flex flex-wrap gap-1.5">
                            {tags.map((tag) => (
                                <span key={tag.text} className={`rounded-lg px-2 py-1 text-[12.5px] ${TAG_TONES[tag.tone] || TAG_TONES.slate}`}>{tag.text}</span>
                            ))}
                        </div>
                    )}
                </div>
            </div>
            <div className="mt-4">
                {experience && <FactRow label="Опыт">{experience}</FactRow>}
                {lastJob && (
                    <FactRow label="Последнее место работы">
                        {lastJob.company && <div className="font-medium">{lastJob.company}</div>}
                        {lastJob.line && <div className="text-slate-600">{lastJob.line}</div>}
                    </FactRow>
                )}
                {item.area && <FactRow label="Где живёт">{item.area}</FactRow>}
                {screened && <FactRow label="Отсеян">{hhScreenLine(item)}</FactRow>}
                {item.verdict && <FactRow label="Балл ИИ">{item.verdict}</FactRow>}
                {feedback && item.status === 'rejected' && item.rating === 'unfit' && (
                    <FactRow label="Почему не подходит">
                        <div>{hhRatingReasons(item, feedback) || (item.rating_comment ? '' : 'Причина не указана')}</div>
                        {item.rating_comment && <div className="text-slate-600">«{item.rating_comment}»</div>}
                        {item.rating_by_name && <div className="text-[12px] text-slate-400">{item.rating_by_name}</div>}
                    </FactRow>
                )}
            </div>
            <div className="mt-2 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-4">
                {screened ? (
                    <button type="button" disabled={busy} onClick={(event) => { event.stopPropagation(); onKeep(item); }}
                            title="Бот ошибся — кандидат вернётся в «Новые», и бот его больше не отсеет"
                            className="rounded-xl bg-slate-100 px-4 py-2.5 text-[14px] font-medium text-slate-800 transition hover:bg-slate-200 disabled:opacity-60">
                        Вернуть в список
                    </button>
                ) : (
                    <>
                        {canTake && (
                            <button type="button" disabled={busy} onClick={(event) => { event.stopPropagation(); onTake(item); }}
                                    className="rounded-xl bg-blue-600 px-4 py-2.5 text-[14px] font-medium text-white transition hover:bg-blue-700 disabled:opacity-60">
                                Взять в работу
                            </button>
                        )}
                        {feedback ? (
                            <RatingButtons item={item} meId={meId} busy={busy} canLike={item.status === 'new'} canReject={canReject}
                                           onLike={onLike} onReject={onReject} />
                        ) : canReject && (
                            <button type="button" disabled={busy} onClick={(event) => { event.stopPropagation(); onReject(item); }}
                                    className="rounded-xl bg-slate-100 px-4 py-2.5 text-[14px] font-medium text-slate-800 transition hover:bg-slate-200 disabled:opacity-60">
                                Не подходит
                            </button>
                        )}
                    </>
                )}
                <span className="ml-auto"><StateDot state={state} /></span>
            </div>
        </article>
    );
};

/* ── Окно резюме ─────────────────────────────────────────────────────────── */

const Points = ({ items, tone }) => (items?.length ? (
    <ul className="space-y-1">
        {items.map((text) => (
            <li key={text} className="flex items-start gap-2 text-[13px] text-slate-700">
                {tone === 'pro'
                    ? <Check size={14} className="mt-0.5 shrink-0 text-emerald-600" />
                    : <span className="mt-[7px] h-1.5 w-1.5 shrink-0 rounded-full bg-amber-500" />}
                <span>{text}</span>
            </li>
        ))}
    </ul>
) : null);

const ResumeSheet = ({ api, toast, id, meId, caps, feedback: baseFeedback, feedbackFor = null, onRate, onLike, onClose,
    onChanged, onOpenCard, onLoaded, refreshKey = 0 }) => {
    const [item, setItem] = useState(null);
    // Причины «Не подходит» — вакансии этого резюме (у каждой вакансии свои, владелец 03.12.2026).
    const feedback = feedbackFor && item ? feedbackFor(item.hh_vacancy_id) : baseFeedback;
    const [loadError, setLoadError] = useState('');
    const [busy, setBusy] = useState(false);
    const polls = useRef(0);
    const loadedRef = useRef(onLoaded);
    useEffect(() => { loadedRef.current = onLoaded; }, [onLoaded]);

    // Тычок живого канала по вакансии резюме (или такт опроса без канала) — окно перечитывается без «обновить с hh»:
    // другой рекрутер нажал «Взять в работу» — у этого кнопка пропадает сразу. Смена резюме — не повод: его грузит
    // эффект ниже.
    const seenKey = useRef(refreshKey);
    useEffect(() => {
        if (refreshKey === seenKey.current) return undefined;
        seenKey.current = refreshKey;
        if (!id) return undefined;
        let alive = true;
        api.get(`/hh/base/resume/${id}`)
            .then(({ data }) => {
                if (alive) setItem((previous) => (previous && Number(previous.id) === Number(data.id) ? data : previous));
            })
            .catch(() => {});
        return () => { alive = false; };
    }, [api, id, refreshKey]);

    useEffect(() => {
        if (!id) {
            setItem(null);
            return undefined;
        }
        let alive = true;
        polls.current = 0;
        setItem(null);
        setLoadError('');
        // Окно открыл рекрутер — мост перечитывает резюме на hh (если прошлое чтение не свежее).
        api.get(`/hh/base/resume/${id}`, { refresh: '1' })
            .then(({ data }) => {
                if (!alive) return;
                setItem(data);
                loadedRef.current?.(data);
            })
            .catch((error) => { if (alive) setLoadError(errorOf(error, 'Резюме не открылось')); });
        return () => { alive = false; };
    }, [api, id]);

    const copyLink = async () => {
        const link = hhResumeLink(window.location.href, id);
        const copied = link ? await copyText(link) : false;
        toast(copied ? 'Ссылка на резюме скопирована' : 'Не удалось скопировать — ссылка есть в адресной строке',
              copied ? 'success' : 'error');
    };

    // Мост читает резюме или ждём контакты — окно перечитывается: первые две минуты часто, потом реже.
    const waiting = Boolean(item && (item.refreshing || item.status === 'taking'));
    useEffect(() => {
        if (!waiting) return undefined;
        polls.current += 1;
        const delay = polls.current > 40 ? 15000 : (item.refreshing ? 3000 : 5000);
        const timer = setTimeout(() => {
            api.get(`/hh/base/resume/${item.id}`)
                .then(({ data }) => {
                    setItem(data);
                    if (data.status !== item.status) onChanged();
                })
                .catch(() => {});
        }, delay);
        return () => clearTimeout(timer);
    }, [api, item, waiting, onChanged]);

    const mineTaking = Boolean(item && item.status === 'taking' && Number(item.status_by) === Number(meId));
    const check = useCallback((silent) => {
        if (!item) return;
        api.post(`/hh/base/resume/${item.id}/check`)
            .then(({ data }) => { setItem(data); if (!silent) toast('Проверяем контакты на hh…', 'success'); })
            .catch((error) => { if (!silent) toast(errorOf(error, 'Не получилось проверить контакты'), 'error'); });
    }, [api, item, toast]);
    // Рекрутер открыл контакты на hh и вернулся во вкладку iCORE — проверить сразу, не ждать следующей проверки.
    useEffect(() => {
        if (!mineTaking) return undefined;
        const onBack = () => { if (document.visibilityState === 'visible') check(true); };
        document.addEventListener('visibilitychange', onBack);
        window.addEventListener('focus', onBack);
        return () => {
            document.removeEventListener('visibilitychange', onBack);
            window.removeEventListener('focus', onBack);
        };
    }, [mineTaking, check]);

    const take = () => {
        if (!item || busy) return;
        // Другой рекрутер успел раньше — вкладка hh закрывается (takeResume), а окно показывает, кто берёт: контакты
        // открывает человек, и открывать их второму незачем.
        setBusy(true);
        takeResume(api, item)
            .then(({ data, needsHh }) => {
                setItem(data);
                onChanged();
                toast(needsHh ? 'Откройте номер на hh и вставьте его сюда' : 'Берём контакты с hh…', 'success');
            })
            .catch((error) => {
                toast(errorOf(error, 'Не получилось взять в работу'), 'error');
                api.get(`/hh/base/resume/${item.id}`).then(({ data }) => setItem(data)).catch(() => {});
                onChanged();
            })
            .finally(() => setBusy(false));
    };
    const setStatus = (status) => {
        if (!item || busy) return;
        setBusy(true);
        api.post(`/hh/base/resume/${item.id}/status`, { status })
            .then(({ data }) => { setItem(data); onChanged(); })
            .catch((error) => toast(errorOf(error, 'Не получилось'), 'error'))
            .finally(() => setBusy(false));
    };
    // «Вернуть в список» из «Отсеяно» (владелец 02.12.2026): бот ошибся — кандидат в «Новых», бот его больше не отсеет.
    const keep = () => {
        if (!item || busy) return;
        setBusy(true);
        api.post(`/hh/base/resume/${item.id}/keep`)
            .then(({ data }) => { setItem(data); onChanged(); toast('Кандидат вернулся в «Новые»', 'success'); })
            .catch((error) => toast(errorOf(error, 'Не получилось вернуть'), 'error'))
            .finally(() => setBusy(false));
    };

    const cardId = item?.card_id || (item?.known && !item.known.is_closed ? item.known.card_id : null);
    const cardNo = item?.known?.candidate_no || item?.card_id;
    let footer = null;
    if (item) {
        const buttons = [];
        if (item.screened && item.status === 'new') {
            buttons.push(<button key="keep" type="button" className={iosBtnSecondary} disabled={busy} onClick={keep}>Вернуть в список</button>);
        }
        if (item.status === 'new' && caps.take && !(item.known && !item.known.is_closed)) {
            buttons.push(<button key="take" type="button" className={iosBtnPrimary} disabled={busy} onClick={take}>Взять в работу</button>);
        }
        if (item.status === 'taking' && (mineTaking || caps.manage)) {
            buttons.push(
                <a key="hh" href={item.url} target="_blank" rel="noopener noreferrer" className={iosBtnPrimary}>
                    Открыть контакты на hh <ExternalLink size={14} />
                </a>,
                <button key="check" type="button" className={iosBtnSecondary} onClick={() => check(false)}>Проверить</button>,
            );
        }
        if (cardId && onOpenCard) {
            buttons.push(<button key="card" type="button" className={iosBtnPrimary} onClick={() => { onClose(); onOpenCard(cardId); }}>
                Открыть карточку{cardNo ? ` №${cardNo}` : ''}
            </button>);
        }
        // «Не подходит» — и у того, кого сам берёшь (владелец 26.11.2026): ожидание контактов тогда снимается. С оценками
        // (IC-5) — «Подходит» и «Не подходит» с причиной, как на карточке.
        if (feedback) {
            buttons.push(
                <RatingButtons key="rate" item={item} meId={meId} busy={busy} canLike={item.status === 'new'}
                               canReject={hhBaseCanReject(item, meId, caps.manage)} onLike={onLike}
                               onReject={(target) => onRate(target, 'unfit')} />,
            );
        } else if (hhBaseCanReject(item, meId, caps.manage)) {
            buttons.push(<button key="reject" type="button" className={iosBtnSecondary} disabled={busy} onClick={() => setStatus('rejected')}>Не подходит</button>);
        }
        if (item.status === 'rejected' || (item.status === 'taking' && (mineTaking || caps.manage))) {
            buttons.push(<button key="back" type="button" className={iosBtnGhost} disabled={busy} onClick={() => setStatus('new')}>
                {item.status === 'rejected' ? 'Вернуть в список' : 'Отменить'}
            </button>);
        }
        footer = buttons.length ? <div className="flex flex-wrap justify-end gap-2">{buttons}</div> : null;
    }

    return (
        <IosModal open={Boolean(id)} onClose={onClose} maxWidth="max-w-2xl" sizeKey={item ? 'ready' : 'loading'}
                  title={item ? hhBaseName(item).text : 'Резюме'} subtitle={item ? hhBaseSubline(item) : ''} footer={footer}
                  headerActions={item ? (
                      <button type="button" onClick={copyLink} aria-label="Скопировать ссылку на резюме"
                              title="Скопировать ссылку на это резюме — её можно отправить коллеге" className={iosBtnGhost}>
                          <Link2 size={14} aria-hidden="true" />
                          <span className="hidden sm:inline">Ссылка</span>
                      </button>
                  ) : null}>
            {loadError && <Notice tone="red">{loadError}</Notice>}
            {!item && !loadError && <Loading text="Открываем резюме…" />}
            {item && (
                <div className="space-y-4">
                    <div className="grid items-start gap-4 rounded-2xl bg-slate-50 px-4 py-3 ring-1 ring-slate-200/60"
                         style={{ gridTemplateColumns: 'auto auto minmax(0, 1fr)' }}>
                        <HhPhoto api={api} item={item} size="lg" />
                        <ScoreRing item={item} size="lg" />
                        <div className="min-w-0 space-y-2">
                            <div className="text-[14px] font-medium leading-snug text-slate-900">
                                {item.verdict || (item.scoring ? 'ИИ ставит балл по портрету…' : (item.score_error || 'Балла пока нет'))}
                            </div>
                            <Points items={item.pros} tone="pro" />
                            <Points items={item.cons} tone="con" />
                            {item.score != null && item.score_basis !== 'full' && (
                                <div className="text-[11.5px] text-slate-500">Балл по краткой карточке — по полному резюме он уточнится</div>
                            )}
                        </div>
                    </div>
                    {item.screened && (
                        // Спокойным блоком без значка: у Notice тон slate — «ждём» с крутящимся значком.
                        <div className="rounded-2xl px-4 py-3 text-[13px] leading-snug ring-1 ring-slate-200/70">
                            <div className="font-semibold text-slate-900">Бот отсеял кандидата</div>
                            <div className="text-slate-600">{hhScreenLine(item)}. Порог бот вывел из оценок рекрутеров.</div>
                        </div>
                    )}
                    {/* Оценка рекрутера (IC-5): кто и что отметил; «Не подходит» — изменить причину, «Подходит» — дописать
                        комментарий (бот учтёт и его). */}
                    {feedback && item.rating && (
                        <div className="grid items-start gap-3 rounded-2xl px-4 py-3 ring-1 ring-slate-200/70"
                             style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
                            <div className="min-w-0 space-y-1 text-[13px] leading-snug">
                                <div className={`font-medium ${item.rating === 'fit' ? 'text-emerald-700' : 'text-slate-900'}`}>
                                    {hhRatingLine(item, feedback)}
                                </div>
                                {item.rating_comment && <div className="text-slate-600">«{item.rating_comment}»</div>}
                                {item.rating_at && <div className="text-[11.5px] text-slate-400">{longTime(item.rating_at)}</div>}
                            </div>
                            {(item.rating === 'fit' || item.status === 'rejected') && (
                                <button type="button" className={iosBtnGhost} onClick={() => onRate(item, item.rating)}>
                                    {item.rating === 'unfit' || item.rating_comment ? 'Изменить' : 'Комментарий'}
                                </button>
                            )}
                        </div>
                    )}
                    {/* Номер с hh (владелец 26.11.2026: «в хед хантере указан один номер а в карточки передается другой»):
                        открытый рекрутером под своей учёткой hh номер мост не видит — рекрутер вставляет его сам. */}
                    {(mineTaking || (item.status === 'taking' && caps.manage)) && (
                        <Notice tone="slate" title="Откройте номер на hh и вставьте его сюда">
                            <div className="space-y-2.5">
                                <div>
                                    {item.access === 'free'
                                        ? 'На hh нажмите «Показать телефон» — контакт не спишется.'
                                        : 'На hh нажмите «Открыть контакты» — спишется 1 контакт.'}
                                    {' '}Карточка «В работе» заведётся с этим номером.
                                </div>
                                <PhoneFromHh api={api} toast={toast} item={item} action="Создать карточку"
                                             onSaved={(data) => { setItem(data); onChanged(); }} />
                            </div>
                        </Notice>
                    )}
                    {item.status === 'taken' && item.card_phone_suspect && (Number(item.status_by) === Number(meId) || caps.manage) && (
                        <Notice tone="red" title="Номер в карточке неверный">
                            <div className="space-y-2.5">
                                <div>
                                    Его собрала из урезанного показа hh ошибка 26 ноября. Скопируйте номер с hh — он заменит
                                    неверный в карточке №{item.known?.candidate_no || item.card_id}.
                                </div>
                                <PhoneFromHh api={api} toast={toast} item={item} action="Исправить номер"
                                             onSaved={(data) => { setItem(data); onChanged(); }} />
                            </div>
                        </Notice>
                    )}
                    {item.contacts_note && !(mineTaking && item.contacts_note === 'Контакты на hh ещё не открыты') && (
                        <Notice tone={item.status === 'taken' ? 'blue' : 'amber'}>{item.contacts_note}</Notice>
                    )}
                    {/* Ждём контакты — всё сказано выше: ни точки состояния, ни строки «обновляем», ни «контакты закрыты». */}
                    {!mineTaking && (
                        <>
                            {!(feedback && item.status === 'rejected' && item.rating) && <StateDot state={hhBaseState(item, meId)} />}
                            <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-[12px] text-slate-500">
                                <span className="inline-flex items-center gap-1.5">
                                    {item.refreshing
                                        ? <><Loader2 size={13} className="animate-spin" /> Обновляем резюме с hh…</>
                                        : (item.resume_at ? `Обновлено с hh ${longTime(item.resume_at)}` : 'Краткая карточка из поиска')}
                                </span>
                                {item.access_label && <span>{item.access_label}</span>}
                            </div>
                        </>
                    )}
                    <HhResume responses={[{ topic_id: 'base', resume: item.resume, resume_url: item.url, source: 'base' }]} />
                </div>
            )}
        </IosModal>
    );
};

/* ── Настройка поиска вакансии (руководитель) ────────────────────────────── */

const SEARCH_HINT = 'Включённый поиск сам ищет новые резюме на hh в рабочее время раз в 3 часа (первый раз — сразу, за '
    + '30 дней) в регионе вакансии. ИИ ставит каждому кандидату балл по портрету.';

const SearchSettings = ({ api, toast, target, vacancies, onClose, onSaved }) => {
    const [picked, setPicked] = useState(null);
    const [enabled, setEnabled] = useState('off');
    const [portrait, setPortrait] = useState('');
    const [keywords, setKeywords] = useState([]);
    const [draft, setDraft] = useState('');
    const [saving, setSaving] = useState(false);
    const [suggesting, setSuggesting] = useState(false);
    const vacancy = target === 'pick' ? picked : target;

    useEffect(() => { setPicked(null); }, [target]);
    useEffect(() => {
        if (!vacancy) return;
        setEnabled(vacancy.enabled ? 'on' : 'off');
        setPortrait(vacancy.portrait || '');
        setKeywords(vacancy.keywords || []);
        setDraft('');
    }, [vacancy]);

    const addDraft = () => {
        if (!draft.trim()) return;
        setKeywords((list) => hhAddKeywords(list, draft));
        setDraft('');
    };
    const suggest = () => {
        if (!vacancy || suggesting) return;
        setSuggesting(true);
        api.post(`/hh/search/${vacancy.hh_vacancy_id}/keywords`, { portrait })
            .then(({ data }) => { setKeywords(hhAddKeywords([], (data.keywords || []).join('\n'))); toast('ИИ подобрал слова — проверьте и сохраните', 'success'); })
            .catch((error) => toast(errorOf(error, 'ИИ не подобрал слова'), 'error'))
            .finally(() => setSuggesting(false));
    };
    const save = () => {
        if (!vacancy || saving) return;
        const words = draft.trim() ? hhAddKeywords(keywords, draft) : keywords;
        setSaving(true);
        api.put(`/hh/search/${vacancy.hh_vacancy_id}`, hhSearchBody({ enabled: enabled === 'on', portrait, keywords: words }))
            .then(({ data }) => { toast(enabled === 'on' ? 'Поиск по базе включён' : 'Сохранено', 'success'); onSaved(data, vacancy.hh_vacancy_id); })
            .catch((error) => toast(errorOf(error, 'Не сохранилось'), 'error'))
            .finally(() => setSaving(false));
    };

    const choices = (vacancies || []).filter((item) => item.in_cabinet);
    return (
        <IosModal open={Boolean(target)} onClose={onClose} maxWidth="max-w-xl"
                  onBack={target === 'pick' && picked ? () => setPicked(null) : null}
                  title={vacancy ? vacancy.name : 'Поиск по базе hh'} subtitle={vacancy?.area || ''}
                  sizeKey={vacancy ? 'edit' : 'pick'}
                  footer={vacancy ? (
                      <div className="flex justify-end gap-2">
                          <button type="button" className={iosBtnSecondary} onClick={onClose}>Отмена</button>
                          <button type="button" className={iosBtnPrimary} disabled={saving} onClick={save}>Сохранить</button>
                      </div>
                  ) : null}>
            {!vacancy ? (
                <div className="space-y-2">
                    {choices.length ? choices.map((item) => (
                        <button key={item.hh_vacancy_id} type="button" onClick={() => setPicked(item)}
                                className="flex w-full items-center justify-between gap-3 rounded-xl px-3.5 py-3 text-left ring-1 ring-slate-200/70 transition hover:bg-slate-50">
                            <span className="min-w-0">
                                <span className="block truncate text-[14px] font-medium text-slate-900">{item.name}</span>
                                <span className="block truncate text-[12px] text-slate-500">{item.area || ''}</span>
                            </span>
                            <span className={`shrink-0 text-[12px] ${item.enabled ? 'text-blue-700' : 'text-slate-400'}`}>
                                {item.enabled ? 'Ищем' : 'Выключен'}
                            </span>
                        </button>
                    )) : <Empty>Мост hh ещё не прислал вакансии кабинета</Empty>}
                </div>
            ) : (
                <div className="space-y-5">
                    <div className="flex items-center justify-between gap-3">
                        <div className="flex items-center gap-1.5 text-[14px] font-medium text-slate-900">
                            Поиск в базе резюме <IosHint text={SEARCH_HINT} />
                        </div>
                        <IosSegmented value={enabled} onChange={setEnabled} size="sm" ariaLabel="Поиск в базе резюме"
                                      options={[{ value: 'off', label: 'Выключен' }, { value: 'on', label: 'Включён' }]} />
                    </div>
                    <div className="space-y-1.5">
                        <div className={iosGroupLabel}>Портрет сотрудника</div>
                        <textarea className={`${iosInput} min-h-[132px] resize-y leading-relaxed`} value={portrait} maxLength={3000}
                                  onChange={(event) => setPortrait(event.target.value)}
                                  placeholder="Кого ищем: опыт, навыки, языки, график, район, ожидания по зарплате" />
                    </div>
                    <div className="space-y-1.5">
                        <div className="flex items-end justify-between gap-2">
                            <div className={iosGroupLabel}>Ключевые слова поиска</div>
                            <button type="button" className={iosBtnGhost} disabled={suggesting || portrait.trim().length < 10} onClick={suggest}
                                    title={portrait.trim().length < 10 ? 'Сначала опишите портрет' : 'ИИ подберёт слова по портрету'}>
                                {suggesting ? <Loader2 size={14} className="animate-spin" /> : <Sparkles size={14} />} Подобрать с ИИ
                            </button>
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                            {keywords.map((word) => (
                                <span key={word} className="inline-flex items-center gap-1 rounded-lg bg-slate-100 py-1 pl-2.5 pr-1 text-[13px] text-slate-800">
                                    {word}
                                    <button type="button" aria-label={`Убрать «${word}»`} className="rounded p-0.5 text-slate-400 hover:bg-slate-200 hover:text-slate-700"
                                            onClick={() => setKeywords((list) => list.filter((item) => item !== word))}>
                                        <X size={13} />
                                    </button>
                                </span>
                            ))}
                        </div>
                        <div className="flex gap-2">
                            <input className={iosInput} value={draft} placeholder="Например: оператор колл-центра"
                                   onChange={(event) => setDraft(event.target.value)}
                                   onKeyDown={(event) => { if (event.key === 'Enter' || event.key === ',') { event.preventDefault(); addDraft(); } }} />
                            <button type="button" className={iosBtnSecondary} onClick={addDraft} aria-label="Добавить слово"><Plus size={16} /></button>
                        </div>
                    </div>
                </div>
            )}
        </IosModal>
    );
};

/* ── Фильтры поиска как на hh (владелец 02.12.2026) ──────────────────────── */

const CHIP_BASE = 'inline-flex max-w-full items-center gap-1 rounded-full bg-slate-100 py-1.5 text-[13px]';
const CHIP = `${CHIP_BASE} text-slate-800`;

/* Плашки фильтров над «Новыми», как над выдачей hh: регион вакансии, «Активно ищет работу», «Тип занятости 2», «До
   500 000 ₸», «От 16 до 26 лет 1». Рекрутер и руководитель снимают плашку крестиком (поиск на hh пойдёт заново),
   «Сбросить» снимает все (с вопросом: фильтры общие для всех рекрутеров вакансии), «Фильтры» открывает окно. Плашки — переносом строк, без flex-ряда в столбик на телефоне
   (flex-wrap оболочка не трогает). */
const FilterBar = ({ vacancy, screening, canEdit, busy, onRemove, onReset, onOpen }) => {
    const chips = hhFilterChips(vacancy.filters, screening);
    const editable = canEdit && vacancy.has_search;
    if (!chips.length && !editable) return null;
    return (
        <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Фильтры поиска">
            {/* Регион — бледнее фильтров: его задаёт вакансия, а не плашка (свой цвет — без text-slate-800 у CHIP). */}
            {vacancy.area && <span className={`${CHIP_BASE} px-3 text-slate-600`}>{vacancy.area}</span>}
            {chips.map((chip) => (
                <span key={chip.key} className={`${CHIP} ${editable ? 'pl-3 pr-1' : 'px-3'}`}>
                    <span className="truncate">{chip.text}</span>
                    {chip.count > 0 && <span className="tabular-nums text-slate-400">{chip.count}</span>}
                    {editable && (
                        <button type="button" disabled={busy} onClick={() => onRemove(chip.key)} aria-label={`Снять фильтр «${chip.text}»`}
                                className="grid h-5 w-5 place-items-center rounded-full text-slate-400 transition hover:bg-slate-200 hover:text-slate-700 disabled:opacity-50">
                            <X size={13} />
                        </button>
                    )}
                </span>
            ))}
            {editable && chips.length > 0 && (
                <button type="button" className={iosBtnGhost} disabled={busy} onClick={onReset}>Сбросить</button>
            )}
            {editable && (
                <button type="button" className={iosBtnSecondary} disabled={busy} onClick={onOpen}>
                    Фильтры <SlidersHorizontal size={15} />
                </button>
            )}
        </div>
    );
};

const OptionChips = ({ options, selected, onToggle }) => (
    <div className="flex flex-wrap gap-1.5">
        {options.map((option) => {
            const on = selected.includes(option.value);
            return (
                <button key={option.value} type="button" aria-pressed={on} onClick={() => onToggle(option.value)}
                        className={`inline-flex items-center gap-1 rounded-lg px-2.5 py-1.5 text-[13px] ring-1 transition ${on
                            ? 'bg-blue-50 text-blue-700 ring-blue-200' : 'bg-white text-slate-700 ring-slate-200 hover:bg-slate-50'}`}>
                    {on && <Check size={13} aria-hidden="true" />}
                    {option.label}
                </button>
            );
        })}
    </div>
);

/* «Возраст не указан: Показывать / Скрывать» — как «Указан возраст» на hh, но сегментами с названными вариантами
   (правило владельца 06.10.2026: выбор из двух — сегментами, под «i» — по строке на вариант). Сеткой: оболочка
   телефона ставит flex-ряды столбиком. */
const MissingChoice = ({ label, what, value, onChange }) => (
    <div className="grid items-center gap-3 py-1" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
        <div className="flex items-center gap-1.5 text-[13px] text-slate-700">
            {label}
            <IosHint text={`hh знает ${what} не у всех. Показывать — в выдаче и те, кто его не указал. Скрывать — только `
                + 'резюме, где он указан.'} />
        </div>
        <IosSegmented value={value ? 'hide' : 'show'} onChange={(next) => onChange(next === 'hide')} size="sm"
                      ariaLabel={label}
                      options={[{ value: 'show', label: 'Показывать' }, { value: 'hide', label: 'Скрывать' }]} />
    </div>
);

/* «От» и «до» — сеткой (оболочка телефона ставит flex-ряды столбиком). */
const RangeField = ({ title, unit, from, to, only, missingLabel, missingWhat, onFrom, onTo, onOnly }) => (
    <div className="space-y-1.5">
        <div className={iosGroupLabel}>{title}</div>
        <div className="grid items-center gap-2" style={{ gridTemplateColumns: 'minmax(0, 1fr) minmax(0, 1fr)' }}>
            <input className={iosInput} inputMode="numeric" placeholder={`от${unit ? `, ${unit}` : ''}`} value={from}
                   aria-label={`${title}: от`} onChange={(event) => onFrom(event.target.value)} />
            <input className={iosInput} inputMode="numeric" placeholder={`до${unit ? `, ${unit}` : ''}`} value={to}
                   aria-label={`${title}: до`} onChange={(event) => onTo(event.target.value)} />
        </div>
        <MissingChoice label={missingLabel} what={missingWhat} value={only} onChange={onOnly} />
    </div>
);

const SCREEN_HINT = 'Бот смотрит, кого рекрутеры отметили «Подходит» и «Не подходит», и находит балл, ниже которого '
    + 'среди кандидатов под эти фильтры почти никто не подошёл. Включён — таких он сразу убирает из «Новых» в «Отсеяно», '
    + 'рекрутер может вернуть любого. Выключен — бот никого не убирает. Возраст и пол бот сам не учитывает: их задают '
    + 'только фильтры поиска на hh.';

const FiltersSheet = ({ api, toast, vacancy, screening, manage, onClose, onSaved }) => {
    const [draft, setDraft] = useState(() => hhFilterDraft(null));
    const [auto, setAuto] = useState(true);
    const [saving, setSaving] = useState(false);
    const openId = vacancy?.hh_vacancy_id || null;
    // Черновик — один раз при открытии окна: живой канал перечитывает вакансию каждые несколько секунд, и сброс черновика
    // на каждый тычок стирал бы то, что руководитель уже отметил.
    const vacancyRef = useRef(vacancy);
    vacancyRef.current = vacancy;
    useEffect(() => {
        if (!openId) return;
        setDraft(hhFilterDraft(vacancyRef.current?.filters));
        setAuto(vacancyRef.current?.auto_screen !== false);
    }, [openId]);

    const set = (key, value) => setDraft((current) => ({ ...current, [key]: value }));
    const toggle = (key) => (value) => setDraft((current) => ({
        ...current,
        [key]: current[key].includes(value) ? current[key].filter((item) => item !== value) : [...current[key], value],
    }));
    const save = () => {
        if (!vacancy || saving) return;
        setSaving(true);
        api.put(`/hh/search/${vacancy.hh_vacancy_id}/filters`, hhFiltersBody(draft, auto))
            .then(({ data }) => {
                // Сменились ли фильтры и пойдёт ли поиск заново — говорит сервер: порядок отметок в окне — не смена, а у
                // выключенного поиска он не начнётся.
                toast(hhFiltersSavedText(data?.saved, 'Фильтры сохранены'), 'success');
                onSaved(data);
            })
            .catch((error) => toast(errorOf(error, 'Фильтры не сохранились'), 'error'))
            .finally(() => setSaving(false));
    };

    const groups = screening?.groups || [];
    const genders = [{ value: '', label: 'Не важно' }, ...(screening?.genders || [])];
    // Мост до hh/1.7 передаёт hh только одиночные значения: тип занятости, формат работы, образование и «только с
    // указанным…» hh пока не применит (возраст, пол, зарплату, опыт и статус поиска портал отсеет и сам).
    const waits = !screening?.multi && (draft.employment_form.length || draft.work_format.length || draft.education_level.length);
    return (
        <IosModal open={Boolean(vacancy)} onClose={onClose} maxWidth="max-w-xl" sizeKey="filters"
                  title="Фильтры поиска" subtitle={vacancy ? [vacancy.name, vacancy.area].filter(Boolean).join(' · ') : ''}
                  footer={vacancy ? (
                      <div className="grid w-full items-center gap-2" style={{ gridTemplateColumns: 'auto minmax(0, 1fr) auto auto' }}>
                          <button type="button" className={iosBtnGhost} onClick={() => setDraft(hhFilterDraft(null))}>Сбросить</button>
                          <span />
                          <button type="button" className={iosBtnSecondary} onClick={onClose}>Отмена</button>
                          <button type="button" className={iosBtnPrimary} disabled={saving} onClick={save}>Сохранить</button>
                      </div>
                  ) : null}>
            {vacancy && (
                <div className="space-y-5">
                    {groups.filter((group) => group.key !== 'education_level').map((group) => (
                        <div key={group.key} className="space-y-1.5">
                            <div className={iosGroupLabel}>{group.title}</div>
                            <OptionChips options={group.options} selected={draft[group.key] || []} onToggle={toggle(group.key)} />
                        </div>
                    ))}
                    <RangeField title="Зарплата" unit="₸" from={draft.salaryFrom} to={draft.salaryTo} only={draft.salaryOnly}
                                missingLabel="Зарплата не указана" missingWhat="ожидаемую зарплату"
                                onFrom={(value) => set('salaryFrom', value)} onTo={(value) => set('salaryTo', value)}
                                onOnly={(value) => set('salaryOnly', value)} />
                    <RangeField title="Возраст" unit="лет" from={draft.ageFrom} to={draft.ageTo} only={draft.ageOnly}
                                missingLabel="Возраст не указан" missingWhat="возраст"
                                onFrom={(value) => set('ageFrom', value)} onTo={(value) => set('ageTo', value)}
                                onOnly={(value) => set('ageOnly', value)} />
                    <div className="space-y-1.5">
                        <div className={iosGroupLabel}>Пол</div>
                        <IosSegmented value={draft.gender} onChange={(value) => set('gender', value)} size="sm" ariaLabel="Пол"
                                      options={genders} />
                        <MissingChoice label="Пол не указан" what="пол" value={draft.genderOnly}
                                       onChange={(value) => set('genderOnly', value)} />
                    </div>
                    {groups.filter((group) => group.key === 'education_level').map((group) => (
                        <div key={group.key} className="space-y-1.5">
                            <div className={iosGroupLabel}>{group.title}</div>
                            <OptionChips options={group.options} selected={draft[group.key] || []} onToggle={toggle(group.key)} />
                        </div>
                    ))}
                    {/* Отсев ботом включает и выключает руководитель; рекрутеру переключатель не показывается. */}
                    {manage && (
                        <div className="grid items-center gap-3 border-t border-slate-100 pt-4" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
                            <div className="flex items-center gap-1.5 text-[14px] font-medium text-slate-900">
                                Отсев по баллу <IosHint text={SCREEN_HINT} />
                            </div>
                            <IosSegmented value={auto ? 'on' : 'off'} onChange={(value) => setAuto(value === 'on')} size="sm"
                                          ariaLabel="Отсев по баллу"
                                          options={[{ value: 'off', label: 'Выключен' }, { value: 'on', label: 'Включён' }]} />
                        </div>
                    )}
                    {waits ? (
                        <div className="text-[12px] text-slate-500">
                            Тип занятости, формат работы и образование заработают в поиске после обновления моста hh.
                        </div>
                    ) : null}
                </div>
            )}
        </IosModal>
    );
};

/* ── Вкладка ─────────────────────────────────────────────────────────────── */

const BaseTab = ({ api, toast, boot, caps, onOpenCard, version, onChanged, openId = null, onOpenId }) => {
    const meId = boot?.me?.id;
    const [overview, setOverview] = useState(null);
    const [error, setError] = useState('');
    const [vacancyId, setVacancyId] = useState(readStored);
    const [view, setView] = useState('new');
    const [order, setOrder] = useState('score');
    const [page, setPage] = useState(1);
    const [list, setList] = useState(null);
    const [settings, setSettings] = useState(null);
    const listSeq = useRef(0);

    const loadOverview = useCallback(() => api.get('/hh/base')
        .then(({ data }) => { setOverview(data); setError(''); return data; })
        .catch((requestError) => setError(errorOf(requestError, 'База hh не открылась'))), [api]);
    useEffect(() => { loadOverview(); }, [loadOverview, version]);

    const vacancies = overview?.vacancies || [];
    const shown = useMemo(() => vacancies.filter((item) => item.enabled
        || Object.values(item.counts || {}).some((count) => count > 0)), [vacancies]);
    const current = shown.find((item) => item.hh_vacancy_id === vacancyId) || shown[0] || null;
    const currentId = current?.hh_vacancy_id || null;

    // quiet — перечитывание по тычку или опросу: сбой не показывается всплывашкой каждые 10 секунд. В «Статистике» списка
    // нет — и запрашивать его незачем.
    const loadList = useCallback((quiet) => {
        if (!currentId || view === 'stats') return Promise.resolve();
        const seq = ++listSeq.current;
        return api.get(`/hh/base/${currentId}/resumes`, { view, order, page })
            .then(({ data }) => {
                if (seq !== listSeq.current) return;
                // Список сжался (бот отсеял, кандидата вернули или взяли, сменились фильтры) и страница оказалась за
                // концом — на последнюю, а не пустой экран без листалки.
                if (data && data.page > data.pages) {
                    setPage(data.pages);
                    return;
                }
                setList(data);
            })
            .catch((requestError) => {
                if (seq === listSeq.current && quiet !== true) toast(errorOf(requestError, 'Список не загрузился'), 'error');
            });
    }, [api, currentId, view, order, page, toast]);
    useEffect(() => { setList(null); }, [currentId, view, order]);
    useEffect(() => { loadList(); }, [loadList, version]);

    // Живой канал: тычки, пришедшие разом, сливаются в одно перечитывание; список и открытое резюме — только когда
    // изменилась показанная вакансия (или «перечитать всё»), плитки со счётчиками — всегда.
    const { live, pulse } = useBasePulse(api);
    const [sheetKey, setSheetKey] = useState(0);
    const latest = useRef({});
    latest.current = { loadOverview, loadList, currentId };
    const pending = useRef(null);
    useEffect(() => {
        if (!pulse) return undefined;
        if (!pulse.vacancies) {
            pending.current = 'all';
        } else if (pending.current !== 'all') {
            const set = pending.current instanceof Set ? pending.current : new Set();
            pulse.vacancies.forEach((value) => set.add(value));
            pending.current = set;
        }
        const timer = setTimeout(() => {
            const what = pending.current;
            pending.current = null;
            const { loadOverview: overviewNow, loadList: listNow, currentId: shownId } = latest.current;
            overviewNow();
            if (what === 'all' || (shownId && what instanceof Set && what.has(String(shownId)))) {
                listNow(true);
                setSheetKey((n) => n + 1);
            }
        }, PULSE_COALESCE_MS);
        return () => clearTimeout(timer);
    }, [pulse]);

    // Канала нет (мест нет, сеть рвётся, старый сервер) — опрос каждые 10 секунд: другие рекрутеры берут кандидатов.
    // Канал жив — страховка раз в минуту, пока идёт поиск, ИИ ставит баллы или ждём чьи-то контакты.
    const busy = Boolean(current?.running || (list?.items || []).some((item) => item.scoring || item.status === 'taking'));
    useEffect(() => {
        if (live && !busy) return undefined;
        const timer = setInterval(() => {
            if (!visible()) return;
            loadOverview();
            loadList(true);
            if (!live) setSheetKey((n) => n + 1);
        }, live ? LIVE_POLL_MS : LIST_POLL_MS);
        return () => clearInterval(timer);
    }, [live, busy, loadOverview, loadList]);

    const choose = (value) => {
        setVacancyId(value);
        storeVacancy(value);
        setPage(1);
    };
    const runNow = () => {
        if (!current) return;
        api.post(`/hh/search/${current.hh_vacancy_id}/run`)
            .then(({ data }) => { setOverview(data); toast('Ищем на hh — новые резюме появятся через минуту-две', 'success'); })
            .catch((requestError) => toast(errorOf(requestError, 'Поиск не запустился'), 'error'));
    };
    const changed = useCallback(() => { loadOverview(); loadList(); onChanged(); }, [loadOverview, loadList, onChanged]);
    // Действия прямо на карточке, как на hh: «Взять в работу» — и сразу окно резюме («Ждём контакты», проверка по возврату
    // во вкладку iCORE); «Не подходит» — карточка уходит в «Не подошли».
    const [cardBusy, setCardBusy] = useState(null);
    const takeFromCard = (item) => {
        if (cardBusy) return;
        setCardBusy(item.id);
        takeResume(api, item)
            .then(({ needsHh }) => {
                toast(needsHh ? 'Откройте номер на hh и вставьте его в окне резюме' : 'Берём контакты с hh…', 'success');
                onOpenId(item.id);
            })
            .catch((error) => toast(errorOf(error, 'Не получилось взять в работу'), 'error'))
            .finally(() => { setCardBusy(null); changed(); });
    };
    // Оценка рекрутера (IC-5): «Не подходит» — окном с причиной, «Подходит» — одним нажатием (повторное снимает),
    // комментарий к «Подходит» — окном из резюме. Сервер без оценок — прежний «Не подходит» без причины.
    const feedback = overview?.feedback || null;
    // Причины «Не подходит» — у каждой вакансии свои (владелец 03.12.2026): свои, общие, «Другое».
    const feedbackFor = useCallback((vacancyId) => hhVacancyFeedback(
        feedback, vacancies.find((item) => String(item.hh_vacancy_id) === String(vacancyId))), [feedback, vacancies]);
    const [rateTarget, setRateTarget] = useState(null);
    const askRate = useCallback((item, mode) => setRateTarget({ item, mode }), []);
    // Причины вакансии правит руководитель прямо из окна «Не подходит»: «+ Своя причина» и окно «Причины».
    const [reasonsFor, setReasonsFor] = useState(null);
    const [reasonsBusy, setReasonsBusy] = useState(false);
    const canEditReasons = (vacancyId) => Boolean(caps.manage && feedback?.vacancy_reasons
        && vacancies.some((item) => String(item.hh_vacancy_id) === String(vacancyId) && item.has_search));
    const reasonCall = (request, message) => {
        setReasonsBusy(true);
        return request
            .then(({ data }) => {
                setOverview(data);
                if (message) toast(message, 'success');
                return data.code;
            })
            .catch((error) => {
                toast(errorOf(error, 'Причина не сохранилась'), 'error');
                throw error;
            })
            .finally(() => setReasonsBusy(false));
    };
    const addReason = (vacancyId, label) => reasonCall(
        api.post(`/hh/search/${vacancyId}/reasons`, { label }), 'Причина добавлена — только у этой вакансии');
    const editReason = (vacancyId, code, body, message) => reasonCall(
        api.patch(`/hh/search/${vacancyId}/reasons/${encodeURIComponent(code)}`, body), message);
    const reasonsVacancy = reasonsFor ? vacancies.find((item) => String(item.hh_vacancy_id) === String(reasonsFor)) : null;
    const afterRate = useCallback(() => { changed(); setSheetKey((n) => n + 1); }, [changed]);
    const submitRate = (body) => api.post(`/hh/base/resume/${rateTarget.item.id}/rate`, body)
        .then(() => {
            toast(body.rating === 'unfit' ? 'Отмечен «Не подходит» — бот учтёт причину' : 'Комментарий сохранён — бот его учтёт',
                  'success');
            afterRate();
        })
        .catch((error) => {
            toast(errorOf(error, 'Оценка не сохранилась'), 'error');
            throw error;
        });
    const likeItem = (item) => {
        if (cardBusy) return;
        setCardBusy(item.id);
        api.post(`/hh/base/resume/${item.id}/rate`, { rating: item.rating === 'fit' ? null : 'fit' })
            .catch((error) => toast(errorOf(error, 'Оценка не сохранилась'), 'error'))
            .finally(() => { setCardBusy(null); afterRate(); });
    };
    const rejectFromCard = (item) => {
        if (feedback) {
            askRate(item, 'unfit');
            return;
        }
        if (cardBusy) return;
        setCardBusy(item.id);
        api.post(`/hh/base/resume/${item.id}/status`, { status: 'rejected' })
            .then(() => toast('Отмечен «Не подходит» — он в «Не подошли»', 'success'))
            .catch((error) => toast(errorOf(error, 'Не получилось'), 'error'))
            .finally(() => { setCardBusy(null); changed(); });
    };
    // Фильтры поиска как на hh (владелец 02.12.2026): снять плашку и «Сбросить» — сразу (поиск на hh начнётся заново),
    // остальное — в окне «Фильтры». «Вернуть в список» с карточки в «Отсеяно» — кандидат снова в «Новых».
    const screening = overview?.screening || null;
    const [filtersFor, setFiltersFor] = useState(null);
    const [filterBusy, setFilterBusy] = useState(false);
    const [resetting, setResetting] = useState(null);
    // Фильтры сменились — «Новые» другие: список с первой страницы (на прежней дальней странице было бы пусто).
    const afterFilters = (data) => {
        setOverview(data);
        if (page === 1) loadList(true);
        else setPage(1);
    };
    const saveFilters = (target, filters, message) => {
        if (filterBusy) return Promise.resolve();
        setFilterBusy(true);
        return api.put(`/hh/search/${target.hh_vacancy_id}/filters`, { filters, auto_screen: target.auto_screen !== false })
            .then(({ data }) => { afterFilters(data); toast(hhFiltersSavedText(data?.saved, message), 'success'); })
            .catch((error) => toast(errorOf(error, 'Фильтры не сохранились'), 'error'))
            .finally(() => setFilterBusy(false));
    };
    const keepFromCard = (item) => {
        if (cardBusy) return;
        setCardBusy(item.id);
        api.post(`/hh/base/resume/${item.id}/keep`)
            .then(() => toast('Кандидат вернулся в «Новые»', 'success'))
            .catch((error) => toast(errorOf(error, 'Не получилось вернуть'), 'error'))
            .finally(() => { setCardBusy(null); changed(); });
    };
    // Резюме открыто по ссылке и оно другой вакансии — список под окном переключается на неё (когда плитки загрузятся:
    // окно по ссылке может открыться раньше них).
    const [linkedVacancy, setLinkedVacancy] = useState(null);
    const resumeLoaded = useCallback((item) => setLinkedVacancy(item?.hh_vacancy_id || null), []);
    useEffect(() => {
        if (!linkedVacancy || !shown.some((item) => item.hh_vacancy_id === linkedVacancy)) return;
        if (linkedVacancy !== currentId) {
            setVacancyId(linkedVacancy);
            storeVacancy(linkedVacancy);
            setPage(1);
        }
        setLinkedVacancy(null);
    }, [linkedVacancy, shown, currentId]);

    if (error && !overview) return <div className={`${iosCard} p-6 text-center text-[13.5px] text-slate-600`}>{error}</div>;
    if (!overview) return <Loading text="Открываем базу hh…" />;

    const counts = current?.counts || {};
    const viewOptions = (screening ? [...VIEWS, SCREENED_VIEW] : VIEWS).map((option) => {
        const count = option.value === 'new' ? (counts.new || 0) + (counts.taking || 0) : (counts[option.value] || 0);
        return { value: option.value, label: count ? `${option.label} ${count}` : option.label };
    });
    if (feedback) viewOptions.push({ value: 'stats', label: 'Статистика' });
    const stats = view === 'stats' && Boolean(feedback);
    // Фильтры поиска — над «Новыми»: у вакансии с фильтрами там карточки, которые вернул поиск с ними.
    const filtered = Object.keys(current?.filters || {}).length > 0;
    const items = list?.items || [];
    return (
        <div className="space-y-4">
            {!overview.bridge?.ready && (
                <Notice tone="amber" title="Мост hh на шлюзе ещё не обновлён">Поиск по базе начнёт работать после его обновления</Notice>
            )}
            {overview.bridge?.ready && overview.bridge?.session && overview.bridge.session !== 'ok' && (
                <Notice tone="red" title="Мост hh потерял вход">Поиск и резюме не обновляются, пока владелец не войдёт в hh заново</Notice>
            )}
            <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
                {shown.map((item) => (
                    <VacancyTile key={item.hh_vacancy_id} vacancy={item} active={item.hh_vacancy_id === currentId}
                                 onClick={() => choose(item.hh_vacancy_id)} />
                ))}
                {caps.manage && (
                    <button type="button" onClick={() => setSettings('pick')}
                            className="flex items-center gap-2.5 rounded-2xl border border-dashed border-slate-300 px-4 py-3 text-left text-[13.5px] font-medium text-slate-600 transition hover:border-blue-300 hover:text-blue-700">
                        <Plus size={16} /> Вакансии для поиска
                    </button>
                )}
            </div>

            {!current ? (
                <Empty>{caps.manage ? 'Выберите вакансию, опишите портрет сотрудника — и поиск по базе hh начнётся'
                    : 'Поиск по базе hh ещё не включён — его включает руководитель рекрутинга'}</Empty>
            ) : (
                <>
                    <div className="flex flex-wrap items-center justify-between gap-3">
                        <div className="flex flex-wrap items-center gap-2">
                            <IosSegmented value={stats ? 'stats' : view} onChange={(value) => { setView(value); setPage(1); }}
                                          options={viewOptions} ariaLabel="Кандидаты" />
                            {!stats && (
                                <IosSegmented value={order} onChange={(value) => { setOrder(value); setPage(1); }}
                                              options={view === 'taken' ? TAKEN_ORDERS : ORDERS} size="sm" ariaLabel="Порядок" />
                            )}
                        </div>
                        <div className="flex flex-wrap items-center justify-end gap-2">
                            <span className="text-[12.5px] text-slate-500">{hhBaseSearchLine(current)}</span>
                            {current.enabled && (
                                <button type="button" className={iosBtnSecondary} disabled={!current.can_run_now} onClick={runNow}
                                        title={current.can_run_now ? 'Найти новые резюме сейчас' : 'Поиск идёт или был только что'}>
                                    <RefreshCw size={15} className={current.running ? 'animate-spin' : ''} /> Искать сейчас
                                </button>
                            )}
                            {caps.manage && (
                                <button type="button" className={iosBtnGhost} onClick={() => setSettings(current)}>
                                    <Settings2 size={15} /> Настроить
                                </button>
                            )}
                        </div>
                    </div>
                    {view === 'new' && screening && (
                        <FilterBar vacancy={current} screening={screening} canEdit={caps.manage || caps.take} busy={filterBusy}
                                   onRemove={(key) => saveFilters(current, hhWithoutFilter(current.filters, key), 'Фильтр снят')}
                                   onReset={() => setResetting(current)}
                                   onOpen={() => setFiltersFor(current)} />
                    )}
                    {stats ? <BaseStats api={api} toast={toast} vacancy={current} refreshKey={sheetKey}
                                        onEditReasons={canEditReasons(current.hh_vacancy_id) ? () => setReasonsFor(current.hh_vacancy_id) : null} />
                        : list === null ? <Loading text="Загружаем кандидатов…" /> : items.length === 0 ? (
                            <Empty>{view === 'new'
                                ? (current.running
                                    ? (filtered ? 'Ищем на hh с этими фильтрами — карточки появятся через минуту-две'
                                        : 'Ищем на hh — первые резюме появятся через минуту-две')
                                    : (filtered ? 'С этими фильтрами новых карточек нет' : 'Новых кандидатов нет'))
                                : view === 'taken' ? 'Из базы ещё никого не взяли'
                                    : view === 'screened' ? 'Никого не отсеяли' : 'Пусто'}</Empty>
                        ) : (
                            // Одной колонкой, как выдача hh.
                            <div className="max-w-5xl space-y-3">
                                {items.map((item) => (
                                    <ResumeCard key={item.id} api={api} item={item} meId={meId} caps={caps} busy={cardBusy === item.id}
                                                feedback={feedbackFor(currentId)} onOpen={onOpenId} onTake={takeFromCard} onReject={rejectFromCard}
                                                onLike={likeItem} onKeep={keepFromCard} />
                                ))}
                            </div>
                        )}
                    {!stats && list && list.pages > 1 && (
                        <IosPager page={list.page} pageCount={list.pages} total={list.total}
                                  from={(list.page - 1) * PAGE_SIZE + 1} to={Math.min(list.total, list.page * PAGE_SIZE)}
                                  onPage={setPage} unit="резюме" />
                    )}
                </>
            )}

            <ResumeSheet api={api} toast={toast} id={openId} meId={meId} caps={caps} feedback={feedback} feedbackFor={feedbackFor}
                         onRate={askRate} onLike={likeItem} onClose={() => onOpenId(null)} onChanged={changed}
                         onOpenCard={onOpenCard} onLoaded={resumeLoaded} refreshKey={sheetKey} />
            <RateDialog open={Boolean(rateTarget)} mode={rateTarget?.mode} item={rateTarget?.item}
                        feedback={feedbackFor(rateTarget?.item?.hh_vacancy_id)}
                        onClose={() => setRateTarget(null)} onSubmit={submitRate}
                        onAddReason={canEditReasons(rateTarget?.item?.hh_vacancy_id)
                            ? (label) => addReason(rateTarget.item.hh_vacancy_id, label) : null}
                        onEditReasons={canEditReasons(rateTarget?.item?.hh_vacancy_id)
                            ? () => setReasonsFor(rateTarget.item.hh_vacancy_id) : null} />
            {/* Причины «Не подходит» вакансии (руководитель): поверх окна оценки — закрылось, и выбор в нём на месте. */}
            <ReasonsSheet open={Boolean(reasonsVacancy)} vacancy={reasonsVacancy} max={feedback?.label_max || 80} busy={reasonsBusy}
                          onClose={() => setReasonsFor(null)}
                          onAdd={(label) => addReason(reasonsVacancy.hh_vacancy_id, label)}
                          onRename={(reason, label) => editReason(reasonsVacancy.hh_vacancy_id, reason.code, { label }, 'Причина переименована')}
                          onRemove={(reason) => editReason(reasonsVacancy.hh_vacancy_id, reason.code, { active: false },
                                                           `«${reason.label}» убрана — старые оценки остаются с ней`).catch(() => {})}
                          onHide={(reason, hide) => editReason(reasonsVacancy.hh_vacancy_id, reason.code, { hidden: hide }, null)
                              .catch(() => {})} />
            <SearchSettings api={api} toast={toast} target={settings} vacancies={vacancies} onClose={() => setSettings(null)}
                            onSaved={(data, savedId) => { setOverview(data); setSettings(null); choose(savedId); loadList(); }} />
            <FiltersSheet api={api} toast={toast} vacancy={filtersFor} screening={screening} manage={caps.manage}
                          onClose={() => setFiltersFor(null)}
                          onSaved={(data) => { setFiltersFor(null); afterFilters(data); }} />
            {/* «Сбросить» над выдачей — с вопросом: фильтры общие для всех рекрутеров вакансии, и один промах стёр бы их
                у всех. */}
            <ConfirmDialog open={Boolean(resetting)} onClose={() => setResetting(null)} busy={filterBusy}
                           title="Сбросить все фильтры?" confirmLabel="Сбросить"
                           text="Фильтры общие для всех рекрутеров этой вакансии. Поиск на hh пойдёт без них."
                           onConfirm={() => saveFilters(resetting, {}, 'Фильтры сброшены').then(() => setResetting(null))} />
        </div>
    );
};

export default BaseTab;
