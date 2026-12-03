/*
 * «Оплата счетов», правки 03.12.2026.
 *
 * Договор у счёта свыше 300 000 ₸ — до согласования (ТЗ Колкомбаевой), а не только перед оплатой: форма
 * называет его красным у поля так же, как откажет сервер (flow.approval_contract_stop). И недочёты разбора
 * роликов 02.12.2026: кнопка Helpdesk IT называет, куда уходит заявка; «№№» в номерах; документы получения
 * услуги — акт, а не накладная; метка «‹ 2» у края доски не закрывает целую колонку.
 *
 * Запуск: node --test tests/payments_review_1203.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

import {
    BOARD_COLUMN_GAP, BOARD_EDGE_ZONE, CONTRACT_ISSUE, FILE_KINDS, HINTS, approvalAhead, boardHidden, boardLayout,
    boardPageTarget, closingDocsWords, contractIssueFor, contractProblem, contractSummary, fileKindOptions,
    helpdeskIssues, helpdeskNext, helpdeskPassLabel, helpdeskPassedText, numbered, plainNumber, purchaseIssues,
    regularIssues, templateContractIssue,
} from '../src/components/payments/paymentsMeta.js';

const ROOT = fileURLToPath(new URL('../', import.meta.url));
const source = (path) => readFileSync(join(ROOT, path), 'utf8');

/* ─── «№№» ─────────────────────────────────────────────────────────────── */

test('номер без знака «№» впереди — как сервер (workflow.plain_number)', () => {
    for (const [raw, plain] of [['12', '12'], ['№12', '12'], ['№ 12/А', '12/А'], ['№№12', '12'], [' № № 7 ', '7'],
        ['#7', '7'], ['N° 5', '5'], ['Nº5', '5'], ['12№', '12№'], ['N5', 'N5'], [null, ''], [undefined, ''], [42, '42']]) {
        assert.equal(plainNumber(raw), plain, String(raw));
    }
    assert.equal(numbered('№ 12'), '№12');
    assert.equal(numbered('12'), '№12');
    assert.equal(numbered(''), '№—');
    assert.equal(contractSummary({ contract_number: '№12', amount: 1000 }).text, '№12');
});

test('подписи номеров идут через numbered — «№» в шаблоне строки больше не ставят', () => {
    const files = ['PaymentsBoard.jsx', 'PaymentsView.jsx', 'PaymentsDictionaries.jsx', 'PaymentRequestCard.jsx',
        'PaymentRequestForm.jsx', 'PaymentStageForm.jsx', 'FixedPaymentsPanel.jsx', 'paymentsUi.jsx'];
    for (const file of files) {
        const text = source(`src/components/payments/${file}`);
        assert.doesNotMatch(text, /№\$\{(?:[a-z_.?]*\.)?(?:number|invoice_number|contract_number)\}/, file);
    }
});

/* ─── Договор до согласования ─────────────────────────────────────────── */

test('согласование впереди: не отправлена, утверждение не начато или ждёт ответа', () => {
    assert.equal(approvalAhead({}), true);
    assert.equal(approvalAhead({ submitted_at: '2026-12-01' }, [{ kind: 'approval', state: 'pending' }]), true);
    assert.equal(approvalAhead({ submitted_at: '2026-12-01' }, [{ kind: 'approval', state: 'waiting' }]), true);
    for (const state of ['open', 'done', 'skipped']) {
        assert.equal(approvalAhead({ submitted_at: '2026-12-01' }, [{ kind: 'approval', state }]), false, state);
    }
    assert.equal(approvalAhead({ submitted_at: '2026-12-01' }, []), false);
});

