import assert from 'node:assert/strict';
import test from 'node:test';

import { auditFacts, auditRest } from '../src/components/wiki/auditEvents.js';

/* «Публиковать только в подразделы» — тумблер ветки отдела (владелец
 * 04.12.2026). В журнале поле подписано теми же словами, что и в форме
 * раздела: без словаря запись читалась бы «no_direct_articles: да». */

test('включение тумблера читается словами формы', () => {
    assert.deepEqual(
        auditFacts({ action: 'section.update', details: { no_direct_articles: true } }),
        ['публиковать только в подразделы: да']);
});

test('выключение — тоже', () => {
    assert.deepEqual(
        auditFacts({ action: 'section.update', details: { no_direct_articles: false } }),
        ['публиковать только в подразделы: нет']);
});

test('новая ветка с тумблером говорит об этом в подробностях', () => {
    const item = {
        action: 'section.create',
        details: { name: 'ОП', space_id: 11, visibility_scope: 'restricted',
                   department_id: 367, no_direct_articles: true },
    };
    assert.deepEqual(auditRest(item), [['публиковать только в подразделы', 'да']]);
});
