/* Статус строки «Журнала оценок»: подпись, цвет и метка ИИ.
 *
 * Оценка ИИ в качестве (SZOV-7) — строка журнала с пометкой ИИ. Если её переоценил человек
 * (переоценка по запросу, «Оценить» тот же разговор, «Моя оценка» → «учитывать в качестве»),
 * последняя версия уже его, но метка ИИ остаётся — владелец 03.12.2026: «когда супервайзер
 * делает переоценку оценки, которую сделала ИИ, метка ИИ исчезает — надо, чтобы оставалась».
 * Рядом с меткой — значок переоценки, балл и кто переоценил — в подсказке.
 *
 * Сервер: db/calls.get_call_evaluations (is_ai — балл сейчас от ИИ, ai_origin — в истории
 * оценки есть оценка ИИ, ai_score — её балл). Та же подпись в выгрузке «По группе» —
 * bot_schedule2._group_status («Оценён ИИ, переоценён»).
 */

export const journalStatusMeta = (call) => {
    if (call?.is_imported) return { label: 'Не оценён', tone: 'amber', aiReevaluated: false };
    if (call?.isDraft) return { label: 'Черновик', tone: 'blue', aiReevaluated: false };
    if (call?.isAi) return { label: 'Оценён ИИ', tone: 'green', aiReevaluated: false };
    if (call?.aiOrigin) return { label: 'Оценён ИИ', tone: 'green', aiReevaluated: true };
    return { label: 'Оценён', tone: 'green', aiReevaluated: false };
};

const scoreText = (value) => {
    if (value === null || value === undefined || value === '') return null;
    const n = Number(value);
    return Number.isFinite(n) ? String(Math.round(n)) : null;
};

/** Подсказка у метки переоценённой оценки ИИ: чей балл был и чей сейчас. */
export const aiReevaluationTooltip = ({ aiScore, evaluator, evaluatedAt, score } = {}) => {
    const ai = scoreText(aiScore);
    const now = scoreText(score);
    const who = [String(evaluator || '').trim(), String(evaluatedAt || '').trim()]
        .filter(Boolean)
        .join(', ');
    return [
        ai ? `Оценка ИИ — ${ai}` : 'Сначала оценил ИИ',
        `Переоценка${who ? `: ${who}` : ''}${now ? ` — ${now}` : ''}`,
    ].join('\n');
};
