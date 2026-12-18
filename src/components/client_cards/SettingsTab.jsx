/* Настройки раздела «Карточка клиента» — руководителю отдела (задача #335, п. 3, 5, 6, 9).
 *
 *   Карточка в телефоне   включить операторам, каким группам, время постобработки
 *   Причины обращений     дерево «основная причина → подтема → подтема подтемы…», которое видит оператор;
 *                         у водителей, клиентов и третьих лиц оно своё
 *   Отделы для запросов   отделы-получатели (IC-370): люди отдела, сроки, пауза срока, типы запросов
 *                         со своими полями; Telegram-группа — по желанию
 *   Статусы и доступ      кто из руководства видит все запросы, свои названия статусов (IC-370)
 *   Алерты                когда писать руководителю о росте обращений и куда
 *
 * Каждая правка сохраняется сразу — отдельной кнопки «Сохранить» на весь экран нет: настройки
 * независимы, и общая кнопка заставляла бы помнить, что именно ещё не записано.
 * Пояснения — под «i» у подписи, а не строкой под полем: они нужны один раз. «i» — общий InfoHint
 * портала: его пузырёк не режется краем карточки.
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
    ArrowDown, ArrowUp, Check, ChevronDown, Eye, EyeOff, Loader2, Pencil, Plus, Send, Trash2,
} from 'lucide-react';

import InfoHint from '../common/InfoHint';
import CustomSelect from '../ui/CustomSelect';
import { IosBadge, IosSegmented, IosToggle, iosBtnGhost, iosBtnSecondary, iosCard, iosGroupLabel, iosInput } from '../ui/ios';
import TypeEditor, { SlaInput } from './TypeEditor';
import { TezLinksSettings } from './TezLinks';
import {
    AUDIENCES, audienceLabel, categoriesOfDirection, errorText, fmtMinutes, fmtWhen, pickedNames, reasonLinkOptions,
    reasonsOfAudience,
} from './cardRules';

const Section = ({ title, hint = '', right = null, children }) => (
    <section className="space-y-1.5">
        <div className="flex items-center justify-between gap-2">
            <div className={`${iosGroupLabel} flex items-center`}>
                <span>{title}</span>
                {hint && <InfoHint side="left" className="ml-1.5 align-middle" text={hint} />}
            </div>
            {right}
        </div>
        <div className={`${iosCard} divide-y divide-slate-100`}>{children}</div>
    </section>
);

const Line = ({ label, hint = '', children }) => (
    <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-3">
        <div className="min-w-0 text-[13.5px] text-slate-800">
            <span>{label}</span>
            {hint && <InfoHint side="left" className="ml-1.5 align-middle" text={hint} />}
        </div>
        <div className="flex min-w-0 items-center gap-2">{children}</div>
    </div>
);

/* Число, которое сохраняется, когда поле покинули или нажали Enter: запрос на каждую цифру ни к чему. */
function NumberField({ value, onCommit, min, max, step = 1, suffix = '', width = 'w-20', ariaLabel }) {
    const [text, setText] = useState(String(value));
    const [seen, setSeen] = useState(value);
    if (seen !== value) { setSeen(value); setText(String(value)); }
    const commit = () => {
        const number = Number(String(text).replace(',', '.'));
        if (!Number.isFinite(number)) { setText(String(value)); return; }
        const clamped = Math.max(min, Math.min(max, number));
        setText(String(clamped));
        if (clamped !== value) onCommit(clamped);
    };
    return (
        <span className="flex items-center gap-1.5">
            <input value={text} onChange={(event) => setText(event.target.value)} onBlur={commit} inputMode="decimal"
                   onKeyDown={(event) => { if (event.key === 'Enter') event.currentTarget.blur(); }}
                   step={step} aria-label={ariaLabel} className={`${iosInput} ${width} py-1.5 text-right tabular-nums`} />
            {suffix && <span className="text-[12.5px] text-slate-500">{suffix}</span>}
        </span>
    );
}

// Отступ уровня в дереве причин: подтема стоит под своей причиной.
const LEVEL_INDENT = 24;
const levelPad = (depth) => ({ paddingLeft: 12 + depth * LEVEL_INDENT });

/* Строка справочника: название (правится на месте), порядок, скрыть, удалить.
   depth — уровень в дереве причин: 0 — основная причина. */
function NameRow({ item, busy, depth = 0, first, last, onRename, onMove, onToggle, onDelete, children = null }) {
    const [editing, setEditing] = useState(false);
    const [text, setText] = useState(item.title);
    const save = () => {
        const next = text.trim();
        setEditing(false);
        if (next && next !== item.title) onRename(next); else setText(item.title);
    };
    const iconBtn = 'grid h-7 w-7 shrink-0 place-items-center rounded-lg text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 disabled:opacity-30';
    return (
        <div className="flex items-center gap-1.5 py-2 pr-2" style={levelPad(depth)}>
            {children}
            {editing ? (
                <input value={text} autoFocus onChange={(event) => setText(event.target.value)} onBlur={save}
                       onKeyDown={(event) => {
                           if (event.key === 'Enter') save();
                           if (event.key === 'Escape') { setText(item.title); setEditing(false); }
                       }}
                       className={`${iosInput} min-w-0 flex-1 py-1.5`} aria-label="Название" />
            ) : (
                <span className={`min-w-0 flex-1 truncate text-[13.5px] ${item.is_active ? (depth ? 'text-slate-700' : 'font-medium text-slate-900') : 'text-slate-400 line-through'}`}>
                    {item.title}
                </span>
            )}
            {!item.is_active && <IosBadge>Скрыта</IosBadge>}
            <button type="button" className={iconBtn} disabled={busy} onClick={() => setEditing(true)} aria-label={`Переименовать «${item.title}»`} title="Переименовать">
                <Pencil size={13} />
            </button>
            <button type="button" className={iconBtn} disabled={busy || first} onClick={() => onMove(-1)} aria-label="Выше" title="Выше"><ArrowUp size={14} /></button>
            <button type="button" className={iconBtn} disabled={busy || last} onClick={() => onMove(1)} aria-label="Ниже" title="Ниже"><ArrowDown size={14} /></button>
            <button type="button" className={iconBtn} disabled={busy} onClick={onToggle}
                    aria-label={item.is_active ? 'Скрыть от операторов' : 'Показать операторам'}
                    title={item.is_active ? 'Скрыть от операторов' : 'Показать операторам'}>
                {item.is_active ? <Eye size={14} /> : <EyeOff size={14} />}
            </button>
            {/* С обращениями причину удалить нельзя — только скрыть: отчёт за прошлые месяцы потерял бы строки. */}
            <button type="button" className={`${iconBtn} hover:!bg-rose-50 hover:!text-rose-600`} disabled={busy || item.used > 0}
                    onClick={onDelete} aria-label={`Удалить «${item.title}»`}
                    title={item.used > 0 ? `По причине или её подтемам есть обращения (${item.used}) — её можно только скрыть`
                        : item.children?.length ? 'Удалить вместе с подтемами' : 'Удалить'}>
                <Trash2 size={13} />
            </button>
        </div>
    );
}

