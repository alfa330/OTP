import React from 'react';

/*
 * Самолётик кнопки «Уведомления в Telegram» списка «Сотрудники» (IC-2) — контур lucide «Send», как у «Уведомлений»
 * «Воронки найма». Своим файлом, а не из lucide-react: кнопка стоит в шапке списка на компьютере (App.jsx, главный
 * бандл портала) и на телефоне (EmployeesMobileView), и ради одного значка библиотеку в главный бандл не тянем.
 */
const PaperPlaneIcon = ({ className = '' }) => (
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={2} strokeLinecap="round"
         strokeLinejoin="round" className={className} aria-hidden="true">
        <path d="M14.536 21.686a.5.5 0 0 0 .937-.024l6.5-19a.496.496 0 0 0-.635-.635l-19 6.5a.5.5 0 0 0-.024.937l7.93 3.18a2 2 0 0 1 1.112 1.11z" />
        <path d="m21.854 2.147-10.94 10.939" />
    </svg>
);

export default PaperPlaneIcon;
