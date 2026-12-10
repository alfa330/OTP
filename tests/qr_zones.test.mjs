/*
 * Зоны доступа по месту — экран «Зоны» и экран закрытого раздела (10.12.2026).
 *
 * Чистые функции: карта (Меркатор, метры в пикселях, зум под круг), подписи, тело запроса, журнал,
 * причина на экране раздела. Сервер — tests/test_qr_geo.py и tests/test_qr_geo_postgres.py.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import {
    CITY_CENTERS, CITY_NAMES, comparableZone, distanceM, eventText, fitZoom, formatDistance, memberMeta,
    memberOptions, metersPerPixel, metersToSlider, nearestCity, peopleText, project, sliderToMeters, snapRadius,
    unproject, zoneBody, zoneForm, zonesByCity, zonesSummary, pilotText,
} from '../src/components/qr/qrZones.js';
import {
    FIX_TIMING, agoText, beatDelay, closedNotice, geoGateState, sessionGeoSummary, shouldSendFix, zonesPhrase,
} from '../src/components/qr/qrGeoGate.js';

const readLf = (name) => readFileSync(new URL(`../${name}`, import.meta.url), 'utf8').replace(/\r\n/g, '\n');

test('every operating city has a map center, and the center lies in its own city', () => {
    for (const city of CITY_NAMES) {
        assert.ok(CITY_CENTERS[city], city);
        const [lat, lng] = CITY_CENTERS[city];
        assert.equal(nearestCity(lat, lng), city);
    }
    assert.equal(nearestCity(43.2389, 76.8897), 'Алматы');
    assert.equal(nearestCity(55.75, 37.62), '', 'Москва — не город присутствия');
});

test('distance matches the server formula', () => {
    // qr_geo/geometry.py: один градус широты — 111 195 м.
    assert.ok(Math.abs(distanceM(43, 76, 44, 76) - 111195) < 2);
});

test('projection round-trips and meters per pixel halve with each zoom', () => {
    const p = project(43.2383, 76.9453, 16);
    const back = unproject(p.x, p.y, 16);
    assert.ok(Math.abs(back.lat - 43.2383) < 1e-9 && Math.abs(back.lng - 76.9453) < 1e-9);
    const ratio = metersPerPixel(43.2, 15) / metersPerPixel(43.2, 16);
    assert.ok(Math.abs(ratio - 2) < 1e-9);
});

test('the circle fits the map: office zones are shown close, big zones further out', () => {
    // 150 м на карте 600×380: круг в 300 м по диаметру должен влезать в 62 % меньшей стороны.
    const zoom = fitZoom(150, 43.2, 600, 380);
    assert.ok((300 / metersPerPixel(43.2, zoom)) <= 380 * 0.62);
    assert.ok((300 / metersPerPixel(43.2, zoom + 1)) > 380 * 0.62, 'и это самый крупный такой зум');
    assert.ok(fitZoom(3000, 43.2, 600, 380) < zoom);
    assert.equal(fitZoom(50, 43.2, 600, 380), 18);
});

test('radius slider: first 60 % of travel is the office range, values snap', () => {
    assert.equal(sliderToMeters(0), 50);
    assert.equal(sliderToMeters(60), 300);
    assert.equal(sliderToMeters(100), 3000);
    assert.equal(snapRadius(147), 150);
    assert.equal(snapRadius(1234), 1250);
    for (const meters of [50, 120, 300, 800, 3000]) {
        assert.equal(sliderToMeters(metersToSlider(meters)), meters);
    }
});

test('distances and people read naturally in Russian', () => {
    assert.equal(formatDistance(150), '150 м');
    assert.equal(formatDistance(2263), '2,3 км');
    assert.equal(formatDistance(15400), '15 км');
    assert.equal(peopleText(1), '1 сотрудник');
    assert.equal(peopleText(3), '3 сотрудника');
    assert.equal(peopleText(11), '11 сотрудников');
    assert.equal(zonesSummary([{ city: 'Алматы' }, { city: 'Алматы' }, { city: 'Атырау' }]), '3 зоны в 2 городах');
    assert.equal(zonesSummary([{ city: 'Алматы' }]), '1 зона в 1 городе');
    assert.match(zonesSummary([]), /действует везде/);
});

test('member line says how many of a department are checked here', () => {
    assert.equal(memberMeta({ type: 'department', people: 9, here: 5 }), '9 сотрудников, здесь 5');
    assert.equal(memberMeta({ type: 'department', people: 9, here: 9 }), '9 сотрудников');
    assert.equal(memberMeta({ type: 'group', detail: 'СЗоВ', people: 4, here: 4 }), 'СЗоВ · 4 сотрудника');
    assert.equal(memberMeta({ type: 'user', role: 'trainee', detail: 'Тез КЦ' }), 'стажёр · Тез КЦ');
});

test('picker options are grouped and show where each subject is checked now', () => {
    const zones = [{ id: 1, name: 'Офис на Абая' }, { id: 2, name: 'Офис Атырау' }];
    const options = memberOptions({
        department: [{ id: 1, name: 'СЗоВ', people: 9, zones: [1], free: false }],
        group: [{ id: 103, name: 'Удалённые', detail: 'СЗоВ', people: 1, zones: [], free: true }],
        user: [
            { id: 202, name: 'Ерасыл Демов', role: 'operator', detail: 'СЗоВ · Линия Алматы', effective: [1] },
            { id: 207, name: 'Ильяс Домашний', role: 'operator', detail: 'СЗоВ', effective: [null] },
            { id: 214, name: 'Новый Сотрудник', role: 'trainee', detail: '', effective: [] },
        ],
    }, zones);
    assert.deepEqual(options.map((o) => [o.value, o.groupLabel, o.meta]), [
        ['department:1', 'Отделы', 'Офис на Абая'],
        ['group:103', 'Группы', 'без проверки'],
        ['user:202', 'Сотрудники', 'Офис на Абая'],
        ['user:207', 'Сотрудники', 'без проверки'],
        ['user:214', 'Сотрудники', ''],
    ]);
    assert.equal(options[0].label, 'СЗоВ · 9 чел.');
    assert.equal(options[2].label, 'Ерасыл Демов · оператор · СЗоВ · Линия Алматы');
});

test('zones are listed by city A–Я', () => {
    const grouped = zonesByCity([
        { id: 3, city: 'Атырау', name: 'Офис Атырау' },
        { id: 2, city: 'Алматы', name: 'Офис на Сатпаева' },
        { id: 1, city: 'Алматы', name: 'Офис на Абая' },
    ]);
    assert.deepEqual(grouped.map((g) => [g.city, g.zones.map((z) => z.id)]), [['Алматы', [1, 2]], ['Атырау', [3]]]);
});

test('unsaved-change check ignores member order and spaces; request body matches the server', () => {
    const saved = { name: 'Офис на Абая', city: 'Алматы', lat: 43.2383, lng: 76.9453, radius_m: 150,
        members: [{ type: 'department', id: 1 }, { type: 'user', id: 203 }] };
    const form = zoneForm(saved);
    assert.equal(comparableZone({ ...form, name: ' Офис  на Абая ', members: [...form.members].reverse() }),
        comparableZone(form));
    assert.notEqual(comparableZone({ ...form, radius_m: 160 }), comparableZone(form));
    assert.deepEqual(zoneBody({ ...form, name: ' Офис на Абая ' }), {
        name: 'Офис на Абая', city: 'Алматы', lat: 43.2383, lng: 76.9453, radius_m: 150,
        members: [{ type: 'department', id: 1 }, { type: 'user', id: 203 }],
    });
    assert.deepEqual(zoneForm(null, { radius: 150 }), { name: '', city: '', lat: null, lng: null, radius_m: 150, members: [] });
});

test('journal lines', () => {
    assert.deepEqual(eventText({ kind: 'left_zone', user_name: 'Ерасыл Демов', zone_name: 'Офис на Абая',
        details: { edge_m: 2263, accuracy_m: 25 } }), {
        title: 'Ерасыл Демов — вне зоны «Офис на Абая», доступ по QR закрыт',
        lines: ['2,3 км от границы, точность ±25 м'],
    });
    const updated = eventText({ kind: 'zone_updated', zone_name: 'Офис на Абая',
        details: { changes: ['радиус: 120 → 200 м'], added: ['группа «Линия Алматы»'], removed: [] } });
    assert.deepEqual(updated.lines, ['Радиус: 120 → 200 м', 'Добавлены: группа «Линия Алматы»']);
});

const abaya = [{ id: 1, name: 'Офис на Абая', city: 'Алматы' }];

test('section screen: one reason at a time, and nothing when the place does not hold', () => {
    const base = { geo: { required: true, zones: abaya, state: null }, qrGranted: true, granted: false,
        permission: 'prompt', watching: false, error: '' };
    assert.equal(geoGateState({ ...base, granted: true }), null, 'в зоне — экран раздела');
    assert.equal(geoGateState({ ...base, qrGranted: false }), null, 'QR не подтверждён — обычный замок QR');
    assert.equal(geoGateState({ ...base, geo: { required: false } }), null, 'место не проверяется');

    const ask = geoGateState(base);
    assert.equal(ask.kind, 'ask');
    assert.equal(ask.action, 'Разрешить геопозицию');
    assert.match(ask.text, /в зоне «Офис на Абая»/);

    const denied = geoGateState({ ...base, permission: 'denied' });
    assert.equal(denied.kind, 'denied');
    // Включили геопозицию в настройках — проверка без перезагрузки страницы.
    assert.equal(denied.action, 'Проверить снова');
    assert.doesNotMatch(denied.text, /обновите страницу/);
    assert.equal(geoGateState({ ...base, permission: 'unsupported' }).kind, 'unsupported');
    assert.equal(geoGateState({ ...base, permission: 'granted', watching: true }).kind, 'locating');
    assert.equal(geoGateState({ ...base, permission: 'granted', watching: true, error: 'timeout' }).kind, 'no_fix');

    const outside = geoGateState({ ...base, permission: 'granted', watching: true,
        geo: { required: true, zones: abaya, state: { fresh: true, verdict: 'outside', edge_m: 2263 } } });
    assert.equal(outside.kind, 'outside');
    assert.match(outside.text, /до границы 2,3 км/);
    const vague = geoGateState({ ...base, permission: 'granted', watching: true,
        geo: { required: true, zones: abaya, state: { fresh: true, verdict: 'uncertain', accuracy_m: 1200 } } });
    assert.equal(vague.kind, 'uncertain');
    assert.match(vague.text, /±1,2 км/);
    // Точка устарела (страница была свёрнута) — не «вне зоны», а «определяем место».
    assert.equal(geoGateState({ ...base, permission: 'granted', watching: true,
        geo: { required: true, zones: abaya, state: { fresh: false, verdict: 'outside' } } }).kind, 'locating');
});

test('zones phrase and the closed notice', () => {
    assert.equal(zonesPhrase(abaya), 'в зоне «Офис на Абая»');
    assert.equal(zonesPhrase([...abaya, { name: 'Офис на Сатпаева' }, { name: 'Офис Атырау' }]),
        'в зонах «Офис на Абая», «Офис на Сатпаева» и «Офис Атырау»');
    assert.equal(closedNotice({ closed: null }), '');
    assert.match(closedNotice({ closed: { at: '2026-12-10T06:18:00Z', zone_name: 'Офис на Абая' } }),
        /^Доступ закрылся в \d\d:\d\d: вы вышли из зоны «Офис на Абая»\. Вернитесь в зону и покажите QR снова\.$/);
});

test('wiring: the shared gate reads the place from context, App feeds it, QR closes by qr_granted', () => {
    const gate = readLf('src/components/common/SensitiveSectionGate.jsx');
    assert.match(gate, /useContext\(QrGeoContext\)/);
    assert.match(gate, /geoGateState\(geo\)/);
    const app = readLf('src/App.jsx');
    assert.match(app, /<QrGeoContext\.Provider value=\{qrGeoValue\}>/);
    assert.match(app, /enabled: Boolean\(user\?\.id && sensitiveAccess\.qrGranted && sensitiveAccess\.geo\?\.required\)/);
    assert.match(app, /if \(sensitiveQrAvailableFor\(user\) && qrGranted\) \{/);
    // «Зоны» — только суперадмину; при входе в раздел — сначала сканер (владелец 10.12.2026).
    assert.match(app, /canManageZones=\{isSuperAdmin\}/);
    const view = readLf('src/components/qr/QrAccessView.jsx');
    assert.match(view, /const \[zonesShown, setZonesShown\] = useState\(false\);/);
    assert.doesNotMatch(view, /qr_tab/);
});

test('fixes: often until «inside» is confirmed, then once a minute; a sharper GPS fix goes at once', () => {
    const at = 1_000_000;
    const here = { lat: 43.2383, lng: 76.9453, accuracy: 900 };
    assert.equal(shouldSendFix(null, here, at), true, 'первая точка — всегда');
    const vague = { at, lat: here.lat, lng: here.lng, accuracy: 900, verdict: 'uncertain' };
    assert.equal(shouldSendFix(vague, { ...here, accuracy: 850 }, at + 2000), false, 'та же грубая — ждём 4 с');
    assert.equal(shouldSendFix(vague, { ...here, accuracy: 25 }, at + 1500), true, 'GPS уточнился — сразу');
    assert.equal(shouldSendFix(vague, { ...here, accuracy: 850 }, at + FIX_TIMING.fastGapMs), true);
    const inside = { ...vague, accuracy: 20, verdict: 'inside' };
    assert.equal(shouldSendFix(inside, { ...here, accuracy: 10 }, at + 30000), false, 'в зоне — раз в 50 с');
    assert.equal(shouldSendFix(inside, { ...here, accuracy: 10 }, at + FIX_TIMING.settledGapMs), true);
    assert.equal(shouldSendFix(inside, { ...here, lat: here.lat + 0.0005 }, at + 1000), true, 'сдвинулся на 55 м');
    assert.equal(shouldSendFix(inside, here, at + 1000, true), true, 'сердцебиение — всегда');
    assert.equal(beatDelay('inside'), FIX_TIMING.settledBeatMs);
    assert.equal(beatDelay('outside'), FIX_TIMING.fastBeatMs);
    assert.equal(beatDelay(''), FIX_TIMING.fastBeatMs);
});

test('wiring: geolocation is asked right after QR, and «Мои оценки» reload when the place is confirmed', () => {
    const hook = readLf('src/components/qr/useQrGeoWatch.js');
    assert.match(hook, /if \(state !== 'granted'\)|setPermission\(state\);\n        start\(\);/);
    assert.match(hook, /maximumAge: 0/);
    const app = readLf('src/App.jsx');
    assert.match(app, /const opened = !!data\.granted && !sensitiveGrantedRef\.current;/);
    assert.match(app, /if \(opened && viewRef\.current === 'evaluation'\) fetchOperatorDataRef\.current\?\.\(\);/);
    assert.match(app, /if \(data\.granted && viewRef\.current === 'evaluation'\) fetchOperatorData\(\);/);
});

test('sessions card: where the device is and whether access is open', () => {
    const now = Date.parse('2026-12-10T10:00:00Z');
    const zones = [{ id: 1, name: 'СзоК', lat: 43.2, lng: 76.9, radius_m: 120 }];
    const point = (extra) => ({ lat: 43.2, lng: 76.9, accuracy_m: 25, zone_id: 1, zone_name: 'СзоК',
        checked_at: '2026-12-10T09:59:30Z', fresh: true, ...extra });
    const inside = sessionGeoSummary({ checked: true, ok: true, zones, point: point({ verdict: 'inside' }) }, true, now);
    assert.deepEqual([inside.place, inside.detail, inside.access],
        [{ tone: 'green', text: 'В зоне «СзоК»' }, '±25 м · только что', { tone: 'green', text: 'Открыт' }]);
    assert.equal(inside.zone.id, 1);

    const outside = sessionGeoSummary({ checked: true, ok: false, zones,
        point: point({ verdict: 'outside', edge_m: 2263, checked_at: '2026-12-10T09:55:00Z' }) }, true, now);
    assert.deepEqual([outside.place.text, outside.detail, outside.access.text],
        ['Вне зоны «СзоК» — 2,3 км от границы', '±25 м · 5 мин назад', 'Закрыт — вне зоны']);

    const closed = sessionGeoSummary({ checked: true, ok: false, zones, point: point({ verdict: 'outside', fresh: false }),
        closed: { at: '2026-12-10T09:58:00Z', zone_name: 'СзоК' } }, false, now);
    assert.equal(closed.place.tone, 'slate', 'старая точка — серым');
    assert.deepEqual(closed.access, { tone: 'red', text: 'Закрыт (2 мин назад) — вышел из зоны «СзоК»' });

    assert.equal(sessionGeoSummary({ checked: true, ok: false, zones, point: null }, true, now).place.text,
        'Место ещё не присылал');
    assert.deepEqual(sessionGeoSummary({ checked: false, ok: false, zones, point: null }, true, now).access,
        { tone: 'green', text: 'Открыт' }, 'iCORE Phone — по одному QR');
    assert.equal(sessionGeoSummary(null, true, now), null);
    assert.equal(agoText('2026-12-10T08:30:00Z', now).startsWith('в '), true);
});

test('pilot line names trainees and the test account', () => {
    assert.equal(pilotText([{ id: 56, name: 'Абдуганиев Бекзат Бахрамұлы' }], ['trainee']),
        'Пилот: место сейчас проверяется только у всех стажёров и сотрудника Абдуганиев Бекзат Бахрамұлы — если они в зоне. Остальным в зонах, как и раньше, хватает QR.');
    assert.match(pilotText([], ['trainee']), /только у всех стажёров — если они в зоне/);
});

