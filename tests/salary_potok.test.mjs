import test from 'node:test';
import assert from 'node:assert/strict';

import {
    POTOK_FULL_TIME_OKLAD,
    POTOK_PLAN_PER_FTE,
    POTOK_CHURN_PRICE_STEPS,
    POTOK_FOCUS_PRICE_STEPS,
    calculatePotokMonthlyPlan,
    calculatePotokSalary,
    potokChurnDealPrice,
    potokFocusDealPrice,
} from '../src/utils/salaryFormula.js';

// Эталон — памятка «Расчёт дохода оператора и мотивационная сетка. Группа «Поток»»
// (задача IC-6, декабрь 2026): оклад 150 000 ₸ на полную занятость, пропорционально
// FTE и отработанным часам, и две шкалы цены сделки. План (150 продаж на 1 FTE,
// новичку ×0,8) и вычеты памятка не меняла.
const PLAN_PER_FTE = 150;
const NORM_FTE = 176;

test('оклад по таблице памятки: 8 ч — 150 000 ₸, 6 ч — 112 500 ₸, 4 ч — 75 000 ₸', () => {
    // «График | Часы в месяц | Занятость (FTE) | Окладная часть»
    assert.equal(POTOK_FULL_TIME_OKLAD, 150000);
    assert.equal(calculatePotokSalary({ hoursWorked: 176, hoursNorm: 176, normHoursFte: NORM_FTE }).oklad, 150000);
    assert.equal(calculatePotokSalary({ hoursWorked: 132, hoursNorm: 132, normHoursFte: NORM_FTE }).oklad, 112500);
    assert.equal(calculatePotokSalary({ hoursWorked: 88, hoursNorm: 88, normHoursFte: NORM_FTE }).oklad, 75000);
});

test('полная занятость — 150 000 ₸ в любом месяце: оклад идёт от нормы 1 FTE месяца', () => {
    // 30 дней — 21 раб. день × 8 = 168 ч, февраль — 20 × 8 = 160 ч.
    assert.equal(calculatePotokSalary({ hoursWorked: 168, hoursNorm: 168, normHoursFte: 168 }).oklad, 150000);
    assert.equal(calculatePotokSalary({ hoursWorked: 126, hoursNorm: 126, normHoursFte: 168 }).oklad, 112500);
    assert.equal(calculatePotokSalary({ hoursWorked: 84, hoursNorm: 84, normHoursFte: 168 }).oklad, 75000);
    assert.equal(calculatePotokSalary({ hoursWorked: 160, hoursNorm: 160, normHoursFte: 160 }).oklad, 150000);
});

test('неполный месяц и переработка — пропорционально отработанным часам', () => {
    const half = calculatePotokSalary({ hoursWorked: 88, hoursNorm: 176, normHoursFte: NORM_FTE });
    assert.equal(half.oklad, 75000);
    assert.equal(half.hoursPercentage, 50);

    const part = calculatePotokSalary({ hoursWorked: 100, hoursNorm: 176, normHoursFte: NORM_FTE });
    assert.equal(Number(part.oklad.toFixed(2)), 85227.27);

    // Потолка в памятке нет — сверх нормы оклад растёт так же, как и раньше по часам.
    const extra = calculatePotokSalary({ hoursWorked: 190, hoursNorm: 176, normHoursFte: NORM_FTE });
    assert.equal(Number(extra.oklad.toFixed(2)), 161931.82);
});

test('оклад на полную занятость редактируется', () => {
    const custom = calculatePotokSalary({ hoursWorked: 88, hoursNorm: 88, normHoursFte: NORM_FTE, fullTimeOklad: 160000 });
    assert.equal(custom.oklad, 80000);
    assert.equal(custom.fullTimeOklad, 160000);

    // Пустое поле — значение по памятке, ноль — честный ноль.
    assert.equal(calculatePotokSalary({ hoursWorked: 176, normHoursFte: NORM_FTE, fullTimeOklad: '' }).oklad, 150000);
    assert.equal(calculatePotokSalary({ hoursWorked: 176, normHoursFte: NORM_FTE, fullTimeOklad: 0 }).oklad, 0);
});

test('без нормы 1 FTE оклад считается от 176 ч, а не делится на ноль', () => {
    const r = calculatePotokSalary({ hoursWorked: 176, hoursNorm: 176, normHoursFte: '' });
    assert.equal(r.normHoursFte, 176);
    assert.equal(r.oklad, 150000);
});

