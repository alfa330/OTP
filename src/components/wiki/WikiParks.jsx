import React, { useCallback, useEffect, useMemo, useState } from 'react';
import axios from 'axios';
import {
    Archive, ArchiveRestore, Building2, Globe, Loader2, MapPin, Percent,
    Phone, Plus, Search, Tag, Pencil,
} from 'lucide-react';
import {
    iosCard, iosInput, iosBtnPrimary, iosBtnSecondary,
    IosBadge, IosModal, IosSegmented,
} from '../ui/ios';
import useStableCallback from './useStableCallback';
import ParkEditor from './ParkEditor';
import ParkLogoImage from './ParkLogoImage';
import WikiPromotions from './WikiPromotions';
import { numbersFromPark, numbersPayload, parkDraftIssue } from './parkPoints';
import { logoIssue, shrinkLogo } from './parkLogo';
import { absoluteFileUrl } from './fileUrls';

/* Таксопарки и акции.
 *
 * Автономный справочник: к статьям не привязан, живёт своей вкладкой. Данные
 * из вики не переносились — там было 16 парков ровно захардкоженного сида и
 * ноль акций, то есть содержимым никто не пользовался. Переехала механика,
 * заполнять начинают заново.
 *
 * Две половины под одним переключателем: парки и акции ведут одни и те же люди, а
 * список акций над карточками парков отодвигал бы их на второй экран.
 */

const HALVES = [{ value: 'parks', label: 'Таксопарки' }, { value: 'promotions', label: 'Акции' }];

const errText = (e, fallback) => e?.response?.data?.error || e?.message || fallback;

const emptyPark = () => ({
    name: '', city: '', address: '', website: '', commission: '', description: '',
    head_office_id: undefined, logo_file_id: null, logo_url: null, logo_frame: null,
    // Одна пустая строка сразу: номер у парка обязателен, и форма должна
    // показывать это полем, а не пустым местом с кнопкой.
    numbers: numbersFromPark({}),
});

/* Номера парка одной строкой: сперва те, что без офиса, потом офисные.
   Больше двух в карточку не влезает — остальные считаем числом, за ними всё
   равно идут в саму карточку. */
const parkPhones = (park) => [
    ...(park.phones || []),
    ...(park.offices || []).flatMap((link) => link.phones || []),
].map((item) => (typeof item === 'string' ? { phone: item, note: null } : item));

const ParkCard = ({ park, canManage, onEdit, onArchive, onRestore }) => {
    const phones = parkPhones(park);
    return (
        <div className={`${iosCard} p-4`}>
            <div className="flex items-start gap-3">
                <div className="relative grid h-10 w-10 shrink-0 place-items-center overflow-hidden rounded-xl bg-indigo-50 text-indigo-600">
                    {park.logo_url
                        ? <ParkLogoImage url={park.logo_url} frame={park.logo_frame} />
                        : <Building2 size={18} />}
                </div>
                <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-1.5">
                        <span className="text-[14.5px] font-semibold text-slate-900">{park.name}</span>
                        {park.status === 'archived' && <IosBadge tone="amber">В архиве</IosBadge>}
                        {park.offices?.length > 0 && (
                            <IosBadge tone="slate">
                                <MapPin size={11} /> офисов: {park.offices.length}
                            </IosBadge>
                        )}
                        {park.promotions_count > 0 && (
                            <IosBadge tone="blue">
                                <Tag size={11} /> акций: {park.promotions_count}
                            </IosBadge>
                        )}
                    </div>
                    {park.description && (
                        <p className="mt-1 line-clamp-2 text-[12.5px] leading-relaxed text-slate-500">
                            {park.description}
                        </p>
                    )}
                    <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[12px] text-slate-500">
                        {park.city && <span className="flex items-center gap-1"><MapPin size={11} /> {park.city}</span>}
                        {phones.slice(0, 2).map((number) => (
                            <span key={number.phone} className="flex items-center gap-1 tabular-nums">
                                <Phone size={11} /> {number.phone}
                                {number.note && <span className="text-slate-400">· {number.note}</span>}
                            </span>
                        ))}
                        {phones.length > 2 && (
                            <span className="text-slate-400">ещё номеров: {phones.length - 2}</span>
                        )}
                        {park.commission != null && (
                            <span className="flex items-center gap-1 tabular-nums">
                                <Percent size={11} /> комиссия {park.commission}%
                            </span>
                        )}
                        {park.website && (
                            <a
                                href={park.website}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="flex items-center gap-1 text-indigo-600 hover:underline"
                            >
                                <Globe size={11} /> сайт
                            </a>
                        )}
                    </div>
                </div>
                {canManage && (
                    <div className="flex shrink-0 items-center gap-1">
                        <button
                            type="button"
                            onClick={() => onEdit(park)}
                            className="grid h-8 w-8 place-items-center rounded-full text-slate-400 transition hover:bg-blue-50 hover:text-blue-600"
                            aria-label="Изменить парк"
                        >
                            <Pencil size={14} />
                        </button>
                        {park.status === 'active' ? (
                            <button
                                type="button"
                                onClick={() => onArchive(park)}
                                className="grid h-8 w-8 place-items-center rounded-full text-slate-400 transition hover:bg-amber-50 hover:text-amber-600"
                                aria-label="Убрать в архив"
                            >
                                <Archive size={14} />
                            </button>
                        ) : (
                            // Обратный ход обязателен рядом с архивированием: убрать
                            // парк можно было одним нажатием, а вернуть — ничем.
                            <button
                                type="button"
                                onClick={() => onRestore(park)}
                                className="grid h-8 w-8 place-items-center rounded-full text-slate-400 transition hover:bg-emerald-50 hover:text-emerald-600"
                                aria-label="Вернуть из архива"
                            >
                                <ArchiveRestore size={14} />
                            </button>
                        )}
                    </div>
                )}
            </div>
        </div>
    );
};