/* Поле «новая причина», «новая подтема», «новый отдел» — сохраняется само (владелец, 18.12.2026: «пока не
   пропишешь нужную тему и не нажмешь + новый, он не сохраняется… чтобы все сохранялось автоматом»): по Enter
   и когда поле покинули — кликом в другое место, в соседнюю ветку, на другую вкладку. Кнопки «Добавить» нет,
   как нет «Сохранить» у остальных настроек. Поле сразу пустеет под следующее название; не сохранилось —
   текст возвращается в поле, а ошибка — тостом. Если в этот миг сохраняется другое, набранное ждёт и уходит
   следом. Вставленный список — по строке на название. */
const SAVED_MARK_MS = 2000;

export function AddLine({ placeholder, busy, onAdd, depth = 0 }) {
    const [text, setText] = useState('');
    // '' | 'saving' | 'saved' — отметка справа: что набранное записано.
    const [status, setStatus] = useState('');
    const latest = useRef('');
    latest.current = text;
    const sending = useRef(false);
    const queued = useRef(false);
    const savedTimer = useRef(null);
    useEffect(() => () => clearTimeout(savedTimer.current), []);
    const submit = () => {
        const raw = latest.current;
        const titles = raw.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
        if (!titles.length || sending.current) return;
        // Идёт другое сохранение (раздел пишет по одному) — отправить, как только оно кончится.
        if (busy) { queued.current = true; return; }
        queued.current = false;
        sending.current = true;
        clearTimeout(savedTimer.current);
        setStatus('saving');
        setText('');
        Promise.resolve(onAdd(titles)).then((ok) => {
            if (ok) {
                setStatus('saved');
                savedTimer.current = setTimeout(() => setStatus(''), SAVED_MARK_MS);
                return;
            }
            setStatus('');
            // Не записалось: набранное — обратно в поле, ничего не теряется.
            setText((now) => (now.trim() ? `${raw}\n${now}` : raw));
        }, () => {
            setStatus('');
            setText((now) => (now.trim() ? `${raw}\n${now}` : raw));
        }).finally(() => { sending.current = false; });
    };
    useEffect(() => {
        if (!busy && queued.current) submit();
    });
    return (
        <div className="py-2 pr-3" style={levelPad(depth)} data-add-line="">
            {/* Поле — во всю ширину, как строки над ним; отметка «Сохраняем… / Сохранено» — внутри поля у
                правого края, на месте прежней кнопки: ряд не прыгает и не обрывается раньше края карточки. */}
            <div className="relative">
                <textarea value={text} rows={1} onChange={(event) => setText(event.target.value)} placeholder={placeholder}
                          aria-label={placeholder} onBlur={submit}
                          onKeyDown={(event) => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); submit(); } }}
                          className={`${iosInput} block min-h-[36px] w-full resize-none py-1.5 pr-28`} />
                <span className={`pointer-events-none absolute right-3 top-0 flex h-9 items-center gap-1 text-[12px] ${
                    status === 'saved' ? 'text-emerald-600' : 'text-slate-400'}`} role="status" aria-live="polite">
                    {status === 'saving' && <><Loader2 size={13} className="animate-spin" aria-hidden="true" /> Сохраняем…</>}
                    {status === 'saved' && <><Check size={13} aria-hidden="true" /> Сохранено</>}
                </span>
            </div>
        </div>
    );
}

/* Причина со своей веткой в редакторе: строка, под ней — подтемы и поле «новая подтема».
   Подтема добавляется под причину любого уровня, пока не достигнут потолок глубины
   (maxDepth уровней; на последнем раскрывать нечего). */
function ReasonNode({ node, siblings, index, depth, parentId, maxDepth, busy, opened, onOpen, actions }) {
    const children = node.children || [];
    const canNest = depth + 1 < maxDepth;
    const open = canNest && opened.has(node.id);
    return (
        <div>
            <NameRow item={node} depth={depth} busy={busy} first={index === 0} last={index === siblings.length - 1}
                     onRename={(title) => actions.update(node.id, { title })}
                     onMove={(delta) => actions.move(siblings, index, delta, parentId)}
                     onToggle={() => actions.update(node.id, { is_active: !node.is_active })}
                     onDelete={() => actions.remove(node.id)}>
                {canNest && (
                    <button type="button" onClick={() => onOpen(node.id)} aria-expanded={open}
                            aria-label={`Подтемы причины «${node.title}»`}
                            className="flex h-7 shrink-0 items-center gap-1 rounded-lg px-1.5 text-[12px] tabular-nums text-slate-500 hover:bg-slate-100">
                        <ChevronDown size={14} className={`transition-transform ${open ? 'rotate-180' : ''}`} />
                        {children.length}
                    </button>
                )}
            </NameRow>
            {open && (
                <div className="border-t border-slate-100 bg-slate-50/60">
                    {children.map((child, childIndex) => (
                        <ReasonNode key={child.id} node={child} siblings={children} index={childIndex} depth={depth + 1}
                                    parentId={node.id} maxDepth={maxDepth} busy={busy} opened={opened} onOpen={onOpen}
                                    actions={actions} />
                    ))}
                    <AddLine depth={depth + 1} placeholder={`Новая подтема в «${node.title}»`} busy={busy}
                             onAdd={(titles) => actions.add(node.id, titles)} />
                </div>
            )}
        </div>
    );
}

const WINDOW_OPTIONS = [
    { value: 30, label: '30 мин' }, { value: 60, label: '1 час' }, { value: 120, label: '2 часа' }, { value: 180, label: '3 часа' },
];

