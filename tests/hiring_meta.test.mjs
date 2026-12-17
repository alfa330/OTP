// «Воронка найма» (#404): форматирование и подписи раздела — hiringMeta.js.
// Время с сервера — наивное время Алматы: разбирается по цифрам строки, без поясов браузера.
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    GROUP_CAPACITY_MAX, ICORE_PHONE_FRAME_ID, SOURCE_COLORS, SOURCE_COLOR_CODES, STAGES, STAGE_LABELS, FUNNEL_STAGES,
    SUBSTAGE_LABELS, TOUCH_RESULT_LABELS, addDays, boardQuery, buildICorePhoneUrl, daysSince, groupCards, groupKey,
    groupNameAfterStart, groupNameFor, groupRequestBody, groupSeats, groupWhen, hiringTabs, joinDateTime, longTime, markGroupFull,
    matchesQuery, monthLabel, openICorePhoneCall, percent, plural, prettyPhone, reasonKindFor, shiftMonth, shortTime, sourceChoices,
    sourceRequestBody, sourceTone, splitDateTime, stepCapacity, toggleInList, withExpanded, ARCHIVE_STAGE, columnCollapsed,
    DATED_STAGES, dayKey, dayLabel, isPastDay, openDaysFrom, visitTime, withExpandedDay,
    SYSTEM_TOUCH_LABELS, canReschedule, rescheduleBody, rescheduleGroupReady, rescheduleProblem, trainingDay,
    groupDirection, groupPickSections, groupTimeInName, otherDirection,
    CONTACT_STATUSES, FLOW_VERSION, attestationStepReady, cardFlow, contactStatuses, flowHeadline, flowReady, hoursText, meetingLine, rescheduleKind,
    rescheduleLabel, CONTACT_SUBSTAGES, HELD_SUBSTAGES, thinkingAfterInterview,
    TRAINEE_AGE_MAX, TRAINEE_AGE_MIN, ageOn, ageText, birthDateIso, birthDateOptional, birthDateProblem, maskBirthDate, traineeName,
    traineeProblem,
    traineeStepReady,
    attendanceLine, attendanceSummary, cellMarkable, journalDayCounts, journalDayHead, journalDayLine, journalDefaultDay, journalReady,
    journalRowNote, markLabel, markOf, withMark, JOURNAL_PHONE_MIN_DIGITS, journalPhonesReady, journalRowMatches, journalSearch,
    TRANSFER_STAGES, canTransferRow, journalTransferReady, TRAINEE_STAGES, canRenameRow, traineeRenameReady, JOURNAL_SEARCH_MIN_CHARS, journalElsewhereLine, journalSearchElsewhere,
    ACCOUNT_STATE_LABELS, accountLine, credentialsText,
    canChangeVacancyRow, journalVacancyNote, traineeVacancyReady, vacancyChoices,
    cardsCount, hhClearedText, hhIcoreOptions, hhIcoreValue, hhSettingsBody, hhVacancyMeta, hhVacancyState, hhWithChange,
    hhHiddenNote, hhBaseBridgeNotice,
    hhMoney, hhPeriod, hhResumeSummary, hhSpan,
    HH_KEYWORDS_MAX, hhAddKeywords, hhBaseExperience, hhBaseLine, hhBaseNeedsHh, hhBaseSearchLine, hhBaseState, hhBaseTone,
    hhSearchBody, HH_RESUME_PARAM, hhResumeFromSearch, hhResumeLink, hhBaseName, hhBaseSubline, hhBaseFunnelState,
    boardCardDay, hhBaseCanReject, hhUpdatedLabel, hhBaseTags, hhBaseLastJob,
    PERIOD_BASE_OPTIONS, PERIOD_BY_HINT, PERIOD_BY_RECEIVED, PERIOD_BY_TAKEN, periodBasisFrom,
    HH_AUTO_RESPONSE_HINTS, HH_AUTO_RESPONSE_LABELS, HH_AUTO_RESPONSE_OPTIONS, HH_AUTO_RESPONSES_HINT, hhAutoResponseLabel,
    hhRatingIssue, hhRatingBody, hhRatingReasons, hhRatingLine, hhPercent, hhRelevanceTone, hhStatsChartRows, hhLearnWait,
    hhRatingNeedsWords, hhRatingChoices, hhVacancyFeedback, hhReasonGroups,
    hhAgeRange, hhSalaryRange, hhFilterChips, hhWithoutFilter, hhFilterDraft, hhFiltersBody, hhScreenLine, hhFloorLine,
    hhFiltersSavedText,
    poolReturnHint, poolReturnWhy, formAnswerRows, formUnfitLabel, formUnfitReasons,
    ATTESTATION_LABELS, ACCOUNT_DELETE_HOLD, attestationCounts, attestationLabel, attestationLine, attestationOf, canDeleteAccountRow,
    holdLeft, journalAttestationReady, withAttestation,
    ANKETA_QR_LANGS, ANKETA_QR_SOURCE, botLink, notifySourceChoices,
} from '../src/components/hiring/hiringMeta.js';

// Справочник причин так, как его отдаёт сервер (feedback обзора «Базы hh», задача IC-5).
const FEEDBACK = {
    reasons: [{ code: 'other_field', label: 'Опыт не по профилю' }, { code: 'salary', label: 'Ожидания по зарплате выше' },
        { code: 'other', label: 'Другое' }],
    other: 'other', comment_min: 5, comment_max: 500, selected_min: 70, target: 95,
};

test('hh base rating (IC-5): «Не подходит» only with a reason, «Другое» only in words; the body for the server', () => {
    assert.equal(hhRatingIssue({}, FEEDBACK), 'Выберите причину или напишите её своими словами');
    assert.equal(hhRatingIssue({ comment: 'нет' }, FEEDBACK), 'Выберите причину или напишите её своими словами');
    assert.equal(hhRatingIssue({ reasons: ['salary'] }, FEEDBACK), '');
    assert.equal(hhRatingIssue({ comment: 'Ищет только ночные смены' }, FEEDBACK), '');
    assert.equal(hhRatingIssue({ reasons: ['other'], comment: ' ну ' }, FEEDBACK), 'Напишите причину своими словами');
    assert.equal(hhRatingIssue({ reasons: ['other'], comment: 'Нет ноутбука' }, FEEDBACK), '');
    assert.deepEqual(hhRatingBody('unfit', ['salary', 'salary', 'other_field'], '  склад  '),
        { rating: 'unfit', reasons: ['salary', 'other_field'], comment: 'склад' });
    assert.deepEqual(hhRatingBody('fit', ['salary'], ''), { rating: 'fit', reasons: [], comment: null });
    assert.deepEqual(hhRatingBody(null), { rating: null, reasons: [], comment: null });
});

test('hh base rating reasons from settings (02.12): «only in own words» flag, hidden reasons stay on old ratings', () => {
    const feedback = {
        ...FEEDBACK,
        reasons: [{ code: 'r40', label: 'Нет продаж по телефону', requires_comment: true, active: true },
            { code: 'salary', label: 'Хочет больше 300 000 ₸', requires_comment: false, active: false },
            { code: 'other', label: 'Другое', requires_comment: true, active: true }],
    };
    assert.equal(hhRatingNeedsWords(['r40'], feedback), true);
    assert.equal(hhRatingNeedsWords(['salary'], feedback), false);
    assert.equal(hhRatingIssue({ reasons: ['r40'], comment: '' }, feedback), 'Напишите причину своими словами');
    assert.equal(hhRatingIssue({ reasons: ['salary'] }, feedback), '');
    // Старый сервер: без requires_comment — по коду «Другое».
    assert.equal(hhRatingNeedsWords(['other'], { other: 'other', reasons: [{ code: 'other', label: 'Другое' }] }), true);
    assert.deepEqual(hhRatingChoices(feedback, []).map((reason) => reason.code), ['r40', 'other']);
    assert.deepEqual(hhRatingChoices(feedback, ['salary']).map((reason) => reason.code), ['r40', 'salary', 'other']);
    assert.equal(hhRatingReasons({ rating_reasons: ['salary'] }, feedback), 'Хочет больше 300 000 ₸');
});

test('hh base reasons: each vacancy has its own list, hidden common ones are not offered', () => {
    // Владелец 03.12.2026: «каждой вакансии свои»; скрытая у вакансии общая и убранная своя не предлагаются, но уже
    // стоящую у оценки можно снять.
    const vacancy = { reasons: [
        { code: 'v1', label: 'Старше 26 лет', own: true, active: true, personal: true },
        { code: 'v2', label: 'Был лишний', own: true, active: false },
        { code: 'salary', label: 'Ожидания по зарплате выше', own: false, active: true, hidden: true },
        { code: 'r9', label: 'Выключена в настройках', own: false, active: false },
        { code: 'other', label: 'Другое', own: false, active: true, requires_comment: true },
    ] };
    const base = { other: 'other', comment_min: 5, reasons: [{ code: 'other', label: 'Другое', active: true }] };
    const feedback = hhVacancyFeedback(base, vacancy);
    assert.equal(feedback.comment_min, 5);
    assert.deepEqual(hhRatingChoices(feedback, []).map((reason) => reason.code), ['v1', 'other']);
    assert.deepEqual(hhRatingChoices(feedback, ['salary', 'v2']).map((reason) => reason.code), ['v1', 'v2', 'salary', 'other']);
    assert.equal(hhRatingReasons({ rating_reasons: ['salary', 'v1'] }, feedback), 'Старше 26 лет, Ожидания по зарплате выше');
    // Сервер прежний (у вакансии нет reasons) или вакансия без поиска — общий список.
    assert.equal(hhVacancyFeedback(base, {}), base);
    assert.equal(hhVacancyFeedback(null, vacancy), null);
    const groups = hhReasonGroups(vacancy.reasons);
    assert.deepEqual(groups.own.map((reason) => reason.code), ['v1']);
    assert.deepEqual(groups.common.map((reason) => [reason.code, Boolean(reason.hidden)]),
        [['salary', true], ['other', false]]);
});

test('hh base rating (IC-5): reasons and the rating line in words', () => {
    const rejected = { rating: 'unfit', rating_reasons: ['other_field', 'bogus', 'salary'], rating_by_name: 'Айсулу' };
    assert.equal(hhRatingReasons(rejected, FEEDBACK), 'Опыт не по профилю, Ожидания по зарплате выше');
    // Порядок — справочника, а не нажатий: «Другое» последним.
    assert.equal(hhRatingReasons({ rating_reasons: ['other', 'other_field'] }, FEEDBACK), 'Опыт не по профилю, Другое');
    assert.equal(hhRatingLine(rejected, FEEDBACK), 'Не подходит: Опыт не по профилю, Ожидания по зарплате выше — Айсулу');
    assert.equal(hhRatingLine({ rating: 'unfit', rating_reasons: [], rating_source: 'legacy' }, FEEDBACK),
        'Не подходит, причина не указана');
    assert.equal(hhRatingLine({ rating: 'unfit', rating_reasons: [], rating_source: 'reject', rating_comment: 'склад' }, FEEDBACK),
        'Не подходит');
    assert.equal(hhRatingLine({ rating: 'fit', rating_source: 'take', rating_by_name: 'Айсулу' }, FEEDBACK), 'Подходит — взят в работу');
    assert.equal(hhRatingLine({ rating: 'fit', rating_source: 'like', rating_by_name: 'Дәмелі' }, FEEDBACK), 'Подходит — Дәмелі');
    assert.equal(hhRatingLine({ rating: null }, FEEDBACK), '');
    assert.equal(hhRatingReasons({ rating_reasons: ['salary'] }, null), '');
});

test('hh base stats (IC-5): percent, colour by the 95% target, chart rows by day and week, waiting for ratings', () => {
    assert.equal(hhPercent(49.1), '49,1%');
    assert.equal(hhPercent(95), '95%');
    assert.equal(hhPercent(null), '—');
    assert.equal(hhRelevanceTone(95, 95), 'green');
    assert.equal(hhRelevanceTone(94.9, 95), 'amber');
    assert.equal(hhRelevanceTone(null, 95), undefined);
    const rows = hhStatsChartRows([
        { day: '2026-11-26', relevance: 75, rated: 8, fit: 6, unfit: 2, selected: 10 },
        { day: '2026-12-01', relevance: null, rated: 0, fit: 0, selected: 3 },
    ]);
    assert.deepEqual(rows.map((row) => [row.label, row.relevance, row.rated, row.unfit]), [['26 ноя', 75, 8, 2], ['1 дек', null, 0, 0]]);
    assert.equal(hhStatsChartRows([{ day: '2026-09-28', relevance: 50, rated: 8, fit: 4 }], 'week')[0].label, 'с 28 сен');
    assert.deepEqual(hhStatsChartRows(null), []);
    assert.equal(hhLearnWait({ lessons: [], rated_total: 4, learn_min: 15 }),
        'Бот начнёт уточнять отбор, когда наберётся 15 отметок (сейчас 4)');
    assert.equal(hhLearnWait({ lessons: [], rated_total: 15, learn_min: 15 }), '');
    assert.equal(hhLearnWait({ lessons: [{ kind: 'fit', text: 'x' }], rated_total: 1, learn_min: 15 }), '');
});

test('hh base card like HeadHunter: «Обновлено …», tags and the last job', () => {
    assert.equal(hhUpdatedLabel('2026-11-26T09:00:00', '2026-11-26'), 'Обновлено сегодня');
    assert.equal(hhUpdatedLabel('2026-11-25T23:59:00', '2026-11-26'), 'Обновлено вчера');
    assert.equal(hhUpdatedLabel('2026-11-03T10:00:00', '2026-11-26'), 'Обновлено 3 ноября');
    assert.equal(hhUpdatedLabel('2025-12-30T10:00:00', '2026-01-02'), 'Обновлено 30 декабря 2025');
    assert.equal(hhUpdatedLabel(null, '2026-11-26'), '');
    assert.deepEqual(hhBaseTags({ online: true, job_status: 'active_search', job_status_label: 'Активно ищет работу', access: 'free',
        topic: { label: 'откликался' } }), [
        { text: 'Онлайн', tone: 'green' }, { text: 'Активно ищет работу', tone: 'green' },
        { text: 'Контакты без списания', tone: 'green' }, { text: 'Откликался', tone: 'slate' }]);
    assert.deepEqual(hhBaseTags({ job_status: 'not_looking_for_job', job_status_label: 'Не ищет работу', access: 'closed' }),
        [{ text: 'Не ищет работу', tone: 'slate' }]);
    assert.deepEqual(hhBaseTags({ access: 'opened' }), [{ text: 'Контакты открыты', tone: 'green' }]);
    assert.deepEqual(hhBaseTags(null), []);
    assert.deepEqual(hhBaseLastJob({ experience: [{ company: 'Sulpak', position: 'Продавец-консультант', start: '2023-09-01', end: '2026-10-01' }] }),
        { company: 'Sulpak', line: 'Продавец-консультант • сен 2023 — окт 2026' });
    assert.deepEqual(hhBaseLastJob({ experience: [{ company: 'Цон', position: '', start: '2025-05-01', end: null }] }),
        { company: 'Цон', line: 'май 2025 — сейчас' });
    assert.equal(hhBaseLastJob({ experience: [] }), null);
});

test('hh base «Не подходит»: new for anyone, taking for the one taking and the lead, never taken or rejected', () => {
    assert.equal(hhBaseCanReject({ status: 'new' }, 10), true);
    assert.equal(hhBaseCanReject({ status: 'new', known: { is_closed: false } }, 10), true);
    assert.equal(hhBaseCanReject({ status: 'taking', status_by: 10 }, 10), true);
    assert.equal(hhBaseCanReject({ status: 'taking', status_by: '10' }, 10), true);
    assert.equal(hhBaseCanReject({ status: 'taking', status_by: 11 }, 10), false);
    assert.equal(hhBaseCanReject({ status: 'taking', status_by: 11 }, 10, true), true);    // руководитель
    assert.equal(hhBaseCanReject({ status: 'taken', status_by: 10 }, 10, true), false);
    assert.equal(hhBaseCanReject({ status: 'rejected' }, 10, true), false);
    assert.equal(hhBaseCanReject(null, 10), false);
});

