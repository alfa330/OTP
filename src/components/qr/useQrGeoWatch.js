import { createContext, useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { collectDeviceInfo } from '../../utils/deviceInfo';
import { beatDelay, shouldSendFix } from './qrGeoGate';

/*
 * Место сотрудника для зон доступа: пока доступ по QR открыт и человека проверяют по месту, браузер
 * сообщает серверу, где он (POST /api/qr-geo/fix). Решает сервер (qr_geo/gate.py): свежая точка в зоне —
 * разделы открыты; вне зоны — закрыты сразу, а дольше 30 секунд — закрывается и сам QR.
 *
 * ВСЁ САМО, БЕЗ ПЕРЕЗАГРУЗКИ (владелец 10.12.2026: «каждый раз перезагружать нужно чтобы открыть раздел… кюар
 * доступ открывается, далее уже открывается доступ к гео и… открыть раздел сам»):
 *   - QR подтвердили — браузер сразу спрашивает разрешение на геопозицию (без лишней кнопки); кнопка на экране
 *     раздела остаётся запасной — если вопрос закрыли или разрешение включили в настройках;
 *   - пока «в зоне» не подтверждено, точки уходят часто (qrGeoGate.FIX_TIMING), первая — свежая, без кэша
 *     браузера: грубая первая точка телефона уточняется за секунды, и раздел открывается сразу, а не через
 *     минуту; после подтверждения — раз в минуту;
 *   - вернулись на страницу (в том числе из настроек телефона, где включили геопозицию) — разрешение
 *     перечитывается и точка уходит сразу.
 *
 * Место берётся ТОЛЬКО пока доступ открыт и только пока страница на экране. Маршрут не копится: сервер держит
 * одну последнюю точку сессии.
 */

export const QrGeoContext = createContext(null);

const FIRST_FIX = { enableHighAccuracy: true, maximumAge: 0, timeout: 30000 };
const WATCH = { enableHighAccuracy: true, maximumAge: 5000, timeout: 30000 };

const geoSupported = () => typeof navigator !== 'undefined' && Boolean(navigator.geolocation)
    && (typeof window === 'undefined' || window.isSecureContext !== false);

const queryPermission = async () => {
    try {
        const status = await navigator.permissions?.query?.({ name: 'geolocation' });
        return status || null;
    } catch (error) {
        return null;
    }
};

/**
 * enabled — доступ по QR открыт и место проверяется (статус /api/sensitive-access/status).
 * onResult(data) — ответ сервера на точку: { granted, qr_granted, geo, closed_now }.
 * Возвращает { permission, watching, error, request }: permission — 'unknown' | 'prompt' | 'granted' |
 * 'denied' | 'unsupported'; request() — спросить разрешение ещё раз и начать (кнопка на экране раздела).
 */
export default function useQrGeoWatch({ enabled, apiBaseUrl, withAccessTokenHeader, userId, onResult }) {
    const [permission, setPermission] = useState(() => (geoSupported() ? 'unknown' : 'unsupported'));
    const [watching, setWatching] = useState(false);
    const [error, setError] = useState('');
    const watchId = useRef(null);
    const beat = useRef(null);
    const last = useRef({ at: 0, lat: null, lng: null, accuracy: null, verdict: '' });
    const inFlight = useRef(null);
    const deviceSent = useRef(false);
    const live = useRef({ enabled, apiBaseUrl, withAccessTokenHeader, userId, onResult });
    live.current = { enabled, apiBaseUrl, withAccessTokenHeader, userId, onResult };

    const stop = useCallback(() => {
        if (watchId.current != null && typeof navigator !== 'undefined' && navigator.geolocation) {
            navigator.geolocation.clearWatch(watchId.current);
        }
        watchId.current = null;
        if (beat.current) clearTimeout(beat.current);
        beat.current = null;
        setWatching(false);
    }, []);

    const send = useCallback(async (coords, force = false) => {
        const fix = { lat: coords.latitude, lng: coords.longitude, accuracy: coords.accuracy };
        const now = Date.now();
        if (!shouldSendFix(last.current, fix, now, force)) return;
        // Точка в пути — следующая подождёт ответа: иначе две отправки обгоняли бы друг друга.
        if (inFlight.current) {
            inFlight.current.pending = coords;
            return;
        }
        const { apiBaseUrl: base, withAccessTokenHeader: headers, userId: uid } = live.current;
        inFlight.current = { pending: null };
        last.current = { ...last.current, at: now, lat: fix.lat, lng: fix.lng, accuracy: fix.accuracy };
        try {
            const body = { lat: fix.lat, lng: fix.lng, accuracy: fix.accuracy };
            if (!deviceSent.current) {
                const device = await collectDeviceInfo();
                if (device) body.device = device;
            }
            const { data } = await axios.post(`${base}/api/qr-geo/fix`, body, {
                withCredentials: true,
                headers: headers({ 'X-User-Id': uid }),
            });
            deviceSent.current = true;
            last.current.verdict = data?.geo?.state?.verdict || '';
            if (live.current.enabled) live.current.onResult?.(data);
        } catch (requestError) {
            // Точка не дошла — следующая уйдёт без задержки.
            last.current.at = 0;
        } finally {
            const pending = inFlight.current?.pending;
            inFlight.current = null;
            if (pending && live.current.enabled) send(pending);
        }
    }, []);

    const onPosition = useCallback((position, force = false) => {
        setPermission('granted');
        setError('');
        send(position.coords, force);
    }, [send]);

    const onError = useCallback(async (geoError) => {
        if (geoError?.code === 1) {
            // Вопрос закрыли, не ответив, — разрешение всё ещё «спросить»: на экране кнопка «Разрешить».
            // Запретили — «запрещено» и подсказка, где включить.
            const status = await queryPermission();
            setPermission(status?.state === 'prompt' ? 'prompt' : 'denied');
            stop();
            return;
        }
        setError(geoError?.code === 3 ? 'timeout' : 'unavailable');
    }, [stop]);

    /* Сердцебиение: watchPosition молчит, пока человек стоит, — переспрашиваем сами. Пока «в зоне» не
       подтверждено — часто, подтверждено — раз в минуту (beatDelay по последнему вердикту). */
    const scheduleBeat = useCallback(() => {
        if (beat.current) clearTimeout(beat.current);
        beat.current = setTimeout(() => {
            beat.current = null;
            if (watchId.current == null) return;
            navigator.geolocation.getCurrentPosition(
                (position) => onPosition(position, true), onError,
                last.current.verdict === 'inside' ? WATCH : FIRST_FIX,
            );
            scheduleBeat();
        }, beatDelay(last.current.verdict));
    }, [onPosition, onError]);

    const start = useCallback(() => {
        if (!geoSupported() || watchId.current != null) return;
        const geo = navigator.geolocation;
        setWatching(true);
        // Первая точка — сразу, свежая (без кэша браузера) и с отправкой: экран раздела ждёт её.
        geo.getCurrentPosition((position) => onPosition(position, true), onError, FIRST_FIX);
        watchId.current = geo.watchPosition((position) => onPosition(position), onError, WATCH);
        scheduleBeat();
    }, [onPosition, onError, scheduleBeat]);

    /* QR открыли — спрашиваем геопозицию сразу. Запрещено — ждём: подсказка и кнопка «Проверить снова». */
    const resume = useCallback(async () => {
        if (!geoSupported()) {
            setPermission('unsupported');
            return;
        }
        const status = await queryPermission();
        const state = status?.state || 'unknown';
        if (!live.current.enabled) return;
        if (state === 'denied') {
            setPermission('denied');
            stop();
            return;
        }
        setPermission(state);
        start();
    }, [start, stop]);

    useEffect(() => {
        if (!enabled) {
            stop();
            return undefined;
        }
        let status = null;
        let cancelled = false;
        resume();
        // Разрешение поменяли в адресной строке, пока страница открыта, — подхватываем без перезагрузки.
        queryPermission().then((result) => {
            if (cancelled || !result) return;
            status = result;
            result.onchange = () => {
                if (result.state === 'granted' || result.state === 'prompt') resume();
                else {
                    setPermission('denied');
                    stop();
                }
            };
        });
        return () => {
            cancelled = true;
            if (status) status.onchange = null;
        };
    }, [enabled, resume, stop]);

    // Страница ушла с экрана — слежение стоит; вернулась (в том числе из настроек телефона) — сразу точка.
    useEffect(() => {
        if (!enabled) return undefined;
        const onVisibility = () => {
            if (document.visibilityState === 'hidden') stop();
            else resume();
        };
        document.addEventListener('visibilitychange', onVisibility);
        return () => document.removeEventListener('visibilitychange', onVisibility);
    }, [enabled, resume, stop]);

    useEffect(() => () => stop(), [stop]);

    const request = useCallback(() => {
        if (!geoSupported()) {
            setPermission('unsupported');
            return;
        }
        // Кнопка — жест пользователя: браузер покажет вопрос, даже если раньше его закрыли.
        stop();
        start();
    }, [start, stop]);

    return { permission, watching, error, request };
}
