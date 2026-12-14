import React, { useState } from 'react';
import { AlertCircle, Loader2 } from 'lucide-react';
import { iosBtnSecondary, iosCard } from '../../ui/ios';
import { barSegments, toneOf, TONE, verdictInfo } from './ntRules';

/* Общие кирпичи вкладки «Маркетинг»: бейдж вердикта, полоса состава дня, состояния загрузки. */

/* Вердикт — значок и слово; цвет только у точки, текст — чернилами текста (цвет один
   ничего не значит: два красных статуса различаются словом). */
export function VerdictBadge({ code, short = false, className = '' }) {
    const info = verdictInfo(code);
    if (!info) return null;
    return (
        <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[12px] font-medium ${toneOf(code).badge} ${className}`}>
            <span aria-hidden="true" className={`h-2 w-2 shrink-0 rounded-full ${toneOf(code).dot}`} />
            {short ? info.short : info.label}
        </span>
    );
}

export function VerdictDot({ code, className = '' }) {
    return <span aria-hidden="true" className={`inline-block h-2.5 w-2.5 shrink-0 rounded-full ${toneOf(code).dot} ${className}`} />;
}

/* Тонкая полоса «из чего состоит день» — сегменты по вердиктам с зазором 2 px, без подписей
   (числа — рядом словами). Пустой день — серая подложка. */
export function SegmentBar({ verdicts, total, className = '', height = 'h-2' }) {
    const parts = barSegments(verdicts).filter((part) => part.count > 0);
    const sum = parts.reduce((acc, part) => acc + part.count, 0);
    const label = parts.map((part) => `${part.label} — ${part.count}`).join(', ');
    if (!sum) {
        return <div className={`${height} w-full rounded-full bg-slate-100 ${className}`} aria-hidden="true" />;
    }
    return (
        <div className={`flex ${height} w-full gap-[2px] overflow-hidden rounded-full ${className}`}
             role="img" aria-label={label || 'Разбора нет'}>
            {parts.map((part) => (
                <div key={part.key} title={`${part.emoji} ${part.label} — ${part.count}`}
                     className={`${TONE[part.tone].dot} min-w-[4px]`}
                     style={{ flexGrow: part.count, flexBasis: 0 }} />
            ))}
            {total > sum && (
                <div className="min-w-[4px] bg-slate-100" style={{ flexGrow: total - sum, flexBasis: 0 }}
                     title={`Ещё не разобрано — ${total - sum}`} />
            )}
        </div>
    );
}

export function Spinner({ text }) {
    return (
        <div className={`${iosCard} flex flex-col items-center justify-center gap-3 px-6 py-16 text-center`} role="status" aria-live="polite">
            <Loader2 size={24} className="animate-spin text-blue-500" aria-hidden="true" />
            <p className="text-[13px] text-slate-500">{text}</p>
        </div>
    );
}

export function ErrorCard({ text, onRetry }) {
    return (
        <div className={`${iosCard} flex flex-col items-center gap-3 px-6 py-14 text-center`} role="alert">
            <AlertCircle size={24} className="text-rose-500" aria-hidden="true" />
            <p className="text-[13.5px] font-medium text-slate-700">{text}</p>
            {onRetry && <button type="button" onClick={onRetry} className={iosBtnSecondary}>Повторить</button>}
        </div>
    );
}

/* Плитка числа: подпись, крупное число, пояснение. Сетка плиток делится волосяными линиями. */
export function Stat({ label, value, sub = null, tone = null, onClick = null, active = false }) {
    const body = (
        <>
            <div className="flex items-center gap-1.5 truncate text-[12px] text-slate-500">
                {tone && <span aria-hidden="true" className={`h-2 w-2 shrink-0 rounded-full ${TONE[tone]?.dot || ''}`} />}
                {label}
            </div>
            <div className={`mt-1 text-[24px] font-semibold leading-none tabular-nums ${value == null ? 'text-slate-300' : 'text-slate-900'}`}>
                {value ?? '—'}
            </div>
            {sub && <div className="mt-1.5 truncate text-[12px] text-slate-500">{sub}</div>}
        </>
    );
    if (!onClick) return <div className="min-w-0 bg-white px-4 py-3.5">{body}</div>;
    // flex-col + justify-start: кнопка иначе центрирует содержимое по высоте, и у плитки без
    // пояснения число съезжало ниже соседних.
    return (
        <button type="button" onClick={onClick} aria-pressed={active}
                className={`flex min-w-0 flex-col items-stretch justify-start px-4 py-3.5 text-left transition focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-500/60 ${
                    active ? 'bg-blue-50/70' : 'bg-white hover:bg-slate-50'}`}>
            {body}
        </button>
    );
}

/* Короткий текст, который раскрывается по нажатию — для длинных цитат и выводов ИИ. */
export function Clamp({ text, lines = 2, className = '' }) {
    const [open, setOpen] = useState(false);
    if (!text) return null;
    const long = String(text).length > 140;
    return (
        <p className={`${className} ${!open && long ? (lines === 1 ? 'line-clamp-1' : 'line-clamp-2') : ''}`}>
            {text}
            {long && (
                <button type="button" onClick={() => setOpen((v) => !v)}
                        className="ml-1 text-[12px] font-medium text-blue-600 hover:underline">
                    {open ? 'свернуть' : 'ещё'}
                </button>
            )}
        </p>
    );
}

/* Строка «подпись — значение» в карточке: значения нет — строки нет (не «—» десятью строками). */
export function Field({ label, children }) {
    if (children == null || children === '' || children === false) return null;
    return (
        <div className="flex items-baseline justify-between gap-3 py-1.5 text-[13px]">
            <span className="shrink-0 text-slate-500">{label}</span>
            <span className="min-w-0 text-right text-slate-800">{children}</span>
        </div>
    );
}
