import React, { Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
    AlertTriangle, BookOpen, ChevronLeft, Clock, Gauge, Loader2, Mic, MicOff, Monitor,
    RefreshCw, Sparkles, Square, Wallet,
} from 'lucide-react';
import lazyWithRetry from '../../utils/lazyWithRetry';
import {
    APPLE_FONT, IosBadge, IosSection, IosSegmented, iosBtnGhost, iosBtnPrimary,
    iosBtnSecondary, iosCard, iosGroupLabel, scoreTone,
} from '../ui/ios';
import CustomSelect from '../ui/CustomSelect';
import { VoiceLink } from './voice';
import InfoHint from '../common/InfoHint';
import { PROFILE_OPTIONS, TEST_NAME, TEST_PHONE } from './driverProfile';
import { qaScaleLabel, qaShowsComment, qaVerdict, useTrainerQa } from './trainerQa';
import {
    afterCallMs, applySpeech, crmTone, fmtCost, fmtCrm, fmtDuration, fmtLangs, fmtMs, mergeMetrics,
    paceTone, roleLabel, roleSide, statusLabel, summarize,
} from './trainerFormat';

/* Смена в среде Windows (CRM + iCORE Phone + звонок ИИ-водителя) — отдельным
   чанком: он тянет учебную CRM целиком, а раздел открывают и ради журнала. */
const VoiceDesk = lazyWithRetry(() => import('./VoiceDesk'));

/* Полный экран просим ПРЯМО в обработчике нажатия: браузер разрешает его
   только по жесту человека, а чанк смены грузится уже после. */
const askFullscreen = () => {
    try {
        const node = document.documentElement;
        if (!document.fullscreenElement && node.requestFullscreen) node.requestFullscreen().catch(() => {});
    } catch { /* не дали — смена откроется во всё окно браузера */ }
};

/* Раздел «Тренажёр» — голосовой разговор с ИИ и разбор после него.
 *
 * Два режима одной механики, переключаются сегментом в шапке:
 *   «Водитель»  — ИИ играет водителя, вы отвечаете как оператор, в конце разбор;
 *   «Наставник» — наоборот: вы спрашиваете, ИИ отвечает по базе знаний вики.
 *
 * Раздел тестовый и существует ради ЗАМЕРОВ, поэтому цифры не спрятаны в отчёт:
 * пауза до ответа видна прямо во время разговора, а в журнале лежит разбор
 * каждой реплики по звеньям. Кто тормозит — распознавание, модель или озвучка —
 * должно быть видно сразу, без выгрузок.
 *
 * Про цвет. Красим только то, что требует внимания: долгую паузу, ошибку,
 * низкий балл. Нормальные значения остаются нейтральными, иначе экран
 * превращается в светофор, по которому ничего не читается.
 */

const PACE_CLASS = {
    good: 'text-emerald-600',
    warn: 'text-amber-600',
    bad: 'text-rose-600',
    muted: 'text-slate-400',
};

// «Работа в CRM»: всё сделано — обычным цветом текста, недоделанное — тоном.
const CRM_CLASS = { ...PACE_CLASS, plain: 'text-slate-700' };

// scoreTone из общих примитивов отдаёт ИМЯ ТОНА бейджа, а не класс текста:
// баллом мы красим крупную цифру, поэтому переводим тон в цвет здесь, чтобы
// пороги «зелёный/жёлтый/красный» остались общими с очередью и карточкой ревью.
const SCORE_CLASS = {
    green: 'text-emerald-600',
    amber: 'text-amber-600',
    red: 'text-rose-600',
    slate: 'text-slate-400',
};
const scoreClass = (value) => SCORE_CLASS[scoreTone(value)] || SCORE_CLASS.slate;

const MODE_OPTIONS = [
    { value: 'driver', label: 'Водитель' },
    { value: 'mentor', label: 'Наставник' },
];

const TAB_OPTIONS = [
    { value: 'talk', label: 'Разговор' },
    { value: 'log', label: 'Журнал' },
];

/** Плитка с одной цифрой. Подпись сверху, значение крупно — как в «Здоровье». */
const Stat = ({ label, value, tone = 'text-slate-900', hint = null }) => (
    <div className="flex flex-col gap-0.5">
        <span className="text-[10.5px] font-semibold uppercase tracking-wider text-slate-400">{label}</span>
        <span className={`text-[19px] font-semibold tabular-nums leading-tight ${tone}`}>{value}</span>
        {hint && <span className="text-[11px] text-slate-400">{hint}</span>}
    </div>
);

/** Реплика разговора. Человек справа, ИИ слева — как в переписке. */
const Bubble = ({ turn }) => {
    const side = roleSide(turn.role);
    const human = side === 'human';
    return (
        <div className={`flex ${human ? 'justify-end' : 'justify-start'}`}>
            <div className={`max-w-[78%] space-y-1 ${human ? 'items-end' : 'items-start'} flex flex-col`}>
                <span className="px-1 text-[10.5px] font-semibold uppercase tracking-wider text-slate-400">
                    {roleLabel(turn.role)}
                </span>
                <div className={`rounded-2xl px-3.5 py-2.5 text-[14px] leading-relaxed ${
                    human ? 'bg-blue-600 text-white' : 'bg-slate-100 text-slate-900'
                }`}>
                    {/* Показываем ПРОЗВУЧАВШЕЕ, а не сгенерированное: текст
                        открывается под речь, а на перебивании обрывается там же,
                        где оборвался звук. Непрозвучавший хвост не прячем —
                        раздел живёт ради замеров, и «сколько не договорил» надо
                        видеть. shown === null значит «показать целиком»: так
                        ведёт себя реплика, у которой озвучка отказала. */}
                    {turn.shown == null ? turn.text : (
                        <>
                            {turn.shown}
                            {turn.spoken?.cut && turn.shown.length < turn.text.length && (
                                <span className="text-slate-400 line-through">
                                    {turn.text.slice(turn.shown.length)}
                                </span>
                            )}
                        </>
                    )}
                </div>
                {!!(turn.sources || []).length && (
                    <div className="flex flex-wrap gap-1.5 px-1 pt-0.5">
                        {turn.sources.map((source, index) => (
                            <span key={`${source.article_id}-${index}`}
                                  className="inline-flex items-center gap-1 rounded-lg bg-slate-100 px-2 py-1 text-[11px] text-slate-600">
                                <BookOpen className="h-3 w-3 text-slate-400" />
                                {source.title || 'статья'}
                            </span>
                        ))}
                    </div>
                )}
                {turn.pace_ms != null && (
                    <span className={`px-1 text-[11px] tabular-nums ${PACE_CLASS[paceTone(turn.pace_ms)]}`}>
                        пауза {fmtMs(turn.pace_ms)}
                    </span>
                )}
            </div>
        </div>
    );
};

