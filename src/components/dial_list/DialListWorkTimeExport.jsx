import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import FaIcon from '../common/FaIcon';
import { iosBtnGhost, iosBtnPrimary } from '../ui/ios';
import CustomSelect from '../ui/CustomSelect';
import { IosDateRangeCalendar, rangeLabel } from '../ui/DateRangePicker';
import { isoDay, maxDaysLabel } from './callsExport';
import {
    WORK_TIME_MAX_DAYS, clampRange, defaultRange, departmentOptions, operatorOptions, peopleLabel, periodQuery,
    reportPeople, tooLong, workTimeFileName, workTimePresets, workTimeQuery,
} from './workTimeExport';

/*
 * «Время работы» в шапке раздела «Удаленный КЦ» (владелец, 17.12.2026: «сделай так что бы такой же отчет можно было
 * выгрузить на сайте с возможностью выбора отдела и т.д в удаленном кц»). Excel: сколько часов люди отработали на обзвоне
 * — итоги, операторы, по дням, детализация (dial_list/work_time_export.py).
 *
 * Форма — как у соседней «Детализации» (эталон пикера сайта): кнопка раскрывает календарь, под ним «Подтвердить». Здесь
 * ещё «Отдел» и «Сотрудники»: в списках только те, кто звонил в выбранные дни, — сервер отдаёт их на каждый период.
 * Глава «Регионов» выгружает только свою группу, выбирать отдел ей не из чего (ownGroups).
 *
 * Отказ сервера и «никто не звонил» — строкой под кнопкой, а если панель уже закрыли — тостом.
 */

const PANEL_WIDTH = 268; // ширина карточки IosDateRangeCalendar
const EDGE_GAP = 8;
const PRESETS = workTimePresets();
const VIEWS = ['days', 'months'];
const EMPTY_CODE = 'DIAL_LIST_WORK_TIME_EMPTY';
const NOTICE_TONE = { empty: 'text-amber-600', error: 'text-rose-500' };

const failureText = (status, data) => {
    if (status && status < 500 && data?.error) return data.error;
    return status ? 'Сервер не собрал файл — попробуйте ещё раз' : 'Нет связи с сервером — попробуйте ещё раз';
};

/* Список CustomSelect живёт в портале вне панели: щелчок по нему — выбор, а не «мимо», а Esc закрывает сначала его. */
const inPicker = (target) => Boolean(target?.closest?.('[data-picker-panel]'));
const pickerOpen = () => Boolean(document.querySelector('[data-picker-panel]'));

