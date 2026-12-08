/* «В ИИ-оценке» — из «Журнала оценок» к разговору в разделе «ИИ-оценка» (задача IC-361).
 *
 * Постановка (СВ СЗоВ, 07.12.2026): «При отправке звонка на переоценку должна быть
 * возможность сразу перейти к нему в разделе «ИИ-оценка» и выставить новую оценку, без
 * необходимости вручную искать этот звонок».
 *
 * Строка журнала, где сейчас стоит оценка ИИ (SZOV-7), знает свой разговор:
 * calls.ai_subject_kind / ai_subject_id — звонок из АТС или переписка. Кнопка ведёт на
 * ?view=ai_qa&eval=<вид>-<id>&reeval=1 (evalLink.js): карточка открывается сама, с
 * включённым «Учитывать в качестве», и сохранённая там оценка ложится переоценкой строки
 * ИИ — как «Переоценить» в журнале (запрос на переоценку становится «Переоценено»).
 *
 * Кнопка стоит там, где переоценка доступна: в строке журнала — рядом с «Переоценить»
 * (СВ — по одобренному запросу, админ и глава отдела — всегда), в «Журнале запросов» —
 * у одобренного, ещё не выполненного запроса. И только тем, кому открыт раздел
 * «ИИ-оценка» (флаг ai_qa_access присылает портал): иначе кнопка вела бы в закрытый
 * раздел. Строку, которую человек уже переоценил, переоценивают в самом журнале.
 *
 * Журнал живёт во фрейме портала: раздел меняет портал (сообщение OPEN_AI_QA_MESSAGE,
 * App.jsx). Журнал, открытый отдельной вкладкой, уходит в портал по ссылке.
 */
import { buildEvalLink, formatEvalTarget } from '../components/call_qa/evalLink.js';

export const OPEN_AI_QA_MESSAGE = 'CALL_EVALUATION_OPEN_AI_QA';

/** Разговор «ИИ-оценки» по строке журнала или запросу: { subject, id } или null.
 * Только пока балл строки — оценка ИИ (is_ai): сервер отдаёт вид и номер разговора
 * только у таких строк. */
export const aiQaTargetOf = (row) => {
    if (!row || !row.is_ai) return null;
    const target = { subject: String(row.ai_subject_kind || ''), id: Number(row.ai_subject_id) };
    return formatEvalTarget(target) ? target : null;
};

/** Кнопка в «Журнале запросов»: запрос одобрен, а переоценки ещё нет. */
export const requestAwaitsAiQaReevaluation = (request) => Boolean(
    request?.sv_request_approved && !request?.sv_request_rejected && !request?.correction_call_id
);

/** Перейти к разговору в «ИИ-оценке». Во фрейме портала — просьбой к порталу, в
 * отдельной вкладке журнала — ссылкой на портал (он лежит в той же папке, что и
 * call_evaluation.html). false — перейти не к чему. */
export const openInAiQa = (target, win = typeof window === 'undefined' ? null : window) => {
    if (!win || !formatEvalTarget(target)) return false;
    try {
        if (win.parent && win.parent !== win) {
            win.parent.postMessage({ type: OPEN_AI_QA_MESSAGE, subject: target.subject, id: target.id },
                win.location.origin);
            return true;
        }
        const link = buildEvalLink(target, new URL('./', win.location.href).href, { reeval: true });
        if (!link) return false;
        win.location.assign(link);
        return true;
    } catch (error) {
        return false;
    }
};
