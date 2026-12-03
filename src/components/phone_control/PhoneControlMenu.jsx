import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Circle, LogOut, Monitor, UserRound } from 'lucide-react';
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
 * Открывается от статуса оператора на табло. Живой канал будит телефон сразу, и итог приходит за секунды; меню
 * закрывается сразу, а итог догоняет уведомлением; onDone — перечитать табло, когда команда исполнена.
 *
 * Имя оператора — первой строкой меню: строки табло пересортировываются каждые 20 с, и без имени меню, под
 * которым уже другая строка, читалось бы как меню соседа (разбор 03.12.2026; таблица ещё и закрывает меню, если
 * строка уехала). Итог команды догоняется вне компонента (followCommand): выход из полноэкранного вида или
 * смена ТП/ОП размонтирует таблицу, а отказ телефона руководитель всё равно должен увидеть.
 *
 * control: { apiBaseUrl, withAccessTokenHeader, showToast, onDone }.
 */

const toastTone = (tone) => (tone === 'error' ? 'error' : 'success');
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

/* Сервер без ручек управления телефонами? Кросс-доменный запрос с заголовками сначала спрашивает разрешения
   (preflight), и 404 на него браузер прячет в «Failed to fetch». Простой GET без заголовков preflight не требует:
   404 — ручек ещё нет, 401 — есть, а беда в сети. */
async function phoneControlMissing(control) {
    try {
        const response = await fetch(`${control?.apiBaseUrl || ''}${PHONE_CONTROL_OPERATORS_PATH}`,
            { credentials: 'omit' });
        return response.status === 404;
    } catch (error) {
        return false;
    }
}

async function requestJson(control, path, options = {}) {
    const build = control?.withAccessTokenHeader;
    const headers = { ...(build ? build() : {}), ...(options.body ? { 'Content-Type': 'application/json' } : {}) };
    let response;
    try {
        response = await fetch(`${control?.apiBaseUrl || ''}${path}`, {
            credentials: 'include',
            ...options,
            headers,
        });
    } catch (error) {
        if (await phoneControlMissing(control)) throw new Error('Управление телефонами ещё не включено на сервере');
        throw new Error('Нет связи с сервером — попробуйте ещё раз');
    }
    const payload = await response.json().catch(() => ({}));
    if (response.status === 404 && !payload?.error) {
        throw new Error('Управление телефонами ещё не включено на сервере');
    }
    if (!response.ok) throw new Error(payload?.error || `Сервер ответил ${response.status}`);
    return payload;
}

/* Итог команды — опросом одной этой команды (обычно один-два запроса), не привязанным к жизни меню. */
async function followCommand(control, command, operatorName) {
    if (!command?.id) return;
    const startedAt = Date.now();
    let current = command;
    while (Date.now() - startedAt < PHONE_CONTROL_POLL_LIMIT_MS) {
        if (PHONE_CONTROL_DONE_STATES.has(current?.state)) break;
        await sleep(PHONE_CONTROL_POLL_MS);
        try {
            const payload = await requestJson(control, `${PHONE_CONTROL_COMMANDS_PATH}/${command.id}`);
            current = payload?.command || current;
        } catch (error) {
            // Сеть мигнула — следующий виток спросит снова; срок опроса ограничен.
        }
    }
    const message = resultMessage(current, operatorName);
    if (message) control?.showToast?.(message.text, toastTone(message.tone));
    else control?.showToast?.(`Телефон пока не ответил — ${operatorName || 'оператор'}`, 'error');
    if (current?.state === 'ok') control?.onDone?.();
}

export default function PhoneControlMenu({ open, anchor, operatorId, operatorName, control, onClose }) {
    const [info, setInfo] = useState(null);
    const [serverStatuses, setServerStatuses] = useState([]);
    const [pollSec, setPollSec] = useState(60);
    const [loadError, setLoadError] = useState('');
    // Подтверждение выхода живёт своим снимком: таблица может закрыть меню (строка уехала при пересортировке),
    // а окно подтверждения уже открыто и говорит о конкретном человеке.
    const [confirmLogout, setConfirmLogout] = useState(null);
    const controlRef = useRef(control);
    controlRef.current = control;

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
                setPollSec(Number(payload?.poll_s) || 60);
                if (payload?.enabled === false) setLoadError('Удалённое управление телефонами выключено');
                else if (!item) setLoadError('Нет прав управлять телефоном этого сотрудника');
                else setInfo(item);
            })
            .catch((error) => { if (!cancelled) setLoadError(error?.message || String(error)); });
        return () => { cancelled = true; };
    }, [open, operatorId]);

    const send = useCallback(async (target, kind, status) => {
        const current = controlRef.current;
        try {
            const payload = await requestJson(current, PHONE_CONTROL_COMMANDS_PATH, {
                method: 'POST',
                body: JSON.stringify({ user_id: target.operatorId, kind, status }),
            });
            current?.showToast?.(
                sentMessage(payload?.command, target.operatorName, payload?.device, payload?.poll_s || pollSec),
                'success');
            followCommand(current, payload?.command, target.operatorName);
        } catch (error) {
            current?.showToast?.(error?.message || String(error), 'error');
        }
    }, [pollSec]);

    const line = info ? deviceLine(info) : null;
    const ready = canCommand(info);
    const target = { operatorId, operatorName };
    const items = [{ key: 'who', label: operatorName || 'Оператор', icon: UserRound, disabled: true }];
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
                disabled: !ready,
                separatorBefore: index === 0,
                onSelect: () => { onClose?.(); send(target, 'set_status', item.code); },
            });
        });
        items.push({
            key: 'logout',
            label: 'Выйти из iCORE Phone…',
            icon: LogOut,
            danger: true,
            disabled: !ready,
            separatorBefore: true,
            onSelect: () => setConfirmLogout({ ...target, machine: info?.device?.machine || '' }),
        });
    }

    const closeConfirm = () => { setConfirmLogout(null); onClose?.(); };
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
                open={Boolean(confirmLogout)}
                onClose={closeConfirm}
                title="Выйти из iCORE Phone?"
                subtitle={confirmLogout?.operatorName || ''}
                maxWidth="max-w-sm"
                footer={(
                    <div className="flex justify-end gap-2">
                        <button type="button" className={iosBtnSecondary} onClick={closeConfirm}>
                            Отмена
                        </button>
                        <button type="button" className={`${iosBtnPrimary} bg-rose-600 hover:bg-rose-700`}
                                onClick={() => {
                                    const who = confirmLogout;
                                    closeConfirm();
                                    if (who) send(who, 'logout', null);
                                }}>
                            Выйти
                        </button>
                    </div>
                )}
            >
                <p className="text-[13.5px] leading-relaxed text-slate-600">
                    Телефон на {confirmLogout?.machine || 'компьютере оператора'} завершит сеанс: статус станет
                    «выключен», оператор увидит окно входа. Если оператор в разговоре, телефон откажет — выйти
                    можно будет после звонка.
                </p>
            </IosModal>
        </>
    );
}