const DialListWorkTimeExport = ({ apiBaseUrl, authHeaders, departmentId, showToast, ownGroups = false }) => {
    const [open, setOpen] = useState(false);
    const [busy, setBusy] = useState(false);
    const [notice, setNotice] = useState(null); // { kind: 'empty' | 'error', text }
    const [range, setRange] = useState(() => defaultRange());
    const [departments, setDepartments] = useState(null); // null — ещё не загружали
    const [loading, setLoading] = useState(false);
    const [firstDay, setFirstDay] = useState('');
    const [department, setDepartment] = useState(null); // { id, name } | null — все
    const [operators, setOperators] = useState([]); // [{ id, name }]; пусто — все
    const [alignRight, setAlignRight] = useState(true);
    const ref = useRef(null);
    const panelRef = useRef(null);
    const openRef = useRef(open);
    openRef.current = open;
    const toastRef = useRef(showToast);
    toastRef.current = showToast;
    // authHeaders — новая функция после обновления токена: запрос берёт последнюю, а не перезапускается из-за неё.
    const headersRef = useRef(authHeaders);
    headersRef.current = authHeaders;

    const long = tooLong(range);

    useEffect(() => {
        if (!open) return undefined;
        const onDown = (event) => {
            if (ref.current && !ref.current.contains(event.target) && !inPicker(event.target)) setOpen(false);
        };
        const onKey = (event) => { if (event.key === 'Escape' && !pickerOpen()) setOpen(false); };
        document.addEventListener('mousedown', onDown);
        // capture: список отделов по Esc закрывается сам, и спросить, был ли он открыт, надо раньше него.
        document.addEventListener('keydown', onKey, true);
        return () => {
            document.removeEventListener('mousedown', onDown);
            document.removeEventListener('keydown', onKey, true);
        };
    }, [open]);

    /* Панель с двумя списками высокая: на телефоне и невысоком окне её низ с «Подтвердить» докручиваем в экран. Во время
       появления панель уменьшена и меряется короче, чем есть, — поэтому ещё раз, когда оно закончилось. */
    const showWhole = () => panelRef.current?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' });

    // Сторону выбираем до первой отрисовки, чтобы панель не прыгала.
    useLayoutEffect(() => {
        if (!open || !ref.current) return;
        const rect = ref.current.getBoundingClientRect();
        setAlignRight(rect.right - PANEL_WIDTH >= EDGE_GAP);
        showWhole();
    }, [open]);

    // Другой отдел раздела — другие люди: прежний выбор к нему не относится.
    useEffect(() => { setDepartments(null); setDepartment(null); setOperators([]); setNotice(null); }, [departmentId]);

    // Кто звонил в выбранные дни. Ответ на прежние дни, пришедший позже, отбрасывает abort.
    useEffect(() => {
        if (!open || long || !range.from) return undefined;
        const request = new AbortController();
        setLoading(true);
        (async () => {
            try {
                const resp = await fetch(
                    `${apiBaseUrl}/api/dial_list/departments/${departmentId}/work_time/options?${periodQuery(range)}`,
                    { credentials: 'include', headers: headersRef.current(), signal: request.signal },
                );
                const data = await resp.json().catch(() => ({}));
                if (request.signal.aborted) return;
                if (!resp.ok) {
                    setDepartments([]);
                    setNotice({ kind: 'error', text: resp.status < 500 && data?.error ? data.error : 'Не удалось загрузить список отделов' });
                    return;
                }
                setDepartments(Array.isArray(data.departments) ? data.departments : []);
                setFirstDay(data.first_day || '');
            } catch {
                if (!request.signal.aborted) {
                    setDepartments(null); // выгрузить всё равно можно — списки просто пустые
                    setNotice({ kind: 'error', text: failureText(0) });
                }
            } finally {
                if (!request.signal.aborted) setLoading(false);
            }
        })();
        return () => request.abort();
    }, [open, range, long, apiBaseUrl, departmentId]);

    const picked = useMemo(() => operators.map((o) => o.id), [operators]);
    const departmentList = useMemo(() => departmentOptions(departments, department), [departments, department]);
    const operatorList = useMemo(
        () => operatorOptions(departments, department?.id || '', operators), [departments, department, operators]);
    const people = reportPeople(departments, department?.id || '', picked);
    const nobody = departments !== null && !loading && people === 0;

    const toggle = () => {
        setNotice(null);
        setOpen((value) => !value);
    };

    const pickRange = (next) => {
        setNotice(null);
        setRange(clampRange(next));
    };

    const pickDepartment = (value) => {
        setNotice(null);
        setOperators([]);
        setDepartment(value ? { id: value, name: departmentList.find((o) => o.value === value)?.label || '' } : null);
    };

    const pickOperators = (values) => {
        setNotice(null);
        setOperators(values.map((id) => ({ id, name: operatorList.find((o) => o.value === id)?.label || id })));
    };

    const tell = (kind, text) => {
        if (openRef.current) setNotice({ kind, text });
        else toastRef.current?.(text, kind === 'empty' ? 'warning' : 'error');
    };

    const download = async () => {
        const { from, to } = range;
        setNotice(null);
        setBusy(true);
        try {
            const query = workTimeQuery({ from, to, department: department?.id || '', operators: picked });
            const resp = await fetch(
                `${apiBaseUrl}/api/dial_list/departments/${departmentId}/work_time/export?${query}`,
                { credentials: 'include', headers: headersRef.current() },
            );
            if (!resp.ok) {
                const data = await resp.json().catch(() => ({}));
                if (data?.code === EMPTY_CODE) tell('empty', `За ${rangeLabel(from, to)} никто не звонил`);
                else tell('error', failureText(resp.status, data));
                return;
            }
            const blob = await resp.blob();
            const url = URL.createObjectURL(blob);
            const link = document.createElement('a');
            link.href = url;
            link.download = workTimeFileName(from, to, department?.name || '');
            document.body.appendChild(link);
            link.click();
            link.remove();
            // Не сразу: часть браузеров ещё читает ссылку после click().
            setTimeout(() => URL.revokeObjectURL(url), 1000);
            setOpen(false);
        } catch {
            tell('error', failureText(0));
        } finally {
            setBusy(false);
        }
    };

    let hint = `${rangeLabel(range.from, range.to)}${departments && !loading ? ` · ${peopleLabel(people)}` : ''}`;
    let hintTone = 'text-slate-400';
    if (long) {
        hint = `Не больше ${maxDaysLabel(WORK_TIME_MAX_DAYS)} — сократите период`;
        hintTone = 'text-rose-500';
    } else if (notice) {
        hint = notice.text;
        hintTone = NOTICE_TONE[notice.kind];
    } else if (nobody) {
        hint = `За ${rangeLabel(range.from, range.to)} никто не звонил`;
        hintTone = NOTICE_TONE.empty;
    }

    return (
        <div ref={ref} className="relative">
            <button
                type="button"
                onClick={toggle}
                aria-expanded={open}
                aria-haspopup="dialog"
                title="Сколько часов отработали на обзвоне, в Excel"
                className={`${iosBtnGhost} ${open ? 'bg-slate-100 text-slate-900' : ''}`}
            >
                <FaIcon className={`fas ${busy && !open ? 'fa-spinner fa-spin' : 'fa-clock'}`} />
                {busy && !open ? 'Готовим…' : 'Время работы'}
            </button>
            {open && (
                <div
                    ref={panelRef}
                    role="dialog"
                    aria-label="Время работы на обзвоне"
                    onAnimationEnd={(event) => { if (event.target === panelRef.current) showWhole(); }}
                    className={`absolute top-full z-[60] mt-2 scroll-mb-4 motion-safe:animate-popover-in ${alignRight ? 'right-0' : 'left-0'}`}
                >
                    <IosDateRangeCalendar
                        from={range.from}
                        to={range.to}
                        min={firstDay}
                        max={isoDay(new Date())}
                        views={VIEWS}
                        presets={PRESETS}
                        onChange={pickRange}
                        footer={(
                            <div className="mt-2.5 space-y-2 border-t border-slate-100 pt-2.5">
                                {!ownGroups && (
                                    <CustomSelect
                                        variant="ios"
                                        ariaLabel="Отдел"
                                        value={department?.id || ''}
                                        options={departmentList}
                                        onChange={(value) => pickDepartment(String(value))}
                                    />
                                )}
                                <CustomSelect
                                    variant="ios"
                                    multiple
                                    searchable
                                    bulkActions
                                    ariaLabel="Сотрудники"
                                    placeholder="Все сотрудники"
                                    searchPlaceholder="Имя сотрудника"
                                    value={picked}
                                    options={operatorList}
                                    onChange={pickOperators}
                                    renderValue={() => (operators.length === 1 ? operators[0].name : peopleLabel(operators.length))}
                                />
                                <button
                                    type="button"
                                    className={`${iosBtnPrimary} w-full`}
                                    disabled={busy || !range.from || long || nobody}
                                    onClick={download}
                                >
                                    <FaIcon className={`fas ${busy ? 'fa-spinner fa-spin' : 'fa-file-excel'}`} />
                                    {busy ? 'Готовим файл…' : 'Подтвердить'}
                                </button>
                                <p role="status" className={`text-center text-[11px] ${hintTone}`}>{hint}</p>
                            </div>
                        )}
                    />
                </div>
            )}
        </div>
    );
};

export default DialListWorkTimeExport;
