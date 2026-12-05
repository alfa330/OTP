import React, { useEffect, useMemo, useState } from 'react';
import useIsMobileShell from '../common/useIsMobileShell';
import useScreenBackGesture from '../common/useScreenBackGesture';
import FaIcon from '../common/FaIcon';
import './history-mobile.css';
import { historyFieldLabel } from './historyFieldLabels';
import RateByMonthStrip from './RateByMonthStrip';
import { rateByMonthOf } from './rateByMonth';

const HistoryModal = ({ isOpen, onClose, history = [], subjectName = "" }) => {
    const isMobileShell = useIsMobileShell();
    /* Системное «назад» закрывает окно — на телефоне это главный способ его
    закрыть. Без записи в стеке жест перешагивает через окно и снимает переход
    между разделами: человек свайпает, чтобы закрыть окно, а получает чужой
    раздел (владелец 11.09.2026: «перекидывает в другой раздел»). */
    useScreenBackGesture(isMobileShell && isOpen, onClose);

const [query, setQuery] = useState("");
const searchRef = React.useRef(null);

// Фокус на строку поиска при открытии. На телефоне — нет: клавиатура,
// поднятая посреди въезда экрана, закрывает половину истории, ради которой
// экран и открыли.
useEffect(() => {
    if (isOpen && !isMobileShell) {
    setTimeout(() => searchRef.current?.focus(), 50);
    }
}, [isOpen, isMobileShell]);

// Закрытие по Escape
useEffect(() => {
    const onKey = (e) => {
    if (e.key === "Escape") onClose();
    };
    if (isOpen) window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
}, [isOpen, onClose]);

const formatDate = (raw) => {
    if (!raw) return "-";
    const toDate = (v) => {
    const d = new Date(v);
    if (!isNaN(d)) return d;
    const parts = String(v).split(/[-/. ]/);
    if (parts.length === 3) {
        const [a, b, c] = parts;
        const maybe = new Date(`${c}-${b}-${a}`);
        if (!isNaN(maybe)) return maybe;
    }
    return null;
    };

    const d = toDate(raw);
    if (!d) return String(raw);

    const months = ['янв.', 'февр.', 'мар.', 'апр.', 'май', 'июн.', 'июл.', 'авг.', 'сент.', 'окт.', 'нояб.', 'дек.'];
    const dd = String(d.getDate()).padStart(2, '0');
    const mon = months[d.getMonth()] || '';
    const yyyy = d.getFullYear();
    const hh = String(d.getHours()).padStart(2, '0');
    const mm = String(d.getMinutes()).padStart(2, '0');

    return `${dd} ${mon} ${yyyy} ${hh}:${mm}`;
};

const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return history;
    return history.filter((e) =>
    [historyFieldLabel(e.field), e.field, e.old_value, e.new_value, e.changed_by, e.changed_at]
        .map((v) => (v == null ? "" : String(v).toLowerCase()))
        .some((s) => s.includes(q))
    );
}, [history, query]);

if (!isOpen) return null;

/* Телефон: экран со стрелкой вместо окна с таблицей на пять колонок. Таблица
   в 390 px ездила вбок, поле поиска с кнопкой «Закрыть» переносилось в две
   строки, а подсказка про Esc и клик по фону на телефоне просто неправда.
   Правка — строкой: что поменяли, было → стало, кто и когда. */
if (isMobileShell) {
    const query_ = query.trim();
    return (
    <div className="otp-modal-root fixed inset-0 z-50 flex items-center justify-center p-4">
        <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="history-modal-title"
        className="otp-modal-card hist-m w-full"
        onClick={(e) => e.stopPropagation()}
        >
        <div className="hist-m-bar">
            <button type="button" className="otp-modal-back hist-m-back" onClick={onClose} aria-label="Назад">
            <svg width="17" height="17" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M10 2.5L4.5 8l5.5 5.5" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" /></svg>
            </button>
            <div className="hist-m-heading">
            <div id="history-modal-title" className="hist-m-title" role="heading" aria-level={2}>История изменений</div>
            {subjectName && <div className="hist-m-sub">{subjectName}</div>}
            </div>
        </div>

        <div className="hist-m-body">
            <RateByMonthStrip items={rateByMonthOf(history)} className="mb-3" />
            {history.length > 0 && (
            <div className="hist-m-search">
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2.2} aria-hidden="true">
                <path strokeLinecap="round" strokeLinejoin="round" d="M21 21l-5.197-5.197m0 0A7.5 7.5 0 105.196 5.196a7.5 7.5 0 0010.607 10.607z" />
                </svg>
                <input
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur(); }}
                placeholder="Поиск"
                enterKeyHint="search"
                autoComplete="off"
                spellCheck={false}
                aria-label="Поиск в истории"
                />
            </div>
            )}

            {filtered.length > 0 ? (
            <ul className="hist-m-list">
                {filtered.map((entry, i) => (
                <li key={i} className="hist-m-item">
                    <div className="hist-m-line">
                    <span className="hist-m-field">{historyFieldLabel(entry.field)}</span>
                    <span className="hist-m-when">{formatDate(entry.changed_at)}</span>
                    </div>
                    <div className="hist-m-change">
                    <span className="hist-m-old">{entry.old_value ?? '—'}</span>
                    <svg className="hist-m-arrow" viewBox="0 0 16 16" fill="none" aria-label="стало">
                        <path d="M3 8h9.5M9 4.5L12.5 8 9 11.5" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
                    </svg>
                    <span className="hist-m-new">{entry.new_value ?? '—'}</span>
                    </div>
                    {entry.changed_by && <div className="hist-m-who">{entry.changed_by}</div>}
                </li>
                ))}
            </ul>
            ) : (
            <div className="hist-m-empty">
                {query_ ? `Ничего не найдено по запросу «${query_}»` : 'Изменений пока не было'}
            </div>
            )}
        </div>
        </div>
    </div>
    );
}

