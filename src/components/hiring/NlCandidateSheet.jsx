import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Download, ExternalLink, FileText, FileUp, Link2, Loader2, MoreHorizontal, Pencil } from 'lucide-react';
import { IosMenu, IosModal, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';
import { Loading } from '../hr_office/hrUi';
import { fmtDay, saveBlob } from '../fixed_assets/fixedAssetsMeta';
import {
    ErrorNote, Group, GroupRow, IconCircle, SHEET_BODY, SheetTabs, StatusWord,
} from '../fixed_assets/fixedAssetsUi';
import HhResume from './HhResume';
import { NlPath, copyText } from './nlUi';
import {
    RESUME_ACCEPT, actionLabel, candidateState, errorText, fileSize, linkLabel, menuActions, resumeFileOk, resumeLink, rowButtons,
    safeHref,
} from './nonlinearMeta';

/*
 * Карточка резюме нелинейной вакансии: шапка (кто, где сейчас, путь по шагам) и вкладки — «Резюме» (письмо и полное
 * резюме отклика hh или ссылка и файл), «Данные» (контакты, источник, даты шагов) и «История». Внизу — те же кнопки
 * шага, что в строке: что делать дальше, говорит главная кнопка. Открыли — «новое» гаснет (это делает сервер).
 */

const day = (value) => (value ? String(value).slice(0, 10).split('-').reverse().join('.') : '');
const moment = (value) => {
    const text = String(value || '');
    return text.length >= 16 ? `${day(text)} ${text.slice(11, 16)}` : day(text);
};

export default function NlCandidateSheet({ open, candidateId, api, toast, onClose, onChanged, onEdit, onStep }) {
    const [card, setCard] = useState(null);
    const [loadError, setLoadError] = useState('');
    const [tab, setTab] = useState('resume');
    const [busy, setBusy] = useState('');
    const fileInput = useRef(null);

    const load = useCallback(() => api.get(`/nl/candidates/${candidateId}`)
        .then(({ data }) => { setCard(data); setLoadError(''); })
        .catch((error) => setLoadError(errorText(error, 'Резюме не открылось'))), [api, candidateId]);
    useEffect(() => { load(); }, [load]);

    const replaceCard = (data) => { setCard((prev) => ({ ...(prev || {}), ...data })); onChanged?.(); load(); };
    const download = async () => {
        try {
            saveBlob(await api.blob(`/nl/candidates/${candidateId}/file`), card.file?.name || 'resume');
        } catch (error) {
            toast(errorText(error, 'Файл не скачался'), 'error');
        }
    };
    const upload = async (event) => {
        const file = event.target.files?.[0];
        event.target.value = '';
        if (!file) return;
        const problem = resumeFileOk(file, 15 * 1024 * 1024);
        if (problem) { toast(problem, 'error'); return; }
        setBusy('file');
        try {
            const form = new FormData();
            form.append('file', file);
            const { data } = await api.post(`/nl/candidates/${candidateId}/file`, form, { headers: { 'Content-Type': 'multipart/form-data' } });
            replaceCard(data);
            toast('Файл резюме заменён', 'success');
        } catch (error) {
            toast(errorText(error, 'Файл не загрузился'), 'error');
        } finally {
            setBusy('');
        }
    };
    const copy = async () => {
        const ok = await copyText(resumeLink(window.location.origin, candidateId));
        toast(ok ? 'Ссылка на резюме скопирована' : 'Не удалось скопировать ссылку', ok ? 'success' : 'error');
    };
    const act = (action) => onStep(card, action, replaceCard);

    if (!card) {
        return (
            <IosModal open={open} onClose={onClose} title="Резюме" maxWidth="max-w-2xl">
                {loadError ? <ErrorNote text={loadError} /> : <Loading text="Открываем резюме…" />}
            </IosModal>
        );
    }

    const state = candidateState(card, day);
    const buttons = rowButtons(card);
    const extra = menuActions(card);
    const fromHh = Boolean(card.hh_topic_id);
    // У отклика с hh ссылку на резюме даёт сам блок резюме («на hh») — отдельной строкой её не дублируем.
    const resumeHref = fromHh && (card.hh || []).some((item) => item.resume || item.letter) ? null : safeHref(card.resume_url);
    const footer = (
        <div className="flex flex-wrap items-center justify-end gap-2">
            <span className="mr-auto">
            <IosMenu label="Ещё" align="left" trigger={{ className: iosBtnSecondary, text: <><MoreHorizontal size={16} /> Ещё</> }}
                     items={[
                         { key: 'edit', label: 'Изменить', icon: Pencil, onSelect: () => onEdit(card) },
                         { key: 'link', label: 'Скопировать ссылку', icon: Link2, onSelect: copy },
                         !fromHh && { key: 'file', label: card.file ? 'Заменить файл' : 'Загрузить файл', icon: FileUp,
                             onSelect: () => fileInput.current?.click() },
                         ...extra.map((action, index) => ({ key: action, label: actionLabel(card, action), separatorBefore: index === 0,
                             danger: action === 'reject', onSelect: () => act(action) })),
                     ]} />
            </span>
            {buttons.map((action, index) => (
                <button key={action} type="button" onClick={() => act(action)}
                        className={index === buttons.length - 1 && !['offer_declined', 'probation_failed'].includes(action)
                            ? iosBtnPrimary : iosBtnSecondary}>
                    {actionLabel(card, action)}
                </button>
            ))}
        </div>
    );
    const tabs = [
        { value: 'resume', label: 'Резюме' },
        { value: 'details', label: 'Данные' },
        { value: 'history', label: 'История' },
    ];

    return (
        <IosModal open={open} onClose={onClose} maxWidth="max-w-2xl" footer={footer} sizeKey="candidate"
                  title={card.full_name || 'Без имени'} subtitle={card.vacancy?.title}>
            <div className="space-y-4">
                <div className="space-y-2">
                    <StatusWord tone={state.tone}>{state.text}</StatusWord>
                    <NlPath candidate={card} labels />
                </div>
                <SheetTabs value={tab} onChange={setTab} options={tabs} ariaLabel="Раздел резюме" />
                <input ref={fileInput} type="file" accept={RESUME_ACCEPT} className="hidden" onChange={upload} tabIndex={-1} />
                <div className={SHEET_BODY}>
                    {tab === 'resume' && (
                        <div key="resume" className="space-y-3 motion-safe:animate-fade-in-soft">
                            {(resumeHref || card.file) && (
                                <Group>
                                    {resumeHref && (
                                        <a href={resumeHref} target="_blank" rel="noopener noreferrer"
                                           className="flex items-center gap-3 px-4 py-3 transition hover:bg-slate-50">
                                            <IconCircle icon={ExternalLink} tone="blue" size={34} soft />
                                            <span className="min-w-0 flex-1">
                                                <span className="block text-[14px] font-medium text-slate-900">{fromHh ? 'Резюме на hh.kz' : 'Ссылка на резюме'}</span>
                                                <span className="block truncate text-[12.5px] text-slate-500">{linkLabel(resumeHref)}</span>
                                            </span>
                                        </a>
                                    )}
                                    {card.file && (
                                        <button type="button" onClick={download}
                                                className="flex w-full items-center gap-3 px-4 py-3 text-left transition hover:bg-slate-50">
                                            <IconCircle icon={FileText} tone="violet" size={34} soft />
                                            <span className="min-w-0 flex-1">
                                                <span className="block truncate text-[14px] font-medium text-slate-900">{card.file.name}</span>
                                                <span className="block text-[12.5px] text-slate-500">{fileSize(card.file.size)}</span>
                                            </span>
                                            {busy === 'file' ? <Loader2 size={16} className="animate-spin text-slate-400" /> : <Download size={16} className="text-slate-400" />}
                                        </button>
                                    )}
                                </Group>
                            )}
                            {(card.hh || []).length > 0 && <HhResume responses={card.hh} />}
                            {card.comment && (
                                <Group><GroupRow label="Комментарий" stacked>{card.comment}</GroupRow></Group>
                            )}
                        </div>
                    )}
                    {tab === 'details' && (
                        <div key="details" className="space-y-3 motion-safe:animate-fade-in-soft">
                            <Group>
                                <GroupRow label="Телефон">{card.phone && <a href={`tel:${card.phone.replace(/[^\d+]/g, '')}`} className="text-blue-600">{card.phone}</a>}</GroupRow>
                                <GroupRow label="Почта">{card.email && <a href={`mailto:${card.email}`} className="text-blue-600">{card.email}</a>}</GroupRow>
                                <GroupRow label="Город">{card.city}</GroupRow>
                                <GroupRow label="Источник">{card.source_label}</GroupRow>
                                <GroupRow label="Отклик">{fmtDay(String(card.received_at || '').slice(0, 10))}</GroupRow>
                                <GroupRow label="Добавил">{card.created_by_name}</GroupRow>
                            </Group>
                            <Group>
                                <GroupRow label="Телефонное интервью">{moment(card.phone_at)}</GroupRow>
                                <GroupRow label="Собеседование с HR">{moment(card.hr_at)}</GroupRow>
                                <GroupRow label="Рекомендован руководителю">{moment(card.recommended_at)}</GroupRow>
                                <GroupRow label="Предложение о работе">{moment(card.offer_at)}</GroupRow>
                                <GroupRow label="Ответ на предложение">
                                    {card.offer_answer === 'accepted' ? `Принял ${moment(card.offer_answer_at)}` : card.offer_answer === 'declined' ? 'Отказался' : ''}
                                </GroupRow>
                                <GroupRow label="Дата выхода">{day(card.start_date)}</GroupRow>
                                <GroupRow label="Испытательный срок до">{day(card.probation_end)}</GroupRow>
                                <GroupRow label="Отказ">{card.reject_label}</GroupRow>
                            </Group>
                        </div>
                    )}
                    {tab === 'history' && (
                        <div key="history" className="motion-safe:animate-fade-in-soft">
                            <Group>
                                {(card.history || []).map((event) => (
                                    <div key={event.id} className="px-4 py-2.5">
                                        <div className="text-[14px] text-slate-900">{event.body}</div>
                                        <div className="mt-0.5 text-[12.5px] tabular-nums text-slate-500">
                                            {moment(event.at)}{event.author_name ? ` · ${event.author_name}` : ''}
                                        </div>
                                    </div>
                                ))}
                            </Group>
                        </div>
                    )}
                </div>
            </div>
        </IosModal>
    );
}
