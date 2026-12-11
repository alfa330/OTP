/* Анкета кандидата по QR (задача IC-373): icorehub.kz/job — QR в финале рекламного ролика вакансии оператора
 * контакт-центра. Без входа в портал: ответы уходят POST /api/hiring/apply и становятся карточкой в общем пуле «Воронки
 * найма» с источником «QR-анкета» (hiring/apply.py — там же вся защита от спама).
 *
 * Вид — по брендбуку iGroup, «по шагам» (владелец 11.12.2026 выбрал его из трёх вариантов): вопрос на экран, как в
 * приложениях iOS; сверху «Назад» и прогресс фирменными кругами (пройденные — синие, текущий — оранжевый), вопрос —
 * Bounded, ответы — крупные карточки. Первый экран открывает синяя обложка по гайду; ответ на вопрос с выбором переводит
 * на следующий шаг сам. Время смен — флажками, у каждой примерное время (владелец 11.12.2026). Логика формы и отправка —
 * useJobForm.js. */
import React, { useEffect, useState } from 'react';
import { ChevronLeft, Loader2 } from 'lucide-react';
import logoOnBlue from './assets/igroup-logo-on-blue.webp';
import { LANGUAGES, SHIFTS, ageValue, formatPhone, phoneDigits, toggleShift, HONEYPOT_FIELD } from './jobForm';
import { useJobForm } from './useJobForm';
import {
    AutoHeight, BRAND, BrandDot, DoneMark, Honeypot, Morph, PatternGrid, Switch, TextLang, Tick, reducedMotion, usePageColors,
} from './ui';
import { LANG_LABELS, LANGS, TEXTS, errorText } from './i18n';
import { useLang } from './useLang';

// Поля шагов; заголовки и подсказки — на выбранном языке (i18n.TEXTS[lang].steps).
const STEPS = [
    { fields: ['age'] },
    { fields: ['languages'] },
    { fields: ['shifts'] },
    { fields: ['name', 'phone', 'consent'] },
];
const STEP_OF = { age: 0, languages: 1, shifts: 2, name: 3, phone: 3, consent: 3 };
const ROW = 'relative flex min-h-[56px] items-center gap-3 px-4 text-[17px]';
const FIELD = 'min-w-0 flex-1 bg-transparent py-3 text-[17px] text-[#1C1C1E] placeholder-[#B9BCC6] outline-none';
const CARD = 'overflow-hidden rounded-[20px] bg-white shadow-[0_1px_2px_rgba(12,59,163,0.06)] ring-1';
const Hairline = ({ inset = 16 }) => (
    <span aria-hidden="true" className="pointer-events-none absolute bottom-0 right-0 h-px bg-[#0C3BA3]/[0.08]" style={{ left: inset }} />
);

// Флажок (владелец 11.12.2026: время смен — «в виде чекбоксов»): квадрат со скруглением; отмечен — фирменный синий.
function Checkbox({ checked }) {
    return (
        <span aria-hidden="true" className={`grid h-6 w-6 shrink-0 place-items-center rounded-[7px] transition-[background-color,box-shadow] duration-200 ${checked ? 'job-pop' : ''}`}
              style={{ backgroundColor: checked ? BRAND.blue : '#fff', boxShadow: checked ? 'none' : `inset 0 0 0 2px ${BRAND.blue200}` }}>
            {checked && <Tick size={18} />}
        </span>
    );
}

function Progress({ step, label }) {
    return (
        <ol aria-label={label} className="flex items-center gap-2">
            {STEPS.map((item, index) => (
                <li key={item.fields[0]} aria-hidden="true" className="rounded-full transition-all duration-200"
                    style={{
                        width: index === step ? 14 : 10, height: index === step ? 14 : 10,
                        backgroundColor: index < step ? BRAND.blue : index === step ? BRAND.orange : 'transparent',
                        boxShadow: index > step ? `inset 0 0 0 1.5px ${BRAND.blue200}` : 'none',
                    }} />
            ))}
        </ol>
    );
}

