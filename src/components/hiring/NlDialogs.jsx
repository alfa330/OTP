import React, { useEffect, useMemo, useState } from 'react';
import { Check, Loader2, X } from 'lucide-react';
import { IosModal, IosSegmented, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';
import {
    Avatar, ErrorNote, FIELD, FIELD_INVALID, Field, Footnote, FormDate, Group, PersonSelect,
} from '../fixed_assets/fixedAssetsUi';
import { errorText, fieldErrors, probationEnd } from './nonlinearMeta';

/*
 * Окна шагов «Нелинейных вакансий»: отказ кандидату (кто отказал и почему), «Вышел на работу» (дата выхода и конец
 * испытательного срока), закрытие вакансии (только кнопкой — владелец 07.12.2026: «Только кнопкой «Закрыть»») и
 * выдача доступа к вкладке (HRD или суперадмин — «К этому разделу вообще открывает доступ HRD или Суперадмин»).
 */

const TEXTAREA = `${FIELD} min-h-[76px] resize-y leading-snug`;
const DANGER = `${iosBtnPrimary} !bg-rose-600 hover:!bg-rose-700`;
const ROW2 = { display: 'grid', gap: 12, gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))' };

const useAction = (onError) => {
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    const [fields, setFields] = useState({});
    const run = async (request, fallback) => {
        setBusy(true);
        setError('');
        try {
            return await request();
        } catch (requestError) {
            setFields(fieldErrors(requestError));
            setError(errorText(requestError, fallback));
            onError?.(requestError);
            return null;
        } finally {
            setBusy(false);
        }
    };
    return { busy, error, fields, run };
};

/* Список выбора строками, как в «Настройках» iOS: галочка у выбранного. */
const ChoiceList = ({ options, value, onChange, ariaLabel }) => (
    <Group className="overflow-hidden">
        <div role="radiogroup" aria-label={ariaLabel}>
            {options.map((option) => {
                const active = option.value === value;
                return (
                    <button key={option.value} type="button" role="radio" aria-checked={active} onClick={() => onChange(option.value)}
                            className="flex min-h-[44px] w-full items-center justify-between gap-3 px-4 py-2 text-left text-[14px] text-slate-900 transition hover:bg-slate-50">
                        <span>{option.label}</span>
                        {active && <Check size={17} strokeWidth={2.6} className="shrink-0 text-blue-600" />}
                    </button>
                );
            })}
        </div>
    </Group>
);

export function RejectDialog({ open, candidate, meta, api, onClose, onDone }) {
    const [side, setSide] = useState(candidate?.stage === 'offer' ? 'candidate' : 'ours');
    const [reason, setReason] = useState('');
    const [note, setNote] = useState('');
    const { busy, error, fields, run } = useAction();
    const sides = (meta?.reject_sides || []).map((item) => ({ value: item.code, label: item.label }));
    const reasons = useMemo(() => ((meta?.reject_reasons || {})[side] || []).map((item) => ({ value: item.code, label: item.label })),
        [meta, side]);
    useEffect(() => { setReason(''); }, [side]);
    const submit = async () => {
        const data = await run(() => api.post(`/nl/candidates/${candidate.id}/step`, { action: 'reject', side, reason, note }),
            'Отказ не записался');
        if (data) onDone(data.data);
    };
    return (
        <IosModal open={open} onClose={onClose} maxWidth="max-w-md" title="Отказ" subtitle={candidate?.full_name}
                  footer={(
                      <div className="flex justify-end gap-2">
                          <button type="button" className={iosBtnSecondary} onClick={onClose} disabled={busy}>Отмена</button>
                          <button type="button" className={DANGER} onClick={submit} disabled={busy || !reason}>
                              {busy && <Loader2 size={15} className="animate-spin" />} Отказать
                          </button>
                      </div>
                  )}>
            <div className="space-y-3">
                <ErrorNote text={error} />
                <IosSegmented stretch value={side} options={sides} onChange={setSide} ariaLabel="Кто отказал" />
                <ChoiceList options={reasons} value={reason} onChange={setReason} ariaLabel="Причина отказа" />
                {reason && (
                    <Field label={reason === 'other' ? 'Причина своими словами' : 'Комментарий'} required={reason === 'other'}
                           error={fields.note}>
                        <textarea className={`${TEXTAREA} ${fields.note ? FIELD_INVALID : ''}`} value={note} maxLength={1000}
                                  onChange={(event) => setNote(event.target.value)} />
                    </Field>
                )}
            </div>
        </IosModal>
    );
}