/** Человеческие названия звеньев из /ping. */
const LINK_NAMES = { stt: 'распознавание', llm: 'собеседник', tts: 'озвучка' };

const TrainerView = ({ apiBaseUrl, withAccessTokenHeader, showToast, user }) => {
    const [tab, setTab] = useState('talk');
    const [mode, setMode] = useState('driver');
    const [scenarios, setScenarios] = useState([]);
    const [scenario, setScenario] = useState('');
    const [health, setHealth] = useState(null);

    const [session, setSession] = useState(null);
    const [turns, setTurns] = useState([]);
    const [live, setLive] = useState('');
    const [phase, setPhase] = useState('idle');   // idle | starting | listening | thinking | speaking
    const [review, setReview] = useState(null);
    const [cost, setCost] = useState(null);
    // ИИ-оценка по шкале отдела последнего разговора: { sessionId, qa } —
    // считается в фоне, карточка спрашивает её сама.
    const [graded, setGraded] = useState(null);
    const [problems, setProblems] = useState([]);

    const [sessions, setSessions] = useState([]);
    const [detail, setDetail] = useState(null);
    const [loadingLog, setLoadingLog] = useState(false);
    /* Смена в среде Windows: с кем начать (ключ сценария или 'random'). */
    const [desk, setDesk] = useState(null);
    /* Аккаунт водителя смены: 'random' — у каждого звонка свой (владелец,
       30.11.2026), 'test' — тестовый профиль с постоянным номером. */
    const [deskProfile, setDeskProfile] = useState('random');

    const linkRef = useRef(null);
    const sessionRef = useRef(null);
    const busyRef = useRef(false);
    // Реплика человека, сказанная, пока модель ещё думала над прошлой. Копим,
    // а не выбрасываем: выброшенная реплика выглядит как «бот меня не слышит».
    const pendingRef = useRef(null);
    // Запись «отменённый ответ не прозвучал»: следующий ход уходит после неё.
    const savingRef = useRef(null);
    // showToast пересоздаётся на каждом рендере App — в зависимостях эффекта он
    // заставлял бы раздел перезагружаться от любого чиха. Держим в ref.
    const toastRef = useRef(showToast);
    useEffect(() => { toastRef.current = showToast; }, [showToast]);

    const headers = useCallback(() => withAccessTokenHeader({}), [withAccessTokenHeader]);

    const api = useCallback(async (path, options = {}) => {
        const response = await fetch(`${apiBaseUrl}/api/trainer${path}`, {
            ...options,
            headers: { ...headers(), 'Content-Type': 'application/json', ...(options.headers || {}) },
        });
        const data = await response.json().catch(() => ({}));
        if (!response.ok) throw new Error(data.detail || data.error || `HTTP ${response.status}`);
        return data;
    }, [apiBaseUrl, headers]);

    // ── загрузка справочников ────────────────────────────────────────────────

    useEffect(() => {
        let alive = true;
        Promise.all([api('/ping'), api('/scenarios')])
            .then(([ping, list]) => {
                if (!alive) return;
                setHealth(ping);
                setScenarios(list.scenarios || []);
                setScenario((current) => current || list.scenarios?.[0]?.key || '');
            })
            .catch((error) => { if (alive) setProblems([error.message]); });
        return () => { alive = false; };
    }, [api]);

    const loadLog = useCallback(() => {
        setLoadingLog(true);
        api('/sessions')
            .then((data) => setSessions(data.sessions || []))
            .catch((error) => toastRef.current?.(`Журнал не загрузился: ${error.message}`, 'error'))
            .finally(() => setLoadingLog(false));
    }, [api]);

    useEffect(() => { if (tab === 'log') loadLog(); }, [tab, loadLog]);

    // ── разговор ─────────────────────────────────────────────────────────────

    const pushTurn = useCallback((turn) => setTurns((prev) => [...prev, turn]), []);

    const speak = useCallback(async (text, turnId, since, replyTo = null) => {
        const link = linkRef.current;
        if (!link || !sessionRef.current) return;   // разговор уже завершили
        setPhase('speaking');
        try {
            const result = await link.speak(text, {
                turnId, since, sessionId: sessionRef.current, replyTo,
            });
            if (turnId && (result?.voice_to_voice_ms || result?.spoken)) {
                if (result.voice_to_voice_ms) {
                    setTurns((prev) => prev.map((t) => (t.id === turnId
                        ? { ...t, pace_ms: result.voice_to_voice_ms } : t)));
                }
                // Услышанное шлём и сюда тоже: это путь для НОРМАЛЬНОГО конца
                // реплики, когда следующей может не быть вовсе. tts_audio_ms
                // НЕ шлём — его уже прибавил поток озвучки, второй раз удвоило
                // бы сессионный итог.
                const saving = api(`/turns/${turnId}`, {
                    method: 'PATCH',
                    body: JSON.stringify({
                        voice_to_voice_ms: result.voice_to_voice_ms ?? undefined,
                        spoken_ms: result.spoken?.spoken_ms,
                        spoken_chars: result.spoken?.spoken_chars,
                        speech_cut: result.spoken?.cut,
                    }),
                }).catch(() => {});
                // Ответ не прозвучал, потому что человек продолжил фразу: дальше
                // уйдёт продолжение, и сервер обязан знать, что этот ответ не
                // слышали, ДО того, как соберёт историю для модели. Следующий
                // ход ждёт эту запись (handleUtterance), даже если пришёл раньше.
                if (result.cancelled || result.yielded) {
                    savingRef.current = saving;
                    await saving;
                    if (savingRef.current === saving) savingRef.current = null;
                }
            }
        } catch (error) {
            // И тост, и строка в «Что пошло не так»: тост уезжает через
            // несколько секунд, а причина молчания нужна на экране до конца
            // разговора — иначе раздел снова выглядит просто сломанным.
            toastRef.current?.(`Озвучка: ${error.message}`, 'error');
            setProblems((prev) => (prev.includes(error.message)
                ? prev : [...prev, `озвучка: ${error.message}`]));
            // Звука не будет — значит текст обязан быть виден целиком, иначе
            // человек не узнает даже того, что собеседник хотел сказать.
            if (turnId) {
                setTurns((prev) => prev.map((t) => (t.id === turnId ? { ...t, shown: null } : t)));
            }
        } finally {
            // Только если разговор ещё идёт: «Завершить» могли нажать прямо
            // во время речи, и тогда раздел уже в 'idle' — возврат в
            // 'listening' воскрешал бы его с закрытым микрофоном.
            if (sessionRef.current) setPhase('listening');
        }
    }, [api]);

    const handleUtterance = useCallback(async ({ text, metrics, at, seq = null }) => {
        if (!sessionRef.current) return;
        // Занято — значит модель ЕЩЁ ДУМАЕТ над прошлой репликой. Реплику не
        // выбрасываем: копим и склеим со следующей. Раньше busyRef держался до
        // конца ОЗВУЧКИ, и всё сказанное человеком поверх речи собеседника
        // пропадало молча — то есть настоящее перебивание было невозможно.
        if (busyRef.current) {
            pendingRef.current = pendingRef.current
                ? { text: `${pendingRef.current.text} ${text}`.trim(), at, seq,
                    metrics: mergeMetrics(pendingRef.current.metrics, metrics) }
                : { text, at, metrics, seq };
            return;
        }
        // Склеиваем то, что человек успел сказать, пока модель думала: иначе
        // порядок реплик разъедется, если следующая придёт раньше разбора.
        const carried = pendingRef.current;
        pendingRef.current = null;
        const said = carried ? `${carried.text} ${text}`.trim() : text;
        const sent = carried ? mergeMetrics(carried.metrics, metrics) : metrics;

        busyRef.current = true;
        setLive('');
        setPhase('thinking');
        pushTurn({ id: `human-${Date.now()}`, role: mode === 'driver' ? 'trainee' : 'asker',
                   text: said });
        let answer = null;
        try {
            if (savingRef.current) await savingRef.current;
            answer = await api(`/sessions/${sessionRef.current}/turn`, {
                method: 'POST', body: JSON.stringify({ text: said, ...sent }),
            });
            // Собеседник молча ждёт («минутку, сейчас посмотрю») — пузыря нет.
            if (answer.silent) setPhase('listening');
            else {
                pushTurn({
                    id: answer.turn_id, role: answer.role, text: answer.text,
                    sources: answer.sources, pace_ms: null, shown: '',
                });
            }
        } catch (error) {
            toastRef.current?.(`Собеседник не ответил: ${error.message}`, 'error');
            setPhase('listening');
        } finally {
            // Освобождаем СРАЗУ после ответа модели, а не после озвучки: пока
            // собеседник говорит, человек имеет право заговорить — в этом и
            // состоит перебивание.
            busyRef.current = false;
        }
        if (answer && !answer.silent) await speak(answer.text, answer.turn_id, at, seq);
        // Если человек говорил, пока собеседник отвечал, и больше ничего не
        // сказал, — его реплику всё равно надо отдать, а не потерять.
        const waiting = pendingRef.current;
        if (waiting) {
            pendingRef.current = null;
            handleUtteranceRef.current(waiting);
        }
    }, [api, mode, pushTurn, speak]);

    const handleUtteranceRef = useRef(handleUtterance);
    useEffect(() => { handleUtteranceRef.current = handleUtterance; }, [handleUtterance]);

    const start = useCallback(async () => {
        setPhase('starting');
        // Хвосты прошлого разговора не должны приклеиваться к новому: реплика,
        // застрявшая в очереди, унесла бы с собой prev с чужим turn_id, а
        // залипший busyRef заставил бы новый разговор молчать.
        pendingRef.current = null;
        busyRef.current = false;
        setTurns([]);
        setReview(null);
        setCost(null);
        setGraded(null);
        setProblems([]);
        try {
            const created = await api('/sessions', {
                method: 'POST',
                body: JSON.stringify({
                    mode,
                    scenario: mode === 'driver' ? scenario : null,
                    client: {
                        ua: navigator.userAgent,
                        screen: `${window.screen?.width}x${window.screen?.height}`,
                    },
                }),
            });
            setSession(created);
            sessionRef.current = created.session_id;

            const link = new VoiceLink({
                apiBaseUrl,
                headers,
                // Телефонный тракт нужен только водителю: он звонит. У
                // наставника от узкой полосы речь просто хуже.
                mode,
                onEvent: (type, payload) => {
                    if (type === 'live') setLive(payload.text);
                    else if (type === 'utterance') handleUtteranceRef.current(payload);
                    else if (type === 'speech_start') {
                        setPhase('speaking');
                        setTurns((prev) => applySpeech(prev, type, payload));
                    } else if (type === 'yield') {
                        // Человек продолжил фразу раньше, чем собеседник ответил:
                        // ответ не прозвучал — пузырь показывает его зачёркнутым.
                        setTurns((prev) => applySpeech(prev, type, payload));
                    } else if (type === 'said' || type === 'speech_end') {
                        setTurns((prev) => applySpeech(prev, type, payload));
                        if (type === 'speech_end') setPhase('listening');
                    } else if (type === 'barge') {
                        setTurns((prev) => applySpeech(prev, type, payload));
                        // Событие с ПОЛНЫМ описанием: какое правило сработало,
                        // на каких словах, сколько успело прозвучать. На проде
                        // все десять таких событий лежали с пустым payload, и по
                        // ним нельзя было ни привязать перебивание к реплике, ни
                        // подобрать пороги.
                        api(`/sessions/${sessionRef.current}/event`, {
                            method: 'POST',
                            body: JSON.stringify({
                                level: 'info', code: 'barge_in',
                                message: `правило ${payload.rule}`,
                                payload,
                            }),
                        }).catch(() => {});
                    } else if (type === 'error') {
                        setProblems((prev) => [...prev, `${payload.where}: ${payload.message}`]);
                    }
                },
            });
            linkRef.current = link;
            await link.start();
            setPhase('listening');

            if (created.opening) {
                // id приветствия берём с сервера: с turn_id = null его замеры
                // не пишутся вовсе, и на проде все десять приветствий остались
                // без единой цифры.
                const openingId = created.opening_turn_id ?? `open-${Date.now()}`;
                // shown = '' ставим ТОЛЬКО когда id настоящий: события речи
                // ходят по turn_id, и со старым сервером (он opening_turn_id не
                // отдаёт) они бы не нашли пузырь, а текст остался бы пустым
                // навсегда. Асимметрия деплоя здесь штатная: Pages и Render
                // едут порознь.
                pushTurn({ id: openingId, role: 'driver', text: created.opening,
                           shown: created.opening_turn_id ? '' : null });
                await speak(created.opening, created.opening_turn_id ?? null, 0);
            }
        } catch (error) {
            // Канал мог успеть взять микрофон и открыть контекст до отказа —
            // без остановки они остаются висеть, и каждая повторная попытка
            // добавляет ещё один живой микрофон.
            try { linkRef.current?.stop(); } catch { /* уже остановлен */ }
            linkRef.current = null;
            sessionRef.current = null;
            setPhase('idle');
            setProblems((prev) => [...prev, error.message]);
            toastRef.current?.(`Не удалось начать: ${error.message}`, 'error');
        }
    }, [api, apiBaseUrl, headers, mode, pushTurn, scenario, speak]);

    const finish = useCallback(async () => {
        const id = sessionRef.current;
        linkRef.current?.stop();
        linkRef.current = null;
        setPhase('idle');
        setLive('');
        if (!id) return;
        try {
            const result = await api(`/sessions/${id}/finish`, { method: 'POST' });
            setReview(result.review);
            setCost(result.cost);
            setGraded(result.qa ? { sessionId: id, qa: result.qa } : null);
            if (result.review_error) {
                setProblems((prev) => [...prev, `разбор: ${result.review_error}`]);
            }
        } catch (error) {
            toastRef.current?.(`Не удалось закрыть разговор: ${error.message}`, 'error');
        } finally {
            sessionRef.current = null;
            setSession(null);
        }
    }, [api]);

    // Микрофон и сокет обязаны закрыться при уходе с раздела: иначе вкладка
    // продолжает слушать, а Soniox — тарифицировать.
    useEffect(() => () => { linkRef.current?.stop(); }, []);

    const summary = useMemo(() => summarize(turns), [turns]);
    const running = phase !== 'idle' && phase !== 'starting';

    // ── разметка ─────────────────────────────────────────────────────────────

    const scenarioOptions = useMemo(() => scenarios.map((item) => ({
        value: item.key,
        label: `${item.title} · ${item.difficulty}/10 · ${item.lang}`,
    })), [scenarios]);

    // Плашка говорит о ЗВЕНЬЯХ, а не о ключах. «Ключ на месте» и «ключ рабочий»
    // — разные вещи: 22.08.2026 GEMINI_API_KEY был на месте, а звук пропал,
    // потому что кончились кредиты. Здесь видно только то, что видно снаружи:
    // осталось ли у звена хоть чем выполниться. Живой отказ провайдера
    // приходит текстом в «Что пошло не так».
    const linkTrouble = useMemo(() => {
        const links = health?.links;
        if (!links) return [];
        return Object.entries(links)
            .filter(([, state]) => !state.ready?.length)
            .map(([name, state]) => `${LINK_NAMES[name] || name} — нечем: `
                + `${(state.missing || []).join(', ') || 'цепочка пуста'}`);
    }, [health]);

    return (
        <div className="mx-auto w-full max-w-5xl space-y-5" style={{ fontFamily: APPLE_FONT }}>
            <header className="flex flex-wrap items-end justify-between gap-3">
                <div className="space-y-1">
                    <h1 className="text-[26px] font-semibold tracking-tight text-slate-900">Тренажёр</h1>
                    <p className="text-[13.5px] text-slate-500">
                        Голосовой разговор с ИИ и разбор после него. Раздел тестовый.
                    </p>
                </div>
                <IosSegmented value={tab} options={TAB_OPTIONS} onChange={setTab} ariaLabel="Раздел тренажёра" />
            </header>

            {!!linkTrouble.length && (
                <div className="flex items-start gap-2.5 rounded-2xl bg-amber-50 px-4 py-3 text-[13px] text-amber-900 ring-1 ring-amber-200">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-500" />
                    <span>{linkTrouble.join('; ')}. Раздел будет отказывать на этих звеньях.</span>
                </div>
            )}

            {tab === 'talk' ? (
                <div className="space-y-4">
                    <IosSection
                        title="Собеседник"
                        right={<IosSegmented value={mode} options={MODE_OPTIONS} onChange={setMode}
                                             size="sm" ariaLabel="Режим" />}
                        hint={mode === 'driver'
                            ? 'ИИ играет водителя и намеренно не помогает: детали называет, только если о них прямо спросить.'
                            : 'ИИ отвечает как опытный оператор и опирается на базу знаний вики — на те статьи, которые вам разрешено читать.'}
                    >
                        <div className="flex flex-wrap items-center gap-3">
                            {mode === 'driver' && (
                                <div className="min-w-[280px] flex-1">
                                    <CustomSelect
                                        value={scenario}
                                        onChange={setScenario}
                                        options={scenarioOptions}
                                        disabled={running}
                                        placeholder="Выберите сценарий"
                                    />
                                </div>
                            )}
                            {!running && mode === 'driver' ? (
                                /* Аккаунт водителя смены — сегментами с «i» (правило
                                   владельца: из двух вариантов — не галочкой). */
                                <div className="flex items-center gap-1.5">
                                    <IosSegmented value={deskProfile} onChange={setDeskProfile} size="sm"
                                        ariaLabel="Аккаунт водителя"
                                        options={PROFILE_OPTIONS.map((item) => ({ value: item.value, label: item.label }))} />
                                    <InfoHint title="Аккаунт водителя в смене"
                                        text={'«Случайный» — у каждого звонка новый выдуманный водитель: ФИО, номер, ИИН, ВУ, '
                                            + 'парк и номера в CRM; по ним стажёр ищет учётку и оформляет обращение. '
                                            + `«Тестовый профиль» — всегда один и тот же выдуманный водитель (${TEST_NAME}, ${TEST_PHONE}): `
                                            + 'по этому номеру его учётку можно проверить и на стенде, и на проде. '
                                            + 'Он есть в «Учетных записях водителей» в любой смене.'} />
                                </div>
                            ) : null}
                            {!running && mode === 'driver' ? (
                                /* Владелец, 25.11.2026: смена — как на компьютере
                                   оператора: Windows на весь экран, CRM в браузере,
                                   звонок ИИ-водителя приходит в iCORE Phone. */
                                <button className={iosBtnPrimary} disabled={!scenario || phase === 'starting'}
                                        onClick={() => { askFullscreen(); setDesk(scenario); }}>
                                    <Monitor className="h-4 w-4" /> Начать смену
                                </button>
                            ) : null}
                            {!running ? (
                                <button className={mode === 'driver' ? iosBtnSecondary : iosBtnPrimary} onClick={start}
                                        disabled={phase === 'starting' || (mode === 'driver' && !scenario)}>
                                    {phase === 'starting'
                                        ? <><Loader2 className="h-4 w-4 animate-spin" /> Подключаем микрофон…</>
                                        : <><Mic className="h-4 w-4" /> {mode === 'driver' ? 'Только голос' : 'Начать разговор'}</>}
                                </button>
                            ) : (
                                <button className={iosBtnSecondary} onClick={finish}>
                                    <Square className="h-4 w-4" /> Завершить и разобрать
                                </button>
                            )}
                            {running && (
                                <span className="inline-flex items-center gap-2 text-[13px] text-slate-500">
                                    <span className={`h-2 w-2 rounded-full ${
                                        phase === 'speaking' ? 'bg-amber-500' : 'bg-rose-500'} animate-pulse`} />
                                    {phase === 'speaking' ? 'собеседник говорит'
                                        : phase === 'thinking' ? 'думает…' : 'слушаю вас'}
                                </span>
                            )}
                        </div>
                    </IosSection>

                    {(running || turns.length > 0) && (
                        <div className={`${iosCard} overflow-hidden`}>
                            <div className="flex flex-wrap gap-x-8 gap-y-3 border-b border-slate-100 px-4 py-3">
                                <Stat label="Пауза до ответа" value={fmtMs(summary.pace)}
                                      tone={PACE_CLASS[paceTone(summary.pace)]}
                                      hint={summary.paceWorst ? `худшая ${fmtMs(summary.paceWorst)}` : null} />
                                <Stat label="Модель" value={fmtMs(summary.llm)} />
                                <Stat label="Озвучка" value={fmtMs(summary.tts)} />
                                <Stat label="Реплик" value={summary.turns} />
                                {/* Синтезировано ≠ услышано. До 22.08.2026 пятая
                                    часть реплик собеседника не звучала вовсе, и
                                    заметить это было нечем. */}
                                {summary.heard != null && (
                                    <Stat label="Дослушано" value={`${summary.heard}%`}
                                          tone={summary.heard >= 95 ? 'text-slate-900'
                                              : summary.heard >= 75 ? 'text-amber-600' : 'text-rose-600'} />
                                )}
                                {summary.barge > 0 && <Stat label="Перебиваний" value={summary.barge} />}
                            </div>
                            <div className="max-h-[46vh] space-y-3 overflow-y-auto px-4 py-4">
                                {turns.map((turn) => <Bubble key={turn.id} turn={turn} />)}
                                {live && (
                                    <div className="flex justify-end">
                                        <div className="max-w-[78%] rounded-2xl bg-blue-50 px-3.5 py-2.5 text-[14px] text-blue-900/70">
                                            {live}…
                                        </div>
                                    </div>
                                )}
                                {!turns.length && !live && (
                                    <p className="py-8 text-center text-[13px] text-slate-400">
                                        Нажмите «Начать разговор» и говорите вслух.
                                    </p>
                                )}
                            </div>
                        </div>
                    )}

                    {!!problems.length && (
                        <IosSection title="Что пошло не так">
                            <ul className="space-y-1.5">
                                {problems.map((problem, index) => (
                                    <li key={index} className="flex items-start gap-2 text-[13px] text-rose-600">
                                        <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                                        <span>{problem}</span>
                                    </li>
                                ))}
                            </ul>
                        </IosSection>
                    )}

                    {graded && <QaSection api={api} sessionId={graded.sessionId} initial={graded.qa} />}

                    {review && <ReviewCard review={review} cost={cost} />}
                </div>
            ) : (
                <LogTab
                    api={api}
                    sessions={sessions}
                    loading={loadingLog}
                    detail={detail}
                    onOpen={(id) => api(`/sessions/${id}`).then(setDetail)
                        .catch((error) => toastRef.current?.(error.message, 'error'))}
                    onBack={() => setDetail(null)}
                    onReload={loadLog}
                />
            )}

            {desk ? (
                <Suspense fallback={null}>
                    <VoiceDesk
                        api={api}
                        apiBaseUrl={apiBaseUrl}
                        headers={headers}
                        scenarios={scenarios}
                        initialKey={desk}
                        initialProfile={deskProfile}
                        operator={user?.name || null}
                        onExit={() => { setDesk(null); if (tab === 'log') loadLog(); }}
                    />
                </Suspense>
            ) : null}
        </div>
    );
};

