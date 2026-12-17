/*
 * «Время работы» раздела «Удаленный КЦ» (владелец, 17.12.2026: «такой же отчет можно было выгрузить на сайте с
 * возможностью выбора отдела и т.д»): период, списки отделов и сотрудников, запрос и имя файла — без React, чтобы на
 * правила был node-тест (tests/dial_list_work_time_export.test.mjs).
 *
 * Двойник на сервере — dial_list/work_time.py (MAX_DAYS) и work_time_export.py (report_filename): период длиннее
 * потолка сервер отклонит, а имя скачанного файла ставит сайт — Content-Disposition через CORS сюда не доходит.
 */
import { isoDay, rangeDays } from './callsExport.js';

// Квартал: первый же отчёт владельца был за два месяца, потолка «Детализации» (31 день) мало.
export const WORK_TIME_MAX_DAYS = 92;

const dayBefore = (now, days) => {
    const d = new Date(now.getFullYear(), now.getMonth(), now.getDate());
    d.setDate(d.getDate() - days);
    return isoDay(d);
};

/**
 * Пресеты под календарём. Отчёт — про отработанные дни, поэтому все кончаются вчерашним: идущий день занизил бы часы и
 * среднее (владелец, 10.12.2026: «До 9.12 включительно надо»). Первого числа у «Этого месяца» полных дней ещё нет —
 * тогда это один сегодняшний. Любой другой месяц — видом «Месяцы» в том же календаре.
 * now — для теста; в разделе — текущий момент при нажатии.
 */
export const workTimePresets = (now = () => new Date()) => [
    { label: 'Вчера', range: () => { const day = dayBefore(now(), 1); return { from: day, to: day }; } },
    { label: '7 дней', range: () => ({ from: dayBefore(now(), 7), to: dayBefore(now(), 1) }) },
    {
        label: 'Этот месяц',
        range: () => {
            const d = now();
            const first = isoDay(new Date(d.getFullYear(), d.getMonth(), 1));
            const yesterday = dayBefore(d, 1);
            return { from: first, to: yesterday < first ? first : yesterday };
        },
    },
    {
        label: 'Прошлый месяц',
        range: () => {
            const d = now();
            return {
                from: isoDay(new Date(d.getFullYear(), d.getMonth() - 1, 1)),
                to: isoDay(new Date(d.getFullYear(), d.getMonth(), 0)),
            };
        },
    },
];

/** Что открыто в панели сразу: этот месяц. */
export const defaultRange = (now = () => new Date()) => workTimePresets(now)[2].range();

/** Выбор календаря → период отчёта: одна граница — один день; хвост в будущем (выбрали идущий месяц целиком) отрезаем,
    как сервер, — иначе «по 31.12» в имени файла читалось бы как «весь декабрь посчитан». */
export const clampRange = ({ from, to } = {}, today = isoDay(new Date())) => {
    const start = from || to || '';
    const end = to || from || '';
    return { from: start, to: start && end > today && start <= today ? today : end };
};

export const tooLong = ({ from, to }) => rangeDays(from, to) > WORK_TIME_MAX_DAYS;

/** «1 сотрудник», «2 сотрудника», «61 сотрудник». */
export const peopleLabel = (count) => {
    const n = Math.abs(Number(count) || 0);
    const tens = n % 100;
    const ones = n % 10;
    if (tens > 10 && tens < 20) return `${n} сотрудников`;
    if (ones === 1) return `${n} сотрудник`;
    return `${n} ${ones >= 2 && ones <= 4 ? 'сотрудника' : 'сотрудников'}`;
};

const list = (value) => (Array.isArray(value) ? value : []);

/* Люди отделов без повторов: переведённый посреди периода есть в обоих. */
const uniquePeople = (departments) => {
    const seen = new Map();
    list(departments).forEach((department) => list(department.operators).forEach((person) => {
        if (!seen.has(String(person.id))) seen.set(String(person.id), { ...person, department: department.name });
    }));
    return [...seen.values()];
};

const departmentsOf = (departments, department) => (department
    ? list(departments).filter((d) => String(d.id) === String(department)) : list(departments));

/**
 * Список «Отдел»: все, затем отделы, чьи сотрудники звонили в выбранные дни, с их числом. picked — выбранный отдел
 * { id, name }: сменили дни, и в них он не звонил — остаётся в списке с нулём. Сбросить его молча на «Все отделы»
 * значило бы отдать не тот отчёт, который просили.
 */
export const departmentOptions = (departments, picked = null) => {
    const rows = list(departments).filter((d) => d.id != null);
    const options = [
        { value: '', label: 'Все отделы', meta: uniquePeople(departments).length || '' },
        ...rows.map((d) => ({ value: String(d.id), label: d.name, meta: list(d.operators).length })),
    ];
    if (picked?.id && !rows.some((d) => String(d.id) === String(picked.id))) {
        options.push({ value: String(picked.id), label: picked.name, meta: 0, muted: true });
    }
    return options;
};

/**
 * Список «Сотрудники» выбранного отдела (всех отделов — с заголовками отделов). Выбранный человек, который в новые дни
 * не звонил, из списка не пропадает — приглушён: иначе выбор опустел бы, а пустой выбор означает «все».
 */
export const operatorOptions = (departments, department = '', picked = []) => {
    const shown = departmentsOf(departments, department);
    const people = uniquePeople(shown);
    const known = new Set(people.map((p) => String(p.id)));
    const grouped = shown.length > 1;
    return [
        ...people.map((p) => ({ value: String(p.id), label: p.name, ...(grouped ? { groupLabel: p.department } : {}) })),
        ...list(picked).filter((p) => !known.has(String(p.id))).map((p) => ({
            value: String(p.id), label: p.name, meta: 'не звонил', muted: true, ...(grouped ? { groupLabel: 'Выбранные' } : {}),
        })),
    ];
};

/** Сколько человек попадёт в файл. */
export const reportPeople = (departments, department = '', operators = []) => {
    const people = uniquePeople(departmentsOf(departments, department));
    if (!operators.length) return people.length;
    const wanted = new Set(operators.map(String));
    return people.filter((p) => wanted.has(String(p.id))).length;
};

export const periodQuery = ({ from, to }) => new URLSearchParams({ date_from: from, date_to: to }).toString();

/** Запрос файла: пустой отдел и пустой список людей — все. */
export const workTimeQuery = ({ from, to, department = '', operators = [] }) => {
    const query = new URLSearchParams({ date_from: from, date_to: to });
    if (department) query.set('home_department_id', String(department));
    if (operators.length) query.set('operator_ids', operators.join(','));
    return query.toString();
};

/** «СЗоВ — Служба заботы о водителях» → «СЗоВ» (двойник — work_time_export.short_department). */
export const shortDepartment = (name) => String(name || '').replace(/\s+/g, ' ').trim()
    .split(' — ')[0].split(' – ')[0].split(' - ')[0].trim();

const ruDate = (iso) => String(iso || '').split('-').reverse().join('.');

/** «Время на обзвоне, СЗоВ 01.11.2026 — 16.12.2026.xlsx»; все отделы — без названия. Двойник —
    work_time_export.report_filename. */
export const workTimeFileName = (from, to, department = '') => {
    const short = shortDepartment(department).replace(/[\\/:*?"<>|]/g, ' ').replace(/\s+/g, ' ').trim();
    const period = !to || from === to ? ruDate(from) : `${ruDate(from)} — ${ruDate(to)}`;
    return `Время на обзвоне${short ? `, ${short}` : ''} ${period}.xlsx`;
};
