import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import axios from 'axios';
import { Bell, BookLock, Cake, CalendarCheck, CalendarClock, CalendarRange, Gift, GraduationCap, Headset, Image, Inbox, ClipboardList, CalendarDays, ChevronRight, KeyRound, LifeBuoy, ListChecks, Loader2, Mail, MessageCircleQuestion, MessageSquareWarning, Receipt, ShieldAlert, ShieldCheck, Trophy, UserPlus, Users, X } from 'lucide-react';
import { APPLE_FONT, IosToggle } from '../ui/ios';
import { createCoalescedReload } from './coalescedReload.js';
import { bellResumeHeaders, parseBellFrame } from './bellStream.js';
import { MOBILE_SHELL_QUERY } from '../../utils/mobileShell.js';
import { holdPageScroll } from '../../utils/pageScrollLock';
import useScreenBackGesture from '../common/useScreenBackGesture';
import {
    buildDesktopNotice,
    desktopPermission as browserPermission,
    desktopSupported,
    readDesktopPref,
    requestDesktopPermission,
    shouldNotifyDesktop,
    showDesktopNotice,
    writeDesktopPref,
} from './desktopNotifications.js';

/* Колокол уведомлений.
 *
 * Один запрос вместо пяти. До него каждый вход в портал стоил отдельного
 * обращения за «Ивентами», «4 You», обучением, опросами и (с приходом вики)
 * обязательными ознакомлениями — пять соединений из пула, который делит с
 * ними SSE аукциона смен.
 *
 * Что колокол НЕ делает: он не гасит непрочитанное самим фактом открытия.
 * «Ивенты» и «4 You» снимаются водяным знаком при заходе в раздел, обучение —
 * прочтением, ознакомления и опросы — только действием. Иначе счётчик
 * обязательного документа обнулялся бы взглядом на колокол, то есть врал бы.
 * Явное «отметить прочитанным» есть, но это отдельное намерение пользователя.
 */

const SOURCE_META = {
    // «Коды 2FA» (#373): запрос кода ждёт главу маркетинга и сгорает через 10 минут.
    twofa: { label: 'Коды 2FA', icon: KeyRound, tint: 'text-indigo-600 bg-indigo-50' },
    wiki_ack: { label: 'Ознакомление', icon: BookLock, tint: 'text-amber-600 bg-amber-50' },
    tasks: { label: 'Задачи', icon: ListChecks, tint: 'text-blue-600 bg-blue-50' },
    // Заявки в IT (IC-4, ТЗ §9): новая заявка, срок SLA на исходе или просрочен, смена уровня,
    // обновления по авариям — notifications/sources.py::it_tickets.
    // Одно слово с неразрывным дефисом: подпись стоит в строке рядом с текстом и «Заявки в IT»
    // переносилась на две строки.
    it_tickets: { label: 'IT‑заявки', icon: LifeBuoy, tint: 'text-rose-600 bg-rose-50' },
    // Доски «Задач» (01.12.2026): заявка сотрудника на участие ждёт руководителя доски,
    // решение по ней — самого сотрудника.
    // Метка короткая: в строке колокола она стоит рядом с текстом и длинная переносилась.
    task_board_requests: { label: 'Доски', icon: UserPlus, tint: 'text-blue-600 bg-blue-50' },
    task_board_access: { label: 'Доски', icon: Users, tint: 'text-blue-600 bg-blue-50' },
    payments: { label: 'Оплата счетов', icon: Receipt, tint: 'text-emerald-700 bg-emerald-50' },
    // «Почта» (#417, ТЗ п. 8): новая входящая, «сверьте», итог сверки, «передайте курьеру», сроки, эскалация.
    mail: { label: 'Почта', icon: Mail, tint: 'text-sky-700 bg-sky-50' },
    // «Воронка найма» (#404): новый и повторный отклик, дата контакта, возврат в пул, выход на линию, мотивация.
    hiring: { label: 'Воронка найма', icon: UserPlus, tint: 'text-blue-700 bg-blue-50' },
    wiki_questions: { label: 'Вопросы операторов', icon: MessageCircleQuestion, tint: 'text-cyan-600 bg-cyan-50' },
    checkpoints: { label: 'Контроль', icon: ShieldCheck, tint: 'text-orange-600 bg-orange-50' },
    shift_requests: { label: 'Запросы по сменам', icon: CalendarClock, tint: 'text-teal-600 bg-teal-50' },
    // Заявки на отпуск, Б/С и больничный (#358, #346): СВ и главе — их шаг, оператору — предложенные даты и решение.
    leave_requests: { label: 'Отпуск, Б/С, больничный', icon: CalendarRange, tint: 'text-sky-600 bg-sky-50' },
    crm: { label: 'Обращения', icon: Headset, tint: 'text-emerald-600 bg-emerald-50' },
    // «Карточка клиента» (#335): пришёл ответ на запрос оператора в другой отдел.
    client_cards: { label: 'Запросы в отделы', icon: Inbox, tint: 'text-teal-700 bg-teal-50' },
    complaints: { label: 'Жалобы', icon: MessageSquareWarning, tint: 'text-red-600 bg-red-50' },
    training_plans: { label: 'Тренинги', icon: CalendarCheck, tint: 'text-lime-700 bg-lime-50' },
    discipline: { label: 'Дисциплина', icon: ShieldAlert, tint: 'text-rose-700 bg-rose-50' },
    // «Тайный Санта»: в день жеребьёвки — «пора выбрать подопечного», пока имя не вытянуто.
    secret_santa: { label: 'Тайный Санта', icon: Gift, tint: 'text-red-600 bg-red-50' },
    lms: { label: 'Обучение', icon: GraduationCap, tint: 'text-indigo-600 bg-indigo-50' },
    surveys: { label: 'Опросы', icon: ClipboardList, tint: 'text-sky-600 bg-sky-50' },
    events: { label: 'Ивенты', icon: CalendarDays, tint: 'text-rose-600 bg-rose-50' },
    // «Доска почёта» (#318): вышли итоги месяца — строка открывает доску этого месяца.
    honor_board: { label: 'Доска почёта', icon: Trophy, tint: 'text-amber-600 bg-amber-50' },
    four_you: { label: '4 You', icon: Image, tint: 'text-violet-600 bg-violet-50' },
    birthdays: { label: 'Дни рождения', icon: Cake, tint: 'text-pink-600 bg-pink-50' },
};

// Источники, которые вообще можно погасить кнопкой. Ознакомления и опросы
// снимаются действием — см. notifications/sources.py::mark_seen.
// «Дни рождения» гасятся на календарный день: назавтра список другой, и
// вчерашняя отметка его не прячет.
// «Доступ к доскам» — решения по своим заявкам на доски «Задач», к сведению; сами
// заявки у руководителя доски («Заявки на доски») снимаются решением.
// «Заявки в IT» — к сведению: устаревшее (заявку взяли, срок выполнен) гаснет само.
const CLEARABLE = ['events', 'honor_board', 'four_you', 'lms', 'birthdays', 'task_board_access', 'it_tickets'];

/* Отпечаток состава сводки по источникам: {source: 'id:at,id:at'}.
   Раздел сравнивает свой отпечаток с предыдущим и перечитывает данные только
   при изменении. Порядок элементов сохраняем как пришёл — он уже осмысленный
   (важное сверху), а сортировка ради «стабильности» стёрла бы тот факт, что
   наверх поднялось новое. */
const sourceDigest = (items) => {
    const digest = {};
    for (const item of items) {
        if (!item?.source) continue;
        const mark = `${item.id}:${item.at || ''}`;
        digest[item.source] = digest[item.source] ? `${digest[item.source]},${mark}` : mark;
    }
    return digest;
};

// Последняя страховка при возврате фокуса. Обычные изменения будит SSE, а
// переходы по времени и редкие потери канала сверяет сам поток раз в минуту.
const REFRESH_GAP_MS = 5 * 60 * 1000;

