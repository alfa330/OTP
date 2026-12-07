/*
 * «Нелинейные вакансии» (владелец 07.12.2026) — чистая логика экрана: подписи, ссылки, сводки строк, тела форм.
 * Правила пути кандидата и числа отчёта считает сервер (hiring/nonlinear.py) — здесь только то, что нужно нарисовать.
 * Проверяется node-тестом tests/hiring_nonlinear_meta.test.mjs.
 */

export const NL_TAB = 'nonlinear';
/* Ссылки iCORE на вакансию и резюме (владелец 07.12.2026: «У каждой вакансии и у каждого резюме должна быть ссылка»).
   Имена меток — те же, что у сервера (nonlinear.VACANCY_PARAM / RESUME_PARAM). */
export const NL_VACANCY_PARAM = 'nl_vacancy';
export const NL_RESUME_PARAM = 'nl_resume';

export const idFromSearch = (search, param) => {
    try {
        const value = new URLSearchParams(search || '').get(param);
        return value && /^\d{1,9}$/.test(value) ? Number(value) : null;
    } catch (error) {
        return null;
    }
};

const base = (origin) => String(origin || '').replace(/\/+$/, '');
export const vacancyLink = (origin, id) => `${base(origin)}/?view=hiring&${NL_VACANCY_PARAM}=${Number(id)}`;
export const resumeLink = (origin, id) => `${base(origin)}/?view=hiring&${NL_RESUME_PARAM}=${Number(id)}`;

