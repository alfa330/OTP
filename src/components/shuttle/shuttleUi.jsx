import React, { useEffect, useRef, useState } from 'react';
import { Check, Copy, Search, X } from 'lucide-react';
import { IosModal, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';

/*
 * Детали интерфейса «Шаттла» — одни на доску, карточку водителя и журнал.
 *
 * Язык — iOS / macOS, как у соседних разделов («Списки Байги», «Коды 2FA»):
 * белые поверхности с тонким кольцом, скругление rounded-2xl, строка
 * инструментов высотой 36 px. Цвет — только со смыслом: синяя точка у нового
 * (как непрочитанное письмо в Mail), синяя кнопка главного действия, красное —
 * только у отката.
 */

/* Кнопки строки инструментов: 36 px, как поле поиска и сегменты. */
export const TOOLBAR_BTN_PRIMARY =
    'inline-flex h-9 shrink-0 items-center justify-center gap-1.5 rounded-xl bg-blue-600 px-3.5 text-[13px] font-semibold text-white shadow-sm transition hover:bg-blue-700 active:scale-[0.98] disabled:cursor-not-allowed disabled:bg-blue-600/40 disabled:shadow-none';

export const DANGER_BTN =
    'inline-flex items-center justify-center gap-2 rounded-xl bg-red-600 px-4 py-2.5 text-[13.5px] font-semibold text-white shadow-sm transition-all hover:bg-red-700 active:scale-[0.98] disabled:opacity-50';

/* Синяя точка «новое» — тот же знак, что у непрочитанного письма в Mail. У
   обработанной строки на её месте пустое место той же ширины: имена стоят
   ровно одной колонкой. */
export const NewDot = ({ on }) => (
    <span aria-hidden="true"
          className={`inline-block h-2 w-2 shrink-0 rounded-full ${on ? 'bg-blue-500' : 'bg-transparent'}`} />
);

/* Значение, которое копируют по нажатию (driver_id, ВУ, телефон): значок
   «скопировать» проявляется при наведении и на секунду становится галочкой —
   как в iOS, без тоста на каждое копирование. Нажатие не доходит до строки,
   иначе вместе с копированием открывалась бы карточка. */
export const CopyValue = ({ value, title, children, className = '' }) => {
    const [done, setDone] = useState(false);
    const timer = useRef(null);
    useEffect(() => () => clearTimeout(timer.current), []);
    if (!value) return <span className="text-slate-300">—</span>;
    const copy = async (event) => {
        event.stopPropagation();
        try {
            await navigator.clipboard.writeText(String(value));
            setDone(true);
            clearTimeout(timer.current);
            timer.current = setTimeout(() => setDone(false), 1200);
        } catch (error) { /* буфер закрыт браузером — значение видно в подсказке */ }
    };
    return (
        <button type="button" onClick={copy} title={title || `Скопировать: ${value}`}
                className={`group/copy inline-flex max-w-full items-center gap-1.5 rounded-md text-left transition hover:text-slate-900 ${className}`}>
            <span className="truncate">{children ?? value}</span>
            {done
                ? <Check size={13} className="shrink-0 text-emerald-500" />
                : <Copy size={12} className="shrink-0 text-slate-300 opacity-0 transition group-hover/copy:opacity-100" />}
        </button>
    );
};

/* Поиск — как поле поиска macOS: значок слева, крестик «очистить» справа. */
export const SearchField = ({ value, onChange, placeholder, className = '' }) => (
    <label className={`relative flex min-w-0 items-center ${className}`}>
        <Search size={15} className="pointer-events-none absolute left-3 text-slate-400" />
        <input type="text" inputMode="search" enterKeyHint="search" value={value} placeholder={placeholder}
               aria-label={placeholder} onChange={(event) => onChange(event.target.value)}
               className="h-9 w-full rounded-xl border-0 bg-white pl-9 pr-8 text-[13.5px] text-slate-900 placeholder-slate-400 ring-1 ring-slate-200/70 shadow-[0_1px_2px_rgba(15,23,42,0.04)] transition focus:outline-none focus:ring-2 focus:ring-blue-500/60" />
        {value && (
            <button type="button" onClick={() => onChange('')} aria-label="Очистить поиск"
                    className="absolute right-2 grid h-5 w-5 place-items-center rounded-full bg-slate-300 text-white transition hover:bg-slate-400">
                <X size={11} strokeWidth={3} />
            </button>
        )}
    </label>
);

/* Заголовок группы: название и счётчик-пилюля. Синяя пилюля — только у новых,
   пока они есть: это работа, которая ждёт; остальные счётчики серые. */
export const SectionTitle = ({ title, count, accent = false, right = null }) => (
    <div className="mb-2 flex min-h-[24px] items-center justify-between gap-3 px-1">
        <div className="flex items-center gap-2">
            <h2 className="text-[15px] font-semibold tracking-tight text-slate-900">{title}</h2>
            <span className={`inline-flex min-w-[22px] items-center justify-center rounded-full px-1.5 py-0.5 text-[11.5px] font-semibold tabular-nums ${
                accent && count ? 'bg-blue-600 text-white' : 'bg-slate-200/70 text-slate-600'}`}>
                {count}
            </span>
        </div>
        {right}
    </div>
);

/* Пустое место в карточке: значок в круге, заголовок и одна строка пояснения. */
export const EmptyState = ({ icon: Icon, tone = 'slate', title, text }) => (
    <div className="flex flex-col items-center px-6 py-12 text-center">
        <span className={`grid h-11 w-11 place-items-center rounded-full ${
            tone === 'green' ? 'bg-emerald-50 text-emerald-500' : 'bg-slate-100 text-slate-400'}`}>
            <Icon size={20} />
        </span>
        <div className="mt-3 text-[14.5px] font-semibold text-slate-800">{title}</div>
        {text && <p className="mt-1 max-w-sm text-[13px] leading-snug text-slate-500">{text}</p>}
    </div>
);

/* Подтверждение — окно в духе системного alert: вопрос заголовком, что
   произойдёт — одной фразой, «Отмена» и действие. */
export const ConfirmSheet = ({ open, onClose, title, text, confirmLabel, icon: Icon, danger = false, busy = false, onConfirm }) => (
    <IosModal open={open} onClose={busy ? () => {} : onClose} title={title} maxWidth="max-w-md"
              footer={(
                  <div className="flex w-full justify-end gap-2">
                      <button type="button" className={iosBtnSecondary} onClick={onClose} disabled={busy}>Отмена</button>
                      <button type="button" className={danger ? DANGER_BTN : iosBtnPrimary} onClick={onConfirm} disabled={busy}>
                          {Icon && <Icon size={15} className={busy ? 'animate-spin' : ''} />}
                          {confirmLabel}
                      </button>
                  </div>
              )}>
        <p className="text-[14px] leading-relaxed text-slate-600">{text}</p>
    </IosModal>
);

/* Сохранить файл из ответа (fetch → Blob) в «Загрузки» — в том же окне. */
export const saveBlob = (blob, name) => {
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = name;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
};
