import React, { useEffect, useState } from 'react';
import axios from 'axios';
import FullscreenSheet from '../common/FullscreenSheet';
import { saveBlobAs } from '../file_preview/FilePreviewSheet';
import IosDatePicker from '../ui/DatePicker';
import { RequestSelect } from './HelpdeskRequestFields';
import { historyDate } from './helpdeskTicket';

const personOptions = (people) => people.map((p) => ({ value: p.id, label: p.name }));

export const ROUTE_LABELS = {
  park: 'Парк',
  line: 'Линия',
  pbx: 'Название АТС',
  location: 'Размещение АТС',
  provider: 'Провайдер / СИП-транк',
  incoming: 'Входящие номера и провайдеры',
  ivr: 'Сценарий IVR',
  queues: 'Очереди и расписание',
  sip: 'Внутренние номера',
  outgoing: 'Исходящие номера, префиксы и транки',
  reserve: 'Резервная маршрутизация',
  responsible: 'Ответственный IT',
};

export function RouteFields({ route, onChange, departments, fixed = false, apiBaseUrl, buildHeaders, task }) {
  const [versions, setVersions] = useState([]),
    [error, setError] = useState(''),
    [revision, reload] = useState(0);
  const url = apiBaseUrl + '/api/it_tickets/desk/audio';
  const { department_id, line } = route;
  useEffect(() => {
    setVersions([]);
    if (!department_id || !line || !buildHeaders) return;
    const abort = new AbortController();
    const timer = setTimeout(
      () =>
        axios
          .get(url, { headers: buildHeaders(), params: { department_id, line, task }, signal: abort.signal })
          .then((r) => setVersions(r.data.versions))
          .catch(() => {
            if (!abort.signal.aborted) setError('Версии IVR недоступны');
          }),
      250,
    );
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, [url, department_id, line, task, buildHeaders, revision]);
  async function upload(file) {
    if (!file) return;
    const body = new FormData();
    body.set('audio', file);
    body.set('line', line);
    body.set('department_id', department_id);
    if (task) body.set('task', task);
    try {
      const response = await axios.post(url, body, { headers: buildHeaders() });
      onChange({ ...route, ivr_audio_id: response.data.id });
      reload((v) => v + 1);
      setError('');
    } catch (e) {
      setError(e.response?.data?.error || 'Не удалось загрузить запись');
    }
  }
  async function download() {
    try {
      const r = await axios.get(url + '/' + route.ivr_audio_id, {
        headers: buildHeaders(),
        params: { task },
        responseType: 'blob',
      });
      saveBlobAs(r.data, versions.find((v) => v.id === route.ivr_audio_id)?.file_name || 'IVR');
    } catch {
      setError('Не удалось скачать запись IVR');
    }
  }
  return (
    <div className="ith-fields">
      <label>
        Отдел
        <RequestSelect
          label="Отдел линии"
          disabled={fixed || !onChange}
          value={route.department_id}
          onChange={(id) => onChange({ ...route, department_id: Number(id), ivr_audio_id: null })}
          choices={personOptions(departments)}
        />
      </label>
      {Object.entries(ROUTE_LABELS).map(([k, label]) => (
        <label key={k}>
          {label}
          <input
            value={route[k] || ''}
            disabled={!onChange || (fixed && k === 'line')}
            maxLength={2000}
            onChange={(e) =>
              onChange({ ...route, [k]: e.target.value, ...(k === 'line' ? { ivr_audio_id: null } : {}) })
            }
          />
        </label>
      ))}
      <label>
        Тип АТС
        <RequestSelect
          label="Тип АТС"
          disabled={!onChange}
          value={route.pbx_type}
          onChange={(v) => onChange({ ...route, pbx_type: v })}
          choices={['Внутренняя в офисе', 'Внешняя на сервере', 'Внешняя облачная']}
        />
      </label>
      {department_id && line && (
        <>
          <label>
            Версия аудио IVR
            <RequestSelect
              label="Версия записи"
              disabled={!onChange}
              value={route.ivr_audio_id}
              onChange={(v) => onChange({ ...route, ivr_audio_id: Number(v) || null })}
              choices={[
                { value: '', label: 'Без записи' },
                ...versions.map((v) => ({ value: v.id, label: v.file_name + ' · №' + v.id })),
              ]}
            />
          </label>
          {onChange && (
            <label>
              Новая запись IVR
              <input type="file" accept=".wav,.mp3,.ogg,.m4a" onChange={(e) => upload(e.target.files[0])} />
            </label>
          )}
          {route.ivr_audio_id && (
            <button type="button" onClick={download}>
              Скачать запись IVR
            </button>
          )}
        </>
      )}
      {error && <p role="alert">{error}</p>}
    </div>
  );
}

export default function HelpdeskDeskSettings({ apiBaseUrl, buildHeaders, onClose, onSaved, notify }) {
  const [data, set] = useState(null),
    [tab, setTab] = useState('Категории'),
    [saving, busy] = useState(false);
  const [duty, setDuty] = useState(null),
    [night, setNight] = useState(''),
    [period, setPeriod] = useState(1);
  const [primary, setPrimary] = useState(''),
    [reserve, setReserve] = useState(''),
    [error, setError] = useState('');
  const url = apiBaseUrl + '/api/it_tickets/desk';
  useEffect(() => {
    let live = true;
    Promise.all(['settings', 'duty'].map((p) => axios.get(url + '/' + p, { headers: buildHeaders() })))
      .then(([cfg, cal]) => {
        if (live) {
          set(cfg.data);
          setDuty(cal.data);
        }
      })
      .catch((e) => live && setError(e.response?.data?.error || 'Настройки недоступны'));
    return () => {
      live = false;
    };
  }, [url, buildHeaders]);
  const patch = (k, v) => set((d) => ({ ...d, [k]: v }));
  const replace = (key, index, next) =>
    patch(
      key,
      data[key].map((x, i) => (i === index ? next : x)),
    );
  async function save() {
    busy(true);
    setError('');
    try {
      if (tab === 'Дежурства') {
        const response = await axios.put(
          url + '/duty',
          { day: night, primary, reserve, days: Number(period) },
          { headers: buildHeaders() },
        );
        setDuty(response.data);
        // Запись дежурств пишет «Историю» — перечитываем только её, правки других вкладок не трогаем.
        const fresh = await axios.get(url + '/settings', { headers: buildHeaders() });
        set((d) => ({ ...d, history: fresh.data.history }));
      } else {
        const response = await axios.put(url + '/settings', data, { headers: buildHeaders() });
        set(response.data);
      }
      onSaved?.();
      notify?.('Настройки сохранены');
    } catch (e) {
      setError(e.response?.data?.error || 'Не удалось сохранить настройки');
    } finally {
      busy(false);
    }
  }
  return (
    <FullscreenSheet open wide title="Настройки IT Helpdesk" onClose={onClose}>
      <div className="ith-settings">
        <nav>
          {['Категории', 'Программы', 'Телефония', 'Дежурства', 'Telegram', 'История'].map((t) => (
            <button
              type="button"
              aria-pressed={t === tab}
              key={t}
              onClick={() => {
                setTab(t);
                setError('');
              }}
            >
              {t}
            </button>
          ))}
        </nav>
        {data && (
          <fieldset disabled={saving}>
            {tab === 'Категории' && (
              <>
                {data.types.map((t, i) => (
                  <div key={t.id} className="ith-row">
                    <input
                      aria-label="Название категории"
                      value={t.name}
                      maxLength={160}
                      onChange={(e) => replace('types', i, { ...t, name: e.target.value })}
                    />
                    <RequestSelect
                      label="Набор полей"
                      value={t.template}
                      onChange={(v) => replace('types', i, { ...t, template: v })}
                      choices={Object.entries(data.templates).map(([value, label]) => ({ value, label }))}
                    />
                    <RequestSelect
                      label="Кому направлять"
                      value={t.executor_id || ''}
                      onChange={(v) => replace('types', i, { ...t, executor_id: Number(v) || null })}
                      choices={[{ value: '', label: 'Общая очередь' }, ...personOptions(duty?.team || [])]}
                    />
                    <button
                      type="button"
                      aria-label={'Удалить категорию ' + t.name}
                      onClick={() =>
                        patch(
                          'types',
                          data.types.filter((x) => x !== t),
                        )
                      }
                    >
                      ×
                    </button>
                  </div>
                ))}
                <button
                  type="button"
                  onClick={() =>
                    patch('types', [...data.types, { id: crypto.randomUUID(), name: '', template: 'other' }])
                  }
                >
                  + Категория
                </button>
              </>
            )}
            {tab === 'Программы' &&
              ['systems', 'programs'].map((k) => (
                <label key={k}>
                  {k === 'systems' ? 'Системы для учётных записей' : 'Программы'} · по одной в строке
                  <textarea
                    rows={6}
                    value={data[k].join('\n')}
                    onChange={(e) => patch(k, e.target.value.split('\n'))}
                  />
                </label>
              ))}
            {tab === 'Телефония' && (
              <>
                {data.routes.map((r, i) => (
                  <details key={i}>
                    <summary>
                      {r.line || 'Новая линия'} · {r.pbx}
                    </summary>
                    <RouteFields
                      route={r}
                      apiBaseUrl={apiBaseUrl}
                      buildHeaders={buildHeaders}
                      departments={data.departments}
                      onChange={(v) => replace('routes', i, v)}
                    />
                    <button
                      type="button"
                      onClick={() =>
                        patch(
                          'routes',
                          data.routes.filter((_, j) => i !== j),
                        )
                      }
                    >
                      Убрать линию
                    </button>
                  </details>
                ))}
                <button type="button" onClick={() => patch('routes', [...data.routes, {}])}>
                  + Линия
                </button>
              </>
            )}
            {tab === 'Telegram' && (
              <>
                <p>
                  Добавьте бота iCORE в группу и дайте ему право закреплять сообщения. Затем выберите группу для
                  дежурств.
                </p>
                {data.groups.length === 0 && <p>Пока нет подключённых групп.</p>}
                {data.groups.map((g) => (
                  <label key={g.id}>
                    <input
                      type="checkbox"
                      checked={data.group_ids.includes(g.id)}
                      onChange={(e) =>
                        patch(
                          'group_ids',
                          e.target.checked
                            ? [...data.group_ids, g.id]
                            : data.group_ids.filter((i) => i !== g.id),
                        )
                      }
                    />
                    {g.title}
                  </label>
                ))}
              </>
            )}
            {tab === 'Дежурства' && duty && (
              <>
                <div className="ith-fields">
                  <label>
                    Первая ночь
                    <IosDatePicker ariaLabel="Первая ночь" allowEmpty value={night} onChange={setNight} />
                  </label>
                  <label>
                    Ночей по графику 2/2
                    <input
                      type="number"
                      min="1"
                      max="92"
                      value={period}
                      onChange={(e) => setPeriod(e.target.value)}
                    />
                  </label>
                  {[
                    [primary, setPrimary, 'Основной'],
                    [reserve, setReserve, 'Резервный'],
                  ].map(([v, fn, label]) => (
                    <label key={label}>
                      {label}
                      <RequestSelect label={label} value={v} onChange={fn} choices={personOptions(duty.team)} />
                    </label>
                  ))}
                </div>
                <table>
                  <thead>
                    <tr>
                      <th>Ночь</th>
                      <th>Основной</th>
                      <th>Резервный</th>
                    </tr>
                  </thead>
                  <tbody>
                    {duty.dates.map((d) => (
                      <tr key={d.night}>
                        <td>{d.night}</td>
                        {[d.primary_id, d.reserve_id].map((id) => (
                          <td key={id}>{duty.team.find((p) => p.id === id)?.name || id}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </>
            )}
            {tab === 'История' &&
              data.history.map((h, i) => (
                <details key={i}>
                  <summary>
                    {h.name || 'Система'} · {historyDate(h.at)}
                  </summary>
                  <pre>{h.detail}</pre>
                </details>
              ))}
            {tab !== 'История' && (
              <button
                className="tv-btn tv-btn-primary"
                type="button"
                disabled={saving || (tab === 'Дежурства' && (!night || !primary || !reserve))}
                onClick={save}
              >
                {saving ? 'Сохраняю…' : 'Сохранить'}
              </button>
            )}
          </fieldset>
        )}
        {error && <p role="alert">{error}</p>}
      </div>
    </FullscreenSheet>
  );
}
