import React from 'react';
import FaIcon from '../common/FaIcon';
import { resetButtonTitle } from './operatorLists';

/* «Сбросить список» у строки оператора во вкладке «Операторы» (владелец, 04.12.2026): значок и сколько водителей
   у него на руках сейчас; что произойдёт — в подсказке и в подтверждении (operatorLists.js). */
const ResetListButton = ({ count, busy = false, disabled = false, onClick }) => (
    <button
        type="button"
        onClick={onClick}
        disabled={busy || disabled}
        title={resetButtonTitle(count)}
        aria-label={resetButtonTitle(count)}
        className="inline-flex shrink-0 items-center gap-1 rounded-full bg-slate-100 px-2.5 py-1 text-[11.5px] font-semibold tabular-nums text-slate-600 transition-colors hover:bg-rose-50 hover:text-rose-600 active:scale-[0.97] disabled:opacity-50"
    >
        <FaIcon className={busy ? 'fas fa-spinner fa-spin' : 'fas fa-rotate-left'} style={{ width: 12, height: 12 }} />
        {count}
    </button>
);

export default ResetListButton;
