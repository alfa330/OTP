import React, {
    Suspense, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState,
} from 'react';
import lazyWithRetry from '../../utils/lazyWithRetry';
import axios from 'axios';
import { motion, useReducedMotion } from 'framer-motion';
import {
    AlertCircle, ArrowDownToLine, BookOpen, FileText, FolderTree, Gamepad2, Home, KeyRound,
    Layers, Map as MapIcon, MapPin,
    Network,
    Building2, LineChart, Loader2, Megaphone, Plus, RefreshCw,
    MessageCircleQuestion, ScrollText, ShieldCheck, Sparkles, Users,
} from 'lucide-react';
import {
    APPLE_FONT, iosCard, iosGroupLabel, iosBtnPrimary, iosBtnSecondary, IosBadge,
} from '../ui/ios';
import WikiLibrary from './WikiLibrary';
import WikiCatalog, { BucketSwitch } from './WikiCatalog';
import WikiParks from './WikiParks';
import WikiOffices from './WikiOffices';
import WikiStructure from './WikiStructure';
import WikiTrainers from './WikiTrainers';
import WikiTrainerShelf from './WikiTrainerShelf';
import WikiGuests from './WikiGuests';
import WikiGuestBanner from './WikiGuestBanner';
import WikiMigration from './WikiMigration';
import WikiYandexImport from './WikiYandexImport';
import WikiAudit from './WikiAudit';
import WikiAnalytics from './WikiAnalytics';
import WikiSearch from './WikiSearch';
import { directoryTab } from './searchDirectory';
import {
    CLASSIFIER_TAB, classifierPrefillOf, parkTarget, sourceDoor,
} from '../assistant/sourceTarget';
import WikiSpaceModal from './WikiSpaceModal';
import WikiSpaceSwitch from './WikiSpaceSwitch';
import { effectiveFeatures } from './spaceFeatures';
import { isRestrictedTrainee } from '../../utils/departmentViews';
import {
    isRefusal, keepUnchanged, memoryKey, recall, remember,
} from './entryMemory';
import useStableCallback from './useStableCallback';
const WikiAssistant = lazyWithRetry(() => import('./WikiAssistant'));
/* «Новости» — лениво по той же причине, что редактор статей: у формы объявления
   свой TipTap, а это ~128 КБ gzip, и платить за них должен тот, кто открыл
   вкладку, а не каждый вошедший в вики. Без ленивости чанк раздела вырос бы
   на треть у всех читателей. */
const WikiNews = lazyWithRetry(() => import('./WikiNews'));
const WikiQuestions = lazyWithRetry(() => import('./WikiQuestions'));
/* «Города» — лениво: схема страны, карточка тарифов и редактор нужны тому,
   кто открыл вкладку, а не каждому вошедшему в вики. */
const WikiCities = lazyWithRetry(() => import('./WikiCities'));
import { CLASSIFIER_SLUG } from './WikiArticle';
import { readArticleSlugFromSearch } from './articleLink';
import { getScrollContainer, scrollPortalTo } from './scrollContainer';
import {
    readWikiSpaceFromSearch, readWikiTabFromSearch, syncWikiTabLink, WIKI_DEFAULT_TAB,
} from './tabLink';
import { CAPABILITY_LABELS } from './sectionGrants';
import './wiki-theme.css';

/* Раздел «Вики» — корпоративная база знаний.
 *
 * Этап 2: структура (пространства → разделы) и выдача доступов. Статьи и поиск
 * приходят на этапах 3 и 5.
 *
 * Периметр доступа показан пользователю прямо в интерфейсе. Модель прав здесь
 * глубже, чем в остальных разделах: способности роли, правила разделов, правила
 * отдельных статей и запреты поверх них. Когда уровней четыре, вопрос «почему я
 * этого не вижу» возникает неизбежно, и ответ должен быть в интерфейсе, а не
 * в логах.
 *
 * Тёмной темы нет намеренно: портал светлый, а классы dark:* из исходной вики
 * сработали бы от темы системы — darkMode в tailwind.config.cjs не задан,
 * значит Tailwind работает в режиме media.
 */

const ACCESS_MODE_LABELS = { auto: 'Автоматический', manual: 'Ручная выдача' };

/* «Разослать новостью» после правки: просили новость об изменениях, а сервер
   отдал статью целиком (wiki/routes_news.py: reason) — почему, словами. Первая
   публикация в списке нет: там статья целиком и есть новость. */
const ARTICLE_NEWS_WHOLE = {
    unchanged: 'Текст статьи не изменился — в новость вошла вся статья',
    rewritten: 'Статья переписана почти целиком — в новость вошла вся статья',
    no_baseline: 'Прежняя редакция не нашлась — в новость вошла вся статья',
};

const errText = (e, fallback) => e?.response?.data?.error || e?.message || fallback;

const StatTile = ({ icon: Icon, value, label }) => (
    <div className="flex items-center gap-3 px-4 py-3.5">
        <div className="grid h-9 w-9 shrink-0 place-items-center rounded-xl bg-indigo-50 text-indigo-600">
            <Icon size={17} />
        </div>
        <div className="min-w-0">
            <div className="text-[19px] font-semibold leading-none text-slate-900 tabular-nums">{value}</div>
            <div className="mt-1 truncate text-[12px] text-slate-500">{label}</div>
        </div>
    </div>
);

/* ДВЕРЬ ВОЗВРАТА — куда вернуть человека из статьи, открытой не с главной.
 *
 * Статью раздел показывает в одном месте — на витрине (второго экрана статьи
 * быть не должно), поэтому каталог, журнал, аналитика и помощник открывают её
 * через переключение вкладки. Вкладка-источник при этом размонтируется, и до
 * сих пор кнопка возврата уводила на главную витрину — то есть в третье место,
 * где человек не был.
 *
 * Подпись обещает ВКЛАДКУ, а не состояние внутри неё: «К помощнику», а не
 * «К ответу». Половину вкладки «Статьи» восстанавливать не нужно — catalogMode
 * и catalogBucket живут здесь и переключение на витрину переживают, — но
 * подписать выход обязана именно она: из «Переноса» вернуться «к списку статей»
 * значит попасть не туда, что было обещано.
 */
const RETURN_LABELS = {
    catalog: 'К списку статей',
    assistant: 'К помощнику',
    analytics: 'К аналитике',
    audit: 'К журналу',
    parks: 'К паркам',
    offices: 'К офисам',
    cities: 'К городам',
    overview: 'К обзору',
};

const RETURN_LABELS_HALF = {
    structure: 'К структуре',
    trainers: 'К тренажёрам',
    guests: 'К гостевому доступу',
    migration: 'К переносу',
};

/** Метка вкладки-источника. null — возвращать некуда: человек и так на главной. */
const returnDoor = (tab, mode = null) => {
    const label = (tab === 'catalog' && RETURN_LABELS_HALF[mode]) || RETURN_LABELS[tab];
    return label ? { tab, label } : null;
};

/* Дверь помощника несёт ещё и разговор: вкладка «Помощник» при уходе
   размонтируется и сама не помнит, какой ответ был открыт, — без номера
   «К помощнику» возвращало на пустой экран (разбор 30.10.2026). */
const assistantDoor = (chatId) => ({ ...returnDoor('assistant'), chatId: chatId || null });

/* Переключатель половин вкладки «Статьи»: смотреть содержимое или править
   разложение. Сегмент-контрол, а не две кнопки: это выбор ОДНОГО из двух
   состояний одного экрана, и он обязан выглядеть так же, как переключатель
   корзин ниже, — иначе два ряда пилюль читаются как разные механизмы. */
const MODES = [
    { key: 'catalog', label: 'Статьи', icon: BookOpen },
    { key: 'structure', label: 'Структура', icon: Network },
    /* Тренажёры — третья половина той же работы: «что лежит», «как разложено»
       и «чем это отрабатывают». Отдельным пунктом меню они стали бы четвёртой
       вкладкой с двумя карточками внутри. */
    { key: 'trainers', label: 'Тренажёры', icon: Gamepad2 },
    /* Гостевой доступ — четвёртая половина той же работы. «Что лежит», «как
       разложено», «чем это отрабатывают» и «кому ещё это показать». Отдельным
       пунктом меню он стал бы пятой вкладкой с одной таблицей внутри, и
       открывали бы его так же редко, как любой пункт, который надо вспомнить. */
    { key: 'guests', label: 'Гостевой доступ', icon: KeyRound },
    /* Перенос — половина ВРЕМЕННАЯ: она есть, только пока в очереди есть
       неразобранные статьи из старой вики (см. catalogModes ниже). Разберут
       очередь — половина исчезнет сама, и переключатель вернётся к трём
       кнопкам. Постоянная кнопка, которая одиннадцать месяцев в году открывает
       «ничего нет», — это ровно тот шум, которого в разделе быть не должно. */
    { key: 'migration', label: 'Перенос', icon: ArrowDownToLine },
];

/* Порядок половин — он же направление, с которого приезжает содержимое. */
const MODE_ORDER = MODES.map((mode) => mode.key);

const ModeSwitch = ({ value, onChange, allowed }) => (
    <div className="inline-flex max-w-full gap-1 overflow-x-auto rounded-2xl bg-slate-100 p-1">
        {MODES.filter((m) => allowed.includes(m.key)).map(({ key, label, icon: Icon }) => {
            const on = value === key;
            return (
                <button
                    key={key}
                    type="button"
                    aria-pressed={on}
                    onClick={() => onChange(key)}
                    className={`flex shrink-0 items-center gap-1.5 rounded-xl px-3.5 py-2 text-[13px] font-medium transition ${
                        on ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-500 hover:text-slate-700'
                    }`}
                >
                    <Icon size={14} className={on ? 'text-indigo-600' : ''} /> {label}
                </button>
            );
        })}
    </div>
);

/** Вкладка, на которую ведёт переход из колокола; '' — просьбы нет.
 *
 * Той же дверью приходит «Открыть в разделе «Вики»» из мини-чата шарика
 * (App: onOpenWikiAssistant), и у него разговора может ещё не быть — тогда
 * номера нет, а вкладка «Помощник» всё равно открывается. Вопросу без номера
 * открывать нечего. */
const bellTabOf = (focus) => {
    if (focus?.kind === 'assistant') return 'assistant';
    return focus?.id ? 'questions' : '';
};

/** Вика, в которую просьба шарика зовёт ПРЕЖДЕ вкладки; null — остаёмся в
 *  открытой. Чужую или исчезнувшую вику не открываем: просьба сработает в
 *  той, что есть, или погаснет по её набору вкладок. */
const bellSpaceOf = (focus, spaces, activeSpace) => {
    const wanted = Number(focus?.space_id) || null;
    if (!wanted || wanted === activeSpace?.id) return null;
    return spaces.some((sp) => sp.id === wanted) ? wanted : null;
};

/* Место ряда вкладок на время первого ответа /ping — та же подложка, пустая.
 *
 * Разметка НАСТОЯЩЕГО ряда: те же классы у подложки и та же кнопка внутри,
 * только невидимая и выключенная. Рост ряда поэтому считают те же правила —
 * и утилиты на компьютере, и телефонный слой (wiki-mobile.css отбирает ряд по
 * классам подложки, а высоту задаёт её кнопкам): когда вкладки встанут, ниже
 * них ничего не сдвинется. Подписей и полосок нет намеренно: каких вкладок и
 * сколько, до ответа неизвестно, а назвать «Помощник» тому, у кого он выключен,
 * — ровно та ошибка, вместо которой здесь стоит пустой ряд. Читалке о загрузке
 * говорит заготовка витрины, поэтому aria-hidden.
 */
const TabsSkeleton = () => (
    <div aria-hidden="true" className="flex gap-1 overflow-x-auto rounded-2xl bg-slate-100 p-1">
        <button
            type="button"
            disabled
            tabIndex={-1}
            className="invisible flex shrink-0 items-center gap-1.5 rounded-xl px-3.5 py-2 text-[13px] font-medium"
        >
            &#8203;
        </button>
    </div>
);

