import React, { useCallback, useEffect, useState } from 'react';
import { Check, Phone, Plus, RefreshCw, Trash2 } from 'lucide-react';
import CustomSelect from '../ui/CustomSelect';
import IosDatePicker from '../ui/DatePicker';
import { IosHint, IosModal, IosSegmented, IosToggle, iosBtnPrimary, iosBtnSecondary, iosCard } from '../ui/ios';
import {
    GRANT_LABELS, INTEGRATION_LABELS, INTEGRATION_STATE_LABELS, REASON_KIND_LABELS, SOURCE_COLORS, SOURCE_COLOR_CODES,
    currentMonth, errorOf, fullDate, shortTime, sourceRequestBody, sourceTone,
} from './hiringMeta';
import {
    ConfirmDialog, DATE_TRIGGER, Empty, FIELD, Group, Label, Loading, MonthSwitch, Pill, TOOLBAR_BTN, TOOLBAR_BTN_PRIMARY,
} from './hiringUi';
import { HhIntegration } from './HhIntegration';
import { WhatsAppIntegration } from './WhatsAppPanel';
import { ApprovalSection, PlanSheet, PositionSheet, positionSummary } from './RequestSettings';
import RequestDirectories from './RequestDirectories';
import { ITEM_KIND_LABELS, MONTHLY_STATUS_LABELS, MONTHLY_STATUS_TONE, fteText } from './requestsMeta';

/*
 * Вкладка «Настройки» — руководитель рекрутинга (ТЗ 2: «настраивать справочники»):
 *   рекрутеры   кому раздел выдан и кем (штатный, удалённый, руководитель);
 *   источники   контактов и откликов (ТЗ 5) с цветом — каналы слиты с ними (владелец 20.11.2026: «понятие Канал
 *               надо убрать и всё запихать в источник… выбрать цвет прямо в источниках»);
 *   вакансии    куда идёт найм, есть ли собеседование в офисе (ТЗ 4.2);
 *   причины     отказа и отсева по инициаторам (ТЗ 6.2, 6.3), не трогают закрытые карточки;
 *   план        месячные задачи на найм в FTE (ТЗ 1.2, 3);
 * Группы на обучение — своей вкладкой раздела (GroupsTab.jsx): их ведёт и тренер (владелец 18.11.2026).
 *   интеграции  OLX, вебхук площадок — состояние и запуск вручную; HeadHunter — мост hh.kz на шлюзе и какие вакансии
 *               hh переносить (HhIntegration.jsx); номер WhatsApp найма — состояние сервиса на шлюзе, привязка по QR
 *               (WhatsAppPanel.jsx).
 *
 * Формы добавления — за кнопкой «Добавить» (окно), а не постоянной полосой полей над списком:
 * справочник читают чаще, чем пополняют. Подтверждения — окнами раздела, не системными.
 */

const SECTIONS = [
    { value: 'people', label: 'Рекрутеры' },
    { value: 'sources', label: 'Источники' },
    { value: 'vacancies', label: 'Вакансии' },
    { value: 'reasons', label: 'Причины' },
    { value: 'plans', label: 'План найма' },
    { value: 'integrations', label: 'Интеграции' },
];

const PLATFORM_LABELS = { webhook: 'вебхук', hh: 'мост hh.kz', olx: 'робот OLX', whatsapp: 'номер WhatsApp', form: 'анкета по QR' };

const Row = ({ children, muted }) => (
    <li className={`flex items-center gap-3 px-4 py-2.5 ${muted ? 'opacity-50' : ''}`}>{children}</li>
);

/* Панель над списком: слева — что нужно разделу (месяц), справа — «Добавить». */
const Toolbar = ({ children, onAdd, addLabel = 'Добавить' }) => (
    <div className="flex flex-wrap items-center gap-2">
        {children}
        {onAdd && (
            <button type="button" className={`${TOOLBAR_BTN_PRIMARY} ml-auto`} onClick={onAdd}><Plus size={14} /> {addLabel}</button>
        )}
    </div>
);

/* Окно формы добавления: поля — внутри, кнопки — в подвале. */
const FormModal = ({ open, onClose, title, subtitle, children, onSubmit, saving, submitLabel = 'Добавить', maxWidth }) => (
    <IosModal open={open} onClose={onClose} title={title} subtitle={subtitle} maxWidth={maxWidth}
              footer={(
                  <div className="flex justify-end gap-2">
                      <button type="button" className={iosBtnSecondary} onClick={onClose} disabled={saving}>Отмена</button>
                      <button type="button" className={iosBtnPrimary} onClick={onSubmit} disabled={saving}>{submitLabel}</button>
                  </div>
              )}>
        <div className="space-y-3">{children}</div>
    </IosModal>
);

/* Работающие сотрудники — один раз на вкладку: список в сотни строк, отбор по фамилии
   делает выпадающий список сам. */
const useUsers = (api) => {
    const [users, setUsers] = useState([]);
    useEffect(() => {
        let alive = true;
        api.get('/people/search').then(({ data }) => { if (alive) setUsers(data.items); }).catch(() => {});
        return () => { alive = false; };
    }, [api]);
    return users;
};

/* Одна операция «сохранить» с флагом занятости и тостом об ошибке. */
const useSubmit = (toast, fallback) => {
    const [saving, setSaving] = useState(false);
    const run = async (work) => {
        setSaving(true);
        try {
            await work();
            return true;
        } catch (error) {
            toast(errorOf(error, fallback), 'error');
            return false;
        } finally {
            setSaving(false);
        }
    };
    return [saving, run];
};

/* ─── Линия Binotel рекрутера (владелец 30.10.2026) ─────────────────────── */
/* Рекрутера сажают на свободную линию отдела удалённого КЦ прямо здесь: его iCore Phone
   регистрируется на этой линии, и отклики прозваниваются кнопкой из карточки. Линии и посадку
   даёт тот же сервис, что в разделе «Удаленный КЦ». */