/** Разбор после разговора: балл, критерии, что пропущено. */
const ReviewCard = ({ review, cost }) => (
    <IosSection title="Разбор" right={cost ? (
        <span className="inline-flex items-center gap-1.5 text-[12px] text-slate-500">
            <Wallet className="h-3.5 w-3.5" /> {fmtCost(cost.total)}
        </span>
    ) : null}>
        <div className="flex items-baseline gap-2">
            <span className={`text-[34px] font-semibold tabular-nums ${scoreClass(review.score)}`}>
                {review.score}
            </span>
            <span className="text-[13px] text-slate-400">/ 100</span>
        </div>
        <div className="space-y-2">
            {(review.criteria || []).map((item, index) => (
                <div key={index} className="flex items-start justify-between gap-4 border-t border-slate-100 pt-2">
                    <div className="space-y-0.5">
                        <div className="text-[13.5px] font-medium text-slate-800">{item.name}</div>
                        <div className="text-[12.5px] text-slate-500">{item.comment}</div>
                    </div>
                    <span className="shrink-0 text-[13.5px] font-semibold tabular-nums text-slate-700">
                        {item.points}/{item.max}
                    </span>
                </div>
            ))}
        </div>
        {!!(review.critical || []).length && (
            <div className="space-y-1 rounded-xl bg-rose-50 px-3 py-2.5">
                <div className={iosGroupLabel}>Критические ошибки</div>
                {review.critical.map((item, index) => (
                    <div key={index} className="text-[13px] text-rose-700">{item}</div>
                ))}
            </div>
        )}
        {review.recommendation && (
            <p className="text-[13.5px] leading-relaxed text-slate-700">{review.recommendation}</p>
        )}
    </IosSection>
);