export default function WikiView({ apiBaseUrl, withAccessTokenHeader, showToast, user,
                                   initialArticleSlug, onInitialArticleConsumed,
                                   bellFocus = null, onBellFocusConsumed,
                                   directoryFocus = null, onDirectoryFocusConsumed,
                                   onOpenBaiga = null,
                                   onTabShown = null, onSpaceShown = null }) {
    const headers = useMemo(
        () => (withAccessTokenHeader ? withAccessTokenHeader() : {}),
        [withAccessTokenHeader],
    );
    const base = `${apiBaseUrl}/api/wiki`;
    const userId = user?.id || null;
    const pingKey = memoryKey(base, userId, 'ping');

    /* Ответ /ping. На первом входе его нет, на следующих — стоит прошлый
       (entryMemory.js): раздел размонтируется при уходе, и без памяти каждый
       вход начинался бы с заготовки, хотя ответ известен заранее. Свежий /ping
       всё равно уходит ниже и поправит экран, если что-то изменилось. */
    const [state, setState] = useState(() => recall(pingKey));
    /* Есть ли ответ сейчас — для обработчика сбоя: он выполняется позже
       рендера, в котором создан, и своё `state` видел бы устаревшим. */
    const answered = useRef(!!state);
    /* showToast у портала — новая функция на каждый его рендер: попав в
       зависимости loadPing, она перезапрашивала бы раздел по кругу. */
    const toast = useStableCallback(showToast);
    const [structure, setStructure] = useState(null);
    const [error, setError] = useState('');
    const [loading, setLoading] = useState(true);
    /* Ответил ли /ping хоть раз — согласием или отказом. До этого шапка держит
       место под кнопки невидимым; после — больше не прячет их, даже когда
       запрос повторяют («Попробовать снова»): кнопки, которые человек уже
       видел, исчезать на время запроса не должны. */
    const [settled, setSettled] = useState(false);
    /* «Обновить» нажал сам человек. Отдельно от loading: тот поднят и при
       тихой сверке на входе, а крутить значок на кнопке, которую никто не
       нажимал, — движение на экране ни о чём. */
    const [refreshing, setRefreshing] = useState(false);
    const [structureLoading, setStructureLoading] = useState(true);
    const [tab, setTab] = useState(WIKI_DEFAULT_TAB);
    /* ВКЛАДКА, НАЗВАННАЯ АДРЕСОМ (?view=wiki&tab=offices) — просьба, а не
       значение, и это не перестраховка. Набор вкладок считается из ответа
       /ping и тумблеров пространства, то есть ПОЗЖЕ первого рендера: поставь
       мы «Офисы» сразу, эффект «активной вкладки больше нет» вернул бы человека
       на главную раньше, чем приедут права. Просьба ждёт своего набора и
       гасится, когда выполнена или когда стало ясно, что вкладки нет. */
    const [requestedTab, setRequestedTab] = useState(() => {
        if (typeof window === 'undefined') return '';
        const search = window.location.search;
        /* Ссылка на СТАТЬЮ сильнее ссылки на вкладку: статья живёт на витрине, и
           просьба открыть «Офисы» поверх неё закрыла бы текст, ради которого
           человек перешёл. Сами метки вместе не ставятся (ссылка на вкладку
           снимает article), но адрес могли собрать и руками. */
        if (readArticleSlugFromSearch(search)) return '';
        return readWikiTabFromSearch(search);
    });
    const [searchTarget, setSearchTarget] = useState(null);   // {slug, highlight} | {park, from}
    /* Вопрос, уехавший из поиска к помощнику. Просьба одноразовая, как
       createRequest: помощник её выполняет и гасит. Своим id, а не текстом —
       один и тот же запрос, заданный дважды подряд, обязан уйти дважды. */
    const [assistantAsk, setAssistantAsk] = useState(null);   // {id, text}
    /* Переходы из колокола по «Вопросам операторов»: супервайзеру — карточка
       вопроса, оператору — разговор с ответом. Одноразовые, как assistantAsk. */
    const [questionFocus, setQuestionFocus] = useState(null);   // {id, nonce}
    const [assistantChat, setAssistantChat] = useState(null);   // {chatId, nonce}
    /* Какие просьбы «открой вкладку» раздел уже исполнил: колокол и шарик
       помощника. По ним видно, что с витрины сейчас уйдут (leavingLibrary). */
    const [bellDone, setBellDone] = useState(null);
    const [directoryDone, setDirectoryDone] = useState(null);
    const [newsCompose, setNewsCompose] = useState(null);       // {questionId, draft, nonce}
    /* Каталог разделов — данные вкладки «Статьи». Живут ЗДЕСЬ, а не в ней, по
       двум причинам: счётчики на главной берут из них свои числа (иначе «29
       статей» и список за плиткой считались бы разными запросами и разошлись),
       и «Обновить» в шапке обязана обновлять и их тоже. */
    const [catalog, setCatalog] = useState(null);
    const [catalogLoading, setCatalogLoading] = useState(true);
    /* Корзина каталога тоже здесь: на неё нажимают со СЧЁТЧИКОВ главной
       («9 черновиков» открывает каталог сразу в черновиках), а вкладка при
       уходе размонтируется и локальное состояние потеряла бы. */
    const [catalogBucket, setCatalogBucket] = useState('published');
    /* МЕСТО В КАТАЛОГЕ — выбранный раздел и раскрытые ветки дерева. Здесь по той
       же причине, что корзина: вкладка при уходе в статью размонтируется, и
       человек, разбирающий раздел по статьям, каждый раз возвращался бы к
       корню дерева.
       Раздел храним ИДЕНТИФИКАТОРОМ, а не снимком {id, name, path}: снимок
       пережил бы переименование раздела и показывал бы в шапке колонки
       вчерашнее имя. Имя и путь каталог собирает у себя из свежего дерева.
       null — «все статьи корзины», это полноценная выборка, а не «ничего не
       выбрано» (см. viewingAll в WikiCatalog). */
    const [catalogSection, setCatalogSection] = useState(null);
    const [catalogOpenSections, setCatalogOpenSections] = useState(() => new Set());
    /* Страница списка — там же и по той же причине: раздел мы человеку вернули,
       а пятая страница внутри него без этого начиналась бы заново после каждой
       прочитанной статьи. Сбрасывает её сам каталог, когда меняется выборка. */
    const [catalogPage, setCatalogPage] = useState(1);

    /* Что показывает вкладка «Статьи»: каталог или правку структуры. Отдельной
       вкладки «Структура» больше нет — по решению владельца обе половины одной
       работы («что лежит» и «как разложено») собраны под одним пунктом меню и
       переключаются здесь. */
    const [catalogMode, setCatalogMode] = useState('catalog');
    /* Просьба открыть редактор новой статьи. Кнопка живёт в шапке раздела и
       работает с ДВУХ вкладок — с главной и из каталога, — а сам редактор
       принадлежит витрине статей.
       Просьба одноразовая, как initialSlug, а не счётчик нажатий: при переходе
       из каталога витрина монтируется заново и уже с новым значением счётчика,
       то есть сравнивать его было бы не с чем — кнопка молча не срабатывала бы.
       Гасит просьбу тот, кто её выполнил. */
    const [createRequest, setCreateRequest] = useState(null);
    /* Правка статьи из каталога. Редактор там не живёт (в каталоге нет ни
       читалки, ни оглавления), поэтому просьба уезжает на витрину — тем же
       путём, каким из каталога открывается сама статья. */
    const [editTarget, setEditTarget] = useState(null);   // {slug}
    // Тем же способом заголовок раздела возвращает витрину на главную.
    const [homeTick, setHomeTick] = useState(0);
    /* Выбранное пространство. Переживает перезаход в раздел: человек работает
       в одной вике неделями, и заново выбирать её при каждом входе — работа
       вместо результата. Храним ИДЕНТИФИКАТОР, а не объект: список приходит с
       сервера, и сохранённая копия устарела бы при первом переименовании. */
    const [spaceId, setSpaceId] = useState(() => {
        /* Пространство из ПРИСЛАННОЙ ССЫЛКИ сильнее сохранённого: у отправителя
           и получателя вики выбраны разные, и без этого ссылка на «Офисы»
           Таксопарков открывала бы офисы той вики, в которой получатель был в
           прошлый раз. Недоступное пространство подставится обратно первым
           доступным — см. activeSpace. */
        const fromLink = typeof window === 'undefined'
            ? 0 : readWikiSpaceFromSearch(window.location.search);
        if (fromLink) return fromLink;
        const saved = Number(localStorage.getItem('wiki:space'));
        return Number.isFinite(saved) && saved > 0 ? saved : null;
    });
    const [spaceModal, setSpaceModal] = useState(null);   // {mode:'create'|'edit'}
    /* Импорт из базы знаний Яндекс Про. Просьбой, а не флагом: диалог живёт на
       уровне раздела и открывается из шапки любой вкладки. */
    const [yandexImport, setYandexImport] = useState(null);
    /* Отделы для конструктора. Тянем их ОДИН раз на раздел, а не при каждом
       открытии окна: список отделов компании меняется раз в квартал. */
    const [departments, setDepartments] = useState([]);
    const rootRef = useRef(null);
    /* prefers-reduced-motion: CSS-переходы глушит правило в теме, но framer
       пишет инлайновые стили и под него не подпадает — нужен свой флаг.
       Тот же приём, что в поиске раздела (WikiSearch). */
    const reduceMotion = useReducedMotion();

    /* РАЗДЕЛ «ОТКРЫЛСЯ», когда есть ответ /ping. До него неизвестны ни права, ни
       пространство — а из них считается всё, что стоит на экране: набор
       вкладок, кнопки шапки, чьи статьи и парки показывать. Раньше это место
       заполнялось умолчаниями («чего нет — то включено», прав нет ни одного):
       человек полсекунды видел семь вкладок вместо своих одиннадцати и витрину
       без пространства, а на ответе всё перерисовывалось — вкладки менялись,
       экран прыгал на высоту заглушки, оглавление и подборки запрашивались
       второй раз (жалоба владельца 13.10.2026: «сначала выходят некоторые
       разделы, пролаг и разделы, которые имеются»). Умолчание — не ответ:
       пока ответа нет, на его месте стоит заготовка. */
    const ready = !!state;

    /* Способности считаем ДО загрузчиков: loadCatalog держит isEditor в
       списке зависимостей, а const в теле компонента до своей строки лежит во
       временной мёртвой зоне — объявление ниже уронило бы раздел. */
    const capabilities = state?.capabilities || {};
    const granted = Object.keys(CAPABILITY_LABELS).filter((key) => capabilities[key]);
    const counters = state?.counters;
    const subjects = state?.subjects || {};
    const canManageStructure = !!(capabilities.can_manage_structure || capabilities.can_manage_access);
    const canManageAccess = !!capabilities.can_manage_access;
    /* Право раздавать доступ живёт отдельно от способностей: у супервайзера нет
       ни can_manage_structure, ни can_manage_access, но операторов он раздаёт —
       значит вкладку «Структура» ему показать надо, пусть и без правки дерева. */
    const canGrantAccess = state?.grant_ceiling != null;
    /* Право выдавать ГОСТЕВОЙ доступ — у супервайзера и выше. Считает сервер и
       присылает готовым признаком: право живёт в ДОЛЖНОСТИ, отдельной лестницей
       (access.GUEST_GRANT_CEILING), и в словаре способностей его нет вовсе.
       Вывести его здесь по роли было бы вторым источником истины. */
    const canGrantGuest = !!state?.can_grant_guest;
    /* Журнал — с должности СВ и выше (решение владельца 25.08.2026). Признак,
       как и гостевой, приходит с сервера готовым: право живёт в ДОЛЖНОСТИ, в
       словаре способностей его нет, а лестница ролей, выведенная здесь второй
       раз, разошлась бы с серверной молча — вкладка появлялась бы у того, кому
       роут отвечает 403. */
    const canReadAudit = !!state?.can_read_audit;
    /* Вправе ли человек публиковать новости. Тот же признак, что и право
       раздавать доступ: раздел «Новости» намеренно взял лестницу вики целиком
       (news/access.py: publish_ceiling делегирует wiki_access.grant_ceiling),
       и второй ответ на тот же вопрос — «кого этот человек вправе адресовать»
       — разошёлся бы с первым молча. Что делегирование не отвяжут, сторожит
       tests/test_news.py::NewsLadderTests. */
    const canPublishNews = state?.grant_ceiling != null;
    /* Что открыто МНЕ и до какого срока. Едет тем же ответом /ping: срок обязан
       быть виден на любой вкладке, а второй запрос ради подписи в шапке дал бы
       вкладку, на которой подпись почему-то не появляется. */
    const guestGrants = useMemo(() => state?.guest_access || [], [state]);
    const canEdit = !!(capabilities.can_edit || capabilities.can_publish);
    /* Каталог — инструмент того, кто ведёт базу знаний: он показывает разом
       черновики, архив и объём каждого раздела. Читателю всё это не нужно, и
       по решению владельца вкладку ему не показываем. Формула та же, что у
       счётчиков на главной (WikiLibrary: isEditor), — «редактор» обязан
       означать одно и то же во всём разделе. */
    const isEditor = !!(capabilities.can_create || canEdit);

    /* Пространства приходят из ping вместе со способностями: набор вкладок
       нужен раньше дерева разделов, иначе «Помощник» мигнул бы у того, кому
       его выключили. */
    const spaces = useMemo(() => state?.spaces || [], [state]);
    /* Выбранное пространство может исчезнуть между заходами — его убрали в
       архив или закрыли от отдела. Тогда берём первое доступное, а не пустоту:
       раздел обязан открыться. */
    const activeSpace = useMemo(
        () => spaces.find((sp) => sp.id === spaceId) || spaces[0] || null,
        [spaces, spaceId],
    );
    /* Стажёр — только тренажёры (08.12.2026): вкладки, кроме главной, выключены.
       Признак — по должности из профиля, а не из ответа /ping: витрина ходит за
       рельсом парков одновременно с /ping, и стажёр получил бы отказ раньше, чем
       узнал бы, что рельса у него нет. Сервер считает то же правило
       (trainers_only в ответе /ping) — оба источника складываются. */
    const traineeUser = isRestrictedTrainee(user);
    const trainersOnly = traineeUser || Boolean(state?.trainers_only);
    const features = useMemo(() => effectiveFeatures(activeSpace, { trainersOnly }),
        [activeSpace, trainersOnly]);

    /* Дерево, суженное до активного пространства. Витрина, каталог, оглавление
       и журнал получают ИМЕННО его: сервер отдаёт всё, к чему у человека есть
       доступ (в том числе соседнее пространство у супер-админа), а на экране
       одновременно живёт ровно одно — то, что выбрано переключателем.
       Сужаем здесь, в одном месте, а не в каждой витрине: пять независимых
       фильтров по space_id разъедутся на первой же новой витрине. */
    const scopedStructure = useMemo(() => {
        if (!structure) return structure;
        if (!activeSpace) return structure;
        return {
            ...structure,
            spaces: (structure.spaces || []).filter((sp) => sp.id === activeSpace.id),
            sections: (structure.sections || [])
                .filter((x) => x.space_id === activeSpace.id),
        };
    }, [structure, activeSpace]);
    const canManageSpaces = !!structure?.can_manage_spaces;
    /* Строит ли человек дерево ХОТЯ БЫ ГДЕ-ТО. Считает сервер: с 27.08.2026
       подразделы заводит не только носитель способности, но и тот, кому выдали
       ветку тумблером «Может заводить подразделы», — а способности вики у него
       нет вовсе, и по ней половину «Структура» ему было бы не показать. */
    const canBuildSections = !!structure?.can_manage_some_sections;

    /* Запоминаем ФАКТИЧЕСКИ показанное пространство, а не то, что попросили:
       после архивации выбранного иначе сохранился бы идентификатор, которого
       больше нет, и следующий заход снова начинался бы с подстановки.
       Выбор при этом НЕ переписываем: подстановка живёт в activeSpace и на
       каждом рендере считается заново. Запись сюда ломала создание — только
       что заведённое пространство ещё не приехало в ping, подстановка честно
       давала первое из старого списка, и она же затирала выбор новым. Человек
       нажимал «Создать» и оставался в прежней вике.
       Порталу сообщаем то же значение: по нему отвечает шарик помощника,
       который висит над разделом (AssistantOrb: askSpace). */
    const reportSpace = useStableCallback(onSpaceShown);
    useEffect(() => {
        if (!activeSpace) return;
        localStorage.setItem('wiki:space', String(activeSpace.id));
        reportSpace(activeSpace.id);
    }, [activeSpace, reportSpace]);

    const loadPing = useCallback(() => {
        setLoading(true);
        return axios.get(`${base}/ping`, { headers })
            .then((r) => {
                remember(pingKey, r.data);
                answered.current = true;
                /* Прежние объекты там, где ответ не изменился: сверка на входе
                   и «Обновить» тогда не трогают ни вкладки, ни каталог — им не
                   с чего перерисовываться и перезапрашиваться. */
                setState((prev) => keepUnchanged(prev, r.data));
                setError('');
                return true;
            })
            .catch((e) => {
                /* СБОЙ при уже известном ответе (сеть моргнула, сервер
                   перезапускается после выкладки) раздел не трогает: права от
                   этого не изменились. Раньше любой неудачный /ping стирал
                   ответ — и человека, правившего «Структуру» или читавшего
                   «Журнал», выбрасывало на главную с вкладками «по умолчанию».
                   Об ошибке говорит тост, а не карточка «Раздел недоступен»:
                   раздел доступен, не дошло одно обновление. */
                if (answered.current && !isRefusal(e)) {
                    toast('Не удалось обновить вики: сервер не ответил. На экране прежние данные.', 'error');
                    return false;
                }
                // Отказ — и прошлому ответу верить нельзя: доступ могли снять.
                remember(pingKey, null);
                answered.current = false;
                setState(null);
                setError(errText(e, 'Не удалось связаться с разделом'));
                return false;
            })
            .finally(() => { setLoading(false); setSettled(true); });
    }, [base, headers, pingKey, toast]);

    /* Стажёру дерево не нужно: у него вместо витрины статей — витрина
       тренажёров из кода (WikiTrainerShelf), и сервер эту дверь ему не
       открывает. Признак — по профилю (traineeUser), а не trainersOnly: тот
       дополняется ответом /ping, и смена зависимости перезапустила бы эффект
       ниже вместе со вторым /ping. */
    const loadStructure = useCallback(() => {
        if (traineeUser) return Promise.resolve();
        setStructureLoading(true);
        return axios.get(`${base}/structure`, { headers })
            .then((r) => setStructure(r.data))
            .catch(() => setStructure(null))
            .finally(() => setStructureLoading(false));
    }, [base, headers, traineeUser]);

    /* Каталог грузим только редактору: и вкладка, и счётчики на главной
       принадлежат ему одному, а сервер читателю всё равно ответит 403. */
    const loadCatalog = useCallback(() => {
        if (!isEditor) {
            setCatalog(null);
            /* «Каталог не нужен» — вывод из ответа /ping, а не из его отсутствия.
               До ответа редактором не выглядит никто, и снятый здесь флаг
               загрузки давал редактору кадр «каталог уже не грузится, но его и
               нет»: полки главной вставали без плиток-счётчиков, тут же
               сменялись заглушкой и вставали снова, уже с плитками. */
            if (ready) setCatalogLoading(false);
            return Promise.resolve();
        }
        setCatalogLoading(true);
        /* Просим ФАКТИЧЕСКИ показанное пространство, а не сохранённое: до
           первого ответа ping сохранённого может не быть вовсе, и каталог
           пришёл бы за всю вику, а потом перезапросился. */
        return axios.get(`${base}/catalog`,
                         { headers, params: { space_id: activeSpace?.id || null } })
            .then((r) => setCatalog(r.data))
            .catch(() => setCatalog(null))
            .finally(() => setCatalogLoading(false));
    }, [base, headers, isEditor, activeSpace, ready]);

    useEffect(() => { loadPing(); loadStructure(); }, [loadPing, loadStructure]);

    /* Отделы — только тому, кто настраивает пространства: остальным этот
       запрос вернёт 403 и добавит красную строку в консоль на каждом заходе.

       scope=all — ЕДИНСТВЕННОЕ место, которому нужен полный список отделов, и
       нужен он по делу: здесь пространство раздают отделам, а сузить выбор до
       отделов этого же пространства значило бы запереть дверь ключом, лежащим
       внутри — новому пространству некого было бы выдать. Все остальные
       справочники сужены пространством (см. wiki/routes_structure.py). */
    useEffect(() => {
        if (!canManageSpaces) return;
        axios.get(`${base}/access/subjects`, { headers, params: { scope: 'all' } })
            .then((r) => setDepartments(r.data?.department || []))
            .catch(() => setDepartments([]));
    }, [base, headers, canManageSpaces]);
    // Отдельным эффектом: способности приходят из ping, то есть ПОЗЖЕ первого
    // рендера, и общий эффект пропустил бы загрузку каталога у редактора.
    useEffect(() => { loadCatalog(); }, [loadCatalog]);

    /* Вкладку показывают ДВА независимых условия: способности человека и
       тумблеры пространства. Их нельзя складывать в одно — они отвечают на
       разные вопросы («вправе ли он» и «есть ли это здесь вообще»), и,
       слитые, однажды прочитаются как «нет права» там, где просто выключено.

       До ответа /ping набор ПУСТ (ready), а не «какой получится по
       умолчанию»: оба условия приезжают этим ответом. Всё, что сверяется с
       набором — вкладка из адреса, переход из колокола, «активной вкладки
       больше нет», — тем самым ждёт настоящих прав, а не их отсутствия. */
    const tabs = useMemo(() => ([
        { key: 'library', label: 'Главная', icon: Home, show: true },
        // Показан всем: периметр считает сервер, и гейт по способности здесь
        // был бы вреден — он мигал бы false во время загрузки ping, а эффект
        // ниже выкидывал бы человека из открытого чата.
        { key: 'assistant', label: 'Помощник', icon: Sparkles, show: features.assistant },
        /* «Вопросы» — вопросы операторов, на которые не ответил помощник
           (задача #321). Разбирает тот, кто вправе адресовать отделу новость:
           разбор ею и заканчивается, поэтому признак тот же, что у «Новостей»
           (wiki/questions.py: reviewer_scope). Без помощника вопросам взяться
           неоткуда — отсюда и его тумблер. */
        { key: 'questions', label: 'Вопросы', icon: MessageCircleQuestion,
          show: features.assistant && canPublishNews },
        /* Каталог и правка структуры — один пункт меню: «что лежит в разделе»
           и «как разделы устроены» это две половины одной работы, и раньше
           между ними приходилось прыгать по вкладкам. Внутри — переключатель.
           Показываем тому, у кого есть хоть одна из половин. */
        { key: 'catalog', label: 'Статьи', icon: BookOpen,
          /* canGrantGuest — четвёртый вход, и он не лишний: у супервайзера нет
             ни способностей can_manage_*, ни, бывает, права правки, а половину
             «Гостевой доступ» он обязан видеть. Без этого входа вкладка не
             появилась бы, а половина внутри неё — тем более. */
          show: features.catalog && (isEditor || canManageStructure
                                     || canGrantAccess || canGrantGuest) },
        /* «Новости» — ВСЕМ (решение владельца 17.09.2026, задача #342):
           читателю вкладка показывает только адресованные ему новости и даёт
           пройти прикреплённый тест или тренажёр после того, как окно
           закрыто; тому, кто вправе публиковать (canPublishNews), — ещё и
           управление. Что именно показать, решает WikiNews по ответу сервера. */
        { key: 'news', label: 'Новости', icon: Megaphone,
          show: features.news },
        { key: 'overview', label: 'Обзор', icon: ShieldCheck, show: features.overview },
        { key: 'parks', label: 'Парки', icon: Building2, show: features.parks },
        { key: 'offices', label: 'Офисы', icon: MapPin, show: features.offices },
        /* «Города» (задача #322) — всем, как «Офисы»: карточка города —
           справка для оператора, а правку сервер открывает по той же
           способности, что у справочника офисов. Список у каждого
           пространства свой (wiki_cities.space_id). */
        { key: 'cities', label: 'Города', icon: MapIcon, show: features.cities },
        // Отдельных вкладок «Структура» и «Доступы» нет: структура переехала
        // внутрь «Статей» переключателем, а права выдаются из строки раздела
        // там же. Раздел выбран тем, что человек на него нажал, а не селектом
        // из плоского списка, где ветки СЗоВ и ОП одноимённые.
        /* Аналитика — редактору: отчёт про базу знаний нужен тому, кто её
           ведёт, а не только администратору доступов (решение владельца).
           Формула редактора тут та же, что у каталога и у сервера
           (routes_analytics: _is_editor), — иначе вкладка появлялась бы в меню
           у того, кому сервер отвечает 403. Администратора доступов без прав
           правки пропускаем отдельно: вкладка у него уже была.
           Стоит перед журналом: отчёт открывают регулярно, аудит — по поводу. */
        { key: 'analytics', label: 'Аналитика', icon: LineChart,
          show: features.analytics && (isEditor || canManageAccess) },
        /* Журнал видит супервайзер и выше — и администратор доступов, у
           которого он был и раньше: обе двери сложены в один признак на
           сервере (access.may_read_audit). */
        { key: 'audit', label: 'Журнал', icon: ScrollText,
          show: features.audit && canReadAudit },
    ].filter((t) => ready && t.show)),
    [ready, canManageStructure, canManageAccess, canGrantAccess, canGrantGuest,
     canReadAudit, canPublishNews, isEditor, features]);

    /* Поиск предлагает спросить помощника ровно тогда, когда вкладка помощника
       вообще есть: у пространства без неё это была бы кнопка в никуда.
       Периметр и готовность индекса проверяет уже сам помощник — знать о них
       поиску не нужно, а лишний запрос /ai/status на каждый заход в раздел
       стоил бы дороже редкого перехода на пустой чат. */
    const canAskAssistant = useMemo(
        () => tabs.some((t) => t.key === 'assistant'), [tabs]);

    const askAssistant = useCallback((question) => {
        const text = String(question || '').trim();
        if (!text) return;
        setTab('assistant');
        setAssistantAsk({ id: `${Date.now()}-${text}`, text });
    }, []);

    /* Справочник — из поиска и из источника под ответом помощника
       (wiki/directory.py): строка офиса открывает «Офисы» на этом офисе, строка
       комиссий — «Города» на этом городе. Дверь — только туда, где вкладка
       есть, по той же причине, что у помощника выше. Просьба одноразовая, как
       questionFocus: вкладка выполняет её после загрузки и гасит. */
    const canOpenOffices = useMemo(() => tabs.some((t) => t.key === 'offices'), [tabs]);
    const canOpenCities = useMemo(() => tabs.some((t) => t.key === 'cities'), [tabs]);
    const [officeFocus, setOfficeFocus] = useState(null);   // {officeId, city, nonce}
    const [cityFocus, setCityFocus] = useState(null);       // {cityId, nonce}
    const openDirectory = useCallback((target, door = null) => {
        const tabKey = target?.tab || directoryTab(target);
        if (tabKey !== 'offices' && tabKey !== 'cities' && tabKey !== 'parks') return;
        // Запись из соседнего пространства (история помощника) — сначала в него.
        const space = Number(target.space_id) || null;
        if (space && space !== activeSpace?.id) setSpaceId(space);
        /* Карточка «Парков» под ответом помощника (wiki/park_cards.py) —
           страница парка на витрине, как из рельса, с дверью назад: её даёт
           помощник (с разговором), иначе — вкладка, откуда пришли. Слаг не
           влез в источник — вкладка «Парки» (parkTarget). */
        if (tabKey === 'parks') {
            const page = parkTarget(target);
            setTab(page.tab);
            if (page.park) setSearchTarget({ park: page.park, from: door || returnDoor(tab, catalogMode) });
            return;
        }
        // У строки поиска — id и город самой записи, у источника помощника —
        // ref_id и ref_city; у «всей вкладки» записи нет вовсе.
        const own = target.kind === 'office' || target.kind === 'city';
        const id = own ? target.id : (target.ref_id ?? null);
        const nonce = Date.now();
        setTab(tabKey);
        if (tabKey === 'offices') {
            setOfficeFocus({ officeId: id, city: target.city ?? target.ref_city ?? null, nonce });
        } else {
            setCityFocus({ cityId: id, nonce });
        }
    }, [activeSpace, tab, catalogMode]);
    const consumeOfficeFocus = useCallback(() => setOfficeFocus(null), []);
    const consumeCityFocus = useCallback(() => setCityFocus(null), []);

    /* Источник «Классификатор авто» под ответом помощника (wiki/classifier.py):
       статья-калькулятор открывается уже на машине, годе и городе из ответа.
       Цитату в подсветку не отдаём — текста у этой статьи нет. nonce отличает
       повторное нажатие от уже применённой заготовки (ClassifierView). */
    const openClassifierSource = useCallback((source, from = null) => {
        const car = classifierPrefillOf(source);
        const prefill = car ? { ...car, nonce: Date.now() } : null;
        setTab('library');
        setSearchTarget({ slug: CLASSIFIER_SLUG, prefill, from });
    }, []);

    /* Половины вкладки «Статьи» гейтятся по отдельности: каталог — редактору,
       структура — тому, кто правит дерево или раздаёт доступы. Обычно человек
       имеет обе (см. матрицу в wiki/access.py), но роль вики можно собрать
       руками, и на такой сборке половина обязана просто не появиться. */
    const catalogModes = useMemo(() => [
        ...(isEditor && features.catalog_articles ? ['catalog'] : []),
        ...((canManageStructure || canGrantAccess || canBuildSections)
            && features.catalog_structure ? ['structure'] : []),
        // Тренажёры — редактору: это инструмент того, кто СТАВИТ тренажёр в
        // статью. Читателю он не нужен, тренажёр к нему приходит кнопкой в тексте.
        ...(isEditor && features.catalog_trainers ? ['trainers'] : []),
        /* Гостевой доступ — супервайзеру и выше, тому, кто РАЗДАЁТ, а не тому,
           кто пишет: редактор без права выдавать ничего бы здесь не сделал.
           Право живёт в должности, поэтому его считает сервер и присылает
           признаком can_grant_guest — вывести его из способностей нельзя.
           Администратора доступов пропускаем отдельно: у него мастер-ключ, а
           должность бывает любая. */
        ...((canGrantGuest || canManageAccess) && features.catalog_guests
            ? ['guests'] : []),
        /* Перенос — по ОСТАТКУ работы, а не по тумблеру пространства: это разовая
           процедура, а не часть раздела, и настраивать её видимость незачем.
           Число берём из каталога — он уже посчитал периметр, и половина
           появляется ровно тогда, когда за ней есть что показать. */
        ...(isEditor && (catalog?.migration?.pending || 0) > 0 ? ['migration'] : []),
    ], [isEditor, canManageStructure, canGrantAccess, canBuildSections, canGrantGuest,
        canManageAccess, features, catalog]);

    /* Смена вики в шапке — смена всего дерева: раздел, выбранный в прежней, в
       новой не существует, а поднятый выбор пережил бы её молча и повесил бы в
       шапке колонки имя из чужой вики. */
    useEffect(() => {
        setCatalogSection(null);
        setCatalogOpenSections(new Set());
    }, [activeSpace?.id]);

    /* Сторона, с которой въезжает выбранная половина. Предыдущую держим в ref,
       а не в состоянии: она нужна только для стартового смещения анимации, и
       лишний рендер на её запись был бы чистой платой ни за что. */
    const previousMode = useRef(catalogMode);
    const modeSlide = MODE_ORDER.indexOf(catalogMode) >= MODE_ORDER.indexOf(previousMode.current)
        ? 16 : -16;
    useEffect(() => { previousMode.current = catalogMode; }, [catalogMode]);

    // Доступная человеку половина может не совпасть с выбранной — например,
    // права сузились между заходами.
    useEffect(() => {
        /* Только при ответе /ping: после отказа прав нет ни одного, набор
           половин сводится к тому, что знает дерево, — и человек, вернувшись
           после «Попробовать снова», оказывался бы в «Структуре» вместо
           каталога, из которого не уходил. */
        if (ready && catalogModes.length && !catalogModes.includes(catalogMode)) {
            setCatalogMode(catalogModes[0]);
        }
    }, [ready, catalogModes, catalogMode]);

    // Если права сузились между заходами, активная вкладка может исчезнуть.
    useEffect(() => {
        if (tabs.length && !tabs.some((t) => t.key === tab)) setTab(WIKI_DEFAULT_TAB);
    }, [tabs, tab]);

    /* ПРИШЛИ ПО ССЫЛКЕ НА ВКЛАДКУ. Открываем её, когда она появилась в наборе,
       — тем же способом, каким приходит переход из колокола.

       Просьбу гасим и в случае «вкладки нет»: ответ /ping уже получен, набор
       окончательный, а непогашенная просьба заперла бы адресную строку —
       синхронизация ниже её ждёт. Человек в этом случае остаётся на главной:
       ссылку прислали на то, чего ему не показывают.

       useLayoutEffect, как и у перехода из колокола ниже: смена вкладки из
       него применяется ДО отрисовки, и кадр «открыта главная», с которого тут
       же уходят, на экран не попадает вовсе. */
    useLayoutEffect(() => {
        if (!requestedTab) return;
        if (tabs.some((t) => t.key === requestedTab)) {
            setTab(requestedTab);
            setRequestedTab('');
            return;
        }
        if (!loading && tabs.length) setRequestedTab('');
    }, [requestedTab, tabs, loading]);

    /* ОТКРЫТАЯ ВКЛАДКА В АДРЕСНОЙ СТРОКЕ. Пишем её на каждое переключение: в
       приложении на телефоне адресной строки не видно вовсе, но перезагрузка и
       возврат по истории берут адрес именно отсюда, а на компьютере его
       копируют прямо из строки. Отдельной кнопки «Ссылка» в шапке больше нет
       (решение владельца 06.10.2026: «они вообще не нужны»).

       Пока просьба из ссылки не выполнена, адрес не трогаем: иначе первый же
       рендер (tab ещё 'library') стёр бы метку, ради которой человек и перешёл
       по ссылке. */
    useEffect(() => {
        if (requestedTab) return;
        /* Пространство — в адрес, только когда их несколько: у одной вики метка
           в каждой ссылке ничего не решает. */
        syncWikiTabLink(tab, spaces.length > 1 ? activeSpace?.id : null);
    }, [tab, requestedTab, spaces.length, activeSpace]);

    /* Пришли из колокола по «Вопросам операторов». Вкладку открываем, только
       когда она уже есть в наборе: права приезжают с ping ПОЗЖЕ первого
       рендера, и раньше времени эффект выше вернул бы человека на главную.
       До этого просьба просто ждёт, а гасится — когда выполнена.

       Шарик приходит той же дверью и называет вику, по которой отвечал. Она
       бывает не той, что открыта: в открытой «Помощник» выключен, и сервер
       подставил первую доступную. Тогда сначала в неё — как источник-справочник
       из соседнего пространства (openDirectory), — а вкладку откроет следующий
       проход, уже по её набору. Исполненная просьба не повторяется: иначе
       смена вики в шапке возвращала бы человека туда, откуда он ушёл. */
    const bellSpace = bellSpaceOf(bellFocus, spaces, activeSpace);
    useLayoutEffect(() => {
        const target = bellTabOf(bellFocus);
        if (!target || bellDone === bellFocus) return;
        if (bellSpace) {
            setSpaceId(bellSpace);
            return;
        }
        if (!tabs.some((t) => t.key === target)) {
            /* Набор окончательный (свежий ответ получен), а вкладки в нём нет:
               просьбу гасим, как и вкладку из адреса. Непогашенная, она
               дождалась бы своего набора — и перебросила бы человека в чат
               помощника в тот момент, когда он просто сменил пространство в шапке. */
            if (ready && !loading) onBellFocusConsumed?.();
            return;
        }
        setBellDone(bellFocus);
        setTab(target);
        if (target !== 'assistant') setQuestionFocus({ id: bellFocus.id, nonce: bellFocus.nonce });
        // Шарик без разговора просит только вкладку — открывать в ней нечего.
        else if (bellFocus.id) setAssistantChat({ chatId: bellFocus.id, nonce: bellFocus.nonce });
        onBellFocusConsumed?.();
    }, [bellFocus, bellDone, bellSpace, tabs, ready, loading, onBellFocusConsumed]);

    /* Источник-справочник из шарика помощника (App.onOpenWikiTarget): вкладка
       «Офисы»/«Города» на записи. Ждём ОТВЕТА /ping — свежего или запомненного
       с прошлого входа, — а не появления вкладки в наборе: без ответа
       пространство ещё не выбрано — вкладка ушла бы за данными без него, и у
       кого пространств два, сервер ответил бы «укажите пространство», а
       просьба сгорела бы на пустом списке. Вкладку проверяем у пространства
       ЗАПИСИ (шарик живёт и над соседним), а недоступное пространство просьбу
       просто гасит: открыть ту же вкладку в чужом значило бы показать не то.

       Свежего ответа при запомненном не ждём: раньше на это время человеку
       показывали главную — полсекунды, со всеми её запросами, — и только
       потом открывали «Офисы», за которыми он и шёл.

       Обычный useEffect, в отличие от двух переходов выше: «Офисы», открытые
       с просьбой показать запись, смонтированные синхронным рендером, уходят
       за списком дважды (их таймер загрузки успевает сработать раньше
       перерисовки с этой просьбой) — проверено на стенде. Кадр до перехода
       витрина при этом не рисует вовсе (leaving). */
    useEffect(() => {
        if (!directoryFocus?.tab || directoryDone === directoryFocus) return;
        if (loading && !state) return;
        setDirectoryDone(directoryFocus);
        // Классификатор — статья, а не вкладка: пространство ей не нужно.
        if (directoryFocus.tab === CLASSIFIER_TAB) {
            if (state) openClassifierSource(directoryFocus);
            onDirectoryFocusConsumed?.();
            return;
        }
        const wanted = Number(directoryFocus.space_id) || null;
        const target = wanted ? spaces.find((sp) => sp.id === wanted) : null;
        const allowed = wanted
            ? !!target && !!effectiveFeatures(target, { trainersOnly })[directoryFocus.tab]
            : tabs.some((t) => t.key === directoryFocus.tab);
        if (state && allowed) openDirectory(directoryFocus);
        onDirectoryFocusConsumed?.();
    }, [directoryFocus, directoryDone, tabs, spaces, state, loading, openDirectory,
        openClassifierSource, onDirectoryFocusConsumed, trainersOnly]);

    /* С ВИТРИНЫ ВОТ-ВОТ УЙДУТ: вкладка из адреса, переход из колокола или
       справочник из шарика помощника ещё не исполнены, но эффекты выше сделают
       это этим же коммитом (или с ответом /ping). Витрина на это время не
       готова — иначе она успевала сходить за оглавлением, подборками и
       парками ради экрана, который сейчас сменится.

       Исполненное помнит сам раздел (bellDone, directoryDone), а не «родитель
       погасил просьбу»: просьба, которую почему-либо не сняли, не должна
       навсегда оставить витрину заготовкой. Колокол считается, только если его
       вкладка в наборе есть: без неё просьба ждёт, и витрина работает.
       Классификатор из шарика — тоже уход: статья откроется на месте главной,
       и рисовать главную на кадр перед ней незачем. */
    const bellTab = bellTabOf(bellFocus);
    const bellPending = !!bellTab && bellDone !== bellFocus
        // До ответа набора ещё нет: уйдут ли — неизвестно, и за данными не спешим.
        // Зовут в другую вику — уйдут тоже: вкладку откроют уже там.
        && (!ready || !!bellSpace || tabs.some((t) => t.key === bellTab));
    const leavingLibrary = !!requestedTab
        || bellPending
        || (!!directoryFocus?.tab && directoryDone !== directoryFocus);

    /* «Опубликовать как новость» из «Вопросов» живёт, пока открыта вкладка
       «Новости»: ушли с неё иначе — просьба снимается, и следующий заход в
       «Новости» не откроет форму давно разобранного вопроса. */
    useEffect(() => {
        if (tab !== 'news') setNewsCompose(null);
    }, [tab]);

    /* Форма закрыта — возвращаемся к вопросу, с которого пришли. Выпущенная
       новость закрывает его отметкой «новостью»; черновик или отмена оставляют
       вопрос в «Ждут статьи». */
    const finishNewsCompose = useCallback((request, newsId) => {
        setNewsCompose(null);
        /* Пришли из статьи — к ней и возвращаемся, чем бы форма ни кончилась:
           статья от новости не меняется, отмечать в ней нечего. */
        if (request?.source === 'article') {
            setTab('library');
            if (request.articleSlug) {
                setSearchTarget({ slug: request.articleSlug, from: request.from || null });
            }
            return;
        }
        if (!request?.questionId) return;
        const back = () => {
            setTab('questions');
            setQuestionFocus({ id: request.questionId, nonce: Date.now() });
        };
        if (!newsId) {
            back();
            return;
        }
        axios.post(`${base}/questions/${request.questionId}/knowledge/news-post`,
                   { news_id: newsId }, { headers })
            .catch((e) => showToast?.(e?.response?.data?.error
                || 'Новость вышла, но вопрос не отмечен', 'error'))
            .finally(back);
    }, [base, headers, showToast]);

    /* «ОПУБЛИКОВАТЬ СТАТЬЮ И КАК НОВОСТЬ» (просьба владельца 23.09.2026) — из
       статьи и из редактора. Черновик готовит СЕРВЕР (wiki/routes_news.py): он
       знает, какие картинки статьи этому человеку видны, и перекладывает их в
       кадры новости — адреса вики у читателя новости не откроются. Форма
       «Новостей» открывается заполненной тем же путём, что у вопроса
       операторов, и, закрывшись, возвращает к статье. Промис — чтобы кнопка
       в статье крутилась, пока черновик едет. */
    const composeArticleNews = useCallback((article, door = null) => {
        if (!article?.id) return Promise.resolve();
        /* Из редактора после правки вышедшей статьи приходит since_version —
           статья до этого сохранения: новость тогда собирается из того, что
           изменилось (просьба владельца 03.12.2026). Кнопка «Новостью» в
           статье его не шлёт — там новостью идёт статья целиком. */
        const since = article.since_version || null;
        return axios.post(`${base}/articles/${article.id}/news-draft`,
                          since ? { since_version: since } : {}, { headers })
            .then(({ data }) => {
                // Просили изменения, а пришла статья целиком — говорим почему.
                const whole = since && data?.mode !== 'changes'
                    ? ARTICLE_NEWS_WHOLE[data?.reason] : null;
                if (whole) showToast?.(whole, 'info');
                if (data?.skipped_photos) {
                    showToast?.(`Не все картинки статьи вошли в новость — пропущено ${
                        data.skipped_photos}`, 'info');
                }
                setNewsCompose({
                    source: 'article',
                    articleSlug: article.slug,
                    // Дверь статьи — вернуть её вместе со статьёй.
                    from: door,
                    draft: {
                        title: data?.title || '',
                        body: data?.body || '',
                        photos: data?.photos || [],
                        trainer_key: data?.trainer_key || null,
                        audience: [],
                    },
                    nonce: Date.now(),
                });
                setTab('news');
            })
            .catch((e) => showToast?.(e?.response?.data?.error
                || 'Не удалось подготовить новость из статьи', 'error'));
    }, [base, headers, showToast]);

    /* «НОВОСТЬ → СТАТЬЯ» (просьба владельца 03.12.2026) — обратное направление.
       Новость вышла, человек выбрал на экране «Сохранить в вики», что сделать:
       открываем редактор выбранной статьи или новой и несём новость с собой —
       черновик ИИ готовит уже там (WikiAiDraft), а сохраняет человек. Просьбы
       те же одноразовые, что у кнопки «Новая статья» и правки из каталога;
       from: 'news' — закрытый без сохранения редактор вернёт к «Новостям». */
    const newsToArticle = useCallback(({ mode, article, news }) => {
        if (!news) return;
        setTab('library');
        if (mode === 'update' && article?.slug) {
            setEditTarget({ slug: article.slug, news, from: 'news' });
        } else {
            setCreateRequest({ news, from: 'news' });
        }
    }, []);

    /* Пришли по уведомлению об ознакомлении — открываем вкладку со статьями,
       даже если в прошлый раз ушли, например, в «Структуру». */
    useEffect(() => {
        if (initialArticleSlug) setTab('library');
    }, [initialArticleSlug]);

    /* Стажёру статей не открываем: ссылка на статью (колокол, переход из
       «Тренажёра», адрес) приводит на витрину тренажёров, а просьба гасится —
       иначе она висела бы до выхода из раздела. */
    useEffect(() => {
        if (!trainersOnly) return;
        if (initialArticleSlug) onInitialArticleConsumed?.();
        setSearchTarget((prev) => (prev ? null : prev));
    }, [trainersOnly, initialArticleSlug, searchTarget, onInitialArticleConsumed]);

    const refresh = () => {
        setRefreshing(true);
        Promise.all([loadPing(), loadStructure(), loadCatalog()])
            // Об отказе /ping уже сказано — карточкой или тостом; зелёное
            // «Обновлено» рядом с ними было бы неправдой.
            .then(([pinged]) => { if (pinged) showToast?.('Обновлено', 'success'); })
            .finally(() => setRefreshing(false));
    };

    /* Возврат из статьи на вкладку, с которой её открыли.
     *
     * Сверяемся с НАБОРОМ вкладок: он считается из ping и features, и права
     * могли сузиться, пока человек читал статью, — эффект выше в этом случае
     * всё равно выкинет на главную, но уже после мигания пустым экраном.
     *
     * Прокрутку ставит эта сторона: витрина размонтируется тем же коммитом, и
     * её собственный сброс прокрутки не выполнится — вкладка открылась бы на
     * той прокрутке, докуда дочитали статью. */
    const returnFromArticle = useCallback((exit) => {
        const known = exit?.tab && tabs.some((t) => t.key === exit.tab && t.show);
        setTab(known ? exit.tab : 'library');
        // Дверь помощника несёт разговор (assistantDoor) — открываем его же.
        if (known && exit.tab === 'assistant' && exit.chatId) {
            setAssistantChat({ chatId: exit.chatId, nonce: Date.now() });
        }
        scrollPortalTo(0);
    }, [tabs]);

    /* Заголовок раздела работает как логотип сайта: возвращает на главную вики
       из статьи, из выбранного раздела и с любой вкладки. Прокрутку сбрасываем
       сами — скроллится .main-content портала, а не окно (scrollContainer.js). */
    const goHome = () => {
        setTab('library');
        setSearchTarget(null);
        setHomeTick((n) => n + 1);
        getScrollContainer(rootRef.current)?.scrollTo({ top: 0, behavior: 'smooth' });
    };

    /* ЧЬЁ СОДЕРЖИМОЕ НА ЭКРАНЕ. Вкладка без ответа /ping жить не может: ей
       нужны пространство и права. Без ответа раздел бывает в двух случаях —
       первый вход (там открыта главная, а она ждёт под заготовкой) и отказ
       сервера: доступ сняли, раздел не выдан отделу. При отказе содержимое
       вкладки убираем целиком — раньше оно оставалось под карточкой «Раздел
       недоступен», перезапрашивалось без пространства и показывало вторую
       ошибку или разделы всех пространств разом. Сама вкладка при этом помнится:
       «Попробовать снова» вернёт человека туда, где он был.
       Главная в это правило не входит намеренно: в ней живут открытая статья
       и редактор с несохранённым текстом, а пустой она становится сама. */
    const bodyTab = ready ? tab : '';

    /* ВКЛАДКА — ПОРТАЛУ. На «Помощнике» шарик помощника гаснет, на остальных
       висит (AssistantOrb: isSuppressed). Сообщаем ту вкладку, что на экране,
       а если её вот-вот сменит просьба — вкладка из адреса или переход из
       колокола и шарика, — то ту, что встанет. Иначе при входе прямо в
       «Помощник» (перезагрузка на нём, «Открыть в разделе «Вики»» из
       мини-чата) шарик успевал бы показаться до ответа /ping и исчезнуть с
       ним. Не исполнится просьба — встанет главная, и шарик просто появится.
       Просьба, которой не дал исполниться отказ или сбой /ping, «Помощником»
       не считается: на экране карточка ошибки, а не чат.
       useLayoutEffect: шарик гаснет тем же кадром, каким встаёт вкладка. Уйдя
       из раздела, сообщаем, что вкладки больше нет. */
    const pendingTab = error ? '' : (requestedTab || (bellPending ? bellTab : ''));
    const shownTab = pendingTab || bodyTab;
    const reportTab = useStableCallback(onTabShown);
    useLayoutEffect(() => { reportTab(shownTab); }, [shownTab, reportTab]);
    useLayoutEffect(() => () => reportTab(''), [reportTab]);

    return (
        <div
            ref={rootRef}
            className="wiki-scope min-h-full bg-slate-50 px-4 pb-10 pt-[68px] sm:px-6 min-[769px]:pt-8"
            style={{ fontFamily: APPLE_FONT }}
        >
            {/* Ширина растёт со экраном: на 5xl (1024px) справочная таблица из
                шести колонок уже не помещалась и схлопывалась. Ступени, а не
                «во всю ширину»: строка текста длиной в монитор нечитаема.
                Витрине статей эти же ступени дают три колонки: рельс парков,
                центр и оглавление. */}
            <div className="mx-auto w-full max-w-5xl space-y-5 xl:max-w-6xl 2xl:max-w-[88rem]">

                {/* Отступ сверху на мобильном — под фиксированный гамбургер портала
                    (44×44, z-index 60), иначе он накроет заголовок. */}
                <header className="flex flex-wrap items-center gap-3">
                    {/* Кликабельный заголовок — не <button>: внутри лежит <h1>, а
                        заголовок внутри кнопки невалиден и теряется для screen
                        reader'ов. Поэтому role/tabIndex и клавиши вручную. */}
                    <div
                        role="button"
                        tabIndex={0}
                        aria-label="Вики: на главную раздела"
                        onClick={goHome}
                        onKeyDown={(e) => {
                            if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); goHome(); }
                        }}
                        className="-m-1 flex cursor-pointer items-center gap-3 rounded-2xl p-1 transition hover:opacity-75 active:scale-[0.99]"
                    >
                        <div className="grid h-11 w-11 shrink-0 place-items-center rounded-2xl bg-indigo-600 text-white shadow-sm">
                            <BookOpen size={21} />
                        </div>
                        <div>
                            <h1 className="text-[22px] font-semibold leading-tight tracking-[-0.01em] text-slate-900">
                                Вики
                            </h1>
                            <p className="text-[13px] text-slate-500">
                                {trainersOnly ? 'Тренажёры для обучения' : 'База знаний компании'}
                            </p>
                        </div>
                    </div>

                    {/* Переключатель пространств — сразу за названием раздела:
                        он отвечает на вопрос «чья это вика», и ответ обязан
                        стоять рядом с самим заголовком, а не в настройках. */}
                    {/* Стажёру — ни пространств, ни поиска, ни «Обновить»: у него
                        одна витрина тренажёров, и она от сервера не зависит. */}
                    {spaces.length > 0 && !trainersOnly && (
                        <WikiSpaceSwitch
                            spaces={spaces}
                            value={activeSpace?.id}
                            onChange={setSpaceId}
                            /* Полные карточки — для окна настройки: список в
                               шапке приходит из /ping и списка отделов не
                               несёт. Меню правит ЛЮБОЕ пространство, поэтому
                               сужать их активным нельзя. */
                            cards={structure?.spaces || []}
                            canManage={canManageSpaces}
                            base={base}
                            headers={headers}
                            showToast={showToast}
                            onCreate={() => setSpaceModal({ mode: 'create' })}
                            onEdit={(card) => setSpaceModal({ mode: 'edit', space: card })}
                            onRestored={(id) => { setSpaceId(id); refresh(); }}
                        />
                    )}

                    {/* Пока ответа /ping нет, группа держит своё место, но не видна:
                        редактору в неё приедут ещё две кнопки, и поиск с
                        «Обновить», показанные раньше них, на глазах уехали бы
                        влево. К тому же искать до ответа пришлось бы без
                        пространства — по всем сразу. Только до ПЕРВОГО
                        ответа: при отказе группа видна («Обновить» там —
                        способ выбраться) и на повторный запрос уже не гаснет. */}
                    {!trainersOnly && (
                        <div className={`flex w-full flex-wrap items-center gap-2 sm:ml-auto sm:w-auto ${
                            ready || settled ? '' : 'invisible'}`}
                        >
                            {/* Поиск живёт прямо в шапке: поле растёт при фокусе, выдача
                                выпадает под ним. Так он доступен с любой вкладки раздела. */}
                            <WikiSearch
                                base={base}
                                headers={headers}
                                spaceId={activeSpace?.id || null}
                                /* Пока группа не видна, ⌘K ничего не открывает:
                                   фокус в невидимое поле не встаёт, а поиск
                                   оставался бы «раскрытым» без курсора. */
                                asleep={!ready && !settled}
                                /* Поиск открывается с ЛЮБОЙ вкладки, поэтому дверь
                                   возврата — та вкладка, где человек сейчас стоит.
                                   С главной двери нет: возвращаться и так в неё. */
                                onOpenArticle={(slug, highlight) => {
                                    const from = returnDoor(tab, catalogMode);
                                    setTab('library');
                                    setSearchTarget({ slug, highlight, from });
                                }}
                                onOpenClassifier={(prefill) => {
                                    // Классификатор — теперь статья этой же вики,
                                    // поэтому никуда из раздела не уходим.
                                    const from = returnDoor(tab, catalogMode);
                                    setTab('library');
                                    setSearchTarget({ slug: CLASSIFIER_SLUG, prefill, from });
                                }}
                                onAskAssistant={canAskAssistant ? askAssistant : null}
                                onOpenOffice={canOpenOffices ? openDirectory : null}
                                onOpenCity={canOpenCities ? openDirectory : null}
                            />

                            <button
                                type="button"
                                onClick={refresh}
                                disabled={refreshing}
                                aria-busy={refreshing}
                                className={iosBtnSecondary}
                            >
                                {/* Значок крутится, пока идёт обновление: раньше на
                                    это время над вкладкой вставала заглушка и
                                    сдвигала всё содержимое вниз и обратно. У кого
                                    движение в системе уменьшено, знак работы —
                                    приглушённая кнопка: она же не даёт нажать
                                    второй раз, пока идёт первый. */}
                                <RefreshCw
                                    size={15}
                                    className={refreshing ? 'animate-spin motion-reduce:animate-none' : ''}
                                /> Обновить
                            </button>

                            {/* Действие вкладки со статьями — в шапке рядом с «Обновить»,
                                как в макете.
                                Показываем на ДВУХ вкладках: на главной и в каталоге.
                                Каталог — рабочее место того, кто ведёт базу знаний:
                                он разбирает там разделы и черновики, и «создать
                                статью» ему нужно ровно оттуда, а не после
                                возвращения на главную. Место у кнопки при этом одно
                                и то же — на другие вкладки она не выходит, потому
                                что редактор принадлежит витрине статей. */}
                            {/* В ГОСТЕВОМ пространстве кнопки нет. Способность
                                can_create приходит от должности (тренер, СВ и выше)
                                и отдела не знает, а гостя позвали ПРОЧИТАТЬ один
                                раздел: правил на запись у него там нет, и сервер
                                ответит «нет права создавать статьи в …». Кнопка,
                                которая всегда отказывает, — это и есть мёртвая
                                кнопка. */}
                            {capabilities.can_create && !activeSpace?.guest_only
                                && (tab === 'library'
                                    || (tab === 'catalog' && catalogMode === 'catalog')) && (
                                <button
                                    type="button"
                                    onClick={() => { setTab('library'); setCreateRequest({}); }}
                                    className={iosBtnPrimary}
                                >
                                    <Plus size={15} /> Новая статья
                                </button>
                            )}

                            {/* Импорт из базы знаний Яндекс Про — вторичной кнопкой
                                рядом: главное действие шапки одно, и это «Новая
                                статья». Гейт тот же, что у неё: импорт создаёт
                                статьи, и в гостевом пространстве отказал бы сервер.
                                Показываем и в половине «Перенос»: приехавшее оттуда
                                живёт в её очереди, и следующую страницу человек
                                переносит с того же экрана. */}
                            {capabilities.can_create && !activeSpace?.guest_only
                                && (tab === 'library'
                                    || (tab === 'catalog'
                                        && (catalogMode === 'catalog' || catalogMode === 'migration'))) && (
                                <button
                                    type="button"
                                    onClick={() => setYandexImport({})}
                                    className={iosBtnSecondary}
                                >
                                    <ArrowDownToLine size={15} /> Из Яндекс Про
                                </button>
                            )}
                        </div>
                    )}
                </header>

                {/* Свой срок человек видит РАНЬШЕ вкладок и независимо от них:
                    гость приходит по ссылке в одну статью, и вопрос «до какого
                    числа это у меня открыто» у него возникает там же, а не на
                    той вкладке, куда он, может быть, и не зайдёт. */}
                <WikiGuestBanner grants={guestGrants} />

                {!ready && loading && !trainersOnly && <TabsSkeleton />}

                {tabs.length > 1 && (
                    <div className="flex gap-1 overflow-x-auto rounded-2xl bg-slate-100 p-1">
                        {tabs.map(({ key, label, icon: Icon }) => (
                            <button
                                key={key}
                                type="button"
                                onClick={() => setTab(key)}
                                className={`flex shrink-0 items-center gap-1.5 rounded-xl px-3.5 py-2 text-[13px] font-medium transition ${
                                    tab === key
                                        ? 'bg-white text-slate-900 shadow-sm'
                                        : 'text-slate-500 hover:text-slate-700'
                                }`}
                            >
                                <Icon size={14} /> {label}
                            </button>
                        ))}
                    </div>
                )}

                {/* Нейтральная заглушка — когда ответа /ping ещё нет, а на экране
                    будет НЕ главная: вход по ссылке на вкладку, переход из
                    колокола или шарика, повтор запроса после отказа. Заготовку
                    главной (в её рост и её формы) рисует сама витрина; при
                    «Обновить» крутится значок кнопки — раньше заглушка вставала
                    на каждый запрос /ping и сдвигала содержимое на 140 px вниз
                    и обратно. */}
                {!ready && loading && (tab !== 'library' || leavingLibrary) && (
                    <div className={`${iosCard} h-[120px]`}>
                        <div className="sk-shimmer h-full w-full rounded-2xl" />
                    </div>
                )}

                {!loading && error && (
                    <div className={`${iosCard} flex items-start gap-3 p-4`}>
                        <AlertCircle size={18} className="mt-0.5 shrink-0 text-rose-500" />
                        <div className="min-w-0">
                            <div className="text-[14px] font-semibold text-slate-900">Раздел недоступен</div>
                            <div className="mt-0.5 text-[13px] text-slate-500">{error}</div>
                            <button type="button" onClick={loadPing} className={`${iosBtnSecondary} mt-3`}>
                                Попробовать снова
                            </button>
                        </div>
                    </div>
                )}

                {/* Без оглядки на loading: при «Обновить» ответ уже на экране, и
                    убирать его на время запроса значило бы мигнуть пустой
                    вкладкой — заглушки на это время больше нет. */}
                {!error && state && tab === 'overview' && (
                    <>
                        {!state.schema_ready && (
                            <div className={`${iosCard} flex items-start gap-3 p-4`}>
                                <Loader2 size={18} className="mt-0.5 shrink-0 animate-spin text-amber-500" />
                                <div>
                                    <div className="text-[14px] font-semibold text-slate-900">
                                        Раздел разворачивается
                                    </div>
                                    <div className="mt-0.5 text-[13px] text-slate-500">
                                        Таблицы ещё не созданы. Они появятся при ближайшем перезапуске сервера.
                                    </div>
                                </div>
                            </div>
                        )}

                        {state.schema_ready && counters && (
                            <section className="space-y-1.5">
                                <div className={iosGroupLabel}>Содержимое</div>
                                <div className={`${iosCard} grid grid-cols-1 divide-y divide-slate-100 sm:grid-cols-3 sm:divide-x sm:divide-y-0`}>
                                    <StatTile icon={Layers} value={counters.spaces} label="Пространств" />
                                    <StatTile icon={FolderTree} value={counters.sections} label="Разделов" />
                                    <StatTile
                                        icon={FileText}
                                        value={counters.articles_published}
                                        label={`Статей${counters.articles_total !== counters.articles_published
                                            ? ` (всего ${counters.articles_total})` : ''}`}
                                    />
                                </div>
                            </section>
                        )}

                        {state.schema_ready && counters?.articles_total === 0 && (
                            <div className={`${iosCard} flex flex-col items-center justify-center gap-2 px-6 py-14 text-center`}>
                                <div className="grid h-12 w-12 place-items-center rounded-2xl bg-slate-100 text-slate-400">
                                    <BookOpen size={22} />
                                </div>
                                <div className="text-[15px] font-semibold text-slate-900">Статей пока нет</div>
                                <p className="max-w-sm text-[13px] leading-relaxed text-slate-500">
                                    {canManageStructure
                                        ? 'Создайте пространство и раздел на вкладке «Структура» — статьи появятся на следующем этапе.'
                                        : 'Наполнение раздела ещё идёт.'}
                                </p>
                            </div>
                        )}

                        <section className="space-y-1.5">
                            <div className={iosGroupLabel}>Ваш доступ</div>
                            <div className={`${iosCard} divide-y divide-slate-100`}>
                                <div className="flex flex-wrap items-center justify-between gap-2 px-4 py-3.5">
                                    <div className="flex items-center gap-2.5 text-[13.5px] text-slate-600">
                                        <ShieldCheck size={16} className="text-slate-400" /> Режим выдачи
                                    </div>
                                    <IosBadge tone={state.access_mode === 'manual' ? 'amber' : 'slate'}>
                                        {ACCESS_MODE_LABELS[state.access_mode] || state.access_mode}
                                    </IosBadge>
                                </div>

                                <div className="px-4 py-3.5">
                                    <div className="mb-2 flex items-center gap-2.5 text-[13.5px] text-slate-600">
                                        <KeyRound size={16} className="text-slate-400" /> Что вы можете
                                    </div>
                                    <div className="flex flex-wrap gap-1.5">
                                        {granted.length === 0 && (
                                            <span className="text-[13px] text-slate-400">Прав пока нет</span>
                                        )}
                                        {granted.map((key) => (
                                            <IosBadge
                                                key={key}
                                                tone={key === 'can_delete' || key === 'can_manage_access' ? 'amber' : 'blue'}
                                            >
                                                {CAPABILITY_LABELS[key]}
                                            </IosBadge>
                                        ))}
                                    </div>
                                    {state.wiki_roles?.length > 0 && (
                                        <div className="mt-2 text-[12px] text-slate-500">
                                            Роли в вики: {state.wiki_roles.join(', ')}
                                        </div>
                                    )}
                                </div>

                                <div className="px-4 py-3.5">
                                    <div className="mb-2 flex items-center gap-2.5 text-[13.5px] text-slate-600">
                                        <Users size={16} className="text-slate-400" />
                                        Правила применяются к вам как к
                                    </div>
                                    <div className="flex flex-wrap gap-1.5">
                                        {(subjects.otp_role || []).map((role) => (
                                            <IosBadge key={`r-${role}`} tone="slate">роль: {role}</IosBadge>
                                        ))}
                                        {(subjects.department || []).map((id) => (
                                            <IosBadge key={`d-${id}`} tone="slate">отдел #{id}</IosBadge>
                                        ))}
                                        {(subjects.group || []).map((id) => (
                                            <IosBadge key={`g-${id}`} tone="slate">группа #{id}</IosBadge>
                                        ))}
                                        {(subjects.direction || []).map((id) => (
                                            <IosBadge key={`n-${id}`} tone="slate">направление #{id}</IosBadge>
                                        ))}
                                    </div>
                                    <p className="mt-2 text-[12px] leading-relaxed text-slate-500">
                                        Правило, выданное на роль ниже вашей, действует и на вас —
                                        руководитель видит всё, что видит подчинённый.
                                    </p>
                                </div>
                            </div>
                        </section>
                    </>
                )}

                {/* Стажёр — витрина тренажёров вместо статей: описание и запуск.
                    Рисуется сразу, не дожидаясь /ping, — тренажёры в коде, а
                    отказ /ping покажет карточка «Раздел недоступен» выше. */}
                {tab === 'library' && trainersOnly && !error && (
                    <WikiTrainerShelf base={base} headers={headers} />
                )}

                {tab === 'library' && !trainersOnly && (
                    <WikiLibrary
                        base={base}
                        headers={headers}
                        showToast={showToast}
                        structure={scopedStructure}
                        catalog={catalog}
                        features={features}
                        /* До ответа /ping — пространство, выбранное в прошлый раз
                           (или названное ссылкой): с ним витрина уходит за
                           данными одновременно с /ping, а не после него. Ответ
                           его подтвердит или назовёт другое. */
                        spaceId={activeSpace?.id || (ready ? null : spaceId) || null}
                        /* Права и пространство известны (ответ /ping): до этого
                           витрина стоит заготовкой — рисовать ей нечего. */
                        ready={ready}
                        /* С неё вот-вот уйдут (перезагрузка страницы на
                           «Статьях», переход из колокола или шарика): ни
                           показываться, ни ходить за своими данными перед
                           самым уходом ей незачем. */
                        leaving={leavingLibrary}
                        /* Отказ /ping показывает карточка выше: заготовка
                           «загружаем» под ней обещала бы то, чего не будет. */
                        unavailable={!ready && !loading}
                        /* Оглавление собирается из двух ответов — дерева и
                           списка статей. Пришёл один список — все статьи
                           встали бы в «Без раздела», а на дереве разъехались
                           бы по разделам: та же смена «одних разделов другими».
                           Только ПЕРВАЯ загрузка: при «Обновить» дерево уже
                           на экране, и гасить его незачем. */
                        structurePending={structureLoading && !structure}
                        /* То же у счётчиков редактора: плитки вставали над уже
                           показанными полками и сдвигали их вниз. */
                        catalogPending={isEditor && catalogLoading && !catalog}
                        // Учётка — ключ памяти входа (entryMemory.js).
                        userId={userId}
                        /* В гостевом пространстве человек — читатель, какая
                           бы должность у него ни была: правил на запись ему
                           там не выписывали, и «Режим редактора» в шапке
                           витрины обещал бы то, чего сервер не даст. */
                        canCreate={!!capabilities.can_create && !activeSpace?.guest_only}
                        canEdit={canEdit && !activeSpace?.guest_only}
                        createRequest={createRequest}
                        onCreateConsumed={() => setCreateRequest(null)}
                        editTarget={editTarget}
                        onEditTargetConsumed={() => setEditTarget(null)}
                        homeTick={homeTick}
                        onOpenParks={() => setTab('parks')}
                        /* Счётчики на главной — не подписи, а кнопки: число
                           ведёт туда, где лежит то, что оно посчитало. */
                        onOpenCatalog={(bucket) => {
                            setCatalogBucket(bucket);
                            setTab('catalog');
                        }}
                        /* Правка статьи меняет числа каталога: опубликовали
                           черновик — «Черновиков» обязано уменьшиться сразу, а
                           не при следующем заходе в раздел. */
                        reloadCatalog={loadCatalog}
                        initialSlug={initialArticleSlug}
                        onInitialSlugConsumed={onInitialArticleConsumed}
                        searchTarget={searchTarget}
                        onSearchTargetConsumed={() => setSearchTarget(null)}
                        /* Кнопка возврата в статье, открытой с другой вкладки,
                           обещает ту вкладку — значит и вернуть обязана туда. */
                        onReturnTo={returnFromArticle}
                        /* Поиск на витрине — тот же поиск, что в шапке, и выход
                           к помощнику у них обязан быть один и тот же. */
                        onAskAssistant={canAskAssistant ? askAssistant : null}
                        // И справочник — тот же: офисы и комиссии Яндекса.
                        onOpenOffice={canOpenOffices ? openDirectory : null}
                        onOpenCity={canOpenCities ? openDirectory : null}
                        /* Новостью — там, где вкладка «Новости» есть и человек
                           вправе публиковать; в гостевом пространстве он
                           читатель. */
                        onPublishAsNews={features.news && canPublishNews && !activeSpace?.guest_only
                            ? composeArticleNews : null}
                    />
                )}

                {/* Помощник грузится лениво: у него свой чат-каркас и композер,
                    а открывают вкладку далеко не всегда. Тот же приём, что у
                    редактора статей и классификатора. */}
                {bodyTab === 'assistant' && (
                    <Suspense fallback={(
                        <div className={`${iosCard} flex items-center justify-center gap-2 py-16 text-slate-400`}>
                            <Loader2 size={18} className="animate-spin" />
                            <span className="text-[13px]">Загружаем помощника…</span>
                        </div>
                    )}>
                        <WikiAssistant
                            base={base}
                            headers={headers}
                            showToast={showToast}
                            /* Помощник знает ровно ту вику, что открыта: у того,
                               кому выдано два пространства, ответ иначе собрался
                               бы из обоих вперемешку. */
                            spaceId={activeSpace?.id || null}
                            askRequest={assistantAsk}
                            onAskRequestConsumed={() => setAssistantAsk(null)}
                            openChatRequest={assistantChat}
                            onOpenChatRequestConsumed={() => setAssistantChat(null)}
                            onOpenArticle={(slug, highlight, source, chatId) => {
                                // Источник «Списки Байги» ведёт в свой раздел портала.
                                if (sourceDoor(source) === 'baiga') { onOpenBaiga?.(source); return; }
                                // «К помощнику» вернёт в этот разговор (assistantDoor).
                                const from = assistantDoor(chatId);
                                // Источник-справочник ведёт во вкладку, а не в статью.
                                if (!slug && source?.tab) { openDirectory(source, from); return; }
                                // «Классификатор авто» — на машине из ответа.
                                if (source?.tab === CLASSIFIER_TAB) {
                                    openClassifierSource(source, from);
                                    return;
                                }
                                setTab('library');
                                setSearchTarget({ slug, highlight, from });
                            }}
                        />
                    </Suspense>
                )}

                {bodyTab === 'questions' && (
                    <Suspense fallback={(
                        <div className={`${iosCard} flex items-center justify-center gap-2 py-16 text-slate-400`}>
                            <Loader2 size={18} className="animate-spin" />
                            <span className="text-[13px]">Загружаем вопросы…</span>
                        </div>
                    )}>
                        <WikiQuestions
                            base={base}
                            headers={headers}
                            showToast={showToast}
                            spaceId={activeSpace?.id || null}
                            spaces={spaces}
                            onSpaceChange={setSpaceId}
                            canComposeNews={features.news && canPublishNews}
                            onComposeNews={(request) => {
                                setNewsCompose(request);
                                setTab('news');
                            }}
                            focusRequest={questionFocus}
                            onFocusConsumed={() => setQuestionFocus(null)}
                            onOpenArticle={(slug) => {
                                setTab('library');
                                setSearchTarget({ slug, from: returnDoor('questions') });
                            }}
                        />
                    </Suspense>
                )}

                {bodyTab === 'catalog' && (
                    <div className="space-y-3">
                        {/* Оба переключателя в одной строке: половина вкладки
                            слева, корзина справа. Друг под другом два одинаковых
                            ряда пилюль читались как один механизм — разные места
                            в строке и делают их различимыми.
                            Переключатель половин прячем, когда выбирать не из
                            чего: сегмент-контрол с одной кнопкой — это подпись,
                            притворяющаяся управлением. */}
                        {(catalogModes.length > 1 || catalogMode === 'catalog') && (
                            <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
                                {catalogModes.length > 1 && (
                                    <ModeSwitch
                                        value={catalogMode}
                                        onChange={setCatalogMode}
                                        allowed={catalogModes}
                                    />
                                )}
                                {catalogMode === 'catalog' && (
                                    <BucketSwitch
                                        value={catalogBucket}
                                        onChange={setCatalogBucket}
                                        totals={catalog?.totals}
                                    />
                                )}
                            </div>
                        )}

                        {/* Половина появляется со сдвигом в ту сторону, откуда
                            пришла: правее в переключателе — значит въезжает
                            справа. Без направления переход читается как
                            перерисовка, а не как переход. Анимируем ТОЛЬКО въезд:
                            выезд старой половины схлопывал бы высоту и дёргал
                            прокрутку — структура много выше каталога.
                            Сторону считаем по порядку половин, а не по имени
                            одной из них: с появлением третьей («Тренажёры»)
                            проверка на 'structure' начала бы врать. */}
                        <motion.div
                            key={catalogMode}
                            initial={reduceMotion
                                ? { opacity: 0 }
                                : { opacity: 0, x: modeSlide }}
                            animate={{ opacity: 1, x: 0 }}
                            transition={reduceMotion
                                ? { duration: 0 }
                                : { duration: 0.22, ease: [0.16, 1, 0.3, 1] }}
                        >
                            {catalogMode === 'migration' ? (
                                <WikiMigration
                                    base={base}
                                    headers={headers}
                                    showToast={showToast}
                                    space={activeSpace}
                                    /* Статья открывается там же, где все
                                       статьи, — на главной: второго экрана
                                       статьи в разделе быть не должно. */
                                    onOpenArticle={(slug) => {
                                        setTab('library');
                                        setSearchTarget({
                                            slug, from: returnDoor('catalog', 'migration') });
                                    }}
                                    /* Решение меняет корзину статьи и остаток
                                       очереди — и то и другое живёт в каталоге. */
                                    onReviewed={loadCatalog}
                                />
                            ) : catalogMode === 'trainers' ? (
                                <WikiTrainers
                                    base={base}
                                    headers={headers}
                                    /* Статью со вставленным тренажёром открываем
                                       там же, где все статьи, — на главной. */
                                    onOpenArticle={(slug) => {
                                        setTab('library');
                                        setSearchTarget({
                                            slug, from: returnDoor('catalog', 'trainers') });
                                    }}
                                    showToast={showToast}
                                />
                            ) : catalogMode === 'guests' ? (
                                <WikiGuests
                                    base={base}
                                    headers={headers}
                                    space={activeSpace}
                                    showToast={showToast}
                                />
                            ) : catalogMode === 'catalog' ? (
                                <WikiCatalog
                                    base={base}
                                    headers={headers}
                                    showToast={showToast}
                                    catalog={catalog}
                                    space={activeSpace}
                                    loading={catalogLoading}
                                    bucket={catalogBucket}
                                    onBucketChange={setCatalogBucket}
                                    /* Место в каталоге живёт здесь: уход в
                                       статью размонтирует вкладку. */
                                    selectedId={catalogSection}
                                    onSelectedIdChange={setCatalogSection}
                                    openSections={catalogOpenSections}
                                    onOpenSectionsChange={setCatalogOpenSections}
                                    page={catalogPage}
                                    onPageChange={setCatalogPage}
                                    /* Статья открывается на главной — там живут
                                       читалка, редактор и оглавление. Второго
                                       экрана статьи в каталоге быть не должно. */
                                    onOpenArticle={(slug) => {
                                        setTab('library');
                                        setSearchTarget({
                                            slug, from: returnDoor('catalog', 'catalog'),
                                            /* Раздел, выбранный в дереве каталога, —
                                               путь в шапке статьи пойдёт через него
                                               (articlePlace.js). «Без раздела» и
                                               «все статьи» раздела не дают. */
                                            via: Number.isFinite(catalogSection) ? catalogSection : null,
                                        });
                                    }}
                                    /* Правка — туда же, где редактор: на
                                       витрину. Второго редактора в каталоге
                                       быть не должно ровно по той же причине,
                                       что и второго экрана статьи. */
                                    onEditArticle={(article) => {
                                        setTab('library');
                                        setEditTarget({ slug: article.slug });
                                    }}
                                    /* Смена статуса из списка меняет числа на
                                       переключателе корзин — они живут здесь. */
                                    reloadCatalog={loadCatalog}
                                    /* Дерево с ПРАВАМИ на разделы — для
                                       переноса статьи из строки списка. Тот же
                                       ответ, что у «Структуры» и у выпадашки
                                       раздела в редакторе: где человек вправе
                                       положить статью, знает только он. */
                                    structure={scopedStructure}
                                />
                            ) : (
                                <WikiStructure
                                    base={base}
                                    headers={headers}
                                    showToast={showToast}
                                    /* Пространство — граница справочников:
                                       «Отдел ветки», субъект правила и список
                                       людей обязаны быть сужены до него, иначе
                                       в «Таксопарках» предлагается «Тез КЦ». */
                                    spaceId={activeSpace?.id || null}
                                    structure={scopedStructure}
                                    /* Только первая загрузка: при «Обновить» и
                                       после каждой правки дерево уже на экране,
                                       и гасить его на время запроса значило
                                       сжать и вернуть весь экран. */
                                    loading={structureLoading && !structure}
                                    canManageAccess={canManageAccess}
                                    canManageStructure={canManageStructure}
                                    /* Правка структуры меняет и каталог: раздел
                                       переименовали или убрали в архив — дерево
                                       рядом обязано это показать сразу, а не при
                                       следующем заходе в раздел. */
                                    reload={() => { loadStructure(); loadPing(); loadCatalog(); }}
                                />
                            )}
                        </motion.div>
                    </div>
                )}

                {/* Справочники парков и офисов принадлежат пространству: адрес
                    и телефон офиса Таксопарков не должны доезжать до Тез. Поэтому
                    spaceId — не уточнение выборки, а сам доступ, и сервер без
                    него отвечает 400 (wiki/routes_structure.request_space). */}
                {bodyTab === 'news' && (
                    <Suspense fallback={(
                        <div className={`${iosCard} flex items-center justify-center gap-2 py-16 text-slate-400`}>
                            <Loader2 size={18} className="animate-spin" />
                            <span className="text-[13px]">Загружаем новости…</span>
                        </div>
                    )}>
                        <WikiNews
                            apiBaseUrl={apiBaseUrl}
                            headers={headers}
                            showToast={showToast}
                            compose={newsCompose}
                            onComposeFinished={finishNewsCompose}
                            /* Пространство — граница раздела и здесь
                               (решение владельца 18.09.2026): объявление
                               Таксопарков не встаёт в список Тез, а
                               справочник адресата не предлагает чужие
                               отделы. Само окно «Новость дня» стоит вне
                               вики, и его границу держит сервер. */
                            spaceId={activeSpace?.id || null}
                            /* Имя — только для подсказки «почему список
                               сужен»: «отделы пространства „Тез“» человек
                               читает как ответ, а «ваше пространство» — как
                               отговорку. */
                            spaceName={activeSpace?.name || ''}
                            /* «Сохранить в вики» после выпуска — тому, кто
                               вправе заводить статьи в этой вике; в гостевом
                               пространстве человек читатель. */
                            wikiBase={base}
                            canCreateArticles={!!capabilities.can_create && !activeSpace?.guest_only}
                            onNewsToArticle={newsToArticle}
                        />
                    </Suspense>
                )}

                {bodyTab === 'parks' && (
                    <WikiParks base={base} headers={headers} showToast={showToast}
                               spaceId={activeSpace?.id || null} />
                )}

                {bodyTab === 'offices' && (
                    <WikiOffices base={base} headers={headers} showToast={showToast}
                                 spaceId={activeSpace?.id || null}
                                 focusRequest={officeFocus}
                                 onFocusConsumed={consumeOfficeFocus} />
                )}

                {bodyTab === 'cities' && (
                    <Suspense fallback={(
                        <div className={`${iosCard} flex items-center justify-center gap-2 py-16 text-slate-400`}>
                            <Loader2 size={18} className="animate-spin" />
                            <span className="text-[13px]">Загружаем города…</span>
                        </div>
                    )}>
                        {/* key — пространство: у Таксопарков и Тез свои города,
                            и состояние вкладки (выбор, догруженные карточки)
                            одной вики не должно пережить переход в другую. */}
                        <WikiCities key={activeSpace?.id || 'default'}
                                    base={base} headers={headers} showToast={showToast}
                                    spaceId={activeSpace?.id || null}
                                    focusRequest={cityFocus}
                                    onFocusConsumed={consumeCityFocus} />
                    </Suspense>
                )}

                {bodyTab === 'analytics' && (
                    <WikiAnalytics
                        base={base}
                        headers={headers}
                        showToast={showToast}
                        /* Пространство сужает отчёт: в отличие от журнала, где
                           запись о чужой вике всё равно нужна, аналитика
                           отвечает на вопрос про КОНКРЕТНУЮ базу знаний. */
                        spaceId={activeSpace?.id || null}
                        /* Название — только ради имени файла выгрузки: две
                           «Аналитика вики.xlsx» в загрузках не различить. */
                        spaceName={activeSpace?.name || ''}
                        onOpenArticle={(slug) => {
                            setTab('library');
                            setSearchTarget({ slug, from: returnDoor('analytics') });
                        }}
                    />
                )}

                {bodyTab === 'audit' && (
                    <WikiAudit
                        base={base}
                        headers={headers}
                        showToast={showToast}
                        /* Дерево нужно журналу, чтобы называть пространства и
                           разделы словами: в записи лежат их идентификаторы.
                           Здесь — ПОЛНОЕ, а не суженное: у записи о разделе,
                           уехавшем в архив или в другую ветку, имя берётся
                           отсюда, и без него строка стала бы «раздел №7». */
                        structure={structure}
                        /* Журнал у каждого пространства свой (решение владельца
                           25.08.2026): у «Таксопарков» и «Теза» он был общим, и
                           каждый видел, кто что правил в чужой вике. */
                        spaceId={activeSpace?.id}
                        /* Имя — в шапку журнала: чей он, должно читаться сразу,
                           а не выводиться из того, какая вкладка была выбрана. */
                        spaceName={activeSpace?.name || ''}
                        onOpenArticle={(slug) => {
                            setTab('library');
                            setSearchTarget({ slug, from: returnDoor('audit') });
                        }}
                    />
                )}
            </div>

            {/* Конструктор пространства. Живёт на уровне раздела, а не вкладки:
                его открывают из шапки, и он обязан работать с любой вкладки —
                в том числе с той, которую сам сейчас выключит. */}
            <WikiSpaceModal
                open={!!spaceModal}
                space={spaceModal?.mode === 'edit' ? spaceModal.space : null}
                base={base}
                headers={headers}
                departments={departments}
                showToast={showToast}
                onClose={() => setSpaceModal(null)}
                onSaved={(id) => {
                    /* Новое пространство сразу становится текущим: его завели,
                       чтобы в нём работать, а не чтобы найти в списке. */
                    if (id) setSpaceId(id);
                    refresh();
                }}
            />

            {/* Импорт из базы знаний Яндекс Про. Тоже на уровне раздела, и по
                той же причине, что конструктор пространства: открывается из
                шапки и обязан работать с любой вкладки. */}
            <WikiYandexImport
                open={!!yandexImport}
                base={base}
                headers={headers}
                structure={scopedStructure}
                /* Пространство — не для выборки, а для ЖУРНАЛА: разбор
                   страницы пишется до того, как появится статья, и без
                   явного пространства такая запись видна в журнале обеих
                   вик (wiki/routes_structure.py: log_space). */
                spaceId={activeSpace?.id || null}
                showToast={showToast}
                onClose={() => setYandexImport(null)}
                onOpenArticle={(slug) => {
                    setYandexImport(null);
                    setTab('library');
                    setSearchTarget({ slug, from: returnDoor('catalog', 'migration') });
                }}
                /* После переноса ведём человека в очередь «Перенос»: статья
                   приехала черновиком, и решение по ней — там. */
                onDone={(body) => {
                    loadCatalog?.();
                    if (body?.created) {
                        setTab('catalog');
                        setCatalogMode('migration');
                    }
                }}
            />
        </div>
    );
}
