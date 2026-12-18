/* Карточка звонка: аккаунт → причина → комментарий → «Сохранить» (задача #335, п. 2–3).
 *
 * Запрос в другой отдел — прямо здесь, без отдельного окна (владелец, 18.12.2026: «почему сразу нельзя
 * отправить запрос? … чтобы перехода отдельного для составления запроса не нужно было»): причина, которую
 * решает другой отдел, добавляет блок запроса (CardRequests), текст запроса — комментарий карточки,
 * уходит он главной кнопкой «Отправить и сохранить». Выбор причины — ReasonPicker: по одному уровню, как
 * «Настройки» в iOS (тот же день: «выходит всё сразу, это не так удобно»; из трёх вариантов владелец выбрал
 * «Список» и попросил плавные анимации — переходы и высоты в motion.jsx).
 *
 * Порядок на экране — порядок работы оператора. Аккаунт: то, что уже привязано к номеру
 * (и что нашёл TEZ APP), — выбором; нет ни одного — одно поле «Вставьте ссылку на аккаунт».
 * У звонившего аккаунта нет вовсе — строка «Аккаунта нет» (владелец, 12.11.2026).
 * Причины появляются после выбора аккаунта или этой отметки. Всё, что оператор вносит, сохраняется само
 * (черновик уходит на сервер с паузой 0,7 с), кнопка внизу только заканчивает карточку.
 *
 * Причины и комментарий держатся здесь, а не берутся из ответа сервера на каждое действие:
 * ответ на выбор аккаунта, пришедший посреди набора комментария, не должен стирать буквы.
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Check, ExternalLink, Link2, Loader2, Plus, Unlink, X } from 'lucide-react';

import CustomSelect from '../components/ui/CustomSelect';
import {
    IosBadge, IosHint, IosSegmented, iosBtnPrimary, iosCard, iosGroupLabel, iosInput,
} from '../components/ui/ios';
import CardRecord from '../components/client_cards/CardRecord';
import ReasonPicker from '../components/client_cards/ReasonPicker';
import { AutoHeight, useAppear } from '../components/client_cards/motion';
import {
    ACCOUNT_STATUS_CLASSES, AUDIENCES, NO_ACCOUNT_LABEL, accountOriginHint, accountRowLines, accountTitle,
    callerOptions, cardAudience, categoriesOfDirection, errorText, fmtDate, looksLikeAccountLink, reasonsOfAudience,
    requestTitle, tezNotice, toggleTopic, topicLabel, topicsOfAudience, topicsPayload,
} from '../components/client_cards/cardRules';
import { mainButtonLabel } from '../components/client_cards/cardRequestDraft';
import CardRequests from './CardRequests';
import { RequestBadge } from '../components/client_cards/ui';
import { KAZAKHSTAN_CITY_OPTIONS } from '../utils/kazakhstanCities';

const AUTOSAVE_MS = 700;

/* Плашка выбранной причины: появляется мягко, «×» убирает причину. */
function TopicChip({ topic, onRemove }) {
    const ref = useAppear();
    const label = topicLabel(topic);
    return (
        <span ref={ref}
              className="inline-flex max-w-full items-center gap-1 rounded-lg bg-blue-50 py-1 pl-2 pr-1 text-[12.5px] font-medium text-blue-700 ring-1 ring-inset ring-blue-200">
            <Check size={13} className="shrink-0 text-blue-600" aria-hidden="true" />
            <span className="min-w-0 break-words">{label}</span>
            <button type="button" aria-label={`Убрать причину «${label}»`} onClick={onRemove}
                    className="grid h-5 w-5 shrink-0 place-items-center rounded-md text-blue-400 transition-colors duration-200 hover:bg-blue-100 hover:text-blue-700">
                <X size={12} />
            </button>
        </span>
    );
}

/* Строка аккаунта. Под именем — то, по чему оператор отличает один аккаунт номера от другого:
   город и статус из Тез (удалён, заблокирован, отклонён — красным; ждёт проверки или допущен
   не полностью — жёлтым), номер из профиля, если звонят не с него. Регистрация и последняя
   поездка — только у выбранного: остальным строкам они не помогают выбрать. Ничего из этого
   не обрезается многоточием: длинное имя и строки под ним переносятся. */