test('board card date: received for the pool, the day of taking for cards in work', () => {
    const card = { received_at: '2026-11-20T09:15:00', taken_at: '2026-11-26T11:46:00' };
    assert.equal(boardCardDay({ ...card, stage: 'responses' }), '20.11 09:15');
    assert.equal(boardCardDay({ ...card, stage: 'contacts' }), '20.11 09:15');
    assert.equal(boardCardDay({ ...card, stage: 'in_work' }), '26.11 11:46');
    assert.equal(boardCardDay({ ...card, stage: 'refused' }), '26.11 11:46');
    assert.equal(boardCardDay({ received_at: '2026-11-20T09:15:00', stage: 'in_work' }), '20.11 09:15');   // взятия не было
    assert.equal(boardCardDay(null), '');
    // Переключатель у дат «По отклику» (владелец 07.12.2026): период режет по дню отклика — и на карточке взятого он же.
    assert.equal(boardCardDay({ ...card, stage: 'in_work' }, PERIOD_BY_RECEIVED), '20.11 09:15');
    assert.equal(boardCardDay({ ...card, stage: 'refused' }, PERIOD_BY_RECEIVED), '20.11 09:15');
    assert.equal(boardCardDay({ ...card, stage: 'responses' }, PERIOD_BY_RECEIVED), '20.11 09:15');
    assert.equal(boardCardDay({ ...card, stage: 'in_work' }, PERIOD_BY_TAKEN), '26.11 11:46');
    assert.equal(boardCardDay({ ...card, stage: 'in_work' }, 'мусор'), '26.11 11:46');
});

test('hh auto response: label and hint for both hh tags, nothing for other codes', () => {
    // Владелец 07.12.2026: «интеграция передавала признак Автоотклик» — коды те же, что hh.AUTO_RESPONSES на сервере.
    assert.deepEqual(HH_AUTO_RESPONSE_LABELS, { AUTO_RESPONSE: 'Автоотклик', AUTO_RESPONSE_HH_PRO: 'Автоотклик hh PRO' });
    assert.deepEqual(Object.keys(HH_AUTO_RESPONSE_HINTS).sort(), Object.keys(HH_AUTO_RESPONSE_LABELS).sort());
    assert.equal(hhAutoResponseLabel('AUTO_RESPONSE'), 'Автоотклик');
    assert.equal(hhAutoResponseLabel('AUTO_RESPONSE_HH_PRO'), 'Автоотклик hh PRO');
    for (const junk of [null, undefined, '', 'AWAITING_REPLY', 'toString', '__proto__', 'constructor']) {
        assert.equal(hhAutoResponseLabel(junk), '', String(junk));
    }
});

test('period basis switch: remembered value, request only with dates and only for «по отклику»', () => {
    // Владелец 07.12.2026 выбрал «Переключатель у дат»: по взятию (как с 26.11) или по отклику.
    assert.deepEqual(PERIOD_BASE_OPTIONS.map((option) => option.value), [PERIOD_BY_TAKEN, PERIOD_BY_RECEIVED]);
    assert.equal(periodBasisFrom('received'), PERIOD_BY_RECEIVED);
    for (const junk of [null, undefined, '', 'taken', 'RECEIVED', 1, {}]) assert.equal(periodBasisFrom(junk), PERIOD_BY_TAKEN);
    const dates = { from: '2026-12-05', to: '2026-12-06' };
    assert.deepEqual(boardQuery({ period: dates, periodBy: PERIOD_BY_RECEIVED }), { ...dates, period_by: 'received' });
    // «По взятию» сервер делает и без параметра — его не шлём; без дат основа ничего не значит — тоже не шлём.
    assert.deepEqual(boardQuery({ period: dates, periodBy: PERIOD_BY_TAKEN }), dates);
    assert.deepEqual(boardQuery({ periodBy: PERIOD_BY_RECEIVED }), {});
    assert.deepEqual(boardQuery({ period: { from: '', to: '2026-12-06' }, periodBy: PERIOD_BY_RECEIVED }),
        { to: '2026-12-06', period_by: 'received' });
    // Подсказка под «i» называет оба варианта переключателя словами самих сегментов.
    for (const option of PERIOD_BASE_OPTIONS) assert.ok(PERIOD_BY_HINT.includes(`«${option.label}»`), option.label);
});

test('hh.kz resume in the card: money, spans, periods and a one-line summary', () => {
    // Владелец 23.11.2026: «все резюме и письмо человека который обратился отобразились сразу в карточке».
    assert.equal(hhMoney({ amount: 250000, currency: 'KZT', sign: '₸' }), '250 000 ₸');
    assert.equal(hhMoney({ amount: 900, currency: 'USD' }), '900 USD');
    assert.equal(hhMoney(null), '');
    assert.equal(hhSpan({ years: 5, months: 3 }), '5 лет 3 мес.');
    assert.equal(hhSpan({ years: 1, months: 0 }), '1 год');
    assert.equal(hhSpan({ years: 0, months: 8 }), '8 мес.');
    assert.equal(hhSpan(null), '');
    assert.equal(hhPeriod('2020-01-01', null), 'янв 2020 — сейчас');
    assert.equal(hhPeriod('2018-03-01', '2019-12-01'), 'мар 2018 — дек 2019');
    assert.equal(hhPeriod(null, '2019-12-01'), '');
    assert.equal(hhResumeSummary({ title: 'Оператор call-центра', salary: { amount: 250000, sign: '₸' },
        experience_total: { years: 5, months: 3 } }), 'Оператор call-центра · 250 000 ₸ · опыт 5 лет 3 мес.');
    assert.equal(hhResumeSummary({ title: 'Стажёр', experience: [] }), 'Стажёр · без опыта');
    assert.equal(hhResumeSummary(null), '');
});

test('call goes to iCore Phone through a hidden frame, number as digits only', () => {
    // Формат — docs/CLICK-TO-CALL.md телефона: icore-phone:call?number=%2B<2–15 цифр> (плюс обязателен — линия Binotel), без префикса.
    assert.equal(buildICorePhoneUrl('+7 (705) 123-45-67'), 'icore-phone:call?number=%2B77051234567');
    assert.equal(buildICorePhoneUrl('x'), null);
    assert.equal(buildICorePhoneUrl('1234567890123456'), null);
    const frames = [];
    const doc = {
        body: { appendChild: (node) => frames.push(node) },
        getElementById: (id) => frames.find((node) => node.id === id) || null,
        createElement: () => ({ style: {}, setAttribute() {} }),
    };
    assert.equal(openICorePhoneCall('+77051234567', doc), 'icore-phone:call?number=%2B77051234567');
    assert.equal(frames.length, 1);
    assert.equal(frames[0].id, ICORE_PHONE_FRAME_ID);
    assert.equal(frames[0].src, 'icore-phone:call?number=%2B77051234567');
    assert.equal(frames[0].style.display, 'none');
    openICorePhoneCall('+77051234568', doc);
    assert.equal(frames.length, 1);                      // кадр один на страницу
    assert.equal(frames[0].src, 'icore-phone:call?number=%2B77051234568');
    assert.throws(() => openICorePhoneCall('нет номера', doc), /не разобран/);
});

test('ten stages in the order of the spec and the «no response» archive last', () => {
    // Одиннадцать этапов ТЗ с архивом и «Собеседование онлайн» рядом с офисом (схема владельца 04.12.2026).
    assert.equal(STAGES.length, 12);
    assert.deepEqual(STAGES.slice(0, 6), ['contacts', 'responses', 'in_work', 'invited_office', 'online_interview', 'invited_training']);
    assert.equal(STAGE_LABELS.online_interview, 'Собеседование онлайн');
    assert.equal(SUBSTAGE_LABELS.done, 'Проведено');
    assert.equal(STAGE_LABELS.hired, 'Отработал 7 дней');
    assert.equal(STAGES.at(-1), 'no_response');
    assert.equal(STAGE_LABELS.no_response, 'Не отвечает звонок/чат');
    // «Отработал 10 дней» (SZOV-10) — категория тренера: строка воронки и подпись есть, этапа — нет.
    assert.deepEqual(FUNNEL_STAGES, ['in_work', 'dialed', 'invited_office', 'online_interview', 'invited_training', 'on_training',
        'on_line', 'hired', 'hired_10']);
    assert.equal(STAGE_LABELS.hired_10, 'Отработал 10 дней');
    assert.ok(!STAGES.includes('hired_10'));
});

test('times keep Almaty digits as they are', () => {
    assert.equal(shortTime('2026-10-30T14:05:00'), '30.10 14:05');
    assert.equal(shortTime('2026-10-30'), '30.10');
    assert.equal(shortTime(null), '');
    assert.equal(longTime('2026-10-30T14:05:00'), '30 октября, 14:05');
    assert.equal(longTime('2026-10-30'), '30 октября');
    assert.deepEqual(splitDateTime('2026-10-30T14:05:00'), { date: '2026-10-30', time: '14:05' });
    assert.equal(joinDateTime('2026-10-30', '09:30'), '2026-10-30T09:30');
    assert.equal(joinDateTime('', '09:30'), '');
});

test('month helpers', () => {
    assert.equal(monthLabel('2026-10'), 'Октябрь 2026');
    assert.equal(shiftMonth('2026-01', -1), '2025-12');
    assert.equal(shiftMonth('2026-12', 1), '2027-01');
    assert.equal(addDays('2026-10-30', 3), '2026-11-02');
    assert.equal(daysSince('2026-10-01', '2026-10-15'), 14);
    assert.equal(daysSince('2026-10-20T10:00:00', '2026-10-15'), -5);
});

test('phones, percents, plurals', () => {
    assert.equal(prettyPhone('+77051234567'), '+7 705 123 45 67');
    assert.equal(prettyPhone('x'), 'x');
    assert.equal(percent(33.3), '33,3 %');
    assert.equal(percent(null), '—');
    assert.equal(plural(1, 'смена', 'смены', 'смен'), 'смена');
    assert.equal(plural(3, 'смена', 'смены', 'смен'), 'смены');
    assert.equal(plural(11, 'смена', 'смены', 'смен'), 'смен');
    assert.equal(plural(25, 'смена', 'смены', 'смен'), 'смен');
});

test('reason kind follows initiator', () => {
    assert.equal(reasonKindFor('refused', 'ours'), 'refusal_ours');
    assert.equal(reasonKindFor('dropped', 'we'), 'drop_we');
    assert.equal(reasonKindFor('refused', 'self'), null);
});

test('client-side search matches name, phone and candidate number', () => {
    const card = { full_name: 'Иванов Иван', phone: '+77051234567', city: 'Алматы', candidate_no: 17 };
    assert.ok(matchesQuery(card, 'иван'));
    assert.ok(matchesQuery(card, '123 45'));
    assert.ok(matchesQuery(card, '17'));
    assert.ok(matchesQuery(card, ''));
    assert.ok(!matchesQuery(card, 'Астана'));
    assert.ok(!matchesQuery(card, '99'));
});

test('source colors: palette from the owner (blue, red, pink) with whole Tailwind classes', () => {
    // Владелец 20.11.2026: каналы слиты с источниками, цвет выбирается в источниках; стартовые — Таргет синий, hh красный,
    // Каспи розовый (его слова 09.11.2026). Источник без цвета — серый.
    assert.deepEqual(SOURCE_COLOR_CODES, ['red', 'orange', 'yellow', 'green', 'teal', 'blue', 'violet', 'pink', 'gray']);
    assert.equal(SOURCE_COLORS.blue.dot, 'bg-blue-500');
    assert.equal(SOURCE_COLORS.red.dot, 'bg-red-500');
    assert.equal(SOURCE_COLORS.pink.dot, 'bg-pink-500');
    for (const code of SOURCE_COLOR_CODES) {
        assert.ok(SOURCE_COLORS[code].label && /^bg-\S+ text-\S+ ring-1 ring-\S+$/.test(SOURCE_COLORS[code].pill), code);
    }
    assert.equal(sourceTone('unknown'), SOURCE_COLORS.gray);       // цвет из будущего — серый, не падение
    assert.equal(sourceTone(null), SOURCE_COLORS.gray);            // источник без цвета
});

test('card source choices: same kind, switched on, directory order', () => {
    const sources = [
        { id: 1, kind: 'responses', name: 'HeadHunter', is_active: true },
        { id: 4, kind: 'responses', name: 'Таргет', is_active: true },
        { id: 9, kind: 'responses', name: 'Старый', is_active: false },
        { id: 7, kind: 'contacts', name: 'База бывших водителей', is_active: true },
        { id: 10, kind: 'responses', name: 'WhatsApp' },                      // рекрутеру is_active не приходит — включён
    ];
    assert.deepEqual(sourceChoices({ kind: 'response' }, sources).map((s) => s.id), [1, 4, 10]);
    assert.deepEqual(sourceChoices({ kind: 'contact' }, sources).map((s) => s.id), [7]);
    assert.deepEqual(sourceChoices({}, sources).map((s) => s.id), [1, 4, 10]);
    assert.deepEqual(sourceChoices({ kind: 'response' }, null), []);
});

test('board query: one period for all columns, empty filters are not sent', () => {
    // Владелец 24.11.2026: «сделать пикер периода общим на все столбцы» — общие from / to (по дате отклика), а не
    // прежние responses_from / responses_to, которые резали только «Отклики».
    assert.deepEqual(boardQuery(), {});
    assert.deepEqual(boardQuery({ mine: true, query: '  Асель ', filters: { vacancy_id: '3', city: '', source_id: '4', recruiter_id: '' } }),
        { mine: '1', q: 'Асель', vacancy_id: '3', source_id: '4' });
    const withPeriod = boardQuery({ period: { from: '2026-11-12', to: '2026-11-18' } });
    assert.deepEqual(withPeriod, { from: '2026-11-12', to: '2026-11-18' });
    assert.ok(!('responses_from' in withPeriod) && !('responses_to' in withPeriod));
    assert.deepEqual(boardQuery({ period: { from: '', to: '2026-11-18' } }), { to: '2026-11-18' });
    // Остальные отборы доски уходят как были: город и рекрутер тоже.
    assert.deepEqual(boardQuery({ filters: { city: 'Алматы', recruiter_id: '10' } }), { city: 'Алматы', recruiter_id: '10' });
    // «Показать ещё» — только числовые id источников; группа без источника не раскрывается.
    assert.deepEqual(boardQuery({ expanded: ['4', 'none', '10', 'x1'] }), { expand: '4,10' });
    assert.deepEqual(boardQuery({ expanded: ['none'] }), {});
});

test('collapsed groups: open goes with every board request, «-» when nothing is open', () => {
    // Решение владельца 20.11.2026: группы «Откликов» свёрнуты, пока их не раскрыли — карточки сервер шлёт только раскрытым.
    assert.deepEqual(boardQuery({ open: [] }), { open: '-' });
    assert.deepEqual(boardQuery({ open: ['4', 'none', 'x', '10'] }), { open: '4,none,10' });
    assert.ok(!('open' in boardQuery({})));                           // без списка — сервер отдаёт карточки всем, как раньше
    const cards = new Map([[1, { id: 1 }], [2, { id: 2 }], [5, { id: 5 }]]);
    assert.deepEqual(groupCards({ card_ids: [2, 1, 9] }, cards), [{ id: 2 }, { id: 1 }]);   // пропавшую (9) — без дыр
    assert.deepEqual(groupCards({}, cards), []);
    assert.deepEqual(withExpanded(['4'], { source_id: 10 }), ['4', '10']);
    assert.deepEqual(withExpanded(['4'], { source_id: 4 }), ['4']);
    assert.deepEqual(withExpanded(['4'], { source_id: null }), ['4']);
});