/** ИИ-оценка звонка по шкале отдела — как оценили бы этот звонок на линии
    (voice_trainer/qa.py, тот же движок, что у «ИИ-оценки»). Считается в фоне:
    пока её нет, карточка так и говорит и спрашивает сама. */
const QA_TONE = {
    ok: 'text-emerald-600', bad: 'text-rose-600', mid: 'text-amber-600', muted: 'text-slate-400',
};
const QaSection = ({ api, sessionId, initial }) => {
    const { qa, retry } = useTrainerQa(api, sessionId, initial);
    if (!qa) return null;
    return (
        <IosSection
            title="ИИ-оценка"
            right={qa.status === 'done' ? <span className="text-[12px] text-slate-500">{qaScaleLabel(qa)}</span> : null}
        >
            {qa.status === 'pending' ? (
                <div className="flex items-start gap-2.5 text-[13.5px] text-slate-600">
                    <Loader2 className="mt-0.5 h-4 w-4 shrink-0 animate-spin text-slate-400" />
                    <span>
                        ИИ оценивает звонок по шкале отдела — обычно до двух минут. Можно уйти:
                        оценка останется в «Журнале».
                    </span>
                </div>
            ) : qa.status === 'error' ? (
                <div className="flex flex-wrap items-center gap-3">
                    <span className="text-[13.5px] text-rose-600">
                        Оценка не получилась{qa.error ? `: ${qa.error}` : ''}.
                    </span>
                    <button className={iosBtnSecondary} onClick={retry}>
                        <RefreshCw className="h-3.5 w-3.5" /> Повторить
                    </button>
                </div>
            ) : (
                <>
                    <div className="flex items-baseline gap-2">
                        <span className={`text-[34px] font-semibold tabular-nums ${
                            qa.score != null ? scoreClass(qa.score) : 'text-slate-300'}`}>
                            {qa.score ?? '—'}
                        </span>
                        <span className="text-[13px] text-slate-400">/ 100</span>
                    </div>
                    {qa.score == null && (
                        <p className="text-[13px] text-slate-500">
                            Оценка неполная: ИИ не вернул вердикт по части критериев.
                        </p>
                    )}
                    <ul className="space-y-2">
                        {(qa.criteria || []).map((item) => {
                            const mark = qaVerdict(item.verdict);
                            return (
                                <li key={item.idx} className="flex items-start gap-2.5 border-t border-slate-100 pt-2 text-[13.5px]">
                                    <span className={`mt-px w-4 shrink-0 text-center font-semibold ${QA_TONE[mark.tone]}`}
                                          aria-hidden="true">
                                        {mark.sign}
                                    </span>
                                    <span className="min-w-0">
                                        <span className={mark.tone === 'muted' ? 'text-slate-500' : 'text-slate-800'}>
                                            {item.name}
                                        </span>
                                        {item.critical && (
                                            <span className={`ml-2 text-[11px] font-semibold ${
                                                item.verdict === 'Incorrect' ? 'text-rose-600' : 'text-slate-400'}`}>
                                                критический
                                            </span>
                                        )}
                                        {qaShowsComment(item) ? (
                                            <span className="block break-words text-[12.5px] text-slate-500">{item.comment}</span>
                                        ) : mark.tone === 'muted' ? (
                                            <span className="block text-[12px] text-slate-400">{mark.label}</span>
                                        ) : null}
                                    </span>
                                </li>
                            );
                        })}
                    </ul>
                    {qa.overall && <p className="text-[13.5px] leading-relaxed text-slate-700">{qa.overall}</p>}
                </>
            )}
        </IosSection>
    );
};

