import React, { useEffect, useRef, useState } from 'react';
import axios from 'axios';
import {
    AlertTriangle, Check, FileUp, HelpCircle, Loader2, Megaphone, Paperclip, RefreshCw,
    RotateCw, Search, Sparkles, Wand2, X,
} from 'lucide-react';
import {
    iosCard, iosGroupLabel, iosInput, iosBtnSecondary, IosBadge, IosHint, IosToggle,
} from '../ui/ios';

/* Панель помощника в редакторе статьи.
 *
 * Три действия, и все они делают одно и то же по сути — приносят в редактор
 * новый текст, который человек потом смотрит и сохраняет сам:
 *   * собрать статью из документа (новая статья);
 *   * обновить существующую статью новым документом;
 *   * поправить текст по указанию словами.
 * Ничего не пишется в базу отсюда. Кнопку «Сохранить» нажимает человек.
 *
 * У НОВОЙ СТАТЬИ выбор файла НЕ запускает модель. Файл прикрепляется и ждёт, а
 * человек пишет словами, что с ним сделать, — и только тогда идёт запрос
 * (решение владельца 02.09.2026). Раньше выбор файла был и выбором, и отправкой
 * сразу: из одного документа получалась ровно одна статья, какая выйдет, а
 * «возьми только раздел про штрафы» или «собери инструкцию для операторов»
 * сказать было негде — оставалось переписывать результат правками поверх.
 * Клик по «Обзор…» стоил при этом полминуты работы платной модели, и отменить
 * его было нельзя.
 *
 * Поле указания у панели ОДНО, и цель у него та, что перед глазами: есть
 * прикреплённый документ — указание про документ, нет — правка набранного
 * текста статьи. Второе поле рядом с первым заставляло бы каждый раз выбирать,
 * в какое писать, хотя выбор уже сделан прикреплением.
 *
 * У СУЩЕСТВУЮЩЕЙ статьи «Обновить из документа» осталось прежним, с отправкой
 * по выбору файла: там указание уже есть и оно всегда одно — «сверь статью с
 * новой версией документа». Тем же путём приезжает документ из проверки дублей
 * (pendingUpdateFile), и ждать после этого ещё и промпта значило бы остановить
 * человека на полпути к тому, что он уже попросил кнопкой «Обновить её этим
 * документом».
 *
 * Отдельный компонент, а не ещё двести строк в WikiEditor: там уже 425 строк и
 * восемнадцать пакетов TipTap.
 *
 * Флажок «Поддержка ИИ» — рубильник, а не украшение. Пока он выключен, ни текст
 * статьи, ни документы во внешний API не уходят: кнопки недоступны, а проверка
 * дублей идёт только по нашей базе. Сервер это тоже проверяет — эндпоинты
 * отказывают без явного признака.
 *
 * Похожие статьи показываются С ОТРЫВКОМ и НЕ открываются по клику: открытие
 * пишет просмотр, а у статей со строгим режимом — ещё и запись в журнал чтения.
 * Проверка «нет ли дубля» следов чтения оставлять не должна.
 */

const errText = (e, fallback) => e?.response?.data?.error || e?.message || fallback;

const ACCEPT_WITH_AI = '.docx,.doc,.pdf,.xlsx,.xlsm,.csv,.txt,.md,.html,.htm,.png,.jpg,.jpeg,.webp';

const VERDICT_TONE = { дубль: 'red', похоже: 'amber', рядом: 'slate' };

const VERDICT_HINT = {
    дубль: 'Скорее всего, эта статья уже есть — проверьте, не создаёте ли вторую',
    похоже: 'Есть очень близкая статья — возможно, стоит дописать её, а не создавать новую',
    рядом: 'Есть статьи по той же теме',
};

const POWER_HINT = 'Помощник соберёт статью из загруженного документа, обновит её '
    + 'новой версией документа, поправит текст по вашему указанию и подскажет, если '
    + 'такая статья уже есть. Пока флажок выключен, текст статьи и документы во '
    + 'внешний сервис не отправляются, а сама статья не попадает в ответы помощника.';

const FORMATS_HINT = 'Word, Excel, CSV, PDF, текст, фото или скан. Таблицы из Word и '
    + 'Excel переносятся программой без участия модели, а PDF и снимок модель читает '
    + 'сама — постранично, вместе с сеткой таблиц.';

