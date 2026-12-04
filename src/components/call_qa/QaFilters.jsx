import React, { useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { SlidersHorizontal, X, Search, Bookmark, BookmarkPlus, Download, Trash2, Users2, Tag, Info } from 'lucide-react';
import {
    iosCard, iosGroupLabel, iosInput, iosBtnPrimary, iosBtnSecondary, IosSegmented, IosMenu,
    IosModal, IosToggle, IosHint,
} from '../ui/ios';
import CustomSelect from '../ui/CustomSelect';
import IosDateRangePicker, { isoDate } from '../ui/DateRangePicker';
import { PERIOD_VIEWS, quickPeriods } from '../ui/periodRange';
import {
    EMPTY_FILTERS, NO_GROUP, countActiveFilters, activeFilterChips, operatorsMatching,
    clampScore, reasonsAllowed, filtersToParams, countMarketingFilters, clearMarketing,
    MARKETING_CHIP_KEYS, NONE_BUCKET, scaleOnlyDirectionIds, clampConf, DISPUTED_CONF_MAX,
    filterGridColumns,
} from './filters';

/* Панель фильтров раздела «ИИ-оценка»: период, направление, группа, сотрудник,
 * балл ИИ, наличие оценки человека и поиск.
 *
 * Форма повторяет «Касания» (src/components/cdr/TouchesView.jsx:356) — это канон
 * фильтров в проекте, и он же стоит в «Чатах Wazzup» и в базе разборов соседней
 * вкладки:
 *
 *   1) ВИДИМАЯ ПОЛОСА — период и поиск. С них начинается работа с любым списком,
 *      и прятать их за кнопкой значит требовать лишний клик на каждый заход.
 *   2) КНОПКА «Фильтры · N» — за ней остальное, что нужно реже. Синяя, когда
 *      что-то отобрано, серая — когда нет.
 *   3) КАРТОЧКА-СЕТКА под полосой: подписи заглавными (iosGroupLabel) уместны
 *      именно здесь — это второй уровень, где без подписи не догадаться, что
 *      значит «Все группы».
 *   4) ЧИПЫ отобранного — сразу под полосой, ДО панели: так они не прыгают вниз
 *      при её раскрытии и видны, даже когда панель свёрнута (порядок «Посылок»,
 *      ParcelsView.jsx:696).
 *
 * Первая версия была карточкой-анкетой на четыре колонки с заглавными подписями
 * над КАЖДЫМ полем, включая период и поиск. Такой формы в проекте нет нигде: она
 * читается как форма ввода данных, а не как отбор.
 *
 * Фильтрует СЕРВЕР (см. call_qa.api._list_filters_predicate). Клиентская
 * фильтрация разошлась бы со счётчиком «Показано N из M»: сервер считает total
 * по всей выборке, а не по загруженной странице.
 */

/* Период раздела (задача #389): год, месяц, день или диапазон и четыре быстрых
   периода — «Сегодня», «Неделя», «Месяц», «Весь период». Раньше «Весь период»
   не давали: в ряд четвёртая кнопка не вставала. У календаря периода быстрые
   периоды — сеткой 2 × 2, и места хватает. */
const PERIOD_PRESETS = quickPeriods();
/* ИИ-оценка ведётся с 2026 года: раньше оценённых дней нет, и календарь не
   предлагает заведомо пустые годы и месяцы. */
export const QA_FIRST_DAY = '2026-01-01';

/** Период раздела — один на все вкладки, где он что-то отбирает: «Очередь»,
    «Чаты», «Звонки» (внутри панели), «Обзор», «Сводка» и «База разборов»
    (одно это поле над вкладкой). Живёт в тех же date_from/date_to отбора
    CallQaView, поэтому выбранный на одной вкладке период действует и на
    соседних — как и остальной отбор. */
export function QaPeriodField({ filters, onChange, disabled = false }) {
    const value = filters || EMPTY_FILTERS;
    return (
        <IosDateRangePicker
            disabled={disabled}
            from={value.date_from || ''}
            to={value.date_to || ''}
            min={QA_FIRST_DAY}
            max={isoDate(new Date())}
            presets={PERIOD_PRESETS}
            views={PERIOD_VIEWS}
            onChange={({ from, to }) => onChange?.({ ...value, date_from: from || '', date_to: to || '' })}
        />
    );
}

const REVIEWED_OPTIONS = [
    { value: '', label: 'Все' },
    { value: 'no', label: 'Только ИИ' },
    { value: 'yes', label: 'С оценкой' },
];

/* «Спорные» (IC-351, владелец 04.12.2026: «переключаешь на спорное, потом можно
   ввести процент уверенности, ниже которого будут выходить результаты»). */
const DISPUTED_OPTIONS = [
    { value: '', label: 'Все' },
    { value: 'yes', label: 'Спорные' },
];
const CONFIDENCE_HINT = 'ИИ пишет у каждого критерия, насколько он уверен в оценке. '
    + '«Все» — без этого отбора. «Спорные» — разговоры, где хотя бы в одном критерии '
    + `уверенность ИИ не выше указанной: ${DISPUTED_CONF_MAX}% — как у метки «Спорное», меньше — строже.`;

/* Маркетинговые переключатели (ТЗ #317). Значения — те же, что понимает
   сервер (call_qa/marketing/filters.py: STAGE_MODES, HANDLER_MODES). */
const STAGE_MODE_OPTIONS = [
    { value: '', label: 'Сейчас' },
    { value: 'at_call', label: 'На момент разговора' },
];
const HANDLER_MODE_OPTIONS = [
    { value: '', label: 'Говорил' },
    { value: 'crm', label: 'Ответственный' },
];

/* Значения двухуровневого селектора канала: канал и его кампании в одном
   списке, кампании — под своим каналом. Префикс отличает уровень, потому что
   имя кампании может совпасть с кодом канала («olx»); кампания хранится парой
   «канал|кампания». */
const CH = 'ch:';
const CP = 'cp:';
const encodeChannelValues = (filters) => [
    ...(filters.channels || []).map((code) => CH + code),
    ...(filters.campaigns || []).map((value) => CP + value),
];
const decodeChannelValues = (values) => ({
    channels: values.filter((v) => v.startsWith(CH)).map((v) => v.slice(CH.length)),
    campaigns: values.filter((v) => v.startsWith(CP)).map((v) => v.slice(CP.length)),
});
const U = 'u:';
const G = 'g:';
const K = 'k:';   // учётка CRM без сотрудника портала: «k:amo:8303491»
const encodeHandlerValues = (filters) => [
    ...(filters.handler_ids || []).map((id) => U + id),
    ...(filters.handler_group_ids || []).map((id) => G + id),
    ...(filters.handler_keys || []).map((key) => K + key),
];
const decodeHandlerValues = (values) => ({
    handler_ids: values.filter((v) => v.startsWith(U)).map((v) => v.slice(U.length)),
    handler_group_ids: values.filter((v) => v.startsWith(G)).map((v) => v.slice(G.length)),
    handler_keys: values.filter((v) => v.startsWith(K)).map((v) => v.slice(K.length)),
});


export default function QaFilters(props) {
    const {
        filters, onChange, apiBaseUrl, withAccessTokenHeader, department, subject,
        // Балл ИИ и «есть ли оценка человека» показываем только там, где оценка
        // уже существует. В очереди ревью каждая карточка по определению не
        // проверена человеком, и фильтр «с оценкой» вернул бы там пусто всегда.
        showScoreFilters = true,
        showReviewedFilter = true,
        /* «Уверенность ИИ» («Спорные», IC-351) — только в очереди ревью: её просили
           там, и метка «Спорное», с которой поле совпадает при 60%, есть только там. */
        showConfidenceFilter = false,
        canExport = false,
        showToast,
        /* «База разборов»: из отбора к правилам каталога относятся только оси
           сделки (ТЗ #317, п. 2.1). Период, поиск, пресеты и выгрузка там не
           действуют, поэтому и не показываются — панель без них честнее, чем
           с органами, которые ничего не меняют. */
        marketingOnly = false,
        /* Кому открыт модуль маркетинга (ТЗ #317, раздел 3) — решает сервер.
           Без доступа: ни блока сделки, ни пресетов, ни выгрузки, и их
           справочники даже не запрашиваются. */
        marketingAccess = false,
        /* Пока в «Базе разборов» правят правило, период не меняется: новый период
           перерисовал бы каталог и молча унёс набранную правку. */
        periodDisabled = false,
    } = props;

    const headers = () => (withAccessTokenHeader ? withAccessTokenHeader() : {});
    const [open, setOpen] = useState(false);
    const [options, setOptions] = useState(null);   // null = ещё не загружены
    /* Маркетинговый справочник (ТЗ #317): парки, каналы с кампаниями, этапы,
       причины, ответственные. null — ещё не загружен; {available:false} —
       модуль не развернулся или связей ещё нет, и блок не рисуется вовсе. */
    const [marketing, setMarketing] = useState(null);
    const [presets, setPresets] = useState({ items: [], can_share: false });
    const [saveOpen, setSaveOpen] = useState(false);
    const [presetName, setPresetName] = useState('');
    const [presetShared, setPresetShared] = useState(false);
    const [busy, setBusy] = useState('');   // 'save' | 'delete' | 'export' | ''
    /* Поля, которые НАБИРАЮТ, а не выбирают: поиск и границы балла. Запрос на
       каждое нажатие — это и лишняя нагрузка, и мигающий список: «90» уходило
       двумя запросами, а «100» ушло бы тремя, причём промежуточный «10» дал бы
       на секунду совсем другую выборку. Держим их в черновике и переносим в
       фильтры с задержкой; в зависимостях эффекта — ПРИМИТИВ, а не колбэк:
       нестабильная функция в deps сбрасывала бы таймер на каждом рендере, и
       задержка не срабатывала бы никогда. */
    const [draft, setDraft] = useState({
        q: filters?.q || '', score_min: filters?.score_min || '', score_max: filters?.score_max || '',
        deal_id: filters?.deal_id || '', conf_max: filters?.conf_max || '',
    });
    const draftSignature = JSON.stringify([draft.q, draft.score_min, draft.score_max, draft.deal_id,
                                           draft.conf_max]);
    const optionsRequest = useRef({ id: 0, controller: null });
    /* Отбор на момент срабатывания задержки, а не на момент набора: за 350 мс человек
       успевает выбрать сотрудника или нажать «Все» у «Спорных», и отбор из замыкания
       вернул бы снятое и откатил выбранное. */
    const filtersRef = useRef(filters);
    filtersRef.current = filters;

    /* Сброс отбора при смене отдела делает НЕ панель, а владелец состояния
       (CallQaView, changeDepartment). Пока это жило здесь, эффект срабатывал и
       на монтировании: панель показывается только на трёх вкладках, и уход на
       «Обзор» с возвратом обратно стирал выставленные фильтры. */
    useEffect(() => {
        if (!apiBaseUrl || !department) return undefined;
        // Справочник принадлежит отделу и вкладке: пока летит новый запрос,
        // прежние фамилии — это фамилии чужого отдела.
        setOptions(null);
        optionsRequest.current.controller?.abort();
        const controller = new AbortController();
        const requestId = optionsRequest.current.id + 1;
        optionsRequest.current = { id: requestId, controller };
        axios.get(`${apiBaseUrl}/api/ai-qa/filter-options`, {
            params: { department, ...(subject ? { subject } : {}) },
            headers: headers(), signal: controller.signal,
        })
            .then((r) => {
                if (requestId !== optionsRequest.current.id) return;
                setOptions({ directions: r.data?.directions || [],
                             groups: r.data?.groups || [],
                             operators: r.data?.operators || [] });
            })
            .catch((error) => {
                if (axios.isCancel(error) || requestId !== optionsRequest.current.id) return;
                // Справочник не пришёл — панель остаётся с периодом, поиском и
                // баллом: они работают без него. Пустые селекторы честнее
                // отказа во всей панели.
                setOptions({ directions: [], groups: [], operators: [] });
            });
        return () => controller.abort();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [apiBaseUrl, department, subject]);

    useEffect(() => () => optionsRequest.current.controller?.abort(), []);

    /* Маркетинговый справочник — отдельным запросом, а не в filter-options:
       у него свои семь JOIN'ов, и пока модуль не развернулся, основная панель
       не должна ждать его отказа. Отдел и вкладка те же, что у справочника
       людей: значения считаются по той же выборке, что и списки. */
    useEffect(() => {
        if (!apiBaseUrl || !department || !marketingAccess) {
            setMarketing(null);
            return undefined;
        }
        const controller = new AbortController();
        setMarketing(null);
        axios.get(`${apiBaseUrl}/api/ai-qa/marketing-options`, {
            params: { department, ...(subject ? { subject } : {}) },
            headers: headers(), signal: controller.signal,
        })
            .then((r) => setMarketing(r.data || { available: false }))
            .catch((error) => {
                if (axios.isCancel(error)) return;
                setMarketing({ available: false });
            });
        return () => controller.abort();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [apiBaseUrl, department, subject, marketingAccess]);

    const loadPresets = () => {
        if (!apiBaseUrl || !department || marketingOnly || !marketingAccess) return;
        axios.get(`${apiBaseUrl}/api/ai-qa/presets`, { params: { department }, headers: headers() })
            .then((r) => setPresets({ items: r.data?.items || [], can_share: !!r.data?.can_share }))
            .catch(() => setPresets({ items: [], can_share: false }));
    };
    /* marketingOnly в зависимостях: панель одна на все вкладки, и после
       «Базы разборов» (где пресеты не грузятся) при смене там отдела
       «Звонки» показывали бы пресеты прежнего отдела. */
    // eslint-disable-next-line react-hooks/exhaustive-deps
    useEffect(loadPresets, [apiBaseUrl, department, marketingOnly, marketingAccess]);

    /* Пресет восстанавливает отбор ЦЕЛИКОМ и заменяет текущий, а не дополняет:
       «TikTok за неделю» поверх уже выставленного сотрудника дал бы отбор,
       которого никто не сохранял. */
    const applyPreset = (preset) => {
        onChange?.({ ...EMPTY_FILTERS, ...(preset.filters || {}) });
    };

    const savePreset = async () => {
        if (!presetName.trim()) return;
        setBusy('save');
        try {
            await axios.post(`${apiBaseUrl}/api/ai-qa/presets`, {
                department, name: presetName.trim(), shared: presetShared,
                filters: filters || EMPTY_FILTERS,
            }, { headers: headers() });
            setSaveOpen(false); setPresetName(''); setPresetShared(false);
            loadPresets();
            showToast?.('Пресет сохранён', 'success');
        } catch (error) {
            showToast?.(error?.response?.data?.error || 'Не удалось сохранить пресет', 'error');
        } finally {
            setBusy('');
        }
    };

    const deletePreset = async (preset) => {
        if (!window.confirm(`Удалить пресет «${preset.name}»?`)) return;
        setBusy('delete');
        try {
            await axios.delete(`${apiBaseUrl}/api/ai-qa/presets/${preset.id}`, { headers: headers() });
            loadPresets();
        } catch (error) {
            showToast?.(error?.response?.data?.error || 'Не удалось удалить пресет', 'error');
        } finally {
            setBusy('');
        }
    };

    /* Выгрузка идёт с теми же параметрами, что и список: файл обязан содержать
       ровно то, что на экране. Через axios с blob, а не ссылкой <a href>:
       токен живёт в заголовке, и голая ссылка ушла бы без него. */
    const exportFile = async (format) => {
        setBusy('export');
        try {
            const response = await axios.get(`${apiBaseUrl}/api/ai-qa/export`, {
                params: { department, format, ...(subject ? { subject } : {}),
                          ...filtersToParams(filters) },
                headers: headers(), responseType: 'blob',
            });
            const disposition = response.headers?.['content-disposition'] || '';
            const match = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
            const name = match ? decodeURIComponent(match[1]) : `Разборы.${format}`;
            const url = URL.createObjectURL(response.data);
            const link = document.createElement('a');
            link.href = url; link.download = name;
            document.body.appendChild(link); link.click(); link.remove();
            URL.revokeObjectURL(url);
            const rows = Number(response.headers?.['x-rows']);
            if (response.headers?.['x-truncated'] === '1') {
                showToast?.(`Выгружены первые ${rows} строк — отбор больше, сузьте период`, 'warning');
            } else if (Number.isFinite(rows)) {
                showToast?.(`Выгружено строк: ${rows}`, 'success');
            }
        } catch (error) {
            showToast?.('Не удалось выгрузить файл', 'error');
        } finally {
            setBusy('');
        }
    };

    // Набираемые поля живут своей жизнью; в фильтры значения уезжают с задержкой.
    useEffect(() => {
        const current = filters || EMPTY_FILTERS;
        const next = { q: draft.q.trim(), score_min: draft.score_min, score_max: draft.score_max,
                       deal_id: draft.deal_id.replace(/\D/g, ''), conf_max: draft.conf_max };
        if (next.q === (current.q || '') && next.score_min === (current.score_min || '')
            && next.score_max === (current.score_max || '')
            && next.deal_id === (current.deal_id || '')
            && next.conf_max === (current.conf_max || '')) return undefined;
        const timer = window.setTimeout(
            () => onChange?.({ ...(filtersRef.current || EMPTY_FILTERS), ...next }), 350);
        return () => window.clearTimeout(timer);
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [draftSignature]);

    /* Внешний сброс («сбросить», крестик на чипе, смена отдела) обязан очистить
       и черновик — иначе поле осталось бы заполненным и через 350 мс вернуло бы
       только что снятый фильтр обратно. */
    const externalSignature = `${filters?.q || ''} ${filters?.score_min || ''} ${filters?.score_max || ''} ${filters?.deal_id || ''} ${filters?.conf_max || ''}`;
    useEffect(() => {
        setDraft((state) => {
            const next = { q: filters?.q || '', score_min: filters?.score_min || '',
                           score_max: filters?.score_max || '', deal_id: filters?.deal_id || '',
                           conf_max: filters?.conf_max || '' };
            const changed = ['q', 'score_min', 'score_max', 'deal_id', 'conf_max']
                .some((key) => String(state[key]).trim() !== String(next[key]));
            return changed ? next : state;
        });
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [externalSignature]);

    const value = filters || EMPTY_FILTERS;
    const directions = options?.directions || [];
    const groups = options?.groups || [];
    const operators = options?.operators || [];
    /* На кнопке «Фильтры · N» — только отобранное в панели: период стоит рядом
       своим календарём, и «· 1» за один период звало бы искать его в панели. */
    const activeCount = marketingOnly ? countMarketingFilters(value)
        : countActiveFilters({ ...value, date_from: '', date_to: '' });
    const allChips = activeFilterChips(value, { directions, groups, operators,
                                               marketing: marketing || {} });
    /* Чипа «Период» нет: календарь стоит тут же и сам подписывает период
       («Ноябрь 2026»), а снимается кнопкой «Весь период» в календаре (#389). Второй
       подписью того же — «01.11 — 30.11» под «Ноябрь 2026» — был бы шум. */
    const chips = (marketingOnly
        ? allChips.filter((chip) => MARKETING_CHIP_KEYS.includes(chip.key))
        : allChips).filter((chip) => chip.key !== 'period');
    const marketingReady = !!marketing?.available;
    const set = (fields) => onChange?.({ ...value, ...fields });

    /* Сотрудники сужаются уже выбранными направлением и группой: список из
       полусотни фамилий, половина которых не относится к отобранному, — это не
       фильтр, а поиск иголки. Рядом с именем стоит число его оценок: по нему
       видно, кого вообще есть смысл выбирать. */
    const scaleOnlyIds = scaleOnlyDirectionIds(directions);
    const operatorOptions = [
        { value: null, label: 'Все сотрудники' },
        ...operatorsMatching(operators, value, scaleOnlyIds).map((person) => ({
            value: person.id,
            label: `${person.name}${person.evaluations ? ` · ${person.evaluations}` : ''}`
                + (person.fired ? ' · уволен' : ''),
        })),
    ];

    const groupOptions = [
        { value: null, label: 'Все группы' },
        ...groups.map((group) => ({ value: group.id, label: `${group.name} · ${group.operators}` })),
        // Корзина внизу и подписана словами: у части звонков из АТС учётной
        // записи нет вовсе, и без неё сумма по группам не сходилась бы с общим
        // числом оценок, а строки молча исчезали бы из любого разреза.
        { value: NO_GROUP, label: 'Без группы' },
    ];

    const directionOptions = [
        { value: null, label: 'Все направления' },
        ...directions.map((item) => ({ value: item.id, label: item.name })),
    ];

    /* «Сбросить» в «Базе разборов» снимает только оси сделки: остальной отбор
       там не виден, и молча стирать его — значит потерять период, выставленный
       во «Звонках». */
    /* «Сбросить» снимает отбор, а не период: период — общий для раздела и
       меняется своим календарём («Весь период»). */
    const resetAll = () => onChange?.(marketingOnly ? clearMarketing(value)
        : { ...EMPTY_FILTERS, date_from: value.date_from || '', date_to: value.date_to || '' });
    const chipsRow = chips.length > 0 && (
        <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
            {chips.map((chip) => (
                <button
                    key={chip.key}
                    type="button"
                    onClick={() => onChange?.(chip.next)}
                    title={`Убрать: ${chip.name || chip.label}`}
                    className="inline-flex max-w-full items-center gap-1 rounded-full bg-white px-2.5 py-1 text-[12.5px] text-slate-700 ring-1 ring-slate-200/80 transition hover:bg-slate-50"
                >
                    {/* Имени может не быть: у групп с названием «Группа
                        Тестбаевой» оно дублировало бы значение (см.
                        chipName в filters.js), и тогда чип — одно значение. */}
                    {chip.name && <span className="text-slate-400">{chip.name}</span>}
                    <span className="truncate font-medium">{chip.label}</span>
                    <X size={12} className="shrink-0 text-slate-400" />
                </button>
            ))}
            <button
                type="button"
                onClick={resetAll}
                className="px-1.5 text-[12.5px] font-medium text-slate-500 hover:text-slate-800"
            >
                сбросить
            </button>
        </div>
    );
    const toggleButton = (label) => (
        <button
            type="button"
            onClick={() => setOpen((state) => !state)}
            aria-expanded={open}
            className={`${activeCount ? iosBtnPrimary : iosBtnSecondary} shrink-0`}
        >
            <SlidersHorizontal size={14} />
            {label}{activeCount ? ` · ${activeCount}` : ''}
        </button>
    );

    if (marketingOnly) {
        /* «База разборов»: период (#389 — правила за выбранные дни разбора) и,
           если у отдела есть сделки, отбор по сделке. У отдела без сделок
           (СЗоВ, Тез КЦ) отбирать правила по сделке нечем — остаётся период. */
        return (
            <div>
                <section className="flex flex-wrap items-center gap-2.5">
                    <QaPeriodField filters={value} onChange={onChange} disabled={periodDisabled} />
                    {marketingReady && toggleButton('Отбор по сделке')}
                </section>
                {marketingReady && chipsRow}
                {marketingReady && open && (
                    <div className="mt-3">
                        <MarketingFilters value={value} set={set} marketing={marketing}
                                          groups={groups} operators={operators}
                                          draft={draft} setDraft={setDraft} standalone />
                    </div>
                )}
            </div>
        );
    }

    return (
        <div>
            {/* Полоса, с которой начинают: период и поиск. Остальное — за кнопкой. */}
            <section className="flex flex-col gap-2.5 sm:flex-row sm:items-center">
                <QaPeriodField filters={value} onChange={onChange} />
                <div className="relative sm:flex-1">
                    <Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" />
                    <input
                        type="search"
                        className={`${iosInput} pl-9`}
                        value={draft.q}
                        onChange={(event) => setDraft((state) => ({ ...state, q: event.target.value }))}
                        placeholder="Сотрудник или номер — хватит фамилии"
                    />
                </div>
                {toggleButton('Фильтры')}
                {/* Пресеты и выгрузка — рядом с «Фильтрами», а не внутри панели:
                    сохранённый отбор применяют, не раскрывая её. Меню, а не два
                    ряда кнопок: пресетов бывает десяток, и в полосе им не место. */}
                {marketingAccess && (
                <IosMenu
                    trigger={{ icon: <Bookmark size={14} />, text: 'Пресеты' }}
                    label="Пресеты"
                    disabled={busy === 'save' || busy === 'delete'}
                    items={[
                        ...presets.items.map((preset) => ({
                            key: `apply-${preset.id}`,
                            label: preset.name,
                            icon: preset.shared ? Users2 : Bookmark,
                            hint: preset.shared ? 'общий' : '',
                            onSelect: () => applyPreset(preset),
                        })),
                        activeCount > 0 && {
                            key: 'save', label: 'Сохранить текущий отбор…', icon: BookmarkPlus,
                            separatorBefore: presets.items.length > 0,
                            onSelect: () => setSaveOpen(true),
                        },
                        ...presets.items
                            .filter((preset) => !preset.shared || presets.can_share)
                            .map((preset, index) => ({
                                key: `delete-${preset.id}`,
                                label: `Удалить «${preset.name}»`,
                                icon: Trash2, danger: true,
                                separatorBefore: index === 0,
                                onSelect: () => deletePreset(preset),
                            })),
                    ]}
                />
                )}
                {canExport && marketingAccess && (
                    <IosMenu
                        trigger={{ icon: <Download size={14} />, text: busy === 'export' ? 'Выгружаем…' : 'Выгрузить' }}
                        label={busy === 'export' ? 'Выгружаем…' : 'Выгрузить'}
                        disabled={busy === 'export'}
                        items={[
                            { key: 'xlsx', label: 'Excel (.xlsx)', icon: Download, onSelect: () => exportFile('xlsx') },
                            { key: 'csv', label: 'CSV', icon: Download, onSelect: () => exportFile('csv') },
                        ]}
                    />
                )}
            </section>

            <IosModal open={saveOpen} onClose={() => setSaveOpen(false)} title="Сохранить отбор"
                      subtitle="Пресет хранит все выставленные фильтры, включая период"
                      footer={(
                          <div className="flex justify-end gap-2">
                              <button type="button" className={iosBtnSecondary} onClick={() => setSaveOpen(false)}>Отмена</button>
                              <button type="button" className={iosBtnPrimary} disabled={!presetName.trim() || busy === 'save'}
                                      onClick={savePreset}>Сохранить</button>
                          </div>
                      )}>
                <div className="space-y-3">
                    <input type="text" className={iosInput} value={presetName} maxLength={80}
                           onChange={(event) => setPresetName(event.target.value)}
                           placeholder="Например: TikTok · Jana · отказы"
                           onKeyDown={(event) => { if (event.key === 'Enter') savePreset(); }} />
                    {/* Общий пресет — только тому, кто вправе его завести
                        (руководитель маркетинга, админ): аналитику этот
                        переключатель не показывается, а не показывается
                        задизейбленным — мёртвый орган в форме читается как
                        поломка. */}
                    {presets.can_share && (
                        <label className="flex items-center justify-between gap-3 text-[13.5px] text-slate-700">
                            <span>Общий для отдела</span>
                            <IosToggle checked={presetShared} onChange={setPresetShared} />
                        </label>
                    )}
                </div>
            </IosModal>

            {/* Чипы СРАЗУ под полосой, до панели: так они не прыгают вниз при её
                раскрытии и видны, даже когда панель свёрнута — иначе снаружи
                торчит только число, и человек не помнит, что именно отобрано. */}
            {chipsRow}
            {/* Три колонки, а не четыре: у «Звонков» и «Чатов» фильтров пять, и в
                ряду по четыре «Балл ИИ» повисал один во втором ряду, а панель
                выглядела оборванной. По три ряды складываются осмысленно — «кого
                смотрим» и «какие оценки». В «Очереди ревью» полей четыре (кто +
                «Уверенность ИИ») — там четыре колонки и ровно один полный ряд
                (filterGridColumns). */}
            {open && (
                <section className={`${iosCard} mt-3 grid grid-cols-1 gap-3 p-3.5 sm:grid-cols-2 ${filterGridColumns({
                    showReviewed: showReviewedFilter, showScore: showScoreFilters,
                    showConfidence: showConfidenceFilter })}`}>
                    <label className="block space-y-1.5">
                        <span className={iosGroupLabel}>Направление</span>
                        <CustomSelect
                            value={value.direction_id}
                            /* Сотрудник принадлежит направлению и группе: оставить
                               его выбранным после смены верхнего уровня — значит
                               показать пустой список при заполненной панели. Но если он
                               подходит и под новое направление (шкала обзвона людей не
                               сужает), сброс только мешал бы смотреть его же по двум шкалам. */
                            onChange={(next) => {
                                const direction = next || null;
                                const keep = value.operator_id != null && operatorsMatching(
                                    operators, { ...value, direction_id: direction }, scaleOnlyIds)
                                    .some((person) => String(person.id) === String(value.operator_id));
                                set({ direction_id: direction, operator_id: keep ? value.operator_id : null });
                            }}
                            options={directionOptions}
                            placeholder="Все направления"
                            variant="ios"
                            ariaLabel="Направление"
                        />
                    </label>
                    <label className="block space-y-1.5">
                        <span className={iosGroupLabel}>Группа</span>
                        <CustomSelect
                            value={value.group_id}
                            onChange={(next) => set({ group_id: next || null, operator_id: null })}
                            options={groupOptions}
                            placeholder="Все группы"
                            variant="ios"
                            searchable
                            ariaLabel="Группа"
                        />
                    </label>
                    <label className="block space-y-1.5">
                        <span className={iosGroupLabel}>Сотрудник</span>
                        <CustomSelect
                            value={value.operator_id}
                            onChange={(next) => set({ operator_id: next || null })}
                            options={operatorOptions}
                            placeholder="Все сотрудники"
                            variant="ios"
                            searchable
                            ariaLabel="Сотрудник"
                        />
                    </label>
                    {showConfidenceFilter && (
                        /* НЕ <label> — внутри сегменты (см. «Оценку человека» ниже).
                           Сегменты не растянуты: поле порога появляется справа на
                           свободном месте и ничего в ряду не сдвигает. */
                        <div className="block space-y-1.5">
                            {/* Подпись строкой текста, как у соседних <label>: та же высота
                                строки, и подписи ряда стоят на одной линии. Во flex-строке
                                значком «i» она была ниже на 6 px, и всё поле съезжало вверх.
                                Без whitespace-nowrap: его наследует пузырёк подсказки, и текст
                                уходил одной строкой за край окна. */}
                            <div>
                                <span className={iosGroupLabel}>Уверенность ИИ</span>
                                <span className="ml-1 inline-flex align-middle">
                                    <IosHint label="Что отбирают «Спорные»" text={CONFIDENCE_HINT} />
                                </span>
                            </div>
                            <div className="flex items-center gap-2">
                                <IosSegmented
                                    value={value.disputed === 'yes' ? 'yes' : ''}
                                    options={DISPUTED_OPTIONS}
                                    onChange={(next) => {
                                        if (next === 'yes') { set({ disputed: 'yes' }); return; }
                                        // Набранное, но ещё не ушедшее число — тоже: иначе
                                        // через 350 мс оно легло бы в отбор снова.
                                        setDraft((state) => ({ ...state, conf_max: '' }));
                                        set({ disputed: '', conf_max: '' });
                                    }}
                                    ariaLabel="Уверенность ИИ"
                                />
                                {value.disputed === 'yes' && (
                                    /* Плитка в высоту сегментов, приём «Балла ИИ»: поле
                                       прозрачное, кольцо фокуса — на всей плитке. Пустое
                                       поле — порог метки, его и показывает плейсхолдер. */
                                    <div className="flex items-center gap-1 rounded-[10px] bg-slate-100 px-2.5 py-2 text-[12.5px] text-slate-500 transition focus-within:bg-white focus-within:ring-2 focus-within:ring-blue-500/70">
                                        до
                                        <input
                                            type="text" inputMode="numeric" maxLength={2}
                                            className="w-[1.6rem] border-0 bg-transparent p-0 text-center text-[12.5px] font-medium tabular-nums text-slate-900 placeholder-slate-400 focus:outline-none focus:ring-0"
                                            placeholder={String(DISPUTED_CONF_MAX)}
                                            aria-label="Уверенность ИИ не выше, процентов"
                                            value={draft.conf_max}
                                            onChange={(event) => setDraft((state) => ({
                                                ...state, conf_max: clampConf(event.target.value) }))}
                                        />
                                        %
                                    </div>
                                )}
                            </div>
                        </div>
                    )}
                    {showReviewedFilter && (
                        /* НЕ <label>: IosSegmented — это tablist из кнопок, а
                           <label> без htmlFor делает своим управляемым элементом
                           первую кнопку внутри. Клик по подписи «Оценка человека»
                           тогда молча выбирал «Все», то есть снимал фильтр.
                           У соседей обёртка <label> уместна: там первый потомок —
                           триггер CustomSelect, и клик по подписи просто
                           раскрывает список. */
                        <div className="block space-y-1.5">
                            <span className={iosGroupLabel}>Оценка человека</span>
                            <IosSegmented
                                value={value.reviewed || ''}
                                options={REVIEWED_OPTIONS}
                                onChange={(next) => set({ reviewed: next })}
                                stretch
                                ariaLabel="Оценка человека"
                            />
                        </div>
                    )}
                    {showScoreFilters && (
                        <div className="block space-y-1.5">
                            <span className={iosGroupLabel}>Балл ИИ</span>
                            {/* ОДИН орган, а не два поля рядом: балл и считается
                                одним фильтром, и снимается одним чипом («70—100»).
                                Плитка в габаритах iosInput, поля внутри прозрачные,
                                кольцо фокуса — на всей плитке (тот же приём, что у
                                поиска вики и телефона в справочнике парков).
                                Плейсхолдеры «0» и «100» — это действующие границы:
                                пустой фильтр так и говорит, что берёт весь диапазон,
                                а «от»/«до» были служебной подписью ни о чём. */}
                            <div className="flex items-center gap-2 rounded-xl bg-slate-100 px-3.5 py-2.5 transition focus-within:bg-white focus-within:ring-2 focus-within:ring-blue-500/70">
                                {/* text + inputMode, а не type="number": числовое
                                    поле рисует стрелки-спиннеры (чужая деталь в ряду
                                    iOS-полей) и меняет значение колесом мыши при
                                    прокрутке страницы. Значение зажимает clampScore,
                                    а телефон покажет цифровую клавиатуру. */}
                                <input
                                    type="text" inputMode="numeric" maxLength={3}
                                    className="min-w-0 flex-1 border-0 bg-transparent p-0 text-center text-[14px] tabular-nums text-slate-900 placeholder-slate-400 focus:outline-none focus:ring-0"
                                    placeholder="0" aria-label="Балл ИИ от"
                                    value={draft.score_min}
                                    onChange={(event) => setDraft((state) => ({
                                        ...state, score_min: clampScore(event.target.value) }))}
                                />
                                <span className="shrink-0 text-[14px] text-slate-400">—</span>
                                <input
                                    type="text" inputMode="numeric" maxLength={3}
                                    className="min-w-0 flex-1 border-0 bg-transparent p-0 text-center text-[14px] tabular-nums text-slate-900 placeholder-slate-400 focus:outline-none focus:ring-0"
                                    placeholder="100" aria-label="Балл ИИ до"
                                    value={draft.score_max}
                                    onChange={(event) => setDraft((state) => ({
                                        ...state, score_max: clampScore(event.target.value) }))}
                                />
                            </div>
                        </div>
                    )}
                    {/* Сделка — последней, во всю ширину: обычные фильтры идут
                        вместе, а блок другой предметной области не рвёт их ряды. */}
                    {marketingReady && (
                        <MarketingFilters value={value} set={set} marketing={marketing}
                                          groups={groups} operators={operators}
                                          draft={draft} setDraft={setDraft} />
                    )}
                </section>
            )}

        </div>
    );
}


/* Маркетинговые оси (ТЗ #317, раздел 6.1) — отдельной группой, как раздел в
 * «Системных настройках» macOS: сделка — другая предметная область, чем
 * «кто и как оценён», и сливаться с соседними полями блок не должен.
 *
 * Раскладка — два ровных ряда по три поля (на планшете — по два): переключатели
 * режима («Говорил / Ответственный», «Сейчас / На момент разговора») стоят в
 * строке подписи маленьким сегментом, а не отдельной строкой над списком —
 * иначе ряды получались разной высоты и под соседними полями зияли дыры.
 *
 * В списках число разборов стоит справа колонкой (как сочетание клавиш в меню
 * macOS), значения без разборов — ниже, серым, под заголовком «Без разборов»:
 * полный справочник по ТЗ остаётся, но сразу видно, где выбирать есть смысл.
 * В кнопке — названия выбранного, а не «Выбрано: N».
 *
 * Где спрятана каждая ловушка ТЗ:
 *   ФТ-06 — кампания вторым уровнем: строки кампаний лежат под своим каналом
 *           и раскрываются стрелкой (CustomSelect, поле `parent`).
 *   ФТ-07 — «Говорил / Ответственный» переключает КРУГ ЛЮДЕЙ в списке, а не
 *           только режим: у ответственного в CRM это владельцы сделок. Учётка
 *           без сотрудника портала тоже выбирается — фильтр идёт по её ключу
 *           в CRM, иначе половина учёток amoCRM была бы мёртвыми строками.
 *   ФТ-08 — «на момент разговора» подписан датой, с которой вообще есть история.
 *   ФТ-09 — причина гаснет без этапа «Закрыто-нереализовано», и подсказка
 *           говорит, что именно выбрать, а не просто серый селектор.
 */
const ZERO_GROUP = 'Без разборов';

/* Строки списка: сначала значения с разборами (число справа), затем без них —
   серым под заголовком. «Не определено» — последней в своей части, как в
   перечне ФТ-05/ФТ-06. Если разборов нет ни у одного значения, делить нечего:
   список обычный, без серого и без заголовка. */
const countedOptions = (items, { valueOf, titleOf, countOf, extra = () => ({}) }) => {
    const isNone = (item) => valueOf(item) === NONE_BUCKET || valueOf(item) === CH + NONE_BUCKET;
    const noneLast = (list) => [...list.filter((item) => !isNone(item)), ...list.filter(isNone)];
    const counted = noneLast(items.filter((item) => countOf(item) > 0));
    const zero = noneLast(items.filter((item) => !(countOf(item) > 0)));
    const split = counted.length > 0;
    return [
        ...counted.flatMap((item) => [{ value: valueOf(item), label: titleOf(item), meta: String(countOf(item)) },
                                      ...(extra(item).children || [])]),
        ...zero.flatMap((item) => [{ value: valueOf(item), label: titleOf(item),
                                     ...(split ? { muted: true, groupLabel: ZERO_GROUP } : {}) },
                                   ...(extra(item).children || []).map((child) => (
                                       split ? { ...child, groupLabel: ZERO_GROUP } : child))]),
    ];
};

/* Подпись кнопки мультивыбора: «iTaxi, Jana» или «iTaxi, Jana +3». Вложенная
   строка (кампания) без выбранного родителя подписана с ним — «Google / весна»,
   как в чипе: одноимённые кампании разных каналов иначе неразличимы. «+N»
   считается по всему выбору, а не по найденным подписям: значение, которого
   нет в текущем списке (уволенный на другой вкладке), всё равно отбирает. */
const pickedLabel = (values, options) => {
    const byValue = new Map(options.map((option) => [String(option.value), option]));
    const chosen = new Set(values.map(String));
    const names = values.map((value) => {
        const option = byValue.get(String(value));
        if (!option) return null;
        const parent = option.parent != null ? byValue.get(String(option.parent)) : null;
        return parent && !chosen.has(String(option.parent)) ? `${parent.label} / ${option.label}` : option.label;
    }).filter(Boolean);
    if (!names.length) return `Выбрано: ${values.length}`;
    const shown = names.slice(0, 2);
    const extra = values.length - shown.length;
    return extra > 0 ? `${shown.join(', ')} +${extra}` : shown.join(', ');
};

function DealField({ label, accessory, children }) {
    return (
        <div className="min-w-0 space-y-1.5">
            <div className="flex min-h-[28px] flex-wrap items-center justify-between gap-x-2 gap-y-1">
                <span className={iosGroupLabel}>{label}</span>
                {accessory}
            </div>
            {children}
        </div>
    );
}

function MarketingFilters({ value, set, marketing, groups, operators, draft, setDraft, standalone = false }) {
    const parkOptions = countedOptions(marketing.parks || [], {
        valueOf: (item) => item.code, titleOf: (item) => item.title, countOf: (item) => item.calls,
    });

    const channelOptions = countedOptions(marketing.channels || [], {
        valueOf: (channel) => CH + channel.code, titleOf: (channel) => channel.title,
        countOf: (channel) => channel.calls,
        /* Значение кампании — пара «канал|кампания»: одно имя бывает у
           разных каналов, и без канала две строки выбирались бы разом. */
        extra: (channel) => ({ children: (channel.campaigns || []).map((campaign) => ({
            value: `${CP}${channel.code}|${campaign.value}`, label: campaign.value,
            meta: campaign.calls ? String(campaign.calls) : undefined, parent: CH + channel.code,
        })) }),
    });

    const crmMode = value.handler_mode === 'crm';
    let handlerOptions;
    if (crmMode) {
        /* Сначала сотрудники портала, затем учётки CRM без сотрудника — двумя
           группами: заголовок рисуется при смене группы, и вперемешку их было
           бы не различить. */
        const people = marketing.handlers || [];
        const row = (person, value, groupLabel) => ({
            value, label: person.name, groupLabel,
            ...(person.calls ? { meta: String(person.calls) } : { muted: true }),
        });
        handlerOptions = [
            ...people.filter((person) => person.matched)
                .map((person) => row(person, U + person.id, 'Ответственные в CRM')),
            ...people.filter((person) => !person.matched)
                .map((person) => row(person, K + person.key, 'Учётки CRM без сотрудника')),
        ];
    } else {
        handlerOptions = operatorsMatching(operators, EMPTY_FILTERS).map((person) => ({
            value: U + person.id, label: person.name, groupLabel: 'Сотрудники',
            ...(person.evaluations ? { meta: String(person.evaluations) } : {}),
        }));
    }
    (groups || []).forEach((group) => handlerOptions.push({
        value: G + group.id, label: group.name, meta: `${group.operators} чел.`, groupLabel: 'Группы',
    }));

    /* Число рядом с этапом — разборы с этим этапом СЕЙЧАС. В режиме «на момент
       разговора» оно отвечало бы на другой вопрос, поэтому там список обычный. */
    const atCall = value.stage_mode === 'at_call';
    const stageOptions = atCall
        ? (marketing.stages || []).map((item) => ({ value: item.value, label: item.value }))
        : countedOptions(marketing.stages || [], {
            valueOf: (item) => item.value, titleOf: (item) => item.value, countOf: (item) => item.calls,
        });
    /* Значение причины — поле `value` ответа: сервер отдаёт сырой текст
       причины (или «none»), и именно его сравнивает предикат. */
    const reasonOptions = countedOptions(marketing.reasons || [], {
        valueOf: (item) => item.value, titleOf: (item) => item.title, countOf: (item) => item.calls,
    });
    const reasonsOn = reasonsAllowed(value);
    const since = marketing.stage_history_since;
    const historyNote = since
        ? `История этапов ведётся с ${since.slice(8, 10)}.${since.slice(5, 7)} — у разговоров до этой даты этап на момент разговора пуст.`
        : 'Истории этапов ещё нет — этап на момент разговора появится у новых разговоров.';

    const select = (props) => (
        <CustomSelect multiple searchable variant="ios"
            renderValue={(values) => pickedLabel(values, props.options)} {...props} />
    );

    /* Во всю ширину сетки при любом числе её колонок: в очереди ревью их четыре
       (filterGridColumns), и col-span-3 оставлял бы справа пустую колонку. */
    return (
        <section className={standalone
            ? `${iosCard} p-3.5`
            : 'col-span-full rounded-2xl bg-slate-50/80 p-3.5 ring-1 ring-slate-200/60'}>
            <header className="mb-3 flex items-center gap-1.5 px-1">
                <Tag size={13} className="text-slate-400" aria-hidden="true" />
                <h3 className="text-[13px] font-semibold text-slate-700">Сделка в amoCRM</h3>
            </header>
            <div className="grid grid-cols-1 gap-x-3 gap-y-3.5 sm:grid-cols-2 lg:grid-cols-3">
                <DealField label="Таксопарк">
                    {select({ ariaLabel: 'Таксопарк', value: value.parks || [], options: parkOptions,
                              placeholder: 'Все парки', onChange: (next) => set({ parks: next }) })}
                </DealField>
                <DealField label="Канал и кампания">
                    {select({ ariaLabel: 'Канал', expandLabel: 'кампании', value: encodeChannelValues(value),
                              options: channelOptions, placeholder: 'Все каналы',
                              onChange: (next) => set(decodeChannelValues(next)) })}
                </DealField>
                <DealField label="Номер сделки">
                    <div className="relative">
                        <span className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[12.5px] text-slate-400">№</span>
                        <input type="text" inputMode="numeric" aria-label="Номер сделки"
                            className="w-full rounded-xl bg-white py-2 pl-8 pr-3 text-[12.5px] font-medium tabular-nums text-slate-700 shadow-[0_1px_2px_rgba(15,23,42,0.04)] ring-1 ring-slate-200/70 transition placeholder:font-normal placeholder:text-slate-400 hover:bg-slate-50 focus:bg-white focus:outline-none focus:ring-2 focus:ring-blue-500/60"
                            value={draft.deal_id} placeholder="34210987"
                            onChange={(event) => setDraft((state) => ({ ...state, deal_id: event.target.value }))} />
                    </div>
                </DealField>
                <DealField label="Кто обрабатывал" accessory={(
                    /* Смена режима сбрасывает выбранных: список людей другой, и
                       id оператора портала в режиме CRM означал бы не того человека. */
                    <IosSegmented size="xs" ariaLabel="Режим «кто обрабатывал»"
                        value={value.handler_mode || ''} options={HANDLER_MODE_OPTIONS}
                        onChange={(next) => set({ handler_mode: next, handler_ids: [], handler_group_ids: [], handler_keys: [] })} />
                )}>
                    {select({ ariaLabel: 'Кто обрабатывал', value: encodeHandlerValues(value), options: handlerOptions,
                              placeholder: crmMode ? 'Все ответственные' : 'Все сотрудники и группы',
                              onChange: (next) => set(decodeHandlerValues(next)) })}
                </DealField>
                <DealField label="Этап сделки" accessory={(
                    <IosSegmented size="xs" ariaLabel="Режим этапа"
                        value={value.stage_mode || ''} options={STAGE_MODE_OPTIONS}
                        onChange={(next) => set({ stage_mode: next })} />
                )}>
                    {select({ ariaLabel: 'Этап сделки', value: value.stages || [], options: stageOptions,
                              placeholder: 'Все этапы',
                              /* Снятые этапы уносят и причину — иначе отбор станет
                                 недопустимым (ФТ-09), и сервер ответит 400. */
                              onChange: (next) => set({ stages: next,
                                                        reasons: next.some((v) => reasonsAllowed({ stages: [v] })) ? value.reasons : [] }) })}
                </DealField>
                <DealField label="Причина отказа">
                    {select({ ariaLabel: 'Причина отказа', disabled: !reasonsOn, value: value.reasons || [],
                              options: reasonOptions,
                              placeholder: reasonsOn ? 'Все причины' : 'Сначала этап «Закрыто и не реализовано»',
                              onChange: (next) => set({ reasons: next }) })}
                </DealField>
            </div>
            {atCall && (
                <p className="mt-3 flex items-start gap-1.5 px-1 text-[11.5px] leading-snug text-slate-500">
                    <Info size={13} className="mt-px shrink-0 text-slate-400" aria-hidden="true" />
                    {historyNote}
                </p>
            )}
        </section>
    );
}