function AccountRow({ account, cardPhone, picked, busy, onPick, onUnlink, onOpen }) {
    const link = account.link;
    const lines = accountRowLines(account, cardPhone, picked);
    const origin = accountOriginHint(account, cardPhone);
    return (
        <div className={`flex items-center gap-2 rounded-xl px-2.5 py-2 transition ${picked ? 'bg-blue-50 ring-1 ring-blue-200/80' : 'hover:bg-slate-50'}`}>
            <button type="button" onClick={onPick} disabled={busy} aria-pressed={picked}
                    className="flex min-w-0 flex-1 items-center gap-2.5 text-left">
                <span className={`grid h-5 w-5 shrink-0 place-items-center rounded-full ring-1 transition ${
                    picked ? 'bg-blue-600 text-white ring-blue-600' : 'bg-white text-transparent ring-slate-300'}`}>
                    <Check size={12} strokeWidth={3} />
                </span>
                <span className="min-w-0 flex-1">
                    <span className="flex items-baseline gap-1.5">
                        <IosBadge className="shrink-0 !px-2 !py-0.5">{account.kind_label}</IosBadge>
                        <span className="min-w-0 break-words text-[13.5px] font-medium leading-snug text-slate-900">{accountTitle(account)}</span>
                    </span>
                    {(lines.city || lines.status) && (
                        <span className="mt-0.5 block text-[12px] text-slate-500">
                            {lines.city}{lines.city && lines.status ? ' · ' : ''}
                            {lines.status && <span className={ACCOUNT_STATUS_CLASSES[lines.tone] || ''}>{lines.status}</span>}
                        </span>
                    )}
                    {lines.otherPhone && (
                        <span className="block text-[12px] text-slate-500">
                            В профиле другой номер: <span className="whitespace-nowrap">{lines.otherPhone}</span>
                        </span>
                    )}
                    {lines.dates.length > 0 && (
                        <span className="block text-[12px] text-slate-500">
                            {lines.dates.map((part, index) => (
                                <React.Fragment key={part}>
                                    {index > 0 && ', '}<span className="whitespace-nowrap">{part}</span>
                                </React.Fragment>
                            ))}
                        </span>
                    )}
                </span>
            </button>
            {origin && <IosHint text={origin} label="Откуда привязка" align="right" />}
            <button type="button" onClick={onOpen} aria-label="Открыть аккаунт в админке Тез" title="Открыть в админке Тез"
                    className="grid h-7 w-7 shrink-0 place-items-center rounded-lg text-slate-400 hover:bg-slate-100 hover:text-blue-600">
                <ExternalLink size={14} />
            </button>
            {link?.can_unlink && (
                <button type="button" onClick={onUnlink} disabled={busy} aria-label="Отвязать аккаунт от номера"
                        title="Отвязать от номера"
                        className="grid h-7 w-7 shrink-0 place-items-center rounded-lg text-slate-400 hover:bg-rose-50 hover:text-rose-600">
                    <Unlink size={14} />
                </button>
            )}
        </div>
    );
}

/* «Аккаунта нет»: звонивший не зарегистрирован в Тез (ошибся номером, спрашивает про
   регистрацию). Та же строка-выбор, что у аккаунтов: отмечается и снимается одним нажатием. */
function NoAccountRow({ picked, busy, divided, onPick }) {
    return (
        <div className={divided ? 'border-t border-slate-100 pt-1' : ''}>
            <div className={`flex items-center gap-2 rounded-xl px-2.5 py-2 transition ${picked ? 'bg-blue-50 ring-1 ring-blue-200/80' : 'hover:bg-slate-50'}`}>
                <button type="button" onClick={onPick} disabled={busy} aria-pressed={picked}
                        className="flex min-w-0 flex-1 items-center gap-2.5 text-left">
                    <span className={`grid h-5 w-5 shrink-0 place-items-center rounded-full ring-1 transition ${
                        picked ? 'bg-blue-600 text-white ring-blue-600' : 'bg-white text-transparent ring-slate-300'}`}>
                        <Check size={12} strokeWidth={3} />
                    </span>
                    <span className="min-w-0 truncate text-[13.5px] font-medium text-slate-900">{NO_ACCOUNT_LABEL}</span>
                </button>
                <IosHint align="right" label="Когда отмечать «Аккаунта нет»"
                         text="У звонившего нет аккаунта в Тез: ошибся номером или спрашивает про регистрацию. Карточка сохранится без аккаунта — причину всё равно выберите. В отчёте такие обращения идут отдельной строкой." />
            </div>
        </div>
    );
}

