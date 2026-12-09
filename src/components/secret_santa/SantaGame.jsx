import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { CalendarClock, FileSignature, Gift, Lock, Mail, Search, Send, Snowflake, Users } from 'lucide-react';
import InfoHint from '../common/InfoHint';
import { prefersReducedMotion } from '../ui/ios';
import RingFallback from './RingFallback';
import SantaAgreement from './SantaAgreement';
import SantaCountdown from './SantaCountdown';
import { SantaCard, Sparkles } from './SantaDecor';
import { createSantaScene, webglAvailable } from './santaScene';
import {
    LETTER_COLORS, WISH_MAX_LENGTH, almatyMoment, blockedText, counterVisible, errorText, formatDay, formatMoney, formatWhen,
    participantsView, phaseAfterRefresh, plural,
    stageOf, wishLength, wishProblem,
} from './santaModel';
import envelopeImage from './assets/envelope.webp';
import hollyImage from './assets/holly.webp';
import presentsLeftImage from './assets/presents-left.webp';
import presentsRightImage from './assets/presents-right.webp';
import reindeerImage from './assets/reindeer.webp';

/*
 * Игра участника: письмо → пожелание → хоровод конвертов → кому дарить.
 *
 * Хореография (постановка владельца: «раздел открывается, прилетает к тебе
 * письмо, открывается… сначала записать что хочешь… рандомайзер… сделать
 * плавную анимацию»; 24.11.2026: «сделай более удобный и красивый
 * рандомайзер… и после выбора чтобы данный конверт открывался»):
 *   intro    — 3D-конверт прилетает с края экрана, переворачивается печатью к
 *              нам, открывается, письмо выезжает; карточка пожелания вырастает
 *              ровно из письма (FLIP от его прямоугольника на экране), конверт
 *              уходит вниз. Пока пожелания нет, письмо прилетает при каждом
 *              входе в раздел — владелец хотел видеть его «с первого кадра».
 *              Полёт можно пропустить щелчком;
 *   letter   — пишем пожелание; «Отправить» приводит оленёнка с условиями
 *              участия (SantaAgreement, 02.12.2026): подпись пёрышком —
 *              и пожелание с подписью уходят одним запросом (/join);
 *   sending  — карточка сворачивается обратно в письмо, письмо уходит в
 *              конверт, клапан закрывается, конверт улетает «к Санте»;
 *   waiting  — вступил: обратный отсчёт до дня жеребьёвки (его ставит глава
 *              отдела); в этот день приходит уведомление;
 *   closed   — не вступил, а приём писем закрыт;
 *   draw     — над карточкой медленно кружится хоровод из шести
 *              разноцветных конвертов, в карточке — «Вытянуть имя» (нажать
 *              можно и на сам хоровод: всё на одном экране, и на телефоне);
 *   spinning — хоровод разгоняется, пока сервер тянет имя, и тормозит ровно
 *              на конверте (цвет ничего не решает — решает сервер);
 *   opening  — конверт напротив выходит вперёд, остальные исчезают; клапан
 *              открывается, конфетти, письмо выезжает — и вырастает в
 *              карточку подопечного, как карточка пожелания из письма;
 *   result   — кому вы дарите и его пожелание (или пометка «ещё не внесено»)
 *              и обратный отсчёт до дня подарков;
 *   list     — игра отдела без жеребьёвки (владелец 09.12.2026, СЗоВ: «жеребьёвки
 *              нет, сотрудник будет видеть весь список участвующих и их
 *              пожелания»): отсчёт до дня подарков и все вступившие с пожеланиями.
 *
 * Имён в хороводе нет и в браузер они не приходят: сервер отдаёт только своего
 * подопечного, когда он вытянут.
 *
 * 3D-холст — во весь корень раздела (stageEl, порталом), а не рамкой внутри него:
 * владелец 24.11.2026 увидел, что в рамке анимации обрезаны. Места письма и
 * хоровода считаются от корня по раскладке.
 *
 * Без WebGL (старая видеокарта, удалённый рабочий стол) хоровод — картинки
 * этих же конвертов на CSS-кольце (RingFallback). 3D — украшение: каждая
 * кнопка работает и без него.
 */

const MODEL_BASE = `${import.meta.env.BASE_URL || '/'}models/secret-santa/`;
const MORPH_MS = 560;
const RING_HEX = LETTER_COLORS.map((color) => color.hex);

const sleep = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });

/* Прямоугольник элемента внутри корня раздела — по раскладке, без transform:
   карточка в момент замера может быть сжата анимацией. */
function rectIn(el, root) {
    if (!el || !root) return null;
    let left = 0;
    let top = 0;
    let node = el;
    while (node && node !== root) {
        left += node.offsetLeft;
        top += node.offsetTop;
        node = node.offsetParent;
    }
    if (node !== root) return null;
    return { left, top, width: el.offsetWidth, height: el.offsetHeight };
}

/* Карточка вырастает из 3D-письма: ставим её поверх письма трансформацией и
   отпускаем в своё место (FLIP). Пока она «письмо», на ней бумага письма
   (data-morph, santa.css). При «уменьшить движение» — сразу на месте. */
