/* ИИ-оценка звонка тренажёра по шкале отдела — то, что общее у окна «Разбор
 * звонка» учебного рабочего места (VoiceDesk) и у раздела «Тренажёр» с его
 * журналом (TrainerView).
 *
 * Оценку считает сервер в фоне тем же движком, что звонки линии в «ИИ-оценке»
 * (voice_trainer/qa.py): модель отвечает десятки секунд, поэтому окно разбора
 * открывается сразу, а оценку спрашивает, пока она «считается».
 */
import { useCallback, useEffect, useState } from 'react';

/* Вердикт критерия → знак и подпись. Цвет — только у того, что требует
   внимания: ошибка и недочёт. «Не применимо» и «ИИ не проверяет» — серым. */
export const QA_VERDICT = {
    Correct: { sign: '✓', label: 'выполнено', tone: 'ok' },
    Incorrect: { sign: '✕', label: 'ошибка', tone: 'bad' },
    Deficiency: { sign: '≈', label: 'недочёт', tone: 'mid' },
    'N/A': { sign: '—', label: 'не применимо', tone: 'muted' },
    Pending: { sign: '·', label: 'ИИ не проверяет', tone: 'muted' },
};

export const qaVerdict = (value) => QA_VERDICT[value] || QA_VERDICT.Pending;

/** Комментарий показываем там, где есть что исправлять: у ошибки и недочёта. */
export const qaShowsComment = (item) => ['Incorrect', 'Deficiency'].includes(item?.verdict)
    && Boolean(String(item?.comment || '').trim());

/** «по шкале «Основа» · СЗоВ» — какой шкалой оценено. */
const DEPARTMENT = { szov: 'СЗоВ', op: 'ОП', tez: 'Тез КЦ' };
export const qaScaleLabel = (qa) => {
    const scale = qa?.scale;
    if (!scale?.name) return '';
    const department = DEPARTMENT[scale.department] || '';
    return `по шкале «${scale.name}»${department ? ` · ${department}` : ''}`;
};

/** Счёт критериев для подписи: сколько с ошибкой и сколько с недочётом. */
export const qaTally = (qa) => {
    const items = qa?.criteria || [];
    return {
        bad: items.filter((item) => item.verdict === 'Incorrect').length,
        mid: items.filter((item) => item.verdict === 'Deficiency').length,
        critical: items.some((item) => item.critical && item.verdict === 'Incorrect'),
    };
};

/* Как часто спрашивать, пока оценка считается: сначала чаще (короткий звонок
   оценивается за 15-30 с), потом реже. Через ~6 минут перестаём — сервер к
   тому времени либо ответил, либо сам объявит оценку прерванной. */
export const QA_POLL_LIMIT = 70;
export const qaPollDelay = (attempt) => Math.min(6000, 2500 + attempt * 250);

/**
 * Оценка звонка с опросом, пока она считается.
 *
 * api       — (path, init) => Promise<json> раздела «Тренажёр»;
 * sessionId — номер сессии звонка (null — оценивать нечего);
 * initial   — что уже известно (ответ /finish или строка журнала).
 *
 * Возвращает { qa, retry }: retry запускает оценку заново (после сбоя).
 */
export const useTrainerQa = (api, sessionId, initial = null) => {
    const [qa, setQa] = useState(initial);
    const [round, setRound] = useState(0);

    useEffect(() => {
        if (!sessionId) return undefined;
        let alive = true;
        let timer = null;
        let attempt = 0;
        const tick = async () => {
            try {
                const data = await api(`/sessions/${sessionId}/qa`);
                if (!alive) return;
                setQa(data.qa || null);
                if (data.qa?.status !== 'pending') return;
            } catch {
                if (!alive) return;
                // Сбой сети — не сбой оценки: спрашиваем дальше.
            }
            attempt += 1;
            if (attempt < QA_POLL_LIMIT) timer = setTimeout(tick, qaPollDelay(attempt));
        };
        // Готовую оценку переспрашивать незачем — её уже принесли.
        if (round || !initial || initial.status === 'pending') tick();
        return () => { alive = false; clearTimeout(timer); };
        // initial — только стартовое значение: смена объекта не перезапускает опрос.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [api, sessionId, round]);

    const retry = useCallback(async () => {
        if (!sessionId) return;
        setQa((prev) => ({ ...(prev || {}), status: 'pending', error: null }));
        try {
            await api(`/sessions/${sessionId}/qa`, { method: 'POST' });
        } catch (error) {
            setQa((prev) => ({ ...(prev || {}), status: 'error', error: error.message }));
            return;
        }
        setRound((value) => value + 1);
    }, [api, sessionId]);

    return { qa, retry };
};