const LineModal = ({ open, onClose, api, toast, person, onDone }) => {
    const [departments, setDepartments] = useState([]);
    const [departmentId, setDepartmentId] = useState('');
    const [lines, setLines] = useState(null);
    const [sipServer, setSipServer] = useState('');
    const [busy, setBusy] = useState('');
    useEffect(() => {
        if (!open) return undefined;
        let alive = true;
        setLines(null);
        api.get('/lines').then(({ data }) => {
            if (!alive) return;
            setDepartments(data.departments || []);
            const preset = person?.line?.department_id || (data.departments?.length === 1 ? data.departments[0].department_id : '');
            setDepartmentId(preset ? String(preset) : '');
        }).catch((error) => toast(errorOf(error, 'Линии не загрузились'), 'error'));
        return () => { alive = false; };
    }, [open, api, person, toast]);
    useEffect(() => {
        if (!open || !departmentId) return undefined;
        let alive = true;
        setLines(null);
        api.get('/lines', { department_id: departmentId }).then(({ data }) => {
            if (!alive) return;
            setLines(data.lines || []);
            setSipServer(data.sip_server || '');
        }).catch((error) => { if (alive) { setLines([]); toast(errorOf(error, 'Линии не загрузились'), 'error'); } });
        return () => { alive = false; };
    }, [open, departmentId, api, toast]);
    const assign = async (line) => {
        setBusy(line.internal_number);
        try {
            const { data } = await api.post(`/people/${person.user_id}/line`, { department_id: Number(departmentId), internal_number: line.internal_number });
            toast(`${person.name} — на линии ${line.internal_number}`, 'success');
            onDone(data);
            onClose();
        } catch (error) {
            toast(errorOf(error, 'Не удалось посадить на линию'), 'error');
        } finally {
            setBusy('');
        }
    };
    const release = async () => {
        setBusy('release');
        try {
            const { data } = await api.delete(`/people/${person.user_id}/line`);
            toast(`${person.name} снят с линии`, 'success');
            onDone(data);
            onClose();
        } catch (error) {
            toast(errorOf(error, 'Не удалось снять с линии'), 'error');
        } finally {
            setBusy('');
        }
    };
    const current = person?.line?.internal_number;
    return (
        <IosModal open={open} onClose={onClose} title={person ? `Линия: ${person.name}` : 'Линия'}
                  subtitle="Свободная линия Binotel отдела удалённого КЦ — для звонков из iCore Phone"
                  footer={(
                      <div className="flex flex-wrap justify-end gap-2">
                          {current && <button type="button" className={iosBtnSecondary} onClick={release} disabled={Boolean(busy)}>Снять с линии {current}</button>}
                          <button type="button" className={iosBtnSecondary} onClick={onClose}>Закрыть</button>
                      </div>
                  )}>
            <div className="space-y-3">
                {departments.length > 1 && (
                    <div>
                        <Label>Отдел удалённого КЦ</Label>
                        <CustomSelect variant="ios" value={departmentId} onChange={setDepartmentId} placeholder="Выберите отдел"
                                      options={departments.map((d) => ({ value: String(d.department_id), label: d.department_name }))} />
                    </div>
                )}
                {departments.length === 0 && <Empty>Отделов удалённого КЦ с линиями нет</Empty>}
                {departmentId && !lines && <Loading text="Спрашиваем линии у Binotel…" />}
                {departmentId && lines && (
                    <div className="overflow-hidden rounded-2xl ring-1 ring-slate-200/60">
                        {sipServer && <div className="bg-slate-50 px-3 py-1.5 font-mono text-[11.5px] text-slate-500">{sipServer}</div>}
                        {lines.length === 0 && <Empty>У отдела нет линий Binotel</Empty>}
                        <ul className="divide-y divide-slate-100">
                            {lines.map((line) => {
                                const mine = line.holder && Number(line.holder.id) === Number(person?.user_id);
                                const taken = line.holder && !mine;
                                return (
                                    <li key={line.internal_number} className="flex items-center gap-3 px-3 py-2">
                                        <span className="w-16 font-mono text-[13.5px] tabular-nums text-slate-900">{line.internal_number}</span>
                                        <Pill tone={line.online ? 'green' : 'slate'}>{line.online ? 'онлайн' : 'офлайн'}</Pill>
                                        <span className="min-w-0 grow truncate text-[12.5px] text-slate-500">
                                            {mine ? 'эта линия у рекрутера' : taken ? `занята: ${line.holder.name}` : 'свободна'}
                                        </span>
                                        {!taken && !mine && (
                                            <button type="button" className={TOOLBAR_BTN} onClick={() => assign(line)} disabled={Boolean(busy)}>
                                                {busy === line.internal_number ? 'Сажаем…' : 'Посадить'}
                                            </button>
                                        )}
                                    </li>
                                );
                            })}
                        </ul>
                    </div>
                )}
            </div>
        </IosModal>
    );
};