test('что не так с договором на дату счёта', () => {
    const contract = { number: '№12', status: 'active', starts_on: '2026-01-01', ends_on: '2026-11-01' };
    assert.equal(contractProblem(null), '');
    assert.equal(contractProblem(contract, '2026-10-31'), '');
    assert.equal(contractProblem(contract, '2026-11-01'), '', 'последний день — ещё действует');
    assert.equal(contractProblem(contract, '2026-11-02'), 'срок договора №12 истёк 01.11.2026');
    assert.equal(contractProblem(contract, '2025-12-31'), 'договор №12 вступает в силу только 01.01.2026');
    assert.equal(contractProblem({ ...contract, status: 'terminated' }, '2026-10-31'), 'договор №12 недействующий');
});

test('пункт «Договор» у счёта свыше порога', () => {
    const expired = { number: '12', status: 'active', ends_on: '2026-11-01' };
    assert.equal(contractIssueFor({ amount: 300000 }), '', 'ровно порог — без договора');
    assert.equal(contractIssueFor({ amount: 300000.01 }), CONTRACT_ISSUE);
    assert.equal(contractIssueFor({ amount: 900000, noContract: true }), '');
    assert.equal(contractIssueFor({ amount: 900000, contractId: 7, contract: null }), '', 'не найден в справочнике — решит сервер');
    assert.equal(contractIssueFor({ amount: 900000, contractId: 7, contract: expired, onDate: '2026-11-10' }),
        'срок договора №12 истёк 01.11.2026 — выберите действующий договор или «Без договора»');
    assert.equal(contractIssueFor({ amount: 900000, contractId: 7, contract: expired, onDate: '2026-10-10' }), '');
    assert.equal(contractIssueFor({ amount: 500000, threshold: 1000000 }), '', 'порог из настроек');
});

test('регулярный платёж: договор — из справочника, исправляет администратор', () => {
    assert.equal(templateContractIssue({ amount: 900000 }), '', 'без платежа — нечего проверять');
    assert.equal(templateContractIssue({ amount: 200000, template: {} }), '');
    assert.equal(templateContractIssue({ amount: 900000, template: { no_contract: true } }), '');
    assert.equal(templateContractIssue({ amount: 900000, template: {} }),
        'в справочнике у платежа не указан договор или «Без договора» — попросите администратора дополнить');
    assert.equal(templateContractIssue({
        amount: 900000, template: { contract_id: 3 }, contract: { number: '7', status: 'cancelled' },
    }), 'в справочнике у платежа договор №7 недействующий — попросите администратора указать действующий договор или «Без договора»');
});

test('пункт договора — у поля «Договор» с текстом причины', () => {
    const draft = { request_kind: 'purchase', payment_method: 'invoice', expense_name: 'Столы', due_on: '2026-12-20' };
    const reason = 'срок договора №12 истёк 01.11.2026 — выберите действующий договор или «Без договора»';
    assert.equal(purchaseIssues(draft, { contractMissing: reason }).find((item) => item.key === 'contract_id')?.text, reason);
    assert.equal(purchaseIssues(draft, { contractMissing: true }).find((item) => item.key === 'contract_id')?.text, CONTRACT_ISSUE);
    assert.equal(purchaseIssues(draft, {}).find((item) => item.key === 'contract_id'), undefined);
    const regular = regularIssues({ request_kind: 'regular', fixed_template_id: 4 }, {
        template: { id: 4, counterparty_id: 1, legal_entity_id: 2 }, contractMissing: 'в справочнике у платежа …',
    });
    assert.ok(regular.some((item) => item.key === 'fixed_template_id' && item.text === 'в справочнике у платежа …'));
});

test('Helpdesk IT: договор с подобранным поставщиком — его пункт', () => {
    const draft = { payment_method: 'invoice', object_type: 'goods', accounting_category: 'asset', invoice_number: 'СЧ-1',
        invoice_date: '2026-12-01' };
    const issues = helpdeskIssues(draft, { inStock: false, hasInvoice: true, contractMissing: CONTRACT_ISSUE });
    assert.ok(issues.some((item) => item.key === 'contract_id' && item.text === CONTRACT_ISSUE));
    assert.ok(!helpdeskIssues(draft, { inStock: false, hasInvoice: true }).some((item) => item.key === 'contract_id'));
    const form = source('src/components/payments/PaymentStageForm.jsx');
    assert.ok(form.includes("anchor=\"contract_id\""), 'поле договора — якорь пункта');
});