// Язык анкеты «Рус | Қаз» (владелец 11.12.2026) — сегменты iOS: белая плашка переезжает под выбранный.
function LangSwitch({ lang, onChange, label }) {
    return (
        <div role="radiogroup" aria-label={label} className="relative flex h-8 w-[96px] shrink-0 rounded-full p-[3px]"
             style={{ backgroundColor: 'rgba(12,59,163,0.07)' }}>
            <span aria-hidden="true"
                  className="absolute bottom-[3px] left-[3px] top-[3px] w-[45px] rounded-full bg-white shadow-[0_1px_3px_rgba(12,59,163,0.18)] transition-transform duration-300 ease-[cubic-bezier(0.22,1,0.36,1)]"
                  style={{ transform: `translateX(${lang === 'kk' ? 45 : 0}px)` }} />
            {LANGS.map((code) => (
                <button key={code} type="button" role="radio" aria-checked={lang === code} onClick={() => onChange(code)}
                        className="relative z-10 flex-1 rounded-full text-[13px] font-semibold transition-colors duration-200"
                        style={{ color: lang === code ? BRAND.blue : '#8E8E93' }}>
                    {LANG_LABELS[code]}
                </button>
            ))}
        </div>
    );
}

function BlueCard({ children, tall = false, animated = false }) {
    // Обложка по гайду: синее поле, белый знак, круги паттерна в углу.
    return (
        <header className={`relative overflow-hidden rounded-[28px] px-5 pb-6 pt-5 text-white ${tall ? 'min-h-[360px]' : ''}`}
                style={{ backgroundColor: BRAND.blue }}>
            <PatternGrid rows={3} cols={3} animated={animated}
                         className="pointer-events-none absolute -right-11 -top-[102px] h-[204px] w-[204px]" />
            <img src={logoOnBlue} alt="iGroup" width="105" height="24" className="relative h-6 w-auto" />
            {children}
        </header>
    );
}

function Problems({ problems }) {
    return problems.map((problem) => (
        <p key={problem.id} id={problem.id} className="px-4 pt-2 text-[13px] leading-snug" style={{ color: BRAND.error }}><Morph text={problem.text} /></p>
    ));
}

// Переходы между шагами (владелец 11.12.2026: «переходы сделай более плавными и анимациями, а не такими резкими»): старый
// шаг уходит в сторону и гаснет (OUT_MS), новый въезжает с другой стороны, ответы — один за другим (job.css).
const OUT_MS = 200;

