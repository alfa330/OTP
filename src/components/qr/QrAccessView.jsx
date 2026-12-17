import React, { Suspense, lazy, useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import jsQR from 'jsqr';
import {
    AlertCircle, Camera, CameraOff, CheckCircle2, Flashlight, FlashlightOff,
    Keyboard, Loader2, MapPin, MessagesSquare, QrCode, Send, Settings, ShieldCheck, Smartphone, UserRound,
} from 'lucide-react';
import { APPLE_FONT, IosModal, iosBtnPrimary, iosBtnSecondary, iosCard, iosInput } from '../ui/ios';
import useIsMobileShell from '../common/useIsMobileShell';
import {
    CHAT_ACCESS_CODE_DIGITS, cleanAccessCode, formatCountdown, isChatAccessQr,
} from '../wazzup/workspaceStatus';
import { JSQR_SMOOTHING, boxToFrame, jsQrCanvasSize, jsQrPass } from './qrScanPasses';
import './qr-access.css';

/* «Зоны» — где действует доступ по QR (10.12.2026). Отдельный кусок сборки: открывает их один
   суперадмин из сотни сканирующих. */
const QrZonesView = lazy(() => import('./QrZonesView'));

/* Где действует доступ — строкой на экране подтверждения: «в зоне «Офис на Абая»». */
const zonesLine = (names) => (names.length === 1
    ? `Действует только в зоне «${names[0]}» — вне её доступ закроется.`
    : `Действует только в зонах ${names.map((name) => `«${name}»`).join(', ')} — вне их доступ закроется.`);

/**
 * Раздел «QR доступ» — сканер, открывающий сотруднику закрытые разделы.
 *
 * КАК ЭТО РАБОТАЕТ ТЕПЕРЬ (постановка владельца 10.09.2026: «как в
 * телеграмме»). Зашёл в раздел — камера уже ловит код; поймала — во весь
 * экран выезжает карточка с ИМЕНЕМ и фотографией того, кому открывается
 * доступ, и двумя кнопками: открыть или отмена. Всё.
 *
 * ЧТО БЫЛО ДО. Первым на экране стояло поле «Токен / строка из QR» на три
 * строки, сканер — вторым, и запускался он кнопкой. Подтверждали при этом не
 * человека, а строку: в окне подтверждения печаталась сама подпись токена, и
 * узнать по ней, кого пускаешь, было нельзя — имя приходило с сервера уже
 * ПОСЛЕ выдачи. Отсюда ручка предпросмотра (`/api/sensitive-access/qr/preview`)
 * и этот компонент.
 *
 * ПОЧЕМУ ОДИН КОМПОНЕНТ. Разметка раздела лежала в App.jsx ДВАЖДЫ — своя
 * копия у администраторов и своя у глав отделов с тренерами, — и отличались
 * копии одной фразой в подписи. Любая правка в одной из них молча оставляла
 * половину людей на старом экране.
 *
 * Ручной ввод кода остался, но ушёл вниз под кнопку: он нужен, когда камеры
 * нет вовсе (настольный браузер без веб-камеры) или в неё не дали доступ.
 *
 * ДВА ВИДА КОДА (08.10.2026). Обычный открывает «Обращения», «Вики» и оценки
 * одним нажатием. Код верификатора из «Чатов ОП» (знак OTPW:) открывает
 * обработку чатов. Администратор или глава отдела открывает доступ сканом,
 * а супервайзеру нужен временный код из Telegram главы отдела. Вид кода
 * сканер узнаёт по знаку и идёт в свою ручку
 * (/api/wazzup/workspace/*); экран при этом тот же — карточка с именем, только
 * у супервайзера под ней поле кода, у администратора — сразу экран успеха.
 * С 09.10.2026 экран «Чатов ОП» показывает ОБЫЧНЫЙ код, и он открывает чаты
 * тоже; ветка OTPW: осталась для кодов, показанных до этого.
 */

/* Как часто берём кадр. Родной BarcodeDetector разбирает его за единицы
   миллисекунд. jsQR (iPhone и всё, где детектора нет) с 15.12.2026 получает не
   полный кадр 1080p, а по очереди центр и весь кадр, уменьшенные в canvas
   (qrScanPasses.js). Каждый проход стоит 5–20 мс, поэтому тик частый:
   код ловится в первом же годном кадре. Раньше один разбор полного кадра с
   зерном съедал 0,7–0,9 с, и тики стояли в очереди за ним (frameBusyRef). */
const SCAN_INTERVAL_MS = 120;
const DETECTOR_INTERVAL_MS = 180;

/* Какой кадр просим у камеры.
 *
 * ЭТО И ЕСТЬ «СКАН С РАССТОЯНИЯ» (постановка владельца 11.09.2026). Без
 * ширины и высоты браузер отдаёт то, что считает нужным, — у Chrome это
 * 640×480. Код на чужом экране занимает в таком кадре десятки пикселей, и
 * разобрать его можно, только поднеся телефон почти вплотную. С 1920×1080
 * пикселей на тот же код втрое больше по стороне, и расстояние срабатывания
 * растёт во столько же. ideal, а не exact: камера, которая столько не умеет,
 * должна отдать ближайшее, а не отказать вовсе.
 *
 * focusMode лежит в advanced не случайно: это «по возможности». Обычным полем
 * его понимают не все, а в advanced незнакомое требование просто пропускают —
 * там, где непрерывной фокусировки нет, камера всё равно включится. */
const CAMERA_CONSTRAINTS = {
    facingMode: { ideal: 'environment' },
    width: { ideal: 1920 },
    height: { ideal: 1080 },
    advanced: [{ focusMode: 'continuous' }],
};

/* Сторона окна видоискателя: доля кадра и потолок в пикселях (потолок не даёт
   окну разрастись на планшете).

   ДОЛЯ СЧИТАЕТСЯ ОТ ОБЕИХ СТОРОН КАДРА, а не от одной ширины. На телефоне
   высота кадра больше не задана числом — её оставляет от экрана flex
   (qr-access.css), — и кадр бывает заметно ниже, чем 62 % своей ширины:
   телефон боком, выехавшая снизу форма ручного ввода. Квадрат, посчитанный по
   одной ширине, уходил бы в таком кадре углами за верхнюю и нижнюю грань, а
   кадр обрезает содержимое — от рамки осталась бы полоса без углов. */
const QR_FRAME_SHARE = 0.62;
const QR_FRAME_CAP = 240;

/* Сколько высоты кадра рамке НЕ отдаём. Под ней лежит подпись «Наведите на
   QR-код сотрудника» (18 px текста в 24 px от нижней грани), и рамка стоит по
   центру — значит столько же надо оставить сверху. Без этой полосы на низком
   кадре подпись ложилась ровно на нижнюю грань рамки. */
const QR_FRAME_HINT_ROOM = 92;

/* Сколько держится экран «Доступ открыт» перед возвратом к сканеру. Хватает,
   чтобы прочитать имя, и не заставляет жать кнопку ради следующего человека. */
const SUCCESS_HOLD_MS = 2400;

/* Сколько рамка держит пойманный код, прежде чем выедет карточка. Складывается
   из перелёта (0.26 с, qr-access.css) и короткой паузы на «мигнул зелёным»:
   без неё экран сменяется раньше, чем человек успевает увидеть, ЧТО поймалось,
   и в очереди из десяти человек не поймёшь, на чей код сработало. */
const LOCK_HOLD_MS = 380;

/* Поле вокруг кода, когда рамка на него садится, и наименьшая её сторона: код
   в дальнем углу кадра занимает десяток пикселей, и рамка по нему схлопнулась
   бы в точку. */
const LOCK_BOX_PAD = 1.3;
const LOCK_MIN_SIDE = 64;

const initialsOf = (name) => String(name || '')
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((part) => part.charAt(0).toUpperCase())
    .join('');

const clamp = (value, low, high) => Math.min(Math.max(value, low), high);

/* Прямоугольник кода в пикселях КАДРА, из чего бы его ни достали: у
   BarcodeDetector это boundingBox, у jsQR — четыре угла. */
const boxOfCorners = (points) => {
    const list = (points || []).filter((p) => Number.isFinite(p?.x) && Number.isFinite(p?.y));
    if (list.length < 3) return null;
    const xs = list.map((p) => p.x);
    const ys = list.map((p) => p.y);
    const x = Math.min(...xs);
    const y = Math.min(...ys);
    return { x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y };
};

const boxOfDetected = (hit) => {
    const rect = hit?.boundingBox;
    if (rect?.width && rect?.height) return { x: rect.x, y: rect.y, w: rect.width, h: rect.height };
    return boxOfCorners(hit?.cornerPoints);
};

const boxOfJsQr = (code) => {
    const spot = code?.location;
    if (!spot) return null;
    return boxOfCorners([spot.topLeftCorner, spot.topRightCorner,
        spot.bottomRightCorner, spot.bottomLeftCorner]);
};

/* Куда рамке лететь, чтобы сесть на найденный код.
 *
 * Ответ — в тех же величинах, в которых рамка стоит по умолчанию: сдвиг от
 * центра кадра и сторона в пикселях. Само МЕСТО рамки (left/top 50 % с
 * переносом на полразмера) не трогается вовсе: связка процентов с пропорцией
 * уже уводила её к правому краю на живом iPhone, и возвращать её сюда нельзя.
 *
 * Картинка показана через object-cover: она растянута по БОЛЬШЕМУ из двух
 * отношений, а лишнее срезано поровну с двух сторон — отсюда и масштаб, и
 * смещение. Стань кадр object-contain, формула будет другой.
 */
const lockOnBox = (box, video, host) => {
    if (!box?.w || !box?.h || !video || !host) return null;
    const frameW = video.videoWidth;
    const frameH = video.videoHeight;
    const hostW = host.clientWidth;
    const hostH = host.clientHeight;
    if (!frameW || !frameH || !hostW || !hostH) return null;

    const scale = Math.max(hostW / frameW, hostH / frameH);
    const cropX = (hostW - frameW * scale) / 2;
    const cropY = (hostH - frameH * scale) / 2;

    const side = clamp(
        Math.max(box.w, box.h) * scale * LOCK_BOX_PAD,
        LOCK_MIN_SIDE,
        Math.min(hostW, hostH) * 0.9,
    );
    /* За кадр рамке нельзя: затемнение вокруг рисует её собственная тень, и
       вылезший угол остаётся неприкрытым. */
    const half = side / 2;
    const codeX = clamp(cropX + (box.x + box.w / 2) * scale, half, hostW - half);
    const codeY = clamp(cropY + (box.y + box.h / 2) * scale, half, hostH - half);
    return { dx: codeX - hostW / 2, dy: codeY - hostH / 2, side };
};

/* Разрешение на камеру УЖЕ дано? Permissions API есть не везде (в Safari его
   для камеры нет), поэтому «не знаем» = «нет»: тогда на компьютере камера не
   включится сама, а на телефоне включится по правилу ниже. */
const cameraAlreadyAllowed = async () => {
    try {
        const status = await navigator.permissions?.query?.({ name: 'camera' });
        return status?.state === 'granted';
    } catch (e) {
        return false;
    }
};

/* Что откроет подтверждение — строкой на экране подтверждения. Стажёру — четыре его
   раздела (решение владельца 08.12.2026); должность сервер отдаёт в предпросмотре
   (operator_role). */
const OPENS_FOR_STAFF = 'Откроются «Обращения», «Вики» и «Посылки», а в оценках — полный номер '
    + 'и записи разговоров.';
const OPENS_FOR_TRAINEE = 'Откроются «Вики» с тренажёрами, «Тренажёр», «Списки Байги» и «Термокороба».';

/* Сколько живёт доступ. Телефону Тез КЦ (владелец 17.12.2026) QR держится phone_keep_hours часов на
   компьютере — и после выхода из iCORE Phone; срок присылает предпросмотр. У остальных его нет, и доступ
   живёт до конца сессии. */
const hoursWord = (n) => {
    if (n % 100 >= 11 && n % 100 <= 14) return 'часов';
    if (n % 10 === 1) return 'час';
    return n % 10 >= 2 && n % 10 <= 4 ? 'часа' : 'часов';
};
const LIVES_FOR_SESSION = 'Доступ живёт до конца текущей сессии сотрудника: на другом устройстве и после '
    + 'повторного входа его снова придётся подтвердить.';
const livesOnComputer = (hours) => `Доступ действует ${hours} ${hoursWord(hours)} на этом компьютере — и после `
    + 'выхода из iCORE Phone. На другом компьютере его снова придётся подтвердить.';

/* audience='trainees' — сканер тренера: он открывает доступ только стажёрам
   (08.12.2026), и подпись под заголовком говорит о них, а не о всех сотрудниках. */
const QrAccessView = ({
    user, apiBaseUrl, withAccessTokenHeader, scopeHint = '', audience = '', canManageZones = false, showToast = null,
}) => {
    const forTrainees = audience === 'trainees';
    const isNarrow = useIsMobileShell();
    /* «Зоны» открыты — на месте сканера, шапка раздела остаётся (как «Настройки» в «Кадрах»:
       шестерёнка в углу, владелец 19.11.2026). При входе в раздел всегда сначала сканер, «Зоны» —
       только переключением (владелец 10.12.2026: «сначала открывается сам сканер, дальше уже
       переключением — настройки для суперадминов»), поэтому в адрес их состояние не пишется. */
    const [zonesShown, setZonesShown] = useState(false);
    const zonesGuard = useRef(null);

    const videoRef = useRef(null);
    /* Кадр целиком: от его размеров считается место кода на экране. */
    const stageRef = useRef(null);
    const streamRef = useRef(null);
    const timerRef = useRef(null);
    /* Отсчёт «рамка села — показываем карточку». Гасится вместе со сканером:
       выключив камеру в эти доли секунды, человек передумал, и выехавшая следом
       карточка чужого кода — ровно то, чего он не просил. */
    const lockTimerRef = useRef(null);
    /* Кадр ещё разбирается. BarcodeDetector.detect асинхронный, и без этого
       флага следующий тик интервала входил бы в разбор поверх незакончившегося. */
    const frameBusyRef = useRef(false);
    /* Код уже пойман — дальше молчим. Иначе одна и та же бумажка в кадре
       успевала бы отправить три запроса предпросмотра подряд. */
    const caughtRef = useRef(false);
    const autoStartedRef = useRef(false);
    /* Камеру ХОТЯТ держать включённой. Ловля кода тоже гасит камеру, поэтому
       по одному лишь scanning отличить «выключил сам» от «выключилось на время
       вопроса» нельзя, и возврат к сканеру включал бы камеру человеку, который
       минуту назад её выключил и набирает код руками. */
    const cameraWantedRef = useRef(false);
    const mountedRef = useRef(true);
    /* Строка, снятая с кода. Держим её здесь, а не в ответе предпросмотра:
       сервер токен обратно не возвращает — эхо секрета в лишнем ответе ничего
       не даёт, а поводов утечь добавляет. */
    const pendingTokenRef = useRef('');
    /* Запуск камеры уже идёт. Ref, а не состояние: состояние в зависимостях
       startScanner меняло бы его личность на каждом включении, а от неё
       зависит таймер экрана «Доступ открыт». */
    const startingRef = useRef(false);

    const [scanning, setScanning] = useState(false);
    const [starting, setStarting] = useState(false);
    const [cameraError, setCameraError] = useState('');
    /* null — фонарика у камеры нет (так на всех iPhone), иначе включён/выключен. */
    const [torchOn, setTorchOn] = useState(null);

    /* Рамка села на код: сдвиг от центра кадра и сторона. null — ещё ищет. */
    const [lock, setLock] = useState(null);

    /* Стороны кадра в пикселях: от них считается сторона рамки. Высота кадра
       на телефоне не задана числом (её оставляет flex), поэтому узнать её
       можно только замером. null — ещё не мерили. */
    const [hostBox, setHostBox] = useState(null);

    const [checking, setChecking] = useState(false);
    const [candidate, setCandidate] = useState(null);
    const [failure, setFailure] = useState('');
    const [granting, setGranting] = useState(false);
    const [granted, setGranted] = useState(null);

    const [manualOpen, setManualOpen] = useState(false);
    const [manualValue, setManualValue] = useState('');

    /* Код из Telegram — только у кода верификатора (см. шапку файла). */
    const [accessCode, setAccessCode] = useState('');
    const [codeError, setCodeError] = useState('');
    /* Когда можно выслать код ещё раз (мс) и сколько до этого осталось секунд. */
    const [resendAt, setResendAt] = useState(0);
    const [resendLeft, setResendLeft] = useState(0);
    const [resending, setResending] = useState(false);
    const codeInputRef = useRef(null);

    const authHeaders = useCallback(
        () => ({ withCredentials: true, headers: withAccessTokenHeader({ 'X-User-Id': user?.id }) }),
        [withAccessTokenHeader, user?.id],
    );

    const stopScanner = useCallback(() => {
        if (timerRef.current) {
            clearInterval(timerRef.current);
            timerRef.current = null;
        }
        if (lockTimerRef.current) {
            clearTimeout(lockTimerRef.current);
            lockTimerRef.current = null;
        }
        if (streamRef.current) {
            streamRef.current.getTracks().forEach((track) => track.stop());
            streamRef.current = null;
        }
        if (videoRef.current) videoRef.current.srcObject = null;
        frameBusyRef.current = false;
        setScanning(false);
        setTorchOn(null);
    }, []);

    /* Поймали код. Дальше сканер выключен до решения человека: держать камеру
       включённой под карточкой подтверждения незачем — она греет телефон и
       ловит следующий код в спину уже принятому решению. */
    const catchCode = useCallback(async (raw) => {
        caughtRef.current = true;
        pendingTokenRef.current = String(raw || '');
        stopScanner();
        setFailure('');
        setCandidate(null);
        setAccessCode('');
        setCodeError('');
        setChecking(true);
        try {
            /* Сервер сразу открывает доступ администратору или главе отдела;
               для супервайзера отправляет код в Telegram главе отдела. */
            const { data } = await axios.post(
                `${apiBaseUrl}${isChatAccessQr(pendingTokenRef.current)
                    ? '/api/wazzup/workspace/scan' : '/api/sensitive-access/qr/preview'}`,
                { token: pendingTokenRef.current },
                authHeaders(),
            );
            if (!mountedRef.current) return;
            if (data?.status === 'success') {
                if (data.scope === 'wazzup_chats' && data.granted_now) {
                    setGranted({ name: data.operator_name, chat: true });
                    return;
                }
                setResendAt(Date.now() + (Number(data.resendInSeconds) || 0) * 1000);
                setCandidate(data);
            }
            else setFailure(data?.error || 'Не удалось прочитать код');
        } catch (err) {
            if (!mountedRef.current) return;
            setFailure(err.response?.data?.error || 'Не удалось прочитать код');
        } finally {
            if (mountedRef.current) setChecking(false);
        }
    }, [apiBaseUrl, authHeaders, stopScanner]);

    /* Код ЗАМЕЧЕН. Сначала рамка бросается к нему и мигает — это и есть «нашёл»:
       до сих пор она искала, теперь показывает, что именно поймала. Запрос
       предпросмотра уходит следом, из catchCode. Сторож «ловим один раз» стоит
       здесь: дальше каждый тик интервала находил бы ту же бумажку заново. */
    const sightCode = useCallback((raw, box) => {
        if (caughtRef.current) return;
        caughtRef.current = true;
        try { navigator.vibrate?.(18); } catch (e) { /* вибрации может не быть */ }
        setLock(lockOnBox(box, videoRef.current, stageRef.current) || { dx: 0, dy: 0, side: 0 });
        lockTimerRef.current = setTimeout(() => {
            lockTimerRef.current = null;
            catchCode(raw);
        }, LOCK_HOLD_MS);
    }, [catchCode]);

    const startScanner = useCallback(async () => {
        if (streamRef.current || startingRef.current) return;
        setCameraError('');
        if (!navigator.mediaDevices?.getUserMedia) {
            setCameraError('Камера в этом браузере недоступна — введите код вручную');
            return;
        }

        startingRef.current = true;
        setStarting(true);
        try {
            const stream = await navigator.mediaDevices.getUserMedia({
                video: CAMERA_CONSTRAINTS,
            });
            if (!mountedRef.current || !videoRef.current) {
                stream.getTracks().forEach((track) => track.stop());
                return;
            }
            streamRef.current = stream;
            videoRef.current.srcObject = stream;
            await videoRef.current.play();
            caughtRef.current = false;
            cameraWantedRef.current = true;
            setLock(null);
            setScanning(true);

            /* Фонарик есть у задней камеры Android; на iPhone возможности
                пустые, и кнопку тогда не показываем вовсе. */
            const track = stream.getVideoTracks()[0];
            const torchCapable = Boolean(track?.getCapabilities?.().torch);
            setTorchOn(torchCapable ? false : null);

            let detector = null;
            if (window.BarcodeDetector) {
                try {
                    detector = new window.BarcodeDetector({ formats: ['qr_code'] });
                } catch (e) {
                    detector = null;
                }
            }

            const canvas = detector ? null : document.createElement('canvas');
            const ctx = canvas ? canvas.getContext('2d', { willReadFrequently: true }) : null;
            if (!detector && !ctx) {
                setCameraError('Сканер в этом браузере недоступен — введите код вручную');
                stopScanner();
                return;
            }

            /* Ветка jsQR: какой проход следующий и под какой кадр заведён холст.
               Кадр меняет стороны, когда телефон повернули. */
            let passTick = 0;
            let canvasFor = '';
            timerRef.current = setInterval(async () => {
                const video = videoRef.current;
                if (!video || caughtRef.current || frameBusyRef.current) return;
                if (video.readyState < 2 || !video.videoWidth || !video.videoHeight) return;
                frameBusyRef.current = true;
                try {
                    if (detector) {
                        const codes = await detector.detect(video);
                        const hit = codes?.[0];
                        if (hit?.rawValue) sightCode(String(hit.rawValue), boxOfDetected(hit));
                        return;
                    }
                    const frameW = video.videoWidth;
                    const frameH = video.videoHeight;
                    if (canvasFor !== `${frameW}x${frameH}`) {
                        const size = jsQrCanvasSize(frameW, frameH);
                        canvas.width = size.width;
                        canvas.height = size.height;
                        /* Смена размера сбрасывает настройки контекста, поэтому
                           сглаживание задаём заново после неё. */
                        ctx.imageSmoothingEnabled = true;
                        ctx.imageSmoothingQuality = JSQR_SMOOTHING;
                        canvasFor = `${frameW}x${frameH}`;
                    }
                    const pass = jsQrPass(frameW, frameH, passTick);
                    passTick += 1;
                    ctx.drawImage(video, pass.sx, pass.sy, pass.sw, pass.sh, 0, 0, pass.dw, pass.dh);
                    const frame = ctx.getImageData(0, 0, pass.dw, pass.dh);
                    const code = jsQR(frame.data, frame.width, frame.height, { inversionAttempts: 'dontInvert' });
                    if (code?.data) sightCode(String(code.data), boxToFrame(boxOfJsQr(code), pass));
                } catch (e) {
                    /* Битый кадр — просто ждём следующий. */
                } finally {
                    frameBusyRef.current = false;
                }
            }, detector ? DETECTOR_INTERVAL_MS : SCAN_INTERVAL_MS);
        } catch (err) {
            cameraWantedRef.current = false;
            const denied = err?.name === 'NotAllowedError' || err?.name === 'SecurityError';
            setCameraError(denied
                ? 'Доступ к камере запрещён. Разрешите его в настройках браузера или введите код вручную'
                : (err?.message || 'Не удалось включить камеру'));
            stopScanner();
        } finally {
            startingRef.current = false;
            if (mountedRef.current) setStarting(false);
        }
    }, [stopScanner, sightCode]);

    const toggleTorch = useCallback(async () => {
        const track = streamRef.current?.getVideoTracks?.()[0];
        if (!track) return;
        const next = !torchOn;
        try {
            await track.applyConstraints({ advanced: [{ torch: next }] });
            setTorchOn(next);
        } catch (e) {
            setTorchOn(null);
        }
    }, [torchOn]);

    const turnCameraOff = useCallback(() => {
        cameraWantedRef.current = false;
        stopScanner();
    }, [stopScanner]);

    /* Уйти с экрана вопроса. Камеру возвращаем в то состояние, в котором её
       застали: после «Отмены» и после выданного доступа человек ждёт того же
       экрана, с которого пришёл. */
    const resumeScanning = useCallback(() => {
        setCandidate(null);
        setFailure('');
        setGranted(null);
        setChecking(false);
        setLock(null);
        caughtRef.current = false;
        if (cameraWantedRef.current) startScanner();
    }, [startScanner]);

    /* А это — нажатие на кнопку со словом «сканировать»: её просят именно
       затем, чтобы камера включилась, даже если до этого код вводили руками. */
    const scanAgain = useCallback(() => {
        setCandidate(null);
        setFailure('');
        setGranted(null);
        setChecking(false);
        setLock(null);
        caughtRef.current = false;
        startScanner();
    }, [startScanner]);

    /* typedCode — код, только что набранный в поле: подтверждение уходит само
       на шестой цифре, а состояние к этому мигу ещё хранит пять. */
    const approve = useCallback(async (typedCode) => {
        if (!candidate || granting) return;
        const chat = candidate.scope === 'wazzup_chats';
        const code = chat ? cleanAccessCode(typeof typedCode === 'string' ? typedCode : accessCode) : '';
        if (chat && code.length !== CHAT_ACCESS_CODE_DIGITS) return;
        setGranting(true);
        setCodeError('');
        try {
            const { data } = await axios.post(
                `${apiBaseUrl}${chat ? '/api/wazzup/workspace/approve' : '/api/sensitive-access/approve'}`,
                chat ? { challengeId: candidate.challengeId, code } : { token: pendingTokenRef.current },
                authHeaders(),
            );
            if (!mountedRef.current) return;
            if (data?.status === 'success') {
                setCandidate(null);
                /* Всплывающего уведомления здесь НЕТ намеренно: экран и так
                   говорит «Доступ открыт» с именем, а всплывашка садится ровно
                   на кнопку «Сканировать дальше» в подвале экрана. */
                setGranted({ name: data.operator_name || candidate.operator_name, chat });
            } else {
                setCandidate(null);
                setFailure(data?.error || 'Не удалось открыть доступ');
            }
        } catch (err) {
            if (!mountedRef.current) return;
            const body = err.response?.data || {};
            /* Ошибка в коде — не повод закрывать карточку: человек промахнулся
               цифрой и вводит заново, а истёкший код заменяет новым тут же.
               Карточку закрывает только отказ по существу (сессия завершена,
               права сняли). */
            if (chat && ['CODE_WRONG', 'CODE_EXPIRED', 'CODE_ATTEMPTS'].includes(body.code)) {
                setAccessCode('');
                setCodeError(body.error || 'Неверный код');
                requestAnimationFrame(() => codeInputRef.current?.focus());
                return;
            }
            setCandidate(null);
            setFailure(body.error || 'Не удалось открыть доступ');
        } finally {
            if (mountedRef.current) setGranting(false);
        }
    }, [apiBaseUrl, authHeaders, candidate, granting, accessCode]);

    const resendCode = useCallback(async () => {
        if (!candidate?.challengeId || resending) return;
        setResending(true);
        setCodeError('');
        try {
            const { data } = await axios.post(
                `${apiBaseUrl}/api/wazzup/workspace/code`,
                { challengeId: candidate.challengeId },
                authHeaders(),
            );
            if (!mountedRef.current) return;
            setAccessCode('');
            setResendAt(Date.now() + (Number(data?.resendInSeconds) || 0) * 1000);
            setCandidate((prev) => (prev ? { ...prev, ...data } : prev));
            requestAnimationFrame(() => codeInputRef.current?.focus());
        } catch (err) {
            if (!mountedRef.current) return;
            const wait = Number(err.response?.data?.resendInSeconds);
            if (wait > 0) setResendAt(Date.now() + wait * 1000);
            setCodeError(err.response?.data?.error || 'Не удалось отправить код');
        } finally {
            if (mountedRef.current) setResending(false);
        }
    }, [apiBaseUrl, authHeaders, candidate?.challengeId, resending]);

    const onCodeInput = useCallback((event) => {
        const value = cleanAccessCode(event.target.value);
        setAccessCode(value);
        setCodeError('');
        if (value.length === CHAT_ACCESS_CODE_DIGITS) approve(value);
    }, [approve]);

    // Отсчёт до повторной отправки — только пока открыта карточка с кодом.
    useEffect(() => {
        if (!candidate?.challengeId) return undefined;
        const tick = () => setResendLeft(Math.max(0, Math.ceil((resendAt - Date.now()) / 1000)));
        tick();
        const timer = setInterval(tick, 1000);
        return () => clearInterval(timer);
    }, [candidate?.challengeId, resendAt]);

    // Поле кода получает фокус, когда карточка уже въехала: иначе клавиатура
    // телефона поднимается посреди анимации и дёргает экран.
    useEffect(() => {
        if (!candidate?.challengeId) return undefined;
        const timer = setTimeout(() => codeInputRef.current?.focus(), 320);
        return () => clearTimeout(timer);
    }, [candidate?.challengeId]);

    useEffect(() => {
        mountedRef.current = true;
        return () => {
            mountedRef.current = false;
            stopScanner();
        };
    }, [stopScanner]);

    /* Камера включается сама — ради этого раздел и переделан. На компьютере
       только если разрешение уже дано: там раздел открывают и просто чтобы
       посмотреть, а зажёгшийся индикатор веб-камеры без спроса — плохая
       неожиданность. На телефоне сканер и есть весь раздел, спрашивает сам
       браузер, и лишнее нажатие «Запустить» здесь ничего не охраняет. */
    useEffect(() => {
        // В «Зонах» сканера на экране нет — камера ждёт возврата к нему.
        if (autoStartedRef.current || zonesShown) return undefined;
        autoStartedRef.current = true;
        let cancelled = false;
        (async () => {
            const allowed = isNarrow || await cameraAlreadyAllowed();
            if (!cancelled && allowed) startScanner();
        })();
        return () => { cancelled = true; };
    }, [isNarrow, startScanner, zonesShown]);

    /* Шестерёнка «Зоны»: туда — камера гаснет (сканер с экрана уходит), обратно — включается по
       тем же правилам, что при входе в раздел. Несохранённую правку зоны молча не теряем. */
    const toggleZones = useCallback(() => {
        const go = () => {
            const next = !zonesShown;
            if (next) {
                stopScanner();
                setCandidate(null);
                setFailure('');
                setGranted(null);
                setChecking(false);
                setManualOpen(false);
            } else {
                autoStartedRef.current = false;
                caughtRef.current = false;
                setLock(null);
            }
            setZonesShown(next);
        };
        if (zonesShown && zonesGuard.current) zonesGuard.current(go);
        else go();
    }, [zonesShown, stopScanner]);

    /* Экран «Доступ открыт» гаснет сам: следующего сотрудника подтверждают
       сразу за первым, и лишнее нажатие в очереди из десяти человек — десять
       нажатий. */
    useEffect(() => {
        if (!granted) return undefined;
        const timer = setTimeout(() => { if (mountedRef.current) resumeScanning(); }, SUCCESS_HOLD_MS);
        return () => clearTimeout(timer);
    }, [granted, resumeScanning]);

    /* Кадр сменил размер — рамке считать сторону заново. Поворот телефона,
       выехавшая форма ручного ввода, свернувшийся сайдбар меняют кадр, не
       трогая ни одного состояния компонента: без наблюдателя рамка осталась бы
       прежней стороны в кадре другого размера. */
    useEffect(() => {
        const host = stageRef.current;
        if (!host) return undefined;
        const read = () => {
            const w = host.clientWidth;
            const h = host.clientHeight;
            /* Размер тот же — отдаём прежний объект: новый на каждое сообщение
               наблюдателя (а шлёт он их и на свои же перерисовки) крутил бы
               перерисовку вхолостую. */
            setHostBox((prev) => (prev && prev.w === w && prev.h === h ? prev : { w, h }));
        };
        read();
        /* ResizeObserver есть везде, где открывают портал, кроме Safari старше
           13.1 — там остаётся поворот экрана, то есть событие окна. */
        if (typeof ResizeObserver !== 'function') {
            window.addEventListener('resize', read);
            return () => window.removeEventListener('resize', read);
        }
        const observer = new ResizeObserver(read);
        observer.observe(host);
        return () => observer.disconnect();
        // zonesShown: вернулись из «Зон» — кадр новый, следить надо за ним.
    }, [zonesShown]);

    const submitManual = useCallback((event) => {
        event?.preventDefault?.();
        const value = manualValue.trim();
        if (!value) return;
        caughtRef.current = false;
        catchCode(value);
        setManualValue('');
    }, [manualValue, catchCode]);

    /* Рамка села на код — сторона считается от него; иначе от кадра: доля
       ширины, потолок и высота за вычетом полосы под подпись — что меньше.
       Нижний предел тот же, что и у пойманного кода: рамке в десяток пикселей
       нечего показывать. Подставляем в те же
       width/paddingBottom, что и раньше: другого способа задать квадрат здесь
       нет (см. комментарий у самой рамки).

       Кадр ещё не измерен — берём прежние проценты от ширины: они верны, а
       первый замер приходит задолго до того, как включится камера и рамка
       вообще появится на экране. */
    const locked = Boolean(lock);
    const idleSide = hostBox
        ? `${Math.round(Math.max(LOCK_MIN_SIDE, Math.min(
            hostBox.w * QR_FRAME_SHARE,
            QR_FRAME_CAP,
            hostBox.h - QR_FRAME_HINT_ROOM,
        )))}px`
        : `min(${Math.round(QR_FRAME_SHARE * 100)}%, ${QR_FRAME_CAP}px)`;
    const frameSide = (locked && lock.side) ? `${Math.round(lock.side)}px` : idleSide;
    /* Перелёт — ДОБАВОЧНЫЙ сдвиг поверх переноса на полразмера, а не вместо
       него: без translate(-50%, -50%) рамка встанет углом в середину кадра. */
    const frameTransform = locked
        ? `translate(-50%, -50%) translate(${Math.round(lock.dx)}px, ${Math.round(lock.dy)}px)`
        : 'translate(-50%, -50%)';
    const sheetOpen = Boolean(checking || candidate || failure || granted);
    const closeSheet = granting ? () => {} : resumeScanning;
    /* Супервайзер подтверждает кодом из Telegram; администратор открывает
       доступ уже при сканировании. Для открытой сессии повторный код не нужен. */
    const chatCandidate = candidate?.scope === 'wazzup_chats';
    const needsCode = chatCandidate && !candidate.already_granted;

    /* Шестерёнка «Зоны» — в углу шапки, как «Настройки» в «Кадрах» (владелец 19.11.2026): круглая,
       нажата — мягко-голубая; сами зоны — на месте сканера, шапка раздела остаётся. Видна только
       суперадмину (canManageZones). */
    const zonesButton = canManageZones ? (
        <button type="button" onClick={toggleZones} title="Зоны доступа" aria-label="Зоны доступа"
                aria-pressed={zonesShown} data-qr-zones-button
                className={`grid h-9 w-9 shrink-0 place-items-center rounded-full transition active:scale-95 focus:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/60 ${
                    zonesShown ? 'bg-blue-50 text-blue-600 ring-1 ring-blue-200' : 'bg-slate-100 text-slate-600 hover:bg-slate-200 hover:text-slate-800'}`}>
            <Settings size={17} />
        </button>
    ) : null;

    const header = (
        <div className="mb-4 flex items-start gap-3" data-qr-access-header>
            <div className="grid h-10 w-10 shrink-0 place-items-center rounded-2xl bg-blue-600/10 text-blue-600">
                <QrCode size={20} strokeWidth={1.9} />
            </div>
            {/* basis-0: на телефоне ряды с gap переносятся, когда не влезают (mobile-shell.css), и
                подпись во всю длину строки уводила шестерёнку на отдельную строку. */}
            <div className="min-w-0 grow basis-0">
                <h2 className="text-[19px] font-semibold leading-tight text-slate-900">QR доступ</h2>
                {/* На телефоне подпись — одна строка. Полный список того,
                    что откроется, стоит на экране подтверждения, прямо над
                    кнопкой: там он и нужен, а здесь три абзаца отодвигали
                    видоискатель на треть экрана вниз. */}
                <p className="mt-1 text-[13px] leading-relaxed text-slate-500">
                    {zonesShown ? 'Зоны — где действует доступ, открытый по QR.' : (
                        <>
                            {forTrainees ? 'Наведите камеру на код стажёра.' : 'Наведите камеру на код сотрудника.'}
                            {!isNarrow && (forTrainees
                                ? ' Подтверждение открывает ему «Вики» с тренажёрами, «Тренажёр», «Списки Байги»'
                                    + ' и «Термокороба». Только в текущей сессии этого человека.'
                                : ' Подтверждение открывает ему «Обращения», «Вики» и «Посылки»,'
                                    + ' а в оценках — полный номер и записи разговоров. Только в текущей'
                                    + ' сессии этого человека.')}
                            {scopeHint ? ` ${scopeHint}` : ''}
                        </>
                    )}
                </p>
            </div>
            {zonesButton}
        </div>
    );

    /* Полотно с шапкой во всю ширину: у администратора на компьютере и в «Зонах» везде. Шапка в нём
       стоит на одном месте и у сканера, и у «Зон» — переключение её не двигает. Сканер под ней —
       прежней колонкой по центру экрана. */
    const wideShell = canManageZones && (zonesShown || !isNarrow);

    if (zonesShown) {
        return (
            <div className="mx-auto w-full max-w-[1800px] px-4 pb-6 md:px-0" style={{ fontFamily: APPLE_FONT }}
                 data-qr-zones-shell>
                {header}
                <Suspense fallback={(
                    <div className="flex min-h-[240px] items-center justify-center gap-2 text-[13.5px] text-slate-500">
                        <Loader2 size={16} className="animate-spin" /> Загружаем зоны…
                    </div>
                )}>
                    <QrZonesView apiBaseUrl={apiBaseUrl} withAccessTokenHeader={withAccessTokenHeader}
                                 userId={user?.id} toast={showToast} guardRef={zonesGuard} />
                </Suspense>
            </div>
        );
    }

    const stage = (
        /* Внешняя обёртка только двигает колонку в центр ЭКРАНА мимо сайдбара
           и бокового бара — вся вёрстка внутри (см. .qr-access-stage). */
        <div className="qr-access-stage">
        <div
            /* На телефоне колонка — столбец во всю высоту раздела: остаток
               экрана достаётся видоискателю (см. ниже), и прокручивать
               становится нечего. */
            className={`mx-auto w-full max-w-2xl ${isNarrow ? 'flex min-h-0 flex-1 flex-col px-4 pb-4' : ''}`}
            style={{ fontFamily: APPLE_FONT }}
        >
            {!wideShell && header}

            {/* Видоискатель */}
            <div
                ref={stageRef}
                /* ВЫСОТА КАДРА НА ТЕЛЕФОНЕ — ОСТАТОК ЭКРАНА, а не доля окна.
                   Прежние 62vh вместе с шапкой, кнопкой ручного ввода и полями
                   оболочки (место под вырез сверху, бар разделов снизу)
                   перебирали экран на десяток-другой пикселей, и раздел получал
                   прокрутку на ровном месте: тянуть его было некуда и незачем.
                   Считать высоту здесь нечего — колонку растянула ровно на
                   экран сама оболочка (qr-access.css), кадру остаётся забрать
                   остаток.
                   Заодно кадр сам уступает место форме ручного ввода: своей
                   высоты на этот случай (было min(32vh, 280px)) больше не
                   нужно. Нижний предел оставлен для низкого экрана с открытой
                   формой — телефона боком, — иначе кадру досталось бы ноль. */
                className={`relative overflow-hidden rounded-[28px] bg-slate-900 ring-1 ring-slate-900/10 ${
                    isNarrow ? 'min-h-[140px] flex-1' : ''
                }`}
                style={isNarrow ? undefined : { height: '380px' }}
            >
                <video
                    ref={videoRef}
                    className="absolute inset-0 h-full w-full object-cover"
                    autoPlay
                    muted
                    playsInline
                />

                {scanning && (
                    <div
                        /* КВАДРАТ СЧИТАЕТСЯ ОТ ШИРИНЫ И СТАВИТСЯ САМ, без сетки
                           и без aspect-ratio.
                           Прежний вариант (grid place-items-center + height в
                           процентах + aspect-ratio) в Chrome вставал ровно по
                           центру, а на живом iPhone уезжал к правому краю: от
                           левой грани кадра оставалось ~150 pt, от правой — 5.
                           Ни одного правила портала, которое бы его двигало,
                           нет — значит виновата сама связка «высота в процентах
                           → ширина из пропорции → место в дорожке сетки».
                           Здесь её нет вовсе: сторона квадрата — одно значение
                           (padding-bottom в процентах считается от ШИРИНЫ
                           родителя, как и width, поэтому стороны равны), а
                           положение задано left/top с переносом на полразмера.
                           Промахнуться тут нечем.

                           ДВИЖЕНИЕ рамки — только через transform: пока код не
                           найден, она подрагивает кадрами qr-hunt (они же и
                           говорят, что камера жива: бегущей полоски в окне
                           больше нет — владелец убрал её 11.09.2026), а найдя —
                           доезжает до него добавочным сдвигом. Размер при этом
                           меняется width/paddingBottom, а не scale: затемнение
                           вокруг рисует растянутая тень этой же рамки, и scale
                           сжал бы вместе с рамкой её разгон — на мелком коде
                           дальние углы кадра остались бы незатемнёнными. */
                        className="qr-window pointer-events-none absolute rounded-[26px]"
                        data-qr-state={locked ? 'locked' : 'hunting'}
                        style={{
                            width: frameSide,
                            height: 0,
                            paddingBottom: frameSide,
                            left: '50%',
                            top: '50%',
                            transform: frameTransform,
                        }}
                    >
                        <span className="qr-corner absolute -left-px -top-px h-8 w-8 rounded-tl-[26px] border-l-[3px] border-t-[3px] border-white/90" />
                        <span className="qr-corner absolute -right-px -top-px h-8 w-8 rounded-tr-[26px] border-r-[3px] border-t-[3px] border-white/90" />
                        <span className="qr-corner absolute -bottom-px -left-px h-8 w-8 rounded-bl-[26px] border-b-[3px] border-l-[3px] border-white/90" />
                        <span className="qr-corner absolute -bottom-px -right-px h-8 w-8 rounded-br-[26px] border-b-[3px] border-r-[3px] border-white/90" />
                        {locked && (
                            <span className="qr-catch absolute -inset-1.5 rounded-[30px] border-2 border-emerald-300/80" />
                        )}
                    </div>
                )}

                {scanning && !manualOpen && (
                    <p className={`pointer-events-none absolute inset-x-0 bottom-6 text-center text-[13px] font-medium drop-shadow ${
                        locked ? 'text-emerald-300' : 'text-white/80'
                    }`}>
                        {locked ? 'Код найден' : 'Наведите на QR-код сотрудника'}
                    </p>
                )}

                {/* Управление живёт В КАДРЕ, а не строкой под ним: на 390 px
                    подписанные кнопки «Выключить камеру» и «Ввести код вручную»
                    в одну строку не влезали и разъезжались на две, отнимая у
                    видоискателя ещё полсотни пикселей. */}
                {scanning && (
                    <div className="absolute inset-x-4 top-4 flex items-start justify-between">
                        <button
                            type="button"
                            onClick={turnCameraOff}
                            title="Выключить камеру"
                            aria-label="Выключить камеру"
                            className="grid h-11 w-11 place-items-center rounded-full bg-slate-900/50 text-white backdrop-blur transition active:scale-95"
                        >
                            <CameraOff size={19} />
                        </button>
                        {torchOn !== null && (
                            <button
                                type="button"
                                onClick={toggleTorch}
                                title={torchOn ? 'Выключить фонарик' : 'Включить фонарик'}
                                aria-label={torchOn ? 'Выключить фонарик' : 'Включить фонарик'}
                                className={`grid h-11 w-11 place-items-center rounded-full backdrop-blur transition active:scale-95 ${
                                    torchOn ? 'bg-white text-slate-900' : 'bg-slate-900/50 text-white'
                                }`}
                            >
                                {torchOn ? <Flashlight size={19} /> : <FlashlightOff size={19} />}
                            </button>
                        )}
                    </div>
                )}

                {!scanning && (
                    <div className="absolute inset-0 grid place-items-center bg-slate-900/70 px-6 text-center backdrop-blur-sm">
                        {starting ? (
                            <div className="flex flex-col items-center gap-3 text-white/80">
                                <Loader2 size={26} className="animate-spin" />
                                <span className="text-[13px]">Включаю камеру…</span>
                            </div>
                        ) : (
                            <div className="flex flex-col items-center gap-4">
                                <CameraOff size={28} className="text-white/50" strokeWidth={1.6} />
                                {cameraError ? (
                                    <p className="max-w-xs text-[13px] leading-relaxed text-white/75">{cameraError}</p>
                                ) : (
                                    <p className="text-[13px] text-white/70">Камера выключена</p>
                                )}
                                <button type="button" onClick={startScanner} className={iosBtnPrimary}>
                                    <Camera size={16} />
                                    Включить камеру
                                </button>
                            </div>
                        )}
                    </div>
                )}
            </div>

            {/* Ручной ввод — запасной путь: он нужен там, где камеры нет вовсе. */}
            <div className="mt-4">
                {!manualOpen ? (
                    <div className="flex justify-center">
                        <button
                            type="button"
                            onClick={() => setManualOpen(true)}
                            className="inline-flex items-center gap-2 rounded-xl px-3 py-2 text-[13px] font-medium text-blue-600 transition hover:bg-blue-50 active:scale-[0.98]"
                        >
                            <Keyboard size={16} />
                            Ввести код вручную
                        </button>
                    </div>
                ) : (
                    <form onSubmit={submitManual} className={`${iosCard} p-3.5`}>
                        <label className="mb-2 block px-1 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                            Строка из QR
                        </label>
                        <textarea
                            rows={3}
                            value={manualValue}
                            onChange={(e) => setManualValue(e.target.value)}
                            placeholder="OTPQ:… или ссылка с кодом"
                            className={`${iosInput} resize-none font-mono`}
                        />
                        <div className="mt-3 flex flex-wrap gap-2">
                            <button type="submit" disabled={!manualValue.trim()} className={`${iosBtnPrimary} flex-1`}>
                                <ShieldCheck size={16} />
                                Проверить код
                            </button>
                            <button
                                type="button"
                                onClick={() => { setManualOpen(false); setManualValue(''); }}
                                className={iosBtnSecondary}
                            >
                                Скрыть
                            </button>
                        </div>
                    </form>
                )}
            </div>

            {/* Подтверждение. На телефоне IosModal — это экран, въезжающий
                справа, поэтому отдельной мобильной разметки здесь нет. */}
            <IosModal
                open={sheetOpen}
                onClose={closeSheet}
                title={granted ? 'Доступ открыт' : (failure ? 'Код не принят' : 'Открыть доступ?')}
                subtitle={granted || failure ? '' : (chatCandidate ? 'Архивные чаты' : 'Подтверждение по QR')}
                maxWidth="max-w-sm"
                footer={granted ? (
                    <button type="button" onClick={scanAgain} className={`${iosBtnPrimary} w-full`}>
                        Сканировать дальше
                    </button>
                ) : failure ? (
                    <button type="button" onClick={scanAgain} className={`${iosBtnPrimary} w-full`}>
                        <Camera size={16} />
                        Сканировать снова
                    </button>
                ) : candidate && chatCandidate && !needsCode ? (
                    <button type="button" onClick={scanAgain} className={`${iosBtnPrimary} w-full`}>
                        Сканировать дальше
                    </button>
                ) : candidate ? (
                    <div className="flex w-full gap-2">
                        <button
                            type="button"
                            onClick={resumeScanning}
                            disabled={granting}
                            className={`${iosBtnSecondary} flex-1`}
                        >
                            Отмена
                        </button>
                        <button
                            type="button"
                            onClick={approve}
                            disabled={granting || (needsCode && accessCode.length !== CHAT_ACCESS_CODE_DIGITS)}
                            className={`${iosBtnPrimary} flex-1`}
                        >
                            {granting ? <Loader2 size={16} className="animate-spin" /> : <ShieldCheck size={16} />}
                            {granting ? 'Открываю…' : 'Открыть доступ'}
                        </button>
                    </div>
                ) : null}
            >
                <div className="flex min-h-full flex-col">
                {checking && (
                    <div className="my-auto flex flex-col items-center gap-3 py-10 text-slate-500">
                        <Loader2 size={26} className="animate-spin text-blue-600" />
                        <span className="text-[13px]">Проверяю код…</span>
                    </div>
                )}

                {failure && !checking && (
                    <div className="my-auto flex flex-col items-center gap-3 py-8 text-center">
                        <div className="grid h-14 w-14 place-items-center rounded-full bg-amber-100 text-amber-600">
                            <AlertCircle size={26} />
                        </div>
                        <p className="max-w-xs text-[14px] leading-relaxed text-slate-700">{failure}</p>
                    </div>
                )}

                {granted && !checking && (
                    <div className="my-auto flex flex-col items-center gap-3 py-8 text-center">
                        <div className="grid h-16 w-16 place-items-center rounded-full bg-green-100 text-green-600">
                            <CheckCircle2 size={30} />
                        </div>
                        <p className="text-[16px] font-semibold text-slate-900">{granted.name}</p>
                        <p className="max-w-xs text-[13px] leading-relaxed text-slate-500">
                            {granted.chat
                                ? 'Чаты у него откроются сами — обновлять страницу не нужно.'
                                : 'Закрытые разделы у него откроются сами — обновлять страницу не нужно.'}
                        </p>
                    </div>
                )}

                {candidate && !checking && (
                    <div className="my-auto space-y-4">
                        <div className="flex flex-col items-center gap-3 pt-2 text-center">
                            <div className="relative">
                                <div className="grid h-20 w-20 place-items-center overflow-hidden rounded-full bg-slate-200 text-[22px] font-semibold text-slate-500 ring-4 ring-white">
                                    {candidate.avatar_url ? (
                                        <img
                                            src={candidate.avatar_url}
                                            alt=""
                                            className="h-full w-full object-cover"
                                            referrerPolicy="no-referrer"
                                        />
                                    ) : (initialsOf(candidate.operator_name) || <UserRound size={30} />)}
                                </div>
                            </div>
                            <div>
                                <p className="text-[18px] font-semibold leading-tight text-slate-900">
                                    {candidate.operator_name}
                                </p>
                                <p className="mt-1 text-[12.5px] text-slate-500">
                                    {[candidate.operator_department, candidate.operator_direction]
                                        .filter(Boolean).join(' · ') || candidate.operator_login}
                                </p>
                            </div>
                        </div>

                        <div className={`${iosCard} divide-y divide-slate-100 overflow-hidden`}>
                            <div className="flex items-start gap-3 px-3.5 py-3">
                                {chatCandidate
                                    ? <MessagesSquare size={17} className="mt-0.5 shrink-0 text-blue-600" />
                                    : <ShieldCheck size={17} className="mt-0.5 shrink-0 text-blue-600" />}
                                <p className="text-[13px] leading-relaxed text-slate-600">
                                    {chatCandidate
                                        ? 'Откроется обработка чатов в разделе «Архивные чаты»: сотрудник сможет '
                                            + 'отвечать клиентам из портала.'
                                        : candidate.operator_role === 'trainee' ? OPENS_FOR_TRAINEE : OPENS_FOR_STAFF}
                                </p>
                            </div>
                            <div className="flex items-start gap-3 px-3.5 py-3">
                                <QrCode size={17} className="mt-0.5 shrink-0 text-slate-400" />
                                <p className="text-[13px] leading-relaxed text-slate-600" data-qr-candidate-lifetime>
                                    {candidate.phone_keep_hours
                                        ? livesOnComputer(candidate.phone_keep_hours)
                                        : LIVES_FOR_SESSION}
                                </p>
                            </div>
                            {/* Где доступ будет действовать (зоны, 10.12.2026) — до нажатия, а не после. */}
                            {!chatCandidate && candidate.geo_zones?.length > 0 && (
                                <div className="flex items-start gap-3 px-3.5 py-3" data-qr-candidate-zones>
                                    <MapPin size={17} className="mt-0.5 shrink-0 text-blue-600" />
                                    <p className="text-[13px] leading-relaxed text-slate-600">{zonesLine(candidate.geo_zones)}</p>
                                </div>
                            )}
                            {/* С какого устройства просят доступ: сверить с телефоном в руках. */}
                            {candidate.device_label && (
                                <div className="flex items-start gap-3 px-3.5 py-3" data-qr-candidate-device>
                                    <Smartphone size={17} className="mt-0.5 shrink-0 text-slate-400" />
                                    <p className="text-[13px] leading-relaxed text-slate-600">
                                        Устройство: <span className="font-medium text-slate-800">{candidate.device_label}</span>
                                    </p>
                                </div>
                            )}
                        </div>

                        {needsCode && (
                            <div>
                                <label htmlFor="qr-access-code"
                                    className="mb-2 block px-1 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                                    Код из Telegram
                                </label>
                                {/* Одно поле, а не шесть клеток: код вставляют из
                                    сообщения целиком, и клетки ломают вставку на
                                    половине телефонов. inputMode поднимает цифровую
                                    клавиатуру, one-time-code — подсказку системы. */}
                                <input
                                    id="qr-access-code"
                                    ref={codeInputRef}
                                    value={accessCode}
                                    onChange={onCodeInput}
                                    disabled={granting}
                                    inputMode="numeric"
                                    autoComplete="one-time-code"
                                    maxLength={CHAT_ACCESS_CODE_DIGITS + 2}
                                    placeholder={'0'.repeat(CHAT_ACCESS_CODE_DIGITS)}
                                    aria-invalid={Boolean(codeError)}
                                    aria-describedby="qr-access-code-note"
                                    className={`${iosInput} text-center text-[22px] font-semibold tracking-[0.35em] tabular-nums placeholder:font-normal placeholder:tracking-[0.35em] placeholder:text-slate-300 ${
                                        codeError ? 'ring-2 ring-rose-400/70' : ''}`}
                                />
                                <p id="qr-access-code-note"
                                    className={`mt-2 px-1 text-[12.5px] leading-relaxed ${codeError ? 'text-rose-600' : 'text-slate-500'}`}>
                                    {/* Не пояснение к полю, а единственное, чего подтверждающий
                                        не знает сам: у кого спросить код. */}
                                    {codeError || `Отправлен главе отдела${candidate.codeSentTo ? `: ${candidate.codeSentTo}` : ''}`}
                                </p>
                                {candidate.canResend !== false && (
                                    <div className="mt-1 flex justify-center">
                                        <button type="button" onClick={resendCode}
                                            disabled={resending || granting || resendLeft > 0}
                                            className="inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-[13px] font-medium text-blue-600 transition hover:bg-blue-50 active:scale-[0.98] disabled:text-slate-400 disabled:hover:bg-transparent">
                                            {resending ? <Loader2 size={14} className="animate-spin" /> : <Send size={14} />}
                                            {resendLeft > 0
                                                ? `Отправить ещё раз через ${formatCountdown(resendLeft)}`
                                                : 'Отправить код ещё раз'}
                                        </button>
                                    </div>
                                )}
                            </div>
                        )}

                        {candidate.already_granted && (
                            <p className="rounded-xl bg-amber-50 px-3.5 py-2.5 text-[12.5px] leading-relaxed text-amber-700">
                                {chatCandidate
                                    ? 'Этой сессии доступ к чатам уже открыт — подтверждать нечего.'
                                    : candidate.phone_keep_hours
                                        ? `Этой сессии доступ уже открыт — подтверждение начнёт ${candidate.phone_keep_hours} ${hoursWord(candidate.phone_keep_hours)} заново.`
                                        : 'Этой сессии доступ уже открыт — подтверждение ничего не изменит.'}
                            </p>
                        )}
                    </div>
                )}
                </div>
            </IosModal>
        </div>
        </div>
    );

    if (!wideShell) return stage;
    return (
        <div className="mx-auto w-full max-w-[1800px] px-4 md:px-0" style={{ fontFamily: APPLE_FONT }}>
            {header}
            {stage}
        </div>
    );
};

export default QrAccessView;