/* ─── Кнопка Helpdesk IT ──────────────────────────────────────────────── */

test('кнопка Helpdesk IT называет, куда уходит заявка', () => {
    const steps = (...kinds) => [
        { kind: 'manager_approval', position: 10, state: 'done' },
        { kind: 'it_review', position: 12, state: 'open' },
        ...kinds.map(([kind, position, state = 'pending']) => ({ kind, position, state })),
    ];
    const withEntity = steps(['approval', 20], ['entity_clarify', 15], ['invoice_payment', 30]);
    assert.equal(helpdeskNext(withEntity), 'entity_clarify');
    assert.equal(helpdeskPassLabel(withEntity), 'Передать в бухгалтерию');
    const straight = steps(['approval', 20], ['invoice_payment', 30]);
    assert.equal(helpdeskPassLabel(straight), 'Передать на утверждение');
    assert.equal(helpdeskPassLabel(steps(['entity_clarify', 15, 'done'], ['approval', 20])), 'Передать на утверждение');
    assert.equal(helpdeskPassLabel([]), 'Передать дальше');
    assert.equal(helpdeskPassedText('entity_clarify'), 'Передано в бухгалтерию: она выберет юр. лицо');
    assert.equal(helpdeskPassedText('approval'), 'Передано на утверждение');
    assert.equal(helpdeskPassedText('initiation'), 'Заявка вернулась инициатору');
    assert.equal(helpdeskPassedText(undefined), 'Передано дальше');
    const itStock = Object.fromEntries(HINTS.itStock.options);
    assert.match(itStock['Нет'], /в бухгалтерию, затем на утверждение/);
});

test('«Только вручную» называет нынешний тип заявки', () => {
    const manual = Object.fromEntries(HINTS.autoCreate.options)['Только вручную'];
    assert.equal(manual, 'заявку заводит человек: «Создать заявку» → «Оплата по действующему/регулярному обязательству»');
});

/* ─── Документы получения услуги ──────────────────────────────────────── */

test('у услуги первым — акт (АВР), у товара — накладная', () => {
    const first = (place, objectType) => fileKindOptions(place, objectType)[0].value;
    assert.equal(first('receiving', 'service'), 'act');
    assert.equal(first('receiving', 'goods'), 'waybill');
    assert.equal(first('closing_docs', 'service'), 'act');
    assert.equal(first('closing_docs', 'goods'), 'waybill');
    assert.deepEqual(fileKindOptions('receiving').map((item) => item.value), FILE_KINDS.receiving, 'без типа — как было');
    assert.deepEqual(fileKindOptions('receiving', 'service').map((item) => item.value).sort(), [...FILE_KINDS.receiving].sort(),
        'набор тот же, меняется порядок');
    assert.deepEqual(fileKindOptions('invoice_payment', 'service').map((item) => item.value), FILE_KINDS.invoice_payment);
    assert.deepEqual(closingDocsWords('service'), { ask: 'акт (АВР) или чек', list: 'Акт (АВР) или чек' });
    assert.deepEqual(closingDocsWords('goods'), { ask: 'накладную, акт или чек', list: 'Накладная, акт или чек' });
});

/* ─── Метка «‹ N» у края доски ────────────────────────────────────────── */

/* Что видно при прокрутке x: целые колонки и сколько пикселей выглядывает слева и справа. */
const view = (x, layout, count, area) => {
    const step = layout.width + BOARD_COLUMN_GAP;
    const full = [];
    let left = null;
    let right = null;
    for (let index = 0; index < count; index += 1) {
        const start = index * step - x;
        const end = start + layout.width;
        if (start >= -2 && end <= area + 2) full.push(index);
        else if (end > 0 && start < 0) left = end;
        else if (start < area && end > area) right = area - start;
    }
    return { full, left, right };
};