/** «Работа в CRM» звонка учебного рабочего места — те же пункты, что видел
    стажёр в окне разбора (crmWork.js), плюс сколько заняла постобработка. */
const CRM_MARK = {
    true: { sign: '✓', tone: 'text-emerald-600' },
    false: { sign: '✕', tone: 'text-rose-600' },
    null: { sign: '•', tone: 'text-slate-400' },
};
const CrmWorkCard = ({ api, sessionId, crm: initial, afterMs }) => {
    /* Оценка CRM (02.12.2026): из 100, категорию и комментарий проверяет модель.
       Проверка не прошла — её можно повторить отсюда же. */
    const [crm, setCrm] = useState(initial);
    const [checking, setChecking] = useState(false);
    const check = crm.check || null;
    const retry = () => {
        setChecking(true);
        api(`/sessions/${sessionId}/crm/check`, { method: 'POST' })
            .then((answer) => { if (answer?.crm) setCrm(answer.crm); })
            .catch(() => {})
            .finally(() => setChecking(false));
    };
    return (
        <IosSection
            title="Работа в CRM"
            right={crm.score != null || crm.total ? (
                <span className={`text-[13px] font-semibold tabular-nums ${CRM_CLASS[crmTone(crm)]}`}>
                    {crm.score != null ? `${crm.score} из 100` : fmtCrm(crm)}
                </span>
            ) : null}
        >
            {afterMs != null && (
                <div className="text-[12.5px] text-slate-500">Постобработка — {fmtDuration(afterMs)} после разговора</div>
            )}
            {(checking || check?.status === 'pending') && (
                <div className="flex items-center gap-2 text-[13px] text-slate-500">
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-slate-400" /> ИИ проверяет категорию и комментарий…
                </div>
            )}
            {!checking && check?.status === 'error' && (
                <div className="flex flex-wrap items-center gap-3">
                    <span className="text-[13px] text-rose-600">
                        Категорию и комментарий проверить не получилось{check.error ? `: ${check.error}` : ''}.
                    </span>
                    <button className={iosBtnSecondary} onClick={retry}>
                        <RefreshCw className="h-3.5 w-3.5" /> Повторить
                    </button>
                </div>
            )}
            <ul className="space-y-2">
                {(crm.items || []).map((item, index) => {
                    const mark = CRM_MARK[String(item.ok ?? null)] || CRM_MARK.null;
                    return (
                        <li key={index} className="flex items-start gap-2.5 text-[13.5px]">
                            <span className={`mt-px w-4 shrink-0 text-center font-semibold ${mark.tone}`} aria-hidden="true">
                                {mark.sign}
                            </span>
                            <span className="min-w-0">
                                <span className="text-slate-800">{item.title}</span>
                                {item.detail && (
                                    <span className="block break-words text-[12.5px] text-slate-500">{item.detail}</span>
                                )}
                            </span>
                        </li>
                    );
                })}
            </ul>
            {check?.summary && <p className="text-[13.5px] leading-relaxed text-slate-700">{check.summary}</p>}
        </IosSection>
    );
};

