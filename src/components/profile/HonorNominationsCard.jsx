import React, { useEffect, useRef, useState } from 'react';
import axios from 'axios';
import useIsMobileShell from '../common/useIsMobileShell';
import FaIcon from '../common/FaIcon';
import { ProfileGroup } from './profileUi';
import { DeskGroup, ICON_BG } from './profileDesktop';
import { NominationIcon } from '../events/honorUi';
import { lastWin, monthsPhrase } from '../events/honorBoardMeta';

/*
 * «Доска почёта» в «Профиле» — номинации человека (владелец 14.12.2026:
 * «в профиле у сотрудника отображать данные номинации»).
 *
 * Строка на номинацию: значок, название, «×2», если номинация повторялась, и
 * месяцы. Нажатие открывает доску почёта месяца последней такой номинации.
 * Счёт — по опубликованным доскам (honor_board/routes.py: /mine).
 *
 * Номинаций нет (или не загрузились) — блока нет вовсе: пустая «Доска почёта —
 * нет» у каждого оператора была бы шумом. Блок стоит последним в профиле:
 * он приходит своим запросом, и всё, что выше, от его появления не сдвигается.
 *
 * Вид — как у остальных групп «Профиля»: белая карточка, цвет — только в
 * маленьком квадратном значке (на компьютере), у ключевой номинации — золото.
 */

// Значки своих номинаций — по кругу; у ключевой — золото, как на доске.
const TONES = ['blue', 'emerald', 'purple', 'orange', 'teal', 'indigo', 'sky'];
const toneOf = (nomination, index) => (nomination.main ? 'amber' : TONES[index % TONES.length]);

const months = (nomination) => {
    const phrase = monthsPhrase((nomination.wins || []).map((win) => win.period));
    return phrase ? phrase.charAt(0).toUpperCase() + phrase.slice(1) : '';
};

const Square = ({ nomination, tone, small = false }) => (
    <span
        className={`grid shrink-0 place-items-center text-white ${small ? 'h-7 w-7 rounded-[8px]' : 'h-8 w-8 rounded-[9px]'} ${ICON_BG[tone] || ICON_BG.blue}`}
        aria-hidden="true"
    >
        <NominationIcon name={nomination.icon} size={small ? 15 : 17} strokeWidth={2.2} />
    </span>
);

const Times = ({ count, className = 'ml-1.5' }) => (count > 1 ? (
    <span className={`inline-flex h-5 shrink-0 items-center rounded-full bg-slate-100 px-1.5 align-middle text-[12px] font-semibold tabular-nums text-slate-600 ${className}`}>
        ×{count}
    </span>
) : null);

export default function HonorNominationsCard({ apiBaseUrl, userId, withAccessTokenHeader, legacy = false, onOpenBoard = null }) {
    const isMobileShell = useIsMobileShell();
    const [items, setItems] = useState([]);

    // Колбэк родителя пересоздаётся на каждый рендер App — в зависимости не ставим.
    const wrapRef = useRef(withAccessTokenHeader);
    wrapRef.current = withAccessTokenHeader;

    useEffect(() => {
        if (!userId) return undefined;
        let cancelled = false;
        const base = { 'X-User-Id': userId };
        const headers = typeof wrapRef.current === 'function' ? wrapRef.current(base) : base;
        axios.get(`${apiBaseUrl}/api/events/honor_board/mine`, { headers })
            .then((response) => {
                if (!cancelled) setItems(Array.isArray(response.data?.nominations) ? response.data.nominations : []);
            })
            // Не загрузилось (или доска отделу закрыта) — блока нет: он справочный,
            // и отказ не должен выглядеть поломкой профиля.
            .catch(() => {});
        return () => { cancelled = true; };
    }, [apiBaseUrl, userId]);

    if (!items.length) return null;

    const open = (nomination) => {
        const win = lastWin(nomination);
        if (win && typeof onOpenBoard === 'function') onOpenBoard(win.period, win.department);
    };
    const opens = typeof onOpenBoard === 'function';
    const label = (nomination) => `${nomination.title}${nomination.count > 1 ? `, ${nomination.count} раза` : ''}. ${months(nomination)}`;

    if (!isMobileShell && !legacy) {
        return (
            <DeskGroup id="honor-nominations-title" title="Доска почёта" className="xl:col-span-3">
                <div className="divide-y divide-slate-100">
                    {items.map((nomination, index) => {
                        const body = (
                            <>
                                <Square nomination={nomination} tone={toneOf(nomination, index)} />
                                <span className="min-w-0 flex-1 break-words text-[16px] text-slate-900">
                                    {nomination.title}
                                    <Times count={nomination.count} />
                                </span>
                                <span className="min-w-0 max-w-[55%] text-right text-[15px] text-slate-500">{months(nomination)}</span>
                                {opens && <FaIcon className="fas fa-chevron-right text-[12px] text-slate-300" aria-hidden="true" />}
                            </>
                        );
                        const rowClass = 'flex min-h-[60px] w-full items-center gap-3 px-4 py-3 text-left 2xl:gap-4 2xl:px-5';
                        return opens ? (
                            <button
                                key={nomination.key}
                                type="button"
                                onClick={() => open(nomination)}
                                aria-label={`${label(nomination)} Открыть доску почёта`}
                                className={`${rowClass} transition-colors hover:bg-slate-50 active:bg-slate-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-500/60`}
                            >
                                {body}
                            </button>
                        ) : (
                            <div key={nomination.key} className={rowClass}>{body}</div>
                        );
                    })}
                </div>
            </DeskGroup>
        );
    }

    const group = (
        <ProfileGroup id="honor-nominations-title" title="Доска почёта">
            {items.map((nomination, index) => {
                const body = (
                    <>
                        <Square nomination={nomination} tone={toneOf(nomination, index)} small />
                        <div style={{ minWidth: 0, flex: '1 1 0%' }}>
                            <div className={`break-words hyphens-auto text-slate-900 ${isMobileShell ? 'text-[16px] leading-[22px]' : 'text-[14px] leading-5'}`}>
                                {nomination.title}
                            </div>
                            <div className="break-words text-[13px] leading-[18px] text-slate-500">{months(nomination)}</div>
                        </div>
                        {/* «×2» — справа, как значение строки в «Настройках»: в узкой
                            строке телефона после длинного названия он уходил на свою строку. */}
                        <Times count={nomination.count} className="" />
                        {opens && <FaIcon className="fas fa-chevron-right text-[12px] text-slate-300" aria-hidden="true" />}
                    </>
                );
                // Раскладка строки — инлайн-стилем: эвристики mobile-shell.css
                // ставят в столбик ряды с flex-1 (profileUi.jsx).
                const rowStyle = { display: 'flex', alignItems: 'center', gap: 12 };
                const rowClass = `${isMobileShell ? 'sa-m-row ' : ''}w-full px-4 py-2.5 text-left`;
                return opens ? (
                    <button
                        key={nomination.key}
                        type="button"
                        onClick={() => open(nomination)}
                        aria-label={`${label(nomination)} Открыть доску почёта`}
                        style={rowStyle}
                        className={`${rowClass} transition-colors hover:bg-slate-50 active:bg-slate-100 focus:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-500/60`}
                    >
                        {body}
                    </button>
                ) : (
                    <div key={nomination.key} style={rowStyle} className={rowClass}>{body}</div>
                );
            })}
        </ProfileGroup>
    );
    // В прежнем виде «Профиля» блок стоит вне его карточки (как «Моё имущество»).
    return legacy ? <div className={isMobileShell ? 'mb-8 px-4' : 'mb-8'}>{group}</div> : group;
}