test('листание меткой: под меткой у края — выглядывающая колонка, а не заголовок целой', () => {
    const areas = [520, 600, 700, 900, 1000, 1150, 1280, 1400, 1680, 2000];
    for (const area of areas) {
        for (let count = 2; count <= 14; count += 1) {
            const layout = boardLayout(area, count);
            if (layout.fits) {
                assert.equal(boardPageTarget(0, layout, 1, count, area), 0);
                continue;
            }
            const columns = Array.from({ length: count }, (_value, index) => index);
            const max = count * layout.width + (count - 1) * BOARD_COLUMN_GAP - area;
            const label = `${area}px, ${count} колонок`;
            // Встаёт ли целая колонка с соседями шириной в зону метки по обоим краям. На совсем узком поле
            // (одна колонка шире 370 px) — нет: тогда соседи выглядывают поровну.
            const roomy = area - layout.width - 2 * BOARD_COLUMN_GAP >= 2 * BOARD_EDGE_ZONE;
            for (const direction of [1, -1]) {
                let x = direction > 0 ? 0 : max;
                for (let press = 0; press < count + 2; press += 1) {
                    const hidden = boardHidden(columns, layout, x, area);
                    if (!(direction > 0 ? hidden.right : hidden.left).length) break;
                    const before = view(x, layout, count, area);
                    const next = boardPageTarget(x, layout, direction, count, area);
                    assert.ok(direction > 0 ? next > x : next < x, `${label}: метка двигает доску`);
                    assert.ok(next >= 0 && next <= max, `${label}: в пределах доски`);
                    const after = view(next, layout, count, area);
                    // Последняя виденная колонка остаётся на экране целиком — взгляд не теряет место;
                    // если целая колонка одна — метка показывает соседнюю.
                    const kept = before.full.length > 1
                        ? (direction > 0 ? before.full[before.full.length - 1] : before.full[0])
                        : before.full[0] + direction;
                    assert.ok(after.full.includes(kept), before.full.length > 1
                        ? `${label}: колонка ${kept} осталась на экране` : `${label}: на одну колонку`);
                    // Её уже показывает конец (начало) доски — метка ведёт сразу туда, а не на шаг до края.
                    const edge = direction > 0 ? max : 0;
                    if (view(edge, layout, count, area).full.includes(kept)) {
                        assert.equal(next, edge, `${label}: с x=${x} сразу ${direction > 0 ? 'в конец' : 'в начало'}`);
                    }
                    // Где осталась метка — под ней выглядывающая колонка не уже зоны метки.
                    const shown = boardHidden(columns, layout, next, area);
                    if (roomy) {
                        if (shown.left.length) assert.ok(after.left >= BOARD_EDGE_ZONE, `${label}: слева ${after.left}px при x=${next}`);
                        if (shown.right.length) assert.ok(after.right >= BOARD_EDGE_ZONE, `${label}: справа ${after.right}px при x=${next}`);
                    } else if (shown.left.length && shown.right.length) {
                        assert.ok(Math.abs(after.left - after.right) <= 1, `${label}: соседи поровну при x=${next}`);
                    }
                    x = next;
                }
                assert.equal(x, direction > 0 ? max : 0, `${label}: метки доводят до ${direction > 0 ? 'конца' : 'начала'}`);
            }
        }
    }
});

test('доска листает меткой через boardPageTarget', () => {
    const board = source('src/components/payments/PaymentsBoard.jsx');
    assert.ok(board.includes('const target = boardPageTarget(node.scrollLeft, layout, direction, columns.length, area);'));
    assert.doesNotMatch(board, /boardPageStep\(/);
});