test('invited columns by day: open and expanded days go with the board request', () => {
    // Владелец 24.11.2026: «Приглашен в офис» и «Приглашен на обучение» — по дням, раскрываются как группы «Откликов».
    // «Собеседование онлайн» (схема владельца 04.12.2026) — третья колонка по дням: по дням своего времени.
    assert.deepEqual(DATED_STAGES, ['invited_office', 'online_interview', 'invited_training']);
    assert.deepEqual(boardQuery({ openDays: { invited_office: ['2026-11-24', 'none', 'x', '24.11.2026'] } }),
        { office_open: '2026-11-24,none', online_open: '-', training_open: '-' });
    assert.deepEqual(boardQuery({ openDays: {} }), { office_open: '-', online_open: '-', training_open: '-' });
    assert.deepEqual(boardQuery({ openDays: { online_interview: ['none', '2026-12-05'] }, expandedDays: { online_interview: ['2026-12-05'] } }),
        { office_open: '-', online_open: 'none,2026-12-05', online_expand: '2026-12-05', training_open: '-' });
    assert.ok(!('office_open' in boardQuery({})));                    // без openDays — сервер отдаёт карточки всем дням
    assert.deepEqual(boardQuery({ expandedDays: { invited_training: ['2026-11-30', 'none'] } }), { training_expand: '2026-11-30' });
    assert.equal(dayKey({ day: '2026-11-24' }), '2026-11-24');
    assert.equal(dayKey({ day: null }), 'none');
    assert.deepEqual(withExpandedDay(['2026-11-24'], { day: '2026-11-25' }), ['2026-11-24', '2026-11-25']);
    assert.deepEqual(withExpandedDay(['2026-11-24'], { day: '2026-11-24' }), ['2026-11-24']);
    assert.deepEqual(withExpandedDay(['2026-11-24'], { day: null }), ['2026-11-24']);   // без даты раскрывать нечем
    assert.deepEqual(withExpandedDay(undefined, { day: '2026-11-25' }), ['2026-11-25']);
    // Из браузера — только свои этапы и разборчивые ключи; прошедшие дни не копятся без конца.
    assert.deepEqual(openDaysFrom({ invited_office: ['2026-11-24', 'none', 5, 'x'], responses: ['4'] }),
        { invited_office: ['2026-11-24', 'none'], online_interview: [], invited_training: [] });
    assert.deepEqual(openDaysFrom(null), { invited_office: [], online_interview: [], invited_training: [] });
    assert.deepEqual(openDaysFrom('[]'), { invited_office: [], online_interview: [], invited_training: [] });
    const many = Array.from({ length: 70 }, (_, index) => addDays('2026-01-01', index));
    assert.equal(openDaysFrom({ invited_office: many }).invited_office.length, 60);
    assert.equal(openDaysFrom({ invited_office: many }).invited_office.at(-1), many.at(-1));
});

test('day headers: today, tomorrow, yesterday, weekday; past days; visit time on the card', () => {
    const today = '2026-11-24';                                       // вторник
    assert.equal(dayLabel('2026-11-24', today), 'Сегодня, 24 ноября');
    assert.equal(dayLabel('2026-11-25', today), 'Завтра, 25 ноября');
    assert.equal(dayLabel('2026-11-23', today), 'Вчера, 23 ноября');
    assert.equal(dayLabel('2026-11-26', today), 'Чт, 26 ноября');
    assert.equal(dayLabel('2026-11-30', today), 'Пн, 30 ноября');
    assert.equal(dayLabel('2026-11-20', today), 'Пт, 20 ноября');
    assert.equal(dayLabel('2027-01-05', today), 'Вт, 5 января 2027');  // другой год — с годом
    assert.equal(dayLabel('2026-12-31', '2027-01-01'), 'Вчера, 31 декабря');
    assert.equal(dayLabel(null, today), 'Без даты');
    assert.equal(dayLabel('2026-11-26', 'мусор'), 'Чт, 26 ноября 2026');
    assert.equal(isPastDay('2026-11-23', today), true);
    assert.equal(isPastDay('2026-11-24', today), false);
    assert.equal(isPastDay('2026-12-01', today), false);
    assert.equal(isPastDay(null, today), false);
    assert.equal(visitTime({ office_visit_at: '2026-11-24T14:00:00' }), '14:00');
    assert.equal(visitTime({ office_visit_at: '2026-11-24' }), '');
    assert.equal(visitTime({}), '');
    // Встреча на карточке внутри дня: визит в офис и собеседование онлайн — со своим словом.
    assert.equal(meetingLine({ stage: 'invited_office', office_visit_at: '2026-11-24T14:00:00' }), 'визит 14:00');
    assert.equal(meetingLine({ stage: 'online_interview', online_at: '2026-11-24T15:30:00' }), 'онлайн 15:30');
    assert.equal(meetingLine({ stage: 'online_interview', online_at: null }), '');
    assert.equal(meetingLine({ stage: 'in_work', office_visit_at: '2026-11-24T14:00:00' }), '');
});

test('reschedule: who may, what the form needs, what goes to the server', () => {
    // Владелец 24.11.2026: перенос даты визита и обучения с причиной («форс-мажор, поменялись планы, учёба, другое с комментом»).
    const office = { stage: 'invited_office', is_closed: false, office_visit_at: '2026-11-25T10:00:00' };
    const training = { stage: 'invited_training', is_closed: false, group_start_date: '2026-11-25', training_date: null };
    assert.equal(canReschedule(office, true), true);
    assert.equal(canReschedule(training, true), true);
    assert.equal(canReschedule(office, false), false);                  // не закреплённый рекрутер и не руководитель
    assert.equal(canReschedule({ ...office, is_closed: true }, true), false);
    assert.equal(canReschedule({ stage: 'in_work' }, true), false);
    assert.equal(canReschedule(null, true), false);
    assert.equal(trainingDay(training), '2026-11-25');
    assert.equal(trainingDay({ ...training, training_date: '2026-11-27' }), '2026-11-27');
    assert.equal(trainingDay({}), '');
    const reasons = [{ code: 'plans', needs_comment: false }, { code: 'other', needs_comment: true }];
    assert.equal(rescheduleProblem({ date: '', reason: 'plans' }, true, reasons), 'Укажите новую дату и время визита');
    assert.equal(rescheduleProblem({ date: '', reason: 'plans' }, false, reasons), 'Укажите новую дату обучения');
    assert.equal(rescheduleProblem({ date: '2026-11-27', time: '14:00', reason: '' }, true, reasons), 'Укажите причину переноса');
    assert.equal(rescheduleProblem({ date: '2026-11-27', time: '14:00', reason: 'other', comment: '  ' }, true, reasons), 'Для «Другое» нужен комментарий');
    assert.equal(rescheduleProblem({ date: '2026-11-25', time: '10:00', reason: 'plans' }, true, reasons, office.office_visit_at),
        'Это та же дата — выберите новую');
    assert.equal(rescheduleProblem({ date: '2026-11-25', time: '11:00', reason: 'plans' }, true, reasons, office.office_visit_at), '');
    assert.equal(rescheduleProblem({ date: '2026-11-25', reason: 'plans' }, false, reasons, '2026-11-25'), 'Это та же дата — выберите новую');
    assert.equal(rescheduleProblem({ date: '2026-11-26', reason: 'other', comment: 'Сессия' }, false, reasons, '2026-11-25'), '');
    assert.deepEqual(rescheduleBody({ date: '2026-11-27', time: '14:00', reason: 'plans', comment: '  ' }, true),
        { when: '2026-11-27T14:00', reason: 'plans', comment: null });
    assert.deepEqual(rescheduleBody({ date: '2026-11-27', time: '14:00', reason: 'other', comment: ' Сессия ' }, false),
        { when: '2026-11-27', reason: 'other', comment: 'Сессия' });
    assert.equal(SYSTEM_TOUCH_LABELS.rescheduled, 'Перенос даты');
});

test('training moves into another group: a pair of group and date, the group days sorted by time', () => {
    // Владелец 05.12.2026: «открыть доступные группы и самостоятельно выбрать нужную дату, время и направление».
    const card = { stage: 'invited_training', group_id: 14, group_start_date: '2026-12-07', vacancy_id: 3 };
    const kind = rescheduleKind(card);
    assert.deepEqual(kind, { stage: 'invited_training', timed: false, first: false, current: '2026-12-07', group: '14' });
    const reasons = [{ code: 'plans', needs_comment: false }];
    // Другая группа в тот же день (с 11:00 на 15:00) — это перенос; своя группа и та же дата — нет.
    assert.equal(rescheduleProblem({ group_id: '13', date: '2026-12-07', reason: 'plans' }, kind, reasons), '');
    assert.equal(rescheduleProblem({ group_id: '14', date: '2026-12-07', reason: 'plans' }, kind, reasons),
        'Это та же группа и дата — выберите другую');
    assert.equal(rescheduleProblem({ group_id: '14', date: '2026-12-08', reason: 'plans' }, kind, reasons), '');
    assert.equal(rescheduleProblem({ group_id: '13', date: '2026-12-07', reason: '' }, kind, reasons), 'Укажите причину переноса');
    assert.deepEqual(rescheduleBody({ group_id: '13', date: '2026-12-07', reason: 'plans', comment: '' }, kind),
        { when: '2026-12-07', reason: 'plans', comment: null, group_id: 13 });
    // Без выбора группы (сервер старый) — прежнее тело.
    assert.deepEqual(rescheduleBody({ date: '2026-12-08', reason: 'plans' }, kind), { when: '2026-12-08', reason: 'plans', comment: null });
    assert.equal(rescheduleGroupReady({ meta: { reschedule_group: true } }), true);
    assert.equal(rescheduleGroupReady({ meta: {} }), false);
    // Список: дни старта от сегодняшнего, внутри дня — по времени из названия, начавшиеся — в конце «Уже идут».
    assert.deepEqual(['ОАК 15:00', 'Группа ОАК 9:30', 'СЗоК 11:00', 'Группа 18.11', 'Тест 25:00', ''].map(groupTimeInName),
        ['15:00', '09:30', '11:00', '', '', '']);
    const groups = [
        { id: 13, name: 'ОАК 15:00', start_date: '2026-12-07', vacancy_id: 3, vacancy_name: 'Отдел активации клиентов' },
        { id: 18, name: 'ОАК 15:00', start_date: '2026-12-14', vacancy_id: 3 },
        { id: 15, name: 'СЗоК 11:00', start_date: '2026-12-07', vacancy_id: 4, vacancy_name: 'Оператор тех. поддержки' },
        { id: 14, name: 'ОАК 11:00', start_date: '2026-12-07', vacancy_id: 3 },
        { id: 9, name: 'ОАК 15:00', start_date: '2026-11-30' },
        { id: 8, name: 'ОАК 11:00', start_date: '2026-12-02' },
    ];
    const sections = groupPickSections(groups, '2026-12-05');
    assert.deepEqual(sections.map((section) => [section.key, section.title, section.started, section.groups.map((group) => group.id)]), [
        ['2026-12-07', 'Пн, 7 декабря', false, [14, 15, 13]],
        ['2026-12-14', 'Пн, 14 декабря', false, [18]],
        ['started', 'Уже идут', true, [8, 9]],
    ]);
    assert.equal(groupPickSections(groups, '2026-12-07')[0].title, 'Сегодня, 7 декабря');
    assert.deepEqual(groupPickSections([], '2026-12-05'), []);
    assert.equal(groupDirection(groups[0]), 'Отдел активации клиентов');
    assert.equal(groupDirection({ department_name: 'СЗоВ' }), 'СЗоВ');
    assert.equal(groupDirection({}), '');
    assert.equal(otherDirection(groups[2], card), true);                // СЗоК для кандидата ОАК
    assert.equal(otherDirection(groups[0], card), false);
    assert.equal(otherDirection(groups[2], { vacancy_id: null }), false);  // вакансии нет — сверять не с чем
    // Журнал прежней группы: перенесённый остаётся строкой с подписью, куда перенесли.
    assert.equal(journalRowNote({ stage: 'invited_training', moved_to: 'ОАК 15:00' }), 'перенос в «ОАК 15:00»');
});

test('source window body: new source has a kind, existing one sends only name and color', () => {
    assert.deepEqual(sourceRequestBody({ name: '  Instagram ', kind: 'contacts', color: 'violet' }),
        { name: 'Instagram', color: 'violet', kind: 'contacts' });
    assert.deepEqual(sourceRequestBody({ name: 'Таргет', kind: 'responses', color: 'green' }, { id: 4, kind: 'responses' }),
        { name: 'Таргет', color: 'green' });
    assert.deepEqual(sourceRequestBody({ name: 'X', kind: 'weird' }), { name: 'X', color: null, kind: 'responses' });
});

test('collapsed lists toggle without touching the original; group keys', () => {
    const list = ['in_work'];
    assert.deepEqual(toggleInList(list, 'refused'), ['in_work', 'refused']);
    assert.deepEqual(toggleInList(list, 'in_work'), []);
    assert.deepEqual(list, ['in_work']);
    assert.deepEqual(toggleInList(null, '4'), ['4']);
    assert.equal(groupKey({ source_id: 4 }), '4');
    assert.equal(groupKey({ source_id: null }), 'none');
    assert.equal(groupKey({}), 'none');
});

test('group seats: how many more fit, full group, groups without capacity', () => {
    // Владелец 18.11.2026: рекрутер при выборе группы сразу видит, сколько ещё кандидатов в неё войдёт.
    assert.deepEqual(groupSeats({ capacity: 12, seats_taken: 8 }),
        { capacity: 12, taken: 8, free: 4, full: false, share: 8 / 12, label: 'свободно 4 из 12' });
    assert.deepEqual(groupSeats({ capacity: 3, seats_taken: 3 }), { capacity: 3, taken: 3, free: 0, full: true, share: 1, label: 'мест нет' });
    assert.equal(groupSeats({ capacity: 3, seats_taken: 5 }).free, 0);     // вместимость уменьшили раньше — не «-2»
    assert.equal(groupSeats({ capacity: 3, seats_taken: 5 }).share, 1);
    assert.equal(groupSeats({ capacity: '10', seats_taken: '4' }).label, 'свободно 6 из 10');
    // Группа до 18.11.2026: вместимости нет — предела нет, строка выбора не гаснет.
    assert.deepEqual(groupSeats({ capacity: null, seats_taken: 2 }),
        { capacity: null, taken: 2, free: null, full: false, share: 0, label: 'вместимость не указана' });
    assert.equal(groupSeats({}).label, 'вместимость не указана');
    assert.equal(groupSeats({ capacity: '', seats_taken: 1 }).capacity, null);
    assert.equal(groupSeats(undefined).full, false);
    assert.equal(GROUP_CAPACITY_MAX, 500);
});

test('group name follows the start date until the trainer types own', () => {
    assert.equal(groupNameFor('2026-11-24'), 'Группа 24.11');
    assert.equal(groupNameFor(''), '');
    assert.equal(groupNameFor(null), '');
    assert.equal(groupNameAfterStart('', '2026-11-24', false), 'Группа 24.11');
    assert.equal(groupNameAfterStart('Группа 24.11', '2026-12-01', false), 'Группа 01.12');
    assert.equal(groupNameAfterStart('Вечерняя', '2026-12-01', true), 'Вечерняя');   // своё название дата не затирает
});

test('tabs by rights: trainer starts with «Группы» and has no reports', () => {
    assert.deepEqual(hiringTabs({ groups: true, trainer: true }), ['groups', 'board']);
    assert.deepEqual(hiringTabs({ groups: true, dept_head: true }), ['groups', 'board', 'reports']);
    assert.deepEqual(hiringTabs({ recruiter: true, take: true }), ['desk', 'board', 'chats', 'base', 'reports']);
    assert.deepEqual(hiringTabs({ recruiter: true, lead: true, groups: true, upload: true, manage: true }),
        ['desk', 'board', 'chats', 'base', 'groups', 'reports', 'upload', 'settings']);
    // Руководитель рекрутинга без выдачи рекрутера (глава HR) — тоже отвечает кандидатам.
    assert.deepEqual(hiringTabs({ lead: true, manage: true }), ['board', 'chats', 'base', 'reports', 'settings']);
    assert.deepEqual(hiringTabs({ recruiter: true, groups: true }), ['desk', 'board', 'chats', 'base', 'groups', 'reports']);
    assert.deepEqual(hiringTabs({ dept_head: true }), ['board', 'reports']);
    assert.deepEqual(hiringTabs(), ['board']);
});

test('capacity stepper: «+» from empty puts the taken seats, «−» never goes below them', () => {
    assert.equal(stepCapacity('', 1, 0), '1');
    assert.equal(stepCapacity('', 1, 5), '5');
    assert.equal(stepCapacity('', -1, 5), '');
    assert.equal(stepCapacity('12', 1, 0), '13');
    assert.equal(stepCapacity('12', -1, 0), '11');
    assert.equal(stepCapacity('5', -1, 5), '5');
    assert.equal(stepCapacity('1', -1, 0), '1');
    assert.equal(stepCapacity(String(GROUP_CAPACITY_MAX), 1, 0), String(GROUP_CAPACITY_MAX));
    assert.equal(stepCapacity('', 1, 900), String(GROUP_CAPACITY_MAX));
});

