/*
 * Адрес оценки в разделе «ИИ-оценка».
 *
 * Открытая карточка разговора жила только состоянием React: перезагрузка
 * возвращала к спискам, а показать коллеге «вот эту оценку» можно было лишь
 * словами «найди звонок 8930 из АТС». Теперь адрес повторяет открытую карточку:
 *
 *   ?view=ai_qa&eval=imported_call-8930   — звонок из АТС;
 *   ?view=ai_qa&eval=call-40812           — звонок журнала;
 *   ?view=ai_qa&eval=wz_episode-512       — переписка (c2d_snapshot, ca_episode — так же).
 *
 * Вид в ссылке обязателен: у звонков журнала, звонков из АТС и переписок свои,
 * независимые последовательности id, и голый номер открыл бы чужой разговор.
 * Отдел в ссылке не нужен: карточка сама говорит, чей разговор, и раздел
 * переключается на этот отдел (CallQaView). Права проверяет сервер, как у любой
 * карточки: чужой разговор по ссылке не откроется.
 *
 * Метку ставит и снимает раздел (CallQaView): открыл карточку — метка в адресе,
 * «Назад» — метки нет. Уход в другой раздел снимает её App.jsx (stripAiQaParams).
 * Метка принадлежит разделу, названному в адресе (`view`): входя сюда из меню,
 * раздел видит в строке ещё прежний `view` и чужих меток не читает.
 *
 * replaceState, а не pushState — как у чатов и «Оплаты счетов»: открытые
 * карточки — не история браузера.
 *
 * Переоценка из «Журнала оценок» (IC-361): кнопка «В ИИ-оценке» у строки, где
 * стоит оценка ИИ, ведёт сюда с меткой reeval=1 — ?view=ai_qa&eval=…&reeval=1.
 * Карточка открывается с включённым «Учитывать в качестве»: человек пришёл
 * переоценить, и оценка без него в журнал не ушла бы, а запрос на переоценку
 * так и висел бы невыполненным. Метка разовая — открытая карточка её снимает
 * (syncEvalLink), в скопированную ссылку она не попадает.
 */
import { stripTechnicalQueryParams } from '../../utils/urlHygiene.js';

export const AI_QA_VIEW = 'ai_qa';
export const APP_VIEW_QUERY_PARAM = 'view';
export const AI_QA_EVAL_QUERY_PARAM = 'eval';
export const AI_QA_REEVAL_QUERY_PARAM = 'reeval';
// Зеркало call_qa/config.py SUBJECT_KINDS — сверяет tests/ai_qa_eval_link.test.mjs.
export const AI_QA_SUBJECT_KINDS = ['call', 'imported_call', 'wz_episode', 'c2d_snapshot', 'ca_episode'];

/** Оценка в том виде, в каком живёт в адресе: «imported_call-8930». '' — цель битая. */
export const formatEvalTarget = (target) => {
    const subject = String(target?.subject || '').trim();
    const id = Number(target?.id);
    return AI_QA_SUBJECT_KINDS.includes(subject) && Number.isSafeInteger(id) && id > 0 ? `${subject}-${id}` : '';
};

/** Значение метки → { subject, id }. null — мусор, перехода нет. */
export const parseEvalTarget = (value) => {
    // В виде бывают цифры: c2d_snapshot — заявка Chat2Desk у СЗоВ.
    const match = String(value ?? '').trim().match(/^([a-z0-9_]+)-(\d{1,12})$/);
    if (!match || !AI_QA_SUBJECT_KINDS.includes(match[1])) return null;
    const id = Number(match[2]);
    return id > 0 ? { subject: match[1], id } : null;
};

/** Оценка из строки запроса — только если адрес раздела. reeval: true — пришли
 * переоценить из «Журнала оценок» (ключа нет, если метки нет). */
export const readEvalLink = (search) => {
    try {
        const params = new URLSearchParams(String(search ?? ''));
        if (params.get(APP_VIEW_QUERY_PARAM) !== AI_QA_VIEW) return null;
        const target = parseEvalTarget(params.get(AI_QA_EVAL_QUERY_PARAM));
        if (target && params.get(AI_QA_REEVAL_QUERY_PARAM) === '1') target.reeval = true;
        return target;
    } catch (error) {
        return null;
    }
};