/* ─── Рекрутеры ─────────────────────────────────────────────────────────── */
const PeopleSection = ({ api, toast, boot, reloadBoot }) => {
    const [items, setItems] = useState(null);
    const [adding, setAdding] = useState(false);
    const [userId, setUserId] = useState('');
    const [kind, setKind] = useState('staff');
    const [linesAvailable, setLinesAvailable] = useState(false);
    const [linePerson, setLinePerson] = useState(null);
    const [removing, setRemoving] = useState(null);
    const [saving, submit] = useSubmit(toast, 'Не удалось выдать');
    const [removingBusy, submitRemove] = useSubmit(toast, 'Не удалось отключить');
    const users = useUsers(api);
    const load = useCallback(() => api.get('/people').then(({ data }) => { setItems(data.items); setLinesAvailable(Boolean(data.lines_available)); })
        .catch((error) => toast(errorOf(error, 'Не удалось загрузить'), 'error')), [api, toast]);
    useEffect(() => { load(); }, [load]);
    useEffect(() => { if (adding) { setUserId(''); setKind('staff'); } }, [adding]);
    const add = async () => {
        if (!userId) return toast('Выберите сотрудника', 'error');
        const done = await submit(async () => {
            const { data } = await api.post('/people', { user_id: Number(userId), kind });
            setItems(data.items);
            reloadBoot();
            toast('Доступ выдан', 'success');
        });
        if (done) setAdding(false);
        return undefined;
    };
    const remove = async () => {
        const row = removing;
        const done = await submitRemove(async () => {
            const { data } = await api.delete(`/people/${row.user_id}`);
            setItems(data.items);
            reloadBoot();
            toast(data.returned_to_pool ? `Отключено, в пул вернулось ${data.returned_to_pool}` : 'Отключено', 'success');
        });
        if (done) setRemoving(null);
    };
    return (
        <div className="space-y-3">
            <Toolbar onAdd={() => setAdding(true)} addLabel="Выдать доступ" />
            <div className={`${iosCard} overflow-hidden`}>
                {!items ? <Loading text="Загружаем…" /> : items.length === 0 ? <Empty>Выдач ещё нет. Глава и сотрудники отдела HR входят как руководители без выдачи.</Empty> : (
                    <ul className="divide-y divide-slate-100">
                        {items.map((row) => (
                            <Row key={row.user_id} muted={!row.is_active}>
                                <div className="min-w-0 grow basis-0">
                                    <div className="truncate text-[13.5px] font-medium text-slate-900">{row.name}</div>
                                    <div className="truncate text-[12px] text-slate-500">{[row.department_name, `выдан ${shortTime(row.granted_at)}`].filter(Boolean).join(' · ')}</div>
                                </div>
                                {row.line && <Pill tone="green" title={row.line.department_name}>линия {row.line.internal_number}</Pill>}
                                <Pill tone={row.is_active ? 'blue' : 'slate'}>{row.is_active ? GRANT_LABELS[row.kind] : 'Отключён'}</Pill>
                                {row.is_active && linesAvailable && (
                                    <button type="button" className={TOOLBAR_BTN} onClick={() => setLinePerson(row)}>
                                        <Phone size={14} /> {row.line ? 'Линия' : 'На линию'}
                                    </button>
                                )}
                                {row.is_active && <button type="button" className={TOOLBAR_BTN} onClick={() => setRemoving(row)} aria-label="Отключить" title="Отключить"><Trash2 size={14} /></button>}
                            </Row>
                        ))}
                    </ul>
                )}
            </div>
            <FormModal open={adding} onClose={() => setAdding(false)} title="Выдать доступ" subtitle="Сотрудник получит раздел «Воронка найма» в меню"
                       onSubmit={add} saving={saving} submitLabel="Выдать">
                <div>
                    <Label required>Сотрудник</Label>
                    <CustomSelect variant="ios" value={userId} onChange={setUserId} placeholder="Найти сотрудника" searchable
                                  options={users.map((u) => ({ value: String(u.id), label: u.name, meta: u.department_name || '' }))}
                                  searchPlaceholder="Фамилия" invalid={!userId} />
                </div>
                <div>
                    <Label hint="Штатный и удалённый берут карточки и ведут их; удалённый видит телефоны только в своих. Руководитель видит всё и ведёт настройки.">Вид доступа</Label>
                    <IosSegmented stretch value={kind} onChange={setKind} ariaLabel="Вид доступа"
                                  options={(boot.meta.grant_kinds || []).map((g) => ({ value: g.code, label: g.label }))} />
                </div>
            </FormModal>
            <ConfirmDialog open={Boolean(removing)} onClose={() => setRemoving(null)} title="Отключить рекрутера" danger confirmLabel="Отключить" busy={removingBusy}
                           text={removing ? `${removing.name} потеряет раздел, а его открытые карточки вернутся в общий пул.` : ''} onConfirm={remove} />
            <LineModal open={Boolean(linePerson)} onClose={() => setLinePerson(null)} api={api} toast={toast} person={linePerson}
                       onDone={(data) => { setItems(data.items); setLinesAvailable(Boolean(data.lines_available)); }} />
        </div>
    );
};

/* ─── Источники ─────────────────────────────────────────────────────────── */
/* Источник — откуда пришёл кандидат; с 20.11.2026 у него цвет, а каналов отдельно нет (владелец: «понятие Канал
   надо убрать и всё запихать в источник… добавить возможность выбрать цвет прямо в источниках»). Цвет виден на доске
   (группы «Откликов»), в карточке и на рабочем столе. Нажатие на источник — окно с названием и цветом; источник не
   удаляется, а выключается: карточки его помнят. Цвет — из палитры кружками, как у списков «Напоминаний»: любой цвет
   пикером дал бы источники, неотличимые друг от друга и чужие стилю раздела; без цвета — серый. */
const ColorSwatches = ({ value, onChange }) => (
    <div role="radiogroup" aria-label="Цвет источника" className="flex flex-wrap gap-2.5">
        {SOURCE_COLOR_CODES.map((code) => {
            const active = (value || 'gray') === code;
            return (
                <button key={code} type="button" role="radio" aria-checked={active} aria-label={SOURCE_COLORS[code].label}
                        title={SOURCE_COLORS[code].label} onClick={() => onChange(code)}
                        className={`grid h-8 w-8 place-items-center rounded-full ${SOURCE_COLORS[code].dot} transition active:scale-95 ${
                            active ? 'ring-2 ring-slate-400 ring-offset-2' : 'hover:opacity-80'}`}>
                    {active && <Check size={15} strokeWidth={3} className="text-white" />}
                </button>
            );
        })}
    </div>
);

const SOURCE_HINTS = {
    responses: 'Откликнулись сами: площадка, реклама, вручную. Цвет источника виден на доске, в карточке и на рабочем столе — '
        + 'нажмите на источник, чтобы сменить название или цвет. Выключенный источник пропадает из выбора, старые карточки его помнят.',
    contacts: 'Люди из загруженной базы — сами не откликались. Нажмите на источник, чтобы сменить название или цвет.',
};

