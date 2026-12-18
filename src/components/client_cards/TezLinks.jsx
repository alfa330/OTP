/* Связь аккаунтов Тез с учётками iCORE (18.12.2026) — то, что видно в портале.
 *
 * Владелец: «продумать и сделать вариант связи операторских наших аккаунтов с их аккаунтами
 * безопасно через email». Тез просит связь для своего пользователя и называет его почту; iCORE
 * шлёт сотруднику с этой почтой код, сотрудник вводит его в Тез (client_cards/partner.py). Здесь:
 *
 *   TezLinkBanner   — просьба Тез ждёт ответа: «Подтвердить» (если письмо не дошло) или «Это не
 *                     я». Только пока просьба есть — иначе баннера нет вовсе.
 *   TezLinksMine    — свои действующие связи в «Уведомлениях»: с каким аккаунтом Тез, «Отвязать».
 *   TezLinksSettings — руководителю во вкладке «Настройки»: все действующие связи отдела.
 *
 * Отвязать — двумя нажатиями (вторым — «Точно отвязать?»): заново связаться можно только кодом.
 */
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Link2, Loader2, MessagesSquare, Unlink } from 'lucide-react';

import InfoHint from '../common/InfoHint';
import { iosBtnPrimary, iosBtnSecondary, iosCard, iosGroupLabel } from '../ui/ios';
import { errorText, fmtWhen } from './cardRules';

const POLL_MS = 30000;
const CONFIRM_HINT = 'Связь нужна, чтобы запросы, которые вы создаёте во внутреннем чате Тез, попадали в «Запросы КЦ» '
    + 'от вашего имени. Код пришёл на вашу почту — его можно ввести в Тез, а можно подтвердить здесь. '
    + 'Подтверждайте, только если сами только что нажали «Связать» в Тез.';
const SETTINGS_HINT = 'Аккаунты внутреннего чата Тез, из которых операторы создают запросы. Связь подтверждается кодом '
    + 'на почту из карточки сотрудника. Снятая связь перестаёт действовать сразу.';

const accountName = (link) => (link.external_name ? `«${link.external_name}»` : `ID ${link.external_user_id}`);

/* Свежие связи с сервера: при открытии, раз в полминуты и при возврате во вкладку. */
const useLinks = (api, departmentId, { poll = false } = {}) => {
    const [data, setData] = useState(null);
    const [failed, setFailed] = useState(false);
    const seq = useRef(0);
    const load = useCallback(async () => {
        const mine = ++seq.current;
        try {
            const { data: next } = await api.partnerLinks(departmentId);
            if (mine === seq.current) {
                setData(next);
                setFailed(false);
            }
        } catch {
            if (mine === seq.current) setFailed(true);
        }
    }, [api, departmentId]);
    useEffect(() => {
        load();
        if (!poll) return undefined;
        const timer = setInterval(load, POLL_MS);
        const onFocus = () => { if (document.visibilityState === 'visible') load(); };
        document.addEventListener('visibilitychange', onFocus);
        return () => {
            clearInterval(timer);
            document.removeEventListener('visibilitychange', onFocus);
        };
    }, [load, poll]);
    return { data, failed, load, setData };
};

/* Кнопка «Отвязать» в два нажатия: второе — в течение 4 секунд. */
function RevokeButton({ busy, onRevoke }) {
    const [armed, setArmed] = useState(false);
    useEffect(() => {
        if (!armed) return undefined;
        const timer = setTimeout(() => setArmed(false), 4000);
        return () => clearTimeout(timer);
    }, [armed]);
    return (
        <button type="button" disabled={busy} data-armed={armed ? '1' : undefined}
                onClick={() => (armed ? onRevoke() : setArmed(true))}
                className={`inline-flex shrink-0 items-center gap-1 rounded-lg px-2.5 py-1 text-[12.5px] font-medium ring-1 ring-inset transition active:scale-[0.98] disabled:opacity-50 ${
                    armed ? 'bg-rose-50 text-rose-700 ring-rose-200' : 'bg-white text-slate-600 ring-slate-200/70 hover:bg-slate-50'}`}>
            {busy ? <Loader2 size={13} className="animate-spin" /> : <Unlink size={13} />}
            {armed ? 'Точно отвязать?' : 'Отвязать'}
        </button>
    );
}

function LinkRow({ link, showUser, busy, onRevoke }) {
    return (
        <div className="flex items-center gap-3 px-4 py-3" data-tez-link={link.id}>
            <MessagesSquare size={16} className="shrink-0 text-slate-400" aria-hidden="true" />
            <div className="min-w-0 flex-1">
                <div className="truncate text-[13.5px] text-slate-900">
                    {showUser ? <><span className="font-medium">{link.user_name}</span> · </> : null}
                    Тез {accountName(link)}
                </div>
                <div className="truncate text-[12px] text-slate-500">
                    {link.email} · с {fmtWhen(link.confirmed_at)}
                </div>
            </div>
            <RevokeButton busy={busy} onRevoke={onRevoke} />
        </div>
    );
}