export default function WikiParks({ base, headers, showToast, spaceId = null }) {
    const toast = useStableCallback(showToast);

    /* Пространство едет в КАЖДОМ запросе вкладки: справочник парков и офисов
       принадлежит пространству, и на чужой парк сервер отвечает «Парк не
       найден» (wiki/routes_structure.request_space). Одним объектом, чтобы
       очередной добавленный запрос не забыл параметр. */
    const req = useMemo(
        () => ({ headers, params: { space_id: spaceId || undefined } }),
        [headers, spaceId],
    );

    const [half, setHalf] = useState('parks');
    const [parks, setParks] = useState([]);
    const [promotions, setPromotions] = useState({ items: [], vocabulary: null });
    /* Все парки — для формы акции и подписей «Все, кроме …»: сам список парков
       сужает строка поиска, и выбрать в форме можно было бы только найденное. */
    const [allParks, setAllParks] = useState([]);
    const [cities, setCities] = useState([]);
    const [offices, setOffices] = useState([]);
    const [canManage, setCanManage] = useState(false);
    const [loading, setLoading] = useState(true);
    const [busy, setBusy] = useState(false);
    const [query, setQuery] = useState('');
    const [draft, setDraft] = useState(null);

    const load = useCallback(() => {
        setLoading(true);
        Promise.all([
            axios.get(`${base}/parks`, {
                ...req,
                params: { ...req.params, ...(query.trim() ? { q: query.trim() } : {}) },
            }),
            axios.get(`${base}/promotions`, req),
            axios.get(`${base}/offices`, req),
        ])
            .then(([parksResponse, promoResponse, officeResponse]) => {
                /* Логотип приезжает относительным адресом (/api/wiki/file/<id>),
                   а страница отдаётся с другого домена, чем API, — без
                   раскрытия браузер искал бы картинку на Pages (fileUrls.js). */
                const found = (parksResponse.data?.items || []).map((park) => ({
                    ...park, logo_url: absoluteFileUrl(park.logo_url, base),
                }));
                setParks(found);
                if (!query.trim()) setAllParks(found);
                setCanManage(!!parksResponse.data?.can_manage);
                setPromotions({ items: promoResponse.data?.items || [],
                                vocabulary: promoResponse.data?.vocabulary || null });
                setOffices((officeResponse.data?.items || [])
                    .filter((office) => office.status === 'active'));
            })
            .catch((e) => toast(errText(e, 'Не удалось загрузить справочник'), 'error'))
            .finally(() => setLoading(false));
    }, [base, req, query, toast]);

    useEffect(() => {
        const timer = setTimeout(load, query ? 250 : 0);
        return () => clearTimeout(timer);
    }, [load, query]);

    /* Города нужны только форме акции — берём их, когда открыли «Акции» и есть кому
       править. Не загрузились — поле останется пустым списком, остальное работает. */
    const needCities = half === 'promotions' && canManage && cities.length === 0;
    useEffect(() => {
        if (!needCities) return undefined;
        let alive = true;
        axios.get(`${base}/cities`, req)
            .then((response) => {
                if (alive) setCities((response.data?.items || []).filter((city) => city.status !== 'archived'));
            })
            .catch((e) => { if (alive) toast(errText(e, 'Не удалось загрузить города'), 'error'); });
        return () => { alive = false; };
    }, [needCities, base, req, toast]);

    /* Логотип уходит на сервер сразу, отдельным запросом, а в парк ложится
       один id. Возврат null — отказ: форма оставляет прежнюю картинку, а
       причину человек уже прочитал тостом. */
    const uploadLogo = async (file) => {
        const issue = logoIssue(file);
        if (issue) { toast(issue, 'error'); return null; }
        try {
            const { blob, name, ratio } = await shrinkLogo(file);
            const form = new FormData();
            form.append('file', blob, name);
            const response = await axios.post(`${base}/parks/logo`, form, req);
            return {
                file_id: response.data?.file_id,
                url: absoluteFileUrl(response.data?.url, base),
                // Соотношение сторон исходника — основа ракурса: по нему плитка
                // знает геометрию картинки ещё до её загрузки.
                ratio,
            };
        } catch (e) {
            toast(errText(e, 'Не удалось загрузить логотип'), 'error');
            return null;
        }
    };

    const save = () => {
        const payload = {
            name: draft.name,
            city: draft.city || null,
            // Адрес парка — ссылка на офис; null снимает её.
            head_office_id: draft.head_office_id ?? null,
            website: draft.website || null,
            description: draft.description || null,
            commission: draft.commission === '' ? null : Number(draft.commission),
            // null снимает логотип: ключ есть всегда, иначе «Убрать» ничего бы
            // не меняло — сервер читает именно наличие ключа.
            logo_file_id: draft.logo_file_id || null,
            // Ракурс едет рядом с логотипом: null — «как раньше», середина.
            logo_frame: draft.logo_file_id ? (draft.logo_frame || null) : null,
            numbers: numbersPayload(draft.numbers),
        };
        setBusy(true);
        const request = draft.id
            ? axios.patch(`${base}/parks/${draft.id}`, payload, req)
            : axios.post(`${base}/parks`, payload, req);
        request
            .then(() => { toast(draft.id ? 'Парк обновлён' : 'Парк добавлен', 'success'); setDraft(null); load(); })
            .catch((e) => toast(errText(e, 'Не удалось сохранить'), 'error'))
            .finally(() => setBusy(false));
    };

    const archive = (park) => {
        setBusy(true);
        axios.delete(`${base}/parks/${park.id}`, req)
            .then(() => { toast('Парк убран в архив', 'success'); load(); })
            .catch((e) => toast(errText(e, 'Не удалось'), 'error'))
            .finally(() => setBusy(false));
    };

    const restore = (park) => {
        setBusy(true);
        axios.patch(`${base}/parks/${park.id}`, { status: 'active' }, req)
            .then(() => { toast('Парк возвращён из архива', 'success'); load(); })
            .catch((e) => toast(errText(e, 'Не удалось вернуть'), 'error'))
            .finally(() => setBusy(false));
    };

    const draftIssue = parkDraftIssue(draft);
    const showParks = half === 'parks';

    return (
        <div className="space-y-5">
            <div className="flex flex-wrap items-center gap-2">
                <IosSegmented ariaLabel="Что показать" options={HALVES} value={half} onChange={setHalf} slide />
                <div className="relative min-w-[200px] flex-1">
                    <Search size={16} className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-slate-400" />
                    <input
                        className={`${iosInput} pl-10`}
                        value={query}
                        onChange={(e) => setQuery(e.target.value)}
                        placeholder={showParks ? 'Поиск по названию или городу' : 'Поиск по акциям'}
                    />
                </div>
                {showParks && canManage && (
                    <button type="button" className={iosBtnPrimary} onClick={() => setDraft(emptyPark())}>
                        <Plus size={15} /> Парк
                    </button>
                )}
            </div>

            {!showParks && (loading && promotions.vocabulary === null ? (
                <div className={`${iosCard} flex items-center justify-center gap-2 py-12 text-slate-400`}>
                    <Loader2 size={16} className="animate-spin" />
                    <span className="text-[13px]">Загружаем…</span>
                </div>
            ) : (
                <WikiPromotions base={base} req={req} toast={toast} items={promotions.items}
                                parks={allParks} cities={cities} vocabulary={promotions.vocabulary}
                                /* Словарь «Кому» приходит с сервера; без него форма записала бы не всё. */
                                canManage={canManage && Boolean(promotions.vocabulary)}
                                query={query} onChanged={load} />
            ))}

            {showParks && <section className="space-y-1.5">
                {loading && (
                    <div className={`${iosCard} flex items-center justify-center gap-2 py-12 text-slate-400`}>
                        <Loader2 size={16} className="animate-spin" />
                        <span className="text-[13px]">Загружаем…</span>
                    </div>
                )}

                {!loading && parks.length === 0 && (
                    <div className={`${iosCard} flex flex-col items-center gap-2 px-6 py-14 text-center`}>
                        <div className="grid h-12 w-12 place-items-center rounded-2xl bg-slate-100 text-slate-400">
                            <Building2 size={22} />
                        </div>
                        <div className="text-[15px] font-semibold text-slate-900">
                            {query ? 'Ничего не найдено' : 'Справочник пуст'}
                        </div>
                        <p className="max-w-sm text-[13px] leading-relaxed text-slate-500">
                            {query
                                ? 'Попробуйте изменить запрос.'
                                : canManage
                                    ? 'Добавьте первый таксопарк — данные из старой вики не переносились, там был только демонстрационный набор.'
                                    : 'Справочник ещё не заполнен.'}
                        </p>
                    </div>
                )}

                {!loading && parks.length > 0 && (
                    <div className="grid grid-cols-1 gap-3 lg:grid-cols-2">
                        {parks.map((park) => (
                            <ParkCard
                                key={park.id}
                                park={park}
                                canManage={canManage}
                                onEdit={(p) => setDraft({
                                    id: p.id, name: p.name, city: p.city || '',
                                    address: p.address || '',
                                    /* Ссылка — из head_office_id, а не из показанного
                                       офиса: головной офис, убранный в архив, сервер
                                       не показывает (head_office: null), но ссылку
                                       хранит, и сохранение парка не должно её стирать —
                                       вернут офис из архива, и он снова встанет головным. */
                                    head_office_id: p.head_office_id ?? undefined,
                                    website: p.website || '', description: p.description || '',
                                    commission: p.commission ?? '',
                                    logo_file_id: p.logo_file_id || null,
                                    logo_url: p.logo_url || null,
                                    logo_frame: p.logo_frame || null,
                                    numbers: numbersFromPark(p),
                                })}
                                onArchive={archive}
                                onRestore={restore}
                            />
                        ))}
                    </div>
                )}
            </section>}

            <IosModal
                open={!!draft}
                onClose={() => setDraft(null)}
                title={draft?.id ? 'Изменить парк' : 'Новый таксопарк'}
                maxWidth="max-w-xl"
                footer={(
                    <>
                        {draftIssue && (
                            <span className="mr-auto max-w-[55%] text-left text-[11.5px] leading-snug text-amber-600">
                                {draftIssue}
                            </span>
                        )}
                        <button type="button" className={iosBtnSecondary} onClick={() => setDraft(null)}>
                            Отмена
                        </button>
                        <button
                            type="button"
                            className={iosBtnPrimary}
                            disabled={busy || !!draftIssue}
                            onClick={save}
                        >
                            {busy && <Loader2 size={14} className="animate-spin" />} Сохранить
                        </button>
                    </>
                )}
            >
                {draft && (
                    <ParkEditor draft={draft} setDraft={setDraft} offices={offices}
                                onUploadLogo={uploadLogo} />
                )}
            </IosModal>
        </div>
    );
}
