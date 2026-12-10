import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import {
    Building2, ChevronLeft, ChevronRight, FlaskConical, History, Link2, Loader2, MapPin, MapPinOff, Plus, Trash2,
    UserRound, Users, X,
} from 'lucide-react';
import CustomSelect from '../ui/CustomSelect';
import InfoHint from '../common/InfoHint';
import useIsMobileShell from '../common/useIsMobileShell';
import { CitySelect } from '../wiki/formField';
import {
    APPLE_FONT, IosModal, iosBtnGhost, iosBtnPrimary, iosBtnSecondary, iosCard, iosGroupLabel, iosInput,
} from '../ui/ios';
import GeoZoneMap from './GeoZoneMap';
import {
    CITY_CENTERS, SUBJECT_TYPES, catalogMember, comparableMembers, comparableZone, eventText, formatDistance,
    memberMeta, memberOptions, membersBody, metersToSlider, nearestCity, peopleText, sliderToMeters, subjectKey,
    typeTitle, zoneBody, zoneForm, zonesByCity, zonesSummary,
} from './qrZones';

/*
 * «Зоны» раздела «QR доступ» — где действует доступ, открытый по QR (постановка владельца 10.12.2026:
 * «для регионов нужны разные города, по городам и офисам… указывать область и добавлять туда отделы
 * или отдельных людей, нужна максимальная зернистость, на карте нужно указывать область»).
 *
 * Вид — как «Настройки» в «Кадрах» (владелец 19.11.2026: шестерёнкой в углу шапки, на месте
 * содержимого раздела, сайдбар и шапка на месте). Компьютер — слева зоны по городам и строка
 * «Без проверки места», справа выбранное; телефон — список, по нажатию зона со стрелкой «назад».
 * Несохранённую правку молча не теряем: уход с зоны спрашивает внизу «Изменения не сохранены».
 *
 * Зона — круг на карте (центр и радиус) в городе, и кто в ней проверяется: отделы, группы,
 * сотрудники. Правило «самое точное побеждает» (qr_geo/queries.py): сотрудник сильнее группы,
 * группа — отдела; «Без проверки места» снимает проверку с человека или группы внутри отдела.
 */

const HOW_IT_WORKS = 'Доступ, открытый по QR, у этих сотрудников действует только внутри зоны: телефон или '
    + 'компьютер сообщает место раз в минуту, вне зоны закрытые разделы сразу скрываются, а если человек '
    + 'вне зоны дольше 30 секунд — доступ по QR закрывается, и его подтверждают заново. Самое точное правило '
    + 'побеждает: сотрудник важнее группы, группа — отдела. Кого нет ни в одной зоне — проверяется только QR.';
const MAP_HINT = 'Нажмите на карту — там будет центр зоны; центр можно перетащить. Белая точка на краю круга '
    + 'меняет радиус. В здании телефон ошибается на 20–50 м, поэтому радиус меньше 100 м не советуем.';
const MEMBERS_HINT = 'Отдел, группа или отдельный сотрудник. Если сотрудник или его группа добавлены и в '
    + 'другую зону, действует самое точное: сотрудник важнее группы, группа — отдела.';
const FREE_HINT = 'Для них место не проверяется, даже если их отдел или группа добавлены в зону — например, '
    + 'для тех, кто работает из дома. Добавленный сюда убирается из зон.';

const FREE = 'free';
const NEW = 'new';

const errorText = (requestError, fallback) => requestError?.response?.data?.error || fallback;

const TYPE_ICON = { department: Building2, group: Users, user: UserRound };
const GONE_NOTE = { user: 'уволен', group: 'в архиве', department: 'отдел закрыт' };

/* Поле формы: подпись, «i» (а не строка под полем) и ошибка красным у самого поля. */
function Field({ label, hint = '', error = '', name, children, className = '' }) {
    return (
        <div className={`block space-y-1 ${className}`} data-field={name}>
            <span className="flex items-center gap-1.5 px-1 text-[12px] font-medium text-slate-500">
                {label}
                {hint && <InfoHint text={hint} />}
            </span>
            {children}
            {error && <span className="block px-1 text-[12px] text-rose-600">{error}</span>}
        </div>
    );
}