const SourcesSection = ({ api, toast, boot, reloadBoot }) => {
    const [items, setItems] = useState(boot.dictionaries?.sources || []);
    // null — окно закрыто; {} — новый источник; строка справочника — её правка.
    const [editing, setEditing] = useState(null);
    const [form, setForm] = useState({ name: '', kind: 'responses', color: 'gray' });
    const [saving, submit] = useSubmit(toast, 'Не удалось сохранить');
    useEffect(() => {
        if (editing) setForm({ name: editing.name || '', kind: editing.kind || 'responses', color: editing.color || 'gray' });
    }, [editing]);
    const save = async () => {
        if (!form.name.trim()) return toast('Название пустое', 'error');
        const done = await submit(async () => {
            const body = sourceRequestBody(form, editing);
            const { data } = editing.id ? await api.patch(`/sources/${editing.id}`, body) : await api.post('/sources', body);
            setItems(data.items);
            reloadBoot();
        });
        if (done) setEditing(null);
        return undefined;
    };
    const toggle = async (row) => {
        try {
            const { data } = await api.patch(`/sources/${row.id}`, { is_active: !row.is_active });
            setItems(data.items);
            reloadBoot();
        } catch (error) {
            toast(errorOf(error, 'Не удалось изменить'), 'error');
        }
    };
    return (
        <div className="space-y-3">
            <Toolbar onAdd={() => setEditing({})} />
            {['responses', 'contacts'].map((group) => (
                <Group key={group} title={group === 'contacts' ? 'Источники контактов' : 'Источники откликов'}
                       right={<IosHint align="right" text={SOURCE_HINTS[group]} />}>
                    <div className={`${iosCard} overflow-hidden`}>
                        <ul className="divide-y divide-slate-100">
                            {items.filter((s) => s.kind === group).map((row) => (
                                <Row key={row.id} muted={!row.is_active}>
                                    <button type="button" onClick={() => setEditing(row)}
                                            className="flex min-w-0 grow basis-0 items-center gap-2.5 text-left text-[13.5px] text-slate-900 transition hover:text-blue-700">
                                        <span aria-hidden="true" className={`h-3 w-3 shrink-0 rounded-full ${sourceTone(row.color).dot}`} />
                                        {/* Имя с нулевым базисом: оболочка телефона переносит flex-ряды с gap, и длинное имя
                                            уезжало бы на вторую строку, оставив точку одну. */}
                                        <span className="min-w-0 flex-1 truncate">
                                            {row.name}
                                            {/* Владелец 09.11.2026: пришедших с таргета отмечать сами — отклик WhatsApp по рекламе приходит «Таргетом». */}
                                            {row.code === 'target' && <span className="ml-2 text-[11.5px] text-slate-400">ставится сам откликам WhatsApp с рекламы</span>}
                                            {/* Анкета по QR (IC-373): выключенный источник закрывает приём на странице — так её останавливают. */}
                                            {row.code === 'qr_form' && <span className="ml-2 text-[11.5px] text-slate-400">icorehub.kz/job · выключите — анкета закроет приём</span>}
                                        </span>
                                    </button>
                                    {row.platform && <Pill>{PLATFORM_LABELS[row.platform] || row.platform}</Pill>}
                                    <IosToggle checked={row.is_active} onChange={() => toggle(row)} />
                                </Row>
                            ))}
                        </ul>
                    </div>
                </Group>
            ))}
            <FormModal open={Boolean(editing)} onClose={() => setEditing(null)} title={editing?.id ? 'Источник' : 'Новый источник'}
                       onSubmit={save} saving={saving} submitLabel={editing?.id ? 'Сохранить' : 'Добавить'}>
                <div>
                    <Label required>Название</Label>
                    <input className={FIELD} value={form.name} maxLength={120} placeholder="Например, Instagram"
                           onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))} />
                </div>
                {!editing?.id && (
                    <div>
                        <Label hint="Отклики — откликнулись сами (площадка, реклама, вручную). Контакты — люди из загруженной базы, сами не откликались.">Вид</Label>
                        <IosSegmented stretch value={form.kind} onChange={(kind) => setForm((f) => ({ ...f, kind }))} ariaLabel="Вид источника"
                                      options={[{ value: 'responses', label: 'Отклики' }, { value: 'contacts', label: 'Контакты' }]} />
                    </div>
                )}
                <div>
                    <Label>Цвет</Label>
                    <ColorSwatches value={form.color} onChange={(color) => setForm((f) => ({ ...f, color }))} />
                </div>
            </FormModal>
        </div>
    );
};

