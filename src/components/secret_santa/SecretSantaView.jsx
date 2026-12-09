import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import axios from 'axios';
import { CalendarClock, Gift, Settings } from 'lucide-react';
import { APPLE_FONT } from '../ui/ios';
import InfoHint from '../common/InfoHint';
import SantaBackdrop from './SantaBackdrop';
import { SantaCard } from './SantaDecor';
import SantaGame from './SantaGame';
import SantaSettings from './SantaSettings';
import { errorText } from './santaModel';
import hatImage from './assets/hat.webp';
import igroupLogo from './assets/igroup-white.webp';
import './santa.css';

/*
 * Раздел «Тайный Санта» — новогодняя игра внутри отделов (постановка владельца
 * 24.11.2026). Участник: письмо → условия и пожелание → отсчёт до жеребьёвки →
 * хоровод конвертов → кому дарить и отсчёт до дня подарков (SantaGame).
 * Шестерёнка в углу шапки (SantaSettings, на месте содержимого раздела):
 * супер-админу — какие отделы участвуют, главе отдела — сроки игры своего
 * отдела и учёт его сотрудников (02.12.2026).
 *
 * Раздел целиком в новогоднем стиле (владелец 24.11.2026: «сделай сам раздел
 * полностью в новогоднем стиле… окно в самом разделе… анимации урезаны», затем
 * эскиз — «сделай в таком стиле», без Санты): корень занимает всю область
 * раздела от края до края (App.jsx снимает с неё поля), фон — ночная сцена
 * эскиза (SantaBackdrop) на высоту экрана, прилипшая к нему, а 3D-холст
 * SantaGame кладёт поверх всего корня — конверт прилетает с края экрана, а не
 * из рамки посреди раздела.
 *
 * Права решает сервер (secret_santa/access.py): экран рисует то, что разрешили
 * capabilities ответа, а не роль из профиля.
 */

const RULES = [
    'До срока напишите, что хотели бы получить, и подпишите условия участия. Пожелание потом не меняется.',
    'В день жеребьёвки придёт уведомление — вытяните конверт: в нём коллега из вашего отдела, ему вы и дарите.',
    'Подарите подарок в день подарков. Кто ваш Санта, вы не узнаете до самого праздника.',
];

// Игра отдела без жеребьёвки (владелец 09.12.2026, СЗоВ): участники видят друг друга с пожеланиями.
const RULES_NO_DRAW = [
    'До срока напишите, что хотели бы получить, и подпишите условия участия. Пожелание потом не меняется.',
    'Жеребьёвки нет: в разделе — все участники игры вашего отдела и их пожелания.',
    'Принесите подарок в день подарков.',
];

function createSantaApi(apiBaseUrl, headersRef) {
    const url = (path) => `${apiBaseUrl}/api/secret_santa${path}`;
    const config = () => ({ headers: headersRef.current ? headersRef.current() : {} });
    return {
        get: (path) => axios.get(url(path), config()),
        put: (path, body) => axios.put(url(path), body ?? {}, config()),
        post: (path, body) => axios.post(url(path), body ?? {}, config()),
        // Файл (выгрузка учёта): ссылкой его не скачать — портал авторизуется заголовком.
        download: (path) => axios.get(url(path), { ...config(), responseType: 'blob' }),
    };
}