function ZoneRow({ zone, active, narrow, onOpen }) {
    return (
        <button type="button" onClick={onOpen} data-qr-zone={zone.id} aria-current={active ? 'true' : undefined}
                className={`flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left transition focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/60 ${
                    active ? 'bg-blue-50 ring-1 ring-blue-200/80' : 'hover:bg-slate-50 active:bg-slate-50'}`}>
            <span className={`grid h-9 w-9 shrink-0 place-items-center rounded-full ${active ? 'bg-white text-blue-600' : 'bg-blue-50 text-blue-600'}`}>
                <MapPin size={17} />
            </span>
            <span className="min-w-0 grow basis-0">
                <span className={`block truncate text-[14px] font-medium ${active ? 'text-blue-800' : 'text-slate-900'}`}>{zone.name}</span>
                <span className="mt-0.5 block truncate text-[12.5px] text-slate-500">
                    {zone.people ? peopleText(zone.people) : 'никто не проверяется'} · радиус {formatDistance(zone.radius_m)}
                </span>
            </span>
            {narrow && <ChevronRight size={17} className="shrink-0 text-slate-300" />}
        </button>
    );
}

function FreeRow({ free, active, narrow, onOpen }) {
    const count = free?.members?.length || 0;
    return (
        <button type="button" onClick={onOpen} data-qr-zone="free" aria-current={active ? 'true' : undefined}
                className={`flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left transition focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/60 ${
                    active ? 'bg-blue-50 ring-1 ring-blue-200/80' : 'hover:bg-slate-50 active:bg-slate-50'}`}>
            <span className={`grid h-9 w-9 shrink-0 place-items-center rounded-full ${active ? 'bg-white text-slate-600' : 'bg-slate-100 text-slate-500'}`}>
                <MapPinOff size={17} />
            </span>
            <span className="min-w-0 grow basis-0">
                <span className={`block truncate text-[14px] font-medium ${active ? 'text-blue-800' : 'text-slate-900'}`}>Без проверки места</span>
                <span className="mt-0.5 block truncate text-[12.5px] text-slate-500">
                    {count ? peopleText(free.people) : 'пусто'}
                </span>
            </span>
            {narrow && <ChevronRight size={17} className="shrink-0 text-slate-300" />}
        </button>
    );
}

/* Кто в зоне: строки по видам (отделы, группы, сотрудники), у каждой — «убрать». */
function MemberList({ keys, details, onRemove, empty }) {
    const rows = keys.map((key) => details(key)).filter(Boolean);
    if (!rows.length) {
        return <p className="px-1 py-2 text-[13px] leading-relaxed text-slate-500">{empty}</p>;
    }
    return (
        <div className="flex flex-col gap-3">
            {SUBJECT_TYPES.map((type) => {
                const list = rows.filter((row) => row.type === type)
                    .sort((a, b) => String(a.label || '').localeCompare(String(b.label || ''), 'ru'));
                if (!list.length) return null;
                const Icon = TYPE_ICON[type];
                return (
                    <div key={type} className="flex flex-col gap-1">
                        <div className="px-1 text-[11.5px] font-medium text-slate-400">{typeTitle(type)} · {list.length}</div>
                        <ul className="divide-y divide-slate-100 overflow-hidden rounded-xl bg-slate-50/70 ring-1 ring-slate-200/60">
                            {list.map((row) => (
                                <li key={subjectKey(row.type, row.id)} className="flex items-center gap-3 px-3 py-2"
                                    data-qr-zone-member={subjectKey(row.type, row.id)}>
                                    <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-white text-slate-500 ring-1 ring-slate-200/70">
                                        <Icon size={15} />
                                    </span>
                                    <span className="min-w-0 grow basis-0">
                                        <span className={`block truncate text-[13.5px] font-medium ${row.active === false ? 'text-slate-400' : 'text-slate-900'}`}>
                                            {row.label || 'Адресат удалён'}
                                        </span>
                                        <span className="block truncate text-[12px] text-slate-500">
                                            {row.active === false ? GONE_NOTE[row.type] : memberMeta(row)}
                                        </span>
                                    </span>
                                    <button type="button" onClick={() => onRemove(subjectKey(row.type, row.id))}
                                            className="grid h-8 w-8 shrink-0 place-items-center rounded-full text-slate-400 transition hover:bg-white hover:text-rose-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/60"
                                            aria-label={`Убрать: ${row.label || ''}`} title="Убрать">
                                        <X size={16} />
                                    </button>
                                </li>
                            ))}
                        </ul>
                    </div>
                );
            })}
        </div>
    );
}