function useGrowFromLetter(cardRef, morph, active, stageEl, reduced, clearMorph) {
    useLayoutEffect(() => {
        const card = cardRef.current;
        if (!morph?.from || !card || !stageEl || !active) return undefined;
        const to = rectIn(card, stageEl);
        if (reduced || !to || !to.width || !to.height) {
            clearMorph(null);
            return undefined;
        }
        const { from } = morph;
        card.style.transformOrigin = '0 0';
        card.style.transition = 'none';
        card.style.transform = `translate(${from.left - to.left}px, ${from.top - to.top}px) scale(${from.width / to.width}, ${from.height / to.height})`;
        card.dataset.morph = '1';
        void card.offsetWidth;
        card.style.transition = `transform ${MORPH_MS}ms cubic-bezier(0.2, 0.8, 0.2, 1)`;
        card.style.transform = '';
        const done = window.setTimeout(() => {
            card.dataset.morph = '0';
            card.style.transition = '';
            clearMorph(null);
        }, MORPH_MS);
        return () => window.clearTimeout(done);
    }, [cardRef, morph, active, stageEl, reduced, clearMorph]);
}

const BADGE_SPARKLES = [
    { x: 7, y: 22, size: 18, delay: 0, color: '#f4b400' },
    { x: 95, y: 30, size: 14, delay: -0.9, color: '#ff5c8a' },
    { x: 88, y: 90, size: 16, delay: -1.7, color: '#f4b400' },
    { x: 11, y: 86, size: 12, delay: -2.2, color: '#ff7aa2' },
    { x: 58, y: 1, size: 11, delay: -1.3, color: '#ffc531' },
];

/* Подопечный: фото из профиля в розовом круге, без фото — олень. */
function RecipientBadge({ person }) {
    const [broken, setBroken] = useState(false);
    const photo = person?.avatar_url && !broken ? person.avatar_url : null;
    return (
        <div className="santa-badge">
            <div className="santa-badge-circle">
                {photo
                    ? <img src={photo} alt="" onError={() => setBroken(true)} className="santa-badge-photo" />
                    : <img src={reindeerImage} alt="" className="santa-badge-deer" />}
            </div>
            <Sparkles points={BADGE_SPARKLES} className="santa-badge-sparkles" />
        </div>
    );
}

/* Заголовок карточки с красным значком-подарком. Текст слева — с гибкой
   шириной: оболочка телефона переносит флекс-ряды, которым «не хватает места»
   по полной длине текста, и значок вставал отдельной строкой. */
function CardTitle({ icon: Icon = Gift, center = false, className = '', children }) {
    return (
        <h2 className={`santa-h2 flex items-center gap-3 ${center ? 'justify-center' : ''} ${className}`}>
            <span className="santa-chip" aria-hidden="true"><Icon size={18} strokeWidth={2.2} /></span>
            <span className={center ? 'min-w-0' : 'min-w-0 flex-1'}>{children}</span>
        </h2>
    );
}

/* Участник списка: фото из профиля, без фото — инициалы. */
function ParticipantAvatar({ person }) {
    const [broken, setBroken] = useState(false);
    const initials = String(person?.name || '').split(/\s+/).filter(Boolean).slice(0, 2)
        .map((word) => Array.from(word)[0] || '').join('').toLocaleUpperCase('ru');
    return (
        <span className="santa-wl-avatar" aria-hidden="true">
            {person?.avatar_url && !broken
                ? <img src={person.avatar_url} alt="" loading="lazy" onError={() => setBroken(true)} />
                : initials}
        </span>
    );
}

// Поиск над списком — когда людей больше, чем видно с одного взгляда.
const SEARCH_FROM = 8;

/* Игра без жеребьёвки (владелец 09.12.2026, СЗоВ: «жеребьёвки нет, сотрудник будет
   видеть весь список участвующих и их пожелания»): все вступившие отдела — ФИО и
   пожелание. Он сам — первым, с пометкой «Вы»: его пожелание не меняется, под ним —
   подписанные условия (отдельной карточки «Ваше пожелание» в этой игре нет).
   На широком экране — карточками в колонки по всей ширине (владелец 09.12.2026: «слишком
   длинный… разложить по экрану, сделать столбцами и строками», santa.css), поиск — в
   строке заголовка; на телефоне — списком. */
function ParticipantsCard({ people, onAgreement }) {
    const [query, setQuery] = useState('');
    const shown = useMemo(() => participantsView(people, query), [people, query]);
    return (
        <SantaCard seed={29} className="px-4 pb-4 sm:px-6 sm:pb-6 santa-rise">
            <div className="santa-wl-head">
                <div className="min-w-0">
                    <CardTitle icon={Users} className="text-[18px]">
                        Участники и их пожелания
                        <InfoHint side="left" className="ml-1.5 align-middle"
                                  text="Жеребьёвки в отделе нет: здесь все, кто вступил в игру, и их пожелания." />
                    </CardTitle>
                    <p className="santa-muted mt-1 text-[13px] tabular-nums">
                        {people.length} {plural(people.length, 'участник', 'участника', 'участников')}
                    </p>
                </div>
                {people.length > SEARCH_FROM && (
                    <label className="santa-wl-search">
                        <Search size={16} strokeWidth={2.2} aria-hidden="true" />
                        <input type="search" value={query} onChange={(event) => setQuery(event.target.value)}
                               placeholder="Найти по ФИО или пожеланию" aria-label="Найти участника"
                               className="santa-input" />
                    </label>
                )}
            </div>
            <ul className="santa-wl mt-4">
                {shown.map((person) => (
                    <li key={person.id} className={`santa-wl-item ${person.me ? 'is-me' : ''}`}>
                        <ParticipantAvatar person={person} />
                        <div className="min-w-0 flex-1">
                            <div className="santa-wl-name">
                                <span className="min-w-0 break-words">{person.name}</span>
                                {person.me && <span className="santa-wl-me">Вы</span>}
                            </div>
                            <p className="santa-text santa-wl-wish">{person.wish}</p>
                            {person.me && (
                                <div className="santa-wl-own">
                                    <span className="santa-final-badge"><Lock size={12} strokeWidth={2.6} aria-hidden="true" /> не меняется</span>
                                    {onAgreement && (
                                        <button type="button" className="santa-btn-ghost" onClick={onAgreement}>
                                            <FileSignature size={14} aria-hidden="true" /> Условия участия
                                        </button>
                                    )}
                                </div>
                            )}
                        </div>
                    </li>
                ))}
                {!shown.length && <li className="santa-wl-empty">Никого не нашли</li>}
            </ul>
        </SantaCard>
    );
}