/** Просьба Тез связать аккаунт — пока она ждёт ответа. */
export function TezLinkBanner({ api, toast }) {
    const { data, load } = useLinks(api, null, { poll: true });
    const [busy, setBusy] = useState('');
    const pending = (data?.mine || []).filter((item) => item.status === 'pending');
    if (!pending.length) return null;
    const act = async (link, kind) => {
        if (busy) return;
        setBusy(`${kind}:${link.id}`);
        try {
            if (kind === 'confirm') {
                await api.confirmPartnerLink(link.id);
                toast(`Аккаунт Тез ${accountName(link)} связан с вашей учётной записью`, 'success');
            } else {
                await api.declinePartnerLink(link.id);
                toast('Просьба отклонена — код больше не действует', 'success');
            }
        } catch (error) {
            toast(errorText(error, 'Не получилось — попробуйте ещё раз'), 'error');
        } finally {
            setBusy('');
            load();
        }
    };
    return (
        <div className="mb-4 space-y-2" data-tez-link-banner>
            {pending.map((link) => (
                <div key={link.id} className="flex flex-wrap items-center gap-3 rounded-2xl bg-blue-50 px-4 py-3 ring-1 ring-blue-100">
                    <Link2 size={18} className="shrink-0 text-blue-600" aria-hidden="true" />
                    <div className="min-w-0 flex-1">
                        <div className="flex items-center text-[13.5px] font-semibold text-slate-900">
                            Тез просит связать ваш аккаунт {accountName(link)}
                            <InfoHint side="left" className="ml-1.5 align-middle" text={CONFIRM_HINT} />
                        </div>
                        <div className="text-[12.5px] text-slate-600">
                            {link.email_sent ? `Код отправлен на ${link.email} — введите его в Тез или подтвердите здесь`
                                : 'Подтвердите здесь — письмо с кодом не отправлялось'}
                            {link.expires_at ? ` · до ${fmtWhen(link.expires_at)}` : ''}
                        </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                        <button type="button" disabled={Boolean(busy)} onClick={() => act(link, 'decline')}
                                className={`${iosBtnSecondary} py-1.5`}>
                            Это не я
                        </button>
                        <button type="button" disabled={Boolean(busy)} onClick={() => act(link, 'confirm')}
                                className={`${iosBtnPrimary} py-1.5`}>
                            {busy === `confirm:${link.id}` && <Loader2 size={14} className="animate-spin" />} Подтвердить
                        </button>
                    </div>
                </div>
            ))}
        </div>
    );
}

const useRevoke = (api, toast, load) => {
    const [busy, setBusy] = useState(null);
    const revoke = async (link) => {
        if (busy) return;
        setBusy(link.id);
        try {
            await api.revokePartnerLink(link.id);
            toast(`Связь с аккаунтом Тез ${accountName(link)} снята`, 'success');
        } catch (error) {
            toast(errorText(error, 'Не получилось снять связь'), 'error');
        } finally {
            setBusy(null);
            load();
        }
    };
    return { busy, revoke };
};

/** Свои связи — в «Уведомлениях». Связей нет — раздела нет. */
export function TezLinksMine({ api, toast }) {
    const { data, load } = useLinks(api, null);
    const { busy, revoke } = useRevoke(api, toast, load);
    const active = (data?.mine || []).filter((item) => item.status === 'active');
    if (!active.length) return null;
    return (
        <section className="space-y-1.5" data-tez-links-mine>
            <div className={`${iosGroupLabel} flex items-center`}>
                <span>Аккаунт Тез</span>
                <InfoHint side="left" className="ml-1.5 align-middle"
                          text="Запросы из внутреннего чата Тез создаются в iCORE от вашего имени. Отвяжите, если это не ваш аккаунт." />
            </div>
            <div className={`${iosCard} divide-y divide-slate-100`}>
                {active.map((link) => (
                    <LinkRow key={link.id} link={link} showUser={false} busy={busy === link.id} onRevoke={() => revoke(link)} />
                ))}
            </div>
        </section>
    );
}

/** Связи отдела — руководителю во вкладке «Настройки». */
export function TezLinksSettings({ api, toast, departmentId }) {
    const { data, failed, load } = useLinks(api, departmentId);
    const { busy, revoke } = useRevoke(api, toast, load);
    const items = data?.department || [];
    return (
        <section className="space-y-1.5" data-tez-links-settings>
            <div className={`${iosGroupLabel} flex items-center`}>
                <span>Связи с аккаунтами Тез</span>
                <InfoHint side="left" className="ml-1.5 align-middle" text={SETTINGS_HINT} />
            </div>
            <div className={`${iosCard} divide-y divide-slate-100`}>
                {!data && !failed && <div className="px-4 py-3 text-[13px] text-slate-500">Загружаем…</div>}
                {failed && !data && (
                    <div className="flex items-center justify-between gap-3 px-4 py-3 text-[13px] text-slate-500">
                        Связи не загрузились
                        <button type="button" onClick={load} className={`${iosBtnSecondary} py-1`}>Повторить</button>
                    </div>
                )}
                {data && !items.length && (
                    <div className="px-4 py-3 text-[13px] text-slate-500">Пока никто не связан.</div>
                )}
                {items.map((link) => (
                    <LinkRow key={link.id} link={link} showUser busy={busy === link.id} onRevoke={() => revoke(link)} />
                ))}
            </div>
            {data && data.email_configured === false && (
                <div className="px-1 text-[12px] text-slate-500">
                    Письма с кодом пока не отправляются — операторы подтверждают связь здесь, в разделе.
                </div>
            )}
        </section>
    );
}