export default function SettingsTab({ api, boot, toast, onBoot, onReload }) {
    const departmentId = boot.department_id;
    const settings = boot.settings;
    const [busy, setBusy] = useState('');
    // Весь штат для выбора людей отдела-получателя — один раз, когда раскрыли первый отдел.
    const [people, setPeople] = useState(null);
    const [expanded, setExpanded] = useState(() => new Set());
    const [typeEditor, setTypeEditor] = useState(null);
    // «Ветки причин» отделов и типов — все узлы дерева полными путями.
    const reasonOptions = useMemo(() => reasonLinkOptions(boot.categories || []), [boot.categories]);
    useEffect(() => {
        if (!expanded.size || people) return;
        api.people().then(({ data }) => setPeople(Array.isArray(data.items) ? data.items : []))
            .catch((error) => { toast(errorText(error, 'Список сотрудников не загрузился'), 'error'); setPeople([]); });
    }, [expanded, people, api, toast]);
    // Раскрытые ветки дерева причин: в редакторе их может быть открыто несколько сразу.
    const [opened, setOpened] = useState(() => new Set());
    // Чьи причины открыты в редакторе: у водителей, клиентов и третьих лиц свои ветки.
    const [audience, setAudience] = useState(AUDIENCES[0].value);
    // У причин исходящих звонков (18.12.2026) — свой выбор ветки.
    const [outAudience, setOutAudience] = useState(AUDIENCES[0].value);
    const [provideId, setProvideId] = useState('');

    const run = async (name, work, apply) => {
        if (busy) return false;
        setBusy(name);
        try {
            const { data } = await work();
            if (apply) onBoot(apply(data));
            return data || true;
        } catch (error) {
            toast(errorText(error), 'error');
            return false;
        } finally {
            setBusy('');
        }
    };
    const patch = (body) => run('settings', () => api.saveSettings({ department_id: departmentId, ...body }),
        (data) => ({ settings: data.settings, ...(data.request_stages ? { request_stages: data.request_stages } : {}) }));
    const categoriesApply = (data) => ({ categories: data.categories });
    const destinationsApply = (data) => ({ destinations: data.destinations });

    const move = (list, index, delta, parentId) => {
        const next = [...list];
        const target = index + delta;
        if (target < 0 || target >= next.length) return;
        [next[index], next[target]] = [next[target], next[index]];
        run('reorder', () => api.reorderCategories({ department_id: departmentId, parent_id: parentId, ids: next.map((item) => item.id) }),
            categoriesApply);
    };

    const toggleOpened = (id) => setOpened((prev) => {
        const next = new Set(prev);
        if (next.has(id)) next.delete(id); else next.add(id);
        return next;
    });
    const reasonActions = {
        update: (id, body) => run('category', () => api.updateCategory(id, body), categoriesApply),
        remove: (id) => run('category', () => api.deleteCategory(id), categoriesApply),
        add: (parentId, titles) => run('category', () => api.createCategory(
            { department_id: departmentId, parent_id: parentId, titles }), categoriesApply),
        move,
    };
    const reasonDepth = boot.limits?.category_depth || 5;
    // Входящие и исходящие звонки — свои деревья причин (18.12.2026), двумя блоками, без переключения.
    const inCategories = categoriesOfDirection(boot.categories, 'in', { fallback: false });
    const outCategories = categoriesOfDirection(boot.categories, 'out', { fallback: false });
    // Причины исходящих — только у сервера, который их понимает (поле directions в boot): сайт выходит
    // раньше сервера, старый записал бы исходящую причину во входящие.
    const directionsOn = Array.isArray(boot.directions);

    const chatOptions = [{ value: '', label: 'Группа не выбрана' },
        ...(boot.chats || []).map((chat) => ({ value: String(chat.chat_id), label: chat.title }))];
    const groupOptions = (boot.groups || []).map((group) => ({ value: String(group.id), label: group.name }));
    const alerts = settings.alerts;
    const head = boot.head;
    const provideOptions = (boot.all_departments || []).filter((item) => !item.provided)
        .map((item) => ({ value: String(item.id), label: item.name }));

    // «Причины обращений» — и у ООЗ, которой открыта только эта часть настроек (17.12.2026).
    const reasonTree = (direction, tree, who, setWho) => {
        const reasons = reasonsOfAudience(tree, who);
        return (
            <>
                {direction === 'out' && !tree.length && (
                    <p className="px-1 text-[12.5px] text-slate-500">
                        Причин исходящих звонков ещё нет — пока карточка исходящего звонка показывает причины входящих.
                    </p>
                )}
                {reasons.map((category, index) => (
                    <ReasonNode key={category.id} node={category} siblings={reasons} index={index} depth={0}
                                parentId={null} maxDepth={reasonDepth} busy={Boolean(busy)} opened={opened}
                                onOpen={toggleOpened} actions={reasonActions} />
                ))}
                <AddLine key={`${direction}:${who}`} busy={Boolean(busy)}
                         placeholder={`Новая основная причина ${AUDIENCES.find((item) => item.value === who)?.whose}${direction === 'out' ? ' для исходящих звонков' : ''} — или вставьте список, по строке на причину`}
                         onAdd={(titles) => run('category', () => api.createCategory({ department_id: departmentId, audience: who, direction, titles }), categoriesApply)} />
            </>
        );
    };
    const reasonsSection = (
        <>
        {/* ── Причины обращений: входящие и исходящие звонки ─────────────── */}
        <Section title={directionsOn ? 'Причины входящих звонков' : 'Причины обращений'}
                 hint={`У водителей, клиентов и третьих лиц свои причины — переключатель справа. Оператор видит причины того, чей аккаунт выбран в карточке; если звонит не сам водитель или клиент, переключает на «Третье лицо»; если отмечено «Аккаунта нет», сам называет, кто звонит. Причины — дерево: основная причина (например, «Запрос», «Консультация», «Жалоба», «Предложение») → подтема → подтема подтемы, до ${reasonDepth} уровней; оператор выбирает последний уровень своей ветки. По причинам строятся отчёт и алерты. Скрытую причину оператор не видит вместе с её подтемами, но в прошлых обращениях она остаётся.`}
                 right={<IosSegmented size="xs" value={audience} options={AUDIENCES} onChange={setAudience} ariaLabel="Чьи причины" />}>
            {reasonTree('in', inCategories, audience, setAudience)}
        </Section>
        {directionsOn && (
        <Section title="Причины исходящих звонков"
                 hint="Своё дерево причин для исходящих звонков: карточка исходящего звонка в iCORE Phone показывает его, а пока оно пустое — причины входящих. Устроено так же: у водителей, клиентов и третьих лиц свои причины, основная причина → подтемы. Запросы по исходящим звонкам помечены «Исход», а в списках и отчётах их отбирает фильтр «Исходящие»."
                 right={<IosSegmented size="xs" value={outAudience} options={AUDIENCES} onChange={setOutAudience} ariaLabel="Чьи причины исходящих звонков" />}>
            {reasonTree('out', outCategories, outAudience, setOutAudience)}
        </Section>
        )}
        </>
    );
    // Правит только причины (ООЗ): остальные настройки отдела ему не открыты — их и не показываем.
    if (!boot.can_settings && boot.can_categories) {
        return <div className="w-full max-w-5xl space-y-5">{reasonsSection}</div>;
    }

    return (
        // На всю ширину (владелец, 13.11.2026). Одна колонка растянула бы подпись и её поле по
        // разным краям экрана, поэтому на широком экране колонок две: слева — что видит оператор
        // (карточка и причины), справа — куда уходят запросы и алерты.
        <div className="grid w-full grid-cols-1 items-start gap-5 xl:grid-cols-2">
            <div className="min-w-0 space-y-5">
            {/* ── Карточка в телефоне ───────────────────────────────────────── */}
            <Section title="Карточка в iCORE Phone"
                     hint="Когда включено, телефон оператора сам открывает карточку на каждый входящий и исходящий звонок: номер уже подставлен, аккаунты найдены.">
                <Line label="Открывать карточку операторам"
                      hint="Сначала заведите причины обращений и отделы для запросов — оператор увидит их сразу после включения.">
                    <IosToggle checked={settings.enabled} disabled={Boolean(busy)} onChange={(enabled) => patch({ enabled })} />
                </Line>
                <Line label="Кому" hint="Группы не выбраны — карточка открывается всем операторам отдела. Руководителю она открывается всегда.">
                    <CustomSelect variant="ios" multiple value={settings.group_ids.map(String)} options={groupOptions}
                                  onChange={(ids) => patch({ group_ids: ids.map(Number) })} placeholder="Всему отделу"
                                  className="w-64 max-w-full" ariaLabel="Группы, которым открывается карточка" disabled={Boolean(busy)} />
                </Line>
                <Line label="Постобработка после звонка"
                      hint="Сколько секунд после конца разговора даётся оператору, чтобы дозаполнить карточку и отправить запрос. В это время новые звонки ему не поступают; сохранил карточку раньше — постобработка кончается сразу. 0 — без постобработки.">
                    <NumberField value={settings.wrapup_sec} min={0} max={boot.limits?.wrapup_max_sec || 900} suffix="с"
                                 ariaLabel="Постобработка, секунд" onCommit={(wrapup_sec) => patch({ wrapup_sec })} />
                </Line>
            </Section>

            {reasonsSection}

            {/* ── Связи с аккаунтами внутреннего чата Тез (18.12.2026) ──────────── */}
            {boot.tez_links && <TezLinksSettings api={api} toast={toast} departmentId={departmentId} />}
            </div>

            <div className="min-w-0 space-y-5">
            {/* ── Отделы для запросов (IC-370) ─────────────────────────────── */}
            <Section title="Отделы для запросов"
                     hint="Отдел-получатель — тот, кто разбирает запросы операторов: L2, финансы, регионы, супервайзеры. У отдела свои люди (руководители и исполнители — из любого отдела портала), сроки и типы запросов. Каждый отдел видит только свои запросы. Telegram-группа необязательна: если она выбрана, запрос уходит и туда, ответ реплаем на сообщение бота возвращается в переписку.">
                <Line label="Отдел обязателен"
                      hint="Включено — оператор не отправит запрос, пока не выберет отдел-получатель. Выключено — запрос без отдела остаётся на общей доске «Запросы».">
                    <IosToggle checked={Boolean(settings.destination_required)} disabled={Boolean(busy)}
                               onChange={(destination_required) => patch({ destination_required })} ariaLabel="Отдел обязателен" />
                </Line>
                <Line label="Отдел по умолчанию"
                      hint="Уже выбран в окне запроса в карточке звонка, если причина карточки не подставила другой отдел (поле «Ветки причин» у отделов ниже). Оператор может выбрать и другой отдел.">
                    <CustomSelect variant="ios" value={settings.default_destination_id ? String(settings.default_destination_id) : ''}
                                  options={[{ value: '', label: 'Не выбран' },
                                      ...boot.destinations.filter((item) => item.is_active).map((item) => ({ value: String(item.id), label: item.title }))]}
                                  onChange={(value) => patch({ default_destination_id: value ? Number(value) : null })}
                                  className="w-56 max-w-full" ariaLabel="Отдел по умолчанию" disabled={Boolean(busy)} />
                </Line>
                {boot.destinations.map((item) => (
                    <DestinationCard key={item.id} item={item} busy={Boolean(busy)} chatOptions={chatOptions} people={people}
                                     reasonOptions={reasonOptions}
                                     open={expanded.has(item.id)}
                                     onToggleOpen={() => setExpanded((prev) => {
                                         const next = new Set(prev);
                                         if (next.has(item.id)) next.delete(item.id); else next.add(item.id);
                                         return next;
                                     })}
                                     onPatch={(body) => run('destination', () => api.updateDestination(item.id, body), destinationsApply)}
                                     onDelete={() => run('destination', () => api.deleteDestination(item.id), destinationsApply)}
                                     onEditType={(type) => setTypeEditor({ destination: item, type })}
                                     onTypePatch={(type, body) => run('type', () => api.updateType(type.id, body), destinationsApply)}
                                     onTypeDelete={(type) => run('type', () => api.deleteType(type.id), destinationsApply)}
                                     onTypeMove={(types, index, delta) => {
                                         const next = [...types];
                                         const target = index + delta;
                                         if (target < 0 || target >= next.length) return;
                                         [next[index], next[target]] = [next[target], next[index]];
                                         run('type', () => api.reorderTypes({ destination_id: item.id, ids: next.map((row) => row.id) }), destinationsApply);
                                     }} />
                ))}
                <AddLine placeholder="Название отдела, например «Финансы»" busy={Boolean(busy)}
                         onAdd={async (titles) => {
                             let ok = true;
                             for (const title of titles) {
                                 // По одному: у отдела дальше выбирают людей, сроки и группу.
                                 // eslint-disable-next-line no-await-in-loop
                                 ok = Boolean(await run('destination', () => api.createDestination({ department_id: departmentId, title }), destinationsApply)) && ok;
                             }
                             return ok;
                         }} />
            </Section>

            {/* ── Статусы и доступ (IC-370, п. 2 и 5) ──────────────────────── */}
            <StagesSection settings={settings} defaults={boot.stage_defaults || []} busy={Boolean(busy)} onPatch={patch} />

            {/* ── Алерты ────────────────────────────────────────────────────── */}
            <Section title="Алерты о росте обращений"
                     hint="Когда по одной причине за короткое время обращается заметно больше людей, чем обычно, портал пишет в Telegram. Считаются разные люди, а не звонки; о той же причине сообщение не повторяется, пока обращений не станет ещё заметно больше или не пройдёт пауза."
                     right={(
                         <button type="button" disabled={Boolean(busy)} className={iosBtnGhost}
                                 onClick={async () => {
                                     const data = await run('test', () => api.testAlert(departmentId));
                                     if (!data) return;
                                     if (data.errors?.length) toast(`Не дошло: ${data.errors.join('; ')}`, 'error');
                                     else toast(`Проверочное сообщение отправлено: ${data.sent.join(', ')}`, 'success');
                                 }}>
                             {busy === 'test' ? <Loader2 size={13} className="animate-spin" /> : <Send size={13} />} Проверить
                         </button>
                     )}>
                <Line label="Присылать алерты">
                    <IosToggle checked={alerts.enabled} disabled={Boolean(busy)} onChange={(enabled) => patch({ alerts: { ...alerts, enabled } })} />
                </Line>
                <Line label="Главе отдела в личные сообщения"
                      hint={head ? (head.has_telegram ? `${head.name}: Telegram подключён.` : `${head.name}: Telegram не подключён к порталу — сообщение не дойдёт.`) : 'У отдела не назначен глава.'}>
                    {head && !head.has_telegram && settings.alert_head && <IosBadge tone="amber">Telegram не подключён</IosBadge>}
                    <IosToggle checked={settings.alert_head} disabled={Boolean(busy)} onChange={(alert_head) => patch({ alert_head })} />
                </Line>
                <Line label="В Telegram-группу" hint="Группа, где состоит бот портала. Можно оставить пустой — тогда алерт уходит только главе.">
                    <CustomSelect variant="ios" searchable value={settings.alert_chat_id ? String(settings.alert_chat_id) : ''}
                                  options={chatOptions} onChange={(value) => patch({ alert_chat_id: value ? Number(value) : null })}
                                  className="w-64 max-w-full" ariaLabel="Группа для алертов" disabled={Boolean(busy)} />
                </Line>
                <Line label="Считать обращения за" hint="Окно, в котором считаются обращения по причине. «Обычно» — среднее за то же окно часов в прошлые 14 дней.">
                    <IosSegmented value={alerts.window_min} options={WINDOW_OPTIONS} ariaLabel="Окно подсчёта"
                                  onChange={(window_min) => patch({ alerts: { ...alerts, window_min } })} />
                </Line>
                <Line label="Не меньше обращений" hint="Нижняя планка: меньше стольких человек за окно — не алерт, как бы ни выросло. Защищает от ложных тревог на редких причинах.">
                    <NumberField value={alerts.min_count} min={2} max={500} suffix="чел." ariaLabel="Минимум обращений"
                                 onCommit={(min_count) => patch({ alerts: { ...alerts, min_count } })} />
                </Line>
                <Line label="Во сколько раз больше обычного" hint="Алерт уходит, когда обращений не меньше планки И не меньше обычного, умноженного на это число.">
                    <NumberField value={alerts.factor} min={1.2} max={10} step={0.1} suffix="×" ariaLabel="Рост к обычному"
                                 onCommit={(factor) => patch({ alerts: { ...alerts, factor } })} />
                </Line>
                <Line label="Пауза между алертами по одной причине" hint="Раньше этого срока сообщение по той же причине придёт, только если обращений стало ещё в полтора раза больше.">
                    <NumberField value={alerts.cooldown_min} min={15} max={1440} suffix="мин" ariaLabel="Пауза, минут"
                                 onCommit={(cooldown_min) => patch({ alerts: { ...alerts, cooldown_min } })} />
                </Line>
                <Line label="Не больше алертов по причине за сутки">
                    <NumberField value={alerts.daily_limit} min={1} max={24} ariaLabel="Предел за сутки"
                                 onCommit={(daily_limit) => patch({ alerts: { ...alerts, daily_limit } })} />
                </Line>
                {boot.alerts_log?.length > 0 && (
                    <div className="px-4 py-3">
                        <div className="mb-1.5 text-[12px] font-medium text-slate-500">Последние алерты</div>
                        <ul className="space-y-1 text-[12.5px] text-slate-700">
                            {boot.alerts_log.slice(0, 8).map((item) => (
                                <li key={item.id} className="flex items-center justify-between gap-3">
                                    <span className="min-w-0 truncate">
                                        {item.audience ? `${audienceLabel(item.audience)} · ` : ''}{item.parent_title ? `${item.parent_title} → ` : ''}{item.title}
                                        <span className="text-slate-400"> · {item.count} чел., обычно {Math.round(item.baseline)}</span>
                                    </span>
                                    <span className="flex shrink-0 items-center gap-2 tabular-nums text-slate-400">
                                        {!item.delivered && <IosBadge tone="red">Не доставлен</IosBadge>}
                                        {fmtWhen(item.sent_at)}
                                    </span>
                                </li>
                            ))}
                        </ul>
                    </div>
                )}
            </Section>

            {/* ── Выдать раздел отделу — администратору компании ────────────── */}
            {boot.all_departments && provideOptions.length > 0 && (
                <Section title="Выдать раздел отделу"
                         hint="Раздел появится у руководителя отдела выключенным: он заведёт причины и адресатов и сам включит карточку операторам.">
                    <div className="flex flex-wrap items-center gap-2 px-4 py-3">
                        <CustomSelect variant="ios" searchable value={provideId} onChange={setProvideId} options={provideOptions}
                                      placeholder="Выберите отдел" className="w-64 max-w-full" ariaLabel="Отдел" />
                        <button type="button" disabled={Boolean(busy) || !provideId} className={iosBtnSecondary}
                                onClick={async () => {
                                    const ok = await run('provide', () => api.provideDepartment(Number(provideId)));
                                    if (ok) { setProvideId(''); toast('Раздел выдан отделу', 'success'); onReload(); }
                                }}>
                            Выдать
                        </button>
                    </div>
                </Section>
            )}
            </div>
            <TypeEditor open={Boolean(typeEditor)} onClose={() => setTypeEditor(null)} api={api} toast={toast}
                        reasonOptions={reasonOptions}
                        destination={typeEditor?.destination} type={typeEditor?.type || null} kinds={boot.field_kinds || []}
                        onSaved={(data) => onBoot(destinationsApply(data))} />
        </div>
    );
}