const UPDATE_HINT = 'Загрузите новую версию документа — помощник сверит её со статьёй '
    + 'построчно: изменившееся заменит, новое добавит, а про исчезнувшее спросит, а не '
    + 'удалит молча. Список изменений покажет отдельно.';

const EDIT_HINT = 'Напишите словами, что поправить: «сократи вдвое», «добавь раздел '
    + 'про доставку», «оформи условия таблицей», «заполни таблицу по тексту статьи», '
    + '«добавь в таблицу колонку „Телефон“», «расставь блоки, не меняя текст». '
    + 'Помощник меняет только то, о чём сказано, остальной текст переносит дословно, '
    + 'а размеры и положение таблиц оставляет такими, как вы их выставили.';

const DOC_HINT = 'Напишите, что сделать с прикреплённым документом: «собери '
    + 'инструкцию для операторов», «возьми только раздел про штрафы», «тарифы '
    + 'оформи таблицей», «оставь как есть, просто расставь разделы». Указание '
    + 'решает, что взять из документа и как это разложить, но дописать то, чего в '
    + 'документе нет, помощник не станет даже по прямой просьбе.';

const DOC_PLACEHOLDER = 'Что сделать с документом? Например: собери инструкцию для '
    + 'операторов, тарифы оформи таблицей';

const EDIT_PLACEHOLDER = 'Что поправить? Например: сократи вдвое и оформи условия таблицей';

/* Размер прикреплённого файла человеку не любопытство, а предупреждение: от
   него зависит, сколько ждать, а сканы на десятки мегабайт в этой панели
   обычны. Десятичная точка, а не запятая, — так размеры печатает весь корпус
   (FleetEdmView), и вразнобой хуже любого из двух вариантов. */
const fileSize = (bytes) => {
    const value = Number(bytes) || 0;
    return value >= 1024 * 1024
        ? `${(value / (1024 * 1024)).toFixed(1)} МБ`
        : `${Math.max(1, Math.round(value / 1024))} КБ`;
};

/* Пределы сервера, названные здесь ВСЛУХ. Пока выбор файла был и отправкой,
   отказ по размеру прилетал сразу; теперь между выбором и отправкой человек
   успевает написать указание — и узнать, что файл велик, уже после работы.
   Судьёй остаётся сервер (wiki/importer.py MAX_FILE_BYTES и
   wiki/routes_import.py _VISION_MAX_BYTES): здесь только предупреждение,
   отправку оно не запрещает — расходиться в числах эти два места будут, а
   молча запрещать по устаревшей копии предела нельзя. */
const MAX_FILE_MB = 25;
const MAX_VISION_MB = 12;
const VISION_EXT = /\.(pdf|png|jpe?g|webp)$/i;

const sizeProblem = (file) => {
    const mb = (Number(file?.size) || 0) / (1024 * 1024);
    if (mb > MAX_FILE_MB) return `Файл больше ${MAX_FILE_MB} МБ — вика такой не примет.`;
    if (VISION_EXT.test(file?.name || '') && mb > MAX_VISION_MB) {
        return `PDF и снимки модель читает целиком и больше ${MAX_VISION_MB} МБ `
            + 'за раз не берёт — разделите документ на части.';
    }
    return '';
};

const percent = (score) => `${Math.round((Number(score) || 0) * 100)}%`;

const SimilarRow = ({ item, onUpdate }) => (
    <li className="rounded-xl bg-slate-50 px-3 py-2">
        <div className="flex flex-wrap items-center gap-2">
            <IosBadge tone={VERDICT_TONE[item.verdict] || 'slate'}>
                {item.verdict} · {percent(item.score)}
            </IosBadge>
            <span className="text-[13px] font-medium text-slate-900">{item.title}</span>
            {item.status && item.status !== 'published' && (
                <IosBadge tone="slate">{item.status === 'draft' ? 'черновик' : item.status}</IosBadge>
            )}
            {item.section && (
                <span className="text-[11px] text-slate-500">в разделе «{item.section}»</span>
            )}
            <span className="text-[11px] text-slate-400">нашлось по: {item.found_by}</span>
            {/* Главный смысл находки: чаще всего документ не новая статья, а новая
                версия существующей. Кнопка ведёт прямо туда, унося с собой файл. */}
            {onUpdate && (
                <button
                    type="button"
                    onClick={() => onUpdate(item)}
                    className="ml-auto inline-flex items-center gap-1 rounded-lg bg-white px-2 py-1 text-[11.5px] font-medium text-indigo-600 ring-1 ring-indigo-100 transition hover:bg-indigo-50"
                >
                    <RefreshCw size={12} /> Обновить её этим документом
                </button>
            )}
        </div>
        {item.excerpt && (
            <div className="mt-1 text-[12px] leading-snug text-slate-500">{item.excerpt}</div>
        )}
    </li>
);

