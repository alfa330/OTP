import { useCallback, useEffect, useRef, useState } from 'react';

/*
 * Где сейчас входящая линия СЗоВ — в Oktell или на FreePBX (перенос 12.2026). Решает сервер
 * (/api/szov_line/state): линия на станции, как только там пошли звонки. «Табло СЗоВ» открывается
 * по этому ответу, а стена в зале, открытая до переноса, переключается сама — без обновления
 * страницы. Второй источник можно посмотреть вручную: выбор живёт, пока открыт раздел.
 *
 * Когда Oktell выключат, этот модуль и прежний экран «Линии» удаляются вместе.
 */

export const LINE_SOURCES = [
    { key: 'station', label: 'FreePBX', hint: 'Звонки станции и статусы iCORE Phone' },
    { key: 'oktell', label: 'Oktell', hint: 'Прежнее табло — по данным Oktell' },
];

export const LINE_STATE_PATH = '/api/szov_line/state';
export const LINE_STATE_POLL_MS = 60000;

/** Что показывать: выбранное руками, иначе по ответу сервера; ответа ещё нет — null. Сбой — Oktell:
 *  прежнее табло работает и без станции. */
export const lineSourceOf = (picked, station) => {
    if (picked) return picked;
    if (station === null) return null;
    return station ? 'station' : 'oktell';
};

export const useSzovLineSource = ({ apiBaseUrl, withAccessTokenHeader }) => {
    const [station, setStation] = useState(null);
    const [picked, setPicked] = useState(null);
    const headersRef = useRef(withAccessTokenHeader);
    headersRef.current = withAccessTokenHeader;

    // Переехавшая линия назад сама не возвращается: дальше спрашивать незачем.
    const settled = station === true;
    useEffect(() => {
        if (!apiBaseUrl || settled) return undefined;
        let alive = true;
        const ask = async () => {
            try {
                const build = headersRef.current;
                const response = await fetch(`${apiBaseUrl}${LINE_STATE_PATH}`, {
                    headers: build ? build({ Accept: 'application/json' }) : { Accept: 'application/json' },
                    credentials: 'include',
                });
                const body = await response.json().catch(() => ({}));
                if (!response.ok) throw new Error(body?.error || `Сервер ответил ${response.status}`);
                if (alive) setStation(Boolean(body?.station));
            } catch (error) {
                if (alive) setStation((known) => (known === null ? false : known));
            }
        };
        ask();
        const timer = window.setInterval(() => {
            if (document.visibilityState !== 'hidden') ask();
        }, LINE_STATE_POLL_MS);
        return () => {
            alive = false;
            window.clearInterval(timer);
        };
    }, [apiBaseUrl, settled]);

    const pick = useCallback((next) => setPicked(next), []);
    return { source: lineSourceOf(picked, station), pick };
};
