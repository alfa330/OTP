import React, { useMemo, useState } from 'react';
import CustomSelect from '../ui/CustomSelect';
import { IosHint, IosSegmented, IosToggle } from '../ui/ios';
import {
    HH_AUTO_RESPONSE_OPTIONS, HH_AUTO_RESPONSES_HINT, HH_LINK_ICORE, INTEGRATION_STATE_LABELS, cardsCount, errorOf,
    hhClearedText, hhHiddenNote, hhIcoreOptions, hhIcoreValue, hhSettingsBody, hhVacancyMeta, hhVacancyState, hhWithChange,
    shortTime,
} from './hiringMeta';
import { ConfirmDialog, Pill } from './hiringUi';

/*
 * Отклики hh.kz (владелец 23.11.2026: «по данному сайту нужно автоматизировать передачу откликов в icore в воронку
 * найма»). Мост на шлюзе под входом в кабинет работодателя через случайную паузу (днём 2–5 минут, ночью 45 минут –
 * 2 часа) смотрит счётчики откликов и приносит новые отклики в «Отклики» пула с источником HeadHunter. Строка
 * «Настроек → Интеграции»: состояние моста, чей вход, с какого момента отклики переносятся, и какие вакансии hh
 * отслеживать (владелец 23.11.2026: «Добавь в настройки возможность выбрать какие вакансии отслеживать») — тумблер у
 * каждой, у включённой — с какой вакансией iCORE заводить карточки. Правка сохраняется сразу, как тумблеры соседних
 * справочников. Новая вакансия hh выключена: отклики идут «только после включения и выбора вакансии» (владелец
 * 17.12.2026); включённая без вакансии iCORE ждёт выбора — об этом строка под ней. Пошла — с этой минуты, прежние
 * отклики переносит кнопка с подтверждением; у выключенной нетронутые карточки убирает из «Откликов» кнопка «Убрать».
 * У включённой — ещё «Автоотклики: Переносить / Не переносить» (владелец 07.12.2026: «добавить возможность выключить
 * получение авто откликов в настройках вакансии»), по умолчанию — «Не переносить» (владелец 11.12.2026). Всё это решает
 * сервер, страница показывает его ответ: чего он ещё не знает (фронт выкладывается раньше бэкенда), того в строке нет.
 */

const HOW_IT_WORKS = 'Мост на шлюзе смотрит отклики вакансий в кабинете работодателя hh.kz под входом администратора, '
    + 'как рекрутер на сайте: днём — раз в 2–5 минут, ночью — раз в 45 минут – 2 часа, каждый раз через случайный '
    + 'промежуток. Новые он приносит в «Отклики»: ФИО, телефон, город, вакансию и ссылку на резюме. Телефон, по '
    + 'которому уже есть открытая карточка, — повторный отклик в ней. В hh мост ничего не меняет: '
    + 'отклики там остаются как были. Какие вакансии отслеживать — ниже.';

const VACANCIES_HINT = 'Новая вакансия hh выключена — её отклики в воронку не идут. Включите её и выберите вакансию iCORE: '
    + 'отклики пойдут в «Отклики» с этой минуты. Пришедшие раньше переносит кнопка «Перенести прежние». Выключенную мост '
    + 'не читает вовсе.';

const LINE_BTN = 'shrink-0 rounded-md font-medium transition focus-visible:outline-none focus-visible:ring-2 '
    + 'focus-visible:ring-blue-500/70 disabled:opacity-50';
// Сколько секунд ждёт кнопка «Убрать» в подтверждении: карточек бывают сотни, промах стоит дорого.
const CLEAR_HOLD = 5;

