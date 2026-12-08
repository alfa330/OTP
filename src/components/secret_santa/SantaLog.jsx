import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Pin } from 'lucide-react';
import InfoHint from '../common/InfoHint';
import CustomSelect from '../ui/CustomSelect';
import { IosSegmented } from '../ui/ios';
import { SantaCard } from './SantaDecor';
import { errorText, formatDay, groupLogByDay, logEntryView, logTime } from './santaModel';

/*
 * Журнал изменений «Тайного Санты» (владелец 08.12.2026: «журнал изменений, что я и
 * Руслан, так же Ару могли всё видеть»; на вопрос «что писать» — «всё»): кто что
 * поменял в игре. Ведущие — убрали из игры и вернули, поменяли пожелание, задали
 * пару, отметили подарок, назначили сроки, открыли вступление после срока,
 * включили отдел; участники — вступили и вытянули имя; пару ушедшего снимает
 * сама жеребьёвка. Владельцу портала и Руслану — все отделы, руководителю — его
 * группа (сначала только Ару, с 08.12.2026 — все руководители): решает сервер
 * (secret_santa/access.py), экран рисует то, что пришло.
 *
 * Открывается кнопкой «Журнал» в настройках, на их месте (как сами настройки — на
 * месте игры); «‹ Отделы» — обратно. Записи — от новых к старым, по дням, страницами.
 */

const KINDS = [
    { value: 'all', label: 'Всё' },
    { value: 'leaders', label: 'Ведущие' },
    { value: 'players', label: 'Участники' },
];

const ALL = 'all';

const LOG_HINT = 'Ведущие — кто убрал из игры и вернул, поменял пожелание, задал пару, отметил подарок, назначил сроки, открыл вступление после срока, включил отдел. Участники — кто вступил и кто вытянул имя. Журнал видят владелец портала и Руслан — всех отделов, руководитель — своей группы.';

/* Параметры запроса журнала: фильтры и страница. */
const logQuery = (kind, department, before = null) => {
    const params = new URLSearchParams();
    if (kind !== 'all') params.set('kind', kind);
    if (department !== ALL) params.set('department_id', String(department));
    if (before) params.set('before', String(before));
    const text = params.toString();
    return text ? `?${text}` : '';
};

function LogLine({ view }) {
    return (
        <span className="santa-log-line">
            {view.line.map((part, index) => (part.name !== undefined
                ? <b key={index}>{part.name}</b>
                : <React.Fragment key={index}>{part.text}</React.Fragment>))}
            {view.pin && (
                <Pin size={12} strokeWidth={2.4} className="santa-pin ml-1" aria-label="Пара задана заранее" />
            )}
        </span>
    );
}

export default function SantaLog({ api, toast }) {
    const [kind, setKind] = useState('all');
    const [department, setDepartment] = useState(ALL);
    const [page, setPage] = useState(null);
    const [error, setError] = useState('');
    const [loadingMore, setLoadingMore] = useState(false);
    // Ответ на прежний фильтр не должен лечь поверх нового (переключают быстро).
    const seqRef = useRef(0);

    useEffect(() => {
        const seq = ++seqRef.current;
        setError('');
        const query = logQuery(kind, department);
        api.get(`/settings/log${query}`)
            .then(({ data }) => { if (seq === seqRef.current) setPage(data); })
            .catch((requestError) => {
                if (seq === seqRef.current) setError(errorText(requestError, 'Журнал не открылся — попробуйте ещё раз'));
            });
    }, [api, kind, department]);

    const showMore = async () => {
        if (!page?.next_before || loadingMore) return;
        const seq = seqRef.current;
        setLoadingMore(true);
        try {
            const query = logQuery(kind, department, page.next_before);
            const { data } = await api.get(`/settings/log${query}`);
            if (seq !== seqRef.current) return;
            setPage((prev) => ({
                ...data,
                entries: [...(prev?.entries || []), ...data.entries],
                people: { ...(prev?.people || {}), ...data.people },
            }));
        } catch (requestError) {
            toast?.(errorText(requestError, 'Не загрузилось — попробуйте ещё раз'), 'error');
        } finally {
            setLoadingMore(false);
        }
    };

    const departments = page?.departments || [];
    const departmentNames = useMemo(
        () => Object.fromEntries(departments.map((d) => [d.id, d.name])), [departments]);
    // Подпись отдела у строки — когда в журнале их несколько и фильтр не сужен до одного.
    const showDepartment = department === ALL && departments.length > 1;
    const departmentOptions = useMemo(
        () => [{ value: ALL, label: 'Все отделы' }, ...departments.map((d) => ({ value: String(d.id), label: d.name }))],
        [departments]);
    const groups = useMemo(() => groupLogByDay(page?.entries || []), [page]);

    let body;
    if (error) {
        body = <div className="santa-people-empty">{error}</div>;
    } else if (!page) {
        body = <div className="santa-people-empty">Загружаем журнал…</div>;
    } else if (!page.entries.length) {
        body = (
            <div className="santa-people-empty">
                {kind === 'all' && department === ALL ? 'Изменений пока нет' : 'Таких записей нет'}
            </div>
        );
    } else {
        body = (
            <>
                {groups.map((group) => (
                    <section key={group.day} aria-label={formatDay(group.day)}>
                        <h3 className="santa-log-day">{formatDay(group.day)}</h3>
                        <ul className="santa-log-list">
                            {group.entries.map((entry) => {
                                const view = logEntryView(entry, page.people);
                                const where = showDepartment ? departmentNames[entry.department_id] : '';
                                return (
                                    <li key={entry.id} className={`santa-log-item ${where ? 'has-department' : ''}`}>
                                        <span className="santa-log-time">{logTime(entry.at)}</span>
                                        <span className="min-w-0">
                                            <LogLine view={view} />
                                            {view.detail && <span className="santa-log-detail">{view.detail}</span>}
                                        </span>
                                        {where && <span className="santa-log-department-name">{where}</span>}
                                    </li>
                                );
                            })}
                        </ul>
                    </section>
                ))}
                {page.next_before ? (
                    <div className="px-4 pb-4 pt-1">
                        <button type="button" className="santa-export" onClick={showMore} disabled={loadingMore}>
                            {loadingMore ? 'Загружаем…' : 'Показать ещё'}
                        </button>
                    </div>
                ) : page.restored_until && (
                    <p className="santa-log-note">
                        Записи, сделанные до появления журнала, восстановлены по данным игры: у них видно последнее
                        изменение, без прежних значений.
                    </p>
                )}
            </>
        );
    }

    return (
        <SantaCard as="div" seed={21} className="!pt-6">
            <div className="santa-log-head">
                <div className="santa-h2 text-[15px]">
                    Журнал изменений
                    <InfoHint side="right" className="ml-1.5 align-middle" text={LOG_HINT} />
                </div>
                <div className="flex flex-wrap items-center gap-2">
                    {departments.length > 1 && (
                        <CustomSelect variant="ios" value={department} onChange={setDepartment}
                                      options={departmentOptions} className="santa-log-department"
                                      ariaLabel="Отдел" />
                    )}
                    <IosSegmented size="xs" value={kind} onChange={setKind} options={KINDS} ariaLabel="Чьи действия" />
                </div>
            </div>
            {body}
        </SantaCard>
    );
}
