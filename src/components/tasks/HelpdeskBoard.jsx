import React, { useCallback, useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { Monitor, Phone, Settings, UserRound, Package, AppWindow, CircleHelp } from 'lucide-react';
import HelpdeskDeskSettings, { RouteFields } from './HelpdeskDeskSettings';
import IosDatePicker from '../ui/DatePicker';
import { RequestSelect } from './HelpdeskRequestFields';
import { localDay, readableDate, swimLanes } from './helpdeskTicket';
import './helpdesk-board.css';

const levels = ['Disaster', 'High', 'Medium', 'Low'];
const labels = {
  new: 'Новые',
  active: 'В работе',
  waiting: 'Ожидание',
  resolved: 'Решено',
  returned: 'Возвращено',
  closed: 'Закрыто',
};
const icons = {
  accounts: UserRound,
  calls: Phone,
  routing: Settings,
  hardware: Monitor,
  software: AppWindow,
  supply: Package,
  other: CircleHelp,
};
const errors = (e) => e.response?.data?.error || 'Не удалось загрузить данные IT Helpdesk';
const column = (c) => (c.state === 'returned' ? 'active' : c.state);
const duration = (m) => {
  const n = Math.round(Math.abs(m));
  return (m < 0 ? '−' : '') + (n >= 60 ? Math.floor(n / 60) + ' ч ' : '') + (n % 60) + ' мин';
};
const dateText = (s) =>
  s
    ? new Date(s).toLocaleString('ru-RU', {
        timeZone: 'UTC',
        day: '2-digit',
        month: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
      })
    : '—';
const nameShort = (s) => {
  const [a, b] = String(s || '').split(' ');
  return [a, b && b[0] + '.'].filter(Boolean).join(' ');
};
const dayOf = (s) => (s ? new Date(s).toISOString().slice(0, 10) : '');

export function DutyContacts({ people = [] }) {
  return (
    <div className="ith-contacts">
      {people.length === 0 && <span>Контакты дежурных пока не указаны</span>}
      {people.map((p) => (
        <div key={p.label + p.id}>
          <b>{p.label}</b> {p.name}
          {p.phone && <a href={'tel:' + p.phone.replace(/[^+\d]/g, '')}>Позвонить · {p.phone}</a>}
          {p.telegram_nick && (
            <a
              href={'https://t.me/' + encodeURIComponent(p.telegram_nick.replace(/^@/, ''))}
              target="_blank"
              rel="noreferrer"
            >
              Написать
            </a>
          )}
        </div>
      ))}
    </div>
  );
}

function Priority({ level }) {
  return <span className={'ith-level ith-' + level}>{level}</span>;
}
function Timer({ item: c }) {
  return (
    <span className={'ith-timer ' + (c.remaining < 0 ? 'late' : c.warning ? 'warn' : '')}>
      {c.state === 'waiting'
        ? 'Пауза · ' + c.wait_reason
        : ['resolved', 'closed'].includes(c.state)
          ? labels[c.state]
          : c.sla_stage + ' · ' + duration(c.remaining)}
    </span>
  );
}

export function HelpdeskCard({
  taskId,
  apiBaseUrl,
  buildHeaders,
  onClose,
  onChange,
  downloadAttachment,
  initialAction,
  replyAction,
  onReplyOpened,
  urgent = false,
}) {
  const [data, setData] = useState(null),
    [error, setError] = useState(''),
    [busy, setBusy] = useState(false);
  const panel = useRef(null);
  const [showContacts] = useState(urgent);
  const [action, setAction] = useState(initialAction || ''),
    [note, setNote] = useState(''),
    [value, setValue] = useState(''),
    [route, setRoute] = useState(null);
  // Esc при открытой форме действия закрывает форму, а не карточку: иначе набранный
  // комментарий пропадал без вопроса.
  const actionRef = useRef(action);
  actionRef.current = action;
  const url = apiBaseUrl + '/api/it_tickets/desk/' + taskId;
  const load = useCallback(
    async (signal) => {
      const res = await axios.get(url, { headers: buildHeaders(), signal });
      setData(res.data);
    },
    [url, buildHeaders],
  );
  useEffect(() => {
    const abort = new AbortController();
    load(abort.signal).catch((e) => !abort.signal.aborted && setError(errors(e)));
    return () => abort.abort();
  }, [load]);
  useEffect(() => {
    const previous = document.activeElement,
      overflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    panel.current?.focus();
    const fn = (e) => {
      if (document.querySelector('[data-picker-panel]')) return;
      if (e.key === 'Escape') {
        if (actionRef.current) setAction('');
        else onClose();
        return;
      }
      if (e.key !== 'Tab') return;
      const elements = Array.from(
        panel.current.querySelectorAll(
          'button:not(:disabled),a[href],select:not(:disabled),textarea,input:not(:disabled),summary',
        ),
      ).filter((el) => el.getClientRects().length);
      const target = e.shiftKey ? elements.at(-1) : elements[0];
      if (e.target === (e.shiftKey ? elements[0] : elements.at(-1)) || e.target === panel.current) {
        e.preventDefault();
        target?.focus();
      }
    };
    document.addEventListener('keydown', fn);
    return () => {
      document.body.style.overflow = overflow;
      document.removeEventListener('keydown', fn);
      previous?.focus?.();
    };
  }, [onClose]);
  const c = data?.item;
  useEffect(() => {
    if (!c || c.state !== 'resolved' || data.actor.id !== c.created_by) return;
    const url = new URL(window.location.href);
    if (['closed', 'returned'].includes(replyAction)) {
      setAction(replyAction);
      onReplyOpened(null);
      url.searchParams.delete('ith_action');
      window.history.replaceState(window.history.state, '', url);
    }
  }, [c, data?.actor.id, replyAction, onReplyOpened]);
  const start = (a) => {
    setAction(a);
    setValue('');
    setNote('');
    setError('');
    setRoute(
      data?.routes[0] || {
        department_id: c.department_id,
        line: c.fields.line || '',
      },
    );
  };
  const send = async (a, extra = {}) => {
    if (busy || !c) return;
    setBusy(true);
    setError('');
    try {
      const res = await axios.post(
        url,
        { revision: c.revision, action: a, comment: note, ...extra },
        { headers: buildHeaders() },
      );
      setData(res.data);
      setAction('');
      setNote('');
      onChange?.();
    } catch (e) {
      setError(errors(e));
      await load().catch(() => {});
    } finally {
      setBusy(false);
    }
  };
  const choice = {
    priority: levels.filter((l) => l !== c?.priority),
    waiting: ['Ждём пользователя', 'Ждём поставщика', 'Ждём согласования'],
    contact: ['Основной', 'Резервный', 'Руководитель IT', 'Не дозвонился'],
  };
  const extras = {
    priority: { priority: value },
    waiting: { comment: value },
    contact: { result: value },
    assign: { owner_id: value },
    routing: { route, route_revision: data?.route_revision },
  };
  const btn = (key, title, immediate = false) => (
    <button key={key} type="button" disabled={busy} onClick={() => (immediate ? send(key) : start(key))}>
      {title}
    </button>
  );
  return (
    <div className="ith-overlay" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <aside
        ref={panel}
        tabIndex={-1}
        className="ith-card-panel"
        role="dialog"
        aria-modal="true"
        aria-label="Карточка IT Helpdesk"
      >
        <header>
          <strong>{c ? 'ITH-' + c.project_number : 'Заявка в IT'}</strong>
          <button onClick={onClose} aria-label="Закрыть">
            ×
          </button>
        </header>
        {error && <p role="alert">{error}</p>}
        {!data && !error && <p>Загрузка…</p>}
        {c && (
          <>
            {showContacts && !c.contact_result && (
              <section className="ith-urgent">
                <h3>Позвоните дежурному</h3>
                <p>Если основной не ответил за 5 минут, звоните резервному, затем руководителю IT.</p>
                <DutyContacts people={data.contacts} />
              </section>
            )}
            <h2>{c.subject}</h2>
            <div className="ith-row">
              <Priority level={c.priority} />
              {labels[c.state]} · <Timer item={c} />
            </div>
            <dl>
              {Object.entries({
                Категория: c.kind_name,
                Заявитель: c.requester,
                Отдел: c.department,
                Телефон: c.phone,
                Масштаб: c.impact,
                Исполнитель: c.owner || 'Не назначено',
                'Реакция до': dateText(c.response_due),
                'Взято в работу': c.taken_at && dateText(c.taken_at),
                'Восстановить до': c.restore_due && dateText(c.restore_due),
                Восстановлено: c.restored_at && dateText(c.restored_at),
                'Решить до': dateText(c.solve_due),
                'Результат звонка': c.contact_result,
              })
                .filter(([, v]) => v)
                .map(([k, v]) => (
                  <React.Fragment key={k}>
                    <dt>{k}</dt>
                    <dd>{v}</dd>
                  </React.Fragment>
                ))}
            </dl>
            {c.purchase_id && (
              <a href={'?view=payments&request=' + c.purchase_id}>Открыть закуп №{c.purchase_id}</a>
            )}
            <p className="ith-description">{c.problem || c.description}</p>
            <dl>
              {Object.entries(c.fields).map(([k, v]) => (
                <React.Fragment key={k}>
                  <dt>{data.labels[k] || { workplace: 'Рабочее место', pbx: 'АТС', line: 'Линия' }[k] || k}</dt>
                  <dd>{readableDate(v)}</dd>
                </React.Fragment>
              ))}
            </dl>
            {data.routes.map((r) => (
              <details key={r.line}>
                <summary>Схема линии {r.line}</summary>
                <RouteFields
                  fixed
                  task={taskId}
                  apiBaseUrl={apiBaseUrl}
                  buildHeaders={buildHeaders}
                  route={r}
                  departments={[{ id: c.department_id, name: c.department }]}
                />
              </details>
            ))}
            {data.files.map((f) => (
              <button key={f.id} type="button" onClick={() => downloadAttachment(f)}>
                {f.file_name}
              </button>
            ))}
            {levels.indexOf(c.priority) < 2 && !showContacts && (
              <details>
                <summary>Контакты дежурных</summary>
                <DutyContacts people={data.contacts} />
              </details>
            )}
            {c.state !== 'closed' && (
              <div className="ith-actions">
                {data.actor.staff && (
                  <>
                    {['new', 'returned', 'waiting'].includes(c.state) &&
                      btn('active', c.state === 'waiting' ? 'Возобновить' : 'Взять', true)}
                    {c.state === 'active' && (
                      <>
                        {btn('waiting', 'Ожидание')}
                        {btn('resolved', 'Решено')}
                      </>
                    )}
                    {c.state !== 'new' && btn('assign', 'Переназначить')}
                    {btn('priority', 'Изменить приоритет')}
                    {c.state === 'active' &&
                      c.restore_due &&
                      !c.restored_at &&
                      btn('restore', 'Работа восстановлена', true)}
                    {c.template === 'routing' && btn('routing', 'Изменить схему линии')}
                    {c.template === 'supply' &&
                      !c.purchase_id &&
                      data.actor.can_purchase &&
                      btn('purchase', 'Нет на складе · создать закуп')}
                  </>
                )}
                {c.created_by === data.actor.id && (
                  <>
                    {c.state === 'resolved' && (
                      <>
                        {btn('closed', 'Подтверждаю', true)}
                        {btn('returned', 'Не решено')}
                      </>
                    )}
                    {levels.indexOf(c.priority) < 2 && btn('contact', 'До кого дозвонились')}
                  </>
                )}
                {btn('comment', 'Комментарий')}
              </div>
            )}
            {action && c.state !== 'closed' && (
              <div className="ith-action-form">
                {choice[action] && (
                  <RequestSelect
                    label="Выберите значение"
                    value={value}
                    onChange={setValue}
                    choices={choice[action]}
                  />
                )}
                {action === 'assign' && (
                  <RequestSelect
                    label="Исполнитель"
                    value={value}
                    onChange={setValue}
                    choices={data.team.map((p) => ({ value: p.id, label: p.name }))}
                  />
                )}
                {action === 'routing' && route && (
                  <RouteFields
                    fixed
                    task={taskId}
                    apiBaseUrl={apiBaseUrl}
                    buildHeaders={buildHeaders}
                    route={route}
                    onChange={setRoute}
                    departments={[{ id: c.department_id, name: c.department }]}
                  />
                )}
                {['resolved', 'returned', 'priority', 'comment'].includes(action) && (
                  <textarea
                    autoFocus
                    placeholder="Обязательный комментарий"
                    aria-label="Комментарий"
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                  />
                )}
                {action === 'purchase' && (
                  <p>Создать черновик заявки на закуп оборудования «{c.fields.equipment}»?</p>
                )}
                <button disabled={busy} onClick={() => send(action, extras[action])}>
                  {action === 'closed' ? 'Подтвердить решение' : 'Сохранить'}
                </button>
                <button disabled={busy} onClick={() => setAction('')}>
                  Отмена
                </button>
              </div>
            )}
            {data.events.length > 0 && (
              <section>
                <h3>История</h3>
                {data.events.map((h, i) => (
                  <p key={i}>
                    <small>
                      {dateText(h.at)} · {h.name || 'Система'}
                    </small>
                    <br />
                    {h.detail}
                  </p>
                ))}
              </section>
            )}
          </>
        )}
      </aside>
    </div>
  );
}

function Report({ items, events }) {
  const grouped = (field) =>
    Object.entries(
      items.reduce((tot, c) => {
        const v = c[field] || 'Не указано';
        tot[v] = (tot[v] || 0) + 1;
        return tot;
      }, {}),
    );
  const ids = new Map(items.map((c) => [c.task_id, c]));
  const ratio = (n, d) => (d ? Math.round((n * 100) / d) + '%' : '—');
  const returned = new Set(events.filter((e) => e.kind === 'returned').map((e) => e.task_id));
  return (
    <div className="ith-report">
      <h3>Выполнение SLA</h3>
      <table>
        <thead>
          <tr>
            {[
              'Приоритет',
              'Заявки',
              'Реакция в срок',
              'Решено в срок',
              'Средняя реакция',
              'Среднее решение',
            ].map((x) => (
              <th key={x}>{x}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {levels.map((l) => {
            const group = items.filter((c) => c.priority === l);
            const metric = (at, due, min) => {
              const done = group.filter((c) => c[at] && !c.imported_at);
              return [
                ratio(
                  done.filter((c) => new Date(c[at]) <= new Date(c[due])).length,
                  done.length +
                    group.filter(
                      (c) =>
                        !c.imported_at && !c[at] && c[at === 'taken_at' ? 'response_late' : 'solution_late'],
                    ).length,
                ),
                done.length ? duration(done.reduce((a, c) => a + (c[min] || 0), 0) / done.length) : '—',
              ];
            };
            const [r, ar] = metric('taken_at', 'response_due', 'reaction_minutes'),
              [s, as] = metric('resolved_at', 'solve_due', 'solution_minutes');
            return (
              <tr key={l}>
                {[l, group.length, r, s, ar, as].map((v, i) => (
                  <td key={i}>{v}</td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
      {items.some((c) => c.imported_at) && (
        <p>Показатели SLA рассчитаны по заявкам, созданным после введения SLA.</p>
      )}
      <div className="ith-report-groups">
        {[
          ['kind_name', 'По типам'],
          ['department', 'По отделам'],
        ].map(([k, t]) => (
          <section key={k}>
            <h3>{t}</h3>
            {grouped(k).map(([name, n]) => (
              <p key={name}>
                {name} · {n}
              </p>
            ))}
          </section>
        ))}
      </div>
      <h3>Нагрузка по исполнителям</h3>
      {grouped('owner').map(([name]) => {
        const group = items.filter((c) => (c.owner || 'Не указано') === name);
        return (
          <p key={name}>
            {name} · взято {group.filter((c) => c.taken_at).length} · решено{' '}
            {group.filter((c) => c.resolved_at).length} · просрочено{' '}
            {group.filter((c) => c.remaining < 0).length}
          </p>
        );
      })}
      <p>
        Возвращено из решения ·{' '}
        {ratio(returned.size, items.filter((c) => c.resolved_at || returned.has(c.task_id)).length)}
      </p>
      <h3>Ночные вызовы · {items.filter((c) => c.night_call).length}</h3>
      <p>
        Основной дежурный не ответил ·{' '}
        {items.filter((c) => c.night_call && c.contact_result && c.contact_result !== 'Основной').length}
      </p>
      {items
        .filter((c) => c.night_call)
        .map((c) => (
          <p key={c.task_id}>
            ITH-{c.project_number} · {c.contact_result || 'Нет отметки'} · реакция{' '}
            {c.taken_at ? duration(c.reaction_minutes) : '—'}
          </p>
        ))}
      <h3>Изменения приоритета · {events.filter((e) => e.kind === 'priority').length}</h3>
      {events
        .filter((e) => e.kind === 'priority')
        .map((e, i) => (
          <p key={i}>
            {ids.get(e.task_id)?.department} · {ids.get(e.task_id)?.requester} · {e.detail}
          </p>
        ))}
    </div>
  );
}

export default function HelpdeskBoard({
  apiBaseUrl,
  buildHeaders,
  notify,
  reloadToken,
  openCard,
  report = false,
}) {
  const [data, set] = useState(null),
    [error, setError] = useState(''),
    [tile, setTile] = useState(''),
    [query, search] = useState('');
  const [type, setType] = useState(''),
    [level, setLevel] = useState(''),
    [owner, setOwner] = useState(''),
    [mine, setMine] = useState(false);
  const [swim, group] = useState(false),
    [settings, configure] = useState(false),
    [rev, refresh] = useState(0);
  const [end, setEnd] = useState(() => localDay(Date.now())),
    [start, setStart] = useState(() => localDay(Date.now() - 29 * 86400000));
  const url = apiBaseUrl + '/api/it_tickets/desk';
  useEffect(() => {
    let alive = true;
    const abort = new AbortController();
    const run = () =>
      axios
        .get(url, {
          headers: buildHeaders(),
          params: report ? { from: start, to: end } : {},
          signal: abort.signal,
        })
        .then((r) => {
          if (alive) {
            set(r.data);
            setError('');
          }
        })
        .catch((e) => {
          if (alive) setError(errors(e));
        });
    run();
    const timer = setInterval(run, 60000);
    return () => {
      alive = false;
      abort.abort();
      clearInterval(timer);
    };
  }, [url, buildHeaders, reloadToken, rev, report, start, end]);
  const items = data?.items || [],
    actor = data?.actor;
  const matchTile = (c, id) =>
    id === 'late'
      ? c.remaining < 0 && !['closed', 'resolved'].includes(c.state)
      : id === 'today'
        ? dayOf(c.resolved_at) === data.today
        : column(c) === id;
  const visible = items
    .filter(
      (c) =>
        (!tile || matchTile(c, tile)) &&
        (!type || c.kind_name === type) &&
        (!level || c.priority === level) &&
        (!owner || String(c.owner_id || '') === owner) &&
        (!mine || c.owner_id === actor.id || c.created_by === actor.id) &&
        (!query ||
          ('ITH-' + c.project_number + ' ' + c.subject + ' ' + c.requester)
            .toLowerCase()
            .includes(query.toLowerCase())),
    )
    .sort((a, b) => levels.indexOf(a.priority) - levels.indexOf(b.priority) || a.remaining - b.remaining);
  const pick = (c, action, urgent) =>
    openCard({ id: c.task_id, key: 'ITH-' + c.project_number, deskAction: action, urgent });
  const act = async (c, action) => {
    try {
      await axios.post(url + '/' + c.task_id, { action, revision: c.revision }, { headers: buildHeaders() });
    } catch (e) {
      notify(errors(e), 'error');
    } finally {
      refresh((v) => v + 1);
    }
  };
  const drop = (event, state) => {
    event.preventDefault();
    const c = items.find((x) => String(x.task_id) === event.dataTransfer.getData('text/plain'));
    if (!c || state === c.state) return;
    if (state === 'active' && ['new', 'waiting', 'returned'].includes(c.state) && actor.staff) act(c, 'active');
    if (c.state === 'active' && ['waiting', 'resolved'].includes(state) && actor.staff) pick(c, state);
  };
  const grid = (list) => (
    <div className="ith-columns">
      {['new', 'active', 'waiting', 'resolved'].map((s) => {
        const cards = list.filter(
          (c) => column(c) === s || (s === 'resolved' && c.state === 'closed' && tile === 'today'),
        );
        const body = cards.map((c) => {
          const Icon = icons[c.template] || CircleHelp;
          return (
            <article
              key={c.task_id}
              draggable={actor.staff}
              onDragStart={(e) => e.dataTransfer.setData('text/plain', String(c.task_id))}
            >
              <button className="ith-open" onClick={() => pick(c)}>
                <span>
                  <Priority level={c.priority} />
                  <Timer item={c} />
                </span>
                <small>ITH-{c.project_number}</small>
                <strong>{c.subject}</strong>
                <small>
                  <Icon size={14} /> {c.kind_name}
                </small>
                <small>{[c.department, c.fields.park, nameShort(c.owner)].filter(Boolean).join(' · ')}</small>
                {c.state === 'returned' && <small>Возвращено</small>}
              </button>
              {s === 'new' && actor.staff && <button onClick={() => act(c, 'active')}>Взять</button>}
            </article>
          );
        });
        return (
          <section key={s} onDragOver={(e) => e.preventDefault()} onDrop={(e) => drop(e, s)}>
            {s === 'resolved' ? (
              <details open={tile === 'today' || undefined}>
                <summary>
                  {labels[s]} · {cards.length}
                </summary>
                {body}
              </details>
            ) : (
              <>
                <h3>
                  {labels[s]} · {cards.length}
                </h3>
                {body}
              </>
            )}
          </section>
        );
      })}
    </div>
  );
  return (
    <div className="ith-board">
      {error && <p role="alert">{error}</p>}
      {report && (
        <div className="ith-row">
          <label>
            С <IosDatePicker ariaLabel="Начало периода" value={start} onChange={setStart} />
          </label>
          <label>
            По <IosDatePicker ariaLabel="Конец периода" value={end} onChange={setEnd} />
          </label>
        </div>
      )}
      {data && (
        <>
          {actor.manager && (
            <button className="ith-config" onClick={() => configure(true)}>
              <Settings size={14} /> Настройки IT Helpdesk
            </button>
          )}
          {report ? (
            <Report items={items} events={data.events} />
          ) : (
            <>
              <p>
                Сегодня на смене ·{' '}
                {data.team
                  .filter((p) => p.on_shift)
                  .map((p) => p.name)
                  .join(', ') || 'Нет смен в графике'}
              </p>
              <details>
                <summary>
                  Ночное дежурство · {data.contacts.find((p) => p.label === 'Основной')?.name || 'Не назначено'}
                </summary>
                <DutyContacts people={data.contacts} />
              </details>
              <div className="ith-tiles">
                {[
                  ['new', 'Новые'],
                  ['active', 'В работе'],
                  ['waiting', 'Ожидание'],
                  ['late', 'Просрочено SLA'],
                  ['today', 'Решено сегодня'],
                ].map(([id, label]) => (
                  <button key={id} aria-pressed={tile === id} onClick={() => setTile(tile === id ? '' : id)}>
                    {label}
                    <b>{items.filter((c) => matchTile(c, id)).length}</b>
                  </button>
                ))}
              </div>
              {items.some((c) => c.state === 'new' && levels.indexOf(c.priority) < 2) && (
                <section className="ith-urgent">
                  {items
                    .filter((c) => c.state === 'new' && levels.indexOf(c.priority) < 2)
                    .map((c) => (
                      <button key={c.task_id} onClick={() => pick(c)}>
                        {c.priority} · ITH-{c.project_number} · {c.subject} · никто не взял{' '}
                        {duration(c.age_minutes)}
                      </button>
                    ))}
                  <DutyContacts people={data.contacts} />
                </section>
              )}
              <div className="ith-filters">
                <input
                  aria-label="Поиск заявок"
                  placeholder="Номер, тема, заявитель"
                  value={query}
                  onChange={(e) => search(e.target.value)}
                />
                {[
                  [type, setType, 'Все типы', [...new Set(items.map((c) => c.kind_name))]],
                  [level, setLevel, 'Все приоритеты', levels],
                  [owner, setOwner, 'Все исполнители', data.team.map((p) => ({ value: p.id, label: p.name }))],
                ].map(([v, fn, title, list]) => (
                  <RequestSelect
                    label={title}
                    key={title}
                    value={v}
                    onChange={(next) => fn(String(next))}
                    choices={[{ value: '', label: title }, ...list]}
                  />
                ))}
                <button aria-pressed={mine} onClick={() => setMine(!mine)}>
                  Только мои
                </button>
                <button aria-pressed={swim} onClick={() => group(!swim)}>
                  По исполнителям
                </button>
              </div>
              {swim
                ? swimLanes(data.team, visible).map((lane) => (
                    <section key={lane.key}>
                      <h3>{lane.name}</h3>
                      {grid(lane.cards)}
                    </section>
                  ))
                : grid(visible)}
              {data.notices.length > 0 && (
                <details>
                  <summary>Уведомления · {data.notices.length}</summary>
                  {data.notices.map((n) => (
                    <button key={n.id} onClick={() => pick(items.find((c) => c.task_id === n.task_id))}>
                      {n.message}
                    </button>
                  ))}
                </details>
              )}
            </>
          )}
          {settings && (
            <HelpdeskDeskSettings
              apiBaseUrl={apiBaseUrl}
              buildHeaders={buildHeaders}
              notify={notify}
              onClose={() => configure(false)}
              onSaved={() => refresh((v) => v + 1)}
            />
          )}
        </>
      )}
      {!data && !error && <p>Загрузка…</p>}
    </div>
  );
}