export default function SecretSantaView({ apiBaseUrl, withAccessTokenHeader, showToast }) {
    const headersRef = useRef(withAccessTokenHeader);
    useEffect(() => { headersRef.current = withAccessTokenHeader; }, [withAccessTokenHeader]);
    const toastRef = useRef(showToast);
    useEffect(() => { toastRef.current = showToast; }, [showToast]);
    const toast = useCallback((...args) => toastRef.current?.(...args), []);
    const api = useMemo(() => createSantaApi(apiBaseUrl, headersRef), [apiBaseUrl]);

    // Корень раздела: на нём 3D-холст игры и от него считаются места конверта и подарка.
    const [stageEl, setStageEl] = useState(null);
    const [screen, setScreen] = useState(null);
    const [error, setError] = useState('');
    const [settingsShown, setSettingsShown] = useState(false);

    const reload = useCallback(() => api.get('')
        .then(({ data }) => { setError(''); return data; })
        .catch((requestError) => {
            setError(errorText(requestError, 'Раздел не открылся — обновите страницу'));
            return null;
        }), [api]);

    useEffect(() => {
        let alive = true;
        reload().then((data) => { if (alive && data) setScreen(data); });
        return () => { alive = false; };
    }, [reload]);

    const canSettings = Boolean(screen?.capabilities?.can_settings);
    const plays = Boolean(screen?.capabilities?.plays);
    // Кто ставит сроки или ведёт игру, но сам не играет, сразу видит настройки — смотреть ему больше нечего.
    const showSettings = canSettings && (settingsShown || !plays);
    // Глава отдела без сроков: просьба их выставить — прямо над игрой (без дат жеребьёвка не начнётся).
    const scheduleTodo = screen?.schedule_todo || [];

    // Отдел включили или выключили — экран перечитываем (мог включиться и свой).
    // Ведущий остаётся в настройках: включив свой отдел, он не должен вылететь в игру.
    const settingsChanged = useCallback(() => {
        setSettingsShown(true);
        reload().then((data) => { if (data) setScreen(data); });
    }, [reload]);

    let subtitle = '';
    if (screen) {
        // В настройках подзаголовок без «Отделов в игре»: так подписан сам список ниже.
        subtitle = `Новый год ${screen.new_year}`;
        if (!showSettings && screen.department?.name) subtitle = `${screen.department.name} · ${subtitle}`;
    }

    let body;
    if (error && !screen) {
        body = <SantaCard as="div" seed={5} className="mx-auto mt-8 w-full max-w-[600px] px-6 pb-6 text-center text-[14px] santa-text">{error}</SantaCard>;
    } else if (!screen) {
        body = <div className="mt-10 text-center text-[14px] santa-on-dark-muted">Открываем раздел…</div>;
    } else if (showSettings) {
        body = (
            <div className="mt-8">
                {!plays && (
                    <SantaCard as="div" seed={7} className="santa-settings-wrap mx-auto mb-8 w-full px-4 pb-4 text-[13.5px] santa-text">
                        {/* В СЗоВ играет состав (07.12.2026): супер-админ СЗоВ в него не входит, и
                            «включите отдел — и играйте» ему не обещаем. Сервер до этой правки
                            in_roster не присылает — тогда как раньше. */}
                        {!screen.capabilities?.can_manage
                            ? 'Вы ставите сроки игры отделу, который возглавляете. Сами вы играете в своём отделе, если его включат в игру.'
                            : !screen.department
                                ? 'Вы не числитесь в отделе: играют сотрудники отделов, включённых ниже.'
                                : (screen.in_roster ?? true)
                                    ? `Ваш отдел «${screen.department.name}» в игре не участвует — включите его ниже, чтобы играть самому.`
                                    : `Вы ведёте игру: в состав игры отдела «${screen.department.name}» вы не входите.`}
                    </SantaCard>
                )}
                <SantaSettings api={api} toast={toast} onChanged={settingsChanged} />
                {plays && (
                    <div className="mt-8 text-center">
                        <button type="button" className="santa-btn" onClick={() => setSettingsShown(false)}>
                            <Gift size={17} strokeWidth={2.2} aria-hidden="true" />
                            Вернуться к игре
                        </button>
                    </div>
                )}
            </div>
        );
    } else {
        body = (
            <>
                {scheduleTodo.length > 0 && (
                    <SantaCard as="div" seed={17} className="mx-auto mt-8 w-full max-w-[600px] px-5 pb-5 sm:px-6 santa-rise">
                        <div className="flex flex-wrap items-center gap-4">
                            <span className="santa-chip" aria-hidden="true"><CalendarClock size={18} strokeWidth={2.2} /></span>
                            <div className="min-w-0 flex-1">
                                <div className="santa-h2 text-[16px]">Назначьте сроки игры</div>
                                <p className="santa-muted mt-0.5 text-[13px]">
                                    {scheduleTodo.length === 1 ? `Отдел «${scheduleTodo[0].name}»: ` : ''}
                                    до какого дня принимаются письма, когда жеребьёвка, день подарков и сумма подарка. Без дат жеребьёвка не начнётся.
                                </p>
                            </div>
                            <button type="button" className="santa-btn santa-btn-sm" onClick={() => setSettingsShown(true)}>
                                <CalendarClock size={16} strokeWidth={2.2} aria-hidden="true" /> Выставить сроки
                            </button>
                        </div>
                    </SantaCard>
                )}
                <SantaGame key={`${screen.season}:${screen.department?.id ?? 'none'}`} screen={screen} api={api}
                           toast={toast} onScreen={setScreen} reload={reload} stageEl={stageEl} />
            </>
        );
    }

    return (
        <div ref={setStageEl} className="santa-root relative isolate w-full overflow-clip" style={{ fontFamily: APPLE_FONT }}>
            {/* Сцена «прилипает» к экрану: холмы, ёлка и Санта всегда видны целиком,
                карточки прокручиваются поверх неё. */}
            <div className="santa-sky">
                <SantaBackdrop />
            </div>
            <div className="santa-content relative z-20 mx-auto w-full max-w-[1100px] px-4 sm:px-8">
                <header className="flex items-start justify-between gap-3">
                    <div className="min-w-0">
                        <h1 className="santa-title">
                            <span className="whitespace-nowrap">
                                <span className="relative inline-block">
                                    Т
                                    <img src={hatImage} alt="" aria-hidden="true" className="santa-hat" />
                                </span>
                                айный Санта
                                {plays && !showSettings && (
                                    <InfoHint side="left" className="ml-2 align-middle" title="Как играть">
                                        <ol className="list-decimal space-y-1 pl-4">
                                            {(screen?.mode === 'list' ? RULES_NO_DRAW : RULES).map((rule) => <li key={rule}>{rule}</li>)}
                                        </ol>
                                    </InfoHint>
                                )}
                            </span>
                        </h1>
                        {subtitle && <div className="santa-subtitle mt-1">{subtitle}</div>}
                    </div>
                    <div className="santa-head-side">
                        {/* Название компании — только на компьютере (владелец 25.11.2026). */}
                        <img src={igroupLogo} alt="iGroup" className="santa-brand" draggable="false" />
                        {canSettings && plays && (
                            <button type="button" onClick={() => setSettingsShown((v) => !v)} title="Настройки"
                                    aria-label="Настройки" aria-pressed={settingsShown} className="santa-icon-btn shrink-0">
                                <Settings size={18} />
                            </button>
                        )}
                    </div>
                </header>
                {body}
            </div>
        </div>
    );
}