/* ─── Вакансии ──────────────────────────────────────────────────────────── */
const VacanciesSection = ({ api, toast, boot, reloadBoot }) => {
    const [items, setItems] = useState(boot.dictionaries?.vacancies || []);
    // Поля должности для заявок на найм (HR-процесс) — только тем, кто ведёт его справочники.
    const positionsOn = Boolean(boot.capabilities?.requests_settings);
    const [positions, setPositions] = useState({});
    const [position, setPosition] = useState(null);
    const [contractTypes, setContractTypes] = useState([]);
    const loadPositions = useCallback(() => {
        if (!positionsOn) return;
        api.get('/requests/positions').then(({ data }) => setPositions(Object.fromEntries((data.items || []).map((row) => [row.id, row]))))
            .catch(() => {});
        api.get('/requests/meta').then(({ data }) => setContractTypes(data.contract_types || [])).catch(() => {});
    }, [api, positionsOn]);
    useEffect(() => { loadPositions(); }, [loadPositions]);
    const openPosition = (row) => setPosition({ ...row, ...(positions[row.id] || {}) });
    const [adding, setAdding] = useState(false);
    const empty = { name: '', department_id: '', office_interview: true };
    const [form, setForm] = useState(empty);
    const [saving, submit] = useSubmit(toast, 'Не удалось добавить');
    const departments = boot.dictionaries?.departments || [];
    useEffect(() => { if (adding) setForm(empty); }, [adding]); // eslint-disable-line react-hooks/exhaustive-deps
    const add = async () => {
        if (!form.name.trim()) return toast('Название пустое', 'error');
        const done = await submit(async () => {
            const { data } = await api.post('/vacancies', { name: form.name.trim(), department_id: form.department_id ? Number(form.department_id) : null, office_interview: form.office_interview });
            setItems(data.items);
            reloadBoot();
        });
        if (done) setAdding(false);
        return undefined;
    };
    const patch = async (row, fields) => {
        try {
            const { data } = await api.patch(`/vacancies/${row.id}`, fields);
            setItems(data.items);
            reloadBoot();
        } catch (error) {
            toast(errorOf(error, 'Не удалось изменить'), 'error');
        }
    };
    return (
        <div className="space-y-3">
            <Toolbar onAdd={() => setAdding(true)} />
            <div className={`${iosCard} overflow-hidden`}>
                {items.length === 0 ? <Empty>Вакансий пока нет</Empty> : (
                    <ul className="divide-y divide-slate-100">
                        {items.map((row) => (
                            <Row key={row.id} muted={!row.is_active}>
                                {/* Вакансия — это и «Должность» HR-процесса: щелчок открывает её условия, портрет и отбор (ФТ-2). */}
                                <button type="button" disabled={!positionsOn} onClick={() => openPosition(row)}
                                        className="min-w-0 grow basis-0 text-left disabled:cursor-default">
                                    <div className="truncate text-[13.5px] text-slate-900">{row.name}</div>
                                    <div className="truncate text-[12px] text-slate-500">{[row.department_name || 'отдел не указан', row.office_interview ? 'собеседование в офисе' : 'без собеседования', positionsOn ? positionSummary(positions[row.id] || {}) : ''].filter(Boolean).join(' · ')}</div>
                                </button>
                                <IosToggle checked={row.is_active} onChange={() => patch(row, { is_active: !row.is_active })} />
                            </Row>
                        ))}
                    </ul>
                )}
            </div>
            <FormModal open={adding} onClose={() => setAdding(false)} title="Новая вакансия" onSubmit={add} saving={saving}>
                <div><Label required>Вакансия / должность</Label><input className={FIELD} value={form.name} onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))} placeholder="Водитель такси" /></div>
                <div>
                    <Label hint="Отдел, куда идёт найм: его руководитель отмечает смены и подтверждает «Отработал 7 дней».">Отдел</Label>
                    <CustomSelect variant="ios" value={form.department_id} onChange={(v) => setForm((f) => ({ ...f, department_id: v }))} placeholder="Не указан" searchable
                                  options={[{ value: '', label: 'Не указан' }, ...departments.map((d) => ({ value: String(d.id), label: d.name }))]} />
                </div>
                <div>
                    <Label hint="Есть — после «В работе» карточка идёт в «Приглашен в офис»; нет — сразу в «Приглашен на обучение».">Собеседование в офисе</Label>
                    <IosSegmented stretch value={form.office_interview ? 'yes' : 'no'} onChange={(v) => setForm((f) => ({ ...f, office_interview: v === 'yes' }))} ariaLabel="Собеседование"
                                  options={[{ value: 'yes', label: 'Есть' }, { value: 'no', label: 'Нет' }]} />
                </div>
            </FormModal>
            {position && (
                <PositionSheet key={position.id} open row={position} api={api} toast={toast} departments={departments} contractTypes={contractTypes}
                               onClose={() => setPosition(null)}
                               onSaved={() => {
                                   setPosition(null);
                                   loadPositions();
                                   // Список вакансий берётся из экрана раздела: после сохранения — свежий (имя, «Действует»).
                                   Promise.resolve(reloadBoot()).then((data) => {
                                       if (data?.dictionaries?.vacancies) setItems(data.dictionaries.vacancies);
                                   });
                               }} />
            )}
        </div>
    );
};

/* ─── Причины ───────────────────────────────────────────────────────────── */
/* Пояснения списков причин под «i». «База hh» (02.12.2026): кнопка «Не подходит» во вкладке «База hh» — по этим причинам
   бот учится отбирать резюме. */
const REASON_HINTS = {
    refusal_ours: 'Отказ ставится до выхода на обучение: кандидат не подошёл нам. Закрытые карточки хранят причину как была.',
    refusal_candidate: 'Отказ ставится до выхода на обучение: не подошли мы. Закрытые карточки хранят причину как была.',
    drop_self: 'Отсев — после выхода на обучение: кандидат ушёл сам. Закрытые карточки хранят причину как была.',
    drop_we: 'Отсев — после выхода на обучение: отчислен нами. Закрытые карточки хранят причину как была.',
    hh_base: 'Кнопка «Не подходит» во вкладке «База hh» — общие причины для всех вакансий. Свои у вакансии руководитель '
        + 'добавляет прямо в окне «Не подходит». По причинам бот учится отбирать резюме; про возраст и пол — можно, но бот '
        + 'на них не учится, они для статистики. Переименованная причина подписывает и старые оценки — статистика не теряется.',
};