test('шкала «Отток-база» — строки памятки и их границы', () => {
    assert.equal(potokChurnDealPrice(0), 400);           // менее 70%
    assert.equal(potokChurnDealPrice(0.6999), 400);
    assert.equal(potokChurnDealPrice(0.7), 600);         // 70–79,9%
    assert.equal(potokChurnDealPrice(0.799), 600);
    assert.equal(potokChurnDealPrice(0.8), 800);         // 80–89,9%
    assert.equal(potokChurnDealPrice(0.9), 900);         // 90–99,9%
    assert.equal(potokChurnDealPrice(0.999), 900);
    assert.equal(potokChurnDealPrice(1), 1000);          // 100–119,9%
    assert.equal(potokChurnDealPrice(1.199), 1000);
    assert.equal(potokChurnDealPrice(1.2), 1250);        // 120–149,9%
    assert.equal(potokChurnDealPrice(1.499), 1250);
    assert.equal(potokChurnDealPrice(1.5), 1300);        // 150–199,9%
    assert.equal(potokChurnDealPrice(1.999), 1300);
    assert.equal(potokChurnDealPrice(2), 1400);          // 200% и выше
    assert.equal(potokChurnDealPrice(5), 1400);
});

test('шкала «Фокус база» — строки памятки, от 200% — те же 2 900 ₸', () => {
    assert.equal(potokFocusDealPrice(0), 1000);          // менее 70%
    assert.equal(potokFocusDealPrice(0.6999), 1000);
    assert.equal(potokFocusDealPrice(0.7), 1500);        // 70–79,9%
    assert.equal(potokFocusDealPrice(0.8), 1700);        // 80–89,9%
    assert.equal(potokFocusDealPrice(0.9), 1900);        // 90–99,9%
    assert.equal(potokFocusDealPrice(1), 2100);          // 100–119,9%
    assert.equal(potokFocusDealPrice(1.2), 2300);        // 120–139,9%
    assert.equal(potokFocusDealPrice(1.399), 2300);
    assert.equal(potokFocusDealPrice(1.4), 2500);        // 140–159,9%
    assert.equal(potokFocusDealPrice(1.6), 2700);        // 160–179,9%
    assert.equal(potokFocusDealPrice(1.8), 2900);        // 180–199,9%
    assert.equal(potokFocusDealPrice(1.999), 2900);
    // Строки «200% и выше» в памятке нет — решение владельца 04.12.2026: 2 900 ₸.
    assert.equal(potokFocusDealPrice(2), 2900);
    assert.equal(potokFocusDealPrice(10), 2900);
});

test('подписи шкал сходятся с порогами формулы', () => {
    // В прежнем файле подпись «120%–140%» стояла у порога 150% — здесь подпись
    // каждой строки выводится из соседних порогов и сверяется.
    const pct = (share) => Math.round(share * 100);
    for (const steps of [POTOK_CHURN_PRICE_STEPS, POTOK_FOCUS_PRICE_STEPS]) {
        assert.equal(steps[0].from, 0);
        assert.equal(steps[0].label, `Менее ${pct(steps[1].from)}%`);
        for (let i = 1; i < steps.length - 1; i += 1) {
            const upper = `${pct(steps[i + 1].from) - 1},9`;
            assert.equal(steps[i].label, `${pct(steps[i].from)}–${upper}%`, steps[i].label);
        }
        const last = steps[steps.length - 1];
        assert.equal(last.label, `${pct(last.from)}% и выше`);
        // Цена растёт со ступенью — иначе перевыполнение платило бы меньше.
        for (let i = 1; i < steps.length; i += 1) {
            assert.ok(steps[i].price > steps[i - 1].price);
            assert.ok(steps[i].from > steps[i - 1].from);
        }
    }
});

test('ровно на границе ступени платится верхняя ступень, а не нижняя', () => {
    // 168-часовой месяц, 156 ч: план = 150 ÷ 168 × 156 = 139,2857…; 195 продаж — ровно 140%.
    // Частное двух дробей даёт 1,3999999999999997 — без допуска «Фокус» ушёл бы в 2 300 ₸.
    const focus = calculatePotokSalary({
        hoursWorked: 156, hoursNorm: 168, focusSales: 195, planPerFte: PLAN_PER_FTE, normHoursFte: 168,
    });
    assert.equal(Number((focus.planPercent * 100).toFixed(6)), 140);
    assert.equal(focus.focusPrice, 2500);

    // Новичок, 150 ч того же месяца: план 107,142857…; 75 продаж — ровно 70%.
    const newbie = calculatePotokSalary({
        hoursWorked: 150, hoursNorm: 168, churnSales: 75, planPerFte: PLAN_PER_FTE, normHoursFte: 168, newbie: true,
    });
    assert.equal(Number((newbie.planPercent * 100).toFixed(6)), 70);
    assert.equal(newbie.churnPrice, 600);
    assert.equal(newbie.focusPrice, 1500);
});

test('пример: оператор на полной ставке — 150 Отток + 50 Фокус', () => {
    const r = calculatePotokSalary({
        hoursWorked: 176,
        hoursNorm: 176,
        churnSales: 150,
        focusSales: 50,
        planPerFte: PLAN_PER_FTE,
        normHoursFte: NORM_FTE,
    });

    assert.equal(r.totalSales, 200);
    assert.equal(r.planTarget, 150);                              // 150 ÷ 176 × 176
    assert.equal(Number(r.planPercent.toFixed(6)), 1.333333);     // 200 ÷ 150
    assert.equal(r.oklad, 150000);
    assert.equal(r.churnPrice, 1250);                             // 120–149,9%
    assert.equal(r.focusPrice, 2300);                             // 120–139,9%
    assert.equal(r.bonusChurn, 187500);                           // 150 × 1 250
    assert.equal(r.bonusFocus, 115000);                           // 50 × 2 300
    assert.equal(r.finalSalary, 452500);
});

