import React, { useEffect, useRef, useState } from 'react';
import { Check, Loader2 } from 'lucide-react';
import { Footnote, Group, SearchField, StatusWord, useDebounced } from '../fixed_assets/fixedAssetsUi';
import { employeeSearchReady } from './requestsMeta';

/*
 * Выбор сотрудника «по первым буквам ФИО» (ТЗ 3.3, закрытие FTE без нового кандидата). Список ищет сервер
 * (/requests/employees): во всём штате, а у бывшего сотрудника — и среди уволенных; держать их всех в браузере незачем.
 * variant — internal | former: при смене варианта прежний выбор сбрасывает родитель.
 */
export default function EmployeePicker({ api, variant, value, onChange, invalid = false }) {
    const [text, setText] = useState('');
    const query = useDebounced(text.trim());
    const [items, setItems] = useState([]);
    const [loading, setLoading] = useState(false);
    const ticket = useRef(0);

    useEffect(() => {
        if (!employeeSearchReady(query)) { setItems([]); setLoading(false); return; }
        const mine = ticket.current + 1;
        ticket.current = mine;
        setLoading(true);
        api.get('/requests/employees', { q: query, variant })
            .then(({ data }) => { if (ticket.current === mine) setItems(data.items || []); })
            .catch(() => { if (ticket.current === mine) setItems([]); })
            .finally(() => { if (ticket.current === mine) setLoading(false); });
    }, [api, query, variant]);

    return (
        <div className="space-y-2">
            <SearchField value={text} onChange={setText} autoFocus ariaLabel="Поиск сотрудника"
                         placeholder="Первые буквы фамилии или имени" />
            {value && !items.some((person) => person.id === value.id) && (
                <Group>
                    <Row person={value} selected onPick={() => onChange(value)} />
                </Group>
            )}
            {items.length > 0 && (
                <Group className={invalid ? 'ring-2 ring-rose-300' : ''}>
                    {items.map((person) => (
                        <Row key={person.id} person={person} selected={value?.id === person.id} onPick={() => onChange(person)} />
                    ))}
                </Group>
            )}
            {loading && <div className="flex items-center gap-2 px-1 text-[12.5px] text-slate-500"><Loader2 size={14} className="animate-spin" /> Ищем…</div>}
            {!loading && employeeSearchReady(query) && !items.length && (
                <Footnote>{variant === 'former' ? 'Никого не нашли — проверьте написание.' : 'Среди работающих никого не нашли.'}</Footnote>
            )}
        </div>
    );
}

const Row = ({ person, selected, onPick }) => (
    <button type="button" onClick={onPick} aria-pressed={selected}
            className={`flex w-full items-center gap-3 px-4 py-2.5 text-left transition ${selected ? 'bg-blue-50/70' : 'hover:bg-slate-50'}`}>
        <div className="min-w-0 flex-1">
            <div className="truncate text-[14px] text-slate-900">{person.name}</div>
            {person.department_name && <div className="truncate text-[12.5px] text-slate-500">{person.department_name}</div>}
        </div>
        {person.fired && <StatusWord tone="slate">уволен</StatusWord>}
        {selected && <Check size={17} className="shrink-0 text-blue-600" />}
    </button>
);
