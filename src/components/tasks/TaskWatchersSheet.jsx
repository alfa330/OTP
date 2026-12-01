import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Check } from 'lucide-react';
import { IosModal, iosBtnPrimary, iosBtnSecondary, iosCard, iosInput } from '../ui/ios';

/*
 * Наблюдатели задачи — прямо из карточки (задача #401).
 *
 * С 01.12.2026 (владелец: «вернуть добавление наблюдателей») наблюдатель —
 * любой, у кого открыт раздел «Задачи»: он видит эту задачу, даже если его нет в
 * составе доски, и только смотрит. До того звать можно было лишь людей доски с
 * отметкой «видит только свои», а после переноса 26.11 таких не осталось — и
 * кнопка пропала. Людей теперь десятки, поэтому сверху поиск по ФИО и отделу.
 *
 * Выбранное — мягкой голубой заливкой с галочкой, наведение — лёгким фоном,
 * как в остальном разделе (выбор не чернеет). Сохраняется одним запросом.
 */

/* Поиск без учёта регистра и «ё»: «Ерлан» находится и по «ёрлан». */
const searchKey = (value) => String(value || '').toLocaleLowerCase('ru').replace(/ё/g, 'е');

const initials = (name) => String(name || '?')
  .split(/\s+/)
  .filter(Boolean)
  .slice(0, 2)
  .map((part) => part[0])
  .join('')
  .toUpperCase();

const TaskWatchersSheet = ({
  open,
  onClose,
  taskKey = '',
  projectName = '',
  candidates = [],
  selectedIds = [],
  onSave,
}) => {
  const [picked, setPicked] = useState(() => new Set());
  const [saving, setSaving] = useState(false);
  const [query, setQuery] = useState('');

  /* Открыли — начинаем с того, что сейчас у задачи. Только по открытию: карточка
     под окном перерисовывается (минутный таймер, обновление списка), и зависеть
     от её массива значило бы сбрасывать отметки посреди выбора. */
  const selectedRef = useRef(selectedIds);
  selectedRef.current = selectedIds;
  useEffect(() => {
    if (!open) return;
    setPicked(new Set((selectedRef.current || []).map(String)));
    setQuery('');
  }, [open]);

  /* Уже выбранные — сверху: их снимают чаще, чем ищут. Порядок внутри групп —
     как прислал сервер (по ФИО). */
  const shown = useMemo(() => {
    const needle = searchKey(query.trim());
    const initial = new Set((selectedRef.current || []).map(String));
    const list = (candidates || []).filter((person) => !needle
      || searchKey(person.name).includes(needle) || searchKey(person.department).includes(needle));
    return [
      ...list.filter((person) => initial.has(String(person.id))),
      ...list.filter((person) => !initial.has(String(person.id))),
    ];
  }, [candidates, query, open]); // eslint-disable-line react-hooks/exhaustive-deps

  const unchanged = useMemo(() => {
    const current = new Set((selectedIds || []).map(String));
    return current.size === picked.size && [...picked].every((id) => current.has(id));
  }, [selectedIds, picked]);

  const toggle = (personId) => setPicked((prev) => {
    const next = new Set(prev);
    const key = String(personId);
    if (next.has(key)) next.delete(key);
    else next.add(key);
    return next;
  });

  const save = async () => {
    if (unchanged) {
      onClose?.();
      return;
    }
    setSaving(true);
    try {
      const ok = await onSave?.([...picked].map(Number));
      if (ok !== false) onClose?.();
    } finally {
      setSaving(false);
    }
  };

  const footer = (
    <div className="flex w-full items-center justify-end gap-2">
      <button type="button" className={iosBtnSecondary} onClick={onClose} disabled={saving}>Отмена</button>
      <button type="button" className={iosBtnPrimary} onClick={save} disabled={saving}>
        {saving ? 'Сохраняю…' : 'Готово'}
      </button>
    </div>
  );

  return (
    <IosModal
      open={open}
      onClose={onClose}
      title="Наблюдатели"
      subtitle={[taskKey, 'видят задачу, но не работают с ней'].filter(Boolean).join(' · ')}
      maxWidth="max-w-md"
      footer={footer}
    >
      {candidates.length > 8 && (
        <input
          className={`${iosInput} mb-3`}
          value={query}
          placeholder="Найти по ФИО или отделу…"
          aria-label="Найти наблюдателя"
          onChange={(event) => setQuery(event.target.value)}
        />
      )}
      {shown.length ? (
        <ul className={`${iosCard} divide-y divide-slate-100 overflow-hidden`} role="listbox" aria-multiselectable="true">
          {shown.map((person) => {
            const active = picked.has(String(person.id));
            return (
              <li key={person.id}>
                <button
                  type="button"
                  role="option"
                  aria-selected={active}
                  disabled={saving}
                  onClick={() => toggle(person.id)}
                  className={`flex w-full items-center gap-3 px-3.5 py-2.5 text-left transition active:scale-[0.99] ${
                    active ? 'bg-[#eef4ff]' : 'hover:bg-[#f6f6f4]'
                  }`}
                >
                  <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-slate-100 text-[11px] font-semibold text-slate-500">
                    {initials(person.name)}
                  </span>
                  <span className="min-w-0 grow basis-0">
                    <span className={`block truncate text-[13.5px] font-medium ${active ? 'text-[#1d4ed8]' : 'text-slate-800'}`}>
                      {person.name}
                    </span>
                    {person.department && (
                      <span className="block truncate text-[12px] text-slate-500">{person.department}</span>
                    )}
                  </span>
                  <span className="grid h-5 w-5 shrink-0 place-items-center">
                    {active && <Check size={17} strokeWidth={2.4} className="text-[#2563eb]" />}
                  </span>
                </button>
              </li>
            );
          })}
        </ul>
      ) : (
        <p className="px-1 py-6 text-center text-[13px] text-slate-500">
          {query.trim() ? 'Никого не нашли — проверьте ФИО или отдел.' : 'Позвать некого: в разделе «Задачи» больше никого нет.'}
        </p>
      )}
    </IosModal>
  );
};

export default TaskWatchersSheet;