/** Снять метки раздела. Возвращает тот же объект URL. */
export const stripAiQaParams = (url) => {
    url.searchParams.delete(AI_QA_EVAL_QUERY_PARAM);
    url.searchParams.delete(AI_QA_REEVAL_QUERY_PARAM);
    url.searchParams.delete(AI_QA_NT_QUERY_PARAM);
    url.searchParams.delete(AI_QA_NT_DAY_QUERY_PARAM);
    return url;
};

/* Вкладка «Маркетинг» (разбор нецелевых, IC-365): ссылка на разбор заявки из отбивки —
   ?view=ai_qa&nt=<id заявки Syntony>, на день — ?view=ai_qa&nt_day=2026-12-13. */
export const AI_QA_NT_QUERY_PARAM = 'nt';
export const AI_QA_NT_DAY_QUERY_PARAM = 'nt_day';
const NT_LEAD_RE = /^[A-Za-z0-9-]{6,64}$/;
const NT_DAY_RE = /^\d{4}-\d{2}-\d{2}$/;

/** { lead, day } из строки запроса раздела; null — меток нет. */
export const readNtLink = (search) => {
    try {
        const params = new URLSearchParams(String(search ?? ''));
        if (params.get(APP_VIEW_QUERY_PARAM) !== AI_QA_VIEW) return null;
        const lead = String(params.get(AI_QA_NT_QUERY_PARAM) || '').trim();
        const day = String(params.get(AI_QA_NT_DAY_QUERY_PARAM) || '').trim();
        const out = { lead: NT_LEAD_RE.test(lead) ? lead : null, day: NT_DAY_RE.test(day) ? day : null };
        return out.lead || out.day ? out : null;
    } catch (error) {
        return null;
    }
};

/** Открытый разбор или день «Маркетинга» — в адресную строку (как syncEvalLink). */
export const syncNtLink = ({ lead = null, day = null } = {}) => {
    if (typeof window === 'undefined') return;
    try {
        const url = new URL(window.location.href);
        if (url.searchParams.get(APP_VIEW_QUERY_PARAM) !== AI_QA_VIEW) return;
        if (lead && NT_LEAD_RE.test(lead)) url.searchParams.set(AI_QA_NT_QUERY_PARAM, lead);
        else url.searchParams.delete(AI_QA_NT_QUERY_PARAM);
        if (!lead && day && NT_DAY_RE.test(day)) url.searchParams.set(AI_QA_NT_DAY_QUERY_PARAM, day);
        else url.searchParams.delete(AI_QA_NT_DAY_QUERY_PARAM);
        const next = `${url.pathname}${url.search}${url.hash}`;
        const current = `${window.location.pathname}${window.location.search}${window.location.hash}`;
        if (next !== current) window.history.replaceState(window.history.state, '', next);
    } catch (error) {
        // адресная строка недоступна — не беда
    }
};

/** Ссылка на разбор заявки — копировать и отправлять. */
export const buildNtLink = (leadId, href = typeof window === 'undefined' ? '' : window.location.href) => {
    if (!leadId || !NT_LEAD_RE.test(String(leadId)) || !href) return '';
    try {
        const url = new URL(href);
        url.search = '';
        url.hash = '';
        url.searchParams.set(APP_VIEW_QUERY_PARAM, AI_QA_VIEW);
        url.searchParams.set(AI_QA_NT_QUERY_PARAM, String(leadId));
        return url.toString();
    } catch (error) {
        return '';
    }
};

/** Ссылка, которую копируют и отправляют: только раздел и оценка. Метки,
 * оставшиеся в адресе от входа и других разделов (task_id, ticket_id, фильтры),
 * в ней не нужны — ссылка из Telegram на обращение иначе уехала бы в рабочую
 * группу вместе с оценкой. Путь (база GitHub Pages) берётся из текущего адреса.
 * reeval — переход переоценить из «Журнала оценок», открытого отдельной вкладкой. */
