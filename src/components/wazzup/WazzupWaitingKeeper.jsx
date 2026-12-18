import { useEffect, useRef } from 'react';
import useChatPilot from './useChatPilot';
import useSharedChatUnread from './useSharedChatUnread';
import { useOutbox } from './sendQueue';
import { publishWaiting, useSectionCountsWaiting } from './chatWaitingBadge';
import { configureWorkspace, loadWorkspace, useWorkspace } from './workspaceStore';

/* Сторож счётчика «Чатов ОП» для боковой панели (chatWaitingBadge.js), пока
 * сам раздел не открыт. Живёт в App, как WazzupShiftKeeper, и ничего не рисует.
 * Считает чаты, ждущие ответа команды, а не сообщения (владелец, 18.10.2026).
 *
 * Механика — та же, что у раздела: снимок /api/wazzup/pilot/unread и живой
 * поток, по которому приходят изменения счётчика. Поток — только событий
 * счётчика (?only=unread): сообщения, «печатает» и карточки боковой панели не
 * нужны. Фонового опроса нет: число меняется только событием. Скрытая вкладка
 * поток не держит (useChatPilot), а раздел, открытый на «Чатах», считает сам —
 * тогда сторож молчит, и второго потока у вкладки нет.
 *
 * mayProcess — подсказка «кому вообще есть смысл спрашивать» (верификатор и
 * супер-админ): счётчик ждущих есть только у тех, кто обрабатывает чаты.
 * Решает ответ сервера (/api/wazzup/pilot). Верификатору обработка открывается
 * только после QR — состояние замка берём из общего хранилища смены
 * (workspaceStore.js, его ведут WazzupShiftKeeper и экран доступа раздела):
 * спрошенный один раз при входе в портал, ответ сервера остался бы «закрыто»
 * и после скана, и вне раздела число застыло бы до перезагрузки страницы. */
const IGNORE = () => ({ thread: false, list: false, notes: false });
const NOTHING = () => {};

export default function WazzupWaitingKeeper({ apiBaseUrl, withAccessTokenHeader, mayProcess, operator = false,
    userId, account = 'op' }) {
    const tokenHeaders = useRef(withAccessTokenHeader);
    tokenHeaders.current = withAccessTokenHeader;
    const headers = () => (tokenHeaders.current ? tokenHeaders.current() : {});
    // Пока хранилище не загрузилось (или настроено на другого человека), оно «закрыто».
    const workspace = useWorkspace(operator ? userId : undefined, account);
    const unlocked = !operator || !workspace.locked;
    const allowed = Boolean(mayProcess) && unlocked;
    /* У «Чатов Тез» смены и WazzupShiftKeeper нет: замок QR хранилища (workspaceStore.js) сторож
       спрашивает сам — при входе в портал и раз в минуту, пока вкладка видна, — чтобы число появилось
       после скана старшего и без открытия раздела. */
    useEffect(() => {
        if (!operator || account === 'op' || userId == null) return undefined;
        configureWorkspace({ apiBaseUrl, ownerId: userId, account, headers: () => headers() });
        loadWorkspace();
        const timer = setInterval(() => {
            if (typeof document === 'undefined' || document.visibilityState !== 'hidden') loadWorkspace();
        }, 60000);
        return () => clearInterval(timer);
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [operator, account, apiBaseUrl, userId]);
    const sectionCounts = useSectionCountsWaiting(account);
    const active = allowed && !sectionCounts;
    // Свой ответ, ушедший секунду назад из раздела, гасит ожидание и здесь.
    const outbox = useOutbox();
    const unread = useSharedChatUnread({ enabled: active, selected: null, apiBaseUrl, headers, outbox, account });
    const pilot = useChatPilot({ apiBaseUrl, mayProcess: allowed, account, active, headers, selected: null,
        only: 'unread', refreshThread: NOTHING, refreshList: NOTHING, refreshNotes: NOTHING, refreshCards: NOTHING,
        onChanges: (changes) => { unread.apply(changes); return IGNORE(); }, refreshUnread: unread.refresh,
        onTyping: NOTHING, clearTyping: NOTHING, onCards: NOTHING });
    useEffect(() => {
        if (active && pilot.enabled && unread.ready) publishWaiting(unread.chats, 'keeper', account);
    }, [active, pilot.enabled, unread.ready, unread.chats, account]);
    /* Числа нет: обработка не открыта (верификатор ещё не прошёл QR или доступ
       закрыли), сервер ответил «не открыта» или закрыл её посреди работы. */
    const denied = !allowed || (!pilot.enabled && (Boolean(pilot.capability) || pilot.connection === 'unavailable'));
    useEffect(() => {
        if (denied) publishWaiting(null, 'keeper', account);
    }, [denied, account]);
    useEffect(() => () => publishWaiting(null, 'keeper', account), [account]);
    return null;
}
