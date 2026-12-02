import React, { Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

import lazyWithRetry from '../../utils/lazyWithRetry';
import callScenario from '../wiki/trainers/scenarioOperatorCall.js';
import '../wiki/trainers/trainer.css';
import { createAiCall } from './aiCall';
import { crmWorkPayload, crmWorkReport, crmWorkScore } from '../wiki/trainers/crmWork.js';
import { PROFILE_OPTIONS, TEST_SEED, newSeed, seedFor } from './driverProfile';
import { qaScaleLabel, qaShowsComment, qaVerdict, useTrainerQa } from './trainerQa';
import { VoiceLink } from './voice';

const TrainerModal = lazyWithRetry(() => import('../wiki/trainers/TrainerPlayer'));

/* Смена на линии со звонком ИИ-водителя — раздел «Тренажёр».
 *
 * Владелец, 25.11.2026: «при запуске — как среда Windows на весь экран:
 * браузер с CRM и звонилка наш iCORE Phone; с айкорфона приходит звонок, там
 * ИИ-водитель говорит свои данные — так обрабатывается звонок; перезапуском
 * выбирается тип водителя, и у каждого водителя свои придуманные данные».
 *
 * Здесь сходятся три части:
 *   — дело водителя (GET /api/trainer/cases/<ключ>): его данные в учебной CRM,
 *     у каждого сценария своё — ФИО, телефон, парк, ведомость, заказы;
 *   — рабочее место (TrainerPlayer в среде Windows): CRM, iCORE Phone, звонок;
 *   — голос (aiCall.js): ответили в iCORE Phone — заговорил ИИ-водитель.
 * «Новый звонок…» в меню «Учебная смена» — выбор водителя и новая смена с
 * его делом; после постобработки — разбор звонка от ИИ.
 */

/* Смена в среде Windows: без вступительной карточки (рабочий стол открывается
   сразу) и без экрана итога (после попытки остаётся рабочий стол — поверх
   него разбор). */
export const DESK_SCENARIO = {
    ...callScenario,
    steps: callScenario.steps
        .filter((step) => step.key !== 'intro')
        .map((step) => (step.screen === 'result' ? { ...step, screen: 'desk' } : step)),
};

const LANG = { ru: 'говорит по-русски', kk: 'говорит по-казахски' };

/* Аккаунт водителя звонка — число seed, из которого сервер собирает ФИО,
   номер, ИИН и парк (voice_trainer/driver_account.py); своё на каждый звонок
   или тестовый профиль владельца (driverProfile.js). */
export { newSeed, seedFor, TEST_SEED };
/* Дело, в котором тестовый профиль живёт в CRM, когда звонит не он: всегда
   одно и то же, чтобы его карточка не менялась от смены к смене. Физлицо со
   сменой номера и полной ведомостью — как учётка-образец владельца в рабочей
   CRM (физлицо, Jana Taxi Алматы). */
export const TEST_CASE_KEY = 'payout_angry';

/** Случайный водитель — не тот же, что звонил только что (если есть выбор). */
export const pickDriver = (scenarios, previous = null, random = Math.random) => {
    const keys = (scenarios || []).map((item) => item.key);
    const pool = keys.length > 1 ? keys.filter((key) => key !== previous) : keys;
    return pool.length ? pool[Math.floor(random() * pool.length) % pool.length] : null;
};

/** Дело водителя не пришло. Идёт смена — она остаётся, хватит уведомления поверх;
    смены нет — окно «Смена не началась» с «Повторить» (иначе экран пуст). */
export const launchFailure = (hasShift, choice, error) => {
    const text = `Не удалось открыть дело водителя: ${error?.message || error}`;
    return hasShift ? { problem: text } : { failed: { choice, text } };
};

/** «Работа в CRM» звонка — в журнал его сессии (POST /sessions/<id>/crm).
    Окно разбора стажёр закроет, а тренеру результат нужен потом. Сессии нет
    (трубку так и не сняли) или пунктов нет — сохранять не к чему: null. */
export const saveCrmWork = (api, sessionId, items, world = null) => {
    if (!sessionId || !items || !items.length) return null;
    return api(`/sessions/${sessionId}/crm`, { method: 'POST', body: JSON.stringify(crmWorkPayload(items, world)) });
};

const scoreTone = (score) => (score >= 80 ? 'is-good' : score >= 50 ? 'is-mid' : 'is-low');

/** Окно Windows 11 поверх рабочего стола (ContentDialog). */
const WinDialog = ({ title, children, footer, wide = false }) => (
    <div className="wt-winlayer__smoke">
        <div className={`wt-windlg${wide ? ' is-wide' : ''}`} role="dialog" aria-modal="true" aria-label={title}>
            <div className="wt-windlg__body">
                <h2 className="wt-windlg__title">{title}</h2>
                {children}
            </div>
            <div className="wt-windlg__foot">{footer}</div>
        </div>
    </div>
);

/** «Кто позвонит?» — выбор водителя для следующего звонка. */
const DriverPicker = ({ scenarios, onPick, onCancel, busy, profile, onProfile }) => {
    const [choice, setChoice] = useState('random');
    return (
        <WinDialog
            title="Кто позвонит?"
            footer={(
                <>
                    <button type="button" className="wt-winbtn is-accent" disabled={busy} onClick={() => onPick(choice)}>
                        {busy ? 'Соединяем…' : 'Начать смену'}
                    </button>
                    {onCancel ? <button type="button" className="wt-winbtn" onClick={onCancel}>Отмена</button> : null}
                </>
            )}
        >
            <p className="wt-windlg__text">
                Выберите водителя — у каждого свой характер и свои данные в CRM. Звонок придёт в iCORE Phone
                через несколько секунд после начала смены.
            </p>
            <div className="wt-windlg__seg" role="radiogroup" aria-label="Аккаунт водителя">
                <span className="wt-windlg__seg-title">Аккаунт водителя</span>
                <span className="wt-windlg__seg-row">
                    {PROFILE_OPTIONS.map((item) => (
                        <button key={item.value} type="button" role="radio" aria-checked={profile === item.value}
                            className={profile === item.value ? 'is-on' : ''} onClick={() => onProfile(item.value)}>
                            {item.label}
                        </button>
                    ))}
                </span>
                <small>{(PROFILE_OPTIONS.find((item) => item.value === profile) || PROFILE_OPTIONS[0]).note}</small>
            </div>
            <div className="wt-windlg__options" role="radiogroup" aria-label="Водитель">
                {[{ key: 'random', title: 'Случайный водитель', note: 'как на линии: не знаешь, кто позвонит' },
                    ...scenarios.map((item) => ({
                        key: item.key,
                        title: item.title,
                        note: `сложность ${item.difficulty}/10 · ${LANG[item.lang] || item.lang}`,
                    }))].map((item) => (
                    <button key={item.key} type="button" role="radio" aria-checked={choice === item.key}
                        className={`wt-winradio${choice === item.key ? ' is-on' : ''}`}
                        onClick={() => setChoice(item.key)}>
                        <i aria-hidden="true" />
                        <span>
                            <b>{item.title}</b>
                            <small>{item.note}</small>
                        </span>
                    </button>
                ))}
            </div>
        </WinDialog>
    );
};

/** «Работа в CRM» — что сделано в учебной CRM за звонок (crmWork.js). Во вкладке
    окна разбора заголовок не нужен: его уже назвала вкладка.

    view — ответ сервера (voice_trainer/crm_check.view): оценка из 100 и пункты
    с вердиктами модели по категории, комментарию и запросу в Яндекс. Пока его
    нет (сервер проверяет), видны пункты браузера и строка «проверяем». */
const CrmWork = ({ items, titled = true, view = null, checking = false, onRetry = null }) => {
    const shown = view?.items?.length ? view.items : items;
    if (!shown || !shown.length) return null;
    const score = crmWorkScore(shown);
    const check = view?.check || null;
    return (
        <div className="wt-windlg__crm">
            {titled ? <b>Работа в CRM {score.total ? <span>{score.done} из {score.total}</span> : null}</b> : null}
            {view?.score != null ? (
                <div className="wt-windlg__score">
                    <b className={scoreTone(view.score)}>{view.score}</b>
                    <span>из 100 · насколько верно оформлено в CRM</span>
                </div>
            ) : null}
            {checking || check?.status === 'pending' ? (
                <p className="wt-windlg__text wt-windlg__wait">
                    <span className="wt-windlg__spinner" aria-hidden="true" />
                    ИИ проверяет категорию и комментарий обращения…
                </p>
            ) : null}
            {check?.status === 'error' ? (
                <div className="wt-windlg__qa-error">
                    <p className="wt-windlg__text">Категорию и комментарий проверить не получилось{check.error ? `: ${check.error}` : ''}.</p>
                    {onRetry ? <button type="button" className="wt-winbtn" onClick={onRetry}>Повторить</button> : null}
                </div>
            ) : null}
            {shown.map((item, index) => (
                <div key={index} className={`wt-windlg__check ${item.ok === true ? 'is-ok' : item.ok === false ? 'is-bad' : 'is-info'}`}>
                    <i aria-hidden="true">{item.ok === true ? '✓' : item.ok === false ? '✕' : '•'}</i>
                    <span>
                        <b>{item.title}</b>
                        {item.detail ? <small>{item.detail}</small> : null}
                    </span>
                </div>
            ))}
            {check?.summary ? <p className="wt-windlg__text">{check.summary}</p> : null}
        </div>
    );
};

/** ИИ-оценка звонка по шкале отдела — та, что поставила бы «ИИ-оценка» на линии.
    Считается в фоне: пока её нет, окно говорит, что она в работе. */
export const QaPanel = ({ qa, onRetry }) => {
    if (qa.status === 'pending') {
        return (
            <p className="wt-windlg__text wt-windlg__wait">
                <span className="wt-windlg__spinner" aria-hidden="true" />
                ИИ оценивает звонок по шкале отдела — обычно до двух минут. Окно можно закрыть:
                оценка останется в «Журнале» тренажёра.
            </p>
        );
    }
    if (qa.status === 'error') {
        return (
            <div className="wt-windlg__qa-error">
                <p className="wt-windlg__text">Оценка не получилась{qa.error ? `: ${qa.error}` : ''}.</p>
                <button type="button" className="wt-winbtn" onClick={onRetry}>Повторить</button>
            </div>
        );
    }
    return (
        <>
            <div className="wt-windlg__score">
                <b className={qa.score == null ? '' : scoreTone(qa.score)}>{qa.score ?? '—'}</b>
                <span>из 100 · {qaScaleLabel(qa)}</span>
            </div>
            {qa.score == null ? (
                <p className="wt-windlg__text">Оценка неполная: ИИ не вернул вердикт по части критериев.</p>
            ) : null}
            <div className="wt-windlg__criteria">
                {(qa.criteria || []).map((item) => {
                    const mark = qaVerdict(item.verdict);
                    return (
                        <div key={item.idx} className={`wt-windlg__check is-${mark.tone}`}>
                            <i aria-hidden="true">{mark.sign}</i>
                            <span>
                                <b>
                                    {item.name}
                                    {item.critical ? (
                                        <em className={`wt-windlg__crit${item.verdict === 'Incorrect' ? ' is-hit' : ''}`}>
                                            критический
                                        </em>
                                    ) : null}
                                </b>
                                {qaShowsComment(item) ? <small>{item.comment}</small>
                                    : mark.tone === 'muted' ? <small>{mark.label}</small> : null}
                            </span>
                        </div>
                    );
                })}
            </div>
            {qa.overall ? <p className="wt-windlg__text">{qa.overall}</p> : null}
        </>
    );
};

/** Подпись вкладки: число рядом с названием — сразу видно, куда смотреть. */
const tabNote = (key, { qa, review, crmScore, crmView, crmChecking }) => {
    if (key === 'qa') return qa?.status === 'done' ? (qa.score ?? '—') : qa?.status === 'pending' ? '…' : '';
    if (key === 'review') return review ? review.score : '';
    if (crmView?.score != null) return crmView.score;
    if (crmChecking || crmView?.check?.status === 'pending') return '…';
    return crmScore ? `${crmScore.done}/${crmScore.total}` : '';
};

/** «Разбор звонка»: ИИ-оценка по шкале отдела, разбор по сценарию и работа в CRM —
    вкладками, чтобы окно не вырастало в простыню. */
const ReviewDialog = ({
    api, title, result, crm = null, crmView = null, crmChecking = false, onCrmRetry = null, onNext, onExit,
}) => {
    const review = result?.review;
    const { qa, retry } = useTrainerQa(api, result?.session_id || null, result?.qa || null);
    const crmScore = crm && crm.length ? crmWorkScore(crm) : null;
    const tabs = [
        qa ? { key: 'qa', label: 'ИИ-оценка' } : null,
        { key: 'review', label: 'Разбор' },
        crmScore?.total ? { key: 'crm', label: 'Работа в CRM' } : null,
    ].filter(Boolean);
    const [picked, setPicked] = useState('qa');
    const tab = tabs.some((item) => item.key === picked) ? picked : tabs[0].key;
    return (
        <WinDialog
            title="Разбор звонка"
            wide
            footer={(
                <>
                    <button type="button" className="wt-winbtn is-accent" onClick={onNext}>Следующий звонок…</button>
                    <button type="button" className="wt-winbtn" onClick={onExit}>Выйти из тренажёра</button>
                </>
            )}
        >
            <p className="wt-windlg__text">{title}</p>
            {tabs.length > 1 ? (
                <div className="wt-windlg__seg-row wt-windlg__tabs" role="tablist" aria-label="Разбор звонка">
                    {tabs.map((item) => {
                        const note = tabNote(item.key, { qa, review, crmScore, crmView, crmChecking });
                        return (
                            <button key={item.key} type="button" role="tab" aria-selected={tab === item.key}
                                className={tab === item.key ? 'is-on' : ''} onClick={() => setPicked(item.key)}>
                                {item.label}{note !== '' ? <span>{note}</span> : null}
                            </button>
                        );
                    })}
                </div>
            ) : null}
            {tab === 'qa' && qa ? <QaPanel qa={qa} onRetry={retry} /> : null}
            {tab === 'review' ? (review ? (
                <>
                    <div className="wt-windlg__score">
                        <b className={scoreTone(review.score)}>{review.score}</b><span>из 100 · по сценарию звонка</span>
                    </div>
                    <div className="wt-windlg__criteria">
                        {(review.criteria || []).map((item, index) => (
                            <div key={index} className="wt-windlg__criterion">
                                <span>
                                    <b>{item.name}</b>
                                    <small>{item.comment}</small>
                                </span>
                                <em>{item.points}/{item.max}</em>
                            </div>
                        ))}
                    </div>
                    {(review.critical || []).length ? (
                        <div className="wt-windlg__critical">
                            <b>Критические ошибки</b>
                            {review.critical.map((item, index) => <span key={index}>{item}</span>)}
                        </div>
                    ) : null}
                    {review.recommendation ? <p className="wt-windlg__text">{review.recommendation}</p> : null}
                </>
            ) : (
                <p className="wt-windlg__text">
                    Разбора нет{result?.review_error ? `: ${result.review_error}` : ''}.
                </p>
            )) : null}
            {tab === 'crm' ? (
                <CrmWork items={crm} titled={false} view={crmView} checking={crmChecking} onRetry={onCrmRetry} />
            ) : null}
            {/* Работа в CRM без оценённых пунктов (только сведения) вкладки не
                получает — но и пропасть не должна. */}
            {!crmScore?.total && tab === 'review' ? <CrmWork items={crm} /> : null}
        </WinDialog>
    );
};

const enterFullscreen = () => {
    try {
        const node = document.documentElement;
        if (!document.fullscreenElement && node.requestFullscreen) node.requestFullscreen().catch(() => {});
    } catch { /* браузер не дал — остаёмся в окне */ }
};
const leaveFullscreen = () => {
    try {
        if (document.fullscreenElement && document.exitFullscreen) document.exitFullscreen().catch(() => {});
    } catch { /* уже не полноэкранный */ }
};

/**
 * api        — (path, init) => Promise<json> раздела «Тренажёр»;
 * apiBaseUrl, headers — для голоса (VoiceLink);
 * scenarios  — водители (GET /scenarios);
 * initialKey — с кем начать ('random' — случайный);
 * initialProfile — аккаунт водителя: 'random' (свой у звонка) или 'test'
 *              (тестовый профиль владельца);
 * operator   — ФИО стажёра: под ним он «работает» в учебной CRM;
 * makeLink   — подмена VoiceLink (стенд и тесты);
 * onExit     — выход из тренажёра.
 */
export default function VoiceDesk({
    api, apiBaseUrl, headers, scenarios, initialKey = 'random', initialProfile = 'random', operator = null,
    makeLink = null, onExit,
}) {
    const [shift, setShift] = useState(null);       // { key, title, caseData, call, nonce }
    const [profile, setProfile] = useState(initialProfile === 'test' ? 'test' : 'random');
    /* Тестовый профиль — в CRM всегда (его ищут по номеру и когда звонит
       другой водитель). Дело приходит раз за смену. */
    const testCaseRef = useRef(null);
    const [picking, setPicking] = useState(false);
    const [review, setReview] = useState(null);     // { title, result }
    const [problem, setProblem] = useState('');
    // Смена не открылась вовсе (дело водителя не пришло): окно с «Повторить» —
    // иначе экран пуст, а повторное «Начать смену» в разделе ничего не меняет.
    const [failed, setFailed] = useState(null);     // { choice, text }
    // «Работа в CRM» после «Завершить постобработку» — по миру попытки.
    // { nonce, items, session, view, checking }: view — оценка CRM от сервера
    // (из 100, с проверкой категории и комментария моделью), checking — ждём её.
    const [crmWork, setCrmWork] = useState(null);
    const [busy, setBusy] = useState(false);
    const shiftRef = useRef(null);
    shiftRef.current = shift;

    const launch = useCallback(async (choice, profileNow = profile) => {
        const key = choice === 'random' ? pickDriver(scenarios, shiftRef.current?.key) : choice;
        if (!key) { setProblem('Нет ни одного сценария водителя.'); return; }
        setBusy(true);
        try {
            const seed = seedFor(profileNow);
            const caseData = await api(`/cases/${key}?seed=${seed}`);
            /* Тестовый профиль в CRM — когда звонит не он. Не пришёл — смена
               идёт и без него. */
            let extraCases = [];
            if (seed !== TEST_SEED) {
                if (!testCaseRef.current) {
                    testCaseRef.current = await api(`/cases/${TEST_CASE_KEY}?seed=${TEST_SEED}`).catch(() => null);
                }
                if (testCaseRef.current) extraCases = [testCaseRef.current];
            }
            const title = (scenarios.find((item) => item.key === key) || {}).title || key;
            const call = createAiCall({
                api,
                makeLink: makeLink || ((onEvent) => new VoiceLink({ apiBaseUrl, headers, mode: 'driver', onEvent })),
                scenarioKey: key,
                seed,
                client: {
                    ua: typeof navigator !== 'undefined' ? navigator.userAgent : '',
                    screen: typeof window !== 'undefined' ? `${window.screen?.width}x${window.screen?.height}` : '',
                    place: 'windows-desk',
                },
                onProblem: (text) => setProblem(text),
                onReview: (result) => setReview({ title, result }),
            });
            shiftRef.current?.call.dispose();
            setShift({ key, title, caseData, call, seed, extraCases, nonce: Date.now() });
            setReview(null);
            setPicking(false);
            setFailed(null);
        } catch (error) {
            const outcome = launchFailure(Boolean(shiftRef.current), choice, error);
            if (outcome.problem) setProblem(outcome.problem);
            else setFailed(outcome.failed);
        } finally {
            setBusy(false);
        }
    }, [api, apiBaseUrl, headers, makeLink, scenarios, profile]);

    // Первый звонок — сразу, с водителем, выбранным в разделе.
    useEffect(() => { launch(initialKey); }, []); // eslint-disable-line react-hooks/exhaustive-deps

    // Ушли из тренажёра — микрофон, сессия и полный экран не висят.
    useEffect(() => () => { shiftRef.current?.call.dispose(); leaveFullscreen(); }, []);

    useEffect(() => {
        if (!problem) return undefined;
        const id = setTimeout(() => setProblem(''), 9000);
        return () => clearTimeout(id);
    }, [problem]);

    const exit = useCallback(() => {
        shiftRef.current?.call.dispose();
        leaveFullscreen();
        onExit?.();
    }, [onExit]);

    const menu = [
        { label: 'Новый звонок…', hint: 'выбрать водителя', onClick: () => setPicking(true) },
        { label: 'Выйти из тренажёра', danger: true, onClick: exit },
    ];

    const layer = picking || review || problem || failed || (!shift && busy);
    return (
        <>
            {shift ? (
                <Suspense fallback={null}>
                    <TrainerModal
                        key={shift.nonce}
                        scenario={DESK_SCENARIO}
                        caseData={shift.caseData}
                        voice={shift.call}
                        onCall={shift.call.onCall}
                        environment="windows"
                        desktopMenu={menu}
                        operator={operator}
                        extraCases={shift.extraCases}
                        onFinished={(world) => {
                            const items = world ? crmWorkReport(world) : [];
                            const { nonce } = shift;
                            const session = shift.call.state.session;
                            const saving = saveCrmWork(api, session, items, world);
                            setCrmWork({ nonce, items, session, view: null, checking: Boolean(saving) });
                            if (saving) {
                                const settle = (patch) => setCrmWork((prev) => (
                                    prev && prev.nonce === nonce ? { ...prev, ...patch, checking: false } : prev));
                                saving
                                    .then((answer) => settle({ view: answer?.crm || null }))
                                    .catch((error) => {
                                        settle({});
                                        setProblem(`«Работа в CRM» не сохранилась в журнал: ${error.message}`);
                                    });
                            }
                        }}
                        onClose={exit}
                    />
                </Suspense>
            ) : null}
            {layer && typeof document !== 'undefined' ? createPortal(
                <div className="wt-winlayer">
                    {!shift && busy ? <div className="wt-winlayer__smoke"><span className="wt-winlayer__wait">Готовим рабочее место…</span></div> : null}
                    {failed && !shift && !busy ? (
                        <WinDialog
                            title="Смена не началась"
                            footer={(
                                <>
                                    <button type="button" className="wt-winbtn is-accent"
                                        onClick={() => launch(failed.choice)}>Повторить</button>
                                    <button type="button" className="wt-winbtn" onClick={exit}>Выйти из тренажёра</button>
                                </>
                            )}
                        >
                            <p className="wt-windlg__text">{failed.text}</p>
                        </WinDialog>
                    ) : picking ? (
                        <DriverPicker scenarios={scenarios} busy={busy} onPick={(choice) => launch(choice, profile)}
                            profile={profile} onProfile={setProfile} onCancel={() => setPicking(false)} />
                    ) : review ? (
                        <ReviewDialog api={api} title={review.title} result={review.result}
                            crm={crmWork && shift && crmWork.nonce === shift.nonce ? crmWork.items : null}
                            crmView={crmWork && shift && crmWork.nonce === shift.nonce ? crmWork.view : null}
                            crmChecking={Boolean(crmWork && shift && crmWork.nonce === shift.nonce && crmWork.checking)}
                            onCrmRetry={crmWork?.session ? () => {
                                const { nonce, session } = crmWork;
                                setCrmWork((prev) => (prev && prev.nonce === nonce ? { ...prev, checking: true } : prev));
                                api(`/sessions/${session}/crm/check`, { method: 'POST' })
                                    .then((answer) => setCrmWork((prev) => (prev && prev.nonce === nonce
                                        ? { ...prev, view: answer?.crm || prev.view, checking: false } : prev)))
                                    .catch(() => setCrmWork((prev) => (prev && prev.nonce === nonce
                                        ? { ...prev, checking: false } : prev)));
                            } : null}
                            onNext={() => { setReview(null); setPicking(true); }} onExit={exit} />
                    ) : null}
                    {problem ? (
                        <div className="wt-winlayer__toast" role="alert">
                            <b>Голосовой тренажёр</b>
                            <span>{problem}</span>
                        </div>
                    ) : null}
                </div>,
                document.body,
            ) : null}
        </>
    );
}

export { enterFullscreen };