export const buildEvalLink = (target, href = typeof window === 'undefined' ? '' : window.location.href,
                              { reeval = false } = {}) => {
    const value = formatEvalTarget(target);
    if (!value || !href) return '';
    try {
        const url = new URL(href);
        url.search = '';
        url.hash = '';
        url.searchParams.set(APP_VIEW_QUERY_PARAM, AI_QA_VIEW);
        url.searchParams.set(AI_QA_EVAL_QUERY_PARAM, value);
        if (reeval) url.searchParams.set(AI_QA_REEVAL_QUERY_PARAM, '1');
        return url.toString();
    } catch (error) {
        return '';
    }
};

/** Переход в раздел к оценке из другого раздела портала («Журнал оценок»): цель
 * пишется в адрес ДО смены раздела — раздел читает её один раз, при входе
 * (readEvalLink). Метки прежнего раздела снимет App.jsx (syncAppViewWithUrl).
 * false — цель битая или адресная строка недоступна: переходить некуда. */
export const writeEvalLink = (target, { reeval = false } = {}) => {
    if (typeof window === 'undefined') return false;
    const value = formatEvalTarget(target);
    if (!value) return false;
    try {
        const url = new URL(window.location.href);
        stripTechnicalQueryParams(url);
        url.searchParams.set(APP_VIEW_QUERY_PARAM, AI_QA_VIEW);
        url.searchParams.set(AI_QA_EVAL_QUERY_PARAM, value);
        if (reeval) url.searchParams.set(AI_QA_REEVAL_QUERY_PARAM, '1');
        else url.searchParams.delete(AI_QA_REEVAL_QUERY_PARAM);
        window.history.replaceState(window.history.state, '', `${url.pathname}${url.search}${url.hash}`);
        return true;
    } catch (error) {
        return false;
    }
};

/** Открытая карточка — в адресную строку; закрыли — метку убираем. Только пока
 * в строке адрес раздела: уход в другой раздел метку уже снял (App.jsx), и
 * вернуть её туда значило бы унести оценку в чужой адрес. Тот же адрес второй
 * раз не пишется: Safari разрешает не больше сотни replaceState за 30 секунд.
 * Метка переоценки разовая: её отработала открывшаяся карточка, и перезагрузка
 * не должна включать «Учитывать в качестве» второй раз. */
export const syncEvalLink = (target) => {
    if (typeof window === 'undefined') return;
    try {
        const url = new URL(window.location.href);
        if (url.searchParams.get(APP_VIEW_QUERY_PARAM) !== AI_QA_VIEW) return;
        stripTechnicalQueryParams(url);
        url.searchParams.delete(AI_QA_REEVAL_QUERY_PARAM);
        const value = formatEvalTarget(target);
        if (value) url.searchParams.set(AI_QA_EVAL_QUERY_PARAM, value);
        else url.searchParams.delete(AI_QA_EVAL_QUERY_PARAM);
        const next = `${url.pathname}${url.search}${url.hash}`;
        const current = `${window.location.pathname}${window.location.search}${window.location.hash}`;
        if (next !== current) window.history.replaceState(window.history.state, '', next);
    } catch (error) {
        // В урезанных браузерных контекстах адресная строка недоступна — не беда.
    }
};

/** Текст в буфер обмена. clipboard.writeText есть только в защищённом контексте
 * (и не во всех вебвью) — без запасного пути через execCommand кнопка там молча
 * ничего не делала бы. true — скопировано. */
export const copyText = async (text) => {
    if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
        try {
            await navigator.clipboard.writeText(text);
            return true;
        } catch (error) {
            // ниже — запасной путь
        }
    }
    if (typeof document === 'undefined') return false;
    const field = document.createElement('textarea');
    field.value = text;
    field.setAttribute('readonly', '');
    field.style.position = 'fixed';
    field.style.opacity = '0';
    document.body.appendChild(field);
    field.select();
    let copied = false;
    try { copied = document.execCommand('copy'); } catch (error) { copied = false; }
    document.body.removeChild(field);
    return copied;
};