function WishEditor({ initial = '', busy, onSave, onCancel, submitLabel, submitIcon: SubmitIcon = null, autoFocus = false,
    rows = 4, locked = false }) {
    const [text, setText] = useState(initial);
    const problem = locked ? null : wishProblem(text);
    const length = wishLength(text);
    const areaRef = useRef(null);
    useEffect(() => {
        if (autoFocus) areaRef.current?.focus({ preventScroll: true });
    }, [autoFocus]);
    const submit = (event) => {
        event.preventDefault();
        if (!problem && !busy) onSave(text);
    };
    return (
        <form onSubmit={submit} className="space-y-3">
            <textarea ref={areaRef} value={text} rows={rows} onChange={(e) => setText(e.target.value)}
                      readOnly={locked}
                      aria-label="Что вы хотите получить в подарок"
                      placeholder="Например: настольную игру, тёплый плед или хорошую книгу"
                      className="santa-input min-h-[118px] resize-y leading-relaxed"
                      onKeyDown={(e) => {
                          if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) submit(e);
                      }} />
            {/* Владелец 02.12.2026: «само пожелание потом не меняется, надо это прописать однозначно». */}
            <p className="santa-final-note">
                <Lock size={14} strokeWidth={2.4} aria-hidden="true" />
                <span>Пожелание отправляется один раз — <b>изменить его потом будет нельзя</b>.</span>
            </p>
            <div className="flex flex-wrap items-center justify-between gap-3">
                <span className={`text-[12px] tabular-nums ${problem === 'too_long' ? 'text-red-600' : 'santa-muted'}`}
                      aria-live="polite">
                    {counterVisible(text) ? `${length} / ${WISH_MAX_LENGTH}` : ''}
                </span>
                <div className="flex items-center gap-2">
                    {onCancel && (
                        <button type="button" className="santa-btn-secondary" onClick={onCancel} disabled={busy}>Отмена</button>
                    )}
                    <button type="submit" className="santa-btn" disabled={Boolean(problem) || busy}>
                        {SubmitIcon && <SubmitIcon size={17} strokeWidth={2.2} aria-hidden="true" />}
                        {busy ? 'Отправляем…' : submitLabel}
                    </button>
                </div>
            </div>
        </form>
    );
}

