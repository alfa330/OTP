import React, { useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { AlertCircle, Loader2 } from 'lucide-react';
import { iosBtnSecondary, iosCard, iosGroupLabel, IosHint, IosSegmented } from '../ui/ios';
import IosDatePicker, { fmtDotted } from '../ui/DatePicker';

/* «Настройки» раздела «ИИ-оценка» — оценки ИИ в качестве оператора (SZOV-7).
 *
 * У отдела своя настройка для звонков и для переписки: «Все оценки ИИ» — каждая
 * оценка ИИ разговора с выбранной даты ложится в «Журнал оценок» оператора и входит
 * в его качество; «Не учитывать» — нет. Перенос делает сервер (call_qa/ai_journal.py):
 * сразу после сохранения, после каждой новой оценки и по расписанию.
 *
 * Менять — администратор и глава отдела (сервер отвечает can_manage); остальным
 * экран только показывает, как отдел настроен. Сохранение — сразу по выбору, как в
 * «Настройках» iOS: отдельной кнопки «Сохранить» у двух переключателей нет. */

const FAMILIES = [
    { key: 'calls', title: 'Звонки' },
    { key: 'chats', title: 'Переписка' },
];

const MODE_OPTIONS = [
    { value: 'all', label: 'Все оценки ИИ' },
    { value: 'none', label: 'Не учитывать' },
];

const HINT = 'Оценка ИИ ложится в «Журнал оценок» оператора: входит в средний балл качества '
    + 'и видна ему в «Моих оценках» с комментариями ИИ. Оспорить её можно обычным запросом '
    + 'на переоценку. План прослушки она не закрывает. Если разговор оценил человек — в качестве '
    + 'его оценка, а исправления модератора в разборе ложатся в оценку ИИ.';

const MONTHS_RU = ['январь', 'февраль', 'март', 'апрель', 'май', 'июнь', 'июль', 'август',
    'сентябрь', 'октябрь', 'ноябрь', 'декабрь'];

const monthLabel = (ym) => {
    const [year, month] = String(ym || '').split('-');
    const name = MONTHS_RU[Number(month) - 1];
    return name ? `${name} ${year}` : String(ym || '');
};

const todayIso = () => {
    const now = new Date();
    const pad = (n) => String(n).padStart(2, '0');
    return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
};

/* Сколько оценок ИИ сейчас в качестве — одной строкой; по месяцам — под «i». */
function FamilyStats({ stats }) {
    const counted = Number(stats?.counted || 0);
    const superseded = Number(stats?.superseded || 0);
    const months = Object.entries(stats?.months || {}).sort(([a], [b]) => (a < b ? 1 : -1));
    if (!counted && !superseded) {
        return <p className="text-[12px] text-slate-400">В качестве пока нет оценок ИИ</p>;
    }
    const byMonth = months
        .map(([month, item]) => `${monthLabel(month)} — ${item.counted || 0}`
            + (item.superseded ? `, переоценено людьми ${item.superseded}` : ''))
        .join('. ');
    return (
        <p className="flex items-center gap-1.5 text-[12px] text-slate-500">
            <span className="tabular-nums">В качестве: {counted}</span>
            {superseded > 0 && <span className="tabular-nums text-slate-400">· переоценено людьми {superseded}</span>}
            {months.length > 0 && <IosHint text={`По месяцам разговоров: ${byMonth}.`} label="По месяцам" align="left" />}
        </p>
    );
}

function FamilyRow({ family, setting, stats, canManage, saving, onSave }) {
    const mode = setting?.mode === 'all' ? 'all' : 'none';
    const since = setting?.since || '';
    return (
        <div className="flex flex-col gap-2 py-3 first:pt-0 last:pb-0 sm:flex-row sm:items-start sm:justify-between">
            <div className="min-w-0 space-y-0.5">
                <p className="text-[14px] font-semibold text-slate-800">{family.title}</p>
                <FamilyStats stats={stats} />
            </div>
            <div className="flex flex-wrap items-center gap-2 sm:justify-end">
                {canManage ? (
                    <IosSegmented value={mode} options={MODE_OPTIONS} slide
                                  ariaLabel={`Оценки ИИ в качестве — ${family.title.toLowerCase()}`}
                                  onChange={(next) => {
                                      if (next !== mode && !saving) onSave(family.key, next, since || todayIso());
                                  }} />
                ) : (
                    <span className="text-[13px] font-medium text-slate-700">
                        {mode === 'all' ? 'Все оценки ИИ' : 'Не учитываются'}
                    </span>
                )}
                {mode === 'all' && (
                    canManage ? (
                        <span className="inline-flex items-center gap-1.5 text-[12.5px] text-slate-500">
                            с
                            <IosDatePicker value={since} max={todayIso()} disabled={saving}
                                           ariaLabel={`С какой даты разговоров — ${family.title.toLowerCase()}`}
                                           onChange={(iso) => { if (iso && iso !== since) onSave(family.key, 'all', iso); }} />
                        </span>
                    ) : (
                        <span className="text-[12.5px] text-slate-500 tabular-nums">с {fmtDotted(since)}</span>
                    )
                )}
                {saving && <Loader2 size={15} className="animate-spin text-slate-400" aria-label="Сохраняю" />}
            </div>
        </div>
    );
}

export default function QualitySettings({ apiBaseUrl, withAccessTokenHeader, department, showToast }) {
    const [data, setData] = useState(null);       // { settings, stats, can_manage }
    const [error, setError] = useState(null);
    const [saving, setSaving] = useState(null);    // семейство, которое сохраняется
    const refreshTimer = useRef(null);
    const headers = () => (withAccessTokenHeader ? withAccessTokenHeader() : {});

    const load = useCallback((signal) => {
        if (!apiBaseUrl) return;
        setError(null);
        axios.get(`${apiBaseUrl}/api/ai-qa/quality-settings`, {
            params: department ? { department } : {}, headers: headers(), signal,
        })
            .then((r) => setData(r.data || {}))
            .catch((e) => {
                if (!axios.isCancel(e)) setError(e?.response?.data?.error || 'Не удалось загрузить настройку');
            });
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [apiBaseUrl, department]);

    useEffect(() => {
        setData(null);
        const controller = new AbortController();
        load(controller.signal);
        return () => { controller.abort(); clearTimeout(refreshTimer.current); };
    }, [load]);

    const save = (family, mode, since) => {
        setSaving(family);
        axios.put(`${apiBaseUrl}/api/ai-qa/quality-settings`,
            { department, family, mode, since }, { headers: headers() })
            .then((r) => {
                setData((current) => ({ ...(current || {}), settings: r.data?.settings || current?.settings }));
                showToast?.(mode === 'all'
                    ? 'Сохранено — оценки ИИ переносятся в качество'
                    : 'Сохранено — оценки ИИ больше не учитываются', 'success');
                // Перенос идёт фоном: числа «в качестве» обновятся через несколько секунд.
                clearTimeout(refreshTimer.current);
                refreshTimer.current = setTimeout(() => load(), 6000);
            })
            .catch((e) => showToast?.(e?.response?.data?.error || 'Не удалось сохранить настройку', 'error'))
            .finally(() => setSaving(null));
    };

    if (error) {
        return (
            <div className={`${iosCard} flex flex-col items-center gap-3 px-6 py-14 text-center`} role="alert">
                <AlertCircle size={26} className="text-rose-500" aria-hidden="true" />
                <p className="text-[13.5px] font-medium text-slate-700">{error}</p>
                <button type="button" onClick={() => load()} className={iosBtnSecondary}>Повторить</button>
            </div>
        );
    }
    if (!data) {
        return (
            <div className={`${iosCard} flex items-center justify-center gap-3 px-6 py-16`} role="status" aria-live="polite">
                <Loader2 size={22} className="animate-spin text-blue-500" aria-hidden="true" />
                <span className="text-[13px] text-slate-500">Загружаю настройку…</span>
            </div>
        );
    }

    const canManage = Boolean(data.can_manage);
    return (
        <section className="space-y-1.5">
            <div className="flex items-center gap-1.5 px-1">
                <span className={iosGroupLabel}>Оценки ИИ в качестве оператора</span>
                <IosHint text={HINT} label="Как это работает" align="left" />
            </div>
            <div className={`${iosCard} divide-y divide-slate-100 px-4 py-3`}>
                {FAMILIES.map((family) => (
                    <FamilyRow key={family.key} family={family}
                               setting={data.settings?.[family.key]} stats={data.stats?.[family.key]}
                               canManage={canManage} saving={saving === family.key}
                               onSave={save} />
                ))}
            </div>
            {!canManage && (
                <p className="px-1 text-[11.5px] text-slate-500">Менять настройку может администратор и глава отдела.</p>
            )}
        </section>
    );
}
