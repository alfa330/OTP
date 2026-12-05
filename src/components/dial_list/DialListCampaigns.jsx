import React, { useEffect, useState } from 'react';
import FaIcon from '../common/FaIcon';
import { iosBtnPrimary, iosBtnSecondary, iosInput, IosHint, IosModal, IosSegmented } from '../ui/ios';
import CustomSelect from '../ui/CustomSelect';
import {
    CHECK_HINT, CHECK_OPTIONS, CHECK_PROVIDER, CHECK_TRIPS, TARGET_PROVIDER_MAX, campaignOptions, campaignPayload,
    newCampaignForm, validateCampaignForm,
} from './campaigns';
import { TRIPS_GOAL_MAX, TRIPS_GOAL_MIN } from './driverActivation';

/*
 * Обзвоны раздела «Обзвон СЗоК» (владелец 05.12.2026: «сверху сделать селектор типа и у каждого типа свои базы и
 * подключённые операторы»; «быстро создавать новые обзвоны с изменением деталей проверки»). Переключатель обзвонов
 * над вкладками и окно «Нового обзвона». Логика — campaigns.js.
 */

/** Переключатель обзвонов (до четырёх — сегментами, больше — списком) и кнопка «Обзвон» для нового. */
export const CampaignSwitcher = ({ units = [], value, onChange, canCreate = false, onCreate }) => {
    const options = campaignOptions(units);
    if (!options.length) return null;
    return (
        <div className="mt-3 flex flex-wrap items-center gap-2">
            {options.length <= 4 ? (
                <IosSegmented value={String(value)} options={options} onChange={(v) => onChange?.(String(v))} slide
                    ariaLabel="Обзвон" />
            ) : (
                <CustomSelect className="w-64" variant="ios" value={String(value)} options={options}
                    onChange={(v) => onChange?.(String(v))} ariaLabel="Обзвон" />
            )}
            {canCreate && (
                <button type="button" onClick={onCreate} className={`${iosBtnSecondary} py-1.5`} title="Завести новый обзвон">
                    <FaIcon className="fas fa-plus" />
                    Обзвон
                </button>
            )}
        </div>
    );
};

const Field = ({ label, hint, children }) => (
    <label className="block space-y-1.5">
        <span className="flex items-center gap-1.5 text-[12.5px] font-medium text-slate-600">
            {label}
            {hint && <IosHint text={hint} />}
        </span>
        {children}
    </label>
);

/** Окно «Новый обзвон»: название, проверка (сегментами с «i»), её детали и обзвон-образец (настройки, линии, итоги). */
export const NewCampaignModal = ({ open, onClose, units = [], current = null, ownerId, apiBaseUrl, authHeaders,
    showToast, onCreated }) => {
    const [form, setForm] = useState(() => newCampaignForm(current));
    const [saving, setSaving] = useState(false);
    useEffect(() => {
        if (open) setForm(newCampaignForm(current));
    }, [open, current]);
    const patch = (changes) => setForm((f) => ({ ...f, ...changes }));
    const provider = form.check_kind === CHECK_PROVIDER;

    const submit = async () => {
        const problem = validateCampaignForm(form, units);
        if (problem) { showToast?.(problem, 'error'); return; }
        setSaving(true);
        try {
            const resp = await fetch(`${apiBaseUrl}/api/dial_list/campaigns`, {
                method: 'POST', credentials: 'include', headers: authHeaders({ 'Content-Type': 'application/json' }),
                body: JSON.stringify(campaignPayload(form, ownerId)),
            });
            const data = await resp.json().catch(() => ({}));
            if (!resp.ok) throw new Error(data?.error || `HTTP ${resp.status}`);
            onCreated?.(data.campaign);
        } catch (e) {
            showToast?.(e.message || 'Не удалось завести обзвон', 'error');
        } finally {
            setSaving(false);
        }
    };

    return (
        <IosModal
            open={open}
            onClose={() => { if (!saving) onClose?.(); }}
            title="Новый обзвон"
            subtitle="Своя база, проверка и операторы — на тех же линиях"
            footer={(
                <div className="flex justify-end gap-2">
                    <button type="button" onClick={onClose} disabled={saving} className={iosBtnSecondary}>Отмена</button>
                    <button type="button" onClick={submit} disabled={saving} className={iosBtnPrimary}>
                        {saving && <FaIcon className="fas fa-spinner fa-spin" />}
                        Завести
                    </button>
                </div>
            )}
        >
            <div className="space-y-4">
                <Field label="Название">
                    <input
                        value={form.name}
                        onChange={(e) => patch({ name: e.target.value })}
                        maxLength={120}
                        placeholder="Например, Провайдер"
                        className={iosInput}
                    />
                </Field>
                <Field label="Проверка" hint={CHECK_HINT}>
                    <IosSegmented
                        value={form.check_kind}
                        options={CHECK_OPTIONS.map(({ value, label }) => ({ value, label }))}
                        onChange={(v) => patch({ check_kind: v })}
                        stretch
                        ariaLabel="Проверка обзвона"
                    />
                </Field>
                {form.check_kind === CHECK_TRIPS && (
                    <Field label="Цель по поездкам" hint="Сколько завершённых поездок за всё время должен сделать водитель. Добрал — уходит из обзвона, это успешка. Водители, у которых в файле уже столько поездок, не загружаются. Цель можно поменять и потом, в «Настройках».">
                        <input type="number" min={TRIPS_GOAL_MIN} max={TRIPS_GOAL_MAX} value={form.trips_goal}
                            onChange={(e) => patch({ trips_goal: e.target.value })}
                            className={`${iosInput} w-28 text-center font-mono`} />
                    </Field>
                )}
                {provider && (
                    <Field label="Провайдер ЭДО" hint="На какого провайдера переводим водителей — как он называется в кабинете Fleet. Перешёл — уходит из обзвона, это успешка. Кто уже у этого провайдера по файлу, не загружается.">
                        <input value={form.target_provider} onChange={(e) => patch({ target_provider: e.target.value })}
                            maxLength={TARGET_PROVIDER_MAX} placeholder="Sapar" className={iosInput} />
                    </Field>
                )}
                <Field label="Настройки и итоги — как у" hint="Новый обзвон получит линии, размер пачки, расписание повторов, автообзвон и итоги с вкладками и типами этого обзвона. Базу и операторов — свои: базу загружают во вкладке «База водителей», операторов переключают во вкладке «Линии».">
                    <CustomSelect
                        variant="ios"
                        value={form.template_id}
                        onChange={(v) => patch({ template_id: String(v) })}
                        options={campaignOptions(units)}
                        ariaLabel="Обзвон-образец"
                    />
                </Field>
            </div>
        </IosModal>
    );
};
