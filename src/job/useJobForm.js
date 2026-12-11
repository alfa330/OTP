/* Анкета по QR (IC-373): состояние формы и отправка. Страница (JobPage.jsx) решает только, как показать поля и куда
 * подвести человека к ошибке (reveal — переключить шаг). Защита от спама — на сервере
 * (hiring/apply.py); здесь — задача на вычисление (pow.js), которую страница решает в фоне, пока человек заполняет поля. */
import { useCallback, useEffect, useRef, useState } from 'react';
import { API_BASE_URL } from '../utils/apiBase';
import {
    APPLIED_KEY, FIELD_ORDER, appliedFrom, appliedRecord, emptyForm, firstErrorField, firstName, payloadOf, validateForm,
} from './jobForm';
import { solveChallenge } from './pow';

const APPLY_URL = `${API_BASE_URL}/api/hiring/apply`;
const sleep = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });
// Ошибки только тех полей, что уже проверяли: поля следующих шагов до попытки не краснеют.
const pick = (found, fields) => Object.fromEntries(Object.entries(found).filter(([field]) => fields.includes(field)));
const clock = () => (typeof performance !== 'undefined' ? performance.now() : Date.now());

// Отметка «анкету с этого устройства уже отправили» (jobForm.APPLIED_KEY). Хранилище бывает закрыто (приватный режим,
// встроенный браузер) — тогда без отметки: анкету примут, повтор отсеет сервер по телефону.
const readApplied = () => {
    try {
        return appliedFrom(window.localStorage.getItem(APPLIED_KEY), Date.now());
    } catch {
        return null;
    }
};
const rememberApplied = (name) => {
    try {
        window.localStorage.setItem(APPLIED_KEY, appliedRecord(name, Date.now()));
    } catch {
        // хранилище закрыто — см. выше
    }
};

export const NOTICES = {
    busy: 'Сейчас очень много анкет — попробуй через 10 минут',
    offline: 'Нет связи — проверь интернет и нажми ещё раз',
    failed: 'Не получилось отправить — обнови страницу и попробуй ещё раз',
};

function useChallenge(onClosed, enabled = true) {
    // Задача сервера и её решение. Решение начинается сразу после получения — человек в это время заполняет поля.
    const current = useRef(null);
    const closedRef = useRef(onClosed);
    closedRef.current = onClosed;

    const prepare = useCallback(async () => {
        current.current?.abort.abort();
        const abort = new AbortController();
        const entry = { abort, receivedAt: 0, minFill: 3, proof: null };
        current.current = entry;
        entry.proof = (async () => {
            const response = await fetch(APPLY_URL, { method: 'GET', credentials: 'omit', signal: abort.signal });
            const data = await response.json().catch(() => ({}));
            // Сервер под потоком запросов: задачу не выдал — человеку «много анкет», а не «не получилось».
            if (response.status === 429) throw new Error('busy');
            if (response.ok && data.open === false) {
                closedRef.current?.();
                throw new Error('closed');
            }
            if (!response.ok || !data.challenge) throw new Error('challenge');
            entry.receivedAt = clock();
            entry.minFill = Number(data.min_fill) || 3;
            const number = await solveChallenge(data.challenge, { signal: abort.signal });
            const { salt, challenge, signature } = data.challenge;
            return { salt, challenge, signature, number };
        })();
        // Ошибка подготовки всплывёт при отправке; здесь — только чтобы браузер не ругался на необработанный отказ.
        entry.proof.catch(() => {});
        return entry;
    }, []);

    // Решение для отправки: задача решена и с её выдачи прошло не меньше min_fill секунд (раньше сервер сочтёт ботом).
    const proofFor = useCallback(async (fresh = false) => {
        let entry = current.current;
        if (fresh || !entry) entry = await prepare();
        let proof;
        try {
            proof = await entry.proof;
        } catch (error) {
            if (fresh) throw error;
            entry = await prepare();
            proof = await entry.proof;
        }
        const wait = (entry.minFill + 0.5) * 1000 - (clock() - entry.receivedAt);
        if (wait > 0) await sleep(wait);
        return proof;
    }, [prepare]);

    useEffect(() => {
        if (!enabled) return undefined;      // анкета с устройства уже отправлена — задача не нужна
        prepare();
        return () => current.current?.abort.abort();
    }, [prepare, enabled]);

    return proofFor;
}

/* reveal(field) — как подвести к полю с ошибкой; по умолчанию прокрутка к его группе и фокус. Страница по шагам
 * сначала переключает шаг. */
