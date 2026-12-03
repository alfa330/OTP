import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Circle, LogOut, Monitor } from 'lucide-react';
import { IosMenuPopover, IosModal, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';
import {
    PHONE_CONTROL_COMMANDS_PATH,
    PHONE_CONTROL_DONE_STATES,
    PHONE_CONTROL_OPERATORS_PATH,
    PHONE_CONTROL_POLL_LIMIT_MS,
    PHONE_CONTROL_POLL_MS,
    canCommand,
    deviceLine,
    resultMessage,
    sentMessage,
    statusItems,
} from './phoneControl';

/*
 * Меню руководителя «Телефон оператора»: сменить статус в iCORE Phone или выйти из него (владелец 03.12.2026).
 * Открывается от статуса оператора на табло. Телефон забирает команду своим пульсом (~10 с), поэтому меню
 * закрывается сразу, а итог догоняет уведомлением; onDone — перечитать табло, когда команда исполнена.
 *
 * Компонент держат смонтированным, пока смонтирован список (open переключается): опрос итога идёт уже после
 * закрытия меню, и размонтирование на закрытии оборвало бы его без уведомления.
 *
 * control: { apiBaseUrl, withAccessTokenHeader, showToast, onDone }.
 */

const toastTone = (tone) => (tone === 'error' ? 'error' : 'success');

async function requestJson(control, path, options = {}) {
    const build = control?.withAccessTokenHeader;
    const headers = { ...(build ? build() : {}), ...(options.body ? { 'Content-Type': 'application/json' } : {}) };
    const response = await fetch(`${control?.apiBaseUrl || ''}${path}`, {
        credentials: 'include',
        ...options,
        headers,
    });
    const payload = await response.json().catch(() => ({}));
    // 404 — фронт уже обновился, а сервер ещё нет (фронт выходит раньше): это не поломка, а «скоро».
    if (response.status === 404 && !payload?.error) {
        throw new Error('Управление телефонами ещё не включено на сервере');
    }
    if (!response.ok) throw new Error(payload?.error || `Сервер ответил ${response.status}`);
    return payload;
}

export default function PhoneControlMenu({ open, anchor, operatorId, operatorName, control, onClose }) {
    const [info, setInfo] = useState(null);
    const [serverStatuses, setServerStatuses] = useState([]);
    const [heartbeatSec, setHeartbeatSec] = useState(10);
    const [loadError, setLoadError] = useState('');
    const [confirmLogout, setConfirmLogout] = useState(false);
    const controlRef = useRef(control);
    controlRef.current = control;
    const alive = useRef(true);
    useEffect(() => () => { alive.current = false; }, []);

    useEffect(() => {
        if (!open || !operatorId) return undefined;
        let cancelled = false;
        setInfo(null);
        setLoadError('');
        requestJson(controlRef.current, `${PHONE_CONTROL_OPERATORS_PATH}?ids=${encodeURIComponent(operatorId)}`)
            .then((payload) => {
                if (cancelled) return;
                const item = (payload?.operators || []).find((row) => Number(row.user_id) === Number(operatorId));
                setServerStatuses(payload?.statuses || []);
                setHeartbeatSec(Number(payload?.heartbeat_s) || 10);
                if (payload?.enabled === false) setLoadError('Удалённое управление телефонами выключено');
                else if (!item) setLoadError('Нет прав управлять телефоном этого сотрудника');
                else setInfo(item);
            })
            .catch((error) => { if (!cancelled) setLoadError(error?.message || String(error)); });
        return () => { cancelled = true; };
    }, [open, operatorId]);

    /* Итог команды — опросом, после того как меню уже закрыто: телефон забирает команду пульсом. */
    const followCommand = useCallback(async (command) => {
        const startedAt = Date.now();
        let current = command;
        while (alive.current && Date.now() - startedAt < PHONE_CONTROL_POLL_LIMIT_MS) {
            if (PHONE_CONTROL_DONE_STATES.has(current?.state)) break;
            await new Promise((resolve) => setTimeout(resolve, PHONE_CONTROL_POLL_MS));
            try {
                const payload = await requestJson(controlRef.current, `${PHONE_CONTROL_COMMANDS_PATH}/${command.id}`);
                current = payload?.command || current;
            } catch (error) {
                // Сеть мигнула — следующий виток спросит снова; срок опроса ограничен.
            }
        }
        if (!alive.current) return;
        const message = resultMessage(current, operatorName);
        if (message) controlRef.current?.showToast?.(message.text, toastTone(message.tone));
        else controlRef.current?.showToast?.(`Телефон пока не ответил — ${operatorName || 'оператор'}`, 'error');
        if (current?.state === 'ok') controlRef.current?.onDone?.();
    }, [operatorName]);

    const send = useCallback(async (kind, status) => {
        try {
            const payload = await requestJson(controlRef.current, PHONE_CONTROL_COMMANDS_PATH, {
                method: 'POST',
                body: JSON.stringify({ user_id: operatorId, kind, status }),
            });
            controlRef.current?.showToast?.(sentMessage(payload?.command, operatorName, heartbeatSec), 'success');
            followCommand(payload?.command);
        } catch (error) {
            controlRef.current?.showToast?.(error?.message || String(error), 'error');
        }
    }, [followCommand, heartbeatSec, operatorId, operatorName]);

    const line = info ? deviceLine(info) : null;
    const ready = canCommand(info);
    const items = [];
    if (!info) {
        items.push({ key: 'loading', label: loadError || 'Проверяем телефон…', icon: Monitor, disabled: true });
    } else {
        // Почему команды погашены, говорит подсказка строки телефона («нет связи 6 мин», «вытеснен»): меню
        // узкое, а длинная строка-объяснение в нём обрезалась бы на полуслове.
        items.push({ key: 'device', label: line.title, hint: line.hint, icon: Monitor, disabled: true });
        statusItems(info, serverStatuses).forEach((item, index) => {
            items.push({
                key: `status-${item.code}`,
                label: item.label,
                icon: Circle,
                checked: item.current,
                disabled: !ready || item.current,
                separatorBefore: index === 0,
                onSelect: () => { onClose?.(); send('set_status', item.code); },
            });
        });
        items.push({
            key: 'logout',
            label: 'Выйти из iCORE Phone…',
            icon: LogOut,
            danger: true,
            disabled: !ready,
            separatorBefore: true,
            onSelect: () => setConfirmLogout(true),
        });
    }

    return (
        <>
            <IosMenuPopover
                open={open && !confirmLogout}
                anchor={anchor}
                items={items}
                label={`Телефон: ${operatorName || 'оператор'}`}
                // Выбор пункта закрывает меню сам (onSelect): «Выйти» сначала спрашивает подтверждение.
                onClose={(reason) => { if (reason !== 'pick') onClose?.(); }}
            />
            <IosModal
                open={confirmLogout}
                onClose={() => { setConfirmLogout(false); onClose?.(); }}
                title="Выйти из iCORE Phone?"
                subtitle={operatorName || ''}
                maxWidth="max-w-sm"
                footer={(
                    <div className="flex justify-end gap-2">
                        <button type="button" className={iosBtnSecondary}
                                onClick={() => { setConfirmLogout(false); onClose?.(); }}>
                            Отмена
                        </button>
                        <button type="button" className={`${iosBtnPrimary} bg-rose-600 hover:bg-rose-700`}
                                onClick={() => { setConfirmLogout(false); onClose?.(); send('logout', null); }}>
                            Выйти
                        </button>
                    </div>
                )}
            >
                <p className="text-[13.5px] leading-relaxed text-slate-600">
                    Телефон на {info?.device?.machine || 'компьютере оператора'} завершит сеанс: статус станет
                    «выключен», линия отключится, оператор увидит окно входа.
                </p>
            </IosModal>
        </>
    );
}
