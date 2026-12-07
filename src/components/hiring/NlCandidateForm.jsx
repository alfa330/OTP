import React, { useMemo, useRef, useState } from 'react';
import { FileText, FileUp, Loader2, X } from 'lucide-react';
import { IosModal, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';
import { ErrorNote, FIELD, FIELD_INVALID, Field, FormDate, FormSelect } from '../fixed_assets/fixedAssetsUi';
import {
    RESUME_ACCEPT, candidateBody, candidateDraft, errorText, fieldErrors, fileSize, resumeFileOk,
} from './nonlinearMeta';

/*
 * Резюме вручную (владелец 07.12.2026: «кнопки добавить резюме с возможностью ручного внесения с указанием
 * источника»; «у каждого резюме должна быть ссылка»): ФИО, контакты, источник из своего списка, ссылка на резюме
 * или файл — одно из двух обязательно. Тот же телефон уже есть в вакансии — сервер отвечает 409, форма подсвечивает
 * телефон. Правка резюме — та же форма без файла (файл меняется в карточке резюме); у отклика с hh источник и
 * ссылку не правят.
 */

const ROW2 = { display: 'grid', gap: 12, gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))' };
const TEXTAREA = `${FIELD} min-h-[76px] resize-y leading-snug`;
const FILE_ROW = { display: 'grid', gap: 12, alignItems: 'center', gridTemplateColumns: 'auto minmax(0, 1fr) auto' };