test('group request body: trainer sends no trainer and department, lead does', () => {
    const form = { name: '  ', start_date: '2026-11-24', capacity: '12', vacancy_id: '3', trainer_id: '20', department_id: '367' };
    assert.deepEqual(groupRequestBody(form, { lead: false }),
        { name: 'Группа 24.11', start_date: '2026-11-24', capacity: 12, vacancy_id: 3 });
    assert.deepEqual(groupRequestBody({ ...form, name: 'Вечерняя', vacancy_id: '' }, { lead: true }),
        { name: 'Вечерняя', start_date: '2026-11-24', capacity: 12, vacancy_id: null, trainer_id: 20, department_id: 367 });
    assert.deepEqual(groupRequestBody({ ...form, trainer_id: '', department_id: '' }, { lead: true }),
        { name: 'Группа 24.11', start_date: '2026-11-24', capacity: 12, vacancy_id: 3, trainer_id: null, department_id: null });
    assert.equal(groupRequestBody({ capacity: '' }).capacity, 0);   // пустая вместимость — 0: отказ даст проверка окна
});

test('group date: upcoming start vs already running', () => {
    assert.equal(groupWhen({ start_date: '2026-11-24' }, '2026-11-18'), 'старт 24 ноября');
    assert.equal(groupWhen({ start_date: '2026-11-18' }, '2026-11-18'), 'старт 18 ноября');
    assert.equal(groupWhen({ start_date: '2026-11-05' }, '2026-11-18'), 'идёт с 5 ноября');
    assert.equal(groupWhen({}, '2026-11-18'), '');
});

test('«no seats» from the server greys the group at once, even if seats cannot be re-read', () => {
    const groups = [{ id: 1, capacity: 12, seats_taken: 11, seats_free: 1 }, { id: 2, capacity: null, seats_taken: 3 }];
    const next = markGroupFull(groups, 1);
    assert.equal(groupSeats(next[0]).full, true);
    assert.equal(next[0].seats_taken, 12);
    assert.equal(next[1], groups[1]);                        // остальные строки — те же объекты
    assert.deepEqual(markGroupFull(groups, 2), groups);      // группа без вместимости полной не бывает
    assert.deepEqual(markGroupFull(null, 1), []);
});

test('status «Недозвон / не ответил» covers WhatsApp, the call outcome stays «Недозвон»', () => {
    // Владелец 09.11.2026: статус — кандидат не ответил ни на звонок, ни на сообщение в WhatsApp.
    assert.equal(SUBSTAGE_LABELS.no_answer, 'Недозвон / не ответил');
    assert.equal(TOUCH_RESULT_LABELS.no_answer, 'Недозвон');
    assert.equal(TOUCH_RESULT_LABELS.dial, 'Дозвон');
});

test('«no response» archive column is collapsed until opened, other columns until collapsed', () => {
    assert.equal(ARCHIVE_STAGE, 'no_response');
    assert.equal(columnCollapsed('no_response', [], []), true);           // по умолчанию свёрнут
    assert.equal(columnCollapsed('no_response', null, undefined), true);
    assert.equal(columnCollapsed('no_response', ['no_response'], []), true);   // старый список свёрнутых его не раскрывает
    assert.equal(columnCollapsed('no_response', [], ['no_response']), false);
    assert.equal(columnCollapsed('refused', ['refused'], []), true);
    assert.equal(columnCollapsed('refused', [], ['refused']), false);
    assert.equal(columnCollapsed('in_work', null, null), false);
});

test('hh.kz vacancies: a toggle per vacancy, an iCORE vacancy only for tracked ones', () => {
    // Владелец 23.11.2026: «Добавь в настройки возможность выбрать какие вакансии отслеживать».
    const icore = [{ id: 1, name: 'Оператор', is_active: true }, { id: 2, name: 'Закрытая', is_active: false }];
    const options = hhIcoreOptions(icore);
    // Пункта «без вакансии» нет: без неё отклики не идут (владелец 17.12.2026), ненужную выключают тумблером.
    assert.deepEqual(options, [{ value: '1', label: 'Оператор' }]);
    assert.deepEqual(hhIcoreOptions(null), []);
    assert.equal(hhIcoreValue(1, options), '1');
    assert.equal(hhIcoreValue(null, options), null);
    assert.equal(hhIcoreValue(2, options), null);         // выключенную вакансию iCORE сервер отклику не ставит — и здесь её нет
    // Правка одной вакансии: правила остальных (и тех, кого мост сейчас не видит) не теряются; выключение связь с
    // вакансией iCORE не стирает — включили снова, она на месте.
    assert.deepEqual(hhSettingsBody({ 7: { on: false }, 8: { on: true, vacancy_id: 1, since: '2026-11-24T10:15:00' } }, '8',
        { on: false, vacancy_id: 1 }), {
        vacancies: { 7: { on: false, vacancy_id: null }, 8: { on: false, vacancy_id: 1 } },
    });
    assert.deepEqual(hhSettingsBody({ 7: { on: false } }, '9', { on: true, vacancy_id: null }), {
        vacancies: { 7: { on: false, vacancy_id: null }, 9: { on: true, vacancy_id: null } },
    });
    assert.deepEqual(hhSettingsBody(null, null, null), { vacancies: {} });
    // Автоотклики (владелец 07.12.2026): выбор уходит полем auto_responses — false «не переносить», true «переносить» — и
    // сохраняется у вакансии, пока его не сменили; тумблер «отслеживать» и связь с вакансией iCORE выбор не сбрасывают.
    // Выбора не было — поля нет: сервер такие автоотклики не переносит (владелец 11.12.2026: «у новых вакансий были
    // отключены автоотклики дефолтно»).
    // Включённая — только явное on: true: правило без него сервер считает выключенным, и страница его таким и сохраняет.
    assert.deepEqual(hhSettingsBody({ 7: {}, 8: { vacancy_id: 1 }, 9: { on: 'true' } }, null, null).vacancies,
        { 7: { on: false, vacancy_id: null }, 8: { on: false, vacancy_id: 1 }, 9: { on: false, vacancy_id: null } });
    const saved = { 7: { on: true, vacancy_id: 1, auto_responses: false }, 8: { on: true }, 9: { on: true, auto_responses: true },
        10: { on: true, auto_responses: 'true' } };
    assert.deepEqual(hhSettingsBody(saved, '7', { on: false, vacancy_id: 1 }), {
        vacancies: { 7: { on: false, vacancy_id: 1, auto_responses: false }, 8: { on: true, vacancy_id: null },
            9: { on: true, vacancy_id: null, auto_responses: true }, 10: { on: true, vacancy_id: null } },
    });
    assert.deepEqual(hhSettingsBody(saved, '7', { on: true, vacancy_id: 1, auto_responses: true }).vacancies[7],
        { on: true, vacancy_id: 1, auto_responses: true });
    assert.deepEqual(hhSettingsBody(saved, '8', { on: true, vacancy_id: null, auto_responses: false }).vacancies,
        { 7: { on: true, vacancy_id: 1, auto_responses: false }, 8: { on: true, vacancy_id: null, auto_responses: false },
            9: { on: true, vacancy_id: null, auto_responses: true }, 10: { on: true, vacancy_id: null } });
    assert.deepEqual(hhSettingsBody(saved, '9', { on: true, vacancy_id: 1 }).vacancies[9], { on: true, vacancy_id: 1, auto_responses: true });
    // Новая вакансия: связали с вакансией iCORE — выбора по автооткликам не было, поля нет.
    assert.deepEqual(hhSettingsBody(saved, '11', { on: true, vacancy_id: 1 }).vacancies[11], { on: true, vacancy_id: 1 });
    assert.deepEqual(HH_AUTO_RESPONSE_OPTIONS.map((option) => option.value), ['on', 'off']);
    for (const option of HH_AUTO_RESPONSE_OPTIONS) assert.ok(HH_AUTO_RESPONSES_HINT.includes(`«${option.label}»`), option.label);
    assert.ok(HH_AUTO_RESPONSES_HINT.includes('У новых вакансий по умолчанию — «Не переносить»'));
    // Подпись: город и отклики; у включённой позже — с какого момента.
    assert.equal(hhVacancyMeta({ area: 'Алматы', responses: 153, on: true }), 'Алматы · откликов 153');
    assert.equal(hhVacancyMeta({ area: 'Алматы', responses: 251, on: true, tracked_since: '2026-11-24T10:15' }),
        'Алматы · откликов 251 · отслеживается с 24.11 10:15');
    assert.equal(hhVacancyMeta({ area: null, responses: null, on: false, tracked_since: '2026-11-24T10:15' }), '');
    // Ждёт выбора вакансии iCORE — ещё не отслеживается, хотя момент включения уже есть.
    assert.equal(hhVacancyMeta({ area: 'Алматы', responses: 5, on: true, active: false, tracked_since: '2026-11-24T10:15' }), 'Алматы · откликов 5');
});

test('hh.kz vacancies: responses flow only when the vacancy is on and an iCORE vacancy is chosen', () => {
    // Владелец 17.12.2026: «новые вакансии не попадали в воронку автоматически а только после включения и выбора вакансии».
    assert.equal(hhVacancyState({ on: false, active: false, vacancy_id: 1 }), 'off');
    assert.equal(hhVacancyState({ on: true, active: false }), 'wait');
    assert.equal(hhVacancyState({ on: true, active: true, vacancy_id: 1 }), 'on');
    assert.equal(hhVacancyState({ on: true }), 'on');                     // прежний сервер: включённая шла и без вакансии
    assert.equal(hhVacancyState(null), 'off');
    // Пока правка сохраняется, строка показывает то, что решит сервер.
    const fresh = { id: '5', on: false, active: false, vacancy_id: null };
    assert.equal(hhVacancyState(hhWithChange(fresh, { on: true, vacancy_id: null })), 'wait');
    assert.equal(hhVacancyState(hhWithChange(fresh, { on: true, vacancy_id: 3 })), 'on');
    assert.equal(hhVacancyState(hhWithChange({ ...fresh, on: true, active: true, vacancy_id: 3 }, { on: false, vacancy_id: 3 })), 'off');
    assert.equal(hhVacancyState(hhWithChange({ ...fresh, nl_vacancy: { id: 1 } }, { on: true, vacancy_id: null })), 'on');
    assert.equal('active' in hhWithChange({ id: '5', on: false }, { on: true }), false);      // прежний сервер — без выдумок
    assert.equal(hhWithChange(fresh, undefined), fresh);
    // «Убрать»: сколько карточек и почему остались остальные.
    assert.deepEqual([1, 2, 5, 11, 21, 638].map(cardsCount),
        ['1 карточка', '2 карточки', '5 карточек', '11 карточек', '21 карточка', '638 карточек']);
    assert.equal(hhClearedText({ removed: 638, kept: 0 }), 'Убрано из «Откликов»: 638 карточек');
    assert.equal(hhClearedText({ removed: 3, kept: 2 }),
        'Убрано из «Откликов»: 3 карточки. Осталось 2: с ними уже работали, или кандидат откликался ещё куда-то');
    assert.equal(hhClearedText({ removed: 0, kept: 0 }), 'Убирать нечего');
});

test('trainee vacancy: the trainer sees who learns not by their own vacancy and can change it', () => {
    // Владелец 17.12.2026: «стажер пришел по вакансии тех поддержки но ушел в отдел продаж, тренеру нужно добавить
    // возможность поменять вакансию на отдел в который стажер устроился».
    const journal = { vacancy: true, group: { id: 1, vacancy_id: 2 } };
    const row = { card_id: 7, stage: 'on_training', vacancy_id: 1, vacancy_name: 'Оператор тех. поддержки', vacancy_chosen: false };
    assert.equal(canChangeVacancyRow(row, journal), true);
    for (const stage of ['invited_training', 'on_line']) assert.equal(canChangeVacancyRow({ ...row, stage }, journal), true, stage);
    for (const stage of ['hired', 'dropped', 'refused', 'in_work']) assert.equal(canChangeVacancyRow({ ...row, stage }, journal), false, stage);
    assert.equal(canChangeVacancyRow({ ...row, moved_to: 'ОАК 15:00' }, journal), false);
    assert.equal(canChangeVacancyRow(row, { group: journal.group }), false);              // прежний сервер ручки не знает
    assert.deepEqual(journalVacancyNote(row, journal), { text: 'вакансия — Оператор тех. поддержки', chosen: false });
    assert.deepEqual(journalVacancyNote({ ...row, vacancy_chosen: true }, journal), { text: 'вакансия — Оператор тех. поддержки', chosen: true });
    assert.equal(journalVacancyNote({ ...row, vacancy_id: 2 }, journal), null);             // учится по своей
    assert.equal(journalVacancyNote(row, { vacancy: true, group: { id: 1, vacancy_id: null } }), null);
    assert.equal(journalVacancyNote({ ...row, stage: 'dropped' }, journal), null);
    assert.equal(traineeVacancyReady({ meta: { trainee_vacancy: true } }), true);
    assert.equal(traineeVacancyReady({ meta: {} }), false);
    assert.equal(SYSTEM_TOUCH_LABELS.vacancy_changed, 'Вакансия');

    const vacancies = [{ id: 1, name: 'Оператор тех. поддержки', department_name: 'СЗоВ', is_active: true },
        { id: 2, name: 'Отдел активации клиентов', department_name: 'Отдел продаж', is_active: true },
        { id: 3, name: 'Менеджер', department_name: null, is_active: true }, { id: 4, name: 'Закрытая', is_active: false }];
    // Вакансия группы — первой, нынешняя отмечена; выключенной нет.
    assert.deepEqual(vacancyChoices(vacancies, 1, 2).map((item) => [item.value, item.here, item.byGroup, item.note]), [
        ['2', false, true, 'Отдел продаж · по ней учится группа'], ['1', true, false, 'СЗоВ · сейчас'], ['3', false, false, '']]);
    assert.deepEqual(vacancyChoices(vacancies, 2, 2).map((item) => [item.value, item.here, item.byGroup]),
        [['1', false, false], ['2', true, false], ['3', false, false]]);
    assert.deepEqual(vacancyChoices(null), []);
});

test('hh integration: how many open vacancies the bridge does not see (мост hh/1.8.0)', () => {
    const three = [{ id: '1' }, { id: '2' }, { id: '3' }];
    assert.equal(hhHiddenNote({ account: { open_vacancies: 8 }, vacancies: three }),
        'Открытых вакансий компании на hh — 8, мосту видно 3: отклики остальных не переносятся. '
        + 'Доступ к ним учётке моста даёт тот, кто управляет менеджерами компании на hh.');
    assert.match(hhHiddenNote({ account: { open_vacancies: 8 }, vacancies: [] }), /на hh — 8, мосту видно 0/);
    // Видно всё (или больше: архивная в списке ещё не ушла), прежний мост без счёта, пустой ответ — строки нет.
    assert.equal(hhHiddenNote({ account: { open_vacancies: 3 }, vacancies: three }), null);
    assert.equal(hhHiddenNote({ account: { open_vacancies: 2 }, vacancies: three }), null);
    assert.equal(hhHiddenNote({ account: { manager: 'Руслан' }, vacancies: three }), null);
    assert.equal(hhHiddenNote({ account: { open_vacancies: '8' }, vacancies: [] }), null);
    assert.equal(hhHiddenNote(null), null);
    assert.equal(hhHiddenNote({}), null);
});

test('hh base: red bridge notice only when the search really stands (login lost, site protection)', () => {
    assert.equal(hhBaseBridgeNotice({ ready: true, session: 'login_required' }).title, 'Мост hh потерял вход');
    assert.match(hhBaseBridgeNotice({ ready: true, session: 'blocked' }).title, /защита сайта/);
    // Учётке не видно вакансий (мост hh/1.8.0; прежний портал пишет это «ошибкой») — поиск по базе работает: плашки нет.
    for (const session of ['ok', 'no_access', 'error', null, undefined]) {
        assert.equal(hhBaseBridgeNotice({ ready: true, session }), null, String(session));
    }
    assert.equal(hhBaseBridgeNotice({ ready: false, session: 'login_required' }), null);   // своя плашка «не обновлён»
    assert.equal(hhBaseBridgeNotice(undefined), null);
});

