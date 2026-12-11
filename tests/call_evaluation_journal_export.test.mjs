import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

/*
 * «Скачать журнал» во вкладке «Журнал» (IC-375): оценки месяца строками —
 * номер водителя, балл, оператор, супервайзер, дата и время обращения.
 *
 * Сервер — та же выгрузка «Аналитики» (bot_schedule2.handle_monthly_report,
 * вид journal): она пускает админа, главу отдела и супервайзера. Кнопка
 * обязана видеть тот же круг: шире — нажатие кончится 403, уже — у
 * руководителя не будет выгрузки. Содержимое файла проверяет
 * tests/test_call_evaluation_journal_export_postgres.py на настоящем Postgres.
 *
 * Флаги прав живут в теле компонента App — исполняем НАСТОЯЩИЙ блок их
 * объявлений из исходника, как tests/call_evaluation_calibration_access.test.mjs.
 */

const source = readFileSync(new URL('../src/call_evaluation/main.jsx', import.meta.url), 'utf8');
const server = readFileSync(new URL('../bot_schedule2.py', import.meta.url), 'utf8');
const start = source.indexOf('    const userId = user?.id;');
const end = source.indexOf('    const [calls, setCalls] = useState([]);', start);
assert.ok(start > 0 && end > start, 'блок флагов прав App не найден');

const flagsFor = new Function(
    'user',
    `${source.slice(start, end)}
    return { canExportJournal, canUseAnalytics };`,
);

test('кнопку видят админ, глава отдела и супервайзер — как пускает сервер', () => {
    const allowed = {
        'супер-админ': { id: 448, role: 'super_admin' },
        'админ без отдела': { id: 169, role: 'admin' },
        'глава СЗоВ (admin)': { id: 1, role: 'admin', headed_department_id: 1 },
        'глава с ролью оператора': { id: 700, role: 'operator', headed_department_id: 2008 },
        'СВ': { id: 55, role: 'sv' },
        'СВ по старому имени роли': { id: 56, role: 'Supervisor' },
    };
    for (const [who, user] of Object.entries(allowed)) {
        assert.equal(flagsFor(user).canExportJournal, true, who);
    }
});

test('у наблюдателя «Маркетинга» и сотрудников кнопки нет', () => {
    const refused = {
        // «Аналитику» наблюдатель видит, но выгрузку сервер ему не отдаёт (403).
        'наблюдатель «Маркетинга»': { id: 474, role: 'marketing_manager' },
        'оператор': { id: 126, role: 'operator' },
        'тренер': { id: 206, role: 'trainer' },
        'без входа': null,
    };
    for (const [who, user] of Object.entries(refused)) {
        assert.equal(flagsFor(user).canExportJournal, false, who);
    }
    assert.equal(flagsFor(refused['наблюдатель «Маркетинга»']).canUseAnalytics, true);
});

test('кнопка просит у сервера вид journal, и сервер его знает', () => {
    assert.match(source, /new URLSearchParams\(\{ month, format: 'journal' \}\)/);
    assert.match(source, /\/api\/admin\/monthly_report\?/);
    const handler = server.slice(server.indexOf('def handle_monthly_report():'));
    assert.match(handler, /if report_format not in \{'standard', 'dates', 'group', 'journal'\}:/);
    assert.match(handler, /if report_format == 'journal':/);
});
