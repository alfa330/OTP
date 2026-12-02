import React, { useId, useState } from 'react';
import CustomSelect from '../ui/CustomSelect';
import IosDatePicker from '../ui/DatePicker';
import TaskDateTimeField from './TaskDateTimeField';
import HelpdeskWorkplacePicker from './HelpdeskWorkplacePicker';

const options = (list) => list.map((value) => ({ value, label: value }));

export const visibleFields = (ticket) =>
  (ticket.requestFields || []).filter(
    (field) => !field.when || field.when.slice(1).includes(ticket.details?.[field.when[0]]),
  );

export function RequestSelect({ label, value, choices, onChange, disabled, placeholder }) {
  return (
    <CustomSelect
      className="tv-person-select"
      variant="ios"
      ariaLabel={label}
      options={choices.map((c) => (typeof c === 'object' ? c : { value: c, label: c }))}
      value={value ?? ''}
      placeholder={placeholder || label}
      disabled={disabled}
      searchable={choices.length > 8}
      onChange={onChange}
    />
  );
}

export default function HelpdeskRequestFields({ ticket, meta, onChange, cabinets, locked, issueFor }) {
  const [open, setOpen] = useState({});
  const root = useId();
  const details = ticket.details || {};
  const routes = (meta?.routes || []).filter((r) => String(r.department_id) === String(ticket.departmentId));
  const pbx = routes.find((r) => r.park === details.park)?.pbx;
  const sharedPbx =
    pbx && meta.routes.some((r) => r.pbx === pbx && String(r.department_id) !== String(ticket.departmentId));
  const fields = visibleFields(ticket).filter((f) => f.key !== 'pbx_scope' || sharedPbx);
  const workplace = fields.find((f) => f.type === 'workplace') || {
    key: 'workplace',
    type: 'workplace',
    label: 'Рабочее место / кабинет',
  };
  const groups = [
    { id: 'workplace', title: 'РМ', fields: [workplace] },
    { id: 'details', title: 'Поля заявки', fields: fields.filter((f) => f.type !== 'workplace') },
    {
      id: 'phone',
      title: 'Контактный телефон',
      fields: [{ key: 'phone', label: 'Контактный телефон', type: 'tel' }],
    },
  ];
  const directories = {
    ...meta?.directories,
    parks: [...new Set(routes.map((r) => r.park).filter(Boolean))],
    lines: [...new Set(routes.map((r) => r.line).filter(Boolean))],
  };
  const update = (f, value) => {
    if (f.key === 'phone') onChange({ phone: value });
    else onChange({ details: { ...details, ...(f.key === 'park' ? { pbx_scope: '' } : {}), [f.key]: value } });
  };
  const issue = (f) => issueFor('desk-' + f.key);
  return (
    <>
      <div className="tv-composer-row">
        <span className="tv-composer-row-label">Отдел *</span>
        <div className="tv-composer-row-body" data-issue-anchor="desk-department">
          <RequestSelect
            label="Отдел заявителя"
            value={String(ticket.departmentId || '')}
            choices={(meta?.departments || []).map((d) => ({ value: String(d.id), label: d.name }))}
            disabled={locked}
            onChange={(departmentId) =>
              onChange({ departmentId, details: { ...details, line: '', park: '', pbx_scope: '' } })
            }
          />
          {issueFor('desk-department') && <p className="tv-brief-issue">{issueFor('desk-department')}</p>}
        </div>
      </div>
      <div className="tv-composer-row" data-issue-anchor="desk-impact">
        <span className="tv-composer-row-label">Масштаб *</span>
        <div className="tv-composer-row-body">
          <RequestSelect
            label="Сколько людей не может работать?"
            choices={options(meta?.impact || [])}
            value={ticket.impact}
            disabled={locked}
            onChange={(impact) => onChange({ impact })}
          />
          {issueFor('desk-impact') && <p className="tv-brief-issue">{issueFor('desk-impact')}</p>}
        </div>
      </div>
      <div className="tv-composer-chips">
        {groups
          .filter((g) => g.fields.length)
          .map((g) => {
            const shown = Boolean(
              (open[g.id] ?? (g.id === 'workplace' && ticket.aiWorkplace)) || g.fields.some(issue),
            );
            return (
              <button
                type="button"
                key={g.id}
                className={'tv-composer-chip ' + (shown ? 'is-active' : '')}
                aria-expanded={shown}
                disabled={locked}
                onClick={() => setOpen((prev) => ({ ...prev, [g.id]: !shown }))}
              >
                <span className="tv-composer-chip-sign">{shown ? '−' : '+'}</span>
                {g.title}
                {/* Телефон живёт не в details, а в ticket.phone — иначе ✓ у него не появлялась. */}
                {g.fields.some((f) => (f.key === 'phone' ? ticket.phone : details[f.key])) && (
                  <span aria-label="Заполнено">✓</span>
                )}
              </button>
            );
          })}
      </div>
      {groups
        .filter((g) => (open[g.id] ?? (g.id === 'workplace' && ticket.aiWorkplace)) || g.fields.some(issue))
        .map(
          (g) =>
            g.fields.length > 0 && (
              <div key={g.id} className="tv-composer-details tv-hd-fields">
                {g.fields.map((f) => {
                  const id = root + f.key,
                    value = f.key === 'phone' ? ticket.phone || '' : details[f.key] || '';
                  const list = directories[f.directory] || f.options || [];
                  return (
                    <div
                      className={'tv-hd-field ' + (f.type === 'workplace' ? 'is-wide' : '')}
                      key={f.key}
                      data-issue-anchor={'desk-' + f.key}
                    >
                      <label id={id} htmlFor={id + '-input'} className="tv-hd-field-label">
                        {f.label}
                        {f.required ? ' *' : ''}
                      </label>
                      {f.type === 'workplace' ? (
                        <HelpdeskWorkplacePicker
                          labelId={id}
                          value={value}
                          cabinets={cabinets}
                          disabled={locked}
                          onChange={(next) => update(f, next)}
                        />
                      ) : f.type === 'multi' ? (
                        <div>
                          {list.map((item) => {
                            const selected = value.split(', ').filter(Boolean);
                            return (
                              <label key={item} className="tv-hd-choice">
                                <input
                                  type="checkbox"
                                  checked={selected.includes(item)}
                                  disabled={locked}
                                  onChange={(e) =>
                                    update(
                                      f,
                                      (e.target.checked
                                        ? [...selected, item]
                                        : selected.filter((x) => x !== item)
                                      ).join(', '),
                                    )
                                  }
                                />
                                {item}
                              </label>
                            );
                          })}
                        </div>
                      ) : f.type === 'select' || (f.directory && list.length) ? (
                        <RequestSelect
                          label={f.label}
                          value={value}
                          choices={options(list)}
                          disabled={locked}
                          onChange={(next) => update(f, next)}
                        />
                      ) : f.type === 'date' ? (
                        <IosDatePicker
                          ariaLabel={f.label}
                          allowEmpty
                          value={value}
                          disabled={locked}
                          onChange={(v) => update(f, v)}
                        />
                      ) : f.type === 'datetime-local' ? (
                        <TaskDateTimeField
                          ariaLabel={f.label}
                          size="form"
                          value={value}
                          disabled={locked}
                          onChange={(v) => update(f, v)}
                        />
                      ) : f.type === 'textarea' ? (
                        <textarea
                          id={id + '-input'}
                          className="tv-textarea"
                          value={value}
                          disabled={locked}
                          placeholder={f.attachment ? 'Можно приложить файл через «+ Файлы»' : ''}
                          onChange={(e) => update(f, e.target.value)}
                        />
                      ) : (
                        <input
                          id={id + '-input'}
                          className="tv-input"
                          type={f.type || 'text'}
                          min={f.type === 'number' ? 1 : undefined}
                          value={value}
                          disabled={locked}
                          onChange={(e) => update(f, e.target.value)}
                        />
                      )}
                      {issue(f) && <p className="tv-brief-issue">{issue(f)}</p>}
                    </div>
                  );
                })}
              </div>
            ),
        )}
      {routes
        .filter((r) => r.park && r.park === details.park)
        .map((r) => (
          <div key={r.line}>
            {r.line} · {r.pbx}
          </div>
        ))}
    </>
  );
}