test('hh base search: card lines, score colour, who needs hh for contacts, state word, search line', () => {
    const item = { age: 26, area: 'Алматы', salary: { amount: 200000, currency: 'KZT', sign: '₸' }, experience_text: '3 года 2 мес.',
        experience: [{ position: 'Продавец-консультант', company: 'ТОО Ромашка' }, { position: 'Кассир', company: 'ТОО Лютик' }] };
    assert.equal(hhBaseLine(item), '26 лет · Алматы · 200\u00a0000\u00a0₸');   // неразрывные пробелы — как у hhMoney
    assert.equal(hhBaseLine({ age: 21 }), '21 год');
    assert.equal(hhBaseLine({}), '');
    assert.equal(hhBaseExperience(item), 'Опыт 3 года 2 мес. · Продавец-консультант, ТОО Ромашка');
    assert.equal(hhBaseExperience({ experience_text: 'без опыта', experience: [] }), 'Без опыта');
    assert.deepEqual([90, 70, 69, 50, 49, null, undefined].map(hhBaseTone), ['green', 'green', 'amber', 'amber', 'red', 'slate', 'slate']);
    assert.equal(hhBaseNeedsHh({ access: 'closed' }), true);
    assert.equal(hhBaseNeedsHh({ access: null }), true);
    assert.equal(hhBaseNeedsHh({ access: 'free' }), true);       // «без списания» — тоже: номер на hh урезан до «Показать»
    assert.equal(hhBaseNeedsHh({ access: 'opened' }), false);
    assert.deepEqual(hhBaseState({ status: 'taking', status_by: 10, status_by_name: 'Айсулу' }, 10), { tone: 'blue', text: 'Ждём контакты с hh' });
    assert.deepEqual(hhBaseState({ status: 'taking', status_by: 11, status_by_name: 'Айсулу' }, 10), { tone: 'blue', text: 'Берёт Айсулу' });
    assert.deepEqual(hhBaseState({ status: 'taken', known: { candidate_no: 1201 } }), { tone: 'green', text: 'В воронке · №1201' });
    assert.deepEqual(hhBaseState({ status: 'taken', take_outcome: 'employee' }), { tone: 'slate', text: 'Телефон сотрудника' });
    assert.deepEqual(hhBaseState({ status: 'new', known: { is_closed: false, candidate_no: 7 } }), { tone: 'amber', text: 'Уже в воронке · №7' });
    assert.deepEqual(hhBaseState({ status: 'new', known: { is_closed: true }, access: 'free' }), { tone: 'green', text: 'Контакты без списания' });
    assert.deepEqual(hhBaseState({ status: 'new', topic: { label: 'откликался' } }), { tone: 'slate', text: 'Откликался' });
    assert.deepEqual(hhBaseState({ status: 'new', job_status: 'active_search' }), { tone: 'slate', text: 'Активно ищет работу' });
    assert.equal(hhBaseState({ status: 'new' }), null);
    assert.equal(hhBaseSearchLine({ running: true, enabled: true }), 'Ищем на hh…');
    assert.equal(hhBaseSearchLine({ enabled: false }), 'Поиск выключен');
    assert.equal(hhBaseSearchLine({ enabled: true, last_run_at: null }), 'Первый поиск — в ближайшие минуты');
    assert.equal(hhBaseSearchLine({ enabled: true, last_run_at: null, last_error: 'hh не ответил' }), 'Поиск не прошёл: hh не ответил');
    assert.equal(hhBaseSearchLine({ enabled: true, last_run_at: '2026-11-25T11:00:00', last_total: 6472, last_new: 12 }),
        'Найдено на hh 6\u00a0472 · новых 12 · 25 ноября, 11:00');
    assert.equal(hhBaseSearchLine({ enabled: true, last_run_at: '2026-11-25T14:00:00', last_total: null, last_new: 0 }),
        'новых нет · 25 ноября, 14:00');
});

test('hh base card caption: candidate name, not the resume title; hidden name until contacts are open', () => {
    const base = { title: 'Оператор call-центра', age: 26, area: 'Алматы' };
    assert.deepEqual(hhBaseName({ ...base, name: 'Иванова Анна' }), { text: 'Иванова Анна', hidden: false });
    assert.equal(hhBaseSubline({ ...base, name: 'Иванова Анна' }), 'Оператор call-центра · 26 лет · Алматы');
    assert.deepEqual(hhBaseName({ ...base, name: null }), { text: 'Имя скрыто', hidden: true });
    assert.equal(hhBaseSubline({ ...base, name: null }), 'Оператор call-центра · 26 лет · Алматы');
    // Сервер ещё прежний (поля name нет) — как было: должность в заголовке, под ней возраст и город.
    assert.deepEqual(hhBaseName(base), { text: 'Оператор call-центра', hidden: false });
    assert.equal(hhBaseSubline(base), '26 лет · Алматы');
    assert.deepEqual(hhBaseName({ name: null }), { text: 'Имя скрыто', hidden: true });
    assert.equal(hhBaseSubline({ name: 'Анна' }), '');
    assert.deepEqual(hhBaseName(null), { text: 'Без должности', hidden: false });
});

test('hh base taken: the funnel stage of the candidate card with its colour', () => {
    assert.deepEqual(hhBaseFunnelState({ stage: 'in_work', candidate_no: 854 }), { tone: 'blue', text: 'В работе · №854' });
    assert.deepEqual(hhBaseFunnelState({ stage: 'in_work', substage: 'dial', candidate_no: 854 }),
        { tone: 'green', text: 'В работе · Дозвон · №854' });
    assert.deepEqual(hhBaseFunnelState({ stage: 'in_work', substage: 'no_answer', candidate_no: 855 }),
        { tone: 'amber', text: 'В работе · Недозвон / не ответил · №855' });
    assert.deepEqual(hhBaseFunnelState({ stage: 'invited_office', substage: 'expected', candidate_no: 7 }),
        { tone: 'blue', text: 'Приглашен в офис · Ожидается · №7' });
    assert.deepEqual(hhBaseFunnelState({ stage: 'refused', substage: 'candidate', candidate_no: 8 }),
        { tone: 'red', text: 'Отказ · Отказ кандидата · №8' });
    assert.deepEqual(hhBaseFunnelState({ stage: 'hired', candidate_no: 9 }), { tone: 'green', text: 'Отработал 7 дней · №9' });
    assert.deepEqual(hhBaseFunnelState({ stage: 'no_response', candidate_no: 10 }), { tone: 'slate', text: 'Не отвечает звонок/чат · №10' });
    // Сервер прежний (этапа нет) или карточки не видно — как было.
    assert.deepEqual(hhBaseFunnelState({ candidate_no: 1201 }), { tone: 'green', text: 'В воронке · №1201' });
    assert.deepEqual(hhBaseFunnelState(null), { tone: 'green', text: 'В воронке' });
    assert.deepEqual(hhBaseState({ status: 'taken', known: { stage: 'on_training', candidate_no: 3 } }),
        { tone: 'blue', text: 'Вышел на обучение · №3' });
    assert.deepEqual(hhBaseState({ status: 'taken', take_outcome: 'employee', known: { stage: 'in_work' } }),
        { tone: 'slate', text: 'Телефон сотрудника' });
});

test('hh base search settings: keywords from the field and the request body', () => {
    assert.deepEqual(hhAddKeywords(['Оператор call-центра'], 'оператор CALL-центра, "оператор колл-центра"; OR\nспециалист (КЦ)!'),
        ['Оператор call-центра', 'оператор колл-центра', 'специалист КЦ']);
    assert.equal(hhAddKeywords([], Array.from({ length: 30 }, (_v, n) => `слово ${n}`).join(',')).length, HH_KEYWORDS_MAX);
    assert.deepEqual(hhAddKeywords(['a'], ''), ['a']);
    assert.deepEqual(hhSearchBody({ enabled: 1, portrait: '  Кого ищем  ', keywords: ['оператор', ' ', 'Оператор'] }),
        { enabled: true, portrait: 'Кого ищем', keywords: ['оператор'] });
    assert.deepEqual(hhSearchBody({}), { enabled: false, portrait: '', keywords: [] });
});

test('hh base resume link: own number in the address, a clean link for a colleague', () => {
    assert.equal(HH_RESUME_PARAM, 'hh_resume');
    assert.equal(hhResumeFromSearch('?view=hiring&hh_resume=59'), 59);
    assert.equal(hhResumeFromSearch('?hh_resume=59&card=954'), 59);
    for (const bad of ['', '?view=hiring', '?hh_resume=', '?hh_resume=abc', '?hh_resume=0', '?hh_resume=-5', '?hh_resume=1e3',
        `?hh_resume=${'9'.repeat(13)}`, null, undefined]) {
        assert.equal(hhResumeFromSearch(bad), null, String(bad));
    }
    assert.equal(hhResumeLink('https://icorehub.kz/?view=hiring&card=954&tab=x#top', 59),
        'https://icorehub.kz/?view=hiring&hh_resume=59');
    assert.equal(hhResumeLink('https://icorehub.kz/app/?view=wiki', 7), 'https://icorehub.kz/app/?view=hiring&hh_resume=7');
    assert.equal(hhResumeLink('не адрес', 7), '');
});

// Фильтры так, как их отдаёт сервер (screening обзора «Базы hh», владелец 02.12.2026).
const SCREENING = {
    groups: [
        { key: 'job_search_status', title: 'Статус поиска', options: [{ value: 'active_search', label: 'Активно ищет работу' },
            { value: 'looking_for_offers', label: 'Рассматривает предложения' }] },
        { key: 'employment_form', title: 'Тип занятости', options: [{ value: 'FULL', label: 'Постоянная работа' },
            { value: 'PART_TIME', label: 'Подработка' }] },
        { key: 'work_format', title: 'Формат работы', options: [{ value: 'ON_SITE', label: 'На месте работодателя' }] },
        { key: 'experience', title: 'Общий опыт', options: [{ value: 'noExperience', label: 'Нет опыта' },
            { value: 'between1And3', label: 'От 1 года до 3 лет' }, { value: 'between3And6', label: 'От 3 до 6 лет' }] },
        { key: 'education_level', title: 'Образование', options: [{ value: 'higher', label: 'Высшее' }] },
    ],
    genders: [{ value: 'male', label: 'Мужской' }, { value: 'female', label: 'Женский' }],
    multi: true,
};
// Снимок поиска владельца на hh: «Алматы · Активно ищет работу · Тип занятости 2 · На месте работодателя · Общий опыт 3 ·
// До 500 000 ₸ · От 16 до 26 лет 1 · Указан пол».
const OWNER = {
    job_search_status: ['active_search'], employment_form: ['FULL', 'PART_TIME'], work_format: ['ON_SITE'],
    experience: ['noExperience', 'between1And3', 'between3And6'], salary: { from: null, to: 500000, only_with: false },
    age: { from: 16, to: 26, only_with: true }, gender: { value: null, only_with: true },
};

test('hh base filters: chips like above the hh search results, in the hh order', () => {
    assert.deepEqual(hhFilterChips(OWNER, SCREENING).map((chip) => [chip.text, chip.count]), [
        ['Активно ищет работу', 0], ['Тип занятости', 2], ['На месте работодателя', 0], ['Общий опыт', 3],
        ['До 500 000 ₸', 0], ['От 16 до 26 лет', 1], ['Указан пол', 0],
    ]);
    assert.deepEqual(hhFilterChips({ gender: { value: 'female', only_with: false }, age: { only_with: true },
        salary: { from: 200000, to: 450000 }, education_level: ['higher'] }, SCREENING).map((chip) => chip.text),
    ['200 000 – 450 000 ₸', 'Указан возраст', 'Женский', 'Высшее']);
    assert.deepEqual(hhFilterChips({}, SCREENING), []);
    assert.deepEqual(hhFilterChips(null, SCREENING), []);
    assert.deepEqual(hhFilterChips({ experience: ['moreThan6'] }, null), [{ key: 'experience', text: 'experience', count: 0 }]);
    assert.equal(hhAgeRange({ from: 21 }), 'От 21 года');
    assert.equal(hhAgeRange({ to: 31 }), 'До 31 года');
    assert.equal(hhAgeRange({ from: 18, to: 26 }), 'От 18 до 26 лет');
    assert.equal(hhAgeRange({}), '');
    assert.equal(hhSalaryRange({ from: 200000 }), 'От 200 000 ₸');
    assert.deepEqual(Object.keys(hhWithoutFilter(OWNER, 'age')).includes('age'), false);
    assert.equal(OWNER.age.from, 16);                                      // исходные фильтры не тронуты
});

test('hh base filters: the window draft and the body for the server round-trip', () => {
    const draft = hhFilterDraft(OWNER);
    assert.deepEqual([draft.ageFrom, draft.ageTo, draft.ageOnly, draft.salaryFrom, draft.salaryTo, draft.gender, draft.genderOnly],
        ['16', '26', true, '', '500000', '', true]);
    assert.deepEqual(hhFiltersBody(draft, true), { filters: OWNER, auto_screen: true });
    const empty = hhFilterDraft(null);
    assert.deepEqual(hhFiltersBody(empty, false), { filters: {}, auto_screen: false });
    // Число с пробелами — числом; не число уходит как есть (сервер ответит, что не так).
    assert.deepEqual(hhFiltersBody({ ...empty, salaryTo: '500 000', ageFrom: 'двадцать' }).filters, {
        age: { from: 'двадцать', to: null, only_with: false }, salary: { from: null, to: 500000, only_with: false },
    });
    assert.deepEqual(hhFiltersBody({ ...empty, gender: 'male' }).filters, { gender: { value: 'male', only_with: false } });
});

test('hh base screened: the reason line and what the bot screens by itself', () => {
    // Под подписью «Отсеян» и заголовком «Бот отсеял кандидата» — одна причина, без повтора «Бот отсеял».
    assert.equal(hhScreenLine({ screened: 'floor', screen_note: 'балл 12 — ниже порога 30' }), 'Балл 12 — ниже порога 30');
    assert.equal(hhScreenLine({ screened: 'floor', screen_note: '' }), 'Балл ниже порога');
    assert.equal(hhScreenLine({ screened: null }), '');
    // Без фильтров поиска порога нет — «Статистика» говорит, когда он появится.
    assert.match(hhFloorLine({ auto: true, floor: null, has_filters: false, calibration: null }),
        /^Бот отсеивает по баллу, только когда у вакансии стоят фильтры поиска/);
    assert.equal(hhFloorLine({ auto: true, floor: 30, calibration: { below: 37, fit: 0 } }),
        'Бот отсеивает сам кандидатов с баллом ниже 30: из 37 оценённых рекрутерами с таким баллом не подошёл никто.');
    assert.equal(hhFloorLine({ auto: true, floor: 45, calibration: { below: 121, fit: 1 } }),
        'Бот отсеивает сам кандидатов с баллом ниже 45: из 121 оценённого рекрутерами с таким баллом подошли 1.');
    assert.match(hhFloorLine({ auto: true, floor: null, min_below: 35, calibration: { probe: { step: 30, below: 12, fit: 1 } } }),
        /^Бот пока не отсеивает по баллу: ниже 30 оценено 12, подошли 1\. Порог появится, когда ниже него наберётся хотя бы 35/);
    assert.match(hhFloorLine({ auto: true, floor: null, calibration: null }), /хотя бы 35 оценок с низким баллом/);
    assert.equal(hhFloorLine({ auto: false, floor: 30 }), 'Отсев по баллу выключен руководителем — бот никого не убирает из «Новых».');
    assert.equal(hhFloorLine(null), '');
});

test('hh base filters saved: the toast follows what the server did', () => {
    assert.equal(hhFiltersSavedText({ changed: true, restart: true }, 'Фильтр снят'), 'Фильтр снят — поиск на hh начнётся заново');
    assert.equal(hhFiltersSavedText({ changed: true, restart: false }, 'Фильтры сброшены'), 'Фильтры сброшены');
    assert.equal(hhFiltersSavedText({ changed: false, restart: false }, 'Фильтры сохранены'), 'Сохранено');
    assert.equal(hhFiltersSavedText(undefined, 'Фильтры сохранены'), 'Фильтры сохранены — поиск на hh начнётся заново');
});

