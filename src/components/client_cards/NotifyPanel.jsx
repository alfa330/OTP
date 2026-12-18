/* «Уведомления в Telegram» раздела «Запросы КЦ» (IC-370, п. 6–7).
 *
 * Колокол портала приходит всем и всегда: новый запрос в отделе, назначили ответственным,
 * автор написал, срок прошёл, ответ по своему запросу. Копию в Telegram каждый включает себе
 * сам (решение владельца по отбивкам: «каждый сам выбирает» — IC-373, IC-2): кнопка-самолётик
 * в углу шапки раздела, на месте содержимого — тумблеры по тому, о чём слать. Какие тумблеры
 * есть, решает сервер: человеку отдела-получателя — о запросах его отделов, оператору — ответы
 * по своим запросам. Без привязанного Telegram — предупреждение и «Открыть бота».
 *
 * 17.12.2026, владелец: «с кнопкой получать уведомления, тгбот — всем, кто обрабатывает эти
 * обращения: они переключают тумблер, только после этого они отправляются в тг». Сверху — один
 * главный тумблер «Получать уведомления в Telegram» (включает всё, что человеку доступно, или
 * выключает всё), под ним — по видам. И звук: включён ли и какая мелодия (там же «Прослушать»).
 */
import React, { useCallback, useEffect, useState } from 'react';
import { Play, Send } from 'lucide-react';

import InfoHint from '../common/InfoHint';
import CustomSelect from '../ui/CustomSelect';
import { botLink } from '../hiring/hiringMeta';
import { IosToggle, iosBtnSecondary, iosCard, iosGroupLabel } from '../ui/ios';
import { TezLinksMine } from './TezLinks';
import { errorText } from './cardRules';
import { announceSoundChange, playRequestSound } from './requestSounds';
import { EmptyState, Spinner } from './ui';

const HINT = 'В колоколе портала эти события видны всегда. Здесь — копия в Telegram от бота портала: номер запроса '
    + 'ссылкой, отдел и о чём запрос. Включается каждому своя.';