test('пример: новичок — план ×0,8, «Фокус» переходит на ступень 140%', () => {
    const r = calculatePotokSalary({
        hoursWorked: 176,
        hoursNorm: 176,
        churnSales: 120,
        focusSales: 50,
        planPerFte: PLAN_PER_FTE,
        normHoursFte: NORM_FTE,
        newbie: true,
    });

    assert.equal(r.planTarget, 120);                              // 150 ÷ 176 × 176 × 0,8
    assert.equal(Number(r.planPercent.toFixed(6)), 1.416667);     // 170 ÷ 120
    assert.equal(r.churnPrice, 1250);                             // всё ещё 120–149,9%
    assert.equal(r.focusPrice, 2500);                             // уже 140–159,9%
    assert.equal(r.bonusChurn, 150000);
    assert.equal(r.bonusFocus, 125000);
    assert.equal(r.finalSalary, 425000);
});

test('пример: ставка 0,75 (6 ч в день) — оклад 112 500 ₸ и план от своих часов', () => {
    const r = calculatePotokSalary({
        hoursWorked: 132,
        hoursNorm: 132,
        churnSales: 80,
        focusSales: 30,
        planPerFte: PLAN_PER_FTE,
        normHoursFte: NORM_FTE,
    });

    assert.equal(r.oklad, 112500);
    assert.equal(r.planTarget, 112.5);                            // 150 ÷ 176 × 132
    assert.equal(r.churnPrice, 900);                              // 110 ÷ 112,5 = 97,8%
    assert.equal(r.focusPrice, 1900);
    assert.equal(r.finalSalary, 112500 + 80 * 900 + 30 * 1900);   // 241 500
});

test('процент плана считается по сумме обоих потоков, а не по каждому отдельно', () => {
    // 100 Отток + 100 Фокус при плане 150 = 133%, хотя каждый поток по отдельности
    // дал бы 67% и цену сделки нижней ступени.
    const r = calculatePotokSalary({
        hoursWorked: 176, hoursNorm: 176,
        churnSales: 100, focusSales: 100,
        planPerFte: PLAN_PER_FTE, normHoursFte: NORM_FTE,
    });
    assert.equal(r.totalSales, 200);
    assert.equal(Number(r.planPercent.toFixed(6)), 1.333333);
    assert.equal(r.churnPrice, 1250);
    assert.equal(r.focusPrice, 2300);
    assert.notEqual(r.churnPrice, potokChurnDealPrice(100 / 150));
});

test('штрафы и удержание 50% вычитаются из итога', () => {
    const common = {
        hoursWorked: 176, hoursNorm: 176, churnSales: 150, focusSales: 50,
        planPerFte: PLAN_PER_FTE, normHoursFte: NORM_FTE,
    };
    const clean = calculatePotokSalary(common);
    const withDeductions = calculatePotokSalary({ ...common, fines: 3000, withholding: 20000 });

    assert.equal(withDeductions.finalSalary, clean.finalSalary - 3000 - 20000);
    assert.equal(withDeductions.fines, 3000);
    assert.equal(withDeductions.withholding, 20000);
});

test('план растёт от фактических часов и падает у новичка', () => {
    const half = calculatePotokMonthlyPlan({ planPerFte: PLAN_PER_FTE, normHoursFte: 168, hoursWorked: 84 });
    assert.equal(half.plan, 75);

    const newbie = calculatePotokMonthlyPlan({ planPerFte: PLAN_PER_FTE, normHoursFte: 168, hoursWorked: 168, newbie: true });
    assert.equal(newbie.plan, 120);
    assert.equal(newbie.newbieCoef, 0.8);
    assert.equal(POTOK_PLAN_PER_FTE, 150);
});

test('без плана бонус считается по нижним ступеням, без деления на ноль', () => {
    const r = calculatePotokSalary({
        hoursWorked: 176, hoursNorm: 176, churnSales: 10, focusSales: 10, planPerFte: 0, normHoursFte: NORM_FTE,
    });
    assert.equal(r.planTarget, 0);
    assert.equal(r.planPercent, 0);
    assert.equal(r.churnPrice, 400);
    assert.equal(r.focusPrice, 1000);
    assert.equal(r.finalSalary, 150000 + 10 * 400 + 10 * 1000);
});

test('качество звонков на выплату «Потока» не влияет', () => {
    const r = calculatePotokSalary({
        hoursWorked: 176, hoursNorm: 176, churnSales: 150, focusSales: 50,
        planPerFte: PLAN_PER_FTE, normHoursFte: NORM_FTE, quality: 10,
    });
    assert.equal(r.finalSalary, 452500);
    assert.equal(r.qualityWithheld, undefined);
});
