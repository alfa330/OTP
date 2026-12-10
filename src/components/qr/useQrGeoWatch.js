import { createContext, useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { collectDeviceInfo } from '../../utils/deviceInfo';
import { distanceM } from './qrZones';

/*
 * Место сотрудника для зон доступа: пока доступ по QR открыт и человека проверяют по месту, браузер
 * раз в минуту сообщает серверу, где он (POST /api/qr-geo/fix). Решает сервер (qr_geo/gate.py):
 * свежая точка в зоне — разделы открыты; вне зоны — закрыты сразу, а дольше 30 секунд — закрывается
 * и сам QR.
 *
 * Место берётся ТОЛЬКО пока доступ открыт и только пока страница на экране: свернул приложение —
 * слежение остановлено (браузер всё равно не даёт место в фоне), вернулся — первая точка уходит сразу.
 * Маршрут не копится: сервер держит одну последнюю точку сессии.
 *
 * Разрешение браузера спрашивается по нажатию кнопки на экране раздела («Разрешить геопозицию»):
 * всплывший сам по себе системный вопрос люди чаще отклоняют, не прочитав.
 */

// Не чаще раза в 50 с, если человек стоит; после «вне зоны» — через 25 с, чтобы сервер быстрее понял,
// вернулся ли он. Сдвинулся на 40 м — сразу.
const SEND_GAP_MS = 50000;
const SEND_GAP_OUTSIDE_MS = 25000;
const MOVE_SEND_M = 40;
const HEARTBEAT_MS = 55000;
const POSITION_OPTIONS = { enableHighAccuracy: true, maximumAge: 15000, timeout: 30000 };

export const QrGeoContext = createContext(null);

const geoSupported = () => typeof navigator !== 'undefined' && Boolean(navigator.geolocation)
    && (typeof window === 'undefined' || window.isSecureContext !== false);

/**
 * enabled — доступ по QR открыт и место проверяется (статус /api/sensitive-access/status).
 * onResult(data) — ответ сервера на точку: { granted, qr_granted, geo, closed_now }.
 * Возвращает { permission, watching, error, request }: permission — 'unknown' | 'prompt' | 'granted' |
 * 'denied' | 'unsupported'; request() — спросить разрешение и начать (по нажатию кнопки).
 */
export default function useQrGeoWatch({ enabled, apiBaseUrl, withAccessTokenHeader, userId, onResult }) {
    const [permission, setPermission] = useState(() => (geoSupported() ? 'unknown' : 'unsupported'));
    const [watching, setWatching] = useState(false);
    const [error, setError] = useState('');
    const watchId = useRef(null);
    const heartbeat = useRef(null);
    const last = useRef({ at: 0, lat: null, lng: null, verdict: '' });
    const inFlight = useRef(false);
    const deviceSent = useRef(false);
    const live = useRef({ enabled, apiBaseUrl, withAccessTokenHeader, userId, onResult });
    live.current = { enabled, apiBaseUrl, withAccessTokenHeader, userId, onResult };

    const stop = useCallback(() => {
        if (watchId.current != null && typeof navigator !== 'undefined' && navigator.geolocation) {
            navigator.geolocation.clearWatch(watchId.current);
        }
        watchId.current = null;
        if (heartbeat.current) clearInterval(heartbeat.current);
        heartbeat.current = null;
        setWatching(false);
    }, []);

    const send = useCallback(async (coords, force = false) => {
        const now = Date.now();
        const prev = last.current;
        const moved = prev.lat == null ? Infinity : distanceM(prev.lat, prev.lng, coords.latitude, coords.longitude);
        const gap = prev.verdict === 'outside' ? SEND_GAP_OUTSIDE_MS : SEND_GAP_MS;
        if (!force && prev.at && now - prev.at < gap && moved < MOVE_SEND_M) return;
        if (inFlight.current) return;
        const { apiBaseUrl: base, withAccessTokenHeader: headers, userId: uid } = live.current;
        inFlight.current = true;
        last.current = { ...prev, at: now, lat: coords.latitude, lng: coords.longitude };
        try {
            const body = { lat: coords.latitude, lng: coords.longitude, accuracy: coords.accuracy };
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
            // Точка не дошла — следующая уйдёт по таймеру; держать её незачем.
            last.current.at = 0;
        } finally {
            inFlight.current = false;
        }
    }, []);

    const onPosition = useCallback((position, force = false) => {
        setPermission('granted');
        setError('');
        send(position.coords, force);
    }, [send]);

    const onError = useCallback((geoError) => {
        if (geoError?.code === 1) {
            setPermission('denied');
            stop();
            return;
        }
        setError(geoError?.code === 3 ? 'timeout' : 'unavailable');
    }, [stop]);

    const start = useCallback(() => {
        if (!geoSupported() || watchId.current != null) return;
        const geo = navigator.geolocation;
        setWatching(true);
        // Первая точка — сразу и с отправкой: экран раздела ждёт её, чтобы открыться.
        geo.getCurrentPosition((position) => onPosition(position, true), onError, POSITION_OPTIONS);
        watchId.current = geo.watchPosition((position) => onPosition(position), onError, POSITION_OPTIONS);
        // watchPosition молчит, пока человек стоит, — сердцебиение раз в минуту держит точку свежей.
        heartbeat.current = setInterval(() => {
            geo.getCurrentPosition((position) => onPosition(position, true), onError, POSITION_OPTIONS);
        }, HEARTBEAT_MS);
    }, [onPosition, onError]);

    // Разрешение: уже дано — начинаем сами; иначе ждём нажатия кнопки на экране раздела.
    useEffect(() => {
        if (!enabled) {
            stop();
            return undefined;
        }
        if (!geoSupported()) {
            setPermission('unsupported');
            return undefined;
        }
        let status = null;
        let cancelled = false;
        const apply = (state) => {
            if (cancelled) return;
            setPermission(state);
            if (state === 'granted') start();
            if (state === 'denied') stop();
        };
        const query = navigator.permissions?.query?.({ name: 'geolocation' });
        if (query && typeof query.then === 'function') {
            query.then((result) => {
                status = result;
                apply(result.state);
                result.onchange = () => apply(result.state);
            }).catch(() => apply('unknown'));
        } else {
            apply('unknown');
        }
        return () => {
            cancelled = true;
            if (status) status.onchange = null;
        };
    }, [enabled, start, stop]);

    // Страница ушла с экрана — слежение стоит; вернулась — сразу точка.
    useEffect(() => {
        if (!enabled) return undefined;
        const onVisibility = () => {
            if (document.visibilityState === 'hidden') {
                stop();
            } else if (permission === 'granted') {
                start();
            }
        };
        document.addEventListener('visibilitychange', onVisibility);
        return () => document.removeEventListener('visibilitychange', onVisibility);
    }, [enabled, permission, start, stop]);

    useEffect(() => () => stop(), [stop]);

    const request = useCallback(() => {
        if (!geoSupported()) {
            setPermission('unsupported');
            return;
        }
        start();
    }, [start]);

    return { permission, watching, error, request };
}