export default function NlCandidateForm({ open, vacancy, candidate = null, meta, today, api, toast, onClose, onSaved }) {
    const editing = Boolean(candidate?.id);
    const fromHh = Boolean(candidate?.hh_topic_id);
    const [draft, setDraft] = useState(() => candidateDraft(candidate, today));
    const [file, setFile] = useState(null);
    const [fields, setFields] = useState({});
    const [error, setError] = useState('');
    const [busy, setBusy] = useState(false);
    const input = useRef(null);
    const maxBytes = meta?.file_max_bytes || 15 * 1024 * 1024;
    const sources = useMemo(() => (meta?.sources || []).map((item) => ({ value: item.code, label: item.label })), [meta]);
    const set = (key, value) => setDraft((prev) => ({ ...prev, [key]: value }));
    const invalid = (key) => Boolean(fields[key]);

    const pick = (event) => {
        const next = event.target.files?.[0] || null;
        event.target.value = '';
        if (!next) return;
        const problem = resumeFileOk(next, maxBytes);
        if (problem) { setFields((prev) => ({ ...prev, file: problem })); return; }
        setFields((prev) => ({ ...prev, file: '', resume_url: '' }));
        setFile(next);
    };

    const save = async () => {
        setBusy(true);
        setError('');
        try {
            const body = candidateBody(draft, { fromHh });
            let response;
            if (editing) {
                response = await api.patch(`/nl/candidates/${candidate.id}`, body);
            } else if (file) {
                const form = new FormData();
                form.append('payload', JSON.stringify(body));
                form.append('file', file);
                response = await api.post(`/nl/vacancies/${vacancy.id}/candidates`, form, { headers: { 'Content-Type': 'multipart/form-data' } });
            } else {
                response = await api.post(`/nl/vacancies/${vacancy.id}/candidates`, body);
            }
            toast(editing ? 'Резюме сохранено' : 'Резюме добавлено', 'success');
            onSaved(response.data);
        } catch (requestError) {
            setFields(fieldErrors(requestError));
            setError(errorText(requestError, 'Резюме не сохранилось'));
        } finally {
            setBusy(false);
        }
    };

    const footer = (
        <div className="flex flex-wrap items-center justify-end gap-2">
            <button type="button" className={iosBtnSecondary} onClick={onClose} disabled={busy}>Отмена</button>
            <button type="button" className={iosBtnPrimary} onClick={save} disabled={busy}>
                {busy && <Loader2 size={15} className="animate-spin" />} {editing ? 'Сохранить' : 'Добавить'}
            </button>
        </div>
    );

    return (
        <IosModal open={open} onClose={onClose} maxWidth="max-w-xl" footer={footer}
                  title={editing ? 'Изменить резюме' : 'Добавить резюме'} subtitle={vacancy?.title}>
            <div className="space-y-3">
                <ErrorNote text={error} />
                <Field label="ФИО" required error={fields.full_name}>
                    <input className={`${FIELD} ${invalid('full_name') ? FIELD_INVALID : ''}`} value={draft.full_name} maxLength={200}
                           autoFocus={!editing} onChange={(event) => set('full_name', event.target.value)} />
                </Field>
                <div style={ROW2}>
                    <Field label="Телефон" error={fields.phone}>
                        <input className={`${FIELD} ${invalid('phone') ? FIELD_INVALID : ''}`} value={draft.phone} inputMode="tel"
                               maxLength={40} placeholder="+7 701 123 45 67" onChange={(event) => set('phone', event.target.value)} />
                    </Field>
                    <Field label="Почта" error={fields.email}>
                        <input className={`${FIELD} ${invalid('email') ? FIELD_INVALID : ''}`} value={draft.email} inputMode="email"
                               maxLength={200} onChange={(event) => set('email', event.target.value)} />
                    </Field>
                </div>
                <div style={ROW2}>
                    {!fromHh && (
                        <Field label="Источник" required error={fields.source}>
                            <FormSelect value={draft.source} options={sources} placeholder="Откуда резюме"
                                        invalid={invalid('source')} onChange={(value) => set('source', value || '')} />
                        </Field>
                    )}
                    <Field label="Город" error={fields.city}>
                        <input className={FIELD} value={draft.city} maxLength={120} onChange={(event) => set('city', event.target.value)} />
                    </Field>
                </div>
                {!fromHh && draft.source === 'other' && (
                    <Field label="Откуда резюме" required error={fields.source_note}>
                        <input className={`${FIELD} ${invalid('source_note') ? FIELD_INVALID : ''}`} value={draft.source_note}
                               maxLength={120} placeholder="Ярмарка вакансий" onChange={(event) => set('source_note', event.target.value)} />
                    </Field>
                )}
                {!fromHh && (
                    <Field label={editing ? 'Ссылка на резюме' : 'Ссылка на резюме или файл'} required={!editing || !candidate?.file}
                           error={fields.resume_url || fields.file}>
                        {file ? (
                            <div className="rounded-2xl bg-slate-100 px-3.5 py-2.5" style={FILE_ROW}>
                                <span className="grid h-9 w-9 place-items-center rounded-xl bg-blue-500 text-white"><FileText size={17} /></span>
                                <span className="min-w-0">
                                    <span className="block truncate text-[14px] font-medium text-slate-900">{file.name}</span>
                                    <span className="block text-[12.5px] text-slate-500">{fileSize(file.size)}</span>
                                </span>
                                <button type="button" onClick={() => setFile(null)} aria-label="Убрать файл"
                                        className="grid h-8 w-8 place-items-center rounded-full text-slate-400 transition hover:bg-slate-200 hover:text-slate-600">
                                    <X size={16} />
                                </button>
                            </div>
                        ) : (
                            <div className="flex items-center gap-2">
                                <input className={`${FIELD} min-w-0 flex-1 ${invalid('resume_url') ? FIELD_INVALID : ''}`} value={draft.resume_url}
                                       inputMode="url" placeholder="https://hh.kz/resume/… или LinkedIn, диск"
                                       onChange={(event) => set('resume_url', event.target.value)} />
                                {!editing && (
                                    <button type="button" onClick={() => input.current?.click()}
                                            className="inline-flex h-[42px] shrink-0 items-center gap-1.5 rounded-xl bg-slate-100 px-3 text-[14px] font-semibold text-slate-700 transition hover:bg-slate-200">
                                        <FileUp size={16} /> Файл
                                    </button>
                                )}
                            </div>
                        )}
                        <input ref={input} type="file" accept={RESUME_ACCEPT} className="hidden" onChange={pick} tabIndex={-1} />
                    </Field>
                )}
                <Field label="Дата отклика" error={fields.received_at}>
                    <FormDate value={draft.received_at} onChange={(value) => set('received_at', value || '')} max={today} />
                </Field>
                <Field label="Комментарий" error={fields.comment}>
                    <textarea className={TEXTAREA} value={draft.comment} maxLength={4000}
                              onChange={(event) => set('comment', event.target.value)} />
                </Field>
            </div>
        </IosModal>
    );
}