export function HiredDialog({ open, candidate, months, today, api, onClose, onDone }) {
    const [start, setStart] = useState(today);
    const [end, setEnd] = useState(() => probationEnd(today, months));
    const [touched, setTouched] = useState(false);
    const { busy, error, fields, run } = useAction();
    const pickStart = (value) => {
        setStart(value || '');
        if (!touched) setEnd(probationEnd(value, months));
    };
    const submit = async () => {
        const data = await run(() => api.post(`/nl/candidates/${candidate.id}/step`,
            { action: 'advance', start_date: start, probation_end: end || null }), 'Выход не записался');
        if (data) onDone(data.data);
    };
    return (
        <IosModal open={open} onClose={onClose} maxWidth="max-w-md" title="Вышел на работу" subtitle={candidate?.full_name}
                  footer={(
                      <div className="flex justify-end gap-2">
                          <button type="button" className={iosBtnSecondary} onClick={onClose} disabled={busy}>Отмена</button>
                          <button type="button" className={iosBtnPrimary} onClick={submit} disabled={busy || !start}>
                              {busy && <Loader2 size={15} className="animate-spin" />} Готово
                          </button>
                      </div>
                  )}>
            <div className="space-y-3">
                <ErrorNote text={error} />
                <div style={ROW2}>
                    <Field label="Дата выхода" required error={fields.start_date}>
                        <FormDate value={start} onChange={pickStart} max={today} invalid={Boolean(fields.start_date)} />
                    </Field>
                    <Field label="Испытательный срок до" error={fields.probation_end}>
                        <FormDate value={end} allowEmpty min={start || undefined} invalid={Boolean(fields.probation_end)}
                                  onChange={(value) => { setTouched(true); setEnd(value || ''); }} placeholder="Без ИС" />
                    </Field>
                </div>
            </div>
        </IosModal>
    );
}

export function CloseDialog({ open, vacancy, today, api, onClose, onDone }) {
    const [day, setDay] = useState(today);
    const [comment, setComment] = useState('');
    const { busy, error, fields, run } = useAction();
    const accepted = vacancy?.numbers?.accepted || [];
    const submit = async () => {
        const data = await run(() => api.post(`/nl/vacancies/${vacancy.id}/status`, { action: 'close', closed_at: day, comment }),
            'Вакансия не закрылась');
        if (data) onDone(data.data);
    };
    return (
        <IosModal open={open} onClose={onClose} maxWidth="max-w-md" title="Закрыть вакансию" subtitle={vacancy?.title}
                  footer={(
                      <div className="flex justify-end gap-2">
                          <button type="button" className={iosBtnSecondary} onClick={onClose} disabled={busy}>Отмена</button>
                          <button type="button" className={iosBtnPrimary} onClick={submit} disabled={busy || !day}>
                              {busy && <Loader2 size={15} className="animate-spin" />} Закрыть вакансию
                          </button>
                      </div>
                  )}>
            <div className="space-y-3">
                <ErrorNote text={error} />
                <Field label="Дата закрытия" required error={fields.closed_at}>
                    <FormDate value={day} onChange={(value) => setDay(value || '')} min={vacancy?.opened_at || undefined} max={today}
                              invalid={Boolean(fields.closed_at)} />
                </Field>
                {accepted.length > 0 ? (
                    <Group>
                        {accepted.map((person) => (
                            <div key={person.id} className="flex items-center gap-3 px-4 py-2.5">
                                <Avatar name={person.full_name} size={32} />
                                <div className="min-w-0 flex-1">
                                    <div className="truncate text-[14px] font-medium text-slate-900">{person.full_name}</div>
                                    <div className="text-[12.5px] text-slate-500">Принят · {person.source}</div>
                                </div>
                            </div>
                        ))}
                    </Group>
                ) : (
                    <Footnote>Никто не принял предложение — вакансия закроется без найма.</Footnote>
                )}
                <Field label="Комментарий" error={fields.comment}>
                    <textarea className={TEXTAREA} value={comment} maxLength={1000} onChange={(event) => setComment(event.target.value)} />
                </Field>
            </div>
        </IosModal>
    );
}

