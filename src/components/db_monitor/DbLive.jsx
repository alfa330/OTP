import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Activity, Lock, Plug, PauseCircle } from 'lucide-react';
import { Group, GroupRow, GroupTitle, StatusWord } from '../fixed_assets/fixedAssetsUi';
import { Notice, Tile, TILE_GRID, TWO_COLUMNS } from './dbUi';
import { STATE_LABEL, clock, errorText, holderLabel, num, seconds } from './dbMonitorMeta';

/*
 * «Сейчас»: сеансы базы в эту секунду — перечитываются каждые 5 секунд, пока вкладка открыта.
 *
 * Кто держит соединения — по подписи соединения («icore-api-x2kqz»): роль процесса портала и под. Занятые
 * сеансы — по длительности: выполняется запрос, или транзакция открыта и молчит (держит блокировки), или
 * ждёт чужую блокировку — тогда видно, чей сеанс её держит. Текст здесь — как его выполняет база, со
 * значениями, поэтому раздел только суперадмину и ответ не кэшируется.
 */
const REFRESH_MS = 5000;
const SLOW_S = 10;

const stateTone = (session) => {
    if (session.blocked_by?.length) return 'rose';
    if (session.state?.startsWith('idle in transaction')) return (session.xact_s || 0) >= SLOW_S ? 'amber' : 'slate';
    return (session.query_s || 0) >= SLOW_S ? 'amber' : 'blue';
};

const Session = ({ session }) => {
    const [open, setOpen] = useState(false);
    const idleTx = session.state?.startsWith('idle in transaction');
    const long = idleTx ? session.xact_s : session.query_s;
    const who = session.app ? `${holderLabel(session)}${session.pod ? ` · ${session.pod}` : ''}` : holderLabel(session);
    return (
        <div className="px-4 py-3">
            <div className="grid items-baseline gap-3" style={{ gridTemplateColumns: 'auto minmax(0, 1fr) auto' }}>
                <span className="text-[17px] font-bold tabular-nums text-slate-900">{seconds(long)}</span>
                <span className="min-w-0 truncate text-[13px] text-slate-500">
                    <StatusWord tone={stateTone(session)}>{session.blocked_by?.length ? 'Ждёт блокировку' : (STATE_LABEL[session.state] || session.state)}</StatusWord>
                    {' · '}{who}
                    {session.wait && !session.blocked_by?.length && !idleTx ? ` · ждёт ${session.wait}` : ''}
                </span>
                <span className="text-[12px] tabular-nums text-slate-400">pid {session.pid}</span>
            </div>
            {(session.blocked_by?.length > 0 || session.blocking > 0) && (
                <div className="mt-1 text-[12.5px] text-slate-600">
                    {session.blocked_by?.length > 0 && <>заблокирован сеансом {session.blocked_by.map((pid) => `pid ${pid}`).join(', ')}</>}
                    {session.blocked_by?.length > 0 && session.blocking > 0 && ' · '}
                    {session.blocking > 0 && <span className="font-semibold text-rose-600">держит {num(session.blocking)} {session.blocking === 1 ? 'сеанс' : 'сеанса'}</span>}
                </div>
            )}
            {session.query && (
                <button type="button" onClick={() => setOpen((on) => !on)} title={open ? 'Свернуть' : 'Показать запрос целиком'}
                        className={`mt-1.5 block w-full rounded-xl bg-slate-50 px-3 py-2 text-left font-mono text-[12px] leading-relaxed text-slate-700 ${
                            open ? 'whitespace-pre-wrap break-words' : 'truncate'}`}>
                    {session.query}
                </button>
            )}
        </div>
    );
};

export default function DbLive({ api, visible }) {
    const [data, setData] = useState(null);
    const [error, setError] = useState('');
    const asked = useRef(0);

    const load = useCallback(() => {
        const ticket = asked.current + 1;
        asked.current = ticket;
        return api.get('/live')
            .then(({ data: body }) => {
                if (asked.current !== ticket) return;
                setData(body);
                setError('');
            })
            .catch((requestError) => {
                if (asked.current === ticket) setError(errorText(requestError, 'Сеансы не загрузились — попробуйте ещё раз'));
            });
    }, [api]);

    useEffect(() => {
        if (!visible) return undefined;
        load();
        const timer = window.setInterval(() => {
            if (document.visibilityState === 'visible') load();
        }, REFRESH_MS);
        return () => window.clearInterval(timer);
    }, [visible, load]);

    if (!data) {
        return error ? <Notice>{error}</Notice> : <div className="py-16 text-center text-[13.5px] text-slate-500">Смотрим сеансы…</div>;
    }
    const counts = data.counts || {};
    const limit = data.limits?.role_limit || data.limits?.max_connections || null;
    const share = limit ? counts.app / limit : null;
    const sessions = data.sessions || [];
    return (
        <div className="space-y-6">
            {error && <Notice>{error}</Notice>}
            <div style={TILE_GRID}>
                <Tile icon={Plug} tone="green" label="Соединения портала" value={num(counts.app)}
                      unit={limit ? `из ${num(limit)}` : null} meter={share}
                      alert={share >= 0.9 ? { tone: 'rose', word: 'у предела' } : share >= 0.7 ? { tone: 'amber', word: 'близко к пределу' } : null}
                      sub={`всего с базой ${num(counts.total)}`} />
                <Tile icon={Activity} tone="blue" label="Выполняют запрос" value={num(counts.active)} sub={`свободны ${num(counts.idle)}`} />
                <Tile icon={PauseCircle} tone={counts.idle_tx ? 'amber' : 'slate'} label="Транзакция открыта"
                      value={num(counts.idle_tx)} help="Соединение начало транзакцию и молчит: пока она открыта, её блокировки держат другие запросы." />
                <Tile icon={Lock} tone={counts.waiting ? 'rose' : 'slate'} label="Ждут блокировку" value={num(counts.waiting)} />
            </div>

            <div style={TWO_COLUMNS}>
                <section className="min-w-0">
                    <GroupTitle right={<span className="text-[12px] tabular-nums text-slate-400">на {clock(data.at)} · раз в 5 с</span>}>
                        Занятые сеансы
                    </GroupTitle>
                    <Group className="overflow-hidden">
                        {sessions.length ? sessions.map((session) => <Session key={session.pid} session={session} />) : (
                            <div className="px-4 py-8 text-center text-[13px] text-slate-500">Сейчас все соединения свободны</div>
                        )}
                    </Group>
                </section>
                <section className="min-w-0">
                    <GroupTitle>Кто держит соединения</GroupTitle>
                    <Group>
                        {(data.holders || []).map((holder) => (
                            <GroupRow key={`${holder.app}-${holder.pod}-${holder.host}`}
                                      label={`${holderLabel(holder)}${holder.pod ? ` · ${holder.pod}` : ''}`}>
                                {`${num(holder.total)}${holder.active ? ` · заняты ${num(holder.active)}` : ''}${holder.idle_tx ? ` · в транзакции ${num(holder.idle_tx)}` : ''}`}
                            </GroupRow>
                        ))}
                        {(data.others || []).length > 0 && (
                            <GroupRow label="Служебные учётки">
                                {data.others.map((other) => `${other.role} ${num(other.count)}`).join(' · ')}
                            </GroupRow>
                        )}
                        {!(data.holders || []).length && !(data.others || []).length && (
                            <div className="px-4 py-6 text-center text-[13px] text-slate-500">Соединений нет</div>
                        )}
                    </Group>
                </section>
            </div>
        </div>
    );
}
