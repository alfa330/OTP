import React, { useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { Loader2, Play, RotateCcw, Square, X } from 'lucide-react';

import { IosModal } from '../ui/ios';
import { hms, prettyPhone, shortDay, shortTime } from './touchMeta';
import {
    BROKEN_TEXT, brokenLinkStep, GIVE_UP_AFTER_MS, GIVE_UP_TEXT, pollDelay, pollErrorIsFinal,
    requestErrorText, waitingText,
} from './recordingRules';

/* Запись звонка в «Касаниях»: нажал — слушаешь тут же, под строкой.
 *
 * 15.12.2026, отдел продаж: «при нажатии на звонок для прослушивания запись не открывается на
 * сайте http://192.168.88.251/». Раньше кнопка была ссылкой на саму АТС — она открывалась только
 * из офиса, а с переездом АТС в облако 11.12 умерла совсем. Теперь запись забирает портал:
 * нажатие заказывает файл, он доезжает за несколько секунд и играет здесь. Второй раз та же
 * запись открывается сразу.
 *
 * Открыта всегда одна запись: вторая закрывает первую, и два разговора разом не звучат.
 */

export function useCallRecording({ apiBaseUrl, headers }) {
    const url = `${apiBaseUrl}/api/cdr/recording`;
    const [current, setCurrent] = useState(null);
    /* Номер захода: ответ на прежний звонок, пришедший после того, как открыли другой или
       закрыли плеер, на экран не идёт. */
    const run = useRef(0);
    const timer = useRef(null);

    const stop = useCallback(() => {
        run.current += 1;
        clearTimeout(timer.current);
    }, []);
    useEffect(() => stop, [stop]);

    const open = useCallback((linkedid, { again = false, resumeAt = 0 } = {}) => {
        stop();
        const mine = run.current;
        const started = Date.now();
        const update = (patch) => {
            if (run.current === mine) setCurrent((prev) => ({ ...prev, ...patch }));
        };
        const fail = (message) => update({ state: 'failed', message });

        const settle = (data) => {
            if (run.current !== mine) return;
            const call = data.call ? { call: data.call } : {};
            if (data.state !== 'waiting') {
                update({ ...call, state: data.state, url: data.url || '', message: data.message || '', at: Date.now() });
                return;
            }
            const elapsed = Date.now() - started;
            if (elapsed > GIVE_UP_AFTER_MS) { fail(GIVE_UP_TEXT); return; }
            update({ ...call, message: waitingText({ elapsed, offline: data.bridge_connected === false }) });
            timer.current = setTimeout(() => ask(data.id), pollDelay(elapsed));
        };
        const ask = (id) => {
            axios.get(`${url}/${id}`, { headers: headers() })
                .then((response) => settle(response.data))
                .catch((error) => {
                    if (pollErrorIsFinal(error)) fail(requestErrorText(error));
                    // Сеть моргнула или портал перезапускается — заказ при этом жив, ждём дальше.
                    else settle({ id, state: 'waiting' });
                });
        };

        setCurrent((prev) => ({
            linkedid, state: 'waiting', url: '', message: waitingText(), resumeAt, refetched: again,
            call: prev?.linkedid === linkedid ? prev.call : null,
        }));
        axios.post(url, { linkedid, again }, { headers: headers() })
            .then((response) => settle(response.data))
            .catch((error) => fail(requestErrorText(error)));
    }, [headers, stop, url]);

    const close = useCallback(() => {
        stop();
        setCurrent(null);
    }, [stop]);

    /* Плеер не открыл ссылку: вышел срок — берём новую и продолжаем с той же секунды; файла в
       облаке нет — забираем с АТС ещё раз, но один раз. */
    const broken = useCallback((resumeAt) => {
        if (current?.state !== 'ready') return;
        const step = brokenLinkStep(current);
        if (step === 'fail') {
            setCurrent((prev) => (prev ? { ...prev, state: 'failed', message: BROKEN_TEXT } : prev));
        } else {
            open(current.linkedid, { again: step === 'refetch', resumeAt });
        }
    }, [current, open]);

    const retry = useCallback(() => {
        if (current) open(current.linkedid, { again: true });
    }, [current, open]);

    return { current, open, close, broken, retry };
}

/* Кнопка в строке звонка. Записи нет (разговора не было) — нет и кнопки: нажимать было бы незачем. */
export function RecordingButton({ touch, recording, small = false, className = '' }) {
    if (!touch.has_recording || !recording) return null;
    const active = recording.current?.linkedid === touch.linkedid;
    const loading = active && recording.current.state === 'waiting';
    const label = active ? 'Закрыть запись' : 'Слушать запись разговора';
    return (
        <button type="button" aria-label={label} title={label} aria-expanded={active}
                onClick={(event) => {
                    event.stopPropagation();
                    if (active) recording.close();
                    else recording.open(touch.linkedid);
                }}
                className={`inline-grid ${small ? 'h-7 w-7' : 'h-8 w-8'} shrink-0 place-items-center rounded-full transition active:scale-95 ${
                    active ? 'bg-blue-600 text-white hover:bg-blue-700' : 'bg-slate-100 text-slate-600 hover:bg-slate-200'} ${className}`}>
            {loading ? <Loader2 size={small ? 12 : 14} className="animate-spin" />
                : active ? <Square size={small ? 9 : 11} className="fill-current" />
                    : <Play size={small ? 12 : 14} className="translate-x-[1px] fill-current" />}
        </button>
    );
}

const WIDE_SCREEN = '(min-width: 768px)';   // md: в Tailwind — та же граница, что у таблицы

const useWideScreen = () => {
    const [wide, setWide] = useState(() => (
        typeof window === 'undefined' || !window.matchMedia || window.matchMedia(WIDE_SCREEN).matches));
    useEffect(() => {
        const query = window.matchMedia?.(WIDE_SCREEN);
        if (!query) return undefined;
        const onChange = () => setWide(query.matches);
        // addListener — Safari старше 14, как в common/useIsMobileShell.js. Тот хук сам не годится:
        // у телефонной оболочки граница своя, а здесь нужна ровно та, что прячет таблицу.
        if (query.addEventListener) query.addEventListener('change', onChange);
        else query.addListener?.(onChange);
        return () => {
            if (query.removeEventListener) query.removeEventListener('change', onChange);
            else query.removeListener?.(onChange);
        };
    }, []);
    return wide;
};

/* Плеер или то, почему его пока нет. Рисуется там, где открыли: под строкой таблицы, в карточке
   телефона, под звонком сделки или в окне по ссылке из файла.

   on — в какой разметке он стоит: 'wide' — таблица, 'narrow' — карточки телефона. Обе лежат на
   странице сразу, одну прячет CSS, а спрятанный <audio autoPlay> всё равно звучит: запись играла
   бы дважды, с эхом. Поэтому плеер есть только в той, что видна. */
export function RecordingPlayer({ recording, onClose, on = '', className = '' }) {
    const audio = useRef(null);
    const wide = useWideScreen();
    const current = recording?.current;
    if (!current || (on && (on === 'wide') !== wide)) return null;
    const failed = current.state === 'failed';

    const restore = () => {
        // Ссылку сменили посреди прослушивания — продолжаем с той же секунды.
        if (current.resumeAt > 0 && audio.current) {
            try { audio.current.currentTime = current.resumeAt; } catch { /* позиция вне записи */ }
        }
    };

    return (
        <div className={`flex min-h-9 flex-wrap items-center gap-x-3 gap-y-2 ${className}`} onClick={(event) => event.stopPropagation()}>
            {current.state === 'ready' ? (
                // autoPlay: запись попросили нажатием — второе нажатие «▶» было бы лишним.
                <audio ref={audio} controls autoPlay preload="auto" src={current.url} aria-label="Запись разговора"
                       className="h-9 w-full min-w-0 max-w-2xl flex-1" onLoadedMetadata={restore}
                       onError={() => recording.broken(audio.current?.currentTime || 0)} />
            ) : (
                <span role="status" className={`inline-flex min-w-0 items-center gap-2 text-[13px] ${
                    current.state === 'waiting' ? 'text-slate-500' : 'text-slate-700'}`}>
                    {current.state === 'waiting' ? <Loader2 size={14} className="shrink-0 animate-spin text-blue-500" /> : null}
                    {current.message}
                </span>
            )}
            {failed ? (
                <button type="button" onClick={recording.retry}
                        className="inline-flex shrink-0 items-center gap-1.5 rounded-full bg-slate-100 px-3 py-1.5 text-[12.5px] font-medium text-slate-700 transition hover:bg-slate-200 active:scale-[0.98]">
                    <RotateCcw size={13} /> Повторить
                </button>
            ) : null}
            {onClose ? (
                <button type="button" onClick={onClose} aria-label="Закрыть запись" title="Закрыть запись"
                        className="grid h-8 w-8 shrink-0 place-items-center rounded-full text-slate-400 transition hover:bg-slate-100 hover:text-slate-700">
                    <X size={15} />
                </button>
            ) : null}
        </div>
    );
}

/* Запись по ссылке из файла Excel (?view=touches&rec=…): звонка может не быть в таблице на экране,
   поэтому окно называет его само. */
export function RecordingModal({ recording, onClose }) {
    const current = recording?.current;
    // Пока окно уезжает, подпись звонка остаётся на месте, а плеер уже замолчал.
    const last = useRef(null);
    if (current) last.current = current.call;
    const call = last.current;
    return (
        <IosModal open={Boolean(current)} onClose={onClose} title="Запись разговора" maxWidth="max-w-xl"
                  subtitle={call ? `${prettyPhone(call.phone)} · ${shortDay(call.started_at)} ${shortTime(call.started_at)}` : undefined}>
            <div className="space-y-3">
                {call ? (
                    <p className="text-[13px] text-slate-600">
                        {[call.call_type, call.operator || 'Без оператора', call.ext ? `вн. ${call.ext}` : '',
                          call.talk_seconds > 0 ? hms(call.talk_seconds) : ''].filter(Boolean).join(' · ')}
                    </p>
                ) : null}
                <RecordingPlayer recording={recording} />
            </div>
        </IosModal>
    );
}