const ReasonsSection = ({ api, toast, boot, reloadBoot }) => {
    const [items, setItems] = useState(boot.dictionaries?.reasons || []);
    // Списки — те, что знает сервер (с 02.12.2026 среди них «База hh»); сервер прежний — четыре списка воронки.
    const kinds = boot.meta?.reason_kinds?.length
        ? boot.meta.reason_kinds : Object.entries(REASON_KIND_LABELS).map(([code, label]) => ({ code, label }));
    // Окно причины: новая (без id) или правка — название и «только своими словами».
    const [form, setForm] = useState(null);
    const [saving, submit] = useSubmit(toast, 'Не удалось сохранить');
    const save = async () => {
        if (!form.name.trim()) return toast('Название пустое', 'error');
        const done = await submit(async () => {
            const body = { name: form.name.trim(), requires_comment: form.requires_comment };
            const { data } = form.id
                ? await api.patch(`/reasons/${form.id}`, body)
                : await api.post('/reasons', { ...body, kind: form.kind });
            setItems(data.items);
            reloadBoot();
        });
        if (done) setForm(null);
        return undefined;
    };
    const toggle = async (row) => {
        try {
            const { data } = await api.patch(`/reasons/${row.id}`, { is_active: !row.is_active });
            setItems(data.items);
            reloadBoot();
        } catch (error) {
            toast(errorOf(error, 'Не удалось изменить'), 'error');
        }
    };
    return (
        <div className="space-y-3">
            <Toolbar onAdd={() => setForm({ kind: kinds[0]?.code || 'refusal_ours', name: '', requires_comment: false })} />
            <div className="grid gap-4 md:grid-cols-2">
                {kinds.map(({ code: group, label }) => (
                    <Group key={group} title={label}
                           right={<IosHint align="right" text={`${REASON_HINTS[group] || ''} Выключенная причина пропадает из выбора; щелчок по названию — переименовать.`} />}>
                        <div className={`${iosCard} overflow-hidden`}>
                            <ul className="divide-y divide-slate-100">
                                {items.filter((r) => r.kind === group).map((row) => (
                                    <Row key={row.id} muted={!row.is_active}>
                                        <button type="button" title="Переименовать"
                                                onClick={() => setForm({ id: row.id, kind: row.kind, name: row.name, requires_comment: Boolean(row.requires_comment) })}
                                                className="min-w-0 grow basis-0 text-left text-[13px] text-slate-900 transition hover:text-blue-700">
                                            {row.name}{row.requires_comment ? <span className="ml-1.5 text-[11.5px] text-slate-400">своими словами</span> : null}
                                        </button>
                                        <IosToggle checked={row.is_active} onChange={() => toggle(row)} />
                                    </Row>
                                ))}
                            </ul>
                        </div>
                    </Group>
                ))}
            </div>
            <FormModal open={Boolean(form)} onClose={() => setForm(null)} title={form?.id ? 'Причина' : 'Новая причина'}
                       subtitle={form?.id ? (kinds.find((k) => k.code === form.kind)?.label || '') : ''}
                       onSubmit={save} saving={saving} submitLabel={form?.id ? 'Сохранить' : 'Добавить'}>
                {form && !form.id && (
                    <div>
                        <Label hint="Отказ ставится до выхода на обучение, отсев — после; «База hh» — кнопка «Не подходит» у резюме.">Список</Label>
                        <CustomSelect variant="ios" value={form.kind} onChange={(kind) => setForm((prev) => ({ ...prev, kind }))}
                                      options={kinds.map((k) => ({ value: k.code, label: k.label }))} />
                    </div>
                )}
                {form && (
                    <>
                        <div>
                            <Label required>Причина</Label>
                            <input className={FIELD} value={form.name} maxLength={160}
                                   onChange={(e) => setForm((prev) => ({ ...prev, name: e.target.value }))} />
                        </div>
                        <div className="grid items-center gap-3" style={{ gridTemplateColumns: 'minmax(0, 1fr) auto' }}>
                            <Label hint="Выбрав эту причину, сотрудник обязан дописать комментарий — как у «Другое».">Только со своими словами</Label>
                            <IosToggle checked={form.requires_comment} ariaLabel="Только со своими словами"
                                       onChange={() => setForm((prev) => ({ ...prev, requires_comment: !prev.requires_comment }))} />
                        </div>
                    </>
                )}
            </FormModal>
        </div>
    );
};

/* ─── План найма ────────────────────────────────────────────────────────── */
/* Структура месячной задачи из заявок: «рост 2, перенос 1». */
const planStructure = (row) => (row.from_requests ? Object.entries(row.structure || {}).filter(([, value]) => Number(value) > 0)
    .map(([kind, value]) => `${ITEM_KIND_LABELS[kind] || kind} ${fteText(value)}`).join(', ') : '');
const PLAN_STATUS_CLASS = { blue: 'text-blue-700', violet: 'text-violet-700', green: 'text-emerald-700', amber: 'text-amber-700', rose: 'text-rose-700' };

