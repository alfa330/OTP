/* Фото в переписке запроса (владелец, 18.12.2026: «чтобы они были видны без самого нажатия дополнительного,
 * при нажатии открывается модальное окно»).
 *
 * Фото видно сразу: превью в плашке сообщения, несколько фото подряд — альбомом-сеткой. Ссылки на наши фото
 * сервер присылает вместе с перепиской (file.url — временная ссылка хранилища, одним ответом на всю нить);
 * фото из Telegram (его у нас нет) дозапрашивается само. Место под превью держится по размерам фото, пока оно
 * грузится, — переписка не прыгает; появляется фото мягким проявлением.
 *
 * Нажатие — просмотр на весь экран (общий IosLightbox портала): листание всех фото нити стрелками и клавишами,
 * «Скачать», Esc. Ссылки, однажды полученные, не меняются при опросе нити: фото не перезагружается каждые 15 с.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { IosLightbox } from '../ui/ios';
import { startFileDownload } from '../../utils/fileDownload';
import { resolveRequestFile } from './cardsApi';
import { albumColumns, fitPhoto, threadPhotos } from './requestThread';

/** {urls: Map(id строки → ссылка), refresh(id)} — ссылки на фото нити: присланные сервером и дозапрошенные. */
export function usePhotoUrls(api, requestId, messages) {
    const [urls, setUrls] = useState(() => new Map());
    const known = useRef(new Map());
    const pending = useRef(new Set());
    const revokes = useRef([]);
    const latest = useRef(messages);
    latest.current = messages;

    useEffect(() => () => {
        revokes.current.forEach((revoke) => revoke());
        revokes.current = [];
    }, []);

    useEffect(() => {
        let changed = false;
        threadPhotos(messages).forEach((message) => {
            if (known.current.has(message.id) || pending.current.has(message.id)) return;
            if (message.file.url) {
                known.current.set(message.id, message.file.url);
                changed = true;
                return;
            }
            pending.current.add(message.id);
            resolveRequestFile(api, requestId, message.id).then((found) => {
                revokes.current.push(found.revoke);
                known.current.set(message.id, found.url);
                setUrls(new Map(known.current));
            }).catch(() => {}).finally(() => pending.current.delete(message.id));
        });
        if (changed) setUrls(new Map(known.current));
    }, [api, requestId, messages]);

    // Временная ссылка истекла (окно открыто дольше часа) — берём свежую из последнего ответа сервера.
    const refresh = useCallback((id) => {
        const fresh = (latest.current || []).find((message) => message.id === id)?.file?.url;
        if (fresh && fresh !== known.current.get(id)) {
            known.current.set(id, fresh);
            setUrls(new Map(known.current));
        }
    }, []);
    return { urls, refresh };
}

/* Превью одного фото: серая подложка с мягким мерцанием, пока фото грузится, потом фото проявляется. */
export function PhotoTile({ message, url, onOpen, onError, style = undefined, className = '' }) {
    const [loaded, setLoaded] = useState(false);
    const name = message.file?.name || 'Фото';
    return (
        <button type="button" onClick={() => onOpen(message.id)} title={name} aria-label={`Открыть фото «${name}»`}
                data-photo={message.id}
                className={`group relative block overflow-hidden rounded-[14px] bg-slate-200/70 outline-none ring-blue-400/70 transition active:scale-[0.985] focus-visible:ring-2 ${className}`}
                style={style}>
            {!loaded && <span aria-hidden="true" className="absolute inset-0 animate-pulse bg-gradient-to-br from-slate-200/80 to-slate-100" />}
            {url && (
                <img src={url} alt={name} loading="lazy" decoding="async" draggable={false}
                     onLoad={() => setLoaded(true)} onError={() => onError?.(message.id)}
                     className={`h-full w-full object-cover transition-[opacity,transform] duration-300 ease-[cubic-bezier(0.32,0.72,0,1)] group-hover:scale-[1.03] ${loaded ? 'opacity-100' : 'opacity-0'}`} />
            )}
        </button>
    );
}

/* Одно фото — по своим пропорциям; несколько подряд — сеткой квадратов, как альбом в «Сообщениях». maxWidth —
   потолок ширины: два и четыре фото — сеткой 2×, три и больше — по три в ряд, чтобы квадрат не мельчал. */
export function PhotoAlbum({ messages, urls, onOpen, onError, maxWidth = 360 }) {
    if (messages.length === 1) {
        const [only] = messages;
        const size = fitPhoto(only.file?.width, only.file?.height, Math.min(maxWidth, 320), 280);
        return <PhotoTile message={only} url={urls.get(only.id)} onOpen={onOpen} onError={onError} style={size} />;
    }
    const columns = albumColumns(messages.length);
    const width = Math.min(maxWidth, columns === 2 ? 320 : 360);
    return (
        <div className="grid gap-1" style={{ width, gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}>
            {messages.map((message) => (
                <PhotoTile key={message.id} message={message} url={urls.get(message.id)} onOpen={onOpen} onError={onError}
                           className="aspect-square w-full" />
            ))}
        </div>
    );
}

/* «Скачать» в просмотре: наш файл — ссылкой хранилища, которая отдаёт его файлом; фото из Telegram — тем,
   что сервер прислал. */
export async function downloadRequestPhoto(api, requestId, message) {
    const { data, headers } = await api.requestFileJson(requestId, message.id, { download: 1 });
    const type = String(headers?.['content-type'] || data?.type || '');
    if (type.includes('application/json')) {
        startFileDownload(JSON.parse(await data.text()).url);
        return;
    }
    const href = URL.createObjectURL(data);
    const link = document.createElement('a');
    link.href = href;
    link.download = message.file?.name || 'photo';
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(href), 60000);
}

/* Просмотр фото нити на весь экран: листание всех фото по порядку, счётчик «2 из 5», «Скачать», Esc. */
export function PhotoViewer({ api, requestId, photos, openId, urls, onClose, onOpen, onError }) {
    const index = useMemo(() => photos.findIndex((message) => message.id === openId), [photos, openId]);
    if (index < 0) return null;
    const current = photos[index];
    const step = (delta) => {
        const next = photos[index + delta];
        if (next) onOpen(next.id);
    };
    return (
        <IosLightbox url={urls.get(current.id) || ''} alt={current.file?.name || 'Фото'} onClose={onClose}
                     onPrev={index > 0 ? () => step(-1) : undefined}
                     onNext={index < photos.length - 1 ? () => step(1) : undefined}
                     counter={photos.length > 1 ? `${index + 1} из ${photos.length}` : ''}
                     onError={() => onError?.(current.id)}
                     onDownload={() => { downloadRequestPhoto(api, requestId, current).catch(() => onError?.(current.id)); }} />
    );
}