/* Порция элементов на источник. Совпадает с ITEMS_PER_SOURCE в
   notifications/sources.py, потолок — с MAX_ITEMS_PER_SOURCE: расхождение
   ничего не сломает, но клиент просил бы порции, которых сервер уже не отдаёт. */
const PAGE_SIZE = 5;
const MAX_PAGE_SIZE = 50;

// Сколько висит всплывающая карточка нового уведомления: хватает прочитать
// заголовок с деталями и нажать, но она не заслоняет меню надолго.
const TOAST_VISIBLE_MS = 7000;
// Зазор между колоколом и карточкой — тот же ml-2, что у панели списка.
const TOAST_GAP_PX = 8;
// За сколько отпущенная карточка догоняет колокол — как его переезд в styles.css.
const TOAST_GLIDE_MS = 300;
const SSE_STALL_MS = 90 * 1000;

const fmtWhen = (iso) => {
    if (!iso) return '';
    const date = new Date(iso);
    if (Number.isNaN(date.getTime())) return '';
    const days = Math.round((Date.now() - date.getTime()) / 86400000);
    if (days === 0) return 'сегодня';
    if (days === 1) return 'вчера';
    if (days > 1 && days < 7) return `${days} дн. назад`;
    return date.toLocaleDateString('ru-RU', { day: '2-digit', month: '2-digit' });
};

/* getHeaders — функция, а не готовый объект: токен доступа обновляется в фоне,
   и объект, собранный один раз, ушёл бы в запрос протухшим. Заодно не даёт
   новой ссылке на каждый рендер сбрасывать зависимости useCallback. */
/* onDigest — отпечаток состава сводки по источникам: {crm: 'id:at,id:at'}.
   Нужен разделам, которые хотят обновляться «по событию», но НЕ на каждый тычок.
   Тычок бывает широковещательным (новый пост «Ивентов» будит всех), и раздел,
   реагирующий на сам факт перечитки, дёргал бы сервер у всех открытых вкладок
   без всякой причины. Отпечаток меняется только когда изменилось то, что
   касается этого пользователя, и достаётся бесплатно — из уже полученной сводки. */
/* onStreamPoke — «сервер сказал, что где-то что-то изменилось». В отличие от
   onDigest это СЫРОЙ тычок канала, до всякой фильтрации по составу сводки, и
   нужен он тем, кого в сводке нет вовсе.
   Первый такой потребитель — окно «Новость дня»: новость не строка в колоколе,
   а модальное окно поверх портала, и узнать о ней иначе можно было бы только
   вторым SSE-каналом. Второго канала здесь быть не должно: каждый поток
   занимает нить waitress (их ~96), лимит BELL_STREAM_LIMIT = 50 на весь портал,
   и дубль каналов срезал бы ёмкость реалтайма вдвое. */