export function AccessSheet({ open, api, toast, people, onClose }) {
    const [data, setData] = useState(null);
    const [pick, setPick] = useState(null);
    const { busy, error, run } = useAction();
    useEffect(() => {
        if (!open) return;
        run(() => api.get('/nl/access'), 'Список не загрузился').then((response) => { if (response) setData(response.data); });
    }, [open]); // eslint-disable-line react-hooks/exhaustive-deps
    const granted = data?.items || [];
    const hrd = data?.hrd || [];
    const exclude = useMemo(() => [...granted.map((row) => row.user_id), ...hrd.map((row) => row.id)], [granted, hrd]);
    const working = useMemo(() => (people || []).filter((person) => !person.fired), [people]);
    const grant = async () => {
        const response = await run(() => api.post('/nl/access', { user_id: pick }), 'Доступ не открылся');
        if (response) {
            setData((prev) => ({ ...(prev || {}), items: response.data.items }));
            setPick(null);
            toast('Доступ открыт', 'success');
        }
    };
    const revoke = async (userId) => {
        const response = await run(() => api.delete(`/nl/access/${userId}`), 'Доступ не закрылся');
        if (response) setData((prev) => ({ ...(prev || {}), items: response.data.items }));
    };
    return (
        <IosModal open={open} onClose={onClose} maxWidth="max-w-lg" title="Доступ к вкладке" subtitle="Нелинейные вакансии">
            <div className="space-y-4">
                <ErrorNote text={error} />
                <div className="flex items-end gap-2">
                    <div className="min-w-0 flex-1">
                        <Field label="Открыть сотруднику">
                            <PersonSelect people={working} value={pick} onChange={setPick} exclude={exclude} placeholder="Выберите сотрудника" />
                        </Field>
                    </div>
                    <button type="button" className={`${iosBtnPrimary} h-[42px] shrink-0`} onClick={grant} disabled={busy || !pick}>
                        Открыть
                    </button>
                </div>
                {granted.length > 0 && (
                    <Group>
                        {granted.map((row) => (
                            <div key={row.user_id} className="flex items-center gap-3 px-4 py-2.5">
                                <Avatar name={row.name} size={32} />
                                <div className="min-w-0 flex-1">
                                    <div className="truncate text-[14px] font-medium text-slate-900">{row.name}</div>
                                    <div className="truncate text-[12.5px] text-slate-500">{row.department_name || '—'}</div>
                                </div>
                                <button type="button" onClick={() => revoke(row.user_id)} disabled={busy} aria-label={`Закрыть доступ: ${row.name}`}
                                        className="grid h-8 w-8 shrink-0 place-items-center rounded-full text-slate-400 transition hover:bg-rose-50 hover:text-rose-600">
                                    <X size={16} />
                                </button>
                            </div>
                        ))}
                    </Group>
                )}
                <Footnote>
                    {hrd.length ? `Всегда видят: ${hrd.map((row) => row.name).join(', ')} (HRD) и суперадмины.` : 'Всегда видят HRD и суперадмины.'}
                </Footnote>
            </div>
        </IosModal>
    );
}