// ── Цепочка кнопок карточки (схема владельца 04.12.2026) ──

const flowOf = (card, { ownerOrLead = true, allowed = null } = {}) => {
    const flow = cardFlow(card, { ownerOrLead, can: (target) => (allowed ? allowed.includes(target) : true) });
    return { step: flow.step, buttons: (flow.actions || []).map((action) => action.label), closing: flow.closing,
             primary: (flow.actions || []).filter((action) => action.primary).map((action) => action.label) };
};

test('card flow: the server says it runs the chain; without the mark the card keeps the old buttons', () => {
    assert.equal(FLOW_VERSION, 4);
    assert.equal(flowReady({ meta: { flow: 2 } }), true);
    assert.equal(flowReady({ meta: { flow: 3 } }), true);
    assert.equal(flowReady({ meta: {} }), false);                       // сервер ещё прежний
    assert.equal(flowReady(null), false);
    // ФИО и дата рождения стажёра — шаг сервера версии 3: с цепочкой версии 2 окно перевода остаётся прежним.
    assert.equal(traineeStepReady({ meta: { flow: 2 } }), false);
    assert.equal(traineeStepReady({ meta: { flow: 3 } }), true);
    assert.equal(traineeStepReady({ meta: {} }), false);
});

test('trainee step: full name needs a surname and a name', () => {
    assert.equal(traineeName('  Ахметова   Асель  '), 'Ахметова Асель');
    assert.equal(traineeName('Ахметова Асель Сериковна'), 'Ахметова Асель Сериковна');
    assert.equal(traineeName('Асель'), '');
    assert.equal(traineeName('Асель 87011234567'), '');                 // номер — не фамилия
    assert.equal(traineeName('Ким Ю'), 'Ким Ю');
    assert.equal(traineeName(null), '');
    assert.equal(traineeName('а б ' + 'я'.repeat(300)).length, 200);
});

test('trainee step: the birth date is typed as digits and checked only when complete', () => {
    assert.equal(maskBirthDate('1'), '1');
    assert.equal(maskBirthDate('12'), '12');
    assert.equal(maskBirthDate('120'), '12.0');
    assert.equal(maskBirthDate('1203'), '12.03');
    assert.equal(maskBirthDate('12032001'), '12.03.2001');
    assert.equal(maskBirthDate('12.03.2001'), '12.03.2001');
    assert.equal(maskBirthDate('12/03/2001 г.'), '12.03.2001');
    assert.equal(maskBirthDate('120320019'), '12.03.2001');             // лишняя цифра не входит
    assert.equal(maskBirthDate('12.0'), '12.0');
    assert.equal(maskBirthDate(''), '');
    assert.equal(birthDateIso('12.03.2001'), '2001-03-12');
    assert.equal(birthDateIso('29.02.2000'), '2000-02-29');
    assert.equal(birthDateIso('29.02.2001'), '');                       // такой даты нет
    assert.equal(birthDateIso('31.04.2001'), '');
    assert.equal(birthDateIso('12.03.20'), '');
    assert.equal(birthDateIso(''), '');
    const today = '2026-12-04';
    assert.equal(ageOn('2001-12-04', today), 25);
    assert.equal(ageOn('2001-12-05', today), 24);
    assert.equal(ageOn('', today), null);
    assert.equal(ageText('2001-03-12', today), '25 лет');
    assert.equal(ageText('2005-03-12', today), '21 год');
    assert.equal(ageText('2004-03-12', today), '22 года');
    assert.equal(ageText('', today), '');
    // Пока печатают — поле молчит; набрано — говорит, что не так.
    assert.equal(birthDateProblem('', today), '');
    assert.equal(birthDateProblem('12.03.20', today), '');
    assert.equal(birthDateProblem('12.03.2001', today), '');
    assert.equal(birthDateProblem('30.02.2001', today), 'Такой даты нет');
    assert.equal(birthDateProblem('04.12.2012', today), '');            // ровно 14
    assert.equal(birthDateProblem('05.12.2012', today), `Проверьте год: стажёру должно быть от ${TRAINEE_AGE_MIN} до ${TRAINEE_AGE_MAX} лет`);
    assert.match(birthDateProblem('12.03.1930', today), /от 14 до 80 лет/);
    assert.match(birthDateProblem('12.03.2099', today), /от 14 до 80 лет/);
});

test('group journal: the server says it keeps the journal; without the mark a group opens its settings', () => {
    assert.equal(journalReady({ meta: { journal: true } }), true);
    assert.equal(journalReady({ meta: { flow: 3 } }), false);
    assert.equal(journalReady(null), false);
});

test('group journal: marks, the day strip and the day the journal opens on', () => {
    const row = { card_id: 7, markable: true, marks: { '2026-12-02': true, '2026-12-03': false } };
    assert.equal(markOf(row, '2026-12-02'), true);
    assert.equal(markOf(row, '2026-12-03'), false);
    assert.equal(markOf(row, '2026-12-04'), null);
    assert.equal(markOf(null, '2026-12-04'), null);
    assert.deepEqual([true, false, null].map(markLabel), ['Был', 'Не был', 'Не отмечено']);
    assert.deepEqual(journalDayHead('2026-12-07'), { weekday: 'пн', date: '07.12' });
    assert.deepEqual(journalDayHead('2026-12-06'), { weekday: 'вс', date: '06.12' });
    assert.deepEqual(journalDayHead(''), { weekday: '', date: '' });
    const days = [{ day: '2026-12-02' }, { day: '2026-12-03' }, { day: '2026-12-04' }, { day: '2026-12-07' }];
    assert.equal(journalDefaultDay(days, '2026-12-04'), '2026-12-04');       // сегодня — день обучения
    assert.equal(journalDefaultDay(days, '2026-12-05'), '2026-12-04');       // выходной — последний прошедший день
    assert.equal(journalDefaultDay(days, '2026-12-01'), '2026-12-02');       // обучение ещё не началось — первый день
    assert.equal(journalDefaultDay(days, '2026-12-20'), '2026-12-07');
    assert.equal(journalDefaultDay([], '2026-12-04'), '');
    // Отметку ставят стажёру группы за сегодня и прошедшие дни.
    assert.equal(cellMarkable(row, '2026-12-04', '2026-12-04'), true);
    assert.equal(cellMarkable(row, '2026-12-05', '2026-12-04'), false);
    assert.equal(cellMarkable({ ...row, markable: false }, '2026-12-03', '2026-12-04'), false);
    assert.equal(cellMarkable(row, '', '2026-12-04'), false);
});

test('group journal: the day summary and the trainee summary', () => {
    const rows = [
        { card_id: 1, markable: true, marks: { '2026-12-03': true, '2026-12-04': true } },
        { card_id: 2, markable: true, marks: { '2026-12-03': false } },
        { card_id: 3, markable: true, marks: {} },
        { card_id: 4, markable: false, stage: 'dropped', marks: { '2026-12-03': true } },   // выбыл: в «не отмечено» не входит
    ];
    assert.deepEqual(journalDayCounts(rows, '2026-12-03'), { present: 2, absent: 1, unmarked: 1 });
    assert.deepEqual(journalDayCounts(rows, '2026-12-04'), { present: 1, absent: 0, unmarked: 2 });
    assert.equal(journalDayLine(rows, '2026-12-03', '2026-12-04'), 'был 2 · не был 1 · не отмечено 1');
    assert.equal(journalDayLine(rows, '2026-12-04', '2026-12-04'), 'был 1 · не отмечено 2');
    assert.equal(journalDayLine(rows, '2026-12-05', '2026-12-04'), 'День ещё не наступил');
    assert.equal(journalDayLine([], '2026-12-04', '2026-12-04'), '');
    assert.equal(journalDayLine(rows, '', '2026-12-04'), '');
    assert.equal(attendanceLine(rows[0].marks), '2 из 2');
    assert.equal(attendanceLine(rows[1].marks), '0 из 1');
    assert.equal(attendanceLine({}), '');
    assert.equal(attendanceLine(null), '');
    assert.deepEqual(['refused', 'dropped', 'on_line', 'hired', 'on_training', 'invited_training'].map((stage) => journalRowNote({ stage })),
        ['отказ', 'отсев', 'на линии', 'на линии', '', '']);
    assert.equal(journalRowNote(null), '');
    // Карточка: «3 из 4 дней».
    assert.equal(attendanceSummary([{ day: 'a', present: true }, { day: 'b', present: false }]), '1 из 2 дней');
    assert.equal(attendanceSummary([{ day: 'a', present: true }]), '1 из 1 дня');
    assert.equal(attendanceSummary([1, 2, 3, 4, 5].map((n) => ({ day: String(n), present: n > 1 }))), '4 из 5 дней');
    assert.equal(attendanceSummary([]), '');
    assert.equal(attendanceSummary(undefined), '');
});

test('group journal: a mark shows at once, before the server answers', () => {
    const journal = { today: '2026-12-04', rows: [{ card_id: 1, marks: { '2026-12-03': true } }, { card_id: 2, marks: {} }] };
    const marked = withMark(journal, 2, '2026-12-04', false);
    assert.deepEqual(marked.rows.map((row) => row.marks), [{ '2026-12-03': true }, { '2026-12-04': false }]);
    assert.deepEqual(journal.rows[1].marks, {});                              // исходный журнал не тронут
    assert.deepEqual(withMark(marked, 2, '2026-12-04', true).rows[1].marks, { '2026-12-04': true });
    assert.deepEqual(withMark(marked, 2, '2026-12-04', null).rows[1].marks, {});
    assert.deepEqual(withMark(journal, '1', '2026-12-03', null).rows[0].marks, {});   // id строкой — та же строка
    assert.equal(withMark(null, 1, '2026-12-04', true), null);
});

test('trainee account: the line in the card and the text handed to the trainee', () => {
    assert.equal(accountLine({ login: 'trainee_ab12cd34', state: 'trainee' }), 'trainee_ab12cd34 · стажёрская');
    assert.equal(accountLine({ login: 'trainee_ab12cd34', state: 'closed' }), 'trainee_ab12cd34 · вход закрыт');
    assert.equal(accountLine({ login: 'user_77', state: 'operator' }), 'user_77 · операторская');
    assert.equal(accountLine({ login: 'sv_1', state: 'other' }), 'sv_1');
    assert.equal(accountLine(null), '');
    assert.equal(accountLine({ state: 'trainee' }), '');
    assert.deepEqual(Object.keys(ACCOUNT_STATE_LABELS).sort(), ['closed', 'operator', 'trainee']);
    assert.equal(credentialsText({ login: 'trainee_ab12cd34', password: 'k7mq2xwd' }), 'Логин: trainee_ab12cd34\nПароль: k7mq2xwd');
    assert.equal(credentialsText(null), '');
});

test('trainee step: the group opens only after the name and the birth date', () => {
    const today = '2026-12-04';
    assert.equal(traineeProblem({}, today), 'Укажите ФИО стажёра: фамилию и имя');
    assert.equal(traineeProblem({ full_name: 'Асель', birth: '12.03.2001' }, today), 'Укажите ФИО стажёра: фамилию и имя');
    assert.equal(traineeProblem({ full_name: 'Ахметова Асель' }, today), 'Укажите дату рождения стажёра');
    assert.equal(traineeProblem({ full_name: 'Ахметова Асель', birth: '12.03.20' }, today), 'Укажите дату рождения стажёра');
    assert.equal(traineeProblem({ full_name: 'Ахметова Асель', birth: '30.02.2001' }, today), 'Такой даты нет');
    assert.equal(traineeProblem({ full_name: 'Ахметова Асель', birth: '12.03.2001' }, today), '');
});

test('group journal: days before the group start are open only to marks already there; transfer menu (owner 07.12.2026)', () => {
    const start = '2026-10-22';
    const today = '2026-10-23';
    const moved = { card_id: 1, markable: true, stage: 'on_training', marks: { '2026-10-20': true, '2026-10-21': false } };
    const fresh = { card_id: 2, markable: true, stage: 'invited_training', marks: {} };
    // До старта: у перевезённого отметку менять можно, остальным — нет; со старта — как всегда.
    assert.equal(cellMarkable(moved, '2026-10-21', today, start), true);
    assert.equal(cellMarkable(fresh, '2026-10-21', today, start), false);
    assert.equal(cellMarkable(fresh, '2026-10-22', today, start), true);
    assert.equal(cellMarkable(fresh, '2026-10-21', today), true);                // без старта — прежнее правило
    // Неотмеченных до старта нет: «Все были» там не появляется.
    assert.deepEqual(journalDayCounts([moved, fresh], '2026-10-21', start), { present: 0, absent: 1, unmarked: 0 });
    assert.deepEqual(journalDayCounts([moved, fresh], '2026-10-22', start), { present: 0, absent: 0, unmarked: 2 });
    assert.equal(journalDayLine([moved, fresh], '2026-10-21', today, start), 'не был 1');
    // Меню перевода — когда сервер умеет переводить, у тех, кто приглашён или учится в этой группе.
    const journal = { transfer: true };
    assert.deepEqual(TRANSFER_STAGES, ['invited_training', 'on_training']);
    assert.equal(journalTransferReady(journal), true);
    assert.equal(journalTransferReady({}), false);
    assert.equal(canTransferRow(moved, journal), true);
    assert.equal(canTransferRow(fresh, journal), true);
    assert.equal(canTransferRow(moved, {}), false);                               // прежний сервер
    assert.equal(canTransferRow({ ...moved, markable: false }, journal), false);  // выбыл или перенесён раньше
    assert.equal(canTransferRow({ ...moved, stage: 'on_line' }, journal), false);
    assert.equal(SYSTEM_TOUCH_LABELS.group_moved, 'Группа');
});

test('trainee name: the trainer renames trainees of the group when the server can (owner 07.12.2026)', () => {
    assert.deepEqual(TRAINEE_STAGES, ['invited_training', 'on_training', 'on_line', 'hired']);
    const journal = { rename: true };
    assert.equal(canRenameRow({ stage: 'on_training' }, journal), true);
    assert.equal(canRenameRow({ stage: 'hired' }, journal), true);
    assert.equal(canRenameRow({ stage: 'refused' }, journal), false);                    // выбыл
    assert.equal(canRenameRow({ stage: 'on_training', moved_to: 'ОАК 15:00' }, journal), false);  // уже в другой группе
    assert.equal(canRenameRow({ stage: 'on_training' }, {}), false);                      // прежний сервер
    assert.equal(traineeRenameReady({ meta: { trainee_rename: true } }), true);
    assert.equal(traineeRenameReady({ meta: {} }), false);
    assert.equal(SYSTEM_TOUCH_LABELS.renamed, 'ФИО');
});

test('group journal: search in other groups and the line of a trainee found there (owner 07.12.2026)', () => {
    assert.equal(JOURNAL_SEARCH_MIN_CHARS, 2);
    const journal = { search_elsewhere: true };
    assert.equal(journalSearchElsewhere(journal, 'ас'), true);
    assert.equal(journalSearchElsewhere(journal, ' а '), false);                 // одна буква — только своя группа
    assert.equal(journalSearchElsewhere(journal, '7'), true);                    // номер кандидата — и одной цифрой
    assert.equal(journalSearchElsewhere({}, 'асель'), false);                    // прежний сервер
    const item = { group_name: 'ОАК 15:00', marks_total: 3, marks_present: 2, phone_pretty: '+7 705 123 45 67' };
    assert.equal(journalElsewhereLine(item), '«ОАК 15:00» · был 2 из 3');
    assert.equal(journalElsewhereLine(item, { phone: true }), '+7 705 123 45 67 · «ОАК 15:00» · был 2 из 3');
    assert.equal(journalElsewhereLine({ group_name: 'СЗоК 11:00', marks_total: 0 }), '«СЗоК 11:00»');
});