/* Отдел-получатель (IC-370): шапка — название и коротко, что настроено; по нажатию — люди,
   сроки, пауза, Telegram-группа и типы запросов. Каждая правка сохраняется сразу. */
function DestinationCard({
    item, busy, chatOptions, people, reasonOptions = [], open, onToggleOpen, onPatch, onDelete, onEditType, onTypePatch, onTypeDelete, onTypeMove,
}) {
    const [editing, setEditing] = useState(false);
    const [title, setTitle] = useState(item.title);
    const [mentions, setMentions] = useState((item.mention_usernames || []).map((name) => `@${name}`).join(' '));
    const [seen, setSeen] = useState(item);
    if (seen !== item) {
        setSeen(item);
        setTitle(item.title);
        setMentions((item.mention_usernames || []).map((name) => `@${name}`).join(' '));
    }
    const members = item.members || [];
    const leads = members.filter((member) => member.role === 'lead').map((member) => String(member.user_id));
    const executors = members.filter((member) => member.role !== 'lead').map((member) => String(member.user_id));
    const types = item.types || [];
    // В выборе — весь штат и уже выбранные (уволенный из отдела не выпадает молча — его видно и можно снять).
    const peopleOptions = useMemo(() => {
        const known = new Map((people || []).map((person) => [String(person.id), person]));
        members.forEach((member) => {
            if (!known.has(String(member.user_id))) {
                known.set(String(member.user_id), { id: member.user_id, name: member.working ? member.name : `${member.name} · уволен`,
                    department: member.department });
            }
        });
        return [...known.values()].map((person) => ({
            value: String(person.id), label: person.department ? `${person.name} · ${person.department}` : person.name,
            name: person.name,
        }));
    }, [people, members]);
    const shortNames = useMemo(() => Object.fromEntries(peopleOptions.map((item) => [item.value, item.name])), [peopleOptions]);
    const reasonNames = useMemo(() => Object.fromEntries(reasonOptions.map((option) => [option.value, option.name])), [reasonOptions]);
    const namesOf = (values) => pickedNames(values, peopleOptions, shortNames) || 'Выберите сотрудников';
    const saveMembers = (nextLeads, nextExecutors) => {
        const lead = new Set(nextLeads.map(String));
        onPatch({ members: [
            ...[...lead].map((id) => ({ user_id: Number(id), role: 'lead' })),
            ...nextExecutors.map(String).filter((id) => !lead.has(id)).map((id) => ({ user_id: Number(id), role: 'executor' })),
        ] });
    };
    const saveTitle = () => {
        setEditing(false);
        const next = title.trim();
        if (next && next !== item.title) onPatch({ title: next }); else setTitle(item.title);
    };
    const saveMentions = () => {
        const current = (item.mention_usernames || []).map((name) => `@${name}`).join(' ');
        if (mentions.trim() !== current) onPatch({ mention_usernames: mentions });
    };
    const summary = [
        members.length ? `${members.length} чел.` : '',
        types.length ? `типов: ${types.length}` : '',
        item.accept_min ? `принять за ${fmtMinutes(item.accept_min)}` : '',
        item.resolve_min ? `решить за ${fmtMinutes(item.resolve_min)}` : '',
        item.chat_title ? `группа «${item.chat_title}»` : '',
    ].filter(Boolean).join(' · ');
    const iconBtn = 'grid h-7 w-7 shrink-0 place-items-center rounded-lg text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 disabled:opacity-30';
    return (
        <div className="px-3 py-3">
            <div className="flex items-center gap-1.5">
                <button type="button" onClick={onToggleOpen} aria-expanded={open} aria-label={`Настройки отдела «${item.title}»`}
                        className="grid h-7 w-7 shrink-0 place-items-center rounded-lg text-slate-500 hover:bg-slate-100">
                    <ChevronDown size={15} className={`transition-transform ${open ? 'rotate-180' : ''}`} />
                </button>
                {editing ? (
                    <input value={title} autoFocus onChange={(event) => setTitle(event.target.value)} onBlur={saveTitle}
                           onKeyDown={(event) => {
                               if (event.key === 'Enter') saveTitle();
                               if (event.key === 'Escape') { setTitle(item.title); setEditing(false); }
                           }}
                           className={`${iosInput} min-w-0 flex-1 py-1.5`} aria-label="Название отдела" />
                ) : (
                    <button type="button" onClick={onToggleOpen} className="min-w-0 flex-1 px-1 text-left">
                        <span className={`block truncate text-[13.5px] font-medium ${item.is_active ? 'text-slate-900' : 'text-slate-400 line-through'}`}>{item.title}</span>
                        {summary && <span className="block truncate text-[12px] text-slate-500">{summary}</span>}
                    </button>
                )}
                {!members.length && item.is_active && <IosBadge tone="amber">Нет людей</IosBadge>}
                {!item.is_active && <IosBadge>Скрыт</IosBadge>}
                <button type="button" className={iconBtn} disabled={busy} onClick={() => setEditing(true)} aria-label={`Переименовать «${item.title}»`} title="Переименовать">
                    <Pencil size={13} />
                </button>
                <button type="button" className={iconBtn} disabled={busy} onClick={() => onPatch({ is_active: !item.is_active })}
                        aria-label={item.is_active ? 'Скрыть от операторов' : 'Показать операторам'}
                        title={item.is_active ? 'Скрыть от операторов' : 'Показать операторам'}>
                    {item.is_active ? <Eye size={14} /> : <EyeOff size={14} />}
                </button>
                <button type="button" className={`${iconBtn} hover:!bg-rose-50 hover:!text-rose-600`} disabled={busy} onClick={onDelete}
                        aria-label={`Удалить «${item.title}»`} title="Удалить — если в отдел ещё не уходили запросы">
                    <Trash2 size={13} />
                </button>
            </div>
            {open && (
                <div className="mt-2 space-y-3 rounded-xl bg-slate-50/70 p-3 ring-1 ring-slate-200/60">
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-[150px_minmax(0,1fr)] sm:items-center">
                        <div className="text-[13px] text-slate-700">
                            Руководители
                            <InfoHint side="left" className="ml-1.5 align-middle"
                                      text="Видят все запросы отдела, ведут любой, назначают и меняют ответственного, получают уведомления о просрочке." />
                        </div>
                        <CustomSelect variant="ios" multiple searchable value={leads} options={peopleOptions} renderValue={namesOf}
                                      placeholder={people ? 'Выберите сотрудников' : 'Загружаем сотрудников…'} disabled={busy || !people}
                                      onChange={(ids) => saveMembers(ids, executors)} ariaLabel={`Руководители отдела «${item.title}»`} />
                        <div className="text-[13px] text-slate-700">
                            Исполнители
                            <InfoHint side="left" className="ml-1.5 align-middle"
                                      text="Видят запросы отдела и принимают их в работу. Принятый запрос ведёт только принявший — так один запрос не разбирают двое." />
                        </div>
                        <CustomSelect variant="ios" multiple searchable value={executors} options={peopleOptions} renderValue={namesOf}
                                      placeholder={people ? 'Выберите сотрудников' : 'Загружаем сотрудников…'} disabled={busy || !people}
                                      onChange={(ids) => saveMembers(leads, ids)} ariaLabel={`Исполнители отдела «${item.title}»`} />
                    </div>

                    <div className="space-y-1.5 border-t border-slate-200/70 pt-3">
                        <div className="text-[13px] text-slate-700">
                            Ветки причин
                            <InfoHint side="left" className="ml-1.5 align-middle"
                                      text="Оператор выбрал в карточке звонка причину из этой ветки — окно запроса само выберет этот отдел. Например, ветка «Запрос → L2 (ООЗ)» у водителя и у клиента. Тип подставится, если ветка привязана и к типу." />
                        </div>
                        <CustomSelect variant="ios" multiple searchable value={(item.category_ids || []).map(String)} options={reasonOptions}
                                      renderValue={(values) => pickedNames(values, reasonOptions, reasonNames) || 'Не выбраны'}
                                      placeholder="Не выбраны" disabled={busy || !reasonOptions.length}
                                      onChange={(ids) => onPatch({ category_ids: ids.map(Number) })}
                                      ariaLabel={`Ветки причин отдела «${item.title}»`} />
                    </div>

                    <div className="space-y-2 border-t border-slate-200/70 pt-3">
                        <div className="flex flex-wrap items-center justify-between gap-2 text-[13px] text-slate-700">
                            <span>
                                Принять в работу за
                                <InfoHint side="left" className="ml-1.5 align-middle" text="Пусто — без срока. Не приняли вовремя — запрос краснеет в списке, руководителям отдела приходит уведомление." />
                            </span>
                            <SlaInput minutes={item.accept_min} onChange={(accept_min) => onPatch({ accept_min })} ariaLabel={`Принять за — «${item.title}»`} />
                        </div>
                        <div className="flex flex-wrap items-center justify-between gap-2 text-[13px] text-slate-700">
                            <span>
                                Решить за
                                <InfoHint side="left" className="ml-1.5 align-middle" text="Пусто — без срока. Считается от создания запроса; не решили вовремя — уведомление ответственному и руководителям." />
                            </span>
                            <SlaInput minutes={item.resolve_min} onChange={(resolve_min) => onPatch({ resolve_min })} ariaLabel={`Решить за — «${item.title}»`} />
                        </div>
                        <div className="flex flex-wrap items-center justify-between gap-2 text-[13px] text-slate-700">
                            <span>
                                Пауза срока на «Требуется информация»
                                <InfoHint side="left" className="ml-1.5 align-middle" text="Включено — пока ждут уточнения от автора, срок решения стоит; когда запрос вернули в работу, срок сдвигается на время паузы." />
                            </span>
                            <IosToggle checked={Boolean(item.pause_on_info)} disabled={busy} onChange={(pause_on_info) => onPatch({ pause_on_info })}
                                       ariaLabel="Пауза срока на «Требуется информация»" />
                        </div>
                    </div>

                    <div className="space-y-1.5 border-t border-slate-200/70 pt-3">
                        <div className="text-[13px] text-slate-700">
                            Telegram-группа
                            <InfoHint side="left" className="ml-1.5 align-middle" text="Необязательно. Выбрана — запрос уходит и в группу, ответ реплаем на сообщение бота возвращается в переписку. Группы нет в списке — добавьте в неё бота портала." />
                        </div>
                        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                            <CustomSelect variant="ios" searchable value={item.chat_id ? String(item.chat_id) : ''} options={chatOptions}
                                          onChange={(value) => onPatch({ chat_id: value ? Number(value) : null })}
                                          ariaLabel={`Telegram-группа отдела «${item.title}»`} disabled={busy} />
                            <input value={mentions} onChange={(event) => setMentions(event.target.value)} onBlur={saveMentions}
                                   onKeyDown={(event) => { if (event.key === 'Enter') event.currentTarget.blur(); }}
                                   placeholder="Кого отметить: @ник @ник" className={`${iosInput} bg-white py-2`}
                                   aria-label={`Кого бот отмечает в группе отдела «${item.title}»`} disabled={!item.chat_id} />
                        </div>
                    </div>

                    <div className="space-y-1.5 border-t border-slate-200/70 pt-3">
                        <div className="flex items-center justify-between gap-2">
                            <div className="text-[13px] text-slate-700">
                                Типы запросов
                                <InfoHint side="left" className="ml-1.5 align-middle" text="Есть типы — оператор выбирает тип и заполняет его поля; типов нет — запрос уходит одним текстом. У типа свои обязательные поля и свой срок." />
                            </div>
                            <button type="button" disabled={busy} onClick={() => onEditType(null)} className={`${iosBtnGhost} py-1`}>
                                <Plus size={13} /> Тип запроса
                            </button>
                        </div>
                        {types.length > 0 && (
                            <ul className="divide-y divide-slate-200/70 rounded-xl bg-white ring-1 ring-slate-200/70">
                                {types.map((type, index) => (
                                    <li key={type.id} className="flex items-center gap-1.5 px-3 py-2">
                                        <button type="button" onClick={() => onEditType(type)} className="min-w-0 flex-1 text-left">
                                            <span className={`block truncate text-[13px] font-medium ${type.is_active ? 'text-slate-900' : 'text-slate-400 line-through'}`}>{type.title}</span>
                                            <span className="block truncate text-[11.5px] text-slate-500">
                                                {[type.fields.length ? `полей: ${type.fields.length}` : 'без своих полей',
                                                    type.order_required ? 'номер заказа' : '', type.files_required ? 'файл' : '',
                                                    type.resolve_min ? `решить за ${fmtMinutes(type.resolve_min)}` : '',
                                                    (type.category_ids || []).length
                                                        ? `по причине: ${pickedNames(type.category_ids, reasonOptions, reasonNames, 2)}` : '',
                                                ].filter(Boolean).join(' · ')}
                                            </span>
                                        </button>
                                        <button type="button" className={iconBtn} disabled={busy || index === 0} onClick={() => onTypeMove(types, index, -1)} aria-label="Выше" title="Выше"><ArrowUp size={14} /></button>
                                        <button type="button" className={iconBtn} disabled={busy || index === types.length - 1} onClick={() => onTypeMove(types, index, 1)} aria-label="Ниже" title="Ниже"><ArrowDown size={14} /></button>
                                        <button type="button" className={iconBtn} disabled={busy} onClick={() => onTypePatch(type, { is_active: !type.is_active })}
                                                aria-label={type.is_active ? 'Скрыть от операторов' : 'Показать операторам'}
                                                title={type.is_active ? 'Скрыть от операторов' : 'Показать операторам'}>
                                            {type.is_active ? <Eye size={14} /> : <EyeOff size={14} />}
                                        </button>
                                        <button type="button" className={`${iconBtn} hover:!bg-rose-50 hover:!text-rose-600`} disabled={busy} onClick={() => onTypeDelete(type)}
                                                aria-label={`Удалить тип «${type.title}»`} title="Удалить — если по типу ещё нет запросов">
                                            <Trash2 size={13} />
                                        </button>
                                    </li>
                                ))}
                            </ul>
                        )}
                    </div>
                </div>
            )}
        </div>
    );
}