/* Журнал — окном, как у остальных разделов: правки зон и закрытия доступа при выходе из зоны. */
function JournalSheet({ open, onClose, api }) {
    const [events, setEvents] = useState(null);
    const [error, setError] = useState('');
    useEffect(() => {
        if (!open) return;
        setEvents(null);
        setError('');
        api.get('/journal')
            .then(({ data }) => setEvents(data.events || []))
            .catch((requestError) => setError(errorText(requestError, 'Журнал не загрузился')));
    }, [open, api]);

    const days = useMemo(() => {
        const result = [];
        (events || []).forEach((event) => {
            const at = new Date(event.created_at);
            const day = at.toLocaleDateString('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' });
            if (!result.length || result[result.length - 1].day !== day) result.push({ day, items: [] });
            result[result.length - 1].items.push({ ...event, time: at.toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' }) });
        });
        return result;
    }, [events]);

    return (
        <IosModal open={open} onClose={onClose} title="Журнал зон" subtitle="Правки зон и закрытия доступа при выходе"
                  maxWidth="max-w-xl">
            <div className="flex flex-col gap-4" data-qr-zones-journal>
                {error && <p className="text-[13px] text-rose-600">{error}</p>}
                {!events && !error && (
                    <div className="flex items-center justify-center gap-2 py-10 text-[13.5px] text-slate-500">
                        <Loader2 size={16} className="animate-spin" /> Загружаем журнал…
                    </div>
                )}
                {events && !events.length && (
                    <p className="py-10 text-center text-[13.5px] text-slate-500">Записей пока нет.</p>
                )}
                {days.map((day) => (
                    <section key={day.day} className="flex flex-col gap-1.5">
                        <div className={iosGroupLabel}>{day.day}</div>
                        <ol className={`${iosCard} divide-y divide-slate-100`}>
                            {day.items.map((event) => {
                                const text = eventText(event);
                                const closed = event.kind === 'left_zone';
                                return (
                                    <li key={event.id} className="flex gap-3 px-3.5 py-3">
                                        <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${closed ? 'bg-amber-500' : 'bg-blue-500'}`} />
                                        <div className="min-w-0 grow">
                                            <div className="text-[13.5px] font-medium text-slate-900">{text.title}</div>
                                            {text.lines.map((line) => (
                                                <div key={line} className="mt-0.5 text-[12.5px] leading-relaxed text-slate-600">{line}</div>
                                            ))}
                                            <div className="mt-1 text-[12px] tabular-nums text-slate-400">
                                                {event.time}{event.actor_name ? ` · ${event.actor_name}` : (closed ? ' · автоматически' : '')}
                                            </div>
                                        </div>
                                    </li>
                                );
                            })}
                        </ol>
                    </section>
                ))}
            </div>
        </IosModal>
    );
}

export default function QrZonesView({ apiBaseUrl, withAccessTokenHeader, userId, toast, guardRef }) {
    const narrow = useIsMobileShell();
    const headersRef = useRef(withAccessTokenHeader);
    headersRef.current = withAccessTokenHeader;
    const api = useMemo(() => {
        const config = () => ({ withCredentials: true, headers: headersRef.current({ 'X-User-Id': userId }) });
        const url = (path) => `${apiBaseUrl}/api/qr-geo${path}`;
        return {
            get: (path) => axios.get(url(path), config()),
            post: (path, body) => axios.post(url(path), body, config()),
            put: (path, body) => axios.put(url(path), body, config()),
            del: (path) => axios.delete(url(path), config()),
        };
    }, [apiBaseUrl, userId]);
    const say = useCallback((text, type = 'success') => {
        if (typeof toast === 'function') toast(text, type);
        else if (typeof window !== 'undefined' && typeof window.showToast === 'function') window.showToast(text, type);
    }, [toast]);

    const [data, setData] = useState(null);
    const [loadError, setLoadError] = useState('');
    const [selectedId, setSelectedId] = useState(null);   // id зоны, NEW, FREE или null
    const [form, setForm] = useState(() => zoneForm(null));
    const [freeKeys, setFreeKeys] = useState([]);
    const [errors, setErrors] = useState({});
    const [saving, setSaving] = useState('');
    const busy = useRef(false);
    const [confirmDelete, setConfirmDelete] = useState(false);
    const [pending, setPending] = useState(null);
    const [journalOpen, setJournalOpen] = useState(false);
    const [mapFocus, setMapFocus] = useState(0);
    const [me, setMe] = useState(null);
    const [locating, setLocating] = useState(false);
    const [linkOpen, setLinkOpen] = useState(false);
    const [linkValue, setLinkValue] = useState('');
    const [linkBusy, setLinkBusy] = useState(false);
    const [linkError, setLinkError] = useState('');
    const dataRef = useRef(null);

    const applyData = (next) => {
        dataRef.current = next;
        setData(next);
    };

    useEffect(() => {
        api.get('/zones')
            .then(({ data: next }) => { applyData(next); setLoadError(''); })
            .catch((requestError) => setLoadError(errorText(requestError, 'Зоны не загрузились')));
    }, [api]);

    const zones = data?.zones || [];
    const limits = data?.limits || { radius_min: 50, radius_max: 3000, radius_default: 150 };
    const zone = selectedId === NEW ? null : zones.find((item) => item.id === selectedId) || null;
    const editingZone = selectedId === NEW || Boolean(zone);
    const editingFree = selectedId === FREE;
    const dirty = editingZone
        ? comparableZone(form) !== comparableZone(zoneForm(zone, { radius: limits.radius_default }))
        : editingFree && comparableMembers(freeKeys) !== comparableMembers(
            (data?.free?.members || []).map((member) => subjectKey(member.type, member.id)));

    const select = (id) => {
        const board = dataRef.current;
        const target = typeof id === 'number' ? (board?.zones || []).find((item) => item.id === id) : null;
        setSelectedId(id === NEW || id === FREE || target ? (target ? target.id : id) : null);
        setForm(zoneForm(target, { radius: board?.limits?.radius_default || 150 }));
        setFreeKeys((board?.free?.members || []).map((member) => subjectKey(member.type, member.id)));
        setErrors({});
        setConfirmDelete(false);
        setPending(null);
        setLinkOpen(false);
        setLinkValue('');
        setLinkError('');
        setMapFocus((n) => n + 1);
    };

    // Компьютер: сразу выбрана первая зона — справа не пусто. Телефон начинает со списка.
    const autoPicked = useRef(false);
    useEffect(() => {
        if (!data || narrow || autoPicked.current) return;
        autoPicked.current = true;
        if (data.zones.length) select(zonesByCity(data.zones)[0].zones[0].id);
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [data, narrow]);

    const attempt = (action) => {
        if (saving) return;
        if (dirty) {
            setPending({ run: action });
            return;
        }
        action();
    };
    // Шестерёнка в шапке «QR доступ» тоже спрашивает про несохранённую правку (QrAccessView).
    useLayoutEffect(() => {
        if (guardRef) guardRef.current = attempt;
    });
    useEffect(() => () => { if (guardRef) guardRef.current = null; }, [guardRef]);

    // Ошибка у поля — прокрутка к первому такому полю: иначе «Сохранить» молча «не работает».
    useEffect(() => {
        const first = ['name', 'city', 'center', 'radius_m', 'members'].find((key) => errors[key]);
        if (!first) return;
        const node = document.querySelector(`[data-qr-zone-editor] [data-field="${first}"]`);
        node?.scrollIntoView?.({ behavior: 'smooth', block: 'center' });
    }, [errors]);

    const patch = (fields) => {
        setForm((prev) => ({ ...prev, ...fields }));
        setPending(null);
        setErrors((prev) => {
            const next = { ...prev };
            Object.keys(fields).forEach((key) => { next[key] = ''; });
            if ('lat' in fields) next.center = '';
            return next;
        });
    };

    /* Центр поставили — город подставляется сам, если его ещё не выбирали. */
    const setCenter = (lat, lng) => {
        const autoCity = form.city ? '' : nearestCity(lat, lng);
        setForm((prev) => ({ ...prev, lat, lng, city: prev.city || autoCity }));
        setPending(null);
        setErrors((prev) => ({ ...prev, center: '', ...(autoCity ? { city: '' } : {}) }));
    };

    const locate = () => {
        if (!navigator.geolocation) {
            say('Браузер не умеет определять место', 'error');
            return;
        }
        setLocating(true);
        navigator.geolocation.getCurrentPosition((position) => {
            const { latitude, longitude, accuracy } = position.coords;
            setMe({ lat: latitude, lng: longitude, accuracy });
            setCenter(latitude, longitude);
            setMapFocus((n) => n + 1);
            setLocating(false);
        }, (geoError) => {
            setLocating(false);
            say(geoError?.code === 1 ? 'Браузеру запрещено определять место — разрешите в настройках сайта'
                : 'Не удалось определить место', 'error');
        }, { enableHighAccuracy: true, timeout: 15000, maximumAge: 10000 });
    };

    const resolveLink = async (event) => {
        event?.preventDefault?.();
        const url = linkValue.trim();
        if (!url || linkBusy) return;
        setLinkBusy(true);
        setLinkError('');
        try {
            const { data: point } = await api.post('/resolve-map', { url });
            setCenter(point.lat, point.lng);
            setMapFocus((n) => n + 1);
            setLinkOpen(false);
            setLinkValue('');
        } catch (requestError) {
            setLinkError(errorText(requestError, 'Не удалось найти точку по ссылке'));
        } finally {
            setLinkBusy(false);
        }
    };

    const memberDetails = useCallback((key) => {
        const source = editingFree ? data?.free?.members : zone?.members;
        const saved = (source || []).find((member) => subjectKey(member.type, member.id) === key);
        return saved || catalogMember(data?.catalog, key);
    }, [data, zone, editingFree]);

    const options = useMemo(() => memberOptions(data?.catalog, zones), [data, zones]);

    const save = async (after = null) => {
        if (busy.current || (!editingZone && !editingFree)) return;
        busy.current = true;
        setSaving('save');
        setErrors({});
        try {
            let next;
            if (editingFree) {
                ({ data: next } = await api.put('/free', membersBody(freeKeys)));
            } else if (zone) {
                ({ data: next } = await api.put(`/zones/${zone.id}`, zoneBody(form)));
            } else {
                ({ data: next } = await api.post('/zones', zoneBody(form)));
            }
            applyData(next);
            const moved = [...(next.moved_from_free || []), ...(next.moved_from_zones || [])];
            const base = editingFree ? 'Список сохранён' : (zone ? 'Зона сохранена' : 'Зона добавлена');
            say(moved.length ? `${base}. ${editingFree ? 'Убраны из зон' : 'Убраны из «Без проверки места»'}: ${moved.join(', ')}` : base);
            setPending(null);
            if (after) after();
            else if (narrow) select(null);
            else select(editingFree ? FREE : (next.saved_id ?? zone?.id ?? null));
        } catch (requestError) {
            setPending(null);
            const fields = requestError?.response?.data?.fields;
            setErrors(fields || {});
            if (!fields) say(errorText(requestError, 'Не сохранилось'), 'error');
        } finally {
            busy.current = false;
            setSaving('');
        }
    };

    const remove = async () => {
        if (!zone) return;
        if (!confirmDelete) {
            setConfirmDelete(true);
            return;
        }
        if (busy.current) return;
        busy.current = true;
        setSaving('delete');
        try {
            const { data: next } = await api.del(`/zones/${zone.id}`);
            applyData(next);
            say('Зона удалена');
            const first = zonesByCity(next.zones)[0]?.zones[0]?.id ?? null;
            select(narrow ? null : first);
        } catch (requestError) {
            say(errorText(requestError, 'Не удалилось'), 'error');
        } finally {
            busy.current = false;
            setSaving('');
        }
    };

    const cancel = () => {
        if (selectedId === NEW || narrow) {
            const first = zonesByCity(dataRef.current?.zones || [])[0]?.zones[0]?.id ?? null;
            select(narrow ? null : first);
            return;
        }
        select(selectedId);
    };

    const footer = (
        <div className="flex flex-wrap items-center gap-2" data-qr-zone-footer>
            {pending ? (
                <>
                    <span className="text-[13.5px] font-medium text-slate-700">Изменения не сохранены</span>
                    <span className="grow" />
                    <button type="button" className={iosBtnGhost} onClick={() => setPending(null)} disabled={!!saving}>Остаться</button>
                    <button type="button" className={iosBtnSecondary} disabled={!!saving}
                            onClick={() => { const { run } = pending; setPending(null); run(); }}>
                        Не сохранять
                    </button>
                    <button type="button" className={iosBtnPrimary} onClick={() => save(pending.run)} disabled={!!saving}>
                        {saving === 'save' && <Loader2 size={15} className="animate-spin" />} Сохранить
                    </button>
                </>
            ) : (
                <>
                    {zone && (
                        <button type="button" onClick={remove} disabled={!!saving}
                                className={`${iosBtnGhost} ${confirmDelete ? 'text-rose-600' : 'text-slate-500'}`}>
                            {saving === 'delete' ? <Loader2 size={15} className="animate-spin" /> : <Trash2 size={15} />}
                            {confirmDelete ? 'Удалить зону?' : 'Удалить'}
                        </button>
                    )}
                    <span className="grow" />
                    <button type="button" className={iosBtnSecondary} onClick={cancel} disabled={!!saving}>Отмена</button>
                    <button type="button" className={iosBtnPrimary} onClick={() => save()} disabled={!!saving}>
                        {saving === 'save' && <Loader2 size={15} className="animate-spin" />} Сохранить
                    </button>
                </>
            )}
        </div>
    );

    const back = narrow ? (
        <button type="button" onClick={() => attempt(() => select(null))}
                className="-ml-1 flex w-fit items-center gap-0.5 text-[15px] font-medium text-blue-600 active:opacity-60">
            <ChevronLeft size={20} /> Зоны
        </button>
    ) : null;

    const stickyFooter = (
        <div className={`${iosCard} px-4 py-3 ${narrow ? '' : 'sticky bottom-4 z-10 shadow-[0_8px_24px_rgba(15,23,42,0.08)]'}`}>
            {footer}
        </div>
    );

    const center = form.lat != null && form.lng != null ? { lat: form.lat, lng: form.lng } : null;
    const cityCenter = CITY_CENTERS[form.city] || CITY_CENTERS['Алматы'];
    const fallback = { lat: cityCenter[0], lng: cityCenter[1] };

    const zoneEditor = editingZone && (
        <section key={selectedId} className="flex min-w-0 flex-col gap-4 motion-safe:animate-fade-in-soft" data-qr-zone-editor>
            {back}
            <div>
                <h2 className="text-[17px] font-semibold tracking-tight text-slate-900">{zone ? zone.name : 'Новая зона'}</h2>
                <p className="mt-0.5 text-[13px] text-slate-500">
                    {zone
                        ? `${zone.city} · ${zone.people ? `проверяются ${peopleText(zone.people)}` : 'пока никто не проверяется'}`
                        : 'Название, место на карте и кого проверять'}
                </p>
            </div>

            <section className="flex flex-col gap-1.5">
                <div className={iosGroupLabel}>Зона</div>
                <div className={`${iosCard} grid gap-3 p-4 sm:grid-cols-2`}>
                    <Field label="Название" name="name" error={errors.name}>
                        <input className={`${iosInput} ${errors.name ? 'ring-2 ring-rose-400/80 bg-rose-50/60' : ''}`}
                               value={form.name} maxLength={120} placeholder="Например, Офис на Абая"
                               onChange={(event) => patch({ name: event.target.value })} />
                    </Field>
                    <Field label="Город" name="city" error={errors.city}>
                        <div className={errors.city ? 'rounded-xl ring-2 ring-rose-400/80' : ''}>
                            <CitySelect value={form.city} placeholder="Выберите город"
                                        onChange={(city) => { patch({ city }); if (!center) setMapFocus((n) => n + 1); }} />
                        </div>
                    </Field>
                </div>
            </section>

            {/* На широком экране карта и «Кто проверяется» — рядом: стопкой список людей уходил под
                край окна, а карта во всю ширину была вдвое шире, чем нужно кругу. */}
            <div className="grid items-start gap-4 2xl:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]">
            <section className="flex min-w-0 flex-col gap-1.5">
                <div className="flex items-center gap-1.5">
                    <span className={iosGroupLabel}>Место на карте</span>
                    <InfoHint text={MAP_HINT} />
                </div>
                <div className={`${iosCard} flex flex-col gap-3 p-3 sm:p-4`} data-field="center">
                    <GeoZoneMap
                        base={`${apiBaseUrl}/api/wiki`}
                        center={center}
                        radius={form.radius_m}
                        fallback={fallback}
                        onCenter={(lat, lng) => setCenter(lat, lng)}
                        onRadius={(radius) => patch({ radius_m: radius })}
                        limits={{ min: limits.radius_min, max: limits.radius_max }}
                        me={me}
                        onLocate={locate}
                        locating={locating}
                        height={narrow ? 300 : 380}
                        invalid={Boolean(errors.center)}
                        focusKey={`${selectedId}:${mapFocus}`}
                    />
                    {errors.center && <span className="px-1 text-[12px] text-rose-600">{errors.center}</span>}
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 px-1" data-field="radius_m">
                        <label htmlFor="qr-zone-radius" className="text-[13px] font-medium text-slate-600">Радиус</label>
                        <input id="qr-zone-radius" type="range" min="0" max="100" step="0.5"
                               value={metersToSlider(form.radius_m, limits.radius_min, limits.radius_max)}
                               onChange={(event) => patch({ radius_m: sliderToMeters(event.target.value, limits.radius_min, limits.radius_max) })}
                               className="h-1.5 min-w-[160px] grow cursor-pointer accent-blue-600"
                               aria-valuetext={formatDistance(form.radius_m)} />
                        <span className="w-16 text-right text-[13.5px] font-semibold tabular-nums text-slate-900">
                            {formatDistance(form.radius_m)}
                        </span>
                    </div>
                    {errors.radius_m && <span className="px-1 text-[12px] text-rose-600">{errors.radius_m}</span>}
                    <div className="flex flex-wrap items-center gap-2 px-1">
                        {!linkOpen && (
                            <button type="button" onClick={() => setLinkOpen(true)}
                                    className="inline-flex items-center gap-1.5 rounded-xl px-2.5 py-1.5 text-[13px] font-medium text-blue-600 transition hover:bg-blue-50 active:scale-[0.98]">
                                <Link2 size={15} /> Центр по ссылке 2ГИС
                            </button>
                        )}
                    </div>
                    {linkOpen && (
                        <form onSubmit={resolveLink} className="flex flex-col gap-1.5 px-1">
                            <div className="flex flex-wrap gap-2">
                                <input autoFocus value={linkValue} onChange={(event) => { setLinkValue(event.target.value); setLinkError(''); }}
                                       placeholder="https://go.2gis.com/…" className={`${iosInput} min-w-[200px] flex-1 ${linkError ? 'ring-2 ring-rose-400/80' : ''}`} />
                                <button type="submit" className={iosBtnPrimary} disabled={!linkValue.trim() || linkBusy}>
                                    {linkBusy && <Loader2 size={15} className="animate-spin" />} Найти
                                </button>
                                <button type="button" className={iosBtnSecondary}
                                        onClick={() => { setLinkOpen(false); setLinkValue(''); setLinkError(''); }}>
                                    Отмена
                                </button>
                            </div>
                            {linkError && <span className="text-[12px] text-rose-600">{linkError}</span>}
                        </form>
                    )}
                </div>
            </section>

            <section className="flex min-w-0 flex-col gap-1.5">
                <div className="flex items-center gap-1.5">
                    <span className={iosGroupLabel}>Кто проверяется{form.members.length ? ` · ${form.members.length}` : ''}</span>
                    <InfoHint text={MEMBERS_HINT} />
                </div>
                <div className={`${iosCard} flex flex-col gap-3 p-4`} data-field="members">
                    <CustomSelect
                        variant="ios"
                        multiple
                        searchable
                        value={form.members}
                        onChange={(members) => patch({ members })}
                        options={options}
                        placeholder="Добавить отделы, группы, сотрудников…"
                        searchPlaceholder="Поиск по названию или ФИО…"
                        ariaLabel="Кого проверять в зоне"
                        renderValue={() => 'Добавить отделы, группы, сотрудников…'}
                        textClassName="text-[14px] text-slate-600"
                        invalid={Boolean(errors.members)}
                    />
                    {errors.members && <span className="px-1 text-[12px] text-rose-600">{errors.members}</span>}
                    <MemberList keys={form.members} details={memberDetails}
                                onRemove={(key) => patch({ members: form.members.filter((item) => item !== key) })}
                                empty="Добавьте отделы, группы или сотрудников — для них доступ по QR будет действовать только в этой зоне." />
                </div>
            </section>
            </div>
            {stickyFooter}
        </section>
    );

    const freeEditor = editingFree && (
        <section key="free" className="flex min-w-0 flex-col gap-4 motion-safe:animate-fade-in-soft" data-qr-zone-editor>
            {back}
            <div>
                <h2 className="flex items-center gap-1.5 text-[17px] font-semibold tracking-tight text-slate-900">
                    Без проверки места <InfoHint text={FREE_HINT} />
                </h2>
                <p className="mt-0.5 text-[13px] text-slate-500">
                    Доступ по QR у них действует везде, где бы ни были их отдел или группа
                </p>
            </div>
            <div className={`${iosCard} flex flex-col gap-3 p-4`} data-field="members">
                <CustomSelect
                    variant="ios"
                    multiple
                    searchable
                    value={freeKeys}
                    onChange={(keys) => { setFreeKeys(keys); setPending(null); setErrors({}); }}
                    options={options}
                    placeholder="Добавить отделы, группы, сотрудников…"
                    searchPlaceholder="Поиск по названию или ФИО…"
                    ariaLabel="Кого не проверять по месту"
                    renderValue={() => 'Добавить отделы, группы, сотрудников…'}
                    textClassName="text-[14px] text-slate-600"
                    invalid={Boolean(errors.members)}
                />
                {errors.members && <span className="px-1 text-[12px] text-rose-600">{errors.members}</span>}
                <MemberList keys={freeKeys} details={memberDetails}
                            onRemove={(key) => { setFreeKeys(freeKeys.filter((item) => item !== key)); setPending(null); }}
                            empty="Пусто — место проверяется у всех, кто добавлен в зоны." />
            </div>
            {stickyFooter}
        </section>
    );

    const cities = zonesByCity(zones);
    const list = (
        <section className="flex min-w-0 flex-col gap-4" data-qr-zones-list>
            {loadError && <div className={`${iosCard} px-4 py-3 text-[13px] text-rose-600`}>{loadError}</div>}
            {!data && !loadError && (
                <div className={`${iosCard} flex items-center justify-center gap-2 py-10 text-[13.5px] text-slate-500`}>
                    <Loader2 size={16} className="animate-spin" /> Загружаем зоны…
                </div>
            )}
            {data && !zones.length && selectedId !== NEW && (
                <div className={`${iosCard} px-4 py-6 text-center text-[13.5px] leading-relaxed text-slate-500`}>
                    Зон пока нет — доступ по QR действует везде.
                </div>
            )}
            {selectedId === NEW && !narrow && (
                <div className="flex flex-col gap-1.5">
                    <div className={iosGroupLabel}>{form.city || 'Новая зона'}</div>
                    <div className={`${iosCard} p-1.5`}>
                        <div className="flex items-center gap-3 rounded-xl bg-blue-50 px-3 py-2.5 ring-1 ring-blue-200/80">
                            <span className="grid h-9 w-9 place-items-center rounded-full bg-white text-blue-600"><MapPin size={17} /></span>
                            <span className="truncate text-[14px] font-medium text-blue-800">{form.name.trim() || 'Новая зона'}</span>
                        </div>
                    </div>
                </div>
            )}
            {cities.map(({ city, zones: cityZones }) => (
                <div key={city} className="flex flex-col gap-1.5" data-qr-zones-city={city}>
                    <div className={iosGroupLabel}>{city} · {cityZones.length}</div>
                    <div className={`${iosCard} flex flex-col gap-1 p-1.5`}>
                        {cityZones.map((item) => (
                            <ZoneRow key={item.id} zone={item} narrow={narrow} active={!narrow && item.id === selectedId}
                                     onOpen={() => { if (item.id !== selectedId) attempt(() => select(item.id)); }} />
                        ))}
                    </div>
                </div>
            ))}
            {data && (
                <div className="flex flex-col gap-1.5">
                    <div className={iosGroupLabel}>Исключения</div>
                    <div className={`${iosCard} p-1.5`}>
                        <FreeRow free={data.free} narrow={narrow} active={!narrow && selectedId === FREE}
                                 onOpen={() => { if (selectedId !== FREE) attempt(() => select(FREE)); }} />
                    </div>
                </div>
            )}
        </section>
    );

    const emptyPane = (
        <div className={`${iosCard} flex flex-col items-center gap-3 px-8 py-12 text-center`}>
            <span className="grid h-12 w-12 place-items-center rounded-2xl bg-blue-50 text-blue-600"><MapPin size={22} /></span>
            <div className="text-[15px] font-semibold text-slate-800">{zones.length ? 'Выберите зону слева' : 'Зон пока нет'}</div>
            <p className="max-w-md text-[13px] leading-relaxed text-slate-500">{HOW_IT_WORKS}</p>
            {!zones.length && (
                <button type="button" className={`${iosBtnPrimary} mt-1`} onClick={() => attempt(() => select(NEW))}>
                    <Plus size={16} /> Добавить зону
                </button>
            )}
        </div>
    );

    const editor = zoneEditor || freeEditor;
    const toolbarButton = 'inline-flex h-9 shrink-0 items-center justify-center gap-1.5 rounded-xl px-3.5 text-[13px] transition active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-50';

    return (
        <div className="flex flex-col gap-4" style={{ fontFamily: APPLE_FONT }} data-qr-zones>
            <div className="flex flex-wrap items-center justify-between gap-3">
                {/* Не повтор подписи шапки, а сводка: сколько зон и где. Как это работает — под «i». */}
                <div className="min-w-0 text-[13px] text-slate-500" data-qr-zones-summary>
                    {data ? zonesSummary(zones) : 'Зоны по городам и офисам'}
                    <InfoHint text={HOW_IT_WORKS} className="ml-1.5 align-middle" />
                </div>
                <div className="flex flex-wrap gap-2">
                    <button type="button" onClick={() => setJournalOpen(true)}
                            className={`${toolbarButton} bg-white font-medium text-slate-700 shadow-[0_1px_2px_rgba(15,23,42,0.04)] ring-1 ring-slate-200/70 hover:bg-slate-50`}>
                        <History size={15} /> Журнал
                    </button>
                    <button type="button" disabled={!data} onClick={() => attempt(() => select(NEW))}
                            className={`${toolbarButton} bg-blue-600 font-semibold text-white shadow-sm hover:bg-blue-700`}>
                        <Plus size={15} /> Добавить зону
                    </button>
                </div>
            </div>
            {/* Пилот (владелец 10.12.2026): место проверяется только у названных учёток — без этой строки
                счётчики зон читались бы как «у 89 человек уже проверяется место». */}
            {data?.pilot?.length > 0 && (
                <div className="flex items-start gap-2.5 rounded-xl bg-blue-50 px-3.5 py-2.5 text-[13px] leading-relaxed text-blue-900 ring-1 ring-blue-100"
                     data-qr-zones-pilot>
                    <FlaskConical size={16} className="mt-0.5 shrink-0 text-blue-600" />
                    <span>
                        Пилот: место сейчас проверяется только у {data.pilot.length === 1
                            ? 'одного сотрудника' : `${data.pilot.length} сотрудников`} — {data.pilot.map((item) => item.name).join(', ')}.
                        Остальным в зонах, как и раньше, хватает QR.
                    </span>
                </div>
            )}
            {narrow ? (editor || list) : (
                <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,360px)_minmax(0,1fr)] 2xl:grid-cols-[minmax(0,400px)_minmax(0,1fr)]">
                    {list}
                    {editor || (data ? emptyPane : null)}
                </div>
            )}
            <JournalSheet open={journalOpen} onClose={() => setJournalOpen(false)} api={api} />
        </div>
    );
}