/** Журнал прогонов и разбор одного разговора по звеньям. */
const LogTab = ({ api, sessions, loading, detail, onOpen, onBack, onReload }) => {
    if (detail) {
        const { session, turns, events } = detail;
        const crm = session.crm_work || null;
        // Кто проводил разговор — из строки журнала, по которой его открыли.
        const who = (sessions.find((item) => item.id === session.id) || {}).user;
        return (
            <div className="space-y-4">
                <button className={iosBtnGhost} onClick={onBack}>
                    <ChevronLeft className="h-4 w-4" /> К журналу
                </button>
                <IosSection title={session.title || 'Разговор'}>
                    {who && <div className="text-[13px] text-slate-500">{who}</div>}
                    <div className="flex flex-wrap gap-x-8 gap-y-3">
                        <Stat label="Пауза, медиана" value={fmtMs(session.pace_p50)}
                              tone={PACE_CLASS[paceTone(session.pace_p50)]} />
                        <Stat label="Худшая" value={fmtMs(session.pace_max)} />
                        <Stat label="Длительность" value={fmtDuration(session.duration_ms)} />
                        <Stat label="Реплик" value={session.turns} />
                        <Stat label="Стоимость" value={fmtCost(session.cost_usd)} />
                        {session.qa?.status === 'done' && session.qa.score != null && (
                            <Stat label="ИИ-оценка" value={`${session.qa.score}/100`} tone={scoreClass(session.qa.score)} />
                        )}
                        {session.score != null && (
                            <Stat label="Разбор" value={`${session.score}/100`} tone={scoreClass(session.score)} />
                        )}
                        {crm && (
                            <Stat label="Работа в CRM" value={crm.score != null ? `${crm.score}/100` : fmtCrm(crm)}
                                  tone={CRM_CLASS[crmTone(crm)]} />
                        )}
                    </div>
                    <div className="text-[12px] text-slate-400">
                        {session.provider} · {session.model} · озвучка {session.tts_model}
                    </div>
                </IosSection>

                <IosSection title="Реплики и замеры">
                    <div className="overflow-x-auto">
                        <table className="w-full min-w-[720px] text-[12.5px]">
                            <thead>
                                <tr className="text-left text-[10.5px] uppercase tracking-wider text-slate-400">
                                    <th className="py-2 pr-3 font-semibold">Кто</th>
                                    <th className="py-2 pr-3 font-semibold">Реплика</th>
                                    <th className="py-2 pr-3 font-semibold">Распозн.</th>
                                    <th className="py-2 pr-3 font-semibold">Модель</th>
                                    <th className="py-2 pr-3 font-semibold">Озвучка</th>
                                    <th className="py-2 font-semibold">Пауза</th>
                                </tr>
                            </thead>
                            <tbody>
                                {turns.map((turn) => (
                                    <tr key={turn.id} className="border-t border-slate-100 align-top">
                                        <td className="py-2 pr-3 text-slate-500">{roleLabel(turn.role)}</td>
                                        <td className="py-2 pr-3 text-slate-800">
                                            <div className="max-w-[280px]">
                                                {turn.text || ((turn.kind === 'wait' || turn.kind === 'silence') && (
                                                    <span className="text-slate-400">молча ждёт</span>
                                                ))}
                                            </div>
                                            {fmtLangs(turn.stt?.langs) && (
                                                <div className="text-[11px] text-slate-400">{fmtLangs(turn.stt.langs)}</div>
                                            )}
                                        </td>
                                        <td className="py-2 pr-3 tabular-nums text-slate-500">
                                            {turn.stt?.confidence != null
                                                ? `${Math.round(turn.stt.confidence * 100)}%` : '—'}
                                            {turn.stt?.endpoint_ms != null && (
                                                <div className="text-[11px] text-slate-400">
                                                    выдержка {fmtMs(turn.stt.endpoint_ms)}
                                                </div>
                                            )}
                                        </td>
                                        <td className="py-2 pr-3 tabular-nums text-slate-500">
                                            {fmtMs(turn.llm?.total_ms)}
                                            {turn.llm?.out != null && (
                                                <div className="text-[11px] text-slate-400">
                                                    {turn.llm.in ?? '—'}/{turn.llm.out} ток.
                                                </div>
                                            )}
                                        </td>
                                        <td className="py-2 pr-3 tabular-nums text-slate-500">
                                            {fmtMs(turn.tts?.ttfb_ms)}
                                            {turn.tts?.audio_ms != null && (
                                                <div className="text-[11px] text-slate-400">
                                                    {/* Не «сколько наговорил синтез», а сколько
                                                        человек УСЛЫШАЛ: это и есть цена перебиваний. */}
                                                    {turn.spoken?.ms != null
                                                        ? `прозвучало ${fmtMs(turn.spoken.ms)} из ${fmtMs(turn.tts.audio_ms)}`
                                                        : `речи ${fmtMs(turn.tts.audio_ms)}`}
                                                </div>
                                            )}
                                        </td>
                                        <td className={`py-2 tabular-nums ${PACE_CLASS[paceTone(turn.pace_ms)]}`}>
                                            {fmtMs(turn.pace_ms)}
                                            {turn.barge_in && (
                                                <div className="text-[11px] text-slate-400">перебит</div>
                                            )}
                                        </td>
                                    </tr>
                                ))}
                            </tbody>
                        </table>
                    </div>
                </IosSection>

                {!!events.length && (
                    <IosSection title="События">
                        <div className="space-y-1.5">
                            {events.map((event, index) => (
                                <div key={index} className="flex items-start gap-2 text-[12.5px]">
                                    <IosBadge tone={event.level === 'error' ? 'red'
                                        : event.level === 'warn' ? 'amber' : 'slate'}>
                                        {event.code}
                                    </IosBadge>
                                    <span className="text-slate-600">{event.message}</span>
                                </div>
                            ))}
                        </div>
                    </IosSection>
                )}

                {session.mode === 'driver' && session.qa && (
                    <QaSection key={session.id} api={api} sessionId={session.id} initial={session.qa} />
                )}

                {session.review && <ReviewCard review={session.review} cost={session.cost_breakdown} />}

                {crm && (
                    <CrmWorkCard key={session.id} api={api} sessionId={session.id} crm={crm}
                                 afterMs={afterCallMs(session.finished_at, crm.at)} />
                )}
            </div>
        );
    }

    return (
        <IosSection
            title="Прогоны"
            right={<button className={iosBtnGhost} onClick={onReload} disabled={loading}>
                <RefreshCw className={`h-3.5 w-3.5 ${loading ? 'animate-spin' : ''}`} /> Обновить
            </button>}
        >
            {loading && !sessions.length ? (
                <p className="py-6 text-center text-[13px] text-slate-400">Загружаем…</p>
            ) : !sessions.length ? (
                <p className="py-6 text-center text-[13px] text-slate-400">
                    Прогонов пока нет. Проведите разговор на вкладке «Разговор».
                </p>
            ) : (
                <div className="overflow-x-auto">
                    <table className="w-full min-w-[920px] text-[13px]">
                        <thead>
                            <tr className="text-left text-[10.5px] uppercase tracking-wider text-slate-400">
                                <th className="py-2 pr-3 font-semibold">Когда</th>
                                <th className="py-2 pr-3 font-semibold">Кто</th>
                                <th className="py-2 pr-3 font-semibold">Режим</th>
                                <th className="py-2 pr-3 font-semibold">Сценарий</th>
                                <th className="py-2 pr-3 font-semibold">Реплик</th>
                                <th className="py-2 pr-3 font-semibold">Пауза</th>
                                <th className="py-2 pr-3 font-semibold">ИИ-оценка</th>
                                <th className="py-2 pr-3 font-semibold">Разбор</th>
                                <th className="py-2 pr-3 font-semibold">CRM</th>
                                <th className="py-2 font-semibold">Цена</th>
                            </tr>
                        </thead>
                        <tbody>
                            {sessions.map((item) => (
                                <tr key={item.id}
                                    className="cursor-pointer border-t border-slate-100 transition hover:bg-slate-50"
                                    onClick={() => onOpen(item.id)}>
                                    <td className="py-2.5 pr-3 text-slate-500">
                                        {item.started_at ? new Date(item.started_at).toLocaleString('ru-RU', {
                                            day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit',
                                        }) : '—'}
                                        <div className="text-[11px] text-slate-400">{statusLabel(item.status)}</div>
                                    </td>
                                    <td className="py-2.5 pr-3 text-slate-700">{item.user || '—'}</td>
                                    <td className="py-2.5 pr-3">
                                        <IosBadge tone={item.mode === 'mentor' ? 'blue' : 'slate'}>
                                            {item.mode === 'mentor' ? 'наставник' : 'водитель'}
                                        </IosBadge>
                                    </td>
                                    <td className="py-2.5 pr-3 text-slate-800">
                                        {item.title}
                                        {item.errors > 0 && (
                                            <span className="ml-2 text-[11px] text-rose-600">ошибок: {item.errors}</span>
                                        )}
                                    </td>
                                    <td className="py-2.5 pr-3 tabular-nums text-slate-500">{item.turns}</td>
                                    <td className={`py-2.5 pr-3 tabular-nums ${PACE_CLASS[paceTone(item.pace_p50)]}`}>
                                        {fmtMs(item.pace_p50)}
                                    </td>
                                    <td className={`py-2.5 pr-3 tabular-nums font-semibold ${
                                        item.qa?.status === 'done' && item.qa.score != null
                                            ? scoreClass(item.qa.score) : 'text-slate-300'}`}>
                                        {item.qa?.status === 'done' ? (item.qa.score ?? '—')
                                            : item.qa?.status === 'pending' ? '…'
                                                : item.qa?.status === 'error' ? (
                                                    <span className="text-[11px] font-normal text-rose-600">сбой</span>
                                                ) : '—'}
                                    </td>
                                    <td className={`py-2.5 pr-3 tabular-nums font-semibold ${
                                        item.score != null ? scoreClass(item.score) : 'text-slate-300'}`}>
                                        {item.score != null ? item.score : '—'}
                                    </td>
                                    <td className={`py-2.5 pr-3 tabular-nums whitespace-nowrap ${CRM_CLASS[crmTone(item.crm)]}`}>
                                        {fmtCrm(item.crm)}
                                    </td>
                                    <td className="py-2.5 tabular-nums text-slate-500">{fmtCost(item.cost_usd)}</td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            )}
        </IosSection>
    );
};

export default TrainerView;
