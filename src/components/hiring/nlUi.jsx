import React from 'react';
import { STAGE_ORDER, STAGE_SHORT, stageIndex } from './nonlinearMeta';

/*
 * Мелкие детали вкладки «Нелинейные вакансии»: полоса пути кандидата и копирование ссылки.
 */

/* Путь кандидата — тонкая полоса из шести отрезков, как путь запроса в «Основных средствах»: пройденные и текущий —
   синие, будущие — серые; отказ останавливает полосу красным на своём шаге; вышедший — весь зелёный. labels —
   короткие подписи под отрезками (в карточке; в строке списка — без них). */
export const NlPath = ({ candidate, labels = false }) => {
    const current = stageIndex(candidate?.stage);
    const rejected = Boolean(candidate?.rejected_at);
    const hired = candidate?.stage === 'hired' && !rejected;
    return (
        <ol className="flex gap-1" aria-label="Путь кандидата">
            {STAGE_ORDER.map((code, index) => {
                const reached = index <= current;
                const stop = rejected && index === current;
                const bar = stop ? 'bg-rose-500' : hired ? 'bg-emerald-500' : reached ? 'bg-blue-500' : 'bg-slate-200';
                const text = stop ? 'font-semibold text-rose-700' : index === current ? 'font-semibold text-slate-900'
                    : reached ? 'text-slate-500' : 'text-slate-400';
                return (
                    <li key={code} className="min-w-0 flex-1" title={STAGE_SHORT[code]} aria-current={index === current ? 'step' : undefined}>
                        <span className={`block h-1 rounded-full ${bar}`} />
                        {labels && <span className={`mt-1 block truncate text-[11px] ${text}`}>{STAGE_SHORT[code]}</span>}
                    </li>
                );
            })}
        </ol>
    );
};

/* Скопировать ссылку: буфер обмена, а где его нет (старый браузер, не https) — через выделенный текст. */
export const copyText = async (text) => {
    try {
        if (navigator?.clipboard?.writeText) {
            await navigator.clipboard.writeText(text);
            return true;
        }
    } catch (error) {
        // ниже — запасной путь
    }
    try {
        const area = document.createElement('textarea');
        area.value = text;
        area.setAttribute('readonly', '');
        area.style.position = 'fixed';
        area.style.opacity = '0';
        document.body.appendChild(area);
        area.select();
        const ok = document.execCommand('copy');
        area.remove();
        return ok;
    } catch (error) {
        return false;
    }
};