export default function SantaGame({ screen, api, toast, onScreen, reload, stageEl }) {
    const reduced = useMemo(() => prefersReducedMotion(), []);
    const [webgl] = useState(() => webglAvailable());
    const [sceneFailed, setSceneFailed] = useState(false);
    const use3d = webgl && !sceneFailed;

    const [phase, setPhase] = useState(() => stageOf(screen));
    const [letterMorph, setLetterMorph] = useState(null);   // {from} — карточка пожелания из письма
    const [resultMorph, setResultMorph] = useState(null);   // {from} — карточка подопечного из письма конверта
    const [letterHidden, setLetterHidden] = useState(false);
    const [busy, setBusy] = useState(false);
    const [drawingFromGone, setDrawingFromGone] = useState(false);
    // Условия участия: 'sign' — перед отправкой письма, 'view' — посмотреть подписанные.
    const [agreement, setAgreement] = useState(null);
    const pendingWishRef = useRef('');

    const canvasRef = useRef(null);
    const letterRef = useRef(null);
    const resultRef = useRef(null);
    const stageSlotRef = useRef(null);
    const fallbackRef = useRef(null);
    const sceneRef = useRef(null);
    const [sceneLive, setSceneLive] = useState(false);
    // Карточка (пожелания и подопечного) уже выросла из письма — второй раз её
    // «появление» не играем.
    const morphedRef = useRef(false);
    const resultMorphedRef = useRef(false);
    // Хоровод уже вышел на экран — повторно «вырастать» не будет.
    const ringShownRef = useRef(false);
    /* Повторный вход в действие отсекаем ссылкой, а не состоянием busy: до
       перерисовки обработчик видит старое busy, и два быстрых нажатия запустили
       бы две анимации (сервер повтор выдержит — отдаст ту же пару). */
    const actionRef = useRef(false);
    const phaseRef = useRef(phase);
    phaseRef.current = phase;

    const receiver = screen.pair?.receiver || null;
    const canDraw = Boolean(screen.draw?.available);
    const ringPhase = phase === 'draw' || (phase === 'gone' && canDraw);
    const ringOnScreen = ringPhase || phase === 'spinning' || phase === 'opening';

    // ── Сцена ───────────────────────────────────────────────────────────
    useEffect(() => {
        if (!use3d || !stageEl || !canvasRef.current) return undefined;
        let scene;
        try {
            scene = createSantaScene(canvasRef.current, {
                modelBase: MODEL_BASE,
                ringColors: RING_HEX,
                reducedMotion: reduced,
                onError: () => setSceneFailed(true),
            });
        } catch {
            setSceneFailed(true);
            return undefined;
        }
        sceneRef.current = scene;
        setSceneLive(true);
        scene.ready.catch(() => {});
        return () => {
            scene.dispose();
            sceneRef.current = null;
            ringShownRef.current = false;
            setSceneLive(false);
        };
    }, [use3d, reduced, stageEl]);

    const syncLayout = useCallback(() => {
        const scene = sceneRef.current;
        const canvas = canvasRef.current;
        if (!scene || !stageEl || !canvas) return;
        scene.resize(canvas.clientWidth, canvas.clientHeight);
        const slots = {};
        const letter = rectIn(letterRef.current, stageEl);
        if (letter) {
            slots.envelope = {
                cx: letter.left + letter.width / 2,
                cy: letter.top + letter.height * 0.66,
                width: Math.min(letter.width * 0.7, 400),
            };
        }
        const stage = rectIn(stageSlotRef.current, stageEl);
        if (stage) {
            slots.stage = {
                cx: stage.left + stage.width / 2,
                cy: stage.top + stage.height * 0.52,
                height: stage.height,
                width: Math.min(stage.width * 0.29, 150),
                openWidth: Math.min(stage.width * 0.5, 280),
            };
        }
        scene.layout(slots);
    }, [stageEl]);

    useLayoutEffect(() => {
        syncLayout();
    });

    useEffect(() => {
        if (!stageEl || typeof ResizeObserver === 'undefined') return undefined;
        const observer = new ResizeObserver(() => syncLayout());
        observer.observe(stageEl);
        return () => observer.disconnect();
    }, [stageEl, syncLayout]);

    // ── Письмо прилетает ───────────────────────────────────────────────
    useEffect(() => {
        if (phase !== 'intro') return undefined;
        let cancelled = false;
        (async () => {
            const scene = sceneRef.current;
            if (use3d && !scene) return; // холст ещё не на месте — эффект повторится, когда сцена появится
            if (use3d && scene) {
                try {
                    await scene.ready;
                } catch {
                    return; // модель не загрузилась — сцена отключится, сработает ветка без WebGL
                }
                if (cancelled) return;
                syncLayout();
                await scene.playArrival();
                if (cancelled) return;
                const from = reduced ? null : scene.letterRect();
                morphedRef.current = Boolean(from);
                setLetterMorph(from ? { from } : null);
                setPhase('letter');
                scene.handOffLetter();
            } else {
                await sleep(reduced ? 0 : 1600);
                if (cancelled) return;
                setPhase('letter');
            }
        })();
        return () => { cancelled = true; };
    }, [phase, use3d, sceneLive, reduced, syncLayout]);

    const skipIntro = () => {
        if (phase === 'intro') sceneRef.current?.finishAll();
    };

    useGrowFromLetter(letterRef, letterMorph, phase === 'letter', stageEl, reduced, setLetterMorph);
    useGrowFromLetter(resultRef, resultMorph, phase === 'result', stageEl, reduced, setResultMorph);

    // ── Хоровод на экране ──────────────────────────────────────────────
    useEffect(() => {
        const scene = sceneRef.current;
        if (!use3d || !scene) return undefined;
        if (!ringOnScreen) {
            // Подопечного показывает письмо выбранного конверта — хоровод убирает сама сцена.
            if (ringShownRef.current && phase !== 'result') scene.hideRing();
            ringShownRef.current = false;
            return undefined;
        }
        if (ringShownRef.current) return undefined;
        ringShownRef.current = true;
        let cancelled = false;
        let shown = false;
        scene.ready.then(() => {
            if (cancelled) return;
            shown = true;
            syncLayout();
            scene.showRing({ appear: !reduced });
        }).catch(() => {});
        return () => {
            cancelled = true;
            if (!shown) ringShownRef.current = false;
        };
    }, [ringOnScreen, phase, use3d, sceneLive, reduced, syncLayout]);

    /* Новый экран с сервера вне действий (возврат на вкладку, правка пожелания):
       подопечный мог уйти, имена — закончиться; стадию пересчитываем. */
    const applyFresh = useCallback((fresh) => {
        if (!fresh) return;
        onScreen(fresh);
        const next = phaseAfterRefresh(phaseRef.current, fresh);
        if (next !== phaseRef.current) setPhase(next);
    }, [onScreen]);

    // ── Пожелание и условия участия ─────────────────────────────────────
    /* «Отправить пожелание» не отправляет сразу: сначала оленёнок приносит условия
       (владелец 02.12.2026: «перед отправкой письма… вы принимаете условие…»).
       Пожелание и подпись уходят вместе — одним запросом и одной транзакцией. */
    const askAgreement = (text) => {
        if (busy || actionRef.current || phase !== 'letter') return;
        pendingWishRef.current = text;
        setAgreement('sign');
    };

    const joinOnce = async (signature) => {
        setBusy(true);
        let data = null;
        try {
            ({ data } = await api.post('/join', { wish: pendingWishRef.current, signature }));
        } catch (error) {
            toast?.(errorText(error, 'Не удалось отправить письмо'), 'error');
            // Срок вышел, пока писали (или, при вступлении после срока, коллеги разобрали
            // последние имена), — экран перечитываем: он покажет «приём закрыт».
            if (['SANTA_REGISTRATION_CLOSED', 'SANTA_LATE_NO_PAIR'].includes(error?.response?.data?.code)) {
                setAgreement(null);
                reload().then(applyFresh);
            }
            return;
        } finally {
            setBusy(false);
        }
        setAgreement(null);
        const next = stageOf(data, { introSeen: true });
        const scene = sceneRef.current;
        setPhase('sending');
        if (use3d && scene && !reduced) {
            const card = letterRef.current;
            syncLayout();
            const target = scene.homeLetterRect();
            const from = rectIn(card, stageEl);
            if (card && target && from) {
                card.dataset.morph = '1';
                card.style.transformOrigin = '0 0';
                card.style.transition = 'transform 420ms cubic-bezier(0.4, 0, 0.2, 1)';
                card.style.transform = `translate(${target.left - from.left}px, ${target.top - from.top}px) scale(${target.width / from.width}, ${target.height / from.height})`;
            }
            try {
                await scene.playSend({ onLetterBack: () => setLetterHidden(true) });
            } catch {
                // модель отвалилась посреди отправки — письмо уже принято, идём дальше
            }
        } else {
            await sleep(reduced ? 0 : 720);
        }
        const card = letterRef.current;
        if (card) {
            card.style.transform = '';
            card.style.transition = '';
            card.dataset.morph = '0';
        }
        setLetterHidden(false);
        onScreen(data);
        setPhase(next);
    };

    const acceptAgreement = async (signature) => {
        if (actionRef.current) return;
        actionRef.current = true;
        try {
            await joinOnce(signature);
        } finally {
            actionRef.current = false;
        }
    };

    // Отсчёт дошёл до нуля (настал день жеребьёвки) — экран перечитываем.
    const onCountdownDone = useCallback(() => {
        reload().then(applyFresh);
    }, [reload, applyFresh]);

    // ── Хоровод: вытянуть имя ──────────────────────────────────────────
    const drawOnce = async (replace) => {
        const scene = use3d ? sceneRef.current : null;
        const fallback = use3d ? null : fallbackRef.current;
        setBusy(true);
        setDrawingFromGone(replace);
        setPhase('spinning');
        scene?.spinRing();
        fallback?.spin();
        const stop = () => (scene ? scene.stopRing() : fallback?.stop() ?? Promise.resolve());
        let data;
        try {
            ({ data } = await api.post('/draw', { replace }));
            const pair = data?.pair;
            if (!pair || pair.state !== 'active') {
                const error = new Error('no pair');
                error.screen = data;
                throw error;
            }
        } catch (error) {
            await stop();
            const fresh = error?.screen || (await reload());
            if (!error?.screen) toast?.(errorText(error, 'Не удалось вытянуть имя'), 'error');
            const next = fresh ? stageOf(fresh, { introSeen: true }) : (replace ? 'gone' : 'draw');
            if (fresh) onScreen(fresh);
            scene?.settleRing();
            fallback?.reset();
            setDrawingFromGone(false);
            setPhase(next);
            setBusy(false);
            return;
        }
        await stop();
        setPhase('opening');
        let from = null;
        if (scene) {
            try {
                await scene.pickFront();
                await scene.openPicked();
                from = reduced ? null : scene.pickedLetterRect();
            } catch {
                // модель отвалилась — подопечный уже вытянут, просто показываем его
            }
        } else {
            await fallback?.reveal();
        }
        onScreen(data);
        resultMorphedRef.current = Boolean(from);
        setResultMorph(from ? { from } : null);
        setDrawingFromGone(false);
        setPhase('result');
        scene?.handOffPicked();
        setBusy(false);
    };

    const draw = async () => {
        if (busy || actionRef.current || !canDraw) return;
        actionRef.current = true;
        try {
            await drawOnce(phaseRef.current === 'gone');
        } finally {
            actionRef.current = false;
        }
    };

    // Подопечный ещё не написал пожелание — вернулись на вкладку, перечитаем.
    useEffect(() => {
        if (phase !== 'result' || screen.pair?.receiver?.wish) return undefined;
        let last = Date.now();
        const onVisible = () => {
            if (document.visibilityState !== 'visible' || Date.now() - last < 30000) return;
            last = Date.now();
            reload().then(applyFresh);
        };
        document.addEventListener('visibilitychange', onVisible);
        return () => document.removeEventListener('visibilitychange', onVisible);
    }, [phase, screen.pair?.receiver?.wish, reload, applyFresh]);

    // ── Разметка ───────────────────────────────────────────────────────
    const letterPhase = phase === 'intro' || phase === 'letter' || phase === 'sending';
    const choosing = phase === 'spinning' || phase === 'opening';
    /* Холст под содержимым, пока карточка изображает письмо (открытый клапан не
       ложится поверх «письма») и когда карточка подопечного растёт из письма
       конверта (она — над конвертом). Хоровод и полёты письма — над всем. */
    const canvasUnder = phase === 'letter' || (phase === 'sending' && !letterHidden) || phase === 'result';
    const blocked = blockedText(screen.draw?.reason);
    const deadline = screen.schedule?.wish_deadline || null;
    /* Срок приёма в письме и условиях — пока он идёт. Вступающему после срока
       (вступление открыл супер-админ, 07.12.2026) прошедшая дата «принимаются до…»
       противоречила бы тому, что он видит письмо. */
    const joinDeadline = screen.phase === 'registration' ? deadline : null;
    const drawFrom = screen.schedule?.draw_from || null;
    const giftDay = screen.schedule?.gift_day || null;
    // Точное время начала жеребьёвки и вручения подарков (08.12.2026); нет — с начала дня.
    const drawTime = screen.schedule?.draw_time || null;
    const giftTime = screen.schedule?.gift_time || null;
    // Сумма подарка (03.12.2026) — её вписывают со сроками; у старых сроков её может не быть.
    const giftLimit = screen.schedule?.gift_limit || null;
    const limitText = giftLimit ? `до ${formatMoney(giftLimit)}` : '';
    // Подарки — по часам сервера: с заданным временем отсчёт идёт до него, а не до полуночи.
    const giftDayCome = Boolean(giftDay && Date.parse(screen.server_now || '') >= almatyMoment(giftDay, giftTime));
    // Жеребьёвка в последний день приёма писем (08.12.2026): письма — до её времени, а не «включительно».
    const closeTime = deadline && drawFrom && drawTime && deadline === drawFrom ? drawTime : null;
    const untilText = (day) => (closeTime ? formatWhen(day, closeTime) : `${formatDay(day)} включительно`);

    const letterCard = (
        <SantaCard ref={letterRef} seed={11}
                   aria-hidden={phase === 'intro' || letterHidden ? 'true' : undefined}
                   decor={<img src={hollyImage} alt="" aria-hidden="true" className="santa-holly" />}
                   className={`santa-letter santa-paper mx-auto mt-12 w-full max-w-[600px] px-5 pb-5 sm:px-8 sm:pb-8 ${
                       phase === 'intro' || letterHidden ? 'invisible' : ''} ${
                       phase === 'letter' && !letterMorph && !morphedRef.current ? 'santa-rise' : ''} ${
                       phase === 'sending' && !use3d ? 'santa-send-away' : ''}`}
                   data-morph={letterMorph || phase === 'intro' ? '1' : '0'}>
            <div className="santa-paper-body">
                <CardTitle className="text-[20px] leading-snug sm:text-[22px]">
                    <span className="whitespace-nowrap">Что вы хотите получить</span>{' '}
                    <span className="whitespace-nowrap">
                        в подарок?
                        <InfoHint side="left" className="ml-1.5 align-middle"
                                  text={screen.mode === 'list'
                                      ? 'Жеребьёвки в отделе нет: пожелание увидят все участники игры и руководитель группы, который её ведёт.'
                                      : 'Пожелание увидят тот, кто вытянет ваше имя, и руководитель группы, который ведёт игру. Кто ваш Санта — тайна до самого праздника.'} />
                    </span>
                </CardTitle>
                {(joinDeadline || giftLimit) && (
                    <p className="santa-muted mt-1.5 text-[13px]">
                        {joinDeadline && <>Письма принимаются до {untilText(joinDeadline)}</>}
                        {joinDeadline && giftLimit && ' · '}
                        {giftLimit && <span className="santa-limit">сумма подарка {limitText}</span>}
                    </p>
                )}
                <div className="mt-4">
                    {/* Пожелание уже записано (до соглашений) — его не правят, остаётся подписать условия. */}
                    <WishEditor initial={screen.wish?.text || ''} locked={Boolean(screen.wish)}
                                busy={busy || phase !== 'letter'} onSave={askAgreement}
                                submitLabel={screen.wish ? 'Принять условия' : 'Отправить пожелание'}
                                submitIcon={screen.wish ? FileSignature : Send}
                                autoFocus={phase === 'letter' && !letterMorph && !screen.wish} />
                </div>
            </div>
        </SantaCard>
    );

    /* Своё пожелание — только для чтения (02.12.2026: «само пожелание потом не
       меняется»). Под ним — подписанные условия: открыть и посмотреть свою подпись. */
    const myWishCard = screen.joined && screen.wish && phase !== 'list' && (
        <SantaCard seed={23} className="px-4 pb-4 sm:px-5 sm:pb-5">
            <div className="flex items-center justify-between gap-3">
                <div className="santa-h2 flex items-center gap-2.5 text-[14.5px]">
                    <span className="santa-chip santa-chip-sm" aria-hidden="true"><Mail size={14} strokeWidth={2.3} /></span>
                    Ваше пожелание
                </div>
                <span className="santa-final-badge"><Lock size={12} strokeWidth={2.6} aria-hidden="true" /> не меняется</span>
            </div>
            <p className="santa-text mt-2 whitespace-pre-wrap break-words text-[14px] leading-relaxed">{screen.wish.text}</p>
            {screen.agreement && (
                <div className="santa-divider mt-3 flex flex-wrap items-center justify-between gap-2 pt-3">
                    <span className="santa-muted text-[12.5px]">
                        Условия подписаны {formatDay(String(screen.agreement.accepted_at || '').slice(0, 10))}
                    </span>
                    <button type="button" className="santa-btn-ghost" onClick={() => setAgreement('view')}>
                        <FileSignature size={14} aria-hidden="true" /> Условия участия
                    </button>
                </div>
            )}
        </SantaCard>
    );

    /* Вступил — ждёт жеребьёвку (владелец 02.12.2026: «у тех кто всё заполнил
       красивый обратный отсчёт»). Даты нет — её назначит глава отдела. */
    const waitingCard = phase === 'waiting' && (
        <SantaCard seed={31} className="px-5 pb-6 text-center sm:px-8 santa-rise">
            <CardTitle center className="text-[19px]">Вы в игре!</CardTitle>
            {drawFrom ? (
                <>
                    <p className="santa-muted mx-auto mt-1.5 max-w-[440px] text-[13.5px]">
                        Жеребьёвка — {formatWhen(drawFrom, drawTime)}. {drawTime ? 'В это время' : 'В этот день'} придёт уведомление, и вы вытянете имя коллеги.
                        {giftLimit && <> Подарок — <span className="santa-limit">{limitText}</span>.</>}
                    </p>
                    <SantaCountdown day={drawFrom} time={drawTime} serverNow={screen.server_now} title="До жеребьёвки"
                                    onDone={onCountdownDone}
                                    caption={screen.phase === 'registration' && deadline
                                        ? `Письма коллег принимаются до ${untilText(deadline)}`
                                        : null} />
                </>
            ) : (
                <p className="santa-muted mx-auto mt-1.5 max-w-[440px] text-[13.5px]">
                    День жеребьёвки назначит руководитель отдела — когда он настанет, придёт уведомление.
                </p>
            )}
        </SantaCard>
    );

    const closedCard = phase === 'closed' && (
        <SantaCard seed={47} className="mx-auto mt-12 w-full max-w-[600px] px-5 pb-6 text-center sm:px-8 santa-rise">
            <CardTitle center icon={CalendarClock} className="text-[19px]">Приём писем закрыт</CardTitle>
            <p className="santa-muted mx-auto mt-1.5 max-w-[440px] text-[13.5px]">
                {screen.late_join === 'no_one_left'
                    ? 'Вступление вам открыли, но коллеги уже вытянули все имена — пары для вас не осталось. В игре этого года вы не участвуете — в следующий раз обязательно!'
                    : deadline
                        ? `Письма принимались до ${closeTime ? formatWhen(deadline, closeTime) : formatDay(deadline)}. В игре этого года вы не участвуете — в следующий раз обязательно!`
                        : 'В игре этого года вы не участвуете.'}
            </p>
        </SantaCard>
    );

    /* После жеребьёвки — отсчёт до дня подарков (владелец 02.12.2026); в игре без
       жеребьёвки (09.12.2026) — над списком участников. */
    const noDraw = phase === 'list';
    const giftCard = (phase === 'result' || noDraw) && giftDay && (
        <SantaCard seed={59} className="px-5 pb-6 text-center sm:px-8">
            {giftDayCome ? (
                <>
                    <CardTitle center className="text-[19px]">
                        {giftDay === screen.today ? 'Сегодня — день подарков!' : 'День подарков прошёл'}
                    </CardTitle>
                    <p className="santa-muted mx-auto mt-1.5 max-w-[440px] text-[13.5px]">
                        {giftDay === screen.today
                            ? (noDraw ? 'Не забудьте принести подарок — и с наступающим Новым годом!'
                                : 'Не забудьте вручить подарок подопечному — и с наступающим Новым годом!')
                            : `Подарки дарили ${formatWhen(giftDay, giftTime)}. С наступающим Новым годом!`}
                    </p>
                </>
            ) : (
                <SantaCountdown day={giftDay} time={giftTime} serverNow={screen.server_now}
                                title={giftTime ? 'До вручения подарков' : 'До дня подарков'}
                                onDone={onCountdownDone}
                                caption={`${noDraw ? 'Подарок' : 'Подарок подопечному'} — ${formatWhen(giftDay, giftTime)}${limitText ? ` · ${limitText}` : ''}`} />
            )}
        </SantaCard>
    );

    /* Место хоровода — над карточкой, на ночном небе. Нажать можно прямо на
       него: это та же кнопка «Вытянуть имя». */
    const ringStage = ringOnScreen && (
        <button ref={stageSlotRef} type="button" onClick={draw} disabled={busy || choosing || !canDraw}
                aria-label={phase === 'gone' || drawingFromGone ? 'Вытянуть другое имя' : 'Вытянуть имя'}
                className={`santa-ring-stage ${choosing ? 'is-busy' : ''}`}>
            {!use3d && <RingFallback ref={fallbackRef} reducedMotion={reduced} />}
        </button>
    );

    const fromGone = phase === 'gone' || (choosing && drawingFromGone);
    const drawCard = (ringPhase || choosing || (phase === 'gone' && !canDraw)) && (
        <SantaCard seed={37} className="px-5 pb-6 text-center sm:px-6 santa-rise">
            {fromGone && receiver ? (
                <>
                    <h2 className="santa-h2 text-[18px]">{receiver.name} больше не участвует</h2>
                    <p className="santa-muted mx-auto mt-1 max-w-[400px] text-[13.5px]">
                        {canDraw
                            ? 'Коллега уволился, перешёл в другой отдел или ушёл в отпуск без содержания. Вытяните другое имя.'
                            : blocked.text}
                    </p>
                </>
            ) : (
                <>
                    <CardTitle center className="text-[19px]">Кому вы подарите подарок?</CardTitle>
                    <p className="santa-muted mx-auto mt-1.5 max-w-[400px] text-[13.5px]">
                        Хоровод остановится на вашем конверте — и он откроется.
                    </p>
                </>
            )}
            {(canDraw || choosing) && (
                <button type="button" className="santa-btn mt-5 min-w-[220px]" disabled={busy || choosing || !canDraw}
                        onClick={draw}>
                    <Gift size={17} strokeWidth={2.2} aria-hidden="true" />
                    {choosing ? 'Тянем…' : (fromGone ? 'Вытянуть другое имя' : 'Вытянуть имя')}
                </button>
            )}
        </SantaCard>
    );

    const resultCard = phase === 'result' && receiver && (
        <SantaCard ref={resultRef} seed={41} aria-live="polite"
                   className={`santa-paper px-5 pb-16 text-center sm:px-8 sm:pb-[72px] ${
                       resultMorph || resultMorphedRef.current ? '' : 'santa-rise'}`}
                   data-morph={resultMorph ? '1' : '0'}
                   decor={(
                       <>
                           <img src={presentsLeftImage} alt="" aria-hidden="true" className="santa-card-presents santa-card-presents-left" />
                           <img src={presentsRightImage} alt="" aria-hidden="true" className="santa-card-presents santa-card-presents-right" />
                       </>
                   )}>
            <div className="santa-paper-body">
                <RecipientBadge person={receiver} />
                <div className="santa-h2 mt-3 break-words text-[22px] leading-snug">{receiver.name}</div>
                <div className="mt-2.5">
                    <span className="santa-pill"><Gift size={13} strokeWidth={2.4} aria-hidden="true" /> Ваш тайный получатель</span>
                </div>
                <div className="santa-divider mt-6 pt-4 text-left">
                    <div className="santa-h2 flex items-center gap-2.5 text-[14.5px]">
                        <span className="santa-chip santa-chip-sm" aria-hidden="true"><Gift size={14} strokeWidth={2.3} /></span>
                        Пожелание
                    </div>
                    {receiver.wish ? (
                        <p className="santa-text mt-2 whitespace-pre-wrap break-words text-[14.5px] leading-relaxed">{receiver.wish}</p>
                    ) : (
                        <div className="santa-note mt-2.5 flex items-start gap-3 px-3.5 py-3 text-[13.5px]">
                            <Snowflake size={18} className="mt-0.5 shrink-0 text-sky-500" aria-hidden="true" />
                            <span>Пожелание ещё не внесено — оно появится здесь в ближайшее время. Загляните сюда позже.</span>
                        </div>
                    )}
                </div>
            </div>
        </SantaCard>
    );

    const listCard = noDraw && (
        <ParticipantsCard people={screen.participants || []}
                          onAgreement={screen.agreement ? () => setAgreement('view') : null} />
    );

    const blockedCard = phase === 'blocked' && (
        <SantaCard seed={53} className="px-5 pb-6 text-center sm:px-6 santa-rise">
            <h2 className="santa-h2 text-[18px]">{blocked.title}</h2>
            <p className="santa-muted mx-auto mt-1 max-w-[400px] text-[13.5px]">{blocked.text}</p>
        </SantaCard>
    );

    /* Холст — в корне раздела. Мышь сквозь него проходит. */
    const canvas = use3d && stageEl ? createPortal(
        <canvas ref={canvasRef} aria-hidden="true"
                className={`pointer-events-none absolute inset-0 h-full w-full ${canvasUnder ? 'z-10' : 'z-30'}`} />,
        stageEl,
    ) : null;

    return (
        <div className="relative" onClick={skipIntro}>
            {canvas}

            {!use3d && phase === 'intro' && (
                <div className="pointer-events-none absolute inset-x-0 top-24 z-30 flex justify-center" aria-hidden="true">
                    <img src={envelopeImage} alt="" className="santa-fly-in w-[min(76%,340px)]" />
                </div>
            )}

            {letterPhase && letterCard}

            {closedCard}

            {!letterPhase && phase !== 'closed' && (
                <div className={`relative mx-auto mt-4 w-full space-y-10 ${phase === 'list' ? 'santa-list-wrap' : 'max-w-[600px]'}`}>
                    {ringStage}
                    {waitingCard}
                    {drawCard}
                    {resultCard}
                    {giftCard}
                    {listCard}
                    {blockedCard}
                    <div className="santa-rise-late">{myWishCard}</div>
                </div>
            )}

            <SantaAgreement open={agreement !== null} mode={agreement === 'view' ? 'view' : 'sign'}
                            giftDay={giftDay} giftTime={giftTime} giftLimit={giftLimit} deadline={phase === 'letter' ? joinDeadline : null}
                            deadlineTime={closeTime}
                            acceptedAt={screen.agreement?.accepted_at || null}
                            savedSignature={screen.agreement?.signature || null}
                            busy={busy} onAccept={acceptAgreement}
                            onClose={() => { if (!busy) setAgreement(null); }} />
        </div>
    );
}