/* Статусы и доступ (IC-370): кто из руководства отдела видит все его запросы (п. 2: «доступ
   руководителей и супервайзеров настраивается отдельно по ролям») и как называются статусы
   (п. 5: «Новый, В работе, Требуется информация, Решён, Отменён»). Обязательные статусы
   скрыть нельзя; промежуточные «Передано …» — можно, если отдел ими не пользуется. */
function StagesSection({ settings, defaults, busy, onPatch }) {
    const roles = new Set(settings.see_all_roles || []);
    const labels = settings.stage_labels || {};
    const hidden = new Set(settings.stages_hidden || []);
    const toggleRole = (role) => {
        const next = new Set(roles);
        if (next.has(role)) next.delete(role); else next.add(role);
        onPatch({ see_all_roles: [...next] });
    };
    return (
        <Section title="Статусы и доступ"
                 hint="Все запросы отдела видят все его операторы. Здесь — кто из руководства их ведёт (меняет статус, назначает, передаёт любой запрос) и как называются статусы. Люди отделов-получателей видят только запросы своих отделов — это в «Отделах для запросов».">
            <Line label="Глава отдела ведёт все запросы">
                <IosToggle checked={roles.has('head')} disabled={busy} onChange={() => toggleRole('head')} ariaLabel="Глава отдела ведёт все запросы" />
            </Line>
            <Line label="Супервайзеры ведут все запросы" hint="Выключено — супервайзер видит все запросы, как операторы, но статус меняет только у тех, что принял сам.">
                <IosToggle checked={roles.has('sv')} disabled={busy} onChange={() => toggleRole('sv')} ariaLabel="Супервайзеры ведут все запросы" />
            </Line>
            {defaults.map((stage) => (
                <StageNameLine key={stage.value} stage={stage} label={labels[stage.value] || ''} busy={busy}
                               hidden={hidden.has(stage.value)}
                               onRename={(text) => onPatch({ stage_labels: { ...labels, [stage.value]: text } })}
                               onHide={(value) => {
                                   const next = new Set(hidden);
                                   if (value) next.add(stage.value); else next.delete(stage.value);
                                   onPatch({ stages_hidden: [...next] });
                               }} />
            ))}
        </Section>
    );
}

function StageNameLine({ stage, label, hidden, busy, onRename, onHide }) {
    const [text, setText] = useState(label);
    const [seen, setSeen] = useState(label);
    if (seen !== label) { setSeen(label); setText(label); }
    const commit = () => { if (text.trim() !== label) onRename(text.trim()); };
    return (
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 px-4 py-2.5">
            <div className="min-w-0 text-[13px] text-slate-500">Статус «{stage.label}»</div>
            <div className="flex items-center gap-2">
                <input value={text} onChange={(event) => setText(event.target.value)} onBlur={commit} maxLength={40}
                       onKeyDown={(event) => { if (event.key === 'Enter') event.currentTarget.blur(); }}
                       placeholder={stage.label} aria-label={`Название статуса «${stage.label}»`}
                       className={`${iosInput} w-48 py-1.5 ${hidden ? 'text-slate-400' : ''}`} />
                {stage.hideable ? (
                    <IosToggle checked={!hidden} disabled={busy} onChange={(on) => onHide(!on)} ariaLabel={`Показывать статус «${stage.label}»`} />
                ) : <span className="w-[51px]" aria-hidden="true" />}
            </div>
        </div>
    );
}
