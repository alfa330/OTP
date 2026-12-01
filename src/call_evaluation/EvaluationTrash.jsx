import React, { useCallback, useEffect, useState } from 'react';
import FaIcon from '../components/common/FaIcon';
import { trashAppealDate, trashDaysLabel, trashDaysLeft, trashShortDateTime } from './trashMeta';

/* «Недавно удалённые» журнала оценок (вкладка руководителя отдела и админа).
 *
 * Удалённая оценка лежит здесь 15 дней и в показателях не участвует; «Вернуть» кладёт её в журнал
 * как была — с версиями, обратной связью и «Контролем». Потом она удаляется насовсем
 * (call_evaluation/trash.py, задание раз в час).
 *
 * fetchJson(path, options) → { ok, status, body } — обёртка журнала над authFetch.
 */
const scoreTone = (score) => {
    const value = Number(score);
    if (!Number.isFinite(value)) return {};
    if (value >= 80) return { background: 'var(--green-light)', color: 'var(--green)' };
    if (value >= 50) return { background: 'var(--amber-light)', color: 'var(--amber)' };
    return { background: 'var(--red-light)', color: 'var(--red)' };
};

const EvaluationTrash = ({ fetchJson, onChanged, notify }) => {
    const [items, setItems] = useState([]);
    const [days, setDays] = useState(15);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState('');
    const [restoringId, setRestoringId] = useState(null);

    const load = useCallback(async () => {
        setLoading(true);
        setError('');
        const res = await fetchJson('/api/call_evaluation/trash');
        if (res.ok) {
            setItems(Array.isArray(res.body?.items) ? res.body.items : []);
            setDays(Number(res.body?.days) || 15);
        } else {
            setError(res.body?.error || 'Не удалось загрузить удалённые оценки');
        }
        setLoading(false);
    }, [fetchJson]);

    useEffect(() => { load(); }, [load]);

    const restore = async (item) => {
        if (restoringId) return;
        setRestoringId(item.id);
        const res = await fetchJson(`/api/call_evaluation/trash/${item.id}/restore`, { method: 'POST' });
        setRestoringId(null);
        if (res.ok) {
            setItems(prev => prev.filter(x => x.id !== item.id));
            notify?.('Оценка возвращена в журнал', 'success');
            onChanged?.();
            return;
        }
        notify?.('Ошибка: ' + (res.body?.error || 'не удалось вернуть оценку'), 'error');
        if (res.status === 404 || res.status === 410) load();
    };

    return (
        <>
            <div className="table-wrap">
                {loading ? (
                    <div style={{ padding: '16px 20px', display: 'flex', flexDirection: 'column', gap: 10 }}>
                        {[...Array(3)].map((_, i) => <div key={i} className="skeleton" style={{ height: 18, width: `${90 - i * 15}%` }} />)}
                    </div>
                ) : error ? (
                    <div className="empty-state">
                        <div className="empty-state-icon"><FaIcon className="fas fa-exclamation-circle" /></div>
                        <h3>Не удалось загрузить</h3>
                        <p>{error}</p>
                        <button className="btn btn-secondary btn-sm" style={{ marginTop: 12 }} onClick={load}>Повторить</button>
                    </div>
                ) : items.length === 0 ? (
                    <div className="empty-state">
                        <div className="empty-state-icon"><FaIcon className="fas fa-trash" /></div>
                        <h3>Удалённых оценок нет</h3>
                        <p>Удалённая оценка лежит здесь {days} дней и не входит в качество, потом удаляется насовсем.</p>
                    </div>
                ) : (
                    <table>
                        <thead>
                            <tr>
                                <th>Оператор</th>
                                <th>Звонок</th>
                                <th>Балл</th>
                                <th>Оценил</th>
                                <th>Удалил</th>
                                <th>Удалится насовсем</th>
                                <th />
                            </tr>
                        </thead>
                        <tbody>
                            {items.map(item => {
                                const daysLeft = trashDaysLeft(item.purge_after);
                                return (
                                    <tr key={item.id}>
                                        <td style={{ fontWeight: 600 }}>{item.operator_name || '—'}</td>
                                        <td>
                                            <div style={{ fontFamily: 'var(--font-mono)', fontSize: 12 }}>
                                                {item.is_chat && <FaIcon className="fas fa-comments" style={{ marginRight: 6, color: 'var(--text-3)' }} />}
                                                {item.phone_number || '—'}
                                            </div>
                                            <div style={{ fontSize: 12, color: 'var(--text-2)' }}>{trashAppealDate(item.appeal_date)}</div>
                                        </td>
                                        <td>
                                            {item.score != null ? (
                                                <span className="badge" style={scoreTone(item.score)}>{Math.round(Number(item.score))}</span>
                                            ) : '—'}
                                            {item.versions > 1 && (
                                                <div style={{ fontSize: 11, color: 'var(--text-3)', marginTop: 4 }}>версий: {item.versions}</div>
                                            )}
                                        </td>
                                        <td style={{ fontSize: 13 }}>{item.is_ai ? 'ИИ' : (item.evaluator_name || '—')}</td>
                                        <td>
                                            <div style={{ fontSize: 13 }}>{item.deleted_by_name || '—'}</div>
                                            <div style={{ fontSize: 12, color: 'var(--text-2)' }}>{trashShortDateTime(item.deleted_at)}</div>
                                        </td>
                                        <td style={{ fontSize: 13, color: daysLeft !== null && daysLeft <= 2 ? 'var(--red)' : 'var(--text-2)' }}>
                                            {trashDaysLabel(daysLeft)}
                                        </td>
                                        <td style={{ textAlign: 'right' }}>
                                            <button
                                                className="btn btn-secondary btn-sm"
                                                disabled={!!restoringId}
                                                onClick={() => restore(item)}
                                            >
                                                {restoringId === item.id
                                                    ? <><span className="spinner" /> Возвращаю…</>
                                                    : <><FaIcon className="fas fa-undo" /> Вернуть</>}
                                            </button>
                                        </td>
                                    </tr>
                                );
                            })}
                        </tbody>
                    </table>
                )}
            </div>
            <div className="panel-footer">
                <span className="panel-footer-info">
                    {items.length === 0
                        ? `Удалённое хранится ${days} дней`
                        : `Удалено: ${items.length} · хранится ${days} дней, в качестве не учитывается`}
                </span>
                <div style={{ display: 'flex', gap: 8 }} />
            </div>
        </>
    );
};

export default EvaluationTrash;