return (
    <>
    {/* Backdrop */}
    <div
        className="otp-modal-dim fixed inset-0 z-40 bg-black/40 backdrop-blur-sm transition-opacity duration-200"
        onClick={onClose}
        aria-hidden="true"
    />

    {/* Modal */}
    <div className="otp-modal-root fixed inset-0 z-50 flex items-center justify-center p-4">
        <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="history-modal-title"
        className="otp-modal-card w-full max-w-4xl bg-white/95 rounded-2xl shadow-2xl overflow-hidden transform transition-all duration-200"
        onClick={(e) => e.stopPropagation()}
        >
        <div className="px-6 py-4">
            {/* Header: иконка + заголовок и перенос строки с именем */}
            <div className="flex items-center justify-between gap-4">
            <div className="flex items-start gap-3">
                <FaIcon className="fas fa-history text-xl text-blue-700 mt-1" aria-hidden="true" />
                <div className="flex flex-col">
                <span id="history-modal-title" className="text-xl font-semibold text-blue-800">
                    История
                </span>
                {subjectName && (
                    <span className="text-xl text-gray-600 mt-1">
                    {subjectName}
                    </span>
                )}
                </div>
            </div>

            <div className="flex items-center gap-3">
                <input
                ref={searchRef}
                type="search"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                placeholder="Поиск по полю, значению, пользователю или дате..."
                className="px-3 py-2 border border-gray-300 rounded-lg w-80 focus:outline-none focus:ring-2 focus:ring-blue-500 bg-white/90 text-gray-900"
                aria-label="Поиск в истории"
                />
                <button
                onClick={onClose}
                className="px-3 py-2 bg-gray-200 text-gray-800 rounded-lg hover:bg-gray-300 transition"
                aria-label="Закрыть"
                >
                Закрыть
                </button>
            </div>
            </div>

            <RateByMonthStrip items={rateByMonthOf(history)} className="mt-4" />

            {/* Content */}
            <div className="mt-4 max-h-[60vh] overflow-auto rounded-lg border border-gray-200 bg-white">
            {filtered && filtered.length > 0 ? (
                <table className="min-w-full divide-y divide-gray-200">
                <thead className="bg-gray-50 sticky top-0 z-10">
                    <tr>
                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Поле</th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Старое значение</th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Новое значение</th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Кто изменил</th>
                    <th className="px-6 py-3 text-left text-xs font-medium text-gray-500 uppercase tracking-wider">Дата</th>
                    </tr>
                </thead>
                <tbody className="bg-white divide-y divide-gray-200">
                    {filtered.map((entry, i) => (
                    <tr key={i} className="group hover:bg-gray-50">
                        <td className="px-6 py-3 whitespace-nowrap align-top">{historyFieldLabel(entry.field)}</td>
                        <td className="px-6 py-3 whitespace-pre-line align-top text-sm text-gray-700">{entry.old_value ?? "-"}</td>
                        <td className="px-6 py-3 whitespace-pre-line align-top text-sm text-gray-700">{entry.new_value ?? "-"}</td>
                        <td className="px-6 py-3 whitespace-nowrap align-top">{entry.changed_by ?? "-"}</td>
                        <td className="px-6 py-3 whitespace-nowrap align-top">{formatDate(entry.changed_at)}</td>
                    </tr>
                    ))}
                </tbody>
                </table>
            ) : (
                <div className="p-6 text-center text-gray-600">История пуста.</div>
            )}
            </div>

            {/* Footer note */}
            <p className="mt-3 text-xs text-gray-400">Поиск фильтрует по всем колонкам. ESC или клик по фону — закрыть.</p>
        </div>
        </div>
    </div>
    </>
);
};

export default HistoryModal;
