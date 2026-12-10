import React, { useMemo, useState } from 'react';
import { ChevronDown, ChevronUp, Layers, Monitor, PlayCircle, Smartphone } from 'lucide-react';

import { iosCard, iosBtnPrimary, IosBadge } from '../../ui/ios';
import { trainerCard } from './registry';

/* Карточка тренажёра для того, кто его ПРОХОДИТ: название, приложение, описание,
 * шаги по нажатию и одна кнопка запуска.
 *
 * Читают её двое — страница тренажёров в iCORE Phone (trainers_embed) и вики
 * стажёра (WikiTrainerShelf). Редакторская карточка вкладки «Тренажёры»
 * (WikiTrainers) другая намеренно: там статистика и «где вставлен», а здесь —
 * только описание и запуск.
 *
 * Шаги свёрнуты: на витрине из нескольких карточек раскрытые списки по 5–8
 * строк превратили бы её в ленту, а решить «этот ли тренажёр мне нужен» хватает
 * описания. */

const plural = (n, one, few, many) => {
    const mod100 = Math.abs(n) % 100;
    const mod10 = mod100 % 10;
    if (mod100 >= 11 && mod100 <= 14) return many;
    if (mod10 === 1) return one;
    if (mod10 >= 2 && mod10 <= 4) return few;
    return many;
};

const StageIcon = ({ stage }) => (
    stage === 'desktop'
        ? <Monitor size={18} className="text-indigo-500" aria-hidden="true" />
        : <Smartphone size={18} className="text-blue-500" aria-hidden="true" />
);

/* className — для раскладки снаружи: в ряду витрины карточки одной высоты, и
   кнопка запуска прижата к низу, чтобы кнопки ряда стояли на одной линии. */
export default function TrainerLaunchCard({ scenario, onOpen, className = '' }) {
    const card = useMemo(() => trainerCard(scenario), [scenario]);
    const [showSteps, setShowSteps] = useState(false);
    const steps = card.checklist || [];
    const sandbox = scenario.mode === 'sandbox';

    return (
        <article className={`${iosCard} flex flex-col gap-3 p-4 ${className}`}>
            <header className="flex items-start gap-3">
                <div className="mt-0.5 flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-slate-100">
                    <StageIcon stage={card.stage} />
                </div>
                <div className="min-w-0 flex-1">
                    <h2 className="text-[15px] font-semibold leading-snug text-slate-900">{card.title}</h2>
                    <p className="mt-0.5 truncate text-[12px] text-slate-500">{card.subtitle}</p>
                </div>
            </header>

            <div className="flex flex-wrap gap-1.5">
                <IosBadge tone="slate">
                    {card.stage === 'desktop' ? <Monitor size={11} /> : <Smartphone size={11} />} {card.app}
                </IosBadge>
                {sandbox ? (
                    <IosBadge tone="blue"><Layers size={11} /> свободная среда</IosBadge>
                ) : card.variants ? (
                    <IosBadge tone="blue">
                        <Layers size={11} /> {card.variants.length}
                        {' '}{plural(card.variants.length, 'способ', 'способа', 'способов')}
                    </IosBadge>
                ) : card.stages > 0 ? (
                    <IosBadge tone="blue">
                        <Layers size={11} /> {card.stages} {plural(card.stages, 'шаг', 'шага', 'шагов')}
                    </IosBadge>
                ) : null}
            </div>

            <p className="text-[13px] leading-relaxed text-slate-600">{card.description}</p>

            {steps.length > 0 && (
                <div>
                    <button
                        type="button"
                        onClick={() => setShowSteps((v) => !v)}
                        className="inline-flex items-center gap-1 text-[12.5px] font-medium text-slate-500 hover:text-slate-700"
                        aria-expanded={showSteps}
                    >
                        {showSteps ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                        {showSteps ? 'Скрыть шаги' : `Что внутри · ${steps.length}`}
                    </button>
                    {showSteps && (card.variants ? (
                        /* Способы — каждый своим списком: шаги «Через ЭЦП» и
                           «Через eGov» разные, общий список врал бы обоим. */
                        <div className="mt-2 space-y-2.5">
                            {card.variants.map((variant) => (
                                <div key={variant.key}>
                                    <div className="text-[12.5px] font-semibold text-slate-700">{variant.label}</div>
                                    <ol className="mt-1 space-y-1 pl-5 text-[12.5px] leading-relaxed text-slate-500 [list-style:decimal]">
                                        {variant.checklist.map((item, index) => <li key={`${index}-${item}`}>{item}</li>)}
                                    </ol>
                                </div>
                            ))}
                        </div>
                    ) : (
                        <ol className="mt-2 space-y-1 pl-5 text-[12.5px] leading-relaxed text-slate-500 [list-style:decimal]">
                            {steps.map((item, index) => <li key={`${index}-${item}`}>{item}</li>)}
                        </ol>
                    ))}
                </div>
            )}

            <button type="button" className={`${iosBtnPrimary} mt-auto w-full`} onClick={() => onOpen(scenario)}>
                <PlayCircle size={16} /> Пройти тренажёр
            </button>
        </article>
    );
}