export const HhIntegration = ({ row, api, toast, vacancies, onItems }) => {
    const view = row.hh || {};
    const options = useMemo(() => hhIcoreOptions(vacancies), [vacancies]);
    // Правка видна сразу, пока сервер её сохраняет; ответ сервера её заменяет, отказ — возвращает как было.
    const [pending, setPending] = useState({});
    // Что подтверждают: {kind: 'clear' | 'previous', vacancy}. open отдельно: закрываясь, окно держит прежний текст.
    const [asking, setAsking] = useState(null);
    const [busy, setBusy] = useState(false);

    const save = async (vacancy, change) => {
        setPending((current) => ({ ...current, [vacancy.id]: change }));
        try {
            const { data } = await api.put('/integrations/hh/settings', hhSettingsBody(row.settings?.vacancies, vacancy.id, change));
            onItems(data.items);
        } catch (error) {
            toast(errorOf(error, 'Не удалось сохранить'), 'error');
        } finally {
            setPending((current) => {
                const next = { ...current };
                delete next[vacancy.id];
                return next;
            });
        }
    };

    const confirm = async () => {
        const { kind, vacancy } = asking;
        setBusy(true);
        try {
            const { data } = await api.post(`/integrations/hh/vacancies/${vacancy.id}/${kind}`);
            onItems(data.items);
            toast(kind === 'clear' ? hhClearedText(data) : 'Прежние отклики придут в «Отклики» при следующем опросе hh', 'success');
            setAsking(null);
        } catch (error) {
            toast(errorOf(error, kind === 'clear' ? 'Не удалось убрать' : 'Не удалось перенести'), 'error');
        } finally {
            setBusy(false);
        }
    };

    const account = view.account || {};
    const who = [account.manager, account.employer].filter(Boolean).join(', ');
    const status = [
        who ? `вход: ${who}` : null,
        view.seen_at ? `на связи ${shortTime(view.seen_at)}` : 'мост ещё не выходил на связь',
        view.since ? `переносит отклики с ${shortTime(view.since)}` : null,
        `получено всего ${row.received_total}`,
    ].filter(Boolean).join(' · ');
    const list = (view.vacancies || []).map((v) => hhWithChange(v, pending[v.id]));
    // Мосту видна только часть открытых вакансий компании. При беде (вход, доступ) причину и так пишет строка ошибки.
    const hidden = row.state === 'ok' ? hhHiddenNote(view) : null;

    return (
        <li className="flex items-start gap-3 px-4 py-2.5">
            <div className="min-w-0 grow basis-0">
                <div className="flex items-center gap-2 text-[13.5px] font-medium text-slate-900">
                    HeadHunter
                    <Pill tone={row.state === 'ok' ? 'green' : row.state === 'error' ? 'red' : 'slate'}>
                        {INTEGRATION_STATE_LABELS[row.state] || row.state}
                    </Pill>
                    <IosHint text={HOW_IT_WORKS} label="Как работает" />
                </div>
                <div className="mt-0.5 text-[12px] tabular-nums text-slate-500">{status}</div>
                {row.last_error && <div className="mt-0.5 text-[12px] text-rose-600">{row.last_error}</div>}
                {hidden && <div className="mt-0.5 text-[12px] text-amber-700">{hidden}</div>}
                {list.length > 0 && (
                    <div className="mt-2.5">
                        <div className="flex items-center gap-1.5 text-[12px] font-medium text-slate-500">
                            Какие вакансии отслеживать
                            <IosHint text={VACANCIES_HINT} label="Какие вакансии отслеживать" />
                        </div>
                        <ul className="mt-1 divide-y divide-slate-100 rounded-xl border border-slate-200/80">
                            {list.map((v) => {
                                const linked = hhIcoreValue(v.vacancy_id, options);
                                const state = hhVacancyState(v);
                                return (
                                    // На телефоне: название и тумблер — строкой, выбор вакансии iCORE — под ними; на компьютере — в ряд.
                                    <li key={v.id} className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-3 py-2">
                                        <div className={`min-w-0 flex-1 transition-opacity ${v.on || v.configured === false ? '' : 'opacity-50'}`}>
                                            <div className="flex min-w-0 items-center gap-1.5 text-[13px] text-slate-800">
                                                <span className="truncate" title={v.name}>{v.name}</span>
                                                {v.configured === false && <Pill tone="blue" className="shrink-0">новая</Pill>}
                                            </div>
                                            <div className="text-[11.5px] tabular-nums text-slate-500">{hhVacancyMeta(v)}</div>
                                            {state === 'wait' && (
                                                <div className="text-[11.5px] text-amber-700">Отклики не идут — выберите вакансию iCORE</div>
                                            )}
                                            {state === 'on' && v.previous && !pending[v.id] && (
                                                <div className="text-[11.5px] text-slate-500">
                                                    {v.previous === 'offer' ? (
                                                        <button type="button" className={`${LINE_BTN} text-blue-600 hover:text-blue-700`}
                                                                onClick={() => setAsking({ kind: 'previous', vacancy: v })}>
                                                            Перенести прежние
                                                        </button>
                                                    ) : v.previous === 'asked' ? 'Прежние отклики переносятся…' : 'Прежние отклики перенесены'}
                                                </div>
                                            )}
                                            {state === 'on' && typeof v.auto_responses === 'boolean' && (
                                                <div className="mt-1 flex items-center gap-1.5 text-[11.5px] text-slate-500">
                                                    Автоотклики
                                                    <IosSegmented size="xs" value={v.auto_responses ? 'on' : 'off'} options={HH_AUTO_RESPONSE_OPTIONS}
                                                                  ariaLabel={`Автоотклики «${v.name}»`}
                                                                  onChange={(value) => {
                                                                      if (pending[v.id] || (value === 'on') === v.auto_responses) return;
                                                                      save(v, { on: true, vacancy_id: v.vacancy_id || null, auto_responses: value === 'on' });
                                                                  }} />
                                                    <IosHint text={HH_AUTO_RESPONSES_HINT} label="Что такое автоотклик" />
                                                </div>
                                            )}
                                        </div>
                                        {/* Закреплена за нелинейной вакансией — её отклики идут туда, а не в «Отклики»: вакансия
                                            iCORE у неё не выбирается (владелец 07.12.2026, «Нелинейные вакансии»). */}
                                        {v.on && v.nl_vacancy && (
                                            <div className="order-last w-full truncate text-[12.5px] text-slate-500 sm:order-none sm:w-56" title={v.nl_vacancy.title}>
                                                В «Нелинейные вакансии»: <span className="font-medium text-slate-700">{v.nl_vacancy.title}</span>
                                            </div>
                                        )}
                                        {v.on && !v.nl_vacancy && (
                                            <div className="order-last w-full sm:order-none sm:w-56">
                                                <CustomSelect variant="ios" value={linked} options={options}
                                                              placeholder={HH_LINK_ICORE} ariaLabel={`Вакансия iCORE для «${v.name}»`}
                                                              disabled={Boolean(pending[v.id])}
                                                              onChange={(value) => save(v, { on: true, vacancy_id: value ? Number(value) : null })} />
                                            </div>
                                        )}
                                        <IosToggle checked={v.on} disabled={Boolean(pending[v.id])} ariaLabel={`Отслеживать «${v.name}»`}
                                                   onChange={(on) => save(v, { on, vacancy_id: v.vacancy_id || null })} />
                                        {/* Карточки выключенной вакансии, которые никто не трогал: сервер называет, сколько уберёт кнопка. */}
                                        {state === 'off' && v.pool > 0 && !pending[v.id] && (
                                            <div className="order-last flex w-full items-center gap-2 text-[12px] tabular-nums text-slate-600">
                                                В «Откликах» — {cardsCount(v.pool)}
                                                <button type="button" className={`${LINE_BTN} text-rose-600 hover:text-rose-700`}
                                                        onClick={() => setAsking({ kind: 'clear', vacancy: v })}>
                                                    Убрать
                                                </button>
                                            </div>
                                        )}
                                    </li>
                                );
                            })}
                        </ul>
                    </div>
                )}
            </div>
            <ConfirmDialog open={asking?.kind === 'clear'} onClose={() => setAsking(null)} danger busy={busy} holdSeconds={CLEAR_HOLD}
                           title={`Убрать из «Откликов» ${cardsCount(asking?.vacancy?.pool || 0)}?`} confirmLabel="Убрать" onConfirm={confirm}
                           text={`Из воронки уйдут отклики «${asking?.vacancy?.name || ''}», которые никто не брал в работу. На hh они останутся.`} />
            <ConfirmDialog open={asking?.kind === 'previous'} onClose={() => setAsking(null)} busy={busy}
                           title="Перенести прежние отклики?" confirmLabel="Перенести" onConfirm={confirm}
                           text={`В «Отклики» придут отклики «${asking?.vacancy?.name || ''}» за последние ${view.previous_days || 14} дней, `
                               + `которых в воронке ещё нет. Всего на hh у вакансии ${asking?.vacancy?.responses ?? 'ещё не посчитано'}; `
                               + 'перенесённые станут там просмотренными.'} />
        </li>
    );
};

export default HhIntegration;