export default function JobPage() {
    const [step, setStep] = useState(0);         // куда идём: прогресс, «Назад», проверка
    const [shown, setShown] = useState(0);       // что на экране — меняется, когда старый шаг ушёл
    const [leaving, setLeaving] = useState(false);
    const [direction, setDirection] = useState(0);   // 1 — вперёд, -1 — назад, 0 — первое появление
    const [pending, setPending] = useState(null);
    const [lang, setLang] = useLang();
    const t = TEXTS[lang];
    // Смена языка — со световой волной по экрану; тексты меняются под ней (ui.Morph).
    const [sweep, setSweep] = useState(0);
    const changeLang = (next) => {
        if (next === lang) return;
        if (!reducedMotion()) setSweep((value) => value + 1);
        setLang(next);
    };
    const magic = sweep > 0 && <div key={sweep} aria-hidden="true" className="job-magic-sweep" />;
    const f = useJobForm({ reveal: (field) => { setStep(STEP_OF[field] ?? 0); setPending(field); } });
    const { form, errors } = f;
    usePageColors(BRAND.page);

    useEffect(() => {
        if (step === shown) return undefined;
        setDirection(step > shown ? 1 : -1);
        if (reducedMotion()) {
            setShown(step);
            return undefined;
        }
        setLeaving(true);
        const timer = window.setTimeout(() => {
            setShown(step);
            setLeaving(false);
        }, OUT_MS);
        return () => window.clearTimeout(timer);
    }, [step]); // eslint-disable-line react-hooks/exhaustive-deps

    // Ошибка из прошлого шага (её вернул сервер) — шаг уже переключён, фокус — когда он на экране.
    useEffect(() => {
        if (!pending || shown !== step || leaving) return;
        f.focusField(pending);
        setPending(null);
    }, [pending, shown, step, leaving]); // eslint-disable-line react-hooks/exhaustive-deps

    useEffect(() => { window.scrollTo({ top: 0 }); }, [shown]);

    const settled = step === shown && !leaving;
    const next = () => { if (settled && f.checkFields(STEPS[step].fields)) setStep(step + 1); };
    const labelTone = (field) => ({ color: errors[field] ? BRAND.error : BRAND.ink });
    const current = t.steps[shown];
    // Ошибки приходят по-русски (проверка страницы и сервер) — показываем на выбранном языке.
    const problems = (...fields) => f.problemsOf(...fields).map((item) => ({ ...item, text: errorText(lang, item.text) }));
    const centered = shown > 0;      // первый экран — обложка сверху; остальные — по центру (владелец 11.12.2026)
    const motion = leaving ? (direction > 0 ? 'job-out-fwd' : 'job-out-back')
        : direction > 0 ? 'job-in-fwd' : direction < 0 ? 'job-in-back' : 'job-in-up';

    if (f.closed || f.done) {
        // По центру экрана; карточка въезжает, круги паттерна появляются волной, галочка прорисовывается, текст — следом
        // (владелец 11.12.2026: «сделать какую анимацию, анимацию для галочки нужно добавить»).
        return (
            <TextLang.Provider value={lang}>
            <Shell>
                {magic}
                <div className="flex h-11 items-center justify-end"><LangSwitch lang={lang} onChange={changeLang} label={t.switchLabel} /></div>
                <div className="flex flex-1 flex-col justify-center pb-[8dvh] pt-4">
                    <AutoHeight className="job-card-in rounded-[28px]" style={{ backgroundColor: BRAND.blue }}>
                        <BlueCard tall animated={f.done}>
                            {f.done && <div className="relative mt-14"><DoneMark /></div>}
                            <h1 className={`job-display job-rise-1 relative text-[30px] leading-[1.1] ${f.done ? 'mt-6' : 'mt-[96px]'}`}>
                                <Morph text={f.done ? `${t.thanks}${f.name ? `, ${f.name}` : ''}` : t.closedTitle} />
                                <span style={{ color: BRAND.orange }}>{f.done ? '!' : '.'}</span>
                            </h1>
                            <p className="job-rise-2 relative mt-3 text-[17px] leading-relaxed text-white/85">
                                <Morph text={f.done ? t.done(f.already) : t.closedText} />
                            </p>
                        </BlueCard>
                    </AutoHeight>
                </div>
            </Shell>
            </TextLang.Provider>
        );
    }

    return (
        <TextLang.Provider value={lang}>
        <Shell>
            {magic}
            <nav className="flex h-11 items-center">
                <div className="w-24">
                    {step > 0 && (
                        <button type="button" onClick={() => setStep(Math.max(0, step - 1))}
                                className="-ml-1.5 flex items-center text-[17px] transition active:opacity-50" style={{ color: BRAND.blue }}>
                            <ChevronLeft size={24} strokeWidth={2.4} aria-hidden="true" /> <Morph text={t.back} />
                        </button>
                    )}
                </div>
                <div className="flex flex-1 justify-center"><Progress step={step} label={t.progress(step + 1, STEPS.length)} /></div>
                <div className="flex w-24 justify-end"><LangSwitch lang={lang} onChange={changeLang} label={t.switchLabel} /></div>
            </nav>

            <div key={shown} className={`${motion} flex flex-1 flex-col ${centered ? 'justify-center pb-[8dvh] pt-4' : ''}`}>
            {shown === 0 && (
                <AutoHeight className="mt-2 rounded-[28px]" style={{ backgroundColor: BRAND.blue }}>
                    <BlueCard>
                        <h1 className="job-display relative mt-[72px] text-[28px] leading-[1.1]">
                            <Morph text={t.coverTitle[0]} /><br /><Morph text={t.coverTitle[1]} /><span style={{ color: BRAND.orange }}>.</span>
                        </h1>
                        <p className="relative mt-2 text-[15px] font-semibold" style={{ color: BRAND.orange }}><Morph text={t.coverLead} /></p>
                        <ul className="relative mt-4 flex flex-wrap gap-2">
                            {t.pills.map((text, index) => (
                                <li key={index}
                                    className={`rounded-full px-3 py-[5px] text-[13px] font-semibold leading-5 ${index === 0 ? 'text-white'
                                        : index === 1 ? 'ring-1 ring-inset ring-[#FF8C19]' : 'text-white ring-1 ring-inset ring-white/55'}`}
                                    style={index === 0 ? { backgroundColor: BRAND.orange } : index === 1 ? { color: BRAND.orange } : undefined}>
                                    <Morph text={text} />
                                </li>
                            ))}
                        </ul>
                    </BlueCard>
                </AutoHeight>
            )}

            <form noValidate className={centered ? '' : 'pt-7'}
                  onSubmit={(event) => {
                      event.preventDefault();
                      if (!settled) return;
                      if (step < STEPS.length - 1) next(); else f.submit();
                  }}>
                <AutoHeight>
                    <h2 id={`step-${shown}-title`} className="job-display text-[26px] leading-[1.15]" style={{ color: BRAND.blue }}><Morph text={current.title} /></h2>
                    {current.hint && <p className="mt-2 text-[15px] leading-snug text-[#8E8E93]"><Morph text={current.hint} /></p>}
                </AutoHeight>

                <div className="mt-5">
                    {shown === 0 && (
                        <section ref={f.anchor('age')}>
                            <label htmlFor="age" className={`${CARD} flex items-baseline justify-center gap-2 py-5 ${errors.age ? 'ring-[#FF3B30]/50' : 'ring-[#0C3BA3]/[0.08]'}`}>
                                <input id="age" ref={f.input('age')} inputMode="numeric" autoComplete="off" enterKeyHint="next"
                                       aria-label={t.ageLabel} placeholder="19" value={form.age}
                                       onChange={(event) => f.update({ age: ageValue(event.target.value) })}
                                       aria-invalid={Boolean(errors.age)} aria-describedby={f.describedBy('age')}
                                       className="job-display w-[88px] bg-transparent text-center text-[48px] leading-none outline-none placeholder-[#D9DDE8]"
                                       style={{ color: BRAND.blue }} />
                                <Morph className="text-[20px] font-semibold text-[#8E8E93]" text={t.ageUnit} />
                            </label>
                            <Problems problems={problems('age')} />
                        </section>
                    )}

                    {shown === 1 && (
                        <section ref={f.anchor('languages')}>
                            <div role="radiogroup" aria-labelledby="step-1-title" aria-describedby={f.describedBy('languages')} className="job-stagger space-y-2.5">
                                {LANGUAGES.map((item, index) => {
                                    const on = form.languages === item.code;
                                    return (
                                        <button key={item.code} type="button" role="radio" aria-checked={on}
                                                ref={index === 0 ? f.input('languages') : undefined}
                                                onClick={() => {
                                                    f.update({ languages: item.code });
                                                    // Отметка успевает «щёлкнуть», потом шаг уходит сам.
                                                    window.setTimeout(() => setStep((value) => (value === 1 ? 2 : value)), 320);
                                                }}
                                                className={`${CARD} flex min-h-[60px] w-full items-center justify-between px-4 text-left text-[17px] transition active:scale-[0.99] ${on ? 'ring-2 ring-[#0C3BA3]' : 'ring-[#0C3BA3]/[0.08]'}`}
                                                style={{ color: on ? BRAND.blue : BRAND.ink, backgroundColor: on ? BRAND.blue50 : '#fff' }}>
                                            <Morph className={on ? 'font-semibold' : ''} text={t.languages[item.code]} />
                                            <BrandDot selected={on} />
                                        </button>
                                    );
                                })}
                            </div>
                            <Problems problems={problems('languages')} />
                        </section>
                    )}

                    {shown === 2 && (
                        <section ref={f.anchor('shifts')}>
                            {/* Флажки списком: у каждой смены — примерное время, точное рекрутер скажет на звонке. */}
                            <div role="group" aria-labelledby="step-2-title" aria-describedby={f.describedBy('shifts')}
                                 className={`${CARD} job-stagger ${errors.shifts ? 'ring-[#FF3B30]/50' : 'ring-[#0C3BA3]/[0.08]'}`}>
                                {SHIFTS.map((item, index) => {
                                    const on = form.shifts.includes(item.code);
                                    return (
                                        <button key={item.code} type="button" role="checkbox" aria-checked={on}
                                                ref={index === 0 ? f.input('shifts') : undefined}
                                                onClick={() => f.update({ shifts: toggleShift(form.shifts, item.code) })}
                                                className="relative flex min-h-[66px] w-full items-center gap-3.5 px-4 py-2.5 text-left transition-colors active:bg-[#0C3BA3]/[0.05] focus-visible:bg-[#0C3BA3]/[0.04] focus-visible:outline-none"
                                                style={{ backgroundColor: on ? BRAND.blue50 : undefined }}>
                                            <Checkbox checked={on} />
                                            <span className="min-w-0 flex-1">
                                                <Morph className="block text-[17px] leading-snug" text={t.shifts[item.code].label}
                                                       style={{ color: on ? BRAND.blue : BRAND.ink, fontWeight: on ? 600 : 400 }} />
                                                <Morph className="mt-0.5 block text-[14px] tabular-nums leading-snug text-[#8E8E93]" text={t.shifts[item.code].time} />
                                            </span>
                                            {index < SHIFTS.length - 1 && <Hairline inset={54} />}
                                        </button>
                                    );
                                })}
                            </div>
                            <Problems problems={problems('shifts')} />
                        </section>
                    )}

                    {shown === 3 && (
                        <div className="job-stagger space-y-5">
                            <section ref={f.anchorMany(['name', 'phone'])}>
                                <div className={`${CARD} ${errors.name || errors.phone ? 'ring-[#FF3B30]/50' : 'ring-[#0C3BA3]/[0.08]'}`}>
                                    <div className={ROW}>
                                        <label htmlFor="name" className="w-[92px] shrink-0" style={labelTone('name')}><Morph text={t.nameLabel} /></label>
                                        <input id="name" ref={f.input('name')} className={FIELD} value={form.name} placeholder={t.namePlaceholder}
                                               onChange={(event) => f.update({ name: event.target.value.slice(0, 80) })}
                                               autoComplete="given-name" autoCapitalize="words" enterKeyHint="next"
                                               aria-invalid={Boolean(errors.name)} aria-describedby={f.describedBy('name')} />
                                        <Hairline />
                                    </div>
                                    <div className={ROW}>
                                        <label htmlFor="phone" className="w-[92px] shrink-0" style={labelTone('phone')}><Morph text={t.phoneLabel} /></label>
                                        <span aria-hidden="true" className="-mr-1 text-[17px] tabular-nums text-[#8E8E93]">+7</span>
                                        <input id="phone" ref={f.input('phone')} type="tel" inputMode="tel" autoComplete="tel-national"
                                               className={`${FIELD} tabular-nums`} value={formatPhone(form.phone)} placeholder="777 123 45 67"
                                               enterKeyHint="done" onChange={(event) => f.update({ phone: phoneDigits(event.target.value, form.phone) })}
                                               aria-invalid={Boolean(errors.phone)} aria-describedby={f.describedBy('phone')} />
                                    </div>
                                </div>
                                <Problems problems={problems('name', 'phone')} />
                            </section>
                            <section ref={f.anchor('consent')}>
                                <div className={`${CARD} ${errors.consent ? 'ring-[#FF3B30]/50' : 'ring-[#0C3BA3]/[0.08]'}`}>
                                    <div className={`${ROW} justify-between`}>
                                        <span id="consent-label" style={labelTone('consent')}><Morph text={t.consentLabel} /></span>
                                        <Switch checked={form.consent} buttonRef={f.input('consent')} labelledBy="consent-label"
                                                describedBy={f.describedBy('consent')} onToggle={() => f.update({ consent: !form.consent })} />
                                    </div>
                                </div>
                                {errors.consent ? <Problems problems={problems('consent')} />
                                    : <p className="px-4 pt-2 text-[13px] leading-snug text-[#8E8E93]"><Morph text={t.consentNote} /></p>}
                            </section>
                            <Honeypot value={form[HONEYPOT_FIELD]} onChange={(value) => f.update({ [HONEYPOT_FIELD]: value })} />
                        </div>
                    )}
                </div>

                <div className={`mt-7 space-y-3 ${centered ? '' : 'pb-12'}`}>
                    <button type="submit" disabled={f.sending} style={{ backgroundColor: BRAND.blue }}
                            className="flex h-14 w-full items-center justify-center gap-2 rounded-full text-[17px] font-semibold text-white shadow-[0_12px_24px_-14px_rgba(12,59,163,0.8)] transition active:scale-[0.98] active:brightness-90 disabled:opacity-80">
                        {f.sending && <Loader2 size={18} className="animate-spin" aria-hidden="true" />}
                        <Morph text={step < STEPS.length - 1 ? t.next : f.sending ? t.sending : t.send} />
                    </button>
                    {f.notice && <p role="alert" className="text-center text-[13px]" style={{ color: BRAND.error }}><Morph text={t.notices[f.notice]} /></p>}
                </div>
            </form>
            </div>
        </Shell>
        </TextLang.Provider>
    );
}

function Shell({ children }) {
    return (
        <main className="job-root mx-auto flex min-h-[100dvh] w-full max-w-[480px] flex-col px-4 pt-[max(0.5rem,env(safe-area-inset-top))] sm:pt-8">
            {children}
        </main>
    );
}