/* Под списком аккаунтов — что ответил Тез (cardRules.tezNotice): не ответил — с кнопкой спросить
   ещё раз; проверил номер и аккаунтов нет — пустой список это ответ Тез, а не сбой; поиск выключен,
   а водитель на номере есть. */
function TezNotice({ tez, accounts, account, noAccount, onRetry }) {
    const kind = tezNotice(tez, accounts, account, noAccount);
    if (kind === 'failed') {
        return (
            <p className="px-1 text-[12px] text-amber-700">
                {tez.error}. Показаны аккаунты, привязанные к номеру ранее.
                {onRetry && (
                    <button type="button" onClick={onRetry} className="ml-1.5 font-medium text-blue-600 hover:underline">
                        Проверить ещё раз
                    </button>
                )}
            </p>
        );
    }
    if (kind === 'empty') {
        return (
            <p className="px-1 text-[12px] text-slate-500">
                В Тез на этом номере аккаунтов нет. Зарегистрирован на другой номер — вставьте ссылку на его аккаунт; не зарегистрирован — отметьте «Аккаунта нет».
            </p>
        );
    }
    if (kind === 'driver') {
        const hint = tez.driver_hint;
        return (
            <p className="px-1 text-[12px] text-slate-600">
                В Тез на этом номере есть аккаунт водителя
                {hint.registered_at ? ` (регистрация ${fmtDate(hint.registered_at)})` : ''} — найдите его в админке и вставьте ссылку.
            </p>
        );
    }
    return null;
}

