import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ChevronRight, Search } from 'lucide-react';
import { IosHint, IosModal, iosBtnPrimary, iosBtnSecondary, iosInput } from '../ui/ios';
import { TRAINEE_SEARCH_FROM, readTrainees, sameFacts, traineeDraft, traineeFacts, traineeSections } from './traineeChoice';

/* Ответ приходит за доли секунды: окно с «загрузкой» показываем, только если ждать пришлось дольше. */
const SHOW_AFTER_MS = 250;

const HINT = 'Выберите стажёра и дозаполните данные — его аккаунт станет операторским, логин и пароль останутся прежними. «Вышел на линию» в «Воронке найма» отметится само.';

/**
 * Окно перед формой нового сотрудника: стажёры отдела, которых ещё не оформили операторами (владелец 17.12.2026).
 *
 * request — { open, draft, departmentId, title } от кнопки «Добавить…» (App.jsx: startEmployeeCreate); открылся новый запрос —
 * список читается заново. Стажёров нет — сразу форма, как раньше. Выбрали — onForm(черновик стажёра), «Нет в списке» —
 * onForm(черновик кнопки). load(departmentId) отдаёт строки, probe() — есть ли ручка на сервере, confirmSame(id, employeeId)
 * закрывает лишнюю стажёрскую учётку.
 */
const TraineePicker = ({ request, onClose, onForm, load, probe, confirmSame, manyDepartments = false }) => {
    const [state, setState] = useState({ phase: 'loading', items: [] });      // loading | ready | failed
    const [shown, setShown] = useState(false);
    const [query, setQuery] = useState('');
    const [unfolded, setUnfolded] = useState(false);
    const [asking, setAsking] = useState(null);                                // стажёр, у которого нашлась учётка оператора
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState('');
    const attempt = useRef(0);
    const calls = useRef({});
    calls.current = { load, probe, onForm };

    const start = useCallback(async (wanted) => {
        const token = attempt.current + 1;
        attempt.current = token;
        const current = () => attempt.current === token;
        setState({ phase: 'loading', items: [] });
        const timer = setTimeout(() => { if (current()) setShown(true); }, SHOW_AFTER_MS);
        const { load: read, probe: check } = calls.current;
        const result = await readTrainees({ load: read, probe: check, departmentId: wanted.departmentId });
        clearTimeout(timer);
        if (!current()) return;
        if (result.phase === 'blank') {
            calls.current.onForm(wanted.draft);
            return;
        }
        setState(result);
        setShown(true);
    }, []);

    const open = !!request?.open;
    useEffect(() => {
        if (!open) {
            attempt.current += 1;                                              // ответ закрытого окна никому не нужен
            setShown(false);
            return;
        }
        setQuery('');
        setUnfolded(false);
        setAsking(null);
        setError('');
        start(request);
    }, [open, request, start]);

    const pick = (item) => onForm(traineeDraft(request.draft, item));
    const choose = (item) => {
        setError('');
        if (item.same) setAsking(item);
        else pick(item);
    };
    const itIsHim = async () => {
        if (busy) return;
        setBusy(true);
        setError('');
        try {
            await confirmSame(asking, asking.same);
            const rest = state.items.filter((item) => item.id !== asking.id);
            if (rest.length) {
                setState({ phase: 'ready', items: rest });
                setAsking(null);
            } else {
                onClose();
            }
        } catch (failure) {
            setError(failure?.response?.data?.error || 'Не удалось закрыть стажёрский аккаунт');
        } finally {
            setBusy(false);
        }
    };

    const sections = traineeSections(state.items, query);
    const same = sameFacts(asking?.same);
    const newcomer = (
        <button type="button" className={iosBtnSecondary} onClick={() => onForm(request.draft)}>Нет в списке — новый сотрудник</button>
    );

    if (asking) {
        return (
            <IosModal open={open && shown} onClose={busy ? undefined : onClose} onBack={busy ? undefined : () => setAsking(null)}
                      title="Уже есть аккаунт оператора?" subtitle={asking.name} sizeKey="same" maxWidth="max-w-lg"
                      footer={(
                          <>
                              <button type="button" className={iosBtnSecondary} onClick={() => pick(asking)} disabled={busy}>Другой человек</button>
                              <button type="button" className={iosBtnPrimary} onClick={itIsHim} disabled={busy}>
                                  {busy ? 'Закрываем…' : 'Один человек — закрыть стажёрский'}
                              </button>
                          </>
                      )}>
                <div className="space-y-3">
                    <dl className="divide-y divide-slate-200/60 overflow-hidden rounded-2xl bg-white ring-1 ring-slate-200/60">
                        <AccountRow label="Стажёр" name={asking.name} place={[asking.login, traineeFacts(asking).when].filter(Boolean).join(' · ')} />
                        <AccountRow label="Оператор" name={same.title} place={same.place} note={same.why} />
                    </dl>
                    <p className="px-1 text-[12.5px] leading-snug text-slate-500">
                        Если это один человек, он работает дальше под {asking.same.login}, а стажёрский аккаунт закроется.
                    </p>
                    {error && <p role="alert" className="px-1 text-[13px] text-rose-600">{error}</p>}
                </div>
            </IosModal>
        );
    }

    return (
        <IosModal open={open && shown} onClose={onClose} title={request?.title || 'Добавить оператора'}
                  subtitle={manyDepartments ? 'Стажёры, которых ещё не оформили' : 'Стажёры отдела, которых ещё не оформили'}
                  sizeKey={state.phase} maxWidth="max-w-lg"
                  headerActions={<IosHint text={HINT} label="Что будет с аккаунтом стажёра" align="right" />} footer={newcomer}>
            {state.phase === 'loading' && <Skeleton />}
            {state.phase === 'failed' && (
                <div className="flex flex-col items-center gap-3 py-10 text-center">
                    <p className="text-[13.5px] text-slate-500">Не удалось загрузить стажёров</p>
                    <button type="button" className={iosBtnSecondary} onClick={() => start(request)}>Повторить</button>
                </div>
            )}
            {state.phase === 'ready' && (
                <div className="space-y-4">
                    {state.items.length >= TRAINEE_SEARCH_FROM && (
                        <label className="relative block">
                            <Search size={15} className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-slate-400" aria-hidden="true" />
                            <input type="search" value={query} onChange={(event) => setQuery(event.target.value)}
                                   placeholder="Найти по ФИО" aria-label="Найти стажёра" className={`${iosInput} pl-9`} />
                        </label>
                    )}
                    {sections.length === 0 && <p className="py-8 text-center text-[13px] text-slate-500">Никого не нашли</p>}
                    {sections.map((section) => (
                        <Section key={section.key} section={section} folded={section.folded && !unfolded} onUnfold={() => setUnfolded(true)}
                                 onChoose={choose} withDepartment={manyDepartments} />
                    ))}
                </div>
            )}
        </IosModal>
    );
};

