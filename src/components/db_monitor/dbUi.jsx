import React from 'react';
import { ChevronRight } from 'lucide-react';
import { IosHint } from '../ui/ios';
import { IconCircle, SURFACE } from '../fixed_assets/fixedAssetsUi';
import { duration, num, percent } from './dbMonitorMeta';

/*
 * Детали раздела «База данных» — в языке, который владелец выбрал для новых разделов («Задачи»,
 * «Основные средства»): белые плитки с цветным кружком-значком, сведения строками, пояснения под «i»,
 * а не строками на экране. Ряды и сетки — стилем, а не классами: оболочка телефона переносит
 * flex-ряды с gap и схлопывает grid-cols-[…] (mobile-shell.css).
 */

/* Плитки: от 160 px — шесть в ряд рядом с меню на ноутбуке и две на телефоне (390 px). */
export const TILE_GRID = { display: 'grid', gap: 12, gridTemplateColumns: 'repeat(auto-fill, minmax(160px, 1fr))' };
export const CHART_GRID = { display: 'grid', gap: 20, gridTemplateColumns: 'repeat(auto-fill, minmax(min(100%, 340px), 1fr))' };
export const TWO_COLUMNS = { display: 'grid', gap: 16, gridTemplateColumns: 'repeat(auto-fill, minmax(min(100%, 420px), 1fr))' };

/* Плитка «сейчас»: значок, подпись, число; ниже одна строка — то же за период. meter — доля предела
   (соединения): тонкая полоса, цвет — по близости к пределу, рядом слово, а не только цвет. */
export const Tile = ({ icon, tone = 'blue', label, value, unit = null, sub = null, help = null, meter = null, alert = null }) => (
    <div className={`${SURFACE} flex min-h-[108px] min-w-0 flex-col gap-2 p-3.5`}>
        <div className="grid items-start gap-2" style={{ gridTemplateColumns: 'auto minmax(0, 1fr) auto' }}>
            <IconCircle icon={icon} tone={alert ? alert.tone : tone} size={28} />
            {/* Подпись — до двух строк, а не обрезкой: «Соединения портала» в плитке телефона не помещается в одну. */}
            <span className="line-clamp-2 pt-[5px] text-[13px] font-semibold leading-tight text-slate-600">{label}</span>
            {help ? <IosHint text={help} label={`Как считается «${label}»`} align="right" /> : <span />}
        </div>
        <div className="flex items-baseline gap-1.5">
            <span className="text-[26px] font-bold leading-none text-slate-900">{value}</span>
            {unit && <span className="text-[13px] font-medium text-slate-500">{unit}</span>}
        </div>
        {meter !== null && meter !== undefined && (
            <div className="h-1.5 w-full overflow-hidden rounded-full bg-slate-100" role="meter" aria-valuemin={0} aria-valuemax={100}
                 aria-valuenow={Math.round(Math.min(1, meter) * 100)} aria-label={`${label}: ${percent(meter, 0)} предела`}>
                <div className={`h-full rounded-full ${meter >= 0.9 ? 'bg-rose-500' : meter >= 0.7 ? 'bg-amber-500' : 'bg-blue-500'}`}
                     style={{ width: `${Math.max(2, Math.min(100, meter * 100))}%` }} />
            </div>
        )}
        {(sub || alert) && (
            <div className="mt-auto truncate text-[12px] leading-snug text-slate-500">
                {alert && <span className={`font-semibold ${alert.tone === 'rose' ? 'text-rose-600' : 'text-amber-700'}`}>{alert.word}</span>}
                {alert && sub ? ' · ' : ''}
                {sub}
            </div>
        )}
    </div>
);

/* Блок страницы: заголовок слева, «i» и действие справа, содержимое — на белой поверхности. */
export const Block = ({ title, help = null, right = null, children, padded = true }) => (
    <section className="min-w-0">
        <div className="mb-2 grid items-end gap-2 px-1" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
            <div className="flex min-w-0 items-center gap-1.5">
                <h2 className="truncate text-[17px] font-bold tracking-tight text-slate-900">{title}</h2>
                {help && <IosHint text={help} label={`Что в блоке «${title}»`} />}
            </div>
            {right || <span />}
        </div>
        <div className={`${SURFACE} ${padded ? 'p-4 sm:p-5' : ''}`}>{children}</div>
    </section>
);

/* Доля — тонкой полосой: длина видна сразу, число — рядом текстом. */
export const ShareBar = ({ share, width = 64 }) => (
    <span className="inline-block h-1.5 overflow-hidden rounded-full bg-slate-100 align-middle" style={{ width }} aria-hidden="true">
        <span className="block h-full rounded-full bg-blue-500" style={{ width: `${Math.max(share ? 3 : 0, Math.min(100, (share || 0) * 100))}%` }} />
    </span>
);

/* Строка запроса: текст в одну строку моноширинным, под ним — таблицы; справа доля времени,
   среднее и вызовы. Вся строка — кнопка карточки запроса. */
export const QueryRow = ({ item, onOpen, metric = 'time' }) => {
    const hidden = !item.preview;
    const main = metric === 'calls' ? { label: 'вызовов', share: item.share_calls }
        : { label: 'времени', share: item.share_time };
    return (
        <button type="button" onClick={() => onOpen(item.ref)}
                className="grid w-full items-center gap-3 px-4 py-3 text-left transition hover:bg-slate-50 focus-visible:bg-slate-50 focus-visible:outline-none"
                style={{ gridTemplateColumns: 'minmax(0, 1fr) auto auto' }}>
            <span className="min-w-0">
                <span className={`block truncate font-mono text-[12.5px] ${hidden ? 'italic text-slate-400' : 'text-slate-800'}`}>
                    {hidden ? 'Текст не сохранился' : item.preview}
                </span>
                <span className="mt-0.5 block min-h-[18px] truncate text-[12px] text-slate-500">
                    {hidden ? '' : (item.tables || []).length ? item.tables.join(' · ') : (item.toplevel === false ? 'внутри функции' : 'без таблиц')}
                    {!hidden && item.toplevel === false && (item.tables || []).length ? ' · внутри функции' : ''}
                </span>
            </span>
            <span className="hidden text-right sm:block">
                <span className="block text-[13px] font-semibold tabular-nums text-slate-900">{duration(item.mean_ms)}</span>
                <span className="block text-[11.5px] tabular-nums text-slate-500">{num(item.calls)} раз</span>
            </span>
            <span className="flex items-center gap-2">
                <span className="text-right">
                    <span className="block text-[13px] font-semibold tabular-nums text-slate-900">{percent(main.share)}</span>
                    <span className="block text-[11.5px] text-slate-500">{main.label}</span>
                </span>
                <ChevronRight size={16} className="text-slate-300" aria-hidden="true" />
            </span>
        </button>
    );
};

/* Плашка состояния сборщика: молчит или ещё не начинал. Одна фраза, без пояснений механики. */
export const Notice = ({ tone = 'amber', children }) => (
    <div role="status" className={`rounded-xl px-3.5 py-2.5 text-[13px] leading-snug ${
        tone === 'amber' ? 'bg-amber-50 text-amber-800' : 'bg-slate-100 text-slate-600'}`}>
        {children}
    </div>
);