export function useJobForm({ reveal } = {}) {
    const [form, setForm] = useState(emptyForm);
    const [errors, setErrors] = useState({});
    const [checked, setChecked] = useState([]);
    const [sending, setSending] = useState(false);
    const [notice, setNotice] = useState(null);
    // Уже отправляли с этого устройства — сразу экран «анкета у нас», формы нет.
    const [applied] = useState(readApplied);
    const [done, setDone] = useState(Boolean(applied));
    const [closed, setClosed] = useState(false);
    const anchors = useRef({});
    const inputs = useRef({});
    const revealRef = useRef(reveal);
    revealRef.current = reveal;
    const proofFor = useChallenge(() => setClosed(true), !applied);

    // «Спасибо» и «Приём закрыт» — с начала страницы: отправляют снизу, и экран открылся бы на середине.
    useEffect(() => {
        if (done || closed) window.scrollTo({ top: 0 });
    }, [done, closed]);

    const focusField = useCallback((field) => {
        anchors.current[field]?.scrollIntoView({ behavior: 'smooth', block: 'center' });
        inputs.current[field]?.focus({ preventScroll: true });
    }, []);

    const update = (patch) => {
        const next = { ...form, ...patch };
        setForm(next);
        // После попытки ошибки живые: исправил поле — красное снимается сразу; непроверенные поля не краснеют.
        if (checked.length) setErrors(pick(validateForm(next), checked));
        setNotice(null);
    };

    const showErrors = (found) => {
        setErrors(found);
        const field = firstErrorField(found);
        if (field) (revealRef.current || focusField)(field);
    };

    // Проверка части полей (шаг анкеты): true — можно дальше; иначе ошибки этих полей видны у них.
    const checkFields = (fields) => {
        const scope = [...new Set([...checked, ...fields])];
        const found = pick(validateForm(form), scope);
        setChecked(scope);
        setErrors(found);
        const field = firstErrorField(pick(found, fields));
        if (!field) return true;
        focusField(field);
        return false;
    };

    const submit = async (event) => {
        event?.preventDefault();
        if (sending) return;
        setChecked(FIELD_ORDER);
        const found = validateForm(form);
        if (Object.keys(found).length) {
            showErrors(found);
            return;
        }
        setSending(true);
        setNotice(null);
        try {
            for (let attempt = 0; attempt < 3; attempt += 1) {
                // eslint-disable-next-line no-await-in-loop
                const proof = await proofFor(attempt > 0);
                // eslint-disable-next-line no-await-in-loop
                const response = await fetch(APPLY_URL, {
                    method: 'POST',
                    credentials: 'omit',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify(payloadOf(form, proof)),
                });
                // eslint-disable-next-line no-await-in-loop
                const data = await response.json().catch(() => ({}));
                if (response.ok && data.ok) {
                    rememberApplied(firstName(form.name));
                    setDone(true);
                    return;
                }
                if (data.code === 'APPLY_CLOSED') {
                    setClosed(true);
                    return;
                }
                if (data.code === 'APPLY_INVALID' && data.fields) {
                    showErrors(data.fields);
                    return;
                }
                if (data.code === 'APPLY_BUSY') {
                    setNotice(NOTICES.busy);
                    return;
                }
                // Задача устарела (страница была открыта долго) или не сошлась — берём новую и шлём ещё раз.
                if (data.code !== 'APPLY_EXPIRED' && data.code !== 'APPLY_BAD_PROOF') break;
            }
            setNotice(NOTICES.failed);
        } catch (error) {
            if (error?.message === 'closed') return;
            if (error?.message === 'busy') {
                setNotice(NOTICES.busy);
                return;
            }
            setNotice(error instanceof TypeError ? NOTICES.offline : NOTICES.failed);
        } finally {
            setSending(false);
        }
    };

    return {
        form, errors, sending, notice, done, closed, update, submit, checkFields, focusField,
        already: Boolean(applied),
        name: applied ? applied.name : firstName(form.name),
        problemsOf: (...fields) => fields.filter((field) => errors[field]).map((field) => ({ id: `${field}-error`, text: errors[field] })),
        describedBy: (field) => (errors[field] ? `${field}-error` : undefined),
        anchor: (field) => (node) => { anchors.current[field] = node; },
        anchorMany: (fields) => (node) => { fields.forEach((field) => { anchors.current[field] = node; }); },
        input: (field) => (node) => { inputs.current[field] = node; },
    };
}
