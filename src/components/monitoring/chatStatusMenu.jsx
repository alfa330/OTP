import React, { useCallback, useRef, useState } from 'react';
import { LogOut } from 'lucide-react';
import { statusDotClass } from '../wazzup/workspaceStatus';

/*
 * Статус человека с табло чатов — одно меню на два табло:
 *   - «Табло СЗоВ» · «Чат» — чат-менеджеры (владелец 09.12.2026: «сделай так чтобы можно было управлять
 *     статусами чат менеджера, то есть нужно использовать вебхуки которые мы кидаем синтони»);
 *   - «Табло ОП» · «Чат» — верификаторы (владелец 10.12.2026: «обновить табло оп чат, добавить контрол
 *     смен как и у чат менеджеров»).
 * Под чипом статуса — статусы Syntony (те же, что у кнопки самого человека в «Чатах Syntony») и
 * «Завершить смену»; выбор сервер записывает и отправляет в Syntony. Справочник меню (status_control:
 * статусы, их подписи и ключ «Не в сети») присылает снимок табло — только когда статусы Syntony
 * забираются и отправка включена; без него чип остаётся подписью.
 */

const STATUS_DOTS = {};
const statusDot = (tone) => {
    if (!STATUS_DOTS[tone]) {
        STATUS_DOTS[tone] = function StatusDot() {
            return <span aria-hidden="true" className={`mx-[3.5px] h-2 w-2 shrink-0 rounded-full ${statusDotClass(tone)}`} />;
        };
    }
    return STATUS_DOTS[tone];
};

/* Пункты меню: статусы с точкой их цвета, у того, кто на смене, — ещё «Завершить смену» («Не в
   сети» в Syntony). current — ключ Syntony нынешнего статуса (у вышедшего его нет). */
export const statusMenuItems = (control, current, onPick) => {
    const items = (control?.statuses || []).map((item) => ({
        key: item.key,
        label: item.label,
        icon: statusDot(item.tone),
        checked: Boolean(current) && item.key === current,
        onSelect: () => { if (item.key !== current) onPick(item.key); },
    }));
    if (current && control?.offline) {
        items.push({ key: control.offline, label: 'Завершить смену', icon: LogOut, separatorBefore: true,
            onSelect: () => onPick(control.offline) });
    }
    return items;
};

/*
 * Отправка статуса с табло: POST path ({operator_id, status}) — сервер записывает его и отправляет в
 * Syntony тем же путём, что кнопка самого человека. Пока статус уходит, у чипа крутится значок; снят
 * он, когда на экране свежий снимок (reload) — иначе чип мигнул бы прежним статусом. Не принят Syntony
 * (учётка не связана, нет связи) — тостом словами. person — {operator_id, name}.
 */
export const useChatStatusControl = ({ apiBaseUrl, withAccessTokenHeader, showToast, reload, path }) => {
    // Чьи статусы сейчас уходят: у разных людей отправки независимы, у одного — по одной.
    const [pendingIds, setPendingIds] = useState(() => new Set());
    const busyRef = useRef(new Set());
    const setStatus = useCallback(async (person, key) => {
        const id = person?.operator_id;
        if (id == null || busyRef.current.has(id)) return;
        busyRef.current.add(id);
        setPendingIds(new Set(busyRef.current));
        try {
            const headers = withAccessTokenHeader
                ? withAccessTokenHeader({ Accept: 'application/json' }) : { Accept: 'application/json' };
            headers['Content-Type'] = 'application/json';
            const response = await fetch(`${apiBaseUrl}${path}`, {
                method: 'POST',
                headers,
                credentials: 'include',
                body: JSON.stringify({ operator_id: person.operator_id, status: key }),
            });
            const data = await response.json().catch(() => ({}));
            if (!response.ok) throw new Error(data?.error || `Сервер ответил ${response.status}`);
            if (data?.problem) showToast?.(`${person.name}: ${data.problem}`, 'error');
            await reload?.();
        } catch (failure) {
            showToast?.(failure?.message || 'Не удалось сменить статус', 'error');
        } finally {
            busyRef.current.delete(id);
            setPendingIds(new Set(busyRef.current));
        }
    }, [apiBaseUrl, withAccessTokenHeader, showToast, reload, path]);
    return { pendingIds, setStatus };
};