export default function NotifyPanel({ api, toast, tezLinks = false }) {
    const [state, setState] = useState(null);
    const [failed, setFailed] = useState('');
    const [busy, setBusy] = useState('');

    const load = useCallback(() => {
        setFailed('');
        return api.notify()
            .then(({ data }) => setState(data))
            .catch((error) => setFailed(errorText(error, 'Настройки уведомлений не загрузились')));
    }, [api]);
    useEffect(() => { load(); }, [load]);

    // Тумблер переключается сразу; ответ сервера кладёт настоящее состояние, не вышло — назад и тост.
    const saveKinds = async (kinds, marker) => {
        if (busy) return;
        setBusy(marker);
        setState((prev) => ({ ...prev, kinds }));
        try {
            const { data } = await api.saveNotify(kinds);
            setState(data);
        } catch (error) {
            toast(errorText(error, 'Не удалось сохранить'), 'error');
            load();
        } finally {
            setBusy('');
        }
    };
    const toggle = (kind) => {
        const chosen = new Set(state.kinds || []);
        if (chosen.has(kind)) chosen.delete(kind); else chosen.add(kind);
        saveKinds((state.available || []).map((item) => item.value).filter((value) => chosen.has(value)), kind);
    };
    // Главный тумблер: всё, что доступно, или ничего.
    const toggleAll = (on) => saveKinds(on ? (state.available || []).map((item) => item.value) : [], 'all');

    const saveSound = async (patch) => {
        if (busy) return;
        const next = { ...state.sound, ...patch };
        setBusy('sound');
        setState((prev) => ({ ...prev, sound: next }));
        try {
            const { data } = await api.saveSound({ enabled: next.enabled, name: next.name });
            setState(data);
            announceSoundChange({ enabled: data.sound.enabled, name: data.sound.name });
            if (patch.name && data.sound.enabled) playRequestSound(data.sound.name);
        } catch (error) {
            toast(errorText(error, 'Не удалось сохранить'), 'error');
            load();
        } finally {
            setBusy('');
        }
    };

    if (failed && !state) {
        return (
            <div className={iosCard}>
                <EmptyState title={failed}>
                    <button type="button" onClick={load} className={`${iosBtnSecondary} mt-4`}>Повторить</button>
                </EmptyState>
            </div>
        );
    }
    if (!state) return <Spinner text="Загружаем уведомления…" />;

    const link = botLink(state.bot_username);
    const picked = new Set(state.kinds || []);
    const available = state.available || [];
    const anyOn = available.some((item) => picked.has(item.value));
    const sound = state.sound || null;
    return (
        <div className="mx-auto w-full max-w-2xl space-y-3">
            {!state.has_telegram && (
                <div className="flex flex-wrap items-center gap-3 rounded-2xl bg-amber-50 px-4 py-3 ring-1 ring-amber-100">
                    <div className="min-w-0 flex-1">
                        <div className="text-[13.5px] font-semibold text-amber-900">Telegram не привязан — копии не придут</div>
                        <div className="text-[12.5px] text-amber-800">
                            Откройте бота портала и войдите своим логином и паролем — после этого уведомления начнут приходить.
                        </div>
                    </div>
                    {link && (
                        <a href={link} target="_blank" rel="noopener noreferrer" className={iosBtnSecondary}>
                            <Send size={14} /> Открыть бота
                        </a>
                    )}
                </div>
            )}
            <section className="space-y-1.5">
                <div className={`${iosGroupLabel} flex items-center`}>
                    <span>Присылать в Telegram</span>
                    <InfoHint side="left" className="ml-1.5 align-middle" text={HINT} />
                </div>
                <div className={`${iosCard} divide-y divide-slate-100`}>
                    {available.length > 0 && (
                        <div className="flex items-center justify-between gap-4 px-4 py-3.5">
                            <span className="min-w-0">
                                <span className="block text-[14px] font-semibold text-slate-900">Получать уведомления в Telegram</span>
                                <span className="block text-[12.5px] text-slate-500">
                                    {anyOn ? 'Включено — ниже можно выбрать, о чём именно.' : 'Выключено: в Telegram ничего не приходит, только колокол портала.'}
                                </span>
                            </span>
                            <IosToggle checked={anyOn} disabled={Boolean(busy)} ariaLabel="Получать уведомления в Telegram"
                                       onChange={(on) => toggleAll(on)} />
                        </div>
                    )}
                    {available.length ? available.map((item) => (
                        <div key={item.value} className="flex items-center justify-between gap-4 px-4 py-3">
                            <span className="min-w-0 text-[13.5px] text-slate-800">{item.label}</span>
                            <IosToggle checked={picked.has(item.value)} disabled={Boolean(busy)} ariaLabel={item.label}
                                       onChange={() => toggle(item.value)} />
                        </div>
                    )) : (
                        <div className="px-4 py-3 text-[13px] text-slate-500">
                            Уведомлять пока не о чем: вы не автор запросов и не состоите в отделе-получателе.
                        </div>
                    )}
                </div>
            </section>
            {sound && (
                <section className="space-y-1.5">
                    <div className={`${iosGroupLabel} flex items-center`}>
                        <span>Звук</span>
                        <InfoHint side="left" className="ml-1.5 align-middle"
                                  text="Звучит, когда приходит новый запрос в ваш отдел, отвечают по вашему запросу или меняют его статус. В любом разделе портала и в карточке iCORE Phone, пока они открыты." />
                    </div>
                    <div className={`${iosCard} divide-y divide-slate-100`}>
                        <div className="flex items-center justify-between gap-4 px-4 py-3">
                            <span className="min-w-0 text-[13.5px] text-slate-800">Звуковое уведомление</span>
                            <IosToggle checked={Boolean(sound.enabled)} disabled={Boolean(busy)} ariaLabel="Звуковое уведомление"
                                       onChange={(enabled) => saveSound({ enabled })} />
                        </div>
                        <div className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
                            <span className="min-w-0 text-[13.5px] text-slate-800">Мелодия</span>
                            <div className="flex items-center gap-2">
                                <CustomSelect variant="ios" value={sound.name} options={sound.options || []} className="w-48"
                                              onChange={(name) => name && saveSound({ name })} disabled={Boolean(busy) || !sound.enabled}
                                              ariaLabel="Мелодия уведомления" />
                                <button type="button" onClick={() => playRequestSound(sound.name)} className={iosBtnSecondary}
                                        aria-label="Прослушать мелодию" title="Прослушать">
                                    <Play size={14} /> Прослушать
                                </button>
                            </div>
                        </div>
                    </div>
                </section>
            )}
            {/* Связь с аккаунтом внутреннего чата Тез (18.12.2026) — только если она есть. */}
            {tezLinks && <TezLinksMine api={api} toast={toast} />}
        </div>
    );
}