const PlansSection = ({ api, toast, boot, onOpenRequest }) => {
    const [month, setMonth] = useState(currentMonth);
    const [items, setItems] = useState(null);
    const [openPlan, setOpenPlan] = useState(null);
    // Карточка месячной задачи — только когда сервер знает HR-процесс (фронт выкладывается раньше сервера).
    const planCards = Boolean(boot.capabilities?.requests_settings);
    const [adding, setAdding] = useState(false);
    const [removing, setRemoving] = useState(null);
    const empty = { vacancy_id: '', department_id: '', recruiter_id: '', plan_fte: '', planned_date: '', comment: '' };
    const [form, setForm] = useState(empty);
    const [saving, submit] = useSubmit(toast, 'Не удалось добавить');
    const [removingBusy, submitRemove] = useSubmit(toast, 'Не удалось удалить');
    const departments = boot.dictionaries?.departments || [];
    const vacancies = boot.dictionaries?.vacancies || [];
    const recruiters = boot.dictionaries?.recruiters || [];
    const load = useCallback(() => api.get('/plans', { month }).then(({ data }) => setItems(data.items))
        .catch((error) => toast(errorOf(error, 'Не удалось загрузить'), 'error')), [api, month, toast]);
    useEffect(() => { load(); }, [load]);
    useEffect(() => { if (adding) setForm(empty); }, [adding]); // eslint-disable-line react-hooks/exhaustive-deps
    const add = async () => {
        if (!form.plan_fte || Number(String(form.plan_fte).replace(',', '.')) <= 0) return toast('Укажите план в FTE', 'error');
        const done = await submit(async () => {
            const { data } = await api.post('/plans', { month, vacancy_id: form.vacancy_id ? Number(form.vacancy_id) : null,
                department_id: form.department_id ? Number(form.department_id) : null, recruiter_id: form.recruiter_id ? Number(form.recruiter_id) : null,
                plan_fte: Number(String(form.plan_fte).replace(',', '.')), planned_date: form.planned_date || null, comment: form.comment || null });
            setItems(data.items);
        });
        if (done) setAdding(false);
        return undefined;
    };
    const remove = async () => {
        const row = removing;
        const done = await submitRemove(async () => {
            await api.delete(`/plans/${row.id}`);
            await load();
        });
        if (done) setRemoving(null);
    };
    return (
        <div className="space-y-3">
            <Toolbar onAdd={() => setAdding(true)}>
                <MonthSwitch value={month} onChange={setMonth} />
            </Toolbar>
            <div className={`${iosCard} overflow-hidden`}>
                {!items ? <Loading text="Загружаем…" /> : items.length === 0 ? <Empty>На этот месяц задач нет</Empty> : (
                    <ul className="divide-y divide-slate-100">
                        {items.map((row) => (
                            <Row key={row.id}>
                                {/* Месячная задача (HR-процесс): щелчок — рекрутер, статус, структура и заявки. */}
                                <button type="button" onClick={() => setOpenPlan(row.id)} disabled={!planCards}
                                        className="min-w-0 grow basis-0 text-left disabled:cursor-default">
                                    <div className="truncate text-[13.5px] text-slate-900">{row.vacancy_name || 'Любая вакансия'}{row.department_name ? ` · ${row.department_name}` : ''}</div>
                                    <div className="truncate text-[12px] text-slate-500">{[row.recruiter_name || 'общий план', row.planned_date ? `до ${fullDate(row.planned_date)}` : null, planStructure(row), row.comment].filter(Boolean).join(' · ')}</div>
                                </button>
                                {row.status && row.status !== 'open' && (
                                    <span className={`shrink-0 text-[12.5px] font-semibold ${PLAN_STATUS_CLASS[MONTHLY_STATUS_TONE[row.status]] || 'text-slate-500'}`}>{MONTHLY_STATUS_LABELS[row.status] || row.status}</span>
                                )}
                                <span className="text-[14px] font-semibold tabular-nums text-slate-900">{Number(row.plan_fte)} FTE</span>
                                {!row.from_requests && (
                                    <button type="button" className={TOOLBAR_BTN} onClick={() => setRemoving(row)} aria-label="Удалить" title="Удалить"><Trash2 size={14} /></button>
                                )}
                            </Row>
                        ))}
                    </ul>
                )}
            </div>
            <FormModal open={adding} onClose={() => setAdding(false)} title="Задача на найм" subtitle={`Месячный план в FTE на ${month}`} onSubmit={add} saving={saving}>
                <div className="grid gap-3 sm:grid-cols-2">
                    <div>
                        <Label>Вакансия</Label>
                        <CustomSelect variant="ios" value={form.vacancy_id} onChange={(v) => setForm((f) => ({ ...f, vacancy_id: v }))} placeholder="Любая"
                                      options={[{ value: '', label: 'Любая' }, ...vacancies.map((v) => ({ value: String(v.id), label: v.name }))]} />
                    </div>
                    <div>
                        <Label>Отдел</Label>
                        <CustomSelect variant="ios" value={form.department_id} onChange={(v) => setForm((f) => ({ ...f, department_id: v }))} placeholder="Любой" searchable
                                      options={[{ value: '', label: 'Любой' }, ...departments.map((d) => ({ value: String(d.id), label: d.name }))]} />
                    </div>
                </div>
                <div>
                    <Label hint="Без рекрутера — общий план, его видят все на рабочем столе.">Рекрутер</Label>
                    <CustomSelect variant="ios" value={form.recruiter_id} onChange={(v) => setForm((f) => ({ ...f, recruiter_id: v }))} placeholder="Общий" searchable
                                  options={[{ value: '', label: 'Общий' }, ...recruiters.map((r) => ({ value: String(r.id), label: r.name }))]} />
                </div>
                <div className="grid gap-3 sm:grid-cols-2">
                    <div><Label required hint="План в FTE: каждый «Отработал 7 дней» закрывает 1 FTE.">План, FTE</Label><input className={FIELD} inputMode="decimal" value={form.plan_fte} onChange={(e) => setForm((f) => ({ ...f, plan_fte: e.target.value }))} placeholder="10" /></div>
                    <div><Label hint="Плановая дата закрытия — после неё остаток считается просрочкой SLA.">Срок</Label><IosDatePicker value={form.planned_date} onChange={(v) => setForm((f) => ({ ...f, planned_date: v }))} allowEmpty triggerClassName={DATE_TRIGGER} ariaLabel="Срок" /></div>
                </div>
                <div><Label>Комментарий</Label><input className={FIELD} value={form.comment} onChange={(e) => setForm((f) => ({ ...f, comment: e.target.value }))} /></div>
            </FormModal>
            <ConfirmDialog open={Boolean(removing)} onClose={() => setRemoving(null)} title="Удалить задачу на найм" danger confirmLabel="Удалить" busy={removingBusy}
                           text={removing ? `${removing.vacancy_name || 'Любая вакансия'} · ${Number(removing.plan_fte)} FTE — задача исчезнет с рабочего стола.` : ''} onConfirm={remove} />
            {openPlan && (
                <PlanSheet key={openPlan} open planId={openPlan} api={api} toast={toast} recruiters={recruiters} canManage
                           onClose={() => setOpenPlan(null)} onChanged={load}
                           onOpenRequest={onOpenRequest ? (id) => { setOpenPlan(null); onOpenRequest(id); } : undefined} />
            )}
        </div>
    );
};