const Section = ({ section, folded, onUnfold, onChoose, withDepartment }) => {
    const heading = (
        <span className="flex items-center gap-1.5 text-[11.5px] font-semibold uppercase tracking-wide text-slate-500">
            {section.label}
            <span className="rounded-full bg-slate-200/70 px-1.5 py-px text-[11px] tabular-nums text-slate-600">{section.items.length}</span>
        </span>
    );
    if (folded) {
        return (
            <button type="button" onClick={onUnfold} aria-expanded={false}
                    className="flex w-full items-center justify-between gap-2 rounded-2xl bg-white px-4 py-3 text-left ring-1 ring-slate-200/60 transition hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500/70">
                {heading}
                <span className="shrink-0 text-[13px] font-medium text-blue-600">Показать</span>
            </button>
        );
    }
    return (
        <section className="space-y-1.5" aria-label={section.label}>
            <div className="px-1">{heading}</div>
            <ul className="divide-y divide-slate-200/60 overflow-hidden rounded-2xl bg-white ring-1 ring-slate-200/60">
                {section.items.map((item) => <Row key={item.id} item={item} onChoose={onChoose} withDepartment={withDepartment} />)}
            </ul>
        </section>
    );
};

const Row = ({ item, onChoose, withDepartment }) => {
    const facts = traineeFacts(item, { withDepartment });
    return (
        <li>
            <button type="button" onClick={() => onChoose(item)}
                    className="flex w-full items-center gap-3 px-4 py-2.5 text-left transition hover:bg-slate-50 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-blue-500/70">
                <span className="min-w-0 grow basis-0">
                    <span className="flex items-baseline gap-2">
                        <span className="min-w-0 grow truncate text-[14px] font-medium text-slate-900">{item.name}</span>
                        {facts.when && <span className="shrink-0 text-[12.5px] tabular-nums text-slate-500">{facts.when}</span>}
                    </span>
                    {facts.place && <span className="block truncate text-[12.5px] text-slate-500">{facts.place}</span>}
                    {facts.note && <span className="block truncate text-[12.5px] text-amber-700">{facts.note}</span>}
                    {item.same && <span className="block truncate text-[12.5px] text-amber-700">Похоже, уже есть аккаунт — {item.same.login}</span>}
                </span>
                <ChevronRight size={16} className="shrink-0 text-slate-300" aria-hidden="true" />
            </button>
        </li>
    );
};

const AccountRow = ({ label, name, place, note }) => (
    <div className="flex items-baseline gap-3 px-4 py-3">
        <dt className="w-[72px] shrink-0 text-[12.5px] text-slate-500">{label}</dt>
        <dd className="min-w-0 grow">
            <span className="block truncate text-[14px] font-medium text-slate-900">{name}</span>
            {place && <span className="block truncate text-[12.5px] text-slate-500">{place}</span>}
            {note && <span className="block text-[12.5px] text-amber-700">{note}</span>}
        </dd>
    </div>
);

const Skeleton = () => (
    <div className="divide-y divide-slate-200/60 overflow-hidden rounded-2xl bg-white ring-1 ring-slate-200/60" aria-busy="true" aria-label="Загружаем стажёров">
        {[0, 1, 2].map((row) => (
            <div key={row} className="space-y-2 px-4 py-3">
                <div className="h-3.5 w-1/2 rounded bg-slate-200/70 motion-safe:animate-pulse" />
                <div className="h-3 w-3/4 rounded bg-slate-100 motion-safe:animate-pulse" />
            </div>
        ))}
    </div>
);

export default TraineePicker;