export default function CallCard({
    api, bundle, boot, toast, onBundle, onCompleted, onOpenExternal, tezPending = false, onRetryTez = null,
    onOpenRequest = null,
}) {
    const { card, accounts, account, requests } = bundle;
    const cardId = card.id;
    const limits = boot.limits || {};
    const topicsLimit = limits.topics || 5;

    const [topics, setTopics] = useState(card.topics || []);
    const [comment, setComment] = useState(card.comment || '');
    const [city, setCity] = useState(card.city || '');
    const [link, setLink] = useState('');
    const [linkOpen, setLinkOpen] = useState(false);
    const [busy, setBusy] = useState('');
    // Кто звонит, если это называет оператор: при «Аккаунта нет» — водитель, клиент или
    // третье лицо; при выбранном аккаунте — «звонит не он сам, а третье лицо». '' — не называл.
    const [callerKind, setCallerKind] = useState('');
    // Запросы, которые уйдут главной кнопкой, и чего в них не хватает (CardRequests).
    const [pending, setPending] = useState([]);
    const [requestProblems, setRequestProblems] = useState({});
    const requestsRef = useRef(null);

    const draftRef = useRef({ topics, comment });
    draftRef.current = { topics, comment };
    const dirtyRef = useRef(false);
    const bundleRef = useRef(onBundle);
    bundleRef.current = onBundle;

    // Другая карточка на экране — черновик берём из неё.
    useEffect(() => {
        setTopics(card.topics || []);
        setComment(card.comment || '');
        setCity(card.city || '');
        setLink('');
        setLinkOpen(false);
        setCallerKind('');
        dirtyRef.current = false;
        // Только смена карточки: правки сервера в той же карточке черновик не перезаписывают.
        // eslint-disable-next-line react-hooks/exhaustive-deps
    }, [cardId]);
    // Город аккаунта мог прийти из Тез уже после открытия карточки.
    useEffect(() => { if (card.city) setCity(card.city); }, [card.city]);

    const flush = useCallback(async () => {
        if (!dirtyRef.current) return true;
        dirtyRef.current = false;
        const draft = draftRef.current;
        try {
            const { data } = await api.saveCard(cardId, { topics: topicsPayload(draft.topics), comment: draft.comment });
            bundleRef.current(data);
            return true;
        } catch (error) {
            dirtyRef.current = true;
            toast(errorText(error, 'Карточка не сохранилась'), 'error');
            return false;
        }
    }, [api, cardId, toast]);

    useEffect(() => {
        if (!dirtyRef.current) return undefined;
        const timer = setTimeout(flush, AUTOSAVE_MS);
        return () => clearTimeout(timer);
    }, [topics, comment, flush]);
    // Карточку сменили или окно закрыли — несохранённое дописываем.
    useEffect(() => () => { flush(); }, [flush]);

    const edit = (setter) => (value) => { dirtyRef.current = true; setter(value); };

    const run = async (name, work) => {
        if (busy) return null;
        setBusy(name);
        try {
            const { data } = await work();
            onBundle(data);
            return data;
        } catch (error) {
            toast(errorText(error), 'error');
            return null;
        } finally {
            setBusy('');
        }
    };

    const attach = async () => {
        const value = link.trim();
        if (!value) return;
        const data = await run('link', () => api.attachLink(cardId, value));
        if (data) {
            setLink('');
            setLinkOpen(false);
        }
    };

    const saveCity = async (value) => {
        setCity(value);
        if (!account || value === (card.city || '')) return;
        await run('city', () => api.saveCard(cardId, { city: value }));
    };

    // Главная кнопка: сначала уходят запросы карточки (если есть), потом карточка сохраняется.
    // Запрос не ушёл — карточка остаётся открытой, у полей видно, чего не хватает.
    const complete = async () => {
        if (busy) return;
        setBusy('complete');
        try {
            if (!(await flush())) return;
            if (pending.length && requestsRef.current) {
                const result = await requestsRef.current.send();
                if (result.created.length) {
                    const named = result.created.map(({ request }) => `№${request.id}${request.destination_title ? ` в «${request.destination_title}»` : ''}`);
                    toast(result.created.length > 1 ? `Отправлены запросы ${named.join(', ')}` : `Запрос ${named[0]} отправлен`, 'success');
                    const failed = result.created.find((item) => item.delivery_error);
                    if (failed) toast(`Запрос создан, но не дошёл до Telegram-группы: ${failed.delivery_error}`, 'error');
                    const { data } = await api.cardBundle(cardId);
                    onBundle(data);
                }
                if (!result.ok) {
                    if (result.error) toast(result.error, 'error');
                    return;
                }
            }
            const { data } = await api.completeCard(cardId);
            onBundle(data);
            onCompleted(data);
        } catch (error) {
            toast(errorText(error, 'Карточка не сохранилась'), 'error');
        } finally {
            setBusy('');
        }
    };

    // У водителей, клиентов и третьих лиц свои причины. Карточка открывает ветку выбранного
    // аккаунта; звонит не он сам — оператор переключает на «Третье лицо». При «Аккаунта нет»
    // звонящего называет оператор. Переключателя нет, когда выбирать не из чего.
    const accountKind = account?.kind || '';
    // Причины направления звонка (18.12.2026): у исходящих своё дерево, пока оно пустое — причины входящих.
    const cardCategories = useMemo(() => categoriesOfDirection(boot.categories, card.direction),
        [boot.categories, card.direction]);
    const whoOptions = useMemo(() => callerOptions(cardCategories, accountKind), [cardCategories, accountKind]);
    const audience = cardAudience({
        options: whoOptions, picked: callerKind, topics, categories: cardCategories, accountKind });
    const reasons = useMemo(() => reasonsOfAudience(cardCategories, audience), [cardCategories, audience]);
    // Аккаунт сменили с водителя на клиента (или наоборот) — причины чужой ветки уходят и с
    // экрана: сервер снял их с карточки в том же действии.
    useEffect(() => {
        if (!accountKind) return;
        setTopics((prev) => {
            const own = topicsOfAudience(prev, boot.categories, accountKind);
            return own.length === prev.length ? prev : own;
        });
    }, [accountKind, boot.categories]);
    // Названный оператором звонящий — заново только при смене вида аккаунта. От справочника
    // причин сброс зависеть не должен: страница перечитывает его в фоне раз в 45 секунд, и
    // выбранное «Третье лицо» само возвращалось бы к ветке аккаунта.
    useEffect(() => { setCallerKind(''); }, [accountKind]);
    // Город, записанный раньше и не входящий в справочник, остаётся в списке — иначе он бы пропал с экрана.
    const cityOptions = useMemo(() => (
        city && !KAZAKHSTAN_CITY_OPTIONS.some((option) => option.value === city)
            ? [{ value: city, label: city }, ...KAZAKHSTAN_CITY_OPTIONS] : KAZAKHSTAN_CITY_OPTIONS
    ), [city]);
    // Оператор отметил «Аккаунта нет» — дальше карточка идёт так же, как с аккаунтом.
    const noAccount = Boolean(card.no_account) && !account;
    const personKnown = Boolean(account) || noAccount;
    const missing = !personKnown ? 'Выберите аккаунт или отметьте «Аккаунта нет»'
        : !topics.length ? 'Выберите причину обращения' : '';
    const requestMissing = Object.keys(requestProblems).length;
    // Город отдал сам Тез — поля «Город» нет. Тез ответил без города — город указывает оператор
    // и может исправить ошибку (сервер отличает одно от другого: city_from_tez).
    const cityKnownFromTez = Boolean(account?.city_from_tez && account?.city);
    const showLinkField = !accounts.length || linkOpen;
    const done = card.status === 'done';

    return (
        <div className="space-y-4 pb-24">
            {/* ── Запись разговора: звонок кончился — его можно переслушать и по нему дозаполнить
                карточку. Ради этого незаполненная карточка и лежит в черновиках. ── */}
            {boot.records && card.answered_at && (card.ended_at || card.state === 'overdue') && (
                <section className="space-y-1.5">
                    <div className={iosGroupLabel}>Запись разговора</div>
                    <div className={`${iosCard} p-3`}>
                        <CardRecord api={api} cardId={cardId} />
                    </div>
                </section>
            )}

            {/* ── Аккаунт ─────────────────────────────────────────────────────── */}
            <section className="space-y-1.5">
                <div className="flex items-center justify-between">
                    <div className={iosGroupLabel}>Аккаунт</div>
                    {tezPending && (
                        <span className="flex items-center gap-1.5 text-[11.5px] text-slate-400">
                            <Loader2 size={12} className="animate-spin" /> проверяем номер в Тез
                        </span>
                    )}
                </div>
                <div className={`${iosCard} space-y-1 p-2`}>
                    {accounts.map((item) => (
                        <AccountRow key={item.id} account={item} cardPhone={card.phone} picked={item.id === card.account_id} busy={Boolean(busy)}
                                    onPick={() => run('account', () => api.chooseAccount(cardId, item.id === card.account_id ? null : item.id))}
                                    onUnlink={() => run('unlink', () => api.unlink(cardId, item.link.id))}
                                    onOpen={() => onOpenExternal(item.url)} />
                    ))}
                    {/* Выбранный аккаунт, который от номера уже отвязали, — всё равно показываем. */}
                    {account && !accounts.some((item) => item.id === account.id) && (
                        <AccountRow account={account} cardPhone={card.phone} picked busy={Boolean(busy)}
                                    onPick={() => run('account', () => api.chooseAccount(cardId, null))}
                                    onUnlink={() => {}} onOpen={() => onOpenExternal(account.url)} />
                    )}
                    {showLinkField ? (
                        <div className={accounts.length ? 'border-t border-slate-100 pt-2' : ''}>
                            <div className="flex items-center gap-2 px-0.5">
                                <label className="relative block min-w-0 flex-1">
                                    <Link2 size={14} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" aria-hidden="true" />
                                    <input value={link} onChange={(event) => setLink(event.target.value)}
                                           onKeyDown={(event) => { if (event.key === 'Enter') attach(); }}
                                           placeholder="Вставьте ссылку на аккаунт" autoFocus={linkOpen}
                                           className={`${iosInput} pl-8`} aria-label="Ссылка на аккаунт в админке Тез" />
                                </label>
                                <button type="button" onClick={attach} disabled={Boolean(busy) || !link.trim()} className={iosBtnPrimary}>
                                    {busy === 'link' ? <Loader2 size={14} className="animate-spin" /> : 'Привязать'}
                                </button>
                                <IosHint align="right" label="Какая ссылка нужна"
                                         text={`Откройте водителя или клиента в админке Тез и скопируйте адрес страницы, например ${boot.link_example}. Аккаунт закрепится за этим номером и в следующий раз подтянется сам.`} />
                            </div>
                            {link.trim() && !looksLikeAccountLink(link) && (
                                <p className="mt-1 px-1 text-[11.5px] text-amber-700">Похоже, это не ссылка на аккаунт из админки Тез.</p>
                            )}
                        </div>
                    ) : (
                        <button type="button" onClick={() => setLinkOpen(true)}
                                className="flex w-full items-center gap-1.5 rounded-xl px-2.5 py-2 text-[12.5px] font-medium text-blue-600 hover:bg-blue-50">
                            <Plus size={14} /> Другой аккаунт
                        </button>
                    )}
                    <NoAccountRow picked={noAccount} busy={Boolean(busy)} divided
                                  onPick={() => run('account', () => (noAccount ? api.chooseAccount(cardId, null) : api.noAccount(cardId)))} />
                </div>
                <TezNotice tez={bundle.tez} accounts={accounts} account={account} noAccount={noAccount}
                           onRetry={onRetryTez && !tezPending ? onRetryTez : null} />
                {account && !cityKnownFromTez && (
                    <div className="flex items-center gap-2 px-1 pt-1">
                        <span className="shrink-0 text-[12.5px] text-slate-500">Город</span>
                        <CustomSelect variant="ios" searchable value={city} onChange={saveCity} options={cityOptions}
                                      placeholder="Город аккаунта" searchPlaceholder="Найти город" ariaLabel="Город аккаунта"
                                      className="min-w-0 flex-1" disabled={Boolean(busy)} />
                        <IosHint align="right" label="Зачем город"
                                 text="Нужен для отчёта по городам. Указывается один раз — запомнится за аккаунтом." />
                    </div>
                )}
            </section>

            {/* ── Причина обращения — после выбора аккаунта (или отметки «Аккаунта нет») ── */}
            {personKnown && (
                <section className="space-y-1.5">
                    <div className="flex items-center justify-between gap-2">
                        <div className={iosGroupLabel}>Причина обращения</div>
                        {/* Кто звонит: от этого зависит ветка причин. С аккаунтом — он сам или третье
                            лицо; без аккаунта подсказать некому — называет оператор. */}
                        {whoOptions.length > 1 && (
                            <span className="flex items-center gap-1.5">
                                <IosSegmented size="xs" value={audience} options={whoOptions} onChange={setCallerKind}
                                              ariaLabel="Кто звонит" />
                                <IosHint align="right" label="Зачем выбирать, кто звонит"
                                         text="У водителей, клиентов и третьих лиц свои причины обращений. Третье лицо — звонит не сам водитель или клиент: родственник, очевидец, другая служба." />
                            </span>
                        )}
                    </div>
                    <div className={`${iosCard} p-3`}>
                        {/* Выбранные причины — плашками над выбором; ряд вырастает плавно, без скачка. */}
                        <AutoHeight>
                            {topics.length > 0 && (
                                <div className="flex flex-wrap gap-1.5 pb-2">
                                    {topics.map((topic) => (
                                        <TopicChip key={`${topic.category_id}:${topic.subcategory_id ?? 0}`} topic={topic}
                                                   onRemove={() => edit(setTopics)(topics.filter((item) => item !== topic))} />
                                    ))}
                                </div>
                            )}
                        </AutoHeight>
                        {!cardCategories.length && (
                            <p className="text-[12.5px] text-slate-500">
                                Причины ещё не заведены — их добавляет руководитель в разделе «Запросы КЦ» → «Настройки».
                            </p>
                        )}
                        {cardCategories.length > 0 && !audience && (
                            <p className="text-[12.5px] text-slate-500">Выберите, кто звонит, — у каждого свои причины.</p>
                        )}
                        {cardCategories.length > 0 && audience && !reasons.length && (
                            <p className="text-[12.5px] text-slate-500">
                                Причины для {AUDIENCES.find((item) => item.value === audience)?.many} ещё не заведены — их добавляет руководитель в разделе «Запросы КЦ» → «Настройки».
                            </p>
                        )}
                        {reasons.length > 0 && (
                            <ReasonPicker reasons={reasons} topics={topics} limit={topicsLimit}
                                          resetKey={`${cardId}:${audience}`}
                                          onToggle={(branch) => edit(setTopics)(toggleTopic(topics, branch, topicsLimit))} />
                        )}
                    </div>
                </section>
            )}

            {personKnown && (
                <section className="space-y-1.5" data-field="body">
                    <div className={iosGroupLabel}>
                        Комментарий
                        {pending.length > 0 && <span className="ml-1.5 font-normal normal-case tracking-normal text-slate-400">· уйдёт и в запрос</span>}
                    </div>
                    <textarea value={comment} onChange={(event) => edit(setComment)(event.target.value)}
                              rows={3} maxLength={limits.comment || 4000} placeholder="Что сказал человек и чем закончился разговор"
                              className={`${iosInput} resize-y bg-white ${requestProblems.body ? 'ring-2 ring-rose-300' : 'ring-1 ring-slate-200/70'}`} />
                    {requestProblems.body && <p className="px-1 text-[12px] text-rose-600">{requestProblems.body}</p>}
                </section>
            )}

            {personKnown && (
                <section className="space-y-1.5">
                    {/* Запросы из этой карточки: статус и кто ведёт; нажатие — переписка (IC-370, п. 2:
                        «отслеживать статус, читать ответ и дополнять информацию через карточку клиента»). */}
                    {requests.length > 0 && (
                        <ul className="space-y-1">
                            {requests.map((request) => (
                                <li key={request.id}>
                                    <button type="button" onClick={() => onOpenRequest?.(request.id)} disabled={!onOpenRequest}
                                            className={`${iosCard} flex w-full items-center justify-between gap-2 px-3 py-2 text-left text-[12.5px] transition hover:bg-slate-50 active:scale-[0.99]`}>
                                        <span className="min-w-0">
                                            <span className="block truncate text-slate-700">{requestTitle(request)}</span>
                                            {(request.type_title || request.assignee_name) && (
                                                <span className="block truncate text-[11.5px] text-slate-400">
                                                    {[request.type_title, request.assignee_name].filter(Boolean).join(' · ')}
                                                </span>
                                            )}
                                        </span>
                                        <RequestBadge request={request} />
                                    </button>
                                </li>
                            ))}
                        </ul>
                    )}
                </section>
            )}

            {personKnown && (
                // Блок запроса появляется и убирается плавно — то, что ниже, не прыгает.
                <AutoHeight>
                    <CardRequests ref={requestsRef} api={api} card={card} topics={topics} categories={boot.categories}
                                  destinations={boot.destinations} destinationRequired={Boolean(boot.destination_required)}
                                  defaultDestinationId={boot.default_destination_id ?? null} limits={limits} comment={comment}
                                  requests={requests} onOpenRequest={onOpenRequest} onPending={setPending} onProblems={setRequestProblems} />
                </AutoHeight>
            )}

            {/* ── Низ окна: чего не хватает и главная кнопка ────────────────── */}
            <div className="fixed inset-x-0 bottom-0 z-20 border-t border-slate-200/70 bg-white/90 px-4 py-3 backdrop-blur">
                <div className="mx-auto flex w-full max-w-2xl items-center gap-3">
                    {requestMissing > 0 ? (
                        <span className="min-w-0 flex-1 text-[12.5px] font-medium text-rose-600">Не хватает: {requestMissing}</span>
                    ) : (
                        <span className="min-w-0 flex-1 text-[12px] text-slate-500">{missing}</span>
                    )}
                    <button type="button" onClick={complete} disabled={Boolean(missing) || busy === 'complete'} className={iosBtnPrimary}>
                        {busy === 'complete' ? <Loader2 size={15} className="animate-spin" /> : <Check size={15} />}
                        {mainButtonLabel(pending, card)}
                    </button>
                </div>
            </div>

            {done && <span className="sr-only">Карточка заполнена</span>}
        </div>
    );
}