test('group journal search: name in any order, phone with 8 or +7, candidate number (owner 07.12.2026)', () => {
    const rows = [
        { card_id: 1, candidate_no: 101, full_name: 'Ахметова Асель Сериковна', phone: '+77051234567', whatsapp: null },
        { card_id: 2, candidate_no: 102, full_name: 'Сейтов Ерлан', phone: '+77779876543', whatsapp: '+77010001122' },
        { card_id: 3, candidate_no: 12, full_name: 'Пётр Ёлкин', phone: null, whatsapp: null },
    ];
    const ids = (query) => journalSearch(rows, query).map((row) => row.card_id);
    assert.deepEqual(ids(''), [1, 2, 3]);
    assert.deepEqual(ids('   '), [1, 2, 3]);
    // ФИО: часть, другой регистр, слова в любом порядке, «е» вместо «ё».
    assert.deepEqual(ids('асель'), [1]);
    assert.deepEqual(ids('Асель Ахметова'), [1]);
    assert.deepEqual(ids('елкин петр'), [3]);
    assert.deepEqual(ids('ахметова ерлан'), []);
    // Телефон — от трёх цифр; «8 705…», «+7 705…», «705 123», с пробелами и скобками; и номер WhatsApp.
    assert.equal(JOURNAL_PHONE_MIN_DIGITS, 3);
    assert.deepEqual(ids('8 705 123 45 67'), [1]);
    assert.deepEqual(ids('+7 (705) 123-45-67'), [1]);
    assert.deepEqual(ids('705123'), [1]);
    assert.deepEqual(ids('8705'), [1]);
    assert.deepEqual(ids('987 65'), [2]);
    assert.deepEqual(ids('8 701 000'), [2]);
    assert.deepEqual(ids('70'), []);                                   // две цифры — не телефон
    // Номер кандидата — точно, с «№» и без.
    assert.deepEqual(ids('102'), [2]);
    assert.deepEqual(ids('№ 12'), [3]);
    assert.deepEqual(ids('12'), [3]);                                    // 12 — номер кандидата, для телефона мало цифр
    // Буквы с цифрами — не номер: цифры не ищутся.
    assert.deepEqual(ids('Асель 705'), []);
    // Строки прежнего сервера без телефона — поиск по ФИО работает, по номеру — нет; поле подсказывает, что ищется.
    assert.equal(journalPhonesReady(rows), true);
    assert.equal(journalPhonesReady([{ card_id: 1, full_name: 'Ахметова Асель' }]), false);
    assert.equal(journalPhonesReady([]), false);
    assert.equal(journalRowMatches({ full_name: 'Ахметова Асель' }, '705'), false);
});

test('trainee step: the birth date is optional when the server says so (owner 07.12.2026)', () => {
    const today = '2026-12-07';
    const optional = { birthOptional: true };
    assert.equal(birthDateOptional({ meta: { birth_date_optional: true } }), true);
    assert.equal(birthDateOptional({ meta: {} }), false);                // прежний сервер — дата обязательна
    assert.equal(birthDateOptional(null), false);
    assert.equal(traineeProblem({ full_name: 'Ахметова Асель' }, today, optional), '');
    assert.equal(traineeProblem({ full_name: 'Ахметова Асель', birth: '' }, today, optional), '');
    assert.equal(traineeProblem({ full_name: 'Асель' }, today, optional), 'Укажите ФИО стажёра: фамилию и имя');
    // Вписанная дата проверяется, как раньше: набранная не до конца, несуществующая или вне возраста — группа закрыта.
    assert.equal(traineeProblem({ full_name: 'Ахметова Асель', birth: '12.03' }, today, optional),
        'Дата рождения набрана не до конца — допечатайте её или сотрите');
    assert.equal(traineeProblem({ full_name: 'Ахметова Асель', birth: '30.02.2001' }, today, optional), 'Такой даты нет');
    assert.match(traineeProblem({ full_name: 'Ахметова Асель', birth: '01.01.2020' }, today, optional), /от 14 до 80/);
    assert.equal(traineeProblem({ full_name: 'Ахметова Асель', birth: '12.03.2001' }, today, optional), '');
    // Без отметки сервера — как было: дата обязательна.
    assert.equal(traineeProblem({ full_name: 'Ахметова Асель' }, today), 'Укажите дату рождения стажёра');
});

test('card flow: in work — contact status first, the two ways only after a dial or a chat', () => {
    assert.deepEqual(CONTACT_STATUSES.map((item) => item.value), ['dial', 'whatsapp', 'thinking', 'no_answer']);
    assert.deepEqual(flowOf({ stage: 'in_work' }), { step: 'status', buttons: [], closing: 'refused', primary: [] });
    assert.deepEqual(flowOf({ stage: 'in_work', substage: 'no_answer' }), { step: 'no_answer', buttons: [], closing: 'refused', primary: [] });
    // «Думает», отмеченный «В работе» 05–07.12.2026, — тоже связь: решит кандидат — его приглашают сразу.
    assert.deepEqual(CONTACT_SUBSTAGES, ['dial', 'whatsapp', 'thinking']);
    for (const substage of ['dial', 'whatsapp', 'thinking']) {
        assert.deepEqual(flowOf({ stage: 'in_work', substage }),
            { step: 'contact', buttons: ['Пригласить в офис', 'Собеседование онлайн'], closing: 'refused',
              primary: ['Пригласить в офис', 'Собеседование онлайн'] });       // два пути схемы равноправны
    }
    assert.deepEqual(SUBSTAGE_LABELS.thinking, 'Думает');
    // Кнопки статуса связи — те, что знает сервер. Сервер с «Думает» после собеседования (07.12.2026) «В работе» его не
    // называет — кнопки нет; прежний сервер (до его выкладки) ещё держит «Думает» статусом связи — кнопка есть там.
    const known = (codes) => ({ substages: { in_work: codes.map((code) => ({ code, label: code })) } });
    assert.deepEqual(contactStatuses(known(['dial', 'no_answer', 'whatsapp'])).map((item) => item.value), ['dial', 'whatsapp', 'no_answer']);
    assert.deepEqual(contactStatuses(known(['dial', 'no_answer', 'whatsapp', 'thinking'])).map((item) => item.value),
        ['dial', 'whatsapp', 'thinking', 'no_answer']);
    const current = cardFlow({ stage: 'in_work' }, { ownerOrLead: true, can: () => true,
                                                  statuses: contactStatuses(known(['dial', 'no_answer', 'whatsapp'])) });
    assert.deepEqual(current.statuses.map((item) => item.value), ['dial', 'whatsapp', 'no_answer']);
    assert.deepEqual(contactStatuses(undefined).map((item) => item.value), ['dial', 'whatsapp', 'no_answer']);
    const older = cardFlow({ stage: 'in_work' }, { ownerOrLead: true, can: () => true, statuses: contactStatuses(known(['dial', 'no_answer', 'whatsapp'])) });
    assert.equal(older.statuses.length, 3);
    // Тренер читает чужую карточку: ни статуса, ни кнопок.
    const reader = cardFlow({ stage: 'in_work', substage: 'dial' }, { ownerOrLead: false, can: () => false });
    assert.deepEqual([reader.step, reader.statuses, reader.actions, reader.closing], [null, [], [], null]);
    assert.equal(flowHeadline({ stage: 'in_work' }, { step: 'status' }), 'Дальше — после дозвона или переписки');
    assert.equal(flowHeadline({ stage: 'in_work' }, { step: 'no_answer' }, { noResponseHours: 48 }),
        'Ждём ответа. Через 48 часов без него — в «Не отвечает звонок/чат»');
    assert.equal(flowHeadline({ stage: 'in_work' }, { step: 'contact' }), '');
    assert.deepEqual([1, 2, 5, 21, 48, 72].map(hoursText), ['1 час', '2 часа', '5 часов', '21 час', '48 часов', '72 часа']);
});

test('card flow: office visit — came / move the visit / no-show, then the result, then training', () => {
    const office = { stage: 'invited_office', substage: 'expected', office_visit_at: '2026-12-05T10:00:00' };
    assert.deepEqual(flowOf(office),
        { step: 'waiting', buttons: ['Пришел', 'Перенести визит', 'Не пришел'], closing: 'refused', primary: ['Пришел'] });
    assert.equal(flowHeadline(office, { step: 'waiting' }), 'Визит в офис — 5 декабря, 10:00');
    // Пришёл — итог обязателен: кнопок шага нет, только снять ошибочную отметку; «Отказ» остаётся.
    const came = { ...office, substage: 'came', interview_at: '2026-12-05T10:00:00' };
    assert.deepEqual(flowOf(came), { step: 'write_result', buttons: ['Снять «Пришел»'], closing: 'refused', primary: [] });
    assert.deepEqual(flowOf({ ...came, interview_result: 'Берём' }),
        { step: 'result', buttons: ['Пригласить на обучение'], closing: 'refused', primary: ['Пригласить на обучение'] });
    assert.equal(flowHeadline(came, { step: 'result' }), 'Итог собеседования');
    // Карточка с прежним «Не пришел» (до 04.12.2026) — те же три кнопки.
    assert.equal(flowOf({ ...office, substage: 'no_show' }).step, 'waiting');
    // Руководитель отдела видит карточку, но визит не ведёт.
    assert.deepEqual(flowOf(office, { ownerOrLead: false, allowed: [] }), { step: 'waiting', buttons: [], closing: null, primary: [] });
});

test('card flow: online interview — time now or later, the result opens training', () => {
    const untimed = { stage: 'online_interview', substage: 'expected', online_at: null };
    assert.deepEqual(flowOf(untimed),
        { step: 'waiting', buttons: ['Назначить время', 'Написать итог'], closing: 'refused', primary: ['Назначить время'] });
    assert.equal(flowHeadline(untimed, { step: 'waiting' }), 'Время собеседования онлайн ещё не назначено');
    const timed = { ...untimed, online_at: '2026-12-05T15:00:00' };
    assert.deepEqual(flowOf(timed),
        { step: 'waiting', buttons: ['Написать итог', 'Перенести собеседование'], closing: 'refused', primary: ['Написать итог'] });
    assert.equal(flowHeadline(timed, { step: 'waiting' }), 'Собеседование онлайн — 5 декабря, 15:00');
    const done = { ...timed, substage: 'done', interview_at: '2026-12-05T15:00:00', interview_result: 'Подходит' };
    assert.deepEqual(flowOf(done),
        { step: 'result', buttons: ['Пригласить на обучение'], closing: 'refused', primary: ['Пригласить на обучение'] });
    assert.equal(flowHeadline(done, { step: 'result' }), 'Итог собеседования онлайн');
});

test('card flow: «Думает» comes after the interview result — office and online (owner 07.12.2026)', () => {
    // Кнопка — когда её знает сервер: «Думает» среди подстатусов «Приглашен в офис».
    const meta = (codes) => ({ substages: { invited_office: codes.map((code) => ({ code, label: code })) } });
    assert.equal(thinkingAfterInterview(meta(['expected', 'came', 'no_show', 'thinking'])), true);
    assert.equal(thinkingAfterInterview(meta(['expected', 'came', 'no_show'])), false);   // прежний сервер
    assert.equal(thinkingAfterInterview(undefined), false);
    assert.deepEqual(HELD_SUBSTAGES, { invited_office: 'came', online_interview: 'done' });
    const flowWith = (card, { ownerOrLead = true } = {}) => {
        const flow = cardFlow(card, { ownerOrLead, can: () => true, thinking: true });
        return { step: flow.step, buttons: (flow.actions || []).map((action) => action.label),
                 acts: (flow.actions || []).map((action) => action.act || action.move), closing: flow.closing,
                 quiet: (flow.actions || []).filter((action) => action.quiet).map((action) => action.label) };
    };
    const office = { stage: 'invited_office', substage: 'came', office_visit_at: '2026-12-05T10:00:00',
                     interview_at: '2026-12-05T10:00:00', interview_result: 'Подходит, думает до завтра' };
    // После итога — «Пригласить на обучение» и рядом «Думает»; до итога и до «Пришел» «Думает» нет.
    assert.deepEqual(flowWith(office), { step: 'result', buttons: ['Пригласить на обучение', 'Думает'],
                                         acts: ['invited_training', 'thinking'], closing: 'refused', quiet: [] });
    assert.deepEqual(flowWith({ ...office, interview_result: '' }).buttons, ['Снять «Пришел»']);
    assert.deepEqual(flowWith({ ...office, substage: 'expected', interview_at: null }).buttons, ['Пришел', 'Перенести визит', 'Не пришел']);
    // Думает: собеседование состоялось — на обучение можно сразу, отметка снимается тихой кнопкой; «Не пришел» нет.
    const thinks = { ...office, substage: 'thinking' };
    assert.deepEqual(flowWith(thinks), { step: 'result', buttons: ['Пригласить на обучение', 'Снять «Думает»'],
                                         acts: ['invited_training', 'undo_thinking'], closing: 'refused', quiet: ['Снять «Думает»'] });
    assert.equal(flowHeadline(thinks, { step: 'result' }), 'Итог собеседования · кандидат думает');
    // Онлайн — так же после итога.
    const online = { stage: 'online_interview', substage: 'done', online_at: '2026-12-05T15:00:00',
                     interview_at: '2026-12-05T15:00:00', interview_result: 'Подходит' };
    assert.deepEqual(flowWith(online).buttons, ['Пригласить на обучение', 'Думает']);
    assert.deepEqual(flowWith({ ...online, substage: 'thinking' }).buttons, ['Пригласить на обучение', 'Снять «Думает»']);
    assert.equal(flowHeadline({ ...online, substage: 'thinking' }, { step: 'result' }), 'Итог собеседования онлайн · кандидат думает');
    assert.deepEqual(flowWith({ ...online, substage: 'expected', interview_at: null, interview_result: null }).buttons,
        ['Написать итог', 'Перенести собеседование']);
    // Тренер и руководитель отдела читают — ни «Думает», ни снятия.
    assert.deepEqual(flowWith(office, { ownerOrLead: false }).buttons, ['Пригласить на обучение']);
    assert.deepEqual(flowWith(thinks, { ownerOrLead: false }).buttons, ['Пригласить на обучение']);
    // Подписи строк ленты.
    assert.equal(SYSTEM_TOUCH_LABELS.thinking, 'Решение');
    assert.equal(SYSTEM_TOUCH_LABELS.thinking_undone, 'Решение');
});

test('card flow: later stages keep their steps; refusal on every stage before training, drop-out after', () => {
    const training = { stage: 'invited_training', group_name: 'Группа 10.12', group_start_date: '2026-12-10' };
    assert.deepEqual(flowOf(training),
        { step: 'training', buttons: ['Вышел на обучение', 'Перенести обучение'], closing: 'refused', primary: ['Вышел на обучение'] });
    assert.equal(flowHeadline(training, { step: 'training' }), 'Обучение с 10 декабря · Группа 10.12');
    // Тренер группы: отмечает выход на обучение, дату не переносит и не отказывает.
    assert.deepEqual(flowOf(training, { ownerOrLead: false, allowed: ['on_training'] }),
        { step: 'training', buttons: ['Вышел на обучение'], closing: null, primary: ['Вышел на обучение'] });
    // Прежний сервер (flow 3): на линию тренер переводит сам.
    assert.deepEqual(flowOf({ stage: 'on_training' }), { step: 'on_training', buttons: ['Вышел на линию'], closing: 'dropped', primary: ['Вышел на линию'] });
    assert.deepEqual(flowOf({ stage: 'on_line' }), { step: 'on_line', buttons: [], closing: 'dropped', primary: [] });
    assert.deepEqual(flowOf({ stage: 'no_response' }), { step: 'no_response', buttons: ['Снова в работу'], closing: 'refused', primary: [] });
    for (const stage of ['in_work', 'invited_office', 'online_interview', 'invited_training', 'no_response']) {
        assert.equal(flowOf({ stage }).closing, 'refused', stage);
    }
    // Завершённую возвращает руководитель; закрытый найм и пул шага не имеют.
    assert.deepEqual(flowOf({ stage: 'refused', is_closed: true }, { allowed: ['in_work'] }),
        { step: 'closed', buttons: ['Вернуть в работу'], closing: null, primary: [] });
    assert.equal(flowOf({ stage: 'hired', is_closed: true }, { allowed: [] }).step, null);
    assert.equal(flowOf({ stage: 'responses' }).step, null);
    assert.equal(cardFlow(null).step, null);
});