export default function NotificationsBell({ apiBaseUrl, user, getHeaders, onNavigate,
                                            onCounts, onDigest, readSource,
                                            onStreamPoke }) {
    const [open, setOpen] = useState(false);
    /* Колбэк тычка держим в ref: он приходит из App заново на каждом её
       рендере, а список зависимостей эффекта канала — это список причин
       ПЕРЕПОДКЛЮЧИТЬСЯ. Новая функция там рвала бы живой SSE-поток и заново
       занимала слот на каждый чужой рендер. */
    const streamPokeRef = useRef(onStreamPoke);
    useEffect(() => { streamPokeRef.current = onStreamPoke; }, [onStreamPoke]);
    // Закрытие в два шага, как у дропдауна «Аккаунта»: сначала обратная
    // анимация, через 200мс — размонтирование панели.
    const [closing, setClosing] = useState(false);
    const [loading, setLoading] = useState(false);
    const [counts, setCounts] = useState({ total: 0 });
    const [items, setItems] = useState([]);

    /* Есть ли за показанным ещё элементы. Счётчик считает ВСЁ, а сервер отдаёт
       не больше PAGE_SIZE на источник, поэтому без догрузки бейдж «6» висел бы
       над пятью карточками. */
    const [hasMore, setHasMore] = useState(false);
    /* Телефон: сам колокол здесь живёт порталом в углу экрана, а сайдбар уехал
       за край — карточке внутри него взяться неоткуда, она тоже уходит порталом.
       Запрос ОБЩИЙ с оболочкой (src/utils/mobileShell.js): свой, по одной лишь
       ширине, оставил бы телефон боком (844×390) без карточки вовсе — она
       рисовалась бы в закрытой шторке. */
    const [isNarrow, setIsNarrow] = useState(
        () => typeof window !== 'undefined'
            && typeof window.matchMedia === 'function'
            && window.matchMedia(MOBILE_SHELL_QUERY).matches,
    );
    /* Под открытым листом уведомлений страница стоит намертво — как под листом
       в мобильном приложении. Без замка палец, попавший мимо списка, увозил
       раздел ПОД листом, и, закрыв его, человек оказывался в другом месте.
       Замок со счётчиком: лист колокола открывается и поверх шторки разделов,
       и снятый по одному закрытию он отпустил бы страницу под обоими. */
    useEffect(() => holdPageScroll(isNarrow && (open || closing)), [isNarrow, open, closing]);
    /* Пришло новое: колокол звенит, из сайдбара выезжает карточка с ним.
       ringNonce перезапускает анимацию: одинаковый key React бы переиспользовал,
       и второе уведомление подряд прошло бы беззвучно. */
    const [ringNonce, setRingNonce] = useState(0);
    const [toast, setToast] = useState(null);   // { item, extra } | null
    const [toastClosing, setToastClosing] = useState(false);
    /* Дубль на рабочий стол. Состояний два, и они не заменяют друг друга:
       разрешение выдаёт браузер (и отозвать его могут мимо нас, прямо в
       настройках сайта), а выключатель — наш, чтобы замолчать можно было, не
       отзывая разрешение: отозванное второй раз спросить уже не дадут. */
    const [desktopPerm, setDesktopPerm] = useState('default');
    const [desktopOn, setDesktopOn] = useState(false);

    const rootRef = useRef(null);
    const buttonRef = useRef(null);
    const toastRef = useRef(null);
    const panelRef = useRef(null);
    const scrollRef = useRef(null);
    const sentinelRef = useRef(null);
    const closeTimerRef = useRef(null);
    const nextChangeTimerRef = useRef(null);
    /* Что мы уже показывали. null — сводку ещё ни разу не получали: на первом
       ответе только запоминаем состав, иначе вход в портал сам по себе звенел
       бы всем, что накопилось за ночь. */
    const knownKeysRef = useRef(null);
    const totalRef = useRef(0);
    const toastTimerRef = useRef(null);
    const toastCloseTimerRef = useRef(null);
    const announceRef = useRef(null);
    /* Через ref, а не через зависимости: и разрешение, и выключатель меняются
       кликом в панели, а announce стоит за SSE-каналом — пересборка рвала бы
       живой поток и заново занимала слот из BELL_STREAM_LIMIT. */
    const desktopRef = useRef({ enabled: false, permission: 'default' });
    desktopRef.current = { enabled: desktopOn, permission: desktopPerm };
    const onNavigateRef = useRef(onNavigate);
    onNavigateRef.current = onNavigate;
    const openRef = useRef(false);
    openRef.current = open && !closing;
    const fetchedAtRef = useRef(0);
    const aliveRef = useRef(true);
    const userIdRef = useRef(user?.id);
    userIdRef.current = user?.id;
    /* Размер порции живёт в ref, а не в состоянии: он входит в запрос, но не
       должен пересоздавать load — тот стоит в зависимостях SSE-эффекта, и
       каждая догрузка рвала бы живой канал и занимала слот заново. */
    const pageSizeRef = useRef(PAGE_SIZE);
    const hasMoreRef = useRef(false);
    const loadingMoreRef = useRef(false);

    useEffect(() => {
        // React StrictMode в dev повторно запускает effects после их cleanup.
        aliveRef.current = true;
        return () => {
            aliveRef.current = false;
            if (closeTimerRef.current) clearTimeout(closeTimerRef.current);
            if (nextChangeTimerRef.current) clearTimeout(nextChangeTimerRef.current);
            if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
            if (toastCloseTimerRef.current) clearTimeout(toastCloseTimerRef.current);
        };
    }, []);

    const reloadSnapshot = useCallback(async () => {
        const requestedUserId = user?.id;
        if (!aliveRef.current || !requestedUserId) return;
        try {
            const response = await axios.get(`${apiBaseUrl}/api/notifications`, {
                headers: getHeaders(),
                params: { limit: pageSizeRef.current },
            });
            // При logout/login без размонтирования старый ответ не должен на
            // мгновение показать новому пользователю чужие уведомления.
            if (!aliveRef.current || userIdRef.current !== requestedUserId) return;
            const nextCounts = response?.data?.counts || { total: 0 };
            const nextItems = Array.isArray(response?.data?.items) ? response.data.items : [];
            announceRef.current?.(nextItems, nextCounts, Boolean(response?.data?.has_more));
            setCounts(nextCounts);
            setItems(nextItems);
            const more = Boolean(response?.data?.has_more);
            hasMoreRef.current = more;
            setHasMore(more);
            scheduleNextChangeRef.current?.(response?.data?.next_change_in);
            fetchedAtRef.current = Date.now();
            // Бейджи разделов в сайдбаре берут числа отсюда же: раньше «Ивенты»
            // и «4 You» ходили за ними своими запросами, считая ровно то же.
            onCounts?.(nextCounts);
            onDigest?.(sourceDigest(nextItems));
        } catch (e) {
            /* Сетевой сбой или 503 «сводку собрать не удалось». Ничего не
               трогаем: прежние числа честнее, чем нули, которых сервер не
               присылал. onCounts намеренно НЕ вызывается — иначе бейджи
               сайдбара погасли бы из-за недоступности базы. */
        }
    }, [apiBaseUrl, getHeaders, onCounts, onDigest, user?.id]);

    // Сам gate живёт весь срок компонента, а ref подставляет ему актуальные
    // URL, токен и пользователя без сброса single-flight на каждом рендере.
    const reloadSnapshotRef = useRef(reloadSnapshot);
    reloadSnapshotRef.current = reloadSnapshot;
    const coalescedLoadRef = useRef(null);
    if (!coalescedLoadRef.current) {
        coalescedLoadRef.current = createCoalescedReload(() => reloadSnapshotRef.current());
    }

    const load = useCallback(async () => {
        if (!user?.id) return;
        setLoading(true);
        try {
            await coalescedLoadRef.current();
        } finally {
            if (aliveRef.current) setLoading(false);
        }
    }, [user?.id]);

    /* Единственное, что меняется в сводке без чьего-либо действия, — переходы
       по часам: открылось окно теста, наступил дедлайн. Сервер вместе со
       сводкой сообщает, через сколько секунд это случится, и мы просыпаемся
       ровно к этому моменту. Именно это заменило сверку раз в минуту: холостых
       запросов не остаётся вовсе, а задержка вместо минуты — секунда. */
    const scheduleNextChange = useCallback((seconds) => {
        if (nextChangeTimerRef.current) {
            clearTimeout(nextChangeTimerRef.current);
            nextChangeTimerRef.current = null;
        }
        if (seconds === null || seconds === undefined) return;
        const untilChange = Number(seconds);
        if (!Number.isFinite(untilChange) || untilChange < 0) return;
        /* +1 секунда: просыпаемся ПОСЛЕ перехода. Проснувшись «за миг до», мы
           получили бы ту же сводку и тот же интервал — и так по кругу, то есть
           ровно тот опрос, от которого уходим.
           Потолок в сутки: setTimeout переполняется на 24,8 днях и срабатывает
           мгновенно — это дало бы тот же бесконечный цикл. Более далёкий переход
           подхватится при любой следующей перечитке. */
        const delay = untilChange * 1000 + 1000;
        if (delay > 24 * 60 * 60 * 1000) return;
        nextChangeTimerRef.current = setTimeout(() => {
            nextChangeTimerRef.current = null;
            if (!aliveRef.current || document.visibilityState === 'hidden') return;
            load();
        }, delay);
    }, [load]);
    const scheduleNextChangeRef = useRef(scheduleNextChange);
    scheduleNextChangeRef.current = scheduleNextChange;

    /* Докрутили до низа — берём следующую порцию. Не догрузка «хвоста», а
       перезапрос всей сводки с бо́льшим лимитом: она собирается одним запросом,
       а склейка страниц на клиенте разъезжалась бы с тычками, которые в любой
       момент могут переписать список целиком. */
    const loadMore = useCallback(async () => {
        if (loadingMoreRef.current || !hasMoreRef.current) return;
        if (pageSizeRef.current >= MAX_PAGE_SIZE) return;
        loadingMoreRef.current = true;
        pageSizeRef.current = Math.min(MAX_PAGE_SIZE, pageSizeRef.current + PAGE_SIZE);
        try {
            await load();
        } finally {
            loadingMoreRef.current = false;
        }
    }, [load]);

    /* Наблюдатель, а не обработчик прокрутки: шести элементам прокручиваться
       негде — пять помещаются целиком, и события scroll не случилось бы вовсе,
       а шестой остался бы недостижим. Наблюдатель же срабатывает и на «низ
       списка просто виден», поэтому недостающее подтягивается сразу.
       Пересоздаётся на каждую порцию: observe() сразу сообщает текущее
       пересечение, и цепочка продолжается, пока список не заполнит панель. */
    useEffect(() => {
        if (!open || closing || !hasMore) return undefined;
        const root = scrollRef.current;
        const target = sentinelRef.current;
        if (!root || !target || typeof IntersectionObserver === 'undefined') return undefined;
        const observer = new IntersectionObserver((entries) => {
            if (entries.some((entry) => entry.isIntersecting)) loadMore();
        }, { root, rootMargin: '120px' });
        observer.observe(target);
        return () => observer.disconnect();
    }, [open, closing, hasMore, items.length, loadMore]);

    useEffect(() => {
        /* Сменился пользователь — состав его сводки нам ещё неизвестен. Без
           сброса первый же ответ выглядел бы как пачка новых уведомлений и
           встретил бы человека звоном чужого непрочитанного. */
        knownKeysRef.current = null;
        totalRef.current = 0;
        if (!user?.id) {
            setCounts({ total: 0 });
            setItems([]);
            // Вышли из портала — гасим и отложенное пробуждение: перечитывать
            // после выхода нечего, а таймер пережил бы сам сеанс.
            if (nextChangeTimerRef.current) {
                clearTimeout(nextChangeTimerRef.current);
                nextChangeTimerRef.current = null;
            }
            return undefined;
        }
        load();
        const onWake = () => {
            if (document.visibilityState === 'hidden') return;
            if (Date.now() - fetchedAtRef.current < REFRESH_GAP_MS) return;
            load();
        };
        window.addEventListener('focus', onWake);
        document.addEventListener('visibilitychange', onWake);
        return () => {
            window.removeEventListener('focus', onWake);
            document.removeEventListener('visibilitychange', onWake);
        };
    }, [user?.id, load]);

    /* Мгновенные обновления: /api/notifications/stream отдаёт «тычок», когда
       на сервере появилось что-то для этого пользователя, и load() перечитывает
       сводку. EventSource не умеет наши заголовки авторизации — читаем fetch'ем,
       как SSE аукциона. Канал держит только видимая вкладка: скрытая рвёт
       соединение и отдаёт слот (их на сервере ровно BELL_STREAM_LIMIT — каждый
       поток занимает нить waitress). Любой отказ канала — молчаливый откат на
       прежнее обновление по фокусу, колокол без реалтайма остаётся полностью
       рабочим. */
    useEffect(() => {
        if (!user?.id) return undefined;
        let cancelled = false;
        let abortController = null;
        let retryTimer = null;
        let pokeTimer = null;
        let watchdogTimer = null;
        let attempt = 0;
        // Где оборвался поток: процесс сервера и курсор тычков. Вкладка,
        // вернувшаяся из фона, продолжает с этого места (bellStream.js).
        const resume = { epoch: null, seq: null };
        // Был ли среди тычков, ждущих джиттера, широковещательный: адресный,
        // пришедший первым, не должен съесть новость дня, пришедшую следом.
        let pokeBroadcast = false;
        // Канал сейчас читается. Нужен, чтобы возврат во вкладку не рвал поток,
        // переживший сворачивание, и не занимал слот заново.
        let live = false;

        /* Обычно скрытая вкладка отпускает слот: их всего BELL_STREAM_LIMIT на
           ~96 нитей waitress, и держать канал ради никем не видимой страницы
           расточительно. Но у включивших плашки на рабочем столе всё наоборот:
           свёрнутое окно — это ровно тот случай, ради которого их включали, а
           без канала сводка не перечитывается и сообщать не о чем. Поэтому
           пауза по скрытию — для всех, КРОМЕ них. Переполнение лимита не
           авария: сервер отдаёт 503, и клиент откатывается на обновление по
           фокусу, то есть на сегодняшнее поведение. */
        const wantsHiddenStream = () => {
            const { enabled, permission } = desktopRef.current;
            return enabled && permission === 'granted';
        };
        const streamPaused = () => document.visibilityState === 'hidden' && !wantsHiddenStream();

        const clearWatchdog = () => {
            if (!watchdogTimer) return;
            clearTimeout(watchdogTimer);
            watchdogTimer = null;
        };

        const scheduleRetry = (delayMs) => {
            if (cancelled || retryTimer) return;
            retryTimer = setTimeout(() => {
                retryTimer = null;
                connect();
            }, delayMs);
        };

        const connect = async () => {
            if (cancelled || streamPaused()) return;
            clearWatchdog();
            abortController?.abort();
            const controller = new AbortController();
            abortController = controller;
            let watchdogExpired = false;
            const armWatchdog = () => {
                clearWatchdog();
                watchdogTimer = setTimeout(() => {
                    watchdogTimer = null;
                    if (cancelled || streamPaused()
                        || abortController !== controller) return;
                    watchdogExpired = true;
                    controller.abort();
                }, SSE_STALL_MS);
            };
            // Heartbeat приходит раз в 25 секунд; 90 секунд тишины означают,
            // что proxy/соединение зависло и его нужно создать заново.
            armWatchdog();
            try {
                const response = await fetch(`${apiBaseUrl}/api/notifications/stream`, {
                    headers: { ...getHeaders(), Accept: 'text/event-stream', ...bellResumeHeaders(resume) },
                    signal: controller.signal,
                    credentials: 'include',
                });
                if (response.status === 503) {
                    // Слоты заняты (или канал выключен) — не мешаем, попробуем позже.
                    scheduleRetry(5 * 60 * 1000);
                    return;
                }
                if (response.status === 401) {
                    /* Токен протух посреди сессии. fetch идёт мимо axios-перехватчика,
                       поэтому обновляем сессию его руками: load() ходит axios'ом и
                       перехватчик освежит токен — следующая попытка возьмёт свежие
                       заголовки из getHeaders(). */
                    load();
                    throw new Error('bell stream auth expired');
                }
                if (!response.ok || !response.body) throw new Error('bell stream failed');
                live = true;
                const reader = response.body.getReader();
                const decoder = new TextDecoder('utf-8');
                let buffer = '';
                let connected = false;
                while (!cancelled) {
                    const { value, done } = await reader.read();
                    if (done) break;
                    armWatchdog();
                    buffer += decoder.decode(value, { stream: true });
                    const chunks = buffer.split('\n\n');
                    buffer = chunks.pop() || '';
                    let poked = false;
                    for (const frame of chunks.map(parseBellFrame)) {
                        if (frame.seq !== null) resume.seq = frame.seq;
                        if (frame.kind === 'reload') {
                            poked = true;
                            pokeBroadcast ||= frame.broadcast;
                        } else if (frame.kind === 'connected') {
                            resume.epoch = frame.epoch;
                            if (connected) continue;
                            connected = true;
                            attempt = 0;
                            /* Продолженный поток (вкладка вернулась из фона, а
                               сервер помнит место) — сводка и окно новости уже
                               верны: всё пропущенное придёт reload'ом. */
                            if (frame.resumed) continue;
                            /* Сервер фиксирует current_seq перед этим фреймом. Snapshot
                               после него закрывает окно между первой загрузкой и
                               подпиской; reload во время snapshot попадёт в очередь. */
                            load();
                            /* И тем, кого в сводке нет: пока канал лежал, новость
                               могли опубликовать, а окно у этой вкладки не всплыло.
                               Подписка закрывает то же окно, что и load() выше. */
                            streamPokeRef.current?.();
                        }
                    }
                    if (poked && !pokeTimer) {
                        /* Свёрнутое окно читает СРАЗУ, без джиттера. Chrome
                           прижимает таймеры фоновой вкладки до одного
                           срабатывания в минуту, и плашка приехала бы с
                           опозданием на минуту — при том что ради неё канал и
                           держали. fetch такому прижиму не подвержен. Размазывать
                           тут нечего: фоновых каналов мало, их держит лимит слотов. */
                        if (document.visibilityState === 'hidden') {
                            if (!cancelled) {
                                const news = pokeBroadcast;
                                pokeBroadcast = false;
                                load();
                                if (news) streamPokeRef.current?.();
                            }
                        } else {
                            // Джиттер размазывает перечитки после широковещательного
                            // тычка (новый пост «Ивентов» будит все вкладки разом), а
                            // таймер-гард склеивает всплеск тычков в одну перечитку.
                            pokeTimer = setTimeout(() => {
                                pokeTimer = null;
                                if (cancelled || streamPaused()) return;
                                const news = pokeBroadcast;
                                pokeBroadcast = false;
                                load();
                                // Тычок наружу — под тем же джиттером и тем же
                                // гардом: публикация новости широковещательна,
                                // и без размазывания все открытые вкладки
                                // компании пришли бы за ней в одну секунду.
                                // Адресный тычок (своя задача, опрос, отметка
                                // «прочитано») новости не касается.
                                if (news) streamPokeRef.current?.();
                            }, Math.random() * 2000);
                        }
                    }
                }
            } catch (e) {
                if (cancelled || streamPaused()) return;
                // visibility/unmount/new connect отменяют канал намеренно;
                // watchdog-abort, напротив, должен пройти к retry ниже.
                if (e?.name === 'AbortError' && !watchdogExpired) return;
            } finally {
                if (abortController === controller) {
                    live = false;
                    clearWatchdog();
                }
            }
            if (!cancelled && !streamPaused()) {
                attempt += 1;
                scheduleRetry(Math.min(60000, 2000 * (2 ** Math.min(attempt, 5))) + Math.random() * 1000);
            }
        };

        const onVisibility = () => {
            if (cancelled) return;
            if (retryTimer) {
                clearTimeout(retryTimer);
                retryTimer = null;
            }
            if (streamPaused()) {
                clearWatchdog();
                abortController?.abort();
                return;
            }
            /* Канал пережил сворачивание — переподключаться незачем: это лишний
               разрыв, заново занятый слот и потерянные тычки в промежутке. */
            if (live) return;
            /* Небольшая пауза перед переподключением. Освобождение слота на
               сервере отстаёт от разрыва (поток узнаёт о нём на ближайшей
               записи в сокет), поэтому щёлканье вкладками без паузы копило бы
               занятые слоты — при их исчерпании канал отдаёт 503 всем. */
            retryTimer = setTimeout(() => {
                retryTimer = null;
                connect();
            }, 400);
        };
        document.addEventListener('visibilitychange', onVisibility);
        connect();
        return () => {
            cancelled = true;
            if (retryTimer) clearTimeout(retryTimer);
            if (pokeTimer) clearTimeout(pokeTimer);
            clearWatchdog();
            abortController?.abort();
            document.removeEventListener('visibilitychange', onVisibility);
        };
    }, [user?.id, apiBaseUrl, getHeaders, load]);

    /* Раздел прочитан — гасим его здесь же, без запроса. Иначе колокол до
       конца сессии показывал бы «2 новых поста» в двух сантиметрах от уже
       погашенного бейджа: связь была односторонней. Сервер вернёт тот же ноль
       при следующем обновлении, раздел уже отправил свой seen. */
    useEffect(() => {
        const source = readSource?.source;
        if (!source) return;
        setCounts((prev) => {
            if (!prev || !(source in prev)) return prev;
            const wasCount = Math.max(0, Number(prev[source]) || 0);
            if (!wasCount) return prev;
            return {
                ...prev,
                [source]: 0,
                total: Math.max(0, (Number(prev.total) || 0) - wasCount),
            };
        });
        setItems((prev) => (prev.some((item) => item.source === source)
            ? prev.filter((item) => item.source !== source)
            : prev));
    }, [readSource?.source, readSource?.nonce]);

    const close = useCallback(() => {
        if (closeTimerRef.current) return;
        setClosing(true);
        // Панель закрыта — возвращаем порцию к исходной. Иначе фоновые перечитки
        // (их будит SSE) до конца сессии таскали бы полсотни элементов на
        // источник ради счётчика, который считается и без них.
        pageSizeRef.current = PAGE_SIZE;
        closeTimerRef.current = setTimeout(() => {
            closeTimerRef.current = null;
            setOpen(false);
            setClosing(false);
        }, 200);
    }, []);

    /* Лист уведомлений на телефоне — экран, и «назад» закрывает ЕГО. Без своей
       записи жест снимал верхнюю чужую — запись перехода между разделами, — и
       выходило худшее из двух: лист оставался открытым, а раздел под ним
       менялся. Признак тот же MOBILE_SHELL_QUERY, что у оболочки: на
       компьютере «назад» означает «предыдущая страница». */
    useScreenBackGesture(isNarrow && open, close);

    useEffect(() => {
        if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return undefined;
        const query = window.matchMedia(MOBILE_SHELL_QUERY);
        const sync = (event) => setIsNarrow(event.matches);
        setIsNarrow(query.matches);
        // addListener — для старых WebKit, где addEventListener у MediaQueryList нет.
        if (query.addEventListener) query.addEventListener('change', sync);
        else query.addListener(sync);
        return () => {
            if (query.removeEventListener) query.removeEventListener('change', sync);
            else query.removeListener(sync);
        };
    }, []);

    const closeToast = useCallback(() => {
        if (toastCloseTimerRef.current) return;
        if (toastTimerRef.current) {
            clearTimeout(toastTimerRef.current);
            toastTimerRef.current = null;
        }
        setToastClosing(true);
        toastCloseTimerRef.current = setTimeout(() => {
            toastCloseTimerRef.current = null;
            setToast(null);
            setToastClosing(false);
        }, 200);
    }, []);

    /* На компьютере карточка тоже живёт порталом в body, а к колоколу её
       прикладываем по координатам. Внутри сайдбара она была его потомком, и
       наведение на неё включало :hover свёрнутого сайдбара: тот начинал
       разворачиваться, а пауза на клик по едущему колоколу (otp-bell-arm
       снимает pointer-events со слота — и с карточки внутри него) делала её
       прозрачной для курсора. Сайдбар терял наведение и сворачивался, карточка
       снова ловила курсор — и так по кругу: карточка мигала под мышью.
       Место пересчитываем каждый кадр, пока карточка на экране: колокол
       переезжает между рельсом и шапкой CSS-переходом, и событий о каждом его
       шаге нет. Это семь секунд и один getBoundingClientRect на кадр.
       Пока курсор на карточке, она стоит на месте, даже если колокол уехал:
       курсор, ушедший из развёрнутого сайдбара к карточке, сворачивает его, и
       без этого карточка уезжала бы из-под мыши. Отпустили — догоняет колокол
       за те же 0,3 с, что и его переезд. */
    const toastVisible = Boolean(toast) && !open;
    useLayoutEffect(() => {
        if (!toastVisible || isNarrow) return undefined;
        const reduceMotion = typeof window.matchMedia === 'function'
            && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
        let frame = 0;
        let x = null;
        let y = null;
        let held = false;
        let glide = null; // { fromX, fromY, at } — догоняем колокол после наведения
        const place = (now) => {
            const card = toastRef.current;
            const anchor = rootRef.current;
            if (card && anchor) {
                if (x !== null && card.matches(':hover')) {
                    held = true;
                    glide = null;
                } else {
                    const rect = anchor.getBoundingClientRect();
                    const targetX = rect.right + TOAST_GAP_PX;
                    const targetY = rect.top;
                    if (held && !reduceMotion) glide = { fromX: x, fromY: y, at: now };
                    held = false;
                    if (glide) {
                        const progress = Math.min(1, (now - glide.at) / TOAST_GLIDE_MS);
                        const eased = 1 - (1 - progress) ** 3;
                        x = glide.fromX + (targetX - glide.fromX) * eased;
                        y = glide.fromY + (targetY - glide.fromY) * eased;
                        if (progress === 1) glide = null;
                    } else {
                        x = targetX;
                        y = targetY;
                    }
                    const left = `${x}px`;
                    const top = `${y}px`;
                    if (card.style.left !== left) card.style.left = left;
                    if (card.style.top !== top) card.style.top = top;
                }
            }
            frame = window.requestAnimationFrame(place);
        };
        place(performance.now());
        return () => {
            window.cancelAnimationFrame(frame);
            // Повернули телефон боком посреди показа — место там задаёт CSS
            // оболочки, и наши координаты его бы перебили.
            if (toastRef.current) {
                toastRef.current.style.left = '';
                toastRef.current.style.top = '';
            }
        };
    }, [toastVisible, isNarrow]);

    /* Читаем при входе и при смене пользователя: за одним компьютером сидят
       посменно, и чужая галочка не должна доставаться следующему. */
    useEffect(() => {
        if (typeof window === 'undefined') return;
        setDesktopPerm(browserPermission(window));
        setDesktopOn(readDesktopPref(user?.id, window.localStorage));
    }, [user?.id]);

    const desktopIcon = `${import.meta.env.BASE_URL}favicon.ico`;

    /* Системная плашка тем же составом, что и карточка в сайдбаре: всё уже
       посчитано для неё, отдельного запроса это не стоит. */
    const notifyDesktop = useCallback((notice) => {
        if (typeof window === 'undefined') return;
        const { enabled, permission } = desktopRef.current;
        const allowed = shouldNotifyDesktop({
            enabled,
            permission,
            hidden: document.visibilityState === 'hidden',
            focused: document.hasFocus(),
            panelOpen: openRef.current,
        });
        if (!allowed) return;
        showDesktopNotice(
            buildDesktopNotice({ ...notice, sourceLabel: SOURCE_META[notice.item?.source]?.label }),
            {
                win: window,
                icon: desktopIcon,
                onActivate: () => {
                    const item = notice.item;
                    if (item) onNavigateRef.current?.(item.view, item.target);
                },
            },
        );
    }, [desktopIcon]);

    const notificationKey = (item) => `${item.source}:${item.id}:${item.title}`;

    /* Пришедшее может не оказаться в показанной порции: список отсортирован по
       важности, и свежая задача «поручена, работа не начата» стоит ЗА четырьмя
       просроченными, то есть за пределами первых пяти. Счётчик при этом растёт.
       Поэтому, когда роста не видно в выдаче, один раз спрашиваем расширенную
       выдачу — только чтобы понять, что именно пришло. */
    const probeBeyondPage = useCallback(async (known) => {
        try {
            const response = await axios.get(`${apiBaseUrl}/api/notifications`, {
                headers: getHeaders(),
                params: { limit: MAX_PAGE_SIZE },
            });
            const all = Array.isArray(response?.data?.items) ? response.data.items : [];
            const fresh = all.filter((item) => !known.has(notificationKey(item)));
            // Запоминаем и хвост: иначе те же элементы прозвенят снова при
            // следующем росте счётчика.
            all.forEach((item) => knownKeysRef.current?.add(notificationKey(item)));
            return fresh;
        } catch (e) {
            return [];
        }
    }, [apiBaseUrl, getHeaders]);

    /* Пришла новая сводка — решаем, есть ли повод звенеть.
       Три условия, и каждое закрывает свой ложный повод:
       известный состав — иначе вход в портал звенел бы всем, что накопилось;
       выросший счётчик — иначе догрузка следующей порции (там сплошь «новые»
       для нас элементы) выглядела бы как поток уведомлений;
       закрытая панель — при открытой человек и так смотрит на список. */
    const announce = useCallback(async (nextItems, nextCounts, hasMoreItems) => {
        const nextKeys = new Set(nextItems.map(notificationKey));
        const known = knownKeysRef.current;
        /* Пока часть уведомлений скрыта за порцией, память ДОПОЛНЯЕМ, а не
           перезаписываем: в ответе видны только первые пять на источник, и
           простая перезапись стирала бы выученный хвост на первой же перечитке
           — а они идут на каждый тычок и на каждый возврат во вкладку. Тогда
           следующее уведомление снова показывало бы в карточке давно лежащее.
           Когда скрытого нет, состав известен целиком — можно и заменить,
           заодно выбросив накопленное. */
        knownKeysRef.current = hasMoreItems && known
            ? new Set([...known, ...nextKeys])
            : nextKeys;

        const nextTotal = Math.max(0, Number(nextCounts?.total) || 0);
        const prevTotal = totalRef.current;
        totalRef.current = nextTotal;

        if (!known) {
            /* Первый ответ — только запоминаем состав. Порции мало: всё, что за
               её пределами, мы бы потом приняли за новое и показали в карточке
               давно лежащий хвост вместо только что поставленной задачи. */
            if (hasMoreItems) await probeBeyondPage(nextKeys);
            return;
        }
        if (nextTotal <= prevTotal || openRef.current) return;

        // Счётчик вырос — значит пришло. Звоним сразу, не дожидаясь, пока
        // выясним подробности: сигнал важнее деталей.
        setRingNonce((value) => value + 1);

        let fresh = nextItems.filter((item) => !known.has(notificationKey(item)));
        if (!fresh.length) fresh = await probeBeyondPage(known);
        if (!aliveRef.current || openRef.current) return;

        // Элементы отсортированы сервером — горящее сверху, поэтому первое
        // свежее и есть самое важное из пришедшего. Если найти не удалось
        // (например, «4 You» сворачивает все фото в одну строку), показываем
        // хотя бы сам факт: сколько прибавилось.
        if (toastCloseTimerRef.current) {
            clearTimeout(toastCloseTimerRef.current);
            toastCloseTimerRef.current = null;
        }
        setToastClosing(false);
        const notice = {
            item: fresh[0] || null,
            extra: Math.max(0, (fresh.length || (nextTotal - prevTotal)) - 1),
            added: nextTotal - prevTotal,
        };
        setToast(notice);
        // И на рабочий стол — но только если человек сейчас смотрит не сюда,
        // см. shouldNotifyDesktop.
        notifyDesktop(notice);
        if (toastTimerRef.current) clearTimeout(toastTimerRef.current);
        toastTimerRef.current = setTimeout(() => {
            toastTimerRef.current = null;
            closeToast();
        }, TOAST_VISIBLE_MS);
    }, [closeToast, probeBeyondPage, notifyDesktop]);
    announceRef.current = announce;

    const toggle = () => {
        if (closing) return;
        // Открыли список — всплывающая карточка больше не нужна, она о том же.
        if (toast) closeToast();
        if (open) {
            close();
            return;
        }
        setOpen(true);
        /* Перечитываем под сброшенную порцию. Закрытие вернуло её к пяти, а
           список на экране остался от догруженных (скажем, пятнадцати): без
           этого он схлопнулся бы прямо под курсором при первой же догрузке,
           а при совпадении длины — навсегда завис бы со спиннером внизу. */
        load();
    };

    useEffect(() => {
        if (!open) return undefined;
        const onOutside = (event) => {
            if (panelRef.current?.contains(event.target)) return;
            if (buttonRef.current?.contains(event.target)) return;
            close();
        };
        const onKey = (event) => { if (event.key === 'Escape') close(); };
        document.addEventListener('mousedown', onOutside);
        document.addEventListener('keydown', onKey);
        return () => {
            document.removeEventListener('mousedown', onOutside);
            document.removeEventListener('keydown', onKey);
        };
    }, [open, close]);

    const total = Math.max(0, Number(counts?.total) || 0);

    const clearable = useMemo(
        () => CLEARABLE.filter((source) => (Number(counts?.[source]) || 0) > 0),
        [counts],
    );

    const markSeen = async () => {
        if (!clearable.length) return;
        try {
            await axios.post(`${apiBaseUrl}/api/notifications/seen`, { sources: clearable }, { headers: getHeaders() });
        } catch (e) {
            // Не удалось — просто перечитаем, счётчик останется прежним.
        }
        load();
    };

    const pick = (item) => {
        close();
        onNavigate?.(item.view, item.target);
    };

    /* Спрашиваем разрешение ТОЛЬКО отсюда, по клику. Запрос на голом открытии
       страницы браузеры считают спамом: Chrome душит его беззвучно, Firefox
       прячет под перечёркнутый колокольчик в адресной строке. И цена ошибки
       несимметрична — отказ необратим, второй раз спросить не дадут, чинится
       только руками в настройках сайта. */
    const enableDesktop = async () => {
        const result = await requestDesktopPermission(window);
        setDesktopPerm(result);
        if (result !== 'granted') return;
        setDesktopOn(true);
        writeDesktopPref(user?.id, true, window.localStorage);
        /* Показываем образец в обход shouldNotifyDesktop: тот молчит, пока
           человек смотрит в портал, а здесь именно это и нужно — увидеть
           своими глазами, что разрешение сработало и как оно выглядит. */
        showDesktopNotice(
            {
                title: 'Уведомления включены',
                body: 'Так вы увидите новое, когда портал свёрнут или открыт в фоне',
                tag: 'otp-bell-hello',
            },
            { win: window, icon: desktopIcon },
        );
    };

    const toggleDesktop = (next) => {
        setDesktopOn(next);
        writeDesktopPref(user?.id, next, window.localStorage);
    };

    /* notifications-desktop-row — по классу строку прячет мобильная оболочка:
       переключатель про окно браузера на компьютере, а место в листе дорогое.
       Раньше её ловили как «последний div панели», но после появления строки
       «Отметить прочитанным» внизу листа последним стал не он. */
    const desktopRow = desktopPerm === 'unsupported' ? null : (
        <div className="notifications-desktop-row shrink-0 border-t border-slate-100 px-4 py-2.5">
            {desktopPerm === 'granted' ? (
                <div className="flex items-center justify-between gap-3">
                    <span className="text-[12.5px] text-slate-600">Показывать на рабочем столе</span>
                    <IosToggle checked={desktopOn} onChange={toggleDesktop} />
                </div>
            ) : desktopPerm === 'denied' ? (
                /* Отозвать отказ мы не можем — только объяснить, где он лежит.
                   Кнопка здесь была бы обманом: клик ничего бы не сделал. */
                <div className="text-[11.5px] leading-snug text-slate-400">
                    Уведомления на рабочем столе заблокированы. Включить можно в настройках
                    браузера для этого сайта.
                </div>
            ) : (
                <button
                    type="button"
                    onClick={enableDesktop}
                    className="flex w-full items-center justify-between gap-3 rounded-lg px-1 py-0.5 text-left transition hover:bg-slate-50"
                >
                    <span className="text-[12.5px] text-slate-600">Показывать на рабочем столе</span>
                    <span className="shrink-0 text-[12px] font-medium text-blue-600">Включить</span>
                </button>
            )}
        </div>
    );

    /* Панель — absolute-потомок пункта, как дропдаун «Аккаунта»: она приклеена
       к сайдбару и едет вместе с ним, когда тот сворачивается или
       разворачивается по наведению. Прежний портал в body с fixed-координатами
       зависал на старом месте при любой смене ширины сайдбара. На мобильном
       вправо выпадать некуда (сайдбар обрезает всё за своей шириной) — там
       панель раскрывается вниз, см. .notifications-dropdown в styles.css. */
    const panel = (open || closing) ? (
        <div
            ref={panelRef}
            role="dialog"
            aria-label="Уведомления"
            style={{ fontFamily: APPLE_FONT }}
            /* sidebar-holds-open — признак «в сайдбаре открыта панель»: пока
               он есть, свёрнутый рельс держится развёрнутым (см. правило :has
               в src/styles.css). Класс .notifications-dropdown остаётся: по
               нему панель находят мобильные стили. */
            className={`notifications-dropdown sidebar-holds-open absolute left-full top-0 z-40 ml-2 flex w-[360px] origin-top flex-col max-h-[70vh] overflow-hidden rounded-2xl border border-black/5 bg-white/95 shadow-[0_20px_60px_rgba(0,0,0,0.18)] backdrop-blur-xl ${open && !closing ? 'animate-dropdown' : 'animate-dropdown-reverse'}`}
        >
            <div className="notifications-head flex shrink-0 items-center justify-between gap-3 border-b border-slate-100 px-4 py-3">
                <div className="notifications-title text-[15px] font-semibold text-slate-900">Уведомления</div>
                <div className="notifications-head-actions flex items-center gap-1">
                    {/* «Отметить прочитанным» в шапке — только на компьютере. На
                        телефоне в шапке уже стоит «Готово», и две ссылки рядом с
                        заголовком не помещались в строку: длинная подпись
                        переносилась на второй ряд и рвала высоту шапки. Там она
                        уходит вниз листа отдельной строкой — как «Очистить» в
                        системном центре уведомлений. */}
                    {!isNarrow && clearable.length > 0 && (
                        <button
                            type="button"
                            onClick={markSeen}
                            className="rounded-full px-2.5 py-1 text-[12px] font-medium text-blue-600 transition hover:bg-blue-50"
                        >
                            Отметить прочитанным
                        </button>
                    )}
                    {/* «Готово» — только на телефоне: там панель занимает почти весь
                        экран, и закрыть её иначе можно лишь тапом мимо, о котором
                        никто не догадывается. На компьютере панель гасит клик вне её. */}
                    {isNarrow && (
                        <button
                            type="button"
                            onClick={close}
                            className="notifications-done rounded-full px-2.5 py-1 text-[13px] font-semibold text-blue-600"
                        >
                            Готово
                        </button>
                    )}
                </div>
            </div>

            {/* min-h-0 вместо вычитания высоты шапки: на узком пункте (мобильный,
                224px) «Отметить прочитанным» переносится на вторую строку, и
                панель с «max-h минус 52px» срезала бы низ списка. */}
            <div ref={scrollRef} className="notifications-scroll min-h-0 overflow-y-auto overscroll-contain">
                {loading && items.length === 0 && (
                    <div className="flex items-center justify-center gap-2 py-10 text-slate-400">
                        <Loader2 size={16} className="animate-spin" />
                        <span className="text-[13px]">Загружаем…</span>
                    </div>
                )}

                {!loading && items.length === 0 && (
                    <div className="flex flex-col items-center gap-2 px-6 py-12 text-center">
                        <div className="grid h-11 w-11 place-items-center rounded-2xl bg-slate-100 text-slate-400">
                            <Bell size={20} />
                        </div>
                        <div className="text-[14px] font-medium text-slate-900">Всё прочитано</div>
                        <p className="text-[12.5px] leading-relaxed text-slate-500">
                            Здесь появятся новые посты, документы под ознакомление и то, что ждёт вашего действия.
                        </p>
                    </div>
                )}

                {items.map((item) => {
                    const meta = SOURCE_META[item.source] || {};
                    const Icon = meta.icon || Bell;
                    return (
                        <button
                            key={`${item.source}:${item.id}`}
                            type="button"
                            onClick={() => pick(item)}
                            className="notifications-item flex w-full items-start gap-3 border-b border-slate-50 px-4 py-3 text-left transition last:border-b-0 hover:bg-slate-50"
                        >
                            <span className={`mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-xl ${meta.tint || 'bg-slate-100 text-slate-500'}`}>
                                <Icon size={15} />
                            </span>
                            {/* Две раскладки строки, и вторая — ТОЛЬКО ДЛЯ ТЕЛЕФОНА.
                                На компьютере панель осталась ровно такой, какой была:
                                правка мобильной оболочки не должна менять настольный
                                вид (прямое указание владельца 10.09.2026).

                                Что не так с настольной раскладкой на телефоне:
                                заголовок стоит в truncate и обрывается на середине
                                слова («Регламент общения с водител…»), а подпись
                                раздела идёт ЗАГЛАВНЫМИ вразрядку и на длинных
                                («ЗАПРОСЫ ПО СМЕНАМ») переносится сама, отжимая
                                подробность вправо рваной лесенкой. В листе шириной
                                во весь экран это первое, что бросается в глаза. */}
                            {isNarrow ? (
                                <span className="min-w-0 flex-1">
                                    <span className="flex items-start justify-between gap-2">
                                        <span className="notifications-item-title min-w-0 flex-1 line-clamp-2 text-[13.5px] font-medium leading-snug text-slate-900">{item.title}</span>
                                        <span className="notifications-item-when shrink-0 text-[11px] leading-snug text-slate-400">{fmtWhen(item.at)}</span>
                                    </span>
                                    <span className="notifications-item-meta mt-0.5 block line-clamp-2 text-[12px] leading-snug text-slate-500">
                                        <span className="notifications-item-source text-slate-400">{meta.label || item.source}</span>
                                        {item.body && (
                                            <span className={item.tone === 'warning' ? 'font-medium text-amber-600' : undefined}>
                                                {' · '}{item.body}
                                            </span>
                                        )}
                                    </span>
                                </span>
                            ) : (
                                <span className="min-w-0 flex-1">
                                    <span className="flex items-baseline justify-between gap-2">
                                        <span className="truncate text-[13.5px] font-medium text-slate-900">{item.title}</span>
                                        <span className="shrink-0 text-[11px] text-slate-400">{fmtWhen(item.at)}</span>
                                    </span>
                                    <span className="mt-0.5 flex items-center gap-1.5">
                                        <span className="text-[11px] font-medium uppercase tracking-wide text-slate-400">
                                            {meta.label || item.source}
                                        </span>
                                        {item.body && (
                                            <span className={`truncate text-[12px] ${item.tone === 'warning' ? 'font-medium text-amber-600' : 'text-slate-500'}`}>
                                                · {item.body}
                                            </span>
                                        )}
                                    </span>
                                </span>
                            )}
                        </button>
                    );
                })}

                {/* Метка низа списка: она же цель наблюдателя и индикатор
                    догрузки. Рендерится только когда есть что подгружать. */}
                {hasMore && items.length > 0 && (
                    <div
                        ref={sentinelRef}
                        className="flex items-center justify-center gap-2 py-3 text-slate-400"
                    >
                        <Loader2 size={14} className="animate-spin" />
                        <span className="text-[12px]">Загружаем ещё…</span>
                    </div>
                )}
            </div>

            {/* Строка «Отметить прочитанным» на телефоне — внизу листа, во всю
                ширину: так это делает системный центр уведомлений, и палец
                достаёт её без перехвата, в отличие от ссылки в шапке. */}
            {isNarrow && clearable.length > 0 && (
                <button
                    type="button"
                    onClick={markSeen}
                    className="notifications-clear-all shrink-0 border-t border-slate-100 px-4 py-3 text-center text-[15px] font-medium text-blue-600"
                >
                    Отметить прочитанным
                </button>
            )}

            {desktopRow}
        </div>
    ) : null;

    /* Затемнение под листом уведомлений — только на телефоне. Лист там занимает
       почти весь экран, и без подложки непонятно, что портал под ним жив и
       нажатие мимо закрывает список. Уходит порталом в body: внутри углового
       слота колокола оно накрыло бы сам колокол, а не экран. */
    const backdrop = isNarrow && (open || closing)
        ? createPortal(
            <div
                className={`notifications-backdrop${open && !closing ? ' is-open' : ''}`}
                onClick={close}
                aria-hidden="true"
            />,
            document.body,
        )
        : null;

    /* Карточка входящего уведомления — то же выпадение из сайдбара, что у
       списка, но с одним пришедшим и его деталями. Показывается только при
       закрытой панели: открытый список говорит ровно то же самое. */
    const toastItem = toast?.item;
    const toastMeta = toastItem ? (SOURCE_META[toastItem.source] || {}) : {};
    const ToastIcon = toastMeta.icon || Bell;
    /* На телефоне карточка раскрывается из-под колокола — тот висит в углу
       экрана, вне шторки с разделами, и место ей задаёт CSS оболочки. Состояние
       шторки роли не играет: колокол на месте и при открытой, и при закрытой.
       На компьютере она стоит сбоку от колокола по его координатам (эффект
       выше) и, как и на телефоне, живёт порталом в body — вне сайдбара. */
    const toastDetached = isNarrow;
    const toastCard = toast && !open ? (
        <div
            ref={toastRef}
            role="status"
            aria-live="polite"
            style={{ fontFamily: APPLE_FONT }}
            className={`${toastDetached
                ? 'notifications-toast-floating fixed z-[72] origin-top'
                : 'notifications-toast fixed z-50 w-[320px] origin-top'} overflow-hidden rounded-2xl border border-black/5 bg-white/95 text-slate-900 shadow-[0_20px_60px_rgba(0,0,0,0.18)] backdrop-blur-xl ${toastClosing ? 'animate-dropdown-reverse' : 'animate-dropdown'}`}
        >
            <div className="flex items-center justify-between gap-2 border-b border-slate-100 px-3 py-2">
                <span className="text-[11px] font-semibold uppercase tracking-wide text-slate-400">
                    {toast.extra > 0 ? `Новые уведомления · ещё ${toast.extra}` : 'Новое уведомление'}
                </span>
                <button
                    type="button"
                    onClick={closeToast}
                    aria-label="Скрыть"
                    className="grid h-6 w-6 shrink-0 place-items-center rounded-full text-slate-400 transition hover:bg-slate-100 hover:text-slate-600"
                >
                    <X size={13} />
                </button>
            </div>
            <button
                type="button"
                onClick={() => {
                    closeToast();
                    // Не знаем, что именно пришло, — открываем список: там оно
                    // есть, и человек сам увидит.
                    if (toastItem) onNavigate?.(toastItem.view, toastItem.target);
                    else setOpen(true);
                }}
                className="flex w-full items-start gap-3 px-4 py-3 text-left transition hover:bg-slate-50"
            >
                <span className={`mt-0.5 grid h-8 w-8 shrink-0 place-items-center rounded-xl ${toastMeta.tint || 'bg-slate-100 text-slate-500'}`}>
                    <ToastIcon size={15} />
                </span>
                <span className="min-w-0 flex-1">
                    <span className="flex items-baseline justify-between gap-2">
                        <span className="truncate text-[13.5px] font-medium text-slate-900">
                            {toastItem ? toastItem.title : `Новых уведомлений: ${toast.added}`}
                        </span>
                        {toastItem && (
                            <span className="shrink-0 text-[11px] text-slate-400">{fmtWhen(toastItem.at)}</span>
                        )}
                    </span>
                    <span className="mt-0.5 block text-[11px] font-medium uppercase tracking-wide text-slate-400">
                        {toastItem ? (toastMeta.label || toastItem.source) : 'Откройте список'}
                    </span>
                    {/* Детали показываем целиком: в списке на них места нет,
                        а здесь ради них всё и раскрывается. */}
                    {toastItem?.body && (
                        <span className={`mt-1 block text-[12px] leading-snug ${toastItem.tone === 'warning' ? 'font-medium text-amber-600' : 'text-slate-500'}`}>
                            {toastItem.body}
                        </span>
                    )}
                </span>
            </button>
        </div>
    ) : null;

    const toastNode = toastCard ? createPortal(toastCard, document.body) : null;

    /* Кнопка собрана по образцу остальных пунктов меню: подпись живёт в
       .sidebar-text и показывается самим CSS сайдбара — в том числе при
       наведении на свёрнутый сайдбар, чего проп collapsed дать не мог; бейдж
       в свёрнутом состоянии — общий .sidebar-surveys-collapsed-badge. */
    return (
        <div ref={rootRef} className="relative">
            <button
                ref={buttonRef}
                type="button"
                onClick={toggle}
                title={total > 0 ? `Уведомлений: ${total}` : 'Уведомления'}
                aria-label={total > 0 ? `Уведомлений: ${total}` : 'Уведомления'}
                aria-expanded={open && !closing}
                aria-haspopup="dialog"
                className={`group relative flex w-full items-center gap-3 rounded-lg px-4 py-3 text-left transition-all duration-200 hover:bg-blue-700 ${open && !closing ? 'bg-blue-700' : ''}`}
            >
                {/* key перезапускает качание: без него второе уведомление
                    подряд пришло бы беззвучно — элемент не пересоздался бы. */}
                <Bell
                    key={ringNonce}
                    size={18}
                    className={ringNonce > 0 ? 'bell-icon-ring animate-bell-ring' : undefined}
                />
                {total > 0 && (
                    <span className="sidebar-surveys-collapsed-badge inline-flex items-center justify-center min-w-[18px] h-[18px] px-1 rounded-full bg-rose-500 text-white text-[10px] font-semibold leading-none">
                        {total > 9 ? '9+' : total}
                    </span>
                )}
                <span className="sidebar-text inline-flex items-center gap-2">
                    <span>Уведомления</span>
                    {total > 0 && (
                        <span className="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-rose-500 px-1 text-[10px] font-semibold leading-none text-white">
                            {total > 99 ? '99+' : total}
                        </span>
                    )}
                </span>
                <ChevronRight size={14} className="sidebar-text ml-auto translate-x-2 opacity-0 transition-all duration-300 group-hover:translate-x-0 group-hover:opacity-100" />
            </button>
            {backdrop}
            {panel}
            {toastNode}
        </div>
    );
}