/* ─── Интеграции ────────────────────────────────────────────────────────── */
const IntegrationsSection = ({ api, toast, boot }) => {
    const [items, setItems] = useState(boot.integrations || []);
    const [running, setRunning] = useState('');
    // Кабинеты OLX «для найма» (владелец 30.10.2026: кабинеты лидов — таксопарки — к рекрутерам не
    // попадают, для найма подключаются отдельные аккаунты). Пусто — чаты робота в воронку не идут.
    const olxRow = items.find((row) => row.code === 'olx');
    const savedCabinets = olxRow?.settings?.cabinets || [];
    const [cabinets, setCabinets] = useState(savedCabinets);
    const [savingCabinets, setSavingCabinets] = useState(false);
    useEffect(() => {
        let alive = true;
        api.get('/integrations').then(({ data }) => {
            if (!alive) return;
            setItems(data.items);
            setCabinets((data.items.find((row) => row.code === 'olx')?.settings?.cabinets) || []);
        }).catch(() => {});
        return () => { alive = false; };
    }, [api]);
    const cabinetsChanged = JSON.stringify([...cabinets].sort()) !== JSON.stringify([...savedCabinets].sort());
    const saveCabinets = async () => {
        setSavingCabinets(true);
        try {
            const { data } = await api.put('/integrations/olx/settings', { cabinets });
            setItems(data.items);
            toast(cabinets.length ? 'Кабинеты для найма сохранены' : 'Чаты робота OLX в воронку не идут', 'success');
        } catch (error) {
            toast(errorOf(error, 'Не удалось сохранить'), 'error');
        } finally {
            setSavingCabinets(false);
        }
    };
    const run = async (code) => {
        setRunning(code);
        try {
            const { data } = await api.post(`/integrations/${code}/run`);
            setItems(data.items);
            toast(data.received === null ? 'Опрос не удался — смотрите ошибку' : `Получено откликов: ${data.received}`, data.received === null ? 'error' : 'success');
        } catch (error) {
            toast(errorOf(error, 'Опрос не запустился'), 'error');
        } finally {
            setRunning('');
        }
    };
    const hints = {
        olx: 'Раз в 5 минут из журнала робота OLX берутся обращения с номером телефона — только из кабинетов, выбранных здесь как «для найма». Кабинеты лидов (таксопарки) к рекрутерам не попадают.',
        webhook: 'Площадки без API (Kaspi, таргет, лид-формы) присылают отклики на POST /api/hiring/external/responses по ключу партнёра с областью «Отклики в воронку найма» («Сессии → Ключи»).',
    };
    return (
        <div className={`${iosCard} overflow-hidden`}>
            <ul className="divide-y divide-slate-100">
                {items.map((row) => (row.code === 'whatsapp' ? <WhatsAppIntegration key={row.code} api={api} toast={toast} />
                    : row.code === 'hh' ? <HhIntegration key={row.code} row={row} api={api} toast={toast} onItems={setItems}
                                                         vacancies={boot.dictionaries?.vacancies} /> : (
                    <Row key={row.code}>
                        <div className="min-w-0 grow basis-0">
                            <div className="flex items-center gap-2 text-[13.5px] font-medium text-slate-900">
                                {INTEGRATION_LABELS[row.code] || row.code}
                                <Pill tone={row.state === 'ok' ? 'green' : row.state === 'error' ? 'red' : 'slate'}>{INTEGRATION_STATE_LABELS[row.state] || row.state}</Pill>
                                <IosHint text={hints[row.code]} label="Как работает" />
                            </div>
                            {row.code === 'olx' && (
                                <div className="mt-2 flex flex-wrap items-center gap-2">
                                    <div className="w-72">
                                        <CustomSelect variant="ios" multiple value={cabinets} onChange={setCabinets} ariaLabel="Кабинеты OLX для найма"
                                                      placeholder="Кабинеты для найма не выбраны"
                                                      options={(row.cabinets_available || []).map((c) => ({ value: c.code, label: c.title, meta: c.code }))}
                                                      renderValue={(vals) => (vals.length ? `Кабинеты для найма: ${vals.length}` : 'Кабинеты для найма не выбраны')} />
                                    </div>
                                    {cabinetsChanged && (
                                        <button type="button" className={TOOLBAR_BTN_PRIMARY} onClick={saveCabinets} disabled={savingCabinets}>Сохранить</button>
                                    )}
                                </div>
                            )}
                            <div className="mt-0.5 text-[12px] tabular-nums text-slate-500">
                                {[row.last_run_at ? `последний опрос ${shortTime(row.last_run_at)}` : 'ещё не опрашивалась',
                                    row.last_ok_at ? `успешно ${shortTime(row.last_ok_at)}` : null,
                                    `получено всего ${row.received_total}`].filter(Boolean).join(' · ')}
                            </div>
                            {row.last_error && <div className="mt-0.5 text-[12px] text-rose-600">{row.last_error}</div>}
                        </div>
                        {row.code !== 'webhook' && (
                            <button type="button" className={TOOLBAR_BTN} onClick={() => run(row.code)} disabled={running === row.code}>
                                <RefreshCw size={14} className={running === row.code ? 'animate-spin' : ''} /> Опросить
                            </button>
                        )}
                    </Row>
                )))}
            </ul>
        </div>
    );
};

const SettingsTab = ({ api, toast, boot, reloadBoot, onOpenRequest }) => {
    const [section, setSection] = useState('people');
    const shared = { api, toast, boot, reloadBoot };
    // «Согласование» и «Справочники» (HR-процесс): маршрут, согласующие, SLA, договоры, сроки и причины увольнения —
    // тем, кто ведёт справочники HR.
    const sections = boot.capabilities?.requests_settings
        ? [...SECTIONS.slice(0, 5), { value: 'approval', label: 'Согласование' }, { value: 'directories', label: 'Справочники' },
            ...SECTIONS.slice(5)] : SECTIONS;
    return (
        <div className="space-y-3">
            <div className="-mx-1 max-w-full overflow-x-auto px-1 [scrollbar-width:none]">
                <IosSegmented value={section} onChange={setSection} options={sections} ariaLabel="Раздел настроек" />
            </div>
            {section === 'people' && <PeopleSection {...shared} />}
            {section === 'sources' && <SourcesSection {...shared} />}
            {section === 'vacancies' && <VacanciesSection {...shared} />}
            {section === 'reasons' && <ReasonsSection {...shared} />}
            {section === 'plans' && <PlansSection {...shared} onOpenRequest={onOpenRequest} />}
            {section === 'approval' && boot.capabilities?.requests_settings && <ApprovalSection api={api} toast={toast} />}
            {section === 'directories' && boot.capabilities?.requests_settings && <RequestDirectories api={api} toast={toast} />}
            {section === 'integrations' && <IntegrationsSection {...shared} />}
        </div>
    );
};

export default SettingsTab;