test('card flow: training ends with the attestation, the line comes with the operator account', () => {
    // Владелец 17.12.2026: «Как они могут выйти на линию если операторского аккаунта ещё нет… Вышел на линию нужно поменять на
    // сдал аттестацию». Цель «Вышел на линию» сервер называет, только когда аккаунт есть.
    assert.deepEqual([{ meta: { flow: 4 } }, { meta: { flow: 3 } }, { meta: {} }, null].map(attestationStepReady), [true, false, false, false]);
    const flowFor = (card, { attest = true, allowed = ['dropped'] } = {}) => {
        const flow = cardFlow({ stage: 'on_training', training_started_at: '2026-12-14', ...card }, { can: (target) => allowed.includes(target), attest });
        return { step: flow.step, buttons: flow.actions.map((action) => action.label), acts: flow.actions.map((action) => action.act || action.move),
            primary: flow.actions.filter((action) => action.primary).map((action) => action.label),
            quiet: flow.actions.filter((action) => action.quiet).map((action) => action.label), closing: flow.closing };
    };
    const ready = ['on_line', 'dropped'];
    assert.deepEqual(flowFor({}), { step: 'on_training', buttons: ['Сдал аттестацию'], acts: ['attested'], primary: ['Сдал аттестацию'], quiet: [], closing: 'dropped' });
    assert.deepEqual(flowFor({ attestation: 'failed' }).buttons, ['Сдал аттестацию']);                       // пересдал
    assert.deepEqual(flowFor({ attestation: 'passed' }), {
        step: 'attested', buttons: ['Снять «Сдал аттестацию»'], acts: ['undo_attested'], primary: [], quiet: ['Снять «Сдал аттестацию»'], closing: 'dropped' });
    // Аккаунт завели отдельно — «Вышел на линию» главной кнопкой, отметка рядом.
    assert.deepEqual(flowFor({}, { allowed: ready }), {
        step: 'on_training', buttons: ['Вышел на линию', 'Сдал аттестацию'], acts: ['on_line', 'attested'], primary: ['Вышел на линию'], quiet: [], closing: 'dropped' });
    assert.deepEqual(flowFor({ attestation: 'passed' }, { allowed: ready }).buttons, ['Вышел на линию', 'Снять «Сдал аттестацию»']);
    // Кто отметить не вправе — видит состояние без кнопок; прежнему серверу отметка в карточке незнакома.
    assert.deepEqual([flowFor({ attestation: 'passed' }, { attest: false, allowed: [] }), flowFor({}, { attest: false, allowed: [] })].map((flow) => [flow.step, flow.buttons]),
        [['attested', []], ['on_training', []]]);
    assert.deepEqual(flowFor({ attestation: 'passed' }, { attest: null, allowed: ready }), {
        step: 'on_training', buttons: ['Вышел на линию'], acts: ['on_line'], primary: ['Вышел на линию'], quiet: [], closing: 'dropped' });
    const line = (card) => flowHeadline({ stage: 'on_training', training_started_at: '2026-12-14', ...card }, { step: card.attestation === 'passed' ? 'attested' : 'on_training' });
    assert.equal(line({ attestation: 'passed', attestation_at: '2026-12-16T18:40:00' }), 'Сдал аттестацию 16 декабря · аккаунт оформит супервайзер');
    assert.equal(line({ attestation: 'passed', attestation_at: '2026-12-16T18:40:00', has_operator: true }), 'Сдал аттестацию 16 декабря · операторский аккаунт уже есть');
    assert.equal(line({ attestation: 'passed' }), 'Сдал аттестацию · аккаунт оформит супервайзер');
    assert.equal(line({}), 'На обучении с 14 декабря');
    assert.equal(line({ has_operator: false }), 'На обучении с 14 декабря');
    assert.equal(line({ has_operator: true }), 'На обучении с 14 декабря · операторский аккаунт уже есть');       // почему есть «Вышел на линию»
});

test('reschedule: an online interview gets its time without a reason, moving it needs one', () => {
    const untimed = { stage: 'online_interview', online_at: null, is_closed: false };
    const timed = { ...untimed, online_at: '2026-12-05T15:00:00' };
    assert.deepEqual(rescheduleKind(untimed), { stage: 'online_interview', timed: true, first: true, current: '' });
    assert.deepEqual(rescheduleKind(timed), { stage: 'online_interview', timed: true, first: false, current: '2026-12-05T15:00:00' });
    assert.equal(rescheduleKind({ stage: 'invited_training', group_start_date: '2026-12-10' }).current, '2026-12-10');
    assert.deepEqual([untimed, timed, { stage: 'invited_office' }, { stage: 'invited_training' }].map(rescheduleLabel),
        ['Назначить время', 'Перенести собеседование', 'Перенести визит', 'Перенести обучение']);
    const reasons = [{ code: 'plans' }, { code: 'other', needs_comment: true }];
    assert.equal(rescheduleProblem({ date: '', time: '10:00' }, rescheduleKind(untimed), reasons), 'Укажите дату и время собеседования онлайн');
    assert.equal(rescheduleProblem({ date: '2026-12-05', time: '15:00', reason: '' }, rescheduleKind(untimed), reasons), '');
    assert.deepEqual(rescheduleBody({ date: '2026-12-05', time: '15:00', reason: 'plans' }, rescheduleKind(untimed)),
        { when: '2026-12-05T15:00', reason: null, comment: null });
    assert.equal(rescheduleProblem({ date: '2026-12-06', time: '15:00', reason: '' }, rescheduleKind(timed), reasons), 'Укажите причину переноса');
    assert.equal(rescheduleProblem({ date: '2026-12-05', time: '15:00', reason: 'plans' }, rescheduleKind(timed), reasons),
        'Это та же дата — выберите новую');
    assert.deepEqual(rescheduleBody({ date: '2026-12-06', time: '11:00', reason: 'plans', comment: '' }, rescheduleKind(timed)),
        { when: '2026-12-06T11:00', reason: 'plans', comment: null });
    // Состоявшееся собеседование не переносят; дату обучения приглашённому в группу — можно.
    assert.equal(canReschedule(timed, true), true);
    assert.equal(canReschedule({ ...timed, interview_at: '2026-12-05T15:00:00' }, true), false);
    assert.equal(canReschedule({ stage: 'invited_office', interview_at: '2026-12-05T10:00:00' }, true), false);
    assert.equal(canReschedule({ stage: 'invited_training', interview_at: '2026-12-05T10:00:00' }, true), true);
    assert.equal(SYSTEM_TOUCH_LABELS.interview_result, 'Итог');
});

test('pool return: why and whose — recruiter off, by hand with a comment, idle term; a fresh card has no mark (owner 09.12.2026)', () => {
    const off = { reason: 'recruiter_off', at: '2026-12-08T15:34:46', by_name: 'Выданный Руководитель', comment: null,
                  recruiter_name: 'Первый Рекрутер' };
    assert.equal(poolReturnWhy(off), 'рекрутер отключён');
    assert.equal(poolReturnHint(off),
        'Вернулась в пул 08.12 15:34 · рекрутер отключён · прошлый рекрутер — Первый Рекрутер');
    const byHand = { reason: 'release', at: '2026-11-20T10:05:00', by_name: 'Глава HR', comment: ' кандидат просил позже ',
                     recruiter_name: 'Второй Рекрутер' };
    assert.equal(poolReturnWhy(byHand), 'вернул(а) Глава HR · «кандидат просил позже»');
    assert.equal(poolReturnWhy({ ...byHand, comment: '', by_name: null }), 'вернули вручную');
    const idle = { reason: 'auto_timeout', at: '2026-12-01T09:00:00', by_name: 'Система', comment: 'Без касаний 30 дней',
                   recruiter_name: null };
    assert.equal(poolReturnWhy(idle), 'без касаний 30 дней');
    assert.equal(poolReturnWhy({ ...idle, comment: null }), 'без касаний по сроку');
    // Кто был до возврата, неизвестен — подсказка без него.
    assert.equal(poolReturnHint(idle), 'Вернулась в пул 01.12 09:00 · без касаний 30 дней');
    assert.equal(poolReturnWhy(null), '');
    assert.equal(poolReturnHint(null), '');
    assert.equal(poolReturnHint(undefined), '');
});

test('attestation in the group journal: passed / failed / cleared, counts and the line (owner 10.12.2026)', () => {
    assert.deepEqual(ATTESTATION_LABELS, { passed: 'Сдал', failed: 'Не сдал' });
    assert.equal(journalAttestationReady({ attestation: true }), true);
    assert.equal(journalAttestationReady({}), false);
    assert.equal(journalAttestationReady(null), false);
    assert.equal(attestationOf({ attestation: 'passed' }), 'passed');
    assert.equal(attestationOf({ attestation: 'failed' }), 'failed');
    assert.equal(attestationOf({ attestation: 'yes' }), null);
    assert.equal(attestationOf(null), null);
    assert.deepEqual(['passed', 'failed', null, 'x'].map(attestationLabel), ['Сдал', 'Не сдал', 'Не отмечено', 'Не отмечено']);
    const rows = [
        { card_id: 1, attestation: 'passed', attestable: true },
        { card_id: 2, attestation: 'failed', attestable: true },
        { card_id: 3, attestation: null, attestable: true },
        // Не вышел на обучение — отмечать нечего, в «не отмечено» не считается.
        { card_id: 4, attestation: null, attestable: false },
        // Отметка стоит, хотя стажёр уже в другой группе — считается.
        { card_id: 5, attestation: 'passed', attestable: false },
    ];
    assert.deepEqual(attestationCounts(rows), { passed: 2, failed: 1, unmarked: 1 });
    assert.equal(attestationLine(rows), 'сдали 2 · не сдали 1 · не отмечено 1');
    assert.equal(attestationLine([{ attestable: true }]), 'не отмечено 1');
    assert.equal(attestationLine([{ attestable: false }]), '');
    assert.equal(attestationLine(null), '');
    const journal = { attestation: true, rows };
    const next = withAttestation(journal, '3', 'failed');
    assert.equal(next.rows[2].attestation, 'failed');
    assert.equal(next.rows[0], rows[0]);
    assert.equal(withAttestation(journal, 1, null).rows[0].attestation, null);
    assert.equal(withAttestation(journal, 1, 'bogus').rows[0].attestation, null);
    assert.equal(withAttestation(null, 1, 'passed'), null);
});

test('delete trainee account: only an active trainee account, only on a server that can; the hold counts down 5 seconds (owner 10.12.2026)', () => {
    const journal = { account_delete: true };
    assert.equal(canDeleteAccountRow({ account: 'trainee' }, journal), true);
    assert.equal(canDeleteAccountRow({ account: 'closed' }, journal), false);
    assert.equal(canDeleteAccountRow({ account: 'operator' }, journal), false);
    assert.equal(canDeleteAccountRow({ account: null }, journal), false);
    assert.equal(canDeleteAccountRow({ account: 'trainee', moved_to: 'ОАК 15:00' }, journal), false);
    assert.equal(canDeleteAccountRow({ account: 'trainee' }, {}), false);
    assert.equal(canDeleteAccountRow({ account: 'trainee' }, null), false);
    // Учётку удалили — у того, кто ещё учится, подпись под ФИО; у выбывших — их подпись.
    assert.equal(journalRowNote({ stage: 'on_training', account: 'closed' }), 'учётка удалена');
    assert.equal(journalRowNote({ stage: 'refused', account: 'closed' }), 'отказ');
    assert.equal(journalRowNote({ stage: 'on_training', account: 'trainee' }), '');
    assert.equal(ACCOUNT_DELETE_HOLD, 5);
    const opened = 1_000_000;
    assert.deepEqual([0, 1, 999, 1000, 1001, 4000, 4001, 5000, 9000].map((ms) => holdLeft(opened, 5, opened + ms)),
        [5, 5, 5, 4, 4, 1, 1, 0, 0]);
    // Часы ушли назад — ждать не дольше заданного; без ожидания и без времени открытия — сразу.
    assert.equal(holdLeft(opened, 5, opened - 3000), 5);
    assert.equal(holdLeft(opened, 0, opened), 0);
    assert.equal(holdLeft(null, 5, opened), 0);
    assert.equal(holdLeft(undefined, 5, opened), 0);
    assert.equal(holdLeft(opened, 5, NaN), 0);
});

test('анкета по QR (IC-373): пометка «не подходит» и строки ответов в карточке', () => {
    const answers = { age: 17, languages: 'ru', shifts: ['morning', 'night'], unfit: ['age', 'no_kk'] };
    assert.equal(formUnfitLabel(answers), 'не подходит: младше 18, нет казахского');
    assert.equal(formUnfitLabel({ ...answers, unfit: [] }), '');
    assert.equal(formUnfitLabel({ unfit: ['из будущего'] }), '');      // незнакомый код — без пометки, не падение
    assert.equal(formUnfitLabel(null), '');
    // На узкой карточке доски — по плашке на причину.
    assert.deepEqual(formUnfitReasons(answers), ['младше 18', 'нет казахского']);
    assert.deepEqual(formUnfitReasons({ unfit: ['no_ru'] }), ['нет русского']);
    assert.deepEqual(formUnfitReasons(undefined), []);
    assert.deepEqual(formAnswerRows(answers), [
        { label: 'Возраст', value: '17 лет', unfit: true },
        { label: 'Языки', value: 'только русский', unfit: true },
        { label: 'Время смен', value: 'утро, ночь', unfit: false },
    ]);
    assert.deepEqual(formAnswerRows({ age: 21, languages: 'both', shifts: ['any'], unfit: [] }).at(-1).value, 'в любое время');
    assert.deepEqual(formAnswerRows({ age: 21, languages: 'both', shifts: ['day'], unfit: [] }).map((row) => row.value),
        ['21 год', 'казахский и русский', 'день']);
    // Удалённому рекрутеру возраст не приходит (как дата рождения) — строки возраста нет, пометка остаётся.
    assert.deepEqual(formAnswerRows({ ...answers, age: null }).map((row) => row.label), ['Языки', 'Время смен']);
    assert.deepEqual(formAnswerRows(null), []);
});

// «Уведомления» (IC-373): отбивка в Telegram о новом отклике — по источникам откликов; ссылка на бота; QR анкеты.
test('notifications: only switched-on response sources, in dictionary order', () => {
    const sources = [
        { id: 1, code: 'hh', kind: 'responses', is_active: true },
        { id: 9, code: 'qr_form', kind: 'responses', is_active: true },
        { id: 3, code: 'olx', kind: 'responses', is_active: false },        // выключен руководителем — отбивки нет
        { id: 4, code: 'base_bought', kind: 'contacts', is_active: true },  // контакты откликами в пул не приходят
        { id: 5, code: 'hh_base', kind: 'contacts', is_active: true },
        { id: 6, code: 'manual', kind: 'responses' },                       // рекрутеру справочник приходит без is_active
        null,
    ];
    assert.deepEqual(notifySourceChoices(sources).map((source) => source.code), ['hh', 'qr_form', 'manual']);
    assert.deepEqual(notifySourceChoices(undefined), []);
});

test('notifications: «Открыть бота» leads to t.me only for a real bot name', () => {
    assert.equal(botLink('icore_portal_bot'), 'https://t.me/icore_portal_bot');
    assert.equal(botLink('@icore_portal_bot'), 'https://t.me/icore_portal_bot');
    assert.equal(botLink(' icore_bot '), 'https://t.me/icore_bot');
    for (const bad of [null, undefined, '', '@', 'ab', 'evil.com/x', 'bot?start=1', 'имя_бота', 'a'.repeat(65)]) {
        assert.equal(botLink(bad), null, String(bad));
    }
});

test('notifications: QR of the form in both languages keeps the owner file names', () => {
    assert.equal(ANKETA_QR_SOURCE, 'qr_form');
    assert.deepEqual(Object.keys(ANKETA_QR_LANGS), ['ru', 'kk']);
    assert.deepEqual(Object.values(ANKETA_QR_LANGS).map((item) => item.label), ['Рус', 'Қаз']);
    assert.match(ANKETA_QR_LANGS.ru.subtitle, /^icorehub\.kz\/job — /);
    assert.match(ANKETA_QR_LANGS.kk.subtitle, /^icorehub\.kz\/job\?lang=kk — .*казахском/);
    assert.equal(ANKETA_QR_LANGS.ru.cardFile, 'QR анкеты — iGroup карточка.png');
    assert.equal(ANKETA_QR_LANGS.kk.codeFile, 'QR анкеты — iGroup фирменный (каз).png');
});
