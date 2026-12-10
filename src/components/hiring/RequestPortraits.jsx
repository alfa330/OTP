import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { ChevronRight, Loader2 } from 'lucide-react';
import { IosModal, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';
import { Loading } from '../hr_office/hrUi';
import { ErrorNote, FIELD, Field, Footnote, Group, GroupTitle, SHEET_BODY, SearchField, StatusWord } from '../fixed_assets/fixedAssetsUi';
import { errorText, filledPortraitCount, portraitFields, portraitGroups } from './requestsMeta';

/*
 * «Шаблоны портретов» (ТЗ 3.1): портрет кандидата линейной должности ведёт руководитель её отдела, HR — любой.
 * Заявка на найм берёт портрет из шаблона выбранной должности (ФТ-2). Список — по отделам; щелчок — правка шаблона
 * вторым уровнем того же окна. Условия, договор и этапы отбора должности ведёт HR в настройках — здесь их нет.
 * Какие должности человеку видны, решает сервер (hr_process/access.py: can_edit_portrait).
 */

const TEXTAREA = `${FIELD} min-h-[72px] resize-y leading-snug`;
// Поиск — когда должностей много (у HR); у главы отдела две-три должности, поле было бы шумом.
const SEARCH_FROM = 8;

export default function RequestPortraits({ open, api, toast, onClose }) {
    const [items, setItems] = useState(null);
    const [error, setError] = useState('');
    const [search, setSearch] = useState('');
    const [editing, setEditing] = useState(null);
    const [draft, setDraft] = useState({});
    const [saving, setSaving] = useState(false);
    const [confirmLeave, setConfirmLeave] = useState(null);

    const load = useCallback(() => api.get('/requests/portraits')
        .then(({ data }) => { setItems(data.items || []); setError(''); })
        .catch((requestError) => setError(errorText(requestError, 'Шаблоны не загрузились'))), [api]);
    useEffect(() => { load(); }, [load]);

    const groups = useMemo(() => portraitGroups(items || [], search), [items, search]);
    const dirty = Boolean(editing) && JSON.stringify(draft) !== JSON.stringify(editing.portrait || {});

    const startEdit = (item) => { setEditing(item); setDraft({ ...(item.portrait || {}) }); setError(''); setConfirmLeave(null); };
    /* Уйти из правки с несохранённым шаблоном — только подтверждением: щелчок мимо окна стирал бы набранное. */
    const leave = (where) => {
        if (dirty && confirmLeave !== where) { setConfirmLeave(where); return; }
        setConfirmLeave(null);
        setEditing(null);
        setError('');
        if (where === 'close') onClose();
    };
    const save = async () => {
        setSaving(true);
        setError('');
        try {
            const { data } = await api.put(`/requests/positions/${editing.id}/portrait`, { portrait: draft });
            setItems((prev) => (prev || []).map((item) => (item.id === data.id ? data : item)));
            toast('Шаблон сохранён — новые заявки возьмут его', 'success');
            setEditing(null);
        } catch (requestError) {
            setError(errorText(requestError, 'Не сохранилось'));
        } finally {
            setSaving(false);
        }
    };

    let footer = null;
    if (editing && confirmLeave) {
        footer = (
            <div className="flex flex-wrap justify-end gap-2">
                <button type="button" className={iosBtnSecondary} onClick={() => setConfirmLeave(null)}>Продолжить</button>
                <button type="button" className={`${iosBtnPrimary} !bg-rose-600 hover:!bg-rose-700`} onClick={() => leave(confirmLeave)}>Не сохранять</button>
            </div>
        );
    } else if (editing) {
        footer = (
            <div className="flex justify-end gap-2">
                <button type="button" className={iosBtnSecondary} onClick={() => leave('back')} disabled={saving}>Назад</button>
                <button type="button" className={iosBtnPrimary} onClick={save} disabled={saving || !dirty}>
                    {saving && <Loader2 size={15} className="animate-spin" />} Сохранить
                </button>
            </div>
        );
    }

    return (
        <IosModal open={open} onClose={() => (editing ? leave('close') : onClose())} onBack={editing ? () => leave('back') : null}
                  maxWidth="max-w-2xl" footer={footer} sizeKey={editing ? 'edit' : 'list'}
                  title={editing ? editing.name : 'Шаблоны портретов'}
                  subtitle={editing ? [editing.department_name, 'портрет кандидата'].filter(Boolean).join(' · ') : 'Портрет кандидата по должностям'}>
            {editing ? (
                <div key="edit" className="space-y-3 motion-safe:animate-push-in">
                    {confirmLeave && <ErrorNote text="Шаблон не сохранён. Уйти без сохранения?" />}
                    <ErrorNote text={error} />
                    <div className={`space-y-3 ${SHEET_BODY}`}>
                        {portraitFields('linear').map((field) => (
                            <Field key={field.key} label={field.label}>
                                <textarea className={TEXTAREA} value={draft[field.key] || ''}
                                          onChange={(event) => setDraft((prev) => ({ ...prev, [field.key]: event.target.value }))} />
                            </Field>
                        ))}
                    </div>
                </div>
            ) : (
                <div key="list" className="space-y-4 motion-safe:animate-pop-in">
                    <ErrorNote text={error} />
                    {!items && !error && <Loading text="Загружаем…" />}
                    {items && items.length >= SEARCH_FROM && (
                        <SearchField value={search} onChange={setSearch} placeholder="Должность или отдел" ariaLabel="Поиск должности" />
                    )}
                    {items && !items.length && (
                        <Footnote>Линейных должностей вашего отдела пока нет — их заводит HR в настройках воронки.</Footnote>
                    )}
                    {groups.map((group) => (
                        <div key={group.key}>
                            <GroupTitle>{group.title}</GroupTitle>
                            <Group>
                                {group.items.map((item) => {
                                    const count = filledPortraitCount(item.portrait);
                                    return (
                                        <button key={item.id} type="button" onClick={() => startEdit(item)}
                                                className="flex w-full items-center gap-3 px-4 py-2.5 text-left transition hover:bg-slate-50">
                                            <div className="min-w-0 flex-1">
                                                <div className="truncate text-[14px] text-slate-900">{item.name}</div>
                                                {count > 0 && <div className="truncate text-[12.5px] text-slate-500">Заполнено полей: {count}</div>}
                                            </div>
                                            {count === 0 && <StatusWord tone="amber">Пустой</StatusWord>}
                                            <ChevronRight size={16} className="shrink-0 text-slate-300" />
                                        </button>
                                    );
                                })}
                            </Group>
                        </div>
                    ))}
                    {items && items.length > 0 && !groups.length && <Footnote>Ничего не нашлось.</Footnote>}
                </div>
            )}
        </IosModal>
    );
}