/* Ссылку наружу открываем, только если это http(s): javascript: и прочее на экран не попадают. */
export const safeHref = (url) => (/^https?:\/\//i.test(String(url || '').trim()) ? String(url).trim() : null);

export const plural = (n, one, few, many) => {
    const value = Math.abs(Number(n)) % 100;
    const last = value % 10;
    if (value > 10 && value < 20) return many;
    if (last > 1 && last < 5) return few;
    if (last === 1) return one;
    return many;
};

/* ─── Вакансия ───────────────────────────────────────────────────────────── */

export const STATUS_TONE = { in_work: 'blue', paused: 'amber', closed: 'green' };

/* Плитки над списком: число и отбор сразу. */
export const TILES = [
    { key: '', label: 'Все' },
    { key: 'in_work', label: 'В работе' },
    { key: 'overdue', label: 'Сверх срока' },
    { key: 'paused', label: 'Отложены' },
    { key: 'closed', label: 'Закрыты' },
];
export const tileCount = (counts, key) => Number((counts || {})[key || 'all']) || 0;

/* Закрыта без принятого — серым, с принятым — зелёным. */
export const statusTone = (vacancy) => {
    if (vacancy?.status === 'closed') return (vacancy?.numbers?.accepted || []).length ? 'green' : 'slate';
    return STATUS_TONE[vacancy?.status] || 'slate';
};

export const percentText = (ratio) => (ratio === null || ratio === undefined || Number.isNaN(Number(ratio))
    ? '—' : `${Math.round(Number(ratio) * 100)} %`);

/* «38 из 30 дн.» — сколько дней вакансия в работе против плана; over — сверх плана (у открытой). */
export const deadline = (vacancy) => {
    const days = vacancy?.numbers?.days_in_work;
    const plan = Number(vacancy?.plan_days) || 0;
    if (days === null || days === undefined) return null;
    return { text: `${days} из ${plan} дн.`, over: Boolean(vacancy?.numbers?.overdue) };
};

/* Сводка строки списка: сколько резюме и до какого шага дошёл самый продвинутый — одной фразой
   («35 резюме · 1 вышел»). Весь путь — на странице вакансии. */
const FURTHEST = [
    ['hired', (n) => `${n} ${plural(n, 'вышел', 'вышли', 'вышли')}`],
    ['offer', (n) => `${n} ${plural(n, 'предложение', 'предложения', 'предложений')}`],
    ['recommended', (n) => `${n} у руководителя`],
    ['hr', (n) => `${n} ${plural(n, 'собеседование', 'собеседования', 'собеседований')}`],
    ['phone', (n) => `${n} ${plural(n, 'звонок', 'звонка', 'звонков')}`],
];
export const funnelSummary = (funnel) => {
    const counts = Object.fromEntries((funnel || []).map((row) => [row.code, Number(row.count) || 0]));
    const total = counts.new || 0;
    const parts = [`${total} резюме`];
    const furthest = FURTHEST.find(([code]) => counts[code] > 0);
    if (furthest) parts.push(furthest[1](counts[furthest[0]]));
    return parts.join(' · ');
};

/* Короткие подписи шагов — для полосы пути в строке кандидата и плиток воронки на телефоне. */
export const STAGE_SHORT = { new: 'Резюме', phone: 'Звонок', hr: 'HR', recommended: 'Руководитель', offer: 'Предложение', hired: 'Вышел' };
export const STAGE_ORDER = ['new', 'phone', 'hr', 'recommended', 'offer', 'hired'];
export const stageIndex = (stage) => Math.max(0, STAGE_ORDER.indexOf(stage));

/* Плитки воронки вакансии (колонки S…X отчёта): подписи — словами файла. */
export const FUNNEL_LABELS = {
    new: 'Резюме',
    phone: 'Телефонное интервью',
    hr: 'Собеседование с HR',
    recommended: 'Рекомендованы руководителю',
    offer: 'Предложение о работе',
    hired: 'Вышли на работу',
};

/* Кандидаты под плиткой воронки: «дошли до шага» — как число на плитке. */
export const reachedStage = (candidate, code) => {
    if (!code || code === 'new') return true;
    const marks = { phone: 'phone_at', hr: 'hr_at', recommended: 'recommended_at', offer: 'offer_at', hired: 'start_date' };
    return Boolean(candidate?.[marks[code]]);
};

/* ─── Кандидат ───────────────────────────────────────────────────────────── */

export const ACTION_LABELS = {
    back: 'Шаг назад',
    reject: 'Отказ',
    restore: 'Вернуть в работу',
    offer_accepted: 'Принял',
    offer_declined: 'Отказался',
    probation_passed: 'ИС пройден',
    probation_failed: 'ИС не пройден',
    probation_reset: 'Снять итог ИС',
};

/* Кнопки строки кандидата: главное действие (или пара «Принял / Отказался», «ИС пройден / не пройден»), остальное — в
   меню «…». Отказ, шаг назад и «Вернуть в работу» — только в меню: в строке они ловили бы случайный щелчок, а два
   десятка одинаковых «Вернуть в работу» у отказов — шум. */
export const rowButtons = (candidate) => {
    const actions = candidate?.actions || [];
    if (actions.includes('offer_accepted')) return ['offer_accepted', 'offer_declined'];
    if (actions.includes('probation_passed')) return ['probation_passed', 'probation_failed'];
    if (actions.includes('advance')) return ['advance'];
    return [];
};

/* Решение, которого ждут: ответ на предложение или итог испытательного срока, когда он истёк. Такие кнопки в строке
   видны всегда; обычный следующий шаг — по наведению (как «Позвонить» на столе рекрутера). */
export const awaitsDecision = (candidate, today) => {
    if (!candidate || candidate.rejected_at) return false;
    if (candidate.stage === 'offer' && !candidate.offer_answer) return true;
    return candidate.stage === 'hired' && !candidate.probation_result && Boolean(candidate.probation_end)
        && String(candidate.probation_end).slice(0, 10) <= String(today || '');
};

/* Ссылка на резюме подписью: хост и начало пути, без параметров. */
export const linkLabel = (url) => {
    const text = String(url || '').replace(/^https?:\/\//i, '').replace(/^www\./i, '');
    const [path] = text.split(/[?#]/);
    return path.length > 48 ? `${path.slice(0, 47)}…` : path;
};
export const menuActions = (candidate) => {
    const shown = new Set(rowButtons(candidate));
    return (candidate?.actions || []).filter((action) => !shown.has(action) && action !== 'advance');
};
export const actionLabel = (candidate, action) => (action === 'advance'
    ? (candidate?.next_label || 'Дальше') : (ACTION_LABELS[action] || action));

/* Строка под именем: источник, дата отклика, город. */
export const candidateLine = (candidate, fmt) => [
    candidate?.source_label,
    candidate?.received_at ? fmt(String(candidate.received_at).slice(0, 10)) : null,
    candidate?.city,
].filter(Boolean).join(' · ');

/* Где кандидат сейчас — словом для строки: отказ, ответ на предложение, итог ИС или шаг. */
export const candidateState = (candidate, fmtDate) => {
    if (!candidate) return { text: '', tone: 'slate' };
    if (candidate.rejected_at) return { text: candidate.reject_label || 'Отказ', tone: 'rose' };
    if (candidate.stage === 'offer') {
        if (candidate.offer_answer === 'accepted') return { text: 'Принял предложение', tone: 'green' };
        return { text: 'Ждём ответа на предложение', tone: 'amber' };
    }
    if (candidate.stage === 'hired') {
        if (candidate.probation_result === 'passed') return { text: 'Прошёл испытательный срок', tone: 'green' };
        if (candidate.probation_result === 'failed') return { text: 'Не прошёл испытательный срок', tone: 'rose' };
        const end = candidate.probation_end ? ` · ИС до ${fmtDate(candidate.probation_end)}` : '';
        return { text: `Вышел ${fmtDate(candidate.start_date)}${end}`, tone: 'green' };
    }
    return { text: candidate.stage_label || '', tone: candidate.stage === 'new' && !candidate.seen_at ? 'blue' : 'slate' };
};

/* Конец испытательного срока: тот же день через months месяцев, в коротком месяце — его последний день (как сервер,
   nonlinear.probation_end). Нет даты или 0 месяцев — ''. */
export const probationEnd = (startIso, months) => {
    const text = String(startIso || '');
    const count = Number(months) || 0;
    if (!/^\d{4}-\d{2}-\d{2}$/.test(text) || count <= 0) return '';
    const [year, month, day] = text.split('-').map(Number);
    const index = month - 1 + count;
    const targetYear = year + Math.floor(index / 12);
    const targetMonth = (index % 12) + 1;
    const last = new Date(Date.UTC(targetYear, targetMonth, 0)).getUTCDate();
    const pad = (value) => String(value).padStart(2, '0');
    return `${targetYear}-${pad(targetMonth)}-${pad(Math.min(day, last))}`;
};

/* ─── Формы ──────────────────────────────────────────────────────────────── */

const str = (value) => (value === null || value === undefined ? '' : String(value));

export const vacancyDraft = (vacancy, meta, today) => (vacancy ? {
    title: str(vacancy.title), company_id: str(vacancy.company_id), city: str(vacancy.city),
    department_id: str(vacancy.department_id), category: str(vacancy.category), kind: str(vacancy.kind || 'new'),
    headcount: str(vacancy.headcount || 1), manager_id: vacancy.manager_id || null, recruiter_id: vacancy.recruiter_id || null,
    replaced_user_id: vacancy.replaced_user_id || null, replaced_name: str(vacancy.replaced_name),
    leave_reason: str(vacancy.leave_reason), leave_note: str(vacancy.leave_note), left_at: str(vacancy.left_at),
    ceo_approved: vacancy.ceo_approved === true ? 'yes' : vacancy.ceo_approved === false ? 'no' : '',
    opened_at: str(vacancy.opened_at), plan_days: str(vacancy.plan_days), probation_months: str(vacancy.probation_months ?? 3),
    description: str(vacancy.description), portrait: str(vacancy.portrait), requirements: str(vacancy.requirements),
    posting_url: str(vacancy.posting_url), hh_vacancy_id: str(vacancy.hh_vacancy_id),
} : {
    title: '', company_id: (meta?.companies || []).length === 1 ? str(meta.companies[0].id) : '', city: '',
    department_id: '', category: '', kind: 'new', headcount: '1', manager_id: null, recruiter_id: meta?.me_id || null,
    replaced_user_id: null, replaced_name: '', leave_reason: '', leave_note: '', left_at: '', ceo_approved: '',
    opened_at: today, plan_days: str(meta?.plan_days || 30), probation_months: str(meta?.probation_months ?? 3),
    description: '', portrait: '', requirements: '', posting_url: '', hh_vacancy_id: '',
});

/* Тело формы вакансии для сервера: пустое — null; поля замены уходят, только когда вакансия — замена. */
export const vacancyBody = (draft) => {
    const nullable = (value) => (str(value).trim() === '' ? null : str(value).trim());
    const body = {
        title: str(draft.title).trim(), company_id: nullable(draft.company_id), city: nullable(draft.city),
        department_id: nullable(draft.department_id), category: nullable(draft.category), kind: draft.kind || 'new',
        headcount: nullable(draft.headcount), manager_id: draft.manager_id || null, recruiter_id: draft.recruiter_id || null,
        ceo_approved: draft.ceo_approved === 'yes' ? true : draft.ceo_approved === 'no' ? false : null,
        opened_at: nullable(draft.opened_at), plan_days: nullable(draft.plan_days),
        probation_months: nullable(draft.probation_months), description: draft.description || null,
        portrait: draft.portrait || null, requirements: draft.requirements || null, posting_url: nullable(draft.posting_url),
        hh_vacancy_id: nullable(draft.hh_vacancy_id),
    };
    if (draft.kind === 'replacement') {
        Object.assign(body, {
            replaced_user_id: draft.replaced_user_id || null,
            replaced_name: draft.replaced_user_id ? null : nullable(draft.replaced_name),
            leave_reason: nullable(draft.leave_reason), leave_note: nullable(draft.leave_note), left_at: nullable(draft.left_at),
        });
    }
    return body;
};

/* Вакансии hh из каталога моста для выбора: закреплённые за другой вакансией — недоступны. */
export const hhOptions = (catalog, currentVacancyId) => (catalog || []).map((item) => {
    const taken = item.linked && Number(item.linked.id) !== Number(currentVacancyId);
    return {
        value: String(item.id),
        label: item.name,
        meta: taken ? `уже у «${item.linked.title}»` : [item.area, item.responses != null ? `${item.responses} откл.` : null]
            .filter(Boolean).join(' · '),
        disabled: Boolean(taken),
    };
});

export const candidateDraft = (candidate, today) => (candidate ? {
    full_name: str(candidate.full_name), phone: str(candidate.phone), email: str(candidate.email), city: str(candidate.city),
    source: str(candidate.source), source_note: str(candidate.source_note), resume_url: str(candidate.resume_url),
    received_at: str(candidate.received_at).slice(0, 10), comment: str(candidate.comment),
} : {
    full_name: '', phone: '', email: '', city: '', source: '', source_note: '', resume_url: '', received_at: today,
    comment: '',
});

export const candidateBody = (draft, { fromHh = false } = {}) => {
    const nullable = (value) => (str(value).trim() === '' ? null : str(value).trim());
    const body = {
        full_name: str(draft.full_name).trim(), phone: nullable(draft.phone), email: nullable(draft.email),
        city: nullable(draft.city), resume_url: nullable(draft.resume_url), received_at: nullable(draft.received_at),
        comment: draft.comment || null,
    };
    // Отклик с hh: источник и ссылка на резюме — от моста, их форма не меняет.
    if (!fromHh) Object.assign(body, { source: draft.source || null, source_note: draft.source === 'other' ? nullable(draft.source_note) : null });
    else delete body.resume_url;
    return body;
};

/* Ошибки полей с сервера ({fields: {поле: текст}}) и общий текст. */
export const fieldErrors = (error) => error?.response?.data?.fields || {};
export const errorText = (error, fallback) => error?.response?.data?.error || fallback;

export const fileSize = (bytes) => {
    const value = Number(bytes) || 0;
    if (value >= 1024 * 1024) return `${(value / 1024 / 1024).toFixed(1).replace('.', ',')} МБ`;
    if (value >= 1024) return `${Math.round(value / 1024)} КБ`;
    return `${value} Б`;
};

export const RESUME_ACCEPT = '.pdf,.doc,.docx,.rtf,.odt,.txt,.jpg,.jpeg,.png';
export const resumeFileOk = (file, maxBytes) => {
    if (!file) return 'Выберите файл';
    if (!/\.(pdf|docx?|rtf|odt|txt|jpe?g|png)$/i.test(file.name || '')) return 'Нужен PDF, Word, RTF, ODT, TXT или фото';
    if (file.size > maxBytes) return `Файл больше ${Math.round(maxBytes / 1024 / 1024)} МБ`;
    return '';
};