const Bullets = ({ icon: Icon, title, tone, items }) => (
    <div className={`rounded-xl p-3 ring-1 ${tone}`}>
        <div className="flex items-center gap-1.5 text-[12.5px] font-medium">
            <Icon size={14} /> {title}
        </div>
        <ul className="mt-1 list-disc space-y-0.5 pl-5 text-[12px] leading-snug">
            {items.map((line, index) => <li key={index}>{line}</li>)}
        </ul>
    </div>
);

export default function WikiAiDraft({
    base, headers, showToast, enabled, onEnabledChange, onDraft, onContent,
    getSnapshot, excludeId = null, pendingUpdateFile = null, onPendingUsed = null,
    onUpdateExisting = null,
    /* Новость с экрана «Сохранить в вики» (03.12.2026): {mode: 'update' |
       'create', news: {id, title, body, photoCount}}. Одноразово, как
       документ из проверки дублей. */
    pendingNews = null, onPendingNewsUsed = null,
    /* Имя раздела, который закрыт от помощника (сам или папкой выше), — если
       статья лежит в нём. Флажок при этом по-прежнему решает про инструменты
       правки ниже, а в ответы помощника статья не попадёт всё равно. */
    closedBy = null,
    /* Пространство работы — ТОЛЬКО для журнала. Статьи ещё нет (черновик из
       документа) или она не сохранена (правка по указанию), и вывести её
       пространство сервер не может ни из чего: запись оказывается «ничьей»,
       а такие видны в журнале обоих пространств сразу. */
    spaceId = null,
}) {
    const [busy, setBusy] = useState(null);
    const [result, setResult] = useState(null);
    const [duplicates, setDuplicates] = useState(null);
    const [instruction, setInstruction] = useState('');
    /* Прикреплённый документ — ЕЩЁ НЕ ОТПРАВЛЕННЫЙ. Живёт в состоянии, а не в
       ref: от него зависит вид панели (чип с именем, подпись кнопки, смысл поля
       указания), и рисоваться это обязано сразу после выбора файла. */
    const [attached, setAttached] = useState(null);
    // Файл держим у себя: если документ окажется новой версией существующей
    // статьи, его надо унести в неё, а не заставлять человека выбирать заново.
    const lastFile = useRef(null);
    const isExisting = !!excludeId;
    /* Перенос новости: {mode, news, status: 'running' | 'done' | 'failed',
       error}. Строка живёт, пока открыт редактор: по ней видно, откуда взялся
       текст, а при сбое — что повторить. */
    const [newsRun, setNewsRun] = useState(null);
    /* Редактор открывается сверху, а панель помощника — ниже «О статье», у
       края экрана: работу ИИ, ради которой человек сюда и пришёл, не было бы
       видно. Поэтому строку переноса один раз плавно выводим в середину. */
    const newsRowRef = useRef(null);
    const revealNews = useRef(false);
    useEffect(() => {
        if (newsRun?.status !== 'running' || !revealNews.current) return;
        revealNews.current = false;
        newsRowRef.current?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }, [newsRun?.status]);

    /* Правка, обновление и черновик ЗАМЕНЯЮТ текст редактора. Пока в нём едет
       ролик (WikiVideoNode.jsx), замена выкинула бы его узел и отменила бы
       загрузку — поэтому редактор говорит, почему сейчас нельзя (blocked). */
    const blockedBy = (snapshot) => {
        if (!snapshot?.blocked) return false;
        showToast?.(snapshot.blocked, 'error');
        return true;
    };

    const updateFromDocument = (file) => {
        if (!file) return;
        const snapshot = getSnapshot?.() || {};
        if (blockedBy(snapshot)) return;
        const form = new FormData();
        form.append('file', file);
        form.append('ai_support', '1');
        form.append('content', snapshot.content || '');
        form.append('title', snapshot.title || '');
        if (excludeId) form.append('article_id', String(excludeId));
        setBusy('update');
        setResult(null);
        axios.post(`${base}/articles/ai/update`, form,
                   { headers, params: { space_id: spaceId || undefined } })
            .then((r) => {
                const data = r.data || {};
                onContent?.(data.content);
                setResult(data);
                showToast?.(data.changes?.length
                    ? `Статья обновлена, изменений: ${data.changes.length}`
                    : 'Документ обработан, изменений не найдено', 'success');
            })
            .catch((e) => showToast?.(errText(e, 'Не удалось обновить статью'), 'error'))
            .finally(() => setBusy(null));
    };

    /* Документ, принесённый из проверки дублей: статья уже открыта, обновляем
       сразу. Одноразово — иначе повторный рендер запускал бы модель заново. */
    useEffect(() => {
        if (!pendingUpdateFile || !enabled || busy) return;
        updateFromDocument(pendingUpdateFile);
        onPendingUsed?.();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [pendingUpdateFile, enabled]);

    /* Новость → статья. update — правка набранного в редакторе текста (как
       обновление документом: ИИ правит то, что человек видит), create —
       черновик новой статьи целиком. Ничего не сохраняется. */
    const fromNews = (request) => {
        if (!request?.news) return;
        const snapshot = getSnapshot?.() || {};
        if (blockedBy(snapshot)) return;
        const update = request.mode === 'update';
        setBusy('news');
        setResult(null);
        setNewsRun({ ...request, status: 'running', error: '' });
        axios.post(`${base}/articles/from-news/draft`, {
            mode: update ? 'update' : 'create',
            news_id: request.news.id || undefined,
            news_title: request.news.title || '',
            news_body: request.news.body || '',
            ...(update ? { content: snapshot.content || '', title: snapshot.title || '',
                           article_id: excludeId } : {}),
            ai_support: enabled,
            space_id: spaceId || undefined,
        }, { headers })
            .then((r) => {
                const data = r.data || {};
                if (update) onContent?.(data.content);
                else onDraft?.(data);
                setResult(data);
                setNewsRun({ ...request, status: 'done', error: '' });
                showToast?.(update
                    ? (data.changes?.length
                        ? `Новость внесена в статью, изменений: ${data.changes.length}`
                        : 'ИИ не нашёл, что поменять в статье')
                    : 'Статья собрана из новости', 'success');
            })
            .catch((e) => setNewsRun({ ...request, status: 'failed',
                                       error: errText(e, 'Не удалось перенести новость') }))
            .finally(() => setBusy(null));
    };

    useEffect(() => {
        if (!pendingNews || !enabled || busy) return;
        revealNews.current = true;
        fromNews(pendingNews);
        onPendingNewsUsed?.();
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [pendingNews, enabled]);

    const buildFromDocument = (file, task) => {
        if (!file) return;
        if (blockedBy(getSnapshot?.())) return;
        lastFile.current = file;
        const form = new FormData();
        form.append('file', file);
        form.append('ai_support', '1');
        form.append('instruction', task || '');
        setBusy('draft');
        setResult(null);
        setDuplicates(null);
        axios.post(`${base}/import/ai`, form,
                   { headers, params: { space_id: spaceId || undefined } })
            .then((r) => {
                const data = r.data || {};
                onDraft?.(data);
                setResult(data);
                setDuplicates(data.duplicates || null);
                /* Документ снимаем, указание чистим — работа с ним закончена, и
                   оставленный чип читался бы как «файл ещё ждёт отправки».
                   Сам файл остаётся в lastFile: если статья окажется дублем,
                   его унесут в существующую («Обновить её этим документом»). */
                setAttached(null);
                setInstruction('');
                showToast?.(`Статья собрана из документа (${data.kind})`, 'success');
            })
            .catch((e) => showToast?.(errText(e, 'Не удалось собрать статью'), 'error'))
            .finally(() => setBusy(null));
    };

    const applyInstruction = () => {
        const snapshot = getSnapshot?.() || {};
        const task = instruction;
        if (task.trim().length < 3) return;
        if (blockedBy(snapshot)) return;
        setBusy('edit');
        setResult(null);
        axios.post(`${base}/articles/ai/edit`, {
            content: snapshot.content || '', title: snapshot.title || '',
            instruction: task, article_id: excludeId, ai_support: enabled,
            space_id: spaceId || undefined,
        }, { headers })
            .then((r) => {
                const data = r.data || {};
                onContent?.(data.content);
                setResult(data);
                setInstruction('');
                showToast?.('Правка применена', 'success');
            })
            .catch((e) => showToast?.(errText(e, 'Не удалось применить правку'), 'error'))
            .finally(() => setBusy(null));
    };

    const checkDuplicates = () => {
        const snapshot = getSnapshot?.() || {};
        setBusy('similar');
        axios.post(`${base}/articles/similar`, {
            title: snapshot.title || '', content: snapshot.content || '',
            exclude_id: excludeId,
            // При выключенном флажке сервер ищет только по своей базе: смысловой
            // поиск считает внешний сервис, а панель обещает, что наружу ничего
            // не уходит.
            ai_support: enabled,
        }, { headers })
            .then((r) => {
                setDuplicates(r.data || null);
                if (!(r.data?.items || []).length) {
                    showToast?.('Похожих статей не нашлось', 'success');
                }
            })
            .catch((e) => showToast?.(errText(e, 'Не удалось проверить'), 'error'))
            .finally(() => setBusy(null));
    };

    const items = duplicates?.items || [];
    const locked = !enabled || busy !== null;
    const fileButton = `${iosBtnSecondary} ${enabled ? 'cursor-pointer' : 'pointer-events-none opacity-40'}`;
    const ready = instruction.trim().length >= 3;
    const attachProblem = attached ? sizeProblem(attached) : '';

    /* Одна кнопка и одно поле на два действия. Что делать, выбирает не человек
       ещё раз, а то, что он уже сделал: прикреплён документ — собираем статью
       по нему, нет — правим набранный текст. */
    const submit = () => {
        if (locked || !ready) return;
        if (attached) buildFromDocument(attached, instruction);
        else applyInstruction();
    };

    return (
        <section className="space-y-1.5">
            <div className={iosGroupLabel}>Помощник</div>
            <div className={`${iosCard} divide-y divide-slate-100`}>
                <div className="p-4">
                    <div className="flex items-center justify-between gap-3">
                        <div className="flex items-center gap-1.5 text-[14px] font-medium text-slate-900">
                            <Sparkles size={15} className="text-indigo-500" />
                            Поддержка ИИ
                            <IosHint text={POWER_HINT} label="Что делает поддержка ИИ" />
                        </div>
                        <IosToggle checked={enabled} onChange={onEnabledChange} />
                    </div>
                    {/* Только при включённом флажке: у выключенного и так сказано,
                        что в ответы статья не попадает (POWER_HINT). */}
                    {enabled && closedBy && (
                        <p className="mt-1.5 text-[12px] leading-relaxed text-slate-500">
                            Раздел «{closedBy}» закрыт для помощника — в его ответы статья не попадёт.
                        </p>
                    )}
                </div>

                <div className="space-y-3 p-4">
                    <div className="flex flex-wrap items-center gap-2">
                        {/* У существующей статьи первая кнопка — ОБНОВИТЬ, а не
                            собрать заново: пересборка стёрла бы правки, которые
                            люди вносили руками после импорта. */}
                        {isExisting ? (
                            <label className={fileButton} title="Новая версия документа">
                                {busy === 'update'
                                    ? <Loader2 size={14} className="animate-spin" />
                                    : <RefreshCw size={14} />}
                                Обновить из документа
                                <input
                                    type="file"
                                    className="hidden"
                                    disabled={locked}
                                    accept={ACCEPT_WITH_AI}
                                    onChange={(e) => { updateFromDocument(e.target.files?.[0]); e.target.value = ''; }}
                                />
                            </label>
                        ) : (
                            /* Прикрепляет, а НЕ отправляет: модель ждёт указания.
                               e.target.value чистим всё равно — иначе повторный
                               выбор того же файла не даёт события change, и
                               снятый по крестику документ не вернуть тем же
                               кликом. */
                            <label className={fileButton} title="Документ, из которого собрать статью">
                                <Paperclip size={14} />
                                {attached ? 'Другой документ' : 'Прикрепить документ'}
                                <input
                                    type="file"
                                    className="hidden"
                                    disabled={locked}
                                    accept={ACCEPT_WITH_AI}
                                    onChange={(e) => { setAttached(e.target.files?.[0] || null); e.target.value = ''; }}
                                />
                            </label>
                        )}
                        <IosHint text={isExisting ? UPDATE_HINT : FORMATS_HINT}
                                 label="Какие файлы понимает" />
                        <button
                            type="button"
                            className={iosBtnSecondary}
                            disabled={busy !== null}
                            onClick={checkDuplicates}
                        >
                            {busy === 'similar'
                                ? <Loader2 size={14} className="animate-spin" />
                                : <Search size={14} />}
                            Такая статья уже есть?
                        </button>
                    </div>

                    {/* Прикреплённый документ стоит НАД полем указания, а не в
                        ряду кнопок: он адресат того, что человек сейчас напишет,
                        и читаться должен вместе с ним — как вложение над строкой
                        сообщения в переписке. */}
                    {attached && (
                        /* Обёртка нужна: чип обязан быть по ширине имени, а не во
                           всю карточку, и inline-flex внутри блока даёт это без
                           борьбы с space-y родителя. */
                        <div>
                            <div className="inline-flex max-w-full items-center gap-1.5 rounded-lg bg-slate-100 px-2 py-1 text-[11.5px] text-slate-600">
                                <Paperclip size={11} className="shrink-0 text-slate-400" />
                                <span className="min-w-0 truncate" title={attached.name}>{attached.name}</span>
                                <span className="shrink-0 text-slate-400">{fileSize(attached.size)}</span>
                                <button
                                    type="button"
                                    title="Снять документ"
                                    aria-label="Снять документ"
                                    disabled={busy !== null}
                                    onClick={() => setAttached(null)}
                                    className="shrink-0 text-slate-400 transition hover:text-slate-600 disabled:opacity-40"
                                >
                                    <X size={11} />
                                </button>
                            </div>
                        </div>
                    )}

                    {/* Указание словами. Цель одна на два случая: прикреплён
                        документ — что сделать с ним, нет — что поправить в уже
                        набранном тексте. Enter отправляет: поле однострочное, и
                        тянуться мышью к кнопке ради каждой правки утомительно. */}
                    <div className="flex flex-wrap items-center gap-2">
                        <input
                            className={`${iosInput} min-w-[220px] flex-1 text-[13px]`}
                            value={instruction}
                            disabled={locked}
                            placeholder={attached ? DOC_PLACEHOLDER : EDIT_PLACEHOLDER}
                            onChange={(e) => setInstruction(e.target.value)}
                            onKeyDown={(e) => {
                                if (e.key === 'Enter' && ready) {
                                    e.preventDefault();
                                    submit();
                                }
                            }}
                        />
                        <IosHint
                            text={attached ? DOC_HINT : EDIT_HINT}
                            label={attached ? 'Что писать про документ' : 'Как формулировать правку'}
                            align="right"
                        />
                        <button
                            type="button"
                            className={iosBtnSecondary}
                            disabled={locked || !ready}
                            onClick={submit}
                        >
                            {busy === 'edit' || busy === 'draft'
                                ? <Loader2 size={14} className="animate-spin" />
                                : (attached ? <FileUp size={14} /> : <Wand2 size={14} />)}
                            {attached ? 'Собрать из документа' : 'Применить'}
                        </button>
                    </div>

                    {/* Почему кнопка не нажимается. Без этой строки прикрепивший
                        документ видит только серую кнопку и решает, что панель
                        сломалась, — а ждут от него одной фразы. Размер вперёд
                        указания: писать его ради файла, который сервер всё
                        равно вернёт, — работа впустую.

                        Про указание молчим, пока панель заперта: при выключенном
                        рубильнике поле тоже серое, и «напишите» в него — тупик,
                        а причина (выключенная поддержка ИИ) не названа. Про неё
                        говорит сам тумблер, он в этой же карточке. */}
                    {attached && (attachProblem || (!ready && !locked)) && (
                        <p className="text-[11.5px] leading-snug text-amber-600">
                            {attachProblem
                                || 'Напишите, что сделать с документом, — без указания сборка не начнётся.'}
                        </p>
                    )}

                    {newsRun && (
                        <div ref={newsRowRef}
                             className="flex scroll-mt-24 items-start gap-2.5 rounded-xl bg-slate-50 px-3 py-2.5 ring-1 ring-slate-200/60">
                            <span className="mt-[1px] shrink-0">
                                {newsRun.status === 'running' && <Loader2 size={15} className="animate-spin text-slate-400" />}
                                {newsRun.status === 'done' && <Check size={15} className="text-emerald-600" />}
                                {newsRun.status === 'failed' && <AlertTriangle size={15} className="text-amber-500" />}
                            </span>
                            <div className="min-w-0 flex-1">
                                <div className={`text-[13px] ${newsRun.status === 'failed' ? 'text-amber-800' : 'text-slate-800'}`}>
                                    {newsRun.status === 'running' && (newsRun.mode === 'update'
                                        ? 'ИИ вносит новость в статью…'
                                        : 'ИИ собирает статью из новости…')}
                                    {newsRun.status === 'done' && 'Черновик готов — проверьте и сохраните'}
                                    {newsRun.status === 'failed' && newsRun.error}
                                </div>
                                <div className="mt-0.5 flex min-w-0 items-center gap-1 text-[11.5px] text-slate-400">
                                    <Megaphone size={11} className="shrink-0" />
                                    <span className="truncate">Новость «{newsRun.news?.title || 'без заголовка'}»</span>
                                </div>
                            </div>
                            {newsRun.status === 'failed' && (
                                <button
                                    type="button"
                                    disabled={busy !== null || !enabled}
                                    onClick={() => fromNews(newsRun)}
                                    className="inline-flex shrink-0 items-center gap-1 rounded-lg px-2 py-1 text-[12px] font-medium text-blue-600 transition hover:bg-blue-50 disabled:opacity-40"
                                >
                                    <RotateCw size={12} /> Повторить
                                </button>
                            )}
                        </div>
                    )}

                    {result && (
                        <div className="flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
                            {result.model && <span>{result.model}</span>}
                            {result.elapsed ? <span>· {result.elapsed} с</span> : null}
                            {result.tables ? <span>· таблиц: {result.tables}</span> : null}
                            {result.images?.length ? <span>· картинок: {result.images.length}</span> : null}
                            {!result.warnings?.length && (
                                <span className="inline-flex items-center gap-1 text-emerald-600">
                                    <Check size={12} /> замечаний нет
                                </span>
                            )}
                        </div>
                    )}

                    {!!result?.changes?.length && (
                        <Bullets
                            icon={Check}
                            title="Что изменилось"
                            tone="bg-emerald-50 text-emerald-900 ring-emerald-200/70"
                            items={result.changes}
                        />
                    )}

                    {/* Вопросы отдельно от замечаний: замечание — «проверь», а
                        вопрос — «без тебя не решить». Смешивать их значит
                        приучать пролистывать и то, и другое. */}
                    {!!result?.questions?.length && (
                        <Bullets
                            icon={HelpCircle}
                            title="Помощник спрашивает"
                            tone="bg-indigo-50 text-indigo-900 ring-indigo-200/70"
                            items={result.questions}
                        />
                    )}

                    {!!result?.warnings?.length && (
                        <Bullets
                            icon={AlertTriangle}
                            title="Проверьте перед публикацией"
                            tone="bg-amber-50 text-amber-900 ring-amber-200/70"
                            items={result.warnings}
                        />
                    )}

                    {duplicates && (
                        <div className="space-y-2">
                            <div className="flex flex-wrap items-center gap-2 text-[12.5px]">
                                {items.length ? (
                                    <span className="font-medium text-slate-700">
                                        {VERDICT_HINT[duplicates.verdict] || 'Похожие статьи'}
                                    </span>
                                ) : (
                                    <span className="inline-flex items-center gap-1 text-emerald-600">
                                        <Check size={13} /> Похожих статей не нашлось
                                    </span>
                                )}
                            </div>
                            {!!items.length && (
                                <ul className="space-y-1.5">
                                    {items.map((item) => (
                                        <SimilarRow
                                            key={item.article_id}
                                            item={item}
                                            onUpdate={(!isExisting && lastFile.current && onUpdateExisting)
                                                ? (row) => onUpdateExisting(row, lastFile.current)
                                                : null}
                                        />
                                    ))}
                                </ul>
                            )}
                            {/* Честно говорим про границы проверки. «Ничего не нашлось» при
                                неполном покрытии значит меньше, чем кажется, и молчать об
                                этом хуже, чем признать. Причины неполноты разные, и
                                называть их одинаково нельзя: выключенный флажок это
                                выбор редактора, а неполный индекс — свойство вики. */}
                            {!duplicates.vector_covered && (
                                <p className="text-[11px] leading-snug text-slate-400">
                                    {duplicates.ai_support === false
                                        ? 'Поддержка ИИ выключена, поэтому искали только по названию и словам текста — они не покидают нашу базу.'
                                        : 'Проверка шла по названию и словам текста: смысловой поиск охватывает только статьи, попавшие в индекс помощника.'}
                                </p>
                            )}
                        </div>
                    )}
                </div>
            </div>
        </section>
    );
}
